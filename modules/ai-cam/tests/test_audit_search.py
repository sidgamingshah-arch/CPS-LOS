"""The trail, searchable by what a person actually has, and readable without JSON.

Two things it could not do, and both were about the reader rather than the
record. The record was complete: hash-chained, scoped per role, exportable.

IT COULD NOT BE SEARCHED. Every filter — `entity_type`, `entity_id`, `action`,
`case_id`, `actor` — was a free-text box wanting an exact value out of the
platform's own vocabulary, and the only handle on a subject was its UUID. So the
one thing an auditor arrives with, a borrower's name or a filename off a report,
could not be typed anywhere on the page.

IT COULD NOT BE READ. A row expanded to a `<pre>` dump of the whole event, with
`detail` nested three deep beside `prev_hash` and `hash` — chain plumbing
rendered as though it were content — and every action's detail has a different
shape, so no single rendering could say what happened.

What is pinned here:

  * a name typed at the trail resolves to the SUBJECTS it matches, scoped to
    what the reader may see, and each subject reaches its own history;
  * the label is captured AT EMIT TIME and lives inside `detail`, which is
    inside the hash — so it is protected, and so adding it did not change the
    expected hash of a single existing event;
  * the searchable column is an INDEX of that protected copy, never an
    independent second record;
  * the search reaches the detail text too, which is how a document hash is
    found;
  * a date range means the whole of the days named;
  * an export carries every filter that narrowed the screen.

See docs/adr/0029-the-trail-is-searchable-by-what-a-person-has.md.
"""
from __future__ import annotations

import pathlib

import pytest
from fastapi.testclient import TestClient

import cam.services.audit.main as audit_main
from cam.common import audit as audit_client
from tests.conftest import make_service_headers, make_user_headers

UI = pathlib.Path(__file__).resolve().parents[1] / "frontend" / "src"

CASE = "case-search-1"
OTHER = "case-search-2"


@pytest.fixture(scope="module")
def trail():
    """A realistic slice of the trail: one borrower's transaction end to end, and
    a second borrower so a search has something to NOT match."""
    with TestClient(audit_main.app) as client:
        svc = make_service_headers("document")
        rows = [
            ("case.created", "case", CASE, "Acme Steel Ltd",
             {"borrower_name": "Acme Steel Ltd", "segment": "corporate"}, CASE, None, None),
            ("document.uploaded", "document", "doc-search-1", "ACME_audited_FY2024.pdf",
             {"filename": "ACME_audited_FY2024.pdf", "sha256": "9fa3c1b7de4411"},
             CASE, None, None),
            # The real emitter records `template_key` and `master_versions` and
            # NOT the borrower's name, so for a run the label is the only place
            # the name exists. That is what makes the label load-bearing rather
            # than a convenience over the detail text.
            ("run.started", "run", "run-search-1", "Acme Steel Ltd",
             {"template_key": "cbuae-full-review", "gaps": []}, CASE, "run-search-1", None),
            ("run.section_completed", "run_section", "job-search-1", "",
             {"section_code": "financial_analysis", "tokens_in": 4120},
             CASE, "run-search-1", None),
            ("cam.created", "cam", "cam-search-1", "Acme Steel Ltd",
             {"template_key": "cbuae-full-review"}, CASE, "run-search-1", "cam-search-1"),
            ("settings.updated", "settings", "global", "",
             {"before": {"worker_concurrency": 2}, "after": {"worker_concurrency": 4}},
             None, None, None),
            ("case.created", "case", OTHER, "Gulf Aviation Services Group PJSC",
             {"borrower_name": "Gulf Aviation Services Group PJSC"}, OTHER, None, None),
            # Two MASTER TYPES sharing a key. Ids are not UUIDs here — a master's
            # id is its key — so a prompt and a template can both be called
            # `exec_summary`, and a resolver grouping by id alone would merge
            # them into one subject wearing whichever type sorted last.
            ("master.published", "master:prompts", "exec_summary", "exec_summary",
             {"version_no": 4}, None, None, None),
            ("master.published", "master:templates", "exec_summary", "exec_summary",
             {"version_no": 2}, None, None, None),
        ]
        for action, etype, eid, label, detail, case_id, run_id, cam_id in rows:
            body = {"action": action, "entity_type": etype, "entity_id": eid,
                    "detail": dict(detail,
                                   **({audit_client.ENTITY_LABEL_KEY: label} if label else {})),
                    "case_id": case_id, "run_id": run_id, "cam_id": cam_id}
            res = client.post("/api/audit/events", json=body, headers=svc)
            assert res.status_code < 400, res.text
        yield client


