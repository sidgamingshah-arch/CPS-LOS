"""A section asks the outside world its OWN question, and gets its own answer.

THE BUG. External grounding was fetched once per run per connector kind, keyed on
the borrower's name and its industry, and every section that had opted in
received the whole pool. So the section on industry outlook and the section on
management reputation were handed identical snippets, and neither got what it
needed. Worse, Financial Analysis — the one section whose figures must come from
the statements and nowhere else — got them too.

A section now DECLARES its queries on its own prompt master, under maker-checker
like everything else about it. See ADR-0025.
"""
from __future__ import annotations

import copy
import io
import json
import pathlib

import openpyxl

from cam.common import external_queries as eq
from cam.services.master_config import xlsx_io
from cam.services.master_config.schemas import validate_payload
# the orchestration harness: a wired stack whose template resolution and
# model calls are stood in for. Imported rather than rebuilt.
from tests.test_orchestration import wired  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[1]

PROMPT = {"section_code": "p3_business", "section_name": "Business & Operations",
          "scope": "section", "prompt_text": "Write the business section.",
          "source_doc_types": []}
CATALOGUE = dict(doctype_codes=set(), prompt_keys={"p3_business"}, industry_codes=set())


def _errors(payload: dict) -> list[str]:
    _normalised, errors = validate_payload("prompt", "p3_business", payload, **CATALOGUE)
    return errors


def _with(queries: list[dict], opted_in: bool = True) -> dict:
    return {**PROMPT, "uses_external_context": opted_in, "external_queries": queries}


def _prompt_sheet(external_queries_cell: str):
    """A one-row prompts workbook whose external_queries cell is whatever is
    given, so the import path's own error handling is what is tested."""
    wb = openpyxl.Workbook()
    sheet = wb.active
    sheet.title = "prompts"
    sheet.append(xlsx_io.PROMPT_COLS)
    row = {c: "" for c in xlsx_io.PROMPT_COLS}
    row.update({"section_code": "p3_business", "section_name": "B", "scope": "section",
                "prompt_text": "Write the business section.",
                "uses_external_context": "TRUE",
                "external_queries": external_queries_cell})
    sheet.append([row[c] for c in xlsx_io.PROMPT_COLS])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------- the query is governed
class TestTheQueryIsAGovernedMaster:
    def test_a_section_can_declare_what_it_asks(self):
        assert _errors(_with([
            {"kind": "search", "query": "{{industry_name}} demand outlook"},
            {"kind": "news", "query": "{{borrower_name}} default OR restructuring",
             "recency_days": 365, "max_items": 3}])) == []

    def test_queries_without_the_opt_in_are_refused(self):
        """The `checks`-without-`structure` trap, exactly: a section that declares
        what to search for and has not opted into external context would have its
        queries stored, approved, and silently never run — with nothing on any
        screen saying so."""
        errors = _errors(_with([{"kind": "search", "query": "anything at all"}],
                               opted_in=False))
        assert errors and "uses_external_context is false" in errors[0]

    def test_a_block_valued_placeholder_is_refused_with_the_reason(self):
        """`{{industry_kpis}}` and `{{exchange_rates}}` render as multi-line
        blocks. A block pasted into a search box is not a search — it spends a
        vendor credit to retrieve nonsense the model then has to be trusted to
        ignore."""
        for token in ("industry_kpis", "exchange_rates", "guarantors"):
            errors = _errors(_with([{"kind": "news", "query": "{{%s}} something" % token}]))
            assert errors, token
            assert token in errors[0] and "credit" in errors[0], errors

    def test_an_unknown_placeholder_is_refused(self):
        errors = _errors(_with([{"kind": "news", "query": "{{borrower_nmae}} typo"}]))
        assert errors and "borrower_nmae" in errors[0]

    def test_the_allowed_tokens_are_a_subset_of_what_a_prompt_may_use(self):
        """Stated as a literal, so widening the set is a deliberate act with a
        test to update rather than a silent consequence of adding a placeholder
        somewhere else."""
        assert eq.QUERY_TOKENS == {
            "borrower_name", "subject_name", "industry_name", "exposure_countries",
            "case_type", "relationship", "presentation_currency", "today"}

    def test_a_duplicate_query_is_refused(self):
        errors = _errors(_with([{"kind": "news", "query": "Acme  default"},
                                {"kind": "news", "query": "acme default"}]))
        assert errors and "duplicates" in errors[0]

    def test_the_same_words_under_a_different_kind_are_not_duplicates(self):
        assert _errors(_with([{"kind": "news", "query": "Acme default"},
                              {"kind": "search", "query": "Acme default"}])) == []

    def test_the_count_is_capped(self):
        many = [{"kind": "news", "query": f"query number {i} here"}
                for i in range(eq.MAX_QUERIES_PER_SECTION + 1)]
        errors = _errors(_with(many))
        assert errors and str(eq.MAX_QUERIES_PER_SECTION) in errors[0]

    def test_a_section_declaring_none_is_valid_and_keeps_the_default(self):
        assert _errors({**PROMPT, "uses_external_context": True}) == []


