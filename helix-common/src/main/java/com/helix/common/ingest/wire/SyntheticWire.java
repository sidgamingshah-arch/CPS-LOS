package com.helix.common.ingest.wire;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.ingest.ExternalData;

import java.math.BigDecimal;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The common envelope of the four SYNTHETIC reference wire shapes (U3 lane e). The shapes are this lane's invention —
 * no licensed provider schema — and are mirrored, for the tests, in {@code scripts/external_data_wire_shapes.py}.
 *
 * <pre>
 * request : {"hdr": {"ver", "msgId" (= the hub's requestId), "ts" (ISO instant)},
 *            "qry": {the mapping's declared subject keys only}}
 * answer  : {"hdr": {"ver", "msgId", "ts"},
 *            "res": {"cd", "ref", "asOn" (dd-MM-yyyy)},
 *            "body": {..., "unit"? }}
 * </pre>
 *
 * <ul>
 *   <li>{@code res.cd} {@code 00} = FOUND; {@code 04} = NO_RECORD, an explicit no-hit; any other code is an error inside a
 *       200 — an unusable answer, never a guess.</li>
 *   <li>{@code res.ref} is required on FOUND and NO_RECORD alike: it is the provider's reference, which the hub's
 *       idempotency key {@code XDATA/<domain>/<provider>/<providerReference>} is built from (the wire bytes echo the
 *       request's {@code msgId} and a {@code ts}, so their sha could never de-duplicate a replay).</li>
 *   <li>{@code hdr.msgId} must equal the request id (else the answer is for another request); {@code hdr.ver} must equal
 *       the mapping's wire version.</li>
 *   <li>{@code body.unit}, when stated, must be {@code "1"}: amounts are read verbatim and never scaled.</li>
 * </ul>
 */
abstract class SyntheticWire implements WireMapping {

    static final String DATE = "dd-MM-yyyy";
    static final String FOUND_CODE = "00";
    static final String NO_RECORD_CODE = "04";
    private static final ObjectMapper JSON = new ObjectMapper();

    final WireFields f = new WireFields(code());

    @Override
    public int adapterVersion() {
        return 1;
    }

    @Override
    public boolean synthetic() {
        return true;
    }

    @Override
    public String wireVersion() {
        return "1";
    }

    @Override
    public byte[] request(WireRequest r) {
        Map<String, Object> hdr = new LinkedHashMap<>();
        hdr.put("ver", wireVersion());
        hdr.put("msgId", r.requestId());
        hdr.put("ts", r.requestedAt() == null ? null : r.requestedAt().toString());
        Map<String, Object> qry = new LinkedHashMap<>();
        // the declared keys only, in declared order, whatever else the subject map holds
        for (String k : sends()) {
            Object v = r.subject() == null ? null : r.subject().get(k);
            if (v != null) qry.put(k, v);
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("hdr", hdr);
        body.put("qry", qry);
        try {
            return JSON.writeValueAsBytes(body);
        } catch (Exception e) {
            throw new IllegalStateException("the " + code() + " wire mapping could not build its request");
        }
    }

    @Override
    public Map<String, Object> toCanonical(Map<String, Object> wire, WireAnswerContext c) {
        if (wire == null) throw f.bad("(the answer)", "is empty");
        Map<String, Object> hdr = f.obj(wire, "", "hdr", true);
        String ver = f.text(hdr, "hdr", "ver", true);
        if (!wireVersion().equals(ver)) throw f.bad("hdr.ver", "is not the wire version this mapping reads");
        String msgId = f.text(hdr, "hdr", "msgId", true);
        if (c == null || !msgId.equals(c.requestId())) throw f.bad("hdr.msgId", "does not match the request: the answer is for another request");
        Map<String, Object> res = f.obj(wire, "", "res", true);
        String cd = f.text(res, "res", "cd", true);
        String status;
        if (FOUND_CODE.equals(cd)) status = ExternalData.FOUND;
        else if (NO_RECORD_CODE.equals(cd)) status = ExternalData.NO_RECORD;
        else throw f.bad("res.cd", "states an error or a result code this mapping does not know (an error inside a 200)");
        String ref = f.text(res, "res", "ref", true);
        String asOf = f.date(res, "res", "asOn", DATE, true);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("contract", ExternalData.RESPONSE_CONTRACT);
        out.put("domain", domain());
        out.put("requestId", c.requestId());
        out.put("providerReference", ref);
        out.put("asOf", asOf);
        out.put("status", status);
        if (ExternalData.FOUND.equals(status)) {
            Map<String, Object> body = f.obj(wire, "", "body", true);
            unit(body);
            out.put("data", data(body));
        }
        return out;
    }

    /** No scaling: a stated unit other than 1 is refused (Decision 5). */
    private void unit(Map<String, Object> body) {
        Object u = body.get("unit");
        if (u == null) return;
        boolean one = (u instanceof String s && s.trim().equals("1"))
                || (u instanceof Number n && new BigDecimal(n.toString()).compareTo(BigDecimal.ONE) == 0);
        if (!one) throw f.bad("body.unit", "states a unit other than 1; amounts are read verbatim and never scaled");
    }

    /** The canonical {@code data} of a FOUND answer: exactly the fields (and vocabulary) the domain connector reads. */
    abstract Map<String, Object> data(Map<String, Object> body);

    /** A map with nulls left out, in insertion order (the canonical shapes state only what is stated). */
    static Map<String, Object> compact(Object... kv) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) {
            if (kv[i + 1] != null) out.put(String.valueOf(kv[i]), kv[i + 1]);
        }
        return out;
    }

    static List<String> keys(String... k) {
        return List.of(k);
    }
}
