"""Version-lifecycle engine shared by all five masters.

draft → in_review → published (maker-checker: approver must differ from the
version's maker) with rejected/retired terminal states. Publishing retires the
previous published version. Runtime resolution honours effective-dating
(FR-A06): the published version with the highest version_no whose
effective_from is unset or in the past.
"""
from __future__ import annotations

import difflib
import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from cam.common.db import new_id, utcnow
from cam.common.errors import ApiError

from . import prompt_store
from .models import MasterItem, MasterVersion
from .schemas import is_section_prompt


def get_item(db: Session, mtype: str, key: str) -> MasterItem | None:
    return db.scalar(select(MasterItem).where(MasterItem.mtype == mtype, MasterItem.key == key))


def require_item(db: Session, mtype: str, key: str) -> MasterItem:
    item = get_item(db, mtype, key)
    if not item:
        raise ApiError.not_found(f"{mtype} '{key}'")
    return item


def item_keys(db: Session, mtype: str) -> set[str]:
    return set(db.scalars(select(MasterItem.key).where(MasterItem.mtype == mtype)).all())


def versions_of(db: Session, item: MasterItem) -> list[MasterVersion]:
    return list(db.scalars(
        select(MasterVersion).where(MasterVersion.item_id == item.id)
        .order_by(MasterVersion.version_no)
    ).all())


def get_version(db: Session, item: MasterItem, version_no: int) -> MasterVersion:
    v = db.scalar(select(MasterVersion).where(
        MasterVersion.item_id == item.id, MasterVersion.version_no == version_no))
    if not v:
        raise ApiError.not_found(f"version {version_no}")
    return v


def published_version(db: Session, item: MasterItem, at: datetime | None = None) -> MasterVersion | None:
    now = at or utcnow()
    candidates = [v for v in versions_of(db, item) if v.status == "published"
                  and (v.effective_from is None or _naive(v.effective_from) <= _naive(now))]
    return max(candidates, key=lambda v: v.version_no) if candidates else None


def _naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None)


def create_item(db: Session, mtype: str, key: str, payload: dict, change_note: str,
                created_by: str,
                effective_from: datetime | None = None) -> tuple[MasterItem, MasterVersion]:
    """`effective_from` on version 1 as well as on a later one: a bank
    configuring the product ahead of a policy change should not have to publish
    a first version early and then supersede it on the day."""
    if get_item(db, mtype, key):
        raise ApiError.conflict(f"{mtype} '{key}' already exists")
    item = MasterItem(id=new_id(), mtype=mtype, key=key)
    db.add(item)
    version = MasterVersion(id=new_id(), item_id=item.id, version_no=1, status="draft",
                            payload=payload, change_note=change_note, created_by=created_by,
                            effective_from=effective_from)
    db.add(version)
    db.flush()
    return item, version


def add_version(db: Session, item: MasterItem, payload: dict, change_note: str,
                created_by: str, effective_from: datetime | None = None) -> MasterVersion:
    latest = max((v.version_no for v in versions_of(db, item)), default=0)
    version = MasterVersion(id=new_id(), item_id=item.id, version_no=latest + 1, status="draft",
                            payload=payload, change_note=change_note, created_by=created_by,
                            effective_from=effective_from)
    db.add(version)
    db.flush()
    return version


def submit(db: Session, version: MasterVersion, by: str) -> MasterVersion:
    if version.status != "draft":
        raise ApiError.conflict(f"only draft versions can be submitted (status={version.status})")
    version.status = "in_review"
    version.submitted_by = by
    version.submitted_at = utcnow()
    return version


