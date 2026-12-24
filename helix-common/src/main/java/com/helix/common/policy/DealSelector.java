package com.helix.common.policy;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The ONE first-match selector over a deal's configuration dimensions (Theme K): which DOA_MATRIX level, which
 * WORKFLOW_DEFINITION stage, which DOC_TEMPLATE_MASTER variant, which ELIGIBILITY_POLICY and which
 * AUTO_DECISION_POLICY scheme applies to a deal. A pure function of the selector and the deal's facts: no I/O,
 * no clock.
 *
 * <h2>Keys (every one optional; an absent key matches every deal)</h2>
 * <pre>
 *   jurisdictions | jurisdiction        list or one string, case-insensitive
 *   segments      | segment             list or one string
 *   facilityTypes | facilityType | facility_types | facility_type    list or one string
 *   schemes       | scheme              list or one string
 *   sectors       | sector              list or one string
 *   minAmount | min_amount_band         inclusive lower bound on the deal amount
 *   maxAmount | max_amount_band         inclusive upper bound on the deal amount
 *   amountCurrency | amount_currency    the currency the bounds are in (ISO 4217)
 *   orgUnits      | orgUnit             (U2a) list or one org unit code: the deal's branch or an ancestor of it
 *   orgLevels     | orgLevel            (U2a) qualifies orgUnits: the matching unit is at one of these levels
 * </pre>
 * The two org keys are NOT in {@link #keys()} (so every existing message and rule text that lists the keys is
 * unchanged): they are {@link #orgKeys()}, and the default {@link #problems} / {@link #closedProblems} REFUSE them, as
 * "not evaluated on this path". Only a caller whose evaluator reads the deal's placement ({@link Facts#org()}) opts in
 * through the {@code orgEvaluated} overloads. A deal with no placement read, or a placement NOT_STATED, matches no org
 * key; nothing defaults a deal to a unit, and nothing reads a code's spelling (an ancestor is a parent link).
 *
 * <h2>Conservative matching</h2>
 * <ul>
 *   <li>A key that is present needs the fact: a deal with no segment never matches a selector naming segments.</li>
 *   <li>{@code facilityTypes} matches only when EVERY facility type of the deal is in the list — a mixed deal is
 *       never placed in a product-specific band because one of its facilities is.</li>
 *   <li>An amount bound with {@code amountCurrency} matches only a deal amount stated in that currency: nothing is
 *       converted here. Without {@code amountCurrency} the bound is in whatever currency the caller's amount is in
 *       (a DOA_MATRIX level: the matrix currency, as its {@code max_amount} already is).</li>
 * </ul>
 * {@link #problems} is the authoring check every validator that accepts a selector runs. (A DOA_MATRIX level keeps its
 * own {@code min_amount} / {@code max_amount} tier bounds; the band keys here are spelled differently on purpose.)
 */
public final class DealSelector {

    private DealSelector() {
    }

    /** The facts a selector is matched on. Any of them may be null / empty (then a key naming it never matches). */
    public record Facts(String jurisdiction, String segment, Collection<String> facilityTypes, String scheme,
                        String sector, Double amount, String currency, com.helix.common.org.OrgPlacement org) {

        public static Facts of(String jurisdiction, String segment, Collection<String> facilityTypes, String scheme,
                               String sector, Double amount, String currency) {
            return new Facts(jurisdiction, segment, facilityTypes == null ? List.of() : facilityTypes, scheme,
                    sector, amount, currency, null);
        }

        /** A copy carrying the deal's org placement (U2a); null means "the placement was not read". */
        public Facts withOrg(com.helix.common.org.OrgPlacement placement) {
            return new Facts(jurisdiction, segment, facilityTypes, scheme, sector, amount, currency, placement);
        }
    }

    /** The list-valued dimensions: canonical key → accepted spellings. */
    private static final Map<String, List<String>> LIST_KEYS = Map.of(
            "jurisdictions", List.of("jurisdictions", "jurisdiction"),
            "segments", List.of("segments", "segment"),
            "facilityTypes", List.of("facilityTypes", "facilityType", "facility_types", "facility_type"),
            "schemes", List.of("schemes", "scheme"),
            "sectors", List.of("sectors", "sector"));
    private static final List<String> MIN_KEYS = List.of("minAmount", "min_amount_band");
    private static final List<String> MAX_KEYS = List.of("maxAmount", "max_amount_band");
    private static final List<String> CCY_KEYS = List.of("amountCurrency", "amount_currency");

    /** U2a: the org dimensions, insertion-ordered and kept OUT of {@link #keys()} (see the class javadoc). */
    private static final Map<String, List<String>> ORG_KEYS = orgKeyTable();

    private static Map<String, List<String>> orgKeyTable() {
        Map<String, List<String>> m = new java.util.LinkedHashMap<>();
        m.put("orgUnits", List.of("orgUnits", "orgUnit"));
        m.put("orgLevels", List.of("orgLevels", "orgLevel"));
        return java.util.Collections.unmodifiableMap(m);
    }

    /** The org selector keys (U2a), every spelling, in a fixed order; never part of {@link #keys()}. */
    public static Set<String> orgKeys() {
        Set<String> out = new LinkedHashSet<>();
        ORG_KEYS.values().forEach(out::addAll);
        return out;
    }

    /** True when the selector names any org key (U2a): its evaluator must read the deal's placement. */
    public static boolean declaresOrg(Map<String, Object> selector) {
        if (selector == null) return false;
        for (String k : orgKeys()) if (selector.containsKey(k)) return true;
        return false;
    }

    /** Every key a selector may carry (a validator that owns the whole map refuses others). */
    public static Set<String> keys() {
        Set<String> out = new LinkedHashSet<>();
        LIST_KEYS.values().forEach(out::addAll);
        out.addAll(MIN_KEYS);
        out.addAll(MAX_KEYS);
        out.addAll(CCY_KEYS);
        return out;
    }

    /**
     * The accepted spellings of one list dimension ({@code jurisdictions}, {@code segments}, {@code facilityTypes},
     * {@code schemes}, {@code sectors}), or an empty list for any other name — so a caller that must refuse a whole
     * dimension names every spelling of it from here, never from a second copy.
     */
    public static List<String> spellings(String canonical) {
        List<String> s = LIST_KEYS.get(canonical);
        if (s != null) return s;
        return ORG_KEYS.getOrDefault(canonical, List.of());
    }

    /**
     * The selector's inclusive upper bound on the deal amount ({@code maxAmount} / {@code max_amount_band}, read
     * exactly as {@link #matches} reads it), or null when it declares none.
     */
    public static Double maxAmountBound(Map<String, Object> selector) {
        return selector == null ? null : number(selector, MAX_KEYS);
    }

    /** The currency the selector's amount bounds are stated in ({@code amountCurrency}), or null when unstated. */
    public static String amountBoundCurrency(Map<String, Object> selector) {
        return selector == null ? null : text(selector, CCY_KEYS);
    }

    /** True when the map carries at least one selector key (absent everywhere = the legacy behaviour). */
    public static boolean declaresAny(Map<String, Object> selector) {
        if (selector == null) return false;
        for (String k : keys()) if (selector.containsKey(k)) return true;
        return declaresOrg(selector);
    }

    /** Whether the deal's facts fall inside the selector. A null or empty selector matches every deal. */
    public static boolean matches(Map<String, Object> selector, Facts facts) {
        return mismatch(selector, facts) == null;
    }

    /** Why the deal falls outside the selector (the first key that does not hold), or null when it matches. */
    public static String mismatch(Map<String, Object> selector, Facts facts) {
        if (selector == null || selector.isEmpty()) return null;
        Facts f = facts == null ? Facts.of(null, null, null, null, null, null, null) : facts;
        String why;
        if ((why = single(selector, "jurisdictions", f.jurisdiction())) != null) return why;
        if ((why = single(selector, "segments", f.segment())) != null) return why;
        if ((why = single(selector, "schemes", f.scheme())) != null) return why;
        if ((why = single(selector, "sectors", f.sector())) != null) return why;
        List<String> types = values(selector, "facilityTypes");
        if (types != null) {
            Collection<String> deal = f.facilityTypes() == null ? List.of() : f.facilityTypes();
            if (deal.isEmpty()) return "facilityTypes: the deal states no facility type";
            for (String t : deal) {
                if (t == null || !containsIgnoreCase(types, t)) {
                    return "facilityTypes: " + t + " is not one of " + String.join(", ", types);
                }
            }
        }
        Double min = number(selector, MIN_KEYS);
        Double max = number(selector, MAX_KEYS);
        if (min != null || max != null) {
            String ccy = text(selector, CCY_KEYS);
            if (f.amount() == null) return "amount band: the deal states no amount";
            if (ccy != null && (f.currency() == null || !ccy.equalsIgnoreCase(f.currency()))) {
                return "amount band: the band is in " + ccy + ", the deal amount is in "
                        + (f.currency() == null ? "no stated currency" : f.currency()) + " (nothing is converted)";
            }
            if (min != null && f.amount() < min) return "amount band: " + f.amount() + " is below " + min;
            if (max != null && f.amount() > max) return "amount band: " + f.amount() + " is above " + max;
        }
        return orgMismatch(selector, f.org());
    }

    /** U2a: the org keys, checked LAST so an existing selector's first failing reason is unchanged. */
    private static String orgMismatch(Map<String, Object> selector, com.helix.common.org.OrgPlacement org) {
        List<String> units = orgValues(selector, "orgUnits");
        List<String> levels = orgValues(selector, "orgLevels");
        if (units == null && levels == null) return null;
        if (units == null) return "orgLevels: names no unit, so it matches no deal";
        if (org == null) return "orgUnits: the deal's placement was not read";
        if (!org.placed()) {
            return com.helix.common.org.OrgPlacement.NO_BRANCH.equals(org.reason())
                    ? "orgUnits: the deal states no branch"
                    : "orgUnits: the deal's placement is not stated (" + org.reason() + ")";
        }
        for (com.helix.common.org.OrgPlacement.Unit u : org.chain()) {
            if (!containsIgnoreCase(units, u.code())) continue;
            if (levels == null || containsIgnoreCase(levels, u.level())) return null;
        }
        return "orgUnits: branch " + org.branchCode() + " is not under " + String.join(", ", units)
                + (levels == null ? "" : " at level " + String.join(", ", levels));
    }

    /** The values of an org dimension (any spelling, merged), or null when the selector names none. */
    private static List<String> orgValues(Map<String, Object> sel, String canonical) {
        List<String> out = null;
        for (String k : ORG_KEYS.get(canonical)) {
            if (!sel.containsKey(k)) continue;
            if (out == null) out = new ArrayList<>();
            Object v = sel.get(k);
            if (v instanceof Collection<?> c) {
                for (Object o : c) if (o != null) out.add(String.valueOf(o).trim());
            } else if (v != null) {
                out.add(String.valueOf(v).trim());
            }
        }
        return out;
    }

    /**
     * {@link #problems} for a selector that is the WHOLE map (a workflow stage's or a template variant's {@code when}):
     * also refuses a key that is not a selector key (a typo would otherwise read as "no constraint" and match every
     * deal) and an empty map. Absent ({@code raw == null}) is no problem: no constraint, as before.
     */
    public static List<String> closedProblems(Object raw, String path) {
        return closedProblems(raw, path, false);
    }

    /**
     * {@link #closedProblems(Object, String)} for a path whose evaluator reads the deal's placement when
     * {@code orgEvaluated} (U2a): the org keys are then checked for shape; otherwise each is refused as not evaluated.
     */
    public static List<String> closedProblems(Object raw, String path, boolean orgEvaluated) {
        List<String> out = problems(raw, path, orgEvaluated);
        if (raw instanceof Map<?, ?> m) {
            if (m.isEmpty()) out.add(path + " names no selector key (remove it, or name one of " + keys() + ")");
            Set<String> known = keys();
            Set<String> org = orgKeys();
            for (Object k : m.keySet()) {
                if (org.contains(String.valueOf(k))) continue;   // reported by problems(), either way
                if (!known.contains(String.valueOf(k))) {
                    out.add(path + "." + k + " is not a selector key (one of " + known + ")");
                }
            }
        }
        return out;
    }

    /** Authoring problems of a selector at {@code path} (empty when it is well-formed). */
    public static List<String> problems(Object raw, String path) {
        return problems(raw, path, false);
    }

    /**
     * {@link #problems(Object, String)}; with {@code orgEvaluated} the org keys are checked for shape (a unit code or a
     * list of them, a level code or a list of them, and never {@code orgLevels} alone), otherwise each org key present
     * is refused: the path's evaluator does not read the deal's placement (U2a).
     */
    public static List<String> problems(Object raw, String path, boolean orgEvaluated) {
        List<String> out = new ArrayList<>();
        if (raw == null) return out;
        if (!(raw instanceof Map<?, ?> m)) {
            out.add(path + " must be an object");
            return out;
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> sel = (Map<String, Object>) m;
        for (Map.Entry<String, List<String>> e : LIST_KEYS.entrySet()) {
            for (String k : e.getValue()) {
                if (!sel.containsKey(k)) continue;
                Object v = sel.get(k);
                if (v instanceof String s) {
                    if (s.isBlank()) out.add(path + "." + k + " must not be blank");
                } else if (v instanceof List<?> l) {
                    if (l.isEmpty()) out.add(path + "." + k + " must name at least one value");
                    for (Object o : l) {
                        if (!(o instanceof String s) || s.isBlank()) {
                            out.add(path + "." + k + " must list non-blank strings");
                            break;
                        }
                    }
                } else {
                    out.add(path + "." + k + " must be a string or a list of strings");
                }
            }
        }
        Double min = null, max = null;
        for (String k : MIN_KEYS) if (sel.containsKey(k)) min = numberOrProblem(sel.get(k), path + "." + k, out);
        for (String k : MAX_KEYS) if (sel.containsKey(k)) max = numberOrProblem(sel.get(k), path + "." + k, out);
        if (min != null && max != null && min > max) out.add(path + ": minAmount " + min + " is above maxAmount " + max);
        for (String k : CCY_KEYS) {
            if (!sel.containsKey(k)) continue;
            Object v = sel.get(k);
            if (!(v instanceof String s) || !s.matches("[A-Z]{3}")) {
                out.add(path + "." + k + " must be a 3-letter ISO 4217 currency code");
            }
        }
        orgProblems(sel, path, orgEvaluated, out);
        return out;
    }

    private static void orgProblems(Map<String, Object> sel, String path, boolean orgEvaluated, List<String> out) {
        if (!declaresOrg(sel)) return;
        if (!orgEvaluated) {
            for (String k : orgKeys()) {
                if (sel.containsKey(k)) {
                    out.add(path + "." + k + " is not evaluated on this path: it needs the deal's placement");
                }
            }
            return;
        }
        boolean anyUnit = false;
        boolean anyLevel = false;
        for (Map.Entry<String, List<String>> e : ORG_KEYS.entrySet()) {
            boolean unitKey = "orgUnits".equals(e.getKey());
            java.util.regex.Pattern shape = unitKey ? com.helix.common.org.OrgStructurePolicy.UNIT_CODE
                    : com.helix.common.org.OrgStructurePolicy.LEVEL_CODE;
            String what = unitKey ? "an org unit code (1-32 capitals, digits, '_' or '-')"
                    : "an org level code (2-20 capitals, digits or '_')";
            for (String k : e.getValue()) {
                if (!sel.containsKey(k)) continue;
                if (unitKey) anyUnit = true; else anyLevel = true;
                Object v = sel.get(k);
                List<?> vals = v instanceof List<?> l ? l : (v instanceof String ? List.of(v) : null);
                if (vals == null) {
                    out.add(path + "." + k + " must be a string or a list of strings");
                } else if (vals.isEmpty()) {
                    out.add(path + "." + k + " must name at least one value");
                } else {
                    for (Object o : vals) {
                        if (!(o instanceof String s) || !shape.matcher(s).matches()) {
                            out.add(path + "." + k + " must list " + what + "s, got " + HumanTextShim.value(o));
                            break;
                        }
                    }
                }
            }
        }
        if (anyLevel && !anyUnit) {
            out.add(path + ": orgLevels names no unit — on its own it would match every placed deal; name the units"
                    + " with orgUnits");
        }
    }

    /** A value as people read it, without a dependency on the web layer. */
    private static final class HumanTextShim {
        static String value(Object o) {
            return o == null ? "nothing" : o instanceof String s ? "'" + s + "'" : String.valueOf(o);
        }
    }

    // ------------------------------------------------------------------ internals

    private static String single(Map<String, Object> sel, String canonical, String fact) {
        List<String> allowed = values(sel, canonical);
        if (allowed == null) return null;
        if (fact == null || fact.isBlank()) return canonical + ": the deal states none";
        return containsIgnoreCase(allowed, fact) ? null
                : canonical + ": " + fact + " is not one of " + String.join(", ", allowed);
    }

    /** The values of a list dimension (any accepted spelling, merged), or null when the selector names none. */
    static List<String> values(Map<String, Object> sel, String canonical) {
        List<String> out = null;
        for (String k : LIST_KEYS.get(canonical)) {
            if (!sel.containsKey(k)) continue;
            if (out == null) out = new ArrayList<>();
            Object v = sel.get(k);
            if (v instanceof Collection<?> c) {
                for (Object o : c) if (o != null) out.add(String.valueOf(o).trim());
            } else if (v != null) {
                out.add(String.valueOf(v).trim());
            }
        }
        return out;
    }

    private static boolean containsIgnoreCase(Collection<String> list, String v) {
        String needle = v.trim().toUpperCase(Locale.ROOT);
        for (String s : list) if (s != null && s.trim().toUpperCase(Locale.ROOT).equals(needle)) return true;
        return false;
    }

    private static Double number(Map<String, Object> sel, List<String> keys) {
        for (String k : keys) {
            Object v = sel.get(k);
            if (v instanceof Number n) return n.doubleValue();
            if (v instanceof String s) {
                try {
                    return Double.parseDouble(s.trim());
                } catch (NumberFormatException ignored) {
                    // an unparseable bound is refused at authoring; at runtime it bounds nothing
                }
            }
        }
        return null;
    }

    private static String text(Map<String, Object> sel, List<String> keys) {
        for (String k : keys) {
            Object v = sel.get(k);
            if (v != null && !String.valueOf(v).isBlank()) return String.valueOf(v).trim();
        }
        return null;
    }

    private static Double numberOrProblem(Object v, String path, List<String> out) {
        if (v instanceof Number n && Double.isFinite(n.doubleValue()) && n.doubleValue() >= 0) return n.doubleValue();
        out.add(path + " must be a non-negative number");
        return null;
    }
}
