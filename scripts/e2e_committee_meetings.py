#!/usr/bin/env python3
"""
Week U2 lane f: committee meetings — e2e.

A committee meeting is a RECORD: a secretary opens it and names a chair, builds its agenda from committee-mode credit
decisions, records attendance against each item's ROUTED quorum, opens and closes the session, drafts the minutes
deterministically (rule committee-minutes/1) from the votes the workflow engine recorded, and the chair (never the
secretary) confirms them into the DMS. Nothing here casts, counts or moves a vote, a quorum or a decision: the engine
gate, /votes, the decision rows and every figure of record are byte-identical around every meeting act.

Part A runs through the gateway (HELIX_GATEWAY, default :8080) on its own deals. Every meeting's label is the routed
decision's own committeeLabel, its date is unique to the run, every agenda build names its own references, and
`finally` cancels or adjourns every meeting it opened (and restores the policy it changed).

Part A also reaches every state the minutes and the agenda document (U2 round 2): the eligible count by the routed
authority's rank (F1) and a case-variant name resolved to its directory record (F7); one sitting per committee per
date (only a cancellation frees it) and an empty references list (F11); a withdrawn application, a workflow no longer
ACTIVE and a withdrawn workflow already on the agenda (F5); a superseded item on the view and in the minutes (F4); the
round of record after a send-back, every vote of another round listed apart and flagged (F2: NO_CURRENT_ROUND,
VOTES_IN_OTHER_ROUNDS, NOT_IN_RECORDED_ROUND, GATE_ROUND_DIFFERS, ROUND_ENTERED_AFTER_SESSION_OPENED); ITEM_NOT_ON_AGENDA;
and the secretary / chair reassignment door with its refusals (M1).

Part P (policy-read refusals) boots a PRIVATE config-service over a sqlite3 backup of the live config store and a
PRIVATE decision-service over a FRESH data directory, on OS-assigned ports (its config URL on the private config,
every other *_SERVICE_URL on the shared stack), and plants each case by SQL in the private stores only:
COMMITTEE_MEETING_POLICY_NOT_STATED / _NOT_GLOBAL / _INVALID, NO_ENGINE_GATE, NO_COMMITTEE_LABEL, APPLICATION_NOT_FOUND,
GATE_NOT_READABLE, CHANGED_DURING_BUILD (a decision planted inside the build's test-only pause, which only this private
boot sets), PERSON_AMBIGUOUS (a case-variant directory record planted in the private config store), an item whose votes cannot be read (4xx: NOT_STATED in the minutes), an item pinned to an authority off
the ladder (its eligible count NOT_STATED on the view and in the minutes, F1), MINUTES_NOT_PRINTABLE and
MINUTES_INTEGRITY on a hand-altered stored version, the draft and the confirm aborted 502 with nothing written when the
workflow engine fails (a reboot of the private decision-service on a stub engine answering 503 after 2 s, whose delay
also spends the meeting view's 1 s gate-read budget: every later item NOT_STATED "gate read skipped", F6), the agenda
build's 1 s read budget spent on one slow gate read (the next candidate LEFT_OUT NOT_READ_IN_TIME, never read, nothing
written; a rebuild reads it — Round 3), and config unreachable (502). Part S boots its own private decision-service on a
fresh store with a 6 s minutes read budget behind a proxy that holds each workflow answer: at 2 s the draft reads each
item's gate and gate history exactly once, side by side (well under half the serial time); at 10 s it is 503
MINUTES_READS_TIMED_OUT at the budget, still one minutes version.
"""
import datetime
import hashlib
import http.server
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
call, check, must, canon, msg = K.call, K.check, K.must, K.canon, K.msg
SEC, CHAIR, MEMBER, OTHER = "credit.officer", "cro", "credit.head", "credit.committee"
EICAR = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
MT = "/decision/api/committee-meetings"
OPENED = []
POLICY_TOUCHED = [False]
BASE_DAY = datetime.date(2100, 1, 1) + datetime.timedelta(days=int(time.time()) % 30000)
_day = [0]


def next_date():
    _day[0] += 1
    return (BASE_DAY + datetime.timedelta(days=_day[0])).isoformat()


def code(st, b, status, token):
    return st == status and token in msg(b)


def open_meeting(label, chair=CHAIR, actor=SEC, date=None):
    st, b = call("POST", MT, {"committeeLabel": label, "meetingDate": date or next_date(), "chair": chair}, actor=actor)
    if st == 200 and isinstance(b, dict):
        OPENED.append(b["id"])
    return st, b


def build(mid, refs, actor=SEC):
    return call("POST", f"{MT}/{mid}/agenda/build", {"references": refs}, actor=actor)


def answers_by_ref(b):
    out = {}
    for a in (b or {}).get("answers", []):
        out.setdefault(a["applicationReference"], []).append(a)
    return out


def attend(mid, who, status, actor=SEC):
    return call("PUT", f"{MT}/{mid}/attendance", {"attendee": who, "capacity": "Member", "status": status}, actor=actor)


def vote(ref, actor, rationale, outcome="APPROVE", authority="CREDIT_COMMITTEE"):
    return call("POST", f"/decision/api/decisions/{ref}/decide",
                {"outcome": outcome, "role": authority, "rationale": rationale, "conditions": []}, actor=actor)


def item_section(html, ref):
    """The minutes' section of one agenda item: from its heading to the next h2 heading that is not inside it."""
    i = html.find(f": {ref} (decision #")
    if i < 0:
        return ""
    start = html.rfind("<h2>Item ", 0, i)
    nxt = [j for j in (html.find("<h2>Item ", i), html.find("<h2>Removed from the agenda", i)) if j >= 0]
    return html[start:min(nxt) if nxt else len(html)]


def reassign(mid, role, to, reason="e2e: the role holder is away", actor="rm.head"):
    body = {"role": role, "to": to}
    if reason is not None:
        body["reason"] = reason
    return call("POST", f"{MT}/{mid}/reassign", body, actor=actor)


def frozen(refs):
    """The governance state a meeting act must never move: figures of record, decision rows, /votes and the gate."""
    out = {}
    for ref in refs:
        f = K.figures_of_record(ref)
        _, f["votes"] = call("GET", f"/decision/api/decisions/{ref}/votes")
        _, g = call("GET", f"/workflow/api/workflow/instances/{ref}/approval-gates/APPROVAL")
        if isinstance(g, dict):
            g = {k: v for k, v in g.items() if k not in ("slaDueAt", "slaBreached")}
        f["gate"] = g
        f["exposure"] = _stable(*call("GET", f"/portfolio/api/portfolio/exposures/{K.q(ref)}"))
        f["ecl"] = _stable(*call("GET", f"/portfolio/api/portfolio/exposures/{K.q(ref)}/ecl/latest"))
        if f["exposure"][0] != 200 or f["ecl"][0] != 200:
            raise RuntimeError(f"frozen({ref}): the exposure / ECL read is not 200 ({f['exposure'][0]} / {f['ecl'][0]}),"
                               " so the snapshot would compare two error answers")
        out[ref] = canon(f)
    return out


def _stable(st, b):
    """A read's answer without the error body's clock (a 404 carries its own timestamp)."""
    if isinstance(b, dict) and st >= 400:
        b = {k: v for k, v in b.items() if k != "timestamp"}
    return [st, b]


def policy_submit(payload, actor="config.admin"):
    return call("POST", "/config/api/masters/COMMITTEE_MEETING_POLICY",
                {"recordKey": "DEFAULT", "jurisdiction": None, "payload": payload}, actor=actor)


def policy_set(payload):
    st, rec = policy_submit(payload)
    rec = must(st, rec, "submit COMMITTEE_MEETING_POLICY")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         "approve COMMITTEE_MEETING_POLICY")


def policy_now():
    st, b = call("GET", "/config/api/masters/COMMITTEE_MEETING_POLICY/DEFAULT")
    return b.get("payload") if st == 200 and isinstance(b, dict) else None


def deal(tag, amount, route=True):
    cp = K.make_cp(tag, "rm.user")
    ref = K.make_deal(cp, amount=amount)
    # The figures of record every meeting act must leave byte-identical: the limit tree, the booked exposure, its ECL.
    must(*call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops"), f"limit tree {ref}")
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops"),
         f"book the exposure {ref}")
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{ref}/ecl", actor="credit.ops"), f"ECL {ref}")
    d = None
    if route:
        d = must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), f"route {ref}")
    return ref, d


# ====================================================================================================== Part A

