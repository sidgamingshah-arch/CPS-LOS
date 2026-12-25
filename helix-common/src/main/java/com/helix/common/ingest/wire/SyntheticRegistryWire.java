package com.helix.common.ingest.wire;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * {@code SYNTH_REGISTRY_WIRE_1}: a SYNTHETIC company-registry wire shape for the MCA domain (U3 lane e). Invented field
 * names — no licensed schema. Envelope: {@link SyntheticWire}. Sends {@code cin}, {@code registrationNo}; needs one.
 *
 * <pre>
 * body.co   {id (CIN), nm (legal name), st (status code), inc, addr, authCap, paidCap, ccy, agm, bs,
 *            dir[] {din, nm, des, frm, to}}
 * body.chg[] {id, hld (holder), amt, ccy, st (status code), crt, mod, sat, ast (assets)}
 * dates dd-MM-yyyy; amounts JSON numbers, read verbatim
 * co.st : A ACTIVE · D DORMANT · L UNDER_LIQUIDATION · X STRUCK_OFF · M AMALGAMATED
 * chg.st: O OPEN · M MODIFIED · S SATISFIED
 * </pre>
 * The canonical {@code data} is {@code {company {cin, legalName, status, dateOfIncorporation, registeredAddress,
 * authorisedCapital, paidUpCapital, currency, lastAgmDate, lastBalanceSheetDate, directors[]}, charges[]}}: the MCA
 * connector's fields.
 */
final class SyntheticRegistryWire extends SyntheticWire {

    static final Map<String, String> COMPANY_STATUS = Map.of("A", "ACTIVE", "D", "DORMANT", "L", "UNDER_LIQUIDATION",
            "X", "STRUCK_OFF", "M", "AMALGAMATED");
    static final Map<String, String> CHARGE_STATUS = Map.of("O", "OPEN", "M", "MODIFIED", "S", "SATISFIED");

    @Override
    public String code() {
        return "SYNTH_REGISTRY_WIRE_1";
    }

    @Override
    public String domain() {
        return "MCA";
    }

    @Override
    public List<String> sends() {
        return keys("cin", "registrationNo");
    }

    @Override
    public List<String> requiresOneOf() {
        return keys("cin", "registrationNo");
    }

    @Override
    Map<String, Object> data(Map<String, Object> body) {
        Map<String, Object> co = f.obj(body, "body", "co", true);
        List<Map<String, Object>> directors = new ArrayList<>();
        List<Map<String, Object>> dir = f.list(co, "body.co", "dir");
        for (int i = 0; i < dir.size(); i++) {
            Map<String, Object> d = dir.get(i);
            String w = "body.co.dir[" + i + "]";
            directors.add(compact("din", f.text(d, w, "din", false), "name", f.text(d, w, "nm", true),
                    "designation", f.text(d, w, "des", false), "appointedOn", f.date(d, w, "frm", DATE, false),
                    "ceasedOn", f.date(d, w, "to", DATE, false)));
        }
        Map<String, Object> company = compact("cin", f.text(co, "body.co", "id", true),
                "legalName", f.text(co, "body.co", "nm", true),
                "status", f.code(co, "body.co", "st", COMPANY_STATUS, true),
                "dateOfIncorporation", f.date(co, "body.co", "inc", DATE, false),
                "registeredAddress", f.text(co, "body.co", "addr", false),
                "authorisedCapital", f.amount(co, "body.co", "authCap", false),
                "paidUpCapital", f.amount(co, "body.co", "paidCap", false),
                "currency", f.currency(co, "body.co", "ccy", false),
                "lastAgmDate", f.date(co, "body.co", "agm", DATE, false),
                "lastBalanceSheetDate", f.date(co, "body.co", "bs", DATE, false),
                "directors", directors);
        List<Map<String, Object>> charges = new ArrayList<>();
        List<Map<String, Object>> chg = f.list(body, "body", "chg");
        for (int i = 0; i < chg.size(); i++) {
            Map<String, Object> c = chg.get(i);
            String w = "body.chg[" + i + "]";
            charges.add(compact("chargeId", f.text(c, w, "id", true), "holder", f.text(c, w, "hld", true),
                    "amount", f.amount(c, w, "amt", false), "currency", f.currency(c, w, "ccy", false),
                    "status", f.code(c, w, "st", CHARGE_STATUS, true), "createdOn", f.date(c, w, "crt", DATE, false),
                    "modifiedOn", f.date(c, w, "mod", DATE, false), "satisfiedOn", f.date(c, w, "sat", DATE, false),
                    "assets", f.text(c, w, "ast", false)));
        }
        return compact("company", company, "charges", charges);
    }
}
