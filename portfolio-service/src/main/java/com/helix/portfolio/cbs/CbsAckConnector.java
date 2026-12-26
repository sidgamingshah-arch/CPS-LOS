package com.helix.portfolio.cbs;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme Q (Q4): maps a {@code helix.cbs.ack/1} payload to {@link Canonical.CbsAcknowledgement}. Closed: an unknown
 * key, a missing required key, a status other than ACK / NACK or a negative count is 400 listing every problem.
 */
@Component
public class CbsAckConnector implements Connector<Map<String, Object>, Canonical.CbsAcknowledgement> {

    static final Set<String> KEYS = Set.of("endpointCode", "deliveryId", "idempotencyKey", "status", "cbsReference",
            "recordsAccepted", "recordsRejected", "errors");

    @Override
    public SourceSystem source() {
        return SourceSystem.CORE_BANKING;
    }

    @Override
    public List<String> validate(Map<String, Object> raw) {
        return List.of();
    }

    @Override
    @SuppressWarnings("unchecked")
    public Canonical.CbsAcknowledgement map(Map<String, Object> raw, Provenance provenance) {
        List<String> problems = new ArrayList<>();
        if (raw == null) throw ApiException.badRequest("the acknowledgement payload is required");
        raw.keySet().stream().filter(k -> !KEYS.contains(k)).sorted()
                .forEach(k -> problems.add("unknown key '" + k + "'"));
        String endpoint = text(raw, "endpointCode", true, problems);
        Long deliveryId = null;
        Object d = raw.get("deliveryId");
        if (d instanceof Integer || d instanceof Long) deliveryId = ((Number) d).longValue();
        else problems.add("deliveryId is required (a whole number)");
        String key = text(raw, "idempotencyKey", true, problems);
        String status = text(raw, "status", true, problems);
        if (status != null) {
            status = status.toUpperCase(Locale.ROOT);
            if (!status.equals("ACK") && !status.equals("NACK")) {
                problems.add("status must be ACK or NACK (got '" + raw.get("status") + "')");
            }
        }
        String ref = text(raw, "cbsReference", false, problems);
        Integer acc = count(raw, "recordsAccepted", problems);
        Integer rej = count(raw, "recordsRejected", problems);
        List<Map<String, Object>> errors = null;
        Object e = raw.get("errors");
        if (e != null) {
            if (e instanceof List<?> l && l.stream().allMatch(x -> x instanceof Map<?, ?>)) {
                errors = new ArrayList<>();
                for (Object x : l) errors.add(new LinkedHashMap<>((Map<String, Object>) x));
            } else {
                problems.add("errors must be a list of objects");
            }
        }
        if (!problems.isEmpty()) {
            throw ApiException.badRequest("CBS acknowledgement refused — " + problems.size() + " problem(s): "
                    + String.join("; ", problems));
        }
        return new Canonical.CbsAcknowledgement(endpoint, deliveryId, key, status, ref, acc, rej, errors);
    }

    private static String text(Map<String, Object> raw, String k, boolean required, List<String> problems) {
        Object v = raw.get(k);
        if (v instanceof String s && !s.isBlank()) return s.strip();
        if (v == null && !required) return null;
        problems.add(k + (required ? " is required (text)" : " must be text"));
        return null;
    }

    private static Integer count(Map<String, Object> raw, String k, List<String> problems) {
        Object v = raw.get(k);
        if (v == null) return null;
        if ((v instanceof Integer || v instanceof Long) && ((Number) v).longValue() >= 0
                && ((Number) v).longValue() <= Integer.MAX_VALUE) {
            return ((Number) v).intValue();
        }
        problems.add(k + " must be a whole number, 0 or more");
        return null;
    }
}
