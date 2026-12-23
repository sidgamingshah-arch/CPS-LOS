package com.helix.common.privacy;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * The governed PII-masking policy for lists (G3): the {@code PII_MASKING_POLICY} master in config-service, record key
 * {@value #RECORD_KEY}, maker-checker. One source of truth for three readers: config-service's payload gate
 * ({@link #validate}), its seed ({@link #defaults}) and every reader that masks — the screens' lists
 * ({@code frontend/src/pii.ts}, the same rule) and counterparty-service's data-protection reads — each falling back to
 * the same defaults, labelled {@code BUILT_IN_DEFAULT}, when the master cannot be read.
 *
 * <p>Payload: {@code {identifiers: [{kind, label, fields[], pattern, keepLast}], unmaskedRoles[], maskChar}}. A field
 * named in an identifier is masked in every list for a reader who holds none of {@code unmaskedRoles}: all but the last
 * {@code keepLast} characters become {@code maskChar}. A value that does not match the identifier's {@code pattern} is
 * masked whole (a malformed identifier is still an identifier). Masking changes what a list SHOWS, never what is
 * stored.</p>
 */
public final class PiiMaskingPolicy {

    public static final String MASTER_TYPE = "PII_MASKING_POLICY";
    public static final String RECORD_KEY = "DEFAULT";

    private PiiMaskingPolicy() {
    }

    /** The shipped policy (the seed, and the fallback). A fresh copy each call. */
    public static Map<String, Object> defaults() {
        List<Object> ids = new ArrayList<>();
        ids.add(identifier("PAN", "Permanent Account Number", List.of("pan", "panNumber", "pan_no", "panNo"),
                "^[A-Z]{5}[0-9]{4}[A-Z]$", 4));
        ids.add(identifier("AADHAAR", "Aadhaar number", List.of("aadhaar", "aadhaarNumber", "aadhaarNo", "uid"),
                "^[0-9]{4}\\s?[0-9]{4}\\s?[0-9]{4}$", 4));
        ids.add(identifier("PASSPORT", "Passport number", List.of("passport", "passportNumber", "passportNo"),
                "^[A-Z][0-9]{7}$", 3));
        ids.add(identifier("EMIRATES_ID", "Emirates ID", List.of("emiratesId", "emiratesIdNumber"),
                "^784-?[0-9]{4}-?[0-9]{7}-?[0-9]$", 4));
        ids.add(identifier("DIN", "Director Identification Number", List.of("din"), "^[0-9]{8}$", 4));
        // Theme P: a person's Bahrain CPR, date of birth and nationality (the People list keys its columns so)
        ids.add(identifier("CPR", "Bahrain CPR (personal number)", List.of("cpr", "cprNumber"), "^[0-9]{9}$", 3));
        ids.add(identifier("DATE_OF_BIRTH", "Date of birth", List.of("dateOfBirth"), null, 0));
        ids.add(identifier("NATIONALITY", "Nationality", List.of("nationality"), "^[A-Z]{2}$", 0));
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", "PII masking in lists");
        p.put("identifiers", ids);
        p.put("unmaskedRoles", new ArrayList<>(List.of("COMPLIANCE", "DATA_PROTECTION_OFFICER", "CAD_OPS", "CREDIT_OPS")));
        p.put("maskChar", "•");
        p.put("illustrative", true);
        p.put("note", "Which roles have a need to see identifiers in full is the bank's call (an owner decision); "
                + "the shipped list is illustrative");
        return p;
    }

    private static Map<String, Object> identifier(String kind, String label, List<String> fields, String pattern, int keepLast) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("kind", kind);
        m.put("label", label);
        m.put("fields", new ArrayList<>(fields));
        m.put("pattern", pattern);
        m.put("keepLast", keepLast);
        return m;
    }

    /** {@code null} when the payload is valid, else the reason. */
    public static String validate(String recordKey, Map<String, Object> payload) {
        if (recordKey != null && !RECORD_KEY.equals(recordKey)) return "the record key is " + RECORD_KEY;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (!(p.get("identifiers") instanceof Collection<?> c) || c.isEmpty()) return "identifiers must be a non-empty list";
        Set<String> kinds = new java.util.HashSet<>();
        Set<String> fields = new java.util.HashSet<>();
        int i = 0;
        for (Object o : c) {
            i++;
            if (!(o instanceof Map<?, ?> m)) return "identifier " + i + " is not an object";
            String kind = str(m.get("kind"));
            if (!kind.matches("[A-Z][A-Z0-9_]{1,40}")) return "identifier " + i + ": kind is an upper-case code";
            if (!kinds.add(kind)) return "identifier kind " + kind + " is listed twice";
            if (!(m.get("fields") instanceof Collection<?> fs) || fs.isEmpty()) return kind + ": fields must list at least one field key";
            for (Object f : fs) {
                String key = str(f);
                if (!key.matches("[A-Za-z][A-Za-z0-9_]{0,60}")) return kind + ": field '" + key + "' is not a field key";
                if (!fields.add(key.toLowerCase(Locale.ROOT))) return "field '" + key + "' is claimed by two identifiers";
            }
            String pat = str(m.get("pattern"));
            if (!pat.isEmpty()) {
                try {
                    Pattern.compile(pat);
                } catch (Exception e) {
                    return kind + ": pattern does not compile (" + e.getMessage() + ")";
                }
            }
            Object kl = m.get("keepLast");
            if (kl != null && (!(kl instanceof Number n) || n.intValue() < 0 || n.intValue() > 6)) {
                return kind + ": keepLast is a whole number from 0 to 6";
            }
        }
        if (p.get("unmaskedRoles") != null && !(p.get("unmaskedRoles") instanceof Collection<?>)) {
            return "unmaskedRoles is a list of role codes";
        }
        String mc = str(p.get("maskChar"));
        if (!mc.isEmpty() && mc.codePointCount(0, mc.length()) != 1) return "maskChar is one character";
        return null;
    }

    /** One identifier rule. */
    public record Identifier(String kind, String label, List<String> fields, Pattern pattern, int keepLast) {
    }

    /** The rules as read from a payload. */
    public static List<Identifier> identifiers(Map<String, Object> p) {
        List<Identifier> out = new ArrayList<>();
        if (p == null || !(p.get("identifiers") instanceof Collection<?> c)) return out;
        for (Object o : c) {
            if (!(o instanceof Map<?, ?> m)) continue;
            List<String> fields = new ArrayList<>();
            if (m.get("fields") instanceof Collection<?> fs) for (Object f : fs) fields.add(str(f));
            Pattern pat = null;
            try {
                if (!str(m.get("pattern")).isEmpty()) pat = Pattern.compile(str(m.get("pattern")));
            } catch (Exception ignored) {
                // a pattern that does not compile was refused at the gate; mask whole
            }
            int keep = m.get("keepLast") instanceof Number n ? n.intValue() : 4;
            out.add(new Identifier(str(m.get("kind")), str(m.get("label")), fields, pat, keep));
        }
        return out;
    }

    /** True when a reader holding {@code roles} sees identifiers in full under {@code policy}. */
    public static boolean unmasked(Map<String, Object> policy, Collection<String> roles) {
        if (roles == null || policy == null || !(policy.get("unmaskedRoles") instanceof Collection<?> u)) return false;
        for (Object r : u) if (roles.contains(str(r))) return true;
        return false;
    }

    /** The identifier rule for a field key, or {@code null} when the field is not a governed identifier. */
    public static Identifier ruleFor(List<Identifier> rules, String fieldKey) {
        if (fieldKey == null) return null;
        String k = fieldKey.toLowerCase(Locale.ROOT);
        for (Identifier r : rules) {
            for (String f : r.fields()) if (f.toLowerCase(Locale.ROOT).equals(k)) return r;
        }
        return null;
    }

    /** The value masked under its rule: all but the last {@code keepLast} characters (all of them if malformed). */
    public static String mask(String value, Identifier rule, String maskChar) {
        if (value == null || value.isEmpty()) return value;
        String mc = maskChar == null || maskChar.isEmpty() ? "•" : maskChar;
        String v = value.strip();
        boolean wellFormed = rule.pattern() == null || rule.pattern().matcher(v).matches();
        int keep = wellFormed ? Math.min(rule.keepLast(), Math.max(0, v.length() - 2)) : 0;
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < v.length() - keep; i++) b.append(Character.isWhitespace(v.charAt(i)) ? ' ' : mc);
        b.append(v.substring(v.length() - keep));
        return b.toString();
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o).strip();
    }
}
