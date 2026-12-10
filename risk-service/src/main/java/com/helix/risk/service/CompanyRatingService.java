package com.helix.risk.service;

import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditEventRepository;
import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.client.PortfolioReadClient;
import com.helix.risk.client.PortfolioReadClient.PeerBenchmarkDto;
import com.helix.risk.client.PortfolioReadClient.PeerMetricDto;
import com.helix.risk.client.PortfolioReadClient.Read;
import com.helix.risk.dto.CompanyRatingDtos;
import com.helix.risk.dto.CompanyRatingDtos.CapitalOfRecord;
import com.helix.risk.dto.CompanyRatingDtos.CompanyRatingReport;
import com.helix.risk.dto.CompanyRatingDtos.GradeMovement;
import com.helix.risk.dto.CompanyRatingDtos.ObligorIdentity;
import com.helix.risk.dto.CompanyRatingDtos.PeerMetric;
import com.helix.risk.dto.CompanyRatingDtos.PeerPositioning;
import com.helix.risk.dto.CompanyRatingDtos.PricingOfRecord;
import com.helix.risk.dto.CompanyRatingDtos.RatingOfRecord;
import com.helix.risk.dto.CompanyRatingDtos.RatingProvenance;
import com.helix.risk.dto.CompanyRatingDtos.ScorecardBreakdown;
import com.helix.risk.dto.CompanyRatingDtos.ScorecardFactor;
import com.helix.risk.dto.CompanyRatingDtos.SectionStatus;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.entity.CapitalResult;
import com.helix.risk.entity.PricingResult;
import com.helix.risk.entity.Rating;
import com.helix.risk.repo.CapitalResultRepository;
import com.helix.risk.repo.PricingResultRepository;
import com.helix.risk.repo.RatingRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Assembles the COMPANY RATING report — a per-obligor rating DOCUMENT, the last outstanding item of
 * the five rating reports.
 *
 * <h2>Why this is not the generic report engine</h2>
 * <p>portfolio-service's {@code ReportEngine} is an AGGREGATOR: group-by dimensions, SUM/COUNT/
 * AVG/MIN/MAX measures, lexicographic sort, no pivot. A company rating is a single-subject document
 * with named sections (identity · grade · scorecard factors · override & approval provenance ·
 * capital · pricing · peer positioning · grade history). None of that is expressible as an
 * aggregation, so this is a bespoke read-only assembly instead.</p>
 *
 * <h2>Assembly, not computation</h2>
 * <p>Every figure is quoted verbatim from an already-persisted authoritative row — the SAME
 * {@code ratings} row {@code GET /api/risk/{ref}/rating} publishes (identical repository accessor,
 * so the grade/PD/LGD/EAD reconcile field-for-field), the latest {@code capital_results} row and
 * the latest {@code pricing_results} row. Nothing is rated, capitalised, priced or re-scored here;
 * the only derived number in the payload is each factor's {@code score × weight}, reported BESIDE
 * the stored contribution purely as consistency evidence.</p>
 *
 * <h2>Grade history without coupling to the trail endpoint</h2>
 * <p>{@code RiskService.rate()} INSERTS a {@code ratings} row per scoring run, but
 * {@code overrideRating()}/{@code confirmRating()} MUTATE the latest row in place — so the override
 * story survives only in the append-only {@code audit_events} table. This service therefore merges
 * the rows with the three grade events straight from {@link AuditEventRepository}. It deliberately
 * does NOT call {@code RatingTrailService} / {@code GET …/rating/trail}: that surface is owned and
 * being reworked elsewhere, and a rating document must not fail (or silently lose a section)
 * because a neighbouring read view changed shape. If no history is recoverable the section is
 * reported {@code NOT_APPLICABLE}, never as an empty list pretending to be complete.</p>
 *
 * <h2>Read-only</h2>
 * <p>No authoritative row is written. The only persistence is the append-only
 * {@code COMPANY_RATING_REPORT_GENERATED} audit event, matching the precedent set by
 * {@code REPORT_EXECUTED} / {@code PEER_COHORT_COMPUTED} / {@code RATING_TRANSITION_MATRIX_COMPUTED}
 * — a deterministic engine act, stamped SYSTEM, that moves nothing.</p>
 */
@Service
public class CompanyRatingService {

    private static final Logger log = LoggerFactory.getLogger(CompanyRatingService.class);

