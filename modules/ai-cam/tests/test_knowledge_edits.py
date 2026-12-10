"""The knowledge base's third source: what analysts changed in the model's
first draft of a finalised memo (build spec "analysts' edits", sections 1 to 5).

The output service serves, for a finalised memo, each section an analyst
changed: its first draft and its signed text. The document service cuts that
down to the changes, asks the model for general lessons in its own words,
screens them, merges them into the memo's sector guide and shows the admin the
guide before and after. Nothing reaches a guide until an admin accepts it, and
the changes themselves are never kept.

Offline throughout (D-6): the published industries, the template, the memo
reads and the genai routes are scripted doubles, and the work runs inline.
Every name here is invented."""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import pathlib
import random
import re
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import sessionmaker

from cam.common import limits
from cam.common.config import Settings
from cam.common.errors import ApiError
from cam.services.document import main as doc_main
from cam.services.document.knowledge import clients, edits, service
from cam.services.document.knowledge.models import KnowledgeUpload
from cam.services.document.models import Case, Party
from tests.conftest import make_service_headers
from tests.test_knowledge_service import (  # noqa: F401 - `kb` and `c` are fixtures
    ADMIN, ANALYST, AUDITOR, IT_ADMIN, NAME, REVIEWER, SECTIONS, _accept, _error, _events,
    _memo, _memo_case, _ready, _row, _stored_rows, c, kb)

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUTPUT = make_service_headers("output")
FROM_EDITS = "/api/knowledge/uploads/from-edits"
OFFER = "/api/knowledge/edits"

# Two rewrites of 26 changed words each: 52 in all, over the threshold of 40.
ADDED_FA = ("Test the order book against the last two cycles and say which contracts "
            "carry retention money, how long it is held and who decides its release.")
ADDED_IO = ("Say how the sector's contractors are paid, how long payments take and which "
            "clients pay late, and compare them with the peers named in the study.")
SMALL = "Say which contracts carry retention money."  # 6 changed words
EDIT_NOTE = "- In {name}, analysts add the points the first draft leaves out."
EDIT_OVERVIEW = "- Read the first draft against the bank's format before it is signed."
COUNT_KEYS = {"sections_total", "sections_changed", "sections_sent", "words_changed",
              "changes_sent", "changes_dropped", "fixed_format_skipped", "sections_cut",
              "chars"}
RECEIVED_KEYS = {"reference", "kind", "source", "scope", "sector_code", "industry_code",
                 "guide_id", "guide_name", "sha256", "size_bytes", "extension", "chars",
                 "chunks", "names_listed", "source_cam_id"}


# ================================================================ the plan
def _section(code, name, order, draft, final, *, human=1, fixed=False):
    """A section as the output service's edits route serves it."""
    return {"section_code": code, "name": name, "part": "PART I", "order": order,
            "fixed_format": fixed, "human_versions": human,
            "draft": {"version_no": 1, "source": "generated", "content": draft},
            "final": {"version_no": 3, "source": "manual", "content": final}}


def _memo_answer(*sections, total=None, cam_id="c-1", case_id="k-1", status="final"):
    return {"cam_id": cam_id, "case_id": case_id, "template_key": "corporate_etb",
            "status": status, "finalised_at": "2026-11-10T09:00:00",
            "sections_total": len(sections) if total is None else total,
            "sections": list(sections)}


def _plan(memo, *, min_words=1, budget_chars=24000):
    return edits.plan(memo, min_words=min_words, budget_chars=budget_chars,
                      skip_codes=service.GENERATED_SECTIONS)


def _words(stem, count, start=0):
    return [f"{stem}{i:04d}" for i in range(start, start + count)]


def test_the_bounds_are_the_ones_the_spec_gives():
    assert (edits.MIN_SECTION_WORDS, edits.CONTEXT_WORDS, edits.MAX_SIDE_CHARS,
            edits.MAX_CHANGES_PER_SECTION, edits.MAX_SECTIONS_SENT,
            edits.MAX_COMPARE_CHARS) == (3, 12, 1200, 8, 16, 60000)


def test_the_spec_example_is_one_change_of_eleven_words():
    draft = "The sponsor has long experience in road works."
    signed = draft + " The order book should be tested against the last two cycles."
    out = _plan(_memo_answer(_section("p2_business_profile", "Business Profile", 4, draft,
                                       signed), total=24))
    assert out["outcome"] == "ok"
    assert out["sections"] == [{"code": "p2_business_profile", "name": "Business Profile",
                                "changes": [{"draft": draft, "signed": signed}]}]
    assert set(out["counts"]) == COUNT_KEYS
    assert out["counts"] == {"sections_total": 24, "sections_changed": 1, "sections_sent": 1,
                             "words_changed": 11, "changes_sent": 1, "changes_dropped": 0,
                             "fixed_format_skipped": 0, "sections_cut": 0,
                             "chars": len(draft) + len(signed)}


def test_case_spacing_and_punctuation_alone_are_no_change():
    out = _plan(_memo_answer(_section(
        "a", "A", 1, "The sponsor, a builder, has long experience.",
        "the  SPONSOR a builder -- has long\nexperience!")))
    assert out["outcome"] == "no_edits" and out["sections"] == []
    assert out["counts"]["sections_changed"] == 0 and out["counts"]["words_changed"] == 0


# The pattern a word's key was cut by before FX2T-1's sweep: the keys must be
# the same.
_EDGES_BEFORE = re.compile(r"^\W+|\W+$")


