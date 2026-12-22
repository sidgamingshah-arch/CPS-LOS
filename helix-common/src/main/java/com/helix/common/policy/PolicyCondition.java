package com.helix.common.policy;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * One governed test of ONE fact against a stated value — the condition shape shared by
 * ELIGIBILITY_POLICY and AUTO_DECISION_POLICY rules (BDB lane A).
 *
 * <pre>{ "fact": "requestedAmount", "op": "LTE", "value": 5000000 }
 * { "fact": "facilityType",    "op": "IN",  "values": ["TERM_LOAN", "WORKING_CAPITAL"] }
 * { "fact": "kycVerified",     "op": "TRUE" }</pre>
 *
 * <p>Deliberately NOT a formula: each condition names exactly one fact from a closed vocabulary,
 * so a decision can always say which fact failed and what its value was. A fact that is absent
 * is {@link Status#NOT_EVALUATED} — never read as 0 / false (the formula engine's "unknown = 0"
 * convention is exactly wrong for a decision).</p>
 */
public final class PolicyCondition {

    public enum Status { PASS, FAIL, NOT_EVALUATED }

    public static final Set<String> NUMERIC_OPS = Set.of("GT", "GTE", "LT", "LTE");
    public static final Set<String> OPS = Set.of("GT", "GTE", "LT", "LTE", "EQ", "NE", "IN", "NOT_IN", "TRUE", "FALSE");

    /** A fact's declared kind: what ops it admits. */
    public enum Kind { NUMBER, TEXT, BOOLEAN }

    private PolicyCondition() {
    }