    private static final String SUBJECT_TYPE = "Application";
    private static final String EVT_PROPOSED = "RATING_PROPOSED";
    private static final String EVT_OVERRIDDEN = "RATING_OVERRIDDEN";
    private static final String EVT_CONFIRMED = "RATING_CONFIRMED";
    private static final Set<String> GRADE_EVENTS = Set.of(EVT_PROPOSED, EVT_OVERRIDDEN, EVT_CONFIRMED);

    /** Tie-break tier at an identical timestamp: the row insert precedes the event it caused. */
    private static final int TIER_ROW = 0;
    private static final int TIER_EVENT = 1;

    /**
     * Consistency tolerance for the factor contributions. The engine rounds each stored figure to
     * 4 dp, so a handful of independently-rounded contributions can differ from the rounded total
     * by a few 1e-5. 1e-3 is comfortably above that and far below any real inconsistency.
     */
    private static final double CONSISTENCY_TOLERANCE = 1e-3;

    private static final String SRC_RISK = "risk-service";
    private static final String SRC_ORIGINATION = "origination-service";
    private static final String SRC_PORTFOLIO = "portfolio-service";

    private final RatingRepository ratings;
    private final CapitalResultRepository capitalResults;
    private final PricingResultRepository pricingResults;
    private final AuditEventRepository auditEvents;
    private final OriginationClient origination;
    private final PortfolioReadClient portfolio;
    private final AuditService audit;

    public CompanyRatingService(RatingRepository ratings, CapitalResultRepository capitalResults,
                               PricingResultRepository pricingResults, AuditEventRepository auditEvents,
                               OriginationClient origination, PortfolioReadClient portfolio,
                               AuditService audit) {
        this.ratings = ratings;
        this.capitalResults = capitalResults;
        this.pricingResults = pricingResults;
        this.auditEvents = auditEvents;
        this.origination = origination;
        this.portfolio = portfolio;
        this.audit = audit;
    }

    /**
     * Assemble the document for one application.
     *
     * <p>NOT {@code readOnly = true}: the append-only audit event is written through
     * {@link AuditService}, which joins this transaction (the single-connection SQLite pool forbids
     * a nested {@code REQUIRES_NEW}).</p>
     *
     * @throws ApiException 404 when the deal has never been rated — there is no rating to document
     */
    @Transactional
    public CompanyRatingReport report(String reference, String actor) {
        // The SAME accessor RiskService.latestRating() uses, so the document's grade/PD/LGD/EAD are
        // the very row GET /api/risk/{ref}/rating publishes — not a re-derivation of "latest".
        Rating rating = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference)
                .orElseThrow(() -> ApiException.notFound(
                        "No rating for " + reference + " — rate the deal before requesting its company rating"));
        int scoringRuns = ratings.findByApplicationReferenceOrderByCreatedAtAsc(reference).size();

        List<SectionStatus> sections = new ArrayList<>();
        sections.add(available("rating", "Rating of record", SRC_RISK));

        // ---- obligor identity (origination-service) ----
        // Read per-section, not as a precondition: the rating itself is local and complete, so an
        // origination outage must degrade the IDENTITY block visibly, not fail the whole document.
        CreditInputsDto inputs = null;
        try {
            inputs = origination.creditInputs(reference);
            sections.add(available("obligor", "Obligor identity & deal envelope", SRC_ORIGINATION));
        } catch (Exception e) {
            log.warn("credit-inputs unavailable for the company rating of {} ({})", reference, e.getMessage());
            // 404 -> NOT_APPLICABLE (origination is healthy and simply holds no snapshot for this
            // reference); anything else -> UNAVAILABLE. Same vocabulary as the portfolio reads, so
            // one status never has to stand for both "no data" and "could not be read".
            boolean absent = e instanceof ApiException api && api.getStatus() == HttpStatus.NOT_FOUND;
            sections.add(new SectionStatus("obligor", "Obligor identity & deal envelope",
                    absent ? CompanyRatingDtos.NOT_APPLICABLE : CompanyRatingDtos.UNAVAILABLE,
                    SRC_ORIGINATION,
                    absent
                            ? "origination-service holds no credit-inputs snapshot for this deal: "
                                    + UpstreamErrors.reason(e)
                            : "origination-service could not be read: " + UpstreamErrors.reason("origination-service", e)));
        }
        ObligorIdentity obligor = inputs == null ? null : new ObligorIdentity(
                inputs.counterpartyRef(), inputs.counterpartyName(), inputs.jurisdiction(),
                inputs.segment(), inputs.sector(), inputs.facilityType(), inputs.requestedAmount(),
                inputs.currency(), inputs.tenorMonths(), inputs.secured(), inputs.collateralType(),
                inputs.collateralValue(), inputs.spreadConfirmed());

