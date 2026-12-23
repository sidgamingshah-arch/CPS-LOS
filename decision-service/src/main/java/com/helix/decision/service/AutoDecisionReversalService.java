package com.helix.decision.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.ClusterLock;
import com.helix.common.autodecision.AutoDecisionPolicyValidator;
import com.helix.common.http.HelixRestClients;
import com.helix.common.model.Enums.DecisionOutcome;
import com.helix.common.notify.LifecycleNotice;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.dto.Dtos.ConditionSpec;
import com.helix.decision.dto.Dtos.DecisionRequest;
import com.helix.decision.entity.ApplicantNoticeRelease;
import com.helix.decision.entity.AutoDecisionReversal;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.ApplicantNoticeReleaseRepository;
import com.helix.decision.repo.AutoDecisionReversalRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import org.springframework.beans.factory.ObjectProvider;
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
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * BDB H.4 — a person reverses an AUTOMATED decline. Three human gates, each refused before anything is written:
 *
 * <ul>
 *   <li><b>Override</b> ({@code POST /api/decisions/{ref}/auto/override}): a PERSON whose authority is at least the tier
 *       the case routes to NOW (the DoA evaluated at override time, recorded), within the pinned policy's
 *       {@code overrideWindowDays}, never the RM of record and never a signer of the pinned pack or of the pack in force.
 *       The case is routed to people through the ordinary route (a NEW credit-decision row that names the automated one
 *       in {@code supersedesDecisionId}; the automated row is never edited) and, on a single-signatory tier, decided by
 *       the overrider through the ordinary decide and its gates. A committee tier is convened and decides as a
 *       committee (the overrider routed it, so the engine excludes them from voting).</li>
 *   <li><b>Appeal</b> ({@code …/auto/appeal}): the RM of record, within {@code appealWindowDays}; the case is routed to
 *       people per DoA, {@code REFERRED_ON_APPEAL} on the trail. One appeal per automated decision.</li>
 *   <li><b>Release of the applicant's notice</b> ({@code …/auto/release-notice}): the applicant leg of an automated
 *       decline's notice is HELD (NOTIFICATION_ROUTE {@code holdApplicantWhenAutomated}, absent = true) until a person
 *       who is not a signer of the pack releases it; the text is the DECLINE_REASON {@code customerText}.</li>
 * </ul>
 *
 * <p>The lifecycle moves only through the existing outbox: the reversal writes {@code AUTO_DECISION_REVERSED} workflow
 * evidence (the engine reopens the lifecycle the decline ended), then the human route and decide write their own
 * ROUTED / DECIDED rows. Nothing here writes a figure of record; the override's decision is a person's.</p>
 */
@Service
public class AutoDecisionReversalService {

    public static final String OVERRIDE = "OVERRIDE";
    public static final String APPEAL = "APPEAL";
    static final Set<String> OVERRIDE_OUTCOMES = Set.of(DecisionOutcome.APPROVE.name(),
            DecisionOutcome.CONDITIONAL_APPROVE.name(), DecisionOutcome.DECLINE.name());
    /** BDB week 3: an automated APPROVAL is overridden to DECLINE or CONDITIONAL_APPROVE only (APPROVE is 400). */
    static final Set<String> APPROVAL_OVERRIDE_OUTCOMES = Set.of(DecisionOutcome.CONDITIONAL_APPROVE.name(),
            DecisionOutcome.DECLINE.name());
    static final int MIN_REASON = 10;
    /**
     * Review a-backend #6: an OPEN reversal older than this, seen under the credit-route lock with no credit decision
     * naming it ({@code autoReversalId}), is one whose act ended without finishing — the instance died between recording
     * the request and writing its route, or the route's own ROUTE_FAILED write failed. Every override / appeal holds the
     * route lock from before it records the reversal until after its last write, so under that lock no live act owns an
     * OPEN row; the age is belt and braces for a lock lost mid-act (a dropped PostgreSQL session). 15 minutes is well
     * above the longest an act keeps a row OPEN — the route lock's {@value DecisionService#ROUTE_LOCK_WAIT_SECONDS} s
     * wait plus the reversal evidence's 20 s bound, with the route's own reads (each bounded) on top — so a live act is
     * never mistaken for a dead one, and a wedged case is freed by the next request, not by database surgery.
     */
    static final Duration ABANDONED_AFTER = Duration.ofMinutes(15);

    private final DecisionService decisions;
    private final CreditDecisionRepository creditDecisions;
    private final AutoDecisionReversalRepository reversals;
    private final ApplicantNoticeReleaseRepository releases;
    private final AuditService audit;
    private final LifecycleOutbox outbox;
    private final LifecycleNotifier notifier;
    private final DecisionQueueMirror queue;
    private final ActorDirectory directory;
    private final com.helix.decision.client.UpstreamClient upstream;
    private final ObjectProvider<LifecycleNoticeService> notices;
    private final AutomatedDeclineNoticeGate noticeGate;
    private final TransactionTemplate tx;
    private final RestClient config;
    private final RestClient counterparty;

    /**
     * TEST-ONLY (review b-correctness-2): references whose NEXT override / appeal route is refused after the workflow
     * reopen and before anything is written — the only deterministic way for a suite to reach the ROUTE_FAILED-after-
     * reopen path (in production a DoA that moved between the dry run and the route, or a refused convene). Armed only
     * through {@link AutoDecisionControlTestController}, which exists only under
     * {@code helix.auto-decision.control.test-fault-enabled}; consumed once; never consulted otherwise.
     */
    private final Set<String> testRouteFaults = java.util.concurrent.ConcurrentHashMap.newKeySet();

    @Value("${helix.auto-decision.control.test-fault-enabled:false}")
    private boolean testFaultEnabled;

    /** BDB week 3: an automated approval is overridden only before any CAD case exists for the application. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.decision.repo.CadCaseRepository cadCases;

    public AutoDecisionReversalService(DecisionService decisions, CreditDecisionRepository creditDecisions,
                                       AutoDecisionReversalRepository reversals, ApplicantNoticeReleaseRepository releases,
                                       AuditService audit, LifecycleOutbox outbox, LifecycleNotifier notifier,
                                       DecisionQueueMirror queue, ActorDirectory directory,
                                       com.helix.decision.client.UpstreamClient upstream,
                                       ObjectProvider<LifecycleNoticeService> notices,
                                       AutomatedDeclineNoticeGate noticeGate, PlatformTransactionManager txm,
                                       @Value("${helix.config-service.base-url}") String configUrl,
                                       @Value("${helix.counterparty-service.base-url}") String counterpartyUrl) {
        this.decisions = decisions;
        this.creditDecisions = creditDecisions;
        this.reversals = reversals;
        this.releases = releases;
        this.audit = audit;
        this.outbox = outbox;
        this.notifier = notifier;
        this.queue = queue;
        this.directory = directory;
        this.upstream = upstream;
        this.notices = notices;
        this.noticeGate = noticeGate;
        this.tx = new TransactionTemplate(txm);
        this.config = HelixRestClients.named("decision.auto-reversal.config")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8)).build(configUrl);
        this.counterparty = HelixRestClients.named("decision.auto-reversal.counterparty")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8)).build(counterpartyUrl);
    }

    /** An override request. */
    public record OverrideRequest(String outcome, String reason, String reasonCode, List<String> conditions,
                                  List<ConditionSpec> conditionsPrecedent) {
    }

    // ================================================================== override

