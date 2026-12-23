package com.helix.config.service;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * The ONE reader for a governed {@code CODE_VALUE} payload's value list, and in particular the
 * one place that decides what ORDER those values are in.
 *
 * <p>Why it exists: {@code CODE_VALUE / GRADE_SCALE} is the platform's rating ladder, and a
 * ladder is only meaningful in order — the grade picker renders it top-down, and
 * {@link ModelDefinitionValidator} walks it to prove a model's PD ladder does not invert as the
 * grade worsens. That record had TWO readers inside this one service with TWO orderings:
 * {@link com.helix.config.api.CodeValueController} sorted by {@code sortOrder} (missing →
 * {@code MAX_VALUE}), while {@code RatingScaleCatalog} walked the raw list. One governed record
 * read two ways is the defect class this codebase exists to prevent, so both now read here.</p>
 *
 * <p><b>The contract.</b> {@code sortOrder} is authoritative; a value that declares none sorts
 * last, and ties keep their declared position because the sort is stable. So the ARRAY order is
 * a tie-break, never an override: reordering the array in the generic master form without also
 * moving {@code sortOrder} does not move the value for any reader — which is now uniformly true
 * rather than true for one reader and false for the other. Nothing normalises {@code sortOrder}
 * on submit (the seeder pins it by position; a hand-authored record may omit it), which is why
 * the missing case has to be defined rather than assumed.</p>
 *
 * <p>The {@code code} is returned EXACTLY as authored — not trimmed of case, not normalised.
 * A dropdown value is written verbatim into a deal, so an oddly-cased option is a real defect
 * that must stay visible to the reconciliation that hunts for it rather than be tidied away
 * here; callers that need a canonical form say so ({@link #codes} uppercases).</p>
 *
 * <p>Deliberately NOT wired into {@code FacilityTypeRegistry.offeredFacilityTypes()}: that
 * reader collapses the values into a set for membership testing, so it is order-INSENSITIVE and
 * has nothing to gain. It is mentioned here so the next reader of this class knows the omission
 * was a decision.</p>
 */
public final class CodeValueReader {

    /** One authored code value, in governed order. {@code code} is verbatim; label defaults to it. */
    public record Value(String code, String label, Double score, Integer sortOrder, boolean isDefault) { }

    private CodeValueReader() { }

    /**
     * Every value on a {@code CODE_VALUE} payload, in governed order (by {@code sortOrder},
     * missing last, declared order as the tie-break). A value with no usable {@code code} is
     * dropped — it can never be selected, matched or audited.
     */
    @SuppressWarnings("unchecked")
    public static List<Value> values(Map<String, Object> payload) {
        List<Value> out = new ArrayList<>();
        if (payload == null || !(payload.get("values") instanceof List<?> list)) return out;
        for (Object o : list) {
            if (!(o instanceof Map)) continue;
            Map<String, Object> v = (Map<String, Object>) o;
            String code = v.get("code") == null ? null : String.valueOf(v.get("code"));
            if (code == null || code.isBlank()) continue;
            String label = v.get("label") == null ? code : String.valueOf(v.get("label"));
            Double score = v.get("score") instanceof Number n ? n.doubleValue() : null;
            Integer sort = v.get("sortOrder") instanceof Number n ? n.intValue() : null;
            // Optional per-value DEFAULT flag (admin-defined): the dropdown pre-selects this value
            // when the field is otherwise empty. Accept "default" or "isDefault".
            boolean isDefault = Boolean.TRUE.equals(v.get("default"))
                    || Boolean.TRUE.equals(v.get("isDefault"))
                    || "true".equalsIgnoreCase(String.valueOf(v.get("default")));
            out.add(new Value(code, label, score, sort, isDefault));
        }
        // Stable: values that declare no sortOrder keep their declared order behind the ones that do.
        out.sort((a, b) -> Integer.compare(
                a.sortOrder() == null ? Integer.MAX_VALUE : a.sortOrder(),
                b.sortOrder() == null ? Integer.MAX_VALUE : b.sortOrder()));
        return out;
    }

    /**
     * Every value's {@code code}, trimmed and upper-cased, in governed order — the shape a
     * membership/ladder check wants (a grade is an upper-case identifier everywhere else).
     */
    public static List<String> codes(Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        for (Value v : values(payload)) {
            String code = v.code().trim();
            if (!code.isEmpty()) out.add(code.toUpperCase(Locale.ROOT));
        }
        return out;
    }

    /**
     * Theme T (T1c): the jurisdictions each value is scoped to, keyed by its verbatim {@code code}. A value with no (or
     * an empty) {@code jurisdictions} list is unscoped and absent from the map. The {@link Value} record is unchanged:
     * a reader that ignores scoping reads exactly what it read before.
     */
    @SuppressWarnings("unchecked")
    public static Map<String, List<String>> jurisdictionsByCode(Map<String, Object> payload) {
        Map<String, List<String>> out = new java.util.LinkedHashMap<>();
        if (payload == null || !(payload.get("values") instanceof List<?> list)) return out;
        for (Object o : list) {
            if (!(o instanceof Map)) continue;
            Map<String, Object> v = (Map<String, Object>) o;
            String code = v.get("code") == null ? null : String.valueOf(v.get("code"));
            if (code == null || code.isBlank()) continue;
            if (!(v.get("jurisdictions") instanceof List<?> js) || js.isEmpty()) continue;
            List<String> codes = new ArrayList<>();
            for (Object j : js) if (j != null && !String.valueOf(j).isBlank()) codes.add(String.valueOf(j).trim());
            if (!codes.isEmpty()) out.put(code, codes);
        }
        return out;
    }
}
