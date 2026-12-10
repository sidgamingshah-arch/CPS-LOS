"""Data retention / purge (NFR-08 data-lifecycle).

Each service purges its own case-scoped data older than the window; the audit
trail is exempt. Every sweep runs against an isolated per-test SQLite database
(passed in as the session factory) so the assertions can use exact counts and
never touch the shared test DB. Two switches gate destruction: `enabled` and
`dry_run` (default True) — both are exercised here.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

import cam.services.document.main as document
import cam.services.orchestration.main as orchestration
import cam.services.output.main as output
from cam.common import retention as R
from cam.common.config import get_settings
from cam.common.db import make_engine, make_session_factory, utcnow
from cam.services.document import models as dm
from cam.services.document import retention as doc_ret
from cam.services.orchestration import models as om
from cam.services.orchestration import retention as orch_ret
from cam.services.output import models as opm
from cam.services.output import retention as out_ret


def _factory(mod, tmp_path, name):
    engine = make_engine(f"sqlite:///{tmp_path}/{name}.db")
    mod.Base.metadata.create_all(engine)
    return make_session_factory(engine)


def _enable(monkeypatch, settings, *, days=30, dry_run=False):
    monkeypatch.setattr(settings, "retention_enabled", True)
    monkeypatch.setattr(settings, "retention_days", days)
    monkeypatch.setattr(settings, "retention_dry_run", dry_run)


@pytest.fixture(autouse=True)
def _reachable(monkeypatch):
    """The cross-service reads every sweep makes, stubbed to "nothing held, no
    memos left".

    They are NOT fail-open, which is the point: a sweep that cannot read the
    legal-hold list, or cannot tell whether a memo still cites the documents it
    is about to destroy, declines to delete. Without this fixture every sweep in
    this file would correctly refuse to do anything.
    """
    from cam.services.document import resolver as doc_resolver
    from cam.services.orchestration import resolver as orch_resolver
    from cam.services.output import resolver as out_resolver

    monkeypatch.setattr(doc_resolver, "fetch_cases_with_memos", lambda: set())
    monkeypatch.setattr(orch_resolver, "fetch_legal_holds", lambda: {"case_ids": []})
    monkeypatch.setattr(out_resolver, "fetch_legal_holds", lambda: {"case_ids": []})


def _old():
    return utcnow() - timedelta(days=100)


# ---- shared helpers -------------------------------------------------------

def test_periodic_sweep_installer_runs_and_stops():
    """The background installer starts a sweep loop when enabled and stops it
    cleanly on shutdown (the async path the per-service wiring relies on)."""
    import asyncio
    from types import SimpleNamespace

    from fastapi import FastAPI

    calls: list[int] = []
    app = FastAPI()
    s = SimpleNamespace(retention_enabled=True, retention_days=30,
                        retention_dry_run=True, retention_sweep_interval_hours=1)
    R.install_periodic_sweep(app, s, lambda: (calls.append(1), {"ok": True})[1], name="t")

    async def drive():
        for handler in app.router.on_startup:
            await handler()
        for _ in range(100):          # poll up to ~1s for the first sweep
            if calls:
                break
            await asyncio.sleep(0.01)
        for handler in app.router.on_shutdown:
            await handler()

    asyncio.run(drive())
    assert calls  # ran at least once and shutdown returned (loop stopped)


def test_periodic_sweep_installer_noop_when_disabled():
    import asyncio
    from types import SimpleNamespace

    from fastapi import FastAPI

    calls: list[int] = []
    app = FastAPI()
    s = SimpleNamespace(retention_enabled=False, retention_days=30,
                        retention_dry_run=True, retention_sweep_interval_hours=1)
    R.install_periodic_sweep(app, s, lambda: calls.append(1), name="t")

    async def drive():
        for handler in app.router.on_startup:
            await handler()
        await asyncio.sleep(0.05)
        for handler in app.router.on_shutdown:
            await handler()

    asyncio.run(drive())
    assert calls == []  # disabled -> no sweep task started


def test_enabled_and_cutoff(monkeypatch):
    s = get_settings("tests")
    monkeypatch.setattr(s, "retention_enabled", False)
    monkeypatch.setattr(s, "retention_days", 30)
    assert R.enabled(s) is False
    monkeypatch.setattr(s, "retention_enabled", True)
    monkeypatch.setattr(s, "retention_days", 0)
    assert R.enabled(s) is False  # days <= 0 disables purging
    monkeypatch.setattr(s, "retention_days", 30)
    assert R.enabled(s) is True
    assert abs((R.cutoff(s) - (utcnow() - timedelta(days=30))).total_seconds()) < 5


# ---- document -------------------------------------------------------------

def _add_case(db, *, name, created_at, with_doc=False):
    case = dm.Case(borrower_name=name, segment="mid", relationship="new",
                   industry_code="C10", created_by="analyst1", created_at=created_at)
    db.add(case)
    db.flush()
    if with_doc:
        doc = dm.Document(case_id=case.id, filename="f.pdf", sha256="a" * 64,
                          uploaded_by="analyst1", uploaded_at=created_at)
        doc.tags.append(dm.DocumentTag(doctype_code="financials", source="user"))
        doc.chunks.append(dm.DocumentChunk(chunk_index=0, char_start=0, char_end=1, text="x"))
        db.add(doc)
        db.flush()
        return case.id, doc.id
    return case.id, None


def test_document_sweep_purges_expired_keeps_recent(monkeypatch, tmp_path):
    _enable(monkeypatch, document.settings, dry_run=False)
    sf = _factory(document, tmp_path, "document")
    with sf() as db:
        old_id, doc_id = _add_case(db, name="OldCo", created_at=_old(), with_doc=True)
        new_id, _ = _add_case(db, name="NewCo", created_at=utcnow())
        db.commit()

    summary = doc_ret.sweep(document.settings, sf)
    assert summary == {"enabled": True, "dry_run": False, "cutoff": summary["cutoff"],
                       "cases": 1, "documents": 1,
                       # what is at stake, and what was spared: a sweep that
                       # reports only a row count cannot say whether any of the
                       # 137 CAMs it is about to destroy was signed
                       "case_open": 1, "held": 0, "deferred_pending_memo_purge": 0}
    with sf() as db:
        assert db.get(dm.Case, old_id) is None          # expired case purged
        assert db.get(dm.Case, new_id) is not None       # recent case kept
        assert db.get(dm.Document, doc_id) is None        # its document purged (cascade tags/chunks)
        assert db.query(dm.DocumentTag).count() == 0
        assert db.query(dm.DocumentChunk).count() == 0


def test_document_sweep_dry_run_reports_but_keeps(monkeypatch, tmp_path, captured_audit):
    _enable(monkeypatch, document.settings, dry_run=True)
    sf = _factory(document, tmp_path, "document")
    with sf() as db:
        old_id, doc_id = _add_case(db, name="OldCo", created_at=_old(), with_doc=True)
        db.commit()

    summary = doc_ret.sweep(document.settings, sf)
    assert summary["dry_run"] is True and summary["cases"] == 1 and summary["documents"] == 1
    with sf() as db:
        assert db.get(dm.Case, old_id) is not None        # nothing deleted in dry-run
        assert db.get(dm.Document, doc_id) is not None
    # dry run still records what it WOULD purge, as a scan (audit is exempt from purge)
    assert any(e["action"] == "retention.scan" and e["detail"]["service"] == "document"
               for e in captured_audit)


def test_document_sweep_disabled_is_noop(monkeypatch, tmp_path, captured_audit):
    monkeypatch.setattr(document.settings, "retention_enabled", False)
    sf = _factory(document, tmp_path, "document")
    with sf() as db:
        old_id, _ = _add_case(db, name="OldCo", created_at=_old())
        db.commit()
    assert doc_ret.sweep(document.settings, sf) == {"enabled": False}
    with sf() as db:
        assert db.get(dm.Case, old_id) is not None
    assert captured_audit == []


def test_document_sweep_emits_purge_audit(monkeypatch, tmp_path, captured_audit):
    _enable(monkeypatch, document.settings, dry_run=False)
    sf = _factory(document, tmp_path, "document")
    with sf() as db:
        _add_case(db, name="OldCo", created_at=_old(), with_doc=True)
        db.commit()
    doc_ret.sweep(document.settings, sf)
    purge = [e for e in captured_audit if e["action"] == "retention.purged"]
    assert purge and purge[0]["detail"]["service"] == "document" and purge[0]["detail"]["cases"] == 1


# ---- orchestration --------------------------------------------------------

def test_orchestration_sweep_purges_expired(monkeypatch, tmp_path):
    _enable(monkeypatch, orchestration.settings, dry_run=False)
    sf = _factory(orchestration, tmp_path, "orchestration")
    with sf() as db:
        old_run = om.Run(case_id="c-old", template_key="t", created_by="analyst1",
                         created_at=_old())
        new_run = om.Run(case_id="c-new", template_key="t", created_by="analyst1",
                         created_at=utcnow())
        db.add_all([old_run, new_run])
        db.flush()
        db.add(om.SectionJob(run_id=old_run.id, section_code="exec", order_no=0))
        db.add(om.Notification(username="analyst1", case_id="c-old", created_at=_old()))
        db.add(om.Notification(username="analyst1", case_id="c-new", created_at=utcnow()))
        db.commit()
        old_run_id, new_run_id = old_run.id, new_run.id

    summary = orch_ret.sweep(orchestration.settings, sf)
    assert summary["runs"] == 1 and summary["section_jobs"] == 1 and summary["notifications"] == 1
    with sf() as db:
        assert db.get(om.Run, old_run_id) is None
        assert db.get(om.Run, new_run_id) is not None
        assert db.query(om.SectionJob).count() == 0
        assert db.query(om.Notification).count() == 1  # only the recent one remains


# ---- output ---------------------------------------------------------------

def test_output_sweep_purges_expired_cam_and_children(monkeypatch, tmp_path):
    _enable(monkeypatch, output.settings, dry_run=False)
    sf = _factory(output, tmp_path, "output")
    with sf() as db:
        old_cam = opm.Cam(case_id="c-old", run_id="r1", title="Old", template_key="t",
                          created_by="analyst1", created_at=_old())
        new_cam = opm.Cam(case_id="c-new", run_id="r2", title="New", template_key="t",
                          created_by="analyst1", created_at=utcnow())
        db.add_all([old_cam, new_cam])
        db.flush()
        sec = opm.CamSection(cam_id=old_cam.id, section_code="exec", name="Exec")
        db.add(sec)
        db.flush()
        db.add(opm.SectionVersion(section_id=sec.id, version_no=1, content="body"))
        db.add(opm.Suggestion(cam_id=old_cam.id, section_id=sec.id))
        db.add(opm.ChatMessage(cam_id=old_cam.id, role="user", content="hi"))
        db.commit()
        old_id, new_id = old_cam.id, new_cam.id

    summary = out_ret.sweep(output.settings, sf)
    assert summary["cams"] == 1 and summary["sections"] == 1 and summary["versions"] == 1
    assert summary["suggestions"] == 1 and summary["chat_messages"] == 1
    with sf() as db:
        assert db.get(opm.Cam, old_id) is None
        assert db.get(opm.Cam, new_id) is not None
        assert db.query(opm.CamSection).count() == 0
        assert db.query(opm.SectionVersion).count() == 0
        assert db.query(opm.Suggestion).count() == 0
        assert db.query(opm.ChatMessage).count() == 0


# ---- legal hold ------------------------------------------------------------
#
# Retention destroyed on row age and nothing else. A signed memo on a file under
# dispute went on its seventh birthday, and the only lever was switching
# retention off for the entire bank. The hold lives on the Case, in the document
# service, and every sweep in every service honours it — a hold that covers the
# memo and not the documents grounding it is not a hold.

def test_a_held_case_survives_its_own_sweep(monkeypatch, tmp_path):
    _enable(monkeypatch, document.settings, dry_run=False)
    sf = _factory(document, tmp_path, "document")
    with sf() as db:
        held_id, held_doc = _add_case(db, name="Disputed Co", created_at=_old(),
                                      with_doc=True)
        plain_id, _ = _add_case(db, name="OldCo", created_at=_old())
        db.get(dm.Case, held_id).legal_hold = True
        db.get(dm.Case, held_id).legal_hold_reason = "litigation hold, matter 2026-14"
        db.commit()

    summary = doc_ret.sweep(document.settings, sf)
    assert summary["cases"] == 1 and summary["held"] == 1
    with sf() as db:
        assert db.get(dm.Case, held_id) is not None
        assert db.get(dm.Document, held_doc) is not None   # and its evidence
        assert db.get(dm.Case, plain_id) is None


def test_a_held_cases_memos_and_runs_survive_too(monkeypatch, tmp_path):
    """The two services that own no case row read the hold list. Before this
    they could not: they filtered on `created_at` alone, so a held file's memo
    was destroyed by one service while its case survived in another."""
    from cam.services.orchestration import resolver as orch_resolver
    from cam.services.output import resolver as out_resolver
    monkeypatch.setattr(orch_resolver, "fetch_legal_holds", lambda: {"case_ids": ["c-held"]})
    monkeypatch.setattr(out_resolver, "fetch_legal_holds", lambda: {"case_ids": ["c-held"]})

    _enable(monkeypatch, output.settings, dry_run=False)
    osf = _factory(output, tmp_path, "output_hold")
    with osf() as db:
        held = opm.Cam(case_id="c-held", run_id="r1", title="Held", template_key="t",
                       created_by="analyst1", created_at=_old(), status="final")
        plain = opm.Cam(case_id="c-plain", run_id="r2", title="Plain", template_key="t",
                        created_by="analyst1", created_at=_old())
        db.add_all([held, plain])
        db.commit()
        held_id, plain_id = held.id, plain.id
    summary = out_ret.sweep(output.settings, osf)
    assert summary["cams"] == 1 and summary["held"] == 1
    with osf() as db:
        assert db.get(opm.Cam, held_id) is not None
        assert db.get(opm.Cam, plain_id) is None

    _enable(monkeypatch, orchestration.settings, dry_run=False)
    rsf = _factory(orchestration, tmp_path, "orch_hold")
    with rsf() as db:
        db.add_all([
            om.Run(case_id="c-held", template_key="t", created_by="analyst1",
                   created_at=_old()),
            om.Run(case_id="c-plain", template_key="t", created_by="analyst1",
                   created_at=_old()),
            om.Notification(username="analyst1", kind="run_complete", title="t",
                            body="b", case_id="c-held", created_at=_old()),
        ])
        db.commit()
    summary = orch_ret.sweep(orchestration.settings, rsf)
    assert summary["runs"] == 1 and summary["held"] == 1
    assert summary["notifications"] == 0        # the held case's notification stays
    with rsf() as db:
        assert {r.case_id for r in db.query(om.Run).all()} == {"c-held"}
        assert db.query(om.Notification).count() == 1


@pytest.mark.parametrize("service", ["output", "orchestration"])
def test_a_sweep_that_cannot_read_the_hold_list_deletes_nothing(monkeypatch, tmp_path,
                                                                service):
    """Not fail-open, unlike every other cross-service read in this platform.
    Everywhere else a missing input costs a worse memo; here it costs a file the
    bank was required to keep, and an empty hold list is indistinguishable from
    an unreachable one."""
    def unreachable():
        raise RuntimeError("connection refused")

    if service == "output":
        from cam.services.output import resolver as res
        monkeypatch.setattr(res, "fetch_legal_holds", unreachable)
        _enable(monkeypatch, output.settings, dry_run=False)
        sf = _factory(output, tmp_path, "output_unreachable")
        with sf() as db:
            db.add(opm.Cam(case_id="c1", run_id="r1", title="Old", template_key="t",
                           created_by="analyst1", created_at=_old()))
            db.commit()
        summary = out_ret.sweep(output.settings, sf)
        with sf() as db:
            assert db.query(opm.Cam).count() == 1
    else:
        from cam.services.orchestration import resolver as res
        monkeypatch.setattr(res, "fetch_legal_holds", unreachable)
        _enable(monkeypatch, orchestration.settings, dry_run=False)
        sf = _factory(orchestration, tmp_path, "orch_unreachable")
        with sf() as db:
            db.add(om.Run(case_id="c1", template_key="t", created_by="analyst1",
                          created_at=_old()))
            db.commit()
        summary = orch_ret.sweep(orchestration.settings, sf)
        with sf() as db:
            assert db.query(om.Run).count() == 1
    assert summary["skipped"] == "holds_unavailable"


def test_a_hold_list_that_answers_without_case_ids_is_not_an_answer(monkeypatch):
    """A 200 with the wrong shape is the dangerous case: it looks like "nothing
    is held"."""
    with pytest.raises(R.HoldsUnavailable):
        R.held_case_ids(lambda: {"holds": []})
    assert R.held_case_ids(lambda: {"case_ids": ["a", "b"]}) == {"a", "b"}


