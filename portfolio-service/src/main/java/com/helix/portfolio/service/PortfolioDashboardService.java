package com.helix.portfolio.service;

import com.helix.common.web.ApiException;
import com.helix.portfolio.entity.EclResult;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.entity.RarocTracking;
import com.helix.portfolio.reports.ReportSourceClient;
import com.helix.portfolio.repo.ExposureRecordRepository;
import com.helix.portfolio.repo.RarocTrackingRepository;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.function.Supplier;

/**
 * Theme M: the portfolio dashboard — DPD buckets, related-party exposure, average yield, the top-N ECL and the top
 * defaulters. Every figure is deterministic and read from the book of record; nothing is written (the ECL is the
 * summary's own computation, previewed, never saved). Book money is stated in ONE currency with its basis
 * ({@link BookMoney}): SINGLE_CURRENCY, FX_CONVERTED at limit-service's governed FX, or FX_UNAVAILABLE with the
 * per-currency figures and a null (Not stated) book figure. Every threshold comes from the governed PROVISIONING pack
 * the ECL engine reads (the SMA bands, the IRAC classes, the stage-3 cut): none is written here.
 *
 * <ul>
 *   <li><b>DPD buckets</b>: the exposure's delinquency class under its pack — the IRAC class when not STANDARD, else
 *       its SMA class when the pack classifies SMA, else CURRENT (0 DPD) or OVERDUE_STANDARD.</li>
 *   <li><b>Related party</b>: exposures to counterparties flagged {@code relatedPartyLending} on counterparty-service
 *       (read strictly: unreadable is NOT_STATED with the reason, never 0).</li>
 *   <li><b>Average yield</b>: the EAD-weighted average of the projected recommended rate recorded at origination
 *       (RAROC tracking), in the unit pricing stated it; deals with no tracking row are counted, not assumed.</li>
 *   <li><b>Top-N ECL</b>: ranked by the reported provision in the basis currency; with FX_UNAVAILABLE no cross-currency
 *       ranking is stated and each currency is ranked on its own.</li>
 *   <li><b>Top defaulters</b>: ECL stage 3 under the pack, by days past due.</li>
 * </ul>
 */
@Service
public class PortfolioDashboardService {

    static final String READ = "READ";
    static final String NOT_STATED = "NOT_STATED";

    private final ExposureRecordRepository exposures;
    private final RarocTrackingRepository raroc;
    private final PortfolioService portfolio;
    private final BookCurrencyPolicy currencies;
    private final ReportSourceClient sources;

    public PortfolioDashboardService(ExposureRecordRepository exposures, RarocTrackingRepository raroc,
                                     PortfolioService portfolio, BookCurrencyPolicy currencies,
                                     ReportSourceClient sources) {
        this.exposures = exposures;
        this.raroc = raroc;
        this.portfolio = portfolio;
        this.currencies = currencies;
        this.sources = sources;
    }