def test_a_word_with_a_long_run_of_punctuation_inside_is_keyed_in_linear_time():
    """A memo's first draft is the model's text, and one word of it can hold a
    long run of punctuation (a rule of dashes between two words). The old
    pattern tried "punctuation to the end of the word" from every place in the
    run, so its time grew with the square of the run: 16,000 dashes took 1.4 s,
    and a section is compared on its first 60,000 characters (FX2T-1's sweep)."""
    for run in ("-", ".", "=|", "—"):
        word = "Fabrikam" + run * (50_000 // len(run)) + "Holdings"
        started = time.perf_counter()
        words, keys, longer = edits._words(f"Example {word} revenue.")
        assert time.perf_counter() - started < 2.0
        assert words == ["Example", word, "revenue."] and not longer
        assert keys == ["example", word.casefold(), "revenue"]


def test_a_word_is_keyed_as_the_old_pattern_keyed_it():
    alphabet = ["a", "Z", "7", "_", "-", ".", ",", "(", ")", "—", "…", "é",
                "́", "’", "|", "*", "٣", " "]
    rng = random.Random(44)
    for _ in range(30_000):
        word = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 14)))
        assert edits._EDGES.sub("", word) == _EDGES_BEFORE.sub("", word), repr(word)


def test_a_figure_alone_is_no_changed_word():
    out = _plan(_memo_answer(_section("a", "A", 1, "Revenue was 1,200 in 2024, cover 1.30.",
                                      "Revenue was 1,250 in 2025, cover 1.40.")))
    assert out["outcome"] == "no_edits" and out["counts"]["words_changed"] == 0
    # a change of a figure far from a change of words is not sent with it
    words = _words("word", 60)
    draft = " ".join(words[:5] + ["1,200"] + words[5:])
    final = " ".join(words[:5] + ["1,250"] + words[5:50] + ["added", "some", "words"]
                     + words[50:])
    out = _plan(_memo_answer(_section("a", "A", 1, draft, final)))
    assert out["counts"]["words_changed"] == 3
    (change,) = out["sections"][0]["changes"]
    assert "1,250" not in change["signed"] and "added some words" in change["signed"]


def test_fixed_format_generated_and_unedited_sections_are_never_read():
    rewrite = ("Revenue grew on volume.", "Revenue grew on volume and on price across the book.")
    out = _plan(_memo_answer(
        _section("a", "A", 1, *rewrite, fixed=True),
        _section("_gaps", "Data gaps", 9, *rewrite),
        _section("_sources", "Sources", 10, *rewrite),
        # no person wrote a version of it: the route leaves it out, the plan checks again
        _section("b", "B", 2, *rewrite, human=0),
        {**_section("c", "C", 3, *rewrite), "draft": None},
        # the model wrote the signed text: the route leaves it out, the plan checks again
        *({**_section(code, code.upper(), order, *rewrite),
           "final": {"version_no": 3, "source": source, "content": rewrite[1]}}
          for code, order, source in (("d", 4, "regeneration"), ("e", 5, "generated"))),
        total=9))
    assert out["outcome"] == "no_edits" and out["sections"] == []
    counts = out["counts"]
    assert (counts["fixed_format_skipped"], counts["sections_changed"],
            counts["sections_total"]) == (1, 0, 9)


@pytest.mark.parametrize("count, outcome", [(39, "below_threshold"), (40, "ok")])
def test_the_threshold_is_a_count_of_changed_words(count, outcome):
    added = " ".join(_words("point", count))
    out = _plan(_memo_answer(_section("a", "A", 1, "Keep this sentence.",
                                      f"Keep this sentence. {added}")), min_words=40)
    assert out["outcome"] == outcome
    assert out["counts"]["words_changed"] == count
    assert out["counts"]["sections_changed"] == 1
    assert (out["sections"] != []) is (outcome == "ok")
    # a section needs three changed words of its own to count at all
    two = _plan(_memo_answer(_section("a", "A", 1, "Keep this.", "Keep this new one.")))
    assert two["outcome"] == "no_edits"


def test_each_change_keeps_twelve_unchanged_words_either_side():
    words = _words("word", 60)
    final = words[:20] + ["fresh", "new", "text"] + words[21:]
    out = _plan(_memo_answer(_section("a", "A", 1, " ".join(words), " ".join(final))))
    (change,) = out["sections"][0]["changes"]
    assert change["draft"] == " ".join(words[8:33])
    assert change["signed"] == " ".join(words[8:20] + ["fresh", "new", "text"] + words[21:33])
    assert out["counts"]["words_changed"] == 4
    # two changes more than 24 unchanged words apart are two; closer, they join
    far = words[:10] + ["fresh"] + words[11:45] + ["other"] + words[46:]
    near = words[:10] + ["fresh"] + words[11:30] + ["other"] + words[31:]
    assert len(_plan(_memo_answer(_section("a", "A", 1, " ".join(words), " ".join(far))))
               ["sections"][0]["changes"]) == 2
    assert len(_plan(_memo_answer(_section("a", "A", 1, " ".join(words), " ".join(near))))
               ["sections"][0]["changes"]) == 1


