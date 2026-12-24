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
        String provider = MemoryText.text(rec, "providerCode");
        String fetched = MemoryText.text(rec, "fetchedAt");
        String day = fetched == null ? "an unstated day" : fetched.substring(0, Math.min(10, fetched.length()));
        // the listed taxable value per relation, per currency (never summed across currencies)
        Map<String, BigDecimal> totals = new LinkedHashMap<>();
        for (JsonNode p : parties) {
            BigDecimal v = value(p);
            if (v != null) totals.merge(MemoryText.text(p, "relation") + "|" + MemoryText.text(p, "currency"), v, BigDecimal::add);
        }
        for (JsonNode p : parties) {
            String rel = MemoryText.text(p, "relation");
            String name = MemoryText.text(p, "legalName");
            String gstin = MemoryText.text(p, "gstin");
            if (rel == null || !out.containsKey(rel) || name == null || name.isBlank()) continue;
            if (gstin != null && knownGstins.contains(gstin.strip().toUpperCase(Locale.ROOT))) continue;
            BigDecimal v = value(p);
            BigDecimal total = totals.get(rel + "|" + MemoryText.text(p, "currency"));
            if (v == null || total == null || total.signum() <= 0) continue;
            BigDecimal exact = v.multiply(BigDecimal.valueOf(100)).divide(total, 10, RoundingMode.HALF_UP);
            // compared unrounded: a party just under the governed floor never rounds up into it
            if (minSharePct != null && exact.compareTo(BigDecimal.valueOf(minSharePct)) < 0) continue;
            BigDecimal share = exact.setScale(2, RoundingMode.HALF_UP);
            String evidence = "GST returns record " + id + " from " + provider + ", fetched " + day + ": "
                    + rel.toLowerCase(Locale.ROOT) + " of " + ref + ", " + share.stripTrailingZeros().toPlainString()
                    + "% of listed " + rel.toLowerCase(Locale.ROOT) + " taxable value " + MemoryText.text(p, "periodFrom")
                    + "–" + MemoryText.text(p, "periodTo");
            out.get(rel).putIfAbsent(name.strip(), MemoryText.cut(evidence, 1000));
        }
        return new Result("READ", null, id, false, out);
    }

    private static BigDecimal value(JsonNode p) {
        JsonNode v = p.path("taxableValue");
        return v.isNumber() ? v.decimalValue() : null;
    }
}
