package com.helix.common.notify;

import com.helix.common.web.ApiException;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The lifecycle notices this service owes (Theme J), on every service that includes helix-common.
 *
 * <ul>
 *   <li>{@code GET /api/notifications/lifecycle-notices[?subjectRef=&status=&eventType=]} — the rows: PENDING /
 *       ENQUEUED / FAILED, attempts, last error, the notification ids each one enqueued and the applicant leg's
 *       outcome. Read-only.</li>
 *   <li>{@code POST /api/notifications/lifecycle-notices/sweep} — retries every due PENDING notice now, through the
 *       same cluster lock as the scheduled sweep ({@code ran=false} when another holder had it). X-Actor is
 *       required (400): the operator is recorded on the result. Moves no figure or status of record.</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/notifications/lifecycle-notices")
public class LifecycleNoticeController {

    private final LifecycleNoticeService notices;
    private final org.springframework.beans.factory.ObjectProvider<com.helix.common.rbac.ActorDirectory> directory;

    public LifecycleNoticeController(LifecycleNoticeService notices,
                                     org.springframework.beans.factory.ObjectProvider<com.helix.common.rbac.ActorDirectory> directory) {
        this.notices = notices;
        this.directory = directory;
    }

    @GetMapping
    public List<Map<String, Object>> list(@RequestParam(required = false) String subjectRef,
                                          @RequestParam(required = false) String status,
                                          @RequestParam(required = false) String eventType) {
        return notices.list(subjectRef, status, eventType);
    }

    @PostMapping("/sweep")
    public Map<String, Object> sweep(@RequestHeader(value = "X-Actor", required = false) String actor) {
        String who = OperatorGate.requirePerson(directory, actor, "run a lifecycle-notice sweep");
        Map<String, Object> out = new LinkedHashMap<>(notices.sweepIfFree());
        out.put("requestedBy", who);
        return out;
    }
}