def approve(db: Session, item: MasterItem, version: MasterVersion, by: str) -> MasterVersion:
    if version.status != "in_review":
        raise ApiError.conflict(f"only in_review versions can be approved (status={version.status})")
    if by in (version.created_by, version.submitted_by):
        # FR-A03: maker-checker — a second admin must approve
        raise ApiError(409, "maker_checker_violation",
                       "approver must be a different admin than the maker")
    now = utcnow()
    version.status = "published"
    version.approved_by = by
    version.approved_at = now
    # Effective-dating (FR-A06): retire the previously-effective version only when
    # the new one is effective NOW. For a future-dated approval we leave the
    # current version published so there is no gap with no resolvable version —
    # published_version() selects the highest-version EFFECTIVE one, so the new
    # version takes over automatically once effective_from arrives. On an
    # effective-now publish we also retire any shadowed published rows so repeated
    # future-dating can't accumulate stale "published" versions.
    effective_now = version.effective_from is None or _naive(version.effective_from) <= _naive(now)
    if effective_now:
        for other in versions_of(db, item):
            if other.version_no != version.version_no and other.status == "published":
                other.status = "retired"
    # Opik is the system-of-record for section-prompt content: on publish, write
    # the approved text to Opik and stamp the returned reference on the version's
    # PROVENANCE (system metadata, kept out of the validated business payload so it
    # never affects schema validation or export/import). Fail-open (local ref) so
    # publishing never depends on Opik being reachable.
    if item.mtype == "prompt" and is_section_prompt(item.key):
        ref = prompt_store.publish(item.key, (version.payload or {}).get("prompt_text", ""),
                                   version.version_no)
        version.provenance = {**(version.provenance or {}), "opik": ref}
    return version


def reject(db: Session, version: MasterVersion, by: str, reason: str) -> MasterVersion:
    if version.status != "in_review":
        raise ApiError.conflict(f"only in_review versions can be rejected (status={version.status})")
    version.status = "rejected"
    version.approved_by = by  # decision-maker of record
    version.approved_at = utcnow()
    version.rejected_reason = reason
    return version


def request_retire(db: Session, item: MasterItem, version: MasterVersion, by: str,
                   reason: str) -> MasterVersion:
    """Propose withdrawing a master from service.

    Retiring the ITEM is different from superseding it: publishing a new version
    leaves something resolvable, and this leaves nothing. That is the point — a
    doctype the bank no longer accepts, a template it has replaced — and it is
    also why it goes through maker-checker rather than being a delete. There is
    deliberately no delete: the versions stay readable so a memo generated last
    year can still be explained.
    """
    if version.status != "published":
        raise ApiError.conflict(
            f"only a published version can be retired (status={version.status})")
    if version.retire_requested_by:
        raise ApiError.conflict(
            f"retirement already proposed by {version.retire_requested_by}")
    version.retire_requested_by = by
    version.retire_requested_at = utcnow()
    version.retire_reason = reason
    return version


def approve_retire(db: Session, item: MasterItem, version: MasterVersion,
                   by: str) -> MasterVersion:
    """Withdraw it. Approver must differ from the proposer — the same rule
    publishing follows, for the same reason: one admin must not be able to remove
    a control on their own."""
    if not version.retire_requested_by:
        raise ApiError.conflict("no retirement has been proposed for this version")
    if version.status != "published":
        raise ApiError.conflict(
            f"only a published version can be retired (status={version.status})")
    if by == version.retire_requested_by:
        raise ApiError(409, "maker_checker_violation",
                       "the approver of a retirement must be a different admin "
                       "than the admin who proposed it")
    version.status = "retired"
    version.approved_by = by
    version.approved_at = utcnow()
    return version


def cancel_retire(db: Session, version: MasterVersion) -> MasterVersion:
    """Withdraw the PROPOSAL, leaving the master in service."""
    if not version.retire_requested_by:
        raise ApiError.conflict("no retirement has been proposed for this version")
    version.retire_requested_by = None
    version.retire_requested_at = None
    version.retire_reason = None
    return version


def rollback(db: Session, item: MasterItem, source: MasterVersion, by: str) -> MasterVersion:
    """One-click rollback (FR-A03): clone an older version's payload into a new
    draft, which then walks the normal maker-checker path."""
    return add_version(db, item, dict(source.payload),
                       f"rollback to v{source.version_no}", by)


def canonical(payload: dict) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False)


def diff_versions(a: MasterVersion, b: MasterVersion) -> str:
    return "\n".join(difflib.unified_diff(
        canonical(a.payload).splitlines(), canonical(b.payload).splitlines(),
        fromfile=f"v{a.version_no}", tofile=f"v{b.version_no}", lineterm=""))
