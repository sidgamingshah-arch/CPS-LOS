package com.helix.decision.service;

import com.helix.common.policy.ReasonCodes;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.UpstreamClient;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme K: a reasonCode named on an act must be on its governed list ({@code DECLINE_REASON} on a decline,
 * {@code AMENDMENT_REASON} on a facility amendment). Read STRICTLY outside any transaction: config-service unreachable
 * is a 502 and nothing is recorded; an unknown or inactive code is a 400 naming it. An act naming no code is unchanged.
 */
@Component
public class ReasonCodeGuard {

    private final UpstreamClient upstream;

    public ReasonCodeGuard(UpstreamClient upstream) {
        this.upstream = upstream;
    }

    /** The usable codes of one list (code → payload), read strictly. */
    public Map<String, Map<String, Object>> usable(String type) {
        List<Map<String, Object>> rows = new ArrayList<>();
        for (UpstreamClient.MasterRecordDto m : upstream.mastersStrict(type)) {
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("recordKey", m.recordKey());
            r.put("payload", m.payload());
            rows.add(r);
        }
        return ReasonCodes.usable(rows);
    }

    /**
     * Validates the named codes against {@code type} and returns them normalised (upper case, de-duplicated, in
     * order); null when none was named.
     */
    public List<String> require(String type, List<String> codes, String act) {
        if (codes == null || codes.stream().allMatch(c -> c == null || c.isBlank())) return null;
        Map<String, Map<String, Object>> usable = usable(type);
        List<String> unknown = ReasonCodes.unknown(codes, usable);
        if (!unknown.isEmpty()) {
            throw ApiException.badRequest("REASON_CODE_UNKNOWN: " + HumanText.list(unknown) + " "
                    + (unknown.size() == 1 ? "is" : "are") + " not an active " + type + " code, so " + act
                    + " was not recorded (the governed codes: "
                    + (usable.isEmpty() ? "none" : HumanText.sorted(usable.keySet())) + ")");
        }
        List<String> out = new ArrayList<>();
        for (String c : codes) {
            String n = ReasonCodes.normalise(c);
            if (n != null && !out.contains(n)) out.add(n);
        }
        return out;
    }
}