@pytest.fixture
def auditor():
    return make_user_headers("auditor1", ["auditor"])


# ------------------------------------------- a name resolves to its subjects
class TestANameResolvesToItsSubjects:
    def test_typing_a_borrower_finds_the_case_the_run_the_memo_and_the_document(
            self, trail, auditor):
        """The step that was missing. Every filter took an exact value out of the
        platform's vocabulary, and the only handle on a subject was a UUID."""
        res = trail.get("/api/audit/entities?q=acme", headers=auditor)
        assert res.status_code == 200
        found = {(e["entity_type"], e["label"]) for e in res.json()["entities"]}
        assert ("case", "Acme Steel Ltd") in found
        assert ("run", "Acme Steel Ltd") in found
        assert ("cam", "Acme Steel Ltd") in found
        assert ("document", "ACME_audited_FY2024.pdf") in found
        # ...and the other borrower is not in the answer
        assert not any("Gulf" in (label or "") for _, label in found)

    def test_a_filename_finds_the_document(self, trail, auditor):
        got = trail.get("/api/audit/entities?q=audited_FY2024", headers=auditor).json()
        assert [e["entity_type"] for e in got["entities"]] == ["document"]

    def test_the_match_is_case_insensitive(self, trail, auditor):
        for term in ("ACME", "acme", "AcMe StEeL"):
            got = trail.get(f"/api/audit/entities?q={term}", headers=auditor).json()
            assert got["entities"], term

    def test_each_subject_carries_its_own_event_count_and_when(self, trail, auditor):
        """Scale and recency, so the reader picks rather than opening each in
        turn."""
        got = trail.get("/api/audit/entities?q=acme", headers=auditor).json()
        case = next(e for e in got["entities"] if e["entity_type"] == "case")
        assert case["events"] >= 1
        assert case["first_seen"] and case["last_seen"]
        assert case["case_id"] == CASE

    def test_a_subject_nothing_named_falls_back_to_its_id_not_a_blank(self, trail, auditor):
        """A label this service invented is not a label the trail recorded, so an
        unnamed subject reports an empty one and the reader shows the id."""
        got = trail.get("/api/audit/entities?q=job-search-1", headers=auditor).json()
        job = next(e for e in got["entities"] if e["entity_id"] == "job-search-1")
        assert job["label"] == ""

    def test_the_list_is_capped_and_says_when_it_was(self, trail, auditor):
        """A term like "acme" across a bank's whole trail can match hundreds. The
        list exists to be chosen from, and one nobody can read is one nobody
        picks from — so the total is reported even when the list is cut."""
        got = trail.get("/api/audit/entities?q=acme&limit=1", headers=auditor).json()
        assert len(got["entities"]) == 1
        assert got["total"] >= 4
        assert got["truncated"] is True

    def test_an_empty_term_lists_the_subjects_rather_than_erroring(self, trail, auditor):
        """So the picker is usable before anything is typed."""
        got = trail.get("/api/audit/entities", headers=auditor).json()
        assert got["entities"]

    def test_the_resolver_obeys_the_same_read_scope_as_the_events(self, trail):
        """A read filter enforced in one query is not enforced. An analyst must
        not be able to enumerate entities through the resolver that the event
        list would withhold."""
        analyst = make_user_headers("analyst-nobody", ["analyst"])
        got = trail.get("/api/audit/entities?q=acme", headers=analyst).json()
        # this analyst created none of these cases, so they own none of it
        assert got["entities"] == [], got
        events = trail.get("/api/audit/events?search=acme", headers=analyst).json()
        assert events["total"] == 0

    def test_a_name_carried_ONLY_by_the_label_is_still_found(self, trail, auditor):
        """The label is load-bearing, and it is what the RESOLVER's heading comes
        from.

        A run's detail records its template and its master versions, never the
        borrower, so nothing but the label carries the name for a run — neither
        its id nor its case id contains a word of it.

        NOTE for whoever mutation-tests this: removing the `entity_label` clause
        from `_searchable` changes nothing observable, and that is correct rather
        than a hole. The label's authoritative copy lives INSIDE `detail`, which
        the detail-text clause also searches, so the column is a fast path to a
        name that is findable either way — a column lookup instead of a table
        scan. Where the column IS load-bearing is the resolver's label, and that
        is pinned by the tests above (an empty index there gives every subject a
        blank heading and they fail).
        """
        got = trail.get("/api/audit/entities?q=Acme%20Steel", headers=auditor).json()
        run = next((e for e in got["entities"] if e["entity_type"] == "run"), None)
        assert run is not None, got["entities"]
        # ...and the name really is absent from everything else on that row
        events = trail.get("/api/audit/events?entity_id=run-search-1",
                           headers=auditor).json()["events"]
        (event,) = events
        assert "acme" not in event["entity_id"].lower()
        assert "acme" not in (event["case_id"] or "").lower()
        rest = {k: v for k, v in event["detail"].items()
                if k != audit_client.ENTITY_LABEL_KEY}
        assert "acme" not in str(rest).lower(), rest

    def test_two_subjects_sharing_an_id_stay_two_subjects(self, trail, auditor):
        """Ids are not unique across types: a master's id is its KEY, so a
        `prompts` master and a `templates` master can both be `exec_summary`.
        Grouped by id alone they merge into one row wearing the wrong type."""
        got = trail.get("/api/audit/entities?q=exec_summary", headers=auditor).json()
        types = sorted(e["entity_type"] for e in got["entities"]
                       if e["entity_id"] == "exec_summary")
        assert types == ["master:prompts", "master:templates"], got["entities"]

    def test_the_count_is_this_subject_s_own_events(self, trail, auditor):
        """Exactly, not "at least": a count that is really a sequence number or a
        row id looks plausible and orders the list wrongly."""
        got = trail.get("/api/audit/entities?q=exec_summary", headers=auditor).json()
        for entity in got["entities"]:
            if entity["entity_id"] == "exec_summary":
                assert entity["events"] == 1, entity
        acme = trail.get("/api/audit/entities?q=acme", headers=auditor).json()
        case = next(e for e in acme["entities"] if e["entity_type"] == "case")
        assert case["events"] == 1, case

    def test_a_bad_scope_is_refused_here_too(self, trail, auditor):
        assert trail.get("/api/audit/entities?scope=nonsense",
                         headers=auditor).status_code == 422