        // ---- the authoritative grade ----
        Map<String, Object> breakdown = rating.getScoreBreakdown() == null
                ? Map.of() : rating.getScoreBreakdown();
        RatingOfRecord ratingOfRecord = new RatingOfRecord(
                rating.getModelGrade(), rating.getFinalGrade(), rating.getModelScore(), rating.getPd(),
                rating.getLgd(), rating.getEad(),
                text(breakdown.get("gradeSource")), text(breakdown.get("pdSource")),
                text(breakdown.get("lgdSource")), text(breakdown.get("scorecardSource")),
                text(breakdown.get("philosophy")), investmentGrade(rating.getFinalGrade()),
                rating.getCreatedAt(), scoringRuns);

        // ---- scorecard factor breakdown ----
        ScorecardBreakdown scorecard = scorecard(breakdown);
        sections.add(scorecard == null
                ? new SectionStatus("scorecard", "Scorecard factor breakdown",
                        CompanyRatingDtos.NOT_APPLICABLE, SRC_RISK,
                        "The stored rating carries no factor breakdown (a pre-scorecard row)")
                : available("scorecard", "Scorecard factor breakdown", SRC_RISK));

        // ---- override / approval provenance ----
        RatingProvenance provenance = new RatingProvenance(
                rating.isOverridden(), rating.getOverrideNotches(), rating.getReasonCode(),
                rating.getOverrideNote(), rating.getOverriddenBy(), rating.isEscalated(),
                rating.getApprovalRequired(), enforcedAuthority(rating),
                rating.getApprovalStatus() == null ? "NOT_REQUIRED" : rating.getApprovalStatus(),
                rating.isConfirmed(), rating.getConfirmedBy(), rating.getConfirmedAt());
        sections.add(available("provenance", "Override & approval provenance", SRC_RISK));

