package com.helix.common.org;

import com.helix.common.web.ApiException;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Org hierarchy I (week U1, lane f): the PAYLOAD rules of the two org masters, one schema run by config-service's master
 * gate at submit, bulk and approval. The rules that read OTHER records (the parent is ACTIVE and exactly one level up,
 * one root, no cycle, a unit with active children cannot be retired, a level in use cannot move) are config-service's
 * {@code OrgStructureValidator}; this class holds only what one payload can decide. Both key sets are CLOSED.
 *
 * <ul>
 *   <li>{@code ORG_STRUCTURE/DEFAULT}: {@code levels} = 2-10 ordered {@code {code, label}}, the first the root's level,
 *       codes unique, {@value #BRANCH_LEVEL} present and never first; {@code illustrative} / {@code description}
 *       optional. The level CODES are data the platform keys on ({@value #BRANCH_LEVEL} is the level a deal's branch
 *       and a counterparty's home branch must be at); the LABELS are what a screen shows, renamed through
 *       NOMENCLATURE.</li>
 *   <li>{@code ORG_UNIT/<code>}: {@code code} (equal to the record key), {@code level} (a level code), {@code parent}
 *       (absent or null only for the root), {@code name} (plain text) and {@code active} (true / false) are required;
 *       {@code illustrative} optional.</li>
 * </ul>
 *
 * <p>Nothing reads a unit for routing, pools, lists or scope in U1: a branch is recorded and shown, never acted on.</p>
 */
public final class OrgStructurePolicy {

    public static final String STRUCTURE_TYPE = "ORG_STRUCTURE";
    public static final String STRUCTURE_KEY = "DEFAULT";
    public static final String UNIT_TYPE = "ORG_UNIT";
    /** The level a deal's branch and a counterparty's home branch must be at. */
    public static final String BRANCH_LEVEL = "BRANCH";

    public static final int MIN_LEVELS = 2;
    public static final int MAX_LEVELS = 10;
    /** A unit code: what the deal and counterparty columns hold ({@code varchar(32)}). */
    public static final Pattern UNIT_CODE = Pattern.compile("[A-Z0-9][A-Z0-9_-]{0,31}");
    public static final Pattern LEVEL_CODE = Pattern.compile("[A-Z][A-Z0-9_]{1,19}");

    static final Set<String> STRUCTURE_KEYS = Set.of("levels", "illustrative", "description");
    static final Set<String> UNIT_KEYS = Set.of("code", "level", "parent", "name", "active", "illustrative");

    /** One level of the structure, in order (index 0 is the root's level). */
    public record Level(String code, String label) { }

    private OrgStructurePolicy() { }

    /** The master gate: a no-op for every other type; a 400 naming the record and every problem otherwise. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        List<String> p;
        String type;
        if (STRUCTURE_TYPE.equalsIgnoreCase(masterType)) {
            type = STRUCTURE_TYPE;
            p = structureProblems(recordKey, payload);
        } else if (UNIT_TYPE.equalsIgnoreCase(masterType)) {
            type = UNIT_TYPE;
            p = unitProblems(recordKey, payload);
        } else {
            return;
        }
        if (!p.isEmpty()) {
            throw ApiException.badRequest(type + " '" + recordKey + "': " + String.join("; ", p) + ".");
        }
    }

    /** Every problem of an {@code ORG_STRUCTURE} payload (empty when valid). */
    public static List<String> structureProblems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (!STRUCTURE_KEY.equals(recordKey)) {
            out.add("the org structure is one record, keyed " + STRUCTURE_KEY);
        }
        Map<String, Object> p = payload == null ? Map.of() : payload;
        unknownKeys(p, STRUCTURE_KEYS, out);
        optionalBoolean(p, "illustrative", out);
        optionalText(p, "description", 400, out);
        if (!(p.get("levels") instanceof List<?> raw) || raw.isEmpty()) {
            out.add("levels is required: the ordered org levels, the first the head office's");
            return out;
        }
        if (raw.size() < MIN_LEVELS || raw.size() > MAX_LEVELS) {
            out.add("levels must list " + MIN_LEVELS + " to " + MAX_LEVELS + " levels (it lists " + raw.size() + ")");
        }
        Set<String> seen = new HashSet<>();
        int i = 0;
        for (Object o : raw) {
            i++;
            if (!(o instanceof Map<?, ?> m)) {
                out.add("level " + i + " must be a {code, label} entry");
                continue;
            }
            for (Object k : m.keySet()) {
                if (!"code".equals(k) && !"label".equals(k)) {
                    out.add("level " + i + ": '" + k + "' is not a level field (allowed: code, label)");
                }
            }
            String code = m.get("code") instanceof String s ? s : null;
            if (code == null || !LEVEL_CODE.matcher(code).matches()) {
                out.add("level " + i + ": code must be 2-20 capitals, digits or '_', starting with a capital");
            } else if (!seen.add(code)) {
                out.add("level " + code + " is listed twice");
            }
            Object label = m.get("label");
            if (!(label instanceof String l) || l.isBlank() || l.length() > 60 || l.matches("(?s).*[<>{}].*")) {
                out.add("level " + i + ": label must be plain text of 1 to 60 characters");
            }
        }
        if (!seen.contains(BRANCH_LEVEL)) {
            out.add("levels must include " + BRANCH_LEVEL + ": it is the level a deal's branch and a counterparty's "
                    + "home branch are recorded at");
        } else if (raw.get(0) instanceof Map<?, ?> first && BRANCH_LEVEL.equals(first.get("code"))) {
            out.add(BRANCH_LEVEL + " cannot be the first level: the first level is the head office's, above every branch");
        }
        return out;
    }

    /** Every problem of an {@code ORG_UNIT} payload that the payload alone decides (empty when valid). */
    public static List<String> unitProblems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;
        unknownKeys(p, UNIT_KEYS, out);
        if (recordKey == null || !UNIT_CODE.matcher(recordKey).matches()) {
            out.add("the record key must be a unit code: 1-32 capitals, digits, '_' or '-', starting with a capital or "
                    + "digit");
        }
        Object code = p.get("code");
        if (!(code instanceof String c) || c.isBlank()) {
            out.add("code is required and must equal the record key");
        } else if (!c.equals(recordKey)) {
            out.add("code '" + c + "' must equal the record key");
        }
        Object level = p.get("level");
        if (!(level instanceof String l) || !LEVEL_CODE.matcher(l).matches()) {
            out.add("level is required: a level code of ORG_STRUCTURE/" + STRUCTURE_KEY);
        }
        Object parent = p.get("parent");
        if (parent != null) {
            if (!(parent instanceof String s) || !UNIT_CODE.matcher(s).matches()) {
                out.add("parent must be a unit code (or null, for the head office only)");
            } else if (s.equals(recordKey)) {
                out.add("a unit cannot be its own parent");
            }
        }
        Object name = p.get("name");
        if (!(name instanceof String n) || n.isBlank() || n.length() > 120 || n.matches("(?s).*[<>{}].*")) {
            out.add("name is required: plain text of 1 to 120 characters");
        }
        if (!(p.get("active") instanceof Boolean)) {
            out.add("active is required: true or false");
        }
        optionalBoolean(p, "illustrative", out);
        return out;
    }

    /** The ordered levels of a valid {@code ORG_STRUCTURE} payload (empty for a null or shapeless one). */
    public static List<Level> levels(Map<String, Object> structurePayload) {
        List<Level> out = new ArrayList<>();
        if (structurePayload == null || !(structurePayload.get("levels") instanceof List<?> raw)) return out;
        for (Object o : raw) {
            if (o instanceof Map<?, ?> m && m.get("code") instanceof String c) {
                out.add(new Level(c, m.get("label") instanceof String l ? l : c));
            }
        }
        return out;
    }

    /** The index of {@code levelCode} in {@code levels}, or -1. */
    public static int indexOf(List<Level> levels, String levelCode) {
        for (int i = 0; i < levels.size(); i++) if (levels.get(i).code().equals(levelCode)) return i;
        return -1;
    }

    /** True when a unit payload is switched on ({@code active} is exactly true). */
    public static boolean unitActive(Map<String, Object> unitPayload) {
        return unitPayload != null && Boolean.TRUE.equals(unitPayload.get("active"));
    }

    /** A branch code as a request gives it: stripped and upper-cased; null for null / blank (no branch stated). */
    public static String normaliseCode(String raw) {
        if (raw == null || raw.isBlank()) return null;
        return raw.strip().toUpperCase(Locale.ROOT);
    }

    /**
     * Why {@code code} cannot be recorded as a branch, given the ACTIVE {@code ORG_UNIT} record's payload for it
     * ({@code null} when config holds no ACTIVE record of that key); {@code null} when it can. One sentence, for people.
     */
    public static String branchRefusal(String code, Map<String, Object> unitPayload) {
        if (code == null) return null;
        if (!UNIT_CODE.matcher(code).matches()) {
            return "'" + code + "' is not a unit code (1-32 capitals, digits, '_' or '-')";
        }
        if (unitPayload == null) return "'" + code + "' is not an org unit (no ACTIVE ORG_UNIT record holds it)";
        if (!unitActive(unitPayload)) return "org unit '" + code + "' is retired (active is false)";
        Object level = unitPayload.get("level");
        if (!BRANCH_LEVEL.equals(level)) {
            return "org unit '" + code + "' is at level " + level + ", not " + BRANCH_LEVEL + "; only a branch can be "
                    + "recorded here";
        }
        return null;
    }

    /** The shipped {@code ORG_STRUCTURE/DEFAULT}: HO / ZONE / REGION / BRANCH, illustrative. */
    public static Map<String, Object> seedStructure() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("levels", List.of(level("HO", "Head office"), level("ZONE", "Zone"), level("REGION", "Region"),
                level(BRANCH_LEVEL, "Branch")));
        p.put("illustrative", true);
        p.put("description", "Illustrative org levels: rename them through NOMENCLATURE, or author the bank's own "
                + "levels as a new version");
        return p;
    }

    /** The shipped root unit {@code ORG_UNIT/HO}: the head office, illustrative and active. */
    public static Map<String, Object> seedRootUnit() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("code", "HO");
        p.put("level", "HO");
        p.put("parent", null);
        p.put("name", "Head office");
        p.put("active", true);
        p.put("illustrative", true);
        return p;
    }

    public static final String SEED_ROOT_KEY = "HO";

    private static Map<String, Object> level(String code, String label) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("code", code);
        m.put("label", label);
        return m;
    }

    private static void unknownKeys(Map<String, Object> p, Set<String> allowed, List<String> out) {
        for (String k : p.keySet()) {
            if (!allowed.contains(k)) {
                out.add("'" + k + "' is not a field (allowed: " + String.join(", ", allowed.stream().sorted().toList())
                        + ")");
            }
        }
    }

    private static void optionalBoolean(Map<String, Object> p, String key, List<String> out) {
        Object v = p.get(key);
        if (v != null && !(v instanceof Boolean)) out.add(key + " must be true or false");
    }

    private static void optionalText(Map<String, Object> p, String key, int max, List<String> out) {
        Object v = p.get(key);
        if (v != null && (!(v instanceof String s) || s.length() > max || s.matches("(?s).*[<>].*"))) {
            out.add(key + " must be plain text of at most " + max + " characters");
        }
    }
}