# ------------------------------------------------------------ keys and routing
class TestOneKeyComputedInOnePlace:
    def test_the_same_question_keys_the_same_either_side_of_the_run(self):
        """Run creation keys the snapshot and the worker looks its results up by
        it. A second implementation would mean a section silently receiving
        nothing whenever the two drifted — and the failure would look exactly
        like a connector returning no results."""
        assert eq.query_key("news", "Acme Steel litigation", 365, 3) == \
            eq.query_key("news", "  ACME STEEL LITIGATION  ", 365, 3)

    def test_a_different_window_is_a_different_question(self):
        """Two sections asking the same words over different windows are asking
        different things, and merging them would hand one of them results it did
        not ask for."""
        assert eq.query_key("news", "q", 30) != eq.query_key("news", "q", 365)

    def test_a_different_kind_is_a_different_question(self):
        assert eq.query_key("news", "q") != eq.query_key("search", "q")

    def test_the_key_is_namespaced_so_it_cannot_collide_with_the_default(self):
        assert not eq.query_key("news", "q").startswith(eq.DEFAULT_KEY_PREFIX)


class TestASectionGetsOnlyItsOwn:
    PH = {"borrower_name": "Acme Steel Ltd", "subject_name": "Acme Holdings PJSC",
          "industry_name": "Steel", "exposure_countries": "AE", "case_type": "corporate",
          "relationship": "etb", "presentation_currency": "AED", "today": "2026-09-03"}

    OUTLOOK = {"kind": "search", "query": "{{industry_name}} demand outlook"}
    ADVERSE = {"kind": "news", "query": "{{subject_name}} litigation", "recency_days": 365}

    def _snapshot(self) -> dict:
        snap = {}
        for spec in (self.OUTLOOK, self.ADVERSE):
            (q,) = eq.resolve([spec], self.PH)
            snap[q["key"]] = {"kind": q["kind"], "query": q["query"],
                              "docs": [{"label": q["kind"], "text": q["query"]}]}
        snap[f"{eq.DEFAULT_KEY_PREFIX}news"] = {
            "kind": "news", "query": "", "docs": [{"label": "news", "text": "DEFAULT"}]}
        return snap

    def test_it_receives_what_it_declared_and_nothing_else(self):
        docs = eq.select([self.OUTLOOK], self.PH, self._snapshot())
        assert [d["text"] for d in docs] == ["Steel demand outlook"]

    def test_it_does_not_receive_the_default_it_did_not_ask_for(self):
        docs = eq.select([self.OUTLOOK], self.PH, self._snapshot())
        assert "DEFAULT" not in [d["text"] for d in docs]

    def test_a_section_declaring_nothing_receives_the_default(self):
        assert [d["text"] for d in eq.select([], self.PH, self._snapshot())] == ["DEFAULT"]

    def test_a_subject_query_resolves_against_THIS_block_s_party(self):
        """A per-entity section drafts one block per assessed party. The
        guarantor's adverse media belongs in the guarantor's block, not in the
        obligor's — which is the whole reason a query may name the subject."""
        snap = self._snapshot()
        theirs = eq.select([self.ADVERSE], self.PH, snap)
        assert [d["text"] for d in theirs] == ["Acme Holdings PJSC litigation"]
        # ...and the borrower's own block, asking the same declared query, looks
        # up a DIFFERENT key and finds nothing of the guarantor's
        assert eq.select([self.ADVERSE], {**self.PH, "subject_name": "Acme Steel Ltd"},
                         snap) == []

    def test_a_query_with_an_unresolvable_token_is_dropped_not_sent(self):
        """`resolve_placeholders` substitutes `[not available]`, and searching for
        "Acme Steel [not available] outlook" spends a credit to retrieve noise.
        Publication-time validation is what stops this happening at all; this is
        the belt to that braces, for a spec published before it existed."""
        assert eq.resolve([{"kind": "news", "query": "{{nope}} thing"}], self.PH) == []

    def test_two_sections_asking_the_same_thing_resolve_to_one_key(self):
        assert len(eq.resolve([self.OUTLOOK, dict(self.OUTLOOK)], self.PH)) == 1

    def test_a_run_created_before_any_of_this_keeps_working(self):
        """Its snapshot is keyed by connector KIND and its values are plain lists.
        A memo half-drafted before an upgrade must not change what its remaining
        sections are grounded on."""
        legacy = {"news": [{"text": "old news item"}], "search": [{"text": "old web item"}]}
        assert sorted(d["text"] for d in eq.select([], self.PH, legacy)) == \
            ["old news item", "old web item"]

    def test_a_missing_key_is_no_docs_rather_than_an_error(self):
        """A connector disabled for one kind, or a fetch that failed, must leave
        the section drafting on its documents rather than failing the run."""
        assert eq.select([self.OUTLOOK], self.PH, {}) == []

    def test_names_subject_only_where_the_query_says_so(self):
        assert eq.names_subject(self.ADVERSE) is True
        assert eq.names_subject(self.OUTLOOK) is False