# ---- ordering: a memo's sources outlive the memo ---------------------------

def test_a_cases_documents_are_not_destroyed_while_its_memo_survives(monkeypatch,
                                                                     tmp_path):
    """The two sweeps anchor on different timestamps — `Case.created_at` and
    `Cam.created_at` — and a case is always created before its memo. So the
    documents grounding a live memo went first, leaving that memo's figure-level
    citations pointing at deleted sources."""
    from cam.services.document import resolver as doc_resolver
    _enable(monkeypatch, document.settings, dry_run=False)
    sf = _factory(document, tmp_path, "document_order")
    with sf() as db:
        cited_id, cited_doc = _add_case(db, name="Cited Co", created_at=_old(),
                                        with_doc=True)
        done_id, _ = _add_case(db, name="Finished Co", created_at=_old())
        db.commit()
    monkeypatch.setattr(doc_resolver, "fetch_cases_with_memos", lambda: {cited_id})

    summary = doc_ret.sweep(document.settings, sf)
    assert summary["cases"] == 1 and summary["deferred_pending_memo_purge"] == 1
    with sf() as db:
        assert db.get(dm.Case, cited_id) is not None
        assert db.get(dm.Document, cited_doc) is not None
        assert db.get(dm.Case, done_id) is None

    # once the memo has gone, the next sweep takes the case
    monkeypatch.setattr(doc_resolver, "fetch_cases_with_memos", lambda: set())
    doc_ret.sweep(document.settings, sf)
    with sf() as db:
        assert db.get(dm.Case, cited_id) is None


