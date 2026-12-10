package com.helix.risk.model;

import com.helix.common.taxonomy.StandardRatios;
import com.helix.risk.dto.CreditInputsDto;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;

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
            // The `> 0` guards that used to stand here were a WORKAROUND, written while
            // StandardRatios published the same 0.0 for a ratio that is genuinely zero and for one
            // whose denominator makes it undefined. They bought "a deal with no financials does not
            // score" at the price of the inversion in miniature: a borrower whose CURRENT_RATIO or
            // DSCR is genuinely 0 escaped its penalty, and one whose net leverage is genuinely 0
            // forwent its +8 — i.e. the two weakest and the strongest balance sheets all read as
            // "no figure". StandardRatios.undefinedKeys now answers the real question, so
            // availability is tested where it belongs and a genuine zero is read as the signal it
            // is: zero current assets is a liquidity failure, zero debt service cover is the worst
            // band, and zero net leverage is the best one.
            //
            // AVAILABILITY, for each of the three, is exactly the rule ModuleSourceResolver applies
            // to a RATIO:* parameter — stated once there, consulted here:
            //   * the spread must be CONFIRMED (the standard set is emitted unconditionally, so an
            //     unspread deal still publishes NET_LEVERAGE = 0.0; this is the gate the old
            //     comment correctly said was missing, and it is why the guards can now go),
            //   * the KEY must be present (never the value — that is the conflation being removed),
            //   * and the ratio must not be one undefinedKeys reports as safeDiv's fallback.
            // An unavailable ratio contributes NOTHING, in either direction, and says so in the
            // rationale: a parameter scored on figures that do not exist is worse than a baseline.
            Set<String> undefined = StandardRatios.undefinedKeys(in.latestFinancials());
            Double cr = available(in, "CURRENT_RATIO", undefined);
            Double dscr = available(in, "DSCR", undefined);
            Double lev = available(in, "NET_LEVERAGE", undefined);
            s = 50;
            if (cr == null) drivers.add("current ratio not defined by the confirmed spread (no contribution)");
            else s += apply(drivers, cr >= 1.5, +15, cr < 1.0 ? -15 : 0,
                    "current ratio %.2f".formatted(cr));
            if (dscr == null) drivers.add("DSCR not defined by the confirmed spread (no contribution)");
            else s += apply(drivers, dscr >= 1.5, +10, dscr < 1.1 ? -12 : 0,
                    "DSCR %.2f".formatted(dscr));
            if (lev == null) drivers.add("net leverage not defined by the confirmed spread (no contribution)");
            else s += apply(drivers, lev < 2.0, +8, lev > 4.0 ? -12 : 0,
                    "net leverage %.1fx".formatted(lev));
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
        String rationale = "Recommended %.0f/100 for '%s' driven by: %s. Grounded in the deal's authoritative grade and spread-derived ratios (a ratio the confirmed spread does not define contributes nothing, in either direction) — deterministic heuristic, no model was called; advisory only.%s"
                .formatted(clamped, q.label(),
                        drivers.isEmpty() ? "baseline (no strong signals)" : String.join("; ", drivers),
                        prompt == null ? "" : " [per model prompt]");
        return new Recommendation(clamped, rationale);
    }

    /**
     * The spread-derived ratio {@code key} as a FIGURE, or {@code null} when the platform has no
     * figure for it on this deal. Never {@code in.ratio(key)}, whose {@code getOrDefault(key, 0.0)}
     * cannot tell an absent ratio from a zero one — the whole point of the distinction this method
     * exists to make. {@code undefined} is {@link StandardRatios#undefinedKeys}' answer for this
     * chart, passed in so it is computed once per recommendation rather than once per ratio.
     *
     * <p>Note which ratios {@code undefinedKeys} deliberately does NOT cover: the COVERAGE ratios
     * (DSCR among them) answer a ~0 denominator by documented convention — 99.0 when the numerator
     * is positive ("no debt service due ⇒ effectively uncapped"), 0.0 otherwise — rather than by a
     * fallback. So a DSCR of 0 on a confirmed spread is a figure: it means there is debt service and
     * no cash flow covering it, which is the worst band and the conservative direction. It takes the
     * penalty, and it used to escape it.</p>
     */
    private static Double available(CreditInputsDto in, String key, Set<String> undefined) {
        if (!in.spreadConfirmed() || in.ratios() == null) return null;
        if (undefined.contains(key)) return null;
        return in.ratios().get(key);   // absent key -> null, by design
    }

    private double apply(List<String> drivers, boolean cond, double up, double downIfFalse, String label) {
        if (cond) { drivers.add(label + " (+" + (int) up + ")"); return up; }
        if (downIfFalse != 0) { drivers.add(label + " (" + (int) downIfFalse + ")"); return downIfFalse; }
        return 0;
    }
}
