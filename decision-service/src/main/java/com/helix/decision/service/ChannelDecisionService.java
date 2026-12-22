package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.http.HelixRestClients;
import com.helix.common.ingest.ChannelIntakePolicy;
import com.helix.common.notify.LifecycleNotice;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.notify.NoticeMasterReader;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.CounterpartyDto;
import com.helix.decision.client.UpstreamClient.CreditInputsDto;
import com.helix.decision.client.UpstreamClient.MasterRecordDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.entity.AutoDecision;
import com.helix.decision.entity.ChannelDecision;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.ChannelDecisionRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.ReentrantLock;

/**
 * BDB H.7: a channel's instant decision ({@code POST /api/channel-decisions/{ref}}) and its reads.
 *
 * <p><b>Who.</b> Only a channel's registered API client named on the application's own channel's
 * {@code CHANNEL_INTAKE_POLICY} ({@code apiclient.<clientId>}) asks; a person or an AI principal is 403. An application
 * of another channel, one that did not come through the intake, and an unknown reference are the SAME 404.</p>
 *
 * <p><b>What.</b> It is a request for the AUTOMATED lane, never "decide as system": a body naming an outcome is 400. With
 * the policy's {@code instantDecision} off it is 409 and nothing is routed. A deal with a decision of record gets it
 * back ({@code replayed}). Otherwise the internal readiness is computed from the owners' reads; not ready is REFER with
 * nothing routed; ready calls {@link DecisionService#routeAutomatedOnly}, which runs only the automated lane under the
 * route lock. A REFER never routes: the RM of record routes the deal as a person (the router of record is the SoD
 * exclusion). An automated decided result's lifecycle is delivered through {@link LifecycleNotifier#onDecided}.</p>
 *
 * <p><b>What the channel sees.</b> A status only (RECEIVED / INFORMATION_REQUIRED with {@code documentsRequired} /
 * IN_REVIEW / APPROVED / DECLINED / WITHDRAWN), the request id, the latency fields and facts drawn ONLY from
 * {@link LifecycleNoticeService#APPLICANT_VARS}. An automated outcome is shown only when the applicant-notice gate would
 * not hold it: the gate's verdict on the decision's own decided notice ({@link AutomatedDeclineNoticeGate#holdReason}),
 * or its decision-row verdict ({@link AutomatedDeclineNoticeGate#applicantHoldReason}) when no notice row states the
 * decision; held, under review, or an unreadable notice store or gate reads IN_REVIEW. Nothing names a readiness item,
 * a refer reason, an authority or an outcome code.</p>
 *
 * <p><b>Latency.</b> Measured server side from receipt to answer and stated on every answer against the policy's
 * {@code decisionLatencyBudgetMs}; over budget the answer is unchanged and {@code CHANNEL_DECISION_OVER_BUDGET} goes on
 * the trail. A route is never interrupted to meet the budget.</p>
 *
 * <p><b>The bank-wide route lock.</b> An outside client's requests never queue on it more than once per application
 * at a time, and a repeat that would change nothing never takes it. A ready request is first answered, without waiting
 * for anything, from what is already recorded: a decision of record is replayed, and a REFER on the same facts
 * (readiness, credit inputs, risk's summary and the in-force automated policy) within
 * {@code helix.decision.channel.repeat-window-seconds} is answered from that evaluation, the lane not run again. Only
 * then does it try this application's own gate (one request at a time per reference, in this instance) for at most
 * {@code helix.decision.channel.gate-wait-ms} (shipped 250) or the policy's latency budget, whichever is shorter (review
 * fix a-r2-4: a burst on one deal parks no request thread for the whole budget). A request that does not get the gate
 * reads the record once more — a decision of record or the evaluation of the request ahead is its answer (review fix
 * a-r2-3) — and otherwise is answered IN_REVIEW, recorded {@code BUSY}, routing nothing. Through the gate it reads the
 * record again and only then runs the lane. None of it touches a person's route: the gate is the channel path's alone
 * and a repeat writes only its own row. The gate is per-instance load shedding; one decision per deal is the cluster-wide
 * route lock's and the lane's own re-reads'.</p>
 *
 * <p><b>Which evaluation a REFER cites</b> (review fix a-r2-5): exactly the one the lane states it used
 * ({@link DecisionService.AutomatedOnly#evaluated}: the REFER row it wrote, or the earlier row of the same evaluation its
 * dedupe matched, cited {@code SAME_EVALUATION_AS_RECORDED}); a lane that evaluated nothing says why in terms of the pack
 * and mode it read itself ({@code AUTOMATED_LANE_NOT_DECIDING}). Where that pack is not the one this request's facts key
 * was formed on (it changed while the request waited), the row carries no facts key, so it is never a repeat's source.</p>
 */
@Service
public class ChannelDecisionService {

    private static final Logger log = LoggerFactory.getLogger(ChannelDecisionService.class);

    public static final String LOCK = KeyedLock.register("channel-decision");

    public static final String RECEIVED = "RECEIVED";
    public static final String INFORMATION_REQUIRED = "INFORMATION_REQUIRED";
    public static final String IN_REVIEW = "IN_REVIEW";
    public static final String APPROVED = "APPROVED";
    public static final String DECLINED = "DECLINED";
    public static final String WITHDRAWN = "WITHDRAWN";

    public static final List<String> ITEMS = List.of("COUNTERPARTY_APPROVED", "RM_OF_RECORD", "DOCUMENTS_COMPLETE",
            "SPREAD_CONFIRMED", "RATING_PRESENT", "RATING_CONFIRMED", "PRICING_ACCEPTED", "NO_DECISION_OF_RECORD",
            "NOT_WITHDRAWN");

    /** Keys a steering body may never carry: this is a request for the automated lane, not a decision. */
    static final Set<String> STEERING = Set.of("outcome", "status", "decision");
    static final Set<String> BODY_KEYS = Set.of("requestRef");

    /** The internal outcome of a ready request that could not pass its application's gate within the budget. */
    static final String BUSY = "BUSY";
    static final String REPEAT_OF = "REPEAT_OF_REQUEST:";

    /** The same words for another channel's application, a non-intake one and an unknown reference. */
    static final String NOT_FOUND = "No application with that reference is held for this channel";
    static final String NEUTRAL_502 = "The decision could not be requested just now; nothing was decided — ask again later";

    private final DecisionService decisions;
    private final CreditDecisionRepository decisionRows;
    private final ChannelDecisionRepository rows;
    private final ObjectProvider<AutoDecisionService> autoDecision;
    private final AutomatedDeclineNoticeGate gate;
    private final LifecycleNotifier lifecycle;
    private final ObjectProvider<LifecycleNoticeService> notices;
    private final ObjectProvider<NoticeMasterReader> noticeMasters;
    private final UpstreamClient upstream;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;
    private final RestClient origination;
    private final boolean testBudgetOverride;
    private final long repeatWindowSeconds;
    private final long gateWaitMs;

