"""Retention purge for the output/editor service: CAM documents older than the
window and everything hanging off them — sections, their version history,
AI suggestions and the chat transcript. Anchored on ``Cam.created_at`` in the
output database; the leaf tables reach a CAM by cam_id / section_id and are
removed explicitly (no ORM cascade between these models).

A memo whose CASE is under legal hold is skipped. The flag lives on the Case, in
the document service, so this sweep reads the hold list once per run — and does
not delete at all if it cannot, because a hold that fails silently is worse than
a sweep that does not run.
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from cam.common import audit
from cam.common import retention as R

from . import peers as peer_store
from . import resolver
from .models import Cam, CamSection, ChatMessage, PeerFigure, SectionVersion, Suggestion

log = logging.getLogger(__name__)


def sweep(settings, session_factory) -> dict:
    if not R.enabled(settings):
        return {"enabled": False}
    cut = R.cutoff(settings)
    dry = R.dry_run(settings)
    try:
        held_cases = R.held_case_ids(resolver.fetch_legal_holds)
    except R.HoldsUnavailable as exc:
        log.warning("retention sweep (output) skipped: %s", exc)
        return {"enabled": True, "dry_run": dry, "skipped": "holds_unavailable"}
    with session_factory() as db:
        expired = db.scalars(select(Cam).where(Cam.created_at < cut)).all()
        held = [c for c in expired if c.case_id in held_cases]
        cams = [c for c in expired if c.case_id not in held_cases]
        cam_ids = [c.id for c in cams]
        sections = (db.scalars(select(CamSection).where(CamSection.cam_id.in_(cam_ids))).all()
                    if cam_ids else [])
        section_ids = [s.id for s in sections]
        versions = (db.scalars(select(SectionVersion)
                               .where(SectionVersion.section_id.in_(section_ids))).all()
                    if section_ids else [])
        suggestions = (db.scalars(select(Suggestion).where(Suggestion.cam_id.in_(cam_ids))).all()
                       if cam_ids else [])
        chats = (db.scalars(select(ChatMessage).where(ChatMessage.cam_id.in_(cam_ids))).all()
                 if cam_ids else [])
        # the memo's portfolio-peer rows go with it (ADR-0050)
        peer_rows = (len(db.scalars(select(PeerFigure.id)
                                    .where(PeerFigure.cam_id.in_(cam_ids))).all())
                     if cam_ids else 0)
        summary = {"enabled": True, "dry_run": dry, "cutoff": cut.isoformat(),
                   "cams": len(cams), "sections": len(sections), "versions": len(versions),
                   "suggestions": len(suggestions), "chat_messages": len(chats),
                   "peer_rows": peer_rows,
                   # "this sweep will delete 137 CAMs" does not say whether any of
                   # them was signed, which is the only question an operator has
                   **R.counts_by(cams, "status", "cam"),
                   "held": len(held)}
        purged = [{"cam_id": c.id, "case_id": c.case_id, "title": c.title,
                   "status": c.status, "finalised_by": c.finalised_by or "",
                   "finalised_at": c.finalised_at.isoformat() if c.finalised_at else None,
                   "created_at": c.created_at.isoformat()} for c in cams]
        if cam_ids and not dry:
            peer_store.forget(db, cam_ids)
            for row in (*versions, *suggestions, *chats, *sections, *cams):
                db.delete(row)
            db.commit()
        if cam_ids:
            _emit_purge(settings, summary, purged, dry)
    return summary


def _emit_purge(settings, summary: dict, purged: list[dict], dry: bool) -> None:
    """The summary, and then one event per memo.

    The summary alone carried `entity_id="*"` and counts — no case_id, no
    cam_id, no label — so "when was this memo destroyed and under what policy"
    could not be answered by a borrower name, a case filter or a cam filter.
    """
    action = "retention.scan" if dry else "retention.purged"
    audit.emit(settings, action=action, entity_type="cam", entity_id="*",
               detail={"service": "output", **summary})
    if dry:
        return  # a scan destroyed nothing; there is no per-memo fact to record
    for row in purged:
        audit.emit(settings, action=action, entity_type="cam", entity_id=row["cam_id"],
                   entity_label=row["title"], case_id=row["case_id"], cam_id=row["cam_id"],
                   detail={"service": "output", "retention_days": settings.retention_days,
                           "cutoff": summary["cutoff"], **row})
