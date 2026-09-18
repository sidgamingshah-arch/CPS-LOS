package com.helix.common.notify;

import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Test-only transport fault injection, mirroring
 * {@link com.helix.common.rbac.ActorDirectory}'s {@code simulateOutage} switch. Disarmed by
 * default, so {@link NotificationTransportRouter#dispatch} is byte-identical to today on every
 * ordinary run.
 *
 * <p>It exists so the <b>fail-soft</b> contract can be proven rather than asserted: a notification
 * that cannot be delivered must land as a {@code FAILED} outbox row and leave the business
 * transaction that enqueued it fully intact. Without a way to make a delivery fail on demand, that
 * property is only provable by taking a real SMTP host down.</p>
 *
 * <p><b>Scoped, one-shot arming.</b> An arm targets ONE {@code subjectRef} and fires at most once.
 * Both properties matter: this bean is a process-wide singleton and every notification in the
 * service passes through {@link NotificationTransportRouter#dispatch}, including the ones the
 * always-on {@link NotificationSweeper} emits every 60 s and the ones MER / covenant / CAD flows
 * raise in the background. An unscoped arm would be consumed by whichever notification happened to
 * dispatch first — spuriously marking an unrelated business row {@code FAILED} and letting the
 * targeted one succeed. So a scoped arm is only consumed by a notification whose {@code subjectRef}
 * matches; anything else passes through untouched, leaving the arm in place for its real target.
 * The one-shot behaviour then means a crashed or abandoned test cannot poison the suites that
 * follow. An arm with no scope is still permitted (it matches the next dispatch of any subject),
 * but callers should always scope it.</p>
 *
 * <p>Only {@link NotificationFaultSimulationController} can arm it, and that bean does not exist
 * unless {@code helix.notify.test-enqueue-enabled=true} (production default: false).</p>
 */
@Component
public class NotificationFaultInjector {

    /** Non-null while a one-shot failure is armed. */
    private final AtomicReference<Arm> armed = new AtomicReference<>(null);

    /** An armed one-shot failure: the reason to record, and the subjectRef it targets (may be null). */
    private record Arm(String reason, String subjectRef) {
    }

    /**
     * Arms a ONE-SHOT dispatch failure for {@code subjectRef}. A null/blank {@code subjectRef}
     * matches the next dispatch of any subject — always prefer a scope (see the class note).
     */
    public void armOnce(String reason, String subjectRef) {
        String r = reason == null || reason.isBlank()
                ? "simulated transport failure (one-shot fault injection)" : reason.strip();
        String scope = subjectRef == null || subjectRef.isBlank() ? null : subjectRef.strip();
        armed.set(new Arm(r, scope));
    }

    /** Explicitly disarms without consuming a dispatch. */
    public void disarm() {
        armed.set(null);
    }

    public boolean isArmed() {
        return armed.get() != null;
    }

    /**
     * Consumes the arm if it targets this notification. Returns the failure reason exactly once and
     * disarms; returns null (the normal path) when nothing is armed OR when the arm is scoped to a
     * different subject — in which case the arm is deliberately LEFT in place for its real target.
     */
    public String consumeArmedFailure(Notification n) {
        Arm arm = armed.get();
        if (arm == null) return null;
        if (arm.subjectRef() != null && !arm.subjectRef().equals(n == null ? null : n.getSubjectRef())) {
            return null;   // not our target — pass through, keep the arm
        }
        // compareAndSet so two concurrent dispatches cannot both consume the same one-shot arm.
        return armed.compareAndSet(arm, null) ? arm.reason() : null;
    }

    /** Observable state for the simulation endpoint. */
    public Map<String, Object> state() {
        Map<String, Object> out = new LinkedHashMap<>();
        Arm arm = armed.get();
        out.put("armed", arm != null);
        out.put("oneShot", true);
        out.put("reason", arm == null ? null : arm.reason());
        out.put("subjectRef", arm == null ? null : arm.subjectRef());
        return out;
    }
}
