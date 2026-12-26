package com.helix.common.ingest.wire;


import com.helix.common.ingest.ExternalDataDomains;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * The common answer of the two SYNTHETIC watch-list wire shapes (U4 lane e): {@link SyntheticSanctionsWire} on the
 * configured {@code SCREENING_RT} domain and {@link SyntheticPersonSanctionsWire} on {@code SCREENING_RT_PERSON}. Both
 * land through the existing screening connector, as OPEN hits a named person disposes.
 *
 * <pre>
 * body.scr {nm (screened name), lst[] (list codes, non-empty), sc (score scale, "0-1" — required, never converted)}
 * body.hit[] {l (list code), n (name), s (score, in [0, 1]), r (risk code), f[] (matched-field codes)}
 * list : UN UN · OF OFAC · EU EU · LC LOCAL
 * risk : H HIGH · M MEDIUM · L LOW   (l and r are required, closed-table codes)
 * field: NM NAME · CT COUNTRY · AL ALIAS
 * </pre>
 * {@code body.hit} must be stated: an EMPTY list in a FOUND answer is the only clean result. {@code res.cd 04} reads as
 * canonical NO_RECORD, which the screening connector refuses, so the screening reads NOT_PERFORMED — never clean.
 */
abstract class SyntheticScreeningWire extends SyntheticWire {

    static final Map<String, String> LIST = Map.of("UN", "UN", "OF", "OFAC", "EU", "EU", "LC", "LOCAL");
    static final Map<String, String> RISK = Map.of("H", "HIGH", "M", "MEDIUM", "L", "LOW");
    static final Map<String, String> FIELD = Map.of("NM", "NAME", "CT", "COUNTRY", "AL", "ALIAS");
    static final String SCALE = "0-1";

    @Override
    public String connector() {
        return ExternalDataDomains.SCREENING;
    }

    @Override
    Map<String, Object> data(Map<String, Object> body) {
        Map<String, Object> scr = f.obj(body, "body", "scr", true);
        String name = f.text(scr, "body.scr", "nm", true);
        String scale = f.text(scr, "body.scr", "sc", true);
        if (!SCALE.equals(scale)) throw f.bad("body.scr.sc", "states a score scale other than " + SCALE + "; a scale is never converted");
        if (!(scr.get("lst") instanceof List<?> rawLists) || rawLists.isEmpty()) {
            throw f.bad("body.scr.lst", "must list the watch lists screened (at least one)");
        }
        List<String> lists = new ArrayList<>();
        for (int i = 0; i < rawLists.size(); i++) lists.add(listCode(rawLists.get(i), "body.scr.lst[" + i + "]"));
        if (!(body.get("hit") instanceof List<?>)) {
            throw f.bad("body.hit", "must be stated as a list (empty when nothing matched); an absent list is not a clean result");
        }
        List<Map<String, Object>> matches = new ArrayList<>();
        List<Map<String, Object>> hits = f.list(body, "body", "hit");
        for (int i = 0; i < hits.size(); i++) {
            Map<String, Object> h = hits.get(i);
            String w = "body.hit[" + i + "]";
            BigDecimal score = f.amount(h, w, "s", true);
            if (score.compareTo(BigDecimal.ONE) > 0) throw f.bad(w + ".s", "must lie between 0 and 1 on the stated 0-1 scale");
            List<String> fields = new ArrayList<>();
            if (h.get("f") != null) {
                if (!(h.get("f") instanceof List<?> fl)) throw f.bad(w + ".f", "must be a list of field codes");
                for (int j = 0; j < fl.size(); j++) {
                    String code = fl.get(j) instanceof String s ? FIELD.get(s.trim()) : null;
                    if (code == null) throw f.bad(w + ".f[" + j + "]", "is not a code this mapping knows");
                    fields.add(code);
                }
            }
            matches.add(compact("list", f.code(h, w, "l", LIST, true), "name", f.text(h, w, "n", true), "score", score,
                    "risk", f.code(h, w, "r", RISK, true), "fields", fields));
        }
        Map<String, Object> out = compact("screenedName", name, "lists", lists);
        out.put("matches", matches);
        return out;
    }

    private String listCode(Object o, String where) {
        String code = o instanceof String s ? LIST.get(s.trim()) : null;
        if (code == null) throw f.bad(where, "is not a code this mapping knows");
        return code;
    }

}
