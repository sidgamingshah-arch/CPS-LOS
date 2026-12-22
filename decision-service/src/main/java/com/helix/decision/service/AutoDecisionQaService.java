package com.helix.decision.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.autodecision.AutoDecisionPolicyValidator;
import com.helix.common.autodecision.AutoDecisionQaSampler;
import com.helix.common.http.HelixRestClients;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.common.workflow.TaskClient;
import com.helix.decision.entity.AutoDecision;
import com.helix.decision.entity.AutoDecisionQaReview;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.AutoDecisionMonitoringReads;
import com.helix.decision.repo.AutoDecisionQaReviewRepository;
import com.helix.decision.repo.AutoDecisionReads;
import com.helix.decision.repo.CreditDecisionRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * BDB H.5 — QA sampling of automated decisions. Each AUTOMATED decision is considered ONCE (unique on its id):
 * deterministic, never a random draw — the decision id's {@link AutoDecisionQaSampler#score} against the
 * {@code qaSampleRate} of the pack VERSION that decided it (read strictly by code + version), and only for an outcome
 * the pack lists in {@code qaSampleOutcomes} (default AUTO_DECLINE: automated approvals do not exist yet, and the field
 * is ready for them). A sampled decision opens ONE review WorkItem (queue {@code auto-decision-qa.queue}, subject the
 * deal, dedupe {@code auto-qa:<decisionId>}) for a credit officer, who CONFIRMS it or FLAGS it with a reason — a person
 * holding {@link ProtectedAction#AUTO_DECISION_QA_REVIEW}, never a signer of the pack that decided. The review closes
 * the WorkItem through {@link TaskClient#closeMirrorAfterCommit}. A flag counts against the scheme (monitoring, drift).
 * Nothing here moves a decision, a status or a figure.
 */
@Service
public class AutoDecisionQaService {

    private static final Logger log = LoggerFactory.getLogger(AutoDecisionQaService.class);

    static final String PRINCIPAL = "system.auto-decision-qa";
    static final String TASK_TYPE = "AUTO_DECISION_QA";
    static final String QUEUE = "auto-decision-qa.queue";
    static final String SUBJECT_TYPE = "Application";

    private final AutoDecisionQaReviewRepository reviews;
    private final AutoDecisionReads evaluations;
    private final AutoDecisionMonitoringReads decisionReads;
    private final CreditDecisionRepository decisions;
    private final ObjectProvider<TaskClient> tasks;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final RestClient config;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.db.KeyedLock keyedLock;

    public AutoDecisionQaService(AutoDecisionQaReviewRepository reviews, AutoDecisionReads evaluations,
                                 AutoDecisionMonitoringReads decisionReads, CreditDecisionRepository decisions,
                                 ObjectProvider<TaskClient> tasks, ActorDirectory directory, AuditService audit,
                                 PlatformTransactionManager txm,
                                 @Value("${helix.config-service.base-url}") String configUrl) {
        this.reviews = reviews;
        this.evaluations = evaluations;
        this.decisionReads = decisionReads;
        this.decisions = decisions;
        this.tasks = tasks;
        this.directory = directory;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.config = HelixRestClients.named("decision.auto-decision.qa")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(configUrl);
    }

    // ================================================================ sampling

    /**
     * Considers one automated decision (outside any transaction): its pinned pack is read strictly; an unreadable pack
     * leaves it unconsidered — the sweep retries — never sampled at a guessed rate. Never throws.
     */
    /**
     * BDB week 3: the QA outcome of an automated decision — AUTO_DECLINE, or AUTO_APPROVE for APPROVE and
     * CONDITIONAL_APPROVE alike (the old {@code "AUTO_" + outcome} gave AUTO_CONDITIONAL_APPROVE, never sampled).
     */
    static String qaOutcome(String decisionOutcome) {
        String o = String.valueOf(decisionOutcome).toUpperCase(Locale.ROOT);
        if ("APPROVE".equals(o) || "CONDITIONAL_APPROVE".equals(o)) return "AUTO_APPROVE";
        return "AUTO_" + o;
    }

    public AutoDecisionQaReview consider(CreditDecision d) {
        if (d == null || d.getId() == null || !AutoDecisionService.MODE_AUTOMATED.equals(d.getDecisionMode())
                || d.getDecidedByPolicy() == null || d.getPolicyPackVersion() == null) return null;
        try {
            AutoDecisionQaReview existing = tx.execute(s -> reviews.findByDecisionId(d.getId()).orElse(null));
            if (existing != null) {
                if (existing.isSampled() && !existing.isTaskOpened()) openTask(existing);
                return existing;
            }
            Map<String, Object> pack = pinnedPack(d.getDecidedByPolicy(), d.getPolicyPackVersion());
            @SuppressWarnings("unchecked")
            Map<String, Object> payload = pack.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
            double rate = payload.get("qaSampleRate") instanceof Number n ? n.doubleValue() : Double.NaN;
            if (!Double.isFinite(rate) || rate < 0 || rate > 1) {
                throw new IllegalStateException("the pinned pack " + d.getDecidedByPolicy() + " v" + d.getPolicyPackVersion()
                        + " states no qaSampleRate between 0 and 1");
            }
            List<String> outcomes = AutoDecisionPolicyValidator.qaOutcomes(payload);
            String outcome = qaOutcome(d.getOutcome());
            AutoDecision eval = tx.execute(s -> evaluations.findFirstByDecisionId(d.getId()).orElse(null));
            double score = AutoDecisionQaSampler.score(d.getId());
            boolean inSet = outcomes.contains(outcome);
            boolean sampled = inSet && AutoDecisionQaSampler.sampled(d.getId(), rate);
            String basis = !inSet
                    ? "not sampled: " + outcome + " is not in the pack's qaSampleOutcomes (" + String.join(", ", outcomes) + ")"
                    : String.format(Locale.ROOT, "%s: score %.6f %s qaSampleRate %.4f of %s v%d (SHA-256 of the decision id)",
                    sampled ? "sampled" : "not sampled", score, sampled ? "<" : ">=", rate, d.getDecidedByPolicy(),
                    d.getPolicyPackVersion());
            AutoDecisionQaReview saved = tx.execute(s -> {
                if (keyedLock != null) keyedLock.lock("auto-decision-qa", String.valueOf(d.getId()));
                AutoDecisionQaReview again = reviews.findByDecisionId(d.getId()).orElse(null);
                if (again != null) return again;
                AutoDecisionQaReview r = new AutoDecisionQaReview();
                r.setDecisionId(d.getId());
                r.setApplicationReference(d.getApplicationReference());
                r.setPackCode(d.getDecidedByPolicy());
                r.setPackVersion(d.getPolicyPackVersion());
                r.setSchemeCode(eval == null ? null : eval.getSchemeCode());
                r.setOutcome(outcome);
                r.setSampleScore(score);
                r.setSampleRate(rate);
                r.setSampled(sampled);
                r.setSampleBasis(basis);
                r.setStatus(sampled ? "OPEN" : "NOT_SAMPLED");
                r.setDecidedAt(d.getDecidedAt());
                r.setTaskDedupeKey(sampled ? dedupe(d.getId()) : null);
                r.setTaskOpened(false);
                AutoDecisionQaReview row = reviews.save(r);
                Map<String, Object> detail = new LinkedHashMap<>();
                detail.put("qaReviewId", row.getId());
                detail.put("decisionId", d.getId());
                detail.put("sampled", sampled);
                detail.put("sampleScore", score);
                detail.put("sampleRate", rate);
                detail.put("packCode", d.getDecidedByPolicy());
                detail.put("packVersion", d.getPolicyPackVersion());
                detail.put("scheme", row.getSchemeCode());
                detail.put("deterministic", true);
                audit.system(PRINCIPAL, sampled ? "AUTO_DECISION_QA_SAMPLED" : "AUTO_DECISION_QA_NOT_SAMPLED",
                        SUBJECT_TYPE, d.getApplicationReference(), "Automated decision #" + d.getId() + " " + basis, detail);
                return row;
            });
            if (saved != null && saved.isSampled() && !saved.isTaskOpened()) openTask(saved);
            return saved;
        } catch (RuntimeException e) {
            log.warn("QA sampling of automated decision {} deferred to the sweep ({})", d.getId(), e.getMessage());
            return null;
        }
    }

    /** The sweep: considers every AUTOMATED decision not yet considered and re-opens any WorkItem that failed. */
    public Map<String, Object> sweep() {
        int considered = 0;
        int deferred = 0;
        List<CreditDecision> automated = tx.execute(s -> decisionReads.findByDecisionModeOrderByIdAsc(AutoDecisionService.MODE_AUTOMATED));
        for (CreditDecision d : automated == null ? List.<CreditDecision>of() : automated) {
            boolean known = Boolean.TRUE.equals(tx.execute(s -> reviews.findByDecisionId(d.getId()).isPresent()));
            if (known) continue;
            if (consider(d) != null) considered++;
            else deferred++;
        }
        int reopened = 0;
        List<AutoDecisionQaReview> missing = tx.execute(s -> reviews.findBySampledTrueAndTaskOpenedFalseOrderByIdAsc());
        for (AutoDecisionQaReview r : missing == null ? List.<AutoDecisionQaReview>of() : missing) {
            if (!"OPEN".equals(r.getStatus())) continue;
            if (openTask(r)) reopened++;
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("newlyConsidered", considered);
        out.put("deferred", deferred);
        out.put("tasksOpened", reopened);
        return out;
    }

    private boolean openTask(AutoDecisionQaReview snapshot) {
        // Re-read: a review may have completed since the caller's snapshot; a reviewed sample gets no new task.
        AutoDecisionQaReview r = tx.execute(s -> reviews.findById(snapshot.getId()).orElse(null));
        if (r == null || !"OPEN".equals(r.getStatus())) return false;
        TaskClient client = tasks.getIfAvailable();
        String err;
        if (client == null) {
            err = "the workflow task client is not configured";
        } else {
            Map<String, Object> payload = new LinkedHashMap<>();
            payload.put("qaReviewId", r.getId());
            payload.put("decisionId", r.getDecisionId());
            payload.put("applicationReference", r.getApplicationReference());
            payload.put("packCode", r.getPackCode());
            payload.put("packVersion", r.getPackVersion());
            payload.put("schemeCode", r.getSchemeCode());
            payload.put("outcome", r.getOutcome());
            payload.put("headline", "QA review: automated " + r.getOutcome() + " on " + r.getApplicationReference());
            // slaHours null: the governed ASSIGNMENT_POOL auto-decision-qa.queue slaHours applies (WorkItemService
            // takes a request's own value over the pool's, so a code constant here would shadow the governed one).
            err = client.tryCreateTask(SUBJECT_TYPE, r.getApplicationReference(), TASK_TYPE, QUEUE, null,
                    r.getTaskDedupeKey(), null, PRINCIPAL, payload);
        }
        final String error = err;
        tx.executeWithoutResult(s -> {
          // The same key review() takes, FIRST: the review's verdict and this flag are written to one row, so the two
          // transactions serialise and this one reads the committed verdict (an all-columns save from a row read before
          // a concurrent review committed would put the verdict back to OPEN).
          if (keyedLock != null) keyedLock.lock("auto-decision-qa-review", String.valueOf(r.getId()));
          reviews.findById(r.getId()).ifPresent(row -> {
            row.setTaskOpened(error == null);
            row.setTaskError(error == null ? null : clip(error, 1000));
            reviews.save(row);
            if (error == null && !"OPEN".equals(row.getStatus()) && client != null) {
                // The review landed while the task was being created (its own close found no task): close it now, in
                // the reviewer's name, so no orphan stays in the QA pool.
                client.closeMirrorAfterCommit(TaskClient.MirrorClose.of(SUBJECT_TYPE, row.getApplicationReference(),
                        TASK_TYPE, row.getTaskDedupeKey(), row.getReviewedBy(), "FLAGGED".equals(row.getStatus())
                                ? "AUTO_DECISION_QA_FLAGGED" : "AUTO_DECISION_QA_CONFIRMED", row.getReviewReason()));
            }
            if (error != null) {
                audit.engine("AUTO_DECISION_QA_TASK_FAILED", SUBJECT_TYPE, row.getApplicationReference(),
                        "The QA review work item for automated decision #" + row.getDecisionId()
                                + " could not be opened; retried by the next sweep: " + error,
                        Map.of("qaReviewId", row.getId(), "dedupeKey", String.valueOf(row.getTaskDedupeKey())));
            }
          });
        });
        return error == null;
    }

    // ================================================================ the human gate

    /** CONFIRM or FLAG an OPEN sample, with a reason (a credit officer; never a signer of the pack that decided). */
    public AutoDecisionQaReview review(Long id, String actor, String verdict, String reason) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor (a named reviewer) is required");
        String who = actor.strip();
        String v = verdict == null ? "" : verdict.trim().toUpperCase(Locale.ROOT);
        if (!v.equals("CONFIRM") && !v.equals("FLAG")) throw ApiException.badRequest("verdict must be CONFIRM or FLAG");
        PrincipalKind kind = directory.principalKind(who);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("'" + who + "' is " + (kind == null ? "an unresolved" : "a " + kind)
                    + " principal: a QA review of an automated decision is a person's act");
        }
        directory.require(who, ProtectedAction.AUTO_DECISION_QA_REVIEW);
        if (reason == null || reason.trim().length() < 10) {
            throw ApiException.badRequest("A QA " + (v.equals("FLAG") ? "flag" : "confirmation") + " needs a reason (at least 10 characters)");
        }
        AutoDecisionQaReview done = tx.execute(s -> {
            if (keyedLock != null) keyedLock.lock("auto-decision-qa-review", String.valueOf(id));
            AutoDecisionQaReview r = reviews.findById(id).orElseThrow(() -> ApiException.notFound("No QA review " + id));
            if (!"OPEN".equals(r.getStatus())) {
                throw ApiException.conflict("AUTO_DECISION_QA_NOT_OPEN: QA review " + id + " is " + r.getStatus()
                        + (r.isSampled() ? "" : " (the decision was not sampled)") + ", so it cannot be "
                        + (v.equals("FLAG") ? "flagged" : "confirmed"));
            }
            CreditDecision d = decisions.findById(r.getDecisionId()).orElse(null);
            List<String> signers = d == null || d.getAuthorisedBy() == null ? List.of()
                    : Arrays.stream(d.getAuthorisedBy().split(",")).map(String::strip).filter(x -> !x.isEmpty()).toList();
            if (signers.stream().anyMatch(x -> ActorIdentity.same(x, who))) {
                throw ApiException.forbiddenAutonomy(who + " signed the policy that made automated decision #"
                        + r.getDecisionId() + " (" + r.getPackCode() + " v" + r.getPackVersion() + "); its QA review"
                        + " is someone else's");
            }
            r.setStatus(v.equals("FLAG") ? "FLAGGED" : "CONFIRMED");
            r.setReviewedBy(who);
            r.setReviewedAt(Instant.now());
            r.setReviewReason(clip(reason.trim(), 2000));
            AutoDecisionQaReview saved = reviews.save(r);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("qaReviewId", saved.getId());
            detail.put("decisionId", saved.getDecisionId());
            detail.put("verdict", saved.getStatus());
            detail.put("reason", saved.getReviewReason());
            detail.put("packCode", saved.getPackCode());
            detail.put("packVersion", saved.getPackVersion());
            detail.put("scheme", saved.getSchemeCode());
            detail.put("movesNothing", true);
            audit.human(who, v.equals("FLAG") ? "AUTO_DECISION_QA_FLAGGED" : "AUTO_DECISION_QA_CONFIRMED", SUBJECT_TYPE,
                    saved.getApplicationReference(), "%s %s automated decision #%d: %s".formatted(who,
                            v.equals("FLAG") ? "flagged" : "confirmed", saved.getDecisionId(), saved.getReviewReason()), detail);
            TaskClient client = tasks.getIfAvailable();
            if (client != null && saved.getTaskDedupeKey() != null) {
                client.closeMirrorAfterCommit(TaskClient.MirrorClose.of(SUBJECT_TYPE, saved.getApplicationReference(),
                        TASK_TYPE, saved.getTaskDedupeKey(), who, saved.getStatus().equals("FLAGGED")
                                ? "AUTO_DECISION_QA_FLAGGED" : "AUTO_DECISION_QA_CONFIRMED", saved.getReviewReason()));
            }
            return saved;
        });
        return done;
    }

    // ================================================================ reads

    public List<AutoDecisionQaReview> queue(String status) {
        return tx.execute(s -> status == null || status.isBlank() ? reviews.findAllByOrderByIdAsc()
                : reviews.findByStatusOrderByIdAsc(status.trim().toUpperCase(Locale.ROOT)));
    }

    public List<AutoDecisionQaReview> forDeal(String reference) {
        return tx.execute(s -> reviews.findByApplicationReferenceOrderByIdDesc(reference));
    }

    public List<AutoDecisionQaReview> all() {
        return tx.execute(s -> reviews.findAllByOrderByIdAsc());
    }

    // ================================================================ internals

    @SuppressWarnings("unchecked")
    private Map<String, Object> pinnedPack(String code, int version) {
        try {
            Map<String, Object> p = config.get().uri(u -> u.path("/api/rulepacks/lookup").queryParam("code", code)
                    .queryParam("version", version).build()).retrieve().body(Map.class);
            if (p == null) throw new IllegalStateException("config-service answered no pack");
            return p;
        } catch (RuntimeException e) {
            throw new IllegalStateException(UpstreamErrors.reason("config-service", e) + " — the pinned policy " + code
                    + " v" + version + " cannot be read, so its QA sample rate is not known");
        }
    }

    static String dedupe(Long decisionId) {
        return "auto-qa:" + decisionId;
    }

    private static String clip(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }
}
