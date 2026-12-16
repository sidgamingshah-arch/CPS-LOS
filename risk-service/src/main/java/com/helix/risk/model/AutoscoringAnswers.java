package com.helix.risk.model;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * What the Auto-scoring module said about a deal's mapped questions on one {@code /model/suggest} —
 * or why it was not asked, or could not answer (module step 3a). Pure values: no I/O.
 *
 * <p>{@link #outcome(String)} is the ONE rule deciding, per question, whether the recommendation comes
 * from Auto-scoring or from the built-in heuristic, and why. The built-in heuristic is the labelled
 * offline fallback for a mapped question the module could not answer, and the only recommender for an
 * unmapped one. A fallback reason is {@code "CODE"} or {@code "CODE: detail"}; the codes are listed in
 * {@link Reason}.</p>
 */
public final class AutoscoringAnswers {

    /** How far the module got on this suggest. */
    public enum Status {
        /** No AUTOSCORING_MAP for the deal's model: the legacy path, exactly (nothing recorded). */
        NOT_MAPPED,
        /** A map exists but the module was not asked (disabled, no document, config down, ...). */
        NOT_CONSULTED,
        /** The module could not be reached. */
        UNREACHABLE,
        /** The module did not answer within the read timeout. */
        TIMEOUT,
        /** The module answered with a refusal (4xx/5xx), or an unreadable body. */
        REFUSED,
        /** The module answered; per-question outcomes follow from its answers. */
        CONSULTED
    }

    /** Fallback reason codes, as written on the run, the row rationale and the view. */
    public static final class Reason {
        public static final String UNMAPPED = "UNMAPPED";
        public static final String MAPPING_INVALID_TARGET = "MAPPING_INVALID_TARGET";
        public static final String OPTION_UNMAPPED = "OPTION_UNMAPPED";
        public static final String MODULE_NO_ANSWER = "MODULE_NO_ANSWER";
        public static final String MODULE_KIND_REFUSED = "MODULE_KIND_REFUSED";
        public static final String MODULE_UNREACHABLE = "MODULE_UNREACHABLE";
        public static final String MODULE_TIMEOUT = "MODULE_TIMEOUT";
        public static final String MODULE_REFUSED = "MODULE_REFUSED";
        public static final String NO_DOCUMENTS = "NO_DOCUMENTS";
        public static final String NO_MAPPED_QUESTIONS = "NO_MAPPED_QUESTIONS";
        public static final String MAPPING_DISABLED = "MAPPING_DISABLED";
        public static final String MAPPING_UNAVAILABLE = "MAPPING_UNAVAILABLE";
        public static final String DOCUMENTS_UNAVAILABLE = "DOCUMENTS_UNAVAILABLE";
        public static final String MODEL_CHANGED = "MODEL_CHANGED";

        private Reason() { }
    }

    /** The only module parameter kind whose answer CPS accepts (the module refuses the rest too). */
    public static final String ANSWERABLE_KIND = "ai_qualitative";
    private static final int DETAIL_MAX = 300;

    /** The AUTOSCORING_MAP record in play. */
    public record MapRef(String recordKey, int version, String jurisdiction, String moduleModel) { }

    /** One mapped question: the module parameter, and module option code -> CPS option label. */
    public record QuestionMap(String parameter, Map<String, String> options) { }

    /** The module's run, as it reported it. */
    public record ModuleRun(String caseId, String assessmentRunId, String extractionRunId,
                            String assessmentClient, boolean clientCallsAModel, boolean modelCalled,
                            boolean replayed, String moduleModelCode, Integer moduleModelVersion,
                            String moduleConfigHash, Map<String, Object> extraction) { }

    /** One module answer. {@code foreignCitations} counts citations naming a document CPS never sent. */
    public record ModuleAnswer(String parameter, String kind, String state, String optionCode,
                               String optionDescription, String rationale, Double confidence,
                               boolean modelCalled, List<Map<String, Object>> citations,
                               List<String> failures, List<String> reviewReasons,
                               int foreignCitations) { }

    /**
     * The per-question verdict. {@code autoscoring} true: {@code value} is the mapped CPS label and
     * {@code answer} the module's answer. False: the built-in heuristic recommends, for {@code reason}.
     */
    public record Outcome(boolean autoscoring, String value, String reasonCode, String reason,
                          QuestionMap mapping, ModuleAnswer answer) {

        public Outcome asBuiltIn(String code, String detail) {
            return builtIn(code, detail, mapping, answer);
        }
    }

    private final Status status;
    private final String runReason;
    private final String modelKey;
    private final int modelVersion;
    private final MapRef map;
    private final Map<String, QuestionMap> questions;
    private final Map<String, String> ineligible;
    private final ModuleRun run;
    private final Map<String, ModuleAnswer> byParameter;
    private final List<Map<String, Object>> documentsSent;
    private final List<Map<String, Object>> documentsWithheld;
    private final String packageSha256;

    public AutoscoringAnswers(Status status, String runReason, String modelKey, int modelVersion,
                              MapRef map, Map<String, QuestionMap> questions, Map<String, String> ineligible,
                              ModuleRun run, Map<String, ModuleAnswer> byParameter,
                              List<Map<String, Object>> documentsSent,
                              List<Map<String, Object>> documentsWithheld, String packageSha256) {
        this.status = status;
        this.runReason = runReason;
        this.modelKey = modelKey;
        this.modelVersion = modelVersion;
        this.map = map;
        this.questions = questions == null ? Map.of() : questions;
        this.ineligible = ineligible == null ? Map.of() : ineligible;
        this.run = run;
        this.byParameter = byParameter == null ? Map.of() : byParameter;
        this.documentsSent = documentsSent == null ? List.of() : documentsSent;
        this.documentsWithheld = documentsWithheld == null ? List.of() : documentsWithheld;
        this.packageSha256 = packageSha256;
    }

    /** No AUTOSCORING_MAP for this definition: suggest behaves exactly as it did before step 3a. */
    public static AutoscoringAnswers notMapped(String modelKey, int modelVersion) {
        return new AutoscoringAnswers(Status.NOT_MAPPED, null, modelKey, modelVersion, null, null, null,
                null, null, null, null, null);
    }

    /** The same answers, demoted: the module is not to be used on this suite of questions. */
    public AutoscoringAnswers notConsulted(String reason) {
        return new AutoscoringAnswers(status == Status.NOT_MAPPED ? Status.NOT_MAPPED : Status.NOT_CONSULTED,
                status == Status.NOT_MAPPED ? null : reason, modelKey, modelVersion, map, questions,
                ineligible, null, null, documentsSent, documentsWithheld, packageSha256);
    }

    public Status status() { return status; }
    public String runReason() { return runReason; }
    public String modelKey() { return modelKey; }
    public int modelVersion() { return modelVersion; }
    public MapRef map() { return map; }
    public Map<String, QuestionMap> questions() { return questions; }
    public Map<String, String> ineligible() { return ineligible; }
    public ModuleRun run() { return run; }
    public Map<String, ModuleAnswer> byParameter() { return byParameter; }
    public List<Map<String, Object>> documentsSent() { return documentsSent; }
    public List<Map<String, Object>> documentsWithheld() { return documentsWithheld; }
    public String packageSha256() { return packageSha256; }

    /** Whether this suggest leaves a run on file: every status except NOT_MAPPED. */
    public boolean recordable() {
        return status != Status.NOT_MAPPED;
    }

    /**
     * Where {@code questionKey}'s recommendation comes from. {@code null} on the NOT_MAPPED path,
     * which is the pre-step-3a behaviour byte for byte.
     */
    public Outcome outcome(String questionKey) {
        if (status == Status.NOT_MAPPED) return null;
        QuestionMap m = questions.get(questionKey);
        if (m == null) {
            String why = ineligible.get(questionKey);
            return why != null ? builtIn(Reason.MAPPING_INVALID_TARGET, why, null, null)
                    : builtIn(Reason.UNMAPPED, null, null, null);
        }
        if (status != Status.CONSULTED) {
            return builtIn(code(runReason), detail(runReason), m, null);
        }
        ModuleAnswer a = byParameter.get(m.parameter());
        if (a == null) return builtIn(Reason.MODULE_NO_ANSWER, "not returned", m, null);
        if (!ANSWERABLE_KIND.equals(a.kind())) {
            // Defence in depth: the module refuses any other kind itself. A measured or computed
            // figure is CPS's own, so an answer of another kind is never shown as a recommendation.
            return builtIn(Reason.MODULE_KIND_REFUSED, "parameter kind " + a.kind(), m, a);
        }
        if (!"answered".equals(a.state())) {
            String why = a.failures() == null || a.failures().isEmpty() ? a.state()
                    : String.join("; ", a.failures());
            return builtIn(Reason.MODULE_NO_ANSWER, why, m, a);
        }
        if (a.foreignCitations() > 0) {
            return builtIn(Reason.MODULE_NO_ANSWER, "foreign citation: " + a.foreignCitations()
                    + " citation(s) name a document CPS did not send", m, a);
        }
        String label = m.options() == null ? null : m.options().get(a.optionCode());
        if (label == null) {
            return builtIn(Reason.OPTION_UNMAPPED, "module option " + a.optionCode() + " has no CPS label", m, a);
        }
        return new Outcome(true, label, null, null, m, a);
    }

    private static Outcome builtIn(String code, String detail, QuestionMap m, ModuleAnswer a) {
        String d = detail == null || detail.isBlank() ? null
                : (detail.length() <= DETAIL_MAX ? detail : detail.substring(0, DETAIL_MAX - 1) + "…");
        return new Outcome(false, null, code, d == null ? code : code + ": " + d, m, a);
    }

    /** "CODE: detail" -> "CODE". */
    public static String code(String reason) {
        if (reason == null) return null;
        int i = reason.indexOf(':');
        return i < 0 ? reason : reason.substring(0, i);
    }

    private static String detail(String reason) {
        if (reason == null) return null;
        int i = reason.indexOf(':');
        return i < 0 ? null : reason.substring(i + 1).trim();
    }

    /** A reason string with its detail cut to fit ({@code fallback_reason} is 600 characters). */
    public static String reason(String code, String detail) {
        if (detail == null || detail.isBlank()) return code;
        String d = detail.length() <= DETAIL_MAX ? detail : detail.substring(0, DETAIL_MAX - 1) + "…";
        return code + ": " + d;
    }

    /** Defensive copy helper. */
    public static List<Map<String, Object>> copy(List<Map<String, Object>> in) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (in != null) for (Map<String, Object> m : in) out.add(new LinkedHashMap<>(m));
        return out;
    }
}
