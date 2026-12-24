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

Part P (policy-read refusals) boots a PRIVATE config-service over a sqlite3 backup of the live config store and a
PRIVATE decision-service over a FRESH data directory, on OS-assigned ports (its config URL on the private config,
every other *_SERVICE_URL on the shared stack), and plants each case by SQL in the private stores only:
COMMITTEE_MEETING_POLICY_NOT_STATED / _NOT_GLOBAL / _INVALID, NO_ENGINE_GATE, NO_COMMITTEE_LABEL, and config
unreachable (502).
"""
import datetime
import hashlib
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

    print("== A4. the agenda: exact membership and reasons ==")
    st, mo = open_meeting(label)
    must(st, mo, "open the other meeting")
    must(*build(mo["id"], [d5]), "agenda of the other meeting")
    st, b = build(mid, [d1, d2, d3, d4, d5, dU, d9], actor=CHAIR)
    check("A4 an agenda build by someone other than the secretary is 403", st == 403, (st, b))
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
    must(*attend(mid, MEMBER, "PRESENT"), "a second member present")
    must(*attend(mid, "demo.user", "ABSENT"), "an absent member")
    # The secretary (credit.officer holds CREDIT_OFFICER, a COMMITTEE_VOTE role) and the router (credit.ops, the gate's
    # excludedActor) recorded PRESENT must still not count as eligible.
    must(*attend(mid, SEC, "PRESENT"), "the secretary present")
    must(*attend(mid, "credit.ops", "PRESENT"), "the router present")
    st, v = call("GET", f"{MT}/{mid}")
    it1 = next(i for i in v["items"] if i["applicationReference"] == d1)
    check("A5 two eligible members present (the secretary and the router excluded): QUORUM_PRESENT",
          it1["eligiblePresent"] == 2 and it1["quorumStatement"] == "QUORUM_PRESENT"
          and sorted(it1["eligiblePresentNames"]) == sorted([CHAIR, MEMBER])
          and SEC not in it1["eligiblePresentNames"] and "credit.ops" not in it1["eligiblePresentNames"], it1)
    check("A5 ... the router is the gate's excluded actor", it1["gate"].get("excludedActor") == "credit.ops", it1["gate"])
    check("A5 ... and still nothing moved", frozen([d1, d9]) == before)
    att = {a["attendee"]: a for a in v["attendance"]}
    check("A5 the roles at record are kept with the attendance",
          "CRO" in (att.get(CHAIR, {}).get("rolesAtRecord") or []), att)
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


def _boot(jar, port, env, data, name):
    log = open(os.path.join(data, f"{name}.log"), "w")
    proc = subprocess.Popen(["java", "-Xmx384m", "-jar", jar], env=env, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
    for _ in range(240):
        if proc.poll() is not None:
            return proc, False
        if _pcall(f"http://127.0.0.1:{port}", "GET", "/actuator/health", actor=None)[0] == 200:
            return proc, True
        time.sleep(1)
    return proc, False


def part_p(label):
    # Two real committee deals for the quorum case: their engine gates (quorum 2) are read live from the shared workflow.
    qhi, dh = deal("CmQuorumHi", 300_000_000)
    qlo, dl = deal("CmQuorumLo", 300_000_000)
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
        dproc, dup = _boot(djar, dport, denv, dtmp, "decision")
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

        _minutes_speed(label, denv, dtmp, [qhi, qlo, sp1, sp2])

        def plant(sql, args=()):
            with sqlite3.connect(cdb, timeout=30) as db:
                db.execute(sql, args)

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
        check("P6 the refused opens recorded nothing (one meeting on the private store)",
              isinstance(lst, list) and len(lst) == 1, lst)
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
    """A loopback proxy to the shared workflow-service that holds every answer for `delay` seconds."""

    def __init__(self, upstream):
        import http.server
        self.delay = 0.0
        self.reads = 0
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _fwd(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                if self.command == "GET":
                    outer.reads += 1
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


def _minutes_speed(label, denv, dtmp, refs):
    """S. The minutes' workflow reads run side by side, and a slow engine is refused within the read budget."""
    print("== S. minutes reads side by side, within the read budget, through a slowed workflow ==")
    wf = os.environ.get("WORKFLOW_SERVICE_URL", "http://localhost:8089")
    slow = _SlowWorkflow(wf)
    stmp = tempfile.mkdtemp(prefix="cm-speed-")
    sport = _free_port()
    senv = dict(denv, SERVER_PORT=str(sport), HELIX_DATA_DIR=stmp,
                WORKFLOW_SERVICE_URL=f"http://127.0.0.1:{slow.port}",
                SPRING_APPLICATION_JSON=json.dumps({"helix.decision.committee-minutes.read-budget-seconds": 6}))
    sproc = None
    try:
        djar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
        sproc, up = _boot(djar, sport, senv, stmp, "decision-speed")
        check("S0 a private decision-service came up behind a slowed workflow (read budget 6 s)", up)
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

        # Every engine answer held 2 s. One after the other, these items would take at least
        # len(refs) x 2 reads x 2 s (the gate read twice per undecided item before this change); side by side the
        # whole draft is one item's reads: about 2 s.
        slow.delay, slow.reads = 2.0, 0
        t0 = time.monotonic()
        st, b = _pcall(D, "POST", f"/api/committee-meetings/{mid}/minutes/draft")
        took = time.monotonic() - t0
        serial = len(refs) * 2 * slow.delay
        check(f"S1 the draft over {len(refs)} items with every engine read held 2 s answers 200 in {took:.1f} s,"
              f" under half of the {serial:.0f} s the reads take one after the other",
              st == 200 and took < serial / 2, (st, round(took, 1), b if st != 200 else None))
        check(f"S1 one engine read per undecided item, no second read of the same gate ({slow.reads} for {len(refs)})",
              slow.reads == len(refs), slow.reads)

        # Every engine answer held 10 s, beyond the 6 s budget: refused 503 at the budget, nothing written.
        slow.delay = 10.0
        t0 = time.monotonic()
        st, b2 = _pcall(D, "POST", f"/api/committee-meetings/{mid}/minutes/draft")
        took = time.monotonic() - t0
        check(f"S2 an engine slower than the read budget: 503 MINUTES_READS_TIMED_OUT in {took:.1f} s (budget 6 s,"
              " every read held 10 s)", code(st, b2, 503, "MINUTES_READS_TIMED_OUT") and took < 9.5,
              (st, round(took, 1), b2))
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
