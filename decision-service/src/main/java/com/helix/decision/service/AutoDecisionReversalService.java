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
    static final int MIN_REASON = 10;

    private final DecisionService decisions;
    private final AutoDecisionReversalRepository reversals;
    private final ApplicantNoticeReleaseRepository releases;
    private final AuditService audit;
    private final LifecycleOutbox outbox;
    private final LifecycleNotifier notifier;
    private final DecisionQueueMirror queue;
    private final ActorDirectory directory;
    private final com.helix.decision.client.UpstreamClient upstream;
    private final ObjectProvider<LifecycleNoticeService> notices;
    private final TransactionTemplate tx;
    private final RestClient config;
    private final RestClient counterparty;

    public AutoDecisionReversalService(DecisionService decisions,
                                       AutoDecisionReversalRepository reversals, ApplicantNoticeReleaseRepository releases,
                                       AuditService audit, LifecycleOutbox outbox, LifecycleNotifier notifier,
                                       DecisionQueueMirror queue, ActorDirectory directory,
                                       com.helix.decision.client.UpstreamClient upstream,
                                       ObjectProvider<LifecycleNoticeService> notices, PlatformTransactionManager txm,
                                       @Value("${helix.config-service.base-url}") String configUrl,
                                       @Value("${helix.counterparty-service.base-url}") String counterpartyUrl) {
        this.decisions = decisions;
        this.reversals = reversals;
        this.releases = releases;
        this.audit = audit;
        this.outbox = outbox;
        this.notifier = notifier;
        this.queue = queue;
        this.directory = directory;
        this.upstream = upstream;
        this.notices = notices;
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
            throw ApiException.badRequest("OVERRIDE_OUTCOME_NOT_SUPPORTED: an automated decline is overridden to "
                    + HumanText.sorted(OVERRIDE_OUTCOMES) + " (got '" + (req.outcome() == null ? "" : req.outcome())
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
            refuseOpen(auto, OVERRIDE);
            // The DoA as the case routes NOW, evaluated through the ordinary route with nothing written.
            DecisionService.RouteEvaluation ev = dryRun(reference, actor, auto);
            String qualifying = decisions.qualifyingAuthority(actor, ev.requiredAuthority());
            AutoDecisionReversal rev = record(reference, auto, OVERRIDE, actor, outcome, reason, reasonCode, pinned,
                    "overrideWindowDays", ends, ev, qualifying);
            notifier.onReversal(rev.getId(), reference);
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
            CreditDecision auto = automatedDeclineOfRecord(reference, "appealed");
            refuseOpen(auto, APPEAL);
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
            DecisionService.RouteEvaluation ev = dryRun(reference, actor, auto);
            AutoDecisionReversal rev = record(reference, auto, APPEAL, actor, null, reason, null, pinned,
                    "appealWindowDays", ends, ev, null);
            notifier.onReversal(rev.getId(), reference);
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
        requirePerson(actor, "the release of an automated decline's applicant notice");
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
            if (isAutomatedDecline(d)) {
                auto = d;
                break;
            }
        }
        if (auto == null) {
            throw ApiException.conflict("NO_AUTOMATED_DECLINE: " + reference + " holds no automated decline, so there is"
                    + " no held applicant notice to release");
        }
        CreditDecision a = auto;
        for (CreditDecision d : history) {
            if (a.getId().equals(d.getSupersedesDecisionId())) {
                throw ApiException.conflict("DECISION_SUPERSEDED: the automated decline #" + a.getId() + " of "
                        + reference + " was superseded by decision #" + d.getId() + " (an override or appeal); its"
                        + " notice is not released to the applicant. Nothing was recorded");
            }
        }
        List<AutoDecisionReversal> inFlight = tx.execute(s -> reversals.findByDecisionIdOrderByIdDesc(a.getId()));
        for (AutoDecisionReversal r : inFlight == null ? List.<AutoDecisionReversal>of() : inFlight) {
            if ("OPEN".equals(r.getStatus())) {
                throw ApiException.conflict("REVERSAL_IN_PROGRESS: the " + r.getKind().toLowerCase(Locale.ROOT) + " #"
                        + r.getId() + " of automated decline #" + a.getId() + " is being routed; the applicant's notice"
                        + " is not released while the decline may be superseded. Nothing was recorded");
            }
        }
        Pinned pinned = pinnedPack(a);
        refuseSigner(actor, a, pinned, null, "release of the applicant's notice");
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
                    "Applicant notice of automated decline #%d released by %s%s: %s".formatted(a.getId(), actor,
                            retry ? " (retry)" : "", reason), d);
            return row;
        });
        // After the commit, outside any transaction: send the HELD legs of the decline notice, if it is held.
        Map<String, Object> sent = new LinkedHashMap<>();
        LifecycleNoticeService ns = notices.getIfAvailable();
        LifecycleNotice notice = null;
        if (ns != null) {
            for (LifecycleNotice n : ns.forSubject(reference)) {
                if ("LIFECYCLE_DECLINED".equals(n.getEventType()) && ("decision:" + a.getId()).equals(n.getDedupeKey())) {
                    notice = n;
                    break;
                }
            }
        }
        if (notice == null) {
            sent.put("outcome", "NO_NOTICE");
            sent.put("reason", ns == null ? "lifecycle notices are not configured" : "no decline notice is recorded yet;"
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
                throw new ApiException(HttpStatus.BAD_GATEWAY, "The release of automated decline #" + a.getId()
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

    public List<ApplicantNoticeRelease> releasesFor(String reference) {
        return tx.execute(s -> releases.findByApplicationReferenceOrderByIdDesc(reference));
    }

    /**
     * The gate readiness the Deal Workspace shows before a click (read-only): for {@code actor}, whether the override,
     * the appeal and the release would be refused, and why. Reads the same facts as the gates; writes nothing.
     */
    public Map<String, Object> readiness(String reference, String rawActor) {
        Map<String, Object> out = new LinkedHashMap<>();
        String actor = rawActor == null ? null : rawActor.strip();
        CreditDecision latest = decisions.history(reference).stream().findFirst().orElse(null);
        CreditDecision auto = latest != null && isAutomatedDecline(latest) ? latest : null;
        out.put("applicationReference", reference);
        out.put("automatedDecisionId", auto == null ? null : auto.getId());
        if (auto == null) {
            String why = "the decision of record is not an automated decline";
            out.put("override", gate(false, why));
            out.put("appeal", gate(false, why));
        } else {
            out.put("override", readinessOf(() -> overridePrecheck(reference, auto, actor)));
            out.put("appeal", readinessOf(() -> appealPrecheck(reference, auto, actor)));
        }
        out.put("release", readinessOf(() -> releasePrecheck(reference, actor)));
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

    private CreditDecision automatedDeclineOfRecord(String reference, String verb) {
        CreditDecision latest = decisions.latest(reference);
        if (!isAutomatedDecline(latest)) {
            throw ApiException.conflict("AUTO_DECISION_NOT_REVERSIBLE: the decision of record of " + reference + " is #"
                    + latest.getId() + " (" + latest.getStatus() + (latest.getOutcome() == null ? "" : ", "
                    + latest.getOutcome()) + ", " + (latest.getDecisionMode() == null ? "LEGACY_SINGLE_SIGNATORY"
                    : latest.getDecisionMode()) + "); only an AUTOMATED decline is " + verb + " here. Nothing was recorded");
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

    private void refuseOpen(CreditDecision auto, String kind) {
        List<AutoDecisionReversal> prior = tx.execute(s -> reversals.findByDecisionIdOrderByIdDesc(auto.getId()));
        for (AutoDecisionReversal r : prior == null ? List.<AutoDecisionReversal>of() : prior) {
            if ("ROUTE_FAILED".equals(r.getStatus())) continue;
            if (APPEAL.equals(kind) && APPEAL.equals(r.getKind())) {
                throw ApiException.conflict("APPEAL_ALREADY_OPEN: automated decision #" + auto.getId() + " is already"
                        + " appealed (#" + r.getId() + " by " + r.getRequestedBy() + ", " + r.getStatus() + "); one"
                        + " appeal per decision. Nothing was recorded");
            }
            throw ApiException.conflict("REVERSAL_OPEN: automated decision #" + auto.getId() + " already has "
                    + r.getKind().toLowerCase(Locale.ROOT) + " #" + r.getId() + " by " + r.getRequestedBy() + " ("
                    + r.getStatus() + "). Nothing was recorded");
        }
    }

    private DecisionService.RouteEvaluation dryRun(String reference, String actor, CreditDecision auto) {
        try {
            decisions.routeReversal(reference, actor, new DecisionService.ReversalRoute(auto.getId(), null, ev -> {
                throw new DecisionService.RouteDryRun(ev);
            }));
        } catch (DecisionService.RouteDryRun dry) {
            return dry.evaluation();
        }
        throw new IllegalStateException("the dry-run route of " + reference + " wrote without stopping");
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
    private CreditDecision route(String reference, String actor, CreditDecision auto, AutoDecisionReversal rev,
                                 java.util.function.Consumer<DecisionService.RouteEvaluation> check) {
        CreditDecision routed;
        try {
            routed = decisions.routeReversal(reference, actor,
                    new DecisionService.ReversalRoute(auto.getId(), rev.getId(), check));
        } catch (RuntimeException e) {
            String why = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
            tx.executeWithoutResult(s -> {
                AutoDecisionReversal r = reversals.findById(rev.getId()).orElseThrow();
                r.setStatus("ROUTE_FAILED");
                r.setFailureReason(why.length() > 1000 ? why.substring(0, 1000) : why);
                r.setClosedAt(Instant.now());
                reversals.save(r);
                Map<String, Object> d = new LinkedHashMap<>();
                d.put("reversalId", r.getId());
                d.put("reason", r.getFailureReason());
                audit.system("system.decision-service", "AUTO_DECISION_REVERSAL_ROUTE_FAILED", "Application", reference,
                        "The " + rev.getKind().toLowerCase(Locale.ROOT) + " #" + r.getId() + " was recorded but its"
                                + " route was refused: " + r.getFailureReason(), d);
                // The reversal's evidence may already have reopened the lifecycle: the automated decline still stands,
                // so the workflow is told (its own re-fetch checks ROUTE_FAILED) and returns to DECLINED.
                outbox.enqueueReversalFailed(r.getId(), reference);
            });
            notifier.onReversalFailed(rev.getId(), reference);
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
        // The override's main rule: authority at least the tier the case routes to NOW (a dry run, nothing written).
        DecisionService.RouteEvaluation ev = dryRun(reference, actor, auto);
        decisions.qualifyingAuthority(actor, ev.requiredAuthority());
    }

    private void appealPrecheck(String reference, CreditDecision auto, String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("Select a named actor first");
        requirePerson(actor, "an appeal of an automated decline");
        refuseOpen(auto, APPEAL);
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

    /** A release whose send did not complete (failed, or nothing could be sent yet) may be released again. */
    static boolean retryable(String outcome) {
        return outcome == null || outcome.startsWith("FAILED") || outcome.startsWith("NOT_SENT");
    }

    private static String trimTo(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }

    private void releasePrecheck(String reference, String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("Select a named actor first");
        CreditDecision auto = null;
        List<CreditDecision> history = decisions.history(reference);
        for (CreditDecision d : history) {
            if (isAutomatedDecline(d)) {
                auto = d;
                break;
            }
        }
        if (auto == null) throw ApiException.conflict("There is no automated decline on this case");
        for (CreditDecision d : history) {
            if (auto.getId().equals(d.getSupersedesDecisionId())) {
                throw ApiException.conflict("The automated decline was superseded by decision #" + d.getId());
            }
        }
        Long id = auto.getId();
        ApplicantNoticeRelease prior = tx.execute(s -> releases.findByDecisionId(id).orElse(null));
        if (prior != null && !retryable(prior.getOutcome())) {
            throw ApiException.conflict("Already released by " + prior.getReleasedBy());
        }
        requirePerson(actor, "the release of an applicant notice");
        refuseSigner(actor, auto, pinnedPack(auto), null, "release of the applicant's notice");
    }
}
