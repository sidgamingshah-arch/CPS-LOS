package com.helix.risk.model;

import com.helix.risk.dto.CreditInputsDto;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;

/**
 * Advisory recommender for STANDALONE parameters — the judgmental questions that
 * do NOT come from another CPS module/screen (management quality, business
 * profile, governance/ESG, industry outlook, …). This is the qualitative-scorecard
 * scoring capability, reinstated and scoped to non-sourced parameters: it produces
 * a 0-100 score + a rationale grounded on the deal's authoritative grade and the
 * spread-derived ratios, so every recommendation is explainable, never invented.
 *
 * <h2>THIS IS NOT AN AI CAPABILITY — attribute it accordingly</h2>
 * <p>Every branch below is a Java {@code String.contains(..)} on the question key plus fixed
 * additive weights over figures already on the deal. No model is called, no prompt is sent, and
 * nothing here depends on {@code helix.llm.*}: it is a pure, reproducible function of
 * {@code (question key, CreditInputsDto, gradeStrength)}. Its output must therefore be stamped
 * {@code audit.engine(..)} ({@code actorType = SYSTEM}), <b>never</b> {@code audit.ai(..)}. On a
 * platform whose central claim is that the append-only trail distinguishes HUMAN / AI / SYSTEM, a
 * false AI attribution is worse than none — it manufactures evidence of a model decision that
 * never happened, and an examiner would read it as proof of exactly the thing the platform
 * promises does not occur. Recorded capability names on this path must not imply a model either.
 * If this is ever genuinely replaced by a model call, the attribution moves back to
 * {@code audit.ai(..)} <i>in the same change</i>.</p>
 *
 * <p>Advisory only — a human reviews/overrides, and the score never moves the authoritative
 * grade.</p>
 */
@Component
public class StandaloneScorer {

    public record Recommendation(double score, String rationale) { }

    /**
     * Recommend a 0-100 score for a standalone question, keyed by its {@code key}
     * (well-known judgmental dimensions) with a graceful default for any other key.
     * {@code gradeStrength} is the authoritative grade mapped to 0-100.
     */
    public Recommendation recommend(ModelDefs.Question q, CreditInputsDto in, double gradeStrength) {
        List<String> drivers = new ArrayList<>();
        String key = q.key() == null ? "" : q.key().toLowerCase();
        double s;
        if (key.contains("management") || key.contains("promoter")) {
            s = 55;
            s += apply(drivers, gradeStrength >= 67, +12, gradeStrength < 45 ? -15 : 0,
                    "authoritative grade strength %.0f/100".formatted(gradeStrength));
            s += apply(drivers, "LARGE_CORPORATE".equalsIgnoreCase(in.segment()), +8, 0, "segment " + in.segment());
            s += apply(drivers, in.secured(), +5, 0, "secured facility");
        } else if (key.contains("industry") || key.contains("sector") || key.contains("outlook")) {
            double growth = in.trends() == null ? 0 : in.trends().getOrDefault("REVENUE_GROWTH", 0.0);
            s = 50;
            s += apply(drivers, growth > 0.10, +12, growth < 0 ? -10 : 0, "revenue growth %.0f%%".formatted(growth * 100));
            s += apply(drivers, gradeStrength >= 60, +8, 0, "grade strength");
        } else if (key.contains("business") || key.contains("operating") || key.contains("profile")) {
            s = 50;
            s += apply(drivers, in.requestedAmount() >= 1_000_000_000d, +12, 0, "scale (exposure)");
            s += apply(drivers, "LARGE_CORPORATE".equalsIgnoreCase(in.segment())
                    || "MID_CORPORATE".equalsIgnoreCase(in.segment()), +8, -5, "segment " + in.segment());
        } else if (key.contains("financial") || key.contains("liquidity") || key.contains("flexibility")) {
            // NOTE on the `> 0` guards below — they are LOAD-BEARING, not sloppiness, and they are
            // deliberately NOT changed to a presence test the way ModuleSourceResolver's were.
            // in.ratio(..) collapses absent to 0.0, and unlike the resolver this method has no
            // spreadConfirmed gate, so for a deal with no spread it sees the all-zero degenerate
            // ratio set that StandardRatios.compute(Map.of()) emits. The guards are what stop that
            // set from scoring. The cost is the ABSENT-vs-ZERO inversion in miniature: a borrower
            // whose CURRENT_RATIO or DSCR is genuinely 0 escapes its penalty, and one whose net
            // leverage is genuinely 0 forgoes its +8. Removing the guards would trade that for the
            // worse error of scoring a deal with no financials at all, so the honest fix is upstream
            // (StandardRatios must distinguish an undefined ratio from a zero one) and not here —
            // see ModuleSourceResolver's KNOWN RESIDUAL note. Reported, deliberately not guessed.
            double cr = in.ratio("CURRENT_RATIO");
            double dscr = in.ratio("DSCR");
            double lev = in.ratio("NET_LEVERAGE");
            s = 50;
            s += apply(drivers, cr >= 1.5, +15, cr > 0 && cr < 1.0 ? -15 : 0, "current ratio %.2f".formatted(cr));
            s += apply(drivers, dscr >= 1.5, +10, dscr > 0 && dscr < 1.1 ? -12 : 0, "DSCR %.2f".formatted(dscr));
            s += apply(drivers, lev > 0 && lev < 2.0, +8, lev > 4.0 ? -12 : 0, "net leverage %.1fx".formatted(lev));
        } else if (key.contains("governance") || key.contains("esg") || key.contains("succession")) {
            s = 55;
            s += apply(drivers, gradeStrength >= 60, +8, gradeStrength < 40 ? -10 : 0, "grade strength");
            s += apply(drivers, in.secured(), +5, 0, "structure / security discipline");
        } else if (key.contains("group") || key.contains("parent") || key.contains("support")) {
            s = 50;
            s += apply(drivers, "LARGE_CORPORATE".equalsIgnoreCase(in.segment()), +10, 0, "group standing");
        } else {
            s = 50;
            s += apply(drivers, gradeStrength >= 60, +10, gradeStrength < 45 ? -10 : 0, "grade strength");
        }
        double clamped = Math.max(0, Math.min(100, s));
        String prompt = q.source() != null && q.source().prompt() != null ? q.source().prompt() : null;
        String rationale = "Recommended %.0f/100 for '%s' driven by: %s. Grounded in the deal's authoritative grade and spread-derived ratios — deterministic heuristic, no model was called; advisory only.%s"
                .formatted(clamped, q.label(),
                        drivers.isEmpty() ? "baseline (no strong signals)" : String.join("; ", drivers),
                        prompt == null ? "" : " [per model prompt]");
        return new Recommendation(clamped, rationale);
    }

    private double apply(List<String> drivers, boolean cond, double up, double downIfFalse, String label) {
        if (cond) { drivers.add(label + " (+" + (int) up + ")"); return up; }
        if (downIfFalse != 0) { drivers.add(label + " (" + (int) downIfFalse + ")"); return downIfFalse; }
        return 0;
    }
}