def test_a_long_side_is_cut_at_word_boundaries_and_keeps_both_ends():
    long = " ".join(_words("longword", 400))
    signed = "Short draft. " + long
    out = _plan(_memo_answer(_section("a", "A", 1, "Short draft.", signed)))
    (change,) = out["sections"][0]["changes"]
    assert change["draft"] == "Short draft."
    assert len(change["signed"]) <= edits.MAX_SIDE_CHARS
    head, tail = change["signed"].split(" … ")
    assert signed.startswith(head) and signed.endswith(tail)
    # whole words only, at both cuts
    assert set(head.split()) <= set(signed.split()) and set(tail.split()) <= set(signed.split())
    assert len(head) > 500 and len(tail) > 500


def test_at_most_eight_changes_a_section_in_order():
    words = _words("word", 400)
    final = list(words)
    for k in range(10):
        final[20 + 30 * k] = f"fresh{k}"
    out = _plan(_memo_answer(_section("a", "A", 1, " ".join(words), " ".join(final))))
    changes = out["sections"][0]["changes"]
    assert len(changes) == 8
    assert [f"fresh{k}" in change["signed"] for k, change in enumerate(changes)] == [True] * 8
    assert (out["counts"]["changes_sent"], out["counts"]["changes_dropped"]) == (8, 2)


def test_at_most_sixteen_sections_the_most_changed_listed_in_memo_order():
    sections = []
    for i in range(18):
        added = " ".join(_words(f"s{i}point", 3 + i))
        # memo order runs against the code: code17 comes first
        sections.append(_section(f"code{i:02d}", f"Section {i}", 18 - i, "Keep this.",
                                 f"Keep this. {added}"))
    out = _plan(_memo_answer(*sections))
    assert [s["code"] for s in out["sections"]] == [f"code{i:02d}" for i in range(17, 1, -1)]
    counts = out["counts"]
    assert (counts["sections_changed"], counts["sections_sent"]) == (18, 16)
    assert counts["words_changed"] == sum(3 + i for i in range(18))
    # a tie goes to the earlier section in the memo
    tied = [_section(f"tie{i:02d}", f"Tie {i}", i, "Keep this.",
                     "Keep this. " + " ".join(_words(f"t{i}w", 5))) for i in range(17)]
    sent = [s["code"] for s in _plan(_memo_answer(*tied))["sections"]]
    assert sent == [f"tie{i:02d}" for i in range(16)]


