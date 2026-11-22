package com.helix.portfolio.dto;

import java.util.List;

/** DTOs for the cross-cutting peer-cohort benchmarking engine ({@code /api/peers}). */
public final class PeerDtos {

    private PeerDtos() {
    }

    /** One benchmarked metric: cohort P25/median/P75 + mean/count, plus where the subject sits. */
    public record MetricStat(String metric, String label, double p25, double p50, double p75,
                             double mean, int count, Double subjectValue, Double subjectPercentile) {
    }

    /** Grade composition of the cohort. */
    public record GradeShare(String grade, int count, double pct) {
    }

    /**
     * The peer-cohort benchmark for a subject deal/obligor: which comparable booked exposures it was
     * measured against (basis + size + grade mix) and, per metric, the cohort distribution + the
     * subject's value and percentile position. The EAD metric is in {@code eadCurrency} (the subject's currency,
     * else the book reporting currency), each peer's EAD converted at limit-service's governed FX
     * ({@code eadBasis}, {@code fxSnapshot}); a peer with no governed rate is left out of it ({@code warnings}).
     * Advisory — a statistical view over the real booked
     * book; it never becomes an authoritative figure.
     */
    public record PeerBenchmarkView(String subjectRef, String basis, String segment, String sector,
                                    int cohortSize, List<GradeShare> gradeMix, List<MetricStat> metrics,
                                    boolean advisory, String note,
                                    String eadCurrency, String eadBasis, java.util.Map<String, Object> fxSnapshot,
                                    List<String> warnings) {
    }
}
