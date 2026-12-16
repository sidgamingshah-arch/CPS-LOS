package com.helix.portfolio.service;

import com.helix.common.web.ApiException;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import com.helix.portfolio.entity.EwsSignal;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.entity.RarocTracking;
import com.helix.portfolio.repo.EclResultRepository;
import com.helix.portfolio.repo.EwsSignalRepository;
import com.helix.portfolio.repo.ExposureRecordRepository;
import com.helix.portfolio.repo.RarocTrackingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * Customer-360 (per-borrower) and Portfolio-360 (book-level) aggregations.
 * Data already lives across the services; here we compose a single payload for
 * the dashboards (PRD Customer-360 / Portfolio-360 widgets).
 */
@Service
public class CustomerPortfolio360Service {

    private final ExposureRecordRepository exposures;
    private final EclResultRepository ecl;
    private final EwsSignalRepository signals;
    private final RarocTrackingRepository raroc;
    private final PortfolioUpstreamClient upstream;
    private final BookCurrencyPolicy currencies;

    public CustomerPortfolio360Service(ExposureRecordRepository exposures, EclResultRepository ecl,
                                       EwsSignalRepository signals, RarocTrackingRepository raroc,
                                       PortfolioUpstreamClient upstream, BookCurrencyPolicy currencies) {
        this.currencies = currencies;
        this.exposures = exposures;
        this.ecl = ecl;
        this.signals = signals;
        this.raroc = raroc;
        this.upstream = upstream;
    }

    // --------------------------------------------------------------- Customer-360

