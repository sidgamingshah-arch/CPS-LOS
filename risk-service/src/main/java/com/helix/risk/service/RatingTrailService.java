package com.helix.risk.service;

import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditEventRepository;
import com.helix.common.web.ApiException;
import com.helix.risk.dto.RatingReportDtos.RatingBookRow;
import com.helix.risk.dto.RatingReportDtos.RatingTrail;
import com.helix.risk.dto.RatingReportDtos.RatingTrailEntry;
import com.helix.risk.entity.Rating;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Deterministic, READ-ONLY rating history views.
 *
 * <p>Why two sources have to be merged: {@code RiskService.rate()} INSERTS a new {@code ratings}
 * row per scoring run (so scoring history accumulates), but {@code overrideRating()} and
 * {@code confirmRating()} MUTATE the latest row in place — the override/confirm history inside a
 * row is not retained. The append-only {@code audit_events} table, however, preserves every grade
 * movement with its named actor ({@code RATING_PROPOSED}, {@code RATING_OVERRIDDEN},
 * {@code RATING_CONFIRMED}). The trail therefore merges the rows (scoring runs) with those three
 * events (grade movements) into one time-ordered narrative.</p>
 *
 * <p>Nothing here writes: no rating is mutated, no audit event is stamped for a read. That is the
 * platform invariant — a reporting/read path never moves an authoritative figure.</p>
 */
@Service
public class RatingTrailService {

    private static final String SUBJECT_TYPE = "Application";
    private static final String EVT_PROPOSED = "RATING_PROPOSED";
    private static final String EVT_OVERRIDDEN = "RATING_OVERRIDDEN";
    private static final String EVT_CONFIRMED = "RATING_CONFIRMED";
    private static final Set<String> GRADE_EVENTS = Set.of(EVT_PROPOSED, EVT_OVERRIDDEN, EVT_CONFIRMED);

    /** Tie-break tier at an identical timestamp: the row insert precedes the event it caused. */
    private static final int TIER_ROW = 0;
    private static final int TIER_EVENT = 1;

    /**
     * Rows and events are ordered by (timestamp, tier, id). The id tie-break matters because
     * SQLite/Hibernate truncate the stored instant, so an override and its confirm can share a
     * timestamp — without it the merge would keep the fetch order (newest-first for events) inside
     * a trail documented as oldest-first.
     */
    /**
     * The single "which row is current" rule, shared by the trail snapshot and the book:
     * ascending (createdAt, id). {@code @CreationTimestamp} is stored truncated, so two scoring
     * runs can share a timestamp and the id is the only remaining sequence — without the tie-break
     * the trail could publish a different row as authoritative than
     * {@code RiskService.latestRating()} does.
     */
    private static final Comparator<Rating> ROW_ORDER = Comparator
            .comparing(Rating::getCreatedAt, Comparator.nullsFirst(Comparator.<Instant>naturalOrder()))
            .thenComparing(Rating::getId, Comparator.nullsFirst(Comparator.<Long>naturalOrder()));

    private static final Comparator<Step> STEP_ORDER = Comparator
            .comparing(Step::at, Comparator.nullsFirst(Comparator.<Instant>naturalOrder()))
            .thenComparingInt(Step::tier)
            .thenComparingLong(Step::seq);

    private final RatingRepository ratings;
    private final AuditEventRepository auditEvents;

    public RatingTrailService(RatingRepository ratings, AuditEventRepository auditEvents) {
        this.ratings = ratings;
        this.auditEvents = auditEvents;
    }

    /** One deal's rating trail, oldest step first. */
    @Transactional(readOnly = true)
    public RatingTrail trail(String reference) {
        List<Rating> rows = ratings.findByApplicationReferenceOrderByCreatedAtAsc(reference)
                .stream().sorted(ROW_ORDER).toList();
        List<AuditEvent> events = auditEvents
                .findBySubjectTypeAndSubjectIdOrderByOccurredAtDesc(SUBJECT_TYPE, reference)
                .stream()
                .filter(e -> GRADE_EVENTS.contains(e.getEventType()))
                .toList();
        if (rows.isEmpty() && events.isEmpty()) {
            throw ApiException.notFound("No rating history for " + reference + " — rate the deal first");
        }

        List<Step> steps = new ArrayList<>(rows.size() + events.size());
        Rating previous = null;
        for (int i = 0; i < rows.size(); i++) {
            Rating r = rows.get(i);
            steps.add(new Step(r.getCreatedAt(), TIER_ROW, id(r.getId()),
                    scoringEntry(r, previous, i + 1)));
            previous = r;
        }
        for (AuditEvent e : events) {
            steps.add(new Step(e.getOccurredAt(), TIER_EVENT, id(e.getId()), auditEntry(e)));
        }
        steps.sort(STEP_ORDER);

        List<RatingTrailEntry> entries = new ArrayList<>(steps.size());
        for (Step s : steps) {
            entries.add(s.entry());
        }

        // Authoritative snapshot = the last row in ROW_ORDER, read verbatim (never recomputed).
        Rating latest = rows.isEmpty() ? null : rows.get(rows.size() - 1);
        return new RatingTrail(
                reference,
                latest == null ? null : latest.getSegment(),
                latest == null ? null : latest.getModelGrade(),
                latest == null ? null : latest.getFinalGrade(),
                latest == null ? 0d : latest.getPd(),
                latest != null && latest.isOverridden(),
                latest != null && latest.isConfirmed(),
                rows.size(),
                entries);
    }

