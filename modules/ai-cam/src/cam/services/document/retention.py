"""Retention purge for the document service.

The Case is the retention anchor (it is created first, so its ``created_at`` is
the earliest timestamp in a case's life). A sweep removes every case older than
the window together with its documents — and, via the Document ORM cascade,
their tags and retrieval chunks — plus the binaries/extracts in the blob store
and any Azure Search entries.

Two exemptions, both added after a review:

* A case under LEGAL HOLD is skipped. The flag is on the Case row, so this
  sweep reads it directly.
* A case whose MEMOS STILL EXIST is skipped. This sweep anchors on
  ``Case.created_at`` and the output service's anchors on ``Cam.created_at``,
  and a case is always created before its memo — so the documents grounding a
  live memo were destroyed first, leaving that memo's figure-level citations
  pointing at deleted sources. The memo goes on the sweep before its case does.
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from cam.common import audit
from cam.common import retention as R

from . import azure_search, resolver, vaf
from .models import Case, Document

log = logging.getLogger(__name__)


def sweep(settings, session_factory) -> dict:
    """Purge expired cases and their documents. Returns a summary dict; when
    ``retention_dry_run`` it reports what it would delete and changes nothing."""
    if not R.enabled(settings):
        return {"enabled": False}
    cut = R.cutoff(settings)
    dry = R.dry_run(settings)
    try:
        live_memo_cases = resolver.fetch_cases_with_memos()
    except Exception as exc:
        # Same reasoning as an unreachable hold list: destroying a live memo's
        # sources is not a recoverable outcome, so the sweep declines.
        log.warning("retention sweep (document) skipped: %s", exc)
        return {"enabled": True, "dry_run": dry, "skipped": "memo_index_unavailable"}
    with session_factory() as db:
        expired = db.scalars(select(Case).where(Case.created_at < cut)).all()
        held = [c for c in expired if c.legal_hold]
        deferred = [c for c in expired
                    if not c.legal_hold and c.id in live_memo_cases]
        cases = [c for c in expired
                 if not c.legal_hold and c.id not in live_memo_cases]
        case_ids = [c.id for c in cases]
        docs = (db.scalars(select(Document).where(Document.case_id.in_(case_ids))).all()
                if case_ids else [])
        summary = {"enabled": True, "dry_run": dry, "cutoff": cut.isoformat(),
                   "cases": len(cases), "documents": len(docs),
                   # what is AT STAKE, not only how many rows
                   **R.counts_by(cases, "status", "case"),
                   # and what was spared, so a sweep that deletes nothing says why
                   "held": len(held),
                   "deferred_pending_memo_purge": len(deferred)}
        purged = [{"case_id": c.id, "borrower_name": c.borrower_name,
                   "status": c.status, "created_at": c.created_at.isoformat()}
                  for c in cases]
        if case_ids and not dry:
            doc_ids = [d.id for d in docs]
            for doc in docs:
                vaf.remove_stored_files(doc)   # blob + text extract
                db.delete(doc)                 # cascades tags + chunks
            for case in cases:
                db.delete(case)
            db.commit()
            if azure_search.enabled():
                for doc_id in doc_ids:
                    azure_search.delete_document(doc_id)  # fail-open
        if case_ids:
            _emit_purge(settings, summary, purged, dry)
    return summary


def _emit_purge(settings, summary: dict, purged: list[dict], dry: bool) -> None:
    """The summary, and then one event per case.

    The summary alone carried `entity_id="*"` and counts — so a borrower-name
    search returned nothing, a `case_id` filter returned nothing, and "when was
    this file destroyed, and under what policy" was unanswerable. Those are the
    only two things a person arrives at an audit trail holding.
    """
    action = "retention.scan" if dry else "retention.purged"
    audit.emit(settings, action=action, entity_type="case", entity_id="*",
               detail={"service": "document", **summary})
    if dry:
        return  # a scan destroyed nothing; there is no per-case fact to record
    for row in purged:
        audit.emit(settings, action=action, entity_type="case",
                   entity_id=row["case_id"], entity_label=row["borrower_name"],
                   case_id=row["case_id"],
                   detail={"service": "document", "retention_days": settings.retention_days,
                           "cutoff": summary["cutoff"], **row})
