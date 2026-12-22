package com.helix.decision.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.autodecision.AutoDecisionEvaluator;
import com.helix.common.autodecision.AutoDecisionPolicyValidator;
import com.helix.common.eligibility.EligibilityEvaluator;
import com.helix.common.eligibility.EligibilityPolicySchema;
import com.helix.common.http.HelixRestClients;
import com.helix.common.policy.DealSelector;
import com.helix.common.policy.ReasonCodes;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.taxonomy.StandardRatios;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.entity.AutoDecisionQuote;
import com.helix.decision.repo.AutoDecisionQuoteRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.regex.Pattern;

/**
 * BDB week 3, lane b (H.7) — the INDICATIVE quote of the automated decision lane: what the policy in force would say on
 * figures a person enters before any deal exists. Deterministic, recorded, and never a decision.
 *
 * <ul>
 *   <li>Every figure is ENTERED; every evidence item the scheme requires is TO_BE_EVIDENCED, never true (an evidence
 *       flag in the request is 400).</li>
 *   <li>The jurisdiction's ACTIVE ELIGIBILITY_POLICY records and the AUTO_DECISION_POLICY in force are read strictly
 *       (502 on an outage, nothing recorded). The same {@link AutoDecisionEvaluator} rule set as the route runs, through
 *       {@link AutoDecisionEvaluator#quote}.</li>
 *   <li>INDICATIVE_DECLINE (DECLINE_ONLY / APPROVE_AND_DECLINE, a decline rule holds or a HARD eligibility rule fails;
 *       the DECLINE_REASON customer text of ACTIVE codes only), INDICATIVE_APPROVE (only under APPROVE_AND_DECLINE, every
 *       eligibility rule passed), else REFER with the reason.</li>
 *   <li>One append-only {@link AutoDecisionQuote} row, reference {@code "ADQ-" + id}, and one HUMAN
 *       {@code AUTO_DECISION_QUOTED} audit event. Nothing else is written: no credit decision, no automated-decision row,
 *       no eligibility assessment, no outbox row, no notice.</li>
 * </ul>
 */
@Service
public class AutoDecisionQuoteService {

    static final String INDICATIVE_APPROVE = "INDICATIVE_APPROVE";
    static final String INDICATIVE_DECLINE = "INDICATIVE_DECLINE";
    static final String REFER = "REFER";

    /** The request's keys (anything else is 400). */
    static final Set<String> KEYS = Set.of("jurisdiction", "currency", "amount", "segment", "scheme", "facilityType",
            "sector", "tenorMonths", "collateralValue", "secured", "collateralType", "ratios", "rating", "subjectRef");
    static final Set<String> RATING_KEYS = Set.of("grade", "pd");
    /** Evidence is shown on a deal of record, never entered: each is named in a 400. */
    static final Set<String> EVIDENCE_FLAGS;
    static {
        Set<String> s = new LinkedHashSet<>(AutoDecisionPolicyValidator.EVIDENCE);
        s.addAll(List.of("rating.confirmed", "rating.overridden", "confirmed", "overridden", "evidence"));
        EVIDENCE_FLAGS = Set.copyOf(s);
    }
    /**
     * Review b-governance-2 (the conservative option): a quote's optional {@code subjectRef} is a HELIX reference in the
     * exact shape helix-common {@code References} generates — a counterparty or prospect {@code CP-XXXXXXXX}, a group
     * {@code GRP-CP-XXXXXXXX}, a deal {@code HLX-YYYY-XXXXXX} (its alphabet: no I, O, 0 or 1). The earlier free pattern
     * also took a dotted name, a PAN, an Aadhaar or a mobile number, which this table must never hold: it is
     * append-only and declared in no personal-data catalog. The shape is checked, not resolved against the owners.
     */
    static final Pattern SUBJECT_REF = Pattern.compile(
            "(?:GRP-)?CP-[A-HJ-NP-Z2-9]{8}|HLX-[0-9]{4}-[A-HJ-NP-Z2-9]{6}");

    private final AutoDecisionQuoteRepository quotes;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final ReasonCodeGuard reasonCodes;
    private final PrintService print;
    private final TransactionTemplate tx;
    private final RestClient config;
    private final ObjectMapper canonical = new ObjectMapper().configure(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS, true);

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private AutoDecisionControlService control;

