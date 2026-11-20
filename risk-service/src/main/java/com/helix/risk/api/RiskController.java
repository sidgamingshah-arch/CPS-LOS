package com.helix.risk.api;

import com.helix.risk.client.ScoringApprovalPolicyClient;
import com.helix.risk.dto.RiskDtos.OverrideRatingRequest;
import com.helix.risk.dto.RiskDtos.OverrideStats;
import com.helix.risk.dto.RiskDtos.RiskSummary;
import com.helix.risk.dto.RiskDtos.ScoringApprovalSimulateRequest;
import com.helix.risk.entity.CapitalResult;
import com.helix.risk.entity.PricingResult;
import com.helix.risk.entity.Rating;
import com.helix.risk.service.PinnedPdPackResolver;
import com.helix.risk.service.RiskService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/risk")
public class RiskController {

    private final RiskService risk;
    private final PinnedPdPackResolver pinnedPdPacks;

    public RiskController(RiskService risk, PinnedPdPackResolver pinnedPdPacks) {
        this.risk = risk;
        this.pinnedPdPacks = pinnedPdPacks;
    }

    // ---- rating ----

    @PostMapping("/{reference}/rate")
    public Rating rate(@PathVariable String reference,
                       @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return risk.rate(reference, actor);
    }

    @PostMapping("/{reference}/rating/override")
    public Rating override(@PathVariable String reference, @Valid @RequestBody OverrideRatingRequest req,
                           @RequestHeader(value = "X-Actor", defaultValue = "credit.officer") String actor) {
        // The rating's PINNED RATING_PD_MAP is read HERE, before the override's transaction opens:
        // no new config-service call runs while the one-connection pool is held.
        PinnedPdPackResolver.Prefetched pinned = pinnedPdPacks.prefetch(reference);
        return risk.overrideRating(reference, req, actor, pinned);
    }

    @PostMapping("/{reference}/rating/confirm")
    public Rating confirmRating(@PathVariable String reference,
                                @RequestHeader(value = "X-Actor", defaultValue = "credit.officer") String actor) {
        return risk.confirmRating(reference, actor);
    }

    @GetMapping("/{reference}/rating")
    public Rating rating(@PathVariable String reference) {
        return risk.latestRating(reference);
    }

    /** Configurable, parameter-routed scoring-approval state for the latest rating. */
    @GetMapping("/{reference}/scoring-approval")
    public Map<String, Object> scoringApproval(@PathVariable String reference) {
        return risk.scoringApproval(reference);
    }

    /**
     * Simulate the scoring-approval routing for hypothetical rating parameters — read-only, NO
     * persistence, NO rating mutation. Evaluates the ACTIVE SCORING_APPROVAL_POLICY through the very
     * same engine the rating path uses, so the simulated routing matches a real scored rating with
     * the same params. Powers the Approval-Rules matrix "simulate routing" panel. Returns
     * {matchedRuleId, requireApproval, requiredAuthority}.
     */
    @PostMapping("/scoring-approval/simulate")
    public Map<String, Object> simulateScoringApproval(@RequestBody ScoringApprovalSimulateRequest req) {
        return risk.simulateScoringApproval(new ScoringApprovalPolicyClient.Params(
                req.exposure() == null ? 0d : req.exposure(),
                req.grade(),
                req.scoreBand(),
                req.overrideNotches() == null ? 0 : req.overrideNotches(),
                Boolean.TRUE.equals(req.overridden()),
                req.segment(),
                req.jurisdiction()));
    }

    @GetMapping("/override-stats")
    public OverrideStats overrideStats(@RequestParam String segment) {
        return risk.overrideStats(segment);
    }

    /**
     * Book-wide, in-pipeline deals priced below the RAROC hurdle (latest price per application),
     * widest gap first. Read-only; the authoritative pricing rows are never mutated. Feeds the
     * copilot's portfolio-wide "below hurdle" answer.
     */
    @GetMapping("/pricing/below-hurdle")
    public List<Map<String, Object>> belowHurdle() {
        return risk.belowHurdle();
    }

    // ---- capital ----

    @PostMapping("/{reference}/capital")
    public CapitalResult computeCapital(@PathVariable String reference,
                                        @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return risk.computeCapital(reference, actor);
    }

    @GetMapping("/{reference}/capital/explain")
    public Map<String, String> explainCapital(@PathVariable String reference) {
        return Map.of("explanation", risk.explainCapital(reference));
    }

    // ---- pricing ----

    @PostMapping("/{reference}/pricing")
    public PricingResult price(@PathVariable String reference,
                               @RequestHeader(value = "X-Actor", defaultValue = "rm.user") String actor) {
        return risk.price(reference, actor);
    }

    // ---- summary ----

    @GetMapping("/{reference}")
    public RiskSummary summary(@PathVariable String reference) {
        return risk.summary(reference);
    }
}