# ------------------------------------------- the label is protected, not bolted on
class TestTheLabelIsHashProtected:
    def test_it_lives_inside_the_detail_the_hash_covers(self, trail, auditor):
        got = trail.get(f"/api/audit/events?case_id={CASE}&action=case.created",
                        headers=auditor).json()
        (event,) = got["events"]
        assert event["detail"][audit_client.ENTITY_LABEL_KEY] == "Acme Steel Ltd"
        # NOT a top-level field: adding one would change the expected hash of
        # every event ever written and make verify-chain report tampering on a
        # database nobody has touched
        assert audit_client.ENTITY_LABEL_KEY not in event

    def test_the_chain_still_verifies_end_to_end(self, trail, auditor):
        """The whole reason the label went where it went."""
        got = trail.get("/api/audit/verify-chain", headers=auditor).json()
        assert got["intact"] is True, got
        assert got["first_break_seq"] is None

    def test_the_hashed_fields_are_unchanged(self):
        """Pinned as a SET, so a later field added to `core_fields` fails here
        rather than silently invalidating every historical hash."""
        from cam.services.audit.models import AuditEvent

        row = AuditEvent(actor="a", actor_roles=[], action="x", entity_type="t",
                         entity_id="i", detail={}, entity_label="a label")
        assert set(row.core_fields()) == {
            "id", "ts", "actor", "actor_roles", "action", "entity_type",
            "entity_id", "case_id", "run_id", "cam_id", "correlation_id", "detail"}
        # ...and the index is not among them, nor served as a field of its own
        assert "entity_label" not in row.core_fields()
        assert "entity_label" not in row.to_dict()

    def test_the_index_is_mirrored_from_the_protected_copy(self, trail):
        """Never taken from a separate field on the request: an index that can be
        set independently of the record it indexes is a second, unprotected
        record."""
        source = (pathlib.Path(__file__).resolve().parents[1] / "src" / "cam" /
                  "services" / "audit" / "main.py").read_text()
        assert "entity_label=str((body.detail or {}).get(" in source

    def test_the_client_folds_the_label_into_the_detail(self):
        """`with_label` is the whole of the decision and none of the plumbing, so
        it is a function and this needs no network fake."""
        out = audit_client.with_label({"segment": "corporate"}, "Acme Steel Ltd")
        assert out == {"segment": "corporate",
                       audit_client.ENTITY_LABEL_KEY: "Acme Steel Ltd"}

    def test_no_label_leaves_the_detail_exactly_as_it_was(self):
        for empty in (None, ""):
            assert audit_client.with_label({"a": 1}, empty) == {"a": 1}
        assert audit_client.with_label(None, None) == {}

    def test_the_caller_s_detail_is_not_mutated(self):
        """The emitter's own dict is often a literal reused across a loop."""
        original = {"a": 1}
        audit_client.with_label(original, "Name")
        assert original == {"a": 1}

    def test_a_caller_s_own_label_key_is_not_overwritten(self):
        """`setdefault`, not assignment: an emitter that already recorded a label
        of its own meant something by it."""
        out = audit_client.with_label({audit_client.ENTITY_LABEL_KEY: "mine"}, "theirs")
        assert out[audit_client.ENTITY_LABEL_KEY] == "mine"

    def test_a_long_label_is_truncated_rather_than_indexed_whole(self):
        """A search handle, not a payload: a truncated borrower name is still
        findable and a document's first paragraph is not an index."""
        out = audit_client.with_label({}, "A" * 500)
        assert len(out[audit_client.ENTITY_LABEL_KEY]) == audit_client.MAX_LABEL

    def test_the_emitter_sends_it_inside_the_detail_and_nowhere_else(self):
        """Pinned on the client's own payload construction: a label sent as a
        top-level field would be outside the hash."""
        source = (pathlib.Path(__file__).resolve().parents[1] / "src" / "cam" /
                  "common" / "audit.py").read_text()
        payload = source[source.index("    event = {"):source.index("    try:")]
        assert '"detail": with_label(detail, entity_label),' in payload
        assert "entity_label\":" not in payload and '"entity_label"' not in payload

    def test_an_existing_trail_gets_the_index_column(self):
        source = (pathlib.Path(__file__).resolve().parents[1] / "src" / "cam" /
                  "services" / "audit" / "main.py").read_text()
        assert 'ensure_columns(engine, "audit_events", {"entity_label"' in source