def test_what_is_sent_fits_the_budget():
    budget = 2000
    sections = [_section(f"c{i}", f"S{i}", i, f"Draft {i}.",
                         f"Draft {i}. " + " ".join(_words("bigword", 300))) for i in range(5)]
    out = _plan(_memo_answer(*sections), budget_chars=budget)
    per = budget // 5
    total = 0
    for section in out["sections"]:
        size = sum(len(c["draft"]) + len(c["signed"]) for c in section["changes"])
        assert size <= per
        assert all(len(c["signed"]) <= per // 2 for c in section["changes"])
        total += size
    assert total == out["counts"]["chars"] <= budget
    # changes that no longer fit the section's share are dropped, in order, and counted
    words = _words("word", 900)
    final = list(words)
    for k in range(8):
        final[20 + 110 * k] = " ".join(_words(f"fresh{k}x", 60))
    out = _plan(_memo_answer(_section("a", "A", 1, " ".join(words), " ".join(final))),
                budget_chars=budget)
    kept = out["sections"][0]["changes"]
    assert 0 < len(kept) < 8 and out["counts"]["changes_dropped"] == 8 - len(kept)
    assert [f"fresh{k}x" in c["signed"] for k, c in enumerate(kept)] == [True] * len(kept)
    assert out["counts"]["chars"] <= budget


def test_a_long_section_is_compared_on_its_first_part_only():
    filler = " ".join(_words("filler", 6000))
    assert len(filler) > edits.MAX_COMPARE_CHARS
    final = filler.replace("filler0010", "changed words here", 1) + " tail added past the cut"
    out = _plan(_memo_answer(_section("a", "A", 1, filler, final)))
    assert out["counts"]["sections_cut"] == 1
    signed = " ".join(c["signed"] for c in out["sections"][0]["changes"])
    assert "changed words here" in signed and "tail added" not in signed


def test_the_digest_is_stable_and_never_a_files_or_a_memos():
    sections = [{"code": "a", "name": "A", "changes": [{"draft": "one", "signed": "two"}]}]
    sha256, size = edits.digest("c-1", sections)
    data = json.dumps({"cam_id": "c-1", "sections": sections}, sort_keys=True,
                      ensure_ascii=False).encode()
    assert sha256 == hashlib.sha256(b"analyst_edits\n" + data).hexdigest()
    assert size == len(data)
    assert edits.digest("c-1", copy.deepcopy(sections)) == (sha256, size)
    assert sha256 != hashlib.sha256(data).hexdigest()
    assert edits.digest("c-2", sections)[0] != sha256


# ============================================================ the two calls
def test_the_two_calls_name_their_routes_and_never_fail_open(monkeypatch):
    sent, timeouts = [], []

    def handler(request):
        sent.append((request.method, request.url.path, request.headers.get("authorization")))
        if request.url.path.endswith("/refused/edits"):
            return httpx.Response(409, json={"error": {"code": "conflict",
                                                       "message": "cam is not finalised"}})
        if request.url.path.endswith("/edits"):
            return httpx.Response(200, json=["not", "an", "object"])
        return httpx.Response(200, json={"parse_ok": True})

    def gateway_client(settings, timeout=120.0):
        timeouts.append(timeout)
        return httpx.Client(base_url="http://gateway", transport=httpx.MockTransport(handler))

    monkeypatch.setattr(clients, "gateway_client", gateway_client)
    with pytest.raises(ValueError):
        clients.fetch_edits("c-1")
    with pytest.raises(ApiError) as refused:
        clients.fetch_edits("refused")
    assert refused.value.status == 409
    assert clients.knowledge_edit_notes({"edits": []}) == {"parse_ok": True}
    assert [(method, path) for method, path, _auth in sent] == [
        ("GET", "/api/cams/c-1/edits"), ("GET", "/api/cams/refused/edits"),
        ("POST", "/api/genai/knowledge-edit-notes")]
    assert all(auth and auth.startswith("Bearer ") for _m, _p, auth in sent)
    assert timeouts == [30.0, 30.0, clients.GENAI_CLIENT_TIMEOUT_SECONDS]


# ============================================================ the doubles
def _edit_notes_double(bench, request):
    """The model's notes on the edits, scripted: a generic note for each
    section with changes, naming the section and never a word of the changes."""
    bench.edit_calls.append(copy.deepcopy(request))
    if bench.edit_reply is not None:
        return bench.edit_reply(request)
    names = {s["code"]: s["name"] for s in request["sections"]}
    sections = {e["code"]: EDIT_NOTE.format(name=names[e["code"]])
                for e in request["edits"] if e["code"] in names}
    return {"notes": {"overview": EDIT_OVERVIEW if sections else "", "sections": sections},
            "dropped_codes": [], "nothing_to_add": not sections, "parse_ok": True,
            "model": "mock", "usage": {}, "offline": True}


@pytest.fixture
def ed(kb, monkeypatch):
    """The knowledge bench, with the output service's edits read and genai's
    edit-notes call scripted, and both switches on."""
    kb.edited, kb.edit_calls, kb.edit_reply = {}, [], None

    def fetch_edits(cam_id):
        if cam_id not in kb.edited:
            raise ApiError(404, "not_found", "cam not found")
        value = kb.edited[cam_id]
        if isinstance(value, BaseException):
            raise value
        return copy.deepcopy(value)

    monkeypatch.setattr(clients, "fetch_edits", fetch_edits)
    monkeypatch.setattr(clients, "knowledge_edit_notes", lambda r: _edit_notes_double(kb, r))
    monkeypatch.setattr(service.settings, "knowledge_block_enabled", True)
    monkeypatch.setattr(service.settings, "knowledge_edits_auto", True)
    monkeypatch.setattr(service.settings, "knowledge_edits_min_words", 40)
    return kb


def _two_sections(fa_draft="Revenue grew on volume.", fa_more=ADDED_FA):
    return [_section("financial_analysis", "Financial Analysis", 1, fa_draft,
                     f"{fa_draft} {fa_more}"),
            _section("industry_overview", "Industry Overview", 2, "The sector is cyclical.",
                     f"The sector is cyclical. {ADDED_IO}")]


def _edited(bench, case_id, sections=None, *, cam_id=None, total=4) -> str:
    cam_id = cam_id or str(uuid.uuid4())
    bench.edited[cam_id] = _memo_answer(*(_two_sections() if sections is None else sections),
                                        total=total, cam_id=cam_id, case_id=case_id)
    return cam_id


def _add(c, cam_id, headers=ADMIN, **body):
    return c.post(FROM_EDITS, json={"cam_id": cam_id, **body}, headers=headers)


def _uploads() -> int:
    with doc_main.SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(KnowledgeUpload))


def _guide_version(c, bench) -> int:
    return c.get(f"/api/knowledge/guides/{bench.guide_id}", headers=ADMIN).json()["version_no"]


