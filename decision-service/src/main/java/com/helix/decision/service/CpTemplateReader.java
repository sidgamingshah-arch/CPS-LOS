package com.helix.decision.service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Reads a {@code CP_MASTER} payload into the conditions it declares — <b>as declared</b>.
 *
 * <h2>The defect this class is the fix for</h2>
 * The CP register used to be seeded by a loop that read {@code code}, {@code title},
 * {@code description} and {@code mandatory} off each item and then HARDCODED the rest:
 * {@code editable = true}, {@code populateMode = NOT_APPLICABLE}, {@code targetDays = null}. Those
 * are not fields nobody declared — config-service's authoring gate parses all three off the same
 * items and tallies them into the summary a maker and a checker both read. So ONE GOVERNED RECORD
 * HAD TWO ANSWERS: the authoring screen counted axes the consumer discarded, and the control the
 * configuration exists to impose — mandatory must not be removable, non-editable must not be
 * amendable — did not exist for a single shipped record. The consumer was the liar, not the schema.
 * Everything this class does is read the declared value and apply the DOCUMENTED default only where
 * the template declares nothing.
 *
 * <h2>The contract (shared with config-service's {@code CpConfigValidator} by test, not by code)</h2>
 * config-service is upstream of every consumer and cannot depend on a downstream module, so the
 * grammar below is duplicated deliberately rather than shared. The duplication is held honest by
 * {@code scripts/e2e_cp_config.py}, which asserts the authoring summary's per-axis tallies and
 * resolved screen tree field-for-field against the register this reader actually seeds from the
 * same record. A tally nobody reconciles against the consumer is decoration; a shared constant
 * nobody exercises on both sides is the same decoration with a longer import list.
 *
 * <ul>
 *   <li>FLAT {@code {"items":[…]}} → one implicit screen / section, both keyed {@link #DEFAULT_KEY}.</li>
 *   <li>STRUCTURED {@code {"screens":[{key,title,counterpartyTypes,sections:[{key,title,
 *       counterpartyTypes,items:[…]}]}]}} — a screen may also carry {@code items} directly,
 *       INCLUDING alongside its own {@code sections}; they are read after the sections, under
 *       {@link #DEFAULT_KEY}, and scoped by the screen.</li>
 *   <li>BOTH shapes in one payload are additive: the flat remainder is appended under
 *       {@link #DEFAULT_KEY}, so a half-migrated record keeps seeding what has not moved yet.</li>
 *   <li>One condition CODE may be declared more than once only where the declarations' effective
 *       counterparty scopes cannot intersect — one code worded differently for an SME and for a
 *       large corporate. A later declaration whose scope CAN reach a deal an earlier one reaches is
 *       dropped (first declaration wins), because the register keys on code.</li>
 *   <li>{@code mandatory} default true · {@code editable} default {@link #DEFAULT_EDITABLE} ·
 *       {@code populateMode} default {@link #DEFAULT_POPULATE_MODE} (boolean {@code prePopulate} is
 *       the accepted shorthand) · {@code targetDays} default null.</li>
 * </ul>
 *
 * <h2>Unparseable input is skipped, never guessed</h2>
 * This reader runs behind config-service's authoring gate, which refuses a duplicate code, a blank
 * title, a negative target and a contradicted pre-populate toggle at maker-submit AND at
 * checker-approve. It still has to be total, because a record authored before that gate existed can
 * be ACTIVE today. Its rule is to DROP what it cannot read rather than substitute something: an item
 * with no code or no title is not seeded, a target it cannot parse is left null. A condition that
 * silently appears with invented wording is worse on a drawdown gate than one that is visibly
 * missing from a register the gate fails closed on.
 */
public final class CpTemplateReader {

    /** Implicit screen and section key for a flat template, and for a screen with no sections. */
    public static final String DEFAULT_KEY = "DEFAULT";

    /** An undeclared {@code editable} axis does not restrict amendment. Mirrors config-service. */
    public static final boolean DEFAULT_EDITABLE = true;

    /** An undeclared pre-populate toggle is no pre-population. Mirrors config-service. */
    public static final String DEFAULT_POPULATE_MODE = "NOT_APPLICABLE";

    /** The closed set of populate modes; anything else in a legacy payload falls back to the default. */
    public static final Set<String> POPULATE_MODES =
            Set.of("PRE_POPULATED", "ON_REQUEST", "NOT_APPLICABLE");

    private CpTemplateReader() { }

    /**
     * One declared condition. {@code counterpartyTypes} is the EFFECTIVE scope (screen narrowed by
     * section); empty means every counterparty type, which is what a flat template means.
     */
    public record Item(String screenKey, String sectionKey, List<String> counterpartyTypes,
                       String code, String title, String description, boolean mandatory,
                       boolean editable, String populateMode, Integer targetDays) {

        /** True when this condition applies to the given counterparty type (unscoped applies to all). */
        public boolean appliesTo(String counterpartyType) {
            if (counterpartyTypes == null || counterpartyTypes.isEmpty()) return true;
            if (counterpartyType == null || counterpartyType.isBlank()) return false;
            return counterpartyTypes.contains(counterpartyType.trim().toUpperCase(Locale.ROOT));
        }
    }

    /** Every condition a payload declares, in declaration order, before any counterparty narrowing. */
    public static List<Item> read(Map<String, Object> payload) {
        List<Item> out = new ArrayList<>();
        if (payload == null) return out;
        // Every accepted declaration of every code, with the effective counterparty scope it was
        // accepted under. NOT a flat set of codes: a template-global "first declaration wins" drops
        // the second declaration BEFORE any counterparty narrowing, so one code worded for SMEs
        // under an SME-scoped screen and for large corporates under a LARGE_CORPORATE-scoped screen
        // seeded NOTHING at all for a large-corporate deal — the surviving declaration was the one
        // that does not apply to it. config-service's authoring gate scopes the same test the same
        // way; the two had to move together or the record would have two answers again.
        Map<String, List<List<String>>> codeScopes = new LinkedHashMap<>();

        if (payload.get("screens") instanceof List<?> screens) {
            for (Object o : screens) {
                if (!(o instanceof Map<?, ?> raw)) continue;
                Map<String, Object> screen = asMap(raw);
                String screenKey = keyOf(screen.get("key"), DEFAULT_KEY);
                List<String> screenTypes = types(screen.get("counterpartyTypes"));
                if (screen.get("sections") instanceof List<?> sections) {
                    for (Object so : sections) {
                        if (!(so instanceof Map<?, ?> rawSection)) continue;
                        Map<String, Object> section = asMap(rawSection);
                        List<String> effective = narrow(screenTypes,
                                types(section.get("counterpartyTypes")));
                        // An empty intersection is config that can never apply to anything. The
                        // authoring gate refuses it; here it is simply skipped rather than widened.
                        if (effective == null) continue;
                        readItems(section.get("items"), screenKey,
                                keyOf(section.get("key"), DEFAULT_KEY), effective, codeScopes, out);
                    }
                }
                // A screen may carry items directly, INCLUDING alongside its own sections — read
                // after them, so the sections' declarations are the earlier ones. config-service's
                // gate walks the screen in this same order for the same reason.
                readItems(screen.get("items"), screenKey, DEFAULT_KEY, screenTypes, codeScopes, out);
            }
        }
        // The flat list: the whole template, or the not-yet-migrated remainder of a structured one.
        readItems(payload.get("items"), DEFAULT_KEY, DEFAULT_KEY, List.of(), codeScopes, out);
        return out;
    }

    /**
     * True when a payload declares at least one usable condition.
     *
     * <p>This is the test {@code LITERAL_THEN_CANONICAL} resolution must apply, and it is NOT
     * "a record exists". Treating mere existence as a literal hit is how an EMPTY template keyed by
     * an alias shadowed a POPULATED template keyed by its canonical type and seeded zero conditions
     * precedent — and since the pre-disbursement gate fails closed on an unseeded register, the miss
     * surfaced as an unsatisfiable gate rather than as an error. An alias never shadows an authored
     * literal; an empty payload is not an authored literal.</p>
     *
     * <p>Deliberately CONTENT-based, not deal-scoped: a template that declares conditions but none
     * applicable to THIS deal's counterparty type is still a hit, and the resulting register is
     * legitimately empty for that counterparty. Falling through to another product's template
     * because this product's template deliberately excluded this counterparty type would be the
     * shadowing bug wearing the fix's clothes.</p>
     */
    public static boolean declaresAnyCondition(Map<String, Object> payload) {
        return !read(payload).isEmpty();
    }

    // ============================================================ internals

    private static void readItems(Object raw, String screenKey, String sectionKey,
                                  List<String> counterpartyTypes,
                                  Map<String, List<List<String>>> codeScopes,
                                  List<Item> out) {
        if (!(raw instanceof List<?> list)) return;
        for (Object o : list) {
            if (!(o instanceof Map<?, ?> rawItem)) continue;
            Map<String, Object> m = asMap(rawItem);
            String code = str(m.get("code"));
            String title = str(m.get("title"));
            // Dropped, not defaulted: an unnamed or untitled condition cannot be cleared, waived or
            // shown to the person it blocks. The authoring gate refuses both at submit.
            if (code == null || title == null) continue;
            List<List<String>> seen =
                    codeScopes.computeIfAbsent(code.toUpperCase(Locale.ROOT), k -> new ArrayList<>());
            if (collides(seen, counterpartyTypes)) continue;   // first declaration wins, per scope
            seen.add(counterpartyTypes);
            out.add(new Item(screenKey, sectionKey, counterpartyTypes, code, title,
                    str(m.get("description")),
                    bool(m.get("mandatory"), true),
                    bool(m.get("editable"), DEFAULT_EDITABLE),
                    populateMode(m),
                    targetDays(m.get("targetDays"))));
        }
    }

    /**
     * True when a candidate scope can reach a deal one of the already-accepted scopes also reaches —
     * i.e. when a register could hold both declarations of the code, which it cannot, because it
     * keys on code.
     */
    private static boolean collides(List<List<String>> accepted, List<String> candidate) {
        for (List<String> prior : accepted) {
            if (canIntersect(prior, candidate)) return true;
        }
        return false;
    }

    /**
     * Whether two declared counterparty scopes can both apply to one counterparty type. An EMPTY
     * scope is UNSCOPED and applies to every type, so it intersects everything. Mirrors
     * {@code CpConfigValidator.scopesCanIntersect} — the two must stay identical, which is why the
     * suite reconciles a template declaring one code under two disjoint scopes on both sides.
     */
    private static boolean canIntersect(List<String> a, List<String> b) {
        if (a == null || a.isEmpty() || b == null || b.isEmpty()) return true;
        for (String t : a) {
            if (b.contains(t)) return true;
        }
        return false;
    }

    /** {@code populateMode} wins over the {@code prePopulate} shorthand; unknown values default. */
    private static String populateMode(Map<String, Object> m) {
        String declared = str(m.get("populateMode"));
        if (declared != null) {
            String norm = declared.toUpperCase(Locale.ROOT);
            if (POPULATE_MODES.contains(norm)) return norm;
            return DEFAULT_POPULATE_MODE;
        }
        Boolean toggle = boolOrNull(m.get("prePopulate"));
        if (toggle != null) return toggle ? "PRE_POPULATED" : DEFAULT_POPULATE_MODE;
        return DEFAULT_POPULATE_MODE;
    }

    private static Integer targetDays(Object raw) {
        if (raw instanceof Number n) {
            double d = n.doubleValue();
            if (Double.isNaN(d) || Double.isInfinite(d) || d != Math.rint(d) || d < 0) return null;
            return (int) d;
        }
        if (raw instanceof String s && !s.isBlank()) {
            try {
                int v = Integer.parseInt(s.trim());
                return v < 0 ? null : v;
            } catch (NumberFormatException ignored) {
                return null;
            }
        }
        return null;
    }

    /**
     * The screen scope narrowed by the section scope. Null means "cannot intersect" — dead config.
     * An empty list means unscoped, which applies to every counterparty type.
     */
    private static List<String> narrow(List<String> screenTypes, List<String> sectionTypes) {
        if (screenTypes.isEmpty()) return sectionTypes;
        if (sectionTypes.isEmpty()) return screenTypes;
        Set<String> out = new LinkedHashSet<>(screenTypes);
        out.retainAll(sectionTypes);
        return out.isEmpty() ? null : List.copyOf(out);
    }

    private static List<String> types(Object raw) {
        if (!(raw instanceof List<?> list)) return List.of();
        Set<String> out = new LinkedHashSet<>();
        for (Object o : list) {
            String s = str(o);
            if (s != null) out.add(s.toUpperCase(Locale.ROOT));
        }
        return List.copyOf(out);
    }

    private static String keyOf(Object raw, String fallback) {
        String s = str(raw);
        return s == null ? fallback : s.toUpperCase(Locale.ROOT);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> asMap(Map<?, ?> raw) {
        return (Map<String, Object>) raw;
    }

    private static String str(Object v) {
        if (v == null) return null;
        String s = String.valueOf(v).trim();
        return s.isEmpty() ? null : s;
    }

    private static boolean bool(Object v, boolean fallback) {
        Boolean b = boolOrNull(v);
        return b == null ? fallback : b;
    }

    private static Boolean boolOrNull(Object v) {
        if (v == null) return null;
        if (v instanceof Boolean b) return b;
        String s = String.valueOf(v).trim();
        if ("true".equalsIgnoreCase(s)) return Boolean.TRUE;
        if ("false".equalsIgnoreCase(s)) return Boolean.FALSE;
        return null;
    }
}
