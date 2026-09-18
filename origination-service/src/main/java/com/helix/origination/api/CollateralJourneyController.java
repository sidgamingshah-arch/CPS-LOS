package com.helix.origination.api;

import com.helix.origination.dto.CollateralJourneyDtos.AllocateRequest;
import com.helix.origination.dto.CollateralJourneyDtos.AllocationView;
import com.helix.origination.dto.CollateralJourneyDtos.CashMarginView;
import com.helix.origination.dto.CollateralJourneyDtos.ClimateRequest;
import com.helix.origination.dto.CollateralJourneyDtos.CreateHoldingRequest;
import com.helix.origination.dto.CollateralJourneyDtos.HaircutRequest;
import com.helix.origination.dto.CollateralJourneyDtos.HoldingView;
import com.helix.origination.dto.CollateralJourneyDtos.InsuranceRequest;
import com.helix.origination.dto.CollateralJourneyDtos.LienRequest;
import com.helix.origination.dto.CollateralJourneyDtos.LodgeCashMarginRequest;
import com.helix.origination.dto.CollateralJourneyDtos.MarkMarginRequest;
import com.helix.origination.dto.CollateralJourneyDtos.MonitoringItemView;
import com.helix.origination.dto.CollateralJourneyDtos.NoteRequest;
import com.helix.origination.dto.CollateralJourneyDtos.Obligor360;
import com.helix.origination.dto.CollateralJourneyDtos.ReallocateRequest;
import com.helix.origination.dto.CollateralJourneyDtos.ScanResult;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.CollateralAllocation;
import com.helix.origination.entity.CollateralCashMargin;
import com.helix.origination.entity.CollateralMonitoringItem;
import com.helix.origination.entity.CollateralRevaluation;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.service.CollateralJourneyService;
import com.helix.origination.service.CollateralMonitoringService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * The advanced collateral journey: obligor-level holdings, multi-borrower allocation under a hard
 * over-allocation cap, climate attributes (advisory → human-confirmed), cash margin for
 * derivatives, and the advisory pre/post-disbursement monitoring register + collateral 360.
 *
 * <p>Deliberately a SEPARATE controller from {@code /api/collateral-intel} and the deal-scoped
 * {@code /api/applications/**} collateral routes: every existing path keeps its exact contract,
 * and {@code Collateral.marketValue} still moves only through the collateral-intel revaluation →
 * human-apply gate. Nothing here writes it on an existing holding.
 */
@RestController
@RequestMapping("/api/collateral-journey")
public class CollateralJourneyController {

    private final CollateralJourneyService journey;
    private final CollateralMonitoringService monitoring;
    private final OriginationMasterClient masters;

    public CollateralJourneyController(CollateralJourneyService journey,
                                       CollateralMonitoringService monitoring,
                                       OriginationMasterClient masters) {
        this.journey = journey;
        this.monitoring = monitoring;
        this.masters = masters;
    }

    // ---- 1. the independent (obligor-level) holding ----

    @PostMapping("/holdings")
    public Collateral createHolding(@Valid @RequestBody CreateHoldingRequest req,
                                    @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return journey.createHolding(req, actor);
    }

    @GetMapping("/obligors/{counterpartyRef}/holdings")
    public List<HoldingView> holdings(@PathVariable String counterpartyRef) {
        return journey.holdingsFor(counterpartyRef);
    }

    @GetMapping("/holdings/{collateralId}")
    public HoldingView holding(@PathVariable Long collateralId) {
        return journey.holding(collateralId);
    }

    @DeleteMapping("/holdings/{collateralId}")
    public void deleteHolding(@PathVariable Long collateralId,
                              @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        journey.deleteHolding(collateralId, actor);
    }

    /**
     * Changes the supervisory haircut on an obligor-level holding. Separate from the descriptive
     * PATCH because the haircut IS the allocation cap: this path re-checks the live allocations
     * before applying it. Writes no market value.
     */
    @PatchMapping("/holdings/{collateralId}/haircut")
    public Collateral changeHaircut(@PathVariable Long collateralId,
                                    @Valid @RequestBody HaircutRequest req,
                                    @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return journey.changeHaircut(collateralId, req.haircut(), req.note(), actor);
    }

    /**
     * Every revaluation raised against ONE holding. The application-scoped listing cannot show an
     * obligor-level holding's rows (it has no application reference), so without this a PENDING
     * market-value movement in front of the human apply-gate would be invisible.
     */
    @GetMapping("/holdings/{collateralId}/revaluations")
    public List<CollateralRevaluation> holdingRevaluations(@PathVariable Long collateralId) {
        return journey.revaluationsForHolding(collateralId);
    }

    // ---- 2. multi-borrower / multi-deal allocation ----

    @PostMapping("/holdings/{collateralId}/allocations")
    public CollateralAllocation allocate(@PathVariable Long collateralId,
                                         @Valid @RequestBody AllocateRequest req,
                                         @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return journey.allocate(collateralId, req, actor);
    }

    @GetMapping("/holdings/{collateralId}/allocations")
    public List<AllocationView> allocations(@PathVariable Long collateralId) {
        return journey.allocationsFor(collateralId);
    }

    @PatchMapping("/allocations/{allocationId}")
    public CollateralAllocation reallocate(@PathVariable Long allocationId,
                                           @Valid @RequestBody ReallocateRequest req,
                                           @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return journey.reallocate(allocationId, req, actor);
    }

    @PostMapping("/allocations/{allocationId}/release")
    public CollateralAllocation releaseAllocation(@PathVariable Long allocationId,
                                                  @RequestBody(required = false) NoteRequest req,
                                                  @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return journey.releaseAllocation(allocationId, req == null ? null : req.note(), actor);
    }

    // ---- 3. climate risk (advisory -> human confirm, SoD) ----

    @PostMapping("/holdings/{collateralId}/climate")
    public Collateral captureClimate(@PathVariable Long collateralId,
                                     @Valid @RequestBody ClimateRequest req,
                                     @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return journey.captureClimate(collateralId, req, actor);
    }

    @PostMapping("/holdings/{collateralId}/climate/confirm")
    public Collateral confirmClimate(@PathVariable Long collateralId,
                                     @RequestBody(required = false) NoteRequest req,
                                     @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return journey.confirmClimate(collateralId, req == null ? null : req.note(), actor);
    }

    // ---- 4. insurance cover (feeds the INSURANCE_EXPIRY trigger) ----

    @PostMapping("/holdings/{collateralId}/insurance")
    public Collateral captureInsurance(@PathVariable Long collateralId,
                                       @Valid @RequestBody InsuranceRequest req,
                                       @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return journey.captureInsurance(collateralId, req, actor);
    }

    // ---- 5. cash margin for derivatives ----

    @PostMapping("/cash-margins")
    public CollateralCashMargin lodgeCashMargin(@Valid @RequestBody LodgeCashMarginRequest req,
                                                @RequestHeader(value = "X-Actor", defaultValue = "treasury.ops") String actor) {
        return journey.lodgeCashMargin(req, actor);
    }

    @GetMapping("/cash-margins/{marginId}")
    public CashMarginView cashMargin(@PathVariable Long marginId) {
        return journey.cashMargin(marginId);
    }

    /**
     * Deletes the margin detail (lien must be released first) — which is what makes the parent
     * CASH_MARGIN holding deletable.
     */
    @DeleteMapping("/cash-margins/{marginId}")
    public void deleteCashMargin(@PathVariable Long marginId,
                                 @RequestHeader(value = "X-Actor", defaultValue = "treasury.ops") String actor) {
        journey.deleteCashMargin(marginId, actor);
    }

    @PostMapping("/cash-margins/{marginId}/mark")
    public CollateralCashMargin markMargin(@PathVariable Long marginId,
                                           @Valid @RequestBody MarkMarginRequest req,
                                           @RequestHeader(value = "X-Actor", defaultValue = "treasury.ops") String actor) {
        return journey.markMargin(marginId, req, actor);
    }

    @PostMapping("/cash-margins/{marginId}/lien")
    public CollateralCashMargin markLien(@PathVariable Long marginId,
                                         @RequestBody(required = false) LienRequest req,
                                         @RequestHeader(value = "X-Actor", defaultValue = "loan.ops") String actor) {
        return journey.markLien(marginId, req, actor);
    }

    @PostMapping("/cash-margins/{marginId}/lien/release")
    public CollateralCashMargin releaseLien(@PathVariable Long marginId,
                                            @RequestBody(required = false) NoteRequest req,
                                            @RequestHeader(value = "X-Actor", defaultValue = "loan.ops") String actor) {
        return journey.releaseLien(marginId, req == null ? null : req.note(), actor);
    }

    // ---- 6. monitoring scan + triggers (advisory, SYSTEM-stamped) ----

    @PostMapping("/obligors/{counterpartyRef}/monitoring/scan")
    public ScanResult scanObligor(@PathVariable String counterpartyRef,
                                  @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return monitoring.scanObligor(counterpartyRef, actor);
    }

    @PostMapping("/applications/{reference}/monitoring/scan")
    public ScanResult scanApplication(@PathVariable String reference,
                                      @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return monitoring.scanApplication(reference, actor);
    }

    @PostMapping("/holdings/{collateralId}/monitoring/scan")
    public ScanResult scanHolding(@PathVariable Long collateralId,
                                  @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return monitoring.scanHolding(collateralId, actor);
    }

    @GetMapping("/holdings/{collateralId}/monitoring")
    public List<MonitoringItemView> holdingTriggers(@PathVariable Long collateralId) {
        return monitoring.itemsForHolding(collateralId);
    }

    @GetMapping("/obligors/{counterpartyRef}/monitoring")
    public List<MonitoringItemView> obligorTriggers(@PathVariable String counterpartyRef) {
        return monitoring.itemsForObligor(counterpartyRef);
    }

    @PostMapping("/monitoring/{itemId}/acknowledge")
    public CollateralMonitoringItem acknowledge(@PathVariable Long itemId,
                                                @RequestBody(required = false) NoteRequest req,
                                                @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return monitoring.acknowledge(itemId, req == null ? null : req.note(), actor);
    }

    @PostMapping("/monitoring/{itemId}/close")
    public CollateralMonitoringItem close(@PathVariable Long itemId,
                                          @RequestBody(required = false) NoteRequest req,
                                          @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return monitoring.close(itemId, req == null ? null : req.note(), actor);
    }

    // ---- 7. config refresh ----

    /**
     * Drops this service's TTL-cached master listings so a freshly re-authored COLLATERAL_MASTER
     * threshold (or CLIMATE_*_BAND set) takes effect on the very next scan rather than up to a
     * minute later. Read-cache only: it writes nothing and cannot change a figure. Mirrors the
     * existing AI-governance / RBAC cache-invalidate hooks.
     */
    @PostMapping("/config/refresh")
    public java.util.Map<String, Object> refreshConfig() {
        masters.invalidate();
        return java.util.Map.of("refreshed", true, "service", "origination-service");
    }

    // ---- 8. collateral 360 ----

    @GetMapping("/obligors/{counterpartyRef}/360")
    public Obligor360 obligor360(@PathVariable String counterpartyRef) {
        return journey.obligor360(counterpartyRef);
    }
}