# ===================================================== the admin action (2.3)
def test_the_admin_action_reads_the_edits_and_proposes_a_change(c, ed, captured_audit):
    # the guide already holds text, so the merge has something to merge into
    first = _ready(c, ed)
    assert first["edit_summary"] == {}  # the other sources carry no counts
    _accept(c, first["id"])
    ed.merge_calls.clear()
    case_id = _memo_case(ed, borrower="Contoso Placeholder Ltd", guarantor="Tailspin Example")
    cam_id = _edited(ed, case_id)
    r = _add(c, cam_id)
    assert r.status_code == 202, r.text
    body = r.json()
    assert (body["kind"], body["source"], body["source_cam_id"]) == \
        ("analyst_edits", "analyst_edits", cam_id)
    assert (body["status"], body["stage"], body["guide_id"]) == ("ready", "done", ed.guide_id)
    assert body["edit_summary"] == {"trigger": "admin", "sections_total": 4,
                                    "sections_changed": 2, "sections_sent": 2,
                                    "words_changed": 52, "changes_sent": 2,
                                    "changes_dropped": 0}
    assert (body["chunks"], body["extension"], body["product"], body["country"],
            body["year"], body["created_by"]) == (1, "", "", "", None, "kb-admin")
    # the model was sent the changes and the template's sections, and no names
    (call,) = ed.edit_calls
    assert call["sections"] == SECTIONS
    assert (call["sector_label"], call["industry_label"]) == ("Example Sector",
                                                              "Example Industry")
    assert [e["code"] for e in call["edits"]] == ["financial_analysis", "industry_overview"]
    assert call["edits"][0]["changes"] == [{"draft": "Revenue grew on volume.",
                                            "signed": f"Revenue grew on volume. {ADDED_FA}"}]
    assert "names_to_remove" not in json.dumps(call) and "Contoso" not in json.dumps(call)
    assert body["chars"] == sum(len(ch["draft"]) + len(ch["signed"])
                                for e in call["edits"] for ch in e["changes"])
    assert (body["sha256"], body["size_bytes"]) == edits.digest(cam_id, call["edits"])
    # merged into the guide's text where it had some, section by section
    assert sorted(m["section"]["code"] for m in ed.merge_calls) == \
        ["_overview", "financial_analysis"]
    detail = c.get(f"/api/knowledge/uploads/{body['id']}", headers=ADMIN).json()
    after = {s["code"]: s for s in detail["sections"]}
    assert after["financial_analysis"]["before"] and after["financial_analysis"]["changed"]
    assert after["financial_analysis"]["after"].endswith(
        EDIT_NOTE.format(name="Financial Analysis"))
    assert after["industry_overview"] == {
        "code": "industry_overview", "name": "Industry Overview", "before": "",
        "after": EDIT_NOTE.format(name="Industry Overview"), "changed": True,
        "diff": after["industry_overview"]["diff"]}
    # the received event: the file path's keys, and this source's counts
    received = [e for e in _events(captured_audit, "settings.knowledge_upload_received")
                if e["entity_id"] == body["id"]]
    (event,) = received
    assert set(event["detail"]) == RECEIVED_KEYS | {"trigger", "sections_changed",
                                                    "words_changed", "changes_sent",
                                                    "changes_dropped", "entity_label"}
    assert (event["detail"]["trigger"], event["detail"]["sections_changed"],
            event["detail"]["words_changed"], event["detail"]["changes_sent"],
            event["detail"]["changes_dropped"]) == ("admin", 2, 52, 2, 0)
    assert (event["detail"]["names_listed"], event["detail"]["source_cam_id"]) == (2, cam_id)
    assert (event["case_id"], event["run_id"], event["cam_id"]) == (None, None, None)
    assert event["actor"] == "kb-admin"
    ready = [e for e in _events(captured_audit, "settings.knowledge_upload_ready")
             if e["entity_id"] == body["id"]]
    assert ready and ready[0]["detail"]["notes_calls"] == 1


def test_accepting_writes_a_version_from_the_analysts_edits(c, ed, captured_audit):
    body = _add(c, _edited(ed, _memo_case(ed))).json()
    accepted = _accept(c, body["id"])
    assert accepted["guide"]["upload_refs"] == [body["reference"]]
    versions = c.get(f"/api/knowledge/guides/{ed.guide_id}/versions", headers=ADMIN).json()
    assert [(v["version_no"], v["source"]) for v in versions] == [(1, "analyst_edits")]
    row = _row(body["id"])
    assert (row.status, row.notes, row.proposal) == ("accepted", None, None)
    assert _events(captured_audit, "settings.knowledge_upload_accepted")


def test_a_party_name_the_model_writes_is_removed_by_the_screen(c, ed):
    case_id = _memo_case(ed, borrower="Contoso Placeholder Ltd", guarantor="Tailspin Example")
    ed.edit_reply = lambda request: {
        "notes": {"overview": "", "sections": {
            "financial_analysis": "- Ask how Contoso Placeholder Ltd collects retention "
                                  "money from its clients."}},
        "dropped_codes": [], "nothing_to_add": False, "parse_ok": True}
    body = _add(c, _edited(ed, case_id)).json()
    assert body["status"] == "ready", body
    detail = c.get(f"/api/knowledge/uploads/{body['id']}", headers=ADMIN).json()
    after = {s["code"]: s["after"] for s in detail["sections"]}
    assert "Contoso" not in after["financial_analysis"]
    assert NAME in after["financial_analysis"]
    assert detail["removal_counts"]["name"] >= 1


@pytest.mark.parametrize("reply", [
    {"notes": {"overview": "", "sections": {}}, "dropped_codes": [], "nothing_to_add": True,
     "parse_ok": True},
    # the model did not say so, but nothing is left once the notes are cut and screened
    {"notes": {"overview": " \n", "sections": {"financial_analysis": "  ",
                                               "made_up": "- Not in the template."}},
     "dropped_codes": [], "nothing_to_add": False, "parse_ok": True},
], ids=["said-so", "emptied"])
def test_nothing_to_add_changes_no_guide(c, ed, captured_audit, reply):
    before = _guide_version(c, ed)
    ed.edit_reply = lambda request: copy.deepcopy(reply)
    r = _add(c, _edited(ed, _memo_case(ed)))
    assert r.status_code == 202, r.text
    body = r.json()
    assert (body["status"], body["stage"], body["failure_code"]) == \
        ("failed", "notes", "nothing_to_add")
    assert body["notes_available"] is False and ed.merge_calls == []
    assert _guide_version(c, ed) == before
    (event,) = [e for e in _events(captured_audit, "settings.knowledge_upload_failed")
                if e["entity_id"] == body["id"]]
    assert event["detail"] == {"reference": body["reference"], "stage": "notes",
                               "failure_code": "nothing_to_add", "failure_detail": {},
                               "source": "analyst_edits", "notes_available": False,
                               "entity_label": body["reference"]}
    # a failed upload is not live: the admin may ask again
    ed.edit_reply = None
    assert _add(c, body["source_cam_id"]).json()["status"] == "ready"


