"""External material is grounding for prose. It is never a source for a figure.

A section can declare its own web and news queries (ADR-0025), and what comes
back is genuinely useful to prose: a sector outlook, a regulatory change, a
competitor's announcement. It is not useful as evidence, and the difference is
not a matter of degree. A document the bank holds arrived through intake: it was
received from a named party, virus-scanned, hashed, tagged to a doctype and
attributed to an obligor. A web snippet is a paragraph a vendor's ranker chose.

Nothing in the citation machinery knew the difference. A number in a news
snippet reached the extraction agent, came back as a fact with a source and a
verbatim quote, and `cite_figures` then traced a printed figure to it and marked
it `quoted` — the same word, the same green chip, the same evidence card as a
figure traced to the audited accounts. A reviewer clicking through could not
tell them apart, which is the one thing the evidence panel exists to let them do.

Three guards, and each is here because removing it puts a web figure back into
the evidence chain:

  WITHHELD FROM THE EXTRACTOR   external docs are dropped at the /extract
        boundary, so no fact can carry an external source. Deterministic, and at
        the boundary rather than in the caller: the alternative — keep the docs
        and mark the resulting facts — rests on a model reporting its own source
        honestly, which is exactly what must not be load-bearing.

  STILL GIVEN TO THE DRAFTER    the same docs DO reach the summarisation agent.
        Prose may quote a sector outlook, and the no-fabrication backstop needs
        that text in its grounding or it flags a figure genuinely present in a
        snippet as invented.

  NAMED IN THE CITATION INDEX   a figure whose only appearance is external comes
        back `unattributed` with `in_external`, never `quoted` or `derived`, and
        the memo's own Data Gaps trailer says so.

See docs/adr/0026-external-grounding-is-not-evidence.md.
"""
from __future__ import annotations

import pathlib
from types import SimpleNamespace

from fastapi.testclient import TestClient

import cam.services.genai.main as genai
from cam.common import external_queries
from cam.common.citations import cite_figures, citation_summary
from cam.services.orchestration import resolver, worker
from tests.conftest import make_service_headers
from tests.test_orchestration import wired  # noqa: F401  (the wired orchestration harness)

client = TestClient(genai.app)

# An internal document and an external one, with DISJOINT figures so a fact or a
# citation can be attributed to exactly one of them.
ACCOUNTS = ("Revenue for FY2024 was AED 100.0mn against AED 84.0mn in FY2023. "
            "EBITDA for the year was AED 22.0mn.")
WEB = ("Gulf steel demand is forecast to grow 31.4% over the cycle. "
       "The segment's average realisation improved to 8.7 per cent.")

INTERNAL_DOC = {"doctype_code": "financial_spreads", "label": "FS FY24", "text": ACCOUNTS}
EXTERNAL_DOC = {"doctype_code": "external_web", "label": "SEARCH:vendor 2026-02-01",
                "text": WEB}

EXTRACT_BODY = {"section_prompt": "Assess the borrower's financial performance.",
                "grounding_docs": [INTERNAL_DOC, EXTERNAL_DOC],
                "placeholders": {"borrower_name": "Acme Steel"}}

# What the extraction agent returns for the internal document — INTERNAL ONLY,
# which is the whole point: this is the fact list the drafter is given and the
# only thing `cite_figures` can trace a figure to.
FACTS = [{"item": "Revenue FY2024", "value": "100.0", "unit": "AED mn",
          "source": "FS FY24", "quote": "Revenue for FY2024 was AED 100.0mn"},
         {"item": "EBITDA FY2024", "value": "22.0", "unit": "AED mn",
          "source": "FS FY24", "quote": "EBITDA for the year was AED 22.0mn"}]

