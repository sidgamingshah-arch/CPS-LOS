package com.helix.origination.api;

import com.helix.common.web.ApiException;
import com.helix.origination.service.IpNoteQueueMirror;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Repair surface for origination-service's queue mirror (queue-closes-on-domain-act), the same as
 * decision-service's and risk-service's: {@code POST /api/queue-mirror/reconcile} closes the
 * IP_NOTE_APPROVAL rows of IP notes that are already approved / converted / rejected / withdrawn. Close-only;
 * it never opens a task and never touches an IP note. A named X-Actor is required (403 otherwise).
 */
@RestController
@RequestMapping("/api/queue-mirror")
public class OriginationQueueMirrorController {

    private final IpNoteQueueMirror queue;

    public OriginationQueueMirrorController(IpNoteQueueMirror queue) {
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
