"""Policy & RAC deviation agent (FR-D09): the memo-level pass that assesses the
drafted CAM against the transaction's resolved policy + RAC checklist and writes
the deviations section.
"""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

import cam.services.genai.main as genai_main
import cam.services.orchestration.main as orch
from cam.services.genai import agents
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.worker import build_deviation_section
from tests.conftest import make_service_headers
from tests.test_orchestration import (DOCS, FIN_TEXT, _create_run,  # noqa: F401
                                      wired)

SERVICE = make_service_headers("orchestration")

CHECKLIST = [
    {"ref": "policy:generic:kyc", "kind": "policy", "code": "kyc", "severity": "breach",
     "source": "generic", "source_name": "Group credit policy",
     "statement": "KYC and beneficial-ownership verification must be complete",
     "subject": "KYC and beneficial-ownership verification must be complete",
     "guidance": "Obtain the KYC pack before submission."},
    {"ref": "rac:term_loan:dscr", "kind": "rac", "code": "dscr", "severity": "deviation",
     "source": "product:term_loan", "source_name": "Term loan RAC",
     "statement": "DSCR must be at least 1.25 x", "subject": "DSCR",
     "guidance": "Restructure or add security below 1.25x."},
    {"ref": "rac:generic:leverage", "kind": "rac", "code": "leverage", "severity": "advisory",
     "source": "generic", "source_name": "Group RAC",
     "statement": "Debt/EBITDA must be at most 3.5 x", "subject": "Debt/EBITDA"},
]


# ---- the rendered section -------------------------------------------------

def test_the_two_halves_are_reported_apart_and_in_their_own_words():
    """A credit-policy control and a target-market parameter are different claims
    (ADR-0012). Pooling them made "compliant" mean either "a required control was
    met" or "the obligor happens to sit inside an envelope nobody asked about"."""
    findings = [
        {"ref": "rac:generic:leverage", "status": "outside", "observed": "4.1x",
         "rationale": "leverage sits above the negotiated ceiling"},
        {"ref": "policy:generic:kyc", "status": "deviation", "observed": "",
         "rationale": "no KYC pack is evidenced"},
        {"ref": "rac:term_loan:dscr", "status": "within", "observed": "1.4x",
         "rationale": "inside the parameter"},
    ]
    md = build_deviation_section(CHECKLIST, findings, "assessed 3 items")
    # the halves are counted separately, so neither number means two things
    assert "1 credit-policy check(s): **1 deviation(s)**" in md
    assert "2 risk-acceptance parameter(s): **1 exception(s)**, 1 within the criteria" in md
    # ...and headed separately, in each half's own language
    assert "### Credit policy" in md
    assert "### Risk-acceptance criteria (TM-RAC)" in md
    assert md.index("### Credit policy") < md.index("### Risk-acceptance criteria")
    assert "**Deviations identified**" in md and "**Exceptions highlighted**" in md
    # a parameter departure is an exception to justify, NOT a breach of a control
    assert "not a breach of a control" in md
    # each is attributed, and each half asks for the right thing
    # the policy's NAME is credit information a committee needs; its key is a
    # platform identifier and is not printed into the memo
    assert "Group credit policy" in md
    assert "policy:generic:kyc" not in md
    assert "Required action: Obtain the KYC pack before submission." in md
    assert "Actual position: 4.1x" in md
    # a parameter inside the envelope is recorded, never presented as compliance
    assert "**Within the criteria**" in md and "DSCR must be at least 1.25 x" in md
    assert "rac:term_loan:dscr" not in md
    assert "### Compliant" not in md


def test_an_unpositioned_parameter_is_not_reported_as_a_missing_control():
    """The failure this separation exists to stop: an obligor the pack cannot
    position was reported as a control the bank required and did not get."""
    md = build_deviation_section(CHECKLIST, [], "")
    assert "1 credit-policy check(s): **0 deviation(s)**, 0 compliant, 1 not assessable" in md
    assert "2 risk-acceptance parameter(s): **0 exception(s)**, 0 within the criteria, " \
           "2 not positioned" in md
    # the control gap says it is a gap...
    assert "**Not assessable from the submitted documents**" in md
    assert "A control that cannot be assessed is a gap" in md
    # ...and the parameter says the opposite, because it is not a gap
    assert "**Not positioned from the submitted documents**" in md
    assert "a disclosure, not a finding either way" in md


