package com.helix.config.service;

import com.helix.config.entity.JurisdictionProfile;
import com.helix.config.entity.RulePack;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import java.util.List;

/**
 * Reports an ACTIVE DOA_MATRIX that would fail {@link DoaMatrixValidator} — and changes nothing, like
 * {@link PdCalibrationHealth}. Rejection applies at draft and sign-off only: an active pack keeps routing
 * exactly as it does (decision-service's committee-class invariant still lifts its committee tiers for a
 * credit decision), because swapping it silently would move routing with no governed event. So this only
 * SAYS so — a WARN at startup (after every seeder has run, so the shipped corrected draft is named) and
 * {@code GET /api/rulepacks/doa-matrix/status}. FX quotability is not read here (no outbound call at boot).
 */
@Component
public class DoaMatrixHealth {

    private static final Logger log = LoggerFactory.getLogger(DoaMatrixHealth.class);

    private final ConfigService configService;
    private final DoaMatrixValidator validator;

    public DoaMatrixHealth(ConfigService configService, DoaMatrixValidator validator) {
        this.configService = configService;
        this.validator = validator;
    }

    @EventListener(ApplicationReadyEvent.class)
    public void reportAtStartup() {
        try {
            for (JurisdictionProfile jp : configService.listProfiles()) {
                RulePack p = configService.activePackOrNull(jp.getCode(), DoaMatrixValidator.TYPE);
                if (p == null) continue;
                List<String> problems = validator.problems(p.getPayload(), null);
                if (!problems.isEmpty()) {
                    String drafts = configService.packHistory(jp.getCode(), DoaMatrixValidator.TYPE).stream()
                            .filter(d -> !d.isActive() && d.getPolicySignedOffBy() == null
                                    && d.getModelRiskSignedOffBy() == null
                                    && validator.problems(d.getPayload(), null).isEmpty())
                            .map(d -> d.getCode() + " v" + d.getVersion() + " (#" + d.getId() + ")")
                            .toList().toString();
                    log.warn("Active DOA_MATRIX {} v{} for {} fails DoaMatrixValidator: {} — it keeps routing as it "
                                    + "does; a corrected version must be dual-signed (unsigned drafts that pass: {})",
                            p.getCode(), p.getVersion(), jp.getCode(), problems, drafts);
                }
            }
        } catch (RuntimeException e) {
            log.warn("DOA_MATRIX health report could not run: {}", e.toString());
        }
    }
}
