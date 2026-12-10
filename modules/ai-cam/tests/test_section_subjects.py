"""Section subjects (FR-D12): who each section is written about, and whether the
parties are covered together or one at a time.

The bank's rules, in its own words: identified sections need separate commentary
per obligor; Part I, the summary, needs one combined commentary; where repayment
depends wholly on a guarantor or insurer, those providers are assessed in the
obligor's place. All three are the same two properties on a template section, and
both are CONFIGURATION — which sections need obligor-by-obligor commentary is a
credit judgement the bank changes without a release.
"""
from __future__ import annotations

import pytest

from cam.services.master_config.schemas import validate_payload
from cam.services.orchestration.main import _repayment_source, _section_subjects
from cam.services.orchestration import worker
from cam.services.orchestration.worker import _merge_subject_blocks

OBLIGOR_A = {"id": "b1", "name": "Emirates Steel Industries PJSC", "kind": "borrower"}
OBLIGOR_B = {"id": "b2", "name": "Emirates Steel Trading LLC", "kind": "borrower"}
GUARANTOR = {"id": "g1", "name": "Al Futtaim Holding LLC", "kind": "guarantor"}
INSURER = {"id": "i1", "name": "Etihad Credit Insurance", "kind": "insurer"}

PER_ENTITY = {"section_code": "p2_financial_analysis", "subject": "repayment_source",
              "commentary": "per_entity"}
COMBINED = {"section_code": "p1_credit_summary", "subject": "repayment_source",
            "commentary": "combined"}
TRANSACTION = {"section_code": "p2_credit_structure", "subject": "transaction",
               "commentary": "combined"}


def case(**kw) -> dict:
    base = {"borrower_name": OBLIGOR_A["name"], "parties": [OBLIGOR_A],
            "repayment_support_dependent": False}
    return {**base, **kw}


# ---- who the memo assesses ------------------------------------------------

def test_normally_the_obligors_are_the_repayment_source():
    got = _repayment_source(case(parties=[OBLIGOR_A, OBLIGOR_B, GUARANTOR]))
    assert [p["name"] for p in got] == [OBLIGOR_A["name"], OBLIGOR_B["name"]]


def test_full_support_dependence_puts_the_providers_in_the_obligor_s_place():
    """Not alongside the obligor — INSTEAD of it. That is what the flag means: a
    memo that keeps analysing the obligor's cash flow has answered the wrong
    question."""
    got = _repayment_source(case(parties=[OBLIGOR_A, GUARANTOR, INSURER],
                                 repayment_support_dependent=True))
    assert [p["name"] for p in got] == [GUARANTOR["name"], INSURER["name"]]
    assert OBLIGOR_A["name"] not in [p["name"] for p in got]


def test_support_dependence_with_no_provider_falls_back_to_the_obligors():
    """Defensive: intake rejects this combination, but a memo must never end up
    with nothing to assess."""
    got = _repayment_source(case(parties=[OBLIGOR_A], repayment_support_dependent=True))
    assert [p["name"] for p in got] == [OBLIGOR_A["name"]]


def test_a_transaction_predating_parties_still_resolves_to_its_borrower():
    got = _repayment_source({"borrower_name": "Legacy Ltd", "parties": []})
    assert [p["name"] for p in got] == ["Legacy Ltd"]


# ---- how many jobs a configured section produces --------------------------

def test_a_per_entity_section_produces_one_job_per_obligor():
    subjects = _section_subjects(PER_ENTITY, case(parties=[OBLIGOR_A, OBLIGOR_B]))
    assert [s["name"] for s in subjects] == [OBLIGOR_A["name"], OBLIGOR_B["name"]]


def test_a_single_obligor_needs_no_per_entity_split():
    """One block labelled with the only party's name is noise above a heading
    that already names the borrower."""
    assert _section_subjects(PER_ENTITY, case(parties=[OBLIGOR_A])) == [None]


