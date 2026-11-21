package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.notify.Notification;
import com.helix.common.notify.NotificationService;
import com.helix.common.notify.NotificationTemplateResolver;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.entity.DocumentStageEvent;
import com.helix.decision.repo.DocumentStageEventRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;

/**
 * Per-STAGE e-mail templates (R9-G): a lifecycle-stage transition on a deal renders and sends the
 * {@code EMAIL_TEMPLATE} bound to that stage, substituted from the SAME deterministic deal data the
 * document pre-population uses.
 *
 * <p><b>The binding is data, not code.</b> A template declares the stages it serves in its own
 * master payload ({@code stage: "SANCTIONED"} / {@code stages: [...]}), resolved by
 * {@link NotificationTemplateResolver#templateForStage}; failing that, a template whose recordKey
 * IS the stage name is accepted. Nothing bound at all is not an error — the transition still
 * stands and the notification degrades to the existing raw fallback body. No stage gets a branch in
 * this class.</p>
 *
 * <p><b>Substitution is exact.</b> Figures are taken from {@link DealDataPackService}'s field
 * ledger and rendered in lossless plain form, so the amount in the e-mail is the amount the source
 * of record holds — never a rounded or re-formatted restatement.</p>
 *
 * <p><b>Fail-soft.</b> The {@link DocumentStageEvent} is the business record of the transition and
 * is written regardless of delivery. The failure mode that actually happens in production — the
 * transport cannot deliver — never throws at all: {@code NotificationService} records it as a
 * {@code FAILED} outbox row, and the outcome is copied ONTO the stage event, so the stage advance
 * commits with the failure visible rather than lost. A pre-persistence failure (template
 * resolution, rendering, routing) is swallowed by {@link NotificationService#enqueueFailSoft} and
 * recorded as {@code NOT_ENQUEUED}. A persistence-layer failure is intentionally NOT swallowed —
 * per the JPA contract the {@code EntityManager} is unusable afterwards, so failing the whole
 * transaction is the only honest outcome (and {@code REQUIRES_NEW} would deadlock SQLite's
 * single-connection pool). The transport itself is untouched — the default remains {@code outbox}
 * (render-and-persist, no egress), so no existing outbox expectation moves.</p>
 */
@Service
public class DocStageService {

    /**
     * The canonical lifecycle stages a deal can be notified at — the credit spine, not a
     * per-jurisdiction list, so it is validated in code while WHICH template each stage uses stays
     * master-driven data.
     */
    public static final List<String> STAGES = List.of(
            "INITIATED", "SPREAD_CONFIRMED", "RATED", "PRICED", "ROUTED_FOR_APPROVAL",
            "SANCTIONED", "DOCUMENTED", "EXECUTED", "DISBURSED", "MONITORING", "CLOSED");

    private final DocumentStageEventRepository events;
    private final DealDataPackService dataPacks;
    private final NotificationService notifications;
    private final ObjectProvider<NotificationTemplateResolver> resolver;
    private final AuditService audit;

    public DocStageService(DocumentStageEventRepository events, DealDataPackService dataPacks,
                           NotificationService notifications,
                           ObjectProvider<NotificationTemplateResolver> resolver,
                           AuditService audit) {
        this.events = events;
        this.dataPacks = dataPacks;
        this.notifications = notifications;
        this.resolver = resolver;
        this.audit = audit;
    }

    /** One resolved stage row for the administration screen (bound or deliberately unbound). */
    public record StageBindingView(String stage, String templateKey, String jurisdiction,
                                   String bindingSource, String subject) {
    }

    // ------------------------------------------------------------------ bindings (admin read)

    /**
     * Every canonical stage with the template it currently resolves to, for the given jurisdiction.
     * Read-only projection of the {@code EMAIL_TEMPLATE} master — an unbound stage is reported as
     * {@code bindingSource = NONE} rather than hidden, so a gap in the configuration is visible.
     */
    public List<StageBindingView> bindings(String jurisdiction) {
        List<StageBindingView> out = new ArrayList<>();
        for (String stage : STAGES) {
            Resolved r = resolve(stage, jurisdiction);
            out.add(new StageBindingView(stage, r.templateKey(), r.jurisdiction(), r.source(), r.subject()));
        }
        return out;
    }

