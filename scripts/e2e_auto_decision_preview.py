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
  * the run is bounded and says so: the response carries the time budget and the truncation fields (casesSelected =
    casesEvaluated + casesNotEvaluated; not truncated on this small book) and the case cap; an upstream outage entry
    (none on a healthy stack) says whether it affects rule facts (portfolio-service, read for later performance only,
    never; risk-service only under a candidate whose rules test rating.pd) and its effect;
  * a fact the decision row cannot state is NOT_STATED, never its defaulted primitive: a deal routed and approved with
    NO pricing of record lists pricing.raroc in its notStated and REFERs under a candidate whose only decline rule
    tests pricing.raroc (the row's RAROC 0.0 used to make it a would-be decline of an approved deal);
  * the preview writes nothing: every figure and decision of record of the deals it re-evaluated is byte-identical,
    the decision memory count is unchanged, no pack is activated;
  * preview-ack: the model-risk sign-off of a DECLINE_ONLY draft is 409 until THAT signer recorded the preview; the
    author, the policy signer and a service principal cannot record it (403); a SHADOW / OFF draft needs none (and
    refuses one, 409); readiness reports previewRequired; recording stores the sha256 of what was seen;
  * APPROVE_AND_DECLINE is refused at draft (400) unless the approval rules hold.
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
SCHEME_R = f"PR{SUF}"
CODE_R = f"w2a_preview_raroc_{SUF}"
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


def raroc_policy():
    """A DECLINE_ONLY candidate whose only decline rule tests pricing.raroc (any real RAROC is below 1.0)."""
    return {"mode": "DECLINE_ONLY", "qaSampleRate": 0.10, "appealWindowDays": 15, "illustrative": True,
            "schemes": [{
                "code": SCHEME_R, "label": "W2 lane A preview RAROC scheme", "scope": {"segments": ["SME"]},
                "currency": "INR", "maxAmount": 100_000_000,
                "requiredEvidence": ["spreadConfirmed", "ratingConfirmed"],
                "declineWhen": [{"id": "RAROC_BELOW", "label": "RAROC below appetite", "fact": "pricing.raroc",
                                 "op": "LT", "value": 1.0, "reasonCode": "DR_CREDIT_POLICY"}],
                "approveWhen": []}]}


def affects_rule_facts(payload, service):
    """Whether an outage of `service` leaves out facts the candidate's rules or scope test (the preview's
    affectsRuleFacts): origination-service always (its scheme tag decides scope), risk-service only when a rule tests
    rating.pd (the one fact it states on the decision-of-record basis), portfolio-service never (later performance)."""
    if service == "portfolio-service":
        return False
    if service == "risk-service":
        return any(str(r.get("fact", "")).strip().lower() == "rating.pd" for sc in payload["schemes"]
                   for lst in ("declineWhen", "approveWhen") for r in sc.get(lst) or [])
    return True


def draft(payload, code=CODE):
    return call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": "AUTO_DECISION_POLICY", "code": code,
                                                 "payload": payload, "effectiveFrom": "2026-01-01",
                                                 "rationale": "w2 lane A preview e2e"}, actor=AUTHOR)


