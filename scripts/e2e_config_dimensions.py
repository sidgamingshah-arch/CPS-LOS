#!/usr/bin/env python3
"""
BDB Theme K — governed reason codes and the configuration dimensions, through the gateway.

  * DECLINE_REASON / RETURN_REASON / AMENDMENT_REASON are seeded, maker-checker and validated (a DECLINE code needs
    customer text; a bad key is 400);
  * decide: a DECLINE takes a governed reasonCode (recorded on the decision and its trail), an unknown code is 400,
    a reasonCode on a non-DECLINE outcome is 400, and a decision with no code is exactly as before;
  * send-back: a governed RETURN code is on the WORKFLOW_SENT_BACK trail; an unknown one is 400 and nothing moves;
  * amendments: a governed AMENDMENT code is recorded; an unknown one is 400;
  * DOA_MATRIX: a level scoped by segment / facility type / scheme / amount band validates; a scoped top tier and a
    malformed selector are refused (the validator's dry run);
  * WORKFLOW_DEFINITION: a stage `when` keeps the stage for a matching deal and drops it (with the reason) otherwise;
    the APPROVAL stage is never dropped; a pack with no `when` materialises exactly as before;
  * DOC_TEMPLATE_MASTER: the first matching `variants` entry picks the clause set; no match = the base template (a
    variant `when` naming schemes / sectors, which the generator cannot evaluate, is refused 400 — e2e_docgen_versioning);
  * FIELD_POLICY: GT / GTE / LT / LTE and a cross-form fact (ORIGINATION_APPLICATION.requestedAmount) on FACILITY.
"""
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF  # noqa: E402

JUR = "IN-RBI"


def master(type_, key, payload, jur=None):
    st, rec = call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": jur, "payload": payload},
                   actor="config.admin")
    if st != 200:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")


def audit_events(svc, subject_type, ref, event):
    return [e for e in H.audit(svc, subject_type, ref) if e.get("eventType") == event]


