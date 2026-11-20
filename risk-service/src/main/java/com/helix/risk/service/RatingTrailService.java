package com.helix.risk.service;

import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditEventRepository;
import com.helix.common.web.ApiException;
import com.helix.risk.dto.RatingReportDtos.ObligorRatingTrail;
import com.helix.risk.dto.RatingReportDtos.RatingBookRow;
import com.helix.risk.dto.RatingReportDtos.RatingHistoryRow;
import com.helix.risk.dto.RatingReportDtos.RatingTrail;
import com.helix.risk.dto.RatingReportDtos.RatingTrailEntry;
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RatingHistory;
import com.helix.risk.repo.RatingHistoryRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Deterministic, READ-ONLY rating history views.
 *
 * <p><b>The trail is now built over the append-only {@code rating_history} table.</b> That table
 * carries one immutable row per grade-affecting transition (PROPOSED / OVERRIDDEN / CONFIRMED) with
 * its from→to grades, signed movement, reason, named actor and as-of timestamp — so a deal
 * overridden twice keeps BOTH overrides, which was impossible while the trail was reconstructed
 * from state.</p>
 *
 * <p><b>The audit-event merge survives only as a FALLBACK</b>, and only for applications with NO
 * history rows at all — i.e. movements recorded before the table existed. It is all-or-nothing per
 * application on purpose: mixing the two sources would double-count every transition that exists in
 * both. New deals never take this path. The fallback is reported as {@code basis =
 * AUDIT_EVENT_FALLBACK} so a caller can tell a reconstructed trail from a recorded one.</p>
 *
 * <p>The accumulated {@code ratings} rows still contribute one {@code SCORED} step each: they are
 * the scoring runs themselves (an INSERT per run), and they carry the score/PD of that run.</p>
 *
 * <p>Nothing here writes: no rating is mutated, no history row is written or changed, no audit event
 * is stamped for a read. That is the platform invariant — a reporting/read path never moves an
 * authoritative figure.</p>
 */
@Service
public class RatingTrailService {

    private static final String SUBJECT_TYPE = "Application";
    private static final String EVT_PROPOSED = "RATING_PROPOSED";
    private static final String EVT_OVERRIDDEN = "RATING_OVERRIDDEN";
    private static final String EVT_CONFIRMED = "RATING_CONFIRMED";
    private static final Set<String> GRADE_EVENTS = Set.of(EVT_PROPOSED, EVT_OVERRIDDEN, EVT_CONFIRMED);

    /** Trail basis tags — machine-readable provenance of the steps. */
    public static final String BASIS_HISTORY = "RATING_HISTORY";
    public static final String BASIS_AUDIT_FALLBACK = "AUDIT_EVENT_FALLBACK";

    /** Step sources, as published on {@link RatingTrailEntry#source()}. */
    private static final String SRC_HISTORY = "RATING_HISTORY";
    private static final String SRC_ROW = "RATING_ROW";
    private static final String SRC_AUDIT = "AUDIT_EVENT";

    /** Tie-break tier at an identical timestamp: the row insert precedes the transition it caused. */
    private static final int TIER_ROW = 0;
    private static final int TIER_EVENT = 1;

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

    /**
     * Steps are ordered by (timestamp, tier, id). The id tie-break matters because SQLite/Hibernate
     * truncate the stored instant, so an override and its confirm can share a timestamp — without it
     * the merge would keep the fetch order inside a trail documented as oldest-first.
     */
    private static final Comparator<Step> STEP_ORDER = Comparator
            .comparing(Step::at, Comparator.nullsFirst(Comparator.<Instant>naturalOrder()))
            .thenComparingInt(Step::tier)
            .thenComparingLong(Step::seq);

    private final RatingRepository ratings;
    private final RatingHistoryRepository history;
    private final AuditEventRepository auditEvents;

    public RatingTrailService(RatingRepository ratings, RatingHistoryRepository history,
                              AuditEventRepository auditEvents) {
        this.ratings = ratings;
        this.history = history;
        this.auditEvents = auditEvents;
    }

