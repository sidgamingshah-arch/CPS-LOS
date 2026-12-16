"""The smaller findings from the functional review, pinned where they broke.

Each of these is bounded and had a workaround; together they are most of what a
pilot user would report on day one.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import cam.services.master_config.main as masters
import cam.services.orchestration.main as orch
import cam.services.output.main as output
from cam.services.output.main import _session_is_open
from tests.conftest import make_user_headers
from tests.test_orchestration import wired  # noqa: F401  (fixture)

ADMIN1 = make_user_headers("admin1", ["business_admin"])
ADMIN2 = make_user_headers("admin2", ["business_admin"])
ANALYST1 = make_user_headers("analyst1", ["analyst"])


# ---- one analyst, two tabs -------------------------------------------------

class _Head:
    def __init__(self, client: str = "", author: str = "analyst1"):
        self.source = "manual"
        self.name = None
        self.created_by = author
        self.created_by_client = client
        self.created_at = datetime.utcnow()
        self.updated_at = datetime.utcnow()


def test_two_tabs_of_one_analyst_are_two_writers():
    """The editing session was keyed on the AUTHOR, and the extend branch does
    not advance `current_version_no` — so both tabs passed the optimistic-lock
    check and the later save silently discarded the earlier paragraph, with no
    conflict and no version. ADR-0021 closed this in the time dimension."""
    head = _Head(client="tab-a")
    assert _session_is_open(head, "analyst1", None, "tab-a") is True
    assert _session_is_open(head, "analyst1", None, "tab-b") is False
    # ...and a DIFFERENT analyst is still a different writer, as before
    assert _session_is_open(head, "analyst2", None, "tab-a") is False


def test_a_caller_that_sends_no_client_id_behaves_as_it_did():
    """Back-compat in both directions: a client written before this, and a head
    row written before the column existed."""
    assert _session_is_open(_Head(client="tab-a"), "analyst1", None, "") is True
    assert _session_is_open(_Head(client=""), "analyst1", None, "tab-b") is True


def test_a_named_version_still_always_appends():
    assert _session_is_open(_Head(client="tab-a"), "analyst1", "milestone", "tab-a") is False


# ---- two admins on the settings tab ---------------------------------------

def test_two_business_admins_no_longer_silently_revert_each_other():
    """The PUT sends all fourteen values from the snapshot loaded on mount and
    applied them unconditionally — no version column, no If-Match, no 409. These
    govern which agents run, the consistency scope, the retrieval mode and the
    concurrency for every memo in the bank."""
    with TestClient(masters.app) as c:
        first = c.get("/api/masters/settings", headers=ADMIN1).json()
        rev = first["_rev"]
        assert rev

        # admin2 saves against the same revision, and wins
        assert c.put("/api/masters/settings", headers=ADMIN2,
                     json={"rag_top_k": 9, "rev": rev}).status_code == 200

        # admin1's screen still holds the stale revision
        stale = c.put("/api/masters/settings", headers=ADMIN1,
                      json={"rag_top_k": 3, "rev": rev})
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == "stale_settings"
        # and nothing was applied
        assert c.get("/api/masters/settings", headers=ADMIN1).json()["rag_top_k"] == 9

        # re-reading gives a revision that works
        fresh = c.get("/api/masters/settings", headers=ADMIN1).json()["_rev"]
        assert fresh != rev
        assert c.put("/api/masters/settings", headers=ADMIN1,
                     json={"rag_top_k": 3, "rev": fresh}).status_code == 200


def test_a_caller_that_sends_no_revision_still_works():
    """Last write wins, exactly as before — so nothing that predates this
    breaks."""
    with TestClient(masters.app) as c:
        assert c.put("/api/masters/settings", headers=ADMIN1,
                     json={"rag_top_k": 5}).status_code == 200


# ---- the reconcile pass and its parties ------------------------------------

def test_the_reconcile_contract_is_keyed_on_the_party_not_just_the_code():
    """A per-entity section is one block per party. Keyed on `section_code`
    alone, `by_code` kept only the last party's block: one party's text was
    re-drafted to resolve figures that legitimately differ because they belong
    to different obligors, and every sibling had no consistency verdict at all.
    """
    from cam.services.genai import main as genai

    request = {"sections": [
        {"section_code": "7", "name": "Financial Analysis",
         "subject_name": "Obligor A", "content": "Leverage 4.1x", "figures": []},
        {"section_code": "7", "name": "Financial Analysis",
         "subject_name": "Obligor B", "content": "Leverage 5.6x", "figures": []},
        {"section_code": "3", "name": "Executive Summary",
         "subject_name": "", "content": "...", "figures": []},
    ]}
    reply = {"sections": [
        {"section_code": "7", "subject": "Obligor B", "consistent": False,
         "issues": ["leverage disagrees with section 3"], "guidance": "restate it"},
    ]}
    out = genai._reconcile_verdicts(request, reply)          # type: ignore[attr-defined]
    by_ref = {(v["section_code"], v["subject"]): v for v in out}
    assert len(out) == 3                                      # one per BLOCK
    assert by_ref[("7", "Obligor B")]["consistent"] is False
    assert by_ref[("7", "Obligor A")]["consistent"] is True   # not collapsed
    assert by_ref[("3", "")]["consistent"] is True


def test_a_reply_that_drops_the_subject_resolves_only_where_it_is_unambiguous():
    """A section with one block is fine; on a per-entity section, guessing which
    party the model meant is how a sibling's block gets re-drafted for somebody
    else's figure."""
    from cam.services.genai import main as genai

    one_block = {"sections": [{"section_code": "3", "name": "x", "subject_name": "",
                               "content": "y", "figures": []}]}
    out = genai._reconcile_verdicts(
        one_block, {"sections": [{"section_code": "3", "consistent": False,
                                  "issues": ["z"], "guidance": "fix"}]})
    assert out[0]["consistent"] is False

    two_blocks = {"sections": [
        {"section_code": "7", "name": "x", "subject_name": "A", "content": "y", "figures": []},
        {"section_code": "7", "name": "x", "subject_name": "B", "content": "y", "figures": []}]}
    out = genai._reconcile_verdicts(
        two_blocks, {"sections": [{"section_code": "7", "consistent": False,
                                   "issues": ["z"], "guidance": "fix"}]})
    assert all(v["consistent"] for v in out), "an ambiguous verdict must not be applied"


