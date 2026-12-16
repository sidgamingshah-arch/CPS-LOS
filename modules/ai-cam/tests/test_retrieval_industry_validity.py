"""The industry library under the document validity master (ADR-0041).

The published `industry_report` rule decides when a library report is stale
and the lookup's too-old floor; `retrieval_industry_max_age_years` decides
only where no rule is published. A stale entry the rule finds valid again is
revived — staleness follows the rule both ways, as a case document's validity
does — but only on the evidence a filing needs (round 4: a report is filed
only on positive evidence of a free release) and never past a wall. Revival
is no way round the startup sweep, the walls or the held queue: what it
leaves, the sweep leaves too.

With no rule published everything is as before (every other industry suite
runs on that path, unchanged). With the master unreadable nothing is marked
either way on that read: a stale mark is stored, and one made on a guess
would outlive the outage.

The harness clock is 27 October 2026.
"""
from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from cam.common import validity as V
from cam.services.retrieval import engine as E
from cam.services.retrieval import industry as I
from cam.services.retrieval import main, resolver
from cam.services.retrieval.models import (ROUTE_INDUSTRY, LibraryEntry, PaywallRecord,
                                           Receipt)
from tests.conftest import make_user_headers
from tests.industry_harness import STEEL, IndustryHarness
from tests.retrieval_harness import CONTACT, NOW, make_pdf

FERRUM = "ferrum-research.example"
REVIEWER = make_user_headers("ind-val-reviewer", ["reviewer"])
# Read at import, before the conftest stub replaces it for every test: the
# resolver's own call is tested against a fake gateway read, never the network.
REAL_FETCH = getattr(resolver, "fetch_validity_rule", None)

# the note an entry the setting staled carries (`mark_stale` with no rule)
STALED = ("its period ({year}) is older than 1 years (retrieval_industry_max_age_years), as of "
          "2026-10-20")
CC_BY = "This report is licensed under CC BY 4.0."
FREE = "This report is free of charge."
CONFLICT = "Single-user licence, published free of charge."
LICENSED = "Licensed to: Gulf Commercial Bank PJSC"


def _row(valid_for: int = 1, unit: str = "years", measured_from: str = "period_end",
         version: int = 3) -> dict:
    """The published read's row for `industry_report`, as master-config serves it."""
    return {"doctype_code": V.INDUSTRY_REPORT, "doctype_name": "Industry Report",
            "valid_for": valid_for, "unit": unit, "measured_from": measured_from,
            "note": "Illustrative default.", "version": version}


def _rule(*args, **kwargs) -> V.Rule:
    return V.Rule.from_payload(_row(*args, **kwargs))


class _Asked:
    """A fake `validity_rule` collaborator that records what it was asked and
    how many sessions were open when it was."""

    def __init__(self, answer, *, sessions=None):
        self.answer, self.sessions, self.asked, self.open_then = answer, sessions, [], []

    def __call__(self, code: str):
        self.asked.append(code)
        self.open_then.append(self.sessions.open if self.sessions is not None else 0)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class _Tracked:
    """A session factory that counts the sessions open at any moment."""

    def __init__(self, factory):
        self.factory, self.open = factory, 0

    def __call__(self):
        tracker, session = self, self.factory()

        class _Open:
            def __enter__(self):
                tracker.open += 1
                return session.__enter__()

            def __exit__(self, *exc):
                tracker.open -= 1
                return session.__exit__(*exc)
        return _Open()


@pytest.fixture
def h(tmp_path, monkeypatch) -> IndustryHarness:
    return IndustryHarness(tmp_path, monkeypatch, demo=True)


def _seed(sessions, settings, *, year: int = 2025, status: str = "stale", evidence: str = "e1",
          lines: tuple = (), slug: str = "gso", industry: str = "steel",
          approved_by: str | None = None, held_reason: str | None = None,
          retired_from: str | None = None, note: str | None = STALED,
          same_as: tuple[str, str] | None = None, name: str = "Global",
          content: bytes | None = None, countries: tuple[str, ...] = (),
          title: str | None = None) -> tuple[str, str]:
    """A library entry as an earlier lookup left it — its stored bytes and the
    receipt it rests on — and its (id, sha256). `evidence`: "e1" (a clean
    page linked the file), "e2:<line>" (the file's own line), "unshown" (a
    receipt whose free_release did not pass) or "no_receipt". `same_as`
    reuses another entry's (sha256, filename): one report, two entries. `name`
    tells one report's title stem from another's: two entries of one stem
    are editions of one report, and supersede each other. `content` (with its
    `title`) stores those bytes instead, and `countries` scopes the entry."""
    title = title or f"{name} Steel Outlook {year}"
    note = note.format(year=year) if note is not None else None
    filename = f"{slug}-{year}.pdf"
    url = f"https://{FERRUM}/files/{filename}"
    if same_as is None:
        content = content or make_pdf(
            [title, f"Published by Ferrum Research, October {year}", *lines],
            "Steel demand is forecast to grow. " * 60, 12)
        sha = hashlib.sha256(content).hexdigest()
        I.store_report(settings, sha, filename, content)
        size = len(content)
    else:
        (sha, filename), size = same_as, 0
    checks: dict = {}
    if evidence == "e1":
        checks["free_release"] = {"pass": True, "detail": (
            f"https://{FERRUM}/insights/{slug}/, a page of {FERRUM}'s own that sells nothing and "
            "carries no doubt, links this exact file (E1)")}
    elif evidence.startswith("e2:"):
        checks["free_release"] = {"pass": True, "detail": (
            f"the report's own first pages state its open release: '{evidence[3:]}' (E2)")}
    elif evidence == "unshown":
        checks["free_release"] = {"pass": None, "detail": "no page vouched for it"}
    with sessions() as db:
        receipt_id = ""
        if evidence != "no_receipt":
            receipt = Receipt(route=ROUTE_INDUSTRY, source_url=url, final_url=url, sha256=sha,
                              original_sha256=sha, lookup_id="lookup-earlier",
                              kind="industry_report", size_bytes=size, outcome="filed",
                              case_id="case-ind-a", checks=checks)
            db.add(receipt)
            db.flush()
            receipt_id = receipt.id
        row = LibraryEntry(industry_code=industry, country=countries[0] if countries else "",
                           countries=list(countries), title=title,
                           title_stem=I.title_stem(title), stems=[I.title_stem(title)],
                           publisher_host=FERRUM, source_url=url, final_url=url, sha256=sha,
                           size_bytes=size, filename=filename, content_type="application/pdf",
                           period_year=year, receipt_id=receipt_id, status=status,
                           approved_by=approved_by, held_reason=held_reason,
                           retired_from=retired_from, note=note)
        db.add(row)
        db.commit()
        return row.id, sha


def _state(sessions) -> dict:
    with sessions() as db:
        return {r.id: (r.status, r.note, r.held_reason, r.held_detail, r.superseded_by,
                       r.held_case_id, r.held_lookup_id)
                for r in db.query(LibraryEntry).all()}


def _get(sessions, entry_id: str) -> LibraryEntry:
    with sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        db.expunge(row)
        return row


def _revive(h, rule: V.Rule) -> list[str]:
    with h.sessions() as db:
        changed = I.revive_valid(db, now=NOW, rule=rule, settings=h.settings)
        db.commit()
    return changed


def _wall(sessions, *, refused: str = "", copy: str = "", urls: tuple = ()) -> None:
    from datetime import timedelta
    with sessions() as db:
        db.add(PaywallRecord(site_key=FERRUM, url=f"https://{FERRUM}/shop/gso/",
                             quote="Buy now", urls=list(urls), stems=[], sold=[], files=[],
                             sha256=copy or None, refused_sha256=[refused] if refused else [],
                             lookup_id="lookup-earlier", met_at=NOW - timedelta(days=30),
                             until=NOW + timedelta(days=300)))
        db.commit()


# ================================================================ mark_stale under the rule

def test_a_one_year_rule_stales_a_2024_report_with_the_rules_note_and_keeps_2025(h):
    """The shipped default, 1 year from the period end: a 2024 report's
    validity ended on 31 December 2025, so in October 2026 it is stale, and
    its note names the rule, its version and the day, where the two-year
    setting kept it active."""
    old, _ = _seed(h.sessions, h.settings, year=2024, status="active", note=None)
    new, _ = _seed(h.sessions, h.settings, year=2025, status="active", note=None)
    with h.sessions() as db:
        marked = I.mark_stale(db, now=NOW, max_age=2, rule=_rule(1))
        db.commit()
    assert marked == [old]
    assert _get(h.sessions, old).status == "stale"
    assert _get(h.sessions, old).note == (
        "its validity ended on 31 December 2025: industry_report documents are valid for 1 year "
        "from the end of their period (2024) under the document validity master (v3), as of "
        "2026-10-27")
    assert _get(h.sessions, new).status == "active"


def test_a_two_year_rule_stales_exactly_the_entries_the_two_year_setting_did(h):
    """The equivalence (ADR-0041): N whole years from the period end is the
    setting's own arithmetic, so a bank whose rule says what its setting said
    sees no entry move. The setting passed beside the rule is ignored."""
    ids = {year: _seed(h.sessions, h.settings, year=year, status="active", note=None)[0]
           for year in range(2021, 2027)}
    with h.sessions() as db:
        by_setting = set(I.mark_stale(db, now=NOW, max_age=2))
        db.rollback()
    with h.sessions() as db:
        by_rule = set(I.mark_stale(db, now=NOW, max_age=7, rule=_rule(2)))
        db.rollback()
    assert by_rule == by_setting == {ids[2021], ids[2022], ids[2023]}


# ================================================================ revive_valid

def test_a_longer_rule_makes_a_report_a_shorter_one_staled_active_again(h):
    """The bank lengthened the rule, or replaced a shipped default: staleness
    follows the rule both ways (ADR-0041, amending ADR-0040). The note keeps
    why it went stale, and says why it is valid again."""
    entry_id, _ = _seed(h.sessions, h.settings, year=2024, status="active", note=None)
    with h.sessions() as db:
        I.mark_stale(db, now=NOW, max_age=2, rule=_rule(1))
        db.commit()
    stale_note = _get(h.sessions, entry_id).note
    assert _revive(h, _rule(2, version=4)) == [entry_id]
    row = _get(h.sessions, entry_id)
    assert row.status == "active"
    assert row.note == (
        f"{stale_note} | then valid again under the document validity master (v4): "
        "industry_report documents are valid for 2 years, so this one is valid until 31 "
        "December 2026, as of 2026-10-27")
    assert _revive(h, _rule(2, version=4)) == []          # idempotent


@pytest.mark.parametrize("revived_year, other_year, revived_ends", [
    (2024, 2025, "superseded"),       # a newer active edition: the revived one is older
    (2025, 2024, "active"),           # the revived one is newer: it supersedes the other
])
def test_a_revived_report_is_put_through_the_lookups_supersession(h, revived_year, other_year,
                                                                  revived_ends):
    """Revived as plain "active" beside its newer edition, the older one was
    filed into every new case next to it, as an approved one was before round
    5 (N-L3): the lookup's own supersession decides between them."""
    revived, _ = _seed(h.sessions, h.settings, year=revived_year)
    other, _ = _seed(h.sessions, h.settings, year=other_year, status="active", note=None)
    assert _revive(h, _rule(3)) == [revived]
    assert _get(h.sessions, revived).status == revived_ends
    if revived_ends == "superseded":
        assert _get(h.sessions, revived).superseded_by == other
        assert _get(h.sessions, other).status == "active"
    else:
        assert _get(h.sessions, other).status == "superseded"
        assert _get(h.sessions, other).superseded_by == revived


def test_a_report_a_paywall_covers_stays_stale_when_the_rule_makes_it_valid(h):
    """The approval route's own refusal: valid again over a wall met since it
    went stale, a sold report went back into every later case."""
    entry_id, _ = _seed(h.sessions, h.settings, year=2024)
    _wall(h.sessions, urls=(f"https://{FERRUM}/files/gso-2024.pdf",))
    before = _state(h.sessions)
    assert _revive(h, _rule(2)) == []
    assert _state(h.sessions) == before


def test_nothing_is_revived_where_no_rule_is_published(h, monkeypatch):
    """With no rule the setting decides, exactly as before, and nothing
    revives: revival is the rule's, and a setting lengthened by hand was never
    a reason to put a stale report back (ADR-0040)."""
    def never(*a, **k):
        raise AssertionError("revive_valid is called only with a published rule")
    monkeypatch.setattr(I, "revive_valid", never)
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2024", year=2024).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    monkeypatch.setattr(h.settings, "retrieval_industry_max_age_years", 1)
    h.industry_lookup(case_id="case-ind-b")
    [entry] = h.library()
    assert entry["status"] == "stale"
    asked = _Asked(None)
    h.collaborators.validity_rule = asked
    monkeypatch.setattr(h.settings, "retrieval_industry_max_age_years", 3)
    c = h.industry_lookup(case_id="case-ind-c")
    assert asked.asked == [V.INDUSTRY_REPORT]
    [entry] = h.library()
    assert entry["status"] == "stale" and h.filed_into("case-ind-c") == []
    assert not any("valid again" in n for n in c["notes"])


# ================================================================ the lookup

def test_a_lookup_under_a_one_year_rule_refuses_a_2024_report_as_too_old(h):
    """The lookup's too-old floor follows the same rule as staleness, so a
    report the library would mark stale on the next read is not filed today:
    the floor is 2025, where the two-year setting allowed 2024."""
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2024", year=2024).publish()
    h.industry_results = [ferrum.landing]
    asked = _Asked(_row(1))
    h.collaborators.validity_rule = asked
    lookup = h.industry_lookup()
    assert asked.asked == [V.INDUSTRY_REPORT]
    assert [s["reason_code"] for s in lookup["skipped"]] == ["too_old"]
    assert h.filed == [] and h.library() == []
    [receipt] = h.industry_receipts(lookup["id"])
    assert receipt["checks"]["year"]["pass"] is False
    assert "2025 or later is required" in receipt["checks"]["year"]["detail"]


def test_a_rule_measured_from_receipt_leaves_the_floor_to_the_setting(h, monkeypatch):
    """A report fetched today is received today, so a receipt-based rule sets
    no period floor (Decided D7): the setting's does."""
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2023", year=2023).publish()
    h.industry_results = [ferrum.landing]
    monkeypatch.setattr(h.settings, "retrieval_industry_max_age_years", 3)
    asked = _Asked(_row(1, measured_from="received"))
    h.collaborators.validity_rule = asked
    lookup = h.industry_lookup()
    assert asked.asked == [V.INDUSTRY_REPORT]
    assert len(lookup["filed"]) == 1, lookup["skipped"]
    [entry] = h.library()
    assert entry["status"] == "active"


def test_a_lookup_with_no_validity_collaborator_asks_no_master(h, monkeypatch):
    """`validity_rule` None (every test fake, and any collaborator set built
    without one): no masters read at all, and the setting decides."""
    def no_network(code):
        raise AssertionError("the master was asked")
    monkeypatch.setattr(resolver, "fetch_validity_rule", no_network)
    assert h.collaborators.validity_rule is None
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2024", year=2024).publish()
    h.industry_results = [ferrum.landing]
    assert len(h.industry_lookup()["filed"]) == 1


