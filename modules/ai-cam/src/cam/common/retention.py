"""Data retention / purge (data-lifecycle, NFR-08) — shared helpers.

Each service that holds case-scoped data (document, orchestration, output)
purges its OWN rows older than the retention window on a periodic background
sweep. Because every service owns a separate database (no cross-DB foreign
keys), there is no cross-service cascade — each service is authoritative for
its own purge, so a partial failure can never leave a half-deleted case behind
in another store. The audit trail is never swept: it is append-only and
hash-chained, and outliving the data it describes is the point.

Destruction is gated by two switches so it is hard to trigger by accident:
`retention_enabled` starts the sweep at all, and `retention_dry_run` (default
True) makes it only report what it WOULD delete until an operator explicitly
turns it off.

Three rules every sweep obeys, added after a review found that none of them was
in force:

1. A LEGAL HOLD exempts a transaction, its documents, its runs and its memos.
   The flag lives on the Case, in the document service, and the other two
   services read it through `held_case_ids` — a sweep that cannot reach it does
   not delete, because a hold that fails silently is worse than a sweep that
   does not run.
2. A DRY RUN says what is AT STAKE, not just how many rows. "This sweep will
   delete 137 CAMs" does not tell an operator whether any of them was signed.
3. DESTRUCTION IS FINDABLE. One audit event per purged entity, carrying the
   case id and the borrower's name, so "when was this memo destroyed and under
   what policy" is answerable by the two things a person arrives holding.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from .config import Settings
from .db import utcnow

log = logging.getLogger("cam.retention")


def enabled(settings: Settings) -> bool:
    return bool(settings.retention_enabled) and settings.retention_days > 0


def dry_run(settings: Settings) -> bool:
    return bool(settings.retention_dry_run)


class HoldsUnavailable(RuntimeError):
    """The hold list could not be read, so nothing may be destroyed.

    Deliberately not fail-open. Every other cross-service read in this platform
    fails open, because the cost of a missing input is a worse memo; here the
    cost is destroying a file a court has asked the bank to keep.
    """


def held_case_ids(fetch) -> set[str]:
    """The case ids under legal hold, via a zero-arg callable that returns the
    document service's `/api/cases/holds` payload. Raises `HoldsUnavailable`
    rather than returning an empty set: an empty set and an unreachable service
    are the same value and opposite facts."""
    try:
        payload = fetch() or {}
    except Exception as exc:  # pragma: no cover - exercised via the sweeps
        raise HoldsUnavailable(str(exc)) from exc
    ids = payload.get("case_ids")
    if ids is None:
        raise HoldsUnavailable("hold list carried no case_ids")
    return {str(i) for i in ids}


def counts_by(rows, attribute: str, prefix: str) -> dict[str, int]:
    """`{f"{prefix}_{value}": n}` — what a dry run needs to be readable. Forty
    signed memos and forty abandoned drafts are the same number and not remotely
    the same sweep."""
    out: dict[str, int] = {}
    for row in rows:
        value = getattr(row, attribute, None) or "unknown"
        out[f"{prefix}_{value}"] = out.get(f"{prefix}_{value}", 0) + 1
    return out


def cutoff(settings: Settings) -> datetime:
    """Rows created strictly before this instant are beyond the retention window."""
    return utcnow() - timedelta(days=settings.retention_days)


def install_periodic_sweep(app, settings: Settings, sweep, *, name: str) -> None:
    """Register startup/shutdown handlers that run ``sweep()`` — a zero-arg,
    synchronous callable returning a summary dict — every
    ``retention_sweep_interval_hours`` while the service is up. No-op unless
    retention is enabled, so tests and default deployments start nothing. The
    sweep runs in a worker thread (``asyncio.to_thread``) so its DB work never
    blocks the event loop."""
    state: dict = {}

    @app.on_event("startup")
    async def _start_retention() -> None:
        if not enabled(settings):
            return
        stop = asyncio.Event()
        state["stop"] = stop
        interval = max(1, int(settings.retention_sweep_interval_hours)) * 3600

        async def _loop() -> None:
            while not stop.is_set():
                try:
                    summary = await asyncio.to_thread(sweep)
                    log.info("retention sweep (%s): %s", name, summary)
                except Exception:
                    log.exception("retention sweep (%s) failed", name)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    pass

        state["task"] = asyncio.create_task(_loop())

    @app.on_event("shutdown")
    async def _stop_retention() -> None:
        stop = state.get("stop")
        task = state.get("task")
        if stop:
            stop.set()
        if task:
            try:
                await asyncio.wait_for(task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
