package com.helix.origination.service;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.charges.ChargeSchedulePolicy;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.facility.GuaranteeSchemePolicy;
import com.helix.common.policy.DealSelector;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.client.OriginationMasterClient.MasterRecordDto;
import com.helix.origination.entity.FacilityGuaranteeCover;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.entity.ProposedFacility;
import com.helix.origination.repo.FacilityGuaranteeCoverRepository;
import com.helix.origination.repo.ProposedFacilityRepository;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * U4 lane c: a governed guarantee scheme's cover on a facility, recorded BESIDE collateral.
 *
 * <p>Proposal ({@link ProtectedAction#GUARANTEE_COVER_PROPOSE}) and confirmation
 * ({@link ProtectedAction#GUARANTEE_COVER_CONFIRM}) are two named people, the confirmer never the proposer
 * ({@link ActorIdentity#same}). The scheme is read STRICTLY from config-service (an outage is 502 and nothing is
 * written) and re-validated on every read ({@link GuaranteeSchemePolicy#problems}: a failing record is held, 409
 * {@code GUARANTEE_SCHEME_INVALID}). The deal jurisdiction's record beats a global one of the same key. The cover is
 * evidenced by a served document of the application and follows the structure lock's own rule
 * ({@link OriginationService#assertStructureLockOpen}, checked before the transaction as {@link IslamicTermService}
 * does).</p>
 *
 * <p>Cover amount = min(coverPct × facility amount, cap) in the facility currency, HALF_UP to the currency's minor
 * units; a cap in another currency is refused (nothing is converted). Every write runs under
 * {@code KeyedLock("guarantee-cover", reference|facilityRef)} as the first statement of its transaction; at most one
 * PROPOSED cover per facility (the partial unique index is the backstop). Nothing here writes a figure, a status, a
 * collateral or a structure row: a cover reaches LGD only on a fresh rating under an LGD_MAP in force that declares
 * {@code guarantee_cover}, and its fee only through the charges schedule.</p>
 */
@Service
public class GuaranteeCoverService {

    static final String LOCK = KeyedLock.register("guarantee-cover");
    static final String LGD_EFFECT = "only through an LGD_MAP in force that declares guarantee_cover, on a fresh rating";
    static final String FEE = "on the deal's charges read";

    private final OriginationService origination;
    private final ProposedFacilityRepository facilities;
    private final FacilityGuaranteeCoverRepository covers;
    private final OriginationMasterClient masters;
    private final DocumentStoreService dms;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;
    private final ObjectMapper json;

    public GuaranteeCoverService(OriginationService origination, ProposedFacilityRepository facilities,
                                 FacilityGuaranteeCoverRepository covers, OriginationMasterClient masters,
                                 DocumentStoreService dms, ActorDirectory roles, AuditService audit, KeyedLock keyedLock,
                                 PlatformTransactionManager txm, ObjectMapper json) {
        this.origination = origination;
        this.facilities = facilities;
        this.covers = covers;
        this.masters = masters;
        this.dms = dms;
        this.roles = roles;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
        this.json = json;
    }

    // ================================================================ propose

    public Map<String, Object> propose(String reference, Long facilityId, Map<String, Object> body, String actor) {
        String who = person(actor, ProtectedAction.GUARANTEE_COVER_PROPOSE, "proposing a guarantee cover");
        Map<String, Object> req = body == null ? Map.of() : body;
        Object sc = req.get("schemeCode");
        if (sc == null || String.valueOf(sc).isBlank()) {
            throw ApiException.badRequest("schemeCode is required: the GUARANTEE_SCHEME whose cover is proposed");
        }
        String schemeCode = String.valueOf(sc).strip();
        Long sourceId = longOrNull(req.get("sourceDocumentId"));
        if (sourceId == null) {
            throw ApiException.badRequest("sourceDocumentId is required: the cover is evidenced by a served document of "
                    + "the application (the guarantee's sanction or certificate)");
        }
        for (String k : req.keySet()) {
            if (!List.of("schemeCode", "sourceDocumentId", "note").contains(k)) {
                throw ApiException.badRequest("'" + k + "' is not a guarantee cover field (allowed: note, schemeCode, "
                        + "sourceDocumentId); the cover amount is computed from the scheme, never entered");
            }
        }
        Object n = req.get("note");
        String note = n == null ? null : String.valueOf(n).strip();
        if (note != null && note.length() > 1000) note = note.substring(0, 1000);

        LoanApplication app = origination.get(reference);
        ProposedFacility f = facilityOf(app, facilityId);
        Scheme scheme = scheme(schemeCode, app);   // strict, before the transaction (502 on an outage)
        LocalDate today = LocalDate.now();
        String notInForce = GuaranteeSchemePolicy.notInForce(scheme.payload(), today);
        if (notInForce != null) {
            throw ApiException.conflict("GUARANTEE_SCHEME_NOT_IN_FORCE: scheme " + schemeCode + " v" + scheme.version()
                    + " is not in force (" + notInForce + "); nothing was recorded");
        }
        Computed c = compute(app, f, scheme);
        StoredDocument source = servedSource(reference, sourceId);
        origination.assertStructureLockOpen(reference);   // the structure lock's own rule, outside the transaction

        final String finalNote = note;
        FacilityGuaranteeCover saved;
        try {
            saved = tx.execute(s -> {
                keyedLock.lock(LOCK, reference + "|" + f.getReference());   // first statement of the transaction
                for (FacilityGuaranteeCover r : covers.findByApplicationReferenceAndFacilityIdOrderByIdAsc(reference,
                        f.getId())) {
                    if (FacilityGuaranteeCover.PROPOSED.equals(r.getStatus())) throw pending(reference, f, r.getId());
                }
                FacilityGuaranteeCover g = new FacilityGuaranteeCover();
                g.setApplicationReference(reference);
                g.setFacilityId(f.getId());
                g.setFacilityRef(f.getReference());
                g.setSchemeCode(schemeCode);
                g.setSchemeVersion(scheme.version());
                g.setSchemeJurisdiction(scheme.jurisdiction());
                g.setCoverPct(c.coverPct());
                g.setCapAmount(c.capAmount());
                g.setCapCurrency(c.capCurrency());
                g.setFacilityAmount(c.facilityAmount());
                g.setFacilityCurrency(c.currency());
                g.setCoverAmount(c.coverAmount());
                g.setCurrency(c.currency());
                g.setEligibilityBasis(c.eligibilityBasis());
                g.setSourceDocumentId(source.getId());
                g.setSourceSha256(source.getSha256());
                g.setStatus(FacilityGuaranteeCover.PROPOSED);
                g.setProposedBy(who);
                g.setProposedAt(Instant.now());
                g.setNote(finalNote);
                FacilityGuaranteeCover out = covers.save(g);
                audit.human(who, "GUARANTEE_COVER_PROPOSED", "Application", reference,
                        "Guarantee cover under scheme " + schemeCode + " v" + scheme.version() + " proposed for "
                                + f.getReference() + " (" + c.coverAmount().toPlainString() + " " + c.currency()
                                + ") from document #" + source.getId()
                                + "; it counts only once a different person confirms it", detail(out));
                return out;
            });
        } catch (DataIntegrityViolationException e) {
            throw ApiException.conflict("GUARANTEE_COVER_PENDING: a proposed guarantee cover for " + f.getReference()
                    + " of " + reference + " is already open (confirm or withdraw it first); nothing was recorded");
        }
        return view(saved);
    }

    // ================================================================ confirm

    public Map<String, Object> confirm(String reference, Long facilityId, Long coverId, String actor) {
        String who = person(actor, ProtectedAction.GUARANTEE_COVER_CONFIRM, "confirming a guarantee cover");
        LoanApplication app = origination.get(reference);
        ProposedFacility f = facilityOf(app, facilityId);
        FacilityGuaranteeCover pre = coverOf(reference, facilityId, coverId);
        if (ActorIdentity.same(who, pre.getProposedBy())) {
            throw ApiException.forbiddenAutonomy("'" + who + "' proposed guarantee cover #" + coverId + "; it is "
                    + "confirmed by a different person (maker-checker)");
        }
        Scheme scheme = scheme(pre.getSchemeCode(), app);   // strict re-read
        if (scheme.version() != pre.getSchemeVersion()
                || !Objects.equals(scheme.jurisdiction(), pre.getSchemeJurisdiction())) {
            throw ApiException.conflict("GUARANTEE_SCHEME_MOVED: scheme " + pre.getSchemeCode() + " was v"
                    + pre.getSchemeVersion() + (pre.getSchemeJurisdiction() == null ? "" : " (" + pre.getSchemeJurisdiction() + ")")
                    + " when the cover was proposed and is v" + scheme.version()
                    + (scheme.jurisdiction() == null ? "" : " (" + scheme.jurisdiction() + ")")
                    + " now; propose the cover again under the scheme in force. Nothing was confirmed");
        }
        String notInForce = GuaranteeSchemePolicy.notInForce(scheme.payload(), LocalDate.now());
        if (notInForce != null) {
            throw ApiException.conflict("GUARANTEE_SCHEME_NOT_IN_FORCE: scheme " + pre.getSchemeCode() + " is not in "
                    + "force (" + notInForce + "); nothing was confirmed");
        }
        String moved = facilityMoved(pre, f);
        if (moved != null) {
            throw ApiException.conflict("GUARANTEE_COVER_STALE: " + moved + " since cover #" + coverId + " was "
                    + "computed; propose the cover again. Nothing was confirmed");
        }
        servedSource(reference, pre.getSourceDocumentId());
        origination.assertStructureLockOpen(reference);

        FacilityGuaranteeCover confirmed = tx.execute(s -> {
            keyedLock.lock(LOCK, reference + "|" + f.getReference());   // first statement of the transaction
            List<FacilityGuaranteeCover> rows =
                    covers.findByApplicationReferenceAndFacilityIdOrderByIdAsc(reference, facilityId);
            FacilityGuaranteeCover g = rows.stream().filter(r -> Objects.equals(r.getId(), coverId)).findFirst()
                    .orElseThrow(() -> ApiException.notFound("No guarantee cover #" + coverId + " on " + reference));
            if (!FacilityGuaranteeCover.PROPOSED.equals(g.getStatus())) {
                throw ApiException.conflict("GUARANTEE_COVER_NOT_PROPOSED: guarantee cover #" + coverId + " is "
                        + g.getStatus() + "; only a PROPOSED cover is confirmed, and a confirmed cover is never edited");
            }
            // The facility is re-read under the lock: an edit since the pre-check is caught here, not confirmed.
            ProposedFacility now0 = facilities.findById(facilityId).orElse(null);
            String movedNow = now0 == null ? "facility " + g.getFacilityRef() + " is no longer on the deal"
                    : facilityMoved(g, now0);
            if (movedNow != null) {
                throw ApiException.conflict("GUARANTEE_COVER_STALE: " + movedNow + " since cover #" + coverId + " was "
                        + "computed; propose the cover again. Nothing was confirmed");
            }
            Instant now = Instant.now();
            for (FacilityGuaranteeCover r : rows) {
                if (FacilityGuaranteeCover.CONFIRMED.equals(r.getStatus())) {
                    r.setStatus(FacilityGuaranteeCover.SUPERSEDED);
                    r.setSupersededBy(g.getId());
                    covers.save(r);
                }
            }
            g.setStatus(FacilityGuaranteeCover.CONFIRMED);
            g.setConfirmedBy(who);
            g.setConfirmedAt(now);
            FacilityGuaranteeCover out = covers.save(g);
            audit.human(who, "GUARANTEE_COVER_CONFIRMED", "Application", reference,
                    "Guarantee cover #" + g.getId() + " of " + g.getFacilityRef() + " under scheme " + g.getSchemeCode()
                            + " v" + g.getSchemeVersion() + " confirmed (" + g.getCoverAmount().toPlainString() + " "
                            + g.getCurrency() + "), proposed by " + g.getProposedBy(), detail(out));
            return out;
        });
        return view(confirmed);
    }

    // ================================================================ withdraw

    public Map<String, Object> withdraw(String reference, Long facilityId, Long coverId, Map<String, Object> body,
                                        String actor) {
        String who = personEither(actor);
        Object r = body == null ? null : body.get("reason");
        String reason = r == null ? null : String.valueOf(r).strip();
        if (reason == null || reason.length() < 5) {
            throw ApiException.badRequest("reason is required (at least 5 characters): a withdrawn cover says why");
        }
        String why = reason.length() > 1000 ? reason.substring(0, 1000) : reason;
        LoanApplication app = origination.get(reference);
        ProposedFacility f = facilityOf(app, facilityId);
        coverOf(reference, facilityId, coverId);
        origination.assertStructureLockOpen(reference);

        FacilityGuaranteeCover out = tx.execute(s -> {
            keyedLock.lock(LOCK, reference + "|" + f.getReference());   // first statement of the transaction
            FacilityGuaranteeCover g = covers.findById(coverId)
                    .orElseThrow(() -> ApiException.notFound("No guarantee cover #" + coverId + " on " + reference));
            if (!FacilityGuaranteeCover.PROPOSED.equals(g.getStatus())
                    && !FacilityGuaranteeCover.CONFIRMED.equals(g.getStatus())) {
                throw ApiException.conflict("GUARANTEE_COVER_NOT_OPEN: guarantee cover #" + coverId + " is "
                        + g.getStatus() + "; only a PROPOSED or CONFIRMED cover is withdrawn");
            }
            String before = g.getStatus();
            g.setStatus(FacilityGuaranteeCover.WITHDRAWN);
            g.setWithdrawnBy(who);
            g.setWithdrawnAt(Instant.now());
            g.setWithdrawReason(why);
            FacilityGuaranteeCover saved = covers.save(g);
            Map<String, Object> d = detail(saved);
            d.put("statusBefore", before);
            d.put("reason", why);
            audit.human(who, "GUARANTEE_COVER_WITHDRAWN", "Application", reference,
                    "Guarantee cover #" + g.getId() + " of " + g.getFacilityRef() + " withdrawn (was " + before + "): "
                            + why, d);
            return saved;
        });
        return view(out);
    }

    // ================================================================ reads

    /** One facility's cover of record (the latest CONFIRMED row, or null) and its whole history, oldest first. */
    public Map<String, Object> forFacility(String reference, Long facilityId) {
        LoanApplication app = origination.get(reference);
        ProposedFacility f = facilityOf(app, facilityId);
        List<FacilityGuaranteeCover> rows = covers.findByApplicationReferenceAndFacilityIdOrderByIdAsc(reference,
                facilityId);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("facilityId", f.getId());
        out.put("facilityRef", f.getReference());
        FacilityGuaranteeCover rec = ofRecord(rows);
        out.put("coverOfRecord", rec == null ? null : view(rec));
        out.put("status", rec == null ? "NOT_STATED" : "STATED");
        if (rec == null) {
            out.put("reason", "No guarantee cover is confirmed for " + f.getReference()
                    + ": one person proposes it from the guarantee's evidence and another confirms it.");
        } else {
            String moved = facilityMoved(rec, f);
            if (moved != null) out.put("excludedFromDeal", "FACILITY_MOVED: " + moved);
        }
        out.put("history", rows.stream().map(GuaranteeCoverService::view).toList());
        return out;
    }

    /**
     * The deal's covers of record, read STRICTLY by risk (LGD, only under a pack declaring the block) and decision (the
     * charges): for each facility still on the deal, its latest CONFIRMED cover. A cover whose facility was removed, or
     * whose facility amount or currency moved since it was computed, is listed under {@code excluded}.
     */
    public Map<String, Object> forDeal(String reference) {
        LoanApplication app = origination.get(reference);
        Map<Long, ProposedFacility> onDeal = new LinkedHashMap<>();
        for (ProposedFacility f : facilities.findByApplicationIdOrderByOrdinalAsc(app.getId())) onDeal.put(f.getId(), f);
        Map<Long, List<FacilityGuaranteeCover>> byFacility = new LinkedHashMap<>();
        for (FacilityGuaranteeCover r : covers.findByApplicationReferenceOrderByIdAsc(reference)) {
            byFacility.computeIfAbsent(r.getFacilityId(), k -> new ArrayList<>()).add(r);
        }
        List<Map<String, Object>> ofRecord = new ArrayList<>();
        List<Map<String, Object>> excluded = new ArrayList<>();
        for (Map.Entry<Long, List<FacilityGuaranteeCover>> e : byFacility.entrySet()) {
            FacilityGuaranteeCover rec = ofRecord(e.getValue());
            if (rec == null) continue;
            ProposedFacility f = onDeal.get(e.getKey());
            if (f == null) {
                excluded.add(excluded(rec, "FACILITY_REMOVED", "facility " + rec.getFacilityRef()
                        + " is no longer on the deal"));
                continue;
            }
            String moved = facilityMoved(rec, f);
            if (moved != null) {
                excluded.add(excluded(rec, "FACILITY_MOVED", moved));
                continue;
            }
            Map<String, Object> v = view(rec);
            v.put("lgdEffect", LGD_EFFECT);
            v.put("fee", FEE);
            ofRecord.add(v);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("coversOfRecord", ofRecord);
        out.put("excluded", excluded);
        return out;
    }

    // ================================================================ the scheme and the arithmetic

    record Scheme(String code, int version, String jurisdiction, Map<String, Object> payload) {
    }

    record Computed(BigDecimal coverPct, BigDecimal capAmount, String capCurrency, BigDecimal facilityAmount,
                    String currency, BigDecimal coverAmount, String capBasis, String eligibilityBasis) {
    }

    /**
     * The scheme record of {@code code} for the deal: the deal jurisdiction's record beats a global one. Unknown 404;
     * held only for another jurisdiction 409 OUT_OF_SCOPE; a record failing its schema NOW 409 INVALID.
     */
    private Scheme scheme(String code, LoanApplication app) {
        List<MasterRecordDto> all = masters.listActiveStrict(GuaranteeSchemePolicy.TYPE);
        MasterRecordDto own = null, global = null;
        List<String> others = new ArrayList<>();
        for (MasterRecordDto r : all) {
            if (r.recordKey() == null || !r.recordKey().equals(code)) continue;
            String j = r.jurisdiction();
            if (j == null || j.isBlank()) global = r;
            else if (j.equalsIgnoreCase(app.getJurisdiction())) own = r;
            else others.add(j);
        }
        MasterRecordDto chosen = own != null ? own : global;
        if (chosen == null) {
            if (!others.isEmpty()) {
                throw ApiException.conflict("GUARANTEE_SCHEME_OUT_OF_SCOPE: scheme " + code + " is held only for "
                        + HumanText.sorted(others) + ", not for " + app.getJurisdiction() + " (the deal's jurisdiction); "
                        + "nothing was recorded");
            }
            throw ApiException.notFound("No GUARANTEE_SCHEME '" + code + "' is held");
        }
        List<String> problems = GuaranteeSchemePolicy.problems(chosen.recordKey(), chosen.payload());
        if (!problems.isEmpty()) {
            throw ApiException.conflict("GUARANTEE_SCHEME_INVALID: scheme " + code + " v" + chosen.version()
                    + " does not pass its schema now (" + HumanText.list(problems) + "), so it is held and not used");
        }
        String j = chosen.jurisdiction() == null || chosen.jurisdiction().isBlank() ? null : chosen.jurisdiction();
        return new Scheme(code, chosen.version(), j, chosen.payload());
    }

    private Computed compute(LoanApplication app, ProposedFacility f, Scheme scheme) {
        String currency = f.getCurrency() == null ? null : f.getCurrency().strip();
        if (!(f.getAmount() > 0) || Double.isInfinite(f.getAmount())) {
            throw ApiException.conflict("FACILITY_AMOUNT_NOT_STATED: facility " + f.getReference() + " states no "
                    + "positive amount, so no cover can be computed; nothing was recorded");
        }
        Integer minor = ChargeSchedulePolicy.minorUnits(currency);
        if (minor == null) {
            throw ApiException.conflict("FACILITY_CURRENCY_NOT_STATED: facility " + f.getReference() + " states no "
                    + "ISO currency with minor units (" + (currency == null ? "none" : currency) + "), so no cover can "
                    + "be computed; nothing was recorded");
        }
        Map<String, Object> eligibility = GuaranteeSchemePolicy.eligibility(scheme.payload());
        DealSelector.Facts facts = DealSelector.Facts.of(app.getJurisdiction(), app.getSegment(),
                List.of(f.getFacilityType()), app.getScheme(), app.getSector(), f.getAmount(), currency);
        String miss = DealSelector.mismatch(eligibility, facts);
        if (miss != null) {
            throw ApiException.conflict("GUARANTEE_SCHEME_NOT_ELIGIBLE: " + miss + " (scheme " + scheme.code()
                    + ", facility " + f.getReference() + "); nothing was recorded");
        }
        BigDecimal capAmount = GuaranteeSchemePolicy.capAmount(scheme.payload());
        String capCurrency = GuaranteeSchemePolicy.capCurrency(scheme.payload());
        if (capAmount != null && !capCurrency.equalsIgnoreCase(currency)) {
            throw ApiException.conflict("GUARANTEE_SCHEME_CURRENCY_MISMATCH: scheme " + scheme.code() + "'s cap is in "
                    + capCurrency + " and facility " + f.getReference() + " is in " + currency
                    + " (nothing is converted); nothing was recorded");
        }
        BigDecimal pct = GuaranteeSchemePolicy.coverPct(scheme.payload()).setScale(4, RoundingMode.UNNECESSARY);
        BigDecimal amount = BigDecimal.valueOf(f.getAmount());
        BigDecimal raw = pct.multiply(amount);
        String capBasis = "NO_CAP";
        BigDecimal cover = raw;
        if (capAmount != null) {
            if (raw.compareTo(capAmount) > 0) {
                cover = capAmount;
                capBasis = "CAPPED";
            } else {
                capBasis = "UNCAPPED";
            }
        }
        cover = cover.setScale(minor, RoundingMode.HALF_UP);
        Map<String, Object> basis = new LinkedHashMap<>();
        basis.put("selector", eligibility == null ? null : eligibility);
        basis.put("verdict", eligibility == null ? "NO_ELIGIBILITY_STATED" : "ELIGIBLE");
        basis.put("capBasis", capBasis);
        return new Computed(pct, capAmount, capCurrency, amount.setScale(4, RoundingMode.HALF_UP), currency, cover,
                capBasis, write(basis));
    }

    // ================================================================ helpers

    /** Why the facility's amount or currency moved since the cover was computed on it, or null. */
    private static String facilityMoved(FacilityGuaranteeCover c, ProposedFacility f) {
        BigDecimal now = BigDecimal.valueOf(f.getAmount()).setScale(4, RoundingMode.HALF_UP);
        String ccy = f.getCurrency() == null ? null : f.getCurrency().strip();
        if (c.getFacilityAmount().compareTo(now) != 0) {
            return "facility " + c.getFacilityRef() + "'s amount moved from " + c.getFacilityAmount().toPlainString()
                    + " to " + now.toPlainString();
        }
        if (!Objects.equals(c.getFacilityCurrency(), ccy)) {
            return "facility " + c.getFacilityRef() + "'s currency moved from " + c.getFacilityCurrency() + " to " + ccy;
        }
        return null;
    }

    private static FacilityGuaranteeCover ofRecord(List<FacilityGuaranteeCover> rows) {
        FacilityGuaranteeCover rec = null;
        for (FacilityGuaranteeCover r : rows) if (FacilityGuaranteeCover.CONFIRMED.equals(r.getStatus())) rec = r;
        return rec;
    }

    private static Map<String, Object> excluded(FacilityGuaranteeCover c, String code, String why) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", c.getId());
        m.put("facilityId", c.getFacilityId());
        m.put("facilityRef", c.getFacilityRef());
        m.put("schemeCode", c.getSchemeCode());
        m.put("schemeVersion", c.getSchemeVersion());
        m.put("reason", code);
        m.put("detail", why);
        return m;
    }

    private FacilityGuaranteeCover coverOf(String reference, Long facilityId, Long coverId) {
        return covers.findById(coverId)
                .filter(c -> reference.equals(c.getApplicationReference()) && Objects.equals(facilityId, c.getFacilityId()))
                .orElseThrow(() -> ApiException.notFound("No guarantee cover #" + coverId + " on facility #" + facilityId
                        + " of " + reference));
    }

    private static ApiException pending(String reference, ProposedFacility f, Long openId) {
        return ApiException.conflict("GUARANTEE_COVER_PENDING: guarantee cover #" + openId + " for " + f.getReference()
                + " of " + reference + " is already proposed (confirm or withdraw it first); nothing was recorded");
    }

    private String person(String actor, ProtectedAction action, String act) {
        String who = personOnly(actor, act);
        roles.require(who, action);
        return who;
    }

    /** Withdraw: a person holding either cover action. */
    private String personEither(String actor) {
        String who = personOnly(actor, "withdrawing a guarantee cover");
        try {
            roles.require(who, ProtectedAction.GUARANTEE_COVER_PROPOSE);
        } catch (ApiException e) {
            if (e.getStatus() != org.springframework.http.HttpStatus.FORBIDDEN) throw e;
            roles.require(who, ProtectedAction.GUARANTEE_COVER_CONFIRM);
        }
        return who;
    }

    private String personOnly(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        }
        String who = actor.strip();
        PrincipalKind kind = roles.principalKind(who);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy(act + " is a person's act; '" + who + "' is "
                    + (kind == null ? "of unknown kind (the directory cannot answer)" : "a " + kind.name()));
        }
        return who;
    }

    private ProposedFacility facilityOf(LoanApplication app, Long facilityId) {
        ProposedFacility f = facilityId == null ? null : facilities.findById(facilityId).orElse(null);
        if (f == null || !Objects.equals(f.getApplicationId(), app.getId())) {
            throw ApiException.notFound("No facility #" + facilityId + " on " + app.getReference());
        }
        return f;
    }

    private StoredDocument servedSource(String reference, Long id) {
        StoredDocument d;
        try {
            d = dms.metadata(id);
        } catch (ApiException e) {
            if (e.getStatus() != org.springframework.http.HttpStatus.NOT_FOUND) throw e;
            throw notServed(id, reference, "no such document is held");
        }
        if (!"Application".equals(d.getSubjectType()) || !reference.equals(d.getSubjectRef())) {
            throw notServed(id, reference, "it belongs to "
                    + (d.getSubjectRef() == null ? "no subject" : d.getSubjectType() + " " + d.getSubjectRef()));
        }
        String why = dms.notServedBecause(id);
        if (why != null) throw notServed(id, reference, why);
        return d;
    }

    private static ApiException notServed(Long id, String reference, String why) {
        return ApiException.conflict("GUARANTEE_COVER_SOURCE_NOT_SERVED: document " + id + " is not a served document "
                + "of " + reference + " (" + why + "). A cover is evidenced by the deal's own stored guarantee document; "
                + "nothing was recorded");
    }

    private static Long longOrNull(Object v) {
        if (v == null) return null;
        if (v instanceof Number n) return n.longValue();
        try {
            return Long.parseLong(String.valueOf(v).strip());
        } catch (NumberFormatException e) {
            throw ApiException.badRequest("sourceDocumentId '" + v + "' is not a document id");
        }
    }

    private String write(Map<String, Object> m) {
        try {
            return json.writeValueAsString(m);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException(e);
        }
    }

    private Map<String, Object> detail(FacilityGuaranteeCover c) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("coverId", c.getId());
        d.put("facilityRef", c.getFacilityRef());
        d.put("schemeCode", c.getSchemeCode());
        d.put("schemeVersion", c.getSchemeVersion());
        d.put("coverAmount", c.getCoverAmount().toPlainString());
        d.put("currency", c.getCurrency());
        d.put("sourceDocumentId", c.getSourceDocumentId());
        d.put("sourceSha256", c.getSourceSha256());
        d.put("proposedBy", c.getProposedBy());
        if (c.getConfirmedBy() != null) d.put("confirmedBy", c.getConfirmedBy());
        return d;
    }

    private static final ObjectMapper VIEW_JSON = new ObjectMapper();

    @SuppressWarnings("unchecked")
    private static Object parse(String text) {
        if (text == null) return null;
        try {
            return VIEW_JSON.readValue(text, Map.class);
        } catch (JsonProcessingException e) {
            return null;
        }
    }

    static Map<String, Object> view(FacilityGuaranteeCover c) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("id", c.getId());
        v.put("applicationReference", c.getApplicationReference());
        v.put("facilityId", c.getFacilityId());
        v.put("facilityRef", c.getFacilityRef());
        v.put("schemeCode", c.getSchemeCode());
        v.put("schemeVersion", c.getSchemeVersion());
        v.put("schemeJurisdiction", c.getSchemeJurisdiction());
        v.put("coverPct", c.getCoverPct());
        v.put("capAmount", c.getCapAmount());
        v.put("capCurrency", c.getCapCurrency());
        v.put("capBasis", c.getCapAmount() == null ? "NO_CAP"
                : c.getCoverPct().multiply(c.getFacilityAmount()).compareTo(c.getCapAmount()) > 0 ? "CAPPED" : "UNCAPPED");
        v.put("facilityAmount", c.getFacilityAmount());
        v.put("facilityCurrency", c.getFacilityCurrency());
        v.put("amount", c.getCoverAmount());
        v.put("currency", c.getCurrency());
        v.put("eligibilityBasis", parse(c.getEligibilityBasis()));
        v.put("sourceDocumentId", c.getSourceDocumentId());
        v.put("sourceSha256", c.getSourceSha256());
        v.put("status", c.getStatus());
        v.put("proposedBy", c.getProposedBy());
        v.put("proposedAt", c.getProposedAt() == null ? null : c.getProposedAt().toString());
        v.put("confirmedBy", c.getConfirmedBy());
        v.put("confirmedAt", c.getConfirmedAt() == null ? null : c.getConfirmedAt().toString());
        v.put("withdrawnBy", c.getWithdrawnBy());
        v.put("withdrawnAt", c.getWithdrawnAt() == null ? null : c.getWithdrawnAt().toString());
        v.put("withdrawReason", c.getWithdrawReason());
        v.put("supersededBy", c.getSupersededBy());
        v.put("note", c.getNote());
        return v;
    }
}
