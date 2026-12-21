package com.helix.origination.service;

import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import com.helix.origination.dto.CollateralJourneyDtos.ScanResult;
import com.helix.origination.entity.Collateral;
import com.helix.origination.repo.CollateralRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme J: collateral monitoring on a schedule. One pass scans every holding through the existing per-holding
 * {@link CollateralMonitoringService#scanHolding} (each its own transaction; checks are scoped per holding, so a
 * holding-by-holding pass raises / refreshes / resolves exactly what a scope scan would). Advisory monitoring items
 * only: no valuation, LTV, allocation or application status is written. Through {@link ScheduledSweepRunner}
 * (ClusterLock.runIfFree): one instance per tick. A holding whose scan fails is counted and retried next pass.
 */
@Component
@EnableScheduling
public class CollateralScheduledSweep implements ScheduledSweep {

    private static final Logger log = LoggerFactory.getLogger(CollateralScheduledSweep.class);
    static final String NAME = "collateral-monitoring-sweep";
    static final String PRINCIPAL = "system.collateral-sweep";

    private final CollateralMonitoringService monitoring;
    private final CollateralRepository collaterals;
    private final ScheduledSweepRunner runner;
    private final boolean enabled;

    public CollateralScheduledSweep(CollateralMonitoringService monitoring, CollateralRepository collaterals,
                                    ScheduledSweepRunner runner,
                                    @Value("${helix.origination.collateral-monitoring.scheduled-sweep.enabled:true}")
                                    boolean enabled) {
        this.monitoring = monitoring;
        this.collaterals = collaterals;
        this.runner = runner;
        this.enabled = enabled;
    }

    @Override
    public String name() {
        return NAME;
    }

    /** Daily by default (03:07 server time). */
    @Scheduled(cron = "${helix.origination.collateral-monitoring.scheduled-sweep.cron:0 7 3 * * *}")
    public void tick() {
        if (enabled) runner.run(NAME, "SCHEDULE", 0, () -> runOnce(PRINCIPAL));
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        int scanned = 0, raised = 0, refreshed = 0, resolved = 0;
        List<Long> failed = new ArrayList<>();
        List<Long> ids = collaterals.findAll().stream().map(Collateral::getId).sorted().toList();
        for (Long id : ids) {
            try {
                ScanResult r = monitoring.scanHolding(id, PRINCIPAL);
                scanned += r.holdingsScanned();
                raised += r.raised();
                refreshed += r.refreshed();
                resolved += r.resolved();
            } catch (RuntimeException e) {
                failed.add(id);
                log.warn("collateral monitoring scan of holding #{} failed ({})", id, e.getMessage());
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("holdings", ids.size());
        out.put("holdingsScanned", scanned);
        out.put("raised", raised);
        out.put("refreshed", refreshed);
        out.put("resolved", resolved);
        out.put("failedHoldings", failed);
        out.put("triggeredBy", actor);
        return out;
    }
}
