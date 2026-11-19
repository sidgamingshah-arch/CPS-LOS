"""The trail reader: what the audit service holds for one run (ADR-0045).

Two filtered reads through the gateway with this service's own token, one for
the events about the run and one for the events about its sections. Filtering
by entity keeps out the memo's `cam.*` events, which carry the run id too and
outnumber the run's own.
"""
from __future__ import annotations

from cam.common.config import Settings
from cam.common.http import gateway_client, gateway_headers, raise_for_error

from . import auditcheck

# The entity types a run's events are recorded against.
ENTITY_TYPES = ("run", "run_section")
# The audit service's largest page.
PAGE = 500
# Each page is one indexed query, so a page slower than this is an outage.
READ_TIMEOUT_SECONDS = 30.0


class TrailTooLarge(Exception):
    """The run has more events than the check reads (`auditcheck.MAX_EVENTS`)."""


def _event_shaped(event: object) -> bool:
    seq = event.get("seq") if isinstance(event, dict) else None
    return (isinstance(seq, int) and not isinstance(seq, bool)
            and isinstance(event.get("action"), str))


def fetch_run_events(settings: Settings, run_id: str) -> list[dict]:
    """Every `run.*` event the trail holds for `run_id`, once each, oldest first.

    The pages come newest first, so an event written between two reads shifts
    the next page down by one and serves its first event again. Events are kept
    by `seq`, so a shifted page neither drops one nor counts one twice. A full
    page with nothing on it not already read means the reads are not moving,
    and the reader would otherwise ask for ever.

    Raises on any failure, and raises `TrailTooLarge` once more events have been
    read for the run than the check reads, whichever service wrote them. It
    never hands back part of a trail as if it were the whole of it.
    """
    read: set[int] = set()
    events: dict[int, dict] = {}
    with gateway_client(settings, timeout=READ_TIMEOUT_SECONDS) as client:
        for entity_type in ENTITY_TYPES:
            offset = 0
            while True:
                resp = client.get("/api/audit/events", headers=gateway_headers(settings),
                                  params={"run_id": run_id, "entity_type": entity_type,
                                          "limit": PAGE, "offset": offset})
                raise_for_error(resp, "audit trail read")
                page = resp.json()["events"]
                if not isinstance(page, list) or not all(_event_shaped(e) for e in page):
                    raise ValueError("audit trail read: the answer is not a list of events")
                fresh = [e for e in page if e["seq"] not in read]
                read.update(e["seq"] for e in fresh)
                events.update((e["seq"], e) for e in fresh if e["action"].startswith("run."))
                if len(read) > auditcheck.MAX_EVENTS:
                    raise TrailTooLarge(run_id)
                if len(page) < PAGE:
                    break
                if not fresh:
                    raise ValueError("audit trail read: the pages do not advance")
                offset += PAGE
    return [events[seq] for seq in sorted(events)]
