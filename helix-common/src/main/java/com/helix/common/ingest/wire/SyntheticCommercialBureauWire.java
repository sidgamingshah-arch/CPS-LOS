package com.helix.common.ingest.wire;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * {@code SYNTH_COMMERCIAL_BUREAU_WIRE_1}: a SYNTHETIC commercial-bureau wire shape for the CIBIL domain (U3 lane e).
 * Invented field names — no licensed schema. Envelope: {@link SyntheticWire}. Sends {@code pan}, {@code cin}; needs one.
 *
 * <pre>
 * body.scr  {rk (rank), val (score), mdl (score model)}
 * body.enq12 (enquiries in the last 12 months) · body.wd / body.sf (Y / N: wilful defaulter, suit filed)
 * body.acc[] {lnd (lender), typ (facility type code), snc, out, ovd, ccy, dpd, ac (asset class code)}
 * typ: TL Term loan · CC Cash credit · OD Overdraft · BG Bank guarantee · LC Letter of credit
 * ac : STD STANDARD · SM0 SMA-0 · SM1 SMA-1 · SM2 SMA-2 · SUB SUBSTANDARD · DBT DOUBTFUL · LSS LOSS
 * </pre>
 * The canonical {@code data} is {@code {rank, score, scoreModel, enquiriesLast12m, wilfulDefaulter, suitFiled,
 * facilities[]}}: the CIBIL connector's fields.
 */
final class SyntheticCommercialBureauWire extends SyntheticWire {

    static final Map<String, String> FACILITY_TYPE = Map.of("TL", "Term loan", "CC", "Cash credit", "OD", "Overdraft",
            "BG", "Bank guarantee", "LC", "Letter of credit");
    static final Map<String, String> ASSET_CLASS = Map.of("STD", "STANDARD", "SM0", "SMA-0", "SM1", "SMA-1",
            "SM2", "SMA-2", "SUB", "SUBSTANDARD", "DBT", "DOUBTFUL", "LSS", "LOSS");

    @Override
    public String code() {
        return "SYNTH_COMMERCIAL_BUREAU_WIRE_1";
    }

    @Override
    public String domain() {
        return "CIBIL";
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
        Map<String, Object> scr = f.obj(body, "body", "scr", false);
        List<Map<String, Object>> facilities = new ArrayList<>();
        List<Map<String, Object>> acc = f.list(body, "body", "acc");
        for (int i = 0; i < acc.size(); i++) {
            Map<String, Object> a = acc.get(i);
            String w = "body.acc[" + i + "]";
            facilities.add(compact("lender", f.text(a, w, "lnd", true),
                    "facilityType", f.code(a, w, "typ", FACILITY_TYPE, false),
                    "sanctioned", f.amount(a, w, "snc", false), "outstanding", f.amount(a, w, "out", false),
                    "overdue", f.amount(a, w, "ovd", false), "currency", f.currency(a, w, "ccy", false),
                    "dpd", f.whole(a, w, "dpd", false), "assetClassification", f.code(a, w, "ac", ASSET_CLASS, false)));
        }
        Map<String, Object> out = compact("rank", f.text(scr, "body.scr", "rk", false),
                "score", f.amount(scr, "body.scr", "val", false),
                "scoreModel", f.text(scr, "body.scr", "mdl", false),
                "enquiriesLast12m", f.whole(body, "body", "enq12", false),
                "wilfulDefaulter", f.flag(body, "body", "wd", false),
                "suitFiled", f.flag(body, "body", "sf", false));
        out.put("facilities", facilities);
        return out;
    }
}
