package com.helix.common.taxonomy;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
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
 * <p>Three deterministic restatements live here, in the order a spread applies them:
 * <ol>
 *   <li>{@link #deriveAll(Map)} — the single-period P&amp;L / balance-sheet derivations
 *       (gross profit → EBITDA → EBIT → PBT → PAT, total debt, working capital, debt service).</li>
 *   <li>{@link #deriveCashFlow(Map, Map)} — the INDIRECT-METHOD cash-flow statement, which needs
 *       TWO consecutive balance sheets: CFO / CFI / CFF, free cash flow, the net change in cash.</li>
 *   <li>{@link #annualiseFlows(Map, double)} — puts a PART-YEAR (stub) period's flow lines on an
 *       annual footing so the ratio set is comparable with a full year. Balance-sheet stocks are
 *       never scaled. This matters more than it looks: the ratios feed rating and pricing, and a
 *       stub period's raw flows against a full balance sheet overstate leverage and understate
 *       coverage by roughly the fraction of the year that is missing.</li>
 * </ol>
 *
 * <p>Everything here is dependency-free (JDK only), immutable and computed once at class load, so
 * it is safe and cheap to carry into every service. Every restatement is a pure function of the
 * analyst-confirmed figures: no AI, no configuration, no clock, no randomness.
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
     * The INDIRECT-METHOD cash-flow statement, in statement order. Computed by
     * {@link #deriveCashFlow(Map, Map)} from ONE period's P&amp;L plus the MOVEMENT between its
     * balance sheet and the PRIOR period's — so, unlike {@link #DERIVED_LINES}, these lines exist
     * only on a period that HAS a prior period in the same spread. With a single balance sheet
     * there is no movement to derive, and a fabricated cash-flow line is exactly the sort of wrong
     * deterministic figure the platform forbids.
     *
     * <p>They are deliberately NOT in {@link #ALL_LINES}. That list is the legal identifier
     * namespace an authored template formula may draw on, and the formula evaluator resolves an
     * unknown reference to 0 — so admitting a CONDITIONALLY PRESENT line would let a perfectly
     * valid-looking formula silently evaluate against 0 on the oldest period of every spread. They
     * ARE part of {@link #isCanonicalLine(String)}, so a template still cannot re-declare one of
     * these keys as a line of its own and have the collision pass unnoticed.
     */
    public static final List<String> CASH_FLOW_LINES = List.of(
            "WC_CHANGE", "CFO_INDIRECT", "CAPEX", "CFI", "CFF", "FREE_CASH_FLOW",
            "NET_CHANGE_IN_CASH", "CF_UNEXPLAINED");

    /**
     * Input + derived in chart order — the canonical part of the legal identifier namespace a
     * template formula may draw on, over and above the template's own declared lines.
     */
    public static final List<String> ALL_LINES = concat(INPUT_LINES, DERIVED_LINES);

    /** Every key the chart names, in chart order: input, derived, then the cash-flow statement. */
    public static final List<String> ALL_KEYS = concat(ALL_LINES, CASH_FLOW_LINES);

    /**
     * Lines that measure a RATE OVER the reporting period — the P&amp;L, the reported cash-flow
     * line and the whole cash-flow statement. These are the only lines {@link #annualiseFlows}
     * scales for a part-year period: a six-month revenue doubles to an annual run-rate; a
     * six-month closing debt balance does not.
     */
    public static final Set<String> FLOW_LINES = flowLines();

    /**
     * Lines that measure a BALANCE at the period end. Never annualised.
     *
     * <p>{@code DEBT_SERVICE} is deliberately in NEITHER set: it adds a flow (interest expense) to
     * a stock (current portion of long-term debt), so annualisation RE-DERIVES it from annualised
     * inputs instead of scaling the total, which would double-count the stock leg and understate
     * DSCR on every stub period.
     */
    public static final Set<String> STOCK_LINES = stockLines();

    /**
     * Lines translated at the period-AVERAGE FX rate when a statement is restated into another
     * currency: the P&amp;L, and only the P&amp;L. Everything else — balance-sheet stocks, and the
     * cash-flow statement with it — takes the CLOSING rate, so the translated cash-flow statement
     * still reconciles to the movement in the translated cash balance. (Translating CFO/CFI/CFF at
     * an average rate while {@code CASH} moves at closing rates is what puts a "effect of exchange
     * rate changes on cash" plug line into a real statement; the platform does not invent plugs,
     * so it translates the statement coherently instead.)
     */
    public static final Set<String> AVERAGE_RATE_LINES = averageRateLines();

    /** Human-readable label per canonical key; unmodifiable, iterates in chart order. */
    public static final Map<String, String> LABELS = labels();

    private static final Set<String> DERIVED_SET = derivedSet();
    private static final Set<String> CASH_FLOW_SET = Set.copyOf(CASH_FLOW_LINES);
    private static final Set<String> ALL_SET = Set.copyOf(ALL_KEYS);

    /**
     * The balance-sheet lines a cash-flow MOVEMENT cannot be honestly derived without, on EITHER
     * side of the comparison. Every one of them is differenced by {@link #deriveCashFlow}, and the
     * chart's absent-reads-as-0 convention — which is right for a single-period ratio — is
     * catastrophic for a movement: a P&amp;L-only comparative (a filing that quotes last year's
     * revenue but no balance sheet) would make {@code nfa(prior)} 0 and report the borrower's
     * ENTIRE fixed-asset base as this year's capex, and its entire debt stack as this year's
     * borrowing. Worse, that statement passes its own {@code CF_UNEXPLAINED} tie check, because
     * a comparison against an all-zero balance sheet is internally consistent.
     *
     * <p>The debt lines are deliberately NOT anchors: a borrower with no short-term debt states no
     * SHORT_TERM_DEBT line, and reading that as zero is correct. These five are the ones whose
     * absence means "no balance sheet was given", not "the balance is nil".
     */
    private static final Set<String> BALANCE_SHEET_ANCHORS = Set.of(
            "TOTAL_ASSETS", "CURRENT_ASSETS", "CASH", "CURRENT_LIABILITIES", "NET_WORTH");

    /** True when the map states every {@link #BALANCE_SHEET_ANCHORS} line with a non-null value. */
    private static boolean hasBalanceSheet(Map<String, Double> v) {
        if (v == null) return false;
        for (String key : BALANCE_SHEET_ANCHORS) {
            if (v.get(key) == null) return false;
        }
        return true;
    }

    /**
     * An all-zero but COMPLETE balance sheet — the probe the class-load self-check differences
     * against itself to read back the cash-flow line list. It has to state every anchor, because
     * {@link #deriveCashFlow} correctly emits nothing at all for an incomplete one.
     */
    private static Map<String, Double> zeroBalanceSheet() {
        Map<String, Double> m = new LinkedHashMap<>();
        for (String key : BALANCE_SHEET_ANCHORS) {
            m.put(key, 0.0);
        }
        return m;
    }

    /**
     * The chart's internal consistency is an ENFORCED invariant, not a comment. Declaring the
     * derived lines as a literal keeps the chart readable and greppable, but a literal can drift
     * from {@link #deriveAll(Map)} — and both directions are harmful: a key emitted but not
     * declared never reaches the analysis grid's ordered read, while a key declared but not
     * emitted becomes authorable and evaluates to 0. Neither can happen quietly now: the chart
     * fails to LOAD, in every service, the moment the two disagree. (Deriving over an empty map
     * is pure arithmetic on zeros — it runs once, at class load, and cannot throw of itself.)
     *
     * <p>The cash-flow statement is held to the same standard. It needs a NON-EMPTY probe on both
     * sides because it returns nothing at all when there is no prior period, so two all-zero
     * single-key maps stand in for two balance sheets.
     */
    static {
        requireSame("DERIVED_LINES", DERIVED_LINES, deriveAll(Map.of()).keySet(),
                "CanonicalChart.deriveAll(...) emits");
        requireSame("CASH_FLOW_LINES", CASH_FLOW_LINES,
                deriveCashFlow(zeroBalanceSheet(), zeroBalanceSheet()).keySet(),
                "CanonicalChart.deriveCashFlow(...) emits");
        requireSame("LABELS", ALL_KEYS, LABELS.keySet(), "CanonicalChart labels");
        // Every key the chart names is classified as a flow or a stock — except DEBT_SERVICE,
        // which is genuinely both and is re-derived rather than scaled. An unclassified key would
        // be silently left un-annualised on a stub period, i.e. a wrong ratio with no signal.
        for (String key : ALL_KEYS) {
            if (FLOW_LINES.contains(key) == STOCK_LINES.contains(key) && !"DEBT_SERVICE".equals(key)) {
                throw new IllegalStateException(
                        "Canonical chart line '" + key + "' is not classified exactly once as a "
                                + "flow or a stock. Annualisation scales flows and must never scale "
                                + "stocks, so an unclassified line silently produces a wrong ratio "
                                + "on any part-year period.");
            }
        }
    }

    /** The label for a canonical key, falling back to the key itself for a template line. */
    public static String label(String key) {
        return LABELS.getOrDefault(key, key);
    }

    /**
     * True when the key is a canonical line the engine COMPUTES (never entered) — the
     * single-period derivations AND the cash-flow statement.
     */
    public static boolean isDerived(String key) {
        return DERIVED_SET.contains(key);
    }

    /** True when the key is a line of the indirect-method cash-flow statement. */
    public static boolean isCashFlow(String key) {
        return CASH_FLOW_SET.contains(key);
    }

    /**
     * True when the key belongs to the canonical chart at all (input, derived, or a line of the
     * cash-flow statement).
     */
    public static boolean isCanonicalLine(String key) {
        return ALL_SET.contains(key);
    }

    /** True for a line that measures a RATE over the period, i.e. one annualisation may scale. */
    public static boolean isFlow(String key) {
        return FLOW_LINES.contains(key);
    }

    /** True for a line that measures a BALANCE at the period end, i.e. one annualisation must not scale. */
    public static boolean isStock(String key) {
        return STOCK_LINES.contains(key);
    }

    /** True for a line translated at the period-AVERAGE FX rate rather than the closing rate. */
    public static boolean isAverageRateTranslated(String key) {
        return AVERAGE_RATE_LINES.contains(key);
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

    /**
     * The INDIRECT-METHOD cash-flow statement for {@code current}, derived from its P&amp;L and the
     * movement of every balance-sheet line against {@code prior}. Returns an EMPTY map unless BOTH
     * sides state a complete balance sheet ({@link #BALANCE_SHEET_ANCHORS}): with one balance sheet
     * there is no movement, and with a P&amp;L-only comparative the movement would be measured
     * against zeros — a fabricated cash-flow line is exactly the kind of wrong deterministic figure
     * the platform forbids. {@code current} may be the entered lines alone — {@code PAT} is derived
     * on the spot when it is not already present.
     *
     * <p>The derivation, on the canonical chart's own lines:
     * <pre>
     *   non-cash current assets      NCCA = CURRENT_ASSETS - CASH
     *   operating current liabs      NDCL = CURRENT_LIABILITIES - SHORT_TERM_DEBT - CURRENT_PORTION_LTD
     *   net non-current assets       NFA  = TOTAL_ASSETS - CURRENT_ASSETS
     *
     *   WC_CHANGE          = dNCCA - dNDCL              (positive = cash ABSORBED by working capital)
     *   CFO_INDIRECT       = PAT + DEPRECIATION - WC_CHANGE
     *   CAPEX              = dNFA + DEPRECIATION        (net additions grossed back up for the D&amp;A)
     *   CFI                = -CAPEX
     *   CFF                = dSHORT_TERM_DEBT + dCURRENT_PORTION_LTD + dLONG_TERM_DEBT
     *                        + (dNET_WORTH - PAT)       (net equity movement excluding earnings)
     *   FREE_CASH_FLOW     = CFO_INDIRECT + CFI
     *   NET_CHANGE_IN_CASH = dCASH                      (the reported movement)
     *   CF_UNEXPLAINED     = NET_CHANGE_IN_CASH - (CFO_INDIRECT + CFI + CFF)
     * </pre>
     *
     * <p>Substituting the balance-sheet identity {@code TOTAL_ASSETS = CURRENT_LIABILITIES +
     * LONG_TERM_DEBT + NET_WORTH} collapses {@code CFO + CFI + CFF} exactly to {@code dCASH}. So on
     * a statement that BALANCES the cash-flow statement TIES and {@code CF_UNEXPLAINED} is zero;
     * on one that does not, {@code CF_UNEXPLAINED} is the movement in that balance-sheet residual.
     * It is surfaced as its own line rather than plugged into one of the three activity totals —
     * plugging is what would turn an unbalanced statement into a plausible-looking lie. Note that
     * {@code PAT} appears with both signs (in CFO and in CFF) and therefore cancels, so the tie
     * holds whatever the period's earnings are.
     */
    public static Map<String, Double> deriveCashFlow(Map<String, Double> current,
                                                     Map<String, Double> prior) {
        Map<String, Double> d = new LinkedHashMap<>();
        if (!hasBalanceSheet(current) || !hasBalanceSheet(prior)) {
            return d;
        }
        double pat = current.containsKey("PAT") ? g(current, "PAT") : g(deriveAll(current), "PAT");
        double dep = g(current, "DEPRECIATION");

        double wcChange = (ncca(current) - ncca(prior)) - (ndcl(current) - ndcl(prior));
        double cfo = pat + dep - wcChange;
        double capex = (nfa(current) - nfa(prior)) + dep;
        double cfi = -capex;
        double cff = (g(current, "SHORT_TERM_DEBT") - g(prior, "SHORT_TERM_DEBT"))
                + (g(current, "CURRENT_PORTION_LTD") - g(prior, "CURRENT_PORTION_LTD"))
                + (g(current, "LONG_TERM_DEBT") - g(prior, "LONG_TERM_DEBT"))
                + ((g(current, "NET_WORTH") - g(prior, "NET_WORTH")) - pat);
        double netChange = g(current, "CASH") - g(prior, "CASH");

        d.put("WC_CHANGE", money(wcChange));
        d.put("CFO_INDIRECT", money(cfo));
        d.put("CAPEX", money(capex));
        d.put("CFI", money(cfi));
        d.put("CFF", money(cff));
        d.put("FREE_CASH_FLOW", money(cfo + cfi));
        d.put("NET_CHANGE_IN_CASH", money(netChange));
        d.put("CF_UNEXPLAINED", money(netChange - (cfo + cfi + cff)));
        return d;
    }

    /**
     * The factor that puts a {@code periodMonths}-long period's FLOW lines on an annual footing:
     * {@code 12 / periodMonths}. A full year is 1.0 EXACTLY (so the annualised path is bit-for-bit
     * the un-annualised one); a six-month stub is 2.0; an eighteen-month transition period is
     * 0.666667 — de-annualised, not annualised. Rounded to 6 dp so the factor that is recorded on
     * the spread is the factor that was applied: a reader multiplying the printed figure by the
     * printed factor gets the printed annualised figure.
     */
    public static double annualisationFactor(int periodMonths) {
        if (periodMonths <= 0) {
            throw new IllegalArgumentException("periodMonths must be positive, got " + periodMonths);
        }
        if (periodMonths == 12) {
            return 1.0;
        }
        return Math.round((12.0 / periodMonths) * 1_000_000.0) / 1_000_000.0;
    }

    /**
     * Restates a period's lines onto an annual footing: every {@link #FLOW_LINES flow} is
     * multiplied by {@code factor} and rounded to 2 dp; every other line is copied verbatim. That
     * deliberately includes balance-sheet {@link #STOCK_LINES stocks} (a closing balance is
     * already an annual figure) AND any key the chart does not classify — a template's extra input
     * line, whose flow/stock nature is declared nowhere. Guessing at those would fabricate a
     * figure, so they are left exactly as reported.
     *
     * <p>{@code factor == 1.0} returns the SAME map instance. That is what keeps every full-year
     * spread in the platform byte-identical to before annualisation existed.
     */
    public static Map<String, Double> annualiseFlows(Map<String, Double> values, double factor) {
        if (values == null || factor == 1.0) {
            return values;
        }
        Map<String, Double> out = new LinkedHashMap<>();
        for (var e : values.entrySet()) {
            Double v = e.getValue();
            // Written as a statement, not a conditional expression: `cond ? money(...) : v` mixes a
            // primitive double with a Double, which promotes the WHOLE expression to double and so
            // unboxes `v` on the null branch — an NPE on exactly the explicitly-null line that
            // g() above is careful to read as 0. An absent-or-null line stays absent-or-null here.
            if (v != null && isFlow(e.getKey())) {
                out.put(e.getKey(), money(v * factor));
            } else {
                out.put(e.getKey(), v);
            }
        }
        return out;
    }

    /** Non-cash current assets. */
    private static double ncca(Map<String, Double> v) {
        return g(v, "CURRENT_ASSETS") - g(v, "CASH");
    }

    /** Operating (non-debt) current liabilities. */
    private static double ndcl(Map<String, Double> v) {
        return g(v, "CURRENT_LIABILITIES") - g(v, "SHORT_TERM_DEBT") - g(v, "CURRENT_PORTION_LTD");
    }

    /** Net non-current ("fixed") assets. */
    private static double nfa(Map<String, Double> v) {
        return g(v, "TOTAL_ASSETS") - g(v, "CURRENT_ASSETS");
    }

    /** Money rounding: 2 dp, so a derived or restated figure prints and round-trips identically. */
    private static double money(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private static double g(Map<String, Double> v, String k) {
        Double d = v.get(k);
        return d == null ? 0.0 : d;   // absent OR explicitly-null line reads as 0 (chart convention)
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

    /** The engine-computed keys: the single-period derivations plus the cash-flow statement. */
    private static Set<String> derivedSet() {
        Set<String> s = new LinkedHashSet<>(DERIVED_LINES);
        s.addAll(CASH_FLOW_LINES);
        return Set.copyOf(s);
    }

    /** P&L lines — the only ones a currency restatement translates at the period-average rate. */
    private static Set<String> profitAndLossLines() {
        return Set.of("REVENUE", "COGS", "OPERATING_EXPENSES", "DEPRECIATION", "INTEREST_EXPENSE",
                "TAX", "GROSS_PROFIT", "EBITDA", "EBIT", "PBT", "PAT");
    }

    private static Set<String> flowLines() {
        Set<String> s = new LinkedHashSet<>(profitAndLossLines());
        s.add("CFO");                  // the reported cash-flow-from-operations input line
        s.addAll(CASH_FLOW_LINES);     // every line of the derived cash-flow statement
        return Set.copyOf(s);
    }

    private static Set<String> stockLines() {
        return Set.of("TOTAL_ASSETS", "CURRENT_ASSETS", "CASH", "CURRENT_LIABILITIES",
                "SHORT_TERM_DEBT", "LONG_TERM_DEBT", "CURRENT_PORTION_LTD", "NET_WORTH",
                "TOTAL_DEBT", "WORKING_CAPITAL");
    }

    private static Set<String> averageRateLines() {
        return profitAndLossLines();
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
        m.put("WC_CHANGE", "(Increase) / decrease in working capital");
        m.put("CFO_INDIRECT", "Net cash from operating activities (indirect)");
        m.put("CAPEX", "Capital expenditure (derived)");
        m.put("CFI", "Net cash used in investing activities");
        m.put("CFF", "Net cash from financing activities");
        m.put("FREE_CASH_FLOW", "Free cash flow (CFO + CFI)");
        m.put("NET_CHANGE_IN_CASH", "Net increase / (decrease) in cash");
        m.put("CF_UNEXPLAINED", "Unexplained cash movement (balance-sheet residual)");
        return Collections.unmodifiableMap(m);
    }
}
