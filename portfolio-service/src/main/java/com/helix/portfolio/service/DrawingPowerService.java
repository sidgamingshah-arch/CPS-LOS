package com.helix.portfolio.service;

import com.helix.common.audit.AuditService;
import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.web.ApiException;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import com.helix.portfolio.client.PortfolioUpstreamClient.RulePackDto;
import com.helix.portfolio.dto.Dtos.BorrowingBaseRequest;
import com.helix.portfolio.entity.DrawingPowerAssessment;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.repo.DrawingPowerAssessmentRepository;
import com.helix.portfolio.repo.ExposureRecordRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Working-capital drawing-power monitoring (RBI DP norms). Deterministic + advisory:
 * DP = stock×(1−stockMargin) + eligibleDebtors×(1−debtorMargin) − creditors from the borrowing
 * base, where {@code eligibleDebtors = debtors − bookDebtsAgedBeyondThreshold} (RBI makes aged
 * receivables ineligible; the threshold is pack-driven via {@code dp_debtor_ageing_days}). The
 * eligible drawing is min(DP, sanctioned limit). A shortfall (outstanding &gt; eligible DP) is
 * flagged for the watchlist. Fund/non-fund framing is resolved from the FACILITY_MASTER config
 * master and recorded, since DP is a fund-based concept. This never touches the limit ledger —
 * the authoritative utilisation figure is unchanged. Only active when the jurisdiction's
 * pack enables it ({@code drawing_power_enabled}); otherwise the endpoint is inert.
 */
@Service
public class DrawingPowerService {

    private final DrawingPowerAssessmentRepository repo;
    private final ExposureRecordRepository exposures;
    private final PortfolioUpstreamClient upstream;
    private final AuditService audit;
    private final FacilityTypeResolver facilityTypes;

    public DrawingPowerService(DrawingPowerAssessmentRepository repo, ExposureRecordRepository exposures,
                               PortfolioUpstreamClient upstream, AuditService audit,
                               FacilityTypeResolver facilityTypes) {
        this.repo = repo;
        this.exposures = exposures;
        this.upstream = upstream;
        this.audit = audit;
        this.facilityTypes = facilityTypes;
    }

