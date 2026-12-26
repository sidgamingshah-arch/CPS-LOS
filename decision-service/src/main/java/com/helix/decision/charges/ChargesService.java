package com.helix.decision.charges;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.charges.ChargeSchedulePolicy;
import com.helix.common.db.KeyedLock;
import com.helix.common.http.HelixRestClients;
import com.helix.common.policy.DealSelector;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.entity.ChargeWaiver;
import com.helix.decision.repo.ChargeWaiverRepository;
import com.helix.decision.service.PersonGate;
import com.helix.decision.service.RepaymentScheduleEngine;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * U2 lane e: the charges schedule of a deal, computed deterministically per main-line facility from the governed
 * {@code CHARGE_SCHEDULE} / {@code TAX_RATE} masters, and the two-person waiver of a charge.
 *
 * <ul>
 *   <li>{@link #read} is a plain method (never {@code @Transactional}, so a 502 it throws inside a caller's
 *       transaction marks nothing rollback-only) and writes nothing.</li>
 *   <li>The masters are read strictly through this class's own named client {@code decision.charges.config} (502 on an
 *       outage, never an empty schedule).</li>
 *   <li>For each charge code the deal jurisdiction's record is the one read, in force or not; the global record only
 *       when the deal jurisdiction has none of the code; another jurisdiction's never.</li>
 *   <li>A percent or slab charge is on the facility's CURRENT deal amount (origination's facility), not the limit
 *       tree; every line states it ({@code amountBasis}).</li>
 *   <li>Every line states its tax basis: {@code EXEMPT} (the schedule's {@code taxCode} is EXEMPT: tax 0),
 *       {@code TAX_RATE} (a rate in force), or {@code NOT_STATED} (no rate in force, or no taxCode at all — the tax
 *       and the total are then null, never 0).</li>
 *   <li>{@link #snapshot} is what a document is generated on and confirmed against (its fingerprint, the waiver rows
 *       it was computed with and every line's waiver lock key).</li>
 *   <li>Nothing here moves a price, rating, capital, routing, status or ECL figure.</li>
 * </ul>
 */
@Service
public class ChargesService {

    /** U4c: the basis charged on the facility's guarantee cover of record. */
    static final String COVER_BASIS = "PERCENT_OF_COVER";

    /** Every waiver write's lock: {@code <ref>/<facilityRef>/<chargeCode>}. */
    public static final String LOCK = KeyedLock.register("charge-waiver");

    static final String SUBJECT = "ChargeWaiver";
    public static final String SOURCE = "GET /decision/api/charges/{ref}";

    private final UpstreamClient upstream;
    private final ChargeWaiverRepository waivers;
    private final ActorDirectory directory;
    private final PersonGate persons;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;
    private final RestClient config;

    public ChargesService(UpstreamClient upstream, ChargeWaiverRepository waivers, ActorDirectory directory,
                          PersonGate persons, AuditService audit, KeyedLock keyedLock, PlatformTransactionManager txm,
                          @Value("${helix.charges.config-base-url:${helix.config-service.base-url}}") String configUrl) {
        this.upstream = upstream;
        this.waivers = waivers;
        this.directory = directory;
        this.persons = persons;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
        this.config = HelixRestClients.named("decision.charges.config")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(configUrl);
    }

    // ================================================================ the computed schedule

    /** One charge line on one facility. Money is null wherever it is not stated. */
    public record Line(Long facilityId, int ordinal, String facilityRef, String facilityType, BigDecimal facilityAmount,
                       String currency, String chargeCode, String label, String basis, Integer scheduleVersion,
                       String scheduleJurisdiction, boolean waivable, String taxCode, Integer taxVersion,
                       String taxJurisdiction, BigDecimal taxRate, String status, String reason, BigDecimal computed,
                       BigDecimal gross, Integer minorUnits, Map<String, Object> waiver, BigDecimal net, String taxBasis,
                       BigDecimal tax, BigDecimal total, String fingerprint, Long pendingWaiverId) {
        public boolean stated() {
            return "STATED".equals(status);
        }
    }

    /** The whole computation: the envelope's facts, the lines and the deal's waiver rows it read (id:status). */
    public record Computed(String reference, String jurisdiction, String segment, List<Line> lines, String waiverState) {
        public Line line(String facilityRef, String chargeCode) {
            for (Line l : lines) {
                if (l.facilityRef() != null && l.facilityRef().equalsIgnoreCase(facilityRef)
                        && l.chargeCode().equalsIgnoreCase(chargeCode)) return l;
            }
            return null;
        }
    }

    /** {@code GET /decision/api/charges/{ref}}: the lines, per-currency totals and one deal total only as stated. */
    public Map<String, Object> read(String reference) {
        return view(compute(reference));
    }

    /** The lines of the deal (strict reads; 404 for an unknown deal, 502 on an outage). Writes nothing. */
    public Computed compute(String reference) {
        DealEnvelopeDto env = upstream.envelope(reference);
        if (env == null) throw ApiException.notFound("No application: " + reference);
        String jur = blankToNull(env.jurisdiction());
        String segment = blankToNull(env.segment());
        Map<String, Map<String, Object>> schedules = resolve(mastersStrict(ChargeSchedulePolicy.SCHEDULE_TYPE), jur);
        Map<String, Map<String, Object>> taxes = resolve(mastersStrict(ChargeSchedulePolicy.TAX_TYPE), jur);
        List<ChargeWaiver> deal = waivers.findByApplicationReferenceOrderByIdAsc(reference);

        List<FacilityViewDto> facilities = new ArrayList<>(env.facilities() == null ? List.of() : env.facilities());
        facilities.sort(Comparator.comparingInt(FacilityViewDto::ordinal));
        // U4c: the covers are read (strictly, once) only when a PERCENT_OF_COVER schedule is in force; else no read.
        Map<Long, com.helix.decision.client.UpstreamClient.GuaranteeCoverDto> covers = new LinkedHashMap<>();
        boolean coverBasis = false;
        for (Map<String, Object> row : schedules.values()) {
            Map<String, Object> p = payload(row);
            if (ChargeSchedulePolicy.inForce(p) && COVER_BASIS.equals(String.valueOf(p.get("basis")))) coverBasis = true;
        }
        if (coverBasis) {
            for (var c : upstream.guaranteeCovers(reference)) {
                if (c.facilityId() == null) continue;
                // the cover of record wins; an excluded cover stands only for a facility with none of record
                if (c.excludedReason() == null) covers.put(c.facilityId(), c);
                else covers.putIfAbsent(c.facilityId(), c);
            }
        }
        List<Line> lines = new ArrayList<>();
        for (FacilityViewDto f : facilities) {
            DealSelector.Facts facts = DealSelector.Facts.of(jur, segment,
                    f.facilityType() == null ? List.of() : List.of(f.facilityType()), null, null, null, null);
            for (Map.Entry<String, Map<String, Object>> e : schedules.entrySet()) {
                Map<String, Object> row = e.getValue();
                Map<String, Object> payload = payload(row);
                if (!ChargeSchedulePolicy.inForce(payload)) continue;   // a retired record: no line, no fall-back
                Object when = payload.get("when");
                if (when instanceof Map<?, ?> w && !DealSelector.matches(castMap(w), facts)) continue;
                com.helix.decision.client.UpstreamClient.GuaranteeCoverDto cover = null;
                if (COVER_BASIS.equals(String.valueOf(payload.get("basis")))) {
                    // U4c: a line only for a facility whose cover of record is under the schedule's scheme
                    cover = covers.get(f.id());
                    if (cover == null || cover.schemeCode() == null
                            || !cover.schemeCode().equals(String.valueOf(payload.get("guaranteeScheme")))) continue;
                }
                lines.add(line(reference, f, e.getKey(), row, payload, taxes, jur, segment, deal, cover));
            }
        }
        return new Computed(reference, jur, segment, lines, waiverState(deal));
    }

    private Line line(String reference, FacilityViewDto f, String code, Map<String, Object> row,
                      Map<String, Object> payload, Map<String, Map<String, Object>> taxes, String jur, String segment,
                      List<ChargeWaiver> deal, com.helix.decision.client.UpstreamClient.GuaranteeCoverDto cover) {
        // The envelope's amount is a primitive: an absent amount arrives as 0, and origination refuses a facility amount
        // that is not positive, so 0 (or less) is a facility that states no amount (FACILITY_AMOUNT_NOT_STATED).
        BigDecimal amount = f.amount() > 0 ? BigDecimal.valueOf(f.amount()) : null;
        String currency = blankToNull(f.currency());
        if (cover != null) {   // U4c: a PERCENT_OF_COVER line is on the cover's own amount and currency
            amount = cover.amount() != null && cover.amount().signum() > 0 ? cover.amount() : null;
            currency = blankToNull(cover.currency());
        }
        Integer schedVersion = version(row);
        String schedJur = blankToNull(row.get("jurisdiction") == null ? null : String.valueOf(row.get("jurisdiction")));
        String taxCode = text(payload.get("taxCode"));
        boolean exempt = ChargeSchedulePolicy.TAX_EXEMPT.equals(taxCode);
        Map<String, Object> taxRow = taxCode == null || exempt ? null : taxes.get(taxCode);
        Integer taxVersion = taxRow == null ? null : version(taxRow);
        String taxJur = taxRow == null ? null
                : blankToNull(taxRow.get("jurisdiction") == null ? null : String.valueOf(taxRow.get("jurisdiction")));
        String fingerprint = fingerprint(f.reference(), amount, currency, f.facilityType(), segment, jur,
                code + "@" + schedVersion + "@" + (schedJur == null ? "" : schedJur)
                        + (cover == null ? "" : "|cover:" + cover.id() + "@" + cover.schemeVersion()),
                taxCode == null ? "-" : exempt ? ChargeSchedulePolicy.TAX_EXEMPT
                        : taxCode + "@" + taxVersion + "@" + (taxJur == null ? "" : taxJur));
        boolean waivable = Boolean.TRUE.equals(payload.get("waivable"));
        String label = String.valueOf(payload.get("label"));
        String basis = String.valueOf(payload.get("basis"));

        Long pending = null;
        ChargeWaiver approved = null;
        for (ChargeWaiver w : deal) {
            if (!w.getFacilityRef().equalsIgnoreCase(f.reference()) || !w.getChargeCode().equalsIgnoreCase(code)) continue;
            if ("PROPOSED".equals(w.getStatus())) pending = w.getId();
            // Ascending ids: the latest approved waiver that matches the line as it stands wins (the rule propose's
            // CHARGE_WAIVER_EXISTS uses); with none matching, the latest approved one, shown STALE.
            if ("APPROVED".equals(w.getStatus())
                    && (approved == null || !fingerprint.equals(approved.getLineFingerprint())
                        || fingerprint.equals(w.getLineFingerprint()))) {
                approved = w;
            }
        }

        ChargeEngine.Result r = ChargeEngine.gross(payload, amount, currency);
        BigDecimal taxRate = null;
        String status = r.status();
        String reason = r.reason();
        if (cover != null && cover.excludedReason() != null) {
            // U4c: the facility's confirmed cover is no longer of record; the fee on it is not stated, never dropped
            status = "NOT_STATED";
            reason = "GUARANTEE_COVER_NOT_OF_RECORD: cover #" + cover.id() + " under scheme " + cover.schemeCode()
                    + " is not counted (" + cover.excludedReason() + "), so the fee on it is not stated; propose and"
                    + " confirm the cover again";
        } else if (cover != null && !r.stated() && amount == null) {
            reason = "GUARANTEE_COVER_AMOUNT_NOT_STATED: guarantee cover #" + cover.id() + " states no amount above 0,"
                    + " so no charge is stated on it";
        }
        boolean rateInForce = taxRow != null && ChargeSchedulePolicy.inForce(payload(taxRow));
        String taxBasis = exempt ? "EXEMPT" : rateInForce ? "TAX_RATE" : "NOT_STATED";
        if (rateInForce) taxRate = ChargeSchedulePolicy.money(payload(taxRow).get("rate"));
        if (r.stated() && taxCode == null) {
            // Defence in depth only, not reachable today: the validator requires taxCode, and resolve() re-runs it on
            // every record it reads, so a stored schedule without taxCode is already refused there (409
            // CHARGE_MASTER_INVALID) before line() is reached. Should that gate ever be bypassed, an absent tax is
            // still NOT_STATED here, never 0.
            status = "NOT_STATED";
            reason = "TAX_CODE_NOT_STATED: the schedule of charge " + code + " states no taxCode (a TAX_RATE code or "
                    + ChargeSchedulePolicy.TAX_EXEMPT + "), so the tax and the total are not stated";
        } else if (r.stated() && !exempt && !rateInForce) {
            status = "NOT_STATED";
            reason = "TAX_RATE_NOT_STATED: tax code " + taxCode + " has no TAX_RATE in force for "
                    + (jur == null ? "this deal" : jur) + ", so the tax and the total are not stated (no rate is"
                    + " assumed)";
        }
        Map<String, Object> waiverView = null;
        BigDecimal net = null, tax = null, total = null;
        if (r.stated()) {
            net = r.gross();
            if (approved != null) {
                boolean applies = fingerprint.equals(approved.getLineFingerprint());
                waiverView = new LinkedHashMap<>();
                waiverView.put("id", approved.getId());
                waiverView.put("amount", displayAmount(approved.getAmount(), approved.getCurrency()));
                waiverView.put("state", applies ? "APPLIED" : "STALE");
                waiverView.put("approvedBy", approved.getDecidedBy());
                if (!applies) {
                    waiverView.put("note", "the charge line has moved since the waiver was approved (facility amount,"
                            + " currency, type, segment, jurisdiction or a master version), so it is not applied");
                }
                if (applies) net = r.gross().subtract(approved.getAmount()).setScale(r.minorUnits());
            }
            if (exempt) {
                tax = BigDecimal.ZERO.setScale(r.minorUnits());
                total = net;
            } else if (taxCode != null && taxRate != null) {
                tax = ChargeEngine.tax(net, taxRate, r.minorUnits());
                total = net.add(tax);
            }
        }
        return new Line(f.id(), f.ordinal(), f.reference(), f.facilityType(), amount, currency, code, label, basis,
                schedVersion, schedJur, waivable, taxCode, taxVersion, taxJur, taxRate, status, reason, r.computed(),
                r.gross(), r.minorUnits(), waiverView, net, taxBasis, tax, total, fingerprint, pending);
    }

    /** The JSON view of a computation. */
    Map<String, Object> view(Computed c) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", c.reference());
        out.put("jurisdiction", c.jurisdiction());
        out.put("segment", c.segment());
        List<Map<String, Object>> lines = new ArrayList<>();
        // per currency first: a NOT_STATED line makes its currency's totals null (never a partial sum)
        Map<String, List<Line>> byCcy = new TreeMap<>();
        boolean anyNotStated = false, anyNoCurrency = false;
        for (Line l : c.lines()) {
            lines.add(lineView(l));
            if (!l.stated()) anyNotStated = true;
            if (l.currency() == null) anyNoCurrency = true;
            else byCcy.computeIfAbsent(l.currency().toUpperCase(), k -> new ArrayList<>()).add(l);
        }
        out.put("lines", lines);
        List<Map<String, Object>> totals = new ArrayList<>();
        for (Map.Entry<String, List<Line>> e : byCcy.entrySet()) {
            Map<String, Object> t = new LinkedHashMap<>();
            t.put("currency", e.getKey());
            t.put("lines", e.getValue().size());
            boolean all = e.getValue().stream().allMatch(Line::stated);
            t.put("basis", all ? "STATED" : "NOT_STATED");
            t.put("gross", all ? sum(e.getValue(), Line::gross) : null);
            t.put("net", all ? sum(e.getValue(), Line::net) : null);
            t.put("tax", all ? sum(e.getValue(), Line::tax) : null);
            t.put("total", all ? sum(e.getValue(), Line::total) : null);
            if (!all) t.put("warning", "a charge line in " + e.getKey() + " is not stated, so its totals are not stated");
            totals.add(t);
        }
        out.put("totals", totals);
        Map<String, Object> deal = new LinkedHashMap<>();
        List<String> warnings = new ArrayList<>();
        if (c.lines().isEmpty()) {
            deal.put("amount", null);
            deal.put("currency", null);
            deal.put("basis", "NO_CHARGES");
            deal.put("note", "no charge schedule in force applies to this deal's facilities");
        } else if (anyNotStated || anyNoCurrency) {
            deal.put("amount", null);
            deal.put("currency", null);
            deal.put("basis", "NOT_STATED");
            warnings.add("at least one charge line is not stated, so the deal total is not stated");
        } else if (byCcy.size() > 1) {
            deal.put("amount", null);
            deal.put("currency", null);
            deal.put("basis", "MIXED_CURRENCY");
            warnings.add("the charges are in " + String.join(", ", byCcy.keySet()) + "; amounts in different"
                    + " currencies are never added, and nothing is converted");
        } else {
            Map<String, Object> only = totals.get(0);
            deal.put("amount", only.get("total"));
            deal.put("currency", only.get("currency"));
            deal.put("basis", "SINGLE_CURRENCY");
        }
        out.put("total", deal);
        out.put("warnings", warnings);
        out.put("deterministic", true);
        out.put("source", SOURCE.replace("{ref}", c.reference()));
        out.put("note", "Computed per main-line facility from the governed CHARGE_SCHEDULE and TAX_RATE masters"
                + " (HALF_UP in the facility's currency). A percent or slab charge is on the facility's current deal"
                + " amount, not the limit tree. Charges are not part of the price of record."
                // U4c (u4c-backend-7): only when a line is on a cover, so every other deal's note is byte-identical.
                + (c.lines().stream().anyMatch(l -> COVER_BASIS.equals(l.basis()))
                ? " A PERCENT_OF_COVER charge is on the facility's confirmed guarantee cover amount of record." : ""));
        return out;
    }

    private static Map<String, Object> lineView(Line l) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("facilityId", l.facilityId());
        m.put("facilityRef", l.facilityRef());
        m.put("facilityType", l.facilityType());
        m.put("facilityAmount", l.facilityAmount() == null ? null : l.facilityAmount().stripTrailingZeros().toPlainString());
        m.put("currency", l.currency());
        m.put("chargeCode", l.chargeCode());
        m.put("label", l.label());
        m.put("basis", l.basis());
        // the amount a percent / slab charge is on: the facility's current deal amount (origination), not the limit tree
        m.put("amountBasis", "FLAT".equals(l.basis()) ? null
                : COVER_BASIS.equals(l.basis()) ? "GUARANTEE_COVER_AMOUNT" : "FACILITY_DEAL_AMOUNT");
        Map<String, Object> sched = new LinkedHashMap<>();
        sched.put("code", l.chargeCode());
        sched.put("version", l.scheduleVersion());
        sched.put("jurisdiction", l.scheduleJurisdiction());
        m.put("schedule", sched);
        m.put("taxCode", l.taxCode());   // a TAX_RATE code, or EXEMPT (no TAX_RATE pinned)
        if (l.taxCode() == null || ChargeSchedulePolicy.TAX_EXEMPT.equals(l.taxCode())) {
            m.put("taxRate", null);
        } else {
            Map<String, Object> t = new LinkedHashMap<>();
            t.put("code", l.taxCode());
            t.put("version", l.taxVersion());
            t.put("jurisdiction", l.taxJurisdiction());
            t.put("rate", l.taxRate());
            m.put("taxRate", t);
        }
        m.put("waivable", l.waivable());
        m.put("status", l.status());
        m.put("reason", l.reason());
        m.put("gross", l.gross());
        m.put("waiver", l.waiver());
        m.put("pendingWaiverId", l.pendingWaiverId());
        m.put("net", l.net());
        m.put("taxBasis", l.taxBasis());
        m.put("tax", l.tax());
        m.put("total", l.total());
        m.put("fingerprint", l.fingerprint());
        return m;
    }

    private static BigDecimal sum(List<Line> lines, java.util.function.Function<Line, BigDecimal> f) {
        BigDecimal s = null;
        for (Line l : lines) {
            BigDecimal v = f.apply(l);
            if (v == null) return null;
            s = s == null ? v : s.add(v);
        }
        return s;
    }

    // ================================================================ waivers

    /** {@code POST /decision/api/charges/{ref}/waivers}. */
    public Map<String, Object> propose(String reference, String actor, Map<String, Object> body) {
        requireActor(actor, "propose a charge waiver");
        Map<String, Object> b = body == null ? Map.of() : body;
        String facilityRef = text(b.get("facilityRef"));
        String chargeCode = text(b.get("chargeCode"));
        String reason = text(b.get("reason"));
        if (facilityRef == null) throw ApiException.badRequest("facilityRef is required: the facility whose charge is waived");
        if (chargeCode == null) throw ApiException.badRequest("chargeCode is required: the charge being waived");
        if (reason == null) throw ApiException.badRequest("A reason is required to propose a charge waiver");
        if (reason.length() > 400) throw ApiException.badRequest("The reason may be at most 400 characters");
        BigDecimal amount;
        try {
            amount = b.get("amount") == null ? null : new BigDecimal(String.valueOf(b.get("amount")));
        } catch (NumberFormatException e) {
            amount = null;
        }
        if (amount == null || amount.signum() <= 0) {
            throw ApiException.badRequest("amount is required and must be above 0 (the part of the charge waived)");
        }
        // every remote read before the write transaction
        persons.requirePerson(actor, "proposing a charge waiver");
        directory.require(actor, ProtectedAction.CHARGE_WAIVER_PROPOSE);
        Computed c = compute(reference);
        Line line = c.line(facilityRef, chargeCode);
        if (line == null) {
            throw ApiException.notFound("The charges of " + reference + " list no charge " + chargeCode
                    + " on facility " + facilityRef);
        }
        if (!line.stated()) {
            throw ApiException.conflict("CHARGE_LINE_NOT_STATED: the charge " + chargeCode + " on " + facilityRef
                    + " is not stated (" + line.reason() + "), so nothing can be waived from it");
        }
        if (!line.waivable()) {
            throw ApiException.conflict("CHARGE_NOT_WAIVABLE: the schedule of charge " + chargeCode
                    + " does not allow a waiver");
        }
        if (amount.stripTrailingZeros().scale() > line.minorUnits()) {
            throw ApiException.badRequest("amount has more decimal places than " + line.currency() + " allows ("
                    + line.minorUnits() + ")");
        }
        if (amount.compareTo(line.gross()) > 0) {
            throw ApiException.badRequest("amount " + amount.toPlainString() + " is above the charge of "
                    + line.currency() + " " + line.gross().toPlainString());
        }
        final BigDecimal waived = amount;
        final String fac = line.facilityRef(), code = line.chargeCode();
        return tx.execute(st -> {
            keyedLock.lock(LOCK, lineKey(reference, fac, code));
            for (ChargeWaiver w : waivers.findByApplicationReferenceAndFacilityRefAndChargeCodeOrderByIdDesc(
                    reference, fac, code)) {
                if ("PROPOSED".equals(w.getStatus())) {
                    throw ApiException.conflict("CHARGE_WAIVER_PENDING: waiver " + w.getId() + " of charge " + code
                            + " on " + fac + " is already awaiting a decision");
                }
                if ("APPROVED".equals(w.getStatus()) && line.fingerprint().equals(w.getLineFingerprint())) {
                    throw ApiException.conflict("CHARGE_WAIVER_EXISTS: waiver " + w.getId() + " of charge " + code
                            + " on " + fac + " is approved and applies to the charge as it stands");
                }
            }
            ChargeWaiver w = new ChargeWaiver();
            w.setApplicationReference(reference);
            w.setFacilityRef(fac);
            w.setChargeCode(code);
            w.setScheduleVersion(line.scheduleVersion());
            w.setCurrency(line.currency());
            w.setAmount(waived);
            w.setLineFingerprint(line.fingerprint());
            w.setStatus("PROPOSED");
            w.setProposedBy(actor);
            w.setProposedAt(Instant.now());
            w.setProposalReason(reason);
            ChargeWaiver saved = waivers.save(w);
            String shown = displayAmount(waived, line.currency());
            audit.human(actor, "CHARGE_WAIVER_PROPOSED", SUBJECT, String.valueOf(saved.getId()),
                    "Proposed a waiver of %s %s of charge %s on %s (%s)".formatted(line.currency(),
                            shown, code, fac, reference),
                    Map.of("applicationReference", reference, "facilityRef", fac, "chargeCode", code,
                            "amount", shown, "currency", String.valueOf(line.currency()),
                            "lineFingerprint", line.fingerprint(), "reason", reason));
            return waiverView(saved);
        });
    }

    /** {@code POST /decision/api/charges/waivers/{id}/approve}. */
    public Map<String, Object> approve(Long id, String actor, Map<String, Object> body) {
        return decide(id, actor, body, true);
    }

    /** {@code POST /decision/api/charges/waivers/{id}/reject}. */
    public Map<String, Object> reject(Long id, String actor, Map<String, Object> body) {
        return decide(id, actor, body, false);
    }

    private Map<String, Object> decide(Long id, String actor, Map<String, Object> body, boolean approve) {
        String act = approve ? "approve a charge waiver" : "reject a charge waiver";
        requireActor(actor, act);
        String reason = text(body == null ? null : body.get("reason"));
        if (reason == null) throw ApiException.badRequest("A reason is required to " + act);
        if (reason.length() > 400) throw ApiException.badRequest("The reason may be at most 400 characters");
        persons.requirePerson(actor, approve ? "approving a charge waiver" : "rejecting a charge waiver");
        directory.require(actor, ProtectedAction.CHARGE_WAIVER_APPROVE);
        // The row's key parts, proposer and line only — never a status verdict (that is read under the lock).
        List<Object[]> ident = waivers.identityOf(id);
        if (ident.isEmpty()) throw ApiException.notFound("No charge waiver " + id);
        Object[] row = ident.get(0);
        String reference = String.valueOf(row[0]), fac = String.valueOf(row[1]), code = String.valueOf(row[2]);
        String proposer = String.valueOf(row[3]);
        if (ActorIdentity.same(actor, proposer)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' proposed charge waiver " + id + " and may not "
                    + (approve ? "approve" : "reject") + " it (segregation of duties)");
        }
        String rm = rmOfRecord(reference);
        if (ActorIdentity.same(actor, rm)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is the RM of record of " + reference
                    + " and may not decide a waiver of its charges");
        }
        Line line = approve ? compute(reference).line(fac, code) : null;
        return tx.execute(st -> {
            keyedLock.lock(LOCK, lineKey(reference, fac, code));
            ChargeWaiver w = waivers.findById(id).orElseThrow(() -> ApiException.notFound("No charge waiver " + id));
            if (!"PROPOSED".equals(w.getStatus())) {
                throw ApiException.conflict("CHARGE_WAIVER_DECIDED: charge waiver " + id + " is " + w.getStatus()
                        + ", no longer awaiting a decision");
            }
            if (approve && (line == null || !line.fingerprint().equals(w.getLineFingerprint()))) {
                throw ApiException.conflict("CHARGE_LINE_MOVED: the charge " + code + " on " + fac + " has moved since"
                        + " the waiver was proposed (facility amount, currency, type, segment, jurisdiction or a master"
                        + " version), so it cannot be approved; it stays PROPOSED and may be rejected");
            }
            w.setStatus(approve ? "APPROVED" : "REJECTED");
            w.setDecidedBy(actor);
            w.setDecidedAt(Instant.now());
            w.setDecisionReason(reason);
            ChargeWaiver saved = waivers.save(w);
            audit.human(actor, approve ? "CHARGE_WAIVER_APPROVED" : "CHARGE_WAIVER_REJECTED", SUBJECT,
                    String.valueOf(id), "%s the waiver of charge %s on %s (%s)".formatted(approve ? "Approved"
                            : "Rejected", code, fac, reference),
                    Map.of("applicationReference", reference, "facilityRef", fac, "chargeCode", code,
                            "proposedBy", proposer, "reason", reason));
            return waiverView(saved);
        });
    }

    /** {@code GET /decision/api/charges/{ref}/waivers}: every waiver of the deal, oldest first. */
    public List<Map<String, Object>> waiversOf(String reference) {
        return waivers.findByApplicationReferenceOrderByIdAsc(reference).stream().map(ChargesService::waiverView).toList();
    }

    static Map<String, Object> waiverView(ChargeWaiver w) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", w.getId());
        m.put("applicationReference", w.getApplicationReference());
        m.put("facilityRef", w.getFacilityRef());
        m.put("chargeCode", w.getChargeCode());
        m.put("scheduleVersion", w.getScheduleVersion());
        m.put("currency", w.getCurrency());
        m.put("amount", w.getAmount() == null ? null : displayAmount(w.getAmount(), w.getCurrency()));
        m.put("lineFingerprint", w.getLineFingerprint());
        m.put("status", w.getStatus());
        m.put("proposedBy", w.getProposedBy());
        m.put("proposedAt", w.getProposedAt() == null ? null : w.getProposedAt().toString());
        m.put("proposalReason", w.getProposalReason());
        m.put("decidedBy", w.getDecidedBy());
        m.put("decidedAt", w.getDecidedAt() == null ? null : w.getDecidedAt().toString());
        m.put("decisionReason", w.getDecisionReason());
        return m;
    }

    // ================================================================ documents

    /**
     * The charges a document is generated on and confirmed against: the read (its lines are what the letter prints),
     * its document fingerprint, the deal's waiver rows it was computed with, every line's waiver lock key and the lines
     * a waiver awaits a decision on. Remote reads (strict, as {@link #read}); writes nothing; never in a transaction.
     */
    public record Snapshot(String reference, Map<String, Object> read, String fingerprint, String waiverState,
                           List<String> lineKeys, List<String> pending) {
    }

    public Snapshot snapshot(String reference) {
        Computed c = compute(reference);
        Map<String, Object> v = view(c);
        List<String> keys = new ArrayList<>();
        List<String> pending = new ArrayList<>();
        for (Line l : c.lines()) {
            keys.add(lineKey(reference, l.facilityRef(), l.chargeCode()));
            if (l.pendingWaiverId() != null) {
                pending.add(l.chargeCode() + " on " + l.facilityRef() + " (waiver " + l.pendingWaiverId() + ")");
            }
        }
        return new Snapshot(reference, v, documentFingerprint(v), c.waiverState(), keys, pending);
    }

    /** The deal's waiver rows as a snapshot's lines see them NOW: their state and the lines a waiver awaits. */
    public record WaiversNow(String state, List<String> pending) {
    }

    /**
     * Read in the CALLER's transaction, after it took every {@link Snapshot#lineKeys()} under {@link #LOCK}: no waiver
     * of those lines can then be proposed or decided until it commits. Local rows only (no remote call).
     */
    public WaiversNow waiversNow(Snapshot s) {
        List<ChargeWaiver> rows = waivers.findByApplicationReferenceOrderByIdAsc(s.reference());
        Set<String> keys = new HashSet<>(s.lineKeys());
        List<String> pending = new ArrayList<>();
        for (ChargeWaiver w : rows) {
            if ("PROPOSED".equals(w.getStatus())
                    && keys.contains(lineKey(s.reference(), w.getFacilityRef(), w.getChargeCode()))) {
                pending.add(w.getChargeCode() + " on " + w.getFacilityRef() + " (waiver " + w.getId() + ")");
            }
        }
        return new WaiversNow(waiverState(rows), pending);
    }

    /**
     * The fingerprint of what a document states about the charges: per line (in the read's order) its facility, code,
     * line fingerprint (amount, currency, type, segment, jurisdiction and the schedule / tax pins), label, currency,
     * status, gross, waiver (id, state, amount), net, tax basis, tax and total. sha256 of {@code charges-document/1}.
     */
    @SuppressWarnings("unchecked")
    static String documentFingerprint(Map<String, Object> view) {
        StringBuilder canon = new StringBuilder("charges-document/1");
        for (Map<String, Object> l : (List<Map<String, Object>>) view.getOrDefault("lines", List.of())) {
            Map<String, Object> w = l.get("waiver") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
            canon.append('\n').append(String.join("|", plain(l.get("facilityRef")), plain(l.get("chargeCode")),
                    plain(l.get("fingerprint")), plain(l.get("label")), plain(l.get("currency")), plain(l.get("status")),
                    plain(l.get("gross")), plain(w.get("id")), plain(w.get("state")), plain(w.get("amount")),
                    plain(l.get("net")), plain(l.get("taxBasis")), plain(l.get("tax")), plain(l.get("total"))));
        }
        return sha256(canon.toString());
    }

    /** Every waiver write's lock key, and a document confirm's: {@code <ref>/<facilityRef>/<chargeCode>}. */
    static String lineKey(String reference, String facilityRef, String chargeCode) {
        return reference + "/" + facilityRef + "/" + chargeCode;
    }

    private static String waiverState(List<ChargeWaiver> rows) {
        StringBuilder sb = new StringBuilder();
        for (ChargeWaiver w : rows) sb.append(w.getId()).append(':').append(w.getStatus()).append(',');
        return sb.toString();
    }

    /**
     * A waiver amount as the charges table shows every amount: at its currency's minor units (a proposal never carries
     * more, so this never rounds); the amount as given when the currency's minor units are not stated.
     */
    static String displayAmount(BigDecimal amount, String currency) {
        try {
            return amount.setScale(RepaymentScheduleEngine.minorUnits(currency), RoundingMode.HALF_UP).toPlainString();
        } catch (ApiException e) {
            return amount.stripTrailingZeros().toPlainString();
        }
    }

    private static String plain(Object o) {
        return o == null ? "" : o instanceof BigDecimal b ? b.toPlainString() : String.valueOf(o);
    }

    // ================================================================ reads

    /** The RM of record, read strictly (502 when it cannot be read). */
    private String rmOfRecord(String reference) {
        String cpRef = upstream.creditInputs(reference).counterpartyRef();
        if (cpRef == null || cpRef.isBlank()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "the RM of record of " + reference + " cannot be read: the "
                    + "application names no counterparty");
        }
        return upstream.counterpartyByReference(cpRef).rmId();
    }

    /** A master type's ACTIVE records (maps carrying recordKey, jurisdiction, version, payload), read strictly. */
    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> mastersStrict(String type) {
        List<Map<String, Object>> rows;
        try {
            rows = config.get().uri("/api/masters/{t}", type).retrieve().body(List.class);
            if (rows == null) throw new IllegalStateException("config-service answered no list");
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service: " + UpstreamErrors.reason("config-service", e)
                    + " — the " + type + " master cannot be read, so no charge is stated");
        }
        return rows;
    }

    /**
     * For each code, the deal jurisdiction's record (in force or not) when it has one, else the global record; another
     * jurisdiction's record is never read. Each chosen record is validated again (409 when a stored record is invalid).
     */
    static Map<String, Map<String, Object>> resolve(List<Map<String, Object>> rows, String jurisdiction) {
        Map<String, Map<String, Object>> own = new TreeMap<>(), global = new TreeMap<>();
        for (Map<String, Object> r : rows) {
            String key = r.get("recordKey") == null ? null : String.valueOf(r.get("recordKey"));
            if (key == null) continue;
            String j = r.get("jurisdiction") == null ? null : String.valueOf(r.get("jurisdiction"));
            if (j == null || j.isBlank()) global.put(key, r);
            else if (jurisdiction != null && j.strip().equalsIgnoreCase(jurisdiction)) own.put(key, r);
        }
        Map<String, Map<String, Object>> out = new TreeMap<>(global);
        out.putAll(own);
        for (Map.Entry<String, Map<String, Object>> e : out.entrySet()) {
            String type = String.valueOf(e.getValue().get("masterType"));
            List<String> p = ChargeSchedulePolicy.problems(type, e.getKey(), payload(e.getValue()));
            if (!p.isEmpty()) {
                throw ApiException.conflict("CHARGE_MASTER_INVALID: the stored " + type + " record " + e.getKey()
                        + " does not pass its schema (" + String.join("; ", p) + "), so no charge is stated");
            }
        }
        return out;
    }

    // ================================================================ helpers

    static String fingerprint(String facilityRef, BigDecimal amount, String currency, String type, String segment,
                              String jurisdiction, String schedulePin, String taxPin) {
        String canon = String.join("|", "charges-line/1", String.valueOf(facilityRef),
                amount == null ? "" : amount.stripTrailingZeros().toPlainString(), String.valueOf(currency),
                String.valueOf(type), String.valueOf(segment), String.valueOf(jurisdiction), schedulePin, taxPin);
        return sha256(canon);
    }

    private static String sha256(String canon) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(canon.getBytes(StandardCharsets.UTF_8)));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> payload(Map<String, Object> row) {
        return row.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> castMap(Map<?, ?> m) {
        return (Map<String, Object>) m;
    }

    private static Integer version(Map<String, Object> row) {
        return row.get("version") instanceof Number n ? n.intValue() : null;
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.strip();
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).strip();
        return s.isEmpty() ? null : s;
    }

    private static void requireActor(String actor, String act) {
        if (ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor (a named person) is required to " + act);
        }
    }
}
