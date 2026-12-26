package com.helix.decision.esign;

import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import com.helix.decision.entity.EsignRequest;
import com.helix.decision.repo.EsignRequestRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U4 lane b: {@code esign-refresh-sweep} refreshes ACCEPTED and ARTEFACT_QUARANTINED e-sign requests as
 * {@link EsignService#PRINCIPAL} (a service by name). It does NOTHING while the policy is disabled or unreadable (it
 * says why). Runs through {@link ScheduledSweepRunner} ({@code ClusterLock.runIfFree}: one instance per tick);
 * {@code POST /api/sweeps/esign-refresh-sweep/run-now} is a named person's act through the same lock. The interval is
 * {@code helix.esign.refresh-sweep-seconds} (300 s).
 */
@Component
public class EsignRefreshSweep implements ScheduledSweep {

    private static final Logger log = LoggerFactory.getLogger(EsignRefreshSweep.class);

    static final String NAME = "esign-refresh-sweep";

    private final EsignService service;
    private final EsignRegistry registry;
    private final EsignRequestRepository requests;
    private final ScheduledSweepRunner runner;

    public EsignRefreshSweep(EsignService service, EsignRegistry registry, EsignRequestRepository requests,
                             ScheduledSweepRunner runner) {
        this.service = service;
        this.registry = registry;
        this.requests = requests;
        this.runner = runner;
    }

    @Override
    public String name() {
        return NAME;
    }

    @Scheduled(fixedDelayString = "#{${helix.esign.refresh-sweep-seconds:300} * 1000}",
            initialDelayString = "#{${helix.esign.refresh-sweep-seconds:300} * 1000}")
    public void tick() {
        runner.run(NAME, "SCHEDULE", 0, () -> runOnce(EsignService.PRINCIPAL));
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("triggeredBy", actor);
        EsignRegistry.Policy policy;
        try {
            policy = registry.policy();
        } catch (RuntimeException e) {
            log.info("esign-refresh-sweep: the e-sign policy cannot be read ({}); nothing was refreshed", e.getMessage());
            out.put("refreshed", 0);
            out.put("skipped", "the e-sign policy cannot be read; nothing was refreshed");
            return out;
        }
        if (!policy.enabled()) {
            String why = policy.refusal() != null ? policy.refusal() : "e-sign is switched off (ESIGN_POLICY/DEFAULT is disabled)";
            log.info("esign-refresh-sweep: {}; nothing was refreshed", why);
            out.put("refreshed", 0);
            out.put("skipped", why + "; nothing was refreshed");
            return out;
        }
        int n = 0;
        List<Map<String, Object>> failures = new ArrayList<>();
        for (EsignRequest r : requests.findByStatusInOrderByIdAsc(List.of(EsignService.ACCEPTED,
                EsignService.ARTEFACT_QUARANTINED))) {
            try {
                service.refreshAs(r.getRequestRef(), EsignService.PRINCIPAL);
                n++;
            } catch (RuntimeException e) {
                failures.add(Map.of("requestRef", r.getRequestRef(), "reason", String.valueOf(e.getMessage())));
            }
        }
        out.put("refreshed", n);
        out.put("failures", failures);
        return out;
    }
}
