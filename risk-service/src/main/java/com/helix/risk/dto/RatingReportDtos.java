package com.helix.risk.dto;

import java.time.Instant;
import java.util.List;

/**
 * Read-only projections behind the rating TRAIL (per-deal grade history) and the rating BOOK
 * (latest rating per deal — the source of the deterministic rating reports in portfolio-service).
 *
 * <p>Both are pure reads: nothing here is persisted, no authoritative figure is touched, and no
 * audit event is stamped for reading them.</p>
 */
public final class RatingReportDtos {

    private RatingReportDtos() {
    }

    /**
     * One step in a deal's rating trail.
     *
     * <p>{@code source} says where the step was recovered from:</p>
     * <ul>
     *   <li>{@code RATING_ROW} — an accumulated {@code ratings} row (one per scoring run). The row
     *       is the persisted STATE; an override mutates the latest row in place, so a row alone
     *       cannot tell the override story.</li>
     *   <li>{@code AUDIT_EVENT} — the append-only {@code audit_events} trail, which DOES preserve
     *       every grade movement ({@code RATING_PROPOSED} / {@code RATING_OVERRIDDEN} /
     *       {@code RATING_CONFIRMED}) with its actor.</li>
     * </ul>
     */
    public record RatingTrailEntry(
            Instant at,
            /** SCORED (a scoring run) | PROPOSED | OVERRIDDEN | CONFIRMED. */
            String event,
            /** RATING_ROW | AUDIT_EVENT. */
            String source,
            String fromGrade,
            String toGrade,
            /** Signed notch movement fromGrade -> toGrade (positive = upgrade); null when unknown. */
            Integer notches,
            String reasonCode,
            String actor,
            /** HUMAN | SYSTEM | AI, exactly as stamped on the audit event. */
            String actorType,
            Double pd,
            Double score,
            String note) {
    }

    /**
     * The full trail for one application: the authoritative snapshot (unchanged by this read) plus
     * the time-ordered steps that produced it.
     */
    public record RatingTrail(
            String applicationReference,
            String segment,
            String modelGrade,
            String finalGrade,
            double pd,
            boolean overridden,
            boolean confirmed,
            /** Number of accumulated scoring runs ({@code ratings} rows) for this application. */
            int scoringRuns,
            List<RatingTrailEntry> entries) {
    }

    /**
     * One deal's LATEST rating — the book-wide projection consumed by the portfolio reporting
     * engine's {@code RATING_BOOK} dataset. Exactly one row per application (the newest scoring
     * run), so a grade/override distribution counts each deal once.
     *
     * <p>{@code overridden} / {@code escalated} / {@code confirmed} are rendered as {@code "Y"} /
     * {@code "N"} strings so the reporting engine can group by them (it has no BOOLEAN type).</p>
     */
    public record RatingBookRow(
            String applicationReference,
            String segment,
            String modelGrade,
            String finalGrade,
            String overridden,
            String reasonCode,
            String overriddenBy,
            String escalated,
            String confirmed,
            int overrideNotches,
            double modelScore,
            double pd,
            double lgd,
            double ead,
            Instant ratedAt) {
    }
}
