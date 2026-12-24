package com.helix.common.ingest.wire;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * {@code SYNTH_CRILC_WIRE_1}: a SYNTHETIC large-credit repository wire shape for the CRILC domain (U3 lane e).
 * Invented field names — no licensed schema. Envelope: {@link SyntheticWire}. Sends {@code pan}, {@code cin}; needs one.
 *
 * <pre>
 * body.wd / body.nc (Y / N: wilful defaulter, non-cooperative borrower)
 * body.exp[] {lnd (lender), fb (fund based), nfb (non-fund based), ccy, sma (SMA code), ac (asset class code), rpt}
 * sma: STD STANDARD · S0 SMA-0 · S1 SMA-1 · S2 SMA-2 · NPA NPA (the CRILC connector's SMA order)
 * ac : STD STANDARD · SUB SUBSTANDARD · DBT DOUBTFUL · LSS LOSS
 * </pre>
 * The canonical {@code data} is {@code {exposures[], wilfulDefaulter, nonCooperative}}: the CRILC connector's fields.
 */
final class SyntheticCrilcWire extends SyntheticWire {

    static final Map<String, String> SMA = Map.of("STD", "STANDARD", "S0", "SMA-0", "S1", "SMA-1", "S2", "SMA-2",
            "NPA", "NPA");
    static final Map<String, String> ASSET_CLASS = Map.of("STD", "STANDARD", "SUB", "SUBSTANDARD", "DBT", "DOUBTFUL",
            "LSS", "LOSS");

    @Override
    public String code() {
        return "SYNTH_CRILC_WIRE_1";
    }

    @Override
    public String domain() {
        return "CRILC";
    }

    @Override
    public List<String> sends() {
        return keys("pan", "cin");
    }

    @Override
    public List<String> requiresOneOf() {
        return keys("pan", "cin");
    }

    @Override
    Map<String, Object> data(Map<String, Object> body) {
        List<Map<String, Object>> exposures = new ArrayList<>();
        List<Map<String, Object>> exp = f.list(body, "body", "exp");
        for (int i = 0; i < exp.size(); i++) {
            Map<String, Object> e = exp.get(i);
            String w = "body.exp[" + i + "]";
            exposures.add(compact("lender", f.text(e, w, "lnd", true), "fundBased", f.amount(e, w, "fb", false),
                    "nonFundBased", f.amount(e, w, "nfb", false), "currency", f.currency(e, w, "ccy", false),
                    "smaStatus", f.code(e, w, "sma", SMA, false),
                    "assetClassification", f.code(e, w, "ac", ASSET_CLASS, false),
                    "reportedOn", f.date(e, w, "rpt", DATE, false)));
        }
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("exposures", exposures);
        out.putAll(compact("wilfulDefaulter", f.flag(body, "body", "wd", false),
                "nonCooperative", f.flag(body, "body", "nc", false)));
        return out;
    }
}
