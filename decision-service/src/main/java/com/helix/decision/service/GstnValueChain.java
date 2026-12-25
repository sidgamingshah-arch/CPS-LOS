package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.decision.client.IntelReadClient;
import com.helix.decision.client.IntelReadClient.Read;
import com.helix.decision.client.IntelReadClient.Upstream;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * U3 lane c: the borrower's GST trading parties (customers and suppliers) as a third governed source of value-chain lead
 * candidates (F4), read ONLY when {@code OPPORTUNITY_SCORING.valueChainLeads.sources} lists {@code GSTN}. The source is
 * origination-service's current GSTN record for the counterparty ({@code GET /api/external-data/counterparties/{ref}}):
 * <ul>
 *   <li>nothing landed: NOT_STATED; the provider's stated absence: NO_RECORD; the read failed: NOT_STATED with the
 *       upstream's reason, marked unreadable — never silently skipped;</li>
 *   <li>a record past its refresh policy: STALE, no candidate (an old trading list is not a lead source);</li>
 *   <li>a record whose GSTIN is not the counterparty's own (or the counterparty states none): GSTN_SUBJECT_MISMATCH, no
 *       candidate;</li>
 *   <li>otherwise READ: every listed party whose share of its relation's listed taxable value, in its own currency, is at
 *       least {@code gstnMinSharePct} (when set) and whose GSTIN is not already a counterparty's.</li>
 * </ul>
 * No GSTIN of a party leaves this class: not in a name, an evidence text, a view or a trail. Nothing contacts anyone.
 */
public class GstnValueChain {

    public static final String SOURCE = "GSTN";

    private final IntelReadClient reads;

    public GstnValueChain(IntelReadClient reads) {
        this.reads = reads;
    }

