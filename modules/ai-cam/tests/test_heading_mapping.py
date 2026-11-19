"""Mapping a memo's sections onto the headings of the bank's OWN CAM template.

The formatter matched a section to a heading by reduced TEXT — exact, then
containment either way. That is exactly as good as the two wordings being
similar, which is not the same as their meaning the same thing. A bank whose
template says "Obligor Background & Group Structure" shares no substring with a
section named "Borrower Profile", so the content was appended at the end of the
document instead of landing where a committee reads it. Disclosed, never
silent — but on a template written in a bank's own voice it happens to many of
the twenty-six sections at once.

So the ladder gained a rung that reads meaning, and these tests are mostly about
keeping that rung in its place.

WHAT IS PINNED HERE

  * the ladder's ORDER: a model is never asked about a section text matching
    already placed, and cannot overrule one;
  * the CLOSED SET: an invented heading, a heading already claimed, a second
    answer for one section, and an answer about a section nobody asked about are
    each discarded rather than trusted;
  * the CONFIDENCE FLOOR: a weak proposal is dropped and the section appended,
    because appending is a visible imperfection and a wrong anchor is not;
  * the model runs at UPLOAD and never at export, which is what keeps
    `house.py`'s claim that an export is a pure function of stored content;
  * a template uploaded before any of this behaves exactly as it always did;
  * the document's own TITLE is not a section anchor.

See docs/adr/0032-a-heading-mapping-is-resolved-once-and-stored.md.
"""
from __future__ import annotations

import io

import pytest
from docx import Document
from fastapi.testclient import TestClient

import cam.services.genai.main as genai_main
from cam.services.output import headingmap as hm
from cam.services.output import house
from tests.conftest import make_service_headers

KEY = house.match_key


def template(headings: list[str], *, title: str = "CREDIT APPLICATION — FULL REVIEW") -> bytes:
    doc = Document()
    if title:
        doc.add_heading(title, 0)
    for text in headings:
        para = doc.add_paragraph(text)
        para.style = doc.styles["Heading 2"]
        doc.add_paragraph("[placeholder]")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def sections(*pairs) -> list[dict]:
    return [{"section_code": code, "name": name} for code, name in pairs]


# ------------------------------------------------------------- the ladder order

def test_text_matching_still_wins_and_the_model_is_not_asked_about_it():
    """The rung order is the whole design. A section the reduced text places is
    never offered to the model, so adding the model changed no outcome that was
    already decided — there is no configuration in which it overrules certainty.
    """
    secs = sections(("p2_financial_analysis", "Financial Analysis"),
                    ("borrower_profile", "Borrower Profile"))
    heads = ["2. Financial Analysis (AED'M)", "1. Obligor Background & Group Structure"]

    resolved = hm.deterministic(secs, heads, key=KEY)
    assert resolved.mapping["p2_financial_analysis"] == "2. Financial Analysis (AED'M)"
    assert "borrower_profile" not in resolved.mapping

    open_secs, open_heads = hm.candidates(secs, heads, resolved.mapping, key=KEY)
    assert [s["section_code"] for s in open_secs] == ["borrower_profile"]
    assert open_heads == ["1. Obligor Background & Group Structure"], (
        "a heading text matching already claimed must not be offered again")


def test_the_model_cannot_overrule_a_text_match_even_at_full_confidence():
    secs = sections(("p2_financial_analysis", "Financial Analysis"))
    heads = ["2. Financial Analysis (AED'M)", "Approvals"]
    resolved = hm.deterministic(secs, heads, key=KEY)
    hm.apply_ai(resolved, [{"section_code": "p2_financial_analysis",
                            "heading": "Approvals", "confidence": 1.0}], heads)
    assert resolved.mapping["p2_financial_analysis"] == "2. Financial Analysis (AED'M)"
    assert resolved.entries[0].source == hm.CONTAINS


def test_the_rung_that_reads_meaning_places_what_text_matching_could_not():
    """The case the feature exists for: no shared substring, same meaning."""
    secs = sections(("borrower_profile", "Borrower Profile"))
    heads = ["1. Obligor Background & Group Structure"]
    resolved = hm.deterministic(secs, heads, key=KEY)
    assert resolved.mapping == {}, "text matching must find nothing here"

    hm.apply_ai(resolved, [{"section_code": "borrower_profile",
                            "heading": "1. Obligor Background & Group Structure",
                            "confidence": 0.93, "reason": "both describe the obligor"}],
                heads, model_identity="test-model")
    assert resolved.mapping["borrower_profile"] == "1. Obligor Background & Group Structure"
    assert resolved.entries[0].source == hm.AI
    assert resolved.model_identity == "test-model"


# ------------------------------------------------------------- the closed set

