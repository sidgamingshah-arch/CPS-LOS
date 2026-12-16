"""The materiality and consistency checks carry no documents block (D-19, A6(a)
as amended by the lead). They are laid out as they were before whole-document
reading: the knowledge block first, then the check's instructions, then the
draft and the facts. So they share the knowledge block's cached prefix only.

The documents were added to these calls only so that they would share the
section's cached prefix. That never made a call cheaper, and a check too long
for the model then failed the section (RC-N1). Each check's system and user
turns are held, byte for byte, to what genai built at 73dd813 for the same
requests: tests/fixtures/genai/check_turns_73dd813.json, made by
make_check_turns.py beside it, which says how. Through the genai routes with a
recording provider; no model is called. Every name is invented.

Two rulings since (FIX2.md, Finish). The checks list facts as every other call
has since D-19 (FX2V-1): each fact with its page, sheet or passage, up to the
safety cap, so the 73dd813 bytes hold for facts without a place and at most
sixty facts; beyond that the cases made on this tree pin the turns. And the
checks are given what the worker sends them (FX2H-2): the RAC parameters to
the materiality check and the context to the consistency check, each a block
of its own before the facts, present only when the field is not empty. The
fixture says which builder made each case (`made_by`)."""
from __future__ import annotations

import collections
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

import cam.services.genai.main as genai
from cam.services.genai import assembly
from cam.services.genai.providers import GenResult

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "genai" / "check_turns_73dd813.json"
GOLDEN = json.loads(FIXTURE.read_text(encoding="utf-8"))

# The fields 73dd813's builders never read: its turns for a request are its turns
# for the same request without them. The cases made on this tree send them.
UNREAD_AT_73DD813 = ("rac_parameters", "context")

RAC_HEAD = ("RISK ACCEPTANCE PARAMETERS FOR THIS OBLIGOR (a departure the draft does not "
            "address is a material omission):")
CONTEXT_HEAD = ("CONTEXT THE DRAFT MAY RELY ON (benchmarks, parameters and case values, not "
                "the borrower's results):")


def _case(name: str) -> dict:
    return next(case for case in GOLDEN["cases"] if case["name"] == name)


def _sent(case: dict) -> dict:
    """The request a case replays: as it was made, without the fields its
    builder did not read."""
    if case["made_by"] == "73dd813":
        return {k: v for k, v in case["body"].items() if k not in UNREAD_AT_73DD813}
    return case["body"]

VERDICT = {"/api/genai/materiality": {"passed": True, "omissions": [], "flags": [],
                                      "notes": "covered"},
           "/api/genai/consistency": {"passed": True, "inconsistencies": [],
                                      "notes": "aligned"}}


class Recorder:
    """A provider that keeps every `(role, system, user)` it is given and answers
    the check's verdict, or refuses a prompt longer than `holds` characters as a
    provider refuses one too long for its window."""

    offline = False

    def __init__(self, holds: int | None = None):
        self.holds = holds
        self.calls: list[tuple[str, str, str]] = []

    def __getattr__(self, role: str):
        if role.startswith("_"):
            raise AttributeError(role)

        def answer(request: dict, system: str, user: str) -> GenResult:
            self.calls.append((role, system, user))
            if self.holds is not None and len(system) + len(user) > self.holds:
                from cam.common.errors import ApiError
                raise ApiError(413, "prompt_too_long",
                               "genai: the prompt is longer than the model accepts")
            route = "/api/genai/" + role
            return GenResult(content=json.dumps(VERDICT[route]), model="recorder", usage={})
        return answer


@pytest.fixture
def recorder(monkeypatch):
    provider = Recorder()
    monkeypatch.setattr(genai, "_provider", provider)
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    return provider


@pytest.fixture
def client():
    with TestClient(genai.app) as c:
        yield c