# ---- a second regeneration of the same section -----------------------------

def test_regenerating_a_section_already_being_regenerated_is_refused(wired,
                                                                     analyst_headers,
                                                                     monkeypatch):
    """Its sibling `retry` refuses an in-flight section; this did not, and the
    only guard was client-local and released itself after 120s while the first
    job was still running — two agent pipelines, two bills, and the visible text
    is whichever finished last."""
    from tests.test_orchestration import _create_run
    from cam.services.orchestration import worker

    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        state = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        assert state["cam_id"], "the run must have handed off to have a memo to regenerate"
        code = state["sections"][0]["section_code"]

        first = c.post(f"/api/runs/{run['id']}/sections/{code}/regenerate",
                       headers=analyst_headers)
        assert first.status_code == 202, first.text
        again = c.post(f"/api/runs/{run['id']}/sections/{code}/regenerate",
                       headers=analyst_headers)
        assert again.status_code == 409, again.text
        assert "already being regenerated" in again.text

        # once it has run, a fresh one is allowed again
        worker.drain()
        third = c.post(f"/api/runs/{run['id']}/sections/{code}/regenerate",
                       headers=analyst_headers)
        assert third.status_code == 202, third.text


# ---- cancelling a run, withdrawing a transaction, removing a draft memo ----

def test_a_run_can_be_stopped_and_is_never_delivered_afterwards(wired,
                                                                analyst_headers):
    """An analyst who picked the wrong template paid for ~28 sections, held one
    of two concurrency slots while every one of them drafted, and landed a
    permanent second CAM on the case."""
    from tests.test_orchestration import _create_run
    from cam.services.orchestration import worker

    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        stop = c.post(f"/api/runs/{run['id']}/cancel", headers=analyst_headers)
        assert stop.status_code == 202, stop.text
        assert stop.json()["sections_not_started"] > 0

        state = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        assert state["status"] == "cancelled"
        # cancelling twice is a conflict, not a silent no-op
        assert c.post(f"/api/runs/{run['id']}/cancel",
                      headers=analyst_headers).status_code == 409

        # nothing further is claimed, and the memo is never handed over — not by
        # the worker, not by the self-healing sweep, and not by the button
        worker.drain()
        assert worker.deliver_undelivered_runs() == 0
        after = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        assert after["cam_id"] is None
        refused = c.post(f"/api/runs/{run['id']}/deliver", headers=analyst_headers)
        assert refused.status_code == 409
        assert "cancelled" in refused.text


def test_a_signed_memo_is_never_removed_and_a_draft_can_be():
    from tests.test_output_service import create_cam

    with TestClient(output.app) as c:
        draft = create_cam(c, created_by="analyst1")
        signed = create_cam(c, created_by="analyst1")
        c.post(f"/api/cams/{signed['id']}/finalise", headers=ANALYST1)

        assert c.delete(f"/api/cams/{signed['id']}",
                        headers=ANALYST1).status_code == 409
        assert c.delete(f"/api/cams/{draft['id']}",
                        headers=ANALYST1).status_code == 204
        assert c.get(f"/api/cams/{draft['id']}", headers=ANALYST1).status_code == 404
        # and the one it was recorded as superseding is untouched
        assert c.get(f"/api/cams/{signed['id']}", headers=ANALYST1).status_code == 200