def test_no_text_of_the_edits_is_kept_anywhere(c, ed, captured_audit, caplog):
    caplog.set_level(logging.DEBUG)
    drafted = f"examplemarker{uuid.uuid4().hex[:10]}"
    signed = f"placeholdermarker{uuid.uuid4().hex[:10]}"
    sections = _two_sections(fa_draft=f"Revenue grew for {drafted} on volume.",
                             fa_more=f"{ADDED_FA} {signed}")
    body = _add(c, _edited(ed, _memo_case(ed), sections)).json()
    assert body["status"] == "ready", body
    # the model read them: that is what it was for
    sent = json.dumps(ed.edit_calls)
    assert drafted in sent and signed in sent and "who decides its release" in sent

    def everywhere() -> list[str]:
        return [_stored_rows(body["id"], ed.guide_id), json.dumps(captured_audit),
                "\n".join(record.getMessage() for record in caplog.records),
                json.dumps(c.get("/api/knowledge/uploads", headers=ADMIN).json()),
                json.dumps(c.get(f"/api/knowledge/uploads/{body['id']}",
                                 headers=ADMIN).json())]

    for where in everywhere():
        for secret in (drafted, signed, "who decides its release", "peers named in the study"):
            assert secret not in where, secret
    _accept(c, body["id"])
    for where in everywhere():
        assert drafted not in where and signed not in where


# =========================================================== the refusals (2.7)
def test_each_refusal_of_the_admin_action_stores_and_records_nothing(c, ed, captured_audit,
                                                                     monkeypatch):
    case_id = _memo_case(ed)
    before = _uploads()

    def refused(body, status, code, details=None):
        r = c.post(FROM_EDITS, json=body, headers=ADMIN)
        assert r.status_code == status, (body, r.text)
        assert _error(r)["code"] == code, r.text
        if details is not None:
            assert _error(r)["details"] == details, r.text

    refused({"cam_id": "../../etc"}, 422, "invalid_upload",
            {"reason": "bad_field", "field": "cam_id"})
    refused({"cam_id": str(uuid.uuid4())}, 404, "not_found")
    draft = _edited(ed, case_id)
    ed.edited[draft] = ApiError(409, "conflict", "cam is not finalised")
    refused({"cam_id": draft}, 409, "memo_not_final")
    named_final = _edited(ed, case_id)
    ed.edited[named_final]["status"] = "draft"
    refused({"cam_id": named_final}, 409, "memo_not_final")
    for failure in (ApiError(502, "upstream_unavailable", "output down"),
                    httpx.ConnectError("refused")):
        down = _edited(ed, case_id)
        ed.edited[down] = failure
        refused({"cam_id": down}, 503, "memo_unavailable")
    refused({"cam_id": _edited(ed, case_id, [])}, 409, "no_edits", {"sections_total": 4})
    small = _edited(ed, case_id, [_section("financial_analysis", "Financial Analysis", 1,
                                           "Revenue grew on volume.",
                                           f"Revenue grew on volume. {SMALL}")])
    refused({"cam_id": small}, 409, "edits_below_threshold",
            {"words_changed": 6, "sections_changed": 1, "threshold_words": 40})
    good = _edited(ed, case_id)
    refused({"cam_id": good, "names_to_remove": "\n".join(
        f"Example Name {i}" for i in range(201))}, 422, "invalid_upload")
    refused({"cam_id": good, "scope": "no_such_sector"}, 422, "unknown_scope")
    published = ed.published
    ed.published = RuntimeError("master down")
    refused({"cam_id": good}, 503, "industry_master_unavailable")
    ed.published = published
    monkeypatch.setattr(service.settings, "knowledge_block_enabled", False)
    refused({"cam_id": good}, 409, "knowledge_off")
    assert _uploads() == before
    assert [e for e in captured_audit if e["action"].startswith("settings.knowledge")] == []
    assert ed.edit_calls == []


def test_the_scope_is_the_cases_sector_then_the_general_guide(c, ed):
    body = _add(c, _edited(ed, _memo_case(ed))).json()
    assert (body["guide_id"], body["industry_code"]) == (ed.guide_id, ed.industry)
    with doc_main.SessionLocal() as db:
        case = Case(borrower_name="Northwind Example", segment="corporate", relationship="etb",
                    industry_code="unpublished_industry", created_by="kb-test")
        case.parties.append(Party(name="Northwind Example", kind="borrower", is_primary=True))
        db.add(case)
        db.commit()
        unpublished = case.id
    for case_id in (unpublished, None):
        body = _add(c, _edited(ed, case_id)).json()
        assert (body["status"], body["guide_id"], body["scope"]) == \
            ("ready", "general", "general"), body
    # a scope the admin gives wins over the case's
    body = _add(c, _edited(ed, _memo_case(ed)), scope="general").json()
    assert body["guide_id"] == "general"


def test_a_memos_text_and_its_edits_are_one_upload_each(c, ed):
    case_id = _memo_case(ed)
    cam_id = _memo(ed, case_id)
    _edited(ed, case_id, cam_id=cam_id)
    memo = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": cam_id}, headers=ADMIN)
    assert memo.status_code == 202, memo.text
    first = _add(c, cam_id)
    assert first.status_code == 202 and first.json()["status"] == "ready", first.text
    # each is still one per memo
    again = _add(c, cam_id)
    assert again.status_code == 409 and _error(again)["code"] == "duplicate_upload"
    assert _error(again)["details"] == {"reference": first.json()["reference"]}
    memo_again = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": cam_id},
                        headers=ADMIN)
    assert _error(memo_again)["details"] == {"reference": memo.json()["reference"]}
    # after a discard the admin may ask again: that is how a memo's edits are read again
    c.post(f"/api/knowledge/uploads/{first.json()['id']}/discard", json={"note": ""},
           headers=ADMIN)

    def down(request):
        raise ApiError(502, "genai_upstream_error", "down")

    ed.edit_reply = down
    failed = _add(c, cam_id)
    assert failed.status_code == 202
    assert (failed.json()["status"], failed.json()["failure_code"]) == ("failed", "model_error")
    # and after a failure
    ed.edit_reply = None
    last = _add(c, cam_id)
    assert last.status_code == 202 and last.json()["status"] == "ready"
    assert len({first.json()["reference"], failed.json()["reference"],
                last.json()["reference"]}) == 3