def test_the_fixture_says_which_builder_made_each_case():
    """Ten cases were made at 73dd813, before whole-document reading was merged;
    the others on this tree, pinned to its bytes."""
    assert GOLDEN["made_at"] == "73dd813"
    made = collections.Counter(case["made_by"] for case in GOLDEN["cases"])
    assert made["73dd813"] == 10 and set(made) == {"73dd813", "D-19"}
    old = [case for case in GOLDEN["cases"] if case["made_by"] == "73dd813"]
    routes = {case["route"] for case in old}
    assert routes == {"/api/genai/materiality", "/api/genai/consistency"}
    # three of the requests carry a documents block long enough for a provider
    # to cache, as the worker sent it beside the checks before this change
    with_docs = [c for c in old if c["body"].get("grounding_docs")]
    assert len(with_docs) == 3
    assert all(assembly.documents_first(c["body"]["grounding_docs"]) for c in with_docs)
    # 73dd813's facts had no page, sheet or passage, and were at most sixty
    for case in old:
        facts = case["body"].get("facts") or []
        assert len(facts) <= 60
        assert not any(f.get(k) not in (None, "") for f in facts
                       for k in ("page", "page_label", "passage"))


@pytest.mark.parametrize("case", GOLDEN["cases"], ids=[c["name"] for c in GOLDEN["cases"]])
def test_each_check_turn_is_byte_for_byte_what_its_builder_built(recorder, client,
                                                                service_headers, case):
    r = client.post(case["route"], json=_sent(case), headers=service_headers)
    assert r.status_code == 200, r.text
    (role, system, user), = recorder.calls
    assert role == case["route"].rsplit("/", 1)[1]
    assert system == case["system"]
    assert user == case["user"]
    # no cache point in the user turn: the knowledge block's marker is the only
    # one a check carries
    assert not getattr(user, "cache_cuts", ())
    assert assembly.DOCUMENTS_HEADER not in user and assembly.MEMO_TASK_LINE not in system


def test_a_check_with_a_documents_block_is_the_check_without_it(recorder, client,
                                                               service_headers):
    """A caller that still sends the documents (a worker of the previous
    release, during an upgrade) is answered as if it had not: the request
    models ignore a field they do not have."""
    assert "grounding_docs" not in genai.MaterialityRequest.model_fields
    assert "grounding_docs" not in genai.ConsistencyRequest.model_fields
    for case in GOLDEN["cases"]:
        body = case["body"]
        if not body.get("grounding_docs"):
            continue
        bare = {k: v for k, v in body.items() if k != "grounding_docs"}
        for sent in (body, bare):
            assert client.post(case["route"], json=sent,
                               headers=service_headers).status_code == 200
        (_r1, system1, user1), (_r2, system2, user2) = recorder.calls[-2:]
        assert (system1, user1) == (system2, user2), case["name"]
        assert "Page 159." not in system1 + user1


def test_a_check_too_long_for_the_model_with_the_documents_is_answered(monkeypatch, client,
                                                                     service_headers):
    """RC-N1: a provider that holds the drafting call held each check too, once
    the check carried the documents and the draft the provider refused it, and
    the section failed. Without the documents, the check is the draft and the
    facts: well within what the drafting call needed."""
    case = next(c for c in GOLDEN["cases"]
                if c["name"] == "materiality: a documents block sent beside the check")
    docs_chars = sum(len(d["text"]) for d in case["body"]["grounding_docs"])
    holds = docs_chars  # the documents alone fill the window
    provider = Recorder(holds=holds)
    monkeypatch.setattr(genai, "_provider", provider)
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    for route in ("/api/genai/materiality", "/api/genai/consistency"):
        body = {**case["body"]}
        if route.endswith("consistency"):
            body = {k: v for k, v in body.items()
                    if k in ("draft", "facts", "knowledge_block", "grounding_docs")}
        r = client.post(route, json=body, headers=service_headers)
        assert r.status_code == 200, (route, r.text)
    for _role, system, user in provider.calls:
        assert len(system) + len(user) < holds


