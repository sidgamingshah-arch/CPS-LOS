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
        }
        if (errors != null && !errors.isEmpty()) {
            throw ApiException.badRequest(masterType + " '" + recordKey + "': " + HumanText.list(errors));
        }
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
