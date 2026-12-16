"""The review half of the memo lifecycle, which no dashboard could see.

Generation is measured in the orchestration service and review happens in this
one, so the portfolio dashboard's headline was a median DRAFT time of eighteen
seconds while the weeks a memo then spends on a reviewer's desk appeared nowhere.

Three things this aggregate exists to answer, each tested here:
  - how much of the signed text a human actually wrote (`SectionVersion.source`);
  - how long review really took, split into waiting and working;
  - which runs produced a memo that was FINALISED — orchestration holds `cam_id`
    but no CAM status, so it cannot ask that alone.

Two ways a rate computed from this data would mislead, both pinned:
  - counting `_gaps` and `_deviations`, which no edit path accepts, as
    machine-written-and-untouched;
  - pooling the twelve fixed-format sections with the narrative ones, when their
    prompts REQUIRE a human to supply figures the sources did not evidence.

And one performance contract: `SectionVersion.content` holds the whole memo
corpus, so a query that selects it would read every draft of every section to
count four labels. The test asserts the endpoint never does.
"""
from __future__ import annotations

import io
import uuid

import pytest
from fastapi.testclient import TestClient

import cam.services.output.main as output
from cam.services.output import lifecycle
from cam.services.output.models import Suggestion
from tests.conftest import make_service_headers, make_user_headers

ADMIN = make_user_headers("admin1", ["business_admin"])
ANALYST = make_user_headers("analyst1", ["analyst"])
ANALYST2 = make_user_headers("analyst2", ["analyst"])
REVIEWER = make_user_headers("reviewer1", ["reviewer"])
AUDITOR = make_user_headers("auditor1", ["auditor"])
IT = make_user_headers("itadmin", ["it_admin"])
SVC = make_service_headers("orchestration")


@pytest.fixture
def client():
    with TestClient(output.app) as c:
        yield c


def make_cam(client, created_by: str = "analyst1", sections=None) -> dict:
    body = {
        "case_id": str(uuid.uuid4()), "run_id": str(uuid.uuid4()),
        "title": "CAM — Lifecycle Test Ltd", "template_key": "ca-full-review",
        "created_by": created_by,
        "sections": sections or [
            {"section_code": "p1_credit_summary", "name": "Credit Summary", "order": 1,
             "content": "Machine prose.", "fixed_format": False, "generated": True},
            {"section_code": "p1_group_credit_appetite", "name": "Group Credit Appetite",
             "order": 2, "content": "| a | b |\n|---|---|\n| 1 | 2 |",
             "fixed_format": True, "generated": True},
            {"section_code": "_gaps", "name": "Data Gaps", "order": 98,
             "content": "- Missing: sanction letter", "fixed_format": True,
             "generated": True},
            {"section_code": "_deviations", "name": "Policy & RAC Deviations",
             "order": 99, "content": "None identified.", "fixed_format": True,
             "generated": True},
        ],
    }
    r = client.post("/api/cams", json=body, headers=SVC)
    assert r.status_code == 201, r.text
    return r.json()