class TestDisclosureReadsTheSameSnapshot:
    """`select` routes; `snapshot_docs` discloses. Both read the run's snapshot,
    and the SHAPE handling has to be shared between them.

    It was not, and the disclosure half assumed the pre-ADR-0025 shape — a plain
    list of documents per connector kind. Iterating a dict yields its keys, so on
    the first run that used a declared query the gap trailer raised
    `AttributeError: 'str' object has no attribute 'get'` inside
    `_maybe_finalize` — the memo was never written, on exactly the runs the
    feature exists for. Every test in the suite passed, because none of them
    finalised a run that had fetched anything.
    """

    QUERY_SHAPED = {
        "search:abc123": {"kind": "search", "query": "Steel demand outlook",
                          "recency_days": 730, "max_items": None,
                          "docs": [{"doctype_code": "external_web",
                                    "label": "SEARCH:vendor 2026-02-01", "text": "outlook"}]},
        f"{eq.DEFAULT_KEY_PREFIX}news": {
            "kind": "news", "query": "", "recency_days": None, "max_items": None,
            "docs": [{"doctype_code": "external_news", "label": "NEWS:wire", "text": "clear"}]},
    }
    LEGACY = {"news": [{"doctype_code": "external_news", "label": "NEWS:old", "text": "x"}]}

    def test_it_reads_the_query_keyed_shape(self):
        got = eq.snapshot_docs(self.QUERY_SHAPED)
        assert sorted((kind, d["label"]) for kind, d in got) == [
            ("news", "NEWS:wire"), ("search", "SEARCH:vendor 2026-02-01")]

    def test_it_reads_the_legacy_kind_keyed_shape(self):
        assert eq.snapshot_docs(self.LEGACY) == [("news", self.LEGACY["news"][0])]

    def test_an_empty_or_malformed_snapshot_is_no_documents_rather_than_an_error(self):
        """Disclosure runs at finalisation, after every section is drafted. A
        reader that raises there loses the memo, so it must degrade to saying
        nothing about a snapshot it cannot read."""
        for junk in ({}, None, {"search": None}, {"search": "not a list"},
                     {"search": {"kind": "search"}}, {"search": {"docs": ["not a dict"]}}):
            assert eq.snapshot_docs(junk) == []

    def test_the_trailer_discloses_a_declared_query_s_result(self):
        """The regression, at the surface it broke: through `build_gap_trailer`,
        on a snapshot in the shape a real run now writes."""
        from types import SimpleNamespace

        from cam.services.orchestration import worker

        run = SimpleNamespace(gaps=[], resolution={"connector_context": self.QUERY_SHAPED})
        section = SimpleNamespace(name="Industry & Market", status="complete",
                                  skip_reason=None, error=None, untraceable=[],
                                  checks={}, facts=[], citations=[])
        trailer = worker.build_gap_trailer(run, [section])
        assert "External intelligence consulted" in trailer
        assert "SEARCH:vendor 2026-02-01" in trailer
        assert "NEWS:wire" in trailer


