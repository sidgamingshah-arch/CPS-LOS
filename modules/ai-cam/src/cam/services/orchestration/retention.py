"""Retention purge for the orchestration service: runs, their section-job queue
rows, and notifications older than the window. Anchored on each row's own
``created_at`` in the orchestration database (SectionJob has no created_at, so
it is purged by its parent run).

A run whose CASE is under legal hold is skipped, and so is a notification about
it. The flag lives on the Case, in the document service, so this sweep reads the
hold list once per run — and does not delete at all if it cannot.
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from cam.common import audit
from cam.common import retention as R

from . import resolver
from .models import Notification, Run, SectionJob

log = logging.getLogger(__name__)


def sweep(settings, session_factory) -> dict:
    if not R.enabled(settings):
        return {"enabled": False}
    cut = R.cutoff(settings)
    dry = R.dry_run(settings)
    try:
        held_cases = R.held_case_ids(resolver.fetch_legal_holds)
    except R.HoldsUnavailable as exc:
        log.warning("retention sweep (orchestration) skipped: %s", exc)
        return {"enabled": True, "dry_run": dry, "skipped": "holds_unavailable"}
    with session_factory() as db:
        expired = db.scalars(select(Run).where(Run.created_at < cut)).all()
        held = [r for r in expired if r.case_id in held_cases]
        runs = [r for r in expired if r.case_id not in held_cases]
        run_ids = [r.id for r in runs]
        jobs = (db.scalars(select(SectionJob).where(SectionJob.run_id.in_(run_ids))).all()
                if run_ids else [])
        notes = [n for n in db.scalars(
            select(Notification).where(Notification.created_at < cut)).all()
            if n.case_id not in held_cases]
        summary = {"enabled": True, "dry_run": dry, "cutoff": cut.isoformat(),
                   "runs": len(runs), "section_jobs": len(jobs), "notifications": len(notes),
                   **R.counts_by(runs, "status", "run"),
                   "held": len(held)}
        purged = [{"run_id": r.id, "case_id": r.case_id, "borrower_name": r.borrower_name,
                   "status": r.status, "cam_id": r.cam_id or "",
                   "created_at": r.created_at.isoformat()} for r in runs]
        if not dry and (run_ids or notes):
            for job in jobs:
                db.delete(job)
            for run in runs:
                db.delete(run)
            for note in notes:
                db.delete(note)
            db.commit()
        if run_ids or notes:
            _emit_purge(settings, summary, purged, dry)
    return summary


def _emit_purge(settings, summary: dict, purged: list[dict], dry: bool) -> None:
    """The summary, and then one event per run — see the note in the output
    service's sweep: a destruction recorded as `entity_id="*"` with counts is a
    destruction no search can find."""
    action = "retention.scan" if dry else "retention.purged"
    audit.emit(settings, action=action, entity_type="run", entity_id="*",
               detail={"service": "orchestration", **summary})
    if dry:
        return
    for row in purged:
        audit.emit(settings, action=action, entity_type="run", entity_id=row["run_id"],
                   entity_label=row["borrower_name"], case_id=row["case_id"],
                   run_id=row["run_id"],
                   detail={"service": "orchestration",
                           "retention_days": settings.retention_days,
                           "cutoff": summary["cutoff"], **row})