    public Map<String, Object> override(String reference, OverrideRequest req, String rawActor) {
        String actor = requireActor(rawActor);
        String reason = requireReason(req == null ? null : req.reason(), "an override");
        String outcome = req.outcome() == null ? "" : req.outcome().strip().toUpperCase(Locale.ROOT);
        if (!OVERRIDE_OUTCOMES.contains(outcome)) {
            // Review b-r2-1: worded for the automated decision of record (an approval's outcomes are narrower), read
            // only to word this refusal — the override itself reads it again under the route lock.
            List<CreditDecision> hist = decisions.history(reference);
            boolean approval = !hist.isEmpty() && isAutomatedApproval(hist.get(0));
            throw ApiException.badRequest("OVERRIDE_OUTCOME_NOT_SUPPORTED: an automated " + (approval ? "approval"
                    : "decline") + " is overridden to " + HumanText.sorted(approval ? APPROVAL_OVERRIDE_OUTCOMES
                    : OVERRIDE_OUTCOMES) + " (got '" + (req.outcome() == null ? "" : req.outcome())
                    + "'); nothing was recorded");
        }
        String reasonCode = req.reasonCode() == null || req.reasonCode().isBlank() ? null : req.reasonCode().strip();
        if (reasonCode != null && !DecisionOutcome.DECLINE.name().equals(outcome)) {
            throw ApiException.badRequest("REASON_CODE_NOT_APPLICABLE: a reasonCode is a DECLINE_REASON and is named only"
                    + " on an override to DECLINE (this override is " + outcome + "); nothing was recorded");
        }
        boolean hasConditions = (req.conditions() != null && req.conditions().stream().anyMatch(c -> c != null && !c.isBlank()))
                || (req.conditionsPrecedent() != null && !req.conditionsPrecedent().isEmpty());
        if ("CONDITIONAL_APPROVE".equals(outcome) && !hasConditions) {
            throw ApiException.badRequest("CONDITIONS_REQUIRED: an override to CONDITIONAL_APPROVE states at least one"
                    + " condition (conditions or conditionsPrecedent); nothing was recorded");
        }
        requirePerson(actor, "an override of an automated decision");
        try (var held = decisions.acquireRouteLock(reference)) {
            CreditDecision auto = automatedDeclineOfRecord(reference, "overridden");
            if (isAutomatedApproval(auto)) {
                refuseApprovalOverride(reference, auto, outcome);
            }
            Pinned pinned = pinnedPack(auto);
            Instant ends = windowEnd(auto, pinned, "overrideWindowDays");
            if (Instant.now().isAfter(ends)) {
                throw ApiException.conflict("OVERRIDE_WINDOW_CLOSED: the automated decision #" + auto.getId() + " on "
                        + reference + " was decided " + auto.getDecidedAt() + "; policy " + pinned.code() + " v"
                        + pinned.version() + " allows an override for " + pinned.window("overrideWindowDays")
                        + " day(s), which ended " + ends + ". Nothing was recorded");
            }
            String jurisdiction = upstream.creditInputs(reference).jurisdiction();
            refuseSigner(actor, auto, pinned, jurisdiction, "override");
            String rm = rmOfRecord(reference);
            if (rm != null && rm.equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy("'" + actor + "' is the RM of record for " + reference
                        + "; an override of the automated decision is made by someone else (the RM appeals it). Nothing"
                        + " was recorded");
            }
            List<AutoDecisionReversal> abandoned = refuseOpen(auto, OVERRIDE);
            // The DoA as the case routes NOW, evaluated through the ordinary route's reads with nothing written.
            DecisionService.RouteEvaluation ev = decisions.evaluateReversalRoute(reference, auto.getId());
            String qualifying = decisions.qualifyingAuthority(actor, ev.requiredAuthority());
            recoverAbandoned(reference, abandoned, "an override");
            requireFailuresDelivered(reference, "override");
            AutoDecisionReversal rev = record(reference, auto, OVERRIDE, actor, outcome, reason, reasonCode, pinned,
                    "overrideWindowDays", ends, ev, qualifying);
            requireReopened(reference, auto, rev, notifier.onReversal(rev.getId(), reference));
            CreditDecision routed = route(reference, actor, auto, rev, ev2 -> {
                // Re-checked on the route's own evaluation (the DoA may have moved since the dry run).
                decisions.qualifyingAuthority(actor, ev2.requiredAuthority());
            });
            Map<String, Object> out = view(reversals.findById(rev.getId()).orElse(rev));
            out.put("routedDecision", routed);
            if (routed.isCommitteeMode()) {
                out.put("decidedDecision", null);
                out.put("note", "The case routes to " + routed.getRequiredAuthority() + ", a committee tier: the"
                        + " committee decides it (the overrider routed it, so the engine excludes them from voting)");
                return out;
            }
            DecisionRequest dr = new DecisionRequest(outcome, qualifying,
                    "Override of automated decision #" + auto.getId() + " (" + auto.getDecidedBy() + "): " + reason,
                    req.conditions(), null, req.conditionsPrecedent(), reasonCode);
            CreditDecision decided;
            try {
                decided = decisions.decide(reference, dr, actor);
            } catch (RuntimeException e) {
                markNote(rev.getId(), "the case is routed to people (decision #" + routed.getId() + "), but the"
                        + " overrider's decide was refused: " + UpstreamErrors.reason(e));
                throw e;
            }
            queue.onDecided(decided, actor);
            notifier.onDecided(decided);
            AutoDecisionReversal done = tx.execute(s -> {
                AutoDecisionReversal r = reversals.findById(rev.getId()).orElseThrow();
                r.setStatus("DECIDED");
                r.setClosedAt(Instant.now());
                AutoDecisionReversal saved = reversals.save(r);
                Map<String, Object> d = new LinkedHashMap<>();
                d.put("reversalId", r.getId());
                d.put("supersededDecisionId", auto.getId());
                d.put("supersededBy", auto.getDecidedBy());
                d.put("decisionId", decided.getId());
                d.put("outcome", decided.getOutcome());
                d.put("authority", qualifying);
                d.put("requiredAuthority", ev.requiredAuthority());
                audit.human(actor, "AUTO_DECISION_OVERRIDDEN", "Application", reference,
                        "Automated decision #%d (%s) overridden to %s by %s (%s, required %s): %s".formatted(
                                auto.getId(), auto.getDecidedBy(), decided.getOutcome(), actor, qualifying,
                                ev.requiredAuthority(), reason), d);
                return saved;
            });
            out = view(done);
            out.put("routedDecision", routed);
            out.put("decidedDecision", decided);
            return out;
        }
    }

    // ================================================================== appeal

    public Map<String, Object> appeal(String reference, String rawReason, String rawActor) {
        String actor = requireActor(rawActor);
        String reason = requireReason(rawReason, "an appeal");
        requirePerson(actor, "an appeal of an automated decline");
        try (var held = decisions.acquireRouteLock(reference)) {
            CreditDecision latestRow = decisions.latest(reference);
            if (isAutomatedApproval(latestRow)) {
                throw ApiException.conflict("APPEAL_NOT_APPLICABLE: the decision of record of " + reference + " is the"
                        + " automated approval #" + latestRow.getId() + " (" + latestRow.getOutcome() + "); an appeal is"
                        + " the RM's answer to an automated decline. A person holding the routed authority may override"
                        + " the approval before CAD. Nothing was recorded");
            }
            CreditDecision auto = automatedDeclineOfRecord(reference, "appealed");
            List<AutoDecisionReversal> abandoned = refuseOpen(auto, APPEAL);
            String rm = rmOfRecord(reference);
            if (rm == null) {
                throw ApiException.conflict("APPEAL_NO_RM_OF_RECORD: the counterparty of " + reference + " has no RM of"
                        + " record, so nobody may appeal the automated decline — assign an RM first. Nothing was recorded");
            }
            if (!rm.equalsIgnoreCase(actor)) {
                throw ApiException.forbiddenAutonomy("Only the RM of record ('" + rm + "') appeals the automated decline"
                        + " of " + reference + "; '" + actor + "' is not. A person holding the routed authority may"
                        + " override it instead. Nothing was recorded");
            }
            Pinned pinned = pinnedPack(auto);
            Instant ends = windowEnd(auto, pinned, "appealWindowDays");
            if (Instant.now().isAfter(ends)) {
                throw ApiException.conflict("APPEAL_WINDOW_CLOSED: the automated decision #" + auto.getId() + " on "
                        + reference + " was decided " + auto.getDecidedAt() + "; policy " + pinned.code() + " v"
                        + pinned.version() + " allows an appeal for " + pinned.window("appealWindowDays")
                        + " day(s), which ended " + ends + ". Nothing was recorded");
            }
            String jurisdiction = upstream.creditInputs(reference).jurisdiction();
            refuseSigner(actor, auto, pinned, jurisdiction, "appeal");
            DecisionService.RouteEvaluation ev = decisions.evaluateReversalRoute(reference, auto.getId());
            recoverAbandoned(reference, abandoned, "an appeal");
            requireFailuresDelivered(reference, "appeal");
            AutoDecisionReversal rev = record(reference, auto, APPEAL, actor, null, reason, null, pinned,
                    "appealWindowDays", ends, ev, null);
            requireReopened(reference, auto, rev, notifier.onReversal(rev.getId(), reference));
            CreditDecision routed = route(reference, actor, auto, rev, null);
            Map<String, Object> out = view(reversals.findById(rev.getId()).orElse(rev));
            out.put("routedDecision", routed);
            return out;
        }
    }

    // ================================================================== release of the applicant's notice

    public Map<String, Object> releaseNotice(String reference, String rawReason, String rawActor) {
        String actor = requireActor(rawActor);
        String reason = requireReason(rawReason, "a release of the applicant's notice");
        requirePerson(actor, "the release of an automated decision's applicant notice");
        // The route lock: an override / appeal supersedes the decline under it, so "not superseded" is read and acted
        // on with no supersession in flight (check-then-act).
        try (ClusterLock.Held held = decisions.acquireRouteLock(reference)) {
            return releaseLocked(reference, reason, actor);
        }
    }