    public Map<String, Object> dashboard(String requestedReportingCurrency, Integer topN) {
        int n = topN == null ? 10 : topN;
        if (n < 1 || n > 100) throw ApiException.badRequest("topN must be between 1 and 100");
        String reporting = currencies.reporting(requestedReportingCurrency);
        List<ExposureRecord> book = new ArrayList<>(exposures.findAll());
        book.sort(Comparator.comparing(ExposureRecord::getApplicationReference));

        Map<String, Long> countByCcy = new TreeMap<>();
        for (ExposureRecord e : book) countByCcy.merge(BookMoney.ccyOf(e), 1L, Long::sum);
        Supplier<com.helix.portfolio.client.BookFxClient.FxSnapshot> snap = currencies.lazySnapshot();
        BookMoney.Basis basis = BookMoney.basis(countByCcy.keySet(), reporting, snap);

        Map<String, EclResult> ecl = new LinkedHashMap<>();
        Map<String, com.helix.portfolio.client.PortfolioUpstreamClient.RulePackDto> packs = new HashMap<>();   // one pack read per jurisdiction
        Map<String, StagingRules> staging = new HashMap<>();   // Theme Q (Q3): one staging read per jurisdiction
        for (ExposureRecord e : book) {
            com.helix.portfolio.client.PortfolioUpstreamClient.RulePackDto pack = packs.computeIfAbsent(String.valueOf(e.getJurisdiction()),
                    j -> portfolio.provisioningPack(e.getJurisdiction()));
            StagingRules st = staging.computeIfAbsent(String.valueOf(e.getJurisdiction()),
                    j -> portfolio.stagingRules(e.getJurisdiction()));
            ecl.put(e.getApplicationReference(), portfolio.eclPreview(e, pack, st));
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("asOf", java.time.Instant.now().toString());
        out.put("exposures", book.size());
        out.put("reportingCurrency", reporting);
        out.put("totalsCurrency", basis.totalsCurrency());
        out.put("currencyBasis", basis.basis());
        out.put("fxEvidence", basis.evidence());
        out.put("countByCurrency", countByCcy);
        out.put("warnings", basis.warnings(countByCcy, "a book figure"));
        out.put("dpdBuckets", dpdBuckets(book, ecl, basis));
        out.put("relatedParty", relatedParty(book, basis));
        out.put("averageYield", averageYield(book, basis));
        out.put("topEcl", topEcl(book, ecl, basis, n));
        out.put("topDefaulters", topDefaulters(book, ecl, n));
        // The whole stage-3 count (the list above is only its top N).
        out.put("defaulters", book.stream().filter(e -> "STAGE_3".equals(ecl.get(e.getApplicationReference()).getStage())).count());
        out.put("provenance", "DETERMINISTIC");
        return out;
    }

    static String delinquencyClass(ExposureRecord e, EclResult r) {
        String irac = r.getIracClass();
        if (irac != null && !"STANDARD".equals(irac)) return irac;
        String sma = r.getSmaClass();
        if (sma != null && !"NONE".equals(sma)) return sma;
        return e.getDaysPastDue() <= 0 ? "CURRENT" : "OVERDUE_STANDARD";
    }

    private static final List<String> BUCKET_ORDER = List.of("CURRENT", "OVERDUE_STANDARD", "SMA_0", "SMA_1", "SMA_2",
            "SUB_STANDARD", "DOUBTFUL", "LOSS");

    private List<Map<String, Object>> dpdBuckets(List<ExposureRecord> book, Map<String, EclResult> ecl,
                                                 BookMoney.Basis basis) {
        Map<String, List<ExposureRecord>> by = new LinkedHashMap<>();
        for (String b : BUCKET_ORDER) by.put(b, new ArrayList<>());
        for (ExposureRecord e : book) {
            by.computeIfAbsent(delinquencyClass(e, ecl.get(e.getApplicationReference())), k -> new ArrayList<>()).add(e);
        }
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map.Entry<String, List<ExposureRecord>> en : by.entrySet()) {
            List<ExposureRecord> rows = en.getValue();
            Map<String, Double> eadByCcy = new TreeMap<>();
            Integer min = null, max = null;
            for (ExposureRecord e : rows) {
                eadByCcy.merge(BookMoney.ccyOf(e), e.getEad(), Double::sum);
                min = min == null ? e.getDaysPastDue() : Math.min(min, e.getDaysPastDue());
                max = max == null ? e.getDaysPastDue() : Math.max(max, e.getDaysPastDue());
            }
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("bucket", en.getKey());
            m.put("exposures", rows.size());
            m.put("dpdMin", min);
            m.put("dpdMax", max);
            m.put("eadByCurrency", BookMoney.rounded(eadByCcy));
            m.put("ead", rows.isEmpty() ? 0.0 : basis.total(eadByCcy));
            out.add(m);
        }
        return out;
    }