def part_a():
    print("== A0. the policy master: the seeded payload passes the gate; a closed schema refuses the rest ==")
    seeded = policy_now()
    check("A0 the shipped COMMITTEE_MEETING_POLICY/DEFAULT is ACTIVE: cap 25, narrative OFF, illustrative",
          seeded == {"maxAgendaItems": 25, "narrative": {"enabled": False}, "illustrative": True}, seeded)
    st, rec = policy_submit(seeded or {"maxAgendaItems": 25, "narrative": {"enabled": False}, "illustrative": True})
    check("A0 the seeded payload re-submitted through the API passes the gate", st == 200, (st, rec))
    if st == 200 and isinstance(rec, dict):
        call("POST", f"/config/api/masters/records/{rec['id']}/reject", {"comment": "e2e: gate probe only"},
             actor="config.checker")
    for label, bad, token in (
            ("an extra key", {"maxAgendaItems": 25, "narrative": {"enabled": False}, "quorum": 3}, "'quorum'"),
            ("a cap out of range", {"maxAgendaItems": 0, "narrative": {"enabled": False}}, "maxAgendaItems"),
            ("a non-integer cap", {"maxAgendaItems": 2.5, "narrative": {"enabled": False}}, "maxAgendaItems"),
            ("a non-boolean switch", {"maxAgendaItems": 25, "narrative": {"enabled": "yes"}}, "narrative.enabled"),
            ("an extra narrative key", {"maxAgendaItems": 25, "narrative": {"enabled": False, "model": "x"}},
             "narrative.model")):
        st, b = policy_submit(bad)
        check(f"A0 {label} is 400 naming {token}", st == 400 and token in msg(b), (st, b))
    st, b = call("POST", "/config/api/masters/COMMITTEE_MEETING_POLICY",
                 {"recordKey": "OTHER", "jurisdiction": None, "payload": seeded}, actor="config.admin")
    check("A0 a key other than DEFAULT is 400", st == 400 and "DEFAULT" in msg(b), (st, b))
    st, b = call("POST", "/config/api/masters/COMMITTEE_MEETING_POLICY",
                 {"recordKey": "DEFAULT", "jurisdiction": "IN-RBI", "payload": seeded}, actor="config.admin")
    check("A0 a record for a jurisdiction is 400 naming one global record (MasterDataService.requireGlobal)",
          st == 400 and "one global record" in msg(b), (st, b))
    check("A0 ... and the refused submit left the policy as it was", policy_now() == seeded, policy_now())

    print("== A1. deals: committee (x7), below committee, the board tier, a re-route, an unrouted deal ==")
    d1, r1 = deal("CmMain", 300_000_000)
    label = r1["committeeLabel"]
    check("A1 a 300M deal routes to a committee with a label and an engine gate",
          r1.get("committeeMode") and label and r1.get("approvalGateStageKey") == "APPROVAL"
          and r1.get("quorumRequired") == 2, r1)
    d2, r2 = deal("CmSmall", 30_000_000)
    check("A1 a 30M deal routes below committee", r2.get("committeeMode") is False, r2)
    d3, r3 = deal("CmBoard", 1_500_000_000)
    check("A1 a 1.5B deal routes to the other committee tier (a different label)",
          r3.get("committeeMode") and r3.get("committeeLabel") and r3["committeeLabel"] != label, r3)
    d4, r4a = deal("CmReroute", 300_000_000)
    r4b = must(*call("POST", f"/decision/api/decisions/{d4}/route", actor="credit.ops"), f"re-route {d4}")
    d5, _ = deal("CmOther", 300_000_000)
    d6, _ = deal("CmCapA", 300_000_000)
    d7, _ = deal("CmCapB", 300_000_000)
    d8, _ = deal("CmCapC", 300_000_000)
    d9, _ = deal("CmMoved", 300_000_000)
    d10, _ = deal("CmEicar", 300_000_000)
    dU, _ = deal("CmUnrouted", 300_000_000, route=False)
    refs = [d1, d2, d3, d4, d5, d6, d7, d8, d9, d10]
    before_all = frozen(refs)

    print("== A2. open: every refusal by its code ==")
    st, b = call("POST", MT, {"committeeLabel": label, "meetingDate": next_date(), "chair": CHAIR}, actor=None)
    check("A2 no X-Actor is 400", st == 400 and "X-Actor" in msg(b), (st, b))
    st, b = open_meeting("  ", actor=SEC)
    check("A2 a blank label is 400", st == 400 and "committeeLabel" in msg(b), (st, b))
    st, b = call("POST", MT, {"committeeLabel": label, "meetingDate": "2031-13-45", "chair": CHAIR}, actor=SEC)
    check("A2 an unparseable date is 400", st == 400 and "meetingDate" in msg(b), (st, b))
    st, b = open_meeting(label, actor="powerbi.reader")
    check("A2 a read-only SERVICE principal as secretary is 403 READ_ONLY_PRINCIPAL (refused before the door)",
          st == 403 and "READ_ONLY_PRINCIPAL" in msg(b), (st, b))
    st, b = open_meeting(label, actor="system.decision-service")
    check("A2 a system.* secretary is 403 by the person gate (it resolves as a non-person principal)",
          st == 403 and "resolves as a" in msg(b) and "named person" in msg(b), (st, b))
    st, b = open_meeting(label, actor="compliance.officer")
    check("A2 a secretary without WORKFLOW_ADVANCE is 403 naming workflow-advance",
          st == 403 and "workflow-advance" in msg(b), (st, b))
    st, b = call("POST", MT, {"committeeLabel": label, "meetingDate": next_date(), "chair": " "}, actor=SEC)
    check("A2 a blank chair is 400", st == 400 and "chair" in msg(b), (st, b))
    st, b = open_meeting(label, chair="CREDIT.Officer ", actor=SEC)
    check("A2 a secretary naming themself chair (a case variant) is 403 for segregation of duties, not for a role",
          st == 403 and "segregation of duties" in msg(b), (st, b))
    st, b = open_meeting(label, chair="powerbi.reader")
    check("A2 a chair that is not a person is 403", st == 403 and "SERVICE" in msg(b), (st, b))
    st, b = open_meeting(label, chair="rm.user")
    check("A2 a chair holding no COMMITTEE_VOTE role is 403", st == 403 and "no role permitted to vote" in msg(b), (st, b))
    st, b = open_meeting(label, chair="nobody.cm-e2e.absent")
    check("A2 a chair the directory does not hold is 403 (holds no role), never stored",
          st == 403 and "no role permitted to vote" in msg(b) and "no such person" in msg(b), (st, b))
    st, mcv = open_meeting(label, chair="CRO")
    check("A2 F7: a chair typed in another case is stored as the directory's record ('CRO' is 'cro')",
          st == 200 and mcv.get("chair") == CHAIR, (st, mcv))
    if st == 200:
        call("POST", f"{MT}/{mcv['id']}/cancel", {"reason": "e2e: case-variant chair probe"}, actor=SEC)

    date1 = next_date()
    st, m1 = open_meeting(label, date=date1)
    must(st, m1, "open M1")
    mid = m1["id"]
    check("A2 the meeting opens SCHEDULED, pinning the policy record, version and cap",
          m1["status"] == "SCHEDULED" and m1["secretary"] == SEC and m1["chair"] == CHAIR
          and m1["maxAgendaItems"] == 25 and m1["policyRecordId"] and m1["policyVersion"], m1)
    st, b = open_meeting(label.lower() + "  ", date=date1)
    check("A2 a second meeting of the same normalised label and date is 409 MEETING_ALREADY_OPEN",
          code(st, b, 409, "MEETING_ALREADY_OPEN"), (st, b))
    # Two parallel opens: exactly one wins.
    pdate, res = next_date(), []
    ths = [threading.Thread(target=lambda: res.append(open_meeting(label, date=pdate))) for _ in range(2)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    sts = sorted(r[0] for r in res)
    check("A2 two parallel opens: one 200, the other 409 MEETING_ALREADY_OPEN",
          sts == [200, 409] and any(code(s, b, 409, "MEETING_ALREADY_OPEN") for s, b in res), res)
    for s, b in res:
        if s == 200:
            call("POST", f"{MT}/{b['id']}/cancel", {"reason": "e2e parallel probe"}, actor=SEC)

    print("== A3. the cap: a meeting opened under a policy with maxAgendaItems 2 pins it ==")
    original = policy_now()
    POLICY_TOUCHED[0] = original
    policy_set({"maxAgendaItems": 2, "narrative": {"enabled": False}, "illustrative": True})
    st, mcap = open_meeting(label)
    policy_set(original)
    POLICY_TOUCHED[0] = False
    must(st, mcap, "open the capped meeting")
    check("A3 the capped meeting pinned maxAgendaItems 2", mcap["maxAgendaItems"] == 2, mcap)
    check("A3 the policy is restored (maker-checker) once the meeting is open", policy_now() == original, policy_now())
    st, b = build(mcap["id"], [d6, d7, d8])
    a = answers_by_ref(b)
    check("A3 oldest first, up to the pinned cap: two ADDED, the third CAP_REACHED",
          st == 200 and a.get(d6, [{}])[0].get("outcome") == "ADDED" and a.get(d7, [{}])[0].get("outcome") == "ADDED"
          and a.get(d8, [{}])[0].get("reason") == "CAP_REACHED", b)
    st, b = build(mcap["id"], [d6, d7, d8])
    a = answers_by_ref(b)
    check("A3 a rebuild is idempotent (ALREADY_ON_AGENDA, still CAP_REACHED, nothing added)",
          st == 200 and b.get("added") == 0 and a[d6][0]["outcome"] == "ALREADY_ON_AGENDA"
          and a[d8][0]["reason"] == "CAP_REACHED", b)
    st, b = call("POST", f"{MT}/{mcap['id']}/cancel", {}, actor=SEC)
    check("A3 a cancel without a reason is 400", st == 400 and "reason" in msg(b), (st, b))
    st, b = call("POST", f"{MT}/{mcap['id']}/cancel", {"reason": "e2e: cap probe done"}, actor=CHAIR)
    check("A3 a cancel by someone other than the secretary is 403", st == 403, (st, b))
    st, b = call("POST", f"{MT}/{mcap['id']}/cancel", {"reason": "e2e: cap probe done"}, actor=SEC)
    check("A3 the secretary cancels a SCHEDULED meeting with a reason", st == 200 and b["status"] == "CANCELLED", (st, b))
    st, again = open_meeting(label, date=mcap["meetingDate"])
    check("A3 F11a: a cancellation frees the date: the committee opens again on it", st == 200, (st, again))
    if st == 200:
        call("POST", f"{MT}/{again['id']}/cancel", {"reason": "e2e: freed-date probe"}, actor=SEC)

    print("== A4. the agenda: exact membership and reasons ==")
    st, mo = open_meeting(label)
    must(st, mo, "open the other meeting")
    must(*build(mo["id"], [d5]), "agenda of the other meeting")
    st, b = build(mid, [d1, d2, d3, d4, d5, dU, d9], actor=CHAIR)
    check("A4 an agenda build by someone other than the secretary is 403", st == 403, (st, b))
    st, b = build(mid, [])
    check("A4 F11b: an empty references list is 400 (never a build that built nothing)",
          st == 400 and "references is empty" in msg(b), (st, b))
    st, b = build(mid, ["  "])
    check("A4 ... and a list of blanks is the same 400", st == 400 and "references is empty" in msg(b), (st, b))
    st, b = build(mid, [d1, d2, d3, d4, d5, dU, d9])
    a = answers_by_ref(b)
    check("A4 the main deal and the moved-minutes deal are ADDED",
          a.get(d1, [{}])[0].get("outcome") == "ADDED" and a.get(d9, [{}])[0].get("outcome") == "ADDED", b)
    check("A4 a deal routed below committee is NOT_COMMITTEE_MODE", a.get(d2, [{}])[0].get("reason") == "NOT_COMMITTEE_MODE", a.get(d2))
    check("A4 a deal routed to the other committee tier is OTHER_COMMITTEE", a.get(d3, [{}])[0].get("reason") == "OTHER_COMMITTEE", a.get(d3))
    rr = {x["decisionId"]: x for x in a.get(d4, [])}
    check("A4 a re-routed deal: its earlier row SUPERSEDED, its live row ADDED",
          rr.get(r4a["id"], {}).get("reason") == "SUPERSEDED" and rr.get(r4b["id"], {}).get("outcome") == "ADDED", a.get(d4))
    check("A4 a deal on another open meeting is ON_ANOTHER_OPEN_MEETING",
          a.get(d5, [{}])[0].get("reason") == "ON_ANOTHER_OPEN_MEETING", a.get(d5))
    check("A4 an undecided reference with no pending row is NOT_PENDING", a.get(dU, [{}])[0].get("reason") == "NOT_PENDING", a.get(dU))
    st, v = call("GET", f"{MT}/{mid}")
    on = sorted(i["applicationReference"] for i in v["items"] if i["status"] == "ON_AGENDA")
    check("A4 the agenda holds exactly the three it added", on == sorted([d1, d4, d9]), on)
    # The other meeting adjourns: it stops holding its decision.
    must(*call("POST", f"{MT}/{mo['id']}/start", actor=SEC), "start the other meeting")
    must(*call("POST", f"{MT}/{mo['id']}/end", actor=SEC), "adjourn the other meeting")
    st, b = open_meeting(label, date=mo["meetingDate"])
    check("A4 F11a: an ADJOURNED meeting still holds its date: 409 MEETING_ALREADY_OPEN naming it",
          code(st, b, 409, "MEETING_ALREADY_OPEN") and "ADJOURNED" in msg(b) and "once per date" in msg(b), (st, b))
    st, b = build(mid, [d5])
    check("A4 once that meeting is ADJOURNED the decision is released and ADDED here",
          answers_by_ref(b).get(d5, [{}])[0].get("outcome") == "ADDED", b)
    st, v = call("GET", f"{MT}/{mid}")
    item5 = next(i for i in v["items"] if i["applicationReference"] == d5)
    item4 = next(i for i in v["items"] if i["applicationReference"] == d4)
    st, b = call("POST", f"{MT}/{mid}/agenda/{item5['id']}/remove", {}, actor=SEC)
    check("A4 a removal without a reason is 400", st == 400 and "reason" in msg(b), (st, b))
    for it in (item5, item4):
        st, b = call("POST", f"{MT}/{mid}/agenda/{it['id']}/remove", {"reason": "e2e: not for this sitting"}, actor=SEC)
        check(f"A4 the secretary removes {it['applicationReference']} before the session, with a reason",
              st == 200 and any(i["id"] == it["id"] and i["status"] == "REMOVED" for i in b["items"]), (st, b))
    st, b = build(mid, [d5])
    check("A4 a removed item is not added back (REMOVED_FROM_AGENDA)",
          answers_by_ref(b).get(d5, [{}])[0].get("reason") == "REMOVED_FROM_AGENDA", b)
    st, b = call("POST", f"{MT}/{mid}/agenda/{item5['id']}/remove", {"reason": "e2e: again"}, actor=SEC)
    check("A4 removing an item already removed is 409 ITEM_NOT_ON_AGENDA", code(st, b, 409, "ITEM_NOT_ON_AGENDA"), (st, b))
    st, b = call("POST", f"{MT}/{mid}/agenda/999999999/remove", {"reason": "e2e: none"}, actor=SEC)
    check("A4 removing an item the meeting does not hold is 404", st == 404, (st, b))

    print("== A5. attendance against the routed quorum; nothing moves ==")
    before = frozen([d1, d9])
    # A vote BEFORE the session, by a member who will send apologies.
    must(*vote(d1, OTHER, "Supports the facility; cash flows cover the debt."), "a vote before the session")
    before = frozen([d1, d9])
    st, b = attend(mid, CHAIR, "PRESENT", actor=CHAIR)
    check("A5 attendance recorded by someone other than the secretary is 403", st == 403, (st, b))
    st, b = attend(mid, " ", "PRESENT")
    check("A5 a blank attendee is 400", st == 400 and "attendee" in msg(b), (st, b))
    st, b = attend(mid, "powerbi.reader", "PRESENT")
    check("A5 an attendee that is not a person is 403", st == 403 and "SERVICE" in msg(b), (st, b))
    st, b = attend(mid, CHAIR, "MAYBE")
    check("A5 an unknown attendance status is 400", st == 400 and "PRESENT" in msg(b), (st, b))
    must(*attend(mid, CHAIR, "PRESENT"), "the chair present")
    must(*attend(mid, OTHER, "APOLOGIES"), "a member's apologies")
    st, v = call("GET", f"{MT}/{mid}")
    it1 = next(i for i in v["items"] if i["applicationReference"] == d1)
    check("A5 one eligible member present: BELOW_QUORUM against the routed quorum 2",
          it1["eligiblePresent"] == 1 and it1["quorumStatement"] == "BELOW_QUORUM" and it1["quorumAgainst"] == 2
          and it1["gate"]["state"] == "READ", it1)
    check("A5 ... and the gate, /votes, the decision rows and the figures are byte-identical", frozen([d1, d9]) == before)
    check("A5 non-vacuity: the item is routed to CREDIT_COMMITTEE (rank 3), the rank the eligible count is held to",
          it1["requiredAuthority"] == "CREDIT_COMMITTEE", it1)
    # F1: a COMMITTEE_VOTE role is not enough; the person must also rank at the routed authority or above, as decide
    # requires. credit.head (CREDIT_HEAD, off the ladder) and rm.head (RM_HEAD, rank 1) hold COMMITTEE_VOTE roles but
    # could cast no vote on this item, so they are never counted.
    must(*attend(mid, MEMBER, "PRESENT"), "credit.head present")
    must(*attend(mid, "rm.head", "PRESENT"), "rm.head present")
    st, v = call("GET", f"{MT}/{mid}")
    it1 = next(i for i in v["items"] if i["applicationReference"] == d1)
    check("A5 F1: members holding a COMMITTEE_VOTE role BELOW the routed authority are not counted: still BELOW_QUORUM",
          it1["eligiblePresent"] == 1 and it1["eligiblePresentNames"] == [CHAIR]
          and it1["quorumStatement"] == "BELOW_QUORUM", it1)
    must(*attend(mid, "demo.user", "PRESENT"), "a member holding CREDIT_COMMITTEE present")
    must(*attend(mid, "analyst.user", "ABSENT"), "an absent member")
    # The secretary (credit.officer holds CREDIT_OFFICER, a COMMITTEE_VOTE role) and the router (credit.ops, the gate's
    # excludedActor) recorded PRESENT must still not count as eligible.
    must(*attend(mid, SEC, "PRESENT"), "the secretary present")
    must(*attend(mid, "credit.ops", "PRESENT"), "the router present")
    st, v = call("GET", f"{MT}/{mid}")
    it1 = next(i for i in v["items"] if i["applicationReference"] == d1)
    check("A5 two eligible members present (rank-qualified; the secretary and the router excluded): QUORUM_PRESENT",
          it1["eligiblePresent"] == 2 and it1["quorumStatement"] == "QUORUM_PRESENT"
          and sorted(it1["eligiblePresentNames"]) == sorted([CHAIR, "demo.user"])
          and MEMBER not in it1["eligiblePresentNames"] and "rm.head" not in it1["eligiblePresentNames"]
          and SEC not in it1["eligiblePresentNames"] and "credit.ops" not in it1["eligiblePresentNames"], it1)
    check("A5 ... the router is the gate's excluded actor", it1["gate"].get("excludedActor") == "credit.ops", it1["gate"])
    check("A5 ... and still nothing moved", frozen([d1, d9]) == before)
    att = {a["attendee"]: a for a in v["attendance"]}
    check("A5 the roles at record are kept with the attendance",
          "CRO" in (att.get(CHAIR, {}).get("rolesAtRecord") or []), att)
    # F7: a name typed in another case is the directory's record, its roles read under that key (never stored with []).
    st, b = attend(mid, "CRO", "PRESENT")
    rows = [a for a in (b or {}).get("attendance", []) if a["attendee"].lower() == CHAIR] if st == 200 else []
    check("A5 F7: 'CRO' is recorded as the record 'cro' (one row, the roles at record kept, still counted)",
          st == 200 and len(rows) == 1 and rows[0]["attendee"] == CHAIR and "CRO" in (rows[0].get("rolesAtRecord") or [])
          and next(i for i in b["items"] if i["applicationReference"] == d1)["eligiblePresent"] == 2, (st, rows))
    st, b = attend(mid, "nobody.cm-e2e.absent", "PRESENT")
    check("A5 F7: a name the directory does not hold is 400 PERSON_NOT_IN_DIRECTORY, nothing recorded",
          code(st, b, 400, "PERSON_NOT_IN_DIRECTORY"), (st, b))
    _, v = call("GET", f"{MT}/{mid}")
    check("A5 ... no attendance row was written for it",
          all("nobody" not in a["attendee"] for a in v["attendance"]), v["attendance"])
    st, b = call("POST", f"{MT}/{mid}/minutes/1/confirm", actor=MEMBER)
    check("A5 a confirm by a person who is not the chair is 403", st == 403 and "chair" in msg(b), (st, b))

    print("== A6. the session; votes in it; the deterministic minutes ==")
    st, b = call("POST", f"{MT}/{mid}/end", actor=SEC)
    check("A6 a SCHEDULED meeting cannot be adjourned (409)", st == 409 and "MEETING_STATUS" in msg(b), (st, b))
    must(*call("POST", f"{MT}/{mid}/start", actor=SEC), "start the session")
    st, b = call("POST", f"{MT}/{mid}/agenda/{item5['id']}/remove", {"reason": "late"}, actor=SEC)
    check("A6 an item is not removed once IN_SESSION (409)", st == 409, (st, b))
    st, b = call("POST", f"{MT}/{mid}/cancel", {"reason": "late"}, actor=SEC)
    check("A6 an IN_SESSION meeting cannot be cancelled (409)", st == 409, (st, b))
    hostile = "Approve <script>alert('x')</script> & \"quoted\" terms"
    time.sleep(0.05)
    must(*vote(d1, CHAIR, hostile), "the chair's vote in session")
    st, h = call("GET", f"/decision/api/decisions/{d1}/history")
    check("A6 the two votes decided the deal (by the engine's quorum, not the meeting)",
          isinstance(h, list) and h[0]["status"] == "DECIDED", h[:1] if isinstance(h, list) else h)
    st, b = call("POST", f"{MT}/{mid}/minutes/draft", actor=SEC)
    check("A6 the minutes are not drafted before the meeting adjourns (409)", st == 409, (st, b))
    must(*call("POST", f"{MT}/{mid}/end", actor=SEC), "adjourn")
    st, b = attend(mid, "demo.user", "PRESENT")
    check("A6 attendance is not recorded once ADJOURNED (409)", st == 409, (st, b))
    st, b = call("POST", f"{MT}/{mid}/minutes/draft", actor=CHAIR)
    check("A6 the minutes are drafted by the secretary only (403 for the chair)", st == 403, (st, b))
    before = frozen([d1, d9])
    st, v1 = call("POST", f"{MT}/{mid}/minutes/draft", actor=SEC)
    st2, v2 = call("POST", f"{MT}/{mid}/minutes/draft", actor=SEC)
    check("A6 two drafts of the same inputs: versions 1 and 2, the same sha256 and fingerprint",
          st == 200 and st2 == 200 and v1["version"] == 1 and v2["version"] == 2 and v1["sha256"] == v2["sha256"]
          and v1["inputsFingerprint"] == v2["inputsFingerprint"] and v1["html"] == v2["html"], (st, st2))
    html = v1.get("html", "")
    check("A6 the sha256 is the sha256 of the stored html", hashlib.sha256(html.encode()).hexdigest() == v1["sha256"])
    check("A6 the FIRST head element is a static CSP with no script",
          re.match(r"<!DOCTYPE html>\n<html lang=\"en\"><head><meta http-equiv=\"Content-Security-Policy\" "
                   r"content=\"default-src 'none'; style-src 'unsafe-inline'\"/>", html) is not None
          and "<script" not in html and "script-src" not in html, html[:200])
    check("A6 a <script> / quote rationale is escaped",
          "&lt;script&gt;alert(&#39;x&#39;)&lt;/script&gt; &amp; &quot;quoted&quot;" in html, html[-2000:])
    st, votes = call("GET", f"/decision/api/decisions/{d1}/votes")
    check("A6 every vote of /votes is in the minutes (the vote rows count equals /votes)",
          isinstance(votes, list) and len(votes) == 2 and html.count("<td>ENGINE</td>") == len(votes)
          and all(v["voter"] in html for v in votes), (len(votes), html.count("<td>ENGINE</td>")))
    m = re.search(r"<td>" + re.escape(OTHER) + r"</td><td>[^<]*</td><td>APPROVE</td>(.*?)</tr>", html)
    check("A6 the vote before the session by a member who sent apologies is FLAGGED, never filtered "
          "(VOTER_NOT_RECORDED_PRESENT, CAST_OUTSIDE_SESSION)",
          m is not None and "VOTER_NOT_RECORDED_PRESENT" in m.group(1) and "CAST_OUTSIDE_SESSION" in m.group(1),
          m.group(0) if m else html[-1500:])
    m = re.search(r"<td>" + re.escape(CHAIR) + r"</td><td>[^<]*</td><td>APPROVE</td>(.*?)</tr>", html)
    check("A6 the chair's in-session vote carries no flag", m is not None and "FLAG" not in m.group(1).upper()
          and m.group(1).rstrip().endswith("<td></td>"), m.group(0) if m else "")
    check("A6 the minutes name the removed items with their reason", "Removed from the agenda" in html
          and d5 in html and "e2e: not for this sitting" in html)
    check("A6 drafting moved nothing", frozen([d1, d9]) == before)

    print("== A7. the chair's confirm ==")
    st, b = call("POST", f"{MT}/{mid}/minutes/2/confirm", actor=None)
    check("A7 no X-Actor is 400", st == 400, (st, b))
    st, b = call("POST", f"{MT}/{mid}/minutes/2/confirm", actor=SEC)
    check("A7 the secretary is 403 (checked first)", st == 403 and "secretary" in msg(b), (st, b))
    st, b = call("POST", f"{MT}/{mid}/minutes/2/confirm", actor=MEMBER)
    check("A7 a third person holding COMMITTEE_VOTE, recorded PRESENT, is 403 (only the chair confirms)",
          st == 403 and "chair" in msg(b), (st, b))
    st, b = call("POST", f"{MT}/{mid}/minutes/1/confirm", actor=CHAIR)
    check("A7 a version that is not the latest DRAFT is 409 MINUTES_NOT_LATEST_DRAFT",
          code(st, b, 409, "MINUTES_NOT_LATEST_DRAFT"), (st, b))
    # A vote after the draft: the minutes moved.
    must(*vote(d9, CHAIR, "Supports on the stated terms."), "a vote after the draft")
    st, b = call("POST", f"{MT}/{mid}/minutes/2/confirm", actor=CHAIR)
    check("A7 a vote after the draft: 409 MINUTES_MOVED, nothing confirmed", code(st, b, 409, "MINUTES_MOVED"), (st, b))
    st, v = call("GET", f"{MT}/{mid}")
    check("A7 ... the meeting is still ADJOURNED with no document", v["status"] == "ADJOURNED"
          and all(x["documentId"] is None for x in v["minutes"]), v["minutes"])
    st, v3 = call("POST", f"{MT}/{mid}/minutes/draft", actor=SEC)
    before = frozen([d1, d9])
    st, b = call("POST", f"{MT}/{mid}/minutes/3/confirm", actor=CHAIR)
    check("A7 the chair confirms the latest draft: MINUTES_CONFIRMED with a DMS document",
          st == 200 and b["status"] == "MINUTES_CONFIRMED" and b["minutes"][-1]["status"] == "CONFIRMED"
          and b["minutes"][-1]["documentId"], (st, b))
    check("A7 confirming moved nothing", frozen([d1, d9]) == before)
    doc_id = b["minutes"][-1]["documentId"] if st == 200 else None
    raw = None
    if doc_id:
        req = urllib.request.Request(f"{K.GW}/decision/api/documents/{doc_id}", headers={"X-Actor": CHAIR})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
        except Exception as e:  # noqa: BLE001
            raw = str(e).encode()
    check("A7 the DMS bytes' sha256 equals the recorded one", raw is not None
          and hashlib.sha256(raw).hexdigest() == v3["sha256"], (doc_id, v3.get("sha256")))
    trail = K.audit("decision", "CommitteeMeeting", mid)
    conf = [e for e in trail if e.get("eventType") == "COMMITTEE_MINUTES_CONFIRMED"]
    check("A7 the confirm is audited HUMAN with the rule, sha256 and document id",
          conf and conf[0].get("actorType") == "HUMAN" and conf[0].get("actor") == CHAIR
          and (conf[0].get("detail") or {}).get("sha256") == v3["sha256"], conf)
    st, b = call("POST", f"{MT}/{mid}/minutes/draft", actor=SEC)
    check("A7 a draft over confirmed minutes is 409 (corrections are not built)",
          code(st, b, 409, "MINUTES_ALREADY_CONFIRMED"), (st, b))

    print("== A8. print: a person's view of the stored version ==")
    st, b = call("GET", f"{MT}/{mid}/minutes/3/print", actor=None)
    check("A8 print without X-Actor is 400", st == 400, (st, b))
    st, b = call("GET", f"{MT}/{mid}/minutes/3/print", actor="powerbi.reader")
    check("A8 print by a SERVICE principal is 403 by the person gate", st == 403 and "resolves as a" in msg(b), (st, b))
    page = None
    req = urllib.request.Request(f"{K.GW}{MT}/{mid}/minutes/3/print", headers={"X-Actor": MEMBER})
    with urllib.request.urlopen(req, timeout=60) as r:
        page = r.read().decode()
    frag = html[html.index("<body>") + len("<body>"):html.rindex("</body>")]
    v3html = v3.get("html", "")
    frag3 = v3html[v3html.index("<body>") + len("<body>"):v3html.rindex("</body>")]
    check("A8 the print's first head element is its nonce CSP", re.search(
        r"<head><meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none';[^\"]*script-src 'nonce-", page)
          is not None, page[:300])
    check("A8 the print carries the version's stored body fragment exactly (never escaped twice, never re-rendered)",
          frag3 in page and "&amp;lt;script" not in page, len(frag))
    printed = [e for e in K.audit("decision", "CommitteeMeeting", mid) if e.get("eventType") == "COMMITTEE_MINUTES_PRINTED"]
    check("A8 the print is audited COMMITTEE_MINUTES_PRINTED", printed and printed[0].get("actor") == MEMBER, printed[:1])

    print("== A9. the chair not present; a quarantined document is never confirmed ==")
    st, me = open_meeting(label)
    must(st, me, "open the EICAR meeting")
    st, b = call("POST", f"{MT}/{me['id']}/minutes/1/confirm", actor=CHAIR)
    check("A9 a chair not recorded PRESENT is 409 CHAIR_NOT_PRESENT", code(st, b, 409, "CHAIR_NOT_PRESENT"), (st, b))
    must(*build(me["id"], [d10]), "the EICAR agenda")
    must(*attend(me["id"], CHAIR, "PRESENT"), "the chair present (EICAR)")
    must(*call("POST", f"{MT}/{me['id']}/start", actor=SEC), "start (EICAR)")
    must(*vote(d10, CHAIR, "Noted: " + EICAR), "a vote carrying the EICAR test string")
    must(*call("POST", f"{MT}/{me['id']}/end", actor=SEC), "adjourn (EICAR)")
    before10 = frozen([d10])
    ve = must(*call("POST", f"{MT}/{me['id']}/minutes/draft", actor=SEC), "draft (EICAR)")
    check("A9 the EICAR test string survives escaping into the minutes", EICAR in ve.get("html", ""))
    st, b = call("POST", f"{MT}/{me['id']}/minutes/1/confirm", actor=CHAIR)
    check("A9 the DMS quarantines the bytes: 409 MINUTES_NOT_STORED", code(st, b, 409, "MINUTES_NOT_STORED"), (st, b))
    st, v = call("GET", f"{MT}/{me['id']}")
    check("A9 ... nothing is confirmed: ADJOURNED, the version DRAFT with no document",
          v["status"] == "ADJOURNED" and v["minutes"][0]["status"] == "DRAFT" and v["minutes"][0]["documentId"] is None, v)
    ns = [e for e in K.audit("decision", "CommitteeMeeting", me["id"]) if e.get("eventType") == "COMMITTEE_MINUTES_NOT_STORED"]
    check("A9 ... and the refusal is on the meeting's trail", len(ns) == 1, ns)
    check("A9 the draft and the refused confirm moved nothing of d10's", frozen([d10]) == before10)

    a11_withdrawn(label)
    a12_rounds(label)
    a13_reassign(label)

    print("== A10. end to end: the figures of record ==")
    after_all = frozen(refs)
    for ref in (d2, d3, d4, d5, d6, d7, d8):
        check(f"A10 {ref}: figures, decision rows, /votes and the gate byte-identical end to end",
              after_all[ref] == before_all[ref])
    # d1, d9 and d10 were voted on during the suite: their /votes, gate and decision rows move by design, and a vote that
    # reaches quorum decides the deal, which moves its application status through the lifecycle outbox. Their rating,
    # pricing, capital, limits, exposure and ECL must not move.
    keep = ("rating", "pricing", "capital", "limits", "exposure", "ecl", "covenants", "proposals")
    for ref in (d1, d9, d10):
        b0, a0 = json.loads(before_all[ref]), json.loads(after_all[ref])
        check(f"A10 {ref} (voted on): rating, pricing, capital, limits, exposure and ECL byte-identical end to end",
              {k: b0.get(k) for k in keep} == {k: a0.get(k) for k in keep}, [k for k in keep if b0.get(k) != a0.get(k)])
    return label


def a11_withdrawn(label):
    print("== A11. F5: a withdrawn application or a workflow no longer ACTIVE is never put on an agenda ==")
    wa, ra = deal("CmWdApp", 300_000_000)
    wc, rc = deal("CmWdFlow", 300_000_000)
    wb, rb = deal("CmWdOnAgenda", 300_000_000)
    check("A11 non-vacuity: the three deals routed to the meeting's committee",
          all(r.get("committeeMode") and r.get("committeeLabel") == label for r in (ra, rc, rb)), (ra, rc, rb))
    st, mw = open_meeting(label)
    must(st, mw, "open the withdrawal meeting")
    st, b = build(mw["id"], [wb])
    check("A11 the third deal is ADDED while its application and workflow are live",
          answers_by_ref(b).get(wb, [{}])[0].get("outcome") == "ADDED", b)
    st, b = call("PATCH", f"/origination/api/applications/{wa}/status", {"status": "WITHDRAWN"}, actor="rm.user")
    check("A11 fixture: the RM of record withdraws the first application (its decision stays PENDING_APPROVAL)",
          st == 200, (st, b))
    must(*call("POST", f"/workflow/api/workflow/instances/{wc}/withdraw", {"note": "e2e: the workflow ends"},
               actor="rm.user"), "withdraw the second deal's workflow as its owning RM")
    must(*call("POST", f"/workflow/api/workflow/instances/{wb}/withdraw", {"note": "e2e: withdrawn on the agenda"},
               actor="rm.user"), "withdraw the third deal's workflow as its owning RM")
    _, h = call("GET", f"/decision/api/decisions/{wa}/history")
    check("A11 non-vacuity: the withdrawn application's decision is still PENDING_APPROVAL (the local checks pass)",
          isinstance(h, list) and h and h[0]["status"] == "PENDING_APPROVAL", h[:1] if isinstance(h, list) else h)
    st, b = build(mw["id"], [wa, wc])
    a = answers_by_ref(b)
    check("A11 a WITHDRAWN application is LEFT_OUT APPLICATION_WITHDRAWN (origination's status of record)",
          st == 200 and a.get(wa, [{}])[0].get("reason") == "APPLICATION_WITHDRAWN", b)
    check("A11 a workflow that is no longer ACTIVE is LEFT_OUT WORKFLOW_NOT_ACTIVE (it takes no vote)",
          a.get(wc, [{}])[0].get("reason") == "WORKFLOW_NOT_ACTIVE" and "WITHDRAWN" in a.get(wc, [{}])[0].get("detail", ""),
          a.get(wc))
    check("A11 ... and neither was added", b.get("added") == 0, b)
    st, v = call("GET", f"{MT}/{mw['id']}")
    ib = next((i for i in v["items"] if i["applicationReference"] == wb), {})
    check("A11 an item already on the agenda stays there, stated WORKFLOW_WITHDRAWN on the view (never dropped)",
          ib.get("status") == "ON_AGENDA" and "WORKFLOW_WITHDRAWN" in (ib.get("flags") or [])
          and ib.get("gate", {}).get("instanceStatus") == "WITHDRAWN", ib)
    call("POST", f"{MT}/{mw['id']}/cancel", {"reason": "e2e: withdrawal probe done"}, actor=SEC)


def a12_rounds(label):
    print("== A12. F2 / F4: the round the minutes record, every other round's vote listed apart, a superseded item ==")
    st, mf = open_meeting(label)
    must(st, mf, "open the rounds meeting")
    fid = mf["id"]
    must(*attend(fid, CHAIR, "PRESENT"), "the chair present (rounds)")
    must(*call("POST", f"{MT}/{fid}/start", actor=SEC), "start the rounds session")
    time.sleep(0.05)
    # Routed AFTER the session opened, so the deciding round of dG is entered after the start.
    dF, rF = deal("CmRoundVoided", 300_000_000)
    dG, rG = deal("CmRoundDecided", 300_000_000)
    dS, rS = deal("CmRoundSuperseded", 300_000_000)
    check("A12 non-vacuity: the three deals routed to the meeting's committee at quorum 2",
          all(r.get("committeeMode") and r.get("committeeLabel") == label and r.get("quorumRequired") == 2
              for r in (rF, rG, rS)), (rF, rG, rS))
    st, b = build(fid, [dF, dG, dS])
    a = answers_by_ref(b)
    check("A12 the agenda is built in session: three ADDED",
          st == 200 and all(a.get(r, [{}])[0].get("outcome") == "ADDED" for r in (dF, dG, dS)), b)
    rS2 = must(*call("POST", f"/decision/api/decisions/{dS}/route", actor="credit.ops"), f"re-route {dS}")
    st, v = call("GET", f"{MT}/{fid}")
    iS = next((i for i in v["items"] if i["applicationReference"] == dS), {})
    check("A12 F4: the re-routed deal's item is superseded on the view: its gate and quorum NOT_STATED, never the new"
          " route's gate shown as the item's own",
          iS.get("superseded") is True and iS.get("gate", {}).get("state") == "NOT_STATED"
          and "superseded" in iS.get("gate", {}).get("reason", "") and f"#{rS2['id']}" in iS["gate"]["reason"]
          and iS.get("quorumStatement") == "NOT_STATED" and "quorumAgainst" not in iS, iS)
    must(*vote(dF, CHAIR, "Supports; the round is voided later."), "the chair's vote on dF (one of two)")
    must(*vote(dG, CHAIR, "Supports the facility."), "the chair's vote on dG")
    must(*vote(dG, OTHER, "Supports on the stated terms."), "the second vote on dG")
    _, hG = call("GET", f"/decision/api/decisions/{dG}/history")
    check("A12 non-vacuity: dG was DECIDED by its round, dF is still PENDING_APPROVAL",
          isinstance(hG, list) and hG[0]["status"] == "DECIDED", hG[:1] if isinstance(hG, list) else hG)
    must(*call("POST", f"{MT}/{fid}/end", actor=SEC), "adjourn the rounds session")
    must(*call("POST", f"/workflow/api/workflow/instances/{dF}/send-back",
               {"toStageKey": "CREDIT_PROPOSAL", "note": "e2e: back before the approval stage"}, actor="credit.ops"),
         "send dF back before APPROVAL (its round is voided)")
    must(*call("POST", f"/workflow/api/workflow/instances/{dG}/send-back",
               {"toStageKey": "APPROVAL", "note": "e2e: the decided round is re-examined"}, actor="credit.ops"),
         "send dG back to APPROVAL (a fresh round)")
    _, gF = call("GET", f"/workflow/api/workflow/instances/{dF}/approval-gates/APPROVAL")
    _, gG = call("GET", f"/workflow/api/workflow/instances/{dG}/approval-gates/APPROVAL")
    _, hist = call("GET", f"/workflow/api/workflow/instances/{dF}/approval-gates/APPROVAL/history")
    check("A12 non-vacuity: dF's stage is no longer entered (no current round) and its engine history keeps the vote",
          isinstance(gF, dict) and gF.get("entryStamp") is None and not gF.get("recordedApprovals")
          and isinstance(hist, list) and len(hist) == 1, (gF, hist))
    _, dGrow = call("GET", f"/decision/api/decisions/{dG}")
    deciding = dGrow.get("decidingEntryStamp") if isinstance(dGrow, dict) else None
    check("A12 non-vacuity: dG's gate is on a fresh round, not the one that decided it",
          isinstance(gG, dict) and gG.get("entryStamp") is not None and deciding is not None
          and gG["entryStamp"] != deciding, (gG.get("entryStamp") if isinstance(gG, dict) else gG, deciding))
    st, mv = call("POST", f"{MT}/{fid}/minutes/draft", actor=SEC)
    must(st, mv, "draft the rounds minutes")
    html = mv.get("html", "")
    sF, sG, sS = item_section(html, dF), item_section(html, dG), item_section(html, dS)
    check("A12 F2: a pending decision whose round was voided reads NO_CURRENT_ROUND with no vote in the recorded round"
          " (Round recorded: the current round, 'not yet decided')",
          "NO_CURRENT_ROUND" in sF and "No vote was recorded in the round these minutes record." in sF
          and "the current round of decision" in sF and "(not yet decided)" in sF
          and "approval stage is not entered now" in sF, sF[-1500:])
    m = re.search(r"<td>" + re.escape(CHAIR) + r"</td><td>[^<]*</td><td>APPROVE</td>(.*?)</tr>", sF)
    check("A12 F2: the vote cast in session in the voided round is LISTED, never dropped, and flagged"
          " NOT_IN_RECORDED_ROUND (the item VOTES_IN_OTHER_ROUNDS)",
          "VOTES_IN_OTHER_ROUNDS" in sF and m is not None and "NOT_IN_RECORDED_ROUND" in m.group(1)
          and "CAST_OUTSIDE_SESSION" not in m.group(1), m.group(0) if m else sF[-1500:])
    _, vG = call("GET", f"/decision/api/decisions/{dG}/votes")
    recorded_part = sG.split("in OTHER rounds")[0]
    check("A12 F2: a decided decision records its deciding round after a send-back: GATE_ROUND_DIFFERS, its two votes"
          " (exactly /votes) listed",
          "GATE_ROUND_DIFFERS" in sG and "the deciding round of decision" in sG and isinstance(vG, list)
          and len(vG) == 2 and recorded_part.count("<td>ENGINE</td>") == 2 and "in OTHER rounds" not in sG, sG[-1500:])
    check("A12 F2: a round entered after the session opened is flagged ROUND_ENTERED_AFTER_SESSION_OPENED",
          "ROUND_ENTERED_AFTER_SESSION_OPENED" in sG, sG[:1500])
    check("A12 F4: the superseded item is NOT_STATED in the minutes too (the page and the record agree)",
          "NOT_STATED: superseded" in sS and f"#{rS2['id']} is" in sS, sS)
    before = frozen([dF, dG, dS])
    st, b = call("POST", f"{MT}/{fid}/minutes/{mv['version']}/confirm", actor=CHAIR)
    check("A12 the chair confirms those minutes into the DMS", st == 200 and b.get("status") == "MINUTES_CONFIRMED", (st, b))
    doc_id = b["minutes"][-1]["documentId"] if st == 200 else None
    raw = b""
    if doc_id:
        req = urllib.request.Request(f"{K.GW}/decision/api/documents/{doc_id}", headers={"X-Actor": CHAIR})
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
    check("A12 the stored record carries the round flags and the other round's vote (sha256 = recorded)",
          hashlib.sha256(raw).hexdigest() == mv["sha256"] and b"VOTES_IN_OTHER_ROUNDS" in raw
          and b"NOT_IN_RECORDED_ROUND" in raw and b"GATE_ROUND_DIFFERS" in raw, (doc_id, len(raw)))
    check("A12 confirming moved nothing of the three deals", frozen([dF, dG, dS]) == before)


def a13_reassign(label):
    print("== A13. M1: the secretary or the chair handed over by a third person, with a reason ==")
    st, mr = open_meeting(label)
    must(st, mr, "open the reassignment meeting")
    rid = mr["id"]
    st, b = reassign(rid, "SECRETARY", "demo.user", reason=None)
    check("A13 no reason is 400", st == 400 and "reason" in msg(b), (st, b))
    st, b = reassign(rid, "TREASURER", "demo.user")
    check("A13 a role other than SECRETARY / CHAIR is 400", st == 400 and "SECRETARY or CHAIR" in msg(b), (st, b))
    st, b = call("POST", f"{MT}/{rid}/reassign", {"role": "SECRETARY", "to": "demo.user", "reason": "x"}, actor=None)
    check("A13 no X-Actor is 400", st == 400 and "X-Actor" in msg(b), (st, b))
    st, b = reassign(rid, "SECRETARY", "demo.user", actor=SEC)
    check("A13 the secretary of record cannot reassign the meeting's roles (403)",
          st == 403 and "cannot reassign its roles" in msg(b), (st, b))
    st, b = reassign(rid, "SECRETARY", "demo.user", actor=CHAIR)
    check("A13 the chair of record cannot reassign them either (403)", st == 403 and "chair" in msg(b), (st, b))
    st, b = reassign(rid, "SECRETARY", "demo.user", actor="demo.user")
    check("A13 the incoming person cannot hand the role to themself (403)", st == 403 and "themself" in msg(b), (st, b))
    st, b = reassign(rid, "SECRETARY", "demo.user", actor="rm.user")
    check("A13 an actor without COMMITTEE_VOTE (an RM) is 403", st == 403, (st, b))
    st, b = reassign(rid, "SECRETARY", "CRO")
    check("A13 the chair (typed in another case) cannot also be the secretary: 403 segregation of duties",
          st == 403 and "segregation of duties" in msg(b), (st, b))
    st, b = reassign(rid, "SECRETARY", "compliance.officer")
    check("A13 an incoming secretary without WORKFLOW_ADVANCE is 403", st == 403 and "holds no role" in msg(b), (st, b))
    st, b = reassign(rid, "SECRETARY", "nobody.cm-e2e.absent")
    check("A13 an incoming person the directory does not hold is 400 PERSON_NOT_IN_DIRECTORY",
          code(st, b, 400, "PERSON_NOT_IN_DIRECTORY"), (st, b))
    st, b = reassign(rid, "SECRETARY", SEC)
    check("A13 the incoming person already holding the role is 400", st == 400 and "already" in msg(b), (st, b))
    _, v = call("GET", f"{MT}/{rid}")
    check("A13 ... every refusal recorded nothing", v["secretary"] == SEC and v["chair"] == CHAIR
          and v.get("reassignments") == [], v)
    st, b = reassign(rid, "SECRETARY", "demo.user", reason="e2e: the secretary is on leave")
    check("A13 a third person holding both roles' actions hands the secretary over, with the reason kept",
          st == 200 and b["secretary"] == "demo.user" and len(b.get("reassignments") or []) == 1
          and b["reassignments"][0].get("from") == SEC and b["reassignments"][0].get("to") == "demo.user"
          and b["reassignments"][0].get("by") == "rm.head"
          and b["reassignments"][0].get("reason") == "e2e: the secretary is on leave", (st, b))
    st, b = call("POST", f"{MT}/{rid}/start", actor=SEC)
    check("A13 the former secretary can no longer act (403)", st == 403 and "secretary" in msg(b), (st, b))
    must(*call("POST", f"{MT}/{rid}/start", actor="demo.user"), "the new secretary opens the session")
    st, b = reassign(rid, "CHAIR", OTHER, reason="e2e: the chair was called away")
    check("A13 the chair is handed over in session to another committee member",
          st == 200 and b["chair"] == OTHER and len(b["reassignments"]) == 2, (st, b))
    must(*attend(rid, OTHER, "PRESENT", actor="demo.user"), "the new chair present")
    must(*call("POST", f"{MT}/{rid}/end", actor="demo.user"), "the new secretary adjourns")
    st, b = reassign(rid, "CHAIR", CHAIR, reason="e2e: back")
    check("A13 an adjourned meeting's chair goes only to a person recorded PRESENT (409 CHAIR_NOT_PRESENT)",
          code(st, b, 409, "CHAIR_NOT_PRESENT"), (st, b))
    st, mv = call("POST", f"{MT}/{rid}/minutes/draft", actor="demo.user")
    html = mv.get("html", "") if st == 200 else ""
    check("A13 the minutes record both hand-overs with who made them and why",
          st == 200 and "Role reassignments" in html and "e2e: the secretary is on leave" in html
          and "e2e: the chair was called away" in html and html.count("<td>rm.head</td>") == 2, (st, html[:800]))
    st, b = call("POST", f"{MT}/{rid}/minutes/{mv.get('version', 1)}/confirm", actor=CHAIR)
    check("A13 the former chair cannot confirm (403)", st == 403, (st, b))
    st, b = call("POST", f"{MT}/{rid}/minutes/{mv.get('version', 1)}/confirm", actor=OTHER)
    check("A13 the chair of record (the incoming one) confirms", st == 200 and b["status"] == "MINUTES_CONFIRMED", (st, b))
    st, b = reassign(rid, "CHAIR", "demo.user")
    check("A13 a minuted meeting's roles are not reassigned (409 MEETING_STATUS)", code(st, b, 409, "MEETING_STATUS"), (st, b))
    ev = [e for e in K.audit("decision", "CommitteeMeeting", rid) if e.get("eventType") == "COMMITTEE_MEETING_ROLE_REASSIGNED"]
    check("A13 each hand-over is audited HUMAN by the third person",
          len(ev) == 2 and all(e.get("actorType") == "HUMAN" and e.get("actor") == "rm.head" for e in ev), ev)
    st, mx = open_meeting(label)
    must(st, mx, "open a meeting to cancel")
    must(*call("POST", f"{MT}/{mx['id']}/cancel", {"reason": "e2e: cancelled"}, actor=SEC), "cancel it")
    st, b = reassign(mx["id"], "SECRETARY", "demo.user")
    check("A13 a cancelled meeting's roles are not reassigned (409 MEETING_STATUS)", code(st, b, 409, "MEETING_STATUS"), (st, b))

    print("== A14. F11c: the list is bounded and pages by id ==")
    st, b = call("GET", f"{MT}?limit=0")
    check("A14 limit 0 is 400", st == 400 and "limit" in msg(b), (st, b))
    st, b = call("GET", f"{MT}?limit=501")
    check("A14 limit above 500 is 400", st == 400 and "limit" in msg(b), (st, b))
    st, p1 = call("GET", f"{MT}?label={urllib.parse.quote(label)}&limit=2")
    check("A14 a page holds at most its limit, newest first",
          st == 200 and isinstance(p1, list) and len(p1) == 2 and p1[0]["id"] > p1[1]["id"], p1)
    if st == 200 and isinstance(p1, list) and len(p1) == 2:
        st, p2 = call("GET", f"{MT}?label={urllib.parse.quote(label)}&limit=2&beforeId={p1[-1]['id']}")
        check("A14 beforeId pages on: every id below the cursor, none repeated",
              st == 200 and isinstance(p2, list) and p2 and all(x["id"] < p1[-1]["id"] for x in p2), p2)


# ====================================================================================================== Part P

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pcall(base, method, path, body=None, actor=SEC):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except ValueError:
            return e.code, txt
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def _boot(jar, port, env, data, name, jvm=()):
    log = open(os.path.join(data, f"{name}.log"), "w")
    proc = subprocess.Popen(["java", "-Xmx384m", *jvm, "-jar", jar], env=env, stdout=log, stderr=subprocess.STDOUT,
                            cwd=ROOT)
    for _ in range(240):
        if proc.poll() is not None:
            return proc, False
        if _pcall(f"http://127.0.0.1:{port}", "GET", "/actuator/health", actor=None)[0] == 200:
            return proc, True
        time.sleep(1)
    return proc, False


# The TEST-ONLY build pause, set on the private decision-service's FIRST boot only (no shipped configuration sets it).
BUILD_PAUSE_MS = 6000
PAUSE_MARKER = "COMMITTEE_AGENDA_BUILD_TEST_PAUSE"


def _log_count(path, token):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().count(token)
    except OSError:
        return 0


def _plant_decision(ddb, ref, label, gate="APPROVAL", quorum=2, at=None):
    with sqlite3.connect(ddb, timeout=30) as db:
        db.execute("INSERT INTO credit_decisions (amount, application_reference, below_hurdle, committee_label,"
                   " committee_mode, counterparty_name, created_at, quorum_required, raroc, rating_escalated,"
                   " require_coi_attestation, required_authority, routed_by, status, approval_gate_stage_key)"
                   " VALUES (300000000, ?, 0, ?, 1, 'Planted', ?, ?, 0.15, 0, 0, 'CREDIT_COMMITTEE', 'credit.ops',"
                   " 'PENDING_APPROVAL', ?)", (ref, label, at or int(time.time() * 1000), quorum, gate))
        return db.execute("SELECT max(id) FROM credit_decisions WHERE application_reference = ?", (ref,)).fetchone()[0]


def _count(ddb, sql, args=()):
    with sqlite3.connect(ddb, timeout=30) as db:
        return db.execute(sql, args).fetchone()[0]


# P9's workflow engine: every request is answered 503 after SLOW_ENGINE_S, on an OS-assigned loopback port. A 5xx
# is an engine outage to the gate client (502), and its delay spends the meeting view's 1 s time budget on the first
# item, so the items after it are NOT_STATED "gate read skipped" (F6). A gate of the stage SLOW_REFUSED_STAGE is
# answered 404 after the same delay instead (a refusal, not an outage), which spends the agenda build's 1 s read
# budget on one candidate (P9b, Round 3). Every path asked is kept in ENGINE_PATHS.
SLOW_ENGINE_S = 2.0
VIEW_BUDGET_S = 1
BUILD_BUDGET_S = 1
SLOW_REFUSED_STAGE = "SLOW_REFUSED"
ENGINE_PATHS = []


class _SlowFailingEngine(http.server.BaseHTTPRequestHandler):
    def _answer(self):
        ENGINE_PATHS.append(self.path)
        time.sleep(SLOW_ENGINE_S)
        if f"/approval-gates/{SLOW_REFUSED_STAGE}" in self.path:
            body = b'{"message":"e2e: the workflow engine holds no such stage"}'
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = b'{"message":"e2e: the workflow engine is failing"}'
        self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

    def log_message(self, *args):  # noqa: D401
        pass


def _slow_engine():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SlowFailingEngine)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def part_p(label):
    # Two real committee deals for the quorum case: their engine gates (quorum 2) are read live from the shared workflow.
    qhi, dh = deal("CmQuorumHi", 300_000_000)
    qlo, dl = deal("CmQuorumLo", 300_000_000)
    # A real application with no committee route: its engine has no stage 'NO_SUCH_STAGE' (GATE_NOT_READABLE).
    gl = K.make_deal(K.make_cp("CmGateless", "rm.user"), amount=300_000_000)
    # Two more real committee deals for Part S (the minutes' reads side by side, within the read budget).
    sp1, _ = deal("CmSpeedA", 300_000_000)
    sp2, _ = deal("CmSpeedB", 300_000_000)
    if not (dh.get("committeeMode") and dl.get("committeeMode") and dh.get("committeeLabel") == label
            and dl.get("committeeLabel") == label):
        check("P0 the quorum deals routed to the meeting's committee", False, (dh, dl))
        return
    print("== P. policy-read refusals on a private config store and a fresh private decision store ==")
    live = os.path.join(os.environ.get("HELIX_DATA_DIR", os.path.join(ROOT, "data")), "config.db")
    cjar = os.path.join(ROOT, "config-service", "target", "config-service.jar")
    djar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
    if not (os.path.exists(live) and os.path.exists(cjar) and os.path.exists(djar)):
        check("P0 the live config store and both jars are present", False, (live, cjar, djar))
        return
    ctmp, dtmp = tempfile.mkdtemp(prefix="cm-config-"), tempfile.mkdtemp(prefix="cm-decision-")
    src = sqlite3.connect(f"file:{live}?mode=ro", uri=True)
    dst = sqlite3.connect(os.path.join(ctmp, "config.db"))
    src.backup(dst)
    src.close()
    dst.close()
    cport, dport = _free_port(), _free_port()
    shared = {k: os.environ.get(k, v) for k, v in {
        "COUNTERPARTY_SERVICE_URL": "http://localhost:8082", "ORIGINATION_SERVICE_URL": "http://localhost:8083",
        "RISK_SERVICE_URL": "http://localhost:8084", "DECISION_SERVICE_URL": "http://localhost:8085",
        "PORTFOLIO_SERVICE_URL": "http://localhost:8086", "COPILOT_SERVICE_URL": "http://localhost:8087",
        "LIMIT_SERVICE_URL": "http://localhost:8088", "WORKFLOW_SERVICE_URL": "http://localhost:8089"}.items()}
    dead = f"http://127.0.0.1:{_free_port()}"
    cenv = dict(os.environ, SERVER_PORT=str(cport), HELIX_DATA_DIR=ctmp, **shared, AICAM_SERVICE_URL=dead,
                FINEXTRACT_SERVICE_URL=dead, AUTOSCORING_SERVICE_URL=dead, CONFIG_SERVICE_URL=f"http://127.0.0.1:{cport}")
    denv = dict(cenv, SERVER_PORT=str(dport), HELIX_DATA_DIR=dtmp, CONFIG_SERVICE_URL=f"http://127.0.0.1:{cport}")
    cproc, cup = _boot(cjar, cport, cenv, ctmp, "config")
    dproc = None
    try:
        check("P0 a private config-service came up over a backup of the live config store", cup)
        if not cup:
            return
        dproc, dup = _boot(djar, dport, denv, dtmp, "decision",
                           jvm=(f"-Dhelix.decision.committee-meeting.build-test-pause-ms={BUILD_PAUSE_MS}",))
        check("P0 a private decision-service came up over a fresh data directory", dup)
        if not dup:
            return
        D = f"http://127.0.0.1:{dport}"
        cdb = os.path.join(ctmp, "config.db")
        ddb = os.path.join(dtmp, "decision.db")
        st, m = _pcall(D, "POST", "/api/committee-meetings", {"committeeLabel": label, "meetingDate": next_date(), "chair": CHAIR})
        check("P1 one successful act on the private stack (the directory holds its snapshot)", st == 200, (st, m))
        if st != 200:
            return
        now = int(time.time() * 1000)
        with sqlite3.connect(ddb, timeout=30) as db:
            for ref, gate, lab in (("CM-NOGATE-1", None, label), ("CM-NOLABEL-1", "APPROVAL", None)):
                db.execute("INSERT INTO credit_decisions (amount, application_reference, below_hurdle, committee_label,"
                           " committee_mode, counterparty_name, created_at, quorum_required, raroc, rating_escalated,"
                           " require_coi_attestation, required_authority, routed_by, status, approval_gate_stage_key)"
                           " VALUES (300000000, ?, 0, ?, 1, 'Planted', ?, 2, 0.15, 0, 0, 'CREDIT_COMMITTEE', 'credit.ops',"
                           " 'PENDING_APPROVAL', ?)", (ref, lab, now, gate))
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{m['id']}/agenda/build",
                       {"references": ["CM-NOGATE-1", "CM-NOLABEL-1"]})
        a = answers_by_ref(b)
        # The quorum stated against the HIGHER of the routed quorum and the gate's: two planted rows naming the real
        # deals (gate quorum 2), one routed at 3 and one at 1.
        with sqlite3.connect(ddb, timeout=30) as db:
            for ref, q in ((qhi, 3), (qlo, 1)):
                db.execute("INSERT INTO credit_decisions (amount, application_reference, below_hurdle, committee_label,"
                           " committee_mode, counterparty_name, created_at, quorum_required, raroc, rating_escalated,"
                           " require_coi_attestation, required_authority, routed_by, status, approval_gate_stage_key)"
                           " VALUES (300000000, ?, 0, ?, 1, 'Planted', ?, ?, 0.15, 0, 0, 'CREDIT_COMMITTEE', 'credit.ops',"
                           " 'PENDING_APPROVAL', 'APPROVAL')", (ref, label, now, q))
        st, bq = _pcall(D, "POST", f"/api/committee-meetings/{m['id']}/agenda/build", {"references": [qhi, qlo]})
        aq = answers_by_ref(bq)
        check("P2 the planted quorum rows are ADDED", aq.get(qhi, [{}])[0].get("outcome") == "ADDED"
              and aq.get(qlo, [{}])[0].get("outcome") == "ADDED", bq)
        _, vq = _pcall(D, "GET", f"/api/committee-meetings/{m['id']}")
        iq = {i["applicationReference"]: i for i in (vq or {}).get("items", [])}
        hi, lo = iq.get(qhi, {}), iq.get(qlo, {})
        check("P2 routed 3 over a gate quorum of 2: the quorum is stated against 3",
              hi.get("gate", {}).get("quorum") == 2 and hi.get("quorumAgainst") == 3
              and hi.get("quorumStatement") == "BELOW_QUORUM", hi)
        check("P2 routed 1 under a gate quorum of 2: the quorum is stated against 2",
              lo.get("gate", {}).get("quorum") == 2 and lo.get("quorumAgainst") == 2, lo)
        check("P2 a committee-mode row with no engine gate is NO_ENGINE_GATE",
              a.get("CM-NOGATE-1", [{}])[0].get("reason") == "NO_ENGINE_GATE", b)
        check("P2 a committee-mode row naming no committee is NO_COMMITTEE_LABEL",
              a.get("CM-NOLABEL-1", [{}])[0].get("reason") == "NO_COMMITTEE_LABEL", b)

        print("== P2b. F5 / F8: the pre-reads and a decision routed inside the build ==")
        _plant_decision(ddb, "CM-NOAPP-1", label)
        _plant_decision(ddb, gl, label, gate="NO_SUCH_STAGE")
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{m['id']}/agenda/build", {"references": ["CM-NOAPP-1", gl]})
        a = answers_by_ref(b)
        check("P2b a decision whose application origination does not hold is LEFT_OUT APPLICATION_NOT_FOUND",
              st == 200 and a.get("CM-NOAPP-1", [{}])[0].get("reason") == "APPLICATION_NOT_FOUND", (st, b))
        check("P2b a decision whose engine gate refuses the read (4xx) is LEFT_OUT GATE_NOT_READABLE",
              a.get(gl, [{}])[0].get("reason") == "GATE_NOT_READABLE", a.get(gl))
        log = os.path.join(dtmp, "decision.log")
        seen = _log_count(log, PAUSE_MARKER)
        box = {}
        th = threading.Thread(target=lambda: box.update(r=_pcall(
            D, "POST", f"/api/committee-meetings/{m['id']}/agenda/build", {"references": ["CM-LATE-1"]})))
        th.start()
        end = time.time() + 60
        while time.time() < end and _log_count(log, PAUSE_MARKER) <= seen:
            time.sleep(0.05)
        check("P2b non-vacuity: the build reached its test-only pause after its pre-reads",
              _log_count(log, PAUSE_MARKER) > seen)
        late_id = _plant_decision(ddb, "CM-LATE-1", label)
        th.join(timeout=120)
        st, b = box.get("r", (0, None))
        late = answers_by_ref(b).get("CM-LATE-1", [{}])[0]
        check("P2b a decision routed after the pre-reads is LEFT_OUT CHANGED_DURING_BUILD (never added unlocked or unread)",
              st == 200 and late.get("reason") == "CHANGED_DURING_BUILD" and late.get("decisionId") == late_id
              and b.get("added") == 0, (st, b))
        check("P2b ... and no item row was written for it",
              _count(ddb, "SELECT count(*) FROM committee_meeting_items WHERE decision_id = ?", (late_id,)) == 0)
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{m['id']}/agenda/build", {"references": ["CM-LATE-1"]})
        check("P2b ... a rebuild reads it (its application is unknown to origination: APPLICATION_NOT_FOUND)",
              answers_by_ref(b).get("CM-LATE-1", [{}])[0].get("reason") == "APPLICATION_NOT_FOUND", b)

        print("== P2c. F7: a name two directory records match is refused, never guessed ==")
        # A case-variant ACTOR_ROLE record of OTHER, planted in the PRIVATE config store only: both records are the
        # same person under ActorIdentity.same, so whose roles count cannot be said.
        twin = OTHER.upper()
        with sqlite3.connect(cdb, timeout=30) as db:
            db.execute("INSERT INTO master_records (master_type, record_key, jurisdiction, payload, status, version,"
                       " maker, created_at) VALUES ('ACTOR_ROLE', ?, NULL, '{\"roles\":[\"ANALYST\"]}', 'ACTIVE', 1,"
                       " 'e2e', ?)", (twin, now))
        _pcall(D, "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")
        att_before = _count(ddb, "SELECT count(*) FROM committee_meeting_attendance WHERE meeting_id = ?", (m["id"],))
        st, b = _pcall(D, "PUT", f"/api/committee-meetings/{m['id']}/attendance",
                       {"attendee": OTHER, "capacity": "Member", "status": "PRESENT"})
        check("P2c an attendee two directory records match is 400 PERSON_AMBIGUOUS naming both, nothing recorded",
              code(st, b, 400, "PERSON_AMBIGUOUS") and twin in msg(b) and OTHER in msg(b)
              and _count(ddb, "SELECT count(*) FROM committee_meeting_attendance WHERE meeting_id = ?",
                         (m["id"],)) == att_before, (st, b))
        with sqlite3.connect(cdb, timeout=30) as db:
            db.execute("DELETE FROM master_records WHERE master_type = 'ACTOR_ROLE' AND record_key = ?", (twin,))
        _pcall(D, "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")

        print("== P8. the minutes: an unreadable item, a hand-altered stored version ==")
        noeng = _plant_decision(ddb, "CM-NOENGINE-1", label)
        # F1: an item pinned to an authority off the delegated-authority ladder (routing never produces one, so it is
        # planted): no role can be ranked against it, so its eligible count is NOT_STATED, never 0 or "everyone".
        unranked = _plant_decision(ddb, "CM-UNRANKED-1", label)
        with sqlite3.connect(ddb, timeout=30) as db:
            for ref, did, auth in (("CM-NOENGINE-1", noeng, "CREDIT_COMMITTEE"), ("CM-UNRANKED-1", unranked, "NOT_ON_LADDER")):
                db.execute("INSERT INTO committee_meeting_items (meeting_id, decision_id, application_reference,"
                           " committee_label, required_authority, quorum_required, routed_by, approval_gate_stage_key,"
                           " status, open_decision_key, added_by, added_at) VALUES (?, ?, ?, ?, ?, 2, 'credit.ops',"
                           " 'APPROVAL', 'ON_AGENDA', ?, ?, ?)",
                           (m["id"], did, ref, label, auth, str(did), SEC, int(time.time() * 1000)))
        must(*_pcall(D, "PUT", f"/api/committee-meetings/{m['id']}/attendance",
                     {"attendee": CHAIR, "capacity": "Chair", "status": "PRESENT"}), "the chair present (private)")
        _, vu = _pcall(D, "GET", f"/api/committee-meetings/{m['id']}")
        iu = {i["applicationReference"]: i for i in (vu or {}).get("items", [])} if isinstance(vu, dict) else {}
        un = iu.get("CM-UNRANKED-1", {})
        check("P8 F1: an item whose routed authority is off the ladder states its eligible count NOT_STATED (the chair,"
              " a committee voter, is present and still not counted against it)",
              "not on the delegated-authority ladder" in str(un.get("eligibilityNotStated", ""))
              and un.get("eligiblePresent") == 0 and un.get("quorumStatement") == "NOT_STATED", un)
        must(*_pcall(D, "POST", f"/api/committee-meetings/{m['id']}/start"), "start (private)")
        must(*_pcall(D, "POST", f"/api/committee-meetings/{m['id']}/end"), "adjourn (private)")
        st, v1 = _pcall(D, "POST", f"/api/committee-meetings/{m['id']}/minutes/draft")
        must(st, v1, "draft the private minutes")
        sec_ne = item_section(v1.get("html", ""), "CM-NOENGINE-1")
        check("P8 an item whose votes the engine refuses to read (4xx) is NOT_STATED in the minutes with the reason",
              "NOT_STATED: the votes could not be read" in sec_ne, sec_ne)
        sec_un = item_section(v1.get("html", ""), "CM-UNRANKED-1")
        check("P8 F1: the minutes state the off-ladder item's eligible members NOT_STATED with the reason",
              "NOT_STATED: the routed authority" in sec_un and "NOT_ON_LADDER" in sec_un, sec_un)
        html1, sha1 = v1["html"], v1["sha256"]
        altered = html1.replace("<head>", "<head><!-- altered -->", 1)

        def set_minutes(html, sha):
            with sqlite3.connect(ddb, timeout=30) as db:
                db.execute("UPDATE committee_minutes SET html = ?, sha256 = ? WHERE meeting_id = ? AND version = ?",
                           (html, sha, m["id"], v1["version"]))

        set_minutes(altered, hashlib.sha256(altered.encode()).hexdigest())
        st, b = _pcall(D, "GET", f"/api/committee-meetings/{m['id']}/minutes/{v1['version']}/print", actor=CHAIR)
        check("P8 a stored version whose head is not its rule's head is 409 MINUTES_NOT_PRINTABLE (never re-rendered)",
              code(st, b, 409, "MINUTES_NOT_PRINTABLE") and "recorded rule" in msg(b), (st, b))
        set_minutes(altered, sha1)
        st, b = _pcall(D, "GET", f"/api/committee-meetings/{m['id']}/minutes/{v1['version']}/print", actor=CHAIR)
        check("P8 a stored version that no longer hashes to its recorded sha256 is 409 MINUTES_NOT_PRINTABLE",
              code(st, b, 409, "MINUTES_NOT_PRINTABLE") and "does not hash" in msg(b), (st, b))
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{m['id']}/minutes/{v1['version']}/confirm", actor=CHAIR)
        check("P8 ... and is never confirmed: 409 MINUTES_INTEGRITY", code(st, b, 409, "MINUTES_INTEGRITY"), (st, b))
        set_minutes(html1, sha1)

        print("== P9. the workflow engine failing: the draft and the confirm abort 502, nothing written; the view's budget ==")
        dproc.terminate()
        dproc.wait(timeout=60)
        engine = _slow_engine()
        dport2 = _free_port()
        denv2 = dict(denv, SERVER_PORT=str(dport2), WORKFLOW_SERVICE_URL=f"http://127.0.0.1:{engine.server_address[1]}")
        dproc, dup = _boot(djar, dport2, denv2, dtmp, "decision-failing-workflow",
                           jvm=(f"-Dhelix.decision.committee-meeting.view-gate-budget-seconds={VIEW_BUDGET_S}",
                                f"-Dhelix.decision.committee-meeting.build-read-budget-seconds={BUILD_BUDGET_S}"))
        check("P9 the private decision-service came back over the same store with a failing workflow engine", dup)
        if not dup:
            engine.shutdown()
            return
        D = f"http://127.0.0.1:{dport2}"
        minutes_before = _count(ddb, "SELECT count(*) FROM committee_minutes WHERE meeting_id = ?", (m["id"],))
        docs_before = _count(ddb, "SELECT count(*) FROM stored_document")
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{m['id']}/minutes/draft")
        check("P9 a draft whose votes cannot be read (the engine answers 503) is 502", st == 502, (st, b))
        check("P9 ... and no minutes version was written",
              _count(ddb, "SELECT count(*) FROM committee_minutes WHERE meeting_id = ?", (m["id"],)) == minutes_before)
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{m['id']}/minutes/{v1['version']}/confirm", actor=CHAIR)
        check("P9 the chair's confirm cannot re-read the votes: 502", st == 502, (st, b))
        _, vv = _pcall(D, "GET", f"/api/committee-meetings/{m['id']}")
        check("P9 ... nothing confirmed: ADJOURNED, the version DRAFT with no document, no DMS row",
              isinstance(vv, dict) and vv.get("status") == "ADJOURNED"
              and all(x["status"] == "DRAFT" and x["documentId"] is None for x in vv.get("minutes", []))
              and _count(ddb, "SELECT count(*) FROM stored_document") == docs_before, vv)
        # F6: the meeting view's live gate reads share one time budget. The first ON_AGENDA item's read spends it
        # (the engine answers 503 after 2 s: NOT_STATED with the upstream's reason), so every item after it is
        # NOT_STATED "gate read skipped" and the answer says how many were skipped — the page still loads.
        vi = [i for i in (vv or {}).get("items", []) if i.get("status") == "ON_AGENDA"] if isinstance(vv, dict) else []
        skipped = [i for i in vi if "time budget" in str(i.get("gate", {}).get("reason", ""))]
        check("P9 non-vacuity: the meeting holds four ON_AGENDA items for the view's budget case", len(vi) == 4, vi)
        check("P9 F6: the first item's gate read failed and is NOT_STATED with the engine's reason (not skipped)",
              bool(vi) and vi[0].get("gate", {}).get("state") == "NOT_STATED" and vi[0] not in skipped
              and vi[0].get("quorumStatement") == "NOT_STATED", vi[:1])
        check("P9 F6: past the view's budget every later item is NOT_STATED 'gate read skipped', and gateReadBudget"
              " counts them", len(vi) == 4 and skipped == vi[1:]
              and all(i.get("quorumStatement") == "NOT_STATED" for i in skipped)
              and vv.get("gateReadBudget") == {"seconds": VIEW_BUDGET_S, "skipped": 3}, (vv or {}).get("gateReadBudget"))

        print("== P9b. Round 3: the agenda build's read budget ==")
        # A second private meeting (the first has adjourned). Two candidates, oldest first: a real application whose
        # gate is on SLOW_REFUSED_STAGE (origination holds it; the slow engine answers its gate 404 after 2 s, which
        # spends the 1 s budget), then a planted one the build must not read once the budget is spent.
        st, mb = _pcall(D, "POST", "/api/committee-meetings",
                        {"committeeLabel": label, "meetingDate": next_date(), "chair": CHAIR})
        must(st, mb, "open the read-budget meeting (private)")
        t0 = int(time.time() * 1000)
        slow_id = _plant_decision(ddb, gl, label, gate=SLOW_REFUSED_STAGE, at=t0)
        unread_id = _plant_decision(ddb, "CM-BUDGET-2", label, at=t0 + 1)
        asked_before = len(ENGINE_PATHS)
        began = time.time()
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{mb['id']}/agenda/build", {"references": [gl, "CM-BUDGET-2"]})
        took = time.time() - began
        by_id = {x.get("decisionId"): x for x in (b or {}).get("answers", [])} if isinstance(b, dict) else {}
        asked = ENGINE_PATHS[asked_before:]
        check("P9b non-vacuity: the build asked the slow engine for the first candidate's gate once, and took at least"
              " its delay", sum(SLOW_REFUSED_STAGE in x for x in asked) == 1 and took >= SLOW_ENGINE_S, (asked, took))
        check("P9b the first candidate's gate read (404 after 2 s) is LEFT_OUT GATE_NOT_READABLE",
              st == 200 and by_id.get(slow_id, {}).get("reason") == "GATE_NOT_READABLE", (st, b))
        unread = by_id.get(unread_id, {})
        check("P9b past the build's read budget the next candidate is LEFT_OUT NOT_READ_IN_TIME ('build the agenda"
              " again'), nothing added, and readBudget counts it",
              unread.get("outcome") == "LEFT_OUT" and unread.get("reason") == "NOT_READ_IN_TIME"
              and "not read in time; build the agenda again" in str(unread.get("detail", ""))
              and b.get("added") == 0 and b.get("readBudget") == {"seconds": BUILD_BUDGET_S, "notRead": 1}, (st, b))
        check("P9b ... it was never read: the engine was not asked about it and no item row was written for it",
              not any("CM-BUDGET-2" in x for x in ENGINE_PATHS)
              and _count(ddb, "SELECT count(*) FROM committee_meeting_items WHERE decision_id = ?", (unread_id,)) == 0,
              ENGINE_PATHS)
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{mb['id']}/agenda/build", {"references": ["CM-BUDGET-2"]})
        check("P9b ... a rebuild reads it (origination does not hold it: APPLICATION_NOT_FOUND), nothing skipped",
              st == 200 and answers_by_ref(b).get("CM-BUDGET-2", [{}])[0].get("reason") == "APPLICATION_NOT_FOUND"
              and b.get("readBudget") == {"seconds": BUILD_BUDGET_S, "notRead": 0}, (st, b))
        engine.shutdown()

        # Part S, on its own private decision-service (it reads the shared workflow through a slowed proxy); still
        # before P3, which takes the policy away from the private config store the open reads.
        _minutes_speed(label, denv, [qhi, qlo, sp1, sp2])

        def plant(sql, args=()):
            with sqlite3.connect(cdb, timeout=30) as db:
                return db.execute(sql, args).rowcount

        # P2c: the global rule at APPROVAL and at bulk (MasterDataService's requireGlobal lines, the integrator's): a
        # PENDING record given a jurisdiction underneath the API is refused at approval and stays PENDING; a bulk that
        # carries a jurisdiction row is refused whole. Nothing moves the policy in force.
        C = f"http://127.0.0.1:{cport}"

        def pol_rows():
            with sqlite3.connect(cdb, timeout=30) as db:
                return db.execute("SELECT id, jurisdiction, status, payload FROM master_records"
                                  " WHERE master_type='COMMITTEE_MEETING_POLICY' ORDER BY id").fetchall()

        st, cur = _pcall(C, "GET", "/api/masters/COMMITTEE_MEETING_POLICY/DEFAULT", actor="config.admin")
        in_force = cur.get("payload") if st == 200 and isinstance(cur, dict) else None
        check("P2c non-vacuity: the private config holds the policy in force", isinstance(in_force, dict), (st, cur))
        rows0 = pol_rows()
        st, pend = _pcall(C, "POST", "/api/masters/COMMITTEE_MEETING_POLICY",
                          {"recordKey": "DEFAULT", "jurisdiction": None, "payload": in_force}, actor="config.admin")
        pid = pend.get("id") if st == 200 and isinstance(pend, dict) else None
        n = plant("UPDATE master_records SET jurisdiction='IN-RBI' WHERE id=? AND status='PENDING_APPROVAL'",
                  (pid,)) if pid else 0
        check("P2c non-vacuity: a global PENDING record is given a jurisdiction underneath the API", n == 1, (st, pend, n))
        st, b = _pcall(C, "POST", f"/api/masters/records/{pid}/approve", actor="config.checker")
        row = next((r for r in pol_rows() if r[0] == pid), None)
        check("P2c its approval is refused 400 naming one global record; the row stays PENDING_APPROVAL",
              st == 400 and "one global record" in msg(b) and row is not None and row[2] == "PENDING_APPROVAL",
              (st, b, row))
        _pcall(C, "POST", f"/api/masters/records/{pid}/reject?comment=e2e-global-rule-probe",
               actor="config.checker")
        rows1 = pol_rows()
        st, b = _pcall(C, "POST", "/api/masters/COMMITTEE_MEETING_POLICY/bulk", [
            {"recordKey": "DEFAULT", "payload": in_force},
            {"recordKey": "DEFAULT", "jurisdiction": "IN-RBI", "payload": in_force}], actor="config.admin")
        check("P2c a bulk carrying a jurisdiction row is refused 400 whole (its global row included), nothing written",
              st == 400 and "one global record" in msg(b) and pol_rows() == rows1, (st, b))
        st, now_pol = _pcall(C, "GET", "/api/masters/COMMITTEE_MEETING_POLICY/DEFAULT", actor="config.admin")
        check("P2c the policy in force is unchanged by the refused approval and bulk",
              st == 200 and isinstance(now_pol, dict) and now_pol.get("payload") == in_force
              and [r for r in rows1 if r[2] == "ACTIVE"] == [r for r in rows0 if r[2] == "ACTIVE"], (st, now_pol))

        plant("UPDATE master_records SET status='INACTIVE' WHERE master_type='COMMITTEE_MEETING_POLICY'")
        st, b = _pcall(D, "POST", "/api/committee-meetings", {"committeeLabel": label, "meetingDate": next_date(), "chair": CHAIR})
        check("P3 no ACTIVE policy: 409 COMMITTEE_MEETING_POLICY_NOT_STATED, nothing recorded",
              code(st, b, 409, "COMMITTEE_MEETING_POLICY_NOT_STATED"), (st, b))
        plant("INSERT INTO master_records (master_type, record_key, jurisdiction, payload, status, version, maker,"
              " created_at) VALUES ('COMMITTEE_MEETING_POLICY', 'DEFAULT', 'IN-RBI',"
              " '{\"maxAgendaItems\":25,\"narrative\":{\"enabled\":false}}', 'ACTIVE', 9, 'e2e', ?)", (now,))
        st, b = _pcall(D, "POST", "/api/committee-meetings", {"committeeLabel": label, "meetingDate": next_date(), "chair": CHAIR})
        check("P4 only a jurisdiction-scoped ACTIVE copy: 409 COMMITTEE_MEETING_POLICY_NOT_GLOBAL",
              code(st, b, 409, "COMMITTEE_MEETING_POLICY_NOT_GLOBAL"), (st, b))
        plant("DELETE FROM master_records WHERE master_type='COMMITTEE_MEETING_POLICY' AND jurisdiction='IN-RBI'")
        plant("UPDATE master_records SET status='ACTIVE', payload='{\"maxAgendaItems\":0,\"narrative\":{\"enabled\":false}}'"
              " WHERE master_type='COMMITTEE_MEETING_POLICY'")
        st, b = _pcall(D, "POST", "/api/committee-meetings", {"committeeLabel": label, "meetingDate": next_date(), "chair": CHAIR})
        check("P5 a stored payload the schema refuses: 409 COMMITTEE_MEETING_POLICY_INVALID naming maxAgendaItems",
              code(st, b, 409, "COMMITTEE_MEETING_POLICY_INVALID") and "maxAgendaItems" in msg(b), (st, b))
        _, lst = _pcall(D, "GET", "/api/committee-meetings")
        check("P6 the refused opens recorded nothing (two meetings on the private store: P1's and P9b's)",
              isinstance(lst, list) and len(lst) == 2, lst)
        cproc.terminate()
        cproc.wait(timeout=60)
        st, b = _pcall(D, "POST", "/api/committee-meetings", {"committeeLabel": label, "meetingDate": next_date(), "chair": CHAIR})
        check("P7 config-service unreachable: the policy read is 502, nothing recorded",
              st == 502 and "policy" in msg(b).lower(), (st, b))
    finally:
        for p in (dproc, cproc):
            if p is not None and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=60)
                except Exception:  # noqa: BLE001
                    p.kill()