    /** The longest a test-only hold may last (see {@link #request}). */
    static final long TEST_HOLD_CAP_MS = 15_000;

    /**
     * One gate per application reference, in this JVM, held only while a channel request is in the ready path. Not a
     * {@code ClusterLock}: on PostgreSQL every holder would keep a pooled connection while it waits for the route lock,
     * so a burst over many references could drain the pool the route itself needs. It sheds load only; one decision
     * per deal stays the route lock's and the re-reads' (cluster-wide). An entry lives while a request uses it.
     */
    private final Map<String, Gate> gates = new ConcurrentHashMap<>();

    private static final class Gate {
        final ReentrantLock lock = new ReentrantLock(true);
        int users;   // changed only inside ConcurrentHashMap.compute for this key
    }

    public ChannelDecisionService(DecisionService decisions, CreditDecisionRepository decisionRows,
                                  ChannelDecisionRepository rows, ObjectProvider<AutoDecisionService> autoDecision,
                                  AutomatedDeclineNoticeGate gate, LifecycleNotifier lifecycle,
                                  ObjectProvider<LifecycleNoticeService> notices,
                                  ObjectProvider<NoticeMasterReader> noticeMasters, UpstreamClient upstream,
                                  ActorDirectory roles, AuditService audit, KeyedLock keyedLock,
                                  PlatformTransactionManager txm,
                                  @Value("${helix.origination-service.base-url:http://localhost:8083}") String originationUrl,
                                  @Value("${helix.decision.channel.test-budget-override-enabled:false}")
                                  boolean testBudgetOverride,
                                  @Value("${helix.decision.channel.repeat-window-seconds:60}") long repeatWindowSeconds,
                                  @Value("${helix.decision.channel.gate-wait-ms:250}") long gateWaitMs) {
        this.decisions = decisions;
        this.decisionRows = decisionRows;
        this.rows = rows;
        this.autoDecision = autoDecision;
        this.gate = gate;
        this.lifecycle = lifecycle;
        this.notices = notices;
        this.noticeMasters = noticeMasters;
        this.upstream = upstream;
        this.roles = roles;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
        this.origination = HelixRestClients.build("decision.channel-decision-origination", originationUrl);
        this.testBudgetOverride = testBudgetOverride;
        this.repeatWindowSeconds = Math.max(0, repeatWindowSeconds);
        if (gateWaitMs < 0) log.warn("helix.decision.channel.gate-wait-ms {} is negative; 0 (no wait) is used", gateWaitMs);
        this.gateWaitMs = Math.max(0, gateWaitMs);
    }

    /** The answer: what the channel is shown, and the HTTP status. */
    public record Answer(int status, Map<String, Object> body) {
    }

    // ================================================================ the request