    public AutoDecisionQuoteService(AutoDecisionQuoteRepository quotes, ActorDirectory directory, AuditService audit,
                                    ReasonCodeGuard reasonCodes, PrintService print, PlatformTransactionManager txm,
                                    @Value("${helix.config-service.base-url}") String configUrl) {
        this.quotes = quotes;
        this.directory = directory;
        this.audit = audit;
        this.reasonCodes = reasonCodes;
        this.print = print;
        this.tx = new TransactionTemplate(txm);
        this.config = HelixRestClients.named("decision.auto-decision.quote.config")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(configUrl);
    }

    // ================================================================ context

    /** The pack in force, its schemes and the facts that may be entered (read strictly: 502 on an outage). */
    @SuppressWarnings("unchecked")
    public Map<String, Object> context(String jurisdiction) {
        String jur = required(jurisdiction, "jurisdiction");
        Map<String, Object> pack = packInForce(jur);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("jurisdiction", jur);
        out.put("provenance", "DETERMINISTIC · POLICY");
        out.put("notADecision", true);
        if (pack == null) {
            out.put("pack", null);
            out.put("schemes", List.of());
            out.put("reason", "no dual-signed AUTO_DECISION_POLICY is in force for " + jur + ": a quote REFERs");
        } else {
            Map<String, Object> payload = pack.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
            Map<String, Object> pm = new LinkedHashMap<>();
            pm.put("code", pack.get("code"));
            pm.put("version", pack.get("version"));
            pm.put("mode", mode(payload));
            pm.put("suspended", suspension(String.valueOf(pack.get("code")), null) != null);
            out.put("pack", pm);
            List<Map<String, Object>> schemes = new ArrayList<>();
            if (payload.get("schemes") instanceof List<?> l) {
                for (Object o : l) {
                    if (!(o instanceof Map<?, ?> s)) continue;
                    Map<String, Object> sm = new LinkedHashMap<>();
                    sm.put("code", s.get("code"));
                    sm.put("label", s.get("label"));
                    sm.put("currency", s.get("currency"));
                    sm.put("maxAmount", s.get("maxAmount"));
                    sm.put("scope", s.get("scope"));
                    sm.put("approveCaps", s.get("approveCaps"));
                    sm.put("standardConditions", AutoDecisionService.standardConditions((Map<String, Object>) s));
                    sm.put("requiredEvidence", s.get("requiredEvidence"));
                    sm.put("approves", s.get("approveWhen") instanceof List<?> aw && !aw.isEmpty());
                    sm.put("suspended", suspension(String.valueOf(pack.get("code")), String.valueOf(s.get("code"))) != null);
                    schemes.add(sm);
                }
            }
            out.put("schemes", schemes);
        }
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("required", List.of("jurisdiction", "currency", "amount", "segment", "scheme"));
        facts.put("optional", List.of("facilityType", "sector", "tenorMonths", "collateralValue", "secured",
                "collateralType", "ratios", "rating.grade", "rating.pd", "subjectRef"));
        facts.put("ratios", StandardRatios.KEYS);
        facts.put("neverEntered", "evidence (" + HumanText.list(AutoDecisionPolicyValidator.EVIDENCE)
                + ") is shown on a deal of record, never entered");
        out.put("facts", facts);
        return out;
    }

    // ================================================================ the quote