def test_part_one_is_never_split_however_many_parties():
    assert _section_subjects(COMBINED, case(parties=[OBLIGOR_A, OBLIGOR_B])) == [None]


def test_a_transaction_section_is_never_split():
    assert _section_subjects(TRANSACTION, case(parties=[OBLIGOR_A, OBLIGOR_B])) == [None]


def test_multiple_guarantors_are_iterated_when_they_are_the_repayment_source():
    """The bank's case 4: several providers and an obligor with no standing — the
    providers are treated as the obligors and commented on one at a time."""
    subjects = _section_subjects(PER_ENTITY, case(
        parties=[OBLIGOR_A, GUARANTOR, INSURER], repayment_support_dependent=True))
    assert [s["name"] for s in subjects] == [GUARANTOR["name"], INSURER["name"]]


# ---- the pairing that cannot mean anything --------------------------------

def _template(**section_kw) -> dict:
    section = {"order": 1, "section_code": "s1", "mandatory": True, **section_kw}
    return {"name": "Test template", "segment": "wb", "relationship": "etb",
            "sections": [section], "required_doc_types": []}


def test_per_entity_commentary_on_the_transaction_is_rejected_at_save_time():
    _, errors = validate_payload("template", "t1",
                                 _template(subject="transaction", commentary="per_entity"),
                                 doctype_codes=set(), prompt_keys={"s1"},
                                 industry_codes=set())
    assert any("single subject" in e for e in errors), errors


def test_the_valid_pairings_save():
    for subject, commentary in (("transaction", "combined"),
                                ("repayment_source", "combined"),
                                ("repayment_source", "per_entity")):
        _, errors = validate_payload("template", "t1",
                                     _template(subject=subject, commentary=commentary),
                                     doctype_codes=set(), prompt_keys={"s1"},
                                     industry_codes=set())
        assert errors == [], (subject, commentary, errors)


def test_sections_default_to_one_combined_commentary_about_the_transaction():
    """An existing published template must keep behaving exactly as before."""
    normalised, errors = validate_payload("template", "t1", _template(),
                                          doctype_codes=set(), prompt_keys={"s1"},
                                          industry_codes=set())
    assert errors == []
    assert normalised["sections"][0]["subject"] == "transaction"
    assert normalised["sections"][0]["commentary"] == "combined"


# ---- one memo section, whatever the fan-out ------------------------------

class _Job:
    def __init__(self, code, name, order, subject, kind="borrower", content="x"):
        self.section_code, self.name, self.order_no = code, name, order
        self.subject_name, self.subject_kind, self.content = subject, kind, content
        self.part, self.fixed_format = "PART II", False


def test_per_entity_blocks_merge_into_one_section_under_party_headings():
    """The fan-out is a generation detail. The document's shape — one section per
    configured section, under its part heading — must be unchanged, or exports,
    editing and regeneration all shift under the analyst."""
    merged = _merge_subject_blocks([
        _Job("p2_fa", "Financial Analysis", 6, OBLIGOR_B["name"], content="Trading fell."),
        _Job("p2_fa", "Financial Analysis", 6, OBLIGOR_A["name"], content="Industries rose."),
        _Job("p2_cs", "Credit Structure", 1, "", "", "A 5-year term loan."),
    ])
    assert [s["section_code"] for s in merged] == ["p2_cs", "p2_fa"]
    fa = merged[1]
    assert fa["part"] == "PART II" and fa["name"] == "Financial Analysis"
    assert fa["content"] == (f"### {OBLIGOR_A['name']}\n\nIndustries rose.\n\n"
                             f"### {OBLIGOR_B['name']}\n\nTrading fell.")
    # a single-subject section is untouched — no heading is invented for it
    assert merged[0]["content"] == "A 5-year term loan."


