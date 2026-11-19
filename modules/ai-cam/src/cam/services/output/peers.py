"""Portfolio peers, the output service's half (ADR-0050).

A signed memo's Financial Analysis is read into one row per obligor: the latest
audited year's ratios, the party's name, its industry and that industry's sector.
Orchestration asks for the rows of an industry and its sector when a run starts,
through the one service-only route; nothing else reads them.

A memo is read once. The read runs right after it is signed and, for memos signed
before this existed or whose read failed, a few at a time before orchestration's
request is answered. A signed memo never changes, so a memo with nothing to read
is `skipped` for good; a memo whose lookups failed is `failed` and read again, up
to `MAX_ATTEMPTS` times.
"""
from __future__ import annotations

import logging

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from cam.common import peers as P
from cam.common.db import utcnow

from .models import Cam, CamSection, PeerCapture, PeerFigure, SectionVersion

log = logging.getLogger(__name__)

#: Memos read before orchestration's request is answered, newest signed first.
BACKFILL_BATCH = 25
#: Reads of one memo whose lookups keep failing, before it is left alone.
MAX_ATTEMPTS = 5


def _head_content(db, cam_id: str) -> str | None:
    """The signed text of the memo's Financial Analysis, or None without one."""
    section = db.scalar(select(CamSection).where(
        CamSection.cam_id == cam_id, CamSection.section_code == P.SECTION_CODE))
    if section is None:
        return None
    version = db.scalar(select(SectionVersion).where(
        SectionVersion.section_id == section.id,
        SectionVersion.version_no == section.current_version_no))
    return (version.content if version else "") or ""


def _sector(code: str, fetch_industry, sectors: dict[str, str]) -> str:
    if not code:
        return ""
    if code not in sectors:
        payload = fetch_industry(code) or {}
        value = payload.get("sector_code")
        sectors[code] = value if isinstance(value, str) else ""
    return sectors[code]


def capture(db, cam: Cam, *, fetch_case, fetch_industry, fetch_periods=None,
            sectors: dict[str, str] | None = None, force: bool = False) -> dict:
    """Read one signed memo into peer rows and record the read. Commits. Returns
    `{status, reason, rows, skipped}`.

    `fetch_case`, `fetch_industry` and `fetch_periods` (the periods of the facts
    behind each block, read for a year-end the text does not state) are the
    resolver's lookups, passed in so the read is tested without a network;
    `sectors` is a cache of industry -> sector shared by the reads of one batch.

    A memo already read is not read again unless `force`: two requests for peers
    at once can both find the same memo waiting, and the second finds it done.
    When both get as far as recording it, the store's key on the memo refuses
    the second record and its rows with it (`already_read`)."""
    sectors = {} if sectors is None else sectors
    record = db.get(PeerCapture, cam.id)
    if record is not None and record.status != "failed" and not force:
        return {"status": "already_read", "reason": record.status, "rows": int(record.rows or 0),
                "skipped": list(record.skipped or [])}
    if record is None:
        record = PeerCapture(cam_id=cam.id, status="failed", attempts=0)
        db.add(record)
    record.attempts = int(record.attempts or 0) + 1
    rows: list[PeerFigure] = []
    skipped: list[dict] = []
    content = _head_content(db, cam.id) if cam.status == "final" else None
    if cam.status != "final":
        outcome = ("skipped", "not_signed")
    elif content is None:
        outcome = ("skipped", "no_section")
    else:
        try:
            case = fetch_case(cam.case_id) or {}
            parties = case.get("parties") or []
            by_key = {P.party_key(p.get("name") or ""): p for p in parties}
            borrower = ((cam.placeholders or {}).get("borrower_name")
                        or case.get("borrower_name") or "")
            periods = (fetch_periods(cam.run_id, P.SECTION_CODE) or {}) if fetch_periods else {}
            readings, skipped = P.read_section(content, [p.get("name") or "" for p in parties],
                                               borrower, periods=periods)
            for reading in readings:
                party = by_key.get(reading["party_key"]) or {}
                industry = (party.get("industry_code") or "").strip() \
                    or (case.get("industry_code") or "").strip()
                rows.append(PeerFigure(
                    cam_id=cam.id, case_id=cam.case_id,
                    party_name=reading["party_name"][:256],
                    party_key=reading["party_key"][:256],
                    party_kind=(party.get("kind") or "borrower")[:16],
                    customer_ref=(party.get("customer_ref") or "").strip()[:64],
                    industry_code=industry[:64],
                    sector_code=_sector(industry, fetch_industry, sectors)[:64],
                    basis=reading["basis"], column_label=reading["column"][:128],
                    fiscal_year=int(reading["fiscal_year"]),
                    year_end_month=int(reading.get("year_end_month") or 12),
                    year_end_basis=(reading.get("year_end_basis") or "assumed")[:16],
                    currency=(reading.get("currency") or "USD")[:8],
                    figures=reading["figures"],
                    signed_at=cam.finalised_at or cam.created_at))
            outcome = (("captured", "") if rows else
                       ("skipped", (skipped[0]["reason"] if skipped else "no_figures")))
        except Exception as exc:  # a lookup was down: read again later
            log.warning("peer read of memo %s failed (%s)", cam.id, type(exc).__name__)
            db.rollback()
            record = db.get(PeerCapture, cam.id) or PeerCapture(cam_id=cam.id, attempts=0)
            record.attempts = int(record.attempts or 0) + 1
            record.status, record.reason = "failed", f"lookup_failed:{type(exc).__name__}"[:128]
            record.rows, record.skipped, record.captured_at = 0, [], utcnow()
            db.add(record)
            return _commit(db, cam, {"status": "failed", "reason": record.reason, "rows": 0,
                                     "skipped": []})
    db.execute(delete(PeerFigure).where(PeerFigure.cam_id == cam.id))
    for row in rows:
        db.add(row)
    record.status, record.reason = outcome
    record.rows, record.skipped, record.captured_at = len(rows), skipped, utcnow()
    return _commit(db, cam, {"status": record.status, "reason": record.reason,
                             "rows": len(rows), "skipped": skipped})