    @SuppressWarnings("unchecked")
    public AutoDecisionQuote quote(Map<String, Object> body, String actor) {
        String who = person(actor);
        directory.require(who, ProtectedAction.AUTO_DECISION_QUOTE);
        Map<String, Object> entered = validate(body);
        String jur = String.valueOf(entered.get("jurisdiction"));

        // Strict reads, before anything is written (an outage is 502 and nothing is recorded).
        List<EligibilityEvaluator.PolicyRecord> records = eligibilityRecords(jur);
        Map<String, Object> pack = packInForce(jur);

        Computed c = compute(entered, pack, records);
        Map<String, Object> result = new LinkedHashMap<>(c.result());
        List<String> reasons = new ArrayList<>(c.reasons());
        String outcome = c.outcome();
        // The registers at quote time (not the pack's outcome; replay states them apart).
        String suspended = pack != null && c.deciding() ? suspension(String.valueOf(pack.get("code")), c.scheme()) : null;
        if (suspended != null) {
            outcome = REFER;
            reasons.add(0, AutoDecisionService.SUSPENDED + " " + suspended);
            result.put("suspendedAtTheTime", true);
        }
        List<String> customerTexts = new ArrayList<>();
        if (INDICATIVE_DECLINE.equals(outcome)) {
            try {
                Map<String, Map<String, Object>> usable = reasonCodes.usable(ReasonCodes.DECLINE);
                List<String> inactive = ReasonCodes.unknown(c.reasonCodes(), usable);
                if (!inactive.isEmpty()) {
                    outcome = REFER;
                    reasons.add(0, AutoDecisionService.REASON_CODE_INACTIVE + " " + HumanText.list(inactive)
                            + " is no longer an active DECLINE_REASON code — a person decides");
                } else {
                    for (String code : c.reasonCodes()) {
                        Object t = usable.get(code) == null ? null : usable.get(code).get("customerText");
                        if (t != null) customerTexts.add(String.valueOf(t));
                    }
                }
            } catch (RuntimeException e) {
                outcome = REFER;
                reasons.add(0, AutoDecisionService.REASON_CODES_UNREADABLE + " the DECLINE_REASON list cannot be read ("
                        + UpstreamErrors.reason("config-service", e) + ")");
            }
        }
        result.put("reasons", reasons);
        result.put("customerTexts", customerTexts);
        result.put("modelCall", false);
        result.put("notADecision", true);
        result.put("amountNote", "the amount is this request only: a route also counts the obligor's other live"
                + " exposure, so the authority and caps a deal is checked against can differ");

        final String fOutcome = outcome;
        AutoDecisionQuote saved = tx.execute(st -> {
            AutoDecisionQuote q = new AutoDecisionQuote();
            q.setQuotedBy(who);
            q.setJurisdiction(jur);
            q.setSchemeCode(c.scheme());
            q.setOutcome(fOutcome);
            q.setPackCode(pack == null ? null : String.valueOf(pack.get("code")));
            q.setPackVersion(pack == null ? null : ((Number) pack.get("version")).intValue());
            q.setPackMode(c.mode());
            q.setFingerprint(c.fingerprint());
            q.setSubjectRef(entered.get("subjectRef") == null ? null : String.valueOf(entered.get("subjectRef")));
            q.setInputs(labelled(entered));
            q.setPins(c.pins());
            q.setResult(result);
            AutoDecisionQuote s = quotes.save(q);
            s.setReference("ADQ-" + s.getId());
            s = quotes.save(s);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("quoteId", s.getId());
            d.put("outcome", fOutcome);
            d.put("packCode", s.getPackCode());
            d.put("packVersion", s.getPackVersion());
            d.put("scheme", s.getSchemeCode());
            d.put("fingerprint", s.getFingerprint());
            d.put("modelCall", false);
            d.put("notADecision", true);
            audit.human(who, "AUTO_DECISION_QUOTED", "AutoDecisionQuote", s.getReference(),
                    "Indicative quote %s: %s (not a credit decision)".formatted(s.getReference(), fOutcome), d);
            return s;
        });
        return saved;
    }

    /** The caller's own quotes, newest first. */
    public List<AutoDecisionQuote> mine(String actor) {
        String who = reader(actor);
        return tx.execute(s -> quotes.findByQuotedByOrderByIdDesc(who));
    }

    /** One of the caller's own quotes; anyone else's is 404. */
    public AutoDecisionQuote one(Long id, String actor) {
        String who = reader(actor);
        AutoDecisionQuote q = tx.execute(s -> quotes.findById(id).orElse(null));
        if (q == null || !ActorIdentity.same(q.getQuotedBy(), who)) {
            throw ApiException.notFound("No quote " + id + " of yours");
        }
        return q;
    }