def test_an_unreadable_master_marks_nothing_and_the_floor_falls_back_to_the_setting(
        h, monkeypatch):
    """A stale mark is STORED: made on a guess while the master was down, it
    would outlive the outage. So nothing is marked stale — not even what the
    setting would mark — and nothing valid again, the lookup says why, and
    its own floor is the setting's. What it files from the library is held
    to the setting's age limit too, in memory: filed unchecked, a report
    the setting would have staled went into the case on an outage, which
    before the master existed it never did."""
    old = h.publisher(FERRUM, title="Global Steel Outlook 2024", year=2024).publish()
    h.industry_results = [old.landing]
    h.industry_lookup(case_id="case-ind-a")
    stale_id, _ = _seed(h.sessions, h.settings, year=2025, slug="other-outlook")
    monkeypatch.setattr(h.settings, "retrieval_industry_max_age_years", 1)
    asked = _Asked(RuntimeError("master-config is down"))
    h.collaborators.validity_rule = asked
    b = h.industry_lookup(case_id="case-ind-b")
    assert asked.asked == [V.INDUSTRY_REPORT]
    # the note says what went unchecked, not only what was not marked
    assert ("the document validity master could not be read, so no library report was marked "
            "stale or valid again on this lookup, and the reports filed from the library were "
            "not checked against the published document validity rule: the age limit in "
            "retrieval_industry_max_age_years (1 year) applied instead") in b["notes"]
    statuses = {e["id"]: e["status"] for e in h.library()}
    assert statuses[stale_id] == "stale"
    assert [s for i, s in statuses.items() if i != stale_id] == ["active"]
    # active, and not filed: the 2024 report is past the setting's one year
    assert h.filed_into("case-ind-b") == []
    # the floor is the setting's (1 year: 2025), for a candidate fetched now
    young = h.publisher("metals-insight.example", title="Steel Market Report 2024",
                        slug="steel-market", name="Metals Insight", year=2024).publish()
    h.industry_results = [young.landing]
    c = h.industry_lookup(case_id="case-ind-c", refresh=True)
    assert "too_old" in [s["reason_code"] for s in c["skipped"]]
    [receipt] = [r for r in h.industry_receipts(c["id"]) if "metals-insight" in r["source_url"]]
    assert "2025 or later is required" in receipt["checks"]["year"]["detail"]


def test_a_rule_lengthened_later_files_a_report_a_shorter_one_staled(h):
    """End to end on a lookup's own evidence: filed under the setting, stale
    under the shipped one-year rule, then valid again when the bank publishes
    two years — filed into the next case from the library's own copy, with
    no request to the publisher."""
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2024", year=2024).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    h.collaborators.validity_rule = _Asked(_row(1))
    b = h.industry_lookup(case_id="case-ind-b")
    [entry] = h.library()
    assert entry["status"] == "stale" and h.filed_into("case-ind-b") == []
    assert "1 library report(s) are now stale and are not filed into new cases" in b["notes"]
    sent = h.web.to_host(FERRUM)
    h.collaborators.validity_rule = _Asked(_row(2, version=4))
    c = h.industry_lookup(case_id="case-ind-c")
    [entry] = h.library()
    assert entry["status"] == "active"
    assert "1 library report(s) are valid again under the document validity master" in \
        c["notes"]
    assert len(h.filed_into("case-ind-c")) == 1 and h.web.to_host(FERRUM) == sent


def test_a_lookup_says_what_revival_held_and_withdrew_and_files_neither(h):
    """Valid again is not filed: the lookup says which reports the rule made
    valid, and which of them revival held for a reviewer or withdrew, so a
    case short of reports is not left guessing why."""
    held_id, _ = _seed(h.sessions, h.settings, evidence="no_receipt", name="Alpha")
    copy_id, _ = _seed(h.sessions, h.settings, lines=(LICENSED,), name="Bravo")
    back_id, back_sha = _seed(h.sessions, h.settings, name="Charlie")
    h.collaborators.validity_rule = _Asked(_row(2))
    lookup = h.industry_lookup()
    statuses = {e["id"]: e["status"] for e in h.library()}
    assert statuses == {held_id: "held", copy_id: "withdrawn", back_id: "active"}
    notes = lookup["notes"]
    assert "1 library report(s) are valid again under the document validity master" in notes
    assert any(n.startswith("1 library report(s) valid again under the document validity "
                            "master are held for a reviewer") for n in notes), notes
    assert any(n.startswith("1 library report(s) valid again under the document validity "
                            "master read as a licensed copy") for n in notes), notes
    assert [d["sha256"] for d in h.filed] == [back_sha]


def test_a_lookup_reads_the_master_once_and_never_inside_a_database_session(h):
    """One masters read per lookup (Decided D20), and none with a session
    open: a hung master would hold a connection the whole timeout."""
    tracked = _Tracked(h.sessions)
    h.industry_engine.sessions = tracked
    asked = _Asked(_row(2), sessions=tracked)
    h.collaborators.validity_rule = asked
    ferrum = h.publisher(FERRUM).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-ind-a")
    h.industry_lookup(case_id="case-ind-b")
    assert asked.asked == [V.INDUSTRY_REPORT, V.INDUSTRY_REPORT]
    assert asked.open_then == [0, 0]


# ================================================================ rule 1: revival needs evidence

@pytest.mark.parametrize("shape, kwargs, status, reason, said", [
    ("e1", {"evidence": "e1"}, "active", None, ""),
    ("approved", {"evidence": "unshown", "approved_by": "reviewer1"}, "active", None, ""),
    ("e2_still_open", {"evidence": f"e2:{CC_BY}", "lines": (CC_BY,)}, "active", None, ""),
    ("no_receipt", {"evidence": "no_receipt"}, "held", "no_free_release",
     "filed before free-release evidence was required"),
    ("unshown", {"evidence": "unshown"}, "held", "no_free_release",
     "filed before free-release evidence was required"),
    ("e2_no_longer", {"evidence": f"e2:{FREE}", "lines": (FREE,)}, "held", "no_free_release",
     "no longer evidence of a free release"),
])
def test_a_revived_report_is_active_only_on_evidence_of_a_free_release(h, shape, kwargs, status,
                                                                       reason, said):
    """The startup sweep holds an ACTIVE entry with no evidence of a free
    release, but reads a stale one for a licensed copy alone: revived to
    active on the rule's word, a report filed before evidence was required
    went into every new case past the sweep. Revived only on a reviewer's
    approval or a receipt whose free_release passed (and an E2 its bytes
    still state); otherwise held for a reviewer."""
    entry_id, _ = _seed(h.sessions, h.settings, **kwargs)
    assert _revive(h, _rule(2)) == [entry_id]
    row = _get(h.sessions, entry_id)
    assert row.status == status, (row.status, row.held_detail)
    assert row.held_reason == reason
    if status == "held":
        # the hold's own words (V-7): the sweep's told the reviewer the
        # service had held it at startup; why it had no evidence is the note's
        assert row.held_detail == REVIVAL_HELD and said in row.note
        assert (row.held_case_id, row.held_lookup_id) == (None, None)
        assert "valid again under the document validity master" in row.note


@pytest.mark.parametrize("status, retired_from, held_reason", [
    ("withdrawn", None, None),
    ("retired", "active", None),
    ("retired", "held", "no_free_release"),       # a reviewer's rejection
    ("held", None, "doubt_on_page"),
    ("superseded", None, None),
])
def test_revival_never_touches_an_entry_that_is_not_stale(h, status, retired_from, held_reason):
    """Only the calendar's mark is the rule's to lift: a wall's withdrawal, a
    reviewer's retirement or rejection, a hold and a newer edition are not
    about age, and valid under the rule each stays what it is."""
    entry_id, _ = _seed(h.sessions, h.settings, year=2026, status=status,
                        retired_from=retired_from, held_reason=held_reason, note="kept")
    before = _state(h.sessions)
    assert _revive(h, _rule(2)) == []
    assert _state(h.sessions) == before


# ================================================================ rule 2: never past a wall

@pytest.mark.parametrize("walled", ["refused", "copy_wall", "withdrawn_elsewhere"])
def test_revival_never_revives_bytes_a_wall_refused(h, walled):
    """A report is its bytes (round 5): bytes a wall refused — recorded on a
    page wall that refused them, on a copy wall, or withdrawn for another
    industry — are a paid report's wherever the library holds them, and stay
    stale. The wall's own time is no matter (round 7, Q-O6)."""
    entry_id, sha = _seed(h.sessions, h.settings)
    if walled == "refused":
        _wall(h.sessions, refused=sha)
    elif walled == "copy_wall":
        _wall(h.sessions, copy=sha)
    else:
        _seed(h.sessions, h.settings, industry="cement", status="withdrawn",
              same_as=(sha, "gso-2025.pdf"), note="withdrawn on 2026-05-02 by a lookup")
    before = _state(h.sessions)
    assert _revive(h, _rule(2)) == []
    assert _state(h.sessions) == before


def test_revival_withdraws_and_walls_a_stale_report_whose_bytes_read_as_a_licensed_copy(h):
    """Its own first pages say it is someone's licensed copy: never revived,
    and withdrawn and walled as the startup sweep withdraws a stale one, so
    the sweep finds nothing left to do (rule 3) and every lookup refuses the
    bytes."""
    entry_id, sha = _seed(h.sessions, h.settings, lines=(LICENSED,), approved_by="reviewer1")
    assert _revive(h, _rule(2)) == [entry_id]
    row = _get(h.sessions, entry_id)
    assert row.status == "withdrawn"
    assert "a licensed copy ('Licensed to:" in row.note
    assert I.withdrawn_copy(row)
    with h.sessions() as db:
        [wall] = db.query(PaywallRecord).all()
        assert wall.sha256 == sha and sha in (wall.refused_sha256 or [])


@pytest.mark.parametrize("elsewhere, approved, lines, status, reason", [
    ("doubt_on_page", None, (), "held", "doubt_on_page"),
    ("sample_of_paid", None, (), "held", "sample_of_paid"),
    # its own first pages hold it on a stronger doubt than the other's
    ("sample_of_paid", None, (CONFLICT,), "held", "licence_conflict"),
    # a doubt never moves an approved entry to held (P-O2), and never revives one
    ("doubt_on_page", "reviewer1", (), "stale", None),
    # held there for want of evidence: no doubt about these bytes (P-O4)
    ("no_free_release", None, (), "active", None),
])
def test_revival_holds_bytes_another_industry_holds_on_a_doubt(h, elsewhere, approved, lines,
                                                               status, reason):
    """P-O4: bytes another industry holds on a DOUBT are held in every
    industry. Revived to active, this industry's entry of them was listed as
    a free report while the doubt waited on a reviewer."""
    entry_id, sha = _seed(h.sessions, h.settings, approved_by=approved, lines=lines)
    _seed(h.sessions, h.settings, industry="cement", status="held", held_reason=elsewhere,
          same_as=(sha, "gso-2025.pdf"), note="held")
    changed = _revive(h, _rule(2))
    row = _get(h.sessions, entry_id)
    assert (row.status, row.held_reason if row.status == "held" else None) == (status, reason)
    assert changed == ([] if status == "stale" else [entry_id])
    if reason in ("doubt_on_page", "sample_of_paid"):
        assert "held for cement on a doubt" in row.held_detail


# ================================================================ rule 3: the sweep agrees

def test_the_startup_sweep_changes_nothing_after_a_revival(h):
    """The sweep runs at startup, revival wherever staleness is read; neither
    may undo the other. Every shape of stale entry the rule finds valid,
    revived: what revival leaves, the sweep leaves too."""
    s, names = h.sessions, iter(["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot",
                                 "Golf", "Hotel", "India", "Juliet", "Kilo", "Lima", "Mike",
                                 "November", "Oscar", "Papa", "Quebec"])

    def seed(**kw):
        return _seed(s, h.settings, name=kw.pop("name", None) or next(names), **kw)
    seed(slug="e1")
    seed(slug="approved", evidence="unshown", approved_by="reviewer1")
    seed(slug="e2", evidence=f"e2:{CC_BY}", lines=(CC_BY,))
    seed(slug="no-receipt", evidence="no_receipt")
    seed(slug="unshown", evidence="unshown")
    seed(slug="no-longer", evidence=f"e2:{FREE}", lines=(FREE,))
    seed(slug="conflict", lines=(CONFLICT,))
    seed(slug="conflict-approved", lines=(CONFLICT,), approved_by="reviewer1")
    seed(slug="copy", lines=(LICENSED,))
    _, refused = seed(slug="refused")
    _wall(s, refused=refused)
    _, copied = seed(slug="copy-wall")
    _wall(s, copy=copied)
    seed(slug="paywalled")
    _wall(s, urls=(f"https://{FERRUM}/files/paywalled-2025.pdf",))
    _, doubted = seed(slug="doubted", name="Romeo")
    seed(slug="doubted", industry="cement", status="held", held_reason="sample_of_paid",
         same_as=(doubted, "doubted-2025.pdf"), note="held", name="Romeo")
    # held elsewhere on a doubt stronger than its own conflict: the stronger holds
    _, conflicted = seed(slug="doubted-conflict", lines=(CONFLICT,), name="Sierra")
    seed(slug="doubted-conflict", industry="cement", status="held", held_reason="doubt_on_page",
         same_as=(conflicted, "doubted-conflict-2025.pdf"), note="held", name="Sierra")
    _, approved = seed(slug="doubted-approved", approved_by="reviewer1", name="Tango")
    seed(slug="doubted-approved", industry="cement", status="held", held_reason="doubt_on_page",
         same_as=(approved, "doubted-approved-2025.pdf"), note="held", name="Tango")
    _, gone = seed(slug="withdrawn-elsewhere", name="Uniform")
    seed(slug="withdrawn-elsewhere", industry="cement", status="withdrawn",
         same_as=(gone, "withdrawn-elsewhere-2025.pdf"), note="withdrawn on 2026-05-02",
         name="Uniform")
    seed(year=2020, slug="still-old", evidence="no_receipt")
    changed = _revive(h, _rule(2))
    revived = _state(s)
    with s() as db:
        walls = db.query(PaywallRecord).count()
        swept = I.hold_unevidenced(db, now=NOW, settings=h.settings)
        db.commit()
        assert db.query(PaywallRecord).count() == walls
    assert swept == []
    assert _state(s) == revived
    assert len(changed) == 11
    with s() as db:
        ended = {(r.industry_code, r.filename): (r.status, r.held_reason
                                                 if r.status == "held" else None)
                 for r in db.query(LibraryEntry).all()}
    held, nfr = "held", "no_free_release"
    assert ended == {
        ("steel", "e1-2025.pdf"): ("active", None),
        ("steel", "approved-2025.pdf"): ("active", None),
        ("steel", "e2-2025.pdf"): ("active", None),
        ("steel", "no-receipt-2025.pdf"): (held, nfr),
        ("steel", "unshown-2025.pdf"): (held, nfr),
        ("steel", "no-longer-2025.pdf"): (held, nfr),
        ("steel", "conflict-2025.pdf"): (held, "licence_conflict"),
        ("steel", "conflict-approved-2025.pdf"): ("active", None),
        ("steel", "copy-2025.pdf"): ("withdrawn", None),
        ("steel", "refused-2025.pdf"): ("stale", None),
        ("steel", "copy-wall-2025.pdf"): ("stale", None),
        ("steel", "paywalled-2025.pdf"): ("stale", None),
        ("steel", "doubted-2025.pdf"): (held, "sample_of_paid"),
        ("steel", "doubted-conflict-2025.pdf"): (held, "doubt_on_page"),
        ("steel", "doubted-approved-2025.pdf"): ("stale", None),
        ("steel", "withdrawn-elsewhere-2025.pdf"): ("stale", None),
        ("steel", "still-old-2020.pdf"): ("stale", None),
        ("cement", "doubted-2025.pdf"): (held, "sample_of_paid"),
        ("cement", "doubted-conflict-2025.pdf"): (held, "doubt_on_page"),
        ("cement", "doubted-approved-2025.pdf"): (held, "doubt_on_page"),
        ("cement", "withdrawn-elsewhere-2025.pdf"): ("withdrawn", None),
    }


