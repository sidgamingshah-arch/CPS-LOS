"""What a recorded failure may say: ids and codes, never text (D-9, ADR-0043).

A provider's error message is somebody else's prose. It can quote the prompt it
refused, echo a request back, or name an internal host, and once it is in a job
row or a hash-chained audit event it cannot be taken out again. So the facts a
failure event carries are built here, from fields that are each checked against
a closed shape, and the exception's own text is never one of them.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

from .errors import ApiError

# Request ids and model names, as a provider hands them back. Anything outside
# this is dropped rather than cleaned: a "cleaned" id is an id nobody issued.
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]*")
MAX_ID_CHARS = 128
# Error codes, the provider's machine-readable reason ("overloaded_error").
_SAFE_CODE = re.compile(r"[A-Za-z0-9_.-]{1,64}")

# Why a model call failed, as genai's retry point classifies it. A closed set,
# so a `reason` read back from another service's error envelope can be checked.
REASONS = ("status", "timeout", "connection", "refusal", "unreadable", "mismatch",
           "stopped", "cut_off")

# The keys of the `upstream` block, in the order an event shows them.
UPSTREAM_KEYS = ("reason", "status", "code", "attempts", "request_id")


def safe_id(value: object) -> str | None:
    """`value` if it is an ASCII id or model name of at most 128 characters,
    else None."""
    if (not isinstance(value, str) or len(value) > MAX_ID_CHARS or not value.isascii()
            or not _SAFE_ID.fullmatch(value)):
        return None
    return value


def safe_code(value: object) -> str | None:
    """`value` if it is a short ASCII error code, else None."""
    if not isinstance(value, str) or not value.isascii() or not _SAFE_CODE.fullmatch(value):
        return None
    return value


def _whole(value: object) -> int | None:
    # bool is an int, and `true` is not a count
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def upstream_fields(details: object) -> dict | None:
    """The model call's own facts out of an error's `details`, or None when the
    details are not those genai's retry point writes. Each field is re-checked:
    the envelope crossed a service boundary, and a field that fails its shape is
    recorded as unknown rather than quoted."""
    if not isinstance(details, Mapping):
        return None
    reason, attempts = details.get("reason"), _whole(details.get("attempts"))
    if reason not in REASONS or attempts is None:
        return None
    return {"reason": reason, "status": _whole(details.get("status")),
            "code": safe_code(details.get("code")), "attempts": attempts,
            "request_id": safe_id(details.get("request_id"))}


def _field(job: object, name: str) -> object:
    return job.get(name) if isinstance(job, Mapping) else getattr(job, name, None)


def failure_fields(exc: BaseException | None = None, *, job: object = None,
                   cause: str) -> dict:
    """The keys a failure event carries about what failed, and never its text.

    `cause` is "exception" or "lease_expired". `job` is a SectionJob or a row
    with the same names; its `attempts` is reported as `claims`, because that is
    what it counts, and the model call's own attempts sit inside `upstream`.
    """
    out: dict = {}
    if job is not None:
        out["job_id"] = _field(job, "id")
        out["kind"] = _field(job, "kind")
    out["cause"] = cause
    if job is not None:
        out["claims"] = _field(job, "attempts")
    if exc is not None:
        out["error_type"] = type(exc).__name__
        upstream = upstream_fields(exc.details) if isinstance(exc, ApiError) else None
        if upstream:
            out["upstream"] = upstream
    return out
