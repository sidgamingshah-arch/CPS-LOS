package com.helix.config.service;

import com.helix.common.policy.OpportunityScoringPolicy;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Map;

/**
 * The payload gate for {@code OPPORTUNITY_SCORING} (F4): the factor weights, thresholds, score bands and the
 * value-chain lead switch decision-service's book scorer reads (helix-common {@link OpportunityScoringPolicy}).
 * Refused 400, naming the record, at maker submit and again at approval: an unknown factor, a missing positive factor,
 * positive weights that do not sum to 100, a renewal window, headroom floor or product count out of range, a conduct /
 * EWS penalty without a severity, bands out of order, or a lead switch that is not a plain true / false. A no-op for
 * every other master type.
 */
@Component
public class OpportunityScoringValidator {

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !OpportunityScoringPolicy.MASTER_TYPE.equalsIgnoreCase(masterType)) return;
        List<String> errors = OpportunityScoringPolicy.validate(payload);
        if (!errors.isEmpty()) {
            throw ApiException.badRequest(OpportunityScoringPolicy.MASTER_TYPE + " '" + recordKey + "': "
                    + HumanText.list(errors));
        }
    }
}
