package com.helix.decision.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.autodecision.AutoDecisionEvaluator;
import com.helix.common.autodecision.AutoDecisionPolicyValidator;
import com.helix.common.http.HelixRestClients;
import com.helix.common.policy.DealSelector;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.entity.AutoDecision;
import com.helix.decision.entity.AutoDecisionShadow;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.DecisionMemoryEntry;
import com.helix.decision.repo.AutoDecisionRepository;
import com.helix.decision.repo.AutoDecisionShadowRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import com.helix.decision.repo.DecisionMemoryEntryRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * BDB H.6 — the impact preview of a candidate AUTO_DECISION_POLICY version: the candidate pack (read strictly by code +
 * version) is run over the decision memory's past cases (F2, bank-wide) and the would-be outcome is set against what
 * people decided. READ-ONLY: nothing is written (not even the memory index — its last run is stated).
 *
 * <p>Each past case's inputs are, in order of preference: the automated lane's OWN stored evaluation inputs for that
 * route (a SHADOW row bound to the decision, or an evaluation recorded at its routing) — basis
 * {@code STORED_EVALUATION}; else the facts of record the decision itself states (grade, RAROC, deviations, the exposure
 * norms and eligibility in its routing basis, the routed exposure in the matrix currency) plus the application's
 * confirmed spread ratios, tenor, scheme and facility type (locked since pricing) — basis {@code DECISION_OF_RECORD}.
 * A routed decision evidences a confirmed spread and a confirmed rating (routing refuses otherwise); KYC, screening, EWS
 * and the price-of-record acceptance at the time are NOT stated on that basis, so a scheme requiring them REFERs.
 * Nothing is guessed: a missing fact is NOT_EVALUATED, which is REFER.</p>
 *
 * <p>Later performance of an approval comes from portfolio-service's exposure (days past due, stage, status), or is
 * NOT_STATED with the reason (not booked, unreadable).</p>
 */
@Service
public class AutoDecisionPreviewService {

    static final int MAX_CASES = 500;
    static final List<String> PEOPLE = List.of("APPROVE", "CONDITIONAL_APPROVE", "DECLINE");
    static final List<String> WOULD_BE = List.of("AUTO_DECLINE", "AUTO_APPROVE", "REFER");

    private final DecisionMemoryEntryRepository entries;
    private final DecisionMemoryIndexer indexer;
    private final DecisionMemoryScope scopes;
    private final CreditDecisionRepository decisions;
    private final AutoDecisionRepository autoDecisions;
    private final AutoDecisionShadowRepository shadows;
    private final UpstreamClient upstream;
    private final TransactionTemplate tx;
    private final RestClient config;
    private final RestClient portfolio;
    private final ObjectMapper json = new ObjectMapper().findAndRegisterModules();

