package com.helix.decision.service;

import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * BDB H.5 — the QA sampling catch-up on a schedule: every AUTOMATED decision not yet considered is sampled (the same
 * deterministic rule as at decision time), and a sampled decision whose review WorkItem could not be opened is retried.
 * Runs through {@link ScheduledSweepRunner} (ClusterLock.runIfFree: one instance per tick); {@code POST
 * /api/sweeps/auto-decision-qa/run-now} is a named person's act through the same lock.
 */
@Component
public class AutoDecisionQaSweep implements ScheduledSweep {

    static final String NAME = "auto-decision-qa";

    private final AutoDecisionQaService qa;
    private final ScheduledSweepRunner runner;
    private final boolean enabled;

    public AutoDecisionQaSweep(AutoDecisionQaService qa, ScheduledSweepRunner runner,
                               @Value("${helix.auto-decision.qa-sweep.enabled:true}") boolean enabled) {
        this.qa = qa;
        this.runner = runner;
        this.enabled = enabled;
    }

    @Override
    public String name() {
        return NAME;
    }

    /** Hourly at :23 by default; the run-now endpoint is the operator's lever. */
    @Scheduled(cron = "${helix.auto-decision.qa-sweep.cron:0 23 * * * *}")
    public void tick() {
        if (enabled) runner.run(NAME, "SCHEDULE", 0, () -> runOnce(AutoDecisionQaService.PRINCIPAL));
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        Map<String, Object> out = new LinkedHashMap<>(qa.sweep());
        out.put("triggeredBy", actor);
        return out;
    }
}
