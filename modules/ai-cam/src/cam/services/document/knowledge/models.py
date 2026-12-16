"""The knowledge base's three tables (spec §1.4), on the platform's one `Base`,
so the document service's startup `create_all` builds them.

What is NEVER here (spec §1.5): an upload's bytes, its extracted text, its
filename, and the names an admin listed for removal. The notes and the
proposal are model-written text that has already been screened, and both are
cleared when the upload is accepted or discarded, so the only model-written
text kept for long is in guide versions an admin accepted.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (JSON, DateTime, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint, text)
from sqlalchemy.orm import Mapped, mapped_column

from cam.common.db import Base, iso, new_id, utcnow

# An upload in one of these is live: the same file again is a duplicate (§2.4).
LIVE_STATUSES = ("processing", "ready", "accepted")
_LIVE_WHERE = text("status IN (%s)" % ", ".join(f"'{s}'" for s in LIVE_STATUSES))


class KnowledgeGuide(Base):
    """One running guide: the general guide, or one sector's (D-14)."""

    __tablename__ = "knowledge_guides"

    # "general" or "sector-<sector_code>"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    scope: Mapped[str] = mapped_column(String(16))               # general | sector
    sector_code: Mapped[str] = mapped_column(String(64), default="")
    # "General guide", or the sector's published name when the row was made
    name: Mapped[str] = mapped_column(String(256))
    current_version_no: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class KnowledgeGuideVersion(Base):
    """One saved state of a guide. Never updated and never deleted (D-14): a
    rollback is a new version carrying an older one's content."""

    __tablename__ = "knowledge_guide_versions"
    # what catches two accepts racing for the same number (spec §5.3)
    __table_args__ = (UniqueConstraint("guide_id", "version_no",
                                       name="uq_knowledge_guide_versions_number"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    guide_id: Mapped[str] = mapped_column(String(80), ForeignKey("knowledge_guides.id"),
                                          index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    # {"overview": str, "sections": {code: str}}, screened and normalised
    content: Mapped[dict] = mapped_column(JSON)
    # [{"code", "name"}] in template order (spec §6.4)
    sections_meta: Mapped[list] = mapped_column(JSON, default=list)
    template_key: Mapped[str] = mapped_column(String(128), default="")
    template_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # upload | finalised_memo | analyst_edits | manual_edit | rollback
    source: Mapped[str] = mapped_column(String(24))
    upload_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    upload_refs: Mapped[list] = mapped_column(JSON, default=list)
    change_note: Mapped[str] = mapped_column(Text, default="")
    # what the screen removed at this version's write, as removal records
    # (spec §1.4, §4.4); not the placeholders earlier writes left in the text
    removals: Mapped[list] = mapped_column(JSON, default=list)
    base_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str] = mapped_column(String(64))
    # of this guide rendered alone (spec §8.2)
    chars: Mapped[int] = mapped_column(Integer, default=0)
    est_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def summary(self) -> dict:
        return {"version_no": self.version_no, "source": self.source,
                "change_note": self.change_note or "",
                "upload_refs": list(self.upload_refs or []), "sha256": self.sha256,
                "chars": self.chars, "est_tokens": self.est_tokens,
                "created_by": self.created_by, "created_at": iso(self.created_at)}

    def full(self) -> dict:
        return {**self.summary(), "guide_id": self.guide_id,
                "content": dict(self.content or {}),
                "sections_meta": list(self.sections_meta or []),
                "template_key": self.template_key or "",
                "template_version": self.template_version, "upload_id": self.upload_id,
                "removals": list(self.removals or []), "base_version_no": self.base_version_no}


class KnowledgeUpload(Base):
    """One file, finalised memo or memo's analysts' edits sent in to improve a
    guide.

    `reference` ("KB-0007") is how a person names it everywhere. The bytes,
    the text, the filename and the names to remove are never written here."""

    __tablename__ = "knowledge_uploads"
    # One live upload per file. The check before the virus check cannot see a
    # request beside it, a double click say; this index can (spec §2.4 step 4).
    __table_args__ = (Index("uq_knowledge_uploads_live_sha256", "sha256", unique=True,
                            sqlite_where=_LIVE_WHERE, postgresql_where=_LIVE_WHERE),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    seq: Mapped[int] = mapped_column(Integer, unique=True)
    reference: Mapped[str] = mapped_column(String(16), unique=True)
    # past_proposal | sector_study | note | other | finalised_memo | analyst_edits
    kind: Mapped[str] = mapped_column(String(24))
    # upload | finalised_memo | analyst_edits
    source: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(String(16))           # general | sector
    sector_code: Mapped[str] = mapped_column(String(64), default="")
    # set when the scope was given as an industry
    industry_code: Mapped[str] = mapped_column(String(64), default="")
    guide_id: Mapped[str] = mapped_column(String(80), index=True)
    product: Mapped[str] = mapped_column(String(64), default="")
    country: Mapped[str] = mapped_column(String(8), default="")
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # the knowledge template the notes were written against (spec §3.5)
    template_key: Mapped[str] = mapped_column(String(128), default="")
    template_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # its sections as [{"code", "name", "purpose"}]: what the merge, the review
    # and the accepted version's sections take their names from
    template_sections: Mapped[list] = mapped_column(JSON, default=list)
    # processing | ready | accepted | discarded | failed | quarantined
    status: Mapped[str] = mapped_column(String(16), index=True)
    stage: Mapped[str] = mapped_column(String(24), default="received")
    failure_code: Mapped[str] = mapped_column(String(48), default="")
    # numbers and codes only (D-9)
    failure_detail: Mapped[dict] = mapped_column(JSON, default=dict)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    extension: Mapped[str] = mapped_column(String(8), default="")
    # counts, never the text: how many notes calls, how many characters read
    chunks: Mapped[int] = mapped_column(Integer, default=0)
    chars: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    notes_removals: Mapped[list] = mapped_column(JSON, default=list)
    proposal: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    proposal_removals: Mapped[list] = mapped_column(JSON, default=list)
    base_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # an id, never a name
    source_cam_id: Mapped[str] = mapped_column(String(36), default="")
    # for the analysts' edits: what triggered the read ("finalise" or "admin")
    # and how much was changed and sent, as counts; {} for the other sources.
    # Never the changes themselves (spec "analysts' edits" section 5.2).
    edit_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)
    decision: Mapped[str] = mapped_column(String(16), default="")   # accepted | discarded
    decision_note: Mapped[str] = mapped_column(Text, default="")
    accepted_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def summary(self, guide_name: str) -> dict:
        """The upload summary every upload route answers with (spec §2.7)."""
        return {"id": self.id, "reference": self.reference, "kind": self.kind,
                "source": self.source, "scope": self.scope,
                "sector_code": self.sector_code or "",
                "industry_code": self.industry_code or "", "guide_id": self.guide_id,
                "guide_name": guide_name, "product": self.product or "",
                "country": self.country or "", "year": self.year, "status": self.status,
                "stage": self.stage, "failure_code": self.failure_code or "",
                "failure_detail": dict(self.failure_detail or {}), "sha256": self.sha256,
                "size_bytes": self.size_bytes, "extension": self.extension or "",
                "chunks": self.chunks, "chars": self.chars,
                "base_version_no": self.base_version_no,
                "accepted_version_no": self.accepted_version_no,
                "source_cam_id": self.source_cam_id or "", "created_by": self.created_by,
                "created_at": iso(self.created_at), "updated_at": iso(self.updated_at),
                "decided_by": self.decided_by, "decided_at": iso(self.decided_at),
                "decision_note": self.decision_note or "",
                # whether its screened notes are kept, so it can be merged
                # again without the file: what a failure's sentence depends on
                "notes_available": self.notes is not None,
                "edit_summary": dict(self.edit_summary or {})}
