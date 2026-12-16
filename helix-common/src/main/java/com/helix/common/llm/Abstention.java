package com.helix.common.llm;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * A stated abstention (Theme C3): what an advisory output says INSTEAD of a value or a guess when the
 * information needed is missing, the sources conflict, or a policy blocks the answer.
 *
 * <p>It is a safe outcome, never a figure: a cell, a candidate or a draft that carries one holds no value
 * for the thing abstained on, and nothing downstream may read a value out of it. It extends the platform's
 * existing honesty rules rather than replacing them — doc-intel's {@code NO_SOURCE_TEXT}, the case view's
 * {@code NOT_STATED}, AI CAM's {@code [not provided]} and its not-assessable verdicts.</p>
 *
 * @param kind    {@link #MISSING_INFORMATION}, {@link #CONFLICTING_EVIDENCE} or {@link #POLICY_BLOCK}
 * @param reason  what is missing, which sources conflict, or which policy blocks — one sentence for a person
 * @param by      who abstained: {@link #BY_PLATFORM} (Helix's own deterministic check) or {@link #BY_MODEL}
 *                (the model answered with the abstention protocol of {@link PromptFence#STANDING_RULES})
 * @param sources the evidence the abstention points at (lines, clauses, fields); may be empty
 */
public record Abstention(String kind, String reason, String by, List<String> sources) {

    public static final String MISSING_INFORMATION = "MISSING_INFORMATION";
    public static final String CONFLICTING_EVIDENCE = "CONFLICTING_EVIDENCE";
    public static final String POLICY_BLOCK = "POLICY_BLOCK";

    public static final String BY_PLATFORM = "PLATFORM";
    public static final String BY_MODEL = "MODEL";

    public static final List<String> KINDS = List.of(MISSING_INFORMATION, CONFLICTING_EVIDENCE, POLICY_BLOCK);

    public Abstention {
        kind = kind == null ? MISSING_INFORMATION : kind.trim().toUpperCase(Locale.ROOT);
        if (!KINDS.contains(kind)) {
            kind = MISSING_INFORMATION;
        }
        reason = reason == null || reason.isBlank() ? "No reason stated" : reason.strip();
        if (reason.length() > 400) {
            reason = reason.substring(0, 400);
        }
        by = BY_MODEL.equals(by) ? BY_MODEL : BY_PLATFORM;
        sources = sources == null ? List.of() : List.copyOf(sources);
    }

    public static Abstention missing(String reason, List<String> sources) {
        return new Abstention(MISSING_INFORMATION, reason, BY_PLATFORM, sources);
    }

    public static Abstention conflict(String reason, List<String> sources) {
        return new Abstention(CONFLICTING_EVIDENCE, reason, BY_PLATFORM, sources);
    }

    public static Abstention policy(String reason, List<String> sources) {
        return new Abstention(POLICY_BLOCK, reason, BY_PLATFORM, sources);
    }

    /** The same abstention as a JSON-ready map in a fixed key order (byte-reproducible). */
    public Map<String, Object> toMap() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("kind", kind);
        m.put("reason", reason);
        m.put("by", by);
        m.put("sources", sources);
        return m;
    }

    /** One line for a person: "MISSING_INFORMATION — revenue is not stated in the document". */
    public String statement() {
        return kind + " — " + reason;
    }

    /** Reads back a map written by {@link #toMap}; null when {@code o} is not one. */
    @SuppressWarnings("unchecked")
    public static Abstention fromMap(Object o) {
        if (!(o instanceof Map<?, ?> m) || m.get("kind") == null) {
            return null;
        }
        Object src = m.get("sources");
        List<String> sources = src instanceof List<?> l
                ? l.stream().map(String::valueOf).toList() : List.of();
        return new Abstention(String.valueOf(m.get("kind")), m.get("reason") == null ? null : String.valueOf(m.get("reason")),
                m.get("by") == null ? null : String.valueOf(m.get("by")), sources);
    }
}
