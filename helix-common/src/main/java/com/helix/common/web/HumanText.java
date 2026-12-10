package com.helix.common.web;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.TreeSet;

/**
 * Values written for a person to read, never a Java toString: a list is {@code RM, CREDIT_OFFICER} (not
 * {@code [RM, CREDIT_OFFICER]}), a map is {@code Sanctioned 100, Utilised 50} (not
 * {@code {sanctioned=100, utilised=50}}), and a variable name is a label ({@code counterpartyName} →
 * {@code Counterparty name}). For an upstream's failure use {@link UpstreamErrors}; this class only turns
 * values the service already holds into sentence text.
 */
public final class HumanText {

    private HumanText() {
    }

    /** {@code "A, B, C"} in the collection's own order; an empty or null collection is {@code "none"}. */
    public static String list(Collection<?> items) {
        if (items == null || items.isEmpty()) return "none";
        List<String> parts = new ArrayList<>(items.size());
        for (Object o : items) parts.add(o instanceof Map<?, ?> m ? "(" + pairs(m) + ")" : value(o));
        return String.join(", ", parts);
    }

    /** {@link #list} in natural (alphabetical) order — for an unordered set of codes or roles. */
    public static String sorted(Collection<?> items) {
        if (items == null || items.isEmpty()) return "none";
        TreeSet<String> s = new TreeSet<>();
        for (Object o : items) s.add(value(o));
        return String.join(", ", s);
    }

    /** {@code "Sanctioned 100, Utilised 50"}: each key humanised and followed by its value; empty is {@code "none"}. */
    public static String pairs(Map<?, ?> map) {
        if (map == null || map.isEmpty()) return "none";
        List<String> parts = new ArrayList<>(map.size());
        for (Map.Entry<?, ?> e : map.entrySet()) {
            Object v = e.getValue();
            String text = v instanceof Map<?, ?> m ? "(" + pairs(m) + ")" : value(v);
            parts.add(label(String.valueOf(e.getKey())) + " " + text);
        }
        return String.join(", ", parts);
    }

    /**
     * One value as text: a collection or array joined with {@code ", "}, a map as {@link #pairs}, null as
     * {@code "—"}, anything else its {@code String.valueOf}.
     */
    public static String value(Object v) {
        if (v == null) return "—";
        if (v instanceof Collection<?> c) return list(c);
        if (v instanceof Map<?, ?> m) return pairs(m);
        if (v instanceof Object[] a) return list(java.util.Arrays.asList(a));
        return String.valueOf(v);
    }

    /** {@code counterpartyName} / {@code risk_grade} → {@code Counterparty name} / {@code Risk grade}. */
    public static String label(String key) {
        return UpstreamErrors.humanKey(key);
    }

    /** {@code "Label: value"} lines, one per entry, in the map's order (no trailing newline). */
    public static String lines(Map<String, ?> vars) {
        if (vars == null || vars.isEmpty()) return "";
        List<String> out = new ArrayList<>(vars.size());
        for (Map.Entry<String, ?> e : vars.entrySet()) out.add(label(e.getKey()) + ": " + value(e.getValue()));
        return String.join("\n", out);
    }
}
