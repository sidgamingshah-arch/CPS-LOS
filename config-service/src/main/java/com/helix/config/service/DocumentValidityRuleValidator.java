package com.helix.config.service;

import com.helix.common.dms.integrity.ValidityRules;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

import java.util.Collection;
import java.util.List;
import java.util.Map;

/**
 * The payload gate for {@code DOCUMENT_VALIDITY_RULE} (E1): the rules the document gap report applies, read by
 * helix-common {@link ValidityRules} in every service. Refused 400, naming the record, at maker submit and again at
 * approval: a basis other than REPORT_DATE / EXPIRY_DATE / VALID_UNTIL; a REPORT_DATE rule without a positive
 * {@code maxAgeDays}; a VALID_UNTIL rule whose {@code validityDays} is not positive; a day count over ten years; no
 * date label to read the date beside (a rule that can never find its date reports every document "not assessable");
 * and no keyword at all to recognise the kind. A no-op for every other master type.
 */
@Component
public class DocumentValidityRuleValidator {

    public static final String TYPE = ValidityRules.MASTER_TYPE;
    private static final int MAX_DAYS = 3660;

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (Boolean.FALSE.equals(p.get("active"))) return;   // retiring a kind needs no rule body
        String basis = p.get("basis") == null ? "" : String.valueOf(p.get("basis")).trim();
        if (!List.of("REPORT_DATE", "EXPIRY_DATE", "VALID_UNTIL").contains(basis)) {
            throw bad(recordKey, "basis must be REPORT_DATE, EXPIRY_DATE or VALID_UNTIL");
        }
        Integer maxAge = days(recordKey, p, "maxAgeDays");
        Integer validity = days(recordKey, p, "validityDays");
        days(recordKey, p, "warnWithinDays");
        if ("REPORT_DATE".equals(basis) && maxAge == null) {
            throw bad(recordKey, "a REPORT_DATE rule needs maxAgeDays (how old the report may be)");
        }
        if ("VALID_UNTIL".equals(basis) && validity == null && !nonEmpty(p.get("dateLabels"))) {
            throw bad(recordKey, "a VALID_UNTIL rule needs dateLabels or validityDays");
        }
        if (!nonEmpty(p.get("dateLabels")) && !nonEmpty(p.get("issueDateLabels"))) {
            throw bad(recordKey, "dateLabels is required — the labels the governing date is read beside");
        }
        if (!nonEmpty(p.get("filenameKeywords")) && !nonEmpty(p.get("textKeywords"))) {
            throw bad(recordKey, "filenameKeywords or textKeywords is required — how a document of this kind is recognised");
        }
    }

    private static Integer days(String key, Map<String, Object> p, String field) {
        Object v = p.get(field);
        if (v == null) return null;
        int n;
        try {
            n = v instanceof Number num ? num.intValue() : Integer.parseInt(String.valueOf(v).trim());
        } catch (NumberFormatException e) {
            throw bad(key, field + " must be a whole number of days");
        }
        if (n <= 0 || n > MAX_DAYS) {
            throw bad(key, field + " must be between 1 and " + MAX_DAYS + " days");
        }
        return n;
    }

    private static boolean nonEmpty(Object o) {
        return o instanceof Collection<?> c && c.stream().anyMatch(x -> x != null && !String.valueOf(x).isBlank());
    }

    private static ApiException bad(String key, String why) {
        return ApiException.badRequest(TYPE + " '" + key + "': " + why);
    }
}