def test_the_document_sweep_declines_when_it_cannot_tell_which_memos_survive(
        monkeypatch, tmp_path):
    from cam.services.document import resolver as doc_resolver
    monkeypatch.setattr(doc_resolver, "fetch_cases_with_memos",
                        lambda: (_ for _ in ()).throw(RuntimeError("refused")))
    _enable(monkeypatch, document.settings, dry_run=False)
    sf = _factory(document, tmp_path, "document_blind")
    with sf() as db:
        _add_case(db, name="OldCo", created_at=_old(), with_doc=True)
        db.commit()
    summary = doc_ret.sweep(document.settings, sf)
    assert summary["skipped"] == "memo_index_unavailable"
    with sf() as db:
        assert db.query(dm.Case).count() == 1


# ---- the dry run says what is at stake ------------------------------------

def test_a_dry_run_distinguishes_forty_signed_memos_from_forty_abandoned_drafts(
        monkeypatch, tmp_path):
    """`{"cams": 137}` is not a report an operator can act on."""
    _enable(monkeypatch, output.settings, dry_run=True)
    sf = _factory(output, tmp_path, "output_dry")
    with sf() as db:
        for i in range(3):
            db.add(opm.Cam(case_id=f"c{i}", run_id=f"r{i}", title=f"Signed {i}",
                           template_key="t", created_by="analyst1",
                           created_at=_old(), status="final"))
        db.add(opm.Cam(case_id="c9", run_id="r9", title="Draft", template_key="t",
                       created_by="analyst1", created_at=_old(), status="draft"))
        db.commit()
    summary = out_ret.sweep(output.settings, sf)
    assert summary["cams"] == 4
    assert summary["cam_final"] == 3 and summary["cam_draft"] == 1
    with sf() as db:
        assert db.query(opm.Cam).count() == 4      # a dry run destroys nothing


