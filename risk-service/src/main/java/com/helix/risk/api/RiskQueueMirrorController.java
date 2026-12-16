package com.helix.risk.api;

import com.helix.common.web.ApiException;
import com.helix.risk.service.RiskQueueMirror;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Repair surface for risk-service's queue mirrors (queue-closes-on-domain-act):
 * {@code POST /api/queue-mirror/reconcile} closes the PRICING_EXCEPTION_APPROVAL rows of decided concessions
 * and the RATING_APPROVAL rows of applications whose latest rating is confirmed. Close-only; it never opens a
 * task and never touches a rating, a price or a concession.
 */
@RestController
@RequestMapping("/api/queue-mirror")
public class RiskQueueMirrorController {

    private final RiskQueueMirror queue;

    public RiskQueueMirrorController(RiskQueueMirror queue) {
        this.queue = queue;
    }

    @PostMapping("/reconcile")
    public Map<String, Object> reconcile(@RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to reconcile the queue mirrors");
        }
        return queue.reconcile(actor);
    }
}
