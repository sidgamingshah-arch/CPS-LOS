package com.helix.portfolio.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.portfolio.dto.PeerDtos.GradeShare;
import com.helix.portfolio.dto.PeerDtos.MetricStat;
import com.helix.portfolio.dto.PeerDtos.PeerBenchmarkView;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.entity.RarocTracking;
import com.helix.portfolio.repo.ExposureRecordRepository;
import com.helix.portfolio.repo.RarocTrackingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Cross-cutting PEER-COHORT benchmarking. For a subject deal/obligor it assembles a cohort of
 * COMPARABLE booked exposures (same segment, then sector where the sample allows) and reports, per
 * metric (PD, LGD, RWA-density, EAD, RAROC, priced rate), the cohort distribution (P25/median/P75 +
 * mean + count) and the subject's value + percentile position. It also reports the cohort's grade mix.
 *
 * <p>This is the engine behind the peer panels shown on Risk Lab, Pricing Lab and the Credit Proposal
 * — one benchmark, many screens. It is DETERMINISTIC statistics over the real booked book (no GenAI,
 * no trained model) and strictly ADVISORY: it never writes or becomes an authoritative figure. The
 * subject may be pre-booking (metrics supplied by the caller) or already booked (auto-filled here).</p>
 */
@Service
public class PeerCohortService {

    /** Minimum cohort size before we broaden the basis (sector→segment→all) to stay statistically meaningful. */
    private static final int MIN_COHORT = 5;

    private final ExposureRecordRepository exposures;
    private final RarocTrackingRepository raroc;
    private final AuditService audit;
    private final BookCurrencyPolicy currencies;

    public PeerCohortService(ExposureRecordRepository exposures, RarocTrackingRepository raroc, AuditService audit,
                             BookCurrencyPolicy currencies) {
        this.exposures = exposures;
        this.raroc = raroc;
        this.audit = audit;
        this.currencies = currencies;
    }

    /** Metrics a caller may supply for the subject (nulls = "don't position the subject on this metric"). */
    public record SubjectMetrics(Double pd, Double lgd, Double ead, Double rwa, Double raroc, Double rate) {
        Double rwaDensity() {
            return (ead != null && ead > 0 && rwa != null) ? rwa / ead : null;
        }
    }

    /** Benchmark a subject described by cohort keys + (optional) metrics — used pre-booking (Risk/Pricing Lab). */
    @Transactional
    public PeerBenchmarkView benchmark(String subjectRef, String segment, String sector, String grade,
                                       SubjectMetrics subject, String actor) {
        return benchmark(subjectRef, segment, sector, grade, subject, null, actor);
    }

