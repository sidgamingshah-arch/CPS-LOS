"""One table of limits (ADR-0046).

Every number an operator or a business admin can set, with the range it must
lie in, held once. A deployment value outside its row stops the service at
startup; an admin value outside it is refused on write with a 422; a stored
value found out of range where it is used is clamped into its row there, and
the clamp is recorded (D-7). Nothing is clamped where it is written.

The numbers inside master payloads (a table's row count, a validity period, a
query's recency window) are bounded by their own schemas in
`master_config/schemas.py`, which every write path already runs; they are not
repeated here.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

# The gateway's cut-off for any hop it proxies; gateway/main.py waits exactly
# this. Held here so the call deadline's rule can name it without importing the
# gateway, which builds an app on import.
PROXY_TIMEOUT_SECONDS = 180.0
# Its cut-off for the model plane (/api/genai), which only services call: a
# model call may run to its whole deadline, up to 30 minutes (D-23).
MODEL_PROXY_TIMEOUT_SECONDS = 1830.0
# What genai needs between a model call's deadline and that cut-off to send its
# answer back (ADR-0043).
DEADLINE_SLACK_SECONDS = 15.0


class ConfigurationOutOfRange(RuntimeError):
    """Refusal to start on a value outside its limit."""


@dataclass(frozen=True)
class Limit:
    """The range one setting must lie in.

    `lo` or `hi` None leaves that side open. `whole` is a whole-number setting.
    `new` marks a bound this table introduced; every other bound was enforced
    somewhere before it, and carries over unchanged. `default` is what an
    env-only variable reads as while it is unset.
    """
    lo: float | None
    hi: float | None
    whole: bool = True
    new: bool = False
    default: float | None = None

    def allowed(self) -> str:
        """The range in words, as a refusal states it."""
        if self.lo is not None and self.hi is not None:
            return f"{_number(self.lo)} to {_number(self.hi)}"
        if self.lo is not None:
            return f"at least {_number(self.lo)}"
        return f"at most {_number(self.hi)}"


# Bounds a deployment default and an admin setting share: one row for both.
_RAG_TOP_K = Limit(1, 50)
_WORKER_CONCURRENCY = Limit(1, 64)
_MAX_CONCURRENT_RUNS = Limit(1, 64)
_TEMPERATURE = Limit(0, 2, whole=False)
# 0 is no ceiling: the model's own maximum (D-23). The top is far above any
# model's longest reply; it only refuses a number that cannot be one.
_MAX_TOKENS = Limit(0, 1_000_000)
_EMBED_DIM = Limit(16, 8192)
# A model call's whole time, every retry included (ADR-0043), and one attempt's.
# The timeout's ceiling is the deadline's own maximum: an attempt never outlives
# the deadline, so a longer timeout is a number that buys no longer wait. It was
# 600 on the LLM endpoint form.
_DEADLINE = Limit(10, 1800, whole=False, new=True)
_TIMEOUT = Limit(1, 1800, whole=False)
# Document text per model call, in characters: a run's master setting, and the
# chat's fallback when orchestration does not answer. The reading pass cuts a
# longer document into parts of this size.
# The top is above what any model's window holds (1M tokens is about 3M
# characters); a run's budget is the model's window, not this (D-23).
_GROUNDING_BUDGET = Limit(20_000, 10_000_000, new=True)

# Every int and float field of `Settings`, by field name; the variable is
# CAM_ and the name in capitals.
SETTINGS: dict[str, Limit] = {
    "jwt_ttl_minutes": Limit(1, 1440, new=True),
    "genai_temperature": _TEMPERATURE,
    "genai_timeout_seconds": _TIMEOUT,
    "genai_deadline_seconds": _DEADLINE,
    # 1 is how an operator switches retries off
    "genai_max_attempts": Limit(1, 8, new=True),
    # PDFs sent as the file itself (D-25): what one model request may carry.
    # 500 MB is above every provider's request limit; 600 pages is Claude's.
    "document_objects_max_request_mb": Limit(1, 500, new=True),
    "document_objects_max_pages": Limit(1, 600, new=True),
    "document_objects_max_files": Limit(1, 100, new=True),
    # a page's picture, in tokens: Claude's largest is 4,784
    "document_objects_page_tokens": Limit(100, 20_000, new=True),
    "genai_embed_dim": _EMBED_DIM,
    # read by no run: every run takes the business admin's setting of the name
    "rag_top_k": _RAG_TOP_K,
    "rag_chunk_size": Limit(100, 20000, new=True),
    "rag_chunk_overlap": Limit(0, 10000, new=True),
    "rag_max_chunks": Limit(1, 100000, new=True),
    # 0 or less switches purging off (ADR-0035), so only the top is bounded
    "retention_days": Limit(None, 36500, new=True),
    "retention_sweep_interval_hours": Limit(1, 8760, new=True),
    "connector_timeout_seconds": Limit(1, 120, whole=False, new=True),
    # the most one of a prompt's own queries may ask for (ExternalQuery.max_items)
    "connector_max_items": Limit(1, 20, new=True),
    # 0 is no cap, the shipped default
    "connector_max_queries_per_run": Limit(0, 1000, new=True),
    "retrieval_timeout_seconds": Limit(1, 120, whole=False, new=True),
    "retrieval_max_document_mb": Limit(1, 500, new=True),
    # the shipped politeness floor between two requests to one host
    "retrieval_min_host_interval_seconds": Limit(1, 60, whole=False, new=True),
    "retrieval_terms_reread_days": Limit(1, 3650, new=True),
    # the range the terms reader clamped it to where it read it
    "retrieval_terms_model_floor": Limit(0.5, 1, whole=False),
    # the range the EDINET feed refused to work outside
    "retrieval_edinet_scan_days": Limit(1, 550),
    # 0 keeps every receipt, the shipped default
    "retrieval_receipt_retention_days": Limit(0, 36500, new=True),
    # the ceiling a lookup's own `max_reports` has
    "retrieval_industry_min_reports": Limit(1, 20, new=True),
    # the document validity master's longest period
    "retrieval_industry_max_age_years": Limit(1, 10, new=True),
    "retrieval_industry_queries": Limit(1, 10, new=True),
    "retrieval_industry_max_candidates": Limit(1, 50, new=True),
    "ocr_timeout_seconds": Limit(1, 300, whole=False, new=True),
    "ocr_poll_max_seconds": Limit(1, 600, whole=False, new=True),
    "av_icap_port": Limit(1, 65535, new=True),
    "av_icap_timeout_seconds": Limit(1, 300, whole=False, new=True),
    "max_upload_mb": Limit(1, 500, new=True),
    # a negative window is read as 0, as config.py documents, so only the top
    # is bounded
    "document_validity_warning_days": Limit(None, 3650, new=True),
    "max_extract_chars": Limit(10000, 50_000_000, new=True),
    # the chat path's budget when orchestration does not answer
    "grounding_budget_chars": _GROUNDING_BUDGET,
    "xlsx_max_rows_per_sheet": Limit(1_000, 1_000_000, new=True),
    "knowledge_block_timeout_seconds": Limit(1, 30, whole=False, new=True),
    # the notes route takes at most 30000 characters a call
    # (assembly.KNOWLEDGE_NOTES_MAX_CHARS)
    "knowledge_chunk_chars": Limit(2000, 30000, new=True),
    "knowledge_max_upload_mb": Limit(1, 500, new=True),
    "knowledge_edits_min_words": Limit(1, 5000, new=True),
    "worker_concurrency": _WORKER_CONCURRENCY,
    "worker_pool_size": Limit(1, 64, new=True),
    "max_concurrent_runs": _MAX_CONCURRENT_RUNS,
    "max_active_runs_per_user": Limit(1, 64, new=True),
    "smtp_port": Limit(1, 65535, new=True),
    "smtp_timeout_seconds": Limit(1, 300, new=True),
}

# The numbers a service reads straight from the environment, at import, by
# variable name (`env_number`).
ENV_ONLY: dict[str, Limit] = {
    "CAM_GATEWAY_RATE_LIMIT_PER_MINUTE": Limit(10, 100000, new=True, default=300),
    "CAM_GATEWAY_SERVICE_RATE_LIMIT_PER_MINUTE": Limit(10, 1_000_000, new=True, default=6000),
    "CAM_JOB_LEASE_SECONDS": Limit(60, 7200, new=True, default=600),
    # set, at most a third of the lease (`env_problems`); unset, a third of the
    # lease and at most 60 (`heartbeat_default`), which the shipped lease makes 60
    "CAM_JOB_HEARTBEAT_SECONDS": Limit(1, 1200, new=True, default=60),
    "CAM_MAX_SECTION_ATTEMPTS": Limit(1, 10, new=True, default=3),
    # 0 is what a synchronous drain passes: no grace at all
    "CAM_BLOCKED_RUN_GRACE_SECONDS": Limit(0, 3600, new=True, default=120),
    "CAM_TAGGING_CACHE_TTL_SECONDS": Limit(0, 3600, whole=False, new=True, default=60.0),
}

# The business admin's numeric settings (`SettingsPatch`).
MASTER: dict[str, Limit] = {
    "tagging_confidence_threshold": Limit(0, 1, whole=False),
    "agent_revision_limit": Limit(0, 3),
    "worker_concurrency": _WORKER_CONCURRENCY,
    "max_concurrent_runs": _MAX_CONCURRENT_RUNS,
    "rag_top_k": _RAG_TOP_K,
    "grounding_budget_chars": _GROUNDING_BUDGET,
    # the most facts one model call is given; genai's own cap is the ceiling
    "grounding_max_facts": Limit(20, 1_000, new=True),
    # the most facts the reading pass's first call on a part asks of a section
    "reading_facts_per_section": Limit(5, 80, new=True),
}

# The LLM endpoint's numeric settings (`LlmConfigPatch`), each the bound of the
# deployment default it overrides. The timeout is also held to this
# deployment's own deadline where it is written.
LLM: dict[str, Limit] = {
    "genai_temperature": _TEMPERATURE,
    "genai_timeout_seconds": _TIMEOUT,
    "genai_embed_dim": _EMBED_DIM,
}

# One call's own model overrides, from a prompt master or a generate request
# (both `ModelOverrides`). A call's temperature stays under the provider-wide
# one: the Anthropic path sends only this value.
OVERRIDES: dict[str, Limit] = {
    "temperature": Limit(0, 1, whole=False),
    "max_tokens": _MAX_TOKENS,
}

# The snapshotted settings a run's work reads as numbers, with what it falls
# back to: the shipped default.
RUN_SETTINGS: dict[str, int] = {"agent_revision_limit": 1, "rag_top_k": 6,
                                "grounding_budget_chars": 200_000, "grounding_max_facts": 120,
                                "reading_facts_per_section": 12}
# The snapshotted switches a run's work reads, with what each falls back to
# when a snapshot taken before it existed lacks it. A switch has no range.
RUN_SWITCHES: dict[str, bool] = {"reading_reuse_enabled": True}
# The worker has always read a falsy top-k as unset (`int(x or 6)`), so a
# stored 0 is applied as the fallback, not as the floor of 1.
_FALSY_IS_UNSET = ("rag_top_k",)

# Why a value is outside its row. The bundle import adds the codes of the
# settings that are not numbers.
PROBLEMS = ("below_min", "above_max", "not_a_number", "not_a_whole_number", "not_finite",
            "no_value")

# Reasons a stored value is recorded by its type alone: what it holds is not a
# number and is never copied onto a run or the trail.
_UNRECORDED = ("not_a_number", "not_finite", "no_value")
# Reasons a number is changed to the bound it passed.
_OUT_OF_RANGE = ("below_min", "above_max")

# How the settings save reads a value before any bound: pydantic's lax
# coercion, as `SettingsPatch` applies it. A numeric string is its number, and a
# whole-number setting takes a float only when it is integral. By `Limit.whole`.
_SAVED_AS = {True: TypeAdapter(int),
             False: TypeAdapter(Annotated[float, Field(allow_inf_nan=False)])}
# The save's refusals of a number of the wrong kind, by the reason they are
# recorded with; it refuses anything else as not a number at all
_NOT_SAVED = {"int_from_float": "not_a_whole_number", "finite_number": "not_finite"}


def field(table: dict[str, Limit], name: str):
    """A write model's field for `table[name]`: None by default, and refused
    outside the row with a 422. A number that is not finite is refused too."""
    row = table[name]
    finite = {} if row.whole else {"allow_inf_nan": False}
    return Field(default=None, ge=row.lo, le=row.hi, **finite)


def problem(limit: Limit, value) -> str | None:
    """Why `value` is outside `limit`, or None when it is inside.

    Strict: `True` and "3" are not numbers here. This is how the startup check
    reads a value, and how a clamp reads a number. A stored value is read first
    as the settings save reads it (`coerced`), with the lax coercion its write
    model applies before its bounds."""
    if value is None:
        return "no_value"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "not_a_number"
    if isinstance(value, float) and not math.isfinite(value):
        return "not_finite"
    if limit.whole and isinstance(value, float) and not value.is_integer():
        return "not_a_whole_number"
    if limit.lo is not None and value < limit.lo:
        return "below_min"
    if limit.hi is not None and value > limit.hi:
        return "above_max"
    return None


def clamp(limit: Limit, value, fallback):
    """`value` held to `limit`, with the reason it was changed: the value itself
    and None when it is inside, the bound it passed when it is a number out of
    range, and `fallback` when it is not a number at all."""
    reason = problem(limit, value)
    if reason is None:
        return value, None
    if reason in _OUT_OF_RANGE:
        bound = limit.lo if reason == "below_min" else limit.hi
        return (int(bound) if limit.whole else float(bound)), reason
    return fallback, reason


def coerced(limit: Limit, value):
    """`value` as the settings save would store it, before any bound, and None;
    or None and why it is not a number of `limit`'s kind.

    How a stored value is read where it is used: a legacy "2" is the 2 the save
    would have stored, where a strict reading took it for garbage, and a 7.9
    for a whole number is refused as the save refuses it, never cut to 7."""
    if value is None:
        return None, "no_value"
    try:
        return _SAVED_AS[limit.whole].validate_python(value), None
    except ValidationError as error:
        return None, _NOT_SAVED.get(error.errors()[0]["type"], "not_a_number")


def clamp_stored(limit: Limit, value, fallback):
    """A stored value as its reader uses it, with the reason it was changed:
    read as the save reads it (`coerced`), then held to `limit` (`clamp`), and
    `fallback` when it does not read as a number. The number and None when it
    is inside."""
    number, reason = coerced(limit, value)
    if reason is not None:
        return fallback, reason
    return clamp(limit, number, fallback)


def _stored(key: str, value, number, reason: str) -> dict:
    """What a record says was stored: the number as the save reads it, or, for
    a value that is not one, its type alone."""
    if reason in _UNRECORDED:
        return {"key": key, "stored": None, "stored_type": _json_type(value)}
    return {"key": key, "stored": value if number is None else number}


def clamp_run_setting(key: str, value) -> tuple[object, dict | None]:
    """One run setting as a run uses it, and the record of its clamp, or None
    when it was used as the save would have stored it."""
    fallback = RUN_SETTINGS[key]
    number, reason = coerced(MASTER[key], value)
    applied = fallback
    if reason is None:
        applied, reason = clamp(MASTER[key], number, fallback)
        if reason is None:
            return number, None
        if key in _FALSY_IS_UNSET and not number:
            applied = fallback
    return applied, {**_stored(key, value, number, reason), "applied": applied,
                     "reason": reason}


def clamp_run_settings(snapshot: dict) -> tuple[dict, list[dict]]:
    """A run's settings snapshot held to the table, once, before the run uses it.

    The same dict comes back, untouched and with no key added, when every value
    is inside as stored; a key the snapshot lacks stays absent, for the worker
    reads its default. Otherwise a copy carries each value as the run uses it:
    a number stored as a string ("2") as that number, with no record, for the
    save would have stored it so; and a value held to the table, beside one
    record per key changed: `{key, stored, applied, reason}`, with `stored` None
    and `stored_type` named for a value that is not a number."""
    applied: dict = {}
    clamped: list[dict] = []
    for key in RUN_SETTINGS:
        if key not in snapshot:
            continue
        stored = snapshot[key]
        value, record = clamp_run_setting(key, stored)
        if record is not None:
            clamped.append(record)
        if record is not None or type(value) is not type(stored) or value != stored:
            applied[key] = value
    if not applied:
        return snapshot, []
    return {**snapshot, **applied}, clamped


def live_record(limit: Limit, key: str, value, applied, reason: str) -> dict:
    """The record of a live lever read in place of its stored value, as
    `settings.limit_clamped` carries it, always with why: `{key, stored,
    applied, reason}` for a number held to its row (`below_min`,
    `above_max`), as the worker records its own levers, and for a value that
    does not read as a number of its kind, the run snapshot's record of one.
    Records written before this release carry no reason for a number held to
    its row; the SPA compares the two values for those."""
    number, _ = coerced(limit, value)
    return {**_stored(key, value, number, reason), "applied": applied, "reason": reason}


def check_settings(settings) -> list[str]:
    """Every value of `settings` outside its row, and every rule between two of
    them that does not hold, each as `CAM_X=value (why)`.

    Run when a service starts, never by `Settings` itself: the tests and the
    retrieval harness build settings below the floors on purpose and rely on
    what those values do where they are used."""
    found: list[str] = []
    refused: set[str] = set()
    for name, row in SETTINGS.items():
        if not hasattr(settings, name):
            continue
        value = getattr(settings, name)
        if problem(row, value) is not None:
            refused.add(name)
            found.append(f"{_env(name)}={_shown(value)} (allowed {row.allowed()})")

    def held(*names: str) -> bool:
        # a rule is checked between values inside their rows, so one bad value
        # is reported once
        return all(hasattr(settings, n) and n not in refused for n in names)

    if held("rag_chunk_overlap", "rag_chunk_size") \
            and settings.rag_chunk_overlap >= settings.rag_chunk_size:
        found.append(f"CAM_RAG_CHUNK_OVERLAP={_shown(settings.rag_chunk_overlap)} (must be "
                     f"less than CAM_RAG_CHUNK_SIZE={_shown(settings.rag_chunk_size)})")
    if held("genai_deadline_seconds") \
            and settings.genai_deadline_seconds + DEADLINE_SLACK_SECONDS \
            > MODEL_PROXY_TIMEOUT_SECONDS:
        found.append(f"CAM_GENAI_DEADLINE_SECONDS={_shown(settings.genai_deadline_seconds)} "
                     f"(must leave {_number(DEADLINE_SLACK_SECONDS)} s under the gateway's "
                     f"{_number(MODEL_PROXY_TIMEOUT_SECONDS)} s cut-off for model calls)")
    if held("genai_timeout_seconds", "genai_deadline_seconds") \
            and settings.genai_timeout_seconds > settings.genai_deadline_seconds:
        found.append(f"CAM_GENAI_TIMEOUT_SECONDS={_shown(settings.genai_timeout_seconds)} "
                     f"(must be at most CAM_GENAI_DEADLINE_SECONDS="
                     f"{_shown(settings.genai_deadline_seconds)})")
    return found


# The env-only variables this process has read, each as it uses it and whether
# the operator set it, and those whose value was refused, with why. By name, so
# a later read of a name with a good value replaces its problem.
_ENV_VALUES: dict[str, tuple[float, bool]] = {}
_ENV_PROBLEMS: dict[str, str] = {}


def env_number(name: str, default):
    """The env-only variable `name`, read as a number of its row's kind.

    Never raises: these are read at import, before any app exists, and an
    exception there would come ahead of the refusal to start on the published
    signing key. A value that is not a number, or is outside its row, reads as
    `default` and is noted; `refuse_out_of_range_configuration` refuses it once
    that security check has run. Blank means unset."""
    row = ENV_ONLY[name]
    raw = os.environ.get(name, "")
    value, reason = default, None
    if raw.strip():
        value, reason = _parsed(row, raw.strip())
        if reason is not None:
            value = default
    if reason is None:
        _ENV_PROBLEMS.pop(name, None)
    else:
        _ENV_PROBLEMS[name] = f"{name}={raw.strip()[:40]} (allowed {row.allowed()})"
    _ENV_VALUES[name] = (value, bool(raw.strip()))
    return value


def heartbeat_default(lease) -> int:
    """How often a running job renews a lease of `lease` seconds while
    CAM_JOB_HEARTBEAT_SECONDS is unset: a third of it, at most 60 s and never
    less than 1 (ADR-0044). A fixed 60 s refused a lease under 180 s, inside the
    lease's own row, on a variable the operator never set."""
    return max(1, min(60, int(lease) // 3))


def env_heartbeat(lease):
    """CAM_JOB_HEARTBEAT_SECONDS as a running job holding `lease` uses it: as
    the operator set it, or `heartbeat_default` while it is unset."""
    return env_number("CAM_JOB_HEARTBEAT_SECONDS", heartbeat_default(lease))


def env_problems() -> list[str]:
    """What the env-only reads of this process refused, and the rule between two
    of them that does not hold. The heartbeat's rule holds a heartbeat the
    operator set: unset, it follows the lease."""
    found = list(_ENV_PROBLEMS.values())
    lease, _ = _ENV_VALUES.get("CAM_JOB_LEASE_SECONDS", (None, False))
    beat, beat_set = _ENV_VALUES.get("CAM_JOB_HEARTBEAT_SECONDS", (None, False))
    if (beat_set and lease is not None and beat is not None and beat > lease / 3
            and not {"CAM_JOB_LEASE_SECONDS", "CAM_JOB_HEARTBEAT_SECONDS"} & set(_ENV_PROBLEMS)):
        # a beat less often than that leaves one late beat between a live job
        # and its requeue (ADR-0044)
        found.append(f"CAM_JOB_HEARTBEAT_SECONDS={_shown(beat)} (must be at most a third "
                     f"of CAM_JOB_LEASE_SECONDS={_shown(lease)})")
    return found


def _parsed(row: Limit, text: str):
    """`text` as a number of `row`'s kind, and why it is refused, if it is."""
    try:
        number = int(text) if row.whole else float(text)
    except ValueError:
        try:
            number = float(text)  # "3.5" or "nan" where a whole number belongs
        except ValueError:
            return None, "not_a_number"
        if row.whole and number.is_integer():
            number = int(number)  # "900.0" names a whole number, and reads as one
    return number, problem(row, number)


def _env(name: str) -> str:
    return f"CAM_{name.upper()}"


def _number(value) -> str:
    if isinstance(value, int):
        return str(value)
    return str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)


def _shown(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return repr(value)[:40]
    return _number(value)


def _json_type(value) -> str:
    """A stored value's kind, in the words of the JSON it was stored as."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "number"