    /**
     * Book-wide LATEST rating per application — the dataset behind the deterministic rating
     * reports. One row per deal (newest scoring run; ties broken by id), ordered by application
     * reference so a report over it is reproducible.
     */
    @Transactional(readOnly = true)
    public List<RatingBookRow> book() {
        Map<String, Rating> latest = new LinkedHashMap<>();
        // Ascending ROW_ORDER, so the LAST row per application wins — the same currency rule the
        // trail snapshot uses.
        ratings.findAll().stream().sorted(ROW_ORDER)
                .forEach(r -> latest.put(r.getApplicationReference(), r));
        return latest.values().stream()
                .sorted(Comparator.comparing(Rating::getApplicationReference,
                        Comparator.nullsFirst(Comparator.naturalOrder())))
                .map(RatingTrailService::toBookRow)
                .toList();
    }

    // =============================================================== internals

    /** A pending trail step plus its sort key — see {@link #STEP_ORDER}. */
    private record Step(Instant at, int tier, long seq, RatingTrailEntry entry) {
    }

    private static long id(Long id) {
        return id == null ? Long.MIN_VALUE : id;
    }

    /**
     * A scoring run. {@code fromGrade} is the PREVIOUS run's model grade, so consecutive runs read
     * as a model-grade migration. The pd/score shown are the row's CURRENT persisted values — an
     * override mutates the row in place, which is exactly why the audit-derived entries below carry
     * the immutable grade movements.
     */
    private static RatingTrailEntry scoringEntry(Rating r, Rating previous, int runNumber) {
        String from = previous == null ? null : previous.getModelGrade();
        return new RatingTrailEntry(
                r.getCreatedAt(),
                "SCORED",
                "RATING_ROW",
                from,
                r.getModelGrade(),
                notchesOrNull(from, r.getModelGrade()),
                null,
                "engine",
                "SYSTEM",
                r.getPd(),
                r.getModelScore(),
                "Scoring run #" + runNumber + " — model grade " + r.getModelGrade()
                        + " (score " + Math.round(r.getModelScore() * 10.0) / 10.0 + ")");
    }

    private static RatingTrailEntry auditEntry(AuditEvent e) {
        Map<String, Object> d = e.getDetail() == null ? Map.of() : e.getDetail();
        String event = switch (e.getEventType()) {
            case EVT_OVERRIDDEN -> "OVERRIDDEN";
            case EVT_CONFIRMED -> "CONFIRMED";
            default -> "PROPOSED";
        };
        String from = str(d, "model_grade");
        String to = switch (e.getEventType()) {
            case EVT_PROPOSED -> str(d, "grade");
            default -> str(d, "final_grade");
        };
        Integer notches = intOrNull(d, "override_notches");
        if (notches == null) {
            notches = notchesOrNull(from, to);
        }
        return new RatingTrailEntry(
                e.getOccurredAt(),
                event,
                "AUDIT_EVENT",
                from,
                to,
                notches,
                str(d, "reason_code"),
                e.getActor(),
                e.getActorType(),
                dblOrNull(d, "pd"),
                dblOrNull(d, "score"),
                e.getSummary());
    }

    private static RatingBookRow toBookRow(Rating r) {
        return new RatingBookRow(
                r.getApplicationReference(),
                r.getSegment(),
                r.getModelGrade(),
                r.getFinalGrade(),
                r.isOverridden() ? "Y" : "N",
                r.getReasonCode(),
                r.getOverriddenBy(),
                r.isEscalated() ? "Y" : "N",
                r.isConfirmed() ? "Y" : "N",
                r.getOverrideNotches(),
                r.getModelScore(),
                r.getPd(),
                r.getLgd(),
                r.getEad(),
                r.getCreatedAt());
    }


    /** Signed notch distance, or null when either grade is absent / off the master scale. */
    private static Integer notchesOrNull(String from, String to) {
        if (from == null || to == null) {
            return null;
        }
        if (!MasterScale.GRADES.contains(from) || !MasterScale.GRADES.contains(to)) {
            return null;
        }
        return MasterScale.notches(from, to);
    }

    private static String str(Map<String, Object> d, String key) {
        Object v = d.get(key);
        return v == null ? null : String.valueOf(v);
    }

    private static Integer intOrNull(Map<String, Object> d, String key) {
        Double v = dblOrNull(d, key);
        return v == null ? null : (int) Math.round(v);
    }

    private static Double dblOrNull(Map<String, Object> d, String key) {
        Object v = d.get(key);
        if (v instanceof Number n) {
            return n.doubleValue();
        }
        if (v == null) {
            return null;
        }
        try {
            return Double.valueOf(String.valueOf(v));
        } catch (NumberFormatException e) {
            return null;
        }
    }
}
