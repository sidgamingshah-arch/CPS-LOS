package com.helix.common.formula;

import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;

/**
 * A tiny, safe arithmetic evaluator for configurable financial formulas —
 * {@code "REVENUE - COGS"}, {@code "INVENTORY / COGS * 365"},
 * {@code "(EBITDA - CAPEX) / DEBT_SERVICE"}. Supports {@code + - * /}, parentheses,
 * unary minus, decimal literals, and variable references (a canonical line / driver
 * key resolved from the supplied map; an unknown or null reference is 0). Division
 * by ~0 yields 0 rather than NaN/Infinity, matching the platform's {@code safeDiv}
 * convention. No identifiers beyond the variable map are reachable — this is NOT a
 * general expression language, so it can be driven by maker-checker config safely.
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

    private FormulaEvaluator() { }

    public static double eval(String expr, Map<String, Double> vars) {
        if (expr == null || expr.isBlank()) return 0.0;
        return new Parser(expr, vars).parse();
    }

    /** Convenience: evaluate and round to 3 dp (the platform ratio convention). */
    public static double evalRounded(String expr, Map<String, Double> vars) {
        double v = eval(expr, vars);
        if (Double.isNaN(v) || Double.isInfinite(v)) return 0.0;
        return Math.round(v * 1000.0) / 1000.0;
    }

    /**
     * The outcome of a parse-only check. {@code error} is null when the formula is
     * structurally sound; {@code identifiers} are the distinct variable references it
     * makes, in first-appearance order and unmodifiable (empty when the formula failed to
     * parse mid-way or references nothing but literals).
     */
    public record Analysis(String error, Set<String> identifiers) {

        public boolean ok() {
            return error == null;
        }
    }

    /**
     * Parses {@code expr} WITHOUT committing to any variable values and reports what the
     * authoring gate needs: the first structural error (unbalanced parentheses, an
     * unexpected trailing token, an empty formula, a malformed number) and the set of
     * identifiers referenced. Purely additive — it walks the same grammar as {@link #eval},
     * so a formula that analyses cleanly is one {@code eval} accepts, and {@code eval}'s own
     * behaviour is untouched.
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

        // expr := term (('+'|'-') term)*
        private double expr() {
            double v = term();
            while (true) {
                skipWs();
                if (peek() == '+') { pos++; v += term(); }
                else if (peek() == '-') { pos++; v -= term(); }
                else break;
            }
            return v;
        }

        // term := factor (('*'|'/') factor)*
        private double term() {
            double v = factor();
            while (true) {
                skipWs();
                char c = peek();
                if (c == '*') { pos++; v *= factor(); }
                else if (c == '/') {
                    pos++;
                    double d = factor();
                    v = Math.abs(d) < 1e-9 ? 0.0 : v / d;   // safe division
                } else break;
            }
            return v;
        }

        // factor := '-' factor | '(' expr ')' | number | identifier
        private double factor() {
            if (++depth > maxDepth) {
                depth--;
                throw new IllegalArgumentException("nests deeper than " + maxDepth + " levels: " + s);
            }
            try {
                return factorBody();
            } finally {
                depth--;
            }
        }

        private double factorBody() {
            skipWs();
            char c = peek();
            if (c == '-') { pos++; return -factor(); }
            if (c == '+') { pos++; return factor(); }
            if (c == '(') {
                pos++;
                double v = expr();
                skipWs();
                if (peek() != ')') throw new IllegalArgumentException("Missing ')' in formula: " + s);
                pos++;
                return v;
            }
            if (Character.isDigit(c) || c == '.') return number();
            if (Character.isLetter(c) || c == '_') return identifier();
            throw new IllegalArgumentException("Unexpected '" + c + "' in formula: " + s);
        }

        private double number() {
            int start = pos;
            while (pos < s.length() && (Character.isDigit(s.charAt(pos)) || s.charAt(pos) == '.')) pos++;
            return Double.parseDouble(s.substring(start, pos));
        }

        private double identifier() {
            int start = pos;
            while (pos < s.length()
                    && (Character.isLetterOrDigit(s.charAt(pos)) || s.charAt(pos) == '_')) {
                pos++;
            }
            String id = s.substring(start, pos);
            if (collect != null) collect.add(id);
            Double v = vars.get(id);
            return v == null ? 0.0 : v;
        }

        private char peek() { return pos < s.length() ? s.charAt(pos) : '\0'; }

        private void skipWs() {
            while (pos < s.length() && Character.isWhitespace(s.charAt(pos))) pos++;
        }
    }
}