# ------------------------------------------------- the workbook carries them
class TestTheWorkbookCarriesThem:
    def test_the_prompts_sheet_has_the_column(self):
        assert "external_queries" in xlsx_io.PROMPT_COLS

    def test_a_json_array_round_trips_into_the_payload(self):
        declared = [{"kind": "search", "query": "{{industry_name}} outlook",
                     "recency_days": 730}]
        items, errors = xlsx_io.parse_workbook(_prompt_sheet(json.dumps(declared)))
        assert errors == [], errors
        (prompt,) = [i for i in items if i["mtype"] == "prompt"]
        assert prompt["payload"]["external_queries"] == declared

    def test_a_malformed_cell_is_a_row_error_not_a_crash(self):
        _items, errors = xlsx_io.parse_workbook(_prompt_sheet("{not json at all"))
        assert any("external_queries is not valid JSON" in e["message"] for e in errors), errors

    def test_an_object_where_an_array_belongs_is_a_row_error(self):
        _items, errors = xlsx_io.parse_workbook(
            _prompt_sheet(json.dumps({"kind": "news", "query": "x"})))
        assert any("must be a JSON array" in e["message"] for e in errors), errors

    def test_a_blank_cell_leaves_the_section_on_the_default(self):
        items, errors = xlsx_io.parse_workbook(_prompt_sheet(""))
        assert errors == [], errors
        (prompt,) = [i for i in items if i["mtype"] == "prompt"]
        assert "external_queries" not in prompt["payload"]

    def test_the_guide_tells_an_admin_what_the_cell_takes(self):
        guide = pathlib.Path(xlsx_io.__file__).read_text()
        assert "external_queries' cell is a JSON ARRAY" in guide
        assert "uses_external_context TRUE" in guide

    def test_the_shipped_loader_carries_the_field(self):
        """`uses_rac_parameters` and then `checks` were each authored in the seed
        data and absent from the install payload, so the flag never left the file
        and the sections published without it. Twice. This is the third field of
        the same shape, so it is asserted rather than assumed."""
        for rel in ("src/cam/baseline/prompts.py", "src/cam/baseline/install.py"):
            assert "external_queries" in (ROOT / rel).read_text(), rel


# ------------------------------------------------------ the connector contract
class TestTheConnectorContract:
    def test_the_default_body_is_unchanged_so_an_existing_adapter_is_untouched(self):
        """A bank running its own connector today posts `{borrower, industry,
        max_items}`. The query and window are added ONLY when a caller has one, so
        the run-level default sends the byte-identical body it always did."""
        src = (ROOT / "src" / "cam" / "services" / "orchestration" / "resolver.py").read_text()
        body = src[src.index("body_out = {"):src.index("resp = client.post(url, json=body_out")]
        assert "if query:" in body and "if recency_days:" in body
        # ...and neither is in the body before those guards
        assert '"query"' not in body.split("if query:")[0]

    def test_the_stand_in_names_the_question_it_did_not_ask(self):
        """A screen that ran no search has one honest result: it did not run. The
        stand-in says which question went unanswered, which is also what makes
        per-section routing provable offline without a vendor key."""
        from cam.services.orchestration.resolver import _mock_connector_items
        items = _mock_connector_items("news", "Acme Steel", "Steel", "Acme litigation")
        assert "Acme litigation" in items[0]["text"]
        assert "NOT PERFORMED" in items[0]["title"]

    def test_the_stand_in_still_refuses_to_clear_the_obligor(self):
        """It must not report a clean screen it never ran — the two findings a
        negative-news screen exists to produce are exactly the two it must not
        invent."""
        from cam.services.orchestration.resolver import _mock_connector_items
        text = _mock_connector_items("news", "Acme Steel", "Steel", "q")[0]["text"]
        assert "NO NEGATIVE-NEWS SEARCH WAS PERFORMED" in text
        assert "must not be reported as a clean screen" in text