    /**
     * {@code testBudgetMs}, {@code testHoldMs} and {@code testGateHoldMs} are TEST-ONLY, honoured only with
     * {@code helix.decision.channel.test-budget-override-enabled} (off as shipped; run-all.sh only): a budget to measure
     * against; a hold (at most {@link #TEST_HOLD_CAP_MS}) right after the first decision-of-record read, before the
     * readiness is read, so a suite can put a request deterministically in the window review fix a-correctness-5 closes;
     * and a hold (same cap) right after the request GOT its application's gate, so a suite can keep the gate held while a
     * second request on the policy's budget arrives and is answered BUSY within it (review fix a-r3-3, proving a-r2-4).
     */
    public Answer request(String reference, JsonNode body, String actor, Long testBudgetMs, Long testHoldMs,
                          Long testGateHoldMs) {
        long t0 = System.nanoTime();
        Instant receivedAt = Instant.now();
        String principal = requireChannelCaller(actor);
        Subject s = subject(reference, principal);
        if (body != null && !body.isNull()) {
            if (!body.isObject()) throw ApiException.badRequest("the body, when sent, must be a JSON object");
            List<String> steering = new ArrayList<>();
            List<String> unknown = new ArrayList<>();
            body.fieldNames().forEachRemaining(f -> {
                if (STEERING.contains(f.toLowerCase(Locale.ROOT))) steering.add(f);
                else if (!BODY_KEYS.contains(f)) unknown.add(f);
            });
            if (!steering.isEmpty()) {
                throw ApiException.badRequest("this is a request for the bank's automated decision, which decides the"
                        + " outcome itself; the body may not name " + String.join(", ", steering));
            }
            if (!unknown.isEmpty()) {
                throw ApiException.badRequest("unknown field(s): " + String.join(", ", unknown) + " (allowed: requestRef)");
            }
        }
        long budget = s.policy().decisionLatencyBudgetMs();
        if (testBudgetOverride && testBudgetMs != null && testBudgetMs > 0) budget = testBudgetMs;
        String requestId = "CHD-" + UUID.randomUUID();

        if (!s.policy().instantDecision()) {
            record(s, requestId, principal, "OFF", false, null, null, List.of(), List.of(),
                    "CHANNEL_INSTANT_DECISION_OFF", IN_REVIEW, Map.of(), t0, budget, receivedAt, null);
            throw ApiException.conflict("CHANNEL_INSTANT_DECISION_OFF: instant decisions are not offered on this"
                    + " channel; nothing was decided");
        }

        // A decision of record is answered as it stands, never routed again.
        CreditDecision ofRecord = latestDecision(reference);
        if (ofRecord != null) {
            return answer(s, requestId, principal, "REPLAYED", true, ofRecord, null, List.of(), List.of(), null, t0,
                    budget, receivedAt, null);
        }
        if (testBudgetOverride && testHoldMs != null && testHoldMs > 0) {
            try {
                Thread.sleep(Math.min(testHoldMs, TEST_HOLD_CAP_MS));
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }

        Readiness ready = readiness(s);
        if (!ready.met()) {
            // A request on the same deal may have decided it while this one read readiness (NO_DECISION_OF_RECORD is
            // then NOT_MET): the decision of record is the answer, exactly as above.
            CreditDecision now = latestDecision(reference);
            if (now != null) {
                return answer(s, requestId, principal, "REPLAYED", true, now, null, List.of(), List.of(), null, t0,
                        budget, receivedAt, null);
            }
            List<String> missing = ready.missing();
            return answer(s, requestId, principal, "REFER", false, null, null, missing,
                    List.of("NOT_READY: " + String.join(", ", missing)), null, t0, budget, receivedAt, null);
        }

        // The facts are fixed first. What is already recorded answers without waiting for anything (review fix a-r2-4):
        // a decision of record, or a REFER on the same facts within the window. Only a request that would run the lane
        // tries this application's gate (see the class note), and only for a short, bounded wait.
        Map<String, Object> pack = inForcePack(ready.jurisdiction());
        String factsKey = factsKey(ready, pack);
        Answer recorded = fromRecord(s, requestId, principal, factsKey, t0, budget, receivedAt);
        if (recorded != null) return recorded;
        long wait = Math.min(budget, gateWaitMs);
        Gate gate = gates.compute(reference, (k, g) -> {
            Gate x = g == null ? new Gate() : g;
            x.users++;
            return x;
        });
        boolean held = false;
        try {
            try {
                held = gate.lock.tryLock(wait, TimeUnit.MILLISECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            if (!held) {
                // Review fix a-r2-3: the request holding the gate may have decided the deal (or evaluated these facts)
                // while this one waited — that is the answer, never BUSY beside a decision of record.
                Answer now = fromRecord(s, requestId, principal, factsKey, t0, budget, receivedAt);
                if (now != null) return now;
                return answer(s, requestId, principal, BUSY, false, null, null, List.of(),
                        List.of("CHANNEL_DECISION_BUSY: another instant-decision request on this application was still"
                                + " being answered after " + wait + " ms; this one routed nothing and did not wait"
                                + " for the credit-route lock"), null, t0, budget, receivedAt, null);
            }
            if (testBudgetOverride && testGateHoldMs != null && testGateHoldMs > 0) {
                try {
                    Thread.sleep(Math.min(testGateHoldMs, TEST_HOLD_CAP_MS));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
            // The request ahead of this one at the gate may have decided the deal or evaluated these facts.
            Answer ahead = fromRecord(s, requestId, principal, factsKey, t0, budget, receivedAt);
            if (ahead != null) return ahead;
            return runLane(s, requestId, principal, pack, factsKey, t0, budget, receivedAt);
        } finally {
            if (held) gate.lock.unlock();
            gates.compute(reference, (k, g) -> g == null || --g.users <= 0 ? null : g);
        }
    }

    /**
     * The answer already recorded for a ready request, or null: a decision of record (replayed), or a REFER on the same
     * facts as the last evaluated one within the window — its reasons are that evaluation's, and this row names it and
     * carries no facts key (so the window never extends). Read-only but for this request's own row; takes no gate.
     */
    private Answer fromRecord(Subject s, String requestId, String principal, String factsKey, long t0, long budget,
                              Instant receivedAt) {
        String reference = s.reference();
        CreditDecision ofRecord = latestDecision(reference);
        if (ofRecord != null) {
            return answer(s, requestId, principal, "REPLAYED", true, ofRecord, null, List.of(), List.of(), null, t0,
                    budget, receivedAt, null);
        }
        ChannelDecision evaluated = tx.execute(st ->
                rows.findFirstByApplicationReferenceAndFactsKeyIsNotNullOrderByIdDesc(reference).orElse(null));
        if (evaluated != null && factsKey.equals(evaluated.getFactsKey()) && evaluated.getAnsweredAt() != null
                && !evaluated.getAnsweredAt().isBefore(Instant.now().minusSeconds(repeatWindowSeconds))) {
            List<String> reasons = new ArrayList<>(evaluated.getReferReasons() == null ? List.of()
                    : evaluated.getReferReasons());
            reasons.add(REPEAT_OF + " " + evaluated.getRequestId() + " was answered on the same facts at "
                    + evaluated.getAnsweredAt() + " (window " + repeatWindowSeconds + " s): the automated lane was not"
                    + " run again and the credit-route lock was not taken");
            return answer(s, requestId, principal, "REFER", false, null, null, List.of(), reasons, null, t0, budget,
                    receivedAt, null);
        }
        return null;
    }

    /** A ready request through its application's gate, with nothing recorded to answer it: the automated lane. */
    private Answer runLane(Subject s, String requestId, String principal, Map<String, Object> pack,
                           String factsKey, long t0, long budget, Instant receivedAt) {
        String reference = s.reference();
        DecisionService.AutomatedOnly result;
        try {
            result = decisions.routeAutomatedOnly(reference, principal);
        } catch (ApiException e) {
            int st = e.getStatus().value();
            if (st >= 400 && st < 500) {
                CreditDecision now = latestDecision(reference);
                if (now != null) {
                    return answer(s, requestId, principal, "REPLAYED", true, now, null, List.of(), List.of(),
                            "ROUTE_REFUSED: " + e.getMessage(), t0, budget, receivedAt, null);
                }
                return answer(s, requestId, principal, "REFER", false, null, null, List.of(),
                        List.of("ROUTE_REFUSED"), "ROUTE_REFUSED (" + st + "): " + e.getMessage(), t0, budget,
                        receivedAt, factsKey);
            }
            record(s, requestId, principal, "ERROR", false, null, null, List.of(), List.of(),
                    "ROUTE_UNAVAILABLE (" + st + "): " + e.getMessage(), IN_REVIEW, Map.of(), t0, budget, receivedAt,
                    null);
            throw new ApiException(HttpStatus.BAD_GATEWAY, NEUTRAL_502);
        } catch (RuntimeException e) {
            record(s, requestId, principal, "ERROR", false, null, null, List.of(), List.of(),
                    "ROUTE_FAILED: " + UpstreamErrors.reason(e), IN_REVIEW, Map.of(), t0, budget, receivedAt, null);
            throw new ApiException(HttpStatus.BAD_GATEWAY, NEUTRAL_502);
        }
        CreditDecision routed = result.decision();
        if (routed != null && result.existing()) {
            // The lane handed back a decision that was already of record (the same facts under the same pack): a
            // replay, delivered and recorded when it was made — never a second automated outcome.
            return answer(s, requestId, principal, "REPLAYED", true, routed, null, List.of(), List.of(), null, t0,
                    budget, receivedAt, null);
        }
        if (routed != null && "DECIDED".equals(routed.getStatus())
                && AutoDecisionService.MODE_AUTOMATED.equals(routed.getDecisionMode())) {
            // The lane enqueued the decided lifecycle in its own transaction: deliver it now, as the route door does.
            try {
                lifecycle.onDecided(routed);
            } catch (RuntimeException e) {
                log.warn("channel decision {}: lifecycle delivery deferred to the outbox sweep ({})", reference,
                        e.getMessage());
            }
            String outcome = String.valueOf(routed.getOutcome()).toUpperCase(Locale.ROOT).contains("DECLINE")
                    ? "AUTO_DECLINE" : "AUTO_APPROVE";
            AutoDecision a = autoOf(reference, routed.getId());
            return answer(s, requestId, principal, outcome, false, routed, a == null ? null : a.getId(), List.of(),
                    List.of(), null, t0, budget, receivedAt, null);
        }
        if (routed != null) {
            // Not expected (the hook returns before anything is routed): answer whatever is of record now.
            return answer(s, requestId, principal, "REPLAYED", true, routed, null, List.of(), List.of(),
                    "UNEXPECTED_ROUTE_RESULT: " + routed.getStatus(), t0, budget, receivedAt, null);
        }
        // REFER (review fix a-r2-5). The evaluation cited is exactly the one the lane states it used: the row it wrote,
        // or the earlier row of the same evaluation its dedupe matched (SAME_EVALUATION_AS_RECORDED). A lane that
        // evaluated nothing says why, in terms of the pack and mode IT read — never this request's earlier read.
        AutoDecisionService.Evaluated ev = result.evaluated();
        AutoDecision a = ev == null || ev.autoDecisionId() == null ? null : autoById(reference, ev.autoDecisionId());
        List<String> reasons = new ArrayList<>();
        Long cited = null;
        if (a != null && "REFER".equals(a.getOutcome())) {
            if (a.getReferReasons() != null) reasons.addAll(a.getReferReasons());
            if (ev.recordedBefore()) reasons.add("SAME_EVALUATION_AS_RECORDED: automated evaluation #" + a.getId());
            cited = a.getId();
        } else {
            reasons.add("AUTOMATED_LANE_NOT_DECIDING: no automated evaluation was recorded for this request ("
                    + laneNotDeciding(ev) + ")");
        }
        // The facts key states the pack this request read before it waited; when the lane read another (switched
        // meanwhile), the row is not a repeat's source — the next request evaluates afresh.
        String key = packIdentity(pack).equals(packIdentity(ev)) ? factsKey : null;
        return answer(s, requestId, principal, "REFER", false, null, cited, List.of(), reasons, null, t0, budget,
                receivedAt, key);
    }

    private Answer answer(Subject s, String requestId, String principal, String outcome, boolean replayed,
                          CreditDecision d, Long autoId, List<String> missing, List<String> reasons, String refusal,
                          long t0, long budget, Instant receivedAt, String factsKey) {
        Map<String, Object> view = projection(s, d, true);
        view.put("requestId", requestId);
        view.put("replayed", replayed);
        ChannelDecision row = record(s, requestId, principal, outcome, replayed, d == null ? null : d.getId(), autoId,
                missing, reasons, refusal, String.valueOf(view.get("status")), view, t0, budget, receivedAt, factsKey);
        view.put("latencyMs", row.getLatencyMs());
        view.put("budgetMs", row.getBudgetMs());
        view.put("withinBudget", row.isWithinBudget());
        return new Answer(200, view);
    }

    private ChannelDecision record(Subject s, String requestId, String principal, String outcome, boolean replayed,
                                   Long decisionId, Long autoId, List<String> missing, List<String> reasons,
                                   String refusal, String channelStatus, Map<String, Object> view, long t0, long budget,
                                   Instant receivedAt, String factsKey) {
        long latency = Math.max(0, (System.nanoTime() - t0) / 1_000_000L);
        boolean within = latency <= budget;
        Map<String, Object> shown = new LinkedHashMap<>(view);
        shown.put("latencyMs", latency);
        shown.put("budgetMs", budget);
        shown.put("withinBudget", within);
        return tx.execute(st -> {
            keyedLock.lock(LOCK, s.reference());                    // first statement of the write
            ChannelDecision r = new ChannelDecision();
            r.setRequestId(requestId);
            r.setApplicationReference(s.reference());
            r.setChannel(s.channel());
            r.setExternalRef(s.externalRef());
            r.setPrincipal(principal);
            r.setInternalOutcome(outcome);
            r.setReplayed(replayed);
            r.setDecisionId(decisionId);
            r.setAutoDecisionId(autoId);
            r.setMissingItems(new ArrayList<>(missing));
            r.setReferReasons(new ArrayList<>(reasons));
            r.setRefusal(refusal == null ? null : refusal.length() > 1900 ? refusal.substring(0, 1900) : refusal);
            r.setChannelStatus(channelStatus);
            r.setChannelView(shown);
            r.setLatencyMs(latency);
            r.setBudgetMs(budget);
            r.setWithinBudget(within);
            r.setReceivedAt(receivedAt);
            r.setAnsweredAt(Instant.now());
            r.setFactsKey(factsKey);
            ChannelDecision saved = rows.save(r);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("channelDecisionId", saved.getId());
            d.put("requestId", requestId);
            d.put("channel", s.channel());
            d.put("internalOutcome", outcome);
            d.put("replayed", replayed);
            d.put("decisionId", decisionId);
            d.put("channelStatus", channelStatus);
            d.put("latencyMs", latency);
            d.put("budgetMs", budget);
            d.put("withinBudget", within);
            audit.system(principal, "CHANNEL_DECISION_ANSWERED", "Application", s.reference(),
                    "Channel %s instant-decision request %s answered %s (%s, %d ms of %d)".formatted(s.channel(),
                            requestId, channelStatus, outcome, latency, budget), d);
            if (!within) {
                audit.system(principal, "CHANNEL_DECISION_OVER_BUDGET", "Application", s.reference(),
                        "Channel %s instant-decision request %s took %d ms, over the %d ms budget (answer unchanged)"
                                .formatted(s.channel(), requestId, latency, budget), d);
            }
            return saved;
        });
    }

    // ================================================================ the channel's read

    /** The channel's status read: the same projection, for that channel's principals only (anyone else 404). */
    public Map<String, Object> status(String reference, String actor) {
        String principal = requireChannelCaller(actor);
        Subject s = subject(reference, principal);
        CreditDecision d = latestDecision(reference);
        Map<String, Object> view = projection(s, d, false);
        List<ChannelDecision> asked = tx.execute(st -> rows.findByApplicationReferenceOrderByIdAsc(reference));
        if (asked != null && !asked.isEmpty()) view.put("requestId", asked.get(asked.size() - 1).getRequestId());
        return view;
    }

    /**
     * Owner decision 2026-12-22 (item 16): an AUTOMATED approval is held from the channel exactly as a decline is —
     * IN_REVIEW while the decision is superseded or under review, and until a named person has released the applicant's
     * notice of it. On this branch lane b's {@link AutomatedDeclineNoticeGate} holds an automated approval's applicant
     * leg too, and its release path ({@code …/auto/release-notice}) accepts an approval, so this projection DEFERS to
     * that gate rather than keeping a rule of its own: the approval is held exactly while the gate holds the applicant
     * notice, so the channel reads APPROVED exactly when that notice would be (or was) sent — except that a decided
     * notice row that does not state the automated decision is held on the channel's side until a person's release,
     * although the gate would send it (fail closed, review fix a-r4-2; the shipped notice writer always states it).
     * <ul>
     *   <li>Under review (superseded, or an override / appeal OPEN or ROUTED): held, whatever else is recorded.</li>
     *   <li>The decided notice states this automated decision (its event is one the gate holds, its variables say
     *       AUTOMATED and its dedupe key names this decision): the gate's verdict of THAT notice is the answer. It
     *       holds until a release row exists while the route flag {@code holdApplicantWhenAutomated} (for the notice's
     *       own jurisdiction) is absent or true; where the route says false the gate does not hold, the notice goes to
     *       the applicant on delivery, and the channel is not kept IN_REVIEW waiting for a release nothing requires.</li>
     *   <li>Otherwise — NO decided-notice row is recorded for the decision (the notice could not be built,
     *       LIFECYCLE_NOTICE_NOT_BUILT, or lifecycle notices are off), or a notice that does not state the decision: the
     *       gate's verdict read from the decision row itself ({@link AutomatedDeclineNoticeGate#applicantHoldReason}),
     *       which holds until a release unless the route says false. A person can release with no notice row (lane b's
     *       release records the release and answers NO_NOTICE), so a held case is never stuck; with the flag false
     *       nothing waits for a release. This applies to an automated DECLINE with no notice row, or with a row that
     *       does not state it, too (review fixes a-r3-1, a-r4-2: the projection calls here for either).</li>
     * </ul>
     * Read-only; it moves no decision. An unreadable route throws (fail closed: the caller reads IN_REVIEW). Null = not
     * held. When a notice row exists the caller has already read its own verdict and found it not held. A notice STORE
     * that cannot be read never reaches here: the caller holds (IN_REVIEW), the reason on the bank's log only.
     */
    String automatedApprovalHold(String reference, CreditDecision d, LifecycleNotice n) {
        String review = gate.underReview(reference, d.getId(), d.getOutcome());
        if (review != null) return review;
        if (statesDecision(n, d)) return gate.holdReason(n, n.getVars());
        return gate.applicantHoldReason(d);
    }

    /**
     * Whether {@code n} states THIS automated decision: its event is one the gate holds, its variables say
     * {@code decisionMode} AUTOMATED and its dedupe key names {@code d}'s id. Only such a notice's own gate verdict
     * answers for the decision; any other (or none) defers to the gate's decision-row verdict (review fix a-r4-2).
     */
    static boolean statesDecision(LifecycleNotice n, CreditDecision d) {
        return n != null && AutomatedDeclineNoticeGate.HELD_EVENTS.contains(n.getEventType())
                && n.getVars() != null
                && AutoDecisionService.MODE_AUTOMATED.equals(String.valueOf(n.getVars().get("decisionMode")))
                && d.getId().equals(AutomatedDeclineNoticeGate.decisionId(n.getDedupeKey()));
    }

    /**
     * The projection: a status, the application's refs, and facts from APPLICANT_VARS only. An AUTOMATED outcome is
     * shown only when lane b's applicant-notice gate would not hold it: the gate's verdict on the decision's own decided
     * notice when that row states the decision ({@link #statesDecision}); the gate's decision-row verdict
     * ({@link AutomatedDeclineNoticeGate#applicantHoldReason}) when there is no such row or the row does not state it;
     * for an approval {@link #automatedApprovalHold} re-checks it (under review first, then the stating notice's verdict
     * or the decision-row verdict); IN_REVIEW while the decision is under review, or when
     * the notice store or the gate cannot be read. A shown decline also needs its DECLINE_REASON customer text.
     */
    Map<String, Object> projection(Subject s, CreditDecision d, boolean askingNow) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("applicationRef", s.reference());
        v.put("externalRef", s.externalRef());
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("reference", s.reference());
        String status;
        List<String> documentsRequired = List.of();
        if (WITHDRAWN.equals(s.applicationStatus())) {
            status = WITHDRAWN;
        } else if (d == null) {
            Map<String, Object> verdict = verdictOrNull(s.reference());
            List<String> missing = verdict == null ? List.of() : strings(verdict.get("missing"));
            boolean asked = askingNow || Boolean.TRUE.equals(tx.execute(st -> rows.existsByApplicationReference(s.reference())));
            if (!missing.isEmpty()) {
                status = INFORMATION_REQUIRED;
                documentsRequired = missing;
            } else {
                status = asked || verdict == null ? IN_REVIEW : RECEIVED;
            }
        } else if (!"DECIDED".equals(d.getStatus())) {
            status = IN_REVIEW;
        } else {
            String o = String.valueOf(d.getOutcome()).toUpperCase(Locale.ROOT);
            boolean approve = o.contains("APPROVE");
            boolean decline = o.contains("DECLINE");
            if (!approve && !decline) {
                status = IN_REVIEW;
            } else if (AutoDecisionService.MODE_AUTOMATED.equals(d.getDecisionMode())) {
                NoticeRead nr = decidedNotice(s.reference(), d);
                LifecycleNotice n = nr.notice();
                String held;
                if (nr.unreadable() != null) {
                    // Review fix a-r3-1: an UNREADABLE notice store is not an absent row — fail closed (IN_REVIEW); the
                    // reason stays on the bank's side (decidedNotice logged it), the channel is told nothing new.
                    held = nr.unreadable();
                } else {
                    try {
                        held = n == null ? null : gate.holdReason(n, n.getVars());
                        // An approval, no notice row (absent, not unreadable), or a row that does not state THIS
                        // automated decision: the gate's decision-row verdict decides, approve or decline alike (fail
                        // closed; Javadoc of automatedApprovalHold; handoff §6 item 16; review fixes a-r3-1, a-r4-2).
                        if (held == null && (approve || !statesDecision(n, d))) {
                            held = automatedApprovalHold(s.reference(), d, n);
                        }
                    } catch (RuntimeException e) {
                        held = "the applicant-notice gate could not be read: " + e.getMessage();
                    }
                }
                if (held != null) {
                    status = IN_REVIEW;
                } else if (approve) {
                    status = APPROVED;
                    approvedFacts(facts, d);
                } else {
                    String text = customerReasonText(n, d);
                    if (text == null) {
                        status = IN_REVIEW;
                    } else {
                        status = DECLINED;
                        facts.put("customerReasonText", text);
                    }
                }
            } else if (approve) {
                status = APPROVED;
                approvedFacts(facts, d);
            } else {
                status = DECLINED;
                String text = customerReasonText(decidedNotice(s.reference(), d).notice(), d);
                if (text != null) facts.put("customerReasonText", text);
            }
        }
        v.put("status", status);
        v.put("documentsRequired", documentsRequired);
        facts.keySet().retainAll(LifecycleNoticeService.APPLICANT_VARS);
        v.put("facts", facts);
        return v;
    }

    private static void approvedFacts(Map<String, Object> facts, CreditDecision d) {
        facts.put("amount", d.getAmount());
        if (d.getCurrency() != null) facts.put("currency", d.getCurrency());
    }

    /** The DECLINE_REASON customer text of the decision's reason codes; null when none can be stated. */
    private String customerReasonText(LifecycleNotice n, CreditDecision d) {
        List<String> codes = new ArrayList<>();
        if (n != null && n.getVars() != null) codes.addAll(strings(n.getVars().get("reasonCodes")));
        if (codes.isEmpty()) codes.addAll(LifecycleNotices.reasonCodes(d));
        if (codes.isEmpty()) return null;
        NoticeMasterReader m = noticeMasters.getIfAvailable();
        if (m == null) return null;
        List<String> texts = new ArrayList<>();
        try {
            for (String c : codes) {
                String t = m.customerReasonText(c).orElse(null);
                if (t == null || t.isBlank()) return null;
                texts.add(t.strip());
            }
        } catch (RuntimeException e) {
            return null;
        }
        return String.join("; ", texts);
    }

    /**
     * The decided notice of a decision: {@code notice} null with {@code unreadable} null is an ABSENT row (none was
     * recorded, or lifecycle notices are not configured); {@code unreadable} non-null means the notice store could not
     * be read, which a caller must never read as absent (review fix a-r3-1).
     */
    record NoticeRead(LifecycleNotice notice, String unreadable) {
    }

    private NoticeRead decidedNotice(String reference, CreditDecision d) {
        LifecycleNoticeService ns = notices.getIfAvailable();
        if (ns == null || d == null || d.getId() == null) return new NoticeRead(null, null);
        String event = LifecycleNotices.decidedEvent(d.getOutcome());
        try {
            for (LifecycleNotice n : ns.forSubject(reference)) {
                if (event.equals(n.getEventType()) && ("decision:" + d.getId()).equals(n.getDedupeKey())) {
                    return new NoticeRead(n, null);
                }
            }
        } catch (RuntimeException e) {
            log.warn("channel decision {}: lifecycle notices unreadable ({})", reference, e.getMessage());
            return new NoticeRead(null, "the lifecycle notice store could not be read: " + e.getMessage());
        }
        return new NoticeRead(null, null);
    }

    // ================================================================ bank reads

    /** The internal readiness: each item quotes its owner's read; an unreadable item is NOT_STATED (and not met). */
    public Map<String, Object> readinessView(String reference, String actor) {
        requireBankPerson(actor);
        Subject s = subjectForBank(reference);
        Readiness r = readiness(s);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationRef", reference);
        out.put("channel", s.channel());
        out.put("externalRef", s.externalRef());
        out.put("instantDecision", s.policy().instantDecision());
        out.put("decisionLatencyBudgetMs", s.policy().decisionLatencyBudgetMs());
        out.put("met", r.met());
        out.put("missing", r.missing());
        out.put("items", r.items());
        out.put("basis", "Every item must be MET; an item that cannot be read is NOT_STATED and readiness is then not met."
                + " PRICING_ACCEPTED and RM_OF_RECORD are this lane's own preconditions (the person's route is not"
                + " gated on them).");
        return out;
    }

    /** The bank's record: every request with its internal outcome and exactly what the channel was shown. */
    public Map<String, Object> recordView(String reference, String actor) {
        requireBankPerson(actor);
        Subject s = subjectForBank(reference);
        List<ChannelDecision> list = tx.execute(st -> rows.findByApplicationReferenceOrderByIdAsc(reference));
        List<Map<String, Object>> out = new ArrayList<>();
        for (ChannelDecision r : list == null ? List.<ChannelDecision>of() : list) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", r.getId());
            m.put("requestId", r.getRequestId());
            m.put("principal", r.getPrincipal());
            m.put("internalOutcome", r.getInternalOutcome());
            m.put("replayed", r.isReplayed());
            m.put("decisionId", r.getDecisionId());
            m.put("autoDecisionId", r.getAutoDecisionId());
            m.put("missingItems", r.getMissingItems());
            m.put("referReasons", r.getReferReasons());
            m.put("refusal", r.getRefusal());
            m.put("channelStatus", r.getChannelStatus());
            m.put("channelView", r.getChannelView());
            m.put("latencyMs", r.getLatencyMs());
            m.put("budgetMs", r.getBudgetMs());
            m.put("withinBudget", r.isWithinBudget());
            m.put("receivedAt", r.getReceivedAt() == null ? null : r.getReceivedAt().toString());
            m.put("answeredAt", r.getAnsweredAt() == null ? null : r.getAnsweredAt().toString());
            m.put("factsKey", r.getFactsKey());
            out.add(m);
        }
        Map<String, Object> res = new LinkedHashMap<>();
        res.put("applicationRef", reference);
        res.put("channel", s.channel());
        res.put("externalRef", s.externalRef());
        res.put("instantDecision", s.policy().instantDecision());
        res.put("decisionLatencyBudgetMs", s.policy().decisionLatencyBudgetMs());
        res.put("requests", out);
        return res;
    }

    // ================================================================ readiness

    /**
     * {@code jurisdiction} is the credit inputs' (the lane's own read); {@code facts} the credit inputs and risk's
     * summary as read, which with the items make a ready request's facts key.
     */
    record Readiness(boolean met, List<String> missing, List<Map<String, Object>> items, String jurisdiction,
                     List<String> facts) {
    }

    Readiness readiness(Subject s) {
        String ref = s.reference();
        List<Map<String, Object>> items = new ArrayList<>();
        // Counterparty: approved obligor, and an RM of record.
        CounterpartyDto cp = null;
        String cpFailure = null;
        try {
            cp = s.counterpartyRef() == null ? null : upstream.counterpartyByReference(s.counterpartyRef());
            if (cp == null) cpFailure = "the application names no counterparty";
        } catch (RuntimeException e) {
            cpFailure = e.getMessage();
        }
        String cpPath = "counterparty GET /api/counterparties/by-reference/" + s.counterpartyRef();
        if (cp == null) {
            items.add(notStated("COUNTERPARTY_APPROVED", cpPath, cpFailure));
            items.add(notStated("RM_OF_RECORD", cpPath, cpFailure));
        } else {
            boolean approved = "OBLIGOR".equals(cp.recordType()) && "ACTIVE".equals(cp.lifecycleStatus());
            items.add(item("COUNTERPARTY_APPROVED", approved, cpPath, "recordType " + cp.recordType()
                    + ", lifecycleStatus " + cp.lifecycleStatus()));
            boolean rm = cp.rmId() != null && !cp.rmId().isBlank();
            items.add(item("RM_OF_RECORD", rm, cpPath, rm ? "RM of record " + cp.rmId()
                    : "no RM of record (a CLAIM or REASSIGN must be accepted first)"));
        }
        // Documents: origination's own verdict.
        String vPath = "origination GET /api/applications/" + ref + "/intake";
        try {
            Map<String, Object> v = verdict(ref);
            boolean complete = Boolean.TRUE.equals(v.get("complete"));
            items.add(item("DOCUMENTS_COMPLETE", complete, vPath, complete ? "every required document is held"
                    : "still required: " + String.join(", ", strings(v.get("missing")))));
        } catch (RuntimeException e) {
            items.add(notStated("DOCUMENTS_COMPLETE", vPath, e.getMessage()));
        }
        // Spread.
        String ciPath = "origination GET /api/applications/" + ref + "/credit-inputs";
        List<String> facts = new ArrayList<>();
        String jurisdiction = null;
        try {
            CreditInputsDto ci = upstream.creditInputs(ref);
            // The counterparty's name is left out: it does not drive the lane, and the key stays free of personal data.
            facts.add(ci == null ? "null" : String.valueOf(new CreditInputsDto(ci.applicationReference(), null,
                    ci.jurisdiction(), ci.segment(), ci.facilityType(), ci.requestedAmount(), ci.currency(),
                    ci.tenorMonths(), ci.ratios(), ci.spreadConfirmed(), ci.counterpartyRef(), ci.sector(),
                    ci.scheme())));
            jurisdiction = ci == null ? null : ci.jurisdiction();
            boolean conf = ci != null && Boolean.TRUE.equals(ci.spreadConfirmed());
            items.add(item("SPREAD_CONFIRMED", conf, ciPath, conf ? "the spread is confirmed"
                    : "the spread is not confirmed"));
        } catch (RuntimeException e) {
            items.add(notStated("SPREAD_CONFIRMED", ciPath, e.getMessage()));
        }
        // Rating and pricing: risk's summary.
        String rPath = "risk GET /api/risk/" + ref;
        RiskSummaryDto risk = null;
        String riskFailure = null;
        boolean noRating = false;
        try {
            risk = upstream.riskSummary(ref);
            facts.add(String.valueOf(risk));
        } catch (ApiException e) {
            if (e.getStatus().value() == 404) noRating = true;
            else riskFailure = e.getMessage();
        } catch (RuntimeException e) {
            riskFailure = e.getMessage();
        }
        if (riskFailure != null) {
            items.add(notStated("RATING_PRESENT", rPath, riskFailure));
            items.add(notStated("RATING_CONFIRMED", rPath, riskFailure));
            items.add(notStated("PRICING_ACCEPTED", rPath, riskFailure));
        } else {
            boolean present = !noRating && risk != null && risk.rating() != null;
            items.add(item("RATING_PRESENT", present, rPath, present ? "grade " + risk.rating().finalGrade()
                    : "no rating"));
            boolean confirmed = present && risk.rating().confirmed();
            items.add(item("RATING_CONFIRMED", confirmed, rPath, confirmed ? "the rating is confirmed"
                    : "the rating is not confirmed"));
            boolean accepted = risk != null && risk.pricing() != null && risk.pricing().acceptedBy() != null
                    && !risk.pricing().acceptedBy().isBlank();
            items.add(item("PRICING_ACCEPTED", accepted, rPath, accepted ? "price of record accepted by "
                    + risk.pricing().acceptedBy() : "no accepted price of record"));
        }
        // Decision of record (local) and withdrawal (origination's status of record, read with the subject).
        CreditDecision d = latestDecision(ref);
        items.add(item("NO_DECISION_OF_RECORD", d == null, "decision credit_decisions",
                d == null ? "no credit decision is recorded" : "decision #" + d.getId() + " is " + d.getStatus()));
        items.add(item("NOT_WITHDRAWN", !WITHDRAWN.equals(s.applicationStatus()),
                "origination GET /api/applications/" + ref, "application status " + s.applicationStatus()));
        List<String> missing = new ArrayList<>();
        for (Map<String, Object> i : items) if (!"MET".equals(i.get("state"))) missing.add(String.valueOf(i.get("item")));
        return new Readiness(missing.isEmpty(), missing, items, jurisdiction, facts);
    }

    private static Map<String, Object> item(String code, boolean met, String path, String detail) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("item", code);
        m.put("state", met ? "MET" : "NOT_MET");
        m.put("detail", detail);
        m.put("source", path);
        return m;
    }

    private static Map<String, Object> notStated(String code, String path, String why) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("item", code);
        m.put("state", "NOT_STATED");
        m.put("detail", why == null ? "could not be read" : why);
        m.put("source", path);
        return m;
    }

    // ================================================================ the facts key and the in-force pack

    /**
     * SHA-256 (hex) over what a ready request was formed on: every readiness item with its state and detail, the credit
     * inputs and risk's summary as read, and the in-force automated policy (code, version, mode). A fact it does not
     * cover can move only within the repeat window, and a repeat is only ever a REFER (nothing decided).
     */
    static String factsKey(Readiness r, Map<String, Object> pack) {
        StringBuilder b = new StringBuilder();
        for (Map<String, Object> i : r.items()) {
            b.append(i.get("item")).append('=').append(i.get("state")).append(':').append(i.get("detail")).append('\n');
        }
        for (String f : r.facts()) b.append(f).append('\n');
        b.append("pack=").append(pack == null ? "none" : pack.get("code") + "@" + pack.get("version") + "/" + modeOf(pack));
        try {
            byte[] h = java.security.MessageDigest.getInstance("SHA-256")
                    .digest(b.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
            return java.util.HexFormat.of().formatHex(h);
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    /** The jurisdiction's in-force AUTO_DECISION_POLICY as the lane reads it (signed, readable), else null. */
    private Map<String, Object> inForcePack(String jurisdiction) {
        AutoDecisionService a = autoDecision.getIfAvailable();
        return a == null || jurisdiction == null ? null : a.activePack(jurisdiction);
    }

    static String modeOf(Map<String, Object> pack) {
        Object mode = pack != null && pack.get("payload") instanceof Map<?, ?> p ? p.get("mode") : null;
        return mode == null ? "OFF" : String.valueOf(mode).trim().toUpperCase(Locale.ROOT);
    }

    /** Why the lane recorded no evaluation, in terms of the pack and mode the lane itself read (review fix a-r2-5). */
    static String laneNotDeciding(AutoDecisionService.Evaluated ev) {
        if (ev == null) return "no signed AUTO_DECISION_POLICY is in force for the jurisdiction, or it could not be read";
        String id = "the in-force AUTO_DECISION_POLICY " + ev.packCode() + " v" + ev.packVersion();
        String note = ev.note();
        if ("OFF".equals(note)) return id + " is OFF";
        if ("SHADOW".equals(note)) return id + " is SHADOW: it decides nothing here and is recorded against the person's route";
        if (note != null) return id + " (" + ev.mode() + "): " + note;
        return id + " (" + ev.mode() + ") stated evaluation #" + ev.autoDecisionId() + ", which is not a REFER that can be read";
    }

    /** The pack identity a facts key is formed on: code, version and mode ("none" when no pack was read). */
    static String packIdentity(Map<String, Object> pack) {
        return pack == null ? "none" : pack.get("code") + "@" + (pack.get("version") instanceof Number v ? v.intValue()
                : pack.get("version")) + "/" + modeOf(pack);
    }

    static String packIdentity(AutoDecisionService.Evaluated ev) {
        return ev == null ? "none" : ev.packCode() + "@" + ev.packVersion() + "/"
                + (ev.mode() == null ? "OFF" : ev.mode().trim().toUpperCase(Locale.ROOT));
    }

    // ================================================================ subject + callers

    /** The application as the channel's decision sees it. */
    record Subject(String reference, String channel, String externalRef, String counterpartyRef,
                   String applicationStatus, ChannelIntakePolicy policy) {
    }

    /** For a channel caller: anything but its own channel's intake application is the SAME 404. */
    private Subject subject(String reference, String principal) {
        Map<String, Object> app = applicationOrNull(reference);
        if (app == null) throw ApiException.notFound(NOT_FOUND);
        String channel = text(app.get("sourceChannel"));
        String ext = text(app.get("sourceExternalRef"));
        if (channel == null || ext == null) throw ApiException.notFound(NOT_FOUND);
        ChannelIntakePolicy policy = policyOrNull(channel, true);
        if (policy == null || !policy.admits(principal)) throw ApiException.notFound(NOT_FOUND);
        return new Subject(reference, channel, ext, text(app.get("counterpartyRef")), text(app.get("status")), policy);
    }

    /** For a bank person: 404 naming why when the application did not come through a channel's intake. */
    private Subject subjectForBank(String reference) {
        Map<String, Object> app = applicationOrNull(reference);
        if (app == null) throw ApiException.notFound("No application: " + reference);
        String channel = text(app.get("sourceChannel"));
        String ext = text(app.get("sourceExternalRef"));
        if (channel == null || ext == null) {
            throw ApiException.notFound("Application " + reference + " did not come through a channel's intake");
        }
        ChannelIntakePolicy policy = policyOrNull(channel, false);
        if (policy == null) {
            throw ApiException.conflict("CHANNEL_INTAKE_NOT_CONFIGURED: no channel intake policy is held for channel '"
                    + channel + "'");
        }
        return new Subject(reference, channel, ext, text(app.get("counterpartyRef")), text(app.get("status")), policy);
    }

    /** The policy, read strictly (502) and validated again; null when absent. A channel caller gets neutral text. */
    private ChannelIntakePolicy policyOrNull(String channel, boolean forChannel) {
        List<MasterRecordDto> recs;
        try {
            recs = upstream.mastersStrict(ChannelIntakePolicy.TYPE);
        } catch (ApiException e) {
            if (forChannel) throw new ApiException(HttpStatus.BAD_GATEWAY, NEUTRAL_502);
            throw e;
        }
        for (MasterRecordDto r : recs) {
            if (r.recordKey() == null || !r.recordKey().equals(channel)) continue;
            if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) continue;
            List<String> problems = ChannelIntakePolicy.problems(r.recordKey(), r.payload());
            if (!problems.isEmpty()) {
                if (forChannel) throw new ApiException(HttpStatus.BAD_GATEWAY, NEUTRAL_502);
                throw ApiException.conflict("CHANNEL_INTAKE_POLICY_INVALID: the " + channel + " channel's policy does"
                        + " not pass its schema (" + String.join("; ", problems) + ")");
            }
            return ChannelIntakePolicy.of(r.recordKey(), r.payload());
        }
        return null;
    }

    /** A channel acts only as a SERVICE principal: a person or an AI agent is 403. */
    private String requireChannelCaller(String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required");
        String principal = actor.strip();
        PrincipalKind kind = roles.principalKind(principal);
        if (kind != PrincipalKind.SERVICE) {
            throw ApiException.forbiddenAutonomy("'" + principal + "' is " + (kind == null
                    ? "a principal whose kind cannot be read" : "a " + kind + " principal")
                    + ": an instant decision is requested only by a channel's API client; a person routes the deal");
        }
        return principal;
    }

    /** A bank person holding channel-intake-review (a SERVICE or AI principal is 403 before the gate). */
    private void requireBankPerson(String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required");
        String a = actor.strip();
        PrincipalKind kind = roles.principalKind(a);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("'" + a + "' is " + (kind == null ? "a principal whose kind cannot be"
                    + " read" : "a " + kind + " principal") + ": a channel decision's internal reads are a bank person's");
        }
        roles.requireRecognised(a, ProtectedAction.CHANNEL_INTAKE_REVIEW);
    }

    // ================================================================ reads

    private CreditDecision latestDecision(String reference) {
        return tx.execute(st -> decisionRows.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference).orElse(null));
    }

    /** The application's automated evaluation row with this id, or null. */
    private AutoDecision autoById(String reference, Long id) {
        AutoDecisionService a = autoDecision.getIfAvailable();
        if (a == null || id == null) return null;
        List<AutoDecision> h = a.history(reference);
        return h == null ? null : h.stream().filter(x -> id.equals(x.getId())).findFirst().orElse(null);
    }

    /** The automated evaluation row that made this credit decision, or null. */
    private AutoDecision autoOf(String reference, Long decisionId) {
        AutoDecisionService a = autoDecision.getIfAvailable();
        if (a == null || decisionId == null) return null;
        List<AutoDecision> h = a.history(reference);
        return h == null ? null : h.stream().filter(x -> decisionId.equals(x.getDecisionId())).findFirst().orElse(null);
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> applicationOrNull(String reference) {
        try {
            return origination.get().uri("/api/applications/{r}", reference)
                    .header("X-Actor", "system.decision-service").retrieve().body(Map.class);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) return null;
            throw new ApiException(HttpStatus.BAD_GATEWAY, NEUTRAL_502);
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, NEUTRAL_502);
        }
    }

    /** origination's documents verdict; throws (with the upstream's reason) when it cannot be read. */
    @SuppressWarnings("unchecked")
    private Map<String, Object> verdict(String reference) {
        try {
            Map<String, Object> v = origination.get().uri("/api/applications/{r}/intake", reference)
                    .header("X-Actor", "system.decision-service").retrieve().body(Map.class);
            if (v == null) throw new IllegalStateException("origination-service answered no documents verdict");
            return v;
        } catch (RestClientResponseException e) {
            throw new IllegalStateException(UpstreamErrors.reason("origination-service", e));
        } catch (IllegalStateException e) {
            throw e;
        } catch (RuntimeException e) {
            throw new IllegalStateException(UpstreamErrors.reason("origination-service", e));
        }
    }

    private Map<String, Object> verdictOrNull(String reference) {
        try {
            return verdict(reference);
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static List<String> strings(Object o) {
        List<String> out = new ArrayList<>();
        if (o instanceof List<?> l) for (Object x : l) if (x != null) out.add(String.valueOf(x));
        return out;
    }

    private static String text(Object o) {
        return o == null || String.valueOf(o).isBlank() ? null : String.valueOf(o).strip();
    }
}