# ------------------------------------------- searching the events themselves
class TestTheSearchReachesMoreThanTheName:
    def test_it_finds_a_document_by_its_content_hash(self, trail, auditor):
        """Off a report, off a log line. Nobody indexed this; the detail text is
        the only place it exists."""
        got = trail.get("/api/audit/events?search=9fa3c1b7de", headers=auditor).json()
        assert got["total"] == 1
        assert got["events"][0]["action"] == "document.uploaded"

    def test_it_finds_a_setting_by_its_name(self, trail, auditor):
        got = trail.get("/api/audit/events?search=worker_concurrency",
                        headers=auditor).json()
        assert [e["action"] for e in got["events"]] == ["settings.updated"]

    def test_it_finds_a_section_by_its_code(self, trail, auditor):
        got = trail.get("/api/audit/events?search=financial_analysis",
                        headers=auditor).json()
        assert got["total"] >= 1

    def test_it_finds_an_event_by_a_pasted_identifier(self, trail, auditor):
        got = trail.get("/api/audit/events?search=run-search-1", headers=auditor).json()
        assert got["total"] >= 2  # the run itself and its section

    def test_it_finds_nothing_for_a_term_nothing_holds(self, trail, auditor):
        got = trail.get("/api/audit/events?search=zzz-not-here", headers=auditor).json()
        assert got["total"] == 0

    def test_picking_a_subject_reaches_its_own_history(self, trail, auditor):
        """The search term is DROPPED when a subject is picked: the reader has
        answered the question it was asking, and leaving it on would keep
        excluding this subject's events that never mentioned the name."""
        got = trail.get(f"/api/audit/events?case_id={CASE}", headers=auditor).json()
        actions = {e["action"] for e in got["events"]}
        # including the ones that carry no label at all
        assert "run.section_completed" in actions
        assert actions >= {"case.created", "document.uploaded", "run.started", "cam.created"}


