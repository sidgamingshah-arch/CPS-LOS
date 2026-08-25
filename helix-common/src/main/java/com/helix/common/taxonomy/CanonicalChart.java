package com.helix.common.taxonomy;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * The single canonical chart of accounts onto which all GAAPs are mapped (PRD §4/§7) — and the
 * ONE authoritative definition of it for the whole platform. Input lines are extracted or
 * entered; derived lines are computed deterministically from them.
 *
 * <p>This lives in helix-common because the chart has TWO kinds of consumer sitting on opposite
 * sides of the service graph:
 * <ul>
 *   <li>the DOWNSTREAM engine — origination-service spreads a period against it and computes the
 *       derived lines ({@code CanonicalTaxonomy} delegates straight here);</li>
 *   <li>the UPSTREAM authoring gate — config-service validates an analyst-authored
 *       FINANCIAL_TEMPLATE / PROJECTION_TEMPLATE formula against the chart as its legal
 *       identifier namespace, and config-service cannot depend on a downstream service.</li>
 * </ul>
 * Before this class existed the key lists were copied verbatim into config-service, with a
 * documented one-directional drift hazard: a key REMOVED from the chart but left in the copy kept
 * a dead reference authorable, and the formula evaluator resolves an unknown reference to 0 — a
 * silently wrong DETERMINISTIC figure feeding rating and pricing. There is now one copy.
 *
 * <p>Everything here is dependency-free (JDK only), immutable and computed once at class load, so
 * it is safe and cheap to carry into every service.
 */
public final class CanonicalChart {

    private CanonicalChart() {
    }

    /** Lines that come from source documents (extracted or entered), in chart order. */
    public static final List<String> INPUT_LINES = List.of(
            "REVENUE", "COGS", "OPERATING_EXPENSES", "DEPRECIATION", "INTEREST_EXPENSE", "TAX",
            "TOTAL_ASSETS", "CURRENT_ASSETS", "CASH", "CURRENT_LIABILITIES",
            "SHORT_TERM_DEBT", "LONG_TERM_DEBT", "CURRENT_PORTION_LTD", "NET_WORTH", "CFO");

    /** Lines computed from the input lines, in evaluation order. */
    public static final List<String> DERIVED_LINES = List.of(
            "GROSS_PROFIT", "EBITDA", "EBIT", "PBT", "PAT", "TOTAL_DEBT", "WORKING_CAPITAL",
            "DEBT_SERVICE");

    /**
     * Input + derived in chart order — the canonical part of the legal identifier namespace a
     * template formula may draw on, over and above the template's own declared lines.
     */
    public static final List<String> ALL_LINES = concat(INPUT_LINES, DERIVED_LINES);

    /** Human-readable label per canonical key; unmodifiable, iterates in chart order. */
    public static final Map<String, String> LABELS = labels();

    private static final Set<String> DERIVED_SET = Set.copyOf(DERIVED_LINES);
    private static final Set<String> ALL_SET = Set.copyOf(ALL_LINES);

    /**
     * The chart's internal consistency is an ENFORCED invariant, not a comment. Declaring the
     * derived lines as a literal keeps the chart readable and greppable, but a literal can drift
     * from {@link #deriveAll(Map)} — and both directions are harmful: a key emitted but not
     * declared never reaches the analysis grid's ordered read, while a key declared but not
     * emitted becomes authorable and evaluates to 0. Neither can happen quietly now: the chart
     * fails to LOAD, in every service, the moment the two disagree. (Deriving over an empty map
     * is pure arithmetic on zeros — it runs once, at class load, and cannot throw of itself.)
     */
    static {
        requireSame("DERIVED_LINES", DERIVED_LINES, deriveAll(Map.of()).keySet(),
                "CanonicalChart.deriveAll(...) emits");
        requireSame("LABELS", ALL_LINES, LABELS.keySet(), "CanonicalChart labels");
    }

    /** The label for a canonical key, falling back to the key itself for a template line. */
    public static String label(String key) {
        return LABELS.getOrDefault(key, key);
    }

    /** True when the key is a canonical line the engine COMPUTES (never entered). */
    public static boolean isDerived(String key) {
        return DERIVED_SET.contains(key);
    }