GEN_BODY = {
    "mode": "section",
    "layers": {"section_prompt": "Assess the borrower's financial performance."},
    "placeholders": {"borrower_name": "Acme Steel"},
    "grounding_docs": [INTERNAL_DOC, EXTERNAL_DOC],
    "extracted_facts": FACTS,
    "preferences": {"tonality": "crisp", "structure_bias": "bullets",
                    "table_usage": "avoid", "length": "standard"},
    "fixed_format": False,
}


def _drafts(monkeypatch, content: str):
    """Pin the draft the summarisation agent returns.

    The offline composer writes only what the extracted facts say, so it can never
    print an external-only figure — and the classification under test is exactly
    what happens WHEN a draft does. A live model handed a sector outlook does print
    one, so the stub is the realistic case, not a contrived one.
    """
    class Drafting:
        offline = False
        name = "stub"

        def generate(self, request, system, user):
            from cam.services.genai.providers import GenResult

            return GenResult(content=content, model="stub", usage={})

    monkeypatch.setattr(genai, "get_provider", lambda: Drafting())


# ------------------------------------------- withheld from the fact extractor
def test_the_fact_extractor_is_not_shown_external_grounding():
    """The route drops them before the agent is called, so no fact can carry an
    external source and no printed figure can trace to one.

    Asserted on the FACTS rather than on the prompt string: what matters is that
    nothing citable came out of the web document, and a prompt assertion would
    still pass if the docs were dropped from the prompt and slipped back in
    somewhere else.
    """
    res = client.post("/api/genai/extract", json=EXTRACT_BODY,
                      headers=make_service_headers())
    assert res.status_code == 200
    facts = res.json()["facts"]
    # the internal document was read
    assert facts and any(f["source"] == "FS FY24" for f in facts)
    # ...and the external one contributed nothing at all
    assert [f for f in facts if f["source"] == EXTERNAL_DOC["label"]] == []
    blob = " ".join(f"{f['value']} {f['quote']} {f['item']}" for f in facts)
    for web_only in ("31.4", "8.7", "Gulf steel demand"):
        assert web_only not in blob


def test_the_caller_is_told_how_many_documents_were_withheld():
    """So a run can record that a section HAD external grounding its extractor was
    not shown, rather than inferring it from silence."""
    with_external = client.post("/api/genai/extract", json=EXTRACT_BODY,
                                headers=make_service_headers()).json()
    assert with_external["external_docs_withheld"] == 1

    internal_only = client.post("/api/genai/extract",
                                json={**EXTRACT_BODY, "grounding_docs": [INTERNAL_DOC]},
                                headers=make_service_headers()).json()
    assert internal_only["external_docs_withheld"] == 0


def test_every_external_doctype_the_fetcher_produces_is_withheld():
    """The fetcher's doctypes and the boundary's test share one definition of
    "external", so the two cannot drift into disagreeing (ADR-0026).

    Pinned as a property of the fetcher's whole table rather than of the two
    codes it happens to hold today: adding a third connector kind must not need
    this rule restated at the genai boundary.
    """
    assert resolver._CONNECTOR_DOCTYPES
    for kind, doctype in resolver._CONNECTOR_DOCTYPES.items():
        assert external_queries.is_external(doctype), kind
    # and a real intake doctype is not caught by it
    for intake in ("financial_spreads", "audited_financials", "rac_upload", "unknown"):
        assert not external_queries.is_external(intake)


# ------------------------------------------- still given to the drafter
def test_the_drafter_does_receive_external_grounding(monkeypatch):
    """Withheld from the extractor, NOT from the summariser.

    Two reasons, and the second is the one that bites. Prose may legitimately
    quote a sector outlook; and the no-fabrication backstop compares the draft
    against its grounding, so a snippet withheld here would make every figure
    genuinely present in it read as invented — turning a working feature into a
    page of false findings.

    Proved as a PAIR. That "31.4" is absent from the untraceable list says
    nothing on its own; that removing the external document from the same request
    puts it there is what shows the text reached the backstop.
    """
    draft = "Revenue was AED 100.0mn. Sector demand is forecast to grow 31.4%."
    _drafts(monkeypatch, draft)

    with_web = client.post("/api/genai/generate", json=GEN_BODY,
                           headers=make_service_headers()).json()
    assert "31.4" not in with_web["untraceable_numbers"]

    without_web = client.post("/api/genai/generate",
                              json={**GEN_BODY, "grounding_docs": [INTERNAL_DOC]},
                              headers=make_service_headers()).json()
    assert "31.4" in without_web["untraceable_numbers"]

    # and this route offers no withholding count, because it withholds nothing —
    # a caller must not be able to read this path as filtered
    assert "external_docs_withheld" not in with_web


