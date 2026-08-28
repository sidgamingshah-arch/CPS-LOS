package com.helix.origination.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.dto.CollateralJourneyDtos.MonitoringItemView;
import com.helix.origination.dto.CollateralJourneyDtos.ScanResult;
import com.helix.origination.dto.CollateralJourneyDtos.SkippedCheck;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.CollateralAllocation;
import com.helix.origination.entity.CollateralCashMargin;
import com.helix.origination.entity.CollateralMonitoringItem;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.CollateralAllocationRepository;
import com.helix.origination.repo.CollateralCashMarginRepository;
import com.helix.origination.repo.CollateralMonitoringItemRepository;
import com.helix.origination.repo.CollateralRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * PRE / POST-DISBURSEMENT COLLATERAL MONITORING — the advisory trigger register over held
 * collateral, and the 360 read of it.
 *
 * <h2>Governance</h2>
 * A scan is DETERMINISTIC (no model anywhere in it) and its only write is a
 * {@link CollateralMonitoringItem} row. A trigger RAISES A VISIBLE ITEM; it never moves a figure —
 * not the market value, not the haircut, not the perfection status, not any capital input. Every
 * item is {@code advisory = true} and stamped SYSTEM on the trail; a named human acknowledges or
 * closes it, and the remediation itself happens on the existing governed paths (a fresh
 * revaluation through the apply-gate, a renewed policy, a perfection step).
 *
 * <h2>Thresholds are configuration, not code</h2>
 * Every age / overdue threshold is read from the COLLATERAL_MASTER at scan time
 * ({@code valuationMaxAgeDays}, {@code insuranceExpiryWarnDays}, {@code perfectionMaxDays}).
 * <b>An unconfigured age/overdue check does not run</b> — it is reported as a SKIPPED check naming
 * the config key that would enable it, rather than firing on a built-in default nobody chose.
 *
 * <p>LTV_DRIFT is the one exception, and deliberately so: it shares the revaluation path's
 * {@code ltvThreshold} resolver (built-in fallback included) so a feed-driven revaluation and a
 * monitoring trigger can never disagree about the same holding. When the master carries no
 * threshold, the item's {@code thresholdSource} says the value came from the built-in default
 * instead of claiming a COLLATERAL_MASTER provenance that does not exist.
 *
 * <p>Either way the threshold that raised an item is stamped onto the row, so re-authoring the
 * master visibly moves the trigger.
 */
@Service
public class CollateralMonitoringService {

    /** Float tolerance for money comparisons; not a policy value. */
    private static final double MONEY_EPS = 1e-6;

    private static final String OPEN = "OPEN";
    private static final String ACKNOWLEDGED = "ACKNOWLEDGED";
    private static final String CLOSED = "CLOSED";
    private static final String PRE = "PRE_DISBURSEMENT";
    private static final String POST = "POST_DISBURSEMENT";
    /** The one deal status that means money is out of the door. */
    private static final String DISBURSED = "DISBURSED";

    private static final String T_VALUATION = "VALUATION_STALE";
    private static final String T_INSURANCE = "INSURANCE_EXPIRY";
    private static final String T_PERFECTION = "PERFECTION_OVERDUE";
    private static final String T_LTV = "LTV_DRIFT";
    private static final String T_MARGIN = "MARGIN_SHORTFALL";
    private static final String T_OVER_ALLOCATED = "ALLOCATION_OVER_COVER";

    private static final String K_VALUATION = "valuationMaxAgeDays";
    private static final String K_INSURANCE = "insuranceExpiryWarnDays";
    private static final String K_PERFECTION = "perfectionMaxDays";
    private static final String K_LTV = "ltvThreshold";

    private final CollateralRepository collaterals;
    private final CollateralAllocationRepository allocations;
    private final CollateralCashMarginRepository margins;
    private final CollateralMonitoringItemRepository items;
    private final LoanApplicationRepository applications;
    private final OriginationMasterClient masters;
    private final CollateralIntelligenceService intel;
    private final AuditService audit;

    public CollateralMonitoringService(CollateralRepository collaterals,
                                        CollateralAllocationRepository allocations,
                                        CollateralCashMarginRepository margins,
                                        CollateralMonitoringItemRepository items,
                                        LoanApplicationRepository applications,
                                        OriginationMasterClient masters,
                                        CollateralIntelligenceService intel,
                                        AuditService audit) {
        this.collaterals = collaterals;
        this.allocations = allocations;
        this.margins = margins;
        this.items = items;
        this.applications = applications;
        this.masters = masters;
        this.intel = intel;
        this.audit = audit;
    }