    /**
     * As above, with the currency the subject's EAD is stated in. The EAD metric is the only money metric: the
     * cohort's EADs are converted into ONE currency at limit-service's governed FX before any percentile is
     * taken (the subject's currency when known, else the book reporting currency), and a peer whose currency
     * has no governed rate is left out of that metric and named in {@code warnings}. With no subject currency
     * the subject is not positioned on EAD (its percentile is null): its amount's unit is unknown. PD, LGD,
     * RWA density, RAROC and rate are ratios and need no conversion. The EAD percentiles used to be taken
     * over INR, AED and USD amounts as if they were one unit.
     */
    @Transactional
    public PeerBenchmarkView benchmark(String subjectRef, String segment, String sector, String grade,
                                       SubjectMetrics subject, String subjectCurrency, String actor) {
        if (segment == null || segment.isBlank()) {
            throw ApiException.badRequest("segment is required to build a peer cohort");
        }
        List<ExposureRecord> book = exposures.findAll().stream()
                .filter(e -> "ACTIVE".equalsIgnoreCase(e.getStatus() == null ? "ACTIVE" : e.getStatus()))
                .filter(e -> subjectRef == null || !subjectRef.equals(e.getApplicationReference()))
                .toList();

        // Broaden the basis until the cohort is statistically meaningful.
        String seg = segment.trim();
        List<ExposureRecord> cohort = book.stream()
                .filter(e -> seg.equalsIgnoreCase(e.getSegment()))
                .filter(e -> sector == null || sector.isBlank() || sector.equalsIgnoreCase(e.getSector()))
                .toList();
        String basis = "SEGMENT+SECTOR";
        if (cohort.size() < MIN_COHORT) {
            cohort = book.stream().filter(e -> seg.equalsIgnoreCase(e.getSegment())).toList();
            basis = "SEGMENT";
        }
        if (cohort.size() < MIN_COHORT) {
            cohort = book;
            basis = "ALL_BOOKED";
        }

        Map<String, RarocTracking> rarocByRef = latestRarocByRef();

        List<MetricStat> metrics = new ArrayList<>();
        metrics.add(stat("pd", "PD", cohort, e -> e.getPd(), subject == null ? null : subject.pd(), true));
        metrics.add(stat("lgd", "LGD", cohort, e -> e.getLgd(), subject == null ? null : subject.lgd(), true));
        metrics.add(stat("rwaDensity", "RWA density (RWA/EAD)", cohort,
                e -> e.getEad() > 0 ? e.getRwa() / e.getEad() : null,
                subject == null ? null : subject.rwaDensity(), false));
        String subjCcy = com.helix.portfolio.client.BookFxClient.norm(subjectCurrency);
        String eadCcy = subjCcy != null ? subjCcy : currencies.reportingCurrency();
        BookConversion eadConv = currencies.convertEad(cohort, eadCcy, currencies.lazySnapshot());
        java.util.Set<ExposureRecord> convertible = java.util.Collections.newSetFromMap(new java.util.IdentityHashMap<>());
        convertible.addAll(eadConv.covered());
        MetricStat eadStat = stat("ead", "EAD (" + eadCcy + ")", cohort,
                e -> convertible.contains(e) ? eadConv.ead(e) : null, subject == null ? null : subject.ead(), false);
        if (subjCcy == null && eadStat.subjectValue() != null) {
            // The subject's EAD names no currency, so it is not placed among amounts in eadCcy.
            eadStat = new MetricStat(eadStat.metric(), eadStat.label(), eadStat.p25(), eadStat.p50(), eadStat.p75(),
                    eadStat.mean(), eadStat.count(), eadStat.subjectValue(), null);
        }
        metrics.add(eadStat);
        List<String> warnings = new ArrayList<>(eadConv.warnings("peer EAD benchmark"));
        if (subjCcy == null && subject != null && subject.ead() != null) {
            warnings.add("The subject's EAD states no currency, so it is not positioned among the peers' EAD (stated in "
                    + eadCcy + "). Pass currency= to position it.");
        }
        metrics.add(stat("raroc", "RAROC", cohort,
                e -> { RarocTracking t = rarocByRef.get(e.getApplicationReference()); return t == null ? null : rarocOf(t); },
                subject == null ? null : subject.raroc(), false));
        metrics.add(stat("rate", "Priced rate", cohort,
                e -> { RarocTracking t = rarocByRef.get(e.getApplicationReference()); return t == null ? null : rateOf(t); },
                subject == null ? null : subject.rate(), false));

        List<GradeShare> gradeMix = gradeMix(cohort);

        String note = "Advisory peer benchmark over %d booked exposure(s) (basis %s). Deterministic percentiles over the real book; not a figure of record."
                .formatted(cohort.size(), basis);
        audit.engine("PEER_COHORT_COMPUTED", "Application", subjectRef == null ? "(ad-hoc)" : subjectRef,
                "Computed peer cohort (%s, n=%d) for %s".formatted(basis, cohort.size(),
                        subjectRef == null ? seg : subjectRef),
                Map.of("basis", basis, "cohortSize", cohort.size(), "segment", seg,
                        "sector", sector == null ? "" : sector));
        return new PeerBenchmarkView(subjectRef, basis, seg, sector, cohort.size(), gradeMix, metrics, true, note,
                eadCcy, eadConv.basis(), eadConv.evidence(), warnings);
    }

