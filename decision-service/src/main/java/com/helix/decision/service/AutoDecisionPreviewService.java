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
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.function.Supplier;

/**
 * H.6 — the impact preview of a candidate AUTO_DECISION_POLICY version: the candidate pack (read strictly by code +
 * version) is run over the decision memory's past cases (F2, bank-wide) and the would-be outcome is set against what
 * people decided. READ-ONLY: nothing is written (not even the memory index — its last run is stated).
 *
 * <p>Each past case's inputs are, in order of preference: the automated lane's OWN stored evaluation inputs for that
 * route (a SHADOW row bound to the decision, or a REFER evaluation recorded at its routing) — basis
 * {@code STORED_EVALUATION}; else the facts the decision of record and the application state — basis
 * {@code DECISION_OF_RECORD}. On that basis a fact is stated only from the source the live lane
 * ({@link AutoDecisionService}'s gather) read for the same route, never from a primitive the decision row defaulted:</p>
 * <ul>
 *   <li>from the decision row: the grade, the routed exposure (and its currency, from the routing basis — never the
 *       application's currency), the deviation count, the segment, the exposure norms and the eligibility verdict in
 *       its routing basis, and the facility types of the facility lines the route counted (as routing's own deal facts
 *       read them: every type, so a mixed deal falls outside a scope naming only one);</li>
 *   <li>from origination's credit inputs (the application's own fields, set at creation): scheme, sector, facility
 *       type, jurisdiction, and the confirmed spread's ratios (financials are locked once a deal is routed); the tenor
 *       is the live lane's own — the longest facility / sublimit tenor of record in origination's deal envelope
 *       ({@code AutoDecisionService.dealTenorMonths}; the structure is locked once a deal is routed), not stated when
 *       the envelope cannot be read;</li>
 *   <li>from risk-service: the PD, only while the rating of record is shown to be the one the decision was routed on
 *       (same grade, same lane, and computed no later than the routing — or, in the bank's rating-system lane, the same
 *       external rating and authorisation).</li>
 * </ul>
 * <p>NOT stated on that basis, with the reason: {@code pricing.raroc} / {@code pricing.belowHurdle} and the
 * pricing-of-record evidence (the row records RAROC 0 and not-below-hurdle when no pricing existed at routing, so it
 * cannot tell them from a real price), {@code rating.overridden}, KYC, screening and EWS. A routed decision evidences
 * a confirmed spread and a confirmed rating (routing refuses otherwise). Nothing is guessed: a missing fact is
 * NOT_EVALUATED, which is REFER — the preview never declines a case the live lane would refer for a missing fact.</p>
 *
 * <p><b>A bounded run</b> (ENG-03). At most {@link #MAX_CASES} most recent cases are selected, and the run stops
 * once its time budget ({@code helix.decision.auto-preview.time-budget-seconds}, default
 * {@value #DEFAULT_TIME_BUDGET_SECONDS} s) is spent: the response is then {@code truncated} with
 * {@code casesEvaluated} / {@code casesNotEvaluated}, and config-service refuses to record it as the model-risk
 * evidence. An upstream that does not answer (no answer, or 502 / 503 / 504) is not read again in the same run: every
 * later case states those facts NOT_STATED with the reason ({@code upstreamOutages}, each entry saying whether the
 * missing facts are ones the candidate's rules or scope test: {@code affectsRuleFacts}). config-service refuses to
 * record a preview with an entry that does: origination-service always does (its scheme tag decides scope),
 * risk-service only when a rule of the candidate tests {@code rating.pd} (the one fact it states here), and
 * portfolio-service never (it states only the later performance, which no rule reads). Per-case reads use this
 * service's own bounded clients (3 s connect / 8 s read, at most four per case — risk, origination's credit inputs,
 * origination's deal envelope for the tenor of record, portfolio: about 44 s), so a run lasts at most the budget plus
 * one case's reads (about 89 s with the default budget).</p>
 *
 * <p><b>Three timeouts move together.</b> config-service's reader ({@code config.decision-preview}, 100 s) must wait
 * longer than the budget plus one case's reads, and the gateway's bound on config-service's route (the global
 * {@code HELIX_GATEWAY_RESPONSE_TIMEOUT}, 120 s: {@code POST /config/api/rulepacks/{id}/preview-ack} is on the plain
 * {@code /config/**} route) must be longer than that reader's wait. A budget above about 56 s therefore needs
 * {@code helix.http.clients.config.decision-preview.read-timeout} raised, and a reader above 120 s needs the gateway's
 * bound raised (or the ack put on a long config route). This service warns at boot when its budget outgrows the
 * reader's shipped wait. The UI's own read is on the gateway's {@code decision-service-long} route (900 s).</p>
 *
 * <p>Later performance of an approval comes from portfolio-service's exposure (days past due, stage, status), or is
 * NOT_STATED with the reason (not booked, unreadable).</p>
 */