    @Transactional(readOnly = true)
    public Map<String, Object> customer360(String reference) {
        ExposureRecord exp = exposures.findByApplicationReference(reference)
                .orElseThrow(() -> ApiException.notFound("No booked exposure for " + reference));

        Map<String, Object> profile = new LinkedHashMap<>();
        profile.put("counterpartyRef", exp.getCounterpartyRef());
        profile.put("counterpartyName", exp.getCounterpartyName());
        profile.put("segment", exp.getSegment());
        profile.put("jurisdiction", exp.getJurisdiction());
        profile.put("internalRating", exp.getFinalGrade());

        // Every amount of one borrower's view is in the exposure's own currency, named beside it.
        Map<String, Object> limits = new LinkedHashMap<>();
        limits.put("ead", exp.getEad());
        limits.put("rwa", exp.getRwa());
        limits.put("capitalRequired", exp.getCapitalRequired());
        limits.put("daysPastDue", exp.getDaysPastDue());
        limits.put("status", exp.getStatus());
        limits.put("currency", exp.getCurrency());

        // Triggers / EWS
        List<EwsSignal> sigs = signals.findByApplicationReferenceOrderByScoreDesc(reference);
        Map<String, Long> sigsBySeverity = new TreeMap<>();
        sigs.forEach(s -> sigsBySeverity.merge(s.getSeverity(), 1L, Long::sum));

        // Financials & ratios — sourced from origination (single read).
        Map<String, Object> creditInputs = upstream.getMap("origination", "/api/applications/{r}/credit-inputs", reference);
        Map<String, Object> financials = creditInputs.get("latestFinancials") instanceof Map<?, ?> m1
                ? (Map<String, Object>) m1 : Map.of();
        Map<String, Object> ratios = creditInputs.get("ratios") instanceof Map<?, ?> m2
                ? (Map<String, Object>) m2 : Map.of();

        // External outlook (industry benchmark from masters; we use config endpoint).
        Map<String, Object> industry = Map.of();
        List<Map<String, Object>> bench = upstream.getList("config", "/api/masters/INDUSTRY_BENCHMARK");
        for (Map<String, Object> r : bench) {
            if (exp.getSegment() != null && exp.getSegment().equalsIgnoreCase(String.valueOf(r.get("recordKey")))) {
                industry = r.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
                break;
            }
        }

        // Covenants
        Map<String, Object> covenants = Map.of(
                "count", upstream.getList("decision", "/api/decisions/{r}/covenants", reference).size(),
                "tests", upstream.getList("decision", "/api/decisions/{r}/covenants/tests", reference).size());

        // RAROC tracking
        List<RarocTracking> rrs = raroc.findByApplicationReferenceOrderByComputedAtAsc(reference);
        Map<String, Object> raroCSummary = rrs.isEmpty() ? Map.of("tracked", false) :
                Map.of("tracked", true,
                        "projected", rrs.get(0).getProjectedRaroc(),
                        "latestActual", rrs.get(rrs.size() - 1).getActualRaroc(),
                        "latestVariance", rrs.get(rrs.size() - 1).getVariance(),
                        "materialMiss", rrs.get(rrs.size() - 1).getAbsVariancePct() > 0.25);

        // Provisioning
        Map<String, Object> ecll = ecl.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference)
                .map(e -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("stage", e.getStage());
                    m.put("reportedProvision", e.getReportedProvision());
                    m.put("policy", e.getReportedProvisionPolicy());
                    m.put("currency", exp.getCurrency());
                    return m;
                })
                .orElse(Map.of("stage", "—"));

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("reference", reference);
        out.put("borrowerProfile", profile);
        out.put("limitsAndUtilisation", limits);
        out.put("triggersAndBreaches", Map.of("openSignals", sigs.stream().filter(s -> "OPEN".equals(s.getStatus())).count(),
                "bySeverity", sigsBySeverity, "recent", sigs.stream().limit(5).toList()));
        out.put("financials", financials);
        out.put("ratios", ratios);
        out.put("covenants", covenants);
        out.put("raroc", raroCSummary);
        out.put("provisioning", ecll);
        out.put("externalOutlook", Map.of("industryBenchmark", industry));
        return out;
    }

    // --------------------------------------------------------------- Portfolio-360

    @Transactional(readOnly = true)
    public Map<String, Object> portfolio360(String filterRm) {
        return portfolio360(filterRm, null);
    }

    /**
     * The book-level 360. EAD and RWA are kept per currency first ({@code eadByCurrency}, {@code rwaByCurrency},
     * and each EAD breakdown as {@code by<Dim>Currency}: bucket → currency → EAD, unconverted). {@code totalEad},
     * {@code totalRwa} and the legacy {@code byInternalRating} / {@code bySegment} / {@code byJurisdiction} /
     * {@code byVintageYear} maps are each ONE figure in {@code totalsCurrency} under {@link BookMoney}'s rule
     * (the book's own currency, else the reporting currency at limit-service's governed FX, else null with a
     * warning). They used to add INR, AED and USD amounts as one unit. {@code byStatus} is a count.
     */
    @Transactional(readOnly = true)
    public Map<String, Object> portfolio360(String filterRm, String requestedReportingCurrency) {
        String reporting = currencies.reporting(requestedReportingCurrency);
        List<ExposureRecord> all = exposures.findAll();
        if (filterRm != null && !filterRm.isBlank()) {
            // RM tagging lives in counterparty-service; for now this is a passthrough seam.
        }
        Map<String, Long> countByCcy = new TreeMap<>();
        Map<String, Double> eadByCcy = new TreeMap<>();
        Map<String, Double> rwaByCcy = new TreeMap<>();
        BookMoney.Buckets bySegment = new BookMoney.Buckets();
        BookMoney.Buckets byGrade = new BookMoney.Buckets();
        BookMoney.Buckets byJurisdiction = new BookMoney.Buckets();
        BookMoney.Buckets byVintageYear = new BookMoney.Buckets();
        Map<String, Long> byStatus = new TreeMap<>();
        for (ExposureRecord e : all) {
            String ccy = BookMoney.ccyOf(e);
            countByCcy.merge(ccy, 1L, Long::sum);
            eadByCcy.merge(ccy, e.getEad(), Double::sum);
            rwaByCcy.merge(ccy, e.getRwa(), Double::sum);
            bySegment.add(safe(e.getSegment()), ccy, e.getEad());
            byGrade.add(safe(e.getFinalGrade()), ccy, e.getEad());
            byJurisdiction.add(safe(e.getJurisdiction()), ccy, e.getEad());
            byStatus.merge(safe(e.getStatus()), 1L, Long::sum);
            if (e.getCreatedAt() != null) {
                String year = String.valueOf(e.getCreatedAt().atZone(java.time.ZoneOffset.UTC).getYear());
                byVintageYear.add(year, ccy, e.getEad());
            }
        }
        BookMoney.Basis basis = BookMoney.basis(countByCcy.keySet(), reporting, currencies.lazySnapshot());
        long openSigs = signals.findByStatusOrderByScoreDesc("OPEN").size();

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("exposureCount", all.size());
        out.put("totalEad", basis.total(eadByCcy));
        out.put("totalRwa", basis.total(rwaByCcy));
        out.put("openSignals", openSigs);
        out.put("byInternalRating", byGrade.stated(basis));
        out.put("bySegment", bySegment.stated(basis));
        out.put("byJurisdiction", byJurisdiction.stated(basis));
        out.put("byStatus", byStatus);
        out.put("byVintageYear", byVintageYear.stated(basis));
        out.put("reportingCurrency", reporting);
        out.put("totalsCurrency", basis.totalsCurrency());
        out.put("basis", basis.basis());
        out.put("exposureCountByCurrency", countByCcy);
        out.put("eadByCurrency", BookMoney.rounded(eadByCcy));
        out.put("rwaByCurrency", BookMoney.rounded(rwaByCcy));
        out.put("byInternalRatingCurrency", byGrade.raw());
        out.put("bySegmentCurrency", bySegment.raw());
        out.put("byJurisdictionCurrency", byJurisdiction.raw());
        out.put("byVintageYearCurrency", byVintageYear.raw());
        out.put("fxSnapshot", basis.evidence());
        out.put("warnings", basis.warnings(countByCcy, "the Portfolio-360 totals"));
        return out;
    }

    private String safe(String s) {
        return s == null ? "UNKNOWN" : s;
    }

    private double round(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
