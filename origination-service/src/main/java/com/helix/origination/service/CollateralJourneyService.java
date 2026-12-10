package com.helix.origination.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.dto.CollateralJourneyDtos.AllocateRequest;
import com.helix.origination.dto.CollateralJourneyDtos.AllocationView;
import com.helix.origination.dto.CollateralJourneyDtos.CashMarginView;
import com.helix.origination.dto.CollateralJourneyDtos.ClimateRequest;
import com.helix.origination.dto.CollateralJourneyDtos.ClimateView;
import com.helix.origination.dto.CollateralJourneyDtos.CreateHoldingRequest;
import com.helix.origination.dto.CollateralJourneyDtos.HoldingView;
import com.helix.origination.dto.CollateralJourneyDtos.InsuranceRequest;
import com.helix.origination.dto.CollateralJourneyDtos.LienRequest;
import com.helix.origination.dto.CollateralJourneyDtos.LodgeCashMarginRequest;
import com.helix.origination.dto.CollateralJourneyDtos.MarkMarginRequest;
import com.helix.origination.dto.CollateralJourneyDtos.MonitoringItemView;
import com.helix.origination.dto.CollateralJourneyDtos.Obligor360;
import com.helix.origination.dto.CollateralJourneyDtos.ReallocateRequest;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.CollateralAllocation;
import com.helix.origination.entity.CollateralCashMargin;
import com.helix.origination.entity.CollateralMonitoringItem;
import com.helix.origination.entity.CollateralRevaluation;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.entity.ProposedFacility;
import com.helix.origination.repo.CollateralAllocationRepository;
import com.helix.origination.repo.CollateralCashMarginRepository;
import com.helix.origination.repo.CollateralMonitoringItemRepository;
import com.helix.origination.repo.CollateralRepository;
import com.helix.origination.repo.CollateralRevaluationRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import com.helix.origination.repo.ProposedFacilityRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * The ADVANCED COLLATERAL JOURNEY — an obligor-level asset that exists before, and independently
 * of, any single deal, allocated across several borrowers / deals under a hard over-allocation
 * cap, carrying climate attributes and (for a derivative margin) its own lien/mark treatment.
 *
 * <h2>What this service may and may not write</h2>
 * <ul>
 *   <li>It CREATES holdings — capturing an asset's value for the first time — and edits their
 *       descriptive, insurance and climate attributes.</li>
 *   <li>It NEVER writes {@code Collateral.marketValue} on an existing holding. That figure moves
 *       through exactly one path: {@code CollateralIntelligenceService.revalue} → the SoD-guarded
 *       human apply-gate. Nothing here is a second write path to it.</li>
 *   <li>Allocations are a COVER REGISTER: they are not read by the deal envelope or the capital
 *       projection, so allocating an asset cannot move an authoritative cover / RWA figure.</li>
 * </ul>
 *
 * <h2>The over-allocation guard</h2>
 * The sum of a holding's ACTIVE allocations may never exceed its
 * {@link Collateral#effectiveValue()} — market value net of the supervisory haircut. Checked on
 * create AND on every re-allocation, so an asset cannot be pledged twice over.
 */
@Service
public class CollateralJourneyService {

    /**
     * Money comparison tolerance for the allocation cap. A float tolerance, not a policy value:
     * it exists so that allocating an amount that exactly equals the remaining headroom is not
     * rejected by binary-representation noise.
     */
    private static final double MONEY_EPS = 1e-6;

    private static final String ACTIVE = "ACTIVE";
    private static final String RELEASED = "RELEASED";

    /** Governed CODE_VALUE band sets the climate attributes are validated against when authored. */
    private static final String PHYSICAL_BAND_DOMAIN = "CLIMATE_PHYSICAL_RISK_BAND";
    private static final String TRANSITION_BAND_DOMAIN = "CLIMATE_TRANSITION_RISK_BAND";
    /** Recorded on the holding when no governed band set exists yet, so a reader can tell. */
    private static final String UNCONFIGURED_BANDS = "UNCONFIGURED";

    /** The collateral type a cash-margin holding is created as. */
    public static final String CASH_MARGIN_TYPE = "CASH_MARGIN";

    private final CollateralRepository collaterals;
    private final CollateralAllocationRepository allocations;
    private final CollateralCashMarginRepository margins;
    private final CollateralMonitoringItemRepository monitoring;
    /** Read-only here: this service never creates or applies a revaluation, it only lists them. */
    private final CollateralRevaluationRepository revaluations;
    private final LoanApplicationRepository applications;
    private final ProposedFacilityRepository facilities;
    private final OriginationMasterClient masters;
    private final AuditService audit;

    public CollateralJourneyService(CollateralRepository collaterals,
                                    CollateralAllocationRepository allocations,
                                    CollateralCashMarginRepository margins,
                                    CollateralMonitoringItemRepository monitoring,
                                    CollateralRevaluationRepository revaluations,
                                    LoanApplicationRepository applications,
                                    ProposedFacilityRepository facilities,
                                    OriginationMasterClient masters,
                                    AuditService audit) {
        this.collaterals = collaterals;
        this.allocations = allocations;
        this.margins = margins;
        this.monitoring = monitoring;
        this.revaluations = revaluations;
        this.applications = applications;
        this.facilities = facilities;
        this.masters = masters;
        this.audit = audit;
    }

    // ================================================================ 1. the independent holding

    /**
     * Creates an OBLIGOR-LEVEL holding: a collateral with NO owning application. Existing
     * deal-scoped creation ({@code OriginationService.addCollateral}) is untouched and remains the
     * only way to put collateral inside a deal's structure.
     */
    @Transactional
    public Collateral createHolding(CreateHoldingRequest req, String actor) {
        if (req.marketValue() <= 0) {
            throw ApiException.badRequest("marketValue must be positive");
        }
        if (req.haircut() == null) {
            throw ApiException.badRequest("haircut is required (a fraction in [0,1)) — an obligor-level "
                    + "holding states its supervisory haircut explicitly rather than inheriting a code default");
        }
        double haircut = req.haircut();
        if (haircut < 0 || haircut >= 1) {
            throw ApiException.badRequest("haircut must be a fraction in [0,1)");
        }
        Collateral c = new Collateral();
        c.setApplicationId(null);              // the point of this path
        c.setCounterpartyRef(req.counterpartyRef().trim());
        c.setCounterpartyName(req.counterpartyName());
        c.setJurisdiction(req.jurisdiction());
        c.setCurrency(req.currency());
        c.setCollateralType(req.collateralType().trim().toUpperCase(Locale.ROOT));
        c.setDescription(req.description());
        c.setMarketValue(req.marketValue());
        c.setHaircut(haircut);
        c.setValuationDate(parseDate(req.valuationDate(), "valuationDate"));
        c.setValuationSource(req.valuationSource());
        c.setOwner(req.owner());
        c.setLocation(req.location());
        c.setPerfectionStatus(req.perfectionStatus() == null || req.perfectionStatus().isBlank()
                ? "NOT_PERFECTED" : req.perfectionStatus().trim().toUpperCase(Locale.ROOT));
        Collateral saved = collaterals.save(c);
        audit.human(actor, "COLLATERAL_HOLDING_CREATED", "Counterparty", saved.getCounterpartyRef(),
                "Created obligor-level %s holding #%d, MV %.0f, haircut %.0f%% (effective %.0f)"
                        .formatted(saved.getCollateralType(), saved.getId(), saved.getMarketValue(),
                                saved.getHaircut() * 100, saved.effectiveValue()),
                Map.of("collateralId", saved.getId(), "collateralType", saved.getCollateralType(),
                        "marketValue", saved.getMarketValue(), "effectiveValue", saved.effectiveValue(),
                        "obligorLevel", true, "note", String.valueOf(req.note())));
        return saved;
    }

    /**
     * Deletes an obligor-level holding. Refused while ANY allocation slice is still ACTIVE —
     * releasing them is a separate, audited human act, so an allocated asset can never vanish
     * from under a deal.
     */
    @Transactional
    public void deleteHolding(Long collateralId, String actor) {
        Collateral c = obligorLevelHolding(collateralId);
        List<CollateralAllocation> live = allocations.findByCollateralIdAndStatus(collateralId, ACTIVE);
        if (!live.isEmpty()) {
            throw ApiException.conflict("Holding #" + collateralId + " still has " + live.size()
                    + " ACTIVE allocation(s) — release them before deleting it");
        }
        if (margins.findByCollateralId(collateralId).isPresent()) {
            throw ApiException.conflict("Holding #" + collateralId + " carries cash-margin detail — "
                    + "release the lien and DELETE /api/collateral-journey/cash-margins/{id} first");
        }
        // Close, never delete, any live monitoring items: they are advisory history and must stay
        // readable, but nobody can action a trigger on a holding that no longer exists, so leaving
        // them OPEN would park un-actionable work on a reviewer's queue for ever.
        int closedItems = 0;
        for (CollateralMonitoringItem i : monitoring.findByCollateralIdOrderByIdDesc(collateralId)) {
            if (!"CLOSED".equals(i.getStatus())) {
                i.setStatus("CLOSED");
                i.setClosedBy("system");
                i.setClosedAt(Instant.now());
                i.setCloseNote("Holding deleted by " + actor);
                monitoring.save(i);
                closedItems++;
            }
        }
        collaterals.delete(c);
        audit.human(actor, "COLLATERAL_HOLDING_DELETED", "Counterparty", c.getCounterpartyRef(),
                "Deleted obligor-level %s holding #%d (%d live monitoring item(s) closed)"
                        .formatted(c.getCollateralType(), collateralId, closedItems),
                Map.of("collateralId", collateralId, "marketValue", c.getMarketValue(),
                        "monitoringItemsClosed", closedItems));
    }

    @Transactional(readOnly = true)
    public List<HoldingView> holdingsFor(String counterpartyRef) {
        List<HoldingView> out = new ArrayList<>();
        for (Collateral c : collaterals.findByCounterpartyRefOrderByIdAsc(counterpartyRef)) {
            out.add(toView(c));
        }
        return out;
    }

    @Transactional(readOnly = true)
    public HoldingView holding(Long collateralId) {
        return toView(collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId)));
    }

    // ================================================================ 2. multi-borrower allocation

    /**
     * Allocates a slice of an obligor-level holding to a deal (optionally a specific facility) for
     * one borrower. THE GUARD: the ACTIVE slices may never sum past the holding's effective value.
     */
    @Transactional
    public CollateralAllocation allocate(Long collateralId, AllocateRequest req, String actor) {
        Collateral c = obligorLevelHolding(collateralId);
        if (req.allocatedAmount() <= 0) {
            throw ApiException.badRequest("allocatedAmount must be positive");
        }
        LoanApplication app = applications.findByReference(req.applicationReference().trim())
                .orElseThrow(() -> ApiException.notFound("No application: " + req.applicationReference()));
        ProposedFacility facility = null;
        if (req.facilityId() != null) {
            facility = facilities.findById(req.facilityId())
                    .orElseThrow(() -> ApiException.notFound("No facility: " + req.facilityId()));
            if (!app.getId().equals(facility.getApplicationId())) {
                throw ApiException.badRequest("Facility " + req.facilityId() + " does not belong to "
                        + app.getReference());
            }
        }
        // One live slice per (holding, deal, facility): a second one would be an amendment of the
        // first, and silently stacking them makes the cover per deal unreadable.
        for (CollateralAllocation existing : allocations.findByCollateralIdAndStatus(collateralId, ACTIVE)) {
            if (existing.getApplicationReference().equals(app.getReference())
                    && sameFacility(existing.getFacilityId(), req.facilityId())) {
                throw ApiException.conflict("Holding #" + collateralId + " is already allocated to "
                        + app.getReference() + (req.facilityId() == null ? "" : " / facility " + req.facilityId())
                        + " (allocation #" + existing.getId() + ") — re-allocate that slice instead");
            }
        }
        assertWithinCover(c, req.allocatedAmount(), null);

        CollateralAllocation a = new CollateralAllocation();
        a.setCollateralId(collateralId);
        a.setApplicationId(app.getId());
        a.setApplicationReference(app.getReference());
        a.setFacilityId(req.facilityId());
        a.setFacilityReference(facility == null ? null : facility.getReference());
        a.setCounterpartyRef(req.counterpartyRef() == null || req.counterpartyRef().isBlank()
                ? app.getCounterpartyRef() : req.counterpartyRef().trim());
        a.setCounterpartyName(req.counterpartyName() == null || req.counterpartyName().isBlank()
                ? app.getCounterpartyName() : req.counterpartyName());
        a.setAllocatedAmount(req.allocatedAmount());
        a.setCurrency(req.currency() == null || req.currency().isBlank() ? c.getCurrency() : req.currency());
        a.setStatus(ACTIVE);
        a.setNote(req.note());
        a.setAllocatedBy(actor);
        CollateralAllocation saved = allocations.save(a);
        audit.human(actor, "COLLATERAL_ALLOCATED", "Collateral", String.valueOf(collateralId),
                "Allocated %.0f of holding #%d (effective %.0f) to %s%s for %s"
                        .formatted(saved.getAllocatedAmount(), collateralId, c.effectiveValue(),
                                saved.getApplicationReference(),
                                saved.getFacilityReference() == null ? "" : " / " + saved.getFacilityReference(),
                                String.valueOf(saved.getCounterpartyRef())),
                allocationDetail(c, saved));
        return saved;
    }

    /** Re-allocates an ACTIVE slice to a new amount. Re-checks the cap; separately audited. */
    @Transactional
    public CollateralAllocation reallocate(Long allocationId, ReallocateRequest req, String actor) {
        CollateralAllocation a = allocations.findById(allocationId)
                .orElseThrow(() -> ApiException.notFound("No allocation: " + allocationId));
        if (!ACTIVE.equals(a.getStatus())) {
            throw ApiException.conflict("Allocation #" + allocationId + " is " + a.getStatus()
                    + " — only an ACTIVE slice can be re-allocated");
        }
        if (req.allocatedAmount() <= 0) {
            throw ApiException.badRequest("allocatedAmount must be positive");
        }
        Collateral c = collaterals.findById(a.getCollateralId())
                .orElseThrow(() -> ApiException.notFound("No collateral: " + a.getCollateralId()));
        assertWithinCover(c, req.allocatedAmount(), allocationId);

        double previous = a.getAllocatedAmount();
        a.setAllocatedAmount(req.allocatedAmount());
        a.setNote(req.note() == null ? a.getNote() : req.note());
        a.setLastChangedBy(actor);
        a.setRevisions(a.getRevisions() + 1);
        CollateralAllocation saved = allocations.save(a);
        Map<String, Object> detail = allocationDetail(c, saved);
        detail.put("previousAmount", previous);
        audit.human(actor, "COLLATERAL_REALLOCATED", "Collateral", String.valueOf(c.getId()),
                "Re-allocated slice #%d on holding #%d from %.0f to %.0f (revision %d)"
                        .formatted(allocationId, c.getId(), previous, saved.getAllocatedAmount(),
                                saved.getRevisions()),
                detail);
        return saved;
    }

    /** Releases an ACTIVE slice, returning its amount to the holding's free cover. */
    @Transactional
    public CollateralAllocation releaseAllocation(Long allocationId, String note, String actor) {
        CollateralAllocation a = allocations.findById(allocationId)
                .orElseThrow(() -> ApiException.notFound("No allocation: " + allocationId));
        if (!ACTIVE.equals(a.getStatus())) {
            throw ApiException.conflict("Allocation #" + allocationId + " is already " + a.getStatus());
        }
        a.setStatus(RELEASED);
        a.setReleasedBy(actor);
        a.setReleasedAt(Instant.now());
        a.setLastChangedBy(actor);
        if (note != null && !note.isBlank()) {
            a.setNote(note);
        }
        CollateralAllocation saved = allocations.save(a);
        audit.human(actor, "COLLATERAL_ALLOCATION_RELEASED", "Collateral", String.valueOf(a.getCollateralId()),
                "Released %.0f allocated from holding #%d to %s".formatted(saved.getAllocatedAmount(),
                        saved.getCollateralId(), saved.getApplicationReference()),
                Map.of("allocationId", allocationId, "collateralId", saved.getCollateralId(),
                        "releasedAmount", saved.getAllocatedAmount(),
                        "applicationReference", saved.getApplicationReference()));
        return saved;
    }

    @Transactional(readOnly = true)
    public List<AllocationView> allocationsFor(Long collateralId) {
        return allocations.findByCollateralIdOrderByIdAsc(collateralId).stream()
                .map(CollateralJourneyService::toAllocationView).toList();
    }

    /**
     * THE GUARD. {@code excludeAllocationId} is the slice being re-allocated (its current amount
     * must not count against itself). Rejected with the numbers spelled out, because "over
     * allocated" without the arithmetic is not actionable.
     */
    private void assertWithinCover(Collateral c, double proposedAmount, Long excludeAllocationId) {
        double effective = c.effectiveValue();
        double already = 0;
        for (CollateralAllocation a : allocations.findByCollateralIdAndStatus(c.getId(), ACTIVE)) {
            if (excludeAllocationId != null && excludeAllocationId.equals(a.getId())) {
                continue;
            }
            already += a.getAllocatedAmount();
        }
        double total = already + proposedAmount;
        if (total > effective + MONEY_EPS) {
            throw ApiException.badRequest(("Over-allocation refused: holding #%d has an effective value of "
                    + "%.2f (market %.2f less %.0f%% haircut); %.2f is already allocated, so at most %.2f "
                    + "remains and %.2f was requested")
                    .formatted(c.getId(), effective, c.getMarketValue(), c.getHaircut() * 100,
                            already, Math.max(0, effective - already), proposedAmount));
        }
    }

    private double activeAllocated(Long collateralId) {
        double total = 0;
        for (CollateralAllocation a : allocations.findByCollateralIdAndStatus(collateralId, ACTIVE)) {
            total += a.getAllocatedAmount();
        }
        return total;
    }

    /**
     * Changes the supervisory haircut on an obligor-level holding. This is NOT a descriptive edit:
     * the haircut sets {@link Collateral#effectiveValue()}, which IS the allocation cap, so raising
     * it can only be allowed when the live allocations still fit underneath the new cover. Refused
     * with the arithmetic named otherwise — the same guard as an allocation, applied from the other
     * side. Writes no market value.
     */
    @Transactional
    public Collateral changeHaircut(Long collateralId, double haircut, String note, String actor) {
        Collateral c = obligorLevelHolding(collateralId);
        if (haircut < 0 || haircut >= 1) {
            throw ApiException.badRequest("haircut must be a fraction in [0,1)");
        }
        double allocated = activeAllocated(collateralId);
        double newEffective = c.getMarketValue() * (1 - haircut);
        if (allocated > newEffective + MONEY_EPS) {
            throw ApiException.badRequest(("Haircut change refused: a haircut of %.0f%% leaves holding #%d "
                    + "with an effective value of %.2f, but %.2f is already allocated from it — release or "
                    + "reduce the live allocations first")
                    .formatted(haircut * 100, collateralId, newEffective, allocated));
        }
        double previous = c.getHaircut();
        c.setHaircut(haircut);
        Collateral saved = collaterals.save(c);
        audit.human(actor, "COLLATERAL_HAIRCUT_CHANGED", "Collateral", String.valueOf(collateralId),
                "Haircut on holding #%d changed %.0f%% -> %.0f%% (effective value %.0f, allocated %.0f)"
                        .formatted(collateralId, previous * 100, haircut * 100, saved.effectiveValue(),
                                allocated),
                Map.of("collateralId", collateralId, "previousHaircut", previous, "haircut", haircut,
                        "effectiveValue", saved.effectiveValue(), "allocated", round(allocated),
                        "note", String.valueOf(note)));
        return saved;
    }

    // ================================================================ 3. climate risk (advisory)

    /**
     * Captures the climate-risk attributes of an asset. Band values are validated against the
     * governed CODE_VALUE band sets when a bank has authored them; with no band set authored the
     * value is accepted and the holding records {@code UNCONFIGURED} as its band domain, so a
     * reader can always tell a governed band from an unvalidated one.
     *
     * <p>The attributes land ADVISORY: {@code climateConfirmedBy} is cleared, so a re-capture
     * always needs a fresh confirmation. Nothing here touches a figure — no haircut, no market
     * value, no capital input reads these columns.
     */
    @Transactional
    public Collateral captureClimate(Long collateralId, ClimateRequest req, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        boolean hasPhysical = req.physicalBand() != null && !req.physicalBand().isBlank();
        boolean hasTransition = req.transitionBand() != null && !req.transitionBand().isBlank();
        if (!hasPhysical && !hasTransition) {
            throw ApiException.badRequest("Supply a physicalBand and/or a transitionBand");
        }
        String physical = hasPhysical ? req.physicalBand().trim().toUpperCase(Locale.ROOT) : null;
        String transition = hasTransition ? req.transitionBand().trim().toUpperCase(Locale.ROOT) : null;
        List<String> physicalBands = masters.codeValueCodes(PHYSICAL_BAND_DOMAIN);
        List<String> transitionBands = masters.codeValueCodes(TRANSITION_BAND_DOMAIN);
        assertBand(physical, physicalBands, PHYSICAL_BAND_DOMAIN);
        assertBand(transition, transitionBands, TRANSITION_BAND_DOMAIN);

        // PARTIAL update. A capture that supplies only one band must not wipe the other: a fresh
        // physical-risk report is not a statement that the transition band is now unknown, and
        // silently discarding a band a human had already confirmed loses governed data.
        if (hasPhysical) {
            c.setClimatePhysicalBand(physical);
        }
        if (hasTransition) {
            c.setClimateTransitionBand(transition);
        }
        // Record every band set that ACTUALLY validated this capture. Naming a domain that
        // validated nothing (because it is unauthored) would defeat the field's whole purpose —
        // telling a governed band from an unvalidated free-text one.
        List<String> validatedBy = new ArrayList<>(2);
        if (hasPhysical && !physicalBands.isEmpty()) {
            validatedBy.add(PHYSICAL_BAND_DOMAIN);
        }
        if (hasTransition && !transitionBands.isEmpty()) {
            validatedBy.add(TRANSITION_BAND_DOMAIN);
        }
        String bandDomain = validatedBy.isEmpty() ? UNCONFIGURED_BANDS : String.join(",", validatedBy);

        c.setClimateHazard(req.hazard());
        c.setClimateSource(req.source().trim());
        c.setClimateBandDomain(bandDomain);
        c.setClimateAsOf(parseDate(req.asOf(), "asOf"));
        c.setClimateCapturedBy(actor);
        c.setClimateCapturedAt(Instant.now());
        // A new assessment invalidates the old confirmation — otherwise a re-capture would inherit
        // a human sign-off that was given for different figures.
        c.setClimateConfirmedBy(null);
        c.setClimateConfirmedAt(null);
        Collateral saved = collaterals.save(c);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("collateralId", collateralId);
        // The resulting state, not just what this request carried, so the trail shows the band a
        // partial capture LEFT in place rather than implying it was cleared.
        detail.put("physicalBand", String.valueOf(saved.getClimatePhysicalBand()));
        detail.put("transitionBand", String.valueOf(saved.getClimateTransitionBand()));
        detail.put("bandsSuppliedNow", (hasPhysical ? "physical" : "")
                + (hasPhysical && hasTransition ? "+" : "") + (hasTransition ? "transition" : ""));
        detail.put("hazard", String.valueOf(req.hazard()));
        detail.put("source", saved.getClimateSource());
        detail.put("bandDomain", bandDomain);
        detail.put("advisory", true);
        audit.human(actor, "COLLATERAL_CLIMATE_CAPTURED", "Collateral", String.valueOf(collateralId),
                "Captured ADVISORY climate risk on holding #%d (physical %s, transition %s, source %s)"
                        .formatted(collateralId, saved.getClimatePhysicalBand(),
                                saved.getClimateTransitionBand(), saved.getClimateSource()),
                detail);
        return saved;
    }

    /**
     * Human gate over the climate attributes: a SECOND named human confirms the assessment before
     * it is reportable as anything but advisory. SoD — the capturer may not confirm their own.
     */
    @Transactional
    public Collateral confirmClimate(Long collateralId, String note, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        if (c.getClimateCapturedBy() == null) {
            throw ApiException.badRequest("Holding #" + collateralId + " has no captured climate "
                    + "assessment to confirm");
        }
        if (c.getClimateConfirmedBy() != null) {
            throw ApiException.conflict("Climate assessment on holding #" + collateralId
                    + " is already confirmed by " + c.getClimateConfirmedBy());
        }
        if (actor != null && actor.equalsIgnoreCase(c.getClimateCapturedBy())) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + actor
                    + " captured the climate assessment on holding #" + collateralId
                    + " and may not also confirm it — a different named human must");
        }
        c.setClimateConfirmedBy(actor);
        c.setClimateConfirmedAt(Instant.now());
        Collateral saved = collaterals.save(c);
        audit.human(actor, "COLLATERAL_CLIMATE_CONFIRMED", "Collateral", String.valueOf(collateralId),
                "Confirmed climate risk on holding #%d (physical %s) captured by %s".formatted(
                        collateralId, saved.getClimatePhysicalBand(), saved.getClimateCapturedBy()),
                Map.of("collateralId", collateralId, "capturedBy", String.valueOf(saved.getClimateCapturedBy()),
                        "physicalBand", String.valueOf(saved.getClimatePhysicalBand()),
                        "note", String.valueOf(note)));
        return saved;
    }

    private static void assertBand(String value, List<String> governed, String domain) {
        if (value == null || governed.isEmpty()) {
            return;
        }
        for (String code : governed) {
            if (code.equalsIgnoreCase(value)) {
                return;
            }
        }
        throw ApiException.badRequest("'" + value + "' is not in the governed " + domain
                + " band set (" + HumanText.list(governed) + ") — author the band in the CODE_VALUE master first");
    }

    // ================================================================ 4. insurance cover

    /** Captures the insurance cover on a holding — read by the INSURANCE_EXPIRY monitoring check. */
    @Transactional
    public Collateral captureInsurance(Long collateralId, InsuranceRequest req, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        LocalDate expiry = parseDate(req.expiry(), "expiry");
        if (expiry == null) {
            throw ApiException.badRequest("expiry is required (ISO yyyy-MM-dd)");
        }
        c.setInsurancePolicyRef(req.policyRef().trim());
        c.setInsurerName(req.insurerName());
        c.setInsuranceExpiry(expiry);
        Collateral saved = collaterals.save(c);
        audit.human(actor, "COLLATERAL_INSURANCE_CAPTURED", "Collateral", String.valueOf(collateralId),
                "Insurance %s (%s) on holding #%d valid to %s".formatted(saved.getInsurancePolicyRef(),
                        String.valueOf(saved.getInsurerName()), collateralId, expiry),
                Map.of("collateralId", collateralId, "policyRef", saved.getInsurancePolicyRef(),
                        "expiry", expiry.toString()));
        return saved;
    }

    // ================================================================ 5. cash margin for derivatives

    /**
     * Lodges CASH MARGIN against a derivative exposure: creates the {@code CASH_MARGIN} holding
     * and its margin detail (derivative, CSA, mark, lien) in one act. Modelled as its own shape
     * rather than a property record with the fields reused — see {@link CollateralCashMargin}.
     */
    @Transactional
    public CollateralCashMargin lodgeCashMargin(LodgeCashMarginRequest req, String actor) {
        if (req.lodgedAmount() <= 0) {
            throw ApiException.badRequest("lodgedAmount must be positive");
        }
        double mtm = req.markToMarketExposure() == null ? 0.0 : req.markToMarketExposure();
        if (mtm < 0) {
            throw ApiException.badRequest("markToMarketExposure cannot be negative — a derivative "
                    + "that is in the bank's favour marks to zero exposure, not a negative one");
        }
        String marginType = req.marginType().trim().toUpperCase(Locale.ROOT);
        // Cash at face: a cash-margin holding's cover test is the MARK, not a supervisory haircut.
        // A bank that haircuts cross-currency margin passes one explicitly.
        double haircut = req.haircut() == null ? 0.0 : req.haircut();
        if (haircut < 0 || haircut >= 1) {
            throw ApiException.badRequest("haircut must be a fraction in [0,1)");
        }

        Collateral c = new Collateral();
        c.setApplicationId(null);
        c.setCounterpartyRef(req.counterpartyRef().trim());
        c.setCounterpartyName(req.counterpartyName());
        c.setJurisdiction(req.jurisdiction());
        c.setCurrency(req.currency().trim().toUpperCase(Locale.ROOT));
        c.setCollateralType(CASH_MARGIN_TYPE);
        c.setDescription(req.description() == null || req.description().isBlank()
                ? "%s cash margin against %s".formatted(marginType, req.derivativeRef())
                : req.description());
        c.setMarketValue(req.lodgedAmount());
        c.setHaircut(haircut);
        c.setValuationSource("CASH_MARGIN_LODGEMENT");
        c.setValuationDate(parseDate(req.asOf(), "asOf"));
        // Cash under the bank's own lien is perfected by the marking, which is a separate act.
        c.setPerfectionStatus("NOT_PERFECTED");
        Collateral holding = collaterals.save(c);

        CollateralCashMargin m = new CollateralCashMargin();
        m.setCollateralId(holding.getId());
        m.setMarginType(marginType);
        m.setDerivativeRef(req.derivativeRef().trim());
        m.setDerivativeProduct(req.derivativeProduct() == null ? null
                : req.derivativeProduct().trim().toUpperCase(Locale.ROOT));
        m.setCsaReference(req.csaReference());
        m.setCurrency(holding.getCurrency());
        m.setMarkToMarketExposure(mtm);
        m.setAsOf(parseDate(req.asOf(), "asOf"));
        m.setLienStatus("UNMARKED");
        m.setNote(req.note());
        m.setLodgedBy(actor);
        CollateralCashMargin saved = margins.save(m);

        audit.human(actor, "CASH_MARGIN_LODGED", "Collateral", String.valueOf(holding.getId()),
                "Lodged %.0f %s %s margin against %s (mark %.0f, lien UNMARKED)".formatted(
                        holding.getMarketValue(), holding.getCurrency(), marginType,
                        saved.getDerivativeRef(), mtm),
                Map.of("collateralId", holding.getId(), "marginId", saved.getId(),
                        "derivativeRef", saved.getDerivativeRef(), "marginType", marginType,
                        "lodgedAmount", holding.getMarketValue(), "markToMarketExposure", mtm));
        return saved;
    }

    /**
     * Re-marks the derivative exposure the margin is measured against. Writes the MARK only — the
     * lodged cash is the parent holding's market value and is untouched here.
     */
    @Transactional
    public CollateralCashMargin markMargin(Long marginId, MarkMarginRequest req, String actor) {
        CollateralCashMargin m = margins.findById(marginId)
                .orElseThrow(() -> ApiException.notFound("No cash margin: " + marginId));
        if (req.markToMarketExposure() < 0) {
            throw ApiException.badRequest("markToMarketExposure cannot be negative");
        }
        Collateral c = collaterals.findById(m.getCollateralId())
                .orElseThrow(() -> ApiException.notFound("No collateral: " + m.getCollateralId()));
        double previous = m.getMarkToMarketExposure();
        m.setMarkToMarketExposure(req.markToMarketExposure());
        m.setAsOf(parseDate(req.asOf(), "asOf"));
        if (req.note() != null && !req.note().isBlank()) {
            m.setNote(req.note());
        }
        CollateralCashMargin saved = margins.save(m);
        double shortfall = Math.max(0, saved.getMarkToMarketExposure() - c.getMarketValue());
        audit.human(actor, "CASH_MARGIN_MARKED", "Collateral", String.valueOf(c.getId()),
                "Marked %s to %.0f (was %.0f); lodged %.0f, shortfall %.0f".formatted(
                        saved.getDerivativeRef(), saved.getMarkToMarketExposure(), previous,
                        c.getMarketValue(), shortfall),
                Map.of("marginId", marginId, "collateralId", c.getId(),
                        "previousMark", previous, "mark", saved.getMarkToMarketExposure(),
                        "lodgedAmount", c.getMarketValue(), "shortfall", shortfall));
        return saved;
    }

    /**
     * Marks the lien over the lodged cash — what makes the margin enforceable. A separate named
     * human from the one who lodged it (SoD), because marking is the control step.
     */
    @Transactional
    public CollateralCashMargin markLien(Long marginId, LienRequest req, String actor) {
        CollateralCashMargin m = margins.findById(marginId)
                .orElseThrow(() -> ApiException.notFound("No cash margin: " + marginId));
        if ("LIEN_MARKED".equals(m.getLienStatus())) {
            throw ApiException.conflict("Lien on cash margin #" + marginId + " is already marked by "
                    + m.getLienMarkedBy());
        }
        if (actor != null && actor.equalsIgnoreCase(m.getLodgedBy())) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + actor
                    + " lodged cash margin #" + marginId + " and may not also mark the lien over it");
        }
        m.setLienStatus("LIEN_MARKED");
        m.setLienReference(req == null ? null : req.lienReference());
        m.setLienMarkedBy(actor);
        m.setLienMarkedAt(Instant.now());
        CollateralCashMargin saved = margins.save(m);
        // Cash under a marked lien is the perfected state for this shape.
        Collateral c = collaterals.findById(m.getCollateralId()).orElse(null);
        if (c != null) {
            c.setPerfectionStatus("PERFECTED");
            c.setPerfectionDate(LocalDate.now());
            collaterals.save(c);
        }
        audit.human(actor, "CASH_MARGIN_LIEN_MARKED", "Collateral", String.valueOf(m.getCollateralId()),
                "Lien marked over cash margin #%d against %s%s".formatted(marginId, saved.getDerivativeRef(),
                        saved.getLienReference() == null ? "" : " (ref " + saved.getLienReference() + ")"),
                Map.of("marginId", marginId, "collateralId", m.getCollateralId(),
                        "lienReference", String.valueOf(saved.getLienReference())));
        return saved;
    }

    /**
     * Releases the lien — the margin stops being enforceable cover.
     *
     * <p><b>SoD: the releaser may not be the actor who marked the lien.</b> Marking is a sign-off
     * that the cash is enforceable; releasing withdraws it, un-perfects the holding, and is the
     * precondition for {@link #deleteCashMargin} removing the record entirely. Without this check a
     * single actor could mark a lien, release it and delete the evidence that the bank ever held
     * enforceable cover — with only an audit trail, and no second human, standing in the way. This
     * mirrors the rule one step earlier (the marker may not be the lodger) and the platform's
     * standing treatment of an unwind: whoever signed something off does not get to reverse their
     * own sign-off alone.
     */
    @Transactional
    public CollateralCashMargin releaseLien(Long marginId, String note, String actor) {
        CollateralCashMargin m = margins.findById(marginId)
                .orElseThrow(() -> ApiException.notFound("No cash margin: " + marginId));
        if (!"LIEN_MARKED".equals(m.getLienStatus())) {
            throw ApiException.conflict("Cash margin #" + marginId + " lien is " + m.getLienStatus()
                    + " — only a marked lien can be released");
        }
        if (actor != null && actor.equalsIgnoreCase(m.getLienMarkedBy())) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + actor
                    + " marked the lien over cash margin #" + marginId
                    + " and may not also release it — releasing withdraws enforceable cover and"
                    + " opens the record to deletion, so it needs a second named human");
        }
        m.setLienStatus("RELEASED");
        m.setLienReleasedBy(actor);
        m.setLienReleasedAt(Instant.now());
        if (note != null && !note.isBlank()) {
            m.setNote(note);
        }
        CollateralCashMargin saved = margins.save(m);
        Collateral c = collaterals.findById(m.getCollateralId()).orElse(null);
        if (c != null) {
            c.setPerfectionStatus("NOT_PERFECTED");
            c.setPerfectionDate(null);
            collaterals.save(c);
        }
        audit.human(actor, "CASH_MARGIN_LIEN_RELEASED", "Collateral", String.valueOf(m.getCollateralId()),
                "Lien released over cash margin #%d against %s".formatted(marginId, saved.getDerivativeRef()),
                Map.of("marginId", marginId, "collateralId", m.getCollateralId(), "note", String.valueOf(note)));
        return saved;
    }

    /**
     * Deletes the margin detail. Refused while the lien is still marked: the marking is what makes
     * the cash enforceable cover, so it must be released — a separate, audited human act — before
     * the record can go. Deleting the detail is what lets the parent CASH_MARGIN holding be deleted.
     */
    @Transactional
    public void deleteCashMargin(Long marginId, String actor) {
        CollateralCashMargin m = margins.findById(marginId)
                .orElseThrow(() -> ApiException.notFound("No cash margin: " + marginId));
        if ("LIEN_MARKED".equals(m.getLienStatus())) {
            throw ApiException.conflict("Cash margin #" + marginId + " still has a MARKED lien — "
                    + "release it before deleting the margin");
        }
        margins.delete(m);
        audit.human(actor, "CASH_MARGIN_DELETED", "Collateral", String.valueOf(m.getCollateralId()),
                "Deleted cash-margin detail #%d against %s".formatted(marginId, m.getDerivativeRef()),
                Map.of("marginId", marginId, "collateralId", m.getCollateralId(),
                        "derivativeRef", m.getDerivativeRef()));
    }

    @Transactional(readOnly = true)
    public CashMarginView cashMargin(Long marginId) {
        CollateralCashMargin m = margins.findById(marginId)
                .orElseThrow(() -> ApiException.notFound("No cash margin: " + marginId));
        Collateral c = collaterals.findById(m.getCollateralId())
                .orElseThrow(() -> ApiException.notFound("No collateral: " + m.getCollateralId()));
        return toMarginView(m, c);
    }

    /**
     * Every revaluation raised against ONE holding, newest first.
     *
     * <p>Exists because an obligor-level holding has no application reference, so the
     * application-scoped listing ({@code /api/collateral-intel/{ref}/revaluations}) cannot show its
     * rows. Without this, a PENDING movement on such a holding — including one a MARKET_DATA feed
     * fan-out raised — would be reachable only by whoever kept the id the POST returned, and
     * pending market-value movements would pile up unseen in front of the human apply-gate.
     */
    @Transactional(readOnly = true)
    public List<CollateralRevaluation> revaluationsForHolding(Long collateralId) {
        if (!collaterals.existsById(collateralId)) {
            throw ApiException.notFound("No collateral: " + collateralId);
        }
        return revaluations.findByCollateralIdOrderByIdDesc(collateralId);
    }

    // ================================================================ 6. collateral 360

    /**
     * Collateral 360 for one obligor: every holding, what it is allocated to, what it is worth
     * after haircut, how much cover is still free, its climate profile and every open trigger.
     * Read-only and deterministic — assembled from the register, nothing is recomputed or inferred.
     */
    @Transactional(readOnly = true)
    public Obligor360 obligor360(String counterpartyRef) {
        List<Collateral> holdings = collaterals.findByCounterpartyRefOrderByIdAsc(counterpartyRef);
        List<HoldingView> views = new ArrayList<>();
        double totalMv = 0, totalEff = 0, totalAllocated = 0, marginLodged = 0, marginShortfall = 0;
        int obligorLevel = 0, climateAssessed = 0, climateConfirmed = 0, marginHoldings = 0;
        int openTriggers = 0, acknowledgedTriggers = 0;
        Map<String, Integer> byType = new TreeMap<>();
        Map<String, Integer> bySeverity = new TreeMap<>();
        for (Collateral c : holdings) {
            HoldingView v = toView(c);
            views.add(v);
            totalMv += c.getMarketValue();
            totalEff += c.effectiveValue();
            totalAllocated += v.allocatedTotal();
            if (c.obligorLevel()) {
                obligorLevel++;
            }
            if (c.getClimatePhysicalBand() != null || c.getClimateTransitionBand() != null) {
                climateAssessed++;
            }
            if (c.getClimateConfirmedBy() != null) {
                climateConfirmed++;
            }
            if (v.cashMargin() != null) {
                marginHoldings++;
                marginLodged += v.cashMargin().lodgedAmount();
                marginShortfall += v.cashMargin().shortfall();
            }
            acknowledgedTriggers += v.acknowledgedTriggers();
            for (MonitoringItemView t : v.triggers()) {
                if ("ACKNOWLEDGED".equals(t.status())) {
                    continue;      // still listed on the holding, but not counted as open
                }
                openTriggers++;
                byType.merge(t.triggerType(), 1, Integer::sum);
                bySeverity.merge(t.severity(), 1, Integer::sum);
            }
        }
        return new Obligor360(counterpartyRef, holdings.size(), obligorLevel, holdings.size() - obligorLevel,
                round(totalMv), round(totalEff), round(totalAllocated), round(totalEff - totalAllocated),
                openTriggers, acknowledgedTriggers, byType, bySeverity, climateAssessed,
                climateConfirmed, marginHoldings, round(marginLodged), round(marginShortfall), views);
    }

    // ================================================================ helpers

    /** A holding that must be obligor-level: the deal-scoped shape is not allocatable. */
    private Collateral obligorLevelHolding(Long collateralId) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        if (c.getApplicationId() != null) {
            throw ApiException.badRequest("Collateral #" + collateralId + " is DEAL-SCOPED (it belongs to "
                    + "application " + c.getApplicationId() + " and is wholly assigned to it). Only an "
                    + "obligor-level holding — one created with no application — can be allocated across "
                    + "deals; that keeps the deal's authoritative cover figure untouched by this register");
        }
        return c;
    }

    private static boolean sameFacility(Long a, Long b) {
        return a == null ? b == null : a.equals(b);
    }

    private Map<String, Object> allocationDetail(Collateral c, CollateralAllocation a) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("allocationId", a.getId());
        detail.put("collateralId", c.getId());
        detail.put("applicationReference", a.getApplicationReference());
        detail.put("facilityId", String.valueOf(a.getFacilityId()));
        detail.put("counterpartyRef", String.valueOf(a.getCounterpartyRef()));
        detail.put("allocatedAmount", a.getAllocatedAmount());
        detail.put("effectiveValue", c.effectiveValue());
        detail.put("totalAllocatedAfter", round(activeAllocated(c.getId())));
        return detail;
    }

    private HoldingView toView(Collateral c) {
        List<AllocationView> allocViews = allocations.findByCollateralIdOrderByIdAsc(c.getId()).stream()
                .map(CollateralJourneyService::toAllocationView).toList();
        double allocated = allocViews.stream().filter(a -> ACTIVE.equals(a.status()))
                .mapToDouble(AllocationView::allocatedAmount).sum();
        CashMarginView margin = margins.findByCollateralId(c.getId())
                .map(m -> toMarginView(m, c)).orElse(null);
        // Live items = everything not CLOSED, so an ACKNOWLEDGED item stays visible. The COUNT,
        // though, is of OPEN items only — otherwise acknowledging an item left the "open triggers"
        // stat and its amber badge unmoved, making the human gate look like it did nothing.
        List<MonitoringItemView> live = new ArrayList<>();
        int openCount = 0;
        int ackCount = 0;
        for (CollateralMonitoringItem i : monitoring.findByCollateralIdOrderByIdDesc(c.getId())) {
            if ("CLOSED".equals(i.getStatus())) {
                continue;
            }
            live.add(toMonitoringView(i, c.getCollateralType()));
            if ("ACKNOWLEDGED".equals(i.getStatus())) {
                ackCount++;
            } else {
                openCount++;
            }
        }
        return new HoldingView(c.getId(), c.obligorLevel(), c.getApplicationId(),
                c.getApplicationId() == null ? null : applications.findById(c.getApplicationId())
                        .map(LoanApplication::getReference).orElse(null),
                c.getFacilityId(), c.getCounterpartyRef(), c.getCounterpartyName(), c.getJurisdiction(),
                c.getCollateralType(), c.getDescription(), c.getCurrency(),
                c.getMarketValue(), c.getHaircut(), round(c.effectiveValue()),
                str(c.getValuationDate()), c.getValuationSource(), c.getOwner(), c.getLocation(),
                c.getPerfectionStatus(), str(c.getPerfectionDate()),
                c.getInsurancePolicyRef(), c.getInsurerName(), str(c.getInsuranceExpiry()),
                toClimateView(c), margin,
                round(allocated), round(c.effectiveValue() - allocated), allocViews,
                openCount, ackCount, live);
    }

    private static ClimateView toClimateView(Collateral c) {
        if (c.getClimatePhysicalBand() == null && c.getClimateTransitionBand() == null) {
            return null;
        }
        return new ClimateView(c.getClimatePhysicalBand(), c.getClimateTransitionBand(),
                c.getClimateHazard(), c.getClimateSource(), c.getClimateBandDomain(),
                str(c.getClimateAsOf()), c.getClimateCapturedBy(), str(c.getClimateCapturedAt()),
                c.getClimateConfirmedBy(), str(c.getClimateConfirmedAt()), c.climateAdvisory());
    }

    /**
     * {@code lodgedAmount} is read from the PARENT holding, never stored on the margin row, so
     * there is exactly one place a lodged cash figure lives. Coverage arithmetic is deterministic.
     */
    private static CashMarginView toMarginView(CollateralCashMargin m, Collateral c) {
        double lodged = c.getMarketValue();
        double coverage = lodged - m.getMarkToMarketExposure();
        double shortfall = Math.max(0, -coverage);
        return new CashMarginView(m.getId(), m.getCollateralId(), m.getMarginType(), m.getDerivativeRef(),
                m.getDerivativeProduct(), m.getCsaReference(), m.getCurrency(), round(lodged),
                round(m.getMarkToMarketExposure()), round(coverage), round(shortfall),
                shortfall <= MONEY_EPS, m.getLienStatus(), m.getLienReference(), m.getLienMarkedBy(),
                str(m.getAsOf()), m.getLodgedBy(), m.getNote());
    }

    private static AllocationView toAllocationView(CollateralAllocation a) {
        return new AllocationView(a.getId(), a.getCollateralId(), a.getApplicationId(),
                a.getApplicationReference(), a.getFacilityId(), a.getFacilityReference(),
                a.getCounterpartyRef(), a.getCounterpartyName(), a.getAllocatedAmount(), a.getCurrency(),
                a.getStatus(), a.getRevisions(), a.getAllocatedBy(), str(a.getAllocatedAt()),
                a.getLastChangedBy(), a.getReleasedBy(), str(a.getReleasedAt()), a.getNote());
    }

    static MonitoringItemView toMonitoringView(CollateralMonitoringItem i, String collateralType) {
        return new MonitoringItemView(i.getId(), i.getCollateralId(), collateralType,
                i.getCounterpartyRef(), i.getApplicationReference(), i.getTriggerType(), i.getPhase(),
                i.getSeverity(), i.getStatus(), i.isAdvisory(), i.getThresholdSource(),
                i.getThresholdValue(), i.getObservedValue(), i.getSummary(), i.getDetail(),
                str(i.getRaisedAt()), str(i.getLastSeenAt()), i.getOccurrences(),
                i.getAcknowledgedBy(), i.getClosedBy(), i.getCloseNote());
    }

    static LocalDate parseDate(String raw, String field) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        try {
            return LocalDate.parse(raw.trim());
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest("Invalid " + field + "; expected ISO yyyy-MM-dd");
        }
    }

    private static String str(Object o) {
        return o == null ? null : o.toString();
    }

    /** Two-decimal rounding for money / ratio figures on the read models. */
    static double round(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
