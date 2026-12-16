package com.helix.decision.service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Theme A4: which checks an AI CAM narrative fails, deterministically, so a failing section is HELD rather than
 * presented as drafted text. Three families:
 *
 * <ul>
 *   <li><b>Numeric consistency</b> against CPS's figures of record: a figure in the narrative that is not in the
 *       figures package ({@code FIGURE_NOT_IN_PACKAGE}, CPS's own {@link NarrativeFigureCheck}); and the module's
 *       own consistency / materiality verdict when it says {@code passed: false}.</li>
 *   <li><b>Grounding</b>: figures the module could trace to no source ({@code UNTRACEABLE_FIGURES}).</li>
 *   <li><b>Policy</b>: the module's structural contract failed ({@code MODULE_STRUCTURE_FAILED}); and CPS's own
 *       rule that AI never decides credit: decision language in the draft ({@code POLICY_DECISION_LANGUAGE}).</li>
 * </ul>
 *
 * <p>A human rewrite is re-checked on the CPS-side checks only (figure check and decision language): the module's
 * verdicts were about the model's text, not the person's.</p>
 */
public final class NarrativeHolds {

    private NarrativeHolds() {
    }

    static final Pattern DECISION_LANGUAGE = Pattern.compile(
            "(?i)\\b(?:we|i)\\s+(?:hereby\\s+)?(?:recommend|approve|decline|sanction)\\b"
                    + "|\\brecommend(?:ed|s)?\\s+(?:for\\s+)?(?:approval|sanction|decline)\\b"
                    + "|\\b(?:is|are)\\s+(?:hereby\\s+)?(?:approved|sanctioned|declined)\\b"
                    + "|\\b(?:approval|sanction)\\s+is\\s+(?:recommended|granted)\\b");

    /** The holds on a narrative's own text: CPS's figure check and the decision-language policy. */
    public static List<Map<String, Object>> textHolds(NarrativeFigureCheck.FigureCheckResult fc, String narrative) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (fc != null && !fc.flagged().isEmpty()) {
            out.add(hold("FIGURE_NOT_IN_PACKAGE", "numeric consistency",
                    "figures not in CPS's figures package: " + String.join(", ", fc.flaggedTokens())));
        }
        Matcher m = DECISION_LANGUAGE.matcher(narrative == null ? "" : narrative);
        if (m.find()) {
            out.add(hold("POLICY_DECISION_LANGUAGE", "policy",
                    "the draft states a credit decision or recommendation ('" + m.group().strip()
                            + "'); in CPS that is a named person's act, never a drafter's"));
        }
        return out;
    }

    /** The holds the module's own record of a drafted section carries (its checks and its untraced figures). */
    @SuppressWarnings("unchecked")
    public static List<Map<String, Object>> moduleHolds(Map<String, Object> runSection) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (runSection == null) return out;
        Object checks = runSection.get("checks");
        if (checks instanceof Map<?, ?> cm) {
            for (String name : List.of("consistency", "materiality", "structure")) {
                Object c = cm.get(name);
                if (c instanceof Map<?, ?> v && Boolean.FALSE.equals(v.get("passed"))) {
                    String notes = v.get("notes") == null ? "" : String.valueOf(v.get("notes"));
                    String family = "structure".equals(name) ? "policy" : "numeric consistency";
                    out.add(hold("MODULE_" + name.toUpperCase(java.util.Locale.ROOT) + "_FAILED", family,
                            "AI CAM's " + name + " check did not pass" + (notes.isBlank() ? "" : ": " + clip(notes))));
                }
            }
        }
        Object untraced = runSection.get("untraceable");
        if (untraced instanceof List<?> l && !l.isEmpty()) {
            List<String> figs = new ArrayList<>();
            for (Object o : l) figs.add(String.valueOf(o));
            out.add(hold("UNTRACEABLE_FIGURES", "grounding",
                    "figures AI CAM traced to no source: " + clip(String.join(", ", figs))));
        }
        return out;
    }

    private static Map<String, Object> hold(String check, String family, String detail) {
        Map<String, Object> h = new LinkedHashMap<>();
        h.put("check", check);
        h.put("family", family);
        h.put("detail", detail);
        return h;
    }

    private static String clip(String s) {
        return s.length() > 400 ? s.substring(0, 400) + "…" : s;
    }

    static final Pattern NOT_PROVIDED = Pattern.compile("(?i)\\[not provided\\]");

    /**
     * The facts a narrative writes as {@code [not provided]}: each sentence that carries the marker, so a person
     * can be asked for the fact. Never filled in: the marker IS the honest statement until a person supplies it.
     */
    public static List<String> notProvided(String narrative) {
        List<String> out = new ArrayList<>();
        if (narrative == null) return out;
        for (String sentence : narrative.split("(?<=[.;:!?])\\s+|\\n+")) {
            if (NOT_PROVIDED.matcher(sentence).find()) {
                String s = sentence.strip();
                out.add(s.length() > 240 ? s.substring(0, 240) + "…" : s);
            }
        }
        return out;
    }
}