    private Map<String, Object> releaseLocked(String reference, String reason, String actor) {
        List<CreditDecision> history = decisions.history(reference);
        CreditDecision auto = null;
        for (CreditDecision d : history) {
            if (isAutomatedDecision(d)) {
                auto = d;
                break;
            }
        }
        if (auto == null) {
            throw ApiException.conflict("NO_AUTOMATED_DECLINE: " + reference + " holds no automated decline or approval,"
                    + " so there is no held applicant notice to release");
        }
        CreditDecision a = auto;
        // Review b-correctness-1 / b-r2-2: superseded by an override / appeal, OR followed by a later binding decision
        // (a re-route of an automated approval goes to people naming nothing) — the gate's one rule, read under the
        // route lock. A later round still pending, or a send-back, leaves it the decision of record under review.
        CreditDecision later = noticeGate.laterDecision(reference, a.getId());
        if (later != null) {
            throw ApiException.conflict("DECISION_SUPERSEDED: the automated " + noun(a) + " #" + a.getId() + " of "
                    + reference + " " + AutomatedDeclineNoticeGate.laterClause(a.getId(), later) + "; its"
                    + " notice is not released to the applicant. Nothing was recorded");
        }
        CreditDecision round = noticeGate.peoplesRound(reference, a.getId());
        if (round != null) {
            throw ApiException.conflict("DECISION_UNDER_REVIEW: the automated " + noun(a) + " #" + a.getId() + " of "
                    + reference + " " + AutomatedDeclineNoticeGate.roundClause(round) + "; it is still the decision of"
                    + " record, but its notice is not released to the applicant while people hold the case — their"
                    + " decision, once made, tells the applicant. Nothing was recorded");
        }
        List<AutoDecisionReversal> inFlight = tx.execute(s -> reversals.findByDecisionIdOrderByIdDesc(a.getId()));
        List<AutoDecisionReversal> abandoned = new ArrayList<>();
        for (AutoDecisionReversal r : inFlight == null ? List.<AutoDecisionReversal>of() : inFlight) {
            if ("OPEN".equals(r.getStatus())) {
                // An OPEN row no live act owns (ABANDONED_AFTER) does not block: it is recovered below, once every
                // refusal of this release has passed.
                if (abandoned(r)) {
                    abandoned.add(r);
                    continue;
                }
                throw ApiException.conflict("REVERSAL_IN_PROGRESS: the " + r.getKind().toLowerCase(Locale.ROOT) + " #"
                        + r.getId() + " of automated " + noun(a) + " #" + a.getId() + " is being routed; the applicant's"
                        + " notice is not released while the " + noun(a) + " may be superseded. Nothing was recorded");
            }
        }
        Pinned pinned = pinnedPack(a);
        // Review a-backend #3: never a signer of the pinned pack NOR of the pack in force for the deal's jurisdiction
        // (read before the release transaction; an outage is a 502 and nothing is recorded).
        refuseSigner(actor, a, pinned, upstream.creditInputs(reference).jurisdiction(),
                "release of the applicant's notice");
        // A release whose own send did not finish is released again only while its legs are still HELD (round 2 of
        // review #4): read before the release transaction, under the route lock every release write is made under.
        ApplicantNoticeRelease earlier = tx.execute(s -> releases.findByDecisionId(a.getId()).orElse(null));
        if (earlier != null) refuseSettledRelease(reference, a, earlier);
        recoverAbandoned(reference, abandoned, "a release of the applicant's notice");
        ApplicantNoticeRelease saved = tx.execute(s -> {
            ApplicantNoticeRelease prior = releases.findByDecisionId(a.getId()).orElse(null);
            boolean retry = prior != null && retryable(prior.getOutcome());
            if (prior != null && !retry) {
                throw ApiException.conflict("ALREADY_RELEASED: the applicant's notice of automated decision #" + a.getId()
                        + " was already released by " + prior.getReleasedBy());
            }
            ApplicantNoticeRelease r = retry ? prior : new ApplicantNoticeRelease();
            r.setApplicationReference(reference);
            r.setDecisionId(a.getId());
            r.setReleasedBy(actor);
            r.setReason(reason);
            r.setReleasedAt(Instant.now());
            r.setOutcome(null);
            ApplicantNoticeRelease row = releases.save(r);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("decisionId", a.getId());
            d.put("decidedBy", a.getDecidedBy());
            d.put("reasonCodes", a.getReasonCodes());
            d.put("releaseId", row.getId());
            if (retry) d.put("retryOf", prior.getOutcome() == null ? "an unfinished release" : prior.getOutcome());
            audit.human(actor, "APPLICANT_NOTICE_RELEASED", "Application", reference,
                    "Applicant notice of automated %s #%d released by %s%s: %s".formatted(noun(a), a.getId(), actor,
                            retry ? " (retry)" : "", reason), d);
            return row;
        });
        // After the commit, outside any transaction: send the HELD legs of the decline notice, if it is held.
        Map<String, Object> sent = new LinkedHashMap<>();
        LifecycleNoticeService ns = notices.getIfAvailable();
        LifecycleNotice notice = declineNotice(reference, a.getId()).notice();
        if (notice == null) {
            sent.put("outcome", "NO_NOTICE");
            sent.put("reason", ns == null ? "lifecycle notices are not configured" : "no " + noun(a) + " notice is recorded yet;"
                    + " its delivery sends the applicant legs (the release is recorded)");
        } else {
            try {
                sent.putAll(ns.releaseApplicant(notice.getId(), actor));
            } catch (RuntimeException e) {
                String why = UpstreamErrors.reason("the notice service", e);
                tx.executeWithoutResult(s -> {
                    ApplicantNoticeRelease r = releases.findById(saved.getId()).orElseThrow();
                    r.setOutcome(trimTo("FAILED: " + why, 400));
                    releases.save(r);
                });
                throw new ApiException(HttpStatus.BAD_GATEWAY, "The release of automated " + noun(a) + " #" + a.getId()
                        + "'s applicant notice is recorded, but the notice could not be sent (" + why + "). The legs stay"
                        + " held; release it again to retry");
            }
        }
        Long noticeId = notice == null ? null : notice.getId();
        String outcome = String.valueOf(sent.get("outcome")) + (sent.get("reason") != null ? ": " + sent.get("reason")
                : sent.get("applicantOutcome") == null ? "" : ": " + sent.get("applicantOutcome"));
        ApplicantNoticeRelease after = tx.execute(s -> {
            ApplicantNoticeRelease r = releases.findById(saved.getId()).orElseThrow();
            r.setNoticeId(noticeId);
            r.setOutcome(trimTo(outcome, 400));
            return releases.save(r);
        });
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("release", after);
        out.put("delivery", sent);
        return out;
    }

    // ================================================================== reads

    public List<Map<String, Object>> forDeal(String reference) {
        List<AutoDecisionReversal> list = tx.execute(s -> reversals.findByApplicationReferenceOrderByIdDesc(reference));
        List<Map<String, Object>> out = new ArrayList<>();
        for (AutoDecisionReversal r : list == null ? List.<AutoDecisionReversal>of() : list) out.add(view(r));
        return out;
    }

    public Map<String, Object> one(Long id) {
        AutoDecisionReversal r = tx.execute(s -> reversals.findById(id).orElse(null));
        if (r == null) throw ApiException.notFound("No automated-decision override or appeal " + id);
        return view(r);
    }