def test_a_status_from_the_wrong_vocabulary_is_still_reported(monkeypatch):
    """An item whose status matched no bucket used to be rendered in NO subsection
    of the annexure — present in the verdicts so not "missing", and matching
    nothing so printed nowhere. Vanishing is worse than being reported wrongly."""
    md = build_deviation_section(
        CHECKLIST, [{"ref": c["ref"], "status": "gibberish"} for c in CHECKLIST], "")
    for item in CHECKLIST:
        # identified by what it REQUIRES, not by its key — the key is platform
        # plumbing and is no longer printed into the memo
        assert item["statement"] in md, item["ref"]
        assert item["ref"] not in md, item["ref"]
    assert "1 not assessable" in md and "2 not positioned" in md


def test_item_without_a_verdict_is_never_reported_compliant():
    md = build_deviation_section(CHECKLIST, [], "")
    assert "no outcome was returned for this item" in md
    assert "**Compliant**" not in md and "**Within the criteria**" not in md


def test_not_assessable_is_reported_not_passed():
    findings = [{"ref": c["ref"],
                 "status": "not_positioned" if c.get("kind") == "rac" else "not_assessable",
                 "rationale": "no evidence in the memo"} for c in CHECKLIST]
    md = build_deviation_section(CHECKLIST, findings, "")
    assert "1 not assessable" in md and "2 not positioned" in md
    assert "require further evidence" in md
    assert "No deviations were identified against the applicable credit policy." in md
    assert "No parameter was found outside the criteria." in md


def test_no_checklist_and_unavailable_are_distinguished():
    none_configured = build_deviation_section([], [], "")
    assert "nothing to assess" in none_configured
    assert "no risk-acceptance sheet was uploaded" in none_configured
    outage = build_deviation_section([], [], "", unavailable=True)
    assert "could not be resolved" in outage and "not a clean opinion" in outage


# ---- the genai endpoint ---------------------------------------------------

def test_genai_deviations_sanitises_verdicts(monkeypatch):
    class FakeProvider:
        model = "fake"

        def deviations(self, request, system, user):
            from cam.services.genai.providers import GenResult
            return GenResult(content=json.dumps({"findings": [
                {"ref": "policy:generic:kyc", "status": "deviation", "observed": "x",
                 "rationale": "r"},
                {"ref": "rac:term_loan:dscr", "status": "made_up_status"},
                {"status": "deviation"},  # no ref -> dropped
            ], "notes": "n"}), model="fake", usage={"input_tokens": 1, "output_tokens": 2})

    monkeypatch.setattr(genai_main, "get_provider", lambda: FakeProvider())
    with TestClient(genai_main.app) as c:
        r = c.post("/api/genai/deviations",
                   json={"checklist": CHECKLIST, "sections": [], "facts": []}, headers=SERVICE)
    assert r.status_code == 200
    body = r.json()
    assert [f["ref"] for f in body["findings"]] == ["policy:generic:kyc", "rac:term_loan:dscr"]
    # an unrecognised status falls to the "could not conclude" end of the item's
    # OWN vocabulary — never to the favourable end of either
    assert body["findings"][1]["status"] == "not_positioned"   # the rac item
    assert body["findings"][0]["status"] == "deviation"


def test_genai_deviations_unparseable_reply_yields_no_verdicts(monkeypatch):
    class BadProvider:
        model = "fake"

        def deviations(self, request, system, user):
            from cam.services.genai.providers import GenResult
            return GenResult(content="not json at all", model="fake", usage={})

    monkeypatch.setattr(genai_main, "get_provider", lambda: BadProvider())
    with TestClient(genai_main.app) as c:
        r = c.post("/api/genai/deviations", json={"checklist": CHECKLIST}, headers=SERVICE)
    assert r.json()["findings"] == []  # fail-open: no invented verdicts


