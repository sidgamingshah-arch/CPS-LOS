package com.helix.common.policy;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The governed reason-code lists (Theme K): {@code DECLINE_REASON} (a credit decline, human or automated, with the
 * text the customer is told), {@code RETURN_REASON} (a workflow send-back) and {@code AMENDMENT_REASON} (a facility
 * amendment). Each is a maker-checker master, one record per code: recordKey = the code, payload
 * {@code {label, customerText?, customerTexts?, active?, description?}}. A code is usable only while its record is ACTIVE and its
 * payload does not say {@code active: false}.
 *
 * <p>A reasonCode is OPTIONAL on every act that takes one — an act that names none behaves exactly as before — but a
 * code that IS named must be on the list, or the act is refused (400) with nothing written. The list is read
 * strictly: config-service unreachable is a 502, never "any code goes".</p>
 */
public final class ReasonCodes {

    private ReasonCodes() {
    }

    public static final String DECLINE = "DECLINE_REASON";
    public static final String RETURN = "RETURN_REASON";
    public static final String AMENDMENT = "AMENDMENT_REASON";

    public static final Set<String> TYPES = Set.of(DECLINE, RETURN, AMENDMENT);

    public static boolean isReasonList(String masterType) {
        return masterType != null && TYPES.contains(masterType.toUpperCase(Locale.ROOT));
    }

    /** A code normalised for comparison (trimmed, upper case), or null when blank. */
    public static String normalise(String code) {
        return code == null || code.isBlank() ? null : code.trim().toUpperCase(Locale.ROOT);
    }

    /**
     * The usable codes of one list, from the master records config-service served for its type (each a map with
     * {@code recordKey} and {@code payload}). Code → payload.
     */
    @SuppressWarnings("unchecked")
    public static Map<String, Map<String, Object>> usable(Collection<?> records) {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        if (records == null) return out;
        for (Object o : records) {
            String key;
            Map<String, Object> payload;
            if (o instanceof Map<?, ?> m) {
                key = m.get("recordKey") == null ? null : String.valueOf(m.get("recordKey"));
                payload = m.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
            } else {
                continue;
            }
            if (key == null || Boolean.FALSE.equals(payload.get("active"))) continue;
            out.put(normalise(key), payload);
        }
        return out;
    }

    /** The codes among {@code codes} that are NOT usable (normalised), in order. */
    public static List<String> unknown(Collection<String> codes, Map<String, Map<String, Object>> usable) {
        List<String> out = new ArrayList<>();
        if (codes == null) return out;
        for (String c : codes) {
            String n = normalise(c);
            if (n == null || !usable.containsKey(n)) out.add(c == null ? "(blank)" : c);
        }
        return out;
    }

    /** Authoring problems of one reason record's payload (the master gate runs this on submit and approval). */
    public static List<String> problems(String masterType, String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !recordKey.trim().matches("[A-Za-z0-9_\\-]{2,40}")) {
            out.add("the code (recordKey) must be 2-40 letters, digits, '_' or '-'");
        }
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (!(p.get("label") instanceof String l) || l.isBlank()) out.add("label is required");
        if (DECLINE.equalsIgnoreCase(masterType)
                && (!(p.get("customerText") instanceof String t) || t.isBlank())) {
            out.add("customerText (what the customer is told) is required on a DECLINE_REASON");
        }
        if (p.containsKey("active") && !(p.get("active") instanceof Boolean)) out.add("active must be true or false");
        if (DECLINE.equalsIgnoreCase(masterType)) out.addAll(customerTextsProblems(p.get("customerTexts")));
        return out;
    }

    /** Theme O: the longest customer-facing reason text in one language. */
    public static final int CUSTOMER_TEXT_MAX = 400;

    /**
     * Theme O: the shape of a DECLINE_REASON's optional {@code customerTexts} — an object keyed by a lower-case ISO 639-1
     * language code, each value a non-blank text of at most {@value #CUSTOMER_TEXT_MAX} characters with no markup
     * ({@code <}, {@code >} or {@code {{}). Absent = none (the default-language {@code customerText} only). Whether each
     * language is an ACTIVE {@code LANGUAGE} is config-service's check (it reads that master in-process).
     */
    public static List<String> customerTextsProblems(Object v) {
        List<String> out = new ArrayList<>();
        if (v == null) return out;
        if (!(v instanceof Map<?, ?> m)) {
            out.add("customerTexts must be an object of language code to text (e.g. {\"ar\": \"...\"})");
            return out;
        }
        for (Map.Entry<?, ?> e : m.entrySet()) {
            String lang = String.valueOf(e.getKey());
            if (!lang.matches("[a-z]{2}")) {
                out.add("customerTexts key '" + lang + "' is not a lower-case two-letter language code");
                continue;
            }
            if (!(e.getValue() instanceof String t) || t.isBlank()) {
                out.add("customerTexts." + lang + " must be a non-blank text");
            } else if (t.strip().length() > CUSTOMER_TEXT_MAX) {
                out.add("customerTexts." + lang + " is longer than " + CUSTOMER_TEXT_MAX + " characters");
            } else if (t.indexOf('<') >= 0 || t.indexOf('>') >= 0 || t.contains("{{")) {
                out.add("customerTexts." + lang + " may not contain <, > or {{ — the customer is sent text, never markup");
            }
        }
        return out;
    }

    /** Theme O: the governed customer-facing text of one reason payload in {@code language}, or null when not stated. */
    public static String customerText(Map<?, ?> payload, String language) {
        if (payload == null || language == null) return null;
        if (!(payload.get("customerTexts") instanceof Map<?, ?> m)) return null;
        Object t = m.get(language.strip().toLowerCase(Locale.ROOT));
        return t instanceof String s && !s.isBlank() ? s.strip() : null;
    }
}