# ================================================================ the library list

@pytest.fixture
def svc(tmp_path, monkeypatch):
    from sqlalchemy import delete

    from cam.services.retrieval.models import IndustryLookup, LibraryLink
    main.startup()
    with main.SessionLocal() as db:
        for model in (IndustryLookup, LibraryEntry, LibraryLink, PaywallRecord):
            db.execute(delete(model))
        db.execute(delete(Receipt).where(Receipt.route == ROUTE_INDUSTRY))
        db.commit()
    h = IndustryHarness(tmp_path, monkeypatch, demo=True, sessions=main.SessionLocal)
    monkeypatch.setattr(main, "COLLABORATORS", h.collaborators)
    monkeypatch.setattr(main.settings, "retrieval_contact", CONTACT)
    monkeypatch.setattr(main.settings, "data_dir", h.settings.data_dir)
    with TestClient(main.app) as client:
        client.h = h
        yield client


def _listed(svc) -> dict:
    r = svc.get("/api/retrieval/library", headers=REVIEWER)
    assert r.status_code == 200, r.text
    return {e["id"]: e for e in r.json()["items"]}


def test_the_library_list_applies_the_published_rule_and_revives_by_it(svc, monkeypatch):
    """The list brings staleness up to date before it is read, by the same
    rule a lookup reads, once per list, and with no session open while the
    master is asked."""
    tracked = _Tracked(main.SessionLocal)
    monkeypatch.setattr(main, "SessionLocal", tracked)
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="active", note=None)
    one = _Asked(_row(1), sessions=tracked)
    monkeypatch.setattr(resolver, "fetch_validity_rule", one)
    listed = _listed(svc)[entry_id]
    assert listed["status"] == "stale" and "(v3)" in listed["note"]
    assert one.asked == [V.INDUSTRY_REPORT] and one.open_then == [0]
    two = _Asked(_row(2, version=4), sessions=tracked)
    monkeypatch.setattr(resolver, "fetch_validity_rule", two)
    listed = _listed(svc)[entry_id]
    assert listed["status"] == "active" and "valid again" in listed["note"]
    assert two.asked == [V.INDUSTRY_REPORT] and two.open_then == [0]


def test_an_unreadable_master_lists_the_library_and_marks_nothing(svc, monkeypatch):
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="active", note=None)
    stale_id, _ = _seed(main.SessionLocal, main.settings, year=2025, slug="other")
    monkeypatch.setattr(main.settings, "retrieval_industry_max_age_years", 1)
    down = _Asked(RuntimeError("master-config is down"))
    monkeypatch.setattr(resolver, "fetch_validity_rule", down)
    listed = _listed(svc)
    assert down.asked == [V.INDUSTRY_REPORT]
    assert (listed[entry_id]["status"], listed[stale_id]["status"]) == ("active", "stale")


def test_the_library_list_revives_nothing_where_no_rule_is_published(svc, monkeypatch):
    def never(*a, **k):
        raise AssertionError("revive_valid is called only with a published rule")
    monkeypatch.setattr(I, "revive_valid", never)
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="active", note=None)
    monkeypatch.setattr(main.settings, "retrieval_industry_max_age_years", 1)
    asked = _Asked(None)
    monkeypatch.setattr(resolver, "fetch_validity_rule", asked)
    listed = _listed(svc)[entry_id]
    assert asked.asked == [V.INDUSTRY_REPORT]
    # the setting's own note, exactly as before the master existed
    assert listed["status"] == "stale"
    assert "older than 1 years (retrieval_industry_max_age_years)" in listed["note"]


# ================================================================ the platform call

def test_the_resolver_reads_the_published_rule_and_raises_when_it_cannot(monkeypatch):
    """None when no rule is published; an outage RAISES, never None: read as
    "no rule", an outage would fall back to the setting and stale on a
    guess."""
    assert REAL_FETCH is not None
    calls = []

    def published(path, what, timeout=30.0):
        calls.append((path, timeout))
        # every row a rule's: a row that is none is the outage, below
        return [_row(18, "months") | {"doctype_code": "annual_report"}, _row(1)]
    monkeypatch.setattr(resolver, "_get", published)
    assert REAL_FETCH(V.INDUSTRY_REPORT) == _row(1)
    assert REAL_FETCH("credit_rating") is None
    assert calls[0] == ("/api/masters/published/validities", 3.0)

    def down(path, what, timeout=30.0):
        raise RuntimeError("502 from the gateway")
    monkeypatch.setattr(resolver, "_get", down)
    with pytest.raises(RuntimeError):
        REAL_FETCH(V.INDUSTRY_REPORT)


def test_the_real_collaborators_ask_the_resolver_and_tests_never_reach_the_master():
    """The engine's real collaborators read the rule through the resolver,
    the one module allowed to call the platform; and under test the conftest
    stub answers "no rule" without a request."""
    assert E.default_collaborators(main.settings).validity_rule is resolver.fetch_validity_rule
    assert resolver.fetch_validity_rule(V.INDUSTRY_REPORT) is None
    assert resolver.fetch_validity_rule is not REAL_FETCH


# ================================================================ what a lookup meets reaches a stale entry
#
# Staleness is the calendar's mark and nothing else. A doubt or a wall a lookup
# met for a report while its entry was stale was applied to nothing — the
# lookup held and withdrew only active entries — and a longer rule later put
# the entry back to active and filed it into every new case, over a doubt the
# library had met and a wall it had met but kept only until its record ran
# out. Each test below is that shape, ending HELD or WITHDRAWN.

SAMPLE = '<p><a href="/contact/sample-request">Request a sample</a></p>'


def _filed(h, *, year: int = 2024):
    """A report filed on a lookup's own E1, with no rule published."""
    ferrum = h.publisher(FERRUM, title=f"Global Steel Outlook {year}", year=year).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-a")
    [e] = h.library()
    assert e["status"] == "active"
    return ferrum


def _filed_then_stale(h):
    ferrum = _filed(h)
    h.collaborators.validity_rule = _Asked(_row(1))
    h.industry_lookup(case_id="case-b")          # the shipped 1-year rule: 2024 is stale
    [e] = h.library()
    assert e["status"] == "stale"
    return ferrum


def _shop_landing(h, ferrum):
    """The publisher now sells the report on the page that once gave it free."""
    from tests.retrieval_harness import html_page
    h.web.serve(ferrum.landing, html_page("Global Steel Outlook — Ferrum Research",
                                          "Purchase the full report now for $2,400.",
                                          links=[("/shop/cart?item=gso", "Add to cart"),
                                                 ("/legal/terms", "Terms of use")]))


def test_a_doubt_met_for_a_stale_reports_address_holds_it_and_a_longer_rule_files_nothing(h):
    """The page that once gave the report free now offers "Request a sample".
    Met while the entry was stale, the doubt held nothing; the bank then
    published two years, and the next lookup filed the report from the
    library without reading the page again."""
    ferrum = _filed_then_stale(h)
    ferrum.publish(landing_extra=SAMPLE)
    h.industry_results = [ferrum.landing]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    [e] = h.library()
    assert e["status"] == "held", e["note"]
    assert e["held"]["reason"] == "doubt_on_page" and e["held"]["case_id"] == "case-c"
    assert any("is held for an analyst's review from the library" in n for n in c["notes"])
    h.collaborators.validity_rule = _Asked(_row(2, version=4))
    d = h.industry_lookup(case_id="case-d")
    [e] = h.library()
    assert e["status"] == "held"
    assert h.filed_into("case-d") == []
    assert not any("valid again" in n for n in d["notes"]), d["notes"]


def test_a_selling_page_linking_a_stale_report_among_other_files_holds_it(h):
    """Rule (c) on the library: a selling catalogue, not the root, that links
    the stale report's exact address among two report files holds it, as it
    holds an active one."""
    from tests.retrieval_harness import html_page
    ferrum = _filed_then_stale(h)
    catalogue = f"{ferrum.root}/reports/"
    h.web.serve(catalogue, html_page("Research Reports — Ferrum Research",
                                     "Steel Price Forecast 2027 — USD 2,400. Buy now.",
                                     links=[(ferrum.report, "Global Steel Outlook 2024"),
                                            ("/files/spf-2027.pdf", "Steel Price Forecast 2027"),
                                            ("/legal/terms", "Terms of use")]))
    h.industry_results = [catalogue]
    h.industry_lookup(case_id="case-c", refresh=True)
    [e] = h.library()
    assert e["status"] == "held", e["note"]
    assert e["held"]["reason"] == "selling_page_links_it"
    h.collaborators.validity_rule = _Asked(_row(2, version=4))
    h.industry_lookup(case_id="case-d")
    assert h.filed_into("case-d") == [] and h.library()[0]["status"] == "held"


def test_a_doubt_met_for_a_reports_bytes_holds_their_stale_entry_in_another_industry(h):
    """A report is its bytes (N-M4): a doubt met for steel's active entry
    holds every entry of those bytes, cement's stale one too. Left stale, a
    longer rule revived cement's entry on its old E1 receipt."""
    ferrum = _filed(h, year=2025)
    [steel] = h.library()
    cement_id, _ = _seed(h.sessions, h.settings, year=2025, industry="cement",
                         same_as=(steel["sha256"], _get(h.sessions, steel["id"]).filename))
    ferrum.publish(landing_extra=SAMPLE)
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-c", refresh=True)
    statuses = {e["id"]: (e["status"], (e.get("held") or {}).get("reason")) for e in h.library()}
    assert statuses == {steel["id"]: ("held", "doubt_on_page"),
                        cement_id: ("held", "doubt_on_page")}, statuses
    with h.sessions() as db:
        assert I.revive_valid(db, now=NOW, rule=_rule(3), settings=h.settings) == []


def test_a_doubt_met_on_a_download_of_a_stale_reports_bytes_holds_it(h):
    """Under a rule measured from receipt the lookup's floor is the
    setting's, so a stale entry's bytes can be downloaded again at another
    address. Met there with a doubt, the library answered "stale" before the
    doubt was applied, and a longer rule later revived the entry over it."""
    from datetime import timedelta

    from tests.retrieval_harness import html_page
    entry_id, sha = _seed(h.sessions, h.settings, year=2025, note="stale by receipt")
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        row.fetched_at = NOW - timedelta(days=500)
        content = I.read_report(h.settings, row.sha256, row.filename)
        db.commit()
    h.collaborators.validity_rule = _Asked(_row(1, measured_from="received"))
    root = f"https://{FERRUM}"
    h.web.serve(f"{root}/robots.txt", "User-agent: *\nAllow: /\n", content_type="text/plain")
    h.web.serve(f"{root}/", html_page("Ferrum Research", "Independent research.",
                                      links=[("/legal/terms", "Terms of use")]))
    from tests.retrieval_harness import TERMS_PERMITTED
    h.web.serve(f"{root}/legal/terms", html_page("Terms of use",
                                                 TERMS_PERMITTED.format(name="Ferrum Research")))
    page = f"{root}/insights/mirror/"
    h.web.serve(page, html_page("Global Steel Outlook 2025 — Ferrum Research",
                                "Our Global Steel Outlook 2025 is free to download.", SAMPLE,
                                links=[("/dl/mirror-2025.pdf", "Download the report (PDF)"),
                                       ("/legal/terms", "Terms of use")]))
    h.web.serve(f"{root}/dl/mirror-2025.pdf", content, content_type="application/pdf")
    h.industry_results = [page]
    lookup = h.industry_lookup(case_id="case-c", refresh=True)
    row = _get(h.sessions, entry_id)
    assert row.status == "held", (row.status, lookup["skipped"])
    assert row.held_reason == "doubt_on_page"
    assert [(s["reason_code"], s["held_reason"]) for s in lookup["skipped"]
            if s.get("library_entry_id") == entry_id] == [("held_for_review", "doubt_on_page")]
    assert len([r for r in h.industry_receipts(lookup["id"]) if r["sha256"] == sha]) == 1


def test_a_wall_met_for_a_stale_report_withdraws_it_and_records_its_bytes_for_good(h):
    """Met while the entry was stale, the shop page withdrew nothing and
    recorded no bytes; 400 days on its record had run out, the bank
    published three years, and the report was filed again."""
    from datetime import timedelta
    ferrum = _filed_then_stale(h)
    _shop_landing(h, ferrum)
    h.industry_results = [ferrum.landing]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    [e] = h.library()
    assert e["status"] == "withdrawn", e["note"]
    assert any("is withdrawn from the library" in n for n in c["notes"]), c["notes"]
    [wall] = h.rows(PaywallRecord, lookup_id=c["id"])
    assert e["sha256"] in (wall["refused_sha256"] or [])
    later = NOW + timedelta(days=400)
    h.collaborators.now = lambda: later
    h.collaborators.validity_rule = _Asked(_row(3, version=5))
    h.industry_results = []
    h.industry_lookup(case_id="case-d")
    [e] = h.library()
    assert e["status"] == "withdrawn" and h.filed_into("case-d") == []
    with h.sessions() as db:
        assert e["sha256"] in I.walled_bytes(db)


def test_a_wall_met_for_a_superseded_report_withdraws_it(h):
    """A superseded edition is no case's either, but it is the publisher's
    paid report all the same: withdrawn, with its bytes recorded."""
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2024", year=2024).publish()
    entry_id, sha = _seed(h.sessions, h.settings, year=2024, status="superseded", note="kept")
    _shop_landing(h, ferrum)
    h.industry_results = [ferrum.landing]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    row = _get(h.sessions, entry_id)
    assert row.status == "withdrawn", row.note
    assert I.withdrawn_copy(row)
    [wall] = h.rows(PaywallRecord, lookup_id=c["id"])
    assert sha in (wall["refused_sha256"] or [])


# ---------------------------------------------------------------- approval under the rule

def _approve(svc, entry_id: str):
    return svc.post(f"/api/retrieval/library/{entry_id}/approve", headers=REVIEWER,
                    json={"note": "Checked the publisher's page: it is free."})


def test_approving_a_held_report_the_published_rule_has_expired_leaves_it_stale(
        svc, monkeypatch, captured_audit):
    """Approved straight to active, a 2024 report the shipped one-year rule
    had expired was filed by a lookup whose master read then failed. The
    approval is the reviewer's judgment of its release, not of its age: kept,
    so a longer rule later revives it on that approval."""
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="held",
                        evidence="unshown", held_reason="no_free_release", note="held")
    monkeypatch.setattr(resolver, "fetch_validity_rule", _Asked(_row(1)))
    r = _approve(svc, entry_id)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "stale" and out["approved_by"] == "ind-val-reviewer"
    assert "approved: Checked the publisher's page" in out["note"]
    assert "its validity ended on 31 December 2025" in out["note"]
    [event] = [e for e in captured_audit
               if e["action"] == "settings.retrieval_library_entry_approved"]
    assert event["detail"]["status"] == "stale"
    monkeypatch.setattr(resolver, "fetch_validity_rule", _Asked(_row(3, version=4)))
    assert _listed(svc)[entry_id]["status"] == "active"