# ------------------------------------------- a period
class TestADateRangeMeansTheWholeOfTheDays:
    def test_a_bare_date_at_the_TO_end_includes_that_whole_day(self, trail, auditor):
        """Read literally, `to_ts=2026-01-14` is that day's midnight, so a
        one-day range would return the first instant of it and read as an empty
        day."""
        from cam.common.db import utcnow

        today = utcnow().date().isoformat()
        got = trail.get(f"/api/audit/events?from_ts={today}&to_ts={today}",
                        headers=auditor).json()
        assert got["total"] >= 7, got["total"]

    def test_a_range_that_excludes_everything_returns_nothing(self, trail, auditor):
        got = trail.get("/api/audit/events?from_ts=2020-01-01&to_ts=2020-01-02",
                        headers=auditor).json()
        assert got["total"] == 0

    def test_the_FROM_bound_narrows_on_its_own(self, trail, auditor):
        """Tested with no TO bound, so this fails if only the TO end is applied —
        which a two-ended range cannot tell you, because either bound alone
        excludes a far-past window."""
        future = trail.get("/api/audit/events?from_ts=2099-01-01", headers=auditor).json()
        assert future["total"] == 0
        past = trail.get("/api/audit/events?from_ts=2020-01-01", headers=auditor).json()
        assert past["total"] >= 9

    def test_the_TO_bound_narrows_on_its_own(self, trail, auditor):
        assert trail.get("/api/audit/events?to_ts=2020-01-01",
                         headers=auditor).json()["total"] == 0
        assert trail.get("/api/audit/events?to_ts=2099-01-01",
                         headers=auditor).json()["total"] >= 9

    def test_a_datetime_is_accepted_as_well_as_a_date(self, trail, auditor):
        res = trail.get("/api/audit/events?from_ts=2020-01-01T09:30:00", headers=auditor)
        assert res.status_code == 200

    def test_an_unparseable_date_names_the_field_it_came_from(self, trail, auditor):
        res = trail.get("/api/audit/events?from_ts=last-tuesday", headers=auditor)
        assert res.status_code == 422
        assert "from_ts" in res.text
        res = trail.get("/api/audit/events?to_ts=nonsense", headers=auditor)
        assert "to_ts" in res.text


