"""The one admin switch for documents from the internet (ADR-0042), as the
master-config service stores, serves and audits it.

`internet_documents_enabled` starts off, on a new install and on an upgrade
alike. One business admin turns it on, with no maker-checker, and the change is
audited as the other Settings-tab switches are, plus a dedicated event that
says only what became of this one. The retrieval service and the document
service read it through a route of its own that serves the stored row and
nothing else; only a stored value that is exactly True reads as on.

The settings database is the session's, shared with every other settings test,
so each test here starts and ends with no row for the key: the default.
"""
from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import cam.services.master_config.main as mc
from cam.common.db import make_session_factory
from cam.common.errors import ApiError
from cam.common.security import Principal
from cam.services.master_config.models import DEFAULT_SETTINGS, Setting
from tests.conftest import make_service_headers, make_user_headers

KEY = "internet_documents_enabled"
ADMIN = make_user_headers("idoc-admin", ["business_admin"])
ANALYST = make_user_headers("idoc-analyst", ["analyst"])
IT_ADMIN = make_user_headers("idoc-it", ["it_admin"])
ROUTE = "/api/masters/settings/internet-documents"
CHANGED = "settings.internet_documents_changed"


def _forget() -> None:
    with mc.SessionLocal() as db:
        row = db.get(Setting, KEY)
        if row is not None:
            db.delete(row)
            db.commit()


def _store_raw(value) -> None:
    """A row as an older import could have left it: whatever value it held."""
    with mc.SessionLocal() as db:
        row = db.get(Setting, KEY)
        if row is None:
            db.add(Setting(key=KEY, value={"value": value}, updated_by="legacy"))
        else:
            row.value = {"value": value}
        db.commit()


@pytest.fixture
def c():
    with TestClient(mc.app) as client:      # its startup makes the tables
        _forget()
        yield client
        _forget()


def _changed(events) -> list[dict]:
    return [e for e in events if e["action"] == CHANGED]


def _flip(detail: dict) -> dict:
    """A flip's detail without the revisions it was made between."""
    return {k: detail[k] for k in ("before", "after", "via")}


# ================================================================ off until enabled

def test_the_switch_ships_off_and_reads_off_with_no_row(c):
    assert DEFAULT_SETTINGS[KEY] is False
    assert c.get("/api/masters/settings", headers=ADMIN).json()[KEY] is False
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": False}


def test_the_lightweight_route_serves_the_stored_row_and_nothing_else(c, monkeypatch):
    """No genai call (the settings GET makes one for its `_llm` block, up to
    five seconds), and readable by every holder of masters:read, the service
    identity the retrieval and document services call with among them."""
    def no_llm():
        raise AssertionError("the switch's read asked the genai gateway")
    _store_raw(True)
    monkeypatch.setattr(mc, "_llm_info", no_llm)
    for headers in (make_service_headers("retrieval"), make_service_headers("document"),
                    ANALYST, ADMIN):
        r = c.get(ROUTE, headers=headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"enabled": True}
    assert c.get(ROUTE, headers=IT_ADMIN).status_code == 403
    assert c.get(ROUTE).status_code == 401


@pytest.mark.parametrize("stored", ["true", "yes", 1, "1", {"on": True}, [True], None])
def test_only_a_stored_true_reads_as_on(c, stored):
    """A row an older bundle import wrote unchecked reads as off unless it is
    exactly True: "true" and 1 are not."""
    _store_raw(stored)
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": False}


@pytest.mark.parametrize("value", ["true", "yes", 1, 0, "false", None, [], {}])
def test_the_put_takes_only_a_real_bool(c, value):
    if value is None:
        # an absent value is "not sent", as for every other key
        r = c.put("/api/masters/settings", json={KEY: None}, headers=ADMIN)
        assert r.status_code == 200 and r.json()[KEY] is False
        return
    r = c.put("/api/masters/settings", json={KEY: value}, headers=ADMIN)
    assert r.status_code == 422, r.text
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": False}