def test_approving_a_held_report_the_published_rule_finds_valid_files_it_as_before(
        svc, monkeypatch):
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2025, status="held",
                        evidence="unshown", held_reason="no_free_release", note="held")
    monkeypatch.setattr(resolver, "fetch_validity_rule", _Asked(_row(1)))
    r = _approve(svc, entry_id)
    assert r.status_code == 200 and r.json()["status"] == "active", r.text


def test_approval_is_refused_while_the_validity_master_cannot_be_read(svc, monkeypatch):
    """Approved blind, a report the published rule had expired went active,
    and a lookup on the same outage files what is active unchecked."""
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="held",
                        evidence="unshown", held_reason="no_free_release", note="held")
    monkeypatch.setattr(resolver, "fetch_validity_rule",
                        _Asked(RuntimeError("master-config is down")))
    r = _approve(svc, entry_id)
    assert r.status_code == 503, r.text
    assert "document validity master could not be read" in r.json()["error"]["message"]
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.approved_by) == ("held", None)


# ---------------------------------------------------------------- rejected bytes

@pytest.mark.parametrize("where, approved", [
    ("aluminium", None),
    ("steel", None),
    # stricter than a lookup's `_overruled`: revival is no approval's moment
    ("aluminium", "reviewer1"),
])
def test_revival_leaves_stale_bytes_a_reviewer_rejected_in_any_industry(h, where, approved):
    """A lookup never files bytes a reviewer rejected (`rejected_by_reviewer`);
    revived on the rule's word, the entry was listed active beside that
    rejection."""
    entry_id, sha = _seed(h.sessions, h.settings, approved_by=approved)
    with h.sessions() as db:
        fname = db.get(LibraryEntry, entry_id).filename
    _seed(h.sessions, h.settings, industry=where, status="retired", retired_from="held",
          same_as=(sha, fname), note="rejected by a reviewer", name="Other")
    before = _state(h.sessions)
    assert _revive(h, _rule(2)) == []
    assert _state(h.sessions) == before


def test_a_rejection_of_other_bytes_does_not_stop_revival(h):
    entry_id, _ = _seed(h.sessions, h.settings)
    _seed(h.sessions, h.settings, industry="aluminium", status="retired", retired_from="held",
          note="rejected by a reviewer", name="Other", slug="other")
    assert _revive(h, _rule(2)) == [entry_id]
    assert _get(h.sessions, entry_id).status == "active"


# ---------------------------------------------------------------- an unreadable master says so

def test_an_unreadable_master_says_the_librarys_reports_went_unchecked_and_holds_them_to_the_setting(
        h, monkeypatch):
    """The lookup said only that nothing was marked; what it filed from the
    library went unchecked against the published rule, and it did not say
    so. The setting's age limit now applies to what is filed from the
    library, as it does to the lookup's floor — in memory: nothing is marked
    on a guess."""
    old_id, _ = _seed(h.sessions, h.settings, year=2024, status="active", note=None,
                      name="Alpha", slug="alpha")
    new_id, new_sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None,
                            name="Bravo", slug="bravo")
    monkeypatch.setattr(h.settings, "retrieval_industry_max_age_years", 1)
    h.collaborators.validity_rule = _Asked(RuntimeError("master-config is down"))
    lookup = h.industry_lookup(case_id="case-x")
    said = [n for n in lookup["notes"] if "could not be read" in n]
    assert said == [
        "the document validity master could not be read, so no library report was marked "
        "stale or valid again on this lookup, and the reports filed from the library were "
        "not checked against the published document validity rule: the age limit in "
        "retrieval_industry_max_age_years (1 year) applied instead"], said
    assert any(n.startswith("1 library report(s) are older than the age limit in "
                            "retrieval_industry_max_age_years") for n in lookup["notes"]), \
        lookup["notes"]
    assert [d["sha256"] for d in h.filed_into("case-x")] == [new_sha]
    statuses = {e["id"]: e["status"] for e in h.library()}
    assert statuses == {old_id: "active", new_id: "active"}


# ---------------------------------------------------------------- the rule's changes are audited

def _validity_events(events) -> list[dict]:
    # `settings.`, beside the library's approve and retire events: as
    # `retrieval.` it filed as case-family with no case, and the Configuration
    # log showed nothing for it
    return [e for e in events if e["action"] == "settings.retrieval_library_validity_applied"]


def _validity_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "cam.retrieval"
            and "under the document validity master" in r.getMessage()]


def _four_shapes(sessions, settings) -> dict[str, str]:
    """Under a two-year rule in 2026: one stales, one is revived, one is held
    and one withdrawn."""
    return {
        "stale": _seed(sessions, settings, year=2023, status="active", note=None, name="Alpha",
                       slug="alpha")[0],
        "revived": _seed(sessions, settings, year=2025, name="Bravo", slug="bravo")[0],
        "held": _seed(sessions, settings, year=2025, evidence="no_receipt", name="Charlie",
                      slug="charlie")[0],
        "withdrawn": _seed(sessions, settings, year=2025, lines=(LICENSED,), name="Delta",
                           slug="delta")[0],
    }


def test_a_library_list_that_applies_the_rule_logs_one_line_and_writes_one_audit_event(
        svc, monkeypatch, caplog, captured_audit):
    """A library GET can withdraw a report and write a wall (D1). It did so
    with no audit event and no log line, where every other withdrawal says
    so."""
    ids = _four_shapes(main.SessionLocal, main.settings)
    monkeypatch.setattr(resolver, "fetch_validity_rule", _Asked(_row(2)))
    caplog.set_level("INFO", logger="cam.retrieval")
    listed = _listed(svc)
    assert {k: listed[v]["status"] for k, v in ids.items()} == {
        "stale": "stale", "revived": "active", "held": "held", "withdrawn": "withdrawn"}
    events = _validity_events(captured_audit)
    assert len(events) == 1, [e["action"] for e in captured_audit]
    [event] = events
    assert event["entity_type"] == "retrieval_library" and event["case_id"] is None
    assert event["actor"] == "ind-val-reviewer"
    detail = event["detail"]
    # and the editions a revival superseded, none in these four shapes
    assert detail["counts"] == {"stale": 1, "revived": 1, "held": 1, "withdrawn": 1,
                                "superseded": 0}
    assert detail["entry_ids"] == {**{k: [v] for k, v in ids.items()}, "superseded": []}
    assert detail["via"] == "library_list" and detail["rule"]["version"] == 3
    lines = _validity_lines(caplog)
    assert len(lines) == 1, lines
    [line] = lines
    assert "1 marked stale, 1 valid again, 1 held, 1 withdrawn, 0 superseded" in line, line
    # a second list changes nothing, and says nothing
    captured_audit.clear()
    caplog.clear()
    _listed(svc)
    assert _validity_events(captured_audit) == [] and _validity_lines(caplog) == []


def test_a_library_list_with_no_rule_published_audits_nothing_as_before(
        svc, monkeypatch, caplog, captured_audit):
    _seed(main.SessionLocal, main.settings, year=2023, status="active", note=None)
    caplog.set_level("INFO", logger="cam.retrieval")
    listed = _listed(svc)
    assert [e["status"] for e in listed.values()] == ["stale"]
    assert _validity_events(captured_audit) == [] and _validity_lines(caplog) == []


def test_a_lookup_that_applies_the_rule_logs_one_line_and_writes_one_audit_event(h, caplog):
    ids = _four_shapes(h.sessions, h.settings)
    h.collaborators.validity_rule = _Asked(_row(2))
    caplog.set_level("INFO", logger="cam.retrieval")
    lookup = h.industry_lookup(case_id="case-x")
    events = _validity_events(h.audit)
    assert len(events) == 1, [e["action"] for e in h.audit]
    [event] = events
    assert event["entity_type"] == "retrieval_library" and event.get("case_id") is None
    detail = event["detail"]
    assert detail["counts"] == {"stale": 1, "revived": 1, "held": 1, "withdrawn": 1,
                                "superseded": 0}
    assert detail["entry_ids"] == {**{k: [v] for k, v in ids.items()}, "superseded": []}
    assert detail["via"] == "industry_lookup" and detail["lookup_id"] == lookup["id"]
    lines = _validity_lines(caplog)
    assert len(lines) == 1, lines
    [line] = lines
    assert lookup["id"] in line and "1 withdrawn" in line, line


# ---------------------------------------------------------------- one pass sees its own changes

def _conflict_pair(h, *, approved_year: int, conflict_year: int) -> tuple[str, str]:
    """One report's bytes in two industries, both stale: cement's unapproved
    and reading as a licence conflict, steel's APPROVED by a reviewer."""
    a_id, sha = _seed(h.sessions, h.settings, year=conflict_year, lines=(CONFLICT,),
                      industry="cement", evidence="unshown", name="Alpha")
    with h.sessions() as db:
        fname = db.get(LibraryEntry, a_id).filename
    b_id, _ = _seed(h.sessions, h.settings, year=approved_year, industry="steel",
                    evidence="unshown", approved_by="reviewer1", same_as=(sha, fname),
                    name="Bravo")
    _revive(h, _rule(3))
    return _get(h.sessions, a_id).status, _get(h.sessions, b_id).status


@pytest.mark.parametrize("approved_year, conflict_year", [(2025, 2024), (2024, 2025)])
def test_one_revival_pass_sees_the_doubt_it_holds_beside_an_approved_entry(
        h, approved_year, conflict_year):
    """D2: an approved entry whose bytes are held elsewhere on a doubt stays
    stale. The hold this very pass made was unflushed, and invisible to the
    approved entry's check, which put it back to active — and, read in the
    other order, the approved entry was revived before the hold was made."""
    assert _conflict_pair(h, approved_year=approved_year,
                          conflict_year=conflict_year) == ("held", "stale")


def test_one_revival_pass_writes_one_copy_wall_for_one_licensed_copy(h):
    a_id, sha = _seed(h.sessions, h.settings, year=2024, lines=(LICENSED,), industry="cement",
                      name="Alpha")
    with h.sessions() as db:
        fname = db.get(LibraryEntry, a_id).filename
    b_id, _ = _seed(h.sessions, h.settings, year=2025, industry="steel", same_as=(sha, fname),
                    name="Bravo")
    assert sorted(_revive(h, _rule(3))) == sorted([a_id, b_id])
    assert len([w for w in h.rows(PaywallRecord) if w["sha256"] == sha]) == 1


# ---------------------------------------------------------------- a revival hold says so

REVIVAL_HELD = ("Held when a longer document validity rule made it valid again: it has no "
                "approval and no evidence of a free release.")


@pytest.mark.parametrize("kwargs, why", [
    ({"evidence": "no_receipt"}, "filed before free-release evidence was required"),
    ({"evidence": "unshown"}, "filed before free-release evidence was required"),
    ({"evidence": f"e2:{FREE}", "lines": (FREE,)}, "no longer evidence of a free release"),
])
def test_a_revival_hold_says_a_longer_rule_made_it_valid_again(h, kwargs, why):
    """Revival held with the startup sweep's words, so the library tab told
    the reviewer the service had held it when it started, and that no page
    was searched for it then. Its detail is now its own; why it had no
    evidence stays in its note."""
    entry_id, _ = _seed(h.sessions, h.settings, **kwargs)
    _revive(h, _rule(2))
    row = _get(h.sessions, entry_id)
    assert (row.status, row.held_reason) == ("held", "no_free_release")
    assert row.held_detail == REVIVAL_HELD
    assert why in row.note


def test_the_startup_sweeps_own_hold_keeps_its_words(h):
    entry_id, _ = _seed(h.sessions, h.settings, status="active", evidence="no_receipt",
                        note=None)
    with h.sessions() as db:
        assert I.hold_unevidenced(db, now=NOW, settings=h.settings) == [entry_id]
        db.commit()
    detail = _get(h.sessions, entry_id).held_detail
    assert "filed before free-release evidence was required" in detail
    assert detail != REVIVAL_HELD


# ================================================================ a refused download speaks for its bytes
#
# The lookup read the file and knew its sha256, then refused it: too old by the
# published rule's floor, off its topic, out of its scope. What it met for
# those bytes on the way — the page's doubt, the file's own words, a wall —
# died with the row, so the library's entry of the same bytes at its old
# address stayed stale (or active elsewhere), and a longer rule later filed it
# over a doubt the lookup had met (V2-1). Each test below ends HELD or
# WITHDRAWN, and asks the publisher for nothing the lookup did not already ask.

def _bytes_of(h, entry_id: str) -> bytes:
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        return I.read_report(h.settings, row.sha256, row.filename)


def _site(h, *, title: str = "Global Steel Outlook 2024", year: int = 2024):
    """The publisher's robots.txt, root and terms (and its own landing page,
    which these tests do not hand the search)."""
    return h.publisher(FERRUM, title=title, year=year).publish()


def _mirror(h, content: bytes, *, extra: str = SAMPLE, page: str = "/insights/mirror/",
            file: str = "/dl/mirror-2024.pdf", title: str = "Global Steel Outlook 2024") -> str:
    """A new page of the publisher's own, linking the same bytes at a new
    address; by default it carries a doubt ("Request a sample")."""
    from tests.retrieval_harness import html_page
    root = f"https://{FERRUM}"
    h.web.serve(f"{root}{page}", html_page(f"{title} — Ferrum Research",
                                           f"Our {title} is free to download.", extra,
                                           links=[(file, "Download the report (PDF)"),
                                                  ("/legal/terms", "Terms of use")]))
    h.web.serve(f"{root}{file}", content, content_type="application/pdf")
    return f"{root}{page}"


def _rows(lookup: dict, code: str) -> list[str]:
    return [s["url"] for s in lookup["skipped"] if s["reason_code"] == code]


def test_a_doubt_met_on_a_stale_reports_bytes_at_a_new_address_holds_it_and_a_longer_rule_files_nothing(h):
    """V2-1, under the shipped period-end rule: the floor refused the
    download as too old before its page's doubt reached anything, and the
    two-year rule then revived the entry and filed it into case-d."""
    ferrum = _filed_then_stale(h)
    [e] = h.library()
    page = _mirror(h, _bytes_of(h, e["id"]))
    h.industry_results = [page]
    sent = len(h.web.sent)
    c = h.industry_lookup(case_id="case-c", refresh=True)
    # the row is still the floor's: the bytes were read, and refused as too old
    assert _rows(c, "too_old") == [page], c["skipped"]
    [e] = h.library()
    assert (e["status"], (e["held"] or {}).get("reason")) == ("held", "doubt_on_page"), e["note"]
    assert e["held"]["case_id"] == "case-c"
    assert any("is held for an analyst's review from the library" in n for n in c["notes"])
    # nothing was asked for that the lookup did not ask for before
    asked = [str(r.url) for r in h.web.sent[sent:]]
    assert not [u for u in asked if "/files/" in u], asked
    h.collaborators.validity_rule = _Asked(_row(2, version=4))
    h.industry_results = []
    d = h.industry_lookup(case_id="case-d")
    [e] = h.library()
    assert e["status"] == "held" and h.filed_into("case-d") == []
    assert not any("valid again" in n for n in d["notes"]), d["notes"]


def test_a_download_refused_as_too_old_on_a_clean_page_leaves_its_stale_entry_stale(h):
    """The control: no doubt, no wall, nothing of the file's own. Refused as
    too old, the bytes leave their stale entry as it was, and a longer rule
    revives it on its old evidence."""
    ferrum = _filed_then_stale(h)
    [e] = h.library()
    page = _mirror(h, _bytes_of(h, e["id"]), extra="")
    h.industry_results = [page]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    assert _rows(c, "too_old") == [page], c["skipped"]
    assert h.library()[0]["status"] == "stale"
    h.collaborators.validity_rule = _Asked(_row(2, version=4))
    h.industry_results = []
    h.industry_lookup(case_id="case-d")
    assert h.library()[0]["status"] == "active" and len(h.filed_into("case-d")) == 1


