#!/usr/bin/env python3
"""
BDB week 3, lane b — the safeguards around automated APPROVALS that the lane b review asked for, end to end through
the gateway on the integrated stack (one assertion block per finding; each high / medium one fails on the code before
its fix).

Asserts:
  * b-governance-1 — a re-route of a deal whose latest decision is a person's PENDING_APPROVAL round (routed under
    OFF) is REFER `IN_PEOPLES_HANDS:` naming that round, for a would-be AUTO_APPROVE and a would-be AUTO_DECLINE: the
    route goes to people again, no automated decision is written, replay reproduces the pack's outcome and states the
    lane check, monitoring breaks it out.
  * b-autodecision-2 — the deal's tenor fact is its LONGEST facility tenor of record: a deal whose header says 36
    months but which carries an 84-month facility REFERs APPROVAL_CAP under a 60-month approval cap.
  * b-governance-3 — the gates' applicantHold verdict of an automated approval agrees with its decided notice row
    (both HELD).
  * b-correctness-2 — an override of an automated approval whose route is refused AFTER the workflow reopened
    (the test-only one-shot route fault): the reversal is ROUTE_FAILED, nothing is decided, the application stays
    APPROVED, and the workflow closes APPROVAL again on the approval's own evidence (WORKFLOW_REOPEN_UNDONE) so CAD and
    the limit release by people reach their stages.
  * b-autodecision-3 — the preview of an APPROVE_AND_DECLINE candidate states approvalsNotAssessable, equal to the
    cases naming pricingAccepted / noDeviations in evidenceNotStated, and the mode note names both items.
  * b-governance-2 — a quote's subjectRef is a Helix reference only: a PAN, a name and an identity number are each 400
    and record nothing; a counterparty and a deal reference are accepted.
  * b-correctness-1 / b-r2-2 — once people route a deal again after its automated approval (STANDING_DECISION), the
    approval is under their review: its held applicant notice cannot be released (409 DECISION_UNDER_REVIEW naming the
    pending round, never "no longer the decision of record"); once a person declines it, the approval is off record
    (409 DECISION_SUPERSEDED naming the decline) and the applicant is never told "approved".
  * b-autodecision-1 / b-r2-2 — a person's send-back (DECIDED REFER) above a standing automated approval does not hide
    it: the application stays APPROVED, the release is 409 DECISION_UNDER_REVIEW naming the send-back (not
    DECISION_SUPERSEDED), the next route is REFER STANDING_DECISION naming the approval, never an AUTO_DECLINE; a
    person's approval of that round then takes the automated one off record (409 DECISION_SUPERSEDED).
  * b-r2-1 — refusals on an automated approval's path say "approval", never "decline": an override to an outcome no
    override takes, and a release asked for by a non-person.
  * b-r2-3 — the H.6 preview reads the tenor of a people-decided deal (no automated evaluation: the DECISION_OF_RECORD
    basis) as the live lane does, its longest facility tenor: a decline rule on deal.tenorMonths above 60 holds on a
    deal whose header says 36 but which carries an 84-month facility.
Figures of record are byte-identical across every advisory / refused step. The suite restores the jurisdiction's
AUTO_DECISION_POLICY to OFF and retires its eligibility policies before it exits.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, q, canon  # noqa: E402
import _auto_decision_harness as A  # noqa: E402
from e2e_auto_decision_approve import (  # noqa: E402
    evaluations, replay, history, route, wait_status, notifications, applicant, lifecycle_notice, gates, decider_for,
    wf_stage, prefer_channel, refer_row)

S1, ST, SD, SV = A.SCHEME + "S", A.SCHEME + "T", A.SCHEME + "N", A.SCHEME + "V"
AMOUNT = 20_000_000
CTRL = "/decision/api/auto-decision/control"
TENOR_CAP = 60
LONG_TENOR = 84
APPROVAL_EVIDENCE = {"pricingAccepted", "noDeviations"}
AUTOMATED = "AUTOMATED"


def schemes(decline_s1=False):
    return [A.scheme(S1, decline_pd=0.0 if decline_s1 else None),
            A.scheme(ST, caps={"maxAmount": 100_000_000, "maxTenorMonths": TENOR_CAP, "maxPd": 1.0,
                               "maxAuthority": "CRO"}),
            A.scheme(SD, approve=False, decline_pd=0.0),
            # b-r2-3: a decline-only scheme whose one rule reads the tenor fact, and whose evidence the decision of
            # record states (spread and rating confirmed), so the preview evaluates the rule on that basis.
            A.scheme(SV, approve=False, requiredEvidence=["spreadConfirmed", "ratingConfirmed"],
                     declineWhen=[{"id": "TENOR_ABOVE", "label": "Tenor above policy", "fact": "deal.tenorMonths",
                                   "op": "GT", "value": TENOR_CAP, "reasonCode": "DR_CREDIT_POLICY"}])]


def wf_view(ref):
    _, v = call("GET", f"/workflow/api/workflow/instances/{ref}")
    return v if isinstance(v, dict) else {}


def wait_stage(ref, role, want_ref=None, timeout=40):
    s = {}
    for _ in range(timeout):
        s = wf_stage(ref, role)
        if s.get("status") in ("COMPLETE", "COMPLETED") and (want_ref is None or s.get("evidenceRef") == want_ref):
            return s
        time.sleep(1)
    return s


def autos(ref):
    return [h for h in history(ref) if h.get("decisionMode") == AUTOMATED]


def decide_routed(ref, d, outcome, rationale):
    """The ordinary decide of a human route: one decider, or the committee quorum."""
    body = {"outcome": outcome, "role": d.get("requiredAuthority"), "rationale": rationale, "conditions": []}
    if not d.get("committeeMode"):
        return call("POST", f"/decision/api/decisions/{ref}/decide", body, actor="cro")
    st, out = 0, None
    for m in H._committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
        if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
            break
    return st, out


def make_long_tenor_deal(tag, scheme):
    """A.make_ready_deal with a second, longer facility added before the spread, rating and pricing (the header keeps
    its 36 months)."""
    A._actors()
    cp = H.make_cp(tag, A.RM, segment="SME")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": A.JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": AMOUNT,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": int(AMOUNT * 0.8), "secured": True, "scheme": scheme}, actor=A.RM), f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/facilities",
               {"facilityType": "TERM_LOAN", "amount": 5_000_000, "currency": "INR", "tenorMonths": LONG_TENOR,
                "purpose": "Long-dated capex tranche"}, actor=A.RM), f"long facility {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"),
         f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"confirm spread {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), f"confirm rating {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor=A.RM), f"pricing {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing/accept", {}, actor=A.RM), f"accept price {tag}")
    return ref


def run(_provider):
    elig = []
    try:
        print("== 0. setup: OFF, eligibility, deals ==")
        off = A.restore_off()
        check("the jurisdiction's AUTO_DECISION_POLICY is OFF to start", bool(off)
              and (off.get("payload") or {}).get("mode") == "OFF", off)
        for s in (S1, ST, SD):
            elig.append(A.with_eligibility_policy(s))
        deals = {t: A.make_ready_deal(f"W3S{t}", scheme=s, amount=AMOUNT) for t, s in (
            ("HA", S1), ("HD", SD), ("L", S1), ("P", S1), ("F", S1))}
        deals["T"] = make_long_tenor_deal("W3ST", ST)
        deals["V"] = make_long_tenor_deal("W3SV", SV)
        prefer_channel(deals["L"])
        pending = pending_rounds_section(deals)
        people_decided_long_tenor_section(deals["V"])
        time.sleep(11)   # the notice reader's master cache sees the applicant preference
        pack = A.activate_policy("APPROVE_AND_DECLINE", A.policy("APPROVE_AND_DECLINE", schemes=schemes()))
        check("an APPROVE_AND_DECLINE pack is ACTIVE, dual-signed",
              pack.get("active") and (pack.get("payload") or {}).get("mode") == "APPROVE_AND_DECLINE"
              and pack.get("policySignedOffBy") == A.POLICY_SIGNER and pack.get("modelRiskSignedOffBy") == A.MRM_SIGNER,
              {k: pack.get(k) for k in ("version", "active", "policySignedOffBy", "modelRiskSignedOffBy")})
        in_peoples_hands_section(deals, pending)
        tenor_section(deals["T"])
        approved = {t: approve(deals[t], t) for t in ("L", "P", "F")}
        hold_agreement_section(deals["L"], approved["L"])
        approval_wording_section(deals["L"], approved["L"])
        failed_override_section(deals["F"], approved["F"])
        preview_section(pack, deals["V"])
        quote_section(deals["L"])
        declining = A.activate_policy("APPROVE_AND_DECLINE",
                                      A.policy("APPROVE_AND_DECLINE", schemes=schemes(decline_s1=True)))
        check("a version whose decline rule holds on the scheme is ACTIVE", declining.get("active"),
              {k: declining.get(k) for k in ("version", "active")})
        release_after_people_section(deals["L"], approved["L"])
        send_back_section(deals["P"], approved["P"])
    finally:
        print("== restore ==")
        for k in elig:
            A.retire_eligibility(k)
        off = A.restore_off()
        check("the jurisdiction's AUTO_DECISION_POLICY is OFF again",
              bool(off) and (off.get("payload") or {}).get("mode") == "OFF", off)


def pending_rounds_section(deals):
    print("== 1. under OFF two deals are routed to people: their rounds are PENDING_APPROVAL ==")
    out = {}
    for t in ("HA", "HD"):
        d = route(deals[t])
        check(f"{t}: a human route, PENDING_APPROVAL, not automated",
              d.get("status") == "PENDING_APPROVAL" and d.get("decisionMode") != AUTOMATED,
              {k: d.get(k) for k in ("id", "status", "decisionMode", "requiredAuthority", "committeeMode")})
        out[t] = d
    return out


def people_decided_long_tenor_section(ref):
    print("== 1b. b-r2-3: under OFF a person approves a deal whose longest facility is longer than its header ==")
    _, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    tenors = sorted(int(f.get("tenorMonths") or 0) for f in (facs if isinstance(facs, list) else []))
    _, app = call("GET", f"/origination/api/applications/{ref}")
    check(f"non-vacuity: the header says 36 months (not above the tenor rule's {TENOR_CAP}) and a facility of record"
          f" says {LONG_TENOR}",
          (app or {}).get("tenorMonths") == 36 and tenors and tenors[-1] == LONG_TENOR > TENOR_CAP,
          ((app or {}).get("tenorMonths"), tenors))
    d = route(ref)
    check("a human route under OFF (PENDING_APPROVAL, not automated)",
          d.get("status") == "PENDING_APPROVAL" and d.get("decisionMode") != AUTOMATED,
          {k: d.get(k) for k in ("id", "status", "decisionMode", "requiredAuthority")})
    st, out = decide_routed(ref, d, "APPROVE", "Approved by people: the long-dated tranche is within appetite.")
    check("a person approves the deal through the ordinary decide",
          st == 200 and isinstance(out, dict) and out.get("status") == "DECIDED" and out.get("outcome") == "APPROVE",
          (st, msg(out)[:240]))
    check("the automated lane never evaluated the deal (the preview reads it on the DECISION_OF_RECORD basis)",
          not evaluations(ref), [(e.get("outcome"), e.get("referReasons")) for e in evaluations(ref)])


def in_peoples_hands_section(deals, pending):
    print("== 2. b-governance-1: a re-route over a person's pending round is REFER IN_PEOPLES_HANDS ==")
    for t, would in (("HA", "AUTO_APPROVE"), ("HD", "AUTO_DECLINE")):
        ref = deals[t]
        figs = A.figures(ref)
        st, d = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
        d = d if isinstance(d, dict) else {}
        check(f"{t}: the re-route goes to people again (PENDING_APPROVAL, not automated) — the pack would {would}",
              st == 200 and d.get("status") == "PENDING_APPROVAL" and d.get("decisionMode") != AUTOMATED
              and d.get("id") != pending[t].get("id"), (st, {k: d.get(k) for k in ("id", "status", "decisionMode")},
                                                        msg(d)[:200]))
        row = refer_row(ref, "IN_PEOPLES_HANDS:")
        g = (row.get("pins") or {}).get("approvalGates") or {}
        check(f"{t}: REFER IN_PEOPLES_HANDS naming the person's pending round",
              row and g.get("pendingDecisionId") == pending[t].get("id"),
              (row.get("referReasons"), g, [(e.get("outcome"), e.get("referReasons")) for e in evaluations(ref)]))
        check(f"{t}: no automated decision was written over the round", not autos(ref),
              [(h.get("id"), h.get("status"), h.get("decisionMode")) for h in history(ref)])
        check(f"{t}: no evaluation row decided anything",
              not [e for e in evaluations(ref) if e.get("outcome") in ("AUTO_APPROVE", "AUTO_DECLINE")],
              [(e.get("outcome"), e.get("referReasons")) for e in evaluations(ref)])
        rp = replay(row["id"]) if row else {}
        check(f"{t}: replay reproduces the pack's {would} and states the IN_PEOPLES_HANDS check at the time",
              rp.get("reproduced") is True and rp.get("replayedOutcome") == would
              and any(str(x).startswith("IN_PEOPLES_HANDS:") for x in rp.get("laneChecksAtTheTime") or []), rp)
        check(f"{t}: rating, pricing, capital and spread are byte-identical", A.figures(ref) == figs)
    mon = must(*call("GET", f"/decision/api/auto-decision/monitoring?scheme={q(S1)}"), "monitoring S1")
    ac = (mon.get("approvalChecks") or {}).get("byCheck") or {}
    check("monitoring breaks the check out (IN_PEOPLES_HANDS on the approving scheme)",
          (ac.get("IN_PEOPLES_HANDS") or 0) >= 1, mon.get("approvalChecks"))


def tenor_section(ref):
    print("== 3. b-autodecision-2: the tenor fact is the longest facility tenor of record ==")
    _, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    tenors = sorted(int(f.get("tenorMonths") or 0) for f in (facs if isinstance(facs, list) else []))
    _, app = call("GET", f"/origination/api/applications/{ref}")
    check("non-vacuity: the header says 36 months (within the cap) and a facility of record is longer than the cap",
          (app or {}).get("tenorMonths") == 36 and tenors and tenors[-1] == LONG_TENOR > TENOR_CAP,
          ((app or {}).get("tenorMonths"), tenors))
    figs = A.figures(ref)
    d = route(ref)
    row = refer_row(ref, "APPROVAL_CAP:")
    reasons = row.get("referReasons") or []
    check(f"the deal REFERs APPROVAL_CAP on deal.tenorMonths {LONG_TENOR} above the {TENOR_CAP}-month cap, routed to"
          " people", d.get("decisionMode") != AUTOMATED and d.get("status") == "PENDING_APPROVAL" and row
          and any("deal.tenorMonths" in str(x) and str(LONG_TENOR) in str(x) for x in reasons),
          (d.get("status"), d.get("decisionMode"), [(e.get("outcome"), e.get("referReasons"))
                                                    for e in evaluations(ref)]))
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the cap REFER", rp.get("reproduced") is True and rp.get("replayedOutcome") == "REFER", rp)
    check("rating, pricing, capital and spread are byte-identical", A.figures(ref) == figs)


def approve(ref, tag):
    d = route(ref)
    check(f"{tag} is auto-approved", d.get("decisionMode") == AUTOMATED and d.get("outcome") == "APPROVE",
          {k: d.get(k) for k in ("id", "status", "outcome", "decisionMode")})
    check(f"{tag}: the application is APPROVED", wait_status(ref, "APPROVED") == "APPROVED")
    return d


def hold_agreement_section(ref, auto):
    print("== 4. b-governance-3: the gates' hold verdict agrees with the decided notice row ==")
    rows = lifecycle_notice(ref, "LIFECYCLE_APPROVED")
    held_row = bool(rows) and str(rows[0].get("applicantOutcome", "")).startswith("HELD")
    check("non-vacuity: the decided notice's applicant leg is HELD (the applicant has a preferred channel)", held_row,
          rows[:1])
    g = gates(ref, "credit.officer")
    h = g.get("applicantHold") or {}
    check("the gates state the automated approval's applicant hold: held, with its reason — as the notice row says",
          h.get("decisionId") == auto.get("id") and h.get("held") is held_row is True and h.get("reason"), h)
    check("non-vacuity for section 8: while the approval is the decision of record a non-signer may release it",
          (g.get("release") or {}).get("allowed") is True, g.get("release"))


def approval_wording_section(ref, auto):
    print("== 4b. b-r2-1: refusals on an automated approval's path say approval, never decline ==")
    before = canon(history(ref))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override",
                 {"outcome": "WAIVE", "reason": "Probe of the outcome vocabulary of an approval override."},
                 actor="credit.officer")
    m = msg(r)
    check("an override to an outcome no override takes is 400, worded for the approval (CONDITIONAL_APPROVE or"
          " DECLINE) and never saying 'decline'", st == 400 and "OVERRIDE_OUTCOME_NOT_SUPPORTED" in m
          and "an automated approval is overridden to" in m and "CONDITIONAL_APPROVE" in m and "decline" not in m,
          (st, m[:300]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice",
                 {"reason": "Probe: a service principal asks to release the notice."}, actor="system.auto-decision")
    m = msg(r)
    check("a release asked for by a non-person is 403 about an automated decision's applicant notice, never saying"
          " 'decline'", st == 403 and "automated decision's applicant notice" in m and "decline" not in m,
          (st, m[:300]))
    g = gates(ref, "credit.officer")
    check("nothing was decided or released: the history is unchanged and a person may still release the notice",
          canon(history(ref)) == before and (g.get("release") or {}).get("allowed") is True
          and (g.get("applicantHold") or {}).get("decisionId") == auto.get("id"), g.get("release"))


def failed_override_section(ref, auto):
    print("== 5. b-correctness-2: a failed override of an automated approval closes APPROVAL again ==")
    want = f"decision:{auto.get('id')}"
    appr = wait_stage(ref, "APPROVAL", want)
    check("non-vacuity: APPROVAL closed on the automated approval", appr.get("status") in ("COMPLETE", "COMPLETED")
          and appr.get("evidenceRef") == want, appr)
    figs = A.figures(ref)
    before = canon(history(ref))
    decider = decider_for(ref)
    check("a person with the routed authority exists for the override", decider is not None)
    armed = must(*call("POST", f"{CTRL}/_test/reversal-route-fault?reference={q(ref)}", actor="config.admin"),
                 "arm the route fault")
    check("the test-only route fault is armed (helix.auto-decision.control.test-fault-enabled)",
          armed.get("armed") is True, armed)
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override",
                 {"outcome": "DECLINE", "reason": "The approval misses a covenant breach elsewhere."},
                 actor=decider or "cro")
    check("the override is refused by the route fault AFTER the reopen (409 TEST_ROUTE_FAULT)",
          st == 409 and "TEST_ROUTE_FAULT" in msg(r), (st, msg(r)[:300]))
    revs = (must(*call("GET", f"/decision/api/decisions/{ref}/auto/reversals"), "reversals").get("reversals") or [])
    check("the reversal is ROUTE_FAILED", any(x.get("kind") == "OVERRIDE" and x.get("status") == "ROUTE_FAILED"
                                              for x in revs), [(x.get("kind"), x.get("status")) for x in revs])
    check("nothing was decided or routed: the decision history is unchanged", canon(history(ref)) == before)
    check("the application is still APPROVED", wait_status(ref, "APPROVED") == "APPROVED")
    trail = []
    for _ in range(40):
        trail = [e.get("eventType") for e in H.audit("workflow", "WorkflowInstance", ref)]
        if "WORKFLOW_REOPEN_UNDONE" in trail:
            break
        time.sleep(1)
    undone = [e for e in H.audit("workflow", "WorkflowInstance", ref) if e.get("eventType") == "WORKFLOW_REOPEN_UNDONE"]
    check("the workflow reopened on the override, then undid it on the failure (WORKFLOW_REOPENED, "
          "WORKFLOW_REOPEN_UNDONE naming the approval)",
          "WORKFLOW_REOPENED" in trail and undone and (undone[-1].get("detail") or {}).get("approval") == want, trail)
    appr = wait_stage(ref, "APPROVAL", want)
    check("APPROVAL is closed again on the automated approval's own evidence",
          appr.get("status") in ("COMPLETE", "COMPLETED") and appr.get("evidenceRef") == want, appr)
    inst = wf_view(ref).get("instance") or {}
    check("the lifecycle is ACTIVE past APPROVAL", inst.get("status") == "ACTIVE"
          and inst.get("currentStageKey") not in (None, appr.get("stageKey")), inst)
    check("rating, pricing, capital and spread are byte-identical after the failed override", A.figures(ref) == figs)
    cad = must(*call("POST", "/decision/api/cad/cases", {"applicationRef": ref, "counterpartyName": f"W3S {H.SUF}",
                                                        "cpType": "NEW"}, actor="cad.officer"), "CAD case")
    for it in cad["items"]:
        must(*call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": f"DMS-W3S-{H.SUF}"},
                   actor="cad.officer"), "comply")
    cid = cad["cadCase"]["id"]
    comp = must(*call("POST", f"/decision/api/cad/cases/{cid}/complete", actor="cad.maker"), "complete")
    check("CAD completed by a person on the automated approval", comp["cadCase"]["status"] == "COMPLETED",
          comp.get("cadCase"))
    st, rel = call("POST", f"/decision/api/cad/cases/{cid}/limit-release",
                   {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True,
                    "comment": "W3 lane b safeguards release"}, actor="cad.maker")
    check("a person releases the limits", st == 200 and ((rel or {}).get("cadCase") or {}).get("status")
          == "LIMIT_RELEASED", (st, msg(rel)[:240]))
    reached = []
    for role in ("DOCUMENTATION", "LIMIT_SETUP_BOOKING"):
        if wf_stage(ref, role):
            s = wait_stage(ref, role)
            reached.append((role, s.get("status"), s.get("evidenceRef")))
    check("the CAD / limit-release stages after APPROVAL closed on the people's acts",
          reached and all(x[1] in ("COMPLETE", "COMPLETED") and str(x[2]).startswith("cad:") for x in reached), reached)


def preview_section(pack, vref):
    print("== 6. b-autodecision-3: the preview counts the cases an APPROVE_AND_DECLINE candidate cannot approve ==")
    st, ix = call("POST", "/decision/api/decision-memory/index", actor="credit.officer", timeout=600)
    check("the decision memory index refreshes (it holds the people's decision of section 1b)", st == 200,
          (st, msg(ix)[:200]))
    p = must(*call("GET", f"/decision/api/auto-decision/preview?packCode={q(A.CODE)}&version={pack.get('version')}",
                   actor=A.MRM_SIGNER, timeout=300), "preview")
    cases = p.get("cases") or []
    print("== 6b. b-r2-3: the preview reads the tenor fact by the live lane's rule (the longest facility tenor) ==")
    vc = [c for c in cases if c.get("applicationReference") == vref]
    c = vc[0] if vc else {}
    check(f"the people-approved long-tenor deal is previewed on the DECISION_OF_RECORD basis, and its decision rule on"
          f" deal.tenorMonths above {TENOR_CAP} holds on the {LONG_TENOR}-month facility (header 36): AUTO_DECLINE",
          len(vc) == 1 and c.get("inputsBasis") == "DECISION_OF_RECORD" and c.get("wouldBeOutcome") == "AUTO_DECLINE"
          and "TENOR_ABOVE" in (c.get("ruleIds") or []) and c.get("schemeCode") == SV,
          (len(vc), {k: c.get(k) for k in ("inputsBasis", "wouldBeOutcome", "ruleIds", "referReasons", "notStated")},
           {k: p.get(k) for k in ("casesInScope", "casesEvaluated", "truncated", "upstreamOutages")}))
    check("it is listed among the would-be declines of deals people approved",
          any(x.get("applicationReference") == vref for x in p.get("wouldBeDeclinesOfApprovedDeals") or []),
          [x.get("applicationReference") for x in p.get("wouldBeDeclinesOfApprovedDeals") or []][:10])
    named = sum(1 for c in cases if APPROVAL_EVIDENCE & set(c.get("evidenceNotStated") or []))
    n = p.get("approvalsNotAssessable")
    check("approvalsNotAssessable is stated and equals the cases naming pricingAccepted / noDeviations as not stated",
          isinstance(n, int) and not isinstance(n, bool) and n == named
          and "pricingAccepted" in str(p.get("approvalsNotAssessableBasis")),
          (n, named, p.get("approvalsNotAssessableBasis")))
    check("the mode note says the earlier version must list pricingAccepted and noDeviations",
          "pricingAccepted" in str(p.get("modeNote")) and "noDeviations" in str(p.get("modeNote")), p.get("modeNote"))
    print(f"  NOTE  {named} of {len(cases)} previewed case(s) are not assessable for an approval", flush=True)


def quote_section(ref):
    print("== 7. b-governance-2: a quote's subjectRef is a Helix reference, never free text ==")
    _, app = call("GET", f"/origination/api/applications/{ref}")
    cref = (app or {}).get("counterpartyRef")
    base = {"jurisdiction": A.JUR, "currency": "INR", "amount": AMOUNT, "segment": "SME", "scheme": S1,
            "facilityType": "TERM_LOAN", "tenorMonths": 36, "rating": {"pd": 0.01}}

    def mine():
        st, rows = call("GET", "/decision/api/auto-decision/quotes", actor=A.RM)
        return rows if st == 200 and isinstance(rows, list) else (rows or {}).get("quotes") or []

    n0 = len(mine())
    for label, bad in (("a PAN", "ABCPK1234L"), ("a person's name", "rajesh.kumar"),
                       ("an identity number", "987654321012"), ("a name with a space", "Rajesh Kumar")):
        st, b = call("POST", "/decision/api/auto-decision/quote", dict(base, subjectRef=bad), actor=A.RM)
        check(f"subjectRef {label} is 400, naming the Helix reference shapes", st == 400
              and "Helix reference" in msg(b), (st, msg(b)[:240]))
    check("the refused quotes recorded nothing", len(mine()) == n0)
    for label, good in (("the counterparty reference", cref), ("the deal reference", ref)):
        st, b = call("POST", "/decision/api/auto-decision/quote", dict(base, subjectRef=good), actor=A.RM)
        check(f"subjectRef {label} ({good}) is accepted", bool(good) and st == 200, (st, msg(b)[:240]))
    check("the accepted quotes were recorded", len(mine()) == n0 + 2)


def release_after_people_section(ref, auto):
    print("== 8. b-correctness-1: an automated approval people routed again, then declined, is never released ==")
    figs = A.figures(ref)
    d = route(ref)
    row = refer_row(ref, "STANDING_DECISION:")
    check("the re-route over the standing approval goes to people (STANDING_DECISION)",
          d.get("status") == "PENDING_APPROVAL" and d.get("decisionMode") != AUTOMATED and row,
          {k: d.get(k) for k in ("id", "status", "decisionMode")})
    reason = {"reason": "Reviewed the automated approval; tell the applicant."}
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.officer")
    m = msg(r)
    check("while people hold the case the approval is under review: its notice is not released (409"
          " DECISION_UNDER_REVIEW naming the pending round, never 'no longer the decision of record')",
          st == 409 and "DECISION_UNDER_REVIEW" in m and f"decision #{d.get('id')} is PENDING_APPROVAL" in m
          and "automated approval #" in m and "DECISION_SUPERSEDED" not in m
          and "no longer the decision of record" not in m, (st, m[:300]))
    g = gates(ref, "credit.officer")
    check("the gates agree: the release is not allowed and the applicant leg is held, both because it is under review",
          held_under_review(g), (g.get("release"), g.get("applicantHold")))
    st, out = decide_routed(ref, d, "DECLINE", "Declined after review of the automated approval.")
    check("a person declines the case through the ordinary decide",
          st == 200 and isinstance(out, dict) and out.get("status") == "DECIDED" and out.get("outcome") == "DECLINE",
          (st, msg(out)[:240]))
    check("the application is DECLINED", wait_status(ref, "DECLINED") == "DECLINED")
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.officer")
    check("after the human decline the approval is off record: the release is 409 DECISION_SUPERSEDED naming the"
          " person's decline", st == 409 and "DECISION_SUPERSEDED" in msg(r)
          and "no longer the decision of record" in msg(r) and f"decision #{d.get('id')}, DECIDED DECLINE" in msg(r),
          (st, msg(r)[:300]))
    g = gates(ref, "credit.officer")
    check("the gates say release is not allowed and the applicant leg stays held",
          (g.get("release") or {}).get("allowed") is False and (g.get("applicantHold") or {}).get("held") is True
          and (g.get("applicantHold") or {}).get("decisionId") == auto.get("id"), (g.get("release"),
                                                                                   g.get("applicantHold")))
    time.sleep(3)
    check("the applicant was never told the deal is approved", not applicant(notifications(ref, "LIFECYCLE_APPROVED")))
    rows = lifecycle_notice(ref, "LIFECYCLE_APPROVED", timeout=5)
    check("the approval's decided notice is still HELD for the applicant",
          rows and str(rows[0].get("applicantOutcome", "")).startswith("HELD"), rows[:1])
    check("rating, pricing, capital and spread are byte-identical", A.figures(ref) == figs)


def held_under_review(g):
    """The gates' release readiness refused and the applicant leg held, both saying the decision is under review."""
    rel, hold = g.get("release") or {}, g.get("applicantHold") or {}
    return (rel.get("allowed") is False and "under review" in str(rel.get("reason"))
            and hold.get("held") is True and "under review" in str(hold.get("reason")))


