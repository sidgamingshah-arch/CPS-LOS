package com.helix.portfolio.cbs;

import com.helix.common.export.CbsEndpointPolicy;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme Q: the ACTIVE {@code CBS_ENDPOINT} records, read STRICTLY from config-service on every use (no cache: a record
 * switched off or retired takes effect on the next pass). Every record is re-validated with helix-common
 * {@link CbsEndpointPolicy} — the master gate's own schema — so a record that fails it is listed with its problems and
 * HELD by the outbox, never sent. An outage throws {@link PortfolioUpstreamClient.UpstreamUnavailable}: the caller
 * sends nothing and says why, never "no endpoints". A CBS endpoint is global: a record carrying a jurisdiction, or two
 * ACTIVE records of one code (two version lines), is {@link #RECORD_AMBIGUOUS} and every row of the code is HELD —
 * never one of them picked silently.
 */
@Component
public class CbsEndpointRegistry {

    /** One record: its policy when valid, else its problems in words. */
    public record Entry(String code, CbsEndpointPolicy policy, String problems, Integer version) {
        public boolean valid() {
            return policy != null;
        }
    }

    /** The problem prefix of a code no single, global ACTIVE record decides. */
    public static final String RECORD_AMBIGUOUS = "RECORD_AMBIGUOUS";

    private final PortfolioUpstreamClient upstream;

    public CbsEndpointRegistry(PortfolioUpstreamClient upstream) {
        this.upstream = upstream;
    }

    /** Every ACTIVE record by code, in record-key order. Throws on an outage. */
    @SuppressWarnings("unchecked")
    public Map<String, Entry> readStrict() {
        List<Map<String, Object>> raw = upstream.getListOrThrow("config", "/api/masters/" + CbsEndpointPolicy.TYPE);
        List<Entry> out = new ArrayList<>();
        Map<String, List<String>> lines = new java.util.TreeMap<>();
        for (Map<String, Object> r : raw) {
            if (r == null) continue;
            if (r.get("status") != null && !"ACTIVE".equals(String.valueOf(r.get("status")))) continue;
            String code = String.valueOf(r.get("recordKey"));
            Object jur = r.get("jurisdiction");
            lines.computeIfAbsent(code, k -> new ArrayList<>())
                    .add(jur == null || String.valueOf(jur).isBlank() ? "the default line" : "jurisdiction " + jur);
            Map<String, Object> payload = r.get("payload") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
            Integer version = r.get("version") instanceof Number n ? n.intValue() : null;
            List<String> problems = CbsEndpointPolicy.problems(code, payload);
            out.add(problems.isEmpty()
                    ? new Entry(code, CbsEndpointPolicy.of(code, payload), null, version)
                    : new Entry(code, null, String.join("; ", problems), version));
        }
        out.sort(java.util.Comparator.comparing(Entry::code));
        Map<String, Entry> byCode = new LinkedHashMap<>();
        for (Entry e : out) byCode.put(e.code(), e);
        for (Map.Entry<String, List<String>> l : lines.entrySet()) {
            List<String> on = l.getValue();
            if (on.size() == 1 && on.get(0).equals("the default line")) continue;
            String why = on.size() > 1
                    ? on.size() + " ACTIVE CBS_ENDPOINT records share the code '" + l.getKey() + "' ("
                            + com.helix.common.web.HumanText.list(on) + ")"
                    : "the ACTIVE CBS_ENDPOINT record '" + l.getKey() + "' is on " + on.get(0);
            byCode.put(l.getKey(), new Entry(l.getKey(), null, RECORD_AMBIGUOUS + ": " + why + "; a CBS endpoint is "
                    + "one global record, so none of them is used and every delivery of the code is held",
                    byCode.get(l.getKey()).version()));
        }
        return byCode;
    }
}
