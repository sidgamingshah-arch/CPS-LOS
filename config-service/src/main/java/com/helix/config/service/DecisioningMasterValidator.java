package com.helix.config.service;

import com.helix.common.policy.ReasonCodes;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Map;

/**
 * The payload gate for the decisioning masters of Theme K / H (BDB lane a): the reason-code lists
 * ({@code DECLINE_REASON}, {@code RETURN_REASON}, {@code AMENDMENT_REASON}), {@code ELIGIBILITY_POLICY} and
 * {@code AUTO_DECISION_SUSPENSION}. Refused 400, naming the record, at maker submit and again at approval. A no-op for
 * every other master type.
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
        } else if (com.helix.common.eligibility.EligibilityPolicySchema.TYPE.equalsIgnoreCase(masterType)) {
            errors = com.helix.common.eligibility.EligibilityPolicySchema.problems(payload, declineCodes());
        } else if (com.helix.common.autodecision.AutoDecisionPolicyValidator.SUSPENSION_TYPE.equalsIgnoreCase(masterType)) {
            errors = com.helix.common.autodecision.AutoDecisionPolicyValidator.suspensionProblems(payload);
        } else if ("DOC_TEMPLATE_MASTER".equalsIgnoreCase(masterType)) {
            errors = variantProblems(payload);
        }
        if (errors != null && !errors.isEmpty()) {
            throw ApiException.badRequest(masterType + " '" + recordKey + "': " + HumanText.list(errors));
        }
    }

    /**
     * Theme K: a DOC_TEMPLATE_MASTER's optional first-match {@code variants} — each an object with a non-blank
     * {@code id}, a well-formed CLOSED {@code when} selector (absent = a catch-all) and a {@code clauses} list. A
     * template with no {@code variants} (every shipped one) is not inspected.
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
            if (!(v.get("clauses") instanceof List<?>)) out.add(path + ".clauses must be a list");
        }
        return out;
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