        // ---- capital ----
        CapitalResult cap = capitalResults.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference)
                .orElse(null);
        CapitalOfRecord capital = cap == null ? null : new CapitalOfRecord(
                cap.getJurisdiction(), cap.getExposureClass(), cap.getEad(), cap.getBaseRiskWeight(),
                cap.getAppliedRiskWeight(), cap.getRwa(), cap.getCapitalRequired(), cap.getCapitalRatio(),
                cap.getEad() > 0 ? cap.getRwa() / cap.getEad() : 0.0,
                cap.getCollateralHaircut(), cap.getSecuredPortion(), cap.getUnsecuredPortion(),
                packLabel(cap.getCapitalPackCode(), cap.getCapitalPackVersion()),
                packLabel(cap.getEcraPackCode(), cap.getEcraPackVersion()), cap.getCreatedAt());
        sections.add(capital == null
                ? new SectionStatus("capital", "Capital & RWA", CompanyRatingDtos.NOT_APPLICABLE, SRC_RISK,
                        "Capital has not been computed for this deal yet")
                : available("capital", "Capital & RWA", SRC_RISK));

        // ---- pricing ----
        PricingResult pr = pricingResults.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference)
                .orElse(null);
        PricingOfRecord pricing = pr == null ? null : new PricingOfRecord(
                pr.getRecommendedRate(), pr.getRaroc(), pr.getHurdleRaroc(), pr.isBelowHurdle(),
                pr.getExpectedLoss(), pr.getCapitalCharge(), pr.getCostOfFundsAmount(),
                pr.getOpexAmount(), pr.getEad(), pr.getCreatedAt());
        sections.add(pricing == null
                ? new SectionStatus("pricing", "RAROC pricing of record",
                        CompanyRatingDtos.NOT_APPLICABLE, SRC_RISK,
                        "This deal has not been priced yet")
                : available("pricing", "RAROC pricing of record", SRC_RISK));

        // ---- peer positioning (portfolio-service, STRICT read) ----
        // The rating's EAD is the application's requested amount (RatingEngine.ead), in the application's own
        // currency — which the credit inputs state. Passing it lets portfolio convert the peers' EADs into that
        // unit and POSITION the subject on EAD; without it the subject's EAD has no unit and portfolio (rightly)
        // leaves its EAD percentile null. An origination outage leaves it unknown: the section still reads,
        // unpositioned on EAD, with portfolio's own warning saying why.
        Read<PeerBenchmarkDto> peerRead = portfolio.peerBenchmark(
                reference, rating.getSegment(), obligor == null ? null : obligor.sector(),
                rating.getFinalGrade(), rating.getPd(), rating.getLgd(), rating.getEad(),
                cap == null ? null : cap.getRwa(),
                pr == null ? null : pr.getRaroc(),
                pr == null ? null : pr.getRecommendedRate(),
                inputs == null ? null : inputs.currency());
        PeerPositioning peers = peerRead.available() ? peers(peerRead.body()) : null;
        sections.add(sectionFor("peers", "Peer positioning", SRC_PORTFOLIO, peerRead));

        // ---- obligor rollup / Customer-360 (portfolio-service, STRICT read) ----
        Read<Map<String, Object>> rollupRead = portfolio.customer360(reference);
        Map<String, Object> rollup = rollupRead.available() ? rollupRead.body() : null;
        sections.add(sectionFor("obligorRollup", "Obligor rollup (Customer-360)", SRC_PORTFOLIO, rollupRead));

        // ---- grade history ----
        // The read reports its OWN outcome: a repository/audit failure is UNAVAILABLE, never the
        // NOT_APPLICABLE "there is nothing to show" it would otherwise be mistaken for.
        HistoryRead historyRead = history(reference);
        boolean historyOk = CompanyRatingDtos.AVAILABLE.equals(historyRead.status());
        List<GradeMovement> history = historyOk ? historyRead.movements() : null;
        sections.add(historyOk
                ? available("history", "Grade history", SRC_RISK)
                : new SectionStatus("history", "Grade history", historyRead.status(), SRC_RISK,
                        historyRead.detail()));

        long degraded = sections.stream().filter(s -> !CompanyRatingDtos.AVAILABLE.equals(s.status())).count();
        audit.engine("COMPANY_RATING_REPORT_GENERATED", SUBJECT_TYPE, reference,
                "Assembled the company rating document for %s (grade %s, PD %.4f%%) for %s — read-only, %d section(s) degraded"
                        .formatted(reference, rating.getFinalGrade(), rating.getPd() * 100, actor, degraded),
                Map.of("runBy", actor, "finalGrade", rating.getFinalGrade(),
                        "modelGrade", rating.getModelGrade(), "pd", rating.getPd(),
                        "degradedSections", degraded, "assembledOnly", true));

        return new CompanyRatingReport(reference, Instant.now(), actor, true, false,
                "ASSEMBLED — every figure is quoted verbatim from an authoritative row; nothing is recomputed",
                obligor, ratingOfRecord, scorecard, provenance, capital, pricing, peers, rollup,
                history, List.copyOf(sections));
    }

    // ------------------------------------------------------------------ sections

    private static SectionStatus available(String key, String label, String source) {
        return new SectionStatus(key, label, CompanyRatingDtos.AVAILABLE, source, null);
    }

    /** Map a strict upstream read onto a section status, preserving its own reason verbatim. */
    private static SectionStatus sectionFor(String key, String label, String source, Read<?> read) {
        return read.available()
                ? available(key, label, source)
                : new SectionStatus(key, label, read.status(), source, read.detail());
    }

    /**
     * Parse the stored {@code scoreBreakdown.factors} map into ordered factor lines and check the
     * breakdown against itself. Returns null when the row carries no factor map at all (reported as
     * a NOT_APPLICABLE section rather than an empty table).
     */
    private static ScorecardBreakdown scorecard(Map<String, Object> breakdown) {
        if (!(breakdown.get("factors") instanceof Map<?, ?> raw) || raw.isEmpty()) {
            return null;
        }
        // Insertion order is the SCORECARD pack's own factor order — preserved deliberately, so the
        // document reads in the order the scorecard declares rather than in an invented ranking.
        double totalScore = number(breakdown.get("totalScore"), 0.0);
        List<ScorecardFactor> factors = new ArrayList<>();
        double weightTotal = 0.0;
        double contributionTotal = 0.0;
        for (Map.Entry<?, ?> e : raw.entrySet()) {
            if (!(e.getValue() instanceof Map<?, ?> f)) {
                continue;
            }
            double score = number(f.get("score"), 0.0);
            double weight = number(f.get("weight"), 0.0);
            double contribution = number(f.get("contribution"), 0.0);
            weightTotal += weight;
            contributionTotal += contribution;
            factors.add(new ScorecardFactor(String.valueOf(e.getKey()), number(f.get("value"), 0.0),
                    score, weight, contribution, round(score * weight),
                    totalScore > 0 ? round(contribution / totalScore) : 0.0));
        }
        if (factors.isEmpty()) {
            return null;
        }
        double variance = Math.abs(round(contributionTotal) - totalScore);
        boolean consistent = variance <= CONSISTENCY_TOLERANCE
                && factors.stream().allMatch(f ->
                        Math.abs(f.contribution() - f.recomputedContribution()) <= CONSISTENCY_TOLERANCE);
        Map<String, Object> quant = breakdown.get("quantitativeSource") instanceof Map<?, ?> q
                ? copyOf(q) : Map.of();
        return new ScorecardBreakdown(List.copyOf(factors), round(weightTotal), round(contributionTotal),
                totalScore, round(variance), consistent, quant);
    }

    private static PeerPositioning peers(PeerBenchmarkDto dto) {
        List<PeerMetric> metrics = new ArrayList<>();
        for (PeerMetricDto m : dto.metrics() == null ? List.<PeerMetricDto>of() : dto.metrics()) {
            metrics.add(new PeerMetric(m.metric(), m.label(), m.p25(), m.p50(), m.p75(), m.mean(),
                    m.count(), m.subjectValue(), m.subjectPercentile()));
        }
        return new PeerPositioning(dto.basis(), dto.segment(), dto.sector(), dto.cohortSize(),
                List.copyOf(metrics), dto.note(), dto.eadCurrency(),
                dto.warnings() == null ? List.of() : List.copyOf(dto.warnings()));
    }

    // ------------------------------------------------------------------ grade history

    /** One orderable history step; {@code seq} is the row/event id, the only tie-break left. */
    private record Step(Instant at, int tier, long seq, GradeMovement movement) {
    }

    private static final Comparator<Step> STEP_ORDER = Comparator
            .comparing(Step::at, Comparator.nullsFirst(Comparator.<Instant>naturalOrder()))
            .thenComparingInt(Step::tier)
            .thenComparingLong(Step::seq);

    /** The grade-history read: the movements, or a named reason there are none. */
    private record HistoryRead(List<GradeMovement> movements, String status, String detail) {
    }

    /**
     * The deal's grade history, oldest step first: the accumulated scoring rows merged with the
     * append-only grade events.
     *
     * <p>A {@code RATING_ROW} step reports ONLY the fields an override leaves alone — the model
     * grade and the model score. {@code overrideRating()} mutates {@code finalGrade}, {@code pd},
     * {@code reasonCode} and {@code overrideNotches} on the latest row IN PLACE, so quoting those
     * against the row's own {@code createdAt} would date a human's grade movement to the scoring
     * run and credit it to the engine — in the one view whose entire purpose is provenance. The
     * override itself is reported by the append-only {@code RATING_OVERRIDDEN} step, carrying its
     * real actor, timestamp, notches and reason code.</p>
     *
     * <p>A read failure returns {@code UNAVAILABLE} with the reason rather than an empty list: an
     * outage must never be presented as "nothing recorded".</p>
     */
    private HistoryRead history(String reference) {
        List<Step> steps = new ArrayList<>();
        try {
            for (Rating r : ratings.findByApplicationReferenceOrderByCreatedAtAsc(reference)) {
                steps.add(new Step(r.getCreatedAt(), TIER_ROW, r.getId() == null ? 0L : r.getId(),
                        new GradeMovement(r.getCreatedAt(), "SCORED", "RATING_ROW", null,
                                r.getModelGrade(), null, null, "engine", "SYSTEM",
                                // PD is re-mapped in place by an override, so it is only this step's
                                // PD while the row has not been overridden.
                                r.isOverridden() ? null : r.getPd(), r.getModelScore(),
                                r.isOverridden()
                                        ? "Deterministic scoring run (this row was later overridden — "
                                                + "see the OVERRIDDEN step)"
                                        : "Deterministic scoring run")));
            }
            for (AuditEvent e : auditEvents.findBySubjectTypeAndSubjectIdOrderByOccurredAtDesc(
                    SUBJECT_TYPE, reference)) {
                if (!GRADE_EVENTS.contains(e.getEventType())) {
                    continue;
                }
                steps.add(new Step(e.getOccurredAt(), TIER_EVENT, e.getId() == null ? 0L : e.getId(),
                        movement(e)));
            }
        } catch (Exception ex) {
            log.warn("grade history unavailable for the company rating of {} ({})", reference, ex.getMessage());
            return new HistoryRead(null, CompanyRatingDtos.UNAVAILABLE,
                    "The grade history could not be read: " + UpstreamErrors.reason(ex));
        }
        if (steps.isEmpty()) {
            return new HistoryRead(null, CompanyRatingDtos.NOT_APPLICABLE,
                    "No scoring runs or grade events recorded for this deal");
        }
        steps.sort(STEP_ORDER);
        return new HistoryRead(steps.stream().map(Step::movement).toList(),
                CompanyRatingDtos.AVAILABLE, null);
    }

    /** Project one append-only grade event onto a movement, reading the detail map it was stamped with. */
    private static GradeMovement movement(AuditEvent e) {
        Map<String, Object> d = e.getDetail() == null ? Map.of() : e.getDetail();
        String type = e.getEventType();
        String event = switch (type) {
            case EVT_PROPOSED -> "PROPOSED";
            case EVT_OVERRIDDEN -> "OVERRIDDEN";
            case EVT_CONFIRMED -> "CONFIRMED";
            default -> type;
        };
        String from = text(d.get("model_grade"));
        String to = EVT_PROPOSED.equals(type) ? text(d.get("grade")) : text(d.get("final_grade"));
        Integer notches = d.get("override_notches") instanceof Number n ? n.intValue() : null;
        Double pd = d.get("pd") instanceof Number n ? n.doubleValue() : null;
        Double score = d.get("score") instanceof Number n ? n.doubleValue() : null;
        return new GradeMovement(e.getOccurredAt(), event, "AUDIT_EVENT",
                from == null || from.isBlank() ? null : from,
                to == null || to.isBlank() ? null : to,
                notches, text(d.get("reason_code")), e.getActor(), e.getActorType(), pd, score,
                e.getSummary());
    }

    // ------------------------------------------------------------------ small helpers

    /**
     * Investment grade on the AAA..D master ladder. Defensive rather than delegating straight to
     * {@link MasterScale#isInvestmentGrade(String)}, which throws on an off-ladder grade — a report
     * must render an unexpected stored grade, not 500 on it.
     */
    private static boolean investmentGrade(String grade) {
        return grade != null && MasterScale.GRADES.contains(grade) && MasterScale.isInvestmentGrade(grade);
    }

    /**
     * The confirm authority the platform actually ENFORCES, floored at CREDIT_OFFICER exactly as
     * {@code RiskService.requiredAuthorityLabel()} does. The stored column is null whenever a
     * matched SCORING_APPROVAL_POLICY rule set {@code requireApproval: false}, yet the confirm gate
     * still demands CREDIT_OFFICER — so quoting the raw column would under-state the real authority
     * and disagree with {@code GET /{ref}/scoring-approval}, which publishes the floored value.
     */
    private static String enforcedAuthority(Rating r) {
        String a = r.getRequiredAuthority();
        return (a == null || a.isBlank()) ? "CREDIT_OFFICER" : a.toUpperCase(Locale.ROOT);
    }

    private static String packLabel(String code, int version) {
        return code == null || code.isBlank() ? null : code + " v" + version;
    }

    private static String text(Object v) {
        return v == null ? null : String.valueOf(v);
    }

    private static double number(Object v, double fallback) {
        return v instanceof Number n ? n.doubleValue() : fallback;
    }

    private static double round(double v) {
        return Math.round(v * 10_000.0) / 10_000.0;
    }

    private static Map<String, Object> copyOf(Map<?, ?> raw) {
        Map<String, Object> out = new LinkedHashMap<>();
        raw.forEach((k, v) -> out.put(String.valueOf(k), v));
        return out;
    }
}