def test_a_files_own_sample_wording_met_at_a_new_address_holds_its_stale_entry(h):
    """The file's own words are the bytes' evidence too: an excerpt of a sold
    report, filed by an earlier build on a clean page's E1. Revival reads the
    bytes for a licensed copy only, so refused as too old, the excerpt went
    back into every new case when the rule was lengthened."""
    entry_id, _ = _seed(h.sessions, h.settings, year=2024,
                        lines=("This excerpt covers the first three chapters.",))
    _site(h)
    page = _mirror(h, _bytes_of(h, entry_id), extra="")
    h.collaborators.validity_rule = _Asked(_row(1))
    h.industry_results = [page]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    assert _rows(c, "too_old"), c["skipped"]
    row = _get(h.sessions, entry_id)
    assert (row.status, row.held_reason) == ("held", "sample_of_paid"), row.note
    assert "this excerpt" in row.held_detail.lower()
    h.collaborators.validity_rule = _Asked(_row(2, version=4))
    h.industry_results = []
    h.industry_lookup(case_id="case-d")
    assert _get(h.sessions, entry_id).status == "held" and h.filed_into("case-d") == []


@pytest.mark.parametrize("code", ["off_topic", "out_of_scope"])
def test_a_doubt_met_on_bytes_the_lookup_cannot_use_holds_every_entry_of_them(h, code):
    """Any skip, not the floor's alone: the steel lookup reads a file another
    library entry holds active — a cement report, or a steel report scoped to
    Brazil — behind a page asking for a sample, and refuses it as off its
    topic or out of its scope. The doubt it met for those bytes held nothing,
    and the entry went on being filed into every case it covers."""
    from tests.industry_harness import industry_pdf
    if code == "off_topic":
        title = "Global Cement Outlook 2026"
        content = industry_pdf(title, 2026, subject="cement")
        entry_id, _ = _seed(h.sessions, h.settings, year=2026, status="active", note=None,
                            industry="cement", content=content, title=title)
    else:
        title = "Brazil Steel Outlook 2026"
        content = industry_pdf(title, 2026, country="Brazil")
        entry_id, _ = _seed(h.sessions, h.settings, year=2026, status="active", note=None,
                            content=content, title=title, countries=("BR",))
    _site(h, title=title, year=2026)
    page = _mirror(h, content, file="/dl/mirror-2026.pdf", title=title)
    h.industry_results = [page]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    assert _rows(c, code) == [page], c["skipped"]
    row = _get(h.sessions, entry_id)
    assert (row.status, row.held_reason) == ("held", "doubt_on_page"), row.note


def test_a_doubt_on_a_report_the_library_answers_for_still_reaches_every_entry_of_its_bytes(h):
    """The row ends in the library's own answer — this industry holds a later
    edition, so the report met is superseded — and that answer was given
    before the doubt reached the bytes: cement's active entry of them stayed
    active and filed."""
    cement_id, sha = _seed(h.sessions, h.settings, year=2024, status="active", note=None,
                           industry="cement")
    _seed(h.sessions, h.settings, year=2025, status="active", note=None)
    _site(h)
    page = _mirror(h, _bytes_of(h, cement_id))
    h.industry_results = [page]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    assert _rows(c, "superseded") == [page], c["skipped"]
    row = _get(h.sessions, cement_id)
    assert (row.status, row.held_reason) == ("held", "doubt_on_page"), row.note


def test_a_doubt_met_on_a_second_page_linking_a_download_already_refused_reaches_its_bytes(h):
    """A file is fetched once per lookup: reached again through a doubtful
    page after it was refused as too old, the second page's doubt was kept
    by that address alone, and the stale entry of the same bytes at its old
    address was revived over it."""
    ferrum = _filed_then_stale(h)
    [e] = h.library()
    content = _bytes_of(h, e["id"])
    clean = _mirror(h, content, extra="", page="/insights/mirror/")
    doubtful = _mirror(h, content, page="/insights/mirror-again/")
    h.industry_results = [clean, doubtful]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    assert _rows(c, "too_old") == [clean], c["skipped"]
    assert h.web.count(f"{ferrum.root}/dl/mirror-2024.pdf") == 1
    [e] = h.library()
    assert (e["status"], (e["held"] or {}).get("reason")) == ("held", "doubt_on_page"), e["note"]


def test_a_wall_met_for_a_refused_downloads_address_withdraws_every_entry_of_its_bytes(h):
    """A shop page read after the download, selling the one file at its new
    address and naming no title: a filing's bytes are refused under it, but a
    download already refused as too old was in no pool, so the stale entry of
    the same bytes stayed stale, with nothing recorded against them."""
    from tests.retrieval_harness import html_page
    ferrum = _filed_then_stale(h)
    [e] = h.library()
    page = _mirror(h, _bytes_of(h, e["id"]), extra="")
    shop = f"{ferrum.root}/shop/checkout/"
    h.web.serve(shop, html_page("Checkout — Ferrum Research", "Buy now for $2,400.",
                                links=[("/dl/mirror-2024.pdf", "Your order (PDF)"),
                                       ("/shop/cart?item=gso", "Add to cart"),
                                       ("/legal/terms", "Terms of use")]))
    h.industry_results = [page, shop]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    assert _rows(c, "too_old") and _rows(c, "paywalled") == [shop], c["skipped"]
    [e] = h.library()
    assert e["status"] == "withdrawn", e["note"]
    with h.sessions() as db:
        assert e["sha256"] in I.walled_bytes(db)


def test_a_selling_catalogue_linking_a_refused_downloads_address_holds_its_bytes(h):
    """Rule (c) by the address the bytes were met at: a selling catalogue
    links the new address among two report files. A filing at that address
    is held for it; refused as too old, the download held nothing."""
    from tests.retrieval_harness import html_page
    ferrum = _filed_then_stale(h)
    [e] = h.library()
    page = _mirror(h, _bytes_of(h, e["id"]), extra="")
    catalogue = f"{ferrum.root}/reports/"
    h.web.serve(catalogue, html_page("Research Reports — Ferrum Research",
                                     "Steel Price Forecast 2027 — USD 2,400. Buy now.",
                                     links=[("/dl/mirror-2024.pdf", "Steel outlook"),
                                            ("/files/spf-2027.pdf", "Steel Price Forecast 2027"),
                                            ("/legal/terms", "Terms of use")]))
    h.industry_results = [catalogue, page]
    h.industry_lookup(case_id="case-c", refresh=True)
    [e] = h.library()
    assert (e["status"], (e["held"] or {}).get("reason")) == ("held", "selling_page_links_it"), \
        e["note"]


# ================================================================ the audit names every entry a pass moved

def test_a_revival_that_supersedes_an_active_edition_names_it_in_the_audit_and_the_log(
        svc, monkeypatch, caplog, captured_audit):
    """Revived under a three-year rule, the 2025 edition supersedes the
    active 2024 one, which is then filed into no new case. The event named
    the revived entry alone, and the log line counted nothing for the other."""
    older, _ = _seed(main.SessionLocal, main.settings, year=2024, status="active", note=None)
    newer, _ = _seed(main.SessionLocal, main.settings, year=2025)          # stale
    monkeypatch.setattr(resolver, "fetch_validity_rule", _Asked(_row(3)))
    caplog.set_level("INFO", logger="cam.retrieval")
    listed = _listed(svc)
    assert (listed[older]["status"], listed[newer]["status"]) == ("superseded", "active")
    [event] = _validity_events(captured_audit)
    detail = event["detail"]
    assert detail["entry_ids"]["superseded"] == [older], detail["entry_ids"]
    assert detail["entry_ids"]["revived"] == [newer]
    assert detail["counts"] == {"stale": 0, "revived": 1, "held": 0, "withdrawn": 0,
                                "superseded": 1}
    [line] = _validity_lines(caplog)
    assert line.endswith("0 marked stale, 1 valid again, 0 held, 0 withdrawn, 1 superseded"), line


def test_a_lookups_revival_that_supersedes_an_active_edition_names_it_in_the_audit(h):
    older, _ = _seed(h.sessions, h.settings, year=2024, status="active", note=None)
    newer, _ = _seed(h.sessions, h.settings, year=2025)
    h.collaborators.validity_rule = _Asked(_row(3))
    h.industry_lookup(case_id="case-x")
    [event] = _validity_events(h.audit)
    assert event["detail"]["entry_ids"]["superseded"] == [older]
    assert event["detail"]["counts"]["superseded"] == 1
    assert _get(h.sessions, older).status == "superseded"
    assert _get(h.sessions, newer).status == "active"


# ================================================================ with no rule, approve applies the setting

def test_with_no_rule_approval_leaves_a_report_the_setting_expired_stale(svc, captured_audit):
    """No rule published, the setting (two years) decides, as `mark_stale`
    decides on every list: a held 2023 report approved straight to active
    was promised to the case, and the next list staled it. Left stale, with
    the approval kept, as the rule's own expiry leaves it."""
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2023, status="held",
                        evidence="unshown", held_reason="doubt_on_page", note="held")
    r = _approve(svc, entry_id)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "stale" and out["approved_by"] == "ind-val-reviewer"
    assert "approved: Checked the publisher's page" in out["note"]
    assert "then its period (2023) is older than 2 years (retrieval_industry_max_age_years)" \
        in out["note"], out["note"]
    [event] = [e for e in captured_audit
               if e["action"] == "settings.retrieval_library_entry_approved"]
    assert event["detail"]["status"] == "stale"
    assert _listed(svc)[entry_id]["status"] == "stale"


def test_with_no_rule_approval_files_a_report_the_setting_keeps_valid(svc):
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="held",
                        evidence="unshown", held_reason="doubt_on_page", note="held")
    r = _approve(svc, entry_id)
    assert r.status_code == 200 and r.json()["status"] == "active", r.text


# ================================================================ a rule row nobody can read is an outage

MALFORMED = [{"unit": "weeks"}, {"valid_for": "1"}, {"measured_from": "issued"},
             {"valid_for": 0, "unit": "months"}, {"valid_for": True}]


@pytest.mark.parametrize("bad", MALFORMED)
def test_a_lookup_reads_a_published_rule_it_cannot_parse_as_an_outage(h, caplog, bad):
    """`V.Rule.from_payload` answers None for a row it cannot parse, which the
    lookup read as "no rule": the setting then staled and filed by its own
    arithmetic, on a guess, and the notes said nothing. Read as the outage it
    is: nothing is marked, the setting's limit is applied in memory, and the
    note says so."""
    old_id, _ = _seed(h.sessions, h.settings, year=2023, status="active", note=None,
                      name="Alpha", slug="alpha")
    new_id, new_sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None,
                            name="Bravo", slug="bravo")
    h.collaborators.validity_rule = _Asked({**_row(1), **bad})
    caplog.set_level("WARNING", logger="cam.retrieval")
    lookup = h.industry_lookup(case_id="case-x")
    assert any(n.startswith("the document validity master could not be read") and
               "applied instead" in n for n in lookup["notes"]), lookup["notes"]
    statuses = {e["id"]: e["status"] for e in h.library()}
    assert statuses == {old_id: "active", new_id: "active"}
    assert [d["sha256"] for d in h.filed_into("case-x")] == [new_sha]
    said = [r.getMessage() for r in caplog.records if "cannot be parsed" in r.getMessage()]
    assert len(said) == 1 and "industry_report v3" in said[0], said


@pytest.mark.parametrize("bad", MALFORMED[:2])
def test_the_library_list_reads_a_published_rule_it_cannot_parse_as_an_outage(svc, monkeypatch,
                                                                              bad):
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2023, status="active", note=None)
    monkeypatch.setattr(resolver, "fetch_validity_rule", _Asked({**_row(1), **bad}))
    assert _listed(svc)[entry_id]["status"] == "active"


@pytest.mark.parametrize("bad", MALFORMED[:2])
def test_approval_is_refused_while_the_published_rule_cannot_be_parsed(svc, monkeypatch, bad):
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="held",
                        evidence="unshown", held_reason="no_free_release", note="held")
    monkeypatch.setattr(resolver, "fetch_validity_rule", _Asked({**_row(1), **bad}))
    r = _approve(svc, entry_id)
    assert r.status_code == 503, r.text
    with main.SessionLocal() as db:
        assert db.get(LibraryEntry, entry_id).status == "held"


# ================================================================ the event lands on the Configuration log

def test_the_validity_event_is_on_the_business_admins_configuration_log(svc, monkeypatch,
                                                                       captured_audit):
    """The library's own approve and retire events are `settings.*`; the
    validity master's withdrawal of a report was `retrieval.*`, which files
    it as case-family with no case, so the business admin's Configuration
    changes page offered the action and showed nothing for it."""
    import cam.services.audit.main as audit_main
    from tests.conftest import make_service_headers
    _seed(main.SessionLocal, main.settings, year=2025, lines=(LICENSED,))
    monkeypatch.setattr(resolver, "fetch_validity_rule", _Asked(_row(2)))
    _listed(svc)
    [event] = [e for e in captured_audit if "library_validity_applied" in e["action"]]
    admin = make_user_headers("ind-val-admin", ["business_admin"])
    with TestClient(audit_main.app) as c:
        r = c.post("/api/audit/events", headers=make_service_headers("retrieval"), json={
            "action": event["action"], "entity_type": event["entity_type"],
            "entity_id": event["entity_id"], "case_id": event["case_id"],
            "detail": event["detail"]})
        assert r.status_code == 201, r.text

        def actions(scope: str) -> set[str]:
            got = c.get(f"/api/audit/events?scope={scope}&limit=500", headers=admin)
            assert got.status_code == 200, got.text
            return {e["action"] for e in got.json()["events"]}
        configuration, case_family = actions("configuration"), actions("case")
    assert "settings.retrieval_library_validity_applied" in configuration, configuration
    assert event["action"] not in case_family


# ================================================================ bytes refused as sold are refused for good
#
# A lookup that downloads a file and refuses it under a wall an EARLIER lookup
# met records the bytes on that wall's record, and the file route then serves
# them to no one. The library's entries of the same bytes were left as they
# stood — the withdrawal read only this lookup's own walls — so an active
# entry of a sold file went on being filed into every new case, past the very
# refusal, and once the wall's record ran out a reviewer could approve a held
# one straight to active. Bytes a wall refused are refused for good:
# withdrawn wherever the library holds them, never filed, never approved.

SHOP = f"https://{FERRUM}/shop/premium-pack/"
SOLD = f"https://{FERRUM}/dl/premium-pack.pdf"
REDIRECT = f"https://{FERRUM}/dl/get/7.pdf"
CEMENT = {"industry_code": "cement", "industry_name": "Cement", "sector_code": "construction",
          "sector_name": "Construction Materials"}


def _shop_selling_another_title(h) -> None:
    """A selling page of the publisher's own that sells ONE file by its
    address, under a title that is not the library entry's: met, it covers
    no entry by its title or its address."""
    from tests.retrieval_harness import html_page
    h.web.serve(SHOP, html_page("Premium Data Pack — Ferrum Research",
                                "Buy this report now for $2,400. Single-user licence.",
                                links=[(SOLD, "Download after purchase"),
                                       ("/legal/terms", "Terms of use")]))