def test_an_empty_party_block_does_not_leave_a_dangling_heading():
    merged = _merge_subject_blocks([
        _Job("p2_fa", "Financial Analysis", 6, OBLIGOR_A["name"], content="Industries rose."),
        _Job("p2_fa", "Financial Analysis", 6, OBLIGOR_B["name"], content="   "),
    ])
    assert merged[0]["content"] == f"### {OBLIGOR_A['name']}\n\nIndustries rose."


def test_the_seeded_configuration_matches_the_agreed_table():
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.prompts import SECTION_SUBJECTS, TEMPLATES
    finally:
        sys.path.pop(0)

    per_entity = {c for c, (_s, comm) in SECTION_SUBJECTS.items() if comm == "per_entity"}
    assert per_entity == {"p2_financial_analysis", "p2_cashflow_projections", "p2_risk_rating",
                          "p2_account_conduct", "p2_ownership_management",
                          "p2_business_assessment", "p2_banking_relationships"}
    # Part I is the summary: combined, always
    assert all(comm == "combined" for code, (_s, comm) in SECTION_SUBJECTS.items()
               if code.startswith("p1_"))
    # and every configured section carries the pair, so nothing falls back silently
    for template in TEMPLATES:
        for section in template["payload"]["sections"]:
            assert section["subject"] and section["commentary"], section["section_code"]


# ---- {{subject_name}}: who the current block is about ----------------------

def _placeholders(subject_name: str, borrower: str = "Meydan Infra SPV Ltd") -> dict:
    """The placeholder map the worker builds for one section job."""
    class _Run:
        id = "r1"
        borrower_name = borrower
        applied_preferences = None
        resolution = {
            "sections": [{"section_code": "p2_financial_analysis",
                          "prompt": {"payload": {"prompt_text": "Assess {{subject_name}}.",
                                                 "section_name": "Financial Analysis"},
                                     "version": 1}}],
            "template": {}, "case": {}, "presentation": {},
        }

    class _Job:
        section_code = "p2_financial_analysis"
        fixed_format = False
        length_guidance = ""
        input_docs: list = []
        depends_on: list = []
        subject_kind = "guarantor" if subject_name else ""

    _Job.subject_name = subject_name
    return worker._section_payload(_Run(), _Job())


def test_subject_name_is_the_party_whose_block_is_being_drafted():
    """On a support-dependent facility the block is about a GUARANTOR, so this
    placeholder must not resolve to the transaction's borrower."""
    payload = _placeholders("Al Futtaim Holding LLC")
    assert payload["placeholders"]["subject_name"] == "Al Futtaim Holding LLC"
    # and {{borrower_name}} keeps its existing meaning, so the 26 authored
    # prompts do not change meaning underneath them
    assert payload["placeholders"]["borrower_name"] == "Meydan Infra SPV Ltd"
    assert "Assess Al Futtaim Holding LLC." in payload["layers"]["section_prompt"]


def test_subject_name_falls_back_to_the_borrower_where_there_is_no_single_subject():
    """A combined section has no one subject, so a prompt using the placeholder
    unconditionally still gets a usable value rather than a blank."""
    payload = _placeholders("")
    assert payload["placeholders"]["subject_name"] == "Meydan Infra SPV Ltd"


def test_subject_name_is_a_recognised_placeholder():
    from cam.common.placeholders import ALLOWED_SCALARS, validate_placeholders
    assert "subject_name" in ALLOWED_SCALARS
    assert validate_placeholders("Assess {{subject_name}}.", set()) == []


def test_subject_role_names_what_the_party_is_to_the_transaction():
    """A guarantor's block must not read like an obligor's."""
    assert worker.subject_role("guarantor") == "guarantor"
    assert worker.subject_role("insurer") == "insurer / ECA"
    assert worker.subject_role("borrower") == "obligor"
    # a job with no kind (legacy, or a section with no single subject)
    assert worker.subject_role("") == "obligor"
    assert worker.subject_role(None) == "obligor"


