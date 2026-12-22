#!/usr/bin/env python3
"""
BDB H.4 — override, appeal and the applicant's notice on an AUTOMATED decline.

Asserts, through the gateway on the integrated stack, with a dual-signed DECLINE_ONLY AUTO_DECISION_POLICY:
  * OVERRIDE  POST /decision/api/decisions/{ref}/auto/override
      - X-Actor missing 400, a short reason 400, an unsupported outcome 400, a reason code on an approval 400;
      - a service principal 403, the RM of record 403, a signer of the policy 403, a person without the authority the
        deal routes to 403 — each refusal writes nothing (history and reversals byte-identical);
      - a person with that authority (DoA evaluated at the time, recorded on the reversal) overrides: a NEW decision
        row supersedes the automated one, BOTH kept, the automated row byte-identical; the trail names the person;
      - the application moves to APPROVED through the lifecycle outbox and the workflow is REOPENED (never by a typed
        status); a second override is 409; the rating, capital and price of record are byte-identical;
      - after the window (overrideWindowDays) the override is 409 OVERRIDE_WINDOW_CLOSED.
  * APPEAL  POST …/auto/appeal
      - only the RM of record (403 otherwise), a reason (400), within appealWindowDays (409 after);
      - routes to people per DoA with REFERRED_ON_APPEAL on the trail; one open appeal (a second is 409);
      - a person then decides the appealed deal through the ordinary decide path.
  * APPLICANT NOTICE  — the automated decline's applicant leg is HELD (route flag holdApplicantWhenAutomated, default
    true); nothing reaches the applicant until a named person releases it (signer 403, service 403, reason 400);
    the released notice carries the DECLINE_REASON customerText; a second release is 409; an overridden decision's
    notice can no longer be released (409); a signer of the policy IN FORCE (a later version, not the pinned one) is
    403 on the release and refused by the gates read. A release made while the decline notice is still PENDING (its
    first enqueue failed, the test-only fault arm) is final: the notice's delivery sends the legs under it, a second
    release by another person is 409 ALREADY_RELEASED both before and after that delivery (the gates read agrees), and
    the release row keeps the first releaser with an outcome that says the notice was sent.
  * TAKEN OVER BY PEOPLE — appeal, the appeal route sent back (REFER) by its approver, the RM routes again: the route
    goes to people (a PENDING human decision, not AUTOMATED), the automated lane records nothing, the superseded
    decline is not delivered again and the application is PENDING_APPROVAL.
  * GATES READ — GET …/auto/gates is a lock-free dry run: the same readiness on every read, and nothing written.
The suite restores the jurisdiction's AUTO_DECISION_POLICY to OFF before it exits.
"""
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF, q  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DECISION_DB = os.path.join(os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data"), "decision.db")
JUR = "IN-RBI"
SCHEME = f"OV{SUF}"
CODE = f"w2a_override_{SUF}"
AUTHOR = "policy.author.w2a"
POLICY_SIGNER = "policy.signer.w2a"   # a policy approver who ALSO holds credit authority (CRO)
POLICY_SIGNER2 = "policy.signer2.w2a"  # signs a LATER version only: a signer of the pack in force, never of the pinned one
MRM_SIGNER = "modelrisk.carol"
RM = "rm.user"
NOBODY = "analyst.w2a"          # a person with no credit authority
DECIDERS = ["credit.officer", "cro", "credit.head", "credit.committee"]


def policy(mode="DECLINE_ONLY", override_days=30, appeal_days=15):
    return {"mode": mode, "qaSampleRate": 0.10, "appealWindowDays": appeal_days, "overrideWindowDays": override_days,
            "illustrative": True,
            "schemes": [{
                "code": SCHEME, "label": "W2 lane A override scheme", "scope": {"segments": ["SME"]},
                "currency": "INR", "maxAmount": 100_000_000,
                "requiredEvidence": ["spreadConfirmed", "ratingConfirmed", "kycVerified", "screeningClear"],
                "declineWhen": [{"id": "PD_ABOVE", "label": "PD above appetite", "fact": "rating.pd", "op": "GT",
                                 "value": 0.0, "reasonCode": "DR_PD_ABOVE_APPETITE"}],
                "approveWhen": []}]}


def activate(payload, label, policy_signer=POLICY_SIGNER):
    d = must(*call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": "AUTO_DECISION_POLICY", "code": CODE,
                                                    "payload": payload, "effectiveFrom": "2026-01-01",
                                                    "rationale": "w2 lane A override e2e"}, actor=AUTHOR), f"draft {label}")
    must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=policy", actor=policy_signer), f"policy sign {label}")
    if payload.get("mode") not in ("OFF", "SHADOW"):
        must(*call("POST", f"/config/api/rulepacks/{d['id']}/preview-ack", actor=MRM_SIGNER), f"preview-ack {label}")
    return must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=model-risk", actor=MRM_SIGNER), f"mrm sign {label}")


