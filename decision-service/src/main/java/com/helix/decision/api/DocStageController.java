package com.helix.decision.api;

import com.helix.common.notify.NotificationTemplateResolver;
import com.helix.decision.dto.DocVersionDtos.StageTransitionRequest;
import com.helix.decision.entity.DocumentStageEvent;
import com.helix.decision.service.DocStageService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Per-stage e-mail templates (R9-G): read which {@code EMAIL_TEMPLATE} each lifecycle stage is
 * bound to, and record a stage transition that renders and sends it.
 *
 * <p>The bindings are DATA — a template declares its stages in its own master payload — so this
 * surface is a read-only projection plus one transition write. Administering a binding is the
 * ordinary maker-checker master edit on {@code EMAIL_TEMPLATE} in config-service.</p>
 */
@RestController
@RequestMapping("/api/doc-stages")
public class DocStageController {

    private final DocStageService stages;

    public DocStageController(DocStageService stages) {
        this.stages = stages;
    }

    /** The canonical lifecycle stages a deal can be notified at. */
    @GetMapping("/stages")
    public List<String> stages() {
        return DocStageService.STAGES;
    }

    /**
     * Every canonical stage with the template it resolves to for a jurisdiction. An unbound stage
     * is reported with {@code bindingSource = NONE} rather than hidden.
     */
    @GetMapping("/bindings")
    public List<DocStageService.StageBindingView> bindings(
            @RequestParam(required = false) String jurisdiction) {
        return stages.bindings(jurisdiction);
    }

    /** The raw stage declarations off the EMAIL_TEMPLATE master (including non-canonical names). */
    @GetMapping("/bindings/declared")
    public List<NotificationTemplateResolver.StageBinding> declaredBindings() {
        return stages.declaredBindings();
    }

    /**
     * Record a lifecycle-stage transition and fire the stage's bound notification. The stage
     * advance is the business fact and is persisted whether or not delivery succeeded.
     */
    @PostMapping("/applications/{reference}/transition")
    public DocumentStageEvent transition(
            @PathVariable String reference, @RequestBody StageTransitionRequest req,
            @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return stages.transition(reference, req == null ? null : req.stage(),
                req == null ? null : req.note(), actor);
    }

    /** Append-only stage history for a deal, newest first. */
    @GetMapping("/applications/{reference}")
    public List<DocumentStageEvent> history(@PathVariable String reference) {
        return stages.history(reference);
    }
}
