package com.helix.common.assessment;

import com.helix.common.formula.FormulaEvaluator;
import com.helix.common.taxonomy.CanonicalChart;
import com.helix.common.web.HumanText;

import java.util.ArrayList;
import java.util.Currency;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * The ONE definition of the {@code ASSESSMENT_METHOD} rule-pack payload (roadmap Theme B1–B3): the method
 * vocabulary, each method's parameters and the selection rules that pick a method per facility. Shared by
 * the two sides of the service graph exactly as {@link CanonicalChart} is:
 * <ul>
 *   <li>config-service's authoring gate ({@code AssessmentMethodValidator}) runs {@link #problems} on every
 *       ASSESSMENT_METHOD draft (400) and again at sign-off (409);</li>
 *   <li>risk-service's assessment engine reads the same keys and re-runs {@link #problems} on the pack it
 *       is about to compute under, so a pack that could not have been authored is never computed on.</li>
 * </ul>
 * A pure function of the payload: no I/O, no clock, no randomness.
 *
 * <h2>Payload</h2>
 * <pre>
 * {
 *   "illustrative": true,                 // seeded packs: the bank's policy supplies the real numbers
 *   "currency": "INR",                    // every money parameter and amount band is in this currency
 *   "policyRef": "…",
 *   "extraLines": ["INVENTORY", …],       // template lines a definition / formula may also read
 *   "absentMeansZero": ["SHORT_TERM_DEBT", …],   // a line whose absence states a nil balance
 *   "definitions": {"TCA": "CURRENT_ASSETS", "OCL": "CURRENT_LIABILITIES - SHORT_TERM_DEBT",
 *                   "NWC": "CURRENT_ASSETS - CURRENT_LIABILITIES", "TURNOVER": "REVENUE"},
 *   "selection": [ {"id", "facilityTypes": [...], "segments"?, "sectors"?, "minAmount"?, "maxAmount"?,
 *                   "amountBasis"?: FACILITY | DEAL_TOTAL, "method", "policyRef"} … ],   // first match wins
 *   "methods": { "TURNOVER": {...}, "MPBF_II": {...}, … }   // each with its own policyRef
 * }
 * </pre>
 * Fractions are decimals (0.25 = 25%); day and month counts are integers. The messages are a contract: the
 * e2e matches substrings of them.
 */
public final class AssessmentMethodSchema {

    private AssessmentMethodSchema() {
    }

    public static final String TYPE = "ASSESSMENT_METHOD";

    /** B1 working capital. */
    public static final String TURNOVER = "TURNOVER";
    public static final String MPBF_I = "MPBF_I";
    public static final String MPBF_II = "MPBF_II";
    public static final String CASH_BUDGET = "CASH_BUDGET";
    public static final String BANK_CASH_FLOW = "BANK_CASH_FLOW";
    /** B2 trade (fund-based) and non-fund. */
    public static final String PACKING_CREDIT = "PACKING_CREDIT";
    public static final String BILL_DISCOUNTING = "BILL_DISCOUNTING";
    public static final String VENDOR_DEALER = "VENDOR_DEALER";
    public static final String LC = "LC";
    public static final String BG = "BG";
    public static final String SBLC = "SBLC";
    /** B3 term loan and project. */
    public static final String TERM_LOAN = "TERM_LOAN";

    /** Every method, in roadmap order. */
    public static final List<String> METHODS = List.of(TURNOVER, MPBF_I, MPBF_II, CASH_BUDGET, BANK_CASH_FLOW,
            PACKING_CREDIT, BILL_DISCOUNTING, VENDOR_DEALER, LC, BG, SBLC, TERM_LOAN);

    /** The roadmap item each method belongs to. */
    public static final Map<String, String> FAMILY = family();

    /** The working-capital methods that read the pack's {@code definitions}. */
    public static final Set<String> WC_METHODS = Set.of(TURNOVER, MPBF_I, MPBF_II);

    /** Definitions the working-capital methods read (each a formula over spread / projection lines). */
    public static final List<String> WC_DEFINITIONS = List.of("TCA", "OCL", "NWC", "TURNOVER");

    /** Where a working-capital method reads its figures from. */
    public static final String LATEST_ACTUAL = "LATEST_ACTUAL";
    public static final String PROJECTION_Y1 = "PROJECTION_Y1";
    public static final List<String> BASES = List.of(LATEST_ACTUAL, PROJECTION_Y1);