def test_a_figure_only_in_external_material_is_never_evidence(monkeypatch):
    """Through the live route, because that is where the two number sets are built.

    The claim is narrow and total: no `quoted`, no `derived`, `in_external` set.
    A reviewer's next action differs between "the extractor missed this, check the
    file" and "what we have for this is a press summary", and the flag is what
    tells them which.
    """
    _drafts(monkeypatch, "Revenue was AED 100.0mn. Sector demand grows 31.4%.")
    res = client.post("/api/genai/generate", json=GEN_BODY,
                      headers=make_service_headers())
    citations = {c["figure"]: c for c in res.json()["citations"]}

    external_only = citations["31.4"]
    assert external_only["kind"] == "unattributed"
    assert external_only["in_external"] is True

    # the internal figure is untouched by any of this
    assert citations["100"]["kind"] == "quoted"
    assert "in_external" not in citations["100"]


def test_an_external_figure_is_not_reachable_by_arithmetic_either(monkeypatch):
    """`derived` is the other door into the evidence chain, and it does not need a
    fact to name the figure — only facts that reproduce it. It stays shut because
    the operands are facts, and no fact comes from the web: 122.0 is exactly
    100.0 + 22.0 from the accounts, so a figure a web result asserts and the
    accounts happen to sum to is `derived` from the accounts — which is true. What
    must never happen is the reverse, a figure derived from web NUMBERS, and there
    are none to derive from.
    """
    _drafts(monkeypatch, "Turnover including other income was AED 122.0mn.")
    res = client.post("/api/genai/generate", json=GEN_BODY,
                      headers=make_service_headers())
    cite = next(c for c in res.json()["citations"] if c["figure"] == "122")
    assert cite["kind"] == "derived"
    # every operand is an internal fact
    assert all(FACTS[i]["source"] == "FS FY24"
               for d in cite["derivations"] for i in d["fact_indexes"])


def test_a_figure_the_bank_own_file_also_states_is_not_marked_external(monkeypatch):
    """A news summary repeating a figure from the audited accounts does not
    downgrade it. The figure is evidenced; flagging it would be a false finding,
    and false findings are how a disclosure trailer stops being read."""
    both = {"doctype_code": "external_news", "label": "NEWS:wire",
            "text": "Acme reported revenue of AED 100.0mn for the year."}
    citations = cite_figures("Revenue was AED 100.0mn.", FACTS,
                             grounding_numbers={"100", "22"}, external_numbers=set())
    assert citations[0]["kind"] == "quoted"

    # ...and end to end: the subtraction in the route is what achieves it
    _drafts(monkeypatch, "Revenue was AED 100.0mn.")
    res = client.post("/api/genai/generate",
                      json={**GEN_BODY, "grounding_docs": [INTERNAL_DOC, both]},
                      headers=make_service_headers())
    hundred = next(c for c in res.json()["citations"] if c["figure"] == "100")
    assert hundred.get("in_external") is not True


def test_a_case_context_value_the_web_repeats_is_not_marked_external(monkeypatch):
    """The other half of that subtraction. Placeholder values — the exposure
    amount, the KPI benchmarks — are legitimate context, and a web result quoting
    one of them must not turn the memo's own input into an external figure."""
    _drafts(monkeypatch, "A facility of AED 31.4mn is requested.")
    res = client.post("/api/genai/generate",
                      json={**GEN_BODY,
                            "placeholders": {"borrower_name": "Acme Steel",
                                             "facility_amount": "31.4"}},
                      headers=make_service_headers())
    cite = next(c for c in res.json()["citations"] if c["figure"] == "31.4")
    assert cite.get("in_external") is not True