class _SlowWorkflow:
    """A loopback proxy to the shared workflow-service that holds every answer for `delay` seconds and keeps the path
    of every GET it was asked (`paths`; a list append is atomic under the interpreter lock, the handler threaded)."""

    def __init__(self, upstream):
        import http.server
        self.delay = 0.0
        self.paths = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _fwd(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                if self.command == "GET":
                    outer.paths.append(self.path.split("?", 1)[0])
                time.sleep(outer.delay)
                req = urllib.request.Request(upstream + self.path, data=body, method=self.command)
                for k, v in self.headers.items():
                    if k.lower() not in ("host", "content-length", "connection"):
                        req.add_header(k, v)
                try:
                    with urllib.request.urlopen(req, timeout=60) as r:
                        st, data, ct = r.status, r.read(), r.headers.get("Content-Type", "application/json")
                except urllib.error.HTTPError as e:
                    st, data, ct = e.code, e.read(), e.headers.get("Content-Type", "application/json")
                try:
                    self.send_response(st)
                    self.send_header("Content-Type", ct)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass  # the caller gave up (the budget case): nothing to answer

            do_GET = do_POST = do_PUT = _fwd

        self.port = _free_port()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# Part S's private decision-service: the minutes' read budget, set on its boot only (no shipped configuration sets it).
MINUTES_BUDGET_S = 6


def _minutes_speed(label, denv, refs):
    """S. The minutes' workflow reads run side by side, and a slow engine is refused within the read budget.

    Its own private decision-service on a fresh store and an OS-assigned port, booted from Part P's environment (every
    *_SERVICE_URL pinned, config the private config-service) with only the workflow moved to the slowed proxy."""
    print("== S. minutes reads side by side, within the read budget, through a slowed workflow ==")
    slow = _SlowWorkflow(denv["WORKFLOW_SERVICE_URL"])
    stmp = tempfile.mkdtemp(prefix="cm-speed-")
    sport = _free_port()
    senv = dict(denv, SERVER_PORT=str(sport), HELIX_DATA_DIR=stmp, WORKFLOW_SERVICE_URL=f"http://127.0.0.1:{slow.port}")
    sproc = None
    try:
        djar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
        sproc, up = _boot(djar, sport, senv, stmp, "decision-speed",
                          jvm=(f"-Dhelix.decision.committee-minutes.read-budget-seconds={MINUTES_BUDGET_S}",))
        check(f"S0 a private decision-service came up behind a slowed workflow (read budget {MINUTES_BUDGET_S} s)", up)
        if not up:
            return
        D = f"http://127.0.0.1:{sport}"
        st, m = _pcall(D, "POST", "/api/committee-meetings", {"committeeLabel": label, "meetingDate": next_date(), "chair": CHAIR})
        if not check("S0 a meeting opened on the private store", st == 200, (st, m)):
            return
        mid = m["id"]
        now = int(time.time() * 1000)
        with sqlite3.connect(os.path.join(stmp, "decision.db"), timeout=30) as db:
            for ref in refs:
                db.execute("INSERT INTO credit_decisions (amount, application_reference, below_hurdle, committee_label,"
                           " committee_mode, counterparty_name, created_at, quorum_required, raroc, rating_escalated,"
                           " require_coi_attestation, required_authority, routed_by, status, approval_gate_stage_key)"
                           " VALUES (300000000, ?, 0, ?, 1, 'Planted', ?, 2, 0.15, 0, 0, 'CREDIT_COMMITTEE', 'credit.ops',"
                           " 'PENDING_APPROVAL', 'APPROVAL')", (ref, label, now))
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{mid}/agenda/build", {"references": refs})
        added = [r for r, xs in answers_by_ref(b).items() if xs and xs[0].get("outcome") == "ADDED"]
        if not check(f"S0 all {len(refs)} planted items are on the agenda", sorted(added) == sorted(refs), (st, b)):
            return
        for who in (SEC, CHAIR):
            _pcall(D, "PUT", f"/api/committee-meetings/{mid}/attendance", {"attendee": who, "status": "PRESENT"})
        for step in ("start", "end"):
            st, b = _pcall(D, "POST", f"/api/committee-meetings/{mid}/{step}")
            if not check(f"S0 the private meeting {step}s", st == 200, (st, b)):
                return

        # Every engine answer held 2 s. Each item makes two engine reads, one after the other (its gate, then the
        # gate's history: the round of record and every other round's votes, Round 2), so one after the other these
        # items take at least len(refs) x 2 reads x 2 s; side by side the whole draft is one item's two reads: about
        # 4 s. (The lane's one-read saving for an undecided item is not kept: Round 2's minutes need the history of
        # every item, decided or not. The gate is still read once per item, never twice.)
        slow.delay = 2.0
        del slow.paths[:]
        t0 = time.monotonic()
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{mid}/minutes/draft")
        took = time.monotonic() - t0
        serial = len(refs) * 2 * slow.delay
        check(f"S1 the draft over {len(refs)} items with every engine read held 2 s answers 200 in {took:.1f} s,"
              f" under half of the {serial:.0f} s the reads take one after the other (and at least one held read)",
              st == 200 and 2 * slow.delay <= took < serial / 2, (st, round(took, 1), b if st != 200 else None))
        asked = list(slow.paths)
        per_ref = {r: (sum(x.endswith(f"/instances/{r}/approval-gates/APPROVAL") for x in asked),
                       sum(x.endswith(f"/instances/{r}/approval-gates/APPROVAL/history") for x in asked)) for r in refs}
        check(f"S1 two engine reads per item, its gate once and its history once, no second read of the same gate"
              f" ({len(asked)} for {len(refs)} items)",
              len(asked) == 2 * len(refs) and all(v == (1, 1) for v in per_ref.values()), (asked, per_ref))

        # Every engine answer held 10 s, beyond the budget: refused 503 at the budget, nothing written.
        slow.delay = 10.0
        t0 = time.monotonic()
        st, b2 = _pcall(D, "POST", f"/api/committee-meetings/{mid}/minutes/draft")
        took = time.monotonic() - t0
        check(f"S2 an engine slower than the read budget: 503 MINUTES_READS_TIMED_OUT in {took:.1f} s (budget"
              f" {MINUTES_BUDGET_S} s, every read held 10 s)",
              code(st, b2, 503, "MINUTES_READS_TIMED_OUT") and MINUTES_BUDGET_S <= took < 9.5, (st, round(took, 1), b2))
        slow.delay = 0.0
        _, v = _pcall(D, "GET", f"/api/committee-meetings/{mid}")
        check("S2 the refused draft wrote nothing (still one minutes version, a DRAFT)",
              isinstance(v, dict) and [x["version"] for x in v.get("minutes", [])] == [1], (v or {}).get("minutes"))
    finally:
        if sproc is not None and sproc.poll() is None:
            sproc.terminate()
            try:
                sproc.wait(timeout=60)
            except Exception:  # noqa: BLE001
                sproc.kill()
        slow.close()


# ====================================================================================================== main

def cleanup():
    if POLICY_TOUCHED[0]:
        try:
            policy_set(POLICY_TOUCHED[0])
        except Exception as e:  # noqa: BLE001
            print("  WARN could not restore the policy:", e)
    for mid in OPENED:
        st, m = call("GET", f"{MT}/{mid}")
        if st != 200 or not isinstance(m, dict):
            continue
        if m["status"] == "SCHEDULED":
            call("POST", f"{MT}/{mid}/cancel", {"reason": "e2e cleanup"}, actor=m["secretary"])
        elif m["status"] == "IN_SESSION":
            call("POST", f"{MT}/{mid}/end", actor=m["secretary"])


def main():
    print(f"== e2e_committee_meetings: gateway {K.GW} ==", flush=True)
    label = None
    try:
        label = part_a()
    except K.Abort:
        check("Part A ran to completion", False, "aborted on a setup step (see ERROR above)")
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Part A ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        cleanup()
    if label:
        try:
            part_p(label)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check("Part P ran to completion", False, f"{type(e).__name__}: {e}")
    return K.summary("e2e_committee_meetings")


if __name__ == "__main__":
    sys.exit(main())
