"""Audit client: every service emits events to the audit service via the
gateway. Emission is fail-open (a broken audit pipe must not take down
business flow) but failures are logged loudly for ops.
"""
from __future__ import annotations

import hashlib
import json
import logging

from .config import Settings
from .correlation import get_correlation_id
from .http import gateway_client, gateway_headers
from .security import Principal

log = logging.getLogger("cam.audit")


# The key the human-readable name of the subject travels under, INSIDE `detail`.
#
# Not as a top-level field, and that is the whole design constraint: the event's
# top-level fields are hashed (`AuditEvent.core_fields`), so adding one would
# change the expected hash of every event ever written and make `verify-chain`
# report tampering on a database nobody has touched. `detail` is already inside
# the hash, so a name put there is protected without disturbing a single existing
# link (ADR-0029).
ENTITY_LABEL_KEY = "entity_label"

# How long a label may be. It exists so a person can find an event by typing what
# they call the thing; a truncated borrower name is still findable, and an
# unbounded one is a document's whole first paragraph in an index.
MAX_LABEL = 200

# The fields an event's hash covers, in the order `AuditEvent.core_fields` gives
# them: every field of the row except its position (`seq`), the two hashes and
# the label index. Held here so the audit service, which writes the hash, and a
# reader that re-hashes one event it was served (ADR-0045) share one definition.
CORE_FIELDS = ("id", "ts", "actor", "actor_roles", "action", "entity_type", "entity_id",
               "case_id", "run_id", "cam_id", "correlation_id", "detail")


def canonical(payload: dict) -> str:
    """The exact bytes a hash is computed over: sorted keys, no spaces, and
    non-ASCII kept as itself."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def event_hash(prev_hash: str, core: dict) -> str:
    """`sha256(prev_hash + canonical(core))`, the chain's one hash (FR-F03).

    Recomputing it for an event read on its own shows only that the event still
    matches the hash stored with it. Anyone able to append can append an event
    that matches, so this is not a verification of the chain: only
    `verify-chain`, which follows every link, is.
    """
    return hashlib.sha256((prev_hash + canonical(core)).encode()).hexdigest()


def with_label(detail: dict | None, entity_label: str | None) -> dict:
    """`detail` with the searchable name folded into it.

    A function of its own because it is the whole of the decision and none of the
    plumbing: the label goes INSIDE `detail` (so the hash covers it), it is
    capped (it is a search handle, not a payload), and it never displaces a key a
    caller set itself — an emitter that already recorded a label meant something
    by it. Pure, so all three of those are testable without a network fake.
    """
    out = dict(detail or {})
    if entity_label:
        out.setdefault(ENTITY_LABEL_KEY, str(entity_label)[:MAX_LABEL])
    return out


def emit(settings: Settings, *, action: str, entity_type: str, entity_id: str,
         principal: Principal | None = None, case_id: str | None = None,
         run_id: str | None = None, cam_id: str | None = None,
         detail: dict | None = None, entity_label: str | None = None) -> None:
    """Record one event.

    `entity_label` is what a person CALLS the subject — the borrower's name, the
    document's filename, the master's key. Optional, because plenty of events
    have no name worth carrying, and captured AT EMIT TIME rather than resolved
    later on purpose: a trail searched by a name looked up today would find a
    renamed borrower under the name it has now, not the name on the memo that was
    signed. The label is a snapshot, like everything else on the row.
    """
    event = {
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "case_id": case_id,
        "run_id": run_id,
        "cam_id": cam_id,
        "detail": with_label(detail, entity_label),
        # actor of record: the human user where present, else the service
        "actor": principal.username if principal else f"svc:{settings.service_name}",
        "actor_roles": principal.roles if principal else ["service"],
        "correlation_id": get_correlation_id(),
    }
    # There is no outbox, so a lost event leaves only the warning below. It names
    # the run, case and memo by id, so a gap the run's audit check reports can
    # be matched to its line (ADR-0045); the detail is never logged.
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.post("/api/audit/events", json=event, headers=gateway_headers(settings))
            if resp.status_code >= 400:
                log.warning("audit emit failed (%s): %s %s run=%s case=%s cam=%s",
                            resp.status_code, action, entity_id, run_id, case_id, cam_id)
    except Exception as exc:  # pragma: no cover - network failure path
        log.warning("audit emit error: %s %s (%s) run=%s case=%s cam=%s",
                    action, entity_id, exc, run_id, case_id, cam_id)