def run(_provider):
    print("== 1. the reason-code lists ==")
    for t, n in (("DECLINE_REASON", 8), ("RETURN_REASON", 4), ("AMENDMENT_REASON", 5)):
        st, recs = call("GET", f"/config/api/masters/{t}")
        check(f"{t} is seeded ({n} illustrative codes)", st == 200 and len(recs) >= n, (st, len(recs) if isinstance(recs, list) else recs))
    st, b = call("POST", "/config/api/masters/DECLINE_REASON",
                 {"recordKey": f"DR_K{SUF}", "jurisdiction": None, "payload": {"label": "No customer text"}}, actor="config.admin")
    check("a DECLINE code without customer text is 400", st == 400 and "customerText" in msg(b), (st, msg(b)[:200]))
    st, b = call("POST", "/config/api/masters/RETURN_REASON",
                 {"recordKey": "bad key!", "jurisdiction": None, "payload": {"label": "x"}}, actor="config.admin")
    check("a malformed code is 400", st == 400, (st, msg(b)[:200]))

    print("== 2. decide with a governed DECLINE reason ==")
    cp = H.make_cp("KDecl", "rm.user", segment="MID_CORPORATE")
    ref = H.make_deal(cp, amount=40_000_000)
    d = must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), "route")
    body = {"outcome": "DECLINE", "role": d.get("requiredAuthority"), "rationale": "Leverage above appetite", "conditions": []}
    st, b = call("POST", f"/decision/api/decisions/{ref}/decide", dict(body, reasonCode="DR_NOT_REAL"), actor="cro")
    check("an unknown DECLINE code is 400 REASON_CODE_UNKNOWN", st == 400 and "REASON_CODE_UNKNOWN" in msg(b), (st, msg(b)[:200]))
    st, b = call("POST", f"/decision/api/decisions/{ref}/decide",
                 dict(body, outcome="APPROVE", reasonCode="DR_LEVERAGE"), actor="cro")
    check("a reasonCode on an APPROVE is 400 REASON_CODE_NOT_APPLICABLE", st == 400 and "NOT_APPLICABLE" in msg(b), (st, msg(b)[:200]))
    _, hist = call("GET", f"/decision/api/decisions/{ref}/history")
    check("nothing was decided by the refused calls", isinstance(hist, list) and hist[0].get("status") == "PENDING_APPROVAL", hist[:1])
    dec = must(*call("POST", f"/decision/api/decisions/{ref}/decide", dict(body, reasonCode="dr_leverage"), actor="cro"), "decide")
    check("the DECLINE records the normalised code", dec.get("reasonCodes") == ["DR_LEVERAGE"], dec.get("reasonCodes"))
    ev = audit_events("decision", "Application", ref, "DECISION_RECORDED")
    check("DECISION_RECORDED carries the reason code", ev and (ev[0].get("detail") or {}).get("reasonCodes") == ["DR_LEVERAGE"], ev[:1])
    cp2 = H.make_cp("KAppr", "rm.user", segment="MID_CORPORATE")
    ref2 = H.make_deal(cp2, amount=40_000_000)
    out = H.route_and_decide(ref2, "APPROVE", "Within appetite")
    check("a decision with no reason code is as before (no reasonCodes field)", "reasonCodes" not in out, out.keys())

    print("== 3. an amendment with a governed AMENDMENT reason ==")
    _, facs = call("GET", f"/origination/api/applications/{ref2}/facilities")
    fref = facs[0]["reference"] if isinstance(facs, list) and facs else None
    st, b = call("POST", f"/decision/api/amendments/{ref2}/propose",
                 {"facilityRef": fref, "newAmount": 45_000_000, "reason": "growth", "reasonCode": "AR_NOPE"}, actor="rm.user")
    check("an unknown AMENDMENT code is 400", st == 400 and "REASON_CODE_UNKNOWN" in msg(b), (st, msg(b)[:200]))
    st, am = call("POST", f"/decision/api/amendments/{ref2}/propose",
                  {"facilityRef": fref, "newAmount": 45_000_000, "reason": "growth", "reasonCode": "AR_LIMIT_INCREASE"}, actor="rm.user")
    check("the amendment records its governed code", st == 200 and isinstance(am, dict) and am.get("reasonCode") == "AR_LIMIT_INCREASE",
          (st, msg(am)[:300]))

    print("== 4. send-back with a governed RETURN reason ==")
    ref3 = ref2   # decided APPROVE: past INTAKE, so INTAKE is a backwards target
    st, b = call("POST", f"/workflow/api/workflow/instances/{ref3}/send-back",
                 {"toStageKey": "INTAKE", "note": "re-check", "reasonCode": "RR_NOPE"}, actor="credit.ops")
    check("an unknown RETURN code is 400 and nothing moves", st == 400 and "REASON_CODE_UNKNOWN" in msg(b), (st, msg(b)[:200]))
    st, b = call("POST", f"/workflow/api/workflow/instances/{ref3}/send-back",
                 {"toStageKey": "INTAKE", "note": "documents to complete", "reasonCode": "RR_INCOMPLETE_DOCS"}, actor="credit.ops")
    check("the send-back with a governed code is accepted", st == 200, (st, msg(b)[:200]))
    ev = audit_events("workflow", "WorkflowInstance", ref3, "WORKFLOW_SENT_BACK")
    check("WORKFLOW_SENT_BACK carries the RETURN code", any((e.get("detail") or {}).get("reasonCode") == "RR_INCOMPLETE_DOCS" for e in ev), ev[:2])

    print("== 5. DOA_MATRIX scoped levels (validator dry run) ==")
    _, active = call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=DOA_MATRIX")
    base = dict(active["payload"])
    base.setdefault("currency", "INR")
    scoped = {"max_amount": 75_000_000, "min_grade": "BB", "authority": "CREDIT_OFFICER",
              "segments": ["SME"], "facilityTypes": ["TERM_LOAN"], "schemes": [f"K{SUF}"],
              "min_amount_band": 0, "max_amount_band": 75_000_000, "amountCurrency": "INR"}
    _, b0 = call("POST", "/config/api/rulepacks/doa-matrix/validate", base, actor="config.admin")
    baseline = set((b0 or {}).get("problems", [])) if isinstance(b0, dict) else set()
    ok = dict(base, levels=[scoped] + list(base["levels"]))
    st, b = call("POST", "/config/api/rulepacks/doa-matrix/validate", ok, actor="config.admin")
    probs = (b or {}).get("problems", b) if isinstance(b, dict) else b
    # The tier numbers of the active (legacy) matrix's own findings shift by one under the inserted level, so
    # compare the findings that name the scoped level itself.
    new = [p for p in probs if "scoped" in str(p).lower() or "tier 1 " in str(p)]
    check("a level scoped by segment / facility type / scheme / amount band adds no problem", st == 200 and not new, (st, new))
    top = dict(base, levels=list(base["levels"]) + [dict(scoped, max_amount=1e308)])
    st, b = call("POST", "/config/api/rulepacks/doa-matrix/validate", top, actor="config.admin")
    probs = (b or {}).get("problems", []) if isinstance(b, dict) else []
    check("a scoped top tier is refused", any("top" in str(p).lower() for p in probs), (st, probs))
    bad = dict(base, levels=[dict(scoped, segments=[""])] + list(base["levels"]))
    st, b = call("POST", "/config/api/rulepacks/doa-matrix/validate", bad, actor="config.admin")
    probs = (b or {}).get("problems", []) if isinstance(b, dict) else []
    check("a malformed selector is refused", any("segments" in str(p) for p in probs), (st, probs))

    print("== 6. WORKFLOW_DEFINITION stage `when` ==")
    wjur = f"KW-{SUF}"
    stages = [
        {"key": "INTAKE", "label": "Intake", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
        {"key": "PLANT_VISIT", "label": "Plant visit", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24,
         "when": {"facilityTypes": ["TERM_LOAN"], "minAmount": 10_000_000, "amountCurrency": "INR"}},
        {"key": "APPROVAL", "label": "Approval", "autonomy": "D", "ai": False, "humanGate": True, "slaHours": 24,
         "when": {"schemes": ["NEVER"]}},
    ]
    dr = must(*call("POST", "/config/api/rulepacks", {"jurisdiction": wjur, "type": "WORKFLOW_DEFINITION", "code": f"k_wf_{SUF}",
                                                     "payload": {"segment": "SME", "stages": stages}}, actor="wf.author.k"), "wf draft")
    must(*call("POST", f"/config/api/rulepacks/{dr['id']}/signoff?control=policy", actor="policy.betty"), "wf policy sign")
    must(*call("POST", f"/config/api/rulepacks/{dr['id']}/signoff?control=model-risk", actor="modelrisk.carol"), "wf mrm sign")

    def mat(app, facts, actor="system.origination-service"):
        # Facts are accepted only from the owning SERVICE (origination sends them on behalf of the RM).
        return must(*call("POST", "/workflow/api/workflow/instances",
                          {"applicationReference": app, "jurisdiction": wjur, "segment": "SME", "facts": facts,
                           "onBehalfOf": "rm.user"}, actor=actor),
                    f"materialise {app}")

    def keys(app):
        _, v = call("GET", f"/workflow/api/workflow/instances/{app}")
        return [s.get("stageKey") for s in (v or {}).get("stages", [])] if isinstance(v, dict) else []

    a_in = f"K-IN-{SUF}"
    mat(a_in, {"facilityType": "TERM_LOAN", "requestedAmount": 20_000_000, "currency": "INR"})
    check("a matching deal keeps the conditional stage", "PLANT_VISIT" in keys(a_in), keys(a_in))
    check("the APPROVAL stage is never dropped, whatever its `when`", "APPROVAL" in keys(a_in), keys(a_in))
    a_out = f"K-OUT-{SUF}"
    mat(a_out, {"facilityType": "WORKING_CAPITAL", "requestedAmount": 20_000_000, "currency": "INR"})
    check("a non-matching deal drops the conditional stage", "PLANT_VISIT" not in keys(a_out) and "INTAKE" in keys(a_out), keys(a_out))
    ev = audit_events("workflow", "WorkflowInstance", a_out, "WORKFLOW_MATERIALISED")
    excl = (ev[0].get("detail") or {}).get("excludedStages") if ev else None
    check("the materialise trail names the dropped stage and why", excl and excl[0].get("stageKey") == "PLANT_VISIT"
          and "facilityTypes" in str(excl[0].get("reason")), ev[:1])
    a_person = f"K-PS-{SUF}"
    mat(a_person, {"facilityType": "WORKING_CAPITAL", "requestedAmount": 20_000_000, "currency": "INR"}, actor="rm.user")
    check("facts sent by a PERSON are ignored: the deal is read (absent here), so every stage is kept",
          "PLANT_VISIT" in keys(a_person), keys(a_person))
    a_small = f"K-SM-{SUF}"
    mat(a_small, {"facilityType": "TERM_LOAN", "requestedAmount": 5_000_000, "currency": "INR"})
    check("below the amount band the conditional stage is dropped", "PLANT_VISIT" not in keys(a_small), keys(a_small))

    print("== 7. DOC_TEMPLATE_MASTER variants (first match) ==")
    tkey = f"K_LETTER_{SUF}"
    must(*master("DOC_TEMPLATE_MASTER", tkey, {"format": "DOCX", "clauses": ["definitions", "facility"],
                                              "variants": [
                                                  {"id": "SME_TL", "when": {"segments": ["SME"]}, "clauses": ["definitions", "facility", "interest"], "format": "PDF"},
                                                  {"id": "ANY_TL", "when": {"facilityTypes": ["TERM_LOAN"]}, "clauses": ["definitions", "covenants"]}]}),
         "doc template")
    g = must(*call("POST", f"/decision/api/docs/applications/{ref2}/generate", {"templateKey": tkey, "variables": {}}, actor="cad.officer"), "generate")
    check("the first matching variant picks the clause set (MID_CORPORATE term loan -> ANY_TL)",
          g.get("clauseOrder") == ["definitions", "covenants"], g.get("clauseOrder"))
    src = [(c or {}).get("source") for c in (g.get("clauses") or {}).values()]
    check("each clause names the variant it came from", src and all(s == f"template:{tkey}#ANY_TL" for s in src), src)
    plain_key = f"K_PLAIN_{SUF}"
    must(*master("DOC_TEMPLATE_MASTER", plain_key, {"format": "DOCX", "clauses": ["definitions", "facility"],
                                                   "variants": [{"id": "NEVER", "when": {"segments": ["NEVER"]}, "clauses": ["interest"]}]}), "plain template")
    g2 = must(*call("POST", f"/decision/api/docs/applications/{ref2}/generate", {"templateKey": plain_key, "variables": {}}, actor="cad.officer"), "generate plain")
    check("no matching variant = the base template, unchanged source label", g2.get("clauseOrder") == ["definitions", "facility"]
          and all((c or {}).get("source") == f"template:{plain_key}" for c in (g2.get("clauses") or {}).values()), g2.get("clauseOrder"))

    print("== 8. FIELD_POLICY numeric operators + cross-form facts ==")
    _, fp = call("GET", "/config/api/masters/FIELD_POLICY/FACILITY")
    original = (fp or {}).get("payload") if isinstance(fp, dict) else None
    threshold = 9.87e13
    fields = [dict(f) for f in (original or {}).get("fields", [])]
    for f in fields:
        if f.get("field") == "purpose":
            f["requiredWhen"] = {"field": "ORIGINATION_APPLICATION.requestedAmount", "op": "GT", "value": threshold}
        if f.get("field") == "indicativeRate":
            f["requiredWhen"] = {"field": "tenorMonths", "op": "GTE", "value": 999}
    must(*master("FIELD_POLICY", "FACILITY", dict(original or {}, fields=fields)), "field policy with GT")
    import time
    time.sleep(7)   # the services' FIELD_POLICY snapshot TTL (helix.fieldpolicy.cache-ttl-seconds, 5 s)
    try:
        for svc in ("origination",):
            call("POST", f"/{svc}/api/field-policy/cache/invalidate", actor="config.admin")
        big = must(*call("POST", "/origination/api/applications", {
            "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": JUR, "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 9.9e13,
            "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "PROPERTY",
            "collateralValue": 1, "secured": True}, actor="rm.user"), "big application")
        st, b = call("POST", f"/origination/api/applications/{big['reference']}/facilities",
                     {"facilityType": "TERM_LOAN", "amount": 1_000_000, "currency": "INR", "tenorMonths": 12}, actor="rm.user")
        check("GT on the parent application's amount (cross-form) requires the facility purpose (400)",
              st == 400 and "urpose" in msg(b), (st, msg(b)[:200]))
        st, b = call("POST", f"/origination/api/applications/{ref2}/facilities",
                     {"facilityType": "TERM_LOAN", "amount": 1_000_000, "currency": "INR", "tenorMonths": 12}, actor="rm.user")
        check("below the threshold the same facility is not required to state a purpose",
              st != 400 or "urpose" not in msg(b), (st, msg(b)[:200]))
        st, b = call("POST", f"/origination/api/applications/{big['reference']}/facilities",
                     {"facilityType": "TERM_LOAN", "amount": 1_000_000, "currency": "INR", "tenorMonths": 1000, "purpose": "x"},
                     actor="rm.user")
        check("GTE on the form's own number requires the indicative rate (400)", st == 400 and "ate" in msg(b), (st, msg(b)[:200]))
    finally:
        must(*master("FIELD_POLICY", "FACILITY", original or {"fields": []}), "restore field policy")
        time.sleep(7)


def main():
    H.main_with("e2e_config_dimensions", run)


if __name__ == "__main__":
    main()
