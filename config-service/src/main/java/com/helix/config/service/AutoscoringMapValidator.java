package com.helix.config.service;

import com.helix.common.model.Enums;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.MasterRecordRepository;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.regex.Pattern;

/**
 * Authoring gate for {@code AUTOSCORING_MAP} — the governed link between a CPS scoring-model
 * question and the Auto-scoring parameter that answers it (module step 3a).
 *
 * <h2>What the map is, and why it is gated</h2>
 * <p>One record per {@code MODEL_DEFINITION} (record key = the definition's record key). Its
 * payload names the Auto-scoring model ({@code autoscoringModel}, e.g. {@code CORP_V1}), which of
 * the deal's document types are sent and as what module {@code doc_type} ({@code docTypeMap}),
 * and, per CPS question key, the module parameter and how each module option code maps onto one
 * of the question's own option LABELS ({@code questions}). risk-service reads it on every
 * {@code /model/suggest}: a mapped question's recommendation comes from Auto-scoring, and every
 * other question falls back to the built-in heuristic, labelled as such.</p>
 *
 * <p>The map can only ever produce a RECOMMENDATION — each one is held out of the composite until
 * a named human adopts it, and a different human confirms — but it decides WHICH recommendation a
 * human is shown, on a questionnaire that can be the rating model of record. So a map that points a
 * question at the wrong thing is refused here, at maker-submit and again at checker-approve, naming
 * every problem. Like its siblings it never repairs a payload.</p>
 *
 * <h2>What is refused</h2>
 * <ol>
 *   <li>A {@code modelKey} that is missing or differs from the record key, a malformed
 *       {@code autoscoringModel}, a non-boolean {@code enabled}.</li>
 *   <li>{@code docTypeMap}: a key that is not a CPS {@code DocumentType}, an IDENTITY document type
 *       ({@code KYC_ID}, {@code UBO}) — personal identification data has no evaluative value for a
 *       credit question and must not be sent to a model — or a module doc type that is not
 *       {@code [a-z0-9_]}. An enabled map with no document type can never answer and is refused.</li>
 *   <li>A question key the ACTIVE definition does not declare, or one that is not a scored, weighted
 *       (&gt; 0), non-iterative DROPDOWN with options. A {@code MODULE}-sourced question is refused
 *       outright: it is a CPS figure of record (a spread ratio, the grade), and Auto-scoring answers
 *       standalone judgemental questions only.</li>
 *   <li>A malformed module parameter code, an option map that is empty, a module option code that is
 *       not {@code [A-Z0-9_]}, or a mapped label that is not one of the question's own options.</li>
 *   <li><b>An inverted map.</b> Module option codes run best-to-worst (A is the strongest answer); the
 *       mapped CPS options' scores must therefore not RISE as the code worsens. A map sending
 *       "D — material concerns" to the top CPS option would otherwise pass every other check.</li>
 *   <li><b>Disagreement with the definition itself.</b> When a MODEL_DEFINITION question declares
 *       its own Auto-scoring provenance ({@code autoscoring: {parameter, options}} — the shape the
 *       planned structure import (REVIEW-ASSESSMENT (f) Phase 2b) carries, and deliberately the same
 *       shape as an entry of this map's {@code questions}), the map must agree with it. Two sources of
 *       truth for one link would otherwise be free to drift; with the same shape the map can be
 *       retired without a data migration once the definition carries the link.</li>
 * </ol>
 *
 * <p>What config cannot see: whether the module parameter is one Auto-scoring will answer for CPS
 * (only qualitative ones are; a numeric or measured parameter is refused by the module itself with
 * 400 {@code not_answerable_here}, and risk-service records that as the built-in fallback's
 * reason). That is the module's own catalogue, and copying it here would be a second one.</p>
 */
@Component
public class AutoscoringMapValidator {

