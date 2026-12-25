package com.helix.common.ingest.wire;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * {@code SYNTH_GST_RETURNS_WIRE_1}: a SYNTHETIC GST-returns wire shape for the GSTN domain (U3 lane e). Invented field
 * names — no licensed schema. Envelope: {@link SyntheticWire}. Sends {@code gstin} only, and needs it.
 *
 * <pre>
 * body.gstin · body.nm (legal name) · body.st (registration status code)
 * body.rtn[] {prd (period MMyyyy), typ (return type code), fil (filed), due, txv (taxable turnover), tax (tax paid), ccy}
 * st : ACT ACTIVE · CNL CANCELLED · SUS SUSPENDED
 * typ: 3B GSTR-3B · R1 GSTR-1 · R9 GSTR-9
 * </pre>
 * The canonical {@code data} is {@code {gstin, legalName, status, returns[] {period (yyyy-MM), returnType, filedOn, dueOn,
 * taxableTurnover, taxPaid, currency}}}: the shared GSTN connector's fields. The shape states no trading-party list, so
 * a mapped record carries no {@code counterparties} (an optional key of the canonical shape).
 */
final class SyntheticGstReturnsWire extends SyntheticWire {

    static final Map<String, String> STATUS = Map.of("ACT", "ACTIVE", "CNL", "CANCELLED", "SUS", "SUSPENDED");
    static final Map<String, String> RETURN_TYPE = Map.of("3B", "GSTR-3B", "R1", "GSTR-1", "R9", "GSTR-9");

    @Override
    public String code() {
        return "SYNTH_GST_RETURNS_WIRE_1";
    }

    @Override
    public String domain() {
        return "GSTN";
    }

    @Override
    public List<String> sends() {
        return keys("gstin");
    }

    @Override
    public List<String> requiresOneOf() {
        return keys("gstin");
    }

    @Override
    Map<String, Object> data(Map<String, Object> body) {
        List<Map<String, Object>> returns = new ArrayList<>();
        List<Map<String, Object>> rtn = f.list(body, "body", "rtn");
        for (int i = 0; i < rtn.size(); i++) {
            Map<String, Object> r = rtn.get(i);
            String w = "body.rtn[" + i + "]";
            returns.add(compact("period", f.month(r, w, "prd", "MMyyyy", true),
                    "returnType", f.code(r, w, "typ", RETURN_TYPE, true), "filedOn", f.date(r, w, "fil", DATE, false),
                    "dueOn", f.date(r, w, "due", DATE, false), "taxableTurnover", f.amount(r, w, "txv", false),
                    "taxPaid", f.amount(r, w, "tax", false), "currency", f.currency(r, w, "ccy", false)));
        }
        Map<String, Object> out = compact("gstin", f.text(body, "body", "gstin", true),
                "legalName", f.text(body, "body", "nm", false), "status", f.code(body, "body", "st", STATUS, true));
        out.put("returns", returns);
        return out;
    }
}
