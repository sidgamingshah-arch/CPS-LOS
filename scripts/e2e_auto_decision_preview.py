#!/usr/bin/env python3
"""
BDB H.6 — the automated-decision impact preview, and the acknowledgement that gates activation.

Asserts, through the gateway on the integrated stack:
  * GET /decision/api/auto-decision/preview?packCode=&version= runs a CANDIDATE AUTO_DECISION_POLICY (an unsigned,
    inactive draft) over the decision memory, bank-wide: no actor 400, no params 400, an RM's own-book scope 403, an
    unknown version 404, a pack of another type 409;
  * the answer is DETERMINISTIC · POLICY, modelCall false, writesNothing true; the agreement matrix sums to the cases
    considered and reconciles cell by cell with the cases; every case names a decision-memory entry whose people's
    outcome matches; approved deals the candidate would decline are listed with their later performance (STATED from
    the portfolio, or NOT_STATED with the reason — never a figure invented); two reads give the same fingerprint;
  * the preview writes nothing: every figure and decision of record of the deals it re-evaluated is byte-identical,
    the decision memory count is unchanged, no pack is activated;
  * preview-ack: the model-risk sign-off of a DECLINE_ONLY draft is 409 until THAT signer recorded the preview; the
    author, the policy signer and a service principal cannot record it (403); a SHADOW / OFF draft needs none (and
    refuses one, 409); readiness reports previewRequired; recording stores the sha256 of what was seen;
  * APPROVE_AND_DECLINE is still refused at draft (400).
The suite restores the jurisdiction's AUTO_DECISION_POLICY to OFF before it exits.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF, q  # noqa: E402

JUR = "IN-RBI"
SCHEME = f"PV{SUF}"
CODE = f"w2a_preview_{SUF}"
AUTHOR = "policy.author.w2a"
POLICY_SIGNER = "policy.betty"
MRM_SIGNER = "modelrisk.carol"
MRM_OTHER = "modelrisk.w2a"
PREVIEW = "/decision/api/auto-decision/preview"


def policy(mode="DECLINE_ONLY"):
    return {"mode": mode, "qaSampleRate": 0.10, "appealWindowDays": 15, "illustrative": True,
            "schemes": [{
                "code": SCHEME, "label": "W2 lane A preview scheme", "scope": {"segments": ["SME"]},
                "currency": "INR", "maxAmount": 100_000_000,
                "requiredEvidence": ["spreadConfirmed", "ratingConfirmed"],
                "declineWhen": [{"id": "PD_ABOVE", "label": "PD above appetite", "fact": "rating.pd", "op": "GT",
                                 "value": 0.0, "reasonCode": "DR_PD_ABOVE_APPETITE"}],
                "approveWhen": []}]}


def draft(payload, code=CODE):
    return call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": "AUTO_DECISION_POLICY", "code": code,
                                                 "payload": payload, "effectiveFrom": "2026-01-01",
                                                 "rationale": "w2 lane A preview e2e"}, actor=AUTHOR)


def deal(tag):
    cp = H.make_cp(tag, "rm.user", segment="SME")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 50_000_000,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": 40_000_000, "secured": True, "scheme": SCHEME}, actor="rm.user"), f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    return ref


def preview(code, version, actor=MRM_SIGNER):
    return call("GET", f"{PREVIEW}?packCode={q(code)}&version={version}", actor=actor, timeout=300)


def run(_provider):
    H.seed_actor(AUTHOR, "W2 lane A policy author", ["CREDIT_POLICY_AUTHOR"])
    H.seed_actor(MRM_OTHER, "W2 lane A second model-risk reviewer", ["MODEL_RISK"])
    H.invalidate_rbac()
    st, active0 = call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=AUTO_DECISION_POLICY")
    check("an AUTO_DECISION_POLICY is active for the jurisdiction (shipped OFF)", st == 200, (st, active0))

    print("== 1. decisions by people on scheme-tagged deals, indexed in the decision memory ==")
    refs = {"approve1": deal("PvA1"), "approve2": deal("PvA2"), "decline": deal("PvD")}
    H.route_and_decide(refs["approve1"], "APPROVE", "Approved by people for the preview")
    H.route_and_decide(refs["approve2"], "CONDITIONAL_APPROVE", "Approved with conditions",
                       conditions=["Quarterly stock statement"])
    H.route_and_decide(refs["decline"], "DECLINE", "Declined by people for the preview")
    st, ix = call("POST", "/decision/api/decision-memory/index", actor="credit.officer", timeout=600)
    check("the decision memory index refreshes", st == 200, (st, msg(ix)[:200]))
    before = {r: H.figures_of_record(r) for r in refs.values()}
    st, mem0 = call("GET", "/decision/api/decision-memory/status", actor=MRM_SIGNER)

    print("== 2. a candidate DECLINE_ONLY draft (unsigned, inactive) ==")
    d = must(*draft(policy()), "candidate draft")
    version = d["version"]
    check("the candidate is inactive", d.get("active") is False, d)
    st, b = draft(dict(policy(), mode="APPROVE_AND_DECLINE"))
    check("APPROVE_AND_DECLINE is still refused at draft (400)", st == 400 and "APPROVE_AND_DECLINE" in msg(b), (st, msg(b)[:200]))

    print("== 3. preview refusals ==")
    st, b = preview(CODE, version, actor=None)
    check("no X-Actor is 400", st == 400, (st, msg(b)[:200]))
    st, b = call("GET", PREVIEW, actor=MRM_SIGNER)
    check("no packCode / version is 400", st == 400, (st, msg(b)[:200]))
    st, b = preview(CODE, version, actor="rm.user")
    check("an RM (own-book scope) is 403: the preview needs the bank-wide memory", st == 403, (st, msg(b)[:200]))
    st, b = preview(CODE, version + 50)
    check("an unknown version is 404", st == 404, (st, msg(b)[:200]))
    st, doa = call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=DOA_MATRIX")
    if st == 200 and isinstance(doa, dict) and doa.get("code"):
        st, b = preview(doa["code"], doa["version"])
        check("a pack of another type (DOA_MATRIX) is 409", st == 409, (st, msg(b)[:200]))

    print("== 4. the preview: deterministic, reconciles with the memory, writes nothing ==")
    p = must(*preview(CODE, version), "preview")
    check("DETERMINISTIC · POLICY, no model call, writes nothing", p.get("provenance") == "DETERMINISTIC · POLICY"
          and p.get("modelCall") is False and p.get("writesNothing") is True and p.get("mode") == "DECLINE_ONLY", p.get("provenance"))
    cases = p.get("cases") or []
    matrix = p.get("matrix") or {}
    total = sum(int(v) for row in matrix.values() for v in row.values())
    check("the matrix sums to the cases considered", total == p.get("casesConsidered") == len(cases),
          (total, p.get("casesConsidered"), len(cases)))
    recount = {}
    for c in cases:
        key = (c["wouldBeOutcome"], c["peopleOutcome"])
        recount[key] = recount.get(key, 0) + 1
    check("every matrix cell equals the count of its cases", all(
        int(matrix.get(w, {}).get(pe, 0)) == n for (w, pe), n in recount.items()) and sum(recount.values()) == total, recount)
    ours = {c["applicationReference"]: c for c in cases if c["applicationReference"] in refs.values()}
    check("all three of our deals are previewed", set(ours) == set(refs.values()), sorted(ours))
    mismatched = []
    for c in list(ours.values()) + cases[:10]:
        st, e = call("GET", f"/decision/api/decision-memory/entries/{q(c['entryKey'])}", actor=MRM_SIGNER)
        if st != 200 or (e or {}).get("outcome") != c["peopleOutcome"]:
            mismatched.append((c["entryKey"], st, (e or {}).get("outcome"), c["peopleOutcome"]))
    check("each case's people's outcome is the decision-memory entry's", not mismatched, mismatched[:3])
    check("the candidate would decline our scheme-tagged deals (PD above 0)", all(
        c["wouldBeOutcome"] == "AUTO_DECLINE" and c["reasonCodes"] == ["DR_PD_ABOVE_APPETITE"] for c in ours.values()),
        [(c["applicationReference"], c["wouldBeOutcome"], c.get("referReasons")) for c in ours.values()])
    wb = {x["applicationReference"]: x for x in p.get("wouldBeDeclinesOfApprovedDeals") or []}
    check("both approved deals are listed as would-be declines of approved deals; the people's decline is not",
          refs["approve1"] in wb and refs["approve2"] in wb and refs["decline"] not in wb, sorted(wb))
    perf = [wb[r].get("laterPerformance") or {} for r in (refs["approve1"], refs["approve2"]) if r in wb]
    check("later performance is STATED from the portfolio or NOT_STATED with a reason, never invented", perf and all(
        (x.get("status") == "STATED" and "source" in x) or (x.get("status") == "NOT_STATED" and x.get("reason"))
        for x in perf), perf)
    ag = p.get("agreement") or {}
    check("the agreement rate has a stated basis", ag.get("agreementRateBasis")
          and (ag.get("agreementRate") is None or 0 <= ag["agreementRate"] <= 1), ag)
    p2 = must(*preview(CODE, version), "preview again")
    check("two reads give the same fingerprint", p2.get("fingerprint") == p.get("fingerprint"), (p.get("fingerprint"), p2.get("fingerprint")))
    check("figures and decisions of record of the previewed deals are byte-identical",
          all(H.figures_of_record(r) == before[r] for r in refs.values()))
    st, mem1 = call("GET", "/decision/api/decision-memory/status", actor=MRM_SIGNER)
    check("the decision memory is unchanged by the preview", H.canon(mem0) == H.canon(mem1), (mem0, mem1))
    st, act = call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=AUTO_DECISION_POLICY")
    check("no pack was activated by the preview", (act or {}).get("version") == (active0 or {}).get("version"), act)

    try:
        print("== 5. preview-ack gates the model-risk sign-off ==")
        pid = d["id"]
        st, r = call("GET", f"/config/api/rulepacks/{pid}/readiness", actor=MRM_SIGNER)
        check("readiness: previewRequired for a DECLINE_ONLY draft", st == 200 and r.get("previewRequired") is True, r)
        must(*call("POST", f"/config/api/rulepacks/{pid}/signoff?control=policy", actor=POLICY_SIGNER), "policy sign")
        st, b = call("POST", f"/config/api/rulepacks/{pid}/signoff?control=model-risk", actor=MRM_SIGNER)
        check("model-risk sign-off without the preview recorded is 409 naming the preview", st == 409
              and "preview" in msg(b).lower(), (st, msg(b)[:300]))
        for label, actor in [("the author", AUTHOR), ("the policy signer", POLICY_SIGNER), ("a service principal", "system.auto-decision")]:
            st, b = call("POST", f"/config/api/rulepacks/{pid}/preview-ack", actor=actor)
            check(f"preview-ack by {label} is 403", st == 403, (st, msg(b)[:200]))
        must(*call("POST", f"/config/api/rulepacks/{pid}/preview-ack", actor=MRM_OTHER), "ack by another model-risk reviewer")
        st, b = call("POST", f"/config/api/rulepacks/{pid}/signoff?control=model-risk", actor=MRM_SIGNER)
        check("another reviewer's acknowledgement does not let THIS signer sign (409)", st == 409, (st, msg(b)[:200]))
        st, ack = call("POST", f"/config/api/rulepacks/{pid}/preview-ack", actor=MRM_SIGNER)
        check("the signer records the preview: previewAckBy + sha256", st == 200 and ack.get("previewAckBy") == MRM_SIGNER
              and len(str(ack.get("previewSha256") or "")) == 64, (st, msg(ack)[:200]))
        trail = H.audit("config", "RulePack", str(pid))
        check("RULEPACK_PREVIEW_ACKNOWLEDGED names decision-service as the source", any(
            e.get("eventType") == "RULEPACK_PREVIEW_ACKNOWLEDGED" and (e.get("detail") or {}).get("source") == "decision-service"
            for e in trail))
        st, signed = call("POST", f"/config/api/rulepacks/{pid}/signoff?control=model-risk", actor=MRM_SIGNER)
        check("now the model-risk sign-off activates the pack", st == 200 and signed.get("active"), (st, msg(signed)[:200]))
        check("activation moved no figure of the previewed deals", all(H.figures_of_record(r) == before[r] for r in refs.values()))

        print("== 6. SHADOW / OFF need no preview ==")
        sh = must(*draft(policy(mode="SHADOW")), "SHADOW draft")
        st, r = call("GET", f"/config/api/rulepacks/{sh['id']}/readiness", actor=MRM_SIGNER)
        check("readiness: no preview required for SHADOW", st == 200 and r.get("previewRequired") is False, r)
        st, b = call("POST", f"/config/api/rulepacks/{sh['id']}/preview-ack", actor=MRM_SIGNER)
        check("a preview-ack on a SHADOW draft is 409 (it decides nothing)", st == 409, (st, msg(b)[:200]))
        sp = must(*preview(CODE, sh["version"]), "SHADOW preview")
        check("a SHADOW candidate can still be previewed; it acts on nothing", sp.get("decidesAnything") is False
              and all(c.get("actedOnInMode") == "REFER" for c in sp.get("cases") or []), sp.get("modeNote"))
        must(*call("POST", f"/config/api/rulepacks/{sh['id']}/signoff?control=policy", actor=POLICY_SIGNER), "SHADOW policy")
        st, b = call("POST", f"/config/api/rulepacks/{sh['id']}/signoff?control=model-risk", actor=MRM_SIGNER)
        check("a SHADOW draft activates without a preview", st == 200, (st, msg(b)[:200]))
    finally:
        print("== 7. restore OFF ==")
        off = must(*draft(policy(mode="OFF")), "OFF draft")
        must(*call("POST", f"/config/api/rulepacks/{off['id']}/signoff?control=policy", actor=POLICY_SIGNER), "OFF policy")
        st, o = call("POST", f"/config/api/rulepacks/{off['id']}/signoff?control=model-risk", actor=MRM_SIGNER)
        check("the jurisdiction's AUTO_DECISION_POLICY is OFF again", st == 200 and o.get("active")
              and o["payload"]["mode"] == "OFF", (st, msg(o)[:200]))


if __name__ == "__main__":
    H.main_with("e2e_auto_decision_preview", run)
