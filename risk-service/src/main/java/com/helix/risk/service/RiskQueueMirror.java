package com.helix.risk.service;

import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditService;
import com.helix.common.workflow.TaskClient;
import com.helix.common.workflow.TaskClient.MirrorClose;
import com.helix.common.workflow.TaskClient.MirrorOutcome;
import com.helix.risk.entity.PricingException;
import com.helix.risk.entity.Rating;
import com.helix.risk.repo.PricingExceptionRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Reconciles risk-service's two queue mirrors with its own records (queue-closes-on-domain-act): a
 * concession that is APPROVED / REJECTED closes its {@code PRICING_EXCEPTION_APPROVAL} row ({@code PE:<id>}) —
 * nothing closed one before this fix, so every decided concession's row is still open — and an application
 * whose LATEST rating is confirmed closes its {@code RATING_APPROVAL} row ({@code RATING:<ref>}). Each close is
 * made by {@link TaskClient#closeMirror} as this service's SERVICE principal on behalf of whoever performed the
 * act (the last approver; for a rejection, the actor of its PRICING_EXCEPTION_REJECTED audit line; the
 * rating's confirmer). Close-only and idempotent; no rating, price or concession is read for anything but
 * its status. Must run outside a transaction (the HTTP calls never hold the single SQLite connection).
 */
@Component
public class RiskQueueMirror {

    private final ObjectProvider<TaskClient> tasks;
    private final PricingExceptionRepository exceptions;
    private final RatingRepository ratings;
    private final AuditService audit;

    public RiskQueueMirror(ObjectProvider<TaskClient> tasks, PricingExceptionRepository exceptions,
                           RatingRepository ratings, AuditService audit) {
        this.tasks = tasks;
        this.exceptions = exceptions;
        this.ratings = ratings;
        this.audit = audit;
    }

    public Map<String, Object> reconcile(String requestedBy) {
        Map<String, Object> report = new LinkedHashMap<>();
        TaskClient client = tasks.getIfAvailable();
        if (client == null) {
            report.put("skipped", "workflow-service is not configured for this service (no TaskClient)");
            return report;
        }
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            report.put("skipped", "called inside a DB transaction (wiring bug) — nothing reconciled");
            return report;
        }
        List<MirrorClose> closes = new ArrayList<>();
        for (PricingException pe : exceptions.findByStatusInOrderByIdDesc(List.of("APPROVED", "REJECTED"))) {
            if (pe.getRequiredLevels() <= 0) continue;   // auto-approved: no approval row was ever opened
            String by = "REJECTED".equals(pe.getStatus())
                    ? auditActor("PricingException", String.valueOf(pe.getId()), "PRICING_EXCEPTION_REJECTED")
                    : !blank(pe.getApproverL2()) ? pe.getApproverL2() : pe.getApproverL1();
            closes.add(MirrorClose.of("PricingException", pe.getApplicationReference(), "PRICING_EXCEPTION_APPROVAL",
                    "PE:" + pe.getId(), blank(by) ? "unrecorded" : by, "PRICING_EXCEPTION_" + pe.getStatus(),
                    "Concession #" + pe.getId() + " " + pe.getStatus()));
        }
        Map<String, Rating> latest = new LinkedHashMap<>();
        for (Rating r : ratings.findAll()) {
            if (r.getApplicationReference() == null) continue;
            latest.merge(r.getApplicationReference(), r, RiskQueueMirror::newer);
        }
        for (Rating r : latest.values()) {
            if (!r.isConfirmed()) continue;   // the latest rating still awaits approval: its row is live work
            closes.add(MirrorClose.of("Rating", r.getApplicationReference(), "RATING_APPROVAL",
                    "RATING:" + r.getApplicationReference(), blank(r.getConfirmedBy()) ? "unrecorded" : r.getConfirmedBy(),
                    "RATING_CONFIRMED", "Score " + r.getFinalGrade() + " confirmed"));
        }

        Map<String, Integer> byOutcome = new LinkedHashMap<>();
        List<Map<String, Object>> failures = new ArrayList<>();
        int rowsClosed = 0;
        for (MirrorClose mc : closes) {
            MirrorOutcome o = client.closeMirror(mc);
            byOutcome.merge(o.outcome(), 1, Integer::sum);
            rowsClosed += o.closedTaskRefs().size();
            if (o.failed()) {
                Map<String, Object> f = new LinkedHashMap<>();
                f.put("dedupeKey", mc.dedupeKey());
                f.put("subjectRef", mc.subjectRef());
                f.put("outcome", o.outcome());
                f.put("httpStatus", o.httpStatus());
                f.put("message", o.message());
                failures.add(f);
            }
        }
        report.put("examined", closes.size());
        report.put("rowsClosed", rowsClosed);
        report.put("byOutcome", byOutcome);
        report.put("failures", failures);
        report.put("requestedBy", requestedBy);
        Map<String, Object> detail = new LinkedHashMap<>(report);
        detail.remove("failures");
        detail.put("failureCount", failures.size());
        audit.engine("QUEUE_MIRROR_RECONCILED", TaskClient.MIRROR_SUBJECT, "risk-service",
                "Queue mirrors reconciled against decided concessions and confirmed ratings: %d examined, %d row(s) closed, %d failure(s); requested by %s"
                        .formatted(closes.size(), rowsClosed, failures.size(), requestedBy),
                detail);
        return report;
    }

    private String auditActor(String subjectType, String subjectId, String eventType) {
        try {
            return audit.forSubject(subjectType, subjectId).stream()
                    .filter(e -> eventType.equals(e.getEventType()))
                    .max(Comparator.comparing(AuditEvent::getId))
                    .map(AuditEvent::getActor).orElse(null);
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static Rating newer(Rating a, Rating b) {
        if (a.getCreatedAt() != null && b.getCreatedAt() != null && !a.getCreatedAt().equals(b.getCreatedAt())) {
            return a.getCreatedAt().isAfter(b.getCreatedAt()) ? a : b;
        }
        return a.getId() >= b.getId() ? a : b;
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }
}