    // ================================================================ scan entry points

    /** Every holding anchored to an obligor — deal-scoped and obligor-level alike. */
    @Transactional
    public ScanResult scanObligor(String counterpartyRef, String actor) {
        List<Collateral> holdings = collaterals.findByCounterpartyRefOrderByIdAsc(counterpartyRef);
        return scan("OBLIGOR", counterpartyRef, "Counterparty", counterpartyRef, holdings, actor);
    }

    /**
     * Every holding inside a deal's structure PLUS every obligor-level holding with a live
     * allocation to it — the collateral a deal actually stands on.
     */
    @Transactional
    public ScanResult scanApplication(String reference, String actor) {
        LoanApplication app = applications.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No application: " + reference));
        Map<Long, Collateral> scope = new LinkedHashMap<>();
        for (Collateral c : collaterals.findByApplicationId(app.getId())) {
            scope.put(c.getId(), c);
        }
        for (CollateralAllocation a : allocations.findByApplicationReferenceAndStatus(app.getReference(), "ACTIVE")) {
            collaterals.findById(a.getCollateralId()).ifPresent(c -> scope.putIfAbsent(c.getId(), c));
        }
        return scan("APPLICATION", app.getReference(), "Application", app.getReference(),
                new ArrayList<>(scope.values()), actor);
    }

    @Transactional
    public ScanResult scanHolding(Long collateralId, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        return scan("HOLDING", String.valueOf(collateralId), "Collateral", String.valueOf(collateralId),
                List.of(c), actor);
    }

    // ================================================================ the scan