    /** Re-forms the quote from its stored inputs under its pinned pack and eligibility records. Writes nothing. */
    @SuppressWarnings("unchecked")
    public Map<String, Object> replay(Long id, String actor) {
        AutoDecisionQuote q = one(id, actor);
        Map<String, Object> entered = unlabelled(q.getInputs());
        Map<String, Object> pack = null;
        if (q.getPackCode() != null) {
            try {
                pack = config.get().uri(u -> u.path("/api/rulepacks/lookup").queryParam("code", q.getPackCode())
                        .queryParam("version", q.getPackVersion()).build()).retrieve().body(Map.class);
            } catch (RuntimeException e) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                        + " — the pinned policy " + q.getPackCode() + " v" + q.getPackVersion()
                        + " cannot be read, so the quote is not replayed");
            }
            if (pack == null) throw ApiException.notFound("The pinned policy is not held, so the quote is not replayed");
        }
        List<EligibilityEvaluator.PolicyRecord> records = new ArrayList<>();
        Object er = q.getPins() == null ? null : q.getPins().get("eligibilityRecords");
        if (er instanceof List<?> l) {
            for (Object o : l) {
                if (o instanceof Map<?, ?> m) {
                    records.add(new EligibilityEvaluator.PolicyRecord(String.valueOf(m.get("recordKey")),
                            m.get("version") instanceof Number n ? n.intValue() : null,
                            m.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of()));
                }
            }
        }
        Computed c = compute(entered, pack, records);
        Object recordedPack = q.getResult() == null ? null : q.getResult().get("packOutcome");
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", q.getId());
        out.put("reference", q.getReference());
        out.put("recordedOutcome", q.getOutcome());
        out.put("recordedPackOutcome", recordedPack);
        out.put("replayedPackOutcome", c.result().get("packOutcome"));
        out.put("replayedIndicativeOutcome", c.outcome());
        out.put("recordedFingerprint", q.getFingerprint());
        out.put("replayedFingerprint", c.fingerprint());
        out.put("reproduced", c.fingerprint().equals(q.getFingerprint())
                && String.valueOf(c.result().get("packOutcome")).equals(String.valueOf(recordedPack)));
        out.put("registersAtTheTime", q.getResult() == null ? List.of() : ((List<String>) q.getResult()
                .getOrDefault("reasons", List.of())).stream().filter(x -> x.startsWith(AutoDecisionService.SUSPENDED)
                || x.startsWith(AutoDecisionService.REASON_CODE_INACTIVE)
                || x.startsWith(AutoDecisionService.REASON_CODES_UNREADABLE)).toList());
        out.put("ruleResults", c.result().get("ruleResults"));
        out.put("writesNothing", true);
        out.put("notADecision", true);
        return out;
    }

    /** The print page, through {@link PrintService#indicativeQuote}. */
    @SuppressWarnings("unchecked")
    public ResponseEntity<String> print(Long id, String actor) {
        AutoDecisionQuote q = one(id, actor);
        Map<String, String> facts = new LinkedHashMap<>();
        if (q.getInputs() != null && q.getInputs().get("entered") instanceof Map<?, ?> m) {
            m.forEach((k, v) -> facts.put(String.valueOf(k), v instanceof Map<?, ?> mm ? HumanText.pairs((Map<String, Object>) mm)
                    : String.valueOf(v)));
        }
        Map<String, Object> r = q.getResult() == null ? Map.of() : q.getResult();
        List<String> reasons = new ArrayList<>();
        if (r.get("customerTexts") instanceof List<?> ct) ct.forEach(x -> reasons.add(String.valueOf(x)));
        if (r.get("reasons") instanceof List<?> rs) rs.forEach(x -> reasons.add(String.valueOf(x)));
        List<String> conditions = new ArrayList<>();
        if (r.get("standardConditions") instanceof List<?> sc) {
            for (Object o : sc) if (o instanceof Map<?, ?> cm) conditions.add(String.valueOf(cm.get("title")));
        }
        List<String> evidence = new ArrayList<>();
        if (r.get("evidence") instanceof List<?> ev) {
            for (Object o : ev) if (o instanceof Map<?, ?> em) evidence.add(String.valueOf(em.get("item")) + " — to be evidenced");
        }
        String packLabel = q.getPackCode() == null ? "no policy in force" : q.getPackCode() + " v" + q.getPackVersion()
                + " (" + q.getPackMode() + ")";
        return print.indicativeQuote(q.getReference(), q.getOutcome(), packLabel, facts, reasons, conditions, evidence,
                q.getQuotedBy(), String.valueOf(q.getCreatedAt()), reader(actor));
    }

    // ================================================================ the pure part

    record Computed(String outcome, boolean deciding, String mode, String scheme,
                    List<String> reasonCodes, List<String> reasons, Map<String, Object> result, Map<String, Object> pins,
                    String fingerprint) {
    }

    /** The quote from entered figures, a pack (null = none in force) and eligibility records. Pure. */
    @SuppressWarnings("unchecked")
    Computed compute(Map<String, Object> entered, Map<String, Object> pack, List<EligibilityEvaluator.PolicyRecord> records) {
        String jur = String.valueOf(entered.get("jurisdiction"));
        String scheme = String.valueOf(entered.get("scheme")).trim().toUpperCase(Locale.ROOT);
        String ccy = String.valueOf(entered.get("currency")).trim().toUpperCase(Locale.ROOT);
        double amount = ((Number) entered.get("amount")).doubleValue();
        List<String> types = entered.get("facilityType") == null ? List.of() : List.of(String.valueOf(entered.get("facilityType")));
        DealSelector.Facts deal = DealSelector.Facts.of(jur, str(entered.get("segment")), types, scheme,
                str(entered.get("sector")), amount, ccy);

        // Eligibility over the entered facts; the spread is not confirmed, so no ratio is a fact of eligibility.
        Map<String, Object> ef = new LinkedHashMap<>();
        ef.put("requestedAmount", amount);
        if (entered.get("tenorMonths") != null) ef.put("tenorMonths", entered.get("tenorMonths"));
        if (entered.get("collateralValue") instanceof Number cv) {
            ef.put("collateralValue", cv.doubleValue());
            if (amount > 0) ef.put("collateralCover", Math.round(cv.doubleValue() / amount * 1e6) / 1e6);
        }
        ef.put("facilityCount", 1);
        ef.put("jurisdiction", jur);
        ef.put("segment", entered.get("segment"));
        ef.put("sector", entered.get("sector"));
        ef.put("facilityType", entered.get("facilityType"));
        ef.put("currency", ccy);
        ef.put("scheme", scheme);
        ef.put("collateralType", entered.get("collateralType"));
        if (entered.get("secured") != null) ef.put("secured", entered.get("secured"));
        ef.values().removeIf(java.util.Objects::isNull);
        EligibilityEvaluator.Assessment el = EligibilityEvaluator.evaluate(records, deal, ef);

        // The lane's facts, as entered (evidence-shaped facts are never entered: unstated).
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("deal.amount", amount);
        if (entered.get("tenorMonths") != null) facts.put("deal.tenorMonths", entered.get("tenorMonths"));
        facts.put("deal.segment", entered.get("segment"));
        if (entered.get("sector") != null) facts.put("deal.sector", entered.get("sector"));
        if (entered.get("facilityType") != null) facts.put("deal.facilityType", entered.get("facilityType"));
        if (entered.get("rating") instanceof Map<?, ?> rt) {
            if (rt.get("grade") != null) facts.put("rating.grade", String.valueOf(rt.get("grade")));
            if (rt.get("pd") != null) facts.put("rating.pd", rt.get("pd"));
        }
        if (entered.get("ratios") instanceof Map<?, ?> rs) rs.forEach((k, v) -> facts.put("ratio." + k, v));
        facts.put("eligibility.outcome", el.outcome().name());

        Map<String, Object> pins = new LinkedHashMap<>();
        List<Map<String, Object>> recPins = new ArrayList<>();
        for (EligibilityEvaluator.PolicyRecord r : records) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("recordKey", r.recordKey());
            m.put("version", r.version());
            m.put("payload", r.payload());
            recPins.add(m);
        }
        Map<String, Object> elPin = new LinkedHashMap<>();
        elPin.put("policyKey", el.policyKey());
        elPin.put("policyVersion", el.policyVersion());
        elPin.put("outcome", el.outcome().name());
        elPin.put("fingerprint", el.fingerprint());
        pins.put("eligibility", elPin);
        pins.put("eligibilityRecords", recPins);

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("eligibility", Map.of("outcome", el.outcome().name(),
                "rules", el.results().stream().map(EligibilityEvaluator.RuleResult::toMap).toList()));
        List<String> reasons = new ArrayList<>();
        String mode = null;
        List<String> codes = new ArrayList<>();
        String outcome;
        String packOutcome;
        boolean deciding = false;
        if (pack == null) {
            pins.put("policyPack", null);
            packOutcome = "NO_POLICY";
            outcome = REFER;
            reasons.add("NO_POLICY: no dual-signed AUTO_DECISION_POLICY is in force for " + jur + " — people decide");
            result.put("evidence", List.of());
            result.put("ruleResults", List.of());
        } else {
            Map<String, Object> payload = pack.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
            String code = String.valueOf(pack.get("code"));
            int version = ((Number) pack.get("version")).intValue();
            mode = mode(payload);
            pins.put("policyPack", Map.of("code", code, "version", version, "mode", mode));
            AutoDecisionEvaluator.QuoteResult qr = AutoDecisionEvaluator.quote(code, version, payload, deal, facts);
            AutoDecisionEvaluator.Result r = qr.result();
            packOutcome = r.outcome().name();
            result.put("evaluatorFingerprint", r.fingerprint());
            result.put("ruleResults", r.ruleResults());
            result.put("evidence", qr.evidence());
            Map<String, Object> sch = AutoDecisionService.scheme(payload, r.schemeCode());
            deciding = "DECLINE_ONLY".equals(mode) || AutoDecisionPolicyValidator.APPROVE_MODE.equals(mode);
            boolean hardFail = el.outcome() == EligibilityEvaluator.Outcome.NOT_ELIGIBLE;
            if (!deciding) {
                outcome = REFER;
                reasons.add("MODE_" + mode + ": the policy in force decides nothing (" + mode + ") — people decide");
            } else if (r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_DECLINE) {
                outcome = INDICATIVE_DECLINE;
                codes.addAll(r.reasonCodes());
            } else if (hardFail && r.schemeCode() != null) {
                outcome = INDICATIVE_DECLINE;
                codes.addAll(el.declineCodes());
                reasons.add("ELIGIBILITY: a HARD eligibility rule fails");
            } else if (r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE) {
                if (!AutoDecisionPolicyValidator.APPROVE_MODE.equals(mode)) {
                    outcome = REFER;
                    reasons.add("APPROVAL_NOT_AUTOMATED: the approval conditions hold, but the policy in force does not"
                            + " approve — a person decides");
                } else if (el.outcome() != EligibilityEvaluator.Outcome.ELIGIBLE) {
                    outcome = REFER;
                    reasons.add(AutoDecisionService.APPROVAL_ELIGIBILITY + " the eligibility verdict on the entered"
                            + " figures is " + el.outcome().name() + ", not ELIGIBLE — a person decides");
                } else {
                    outcome = INDICATIVE_APPROVE;
                    result.put("standardConditions", AutoDecisionService.standardConditions(sch));
                    result.put("checkedAtRoute", List.of("STANDING_DECISION", "APPROVAL_AUTHORITY (the DoA tier the"
                            + " case routes to, on the obligor's aggregate)"));
                }
            } else {
                outcome = REFER;
                reasons.addAll(r.referReasons());
            }
            if (sch != null && sch.get("approveCaps") != null) result.put("approveCaps", sch.get("approveCaps"));
        }
        result.put("packOutcome", packOutcome);
        result.put("reasonCodes", codes);
        Map<String, Object> fpIn = new TreeMap<>();
        fpIn.put("entered", entered);
        fpIn.put("pack", pins.get("policyPack"));
        fpIn.put("eligibility", elPin);
        String fp = sha256(fpIn);
        return new Computed(outcome, deciding, mode, scheme, codes, reasons, result, pins, fp);
    }

    // ================================================================ validation + reads

    @SuppressWarnings("unchecked")
    static Map<String, Object> validate(Map<String, Object> body) {
        if (body == null) throw ApiException.badRequest("A quote needs a body: jurisdiction, currency, amount, segment, scheme");
        for (String k : body.keySet()) {
            if (EVIDENCE_FLAGS.contains(k)) {
                throw ApiException.badRequest("'" + k + "' is evidence: it is shown on a deal of record, never entered in a"
                        + " quote (a quote lists it as to be evidenced)");
            }
            if (!KEYS.contains(k)) {
                throw ApiException.badRequest("'" + k + "' is not a quote input; the inputs are " + HumanText.sorted(KEYS));
            }
        }
        Map<String, Object> out = new TreeMap<>();
        for (String k : List.of("jurisdiction", "currency", "segment", "scheme")) {
            Object v = body.get(k);
            if (v == null || String.valueOf(v).isBlank()) throw ApiException.badRequest(k + " is required");
            out.put(k, String.valueOf(v).trim().toUpperCase(Locale.ROOT));
        }
        out.put("amount", positive(body.get("amount"), "amount", true));
        for (String k : List.of("facilityType", "sector", "collateralType")) {
            if (body.get(k) != null && !String.valueOf(body.get(k)).isBlank()) {
                if (!(body.get(k) instanceof String)) throw ApiException.badRequest(k + " must be text");
                out.put(k, String.valueOf(body.get(k)).trim().toUpperCase(Locale.ROOT));
            }
        }
        if (body.get("tenorMonths") != null) out.put("tenorMonths", positive(body.get("tenorMonths"), "tenorMonths", false));
        if (body.get("collateralValue") != null) {
            out.put("collateralValue", positive(body.get("collateralValue"), "collateralValue", false));
        }
        if (body.get("secured") != null) {
            if (!(body.get("secured") instanceof Boolean b)) throw ApiException.badRequest("secured must be true or false");
            out.put("secured", b);
        }
        if (body.get("ratios") != null) {
            if (!(body.get("ratios") instanceof Map<?, ?> rs)) throw ApiException.badRequest("ratios must be an object of KEY: number");
            Map<String, Object> r = new TreeMap<>();
            for (Map.Entry<?, ?> e : rs.entrySet()) {
                String k = String.valueOf(e.getKey());
                if (!StandardRatios.KEYS.contains(k)) {
                    throw ApiException.badRequest("ratio '" + k + "' is not a standard ratio; the ratios are "
                            + HumanText.list(StandardRatios.KEYS));
                }
                r.put(k, number(e.getValue(), "ratio " + k));
            }
            if (!r.isEmpty()) out.put("ratios", r);
        }
        if (body.get("rating") != null) {
            if (!(body.get("rating") instanceof Map<?, ?> rt)) throw ApiException.badRequest("rating must be an object {grade?, pd?}");
            Map<String, Object> r = new TreeMap<>();
            for (Map.Entry<?, ?> e : rt.entrySet()) {
                String k = String.valueOf(e.getKey());
                if (EVIDENCE_FLAGS.contains(k) || EVIDENCE_FLAGS.contains("rating." + k)) {
                    throw ApiException.badRequest("'rating." + k + "' is evidence: it is shown on a deal of record, never entered");
                }
                if (!RATING_KEYS.contains(k)) throw ApiException.badRequest("rating." + k + " is not a quote input (grade, pd)");
            }
            if (rt.get("grade") != null) r.put("grade", String.valueOf(rt.get("grade")).trim().toUpperCase(Locale.ROOT));
            if (rt.get("pd") != null) {
                double pd = number(rt.get("pd"), "rating.pd");
                if (pd < 0 || pd > 1) throw ApiException.badRequest("rating.pd must be a ratio between 0 and 1");
                r.put("pd", pd);
            }
            if (!r.isEmpty()) out.put("rating", r);
        }
        if (body.get("subjectRef") != null && !String.valueOf(body.get("subjectRef")).isBlank()) {
            String s = String.valueOf(body.get("subjectRef")).trim();
            if (!SUBJECT_REF.matcher(s).matches()) {
                throw ApiException.badRequest("subjectRef must be a Helix reference — a counterparty CP-XXXXXXXX, a group"
                        + " GRP-CP-XXXXXXXX or a deal HLX-YYYY-XXXXXX — never a name, an identity number or other free"
                        + " text; nothing was recorded");
            }
            out.put("subjectRef", s);
        }
        return out;
    }

    private static double number(Object v, String name) {
        if (!(v instanceof Number n) || !Double.isFinite(n.doubleValue())) {
            throw ApiException.badRequest(name + " must be a number");
        }
        return n.doubleValue();
    }

    private static double positive(Object v, String name, boolean required) {
        if (v == null && required) throw ApiException.badRequest(name + " is required");
        double d = number(v, name);
        if (d < 0 || (required && d == 0)) throw ApiException.badRequest(name + " must be " + (required ? "above" : "at least") + " 0");
        return d;
    }

    /** The jurisdiction's ACTIVE ELIGIBILITY_POLICY records, read strictly (502). */
    @SuppressWarnings("unchecked")
    private List<EligibilityEvaluator.PolicyRecord> eligibilityRecords(String jurisdiction) {
        List<Map<String, Object>> rows;
        try {
            rows = config.get().uri("/api/masters/{t}", EligibilityPolicySchema.TYPE).retrieve().body(List.class);
            if (rows == null) throw new IllegalStateException("config-service answered no list");
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the ELIGIBILITY_POLICY master cannot be read, so nothing is quoted");
        }
        List<EligibilityEvaluator.PolicyRecord> out = new ArrayList<>();
        for (Map<String, Object> m : rows) {
            Object j = m.get("jurisdiction");
            if (j != null && !String.valueOf(j).isBlank() && !String.valueOf(j).equalsIgnoreCase(jurisdiction)) continue;
            out.add(new EligibilityEvaluator.PolicyRecord(String.valueOf(m.get("recordKey")),
                    m.get("version") instanceof Number n ? n.intValue() : null,
                    m.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of()));
        }
        return out;
    }

    /** The dual-signed pack in force, null when there is none (404); any other failure is 502. */
    @SuppressWarnings("unchecked")
    private Map<String, Object> packInForce(String jurisdiction) {
        try {
            Map<String, Object> p = config.get().uri(u -> u.path("/api/rulepacks").queryParam("jurisdiction", jurisdiction)
                    .queryParam("type", AutoDecisionPolicyValidator.TYPE).build()).retrieve().body(Map.class);
            if (p == null || p.get("code") == null || !(p.get("version") instanceof Number)) return null;
            if (p.get("policySignedOffBy") == null || p.get("modelRiskSignedOffBy") == null) return null;
            return p;
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) return null;
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the AUTO_DECISION_POLICY in force cannot be read, so nothing is quoted");
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the AUTO_DECISION_POLICY in force cannot be read, so nothing is quoted");
        }
    }

    private String suspension(String packCode, String scheme) {
        if (control == null) return "the kill switch is not available in this service";
        return control.suspension(packCode, scheme);
    }

    private String person(String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor (a named person) is required");
        String who = actor.strip();
        PrincipalKind kind = directory.principalKind(who);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("'" + who + "' is " + (kind == null ? "an unresolved" : "a " + kind)
                    + " principal: an indicative quote is asked for by a person");
        }
        return who;
    }

    private static String reader(String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required to read your quotes");
        return actor.strip();
    }

    private static String mode(Map<String, Object> payload) {
        return payload == null || payload.get("mode") == null ? "OFF"
                : String.valueOf(payload.get("mode")).trim().toUpperCase(Locale.ROOT);
    }

    private static Map<String, Object> labelled(Map<String, Object> entered) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("entered", entered);
        m.put("label", "ENTERED");
        m.put("note", "every figure here was entered by the person asking; none is a fact of record");
        return m;
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> unlabelled(Map<String, Object> inputs) {
        Object e = inputs == null ? null : inputs.get("entered");
        return e instanceof Map<?, ?> m ? new TreeMap<>((Map<String, Object>) m) : new TreeMap<>();
    }

    private String sha256(Object o) {
        try {
            byte[] h = MessageDigest.getInstance("SHA-256").digest(canonical.writeValueAsString(o)
                    .getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(h);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static String required(String v, String name) {
        if (v == null || v.isBlank()) throw ApiException.badRequest(name + " is required");
        return v.trim().toUpperCase(Locale.ROOT);
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }
}