@Service
public class AutoDecisionPreviewService {

    private static final Logger log = LoggerFactory.getLogger(AutoDecisionPreviewService.class);

    static final int MAX_CASES = 500;
    /** The run's default time budget; config-service's reader of the preview waits 100 s (config.decision-preview). */
    static final long DEFAULT_TIME_BUDGET_SECONDS = 45;
    /** config-service's shipped wait for this preview ({@code config.decision-preview} read timeout). */
    static final long CONFIG_READER_WAIT_SECONDS = 100;
    /** One case's worst bounded reads after the budget check: risk, origination's credit inputs, origination's deal
     *  envelope (the tenor of record), portfolio, each 3 s + 8 s. */
    static final long ONE_CASE_READS_SECONDS = 44;
    static final List<String> PEOPLE = List.of("APPROVE", "CONDITIONAL_APPROVE", "DECLINE");
    static final List<String> WOULD_BE = List.of("AUTO_DECLINE", "AUTO_APPROVE", "REFER");

    static final String RISK = "risk-service";
    static final String ORIGINATION = "origination-service";
    static final String PORTFOLIO = "portfolio-service";

    private final DecisionMemoryEntryRepository entries;
    private final DecisionMemoryIndexer indexer;
    private final DecisionMemoryScope scopes;
    private final CreditDecisionRepository decisions;
    private final AutoDecisionRepository autoDecisions;
    private final AutoDecisionShadowRepository shadows;
    private final TransactionTemplate tx;
    private final RestClient config;
    private final RestClient portfolio;
    private final RestClient risk;
    private final RestClient origination;
    private final Duration timeBudget;
    private final ObjectMapper json = new ObjectMapper().findAndRegisterModules();