    /**
     * The release history the Deal Workspace shows: each stored release row, field for field, plus where its notice
     * stands NOW ({@code noticeState} and a plain {@code noticeStateReason}). Read-only: it writes nothing, the stored
     * {@code outcome} included.
     *
     * <p>Review round 3 of a-backend #4: the stored outcome is what the release itself saw. A release recorded while the
     * notice was PENDING keeps {@code PENDING: …} after the notice's own delivery sent the legs, or HELD them — the
     * delivery attempt read the gate before the release committed, so nothing will send them unless a person releases
     * again. The row is brought up to date only by a refused second release ({@link #refuseSettledRelease}), so the
     * screen words the notice's state from the notice row itself ({@link #noticeState}), never from the stale outcome.</p>
     */
    public List<Map<String, Object>> releasesFor(String reference) {
        List<ApplicantNoticeRelease> list = tx.execute(s -> releases.findByApplicationReferenceOrderByIdDesc(reference));
        List<Map<String, Object>> out = new ArrayList<>();
        for (ApplicantNoticeRelease r : list == null ? List.<ApplicantNoticeRelease>of() : list) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", r.getId());
            m.put("applicationReference", r.getApplicationReference());
            m.put("decisionId", r.getDecisionId());
            m.put("releasedBy", r.getReleasedBy());
            m.put("reason", r.getReason());
            m.put("noticeId", r.getNoticeId());
            m.put("outcome", r.getOutcome());
            m.put("releasedAt", r.getReleasedAt());
            CreditDecision released = tx.execute(s -> creditDecisions.findById(r.getDecisionId()).orElse(null));
            String outcome = released == null ? null : released.getOutcome();
            NoticeState st = noticeState(r, declineNotice(reference, r.getDecisionId()),
                    noticeGate.underReview(reference, r.getDecisionId(), outcome),
                    AutomatedDeclineNoticeGate.noun(outcome));
            m.put("noticeState", st.state());
            m.put("noticeStateReason", st.reason());
            out.add(m);
        }
        return out;
    }

    /** Where a released notice stands now: a state code and one plain sentence for people. */
    record NoticeState(String state, String reason) {
    }

    /**
     * The notice's state for the release history (a pure function of the release row, the notice row and the gate's
     * review reason — the same facts the release and the gate decide on):
     * <ul>
     *   <li>{@code SENT} / {@code NOT_HELD} / {@code NOTICE_FAILED} — the notice has settled for good ({@link #settled});
     *       a notice sent before its decline was taken over stays SENT;</li>
     *   <li>{@code UNDER_REVIEW} — not settled, and people have taken the decline over or are taking it over: the gate
     *       holds the applicant legs whatever the release says ({@link AutomatedDeclineNoticeGate#underReview});</li>
     *   <li>{@code HELD_RELEASE_AGAIN} — delivered with the applicant legs HELD under a release whose own send did not
     *       finish: nothing will send them unless a person releases the notice again (the release takes it);</li>
     *   <li>{@code HELD} — legs held under a release that is not retried (a second release is refused);</li>
     *   <li>{@code AWAITING_DELIVERY} — no notice yet, or PENDING: its delivery sends the legs under this release;</li>
     *   <li>{@code NOT_STATED} — this service records no lifecycle notices.</li>
     * </ul>
     */
    static NoticeState noticeState(ApplicantNoticeRelease r, DeclineNotice dn, String review, String noun) {
        if (dn != null && !dn.configured()) {
            return new NoticeState("NOT_STATED", "This service records no lifecycle notices, so the notice's state is not"
                    + " stated.");
        }
        Settled st = settled(dn, noun);
        LifecycleNotice n = dn == null ? null : dn.notice();
        if (st != null && st.outcome() != null) {
            String o = st.outcome();
            String ao = n == null || n.getApplicantOutcome() == null || n.getApplicantOutcome().isBlank()
                    ? "Not stated" : n.getApplicantOutcome().strip();
            if (o.startsWith("RELEASED")) return new NoticeState("SENT", "Sent to the applicant (" + ao + ").");
            if (o.startsWith("NOT_HELD")) {
                return new NoticeState("NOT_HELD", "Nothing was held for the applicant (" + ao + ").");
            }
            return new NoticeState("NOTICE_FAILED", "Not sent: " + st.why() + ".");
        }
        if (review != null) return new NoticeState("UNDER_REVIEW", "Held: " + review + ".");
        if (st == null) {
            return retryable(r == null ? null : r.getOutcome())
                    ? new NoticeState("HELD_RELEASE_AGAIN", "Not sent: the notice was delivered with its applicant legs"
                            + " held after this release was recorded; release it again to send them.")
                    : new NoticeState("HELD", "The notice's applicant legs are held; a second release is not taken.");
        }
        return new NoticeState("AWAITING_DELIVERY", n == null
                ? "Not sent yet: no " + noun + " notice is recorded yet; its delivery sends the applicant legs under"
                        + " this release."
                : "Not sent yet: the " + noun + " notice has not been delivered (" + n.getAttempts() + " attempt(s) so"
                        + " far); its delivery sends the applicant legs under this release.");
    }

    /**
     * The gate readiness the Deal Workspace shows before a click (read-only): for {@code actor}, whether the override,
     * the appeal and the release would be refused, and why. Reads the same facts as the gates; writes nothing.
     */
    public Map<String, Object> readiness(String reference, String rawActor) {
        Map<String, Object> out = new LinkedHashMap<>();
        String actor = rawActor == null ? null : rawActor.strip();
        List<CreditDecision> hist = decisions.history(reference);
        CreditDecision latest = hist.stream().findFirst().orElse(null);
        CreditDecision auto = latest != null && isAutomatedDecision(latest) ? latest : null;
        // BDB week 3: the latest automated decision on the deal even once people superseded it, so the screen keeps
        // the review card that matches what the lane decided (an approval's, not a decline's).
        CreditDecision lastAuto = hist.stream().filter(AutoDecisionReversalService::isAutomatedDecision).findFirst()
                .orElse(null);
        out.put("applicationReference", reference);
        out.put("automatedDecisionId", auto == null ? null : auto.getId());
        out.put("automatedOutcome", auto == null ? null : auto.getOutcome());
        out.put("lastAutomatedDecisionId", lastAuto == null ? null : lastAuto.getId());
        out.put("lastAutomatedOutcome", lastAuto == null ? null : lastAuto.getOutcome());
        if (auto == null) {
            String why = "the decision of record is not an automated decision";
            out.put("override", gate(false, why));
            out.put("appeal", gate(false, why));
        } else if (isAutomatedApproval(auto)) {
            out.put("override", readinessOf(() -> overridePrecheck(reference, auto, actor)));
            out.put("appeal", gate(false, "An automated approval is not appealed; a person holding the routed"
                    + " authority may override it before CAD"));
        } else {
            out.put("override", readinessOf(() -> overridePrecheck(reference, auto, actor)));
            out.put("appeal", readinessOf(() -> appealPrecheck(reference, auto, actor)));
        }
        out.put("release", readinessOf(() -> releasePrecheck(reference, actor)));
        // Review b-governance-3: the hold verdict of the latest automated decision's applicant leg, as the notice gate
        // gives it (AutomatedDeclineNoticeGate#applicantHoldReason, the predicate a channel status reads), so a screen
        // or a suite can compare it with the notice row. Additive; read-only.
        if (lastAuto != null) {
            String hold = noticeGate.applicantHoldReason(lastAuto);
            Map<String, Object> h = new LinkedHashMap<>();
            h.put("decisionId", lastAuto.getId());
            h.put("held", hold != null);
            h.put("reason", hold);
            out.put("applicantHold", h);
        }
        return out;
    }

    // ================================================================== internals

    private record Pinned(String code, int version, Map<String, Object> payload, Set<String> signers) {
        int window(String key) {
            return AutoDecisionPolicyValidator.windowDays(payload, key);
        }
    }

    static boolean isAutomatedDecline(CreditDecision d) {
        return d != null && "DECIDED".equals(d.getStatus()) && DecisionOutcome.DECLINE.name().equals(d.getOutcome())
                && AutoDecisionService.MODE_AUTOMATED.equals(d.getDecisionMode());
    }

    /** BDB week 3: an AUTOMATED, DECIDED APPROVE / CONDITIONAL_APPROVE. */
    static boolean isAutomatedApproval(CreditDecision d) {
        return d != null && "DECIDED".equals(d.getStatus()) && AutoDecisionService.MODE_AUTOMATED.equals(d.getDecisionMode())
                && (DecisionOutcome.APPROVE.name().equals(d.getOutcome())
                || DecisionOutcome.CONDITIONAL_APPROVE.name().equals(d.getOutcome()));
    }

    /** Review b-governance-4: the noun a person reads for an automated decision — "approval" or "decline". */
    static String noun(CreditDecision d) {
        return isAutomatedApproval(d) ? "approval" : "decline";
    }

    static boolean isAutomatedDecision(CreditDecision d) {
        return isAutomatedDecline(d) || isAutomatedApproval(d);
    }

    /**
     * BDB week 3: the extra gates of an override of an automated APPROVAL — the outcome is DECLINE or
     * CONDITIONAL_APPROVE (APPROVE is 400: it would restate the approval), and no CAD case exists yet for the
     * application (409 AUTO_APPROVAL_IN_CAD: from CAD on the approval is acted on, and people change it by amendment).
     */
    private void refuseApprovalOverride(String reference, CreditDecision auto, String outcome) {
        if (outcome != null && !APPROVAL_OVERRIDE_OUTCOMES.contains(outcome)) {
            throw ApiException.badRequest("OVERRIDE_OUTCOME_NOT_SUPPORTED: an automated approval is overridden to "
                    + HumanText.sorted(APPROVAL_OVERRIDE_OUTCOMES) + " (got '" + outcome + "'); nothing was recorded");
        }
        if (cadCases == null) {   // fail closed: without the CAD register, "not yet in CAD" cannot be shown
            throw ApiException.conflict("AUTO_APPROVAL_CAD_UNKNOWN: whether " + reference + " is in CAD cannot be read"
                    + " here, so the automated approval #" + auto.getId() + " is not overridden. Nothing was recorded");
        }
        List<com.helix.decision.entity.CadCase> cases =
                tx.execute(s -> cadCases.findByApplicationRefOrderByIdAsc(reference));
        if (cases != null && !cases.isEmpty()) {
            throw ApiException.conflict("AUTO_APPROVAL_IN_CAD: the automated approval #" + auto.getId() + " of "
                    + reference + " is already in CAD (case #" + cases.get(0).getId() + "); it is no longer overridden"
                    + " here — people change a sanctioned deal through an amendment. Nothing was recorded");
        }
    }

    private CreditDecision automatedDeclineOfRecord(String reference, String verb) {
        CreditDecision latest = decisions.latest(reference);
        if (!isAutomatedDecline(latest) && !("overridden".equals(verb) && isAutomatedApproval(latest))) {
            throw ApiException.conflict("AUTO_DECISION_NOT_REVERSIBLE: the decision of record of " + reference + " is #"
                    + latest.getId() + " (" + latest.getStatus() + (latest.getOutcome() == null ? "" : ", "
                    + latest.getOutcome()) + ", " + (latest.getDecisionMode() == null ? "LEGACY_SINGLE_SIGNATORY"
                    : latest.getDecisionMode()) + "); only an AUTOMATED " + ("overridden".equals(verb)
                    ? "decline or approval" : "decline") + " is " + verb + " here. Nothing was recorded");
        }
        return latest;
    }

    /** The pack the automated decision was made under, read strictly by code + version (never today's active one). */
    @SuppressWarnings("unchecked")
    private Pinned pinnedPack(CreditDecision auto) {
        String code = auto.getDecidedByPolicy();
        Integer version = auto.getPolicyPackVersion();
        if (code == null || version == null) {
            throw ApiException.conflict("AUTO_DECISION_UNPINNED: automated decision #" + auto.getId() + " states no"
                    + " policy pack code and version, so its window and signers cannot be read. Nothing was recorded");
        }
        Map<String, Object> pack;
        try {
            pack = config.get().uri(u -> u.path("/api/rulepacks/lookup").queryParam("code", code)
                    .queryParam("version", version).build()).retrieve().body(Map.class);
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the pinned policy " + code + " v" + version + " cannot be read, so its window and signers"
                    + " cannot be checked. Nothing was recorded");
        }
        if (pack == null || !(pack.get("payload") instanceof Map<?, ?> p)) {
            throw ApiException.conflict("AUTO_DECISION_UNPINNED: config-service holds no policy " + code + " v" + version
                    + ", so its window and signers cannot be checked. Nothing was recorded");
        }
        return new Pinned(code, version, (Map<String, Object>) p, signersOf(pack, auto.getAuthorisedBy()));
    }

    private static Set<String> signersOf(Map<String, Object> pack, String authorisedBy) {
        Set<String> s = new LinkedHashSet<>();
        if (pack != null) {
            for (String k : List.of("policySignedOffBy", "modelRiskSignedOffBy")) {
                Object v = pack.get(k);
                if (v != null && !String.valueOf(v).isBlank()) s.add(String.valueOf(v).strip().toLowerCase(Locale.ROOT));
            }
        }
        if (authorisedBy != null) {
            for (String p : authorisedBy.split(",")) if (!p.isBlank()) s.add(p.strip().toLowerCase(Locale.ROOT));
        }
        return s;
    }

    private static Instant windowEnd(CreditDecision auto, Pinned pinned, String key) {
        Instant at = auto.getDecidedAt() == null ? auto.getCreatedAt() : auto.getDecidedAt();
        if (at == null) {
            throw ApiException.conflict("automated decision #" + auto.getId() + " states no decision time, so its "
                    + key + " cannot be measured. Nothing was recorded");
        }
        return at.plus(Duration.ofDays(pinned.window(key)));
    }

    /**
     * Never a signer of the pinned pack (or of the decision's {@code authorisedBy}), nor of the pack in force for the
     * jurisdiction now (when {@code jurisdiction} is stated; an outage reading it is a 502).
     */
    @SuppressWarnings("unchecked")
    private void refuseSigner(String actor, CreditDecision auto, Pinned pinned, String jurisdiction, String act) {
        String who = actor.toLowerCase(Locale.ROOT);
        if (pinned.signers().contains(who)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' signed the policy " + pinned.code() + " v"
                    + pinned.version() + " that made automated decision #" + auto.getId() + "; the " + act
                    + " of its decision is someone else's (maker-checker). Nothing was recorded");
        }
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        Map<String, Object> active;
        try {
            active = config.get().uri(u -> u.path("/api/rulepacks").queryParam("jurisdiction", jurisdiction)
                    .queryParam("type", AutoDecisionPolicyValidator.TYPE).build()).retrieve().body(Map.class);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) return;   // no pack in force
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the policy in force cannot be read, so its signers cannot be excluded. Nothing was recorded");
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the policy in force cannot be read, so its signers cannot be excluded. Nothing was recorded");
        }
        if (signersOf(active, null).contains(who)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' signed the policy in force (" + active.get("code") + " v"
                    + active.get("version") + "); the " + act + " of an automated decision is someone else's"
                    + " (maker-checker). Nothing was recorded");
        }
    }

    /** The counterparty's RM of record (read strictly: an outage is a 502); null when it states none. */
    @SuppressWarnings("unchecked")
    private String rmOfRecord(String reference) {
        String cpRef = upstream.creditInputs(reference).counterpartyRef();
        if (cpRef == null || cpRef.isBlank()) return null;
        Map<String, Object> cp;
        try {
            cp = counterparty.get().uri("/api/counterparties/by-reference/{r}", cpRef).retrieve().body(Map.class);
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("counterparty-service", e)
                    + " — the RM of record of " + reference + " cannot be read, so the gate cannot be checked."
                    + " Nothing was recorded");
        }
        Object rm = cp == null ? null : cp.get("rmId");
        return rm == null || String.valueOf(rm).isBlank() ? null : String.valueOf(rm).strip();
    }

    /**
     * 409 while a reversal of {@code auto} is open (one appeal per decision). Returns the OPEN reversals no live act owns
     * ({@link #ABANDONED_AFTER}): they do not block — the act recovers them ({@link #recoverAbandoned}) once its own
     * refusals have passed, and a read-only check lets them pass for the same reason. Reads only.
     */
    private List<AutoDecisionReversal> refuseOpen(CreditDecision auto, String kind) {
        List<AutoDecisionReversal> prior = tx.execute(s -> reversals.findByDecisionIdOrderByIdDesc(auto.getId()));
        List<AutoDecisionReversal> abandoned = new ArrayList<>();
        for (AutoDecisionReversal r : prior == null ? List.<AutoDecisionReversal>of() : prior) {
            if ("ROUTE_FAILED".equals(r.getStatus())) continue;
            if (abandoned(r)) {
                abandoned.add(r);
                continue;
            }
            if (APPEAL.equals(kind) && APPEAL.equals(r.getKind())) {
                throw ApiException.conflict("APPEAL_ALREADY_OPEN: automated decision #" + auto.getId() + " is already"
                        + " appealed (#" + r.getId() + " by " + r.getRequestedBy() + ", " + r.getStatus() + "); one"
                        + " appeal per decision. Nothing was recorded");
            }
            throw ApiException.conflict("REVERSAL_OPEN: automated decision #" + auto.getId() + " already has "
                    + r.getKind().toLowerCase(Locale.ROOT) + " #" + r.getId() + " by " + r.getRequestedBy() + " ("
                    + r.getStatus() + "). Nothing was recorded");
        }
        return abandoned;
    }

    /**
     * An OPEN reversal whose act is gone: older than {@link #ABANDONED_AFTER} and named by no credit decision. (Once a
     * routed row names it, the decline is superseded and every gate refuses on that instead.) Reads only.
     */
    private boolean abandoned(AutoDecisionReversal r) {
        return "OPEN".equals(r.getStatus()) && r.getCreatedAt() != null
                && r.getCreatedAt().isBefore(Instant.now().minus(ABANDONED_AFTER))
                && !creditDecisions.existsByApplicationReferenceAndAutoReversalId(r.getApplicationReference(), r.getId());
    }

    /**
     * Review a-backend #6, under the credit-route lock (so no override / appeal is mid-act): each abandoned OPEN reversal
     * is marked ROUTE_FAILED with its reason, and the workflow is told in the same transaction
     * ({@code AUTO_DECISION_REVERSAL_FAILED}: a lifecycle its evidence reopened returns to DECLINED; a late delivery of
     * its own reversal evidence re-fetches ROUTE_FAILED and reopens nothing). Re-checked in the transaction; delivered
     * after the commit. Called only once the caller's own refusals have passed.
     */
    private void recoverAbandoned(String reference, List<AutoDecisionReversal> abandoned, String act) {
        for (AutoDecisionReversal r : abandoned == null ? List.<AutoDecisionReversal>of() : abandoned) {
            String kind = r.getKind().toLowerCase(Locale.ROOT);
            String why = "ABANDONED: the " + kind + " was recorded at " + r.getCreatedAt() + " but its route was never"
                    + " written, and no credit decision names it after " + ABANDONED_AFTER.toMinutes() + " minutes;"
                    + " marked ROUTE_FAILED when " + act + " found it, so a new request may be made";
            Boolean marked = tx.execute(s -> {
                AutoDecisionReversal cur = reversals.findById(r.getId()).orElse(null);
                if (cur == null || !"OPEN".equals(cur.getStatus())
                        || creditDecisions.existsByApplicationReferenceAndAutoReversalId(cur.getApplicationReference(),
                        cur.getId())) {
                    return false;
                }
                Map<String, Object> extra = new LinkedHashMap<>();
                extra.put("abandoned", true);
                extra.put("recoveredOn", act);
                failInTx(reference, cur, why, "The " + kind + " #" + cur.getId() + " was abandoned before its route was"
                        + " written; it is marked ROUTE_FAILED: " + trimTo(why, 1000), extra);
                return true;
            });
            if (Boolean.TRUE.equals(marked)) notifier.onReversalFailed(r.getId(), reference);
        }
    }

    /**
     * Review a-backend #1: the human route goes ahead only once workflow-service has APPLIED the reversal's
     * {@code AUTO_DECISION_REVERSED} evidence ({@code EVIDENCED} / {@code ALREADY_EVIDENCED}), or no workflow is
     * configured, or the lifecycle sync is off. Otherwise the instance may still be DECLINED, and the route's ROUTED /
     * DECIDED evidence would be refused there for good while the decision of record moved on: the reversal is marked
     * ROUTE_FAILED (reason kept), the workflow is told (AUTO_DECISION_REVERSAL_FAILED, a no-op on a lifecycle that was
     * never reopened), and the caller is answered 502 to retry (409 when workflow-service refused the reopen). The
     * reversal's evidence row may still be delivered later: it re-fetches ROUTE_FAILED and reopens nothing.
     */
    private void requireReopened(String reference, CreditDecision auto, AutoDecisionReversal rev, String lifecycle) {
        if (!notifier.enabled()) return;   // the lifecycle kill switch: no workflow is told anything
        String token = workflowToken(lifecycle);
        if (reopenApplied(token)) return;
        String kind = rev.getKind().toLowerCase(Locale.ROOT);
        String said = token == null ? "no workflow delivery was made" : token;
        boolean refused = token != null && token.startsWith("REFUSED");
        // Review b-governance-4: an approval ended no lifecycle — it closed APPROVAL, which the reversal re-arms.
        String why = isAutomatedApproval(auto)
                ? (refused ? "workflow-service refused to re-arm the APPROVAL stage that automated approval #"
                    : "the APPROVAL stage that automated approval #") + auto.getId()
                    + (refused ? " closed (" : " closed could not be re-armed in workflow-service (") + said + ")"
                : (refused ? "workflow-service refused to reopen the lifecycle that automated decline #"
                    : "the lifecycle that automated decline #") + auto.getId()
                    + (refused ? " ended (" : " ended could not be reopened in workflow-service (") + said + ")";
        Map<String, Object> extra = new LinkedHashMap<>();
        extra.put("stage", "WORKFLOW_REOPEN");
        extra.put("workflow", said);
        failRoute(reference, rev, why, "The " + kind + " #" + rev.getId() + " was recorded but not routed: " + why, extra);
        String sentence = "WORKFLOW_NOT_REOPENED: " + why + ", so the " + kind + " #" + rev.getId() + " of " + reference
                + " was not routed and is recorded ROUTE_FAILED";
        if (refused) throw ApiException.conflict(sentence);
        throw new ApiException(HttpStatus.BAD_GATEWAY, sentence + "; make the " + kind + " again");
    }

    /**
     * Review round 2 (a-backend #1 / #6): no new override / appeal is recorded while workflow-service may still receive
     * an EARLIER reversal's {@code AUTO_DECISION_REVERSAL_FAILED} evidence. That evidence returns a lifecycle the earlier
     * reversal reopened to DECLINED while APPROVAL is still PENDING, and the engine cannot tell the new reversal's
     * re-armed APPROVAL from the earlier one's: delivered between the new reversal's evidence and its route's, it would
     * end the lifecycle the new one reopened, and the route's ROUTED / DECIDED evidence would be refused for good. Under
     * the credit-route lock (every such row's immediate delivery is made under it, so only the sweep competes), each
     * still-PENDING row is tried once now with the sweep's own claim; one still PENDING after that is a 502 naming when
     * it is retried. A DELIVERED, REFUSED or FAILED row can no longer land. Nothing of this act is recorded first.
     */
    private void requireFailuresDelivered(String reference, String kind) {
        if (!notifier.enabled()) return;   // the kill switch: no outbox row is written, nothing can land late
        List<com.helix.decision.entity.LifecycleOutboxRow> pending =
                outbox.pendingWorkflowRows(reference, LifecycleOutbox.REVERSAL_FAILED_ACT);
        if (pending.isEmpty()) return;
        for (com.helix.decision.entity.LifecycleOutboxRow r : pending) outbox.deliverPendingNow(r);
        List<com.helix.decision.entity.LifecycleOutboxRow> still =
                outbox.pendingWorkflowRows(reference, LifecycleOutbox.REVERSAL_FAILED_ACT);
        if (!still.isEmpty()) throw undelivered(reference, still.get(0), kind);
    }

    /** The read-only form for the gates read: refused only on a row the act itself could not deliver now. */
    private void refuseUndeliveredFailure(String reference, String kind) {
        if (!notifier.enabled()) return;
        Instant now = Instant.now();
        for (com.helix.decision.entity.LifecycleOutboxRow r
                : outbox.pendingWorkflowRows(reference, LifecycleOutbox.REVERSAL_FAILED_ACT)) {
            if (!LifecycleOutbox.claimableNow(r, now)) throw undelivered(reference, r, kind);
        }
    }

    private static ApiException undelivered(String reference, com.helix.decision.entity.LifecycleOutboxRow r,
                                            String kind) {
        String err = r.getLastError() == null || r.getLastError().isBlank() ? ""
                : ", last error: " + LifecycleOutbox.clean(r.getLastError());
        String ev = r.getEvidenceRef() == null ? "" : r.getEvidenceRef();
        String earlier = ev.startsWith("reversal:") ? "the earlier override or appeal #" + ev.substring("reversal:".length())
                : "an earlier override or appeal (" + ev + ")";
        return new ApiException(HttpStatus.BAD_GATEWAY, "REVERSAL_FAILURE_UNDELIVERED: workflow-service has not yet"
                + " been told that " + earlier + " of " + reference + " failed (outbox #" + r.getId() + err
                + "), so this " + kind + " was not recorded; try again after "
                + (r.getNextAttemptAt() == null ? "the next outbox sweep" : r.getNextAttemptAt().toString()));
    }

    /** The {@code workflow=} token of an {@code X-Helix-Lifecycle} value ({@link LifecycleNotifier}); null when none. */
    static String workflowToken(String lifecycle) {
        if (lifecycle == null) return null;
        for (String part : lifecycle.split(";")) {
            String p = part.strip();
            if (p.startsWith("workflow=")) return p.substring("workflow=".length()).strip();
        }
        return null;
    }

    /**
     * Whether the workflow token says the reversal evidence is applied: the engine answered EVIDENCED (reopened, or
     * APPROVAL re-armed on a lifecycle the decline had not reached) or ALREADY_EVIDENCED, or no workflow is configured.
     * A refusal, a failure, a pending / queued row or no token at all is not.
     */
    static boolean reopenApplied(String token) {
        if (token == null || token.isBlank()) return false;
        int cut = token.length();
        for (char c : new char[]{':', '('}) {
            int i = token.indexOf(c);
            if (i >= 0 && i < cut) cut = i;
        }
        String outcome = token.substring(0, cut).strip();
        return "EVIDENCED".equals(outcome) || "ALREADY_EVIDENCED".equals(outcome) || "NOT_CONFIGURED".equals(outcome);
    }

    private AutoDecisionReversal record(String reference, CreditDecision auto, String kind, String actor,
                                        String outcome, String reason, String reasonCode, Pinned pinned,
                                        String windowKey, Instant ends, DecisionService.RouteEvaluation ev,
                                        String qualifying) {
        return tx.execute(s -> {
            AutoDecisionReversal r = new AutoDecisionReversal();
            r.setApplicationReference(reference);
            r.setDecisionId(auto.getId());
            r.setKind(kind);
            r.setStatus("OPEN");
            r.setRequestedBy(actor);
            r.setRequestedOutcome(outcome);
            r.setReason(reason.length() > 2000 ? reason.substring(0, 2000) : reason);
            r.setReasonCode(reasonCode);
            r.setPackCode(pinned.code());
            r.setPackVersion(pinned.version());
            r.setWindowDays(pinned.window(windowKey));
            r.setWindowEndsAt(ends);
            r.setRequiredAuthority(ev.requiredAuthority());
            String rule = ev.ruleApplied();
            r.setDoaRule(rule == null ? null : rule.length() > 1000 ? rule.substring(0, 1000) : rule);
            r.setCommitteeMode(ev.committee());
            r.setQualifyingRole(qualifying);
            r.setDoaEvaluation(evaluationMap(ev));
            AutoDecisionReversal saved = reversals.save(r);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("reversalId", saved.getId());
            d.put("kind", kind);
            d.put("automatedDecisionId", auto.getId());
            d.put("decidedBy", auto.getDecidedBy());
            d.put("requestedOutcome", outcome);
            d.put("requiredAuthority", ev.requiredAuthority());
            d.put("qualifyingRole", qualifying);
            d.put("windowDays", saved.getWindowDays());
            d.put("windowEndsAt", ends.toString());
            d.put("doaEvaluation", saved.getDoaEvaluation());
            audit.human(actor, OVERRIDE.equals(kind) ? "AUTO_DECISION_OVERRIDE_REQUESTED" : "AUTO_DECISION_APPEALED",
                    "Application", reference, (OVERRIDE.equals(kind)
                            ? "Override of automated decision #%d to %s requested by %s (%s; the case routes to %s): %s"
                            .formatted(auto.getId(), outcome, actor, qualifying, ev.requiredAuthority(), reason)
                            : "Automated decline #%d appealed by the RM of record %s (the case routes to %s): %s"
                            .formatted(auto.getId(), actor, ev.requiredAuthority(), reason)), d);
            // In THIS transaction: the engine reopens the lifecycle the automated decline ended.
            outbox.enqueueReversal(saved.getId(), reference);
            return saved;
        });
    }

    private static Map<String, Object> evaluationMap(DecisionService.RouteEvaluation ev) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("requiredAuthority", ev.requiredAuthority());
        m.put("ruleApplied", ev.ruleApplied());
        m.put("committee", ev.committee());
        m.put("quorum", ev.quorum());
        m.put("committeeLabel", ev.committeeLabel());
        m.put("doaPackCode", ev.doaPackCode());
        m.put("doaPackVersion", ev.doaPackVersion());
        m.put("routedExposure", ev.routedExposure());
        m.put("matrixCurrency", ev.matrixCurrency());
        m.put("evaluatedAt", Instant.now().toString());
        return m;
    }

    /** The ordinary route, superseding the automated decline; a refusal marks the reversal ROUTE_FAILED. */
    /** TEST-ONLY: arms {@link #testRouteFaults} for {@code reference} (refused unless the test fence is on). */
    public boolean armTestRouteFault(String reference) {
        if (!testFaultEnabled || reference == null || reference.isBlank()) return false;
        testRouteFaults.add(reference.strip());
        return true;
    }

    private void consumeTestRouteFault(String reference) {
        if (testFaultEnabled && testRouteFaults.remove(reference)) {
            throw ApiException.conflict("TEST_ROUTE_FAULT: the route of " + reference + " was refused by the test-only"
                    + " fault (helix.auto-decision.control.test-fault-enabled); nothing was routed");
        }
    }

    private CreditDecision route(String reference, String actor, CreditDecision auto, AutoDecisionReversal rev,
                                 java.util.function.Consumer<DecisionService.RouteEvaluation> check) {
        CreditDecision routed;
        try {
            routed = decisions.routeReversal(reference, actor,
                    new DecisionService.ReversalRoute(auto.getId(), rev.getId(), ev2 -> {
                        if (check != null) check.accept(ev2);
                        consumeTestRouteFault(reference);
                    }));
        } catch (RuntimeException e) {
            String why = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
            failRoute(reference, rev, why, "The " + rev.getKind().toLowerCase(Locale.ROOT) + " #" + rev.getId()
                    + " was recorded but its route was refused: " + trimTo(why, 1000), null);
            throw e;
        }
        queue.onRouted(routed, actor);
        notifier.onRouted(routed);
        tx.executeWithoutResult(s -> {
            AutoDecisionReversal r = reversals.findById(rev.getId()).orElseThrow();
            r.setStatus("ROUTED");
            r.setRoutedDecisionId(routed.getId());
            reversals.save(r);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("reversalId", r.getId());
            d.put("kind", r.getKind());
            d.put("supersededDecisionId", auto.getId());
            d.put("routedDecisionId", routed.getId());
            d.put("requiredAuthority", routed.getRequiredAuthority());
            d.put("committeeMode", routed.isCommitteeMode());
            if (APPEAL.equals(rev.getKind())) {
                audit.human(actor, "REFERRED_ON_APPEAL", "Application", reference,
                        "Automated decline #%d referred to people on appeal by %s: routed to %s (decision #%d)"
                                .formatted(auto.getId(), actor, routed.getRequiredAuthority(), routed.getId()), d);
            } else {
                audit.human(actor, "AUTO_DECISION_OVERRIDE_ROUTED", "Application", reference,
                        "Override of automated decision #%d: routed to %s (decision #%d)"
                                .formatted(auto.getId(), routed.getRequiredAuthority(), routed.getId()), d);
            }
        });
        return routed;
    }

    /** Marks the OPEN reversal ROUTE_FAILED (its own transaction), then tells the workflow after the commit. */
    private void failRoute(String reference, AutoDecisionReversal rev, String why, String summary,
                           Map<String, Object> extra) {
        tx.executeWithoutResult(s -> failInTx(reference, reversals.findById(rev.getId()).orElseThrow(), why, summary,
                extra));
        notifier.onReversalFailed(rev.getId(), reference);
    }

    /**
     * Inside the caller's transaction: the reversal ROUTE_FAILED with {@code why}, the trail's
     * {@code AUTO_DECISION_REVERSAL_ROUTE_FAILED}, and the workflow's {@code AUTO_DECISION_REVERSAL_FAILED} outbox row.
     * The reversal's evidence may already have reopened the lifecycle: the automated decline still stands, so the
     * workflow is told (its own re-fetch checks ROUTE_FAILED) and returns to DECLINED.
     */
    private void failInTx(String reference, AutoDecisionReversal r, String why, String summary,
                          Map<String, Object> extra) {
        r.setStatus("ROUTE_FAILED");
        r.setFailureReason(trimTo(why, 1000));
        r.setClosedAt(Instant.now());
        reversals.save(r);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("reversalId", r.getId());
        d.put("reason", r.getFailureReason());
        if (extra != null) d.putAll(extra);
        audit.system("system.decision-service", "AUTO_DECISION_REVERSAL_ROUTE_FAILED", "Application", reference,
                summary, d);
        outbox.enqueueReversalFailed(r.getId(), reference);
    }

    private void markNote(Long id, String note) {
        try {
            tx.executeWithoutResult(s -> reversals.findById(id).ifPresent(r -> {
                r.setFailureReason(note.length() > 1000 ? note.substring(0, 1000) : note);
                reversals.save(r);
            }));
        } catch (RuntimeException ignored) {
            // the decide's own refusal is what the caller sees
        }
    }

    private void requirePerson(String actor, String what) {
        PrincipalKind kind = directory.principalKind(actor);
        if (kind == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "The actor directory cannot be read, so '" + actor
                    + "' cannot be shown to be a person; " + what + " is a person's act. Nothing was recorded");
        }
        if (!kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(what.substring(0, 1).toUpperCase(Locale.ROOT) + what.substring(1)
                    + " is a person's act; '" + actor + "' is a " + kind.name() + " principal. Nothing was recorded");
        }
    }

    private static String requireActor(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor (a named person) is required; nothing was recorded");
        }
        return actor.strip();
    }

    private static String requireReason(String reason, String what) {
        if (reason == null || reason.strip().length() < MIN_REASON) {
            throw ApiException.badRequest("A reason of at least " + MIN_REASON + " characters is required for " + what
                    + "; nothing was recorded");
        }
        return reason.strip();
    }

    private Map<String, Object> view(AutoDecisionReversal r) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", r.getId());
        m.put("applicationReference", r.getApplicationReference());
        m.put("decisionId", r.getDecisionId());
        m.put("kind", r.getKind());
        m.put("status", r.getStatus());
        m.put("requestedBy", r.getRequestedBy());
        m.put("requestedOutcome", r.getRequestedOutcome());
        m.put("reason", r.getReason());
        m.put("reasonCode", r.getReasonCode());
        m.put("packCode", r.getPackCode());
        m.put("packVersion", r.getPackVersion());
        m.put("windowDays", r.getWindowDays());
        m.put("windowEndsAt", r.getWindowEndsAt());
        m.put("requiredAuthority", r.getRequiredAuthority());
        m.put("doaRule", r.getDoaRule());
        m.put("committeeMode", r.getCommitteeMode());
        m.put("qualifyingRole", r.getQualifyingRole());
        m.put("doaEvaluation", r.getDoaEvaluation());
        m.put("routedDecisionId", r.getRoutedDecisionId());
        m.put("failureReason", r.getFailureReason());
        m.put("createdAt", r.getCreatedAt());
        m.put("closedAt", r.getClosedAt());
        return m;
    }

    // ---------------------------------------------------------------- readiness (read-only)

    private interface Check {
        void run();
    }

    private static Map<String, Object> gate(boolean allowed, String reason) {
        Map<String, Object> g = new LinkedHashMap<>();
        g.put("allowed", allowed);
        g.put("reason", reason);
        return g;
    }

    private static Map<String, Object> readinessOf(Check c) {
        try {
            c.run();
            return gate(true, null);
        } catch (ApiException e) {
            return gate(false, e.getMessage());
        } catch (RuntimeException e) {
            return gate(false, UpstreamErrors.reason(e));
        }
    }

    private void overridePrecheck(String reference, CreditDecision auto, String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("Select a named actor first");
        requirePerson(actor, "an override of an automated decision");
        if (isAutomatedApproval(auto)) refuseApprovalOverride(reference, auto, null);
        Pinned pinned = pinnedPack(auto);
        if (Instant.now().isAfter(windowEnd(auto, pinned, "overrideWindowDays"))) {
            throw ApiException.conflict("The override window (" + pinned.window("overrideWindowDays") + " days) has ended");
        }
        refuseSigner(actor, auto, pinned, upstream.creditInputs(reference).jurisdiction(), "override");
        String rm = rmOfRecord(reference);
        if (rm != null && rm.equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy("You are the RM of record: appeal instead of overriding");
        }
        refuseOpen(auto, OVERRIDE);
        refuseUndeliveredFailure(reference, "override");
        // The override's main rule: authority at least the tier the case routes to NOW. Review a-backend #7: the route's
        // reads and resolution WITHOUT the credit-route lock (this is a page read; nothing is written) — the override
        // itself evaluates again under the lock and re-checks there.
        DecisionService.RouteEvaluation ev = decisions.evaluateReversalRoute(reference, auto.getId());
        decisions.qualifyingAuthority(actor, ev.requiredAuthority());
    }

    private void appealPrecheck(String reference, CreditDecision auto, String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("Select a named actor first");
        requirePerson(actor, "an appeal of an automated decline");
        refuseOpen(auto, APPEAL);
        refuseUndeliveredFailure(reference, "appeal");
        String rm = rmOfRecord(reference);
        if (rm == null) throw ApiException.conflict("The counterparty has no RM of record");
        if (!rm.equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy("Only the RM of record (" + rm + ") appeals an automated decline");
        }
        Pinned pinned = pinnedPack(auto);
        if (Instant.now().isAfter(windowEnd(auto, pinned, "appealWindowDays"))) {
            throw ApiException.conflict("The appeal window (" + pinned.window("appealWindowDays") + " days) has ended");
        }
        refuseSigner(actor, auto, pinned, upstream.creditInputs(reference).jurisdiction(), "appeal");
    }

    /**
     * A release whose own send did not complete: unfinished (null), FAILED, NOT_SENT, and — review a-backend #4 — PENDING
     * / NO_NOTICE, a release recorded before the notice had been delivered. That delivery may still HOLD the applicant
     * legs (an attempt that consulted the gate before the release committed, or a decline under review since —
     * {@link AutomatedDeclineNoticeGate}). Such a release is released AGAIN only while the notice's legs are still HELD
     * ({@link #settled}); the stored outcome alone never decides it, because the notice's later delivery does not
     * rewrite the release row.
     */
    static boolean retryable(String outcome) {
        return outcome == null || outcome.startsWith("FAILED") || outcome.startsWith("NOT_SENT")
                || outcome.startsWith("PENDING") || outcome.startsWith("NO_NOTICE");
    }

    /** The automated decline's LIFECYCLE_DECLINED notice ({@code decision:<id>}); configured false: no notice service. */
    record DeclineNotice(boolean configured, LifecycleNotice notice) {
    }

    private DeclineNotice declineNotice(String reference, Long decisionId) {
        LifecycleNoticeService ns = notices.getIfAvailable();
        if (ns == null) return new DeclineNotice(false, null);
        for (LifecycleNotice n : ns.forSubject(reference)) {
            // BDB week 3: the decided notice of an automated decline OR approval (one per decision id).
            if (AutomatedDeclineNoticeGate.HELD_EVENTS.contains(n.getEventType())
                    && ("decision:" + decisionId).equals(n.getDedupeKey())) {
                return new DeclineNotice(true, n);
            }
        }
        return new DeclineNotice(true, null);
    }

    /**
     * Why a second release of a notice already released once cannot send anything: {@code why} completes the refusal,
     * {@code outcome} (null when nothing has settled for good) is what the earlier release row should then state.
     */
    record Settled(String why, String outcome) {
    }

    /**
     * Review round 2 of a-backend #4. Null when a re-release can still send something — the notice is ENQUEUED with its
     * applicant legs HELD, the one state {@code releaseApplicant} sends from. Otherwise a second release would only
     * rewrite who released it: the notice is still to be delivered (its delivery passes the gate on the earlier
     * release and sends the legs), its delivery already settled the applicant leg (sent it, or had none to send), or it
     * FAILED. A pure function of the notice row.
     */
    static Settled settled(DeclineNotice dn, String noun) {
        LifecycleNotice n = dn == null ? null : dn.notice();
        if (n == null) {
            return new Settled(dn != null && !dn.configured()
                    ? "this service records no lifecycle notices, so there is no applicant notice to send"
                    : "no " + noun + " notice is recorded yet: its delivery sends the applicant legs under that release",
                    null);
        }
        if (LifecycleNoticeService.PENDING.equals(n.getStatus())) {
            return new Settled("the " + noun + " notice has not been delivered yet: its delivery sends the applicant"
                    + " legs under that release", null);
        }
        String ao = n.getApplicantOutcome();
        if (LifecycleNoticeService.ENQUEUED.equals(n.getStatus())) {
            if (ao != null && ao.startsWith(LifecycleNoticeService.APPLICANT_HELD)) return null;
            String said = ao == null || ao.isBlank() ? "Not stated" : ao.strip();
            // The vocabulary the release row already uses (and the Deal Workspace words): RELEASED when the applicant
            // legs went out, NOT_HELD when the notice had none to send (NOT_ROUTED / NOT_STATED).
            boolean legsSent = ao != null && !ao.isBlank() && !ao.startsWith("NOT_ROUTED") && !ao.startsWith("NOT_STATED");
            String outcome = said.startsWith("RELEASED by") ? "RELEASED: " + said
                    : legsSent ? "RELEASED: " + said + " (sent when the notice was delivered under this release)"
                    : "NOT_HELD: " + said;
            return new Settled("the " + noun + " notice was delivered under that release (applicant leg: " + said
                    + ")", outcome);
        }
        String err = n.getLastError() == null || n.getLastError().isBlank() ? "" : " (" + n.getLastError().strip() + ")";
        return new Settled("the " + noun + " notice is " + n.getStatus() + " after " + n.getAttempts() + " attempt(s)"
                + err + ", so no release can send it", "NOTICE_" + n.getStatus() + ": the " + noun + " notice ended "
                + n.getStatus() + " after " + n.getAttempts() + " attempt(s)" + err + "; nothing reached the applicant");
    }

    /**
     * 409 ALREADY_RELEASED unless {@code earlier} is a release whose own send did not finish AND the notice's legs are
     * still HELD. When the notice has settled for good, the earlier row's outcome is brought up to date first (its own
     * short transaction): the releaser and reason are kept — the person whose release sent the notice stays on record.
     */
    private void refuseSettledRelease(String reference, CreditDecision auto, ApplicantNoticeRelease earlier) {
        String already = "ALREADY_RELEASED: the applicant's notice of automated decision #" + auto.getId()
                + " was already released by " + earlier.getReleasedBy();
        if (!retryable(earlier.getOutcome())) throw ApiException.conflict(already);
        DeclineNotice dn = declineNotice(reference, auto.getId());
        Settled st = settled(dn, noun(auto));
        if (st == null) return;
        if (st.outcome() != null) {
            Long noticeId = dn.notice() == null ? null : dn.notice().getId();
            tx.executeWithoutResult(s -> releases.findById(earlier.getId()).ifPresent(r -> {
                if (!retryable(r.getOutcome())) return;
                r.setOutcome(trimTo(st.outcome(), 400));
                if (r.getNoticeId() == null) r.setNoticeId(noticeId);
                releases.save(r);
            }));
        }
        throw ApiException.conflict(already + ", and " + st.why());
    }

    private static String trimTo(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }

    private void releasePrecheck(String reference, String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("Select a named actor first");
        CreditDecision auto = null;
        List<CreditDecision> history = decisions.history(reference);
        for (CreditDecision d : history) {
            if (isAutomatedDecision(d)) {
                auto = d;
                break;
            }
        }
        if (auto == null) throw ApiException.conflict("There is no automated decline or approval on this case");
        CreditDecision later = noticeGate.laterDecision(reference, auto.getId());
        if (later != null) {
            throw ApiException.conflict("The automated " + noun(auto) + " #" + auto.getId() + " "
                    + AutomatedDeclineNoticeGate.laterClause(auto.getId(), later));
        }
        CreditDecision round = noticeGate.peoplesRound(reference, auto.getId());
        if (round != null) {
            throw ApiException.conflict("The automated " + noun(auto) + " #" + auto.getId() + " "
                    + AutomatedDeclineNoticeGate.roundClause(round) + "; its notice waits for people's decision");
        }
        Long id = auto.getId();
        List<AutoDecisionReversal> inFlight = tx.execute(s -> reversals.findByDecisionIdOrderByIdDesc(id));
        for (AutoDecisionReversal r : inFlight == null ? List.<AutoDecisionReversal>of() : inFlight) {
            if ("OPEN".equals(r.getStatus()) && !abandoned(r)) {
                throw ApiException.conflict("The " + r.getKind().toLowerCase(Locale.ROOT) + " #" + r.getId()
                        + " of this automated " + noun(auto) + " is being routed");
            }
        }
        ApplicantNoticeRelease prior = tx.execute(s -> releases.findByDecisionId(id).orElse(null));
        if (prior != null && !retryable(prior.getOutcome())) {
            throw ApiException.conflict("Already released by " + prior.getReleasedBy());
        }
        if (prior != null) {
            // The release's own rule, read-only: a second release only while the notice's legs are still HELD.
            Settled st = settled(declineNotice(reference, id), noun(auto));
            if (st != null) throw ApiException.conflict("Already released by " + prior.getReleasedBy() + ", and " + st.why());
        }
        requirePerson(actor, "the release of an applicant notice");
        refuseSigner(actor, auto, pinnedPack(auto), upstream.creditInputs(reference).jurisdiction(),
                "release of the applicant's notice");
    }
}