def master_author(type_, key, payload):
    rec = must(*call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                     actor="w2a.maker.cfg"), f"submit {type_}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="w2a.checker.cfg"), f"approve {type_}/{key}")


CPS = {}


def counterparty(tag):
    cp = H.make_cp(tag, RM, segment="SME")
    master_author("APPLICANT_CHANNEL_PREFERENCE", cp["reference"],
                  {"channels": ["EMAIL"], "email": f"{tag.lower()}.{SUF}@applicant.invalid", "active": True})
    CPS[tag] = cp
    return cp


def deal(tag):
    cp = CPS.get(tag) or counterparty(tag)
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 50_000_000,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": 40_000_000, "secured": True, "scheme": SCHEME}, actor=RM), f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor=RM), "pricing")
    return cp, ref


def auto_decline(tag):
    cp, ref = deal(tag)
    d = must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), f"route {tag}")
    if not (d.get("decisionMode") == "AUTOMATED" and d.get("outcome") == "DECLINE"):
        raise H.Abort(f"{tag} was not auto-declined: {str(d)[:300]}")
    return cp, ref, d


def history(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/history"), f"history {ref}")


def reversals(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto/reversals"), f"reversals {ref}")


def gates(ref, actor):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto/gates?actor={q(actor)}", actor=actor), f"gates {ref}")


def evaluations(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto-decisions"), f"auto-decisions {ref}")


def figures(ref):
    f = H.figures_of_record(ref)
    return {k: f[k] for k in ("rating", "pricing", "capital", "covenants", "limits")}


def wait_status(ref, want, timeout=40):
    st = None
    for _ in range(timeout):
        _, app = call("GET", f"/origination/api/applications/{ref}")
        st = (app or {}).get("status") if isinstance(app, dict) else None
        if st == want:
            return st
        time.sleep(1)
    return st


def wf_instance(ref):
    _, wf = call("GET", f"/workflow/api/workflow/instances/{ref}")
    return wf if isinstance(wf, dict) else {}


def notice(ref, event="LIFECYCLE_DECLINED", timeout=30):
    rows = []
    for _ in range(timeout * 2):
        st, rows = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={q(ref)}")
        rows = [r for r in (rows if st == 200 and isinstance(rows, list) else []) if r.get("eventType") == event]
        if rows and all(r.get("status") == "ENQUEUED" for r in rows):
            return rows
        time.sleep(0.5)
    return rows


def applicant_mail(ref, event="LIFECYCLE_DECLINED"):
    st, rows = call("GET", f"/decision/api/notifications?subjectRef={q(ref)}&eventType={q(event)}")
    return [n for n in (rows if st == 200 and isinstance(rows, list) else []) if "APPLICANT" in (n.get("recipientRoles") or [])]


def decider_for(ref):
    for a in DECIDERS:
        g = gates(ref, a)
        if (g.get("override") or {}).get("allowed"):
            return a
    return None


def backdate(decision_id, days):
    """Move an automated decision's decided_at back in the live decision.db (a state only time produces)."""
    if not os.path.exists(DECISION_DB):
        return False
    conn = sqlite3.connect(f"file:{DECISION_DB}?mode=rw", uri=True, timeout=30)
    try:
        cur = conn.execute("SELECT decided_at FROM credit_decisions WHERE id = ?", (decision_id,)).fetchone()
        if not cur or not isinstance(cur[0], int):
            return False
        conn.execute("UPDATE credit_decisions SET decided_at = ? WHERE id = ?", (cur[0] - days * 86_400_000, decision_id))
        conn.commit()
        return True
    finally:
        conn.close()


def run(_provider):
    H.seed_actor(AUTHOR, "W2 lane A policy author", ["CREDIT_POLICY_AUTHOR"])
    H.seed_actor(NOBODY, "W2 lane A analyst", ["ANALYST"])
    H.seed_actor(POLICY_SIGNER, "W2 lane A policy signer with credit authority", ["POLICY_APPROVER", "CRO"])
    H.seed_actor(POLICY_SIGNER2, "W2 lane A signer of a later policy version", ["POLICY_APPROVER"])
    H.invalidate_rbac()
    try:
        pack = activate(policy(), "DECLINE_ONLY")
        check("a DECLINE_ONLY pack with override 30 / appeal 15 days is active", pack.get("active"), pack)
        sections()
    finally:
        print("== 9. restore OFF ==")
        off = activate(policy(mode="OFF"), "restore OFF")
        check("the jurisdiction's AUTO_DECISION_POLICY is OFF again", off.get("active") and off["payload"]["mode"] == "OFF", off)


def sections():
    st, customer = call("GET", "/config/api/masters/DECLINE_REASON/DR_PD_ABOVE_APPETITE")
    customer_text = ((customer or {}).get("payload") or {}).get("customerText") if st == 200 else None
    check("the DECLINE_REASON carries a governed customerText", bool(customer_text), (st, customer))
    for tag in ("OvA", "OvB", "OvC", "OvD", "OvE", "OvF", "OvG"):
        counterparty(tag)
    time.sleep(11)   # the notice reader's master cache (10 s) sees the applicant preferences just approved
    override_section(customer_text)
    appeal_section()
    release_section(customer_text)
    window_section()
    appeal_refer_section()
    release_pending_section()
    in_force_signer_section()   # LAST: it puts a second policy version in force, which the sections above must not see


def override_section(customer_text):
    print("== 1. an automated decline: the applicant's notice is HELD ==")
    cp, ref, auto = auto_decline("OvA")
    rows = notice(ref)
    check("one LIFECYCLE_DECLINED notice, ENQUEUED, its applicant leg HELD (nothing sent to the applicant)",
          len(rows) == 1 and str(rows[0].get("applicantOutcome", "")).startswith("HELD:") and not applicant_mail(ref),
          rows[:1])
    check("the internal decline notice still went to the bank's people",
          len(H.call("GET", f"/decision/api/notifications?subjectRef={q(ref)}&eventType=LIFECYCLE_DECLINED")[1] or []) >= 1)

    before_hist = history(ref)
    auto_row = H.canon([h for h in before_hist if h.get("id") == auto["id"]])
    before_figs = figures(ref)
    before_rev = H.canon(reversals(ref))

    print("== 2. override refusals write nothing ==")
    body = {"outcome": "APPROVE", "reason": "The PD rule misreads this borrower's cyclical trough."}
    decider = decider_for(ref)
    check("a person with the routed authority exists for the override", decider is not None, DECIDERS)
    # Review a-backend #7: the gates read is a lock-free dry run of the override's route (it no longer takes the
    # service-wide credit-route lock) — the same readiness as before, and nothing written.
    snap = (H.canon(history(ref)), H.canon(reversals(ref)), H.canon(evaluations(ref)))
    g1, g2 = gates(ref, decider), gates(ref, decider)
    check("the gates read answers the decider the same readiness twice: override allowed, appeal refused (not the RM)",
          decider is not None and g1 == g2 and g1.get("automatedDecisionId") == auto["id"]
          and g1["override"]["allowed"] and g1["override"]["reason"] is None and not g1["appeal"]["allowed"]
          and "RM of record" in str(g1["appeal"]["reason"]), (g1, g2))
    check("the gates reads wrote nothing (history, reversals and the automated evaluations unchanged)",
          (H.canon(history(ref)), H.canon(reversals(ref)), H.canon(evaluations(ref))) == snap)
    cases = [
        ("no X-Actor", body, None, 400),
        ("a short reason", {"outcome": "APPROVE", "reason": "too short"}, decider, 400),
        ("an unsupported outcome", {"outcome": "REFER", "reason": body["reason"]}, decider, 400),
        ("a reason code on an approval", dict(body, reasonCode="DR_CREDIT_POLICY"), decider, 400),
        ("a service principal", body, "system.auto-decision", 403),
        ("the RM of record", body, RM, 403),
        ("a model-risk signer of the policy", body, MRM_SIGNER, 403),
        ("a conditional approval with no condition", dict(body, outcome="CONDITIONAL_APPROVE"), decider, 400),
        ("a person without the routed authority", body, NOBODY, 403),
    ]
    for label, b, actor, want in cases:
        st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override", b, actor=actor)
        check(f"override by {label} is {want}", st == want, (st, msg(r)[:240]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override", body, actor=POLICY_SIGNER)
    check("override by the policy signer — who holds CRO authority — is 403 for being a signer (never-a-signer rule)",
          st == 403 and "sign" in msg(r).lower(), (st, msg(r)[:240]))
    g_no = gates(ref, NOBODY)
    check("the gates read refuses a person below the routed authority (the dry-run DoA is checked)",
          not g_no["override"]["allowed"], g_no)
    check("the refusals wrote nothing (history and reversals unchanged)",
          H.canon(history(ref)) == H.canon(before_hist) and H.canon(reversals(ref)) == before_rev)
    g_rm = gates(ref, RM)
    check("the gates read tells the RM why they cannot override (and that they may appeal)",
          not g_rm["override"]["allowed"] and "RM" in str(g_rm["override"]["reason"]) and g_rm["appeal"]["allowed"], g_rm)

    print(f"== 3. {decider} overrides: append-only supersession, through the ordinary decide path ==")
    st, out = call("POST", f"/decision/api/decisions/{ref}/auto/override", body, actor=decider)
    check("the override is 200", st == 200, (st, msg(out)[:300]))
    revs = reversals(ref)["reversals"]
    rv = revs[0] if revs else {}
    check("one OVERRIDE reversal recording the DoA at the time (authority, rule, qualifying role)",
          len(revs) == 1 and rv.get("kind") == "OVERRIDE" and rv.get("requiredAuthority") and rv.get("doaRule")
          and rv.get("qualifyingRole") and rv.get("requestedBy") == decider, rv)
    if rv.get("status") == "ROUTED" and rv.get("committeeMode"):
        d = must(*call("GET", f"/decision/api/decisions/{ref}"), "routed override")
        vote = {"outcome": "APPROVE", "role": d.get("requiredAuthority"), "rationale": "Committee confirms the override",
                "conditions": []}
        for m in [x for x in H._committee_members(d.get("requiredAuthority"), decider, d.get("quorumRequired")) if x != decider]:
            st, d = call("POST", f"/decision/api/decisions/{ref}/decide", vote, actor=m)
            if isinstance(d, dict) and d.get("status") == "DECIDED":
                break
    hist = history(ref)
    new = hist[0] if hist else {}
    check("the decision of record is a NEW row: DECIDED / APPROVE by a person, superseding the automated one",
          new.get("id") != auto["id"] and new.get("status") == "DECIDED" and new.get("outcome") == "APPROVE"
          and new.get("supersedesDecisionId") == auto["id"] and new.get("autoReversalId") == rv.get("id")
          and new.get("decisionMode") != "AUTOMATED", new)
    check("both rows are kept and the automated row is byte-identical",
          H.canon([h for h in hist if h.get("id") == auto["id"]]) == auto_row and len(hist) == len(before_hist) + 1)
    trail = H.audit("decision", "Application", ref)
    ev = {e.get("eventType"): e for e in trail}
    check("the trail: OVERRIDE_REQUESTED → OVERRIDE_ROUTED → OVERRIDDEN, by the person (HUMAN)",
          all(k in ev for k in ("AUTO_DECISION_OVERRIDE_REQUESTED", "AUTO_DECISION_OVERRIDE_ROUTED"))
          and (rv.get("committeeMode") or (ev.get("AUTO_DECISION_OVERRIDDEN") or {}).get("actor") == decider)
          and ev["AUTO_DECISION_OVERRIDE_REQUESTED"].get("actorType") == "HUMAN", sorted(ev))
    check("the application is APPROVED through the lifecycle outbox", wait_status(ref, "APPROVED") == "APPROVED")
    wf = wf_instance(ref)
    inst = wf.get("instance") or {}
    trans = [t for t in (wf.get("transitions") or []) if t.get("kind") == "REOPENED" or "Reopened" in str(t.get("note"))]
    check("the workflow is no longer DECLINED: it was REOPENED by the reversal evidence",
          inst.get("status") != "DECLINED" and len(trans) >= 1, (inst.get("status"), [t.get("note") for t in trans]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override", body, actor=decider)
    check("a second override is 409 (the decision of record is no longer automated)", st == 409, (st, msg(r)[:200]))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice",
                 {"reason": "Release the overridden notice please"}, actor=decider)
    check("the superseded automated decline's notice cannot be released (409)", st == 409, (st, msg(r)[:200]))
    check("the held applicant decline notice was never sent", not applicant_mail(ref))
    check("rating, capital, price, covenants and limits are byte-identical", figures(ref) == before_figs)


def appeal_section():
    print("== 4. appeal: only the RM of record, routes to people, REFERRED_ON_APPEAL ==")
    cp, ref, auto = auto_decline("OvB")
    before_figs = figures(ref)
    before = H.canon(history(ref))
    reason = {"reason": "The borrower's audited accounts were restated after the decline."}
    for label, b, actor, want in [("no X-Actor", reason, None, 400), ("no reason", {"reason": ""}, RM, 400),
                                  ("someone other than the RM", reason, "credit.officer", 403),
                                  ("a service principal", reason, "system.auto-decision", 403)]:
        st, r = call("POST", f"/decision/api/decisions/{ref}/auto/appeal", b, actor=actor)
        check(f"appeal by {label} is {want}", st == want, (st, msg(r)[:200]))
    check("the refused appeals wrote nothing", H.canon(history(ref)) == before and reversals(ref)["reversals"] == [])
    st, out = call("POST", f"/decision/api/decisions/{ref}/auto/appeal", reason, actor=RM)
    check("the RM's appeal is 200", st == 200, (st, msg(out)[:300]))
    revs = reversals(ref)["reversals"]
    hist = history(ref)
    check("an APPEAL reversal, ROUTED, with the DoA at the time", revs and revs[0].get("kind") == "APPEAL"
          and revs[0].get("status") == "ROUTED" and revs[0].get("requiredAuthority"), revs[:1])
    check("the deal is routed to people (PENDING_APPROVAL) superseding the automated row, which is kept",
          hist[0].get("status") == "PENDING_APPROVAL" and hist[0].get("supersedesDecisionId") == auto["id"]
          and any(h.get("id") == auto["id"] and h.get("decisionMode") == "AUTOMATED" for h in hist), hist[:2])
    check("while people review the appeal, the application is PENDING_APPROVAL (the superseded decline is not binding)",
          wait_status(ref, "PENDING_APPROVAL") == "PENDING_APPROVAL")
    check("REFERRED_ON_APPEAL is on the trail, by the RM", any(
        e.get("eventType") == "REFERRED_ON_APPEAL" and e.get("actor") == RM for e in H.audit("decision", "Application", ref)))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/appeal", reason, actor=RM)
    check("a second appeal is 409", st == 409, (st, msg(r)[:200]))
    d = hist[0]
    body = {"outcome": "APPROVE", "role": d.get("requiredAuthority"), "rationale": "Approved on appeal", "conditions": []}
    if not d.get("committeeMode"):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor="cro")
    else:
        for m in H._committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
            st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
            if isinstance(out, dict) and out.get("status") == "DECIDED":
                break
    check("people decide the appealed deal through the ordinary decide path",
          isinstance(out, dict) and out.get("status") == "DECIDED" and out.get("outcome") == "APPROVE", (st, msg(out)[:200]))
    check("the application is APPROVED", wait_status(ref, "APPROVED") == "APPROVED")
    check("figures of record unchanged by the appeal", figures(ref) == before_figs)


def release_section(customer_text):
    print("== 5. release of the held applicant notice ==")
    cp, ref, auto = auto_decline("OvC")
    rows = notice(ref)
    check("the applicant leg is HELD", rows and str(rows[0].get("applicantOutcome", "")).startswith("HELD:"), rows[:1])
    before = H.canon(history(ref))
    before_figs = figures(ref)
    reason = {"reason": "Reviewed the automated decline; the customer text is accurate."}
    for label, b, actor, want in [("no X-Actor", reason, None, 400), ("a short reason", {"reason": "ok"}, "credit.officer", 400),
                                  ("a service principal", reason, "system.auto-decision", 403),
                                  ("a signer of the policy", reason, POLICY_SIGNER, 403)]:
        st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", b, actor=actor)
        check(f"release by {label} is {want}", st == want, (st, msg(r)[:200]))
    check("nothing reached the applicant before the release", not applicant_mail(ref))
    st, out = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.officer")
    check("the release by a named person is 200", st == 200, (st, msg(out)[:300]))
    mail = []
    for _ in range(30):
        mail = applicant_mail(ref)
        if mail:
            break
        time.sleep(0.5)
    check("one applicant decline notice is now sent, worded by the customer-facing template",
          len(mail) == 1 and mail[0].get("templateKey") == "LIFECYCLE_DECLINED_APPLICANT", mail)
    check("it carries the DECLINE_REASON customerText", mail and customer_text and customer_text in str(mail[0].get("renderedBody")),
          mail[:1])
    rows = notice(ref)
    check("the notice row records the release", rows and str(rows[0].get("applicantOutcome", "")).startswith("RELEASED"), rows[:1])
    rel = reversals(ref)["noticeReleases"]
    check("the release is recorded once, by the person", len(rel) == 1 and rel[0].get("releasedBy") == "credit.officer", rel)
    check("the release history states the notice SENT", rel and rel[0].get("noticeState") == "SENT", rel)
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.officer")
    check("a second release is 409", st == 409, (st, msg(r)[:200]))
    check("the release moved no decision and no figure", H.canon(history(ref)) == before and figures(ref) == before_figs)


def window_section():
    print("== 6. windows: appeal 15 days, override 30 days ==")
    cp, ref, auto = auto_decline("OvD")
    if not backdate(auto["id"], 20):
        check("SKIP — the live decision.db is not reachable here, so the window cannot be aged", True)
        return
    g = gates(ref, RM)
    check("20 days on: the appeal window is closed (gates read says so)", not g["appeal"]["allowed"]
          and "window" in str(g["appeal"]["reason"]).lower(), g)
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/appeal",
                 {"reason": "The borrower's accounts were restated."}, actor=RM)
    check("appeal after the window is 409 APPEAL_WINDOW_CLOSED", st == 409 and "APPEAL_WINDOW_CLOSED" in msg(r), (st, msg(r)[:200]))
    decider = decider_for(ref)
    check("20 days on, the override window (30 days) is still open", decider is not None)
    backdate(auto["id"], 20)
    before = H.canon(history(ref))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/override",
                 {"outcome": "APPROVE", "reason": "The PD rule misreads this borrower."}, actor=decider or "credit.officer")
    check("40 days on, the override is 409 OVERRIDE_WINDOW_CLOSED", st == 409 and "OVERRIDE_WINDOW_CLOSED" in msg(r),
          (st, msg(r)[:200]))
    check("the refused acts wrote nothing", H.canon(history(ref)) == before and reversals(ref)["reversals"] == [])


def appeal_refer_section():
    print("== 7. after an appeal, a re-route goes to PEOPLE: the automated lane never decides a reviewed case again ==")
    # Review a-backend #0: appeal -> the appeal route is sent back (REFER) by its approver -> the RM routes again. That
    # route used to run the automated lane, which returned the SUPERSEDED automated decline (the case stuck) or declined
    # again a case people had reviewed. A deal some decision supersedes an automated one on is taken over by people.
    cp, ref, auto = auto_decline("OvE")
    evals_before = H.canon(evaluations(ref))
    before_figs = figures(ref)
    must(*call("POST", f"/decision/api/decisions/{ref}/auto/appeal",
               {"reason": "The borrower's audited accounts were restated after the decline."}, actor=RM), "appeal OvE")
    hist = history(ref)
    d = hist[0] if hist else {}
    check("the appeal route is PENDING_APPROVAL and supersedes the automated decline",
          d.get("status") == "PENDING_APPROVAL" and d.get("supersedesDecisionId") == auto["id"], hist[:2])
    if not d.get("committeeMode"):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide",
                       {"outcome": "REFER", "role": d.get("requiredAuthority"),
                        "rationale": "Send back: restate the projections before a decision.", "conditions": []},
                       actor="cro")
        check("the appeal route's approver decides REFER (a send-back; nothing binding)",
              st == 200 and isinstance(out, dict) and out.get("status") == "DECIDED" and out.get("outcome") == "REFER",
              (st, msg(out)[:240]))
    else:
        check("NOTE — the appeal routed to a committee, whose round a REFER vote does not close; the RM re-routes over the"
              " round with no votes cast, the same taken-over route", True)
    st, rr = call("POST", f"/decision/api/decisions/{ref}/route", actor=RM)
    check("the RM's re-route is 200 and a NEW decision for people: PENDING_APPROVAL, not AUTOMATED, not the superseded"
          " automated decline",
          st == 200 and isinstance(rr, dict) and rr.get("id") not in (auto["id"], d.get("id"))
          and rr.get("status") == "PENDING_APPROVAL" and rr.get("decisionMode") != "AUTOMATED", (st, msg(rr)[:300]))
    hist = history(ref)
    check("the history holds ONE automated row — the original decline, kept — and the re-route on top",
          [h.get("id") for h in hist if h.get("decisionMode") == "AUTOMATED"] == [auto["id"]]
          and hist and hist[0].get("id") == (rr or {}).get("id"), [(h.get("id"), h.get("status"), h.get("decisionMode"))
                                                                   for h in hist])
    check("the automated lane recorded nothing on the re-route (no new decline, no evaluation row)",
          H.canon(evaluations(ref)) == evals_before, evaluations(ref))
    check("the application is PENDING_APPROVAL — the superseded decline was not delivered again",
          wait_status(ref, "PENDING_APPROVAL") == "PENDING_APPROVAL")
    check("the held applicant decline notice was never sent", not applicant_mail(ref))
    check("figures of record unchanged", figures(ref) == before_figs)


def release_pending_section():
    print("== 8a. a release made while the decline notice is still PENDING is final once the notice is delivered ==")
    # Review round 2 of a-backend #4: a release recorded while the notice was PENDING ('PENDING: …') was retryable on its
    # stored outcome alone. The notice's later delivery sends the legs without rewriting the release row, so a second
    # person could release it "again", overwriting who released the notice that went out. A second release is now taken
    # only while the notice's applicant legs are still HELD.
    cp, ref = deal("OvG")
    st, arm = call("POST", "/decision/api/notifications/_simulate-lifecycle-enqueue-failure",
                   {"subjectRef": ref, "times": 1}, actor="credit.ops")
    if st != 200:
        check("SKIP — the test-only notice fault arm is not on this stack (helix.notify.test-enqueue-enabled)", True)
        return
    d = must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), "route OvG")
    check("OvG is auto-declined", d.get("decisionMode") == "AUTOMATED" and d.get("outcome") == "DECLINE", d)
    rows = []
    for _ in range(20):
        _, rows = call("GET", f"/decision/api/notifications/lifecycle-notices?subjectRef={q(ref)}")
        rows = [r for r in (rows if isinstance(rows, list) else []) if r.get("eventType") == "LIFECYCLE_DECLINED"]
        if rows and (rows[0].get("attempts") or 0) >= 1:
            break
        time.sleep(0.5)
    check("the decline notice is PENDING after its first attempt failed (the armed fault)",
          rows and rows[0].get("status") == "PENDING" and rows[0].get("attempts") == 1, rows[:1])
    reason = {"reason": "Reviewed the automated decline; the customer text is accurate."}
    st, out = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.officer")
    first = (out or {}).get("release") or {} if isinstance(out, dict) else {}
    check("the release while the notice is PENDING is 200 and records PENDING (the delivery sends the legs)",
          st == 200 and str(first.get("outcome", "")).startswith("PENDING"), (st, msg(out)[:300]))
    g = gates(ref, "cro")
    check("while the notice is undelivered the gates read offers no second release, naming the first releaser",
          not g["release"]["allowed"] and "credit.officer" in str(g["release"]["reason"]), g.get("release"))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="cro")
    check("a second release while the notice is undelivered is 409 ALREADY_RELEASED",
          st == 409 and "ALREADY_RELEASED" in msg(r), (st, msg(r)[:240]))
    rel = reversals(ref)["noticeReleases"]
    check("the release history states the notice AWAITING_DELIVERY (read from the notice row, not the stored outcome)",
          len(rel) == 1 and rel[0].get("noticeState") == "AWAITING_DELIVERY" and rel[0].get("noticeStateReason"), rel)
    time.sleep(6)   # past the notice's first backoff (5 s)
    call("POST", "/decision/api/notifications/lifecycle-notices/sweep", actor="credit.ops")
    rows = notice(ref)
    check("the delivery sends the applicant legs under the earlier release (ENQUEUED, not HELD)",
          rows and rows[0].get("status") == "ENQUEUED" and not str(rows[0].get("applicantOutcome", "")).startswith("HELD"),
          rows[:1])
    mail = []
    for _ in range(30):
        mail = applicant_mail(ref)
        if mail:
            break
        time.sleep(0.5)
    check("one applicant decline notice is sent", len(mail) == 1, mail)
    rel = reversals(ref)["noticeReleases"]
    check("before anyone tries again, the history states the notice SENT though the stored outcome still says PENDING"
          " (the read writes nothing)",
          len(rel) == 1 and rel[0].get("noticeState") == "SENT"
          and str(rel[0].get("outcome", "")).startswith("PENDING"), rel)
    g = gates(ref, "cro")
    check("once the notice went out the gates read shows the release closed, naming the first releaser",
          not g["release"]["allowed"] and "credit.officer" in str(g["release"]["reason"]), g.get("release"))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="cro")
    check("a second release by another person is 409 ALREADY_RELEASED, naming the person whose release sent it",
          st == 409 and "ALREADY_RELEASED" in msg(r) and "credit.officer" in msg(r), (st, msg(r)[:240]))
    rel = reversals(ref)["noticeReleases"]
    check("the release row still names credit.officer, and its outcome now says the notice was sent",
          len(rel) == 1 and rel[0].get("releasedBy") == "credit.officer"
          and str(rel[0].get("outcome", "")).startswith("RELEASED"), rel)
    released = [e for e in H.audit("decision", "Application", ref) if e.get("eventType") == "APPLICANT_NOTICE_RELEASED"]
    check("one APPLICANT_NOTICE_RELEASED on the trail, by credit.officer (no '(retry)' by anyone else)",
          len(released) == 1 and released[0].get("actor") == "credit.officer", [(e.get("actor"), e.get("summary"))
                                                                               for e in released])
    check("still exactly one applicant notice", len(applicant_mail(ref)) == 1)