    /** The raw declared bindings straight off the master (may include non-canonical stage names). */
    public List<NotificationTemplateResolver.StageBinding> declaredBindings() {
        NotificationTemplateResolver r = resolver.getIfAvailable();
        return r == null ? List.of() : r.stageBindings();
    }

    // ------------------------------------------------------------------ transition

    /**
     * Records a lifecycle-stage transition on a deal and fires the stage's bound notification.
     *
     * @param stage one of {@link #STAGES}; anything else is a 400 (a typo must not silently
     *              produce an un-notified stage)
     */
    @Transactional
    public DocumentStageEvent transition(String reference, String stage, String note, String actor) {
        if (stage == null || stage.isBlank()) throw ApiException.badRequest("stage is required");
        String s = stage.strip().toUpperCase(Locale.ROOT);
        if (!STAGES.contains(s)) {
            throw ApiException.badRequest("Unknown lifecycle stage '" + stage + "' — valid stages: " + HumanText.list(STAGES));
        }
        // Deterministic substitution data. envelope() is authoritative for the deal, so an unknown
        // reference fails here rather than notifying about a deal that does not exist.
        DealDataPackService.DataPack pack = dataPacks.build(reference);
        String jurisdiction = str(pack.fields().get("obligor.jurisdiction"));
        Resolved binding = resolve(s, jurisdiction);
        String previous = events.findFirstByApplicationReferenceOrderByIdDesc(reference)
                .map(DocumentStageEvent::getStage).orElse(null);

        Map<String, Object> vars = renderVars(reference, s, previous, note, actor, pack);
        String eventType = "STAGE_" + s;
        // A null templateKey would NPE the resolver's key match, so an unbound stage passes the
        // eventType through: it resolves to nothing and the existing raw-fallback body applies.
        String templateKey = binding.templateKey() == null ? eventType : binding.templateKey();
        // Dedupe PER TRANSITION, not per (deal, stage). A stage is legitimately re-enterable — a
        // re-issued document, a retry after a delivery failure — and NotificationService is
        // idempotent on (eventType, subjectRef, dedupeKey), so a key of just "<ref>|<stage>" would
        // make every later transition into that stage silently reuse the FIRST notification: no new
        // render, no redelivery after a failure, and a fresh stage event stamped with the stale
        // row's id/status/subject. The attempt suffix mirrors the reminder sweep's "#r<N>".
        int attempt = (int) events.countByApplicationReferenceAndStage(reference, s) + 1;
        String dedupeKey = reference + "|" + s + "#" + attempt;

        DocumentStageEvent ev = new DocumentStageEvent();
        ev.setApplicationReference(reference);
        ev.setStage(s);
        ev.setPreviousStage(previous);
        ev.setTemplateKey(binding.templateKey());
        ev.setBindingSource(binding.source());
        ev.setNote(trim(note, 600));
        ev.setVars(vars);
        ev.setActor(actor == null ? "system" : actor);

        Optional<Notification> sent = notifications.enqueueFailSoft(
                new NotificationService.Enqueue(eventType, templateKey, "Application", reference,
                        dedupeKey, jurisdiction, vars, null),
                actor);
        if (sent.isPresent()) {
            Notification n = sent.get();
            ev.setNotificationId(n.getId());
            ev.setNotificationStatus(n.getStatus());
            ev.setNotificationTransport(n.getTransport());
            ev.setRenderedSubject(trim(n.getRenderedSubject(), 500));
            ev.setFailureReason(trim(n.getFailureReason(), 500));
        } else {
            // The enqueue threw BEFORE touching the database (template resolution, rendering,
            // routing) and was swallowed — the stage advance still stands and is recorded as
            // un-notified. A failure at the persistence layer is deliberately NOT swallowed here:
            // see enqueueFailSoft's contract — a poisoned EntityManager must fail the whole
            // transaction rather than commit a business row through a broken session.
            ev.setNotificationStatus("NOT_ENQUEUED");
            ev.setFailureReason("notification could not be rendered/routed; stage transition recorded regardless");
        }
        DocumentStageEvent saved = events.save(ev);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("stage", s);
        detail.put("previousStage", previous);
        detail.put("templateKey", binding.templateKey());
        detail.put("bindingSource", binding.source());
        detail.put("notificationId", saved.getNotificationId());
        detail.put("notificationStatus", saved.getNotificationStatus());
        audit.human(actor == null ? "system" : actor, "DOC_STAGE_TRANSITION", "Application", reference,
                "Deal moved to stage %s%s — notification %s via template %s".formatted(
                        s, previous == null ? "" : " (from " + previous + ")",
                        String.valueOf(saved.getNotificationStatus()),
                        binding.templateKey() == null ? "(unbound)" : binding.templateKey()),
                detail);
        return saved;
    }

