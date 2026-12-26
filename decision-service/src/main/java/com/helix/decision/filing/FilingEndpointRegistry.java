package com.helix.decision.filing;

import com.helix.common.filing.FilingEndpointPolicy;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * U4 lane a: the ACTIVE {@code FILING_ENDPOINT} records, read STRICTLY from config-service on every use (no cache: a
 * record switched off or retired takes effect on the next pass). Every record is re-validated with helix-common
 * {@link FilingEndpointPolicy} — the master gate's own schema — so a record that fails it is listed with its problems
 * and HOLDS every filing it would carry, never sends one. An outage throws {@link ChargeFilingReads.Unavailable}: the
 * caller sends nothing and says why, never "no endpoints". A filing endpoint is global: a record carrying a
 * jurisdiction, or two ACTIVE records of one code, is {@link #RECORD_AMBIGUOUS} and none of them is used.
 */
@Component
public class FilingEndpointRegistry {

    /** One record: its policy when valid, else its problems in words. */
    public record Entry(String code, FilingEndpointPolicy policy, String problems, Integer version,
                        Map<String, Object> raw) {
        public boolean valid() {
            return policy != null;
        }

        public boolean ambiguous() {
            return policy == null && problems != null && problems.startsWith(RECORD_AMBIGUOUS);
        }

        /**
         * Whether a record that decides nothing (invalid or ambiguous) still SAYS it covers this registry kind and
         * jurisdiction in its raw payload: such a record holds a filing it might carry rather than letting another
         * record carry it, so a broken record is never silently routed around.
         */
        public boolean mayCover(String registryKind, String jurisdiction) {
            if (policy != null) return policy.coversRegistry(registryKind, jurisdiction);
            if (raw == null) return false;
            Object kind = raw.get("registryKind");
            Object jur = raw.get("jurisdictions");
            boolean kindHit = kind == null || String.valueOf(kind).strip().equalsIgnoreCase(registryKind);
            boolean jurHit = !(jur instanceof java.util.Collection<?> c) || c.stream()
                    .anyMatch(x -> x != null && String.valueOf(x).strip().equalsIgnoreCase(jurisdiction));
            return kindHit && jurHit;
        }
    }

    public static final String RECORD_AMBIGUOUS = "RECORD_AMBIGUOUS";

    private final ChargeFilingReads reads;

    public FilingEndpointRegistry(ChargeFilingReads reads) {
        this.reads = reads;
    }

    /** Every ACTIVE record by code, in code order. Throws {@link ChargeFilingReads.Unavailable} on an outage. */
    public Map<String, Entry> readStrict() {
        List<Entry> out = new ArrayList<>();
        Map<String, List<String>> lines = new TreeMap<>();
        for (ChargeFilingReads.MasterRow r : reads.masters(FilingEndpointPolicy.TYPE)) {
            if (r == null || r.recordKey() == null) continue;
            if (r.status() != null && !"ACTIVE".equals(r.status())) continue;
            String code = r.recordKey();
            String jur = r.jurisdiction();
            lines.computeIfAbsent(code, k -> new ArrayList<>())
                    .add(jur == null || jur.isBlank() ? "the default line" : "jurisdiction " + jur);
            Map<String, Object> payload = r.payload() == null ? Map.of() : r.payload();
            List<String> problems = FilingEndpointPolicy.problems(code, payload);
            out.add(problems.isEmpty()
                    ? new Entry(code, FilingEndpointPolicy.of(code, payload), null, r.version(), payload)
                    : new Entry(code, null, String.join("; ", problems), r.version(), payload));
        }
        out.sort(java.util.Comparator.comparing(Entry::code));
        Map<String, Entry> byCode = new LinkedHashMap<>();
        for (Entry e : out) byCode.put(e.code(), e);
        for (Map.Entry<String, List<String>> l : lines.entrySet()) {
            List<String> on = l.getValue();
            if (on.size() == 1 && on.get(0).equals("the default line")) continue;
            String why = on.size() > 1
                    ? on.size() + " ACTIVE FILING_ENDPOINT records share the code '" + l.getKey() + "' ("
                            + com.helix.common.web.HumanText.list(on) + ")"
                    : "the ACTIVE FILING_ENDPOINT record '" + l.getKey() + "' is on " + on.get(0);
            byCode.put(l.getKey(), new Entry(l.getKey(), null, RECORD_AMBIGUOUS + ": " + why + "; a filing endpoint "
                    + "is one global record, so none of them is used and every filing it would carry is held",
                    byCode.get(l.getKey()).version(), byCode.get(l.getKey()).raw()));
        }
        return byCode;
    }
}