    /** True when the key belongs to the canonical chart at all (input or derived). */
    public static boolean isCanonicalLine(String key) {
        return ALL_SET.contains(key);
    }

    /**
     * Computes the full set of derived lines from a map of canonical values. An absent input is
     * 0 — the platform-wide convention that keeps a spread from exploding because one line is
     * missing for a period.
     */
    public static Map<String, Double> deriveAll(Map<String, Double> v) {
        double grossProfit = g(v, "REVENUE") - g(v, "COGS");
        double ebitda = grossProfit - g(v, "OPERATING_EXPENSES");
        double ebit = ebitda - g(v, "DEPRECIATION");
        double pbt = ebit - g(v, "INTEREST_EXPENSE");
        double pat = pbt - g(v, "TAX");
        double totalDebt = g(v, "SHORT_TERM_DEBT") + g(v, "LONG_TERM_DEBT");
        double workingCapital = g(v, "CURRENT_ASSETS") - g(v, "CURRENT_LIABILITIES");
        double debtService = g(v, "INTEREST_EXPENSE") + g(v, "CURRENT_PORTION_LTD");

        Map<String, Double> d = new LinkedHashMap<>();
        d.put("GROSS_PROFIT", grossProfit);
        d.put("EBITDA", ebitda);
        d.put("EBIT", ebit);
        d.put("PBT", pbt);
        d.put("PAT", pat);
        d.put("TOTAL_DEBT", totalDebt);
        d.put("WORKING_CAPITAL", workingCapital);
        d.put("DEBT_SERVICE", debtService);
        return d;
    }

    private static double g(Map<String, Double> v, String k) {
        return v.getOrDefault(k, 0.0);
    }

    /**
     * Fails loudly (and identically in every service) when a declared key list stops matching the
     * thing it claims to describe. Order matters — the derived lines are read in evaluation order
     * and rendered in chart order — so this compares the sequences, not just the membership.
     */
    static void requireSame(String what, Collection<String> declared, Collection<String> actual,
                            String actualDescription) {
        if (!new ArrayList<>(declared).equals(new ArrayList<>(actual))) {
            throw new IllegalStateException(
                    "Canonical chart of accounts is internally inconsistent: " + what
                            + " declares " + declared + " but " + actualDescription + " " + actual
                            + ". These must match exactly, in order — a mismatch silently changes "
                            + "a deterministic figure or the legal formula namespace.");
        }
    }

    private static List<String> concat(List<String> a, List<String> b) {
        List<String> all = new ArrayList<>(a.size() + b.size());
        all.addAll(a);
        all.addAll(b);
        return List.copyOf(all);
    }

    private static Map<String, String> labels() {
        Map<String, String> m = new LinkedHashMap<>();
        m.put("REVENUE", "Revenue / Turnover");
        m.put("COGS", "Cost of goods sold");
        m.put("OPERATING_EXPENSES", "Operating expenses (ex-D&A)");
        m.put("DEPRECIATION", "Depreciation & amortisation");
        m.put("INTEREST_EXPENSE", "Interest / finance cost");
        m.put("TAX", "Tax expense");
        m.put("TOTAL_ASSETS", "Total assets");
        m.put("CURRENT_ASSETS", "Current assets");
        m.put("CASH", "Cash & equivalents");
        m.put("CURRENT_LIABILITIES", "Current liabilities");
        m.put("SHORT_TERM_DEBT", "Short-term debt");
        m.put("LONG_TERM_DEBT", "Long-term debt");
        m.put("CURRENT_PORTION_LTD", "Current portion of long-term debt");
        m.put("NET_WORTH", "Net worth / equity");
        m.put("CFO", "Cash flow from operations");
        m.put("GROSS_PROFIT", "Gross profit");
        m.put("EBITDA", "EBITDA");
        m.put("EBIT", "EBIT");
        m.put("PBT", "Profit before tax");
        m.put("PAT", "Profit after tax");
        m.put("TOTAL_DEBT", "Total debt");
        m.put("WORKING_CAPITAL", "Net working capital");
        m.put("DEBT_SERVICE", "Annual debt service");
        return Collections.unmodifiableMap(m);
    }
}
