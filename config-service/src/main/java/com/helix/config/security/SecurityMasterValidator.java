package com.helix.config.security;

import com.helix.common.security.LoginPolicy;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Map;

/**
 * The payload gate for the Theme R masters: {@code LOGIN_POLICY} ({@link LoginPolicy#problems}) and
 * {@code API_CLIENT} ({@link ApiClientService#problems}). Refused 400 naming the record, at maker submit and again
 * at approval; a no-op for every other type. Both are governance-control types: their maker and checker are
 * access administrators ({@code GovernanceControlAuthority}).
 */
@Component
public class SecurityMasterValidator {

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        List<String> errors = null;
        if (LoginPolicy.TYPE.equalsIgnoreCase(masterType)) errors = LoginPolicy.problems(recordKey, payload);
        else if (ApiClientService.TYPE.equalsIgnoreCase(masterType)) errors = ApiClientService.problems(recordKey, payload);
        if (errors != null && !errors.isEmpty()) {
            throw ApiException.badRequest(masterType.toUpperCase(java.util.Locale.ROOT) + " '" + recordKey + "': "
                    + HumanText.list(errors));
        }
    }
}