# ------------------------------------------- named where a reader will see it
def test_the_summary_counts_external_only_figures_separately():
    """"We have no evidence for this" and "our evidence for this is a press
    summary" are different things to tell a credit committee, so the run view
    counts them apart rather than folding both into `unattributed`."""
    citations = [{"figure": "100", "kind": "quoted", "fact_indexes": [0]},
                 {"figure": "31.4", "kind": "unattributed",
                  "in_sources": True, "in_external": True},
                 {"figure": "9999", "kind": "unattributed",
                  "in_sources": False, "in_external": False}]
    summary = citation_summary(citations)
    assert summary["unattributed"] == 2
    assert summary["external_only"] == 1


def test_the_memo_discloses_figures_that_rest_only_on_external_material():
    """In the CAM itself, not only in the app. The person who signs the memo and
    the committee who read it never open the evidence panel."""
    run = SimpleNamespace(gaps=[], resolution={})
    section = SimpleNamespace(
        name="Business & Operations", status="complete", skip_reason=None, error=None,
        untraceable=[], checks={}, facts=[],
        citations=[{"figure": "100", "kind": "quoted", "fact_indexes": [0]},
                   {"figure": "31.4", "kind": "unattributed",
                    "in_sources": True, "in_external": True},
                   {"figure": "8.7", "kind": "unattributed",
                    "in_sources": True, "in_external": True}])
    trailer = worker.build_gap_trailer(run, [section])
    assert "Figures taken from external material only" in trailer
    assert "no credit figure may rest on these" in trailer
    line = next(ln for ln in trailer.splitlines() if ln.startswith("- Business & Operations"))
    assert line == "- Business & Operations: 31.4, 8.7"

    # a section whose figures are all evidenced adds no such heading — the
    # trailer is read because it is short
    clean = SimpleNamespace(
        name="Financial Analysis", status="complete", skip_reason=None, error=None,
        untraceable=[], checks={}, facts=[],
        citations=[{"figure": "100", "kind": "quoted", "fact_indexes": [0]}])
    assert "external material only" not in worker.build_gap_trailer(run, [clean])


def test_the_evidence_panel_reads_external_before_the_extraction_shortfall():
    """An external-only figure IS in a grounding text, so `in_sources` is true for
    it as well — the flags narrow, they do not partition. The panel therefore has
    to test `in_external` FIRST, or the reviewer is told "present in a source
    document, verify it against the file" about a press summary and goes looking
    for a file that does not exist.
    """
    root = pathlib.Path(__file__).resolve().parents[1]
    panel = (root / "frontend" / "src" / "pages" / "cams" / "EvidencePanel.tsx").read_text()
    # both the chip colour and the tooltip branch on it, and both must put the
    # external test ahead of the in-file one
    for branch in ("chip-purple", "external material"):
        assert branch in panel
    external_at = panel.index("c.in_external")
    in_sources_at = panel.index("c.in_sources")
    assert external_at < in_sources_at