    public AutoDecisionPreviewService(DecisionMemoryEntryRepository entries, DecisionMemoryIndexer indexer,
                                      DecisionMemoryScope scopes, CreditDecisionRepository decisions,
                                      AutoDecisionRepository autoDecisions, AutoDecisionShadowRepository shadows,
                                      UpstreamClient upstream, PlatformTransactionManager txm,
                                      @Value("${helix.config-service.base-url}") String configUrl,
                                      @Value("${helix.portfolio-service.base-url:http://localhost:8086}") String portfolioUrl) {
        this.entries = entries;
        this.indexer = indexer;
        this.scopes = scopes;
        this.decisions = decisions;
        this.autoDecisions = autoDecisions;
        this.shadows = shadows;
        this.upstream = upstream;
        this.tx = new TransactionTemplate(txm);
        this.tx.setReadOnly(true);
        this.config = HelixRestClients.named("decision.auto-preview.config")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8)).build(configUrl);
        this.portfolio = HelixRestClients.named("decision.auto-preview.portfolio")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8)).build(portfolioUrl);
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> preview(String packCode, Integer version, String actor) {
        if (packCode == null || packCode.isBlank() || version == null) {
            throw ApiException.badRequest("packCode and version are required");
        }
        DecisionMemoryScope.Scope scope = scopes.resolve(actor);   // 400 without X-Actor, 403 with no memory role
        if (!scope.bankWide()) {
            throw ApiException.forbiddenAutonomy("The impact preview runs over the bank-wide decision memory; '" + actor
                    + "' may read only their own book (decision-memory-bankwide is required). Nothing was read");
        }
        Map<String, Object> pack;
        try {
            pack = config.get().uri(u -> u.path("/api/rulepacks/lookup").queryParam("code", packCode.strip())
                    .queryParam("version", version).build()).retrieve().body(Map.class);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) {
                throw ApiException.notFound("config-service holds no rule pack " + packCode + " v" + version);
            }
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the candidate pack cannot be read, so nothing is previewed");
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the candidate pack cannot be read, so nothing is previewed");
        }
        if (pack == null || !(pack.get("payload") instanceof Map<?, ?> p)) {
            throw ApiException.notFound("config-service holds no rule pack " + packCode + " v" + version);
        }
        if (!AutoDecisionPolicyValidator.isAutoDecisionPolicy(String.valueOf(pack.get("type")))) {
            throw ApiException.conflict("Pack " + packCode + " v" + version + " is a " + pack.get("type")
                    + ", not an AUTO_DECISION_POLICY — the impact preview applies to automated-decision policies only");
        }
        Map<String, Object> payload = (Map<String, Object>) p;
        List<String> problems = AutoDecisionPolicyValidator.problems(payload, null);
        if (!problems.isEmpty()) {
            throw ApiException.conflict("Pack " + packCode + " v" + version + " does not pass the automated-decision"
                    + " validator, so it is not previewed: " + String.join("; ", problems));
        }
        String jurisdiction = pack.get("jurisdiction") == null ? null : String.valueOf(pack.get("jurisdiction"));
        String mode = String.valueOf(payload.get("mode")).trim().toUpperCase(Locale.ROOT);

        List<DecisionMemoryEntry> all = tx.execute(s -> entries.findAll());
        Map<String, Integer> excluded = new TreeMap<>();
        List<DecisionMemoryEntry> cases = new ArrayList<>();
        for (DecisionMemoryEntry e : all == null ? List.<DecisionMemoryEntry>of() : all) {
            String why = exclusion(e, jurisdiction);
            if (why != null) excluded.merge(why, 1, Integer::sum);
            else cases.add(e);
        }
        cases.sort(Comparator.comparing(DecisionMemoryEntry::getDecidedAt, Comparator.nullsLast(Comparator.reverseOrder()))
                .thenComparing(DecisionMemoryEntry::getDecisionId, Comparator.nullsLast(Comparator.reverseOrder())));
        boolean truncated = cases.size() > MAX_CASES;
        if (truncated) cases = new ArrayList<>(cases.subList(0, MAX_CASES));

        Map<String, Map<String, Integer>> matrix = new LinkedHashMap<>();
        for (String w : WOULD_BE) {
            Map<String, Integer> row = new LinkedHashMap<>();
            for (String pe : PEOPLE) row.put(pe, 0);
            matrix.put(w, row);
        }
        List<Map<String, Object>> rowsOut = new ArrayList<>();
        List<Map<String, Object>> declinesOfApprovals = new ArrayList<>();
        List<Map<String, Object>> approvalsOfApprovals = new ArrayList<>();
        Map<String, Integer> basisCounts = new TreeMap<>();
        for (DecisionMemoryEntry e : cases) {
            CreditDecision d = tx.execute(s -> decisions.findById(e.getDecisionId()).orElse(null));
            if (d == null) {
                excluded.merge("decision row not held", 1, Integer::sum);
                continue;
            }
            Inputs in = inputs(e, d);
            AutoDecisionEvaluator.Result r = AutoDecisionEvaluator.evaluate(packCode.strip(), version, payload,
                    in.deal(), in.evidence(), in.facts());
            String wouldBe = r.outcome().name();
            String people = d.getOutcome();
            if (!PEOPLE_SET.contains(people)) {
                excluded.merge("decision row outcome " + people + " (not an approval or a decline)", 1, Integer::sum);
                continue;
            }
            matrix.get(wouldBe).merge(people, 1, Integer::sum);
            basisCounts.merge(in.basis(), 1, Integer::sum);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("entryKey", e.getEntryKey());
            row.put("applicationReference", d.getApplicationReference());
            row.put("decisionId", d.getId());
            row.put("decidedAt", d.getDecidedAt());
            row.put("peopleOutcome", people);
            row.put("decidedBy", d.getDecidedBy());
            row.put("wouldBeOutcome", wouldBe);
            row.put("actedOnInMode", actedOn(mode, r.outcome()));
            row.put("schemeCode", r.schemeCode());
            row.put("ruleIds", r.ruleIds());
            row.put("reasonCodes", r.reasonCodes());
            row.put("referReasons", r.referReasons().size() > 3 ? r.referReasons().subList(0, 3) : r.referReasons());
            row.put("inputsBasis", in.basis());
            if (!in.notStated().isEmpty()) row.put("notStated", in.notStated());
            row.put("agrees", agrees(wouldBe, people));
            rowsOut.add(row);
            boolean approved = !"DECLINE".equals(people);
            if (approved && r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_DECLINE) {
                Map<String, Object> x = new LinkedHashMap<>(row);
                x.put("laterPerformance", performance(d.getApplicationReference()));
                declinesOfApprovals.add(x);
            } else if (approved && r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE) {
                Map<String, Object> x = new LinkedHashMap<>(row);
                x.put("laterPerformance", performance(d.getApplicationReference()));
                approvalsOfApprovals.add(x);
            }
        }
        int decidedByPolicy = 0, agree = 0;
        for (Map<String, Object> row : rowsOut) {
            if (!"REFER".equals(row.get("wouldBeOutcome"))) {
                decidedByPolicy++;
                if (Boolean.TRUE.equals(row.get("agrees"))) agree++;
            }
        }
        Map<String, Object> agreement = new LinkedHashMap<>();
        agreement.put("casesDecidedByPolicy", decidedByPolicy);
        agreement.put("agreeWithPeople", agree);
        agreement.put("disagreeWithPeople", decidedByPolicy - agree);
        agreement.put("referredToPeople", rowsOut.size() - decidedByPolicy);
        agreement.put("agreementRate", decidedByPolicy == 0 ? null : (double) agree / decidedByPolicy);
        agreement.put("agreementRateBasis", decidedByPolicy == 0
                ? "Not stated: the candidate would decide none of the cases (every case REFERs), so there is no denominator"
                : agree + " of the " + decidedByPolicy + " case(s) the candidate would decide (REFER is not counted)");

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("packCode", packCode.strip());
        out.put("version", version);
        out.put("type", AutoDecisionPolicyValidator.TYPE);
        out.put("jurisdiction", jurisdiction);
        out.put("mode", mode);
        out.put("decidesAnything", AutoDecisionPolicyValidator.decidesAnything(payload));
        out.put("modeNote", switch (mode) {
            case "DECLINE_ONLY" -> "In DECLINE_ONLY the policy acts on AUTO_DECLINE only; an AUTO_APPROVE is referred to people";
            case "SHADOW" -> "In SHADOW the policy decides nothing; the would-be outcome is recorded beside the human route";
            default -> "In OFF the policy is not evaluated";
        });
        out.put("scope", Map.of("level", DecisionMemoryScope.BANK_WIDE, "statement",
                "Every past credit decision a person (or a committee) made in " + (jurisdiction == null ? "every jurisdiction"
                        : jurisdiction) + " that the decision memory holds; automated decisions are excluded (the column"
                        + " is what people decided)."));
        out.put("memoryLastIndexRun", indexer.lastRun());
        out.put("casesConsidered", rowsOut.size());
        out.put("truncated", truncated);
        if (truncated) out.put("truncatedNote", "only the " + MAX_CASES + " most recent cases were previewed");
        out.put("casesExcluded", excluded);
        out.put("inputsBasisCounts", basisCounts);
        out.put("matrix", matrix);
        out.put("matrixAxes", Map.of("rows", "the candidate's would-be outcome", "columns", "the people's decision"));
        out.put("agreement", agreement);
        out.put("wouldBeDeclinesOfApprovedDeals", declinesOfApprovals);
        out.put("wouldBeApprovalsOfApprovedDeals", approvalsOfApprovals);
        out.put("cases", rowsOut);
        out.put("provenance", "DETERMINISTIC · POLICY");
        out.put("modelCall", false);
        out.put("writesNothing", true);
        out.put("fingerprint", fingerprint(out));
        out.put("generatedAt", Instant.now().toString());
        out.put("readBy", scope.actor());
        return out;
    }

    // ---------------------------------------------------------------- internals

    private record Inputs(String basis, DealSelector.Facts deal, Map<String, Boolean> evidence, Map<String, Object> facts,
                          List<String> notStated) {
    }

    static String exclusion(DecisionMemoryEntry e, String jurisdiction) {
        if (!"DECISION".equalsIgnoreCase(String.valueOf(e.getKind()))) return "not a credit decision (" + e.getKind() + ")";
        if (e.getDecisionId() == null) return "no decision id";
        if (AutoDecisionService.MODE_AUTOMATED.equalsIgnoreCase(String.valueOf(e.getDecisionMode()))) {
            return "an automated decision (not a people's decision)";
        }
        String o = e.getOutcome() == null ? "" : e.getOutcome().toUpperCase(Locale.ROOT);
        if (!PEOPLE.contains(o)) return "outcome " + (o.isEmpty() ? "not stated" : o) + " (not an approval or a decline)";
        if (jurisdiction != null && !jurisdiction.equalsIgnoreCase(String.valueOf(e.getJurisdiction()))) {
            return "another jurisdiction";
        }
        return null;
    }

    static boolean agrees(String wouldBe, String people) {
        if ("AUTO_DECLINE".equals(wouldBe)) return "DECLINE".equals(people);
        if ("AUTO_APPROVE".equals(wouldBe)) return "APPROVE".equals(people) || "CONDITIONAL_APPROVE".equals(people);
        return false;
    }

    static String actedOn(String mode, AutoDecisionEvaluator.Outcome o) {
        if ("DECLINE_ONLY".equals(mode)) return o == AutoDecisionEvaluator.Outcome.AUTO_DECLINE ? "AUTO_DECLINE" : "REFER";
        return "REFER";
    }

    @SuppressWarnings("unchecked")
    private Inputs inputs(DecisionMemoryEntry e, CreditDecision d) {
        // 1. The automated lane's own stored inputs for THIS route, when it evaluated the deal then.
        Map<String, Object> stored = storedInputs(d);
        if (stored != null) {
            Map<String, Object> facts = stored.get("facts") instanceof Map<?, ?> m ? new LinkedHashMap<>((Map<String, Object>) m)
                    : new LinkedHashMap<>();
            Map<String, Boolean> evidence = new LinkedHashMap<>();
            if (stored.get("evidence") instanceof Map<?, ?> ev) ev.forEach((k, v) -> evidence.put(String.valueOf(k),
                    Boolean.TRUE.equals(v)));
            Map<String, Object> dm = stored.get("deal") instanceof Map<?, ?> x ? (Map<String, Object>) x : Map.of();
            DealSelector.Facts deal = DealSelector.Facts.of(str(dm.get("jurisdiction")), str(dm.get("segment")),
                    dm.get("facilityTypes") instanceof List<?> l ? l.stream().map(String::valueOf).toList() : List.of(),
                    str(dm.get("scheme")), str(dm.get("sector")),
                    dm.get("amount") instanceof Number n ? n.doubleValue() : null, str(dm.get("currency")));
            return new Inputs("STORED_EVALUATION", deal, evidence, facts, List.of());
        }
        // 2. The decision of record and the application's locked facts.
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = new LinkedHashMap<>();
        Map<String, Boolean> evidence = new LinkedHashMap<>();
        evidence.put("spreadConfirmed", true);    // routing refuses an unconfirmed spread
        evidence.put("ratingConfirmed", true);    // routing refuses an unconfirmed rating
        facts.put("spreadConfirmed", true);
        facts.put("rating.confirmed", true);
        if (d.getFinalGrade() != null) facts.put("rating.grade", d.getFinalGrade());
        // The decision row records the grade it was routed on, not the PD. The PD is quoted from risk-service's
        // rating of record ONLY while that rating still carries the same grade; otherwise it is not stated.
        UpstreamClient.RiskSummaryDto risk = null;
        try {
            risk = upstream.riskSummaryOrNull(d.getApplicationReference());
        } catch (RuntimeException ex) {
            risk = null;
        }
        if (risk != null && risk.rating() != null && d.getFinalGrade() != null
                && d.getFinalGrade().equals(risk.rating().finalGrade())) {
            facts.put("rating.pd", risk.rating().pd());
        } else if (risk != null) {
            notStated.add("rating.pd (the rating of record no longer carries the grade the decision was routed on)");
        } else {
            notStated.add("rating.pd (risk-service's rating of record could not be read)");
        }
        facts.put("pricing.raroc", d.getRaroc());
        facts.put("pricing.belowHurdle", d.isBelowHurdle());
        facts.put("deal.deviationCount", d.getDeviations() == null ? 0 : d.getDeviations().size());
        facts.put("deal.amount", d.getRoutedExposure());
        Map<String, Object> basis = d.getRoutingBasis() == null ? Map.of() : d.getRoutingBasis();
        Object normsSection = basis.get("exposureNorms");
        Boolean breached = null;
        if (normsSection instanceof Map<?, ?> ns && ns.get("evaluation") instanceof Map<?, ?> ev
                && ev.get("norms") instanceof List<?> norms) {
            breached = false;
            for (Object n : norms) if (n instanceof Map<?, ?> nm && Boolean.TRUE.equals(nm.get("breached"))) breached = true;
        }
        if (breached != null) {
            facts.put("norms.breached", breached);
            evidence.put("noNormBreach", !breached);
        } else {
            notStated.add("norms.breached (the decision's routing basis states no exposure-norm evaluation)");
        }
        if (basis.get("eligibility") instanceof Map<?, ?> el && el.get("outcome") != null) {
            facts.put("eligibility.outcome", String.valueOf(el.get("outcome")));
            // A routed deal's verdict was not blocking (routing refuses a blocking one), as the lane's own gather reads it.
            evidence.put("eligibilityPassed", !"NO_POLICY".equals(String.valueOf(el.get("outcome"))));
        } else {
            notStated.add("eligibility (no eligibility policy applied at routing)");
        }
        notStated.add("kycVerified, screeningClear, ews.openSignals and the price-of-record acceptance at the time"
                + " (not stated by the decision of record)");
        String currency = basis.get("matrixCurrency") != null ? String.valueOf(basis.get("matrixCurrency"))
                : basis.get("currency") != null ? String.valueOf(basis.get("currency")) : d.getCurrency();
        String scheme = null, sector = e.getSector(), facilityType = e.getFacilityType();
        try {
            UpstreamClient.CreditInputsDto in = upstream.creditInputs(d.getApplicationReference());
            scheme = in.scheme();
            if (sector == null) sector = in.sector();
            if (facilityType == null) facilityType = in.facilityType();
            facts.put("deal.tenorMonths", in.tenorMonths());
            if (in.segment() != null) facts.put("deal.segment", in.segment());
            if (sector != null) facts.put("deal.sector", sector);
            if (facilityType != null) facts.put("deal.facilityType", facilityType);
            if (Boolean.TRUE.equals(in.spreadConfirmed()) && in.ratios() != null) {
                in.ratios().forEach((k, v) -> { if (v != null && Double.isFinite(v)) facts.put("ratio." + k, v); });
            } else {
                notStated.add("ratios (the spread of record is not confirmed now)");
            }
        } catch (RuntimeException ex) {
            notStated.add("the application's scheme, tenor, sector and ratios (" + UpstreamErrors.reason("origination-service", ex) + ")");
        }
        DealSelector.Facts deal = DealSelector.Facts.of(e.getJurisdiction(), d.getSegment(),
                facilityType == null ? List.of() : List.of(facilityType), scheme, sector, d.getRoutedExposure(), currency);
        return new Inputs("DECISION_OF_RECORD", deal, evidence, facts, notStated);
    }

    /** The automated lane's stored inputs for the route of {@code d}: a SHADOW bound to it, else an evaluation then. */
    private Map<String, Object> storedInputs(CreditDecision d) {
        List<AutoDecisionShadow> sh = tx.execute(s -> shadows.findByApplicationReferenceOrderByIdDesc(d.getApplicationReference()));
        for (AutoDecisionShadow x : sh == null ? List.<AutoDecisionShadow>of() : sh) {
            if (d.getId().equals(x.getRoutedDecisionId()) && x.getInputs() != null) return x.getInputs();
        }
        List<AutoDecision> ev = tx.execute(s -> autoDecisions.findByApplicationReferenceOrderByIdDesc(d.getApplicationReference()));
        Instant routedAt = d.getCreatedAt();
        for (AutoDecision a : ev == null ? List.<AutoDecision>of() : ev) {
            if (a.getInputs() == null || a.getCreatedAt() == null || routedAt == null) continue;
            // recorded by the same route, just before its write (within a minute of it, never after it)
            if (!a.getCreatedAt().isAfter(routedAt) && a.getCreatedAt().isAfter(routedAt.minusSeconds(60))) {
                return a.getInputs();
            }
        }
        return null;
    }

    /** Later performance of an approved deal, from portfolio-service; NOT_STATED with the reason otherwise. */
    @SuppressWarnings("unchecked")
    private Map<String, Object> performance(String reference) {
        Map<String, Object> m = new LinkedHashMap<>();
        try {
            Map<String, Object> x = portfolio.get().uri("/api/portfolio/exposures/{r}", reference).retrieve().body(Map.class);
            if (x == null) {
                m.put("status", "NOT_STATED");
                m.put("reason", "portfolio-service answered no exposure record");
                return m;
            }
            m.put("status", "STATED");
            m.put("daysPastDue", x.get("daysPastDue"));
            m.put("stage", x.get("stage"));
            m.put("exposureStatus", x.get("status"));
            m.put("finalGrade", x.get("finalGrade"));
            m.put("originationGrade", x.get("originationGrade"));
            Object dpd = x.get("daysPastDue");
            m.put("delinquent", dpd instanceof Number n ? n.intValue() > 30 : null);
            m.put("source", "portfolio GET /api/portfolio/exposures/{ref}");
        } catch (RestClientResponseException e) {
            m.put("status", "NOT_STATED");
            m.put("reason", e.getStatusCode().value() == 404 ? "not booked in the portfolio"
                    : UpstreamErrors.reason("portfolio-service", e));
        } catch (RuntimeException e) {
            m.put("status", "NOT_STATED");
            m.put("reason", UpstreamErrors.reason("portfolio-service", e));
        }
        return m;
    }

    private String fingerprint(Map<String, Object> out) {
        try {
            Map<String, Object> core = new LinkedHashMap<>();
            for (String k : List.of("packCode", "version", "mode", "casesConsidered", "matrix", "agreement", "cases")) {
                core.put(k, out.get(k));
            }
            byte[] h = java.security.MessageDigest.getInstance("SHA-256").digest(json.writeValueAsBytes(core));
            return java.util.HexFormat.of().formatHex(h);
        } catch (Exception e) {
            return null;
        }
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    static final Set<String> PEOPLE_SET = Set.copyOf(PEOPLE);
}