    @Transactional(readOnly = true)
    public List<DocumentStageEvent> history(String reference) {
        return events.findByApplicationReferenceOrderByIdDesc(reference);
    }

    // ------------------------------------------------------------------ helpers

    private record Resolved(String templateKey, String jurisdiction, String source, String subject) {
    }

    /**
     * Stage → template: a payload-declared binding first ({@code STAGE_BINDING}), then a template
     * whose recordKey is the stage itself ({@code STAGE_KEY}), then nothing ({@code NONE}).
     */
    private Resolved resolve(String stage, String jurisdiction) {
        NotificationTemplateResolver r = resolver.getIfAvailable();
        if (r == null) return new Resolved(null, null, "NONE", null);
        Optional<NotificationTemplateResolver.StageBinding> bound = r.templateForStage(stage, jurisdiction);
        if (bound.isPresent()) {
            NotificationTemplateResolver.StageBinding b = bound.get();
            return new Resolved(b.templateKey(), b.jurisdiction(), "STAGE_BINDING", b.subject());
        }
        Optional<NotificationTemplateResolver.Template> byKey = r.template(stage, jurisdiction);
        if (byKey.isPresent()) {
            return new Resolved(stage, jurisdiction, "STAGE_KEY", byKey.get().subject());
        }
        return new Resolved(null, null, "NONE", null);
    }

    /**
     * The substitution variables. Figures come from the pre-population field ledger and are
     * rendered LOSSLESS-plain (never exponent form, never rounded), so what a recipient reads is
     * what the source of record holds.
     */
    private Map<String, Object> renderVars(String reference, String stage, String previousStage,
                                           String note, String actor,
                                           DealDataPackService.DataPack pack) {
        Map<String, Object> f = pack.fields();
        Map<String, Object> vars = new LinkedHashMap<>();
        vars.put("reference", reference);
        vars.put("stage", stage);
        vars.put("previousStage", previousStage == null ? "" : previousStage);
        vars.put("borrower", str(f.get("obligor.name")));
        vars.put("jurisdiction", str(f.get("obligor.jurisdiction")));
        vars.put("segment", str(f.get("obligor.segment")));
        vars.put("currency", str(f.get("deal.currency")));
        vars.put("amount", plain(f.get("deal.sanctionedAmount")));
        vars.put("tenorMonths", plain(f.get("deal.tenorMonths")));
        vars.put("grade", str(f.get("rating.finalGrade")));
        vars.put("pd", plain(f.get("rating.pd")));
        vars.put("rate", plain(f.get("pricing.recommendedRate")));
        vars.put("raroc", plain(f.get("pricing.raroc")));
        vars.put("authority", str(f.get("approval.requiredAuthority")));
        vars.put("approver", str(f.get("approval.approver")));
        vars.put("outcome", str(f.get("approval.outcome")));
        vars.put("facilityCount", plain(f.get("deal.facilityCount")));
        vars.put("covenantCount", plain(f.get("covenant.count")));
        vars.put("actor", actor == null ? "system" : actor);
        vars.put("note", note == null ? "" : note);
        return vars;
    }

    private static String plain(Object v) {
        return v == null ? "" : DealDataPackService.Fmt.plain(v);
    }

    private static String str(Object v) {
        return v == null ? "" : String.valueOf(v);
    }

    private static String trim(String s, int max) {
        if (s == null) return null;
        return s.length() <= max ? s : s.substring(0, max);
    }
}