# ------------------------------------------- the whole chain, in a real run
class TestARealRun:
    """The route filters and the worker records. Neither is worth much alone.

    The worker does NOT filter — that is the decision (§1 of ADR-0026: the
    boundary owns the guarantee, so every caller gets it). Which means the two
    halves have to be checked as one chain, or a change that stops the worker
    handing external documents to the extractor at all would leave both
    unit-level tests passing while the feature quietly stopped working.

    So the run below is real — real resolution, real worker, real drafting — with
    only the HTTP hop to the genai gateway replaced by an in-process call to the
    same route. What the worker sends is what the route receives.
    """

    def _run(self, monkeypatch, *, connectors: bool):
        """A run with the search connector on (or off), and the REAL fetcher.

        The fetcher is left alone deliberately. It is what stamps the doctype the
        boundary tests, and with no endpoint configured it returns its honest
        stand-in — so the document reaching the extractor is shaped exactly as a
        vendor's would be, and the doctype is not one this test invented.
        """
        import copy

        import cam.services.orchestration.main as orch
        from sqlalchemy import select

        from cam.services.orchestration import resolver, worker
        from cam.services.orchestration.models import Run, SectionJob
        from tests.test_orchestration import RESOLVED_TEMPLATE, _create_run
        from tests.conftest import make_user_headers

        resolved = copy.deepcopy(RESOLVED_TEMPLATE)
        resolved["sections"][0]["prompt"]["payload"]["uses_external_context"] = True
        resolved["settings"] = {**(resolved.get("settings") or {}),
                                "connectors_search_enabled": connectors}
        monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_a: resolved)

        # the extract hop: the real route, called with exactly what the worker sent
        sent: list[dict] = []

        def real_extract(payload):
            sent.append(payload)
            return client.post("/api/genai/extract", json=payload,
                               headers=make_service_headers()).json()

        monkeypatch.setattr(resolver, "genai_extract", real_extract)
        headers = make_user_headers("analyst1", ["analyst"])
        with TestClient(orch.app) as c:
            r = _create_run(c, headers)
            assert r.status_code == 202, r.text
            run_id = r.json()["id"]
            worker.drain()
            detail = c.get(f"/api/runs/{run_id}", headers=headers).json()
            evidence = c.get(f"/api/runs/{run_id}/sections/exec_summary/evidence",
                             headers=headers).json()

        # the suite shares one database and the worker is off in unit tests, so a
        # run left behind counts against the concurrency cap another test asserts on
        with orch.SessionLocal() as db:
            for job in db.scalars(select(SectionJob).where(
                    SectionJob.run_id == run_id)).all():
                db.delete(job)
            db.delete(db.scalar(select(Run).where(Run.id == run_id)))
            db.commit()
        return sent, detail, evidence

    def test_the_worker_hands_the_web_document_to_the_route_that_withholds_it(
            self, wired, monkeypatch):
        """Both halves, in order: the worker sends it, the route drops it, the run
        records that it was dropped and the section's facts came from the file."""
        sent, detail, evidence = self._run(monkeypatch, connectors=True)

        # the worker DID hand it over — it does not filter, the boundary does
        assert any(external_queries.is_external(d.get("doctype_code", ""))
                   for p in sent for d in p["grounding_docs"]), \
            "the worker sent no external grounding to the extractor"

        # ...and the route dropped it, and the run says so
        section = next(s for s in detail["sections"] if s["section_code"] == "exec_summary")
        step = next(t for t in section["agent_trace"] if t["agent"] == "extraction")
        assert step["external_docs_withheld"] == 1

        # the section still drafted...
        assert section["status"] == "complete", section.get("error")
        # ...and not one of the facts a reviewer can open came from the web
        external_labels = {d["label"] for p in sent for d in p["grounding_docs"]
                           if external_queries.is_external(d.get("doctype_code", ""))}
        assert external_labels
        facts = [f for b in evidence["blocks"] for f in b["facts"]]
        assert facts, "the extractor returned nothing, so this proves nothing"
        assert {f["source"] for f in facts}.isdisjoint(external_labels)

    def test_a_section_with_no_external_grounding_leaves_the_trace_quiet(
            self, wired, monkeypatch):
        """Omitted when zero rather than reported as 0, so the trace says something
        only when there is something to say — and so the field cannot be read as
        "this section was checked for external material" on a section that had
        none."""
        _, detail, _evidence = self._run(monkeypatch, connectors=False)
        for section in detail["sections"]:
            for step in section["agent_trace"]:
                assert "external_docs_withheld" not in step, (section["section_code"], step)
