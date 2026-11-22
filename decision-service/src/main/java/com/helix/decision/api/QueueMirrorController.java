package com.helix.decision.api;

import com.helix.common.web.ApiException;
import com.helix.decision.service.DecisionQueueMirror;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Repair surface for the approval / CAD / deviation / noting queue mirrors (queue-closes-on-domain-act).
 * {@code POST /api/queue-mirror/reconcile} closes every mirror row whose domain act has already happened
 * according to this service's own records — the rows a swallowed 403 left ASSIGNED beside DECIDED decisions
 * and released CAD cases. It closes only; it never opens a task and never touches a decision, a case or a
 * figure. Runs outside a transaction (the mirror refuses to hold the SQLite connection across HTTP).
 */
@RestController
@RequestMapping("/api/queue-mirror")
public class QueueMirrorController {

    private final DecisionQueueMirror queue;

    public QueueMirrorController(DecisionQueueMirror queue) {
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