    /** What an amount band compares: the facility's requested amount, or the deal's total. */
    public static final String FACILITY = "FACILITY";
    public static final String DEAL_TOTAL = "DEAL_TOTAL";
    public static final List<String> AMOUNT_BASES = List.of(FACILITY, DEAL_TOTAL);

    public static final List<String> BG_TYPES = List.of("PERFORMANCE", "FINANCIAL", "ADVANCE_PAYMENT", "BID");
    public static final List<String> REPAYMENT_OPTIONS = List.of("EQUAL", "STEP_UP", "STRUCTURED", "BALLOON");
    public static final List<String> MORATORIUM_INTEREST = List.of("SERVICED", "CAPITALISED");

    /** The run-time name of the requested amount inside a BANK_CASH_FLOW formula. */
    public static final String REQUESTED_AMOUNT = "REQUESTED_AMOUNT";
    /** Projection year-1 lines are named {@code P1_<LINE>} inside a BANK_CASH_FLOW formula. */
    public static final String PROJECTION_PREFIX = "P1_";

    private static final Pattern IDENT = Pattern.compile("[A-Z][A-Z0-9_]{0,59}");

    private static Map<String, String> family() {
        Map<String, String> m = new LinkedHashMap<>();
        for (String k : List.of(TURNOVER, MPBF_I, MPBF_II, CASH_BUDGET, BANK_CASH_FLOW)) m.put(k, "B1_WORKING_CAPITAL");
        for (String k : List.of(PACKING_CREDIT, BILL_DISCOUNTING, VENDOR_DEALER)) m.put(k, "B2_TRADE");
        for (String k : List.of(LC, BG, SBLC)) m.put(k, "B2_NON_FUND");
        m.put(TERM_LOAN, "B3_TERM_PROJECT");
        return java.util.Collections.unmodifiableMap(m);
    }

    public static boolean isAssessmentMethod(String type) {
        return TYPE.equals(type);
    }

    /** True when {@code s} is an identifier a formula or a line list may name. */
    public static boolean isIdentifier(String s) {
        return s != null && IDENT.matcher(s).matches();
    }

    /** True when the payload's working-capital methods need the {@link #PROJECTION_Y1} basis. */
    public static boolean usesProjection(Map<String, Object> methodParams, String method) {
        if (methodParams == null) return false;
        if (TERM_LOAN.equals(method)) return true;
        if (WC_METHODS.contains(method)) {
            Object key = TURNOVER.equals(method) ? methodParams.get("turnoverBasis") : methodParams.get("basis");
            return PROJECTION_Y1.equals(key);
        }
        if (BANK_CASH_FLOW.equals(method)) {
            if (Boolean.TRUE.equals(methodParams.get("projectionRequired"))) return true;
            for (String f : bankFormulas(methodParams)) {
                for (String id : FormulaEvaluator.analyse(f).identifiers()) {
                    if (id.startsWith(PROJECTION_PREFIX)) return true;
                }
            }
        }
        return false;
    }

    /** Every formula of a BANK_CASH_FLOW method: its steps' then its limit formula. */
    public static List<String> bankFormulas(Map<String, Object> methodParams) {
        List<String> out = new ArrayList<>();
        if (methodParams.get("steps") instanceof List<?> steps) {
            for (Object s : steps) {
                if (s instanceof Map<?, ?> m && m.get("formula") instanceof String f) out.add(f);
            }
        }
        if (methodParams.get("limitFormula") instanceof String f) out.add(f);
        return out;
    }

    // =========================================================================================== validation

