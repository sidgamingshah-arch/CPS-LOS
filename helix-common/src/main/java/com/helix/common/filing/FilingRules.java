package com.helix.common.filing;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * U4 lane a: the helpers the two charge filing schemas share ({@link FilingEndpointPolicy},
 * {@link ChargeFilingRulePolicy}): the closed vocabularies and the plain-value readers.
 */
public final class FilingRules {

    private FilingRules() {
    }

    /** The central registry of security interests, and the companies registry (for a company chargor). */
    public static final List<String> REGISTRY_KINDS = List.of("SECURITY_INTEREST_REGISTRY", "COMPANIES_REGISTRY");

    /**
     * The filing kinds that are BUILT: a creation filing only. A modification or a satisfaction filing is refused
     * {@code FILING_KIND_NOT_BUILT} until it has its own suite (as {@code ServicingPolicy.BUILT_TYPES} gates the
     * servicing amendment types).
     */
    public static final Set<String> BUILT_KINDS = Set.of("CREATION");

    /** Every filing kind a record may NAME; only {@link #BUILT_KINDS} are accepted. */
    public static final List<String> KNOWN_KINDS = List.of("CREATION", "MODIFICATION", "SATISFACTION");

    /** A jurisdiction profile's code, as {@code DeploymentDefaults} reads one ({@code IN-RBI}). */
    public static final Pattern JURISDICTION = Pattern.compile("[A-Z]{2}-[A-Z0-9]+");

    /** A whole number given as a JSON integer (never a string, never a fraction), or null. */
    static Integer intOf(Object o) {
        if (o instanceof Integer i) return i;
        if (o instanceof Long l && l >= Integer.MIN_VALUE && l <= Integer.MAX_VALUE) return l.intValue();
        if (o instanceof Number n) {
            double d = n.doubleValue();
            if (d == Math.rint(d) && !Double.isInfinite(d) && Math.abs(d) <= Integer.MAX_VALUE) return (int) d;
        }
        return null;
    }

    static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).strip();
        return s.isEmpty() ? null : s;
    }

    static void range(List<String> out, Object value, String key, int min, int max) {
        Integer v = intOf(value);
        if (v == null || v < min || v > max) out.add(key + " is required: a whole number from " + min + " to " + max);
    }

    static void kind(List<String> out, String key, Object value) {
        String s = value == null ? "" : String.valueOf(value);
        if (!KNOWN_KINDS.contains(s)) {
            out.add(key + " '" + s + "' is not one of " + com.helix.common.web.HumanText.list(KNOWN_KINDS));
        } else if (!BUILT_KINDS.contains(s)) {
            out.add("FILING_KIND_NOT_BUILT: a " + s + " filing is not built yet; only "
                    + com.helix.common.web.HumanText.sorted(BUILT_KINDS) + " is accepted");
        }
    }

    /**
     * A non-empty list of plain codes, no duplicates, each matching {@code pattern}; the parsed list, or null when
     * the value is not such a list (the problems are added).
     */
    static List<String> codes(List<String> out, String key, Object value, Pattern pattern, String what) {
        if (!(value instanceof Collection<?> c) || c.isEmpty()) {
            out.add(key + " is required: a non-empty list of " + what);
            return null;
        }
        Set<String> seen = new LinkedHashSet<>();
        boolean ok = true;
        for (Object x : c) {
            String s = x == null ? "" : String.valueOf(x);
            if (!(x instanceof String) || !pattern.matcher(s).matches()) {
                out.add(key + " entry '" + s + "' is not " + what);
                ok = false;
            } else if (!seen.add(s)) {
                out.add(key + " entry '" + s + "' is listed twice");
                ok = false;
            }
        }
        return ok ? new ArrayList<>(seen) : null;
    }

    static boolean isLoopback(String host) {
        if (host.equals("localhost") || host.equals("::1") || host.equals("[::1]")) return true;
        String[] o = host.split("\\.", -1);
        if (o.length != 4 || !o[0].equals("127")) return false;
        for (String part : o) {
            if (part.isEmpty() || part.length() > 3 || !part.chars().allMatch(Character::isDigit)
                    || Integer.parseInt(part) > 255) return false;
        }
        return true;
    }
}