# ---- the destruction is findable ------------------------------------------

def test_a_purge_is_findable_by_borrower_name_and_by_case(monkeypatch, tmp_path,
                                                          captured_audit):
    """It emitted `entity_id="*"` with counts only — no case_id, no cam_id, no
    label — so a borrower-name search returned nothing, a case filter returned
    nothing, and "when was this memo destroyed, and under what policy" was
    unanswerable. Those are the two things a person arrives at an audit trail
    holding (ADR-0029)."""
    _enable(monkeypatch, output.settings, dry_run=False)
    sf = _factory(output, tmp_path, "output_audit")
    with sf() as db:
        db.add(opm.Cam(case_id="case-77", run_id="run-77", title="CAM — Acme Steel",
                       template_key="t", created_by="analyst1", created_at=_old(),
                       status="final", finalised_by="reviewer1"))
        db.commit()
    out_ret.sweep(output.settings, sf)

    purges = [e for e in captured_audit if e["action"] == "retention.purged"]
    summary = [e for e in purges if e["entity_id"] == "*"]
    per_memo = [e for e in purges if e["entity_id"] != "*"]
    assert len(summary) == 1 and len(per_memo) == 1
    row = per_memo[0]
    assert row["entity_label"] == "CAM — Acme Steel"      # searchable by name
    assert row["case_id"] == "case-77"                     # filterable by case
    assert row["cam_id"] == row["entity_id"]
    # and under what policy, which is the other half of the question
    assert row["detail"]["retention_days"] == 30
    assert row["detail"]["status"] == "final"
    assert row["detail"]["finalised_by"] == "reviewer1"


def test_a_dry_run_records_the_scan_but_no_per_entity_destruction(monkeypatch, tmp_path,
                                                                  captured_audit):
    """A scan destroyed nothing, so there is no per-memo fact to record — and a
    row saying a memo was purged when it was not is worse than no row."""
    _enable(monkeypatch, output.settings, dry_run=True)
    sf = _factory(output, tmp_path, "output_scan")
    with sf() as db:
        db.add(opm.Cam(case_id="c1", run_id="r1", title="Old", template_key="t",
                       created_by="analyst1", created_at=_old()))
        db.commit()
    out_ret.sweep(output.settings, sf)
    scans = [e for e in captured_audit if e["action"] == "retention.scan"]
    assert len(scans) == 1 and scans[0]["entity_id"] == "*"
    assert not any(e["action"] == "retention.purged" for e in captured_audit)
