package com.helix.decision.api;

import com.helix.decision.service.LifecycleNotifier;
import com.helix.decision.service.LifecycleOutbox;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * The lifecycle callbacks decision-service SERVES (LIFECYCLE-PLAN §4.3), and its emitters' OUTBOX (§12.2). Not
 * transactional: the handlers re-read origination / post to the owners over HTTP, so they must never hold the single
 * SQLite connection.
 * <ul>
 *   <li>{@code GET /api/decisions/lifecycle/outbox[?ref=&status=]} — the outbox rows (read-only).</li>
 *   <li>{@code POST /api/decisions/lifecycle/outbox/sweep} — run the retry sweep now: a SERVICE principal, or a named
 *       operator holding {@code helix.decision.lifecycle-outbox.sweep-roles} (default CREDIT_OPS); stamped on the
 *       trail under that name.</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/decisions")
public class DecisionLifecycleController {

    private final LifecycleNotifier lifecycle;
    private final LifecycleOutbox outbox;

    public DecisionLifecycleController(LifecycleNotifier lifecycle, LifecycleOutbox outbox) {
        this.lifecycle = lifecycle;
        this.outbox = outbox;
    }

    /** The lifecycle outbox rows, optionally of one application and / or one status. Read-only. */
    @GetMapping("/lifecycle/outbox")
    public List<Map<String, Object>> outbox(@RequestParam(value = "ref", required = false) String ref,
                                            @RequestParam(value = "status", required = false) String status) {
        return outbox.list(ref, status);
    }

    /** Runs the outbox retry sweep now (every DUE PENDING row once). The body is ignored. */
    @PostMapping("/lifecycle/outbox/sweep")
    public Map<String, Object> sweep(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return outbox.sweepNow(actor);
    }

    /**
     * SERVICE-only ({@code system.origination-service}): origination reports THAT {@code reference} was
     * withdrawn. This service re-reads the status (409 {@code APPLICATION_NOT_WITHDRAWN} unless it is
     * WITHDRAWN; 502 when unreadable) and closes the open {@code DEC:<id>} approval row WITHDRAWN. The decision
     * row is unchanged. Idempotent ({@code ALREADY_CLOSED}). The body is ignored.
     */
    @PostMapping("/{reference}/lifecycle/withdrawn")
    public Map<String, Object> withdrawn(@PathVariable String reference,
                                         @RequestHeader(value = "X-Actor", required = false) String actor,
                                         @RequestBody(required = false) Map<String, Object> body) {
        return lifecycle.withdrawn(reference, actor, body);
    }
}