# ------------------------------------------- the export matches the screen
class TestTheExportCarriesWhatNarrowedTheScreen:
    def test_it_honours_the_search_and_the_dates(self, trail, auditor):
        """It took only `case_id` and `cam_id`, so an auditor who had narrowed to
        one borrower and one week exported the whole trail and narrowed it again
        by hand."""
        res = trail.get("/api/audit/export?format=csv&search=worker_concurrency",
                        headers=auditor)
        assert res.status_code == 200
        lines = [ln for ln in res.text.strip().split("\n") if ln]
        assert len(lines) == 2, lines  # header + the one matching event
        assert "settings.updated" in lines[1]

    def test_the_recorded_name_gets_its_own_column(self, trail, auditor):
        """A spreadsheet of UUIDs is the screen's old problem, moved to Excel.

        Asserted on the CELL, at the column the header names — a header row that
        says `subject` over a column holding something else is worse than no
        column, and a substring check over the whole line cannot tell the
        difference because the name is also inside the serialised detail.
        """
        import csv as _csv
        import io as _io

        res = trail.get("/api/audit/export?format=csv&entity_type=case", headers=auditor)
        rows = list(_csv.DictReader(_io.StringIO(res.text)))
        assert rows, res.text
        assert "subject" in rows[0]
        subjects = {r["subject"] for r in rows}
        assert "Acme Steel Ltd" in subjects, subjects
        # ...and it is not silently the id
        assert CASE not in subjects

    def test_every_filter_the_screen_offers_is_accepted(self, trail, auditor):
        """A filter the screen can set and the export cannot is a file that does
        not match what was on screen."""
        qs = ("format=json&search=acme&entity_type=case&action=case.created"
              f"&case_id={CASE}&actor=svc:document&from_ts=2020-01-01"
              "&to_ts=2099-01-01&entity_id=" + CASE)
        assert trail.get(f"/api/audit/export?{qs}", headers=auditor).status_code == 200


# ------------------------------------------- the emitters carry names
class TestTheEmittersRecordTheNameTheyKnow:
    """One labelled event per subject is enough for it to be findable — the
    resolver groups by subject and takes the latest label, and picking it reaches
    the rest by id. So the label goes where the name is naturally to hand, not
    onto all 58 call sites."""

    def _source(self, *parts) -> str:
        root = pathlib.Path(__file__).resolve().parents[1] / "src" / "cam" / "services"
        return root.joinpath(*parts).read_text()

    def test_a_case_is_recorded_under_its_borrower(self):
        source = self._source("document", "main.py")
        created = source[source.index('action="case.created"'):]
        assert "entity_label=case.borrower_name" in created[:400]

    def test_a_document_is_recorded_under_its_filename(self):
        source = self._source("document", "vaf.py")
        assert "entity_label=filename" in source

    def test_a_QUARANTINED_document_is_recorded_under_its_filename_too(self):
        """The one document with no other labelled event — the upload it would
        have got never happened — and the one an auditor is most likely to come
        looking for. Found on a real end-to-end run, where the quarantined file
        was the only unnamed subject in the trail."""
        source = self._source("document", "vaf.py")
        quarantine = source[source.index('action="document.quarantined"'):]
        assert "entity_label=filename" in quarantine[:600], quarantine[:600]

    def test_a_run_is_recorded_under_its_borrower(self):
        source = self._source("orchestration", "main.py")
        started = source[source.index('action="run.started"'):]
        assert 'entity_label=case.get("borrower_name"' in started[:500]

    def test_a_memo_is_recorded_under_the_name_on_it(self):
        source = self._source("output", "main.py")
        created = source[source.index('action="cam.created"'):]
        assert 'entity_label=(cam.placeholders or {}).get("borrower_name"' in created[:500]

    def test_a_master_is_recorded_under_its_key(self):
        source = self._source("master_config", "main.py")
        assert "entity_label=key," in source


