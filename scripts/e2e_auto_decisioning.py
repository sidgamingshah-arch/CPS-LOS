#!/usr/bin/env python3
"""
BDB H.2 + H.3 — the AUTO_DECISION_POLICY rule pack and the automated decision path.

Asserts, through the gateway on the integrated stack:
  * the validator: APPROVE_AND_DECLINE, an advisory input (RAG, macro, AI CAM, Auto-scoring, bureau …), a missing
    confirmed spread, a bureau-only cap and an unknown decline reason are each refused at draft (400);
  * sign-off is dual and personal (the author cannot sign; one person cannot sign both controls);
  * the shipped pack is OFF: a scheme-tagged deal routes exactly as before — no evaluation row, no automated field;
  * an UNSIGNED (half-signed) DECLINE_ONLY draft decides nothing;
  * DECLINE_ONLY: out of scope (no tag / above cap), missing evidence (KYC) and a SUSPENSION each REFER and the
    route is the ordinary human route; a deal in scope whose decline rule holds is AUTO_DECLINED — DECIDED / DECLINE,
    decisionMode AUTOMATED, decidedBy policy:<code>@<v>, authorisedBy the two signers, reason codes, pins — the
    application is DECLINED, the trail names system.auto-decision (SYSTEM), a re-route is refused, and the replay
    reproduces the evaluation and writes nothing;
  * SHADOW records the would-be outcome beside the human route and decides nothing;
  * the human decide endpoint still refuses a non-person (system.auto-decision), and there is no
    "decide as system" endpoint.
The suite restores the jurisdiction's pack to OFF before it exits.
"""
import sys
import time

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF  # noqa: E402

JUR = "IN-RBI"
SCHEME = f"LA{SUF}"
CODE = f"lane_a_auto_{SUF}"
AUTHOR = "policy.author.lanea"
POLICY_SIGNER = "policy.betty"
MRM_SIGNER = "modelrisk.carol"


def policy(mode="DECLINE_ONLY", cap=100_000_000, decline_value=0.0, **over):
    scheme = {
        "code": SCHEME, "label": "Lane A test scheme", "scope": {"segments": ["SME"]},
        "currency": "INR", "maxAmount": cap,
        "requiredEvidence": ["spreadConfirmed", "ratingConfirmed", "kycVerified", "screeningClear"],
        "declineWhen": [{"id": "PD_ABOVE", "label": "PD above appetite", "fact": "rating.pd", "op": "GT",
                         "value": decline_value, "reasonCode": "DR_PD_ABOVE_APPETITE"}],
        "approveWhen": [{"id": "PD_LOW", "label": "PD low", "fact": "rating.pd", "op": "LTE", "value": 1.0}],
    }
    scheme.update(over.pop("scheme", {}))
    p = {"mode": mode, "qaSampleRate": 0.10, "appealWindowDays": 15, "illustrative": True, "schemes": [scheme]}
    p.update(over)
    return p


def draft(payload, actor=AUTHOR, code=CODE):
    return call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": "AUTO_DECISION_POLICY", "code": code,
                                                 "payload": payload, "effectiveFrom": "2026-01-01",
                                                 "rationale": "lane A e2e"}, actor=actor)


def activate(payload, label):
    d = must(*draft(payload), f"draft {label}")
    must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=policy", actor=POLICY_SIGNER), f"policy sign {label}")
    p = must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=model-risk", actor=MRM_SIGNER), f"mrm sign {label}")
    return p


