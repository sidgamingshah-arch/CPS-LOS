package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.web.ApiException;
import com.helix.risk.client.ConfigClient;
import com.helix.risk.client.DefaultRulePacks;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.dto.RatingExplainDtos.BoundaryDriver;
import com.helix.risk.dto.RatingExplainDtos.FactorContribution;
import com.helix.risk.dto.RatingExplainDtos.FactorSwing;
import com.helix.risk.dto.RatingExplainDtos.GradeDistance;
import com.helix.risk.dto.RatingExplainDtos.GradeStep;
import com.helix.risk.dto.RatingExplainDtos.RatingExplanation;
import com.helix.risk.dto.RatingExplainDtos.RatingNarrative;
import com.helix.risk.dto.RulePackDto;
import com.helix.risk.entity.Rating;
import com.helix.risk.repo.RatingRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * RATING EXPLAINABILITY — why this grade, what moved it, and how far it is from the next one.
 *
 * <p><b>Every figure here is DETERMINISTIC and RECOMPUTED</b> from the rating's own persisted
 * {@code scoreBreakdown} and from the same score→grade ladder the rating path used (the
 * SCORECARD pack's cut-points, or the master scale when the grade of record came from the
 * qualitative model composite). Nothing is narrated by a model:</p>
 * <ul>
 *   <li>per-factor contribution ({@code score × weight}) recomputed from the stored factor
 *       values, plus its share of the total, and a reconciliation against the stored
 *       {@code totalScore} / {@code modelScore} that the caller can assert on;</li>
 *   <li>the BOUNDARY DRIVERS — factors whose contribution carries the grade across a band
 *       edge, found by a deterministic counterfactual (remove the contribution, re-grade);</li>
 *   <li>the per-factor SWING — the grade range one factor can produce, holding the rest fixed;</li>
 *   <li>the distance in points to the next grade UP and DOWN on the resolved ladder.</li>
 * </ul>
 *
 * <p>An LLM may draft prose ON TOP of those figures via {@link #narrate}: it is advisory,
 * stamped {@code audit.ai}, fail-soft (provider {@code none} → the deterministic summary is
 * returned verbatim and nothing is claimed as AI), and it never produces or alters a figure.
 * The read path writes nothing at all — no rating is touched, no audit event stamped.</p>
 */
@Service
public class RatingExplainService {

    private static final Logger log = LoggerFactory.getLogger(RatingExplainService.class);

    /** Stored factor values/scores/weights are rounded to 4dp, so a recompute can drift a hair. */
    private static final double RECONCILE_TOLERANCE = 0.01;

    private static final String GRADE_SOURCE_MODEL = "MODEL_OF_RECORD";

    private final RatingRepository ratings;
    private final ConfigClient config;
    private final OriginationClient origination;
    private final AiGovernanceClient governance;
    private final LlmClient llm;
    private final AuditService audit;

    public RatingExplainService(RatingRepository ratings, ConfigClient config,
                                OriginationClient origination, AiGovernanceClient governance,
                                LlmClient llm, AuditService audit) {
        this.ratings = ratings;
        this.config = config;
        this.origination = origination;
        this.governance = governance;
        this.llm = llm;
        this.audit = audit;
    }

    // ============================================================ deterministic explanation

    @Transactional(readOnly = true)
    public RatingExplanation explain(String reference) {
        Rating r = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference)
                .orElseThrow(() -> ApiException.notFound(
                        "No rating for " + reference + " — score the deal first"));
        Map<String, Object> breakdown = r.getScoreBreakdown();
        if (breakdown == null || breakdown.isEmpty()) {
            throw ApiException.conflict("Rating " + r.getId() + " carries no persisted score breakdown "
                    + "— nothing deterministic to explain");
        }
        String gradeSource = str(breakdown.get("gradeSource"), "SCORECARD");
        String scorecardSource = str(breakdown.get("scorecardSource"), "unknown");
        boolean explainsAuthoritative = !GRADE_SOURCE_MODEL.equals(gradeSource);

        // ---- factors, recomputed (never read straight out of the stored contribution) ----
        List<FactorContribution> factors = new ArrayList<>();
        double recomputed = 0;
        Map<String, Object> rawFactors = asMap(breakdown.get("factors"));
        for (var e : rawFactors.entrySet()) {
            Map<String, Object> f = asMap(e.getValue());
            double score = dbl(f.get("score"));
            double weight = dbl(f.get("weight"));
            double contribution = round4(score * weight);
            recomputed += contribution;
            factors.add(new FactorContribution(e.getKey(), 0, dbl(f.get("value")), score, weight,
                    contribution, 0));
        }
        recomputed = round4(recomputed);
        double explained = breakdown.containsKey("totalScore") ? dbl(breakdown.get("totalScore")) : recomputed;
        double total = recomputed;
        List<FactorContribution> ranked = new ArrayList<>();
        List<FactorContribution> sorted = factors.stream()
                .sorted(Comparator.comparingDouble(FactorContribution::contribution).reversed())
                .toList();
        for (int i = 0; i < sorted.size(); i++) {
            FactorContribution f = sorted.get(i);
            double pct = total == 0 ? 0 : round2(f.contribution() / total * 100.0);
            ranked.add(new FactorContribution(f.key(), i + 1, f.value(), f.score(), f.weight(),
                    f.contribution(), pct));
        }
        double delta = round4(recomputed - explained);
        // The factor table always has to reconcile to the breakdown total it was recomputed from.
        // It is only required to reconcile to the AUTHORITATIVE score when the scorecard IS the
        // grade of record: on a MODEL_OF_RECORD rating, RiskService overwrites modelScore with the
        // qualitative model composite and leaves totalScore as the scorecard total, so comparing
        // the two would report a perfectly consistent rating as "does not reconcile".
        boolean reconciles = Math.abs(delta) <= RECONCILE_TOLERANCE
                && (!explainsAuthoritative
                        || Math.abs(round4(explained - r.getModelScore())) <= RECONCILE_TOLERANCE);

        // ---- the ladder that actually graded this rating ----
        Ladder resolvedLadder = ladder(reference, gradeSource, scorecardSource);
        List<GradeStep> ladder = resolvedLadder.steps();
        double authoritativeScore = r.getModelScore();
        String gradedAs = gradeFor(authoritativeScore, ladder);
        // Band arithmetic is only publishable when the factors graded the deal AND the ladder in
        // hand is provably the one that graded it. Otherwise the figures would be right-looking
        // and wrong, so they are withheld instead.
        boolean bandAnalysis = explainsAuthoritative && resolvedLadder.matchesRating();

        // ---- distance to the next grade up / down ----
        int rung = rungOf(authoritativeScore, ladder);
        GradeDistance up = bandAnalysis && rung > 0
                ? new GradeDistance(ladder.get(rung - 1).grade(), ladder.get(rung - 1).minScore(),
                        round2(ladder.get(rung - 1).minScore() - authoritativeScore))
                : null;
        GradeDistance down = bandAnalysis && rung < ladder.size() - 1
                ? new GradeDistance(ladder.get(rung + 1).grade(), ladder.get(rung).minScore(),
                        round2(authoritativeScore - ladder.get(rung).minScore()))
                : null;

        // ---- boundary drivers + per-factor swing (only meaningful when the factors graded it) ----
        List<BoundaryDriver> drivers = new ArrayList<>();
        List<FactorSwing> swings = new ArrayList<>();
        if (bandAnalysis) {
            for (FactorContribution f : ranked) {
                // Counterfactual: strip this factor's contribution out and re-grade. A grade that
                // changes means this factor alone carries the rating across a band edge. The same
                // stripped score is the factor's WORST case; adding a full 100 × weight is its best.
                double without = round4(authoritativeScore - f.contribution());
                String withoutGrade = gradeFor(without, ladder);
                if (!withoutGrade.equals(gradedAs)) {
                    drivers.add(new BoundaryDriver(f.key(), f.contribution(), without, withoutGrade,
                            notches(gradedAs, withoutGrade, ladder)));
                }
                double best = round4(without + 100.0 * f.weight());
                swings.add(new FactorSwing(f.key(), f.weight(), without, withoutGrade,
                        best, gradeFor(best, ladder)));
            }
        }

        String summary = summary(r, gradedAs, authoritativeScore, gradeSource, scorecardSource,
                ranked, up, down, drivers, bandAnalysis, resolvedLadder);

        return new RatingExplanation(reference, r.getId(), r.getModelGrade(), r.getFinalGrade(), r.getPd(),
                authoritativeScore, gradeSource, scorecardSource, explainsAuthoritative,
                explained, recomputed, delta, RECONCILE_TOLERANCE, reconciles,
                ranked, ladder, resolvedLadder.source(), resolvedLadder.matchesRating(), bandAnalysis,
                up, down, drivers, swings,
                r.isOverridden(), r.getOverrideNotches(), r.getReasonCode(), summary, true);
    }

    // ============================================================ advisory prose (on top)

    /**
     * Optional AI prose over the SAME deterministic explanation. Governed by the
     * {@code COMMENTARY} capability; fail-soft when no external model is configured (the
     * platform default), in which case the deterministic summary is returned and
     * {@code aiDrafted} is false — no AI event is stamped for something no AI produced.
     */
    @Transactional
    public RatingNarrative narrate(String reference, String actor) {
        RatingExplanation ex = explain(reference);
        governance.enforce(AiCapability.COMMENTARY, jurisdictionOf(reference));
        LlmResult res = safeComplete(LlmRequest.of("rating-explain",
                "You are writing ONE short ADVISORY paragraph explaining a wholesale-credit rating to a "
                + "credit officer. capability=rating-explain. Every figure has ALREADY been computed "
                + "deterministically and is given to you below. Quote those figures VERBATIM; never "
                + "compute, estimate, round or introduce any other number, and never suggest a different "
                + "grade. State that the explanation is advisory and does not change the rating of record. "
                + "Reply with 3-5 sentences of plain prose.",
                "Deterministic explanation (authoritative, do not alter):\n" + ex.summary()
                + "\nTop contributors: " + topContributors(ex)
                + "\nGrade of record: " + ex.finalGrade() + " (model grade " + ex.modelGrade()
                + ", PD " + ex.pd() + ")",
                reference));
        if (!res.usable()) {
            return new RatingNarrative(reference, false, null, ex.summary(), true,
                    ex.finalGrade(), ex.pd(), true, ex);
        }
        String prose = res.text().strip();
        // ATTRIBUTION: audit.ai is correct here and must NOT be rewritten to audit.advisory(..).
        // The `if (!res.usable()) return ..` immediately above is the fallback branch, and it
        // returns BEFORE this stamp — so the only way to reach this line is a model having answered
        // usably. On the shipped `provider: none` default the method returns the deterministic
        // summary with aiDrafted=false and stamps no audit event at all; there is no second,
        // model-free output on this path for the SYSTEM branch to describe.
        audit.ai("rating-explain", "RATING_EXPLANATION_NARRATED", "Application", reference,
                ("AI drafted an advisory narrative over the deterministic rating explanation "
                        + "(grade %s, score %.2f) — prose only; every figure is the deterministic one"
                        ).formatted(ex.finalGrade(), ex.authoritativeScore()),
                Map.of("llmModel", String.valueOf(res.model()), "advisory", true,
                        "authoritativeGrade", String.valueOf(ex.finalGrade()),
                        "authoritativeScore", ex.authoritativeScore()));
        return new RatingNarrative(reference, true, res.model(), prose, true,
                ex.finalGrade(), ex.pd(), true, ex);
    }

    // ============================================================ internals

    /** The resolved ladder plus the provenance of WHERE it came from. */
    private record Ladder(List<GradeStep> steps, String source, boolean matchesRating) {
    }

    /**
     * The score→grade ladder this rating was ACTUALLY graded on, chosen from what the breakdown
     * itself recorded rather than from whatever is active now.
     *
     * <p>Why that distinction is load-bearing. {@code RatingEngine} stamps
     * {@code scorecardSource} with either {@code "<packCode> v<N>"} or {@code BUILT_IN} — and it
     * stamps BUILT_IN whenever it REJECTED the pack (any malformed factor rejects the whole pack,
     * cut-points included). Reading the currently-active pack's cut-points would therefore
     * (a) grade an old rating on a re-versioned ladder, and (b) use the cut-points of a pack the
     * rating path had thrown away. Both produce right-looking, wrong figures. When the pack that
     * graded the rating is no longer the active one we cannot reproduce its cut-points at all, so
     * the ladder is flagged as not matching and the caller withholds the band arithmetic.</p>
     *
     * <p>A MODEL_OF_RECORD grade uses the master scale, DERIVED from {@link MasterScale} by
     * probing it across the score range rather than restating its cut-points here — so the ladder
     * can never drift from the mapper the rating path used.</p>
     */
    private Ladder ladder(String reference, String gradeSource, String scorecardSource) {
        if (GRADE_SOURCE_MODEL.equals(gradeSource)) {
            return new Ladder(masterScaleLadder(), "MASTER_SCALE", true);
        }
        String jurisdiction = jurisdictionOf(reference);
        if (RatingEngine.BUILT_IN_SOURCE.equals(scorecardSource)) {
            // Deterministic and always reproducible — the same constants the engine fell back to.
            List<GradeStep> builtIn = cutoffs(DefaultRulePacks.fallback(jurisdiction, "SCORECARD"));
            return builtIn.isEmpty()
                    ? new Ladder(masterScaleLadder(), "MASTER_SCALE", false)
                    : new Ladder(builtIn, RatingEngine.BUILT_IN_SOURCE, true);
        }
        RulePackDto active = config.activePack(jurisdiction, "SCORECARD");
        String activeLabel = active == null ? "unknown" : active.code() + " v" + active.version();
        List<GradeStep> fromPack = cutoffs(active);
        if (!fromPack.isEmpty() && activeLabel.equals(scorecardSource)) {
            return new Ladder(fromPack, activeLabel, true);
        }
        // The grading pack is not the active one (re-versioned, or config-service is degraded), so
        // its cut-points are unavailable. Serve the best ladder we have, clearly not-matching.
        log.warn("Rating for {} was graded by SCORECARD '{}' but '{}' is active; the band analysis "
                + "is withheld rather than computed on a different ladder",
                reference, scorecardSource, activeLabel);
        List<GradeStep> fallback = fromPack.isEmpty()
                ? cutoffs(DefaultRulePacks.fallback(jurisdiction, "SCORECARD")) : fromPack;
        return new Ladder(fallback.isEmpty() ? masterScaleLadder() : fallback, activeLabel, false);
    }

    private static List<GradeStep> cutoffs(RulePackDto pack) {
        List<GradeStep> out = new ArrayList<>();
        if (pack == null || pack.payload() == null
                || !(pack.payload().get("gradeCutoffs") instanceof List<?> raw)) {
            return out;
        }
        for (Object o : raw) {
            if (!(o instanceof Map<?, ?> m)) {
                continue;
            }
            Object grade = m.get("grade");
            Object min = m.get("minScore");
            if (grade == null || !(min instanceof Number n)) {
                continue;
            }
            out.add(new GradeStep(String.valueOf(grade), n.doubleValue()));
        }
        out.sort(Comparator.comparingDouble(GradeStep::minScore).reversed());
        return out;
    }

    /** Derived by probing {@link MasterScale} (its cut-points are whole scores). */
    private static List<GradeStep> masterScaleLadder() {
        Map<String, Integer> lowest = new LinkedHashMap<>();
        for (int s = 0; s <= 100; s++) {
            lowest.merge(MasterScale.fromScore(s), s, Math::min);
        }
        return lowest.entrySet().stream()
                .map(e -> new GradeStep(e.getKey(), e.getValue()))
                .sorted(Comparator.comparingDouble(GradeStep::minScore).reversed())
                .toList();
    }

    /** Highest rung at or below the score wins; a sub-floor score takes the worst grade. */
    private static String gradeFor(double score, List<GradeStep> ladder) {
        if (ladder.isEmpty()) {
            return MasterScale.fromScore(score);
        }
        return ladder.get(rungOf(score, ladder)).grade();
    }

    private static int rungOf(double score, List<GradeStep> ladder) {
        for (int i = 0; i < ladder.size(); i++) {
            if (score >= ladder.get(i).minScore()) {
                return i;
            }
        }
        return ladder.size() - 1;
    }

    /** Signed notch distance on the RESOLVED ladder (positive = the counterfactual is worse). */
    private static Integer notches(String from, String to, List<GradeStep> ladder) {
        int a = -1;
        int b = -1;
        for (int i = 0; i < ladder.size(); i++) {
            if (ladder.get(i).grade().equals(from)) {
                a = i;
            }
            if (ladder.get(i).grade().equals(to)) {
                b = i;
            }
        }
        return a < 0 || b < 0 ? null : b - a;
    }

    private String summary(Rating r, String gradedAs, double score, String gradeSource,
                           String scorecardSource, List<FactorContribution> ranked,
                           GradeDistance up, GradeDistance down, List<BoundaryDriver> drivers,
                           boolean bandAnalysis, Ladder ladder) {
        StringBuilder sb = new StringBuilder();
        sb.append("Grade of record %s (model grade %s, PD %.2f%%) on a deterministic score of %.2f"
                .formatted(r.getFinalGrade(), r.getModelGrade(), r.getPd() * 100, score));
        sb.append(GRADE_SOURCE_MODEL.equals(gradeSource)
                ? ", taken from the confirmed qualitative model composite mapped through the master scale."
                : ", computed by the %s scorecard.".formatted(scorecardSource));
        if (!bandAnalysis) {
            sb.append(GRADE_SOURCE_MODEL.equals(gradeSource)
                    ? " The factor table below explains the QUANTITATIVE scorecard reference, "
                            + "not the grade of record, so no boundary analysis is offered."
                    : (" The ladder that graded this rating (" + scorecardSource + ") is no longer "
                            + "available (" + ladder.source() + " is active), so the boundary "
                            + "analysis is withheld rather than computed on a different ladder."));
        } else {
            sb.append(" Score maps to %s on the resolved ladder.".formatted(gradedAs));
            if (!ranked.isEmpty()) {
                sb.append(" Largest contributors: ");
                sb.append(topContributors(ranked));
                sb.append('.');
            }
        }
        if (up != null) {
            sb.append(" %.2f point(s) below the %s cut-point of %.2f."
                    .formatted(Math.max(0, up.points()), up.grade(), up.cutoff()));
        }
        if (down != null) {
            sb.append(" %.2f point(s) of headroom above the %s floor of %.2f."
                    .formatted(Math.max(0, down.points()), gradedAs, down.cutoff()));
        }
        if (!drivers.isEmpty()) {
            List<String> names = drivers.stream().map(BoundaryDriver::key).toList();
            sb.append(" Grade-critical factor(s) — removing any one alone moves the grade: ")
              .append(String.join(", ", names)).append('.');
        }
        if (r.isOverridden()) {
            sb.append(" The final grade is a %d-notch human override (%s)."
                    .formatted(r.getOverrideNotches(), String.valueOf(r.getReasonCode())));
        }
        return sb.toString();
    }

    private static String topContributors(RatingExplanation ex) {
        return topContributors(ex.factors());
    }

    private static String topContributors(List<FactorContribution> ranked) {
        return ranked.stream().limit(3)
                .map(f -> "%s %.2f pts (%.1f%% of the score)"
                        .formatted(f.key(), f.contribution(), f.contributionPct()))
                .reduce((a, b) -> a + ", " + b)
                .orElse("none");
    }

    /** Best-effort jurisdiction lookup; null degrades to the pack client's own default. */
    private String jurisdictionOf(String reference) {
        try {
            return origination.creditInputs(reference).jurisdiction();
        } catch (Exception e) {
            log.warn("jurisdiction lookup for {} failed ({}); explainability falls back to the "
                    + "default scorecard ladder", reference, e.getMessage());
            return null;
        }
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult res = llm.complete(req);
            return res == null ? LlmResult.notConfigured() : res;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> asMap(Object o) {
        return o instanceof Map ? (Map<String, Object>) o : Map.of();
    }

    private static double dbl(Object o) {
        if (o instanceof Number n) {
            return n.doubleValue();
        }
        if (o instanceof String s) {
            try {
                return Double.parseDouble(s);
            } catch (NumberFormatException ignored) {
                return 0.0;
            }
        }
        return 0.0;
    }

    private static String str(Object o, String dflt) {
        return o == null || String.valueOf(o).isBlank() ? dflt : String.valueOf(o);
    }

    private static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private static double round4(double v) {
        return Math.round(v * 10000.0) / 10000.0;
    }
}