    /** Benchmark a BOOKED subject — auto-fill its cohort keys + metrics from the book + RAROC tracking. */
    @Transactional
    public PeerBenchmarkView benchmarkBooked(String reference, String actor) {
        ExposureRecord e = exposures.findByApplicationReference(reference)
                .orElseThrow(() -> ApiException.notFound(
                        "No booked exposure for " + reference + " — use GET /api/peers?segment=… for a pre-booking deal"));
        RarocTracking t = latestRaroc(reference);
        SubjectMetrics m = new SubjectMetrics(e.getPd(), e.getLgd(), e.getEad(), e.getRwa(),
                t == null ? null : rarocOf(t), t == null ? null : rateOf(t));
        return benchmark(reference, e.getSegment(), e.getSector(), e.getFinalGrade(), m, e.getCurrency(), actor);
    }

    // ---------------------------------------------------------------- internals

    private interface Extractor {
        Double value(ExposureRecord e);
    }

    private MetricStat stat(String key, String label, List<ExposureRecord> cohort, Extractor ex,
                            Double subjectValue, boolean pct) {
        List<Double> vals = new ArrayList<>();
        for (ExposureRecord e : cohort) {
            Double v = ex.value(e);
            if (v != null && !v.isNaN() && !v.isInfinite()) vals.add(v);
        }
        vals.sort(Double::compareTo);
        int n = vals.size();
        double p25 = percentile(vals, 0.25), p50 = percentile(vals, 0.50), p75 = percentile(vals, 0.75);
        double mean = n == 0 ? 0.0 : vals.stream().mapToDouble(Double::doubleValue).sum() / n;
        Double subjPct = null;
        if (subjectValue != null && n > 0) {
            long le = vals.stream().filter(v -> v <= subjectValue).count();
            subjPct = round4((double) le / n * 100.0);
        }
        return new MetricStat(key, label, r(p25, pct), r(p50, pct), r(p75, pct), r(mean, pct), n,
                subjectValue == null ? null : r(subjectValue, pct), subjPct);
    }

    private List<GradeShare> gradeMix(List<ExposureRecord> cohort) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (ExposureRecord e : cohort) {
            String g = e.getFinalGrade() == null ? "?" : e.getFinalGrade();
            counts.merge(g, 1, Integer::sum);
        }
        int total = cohort.size();
        List<GradeShare> out = new ArrayList<>();
        counts.entrySet().stream()
                .sorted((a, b) -> Integer.compare(b.getValue(), a.getValue()))
                .forEach(en -> out.add(new GradeShare(en.getKey(), en.getValue(),
                        total == 0 ? 0.0 : round4((double) en.getValue() / total * 100.0))));
        return out;
    }

    private Map<String, RarocTracking> latestRarocByRef() {
        Map<String, RarocTracking> best = new LinkedHashMap<>();
        for (RarocTracking t : raroc.findAll()) {
            RarocTracking cur = best.get(t.getApplicationReference());
            // Prefer an actual (non-origination) row; otherwise the origination projection.
            if (cur == null || (!t.isOrigination() && cur.isOrigination())) {
                best.put(t.getApplicationReference(), t);
            }
        }
        return best;
    }

    private RarocTracking latestRaroc(String reference) {
        return raroc.findFirstByApplicationReferenceAndOriginationFalseOrderByComputedAtDesc(reference)
                .or(() -> raroc.findFirstByApplicationReferenceAndOriginationTrueOrderByComputedAtAsc(reference))
                .orElse(null);
    }

    private static double rarocOf(RarocTracking t) {
        return t.getActualRaroc() != 0.0 ? t.getActualRaroc() : t.getProjectedRaroc();
    }

    private static double rateOf(RarocTracking t) {
        return t.getProjectedRecommendedRate();
    }

    /** Nearest-rank percentile over a sorted list; 0 for empty. */
    private static double percentile(List<Double> sorted, double q) {
        if (sorted.isEmpty()) return 0.0;
        int idx = (int) Math.round(q * (sorted.size() - 1));
        idx = Math.max(0, Math.min(sorted.size() - 1, idx));
        return sorted.get(idx);
    }

    /** Round: rates/ratios to 4dp; absolute amounts to whole. */
    private static double r(double v, boolean pct) {
        return pct ? round4(v) : Math.round(v * 100.0) / 100.0;
    }

    private static double round4(double v) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return 0.0;
        return Math.round(v * 10000.0) / 10000.0;
    }
}