def test_genai_deviations_is_service_only():
    from tests.conftest import make_user_headers
    with TestClient(genai_main.app) as c:
        r = c.post("/api/genai/deviations", json={"checklist": []},
                   headers=make_user_headers("analyst1", ["analyst"]))
    assert r.status_code == 403


def test_mock_provider_never_passes_an_unevidenced_item():
    out = agents.mock_deviations({
        "checklist": [{"ref": "a", "subject": "Capacity utilisation must exceed 70%"},
                      {"ref": "b", "subject": "KYC verification must be complete"}],
        "sections": [{"content": "Capacity utilisation averaged 82% through FY2025."}],
        "facts": []})
    by_ref = {f["ref"]: f["status"] for f in out["findings"]}
    assert by_ref["a"] == "compliant"
    assert by_ref["b"] == "not_assessable"  # absent evidence is never a pass


def test_mock_provider_positions_a_numeric_parameter_arithmetically():
    """The offline stand-in could not emit a departure at all, so the demo never
    showed the exception path the whole feature exists for. A parameter with a
    limit and a fact with a figure is a comparison it can genuinely make."""
    out = agents.mock_deviations({
        "checklist": [
            {"ref": "lev", "kind": "rac", "metric": "Gross Leverage", "operator": "lte",
             "threshold": "2.0", "unit": "x", "subject": "Gross Leverage"},
            {"ref": "icr", "kind": "rac", "metric": "Interest Cover Ratio", "operator": "gte",
             "threshold": "2.0", "unit": "x", "subject": "Interest Cover Ratio"},
            {"ref": "ten", "kind": "rac", "metric": "Concession tenor", "operator": "gte",
             "threshold": "facility tenor", "subject": "Concession tenor"}],
        "sections": [{"content": "Gross Leverage 3.4x; Interest Cover Ratio 3.1x."}],
        "facts": [{"item": "Gross Leverage", "value": "3.4", "unit": "x",
                   "quote": "Gross Leverage 3.4x"},
                  {"item": "Interest Cover Ratio", "value": "3.1", "unit": "x",
                   "quote": "Interest Cover Ratio 3.1x"}]})
    by_ref = {f["ref"]: f for f in out["findings"]}
    assert by_ref["lev"]["status"] == "outside" and by_ref["lev"]["observed"] == "3.4x"
    assert by_ref["icr"]["status"] == "within" and by_ref["icr"]["observed"] == "3.1x"
    # a parameter with no numeric limit is disclosed, never guessed as an exception
    assert by_ref["ten"]["status"] == "not_positioned"


# ---- the run pipeline ----------------------------------------------------

# The RAC sheet this case is judged against. Prose, with the reference code the
# criterion's `ref` is built from — a document written for a human, because that
# is what a relationship team uploads (ADR-0010).
RAC_SHEET = """RISK ACCEPTANCE CRITERIA — TERM LOAN
Obligor: Acme Steel Ltd
Approved by: Credit Executive Committee

RAC_DSCR_01  Debt Service Cover Ratio must be at least 1.25x, tested against the forward \
twelve-month schedule. Classification: deviation.
"""


def _with_policy(monkeypatch):
    """The MASTER half: credit policy only. Risk-acceptance criteria no longer
    resolve from a master, so a double that returned them would be testing a code
    path that has been deleted."""
    monkeypatch.setattr(resolver, "fetch_checklist", lambda country, products, industry: {
        "policy_items": [{"code": "kyc", "requirement": "KYC must be complete",
                          "severity": "breach", "source": "generic", "source_key": "generic",
                          "policy_name": "Group policy", "guidance": "Get the pack",
                          "category": "onboarding", "evidence_doc_types": []}],
        "master_versions": {"policy": {"generic": 2}},
        "empty": False})