    /** The source's state for one counterparty, and the names it yields by relation (name → evidence). */
    public record Result(String state, String reason, Object recordId, boolean unreadable,
                         Map<String, Map<String, String>> names) {
        public Map<String, Object> view(String counterpartyRef) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("sourceCounterpartyRef", counterpartyRef);
            m.put("source", SOURCE);
            m.put("state", state);
            if (reason != null) m.put("reason", reason);
            if (recordId != null) m.put("recordId", recordId);
            if (unreadable) m.put("unreadable", true);
            return m;
        }
    }

    /** The GSTINs the book's counterparties state, upper-cased (from the list the caller already read). */
    public static Set<String> knownGstins(JsonNode counterparties) {
        Set<String> out = new HashSet<>();
        if (counterparties == null) return out;
        for (JsonNode c : counterparties) {
            String g = MemoryText.text(c, "gstin");
            if (g != null && !g.isBlank()) out.add(g.strip().toUpperCase(Locale.ROOT));
        }
        return out;
    }

    /**
     * @param ref          the counterparty reference
     * @param ownGstin     the counterparty's own GSTIN (null when it states none)
     * @param minSharePct  the policy's {@code gstnMinSharePct}, or null
     * @param knownGstins  GSTINs already held by a counterparty (never a candidate)
     */
    public Result names(String ref, String ownGstin, Double minSharePct, Set<String> knownGstins) {
        Map<String, Map<String, String>> out = new LinkedHashMap<>();
        out.put("CUSTOMER", new LinkedHashMap<>());
        out.put("SUPPLIER", new LinkedHashMap<>());
        Read r = reads.get(Upstream.ORIGINATION, "/api/external-data/counterparties/{r}", ref);
        if (!r.ok()) {
            return new Result("NOT_STATED", "the GSTN record could not be read: " + r.reason(), null, !r.notFound(), out);
        }
        JsonNode dom = null;
        for (JsonNode d : r.body().path("domains")) if (SOURCE.equals(MemoryText.text(d, "domain"))) dom = d;
        if (dom == null || !"STATED".equals(MemoryText.text(dom, "state")) || !dom.path("record").isObject()) {
            String why = dom == null ? null : MemoryText.text(dom, "reason");
            return new Result("NOT_STATED", "no GSTN record has landed for " + ref + (why == null ? "" : " (" + why + ")"),
                    null, false, out);
        }
        JsonNode rec = dom.path("record");
        Object id = rec.path("id").isNumber() ? rec.path("id").asLong() : MemoryText.text(rec, "id");
        if ("NO_RECORD".equals(MemoryText.text(rec, "resultStatus"))) {
            return new Result("NO_RECORD", "the GSTN provider states it holds no record for " + ref, id, false, out);
        }
        String fresh = MemoryText.text(rec.path("freshness"), "status");
        if (!"FRESH".equals(fresh)) {
            return new Result("STALE", "the GSTN record is " + (fresh == null ? "NOT_STATED" : fresh) + " against its refresh"
                    + " policy; an old trading list is not a lead source", id, false, out);
        }
        String recordGstin = MemoryText.text(rec.path("data"), "gstin");
        if (ownGstin == null || ownGstin.isBlank() || recordGstin == null
                || !recordGstin.strip().equalsIgnoreCase(ownGstin.strip())) {
            return new Result("GSTN_SUBJECT_MISMATCH", ownGstin == null || ownGstin.isBlank()
                    ? "the counterparty states no GSTIN, so the GSTN record cannot be shown to be its own"
                    : "the GSTN record is for another GSTIN than the counterparty's own", id, false, out);
        }
        JsonNode parties = rec.path("data").path("counterparties");
        if (!parties.isArray()) {
            // a GSTN record carrying no trading-party list (e.g. a wire-mapped returns answer) states no parties: never
            // read as "no parties"
            return new Result("NOT_STATED", "the GSTN record for " + ref + " lists no trading parties", id, false, out);
        }
        String provider = MemoryText.text(rec, "providerCode");
        String fetched = MemoryText.text(rec, "fetchedAt");
        String day = fetched == null ? "an unstated day" : fetched.substring(0, Math.min(10, fetched.length()));
        // the listed taxable value per relation, per currency (never summed across currencies), and each party aggregated
        // across its period rows by (relation, currency, GSTIN) before it is compared (round 2, c-vc-4)
        Map<String, BigDecimal> totals = new LinkedHashMap<>();
        Map<String, Party> agg = new LinkedHashMap<>();
        for (JsonNode p : parties) {
            String rel = MemoryText.text(p, "relation");
            String cur = MemoryText.text(p, "currency");
            BigDecimal v = value(p);
            if (rel == null || v == null) continue;
            totals.merge(rel + "|" + cur, v, BigDecimal::add);
            String name = MemoryText.text(p, "legalName");
            String gstin = MemoryText.text(p, "gstin");
            String g = gstin == null ? null : gstin.strip().toUpperCase(Locale.ROOT);
            String key = rel + "|" + cur + "|" + (g == null ? "name:" + (name == null ? "" : name.strip()) : g);
            Party a = agg.get(key);
            String from = MemoryText.text(p, "periodFrom");
            String to = MemoryText.text(p, "periodTo");
            if (a == null) {
                agg.put(key, new Party(rel, cur, g, name, v, from, to));
            } else {
                agg.put(key, new Party(rel, cur, g, a.name(), a.value().add(v), min(a.from(), from), max(a.to(), to)));
            }
        }
        for (Party a : agg.values()) {
            if (!out.containsKey(a.relation()) || a.name() == null || a.name().isBlank()) continue;
            if (a.gstin() != null && knownGstins.contains(a.gstin())) continue;
            BigDecimal total = totals.get(a.relation() + "|" + a.currency());
            String rel = a.relation().toLowerCase(Locale.ROOT);
            String head = "GST returns record " + id + " from " + provider + ", fetched " + day + ": " + rel + " of " + ref + ", ";
            String span = a.from() + "–" + a.to();
            String evidence;
            if (total == null || total.signum() <= 0) {
                if (minSharePct != null) continue;   // a share against a governed floor cannot be stated over a 0 total
                evidence = head + "share not stated (the listed " + rel + " taxable value is 0), " + span;
            } else {
                // compared exactly (value × 100 against total × floor): a party one minor unit under the floor never
                // rounds up into it (round 2, c-vc-5); the share is rounded only for the evidence text
                if (minSharePct != null && a.value().multiply(BigDecimal.valueOf(100))
                        .compareTo(total.multiply(BigDecimal.valueOf(minSharePct))) < 0) continue;
                BigDecimal share = a.value().multiply(BigDecimal.valueOf(100)).divide(total, 2, RoundingMode.HALF_UP);
                evidence = head + share.stripTrailingZeros().toPlainString() + "% of listed " + rel + " taxable value "
                        + (a.currency() == null ? "" : "in " + a.currency() + " ") + span;
            }
            out.get(a.relation()).putIfAbsent(a.name().strip(), MemoryText.cut(evidence, 1000));
        }
        return new Result("READ", null, id, false, out);
    }

    private record Party(String relation, String currency, String gstin, String name, BigDecimal value, String from,
                         String to) {
    }

    private static String min(String a, String b) {
        return a == null ? b : b == null ? a : a.compareTo(b) <= 0 ? a : b;
    }

    private static String max(String a, String b) {
        return a == null ? b : b == null ? a : a.compareTo(b) >= 0 ? a : b;
    }

    private static BigDecimal value(JsonNode p) {
        JsonNode v = p.path("taxableValue");
        return v.isNumber() ? v.decimalValue() : null;
    }
}
