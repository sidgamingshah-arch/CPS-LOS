package com.helix.common.ingest.wire;

import com.helix.common.ingest.ExternalData.InvalidResponse;

import java.math.BigDecimal;
import java.math.BigInteger;
import java.time.LocalDate;
import java.time.YearMonth;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.time.format.ResolverStyle;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * The shared, strict reading rules every {@link WireMapping} uses (U3 lane e). One instance is bound to a mapping code.
 *
 * <p>Every read names its FIELD PATH (e.g. {@code body.acc[1].snc}) and the mapping code in what it throws, and NEVER
 * the value it read or the body: a provider's answer may carry anything, and a refusal is shown to people and kept on
 * the call log. (The canonical connectors quote values; a wire message must not.) A code is translated only through a
 * closed table — an absent or unknown code is an unusable answer, never a guess. A date is read in the one format its
 * shape declares. An amount is read verbatim from the JSON number ({@link BigDecimal}, no scaling).</p>
 */
public final class WireFields {

    private final String mapping;

    public WireFields(String mapping) {
        this.mapping = mapping;
    }

    /** The refusal: one sentence naming the mapping and the field path, never a value. */
    public InvalidResponse bad(String path, String why) {
        return new InvalidResponse("the " + mapping + " wire mapping: " + path + " " + why);
    }

    private static String at(String where, String key) {
        return where == null || where.isEmpty() ? key : where + "." + key;
    }

    /** A nested object: required (absent is unusable) or optional (absent is null); any other JSON type is unusable. */
    @SuppressWarnings("unchecked")
    public Map<String, Object> obj(Map<String, Object> m, String where, String key, boolean required) {
        Object v = m == null ? null : m.get(key);
        if (v == null) {
            if (required) throw bad(at(where, key), "is required");
            return null;
        }
        if (!(v instanceof Map<?, ?> mm)) throw bad(at(where, key), "must be an object");
        return (Map<String, Object>) mm;
    }

    /** A list of objects; absent is an empty list (a shape states no rows by leaving the list out). */
    @SuppressWarnings("unchecked")
    public List<Map<String, Object>> list(Map<String, Object> m, String where, String key) {
        Object v = m == null ? null : m.get(key);
        if (v == null) return List.of();
        if (!(v instanceof List<?> l)) throw bad(at(where, key), "must be a list");
        List<Map<String, Object>> out = new ArrayList<>();
        for (int i = 0; i < l.size(); i++) {
            if (!(l.get(i) instanceof Map<?, ?> mm)) throw bad(at(where, key) + "[" + i + "]", "must be an object");
            out.add((Map<String, Object>) mm);
        }
        return out;
    }

    /** A JSON string, trimmed; blank reads as absent. A number or any other type is unusable (shapes state text as text). */
    public String text(Map<String, Object> m, String where, String key, boolean required) {
        Object v = m == null ? null : m.get(key);
        if (v != null && !(v instanceof String)) throw bad(at(where, key), "must be a text value");
        String s = v == null ? null : ((String) v).trim();
        if (s == null || s.isEmpty()) {
            if (required) throw bad(at(where, key), "is required");
            return null;
        }
        return s;
    }

    /**
     * A code translated through a closed table; absent (when required) or not in the table is unusable.
     * <p>The rule every mapping follows (U3 lane e, round 2): a closed-table CODE a shape reads is read with
     * {@code required = true}, so an absent code is an unusable answer (INVALID_RESPONSE, metered, the next provider
     * tried), never a silently absent status. A Y/N {@link #flag} stays optional: absent is absent, never false. The
     * {@code required} parameter is kept so the API stays source-compatible.
     */
    public String code(Map<String, Object> m, String where, String key, Map<String, String> table, boolean required) {
        String raw = text(m, where, key, required);
        if (raw == null) return null;
        String out = table.get(raw);
        if (out == null) throw bad(at(where, key), "is not a code this mapping knows");
        return out;
    }

    /** A {@code Y} / {@code N} flag (closed table); absent is null when optional. */
    public Boolean flag(Map<String, Object> m, String where, String key, boolean required) {
        String s = code(m, where, key, Map.of("Y", "true", "N", "false"), required);
        return s == null ? null : Boolean.valueOf(s);
    }

    /** A date in the ONE declared format (strict), given back as ISO {@code yyyy-MM-dd}; any other form is unusable. */
    public String date(Map<String, Object> m, String where, String key, String pattern, boolean required) {
        String s = text(m, where, key, required);
        if (s == null) return null;
        try {
            return LocalDate.parse(s, strict(pattern)).toString();
        } catch (DateTimeParseException e) {
            throw bad(at(where, key), "is not a date in the shape's declared format (" + pattern + ")");
        }
    }

    /** A month in the ONE declared format (strict), given back as {@code yyyy-MM}. */
    public String month(Map<String, Object> m, String where, String key, String pattern, boolean required) {
        String s = text(m, where, key, required);
        if (s == null) return null;
        try {
            return YearMonth.parse(s, strict(pattern)).toString();
        } catch (DateTimeParseException e) {
            throw bad(at(where, key), "is not a month in the shape's declared format (" + pattern + ")");
        }
    }

    private static DateTimeFormatter strict(String pattern) {
        // 'y' (year-of-era) needs an era under STRICT resolution; 'u' is the proleptic year
        return DateTimeFormatter.ofPattern(pattern.replace('y', 'u')).withResolverStyle(ResolverStyle.STRICT);
    }

    /**
     * An amount read verbatim from a JSON number ({@code BigDecimal.valueOf} of the number, no scaling); a text, a
     * negative, NaN or an infinity is unusable.
     */
    public BigDecimal amount(Map<String, Object> m, String where, String key, boolean required) {
        Object v = m == null ? null : m.get(key);
        if (v == null) {
            if (required) throw bad(at(where, key), "is required");
            return null;
        }
        BigDecimal d;
        if (v instanceof BigDecimal b) d = b;
        else if (v instanceof BigInteger b) d = new BigDecimal(b);
        else if (v instanceof Long || v instanceof Integer || v instanceof Short || v instanceof Byte) {
            d = BigDecimal.valueOf(((Number) v).longValue());
        } else if (v instanceof Double || v instanceof Float) {
            double x = ((Number) v).doubleValue();
            if (Double.isNaN(x) || Double.isInfinite(x)) throw bad(at(where, key), "must be a finite number");
            d = BigDecimal.valueOf(x);
        } else {
            throw bad(at(where, key), "must be a JSON number");
        }
        if (d.signum() < 0) throw bad(at(where, key), "must not be negative");
        return d;
    }

    /** A whole, non-negative JSON number. */
    public Integer whole(Map<String, Object> m, String where, String key, boolean required) {
        BigDecimal d = amount(m, where, key, required);
        if (d == null) return null;
        try {
            return d.stripTrailingZeros().scale() > 0 ? failWhole(where, key) : d.intValueExact();
        } catch (ArithmeticException e) {
            throw bad(at(where, key), "must be a whole number");
        }
    }

    private Integer failWhole(String where, String key) {
        throw bad(at(where, key), "must be a whole number");
    }

    /** An ISO-4217-shaped currency code (three upper-case letters, as stated); absent is null when optional. */
    public String currency(Map<String, Object> m, String where, String key, boolean required) {
        String s = text(m, where, key, required);
        if (s == null) return null;
        if (!s.matches("[A-Z]{3}")) throw bad(at(where, key), "must be a 3-letter upper-case currency code");
        return s;
    }
}