def in_force_signer_section():
    print("== 8. release: a signer of the policy IN FORCE (but not of the pinned one) is refused ==")
    # Review a-backend #3: the release passed no jurisdiction to the signer rule, so only the PINNED pack's signers were
    # excluded. It now reads the deal's jurisdiction first and excludes the signers of the pack in force as well.
    cp, ref, auto = auto_decline("OvF")
    rows = notice(ref)
    check("OvF: the applicant leg is HELD", rows and str(rows[0].get("applicantOutcome", "")).startswith("HELD:"), rows[:1])
    v2 = activate(policy(override_days=31), "DECLINE_ONLY v2", policy_signer=POLICY_SIGNER2)
    check("a later DECLINE_ONLY version is in force, policy-signed by a person who did not sign the pinned one",
          v2.get("active") and v2.get("policySignedOffBy") == POLICY_SIGNER2
          and v2.get("version") != auto.get("policyPackVersion"), (v2.get("version"), auto.get("policyPackVersion")))
    before = (H.canon(history(ref)), H.canon(reversals(ref)))
    reason = {"reason": "Reviewed the automated decline; the customer text is accurate."}
    g = gates(ref, POLICY_SIGNER2)
    check("the gates read refuses that signer the release, naming the policy in force",
          not g["release"]["allowed"] and "in force" in str(g["release"]["reason"]), g.get("release"))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor=POLICY_SIGNER2)
    check("release by a signer of the policy in force (not of the pinned pack) is 403, naming the policy in force",
          st == 403 and "in force" in msg(r), (st, msg(r)[:240]))
    check("the refused release wrote nothing and reached no applicant",
          (H.canon(history(ref)), H.canon(reversals(ref))) == before and not applicant_mail(ref))
    st, r = call("POST", f"/decision/api/decisions/{ref}/auto/release-notice", reason, actor="credit.officer")
    check("a person who signed neither version releases it (200): the 403 above was the signer rule", st == 200,
          (st, msg(r)[:240]))


if __name__ == "__main__":
    H.main_with("e2e_auto_decision_override", run)