    private ScanResult scan(String scope, String scopeRef, String subjectType, String subjectId,
                            List<Collateral> holdings, String actor) {
        LocalDate today = LocalDate.now();
        Map<Long, String> statusCache = new HashMap<>();
        Set<String> ran = new LinkedHashSet<>();
        Map<String, SkippedCheck> skipped = new LinkedHashMap<>();
        List<Long> raisedIds = new ArrayList<>();
        int refreshed = 0;
        int resolved = 0;
        List<MonitoringItemView> openItems = new ArrayList<>();

        for (Collateral c : holdings) {
            String jurisdiction = jurisdictionOf(c);
            String phase = phaseOf(c, statusCache);
            String appRef = applicationRefOf(c, statusCache);
            List<Finding> findings = new ArrayList<>();
            // Which checks ran for THIS holding. Scoped per holding, not per scan: a check that
            // is configured for one collateral type and not another must not be allowed to close
            // the other type's open item just because it ran somewhere in the same scan.
            Set<String> ranHere = new LinkedHashSet<>();

            // ---- 1. valuation staleness
            Double maxAge = masters.collateralThresholdDays(K_VALUATION, c.getCollateralType(), jurisdiction);
            if (maxAge == null) {
                skip(skipped, T_VALUATION, K_VALUATION);
            } else {
                mark(ran, ranHere, T_VALUATION);
                LocalDate basis = c.getValuationDate() != null ? c.getValuationDate() : createdOn(c);
                if (basis != null) {
                    long age = ChronoUnit.DAYS.between(basis, today);
                    if (age > maxAge) {
                        findings.add(new Finding(T_VALUATION, "WARN", (double) age, maxAge,
                                "COLLATERAL_MASTER." + K_VALUATION,
                                ("Valuation on holding #%d is %d day(s) old (as of %s); the configured "
                                        + "maximum age is %.0f day(s)").formatted(c.getId(), age, basis, maxAge),
                                Map.of("valuationBasis", basis.toString(), "ageDays", age)));
                    }
                }
            }

            // ---- 2. insurance expiry
            Double warnDays = masters.collateralThresholdDays(K_INSURANCE, c.getCollateralType(), jurisdiction);
            if (warnDays == null) {
                skip(skipped, T_INSURANCE, K_INSURANCE);
            } else if (c.getInsuranceExpiry() != null) {
                mark(ran, ranHere, T_INSURANCE);
                long daysUntil = ChronoUnit.DAYS.between(today, c.getInsuranceExpiry());
                if (daysUntil <= warnDays) {
                    boolean expired = daysUntil < 0;
                    findings.add(new Finding(T_INSURANCE, expired ? "BREACH" : "WARN",
                            (double) daysUntil, warnDays, "COLLATERAL_MASTER." + K_INSURANCE,
                            expired
                                    ? "Insurance %s on holding #%d EXPIRED on %s (%d day(s) ago)".formatted(
                                            c.getInsurancePolicyRef(), c.getId(), c.getInsuranceExpiry(), -daysUntil)
                                    : ("Insurance %s on holding #%d expires on %s, in %d day(s); the "
                                            + "configured warning window is %.0f day(s)").formatted(
                                                    c.getInsurancePolicyRef(), c.getId(), c.getInsuranceExpiry(),
                                                    daysUntil, warnDays),
                            Map.of("policyRef", String.valueOf(c.getInsurancePolicyRef()),
                                    "expiry", c.getInsuranceExpiry().toString(), "daysUntilExpiry", daysUntil)));
                }
            } else {
                // Configured, but this asset carries no policy — the check ran and found nothing
                // to test. Recorded as run so the report does not imply it was skipped.
                mark(ran, ranHere, T_INSURANCE);
            }

            // ---- 3. perfection overdue
            Double maxPerfDays = masters.collateralThresholdDays(K_PERFECTION, c.getCollateralType(), jurisdiction);
            if (maxPerfDays == null) {
                skip(skipped, T_PERFECTION, K_PERFECTION);
            } else {
                mark(ran, ranHere, T_PERFECTION);
                LocalDate held = createdOn(c);
                if (!"PERFECTED".equalsIgnoreCase(String.valueOf(c.getPerfectionStatus())) && held != null) {
                    long days = ChronoUnit.DAYS.between(held, today);
                    if (days > maxPerfDays) {
                        findings.add(new Finding(T_PERFECTION, "WARN", (double) days, maxPerfDays,
                                "COLLATERAL_MASTER." + K_PERFECTION,
                                ("Holding #%d has been %s for %d day(s); the configured perfection window "
                                        + "is %.0f day(s)").formatted(c.getId(), c.getPerfectionStatus(), days,
                                                maxPerfDays),
                                Map.of("perfectionStatus", String.valueOf(c.getPerfectionStatus()),
                                        "heldSince", held.toString(), "daysHeld", days)));
                    }
                }
            }

            // ---- 4. LTV drift. Deliberately uses the SAME resolver (and therefore the same
            // conservative built-in fallback) as the revaluation path, so a feed-driven revaluation
            // and a monitoring trigger can never disagree about the same holding's threshold. That
            // fallback is why this check still runs unconfigured — but the item then SAYS SO:
            // thresholdSource names the built-in rather than falsely claiming a COLLATERAL_MASTER
            // provenance the master does not have.
            mark(ran, ranHere, T_LTV);
            Double authoredLtv = masters.authoredLtvThreshold(c.getCollateralType(), jurisdiction);
            double ltvThreshold = authoredLtv != null ? authoredLtv
                    : OriginationMasterClient.DEFAULT_LTV_THRESHOLD;
            String ltvSource = authoredLtv != null
                    ? "COLLATERAL_MASTER." + K_LTV
                    : "built-in conservative default (no COLLATERAL_MASTER." + K_LTV + " authored)";
            double exposure = intel.exposureFor(c);
            if (c.getMarketValue() > 0 && exposure > 0) {
                double ltv = exposure / c.getMarketValue();
                String severity = CollateralIntelligenceService.ltvSeverity(ltv, ltvThreshold);
                if (!"INFO".equals(severity)) {
                    findings.add(new Finding(T_LTV, severity, round(ltv), ltvThreshold, ltvSource,
                            ("LTV on holding #%d is %.2f (exposure %.0f / market value %.0f) against a "
                                    + "threshold of %.2f from %s").formatted(c.getId(), ltv, exposure,
                                            c.getMarketValue(), ltvThreshold, ltvSource),
                            Map.of("exposure", round(exposure), "marketValue", c.getMarketValue(),
                                    "ltv", round(ltv), "thresholdAuthored", authoredLtv != null)));
                }
            }

            // ---- 5. cash-margin shortfall (definitional: the mark exceeds the lodged cash)
            Optional<CollateralCashMargin> margin = margins.findByCollateralId(c.getId());
            if (margin.isPresent()) {
                mark(ran, ranHere, T_MARGIN);
                CollateralCashMargin m = margin.get();
                double shortfall = m.getMarkToMarketExposure() - c.getMarketValue();
                if (shortfall > MONEY_EPS) {
                    findings.add(new Finding(T_MARGIN, "BREACH", round(shortfall), c.getMarketValue(),
                            "definitional: mark-to-market exposure exceeds the lodged cash",
                            ("Cash margin on holding #%d is short by %.0f — %s marks at %.0f against %.0f "
                                    + "lodged (lien %s)").formatted(c.getId(), shortfall, m.getDerivativeRef(),
                                            m.getMarkToMarketExposure(), c.getMarketValue(), m.getLienStatus()),
                            Map.of("derivativeRef", m.getDerivativeRef(),
                                    "markToMarketExposure", m.getMarkToMarketExposure(),
                                    "lodgedAmount", c.getMarketValue(), "lienStatus", m.getLienStatus())));
                }
            }

            // ---- 6. over-allocated cover (arises when a holding is revalued DOWN after allocation)
            if (c.obligorLevel()) {
                mark(ran, ranHere, T_OVER_ALLOCATED);
                double allocated = 0;
                for (CollateralAllocation a : allocations.findByCollateralIdAndStatus(c.getId(), "ACTIVE")) {
                    allocated += a.getAllocatedAmount();
                }
                double effective = c.effectiveValue();
                if (allocated > effective + MONEY_EPS) {
                    findings.add(new Finding(T_OVER_ALLOCATED, "BREACH", round(allocated), round(effective),
                            "derived: effective value (market value net of haircut)",
                            ("Holding #%d is over-allocated: %.0f allocated against an effective value of "
                                    + "%.0f — a revaluation has eroded the cover behind live allocations"
                                    ).formatted(c.getId(), allocated, effective),
                            Map.of("allocated", round(allocated), "effectiveValue", round(effective),
                                    "marketValue", c.getMarketValue(), "haircut", c.getHaircut())));
                }
            }

            // ---- upsert the findings, resolve what has cleared
            Set<String> firing = new LinkedHashSet<>();
            for (Finding f : findings) {
                firing.add(f.triggerType());
                Optional<CollateralMonitoringItem> existing = items
                        .findFirstByCollateralIdAndTriggerTypeAndStatusNotOrderByIdDesc(
                                c.getId(), f.triggerType(), CLOSED);
                if (existing.isPresent()) {
                    CollateralMonitoringItem i = existing.get();
                    i.setSeverity(f.severity());
                    i.setObservedValue(f.observed());
                    i.setThresholdValue(f.threshold());
                    i.setThresholdSource(f.thresholdSource());
                    i.setSummary(f.summary());
                    i.setDetail(detailOf(c, f, phase));
                    i.setPhase(phase);
                    i.setApplicationReference(appRef);
                    i.setLastSeenAt(Instant.now());
                    i.setOccurrences(i.getOccurrences() + 1);
                    items.save(i);
                    refreshed++;
                    // Deliberately NOT audited: a daily scan that still sees the same condition
                    // would otherwise write one audit row per holding per day for no new fact.
                } else {
                    CollateralMonitoringItem i = new CollateralMonitoringItem();
                    i.setCollateralId(c.getId());
                    i.setCounterpartyRef(c.getCounterpartyRef());
                    i.setApplicationReference(appRef);
                    i.setTriggerType(f.triggerType());
                    i.setPhase(phase);
                    i.setSeverity(f.severity());
                    i.setStatus(OPEN);
                    i.setAdvisory(true);
                    i.setThresholdSource(f.thresholdSource());
                    i.setThresholdValue(f.threshold());
                    i.setObservedValue(f.observed());
                    i.setSummary(f.summary());
                    i.setDetail(detailOf(c, f, phase));
                    i.setLastSeenAt(Instant.now());
                    CollateralMonitoringItem saved = items.save(i);
                    raisedIds.add(saved.getId());
                    // Deterministic scan -> SYSTEM on the trail, never AI.
                    audit.engine("COLLATERAL_TRIGGER_RAISED", "Collateral", String.valueOf(c.getId()),
                            "[%s/%s] %s".formatted(f.triggerType(), f.severity(), f.summary()),
                            detailOf(c, f, phase));
                }
            }
            // Anything open that this scan no longer sees has cleared — close it rather than
            // leaving a stale trigger on the queue. This is what makes a threshold re-authoring
            // visibly move the trigger in BOTH directions.
            for (String triggerType : List.of(T_VALUATION, T_INSURANCE, T_PERFECTION, T_LTV,
                    T_MARGIN, T_OVER_ALLOCATED)) {
                if (firing.contains(triggerType) || !ranHere.contains(triggerType)) {
                    continue;
                }
                Optional<CollateralMonitoringItem> stale = items
                        .findFirstByCollateralIdAndTriggerTypeAndStatusNotOrderByIdDesc(
                                c.getId(), triggerType, CLOSED);
                if (stale.isPresent()) {
                    CollateralMonitoringItem i = stale.get();
                    i.setStatus(CLOSED);
                    i.setClosedBy("system");
                    i.setClosedAt(Instant.now());
                    i.setCloseNote("Condition no longer met at scan");
                    items.save(i);
                    resolved++;
                    audit.engine("COLLATERAL_TRIGGER_RESOLVED", "Collateral", String.valueOf(c.getId()),
                            "[%s] cleared at scan — item #%d closed".formatted(triggerType, i.getId()),
                            Map.of("collateralId", c.getId(), "triggerType", triggerType, "itemId", i.getId()));
                }
            }
            for (CollateralMonitoringItem i : items.findByCollateralIdOrderByIdDesc(c.getId())) {
                if (!CLOSED.equals(i.getStatus())) {
                    openItems.add(CollateralJourneyService.toMonitoringView(i, c.getCollateralType()));
                }
            }
        }

        String summary = ("Collateral monitoring scan over %d holding(s) [%s %s]: %d raised, %d refreshed, "
                + "%d resolved; %d check(s) skipped (unconfigured)").formatted(holdings.size(), scope,
                scopeRef, raisedIds.size(), refreshed, resolved, skipped.size());
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("scope", scope);
        detail.put("scopeRef", scopeRef);
        detail.put("holdingsScanned", holdings.size());
        detail.put("raised", raisedIds);
        detail.put("refreshed", refreshed);
        detail.put("resolved", resolved);
        detail.put("checksRun", new ArrayList<>(ran));
        detail.put("checksSkipped", skipped.keySet());
        detail.put("advisory", true);
        detail.put("scannedBy", actor);
        audit.engine("COLLATERAL_MONITORING_SCANNED", subjectType, subjectId, summary, detail);

        return new ScanResult(scope, scopeRef, true, holdings.size(), raisedIds.size(), refreshed, resolved,
                new ArrayList<>(ran), new ArrayList<>(skipped.values()), openItems);
    }

