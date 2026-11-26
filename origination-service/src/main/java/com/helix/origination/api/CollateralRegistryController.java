package com.helix.origination.api;

import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.origination.dto.CollateralInboundDtos.BindRegistryAssetRequest;
import com.helix.origination.dto.CollateralInboundDtos.ChargePosture;
import com.helix.origination.dto.CollateralInboundDtos.RegistryFindingReviewRequest;
import com.helix.origination.dto.IngestDtos.RawRegistrySearch;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.CollateralChargeSearch;
import com.helix.origination.service.CollateralRegistryService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * COLLATERAL_REGISTRY charge search (PRD §8) — the last declared {@code SourceSystem} that had no
 * adapter. Supports PUSH (an external caller POSTs a raw registry response in the canonical
 * envelope) and PULL (Helix searches out — simulated by default so it is demoable with no registry
 * integration, live via {@code helix.collateral-registry.base-url}, fail-soft).
 *
 * <p>GOVERNANCE: the registry's credit-consequential field is whether a PRIOR CHARGE exists. The
 * ingest surfaces that finding on its own advisory row and writes NOTHING on the collateral; the
 * named-human review gate is the sole writer of {@code priorChargeStatus} and is SoD-guarded against
 * the ingesting actor. Market value and haircut are never touched by this lane.
 *
 * <p>{@code /charge-posture} reports COVERAGE, not presence: how many holdings exist, how many were
 * searched, which were not, and caveats driven by the gap rather than by whether any finding exists.
 *
 * <p>DETERMINISTIC: no model on this path.
 */
@RestController
@RequestMapping("/api/collateral-registry")
public class CollateralRegistryController {

    private final CollateralRegistryService registry;

    public CollateralRegistryController(CollateralRegistryService registry) {
        this.registry = registry;
    }

    /** PUSH: ingest a raw registry charge-search response (idempotent, provenance-stamped). */
    @PostMapping("/ingest")
    public Result ingest(@RequestBody Envelope<RawRegistrySearch> envelope,
                         @RequestHeader(value = "X-Actor", defaultValue = "registry.ops") String actor) {
        return registry.ingest(envelope, actor);
    }

    /** PULL: search the registry for a bound holding via the config-gated source, then ingest. */
    @PostMapping("/collaterals/{collateralId}/search")
    public Result search(@PathVariable Long collateralId,
                         @RequestHeader(value = "X-Actor", defaultValue = "registry.ops") String actor) {
        return registry.search(collateralId, actor);
    }

    /** Whether the PULL source is LIVE or running the simulated default (no egress). */
    @GetMapping("/mode")
    public Map<String, Object> mode() {
        return registry.mode();
    }

    /**
     * Bind a holding to its registry-side asset identifier so a search can match it. A named-human
     * act (audited); writes no figure and makes no finding.
     */
    @PostMapping("/collaterals/{collateralId}/asset-id")
    public Collateral bindAsset(@PathVariable Long collateralId,
                                @Valid @RequestBody BindRegistryAssetRequest req,
                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        return registry.bindRegistryAsset(collateralId, req.registryAssetId(),
                namedActor(actor, "binding a holding to its registry asset"));
    }

    /** Every search ever run against one holding, newest first (append-only). */
    @GetMapping("/collaterals/{collateralId}/searches")
    public List<CollateralChargeSearch> searches(@PathVariable Long collateralId) {
        return registry.searchesFor(collateralId);
    }

    /**
     * HUMAN GATE over a registry-reported prior charge — the SOLE writer of
     * {@code Collateral.priorChargeStatus}. SoD: not the actor who ingested the search (403).
     */
    @PostMapping("/searches/{searchId}/review")
    public CollateralChargeSearch review(@PathVariable Long searchId,
                                        @RequestBody(required = false) RegistryFindingReviewRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return registry.reviewFinding(searchId, req, namedActor(actor, "ruling on a registry finding"));
    }

    /** Charge posture for a deal — COVERAGE, not presence. */
    @GetMapping("/{reference}/charge-posture")
    public ChargePosture chargePosture(@PathVariable String reference) {
        return registry.chargePosture(reference);
    }

    /**
     * A human gate takes its person from X-Actor and never makes one up: a missing or blank header is 400, so the
     * trail never stamps a named person who did not act and the service's segregation-of-duties checks always see
     * the real caller (a default name used to stand in for it).
     */
    private static String namedActor(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw com.helix.common.web.ApiException.badRequest("X-Actor is required: " + act
                    + " is a named person's act, and no default name stands in for one");
        }
        return actor.strip();
    }
}