    public AutoDecisionPreviewService(DecisionMemoryEntryRepository entries, DecisionMemoryIndexer indexer,
                                      DecisionMemoryScope scopes, CreditDecisionRepository decisions,
                                      AutoDecisionRepository autoDecisions, AutoDecisionShadowRepository shadows,
                                      PlatformTransactionManager txm,
                                      @Value("${helix.config-service.base-url}") String configUrl,
                                      @Value("${helix.portfolio-service.base-url:http://localhost:8086}") String portfolioUrl,
                                      @Value("${helix.risk-service.base-url:http://localhost:8084}") String riskUrl,
                                      @Value("${helix.origination-service.base-url:http://localhost:8083}") String originationUrl,
                                      @Value("${helix.decision.auto-preview.time-budget-seconds:"
                                              + DEFAULT_TIME_BUDGET_SECONDS + "}") long budgetSeconds) {
        this.entries = entries;
        this.indexer = indexer;
        this.scopes = scopes;
        this.decisions = decisions;
        this.autoDecisions = autoDecisions;
        this.shadows = shadows;
        this.tx = new TransactionTemplate(txm);
        this.tx.setReadOnly(true);
        this.config = HelixRestClients.named("decision.auto-preview.config")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8)).build(configUrl);
        this.portfolio = HelixRestClients.named("decision.auto-preview.portfolio")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8)).build(portfolioUrl);
        this.risk = HelixRestClients.named("decision.auto-preview.risk")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8)).build(riskUrl);
        this.origination = HelixRestClients.named("decision.auto-preview.origination")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8)).build(originationUrl);
        if (budgetSeconds <= 0) {
            log.warn("helix.decision.auto-preview.time-budget-seconds={} is not a positive number of seconds; the"
                    + " default {} s applies", budgetSeconds, DEFAULT_TIME_BUDGET_SECONDS);
            budgetSeconds = DEFAULT_TIME_BUDGET_SECONDS;
        }
        if (budgetSeconds + ONE_CASE_READS_SECONDS > CONFIG_READER_WAIT_SECONDS) {
            log.warn("helix.decision.auto-preview.time-budget-seconds={} plus one case's reads (about {} s) is longer"
                    + " than config-service's shipped {} s wait for the preview (config.decision-preview), so the"
                    + " model-risk acknowledgement would time out: raise"
                    + " helix.http.clients.config.decision-preview.read-timeout with it, and the gateway's bound on the"
                    + " config route (HELIX_GATEWAY_RESPONSE_TIMEOUT) when that goes above 120 s",
                    budgetSeconds, ONE_CASE_READS_SECONDS, CONFIG_READER_WAIT_SECONDS);
        }
        this.timeBudget = Duration.ofSeconds(budgetSeconds);
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> preview(String packCode, Integer version, String actor) {
        if (packCode == null || packCode.isBlank() || version == null) {
            throw ApiException.badRequest("packCode and version are required");
        }
        Run run = new Run(timeBudget);   // the budget covers the whole run, the pack and memory reads included
        DecisionMemoryScope.Scope scope = scopes.resolveForBankWideRead(actor);   // 400 without X-Actor, 403 with no memory role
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
        // risk-service states only rating.pd here: its outage leaves the matrix as it is unless a rule tests the PD.
        run.riskStatesRuleFacts = testsFact(payload, "rating.pd");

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
        int inScope = cases.size();
        boolean capped = inScope > MAX_CASES;
        if (capped) cases = new ArrayList<>(cases.subList(0, MAX_CASES));

        Map<String, Map<String, Integer>> matrix = new LinkedHashMap<>();
        for (String w : WOULD_BE) {
            Map<String, Integer> row = new LinkedHashMap<>();
            for (String pe : PEOPLE) row.put(pe, 0);
            matrix.put(w, row);
        }
        List<Map<String, Object>> rowsOut = new ArrayList<>();
        List<Map<String, Object>> declinesOfApprovals = new ArrayList<>();
        List<Map<String, Object>> approvalsOfApprovals = new ArrayList<>();
        List<Map<String, Object>> approvalsOfDeclines = new ArrayList<>();
        Map<String, Integer> basisCounts = new TreeMap<>();
        int reached = 0;
        boolean approveMode = "APPROVE_AND_DECLINE".equals(mode);
        int approvalsNotAssessable = 0;
        for (DecisionMemoryEntry e : cases) {
            if (run.spent()) break;   // the time budget: the rest are NOT evaluated, and the response says so
            reached++;
            CreditDecision d = tx.execute(s -> decisions.findById(e.getDecisionId()).orElse(null));
            if (d == null) {
                excluded.merge("decision row not held", 1, Integer::sum);
                continue;
            }
            Inputs in = inputs(e, d, run);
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
            // Review b-autodecision-3 (APPROVE_AND_DECLINE only, so every other mode's preview is unchanged): the
            // evidence items the matched approving scheme requires that this case's inputs do not state at all.
            List<String> evidenceAbsent = approveMode ? absentEvidence(payload, r.schemeCode(), in.evidence()) : List.of();
            if (!evidenceAbsent.isEmpty()) {
                row.put("evidenceNotStated", evidenceAbsent);
                if (evidenceAbsent.stream().anyMatch(AutoDecisionPolicyValidator.APPROVAL_EVIDENCE::contains)) {
                    approvalsNotAssessable++;
                }
            }
            row.put("agrees", agrees(wouldBe, people));
            rowsOut.add(row);
            boolean approved = !"DECLINE".equals(people);
            if (approved && r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_DECLINE) {
                Map<String, Object> x = new LinkedHashMap<>(row);
                x.put("laterPerformance", performance(d.getApplicationReference(), run));
                declinesOfApprovals.add(x);
            } else if (approved && r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE) {
                Map<String, Object> x = new LinkedHashMap<>(row);
                x.put("laterPerformance", performance(d.getApplicationReference(), run));
                approvalsOfApprovals.add(x);
            } else if (!approved && r.outcome() == AutoDecisionEvaluator.Outcome.AUTO_APPROVE) {
                // Week 3: the deals people DECLINED that the candidate would approve, with the people's reasons.
                Map<String, Object> x = new LinkedHashMap<>(row);
                x.put("peopleReasonCodes", d.getReasonCodes() == null ? List.of() : d.getReasonCodes());
                approvalsOfDeclines.add(x);
            }
        }
        int notEvaluated = cases.size() - reached;
        boolean truncated = notEvaluated > 0;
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
            case "APPROVE_AND_DECLINE" -> "In APPROVE_AND_DECLINE the policy acts on AUTO_DECLINE and AUTO_APPROVE; an"
                    + " approval is made only within the scheme's approval caps and DoA ceiling, with every evidence item"
                    + " (on the decision-of-record basis pricing is not stated, so only cases with the lane's stored"
                    + " SHADOW inputs can be approved here). The lane gathers pricingAccepted and noDeviations only for a"
                    + " scheme that lists them, so a stored case can be approved here only when the earlier SHADOW /"
                    + " DECLINE_ONLY version it was evaluated under listed both in requiredEvidence; the cases that"
                    + " cannot are counted in approvalsNotAssessable, each naming its evidenceNotStated";
            case "SHADOW" -> "In SHADOW the policy decides nothing; the would-be outcome is recorded beside the human route";
            default -> "In OFF the policy is not evaluated";
        });
        out.put("scope", Map.of("level", DecisionMemoryScope.BANK_WIDE, "statement",
                "Every past credit decision a person (or a committee) made in " + (jurisdiction == null ? "every jurisdiction"
                        : jurisdiction) + " that the decision memory holds; automated decisions are excluded (the column"
                        + " is what people decided)."));
        out.put("memoryLastIndexRun", indexer.lastRun());
        out.put("casesConsidered", rowsOut.size());
        out.put("casesInScope", inScope);
        out.put("caseCap", MAX_CASES);
        out.put("caseCapApplied", capped);
        if (capped) {
            out.put("caseCapNote", "Only the " + MAX_CASES + " most recent of the " + inScope
                    + " cases in scope were selected for the preview");
        }
        out.put("casesSelected", cases.size());
        out.put("casesEvaluated", reached);
        out.put("casesNotEvaluated", notEvaluated);
        out.put("timeBudgetSeconds", timeBudget.toSeconds());
        out.put("truncated", truncated);
        if (truncated) {
            out.put("truncatedReason", "TIME_BUDGET");
            out.put("truncatedNote", "The run's time budget of " + timeBudget.toSeconds() + " s was spent after "
                    + reached + " of the " + cases.size() + " selected cases, so the " + notEvaluated + " older case(s)"
                    + " were not evaluated and the matrix covers only the cases evaluated. A truncated preview cannot be"
                    + " recorded as the model-risk evidence; run it again when the services it reads answer faster.");
        }
        if (!run.down.isEmpty()) out.put("upstreamOutages", run.outages());
        out.put("casesExcluded", excluded);
        out.put("inputsBasisCounts", basisCounts);
        out.put("matrix", matrix);
        out.put("matrixAxes", Map.of("rows", "the candidate's would-be outcome", "columns", "the people's decision"));
        out.put("agreement", agreement);
        out.put("wouldBeDeclinesOfApprovedDeals", declinesOfApprovals);
        out.put("wouldBeApprovalsOfApprovedDeals", approvalsOfApprovals);
        out.put("wouldBeApprovalsOfDeclinedDeals", approvalsOfDeclines);
        if (approveMode) {
            out.put("approvalsNotAssessable", approvalsNotAssessable);
            out.put("approvalsNotAssessableBasis", approvalsNotAssessable + " of the " + rowsOut.size() + " case(s)"
                    + " considered state no " + String.join(" / ", AutoDecisionPolicyValidator.APPROVAL_EVIDENCE)
                    + " evidence for their approving scheme, so the candidate cannot approve them here whatever their"
                    + " facts (they REFER as MISSING_EVIDENCE)");
        }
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

    /**
     * Review b-autodecision-3: the {@code requiredEvidence} items of the candidate's scheme {@code schemeCode} that are
     * ABSENT from a case's evidence (not stated at all — a stated false is a real answer, not counted), when that scheme
     * approves (states {@code approveWhen}); empty otherwise.
     */
    @SuppressWarnings("unchecked")
    static List<String> absentEvidence(Map<String, Object> payload, String schemeCode, Map<String, Boolean> evidence) {
        if (schemeCode == null || !(payload.get("schemes") instanceof List<?> schemes)) return List.of();
        for (Object o : schemes) {
            if (!(o instanceof Map<?, ?> m) || !schemeCode.equals(String.valueOf(m.get("code")))) continue;
            Map<String, Object> scheme = (Map<String, Object>) m;
            if (!(scheme.get("approveWhen") instanceof List<?> aw) || aw.isEmpty()) return List.of();
            if (!(scheme.get("requiredEvidence") instanceof List<?> req)) return List.of();
            List<String> out = new ArrayList<>();
            for (Object k : req) {
                String key = String.valueOf(k);
                if (evidence == null || !evidence.containsKey(key)) out.add(key);
            }
            return out;
        }
        return List.of();
    }

    private record Inputs(String basis, DealSelector.Facts deal, Map<String, Boolean> evidence, Map<String, Object> facts,
                          List<String> notStated) {
    }

    /** One upstream read: the body, or why there is none (the HTTP status when the upstream answered). */
    private record Read<T>(T body, Integer status, String reason) {
    }

    /**
     * One run's clock and fail-fast state. An upstream that did not answer (no answer, or 502 / 503 / 504) is not read
     * again in the same run: the later cases state its facts NOT_STATED with the reason, so a hung service costs one
     * bounded read, not one per case.
     */
    private static final class Run {
        final long startedNanos = System.nanoTime();
        final long budgetNanos;
        final Map<String, String> down = new LinkedHashMap<>();
        final Map<String, String> downOn = new LinkedHashMap<>();
        final Map<String, Integer> skipped = new LinkedHashMap<>();
        /** Whether a rule of the candidate tests rating.pd (set once the pack is read; true until then). */
        boolean riskStatesRuleFacts = true;

        Run(Duration budget) {
            this.budgetNanos = budget.toNanos();
        }

        boolean spent() {
            return System.nanoTime() - startedNanos >= budgetNanos;
        }

        List<Map<String, Object>> outages() {
            List<Map<String, Object>> out = new ArrayList<>();
            down.forEach((service, reason) -> {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("service", service);
                m.put("reason", reason);
                m.put("firstFailedOn", downOn.get(service));
                m.put("readsNotMade", skipped.getOrDefault(service, 0));
                m.put("affectsRuleFacts", statesRuleFacts(service));
                m.put("effect", effect(service));
                out.add(m);
            });
            return out;
        }

        /**
         * Whether the service states a fact the candidate's rules or scope test. origination-service always does (the
         * scheme tag it states decides the scope). risk-service states only rating.pd here, so it does only when a
         * rule of the candidate tests the PD. portfolio-service is read only for the later performance of a would-be
         * decision, which no rule reads, so its outage leaves the matrix and every outcome as they are. A service not
         * named here is treated as stating rule facts (the conservative reading).
         */
        boolean statesRuleFacts(String service) {
            if (PORTFOLIO.equals(service)) return false;
            if (RISK.equals(service)) return riskStatesRuleFacts;
            return true;
        }

        String effect(String service) {
            return switch (service) {
                case RISK -> riskStatesRuleFacts
                        ? "Not read again in this run: rating.pd is not stated for the later cases read from the"
                                + " decision of record, so they REFER wherever a rule tests the PD"
                        : "Not read again in this run: rating.pd is not stated for the later cases read from the"
                                + " decision of record; no rule of this candidate tests the PD, so the matrix and every"
                                + " outcome are unaffected";
                case ORIGINATION -> "Not read again in this run: the scheme, sector, tenor, facility type and ratios are"
                        + " not stated for the later cases read from the decision of record, so they REFER as out of"
                        + " scope or wherever a rule tests them";
                case PORTFOLIO -> "Not read again in this run: the later performance of the later listed would-be"
                        + " decisions is not stated; no rule reads it, so the matrix and every outcome are unaffected";
                default -> "Not read again in this run: the facts it states are not stated for every later case, which"
                        + " REFERs wherever a rule tests them";
            };
        }
    }

    /**
     * Whether a decline or approval rule of any scheme of {@code payload} tests {@code fact} (the validator's closed
     * vocabulary names facts exactly; compared trimmed, ignoring case). A shape this cannot read counts as testing it.
     */
    static boolean testsFact(Map<String, Object> payload, String fact) {
        if (payload == null || !(payload.get("schemes") instanceof List<?> schemes)) return true;
        for (Object s : schemes) {
            if (!(s instanceof Map<?, ?> scheme)) return true;
            for (String list : List.of("declineWhen", "approveWhen")) {
                Object rules = scheme.get(list);
                if (rules == null) continue;
                if (!(rules instanceof List<?> rl)) return true;
                for (Object r : rl) {
                    if (!(r instanceof Map<?, ?> rule)) return true;
                    if (rule.get("fact") != null && String.valueOf(rule.get("fact")).trim().equalsIgnoreCase(fact)) {
                        return true;
                    }
                }
            }
        }
        return false;
    }

    private static <T> Read<T> read(Run run, String service, String ref, Supplier<T> call) {
        String down = run.down.get(service);
        if (down != null) {
            run.skipped.merge(service, 1, Integer::sum);
            return new Read<>(null, null, service + " did not answer earlier in this preview (" + down
                    + "), so it was not read again");
        }
        try {
            T body = call.get();
            return body == null ? new Read<>(null, 200, service + " answered nothing") : new Read<>(body, 200, null);
        } catch (RestClientResponseException e) {
            int s = e.getStatusCode().value();
            String reason = UpstreamErrors.reason(service, e);
            if (s == 502 || s == 503 || s == 504) outage(run, service, ref, reason);
            return new Read<>(null, s, reason);
        } catch (RuntimeException e) {
            String reason = UpstreamErrors.reason(service, e);
            if (noAnswer(e)) outage(run, service, ref, reason);
            return new Read<>(null, null, reason);
        }
    }

    /**
     * True when the upstream gave no answer — refused, unreachable, or timed out (the connection, the headers or a
     * stalled body) — as opposed to an answer this service could not read (a malformed body is case-specific).
     */
    static boolean noAnswer(Throwable e) {
        if (e instanceof ResourceAccessException) return true;
        for (Throwable t = e; t != null; t = t.getCause() == t ? null : t.getCause()) {
            if (t instanceof com.fasterxml.jackson.core.JsonProcessingException) return false;
            if (t instanceof java.io.IOException) return true;
        }
        return false;
    }

    private static void outage(Run run, String service, String ref, String reason) {
        run.down.putIfAbsent(service, reason);
        run.downOn.putIfAbsent(service, ref);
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
        if (AutoDecisionPolicyValidator.APPROVE_MODE.equals(mode)) {
            // The lane's own approval gates (DoA ceiling, eligibility, a standing decision) are evaluated at the route,
            // not here: an AUTO_APPROVE in this column may still REFER on them.
            return o == AutoDecisionEvaluator.Outcome.REFER ? "REFER" : o.name();
        }
        return "REFER";
    }

    @SuppressWarnings("unchecked")
    private Inputs inputs(DecisionMemoryEntry e, CreditDecision d, Run run) {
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
        // 2. The decision of record and the application's own fields — each from the source the live lane read.
        String ref = d.getApplicationReference();
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = new LinkedHashMap<>();
        Map<String, Boolean> evidence = new LinkedHashMap<>();
        Map<String, Object> basis = d.getRoutingBasis() == null ? Map.of() : d.getRoutingBasis();
        evidence.put("spreadConfirmed", true);    // routing refuses an unconfirmed spread
        evidence.put("ratingConfirmed", true);    // routing refuses an unconfirmed rating
        facts.put("spreadConfirmed", true);
        facts.put("rating.confirmed", true);
        if (d.getFinalGrade() != null) facts.put("rating.grade", d.getFinalGrade());

        // The PD: the decision row records the grade it was routed on, not the PD. risk-service's PD is quoted ONLY
        // while its rating of record is shown to be the one the decision was routed on; otherwise it is not stated.
        Read<Map<String, Object>> rs = read(run, RISK, ref,
                () -> (Map<String, Object>) risk.get().uri("/api/risk/{ref}", ref).retrieve().body(Map.class));
        if (rs.body() == null) {
            notStated.add("rating.pd (risk-service's rating of record could not be read: " + rs.reason() + ")");
        } else {
            String why = notTheRoutedRating(d, basis, rs.body());
            Object pd = rs.body().get("rating") instanceof Map<?, ?> rm ? rm.get("pd") : null;
            if (why != null) {
                notStated.add("rating.pd (" + why + ")");
            } else if (pd instanceof Number n && Double.isFinite(n.doubleValue())) {
                facts.put("rating.pd", n.doubleValue());
            } else {
                notStated.add("rating.pd (the rating of record states no PD)");
            }
        }
        notStated.add("rating.overridden (the decision row does not state whether the grade it was routed on was an"
                + " override)");
        // The row's raroc / belowHurdle are primitives routing fills with 0.0 / false when no pricing of record
        // existed, so they cannot tell "RAROC 0" from "no price": the live lane states pricing.* only when a price
        // existed, so they are never stated from the row (a pricing rule is NOT_EVALUATED: REFER).
        notStated.add("pricing.raroc, pricing.belowHurdle and the pricing-of-record evidence (the decision row records"
                + " a RAROC of 0 and not below hurdle when no pricing of record existed at routing, so it cannot tell"
                + " them from a real price)");
        if (d.getDeviations() != null) {
            facts.put("deal.deviationCount", d.getDeviations().size());
        } else {
            notStated.add("deal.deviationCount (the decision row states no deviation list)");
        }
        if (d.getRoutedExposure() != null) {
            facts.put("deal.amount", d.getRoutedExposure());
        } else {
            notStated.add("deal.amount (the decision was routed before the routed exposure was recorded)");
        }
        if (d.getSegment() != null) facts.put("deal.segment", d.getSegment());   // routing recorded the application's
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
        notStated.add("kycVerified, screeningClear and ews.openSignals (not stated by the decision of record)");
        // The routed exposure's currency is the one its routing basis names (the DoA matrix's), never the
        // application's: nothing is converted, so a stand-in currency could put the deal inside a scheme's cap.
        String currency = basis.get("matrixCurrency") != null ? String.valueOf(basis.get("matrixCurrency"))
                : basis.get("currency") != null ? String.valueOf(basis.get("currency")) : null;
        if (currency == null && d.getRoutedExposure() != null) {
            notStated.add("the routed exposure's currency (the decision's routing basis names none)");
        }
        // The application's own fields (scheme, sector, facility type, tenor, jurisdiction: set at creation) and the
        // confirmed spread's ratios, from the read the live lane makes — never the memory's counterparty fallbacks.
        String scheme = null, sector = null, jurisdiction = e.getJurisdiction();
        UpstreamClient.CreditInputsDto in = null;
        Read<UpstreamClient.CreditInputsDto> ci = read(run, ORIGINATION, ref,
                () -> origination.get().uri("/api/applications/{ref}/credit-inputs", ref).retrieve()
                        .body(UpstreamClient.CreditInputsDto.class));
        if (ci.body() != null) {
            in = ci.body();
            scheme = in.scheme();
            sector = in.sector();
            jurisdiction = in.jurisdiction();
            // Review b-r2-3: the tenor fact the live lane reads — the deal's longest facility / sublimit tenor of
            // record, by the lane's own rule (AutoDecisionService.dealTenorMonths) over the same origination read
            // (the deal envelope routing made; the structure is locked once routed), never the header alone.
            Read<UpstreamClient.DealEnvelopeDto> env = read(run, ORIGINATION, ref,
                    () -> origination.get().uri("/api/applications/{ref}/envelope", ref).retrieve()
                            .body(UpstreamClient.DealEnvelopeDto.class));
            Integer tenor = env.body() == null ? null
                    : AutoDecisionService.dealTenorMonths(in.tenorMonths(), env.body().facilities());
            if (tenor != null) {
                facts.put("deal.tenorMonths", tenor);
            } else {
                notStated.add("deal.tenorMonths (" + (env.body() == null
                        ? "the deal's facilities of record could not be read: " + env.reason()
                        : "a proposed facility or sublimit of record states no positive tenor") + ")");
            }
            if (sector != null) facts.put("deal.sector", sector);
            if (in.facilityType() != null) facts.put("deal.facilityType", in.facilityType());
            if (Boolean.TRUE.equals(in.spreadConfirmed()) && in.ratios() != null) {
                in.ratios().forEach((k, v) -> { if (v != null && Double.isFinite(v)) facts.put("ratio." + k, v); });
            } else {
                notStated.add("ratios (the spread of record is not confirmed now)");
            }
        } else {
            notStated.add("the application's scheme, tenor, sector, facility type and ratios (" + ci.reason() + ")");
        }
        List<String> facilityTypes = routedFacilityTypes(basis, in, notStated);
        DealSelector.Facts deal = DealSelector.Facts.of(jurisdiction, d.getSegment(), facilityTypes, scheme, sector,
                d.getRoutedExposure(), currency);
        return new Inputs("DECISION_OF_RECORD", deal, evidence, facts, notStated);
    }

    /**
     * The facility types routing's deal facts were formed on ({@code DecisionService.dealFacts}): every type of the
     * facility lines the route counted, else (no line names one) the application's facility type. A decision whose
     * routing basis lists no facility lines states none — a scope naming facility types then REFERs.
     */
    static List<String> routedFacilityTypes(Map<String, Object> basis, UpstreamClient.CreditInputsDto in,
                                            List<String> notStated) {
        if (!(basis.get("facilities") instanceof List<?> lines)) {
            notStated.add("the deal's facility types (the decision's routing basis lists no facility lines)");
            return List.of();
        }
        LinkedHashSet<String> types = new LinkedHashSet<>();
        for (Object o : lines) {
            if (o instanceof Map<?, ?> m && m.get("facilityType") != null && !String.valueOf(m.get("facilityType")).isBlank()) {
                types.add(String.valueOf(m.get("facilityType")));
            }
        }
        if (types.isEmpty() && in != null && in.facilityType() != null) types.add(in.facilityType());
        return new ArrayList<>(types);
    }

    /**
     * Null when risk-service's rating of record NOW is shown to be the rating {@code d} was routed on — the same grade,
     * the same lane, and (Helix's lane) computed no later than the routing, or (the bank's rating-system lane) the same
     * external rating, authorisation and flag the routing basis recorded; else why not.
     */
    static String notTheRoutedRating(CreditDecision d, Map<String, Object> basis, Map<String, Object> summary) {
        if (!(summary.get("rating") instanceof Map<?, ?> rating)) return "risk-service states no rating of record now";
        Object grade = rating.get("finalGrade");
        if (d.getFinalGrade() == null || grade == null || !d.getFinalGrade().equals(String.valueOf(grade))) {
            return "the rating of record no longer carries the grade the decision was routed on";
        }
        Map<?, ?> then = basis.get("ratingOfRecord") instanceof Map<?, ?> t ? t : null;
        Map<?, ?> now = summary.get("ratingOfRecord") instanceof Map<?, ?> b ? b : null;
        boolean externalNow = now != null && "EXTERNAL".equals(String.valueOf(now.get("lane")));
        if ((then != null) != externalNow) {
            return "the rating of record is now in " + (externalNow ? "the bank's rating-system lane" : "Helix's own lane")
                    + ", not the lane the decision was routed in";
        }
        if (externalNow) {
            if (then.get("externalRatingId") == null) return "the decision's routing basis names no external rating";
            for (String k : List.of("externalRatingId", "authorisationId", "flag")) {
                if (!Objects.equals(str(then.get(k)), str(now.get(k)))) {
                    return "the bank's rating of record is no longer the one the decision was routed on";
                }
            }
            return null;
        }
        Instant ratedAt = instant(str(rating.get("createdAt")));
        if (ratedAt == null) {
            return "the rating of record states no computation time, so it cannot be shown to be the one the decision"
                    + " was routed on";
        }
        if (d.getCreatedAt() == null) return "the decision row states no routing time";
        if (ratedAt.isAfter(d.getCreatedAt())) return "the deal was re-rated after the decision was routed";
        return null;
    }

    /**
     * The automated lane's stored inputs for the route of {@code d}: a SHADOW bound to it, else a REFER evaluation
     * recorded by that route (an evaluation that formed an automated decision belongs to that decision's route).
     */
    private Map<String, Object> storedInputs(CreditDecision d) {
        List<AutoDecisionShadow> sh = tx.execute(s -> shadows.findByApplicationReferenceOrderByIdDesc(d.getApplicationReference()));
        for (AutoDecisionShadow x : sh == null ? List.<AutoDecisionShadow>of() : sh) {
            if (d.getId().equals(x.getRoutedDecisionId()) && x.getInputs() != null) return x.getInputs();
        }
        List<AutoDecision> ev = tx.execute(s -> autoDecisions.findByApplicationReferenceOrderByIdDesc(d.getApplicationReference()));
        Instant routedAt = d.getCreatedAt();
        for (AutoDecision a : ev == null ? List.<AutoDecision>of() : ev) {
            if (a.getInputs() == null || a.getCreatedAt() == null || routedAt == null) continue;
            if (a.getDecisionId() != null) continue;   // it formed the automated decision #decisionId, not this route
            // recorded by the same route, just before its write (within a minute of it, never after it)
            if (!a.getCreatedAt().isAfter(routedAt) && a.getCreatedAt().isAfter(routedAt.minusSeconds(60))) {
                return a.getInputs();
            }
        }
        return null;
    }

    /** Later performance of an approved deal, from portfolio-service; NOT_STATED with the reason otherwise. */
    @SuppressWarnings("unchecked")
    private Map<String, Object> performance(String reference, Run run) {
        Map<String, Object> m = new LinkedHashMap<>();
        Read<Map<String, Object>> r = read(run, PORTFOLIO, reference,
                () -> (Map<String, Object>) portfolio.get().uri("/api/portfolio/exposures/{r}", reference).retrieve()
                        .body(Map.class));
        if (r.body() == null) {
            m.put("status", "NOT_STATED");
            m.put("reason", Integer.valueOf(404).equals(r.status()) ? "not booked in the portfolio"
                    : Integer.valueOf(200).equals(r.status()) ? "portfolio-service answered no exposure record" : r.reason());
            return m;
        }
        Map<String, Object> x = r.body();
        m.put("status", "STATED");
        m.put("daysPastDue", x.get("daysPastDue"));
        m.put("stage", x.get("stage"));
        m.put("exposureStatus", x.get("status"));
        m.put("finalGrade", x.get("finalGrade"));
        m.put("originationGrade", x.get("originationGrade"));
        Object dpd = x.get("daysPastDue");
        m.put("delinquent", dpd instanceof Number n ? n.intValue() > 30 : null);
        m.put("source", "portfolio GET /api/portfolio/exposures/{ref}");
        return m;
    }

    private String fingerprint(Map<String, Object> out) {
        try {
            Map<String, Object> core = new LinkedHashMap<>();
            for (String k : List.of("packCode", "version", "mode", "casesConsidered", "casesSelected", "casesNotEvaluated",
                    "truncated", "matrix", "agreement", "cases")) {
                core.put(k, out.get(k));
            }
            byte[] h = java.security.MessageDigest.getInstance("SHA-256").digest(json.writeValueAsBytes(core));
            return java.util.HexFormat.of().formatHex(h);
        } catch (Exception e) {
            return null;
        }
    }

    private static Instant instant(String iso) {
        if (iso == null || iso.isBlank()) return null;
        try {
            return Instant.parse(iso.trim());
        } catch (java.time.format.DateTimeParseException e) {
            try {
                return java.time.OffsetDateTime.parse(iso.trim()).toInstant();
            } catch (java.time.format.DateTimeParseException e2) {
                return null;
            }
        }
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    static final Set<String> PEOPLE_SET = Set.copyOf(PEOPLE);
}