# ------------------------------------- run creation collects, fans out, de-dups
def _section(code: str, queries=None, *, opted_in=True, per_entity=False) -> dict:
    section = {"section_code": code, "order": 1,
               "prompt": {"version": 1, "key": code,
                          "payload": {"section_name": code, "prompt_text": "x",
                                      "source_doc_types": [],
                                      "uses_external_context": opted_in,
                                      **({"external_queries": queries} if queries else {})}}}
    if per_entity:
        section["commentary"] = "per_entity"
        section["subject"] = "repayment_source"
    return section


CASE = {"borrower_name": "Acme Steel Ltd", "segment": "corporate", "relationship": "etb",
        "exposure_countries": ["ae"],
        "parties": [{"id": "p1", "name": "Acme Steel Ltd", "kind": "borrower",
                     "role": "borrower"},
                    {"id": "p2", "name": "Acme Holdings PJSC", "kind": "guarantor",
                     "role": "guarantor"}],
        "guarantor_count": 1, "guarantors": ["Acme Holdings PJSC"],
        "repayment_support_dependent": True}
#: Support-dependent with TWO guarantors, so `_repayment_source` returns two
#: assessed parties and a per-entity section really drafts two blocks. CASE has
#: one, which cannot distinguish fanning out from not.
TWO_GUARANTORS = {**CASE, "guarantor_count": 2,
                  "guarantors": ["Acme Holdings PJSC", "Zenith Capital PJSC"],
                  "parties": [*CASE["parties"],
                              {"id": "p3", "name": "Zenith Capital PJSC",
                               "kind": "guarantor", "role": "guarantor"}]}

BOTH_ON = {"connectors_news_enabled": True, "connectors_search_enabled": True}