    /** One deal's rating trail, oldest step first. */
    @Transactional(readOnly = true)
    public RatingTrail trail(String reference) {
        List<Rating> rows = ratings.findByApplicationReferenceOrderByCreatedAtAsc(reference)
                .stream().sorted(ROW_ORDER).toList();
        List<RatingHistory> transitions =
                history.findByApplicationReferenceOrderByOccurredAtAscIdAsc(reference);

        // FALLBACK, all-or-nothing: only when this application has NO history rows at all (its
        // movements predate the table) do we reconstruct them from the append-only audit events.
        List<AuditEvent> legacyEvents = transitions.isEmpty() ? legacyGradeEvents(reference) : List.of();

        if (rows.isEmpty() && transitions.isEmpty() && legacyEvents.isEmpty()) {
            throw ApiException.notFound("No rating history for " + reference + " — rate the deal first");
        }

        List<Step> steps = new ArrayList<>(rows.size() + transitions.size() + legacyEvents.size());
        Rating previous = null;
        for (int i = 0; i < rows.size(); i++) {
            Rating r = rows.get(i);
            steps.add(new Step(r.getCreatedAt(), TIER_ROW, id(r.getId()), scoringEntry(r, previous, i + 1)));
            previous = r;
        }
        for (RatingHistory h : transitions) {
            steps.add(new Step(h.getOccurredAt(), TIER_EVENT, id(h.getId()), historyEntry(h)));
        }
        for (AuditEvent e : legacyEvents) {
            steps.add(new Step(e.getOccurredAt(), TIER_EVENT, id(e.getId()), auditEntry(reference, e)));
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
                latest == null ? counterpartyOf(transitions) : latest.getCounterpartyRef(),
                latest == null ? null : latest.getSegment(),
                latest == null ? null : latest.getModelGrade(),
                latest == null ? null : latest.getFinalGrade(),
                latest == null ? 0d : latest.getPd(),
                latest != null && latest.isOverridden(),
                latest != null && latest.isConfirmed(),
                rows.size(),
                transitions.size(),
                transitions.isEmpty() ? BASIS_AUDIT_FALLBACK : BASIS_HISTORY,
                entries);
    }

    /**
     * OBLIGOR-level trail: every recorded grade movement across every application of one
     * counterparty, oldest first. Read straight off the obligor-keyed append-only history — there is
     * no audit-event fallback here, because an audit event carries no obligor reference to key on
     * (the per-application trail remains the way to see pre-table movements).
     */
    @Transactional(readOnly = true)
    public ObligorRatingTrail obligorTrail(String counterpartyRef) {
        List<RatingHistory> transitions =
                history.findByCounterpartyRefOrderByOccurredAtAscIdAsc(counterpartyRef);
        if (transitions.isEmpty()) {
            throw ApiException.notFound("No obligor-level rating history for " + counterpartyRef
                    + " — rate at least one of its applications first");
        }
        Set<String> apps = new LinkedHashSet<>();
        List<RatingTrailEntry> entries = new ArrayList<>(transitions.size());
        for (RatingHistory h : transitions) {
            apps.add(h.getApplicationReference());
            entries.add(historyEntry(h));
        }
        return new ObligorRatingTrail(counterpartyRef, List.copyOf(apps), entries.size(), entries);
    }

    /**
     * Book-wide append-only rating history, oldest first — the deterministic service-to-service feed
     * behind portfolio-service's period-over-period transition matrix.
     *
     * <p>All filters are optional. {@code from}/{@code to} bound {@code occurredAt} inclusively.
     * A period matrix must pass only {@code to}: it needs the rows BEFORE the window to establish
     * each deal's opening grade.</p>
     */
    @Transactional(readOnly = true)
    public List<RatingHistoryRow> historyFeed(String application, String counterparty,
                                              Instant from, Instant to) {
        List<RatingHistory> rows;
        if (application != null && !application.isBlank()) {
            rows = history.findByApplicationReferenceOrderByOccurredAtAscIdAsc(application.trim());
        } else if (counterparty != null && !counterparty.isBlank()) {
            rows = history.findByCounterpartyRefOrderByOccurredAtAscIdAsc(counterparty.trim());
        } else if (to != null) {
            rows = history.findByOccurredAtLessThanEqualOrderByOccurredAtAscIdAsc(to);
        } else {
            rows = history.findAllByOrderByOccurredAtAscIdAsc();
        }
        List<RatingHistoryRow> out = new ArrayList<>(rows.size());
        for (RatingHistory h : rows) {
            Instant at = h.getOccurredAt();
            if (from != null && at != null && at.isBefore(from)) continue;
            if (to != null && at != null && at.isAfter(to)) continue;
            out.add(toHistoryRow(h));
        }
        return out;
    }