    private Map<String, Object> relatedParty(List<ExposureRecord> book, BookMoney.Basis basis) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("source", "counterparty GET /api/counterparties (relatedPartyLending)");
        Set<String> related = new HashSet<>();
        try {
            for (Map<String, Object> c : sources.list("Related-party exposure", "counterparty", "/api/counterparties")) {
                if (Boolean.TRUE.equals(c.get("relatedPartyLending")) && c.get("reference") != null) {
                    related.add(String.valueOf(c.get("reference")));
                }
            }
        } catch (ApiException e) {
            m.put("status", NOT_STATED);
            m.put("reason", e.getMessage());
            m.put("ead", null);
            return m;
        }
        Map<String, Double> eadByCcy = new TreeMap<>();
        List<Map<String, Object>> rows = new ArrayList<>();
        for (ExposureRecord e : book) {
            if (!related.contains(e.getCounterpartyRef())) continue;
            eadByCcy.merge(BookMoney.ccyOf(e), e.getEad(), Double::sum);
            rows.add(line(e, null));
        }
        m.put("status", READ);
        m.put("counterparties", related.size());
        m.put("exposures", rows.size());
        m.put("eadByCurrency", BookMoney.rounded(eadByCcy));
        m.put("ead", rows.isEmpty() ? 0.0 : basis.total(eadByCcy));
        m.put("rows", rows);
        return m;
    }

    private Map<String, Object> averageYield(List<ExposureRecord> book, BookMoney.Basis basis) {
        Map<String, Double> rateByDeal = new HashMap<>();
        for (RarocTracking t : raroc.findAll()) {
            if (t.isOrigination() && t.getApplicationReference() != null) {
                rateByDeal.put(t.getApplicationReference(), t.getProjectedRecommendedRate());
            }
        }
        Map<String, double[]> perCcy = new TreeMap<>();   // [sum(rate*ead), sum(ead)]
        double weighted = 0, weight = 0;
        boolean bookStated = basis.stated();
        int withRate = 0, withoutRate = 0;
        for (ExposureRecord e : book) {
            Double rate = rateByDeal.get(e.getApplicationReference());
            if (rate == null) {
                withoutRate++;
                continue;
            }
            withRate++;
            String ccy = BookMoney.ccyOf(e);
            double[] acc = perCcy.computeIfAbsent(ccy, k -> new double[2]);
            acc[0] += rate * e.getEad();
            acc[1] += e.getEad();
            Double f = factor(basis, ccy);
            if (f == null) {
                bookStated = false;
            } else {
                weighted += rate * e.getEad() * f;
                weight += e.getEad() * f;
            }
        }
        Map<String, Object> byCcy = new TreeMap<>();
        perCcy.forEach((c, a) -> byCcy.put(c, a[1] > 0 ? round6(a[0] / a[1]) : null));
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("basis", "EAD_WEIGHTED_PROJECTED_RECOMMENDED_RATE_AT_ORIGINATION");
        m.put("source", "portfolio RAROC tracking (origination rows): projectedRecommendedRate, as pricing stated it");
        m.put("unit", "AS_PRICED");
        m.put("dealsWithRate", withRate);
        m.put("dealsWithoutRate", withoutRate);
        m.put("byCurrency", byCcy);
        m.put("averageYield", bookStated && weight > 0 ? round6(weighted / weight) : null);
        if (withRate == 0) m.put("reason", "no booked exposure has a RAROC tracking row at origination");
        else if (!bookStated) m.put("reason", "the EAD weights could not be stated in one currency (" + basis.basis() + ")");
        return m;
    }

    private Map<String, Object> topEcl(List<ExposureRecord> book, Map<String, EclResult> ecl, BookMoney.Basis basis,
                                       int n) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("measure", "reportedProvision (ECL engine, governed PROVISIONING pack)");
        if (basis.stated()) {
            List<ExposureRecord> sorted = new ArrayList<>(book);
            sorted.sort(Comparator.comparingDouble((ExposureRecord e) ->
                            -ecl.get(e.getApplicationReference()).getReportedProvision() * factor(basis, BookMoney.ccyOf(e)))
                    .thenComparing(ExposureRecord::getApplicationReference));
            List<Map<String, Object>> rows = new ArrayList<>();
            for (ExposureRecord e : sorted.subList(0, Math.min(n, sorted.size()))) {
                Map<String, Object> r = line(e, ecl.get(e.getApplicationReference()));
                r.put("provisionInBasis", BookMoney.round2(ecl.get(e.getApplicationReference()).getReportedProvision()
                        * factor(basis, BookMoney.ccyOf(e))));
                rows.add(r);
            }
            m.put("ranking", basis.basis());
            m.put("rankingCurrency", basis.totalsCurrency());
            m.put("rows", rows);
        } else {
            m.put("ranking", NOT_STATED);
            m.put("reason", "the provisions are in currencies with no governed rate between them, so no single ranking "
                    + "is stated; each currency is ranked on its own");
            Map<String, List<Map<String, Object>>> perCcy = new TreeMap<>();
            Map<String, List<ExposureRecord>> group = new TreeMap<>();
            for (ExposureRecord e : book) group.computeIfAbsent(BookMoney.ccyOf(e), k -> new ArrayList<>()).add(e);
            group.forEach((c, list) -> {
                list.sort(Comparator.comparingDouble((ExposureRecord e) ->
                        -ecl.get(e.getApplicationReference()).getReportedProvision())
                        .thenComparing(ExposureRecord::getApplicationReference));
                List<Map<String, Object>> rows = new ArrayList<>();
                for (ExposureRecord e : list.subList(0, Math.min(n, list.size()))) {
                    rows.add(line(e, ecl.get(e.getApplicationReference())));
                }
                perCcy.put(c, rows);
            });
            m.put("rows", null);
            m.put("byCurrency", perCcy);
        }
        return m;
    }

    private List<Map<String, Object>> topDefaulters(List<ExposureRecord> book, Map<String, EclResult> ecl, int n) {
        List<ExposureRecord> d = new ArrayList<>();
        for (ExposureRecord e : book) if ("STAGE_3".equals(ecl.get(e.getApplicationReference()).getStage())) d.add(e);
        d.sort(Comparator.comparingInt((ExposureRecord e) -> -e.getDaysPastDue())
                .thenComparing(ExposureRecord::getApplicationReference));
        List<Map<String, Object>> rows = new ArrayList<>();
        for (ExposureRecord e : d.subList(0, Math.min(n, d.size()))) rows.add(line(e, ecl.get(e.getApplicationReference())));
        return rows;
    }

    /** A per-exposure line, every amount in the exposure's own currency. */
    private static Map<String, Object> line(ExposureRecord e, EclResult r) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("applicationReference", e.getApplicationReference());
        m.put("counterpartyRef", e.getCounterpartyRef());
        m.put("counterpartyName", e.getCounterpartyName());
        m.put("currency", BookMoney.ccyOf(e));
        m.put("ead", BookMoney.round2(e.getEad()));
        m.put("daysPastDue", e.getDaysPastDue());
        m.put("finalGrade", e.getFinalGrade());
        if (r != null) {
            m.put("stage", r.getStage());
            m.put("iracClass", r.getIracClass());
            m.put("reportedProvision", r.getReportedProvision());
        }
        return m;
    }

    /** The multiplier into the basis currency: 1 for SINGLE_CURRENCY, the governed rate for FX_CONVERTED, else null. */
    private static Double factor(BookMoney.Basis basis, String ccy) {
        if (!basis.stated()) return null;
        if (BookMoney.SINGLE_CURRENCY.equals(basis.basis())) return 1.0;
        return basis.ratesUsed().get(ccy);
    }

    private static double round6(double v) {
        return Math.round(v * 1_000_000.0) / 1_000_000.0;
    }
}
