package com.helix.common.formula;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * A tiny, safe arithmetic evaluator for configurable financial formulas —
 * {@code "REVENUE - COGS"}, {@code "INVENTORY / COGS * 365"},
 * {@code "(EBITDA - CAPEX) / DEBT_SERVICE"}, {@code "MIN(MPBF_METHOD_I, MPBF_METHOD_II)"},
 * {@code "IF(DEBT_SERVICE > 0, CFO / DEBT_SERVICE, 0)"}. Division by ~0 yields 0 rather than
 * NaN/Infinity, matching the platform's {@code safeDiv} convention — and {@link #evalRoundedFigure}
 * reports whether a published figure RESTS on that convention, which is the authored-ratio
 * counterpart of {@code StandardRatios.undefinedKeys}: without it a formula's {@code 0.0} says
 * "genuinely zero" and "does not exist on this chart" indistinguishably, and for a ratio those are
 * opposite statements about a credit. No identifiers beyond the
 * variable map and the closed function set below are reachable — this is NOT a general
 * expression language, so it can be driven by maker-checker config safely.
 *
 * <h2>Grammar</h2>
 * <pre>
 *   formula        := comparison
 *   comparison     := additive ( ('&lt;' | '&lt;=' | '&gt;' | '&gt;=' | '=' | '==' | '!=' | '&lt;&gt;') additive )?
 *   additive       := multiplicative ( ('+' | '-') multiplicative )*
 *   multiplicative := unary ( ('*' | '/') unary )*
 *   unary          := ('-' | '+') unary | power
 *   power          := primary ( '^' unary )?
 *   primary        := '(' formula ')' | number | function '(' args ')' | identifier
 *   args           := formula (',' formula)*
 *   function       := MIN | MAX | ABS | ROUND | IF          (case-insensitive)
 * </pre>
 * An identifier is a canonical line / driver key resolved from the supplied map; an unknown or
 * null reference is 0. Precedence, lowest first: comparison, {@code + -}, {@code * /}, unary
 * sign, {@code ^} (right-associative, so {@code 2^3^2 = 2^(3^2)} and {@code -2^2 = -(2^2)}).
 * A comparison is NON-associative — {@code A < B < C} is rejected rather than silently
 * parsed as {@code (A < B) < C}; parenthesise if that is genuinely what you mean.
 *
 * <h2>Function semantics</h2>
 * <ul>
 *   <li>{@code MIN(a, b, …)} / {@code MAX(a, b, …)} — 2 to {@value #MAX_ARGS} arguments.</li>
 *   <li>{@code ABS(x)} — exactly 1.</li>
 *   <li>{@code ROUND(x)} / {@code ROUND(x, dp)} — half-up to {@code dp} (default 0) decimal
 *       places, clamped to 0..{@value #MAX_ROUND_DP}, using the SAME rounding the platform's
 *       {@link #evalRounded} applies ({@code Math.round}, ties toward +∞).</li>
 *   <li>{@code IF(cond, a, b)} — {@code cond} is true when it is non-zero (a comparison yields
 *       exactly 1 or 0). IF does NOT short-circuit: both branches are evaluated, which is safe
 *       here (no side effects, and division is already safe) and is what lets
 *       {@link #analyse(String)} report the identifiers of BOTH branches.</li>
 *   <li>{@code ^} and every function return 0 rather than NaN/Infinity when the result is not
 *       finite (e.g. {@code (-8) ^ 0.5}), consistently with {@code safeDiv}.</li>
 * </ul>
 * Comparisons use an epsilon of {@value #EPS} so {@code ==} on computed doubles is usable:
 * {@code a == b} is {@code |a-b| <= EPS}, and {@code <} / {@code >} are strict outside it.
 *
 * <h2>Deliberately absent (this is not a spreadsheet)</h2>
 * No cell / range / cross-sheet references (no {@code A1}, {@code $B$2}, {@code SUM(A1:A10)}),
 * no array formulas, no Excel error values ({@code #DIV/0!} would contradict {@code safeDiv}),
 * no text values or string functions, no lookup / indirection ({@code VLOOKUP}, {@code INDEX},
 * {@code OFFSET}, {@code INDIRECT} — an indirect reference would make a formula's identifier set
 * undecidable at authoring time, which is precisely what {@link #analyse(String)} exists to
 * decide), no volatile functions ({@code TODAY}, {@code RAND}), and no boolean {@code AND} /
 * {@code OR} / {@code NOT} operators. The function set is closed on purpose: it is reachable
 * from maker-checker config, so every addition has to be safe, total and side-effect free.
 *
 * <p>Because an unknown reference resolves to 0 at RUNTIME (a deliberate, conservative
 * convention: a spread never explodes because one line is absent for a period), a
 * typo'd key would otherwise produce a silently wrong deterministic figure. That is
 * what {@link #analyse(String)} exists for: a parse-only pass that reports structural
 * errors and the set of identifiers a formula references, so the AUTHORING gate
 * (maker-checker on the template master) can reject the typo before it is ever
 * evaluated. Authoring-time validation, not runtime leniency, is the safety net.
 */
public final class FormulaEvaluator {

    /**
     * Nesting cap applied to {@link #analyse(String)} only — a hostile config payload
     * ("((((((…") must not exhaust the stack of the service that validates it. Evaluation
     * is unbounded exactly as before (no existing caller's behaviour changes).
     */
    private static final int MAX_ANALYSE_DEPTH = 64;

    /** Upper bound on a variadic function's argument count (bounds a hostile payload too). */
    public static final int MAX_ARGS = 8;

    /** {@code ROUND}'s decimal-place argument is clamped to 0..this. */
    public static final int MAX_ROUND_DP = 9;

    /** Tolerance used by {@code safeDiv}, the comparison operators and {@code IF}'s truthiness. */
    private static final double EPS = 1e-9;

    /** Beyond this magnitude {@code ROUND} is a no-op — a double has no fractional part left. */
    private static final double ROUND_LIMIT = 9.0e15;

    private static final double[] POW10 = {
            1d, 10d, 100d, 1_000d, 10_000d, 100_000d,
            1_000_000d, 10_000_000d, 100_000_000d, 1_000_000_000d};

    /** The closed function set, in the order the error messages list it. */
    private enum Func {
        ABS(1, 1, "ABS(x)"),
        IF(3, 3, "IF(cond, a, b)"),
        MAX(2, MAX_ARGS, "MAX(a, b, …)"),
        MIN(2, MAX_ARGS, "MIN(a, b, …)"),
        ROUND(1, 2, "ROUND(x[, dp])");

        final int minArgs;
        final int maxArgs;
        final String signature;

        Func(int minArgs, int maxArgs, String signature) {
            this.minArgs = minArgs;
            this.maxArgs = maxArgs;
            this.signature = signature;
        }

        String arity() {
            return minArgs == maxArgs
                    ? "exactly " + minArgs + (minArgs == 1 ? " argument" : " arguments")
                    : minArgs + " to " + maxArgs + " arguments";
        }
    }

    /**
     * Supported function names, uppercase, alphabetical — safe to show an author. Derived from
     * {@link Func} so the catalogue an error message quotes can never drift from the grammar.
     */
    public static final List<String> FUNCTION_NAMES =
            java.util.Arrays.stream(Func.values()).map(Enum::name).toList();

    /** Supported function signatures, alphabetical — safe to show an author. */
    public static final List<String> FUNCTION_SIGNATURES =
            java.util.Arrays.stream(Func.values()).map(f -> f.signature).toList();

    private FormulaEvaluator() { }

    /**
     * The signature of the function {@code name} refers to (case-insensitively), or null when it
     * is not a function. Lets an authoring gate say "that is a function, call it as {@code IF(cond,
     * a, b)}" instead of listing the chart back at the author, without duplicating the catalogue.
     */
    public static String functionSignature(String name) {
        if (name == null) return null;
        Func f = func(name);
        return f == null ? null : f.signature;
    }

    private static Func func(String name) {
        try {
            return Func.valueOf(name.toUpperCase(Locale.ROOT));
        } catch (IllegalArgumentException notAFunction) {
            return null;
        }
    }

    public static double eval(String expr, Map<String, Double> vars) {
        if (expr == null || expr.isBlank()) return 0.0;
        return new Parser(expr, vars).parse();
    }

    /** Convenience: evaluate and round to 3 dp (the platform ratio convention). */
    public static double evalRounded(String expr, Map<String, Double> vars) {
        return evalRoundedFigure(expr, vars).value();
    }

    /**
     * An evaluated formula's 3-dp figure, plus whether that figure is a FALLBACK the evaluator
     * substituted for a result that does not exist on this chart rather than the formula's own
     * arithmetic.
     *
     * @param value     exactly what {@link #evalRounded} returns — byte-identical, always.
     * @param undefined true when the value rests on a substitution: a division whose denominator
     *                  is ~0, a non-finite {@code ^} or {@code ROUND} argument, an overflow to
     *                  infinity, or an empty formula. {@code false} means the figure is the
     *                  formula's arithmetic over figures that are all present.
     */
    public record Figure(double value, boolean undefined) { }

    /**
     * {@link #evalRounded}'s figure together with the undefined-vs-zero answer for it — the
     * authored-ratio counterpart of {@link com.helix.common.taxonomy.StandardRatios#undefinedKeys}.
     *
     * <h2>Why a standard ratio's answer cannot cover an authored one</h2>
     * <p>{@code StandardRatios} can answer by NAME because it owns which figure is each standard
     * ratio's denominator. An authored {@code FINANCIAL_TEMPLATE} ratio's denominator is an
     * arbitrary authored expression — {@code "PROMOTER_NET_WORTH / TOTAL_DEBT"},
     * {@code "BOOK_DEBTORS / REVENUE * 365"} — so there is no name to look it up under, and a
     * consumer that parsed the formula to find the denominator would become a second owner of a
     * deterministic figure's definition, which is exactly what {@code undefinedKeys} exists to
     * prevent. The evaluator is the only thing that knows, and it knows by OBSERVING what it
     * actually substituted on this run. So the fact is reported from here.</p>
     *
     * <h2>What counts, and the one case that deliberately does not</h2>
     * <p>Every substitution this class makes in place of a result that does not exist is counted:
     * the {@code safeDiv} convention on a ~0 denominator, {@link Parser#finite} on a non-finite
     * {@code ^}, {@code ROUND} of a non-finite argument, and an overflow to infinity.</p>
     *
     * <p>NOT counted: a substitution inside the branch of an {@code IF} that was not taken.
     * {@code IF} does not short-circuit (both branches are evaluated, which is what lets
     * {@link #analyse} report the identifiers of both), so the canonical "author has handled the
     * undefined case" formula — {@code IF(DEBT_SERVICE > 0, CFO / DEBT_SERVICE, 0)} — performs a
     * fallback division on precisely the charts where its author arranged for the result to be the
     * literal {@code 0} instead. Counting that would report the ONE formula shape that gets this
     * right as the undefined one. The untaken branch's substitutions are discounted, so what is
     * reported is whether a substitution reached the published value. A substitution in the
     * CONDITION still counts: which branch was chosen then rests on a figure that does not exist.</p>
     *
     * <p>This method adds no behaviour to {@link #eval} — the arithmetic, the fallbacks and the
     * published figures are untouched, so no existing deterministic figure moves because it
     * exists. It only lets a caller tell a fallback from a figure.</p>
     */
    public static Figure evalRoundedFigure(String expr, Map<String, Double> vars) {
        // An empty formula is not a zero: eval's documented 0.0 for one is itself a fallback.
        if (expr == null || expr.isBlank()) return new Figure(0.0, true);
        Parser p = new Parser(expr, vars);
        double v = p.parse();
        if (!Double.isFinite(v)) return new Figure(0.0, true);
        return new Figure(Math.round(v * 1000.0) / 1000.0, p.fallbacks > 0);
    }

    /**
     * The outcome of a parse-only check. {@code error} is null when the formula is
     * structurally sound; {@code identifiers} are the distinct variable references it
     * makes, in first-appearance order and unmodifiable (empty when the formula failed to
     * parse mid-way or references nothing but literals). Function names are NOT identifiers.
     */
    public record Analysis(String error, Set<String> identifiers) {

        public boolean ok() {
            return error == null;
        }
    }

    /**
     * Parses {@code expr} WITHOUT committing to any variable values and reports what the
     * authoring gate needs: the first structural error (unbalanced parentheses, an
     * unexpected trailing token, an empty formula, a malformed number, an unknown function, a
     * wrong argument count, a chained comparison) and the set of identifiers referenced.
     * Purely additive — it walks the same grammar as {@link #eval}, so a formula that analyses
     * cleanly is one {@code eval} accepts, and {@code eval}'s own behaviour is untouched.
     * <p>One deliberate asymmetry: analysis additionally rejects nesting deeper than
     * {@link #MAX_ANALYSE_DEPTH} (a stack guard on untrusted config payloads), which
     * {@code eval} does not enforce. Nothing in the platform's formulas comes close, but it
     * means {@code identifiers()} is only complete when {@link Analysis#ok()} — a caller
     * building a dependency graph from it MUST check that first.
     */
    public static Analysis analyse(String expr) {
        if (expr == null || expr.isBlank()) {
            return new Analysis("formula is empty", Set.of());
        }
        Set<String> ids = new LinkedHashSet<>();
        try {
            new Parser(expr, Map.of(), ids, MAX_ANALYSE_DEPTH).parse();
            return new Analysis(null, java.util.Collections.unmodifiableSet(ids));
        } catch (NumberFormatException e) {
            return new Analysis("contains a malformed number literal: " + expr,
                    java.util.Collections.unmodifiableSet(ids));
        } catch (IllegalArgumentException e) {
            // Never return a null error for a formula that failed to parse — ok() would then
            // report success over an incomplete identifier set.
            return new Analysis(e.getMessage() == null ? "cannot be parsed: " + expr : e.getMessage(),
                    java.util.Collections.unmodifiableSet(ids));
        } catch (RuntimeException e) {
            // Defensive: never let a malformed payload escape as a 500 from the caller.
            return new Analysis("cannot be parsed (" + e.getClass().getSimpleName() + ")",
                    java.util.Collections.unmodifiableSet(ids));
        }
    }

    private static final class Parser {
        private final String s;
        private final Map<String, Double> vars;
        /** Non-null only in parse-only (analyse) mode — collects every identifier seen. */
        private final Set<String> collect;
        private final int maxDepth;
        private int depth;
        private int pos;
        /**
         * How many times this parse substituted a fallback for a result that does not exist — the
         * input to {@link #evalRoundedFigure}'s {@code undefined}. A COUNT rather than a flag so
         * that {@code IF}'s untaken branch can be discounted by subtraction; see {@link #apply}.
         * Incremented only where a value is substituted, never where one is computed, so a parse
         * that ends at zero is one whose figure is arithmetic over figures that are all present.
         */
        private int fallbacks;

        Parser(String s, Map<String, Double> vars) {
            this(s, vars, null, Integer.MAX_VALUE);
        }

        Parser(String s, Map<String, Double> vars, Set<String> collect, int maxDepth) {
            this.s = s;
            this.vars = vars;
            this.collect = collect;
            this.maxDepth = maxDepth;
        }

        double parse() {
            double v = expr();
            skipWs();
            if (pos < s.length()) {
                throw new IllegalArgumentException("Unexpected '" + s.charAt(pos) + "' in formula: " + s);
            }
            return v;
        }

        // expr := comparison
        private double expr() {
            return comparison();
        }

        /**
         * comparison := additive (relop additive)? — NON-associative. A second relational
         * operator is rejected rather than folded into {@code (a<b)<c}, which is the classic
         * source of a silently wrong condition.
         */
        private double comparison() {
            double left = additive();
            skipWs();
            String op = relOp();
            if (op == null) return left;
            pos += op.length();
            double right = additive();
            skipWs();
            String chained = relOp();
            if (chained != null) {
                throw new IllegalArgumentException("chains comparison operators ('" + op + "' then '"
                        + chained + "') — parenthesise the first comparison if that is intended: " + s);
            }
            return compare(left, op, right) ? 1.0 : 0.0;
        }

        /** The relational operator at the cursor, WITHOUT consuming it, or null. */
        private String relOp() {
            char c = peek();
            char n = pos + 1 < s.length() ? s.charAt(pos + 1) : '\0';
            return switch (c) {
                case '<' -> n == '=' ? "<=" : (n == '>' ? "<>" : "<");
                case '>' -> n == '=' ? ">=" : ">";
                case '=' -> n == '=' ? "==" : "=";
                case '!' -> n == '=' ? "!=" : null;
                default -> null;
            };
        }

        private boolean compare(double a, String op, double b) {
            boolean eq = Math.abs(a - b) <= EPS;
            return switch (op) {
                case "<" -> !eq && a < b;
                case "<=" -> eq || a < b;
                case ">" -> !eq && a > b;
                case ">=" -> eq || a > b;
                case "=", "==" -> eq;
                default -> !eq;      // "!=" / "<>"
            };
        }

        // additive := multiplicative (('+'|'-') multiplicative)*
        private double additive() {
            double v = multiplicative();
            while (true) {
                skipWs();
                if (peek() == '+') { pos++; v += multiplicative(); }
                else if (peek() == '-') { pos++; v -= multiplicative(); }
                else break;
            }
            return v;
        }

        // multiplicative := unary (('*'|'/') unary)*
        private double multiplicative() {
            double v = unary();
            while (true) {
                skipWs();
                char c = peek();
                if (c == '*') { pos++; v *= unary(); }
                else if (c == '/') {
                    pos++;
                    double d = unary();
                    // Safe division — and the substitution is RECORDED, because a 0.0 published
                    // here means "this quotient does not exist on this chart", which is not what
                    // the same 0.0 means when it is a real quotient. Same figure as before.
                    if (Math.abs(d) < EPS) { fallbacks++; v = 0.0; }
                    else v = v / d;
                } else break;
            }
            return v;
        }

        /**
         * unary := ('-'|'+') unary | power. The depth guard lives here: every operand of every
         * nesting level passes through exactly once, as it did through {@code factor()} before.
         */
        private double unary() {
            if (++depth > maxDepth) {
                depth--;
                throw new IllegalArgumentException("nests deeper than " + maxDepth + " levels: " + s);
            }
            try {
                skipWs();
                char c = peek();
                if (c == '-') { pos++; return -unary(); }
                if (c == '+') { pos++; return unary(); }
                return power();
            } finally {
                depth--;
            }
        }

        // power := primary ('^' unary)? — right-associative, binds tighter than unary sign.
        private double power() {
            double base = primary();
            skipWs();
            if (peek() != '^') return base;
            pos++;
            double exponent = unary();
            return finite(Math.pow(base, exponent));
        }

        // primary := '(' expr ')' | number | function '(' args ')' | identifier
        private double primary() {
            skipWs();
            char c = peek();
            if (c == '(') {
                pos++;
                double v = expr();
                skipWs();
                if (peek() != ')') throw new IllegalArgumentException("Missing ')' in formula: " + s);
                pos++;
                return v;
            }
            if (Character.isDigit(c) || c == '.') return number();
            if (Character.isLetter(c) || c == '_') return nameRef();
            throw new IllegalArgumentException("Unexpected '" + c + "' in formula: " + s);
        }

        private double number() {
            int start = pos;
            while (pos < s.length() && (Character.isDigit(s.charAt(pos)) || s.charAt(pos) == '.')) pos++;
            return Double.parseDouble(s.substring(start, pos));
        }

        /**
         * A name is a FUNCTION CALL when the next non-blank character is {@code '('}, and a
         * variable reference otherwise. {@code NAME(} was a hard parse error before the function
         * set existed, so this branch can only ever accept formulas that used to be rejected —
         * every previously-valid formula still takes the variable path, unchanged.
         */
        private double nameRef() {
            int start = pos;
            while (pos < s.length()
                    && (Character.isLetterOrDigit(s.charAt(pos)) || s.charAt(pos) == '_')) {
                pos++;
            }
            String id = s.substring(start, pos);
            int afterName = pos;
            skipWs();
            if (peek() == '(') {
                Func f = func(id);
                if (f == null) {
                    throw new IllegalArgumentException("calls unknown function '" + id + "' — the "
                            + "supported set is " + String.join(", ", FUNCTION_SIGNATURES)
                            + " (a line reference must not be followed by '('): " + s);
                }
                pos++;   // consume '('
                List<Integer> argFallbacks = new ArrayList<>(4);
                List<Double> args = arguments(f, id, argFallbacks);
                return apply(f, args, argFallbacks);
            }
            pos = afterName;   // trailing blanks belong to the caller, exactly as before
            if (collect != null) collect.add(id);
            Double v = vars.get(id);
            return v == null ? 0.0 : v;
        }

        /**
         * Reads {@code arg (',' arg)* ')'} — the opening paren is already consumed.
         *
         * <p>{@code argFallbacks} is filled in step with {@code args}: entry {@code i} is how many
         * fallbacks argument {@code i}'s own subexpression substituted, so {@link #apply} can
         * discount an argument whose value does not reach the result. Nested calls each compute
         * their deltas against the counter as it stood on entry, so the accounting composes.</p>
         */
        private List<Double> arguments(Func f, String name, List<Integer> argFallbacks) {
            List<Double> args = new ArrayList<>(4);
            skipWs();
            if (peek() == ')') {
                pos++;
            } else {
                while (true) {
                    int before = fallbacks;
                    args.add(expr());
                    argFallbacks.add(fallbacks - before);
                    if (args.size() > f.maxArgs) throw arity(f, name, args.size());
                    skipWs();
                    char c = peek();
                    if (c == ',') { pos++; continue; }
                    if (c == ')') { pos++; break; }
                    throw new IllegalArgumentException("expects ',' or ')' after argument "
                            + args.size() + " of " + name + "(…) in formula: " + s);
                }
            }
            if (args.size() < f.minArgs || args.size() > f.maxArgs) throw arity(f, name, args.size());
            return args;
        }

        private IllegalArgumentException arity(Func f, String name, int got) {
            return new IllegalArgumentException("calls " + f.signature + " with " + got
                    + " argument" + (got == 1 ? "" : "s") + " — " + f.name() + " takes " + f.arity()
                    + ": " + s);
        }

        /**
         * Applies the function. {@code argFallbacks} is consulted for {@code IF} alone: every other
         * function's arguments all bear on its result (MIN/MAX compare all of them, so a
         * fallback 0 that wins as the minimum is exactly the case that must stay reported), while
         * IF returns ONE branch and evaluated the other only because it does not short-circuit.
         * Discounting the untaken branch is what keeps {@code IF(DEBT_SERVICE > 0, CFO /
         * DEBT_SERVICE, 0)} — the formula of an author who HAS handled the undefined case — from
         * being reported as the undefined one. The condition's own fallbacks are left standing.
         */
        private double apply(Func f, List<Double> a, List<Integer> argFallbacks) {
            return switch (f) {
                case ABS -> Math.abs(a.get(0));
                case IF -> {
                    boolean cond = Math.abs(a.get(0)) > EPS;
                    fallbacks -= argFallbacks.get(cond ? 2 : 1);
                    yield cond ? a.get(1) : a.get(2);
                }
                case MAX -> {
                    double m = a.get(0);
                    for (int i = 1; i < a.size(); i++) m = Math.max(m, a.get(i));
                    yield m;
                }
                case MIN -> {
                    double m = a.get(0);
                    for (int i = 1; i < a.size(); i++) m = Math.min(m, a.get(i));
                    yield m;
                }
                case ROUND -> round(a.get(0), a.size() > 1 ? a.get(1) : 0.0);
            };
        }

        /** Half-up rounding to a clamped decimal-place count; a no-op where it cannot matter. */
        private double round(double x, double dpRaw) {
            if (!Double.isFinite(x)) { fallbacks++; return 0.0; }
            long asked = Double.isFinite(dpRaw) ? Math.round(dpRaw) : 0L;
            int dp = (int) Math.max(0, Math.min(MAX_ROUND_DP, asked));
            double scale = POW10[dp];
            double scaled = x * scale;
            if (!Double.isFinite(scaled) || Math.abs(scaled) >= ROUND_LIMIT) return x;
            return Math.round(scaled) / scale;
        }

        /** The {@code safeDiv} convention applied to a non-finite result — recorded, as above. */
        private double finite(double v) {
            if (Double.isFinite(v)) return v;
            fallbacks++;
            return 0.0;
        }

        private char peek() { return pos < s.length() ? s.charAt(pos) : '\0'; }

        private void skipWs() {
            while (pos < s.length() && Character.isWhitespace(s.charAt(pos))) pos++;
        }
    }
}