    // ================================================================ human gates on an item

    /** A named human takes ownership of an advisory item. Writes no figure. */
    @Transactional
    public CollateralMonitoringItem acknowledge(Long itemId, String note, String actor) {
        CollateralMonitoringItem i = items.findById(itemId)
                .orElseThrow(() -> ApiException.notFound("No monitoring item: " + itemId));
        if (!OPEN.equals(i.getStatus())) {
            throw ApiException.conflict("Monitoring item #" + itemId + " is " + i.getStatus());
        }
        i.setStatus(ACKNOWLEDGED);
        i.setAcknowledgedBy(actor);
        i.setAcknowledgedAt(Instant.now());
        CollateralMonitoringItem saved = items.save(i);
        audit.human(actor, "COLLATERAL_TRIGGER_ACKNOWLEDGED", "Collateral",
                String.valueOf(i.getCollateralId()),
                "Acknowledged %s item #%d on holding #%d".formatted(i.getTriggerType(), itemId,
                        i.getCollateralId()),
                Map.of("itemId", itemId, "triggerType", i.getTriggerType(), "note", String.valueOf(note)));
        return saved;
    }

    /**
     * A named human closes an item. Closing records that the condition was dealt with; it does not
     * itself change the underlying figure, and a later scan will simply re-raise the item if the
     * condition is still true — so a close can never be used to hide a live breach.
     */
    @Transactional
    public CollateralMonitoringItem close(Long itemId, String note, String actor) {
        CollateralMonitoringItem i = items.findById(itemId)
                .orElseThrow(() -> ApiException.notFound("No monitoring item: " + itemId));
        if (CLOSED.equals(i.getStatus())) {
            throw ApiException.conflict("Monitoring item #" + itemId + " is already CLOSED");
        }
        i.setStatus(CLOSED);
        i.setClosedBy(actor);
        i.setClosedAt(Instant.now());
        i.setCloseNote(note);
        CollateralMonitoringItem saved = items.save(i);
        audit.human(actor, "COLLATERAL_TRIGGER_CLOSED", "Collateral", String.valueOf(i.getCollateralId()),
                "Closed %s item #%d on holding #%d".formatted(i.getTriggerType(), itemId, i.getCollateralId()),
                Map.of("itemId", itemId, "triggerType", i.getTriggerType(), "note", String.valueOf(note)));
        return saved;
    }