@pytest.mark.parametrize("proposal,why", [
    ({"heading": "A Heading The Template Does Not Have", "confidence": 0.99},
     "an invented anchor"),
    ({"heading": "", "confidence": 0.99}, "an empty heading"),
])
def test_a_heading_the_template_does_not_carry_is_discarded(proposal, why):
    """A hallucinated anchor is structurally impossible rather than unlikely: the
    model's answer is checked against the template's own headings."""
    heads = ["1. Obligor Background"]
    resolved = hm.deterministic(sections(("borrower_profile", "Borrower Profile")),
                                heads, key=KEY)
    hm.apply_ai(resolved, [{"section_code": "borrower_profile", **proposal}], heads)
    assert resolved.mapping == {}, why
    assert resolved.entries[0].source == hm.UNMAPPED


def test_two_sections_cannot_land_on_one_heading():
    """First wins, and the second is visible rather than silently dropped: two
    sections written under one heading is content a reader cannot separate."""
    secs = sections(("a", "Alpha"), ("b", "Beta"))
    heads = ["Shared Heading"]
    resolved = hm.deterministic(secs, heads, key=KEY)
    hm.apply_ai(resolved, [
        {"section_code": "a", "heading": "Shared Heading", "confidence": 0.9},
        {"section_code": "b", "heading": "Shared Heading", "confidence": 0.95},
    ], heads)
    assert resolved.mapping == {"a": "Shared Heading"}
    assert "already claimed" in resolved.entries[1].reason


def test_a_second_answer_for_one_section_is_ignored():
    heads = ["First", "Second"]
    resolved = hm.deterministic(sections(("a", "Alpha")), heads, key=KEY)
    hm.apply_ai(resolved, [
        {"section_code": "a", "heading": "First", "confidence": 0.9},
        {"section_code": "a", "heading": "Second", "confidence": 0.99},
    ], heads)
    assert resolved.mapping == {"a": "First"}


def test_an_answer_about_a_section_nobody_asked_about_is_ignored():
    heads = ["First"]
    resolved = hm.deterministic(sections(("a", "Alpha")), heads, key=KEY)
    hm.apply_ai(resolved, [{"section_code": "ghost", "heading": "First",
                            "confidence": 0.99}], heads)
    assert "ghost" not in resolved.mapping


# --------------------------------------------------------- the confidence floor

def test_a_weak_proposal_is_dropped_and_the_section_appended():
    """Appending content a committee can SEE is a visible imperfection; filing it
    under a heading it does not belong to is an invisible one. Between the two
    this prefers the visible, every time."""
    heads = ["1. Obligor Background"]
    resolved = hm.deterministic(sections(("borrower_profile", "Borrower Profile")),
                                heads, key=KEY)
    hm.apply_ai(resolved, [{"section_code": "borrower_profile",
                            "heading": "1. Obligor Background",
                            "confidence": hm.MIN_AI_CONFIDENCE - 0.01}], heads)
    assert resolved.mapping == {}
    entry = resolved.entries[0]
    assert entry.source == hm.UNMAPPED
    assert "below the" in entry.reason, "the reason must name the floor it missed"
    assert f"{hm.MIN_AI_CONFIDENCE:.2f}" in entry.reason


def test_the_floor_is_inclusive_at_its_own_value():
    heads = ["1. Obligor Background"]
    resolved = hm.deterministic(sections(("borrower_profile", "Borrower Profile")),
                                heads, key=KEY)
    hm.apply_ai(resolved, [{"section_code": "borrower_profile",
                            "heading": "1. Obligor Background",
                            "confidence": hm.MIN_AI_CONFIDENCE}], heads)
    assert resolved.mapping["borrower_profile"] == "1. Obligor Background"


@pytest.mark.parametrize("bad", ["not-a-number", None, {}])
def test_an_unparseable_confidence_is_zero_not_an_error(bad):
    heads = ["1. Obligor Background"]
    resolved = hm.deterministic(sections(("borrower_profile", "Borrower Profile")),
                                heads, key=KEY)
    hm.apply_ai(resolved, [{"section_code": "borrower_profile",
                            "heading": "1. Obligor Background", "confidence": bad}], heads)
    assert resolved.mapping == {}


# ------------------------------------------------- an administrator's own answer

def test_an_administrator_overrules_every_rung():
    heads = ["First", "Second"]
    resolved = hm.deterministic(sections(("a", "Alpha")), heads, key=KEY)
    hm.apply_ai(resolved, [{"section_code": "a", "heading": "First", "confidence": 0.99}],
                heads)
    assert resolved.entries[0].source == hm.AI
    hm.apply_manual(resolved, {"a": "Second"}, heads)
    assert resolved.mapping == {"a": "Second"}
    assert resolved.entries[0].source == hm.MANUAL