def active_pack():
    return must(*call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=AUTO_DECISION_POLICY"), "active pack")


def deal(cp, scheme=SCHEME, amount=50_000_000, rm="rm.user"):
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": int(amount * 0.8), "secured": True, "scheme": scheme}, actor=rm), "create application")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    return ref


def evaluations(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto-decisions"), f"auto-decisions {ref}")


def assert_human_route(label, d):
    check(f"{label}: the route is the ordinary human route (PENDING_APPROVAL, not automated)",
          isinstance(d, dict) and d.get("status") == "PENDING_APPROVAL" and d.get("decisionMode") != "AUTOMATED"
          and d.get("decidedByPolicy") is None and d.get("reasonCodes") is None and d.get("pins") is None, d)
    basis = (d or {}).get("routingBasis") or {}
    check(f"{label}: routingBasis carries no automated-decision key", not any("auto" in k.lower() for k in basis), basis.keys())


def run(_provider):
    H.seed_actor(AUTHOR, "Lane A policy author", ["CREDIT_POLICY_AUTHOR"])
    H.invalidate_rbac()
    original = active_pack()
    print(f"  (active AUTO_DECISION_POLICY before: {original.get('code')} v{original.get('version')} "
          f"mode {original.get('payload', {}).get('mode')})")

    print("== 1. the validator refuses what may never decide (draft 400) ==")
    cases = [
        ("APPROVE_AND_DECLINE", policy(mode="APPROVE_AND_DECLINE"), "APPROVE_AND_DECLINE"),
        ("an advisory RAG input", policy(scheme={"declineWhen": [{"id": "R", "label": "r", "fact": "rag.score", "op": "GT",
                                                                    "value": 1, "reasonCode": "DR_CREDIT_POLICY"}]}), "advisory"),
        ("an Auto-scoring suggestion", policy(scheme={"declineWhen": [{"id": "A", "label": "a", "fact": "autoscoring.answer",
                                                                         "op": "EQ", "value": "x", "reasonCode": "DR_CREDIT_POLICY"}]}), "advisory"),
        ("a bureau-only input", policy(scheme={"declineWhen": [{"id": "B", "label": "b", "fact": "bureau.score", "op": "LT",
                                                                  "value": 600, "reasonCode": "DR_CREDIT_POLICY"}]}), "advisory"),
        ("no confirmed spread required", policy(scheme={"requiredEvidence": ["ratingConfirmed"]}), "spreadConfirmed"),
        ("a bureau-only cap", policy(scheme={"bureauOnlyCap": 1_000_000}), "bureau-only"),
        ("an unknown decline reason", policy(scheme={"declineWhen": [{"id": "X", "label": "x", "fact": "rating.pd", "op": "GT",
                                                                         "value": 0.5, "reasonCode": "DR_NOT_A_CODE"}]}), "DECLINE_REASON"),
        ("an ungoverned fact", policy(scheme={"declineWhen": [{"id": "Y", "label": "y", "fact": "deal.mood", "op": "EQ",
                                                                  "value": "bad", "reasonCode": "DR_CREDIT_POLICY"}]}), "not a governed fact"),
    ]
    for label, payload, needle in cases:
        st, b = draft(payload)
        check(f"draft with {label} is 400 naming it", st == 400 and needle.lower() in msg(b).lower(), (st, msg(b)[:300]))

    print("== 2. sign-off is dual and personal ==")
    d = must(*draft(policy()), "draft for SoD")
    st, b = call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=policy", actor=AUTHOR)
    check("the author cannot sign their own pack (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=model-risk", actor="system.auto-decision")
    check("a service principal cannot sign (403)", st == 403, (st, msg(b)[:200]))

    print("== 3. shipped OFF: a tagged deal routes exactly as before ==")
    cp = H.make_cp("LaneAOff", "rm.user", segment="SME")
    ref_off = deal(cp)
    routed = must(*call("POST", f"/decision/api/decisions/{ref_off}/route", actor="credit.ops"), "route OFF")
    assert_human_route("OFF", routed)
    ev = evaluations(ref_off)
    check("OFF: no evaluation row and no shadow row", ev["evaluations"] == [] and ev["shadows"] == [], ev)

    print("== 4. an unsigned (half-signed) DECLINE_ONLY draft decides nothing ==")
    half = must(*draft(policy()), "half-signed draft")
    must(*call("POST", f"/config/api/rulepacks/{half['id']}/signoff?control=policy", actor=POLICY_SIGNER), "policy sign only")
    check("the half-signed draft is not active", active_pack().get("version") == original.get("version"))
    cp_u = H.make_cp("LaneAUnsigned", "rm.user", segment="SME")
    ref_u = deal(cp_u)
    r_u = must(*call("POST", f"/decision/api/decisions/{ref_u}/route", actor="credit.ops"), "route under unsigned")
    assert_human_route("unsigned", r_u)
    check("unsigned: no evaluation row", evaluations(ref_u)["evaluations"] == [])

    print("== 5. DECLINE_ONLY activated (two persons) ==")
    pack = activate(policy(), "DECLINE_ONLY")
    check("the DECLINE_ONLY pack is active and dual-signed", pack.get("active") and pack.get("policySignedOffBy") == POLICY_SIGNER
          and pack.get("modelRiskSignedOffBy") == MRM_SIGNER, pack)
    version = pack["version"]
    pin = f"policy:{CODE}@{version}"

    # 5a. out of scope: no scheme tag
    cp_a = H.make_cp("LaneANoTag", "rm.user", segment="SME")
    ref_a = deal(cp_a, scheme=None)
    r_a = must(*call("POST", f"/decision/api/decisions/{ref_a}/route", actor="credit.ops"), "route untagged")
    assert_human_route("no scheme tag", r_a)
    e_a = evaluations(ref_a)["evaluations"]
    check("no scheme tag: REFER naming OUT_OF_SCOPE", len(e_a) == 1 and e_a[0]["outcome"] == "REFER"
          and any("OUT_OF_SCOPE" in x for x in e_a[0]["referReasons"]), e_a)

    # 5b. above the cap
    cp_b = H.make_cp("LaneACap", "rm.user", segment="SME")
    ref_b = deal(cp_b, amount=150_000_000)
    r_b = must(*call("POST", f"/decision/api/decisions/{ref_b}/route", actor="credit.ops"), "route above cap")
    assert_human_route("above the cap", r_b)
    e_b = evaluations(ref_b)["evaluations"]
    check("above the cap: REFER naming the cap", e_b and e_b[0]["outcome"] == "REFER"
          and any("cap" in x for x in e_b[0]["referReasons"]), e_b)

    # 5c. missing evidence: KYC not verified
    cp_c = H.make_cp("LaneAKyc", "rm.user", segment="SME", kyc=False)
    ref_c = deal(cp_c)
    r_c = must(*call("POST", f"/decision/api/decisions/{ref_c}/route", actor="credit.ops"), "route without KYC")
    assert_human_route("missing evidence", r_c)
    e_c = evaluations(ref_c)["evaluations"]
    check("missing evidence: REFER naming kycVerified", e_c and e_c[0]["outcome"] == "REFER"
          and any("MISSING_EVIDENCE: kycVerified" in x for x in e_c[0]["referReasons"]), e_c)
    trail_c = H.audit("decision", "Application", ref_c)
    check("REFER is on the trail as AUTO_DECISION_REFERRED by system.auto-decision (SYSTEM)",
          any(e.get("eventType") == "AUTO_DECISION_REFERRED" and e.get("actor") == "system.auto-decision"
              and e.get("actorType") == "SYSTEM" for e in trail_c))

    print("== 6. the human decide path still refuses a non-person; no decide-as-system endpoint ==")
    st, b = call("POST", f"/decision/api/decisions/{ref_c}/decide",
                 {"outcome": "DECLINE", "role": r_c.get("requiredAuthority"), "rationale": "automated attempt",
                  "conditions": [], "reasonCode": "DR_CREDIT_POLICY"}, actor="system.auto-decision")
    check("POST /decide as system.auto-decision is 403", st == 403, (st, msg(b)[:200]))
    for path in (f"/decision/api/auto-decisions/{ref_c}/decide", f"/decision/api/decisions/{ref_c}/auto-decide"):
        st, _ = call("POST", path, {}, actor="system.auto-decision")
        check(f"there is no decide-as-system endpoint ({path} -> {st})", st in (404, 405), st)

    print("== 7. in scope, decline rule holds: AUTO_DECLINE ==")
    cp_d = H.make_cp("LaneADecline", "rm.user", segment="SME")
    ref_d = deal(cp_d)
    st, dec = call("POST", f"/decision/api/decisions/{ref_d}/route", actor="credit.ops")
    check("the route answers 200 with the automated decision", st == 200, (st, msg(dec)[:300]))
    dec = dec if isinstance(dec, dict) else {}
    check("DECIDED / DECLINE, decisionMode AUTOMATED", dec.get("status") == "DECIDED" and dec.get("outcome") == "DECLINE"
          and dec.get("decisionMode") == "AUTOMATED", dec)
    check(f"decidedBy is {pin} and the policy is pinned", dec.get("decidedBy") == pin and dec.get("decidedByPolicy") == CODE
          and dec.get("policyPackVersion") == version, dec)
    check("authorisedBy names both signers", POLICY_SIGNER in str(dec.get("authorisedBy"))
          and MRM_SIGNER in str(dec.get("authorisedBy")), dec.get("authorisedBy"))
    check("the governed reason code is recorded", dec.get("reasonCodes") == ["DR_PD_ABOVE_APPETITE"], dec.get("reasonCodes"))
    pins = dec.get("pins") or {}
    check("pins carry the pack, both signers and the rating", (pins.get("policyPack") or {}).get("version") == version
          and pins.get("policySignedOffBy") == POLICY_SIGNER and (pins.get("rating") or {}).get("finalGrade"), pins)
    trail = H.audit("decision", "Application", ref_d)
    made = [e for e in trail if e.get("eventType") == "AUTO_DECISION_MADE"]
    check("AUTO_DECISION_MADE by system.auto-decision (SYSTEM, deterministic, no model call)", made
          and made[0].get("actor") == "system.auto-decision" and made[0].get("actorType") == "SYSTEM"
          and (made[0].get("detail") or {}).get("modelCall") is False, made[:1])
    status = None
    for _ in range(30):
        _, app = call("GET", f"/origination/api/applications/{ref_d}")
        status = (app or {}).get("status") if isinstance(app, dict) else None
        if status == "DECLINED":
            break
        time.sleep(1)
    check("the application is DECLINED through the lifecycle outbox", status == "DECLINED", status)
    wf = None
    for _ in range(20):
        _, wf = call("GET", f"/workflow/api/workflow/instances/{ref_d}")
        wf = (wf or {}).get("instance") if isinstance(wf, dict) else None
        if isinstance(wf, dict) and wf.get("status") == "DECLINED":
            break
        time.sleep(1)
    check("the workflow instance is DECLINED", isinstance(wf, dict) and wf.get("status") == "DECLINED",
          (wf or {}).get("status") if isinstance(wf, dict) else wf)
    st, b = call("POST", f"/decision/api/decisions/{ref_d}/route", actor="credit.ops")
    check("a re-route of the declined deal is 409 APPLICATION_DECLINED", st == 409 and "DECLINED" in msg(b), (st, msg(b)[:200]))
    e_d = evaluations(ref_d)["evaluations"]
    check("one AUTO_DECLINE evaluation, linked to the decision", len(e_d) == 1 and e_d[0]["outcome"] == "AUTO_DECLINE"
          and e_d[0]["decisionId"] == dec.get("id"), e_d)
    hist_before = H.canon(must(*call("GET", f"/decision/api/decisions/{ref_d}/history"), "history"))
    rep = must(*call("GET", f"/decision/api/auto-decisions/{e_d[0]['id']}/replay"), "replay")
    check("the replay reproduces outcome, reason codes and fingerprint", rep.get("reproduced") is True
          and rep.get("replayedOutcome") == "AUTO_DECLINE", rep)
    check("the replay wrote nothing", H.canon(must(*call("GET", f"/decision/api/decisions/{ref_d}/history"), "history")) == hist_before
          and len(evaluations(ref_d)["evaluations"]) == 1)

    print("== 8. suspension: the scheme REFERs while suspended ==")
    st, srec = call("POST", "/config/api/masters/AUTO_DECISION_SUSPENSION",
                    {"recordKey": f"{CODE}", "jurisdiction": None,
                     "payload": {"packCode": CODE, "suspended": True, "reason": "lane A e2e suspension"}}, actor="config.admin")
    srec = must(st, srec, "submit suspension")
    must(*call("POST", f"/config/api/masters/records/{srec['id']}/approve", actor="config.checker"), "approve suspension")
    st, bad = call("POST", "/config/api/masters/AUTO_DECISION_SUSPENSION",
                   {"recordKey": f"{CODE}-bad", "jurisdiction": None, "payload": {"suspended": True}}, actor="config.admin")
    check("a suspension without a reason / pack is 400", st == 400, (st, msg(bad)[:200]))
    cp_s = H.make_cp("LaneASusp", "rm.user", segment="SME")
    ref_s = deal(cp_s)
    r_s = must(*call("POST", f"/decision/api/decisions/{ref_s}/route", actor="credit.ops"), "route while suspended")
    assert_human_route("suspended", r_s)
    e_s = evaluations(ref_s)["evaluations"]
    check("suspended: REFER naming SUSPENDED", e_s and e_s[0]["outcome"] == "REFER"
          and any(x.startswith("SUSPENDED") for x in e_s[0]["referReasons"]), e_s)
    srec2 = must(*call("POST", "/config/api/masters/AUTO_DECISION_SUSPENSION",
                       {"recordKey": f"{CODE}", "jurisdiction": None,
                        "payload": {"packCode": CODE, "suspended": False, "reason": "lane A e2e lifted"}}, actor="config.admin"),
                 "lift suspension")
    must(*call("POST", f"/config/api/masters/records/{srec2['id']}/approve", actor="config.checker"), "approve lift")

    print("== 9. SHADOW: recorded, decides nothing ==")
    activate(policy(mode="SHADOW"), "SHADOW")
    cp_h = H.make_cp("LaneAShadow", "rm.user", segment="SME")
    ref_h = deal(cp_h)
    r_h = must(*call("POST", f"/decision/api/decisions/{ref_h}/route", actor="credit.ops"), "route in SHADOW")
    assert_human_route("SHADOW", r_h)
    ev_h = evaluations(ref_h)
    sh = ev_h["shadows"]
    check("SHADOW: one shadow row, would-be AUTO_DECLINE, linked to the human route",
          len(sh) == 1 and sh[0]["wouldBeOutcome"] == "AUTO_DECLINE" and sh[0]["routedDecisionId"] == r_h.get("id"), sh)
    check("SHADOW: no evaluation row decides anything", ev_h["evaluations"] == [])

    print("== 10. restore OFF ==")
    off_payload = dict(original.get("payload") or policy(mode="OFF"))
    off_payload["mode"] = "OFF"
    restored = activate(off_payload, "restore OFF")
    check("the jurisdiction's pack is OFF again", restored.get("payload", {}).get("mode") == "OFF" and restored.get("active"), restored)


def main():
    H.main_with("e2e_auto_decisioning", run)


if __name__ == "__main__":
    main()
