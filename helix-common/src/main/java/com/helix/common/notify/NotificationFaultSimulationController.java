package com.helix.common.notify;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * TEST-ONLY hook that arms a ONE-SHOT, SUBJECT-SCOPED notification-transport failure, so an e2e can
 * prove the fail-soft contract (a delivery failure lands a {@code FAILED} outbox row and never rolls
 * back the business transaction) without taking a real SMTP host down. Mirrors
 * {@link com.helix.common.rbac.RbacOutageSimulationController}: the whole bean is gated by
 * {@code helix.notify.test-enqueue-enabled=true} and does NOT exist in a production run (the
 * property defaults false; {@code scripts/run-all.sh} enables it for the local/e2e stack).
 *
 * <p>Always pass {@code subjectRef}. Unscoped, the arm is consumed by whichever notification in the
 * service dispatches first — including the background sweeper's — which both flakes the test and
 * mislabels an unrelated business row. See {@link NotificationFaultInjector}.</p>
 */
@RestController
@ConditionalOnProperty(name = "helix.notify.test-enqueue-enabled", havingValue = "true")
public class NotificationFaultSimulationController {

    private final NotificationFaultInjector faults;

    public NotificationFaultSimulationController(NotificationFaultInjector faults) {
        this.faults = faults;
    }

    /**
     * {@code on=true} arms one dispatch failure; {@code on=false} disarms without consuming it.
     *
     * @param subjectRef the notification subject the arm targets (e.g. the deal reference). Strongly
     *                   recommended — an unscoped arm fires on the next dispatch of ANY subject.
     */
    public record SimulateRequest(Boolean on, String reason, String subjectRef) {
    }

    @PostMapping("/api/notifications/_simulate-transport-failure")
    public Map<String, Object> simulate(@RequestBody(required = false) SimulateRequest req) {
        boolean on = req == null || req.on() == null || req.on();
        if (on) {
            faults.armOnce(req == null ? null : req.reason(), req == null ? null : req.subjectRef());
        } else {
            faults.disarm();
        }
        return faults.state();
    }

    @GetMapping("/api/notifications/_simulate-transport-failure")
    public Map<String, Object> state() {
        return faults.state();
    }
}