def test_an_override_to_nothing_is_a_deliberate_append_and_is_remembered():
    """The bank's template may genuinely have no home for a section. Saying so
    once must stop the platform proposing one — otherwise the surface argues back
    on every re-resolve, and an administrator learns to ignore it."""
    heads = ["First"]
    resolved = hm.deterministic(sections(("a", "First")), heads, key=KEY)
    assert resolved.mapping == {"a": "First"}
    hm.apply_manual(resolved, {"a": ""}, heads)
    # The empty string is IN the mapping, not missing from it. `mapping` is what
    # is stored and handed to the formatter, and an absent code means "no record,
    # ask the ladder" — the opposite of what was decided here.
    assert resolved.mapping == {"a": ""}
    entry = resolved.entries[0]
    assert entry.source == hm.MANUAL and entry.heading == ""
    assert "append" in entry.reason
    assert resolved.unclaimed == ["First"], "the freed heading is unclaimed again"


def test_an_override_naming_a_heading_the_template_lacks_is_refused():
    heads = ["First"]
    resolved = hm.deterministic(sections(("a", "First")), heads, key=KEY)
    hm.apply_manual(resolved, {"a": "Invented"}, heads)
    assert resolved.mapping == {"a": "First"}, "the anchor has to exist"


# --------------------------------------------------------------- the title

def test_the_documents_own_title_is_not_a_section_anchor():
    """`headings` reports the whole structure, including the cover title, which is
    right for showing an administrator what the formatter sees. It is wrong as
    the set a mapping chooses from: a section placed under the title would be
    written above the first real heading.

    Found by offering the title to the model and watching it taken — the word
    overlap between a document title and a section about the credit application
    is high, and nothing in the set said the title differed in kind.
    """
    raw = template(["1. Obligor Background"], title="CREDIT APPLICATION — FULL REVIEW")
    assert "CREDIT APPLICATION — FULL REVIEW" in house.headings(raw)
    assert house.section_headings(raw) == ["1. Obligor Background"]


# ------------------------------------------------- the formatter, at export time

def test_a_stored_mapping_is_consulted_and_no_model_is_involved():
    raw = template(["1. Obligor Background & Group Structure"])
    cam = {"sections": [{"section_code": "borrower_profile", "name": "Borrower Profile",
                         "content": "Acme Steel is a mid-size producer."}]}
    stored = {"borrower_profile": "1. Obligor Background & Group Structure"}
    mapping, report = house.match(raw, cam["sections"], stored=stored,
                                  by_model=["borrower_profile"])
    assert mapping == stored
    assert report.used_stored_mapping is True
    assert report.sections_placed_by_model == ["borrower_profile"]
    assert report.sections_without_heading == []


def test_a_template_with_no_stored_mapping_behaves_exactly_as_it_always_did():
    """Backward compatibility, pinned. Every template uploaded before this
    existed carries no mapping, and must fall through to the ladder."""
    raw = template(["2. Financial Analysis (AED'M)"])
    secs = sections(("p2_financial_analysis", "Financial Analysis"))
    with_none, report = house.match(raw, secs)
    assert with_none == {"p2_financial_analysis": "2. Financial Analysis (AED'M)"}
    assert report.used_stored_mapping is False
    assert report.sections_placed_by_model == []


def test_a_stored_heading_this_template_lacks_falls_back_to_the_ladder():
    """Should be impossible — the mapping lives on the row with the bytes — and
    honouring it would anchor content to a heading that is not there."""
    raw = template(["2. Financial Analysis (AED'M)"])
    secs = sections(("p2_financial_analysis", "Financial Analysis"))
    mapping, _report = house.match(raw, secs,
                                   stored={"p2_financial_analysis": "A Heading Long Gone"})
    assert mapping == {"p2_financial_analysis": "2. Financial Analysis (AED'M)"}


def test_the_administrator_s_append_survives_the_round_trip_to_the_export():
    """The join the two tests either side of this one each half-covered.

    `apply_manual` recorded the decision and `house.match` honoured it, both
    provably — but what `apply_manual` wrote was not what `match` was handed.
    The decision was kept on `entries`, which is the record an administrator
    reads, while `mapping` — the dict that is persisted as `row.mapping` and
    passed to the formatter as `stored` — had the code removed. So the export
    put the section back under the heading they had just rejected, reported
    `used_stored_mapping: True`, and called the result clean.
    """
    heads = ["2. Financial Analysis (AED'M)"]
    secs = sections(("p2_financial_analysis", "Financial Analysis"))
    resolved = hm.deterministic(secs, heads, key=KEY)
    assert resolved.mapping == {"p2_financial_analysis": heads[0]}, "the ladder places it"

    hm.apply_manual(resolved, {"p2_financial_analysis": ""}, heads)

    # exactly what output/main.py persists and _stored_mapping hands back
    stored = dict(resolved.mapping)
    assert stored == {"p2_financial_analysis": ""}, "the decision is carried, not dropped"

    mapping, report = house.match(template(heads), secs, stored=stored)
    assert mapping == {}, "the heading they rejected must not be re-used"
    assert report.used_stored_mapping
    assert report.sections_without_heading == ["p2_financial_analysis"]
    assert resolved.unclaimed == heads, "and the heading is free again"