def test_one_business_admin_switches_it_on_and_the_change_is_audited(c, captured_audit):
    r = c.put("/api/masters/settings", json={KEY: True}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()[KEY] is True
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": True}
    [event] = _changed(captured_audit)
    assert (event["entity_type"], event["entity_id"], event["actor"]) == \
        ("settings", "global", "idoc-admin")
    assert _flip(event["detail"]) == {"before": False, "after": True, "via": "settings"}
    # the general record stays as it was
    updated = [e for e in captured_audit if e["action"] == "settings.updated"]
    assert updated and updated[-1]["detail"]["after"] == {KEY: True}
    # and off again
    assert c.put("/api/masters/settings", json={KEY: False}, headers=ADMIN).status_code == 200
    assert [_flip(e["detail"]) for e in _changed(captured_audit)] == [
        {"before": False, "after": True, "via": "settings"},
        {"before": True, "after": False, "via": "settings"}]
    assert c.put("/api/masters/settings", json={KEY: True},
                 headers=ANALYST).status_code == 403


def test_no_event_without_a_change(c, captured_audit):
    """The default applies where no row is stored: saving off over the default
    off changes nothing, and nor does saving on twice. Every other save of the
    Settings tab sends the key too, so an event per save would bury the flips."""
    assert c.put("/api/masters/settings", json={KEY: False}, headers=ADMIN).status_code == 200
    assert c.put("/api/masters/settings", json={"rag_top_k": 6}, headers=ADMIN).status_code == 200
    assert _changed(captured_audit) == []
    c.put("/api/masters/settings", json={KEY: True}, headers=ADMIN)
    c.put("/api/masters/settings", json={KEY: True}, headers=ADMIN)
    assert len(_changed(captured_audit)) == 1


def test_a_legacy_row_that_is_not_true_is_off_before_the_change(c, captured_audit):
    _store_raw("true")
    c.put("/api/masters/settings", json={KEY: True}, headers=ADMIN)
    assert [_flip(e["detail"]) for e in _changed(captured_audit)] == [
        {"before": False, "after": True, "via": "settings"}]


def test_the_put_returns_the_revision_the_next_save_is_checked_against(c):
    """Returned without `_rev`, the next save on the same screen sent none,
    skipped the check, and could silently undo another admin's flip."""
    r = c.put("/api/masters/settings", json={KEY: True}, headers=ADMIN)
    rev = r.json()["_rev"]
    assert rev and rev == c.get("/api/masters/settings", headers=ADMIN).json()["_rev"]
    # another admin flips it back, against the revision both screens hold
    other = make_user_headers("idoc-admin2", ["business_admin"])
    assert c.put("/api/masters/settings", json={KEY: False, "rev": rev},
                 headers=other).status_code == 200
    # the first screen's next save is refused, not applied over the flip
    stale = c.put("/api/masters/settings", json={"rag_top_k": 7, KEY: True, "rev": rev},
                  headers=ADMIN)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_settings"
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": False}
    c.put("/api/masters/settings", json={"rag_top_k": 6}, headers=ADMIN)


def _save(c, rev: str, **values):
    return c.put("/api/masters/settings", json={**values, "rev": rev}, headers=ADMIN)


def test_a_save_that_updates_a_row_returns_the_revision_the_next_save_passes(c):
    """The Settings tab saved twice without a reload. The row the first save
    UPDATED came back from that save's own session with `onupdate`'s
    timezone-aware stamp, and from a fresh read with SQLite's naive one: the
    returned `_rev` hashed the first, the next save was checked against the
    second, and every second save on the screen was refused as stale."""
    assert c.put("/api/masters/settings", json={"rag_top_k": 7},
                 headers=ADMIN).status_code == 200            # the row exists: updated below
    rev = c.get("/api/masters/settings", headers=ADMIN).json()["_rev"]
    for value in (8, 5, 6):
        r = _save(c, rev, rag_top_k=value, **{KEY: value != 5})
        assert r.status_code == 200, (value, r.text)
        rev = r.json()["_rev"]
    assert c.get("/api/masters/settings", headers=ADMIN).json()["rag_top_k"] == 6


def test_a_save_returns_the_revision_the_next_read_gives(c):
    """Whatever session the rows came from: a row this save inserted, a row it
    updated, and rows it left alone."""
    assert c.put("/api/masters/settings", json={"rag_top_k": 7},
                 headers=ADMIN).status_code == 200
    for values in ({KEY: True}, {KEY: False, "rag_top_k": 8}, {"rag_top_k": 6}):
        r = c.put("/api/masters/settings", json=values, headers=ADMIN)
        assert r.status_code == 200, r.text
        assert r.json()["_rev"] == c.get("/api/masters/settings", headers=ADMIN).json()["_rev"], \
            values


def test_the_revision_is_one_instant_however_its_stamp_was_held():
    """Aware or naive, in UTC or another zone, the same instant is the same
    revision; another instant is another revision."""
    from datetime import datetime, timedelta, timezone

    def rows(at):
        return [Setting(key="rag_top_k", value={"value": 6}, updated_at=at)]
    naive = datetime(2026, 11, 2, 3, 30, 15, 123456)
    aware = naive.replace(tzinfo=timezone.utc)
    elsewhere = aware.astimezone(timezone(timedelta(hours=5, minutes=30)))
    revs = {mc._settings_rev(rows(at)) for at in (naive, aware, elsewhere)}
    assert len(revs) == 1, revs
    assert mc._settings_rev(rows(naive + timedelta(microseconds=1))) not in revs
    assert mc._settings_rev([Setting(key="rag_top_k", value={"value": 6}, updated_at=None)])


def test_after_a_bundle_import_the_read_revision_saves_and_so_does_the_next(c):
    """A bundle import updates the rows it restores; the screen loaded after
    it saves, and saves again on the revision that save returned."""
    assert c.put("/api/masters/settings", json={"rag_top_k": 7},
                 headers=ADMIN).status_code == 200
    assert _import(c, {"rag_top_k": 8, KEY: True}).status_code == 200
    rev = c.get("/api/masters/settings", headers=ADMIN).json()["_rev"]
    first = _save(c, rev, rag_top_k=5)
    assert first.status_code == 200, first.text
    second = _save(c, first.json()["_rev"], rag_top_k=6, **{KEY: False})
    assert second.status_code == 200, second.text


def test_a_revision_another_admin_saved_past_is_still_refused(c):
    """The check still refuses what it is for: a screen holding a revision
    another admin's save has replaced — read, or returned by its own save."""
    other = make_user_headers("idoc-admin2", ["business_admin"])
    assert c.put("/api/masters/settings", json={"rag_top_k": 7},
                 headers=ADMIN).status_code == 200
    rev = c.get("/api/masters/settings", headers=ADMIN).json()["_rev"]
    mine = _save(c, rev, rag_top_k=8)
    assert mine.status_code == 200, mine.text
    assert c.put("/api/masters/settings", json={KEY: True, "rev": mine.json()["_rev"]},
                 headers=other).status_code == 200
    for held in (rev, mine.json()["_rev"]):
        stale = _save(c, held, rag_top_k=5, **{KEY: False})
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == "stale_settings"
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": True}
    assert c.get("/api/masters/settings", headers=ADMIN).json()["rag_top_k"] == 8
    c.put("/api/masters/settings", json={"rag_top_k": 6}, headers=ADMIN)


# ================================================================ the bundle

def _import(c, settings: dict, headers=ADMIN):
    return c.post("/api/masters/import-bundle", json={"masters": [], "settings": settings},
                  headers=headers)


def test_a_bundle_turns_it_on_only_with_a_real_bool_and_says_so(c, captured_audit):
    r = _import(c, {KEY: True})
    assert r.status_code == 200, r.text
    assert KEY in r.json()["settings_restored"]
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": True}
    assert [_flip(e["detail"]) for e in _changed(captured_audit)] == [
        {"before": False, "after": True, "via": "bundle"}]
    # the same bundle again changes nothing, and says nothing
    _import(c, {KEY: True})
    assert len(_changed(captured_audit)) == 1


@pytest.mark.parametrize("value", ["true", "yes", 1, None, {"enabled": True}])
def test_a_bundle_value_that_is_not_a_bool_is_ignored(c, captured_audit, value):
    """A dev bundle exported with the switch on is the way it would reach a
    deployment unseen: stored as given, "yes" was a row any lenient reader
    could take for on, with only a count in the trail."""
    r = _import(c, {KEY: value, "rag_top_k": 6})
    assert r.status_code == 200, r.text
    assert KEY not in r.json()["settings_restored"]
    assert "rag_top_k" in r.json()["settings_restored"]
    assert KEY in r.json()["note"]
    with mc.SessionLocal() as db:
        assert db.get(Setting, KEY) is None
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": False}
    assert _changed(captured_audit) == []


# ================================================================ two saves at once
# The revision check and the writes are one compare-and-set: a save holds the
# settings table from before it reads it until it commits, so a second save
# made from the same screen revision reads what the first one wrote, and is
# refused. Checked, then written with nothing held between, both passed, and
# the second was credited in the trail with the first admin's flip.

def _admin(name: str) -> Principal:
    return Principal(sub=f"uid-{name}", username=name, roles=["business_admin"])


def _at_once(monkeypatch, first, second) -> dict:
    """`first` and `second`, each in a thread of its own: `second` starts once
    `first` has read the settings and before it has written them, and `first`
    waits there for `second` to end, for two seconds at most (held off the
    table, `second` cannot end first). What each raised, None for neither."""
    real = mc._internet_documents_on
    read, ended = threading.Event(), threading.Event()
    first_thread: list[int] = []

    def reading(rows):
        if threading.get_ident() in first_thread and not read.is_set():
            read.set()
            ended.wait(2.0)
        return real(rows)
    monkeypatch.setattr(mc, "_internet_documents_on", reading)
    out: dict = {}

    def run(name, call):
        if name == "first":
            first_thread.append(threading.get_ident())
        else:
            read.wait(5.0)
        try:
            call()
            out[name] = None
        except ApiError as error:
            out[name] = error
        finally:
            if name == "second":
                ended.set()
    threads = [threading.Thread(target=run, args=(name, call))
               for name, call in (("first", first), ("second", second))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20.0)
    monkeypatch.setattr(mc, "_internet_documents_on", real)
    assert read.is_set() and set(out) == {"first", "second"}, out
    return out


def _put(name: str, **values):
    return lambda: mc.put_settings(mc.SettingsPatch(**values), principal=_admin(name))


def test_two_saves_from_one_revision_at_once_the_second_is_refused_as_stale(c, captured_audit,
                                                                         monkeypatch):
    monkeypatch.setattr(mc, "_llm_info", lambda: {})
    assert c.put("/api/masters/settings", json={KEY: True}, headers=ADMIN).status_code == 200
    rev = c.get("/api/masters/settings", headers=ADMIN).json()["_rev"]
    captured_audit.clear()
    out = _at_once(monkeypatch, _put("race-admin-b", **{KEY: True, "rag_top_k": 6, "rev": rev}),
                   _put("race-admin-a", **{KEY: False, "rev": rev}))
    assert out["first"] is None
    refused = out["second"]
    assert isinstance(refused, ApiError), out
    assert (refused.status, refused.code) == (409, "stale_settings")
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": True}
    # B saved it on, as it was: nobody switched it, and the refused save left
    # nothing in the trail
    assert _changed(captured_audit) == []
    assert [e["actor"] for e in captured_audit if e["action"] == "settings.updated"] == \
        ["race-admin-b"]


def test_a_bundle_import_and_a_save_at_once_record_the_one_flip_once(c, captured_audit,
                                                                    monkeypatch):
    """The import's restore of the settings holds the table the same way. Read
    off before a save that switched it on committed, and written after, the
    import recorded that save's flip a second time, as its own."""
    monkeypatch.setattr(mc, "_llm_info", lambda: {})
    importing = lambda: mc.import_bundle(  # noqa: E731
        mc.BundleImport(masters=[], settings={KEY: True}), principal=_admin("race-importer"))
    out = _at_once(monkeypatch, importing, _put("race-admin-a", **{KEY: True}))
    assert out == {"first": None, "second": None}
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": True}
    assert [(e["actor"], _flip(e["detail"])) for e in _changed(captured_audit)] == [
        ("race-importer", {"before": False, "after": True, "via": "bundle"})]


def test_the_revision_a_save_returns_is_of_what_it_saved_not_of_a_save_after_it(
        c, captured_audit, monkeypatch):
    """Read back after its commit, a save returned the revision of whatever was
    committed by then, another admin's save just after it included: its
    screen's next save passed the check over a change it never showed, and its
    own flip was worked out against that other save's value and lost."""
    monkeypatch.setattr(mc, "_llm_info", lambda: {})
    other = _admin("idoc-admin2")
    emit = mc.audit.emit
    landed: list[int] = []

    def then_another(settings, **kw):
        emit(settings, **kw)
        if kw["action"] == "settings.updated" and not landed:
            landed.append(1)         # another admin saves the moment this one commits
            mc.put_settings(mc.SettingsPatch(**{KEY: False, "rag_top_k": 9}), principal=other)
    monkeypatch.setattr(mc.audit, "emit", then_another)
    r = c.put("/api/masters/settings", json={KEY: True}, headers=ADMIN)
    monkeypatch.setattr(mc.audit, "emit", emit)
    assert landed and r.status_code == 200, r.text
    assert r.json()[KEY] is True and r.json()["rag_top_k"] != 9, r.json()
    stale = _save(c, r.json()["_rev"], rag_top_k=5)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_settings"
    assert sorted((e["actor"], e["detail"]["before"], e["detail"]["after"])
                  for e in _changed(captured_audit)) == [
        ("idoc-admin", False, True), ("idoc-admin2", True, False)]
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": False}
    c.put("/api/masters/settings", json={"rag_top_k": 6}, headers=ADMIN)


# ================================================================ what the revision is of
# The settings this tab shows and saves, the keys of DEFAULT_SETTINGS, and
# nothing else the table holds. The LLM egress keys are kept in it too, saved
# by a form of their own: hashed with them, another admin's save of the LLM
# endpoint made every open Settings screen stale.

def test_an_llm_config_save_in_between_does_not_make_a_settings_save_stale(c, monkeypatch):
    monkeypatch.setattr(mc, "_llm_info", lambda: {})
    monkeypatch.setattr(mc, "_reload_genai", lambda: None)
    other = make_user_headers("idoc-admin2", ["business_admin"])
    with mc.SessionLocal() as db:
        kept = db.get(Setting, "genai_temperature")
        kept = None if kept is None else dict(kept.value)
    try:
        rev = c.get("/api/masters/settings", headers=ADMIN).json()["_rev"]
        for temperature in (0.3, 0.4):     # one of the two changes the row, whatever it held
            assert c.put("/api/masters/llm-config", json={"genai_temperature": temperature},
                         headers=other).status_code == 200
        assert c.get("/api/masters/settings", headers=ADMIN).json()["_rev"] == rev
        mine = _save(c, rev, rag_top_k=7)
        assert mine.status_code == 200, mine.text
        # a change to one of the settings still makes the screen stale
        assert c.put("/api/masters/settings", json={"rag_top_k": 8, "rev": mine.json()["_rev"]},
                     headers=other).status_code == 200
        stale = _save(c, mine.json()["_rev"], rag_top_k=5)
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_settings"
        assert c.get("/api/masters/settings", headers=ADMIN).json()["rag_top_k"] == 8
    finally:
        with mc.SessionLocal() as db:
            row = db.get(Setting, "genai_temperature")
            if kept is not None:
                row.value = kept
            elif row is not None:
                db.delete(row)
            db.commit()
        c.put("/api/masters/settings", json={"rag_top_k": 6}, headers=ADMIN)


# ================================================================ the flips, in order
# Emitted after the commit, outside the hold, two flips can reach the trail in
# the other order: an admin who switched it off and was slow to emit was
# listed after the admin who then switched it back on, and the trail's last
# flip said off while it was on. Each flip says the settings revision it was
# checked against and the one its save left, so the trail can be put back in
# the order of that chain; and it is emitted before its `settings.updated`,
# whose emit is the slow one ahead of it.

def test_each_flip_carries_the_revisions_it_was_made_between_and_they_chain(c, captured_audit,
                                                                           monkeypatch):
    monkeypatch.setattr(mc, "_llm_info", lambda: {})
    start = c.get("/api/masters/settings", headers=ADMIN).json()["_rev"]
    on = c.put("/api/masters/settings", json={KEY: True, "rev": start}, headers=ADMIN)
    assert on.status_code == 200, on.text
    assert _import(c, {KEY: False}).status_code == 200
    again = c.put("/api/masters/settings", json={KEY: True}, headers=ADMIN)
    assert again.status_code == 200, again.text
    flips = [e["detail"] for e in _changed(captured_audit)]
    assert [(d["before"], d["after"], d["via"]) for d in flips] == [
        (False, True, "settings"), (True, False, "bundle"), (False, True, "settings")]
    assert (flips[0]["rev_before"], flips[0]["rev_after"]) == (start, on.json()["_rev"])
    assert flips[1]["rev_before"] == flips[0]["rev_after"]
    assert flips[2]["rev_before"] == flips[1]["rev_after"]
    assert flips[2]["rev_after"] == again.json()["_rev"] == \
        c.get("/api/masters/settings", headers=ADMIN).json()["_rev"]
    assert len({d["rev_after"] for d in flips} | {start}) == 4
    assert [e["action"] for e in captured_audit
            if e["action"] in (CHANGED, "settings.updated")] == [CHANGED, "settings.updated"] * 3


# ================================================================ a save kept waiting
# SQLite holds the table at BEGIN IMMEDIATE, and a save waits for it for the
# driver's busy timeout (five seconds), then fails "database is locked": a
# 500, for what may be an admin switching it off. Refused instead, as busy:
# nothing was written, and the screen can reload and save again.

BUSY = "another configuration change was being saved at that moment; try saving again"


@pytest.mark.parametrize("waiting", ["save", "import"])
def test_a_save_kept_waiting_past_the_busy_timeout_is_refused_as_busy(c, captured_audit,
                                                                     monkeypatch, waiting):
    if mc.engine.dialect.name != "sqlite":
        pytest.skip("SQLite's busy timeout; PostgreSQL waits on the lock")
    quick = create_engine(mc.engine.url, connect_args={"check_same_thread": False,
                                                       "timeout": 0.25})
    monkeypatch.setattr(mc, "SessionLocal", make_session_factory(quick))
    monkeypatch.setattr(mc, "_llm_info", lambda: {})
    other = make_user_headers("idoc-admin2", ["business_admin"])
    assert c.put("/api/masters/settings", json={KEY: True}, headers=ADMIN).status_code == 200
    real = mc._internet_documents_on
    inside, gate = threading.Event(), []

    def holding(rows):
        if not gate:                   # the first save, its rows read: held for a second
            gate.append(1)
            inside.set()
            time.sleep(1.0)
        return real(rows)
    monkeypatch.setattr(mc, "_internet_documents_on", holding)
    first: dict = {}
    holder = threading.Thread(target=lambda: first.setdefault("r", c.put(
        "/api/masters/settings", json={KEY: True, "rag_top_k": 4}, headers=ADMIN)))
    holder.start()
    try:
        assert inside.wait(10)
        captured_audit.clear()
        # no startup of its own (its tables are made), and a 500 answered, not raised
        quiet = TestClient(mc.app, raise_server_exceptions=False)
        if waiting == "save":
            busy = quiet.put("/api/masters/settings", json={KEY: False, "rag_top_k": 5},
                             headers=other)
        else:
            busy = _import(quiet, {KEY: False, "rag_top_k": 5}, headers=other)
    finally:
        holder.join(20)
        monkeypatch.setattr(mc, "_internet_documents_on", real)
    assert busy.status_code == 409, busy.text
    assert busy.json()["error"] == {"code": "settings_busy", "message": BUSY, "details": None}
    assert first["r"].status_code == 200, first["r"].text
    # nothing of the refused save was written or recorded
    assert c.get(ROUTE, headers=ANALYST).json() == {"enabled": True}
    assert c.get("/api/masters/settings", headers=ADMIN).json()["rag_top_k"] == 4
    assert [e for e in captured_audit if e["actor"] == "idoc-admin2"] == []
    # reloaded, it saves
    rev = c.get("/api/masters/settings", headers=other).json()["_rev"]
    assert c.put("/api/masters/settings", json={"rag_top_k": 6, "rev": rev},
                 headers=other).status_code == 200
    quick.dispose()


# ================================================================ the stale refusal's words

STALE = ("these settings were changed elsewhere (by another admin, or on another screen) "
         "since this screen loaded them; reload and re-apply your change")


def test_the_stale_refusal_is_true_of_the_same_admin_on_another_screen(c):
    """It said "changed by somebody else", and the save that had won was this
    admin's own, made on another screen."""
    rev = c.get("/api/masters/settings", headers=ADMIN).json()["_rev"]
    assert _save(c, rev, rag_top_k=7).status_code == 200         # this admin's other screen
    stale = _save(c, rev, rag_top_k=8)
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"] == {"code": "stale_settings", "message": STALE, "details": None}
    c.put("/api/masters/settings", json={"rag_top_k": 6}, headers=ADMIN)