def deal(tag, scheme=SCHEME, priced=True):
    cp = H.make_cp(tag, "rm.user", segment="SME")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 50_000_000,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": 40_000_000, "secured": True, "scheme": scheme}, actor="rm.user"), f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    if priced:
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
    # Routing is not gated on pricing: this deal is routed and approved with NO pricing of record, so its decision row
    # carries the primitives' defaults (RAROC 0.0, not below hurdle) — which the preview must never read as a price.
    unpriced = deal("PvU", scheme=SCHEME_R, priced=False)
    st, rs = call("GET", f"/risk/api/risk/{unpriced}")
    check("the unpriced deal has no pricing of record", st == 200 and not (rs or {}).get("pricing"), (st, str(rs)[:200]))
    H.route_and_decide(unpriced, "APPROVE", "Approved by people without a price of record")
    st, ix = call("POST", "/decision/api/decision-memory/index", actor="credit.officer", timeout=600)
    check("the decision memory index refreshes", st == 200, (st, msg(ix)[:200]))
    before = {r: H.figures_of_record(r) for r in list(refs.values()) + [unpriced]}
    st, mem0 = call("GET", "/decision/api/decision-memory/status", actor=MRM_SIGNER)

    print("== 2. a candidate DECLINE_ONLY draft (unsigned, inactive) ==")
    d = must(*draft(policy()), "candidate draft")
    version = d["version"]
    check("the candidate is inactive", d.get("active") is False, d)
    st, b = draft(dict(policy(), mode="APPROVE_AND_DECLINE"))
    # BDB week 3: 400 unless the approval rules hold (this payload states no approveCaps / full evidence / AUTO_APPROVE QA).
    check("APPROVE_AND_DECLINE without the approval rules is refused at draft (400)",
          st == 400 and "APPROVE_AND_DECLINE" in msg(b), (st, msg(b)[:200]))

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
    sel, ev, nev = p.get("casesSelected"), p.get("casesEvaluated"), p.get("casesNotEvaluated")
    check("the run is bounded and says so: a time budget, the truncation fields and the case cap", isinstance(
        p.get("timeBudgetSeconds"), int) and p["timeBudgetSeconds"] > 0 and isinstance(sel, int) and isinstance(ev, int)
          and isinstance(nev, int) and sel == ev + nev and ev >= p.get("casesConsidered", 0)
          and isinstance(p.get("caseCapApplied"), bool) and p.get("caseCap") == 500
          and (p["caseCapApplied"] is False or p.get("caseCapNote")),
          {k: p.get(k) for k in ("timeBudgetSeconds", "casesInScope", "casesSelected", "casesEvaluated",
                                 "casesNotEvaluated", "caseCap", "caseCapApplied")})
    check("not truncated on this book: every selected case was evaluated", p.get("truncated") is False and nev == 0
          and "truncatedNote" not in p, (p.get("truncated"), nev, p.get("truncatedNote")))
    # An outage entry (none on a healthy stack) says what it left out: origination always states rule facts, risk only
    # the PD (this candidate tests it), so the model-risk ack refuses such a preview; portfolio-service only the later
    # performance no rule reads.
    outs = p.get("upstreamOutages") or []
    check("every upstream outage says whether it affects rule facts (portfolio-service: no) and its effect",
          all(isinstance(o.get("affectsRuleFacts"), bool) and o.get("effect")
              and o["affectsRuleFacts"] == affects_rule_facts(policy(), o.get("service")) for o in outs), outs)

    print("== 4b. a fact the decision row cannot state is NOT_STATED, never its defaulted primitive ==")
    dr = must(*draft(raroc_policy(), code=CODE_R), "RAROC candidate draft")
    pr = must(*preview(CODE_R, dr["version"]), "RAROC candidate preview")
    uc = next((c for c in pr.get("cases") or [] if c.get("applicationReference") == unpriced), None)
    check("the RAROC candidate's preview carries the truncation fields and is not truncated on this book",
          pr.get("truncated") is False and pr.get("casesNotEvaluated") == 0
          and pr.get("casesSelected") == pr.get("casesEvaluated"),
          {k: pr.get(k) for k in ("truncated", "casesSelected", "casesEvaluated", "casesNotEvaluated")})
    # No rule of this candidate tests rating.pd, so a risk-service outage (none on a healthy stack) would not affect it.
    check("an outage under the RAROC candidate says whether it affects rule facts (risk-service: no, no rule tests the PD)",
          all(isinstance(o.get("affectsRuleFacts"), bool) and o.get("effect")
              and o["affectsRuleFacts"] == affects_rule_facts(raroc_policy(), o.get("service"))
              for o in pr.get("upstreamOutages") or []), pr.get("upstreamOutages"))
    check("the unpriced approval is previewed on the decision-of-record basis", uc is not None
          and uc.get("inputsBasis") == "DECISION_OF_RECORD" and uc.get("peopleOutcome") == "APPROVE", uc)
    check("its pricing.raroc is NOT_STATED with the reason (the row's 0.0 is not a price)", uc is not None and any(
        "pricing.raroc" in str(x) for x in uc.get("notStated") or []), (uc or {}).get("notStated"))
    check("it REFERs: the RAROC rule is NOT_EVALUATED, never a would-be decline on RAROC 0", uc is not None
          and uc.get("wouldBeOutcome") == "REFER" and not uc.get("reasonCodes")
          and any("RAROC_BELOW" in str(x) and "NOT_EVALUATED" in str(x) for x in uc.get("referReasons") or []),
          {k: (uc or {}).get(k) for k in ("wouldBeOutcome", "reasonCodes", "referReasons")})
    wbr = {x["applicationReference"] for x in pr.get("wouldBeDeclinesOfApprovedDeals") or []}
    check("the unpriced approval is not listed as a would-be decline of an approved deal", unpriced not in wbr, sorted(wbr))
    check("no decision-of-record case is a would-be decline on the RAROC rule", not [
        c["applicationReference"] for c in pr.get("cases") or []
        if c.get("inputsBasis") == "DECISION_OF_RECORD" and "RAROC_BELOW" in (c.get("ruleIds") or [])])
    check("the unpriced deal's figures and decision of record are byte-identical", H.figures_of_record(unpriced) == before[unpriced])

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
