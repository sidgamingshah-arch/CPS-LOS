package com.helix.config.service;

import com.helix.common.policy.ReasonCodes;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Map;

/**
 * The payload gate for the decisioning masters of Theme K / H (lane a): the reason-code lists
 * ({@code DECLINE_REASON}, {@code RETURN_REASON}, {@code AMENDMENT_REASON}), {@code ELIGIBILITY_POLICY} and
 * {@code AUTO_DECISION_SUSPENSION}, and a DOC_TEMPLATE_MASTER's {@code variants} (a closed selector naming only the
 * keys the document generator evaluates). Refused 400, naming the record, at maker submit and again at approval. A
 * no-op for every other master type.
 */
@Component
public class DecisioningMasterValidator {

    private final MasterDataService masters;

    public DecisioningMasterValidator(MasterDataService masters) {
        this.masters = masters;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        List<String> errors = null;
        if (ReasonCodes.isReasonList(masterType)) {
            errors = ReasonCodes.problems(masterType, recordKey, payload);
            if (errors.isEmpty()) errors = customerTextLanguages(masterType, recordKey, payload);
        } else if (com.helix.common.eligibility.EligibilityPolicySchema.TYPE.equalsIgnoreCase(masterType)) {
            errors = com.helix.common.eligibility.EligibilityPolicySchema.problems(payload, declineCodes());
        } else if (com.helix.common.autodecision.AutoDecisionPolicyValidator.SUSPENSION_TYPE.equalsIgnoreCase(masterType)) {
            // H.5: retired, absorbed into AUTO_DECISION_CONTROL (V2.160) — one source of truth for a suspension.
            throw ApiException.badRequest(masterType + " '" + recordKey + "': AUTO_DECISION_SUSPENSION is retired."
                    + " Suspend through the automated-decision kill switch (AUTO_DECISION_CONTROL: decision-service"
                    + " /api/auto-decision/control), where one CRO or Head of Credit suspends at once and resuming is"
                    + " maker-checker");
        } else if (com.helix.common.autodecision.AutoDecisionPolicyValidator.CONTROL_TYPE.equalsIgnoreCase(masterType)) {
            // H.5: never through the generic maker-checker path — suspension is one person and takes effect at once
            // under the route lock, resumption is a role-gated maker-checker; both only through the kill switch.
            throw ApiException.badRequest(masterType + " '" + recordKey + "': the kill switch is written only through"
                    + " decision-service /api/auto-decision/control (suspend: one CRO or Head of Credit; resume: a"
                    + " request and a different person's approval), never as a generic master record");
        } else if ("DOC_TEMPLATE_MASTER".equalsIgnoreCase(masterType)) {
            errors = variantProblems(payload);
        }
        if (errors != null && !errors.isEmpty()) {
            throw ApiException.badRequest(masterType + " '" + recordKey + "': " + HumanText.list(errors));
        }
    }

    /**
     * Theme K: a DOC_TEMPLATE_MASTER's optional first-match {@code variants} — each an object with a non-blank
     * {@code id}, a well-formed CLOSED {@code when} selector (absent = a catch-all) naming only keys the generator can
     * evaluate (never {@code schemes} / {@code sectors}: the deal envelope it reads states neither, so such a variant
     * would never match) and a {@code clauses} list. A template with no {@code variants} (every shipped one) is not
     * inspected.
     */
    static List<String> variantProblems(Map<String, Object> payload) {
        List<String> out = new java.util.ArrayList<>();
        if (payload == null || !payload.containsKey("variants")) return out;
        if (!(payload.get("variants") instanceof List<?> list)) {
            out.add("variants must be a list");
            return out;
        }
        java.util.Set<String> ids = new java.util.HashSet<>();
        for (int i = 0; i < list.size(); i++) {
            String path = "variants[" + i + "]";
            if (!(list.get(i) instanceof Map<?, ?> v)) {
                out.add(path + " must be an object");
                continue;
            }
            Object id = v.get("id");
            if (!(id instanceof String s) || s.isBlank()) out.add(path + ".id must be a non-blank string");
            else if (!ids.add(s)) out.add(path + ".id '" + s + "' is used twice");
            out.addAll(com.helix.common.policy.DealSelector.closedProblems(v.get("when"), path + ".when"));
            if (v.get("when") instanceof Map<?, ?> when) {
                for (Object k : when.keySet()) {
                    if (GENERATOR_UNEVALUABLE_KEYS.contains(String.valueOf(k))) {
                        out.add(path + ".when." + k + " cannot be evaluated by the document generator: the deal facts"
                                + " it reads (origination's deal envelope) state no scheme and no sector, so this"
                                + " variant would never be chosen; name only keys the generator evaluates ("
                                + HumanText.list(generatorKeys()) + ")");
                    }
                }
            }
            if (!(v.get("clauses") instanceof List<?>)) out.add(path + ".clauses must be a list");
        }
        return out;
    }

