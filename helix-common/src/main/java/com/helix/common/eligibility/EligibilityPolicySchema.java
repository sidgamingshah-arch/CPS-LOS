package com.helix.common.eligibility;

import com.helix.common.policy.DealSelector;
import com.helix.common.policy.PolicyCondition;
import com.helix.common.taxonomy.StandardRatios;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The ELIGIBILITY_POLICY master (BDB H.1): one record per product / scheme eligibility policy,
 * jurisdiction-scoped, maker-checker like every master. One schema, run by config-service at
 * submit and approval (400) and again by the evaluator before it reads a record.
 *
 * <pre>{
 *   "label": "SME standard term-lending eligibility",
 *   "priority": 100,                       // lower is tried first; ties by record key
 *   "scope": { "segments": ["SME"] },      // a DealSelector; absent = every deal of the jurisdiction
 *   "rules": [
 *     { "id": "MAX_AMOUNT", "label": "Within the product maximum", "severity": "HARD",
 *       "fact": "requestedAmount", "op": "LTE", "value": 5000000, "reasonCode": "DR_ELIGIBILITY" },
 *     { "id": "TENOR", "label": "Tenor within 84 months", "severity": "SOFT",
 *       "fact": "tenorMonths", "op": "LTE", "value": 84 }
 *   ],
 *   "illustrative": true
 * }</pre>
 *
 * <p>A HARD rule names the DECLINE_REASON code a failure would carry; a SOFT rule's failure is an
 * exception a named person other than the RM of record may override with a reason.</p>
 */
public final class EligibilityPolicySchema {

    public static final String TYPE = "ELIGIBILITY_POLICY";

    /** The closed fact vocabulary: what origination holds of record for an application. */
    public static final Map<String, PolicyCondition.Kind> FACTS;

    static {
        Map<String, PolicyCondition.Kind> f = new LinkedHashMap<>();
        f.put("requestedAmount", PolicyCondition.Kind.NUMBER);
        f.put("tenorMonths", PolicyCondition.Kind.NUMBER);
        f.put("collateralValue", PolicyCondition.Kind.NUMBER);
        f.put("collateralCover", PolicyCondition.Kind.NUMBER);
        f.put("facilityCount", PolicyCondition.Kind.NUMBER);
        f.put("jurisdiction", PolicyCondition.Kind.TEXT);
        f.put("segment", PolicyCondition.Kind.TEXT);
        f.put("sector", PolicyCondition.Kind.TEXT);
        f.put("facilityType", PolicyCondition.Kind.TEXT);
        f.put("currency", PolicyCondition.Kind.TEXT);
        f.put("scheme", PolicyCondition.Kind.TEXT);
        f.put("collateralType", PolicyCondition.Kind.TEXT);
        f.put("secured", PolicyCondition.Kind.BOOLEAN);
        f.put("spreadConfirmed", PolicyCondition.Kind.BOOLEAN);
        // Ratios of a CONFIRMED spread only (the evaluator's caller leaves them absent otherwise).
        for (String k : StandardRatios.KEYS) f.put("ratio." + k, PolicyCondition.Kind.NUMBER);
        FACTS = Collections.unmodifiableMap(f);
    }

    public static final Set<String> SEVERITIES = Set.of("HARD", "SOFT");

    private EligibilityPolicySchema() {
    }

    /**
     * Problems of one payload (empty = valid). {@code declineCodes} is the set of usable
     * DECLINE_REASON codes (null = not checked, e.g. when the list cannot be read).
     */
    public static List<String> problems(Map<String, Object> payload, Collection<String> declineCodes) {
        List<String> out = new ArrayList<>();
        if (payload == null) {
            out.add("payload is required");
            return out;
        }
        Object label = payload.get("label");
        if (label == null || String.valueOf(label).isBlank()) out.add("label is required");
        if (payload.containsKey("priority") && !(payload.get("priority") instanceof Number)) {
            out.add("priority must be a number");
        }
        out.addAll(DealSelector.problems(payload.get("scope"), "scope"));
        if (!(payload.get("rules") instanceof List<?> rules) || rules.isEmpty()) {
            out.add("rules must be a non-empty list");
            return out;
        }
        Set<String> ids = new HashSet<>();
        Set<String> codes = declineCodes == null ? null : upper(declineCodes);
        for (int i = 0; i < rules.size(); i++) {
            String path = "rules[" + i + "]";
            if (!(rules.get(i) instanceof Map<?, ?> r)) {
                out.add(path + " must be an object");
                continue;
            }
            String id = r.get("id") == null ? "" : String.valueOf(r.get("id")).trim();
            if (!id.matches("[A-Za-z0-9_\\-]{1,60}")) out.add(path + ".id is required (letters, digits, _ or -)");
            else if (!ids.add(id.toUpperCase(Locale.ROOT))) out.add(path + ".id '" + id + "' is repeated");
            if (r.get("label") == null || String.valueOf(r.get("label")).isBlank()) out.add(path + ".label is required");
            String sev = r.get("severity") == null ? "" : String.valueOf(r.get("severity")).trim().toUpperCase(Locale.ROOT);
            if (!SEVERITIES.contains(sev)) out.add(path + ".severity must be HARD or SOFT");
            out.addAll(PolicyCondition.problems(r, path, FACTS));
            Object rc = r.get("reasonCode");
            if ("HARD".equals(sev) && (rc == null || String.valueOf(rc).isBlank())) {
                out.add(path + ".reasonCode is required on a HARD rule (a DECLINE_REASON code)");
            }
            if (rc != null && !String.valueOf(rc).isBlank() && codes != null
                    && !codes.contains(String.valueOf(rc).trim().toUpperCase(Locale.ROOT))) {
                out.add(path + ".reasonCode '" + rc + "' is not an active DECLINE_REASON");
            }
        }
        return out;
    }

    private static Set<String> upper(Collection<String> in) {
        Set<String> out = new HashSet<>();
        for (String s : in) if (s != null) out.add(s.trim().toUpperCase(Locale.ROOT));
        return out;
    }
}
