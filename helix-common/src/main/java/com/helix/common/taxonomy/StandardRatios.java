package com.helix.common.taxonomy;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * The standard credit ratio set computed from the canonical chart (PRD §4, US-4.3) — the ONE
 * authoritative definition, for the same reason as {@link CanonicalChart}: origination-service
 * COMPUTES the set ({@code Ratios} delegates straight here) while config-service must know its
 * KEYS to reject an authored FINANCIAL_TEMPLATE ratio that would collide with a standard one
 * (the standard set always wins downstream, so the authored formula would be silently dropped).
 *
 * <p>These thirteen ratios are always computed and are never overridable by a template. The
 * arithmetic is deterministic — no GenAI anywhere near it — and every figure is rounded to the
 * platform's 3-dp ratio convention.
 *
 * <p>IMPORTANT — the figures handed to {@link #compute(Map)} must ALREADY be on an annual footing.
 * A part-year (stub) period's raw flows sit against a full balance sheet, which overstates leverage
 * and understates coverage by roughly the fraction of the year that is missing, and this set feeds
 * origination's {@code creditInputs()} → rating → pricing. The spread annualises flow lines BEFORE
 * calling in (see {@link CanonicalChart#annualiseFlows(Map, double)}); this class does not, and
 * must not, guess at a period length it cannot see.
 */
public final class StandardRatios {

    private StandardRatios() {
    }

    /**
     * The standard ratio keys, in computation order. The last four are the CASH-FLOW coverage
     * ratios, which read the indirect-method cash-flow statement and so are 0 (the platform's
     * safeDiv convention) on a period that has no prior period to derive one from.
     */
    public static final List<String> KEYS = List.of(
            "EBITDA_MARGIN", "NET_MARGIN", "GROSS_LEVERAGE", "NET_LEVERAGE", "INTEREST_COVERAGE",
            "DSCR", "CURRENT_RATIO", "GEARING", "RETURN_ON_EQUITY",
            "CFO_DSCR", "CFO_TO_DEBT", "CASH_CONVERSION", "FCF_TO_DEBT");

    private static final Set<String> KEY_SET = Set.copyOf(KEYS);

    /**
     * {@link #KEYS} is an ENFORCED invariant, not a comment. A ratio that {@link #compute(Map)}
     * emits but does not declare would be authorable as an {@code extraRatios} key and then
     * SILENTLY DROPPED downstream (the standard set always wins) — exactly the defect the
     * authoring gate exists to catch. So the class fails to LOAD, in every service, the moment
     * the declared keys stop matching the computed ones.
     */
    static {
        CanonicalChart.requireSame("StandardRatios.KEYS", KEYS, compute(Map.of()).keySet(),
                "StandardRatios.compute(...) emits");
    }

    /** True when the key names one of the standard, non-overridable ratios. */
    public static boolean isStandard(String key) {
        return KEY_SET.contains(key);
    }

    public static Map<String, Double> compute(Map<String, Double> f) {
        Map<String, Double> r = new LinkedHashMap<>();
        double revenue = f.getOrDefault("REVENUE", 0.0);
        double ebitda = f.getOrDefault("EBITDA", 0.0);
        double ebit = f.getOrDefault("EBIT", 0.0);
        double pat = f.getOrDefault("PAT", 0.0);
        double totalDebt = f.getOrDefault("TOTAL_DEBT", 0.0);
        double cash = f.getOrDefault("CASH", 0.0);
        double interest = f.getOrDefault("INTEREST_EXPENSE", 0.0);
        double debtService = f.getOrDefault("DEBT_SERVICE", 0.0);
        double cfo = f.getOrDefault("CFO", 0.0);
        double netWorth = f.getOrDefault("NET_WORTH", 0.0);
        double currentAssets = f.getOrDefault("CURRENT_ASSETS", 0.0);
        double currentLiab = f.getOrDefault("CURRENT_LIABILITIES", 0.0);
        // Cash-flow-statement inputs — present only when the spread has a prior period to derive
        // the movement from (see CanonicalChart.deriveCashFlow).
        double cfoIndirect = f.getOrDefault("CFO_INDIRECT", 0.0);
        // The cash flow the coverage ratios below are measured on: the REPORTED CFO line when the
        // analyst captured one, else the derived indirect-method CFO. Never a blend of the two, and
        // presence is tested on the KEY, not on the value: a genuinely reported CFO of zero is a
        // statement about the business and must not be quietly replaced by the derived figure.
        double cfoUsed = f.containsKey("CFO") ? cfo : cfoIndirect;
        // FREE cash flow on the SAME basis: cfoUsed plus investing cash flow (CFI is negative for
        // capex). Deliberately NOT the FREE_CASH_FLOW statement line, which is always
        // CFO_INDIRECT + CFI: mixing a derived-CFO numerator here with a reported-CFO numerator in
        // CFO_TO_DEBT lets FCF/debt come out ABOVE CFO/debt on a borrower with real capex, which is
        // arithmetically impossible and would read as a data error in a credit paper. Gated on CFI
        // being PRESENT, not on its value: with no cash-flow statement there is no capex figure, so
        // free cash flow is unknown and reports as the safeDiv 0 rather than being quietly equated
        // to CFO.
        boolean haveInvesting = f.containsKey("CFI");
        double freeCashFlow = haveInvesting ? cfoUsed + f.getOrDefault("CFI", 0.0) : 0.0;

        r.put("EBITDA_MARGIN", round(safeDiv(ebitda, revenue, 0.0)));
        r.put("NET_MARGIN", round(safeDiv(pat, revenue, 0.0)));
        r.put("GROSS_LEVERAGE", round(safeDiv(totalDebt, ebitda, 0.0)));
        r.put("NET_LEVERAGE", round(safeDiv(totalDebt - cash, ebitda, 0.0)));
        r.put("INTEREST_COVERAGE", round(coverage(ebit, interest)));
        r.put("DSCR", round(coverage(cfo > 0 ? cfo : ebitda, debtService)));
        r.put("CURRENT_RATIO", round(safeDiv(currentAssets, currentLiab, 0.0)));
        r.put("GEARING", round(safeDiv(totalDebt, netWorth, 0.0)));
        r.put("RETURN_ON_EQUITY", round(safeDiv(pat, netWorth, 0.0)));
        // ---- cash-flow coverage. Additive: DSCR above keeps its historical definition verbatim
        // (reported CFO when positive, else EBITDA), so every existing grade, scorecard factor and
        // price is byte-identical. CFO_DSCR is the same coverage measured strictly on cash flow.
        r.put("CFO_DSCR", round(coverage(cfoUsed, debtService)));
        r.put("CFO_TO_DEBT", round(safeDiv(cfoUsed, totalDebt, 0.0)));
        r.put("CASH_CONVERSION", round(safeDiv(cfoUsed, ebitda, 0.0)));
        r.put("FCF_TO_DEBT", round(safeDiv(freeCashFlow, totalDebt, 0.0)));
        return r;
    }

    /**
     * Coverage convention, PRESERVED VERBATIM from the pre-promotion origination-service code.
     * Note the deliberate asymmetry with {@link #safeDiv}: a ~0 denominator here yields 99.0 for
     * a positive numerator ("no debt service / interest => effectively uncapped"), where safeDiv
     * yields its 0 fallback. That inconsistency predates this class; changing it would MOVE real
     * deterministic figures (INTEREST_COVERAGE / DSCR feed rating and pricing), so it is left
     * exactly as it was and must be addressed, if at all, as its own governed change.
     */
    private static double coverage(double num, double den) {
        if (den <= 0.0001) {
            return num > 0 ? 99.0 : 0.0;   // no debt service / interest => effectively uncapped
        }
        return num / den;
    }

    private static double safeDiv(double num, double den, double fallback) {
        return Math.abs(den) < 0.0001 ? fallback : num / den;
    }

    private static double round(double v) {
        return Math.round(v * 1000.0) / 1000.0;
    }
}