    /** The outcome of one condition: its status, the fact's value as read (null when absent) and a sentence. */
    public record Outcome(Status status, Object actual, String detail) {
        public Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("status", status.name());
            m.put("actual", actual);
            m.put("detail", detail);
            return m;
        }
    }

    /**
     * Authoring problems of one condition against a closed fact vocabulary (empty = valid).
     * {@code path} prefixes each message.
     */
    public static List<String> problems(Object raw, String path, Map<String, Kind> vocabulary) {
        List<String> out = new ArrayList<>();
        if (!(raw instanceof Map<?, ?> c)) {
            out.add(path + " must be an object {fact, op, value|values}");
            return out;
        }
        String fact = c.get("fact") == null ? "" : String.valueOf(c.get("fact")).trim();
        String op = c.get("op") == null ? "" : String.valueOf(c.get("op")).trim().toUpperCase(Locale.ROOT);
        if (fact.isEmpty()) {
            out.add(path + ".fact is required");
            return out;
        }
        Kind kind = vocabulary.get(fact);
        if (kind == null) {
            out.add(path + ".fact '" + fact + "' is not a governed fact (allowed: "
                    + String.join(", ", new java.util.TreeSet<>(vocabulary.keySet())) + ")");
            return out;
        }
        if (!OPS.contains(op)) {
            out.add(path + ".op '" + op + "' is not one of " + String.join(", ", new java.util.TreeSet<>(OPS)));
            return out;
        }
        switch (kind) {
            case NUMBER -> {
                if (!NUMERIC_OPS.contains(op) && !op.equals("EQ") && !op.equals("NE")) {
                    out.add(path + ": a number fact takes GT / GTE / LT / LTE / EQ / NE, not " + op);
                } else if (number(c.get("value")) == null) {
                    out.add(path + ".value must be a number");
                }
            }
            case TEXT -> {
                if (op.equals("IN") || op.equals("NOT_IN")) {
                    if (!(c.get("values") instanceof Collection<?> vals) || vals.isEmpty()) {
                        out.add(path + ".values must be a non-empty list for " + op);
                    }
                } else if (op.equals("EQ") || op.equals("NE")) {
                    if (c.get("value") == null || String.valueOf(c.get("value")).isBlank()) {
                        out.add(path + ".value is required for " + op);
                    }
                } else {
                    out.add(path + ": a text fact takes EQ / NE / IN / NOT_IN, not " + op);
                }
            }
            case BOOLEAN -> {
                if (!op.equals("TRUE") && !op.equals("FALSE")) {
                    out.add(path + ": a yes / no fact takes TRUE / FALSE, not " + op);
                }
            }
        }
        return out;
    }

    /** Evaluates one (valid) condition against the facts. An absent fact is NOT_EVALUATED. */
    public static Outcome evaluate(Map<?, ?> c, Map<String, ?> facts) {
        String fact = String.valueOf(c.get("fact")).trim();
        String op = String.valueOf(c.get("op")).trim().toUpperCase(Locale.ROOT);
        Object actual = facts == null ? null : facts.get(fact);
        if (actual == null || (actual instanceof String s && s.isBlank())) {
            return new Outcome(Status.NOT_EVALUATED, null, fact + " is not stated");
        }
        boolean holds;
        String expected;
        switch (op) {
            case "GT", "GTE", "LT", "LTE", "EQ", "NE" -> {
                Double a = number(actual);
                Double b = number(c.get("value"));
                if (a != null && b != null) {
                    int cmp = Double.compare(a, b);
                    holds = switch (op) {
                        case "GT" -> cmp > 0;
                        case "GTE" -> cmp >= 0;
                        case "LT" -> cmp < 0;
                        case "LTE" -> cmp <= 0;
                        case "EQ" -> Math.abs(a - b) <= 1e-9;
                        default -> Math.abs(a - b) > 1e-9;
                    };
                } else if (op.equals("EQ") || op.equals("NE")) {
                    boolean eq = text(actual).equals(text(c.get("value")));
                    holds = op.equals("EQ") == eq;
                } else {
                    return new Outcome(Status.NOT_EVALUATED, actual, fact + " is not a number");
                }
                expected = symbol(op) + " " + plain(c.get("value"));
            }
            case "IN", "NOT_IN" -> {
                Collection<?> vals = c.get("values") instanceof Collection<?> v ? v : List.of();
                boolean in = vals.stream().anyMatch(v -> text(v).equals(text(actual)));
                holds = op.equals("IN") == in;
                expected = (op.equals("IN") ? "one of " : "none of ")
                        + String.join(", ", vals.stream().map(PolicyCondition::plain).toList());
            }
            case "TRUE", "FALSE" -> {
                Boolean b = bool(actual);
                if (b == null) return new Outcome(Status.NOT_EVALUATED, actual, fact + " is not a yes / no value");
                holds = op.equals("TRUE") == b;
                expected = op.equals("TRUE") ? "yes" : "no";
            }
            default -> {
                return new Outcome(Status.NOT_EVALUATED, actual, "unknown op " + op);
            }
        }
        String detail = fact + " is " + plain(actual) + " (required: " + expected + ")";
        return new Outcome(holds ? Status.PASS : Status.FAIL, actual, detail);
    }

    static Double number(Object v) {
        if (v instanceof Number n) {
            double d = n.doubleValue();
            return Double.isFinite(d) ? d : null;
        }
        if (v == null) return null;
        try {
            double d = Double.parseDouble(String.valueOf(v).trim());
            return Double.isFinite(d) ? d : null;
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static Boolean bool(Object v) {
        if (v instanceof Boolean b) return b;
        String s = String.valueOf(v).trim().toLowerCase(Locale.ROOT);
        if (s.equals("true")) return true;
        if (s.equals("false")) return false;
        return null;
    }

    private static String text(Object v) {
        return v == null ? "" : String.valueOf(v).trim().toUpperCase(Locale.ROOT);
    }

    private static String plain(Object v) {
        if (v instanceof Double d && d == Math.rint(d) && Math.abs(d) < 1e15) return String.valueOf(d.longValue());
        return String.valueOf(v);
    }

    private static String symbol(String op) {
        return switch (op) {
            case "GT" -> ">";
            case "GTE" -> "≥";
            case "LT" -> "<";
            case "LTE" -> "≤";
            case "EQ" -> "=";
            default -> "≠";
        };
    }
}