# ------------------------------------------- the reader
class TestTheReaderShowsWhatHappened:
    def _page(self) -> str:
        return (UI / "pages" / "audit" / "AuditPage.tsx").read_text()

    def _detail(self) -> str:
        return (UI / "pages" / "audit" / "EventDetail.tsx").read_text()

    def test_the_row_no_longer_expands_to_a_json_dump(self):
        page = self._page()
        detail_row = page[page.index('className="detail-row"'):]
        assert "<EventDetail" in detail_row[:600]
        assert "JSON.stringify" not in detail_row[:600]

    def test_a_change_is_rendered_as_a_change(self):
        """`before` and `after` read as two unrelated rows in a generic table,
        which cannot answer the one question the reader has."""
        source = self._detail()
        assert "'settings.updated'" in source
        assert "BeforeAfter" in source
        # only the keys that MOVED: `before` snapshots every setting, so listing
        # its keys prints thirty unchanged rows around the one that changed
        assert "JSON.stringify(before[k]) !== JSON.stringify(after[k])" in source

    def test_an_unrecognised_action_is_never_blank(self):
        """Actions are added regularly, and a renderer that knows only the ones
        it was written for shows nothing for the newest and most interesting."""
        source = self._detail()
        body = source[source.index("function body("):]
        assert "Rows data={event.detail" in body.replace("<", "").replace(" ", " ")[:900] \
            or "<Rows data={event.detail ?? {}} />" in body[:900]

    def test_the_raw_record_is_always_one_click_away(self):
        """An auditor is entitled to it, and a shape no panel anticipated is
        still reachable."""
        source = self._detail()
        assert "Show" in source and "JSON" in source
        assert "JSON.stringify(event, null, 2)" in source

    def test_the_chain_is_shown_as_the_chain(self):
        """`prev_hash` beside `detail` read as something about the event."""
        source = self._detail()
        chain = source[source.index('className="event-chain"'):]
        assert "sequence" in chain[:600]
        assert "covers" in chain[:900]

    def test_the_filters_are_pickers_over_closed_vocabularies(self):
        """They were free-text boxes wanting exact values out of the platform's
        own vocabulary, which meant knowing it by heart."""
        page = self._page()
        bar = page[page.index('className="filter-bar"'):page.index('className="audit-active"')]
        assert bar.count("<select") == 3, bar.count("<select")
        assert "AUDIT_ACTIONS.map" in bar
        assert 'type="date"' in bar

    def test_the_search_is_the_first_thing_on_the_page(self):
        page = self._page()
        assert page.index('className="audit-search"') < page.index('className="filter-bar"')

    def test_the_subject_column_shows_the_name_where_there_is_one(self):
        """Eight characters of a UUID identify nothing, and it was all this
        column had."""
        page = self._page()
        assert "entity_label" in page

    def test_what_is_narrowing_the_list_is_said_in_words(self):
        """A filter set by clicking a search result is otherwise invisible: the
        reader sees a short list and no reason for it.

        Asserted on the CONDITION that renders it, not on the identifier being
        somewhere in the file: `{false ? (` leaves every name in place and shows
        nothing.
        """
        page = self._page()
        assert "activeChips.length > 0 ? (" in page
        chips = page[page.index('className="audit-active"'):]
        assert "activeChips.map(" in chips[:400]
        assert "chip-dismiss" in chips[:900]
        # each chip clears the filter it names, or it is a label and not a way out
        assert "[c.key]: ''" in chips[:1400]

    def test_every_filter_the_page_sets_can_be_seen_and_cleared(self):
        """A chip per filter, including the two set by clicking a search result —
        those are the ones with no visible control of their own."""
        page = self._page()
        chips = page[page.index("const activeChips"):page.index("const hasFilters")]
        for key in ('search', 'entity_id', 'case_id', 'entity_type', 'action',
                    'actor', 'from_ts', 'to_ts'):
            assert f"key: '{key}'" in chips, key