    /**
     * Every problem with an ASSESSMENT_METHOD payload, or an empty list when it may be authored / signed /
     * computed on. Never throws.
     */
    public static List<String> problems(Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (payload == null || payload.isEmpty()) {
            out.add("the payload is empty — an ASSESSMENT_METHOD pack declares currency, selection and methods");
            return out;
        }
        Object ill = payload.get("illustrative");
        if (ill != null && !(ill instanceof Boolean)) out.add("illustrative must be true or false");

        Object ccy = payload.get("currency");
        if (!(ccy instanceof String c) || !c.matches("[A-Z]{3}") || !isIsoCurrency(c)) {
            out.add("currency must be an ISO 4217 code (every money parameter and amount band is stated in it)");
        }

        Set<String> extraLines = identifierList(payload.get("extraLines"), "extraLines", out);
        identifierList(payload.get("absentMeansZero"), "absentMeansZero", out);
        Set<String> lineNamespace = new LinkedHashSet<>(CanonicalChart.ALL_KEYS);
        lineNamespace.addAll(extraLines);

        Map<String, String> definitions = definitions(payload.get("definitions"), lineNamespace, out);

        Map<String, Map<String, Object>> methods = new LinkedHashMap<>();
        Object rawMethods = payload.get("methods");
        if (!(rawMethods instanceof Map<?, ?> mm) || mm.isEmpty()) {
            out.add("methods must be a non-empty object of method -> parameters");
        } else {
            for (var e : mm.entrySet()) {
                String key = String.valueOf(e.getKey());
                if (!METHODS.contains(key)) {
                    out.add("methods." + key + " is not a known method (known: " + HumanText.list(METHODS) + ")");
                    continue;
                }
                if (!(e.getValue() instanceof Map<?, ?> params)) {
                    out.add("methods." + key + " must be an object of parameters");
                    continue;
                }
                @SuppressWarnings("unchecked")
                Map<String, Object> p = (Map<String, Object>) params;
                methods.put(key, p);
            }
        }
        for (var e : methods.entrySet()) {
            methodProblems(e.getKey(), e.getValue(), lineNamespace, definitions, out);
        }
        boolean needsDefinitions = methods.keySet().stream().anyMatch(WC_METHODS::contains)
                || (methods.containsKey(VENDOR_DEALER)
                && methods.get(VENDOR_DEALER).get("programmeCapOfAnchorTurnover") != null);
        if (needsDefinitions) {
            for (String d : WC_DEFINITIONS) {
                if (!definitions.containsKey(d)) {
                    out.add("definitions." + d + " is required by the working-capital methods (a formula over "
                            + "spread lines, e.g. TCA = CURRENT_ASSETS)");
                }
            }
        }

        Object sel = payload.get("selection");
        if (!(sel instanceof List<?> rules) || rules.isEmpty()) {
            out.add("selection must be a non-empty list of rules (first match wins)");
        } else {
            Set<String> ids = new HashSet<>();
            int i = 0;
            for (Object o : rules) {
                String at = "selection[" + i++ + "]";
                if (!(o instanceof Map<?, ?> r)) {
                    out.add(at + " must be an object");
                    continue;
                }
                Object id = r.get("id");
                if (!(id instanceof String s) || s.isBlank()) {
                    out.add(at + ".id is required");
                } else if (!ids.add(s)) {
                    out.add(at + ".id '" + s + "' is declared twice");
                }
                Object method = r.get("method");
                if (!(method instanceof String m) || !METHODS.contains(m)) {
                    out.add(at + ".method must be one of " + HumanText.list(METHODS));
                } else if (!methods.containsKey(m)) {
                    out.add(at + ".method " + m + " has no parameters under methods." + m);
                }
                Object ft = r.get("facilityTypes");
                if (!(ft instanceof List<?> types) || types.isEmpty()
                        || types.stream().anyMatch(t -> !(t instanceof String s) || s.isBlank())) {
                    out.add(at + ".facilityTypes must be a non-empty list of facility types");
                }
                stringList(r.get("segments"), at + ".segments", out);
                stringList(r.get("sectors"), at + ".sectors", out);
                Double min = number(r.get("minAmount"), at + ".minAmount", out);
                Double max = number(r.get("maxAmount"), at + ".maxAmount", out);
                if (min != null && min < 0) out.add(at + ".minAmount must be 0 or more");
                if (max != null && max <= 0) out.add(at + ".maxAmount must be above 0");
                if (min != null && max != null && min >= max) {
                    out.add(at + ".minAmount must be below maxAmount (the band is [minAmount, maxAmount))");
                }
                Object basis = r.get("amountBasis");
                if (basis != null && !AMOUNT_BASES.contains(String.valueOf(basis))) {
                    out.add(at + ".amountBasis must be one of " + HumanText.list(AMOUNT_BASES));
                }
                requirePolicyRef(r.get("policyRef"), at, out);
            }
        }
        return out;
    }