def _redirect_onto_the_sold_file(h, content: bytes) -> str:
    """A clean page of the publisher's own whose download redirects onto the
    file the shop sells, which holds `content`."""
    from tests.retrieval_harness import html_page
    page = f"https://{FERRUM}/insights/free-download/"
    h.web.serve(page, html_page("Global Steel Outlook 2025 — Ferrum Research",
                                "Our Global Steel Outlook 2025 is free to download.",
                                links=[(REDIRECT, "Download the report (PDF)"),
                                       ("/legal/terms", "Terms of use")]))
    h.web.serve(REDIRECT, b"", status=302, headers={"location": SOLD})
    h.web.serve(SOLD, content, content_type="application/pdf")
    return page


def _lapsed_refusal(sessions, sha: str) -> None:
    """A page wall an earlier lookup met that refused `sha`, its record's time
    run out long ago: `walled_bytes` still reads the bytes."""
    from datetime import timedelta
    with sessions() as db:
        db.add(PaywallRecord(site_key=FERRUM, url=SHOP, quote="Buy this report now",
                             urls=[SHOP], stems=[], sold=[SOLD], files=[], sha256=None,
                             refused_sha256=[sha], lookup_id="lookup-earlier",
                             met_at=NOW - timedelta(days=500), until=NOW - timedelta(days=135)))
        db.commit()


def _lookup_event(h, lookup: dict) -> dict:
    [event] = [e for e in h.audit if e["action"] == "retrieval.industry_lookup"
               and e["entity_id"] == lookup["id"]]
    return event["detail"]


@pytest.mark.parametrize("twin, met_by", [
    (None, STEEL), ("active", STEEL), ("held", STEEL), ("stale", STEEL), ("superseded", STEEL),
    # the wall is the publisher's, whatever industry's lookup met it
    ("active", CEMENT)])
def test_bytes_refused_under_an_earlier_lookups_wall_withdraw_every_entry_of_them(h, twin,
                                                                                   met_by):
    _filed(h, year=2025)
    [e] = h.library()
    with h.sessions() as db:
        fname = db.get(LibraryEntry, e["id"]).filename
    if twin is not None:
        _seed(h.sessions, h.settings, year=2025, industry="cement", same_as=(e["sha256"], fname),
              status=twin, held_reason="no_free_release" if twin == "held" else None,
              note=None if twin == "active" else "x", name="Gulf")
    _shop_selling_another_title(h)
    h.industry_results = [SHOP]
    w = h.industry_lookup(case_id="case-w", refresh=True, industry=met_by)
    assert all(r["status"] == (twin if r["industry_code"] == "cement" else "active")
               for r in h.library()), "the shop sells another title"
    page = _redirect_onto_the_sold_file(h, _bytes_of(h, e["id"]))
    h.industry_results = [page]
    x = h.industry_lookup(case_id="case-x", refresh=True)
    assert [s["reason_code"] for s in x["skipped"]] == ["paywalled"], x["skipped"]
    entries = h.library()
    assert {r["status"] for r in entries} == {"withdrawn"}, [(r["status"], r["note"])
                                                              for r in entries]
    [steel] = [r for r in entries if r["industry_code"] == "steel"]
    assert steel["note"].startswith(f"withdrawn on 2026-10-27 by industry lookup {x['id']}: ")
    assert f"{SHOP} is a paywall" in steel["note"] and w["id"] in steel["note"]
    assert {d["entry_id"] for d in _lookup_event(h, x)["withdrawn"]} == {r["id"] for r in entries}
    with h.sessions() as db:
        walled = I.walled_bytes(db)
        rows = db.query(LibraryEntry).all()
        assert e["sha256"] in walled
        assert not any(I.has_file(h.settings, row, walled) for row in rows)
    h.industry_results = []
    h.industry_lookup(case_id="case-y")
    assert h.filed_into("case-y") == []


def test_the_same_bytes_under_a_wall_this_lookup_met_first_are_withdrawn_as_before(h):
    """The control: the shop and the redirect read by ONE lookup; its own wall
    withdraws the entry, as it always did."""
    _filed(h, year=2025)
    [e] = h.library()
    _shop_selling_another_title(h)
    page = _redirect_onto_the_sold_file(h, _bytes_of(h, e["id"]))
    h.industry_results = [SHOP, page]
    h.industry_lookup(case_id="case-x", refresh=True)
    assert h.library()[0]["status"] == "withdrawn"
    h.industry_results = []
    h.industry_lookup(case_id="case-y")
    assert h.filed_into("case-y") == []


def test_a_lookup_files_no_entry_of_bytes_a_wall_refused_once_its_record_runs_out(h):
    """Revival read `walled_bytes` whatever the record's age; the lookup's
    own filing read only what this lookup refused, so the file route answered
    410 for bytes the lookup went on filing."""
    entry_id, sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None)
    _lapsed_refusal(h.sessions, sha)
    h.industry_results = []
    c = h.industry_lookup(case_id="case-y")
    assert h.filed_into("case-y") == [] and c["filed"] == []
    assert any("was not filed from the library" in n and "paywall" in n
               for n in c["notes"]), c["notes"]


def test_a_report_found_with_bytes_a_wall_refused_once_its_record_runs_out_is_refused(h):
    """Found again on a clean page once the wall's record had run out, the
    same sold bytes were filed on that page's E1 — and the file route refused
    to serve the entry it made."""
    from tests.industry_harness import industry_pdf
    _site(h, title="Global Steel Outlook 2025", year=2025)
    content = industry_pdf("Global Steel Outlook 2025", 2025)
    _lapsed_refusal(h.sessions, hashlib.sha256(content).hexdigest())
    page = _mirror(h, content, extra="", file="/dl/gso-2025.pdf",
                   title="Global Steel Outlook 2025")
    h.industry_results = [page]
    c = h.industry_lookup(case_id="case-z")
    assert [s["reason_code"] for s in c["skipped"]] == ["paywalled"], c["skipped"]
    assert h.filed_into("case-z") == [] and h.library() == []


def test_a_lapsed_wall_that_refused_no_bytes_still_lets_its_addresses_go(h):
    """The control: only BYTES a wall refused are refused for good. A page
    wall whose record has run out covers its addresses no longer, as before,
    so the report it once covered by its address alone is filed again."""
    from datetime import timedelta
    entry_id, sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None)
    url = _get(h.sessions, entry_id).source_url
    with h.sessions() as db:
        db.add(PaywallRecord(site_key=FERRUM, url=SHOP, quote="Buy now", urls=[url], stems=[],
                             sold=[], files=[], sha256=None, refused_sha256=[],
                             lookup_id="lookup-earlier", met_at=NOW - timedelta(days=500),
                             until=NOW - timedelta(days=135)))
        db.commit()
    h.industry_results = []
    h.industry_lookup(case_id="case-y")
    assert len(h.filed_into("case-y")) == 1


def _lapsed_copy_wall(sessions, sha: str) -> None:
    """A licensed copy's wall, its record's time run out: its own bytes in the
    `sha256` column alone, as a record written before round 5 kept them."""
    from datetime import timedelta
    with sessions() as db:
        db.add(PaywallRecord(site_key=FERRUM, url=f"https://{FERRUM}/files/copy.pdf",
                             quote="Licensed to: Gulf Commercial Bank PJSC",
                             urls=[f"https://{FERRUM}/files/copy.pdf"], stems=[], sold=[],
                             files=[], sha256=sha, refused_sha256=[], lookup_id="lookup-earlier",
                             met_at=NOW - timedelta(days=500), until=NOW - timedelta(days=135)))
        db.commit()


@pytest.mark.parametrize("record, where", [
    (_lapsed_refusal, SHOP), (_lapsed_copy_wall, f"https://{FERRUM}/files/copy.pdf")])
def test_approval_is_refused_for_bytes_a_wall_refused_whatever_its_records_age(svc, record,
                                                                               where):
    """Approve read only walls whose record had not run out, and revival read
    the bytes whatever the age: approved straight to active, the held entry
    of a sold file was listed active while the file route refused it. No
    live wall covers them, so the 409 names the wall that refused them."""
    entry_id, sha = _seed(main.SessionLocal, main.settings, year=2025, status="held",
                          evidence="unshown", held_reason="no_free_release", note="held")
    record(main.SessionLocal, sha)
    r = _approve(svc, entry_id)
    assert r.status_code == 409, r.text
    said = r.json()["error"]["message"]
    assert said.startswith(f"these bytes were refused as a paid report under {where} on "), said
    assert said.endswith("so it is not approved as a free release"), said
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.approved_by) == ("held", None)
    assert svc.get(f"/api/retrieval/library/{entry_id}/file", headers=REVIEWER).status_code == 410


def test_approval_of_bytes_no_wall_records_is_unchanged_by_a_lapsed_wall_elsewhere(svc):
    """The control: a lapsed wall that refused OTHER bytes refuses nothing."""
    entry_id, _sha = _seed(main.SessionLocal, main.settings, year=2025, status="held",
                           evidence="unshown", held_reason="no_free_release", note="held")
    _lapsed_refusal(main.SessionLocal, "f" * 64)
    r = _approve(svc, entry_id)
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    assert r.json()["has_file"] is True


def test_a_stale_entry_whose_bytes_are_refused_under_an_earlier_wall_is_withdrawn_for_good(h):
    """The stale entry of the bytes refused under an earlier lookup's wall is
    withdrawn with the rest, as a wall this lookup met withdraws a stale one
    (V-2): a longer rule revives nothing, and nothing is filed."""
    _filed(h, year=2025)
    [e] = h.library()
    h.collaborators.validity_rule = _Asked(_row(1, unit="months", version=7))
    h.industry_lookup(case_id="case-b")
    assert h.library()[0]["status"] == "stale"
    _shop_selling_another_title(h)
    h.industry_results = [SHOP]
    h.industry_lookup(case_id="case-w", refresh=True)
    assert h.library()[0]["status"] == "stale"
    page = _redirect_onto_the_sold_file(h, _bytes_of(h, e["id"]))
    h.industry_results = [page]
    x = h.industry_lookup(case_id="case-x", refresh=True)
    [e] = h.library()
    assert e["status"] == "withdrawn", e["note"]
    assert [d["entry_id"] for d in _lookup_event(h, x)["withdrawn"]] == [e["id"]]
    h.collaborators.validity_rule = _Asked(_row(3, version=8))
    h.industry_results = []
    h.industry_lookup(case_id="case-y")
    assert h.library()[0]["status"] == "withdrawn" and h.filed_into("case-y") == []


# ================================================================ every entry a lookup moves is in its event
#
# A lookup that moved a library entry to held, superseded it by a later
# edition, or (with no rule published) marked it stale said so only in its
# notes: its `retrieval.industry_lookup` event listed the reports it held as
# new entries, the walls' withdrawals and nothing else, so an auditor asking
# why an approved-looking report left every new case found no event naming
# it.

def test_a_lookup_names_a_stale_entry_it_moved_to_held_in_its_audit_event(h):
    """The doubt met on a refused download's page holds the stale entry of
    the same bytes (`_hold_unfiled`): named in no event, before."""
    _filed_then_stale(h)
    [e] = h.library()
    page = _mirror(h, _bytes_of(h, e["id"]))
    h.industry_results = [page]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    [e] = h.library()
    assert e["status"] == "held"
    detail = _lookup_event(h, c)
    assert detail["library_held"] == [{"id": e["id"], "reason": "doubt_on_page"}]
    # `held` keeps its meaning: the reports this lookup held as its own rows
    assert detail["held"] == [] and c["held"] == []


def test_a_lookup_names_an_active_entry_it_moved_to_held_in_its_audit_event(h):
    """The page in front of an active entry's address now offers a sample
    (`_hold_doubted`), and another industry's active entry of the same bytes
    is held with it."""
    ferrum = _filed(h, year=2025)
    [e] = h.library()
    with h.sessions() as db:
        fname = db.get(LibraryEntry, e["id"]).filename
    other, _ = _seed(h.sessions, h.settings, year=2025, industry="cement", status="active",
                     same_as=(e["sha256"], fname), note=None, name="Gulf")
    ferrum.publish(landing_extra=SAMPLE)
    h.industry_results = [ferrum.landing]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    assert {r["id"]: r["status"] for r in h.library()} == {e["id"]: "held", other: "held"}
    held = _lookup_event(h, c)["library_held"]
    assert sorted(held, key=lambda d: d["id"]) == sorted(
        [{"id": e["id"], "reason": "doubt_on_page"}, {"id": other, "reason": "doubt_on_page"}],
        key=lambda d: d["id"])


def test_a_lookup_names_the_active_entry_a_report_it_held_moved_with_it(h):
    """The same bytes downloaded at a new address behind "Request a sample"
    (`_hold`): the active entry is moved to held with them. `held` names it as
    the lookup's own row, as before, and `library_held` as an entry moved."""
    _filed(h, year=2025)
    [e] = h.library()
    page = _mirror(h, _bytes_of(h, e["id"]), file="/dl/mirror-2025.pdf",
                   title="Global Steel Outlook 2025")
    h.industry_results = [page]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    assert h.library()[0]["status"] == "held"
    detail = _lookup_event(h, c)
    assert detail["library_held"] == [{"id": e["id"], "reason": "doubt_on_page"}]
    assert detail["held"] == [e["id"]] == c["held"]


def test_a_lookup_names_an_entry_it_held_for_another_industrys_doubt(h):
    """Planned from the library, the active entry whose bytes another
    industry holds on a doubt is moved to held (`_doubted_elsewhere`, P-O4)."""
    entry_id, sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None)
    with h.sessions() as db:
        fname = db.get(LibraryEntry, entry_id).filename
    _seed(h.sessions, h.settings, year=2025, industry="cement", same_as=(sha, fname),
          status="held", held_reason="doubt_on_page", note="x", name="Gulf")
    h.industry_results = []
    c = h.industry_lookup(case_id="case-c")
    assert _get(h.sessions, entry_id).status == "held"
    assert _lookup_event(h, c)["library_held"] == [{"id": entry_id, "reason": "doubt_on_page"}]


def test_a_lookup_names_the_edition_its_filing_superseded_in_its_audit_event(h):
    _filed(h, year=2025)
    [older] = h.library()
    newer = h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026,
                        slug="gso-2026").publish()
    h.industry_results = [newer.landing]
    c = h.industry_lookup(case_id="case-c", refresh=True)
    assert h.library(id=older["id"])[0]["status"] == "superseded"
    detail = _lookup_event(h, c)
    assert detail["library_superseded"] == [older["id"]]
    assert detail["library_held"] == [] and detail["library_stale"] == []


def test_a_lookup_names_the_entries_the_age_setting_staled_in_its_audit_event(h, monkeypatch):
    """With no rule published there is no validity event, and the setting's
    stale mark was named nowhere but the lookup's notes."""
    _filed(h, year=2024)
    [e] = h.library()
    monkeypatch.setattr(h.settings, "retrieval_industry_max_age_years", 1)
    h.industry_results = []
    c = h.industry_lookup(case_id="case-c")
    assert h.library()[0]["status"] == "stale"
    assert _lookup_event(h, c)["library_stale"] == [e["id"]]
    assert not [ev for ev in h.audit if "library_validity_applied" in ev["action"]]


def test_a_lookup_under_a_rule_names_its_stale_marks_in_the_validity_event_alone(h):
    """The control: under a published rule the validity event names what the
    rule staled, and the lookup's own event does not say it twice."""
    _filed(h, year=2024)
    [e] = h.library()
    h.collaborators.validity_rule = _Asked(_row(1))
    h.industry_results = []
    c = h.industry_lookup(case_id="case-c")
    [event] = [ev for ev in h.audit if ev["action"] == "settings.retrieval_library_validity_applied"]
    assert event["detail"]["entry_ids"]["stale"] == [e["id"]]
    assert _lookup_event(h, c).get("library_stale", []) == []