# ======================================================= the automatic path (2.2)
def _offer(c, cam_id, status=200):
    r = c.post(OFFER, json={"cam_id": cam_id}, headers=OUTPUT)
    assert r.status_code == status, r.text
    return r.json()


def _skips(captured, cam_id):
    return [e for e in _events(captured, "settings.knowledge_edits_skipped")
            if e["entity_id"] == cam_id]


def test_the_service_route_suggests_once_per_memo(c, ed, captured_audit):
    cam_id = _edited(ed, _memo_case(ed))
    answer = _offer(c, cam_id, 202)
    assert set(answer) == {"outcome", "upload_id", "reference"}
    assert answer["outcome"] == "suggested" and answer["reference"].startswith("KB-")
    summary = service.upload_summary(answer["upload_id"])
    assert (summary["status"], summary["created_by"], summary["source"]) == \
        ("ready", "svc:output", "analyst_edits")
    assert summary["edit_summary"]["trigger"] == "finalise"
    (received,) = [e for e in _events(captured_audit, "settings.knowledge_upload_received")
                   if e["entity_id"] == answer["upload_id"]]
    assert received["actor"] == "svc:output" and received["detail"]["trigger"] == "finalise"
    assert received["detail"]["names_listed"] == 2
    skipped = {"outcome": "skipped", "reason": "duplicate", "reference": answer["reference"]}
    # while it waits for the admin, once discarded, and once failed: never again
    assert _offer(c, cam_id) == skipped
    c.post(f"/api/knowledge/uploads/{answer['upload_id']}/discard", json={"note": ""},
           headers=ADMIN)
    assert _offer(c, cam_id) == skipped
    skips = _skips(captured_audit, cam_id)
    assert len(skips) == 2
    for event in skips:
        assert event["detail"] == {"source_cam_id": cam_id, "trigger": "finalise",
                                   "reason": "duplicate", "reference": answer["reference"]}
        assert (event["entity_type"], event["entity_label"], event["actor"]) == \
            ("cam", "", "svc:output")
        assert (event["case_id"], event["run_id"], event["cam_id"]) == (None, None, None)
    assert len(ed.edit_calls) == 1

    # a suggestion that failed is not made again either
    def down(request):
        raise ApiError(502, "genai_upstream_error", "down")

    ed.edit_reply = down
    other = _edited(ed, _memo_case(ed))
    failed = _offer(c, other, 202)
    assert service.upload_summary(failed["upload_id"])["failure_code"] == "model_error"
    ed.edit_reply = None
    assert _offer(c, other) == {"outcome": "skipped", "reason": "duplicate",
                                "reference": failed["reference"]}


def test_the_service_route_records_each_skip_with_its_reason(c, ed, captured_audit):
    case_id = _memo_case(ed)
    before = _uploads()
    expected = []

    def skip(cam_id, reason, **detail):
        assert _offer(c, cam_id) == {"outcome": "skipped", "reason": reason}
        (event,) = _skips(captured_audit, cam_id)
        assert event["detail"] == {"source_cam_id": cam_id, "trigger": "finalise",
                                   "reason": reason, **detail}
        expected.append(reason)

    not_final = _edited(ed, case_id)
    ed.edited[not_final] = ApiError(409, "conflict", "cam is not finalised")
    skip(not_final, "memo_not_final")
    for failure, status in ((ApiError(503, "upstream_unavailable", "down"), 503),
                            (httpx.ConnectError("refused"), None)):
        cam_id = _edited(ed, case_id)
        ed.edited[cam_id] = failure
        skip(cam_id, "memo_unavailable", http_status=status)
    skip(str(uuid.uuid4()), "memo_unavailable", http_status=404)
    skip(_edited(ed, case_id, []), "no_edits", sections_total=4)
    small = _edited(ed, case_id, [_section("financial_analysis", "Financial Analysis", 1,
                                           "Revenue grew on volume.",
                                           f"Revenue grew on volume. {SMALL}")])
    skip(small, "below_threshold", sections_changed=1, words_changed=6, threshold_words=40)
    published = ed.published
    ed.published = RuntimeError("master down")
    skip(_edited(ed, case_id), "industry_master_unavailable")
    ed.published = published
    assert _uploads() == before and ed.edit_calls == []
    assert len(expected) == 7


