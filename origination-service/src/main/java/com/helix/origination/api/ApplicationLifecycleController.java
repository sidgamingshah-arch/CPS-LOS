package com.helix.origination.api;

import com.helix.origination.dto.LifecycleDtos.LifecycleResult;
import com.helix.origination.dto.LifecycleDtos.LifecycleVerdict;
import com.helix.origination.dto.LifecycleDtos.ReconcileReport;
import com.helix.origination.service.ApplicationLifecycleService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The application lifecycle (LIFECYCLE-PLAN §3): the status is DERIVED from decision-service's decision of
 * record, never typed by a caller.
 *
 * <ul>
 *   <li>{@code POST /api/applications/{ref}/lifecycle {event: ROUTED|DECIDED, decisionId}} — SERVICE-only
 *       ({@code system.decision-service}); every other body key is ignored and echoed in {@code ignoredFields}.
 *       403 for any other caller; 502 when the history cannot be re-read; 409 {@code LIFECYCLE_EVENT_MISMATCH}
 *       when the event / decisionId does not fit the decision of record; 409 for an illegal move.</li>
 *   <li>{@code GET /api/applications/{ref}/lifecycle} — the stored status beside the derived one. Read-only.</li>
 *   <li>{@code POST /api/applications/lifecycle/reconcile[?ref=]} — the same derivation over every application;
 *       400 {@code RECONCILE_DERIVES_STATUS} when steered; drift reported, never invented. With
 *       {@code helix.origination.lifecycle.reconcile-roles} set, the caller must hold one of them (403).</li>
 *   <li>{@code GET /api/applications/lifecycle/outbox[?ref=&status=]} — the WITHDRAWN emitters' outbox rows.
 *       Read-only.</li>
 *   <li>{@code POST /api/applications/lifecycle/outbox/sweep} — run the retry sweep now (a SERVICE principal or an
 *       operator holding {@code helix.origination.lifecycle-outbox.sweep-roles}, default CREDIT_OPS).</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/applications")
public class ApplicationLifecycleController {

    private final ApplicationLifecycleService lifecycle;
    private final Set<String> sweepRoles;

    public ApplicationLifecycleController(ApplicationLifecycleService lifecycle,
                                          @org.springframework.beans.factory.annotation.Value(
                                                  "${helix.origination.lifecycle-outbox.sweep-roles:CREDIT_OPS}")
                                          String sweepRoles) {
        this.lifecycle = lifecycle;
        Set<String> r = new LinkedHashSet<>();
        for (String s : (sweepRoles == null ? "" : sweepRoles).split(",")) {
            if (!s.isBlank()) r.add(s.strip().toUpperCase(Locale.ROOT));
        }
        this.sweepRoles = Set.copyOf(r);
    }

    @GetMapping("/lifecycle/outbox")
    public List<Map<String, Object>> outbox(@RequestParam(value = "ref", required = false) String ref,
                                            @RequestParam(value = "status", required = false) String status) {
        return lifecycle.outboxRows(ref, status);
    }

    @PostMapping("/lifecycle/outbox/sweep")
    public Map<String, Object> sweep(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return lifecycle.sweepOutbox(actor, sweepRoles);
    }

    @PostMapping("/{reference}/lifecycle")
    public LifecycleResult post(@PathVariable String reference,
                                @RequestBody(required = false) Map<String, Object> body,
                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        return lifecycle.postEvent(reference, body, actor);
    }

    @GetMapping("/{reference}/lifecycle")
    public LifecycleVerdict verdict(@PathVariable String reference) {
        return lifecycle.verdict(reference);
    }

    @PostMapping("/lifecycle/reconcile")
    public ReconcileReport reconcile(@RequestParam(value = "ref", required = false) String ref,
                                     @RequestParam Map<String, String> query,
                                     @RequestBody(required = false) Map<String, Object> body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return lifecycle.reconcile(ref, query, body, actor);
    }
}
