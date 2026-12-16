from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cam.common.db import Base, iso, new_id, utcnow


class AuditEvent(Base):
    """Append-only, hash-chained event record (FR-F01..F03).

    ``hash = sha256(prev_hash + canonical_json(core_fields))`` makes silent
    tampering detectable (GET /api/audit/verify-chain). There are no UPDATE or
    DELETE code paths on this table anywhere in the platform.
    """

    __tablename__ = "audit_events"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, default=new_id)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(64), index=True)
    actor_roles: Mapped[list] = mapped_column(JSON, default=list)
    action: Mapped[str] = mapped_column(String(64), index=True)
    entity_type: Mapped[str] = mapped_column(String(64), index=True)
    # 128, not 64 (ADR-0045). A section's events are recorded under
    # `run_id:section_code`, 36 + 1 + up to 80 characters, and a bank's master
    # keys run to 80. At 64, PostgreSQL refused every event for the shipped
    # `p1_security_collateral_summary` section at ingest, and the emit is
    # fail-open, so they were lost in silence. Widened at startup on a database
    # created before this (common.db.widen_columns); the hash covers the value,
    # not the width, so no stored event changes.
    entity_id: Mapped[str] = mapped_column(String(128), index=True)
    case_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    cam_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    correlation_id: Mapped[str] = mapped_column(String(64), default="")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    hash: Mapped[str] = mapped_column(String(64), default="")
    # What a person CALLS the subject, indexed so the trail can be searched by it
    # (ADR-0029). This column is an INDEX, not the record: the authoritative copy
    # is `detail["entity_label"]`, which is inside `core_fields` and therefore
    # inside the hash. Adding a hashed top-level field would change the expected
    # hash of every event ever written and make `verify-chain` report tampering on
    # an untouched database — so the searchable copy lives out here and the
    # protected one lives in `detail`. Kept out of `core_fields` and out of
    # `to_dict` for the same reason: a reader takes the label from `detail`, so
    # what they read is always the protected copy.
    entity_label: Mapped[str] = mapped_column(String(200), default="", index=True)

    def core_fields(self) -> dict:
        return {
            "id": self.id, "ts": iso(self.ts), "actor": self.actor,
            "actor_roles": list(self.actor_roles or []), "action": self.action,
            "entity_type": self.entity_type, "entity_id": self.entity_id,
            "case_id": self.case_id, "run_id": self.run_id, "cam_id": self.cam_id,
            "correlation_id": self.correlation_id, "detail": self.detail or {},
        }

    def to_dict(self) -> dict:
        return {"seq": self.seq, **self.core_fields(),
                "prev_hash": self.prev_hash, "hash": self.hash}