    /**
     * Book-wide LATEST rating per application — the dataset behind the deterministic rating
     * reports. One row per deal (newest scoring run; ties broken by id), ordered by application
     * reference so a report over it is reproducible.
     */
    @Transactional(readOnly = true)
    public List<RatingBookRow> book() {
        return latestRatingsPerApplication().stream()
                .map(RatingTrailService::toBookRow)
                .toList();
    }

    /**
     * The LATEST rating row per application (newest scoring run; ties broken by id), ordered by
     * application reference — the population behind {@link #book()} and the calibration impact
     * preview, so both count the same book. Read-only.
     */
    @Transactional(readOnly = true)
    public List<Rating> latestRatingsPerApplication() {
        Map<String, Rating> latest = new LinkedHashMap<>();
        // Ascending ROW_ORDER, so the LAST row per application wins — the same currency rule the
        // trail snapshot uses.
        ratings.findAll().stream().sorted(ROW_ORDER)
                .forEach(r -> latest.put(r.getApplicationReference(), r));
        return latest.values().stream()
                .sorted(Comparator.comparing(Rating::getApplicationReference,
                        Comparator.nullsFirst(Comparator.naturalOrder())))
                .toList();
    }

    // =============================================================== internals

    /** A pending trail step plus its sort key — see {@link #STEP_ORDER}. */
    private record Step(Instant at, int tier, long seq, RatingTrailEntry entry) {
    }

    private static long id(Long id) {
        return id == null ? Long.MIN_VALUE : id;
    }

    /** The three grade audit events for one application (fallback source only). */
    private List<AuditEvent> legacyGradeEvents(String reference) {
        return auditEvents.findBySubjectTypeAndSubjectIdOrderByOccurredAtDesc(SUBJECT_TYPE, reference)
                .stream()
                .filter(e -> GRADE_EVENTS.contains(e.getEventType()))
                .toList();
    }

    /** The obligor named by the history rows, when no rating row carries one. */
    private static String counterpartyOf(List<RatingHistory> transitions) {
        return transitions.stream()
                .map(RatingHistory::getCounterpartyRef)
                .filter(cp -> cp != null && !cp.isBlank())
                .findFirst().orElse(null);
    }

