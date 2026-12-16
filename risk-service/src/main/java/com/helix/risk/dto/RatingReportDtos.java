package com.helix.risk.dto;

import java.time.Instant;
import java.util.List;

/**
 * Read-only projections behind the rating TRAIL (per-deal and per-obligor grade history), the
 * book-wide rating HISTORY feed, and the rating BOOK (latest rating per deal — the source of the
 * deterministic rating reports in portfolio-service).
 *
 * <p>All are pure reads: nothing here is persisted, no authoritative figure is touched, and no
 * audit event is stamped for reading them.</p>
 *
 * <p><b>Notch sign, once, for everything in this file:</b> every {@code notches} /
 * {@code notchMovement} field is the canonical cross-service convention
 * {@code MasterScale.downgradeNotches(from, to) = index(to) - index(from)} — <b>positive =
 * DOWNGRADE</b>, negative = upgrade, 0 = no move — identical to portfolio-service
 * {@code GradeLadder.downgradeNotches} and to the transition-matrix cell. The ONE exception is the
 * legacy {@link RatingBookRow#overrideNotches()}, which is documented separately and inverted.</p>
 */
public final class RatingReportDtos {

    private RatingReportDtos() {
    }

    /**
     * One step in a rating trail.
     *
     * <p>{@code source} says where the step was recovered from:</p>
     * <ul>
     *   <li>{@code RATING_HISTORY} — the append-only {@code rating_history} table: the SCHEMA of
     *       record for every grade movement (PROPOSED / OVERRIDDEN / CONFIRMED), never mutated.</li>
     *   <li>{@code RATING_ROW} — an accumulated {@code ratings} row (one per scoring run). The row
     *       is the persisted STATE; an override mutates the latest row in place, so a row alone
     *       cannot tell the override story.</li>
     *   <li>{@code AUDIT_EVENT} — the {@code audit_events} fallback, used ONLY for applications
     *       whose movements predate the history table (see {@code RatingTrailService}).</li>
     * </ul>
     */
    public record RatingTrailEntry(
            Instant at,
            /** SCORED (a scoring run) | PROPOSED | OVERRIDDEN | CONFIRMED. */
            String event,
            /** RATING_HISTORY | RATING_ROW | AUDIT_EVENT. */
            String source,
            /** The deal this step belongs to — set on every step, so an obligor trail is readable. */
            String applicationReference,
            String fromGrade,
            String toGrade,
            /** Signed notch movement fromGrade -> toGrade, POSITIVE = DOWNGRADE; null when unknown. */
            Integer notches,
            String reasonCode,
            String actor,
            /** HUMAN | SYSTEM | AI, exactly as stamped on the transition. */
            String actorType,
            Double pd,
            Double score,
            String note) {
    }

    /**
     * The full trail for one application: the authoritative snapshot (unchanged by this read) plus
     * the time-ordered steps that produced it.
     *
     * @param historyRows how many append-only {@code rating_history} rows backed this trail; 0 means
     *                    the trail was reconstructed from the audit-event fallback
     */
    public record RatingTrail(
            String applicationReference,
            String counterpartyRef,
            String segment,
            String modelGrade,
            String finalGrade,
            double pd,
            boolean overridden,
            boolean confirmed,
            /** Number of accumulated scoring runs ({@code ratings} rows) for this application. */
            int scoringRuns,
            int historyRows,
            /** RATING_HISTORY when the append-only table backed it, AUDIT_EVENT_FALLBACK otherwise. */
            String basis,
            List<RatingTrailEntry> entries) {
    }

    /**
     * OBLIGOR-level trail: every grade movement of every application belonging to one counterparty,
     * in one time-ordered sequence. Keyed on {@code Rating.counterpartyRef}, which is stamped from
     * the credit-inputs snapshot at scoring time — so it needs no fan-out through
     * origination-service.
     *
     * <p>Only movements recorded in the append-only history table can be obligor-keyed: rows
     * written before that column existed carry no obligor and are invisible here (they remain on the
     * per-application trail). {@code applications} lists the deals actually represented.</p>
     */
    public record ObligorRatingTrail(
            String counterpartyRef,
            List<String> applications,
            int entryCount,
            List<RatingTrailEntry> entries) {
    }

    /**
     * One append-only rating-history row, verbatim — the book-wide service-to-service feed
     * portfolio-service reads to build a genuine period-over-period transition matrix.
     *
     * @param notchMovement signed ladder movement, POSITIVE = DOWNGRADE (canonical convention)
     */
    public record RatingHistoryRow(
            Long id,
            String applicationReference,
            String counterpartyRef,
            String segment,
            String jurisdiction,
            /** PROPOSED | OVERRIDDEN | CONFIRMED. */
            String event,
            String fromGrade,
            String toGrade,
            int notchMovement,
            String modelGrade,
            String reasonCode,
            String actor,
            String actorType,
            double pd,
            double modelScore,
            double ead,
            Instant occurredAt,
            // ---- calibration pins (risk V109.15), APPENDED: a snapshot of the row's pins at the
            // transition. Null on a pre-V109.15 row the backfill could not parse truthfully.
            String pdPackCode,
            Integer pdPackVersion,
            String calibrationSource,
            String calibrationRef,
            String lgdPackCode,
            Integer lgdPackVersion,
            String scorecardPackCode,
            Integer scorecardPackVersion,
            String modelKey,
            Integer modelVersion,
            /** STAMPED | BACKFILLED | STAMPED_ON_MOVE. */
            String pinBasis) {
    }

    /**
     * One deal's LATEST rating — the book-wide projection consumed by the portfolio reporting
     * engine's {@code RATING_BOOK} dataset. Exactly one row per application (the newest scoring
     * run), so a grade/override distribution counts each deal once.
     *
     * <p>{@code overridden} / {@code escalated} / {@code confirmed} are rendered as {@code "Y"} /
     * {@code "N"} strings so the reporting engine can group by them (it has no BOOLEAN type).</p>
     *
     * @param overrideNotches      LEGACY and INVERTED: {@code index(modelGrade) - index(finalGrade)},
     *                             so POSITIVE = UPGRADE, and measured against the never-updated
     *                             model grade (a deviation from the model, not the last movement).
     *                             Kept because the {@code RATING_BOOK} report dimension is built on
     *                             this exact meaning. Prefer {@code overrideNotchMovement}.
     * @param overrideNotchMovement the CORRECTED movement of the last override: from the grade of
     *                             record immediately before it, POSITIVE = DOWNGRADE.
     */
    public record RatingBookRow(
            String applicationReference,
            String counterpartyRef,
            String segment,
            String modelGrade,
            String finalGrade,
            String overridden,
            String reasonCode,
            String overriddenBy,
            String escalated,
            String confirmed,
            int overrideNotches,
            int overrideNotchMovement,
            double modelScore,
            double pd,
            double lgd,
            double ead,
            Instant ratedAt,
            // ---- calibration pins (risk V109.15), APPENDED. The RATING_BOOK dataset whitelists its
            // fields, so the reporting engine is unaffected.
            String jurisdiction,
            Long pdPackId,
            String pdPackCode,
            Integer pdPackVersion,
            String calibrationSource,
            String calibrationRef) {
    }
}
