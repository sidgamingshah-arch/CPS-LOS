package com.helix.decision.api;

import com.helix.decision.service.LifecycleNotifier;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * The lifecycle callbacks decision-service SERVES (LIFECYCLE-PLAN §4.3). Not transactional: the handler
 * re-reads origination over HTTP and closes the approval row through workflow-service, so it must never hold
 * the single SQLite connection.
 */
@RestController
@RequestMapping("/api/decisions")
public class DecisionLifecycleController {

    private final LifecycleNotifier lifecycle;

    public DecisionLifecycleController(LifecycleNotifier lifecycle) {
        this.lifecycle = lifecycle;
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