    private static boolean isIsoCurrency(String c) {
        try {
            Currency.getInstance(c);
            return true;
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    private static void methodProblems(String m, Map<String, Object> p, Set<String> lines,
                                       Map<String, String> definitions, List<String> out) {
        String at = "methods." + m;
        requirePolicyRef(p.get("policyRef"), at, out);
        switch (m) {
            case TURNOVER -> {
                enumOf(p.get("turnoverBasis"), at + ".turnoverBasis", BASES, true, out);
                Double req = fraction(p.get("requirementOfTurnover"), at + ".requirementOfTurnover", true, false, true, out);
                Double mar = fraction(p.get("marginOfTurnover"), at + ".marginOfTurnover", true, true, false, out);
                if (req != null && mar != null && mar >= req) {
                    out.add(at + ".marginOfTurnover must be below requirementOfTurnover (the bank finances the difference)");
                }
                bool(p.get("deductActualNwc"), at + ".deductActualNwc", out);
            }
            case MPBF_I -> {
                enumOf(p.get("basis"), at + ".basis", BASES, true, out);
                fraction(p.get("marginOnWcg"), at + ".marginOnWcg", true, true, false, out);
                bool(p.get("capAtActualNwc"), at + ".capAtActualNwc", out);
            }
            case MPBF_II -> {
                enumOf(p.get("basis"), at + ".basis", BASES, true, out);
                fraction(p.get("marginOnCurrentAssets"), at + ".marginOnCurrentAssets", true, true, false, out);
                bool(p.get("capAtActualNwc"), at + ".capAtActualNwc", out);
            }
            case CASH_BUDGET -> {
                fraction(p.get("margin"), at + ".margin", true, true, false, out);
                positiveInt(p.get("minimumPeriods"), at + ".minimumPeriods", true, out);
            }
            case BANK_CASH_FLOW -> bankCashFlowProblems(at, p, lines, definitions, out);
            case PACKING_CREDIT -> {
                fraction(p.get("margin"), at + ".margin", true, true, false, out);
                positiveInt(p.get("maxCycleDays"), at + ".maxCycleDays", true, out);
            }
            case BILL_DISCOUNTING -> {
                fraction(p.get("margin"), at + ".margin", true, true, false, out);
                positiveInt(p.get("maxUsanceDays"), at + ".maxUsanceDays", true, out);
            }
            case VENDOR_DEALER -> {
                fraction(p.get("margin"), at + ".margin", true, true, false, out);
                positiveInt(p.get("maxCreditDays"), at + ".maxCreditDays", true, out);
                Double cap = number(p.get("perCounterpartyCap"), at + ".perCounterpartyCap", out);
                if (cap == null || cap <= 0) out.add(at + ".perCounterpartyCap must be an amount above 0 (pack currency)");
                fraction(p.get("programmeCapOfAnchorTurnover"), at + ".programmeCapOfAnchorTurnover", false, false, true, out);
            }
            case LC -> {
                fraction(p.get("cashMargin"), at + ".cashMargin", true, true, false, out);
                positiveInt(p.get("maxUsanceDays"), at + ".maxUsanceDays", true, out);
            }
            case BG -> {
                Map<String, Double> pct = typedFractions(p.get("bgPctByType"), at + ".bgPctByType", true, false, true, out);
                if (pct != null && pct.isEmpty()) out.add(at + ".bgPctByType must declare at least one guarantee type");
                typedFractions(p.get("cashMarginByType"), at + ".cashMarginByType", false, true, false, out);
            }
            case SBLC -> {
                fraction(p.get("interestCover"), at + ".interestCover", true, true, true, out);
                fraction(p.get("cashMargin"), at + ".cashMargin", true, true, false, out);
            }
            case TERM_LOAN -> termLoanProblems(at, p, out);
            default -> out.add(at + " is not a known method");
        }
    }

    private static void bankCashFlowProblems(String at, Map<String, Object> p, Set<String> lines,
                                             Map<String, String> definitions, List<String> out) {
        Set<String> names = new LinkedHashSet<>(lines);
        names.addAll(definitions.keySet());
        names.add(REQUESTED_AMOUNT);
        Object vars = p.get("variables");
        if (vars != null) {
            if (!(vars instanceof Map<?, ?> vm)) {
                out.add(at + ".variables must be an object of name -> number");
            } else {
                for (var e : vm.entrySet()) {
                    String k = String.valueOf(e.getKey());
                    if (!isIdentifier(k) || CanonicalChart.isCanonicalLine(k)) {
                        out.add(at + ".variables." + k + " must be an UPPER_SNAKE name that is not a spread line");
                    } else if (!(e.getValue() instanceof Number)) {
                        out.add(at + ".variables." + k + " must be a number");
                    } else {
                        names.add(k);
                    }
                }
            }
        }
        bool(p.get("projectionRequired"), at + ".projectionRequired", out);
        Object steps = p.get("steps");
        if (steps != null && !(steps instanceof List<?>)) {
            out.add(at + ".steps must be a list of {key, label, formula}");
        } else if (steps instanceof List<?> list) {
            int i = 0;
            for (Object o : list) {
                String s = at + ".steps[" + i++ + "]";
                if (!(o instanceof Map<?, ?> st)) {
                    out.add(s + " must be an object");
                    continue;
                }
                Object key = st.get("key");
                if (!(key instanceof String k) || !isIdentifier(k) || CanonicalChart.isCanonicalLine(k)
                        || definitions.containsKey(k)) {
                    out.add(s + ".key must be an UPPER_SNAKE name that is neither a spread line nor a definition");
                } else if (names.contains(k)) {
                    out.add(s + ".key " + k + " is declared twice");
                }
                if (!(st.get("label") instanceof String l) || l.isBlank()) out.add(s + ".label is required");
                formulaProblems(st.get("formula"), s + ".formula", names, true, out);
                if (key instanceof String k && isIdentifier(k)) names.add(k);
            }
        }
        formulaProblems(p.get("limitFormula"), at + ".limitFormula", names, true, out);
    }

    private static void termLoanProblems(String at, Map<String, Object> p, List<String> out) {
        formulaProblems(p.get("cfadsFormula"), at + ".cfadsFormula", null, false, out);
        formulaProblems(p.get("existingDebtServiceFormula"), at + ".existingDebtServiceFormula", null, false, out);
        for (String line : List.of("revenueLine", "ebitdaLine")) {
            Object v = p.get(line);
            if (v != null && !(v instanceof String s && isIdentifier(s))) {
                out.add(at + "." + line + " must name a projection line (UPPER_SNAKE)");
            }
        }
        Double min = number(p.get("minDscr"), at + ".minDscr", out);
        if (min == null || min <= 0) out.add(at + ".minDscr must be a ratio above 0 (e.g. 1.20)");
        Double avg = number(p.get("minAverageDscr"), at + ".minAverageDscr", out);
        if (avg == null || avg <= 0) out.add(at + ".minAverageDscr must be a ratio above 0 (e.g. 1.30)");
        enumOf(p.get("interestDuringMoratorium"), at + ".interestDuringMoratorium", MORATORIUM_INTEREST, true, out);
        Double mult = number(p.get("balloonDetectionMultiple"), at + ".balloonDetectionMultiple", out);
        if (mult == null || mult <= 1) {
            out.add(at + ".balloonDetectionMultiple must be above 1 (a final instalment this many times the "
                    + "average of the others is a balloon)");
        }
        fraction(p.get("maxDebtShareOfProjectCost"), at + ".maxDebtShareOfProjectCost", false, false, true, out);
        nonNegInt(p.get("maxMoratoriumAfterDccoMonths"), at + ".maxMoratoriumAfterDccoMonths", out);
        nonNegInt(p.get("maxDccoDeferralMonths"), at + ".maxDccoDeferralMonths", out);
        Object caps = p.get("productCaps");
        if (caps != null) {
            if (!(caps instanceof Map<?, ?> cm)) {
                out.add(at + ".productCaps must be an object of facility type -> caps");
            } else {
                for (var e : cm.entrySet()) {
                    String c = at + ".productCaps." + e.getKey();
                    if (!(e.getValue() instanceof Map<?, ?> cap) || cap.isEmpty()) {
                        out.add(c + " must declare at least one cap");
                        continue;
                    }
                    for (Object k : cap.keySet()) {
                        if (!List.of("maxTenorMonths", "maxMoratoriumMonths", "maxStepUp", "maxBalloonShare").contains(k)) {
                            out.add(c + "." + k + " is not a known cap (maxTenorMonths, maxMoratoriumMonths, "
                                    + "maxStepUp, maxBalloonShare)");
                        }
                    }
                    positiveInt(cap.get("maxTenorMonths"), c + ".maxTenorMonths", false, out);
                    nonNegInt(cap.get("maxMoratoriumMonths"), c + ".maxMoratoriumMonths", out);
                    fraction(cap.get("maxStepUp"), c + ".maxStepUp", false, true, true, out);
                    fraction(cap.get("maxBalloonShare"), c + ".maxBalloonShare", false, true, true, out);
                }
            }
        }
        Object stress = p.get("stressScenarios");
        if (stress != null) {
            if (!(stress instanceof List<?> list)) {
                out.add(at + ".stressScenarios must be a list");
            } else {
                Set<String> codes = new HashSet<>();
                int i = 0;
                for (Object o : list) {
                    String s = at + ".stressScenarios[" + i++ + "]";
                    if (!(o instanceof Map<?, ?> sc)) {
                        out.add(s + " must be an object");
                        continue;
                    }
                    if (!(sc.get("code") instanceof String code) || !isIdentifier(code)) {
                        out.add(s + ".code must be an UPPER_SNAKE code");
                    } else if (!codes.add(code)) {
                        out.add(s + ".code " + code + " is declared twice");
                    }
                    if (!(sc.get("label") instanceof String l) || l.isBlank()) out.add(s + ".label is required");
                    Double rev = bounded(sc.get("revenueShock"), s + ".revenueShock", -1, 1, out);
                    Double mar = bounded(sc.get("ebitdaMarginShock"), s + ".ebitdaMarginShock", -1, 1, out);
                    Double rate = bounded(sc.get("rateShock"), s + ".rateShock", -0.5, 0.5, out);
                    boolean any = (rev != null && rev != 0) || (mar != null && mar != 0) || (rate != null && rate != 0);
                    if (!any) out.add(s + " declares no shock (revenueShock, ebitdaMarginShock or rateShock)");
                }
            }
        }
    }

    private static Map<String, String> definitions(Object raw, Set<String> lines, List<String> out) {
        Map<String, String> defs = new LinkedHashMap<>();
        if (raw == null) return defs;
        if (!(raw instanceof Map<?, ?> m)) {
            out.add("definitions must be an object of name -> formula");
            return defs;
        }
        for (var e : m.entrySet()) {
            String k = String.valueOf(e.getKey());
            String at = "definitions." + k;
            if (!isIdentifier(k) || CanonicalChart.isCanonicalLine(k)) {
                out.add(at + " must be an UPPER_SNAKE name that is not a spread line");
                continue;
            }
            if (formulaProblems(e.getValue(), at, lines, true, out)) {
                defs.put(k, String.valueOf(e.getValue()));
            }
        }
        return defs;
    }

    /**
     * Problems with one formula. With {@code namespace} non-null every identifier must be in it, or be a
     * {@link #PROJECTION_PREFIX} name when {@code allowProjection}; with {@code namespace} null every
     * identifier merely has to be an UPPER_SNAKE name (a projection line, known only at run time).
     *
     * @return true when the formula is usable
     */
    private static boolean formulaProblems(Object raw, String at, Set<String> namespace, boolean allowProjection,
                                           List<String> out) {
        if (!(raw instanceof String f) || f.isBlank()) {
            out.add(at + " is required (a formula)");
            return false;
        }
        FormulaEvaluator.Analysis a = FormulaEvaluator.analyse(f);
        if (!a.ok()) {
            out.add(at + " does not parse: " + a.error());
            return false;
        }
        boolean ok = true;
        for (String id : a.identifiers()) {
            if (namespace == null) {
                if (!isIdentifier(id)) {
                    out.add(at + " names '" + id + "', which is not an UPPER_SNAKE line name");
                    ok = false;
                }
                continue;
            }
            if (namespace.contains(id)) continue;
            if (allowProjection && id.startsWith(PROJECTION_PREFIX) && isIdentifier(id.substring(PROJECTION_PREFIX.length()))) {
                continue;
            }
            out.add(at + " names '" + id + "', which is neither a spread line, a declared extra line, a definition, "
                    + "a variable, an earlier step nor a P1_ projection line — an unknown name would read as 0");
            ok = false;
        }
        return ok;
    }

    private static void requirePolicyRef(Object v, String at, List<String> out) {
        if (!(v instanceof String s) || s.isBlank()) {
            out.add(at + ".policyRef is required (the policy reference kept with every assessment for audit)");
        }
    }

    private static Set<String> identifierList(Object raw, String at, List<String> out) {
        Set<String> set = new LinkedHashSet<>();
        if (raw == null) return set;
        if (!(raw instanceof List<?> list)) {
            out.add(at + " must be a list of line names");
            return set;
        }
        for (Object o : list) {
            if (!(o instanceof String s) || !isIdentifier(s)) {
                out.add(at + " entry '" + o + "' is not an UPPER_SNAKE line name");
            } else {
                set.add(s);
            }
        }
        return set;
    }

    private static void stringList(Object raw, String at, List<String> out) {
        if (raw == null) return;
        if (!(raw instanceof List<?> list) || list.stream().anyMatch(t -> !(t instanceof String s) || s.isBlank())) {
            out.add(at + " must be a list of codes");
        }
    }

    private static Double number(Object raw, String at, List<String> out) {
        if (raw == null) return null;
        if (raw instanceof Number n && Double.isFinite(n.doubleValue())) return n.doubleValue();
        out.add(at + " must be a number");
        return null;
    }

    private static Double bounded(Object raw, String at, double lo, double hi, List<String> out) {
        Double v = number(raw, at, out);
        if (v != null && (v < lo || v > hi)) {
            out.add(at + " must be between " + lo + " and " + hi + " (a decimal: -0.10 = -10%)");
            return null;
        }
        return v;
    }

    /**
     * A decimal fraction. {@code zeroOk}: 0 is allowed; {@code oneOk}: 1 is allowed. Always within [0, 1].
     */
    private static Double fraction(Object raw, String at, boolean required, boolean zeroOk, boolean oneOk,
                                   List<String> out) {
        if (raw == null) {
            if (required) out.add(at + " is required (a decimal fraction, 0.25 = 25%)");
            return null;
        }
        Double v = number(raw, at, out);
        if (v == null) return null;
        boolean lowOk = zeroOk ? v >= 0 : v > 0;
        boolean highOk = oneOk ? v <= 1 : v < 1;
        if (!lowOk || !highOk) {
            out.add(at + " must be a decimal fraction " + (zeroOk ? "[0" : "(0") + ", 1" + (oneOk ? "]" : ")")
                    + " (0.25 = 25%), not " + v);
            return null;
        }
        return v;
    }

    private static Map<String, Double> typedFractions(Object raw, String at, boolean required, boolean zeroOk,
                                                      boolean oneOk, List<String> out) {
        if (raw == null) {
            if (required) out.add(at + " is required (guarantee type -> decimal fraction)");
            return null;
        }
        if (!(raw instanceof Map<?, ?> m)) {
            out.add(at + " must be an object of guarantee type -> decimal fraction");
            return null;
        }
        Map<String, Double> res = new LinkedHashMap<>();
        for (var e : m.entrySet()) {
            String k = String.valueOf(e.getKey());
            if (!BG_TYPES.contains(k)) {
                out.add(at + "." + k + " is not a guarantee type (" + HumanText.list(BG_TYPES) + ")");
                continue;
            }
            Double v = fraction(e.getValue(), at + "." + k, true, zeroOk, oneOk, out);
            if (v != null) res.put(k, v);
        }
        return res;
    }

    private static void positiveInt(Object raw, String at, boolean required, List<String> out) {
        if (raw == null) {
            if (required) out.add(at + " is required (a whole number above 0)");
            return;
        }
        if (!(raw instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue()) || n.doubleValue() < 1) {
            out.add(at + " must be a whole number above 0");
        }
    }

    private static void nonNegInt(Object raw, String at, List<String> out) {
        if (raw == null) return;
        if (!(raw instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue()) || n.doubleValue() < 0) {
            out.add(at + " must be a whole number, 0 or more");
        }
    }

    private static void bool(Object raw, String at, List<String> out) {
        if (raw != null && !(raw instanceof Boolean)) out.add(at + " must be true or false");
    }

    private static void enumOf(Object raw, String at, List<String> allowed, boolean required, List<String> out) {
        if (raw == null) {
            if (required) out.add(at + " is required (one of " + HumanText.list(allowed) + ")");
            return;
        }
        if (!allowed.contains(String.valueOf(raw))) out.add(at + " must be one of " + HumanText.list(allowed));
    }
}