def test_the_block_instruction_and_the_placeholder_agree_on_the_role():
    """They were two copies of the same mapping. One definition now, because a
    prompt that calls the subject an obligor under an instruction calling it a
    guarantor is worse than either alone."""
    payload = _placeholders("Al Futtaim Holding LLC")
    assert payload["placeholders"]["subject_role"] == "guarantor"
    assert "(guarantor)" in payload["layers"]["section_prompt"]


def test_every_per_entity_prompt_addresses_its_subject_by_name_and_role():
    """The seeded configuration and the seeded prompts have to agree: a section
    drafted once per party must say which party, or the model writes the whole
    section again for each of them."""
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.prompts import SECTION_SUBJECTS, SECTIONS
    finally:
        sys.path.pop(0)

    per_entity = {c for c, (_s, cm) in SECTION_SUBJECTS.items() if cm == "per_entity"}
    assert per_entity, "no per-entity sections configured"
    by_code = {s["section_code"]: s["prompt_text"] for s in SECTIONS}
    for code in per_entity:
        text = by_code[code]
        assert "{{subject_name}}" in text, code
        assert "{{subject_role}}" in text, code
        # the transaction is still named, so a guarantor's block knows whose deal
        # it is standing behind
        assert "{{borrower_name}}" in text, code
    # and a combined/transaction section must NOT address a single subject
    for code, (_s, commentary) in SECTION_SUBJECTS.items():
        if commentary == "combined":
            assert "{{subject_name}}" not in by_code[code], code


def test_the_offline_composer_names_the_subject_not_the_borrower():
    """The mock provider never reads the prompt — it composes from the resolved
    placeholder map — so resolving {{subject_name}} into the prompt does not reach
    it. Without this it prints "Assessment of <borrower>" under a guarantor's
    heading, which is what the demo memo actually showed."""
    from cam.common.config import get_settings
    from cam.services.genai.providers import MockProvider

    provider = MockProvider(get_settings("genai"))
    out = provider.generate(
        {"placeholders": {"borrower_name": "Meydan Infra SPV Ltd",
                          "subject_name": "Al Futtaim Holding LLC",
                          "industry_name": "Contracting"},
         "grounding_docs": [{"label": "audited_financials", "text": "Revenue was USD 4,100m."}]},
        "system", "user")
    assert "Assessment of Al Futtaim Holding LLC" in out.content
    assert "Meydan Infra SPV Ltd" not in out.content
    # a combined section has no subject of its own and is unchanged
    combined = provider.generate(
        {"placeholders": {"borrower_name": "Meydan Infra SPV Ltd",
                          "subject_name": "Meydan Infra SPV Ltd"},
         "grounding_docs": []}, "system", "user")
    assert "Assessment of Meydan Infra SPV Ltd" in combined.content


def test_a_lone_obligor_needs_no_label_but_a_lone_guarantor_does():
    """Collapsing a single subject is right for an obligor — the memo is titled
    after it — and wrong for a support provider, which is a different legal
    entity from the one on the title. Collapsed, the block claimed to be the
    obligor's while being grounded on the guarantor's accounts."""
    lone_obligor = {"borrower_name": OBLIGOR_A["name"], "parties": [OBLIGOR_A]}
    assert _section_subjects(PER_ENTITY, lone_obligor) == [None]

    lone_guarantor = {"borrower_name": OBLIGOR_A["name"],
                      "parties": [OBLIGOR_A, GUARANTOR],
                      "repayment_support_dependent": True}
    assert _section_subjects(PER_ENTITY, lone_guarantor) == [GUARANTOR]

    lone_insurer = {"borrower_name": OBLIGOR_A["name"],
                    "parties": [OBLIGOR_A, INSURER],
                    "repayment_support_dependent": True}
    assert _section_subjects(PER_ENTITY, lone_insurer) == [INSURER]

    # and a transaction-subject section is unaffected either way
    assert _section_subjects({"section_code": "p2_credit_structure",
                              "subject": "transaction",
                              "commentary": "combined"}, lone_guarantor) == [None]
