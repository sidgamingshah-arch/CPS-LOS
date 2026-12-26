package com.helix.decision.filing;

import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * U4 lane a: the charge filing sweep. Every {@code helix.decision.charge-filing.sweep-interval-ms} (60 s) it runs one
 * bounded pass of {@link ChargeFilingOutbox#runOnce} through {@link ScheduledSweepRunner} (ClusterLock.runIfFree under
 * {@code <spring.application.name>.<sweep>}, here {@code decision-service.charge-filing-sweep}: one instance per tick);
 * {@code POST /api/sweeps/charge-filing-sweep/run-now} is a named person's act through the same lock. A tick with
 * nothing to do (no open filing, no IN_FLIGHT post, no owed work item, no charge past its due date without its
 * notice) is not run at all, so a deployment that files nothing (as shipped) writes nothing to its trail every
 * minute.
 */
@Component
public class ChargeFilingSweep implements ScheduledSweep {

    public static final String NAME = "charge-filing-sweep";

    private final ChargeFilingOutbox outbox;
    private final ScheduledSweepRunner runner;

    public ChargeFilingSweep(ChargeFilingOutbox outbox, ScheduledSweepRunner runner) {
        this.outbox = outbox;
        this.runner = runner;
    }

    @Override
    public String name() {
        return NAME;
    }

    @Scheduled(fixedDelayString = "${helix.decision.charge-filing.sweep-interval-ms:60000}",
            initialDelayString = "${helix.decision.charge-filing.sweep-interval-ms:60000}")
    public void tick() {
        if (outbox.hasWork()) runner.run(NAME, "SCHEDULE", 0, () -> runOnce(ChargeFilings.PRINCIPAL));
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        return outbox.runOnce(actor);
    }
}
