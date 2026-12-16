package com.helix.risk.api;

import com.helix.risk.dto.CalibrationDtos.CalibrationPreview;
import com.helix.risk.dto.CalibrationDtos.CalibrationStatus;
import com.helix.risk.service.CalibrationCoverageMonitor;
import com.helix.risk.service.CalibrationPreviewService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Rating calibration reads (PD configuration engine, risk half). Both are READ-ONLY: no write, no
 * audit event, no X-Actor needed. Nothing here is AI.
 *
 * <ul>
 *   <li>{@code GET /preview?packId=} or {@code ?packCode=&version=} — the Calibration Impact Preview of
 *       a candidate RATING_PD_MAP version against the jurisdiction's active one. 400 without a complete
 *       selector / for a non-PD pack, 404 for an unknown pack, 502 when config-service is unreachable. A
 *       jurisdiction with NO active RATING_PD_MAP (a fresh sandbox line) still answers 200: the candidate
 *       is compared against the built-in table a new rating there would take today
 *       ({@code activeBasis = NO_ACTIVE_PACK}, {@code active = null}). The candidate may be an inactive
 *       draft (config-service {@code GET /api/rulepacks/lookup}); {@code packCode}/{@code version} echo it.</li>
 *   <li>{@code GET /status} — how each jurisdiction's active RATING_PD_MAP is treated (TOTAL / PARTIAL /
 *       BUILT_IN), as scanned at startup and live.</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/risk/calibration")
public class CalibrationController {

    private final CalibrationPreviewService previews;
    private final CalibrationCoverageMonitor coverage;

    public CalibrationController(CalibrationPreviewService previews, CalibrationCoverageMonitor coverage) {
        this.previews = previews;
        this.coverage = coverage;
    }

    @GetMapping("/preview")
    public CalibrationPreview preview(@RequestParam(required = false) Long packId,
                                      @RequestParam(required = false) String packCode,
                                      @RequestParam(required = false) Integer version) {
        return previews.preview(packId, packCode, version);
    }

    @GetMapping("/status")
    public CalibrationStatus status() {
        return coverage.status();
    }
}