# ================================================================ a published read that is no list is the outage
#
# The document service reads a 200 whose body is not a list of rows as the
# master's outage (X5). The retrieval service's resolver read the same body
# as "no rule published" (`rows or []`): the age setting then staled the list,
# approved a held report straight to active and filed from the library where
# the bank's published rule said otherwise, and no note said the master was
# not read — while the same case's documents said "validity could not be
# checked". Each ends here as a row that cannot be parsed ends: 503 at
# approve, and the master-not-read path in the list and the lookup.

_NO_LIST = {"a_dict": lambda: {"items": [_row(1)]}, "null": lambda: None,
            "a_string": lambda: V.INDUSTRY_REPORT}


def _published_body(monkeypatch, body) -> None:
    """The resolver's own read, against a gateway that answers 200 with
    `body` (no network)."""
    monkeypatch.setattr(resolver, "_get", lambda path, what, timeout=30.0: body)
    monkeypatch.setattr(resolver, "fetch_validity_rule", REAL_FETCH)


@pytest.mark.parametrize("shape", sorted(_NO_LIST))
def test_a_published_read_that_is_no_list_is_the_masters_outage_never_no_rule(monkeypatch, caplog,
                                                                              shape):
    from cam.services.document import main as doc_main
    assert doc_main._published_rules(_NO_LIST[shape]()) is None   # the document service's outage
    _published_body(monkeypatch, _NO_LIST[shape]())
    caplog.set_level("WARNING", logger="cam.retrieval")
    with pytest.raises(ValueError, match="not a list"):
        resolver.fetch_validity_rule(V.INDUSTRY_REPORT)
    with pytest.raises(ValueError):
        I.read_validity_rule(resolver.fetch_validity_rule)
    said = [r.getMessage() for r in caplog.records
            if r.name == "cam.retrieval" and "not a list of rows" in r.getMessage()]
    assert len(said) == 2 and "read as one that could not be read" in said[0], said


@pytest.mark.parametrize("shape", sorted(_NO_LIST))
def test_a_published_read_that_is_no_list_lists_the_library_with_nothing_marked(svc, monkeypatch,
                                                                                caplog, shape):
    """Read as "no rule", the two-year setting staled the 2023 report on a
    guess, as the outage path never does."""
    old_id, _ = _seed(main.SessionLocal, main.settings, year=2023, status="active", note=None,
                      name="Alpha", slug="alpha")
    new_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="active", note=None,
                      name="Bravo", slug="bravo")
    _published_body(monkeypatch, _NO_LIST[shape]())
    caplog.set_level("WARNING", logger="cam.retrieval")
    listed = _listed(svc)
    assert (listed[old_id]["status"], listed[new_id]["status"]) == ("active", "active")
    assert (listed[old_id]["note"], listed[new_id]["note"]) == (None, None)
    assert any("the document validity master could not be read; the industry library is listed"
               in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("shape", sorted(_NO_LIST))
def test_approval_is_refused_while_the_published_read_is_no_list(svc, monkeypatch, shape):
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="held",
                        evidence="unshown", held_reason="no_free_release", note="held")
    _published_body(monkeypatch, _NO_LIST[shape]())
    r = _approve(svc, entry_id)
    assert r.status_code == 503, r.text
    assert "document validity master could not be read" in r.json()["error"]["message"]
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.approved_by) == ("held", None)


@pytest.mark.parametrize("shape", sorted(_NO_LIST))
def test_a_lookup_reads_a_published_read_that_is_no_list_as_the_outage(h, monkeypatch, shape):
    """As a row that cannot be parsed is read: nothing marked, the setting's
    limit applied in memory to what is filed, and the note says so."""
    old_id, _ = _seed(h.sessions, h.settings, year=2023, status="active", note=None,
                      name="Alpha", slug="alpha")
    new_id, new_sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None,
                            name="Bravo", slug="bravo")
    monkeypatch.setattr(resolver, "_get", lambda path, what, timeout=30.0: _NO_LIST[shape]())
    h.collaborators.validity_rule = REAL_FETCH
    lookup = h.industry_lookup(case_id="case-x")
    assert any(n.startswith("the document validity master could not be read") and
               "applied instead" in n for n in lookup["notes"]), lookup["notes"]
    assert {e["id"]: e["status"] for e in h.library()} == {old_id: "active", new_id: "active"}
    assert [d["sha256"] for d in h.filed_into("case-x")] == [new_sha]


def test_the_same_rule_in_a_list_is_read_as_the_rule_through_the_resolver(svc, monkeypatch):
    """The control: the list body the master serves is the rule, and stales
    the 2024 report the one-year rule expired."""
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="active", note=None)
    _published_body(monkeypatch, [_row(1)])
    assert _listed(svc)[entry_id]["status"] == "stale"
    assert I.read_validity_rule(resolver.fetch_validity_rule).valid_for == 1


# ================================================================ an entry of refused bytes is counted nowhere
#
# `_file_plan` files no entry whose bytes a stored wall records (round 10,
# X1), but the lookup still counted such an ACTIVE entry toward the
# industry's minimum, so with the minimum met it searched for nothing; and on
# a refresh it was still the "later edition" a free older edition found was
# skipped for. Every case of the industry then got neither report until a
# lookup happened to download those bytes again. The entry's status is left
# as it is (the startup sweep is unchanged), and the lookup's note names it.

def _live_refusal(sessions, sha: str) -> None:
    _wall(sessions, refused=sha)


@pytest.mark.parametrize("record", [_lapsed_refusal, _live_refusal], ids=["lapsed", "live"])
def test_an_active_entry_of_bytes_a_wall_refused_is_not_counted_so_the_lookup_searches(
        h, monkeypatch, record):
    monkeypatch.setattr(h.settings, "retrieval_industry_min_reports", 1)
    entry_id, sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None,
                          name="Gulf", slug="gulf")
    record(h.sessions, sha)
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026).publish()
    h.industry_results = [ferrum.landing]           # a free report the search finds
    c = h.industry_lookup(case_id="case-y")
    assert h.calls["industry_search"] == 1, c["notes"]
    [filed] = h.filed_into("case-y")
    assert filed["sha256"] != sha
    [said] = [n for n in c["notes"] if "'Gulf Steel Outlook 2025'" in n]
    assert said.startswith("'Gulf Steel Outlook 2025' was not filed from the library, is not "
                           "counted among the active reports it holds for Steel"), said
    assert said.endswith("and bytes refused as sold are refused for good"), said
    assert not any("active report(s)" in n and "nothing was searched" in n for n in c["notes"])
    # its status is left as it is, and the startup sweep leaves it so
    assert _get(h.sessions, entry_id).status == "active"
    with h.sessions() as db:
        I.hold_unevidenced(db, now=NOW, settings=h.settings)
        db.commit()
    assert _get(h.sessions, entry_id).status == "active"


def test_an_active_entry_of_bytes_no_wall_records_is_counted_and_filed_as_before(h, monkeypatch):
    """The control: the same entry with no wall record meets the minimum, so
    nothing is searched, and it is filed from the library."""
    monkeypatch.setattr(h.settings, "retrieval_industry_min_reports", 1)
    entry_id, sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None,
                          name="Gulf", slug="gulf")
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-y")
    assert h.calls["industry_search"] == 0
    assert [d["sha256"] for d in h.filed_into("case-y")] == [sha]


@pytest.mark.parametrize("record", [_lapsed_refusal, _live_refusal], ids=["lapsed", "live"])
def test_a_newer_edition_of_bytes_a_wall_refused_is_no_later_edition_on_a_refresh(h, record):
    entry_id, sha = _seed(h.sessions, h.settings, year=2026, status="active", note=None,
                          title="Global Steel Outlook 2026")
    record(h.sessions, sha)
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025).publish()
    h.industry_results = [ferrum.landing]
    c = h.industry_lookup(case_id="case-z", refresh=True)
    assert "superseded" not in [s["reason_code"] for s in c["skipped"]], c["skipped"]
    [filed] = h.filed_into("case-z")
    assert filed["sha256"] != sha
    assert _get(h.sessions, entry_id).status == "active"
    assert any(n.startswith("'Global Steel Outlook 2026' was not filed from the library") and
               "is no later edition of any report this lookup finds" in n
               for n in c["notes"]), c["notes"]


def test_a_newer_active_edition_no_wall_records_still_supersedes_the_older_one_found(h):
    """The control: with no wall record, the 2026 edition is the later one,
    the 2025 edition found is skipped as superseded, and the case is filed
    the 2026 edition from the library."""
    entry_id, sha = _seed(h.sessions, h.settings, year=2026, status="active", note=None,
                          title="Global Steel Outlook 2026")
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025).publish()
    h.industry_results = [ferrum.landing]
    c = h.industry_lookup(case_id="case-z", refresh=True)
    assert [s["reason_code"] for s in c["skipped"]] == ["superseded"], c["skipped"]
    assert [d["sha256"] for d in h.filed_into("case-z")] == [sha]


# ================================================================ a refused-bytes entry says why it is a dead end
#
# Held with bytes a stored wall records, an entry is permanent (X1): it can
# be neither opened nor approved. The library row said "The library holds no
# file for it" — the bytes are there, refused as a paid report — and offered
# Approve, whose 409 said "a paywall now covers this report" for a record
# whose time had run out; the file route said "Withdrawn" of an entry that
# is held. Each now says what happened.

def _refused_three(sessions, settings) -> dict[str, str]:
    held_id, held_sha = _seed(sessions, settings, year=2025, status="held", evidence="unshown",
                              held_reason="no_free_release", note="held", name="Alpha",
                              slug="alpha")
    _lapsed_refusal(sessions, held_sha)
    active_id, active_sha = _seed(sessions, settings, year=2025, status="active", note=None,
                                  name="Bravo", slug="bravo")
    _live_refusal(sessions, active_sha)
    clean_id, _ = _seed(sessions, settings, year=2025, status="held", evidence="unshown",
                        held_reason="no_free_release", note="held", name="Charlie",
                        slug="charlie")
    return {"held": held_id, "active": active_id, "clean": clean_id}


def test_a_library_entry_says_whether_a_wall_refused_its_bytes(svc):
    """`bytes_refused`: the set every route reads (`walled_bytes`), whatever
    the record's time and the entry's status."""
    ids = _refused_three(main.SessionLocal, main.settings)
    listed = _listed(svc)
    assert {k: listed[v]["bytes_refused"] for k, v in ids.items()} == \
        {"held": True, "active": True, "clean": False}
    assert {k: listed[v]["has_file"] for k, v in ids.items()} == \
        {"held": False, "active": False, "clean": True}
    approved = _approve(svc, ids["clean"])
    assert approved.status_code == 200 and approved.json()["bytes_refused"] is False
    retired = svc.post(f"/api/retrieval/library/{ids['active']}/retire", headers=REVIEWER,
                       json={"note": "a paid report"})
    assert retired.status_code == 200 and retired.json()["bytes_refused"] is True


@pytest.mark.parametrize("record, under, quote", [
    (_lapsed_refusal, SHOP, "Buy this report now"),
    (_lapsed_copy_wall, f"https://{FERRUM}/files/copy.pdf",
     "Licensed to: Gulf Commercial Bank PJSC")])
def test_approving_bytes_only_a_lapsed_record_holds_says_they_were_refused_under_that_wall(
        svc, record, under, quote):
    """No live wall covers them: the 409 names the wall that refused them, and
    when, rather than a paywall that "now" covers a report its record no
    longer covers by address."""
    entry_id, sha = _seed(main.SessionLocal, main.settings, year=2025, status="held",
                          evidence="unshown", held_reason="no_free_release", note="held")
    record(main.SessionLocal, sha)
    r = _approve(svc, entry_id)
    assert r.status_code == 409, r.text
    said = r.json()["error"]["message"]
    assert said == (f"these bytes were refused as a paid report under {under} on 2025-06-14: "
                    f"'{quote}', and bytes refused as sold are refused for good, so it is not "
                    "approved as a free release"), said
    assert "now covers" not in said
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.approved_by) == ("held", None)


def test_approving_bytes_a_live_wall_refused_still_says_a_paywall_now_covers_it(svc):
    """The control: the live-wall 409 is unchanged."""
    entry_id, sha = _seed(main.SessionLocal, main.settings, year=2025, status="held",
                          evidence="unshown", held_reason="no_free_release", note="held")
    _live_refusal(main.SessionLocal, sha)
    r = _approve(svc, entry_id)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == (
        f"a paywall now covers this report: https://{FERRUM}/shop/gso/ is a paywall "
        "('Buy now'), so it is not approved as a free release")


def test_the_file_route_says_a_held_entry_of_refused_bytes_was_refused_not_withdrawn(svc):
    ids = _refused_three(main.SessionLocal, main.settings)
    r = svc.get(f"/api/retrieval/library/{ids['held']}/file", headers=REVIEWER)
    assert r.status_code == 410, r.text
    assert r.json()["error"]["message"] == \
        "Refused as a paid report; the library does not serve it."


def test_the_file_route_still_says_withdrawn_of_a_withdrawn_entry(svc):
    """The control: a withdrawn entry of the same refused bytes keeps its
    word."""
    entry_id, sha = _seed(main.SessionLocal, main.settings, year=2025, status="withdrawn",
                          note="withdrawn on 2026-10-01 by industry lookup x: a paywall")
    _lapsed_refusal(main.SessionLocal, sha)
    r = svc.get(f"/api/retrieval/library/{entry_id}/file", headers=REVIEWER)
    assert r.status_code == 410, r.text
    assert r.json()["error"]["message"] == \
        "Withdrawn as a paid report; the library does not serve it."


# ================================================================ one predicate: the library will not file this entry
#
# `_file_plan` files no ACTIVE entry whose bytes a stored wall records, are
# withdrawn under another entry, or a reviewer rejected for another industry
# while no reviewer approved this one (`_overruled`). The plan stopped
# counting the first kind alone: the other two still met the industry's
# minimum, so nothing was searched and nothing was filed; on a refresh such
# an entry was still the later edition a free older one was skipped for; and
# revival and approval, which read no wall at all, left a free edition
# "superseded" by an edition no case is ever filed. The industry got neither.
# Every one of them now reads one predicate (`will_not_file`), which changes
# no entry's status; the lookup's note names the entry.

def _twin(sessions, settings, sha: str, filename: str, how: str, *,
          title: str = "Gulf Steel Outlook 2025") -> None:
    """Another industry's entry of the same bytes: rejected by a reviewer
    while it was held there, or withdrawn there with no wall recording them
    (data written before round 5)."""
    if how == "rejected":
        _seed(sessions, settings, year=2025, status="retired", retired_from="held",
              held_reason="no_free_release", industry="cement", title=title, note="rejected",
              same_as=(sha, filename))
    else:
        _seed(sessions, settings, year=2025, status="withdrawn", industry="cement", title=title,
              same_as=(sha, filename),
              note="withdrawn on 2026-01-10 by industry lookup x: a paywall")


def _why_not_filed(how: str, title: str = "Gulf Steel Outlook 2025") -> str:
    return {"rejected": f"a reviewer rejected the same bytes as '{title}' for the cement "
                        "industry, and no reviewer has approved them for this one",
            "withdrawn": f"the same bytes are withdrawn from the library as '{title}'"}[how]


_ELSEWHERE = ("rejected", "withdrawn")


