#!/usr/bin/env python3
"""
Decisioning loop closure — e2e (P1 track 2).

Three connected additions to the credit-decision lane, all behaviour-preserving
(inert unless the new path is exercised):

  1. CONDITIONAL_APPROVE (or APPROVE) carrying structured conditions of sanction
     materialises them into the pre-disbursement CP register (source=SANCTION),
     so the existing gate enforces them. A blank facilityRef fans out to every
     facility on the deal.
  2. A sanction letter is generated from the approved decision through the
     existing DocGen machinery — DRAFT + advisory, quoting the deterministic
     approved facilities/pricing + conditions, human-confirmed with maker≠checker.
  3. A COMMITTEE authority tier (flagged in the DOA_MATRIX pack) requires a
     QUORUM of distinct approving votes; the router of the deal cannot vote and
     no member votes twice (SoD); the decision finalises only on quorum.
     Since R3 that quorum is NOT a second state machine in decision-service: routing a
     committee tier CONVENES a multi-actor approval gate on the lifecycle's approval stage
     in workflow-service's WorkflowEngine, and every vote is recorded there — so the gate's
     actorType derivation, SoD, tally and stage transition are the engine's, and block /
     unblock / send-back / withdraw / SLA act on the committee as on any other stage. These
     assertions check the gate from BOTH ends: the decision-service contract above is
     unchanged, and the engine really holds the state behind it.

The committee DOA_MATRIX flag is authored into a transient IN-RBI pack version at
the start and RESTORED (original payload re-authored + dual-signed) in a finally
block, so the shared DB is left with the seeded single-approver semantics and no
other suite is perturbed. This suite is registered LAST in run_regression.
"""
import copy
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def line(v):
    return {"value": v, "sourceDocument": "dec.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def gate_of(ref, stage="APPROVAL"):
    """The engine's approval gate behind a committee decision (workflow-service, not this one)."""
    st, g = call("GET", f"/workflow/api/workflow/instances/{ref}/approval-gates/{stage}")
    return st, g


def wf_stages(ref):
    st, v = call("GET", f"/workflow/api/workflow/instances/{ref}")
    if st != 200 or not isinstance(v, dict):
        return {}, {}
    return {x["stageKey"]: x for x in v["stages"]}, v["instance"]


def rated_deal(suffix, amount):
    """cp -> app -> spread -> confirm -> rate -> rating/confirm; returns (ref, facility_ref)."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Decisioning {suffix} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"DEC{suffix}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "cp")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    ref = must(st, app, "app")["reference"]
    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    facs = must(st, facs, "facilities")
    return ref, facs[0]["reference"]


# ============================================================ committee-pack author/restore

st, cur = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
cur = must(st, cur, "current DOA_MATRIX")
original_payload = copy.deepcopy(cur["payload"])
pack_code = cur["code"]
levels = cur["payload"]["levels"]


def max_for(auth):
    for lv in levels:
        if lv.get("authority") == auth:
            return lv.get("max_amount")
    return None


co_max = max_for("CREDIT_OFFICER") or 250_000_000
cc_max = max_for("CREDIT_COMMITTEE") or 1_000_000_000
committee_amount = (co_max + cc_max) / 2.0     # lands in the CREDIT_COMMITTEE band


def author_committee_pack():
    payload = copy.deepcopy(original_payload)
    for lv in payload["levels"]:
        if lv.get("authority") == "CREDIT_COMMITTEE":
            lv["committee"] = True
            lv["quorum"] = 2
    st, draft = call("POST", "/config/api/rulepacks",
                     {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": pack_code, "payload": payload},
                     actor="pack.author.alice")
    draft = must(st, draft, "author committee pack")
    did = draft["id"]
    call("POST", f"/config/api/rulepacks/{did}/signoff?control=policy", actor="policy.betty")
    st, signed = call("POST", f"/config/api/rulepacks/{did}/signoff?control=model-risk", actor="modelrisk.carol")
    must(st, signed, "sign committee pack")


def restore_original_pack():
    st, draft = call("POST", "/config/api/rulepacks",
                     {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": pack_code,
                      "payload": original_payload}, actor="pack.author.alice")
    if st != 200:
        print(f"  WARN  could not re-author original DOA_MATRIX ({st})")
        return
    did = draft["id"]
    call("POST", f"/config/api/rulepacks/{did}/signoff?control=policy", actor="policy.betty")
    call("POST", f"/config/api/rulepacks/{did}/signoff?control=model-risk", actor="modelrisk.carol")


try:
    author_committee_pack()
    st, chk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    chk = must(st, chk, "committee pack active")
    cc = next((lv for lv in chk["payload"]["levels"] if lv.get("authority") == "CREDIT_COMMITTEE"), {})
    check("committee DOA_MATRIX active (CREDIT_COMMITTEE flagged, quorum 2)",
          cc.get("committee") is True and cc.get("quorum") == 2, str(cc))

    # ============================================================ 3. committee / quorum
    print("\n== 3. Committee / quorum decision mode ==")
    cref, _ = rated_deal("CMTE", committee_amount)
    # Route by a committee member -> that member becomes the proposer and cannot vote (SoD).
    st, routed = call("POST", f"/decision/api/decisions/{cref}/route", actor="credit.committee")
    routed = must(st, routed, "route committee deal")
    check("deal routed to CREDIT_COMMITTEE in committee mode",
          routed["requiredAuthority"] == "CREDIT_COMMITTEE" and routed["committeeMode"] is True,
          f"{routed.get('requiredAuthority')} committee={routed.get('committeeMode')}")
    check("quorum required = 2, status PENDING_APPROVAL, router recorded",
          routed["quorumRequired"] == 2 and routed["status"] == "PENDING_APPROVAL"
          and routed["routedBy"] == "credit.committee", str(routed))

    # ---- THE COMMITTEE'S STATE IS IN THE ENGINE, not in this service ----
    # Routing a committee tier arms a multi-actor approval gate on the lifecycle's approval stage.
    # Everything below reads it from workflow-service directly, so a committee that was merely
    # "tallied with the same arithmetic" locally would fail here.
    check("the decision names the WORKFLOW stage that hosts its gate",
          routed.get("approvalGateStageKey") == "APPROVAL", str(routed.get("approvalGateStageKey")))
    st, g = gate_of(cref)
    g = must(st, g, "engine approval gate for the committee deal")
    check("workflow-service holds an ARMED gate for this deal: quorum 2, router excluded, 0 votes",
          g["armed"] is True and g["quorum"] == 2 and g["excludedActor"] == "credit.committee"
          and g["approvals"] == 0 and g["satisfied"] is False and g["stageStatus"] == "IN_PROGRESS",
          str({k: g.get(k) for k in ("armed", "quorum", "excludedActor", "approvals", "satisfied",
                                     "stageStatus")}))
    # The grade of record, captured before a single vote is cast.
    st, rb = call("GET", f"/risk/api/risk/{cref}")
    rb = must(st, rb, "risk before the committee sits")
    cmte_grade_before, cmte_pd_before = rb["rating"]["finalGrade"], rb["rating"]["pd"]

    body = {"outcome": "APPROVE", "role": "CREDIT_COMMITTEE", "rationale": "Within appetite"}
    st, r = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="credit.committee")
    check("the member who routed the deal cannot vote (SoD) -> 403", st == 403, f"{st} {r}")
    # WHOSE refusal it is, is the point of this round: the router exclusion is enforced by the
    # ENGINE's gate, so the 403 is relayed from workflow-service rather than decided locally. If
    # the committee were still tallied in decision-service this message could not say so.
    check("the router's 403 is the ENGINE's refusal, relayed",
          "Workflow engine refused" in str(r), str(r))
    st, r = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="analyst.user")
    check("insufficient-authority actor cannot vote -> 403", st == 403, f"{st} {r}")
    # BOTH DIRECTIONS on where each refusal comes from: ranking delegated authority is NOT the
    # engine's job and stays here, so this 403 must NOT be an engine relay. Asserting only the
    # first message would pass just as well if everything were relayed, or nothing was.
    check("the insufficient-authority 403 is decided HERE (DoA ranking is not the engine's job)",
          "Workflow engine refused" not in str(r) and "CREDIT_COMMITTEE" in str(r), str(r))
    st, g = gate_of(cref)
    g = must(st, g, "gate after the two refusals")
    check("neither refused attempt reached the engine's round (still 0 approvals, 0 dissents)",
          g["approvals"] == 0 and g["dissents"] == 0, str((g.get("approvals"), g.get("dissents"))))

    st, v1 = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="cro")
    v1 = must(st, v1, "vote 1 (cro)")
    check("first approving vote leaves the decision PENDING_APPROVAL (quorum not met)",
          v1["status"] == "PENDING_APPROVAL" and v1.get("outcome") is None, str(v1.get("status")))
    st, g = gate_of(cref)
    g = must(st, g, "gate after vote 1")
    check("the first vote landed in the ENGINE's gate (1 of 2), stage still open",
          g["approvals"] == 1 and g["satisfied"] is False and g["stageStatus"] == "IN_PROGRESS",
          str({k: g.get(k) for k in ("approvals", "satisfied", "stageStatus")}))
    check("the engine recorded the voter with a SERVER-derived actorType and the DoA role this"
          " service resolved",
          len(g["recordedApprovals"]) == 1
          and g["recordedApprovals"][0]["approver"] == "cro"
          and g["recordedApprovals"][0]["approverType"] == "HUMAN"
          and g["recordedApprovals"][0]["approverRole"] in ("CRO", "CREDIT_COMMITTEE", "BOARD_COMMITTEE"),
          str(g.get("recordedApprovals")))
    st, dup = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="cro")
    check("a member cannot vote twice (SoD) -> 403", st == 403, f"{st}")
    check("the double-vote 403 is the ENGINE's refusal too (one SoD implementation, not two)",
          "Workflow engine refused" in str(dup), str(dup))

    st, v2 = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="credit.officer.bot")
    v2 = must(st, v2, "vote 2 (credit.officer.bot)")
    check("second approving vote meets quorum -> DECIDED",
          v2["status"] == "DECIDED" and v2["outcome"] == "APPROVE", str(v2))
    check("finalised as a COMMITTEE decision", v2["decidedBy"] == "COMMITTEE", str(v2.get("decidedBy")))
    st, after = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="demo.user")
    check("no vote accepted after the decision is DECIDED -> 409", st == 409, f"{st}")
    st, votes = call("GET", f"/decision/api/decisions/{cref}/votes")
    votes = must(st, votes, "votes")
    voters = sorted(v["voter"] for v in votes)
    check("exactly the two qualifying votes recorded (no rejected attempts persisted)",
          voters == ["credit.officer.bot", "cro"], str(voters))
    check("the votes are READ BACK FROM THE ENGINE (source=ENGINE on every row)",
          len(votes) == 2 and all(v.get("source") == "ENGINE" for v in votes),
          str([v.get("source") for v in votes]))
    check("the Committee Room's columns survive the move (voter / voterRole / voteOutcome / castAt)",
          len(votes) >= 1 and all(v.get("voterRole") and v.get("voteOutcome") == "APPROVE"
                                  and v.get("castAt") and v.get("dissent") is False for v in votes),
          str([(v.get("voterRole"), v.get("voteOutcome"), v.get("dissent")) for v in votes]))

    # The quorum CLOSED THE STAGE and moved the lifecycle — the committee is a stage, so this is
    # the ordinary stage machinery, not committee-specific code.
    st, g = gate_of(cref)
    g = must(st, g, "gate after quorum")
    check("the engine's gate is satisfied and its stage COMPLETE",
          g["satisfied"] is True and g["approvals"] == 2 and g["stageStatus"] == "COMPLETE",
          str({k: g.get(k) for k in ("satisfied", "approvals", "stageStatus")}))
    by_key, inst = wf_stages(cref)
    check("the APPROVAL stage records who closed it and that they were HUMAN",
          by_key.get("APPROVAL", {}).get("completedBy") == "credit.officer.bot"
          and by_key.get("APPROVAL", {}).get("completedByType") == "HUMAN",
          str(by_key.get("APPROVAL")))
    check("the lifecycle cursor moved past the satisfied committee",
          inst.get("currentStageKey") not in (None, "APPROVAL"), str(inst.get("currentStageKey")))

    # The engine's OWN trail carries the committee acts, with the quorum arithmetic it acted on.
    st, wtrail = call("GET", f"/workflow/api/audit/subject?type=WorkflowInstance&id={cref}")
    wtrail = must(st, wtrail, "engine trail for the committee deal")
    wrec = [e for e in wtrail if e.get("eventType") == "WORKFLOW_APPROVAL_RECORDED"]
    wmet = [e for e in wtrail if e.get("eventType") == "WORKFLOW_APPROVAL_QUORUM_MET"]
    check("both votes are on the ENGINE's append-only trail, stamped HUMAN with the voter named",
          len(wrec) == 2 and all(e.get("actorType") == "HUMAN" and bool(e.get("actor")) for e in wrec),
          str([(e.get("actor"), e.get("actorType")) for e in wrec]))
    check("the engine stamped exactly one QUORUM_MET, quoting 2 of 2",
          len(wmet) == 1 and (wmet[0].get("detail") or {}).get("approvals") == 2
          and (wmet[0].get("detail") or {}).get("quorum") == 2, str(wmet))
    # And THIS service's own committee events are unchanged — the shipped audit contract.
    st, dtrail = call("GET", f"/decision/api/audit/subject?type=Application&id={cref}")
    dtrail = must(st, dtrail, "decision trail for the committee deal")
    cast = [e for e in dtrail if e.get("eventType") == "COMMITTEE_VOTE_CAST"]
    metq = [e for e in dtrail if e.get("eventType") == "COMMITTEE_QUORUM_MET"]
    recd = [e for e in dtrail if e.get("eventType") == "DECISION_RECORDED"]
    check("decision-service still emits COMMITTEE_VOTE_CAST x2, COMMITTEE_QUORUM_MET and"
          " DECISION_RECORDED (the shipped audit contract)",
          len(cast) == 2 and len(metq) == 1 and len(recd) == 1
          and all(e.get("actorType") == "HUMAN" for e in cast + metq + recd),
          str({"cast": len(cast), "met": len(metq), "recorded": len(recd)}))

    # AUTHORITATIVE FIGURES UNCHANGED by the whole committee round.
    st, ra = call("GET", f"/risk/api/risk/{cref}")
    ra = must(st, ra, "risk after the committee sat")
    check("authoritative grade + PD byte-identical before and after the committee round",
          ra["rating"]["finalGrade"] == cmte_grade_before and ra["rating"]["pd"] == cmte_pd_before,
          f"{cmte_grade_before}/{cmte_pd_before} -> {ra['rating']['finalGrade']}/{ra['rating']['pd']}")

    # ============================================================ 3b. the committee IS a stage
    print("\n== 3b. Block / unblock / withdraw act on a committee like any other stage ==")
    cref2, _ = rated_deal("CMTB", committee_amount)
    st, routed2 = call("POST", f"/decision/api/decisions/{cref2}/route", actor="credit.ops")
    routed2 = must(st, routed2, "route the second committee deal")
    check("second committee deal routed with a gate on APPROVAL",
          routed2["committeeMode"] is True and routed2.get("approvalGateStageKey") == "APPROVAL",
          str((routed2.get("committeeMode"), routed2.get("approvalGateStageKey"))))
    st, _ = call("POST", f"/workflow/api/workflow/instances/{cref2}/stages/APPROVAL/block",
                 {"reason": "chair unavailable"}, actor="credit.ops")
    must(st, _, "block the committee's stage")
    st, blocked = call("POST", f"/decision/api/decisions/{cref2}/decide", body, actor="cro")
    check("a BLOCKED committee refuses a vote -> 409, because block works on this stage like any"
          " other", st == 409 and "BLOCKED" in str(blocked), f"{st} {blocked}")
    st, g2 = gate_of(cref2)
    g2 = must(st, g2, "gate while blocked")
    check("the blocked gate recorded nothing and names its reason",
          g2["approvals"] == 0 and g2["blockedReason"] == "chair unavailable",
          str((g2.get("approvals"), g2.get("blockedReason"))))
    st, _ = call("POST", f"/workflow/api/workflow/instances/{cref2}/stages/APPROVAL/unblock",
                 actor="credit.ops")
    must(st, _, "unblock the committee's stage")
    # BOTH DIRECTIONS: the 409 above was the block, not a dead committee — the same actor, the same
    # body and the same deal now succeed.
    st, after_unblock = call("POST", f"/decision/api/decisions/{cref2}/decide", body, actor="cro")
    after_unblock = must(st, after_unblock, "vote after unblock")
    check("UNBLOCKING resumes the committee: the same vote now lands and the deal stays pending",
          after_unblock["status"] == "PENDING_APPROVAL", str(after_unblock.get("status")))
    st, g2b = gate_of(cref2)
    g2b = must(st, g2b, "gate after unblock")
    check("the resumed round holds the vote (1 of 2)", g2b["approvals"] == 1, str(g2b.get("approvals")))
    st, _ = call("POST", f"/workflow/api/workflow/instances/{cref2}/withdraw",
                 {"note": "deal pulled before the committee reconvened"}, actor="credit.ops")
    must(st, _, "withdraw the committee's lifecycle")
    st, gone = call("POST", f"/decision/api/decisions/{cref2}/decide", body,
                    actor="credit.officer.bot")
    check("a WITHDRAWN lifecycle refuses the remaining vote -> 409 (the committee dies with the"
          " deal, with no committee-specific code)", st == 409 and "WITHDRAWN" in str(gone),
          f"{st} {gone}")

    # ============================================================ 3c. the engine's gate is not a second door
    print("\n== 3c. A committee decision is finalised only from a round that honours its routing ==")

    def engine_open(ref, quorum, excluded, actor):
        return call("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates",
                    {"stageKey": "APPROVAL", "quorum": quorum, "excludedActor": excluded,
                     "note": "re-armed directly at the engine"}, actor=actor)

    def engine_vote(ref, actor, outcome="APPROVE"):
        return call("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates/APPROVAL/record",
                    {"outcome": outcome, "rationale": f"direct engine vote by {actor}"}, actor=actor)

    def decision_of(ref):
        st, d = call("GET", f"/decision/api/decisions/{ref}")
        return must(st, d, f"decision of {ref}")

    # (a) The router re-arms its own empty round at quorum 1 with no exclusion, then votes there.
    tref, _ = rated_deal("CMTT", committee_amount)
    must(*call("POST", f"/decision/api/decisions/{tref}/route", actor="credit.committee"), "route tref")
    st, rearm = engine_open(tref, 1, None, "credit.committee")
    must(st, rearm, "the convener re-arms its own empty round (the engine permits a convener this)")
    st, sv = engine_vote(tref, "credit.committee")
    sv = must(st, sv, "the router votes on the round it re-armed")
    check("non-vacuity: the tampered engine gate really reads SATISFIED at quorum 1",
          sv["satisfied"] is True and sv["quorum"] == 1, str((sv.get("satisfied"), sv.get("quorum"))))
    st, r = call("POST", f"/decision/api/decisions/{tref}/decide", body, actor="credit.committee")
    check("the router cannot finalise its own committee from the convergence branch -> 403",
          st == 403 and "routed this deal" in str(r), f"{st} {r}")
    st, r = call("POST", f"/decision/api/decisions/{tref}/decide",
                 {"outcome": "DECLINE", "role": "CREDIT_COMMITTEE", "rationale": "no"}, actor="cro")
    check("a ranked member's /decide does NOT finalise from a gate whose terms were rewritten -> 409",
          st == 409 and "committee terms" in str(r), f"{st} {r}")
    d = decision_of(tref)
    check("the decision is still PENDING_APPROVAL with no outcome (the tampered gate decided nothing)",
          d["status"] == "PENDING_APPROVAL" and d.get("outcome") is None,
          str((d.get("status"), d.get("outcome"))))

    # (b) The terms are intact, but the round holds an approval below the deal's DoA rank.
    uref2, _ = rated_deal("CMTU", committee_amount)
    must(*call("POST", f"/decision/api/decisions/{uref2}/route", actor="credit.ops"), "route uref2")
    must(*engine_vote(uref2, "cro"), "a ranked member votes directly at the engine")
    st, lo = engine_vote(uref2, "credit.officer")
    lo = must(st, lo, "a CREDIT_OFFICER (rank below CREDIT_COMMITTEE) votes directly at the engine")
    check("non-vacuity: the engine counted both and reads SATISFIED at the routed quorum 2",
          lo["satisfied"] is True and lo["quorum"] == 2 and lo["approvals"] == 2,
          str((lo.get("satisfied"), lo.get("quorum"), lo.get("approvals"))))
    st, r = call("POST", f"/decision/api/decisions/{uref2}/decide", body, actor="credit.officer.bot")
    check("finalisation re-ranks every approver: a below-rank approval in the round -> 403",
          st == 403 and "CREDIT_COMMITTEE" in str(r) and "credit.officer" in str(r), f"{st} {r}")
    d = decision_of(uref2)
    check("...and the decision stays PENDING_APPROVAL",
          d["status"] == "PENDING_APPROVAL" and d.get("outcome") is None, str(d.get("status")))

    # (c) Re-routing over a round with votes in flight would hand them to the new decision.
    rref, _ = rated_deal("CMTR", committee_amount)
    first = must(*call("POST", f"/decision/api/decisions/{rref}/route", actor="credit.ops"), "route rref")
    second = must(*call("POST", f"/decision/api/decisions/{rref}/route", actor="credit.ops"),
                  "re-route rref while its round is still EMPTY")
    check("BOTH DIRECTIONS: re-routing over an EMPTY round is allowed (it carries nothing)",
          second["id"] != first["id"] and second["status"] == "PENDING_APPROVAL", str((first["id"], second["id"])))
    must(*call("POST", f"/decision/api/decisions/{rref}/decide", body, actor="cro"), "vote 1 on rref")
    st, r = call("POST", f"/decision/api/decisions/{rref}/route", actor="credit.ops")
    check("re-routing while the committee round holds a vote -> 409 naming the round in flight",
          st == 409 and "in flight" in str(r), f"{st} {r}")
    d = decision_of(rref)
    check("...and the decision the vote was cast on is still the latest one",
          d["id"] == second["id"] and d["status"] == "PENDING_APPROVAL", str((d.get("id"), second["id"])))
    st, fin = call("POST", f"/decision/api/decisions/{rref}/decide", body, actor="credit.officer.bot")
    fin = must(st, fin, "vote 2 on rref")
    check("the legitimate committee still decides after every refusal above (re-check is not a dead end)",
          fin["status"] == "DECIDED" and fin["outcome"] == "APPROVE" and fin["decidedBy"] == "COMMITTEE",
          str((fin.get("status"), fin.get("outcome"), fin.get("decidedBy"))))

    # ============================================================ 1. conditions -> CP register
    print("\n== 1. CONDITIONAL_APPROVE conditions -> CP register ==")
    ref, fac1 = rated_deal("COND", 40_000_000)
    # add a second facility so the fan-out (blank facilityRef) is observable
    st, fac2obj = call("POST", f"/origination/api/applications/{ref}/facilities",
                       {"facilityType": "WORKING_CAPITAL", "amount": 15_000_000, "currency": "INR",
                        "tenorMonths": 12, "purpose": "WC"}, actor="rm.user")
    fac2 = must(st, fac2obj, "second facility")["reference"]
    call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")

    st, neg = call("POST", f"/decision/api/decisions/{ref}/decide",
                   {"outcome": "CONDITIONAL_APPROVE", "role": "CREDIT_OFFICER",
                    "rationale": "conditions to follow"}, actor="credit.officer")
    check("CONDITIONAL_APPROVE with neither free-text nor structured conditions -> 400", st == 400, f"{st} {neg}")

    st, decided = call("POST", f"/decision/api/decisions/{ref}/decide", {
        "outcome": "CONDITIONAL_APPROVE", "role": "CREDIT_OFFICER",
        "rationale": "Sanctioned subject to conditions",
        "conditionsPrecedent": [
            {"code": "COS-CHARGE", "title": "Perfect first charge over new plant & machinery", "mandatory": True},
            {"facilityRef": fac1, "code": "COS-EQUITY", "title": "Promoter equity infusion evidenced",
             "mandatory": True}]}, actor="credit.officer")
    decided = must(st, decided, "decide conditional")
    check("deal DECIDED (single-approver, non-committee tier)",
          decided["status"] == "DECIDED" and decided["outcome"] == "CONDITIONAL_APPROVE"
          and decided.get("committeeMode") is False, str(decided.get("status")))

    # NEGATIVE CONTROL for the gate itself: a single-approver tier opens NO gate, so the armed /
    # approvalGateStageKey signals above are real distinctions rather than values that are always
    # set. The lifecycle instance exists (origination materialised it), so an un-armed gate here is
    # a genuine "no committee", not a missing workflow.
    check("a single-approver decision names no gate stage",
          decided.get("approvalGateStageKey") is None, str(decided.get("approvalGateStageKey")))
    st, ng = gate_of(ref)
    ng = must(st, ng, "gate view for the single-approver deal")
    check("its APPROVAL stage carries NO gate (armed=false, quorum 0) and nothing was recorded",
          ng["armed"] is False and ng["quorum"] == 0 and len(ng["recordedApprovals"]) == 0,
          str({k: ng.get(k) for k in ("armed", "quorum", "recordedApprovals")}))
    st, nv = call("GET", f"/decision/api/decisions/{ref}/votes")
    nv = must(st, nv, "votes on the single-approver deal")
    check("a single-approver decision has no votes at all", nv == [], str(nv))

    st, reg = call("GET", f"/decision/api/cps/{ref}")
    reg = must(st, reg, "cp register")
    sanction = [c for c in reg if c.get("source") == "SANCTION"]
    codes = sorted({c["code"] for c in sanction})
    check("conditions materialised into the CP register as source=SANCTION",
          codes == ["COS-CHARGE", "COS-EQUITY"], str(codes))
    charge = [c for c in sanction if c["code"] == "COS-CHARGE"]
    charge_facs = sorted(c["facilityRef"] for c in charge)
    check("blank-facilityRef condition fanned out to BOTH facilities",
          charge_facs == sorted([fac1, fac2]), str(charge_facs))
    equity = [c for c in sanction if c["code"] == "COS-EQUITY"]
    check("pinned condition attached only to its facility", len(equity) == 1 and equity[0]["facilityRef"] == fac1,
          str([c["facilityRef"] for c in equity]))
    check("materialised CPs are mandatory + OPEN", all(c["mandatory"] and c["status"] == "OPEN" for c in sanction))

    st, gate = call("GET", f"/decision/api/cps/gate/{ref}/{fac1}")
    gate = must(st, gate, "gate fac1")
    blocker_codes = {b["code"] for b in gate.get("blockers", [])}
    check("the pre-disbursement gate now blocks on the sanction conditions",
          gate["canDrawdown"] is False and "COS-CHARGE" in blocker_codes and "COS-EQUITY" in blocker_codes,
          f"canDraw={gate.get('canDrawdown')} blockers={blocker_codes}")

    # clear the sanction CPs on fac1 -> gate opens (proves they're normal, clearable CPs)
    for c in [c for c in sanction if c["facilityRef"] == fac1]:
        call("POST", f"/decision/api/cps/{c['id']}/clear",
             {"evidenceRef": "DMS-DEC", "note": "evidence on file"}, actor="credit.ops")
    st, gate2 = call("GET", f"/decision/api/cps/gate/{ref}/{fac1}")
    gate2 = must(st, gate2, "gate fac1 after clear")
    check("clearing the sanction CPs opens the gate", gate2["canDrawdown"] is True, str(gate2.get("canDrawdown")))

    # ============================================================ 2. sanction letter
    print("\n== 2. Sanction letter on the approved deal ==")
    st, risk_before = call("GET", f"/risk/api/risk/{ref}")
    grade_before = must(st, risk_before, "risk before")["rating"]["finalGrade"]

    st, letter = call("POST", f"/decision/api/decisions/{ref}/sanction-letter", actor="cad.officer")
    letter = must(st, letter, "sanction letter")
    check("sanction letter generated DRAFT + advisory",
          letter["status"] == "DRAFT" and letter["advisory"] is True
          and letter["templateKey"] == "SANCTION_LETTER", str(letter.get("status")))
    check("letter carries the sanction clauses (facilities + conditions)",
          "approved_facilities" in letter["clauseOrder"] and "conditions_precedent" in letter["clauseOrder"],
          str(letter.get("clauseOrder")))
    html = letter.get("html", "")
    check("letter body quotes borrower, a facility, and a condition of sanction",
          "Decisioning COND Ltd" in html and fac1 in html and "COS-CHARGE" in html,
          f"borrower={'Decisioning COND Ltd' in html} fac={fac1 in html} cond={'COS-CHARGE' in html}")

    # ---- ATTRIBUTION: the PERSISTED BODY may not claim a model either ----
    # The audit checks below prove the EVENT is honest; this proves the artefact is. DocGenService
    # .renderHtml used to append "AI-drafted document" into the stored html on every generation, in
    # a service whose generate path calls no model under any configuration — the same false claim as
    # an audit.ai stamp, in the place the borrower reads. The footer now follows the document's own
    # clause rows (a clause is marked llmDrafted only when an addClause polish really ran), so on
    # this template-only letter it must state the deterministic branch. The non-binding /
    # human-confirm half is true either way and must survive.
    check("the sanction letter's footer states it was template-assembled with NO model call",
          "no model was called" in html and "non-binding until human-confirmed" in html, html[-260:])
    check("the persisted body makes no AI-authorship claim on a no-model generation",
          "AI-drafted document" not in html and "AI-polished" not in html, html[-260:])
    # (The print / PDF wrapper around this same body — its governance chips and flow line — is
    # asserted by e2e_docpdf, the suite that owns the print endpoints.)

    st, risk_after = call("GET", f"/risk/api/risk/{ref}")
    grade_after = must(st, risk_after, "risk after")["rating"]["finalGrade"]
    check("advisory invariant: authoritative grade unchanged by letter generation",
          grade_after == grade_before, f"{grade_before} -> {grade_after}")
    st, dec_after = call("GET", f"/decision/api/decisions/{ref}")
    check("advisory invariant: decision outcome unchanged by letter generation",
          dec_after["outcome"] == "CONDITIONAL_APPROVE", str(dec_after.get("outcome")))

    # ---- ATTRIBUTION: document generation calls no model, so it may not claim one ----
    # DocGenService.generateInternal renders DOC_TEMPLATE_MASTER clause bodies with deterministic
    # variable substitution. There is no LlmClient call on that path under ANY configuration (the
    # service's only model call is the clause polish in addClause), yet the event was stamped
    # audit.ai — manufacturing evidence of a model decision that cannot happen here. These checks
    # fail the moment audit.ai is restored on this path.
    st, gen_aud = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
    gen_aud = must(st, gen_aud, "audit trail for the sanction-letter deal")
    gen_ev = [e for e in gen_aud if e.get("eventType") == "DOCUMENT_GENERATED"]
    check("the document generation is on the deal's trail at all", len(gen_ev) >= 1,
          str([e.get("eventType") for e in gen_aud]))
    check("DOCUMENT_GENERATED is stamped SYSTEM/'engine' — generation never calls a model",
          all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in gen_ev),
          str([(e.get("actor"), e.get("actorType")) for e in gen_ev]))
    check("DOCUMENT_GENERATED still names its governed capability and records modelCall false",
          all((e.get("detail") or {}).get("capability") == "doc-generator"
              and (e.get("detail") or {}).get("modelCall") is False for e in gen_ev),
          str([(e.get("detail") or {}).get("capability") for e in gen_ev]))
    # Anti-vacuity: the same trail must still DISCRIMINATE — the named-human confirm/decision acts
    # on this deal are HUMAN, so "no AI" above is not passing because actorType is blank or absent.
    check("the same trail carries named-HUMAN acts, so the SYSTEM stamp is a real distinction",
          any(e.get("actorType") == "HUMAN" and bool(e.get("actor")) for e in gen_aud)
          and all(e.get("actorType") in ("HUMAN", "AI", "SYSTEM", "EXTERNAL") for e in gen_aud),
          str(sorted({str(e.get("actorType")) for e in gen_aud})))

    st, self_conf = call("POST", f"/decision/api/docs/{letter['id']}/confirm", actor="cad.officer")
    check("generator cannot confirm own sanction letter (maker != checker) -> 403", st == 403, f"{st}")
    st, conf = call("POST", f"/decision/api/docs/{letter['id']}/confirm", actor="credit.officer")
    conf = must(st, conf, "confirm letter")
    check("a different named human confirms the letter -> CONFIRMED",
          conf["status"] == "CONFIRMED" and conf["confirmedBy"] == "credit.officer", str(conf.get("status")))

    # ---- ATTRIBUTION: the committee note is assembled by a service with no model client ----
    # DecisionService.committeeNote formats the note from the CreditDecision row; the service
    # injects no LLM client at all, so no configuration can make it model-written, yet the header
    # declared itself "AI-generated" to the credit committee — and contradicted the note's own
    # closing line in the same breath. There is no llmDrafted flag to follow on this path because
    # nothing could set one, so the claim is gone rather than conditional.
    st, note = call("GET", f"/decision/api/decisions/{ref}/committee-note", actor="credit.ops")
    note = must(st, note, "committee note")
    draft = note.get("draft", "")
    header = draft.splitlines()[0] if draft else ""
    check("committee note is served for the decided deal and quotes its figures",
          len(draft) > 0 and ref in draft and "Decisioning COND Ltd" in draft, draft[:120])
    check("committee-note header claims no AI authorship (the service cannot call a model)",
          "AI-generated" not in draft and "AI-drafted" not in draft and "AI-assisted" not in draft, header)
    check("committee-note header states it is SYSTEM-assembled with no model call",
          "SYSTEM-ASSEMBLED, no model call" in header, header)
    check("the note still declares itself a DRAFT needing human edit and sign-off",
          "DRAFT" in header and "requires human edit and sign-off" in header, header)

    # negative: sanction letter only for a DECIDED approval
    uref, _ = rated_deal("UND", 40_000_000)
    call("POST", f"/decision/api/decisions/{uref}/route", actor="credit.ops")
    st, no = call("POST", f"/decision/api/decisions/{uref}/sanction-letter", actor="cad.officer")
    check("sanction letter refused on an un-decided deal -> 409", st == 409, f"{st}")

finally:
    restore_original_pack()
    st, chk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    if st == 200:
        cc = next((lv for lv in chk["payload"]["levels"] if lv.get("authority") == "CREDIT_COMMITTEE"), {})
        restored = not cc.get("committee")
        check("DOA_MATRIX restored to seeded single-approver semantics", restored, str(cc))


print(f"\n== decisioning loop closure e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