def release_refused(ref):
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice",
                 {"reason": "Reviewed the automated approval; tell the applicant."}, actor="credit.officer")
    return st, msg(r)


def send_back_section(ref, auto):
    print("== 9. b-autodecision-1 / b-r2-2: a person's send-back above a standing approval does not hide it ==")
    figs = A.figures(ref)
    check("non-vacuity: while the approval is the latest decision a non-signer may release its notice",
          (gates(ref, "credit.officer").get("release") or {}).get("allowed") is True)
    d = route(ref)
    check("the re-route over the standing approval goes to people (STANDING_DECISION)",
          d.get("status") == "PENDING_APPROVAL" and d.get("decisionMode") != AUTOMATED
          and refer_row(ref, "STANDING_DECISION:"), {k: d.get(k) for k in ("id", "status", "decisionMode")})
    st, out = decide_routed(ref, d, "REFER", "Send back: restate the projections before a decision.")
    check("a person sends the case back (DECIDED REFER — binding nothing)",
          st == 200 and isinstance(out, dict) and out.get("status") == "DECIDED" and out.get("outcome") == "REFER",
          (st, msg(out)[:240], d.get("committeeMode")))
    check("the application is still APPROVED: a send-back lifts nothing beneath it (origination's status of record)",
          wait_status(ref, "APPROVED") == "APPROVED")
    st, m = release_refused(ref)
    check("the release is 409 DECISION_UNDER_REVIEW naming the send-back — the approval is still the decision of"
          " record, never 'no longer the decision of record'",
          st == 409 and "DECISION_UNDER_REVIEW" in m and f"decision #{d.get('id')}, DECIDED REFER" in m
          and "still the decision of record" in m and "DECISION_SUPERSEDED" not in m
          and "no longer the decision of record" not in m, (st, m[:300]))
    g = gates(ref, "credit.officer")
    check("the gates agree: release not allowed and the applicant leg held, both because it is under review",
          held_under_review(g), (g.get("release"), g.get("applicantHold")))
    st, again = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
    again = again if isinstance(again, dict) else {}
    check("the next route goes to people, never an automated decline over the approval",
          st == 200 and again.get("decisionMode") != AUTOMATED and again.get("status") == "PENDING_APPROVAL"
          and again.get("id") not in (auto.get("id"), d.get("id")),
          (st, {k: again.get(k) for k in ("id", "status", "outcome", "decisionMode")}, msg(again)[:200]))
    standing = [e for e in evaluations(ref) if e.get("outcome") == "REFER"
                and any(str(x).startswith("STANDING_DECISION:") for x in e.get("referReasons") or [])
                and ((e.get("pins") or {}).get("approvalGates") or {}).get("standingDecisionId") == auto.get("id")]
    check("REFER STANDING_DECISION names the automated approval beneath the send-back", standing,
          [(e.get("outcome"), e.get("referReasons"), (e.get("pins") or {}).get("approvalGates"))
           for e in evaluations(ref)])
    check("no AUTO_DECLINE evaluation on the deal",
          not [e for e in evaluations(ref) if e.get("outcome") == "AUTO_DECLINE"],
          [(e.get("outcome"), e.get("referReasons")) for e in evaluations(ref)])
    a = autos(ref)
    check("exactly one automated decision on the deal, still the approval",
          len(a) == 1 and a[0].get("id") == auto.get("id") and a[0].get("outcome") == "APPROVE",
          [(h.get("id"), h.get("outcome")) for h in a])
    st, m = release_refused(ref)
    check("with the new round pending, the release is 409 DECISION_UNDER_REVIEW naming it",
          st == 409 and "DECISION_UNDER_REVIEW" in m and f"decision #{again.get('id')} is PENDING_APPROVAL" in m,
          (st, m[:300]))
    st, out = decide_routed(ref, again, "APPROVE", "Approved by people after the restated projections.")
    check("a person approves the case through the ordinary decide",
          st == 200 and isinstance(out, dict) and out.get("status") == "DECIDED" and out.get("outcome") == "APPROVE",
          (st, msg(out)[:240]))
    check("the application is APPROVED on the person's decision", wait_status(ref, "APPROVED") == "APPROVED")
    st, m = release_refused(ref)
    check("the automated approval is now off record: the release is 409 DECISION_SUPERSEDED naming the person's"
          " approval",
          st == 409 and "DECISION_SUPERSEDED" in m and f"decision #{again.get('id')}, DECIDED APPROVE" in m,
          (st, m[:300]))
    h = gates(ref, "credit.officer").get("applicantHold") or {}
    check("the automated approval's applicant leg stays held, because it is no longer the decision of record",
          h.get("decisionId") == auto.get("id") and h.get("held") is True
          and "no longer the decision of record" in str(h.get("reason")), h)
    check("rating, pricing, capital and spread are byte-identical", A.figures(ref) == figs)


if __name__ == "__main__":
    H.main_with("e2e_auto_approve_safeguards", run)