    @Transactional
    public DrawingPowerAssessment compute(String reference, BorrowingBaseRequest req, String actor) {
        ExposureRecord e = exposures.findByApplicationReference(reference)
                .orElseThrow(() -> ApiException.notFound("No booked exposure for " + reference));
        RulePackDto pack = upstream.pack(e.getJurisdiction(), "PROVISIONING",
                new RulePackDto("fallback_dp", 0, Map.of()));
        if (pack.number("drawing_power_enabled", 0) < 1) {
            throw ApiException.conflict(
                    "Drawing-power monitoring is not configured for jurisdiction " + e.getJurisdiction());
        }
        // A borrowing-base line cannot be negative. Rejecting (rather than silently clamping) is
        // deliberate: a sign-convention flip in a stock-statement feed would otherwise INFLATE
        // drawing power — negative creditors add to DP — so a genuine over-drawing would report as
        // "within DP". Bad data must surface, not be absorbed.
        List<String> negatives = new java.util.ArrayList<>();
        if (req.stock() < 0) negatives.add("stock");
        if (req.debtors() < 0) negatives.add("debtors");
        if (req.creditors() < 0) negatives.add("creditors");
        if (req.debtorsOver90Days() < 0) negatives.add("debtorsOver90Days");
        if (req.sanctionedLimit() < 0) negatives.add("sanctionedLimit");
        if (req.outstanding() < 0) negatives.add("outstanding");
        if (!negatives.isEmpty()) {
            throw ApiException.badRequest(
                    "Borrowing-base figures cannot be negative: " + String.join(", ", negatives));
        }
        double stockMargin = pack.number("dp_stock_margin_pct", 0.25);
        double debtorMargin = pack.number("dp_debtor_margin_pct", 0.40);
        // RBI DP norm: book debts aged beyond the threshold are INELIGIBLE — they drop out of the
        // debtor base before the debtor margin is applied. The threshold is pack-driven (never a code
        // branch); an absent `debtorsOver90Days` is 0.0, so a pre-existing borrowing base is unchanged.
        int ageingDays = (int) Math.round(pack.number("dp_debtor_ageing_days", 90));
        double agedDebtors = Math.max(0.0, Math.min(req.debtorsOver90Days(), req.debtors()));
        double eligibleDebtors = Math.max(0.0, req.debtors() - agedDebtors);
        double dp = Math.max(0.0,
                req.stock() * (1 - stockMargin) + eligibleDebtors * (1 - debtorMargin) - req.creditors());
        double sanctioned = req.sanctionedLimit();
        double eligible = sanctioned > 0 ? Math.min(dp, sanctioned) : dp;
        double outstanding = req.outstanding();
        boolean capped = outstanding > eligible;
        double shortfall = Math.max(0.0, outstanding - eligible);

        DrawingPowerAssessment a = new DrawingPowerAssessment();
        a.setApplicationReference(reference);
        a.setFacilityRef(req.facilityRef());
        a.setStock(req.stock());
        a.setDebtors(req.debtors());
        a.setCreditors(req.creditors());
        a.setStockMarginPct(stockMargin);
        a.setDebtorMarginPct(debtorMargin);
        a.setDebtorsOver90Days(round2(agedDebtors));
        a.setDebtorAgeingDays(ageingDays);
        a.setEligibleDebtors(round2(eligibleDebtors));
        // Fund/non-fund framing comes from the FACILITY_MASTER config master, not a code table.
        // Drawing power is a fund-based working-capital concept; an unknown type stays UNKNOWN
        // rather than being asserted as fund-based.
        //
        // Resolve the type of the facility ACTUALLY being assessed. ExposureRecord.facilityType is
        // the application-level headline type, so on a multi-facility deal (a working-capital line
        // plus an LC) it describes a different facility than req.facilityRef() — which would stamp
        // FUND_BASED on a letter of credit and make the NON_FUND_BASED caveat unreachable in
        // exactly the case it exists for. Fall back to the deal-level type only when the facility
        // cannot be resolved (origination unreachable, or a ref that is not a facility of the deal).
        String facilityType = upstream.facilityTypeFor(reference, req.facilityRef());
        if (facilityType == null || facilityType.isBlank()) {
            facilityType = e.getFacilityType();
        }
        // LITERAL_THEN_CANONICAL (FacilityTypeResolver): the FACILITY_MASTER row authored under the
        // type as given wins; only when there is none does the declared canonical code apply, so a
        // facility typed LC finds the LETTER_OF_CREDIT classification instead of reading UNKNOWN.
        // A CAM format resolves to UNKNOWN and never borrows a canonical classification — a memo
        // layout has no fund/non-fund nature.
        String resolved = facilityType == null || facilityType.isBlank() ? null
                : facilityTypes.resolve(facilityType,
                        upstream.facilityClassifications(e.getJurisdiction()));
        String classification = resolved == null ? "UNKNOWN" : resolved;
        a.setFacilityType(facilityType);
        a.setFacilityClassification(classification);
        a.setDrawingPower(round2(dp));
        a.setSanctionedLimit(sanctioned);
        a.setOutstanding(outstanding);
        a.setShortfall(round2(shortfall));
        a.setCapped(capped);
        a.setAdvisory(true);
        a.setCurrency(req.currency() == null ? e.getCurrency() : req.currency());
        a.setProvisioningPackCode(pack.code());
        a.setProvisioningPackVersion(pack.version());
        Map<String, Object> comp = new LinkedHashMap<>();
        comp.put("stockEligible", round2(req.stock() * (1 - stockMargin)));
        comp.put("debtorsGross", round2(req.debtors()));
        comp.put("debtorsExcludedAged", round2(agedDebtors));
        comp.put("debtorAgeingDays", ageingDays);
        comp.put("debtorsEligibleBase", round2(eligibleDebtors));
        comp.put("debtorsEligible", round2(eligibleDebtors * (1 - debtorMargin)));
        comp.put("creditors", req.creditors());
        comp.put("eligibleDrawingPower", round2(eligible));
        comp.put("facilityType", facilityType);
        comp.put("facilityClassification", classification);
        a.setComponents(comp);
        DrawingPowerAssessment saved = repo.save(a);

        audit.engine("DRAWING_POWER_COMPUTED", "Application", reference,
                "Drawing power %.0f (eligible %.0f) vs outstanding %.0f on %s [%s] — %s; excluded %.0f of book debts aged >%dd"
                        .formatted(dp, eligible, outstanding, req.facilityRef(), classification,
                                capped ? "SHORTFALL" : "within DP", agedDebtors, ageingDays),
                Map.of("facilityRef", req.facilityRef(), "drawingPower", round2(dp),
                        "eligible", round2(eligible), "outstanding", outstanding,
                        "capped", capped, "shortfall", round2(shortfall), "advisory", true,
                        "debtorsExcludedAged", round2(agedDebtors), "debtorAgeingDays", ageingDays,
                        "facilityClassification", classification));
        return saved;
    }

    @Transactional(readOnly = true)
    public List<DrawingPowerAssessment> history(String reference, String facilityRef) {
        return facilityRef == null || facilityRef.isBlank()
                ? repo.findByApplicationReferenceOrderByIdDesc(reference)
                : repo.findByApplicationReferenceAndFacilityRefOrderByIdDesc(reference, facilityRef);
    }

    private double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
