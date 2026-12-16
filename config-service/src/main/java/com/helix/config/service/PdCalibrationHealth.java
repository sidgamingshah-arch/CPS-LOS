package com.helix.config.service;

import com.helix.config.entity.JurisdictionProfile;
import com.helix.config.entity.RulePack;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Reports an ACTIVE RATING_PD_MAP that would fail {@link PdCalibrationValidator} — and changes
 * nothing (REVIEW-ASSESSMENT (i)#14).
 *
 * <p>Whole-pack rejection applies at draft and sign-off only. An already-active partial or
 * off-ladder pack keeps risk-service's per-grade behaviour at rating time (a missing grade falls
 * back per grade); silently swapping such an install to the built-in pack would move PDs on new
 * ratings with no governed event. So this component only SAYS so: a WARN at startup (after every
 * seeder has run) and {@code GET /api/rulepacks/pd-calibration/status}. No audit row is written —
 * it would repeat on every boot.</p>
 */
@Component
public class PdCalibrationHealth {

    private static final Logger log = LoggerFactory.getLogger(PdCalibrationHealth.class);

    private final ConfigService configService;
    private final PdCalibrationValidator validator;

    public PdCalibrationHealth(ConfigService configService, PdCalibrationValidator validator) {
        this.configService = configService;
        this.validator = validator;
    }

    @EventListener(ApplicationReadyEvent.class)
    public void reportAtStartup() {
        try {
            for (JurisdictionProfile jp : configService.listProfiles()) {
                Map<String, Object> s = status(jp.getCode());
                if (Boolean.FALSE.equals(s.get("valid")) && s.get("packCode") != null) {
                    log.warn("Active RATING_PD_MAP {} v{} for {} fails PdCalibrationValidator: {} — rating keeps "
                                    + "per-grade behaviour (risk-service falls back per grade); author a corrected draft",
                            s.get("packCode"), s.get("version"), jp.getCode(), s.get("problems"));
                }
            }
        } catch (RuntimeException e) {
            log.warn("PD calibration health report could not run: {}", e.toString());
        }
    }

    /** The jurisdiction's effective RATING_PD_MAP against the validator. Reads only. */
    public Map<String, Object> status(String jurisdiction) {
        RulePack p = configService.activePackOrNull(jurisdiction, PdCalibrationValidator.TYPE);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("jurisdiction", jurisdiction);
        if (p == null) {
            out.put("packCode", null);
            out.put("version", null);
            out.put("valid", false);
            out.put("problems", List.of("no effective RATING_PD_MAP — risk-service rates on its built-in PDs"));
            out.put("calibration", null);
            return out;
        }
        List<String> problems = validator.ladderProblems(p.getPayload());
        out.put("packCode", p.getCode());
        out.put("version", p.getVersion());
        out.put("valid", problems.isEmpty());
        out.put("problems", problems);
        out.put("calibration", PdCalibrationValidator.calibrationOf(p));
        out.put("behaviour", problems.isEmpty() ? "VALID"
                : "PER_GRADE_FALLBACK — unchanged at rating time; author a corrected draft");
        return out;
    }
}