    /**
     * A scoring run. {@code fromGrade} is the PREVIOUS run's model grade, so consecutive runs read
     * as a model-grade migration; the notch movement is the canonical signed distance between them
     * (positive = downgrade). The pd/score shown are the row's CURRENT persisted values — an
     * override mutates the row in place, which is exactly why the immutable history entries below
     * carry the grade movements.
     */
    private static RatingTrailEntry scoringEntry(Rating r, Rating previous, int runNumber) {
        String from = previous == null ? null : previous.getModelGrade();
        return new RatingTrailEntry(
                r.getCreatedAt(),
                "SCORED",
                SRC_ROW,
                r.getApplicationReference(),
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

    /** One append-only history row rendered as a trail step — the primary, recorded source. */
    private static RatingTrailEntry historyEntry(RatingHistory h) {
        return new RatingTrailEntry(
                h.getOccurredAt(),
                h.getEventType(),
                SRC_HISTORY,
                h.getApplicationReference(),
                h.getFromGrade(),
                h.getToGrade(),
                h.getNotchMovement(),
                h.getReasonCode(),
                h.getActor(),
                h.getActorType(),
                h.getPd(),
                h.getModelScore(),
                summaryOf(h));
    }

    private static String summaryOf(RatingHistory h) {
        if (h.getNote() != null && !h.getNote().isBlank()) {
            return h.getNote();
        }
        return switch (h.getEventType()) {
            case RatingHistory.EVENT_OVERRIDDEN -> "Override %s -> %s (%+d notch, + = downgrade)"
                    .formatted(h.getFromGrade(), h.getToGrade(), h.getNotchMovement());
            case RatingHistory.EVENT_CONFIRMED -> "Confirmed grade of record " + h.getToGrade();
            default -> "Engine proposed grade " + h.getToGrade();
        };
    }

    /**
     * FALLBACK ONLY — an application whose movements predate {@code rating_history}. The audit
     * detail is a narrative, not a schema: {@code override_notches} there is the LEGACY inverted,
     * model-relative figure, so it is deliberately NOT read as the movement. The movement is
     * recomputed on the ladder from the event's own from/to grades in the canonical convention, and
     * is null when either grade is absent — never inverted, never invented.
     */
    private static RatingTrailEntry auditEntry(String reference, AuditEvent e) {
        Map<String, Object> d = e.getDetail() == null ? Map.of() : e.getDetail();
        String event = switch (e.getEventType()) {
            case EVT_OVERRIDDEN -> RatingHistory.EVENT_OVERRIDDEN;
            case EVT_CONFIRMED -> RatingHistory.EVENT_CONFIRMED;
            default -> RatingHistory.EVENT_PROPOSED;
        };
        // prior_grade is stamped by the current writer; model_grade is the only pre-existing key.
        String from = str(d, "prior_grade") != null ? str(d, "prior_grade") : str(d, "model_grade");
        String to = switch (e.getEventType()) {
            case EVT_PROPOSED -> str(d, "grade");
            default -> str(d, "final_grade");
        };
        return new RatingTrailEntry(
                e.getOccurredAt(),
                event,
                SRC_AUDIT,
                reference,
                from,
                to,
                notchesOrNull(from, to),
                str(d, "reason_code"),
                e.getActor(),
                e.getActorType(),
                dblOrNull(d, "pd"),
                dblOrNull(d, "score"),
                e.getSummary());
    }

    private static RatingHistoryRow toHistoryRow(RatingHistory h) {
        return new RatingHistoryRow(
                h.getId(),
                h.getApplicationReference(),
                h.getCounterpartyRef(),
                h.getSegment(),
                h.getJurisdiction(),
                h.getEventType(),
                h.getFromGrade(),
                h.getToGrade(),
                h.getNotchMovement(),
                h.getModelGrade(),
                h.getReasonCode(),
                h.getActor(),
                h.getActorType(),
                h.getPd(),
                h.getModelScore(),
                h.getEad(),
                h.getOccurredAt(),
                h.getPdPackCode(),
                h.getPdPackVersion(),
                h.getCalibrationSource(),
                h.getCalibrationRef(),
                h.getLgdPackCode(),
                h.getLgdPackVersion(),
                h.getScorecardPackCode(),
                h.getScorecardPackVersion(),
                h.getModelKey(),
                h.getModelVersion(),
                h.getPinBasis());
    }

    /** Reads the deprecated legacy notch field in one place, so the warning is suppressed once. */
    @SuppressWarnings("deprecation")
    private static int legacyOverrideNotches(Rating r) {
        return r.getOverrideNotches();
    }

    private static RatingBookRow toBookRow(Rating r) {
        return new RatingBookRow(
                r.getApplicationReference(),
                r.getCounterpartyRef(),
                r.getSegment(),
                r.getModelGrade(),
                r.getFinalGrade(),
                r.isOverridden() ? "Y" : "N",
                r.getReasonCode(),
                r.getOverriddenBy(),
                r.isEscalated() ? "Y" : "N",
                r.isConfirmed() ? "Y" : "N",
                legacyOverrideNotches(r),
                r.getOverrideNotchMovement(),
                r.getModelScore(),
                r.getPd(),
                r.getLgd(),
                r.getEad(),
                r.getCreatedAt(),
                r.getJurisdiction(),
                r.getPdPackId(),
                r.getPdPackCode(),
                r.getPdPackVersion(),
                r.getCalibrationSource(),
                r.getCalibrationRef());
    }

    /**
     * Signed notch distance in the CANONICAL convention (positive = downgrade), or null when either
     * grade is absent / off the master scale.
     */
    private static Integer notchesOrNull(String from, String to) {
        if (from == null || to == null) {
            return null;
        }
        if (!MasterScale.GRADES.contains(from) || !MasterScale.GRADES.contains(to)) {
            return null;
        }
        return MasterScale.downgradeNotches(from, to);
    }

    private static String str(Map<String, Object> d, String key) {
        Object v = d.get(key);
        return v == null ? null : String.valueOf(v);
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