@pytest.mark.parametrize("switch", ["knowledge_edits_auto", "knowledge_block_enabled"])
def test_the_service_route_records_nothing_when_switched_off(c, ed, captured_audit,
                                                             monkeypatch, switch):
    monkeypatch.setattr(service.settings, switch, False)
    cam_id = _edited(ed, _memo_case(ed))
    before = _uploads()
    assert _offer(c, cam_id) == {"outcome": "skipped", "reason": "off"}
    assert _uploads() == before and ed.edit_calls == []
    assert [e for e in captured_audit if e["action"].startswith("settings.knowledge")] == []
    # the admin action reads the edits whatever the automatic switch says, but
    # not while the knowledge base itself is off
    r = _add(c, cam_id)
    if switch == "knowledge_edits_auto":
        assert r.status_code == 202 and r.json()["status"] == "ready", r.text
    else:
        assert r.status_code == 409 and _error(r)["code"] == "knowledge_off"


def test_each_route_refuses_the_wrong_caller(c, ed):
    cam_id = _edited(ed, _memo_case(ed))
    for headers in (ADMIN, ANALYST, REVIEWER, AUDITOR, IT_ADMIN):
        assert c.post(OFFER, json={"cam_id": cam_id}, headers=headers).status_code == 403
    for headers in (ANALYST, REVIEWER, AUDITOR, IT_ADMIN, OUTPUT):
        r = _add(c, cam_id, headers=headers)
        assert r.status_code == 403 and "knowledge:manage" in r.text, r.text
    r = c.post(OFFER, json={"cam_id": "not an id"}, headers=OUTPUT)
    assert r.status_code == 422
    assert _error(r)["details"] == {"reason": "bad_field", "field": "cam_id"}
    assert ed.edit_calls == []


# ======================================================== the review (5.5)
def test_merge_again_and_discard_work_for_this_source(c, ed, captured_audit):
    body = _add(c, _edited(ed, _memo_case(ed))).json()
    r = c.post(f"/api/knowledge/uploads/{body['id']}/remerge", headers=ADMIN)
    assert r.status_code == 202 and r.json()["status"] == "ready", r.text
    assert len(ed.edit_calls) == 1  # merged again from the kept notes, not re-read
    r = c.post(f"/api/knowledge/uploads/{body['id']}/discard", json={"note": "not now"},
               headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "discarded", r.text
    row = _row(body["id"])
    assert (row.notes, row.proposal) == (None, None)
    (event,) = [e for e in _events(captured_audit, "settings.knowledge_upload_discarded")
                if e["entity_id"] == body["id"]]
    assert event["detail"]["previous_status"] == "ready"


def test_an_edits_job_alive_at_a_restart_fails_as_interrupted(c, captured_audit):
    with doc_main.SessionLocal() as db:
        seq = (db.scalar(select(func.max(KnowledgeUpload.seq))) or 0) + 1
        row = KnowledgeUpload(seq=seq, reference=f"KB-{seq:04d}", kind="analyst_edits",
                              source="analyst_edits", scope="general", guide_id="general",
                              status="processing", stage="notes",
                              sha256=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                              source_cam_id=str(uuid.uuid4()), created_by="svc:output",
                              edit_summary={"trigger": "finalise"})
        db.add(row)
        db.commit()
        upload_id = row.id
    with TestClient(doc_main.app):
        pass
    row = _row(upload_id)
    assert (row.status, row.failure_code) == ("failed", "interrupted")
    (event,) = [e for e in _events(captured_audit, "settings.knowledge_upload_failed")
                if e["entity_id"] == upload_id]
    assert (event["detail"]["source"], event["detail"]["failure_code"]) == \
        ("analyst_edits", "interrupted")


# ============================================================ the settings (2.5, 2.6)
ENV_LINES = """\
# Tests only: run knowledge-base work inline.
# CAM_KNOWLEDGE_RUN_INLINE=false
# Offer analysts' edits to the knowledge base when a memo is finalised. Set false to stop it.
CAM_KNOWLEDGE_EDITS_AUTO=true
# Fewest changed words across a memo that make a suggestion (1 to 5000).
CAM_KNOWLEDGE_EDITS_MIN_WORDS=40
"""


def test_the_two_settings_their_limit_and_their_lines():
    s = Settings(service_name="kb-edits-defaults")
    assert s.knowledge_edits_auto is True and s.knowledge_edits_min_words == 40
    assert Settings.model_fields["knowledge_edits_min_words"].annotation is int
    assert Settings.model_fields["knowledge_edits_auto"].annotation is bool
    assert limits.SETTINGS["knowledge_edits_min_words"] == limits.Limit(1, 5000, new=True)
    found = limits.check_settings(Settings(service_name="kb-edits-range",
                                           knowledge_edits_min_words=0))
    assert any(p.startswith("CAM_KNOWLEDGE_EDITS_MIN_WORDS=0 ") for p in found), found
    env = (ROOT / ".env.example").read_text()
    assert ENV_LINES in env
    for name in ("CAM_KNOWLEDGE_EDITS_AUTO", "CAM_KNOWLEDGE_EDITS_MIN_WORDS"):
        assert env.count(f"{name}=") == 1, name


def test_add_columns_adds_the_column_to_a_table_made_without_it(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'before.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE knowledge_uploads (id VARCHAR(36) PRIMARY KEY, "
                          "status VARCHAR(16))"))
    monkeypatch.setattr(service, "_sessions", sessionmaker(bind=engine))
    service.add_columns()
    service.add_columns()  # again changes nothing
    assert "edit_summary" in {col["name"] for col in inspect(engine).get_columns(
        "knowledge_uploads")}
    # registered at startup before the check for interrupted uploads, which reads it
    names = [getattr(hook, "__name__", "") for hook in doc_main.app.router.on_startup]
    assert names.index("add_columns") < names.index("fail_interrupted")