def edit(client, cam, code: str, text: str, headers=ANALYST):
    section = next(s for s in cam["sections"] if s["section_code"] == code)
    r = client.put(f"/api/cams/{cam['id']}/sections/{section['id']}",
                   json={"content": text, "version_name": f"edit of {code}",
                         "base_version_no": section["current_version_no"]},
                   headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def lifecycle_for(client, cam_id, headers=ADMIN, **params):
    r = client.get("/api/cams/lifecycle", headers=headers, params=params or None)
    assert r.status_code == 200, r.text
    body = r.json()
    row = next((c for c in body["cams"] if c["cam_id"] == cam_id), None)
    assert row is not None, f"{cam_id} not in the window: {[c['cam_id'] for c in body['cams']]}"
    return body, row


# --------------------------------------------------- who wrote the signed text
def test_a_generated_memo_reports_no_human_hand(client):
    cam = make_cam(client)
    _body, row = lifecycle_for(client, cam["id"])
    assert row["head_sources"]["generated"] == 4
    assert row["head_sources"]["manual"] == 0
    assert row["sections_touched_by_hand"] == 0
    assert row["status"] == "draft"


def test_an_edited_section_is_attributed_to_the_hand_that_wrote_it(client):
    cam = make_cam(client)
    edit(client, cam, "p1_credit_summary", "A person wrote this instead.")
    _body, row = lifecycle_for(client, cam["id"])
    assert row["head_sources"]["manual"] == 1
    assert row["head_sources"]["generated"] == 3
    assert row["sections_touched_by_hand"] == 1
    # the generated version is still counted in the history, which is how
    # "was this ever machine-written" stays answerable after an edit
    assert row["version_sources"]["generated"] == 4
    assert row["version_sources"]["manual"] == 1
    assert row["versions_total"] == 5


def test_the_run_id_is_carried_so_orchestration_can_join_on_it(client):
    """`Run` holds `cam_id` but no CAM status, so "of the memos we FINALISED"
    is not a question the orchestration service can ask by itself."""
    cam = make_cam(client)
    _body, row = lifecycle_for(client, cam["id"])
    assert row["run_id"] == cam["run_id"] and row["case_id"] == cam["case_id"]
    assert row["status"] in ("draft", "final")


# ------------------------------------------------ the two ways it would mislead
def test_the_auto_generated_sections_are_never_counted_as_untouched(client):
    """`_gaps` and `_deviations` are refused by every edit path, so counting them
    as machine-written-and-never-touched pads the denominator with sections no
    human was permitted to write."""
    cam = make_cam(client)
    _body, row = lifecycle_for(client, cam["id"])
    assert row["sections"] == 4
    assert row["editable_sections"] == 2, "the two auto sections must not be editable"

    kinds = {(r["section_code"], r["kind"]) for r in _body["by_section_code"]}
    assert ("_gaps", "auto") in kinds and ("_deviations", "auto") in kinds
    for r in _body["by_section_code"]:
        if r["kind"] == "auto":
            assert r["cams_touched_by_hand"] == 0
            assert r["head_written_by_hand"] == 0


def test_fixed_format_sections_are_reported_apart_from_narrative_ones(client):
    """Twelve of the twenty-six sections instruct the model to write
    `[not provided]` rather than invent a figure, so an analyst typing a real ORR
    by hand is the system working. Pooled with narrative sections they would rank
    worst forever, and a "worst prompts" list would be sorted by design intent."""
    cam = make_cam(client)
    edit(client, cam, "p1_group_credit_appetite", "| a | b |\n|---|---|\n| 9 | 9 |")
    body, row = lifecycle_for(client, cam["id"])

    # THIS memo: the fixed-format section was hand-written, the narrative one not
    assert row["head_sources"]["manual"] == 1
    assert row["sections_touched_by_hand"] == 1

    # the roll-up spans the whole WINDOW, so assert the SPLIT rather than counts —
    # every other memo in the window contributes to the same section codes
    by_code = {(r["section_code"], r["kind"]) for r in body["by_section_code"]}
    assert ("p1_group_credit_appetite", "fixed_format") in by_code
    assert ("p1_credit_summary", "narrative") in by_code
    kinds_of_that_code = {k for (c, k) in by_code if c == "p1_group_credit_appetite"}
    assert kinds_of_that_code == {"fixed_format"}, kinds_of_that_code
    # a consumer can therefore compute a rate over narrative sections alone
    narrative = [r for r in body["by_section_code"] if r["kind"] == "narrative"]
    assert narrative and all(r["cams"] > 0 for r in narrative)


def test_every_section_row_publishes_its_own_denominator(client):
    """A share with no denominator is unreadable at seven runs, which is exactly
    the size of the environment this gets demonstrated in."""
    cam = make_cam(client)
    body, _row = lifecycle_for(client, cam["id"])
    for r in body["by_section_code"]:
        assert r["cams"] >= 1
        if r["cams"]:
            assert r["hand_written_share"] is not None


# ------------------------------------------------------------- the cycle times
def test_finalising_records_the_span_review_actually_took(client):
    cam = make_cam(client)
    edit(client, cam, "p1_credit_summary", "Reviewed and rewritten.")
    assert client.post(f"/api/cams/{cam['id']}/finalise",
                       headers=REVIEWER).status_code == 200
    body, row = lifecycle_for(client, cam["id"])
    assert row["status"] == "final" and row["finalised_at"]
    assert row["finalised_by"] == "reviewer1"
    # the three spans exist and are non-negative; wall-clock in a test is ~0ms,
    # so the assertion is on their PRESENCE and sign, not on a duration
    for key in ("draft_to_final_ms", "draft_to_first_touch_ms", "last_touch_to_final_ms"):
        assert row[key] is not None and row[key] >= 0, key
    assert row["first_touch_at"] and row["last_touch_at"]
    assert body["totals"]["finalised"] >= 1


def test_a_draft_has_no_finalisation_span(client):
    cam = make_cam(client)
    _body, row = lifecycle_for(client, cam["id"])
    assert row["draft_to_final_ms"] is None and row["finalised_at"] is None
    assert row["last_touch_to_final_ms"] is None


def test_a_memo_signed_with_no_human_edit_anywhere_is_counted(client):
    """The assurance question in one number: a finalised memo nobody edited is one
    the model wrote and a person only signed."""
    cam = make_cam(client)
    assert client.post(f"/api/cams/{cam['id']}/finalise",
                       headers=REVIEWER).status_code == 200
    body, row = lifecycle_for(client, cam["id"])
    assert row["sections_touched_by_hand"] == 0
    assert body["totals"]["finalised_with_no_human_edit"] >= 1


# ------------------------------------------------------------- the suggestions
def test_a_rejected_suggestion_is_counted_with_the_reviewer_s_reason(client):
    """The rejection REASON is the most useful text this payload carries — a
    reviewer's own words on why a proposal was wrong.

    The suggestion is written straight to the store rather than driven through the
    chat endpoint, which would reach the GenAI gateway over the network. What is
    under test is the aggregate, not the chat path.
    """
    cam = make_cam(client)
    section = next(s for s in cam["sections"]
                   if s["section_code"] == "p1_credit_summary")
    with output.SessionLocal() as db:
        db.add(Suggestion(cam_id=cam["id"], section_id=section["id"],
                          instruction="tighten this", proposed_content="shorter",
                          diff="", status="rejected", decided_by="reviewer1",
                          reject_reason="restates the table above it"))
        db.add(Suggestion(cam_id=cam["id"], section_id=section["id"],
                          instruction="add a total", proposed_content="with a total",
                          diff="", status="accepted", decided_by="reviewer1"))
        db.add(Suggestion(cam_id=cam["id"], section_id=section["id"],
                          instruction="still thinking", proposed_content="x",
                          diff="", status="pending"))
        db.commit()
    body, row = lifecycle_for(client, cam["id"])
    assert row["suggestions"] == {
        "pending": 1, "accepted": 1, "rejected": 1,
        "reject_reasons": ["restates the table above it"]}
    assert body["totals"]["suggestions"]["rejected"] >= 1


# ------------------------------------------------------------------ the gate
@pytest.mark.parametrize("headers,who", [(ADMIN, "business_admin"), (ANALYST, "analyst"),
                                         (AUDITOR, "auditor"), (SVC, "service")])
def test_the_dashboard_audience_can_read_it(client, headers, who):
    assert client.get("/api/cams/lifecycle", headers=headers).status_code == 200, who


def test_it_admin_holds_no_capability_that_opens_it(client):
    """it_admin holds neither analytics:read nor a memo capability, and this
    endpoint must not become the one place that leaks the book to them."""
    assert client.get("/api/cams/lifecycle", headers=IT).status_code == 403


def test_an_analyst_sees_only_their_own_memos(client):
    """Own-scoping is not optional here: the payload names who edited what, and an
    analyst comparing their edit rate with a colleague's is not what this is for."""
    mine = make_cam(client, created_by="analyst1")
    theirs = make_cam(client, created_by="analyst2")
    body = client.get("/api/cams/lifecycle", headers=ANALYST).json()
    ids = {c["cam_id"] for c in body["cams"]}
    assert body["scope"] == "own"
    assert mine["id"] in ids and theirs["id"] not in ids
    # ...and the unscoped audience sees both
    admin_ids = {c["cam_id"] for c in client.get("/api/cams/lifecycle",
                                                 headers=ADMIN).json()["cams"]}
    assert {mine["id"], theirs["id"]} <= admin_ids


# ----------------------------------------------------- the performance contract
def test_the_query_never_selects_section_content():
    """`SectionVersion.content` is the whole memo corpus. Selecting it to count
    four source labels would read every draft of every section into memory — the
    same trap the orchestration analytics endpoint documents avoiding."""
    import ast
    import inspect
    # The DOCSTRING names the field deliberately, to record that it is avoided —
    # so the assertion must read the CODE, not the prose about the code. Parsed
    # and the docstring node dropped, because a string replace on the raw source
    # does not match: inspect.getdoc() re-indents what it returns.
    tree = ast.parse(inspect.getsource(output.cams_lifecycle))
    fn = tree.body[0]
    if (fn.body and isinstance(fn.body[0], ast.Expr)
            and isinstance(fn.body[0].value, ast.Constant)):
        fn.body = fn.body[1:]
    body = ast.unparse(fn)
    assert "SectionVersion.content" not in body
    assert "select(SectionVersion)" not in body, "must name columns, not the model"
    # and it must not gather ids into an IN list, which outgrows SQLite's limit
    assert ".in_(" not in body, "reach the versions by JOIN, not by an id list"
    assert "SectionVersion.source" in body and "SectionVersion.version_no" in body


def test_the_window_is_bounded_and_validated(client):
    assert client.get("/api/cams/lifecycle?days=0", headers=ADMIN).status_code == 422
    assert client.get("/api/cams/lifecycle?days=99999", headers=ADMIN).status_code == 422
    body = client.get("/api/cams/lifecycle?days=1", headers=ADMIN).json()
    assert body["window_days"] == 1


def test_a_memo_outside_the_window_is_excluded(client):
    cam = make_cam(client)
    with output.SessionLocal() as db:
        from datetime import timedelta
        row = db.get(output.Cam, cam["id"])
        row.created_at = row.created_at - timedelta(days=400)
        db.commit()
    ids = {c["cam_id"] for c in client.get("/api/cams/lifecycle?days=90",
                                           headers=ADMIN).json()["cams"]}
    assert cam["id"] not in ids
    wide = {c["cam_id"] for c in client.get("/api/cams/lifecycle?days=3650",
                                            headers=ADMIN).json()["cams"]}
    assert cam["id"] in wide


# ------------------------------------------------------ the caveats are shipped
def test_the_payload_states_what_its_numbers_do_not_mean(client):
    """Autosave rewrites an unnamed manual head in place, so `versions_total` is a
    FLOOR. A consumer reading it as "edits" would overstate its case, and a
    docstring the consumer never sees is not a warning."""
    body = client.get("/api/cams/lifecycle", headers=ADMIN).json()
    joined = " ".join(body["caveats"]).lower()
    assert "floor" in joined and "autosave" in joined
    assert "fixed_format" in joined and "_gaps" in joined


# ------------------------------------------------ the aggregate as a pure function
def test_the_roll_up_needs_no_database():
    """`summarise` is a pure function of plain dicts, so the whole shape is
    testable from literals — the same discipline as orchestration's analytics."""
    from datetime import datetime
    t0 = datetime(2026, 1, 1, 9, 0, 0)
    t1 = datetime(2026, 1, 3, 17, 0, 0)
    out = lifecycle.summarise(
        cams=[{"id": "c1", "case_id": "ca1", "run_id": "r1", "status": "final",
               "created_by": "analyst1", "created_at": t0, "finalised_by": "reviewer1",
               "finalised_at": t1, "model_identity": "m1"}],
        sections=[{"cam_id": "c1", "id": "s1", "section_code": "p1_credit_summary",
                   "fixed_format": False, "current_version_no": 2, "updated_at": t1},
                  {"cam_id": "c1", "id": "s2", "section_code": "_gaps",
                   "fixed_format": True, "current_version_no": 1, "updated_at": t0}],
        versions=[{"section_id": "s1", "version_no": 1, "source": "generated",
                   "created_by": "svc", "created_at": t0},
                  {"section_id": "s1", "version_no": 2, "source": "manual",
                   "created_by": "reviewer1", "created_at": t1},
                  {"section_id": "s2", "version_no": 1, "source": "generated",
                   "created_by": "svc", "created_at": t0}],
        suggestions=[{"cam_id": "c1", "status": "rejected",
                      "reject_reason": "duplicates the table"}],
        scope="all")
    (row,) = out["cams"]
    # Still pinned exactly, including the zeros: a source the roll-up does not
    # know is counted in `versions_total` and dropped from this breakdown, so the
    # two silently stop adding up. Every source must appear here.
    assert row["head_sources"] == {"generated": 1, "manual": 1, "chat_suggestion": 0,
                                   "regeneration": 0, "sign_off_amendment": 0}
    assert row["sections_touched_by_hand"] == 1, "_gaps must not count"
    assert row["editable_sections"] == 1
    assert row["draft_to_final_ms"] == 2 * 86_400_000 + 8 * 3_600_000
    assert row["suggestions"]["rejected"] == 1
    assert out["totals"]["finalised"] == 1
    assert out["totals"]["finalised_with_no_human_edit"] == 0


def test_a_chat_suggestion_counts_as_written_by_a_human():
    """A suggestion becomes a version only when a person accepts it — proposals
    never self-apply (FR-E06) — so its authorship is human, not the model's."""
    from datetime import datetime
    t = datetime(2026, 1, 1, 9, 0, 0)
    out = lifecycle.summarise(
        cams=[{"id": "c1", "case_id": "ca1", "run_id": "r1", "status": "draft",
               "created_by": "a", "created_at": t, "finalised_by": None,
               "finalised_at": None, "model_identity": ""}],
        sections=[{"cam_id": "c1", "id": "s1", "section_code": "p2_esg",
                   "fixed_format": False, "current_version_no": 2, "updated_at": t}],
        versions=[{"section_id": "s1", "version_no": 1, "source": "generated",
                   "created_by": "svc", "created_at": t},
                  {"section_id": "s1", "version_no": 2, "source": "chat_suggestion",
                   "created_by": "analyst1", "created_at": t}],
        suggestions=[], scope="all")
    (row,) = out["cams"]
    assert row["sections_touched_by_hand"] == 1
    assert "chat_suggestion" in lifecycle.HUMAN_SOURCES
    assert "regeneration" in lifecycle.MACHINE_SOURCES, "a re-run is not a person"


def test_regeneration_is_machine_authorship_not_human():
    from datetime import datetime
    t = datetime(2026, 1, 1, 9, 0, 0)
    out = lifecycle.summarise(
        cams=[{"id": "c1", "case_id": "ca1", "run_id": "r1", "status": "draft",
               "created_by": "a", "created_at": t, "finalised_by": None,
               "finalised_at": None, "model_identity": ""}],
        sections=[{"cam_id": "c1", "id": "s1", "section_code": "p2_esg",
                   "fixed_format": False, "current_version_no": 2, "updated_at": t}],
        versions=[{"section_id": "s1", "version_no": 1, "source": "generated",
                   "created_by": "svc", "created_at": t},
                  {"section_id": "s1", "version_no": 2, "source": "regeneration",
                   "created_by": "svc", "created_at": t}],
        suggestions=[], scope="all")
    (row,) = out["cams"]
    assert row["sections_touched_by_hand"] == 0
    assert row["head_sources"]["regeneration"] == 1


def test_an_empty_window_summarises_to_zero_rather_than_erroring():
    out = lifecycle.summarise([], [], [], [], scope="all")
    assert out["cams"] == [] and out["by_section_code"] == []
    assert out["totals"]["cams"] == 0
    assert out["totals"]["median_draft_to_final_ms"] is None
    assert out["caveats"], "the caveats ship even when there is nothing to caveat"


# ------------------------------------------------ per-run redraft facts (ADR-0031)
#
# The aggregate publishes one row per (run, section) where the signed text is NOT
# the model's draft, with who wrote it. Emitted per RUN rather than only as a
# rate because the rate alone cannot be de-confounded: whether a redraft says
# anything about the PROMPT depends on facts about that particular run which this
# service does not hold — whether the section's declared evidence was in the pack,
# and whether a real model drafted it at all.

def test_a_redraft_is_attributable_to_the_run_it_happened_on():
    """The join key. Without `run_id` on each row, orchestration can only see a
    rate and has nothing to deduct its own explanations from."""
    from datetime import datetime
    t0, t1 = datetime(2026, 1, 1, 9, 0), datetime(2026, 1, 2, 9, 0)
    out = lifecycle.summarise(
        cams=[{"id": "c1", "case_id": "ca1", "run_id": "r1", "status": "final",
               "created_by": "analyst1", "created_at": t0, "finalised_by": "reviewer1",
               "finalised_at": t1, "model_identity": "m1"}],
        sections=[{"cam_id": "c1", "id": "s1", "section_code": "p2_financial_analysis",
                   "fixed_format": False, "current_version_no": 2, "updated_at": t1}],
        versions=[{"section_id": "s1", "version_no": 1, "source": "generated",
                   "created_by": "svc", "created_at": t0},
                  {"section_id": "s1", "version_no": 2, "source": "manual",
                   "created_by": "analyst2", "created_at": t1}],
        suggestions=[], scope="all")
    assert out["redrafts"] == [{"run_id": "r1", "cam_id": "c1",
                                "section_code": "p2_financial_analysis",
                                "kind": "narrative", "rewriters": ["analyst2"]}]
    assert out["redrafts_truncated"] is False


def test_an_auto_generated_section_never_appears_as_a_redraft():
    """`_gaps` and `_deviations` are refused by every edit path, so a redraft of
    one is a fact that cannot exist. Kept out of the payload by the PRODUCER
    rather than left to a consumer's filter: this aggregate is public, and a row
    that cannot be true is a row somebody will eventually believe."""
    from datetime import datetime
    t0, t1 = datetime(2026, 1, 1, 9, 0), datetime(2026, 1, 2, 9, 0)
    out = lifecycle.summarise(
        cams=[{"id": "c1", "case_id": "ca1", "run_id": "r1", "status": "final",
               "created_by": "analyst1", "created_at": t0, "finalised_by": "r1",
               "finalised_at": t1, "model_identity": "m1"}],
        sections=[{"cam_id": "c1", "id": "s1", "section_code": "_gaps",
                   "fixed_format": True, "current_version_no": 2, "updated_at": t1}],
        # the state that cannot arise through any endpoint, asserted against anyway
        versions=[{"section_id": "s1", "version_no": 2, "source": "manual",
                   "created_by": "analyst2", "created_at": t1}],
        suggestions=[], scope="all")
    assert out["redrafts"] == []


def test_the_rewriters_of_a_section_are_distinct_and_ordered():
    """One person editing across four sittings is one rewriter. The consumer uses
    this to separate "the desk rewrites this" from "one analyst does", so a list
    with duplicates would report a concentration as a spread."""
    from datetime import datetime
    t0 = datetime(2026, 1, 1, 9, 0)
    # Six names in reverse order, with one repeated. Two names would leave a
    # one-in-two chance that an UNSORTED set happened to come out sorted, and a
    # test that catches a defect half the time is a test that reports it as
    # flaky. Six makes the ordering claim actually load-bearing.
    typed = ["zoe", "yuki", "sam", "priya", "adam", "zoe"]
    out = lifecycle.summarise(
        cams=[{"id": "c1", "case_id": "ca1", "run_id": "r1", "status": "draft",
               "created_by": "analyst1", "created_at": t0, "finalised_by": None,
               "finalised_at": None, "model_identity": "m1"}],
        sections=[{"cam_id": "c1", "id": "s1", "section_code": "p2_fa",
                   "fixed_format": False, "current_version_no": len(typed),
                   "updated_at": t0}],
        versions=[{"section_id": "s1", "version_no": n + 1, "source": "manual",
                   "created_by": who, "created_at": t0}
                  for n, who in enumerate(typed)],
        suggestions=[], scope="all")
    assert out["redrafts"][0]["rewriters"] == ["adam", "priya", "sam", "yuki", "zoe"]


def test_the_payload_refuses_the_claim_that_a_redraft_means_a_weak_prompt():
    """The caveat is in the payload, not only in a docstring.

    This aggregate used to assert that a high hand-rewrite rate was "the
    strongest available evidence that a PROMPT is weak". It is not: the signed
    text differing from the model's draft happens when the evidence was absent,
    when no model was configured, when the section is the analyst's judgement,
    and when one person rewrites everything. A consumer that never reads this
    module's source must still be told.
    """
    joined = " ".join(lifecycle.summarise(cams=[], sections=[], versions=[],
                                          suggestions=[], scope="all")["caveats"]).lower()
    assert "not evidence that a prompt is weak" in joined
    assert "redrafts" in joined


def test_a_redraft_with_no_run_to_attribute_it_to_is_left_out_of_the_list():
    """`run_id` is the only join key, so a row without one can never match a
    confound — it would sit in the list forever as "unexplained", which reads as
    a wording problem when the truth is that it is UNATTRIBUTABLE.

    Left out instead, which keeps the two numbers honest against each other: the
    rate still counts it (`head_written_by_hand` is the aggregate's own tally),
    the list does not, and the consumer's `accounted < redrafted` comparison
    therefore reports the attribution as partial. Unattributable is not the same
    as unexplained, and this is what keeps them apart.
    """
    from datetime import datetime
    t0, t1 = datetime(2026, 1, 1, 9, 0), datetime(2026, 1, 2, 9, 0)
    out = lifecycle.summarise(
        cams=[{"id": "c1", "case_id": "ca1", "run_id": "", "status": "final",
               "created_by": "analyst1", "created_at": t0, "finalised_by": "rev1",
               "finalised_at": t1, "model_identity": "m1"}],
        sections=[{"cam_id": "c1", "id": "s1", "section_code": "p2_fa",
                   "fixed_format": False, "current_version_no": 2, "updated_at": t1}],
        versions=[{"section_id": "s1", "version_no": 2, "source": "manual",
                   "created_by": "analyst2", "created_at": t1}],
        suggestions=[], scope="all")
    assert out["redrafts"] == []
    # ...and the RATE still counts it, so the shortfall is visible downstream
    (row,) = [r for r in out["by_section_code"] if r["section_code"] == "p2_fa"]
    assert row["head_written_by_hand"] == 1


def test_the_redraft_list_is_capped_and_says_so():
    """The list is per (run, section) and a real book has many. Capped, and the
    cap is stated — the RATE stays exact either way, so a truncated list costs
    attribution and never correctness."""
    from datetime import datetime
    t0 = datetime(2026, 1, 1, 9, 0)
    n = lifecycle.MAX_REDRAFTS + 5
    cams, sections, versions = [], [], []
    for i in range(n):
        cams.append({"id": f"c{i}", "case_id": "ca1", "run_id": f"r{i}",
                     "status": "final", "created_by": "analyst1", "created_at": t0,
                     "finalised_by": "rev1", "finalised_at": t0, "model_identity": "m"})
        sections.append({"cam_id": f"c{i}", "id": f"s{i}", "section_code": "p2_fa",
                         "fixed_format": False, "current_version_no": 1,
                         "updated_at": t0})
        versions.append({"section_id": f"s{i}", "version_no": 1, "source": "manual",
                         "created_by": "analyst2", "created_at": t0})
    out = lifecycle.summarise(cams=cams, sections=sections, versions=versions,
                              suggestions=[], scope="all")
    assert len(out["redrafts"]) == lifecycle.MAX_REDRAFTS
    assert out["redrafts_truncated"] is True
    (row,) = out["by_section_code"]
    assert row["head_written_by_hand"] == n, "the rate is never capped"
