#!/usr/bin/env python3
"""
BDB H.2 + H.3 — the AUTO_DECISION_POLICY rule pack and the automated decision path.

Asserts, through the gateway on the integrated stack:
  * the validator: APPROVE_AND_DECLINE, an advisory input (RAG, macro, AI CAM, Auto-scoring, bureau …), a missing
    confirmed spread, a bureau-only cap and an unknown decline reason are each refused at draft (400);
  * sign-off is dual and personal (the author cannot sign; one person cannot sign both controls);
  * the shipped pack is OFF: a scheme-tagged deal routes exactly as before — no evaluation row, no automated field;
  * an UNSIGNED (half-signed) DECLINE_ONLY draft decides nothing;
  * DECLINE_ONLY: out of scope (no tag / above cap), missing evidence (KYC) and a kill-switch suspension each REFER and the
    route is the ordinary human route; a deal in scope whose decline rule holds is AUTO_DECLINED — DECIDED / DECLINE,
    decisionMode AUTOMATED, decidedBy policy:<code>@<v>, authorisedBy the two signers, reason codes, pins — the
    application is DECLINED, the trail names system.auto-decision (SYSTEM), a re-route is refused, and the replay
    reproduces the evaluation and writes nothing; the pins name the spread version and the pricing row by id;
  * H.0 rule 4 — a not-final input is UNSTATED, never false: a decline rule on kycVerified FALSE REFERs a deal whose
    KYC is IN_PROGRESS, a decline rule on screeningClear FALSE REFERs a deal with an OPEN hit, and still declines a
    deal whose hit was EXITed (the terminal adverse disposition);
  * a DECLINE_REASON retired after the pack was signed is never written: the firing rule REFERs naming
    REASON_CODE_INACTIVE, and the replay reproduces the pack's own outcome, marking the register at the time;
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
    if payload.get("mode") not in ("OFF", "SHADOW"):
        # H.6: a version that decides cases needs the model-risk signer's impact-preview acknowledgement.
        must(*call("POST", f"/config/api/rulepacks/{d['id']}/preview-ack", actor=MRM_SIGNER), f"preview-ack {label}")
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
        # BDB week 3: APPROVE_AND_DECLINE is 400 unless the approval rules hold (approveCaps, every evidence item,
        # AUTO_APPROVE sampled) — this pack states none of them.
        ("APPROVE_AND_DECLINE without the approval rules", policy(mode="APPROVE_AND_DECLINE"), "APPROVE_AND_DECLINE"),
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
    # H.0 rule 5: the spread and the price the facts came from, by version / id, as their owners state them.
    chain = must(*call("GET", f"/origination/api/applications/{ref_d}/spread/versions"), "spread versions")
    latest_sv = max(chain, key=lambda v: v.get("versionNo") or 0) if isinstance(chain, list) and chain else {}
    sp = pins.get("spreadOfRecord") or {}
    check("pins name the spread of record by version (the chain's latest, confirmed version)",
          latest_sv.get("confirmed") is True and sp.get("versionNo") == latest_sv.get("versionNo")
          and sp.get("confirmedBy") == latest_sv.get("confirmedBy") and sp.get("status") != "NOT_STATED", (sp, latest_sv))
    risk_now = must(*call("GET", f"/risk/api/risk/{ref_d}"), "risk summary")
    priced = (risk_now or {}).get("pricing") or {}
    pp = pins.get("pricing") or {}
    check("pins name the pricing row the facts came from, by id, and whether it is the accepted price of record",
          pp.get("pricingResultId") is not None and pp.get("pricingResultId") == priced.get("id")
          and pp.get("priceOfRecordAccepted") is bool(priced.get("acceptedBy")), (pp, priced.get("id")))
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

    print("== 8. suspension: the scheme REFERs while suspended (the H.5 kill switch) ==")
    # H.5 absorbed AUTO_DECISION_SUSPENSION into AUTO_DECISION_CONTROL: the retired master refuses a write, and the
    # switch is pulled through decision-service by one person holding CRO / Head of Credit.
    st, bad = call("POST", "/config/api/masters/AUTO_DECISION_SUSPENSION",
                   {"recordKey": f"{CODE}", "jurisdiction": None,
                    "payload": {"packCode": CODE, "suspended": True, "reason": "lane A e2e suspension"}}, actor="config.admin")
    check("the retired AUTO_DECISION_SUSPENSION master refuses a write (400)", st == 400, (st, msg(bad)[:200]))
    sw = must(*call("POST", "/decision/api/auto-decision/control/suspend",
                    {"scope": "SCHEME", "packCode": CODE, "schemeCode": SCHEME, "reason": "lane A e2e suspension"},
                    actor="cro"), "pull the kill switch for the scheme")
    st, bad = call("POST", "/decision/api/auto-decision/control/suspend",
                   {"scope": "SCHEME", "schemeCode": SCHEME}, actor="cro")
    check("a suspension without a reason is 400", st == 400, (st, msg(bad)[:200]))
    cp_s = H.make_cp("LaneASusp", "rm.user", segment="SME")
    ref_s = deal(cp_s)
    r_s = must(*call("POST", f"/decision/api/decisions/{ref_s}/route", actor="credit.ops"), "route while suspended")
    assert_human_route("suspended", r_s)
    e_s = evaluations(ref_s)["evaluations"]
    check("suspended: REFER naming SUSPENDED", e_s and e_s[0]["outcome"] == "REFER"
          and any(x.startswith("SUSPENDED") for x in e_s[0]["referReasons"]), e_s)
    rq = must(*call("POST", "/decision/api/auto-decision/control/resume-requests",
                    {"recordKey": sw["recordKey"], "reason": "lane A e2e lifted"}, actor="cro"), "request resumption")
    must(*call("POST", f"/decision/api/auto-decision/control/resume-requests/{rq['id']}/approve",
               {"comment": "lane A e2e lifted"}, actor="credit.head"), "approve resumption")

    print("== 8b. H.0 rule 4: a not-final KYC / screening input is unstated — REFER, never a decline ==")
    # Neither kycVerified nor screeningClear is REQUIRED evidence here, so only the decline rules can act on them: the
    # fact must be left out (NOT_EVALUATED -> REFER) while it is not final, never read as false.
    activate(policy(scheme={
        "requiredEvidence": ["spreadConfirmed", "ratingConfirmed"],
        "declineWhen": [
            {"id": "KYC_NOT_VERIFIED", "label": "KYC not verified", "fact": "kycVerified", "op": "FALSE",
             "reasonCode": "DR_CREDIT_POLICY"},
            {"id": "SCREENING_NOT_CLEAR", "label": "Screening not clear", "fact": "screeningClear", "op": "FALSE",
             "reasonCode": "DR_CREDIT_POLICY"}]}), "DECLINE_ONLY on the KYC / screening facts")

    def automated(ref):
        hist = must(*call("GET", f"/decision/api/decisions/{ref}/history"), f"history {ref}")
        return [h for h in (hist if isinstance(hist, list) else []) if h.get("decisionMode") == "AUTOMATED"]

    # 8b-i. KYC IN_PROGRESS (a counterparty whose KYC was never verified)
    cp_k = H.make_cp("LAKycWip", "rm.user", segment="SME", kyc=False)
    _, cp_k_now = call("GET", f"/counterparty/api/counterparties/by-reference/{cp_k['reference']}")
    check("the counterparty's KYC is IN_PROGRESS (not final)",
          isinstance(cp_k_now, dict) and cp_k_now.get("kycStatus") == "IN_PROGRESS", (cp_k_now or {}).get("kycStatus")
          if isinstance(cp_k_now, dict) else cp_k_now)
    ref_k = deal(cp_k)
    r_k = must(*call("POST", f"/decision/api/decisions/{ref_k}/route", actor="credit.ops"), "route KYC in progress")
    assert_human_route("KYC IN_PROGRESS", r_k)
    e_k = evaluations(ref_k)["evaluations"]
    check("KYC IN_PROGRESS + a kycVerified FALSE decline rule: REFER naming the rule NOT_EVALUATED (never AUTO_DECLINE)",
          len(e_k) == 1 and e_k[0]["outcome"] == "REFER" and e_k[0].get("decisionId") is None
          and any(x.startswith("NOT_EVALUATED") and "KYC_NOT_VERIFIED" in x for x in e_k[0]["referReasons"]), e_k)
    facts_k = ((e_k[0].get("inputs") or {}).get("facts") or {}) if e_k else {}
    check("kycVerified is left out of the stored facts (unstated, not false)", "kycVerified" not in facts_k, facts_k)
    notes_k = ((e_k[0].get("pins") or {}).get("evidenceNotStated") or []) if e_k else []
    check("the pins say why kycVerified is not stated (IN_PROGRESS is not final)",
          any("IN_PROGRESS" in str(n) and "kycVerified" in str(n) for n in notes_k), notes_k)
    check("KYC IN_PROGRESS: nothing was decided automatically", automated(ref_k) == [])

    # 8b-ii. an OPEN screening hit (KYC verified; the screening run always raises a weak name match, OPEN)
    cp_o = H.make_cp("LAScrOpen", "rm.user", segment="SME")
    ref_o = deal(cp_o)
    hits_o = must(*call("POST", f"/counterparty/api/counterparties/{cp_o['id']}/screening/run",
                        actor="compliance.officer"), "screening run")
    check("the screening run left a hit OPEN", isinstance(hits_o, list)
          and any(h.get("disposition") == "OPEN" for h in hits_o), hits_o)
    r_o = must(*call("POST", f"/decision/api/decisions/{ref_o}/route", actor="credit.ops"), "route with an open hit")
    assert_human_route("open screening hit", r_o)
    e_o = evaluations(ref_o)["evaluations"]
    check("an OPEN hit + a screeningClear FALSE decline rule: REFER naming the rule NOT_EVALUATED",
          len(e_o) == 1 and e_o[0]["outcome"] == "REFER" and e_o[0].get("decisionId") is None
          and any(x.startswith("NOT_EVALUATED") and "SCREENING_NOT_CLEAR" in x for x in e_o[0]["referReasons"]), e_o)
    facts_o = ((e_o[0].get("inputs") or {}).get("facts") or {}) if e_o else {}
    check("an OPEN hit: screeningClear unstated, kycVerified stated true (VERIFIED is final)",
          "screeningClear" not in facts_o and facts_o.get("kycVerified") is True, facts_o)
    check("an OPEN hit: nothing was decided automatically", automated(ref_o) == [])

    # 8b-iii. control: a hit EXITED (the terminal adverse disposition) is a stated false, and the rule declines
    cp_x = H.make_cp("LAScrExit", "rm.user", segment="SME")
    ref_x = deal(cp_x)
    hits_x = must(*call("POST", f"/counterparty/api/counterparties/{cp_x['id']}/screening/run",
                        actor="compliance.officer"), "screening run (exit)")
    for h in hits_x if isinstance(hits_x, list) else []:
        must(*call("POST", f"/counterparty/api/counterparties/screening/{h['id']}/disposition",
                   {"disposition": "EXIT", "note": "lane A e2e: relationship exited"}, actor="compliance.officer"),
             f"exit hit {h['id']}")
    st, d_x = call("POST", f"/decision/api/decisions/{ref_x}/route", actor="credit.ops")
    d_x = d_x if isinstance(d_x, dict) else {}
    check("every hit EXITED + a screeningClear FALSE decline rule: AUTO_DECLINE (a final adverse fact still decides)",
          st == 200 and d_x.get("status") == "DECIDED" and d_x.get("outcome") == "DECLINE"
          and d_x.get("decisionMode") == "AUTOMATED" and d_x.get("reasonCodes") == ["DR_CREDIT_POLICY"], (st, d_x))
    e_x = evaluations(ref_x)["evaluations"]
    facts_x = ((e_x[0].get("inputs") or {}).get("facts") or {}) if e_x else {}
    check("an EXITED hit: screeningClear is stated false", facts_x.get("screeningClear") is False, facts_x)

    print("== 8c. a DECLINE_REASON retired after the pack was signed: REFER, never a decline on it ==")
    rc = f"DR_LA{SUF}"
    reason_payload = {"label": "Lane A retirable reason", "customerText": "Your application is outside our current appetite."}
    rrec = must(*call("POST", "/config/api/masters/DECLINE_REASON",
                      {"recordKey": rc, "jurisdiction": None, "payload": reason_payload}, actor="config.admin"),
                "submit decline reason")
    must(*call("POST", f"/config/api/masters/records/{rrec['id']}/approve", actor="config.checker"), "approve decline reason")
    activate(policy(scheme={"declineWhen": [{"id": "PD_ABOVE_RC", "label": "PD above appetite", "fact": "rating.pd",
                                             "op": "GT", "value": 0.0, "reasonCode": rc}]}), "pack naming the retirable code")
    retire = must(*call("POST", "/config/api/masters/DECLINE_REASON",
                        {"recordKey": rc, "jurisdiction": None, "payload": dict(reason_payload, active=False)},
                        actor="config.admin"), "retire decline reason")
    must(*call("POST", f"/config/api/masters/records/{retire['id']}/approve", actor="config.checker"), "approve retirement")
    _, codes = call("GET", "/config/api/masters/DECLINE_REASON")
    now = [c for c in (codes if isinstance(codes, list) else []) if c.get("recordKey") == rc]
    check("the code's record of record says active:false (retired after the pack was signed)",
          len(now) == 1 and (now[0].get("payload") or {}).get("active") is False, now)
    cp_r = H.make_cp("LARetired", "rm.user", segment="SME")
    ref_r = deal(cp_r)
    r_r = must(*call("POST", f"/decision/api/decisions/{ref_r}/route", actor="credit.ops"), "route under a retired code")
    assert_human_route("retired reason code", r_r)
    e_r = evaluations(ref_r)["evaluations"]
    check("a retired code: REFER naming REASON_CODE_INACTIVE and the code; no decision linked",
          len(e_r) == 1 and e_r[0]["outcome"] == "REFER" and e_r[0].get("decisionId") is None
          and any(x.startswith("REASON_CODE_INACTIVE") and rc in x for x in e_r[0]["referReasons"]), e_r)
    check("a retired code: nothing was decided automatically and no customer reason was written",
          automated(ref_r) == [] and not (e_r and e_r[0].get("reasonCodes")), e_r[:1])
    rep_r = must(*call("GET", f"/decision/api/auto-decisions/{e_r[0]['id']}/replay"), "replay the retired-code REFER") if e_r else {}
    check("the replay reproduces the pack's own outcome on the stored inputs and marks the register at the time",
          rep_r.get("reproduced") is True and rep_r.get("replayedOutcome") == "AUTO_DECLINE"
          and rep_r.get("recordedOutcome") == "REFER" and rep_r.get("reasonCodeInactiveAtTheTime") is True
          and rep_r.get("replayedReasonCodes") == [rc], rep_r)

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