def _commit(db, cam: Cam, result: dict) -> dict:
    """Commit a read, or, when another request recorded this memo first, give way
    to it: its record and rows stand, and this read's are rolled back."""
    try:
        db.commit()
        return result
    except IntegrityError:
        db.rollback()
        log.info("peer read of memo %s: another request read it first", cam.id)
        return {"status": "already_read", "reason": "concurrent", "rows": 0, "skipped": []}


def pending(db, limit: int = BACKFILL_BATCH) -> list[Cam]:
    """Signed memos not yet read, or whose read failed and may be tried again,
    newest signed first."""
    done = select(PeerCapture.cam_id).where(
        (PeerCapture.status != "failed") | (PeerCapture.attempts >= MAX_ATTEMPTS))
    return list(db.scalars(
        select(Cam).where(Cam.status == "final", Cam.id.not_in(done))
        .order_by(Cam.finalised_at.desc(), Cam.created_at.desc()).limit(limit)).all())


def candidates(db, industry_code: str, sector_code: str,
               industry_codes: list[str] | None = None) -> list[dict]:
    """The rows of the latest signed memo of each borrower in the industry or the
    sector.

    With `industry_codes` (the industries the sector holds NOW, as the caller
    read the master), rows are found by industry: a memo filed under a sector its
    industry has since left is not found under it, and one whose industry has
    joined the sector is. Without them, by the sector recorded when each memo was
    read, as before.

    "Latest" is over ALL of a borrower's rows, borrowers told apart as
    `cam.common.peers.borrower_groups` tells them (customer identifier first,
    then name): a borrower whose newest memo sits in another industry is not a
    peer here on the strength of an old one."""
    codes = sorted({c for c in (industry_codes or []) if c} | ({industry_code} - {""}))
    if industry_codes:
        clause = PeerFigure.industry_code.in_(codes)
    else:
        clauses = []
        if industry_code:
            clauses.append(PeerFigure.industry_code == industry_code)
        if sector_code:
            clauses.append(PeerFigure.sector_code == sector_code)
        if not clauses:
            return []
        clause = clauses[0] if len(clauses) == 1 else (clauses[0] | clauses[1])
    found = list(db.scalars(select(PeerFigure).where(clause)).all())
    if not found:
        return []
    keys = {r.party_key for r in found} | {P.party_key(r.party_name or "") for r in found}
    refs = {r.customer_ref for r in found if r.customer_ref}
    related = PeerFigure.party_key.in_(sorted(keys))
    if refs:
        related = related | PeerFigure.customer_ref.in_(sorted(refs))
    pool = {r.id: r for r in db.scalars(select(PeerFigure).where(related)).all()}
    pool.update({r.id: r for r in found})
    # grouped on the stored time at full precision: two memos signed in the same
    # second are still told apart, as the rows' own order says
    keyed = [{"_id": r.id, "party_name": r.party_name, "customer_ref": r.customer_ref,
              "cam_id": r.cam_id,
              "signed_at": r.signed_at.isoformat() if r.signed_at else ""}
             for r in pool.values()]
    newest = {row["_id"] for row in P.latest_per_borrower(keyed)}
    return [r.to_dict() for r in sorted((r for r in found if r.id in newest),
                                        key=lambda r: r.party_name or "")]


def forget(db, cam_ids: list[str]) -> int:
    """Remove the peer rows and read records of memos that are going. No commit:
    the caller removes them with the memos, in one transaction."""
    if not cam_ids:
        return 0
    count = len(list(db.scalars(select(PeerFigure.id).where(
        PeerFigure.cam_id.in_(cam_ids))).all()))
    db.execute(delete(PeerFigure).where(PeerFigure.cam_id.in_(cam_ids)))
    db.execute(delete(PeerCapture).where(PeerCapture.cam_id.in_(cam_ids)))
    return count