def _with_uploaded_rac(monkeypatch, sheet: str = RAC_SHEET):
    """The UPLOAD half: a party-attributed RAC sheet on the case, read by the
    extraction agent. Faked at the document and agent boundaries rather than by
    patching the reader, so the wiring under test is the real one."""
    docs = [*DOCS, {"id": "doc-rac", "filename": "acme_rac.txt", "status": "ready",
                           "sha256": "abc123", "party_id": "",
                           "tags": [{"doctype_code": "rac_criteria", "period_label": None,
                                     "seq_order": None}]}]
    monkeypatch.setattr(resolver, "fetch_case_documents", lambda c: docs)
    monkeypatch.setattr(resolver, "fetch_document_text",
                        lambda doc_id: sheet if doc_id == "doc-rac" else FIN_TEXT)
    # the offline reader the mock provider uses, called directly
    monkeypatch.setattr(resolver, "genai_rac_criteria", agents.mock_extract_rac)


def test_run_snapshots_the_checklist_and_appends_the_section(wired, analyst_headers, monkeypatch):
    _with_policy(monkeypatch)
    _with_uploaded_rac(monkeypatch)
    seen = {}

    def fake_deviations(payload):
        seen.update(payload)
        return {"findings": [{"ref": "policy:generic:kyc", "status": "deviation",
                              "observed": "", "rationale": "no KYC pack evidenced"},
                             {"ref": "rac:rac_criteria:rac_dscr_01", "status": "compliant",
                              "observed": "1.4x", "rationale": "above the floor"}],
                "notes": "2 assessed", "model": "mock", "usage": {"input_tokens": 5,
                                                                  "output_tokens": 3}}

    monkeypatch.setattr(resolver, "genai_deviations", fake_deviations)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        drained = worker.drain()
        assert drained >= 3  # sections + the deviation phase

        detail = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        snapshot = detail["master_versions"]["checklist"]
        # the policy master's version, as before
        assert snapshot["policy"] == {"generic": 2}
        # ...and for the RAC half, DOCUMENT IDENTITY: a document has no version
        # number, and a doc_id alone dangles once the file is deleted, so the hash
        # and the criterion count are what let an auditor say which sheet the memo
        # was judged against
        assert snapshot["rac_documents"] == [
            {"document_id": "doc-rac", "label": "rac_criteria:acme_rac.txt",
             "sha256": "abc123", "party_id": "", "party_name": "",
             "criteria": 1, "unreadable": False}]
        # the agent saw the flattened checklist with stable refs, plus the drafts
        assert {i["ref"] for i in seen["checklist"]} == {
            "policy:generic:kyc", "rac:all:rac_criteria:acme_rac.txt:rac_dscr_01"}
        # the criterion carries the sentence in the uploaded sheet that imposed it
        criterion = next(i for i in seen["checklist"] if i["kind"] == "rac")
        assert "1.25x" in criterion["quote"] and criterion["document_id"] == "doc-rac"
        # the basis survived the round trip out of prose
        assert "forward twelve-month schedule" in criterion["statement"]
        assert seen["sections"] and seen["transaction"]["borrower"]

        cam = wired["cams"][-1]
        section = next(s for s in cam["sections"] if s["section_code"] == "_deviations")
        assert section["fixed_format"] is True
        assert section["name"] == "Policy & RAC Deviations"
        assert not section["content"].lstrip().startswith("#")
        assert "1 deviation(s)" in section["content"]
        assert "no KYC pack evidenced" in section["content"]
        codes = [s["section_code"] for s in cam["sections"]]
        assert codes.index("_deviations") < codes.index("_gaps")


def test_no_checklist_adds_no_section(wired, analyst_headers):
    """With no policy/RAC masters configured the memo is unchanged."""
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        worker.drain()
        cam = wired["cams"][-1]
        assert not any(s["section_code"] == "_deviations" for s in cam["sections"])


def test_agent_failure_still_discloses_in_the_memo(wired, analyst_headers, monkeypatch):
    _with_policy(monkeypatch)

    def boom(payload):
        raise RuntimeError("model unreachable")

    monkeypatch.setattr(resolver, "genai_deviations", boom)
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        worker.drain()
        cam = wired["cams"][-1]
        section = next(s for s in cam["sections"] if s["section_code"] == "_deviations")
        assert "did not complete" in section["content"]
        assert "not a clean opinion" in section["content"]
