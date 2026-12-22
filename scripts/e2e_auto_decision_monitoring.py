#!/usr/bin/env python3
"""
BDB H.5 — monitoring, QA sampling and the kill switch of the automated decision lane.

Asserts, through the gateway on the integrated stack:
  * the migration (static, on planted rows): V2.160 absorbs every ACTIVE AUTO_DECISION_SUSPENSION record into ONE
    AUTO_DECISION_CONTROL record per scope (a suspending record wins over a lifting one), retires the legacy rows and
    a record naming no pack maps to ALL (wider, never narrower);
  * the validator: driftThresholds and qaSampleOutcomes are checked at draft (400);
  * AUTO_DECISION_CONTROL is never written through the generic master engine (400) nor by a person straight on
    config-service's service-only store (403);
  * the kill switch: suspending ONE scheme or ALL makes the very next route REFER (the ordinary human route); the
    suspender is one person holding CRO / Head of Credit — no X-Actor 400, a short reason 400, a service principal /
    an AI agent / a person without the role 403; resuming is maker-checker (self-approval 403, a second pending
    request 409, a lifted switch cannot be resumed 409); every act is on the trail naming who; a notice is recorded;
  * an unreadable kill switch REFERs (fail closed) and its read is 502, never "not suspended";
  * QA sampling: every automated decision is considered once; sampled exactly when SHA-256(decision id) < the pinned
    pack's qaSampleRate (recomputed here); a sampled decision opens ONE review WorkItem in the QA pool; confirm / flag
    need a reason (400), a person (403), the QA role (403), not a signer of the pack (403), an OPEN review (409); the
    review closes the WorkItem; a flag counts against the scheme;
  * the monitoring read reconciles with the evaluation rows, every rate states its numerator and denominator, no
    denominator is NOT_STATED; a REFER the kill switch produced (suspended or unreadable) is left out of the volume
    and the rates and counted apart as referredByRegister; the override / appeal rates are the H.4 reversals over the
    AUTO_DECLINE evaluations (an appeal this suite records as the RM of record is counted), NOT_STATED only with no
    automated decline in the window; the window filter holds; in SHADOW mode a would-be REFER the kill switch produced
    is left out of the shadow volume and the would-be rates and counted apart as the shadow's referredByRegister;
  * drift: the sweep, run now by a person (a service principal 403), raises one alert per breached metric with an
    audit event and a lifecycle notice; a second run raises nothing new;
  * the decision of record, the rating, pricing, capital and the application status are byte-identical across the
    QA review, the monitoring read and the drift sweep.
The suite restores the jurisdiction's pack to OFF, lifts any switch it pulled and disarms the fault before it exits.
"""
import hashlib
import json
import os
import sqlite3
import sys
import time
import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, SUF  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JUR = "IN-RBI"
SCHEME = f"H5{SUF}"
CODE = f"h5_monitor_{SUF}"
AUTHOR = "policy.author.h5"
POLICY_SIGNER = "policy.h5signer"      # a policy approver who ALSO holds CREDIT_OFFICER: proves the signer rule on QA
MRM_SIGNER = "modelrisk.carol"
AI_AGENT = "ai.h5agent"
QA_POOL = "auto-decision-qa.queue"
CTRL = "/decision/api/auto-decision/control"
# Refer-reason prefixes a governed register writes at routing (AutoDecisionService): not the policy's own outcome.
REGISTER_PREFIXES = ("SUSPENDED:", "REASON_CODE_INACTIVE:", "REASON_CODES_UNREADABLE:")


def by_register(e, outcome_key="outcome"):
    """The replay's test: a REFER whose refer reasons carry a register prefix (a SHADOW row: outcome_key wouldBeOutcome)."""
    return e.get(outcome_key) == "REFER" and any(str(x).startswith(REGISTER_PREFIXES) for x in (e.get("referReasons") or []))


def score(decision_id):
    """The sampler, recomputed: SHA-256("helix.auto-decision.qa|<id>"), top 52 bits / 2^52."""
    d = hashlib.sha256(f"helix.auto-decision.qa|{decision_id}".encode()).digest()
    return (int.from_bytes(d[:7], "big") >> 4) / float(1 << 52)


def policy(rate=1.0, mode="DECLINE_ONLY", drift=None):
    scheme = {
        "code": SCHEME, "label": "H.5 monitoring scheme", "scope": {"segments": ["SME"]},
        "currency": "INR", "maxAmount": 100_000_000,
        "requiredEvidence": ["spreadConfirmed", "ratingConfirmed", "kycVerified", "screeningClear"],
        "declineWhen": [{"id": "PD_ABOVE", "label": "PD above appetite", "fact": "rating.pd", "op": "GT",
                         "value": 0.0, "reasonCode": "DR_PD_ABOVE_APPETITE"}],
    }
    p = {"mode": mode, "qaSampleRate": rate, "qaSampleOutcomes": ["AUTO_DECLINE"], "appealWindowDays": 15,
         "illustrative": True, "schemes": [scheme],
         "driftThresholds": drift if drift is not None else {
             "windowDays": 1, "minVolume": 3, "expectedDeclineRate": 0.0, "maxDeclineRateDeviation": 0.3,
             "maxReferRate": 0.95, "maxQaFlagRate": 0.0, "minQaReviews": 1}}
    return p


def draft(payload, actor=AUTHOR, code=CODE):
    return call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": "AUTO_DECISION_POLICY", "code": code,
                                                 "payload": payload, "effectiveFrom": "2026-01-01",
                                                 "rationale": "H.5 e2e"}, actor=actor)


def activate(payload, label, code=CODE):
    d = must(*draft(payload, code=code), f"draft {label}")
    must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=policy", actor=POLICY_SIGNER), f"policy sign {label}")
    if payload.get("mode") not in ("OFF", "SHADOW"):
        # H.6: a version that decides cases needs the model-risk signer's impact-preview acknowledgement first.
        must(*call("POST", f"/config/api/rulepacks/{d['id']}/preview-ack", actor=MRM_SIGNER), f"preview-ack {label}")
    return must(*call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=model-risk", actor=MRM_SIGNER),
                f"mrm sign {label}")


