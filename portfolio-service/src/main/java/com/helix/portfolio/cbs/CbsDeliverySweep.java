package com.helix.portfolio.cbs;

import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * Theme Q: the CBS delivery sweep. Every {@code helix.portfolio.cbs-delivery.sweep-interval-ms} (60 s) it runs one
 * bounded pass of {@link CbsDeliveryService#runOnce} through {@link ScheduledSweepRunner} (ClusterLock.runIfFree under
 * {@code <spring.application.name>.<sweep>}, here {@code portfolio-service.cbs-delivery-sweep}: one instance per tick);
 * {@code POST /api/sweeps/cbs-delivery-sweep/run-now} is a named person's act through the same lock. A tick with
 * nothing to do (no CBS_ENDPOINT record, no open row and no IN_FLIGHT post) is not run at all, so a deployment with
 * delivery OFF (as shipped) writes nothing to its trail every minute.
 */
@Component
public class CbsDeliverySweep implements ScheduledSweep {

    public static final String NAME = "cbs-delivery-sweep";

    private final CbsDeliveryService service;
    private final ScheduledSweepRunner runner;

    public CbsDeliverySweep(CbsDeliveryService service, ScheduledSweepRunner runner) {
        this.service = service;
        this.runner = runner;
    }

    @Override
    public String name() {
        return NAME;
    }

    @Scheduled(fixedDelayString = "${helix.portfolio.cbs-delivery.sweep-interval-ms:60000}",
            initialDelayString = "${helix.portfolio.cbs-delivery.sweep-interval-ms:60000}")
    public void tick() {
        if (service.hasWork()) runner.run(NAME, "SCHEDULE", 0, () -> runOnce(CbsDeliveryService.PRINCIPAL));
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        return service.runOnce(actor);
    }
}
