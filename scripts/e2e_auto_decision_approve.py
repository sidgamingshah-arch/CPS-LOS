#!/usr/bin/env python3
"""
BDB week 3, lane b — H.3 APPROVE_AND_DECLINE end to end, through the gateway on the integrated stack.

Asserts:
  * VALIDATOR / ACTIVATION — an approving scheme missing an evidence item, approveCaps, a cap above the scheme's
    maxAmount, more than 20 standard conditions, a QA outcome list without AUTO_APPROVE, a QA rate of 0, one approve
    drift key without the other and a bureau-only cap are each 400 at draft; an APPROVE_AND_DECLINE line that never ran
    DECLINE_ONLY is 409 AUTO_DECISION_ROLLOUT_ORDER at its activating sign-off (owner decision 1).
  * THE AUTO_APPROVE WRITE — DECIDED / APPROVE, decisionMode AUTOMATED, decidedBy policy:<code>@<v>, authorisedBy the
    two signers, requiredAuthority / deciderRole AUTOMATED_POLICY; pins: approveCaps, the dry DoA tier, the standard
    conditions; AUTO_DECISION_MADE (SYSTEM, deterministic, no model call); application APPROVED through the outbox;
    the workflow's APPROVAL stage closed by the policy admission; rating / pricing / capital / spread byte-identical.
    A scheme with standard conditions is CONDITIONAL_APPROVE with the titles and SANCTION CPs.
  * THE LANE'S CHECKS — APPROVAL_CAP (tenor above the cap), APPROVAL_AUTHORITY (the DoA tier above maxAuthority),
    APPROVAL_ELIGIBILITY (an overridden SOFT exception), STANDING_DECISION (a re-route over an automated approval):
    each a REFER to people with the gate's input stored; replay reproduces every one, and the approvals.
  * A decline rule still AUTO_DECLINEs under APPROVE_AND_DECLINE.
  * NOTICES — the internal approved notice reaches the route's roles and the router, never `policy:` as a person; the
    applicant leg is HELD until a named non-signer releases it.
  * PEOPLE'S REVIEW — override of an approval: APPROVE 400, RM / signer 403, a person with the routed authority
    DECLINEs it (append-only); appeal of an approval 409; after CAD opens, override 409 AUTO_APPROVAL_IN_CAD; CAD and
    the limit release are run by people on an automated approval.
  * QA samples an automated approval as AUTO_APPROVE; the kill switch REFERs approvals.
The suite restores the jurisdiction's AUTO_DECISION_POLICY to OFF before it exits.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF, q, canon  # noqa: E402
import _auto_decision_harness as A  # noqa: E402

SA, SC, SK, SU, SE, SD = A.SCHEME, A.SCHEME + "C", A.SCHEME + "K", A.SCHEME + "U", A.SCHEME + "E", A.SCHEME + "D"
SM = A.SCHEME + "M"
AMOUNT = 20_000_000
CTRL = "/decision/api/auto-decision/control"
DECIDERS = ["credit.officer", "cro", "credit.head"]
CONDITIONS = [{"code": "STD_INSURANCE", "title": "Insurance of the financed assets, bank as loss payee",
               "mandatory": True},
              {"code": "STD_FINANCIALS", "title": "Audited financials within 180 days of year end", "mandatory": True}]


# The approve rate's drift on scheme C: one approval in a window that expects none (a deliberate breach).
DRIFT = {"windowDays": 30, "minVolume": 1, "expectedApproveRate": 0.0, "maxApproveRateDeviation": 0.1}


def schemes():
    return [A.scheme(SA), A.scheme(SC, conditions=CONDITIONS, driftThresholds=DRIFT),
            A.scheme(SK, caps={"maxAmount": 100_000_000, "maxTenorMonths": 12, "maxPd": 1.0, "maxAuthority": "CRO"}),
            A.scheme(SU, caps={"maxAmount": 100_000_000, "maxTenorMonths": 120, "maxPd": 1.0, "maxAuthority": "RM"}),
            A.scheme(SM, caps={"maxAmount": 100_000_000, "maxTenorMonths": 120, "maxPd": 1.0,
                               "maxAuthority": "CREDIT_COMMITTEE"}),
            A.scheme(SE), A.scheme(SD, approve=False, decline_pd=0.0)]


def pack_payload():
    return A.policy("APPROVE_AND_DECLINE", schemes=schemes(), qaSampleRate=1.0)


def evaluations(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto-decisions"), f"auto-decisions {ref}")["evaluations"]


def replay(eid):
    return must(*call("GET", f"/decision/api/auto-decisions/{eid}/replay"), f"replay {eid}")


def history(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/history"), f"history {ref}")


def route(ref, actor="credit.ops"):
    return must(*call("POST", f"/decision/api/decisions/{ref}/route", actor=actor), f"route {ref}")


def wait_status(ref, want, timeout=40):
    st = None
    for _ in range(timeout):
        _, app = call("GET", f"/origination/api/applications/{ref}")
        st = (app or {}).get("status") if isinstance(app, dict) else None
        if st == want:
            return st
        time.sleep(1)
    return st


def notifications(ref, event):
    st, rows = call("GET", f"/decision/api/notifications?subjectRef={q(ref)}&eventType={q(event)}")
    return rows if st == 200 and isinstance(rows, list) else []


def internal(rows):
    return [n for n in rows if "APPLICANT" not in (n.get("recipientRoles") or [])]


def applicant(rows):
    return [n for n in rows if "APPLICANT" in (n.get("recipientRoles") or [])]


def lifecycle_notice(ref, event, timeout=30):
    rows = []
    for _ in range(timeout * 2):
        st, rows = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={q(ref)}")
        rows = [r for r in (rows if st == 200 and isinstance(rows, list) else []) if r.get("eventType") == event]
        if rows and all(r.get("status") == "ENQUEUED" for r in rows):
            return rows
        time.sleep(0.5)
    return rows


def gates(ref, actor):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto/gates?actor={q(actor)}", actor=actor), f"gates {ref}")


def decider_for(ref):
    for a in DECIDERS:
        if (gates(ref, a).get("override") or {}).get("allowed"):
            return a
    return None


def wf_stage(ref, role):
    _, v = call("GET", f"/workflow/api/workflow/instances/{ref}")
    for s in (v or {}).get("stages") or [] if isinstance(v, dict) else []:
        if s.get("lifecycleRole") == role:
            return s
    return {}


def prefer_channel(ref):
    _, app = call("GET", f"/origination/api/applications/{ref}")
    cref = (app or {}).get("counterpartyRef")
    rec = must(*call("POST", "/config/api/masters/APPLICANT_CHANNEL_PREFERENCE",
                     {"recordKey": cref, "jurisdiction": None,
                      "payload": {"channels": ["EMAIL"], "email": f"w3b.{SUF}.{ref.lower()}@applicant.invalid",
                                  "active": True}}, actor="config.admin"), f"preference {ref}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"), f"approve pref {ref}")


def run(_provider):
    elig = []
    pulled = []
    try:
        validator_section()
        rollout_section()
        for s in (SA, SC, SK, SU, SM, SD):
            elig.append(A.with_eligibility_policy(s))
        elig.append(A.with_eligibility_policy(SE, rules=[
            {"id": "MAX_TENOR", "label": "Tenor within 12 months", "severity": "SOFT", "fact": "tenorMonths",
             "op": "LTE", "value": 12}]))
        deals = {t: A.make_ready_deal(f"W3B{t}", scheme=s, amount=AMOUNT) for t, s in (
            ("A", SA), ("B", SA), ("C", SC), ("K", SK), ("U", SU), ("E", SE), ("D", SD), ("O", SA), ("R", SA),
            ("Z", SA), ("M", SM))}
        prefer_channel(deals["R"])
        time.sleep(11)   # the notice reader's master cache sees the applicant preference
        pack = A.activate_policy("APPROVE_AND_DECLINE", pack_payload())
        check("an APPROVE_AND_DECLINE pack is ACTIVE, dual-signed, after its DECLINE_ONLY precursor",
              pack.get("active") and pack.get("payload", {}).get("mode") == "APPROVE_AND_DECLINE"
              and pack.get("policySignedOffBy") == A.POLICY_SIGNER and pack.get("modelRiskSignedOffBy") == A.MRM_SIGNER,
              {k: pack.get(k) for k in ("version", "active", "policySignedOffBy", "modelRiskSignedOffBy")})
        approve_section(deals["A"], pack)
        conditional_section(deals["C"])
        checks_section(deals, pack)
        pack = standing_section(deals["B"])
        override_section(deals["O"])
        release_section(deals["R"])
        cad_section(deals["A"])
        kill_switch_section(deals["Z"], pulled)
        monitoring_section(deals, pack)
    finally:
        print("== restore ==")
        for key in pulled:
            rq = (call("POST", f"{CTRL}/resume-requests", {"recordKey": key, "reason": "W3 lane b cleanup"},
                       actor="cro")[1] or {})
            if rq.get("id"):
                call("POST", f"{CTRL}/resume-requests/{rq['id']}/approve", {"comment": "W3 lane b cleanup"},
                     actor="credit.head")
        for k in elig:
            A.retire_eligibility(k)
        off = A.restore_off()
        check("the jurisdiction's AUTO_DECISION_POLICY is OFF again",
              bool(off) and (off.get("payload") or {}).get("mode") == "OFF", off)


def validator_section():
    print("== 1. APPROVE_AND_DECLINE: what the validator refuses at draft ==")
    missing = A.scheme(SA)
    missing["requiredEvidence"] = [e for e in A.EVIDENCE if e != "pricingAccepted"]
    no_caps = A.scheme(SA)
    no_caps.pop("approveCaps")
    big_cap = A.scheme(SA, caps={"maxAmount": 200_000_000, "maxTenorMonths": 60, "maxPd": 0.5, "maxAuthority": "CRO"})
    many = A.scheme(SA, conditions=[{"code": f"C{i}", "title": f"Condition {i}"} for i in range(21)])
    cases = [
        ("an approving scheme missing pricingAccepted", A.policy("APPROVE_AND_DECLINE", schemes=[missing])),
        ("an approving scheme with no approveCaps", A.policy("APPROVE_AND_DECLINE", schemes=[no_caps])),
        ("a maxAmount cap above the scheme's maxAmount", A.policy("APPROVE_AND_DECLINE", schemes=[big_cap])),
        ("21 standard conditions", A.policy("APPROVE_AND_DECLINE", schemes=[many])),
        ("qaSampleOutcomes without AUTO_APPROVE", A.policy("APPROVE_AND_DECLINE", qaSampleOutcomes=["AUTO_DECLINE"])),
        ("a QA sample rate of 0", A.policy("APPROVE_AND_DECLINE", qaSampleRate=0.0)),
        ("expectedApproveRate without maxApproveRateDeviation",
         A.policy("APPROVE_AND_DECLINE", driftThresholds={"expectedApproveRate": 0.5})),
        ("a bureau-only cap", A.policy("APPROVE_AND_DECLINE", schemes=[A.scheme(SA, bureauOnlyCap=1_000_000)])),
        ("no approving scheme", A.policy("APPROVE_AND_DECLINE", schemes=[A.scheme(SA, approve=False)])),
    ]
    A._actors()
    for label, payload in cases:
        st, b = A.draft(payload)
        check(f"{label} is 400 at draft", st == 400, (st, msg(b)[:240]))


def rollout_section():
    print("== 2. rollout order: APPROVE_AND_DECLINE needs a DECLINE_ONLY version of the same line first ==")
    st, d = A.draft(A.policy("APPROVE_AND_DECLINE"), code=A.CODE + "_ro")
    check("an APPROVE_AND_DECLINE draft on a fresh line validates (200)", st == 200, (st, msg(d)[:240]))
    if st != 200:
        return
    try:
        A._sign(d["id"], "policy", A.POLICY_SIGNER)
        st, b = call("POST", f"/config/api/rulepacks/{d['id']}/preview-ack", actor=A.MRM_SIGNER, timeout=300)
        check("the model-risk signer records the preview", st == 200, (st, msg(b)[:240]))
        A._sign(d["id"], "model-risk", A.MRM_SIGNER)
        check("the activating sign-off is 409 AUTO_DECISION_ROLLOUT_ORDER", False, "it activated")
    except A.PolicyRefused as e:
        check("the activating sign-off is 409 AUTO_DECISION_ROLLOUT_ORDER",
              e.status == 409 and "AUTO_DECISION_ROLLOUT_ORDER" in e.message, (e.status, e.message[:240]))
    act = A.active_pack()
    check("the refused line did not become the pack in force", act.get("code") != A.CODE + "_ro", act.get("code"))


def approve_section(ref, pack):
    print("== 3. an automated approval: the decision, its pins, the trail, origination and workflow ==")
    before = A.figures(ref)
    d = route(ref)
    marker = f"policy:{A.CODE}@{pack['version']}"
    check("DECIDED / APPROVE, AUTOMATED, decided by the policy marker and authorised by both signers",
          d.get("status") == "DECIDED" and d.get("outcome") == "APPROVE" and d.get("decisionMode") == "AUTOMATED"
          and d.get("decidedBy") == marker and d.get("decidedByPolicy") == A.CODE
          and d.get("policyPackVersion") == pack["version"]
          and set(str(d.get("authorisedBy")).split(", ")) == {A.POLICY_SIGNER, A.MRM_SIGNER}
          and d.get("requiredAuthority") == "AUTOMATED_POLICY" and d.get("deciderRole") == "AUTOMATED_POLICY", d)
    pins = d.get("pins") or {}
    tier = ((pins.get("approvalGates") or {}).get("approvalTier") or {})
    check("pinned: approveCaps, the dry DoA tier (not committee, no norm lift), no standard conditions",
          (pins.get("approveCaps") or {}).get("maxAuthority") == "CRO" and tier.get("dryRun") is True
          and tier.get("requiredAuthority") and tier.get("committee") is False and tier.get("normLifted") is False
          and pins.get("standardConditions") == [] and (pins.get("pricing") or {}).get("priceOfRecordAccepted"), pins)
    check("the routing basis is the route's own (the dry run worked on a copy: no exposureNorms written into it)",
          "exposureNorms" not in (d.get("routingBasis") or {}), sorted((d.get("routingBasis") or {}).keys()))
    ev = [e for e in H.audit("decision", "Application", ref) if e.get("eventType") == "AUTO_DECISION_MADE"]
    det = (ev[0].get("detail") or {}) if ev else {}
    check("AUTO_DECISION_MADE: SYSTEM, system.auto-decision, deterministic, no model call",
          len(ev) == 1 and ev[0].get("actorType") == "SYSTEM" and ev[0].get("actor") == "system.auto-decision"
          and det.get("deterministic") is True and det.get("modelCall") is False and det.get("outcome") == "APPROVE",
          ev[:1])
    check("the application is APPROVED through the lifecycle outbox", wait_status(ref, "APPROVED") == "APPROVED")
    st = {}
    for _ in range(30):
        st = wf_stage(ref, "APPROVAL")
        if st.get("status") in ("COMPLETE", "COMPLETED"):
            break
        time.sleep(1)
    check("the workflow's APPROVAL stage closed on the automated approval (SYSTEM, attributed to the policy)",
          st.get("status") in ("COMPLETE", "COMPLETED"), st)
    check("rating, pricing, capital and the spread of record are byte-identical", A.figures(ref) == before)
    evs = evaluations(ref)
    row = next((e for e in evs if e.get("decisionId") == d["id"]), {})
    check("the evaluation row is AUTO_APPROVE, naming the decision", row.get("outcome") == "AUTO_APPROVE", evs[:1])
    r = replay(row.get("id")) if row else {}
    check("replay reproduces the AUTO_APPROVE under the pinned pack, writing nothing",
          r.get("reproduced") is True and r.get("replayedOutcome") == "AUTO_APPROVE" and r.get("writesNothing"), r)
    route_roles = ((must(*call("GET", "/config/api/masters/NOTIFICATION_ROUTE/LIFECYCLE_APPROVED"), "route")
                    .get("payload") or {}).get("roles") or [])
    n = []
    for _ in range(30):
        n = internal(notifications(ref, "LIFECYCLE_APPROVED"))
        if n:
            break
        time.sleep(1)
    roles = (n[0].get("recipientRoles") or []) if n else []
    people = (n[0].get("recipients") or []) if n else []
    check("the internal approved notice reaches the route's roles and the router",
          n and set(route_roles) <= set(roles) and "credit.ops" in people, (route_roles, roles, people))
    check("the policy marker is never addressed as a person, nor AUTOMATED_POLICY as a role",
          not [p for p in people if str(p).startswith("policy:")] and "AUTOMATED_POLICY" not in roles, (roles, people))
    rows = lifecycle_notice(ref, "LIFECYCLE_APPROVED")
    check("the applicant leg of the automated approval is HELD", rows and str(rows[0].get("applicantOutcome", ""))
          .startswith(("HELD", "NOT_STATED")) and not applicant(notifications(ref, "LIFECYCLE_APPROVED")), rows[:1])
    qa = must(*call("GET", f"/decision/api/auto-decision/qa?reference={ref}"), "qa")
    check("QA considered the approval as AUTO_APPROVE and sampled it (rate 1.0)",
          len(qa) == 1 and qa[0].get("sampled") is True and qa[0].get("decisionId") == d["id"], qa)


def conditional_section(ref):
    print("== 4. a scheme with standard conditions: CONDITIONAL_APPROVE with SANCTION CPs ==")
    d = route(ref)
    check("CONDITIONAL_APPROVE, AUTOMATED, carrying the conditions' titles in order",
          d.get("outcome") == "CONDITIONAL_APPROVE" and d.get("decisionMode") == "AUTOMATED"
          and d.get("conditions") == [c["title"] for c in CONDITIONS], (d.get("outcome"), d.get("conditions")))
    check("the standard conditions are pinned", [c.get("code") for c in (d.get("pins") or {}).get("standardConditions")
                                                 or []] == ["STD_INSURANCE", "STD_FINANCIALS"], d.get("pins"))
    _, cps = call("GET", f"/decision/api/cps/{ref}")
    cps = cps if isinstance(cps, list) else (cps or {}).get("conditions") or (cps or {}).get("items") or []
    codes = {c.get("code") for c in cps}
    check("SANCTION CPs were materialised for the conditions", {"STD_INSURANCE", "STD_FINANCIALS"} <= codes,
          [(c.get("code"), c.get("stage"), c.get("status")) for c in cps])
    check("the application is CONDITIONALLY_APPROVED",
          wait_status(ref, "CONDITIONALLY_APPROVED") == "CONDITIONALLY_APPROVED")
    qa = must(*call("GET", f"/decision/api/auto-decision/qa?reference={ref}"), "qa")
    check("QA samples a CONDITIONAL_APPROVE as AUTO_APPROVE (it was never sampled as AUTO_CONDITIONAL_APPROVE)",
          len(qa) == 1 and qa[0].get("sampled") is True, qa)


def refer_row(ref, prefix):
    for e in evaluations(ref):
        if e.get("outcome") == "REFER" and any(str(x).startswith(prefix) for x in e.get("referReasons") or []):
            return e
    return {}


def checks_section(deals, pack):
    print("== 5. the lane's checks: cap, authority, eligibility — each a REFER to people, each replayed ==")
    d = route(deals["K"])
    row = refer_row(deals["K"], "APPROVAL_CAP:")
    check("tenor above the scheme's cap: REFER APPROVAL_CAP, the deal routed to people",
          d.get("decisionMode") != "AUTOMATED" and d.get("status") == "PENDING_APPROVAL" and row, (d.get("status"), row))
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the cap REFER", rp.get("reproduced") is True and rp.get("replayedOutcome") == "REFER", rp)

    d = route(deals["U"])
    row = refer_row(deals["U"], "APPROVAL_AUTHORITY:")
    gate = (row.get("pins") or {}).get("approvalGates") or {}
    check("the DoA tier above maxAuthority RM: REFER APPROVAL_AUTHORITY with the dry tier stored",
          d.get("decisionMode") != "AUTOMATED" and row and gate.get("maxAuthority") == "RM"
          and (gate.get("approvalTier") or {}).get("requiredAuthority") not in (None, "RM", "ANALYST"), (row, d))
    check("the human route's DoA is the tier the dry run stated", d.get("requiredAuthority")
          == (gate.get("approvalTier") or {}).get("requiredAuthority"), (d.get("requiredAuthority"), gate))
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the pack's AUTO_APPROVE and states the authority check at the time",
          rp.get("reproduced") is True and rp.get("replayedOutcome") == "AUTO_APPROVE"
          and any(str(x).startswith("APPROVAL_AUTHORITY:") for x in rp.get("laneChecksAtTheTime") or [])
          and rp.get("approvalGatesAtTheTime"), rp)

    d = route(deals["M"])
    row = refer_row(deals["M"], "APPROVAL_AUTHORITY:")
    gate = (row.get("pins") or {}).get("approvalGates") or {}
    check("a committee-class maxAuthority (CREDIT_COMMITTEE): REFER APPROVAL_AUTHORITY, routed to people",
          d.get("decisionMode") != "AUTOMATED" and row and gate.get("maxAuthority") == "CREDIT_COMMITTEE"
          and any("committee-class" in str(x) for x in row.get("referReasons") or []), (row, d.get("status")))

    ref = deals["E"]
    a = must(*call("POST", f"/origination/api/applications/{ref}/eligibility/evaluate", actor=A.RM), "evaluate E")
    check("E non-vacuity: a SOFT exception to override", a.get("outcome") == "ELIGIBLE_WITH_EXCEPTIONS", a)
    must(*call("POST", f"/origination/api/applications/{ref}/eligibility/{a['id']}/override",
               {"reason": "Tenor justified by the asset life"}, actor="credit.officer"), "override E")
    d = route(ref)
    row = refer_row(ref, "APPROVAL_ELIGIBILITY:")
    check("an overridden SOFT exception: REFER APPROVAL_ELIGIBILITY (exactly ELIGIBLE is required)",
          d.get("decisionMode") != "AUTOMATED" and row and ((row.get("pins") or {}).get("approvalGates") or {})
          .get("eligibilityOutcome") == "ELIGIBLE_WITH_EXCEPTIONS", (row, d.get("status")))
    rp = replay(row["id"]) if row else {}
    check("replay reproduces it", rp.get("reproduced") is True, rp)

    d = route(deals["D"])
    check("a decline rule still AUTO_DECLINEs under APPROVE_AND_DECLINE",
          d.get("decisionMode") == "AUTOMATED" and d.get("outcome") == "DECLINE"
          and d.get("reasonCodes") == ["DR_PD_ABOVE_APPETITE"], d)


def standing_section(ref):
    print("== 6. a retry answers the same approval; a decline over an approval goes to people (STANDING_DECISION) ==")
    first = route(ref)
    check("B is auto-approved", first.get("decisionMode") == "AUTOMATED" and first.get("outcome") == "APPROVE", first)
    wait_status(ref, "APPROVED")
    n_before = len(history(ref))
    st, again = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
    check("the same route again (same facts, same pack) answers the SAME automated approval, nothing new written",
          st == 200 and (again or {}).get("id") == first["id"] and len(history(ref)) == n_before, (st, msg(again)[:200]))
    check("...and no STANDING_DECISION REFER for a retry", not refer_row(ref, "STANDING_DECISION:"))
    declining = [A.scheme(SA, decline_pd=0.0) if x.get("code") == SA else x for x in schemes()]
    A.activate_policy("APPROVE_AND_DECLINE", A.policy("APPROVE_AND_DECLINE", schemes=declining, qaSampleRate=1.0))
    figs = A.figures(ref)
    st, again = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
    row = refer_row(ref, "STANDING_DECISION:")
    check("a decline rule that now holds over a standing automated approval: a human route, never an AUTO_DECLINE",
          st == 200 and (again or {}).get("decisionMode") != "AUTOMATED" and (again or {}).get("id") != first["id"],
          (st, msg(again)[:200]))
    check("REFER STANDING_DECISION storing the standing decision's id",
          row and ((row.get("pins") or {}).get("approvalGates") or {}).get("standingDecisionId") == first["id"], row)
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the pack's AUTO_DECLINE",
          rp.get("reproduced") is True and rp.get("replayedOutcome") == "AUTO_DECLINE", rp)
    autos = [h for h in history(ref) if h.get("decisionMode") == "AUTOMATED"]
    check("exactly one automated decision on the deal, still the approval",
          len(autos) == 1 and autos[0].get("outcome") == "APPROVE", [(h.get("id"), h.get("outcome")) for h in autos])
    check("rating, pricing, capital and spread are byte-identical", A.figures(ref) == figs)
    newer = A.activate_policy("APPROVE_AND_DECLINE", pack_payload())
    check("the approving version is active again", newer.get("active"), newer)
    return newer


def override_section(ref):
    print("== 7. people's review of an automated approval: override to DECLINE, no appeal ==")
    auto = route(ref)
    check("O is auto-approved", auto.get("decisionMode") == "AUTOMATED" and auto.get("outcome") == "APPROVE", auto)
    wait_status(ref, "APPROVED")
    figs = A.figures(ref)
    before = canon(history(ref))
    before_n = len(history(ref))
    body = {"outcome": "DECLINE", "reason": "The approval rules miss the borrower's covenant breach elsewhere."}
    decider = decider_for(ref)
    check("a person with the routed authority exists for the override", decider is not None)
    for label, b, actor, want in [
        ("no X-Actor", body, None, 400),
        ("to APPROVE", dict(body, outcome="APPROVE"), decider, 400),
        ("the RM of record", body, A.RM, 403),
        ("a signer of the policy", body, A.MRM_SIGNER, 403),
        ("a service principal", body, "system.auto-decision", 403)]:
        st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override", b, actor=actor)
        check(f"override of an approval by {label} is {want}", st == want, (st, msg(r)[:240]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/appeal", {"reason": "Appeal of an approval, please"},
                 actor=A.RM)
    check("an approval cannot be appealed (409 APPEAL_NOT_APPLICABLE)", st == 409 and "APPEAL_NOT_APPLICABLE" in msg(r),
          (st, msg(r)[:240]))
    check("the refusals wrote nothing", canon(history(ref)) == before)
    st, out = call("POST", f"/decision/api/decisions/{ref}/auto/override", body, actor=decider)
    check("the override is 200", st == 200, (st, msg(out)[:300]))
    hist = history(ref)
    new = hist[0] if hist else {}
    check("a NEW decision DECIDED / DECLINE by a person supersedes the automated approval; both kept",
          new.get("id") != auto["id"] and new.get("outcome") == "DECLINE" and new.get("status") == "DECIDED"
          and new.get("supersedesDecisionId") == auto["id"] and new.get("decisionMode") != "AUTOMATED"
          and len(hist) == before_n + 1 and any(h.get("id") == auto["id"] for h in hist), new)
    check("the application is DECLINED", wait_status(ref, "DECLINED") == "DECLINED")
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice",
                 {"reason": "Release the overridden approval notice"}, actor="credit.officer")
    check("the superseded approval's applicant notice cannot be released (409)", st == 409, (st, msg(r)[:200]))
    check("rating, pricing, capital and spread are byte-identical", A.figures(ref) == figs)


def release_section(ref):
    print("== 8. the applicant's approved notice: HELD until a named non-signer releases it ==")
    route(ref)
    rows = lifecycle_notice(ref, "LIFECYCLE_APPROVED")
    check("the applicant leg is HELD", rows and str(rows[0].get("applicantOutcome", "")).startswith("HELD"), rows[:1])
    check("nothing reached the applicant", not applicant(notifications(ref, "LIFECYCLE_APPROVED")))
    reason = {"reason": "Reviewed the automated approval; tell the applicant."}
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor=A.POLICY_SIGNER)
    check("a signer of the policy cannot release it (403)", st == 403, (st, msg(r)[:200]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.officer")
    check("a named non-signer releases it (200)", st == 200, (st, msg(r)[:240]))
    sent = []
    for _ in range(30):
        sent = applicant(notifications(ref, "LIFECYCLE_APPROVED"))
        if sent:
            break
        time.sleep(1)
    check("the applicant is told, in the customer-facing wording",
          len(sent) == 1 and sent[0].get("templateKey") == "LIFECYCLE_APPROVED_APPLICANT", sent)
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.head")
    check("a second release is 409", st == 409, (st, msg(r)[:200]))


def cad_section(ref):
    print("== 9. CAD and the limit release on an automated approval are run by people ==")
    cad = must(*call("POST", "/decision/api/cad/cases", {"applicationRef": ref, "counterpartyName": f"W3B {SUF}",
                                                        "cpType": "NEW"}, actor="cad.officer"), "CAD case")
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override",
                 {"outcome": "DECLINE", "reason": "Override after documentation started"}, actor="cro")
    check("once a CAD case exists the approval cannot be overridden (409 AUTO_APPROVAL_IN_CAD)",
          st == 409 and "AUTO_APPROVAL_IN_CAD" in msg(r), (st, msg(r)[:240]))
    for it in cad["items"]:
        must(*call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": f"DMS-W3B-{SUF}"},
                   actor="cad.officer"), "comply")
    cid = cad["cadCase"]["id"]
    comp = must(*call("POST", f"/decision/api/cad/cases/{cid}/complete", actor="cad.maker"), "complete")
    check("CAD completed by a person", comp["cadCase"]["status"] == "COMPLETED", comp.get("cadCase"))
    st, r = call("POST", f"/decision/api/cad/cases/{cid}/limit-release", {"processingFeeAmortised": True,
                                                                          "lienMarked": True, "cashMarginCaptured": True,
                                                                          "comment": "W3 lane b release"},
                 actor="system.auto-decision")
    check("the lane's principal cannot release limits (403)", st == 403, (st, msg(r)[:200]))
    st, r = call("POST", f"/decision/api/cad/cases/{cid}/limit-release", {"processingFeeAmortised": True,
                                                                          "lienMarked": True, "cashMarginCaptured": True,
                                                                          "comment": "W3 lane b release"},
                 actor="cad.maker")
    check("a person releases the limits under the automated approval (LIMIT_RELEASED)",
          st == 200 and ((r or {}).get("cadCase") or {}).get("status") == "LIMIT_RELEASED", (st, msg(r)[:240]))


def kill_switch_section(ref, pulled):
    print("== 10. the kill switch REFERs approvals ==")
    sw = must(*call("POST", f"{CTRL}/suspend", {"scope": "SCHEME", "packCode": A.CODE, "schemeCode": SA,
                                               "reason": "W3 lane b: approvals under review"}, actor="cro"), "suspend")
    pulled.append(sw["recordKey"])
    d = route(ref)
    row = refer_row(ref, "SUSPENDED:")
    check("a suspended scheme's approval is a REFER to people", d.get("decisionMode") != "AUTOMATED" and row,
          (d.get("decisionMode"), row))
    rp = replay(row["id"]) if row else {}
    check("replay reproduces the pack's AUTO_APPROVE behind the suspension",
          rp.get("reproduced") is True and rp.get("suspendedAtTheTime") is True, rp)


def monitoring_section(deals, pack):
    print("== 11. monitoring, drift and the AUTO_DECISIONS dataset cover approvals ==")
    mon = must(*call("GET", f"/decision/api/auto-decision/monitoring?scheme={SA}"), "monitoring A")
    t = mon.get("totals") or {}
    autos = [e for ref in (deals["A"], deals["B"], deals["O"], deals["R"], deals["Z"]) for e in evaluations(ref)]
    n_appr = sum(1 for e in autos if e.get("outcome") == "AUTO_APPROVE")
    ar = t.get("approveRate") or {}
    check("the approve rate states its numerator and denominator (the scheme's AUTO_APPROVE rows / its evaluations)",
          ar.get("status") == "STATED" and ar.get("numerator") == n_appr and ar.get("denominator") == t.get("volume")
          and "not enabled" not in str(ar.get("basis")), ar)
    ao = mon.get("approvalOverrides") or {}
    check("overrides of automated approvals are counted apart: 1 of the scheme's approvals",
          ao.get("numerator") == 1 and ao.get("denominator") == n_appr and "approval" in str(ao.get("basis")), ao)
    ov = mon.get("overrides") or {}
    check("overrides of declines stay a separate rate (no automated decline on this scheme: NOT_STATED)",
          ov.get("status") == "NOT_STATED" and ov.get("denominator") == 0, ov)
    ac = (mon.get("approvalChecks") or {}).get("byCheck") or {}
    check("the lane's approval checks are broken out (one STANDING_DECISION on the scheme)",
          ac.get("STANDING_DECISION") == 1, mon.get("approvalChecks"))
    qa = ((mon.get("qaByOutcome") or {}).get("AUTO_APPROVE") or {})
    check("QA per outcome: the approvals were considered and sampled (rate 1.0)",
          qa.get("considered", 0) >= 1 and qa.get("sampled") == qa.get("considered")
          and (qa.get("sampledShare") or {}).get("status") == "STATED", mon.get("qaByOutcome"))
    ed = (mon.get("earlyDelinquency") or {}).get("automated") or {}
    check("early delinquency of automated approvals is a stated cohort now that approvals exist",
          ed.get("cohort") == "automated approvals" and ed.get("approvals", 0) >= n_appr - 1, ed)
    monc = must(*call("GET", f"/decision/api/auto-decision/monitoring?scheme={SC}"), "monitoring C")
    rows = [x for x in monc.get("drift") or [] if x.get("packCode") == A.CODE and x.get("scheme") == SC]
    m = next((x for x in (rows[0].get("metrics") if rows else []) if x.get("metric") == "approveRate"), {})
    check("drift on the approve rate: 1 of 1 against an expected 0 ± 10% is BREACHED",
          m.get("status") == "BREACHED" and m.get("numerator") == 1 and m.get("denominator") == 1, rows)
    st, b = call("GET", "/portfolio/api/reports/datasets/AUTO_DECISIONS/rows", actor="cro")
    drows = (b or {}).get("rows") if isinstance(b, dict) else None
    drows = drows if isinstance(drows, list) else []
    mine = [r for r in drows if r.get("applicationReference") in deals.values()]
    check("the AUTO_DECISIONS dataset holds an AUTO_APPROVE row",
          st == 200 and any(r.get("outcome") == "AUTO_APPROVE" for r in mine), (st, len(drows)))
    ovr = [r for r in mine if r.get("applicationReference") == deals["O"] and r.get("outcome") == "AUTO_APPROVE"]
    check("...and the approval override on it", ovr and str(ovr[0].get("overrides")) not in ("none", "NOT_APPLICABLE"),
          ovr)


if __name__ == "__main__":
    H.main_with("e2e_auto_decision_approve", run)