class TestRunCreationFetchesEachDistinctQueryOnce:
    """Driving the real collector, because that is where the cost lives.

    Asserting on `external_queries.resolve` alone would pass with the collection
    removed from run creation — and the failure would be invisible: every section
    would silently fall back to the run-level default, which is exactly the
    behaviour this change exists to end.
    """

    def _fetch(self, monkeypatch, sections, case=None):
        import cam.services.orchestration.main as orch
        from cam.services.orchestration import resolver

        calls: list[tuple[str, str]] = []

        def counting(kind, borrower, industry, max_items=None, query="", recency_days=None):
            calls.append((kind, query))
            return [{"source": "MOCK", "date": "n/a", "text": f"[{kind}] {query or 'DEFAULT'}"}]

        monkeypatch.setattr(resolver, "fetch_connector_context", counting)
        context = orch._fetch_external_context(
            {"sections": sections, "presentation": {"currency": "AED"}},
            case or CASE, "Steel", BOTH_ON)
        return calls, context

    def test_each_declared_query_is_fetched_once_and_keyed_by_question(self, monkeypatch):
        calls, context = self._fetch(monkeypatch, [
            _section("p3", [{"kind": "search", "query": "{{industry_name}} demand outlook"}]),
            _section("p5", [{"kind": "news", "query": "{{borrower_name}} litigation"}])])
        assert sorted(calls) == [("news", "Acme Steel Ltd litigation"),
                                 ("search", "Steel demand outlook")]
        assert sorted(e["query"] for e in context.values()) == \
            ["Acme Steel Ltd litigation", "Steel demand outlook"]

    def test_two_sections_asking_the_same_thing_are_fetched_once(self, monkeypatch):
        same = [{"kind": "search", "query": "{{industry_name}} demand outlook"}]
        calls, context = self._fetch(monkeypatch, [_section("p3", same),
                                                   _section("p4", list(same))])
        assert len(calls) == 1, calls
        assert len(context) == 1

    def test_a_subject_query_is_fanned_out_per_assessed_party(self, monkeypatch):
        """The guarantor's adverse media is screened against the guarantor. The
        parties are known at run creation, which is why the fan-out belongs
        here rather than in the worker."""
        calls, _context = self._fetch(monkeypatch, [
            _section("p5", [{"kind": "news", "query": "{{subject_name}} litigation"}],
                     per_entity=True)])
        assert calls == [("news", "Acme Holdings PJSC litigation")], calls

    def test_a_non_subject_query_is_asked_once_however_many_parties(self, monkeypatch):
        """One call and one snapshot entry, whatever the party count.

        This holds for TWO reasons and the test cannot separate them, which is
        worth stating rather than implying: `names_subject` collects the query
        once, AND the same words resolve to the same key for every party so
        de-duplication would collapse them regardless. Removing the
        `names_subject` condition is therefore behaviourally equivalent — it
        changes what the code SAYS, not what it does.
        """
        calls, _context = self._fetch(monkeypatch, [
            _section("p5", [{"kind": "search", "query": "{{industry_name}} outlook"}],
                     per_entity=True)], case=TWO_GUARANTORS)
        assert calls == [("search", "Steel outlook")], calls

    def test_a_subject_query_is_asked_once_per_party(self, monkeypatch):
        calls, _context = self._fetch(monkeypatch, [
            _section("p5", [{"kind": "news", "query": "{{subject_name}} litigation"}],
                     per_entity=True)], case=TWO_GUARANTORS)
        assert sorted(calls) == [("news", "Acme Holdings PJSC litigation"),
                                 ("news", "Zenith Capital PJSC litigation")], calls

    def test_the_run_level_default_is_fetched_only_when_a_section_needs_it(self, monkeypatch):
        """The default exists for backward compatibility, not as a fifth search
        nobody asked for."""
        declared_only, _c = self._fetch(monkeypatch, [
            _section("p3", [{"kind": "search", "query": "{{industry_name}} outlook"}])])
        assert all(q for _kind, q in declared_only), declared_only

        with_a_bare_section, context = self._fetch(monkeypatch, [
            _section("p3", [{"kind": "search", "query": "{{industry_name}} outlook"}]),
            _section("p1")])
        assert ("news", "") in with_a_bare_section
        assert ("search", "") in with_a_bare_section
        assert f"{eq.DEFAULT_KEY_PREFIX}news" in context

    def test_a_disabled_connector_kind_is_not_fetched(self, monkeypatch):
        import cam.services.orchestration.main as orch
        from cam.services.orchestration import resolver

        calls: list[tuple[str, str]] = []
        monkeypatch.setattr(resolver, "fetch_connector_context",
                            lambda kind, b, i, max_items=None, query="", recency_days=None:
                            (calls.append((kind, query)), [])[1])
        orch._fetch_external_context(
            {"sections": [_section("p3", [{"kind": "news", "query": "{{borrower_name}} x"},
                                          {"kind": "search", "query": "{{industry_name}} y"}])],
             "presentation": {"currency": "AED"}},
            CASE, "Steel", {"connectors_news_enabled": True,
                            "connectors_search_enabled": False})
        assert [k for k, _q in calls] == ["news"], calls

    def test_a_section_that_did_not_opt_in_contributes_no_query(self, monkeypatch):
        calls, context = self._fetch(monkeypatch, [
            _section("p9", [{"kind": "news", "query": "{{borrower_name}} x"}],
                     opted_in=False)])
        assert calls == [] and context == {}

    def test_the_snapshot_records_the_question_so_the_run_is_readable(self, monkeypatch):
        """`resolution` is the run's immutable record. A snapshot keyed by an
        opaque hash with no question beside it would make "what did this memo
        search for" unanswerable a year later."""
        _calls, context = self._fetch(monkeypatch, [
            _section("p3", [{"kind": "search", "query": "{{industry_name}} demand outlook",
                             "recency_days": 730}])])
        (entry,) = context.values()
        assert entry["kind"] == "search"
        assert entry["query"] == "Steel demand outlook"
        assert entry["recency_days"] == 730
        assert entry["docs"]


