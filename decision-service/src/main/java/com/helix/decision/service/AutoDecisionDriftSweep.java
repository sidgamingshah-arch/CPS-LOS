package com.helix.decision.service;

import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * BDB H.5 — the drift check on a schedule: every pack + scheme the automated lane has evaluated is assessed against its
 * pack's {@code driftThresholds}; a breach raises ONE alert per metric per window end (a lifecycle notice to the CRO /
 * Head of Credit and an audit event). It suspends nothing — the kill switch stays a person's act. Runs through
 * {@link ScheduledSweepRunner}; {@code POST /api/sweeps/auto-decision-drift/run-now} is a named person's act.
 */
@Component
public class AutoDecisionDriftSweep implements ScheduledSweep {

    static final String NAME = "auto-decision-drift";

    private final AutoDecisionMonitoringService monitoring;
    private final ScheduledSweepRunner runner;
    private final boolean enabled;

    public AutoDecisionDriftSweep(AutoDecisionMonitoringService monitoring, ScheduledSweepRunner runner,
                                  @Value("${helix.auto-decision.drift-sweep.enabled:true}") boolean enabled) {
        this.monitoring = monitoring;
        this.runner = runner;
        this.enabled = enabled;
    }

    @Override
    public String name() {
        return NAME;
    }

    /** Daily at 03:31 by default (off-peak). */
    @Scheduled(cron = "${helix.auto-decision.drift-sweep.cron:0 31 3 * * *}")
    public void tick() {
        if (enabled) runner.run(NAME, "SCHEDULE", 0, () -> runOnce(AutoDecisionMonitoringService.PRINCIPAL));
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        Map<String, Object> out = new LinkedHashMap<>(monitoring.raiseAlerts(Instant.now(), actor));
        out.put("triggeredBy", actor);
        return out;
    }
}
