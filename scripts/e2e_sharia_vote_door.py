#!/usr/bin/env python3
"""
Theme T, week 4 (T1a): the workflow engine takes a vote on a stage declared SHARIA_BOARD_VOTE only from the listed
SERVICE recorder (decision-service), on behalf of a named scholar.

Runs on a PRIVATE stack (scripts/_islamic_fixture.py over _ai_safety_harness.Stack, OS-assigned ports), driven through
its private gateway.

  - a direct engine vote by a scholar, by an unlisted SERVICE principal and by an AI agent is 403
    SHARIA_VOTE_THROUGH_DECISION_ONLY naming the decision door, and no row is written;
  - the listed recorder without onBehalfOf is 400; on behalf of a non-person, or of a person without SHARIA_BOARD, 403;
  - a decision opinion lands on the engine with approver = the scholar, approverType HUMAN, recordedBy =
    system.decision-service (also on the WORKFLOW_APPROVAL_RECORDED event detail) and counts;
  - a committee stage is byte-identical (a committee member's vote lands with no recordedBy) and onBehalfOf there is
    400 ON_BEHALF_NOT_ACCEPTED, from the recorder and from a person alike;
  - a week-3 direct vote (a row planted with recorded_by NULL) still reads as an uncounted engine vote;
  - the rating, pricing and capital rows are byte-identical across every act.

Run:  python3 scripts/e2e_sharia_vote_door.py        (needs the jars: mvn -DskipTests clean package)
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _islamic_fixture as F  # noqa: E402
from _islamic_fixture import SCHOLARS, msg, g, must, verdict, convene, opine, route, figures  # noqa: E402

R = H.Results()
AI_AGENT = "agent.sharia-drafter"


def check(name, cond, detail=""):
    R.check(name, cond, detail)


def gate(ref, stage="SHARIA_REVIEW"):
    st, gv = g("GET", f"/workflow/api/workflow/instances/{ref}/approval-gates/{stage}", actor="credit.ops")
    return gv if st == 200 and isinstance(gv, dict) else {}


AI_SCHOLAR = "ai.sharia-scholar.e2e"


def approvers(ref, stage="SHARIA_REVIEW"):
    return [a.get("approver") for a in gate(ref, stage).get("recordedApprovals") or []]


def rec(ref, actor, body, stage="SHARIA_REVIEW"):
    return g("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates/{stage}/record", body, actor=actor)


def run():
    stack = F.boot("sharia-vote-door")
    F.bind(stack, check)
    try:
        F.setup()
        F.seed_actor(AI_AGENT, "An AI drafting agent (e2e)", ["AI_AGENT"])
        # A non-person that DOES hold SHARIA_BOARD: only the principal-kind check can refuse it, not the role check.
        F.seed_actor(AI_SCHOLAR, "An AI agent holding SHARIA_BOARD (e2e)", ["AI_AGENT", "SHARIA_BOARD"])
        for svc in ("decision", "workflow"):
            H.call(stack.url(svc), "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")
        F.sign_islamic_packs()
        ref = F.islamic_deal("VoteDoor")
        before = figures(ref)
        must(*convene(ref), "convene")

        print("\n-- [T1a] direct engine votes on the Sharia stage --")
        body = {"outcome": "APPROVE", "rationale": "straight on the engine"}
        for who, label in ((SCHOLARS[0], "a scholar"), ("system.risk-service", "an unlisted SERVICE principal"),
                           (AI_AGENT, "an AI agent")):
            st, b = rec(ref, who, body)
            check(f"[T1a] {label} ({who}) voting straight on the engine is 403 SHARIA_VOTE_THROUGH_DECISION_ONLY, naming "
                  "the decision door", st == 403 and "SHARIA_VOTE_THROUGH_DECISION_ONLY" in msg(b)
                  and f"/decision/api/sharia/{ref}/opinions" in msg(b), f"{st} {msg(b)[:300]}")
        st, b = rec(ref, SCHOLARS[0], dict(body, onBehalfOf=SCHOLARS[1]))
        check("[T1a] ...and a scholar cannot record on another's behalf either (403)",
              st == 403 and "SHARIA_VOTE_THROUGH_DECISION_ONLY" in msg(b), f"{st} {msg(b)[:200]}")
        check("[T1a] none of them wrote a row on the engine's gate", approvers(ref) == [], str(approvers(ref)))

        print("\n-- [T1a] the listed recorder --")
        st, b = rec(ref, F.RECORDER, body)
        check("[T1a] the listed recorder without onBehalfOf is 400", st == 400 and "onBehalfOf" in msg(b),
              f"{st} {msg(b)[:200]}")
        st, b = rec(ref, F.RECORDER, dict(body, onBehalfOf="system.e2e"))
        check("[T1a] on behalf of a non-person it is 403 by the principal-kind check ('is not a person')",
              st == 403 and "is not a person" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = rec(ref, F.RECORDER, dict(body, onBehalfOf=AI_AGENT))
        check("[T1a] on behalf of an AI agent it is 403 by the principal-kind check ('is not a person')",
              st == 403 and "is not a person" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = rec(ref, F.RECORDER, dict(body, onBehalfOf=AI_SCHOLAR))
        check("[T1a] on behalf of an AI agent that HOLDS SHARIA_BOARD it is still 403 'is not a person' (the role "
              "check cannot be what refuses it)", st == 403 and "is not a person" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = rec(ref, F.RECORDER, dict(body, onBehalfOf="credit.officer"))
        check("[T1a] on behalf of a person without SHARIA_BOARD it is 403 (sharia-board-vote, checked on the scholar)",
              st == 403 and "sharia-board-vote" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = rec(ref, F.RECORDER, dict(body, onBehalfOf=F.CONVENER))
        check("[T1a] on behalf of the convener (the gate's excluded actor) it is 403", st == 403, f"{st} {msg(b)[:200]}")
        check("[T1a] ...and still nothing is written", approvers(ref) == [], str(approvers(ref)))

        print("\n-- [T1a] a decision opinion lands through the door and counts --")
        st, b = opine(ref, SCHOLARS[0])
        row = next((a for a in gate(ref).get("recordedApprovals") or [] if a.get("approver") == SCHOLARS[0]), {})
        v = verdict(ref)
        check("[T1a] the opinion lands with approver = the scholar, approverType HUMAN, recordedBy = "
              "system.decision-service, and counts (1 of 2, nothing uncounted)",
              st == 200 and row.get("approverType") == "HUMAN" and row.get("recordedBy") == F.RECORDER
              and v.get("approvals") == 1 and not v.get("uncountedEngineVotes"), f"{st} {row} {msg(v)[:300]}")
        ev = [e for e in H.audit(stack, "workflow", "WorkflowInstance", ref)
              if e.get("eventType") == "WORKFLOW_APPROVAL_RECORDED"]
        det = (ev[0].get("detail") or {}) if ev else {}
        check("[T1a] the engine's WORKFLOW_APPROVAL_RECORDED names the scholar as actor and the recorder in its detail",
              bool(ev) and str(ev[0].get("actor")) == SCHOLARS[0] and det.get("recordedBy") == F.RECORDER,
              str(ev[:1])[:400])
        st, b = rec(ref, F.RECORDER, dict(body, onBehalfOf=SCHOLARS[0]))
        check("[T1a] one vote per person: a second vote on the scholar's behalf is 403", st == 403, f"{st} {msg(b)[:200]}")

        print("\n-- [T1a] a week-3 direct vote (recorded_by NULL) stays uncounted --")
        db = sqlite3.connect(os.path.join(stack.data_dir, "workflow.db"), timeout=30)
        try:
            cols = [r[1] for r in db.execute("PRAGMA table_info(workflow_approvals)")]
            src = db.execute("SELECT * FROM workflow_approvals WHERE approver = ? ORDER BY id DESC LIMIT 1",
                             (SCHOLARS[0],)).fetchone()
            row = dict(zip(cols, src))
            row.pop("id", None)
            row.update(approver=SCHOLARS[2], recorded_by=None, rationale="week-3 direct vote (planted)")
            db.execute(f"INSERT INTO workflow_approvals ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
                       list(row.values()))
            db.commit()
        finally:
            db.close()
        v = verdict(ref)
        unc = [u.get("voter") for u in v.get("uncountedEngineVotes") or []]
        check("[T1a] the planted week-3 vote reads uncountedEngineVotes and the review stays 1 of 2",
              unc == [SCHOLARS[2]] and v.get("approvals") == 1 and v.get("status") == "IN_REVIEW", msg(v)[:400])
        st, b = route(ref)
        check("[T1a] ...so routing stays 409 SHARIA_APPROVAL_REQUIRED", st == 409 and "SHARIA_APPROVAL_REQUIRED" in msg(b),
              f"{st} {msg(b)[:200]}")
        must(*opine(ref, SCHOLARS[1]), "second opinion")
        check("[T1a] the second opinion through decision-service approves (APPROVED)",
              verdict(ref).get("status") == "APPROVED", "")
        check("[T1a] the rating, pricing and capital rows are byte-identical across every act", figures(ref) == before, "")

        print("\n-- [T1a] a committee stage is byte-identical --")
        conv = F.islamic_deal("VoteDoorConv", ftype="TERM_LOAN", amount=12_000_000, scale=0.05)
        st, d = route(conv)
        armed = gate(conv, "APPROVAL").get("armed")
        st1, b1 = rec(conv, F.RECORDER, {"outcome": "APPROVE", "rationale": "x", "onBehalfOf": "cro"}, stage="APPROVAL")
        st2, b2 = rec(conv, "cro", {"outcome": "APPROVE", "rationale": "x", "onBehalfOf": "credit.committee"},
                      stage="APPROVAL")
        check("[T1a] onBehalfOf on a committee gate is 400 ON_BEHALF_NOT_ACCEPTED, from the recorder and a person alike",
              st == 200 and armed is True and st1 == 400 and "ON_BEHALF_NOT_ACCEPTED" in msg(b1)
              and st2 == 400 and "ON_BEHALF_NOT_ACCEPTED" in msg(b2),
              f"route {st} armed {armed}; {st1} {msg(b1)[:200]}; {st2} {msg(b2)[:200]}")
        st3, b3 = rec(conv, "cro", {"outcome": "APPROVE", "rationale": "committee vote on the engine"},
                      stage="APPROVAL")
        crow = next((a for a in gate(conv, "APPROVAL").get("recordedApprovals") or [] if a.get("approver") == "cro"), {})
        check("[T1a] a committee member's vote on the committee gate lands as before, with no recordedBy",
              st3 == 200 and crow.get("approverType") == "HUMAN" and crow.get("recordedBy") is None,
              f"{st3} {msg(b3)[:200]} {crow}")
        st4, b4 = rec(conv, F.RECORDER, {"outcome": "APPROVE", "rationale": "x"}, stage="APPROVAL")
        check("[T1a] ...and decision-service's own principal is refused there as before (403: human-gated)",
              st4 == 403 and "SHARIA_VOTE" not in msg(b4), f"{st4} {msg(b4)[:200]}")
    finally:
        stack.stop()


if __name__ == "__main__":
    try:
        run()
    except Exception as e:  # a setup failure is a failure, never a silent pass
        R.check(f"suite ran to the end ({type(e).__name__})", False, str(e)[:600])
    print(f"\n{R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)
