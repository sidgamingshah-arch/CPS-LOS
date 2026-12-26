package com.helix.common.ingest.wire;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * {@code SYNTH_LITIGATION_WIRE_1}: a SYNTHETIC court-records wire shape for the LITIGATION domain (U4 lane e). Invented
 * field names — no licensed schema. Envelope: {@link SyntheticWire}. Sends and requires {@code legalName}.
 *
 * <pre>
 * body.cs[] {no (case number), ct (court), fd (filed, dd-MM-yyyy), nh (next hearing, dd-MM-yyyy), ty (case type),
 *            sm (summary), rl (role code), st (status code), amt (amount claimed), ccy}
 * rl: R RESPONDENT · P PETITIONER · O OTHER   (required, a closed-table code: an absent role would land a pending suit
 *                                          as not against the subject)
 * st: PND PENDING · DSP DISPOSED   (required: the connector reads any status but DISPOSED as pending, so a guess
 *                                    would move the pending count)
 * </pre>
 * {@code body.cs} must be stated (an empty list is a FOUND with no case; only {@code res.cd 04} is NO_RECORD). An amount
 * with no currency is unusable. The canonical {@code data} is {@code {cases[]}}: the LITIGATION connector's fields.
 */
final class SyntheticLitigationWire extends SyntheticWire {

    static final Map<String, String> ROLE = Map.of("R", "RESPONDENT", "P", "PETITIONER", "O", "OTHER");
    static final Map<String, String> STATUS = Map.of("PND", "PENDING", "DSP", "DISPOSED");

    @Override
    public String code() {
        return "SYNTH_LITIGATION_WIRE_1";
    }

    @Override
    public String domain() {
        return "LITIGATION";
    }

    @Override
    public List<String> sends() {
        return keys("legalName");
    }

    @Override
    public List<String> requiresOneOf() {
        return keys("legalName");
    }

    @Override
    Map<String, Object> data(Map<String, Object> body) {
        if (!(body.get("cs") instanceof List<?>)) throw f.bad("body.cs", "must be stated as a list (empty when there is no case)");
        List<Map<String, Object>> cases = new ArrayList<>();
        List<Map<String, Object>> cs = f.list(body, "body", "cs");
        for (int i = 0; i < cs.size(); i++) {
            Map<String, Object> c = cs.get(i);
            String w = "body.cs[" + i + "]";
            BigDecimal amt = f.amount(c, w, "amt", false);
            String ccy = f.currency(c, w, "ccy", false);
            if (amt != null && ccy == null) throw f.bad(w + ".ccy", "is required with an amount");
            cases.add(compact("caseNumber", f.text(c, w, "no", true), "court", f.text(c, w, "ct", true),
                    "filedOn", f.date(c, w, "fd", DATE, false), "role", f.code(c, w, "rl", ROLE, true),
                    "caseType", f.text(c, w, "ty", false), "status", f.code(c, w, "st", STATUS, true),
                    "amountClaimed", amt, "currency", ccy, "nextHearing", f.date(c, w, "nh", DATE, false),
                    "summary", f.text(c, w, "sm", false)));
        }
        return compact("cases", cases);
    }
}
