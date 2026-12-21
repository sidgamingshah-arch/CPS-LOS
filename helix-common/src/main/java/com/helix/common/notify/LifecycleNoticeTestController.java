package com.helix.common.notify;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * TEST-ONLY: arms N simulated ENQUEUE failures for the lifecycle notices of one subject, so an e2e can prove a failed
 * enqueue is recorded and retried (never swallowed, never rolling back the act). Exists only with
 * {@code helix.notify.test-enqueue-enabled=true} (default false; scripts/run-all.sh enables it for the local stack),
 * exactly like {@link NotificationFaultSimulationController}. The arm is subject-scoped and always required.
 */
@RestController
@ConditionalOnProperty(name = "helix.notify.test-enqueue-enabled", havingValue = "true")
public class LifecycleNoticeTestController {

    private final LifecycleNoticeService notices;

    public LifecycleNoticeTestController(LifecycleNoticeService notices) {
        this.notices = notices;
    }

    public record Arm(String subjectRef, Integer times) {
    }

    @PostMapping("/api/notifications/_simulate-lifecycle-enqueue-failure")
    public Map<String, Object> arm(@RequestBody Arm req) {
        notices.armEnqueueFailure(req == null ? null : req.subjectRef(), req == null || req.times() == null ? 1
                : req.times());
        return notices.armedState();
    }

    @GetMapping("/api/notifications/_simulate-lifecycle-enqueue-failure")
    public Map<String, Object> state() {
        return notices.armedState();
    }
}