    public static final String AUTOSCORING_MAP = "AUTOSCORING_MAP";
    private static final String MODEL_DEFINITION = "MODEL_DEFINITION";
    private static final String ACTIVE = "ACTIVE";

    private static final Pattern MODULE_MODEL = Pattern.compile("^[A-Z][A-Z0-9_]{1,39}$");
    private static final Pattern MODULE_PARAMETER = Pattern.compile("^[A-Z][A-Z0-9_]{1,59}$");
    private static final Pattern MODULE_OPTION = Pattern.compile("^[A-Z0-9_]{1,10}$");
    private static final Pattern MODULE_DOC_TYPE = Pattern.compile("^[a-z0-9_]{1,60}$");
    /** Identity documents: personal data with no evaluative value for a credit question. */
    private static final Set<String> IDENTITY_DOC_TYPES = Set.of("KYC_ID", "UBO");

    private final MasterRecordRepository masters;

    public AutoscoringMapValidator(MasterRecordRepository masters) {
        this.masters = masters;
    }

    /** No-op for every other master type. Throws 400 naming every problem. */
    @Transactional(readOnly = true)
    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !AUTOSCORING_MAP.equals(masterType.toUpperCase(Locale.ROOT))) return;
        List<String> errors = inspect(recordKey, payload);
        if (!errors.isEmpty()) {
            throw ApiException.badRequest("AUTOSCORING_MAP '" + recordKey + "' rejected — "
                    + errors.size() + " problem(s): " + String.join("; ", errors));
        }
    }

    /** The same rules, as a list of findings (empty when the map is acceptable). Read-only. */
    @Transactional(readOnly = true)
    public List<String> inspect(String recordKey, Map<String, Object> payload) {
        List<String> errors = new ArrayList<>();
        Map<String, Object> body = payload == null ? Map.of() : payload;

        String modelKey = text(body.get("modelKey"));
        if (modelKey == null) {
            errors.add("payload declares no 'modelKey' (the MODEL_DEFINITION record key this map serves)");
        } else if (recordKey != null && !modelKey.equals(recordKey)) {
            errors.add("modelKey '" + modelKey + "' differs from the record key '" + recordKey
                    + "' — the map is looked up by the definition's record key, so the two must agree");
        }
        String moduleModel = text(body.get("autoscoringModel"));
        if (moduleModel == null || !MODULE_MODEL.matcher(moduleModel).matches()) {
            errors.add("autoscoringModel must name an Auto-scoring model code ([A-Z][A-Z0-9_]{1,39}), got '"
                    + moduleModel + "'");
        }
        Object enabledRaw = body.get("enabled");
        if (enabledRaw != null && !(enabledRaw instanceof Boolean)) {
            errors.add("enabled must be true or false");
        }
        boolean enabled = !Boolean.FALSE.equals(enabledRaw);

        Object docRaw = body.get("docTypeMap");
        if (docRaw != null && !(docRaw instanceof Map<?, ?>)) {
            errors.add("docTypeMap must be an object {CPS DocumentType: module doc_type}");
        } else {
            Map<?, ?> docMap = docRaw == null ? Map.of() : (Map<?, ?>) docRaw;
            if (enabled && docMap.isEmpty()) {
                errors.add("docTypeMap is empty — an enabled map sends no document and can never answer");
            }
            for (var e : docMap.entrySet()) {
                String cpsType = String.valueOf(e.getKey());
                String moduleType = e.getValue() == null ? null : String.valueOf(e.getValue());
                if (!isDocumentType(cpsType)) {
                    errors.add("docTypeMap key '" + cpsType + "' is not a CPS DocumentType");
                } else if (IDENTITY_DOC_TYPES.contains(cpsType)) {
                    errors.add("docTypeMap key '" + cpsType + "' is an identity document — personal "
                            + "identification data is not sent to a model to answer a credit question");
                }
                if (moduleType == null || !MODULE_DOC_TYPE.matcher(moduleType).matches()) {
                    errors.add("docTypeMap['" + cpsType + "'] must be a module doc_type ([a-z0-9_]{1,60})");
                }
            }
        }

        Object qRaw = body.get("questions");
        if (!(qRaw instanceof Map<?, ?> questions) || questions.isEmpty()) {
            errors.add("questions must be a non-empty object {CPS question key: {parameter, options}}");
            return errors;
        }
        Map<String, Map<String, Object>> defined = definitionQuestions(recordKey == null ? modelKey : recordKey);
        if (defined == null) {
            errors.add("no ACTIVE MODEL_DEFINITION '" + (recordKey == null ? modelKey : recordKey)
                    + "' to map — publish the definition first");
            return errors;
        }
        for (var e : questions.entrySet()) {
            String key = String.valueOf(e.getKey());
            checkQuestion(key, e.getValue(), defined.get(key), errors);
        }
        return errors;
    }

    @SuppressWarnings("unchecked")
    private void checkQuestion(String key, Object raw, Map<String, Object> q, List<String> errors) {
        if (q == null) {
            errors.add("question '" + key + "' is not declared by the definition");
            return;
        }
        Map<String, Object> source = q.get("source") instanceof Map<?, ?> s ? (Map<String, Object>) s : Map.of();
        if ("MODULE".equalsIgnoreCase(text(source.get("kind")))) {
            errors.add("question '" + key + "' is module-sourced (" + text(source.get("ref")) + "): a "
                    + "module-sourced question is a CPS figure of record; Auto-scoring answers standalone "
                    + "judgemental questions only");
            return;
        }
        String type = text(q.get("type"));
        if (!"DROPDOWN".equalsIgnoreCase(type)) {
            errors.add("question '" + key + "' is " + type + ", not a DROPDOWN — only a closed list of "
                    + "options can take a module option");
            return;
        }
        Map<String, Double> options = optionScores(q);
        if (options.isEmpty()) {
            errors.add("question '" + key + "' has no options to map onto");
            return;
        }
        double weight = q.get("weight") instanceof Number n ? n.doubleValue() : 0;
        if (weight <= 0) {
            errors.add("question '" + key + "' carries no weight, so a mapped answer would score nothing");
        }
        if (!(raw instanceof Map<?, ?> entry)) {
            errors.add("questions['" + key + "'] must be an object {parameter, options}");
            return;
        }
        String parameter = text(entry.get("parameter"));
        if (parameter == null || !MODULE_PARAMETER.matcher(parameter).matches()) {
            errors.add("questions['" + key + "'].parameter must be a module parameter code, got '"
                    + parameter + "'");
        }
        if (!(entry.get("options") instanceof Map<?, ?> optMap) || optMap.isEmpty()) {
            errors.add("questions['" + key + "'].options must be a non-empty object {module option code: CPS label}");
            return;
        }
        // Sorted by module code: A is the strongest answer, so the mapped scores may not rise.
        TreeMap<String, String> byCode = new TreeMap<>();
        for (var o : optMap.entrySet()) {
            String code = String.valueOf(o.getKey());
            String label = o.getValue() == null ? null : String.valueOf(o.getValue());
            if (!MODULE_OPTION.matcher(code).matches()) {
                errors.add("questions['" + key + "'] module option code '" + code + "' is not [A-Z0-9_]{1,10}");
                continue;
            }
            if (label == null || !options.containsKey(label)) {
                errors.add("questions['" + key + "'] maps module option " + code + " to '" + label
                        + "', which is not one of the question's options (" + HumanText.list(options.keySet()) + ")");
                continue;
            }
            byCode.put(code, label);
        }
        String prevCode = null;
        double prev = Double.MAX_VALUE;
        for (var o : byCode.entrySet()) {
            double score = options.get(o.getValue());
            if (score > prev) {
                errors.add("questions['" + key + "'] is inverted: module option " + o.getKey() + " maps to '"
                        + o.getValue() + "' (" + score + "), which scores above option " + prevCode
                        + "'s mapping — module options run best (A) to worst");
            }
            prev = Math.min(prev, score);
            prevCode = o.getKey();
        }
        // Forward compatibility: a definition that declares its own link must be agreed with.
        if (q.get("autoscoring") instanceof Map<?, ?> declared) {
            String declaredParam = text(declared.get("parameter"));
            if (declaredParam != null && parameter != null && !declaredParam.equals(parameter)) {
                errors.add("question '" + key + "' declares Auto-scoring parameter " + declaredParam
                        + " in the definition, but the map says " + parameter);
            }
            if (declared.get("options") instanceof Map<?, ?> declaredOpts && !declaredOpts.isEmpty()) {
                Map<String, String> want = new TreeMap<>();
                declaredOpts.forEach((k, v) -> want.put(String.valueOf(k), v == null ? null : String.valueOf(v)));
                if (!want.equals(byCode)) {
                    errors.add("question '" + key + "' declares option mapping " + optionMapping(want)
                            + " in the definition, but the map says " + optionMapping(byCode));
                }
            }
        }
    }

    /** label -> score for a DROPDOWN, inline or from its option master (payload.label, else recordKey). */
    private Map<String, Double> optionScores(Map<String, Object> q) {
        Map<String, Double> out = new LinkedHashMap<>();
        String fromMaster = text(q.get("optionsFromMaster"));
        if (fromMaster != null) {
            for (MasterRecord r : masters.findByMasterTypeAndStatusOrderByRecordKeyAsc(fromMaster, ACTIVE)) {
                Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
                Object label = p.getOrDefault("label", r.getRecordKey());
                out.put(String.valueOf(label), p.get("score") instanceof Number n ? n.doubleValue() : 0.0);
            }
            return out;
        }
        if (q.get("options") instanceof List<?> list) {
            for (Object o : list) {
                if (o instanceof Map<?, ?> m && m.get("label") != null) {
                    out.put(String.valueOf(m.get("label")),
                            m.get("score") instanceof Number n ? n.doubleValue() : 0.0);
                }
            }
        }
        return out;
    }

    /** key -> question map of the ACTIVE definition (default record first), or null when none. */
    @SuppressWarnings("unchecked")
    private Map<String, Map<String, Object>> definitionQuestions(String key) {
        if (key == null) return null;
        MasterRecord def = masters
                .findFirstByMasterTypeAndRecordKeyAndJurisdictionIsNullAndStatusOrderByVersionDesc(
                        MODEL_DEFINITION, key, ACTIVE)
                .orElseGet(() -> masters.findFirstByMasterTypeAndRecordKeyAndStatusOrderByVersionDesc(
                        MODEL_DEFINITION, key, ACTIVE).orElse(null));
        if (def == null || def.getPayload() == null) return null;
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        if (def.getPayload().get("sections") instanceof List<?> sections) {
            for (Object so : sections) {
                if (!(so instanceof Map<?, ?> s) || !(s.get("questions") instanceof List<?> qs)) continue;
                for (Object qo : qs) {
                    if (qo instanceof Map<?, ?> q && q.get("key") != null) {
                        out.putIfAbsent(String.valueOf(q.get("key")), (Map<String, Object>) q);
                    }
                }
            }
        }
        return out;
    }

    private static boolean isDocumentType(String name) {
        try {
            Enums.DocumentType.valueOf(name);
            return true;
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }

    /** {@code A → Low, B → High}: a module-option mapping as a reader writes it, never a Map toString. */
    private static String optionMapping(Map<String, String> m) {
        if (m == null || m.isEmpty()) return "(none)";
        java.util.List<String> parts = new java.util.ArrayList<>();
        m.forEach((k, v) -> parts.add(k + " → " + v));
        return String.join(", ", parts);
    }
}