    /**
     * The {@code DealSelector} keys a DOC_TEMPLATE_MASTER variant may NOT name: decision-service's
     * {@code DocGenService.selectVariant} matches a variant on the deal envelope's jurisdiction, segment, facility types,
     * total proposed amount and currency — the envelope carries no scheme and no sector, so a variant naming either
     * could never match. Every accepted spelling of both dimensions, read from {@code DealSelector} (decision-service's
     * {@code DocGenService.UNEVALUABLE_SELECTOR_KEYS} reads the same), so a new spelling cannot slip past one side. An
     * ACTIVE record approved before this check is not re-judged here: the generator refuses (409
     * {@code TEMPLATE_VARIANT_UNEVALUABLE}) when its first-match walk reaches such a variant.
     */
    static final java.util.Set<String> GENERATOR_UNEVALUABLE_KEYS = java.util.Set.copyOf(java.util.stream.Stream.concat(
            com.helix.common.policy.DealSelector.spellings("schemes").stream(),
            com.helix.common.policy.DealSelector.spellings("sectors").stream()).toList());

    /** The selector keys the document generator evaluates, sorted (so the refusal reads the same on every run). */
    static List<String> generatorKeys() {
        java.util.TreeSet<String> out = new java.util.TreeSet<>();
        for (String k : com.helix.common.policy.DealSelector.keys()) {
            if (!GENERATOR_UNEVALUABLE_KEYS.contains(k)) out.add(k);
        }
        return List.copyOf(out);
    }

    /**
     * Theme O: every {@code customerTexts} language of a DECLINE_REASON must be an ACTIVE, non-default LANGUAGE — or, on a
     * retirement ({@code active: false}), a retired one too, so a code can be retired without deleting its texts once
     * their language is retired. Each text is checked against its language's script either way.
     *
     * <p>U1a: an EXISTING code may also keep, or correct, a text in a retired language that its live record already
     * carries — the live ACTIVE record of that type and key, as {@link MasterDataService#findActive} resolves it (the
     * null-jurisdiction record first, else any ACTIVE one; the gate sees no jurisdiction). Without this, retiring a
     * language would freeze every seeded code that carries a text in it. A language key the live record does not carry,
     * and every key of a NEW code, must still be ACTIVE; the script and shipped-language checks apply throughout.
     */
    private List<String> customerTextLanguages(String masterType, String recordKey, Map<String, Object> payload) {
        List<String> out = new java.util.ArrayList<>();
        if (!ReasonCodes.DECLINE.equalsIgnoreCase(masterType) || payload == null
                || !(payload.get("customerTexts") instanceof Map<?, ?> texts)) return out;
        LanguageMasterValidator languages = new LanguageMasterValidator(masters);
        boolean retiring = Boolean.FALSE.equals(payload.get("active"));
        java.util.Set<String> carried = carriedLanguages(masterType, recordKey);
        for (Object k : texts.keySet()) {
            String lang = String.valueOf(k);
            var rec = (retiring || carried.contains(lang)) ? languages.languageRecord(lang) : languages.activeLanguage(lang);
            if (rec.isEmpty()) {
                out.add("customerTexts." + lang + ": '" + lang + "' is not an active Language (active: "
                        + String.join(", ", languages.activeCodes()) + ")");
            } else if (com.helix.common.lang.ShippedLanguage.is(lang)) {
                out.add("customerTexts." + lang + ": '" + lang + "' is the shipped language; its text is customerText");
            } else if (!String.valueOf(rec.get().get("script")).equals(
                    com.helix.common.lang.LanguageDetector.dominantScript(String.valueOf(texts.get(k))))) {
                out.add("customerTexts." + lang + " is not written in the " + rec.get().get("script") + " script");
            }
        }
        return out;
    }

    /** The {@code customerTexts} languages the live ACTIVE record of this type and key carries (empty for a new code). */
    private java.util.Set<String> carriedLanguages(String masterType, String recordKey) {
        if (recordKey == null || recordKey.isBlank()) return java.util.Set.of();
        return masters.findActive(masterType, recordKey)
                .map(r -> r.getPayload() == null ? null : r.getPayload().get("customerTexts"))
                .filter(t -> t instanceof Map<?, ?>)
                .map(t -> {
                    java.util.Set<String> s = new java.util.HashSet<>();
                    for (Object key : ((Map<?, ?>) t).keySet()) s.add(String.valueOf(key));
                    return s;
                })
                .orElse(java.util.Set.of());
    }

    /** The usable DECLINE_REASON codes, read in-process (the list a policy's reasonCode must name). */
    public java.util.Set<String> declineCodes() {
        java.util.Set<String> out = new java.util.LinkedHashSet<>();
        for (var r : masters.listActive(ReasonCodes.DECLINE)) {
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            if (Boolean.FALSE.equals(p.get("active"))) continue;
            out.add(ReasonCodes.normalise(r.getRecordKey()));
        }
        return out;
    }
}