def active_pack():
    return must(*call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=AUTO_DECISION_POLICY"), "active pack")


def deal(tag, amount=50_000_000, rm="rm.user"):
    cp = H.make_cp(tag, rm, segment="SME")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": int(amount * 0.8), "secured": True, "scheme": SCHEME}, actor=rm), "create application")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    return ref


def route(ref, label):
    return must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), f"route {label}")


def evaluations(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto-decisions"), f"auto-decisions {ref}")["evaluations"]


def shadows(ref):
    return must(*call("GET", f"/decision/api/decisions/{ref}/auto-decisions"), f"auto-decisions {ref}")["shadows"]


def qa_rows(ref):
    rows = must(*call("GET", f"/decision/api/auto-decision/qa?reference={ref}"), f"qa rows {ref}")
    return rows if isinstance(rows, list) else []


def qa_tasks(ref):
    _, rows = call("GET", f"/workflow/api/tasks/subject?type=Application&ref={H.q(ref)}")
    return [t for t in (rows if isinstance(rows, list) else []) if t.get("taskType") == "AUTO_DECISION_QA"]


def is_refer_suspended(ref, label, needle="SUSPENDED"):
    e = evaluations(ref)
    check(f"{label}: one evaluation, REFER naming {needle}", len(e) == 1 and e[0]["outcome"] == "REFER"
          and any(needle.lower() in x.lower() for x in e[0]["referReasons"]), e)


def is_human_route(label, d):
    check(f"{label}: the ordinary human route (PENDING_APPROVAL, not automated)",
          isinstance(d, dict) and d.get("status") == "PENDING_APPROVAL" and d.get("decisionMode") != "AUTOMATED", d)


def is_auto_decline(label, d):
    check(f"{label}: AUTO_DECLINE (DECIDED / DECLINE, decisionMode AUTOMATED)",
          isinstance(d, dict) and d.get("status") == "DECIDED" and d.get("outcome") == "DECLINE"
          and d.get("decisionMode") == "AUTOMATED", d)


def notices(event_type, subject_ref):
    _, rows = call("GET", f"/decision/api/notifications/lifecycle-notices?eventType={event_type}&subjectRef={H.q(subject_ref)}")
    return rows if isinstance(rows, list) else []


def wait_for(fn, seconds=20):
    end = time.time() + seconds
    out = fn()
    while not out and time.time() < end:
        time.sleep(1)
        out = fn()
    return out


# ------------------------------------------------------------------ 0. the migration, on planted rows (static)

def migration_section():
    print("== 0. V2.160 absorbs AUTO_DECISION_SUSPENSION into AUTO_DECISION_CONTROL (planted rows) ==")
    sql = open(os.path.join(ROOT, "config-service/src/main/resources/db/migration/V2.160__h5_auto_decision_control.sql")).read()
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE master_records (id integer, checker varchar(255), checker_at timestamp, comment varchar(255), "
               "created_at timestamp, jurisdiction varchar(20), maker varchar(255), maker_at timestamp, master_type "
               "varchar(60) not null, payload clob not null, record_key varchar(120) not null, status varchar(20) not null, "
               "updated_at timestamp, version integer not null, primary key (id))")
    rows = [
        (1, "P1", "ACTIVE", {"packCode": "p1", "suspended": True, "reason": "old suspension"}),
        (2, "P1b", "ACTIVE", {"packCode": "p1", "suspended": False, "reason": "a later lift"}),
        (3, "P2", "ACTIVE", {"packCode": "p2", "schemeCode": "S2", "suspended": True, "reason": "scheme suspended"}),
        (4, "P3", "ACTIVE", {"packCode": "p3", "suspended": False, "reason": "lifted"}),
        (5, "P4", "PENDING_APPROVAL", {"packCode": "p4", "suspended": True, "reason": "pending"}),
        (6, "P5", "ACTIVE", {"suspended": True, "reason": "names no pack"}),
        (7, "OTHER", "ACTIVE", {"x": 1}),
    ]
    for rid, key, status, payload in rows:
        db.execute("INSERT INTO master_records (id, master_type, record_key, status, payload, version, maker, checker) "
                   "VALUES (?, ?, ?, ?, ?, 1, 'm', 'c')",
                   (rid, "AUTO_DECISION_SUSPENSION" if key != "OTHER" else "DEDUP_RULE", key, status, json.dumps(payload)))
    db.executescript(sql)
    ctl = {r[0]: (r[1], json.loads(r[2])) for r in db.execute(
        "SELECT record_key, status, payload FROM master_records WHERE master_type='AUTO_DECISION_CONTROL'")}
    check("one control record per scope (PACK:p1, SCHEME:S2@p2, PACK:p3, ALL), nothing for the PENDING one",
          sorted(ctl) == ["ALL", "PACK:p1", "PACK:p3", "SCHEME:S2@p2"], sorted(ctl))
    check("PACK:p1: the suspending record wins over a later lift (as suspended as week 1 read it)",
          ctl.get("PACK:p1", (None, {}))[1].get("suspended") is True and ctl["PACK:p1"][1].get("scope") == "PACK", ctl.get("PACK:p1"))
    check("SCHEME:S2@p2 is a SCHEME-scoped suspension", ctl.get("SCHEME:S2@p2", (None, {}))[1].get("scope") == "SCHEME"
          and ctl["SCHEME:S2@p2"][1].get("suspended") is True, ctl.get("SCHEME:S2@p2"))
    check("PACK:p3 is carried as lifted", ctl.get("PACK:p3", (None, {}))[1].get("suspended") is False, ctl.get("PACK:p3"))
    check("a legacy record naming no pack maps to ALL (wider, never narrower)",
          ctl.get("ALL", (None, {}))[1].get("scope") == "ALL" and ctl["ALL"][1].get("suspended") is True, ctl.get("ALL"))
    check("every copied record is ACTIVE", all(v[0] == "ACTIVE" for v in ctl.values()), ctl)
    legacy = dict(db.execute("SELECT id, status FROM master_records WHERE master_type='AUTO_DECISION_SUSPENSION'").fetchall())
    check("legacy ACTIVE rows are INACTIVE and the PENDING one REJECTED",
          legacy == {1: "INACTIVE", 2: "INACTIVE", 3: "INACTIVE", 4: "INACTIVE", 5: "REJECTED", 6: "INACTIVE"}, legacy)
    other = db.execute("SELECT status FROM master_records WHERE id=7").fetchone()[0]
    check("no other master type is touched", other == "ACTIVE", other)


# ------------------------------------------------------------------ the live suite

def run(_provider):
    migration_section()
    H.seed_actor(AUTHOR, "H.5 policy author", ["CREDIT_POLICY_AUTHOR"])
    H.seed_actor(POLICY_SIGNER, "H.5 policy signer who also reviews", ["POLICY_APPROVER", "CREDIT_OFFICER"])
    H.seed_actor(AI_AGENT, "H.5 AI agent holding CRO", ["AI_AGENT", "CRO"])
    H.invalidate_rbac()
    original = active_pack()
    pulled = []           # control record keys this suite suspended, lifted at exit if still suspended
    try:
        body(original, pulled)
    finally:
        print("== 11. restore ==")
        call("POST", f"{CTRL}/_test/simulate-unreadable?on=false", actor="config.admin")
        for key in pulled:
            _, state = call("GET", CTRL)
            if not isinstance(state, dict) or key not in (state.get("suspendedScopes") or []):
                continue
            pend = [r for r in (state.get("pendingResumptions") or []) if r.get("recordKey") == key]
            rid = pend[0]["id"] if pend else (call("POST", f"{CTRL}/resume-requests",
                                                   {"recordKey": key, "reason": "H.5 e2e cleanup"}, actor="cro")[1] or {}).get("id")
            maker = pend[0].get("maker") if pend else "cro"
            call("POST", f"{CTRL}/resume-requests/{rid}/approve", {"comment": "H.5 e2e cleanup"},
                 actor="credit.head" if maker == "cro" else "cro")
        off = dict(original.get("payload") or policy(mode="OFF"))
        off["mode"] = "OFF"
        restored = activate(off, "restore OFF", code=original.get("code") or CODE)
        check("the jurisdiction's pack is OFF again", (restored.get("payload") or {}).get("mode") == "OFF"
              and restored.get("active"), restored)
        _, state = call("GET", CTRL)
        left = [k for k in (state.get("suspendedScopes") or []) if k in pulled] \
            if isinstance(state, dict) else ["unreadable"]
        check("no switch this suite pulled is still suspended", left == [], left)


def body(original, pulled):
    print(f"  (active AUTO_DECISION_POLICY before: {original.get('code')} v{original.get('version')} "
          f"mode {(original.get('payload') or {}).get('mode')})")

    print("== 1. the validator checks driftThresholds and qaSampleOutcomes at draft (400) ==")
    for label, d, needle in [
        ("a ratio above 1", {"windowDays": 7, "maxReferRate": 1.5}, "maxReferRate"),
        ("an unknown key", {"windowDays": 7, "maxSurprise": 0.1}, "maxSurprise"),
        ("an expected rate with no deviation", {"windowDays": 7, "expectedDeclineRate": 0.2}, "maxDeclineRateDeviation"),
        ("a fractional window", {"windowDays": 1.5}, "windowDays"),
    ]:
        st, b = draft(policy(drift=d))
        check(f"driftThresholds with {label} is 400 naming it", st == 400 and needle.lower() in msg(b).lower(), (st, msg(b)[:300]))
    p_bad = policy()
    p_bad["qaSampleOutcomes"] = ["REFER"]
    st, b = draft(p_bad)
    check("qaSampleOutcomes naming REFER is 400", st == 400 and "qaSampleOutcomes" in msg(b), (st, msg(b)[:300]))

    print("== 2. AUTO_DECISION_CONTROL is written only through the kill switch ==")
    st, b = call("POST", "/config/api/masters/AUTO_DECISION_CONTROL",
                 {"recordKey": "ALL", "jurisdiction": None,
                  "payload": {"scope": "ALL", "suspended": False, "reason": "generic write attempt"}}, actor="config.admin")
    check("a generic master submit of AUTO_DECISION_CONTROL is 400", st == 400 and "AUTO_DECISION_CONTROL" in msg(b), (st, msg(b)[:200]))
    st, b = call("POST", "/config/api/masters/AUTO_DECISION_SUSPENSION",
                 {"recordKey": "x", "jurisdiction": None,
                  "payload": {"packCode": "x", "suspended": True, "reason": "retired master write"}}, actor="config.admin")
    check("the retired AUTO_DECISION_SUSPENSION master is 400", st == 400 and "retired" in msg(b).lower(), (st, msg(b)[:200]))
    st, b = call("POST", "/config/api/auto-decision-control/suspend",
                 {"scope": "ALL", "reason": "straight to the store", "onBehalfOf": "cro"}, actor="cro")
    check("a person writing config's service-only store directly is 403", st == 403, (st, msg(b)[:200]))
    state = must(*call("GET", CTRL), "kill-switch state")
    check("the state names who may suspend / resume and what unreadable means",
          set(state.get("suspendRoles") or []) == {"CRO", "CREDIT_HEAD"} and "SUSPENDED" in str(state.get("unreadableMeans")), state)

    print("== 3. DECLINE_ONLY with qaSampleRate 1.0: the baseline automated decline is sampled ==")
    pack = activate(policy(rate=1.0), "rate 1.0")
    check("the pack is active, dual-signed", pack.get("active") and pack.get("policySignedOffBy") == POLICY_SIGNER, pack)
    ref_a = deal("H5Base")
    dec_a = route(ref_a, "baseline")
    is_auto_decline("baseline", dec_a)
    figures_a = H.figures_of_record(ref_a)
    qa_a = qa_rows(ref_a)
    check("one QA row for the automated decision, sampled, OPEN, with its score and basis",
          len(qa_a) == 1 and qa_a[0]["decisionId"] == dec_a["id"] and qa_a[0]["sampled"] is True
          and qa_a[0]["status"] == "OPEN" and abs(qa_a[0]["sampleScore"] - score(dec_a["id"])) < 1e-12
          and qa_a[0]["sampleRate"] == 1.0, qa_a)
    tasks_a = wait_for(lambda: qa_tasks(ref_a))
    check("ONE review WorkItem in the QA pool for the deal", len(tasks_a) == 1 and tasks_a[0].get("queueKey") == QA_POOL
          and tasks_a[0].get("status") in ("OPEN", "ASSIGNED"), tasks_a)
    check("the QA row records the task opened", qa_rows(ref_a)[0].get("taskOpened") is True, qa_rows(ref_a))

    print("== 4. the kill switch: who may pull it ==")
    good = {"scope": "SCHEME", "packCode": CODE, "schemeCode": SCHEME, "reason": "H.5 e2e: scheme under review"}
    st, b = call("POST", f"{CTRL}/suspend", good, actor=None)
    check("no X-Actor is 400", st == 400, (st, msg(b)[:200]))
    for who, why in (("system.auto-decision", "a service principal"), (AI_AGENT, "an AI agent holding CRO"),
                     ("credit.officer", "a person without CRO / Head of Credit")):
        st, b = call("POST", f"{CTRL}/suspend", good, actor=who)
        check(f"{why} cannot suspend (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"{CTRL}/suspend", dict(good, reason="short"), actor="cro")
    check("a reason under 10 characters is 400", st == 400, (st, msg(b)[:200]))
    st, b = call("POST", f"{CTRL}/suspend", {"scope": "SCHEME", "reason": "no scheme named here"}, actor="cro")
    check("a SCHEME suspension naming no scheme is 400", st == 400, (st, msg(b)[:200]))
    after_refusals = must(*call("GET", CTRL), "state after refusals")
    check("nothing was suspended by a refused request",
          not any(r.get("schemeCode") == SCHEME and r.get("suspended") for r in after_refusals.get("active") or []),
          after_refusals)

    print("== 5. suspend ONE scheme: the very next route REFERs ==")
    sw = must(*call("POST", f"{CTRL}/suspend", good, actor="cro"), "suspend the scheme")
    pulled.append(sw["recordKey"])
    check("the control record is ACTIVE, suspended, made by cro", sw.get("status") == "ACTIVE" and sw.get("suspended") is True
          and sw.get("maker") == "cro" and sw.get("recordKey") == f"SCHEME:{SCHEME}@{CODE}", sw)
    ref_b = deal("H5SuspScheme")
    is_human_route("scheme suspended", route(ref_b, "scheme suspended"))
    is_refer_suspended(ref_b, "scheme suspended")
    check("a REFER opens no QA row", qa_rows(ref_b) == [], qa_rows(ref_b))
    trail = H.audit("decision", "AutoDecisionControl", sw["recordKey"])
    check("the trail names cro pulling the switch (HUMAN)", any(e.get("eventType") == "AUTO_DECISION_KILL_SWITCH_PULLED"
          and e.get("actor") == "cro" and e.get("actorType") == "HUMAN" for e in trail), [e.get("eventType") for e in trail])
    check("config's own trail names cro too", any(e.get("eventType") == "AUTO_DECISION_SUSPENDED" and e.get("actor") == "cro"
          for e in H.audit("config", "Master:AUTO_DECISION_CONTROL", sw["recordKey"])))
    check("an AUTO_DECISION_SUSPENDED notice is recorded", wait_for(lambda: notices("AUTO_DECISION_SUSPENDED", sw["recordKey"])))

    print("== 6. resume is maker-checker ==")
    st, b = call("POST", f"{CTRL}/resume-requests", {"recordKey": sw["recordKey"], "reason": "short"}, actor="cro")
    check("a resume reason under 10 characters is 400", st == 400, (st, msg(b)[:200]))
    rq = must(*call("POST", f"{CTRL}/resume-requests", {"recordKey": sw["recordKey"], "reason": "H.5 e2e: review complete"},
                    actor="cro"), "request resumption")
    st, b = call("POST", f"{CTRL}/resume-requests", {"recordKey": sw["recordKey"], "reason": "H.5 e2e: a second request"},
                 actor="credit.head")
    check("a second pending resumption is 409", st == 409 and "PENDING" in msg(b), (st, msg(b)[:200]))
    st, b = call("POST", f"/config/api/masters/records/{rq['id']}/reject?comment=generic", actor="config.checker")
    check("the generic master reject cannot decide a resumption (400)", st == 400 and "decision-service" in msg(b), (st, msg(b)[:200]))
    st, b = call("POST", f"{CTRL}/resume-requests/{rq['id']}/approve", {"comment": "approving my own"}, actor="cro")
    check("the requester cannot approve their own resumption (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"{CTRL}/resume-requests/{rq['id']}/approve", {"comment": "not my role"}, actor="credit.officer")
    check("a person without the role cannot approve (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"{CTRL}/resume-requests/{rq['id']}/approve", {"comment": "agent approval"}, actor=AI_AGENT)
    check("an AI agent cannot approve (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"{CTRL}/resume-requests/{rq['id']}/reject", {"reason": "no"}, actor="credit.head")
    check("a rejection without a 10-character reason is 400", st == 400, (st, msg(b)[:200]))
    ref_c = deal("H5StillSusp")
    route(ref_c, "while resumption pending")
    is_refer_suspended(ref_c, "a pending resumption lifts nothing")
    ok = must(*call("POST", f"{CTRL}/resume-requests/{rq['id']}/approve", {"comment": "H.5 e2e: lifted"},
                    actor="credit.head"), "approve resumption")
    check("the approved resumption is ACTIVE and not suspended, maker cro, checker credit.head",
          ok.get("status") == "ACTIVE" and ok.get("suspended") is False and ok.get("maker") == "cro"
          and ok.get("checker") == "credit.head", ok)
    st, b = call("POST", f"{CTRL}/resume-requests", {"recordKey": sw["recordKey"], "reason": "H.5 e2e: again please"},
                 actor="cro")
    check("a lifted switch cannot be resumed (409)", st == 409 and "NOT_SUSPENDED" in msg(b), (st, msg(b)[:200]))
    ref_d = deal("H5Resumed")
    is_auto_decline("resumed", route(ref_d, "resumed"))
    trail = H.audit("decision", "AutoDecisionControl", sw["recordKey"])
    check("the trail names the requester and the approver",
          any(e.get("eventType") == "AUTO_DECISION_RESUME_REQUESTED" and e.get("actor") == "cro" for e in trail)
          and any(e.get("eventType") == "AUTO_DECISION_RESUMED" and e.get("actor") == "credit.head" for e in trail),
          [(e.get("eventType"), e.get("actor")) for e in trail])

    print("== 7. suspend ALL: every lane REFERs at once; a rejected resumption leaves it suspended ==")
    sa = must(*call("POST", f"{CTRL}/suspend", {"scope": "ALL", "reason": "H.5 e2e: stop every automated lane"},
                    actor="credit.head"), "suspend ALL")
    pulled.append(sa["recordKey"])
    check("ALL is keyed ALL and suspended by credit.head", sa.get("recordKey") == "ALL" and sa.get("suspended") is True
          and sa.get("maker") == "credit.head", sa)
    ref_e = deal("H5SuspAll")
    is_human_route("ALL suspended", route(ref_e, "ALL suspended"))
    is_refer_suspended(ref_e, "ALL suspended")
    rq2 = must(*call("POST", f"{CTRL}/resume-requests", {"recordKey": "ALL", "reason": "H.5 e2e: resume all lanes"},
                     actor="credit.head"), "request resume ALL")
    rj = must(*call("POST", f"{CTRL}/resume-requests/{rq2['id']}/reject", {"reason": "H.5 e2e: not yet, keep it off"},
                    actor="cro"), "reject resume ALL")
    check("the rejected resumption is REJECTED", rj.get("status") == "REJECTED", rj)
    ref_f = deal("H5SuspAll2")
    route(ref_f, "ALL still suspended")
    is_refer_suspended(ref_f, "a rejected resumption lifts nothing")
    rq3 = must(*call("POST", f"{CTRL}/resume-requests", {"recordKey": "ALL", "reason": "H.5 e2e: now resume all"},
                     actor="cro"), "request resume ALL again")
    must(*call("POST", f"{CTRL}/resume-requests/{rq3['id']}/approve", {"comment": "H.5 e2e: resumed"}, actor="credit.head"),
         "approve resume ALL")

    print("== 8. an unreadable kill switch REFERs (fail closed) ==")
    st, b = call("POST", f"{CTRL}/_test/simulate-unreadable?on=true", actor="config.admin")
    check("the test-only fault arm is available on the e2e stack", st == 200, (st, msg(b)[:200]))
    ref_g = deal("H5Unreadable")
    is_human_route("unreadable", route(ref_g, "unreadable"))
    is_refer_suspended(ref_g, "unreadable", needle="cannot be read")
    st, b = call("GET", CTRL)
    check("the kill-switch read is 502 while unreadable, never 'not suspended'", st == 502, (st, msg(b)[:200]))
    st, b = call("POST", f"{CTRL}/suspend", {"scope": "ALL", "reason": "suspend while unreadable"}, actor="cro")
    check("a suspension cannot be recorded while the switch is unreadable (502)", st == 502, (st, msg(b)[:200]))
    must(*call("POST", f"{CTRL}/_test/simulate-unreadable?on=false", actor="config.admin"), "disarm the fault")

    print("== 9. QA review gates; the review closes the WorkItem; nothing of record moves ==")
    rid_a = qa_a[0]["id"]
    st, b = call("POST", f"/decision/api/auto-decision/qa/{rid_a}/confirm", {"reason": "H.5 e2e: looks right"}, actor=None)
    check("no X-Actor is 400", st == 400, (st, msg(b)[:200]))
    st, b = call("POST", f"/decision/api/auto-decision/qa/{rid_a}/confirm", {"reason": "short"}, actor="credit.officer")
    check("a review reason under 10 characters is 400", st == 400, (st, msg(b)[:200]))
    st, b = call("POST", f"/decision/api/auto-decision/qa/{rid_a}/confirm", {"reason": "H.5 e2e: service review"},
                 actor="system.auto-decision")
    check("a service principal cannot review (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"/decision/api/auto-decision/qa/{rid_a}/confirm", {"reason": "H.5 e2e: agent review"}, actor=AI_AGENT)
    check("an AI agent cannot review (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"/decision/api/auto-decision/qa/{rid_a}/confirm", {"reason": "H.5 e2e: rm review"}, actor="rm.user")
    check("a person without the QA role cannot review (403)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"/decision/api/auto-decision/qa/{rid_a}/confirm", {"reason": "H.5 e2e: reviewing my own pack"},
                 actor=POLICY_SIGNER)
    check("a signer of the pack cannot review its decision (403), even holding CREDIT_OFFICER",
          st == 403 and "sign" in msg(b).lower(), (st, msg(b)[:200]))
    conf = must(*call("POST", f"/decision/api/auto-decision/qa/{rid_a}/confirm",
                      {"reason": "H.5 e2e: decline is consistent with policy"}, actor="credit.officer"), "confirm")
    check("CONFIRMED by credit.officer with the reason", conf.get("status") == "CONFIRMED"
          and conf.get("reviewedBy") == "credit.officer" and "consistent" in str(conf.get("reviewReason")), conf)
    st, b = call("POST", f"/decision/api/auto-decision/qa/{rid_a}/flag", {"reason": "H.5 e2e: changed my mind"},
                 actor="credit.officer")
    check("a completed review cannot be reviewed again (409)", st == 409, (st, msg(b)[:200]))
    closed = wait_for(lambda: [t for t in qa_tasks(ref_a) if t.get("status") not in ("OPEN", "ASSIGNED")])
    check("the review WorkItem is closed", len(closed) == 1, qa_tasks(ref_a))
    trail_a = H.audit("decision", "Application", ref_a)
    check("the trail names credit.officer confirming (HUMAN)", any(e.get("eventType") == "AUTO_DECISION_QA_CONFIRMED"
          and e.get("actor") == "credit.officer" and e.get("actorType") == "HUMAN" for e in trail_a),
          [(e.get("eventType"), e.get("actor")) for e in trail_a])
    qa_d = qa_rows(ref_d)
    check("the resumed deal's automated decline is sampled at rate 1.0", len(qa_d) == 1 and qa_d[0]["sampled"] is True, qa_d)
    flag = must(*call("POST", f"/decision/api/auto-decision/qa/{qa_d[0]['id']}/flag",
                      {"reason": "H.5 e2e: the decline reason does not match the file"}, actor="credit.officer"), "flag")
    check("FLAGGED by credit.officer", flag.get("status") == "FLAGGED" and flag.get("reviewedBy") == "credit.officer", flag)
    check("the baseline's figures and decision of record are byte-identical after the QA review",
          H.figures_of_record(ref_a) == figures_a)

    print("== 10a. sampling at rate 0.5 is the hash, deterministically ==")
    pack_b = activate(policy(rate=0.5), "rate 0.5")
    sampled_refs, seen = [], []
    for i in range(8):                      # at least four, and on until one is sampled (the hash decides which)
        if i >= 4 and sampled_refs:
            break
        ref = deal(f"H5Sample{i}")
        d = route(ref, f"sample {i}")
        is_auto_decline(f"sample {i}", d)
        rows = qa_rows(ref)
        want = score(d["id"]) < 0.5
        check(f"sample {i}: sampled == (SHA-256 score {score(d['id']):.4f} < 0.5) -> {want}",
              len(rows) == 1 and rows[0]["sampled"] is want and rows[0]["sampleRate"] == 0.5
              and rows[0]["status"] == ("OPEN" if want else "NOT_SAMPLED"), rows)
        seen.append((ref, d["id"], want))
        if want:
            sampled_refs.append(ref)
        elif rows:
            st, b = call("POST", f"/decision/api/auto-decision/qa/{rows[0]['id']}/confirm",
                         {"reason": "H.5 e2e: not sampled"}, actor="credit.officer")
            check(f"sample {i}: a NOT_SAMPLED row cannot be reviewed (409)", st == 409, (st, msg(b)[:200]))
            check(f"sample {i}: no review WorkItem for an unsampled decision", qa_tasks(ref) == [], qa_tasks(ref))
    check("at least one decision at rate 0.5 was sampled", bool(sampled_refs), seen)
    if sampled_refs:
        # Drift judges each pack VERSION on its own reviews: flag one sample of this version.
        r_v = qa_rows(sampled_refs[0])[0]
        must(*call("POST", f"/decision/api/auto-decision/qa/{r_v['id']}/flag",
                   {"reason": "H.5 e2e: flagged under the 0.5 version"}, actor="credit.officer"), "flag a 0.5 sample")
    sw2 = must(*call("POST", "/decision/api/sweeps/auto-decision-qa/run-now", actor="credit.head"), "QA catch-up sweep")
    check("the QA catch-up sweep runs and changes nothing already considered", sw2.get("outcome") == "RAN", sw2)
    for ref, did, want in seen:
        rows = qa_rows(ref)
        check(f"{ref}: still ONE QA row after the sweep (idempotent)", len(rows) == 1 and rows[0]["sampled"] is want, rows)

    print("== 10b. the monitoring read reconciles with the rows ==")
    # BDB H.4: the RM of record appeals ONE automated decline (the resumed deal's); the appeal rate must count it.
    st, appealed = call("POST", f"/decision/api/decisions/{ref_d}/auto/appeal",
                        {"reason": "H.5 e2e: the borrower's audited accounts were restated after the decline"},
                        actor="rm.user")
    appeal_ok = st == 200
    check("the RM of record appeals the resumed deal's automated decline (200)", appeal_ok, (st, msg(appealed)[:300]))
    refs = [ref_a, ref_b, ref_c, ref_d, ref_e, ref_f, ref_g] + [r for r, _, _ in seen]
    ev_all = [e for r in refs for e in evaluations(r)]
    reg = [e for e in ev_all if by_register(e)]
    ev = [e for e in ev_all if not by_register(e)]
    check("the suspended / unreadable routes wrote register REFERs (5: scheme, pending, ALL, rejected, unreadable)",
          len(reg) == 5, [(e.get("applicationReference"), e.get("referReasons")) for e in reg])
    n, nd = len(ev), sum(1 for e in ev if e["outcome"] == "AUTO_DECLINE")
    nr = sum(1 for e in ev if e["outcome"] == "REFER")
    mon = must(*call("GET", f"/decision/api/auto-decision/monitoring?scheme={SCHEME}"), "monitoring")
    check("provenance is DETERMINISTIC · POLICY", mon.get("provenance") == "DETERMINISTIC · POLICY", mon.get("provenance"))
    rows = [s for s in mon.get("schemes") or [] if s.get("scheme") == SCHEME]
    s = rows[0] if rows else {}
    check(f"scheme volume {n}, declines {nd}, refers {nr} match the evaluation rows the policy decided"
          " (register REFERs left out)",
          s.get("volume") == n and s.get("autoDeclines") == nd and s.get("refers") == nr, {k: s.get(k) for k in ("volume", "autoDeclines", "refers")})
    rb = s.get("referredByRegister") or {}
    check(f"the {len(reg)} REFERs the kill switch produced are counted apart, all SUSPENDED, with a basis",
          rb.get("count") == len(reg) and (rb.get("byRegister") or {}).get("SUSPENDED") == len(reg)
          and (rb.get("byRegister") or {}).get("REASON_CODE_INACTIVE") == 0 and rb.get("basis"), rb)
    check("the totals and the top level state the same register count",
          ((mon.get("totals") or {}).get("referredByRegister") or {}).get("count") == len(reg)
          and (mon.get("referredByRegister") or {}).get("count") == len(reg), mon.get("referredByRegister"))
    per = s.get("periods") or []
    check("the periods add up to the scheme (volume and register REFERs)",
          sum(p.get("volume") or 0 for p in per) == n
          and sum((p.get("referredByRegister") or {}).get("count") or 0 for p in per) == len(reg),
          [(p.get("period"), p.get("volume"), (p.get("referredByRegister") or {}).get("count")) for p in per])
    dr = s.get("declineRate") or {}
    check("the decline rate states its numerator and denominator", dr.get("numerator") == nd and dr.get("denominator") == n
          and dr.get("status") == "STATED" and abs(dr.get("value") - nd / n) < 1e-12, dr)
    qa = s.get("qa") or {}
    reviews = [x for r in refs for x in qa_rows(r)]
    n_s = sum(1 for x in reviews if x["sampled"])
    check(f"QA considered {len(reviews)}, sampled {n_s}, confirmed 1, flagged 2",
          qa.get("considered") == len(reviews) and qa.get("sampled") == n_s and qa.get("confirmed") == 1
          and qa.get("flagged") == 2, qa)
    fr = qa.get("flagRate") or {}
    check("the QA flag rate is 2 of 3 completed reviews", fr.get("numerator") == 2 and fr.get("denominator") == 3
          and fr.get("status") == "STATED", fr)
    ov, ap = s.get("overrides") or {}, s.get("appeals") or {}
    check(f"the override rate is STATED over the {nd} AUTO_DECLINE evaluations: none overridden",
          ov.get("status") == "STATED" and ov.get("numerator") == 0 and ov.get("denominator") == nd
          and ov.get("value") == 0 and ov.get("basis") and "ROUTE_FAILED" in str(ov.get("basis")), ov)
    want = 1 if appeal_ok else 0
    check(f"the appeal rate counts the suite's appeal: {want} of {nd} AUTO_DECLINE evaluations",
          ap.get("status") == "STATED" and ap.get("numerator") == want and ap.get("denominator") == nd
          and abs((ap.get("value") or 0) - want / nd) < 1e-12, ap)
    check("the appeal rate's status breakdown names the appeal (ROUTED, with people)",
          not appeal_ok or ((ap.get("byStatus") or {}).get("ROUTED") == 1 and (ap.get("byStatus") or {}).get("ROUTE_FAILED") == 0),
          ap.get("byStatus"))
    check("the top-level override / appeal rates are the totals' (one scheme filtered)",
          mon.get("overrides") == (mon.get("totals") or {}).get("overrides")
          and mon.get("appeals") == (mon.get("totals") or {}).get("appeals") == ap, {k: mon.get(k) for k in ("overrides", "appeals")})
    check("no claim that override / appeal records are not integrated",
          "not integrated" not in str(mon.get("overrides")) + str(mon.get("appeals")), mon.get("overrides"))
    edq = (mon.get("earlyDelinquency") or {}).get("automated") or {}
    check("early delinquency of automated approvals is NOT_STATED (no automated approval exists)",
          edq.get("status") == "NOT_STATED" and edq.get("reason"), edq)
    tomorrow = (datetime.datetime.now(datetime.timezone.utc).date() + datetime.timedelta(days=2)).isoformat()
    later = must(*call("GET", f"/decision/api/auto-decision/monitoring?scheme={SCHEME}&from={tomorrow}"), "monitoring later")
    tot = later.get("totals") or {}
    check("a window with no evaluation: volume 0 and the rates NOT_STATED (no denominator), never 0",
          tot.get("volume") == 0 and (tot.get("declineRate") or {}).get("status") == "NOT_STATED"
          and (tot.get("declineRate") or {}).get("value") is None, tot)
    for k in ("overrides", "appeals"):
        x = later.get(k) or {}
        check(f"a window with no automated decline: the {k[:-1]} rate is NOT_STATED (0 AUTO_DECLINE evaluations), with a reason",
              x.get("status") == "NOT_STATED" and x.get("value") is None and x.get("denominator") == 0
              and "automated decline" in str(x.get("reason")), x)
    st, b = call("GET", "/decision/api/auto-decision/monitoring?from=2026-13-40")
    check("a malformed date is 400", st == 400, (st, msg(b)[:200]))
    st, b = call("GET", f"/decision/api/auto-decision/monitoring?from={tomorrow}&to=2026-01-01")
    check("an inverted window is 400", st == 400, (st, msg(b)[:200]))
    dr_rows = [x for x in mon.get("drift") or [] if x.get("packCode") == CODE and x.get("scheme") == SCHEME]
    check("the drift assessment of the scheme is BREACHED (decline and QA flag rates beyond the pack's thresholds)",
          dr_rows and dr_rows[0].get("status") == "BREACHED"
          and {m["metric"] for m in dr_rows[0]["metrics"] if m["status"] == "BREACHED"} >= {"declineRate", "qaFlagRate"},
          dr_rows)

    print("== 10c. drift: the sweep raises one alert per breached metric, once ==")
    st, b = call("POST", "/decision/api/sweeps/auto-decision-drift/run-now", actor="system.auto-decision")
    check("a service principal cannot run the drift sweep now (403)", st == 403, (st, msg(b)[:200]))
    r1 = must(*call("POST", "/decision/api/sweeps/auto-decision-drift/run-now", actor="credit.head"), "drift sweep")
    keys1 = [k for k in ((r1.get("result") or {}).get("alertKeys") or []) if k.startswith(f"drift:{CODE}@") and f":{SCHEME}:" in k]
    check("the alert keys carry the pack version", all(k.startswith(f"drift:{CODE}@{pack_b['version']}:") for k in keys1), keys1)
    check("the sweep raised the scheme's declineRate and qaFlagRate alerts",
          r1.get("outcome") == "RAN" and any(":declineRate:" in k for k in keys1) and any(":qaFlagRate:" in k for k in keys1),
          r1)
    r2 = must(*call("POST", "/decision/api/sweeps/auto-decision-drift/run-now", actor="credit.head"), "drift sweep again")
    keys2 = [k for k in ((r2.get("result") or {}).get("alertKeys") or []) if k.startswith(f"drift:{CODE}@") and f":{SCHEME}:" in k]
    check("a second run raises nothing new for the scheme (idempotent)", r2.get("outcome") == "RAN" and keys2 == [], r2)
    mon2 = must(*call("GET", f"/decision/api/auto-decision/monitoring?scheme={SCHEME}"), "monitoring after sweep")
    al = [a for a in mon2.get("alerts") or [] if a.get("packCode") == CODE]
    check("the alerts are listed once each", len(al) == len(keys1) and {a.get("dedupeKey") for a in al} == set(keys1), al)
    trail = H.audit("decision", "AutoDecisionPolicy", CODE)
    check("one AUTO_DECISION_DRIFT_ALERT audit event per alert, SYSTEM",
          sum(1 for e in trail if e.get("eventType") == "AUTO_DECISION_DRIFT_ALERT" and e.get("actorType") == "SYSTEM")
          == len(keys1), [(e.get("eventType"), e.get("actorType")) for e in trail])
    nts = wait_for(lambda: notices("AUTO_DECISION_DRIFT", CODE))
    check("one AUTO_DECISION_DRIFT notice per alert", len(nts) == len(keys1), nts)
    check("the baseline's figures and decision of record are byte-identical after monitoring and drift",
          H.figures_of_record(ref_a) == figures_a)

    print("== 10d. SHADOW: a would-be REFER the kill switch produced is counted apart, not as the policy's ==")
    activate(policy(mode="SHADOW"), "shadow")
    ref_h = deal("H5Shadow")
    is_human_route("SHADOW", route(ref_h, "SHADOW"))
    sh_h = shadows(ref_h)
    check("SHADOW: one would-be AUTO_DECLINE recorded beside the human route",
          len(sh_h) == 1 and sh_h[0].get("wouldBeOutcome") == "AUTO_DECLINE", sh_h)
    sp = must(*call("POST", f"{CTRL}/suspend", {"scope": "PACK", "packCode": CODE,
                                               "reason": "H.5 e2e: the shadow pack is under review"}, actor="cro"),
              "suspend the pack")
    pulled.append(sp["recordKey"])
    ref_i = deal("H5ShadowSusp")
    is_human_route("SHADOW, pack suspended", route(ref_i, "SHADOW, pack suspended"))
    sh_i = shadows(ref_i)
    check("SHADOW, pack suspended: the would-be outcome is a REFER the switch produced (SUSPENDED:)",
          len(sh_i) == 1 and by_register(sh_i[0], "wouldBeOutcome"), sh_i)
    rq4 = must(*call("POST", f"{CTRL}/resume-requests", {"recordKey": sp["recordKey"],
                                                        "reason": "H.5 e2e: the shadow review is done"}, actor="cro"),
               "request resume pack")
    must(*call("POST", f"{CTRL}/resume-requests/{rq4['id']}/approve", {"comment": "H.5 e2e: resumed"},
               actor="credit.head"), "approve resume pack")
    sh_all = sh_h + sh_i
    sh_pol = [x for x in sh_all if not by_register(x, "wouldBeOutcome")]
    want_by = {}
    for x in sh_pol:
        want_by[x["wouldBeOutcome"]] = want_by.get(x["wouldBeOutcome"], 0) + 1
    nwd = want_by.get("AUTO_DECLINE", 0)
    mon3 = must(*call("GET", f"/decision/api/auto-decision/monitoring?scheme={SCHEME}"), "monitoring shadow")
    sb = mon3.get("shadow") or {}
    check(f"the shadow volume is the {len(sh_pol)} record(s) the policy decided (the switch's would-be REFER left out)",
          sb.get("volume") == len(sh_pol) and sb.get("wouldBe") == want_by, {k: sb.get(k) for k in ("volume", "wouldBe")})
    wd = sb.get("wouldDeclineRate") or {}
    check(f"the would-decline rate is {nwd} of {len(sh_pol)}, the switch's REFER not in its denominator",
          wd.get("status") == "STATED" and wd.get("numerator") == nwd and wd.get("denominator") == len(sh_pol), wd)
    srb = sb.get("referredByRegister") or {}
    check("the switch's would-be REFER is counted apart as SUSPENDED, with a basis",
          srb.get("count") == len(sh_all) - len(sh_pol) == 1 and (srb.get("byRegister") or {}).get("SUSPENDED") == 1
          and srb.get("basis"), srb)


def main():
    H.main_with("e2e_auto_decision_monitoring", run)


if __name__ == "__main__":
    main()
