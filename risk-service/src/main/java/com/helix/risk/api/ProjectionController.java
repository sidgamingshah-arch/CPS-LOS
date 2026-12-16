package com.helix.risk.api;

import com.helix.risk.dto.ProjectionDtos.ConsolidatedView;
import com.helix.risk.dto.ProjectionDtos.DriverOverrideRequest;
import com.helix.risk.dto.ProjectionDtos.MonteCarloView;
import com.helix.risk.dto.ProjectionDtos.ProjectionVersionChain;
import com.helix.risk.dto.ProjectionDtos.ProjectionView;
import com.helix.risk.dto.ProjectionDtos.ScenarioSetView;
import com.helix.risk.dto.ProjectionDtos.SensitivityRequest;
import com.helix.risk.dto.ProjectionDtos.SensitivityView;
import com.helix.risk.dto.ProjectionDtos.SupersedeRequest;
import com.helix.risk.dto.ProjectionDtos.TtmView;
import com.helix.risk.service.ProjectionDepthService;
import com.helix.risk.service.ProjectionService;
import com.helix.common.web.ApiException;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Multi-year financial projection API — proforma P&L / cashflow / debt-service /
 * projected DSCR from the deal's base-year actuals × analyst drivers × the resolved
 * PROJECTION_TEMPLATE. Deterministic + advisory; never moves authoritative figures.
 */
@RestController
@RequestMapping("/api/risk")
public class ProjectionController {

    private final ProjectionService projections;
    private final ProjectionDepthService depth;

    public ProjectionController(ProjectionService projections, ProjectionDepthService depth) {
        this.projections = projections;
        this.depth = depth;
    }

    @GetMapping("/{reference}/projection")
    public ProjectionView view(@PathVariable String reference) {
        return projections.view(reference);
    }

    @PostMapping("/{reference}/projection/drivers")
    public ProjectionView setDrivers(@PathVariable String reference,
                                     @RequestBody DriverOverrideRequest req) {
        return projections.setDrivers(reference, req == null ? null : req.drivers());
    }

    @PostMapping("/{reference}/projection/sensitivity")
    public SensitivityView sensitivity(@PathVariable String reference,
                                       @RequestBody SensitivityRequest req) {
        if (req == null || req.driver() == null || req.delta() == null) {
            throw ApiException.badRequest("driver and delta are required");
        }
        return projections.sensitivity(reference, req.driver(), req.delta());
    }

    @PostMapping("/{reference}/projection/confirm")
    public ProjectionView confirm(@PathVariable String reference,
                                  @RequestHeader("X-Actor") String actor) {
        return projections.confirm(reference, actor);
    }

    /**
     * Monte-Carlo simulation over the per-line projection drivers (advisory ML overlay): final-year
     * DSCR P10/P50/P90 + covenant-breach probability + per-line distribution. Governed by the
     * MONTE_CARLO capability; never moves the authoritative rating/capital/pricing.
     */
    @PostMapping("/{reference}/projection/simulate")
    public MonteCarloView simulate(@PathVariable String reference,
                                   @RequestParam(value = "iterations", required = false) Integer iterations,
                                   @RequestHeader(value = "X-Actor", defaultValue = "risk.analyst") String actor) {
        return projections.simulate(reference, iterations, actor);
    }

    // ================================================================ R2-A: projections depth

    /**
     * The governed three-scenario proforma (LIKELY / BEST / WORST). Deltas come from config — the
     * PROJECTION_TEMPLATE's own {@code scenarios} block first, else the PROJECTION_SCENARIO_SET
     * master keyed by template key — and with neither present this returns 409 rather than
     * defaulting a downside. Deterministic; no model is called.
     */
    @GetMapping("/{reference}/projection/scenarios")
    public ScenarioSetView scenarios(@PathVariable String reference) {
        return depth.scenarios(reference);
    }

    /**
     * The rolling trailing-twelve-month window over the deal's spread. Scales
     * origination-service's own annualised period values by {@code monthsUsed/12}; refuses with a
     * named bucket (INCOMPLETE_WINDOW / MIXED_CURRENCY / NO_FULL_COVERAGE_LINES, plus per-line
     * refusals) rather than stating a plausible wrong number. Deterministic; no model is called.
     */
    @GetMapping("/{reference}/projection/ttm")
    public TtmView ttm(@PathVariable String reference) {
        return depth.ttm(reference);
    }

    /**
     * The group-consolidated proforma — an UN_ELIMINATED_AGGREGATION, named as one. An obligor
     * tagged to no group is reported SOLO (a fact); an unreadable upstream is a 502, never a silent
     * solo; and an obligor with no financials of its own is REFUSED (409) rather than returned as
     * an empty grid labelled CONSOLIDATED. Deterministic; no model is called.
     */
    @GetMapping("/{reference}/projection/consolidated")
    public ConsolidatedView consolidated(@PathVariable String reference) {
        return depth.consolidated(reference);
    }

    /** The append-only projection version chain, oldest first. */
    @GetMapping("/{reference}/projection/versions")
    public ProjectionVersionChain versions(@PathVariable String reference) {
        return projections.versionChain(reference);
    }

    /**
     * Captures the current projection as the NEXT version, superseding its predecessor by pointer.
     *
     * <p>Superseding a CONFIRMED predecessor requires a written {@code reason} (409 without) and a
     * named human OTHER than the one who confirmed it (403 {@code forbiddenAutonomy}). This is the
     * only path that reopens a confirmed projection — a driver edit cannot, by design.</p>
     */
    @PostMapping("/{reference}/projection/versions")
    public ProjectionVersionChain captureVersion(@PathVariable String reference,
                                                 @RequestBody(required = false) SupersedeRequest req,
                                                 @RequestHeader(value = "X-Actor", required = false) String actor) {
        return projections.captureVersion(reference, req == null ? null : req.reason(), actor);
    }
}