def test_a_stored_empty_heading_is_honoured_as_append_not_re_guessed():
    """The one case where the stored mapping must BEAT the ladder: an
    administrator said this section has no home, and the ladder would have found
    one."""
    raw = template(["2. Financial Analysis (AED'M)"])
    secs = sections(("p2_financial_analysis", "Financial Analysis"))
    mapping, report = house.match(raw, secs, stored={"p2_financial_analysis": ""})
    assert mapping == {}
    assert report.sections_without_heading == ["p2_financial_analysis"]


# ------------------------------------------------------- the genai endpoint

@pytest.fixture(scope="module")
def genai():
    with TestClient(genai_main.app) as client:
        yield client


SVC = None


def _map(genai, sections_in, headings_in):
    return genai.post("/api/genai/map-headings",
                      json={"sections": sections_in, "headings": headings_in},
                      headers=make_service_headers("output")).json()


def test_the_endpoint_is_closed_to_user_tokens(genai):
    """The GenAI plane is service-only (NFR-10) and a mapping call is no
    exception: it is reached from an upload, by the output service."""
    from tests.conftest import make_user_headers
    resp = genai.post("/api/genai/map-headings",
                      json={"sections": [{"section_code": "a"}], "headings": ["H"]},
                      headers=make_user_headers("admin1", ["business_admin"]))
    assert resp.status_code in (401, 403)


def test_offline_the_mapping_call_proposes_and_never_places(genai):
    """With no model configured the stand-in answers by word overlap and caps
    itself below the resolver's floor, so the AI rung places NOTHING.

    That is the honest outcome. Inventing a mapping on the strength of a word
    count would put content under a bank's heading and stamp the export with a
    model identity that never ran.
    """
    body = _map(genai,
                [{"section_code": "borrower_profile", "name": "Borrower Profile",
                  "purpose": "Describe the obligor, its group structure and ownership."}],
                ["1. Obligor Background & Group Structure"])
    assert body["offline"] is True
    for proposal in body["mappings"]:
        assert proposal["confidence"] < hm.MIN_AI_CONFIDENCE, (
            "an offline word count must never clear the floor")


def test_the_endpoint_enforces_the_closed_set_itself(genai, monkeypatch):
    """Validation lives at the endpoint as well as in the resolver. Two layers
    because they fail differently: the endpoint sees the raw reply and can say
    WHY something was discarded, which is the most useful thing an administrator
    can be told about a mapping that came back thin.
    """
    import json

    class Reply:
        content = json.dumps({"mappings": [
            {"section_code": "a", "heading": "Real Heading", "confidence": 0.9},
            {"section_code": "a", "heading": "Real Heading", "confidence": 0.9},
            {"section_code": "b", "heading": "Invented", "confidence": 0.9},
            {"section_code": "ghost", "heading": "Real Heading", "confidence": 0.9},
        ]})
        model = "test-model"
        usage: dict = {}

    monkeypatch.setattr(genai_main, "get_provider",
                        lambda: type("P", (), {"map_headings": lambda *a, **k: Reply()})())
    body = _map(genai, [{"section_code": "a", "name": "Alpha"},
                        {"section_code": "b", "name": "Beta"}], ["Real Heading"])
    assert body["mappings"] == [{"section_code": "a", "heading": "Real Heading",
                                 "confidence": 0.9, "reason": ""}]
    why = {d["why"] for d in body["discarded"]}
    assert "a heading this template does not carry" in why
    assert "a second answer for a section already answered" in why
    assert "a section this request did not ask about" in why


def test_a_reply_that_is_not_json_fails_open(genai, monkeypatch):
    """A template upload must never fail because a model replied with prose."""
    class Reply:
        content = "Certainly! Here are the mappings you asked for:"
        model = "test-model"
        usage: dict = {}

    monkeypatch.setattr(genai_main, "get_provider",
                        lambda: type("P", (), {"map_headings": lambda *a, **k: Reply()})())
    body = _map(genai, [{"section_code": "a", "name": "Alpha"}], ["Real Heading"])
    assert body["mappings"] == []
    assert any("not parseable" in d["why"] for d in body["discarded"])