    @Transactional(readOnly = true)
    public List<MonitoringItemView> itemsForHolding(Long collateralId) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        return items.findByCollateralIdOrderByIdDesc(collateralId).stream()
                .map(i -> CollateralJourneyService.toMonitoringView(i, c.getCollateralType())).toList();
    }

    @Transactional(readOnly = true)
    public List<MonitoringItemView> itemsForObligor(String counterpartyRef) {
        List<MonitoringItemView> out = new ArrayList<>();
        for (CollateralMonitoringItem i : items.findByCounterpartyRefOrderByIdDesc(counterpartyRef)) {
            String type = collaterals.findById(i.getCollateralId())
                    .map(Collateral::getCollateralType).orElse(null);
            out.add(CollateralJourneyService.toMonitoringView(i, type));
        }
        return out;
    }

    // ================================================================ helpers

    /** One finding from one check on one holding, before it becomes (or refreshes) a row. */
    private record Finding(String triggerType, String severity, Double observed, Double threshold,
                           String thresholdSource, String summary, Map<String, Object> extra) {
    }

    /** Records that a check ran, both for the scan report and for this holding's resolve pass. */
    private static void mark(Set<String> scanWide, Set<String> thisHolding, String triggerType) {
        scanWide.add(triggerType);
        thisHolding.add(triggerType);
    }

    private static void skip(Map<String, SkippedCheck> skipped, String triggerType, String configKey) {
        skipped.putIfAbsent(triggerType, new SkippedCheck(triggerType, configKey,
                "No " + configKey + " authored on the COLLATERAL_MASTER for this collateral type — "
                        + "the check does not run rather than firing on a built-in default"));
    }

    private Map<String, Object> detailOf(Collateral c, Finding f, String phase) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("collateralId", c.getId());
        d.put("collateralType", c.getCollateralType());
        d.put("counterpartyRef", String.valueOf(c.getCounterpartyRef()));
        d.put("triggerType", f.triggerType());
        d.put("severity", f.severity());
        d.put("phase", phase);
        d.put("thresholdSource", f.thresholdSource());
        d.put("thresholdValue", f.threshold());
        d.put("observedValue", f.observed());
        d.put("advisory", true);
        if (f.extra() != null) {
            d.putAll(f.extra());
        }
        return d;
    }

    /** A deal-scoped holding inherits its deal's regime; an obligor-level one carries its own. */
    private String jurisdictionOf(Collateral c) {
        if (c.getApplicationId() == null) {
            return c.getJurisdiction();
        }
        return applications.findById(c.getApplicationId())
                .map(LoanApplication::getJurisdiction).orElse(c.getJurisdiction());
    }

    /**
     * Money out of the door is what makes monitoring POST-disbursement. A deal-scoped holding
     * follows its own deal; an obligor-level one is post-disbursement as soon as any live
     * allocation points at a disbursed deal.
     */
    private String phaseOf(Collateral c, Map<Long, String> statusCache) {
        if (c.getApplicationId() != null) {
            return DISBURSED.equalsIgnoreCase(String.valueOf(statusOf(c.getApplicationId(), statusCache)))
                    ? POST : PRE;
        }
        for (CollateralAllocation a : allocations.findByCollateralIdAndStatus(c.getId(), "ACTIVE")) {
            if (a.getApplicationId() != null
                    && DISBURSED.equalsIgnoreCase(String.valueOf(statusOf(a.getApplicationId(), statusCache)))) {
                return POST;
            }
        }
        return PRE;
    }

    /** The deal an item is filed under: the holding's own, else the first live allocation's. */
    private String applicationRefOf(Collateral c, Map<Long, String> statusCache) {
        if (c.getApplicationId() != null) {
            return applications.findById(c.getApplicationId())
                    .map(LoanApplication::getReference).orElse(null);
        }
        for (CollateralAllocation a : allocations.findByCollateralIdAndStatus(c.getId(), "ACTIVE")) {
            statusOf(a.getApplicationId(), statusCache);   // warm the cache for phaseOf
            return a.getApplicationReference();
        }
        return null;
    }

    private String statusOf(Long applicationId, Map<Long, String> cache) {
        if (applicationId == null) {
            return null;
        }
        return cache.computeIfAbsent(applicationId, id -> applications.findById(id)
                .map(LoanApplication::getStatus).orElse(""));
    }

    private static LocalDate createdOn(Collateral c) {
        return c.getCreatedAt() == null ? null : LocalDate.ofInstant(c.getCreatedAt(), ZoneOffset.UTC);
    }

    private static double round(double v) {
        return Math.round(v * 10000.0) / 10000.0;
    }
}