@pytest.mark.parametrize("how", _ELSEWHERE)
def test_an_active_entry_whose_bytes_are_rejected_or_withdrawn_elsewhere_is_not_counted(
        h, monkeypatch, how):
    """Counted, an entry `_file_plan` refuses met the minimum: the free 2026
    report the search would have found was never searched for."""
    monkeypatch.setattr(h.settings, "retrieval_industry_min_reports", 1)
    entry_id, sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None,
                          name="Gulf", slug="gulf")
    _twin(h.sessions, h.settings, sha, "gulf-2025.pdf", how)
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026).publish()
    h.industry_results = [ferrum.landing]
    c = h.industry_lookup(case_id="case-y")
    assert h.calls["industry_search"] == 1, c["notes"]
    [filed] = h.filed_into("case-y")
    assert filed["sha256"] != sha
    assert [n for n in c["notes"] if "'Gulf Steel Outlook 2025'" in n] == [
        "'Gulf Steel Outlook 2025' was not filed from the library, is not counted among the "
        f"active reports it holds for {STEEL['industry_name']}, and is no later edition of any "
        f"report this lookup finds: {_why_not_filed(how)}"], c["notes"]
    assert not any("nothing was searched" in n for n in c["notes"])
    assert _get(h.sessions, entry_id).status == "active"      # no status changed


def test_an_active_entry_a_reviewer_approved_is_counted_beside_a_rejection_elsewhere(h,
                                                                                    monkeypatch):
    """The control: a person's approval of this industry's own entry stands
    against another industry's rejection (`_overruled`), so it is counted and
    filed, and nothing is searched."""
    monkeypatch.setattr(h.settings, "retrieval_industry_min_reports", 1)
    _entry_id, sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None,
                           name="Gulf", slug="gulf", approved_by="a-reviewer")
    _twin(h.sessions, h.settings, sha, "gulf-2025.pdf", "rejected")
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026).publish()
    h.industry_results = [ferrum.landing]
    h.industry_lookup(case_id="case-y")
    assert h.calls["industry_search"] == 0
    assert [d["sha256"] for d in h.filed_into("case-y")] == [sha]


@pytest.mark.parametrize("how", _ELSEWHERE)
def test_a_newer_edition_whose_bytes_are_rejected_or_withdrawn_elsewhere_is_no_later_edition(
        h, how):
    """On a refresh the 2026 entry no case is filed skipped the free 2025
    edition found as "superseded", and the case got neither."""
    entry_id, sha = _seed(h.sessions, h.settings, year=2026, status="active", note=None,
                          title="Global Steel Outlook 2026")
    _twin(h.sessions, h.settings, sha, "gso-2026.pdf", how, title="Global Steel Outlook 2026")
    ferrum = h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025).publish()
    h.industry_results = [ferrum.landing]
    c = h.industry_lookup(case_id="case-z", refresh=True)
    assert "superseded" not in [s["reason_code"] for s in c["skipped"]], c["skipped"]
    [filed] = h.filed_into("case-z")
    assert filed["sha256"] != sha
    assert _get(h.sessions, entry_id).status == "active"
    assert ("'Global Steel Outlook 2026' was not filed from the library, is not counted among "
            f"the active reports it holds for {STEEL['industry_name']}, and is no later edition "
            "of any report this lookup finds: "
            f"{_why_not_filed(how, 'Global Steel Outlook 2026')}") in c["notes"], c["notes"]


def _refused_newer(sessions, settings, how: str) -> tuple[str, str]:
    """An ACTIVE 2026 edition the library will not file, for `how`: bytes a
    wall records (its record lapsed or live), withdrawn under another entry,
    or rejected for another industry."""
    newer_id, sha = _seed(sessions, settings, year=2026, status="active", note=None,
                          title="Global Steel Outlook 2026", slug="gso26")
    if how == "lapsed_wall":
        _lapsed_refusal(sessions, sha)
    elif how == "live_wall":
        _live_refusal(sessions, sha)
    else:
        _twin(sessions, settings, sha, "gso26-2026.pdf", how, title="Global Steel Outlook 2026")
    return newer_id, sha


_NOT_FILED = ("lapsed_wall", "live_wall", *_ELSEWHERE)


@pytest.mark.parametrize("how", _NOT_FILED)
def test_revival_never_supersedes_a_free_edition_by_one_the_library_will_not_file(h,
                                                                                 monkeypatch,
                                                                                 how):
    """Revived and then "superseded by" an edition no case is ever filed, the
    free 2024 edition was filed into no case either."""
    monkeypatch.setattr(h.settings, "retrieval_industry_min_reports", 1)
    newer_id, _ = _refused_newer(h.sessions, h.settings, how)
    old_id, old_sha = _seed(h.sessions, h.settings, year=2024, status="stale",
                            title="Global Steel Outlook 2024", slug="gso24")
    assert _revive(h, _rule(3)) == [old_id]
    old, newer = _get(h.sessions, old_id), _get(h.sessions, newer_id)
    assert (old.status, old.superseded_by) == ("active", None)
    assert (newer.status, newer.superseded_by) == ("active", None)   # its status left as it is
    h.industry_results = []
    h.collaborators.validity_rule = lambda code: _row(3)
    h.industry_lookup(case_id="case-q")
    assert [d["sha256"] for d in h.filed_into("case-q")] == [old_sha]


@pytest.mark.parametrize("how", _NOT_FILED)
def test_approval_never_keeps_an_edition_superseded_by_one_the_library_will_not_file(
        svc, captured_audit, how):
    newer_id, _ = _refused_newer(main.SessionLocal, main.settings, how)
    held_id, _ = _seed(main.SessionLocal, main.settings, year=2025, status="held",
                       evidence="unshown", held_reason="no_free_release", note="held",
                       title="Global Steel Outlook 2025", slug="gso25")
    r = _approve(svc, held_id)
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["superseded_by"]) == ("active", None), r.json()
    [event] = [e for e in captured_audit
               if e["action"] == "settings.retrieval_library_entry_approved"]
    assert (event["detail"]["superseded_by"], event["detail"]["supersedes"]) == ("", [])
    with main.SessionLocal() as db:
        newer = db.get(LibraryEntry, newer_id)
        assert (newer.status, newer.superseded_by) == ("active", None)


@pytest.mark.parametrize("how", _NOT_FILED)
def test_an_approved_newer_edition_still_supersedes_an_older_one_the_library_will_not_file(
        svc, how):
    """The control: what the predicate stops is being the LATER edition; an
    older edition of refused bytes is superseded by an approved newer one,
    exactly as before."""
    older_id, sha = _seed(main.SessionLocal, main.settings, year=2024, status="active",
                          note=None, title="Global Steel Outlook 2024", slug="gso24")
    if how == "lapsed_wall":
        _lapsed_refusal(main.SessionLocal, sha)
    elif how == "live_wall":
        _live_refusal(main.SessionLocal, sha)
    else:
        _twin(main.SessionLocal, main.settings, sha, "gso24-2024.pdf", how,
              title="Global Steel Outlook 2024")
    held_id, _ = _seed(main.SessionLocal, main.settings, year=2025, status="held",
                       evidence="unshown", held_reason="no_free_release", note="held",
                       title="Global Steel Outlook 2025", slug="gso25")
    r = _approve(svc, held_id)
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    with main.SessionLocal() as db:
        older = db.get(LibraryEntry, older_id)
        assert (older.status, older.superseded_by) == ("superseded", held_id)


def test_one_predicate_says_which_active_entries_the_library_will_not_file(h):
    """`will_not_file`: true for bytes a stored wall records (whatever its
    record's time), withdrawn under another entry, or rejected for another
    industry while no reviewer approved this one; never for an entry with
    none of these, nor for an approved one beside a rejection."""
    ids = {}
    for how in ("clean", *_NOT_FILED, "approved_beside_a_rejection"):
        entry_id, sha = _seed(h.sessions, h.settings, year=2025, status="active", note=None,
                              title=f"Report {how.replace('_', ' ').title()} 2025", slug=how,
                              approved_by="a-reviewer" if how.startswith("approved") else None)
        if how == "lapsed_wall":
            _lapsed_refusal(h.sessions, sha)
        elif how == "live_wall":
            _live_refusal(h.sessions, sha)
        elif how in _ELSEWHERE:
            _twin(h.sessions, h.settings, sha, f"{how}-2025.pdf", how)
        elif how.startswith("approved"):
            _twin(h.sessions, h.settings, sha, f"{how}-2025.pdf", "rejected")
        ids[how] = entry_id
    with h.sessions() as db:
        recorded = I.walls_recording_bytes(db, now=NOW)
        said = {how: I.will_not_file(db, I._entry_snapshot(db.get(LibraryEntry, entry_id)),
                                     recorded=recorded)
                for how, entry_id in ids.items()}
    assert {how: s is not None for how, s in said.items()} == {
        "clean": False, "lapsed_wall": True, "live_wall": True, "rejected": True,
        "withdrawn": True, "approved_beside_a_rejection": False}
    assert said["lapsed_wall"].wall.quote == "Buy this report now"
    assert said["withdrawn"].withdrawn["title"] == "Gulf Steel Outlook 2025"
    assert said["rejected"].rejected["industry_code"] == "cement"
    assert {how: (s.wall is not None, s.withdrawn is not None, s.rejected is not None)
            for how, s in said.items() if s is not None} == {
        "lapsed_wall": (True, False, False), "live_wall": (True, False, False),
        "rejected": (False, False, True), "withdrawn": (False, True, False)}


# ================================================================ a published list holding a row that is no rule is the outage
#
# A 200 that is not a list is the outage (Z1); a list holding a row that is
# not a dict, or a row with no doctype, was skipped as if it were not there,
# so the resolver found no `industry_report` row and answered "no rule" —
# the age setting then staled the list, approved a held 2024 report straight
# to active and set the lookup's floor — where the document service reads
# the same body as the master's outage. An empty list stays "no rule" in both.

_NO_ROW = {"a_string_row": lambda: ["junk"], "a_null_row": lambda: [None],
           "a_row_as_a_list": lambda: [[V.INDUSTRY_REPORT, 1, "years", "period_end"]],
           "a_row_with_no_doctype": lambda: [{**_row(1), "doctype_code": None}],
           "a_row_with_a_numeric_doctype": lambda: [{**_row(1), "doctype_code": 7}],
           "a_row_with_a_blank_doctype": lambda: [{**_row(1), "doctype_code": "  "}],
           "a_good_row_beside_a_string": lambda: [_row(1), "junk"]}


@pytest.mark.parametrize("shape", sorted(_NO_ROW))
def test_a_published_list_holding_a_row_that_is_no_rule_is_the_masters_outage(monkeypatch,
                                                                            caplog, shape):
    from cam.services.document import main as doc_main
    assert doc_main._published_rules(_NO_ROW[shape]()) is None   # the document service's outage
    _published_body(monkeypatch, _NO_ROW[shape]())
    caplog.set_level("WARNING", logger="cam.retrieval")
    with pytest.raises(ValueError, match="no rule"):
        resolver.fetch_validity_rule(V.INDUSTRY_REPORT)
    with pytest.raises(ValueError):
        I.read_validity_rule(resolver.fetch_validity_rule)
    # logged once per read, in the document service's own words
    version = "3" if shape.startswith("a_row_with_") else "?"
    said = [r.getMessage() for r in caplog.records
            if r.name == "cam.retrieval" and "read as one that could not be read" in r.getMessage()]
    assert said == [f"the published document validity rule (no doctype) v{version} cannot be "
                    "parsed, so the document validity master is read as one that could not be "
                    "read"] * 2, said


@pytest.mark.parametrize("shape", sorted(_NO_ROW))
def test_a_published_list_holding_a_row_that_is_no_rule_lists_the_library_with_nothing_marked(
        svc, monkeypatch, caplog, shape):
    old_id, _ = _seed(main.SessionLocal, main.settings, year=2023, status="active", note=None,
                      name="Alpha", slug="alpha")
    _published_body(monkeypatch, _NO_ROW[shape]())
    caplog.set_level("WARNING", logger="cam.retrieval")
    listed = _listed(svc)[old_id]
    assert (listed["status"], listed["note"]) == ("active", None)
    assert any("the document validity master could not be read; the industry library is listed"
               in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("shape", sorted(_NO_ROW))
def test_approval_is_refused_while_the_published_list_holds_a_row_that_is_no_rule(
        svc, monkeypatch, shape):
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2024, status="held",
                        evidence="unshown", held_reason="no_free_release", note="held")
    _published_body(monkeypatch, _NO_ROW[shape]())
    r = _approve(svc, entry_id)
    assert r.status_code == 503, r.text
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.approved_by) == ("held", None)


@pytest.mark.parametrize("shape", sorted(_NO_ROW))
def test_a_lookup_reads_a_published_list_holding_a_row_that_is_no_rule_as_the_outage(
        h, monkeypatch, shape):
    old_id, _ = _seed(h.sessions, h.settings, year=2023, status="active", note=None,
                      name="Alpha", slug="alpha")
    monkeypatch.setattr(resolver, "_get", lambda path, what, timeout=30.0: _NO_ROW[shape]())
    h.collaborators.validity_rule = REAL_FETCH
    lookup = h.industry_lookup(case_id="case-x")
    assert any(n.startswith("the document validity master could not be read") and
               "applied instead" in n for n in lookup["notes"]), lookup["notes"]
    assert _get(h.sessions, old_id).status == "active"


@pytest.mark.parametrize("body, answer", [
    ([], None),
    ([{**_row(1), "doctype_code": "annual_report"}], None),
    ([{**_row(18, "months"), "doctype_code": "annual_report"}, _row(1)], _row(1))])
def test_a_list_of_readable_rows_is_read_as_before_and_an_empty_one_is_no_rule(monkeypatch,
                                                                             body, answer):
    """The control: an empty list, and a list of rows for other types alone,
    are "no rule" in both services, and a readable list is read as the rule."""
    from cam.services.document import main as doc_main
    assert doc_main._published_rules(body) is not None
    _published_body(monkeypatch, body)
    assert resolver.fetch_validity_rule(V.INDUSTRY_REPORT) == answer


# ================================================================ every status but withdrawn says its bytes were refused
#
# The file route said "Refused" of a HELD entry of refused bytes alone: an
# active, stale, superseded or retired one was told "Withdrawn as a paid
# report", although nothing withdrew it.

@pytest.mark.parametrize("status", ["active", "stale", "superseded", "retired"])
def test_the_file_route_says_refused_of_every_entry_of_refused_bytes_but_a_withdrawn_one(
        svc, status):
    entry_id, sha = _seed(main.SessionLocal, main.settings, year=2025, status=status,
                          note="x", retired_from="active" if status == "retired" else None)
    _lapsed_refusal(main.SessionLocal, sha)
    r = svc.get(f"/api/retrieval/library/{entry_id}/file", headers=REVIEWER)
    assert r.status_code == 410, r.text
    assert r.json()["error"]["message"] == \
        "Refused as a paid report; the library does not serve it."
    with main.SessionLocal() as db:
        assert db.get(LibraryEntry, entry_id).status == status


@pytest.mark.parametrize("status", ["active", "stale", "superseded"])
def test_the_file_route_still_serves_an_entry_of_bytes_no_wall_records(svc, status):
    """The control: with no record of its bytes, the entry is served."""
    entry_id, _ = _seed(main.SessionLocal, main.settings, year=2025, status=status, note="x")
    r = svc.get(f"/api/retrieval/library/{entry_id}/file", headers=REVIEWER)
    assert r.status_code == 200, r.text