def test_the_checks_list_facts_with_their_place_and_past_sixty():
    """FX2V-1: the checks list facts as every other call has since D-19 (437e036):
    each with its page, its sheet or its passage, and more than the sixty
    73dd813 showed. The cases made on this tree pin those turns."""
    for name in ("materiality: facts with a page, a sheet and a passage",
                 "consistency: facts with a page, a sheet and a passage"):
        user = _case(name)["user"]
        for where in ("[annual_report:FY2025 p. 15]", "[spreads sheet Q1 summary]",
                      "[spreads sheet Q2 ## Recommendation: approve]",
                      "[spreads sheet Balance sheet]", "[term_sheet passage 7]"):
            assert where in user, (name, where)
    many = _case("materiality: sixty-one facts with pages")
    assert len(many["body"]["facts"]) == 61
    assert many["user"].count("- [annual_report:FY2025 p. ") == 61
    assert "further fact(s) not shown" not in many["user"]
    seventy = _case("consistency: seventy facts with passages")
    assert seventy["user"].count("- [term_sheet passage ") == 70


def test_a_check_with_more_facts_than_the_safety_cap_says_how_many_it_left_out(
        recorder, client, service_headers):
    cap = assembly.MAX_FACTS_IN_PROMPT
    facts = [{"source": "annual_report:FY2025", "item": f"P{i}", "value": str(i), "page": i + 1,
              "quote": ""} for i in range(cap + 2)]
    for route in ("/api/genai/materiality", "/api/genai/consistency"):
        assert client.post(route, json={"draft": "d", "facts": facts},
                           headers=service_headers).status_code == 200
        (_role, _system, user) = recorder.calls[-1]
        assert user.count("- [annual_report:FY2025 p. ") == cap
        assert "- [2 further fact(s) not shown]" in user


def test_the_checks_are_given_the_rac_parameters_and_the_context_the_worker_sends(
        recorder, client, service_headers):
    """FX2H-2: the worker has sent `rac_parameters` to the materiality check and
    `context` to the consistency check since 4dac52e, and the routes never
    passed them to the model. Each is now a block of its own, before the facts.
    With the field empty, the turn is the one 73dd813 built."""
    mat = _case("materiality: every field, no knowledge block")
    rac = mat["body"]["rac_parameters"]
    assert rac and rac not in mat["user"]   # 73dd813 left it out
    assert client.post(mat["route"], json=mat["body"],
                       headers=service_headers).status_code == 200
    (_role, system, user) = recorder.calls[-1]
    assert system == mat["system"]
    assert user == mat["user"].replace("\n\nEXTRACTED FACTS:\n",
                                       f"\n\n{RAC_HEAD}\n{rac}\n\nEXTRACTED FACTS:\n", 1)
    con = _case("consistency: every field, no knowledge block")
    context = con["body"]["context"]
    assert context and context not in con["user"]
    assert client.post(con["route"], json=con["body"],
                       headers=service_headers).status_code == 200
    (_role, system, user) = recorder.calls[-1]
    assert system == con["system"]
    assert user == f"{CONTEXT_HEAD}\n{context}\n\n" + con["user"]
    # an empty or blank field is no block
    for case, field in ((mat, "rac_parameters"), (con, "context")):
        for empty in ("", "  \n "):
            assert client.post(case["route"], json={**case["body"], field: empty},
                               headers=service_headers).status_code == 200
            (_role, system, user) = recorder.calls[-1]
            assert (system, user) == (case["system"], case["user"]), (case["name"], empty)
    # the cases made on this tree hold both, with the knowledge block
    for name, head, field in (("materiality: the RAC parameters", RAC_HEAD, "rac_parameters"),
                              ("consistency: the context", CONTEXT_HEAD, "context")):
        case = _case(name)
        assert f"{head}\n{case['body'][field]}\n\n" in case["user"], name
        assert case["body"]["knowledge_block"]
