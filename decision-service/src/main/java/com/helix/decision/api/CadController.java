package com.helix.decision.api;

import com.helix.decision.dto.CadDtos.CadCaseView;
import com.helix.decision.dto.CadDtos.DeviationDecisionRequest;
import com.helix.decision.dto.CadDtos.DocVerificationDecisionRequest;
import com.helix.decision.dto.CadDtos.InitiateCadRequest;
import com.helix.decision.dto.CadDtos.LimitReleaseRequest;
import com.helix.decision.dto.CadDtos.RaiseDeviationRequest;
import com.helix.decision.dto.CadDtos.UpdateItemRequest;
import com.helix.decision.dto.CadDtos.VerifyDocRequest;
import com.helix.decision.entity.CadCase;
import com.helix.decision.entity.CadDocVerification;
import com.helix.decision.entity.ChecklistItem;
import com.helix.decision.entity.Deviation;
import com.helix.decision.service.CadDocAiService;
import com.helix.decision.service.CadService;
import com.helix.decision.service.LifecycleNotifier;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/** Credit Administration (CAD) — checklist, deviations, limit release. */
@RestController
@RequestMapping("/api/cad")
public class CadController {

    private final CadService cad;
    private final CadDocAiService docAi;
    /** Mirrors case open / complete into cad.queue — after the service's transaction, fail-soft. */
    private final com.helix.decision.service.DecisionQueueMirror queue;
    /** Workflow evidence for CAD_COMPLETED / CAD_LIMIT_RELEASED — after the commit, fail-loud (LIFECYCLE-PLAN §4.1). */
    private final LifecycleNotifier lifecycle;

    public CadController(CadService cad, CadDocAiService docAi, com.helix.decision.service.DecisionQueueMirror queue,
                         LifecycleNotifier lifecycle) {
        this.lifecycle = lifecycle;
        this.cad = cad;
        this.docAi = docAi;
        this.queue = queue;
    }

    @PostMapping("/cases")
    public CadCaseView initiate(@Valid @RequestBody InitiateCadRequest req,
                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        CadCaseView v = cad.initiate(req, actor);
        // The case is persisted (CadService.initiate's short transaction has committed): now the queue item.
        if (v != null && v.cadCase() instanceof CadCase c) {
            queue.onCadOpened(c.getId(), c.getApplicationRef(), c.getChecklistKey(),
                    v.items() == null ? 0 : v.items().size(), actor);
        }
        return v;
    }

    /**
     * CAD cases: book-wide (optionally by {@code status}), or — with {@code applicationRef} — only that
     * deal's cases, oldest first. Without {@code applicationRef} the answer is byte-identical to before.
     */
    @GetMapping("/cases")
    public List<CadCase> inbox(@RequestParam(required = false) String status,
                               @RequestParam(required = false) String applicationRef) {
        return cad.inbox(status, applicationRef);
    }

    @GetMapping("/cases/{id}")
    public CadCaseView view(@PathVariable Long id) {
        return cad.view(id);
    }

    @PostMapping("/items/{itemId}")
    public ChecklistItem updateItem(@PathVariable Long itemId, @Valid @RequestBody UpdateItemRequest req,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        return cad.updateItem(itemId, req.status(), req.docRef(), req.comment(), actor);
    }

    @PostMapping("/items/{itemId}/deviation")
    public Deviation raiseDeviation(@PathVariable Long itemId, @Valid @RequestBody RaiseDeviationRequest req,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        return cad.raiseDeviation(itemId, req, actor);
    }

    @PostMapping("/deviations/{devId}/decision")
    public Deviation decideDeviation(@PathVariable Long devId, @Valid @RequestBody DeviationDecisionRequest req,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return cad.decideDeviation(devId, req.approve(), req.comment(), actor);
    }

    @PostMapping("/cases/{id}/complete")
    public CadCaseView complete(@PathVariable Long id,
                                @RequestHeader(value = "X-Actor", required = false) String actor,
                                HttpServletResponse response) {
        CadCaseView v = cad.complete(id, actor);
        // complete()'s transaction has committed: the cad.queue row closes as this service, on behalf of
        // the checker (who is never the cad.queue maker the pool assigned it to).
        queue.onCadClosed(id, applicationRefOf(v), "CAD_COMPLETED", actor);
        if (hasStatus(v, "COMPLETED")) {
            DecisionController.lifecycleHeader(response, lifecycle.onCad(id, applicationRefOf(v), "CAD_COMPLETED"));
        }
        return v;
    }

    @PostMapping("/cases/{id}/limit-release")
    public CadCaseView limitRelease(@PathVariable Long id, @Valid @RequestBody LimitReleaseRequest req,
                                    @RequestHeader(value = "X-Actor", required = false) String actor,
                                    HttpServletResponse response) {
        CadCaseView v = cad.limitRelease(id, req, actor);
        // Idempotent backstop: a LIMIT_RELEASED case must never leave its documentation row open.
        queue.onCadClosed(id, applicationRefOf(v), "CAD_LIMIT_RELEASED", actor);
        if (hasStatus(v, "LIMIT_RELEASED")) {
            DecisionController.lifecycleHeader(response,
                    lifecycle.onCad(id, applicationRefOf(v), "CAD_LIMIT_RELEASED"));
        }
        return v;
    }

    private static String applicationRefOf(CadCaseView v) {
        return v != null && v.cadCase() instanceof CadCase c ? c.getApplicationRef() : null;
    }

    /** The act is evidenced only when the case actually reached it (the service committed that status). */
    private static boolean hasStatus(CadCaseView v, String status) {
        return v != null && v.cadCase() instanceof CadCase c && status.equals(c.getStatus());
    }

    // ---- CAD document-AI (advisory signature + title/property-doc verification) ----

    /**
     * Advisory AI verification of a checklist item's supporting document. Produces a
     * {@link CadDocVerification} finding (DRAFT, advisory) — it NEVER moves the checklist
     * item to COMPLIED; a human still sets the item status.
     */
    @PostMapping("/cases/{caseId}/items/{itemId}/verify-doc")
    public CadDocVerification verifyDoc(@PathVariable Long caseId, @PathVariable Long itemId,
                                        @RequestBody(required = false) VerifyDocRequest req,
                                        @RequestHeader(value = "X-Actor", defaultValue = "cad.officer") String actor) {
        return docAi.verifyDoc(caseId, itemId, req, actor);
    }

    @GetMapping("/cases/{caseId}/doc-verifications")
    public List<CadDocVerification> docVerifications(@PathVariable Long caseId) {
        return docAi.listForCase(caseId);
    }

    @GetMapping("/doc-verifications/{id}")
    public CadDocVerification docVerification(@PathVariable Long id) {
        return docAi.get(id);
    }

    @PostMapping("/doc-verifications/{id}/accept")
    public CadDocVerification acceptDocVerification(@PathVariable Long id,
                                                    @RequestBody(required = false) DocVerificationDecisionRequest req,
                                                    @RequestHeader(value = "X-Actor", defaultValue = "cad.officer") String actor) {
        return docAi.decide(id, true, req == null ? null : req.note(), actor);
    }

    @PostMapping("/doc-verifications/{id}/reject")
    public CadDocVerification rejectDocVerification(@PathVariable Long id,
                                                    @RequestBody(required = false) DocVerificationDecisionRequest req,
                                                    @RequestHeader(value = "X-Actor", defaultValue = "cad.officer") String actor) {
        return docAi.decide(id, false, req == null ? null : req.note(), actor);
    }
}