class TestTheWorkerRoutesRatherThanPooling:
    def test_the_worker_selects_by_declared_query_not_every_value(self):
        """The one-line mutation this guards: `for docs in snapshot.values()`
        again. It would compile, pass every other test, and hand every section
        the whole pool — the bug this change exists to fix, restored in silence.
        """
        src = (ROOT / "src" / "cam" / "services" / "orchestration" / "worker.py").read_text()
        block = src[src.index("if prompt_payload.get(\"uses_external_context\"):"):]
        block = block[:block.index("# ADR-0012")]
        assert "external_queries.select(" in block
        assert ".values()" not in block, "the worker is pooling the snapshot again"
        # ...and it resolves against THIS job's placeholders, so a per-entity
        # block looks up its own party's key
        assert "placeholders" in block


# ------------------------------------------- the call site, through a real run
class TestARealRunCarriesTheQueries:
    """Driving `POST /api/runs`, because the collector being correct is not the
    same as it being CALLED.

    Replacing the call in `create_run` with `{}` passed every test above — and
    the failure would be invisible in operation: every section would quietly
    fall back to the run-level default, which is the behaviour this change exists
    to end.
    """

    def test_the_run_snapshots_the_declared_query_it_actually_fetched(
            self, wired, analyst_headers, monkeypatch):
        import cam.services.orchestration.main as orch
        from fastapi.testclient import TestClient
        from cam.services.orchestration import resolver
        from cam.services.orchestration.models import Run, SectionJob
        from sqlalchemy import select

        from tests.test_orchestration import RESOLVED_TEMPLATE, _create_run

        resolved = copy.deepcopy(RESOLVED_TEMPLATE)
        target = resolved["sections"][0]
        target["prompt"]["payload"]["uses_external_context"] = True
        target["prompt"]["payload"]["external_queries"] = [
            {"kind": "search", "query": "{{industry_name}} demand outlook",
             "recency_days": 730}]
        # the connector toggles are read off the RESOLVED payload's settings
        # snapshot (`resolved["settings"]`), not fetched separately at this point
        resolved["settings"] = {**(resolved.get("settings") or {}),
                                "connectors_search_enabled": True,
                                "connectors_news_enabled": False}
        monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_a: resolved)

        calls: list[tuple[str, str]] = []

        def counting(kind, borrower, industry, max_items=None, query="", recency_days=None):
            calls.append((kind, query))
            return [{"source": "MOCK", "date": "n/a", "text": f"[{kind}] {query}"}]

        monkeypatch.setattr(resolver, "fetch_connector_context", counting)

        with TestClient(orch.app) as c:
            r = _create_run(c, analyst_headers)
            assert r.status_code == 202, r.text
            run_id = r.json()["id"]

        assert calls and calls[0][0] == "search", calls
        assert calls[0][1], "the connector was called without the section's query"

        with orch.SessionLocal() as db:
            run = db.scalar(select(Run).where(Run.id == run_id))
            snapshot = (run.resolution or {}).get("connector_context") or {}

        assert snapshot, "the run snapshotted no external context"
        (entry,) = [e for e in snapshot.values() if e.get("query")]
        assert entry["kind"] == "search"
        assert entry["recency_days"] == 730
        assert entry["docs"]

        # The suite shares one database, and the worker is off in unit tests, so
        # this run would sit non-terminal for the rest of the session and count
        # against the concurrency cap `test_run_admission_caps_concurrency`
        # asserts on. Creating a run in a test means cleaning it up.
        with orch.SessionLocal() as db:
            for job in db.scalars(select(SectionJob).where(
                    SectionJob.run_id == run_id)).all():
                db.delete(job)
            db.delete(db.scalar(select(Run).where(Run.id == run_id)))
            db.commit()
