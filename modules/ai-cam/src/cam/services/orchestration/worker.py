"""Generation worker: claims queued SectionJobs from the DB-backed queue and
executes them (FR-D01/D02). Runs as in-process asyncio workers by default;
the claim step is serialised so multiple workers (or processes pointed at
PostgreSQL) never double-process a job. Failed sections stay individually
retryable without a full re-run.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import and_, func, select, update
from sqlalchemy.orm import defer

from cam.common import audit, external_queries, limits, mail, structure
from cam.common import citations as cite_mod
from cam.common import grounding as G
from cam.common import peers as peer_rules
from cam.common.correlation import set_correlation_id
from cam.common.errors import ApiError
from cam.common.failures import failure_fields, upstream_fields
from cam.common.kpis import kpis_for_section, render_kpi_block
from cam.common.db import iso, new_id, utcnow
from cam.common.numbers import extract_numbers
from cam.services.document import locators

from . import resolver
from .models import (Notification, Run, SectionJob, _ms_between, knowledge_sent,
                     shown_master_versions)

log = logging.getLogger("cam.orchestration.worker")

_claim_lock = threading.Lock()
_finalize_lock = threading.Lock()

# bound at import time by main.py (single SessionLocal for service + worker)
SessionLocal = None
settings = None

# Recovery policy: a job claimed longer than the lease with no terminal state
# means its worker died mid-flight. It is re-queued until the attempt cap,
# then failed loudly (visible on the run, retryable by the analyst). Read when
# main.py imports this module, before its app exists, so a bad value is noted
# here and refused by the startup check (ADR-0046).
JOB_LEASE_SECONDS = limits.env_number("CAM_JOB_LEASE_SECONDS", 600)
MAX_SECTION_ATTEMPTS = limits.env_number("CAM_MAX_SECTION_ATTEMPTS", 3)
# A running job renews its lease this often (ADR-0044), so a job that is slow
# but alive is never mistaken for one whose worker died. Several beats fit in
# one lease, so a beat that fails once does not lose the job: the startup check
# holds it to a third of the lease at most.
JOB_HEARTBEAT_SECONDS = limits.env_heartbeat(JOB_LEASE_SECONDS)
_REAP_INTERVAL_SECONDS = 30.0
_last_reap = 0.0

# Terminal SectionJob states (a dependency/section is "settled" in any of these).
_TERMINAL = ("complete", "failed", "skipped")

# Job kinds that produce a SECTION of the memo, as opposed to a phase that revises
# one. `policy` renders the format's Policy Exception table from the deviation
# verdicts (ADR-0011), so a section that depends on it must wait for it, its
# figures count for cross-section consistency, and it lands in the CAM like any
# other section. Filtering on `initial` alone silently excluded it from all three.
CONTENT_KINDS = ("initial", "policy")

# A dependent section is grounded on the OUTPUT of the sections it depends on.
# Those outputs are items of the section's grounding plan like its documents
# (D-19): whole when they fit their share of the call's budget, otherwise
# their passages most relevant to the section, and never a leading slice.

# A reading job reads one part of a long document for every section that uses
# it (D-19). It is queued, claimed, leased and fenced like any job, and it
# never settles a run: a section that needs the document waits for it.
READING_KIND = "reading"
READING_SECTION_CODE = "_reading"
# The pseudo-section a chat reading is made for when no memo section maps the
# document the analyst attached.
CHAT_SECTION_CODE = "_chat"

# Runtime active-concurrency gate. The worker pool is spawned at a fixed ceiling
# (worker_pool_size); the ACTIVE concurrency is the live 'worker_concurrency'
# master setting, cached briefly and clamped to [1, ceiling]. Workers whose index
# is >= active idle, so an admin can dial concurrency up/down without a restart.
_pool_size = 0  # set by main.py at startup
_active_cache: dict = {"value": None, "at": 0.0}
_ACTIVE_TTL_SECONDS = 5.0


# A live lever the worker clamps where it reads it is recorded as
# `settings.limit_clamped` once per process for each distinct record, never on
# every refresh (ADR-0046). What has been recorded is kept here as the items of
# each record, so two records are told apart by every key, the reason included:
# a stored number held to its bounds (`_live_clamp`), and a stored value that
# does not read as a number of its kind, which falls back to the default
# (`_stored_lever`). A lever can be read under the claim lock and an emit is a
# network call, so a record waits in `_live_clamps_due` until
# `_record_live_clamps` sends it with no lock held.
_live_clamps_seen: set[tuple[tuple[str, object], ...]] = set()
_live_clamps_due: list[dict] = []
_live_clamps_lock = threading.Lock()


def _live_clamp(key: str, stored: int, applied: int, reason: str) -> None:
    """Note a stored number the reader held to its bounds, with why: the reason
    its row gives one outside it (`below_min`, `above_max`), or `above_pool`
    for one inside its row that this deployment's worker pool lowered."""
    record = {"key": key, "stored": stored, "applied": applied, "reason": reason}
    seen = tuple(record.items())
    with _live_clamps_lock:
        if seen in _live_clamps_seen:
            return
        _live_clamps_seen.add(seen)
        _live_clamps_due.append(record)


def _record_live_clamps() -> None:
    """Send the live clamps noted since the last call. It runs between a job's
    claim and its start, so nothing here may raise: a record that cannot be
    written never holds up generation."""
    with _live_clamps_lock:
        due = list(_live_clamps_due)
        _live_clamps_due.clear()
    for detail in due:
        try:
            audit.emit(settings, action="settings.limit_clamped", entity_type="settings",
                       entity_id="global", detail=detail)
        except Exception as exc:
            log.warning("could not record the clamp of live setting %s (%s)",
                        detail["key"], type(exc).__name__)


def _stored_lever(key: str) -> int | None:
    """A live lever as master-config stores it, read as the settings save reads
    it (ADR-0046): a numeric string is its number, and a float only when it is
    whole. The caller holds the number to its bounds and records a clamp.

    None when it is unset or unreadable, and the caller then uses the
    environment default, which is a fallback and not a clamp of a stored value.
    None too for a stored value that does not read as a whole number ("abc", or
    a 7.9, which `int()` cut to 7): it falls back to that default as well, and
    that is recorded once, as the run's snapshot records one."""
    try:
        raw = resolver.fetch_settings().get(key)
    except Exception:  # fail-open: a bad/unreachable setting never stalls generation
        return None
    if raw is None:
        return None
    row = limits.MASTER[key]
    value, reason = limits.coerced(row, raw)
    if reason is None:
        return value
    # what the caller uses in its place, as for an unset lever: the deployment
    # default, and for the concurrency no more than the pool
    default = getattr(settings, key, None)
    applied, _ = limits.clamp(row, default, default)
    if key == "worker_concurrency" and _pool_size:
        applied = max(1, min(applied, _pool_size))
    record = limits.live_record(row, key, raw, applied, reason)
    # noted as `_live_clamp` notes one, once per record, and sent with it once
    # the claim lock is released
    seen = tuple(record.items())
    with _live_clamps_lock:
        if seen not in _live_clamps_seen:
            _live_clamps_seen.add(seen)
            _live_clamps_due.append(record)
    return None


def _active_concurrency() -> int:
    """Live active-section concurrency (master setting 'worker_concurrency'),
    cached for a few seconds and clamped to [1, pool ceiling]. Fail-open to the
    environment default when master-config is briefly unreachable. A stored
    value the clamp changes is recorded once, with why."""
    default = int(getattr(settings, "worker_concurrency", 2) or 2)
    ceiling = _pool_size or default
    now = time.monotonic()
    if _active_cache["value"] is not None and now - _active_cache["at"] < _ACTIVE_TTL_SECONDS:
        return _active_cache["value"]
    stored = _stored_lever("worker_concurrency")
    if stored is None:
        val = max(1, min(default, ceiling))
    else:
        # held to its own row first, then to the pool, so a value the save
        # accepted that only the pool lowers is not said to be above its maximum
        held, reason = limits.clamp(limits.MASTER["worker_concurrency"], stored, default)
        val = max(1, min(held, ceiling))
        if val != stored:
            _live_clamp("worker_concurrency", stored, val, reason or "above_pool")
    _active_cache["value"] = val
    _active_cache["at"] = now
    _record_live_clamps()
    return val


_runs_cache: dict = {"value": None, "at": 0.0}


def _max_concurrent_runs() -> int:
    """Live run-level concurrency cap (master setting 'max_concurrent_runs'),
    cached briefly and clamped to its limit, 1 to 64. Fail-open to the
    environment default. Read under the claim lock, so a stored value the clamp
    changes is recorded once the lock is released (`process_next`), with the
    reason its row gives: there is no pool here."""
    default = int(getattr(settings, "max_concurrent_runs", 4) or 4)
    now = time.monotonic()
    if _runs_cache["value"] is not None and now - _runs_cache["at"] < _ACTIVE_TTL_SECONDS:
        return _runs_cache["value"]
    stored = _stored_lever("max_concurrent_runs")
    val, reason = limits.clamp(limits.MASTER["max_concurrent_runs"],
                               default if stored is None else stored, default)
    if stored is not None and val != stored:
        _live_clamp("max_concurrent_runs", stored, val, reason)
    _runs_cache["value"] = val
    _runs_cache["at"] = now
    return val


_email_cache: dict = {"value": None, "at": 0.0}


def _email_enabled() -> bool:
    """Whether completion emails are on (master setting 'email_notifications'),
    cached briefly. Fail-open to the environment default when master-config is
    briefly unreachable."""
    default = bool(getattr(settings, "email_notifications", False))
    now = time.monotonic()
    if _email_cache["value"] is not None and now - _email_cache["at"] < _ACTIVE_TTL_SECONDS:
        return _email_cache["value"]
    val = default
    try:
        val = bool(resolver.fetch_settings().get("email_notifications", default))
    except Exception:  # fail-open
        val = default
    _email_cache["value"] = val
    _email_cache["at"] = now
    return val


def _admit_pending_runs(db) -> None:
    """Run-level admission queue (FR-D07): a burst of submitted runs is all
    accepted as 'queued'; here we promote them to 'running' FIFO while fewer than
    max_concurrent_runs are running, with a per-user fairness cap so one user's
    burst can't occupy every slot. Caller commits. Sections of a run become
    claimable only once its run is admitted (running)."""
    from collections import Counter

    # Neither read loads `resolution`, which holds each run's frozen
    # knowledge-base block with no cap (D-15): this runs on every claim, and
    # reads only status, created_by and started_at (VF-03).
    running = list(db.scalars(select(Run).options(defer(Run.resolution))
                              .where(Run.status == "running")).all())
    slots = _max_concurrent_runs() - len(running)
    if slots <= 0:
        return
    per_user_cap = max(1, int(getattr(settings, "max_active_runs_per_user", 2) or 2))
    per_user = Counter(r.created_by for r in running)
    for run in db.scalars(select(Run).options(defer(Run.resolution))
                          .where(Run.status == "queued")
                          .order_by(Run.created_at)).all():
        if slots <= 0:
            break
        if per_user[run.created_by] >= per_user_cap:
            continue  # fairness: this user already holds its share of slots
        run.status = "running"
        run.started_at = run.started_at or utcnow()  # generation begins (FR-D13)
        per_user[run.created_by] += 1
        slots -= 1


# What {{industry_kpis}} resolves to while the injection is delinked. Not an
# empty string: three of the bank's prompts introduce the token with a phrase
# like "selecting only from this framework:", and an empty tail there reads as a
# framework the model failed to receive rather than one it was never given.
KPI_INJECTION_OFF = ("(no central framework — use the sector metrics set out in "
                     "this prompt)")


def display_currency(code: str | None) -> str:
    """Code-list codes are lower-case slugs because the platform's slug rule
    demands it; a credit memo prints ISO currency codes upper-case. Storage form
    and presentation form are not the same thing, so convert at the boundary."""
    return (code or "").strip().upper()


def render_exchange_rates(presentation: dict) -> str:
    """The rate lines the memo itself has to print.

    The bank's format carries a "<ccy> @ Exchange Rate" row, so a rate is memo
    content and not merely a conversion input — it is rendered here rather than
    left to the model, and reads empty when the analyst supplied none.
    """
    currency = display_currency((presentation or {}).get("currency"))
    rates = (presentation or {}).get("rates") or {}
    if not currency or not rates:
        return ""
    return "; ".join(f"{display_currency(src)} 1 = {currency} {rate}"
                     for src, rate in sorted(rates.items()))


# How a party's kind is written in a memo. The block instruction and the
# {{subject_role}} placeholder both read this, so a prompt can never describe the
# subject differently from the instruction sitting above it.
_SUBJECT_ROLES = {"borrower": "obligor", "guarantor": "guarantor",
                  "insurer": "insurer / ECA"}


def subject_role(kind: str | None) -> str:
    """The role wording for a party kind, defaulting to obligor.

    An unattributed or legacy job has no kind, and 'obligor' is the honest
    default: it is what a section subject is when nothing says otherwise.
    """
    return _SUBJECT_ROLES.get((kind or "").strip(), "obligor")


def render_support_parties(count: int, names: list[str], noun: str) -> str:
    """The guarantor / insurer line the memo prints.

    The declared count and the named parties can differ, and the difference is
    the point: "3 declared, 2 named" tells a credit officer the file is
    incomplete, whereas printing only the two names would read as complete.
    """
    count, names = int(count or 0), [n for n in (names or []) if n]
    if not count and not names:
        return "none"
    if names and len(names) >= count:
        return f"{len(names)}: " + ", ".join(names)
    if names:
        unnamed = count - len(names)
        return (f"{count} declared, {len(names)} named: " + ", ".join(names)
                + f" ({unnamed} {noun}{'s' if unnamed != 1 else ''} not yet named)")
    return f"{count} declared, none named"


def render_country_codes(codes: list[str] | str) -> str:
    """The country line the memo prints: upper-case codes, or `none stated`.

    `none stated` rather than a guess: a memo that names a country of exposure
    nobody declared is asserting a credit fact on the analyst's behalf.
    """
    if isinstance(codes, str):
        codes = [codes] if codes else []
    cleaned = [c.strip().upper() for c in (codes or []) if c and c.strip()]
    return ", ".join(dict.fromkeys(cleaned)) or "none stated"


def resolve_agent_rules(run: Run, rules: dict) -> dict:
    """Substitute placeholders in the agent-rule prompt layer.

    master-config VALIDATES placeholders in every prompt master, agent rules
    included — so an author who writes {{exposure_countries}} in the deviation
    rules is told it is a legal token. Three call sites then passed `prompt_text`
    straight through, and the agent received the literal `{{exposure_countries}}`.
    The section prompt, the global rules and the template instructions are all
    substituted (see `_section_payload`); this was the layer that was not.

    Only CASE-level values are available here: an agent rule is not written about
    one section, so there is no subject and no per-section KPI block. A token that
    cannot be resolved is left alone by `resolve_placeholders`, exactly as before.
    """
    from cam.common.placeholders import resolve_placeholders

    # `getattr` throughout: a caller may hand in a lightweight run stand-in, and an
    # agent rule with no placeholders in it must not be the thing that fails a run.
    resolution = getattr(run, "resolution", None) or {}
    case_snap = resolution.get("case") or {}
    presentation = resolution.get("presentation") or {}
    borrower = getattr(run, "borrower_name", "") or ""
    values = {
        "borrower_name": borrower,
        "subject_name": borrower,
        "case_type": (case_snap.get("review_type_label")
                      or case_snap.get("review_type", "")),
        "relationship": case_snap.get("relationship", ""),
        "industry_name": resolution.get("industry_name", ""),
        "today": utcnow().strftime("%Y-%m-%d"),
        "presentation_currency": display_currency(presentation.get("currency")),
        "exchange_rates": render_exchange_rates(presentation),
        "structured_transaction": "yes" if case_snap.get("structured_transaction") else "no",
        "guarantors": render_support_parties(case_snap.get("guarantor_count"),
                                            case_snap.get("guarantors"), "guarantor"),
        "insurers": render_support_parties(case_snap.get("insurer_count"),
                                          case_snap.get("insurers"), "insurer"),
        "repayment_support_dependent":
            "yes" if case_snap.get("repayment_support_dependent") else "no",
        "exposure_countries": render_country_codes(
            case_snap.get("exposure_countries") or []),
    }
    return {role: (resolve_placeholders(text, values)[0] if text else text)
            for role, text in (rules or {}).items()}


def _merge_by_code(jobs: list[SectionJob], pick) -> dict[str, list]:
    """section_code -> the concatenated lists of every job under that code.

    Lineage is recorded per SECTION, and a per-entity section is several jobs, so
    a plain comprehension would record whichever party came last and quietly drop
    the rest of the section's provenance.
    """
    merged: dict[str, list] = {}
    for job in jobs:
        merged.setdefault(job.section_code, []).extend(pick(job) or [])
    return merged


def _merge_subject_blocks(jobs: list[SectionJob]) -> list[dict]:
    """One memo section per configured section, whatever its subjects (FR-D12).

    A per-entity section arrives as several completed jobs sharing a code. They
    become ONE section whose blocks are introduced by the party each is about, so
    the memo's structure, its part headings, its exports and its editing surface
    are exactly as configured — the fan-out is a generation detail, not a
    document-shape change.
    """
    grouped: dict[str, list[SectionJob]] = {}
    for job in sorted(jobs, key=lambda x: (x.order_no, x.subject_kind, x.subject_name)):
        grouped.setdefault(job.section_code, []).append(job)

    sections = []
    for code, group in grouped.items():
        first = group[0]
        if len(group) == 1 and not first.subject_name:
            content = first.content or ""
        else:
            content = "\n\n".join(
                f"### {j.subject_name}\n\n{(j.content or '').strip()}"
                if j.subject_name else (j.content or "").strip()
                for j in group if (j.content or "").strip())
        sections.append({"section_code": code, "name": first.name, "order": first.order_no,
                         "part": first.part or "", "content": content,
                         "fixed_format": first.fixed_format, "generated": True})
    return sorted(sections, key=lambda s: s["order"])


def _source_line(source: dict) -> str:
    """One document, as the appendix prints it: what it is, which file, where in it.

    The parenthetical carries the FILE, because `label` prefers a period label
    ("audited_fs:FY2024") and a reviewer sent to page 4 of that cannot tell which
    upload to open. External material is parenthesised as external instead — it
    has no file in the bank's own record, and ADR-0026 means a reader must be
    able to see at a glance that no figure rests on it.

    A long document says how it was read (D-19): in full, in parts, before
    drafting, or not in full, with the passages sent; any pages not read are
    named, and the gap trailer gives the reason. A reading reused from an
    earlier run says which parts came from which run (A7, RC-REUSE-LINE),
    in the words its reading line uses; a source stored before the parts
    were listed prints as it did. The fact count stays in the sources and
    the trace, so two parties' blocks that share a document print one line.
    """
    head = _source_head(source)
    read = source.get("read") or "whole"
    locator = source.get("locator") or "whole document"
    if read == "none":
        words = "; ".join(u.get("words", "") for u in source.get("unread") or []
                          if u.get("words")) or "no text could be read from the file"
        return f"{head}, not read: {words}"
    if read == "parts":
        by = (" by the offline stand-in, not a model" if source.get("offline") else "")
        # "in full" only for a reading with nothing named as not read (VA-08)
        full = ("in full " if source.get("reading_status", "complete") == "complete"
                and not source.get("unread") else "")
        line = (f"{head}, read {full}in {_parts_words(source.get('parts'))}{by} "
                f"({source.get('pages_read') or ''}); passages sent: {locator}")
    elif read == "passages":
        line = f"{head}, not read in full; passages sent: {locator}"
    elif source.get("form") == "file":
        # sent as the PDF file itself (D-25): the pages the platform has no
        # text of are named, since a figure from them is not checked
        line = f"{head}, sent whole as the PDF file ({_count(source.get('file_pages'), 'page')})"
        unchecked = _unread_pages(source.get("unchecked") or [])
        if unchecked:
            line += f"; no text of {unchecked} to check figures against"
    else:
        line = f"{head}, {locator}"
    unread = _unread_pages(source.get("unread") or [])
    if unread:
        line += f"; not read: {unread}"
    reused = G.reuse_words(source.get("reused_parts") or [], source.get("parts") or 0) \
        if read == "parts" else ""
    if reused:
        line += f"; {reused}"
    return line


def _parts_words(count) -> str:
    """"1 part", "6 parts": a document whose share was smaller than its length
    can be read in a single part."""
    n = int(count or 0)
    return f"{n} part" if n == 1 else f"{n} parts"


def _unread_pages(unread: list[dict]) -> str:
    """The pages of a source's unread entries, as one locator list."""
    pages: list[str] = []
    for entry in unread or []:
        named = (entry.get("pages") or "").strip()
        if named and named not in pages:
            pages.append(named)
    return ", ".join(pages)


CPS_DOCTYPE = "cps_figures"


def _cps_label(cps: dict) -> str:
    """How the memo names CPS's figures package (ADR-0054)."""
    return (f"CPS figures of record · {cps.get('reference', '')} · package "
            f"{(cps.get('package_sha256') or '')[:12]}")


def _source_head(source: dict) -> str:
    """The document as the memo names it: `Annual report — FY2025
    (contoso-ar-2025.pdf)`, never the raw `doctype:label`."""
    if source.get("cps"):
        return (source.get("label") or "").strip()
    label = (source.get("label") or "").strip() or (source.get("doctype_code") or "")
    code = (source.get("doctype_code") or "").strip()
    # `label` is stored as "<doctype_code>:<period label or filename>", which is
    # how the pipeline keys documents and not how a credit committee reads one.
    # Printed raw, the first live export said "audited_financials:FY2025" on a
    # page a committee signs. Split it and spell the doctype out.
    prefix = code + ":"
    suffix = label[len(prefix):].strip() if code and label.startswith(prefix) else label
    name = code.replace("_", " ").capitalize() if code else label
    filename = (source.get("filename") or "").strip()
    head = name if not suffix or suffix == filename else f"{name} \u2014 {suffix}"
    if source.get("external"):
        head = f"{head} (external)"
    elif filename:
        head = f"{head} ({filename})"
    return head


def build_sources_trailer(run: Run, sections: list[SectionJob]) -> str:
    """ADR-0038: the documents each drafted block rests on, and where in each.

    Grouped by section rather than listed once for the memo, because that is the
    question a reviewer actually has — not "what was in the case file" (the
    documents tab already answers that) but "what did THIS paragraph come from".

    A per-entity section is drafted once per party and merged into one block, so
    the parties' sources are unioned here and de-duplicated: the same document
    read for two subjects is one source of the merged block, not two identical
    lines. De-duplication is on the document AND its locator, so a
    document read whole for one party and narrowed to pages for another keeps
    both claims rather than silently losing the narrower one.

    Sections with no sources are omitted rather than listed as empty. A section
    drafted from case facts alone has nothing to cite, and printing it with a
    blank locator reads as a document the appendix failed to name.
    """
    grouped: dict[str, dict] = {}
    for job in sorted(sections, key=lambda j: (j.order_no, j.section_code)):
        for source in job.sources or []:
            line = _source_line(source)
            bucket = grouped.setdefault(job.section_code,
                                       {"name": job.name or job.section_code,
                                        "order": job.order_no, "lines": []})
            if line not in bucket["lines"]:
                bucket["lines"].append(line)

    if not grouped:
        # Said rather than left blank: an appendix that prints nothing is
        # indistinguishable from one the pipeline failed to build, and this memo
        # may legitimately rest on case facts alone.
        return ("No section of this memo was drafted from an uploaded document; "
                "every block rests on the case record and the analyst's own input.")

    parts: list[str] = []
    for bucket in sorted(grouped.values(), key=lambda b: b["order"]):
        parts.append(f"**{bucket['order']}. {bucket['name']}**\n"
                     + "\n".join(bucket["lines"]))
    return "\n\n".join(parts)


def build_gap_trailer(run: Run, sections: list[SectionJob]) -> str:
    """FR-D05: structured disclosure of everything missing or unusable —
    appended to the CAM instead of silent omission."""
    parts = ["*This trailer is generated automatically and discloses the inputs that were "
             "missing or unusable for this AI-assisted draft.*"]
    # Two different disclosures, told apart because they are different facts: a
    # document nobody supplied, and a document that was supplied and could not
    # be read. Both used to print under "Missing required documents", and the
    # unreadable one did not print at all — it counted as present.
    gaps = run.gaps or []
    absent = [g for g in gaps if (g.get("kind") or "missing") != "unreadable"]
    unreadable = [g for g in gaps if g.get("kind") == "unreadable"]
    if absent:
        parts.append("**Missing required documents (analyst chose to proceed):**\n"
                     + "\n".join(f"- `{g['doctype_code']}` — {g['reason']}" for g in absent))
    if unreadable:
        parts.append("**Required documents supplied but unreadable — no text could be "
                     "extracted, so nothing in this memo rests on them:**\n"
                     + "\n".join(f"- `{g['doctype_code']}` — {g['reason']}"
                                  for g in unreadable))
    ungrounded = [s for s in sections if getattr(s, "grounding_empty", False)]
    if ungrounded:
        parts.append("**Sections drafted with no readable source document:**\n"
                     + "\n".join(f"- {s.name}"
                                  + (f" — {s.subject_name}" if s.subject_name else "")
                                  + ": every document mapped to this section was empty"
                                  for s in ungrounded))
    # D-19: pages, parts and files the model did not read, named with why, and
    # the sections drafted without a section they use. Never silent.
    not_read = _pages_not_read_lines(sections)
    if not_read:
        parts.append("**Pages not read:**\n" + "\n".join(not_read))
    missing_deps = _missing_dependency_lines(sections)
    if missing_deps:
        parts.append("**Sections drafted without a section they use:**\n"
                     + "\n".join(missing_deps))
    rule_based = [r for r in ((run.resolution or {}).get("rac_rule_based") or [])
                  if isinstance(r, dict)]
    if rule_based:
        parts.append("**Risk acceptance sheets read by the rule-based reader:**\n"
                     + "\n".join(f"- {r.get('label', '')}: {_RULE_BASED_WORDS.get(r.get('reason'), _RULE_BASED_WORDS['outage'])}"
                                 ", so its criteria were read by the rule-based reader."
                                 for r in rule_based))
    case_snap = (run.resolution or {}).get("case") or {}
    unnamed = []
    for noun, count_key, names_key in (("guarantor", "guarantor_count", "guarantors"),
                                       ("insurer", "insurer_count", "insurers")):
        declared = int(case_snap.get(count_key) or 0)
        named = [n for n in (case_snap.get(names_key) or []) if n]
        if declared > len(named):
            unnamed.append(f"- {declared - len(named)} of {declared} {noun}s were not named "
                           f"at intake, so they could not be assessed")
    if unnamed:
        parts.append("**Support parties declared but not named:**\n" + "\n".join(unnamed))
    skipped = [s for s in sections if s.status == "skipped"]
    if skipped:
        parts.append("**Sections skipped:**\n"
                     + "\n".join(f"- {s.name}: {s.skip_reason}" for s in skipped))
    failed = [s for s in sections if s.status == "failed"]
    if failed:
        parts.append("**Sections that failed to generate:**\n"
                     + "\n".join(f"- {s.name}: {s.error}" for s in failed))
    flagged = [(s.name, s.untraceable) for s in sections if s.untraceable]
    if flagged:
        lines = [f"- {name}: {', '.join(nums)}" for name, nums in flagged]
        parts.append("**Figures that could not be traced to a supplied source (verify "
                     "before finalising):**\n" + "\n".join(lines))

    # Figures whose ONLY source is material from outside the bank's file — a news
    # or web result (ADR-0026). Disclosed separately from the untraceable list
    # because they are a different finding: not "we cannot find this anywhere",
    # but "what we have for this is a press summary". A credit committee reading
    # a figure needs to know which of the two it is looking at.
    external_figures = [(s.name, sorted({c["figure"] for c in (s.citations or [])
                                         if c.get("in_external")}))
                        for s in sections]
    external_figures = [(name, figs) for name, figs in external_figures if figs]
    if external_figures:
        parts.append("**Figures taken from external material only (context, not "
                     "evidence — no credit figure may rest on these):**\n"
                     + "\n".join(f"- {name}: {', '.join(figs)}"
                                  for name, figs in external_figures))

    # agentic check outcomes that remained unresolved after bounded revision
    mat_lines, cons_lines, unchecked = [], [], []
    for s in sections:
        checks = s.checks or {}
        materiality = checks.get("materiality") or {}
        consistency = checks.get("consistency") or {}
        if materiality.get("passed") is False:
            for omission in materiality.get("omissions", []):
                mat_lines.append(f"- {s.name}: {omission}")
        if consistency.get("passed") is False:
            for issue in consistency.get("inconsistencies", []):
                cons_lines.append(f"- {s.name}: {issue}")
        for role in ("materiality", "consistency"):
            if checks.get(role, {}).get("passed") is None and checks.get(role):
                unchecked.append(f"- {s.name}: {role} check returned no usable verdict")
    # transparency (FR-D05): external (non-case) intelligence consulted via
    # connectors — read deterministically from the run's snapshot (what the
    # worker actually fetched), not scraped from model-written fact sources.
    connector_context = (run.resolution or {}).get("connector_context") or {}
    # Read through the shared reader, not by iterating the snapshot here: the
    # snapshot is keyed by QUERY since ADR-0025 and by connector kind before it,
    # and this line understood only the older shape — so a run that actually used
    # a declared query died here, at finalisation, with the memo unwritten.
    external = sorted({str(d.get("label") or kind)
                       for kind, d in external_queries.snapshot_docs(connector_context)})
    if external:
        # "Consulted" is a claim about what was READ. A connector enabled with no
        # endpoint retrieves nothing and says so in its own text, so listing its
        # label under "consulted" contradicted the disclosure it had just made.
        marker = resolver.NOT_PERFORMED
        retrieved = [lb for lb in external if marker not in lb]
        not_retrieved = [lb for lb in external if marker in lb]
        if retrieved:
            parts.append("**External intelligence consulted (client-provided connectors, "
                         "verify against primary sources):**\n"
                         + "\n".join(f"- {label}" for label in retrieved))
        if not_retrieved:
            # No CAUSE is named here. This one line speaks for every reason at
            # once — nothing configured, a refused request, an outage, an
            # exhausted search plan — so naming one would be false of the others,
            # and telling a credit committee the wrong cause of a missing screen
            # is worse than telling them none. The reason IS stated, per
            # connector, in the stand-in document's own text (ADR-0027).
            parts.append("**External searches NOT performed** — these connectors are "
                         "enabled but no source was consulted. Any screen they "
                         "would have provided is "
                         "outstanding:\n"
                         + "\n".join(f"- {label}" for label in not_retrieved))

    # The findings stay; the agent that produced each one does not. What a reader
    # needs is "this figure is unsupported" and "this item is not covered", not
    # which internal component noticed.
    if mat_lines:
        parts.append("**Material items not covered by the draft:**\n" + "\n".join(mat_lines))
    if cons_lines:
        parts.append("**Figures that do not reconcile across sections:**\n"
                     + "\n".join(cons_lines))
    if unchecked:
        parts.append("**Items that could not be verified:**\n" + "\n".join(unchecked))

    if len(parts) == 1:
        # No agent named, and no claim about how the checks were performed: the memo
        # discloses that nothing was found, and the run view says what did the
        # looking and how much weight it carries.
        parts.append("No data gaps were identified for this generation.")
    # Decided after the line above, because it is not a gap: which of the bank's
    # knowledge-base guides shaped the draft, or that they could not be read
    # (ADR-0048). Claimed only when a section's trace records that its calls
    # were sent the block, naming the guides those records name (VF-01).
    # Nothing for a block no call was sent (switched off before any section
    # ran), one that was empty or switched off, or a run from before the
    # knowledge base.
    knowledge = knowledge_sent((run.resolution or {}).get("knowledge"), sections) or {}
    if knowledge.get("status") == "used":
        labels = "; ".join(_guide_label(g) for g in knowledge.get("guides") or [])
        parts.append("**Knowledge base:** drafted with the bank's knowledge-base guides "
                     f"as guidance on structure and wording ({labels}). The guides are "
                     "screened for borrower names and figures, and an admin reviews "
                     "every change; nothing in this memo is evidenced by them.")
    elif knowledge.get("status") == "unavailable":
        parts.append("**Knowledge base not available:** the bank's knowledge base could "
                     "not be read when this memo was started, so it was drafted without "
                     "the bank's industry guides.")
    return "\n\n".join(parts)


_RULE_BASED_WORDS = {"too_long": "the sheet is longer than one model call holds",
                     "timeout": "the model did not answer in time",
                     "outage": "the model could not be reached"}


def _block_name(job) -> str:
    subject = getattr(job, "subject_name", "") or ""
    return f"{getattr(job, 'name', '')}" + (f" — {subject}" if subject else "")


def _in_order(sections) -> list:
    return sorted(sections, key=lambda j: (getattr(j, "order_no", 0) or 0,
                                           getattr(j, "subject_name", "") or ""))


def _pages_not_read_lines(sections) -> list[str]:
    """`- Section: Document (file), pp. 121–180: why`, from each drafted
    block's sources. Entries of one document and reason are joined."""
    lines: list[str] = []
    for job in _in_order(sections):
        if getattr(job, "status", "") != "complete":
            continue
        for source in getattr(job, "sources", None) or []:
            grouped: dict[tuple[str, str], list[str]] = {}
            for entry in source.get("unread") or []:
                key = (entry.get("reason") or "", entry.get("words") or "")
                named = (entry.get("pages") or "").strip()
                pages = grouped.setdefault(key, [])
                if named and named not in pages:
                    pages.append(named)
            for (_reason, words), pages in grouped.items():
                where = ", ".join(pages) or "all pages"
                line = f"- {_block_name(job)}: {_source_head(source)}, {where}: {words}"
                if line not in lines:
                    lines.append(line)
    return lines


def _missing_dependency_lines(sections) -> list[str]:
    """`- Executive Summary: Financial Analysis is not available (it failed to
    draft)`, from the grounding records each block's trace keeps."""
    lines: list[str] = []
    for job in _in_order(sections):
        if getattr(job, "status", "") != "complete":
            continue
        for step in getattr(job, "agent_trace", None) or []:
            for record in step.get("grounding") or [] if isinstance(step, dict) else []:
                if (isinstance(record, dict) and record.get("kind") == "section_output"
                        and record.get("read") == "none" and record.get("reason") == "failed"):
                    line = (f"- {_block_name(job)}: {record.get('name') or record.get('label')} "
                            f"is not available (it failed to draft)")
                    if line not in lines:
                        lines.append(line)
    return lines


def _guide_label(guide: dict) -> str:
    """`General guide, version 3`, `Industry guide: Construction, version 5` or
    `Sub-industry guide: Roads, version 2` (D-24)."""
    name = guide.get("name") or guide.get("guide_id") or ""
    if str(guide.get("guide_id") or "").startswith("sub-"):
        name = f"Sub-industry guide: {name}"
    elif guide.get("guide_id") != "general":
        name = f"Industry guide: {name}"
    return f"{name}, version {guide.get('version_no')}"


def _deps_satisfied(statuses: dict[str, str], deps: list) -> bool:
    """True when every declared dependency section is terminal (FR-D08). An
    unknown code (e.g. a section absent from this run) never blocks."""
    return all(statuses.get(code, "complete") in _TERMINAL for code in (deps or []))


def _job_ready(job: "SectionJob", statuses: dict[str, str],
               readings: dict[str, str] | None = None) -> bool:
    """Whether this queued job could be claimed right now.

    The single definition of readiness, because two callers need it and a detector
    that re-implemented only half of it would call a legitimately waiting phase
    blocked: a section waits on its DECLARED dependencies, while the memo-level
    phases wait on every content section being terminal.

    A reading job is always ready. A section that waits for a long document's
    reading (D-19) is ready once every reading job it names is terminal;
    `readings` maps the run's reading jobs to their statuses, and an id the run
    does not have counts as terminal.
    """
    if job.kind == READING_KIND:
        return True
    if job.kind in ("reconcile", "deviation"):
        return bool(statuses) and all(s in _TERMINAL for s in statuses.values())
    if not _deps_satisfied(statuses, job.depends_on):
        return False
    waits_for = (getattr(job, "grounding", None) or {}).get("waits_for") or []
    if waits_for and readings is not None:
        return all(readings.get(i, "complete") in _TERMINAL for i in waits_for)
    return True


def _claim_next() -> str | None:
    """Claim the first ready queued job. A job is ready when its run is active and
    either (a) it is a section whose dependency sections are all terminal (FR-D08),
    or (b) it is the memo-level reconcile phase and every initial section of its run
    is terminal. Serialised claim keeps this correct for in-process concurrency; on
    PostgreSQL SELECT ... FOR UPDATE SKIP LOCKED keeps multi-process claims disjoint
    (see ADR-0004). Ordering by order_no preserves the original claim preference."""
    from sqlalchemy import or_

    with _claim_lock, SessionLocal() as db:
        # run-level admission queue: promote queued runs into any free concurrency
        # slots before claiming, so a burst drains at a controlled rate.
        _admit_pending_runs(db)
        db.flush()  # sessions are autoflush=False — make admissions visible below
        # sections are claimable only for ADMITTED (running) runs; regeneration
        # jobs belong to already-finalised runs so they are always claimable.
        # A reading job is claimed once its run is admitted and while it is not
        # cancelled: a queued run's readings wait for admission like its
        # sections, and a chat reading on a finished run is read (D-19). Reading
        # jobs come first (order_no -1), so the sections that wait on them are
        # released as soon as possible.
        candidates = list(db.scalars(
            select(SectionJob).join(Run, SectionJob.run_id == Run.id)
            .where(SectionJob.status == "queued",
                   or_(Run.status == "running", SectionJob.kind == "regeneration",
                       and_(SectionJob.kind == READING_KIND,
                            Run.status.notin_(("queued", "cancelled")))))
            .order_by(SectionJob.order_no)
            .with_for_update(skip_locked=True, of=SectionJob).limit(200)).all())
        if not candidates:
            db.commit()  # persist any run admissions even when nothing is claimable yet
            return None

        # per-run map of initial-section statuses, built once and reused
        status_cache: dict[str, dict[str, str]] = {}

        def statuses_for(run_id: str) -> dict[str, str]:
            """section_code -> its LEAST-ADVANCED job status.

            A per-entity section (FR-D12) has one job per party under the same
            code, so a plain dict comprehension would keep whichever row came
            last and could report a section terminal while a sibling party was
            still queued — releasing a dependent section early, drafted from
            half its dependency.
            """
            if run_id not in status_cache:
                rows = db.scalars(select(SectionJob).where(
                    SectionJob.run_id == run_id,
                    SectionJob.kind.in_(CONTENT_KINDS))).all()
                agg: dict[str, str] = {}
                for r in rows:
                    if r.section_code not in agg or (agg[r.section_code] in _TERMINAL
                                                     and r.status not in _TERMINAL):
                        agg[r.section_code] = r.status
                status_cache[run_id] = agg
            return status_cache[run_id]

        reading_cache: dict[str, dict[str, str]] = {}

        def readings_for(run_id: str) -> dict[str, str]:
            if run_id not in reading_cache:
                reading_cache[run_id] = dict(db.execute(select(
                    SectionJob.id, SectionJob.status).where(
                    SectionJob.run_id == run_id, SectionJob.kind == READING_KIND)).all())
            return reading_cache[run_id]

        job = None
        for cand in candidates:
            waits = (cand.grounding or {}).get("waits_for") if cand.kind != READING_KIND else None
            if _job_ready(cand, statuses_for(cand.run_id),
                          readings_for(cand.run_id) if waits else None):
                job = cand
                break
        if not job:
            db.commit()  # persist any run admissions even when nothing is claimable
            return None

        # the run is already 'running' (admission promoted it); just claim the job
        job.status = "running"
        job.attempts += 1
        job.claimed_at = utcnow()
        # a beat left by an earlier claim (an analyst retry leaves one) would
        # otherwise get this fresh claim reaped at once
        job.heartbeat_at = None
        db.commit()
        return job.id


def _expired_claims(db, cutoff) -> list[tuple[str, int]]:
    """`(job_id, attempts)` of running jobs whose lease ran out: their last beat,
    or their claim where none has beaten yet, is older than `cutoff`. Read
    without a lock, so the reaper's updates re-check all of it."""
    return [(job_id, attempts) for job_id, attempts in db.execute(
        select(SectionJob.id, SectionJob.attempts).where(
            SectionJob.status == "running", SectionJob.claimed_at.isnot(None),
            func.coalesce(SectionJob.heartbeat_at, SectionJob.claimed_at) < cutoff)).all()]


def _emit_job_failed(job: SectionJob, case_id: str | None, *, cause: str,
                     exc: BaseException | None = None, extra: dict | None = None) -> None:
    """The one event a failed job writes, under its own kind's action
    (ADR-0045). `cause` is "exception" or "lease_expired". The event carries
    ids and codes from `failure_fields` and no text of its own; a section also
    keeps the `error[:300]` it has always carried. `extra` is more ids for the
    event to carry; only the reconcile passes it."""
    detail = {"section": job.section_code, **failure_fields(exc, job=job, cause=cause),
              **(extra or {})}
    if job.kind == "policy":
        audit.emit(settings, action="run.policy_failed", entity_type="run",
                   entity_id=job.run_id, case_id=case_id, run_id=job.run_id, detail=detail)
    elif job.kind == "deviation":
        audit.emit(settings, action="run.deviations_failed", entity_type="run",
                   entity_id=job.run_id, case_id=case_id, run_id=job.run_id, detail=detail)
    elif job.kind == "reconcile":
        audit.emit(settings, action="run.reconcile_failed", entity_type="run",
                   entity_id=job.run_id, case_id=case_id, run_id=job.run_id, detail=detail)
    elif job.kind == READING_KIND:
        g = job.grounding or {}
        audit.emit(settings, action="run.reading_failed", entity_type="run_section",
                   entity_id=f"{job.run_id}:{READING_SECTION_CODE}", case_id=case_id,
                   run_id=job.run_id, detail={
                       **detail, "doc_id": g.get("doc_id"), "set_id": g.get("set_id"),
                       "part": g.get("part"), "parts": g.get("parts"),
                       "facts": len(job.facts or []), "gaps": len(g.get("gaps") or []),
                       "token_usage": _token_usage(job.agent_trace or [])})
    else:
        audit.emit(settings, action="run.section_failed", entity_type="run_section",
                   entity_id=f"{job.run_id}:{job.section_code}", case_id=case_id,
                   run_id=job.run_id, detail={
                       **detail, "error": (job.error or "")[:300],
                       # The calls the failed attempt made, as a settled
                       # section's usage lists them: they were billed, and a
                       # retry starts the row afresh (ADR-0006). Nobody recorded
                       # a lost worker's calls, so none are listed for one.
                       **({"token_usage": _token_usage(job.agent_trace or [])}
                          if cause == "exception" else {})})


def reap_stuck_jobs() -> int:
    """Requeue (or fail, past the attempt cap) jobs whose worker died holding
    the claim. Returns the number of jobs changed.

    Every change is a conditional UPDATE that matches only the expired claim it
    read: still running, the same attempts count, and still no beat since the
    cutoff. So a heartbeat that commits after the read, or a newer claim, makes
    it match nothing, and the reaper can never undo a live job (ADR-0044). Only
    the rows an update actually changed count, and only they get an event
    (ADR-0045), sent once the claim lock is released.
    """
    cutoff = utcnow() - timedelta(seconds=JOB_LEASE_SECONDS)
    requeued: list[str] = []
    failed: list[str] = []
    changed_rows: dict[str, SectionJob] = {}
    cases: dict[str, str] = {}
    with _claim_lock, SessionLocal() as db:
        expired = _expired_claims(db, cutoff)
        # A section's claims spent waiting for a reading do not count against
        # it, and a reading job keeps what it checkpointed, its calls included,
        # because the next claim resumes from there (D-19).
        meta = {job_id: (kind, grounding) for job_id, kind, grounding in db.execute(
            select(SectionJob.id, SectionJob.kind, SectionJob.grounding).where(
                SectionJob.id.in_([job_id for job_id, _a in expired]))).all()} if expired else {}
        for job_id, attempts in expired:
            kind, grounding = meta.get(job_id, ("", None))
            waits = int((grounding or {}).get("waits") or 0) if kind != READING_KIND else 0
            still_expired = update(SectionJob).where(
                SectionJob.id == job_id, SectionJob.status == "running",
                SectionJob.attempts == attempts,
                func.coalesce(SectionJob.heartbeat_at, SectionJob.claimed_at) < cutoff,
            ).execution_options(synchronize_session=False)
            if attempts - waits >= MAX_SECTION_ATTEMPTS:
                changed = db.execute(still_expired.values(
                    status="failed", finished_at=utcnow(),
                    error=(f"worker lost after {attempts} attempt(s); "
                           f"lease of {JOB_LEASE_SECONDS}s expired"))).rowcount
                if changed:
                    failed.append(job_id)
            else:
                fresh = {} if kind == READING_KIND else {
                    # the next claim starts the row afresh, as a retry does
                    "agent_trace": [], "tokens_in": 0, "tokens_out": 0}
                changed = db.execute(still_expired.values(
                    status="queued", claimed_at=None, heartbeat_at=None, **fresh)).rowcount
                if changed:
                    requeued.append(job_id)
        if requeued or failed:
            # read in the same transaction, so each event says what the row was
            # when this sweep changed it, whatever claims it next
            changed_rows = {j.id: j for j in db.scalars(select(SectionJob).where(
                SectionJob.id.in_(requeued + failed))).all()}
            cases = dict(db.execute(select(Run.id, Run.case_id).where(
                Run.id.in_({j.run_id for j in changed_rows.values()}))).all())
        db.commit()
    for job_id in requeued + failed:
        log.warning("reaper recovered stuck section job %s", job_id)
    for job_id in requeued:
        job = changed_rows[job_id]
        audit.emit(settings, action="run.job_requeued", entity_type="run_section",
                   entity_id=f"{job.run_id}:{job.section_code}",
                   case_id=cases.get(job.run_id), run_id=job.run_id,
                   detail={"section": job.section_code, "job_id": job.id, "kind": job.kind,
                           "claims": job.attempts, "lease_seconds": JOB_LEASE_SECONDS})
    for job_id in failed:
        job = changed_rows[job_id]
        _emit_job_failed(job, cases.get(job.run_id), cause="lease_expired")
    for job_id in failed:
        # a terminal failure may complete its run — settle it
        _after_section(job_id)
    return len(requeued) + len(failed)


def _beat(job_id: str, attempt: int) -> bool:
    """Renew one job's lease. True when the row is still this claim's: running,
    with the attempts count it was claimed at. `updated_at` is written to itself
    so `onupdate` does not move it, because it decides the run view."""
    with SessionLocal() as db:
        changed = db.execute(update(SectionJob).where(
            SectionJob.id == job_id, SectionJob.status == "running",
            SectionJob.attempts == attempt,
        ).values(heartbeat_at=utcnow(), updated_at=SectionJob.updated_at)
            .execution_options(synchronize_session=False)).rowcount
        db.commit()
    return bool(changed)


def _beat_until(job_id: str, attempt: int, stop: threading.Event, interval: float) -> None:
    while not stop.wait(interval):
        try:
            if not _beat(job_id, attempt):
                # finished, or claimed again after this worker lost the lease:
                # either way there is nothing left to renew
                log.info("lease heartbeat for section job %s stopped: the job is no "
                         "longer running under this claim", job_id)
                return
        except Exception as exc:  # a failed beat must never take the job down
            log.warning("lease heartbeat for section job %s failed (%s); trying again",
                        job_id, type(exc).__name__)


@contextmanager
def _lease_heartbeat(job_id: str):
    """Renew `job_id`'s lease from a daemon thread for as long as the block runs
    (ADR-0044). A beat that matches no row ends it, and a failed beat is logged
    and tried again at the next interval; neither ever raises into the job."""
    with SessionLocal() as db:
        attempt = db.scalar(select(SectionJob.attempts).where(SectionJob.id == job_id))
    stop = threading.Event()
    beater = None
    # a non-positive interval would beat in a tight loop, so it beats not at all
    if attempt is not None and JOB_HEARTBEAT_SECONDS > 0:
        beater = threading.Thread(target=_beat_until,
                                  args=(job_id, attempt, stop, JOB_HEARTBEAT_SECONDS),
                                  name=f"cam-lease-{job_id[:8]}", daemon=True)
        beater.start()
    try:
        yield
    finally:
        stop.set()
        if beater is not None:
            beater.join(timeout=5.0)


def _claim_holds(db, job_id: str, attempt: int) -> bool:
    """The final-write fence (ADR-0044): whether this worker's claim on the job
    still stands, checked as the first statement of the transaction that writes
    its results. It is an UPDATE, not a read, so that the row stays held until
    that transaction commits: a reaper or a newer claim either lands first and
    this answers False, or waits and then finds the job settled."""
    return bool(db.execute(update(SectionJob).where(
        SectionJob.id == job_id, SectionJob.status == "running",
        SectionJob.attempts == attempt,
    ).values(updated_at=SectionJob.updated_at)
        .execution_options(synchronize_session=False)).rowcount)


def _superseded(job_id: str) -> None:
    log.warning("section job %s was claimed again while this worker ran it, so its "
                "results are discarded: the newer claim now owns the job", job_id)


class _ClaimLost(Exception):
    """A fence refused a write that a job makes to another job's row: the job
    was claimed again, so the worker that lost it writes and emits nothing more
    (ADR-0044)."""


def _ids_only(job: SectionJob, exc: Exception) -> dict:
    """The detail of a settlement whose own detail raised after the job's result
    was committed: only the keys that cannot fail, so the event is still written
    and the run's audit check still finds it (ADR-0045). The job is settled and
    the claim was this worker's, so the error is logged once, by its type, and
    never as a lost claim."""
    log.error("section job %s settled, but its event's detail could not be built (%s); "
              "it is recorded with its ids only", job.id, type(exc).__name__)
    return {"section": job.section_code, "kind": job.kind, "job_id": job.id,
            "claims": job.attempts}


# How long a run may sit with queued work and nothing claimable before it is
# treated as blocked. The claim lock is process-local, so on PostgreSQL another
# process's in-flight claim can hide the one claimable row for a moment — a
# zero-grace detector would fail a perfectly healthy run. A synchronous drain has
# no concurrent claimer and passes 0 deliberately.
BLOCKED_RUN_GRACE_SECONDS = limits.env_number("CAM_BLOCKED_RUN_GRACE_SECONDS", 120)


def fail_blocked_runs(grace_seconds: float | None = None) -> int:
    """Fail jobs on a run that can never progress, instead of hanging forever.

    A dependency cycle leaves every job `queued`: `_claim_next` finds nothing
    claimable and returns None, and `reap_stuck_jobs` cannot help because it only
    looks at jobs whose status is `running`. So the run sat at "running" with no
    error, no log and no notification — a silent permanent hang, which is the
    worst failure mode a pipeline can have.

    The predicate is deliberately narrow. A run legitimately has queued-but-unready
    jobs for as long as their dependencies are being drafted, so this fires only
    when the run is ADMITTED, has queued jobs, has NOTHING running, and nothing
    queued is claimable. Runs still at `queued` are excluded: the per-user
    admission cap parks them exactly like this on purpose.

    The JOBS are failed, not the run. `_maybe_finalize` returns early unless the
    run is queued or running, so failing the run directly would strand it with no
    CAM hand-off, no gap trailer and no completion event.
    """
    grace = BLOCKED_RUN_GRACE_SECONDS if grace_seconds is None else grace_seconds
    failed = 0
    blocked: list[tuple[str, str, dict]] = []
    with _claim_lock, SessionLocal() as db:
        # nothing here reads a run's frozen block, so it is not loaded (VF-03)
        active = db.scalars(select(Run).options(defer(Run.resolution))
                            .where(Run.status == "running")).all()
        for run in active:
            jobs = list(db.scalars(select(SectionJob).where(
                SectionJob.run_id == run.id)).all())
            queued = [j for j in jobs if j.status == "queued"]
            if not queued or any(j.status == "running" for j in jobs):
                continue
            statuses: dict[str, str] = {}
            for j in jobs:
                if j.kind in CONTENT_KINDS and (
                        j.section_code not in statuses
                        or (statuses[j.section_code] in _TERMINAL
                            and j.status not in _TERMINAL)):
                    statuses[j.section_code] = j.status
            readings = {j.id: j.status for j in jobs if j.kind == READING_KIND}
            if any(_job_ready(j, statuses, readings) for j in queued):
                continue
            # nothing is claimable and nothing is in flight: wait out the grace in
            # case a concurrent claimer is mid-flight, then call it blocked
            idle_for = _ms_between(max((j.claimed_at or j.updated_at or run.created_at)
                                       for j in jobs), utcnow())
            if grace and (idle_for is None or idle_for < grace * 1000):
                continue
            for job in queued:
                unmet = [c for c in (job.depends_on or [])
                         if statuses.get(c, "complete") not in _TERMINAL]
                job.status = "failed"
                job.finished_at = utcnow()
                # name the unmet dependencies, and say plainly that a retry cannot
                # help: depends_on is frozen on the job row from the run's
                # immutable snapshot, so only a NEW run picks up a template fix
                job.error = ("blocked: this run cannot progress. Unmet dependencies: "
                             + (", ".join(unmet) or "none resolvable")
                             + ". The dependency graph on this run is snapshotted and "
                               "cannot be repaired by retrying — fix the template's "
                               "depends_on and generate again.")
                failed += 1
            log.error("run %s blocked with %d queued job(s); failing them", run.id,
                      len(queued))
            blocked.append((run.id, run.case_id, {
                "queued": [j.section_code for j in queued],
                "unmet": sorted({c for j in queued for c in (j.depends_on or [])
                                 if statuses.get(c, "complete") not in _TERMINAL}),
                # the jobs it failed, so the run's audit check can settle each one
                "job_ids": [j.id for j in queued],
                # and the claims each had: the sweep fails a job without claiming
                # it, so a job blocked after a retry has its retry's claims
                "claims": {j.id: j.attempts for j in queued}}))
        db.commit()
    # Sent once the failures are committed and the claim lock is released: an
    # event sent before its commit can describe a change that never happened,
    # and one sent under the lock stops every worker claiming while the audit
    # service answers. Another orchestration process can send the same event
    # for the same run; the audit check tolerates that (ADR-0045).
    for run_id, case_id, detail in blocked:
        audit.emit(settings, action="run.blocked", entity_type="run", entity_id=run_id,
                   case_id=case_id, run_id=run_id, detail=detail)
    if failed:
        # let the ordinary derivation settle each affected run's status
        with SessionLocal() as db:
            blocked_runs = set(db.scalars(
                select(Run.id).where(Run.status == "running")).all())
        for run_id in blocked_runs:
            _maybe_finalize(run_id)
    return failed


def deliver_undelivered_runs(limit: int = 20) -> int:
    """Re-attempt the CAM hand-off for runs that drafted everything and delivered
    nothing (FR-D01). Self-healing, because the analyst has no way of knowing
    that the memo they paid for exists only as section rows: a run that settled
    with sections but no cam_id is always a delivery failure, never a state the
    product reaches on purpose. Returns how many runs were delivered."""
    with SessionLocal() as db:
        stranded = list(db.scalars(select(Run.id).where(
            Run.cam_id.is_(None),
            Run.status.in_(("complete", "partial", "failed")),
        ).order_by(Run.finished_at).limit(limit)).all())
    delivered = 0
    for run_id in stranded:
        with SessionLocal() as db:
            drafted = db.scalar(select(SectionJob.id).where(
                SectionJob.run_id == run_id, SectionJob.kind.in_(CONTENT_KINDS),
                SectionJob.status == "complete").limit(1))
        if not drafted:
            continue  # a wholly-failed run has nothing to hand over
        log.warning("re-attempting the CAM hand-off for stranded run %s", run_id)
        try:
            _maybe_finalize(run_id)
        except Exception:  # pragma: no cover - defensive, next sweep retries
            log.exception("CAM hand-off retry failed for run %s", run_id)
            continue
        with SessionLocal() as db:
            if db.get(Run, run_id).cam_id:
                delivered += 1
    return delivered


def _maybe_reap() -> None:
    global _last_reap
    now = time.monotonic()
    if now - _last_reap >= _REAP_INTERVAL_SECONDS:
        _last_reap = now
        try:
            reap_stuck_jobs()
        except Exception:  # pragma: no cover - defensive
            log.exception("reaper sweep failed")
        try:
            fail_blocked_runs()
        except Exception:  # pragma: no cover - defensive
            log.exception("blocked-run sweep failed")
        try:
            deliver_undelivered_runs()
        except Exception:  # pragma: no cover - defensive
            log.exception("undelivered-CAM sweep failed")


def run_placeholders(run, resolution: dict) -> dict:
    """The placeholder values that describe the TRANSACTION rather than one block.

    Every one of these is a fact about the deal, fixed when the run resolved, and
    every one is referenced by the bank's standing rules. They are built here, in
    the service that owns the resolution, and snapshotted onto the CAM so the
    conversational assistant can substitute the same rules against the same values
    without a cross-service call — and so a memo stays explicable years later even
    if the run's resolution is purged.
    """
    case_snap = resolution.get("case") or {}
    presentation = resolution.get("presentation") or {}
    return {
        "borrower_name": run.borrower_name,
        "case_type": (case_snap.get("review_type_label")
                      or case_snap.get("review_type", "")),
        "relationship": case_snap.get("relationship", ""),
        "today": utcnow().strftime("%Y-%m-%d"),
        "presentation_currency": display_currency(presentation.get("currency")),
        "exchange_rates": render_exchange_rates(presentation),
        "structured_transaction": "yes" if case_snap.get("structured_transaction") else "no",
        "guarantors": render_support_parties(case_snap.get("guarantor_count"),
                                             case_snap.get("guarantors"), "guarantor"),
        "insurers": render_support_parties(case_snap.get("insurer_count"),
                                           case_snap.get("insurers"), "insurer"),
        "repayment_support_dependent":
            "yes" if case_snap.get("repayment_support_dependent") else "no",
        # A run's `resolution` is immutable, so this reads whatever the snapshot
        # recorded. A snapshot taken before the field became a list genuinely does
        # not know the countries, and `render_country_codes` says "none stated"
        # rather than inventing one — the same rule the memo follows everywhere.
        "exposure_countries": render_country_codes(
            case_snap.get("exposure_countries") or []),
    }

# ------------------------------------------------------------ long documents
#
# D-19. A section's documents go to the model whole when they fit the call's
# document budget. A longer document is read in full first, part by part, by
# reading jobs; the section then gets the facts that reading took from every
# part, plus the passages most relevant to it, chosen from the whole document.
# Nothing is cut to its opening part, and whatever was not read is named, with
# its pages and why, in the sources, the trace and the memo's gap trailer. The
# plan itself is pure (cam.common.grounding); this is where it meets the
# database and the other services.

# A section waits for readings at most this many times, then drafts with what
# it has and names what was not read. A drafting call the provider rejects as
# too long halves the job's budget at most this many times.
MAX_READING_WAITS = 3
MAX_BUDGET_HALVINGS = 3

# The run fallbacks and bounds of the three long-document settings, used only
# where the table of limits does not carry them.
_GROUNDING_FALLBACK = {"grounding_budget_chars": (200_000, 20_000, 2_000_000),
                       "grounding_max_facts": (120, 20, 1_000),
                       "reading_facts_per_section": (12, 5, 80)}


class _Waiting(Exception):
    """The section went back to the queue to wait for a reading: it made no
    model call and settles nothing, so the caller returns before the
    completion write and before `_after_section`."""


def _grounding_setting(run, key: str) -> int:
    """A long-document setting as the run uses it: the snapshot's value held to
    the table of limits, or the shipped default when the snapshot lacks it."""
    if key in limits.RUN_SETTINGS and key in limits.MASTER and getattr(run, "id", None):
        return int(_run_setting(run, key))
    default, lo, hi = _GROUNDING_FALLBACK[key]
    value = (((getattr(run, "resolution", None) or {}).get("settings") or {})
             .get(key, default))
    try:
        number = float(value)
        value = int(number) if not isinstance(value, bool) and number.is_integer() else default
    except (TypeError, ValueError):
        value = default
    return min(hi, max(lo, value))


def _reading_reuse_enabled(run) -> bool:
    """Whether a reading made by an earlier run may be reused (A7): the run's
    snapshot of the switch, on by default."""
    default = getattr(limits, "RUN_SWITCHES", {}).get("reading_reuse_enabled", True)
    value = (((getattr(run, "resolution", None) or {}).get("settings") or {})
             .get("reading_reuse_enabled", default))
    return value if isinstance(value, bool) else bool(default)


# What a reading call's groups are sized for when neither the operator nor the
# provider names a longest reply (D-23): the fallback genai asks Claude for.
_READING_FALLBACK_CAP = 64_000


def _reading_output_cap() -> int:
    """The longest reply of one reading call, which sizes its groups of
    sections: the model's own maximum as genai reports it (D-23)."""
    return max(64, int(resolver.fetch_genai_config().get("max_output_tokens")
                       or _READING_FALLBACK_CAP))


def _rag_mode(settings_snap: dict) -> str:
    mode = settings_snap.get("rag_mode")
    if mode in ("off", "keyword", "embedding"):
        return mode
    return "embedding" if settings_snap.get("rag_enabled") else "off"


def _embedding_model_set_up() -> bool:
    """Only an OpenAI-compatible or Azure embedding endpoint ranks passages
    (A5). The mock embedder is a hash stand-in for offline work and never
    ranks real documents."""
    provider = (resolver.fetch_genai_config() or {}).get("embed_provider")
    if not isinstance(provider, str) and settings is not None:
        provider = getattr(settings, "genai_embed_provider", "")
    return str(provider or "").lower() in ("openai", "azure")


def _ranker(settings_snap: dict) -> str:
    """The passage ranking a run uses: `builtin` (BM25 over the document's own
    pages, no index needed) or `hybrid` (BM25 merged with the embedding ranking
    where a document is indexed). A stored rag_mode `off` or `keyword` reads as
    built-in, so old bundles and run snapshots keep working; `embedding` reads
    as hybrid only when an embedding model is set up."""
    if _rag_mode(settings_snap) != "embedding":
        return "builtin"
    return "hybrid" if _embedding_model_set_up() else "builtin"


def _section_query(resolution: dict, section: dict, prompt_payload: dict, *, code: str,
                   industry: str = "", subject_name: str = "") -> G.Query:
    """The section's subject, as the ranking and the reading pass search for
    it: its title, its KPI and metric names, its table rows and headings, and
    the content words of its prompt (never the prompt's instruction wording)."""
    kpis = (resolution.get("kpis_by_industry") or {}).get(industry or "")
    if kpis is None:
        kpis = resolution.get("kpis") or []
    names = [str(k.get("name") or "")
             for k in kpis_for_section([k for k in kpis if isinstance(k, dict)], code)]
    checks = prompt_payload.get("checks") or {}
    names += [str(h) for h in checks.get("headings") or [] if isinstance(h, str)]
    for spec in checks.get("table_specs") or []:
        if isinstance(spec, dict):
            names += [str(r) for r in (spec.get("rows") or []) + (spec.get("rows_required") or [])
                      if isinstance(r, str)]
    title = str(prompt_payload.get("section_name") or section.get("name") or code)
    return G.section_query(title=title, metric_names=names,
                           prompt_text=str(prompt_payload.get("prompt_text") or ""),
                           subject_name=subject_name)


def section_focus(resolution: dict, section_code: str, industry: str = "") -> dict:
    """One section as a reading job names it: `{section_code, name, focus}`,
    the focus being the section's query words without a subject name, so one
    reading serves every party's block of a per-entity section."""
    section = next((s for s in resolution.get("sections") or []
                    if s.get("section_code") == section_code), {}) or {}
    prompt = ((section.get("prompt_by_industry") or {}).get(industry or "")
              or section.get("prompt") or {})
    payload = prompt.get("payload") or {}
    query = _section_query(resolution, section, payload, code=section_code, industry=industry)
    return {"section_code": section_code,
            "name": str(payload.get("section_name") or section_code)[:160],
            "focus": query.text()[:600]}


def _reading_rows(run_id: str, doc_ids: set[str] | None = None) -> list[dict]:
    """The run's reading jobs, as `grounding.reading_view` reads them."""
    if SessionLocal is None or not run_id:
        return []
    with SessionLocal() as db:
        rows = db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.kind == READING_KIND)).all()
    out = []
    for j in rows:
        g = j.grounding or {}
        if doc_ids is not None and g.get("doc_id") not in doc_ids:
            continue
        out.append({"job_id": j.id, "doc_id": g.get("doc_id"), "status": j.status,
                    "updated_at": iso(j.updated_at) if j.updated_at else "",
                    "grounding": g, "facts": j.facts or []})
    return out


def _pages_total(text: str, page_map: list[dict]) -> int | None:
    entries = G.page_entries(page_map, len(text or ""))
    return len(entries) or None


def _pages_read(text: str, page_map: list[dict], read: list) -> str:
    """`pp. 1–300`, or `all 900000 characters` for a document without pages."""
    if not G.page_entries(page_map, len(text or "")):
        covered = sum(e - s for s, e in G.union(read))
        return (f"all {len(text)} characters" if covered >= len(text or "")
                else f"{covered} of {len(text)} characters")
    return G.range_locator(text, page_map, list(read)) or ""


def _passage_records(text: str, page_map: list[dict], passages: list) -> list[dict]:
    out = []
    for p in passages:
        if p.labels:
            label = G.render_sheets(p.labels)
        elif p.pages:
            label = G.render_pages(p.pages)
        else:
            label = G.render_passages(p.numbers)
        out.append({"pages": [min(p.pages), max(p.pages)] if p.pages else [],
                    "label": label, "chars": p.end - p.start, "score": round(p.score, 2)})
    return out


def _passages_locator(page_map: list[dict], passages: list) -> tuple[str, str, list[int]]:
    """`(kind, locator, pages)` of the passages a document was sent as."""
    pages = sorted({n for p in passages for n in p.pages})
    if pages:
        labels = locators.labels_for(page_map, pages)
        return (locators.KIND_PAGES,
                locators.describe(locators.KIND_PAGES, labels or pages, None,
                                  page_unit="sheet" if labels else "page"), pages)
    numbers = [n for p in passages for n in p.numbers]
    return (getattr(locators, "KIND_PASSAGES", "passages"), G.render_passages(numbers), [])


# What intake records about a file, as the reasons of 3.9.
_CUT_REASONS = {"chars": "extract_limit", "rows": "rows_limit", "rows_old": "rows_limit_old",
                "formulas_uncomputed": "formulas_uncomputed", "decode": "decode"}


def _intake_unread(meta: dict, text: str, page_map: list[dict]) -> list[dict]:
    """The cuts and image-only pages intake recorded, as unread entries."""
    out: list[dict] = []
    for cut in (meta or {}).get("extract_cuts") or []:
        if not isinstance(cut, dict) or cut.get("kind") not in _CUT_REASONS:
            continue
        reason = _CUT_REASONS[cut["kind"]]
        if cut["kind"] == "chars":
            pages = "the end of the file"
        elif cut.get("sheet"):
            pages = f"sheet {cut['sheet']}"
        else:
            pages = "the file"
        out.append({"pages": pages, "reason": reason,
                    "words": G.reason_words(reason, kept=cut.get("kept"), sheet=cut.get("sheet"),
                                            cells=cut.get("cells"),
                                            replaced=cut.get("replaced"))})
    by_reason: dict[str, list[int]] = {}
    for entry in (meta or {}).get("empty_pages") or []:
        if isinstance(entry, dict) and isinstance(entry.get("page"), int):
            by_reason.setdefault(str(entry.get("reason") or "no_text_layer"), []).append(
                entry["page"])
    for reason, pages in by_reason.items():
        out.append({"pages": G.render_pages(pages), "reason": reason,
                    "words": G.reason_words(reason)})
    return out


def _document_source(ref: dict, ip: "G.ItemPlan | None" = None, *, meta: dict | None = None,
                     view: "G.ReadingView | None" = None, text: str = "",
                     page_map: list[dict] | None = None, file_pages: int = 0) -> dict:
    """One entry of `SectionJob.sources`: a document this block was drafted from,
    with the TIGHTEST locator its evidence supports, and how it was read (D-19).

    `whole` / `whole document` for a document sent whole. For one longer than
    the call holds, the pages (a workbook's sheets) or passage numbers of the
    passages sent, and whether it was read in full in parts before drafting
    or not read in full. A memo that said "pp. 4-7" for a format carrying no
    pages would be inventing precision a reviewer cannot check — the rule
    ADR-0009 applies to figures.

    `locator` and the reading line are rendered here, once, and stored with the
    entry: the sources trailer in the memo and the workspace then cannot word
    the same evidence differently.
    """
    page_map = page_map or []
    mode = ip.mode if ip is not None else "whole"
    if mode == "whole":
        kind, locator, pages = locators.KIND_WHOLE, locators.WHOLE_DOCUMENT, []
    else:
        kind, locator, pages = _passages_locator(page_map, ip.passages)
    doctype_code = ref.get("doctype_code", "")
    # one entry per reason, its stretches under one prefix (VA-12)
    unread = [{"pages": grp["pages"], "reason": grp["reason"], "words": grp["words"]}
              for grp in G.group_unread(text or "", page_map,
                                        ip.unread if ip is not None else [])]
    intake = _intake_unread(meta or {}, text, page_map)
    if not file_pages:
        unread += intake
    entry = {
        "doc_id": ref.get("doc_id", ""),
        "label": ref.get("label", ""),
        # named in the appendix beside the label: a locator a reviewer cannot
        # resolve to a file is not a citation
        "filename": ref.get("filename", "") or "",
        "doctype_code": doctype_code,
        # one definition of "external", shared with the boundary that keeps this
        # material out of the fact extractor (ADR-0026)
        "external": external_queries.is_external(doctype_code),
        "kind": kind,
        "pages": pages,
        "chunks": [],
        "locator": locator,
        "read": mode,
        "chars": len(text or ""),
        "pages_total": _pages_total(text, page_map),
        "parts": view.parts if mode == "parts" and view is not None else 0,
        "pages_read": (_pages_read(text, page_map, view.read)
                       if mode == "parts" and view is not None else ""),
        "facts": ip.facts if ip is not None else 0,
        "passages": _passage_records(text, page_map, ip.passages) if ip is not None else [],
        "ranker": ip.ranker if ip is not None else "",
        "page_scores_used": ip.page_scores_used if ip is not None else 0,
        "offline": bool(view.offline) if mode == "parts" and view is not None else False,
        "unread": unread,
        "reading_job_ids": list(view.job_ids) if view is not None and mode == "parts" else [],
        "reading_line": "",
    }
    if file_pages:
        # Sent as the PDF file itself (D-25): the model was sent every page's
        # picture, so no page of it went unread. What intake could not read
        # is what the platform has no text of, and figures from those pages
        # are not checked against it: said as such, never as "not read".
        entry["form"] = "file"
        entry["file_pages"] = int(file_pages)
        if intake:
            entry["unchecked"] = intake
    if mode == "parts" and view is not None:
        entry["reading_status"] = "complete" if _read_in_full(view, unread) else "partial"
        line = (f"{_reading_words(view, unread)} ({entry['pages_read']}); "
                f"{_unread_words(unread)}{_count(entry['facts'], 'fact')} used")
        if view.reused_from:
            # which parts came from which earlier run: "reused from run <id>"
            # alone only when every part did (RC-REUSE-LINE)
            line += f"; {_reuse_words(view)}"
            entry["reused_from"] = list(view.reused_from)
            entry["reused_parts"] = [{"run_id": e["run_id"], "parts": list(e["parts"])}
                                     for e in getattr(view, "reused_parts", None) or []]
        entry["reading_line"] = line
    return entry


def _reuse_words(view) -> str:
    """The reuse clause of a reading's lines, from its view; a view with no
    part list (built by a caller that does not fill it) names the runs as
    before."""
    words = G.reuse_words(getattr(view, "reused_parts", None) or [], view.parts)
    return words or f"reused from run {', '.join(view.reused_from)}"


def _read_in_full(view, unread: list[dict]) -> bool:
    """Whether a reading in parts may be said to be read in full: every part
    read for this section and nothing named as not read (VA-08)."""
    return getattr(view, "status", "") == "complete" and not unread


def _reading_words(view, unread: list[dict]) -> str:
    """`read in full in 6 parts`, or `read in 6 parts` when pages were not read,
    with `by the offline stand-in, not a model` when no model read it."""
    by = " by the offline stand-in, not a model" if getattr(view, "offline", False) else ""
    full = "in full " if _read_in_full(view, unread) else ""
    return f"read {full}in {_parts_words(view.parts)}{by}"


def _unread_words(unread: list[dict]) -> str:
    """`pages not read: pp. 101–150; ` for a reading with pages not read."""
    pages = _unread_pages(unread)
    return f"pages not read: {pages}; " if pages else ("pages not read; " if unread else "")


def _count(n, noun: str) -> str:
    n = int(n or 0)
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _unreadable_source(ref: dict) -> dict:
    """A file nothing could be read from, named in the section it was mapped to
    (3.12): `read: none`, with its reason."""
    reason = ref.get("reason") or "no_text"
    return {"doc_id": ref.get("doc_id", ""), "label": ref.get("label", ""),
            "filename": ref.get("filename", "") or "",
            "doctype_code": ref.get("doctype_code", ""), "external": False,
            "kind": locators.KIND_WHOLE, "pages": [], "chunks": [], "locator": "not read",
            "read": "none", "chars": 0, "pages_total": None, "parts": 0, "pages_read": "",
            "facts": 0, "passages": [], "ranker": "", "page_scores_used": 0,
            "offline": False,
            "unread": [{"pages": "all pages", "reason": reason,
                        "words": G.reason_words(reason)}],
            "reading_job_ids": [], "reading_line": ""}


def _external_source(doc: dict) -> dict:
    """Connector material, cited like any other grounding and visibly marked
    (ADR-0026)."""
    return {**_document_source({"doc_id": "", "label": doc.get("label", ""),
                                "doctype_code": doc.get("doctype_code", "")},
                               text=doc.get("text") or "")}


@dataclass
class _Grounding:
    """What a section's calls are sent, and the record of how it was chosen."""
    docs: list[dict]
    rac_text: str
    facts: list[dict]
    facts_left_out: int
    source_numbers: list[str]
    sources: list[dict]
    records: list[dict]
    grounding_empty: bool
    needs: list[dict]
    budget: int
    query: G.Query
    meta: dict = field(default_factory=dict)
    # CPS Theme A2: the documents this section was drafted from, with their text
    # and page maps, for locating each fact's quote (citations.anchor_facts).
    # The worker's own record: popped with the plan, never sent to genai.
    anchor_docs: list[dict] = field(default_factory=list)


def _reading_note(it: "G.Item", ip: "G.ItemPlan") -> dict:
    """The `reading` field genai turns into the line before a document read in
    parts or sent as passages (2.13); one rule, shared with the chat path."""
    return G.reading_note(it.text or "", it.page_map, ip, it.reading)


def _record_line(head: str, ip: "G.ItemPlan", view, pages_read: str, locator: str,
                 unread: list[dict] | None = None, file_pages: int = 0,
                 unchecked: list[dict] | None = None) -> str:
    if ip.mode == "whole" and file_pages:
        line = f"{head}: sent whole as the PDF file ({_count(file_pages, 'page')})"
        pages = _unread_pages(unchecked or [])
        return line + (f"; no text of {pages} to check figures against" if pages else "")
    if ip.mode == "whole":
        return f"{head}: sent whole"
    if ip.mode == "parts" and view is not None:
        unread = list(unread or [])
        line = (f"{head}: {_reading_words(view, unread)} ({pages_read}); "
                f"{_unread_words(unread)}{_count(ip.facts, 'fact')}; passages {locator}")
        if view.reused_from:
            line += f"; {_reuse_words(view)}"
        return line
    return f"{head}: not read in full; passages {locator}"


# ---- PDFs sent as the file itself (D-25, ADR-0053) -----------------------------

_PDF = "application/pdf"
# A PDF intake could not open, or one locked by a password, is never offered as
# a file: the model's endpoint could not read it either.
_UNSENDABLE = ("password", "parse_error")


def _files_allowed() -> dict:
    """genai's limits for PDFs sent as the file itself (D-25): `{"enabled":
    True, "page_tokens", "max_pages", "max_request_bytes", "max_files"}`, or {}
    when no file may be sent: switched off, a provider that takes none, one
    that refused a file, or genai not answering."""
    try:
        block = (resolver.fetch_genai_config() or {}).get("document_objects") or {}
    except Exception:  # noqa: BLE001 - genai unreadable: text, as before
        return {}
    return block if isinstance(block, dict) and block.get("enabled") is True else {}


def _whole_number(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _file_offers(metas: dict[str, dict]) -> dict[str, dict]:
    """`doc_id -> {"pages", "bytes"}` for each document that is a PDF the
    document service described, with its pages, size and sha256 known."""
    offers: dict[str, dict] = {}
    for doc_id, meta in (metas or {}).items():
        file = (meta or {}).get("file") or {}
        if file.get("media_type") != _PDF or (meta.get("no_text_reason") or "") in _UNSENDABLE:
            continue
        pages, size = _whole_number(file.get("pages")), _whole_number(file.get("size_bytes"))
        if pages and size and isinstance(file.get("sha256"), str) and file["sha256"]:
            offers[doc_id] = {"pages": pages, "bytes": size}
    return offers


def _files_for(run, items: list, plan, metas: dict[str, dict], budget: int,
               only: set[str] | None) -> dict[str, int]:
    """`doc_id -> tokens` for the PDFs this call sends as the file itself
    (G.choose_files), or {} when genai says no file may be sent."""
    if only is not None and not only:
        return {}
    allowed = _files_allowed()
    offers = _file_offers(metas) if allowed else {}
    if not offers:
        return {}
    knowledge = ((getattr(run, "resolution", None) or {}).get("knowledge") or {})
    fixed = len(knowledge.get("text") or "") if knowledge.get("status") == "used" else 0
    return G.choose_files(items, plan, offers, budget=budget,
                          page_tokens=allowed["page_tokens"], max_pages=allowed["max_pages"],
                          max_request_bytes=allowed["max_request_bytes"],
                          max_files=allowed["max_files"], fixed_chars=fixed, only=only)


def _offered_files(docs) -> set[str]:
    """The documents a call's payload offers as files."""
    return {d["file"]["doc_id"] for d in docs or []
            if isinstance(d, dict) and isinstance(d.get("file"), dict) and d["file"].get("doc_id")}


def _sent_files(resp, base: dict) -> set[str] | None:
    """The files a call sent, when they are not all the plan offered (D-25):
    genai sent the rest as text. None when it sent them all, or the call
    offered none. A reply that says nothing of its files sent none."""
    offered = _offered_files(base.get("grounding_docs"))
    if not offered:
        return None
    report = resp.get("document_objects") if isinstance(resp, dict) else None
    if not isinstance(report, dict):
        return set()
    sent = {d for d in report.get("sent") or [] if isinstance(d, str)} & offered
    return sent if sent != offered else None


def _files_fields(resp) -> dict:
    """A call's files for its trace entry (D-25): how many went as the PDF,
    their pages, how many went as text and why. Counts and codes only. Empty
    for a call that offered none, so its entry keeps the keys it had."""
    report = resp.get("document_objects") if isinstance(resp, dict) else None
    if not isinstance(report, dict):
        return {}
    as_text = report.get("as_text") if isinstance(report.get("as_text"), dict) else {}
    out = {"files_sent": len(report.get("sent") or []),
           "file_pages": _whole_number(report.get("pages"))}
    if as_text:
        out["files_as_text"] = len(as_text)
        out["files_as_text_reasons"] = sorted({str(v)[:40] for v in as_text.values()})
    if isinstance(report.get("fallback"), str):
        out["files_fallback"] = report["fallback"][:40]
    return {"document_objects": out}


def _grounding_for(run, job, *, allow_wait: bool, section: dict, prompt_payload: dict,
                   placeholders: dict, files_only: set[str] | None = None) -> _Grounding:
    """Plan what every model call of this section is sent (D-19).

    Reads `run` and `job` with getattr, because tests drive the payload with
    SimpleNamespace runs and jobs that carry no id, no grounding and no
    database. When the section's items fit its budget they all go whole and
    neither the database nor the embedding ranker is touched."""
    resolution = getattr(run, "resolution", None) or {}
    run_id = getattr(run, "id", "") or ""
    jg = dict(getattr(job, "grounding", None) or {})
    code = getattr(job, "section_code", "")
    settings_snap = resolution.get("settings") or {}
    query = _section_query(resolution, section, prompt_payload, code=code,
                           industry=getattr(job, "subject_industry", "") or "",
                           subject_name=getattr(job, "subject_name", "") or "")
    budget = int(jg.get("budget_chars") or _grounding_setting(run, "grounding_budget_chars"))
    max_facts = _grounding_setting(run, "grounding_max_facts")

    items: list[G.Item] = []
    refs: dict[str, dict] = {}
    metas: dict[str, dict] = {}
    for ref in getattr(job, "input_docs", None) or []:
        if ref["doc_id"] in refs:
            continue  # a file tagged with two of the section's doctypes is read once
        extract = resolver.fetch_document_extract(ref["doc_id"])
        refs[ref["doc_id"]] = ref
        metas[ref["doc_id"]] = extract
        items.append(G.Item(key=ref["doc_id"], kind="document", label=ref.get("label", ""),
                            doctype_code=ref.get("doctype_code", ""),
                            text=extract.get("text") or "",
                            page_map=list(extract.get("page_map") or [])))
    doc_items = list(items)

    # ADR-0054: CPS's figures of record, a platform-supplied grounding item like
    # the RAC parameters below, sent whole ahead of every document. Inert when the
    # run carries no cps_input.
    cps = resolution.get("cps_input") or {}
    if cps.get("text"):
        items.insert(0, G.Item(key="cps", kind="cps", label=_cps_label(cps),
                               doctype_code=CPS_DOCTYPE, text=cps["text"]))

    # External-intelligence grounding: fetched once per run and snapshotted in
    # resolution["connector_context"] (see create_run). THIS SECTION'S OWN
    # results, resolved against THIS BLOCK's subject.
    externals: list[dict] = []
    if prompt_payload.get("uses_external_context"):
        externals = external_queries.select(prompt_payload.get("external_queries") or [],
                                            placeholders, resolution.get("connector_context") or {})
        for i, doc in enumerate(externals):
            items.append(G.Item(key=f"ext:{i}", kind="external", label=doc.get("label", ""),
                                doctype_code=doc.get("doctype_code", ""),
                                text=doc.get("text") or ""))

    # ADR-0012: the target-market parameters, as a grounding DOCUMENT, own
    # party's and the transaction's only.
    if prompt_payload.get("uses_rac_parameters"):
        from cam.common.rac import render_parameters
        parameters = [c for c in (resolution.get("checklist") or []) if c.get("kind") == "rac"]
        own = getattr(job, "subject_name", "")
        if own:
            parameters = [c for c in parameters
                          if not c.get("party_name") or c.get("party_name") == own]
        block = render_parameters(parameters)
        if block:
            items.append(G.Item(key="rac", kind="rac",
                                label="Risk acceptance criteria · negotiated parameters",
                                doctype_code="rac_criteria", text=block))

    # Section interlinking (FR-D08): the OUTPUT of the sections this one depends
    # on, every party's block of each, in declared order. A dependency that
    # failed is named to the model and in the trailer; one skipped is in the
    # trace, as the trailer already lists skipped sections.
    missing: list[dict] = []
    dep_records: list[dict] = []
    dep_codes = getattr(job, "depends_on", None) or []
    if dep_codes and SessionLocal is not None and run_id:
        with SessionLocal() as db:
            rows = list(db.scalars(select(SectionJob).where(
                SectionJob.run_id == run_id, SectionJob.kind.in_(CONTENT_KINDS),
                SectionJob.section_code.in_(dep_codes))).all())
        grouped: dict[str, list[SectionJob]] = {}
        for r in rows:
            grouped.setdefault(r.section_code, []).append(r)
        for dcode in dep_codes:
            for row in sorted(grouped.get(dcode, []), key=lambda r: r.subject_name or ""):
                subject = f" — {row.subject_name}" if row.subject_name else ""
                name = f"{row.name or dcode}{subject}"
                label = f"Section output · {name}"
                key = f"dep:{dcode}:{row.subject_name or ''}"
                if row.status == "complete" and (row.content or "").strip():
                    items.append(G.Item(key=key, kind="section_output", label=label,
                                        doctype_code="section_output", text=row.content or ""))
                elif row.status == "failed":
                    missing.append({"key": key, "label": label, "name": name})
                    dep_records.append({"kind": "section_output", "label": label, "name": name,
                                        "read": "none", "reason": "failed",
                                        "line": f"{name}: not available (it failed to draft)"})
                elif row.status == "skipped":
                    dep_records.append({"kind": "section_output", "label": label, "name": name,
                                        "read": "none", "reason": "skipped",
                                        "line": f"{name}: not available (it was skipped)"})

    can_wait = False
    ranker_notes: dict[str, str] = {}
    readings: list[dict] = []
    if sum(len(it.text or "") for it in items) > budget:
        readings = _reading_rows(run_id, set(refs))
        cancelled = getattr(run, "status", "") == "cancelled"
        can_wait = (allow_wait and int(jg.get("waits") or 0) < MAX_READING_WAITS
                    and not cancelled)
        for it in doc_items:
            it.reading = G.reading_view(
                [r for r in readings if r["doc_id"] == it.key], section_code=code,
                sha256=metas[it.key].get("sha256"), can_wait=can_wait,
                text_len=len(it.text or ""), page_map=it.page_map, text=it.text or "")
        ranker = _ranker(settings_snap)
        if ranker == "hybrid" and doc_items:
            try:
                retrieved = resolver.retrieve_chunks([it.key for it in doc_items], query.text(),
                                                     50, "embedding")
            except Exception:
                retrieved = {}
            # a hit with no character span pins no unit, so it ranks nothing
            hits = {e.get("doc_id"): [h for h in e.get("chunks") or []
                                      if isinstance(h, dict) and h.get("char_end")]
                    for e in (retrieved or {}).get("results") or [] if isinstance(e, dict)}
            for it in doc_items:
                if hits.get(it.key):
                    it.hits = hits[it.key]
                else:
                    ranker_notes[it.key] = "embedding ranking unavailable, built-in ranking used"
        elif _rag_mode(settings_snap) == "embedding":
            for it in doc_items:
                ranker_notes[it.key] = ("no embedding model is set up, "
                                        "built-in ranking used")
    plan = G.plan_call(items, budget=budget, max_facts=max_facts, query=query)
    # D-25: the PDFs this plan sends whole that may go as the file itself,
    # where the budget has room for their pages' pictures. `files_only` is the
    # set a call reported it sent, when the plan is made again to say so.
    files = _files_for(run, items, plan, metas, budget, files_only)
    grounding_empty = bool(getattr(job, "input_docs", None)) and not any(
        (it.text or "").strip() or it.key in files for it in doc_items)

    needs: list[dict] = []
    if can_wait:
        for it, ip in zip(items, plan.items):
            if it.kind != "document" or ip.mode == "whole" or it.reading is None:
                continue
            view = it.reading
            if view.status == "pending":
                needs.append({"kind": "pending", "doc_id": it.key, "job_ids": [
                    r["job_id"] for r in readings
                    if r["doc_id"] == it.key and r["status"] in ("queued", "running")
                    and (r["grounding"] or {}).get("set_id") == view.set_id]})
            elif view.status == "none":
                needs.append({"kind": "new", "doc_id": it.key, "ref": refs[it.key],
                              "sha256": metas[it.key].get("sha256"),
                              "text_chars": len(it.text or "")})
            elif (view.status == "partial"
                  and (getattr(job, "kind", "") == "regeneration" or jg.get("retried"))
                  and view.set_id not in (jg.get("rereads") or [])):
                parts = sorted({u["part"] for u in view.unread
                                if u.get("reason") in G.PASSABLE_REASONS and u.get("part")})
                if parts:
                    needs.append({"kind": "reread", "doc_id": it.key, "set_id": view.set_id,
                                  "parts": parts})

    by_key = {ip.key: ip for ip in plan.items}
    whole_docs: list[dict] = []
    other_docs: list[dict] = []
    for it, ip in zip(items, plan.items):
        doc = {"doctype_code": it.doctype_code, "label": it.label, "text": G.item_text(it, ip)}
        if it.kind == "document" and ip.mode in ("parts", "passages"):
            doc["reading"] = _reading_note(it, ip)
        if it.key in files:
            offer = (metas.get(it.key) or {}).get("file") or {}
            doc["file"] = {"doc_id": it.key, "case_id": getattr(run, "case_id", "") or "",
                           "media_type": _PDF, "sha256": offer.get("sha256") or "",
                           "pages": offer.get("pages"), "bytes": offer.get("size_bytes"),
                           "est_tokens": files[it.key]}
        (whole_docs if ip.mode == "whole" else other_docs).append(doc)
    for m in missing:
        other_docs.append({"doctype_code": "section_output", "label": m["label"], "text": "",
                           "reading": {"mode": "missing", "pages_total": None, "chars": 0,
                                       "parts": 0, "unread": "it failed to draft"}})
    # A6: whole documents first, then passages, each in the section's fixed
    # order (the section master's document types, then upload order), so the
    # calls that share a prefix share it byte for byte.
    docs = whole_docs + other_docs

    numbers: set[str] = set()
    for it, ip in zip(doc_items, [by_key[i.key] for i in doc_items]):
        if ip.mode == "parts" and it.reading is not None:
            for s, e in it.reading.read:
                numbers |= extract_numbers((it.text or "")[s:e])

    sources: list[dict] = []
    records: list[dict] = []
    if cps.get("text"):
        # named first in the section's sources, so AI CAM's own Sources trailer
        # says the figures came from CPS (ADR-0054)
        sources.append({**_document_source({"doc_id": "", "label": _cps_label(cps),
                                            "doctype_code": CPS_DOCTYPE}, text=cps["text"]),
                        "cps": True})

    def unreadable(ref: dict) -> None:
        src = _unreadable_source(ref)
        sources.append(src)
        records.append({"doc_id": src["doc_id"], "label": src["label"], "kind": "document",
                        "read": "none", "reason": ref.get("reason") or "no_text",
                        "unread": src["unread"],
                        "line": f"{_source_head(src)}: not read ({src['unread'][0]['words']})"})

    for it in doc_items:
        ip = by_key[it.key]
        file_pages = int(((metas.get(it.key) or {}).get("file") or {}).get("pages") or 0) \
            if it.key in files else 0
        if not (it.text or "").strip() and not file_pages:
            # a file that read as an empty string grounded nothing, and is named
            # as not read rather than left out of the sources (VA-14)
            unreadable({**refs[it.key],
                        "reason": metas[it.key].get("no_text_reason") or "no_text"})
            continue
        view = it.reading if ip.mode == "parts" else None
        src = _document_source(refs[it.key], ip, meta=metas[it.key], view=view, text=it.text,
                               page_map=it.page_map, file_pages=file_pages)
        sources.append(src)
        head = _source_head(src)
        records.append({
            "doc_id": it.key, "label": it.label, "kind": "document", "read": ip.mode,
            "chars": ip.chars, "share": ip.share, "sent_chars": ip.sent_chars,
            "parts": src["parts"], "pages_read": src["pages_read"], "facts": ip.facts,
            "passages": [{k: p[k] for k in ("pages", "chars", "score")}
                         for p in src["passages"]],
            "ranker": ip.ranker, "ranker_note": ranker_notes.get(it.key, ""),
            "page_scores_used": ip.page_scores_used, "trimmed": ip.trimmed,
            "offline": src["offline"], "unread": src["unread"],
            "reading_job_ids": src["reading_job_ids"],
            **({"reused_from": src["reused_from"],
                "reused_parts": src.get("reused_parts") or []}
               if src.get("reused_from") else {}),
            **({"reading_status": src["reading_status"]} if src.get("reading_status") else {}),
            **({"form": "file", "file_pages": file_pages,
                **({"unchecked": src["unchecked"]} if src.get("unchecked") else {})}
               if file_pages else {}),
            "line": _record_line(head, ip, view, src["pages_read"], src["locator"],
                                 src["unread"], file_pages=file_pages,
                                 unchecked=src.get("unchecked"))})
    for ref in jg.get("unreadable") or []:
        if isinstance(ref, dict):
            unreadable(ref)
    for i, doc in enumerate(externals):
        ip = by_key[f"ext:{i}"]
        if resolver.NOT_PERFORMED not in (doc.get("label") or ""):
            # A stand-in for a search that did not happen is NOT a source:
            # nothing was read, and the gap trailer reports it as not performed.
            sources.append(_external_source(doc) if ip.mode == "whole" else
                           {**_document_source({"doc_id": "", "label": doc.get("label", ""),
                                                "doctype_code": doc.get("doctype_code", "")},
                                               ip, text=doc.get("text") or "")})
        records.append({"kind": "external", "label": doc.get("label", ""), "read": ip.mode,
                        "chars": ip.chars, "share": ip.share, "sent_chars": ip.sent_chars,
                        "line": f"{doc.get('label', '')}: "
                                + ("sent whole" if ip.mode == "whole" else "passages only")})
    for it, ip in zip(items, plan.items):
        if it.kind in ("rac", "section_output", "cps"):
            records.append({"kind": it.kind, "label": it.label, "read": ip.mode,
                            "chars": ip.chars, "share": ip.share, "sent_chars": ip.sent_chars,
                            "line": f"{it.label}: "
                                    + ("sent whole" if ip.mode == "whole" else "passages only")})
    records += dep_records

    rac_text = next((G.item_text(it, ip) for it, ip in zip(items, plan.items)
                     if it.kind == "rac"), "")
    anchor_docs = [{"doc_id": it.key, "label": it.label,
                    "filename": (refs.get(it.key) or {}).get("filename", "") or "",
                    "kind": "document", "text": it.text or "",
                    "page_map": list(it.page_map or [])}
                   for it in doc_items if (it.text or "").strip()]
    if cps.get("text"):
        anchor_docs.insert(0, {"doc_id": "", "label": _cps_label(cps), "filename": "",
                               "kind": "cps", "text": cps["text"], "page_map": []})
    return _Grounding(docs=docs, rac_text=rac_text, facts=plan.facts,
                      facts_left_out=plan.facts_left_out, source_numbers=sorted(numbers),
                      sources=sources, records=records, grounding_empty=grounding_empty,
                      needs=needs, budget=budget, query=query, anchor_docs=anchor_docs,
                      meta={"budget_chars": budget, "max_facts": max_facts,
                            "facts_from_reading": len(plan.facts),
                            **({"files_offered": len(files)} if files else {}),
                            "query_words": list(query.words[:12]),
                            **({"facts_left_out_by_plan": plan.facts_left_out}
                               if plan.facts_left_out else {})})


def _used_knowledge(run: Run) -> dict:
    """The knowledge-base block the run froze (ADR-0048), or {} when it was
    drafted without one: switched off, empty, unread, or a run from before.

    The switch is read at each call, as the chat reads it at chat time: an
    operator who sets CAM_KNOWLEDGE_BLOCK_ENABLED=false, say after a name was
    found in a guide, stops the block a run already froze from being sent."""
    if settings is not None and not settings.knowledge_block_enabled:
        return {}
    knowledge = (run.resolution or {}).get("knowledge") or {}
    if knowledge.get("status") == "used" and (knowledge.get("text") or "").strip():
        return knowledge
    return {}


def _knowledge_fields(run: Run) -> dict:
    """`{"knowledge_block": text}` for every model call of a memo drafted with
    one, the same bytes each time so the provider can cache them (D-15). Empty
    otherwise, so a payload without a block is exactly what it was before."""
    knowledge = _used_knowledge(run)
    return {"knowledge_block": knowledge["text"]} if knowledge else {}


def _section_payload(run: Run, job: SectionJob, *, allow_wait: bool = False,
                     files_only: set[str] | None = None) -> dict:
    resolution = run.resolution
    section = next(s for s in resolution["sections"] if s["section_code"] == job.section_code)
    # WHAT THIS BLOCK'S PARTY DOES. A per-entity section is drafted once per party,
    # and a party need not do what the transaction does: a steel obligor may be
    # guaranteed by a bank and insured by an ECA. Where the party stated its own
    # industry, this block is written under THAT industry's prompt, name and
    # framework; where it did not, the transaction's stand in — which is exactly
    # the behaviour before parties could carry an industry.
    subject_industry = getattr(job, "subject_industry", "") or ""
    prompt = (section.get("prompt_by_industry") or {}).get(subject_industry) \
        or section["prompt"]
    prompt_payload = prompt["payload"]
    industry_name = (resolution.get("industry_names") or {}).get(subject_industry) \
        or resolution.get("industry_name", "")

    # The central KPI framework is DELINKED by default: a section's sector metrics
    # belong in that section's industry-specific prompt, not in a block injected
    # into a generic one. The switch (and everything behind it) is retained — see
    # kpi_injection_enabled in DEFAULT_SETTINGS — so a bank that keeps a central
    # KPI master can turn the injection back on without a release.
    kpi_block = KPI_INJECTION_OFF
    if (resolution.get("settings") or {}).get("kpi_injection_enabled") \
            and prompt_payload.get("uses_industry_kpis"):
        kpis = (resolution.get("kpis_by_industry") or {}).get(subject_industry)
        if kpis is None:
            kpis = resolution.get("kpis", [])
        kpi_block = render_kpi_block(kpis, job.section_code)

    presentation = resolution.get("presentation") or {}
    case_snap = resolution.get("case") or {}
    # {{subject_name}} is who THIS block is about; {{borrower_name}} stays the
    # transaction's borrower. On a per-entity section of a support-dependent
    # facility those differ — the block is about a guarantor — and a prompt that
    # wants the subject must be able to say so without changing what
    # {{borrower_name}} has always meant.
    subject_of_block = getattr(job, "subject_name", "") or run.borrower_name
    # The RUN-LEVEL facts, split out because the memo carries them too. The
    # standing rules reference {{presentation_currency}}, {{exchange_rates}},
    # {{guarantors}}, {{insurers}} and {{repayment_support_dependent}}, and the
    # conversational assistant has to resolve those same rules days later from the
    # output service — which knows the memo but not the run. Snapshotting them onto
    # the CAM means the assistant edits under exactly the facts the memo was
    # drafted under, without reaching back into this service (ADR-0022).
    placeholders = {
        **run_placeholders(run, resolution),
        # ...and the JOB-level half, which is about this block and only this block
        "subject_name": subject_of_block,
        "subject_role": subject_role(getattr(job, "subject_kind", "")),
        "industry_name": industry_name,
        "industry_kpis": kpi_block,
    }
    from cam.common.placeholders import resolve_placeholders
    # Every layer that master-config validates placeholders in must also have them
    # RESOLVED here. The global standing rules and the template instructions are
    # both placeholder-validated at save time (schemas.validate_payload), so a
    # maker who writes {{presentation_currency}} there is entitled to a value —
    # previously only the section prompt was substituted and the other two layers
    # reached the model with the raw {{token}} still in them.
    section_prompt, _ = resolve_placeholders(prompt_payload["prompt_text"], placeholders)
    global_rules_text, _ = resolve_placeholders(
        (resolution.get("global_rules") or {}).get("prompt_text") or "", placeholders)
    template_instructions, _ = resolve_placeholders(
        resolution["template"].get("template_instructions") or "", placeholders)

    # Long documents (D-19): every document of this section, its external
    # material, its target-market parameters and the outputs of the sections it
    # depends on, planned against the call's budget. Whole when they fit;
    # otherwise the long documents' reading facts first, then the most relevant
    # passages of each, chosen from the whole document. Never a leading slice.
    plan = _grounding_for(run, job, allow_wait=allow_wait, section=section,
                          prompt_payload=prompt_payload, placeholders=placeholders,
                          files_only=files_only)

    # FR-D12: when this job is one party's block of a per-entity section, say so.
    # Without it the model writes the whole section again for each party, and the
    # merged output repeats itself.
    subject_name = getattr(job, "subject_name", "") or ""
    if subject_name:
        role = subject_role(getattr(job, "subject_kind", ""))
        section_prompt = (
            f"SUBJECT OF THIS BLOCK: {subject_name} ({role}). This section is written "
            f"one party at a time and you are writing the block for {subject_name} "
            f"ALONE. Cover only that party: its own figures, its own conduct, its own "
            f"assessment. Do not summarise the other parties, do not compare them, and do "
            f"not repeat the section's shared preamble — the blocks are printed together "
            f"under one section heading, so anything general would appear once per party. "
            f"Do not write a heading of your own; the renderer prints "
            f"{subject_name} above your block. The documents supplied to you are the "
            f"ones filed against {subject_name} plus those filed against the "
            f"transaction as a whole: no other party's papers are here, and you must not "
            f"infer their contents.\n\n{section_prompt}")

    return {
        "mode": "section",
        "layers": {"global_rules": global_rules_text,
                   "template_instructions": template_instructions,
                   "section_prompt": section_prompt},
        "placeholders": placeholders,
        # the same list, in the same order, for every call of this section, so
        # the calls share one prefix a provider can cache (A6)
        "grounding_docs": plan.docs,
        "preferences": None if job.fixed_format else run.applied_preferences,
        "fixed_format": job.fixed_format,
        "length_guidance": job.length_guidance or None,
        "model_overrides": prompt_payload.get("model_overrides"),
        # the run's knowledge-base block, read by the generate route: so every
        # draft, re-draft and reconcile re-draft of this section carries it
        **_knowledge_fields(run),
        # Which checks THIS section gets, and its structural contract. Read from
        # the prompt master the run resolved, so it is snapshotted on
        # `run.resolution` with everything else and a memo stays explicable under
        # the contract it was actually checked against.
        "checks": prompt_payload.get("checks") or {},
        # the figures of every stretch the reading pass read, so a figure from a
        # page the model read is traced even when the page was not sent
        "source_numbers": plan.source_numbers,
        "grounding_empty": plan.grounding_empty,
        # the sources record, persisted onto the job by the caller (like
        # grounding_empty, and for the same reason: this function is handed a
        # job from a session it does not commit)
        "sources": plan.sources,
        # the rest is the plan's record, popped by the caller before any call
        "rac_text": plan.rac_text,
        "reading_facts": plan.facts,
        "facts_left_out": plan.facts_left_out,
        "grounding_records": plan.records,
        "grounding_meta": plan.meta,
        "grounding_query": {"weights": dict(plan.query.weights),
                            "words": list(plan.query.words)},
        "needs": plan.needs,
        "anchor_docs": plan.anchor_docs,
    }


# The plan's record in a section payload: the worker's, never sent to genai.
_PLAN_KEYS = ("grounding_empty", "sources", "rac_text", "reading_facts", "facts_left_out",
              "grounding_records", "grounding_meta", "grounding_query", "needs",
              "anchor_docs")


def _pop_plan(base: dict) -> dict:
    return {k: base.pop(k, None) for k in _PLAN_KEYS}


def _query_of(plan: dict) -> G.Query:
    q = plan.get("grounding_query") or {}
    return G.Query(weights=dict(q.get("weights") or {}), words=tuple(q.get("words") or ()))


_NUM_RE = None


def _figures_from_facts(facts: list[dict]) -> list[str]:
    global _NUM_RE
    if _NUM_RE is None:
        import re
        _NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
    figures: set[str] = set()
    for fact in facts or []:
        for token in _NUM_RE.findall(f"{fact.get('value', '')} {fact.get('quote', '')}"):
            figures.add(token.replace(",", ""))
    return sorted(figures)


def _other_sections_digest(run_id: str, exclude_code: str) -> dict[str, list[str]]:
    """Key figures already used by the run's other completed sections — the
    consistency agent's cross-section context."""
    with SessionLocal() as db:
        rows = db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.kind.in_(CONTENT_KINDS),
            SectionJob.status == "complete",
            SectionJob.section_code != exclude_code)).all()
        # a per-entity section contributes every party's figures under its code;
        # keying by code alone would let one party's block shadow the others
        digest: dict[str, list] = {}
        for row in rows:
            digest.setdefault(row.section_code, []).extend(_figures_from_facts(row.facts))
        return {code: figures[:8] for code, figures in digest.items()}


# ...and, where the provider cached the memo's knowledge-base block, how many
# input tokens it read from its cache and wrote to it (ADR-0048).
_CALL_KEYS = ("attempts", "request_id", "reported_model", "requested_model",
              "cache_read_input_tokens", "cache_creation_input_tokens")


def _call_fields(resp: dict) -> dict:
    """genai's record of a live call, for a trace entry: `{"call": {...}}`.

    Nested, because its `attempts` counts tries at one model call and the job's
    own `attempts` counts claims; side by side they would read as one number
    (ADR-0043). Empty for an offline reply, which makes no call, so a mock trace
    entry keeps exactly the keys it had.
    """
    call = resp.get("call") if isinstance(resp, dict) else None
    if not isinstance(call, dict) or not call:
        return {}
    return {"call": {k: call[k] for k in _CALL_KEYS if k in call}}


def _token_usage(trace: list[dict]) -> list[dict]:
    """A section's model calls as its events list them, one entry per trace
    entry: the agent, the model, the tokens, and genai's call record where it
    made one. Numbers, codes and model names only, never text (D-9)."""
    return [{"agent": t["agent"], "model": t.get("model", ""),
             "tokens_in": t.get("tokens_in", 0), "tokens_out": t.get("tokens_out", 0),
             **({"call": t["call"]} if t.get("call") else {})}
            for t in trace]


# The runs and keys a legacy clamp has been recorded for, in this process.
_legacy_clamps: set[tuple[str, str]] = set()


def _run_setting(run: Run, key: str):
    """A numeric run setting as the run's work uses it: the snapshot's value,
    held to the table of limits (ADR-0046).

    A run is clamped once, when its snapshot is taken, so this returns what that
    stored. A run created before then can hold whatever an unchecked bundle
    import stored, 99 redrafts or "abc"; it is clamped here, and the clamp is
    recorded as `legacy`, once per run and key in this process."""
    snapshot = (run.resolution or {}).get("settings") or {}
    if key not in snapshot:
        return limits.RUN_SETTINGS[key]
    applied, record = limits.clamp_run_setting(key, snapshot[key])
    if record is not None:
        with _live_clamps_lock:
            first = (run.id, key) not in _legacy_clamps
            _legacy_clamps.add((run.id, key))
        if first:
            audit.emit(settings, action="run.limit_clamped", entity_type="run",
                       entity_id=run.id, case_id=run.case_id, run_id=run.id,
                       detail={"settings_clamped": [record], "legacy": True})
    return applied


def _cache_counts(resp: dict) -> dict:
    """What the provider's prompt cache served and stored for one call (A6),
    from genai's call record or its usage, whichever carries them. Empty when
    neither does, so a trace entry keeps exactly the keys it had."""
    out: dict = {}
    sources = [resp.get("call") if isinstance(resp.get("call"), dict) else {},
               resp.get("usage") if isinstance(resp.get("usage"), dict) else {}]
    for key, name in (("cache_read_input_tokens", "cache_read_tokens"),
                      ("cache_creation_input_tokens", "cache_write_tokens")):
        for src in sources:
            value = src.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                out[name] = value
                break
    return out


_TOO_LONG = ("prompt_too_long", "prompt_truncated")

# What a memo or reading call's prompt is built from, of what the worker sends
# genai: the knowledge block, the documents, the facts, the layers and, for a
# reading call, the part with its marks and the sections' focus.
_PROMPT_FIELDS = ("knowledge_block", "layers", "section_prompt", "grounding_docs",
                  "extracted_facts", "feedback", "agent_rules", "text", "marks", "sections")


def _chars(value) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(_chars(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return sum(_chars(v) for v in value)
    return 0


def _prompt_chars(exc: ApiError | None, payload: dict | None, *, reading: bool = False) -> int:
    """How many characters the refused call's prompt held: what genai measured
    when it says (`chars_sent`, on a prompt refused as too long and on one read
    only in part, FX2H-3). Otherwise an estimate: what the worker sent it, and
    genai's own words around that, its fixed reading instructions for a
    reading call and the knowledge block's preamble when a block was sent. The
    reading pass and the section's error measure by this one value."""
    details = getattr(exc, "details", None) if exc is not None else None
    sent = details.get("chars_sent") if isinstance(details, dict) else None
    if isinstance(sent, int) and not isinstance(sent, bool) and sent > 0:
        return sent
    payload = payload or {}
    chars = sum(_chars(payload.get(key)) for key in _PROMPT_FIELDS)
    if reading:
        chars += G.READING_FIXED_CHARS
    if str(payload.get("knowledge_block") or "").strip():
        chars += G.KNOWLEDGE_WRAP_CHARS
    return chars


def _block_fills(knowledge_chars: int, prompt_chars: int) -> bool:
    """Whether the knowledge-base block is more than half of a refused prompt,
    so no smaller share of the documents can make the prompt fit (SEAM-4)."""
    return knowledge_chars > 0 and prompt_chars > 0 and 2 * knowledge_chars > prompt_chars


def _guide_names(knowledge: dict | None) -> str:
    """The guides in a run's knowledge block, by name, for the words that ask
    an admin to shorten them."""
    names: list[str] = []
    for guide in (knowledge or {}).get("guides") or []:
        if not isinstance(guide, dict):
            continue
        name = " ".join(str(guide.get("name") or guide.get("guide_id") or "").split())[:80]
        if name and name not in names:
            names.append(name)
    if len(names) > 6:
        names = names[:6] + [f"and {len(names) - 6} more"]
    return ", ".join(names)


def _too_long_error(code: str, budget: int, knowledge_chars: int, facts: int,
                    prompt_chars: int = 0, guides: str = "") -> str:
    """Why a section's call was still refused at its smallest budget, and the
    one fix that can help. When the knowledge-base block is more than half of
    the refused prompt, no setting can help: the guides are named, with their
    size, for an admin to shorten (SEAM-4). A setting is named only when
    lowering it can make the prompt shorter."""
    if code == "prompt_truncated":
        head = (f"the model's server read only part of the prompt even with {budget} "
                "characters of document text per call.")
    else:
        head = (f"the model rejected the prompt as too long even with {budget} characters "
                "of document text per call.")
    if _block_fills(knowledge_chars, prompt_chars):
        words = G.knowledge_words(knowledge_chars, guides, prompt="the prompt")
        cause = words[0].upper() + words[1:]
        if code == "prompt_truncated":
            return f"{head} {cause}, or check the context length set on the model server."
        return f"{head} {cause}."
    if code == "prompt_truncated":
        return (f"{head} Check the context length set on the model server, or lower "
                '"Document text per model call" in Settings.')
    settings_words = ('"Document text per model call" or "Facts per model call"' if facts
                      else '"Document text per model call"')
    return (f"{head} The prompt also held {knowledge_chars} characters of knowledge-base "
            f"text and {facts} facts. Lower {settings_words} in Settings.")


def _run_agent_pipeline(run: Run, job: SectionJob, trace: list[dict] | None = None) -> dict:
    """Extraction → summarisation → materiality check → consistency check,
    with bounded revision loops (FR-D04 + agentic BRD addendum). Every agent
    call is recorded in the job's trace for the audit trail.

    `trace` is the caller's list to record into, so the calls made before a
    failure are still in hand when the section fails (ADR-0006). `job` is the
    job as claimed, so its `attempts` is the claim this worker holds: with it,
    a section whose long document has not been read yet goes back to the
    queue to wait for its reading (D-19). A job never claimed does not wait."""
    attempt = int(job.attempts or 0)
    rules = resolve_agent_rules(run, {
        role: (entry or {}).get("prompt_text")
        for role, entry in (run.resolution.get("agent_rules") or {}).items()})
    pipeline_settings = run.resolution.get("settings") or {}
    revision_limit = int(_run_setting(run, "agent_revision_limit"))
    max_facts = _grounding_setting(run, "grounding_max_facts")
    knowledge_chars = len((_used_knowledge(run) or {}).get("text") or "")

    trace = [] if trace is None else trace
    totals = {"in": 0, "out": 0}

    def record(agent: str, resp: dict, since: float | None = None, **extra) -> None:
        usage = resp.get("usage") or {}
        tokens_in = int(usage.get("input_tokens", 0))
        tokens_out = int(usage.get("output_tokens", 0))
        totals["in"] += tokens_in
        totals["out"] += tokens_out
        # elapsed for THIS call, measured around it rather than inferred from the
        # gap between two records — a duration that quietly includes the caller's
        # own work is worse than no duration, because it looks authoritative
        ms = None if since is None else int((time.monotonic() - since) * 1000)
        log.info("agent-tokens run=%s section=%s agent=%s model=%s in=%d out=%d ms=%s",
                 run.id, job.section_code, agent, resp.get("model", "") or "unknown",
                 tokens_in, tokens_out, ms if ms is not None else "-")
        # where the count came from travels with it: an estimate read as a
        # measurement is how a fabricated number reaches a capacity plan
        method = usage.get("method") or ("provider" if usage else "")
        trace.append({"agent": agent, "model": resp.get("model", ""),
                      "tokens_in": tokens_in, "tokens_out": tokens_out,
                      **({"ms": ms} if ms is not None else {}),
                      **({"token_method": method} if method else {}),
                      **_call_fields(resp), **_cache_counts(resp), **_files_fields(resp),
                      **extra})

    # 0 — KNOWLEDGE BASE (ADR-0048): which frozen block every call below sends
    # first, and the guides in it. No tokens of its own; the calls that carry
    # it count it in theirs. The memo's trailer and the run record name the
    # guides only from these entries (VF-01).
    knowledge = _used_knowledge(run)
    if knowledge:
        record("knowledge", {"usage": {}}, sha256=knowledge["sha256"],
               chars=knowledge["chars"], est_tokens=knowledge["est_tokens"],
               guides=[{"guide_id": g.get("guide_id"), "name": g.get("name"),
                        "version_no": g.get("version_no")}
                       for g in knowledge.get("guides") or [] if isinstance(g, dict)])

    # The plan, and the two calls that carry the documents. A prompt the
    # provider rejects as too long, or reads only in part, halves the job's
    # document budget and plans again (D-19, 3.8): documents that no longer fit
    # are then read in parts, and the section waits for that reading.
    jg = dict(getattr(job, "grounding", None) or {})
    # The calls an earlier claim of this job made before its prompt was
    # rejected as too long and it went to wait for a reading: kept with the
    # job while it waited, and in its trace again now (3.8).
    for entry in jg.pop("carried", None) or []:
        if isinstance(entry, dict):
            trace.append(entry)
            totals["in"] += int(entry.get("tokens_in") or 0)
            totals["out"] += int(entry.get("tokens_out") or 0)
    can_wait = attempt > 0
    while True:
        base = _section_payload(run, job, allow_wait=can_wait)
        plan = _pop_plan(base)
        if plan.get("needs") and can_wait:
            _wait_for_readings(run, job, plan["needs"], attempt,
                               budget=int((plan.get("grounding_meta") or {}).get(
                                   "budget_chars") or 0))
            # back without waiting: the run was cancelled, so the section drafts
            # with what it has, and a reading still pending is named as such
            can_wait = False
            continue
        query = _query_of(plan)
        meta = plan.get("grounding_meta") or {}
        budget = int(meta.get("budget_chars") or 0)
        reading_facts = plan.get("reading_facts") or []
        step = {"budget_chars": budget, "knowledge_chars": knowledge_chars,
                "query_words": meta.get("query_words") or [],
                "facts_from_reading": len(reading_facts),
                # D-25: the PDFs the plan offered as the file itself
                **({"files_offered": meta["files_offered"]} if meta.get("files_offered")
                   else {})}
        calling, facts_in_call, sent_payload = "extraction", 0, None
        try:
            # 1 — EXTRACTION AGENT (structured, source-attributed facts)
            _t = time.monotonic()
            sent_payload = {
                "section_prompt": base["layers"]["section_prompt"],
                "grounding_docs": base["grounding_docs"],
                "placeholders": base["placeholders"],
                "agent_rules": rules.get("extraction"),
                "model_overrides": base.get("model_overrides"),
                **_knowledge_fields(run)}
            extraction = resolver.genai_extract(sent_payload)
            # D-25: genai sent some offered PDFs as text (an endpoint that
            # refused a file, one it could not fetch): the plan is made again
            # with only the files it sent, so the drafting call and the
            # section's sources send and say what the model read
            sent_files = _sent_files(extraction, base)
            if sent_files is not None:
                base = _section_payload(run, job, allow_wait=False, files_only=sent_files)
                plan = _pop_plan(base)
            own_facts = extraction.get("facts", [])
            # the reading's facts, then the section's own, deduplicated and held
            # to the run's facts setting; what is left out is said (L6). The
            # reading's come first so that when the extraction finds the same
            # quote, the fact kept is the one with its page (VA-01).
            facts, facts_left_out = G.cap_facts(
                G.dedupe_facts(list(reading_facts) + list(own_facts), per_section=False),
                max_facts, 10 ** 9, query)
            facts_left_out += int(plan.get("facts_left_out") or 0)
            # How many external documents this section's extractor was NOT shown
            # (ADR-0026), and how many facts genai dropped because no grounding
            # document holds their quote (ADR-0048); omitted when zero.
            withheld = int(extraction.get("external_docs_withheld") or 0)
            dropped = int(extraction.get("facts_dropped") or 0)
            record("extraction", extraction, since=_t, facts=len(own_facts),
                   parse_ok=extraction.get("parse_ok", True),
                   **({"external_docs_withheld": withheld} if withheld else {}),
                   **({"facts_dropped": dropped} if dropped > 0 else {}),
                   **step, facts_sent=len(facts),
                   **({"facts_left_out": facts_left_out} if facts_left_out else {}),
                   grounding=plan.get("grounding_records") or [])

            # 2 — SUMMARISATION AGENT (drafts from the extracted facts)
            gen_payload = {**base, "extracted_facts": facts,
                           "agent_rules": rules.get("summarisation")}
            calling, facts_in_call, sent_payload = "summarisation", len(facts), gen_payload
            _t = time.monotonic()
            generated = resolver.genai_generate(gen_payload)
        except ApiError as exc:
            if exc.code not in _TOO_LONG:
                raise
            halvings = int(jg.get("halvings") or 0)
            # a prompt read only in part was answered and billed: the tokens the
            # provider counted are kept with the step and in the job's total (VB-7)
            billed = _billed(exc)
            totals["in"] += int(billed.get("tokens_in") or 0)
            totals["out"] += int(billed.get("tokens_out") or 0)
            trace.append({"agent": "prompt_rejected", "model": "", "tokens_in": 0,
                          "tokens_out": 0, "error": exc.code, "call": calling, **step,
                          "facts_sent": facts_in_call, **billed})
            if halvings >= MAX_BUDGET_HALVINGS:
                # at the smallest budget: when the knowledge block is more than
                # half of the refused prompt the words name the guides, not a
                # setting that cannot help (SEAM-4)
                raise RuntimeError(_too_long_error(
                    exc.code, budget, knowledge_chars, facts_in_call,
                    prompt_chars=_prompt_chars(exc, sent_payload),
                    guides=_guide_names(_used_knowledge(run)))) from None
            # The halved budget, and the calls made so far, held on the job object
            # for the plan below: written with the section's result, or kept with
            # the job while it waits for a reading at the smaller part size.
            jg = {**jg, "budget_chars": max(1, budget // 2), "halvings": halvings + 1,
                  "carried": [t for t in trace if t.get("agent") != "knowledge"]}
            job.grounding = jg
            continue
        break
    jg.pop("carried", None)
    grounding_empty = bool(plan.get("grounding_empty"))
    sources = plan.get("sources") or []
    rac_block = plan.get("rac_text") or ""
    content = generated.get("content", "")
    # what every later call that carries facts records beside its tokens (L6)
    sent = {"facts_sent": len(facts), "knowledge_chars": knowledge_chars,
            **({"facts_left_out": facts_left_out} if facts_left_out else {})}
    record("summarisation", generated, since=_t, **sent)

    # WHICH checks this section gets. The bank's global switch is a kill switch, so
    # a check runs only when the settings allow it AND the section asks for it: an
    # administrator turning materiality off must turn it off everywhere, while a
    # section may still decline a check the bank has left on.
    section_checks = base.get("checks") or {}

    def wants(check: str, default: bool = True) -> bool:
        return bool(section_checks.get(check, default))

    # The materiality critic's rules are the bank's governed role master PLUS this
    # section's own addendum, where it has one. One `materiality.md` asked the same
    # question of twenty-six sections; a section that knows what "material" means
    # for it can say so here without every other section inheriting the wording.
    materiality_rules = "\n\n".join(
        part for part in (rules.get("materiality"),
                          (section_checks.get("critic_prompt") or "").strip())
        if part) or None

    checks: dict[str, dict] = {}
    # The checks and their rechecks carry no documents block (A6(a), as
    # amended): they judge the draft against the facts, so they are sent the
    # knowledge block, then their instructions, the draft and the facts. They
    # share the section's knowledge-block prefix only. Sending the documents
    # as well never made a check cheaper, and a check too long for the model
    # failed the section and the run (RC-N1).
    kpi_block = base["placeholders"].get("industry_kpis", "")
    # The plan's own RAC item, whole or its passages, rather than rendered a
    # second time: two copies could disagree about which parameters this block
    # was written against. Empty for a section that did not opt in.
    context = " ".join(str(v) for v in base["placeholders"].values())

    def revise(feedback: dict, trigger: str, revision_no: int) -> None:
        nonlocal content, generated
        _t = time.monotonic()
        generated = resolver.genai_generate({**gen_payload, "feedback": feedback})
        content = generated.get("content", "")
        record("summarisation:revision", generated, since=_t, trigger=trigger,
               revision=revision_no, **sent)

    # 3 — STRUCTURE VERIFIER (deterministic, no tokens, no network).
    #
    # Runs FIRST of the checks, and only where the section declares a contract. A
    # section whose contract is a shape is checked against that shape by a parser:
    # exact rows in order, a total that is really the sum of its constituents,
    # figures written to the mandated number of decimals. A language model answers
    # those unreliably and for money, so this is not an agent — but it IS traced
    # like one, because "what checked this section, and did it pass" is an audit
    # question and a zero-token check that leaves no record answers it badly.
    if wants("structure", default=False):
        # WHO WROTE the draft this is judging. An offline stand-in provider writes
        # generic prose and no tables at all, so every mandated-table section fails
        # its contract on a run with no model configured — truthfully, but about the
        # STAND-IN rather than about the bank's section. Recorded on the verdict for
        # the same reason the check agents carry `offline`: an unassessed result that
        # renders identically to an assessed one is how a screen tells a lie.
        drafted_offline = bool(generated.get("offline"))
        _t = time.monotonic()
        verdict = structure.verify(content, section_checks)
        record("structure", {"usage": {"input_tokens": 0, "output_tokens": 0,
                                       "method": "deterministic"}},
               since=_t, passed=verdict["passed"],
               violations=len(verdict["violations"]), checked=len(verdict["checked"]),
               **({"drafted_offline": True} if drafted_offline else {}))
        revisions = 0
        # ...and do not spend a redraft the stand-in cannot deliver. Its `generate`
        # reads only `feedback.omissions`, so a structural revision is provably
        # futile: it would cost one more call per table section on every offline run
        # and change nothing. The verdict still says FAILED and says why.
        while not verdict["passed"] and not drafted_offline and revisions < revision_limit:
            revisions += 1
            # The violations ARE the instruction: "'Sub-Total' states 165.0 but
            # 100.0 + 50.0 + 10.0 = 160.0" is something a drafter can act on,
            # unlike a generic invitation to cover more ground.
            revise({"structural_violations": verdict["violations"]}, "structure", revisions)
            _t = time.monotonic()
            verdict = structure.verify(content, section_checks)
            record("structure:recheck", {"usage": {"input_tokens": 0, "output_tokens": 0,
                                                   "method": "deterministic"}},
                   since=_t, passed=verdict["passed"],
                   violations=len(verdict["violations"]))
        checks["structure"] = {
            "passed": verdict["passed"], "violations": verdict["violations"],
            # WHAT was verified, so a pass cannot be read as more than it is: a
            # contract declaring one constraint proves one thing, and the run page
            # showing a green tick either way would overstate it.
            "checked": verdict["checked"],
            # whether the DRAFT came from a stand-in provider. The verdict is real
            # either way; what it is evidence ABOUT is not.
            "drafted_offline": drafted_offline,
            "notes": (f"{len(verdict['checked'])} structural constraint(s) verified"
                      if verdict["passed"]
                      else f"{len(verdict['violations'])} structural violation(s)"
                           + (" — against a draft from the offline stand-in provider, "
                              "which writes no tables; configure a model to assess the "
                              "section's real output" if drafted_offline else "")),
            "revisions": revisions}

    # 4 — MATERIALITY CHECK AGENT (bounded revision loop)
    if pipeline_settings.get("agents_materiality_enabled", True) and wants("materiality"):
        _t = time.monotonic()
        verdict = resolver.genai_materiality({
            "draft": content, "facts": facts, "industry_kpis": kpi_block,
            "rac_parameters": rac_block,
            "section_prompt": base["layers"]["section_prompt"],
            "agent_rules": materiality_rules, **_knowledge_fields(run)})
        record("materiality", verdict, since=_t, passed=verdict.get("passed"),
               omissions=len(verdict.get("omissions") or []), **sent)
        revisions = 0
        while verdict.get("passed") is False and revisions < revision_limit:
            revisions += 1
            revise({"omissions": verdict.get("omissions", [])}, "materiality", revisions)
            _t = time.monotonic()
            verdict = resolver.genai_materiality({
                "draft": content, "facts": facts, "industry_kpis": kpi_block,
                "rac_parameters": rac_block,
                "section_prompt": base["layers"]["section_prompt"],
                "agent_rules": materiality_rules, **_knowledge_fields(run)})
            record("materiality:recheck", verdict, since=_t, passed=verdict.get("passed"),
                   **sent)
        checks["materiality"] = {
            "passed": verdict.get("passed"), "omissions": verdict.get("omissions", []),
            "flags": verdict.get("flags", []), "notes": verdict.get("notes", ""),
            # whether a model produced this verdict at all. Carried as a FIELD
            # because a tag in `notes` reached no screen: the run page built its
            # tooltip from passed/omissions/inconsistencies and nothing rendered
            # notes anywhere, so an offline pass looked exactly like an assessed one.
            "offline": bool(verdict.get("offline")),
            "revisions": revisions}

    # 5 — CONSISTENCY CHECK AGENT (facts + cross-section figures). Runs here only
    # in per_section scope; in post_generation scope it is deferred to the
    # memo-level reconcile phase (see _run_reconcile), which sees every section.
    consistency_scope = pipeline_settings.get("consistency_scope", "post_generation")
    if pipeline_settings.get("agents_consistency_enabled", True) and wants("consistency") \
            and consistency_scope == "per_section":
        digest = _other_sections_digest(run.id, job.section_code)
        cons_payload = {"draft": content, "facts": facts,
                        "context": f"{context} {kpi_block} {rac_block}".strip(),
                        "other_sections": digest,
                        "agent_rules": rules.get("consistency"),
                        **_knowledge_fields(run)}
        _t = time.monotonic()
        verdict = resolver.genai_consistency(cons_payload)
        record("consistency", verdict, since=_t, passed=verdict.get("passed"),
               inconsistencies=len(verdict.get("inconsistencies") or []), **sent)
        revisions = 0
        while verdict.get("passed") is False and revisions < revision_limit:
            revisions += 1
            revise({"inconsistencies": verdict.get("inconsistencies", [])},
                   "consistency", revisions)
            _t = time.monotonic()
            verdict = resolver.genai_consistency({**cons_payload, "draft": content})
            record("consistency:recheck", verdict, since=_t, passed=verdict.get("passed"),
                   **sent)
        checks["consistency"] = {
            "passed": verdict.get("passed"),
            "inconsistencies": verdict.get("inconsistencies", []),
            "notes": verdict.get("notes", ""),
            "offline": bool(verdict.get("offline")), "revisions": revisions}

    # D-25: the sources say what the call that wrote the kept draft was sent.
    # When genai sent some offered PDFs as text there, the plan is made again
    # with only the files it sent, for the record; no call is made.
    sent_files = _sent_files(generated, base)
    if sent_files is not None:
        replanned = _pop_plan(_section_payload(run, job, allow_wait=False,
                                               files_only=sent_files))
        sources = replanned.get("sources") or []
        grounding_empty = bool(replanned.get("grounding_empty"))

    # ADR-0050: the portfolio peer comparison, after every check and revision
    content = _with_peers(run, job, content, base["layers"].get("global_rules"), record)

    if (run.resolution or {}).get("cps_input"):
        # ADR-0054: the module's OWN record of whether the kept draft came from a
        # model, read from the drafting call that produced it
        jg = {**jg, "cps": {"drafted_offline": bool(generated.get("offline")),
                            "model": generated.get("model", "")}}

    # CPS Theme A2: each fact located in the document it was taken from, so a
    # citation can open that document at the page (and paragraph) its quote is
    # on. Deterministic, and a fact whose quote is not found stays unanchored.
    facts = cite_mod.anchor_facts(facts, plan.get("anchor_docs") or [])

    return {"content": content, "facts": facts, "checks": checks, "trace": trace,
            # The contract this section was drafted under, RETURNED rather than
            # written onto `job` here: this function is handed a job from a
            # session the caller does not commit, so an assignment here is
            # silently discarded — which is exactly what it did until a test
            # drove a real run and read the value back (ADR-0024).
            "structure_contract": section_checks,
            # same reason: returned, not written onto `job` here
            "grounding_empty": grounding_empty,
            "sources": sources,
            # the job's long-document record, with a budget a too-long prompt
            # halved, written with the result
            "grounding": jg,
            "tokens_in": totals["in"], "tokens_out": totals["out"],
            "untraceable": generated.get("untraceable_numbers", []),
            # figure-level evidence for the FINAL draft: the last generate call is
            # the one whose content is kept, so its citations are the ones that
            # describe it
            "citations": generated.get("citations", []),
            "model": generated.get("model", "unknown")}


def _with_peers(run: Run, job, content: str, global_rules, record) -> str:
    """The Financial Analysis block with its portfolio peer comparison appended
    (ADR-0050), or the block unchanged when the run froze no peers for it.

    Written by the platform after the section's checks, never by the drafting
    call: the section's contract (one table per obligor, no text outside its
    structure) is the bank's and is not touched, and the structure check leaves
    the peer table out of its count. The table and the obligor's figures come
    from code; only the commentary is a model's, and it stands only if every
    figure in it is in the table (else the platform's own sentences do).

    `record(agent, resp, since=None, **extra)` writes the job's trace."""
    frozen = (run.resolution or {}).get("peers")
    if not frozen or job.section_code != peer_rules.SECTION_CODE or not (content or "").strip():
        return content
    if (run.resolution or {}).get("cps_input"):
        # ADR-0054: a CPS run imports this block as AI CAM narrative; platform-
        # written peer figures are not CPS's figures of record, so none are added
        return content
    unavailable = bool(frozen.get("unavailable"))
    subject = None if unavailable else (frozen.get("subjects") or {}).get(job.subject_id or "")
    if subject is None and not unavailable:
        return content  # a block the run did not plan peers for
    try:
        as_of = date.fromisoformat(frozen.get("as_of") or "")
    except ValueError:
        as_of = utcnow().date()
    name = job.subject_name or (subject or {}).get("name") or run.borrower_name or ""
    started = time.monotonic()
    try:
        built = peer_rules.build_block(name, content, subject, as_of=as_of)
    except Exception as exc:
        # the comparison is the platform's addition to a block the bank's prompt
        # drafted: its fault never costs the section, and the trace says so
        log.warning("portfolio peers: no comparison for run %s section %s (%s)",
                    run.id, job.section_code, type(exc).__name__)
        record("peers", {"usage": {"input_tokens": 0, "output_tokens": 0,
                                   "method": "deterministic"}},
               since=started, status="failed", error_type=type(exc).__name__)
        return content
    record("peers", {"usage": {"input_tokens": 0, "output_tokens": 0,
                               "method": "deterministic"}},
           since=started, status=built["status"], level=built["level"],
           eligible=built["eligible"], listed=len(built["listed"]),
           cam_ids=[p["cam_id"] for p in built["listed"]])
    commentary = None
    if built["status"] == "compared":
        called = time.monotonic()
        try:
            generated = resolver.genai_generate({
                "layers": {"global_rules": global_rules, "template_instructions": None,
                           "section_prompt": peer_rules.COMMENTARY_PROMPT},
                "placeholders": {}, "fixed_format": True,
                "grounding_docs": [{"doctype_code": "portfolio_peers",
                                    "label": "Portfolio peers",
                                    "text": peer_rules.commentary_source(built)}]})
            # every figure traced to the table by genai, and every comparison
            # held to it here: a sentence calling a weaker figure stronger is
            # refused, and the platform's own sentences stand instead
            refused = peer_rules.commentary_check(
                generated.get("content") or "", offline=bool(generated.get("offline")),
                untraceable=generated.get("untraceable_numbers") or [], built=built)
            commentary = (generated.get("content") or "").strip() if not refused else None
            record("peers:commentary", generated, since=called, kept=not refused,
                   **({"refused": refused} if refused else {}))
        except Exception as exc:  # the platform's sentences stand in
            record("peers:commentary", {"usage": {}}, since=called, kept=False,
                   error_type=type(exc).__name__)
    return content.rstrip() + "\n\n" + peer_rules.compose_block(built, commentary)


def _revise_section_for_consistency(run: Run, job_id: str, verdict: dict,
                                    revision_limit: int, agent_rules: dict,
                                    reconcile_job_id: str, attempt: int) -> bool:
    """Re-draft ONE section flagged by the reconcile agent, feeding its guidance
    in as summarisation feedback. Bounded by agent_revision_limit (0 disables
    re-drafting). Returns True if the content actually changed.

    The section's row is written only while the reconcile job's claim `attempt`
    still holds (ADR-0044). When it does not, nothing is written and
    `_ClaimLost` is raised, so the reconcile re-drafts nothing further. The
    model call may already have been made by then: only the writes are fenced."""
    if revision_limit < 1:
        # cannot re-draft — record the unresolved inconsistency for the trailer
        with SessionLocal() as db:
            if not _claim_holds(db, reconcile_job_id, attempt):
                raise _ClaimLost(reconcile_job_id)  # closing the session rolls back
            job = db.get(SectionJob, job_id)
            checks = dict(job.checks or {})
            checks["consistency"] = {"passed": False, "scope": "post_generation",
                                     "inconsistencies": verdict.get("issues", []),
                                     "notes": (verdict.get("guidance") or "")[:300],
                                     "offline": bool(verdict.get("offline")),
                                     "revisions": 0}
            job.checks = checks
            db.commit()
        return False

    with SessionLocal() as db:
        job = db.get(SectionJob, job_id)
        # planned again with the same inputs and the run's stored readings; it
        # never waits, and a reading still pending is named as not read (D-19)
        base = _section_payload(run, job, allow_wait=False)
        facts = job.facts or []
        trace = list(job.agent_trace or [])
        prev_content = job.content or ""
        tokens_in, tokens_out = job.tokens_in, job.tokens_out
    plan = _pop_plan(base)
    base["sources"] = plan.get("sources") or []

    gen_payload = {**{k: v for k, v in base.items() if k != "sources"}, "extracted_facts": facts,
                   "agent_rules": agent_rules.get("summarisation"),
                   "feedback": {"inconsistencies": verdict.get("issues", []),
                                "guidance": verdict.get("guidance", "")}}
    _t = time.monotonic()
    generated = resolver.genai_generate(gen_payload)
    content = generated.get("content", "")
    usage = generated.get("usage") or {}
    ti, to = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
    ms = int((time.monotonic() - _t) * 1000)
    log.info("agent-tokens run=%s section=%s agent=%s model=%s in=%d out=%d ms=%d",
             run.id, job.section_code, "summarisation:reconcile",
             generated.get("model", "") or "unknown", ti, to, ms)
    trace.append({"agent": "summarisation:reconcile", "model": generated.get("model", ""),
                  "tokens_in": ti, "tokens_out": to, "ms": ms, **_call_fields(generated),
                  **_files_fields(generated),
                  "trigger": "reconcile", "issues": verdict.get("issues", [])})
    # D-25: the re-draft's sources say which offered PDFs it was sent as files
    sent_files = _sent_files(generated, base)
    if sent_files is not None:
        with SessionLocal() as db:
            replanned = _pop_plan(_section_payload(run, db.get(SectionJob, job_id),
                                                   allow_wait=False, files_only=sent_files))
        base["sources"] = replanned.get("sources") or []
    # the previous text carries the platform's peer comparison (ADR-0050) and the
    # re-draft does not: compare the drafts, then give a changed draft its own
    changed = content.strip() != peer_rules.without_blocks(prev_content).strip()
    if changed:
        added = {"in": 0, "out": 0}

        def note(agent: str, resp: dict, since: float | None = None, **extra) -> None:
            usage = resp.get("usage") or {}
            added["in"] += int(usage.get("input_tokens", 0))
            added["out"] += int(usage.get("output_tokens", 0))
            trace.append({"agent": agent, "model": resp.get("model", ""),
                          "tokens_in": int(usage.get("input_tokens", 0)),
                          "tokens_out": int(usage.get("output_tokens", 0)),
                          **({"ms": int((time.monotonic() - since) * 1000)}
                             if since is not None else {}),
                          **_call_fields(resp), "trigger": "reconcile", **extra})

        content = _with_peers(run, job, content, base["layers"].get("global_rules"), note)
        ti, to = ti + added["in"], to + added["out"]

    with SessionLocal() as db:
        if not _claim_holds(db, reconcile_job_id, attempt):
            raise _ClaimLost(reconcile_job_id)  # closing the session rolls back
        job = db.get(SectionJob, job_id)
        if changed:
            job.content = content
            job.untraceable = generated.get("untraceable_numbers", job.untraceable)
            # the re-drafted content has its own figures; keeping the previous
            # section's citations would point a reviewer at evidence for a
            # paragraph that no longer exists
            job.citations = generated.get("citations", job.citations)
            # ...and its own grounding: the re-draft planned its documents again,
            # so a document sent whole this time must not keep the first draft's
            # "pp. 4-7" against prose written from the whole of it.
            job.sources = base.get("sources") or []
        job.agent_trace = trace
        job.tokens_in = tokens_in + ti
        job.tokens_out = tokens_out + to
        checks = dict(job.checks or {})
        checks["consistency"] = {
            "passed": True if changed else False,
            "scope": "post_generation",
            "inconsistencies": [] if changed else verdict.get("issues", []),
            "notes": ("re-drafted to resolve cross-section inconsistencies"
                      if changed else (verdict.get("guidance") or "")[:300]),
            "offline": bool(verdict.get("offline")),
            "revisions": 1 if changed else 0}
        job.checks = checks
        db.commit()
    return changed


def _ref_label(section_code: str, subject_name: str) -> str:
    """`12` or `12 (Acme Steel Ltd)` — a block, named as a reader would name it.
    The trail reported bare section codes, which on a per-entity section does not
    say which party's block was flagged."""
    return f"{section_code} ({subject_name})" if subject_name else section_code


def _run_reconcile(run_id: str, job_id: str, attempt: int) -> None:
    """Memo-level cross-section consistency (consistency_scope=post_generation):
    reconcile every completed section together, then re-draft ONLY the sections
    the agent flags (bounded by agent_revision_limit). Fail-open end-to-end — an
    error leaves the drafts as they stand, a re-draft already written included,
    and lets the run finalise. Everything it writes, its own result and every
    write to another section's row, is written only while claim `attempt` still
    holds (ADR-0044)."""
    # The sections whose re-draft has been committed, by job. Kept outside the
    # work, because a re-draft is in the memo whether or not the reconcile then
    # settles. While this claim holds, the reconcile's own event names them,
    # settled or failed, unless that event's detail could not be built
    # (`_ids_only`). A claim that no longer holds emits nothing, so a re-draft
    # committed before the claim was lost is named by no event, and if the
    # newer claim finds that section consistent, its clean verdict replaces
    # the section's consistency record and only the section's trace keeps the
    # call: a residual (ADR-0044, ADR-0045). Ids only.
    revised_job_ids: list[str] = []
    try:
        with SessionLocal() as db:
            run = db.get(Run, run_id)
            complete = list(db.scalars(select(SectionJob).where(
                SectionJob.run_id == run_id, SectionJob.kind.in_(CONTENT_KINDS),
                SectionJob.status == "complete").order_by(SectionJob.order_no)).all())
            # `subject_name` travels with the block, and the verdict is keyed on
            # (section_code, subject). Without it a per-entity section's several
            # jobs collapsed to one key: the last party's block was the only one
            # that could be flagged, it was re-drafted to resolve figures that
            # legitimately differ because they are different obligors, and every
            # sibling had no consistency verdict recorded at all.
            # Each section's own text: the portfolio peer comparison (ADR-0050) is
            # other borrowers' signed figures, not this memo's, and the platform's
            # rather than the drafter's to reconcile. A re-draft gets a fresh one.
            sec_snap = [{"job_id": s.id, "section_code": s.section_code, "name": s.name,
                         "subject_name": s.subject_name or "",
                         "content": (peer_rules.without_blocks(s.content)
                                     if s.section_code == peer_rules.SECTION_CODE
                                     else s.content or ""),
                         "figures": _figures_from_facts(s.facts)[:16]}
                        for s in complete]
            fact_items = [str(f.get("item") or "") for s in complete
                          for f in (s.facts or []) if isinstance(f, dict)]

        revision_limit = int(_run_setting(run, "agent_revision_limit"))
        agent_rules = resolve_agent_rules(run, {
            role: (entry or {}).get("prompt_text")
            for role, entry in (run.resolution.get("agent_rules") or {}).items()})

        # each section's text whole when the memo fits the run's budget,
        # otherwise its paragraphs most relevant to the memo's figures; never
        # its first characters (D-19, section 9)
        sent, memo_records = _budget_memo_text(run, sec_snap, G.names_query(fact_items))

        _t = time.monotonic()

        verdict = resolver.genai_reconcile({
            "sections": [{"section_code": s["section_code"], "name": s["name"],
                          "subject_name": s["subject_name"],
                          "content": s["content"], "figures": s["figures"]} for s in sent],
            "agent_rules": agent_rules.get("consistency"), **_knowledge_fields(run)})
        flagged = {(v["section_code"], v.get("subject") or ""): v
                   for v in (verdict.get("sections") or [])
                   if not v.get("consistent", True) and (v.get("guidance") or v.get("issues"))}

        revised: list[str] = []
        by_ref = {(s["section_code"], s["subject_name"]): s for s in sec_snap}
        for ref, v in flagged.items():
            snap = by_ref.get(ref)
            if snap and _revise_section_for_consistency(run, snap["job_id"], v,
                                                        revision_limit, agent_rules,
                                                        job_id, attempt):
                revised.append(_ref_label(*ref))
                revised_job_ids.append(snap["job_id"])

        # record a clean consistency verdict on the sections that were NOT flagged
        # so the audit trail / gap trailer shows the check ran for every section
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            for snap in sec_snap:
                if (snap["section_code"], snap["subject_name"]) in flagged:
                    continue
                job = db.get(SectionJob, snap["job_id"])
                checks = dict(job.checks or {})
                checks["consistency"] = {"passed": True, "scope": "post_generation",
                                         "inconsistencies": [], "revisions": 0,
                                         "offline": bool(verdict.get("offline")),
                                         "notes": "no cross-section inconsistency"}
                job.checks = checks
            db.commit()

        rusage = verdict.get("usage") or {}
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            job = db.get(SectionJob, job_id)
            job.status = "complete"
            job.finished_at = utcnow()
            job.error = None
            job.tokens_in = int(rusage.get("input_tokens", 0))
            job.tokens_out = int(rusage.get("output_tokens", 0))
            job.agent_trace = [{"agent": "reconcile", "model": verdict.get("model", ""),
                                "ms": int((time.monotonic() - _t) * 1000),
                                "tokens_in": job.tokens_in, "tokens_out": job.tokens_out,
                                **_call_fields(verdict), **_cache_counts(verdict),
                                "flagged": sorted(_ref_label(*r) for r in flagged),
                                "revised": revised,
                                **({"grounding": memo_records} if memo_records else {})}]
            job.checks = {"reconcile": {
                "flagged": sorted(_ref_label(*r) for r in flagged), "revised": revised,
                "notes": verdict.get("notes", "")}}
            db.commit()
    except _ClaimLost:
        # a re-draft's fence found the job claimed again: the newer claim owns
        # it and settles it, so nothing more is written or said here
        _superseded(job_id)
        return
    except Exception as exc:
        log.exception("reconcile phase failed for run %s", run_id)
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            job = db.get(SectionJob, job_id)
            job.status = "failed"
            job.finished_at = utcnow()
            job.error = str(exc)[:1000]
            case_id = db.scalar(select(Run.case_id).where(Run.id == run_id))
            db.commit()
        # fail-open, so the memo is still delivered, and the failure is recorded
        # with the re-drafts it committed first, which the memo carries
        _emit_job_failed(job, case_id, cause="exception", exc=exc,
                         extra={"revised_job_ids": revised_job_ids})
    else:
        # Committed under this worker's claim: nothing from here on is a lost
        # claim (ADR-0044). The settlement is written whatever its detail does.
        try:
            detail = {"flagged": sorted(_ref_label(*r) for r in flagged),
                      "revised": revised, "revised_job_ids": revised_job_ids,
                      "sections_seen": len(sec_snap), "job_id": job_id,
                      "claims": job.attempts}
        except Exception as exc:
            detail = _ids_only(job, exc)
        audit.emit(settings, action="run.reconciled", entity_type="run", entity_id=run_id,
                   case_id=run.case_id, run_id=run_id, detail=detail)

    _after_section(job_id)


# The section the format mandates for policy exceptions. It is RENDERED from the
# same verdicts the annexure renders, not drafted: the format fixes its three rows
# and their order, and a model reading the same documents a second time produced a
# table that could contradict the annexure with neither being wrong on its own
# terms (ADR-0011).
POLICY_SECTION_CODE = "p2_policy_exceptions"

# The format's three rows, in the order it prints them, with the labels it uses.
POLICY_FAMILIES: tuple[tuple[str, str], ...] = (
    ("credit_policy", "Under Credit Policy"),
    ("tmrac", "TMRAC"),
    ("documentation", "Documentation Standards"),
)

DEVIATION_SECTION_CODE = "_deviations"
_SEVERITY_ORDER = {"breach": 0, "deviation": 1, "advisory": 2}

# TWO OUTCOME VOCABULARIES, because the two halves of the checklist are not the
# same kind of thing (ADR-0012).
#
# A credit-policy item is a CONTROL. It is tested, and the answer is a compliance
# verdict: met, not met, or not assessable — and "not assessable" is a gap in a
# control the bank requires.
#
# A risk-acceptance criterion is a TARGET-MARKET PARAMETER. The bank is not
# claiming the obligor must sit inside it; it is stating where its appetite lies,
# so a departure is an EXCEPTION to highlight and justify — the format's own
# example is "Credit Parameters: Leverage should be < 5x", a parameter with a
# position against it, next to the policy row's "OLMPL Breach:". Sitting inside
# the envelope is not a pass the memo reports, and being unable to position the
# obligor is not a failed control.
#
# Putting parameters through the compliance vocabulary reported "within" as a
# control passed and "unmeasurable" as a control missing, neither of which the
# format ever asks for.
POLICY_STATUSES = ("deviation", "compliant", "not_assessable")
RAC_STATUSES = ("outside", "within", "not_positioned")

# What each half calls its "could not conclude" outcome, so a missing verdict is
# reported in that half's own words rather than the other's.
_INCONCLUSIVE = {"policy": "not_assessable", "rac": "not_positioned"}


def _flat_counts(counts: dict) -> dict:
    """`{"policy_deviation": 1, "rac_outside": 2, …}` — the agent-trace row is one
    flat record per phase, and prefixing keeps the halves distinguishable there
    without nesting."""
    return {f"{half}_{name}": value
            for half, tally in (counts or {}).items()
            for name, value in (tally or {}).items() if name != "items"}


def outcome_counts(checklist: list[dict], findings: list[dict]) -> dict:
    """Counts kept per half, never pooled.

    Pooling them made "3 compliant" mean "one control met and two parameters
    inside an envelope nobody asked about", and made an unpositioned parameter
    indistinguishable from a control the pack failed to evidence. Anything that
    reads these counts — the run view, the audit event, the annexure headline —
    needs the two apart.
    """
    verdicts = {f["ref"]: f.get("status") for f in (findings or []) if f.get("ref")}
    out: dict[str, int] = {}
    for kind, statuses in (("policy", POLICY_STATUSES), ("rac", RAC_STATUSES)):
        items = [c for c in checklist
                 if (c.get("kind") == "rac") == (kind == "rac")]
        tally = {s: 0 for s in statuses}
        for item in items:
            status = verdicts.get(item["ref"])
            # an unknown or absent outcome counts as this half's own
            # "could not conclude", so no item is silently uncounted
            tally[status if status in statuses else _INCONCLUSIVE[kind]] += 1
        out[kind] = {"items": len(items), **tally}
    return out



# HOW a verdict was reached does not belong in the format's mandated table. The
# aggregate rows state a conclusion ("assessed … and met"), and a qualifier naming
# the offline stand-in was put in the Comments column to stop that reading as an
# assessed pass. It does stop it — and it also puts the platform's own internals
# into the bank's exception table, which a credit committee reads.
#
# The signal stays, one layer out: the assessment records `offline`, every check
# carries it, and the run view marks the verdict. So the table says what was found
# and the application says how confident to be in it.


def build_policy_exceptions_section(checklist: list[dict], findings: list[dict],
                                    unavailable: bool = False) -> str:
    """The format's "Policy Exception / Breaches" table, rendered from the verdicts.

    Three rows, always present, in the format's order and with its labels — which
    is why this is rendered rather than asked of a model: a mandated structure
    cannot be allowed to drift, and the same assessment must not be able to say
    one thing here and another in the annexure.

    The TMRAC row is written in the format's own terms and NOT in compliance
    terms. The format's example for it is a parameter — "Credit Parameters:
    Leverage should be < 5x" — beside the policy row's "OLMPL Breach:", and
    nowhere does the format ask for confirmation that parameters are within the
    criteria. So a departure is named as an exception with the obligor's actual
    position, and the absence of departures is reported as what was positioned
    rather than as a blanket claim of compliance the bank never made.
    """
    if unavailable:
        return ("The credit-policy checklist could not be resolved for this transaction, so "
                "policy exceptions have not been assessed. This is a data gap, not a clean "
                "opinion.")
    by_ref = {c["ref"]: c for c in checklist}
    verdicts = {f["ref"]: f for f in (findings or []) if f.get("ref") in by_ref}

    rows: list[str] = ["| Exception | Description | Comments (including rationale for "
                       "risk acceptance) |", "|---|---|---|"]
    for family, label in POLICY_FAMILIES:
        items = [c for c in checklist if (c.get("exception_family") or "credit_policy") == family]
        if not items:
            # the row is still printed, because the format prints it
            rows.append(f"| {label} | [not provided] | No check is configured under this "
                        f"heading. |")
            continue
        description, comments = (_rac_row(items, verdicts) if family == "tmrac"
                                else _control_row(items, verdicts))
        rows.append(f"| {label} | {description} | {comments} |")
    rows += ["", "_Every check and parameter behind this table, with its outcome and the "
                 "master or uploaded sheet it came from, is set out in the Policy & RAC "
                 "Deviations annexure._"]
    return "\n".join(rows)


def _control_row(items: list[dict], verdicts: dict) -> tuple[str, str]:
    """A row of credit-policy CONTROLS: tested, so reported as verdicts.

    "None identified" needs every control in the family to have been assessed AND
    met — the format allows the phrase only where a source evidences absence, and
    reading an unassessed control as clean is the silent pass the agent is
    forbidden from making.
    """
    failed = [(c, verdicts[c["ref"]]) for c in items
              if verdicts.get(c["ref"], {}).get("status") == "deviation"]
    met = [c for c in items if verdicts.get(c["ref"], {}).get("status") == "compliant"]
    if failed:
        return ("<br>".join(_exception_line(i, v) for i, v in
                            sorted(failed, key=lambda r: _SEVERITY_ORDER.get(
                                r[0].get("severity", "deviation"), 9))),
                "<br>".join(_acceptance_line(i, v) for i, v in failed))
    if met and len(met) == len(items):
        return ("None identified",
                f"All {len(items)} check(s) under this heading were assessed against the "
                f"submitted documents and met.")
    if met:
        return (f"None identified in the {len(met)} check(s) assessed; "
                f"{len(items) - len(met)} could not be assessed",
                "The unassessed checks are listed in the Policy & RAC Deviations annexure "
                "with the evidence each requires.")
    return ("[not provided]",
            f"No submitted document addressed the {len(items)} check(s) under this heading. "
            f"Absence of evidence is not compliance.")


def _rac_row(items: list[dict], verdicts: dict) -> tuple[str, str]:
    """A row of target-market PARAMETERS: an envelope, so reported as exceptions.

    Three things this deliberately does not do. It does not call a parameter
    inside the envelope "compliant", because the bank never asked for that
    confirmation. It does not call an unpositioned parameter a missing control,
    because no control is missing — the pack simply does not say where the
    obligor sits. And it does not claim "all parameters within TM-RAC", which
    would be an assertion the format never mandates; it says how many were
    positioned and that none of those fall outside.
    """
    outside = [(c, verdicts[c["ref"]]) for c in items
               if verdicts.get(c["ref"], {}).get("status") == "outside"]
    within = [c for c in items if verdicts.get(c["ref"], {}).get("status") == "within"]
    unpositioned = len(items) - len(outside) - len(within)
    if outside:
        return ("<br>".join(_exception_line(i, v) for i, v in
                            sorted(outside, key=lambda r: _SEVERITY_ORDER.get(
                                r[0].get("severity", "deviation"), 9))),
                "<br>".join(_acceptance_line(i, v) for i, v in outside))
    if within:
        tail = (f" {unpositioned} parameter(s) could not be positioned from the submitted "
                f"documents." if unpositioned else "")
        return ("None identified",
                f"{len(within)} of {len(items)} parameter(s) on the obligor's risk-acceptance "
                f"sheet were positioned from the submitted documents; none fall outside the "
                f"criteria.{tail}")
    return ("[not provided]",
            f"No submitted document positions the obligor against the {len(items)} "
            f"parameter(s) on its risk-acceptance sheet, so no exception can be identified "
            f"either way.")


def _exception_line(item: dict, verdict: dict) -> str:
    """The exception, with the position that makes it one.

    A policy control reports what was OBSERVED against the requirement. A
    target-market parameter reports where the obligor ACTUALLY sits against the
    stated appetite, prefixed the way the format's own example writes it
    ("Credit Parameters: Leverage should be < 5x") — because that row is a
    statement of appetite and position, not a verdict.
    """
    sev = item.get("severity", "deviation").upper()
    is_parameter = item.get("kind") == "rac"
    lead = "Credit Parameters: " if is_parameter else ""
    head = f"**[{sev}]** {lead}{item.get('statement', item['ref'])}"
    position = verdict.get("observed", "")
    if not position:
        return head
    return f"{head} — {'actual' if is_parameter else 'observed'}: {position}"


def _acceptance_line(item: dict, verdict: dict) -> str:
    rationale = verdict.get("rationale", "")
    guidance = item.get("guidance", "")
    return " ".join(x for x in [rationale, guidance] if x) or "[not provided]"


def build_deviation_section(checklist: list[dict], findings: list[dict],
                            notes: str = "", unavailable: bool = False) -> str:
    """The Policy & RAC Deviations annexure: every check and parameter, its
    outcome, and the master or uploaded sheet behind it.

    Split in two, in the memo as well as in the code, because the two halves are
    not the same claim. Credit-policy CONTROLS are tested and reported as
    compliance verdicts, and one that could not be assessed is a gap. Target-market
    PARAMETERS are an envelope: a departure is an exception to justify, sitting
    inside is not a pass the bank asked to be reported, and being unable to
    position the obligor is a disclosure rather than a missing control.

    Running them under one set of headings is what let "within the criteria" read
    as a control passed and "unpositioned" as a control missing (ADR-0012).
    """
    if unavailable:
        return ("The credit-policy checklist could not be resolved for this "
                "transaction, so no deviation assessment was performed. This is a data "
                "gap, not a clean opinion.")
    if not checklist:
        return ("No credit-policy checks are configured for this transaction's "
                "countries of exposure, and no risk-acceptance sheet was uploaded for "
                "the obligor, so there was nothing to assess.")

    by_ref = {c["ref"]: c for c in checklist}
    verdicts = {f["ref"]: f for f in (findings or []) if f.get("ref") in by_ref}
    controls = [c for c in checklist if c.get("kind") != "rac"]
    parameters = [c for c in checklist if c.get("kind") == "rac"]

    def bucket(items: list[dict], status: str) -> list[tuple[dict, dict]]:
        rows = [(c, verdicts[c["ref"]]) for c in items
                if verdicts.get(c["ref"], {}).get("status") == status]
        return sorted(rows, key=lambda r: (_SEVERITY_ORDER.get(
            r[0].get("severity", "deviation"), 9), r[0].get("ref", "")))

    def unanswered(items: list[dict], kind: str) -> list[tuple[dict, dict]]:
        """A verdict the agent never returned, and one it returned in the WRONG
        vocabulary, both land here. The second case is why this is a set
        difference rather than a `ref not in verdicts` test: an item whose status
        matched no bucket used to be rendered in no section of the annexure at
        all, which is the one outcome worse than being reported wrongly."""
        answered = {c["ref"] for status in
                    (POLICY_STATUSES if kind == "policy" else RAC_STATUSES)
                    for c, _v in bucket(items, status)}
        return [(c, {"rationale": "no outcome was returned for this item"})
                for c in items if c["ref"] not in answered]

    parts: list[str] = []
    failed, met = bucket(controls, "deviation"), bucket(controls, "compliant")
    ungraded = bucket(controls, "not_assessable") + unanswered(controls, "policy")
    outside, within = bucket(parameters, "outside"), bucket(parameters, "within")
    unpositioned = bucket(parameters, "not_positioned") + unanswered(parameters, "rac")

    headline = []
    if controls:
        headline.append(f"{len(controls)} credit-policy check(s): **{len(failed)} "
                        f"deviation(s)**, {len(met)} compliant, {len(ungraded)} not assessable")
    if parameters:
        headline.append(f"{len(parameters)} risk-acceptance parameter(s): "
                        f"**{len(outside)} exception(s)**, {len(within)} within the "
                        f"criteria, {len(unpositioned)} not positioned")
    parts.append("Assessed " + "; ".join(headline) + ".")
    if notes:
        parts += ["", f"_{notes}_"]

    if controls:
        parts += ["", "### Credit policy"]
        if failed:
            parts += ["", "**Deviations identified**", ""]
            for item, verdict in failed:
                parts += _annexure_entry(item, verdict)
        else:
            parts += ["", "No deviations were identified against the applicable credit "
                          "policy."]
        if ungraded:
            parts += ["", "**Not assessable from the submitted documents**", ""]
            for item, verdict in ungraded:
                parts.append(_annexure_line(item, verdict))
            parts += ["", "_A control that cannot be assessed is a gap: these items require "
                          "further evidence before the proposal can be assessed against "
                          "them._"]
        if met:
            parts += ["", "**Compliant**", ""]
            parts += [_annexure_line(item, v) for item, v in met]

    if parameters:
        parts += ["", "### Risk-acceptance criteria (TM-RAC)", "",
                  "_The obligor's negotiated target market. A departure is an exception "
                  "for the credit committee to accept or decline on stated grounds — not "
                  "a breach of a control — and the criteria are read from the sheet "
                  "uploaded for this obligor._"]
        if outside:
            parts += ["", "**Exceptions highlighted**", ""]
            for item, verdict in outside:
                parts += _annexure_entry(item, verdict)
        else:
            parts += ["", "No parameter was found outside the criteria."]
        if within:
            parts += ["", "**Within the criteria**", ""]
            parts += [_annexure_line(item, verdict) for item, verdict in within]
        if unpositioned:
            parts += ["", "**Not positioned from the submitted documents**", ""]
            for item, verdict in unpositioned:
                parts.append(_annexure_line(item, verdict))
            parts += ["", "_These parameters could not be positioned against the pack. "
                          "That is a disclosure, not a finding either way._"]
    return "\n".join(parts)


def _annexure_entry(item: dict, verdict: dict) -> list[str]:
    """A named exception: what it is, where it came from, where the obligor sits,
    and what is being asked of the committee."""
    sev = item.get("severity", "deviation").upper()
    # The policy's or sheet's NAME, not its key. "UAE country credit policy" tells a
    # committee which appetite an exception is against; `policy:ae:security_perfection`
    # is a platform identifier, and it was printed beside every entry. The ref stays
    # on the stored finding, where the lineage view and the audit export read it.
    out = [f"- **[{sev}] {item.get('statement', item['ref'])}**"]
    origin = item.get("source_name") or ""
    if origin:
        out.append(f"    - Under: {origin}")
    if item.get("quote"):
        out.append(f"    - Stated in the sheet as: “{item['quote'][:300]}”")
    if verdict.get("observed"):
        label = "Actual position" if item.get("kind") == "rac" else "Observed"
        out.append(f"    - {label}: {verdict['observed']}")
    if verdict.get("rationale"):
        out.append(f"    - Assessment: {verdict['rationale']}")
    if item.get("guidance"):
        label = ("Basis on which acceptance is sought" if item.get("kind") == "rac"
                 else "Required action")
        out.append(f"    - {label}: {item['guidance']}")
    return out


def _annexure_line(item: dict, verdict: dict | None) -> str:
    """One line per assessed item. Attributed by the policy's or sheet's NAME —
    dropping the raw ref took the attribution with it, and a control the file cannot
    evidence still has to say whose requirement it is."""
    line = f"- {item.get('statement', item['ref'])}"
    origin = item.get("source_name") or ""
    if origin:
        line += f" — under {origin}"
    if verdict and verdict.get("observed"):
        line += f" — {verdict['observed']}"
    elif verdict and verdict.get("rationale"):
        line += f" — {verdict['rationale']}"
    return line


# How many extracted facts reach the assessment by default: the run setting
# "Facts per model call" (D-19). A whole memo produces several times this, so
# WHICH ones are sent is a correctness question, not a budget one.
MAX_ASSESSMENT_FACTS = limits.RUN_SETTINGS["grounding_max_facts"]


def _facts_for_checklist(facts: list[dict], checklist: list[dict],
                         limit: int = MAX_ASSESSMENT_FACTS) -> list[dict]:
    """Facts ordered so the ones bearing on a check come first.

    A check can only be concluded on evidence the agent can see. Ordering by
    section is arbitrary with respect to the checklist, so a memo with more facts
    than the cap silently withheld the figure a parameter is measured against —
    and the memo then reported that parameter as impossible to position rather
    than as the exception it was.
    """
    words: set[str] = set()
    for item in checklist:
        subject = str(item.get("metric") or item.get("subject") or "")
        words |= {w.strip(".,;:()/%").lower() for w in subject.split()
                  if len(w.strip(".,;:()/%")) >= 5}
    if not words:
        return facts[:limit]

    def relevance(fact: dict) -> int:
        label = f"{fact.get('item', '')} {fact.get('quote', '')}".lower()
        return sum(1 for w in words if w in label)

    ranked = sorted(range(len(facts)), key=lambda i: (-relevance(facts[i]), i))
    return [facts[i] for i in ranked[:limit]]


def _budget_memo_text(run, sections: list[dict], query: "G.Query"
                      ) -> tuple[list[dict], list[dict]]:
    """The memo's own text as a memo-level call reads it (section 9 of D-19):
    every section whole when they all fit the run's document budget; otherwise
    each section whole within its water-filled share, and a longer one as its
    paragraphs most relevant to the call, never its first characters. Returns
    the sections as sent and a record for each one sent as passages."""
    budget = _grounding_setting(run, "grounding_budget_chars")
    if sum(len(sec.get("content") or "") for sec in sections) <= budget:
        return sections, []
    items = [G.Item(key=f"section:{i}", kind="section_output",
                    label=str(sec.get("name") or sec.get("section_code") or ""),
                    doctype_code="section_output", text=sec.get("content") or "")
             for i, sec in enumerate(sections)]
    plan = G.plan_call(items, budget=budget, max_facts=0, query=query)
    sent, records = [], []
    for sec, it, ip in zip(sections, items, plan.items):
        sent.append({**sec, "content": G.item_text(it, ip)})
        if ip.mode != "whole":
            records.append({"section_code": sec.get("section_code"),
                            "subject_name": sec.get("subject_name") or "",
                            "kind": "section_output", "read": "passages", "chars": ip.chars,
                            "share": ip.share, "sent_chars": ip.sent_chars})
    return sent, records


def _party_names(case_snap: dict, run) -> list[str]:
    """Every named party on the transaction, primary borrower first.

    The assessment used to be told only `run.borrower_name`, so on a group
    proposal or a support-dependent facility it judged criteria belonging to
    parties it had never heard of."""
    names = [run.borrower_name] if run.borrower_name else []
    for key in ("borrowers", "guarantors", "insurers"):
        for entry in case_snap.get(key) or []:
            name = entry if isinstance(entry, str) else (entry or {}).get("name", "")
            if name and name not in names:
                names.append(name)
    return names


def _assess_policy(run_id: str) -> dict:
    """Test the transaction against every check on its checklist, ONCE.

    This is the single assessment both policy surfaces render (ADR-0011): the
    format's mandated Policy Exception table, and the annexure that lists every
    check with its verdict. Running it twice — once per surface — is what let the
    memo say "None identified" in one place and name a breach in the other, with
    neither being wrong on its own terms.

    The checks are the objective checklist the bank published, plus the criteria
    read out of the obligor's uploaded risk-acceptance sheet. Every check gets a
    verdict: the agent is required to return one per ref, and a ref it skips is
    reported as not-assessable rather than passed.
    """
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        policy_job = db.scalar(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.kind == "policy"))
        drafted = list(db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.kind == "initial",
            SectionJob.status == "complete").order_by(SectionJob.order_no)).all())
    # The evidence is the DECLARED set, not "whatever had finished" (ADR-0013).
    # Pooling every complete section made the assessment depend on scheduling:
    # a section outside the evidence set that happened to finish first was read,
    # and under worker concurrency the same run could be assessed on a different
    # pool twice. It also made the declared set decorative — narrowing it changed
    # the release gate and nothing else.
    evidence = set((policy_job.depends_on if policy_job else None) or [])
    if evidence:
        drafted = [s for s in drafted if s.section_code in evidence]
    # `subject_name` travels with the block. A per-entity section is drafted once
    # per party and the block instruction forbids the draft from naming its own
    # subject (the renderer prints it), so without this the assessment saw
    # several identically-titled blocks and reached verdicts it could not
    # attribute — while the memo printed a party name above each one.
    sections = [{"section_code": s.section_code, "name": s.name,
                 "subject_name": s.subject_name or "", "content": s.content or ""}
                for s in drafted]
    facts: list[dict] = []
    for s in drafted:
        # a figure pooled from a per-entity section is one party's figure
        facts.extend([{**f, "party": s.subject_name} if s.subject_name else f
                      for f in (s.facts or [])])

    checklist = run.resolution.get("checklist") or []
    # The fact list is capped before it reaches the agent, and a whole memo makes
    # far more facts than the cap. Taking the first N in section order dropped the
    # very figures the checklist needs: the obligor's gearing sat past the cap, so
    # a parameter it clearly breaches came back "not positioned". Facts that name
    # a check's own metric go first.
    pooled = len(facts)
    facts = _facts_for_checklist(facts, checklist,
                                 _grounding_setting(run, "grounding_max_facts"))
    facts_left_out = pooled - len(facts)
    # each section's text whole when the memo fits the run's budget, otherwise
    # its paragraphs that bear on the checklist; never its first characters
    sections, memo_records = _budget_memo_text(run, sections, G.names_query(
        [str(c.get("metric") or c.get("subject") or "") for c in checklist]))
    case_snap = run.resolution.get("case") or {}
    agent_rules = resolve_agent_rules(run, {
        role: (entry or {}).get("prompt_text")
        for role, entry in (run.resolution.get("agent_rules") or {}).items()})

    findings, notes, usage, model, ms = [], "", {}, "", None
    offline = False
    call: dict = {}
    if checklist:
        _t = time.monotonic()
        verdict = resolver.genai_deviations({
            "checklist": checklist, "sections": sections, "facts": facts,
            "transaction": {"borrower": run.borrower_name,
                            # every party on the file, so a criterion the
                            # checklist attributes to a guarantor is recognised
                            # as belonging to somebody on this transaction
                            "parties": ", ".join(_party_names(case_snap, run)),
                            # the countries of risk, primary first, which is
                            # what a country limit is written against
                            "exposure_countries": ", ".join(
                                case_snap.get("exposure_countries") or []),
                            "products": ", ".join(case_snap.get("products") or []),
                            "industry": run.resolution.get("industry_name", ""),
                            "segment": case_snap.get("segment", "")},
            "agent_rules": agent_rules.get("deviation"), **_knowledge_fields(run)})
        findings = verdict.get("findings") or []
        notes = verdict.get("notes", "")
        usage, model = verdict.get("usage") or {}, verdict.get("model", "")
        offline = bool(verdict.get("offline"))
        ms = int((time.monotonic() - _t) * 1000)
        # passed through, so the policy job's and the annexure's trace entries
        # can record the call this assessment made
        call = _call_fields(verdict)

    return {"checklist": checklist, "findings": findings, "notes": notes,
            "counts": outcome_counts(checklist, findings),
            "usage": usage, "model": model, "ms": ms, "offline": offline,
            "unavailable": bool(run.resolution.get("checklist_unavailable")) and not checklist,
            "facts_left_out": facts_left_out, "memo_text": memo_records,
            **call}


def _assessment_record(assessed: dict) -> dict:
    """What the assessment's trace entry says about what it was sent (L6): the
    facts the limit left out, and the sections sent as passages; nothing when
    nothing was."""
    left_out = int(assessed.get("facts_left_out") or 0)
    memo = assessed.get("memo_text") or []
    return {**({"facts_left_out": left_out} if left_out else {}),
            **({"grounding": memo} if memo else {}),
            **_cache_counts(assessed)}


def _stored_assessment(run_id: str) -> dict | None:
    """The assessment the policy section already ran, if it did.

    The annexure renders the SAME verdicts rather than asking again — that is the
    whole point. `None` means the policy job never completed (a failure, or a
    template that does not carry the section), and the caller assesses for itself
    so the annexure is never silently empty.
    """
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        job = db.scalar(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.kind == "policy",
            SectionJob.status == "complete"))
    stored = ((job.checks or {}).get("policy") if job else None) or None
    if not stored or "findings" not in stored:
        return None
    # The checklist itself is NOT re-stored on the job: it is already on the run's
    # immutable resolution, and two copies could disagree about what was assessed.
    return {"checklist": run.resolution.get("checklist") or [],
            "findings": stored["findings"], "notes": stored.get("notes", ""),
            "offline": bool(stored.get("offline")),
            # recount from the stored findings against the run's checklist rather
            # than trusting a stored tally: the counts are a view of the verdicts,
            # and two copies could disagree about what was assessed
            "counts": outcome_counts(run.resolution.get("checklist") or [],
                                     stored["findings"]),
            "unavailable": bool(run.resolution.get("checklist_unavailable"))
            and not (run.resolution.get("checklist") or [])}


def _run_policy(run_id: str, job_id: str, attempt: int) -> None:
    """The format's Policy Exception / Breaches section — assessed here, and
    rendered rather than drafted. Fail-open: any error still yields a section
    saying the check did not complete, so the memo never omits it silently.
    Written only while claim `attempt` still holds (ADR-0044)."""
    try:
        assessed = _assess_policy(run_id)
        content = build_policy_exceptions_section(
            assessed["checklist"], assessed["findings"], unavailable=assessed["unavailable"])
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            job = db.get(SectionJob, job_id)
            run = db.get(Run, run_id)
            job.status, job.finished_at, job.error = "complete", utcnow(), None
            job.content = content
            job.tokens_in = int(assessed["usage"].get("input_tokens", 0))
            job.tokens_out = int(assessed["usage"].get("output_tokens", 0))
            job.agent_trace = [{"agent": "deviation", "model": assessed["model"],
                                "ms": assessed["ms"], "tokens_in": job.tokens_in,
                                "tokens_out": job.tokens_out, **_call_fields(assessed),
                                "items": len(assessed["checklist"]),
                                **_flat_counts(assessed["counts"]),
                                **_assessment_record(assessed)}]
            # the verdicts live with the job that produced them, so the annexure
            # renders the same assessment instead of running a second one
            job.checks = {"policy": {"items": len(assessed["checklist"]),
                                     **assessed["counts"], "notes": assessed["notes"],
                                     "offline": bool(assessed.get("offline")),
                                     "findings": assessed["findings"]}}
            db.commit()
    except Exception as exc:
        log.exception("policy assessment failed for run %s", run_id)
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            job = db.get(SectionJob, job_id)
            job.status, job.finished_at = "failed", utcnow()
            job.error = str(exc)[:1000]
            job.content = ("The credit-policy check did not complete for this generation, so "
                           "no policy exceptions are recorded. This is a data gap, not a "
                           "clean opinion.")
            case_id = db.scalar(select(Run.case_id).where(Run.id == run_id))
            db.commit()
        _emit_job_failed(job, case_id, cause="exception", exc=exc)
    else:
        # Committed under this worker's claim: nothing from here on is a lost
        # claim (ADR-0044). The settlement is written whatever its detail does.
        try:
            detail = {"items": len(assessed["checklist"]), **assessed["counts"],
                      "checklist_versions": (run.master_versions or {}).get("checklist", {}),
                      # the two halves are listed apart, because a policy
                      # deviation and a target-market exception are different
                      # things for a committee to act on
                      "deviations": [f["ref"] for f in assessed["findings"]
                                     if f.get("status") == "deviation"],
                      "rac_exceptions": [f["ref"] for f in assessed["findings"]
                                         if f.get("status") == "outside"],
                      "job_id": job_id, "claims": job.attempts}
        except Exception as exc:
            detail = _ids_only(job, exc)
        audit.emit(settings, action="run.policy_assessed", entity_type="run",
                   entity_id=run_id, case_id=run.case_id, run_id=run_id, detail=detail)
    _after_section(job_id)


def _run_deviations(run_id: str, job_id: str, attempt: int) -> None:
    """The Policy & RAC Deviations annexure: every check, its verdict, and the
    master or uploaded sheet it came from.

    Renders the assessment the policy section already ran (ADR-0011) — it does not
    re-assess, which is what guarantees the two surfaces agree. It falls back to
    assessing for itself only when that section did not complete, so a failure
    upstream costs the annexure its shared provenance but never its content.
    Written only while claim `attempt` still holds (ADR-0044).
    """
    try:
        assessed = _stored_assessment(run_id)
        reused = assessed is not None
        if not reused:
            assessed = _assess_policy(run_id)
        content = build_deviation_section(
            assessed["checklist"], assessed["findings"], assessed.get("notes", ""),
            unavailable=assessed.get("unavailable", False))
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            job = db.get(SectionJob, job_id)
            run = db.get(Run, run_id)
            job.status, job.finished_at, job.error = "complete", utcnow(), None
            job.content = content
            if not reused:
                job.tokens_in = int(assessed["usage"].get("input_tokens", 0))
                job.tokens_out = int(assessed["usage"].get("output_tokens", 0))
                job.agent_trace = [{"agent": "deviation", "model": assessed["model"],
                                    "ms": assessed["ms"], "tokens_in": job.tokens_in,
                                    "tokens_out": job.tokens_out, **_call_fields(assessed),
                                    "items": len(assessed["checklist"]),
                                    **_flat_counts(assessed["counts"]),
                                    **_assessment_record(assessed)}]
            counts = assessed.get("counts") or {}
            job.checks = {"deviation": {"items": len(assessed["checklist"]), **counts,
                                        "notes": assessed.get("notes", ""),
                                        # says whether this rendered the policy
                                        # section's assessment or ran its own
                                        "reused_policy_assessment": reused}}
            db.commit()
    except Exception as exc:
        log.exception("deviation annexure failed for run %s", run_id)
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            job = db.get(SectionJob, job_id)
            job.status, job.finished_at = "failed", utcnow()
            job.error = str(exc)[:1000]
            job.content = ("The policy and risk-acceptance check did not complete for this "
                           "generation, so no deviation opinion is recorded. This is a data "
                           "gap, not a clean opinion.")
            case_id = db.scalar(select(Run.case_id).where(Run.id == run_id))
            db.commit()
        _emit_job_failed(job, case_id, cause="exception", exc=exc)
    else:
        # Committed under this worker's claim: nothing from here on is a lost
        # claim (ADR-0044). The settlement is written whatever its detail does.
        try:
            detail = {"items": len(assessed["checklist"]), **counts,
                      "reused_policy_assessment": reused,
                      "checklist_versions": (run.master_versions or {}).get("checklist", {}),
                      "deviations": [f["ref"] for f in assessed["findings"]
                                     if f.get("status") == "deviation"],
                      "rac_exceptions": [f["ref"] for f in assessed["findings"]
                                         if f.get("status") == "outside"],
                      "job_id": job_id, "claims": job.attempts}
        except Exception as exc:
            detail = _ids_only(job, exc)
        audit.emit(settings, action="run.deviations_checked", entity_type="run",
                   entity_id=run_id, case_id=run.case_id, run_id=run_id, detail=detail)
    _after_section(job_id)


# --------------------------------------------------------------- the reading pass
#
# One reading job per part of a long document (D-19, 3.5). One model call per
# part reads up to `sections_per_call` of the sections that use the document;
# a section the reply leaves out is asked again, a part the provider rejects as
# too long is read in halves, and a section with more facts than one call takes
# is read again alone. What could still not be read is a gap with its reason.
# After every call the job writes what it has, under its fence, so a claim that
# raises resumes where the last one stopped and no answered call is made again.


def _reading_model() -> str:
    """The model a reading would be made by now, as genai reports it, or "" when
    genai cannot say (no reuse is then possible)."""
    cfg = resolver.fetch_genai_config() or {}
    if not cfg.get("provider") or not cfg.get("model"):
        return ""
    return f"{cfg['provider']}:{cfg['model']}"


def _reading_prompt_version() -> str:
    """The reading prompt's version as genai reports it, so a reading made
    under another prompt is read again (A7); this side's own version when
    genai does not say."""
    cfg = resolver.fetch_genai_config() or {}
    return str(cfg.get("reading_prompt_version") or G.READING_PROMPT_VERSION)


def _reuse_key(run, sha256: str | None, part_chars: int, parts: int,
               sections: list[dict], facts_per_section: int, cap: int) -> str:
    """What a reading depends on (A7): the document (its sha256), how it is cut
    (part size and count), the sections and their subjects (with the prompt
    masters' versions), the model, the reading prompt's version, the bank's
    reading rules and the knowledge block. A reading is reused only under the
    same key; anything different is read again."""
    versions = getattr(run, "master_versions", None) or {}
    prompts = versions.get("prompts") or {}
    keys = versions.get("prompt_keys") or {}
    knowledge = _used_knowledge(run) if getattr(run, "resolution", None) else {}
    payload = {"doc_sha256": sha256 or "", "part_chars": part_chars, "parts": parts,
               "sections": sorted([s["section_code"], keys.get(s["section_code"], ""),
                                   prompts.get(s["section_code"]), s.get("focus", "")]
                                  for s in sections),
               "model": _reading_model(), "prompt_version": _reading_prompt_version(),
               "rules": (versions.get("agent_rules") or {}).get("reading"),
               "knowledge": (knowledge or {}).get("sha256") or "",
               "facts_per_section": facts_per_section, "output_cap": cap}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _answered_all(g: dict, codes: list[str]) -> bool:
    """Whether a reading job answered every one of `codes` over its part's
    whole range. A re-read made for some sections only carries the set's key
    but answered those sections alone, so it is not the part's reading for
    the others (VA-02)."""
    rng = g.get("range")
    if not (isinstance(rng, (list, tuple)) and len(rng) == 2):
        return False
    whole = [(int(rng[0]), int(rng[1]))]
    for code in codes:
        spans = [(int(a[0]), int(a[1])) for a in g.get("answered") or []
                 if isinstance(a, (list, tuple)) and len(a) == 3 and code in (a[2] or [])]
        if G._subtract(whole, G.union(spans)):
            return False
    return True


def _reusable_parts(db, run, key: str, codes: list[str]) -> dict[int, dict]:
    """part -> `{job_id, run_id}` of the newest reading of an earlier run of the
    same case, made under the same key, that read its part with no gap for
    every one of `codes`."""
    if not key or not _reading_model():
        return {}
    rows = db.execute(select(SectionJob, Run.case_id).join(Run, SectionJob.run_id == Run.id)
                      .where(SectionJob.kind == READING_KIND,
                             SectionJob.prompt_key == f"reading:{key}"[:80],
                             SectionJob.status == "complete",
                             SectionJob.run_id != run.id,
                             Run.case_id == run.case_id)).all()
    found: dict[int, tuple[str, dict]] = {}
    for row, _case in rows:
        g = row.grounding or {}
        if g.get("gaps") or not _answered_all(g, codes):
            continue
        source = g.get("reused_from") if isinstance(g.get("reused_from"), dict) else {
            "job_id": row.id, "run_id": row.run_id}
        part = int(g.get("part") or 0)
        stamp = str(g.get("created_at") or "")
        if part and (part not in found or stamp > found[part][0]):
            found[part] = (stamp, source)
    return {k: v for k, (_s, v) in found.items()}


def _reading_targets(db, run, doc_id: str, *, extra_codes: list[str] = (),
                     live_only: bool = False) -> list[dict]:
    """The sections a reading of `doc_id` is made for: every content section of
    the run whose documents hold it (only the queued and running ones for a
    reading made after run start), each listed once, by its code."""
    query = select(SectionJob).where(SectionJob.run_id == run.id,
                                     SectionJob.kind.in_(CONTENT_KINDS + ("regeneration",)))
    if live_only:
        query = query.where(SectionJob.status.in_(("queued", "running")))
    seen: dict[str, dict] = {}
    for job in db.scalars(query.order_by(SectionJob.order_no)).all():
        if job.section_code in seen or job.status == "skipped":
            continue
        if any((ref or {}).get("doc_id") == doc_id for ref in job.input_docs or []):
            seen[job.section_code] = section_focus(run.resolution or {}, job.section_code,
                                                   job.subject_industry or "")
    for code in extra_codes:
        if code not in seen:
            seen[code] = section_focus(run.resolution or {}, code)
    return list(seen.values())


def create_reading_set(db, run, ref: dict, *, sha256: str | None, text_chars: int,
                       part_chars: int, cause: str, sections: list[dict]
                       ) -> tuple[list[SectionJob], dict]:
    """One reading set: a reading job for every part of the document, targeted
    at `sections`. Parts an earlier run of the case read under the same key are
    reused rather than read again, when the run allows it (A7). Returns the jobs
    (flushed, so they have ids) and the `run.reading_planned` detail."""
    # A section whose budget was halved still has its reading cut into parts of
    # at least the smallest part size; a part the provider then rejects is split
    # by the reading itself (VB-8).
    part_chars = max(G.MIN_PART_CHARS, int(part_chars or 0))
    count = G.part_count(int(text_chars or 0), part_chars)
    facts_per_section = _grounding_setting(run, "reading_facts_per_section")
    cap = _reading_output_cap()
    key = _reuse_key(run, sha256, part_chars, count, sections, facts_per_section, cap)
    codes = [s.get("section_code") for s in sections if s.get("section_code")]
    reuse = (_reusable_parts(db, run, key, codes)
             if (_reading_reuse_enabled(run) and sha256) else {})
    set_id = new_id()
    head = _source_head(ref)
    created = iso(utcnow())
    jobs: list[SectionJob] = []
    for k in range(1, count + 1):
        g = {"set_id": set_id, "doc_id": ref.get("doc_id"), "label": ref.get("label", ""),
             "filename": ref.get("filename", "") or "",
             "doctype_code": ref.get("doctype_code", ""), "doc_sha256": sha256,
             "text_chars": int(text_chars or 0), "part": k, "parts": count,
             "part_chars": part_chars, "cause": cause,
             "facts_per_section": facts_per_section, "output_cap": cap,
             "sections": sections, "created_at": created, "reuse_key": key}
        if k in reuse:
            g["reuse_from"] = reuse[k]
        job = SectionJob(run_id=run.id, section_code=READING_SECTION_CODE,
                         name=f"Reading: {head}, part {k} of {count}"[:160], order_no=-1,
                         kind=READING_KIND, status="queued",
                         input_docs=[{kk: ref.get(kk, "") for kk in
                                      ("doc_id", "doctype_code", "label", "filename",
                                       "party_id")}],
                         grounding=g, prompt_key=f"reading:{key}"[:80])
        db.add(job)
        jobs.append(job)
    db.flush()
    detail = {"doc_id": ref.get("doc_id"), "set_id": set_id, "job_ids": [j.id for j in jobs],
              "parts": count, "part_chars": part_chars,
              "sections": [s["section_code"] for s in sections], "cause": cause,
              **({"reused_parts": sorted(reuse)} if reuse else {})}
    return jobs, detail


def _create_reread(db, run, doc_id: str, set_id: str, parts: list[int], codes: list[str],
                   cause: str) -> tuple[list[SectionJob], dict]:
    """The parts of a set that have gaps a later reading may clear, read again
    for only the sections that have them, as new jobs in the same set."""
    rows = [j for j in db.scalars(select(SectionJob).where(
        SectionJob.run_id == run.id, SectionJob.kind == READING_KIND)).all()
            if (j.grounding or {}).get("set_id") == set_id]
    by_part = {}
    for row in sorted(rows, key=lambda j: str((j.grounding or {}).get("created_at") or "")):
        by_part[int((row.grounding or {}).get("part") or 0)] = row
    created = iso(utcnow())
    jobs: list[SectionJob] = []
    for k in parts:
        src = by_part.get(k)
        if src is None:
            continue
        g0 = src.grounding or {}
        sections = [s for s in g0.get("sections") or [] if s.get("section_code") in codes]
        if not sections:
            continue
        g = {k2: g0[k2] for k2 in ("set_id", "doc_id", "label", "filename", "doctype_code",
                                   "doc_sha256", "text_chars", "part", "parts", "part_chars",
                                   "facts_per_section", "output_cap", "reuse_key")
             if k2 in g0}
        g.update({"cause": cause, "sections": sections, "created_at": created})
        job = SectionJob(run_id=run.id, section_code=READING_SECTION_CODE,
                         name=src.name, order_no=-1, kind=READING_KIND, status="queued",
                         input_docs=list(src.input_docs or []), grounding=g,
                         prompt_key=src.prompt_key)
        db.add(job)
        jobs.append(job)
    db.flush()
    detail = {"doc_id": doc_id, "set_id": set_id, "job_ids": [j.id for j in jobs],
              "parts": len(jobs), "part_chars": int((rows[0].grounding or {}).get("part_chars")
                                                     or 0) if rows else 0,
              "sections": list(codes), "cause": cause}
    return jobs, detail


def emit_reading_planned(run_id: str, case_id: str | None, detail: dict,
                         waiting: list[str]) -> None:
    audit.emit(settings, action="run.reading_planned", entity_type="run", entity_id=run_id,
               case_id=case_id, run_id=run_id,
               detail={**detail, "waiting_job_ids": list(waiting)})


def _wait_for_readings(run, job, needs: list[dict], attempt: int, *, budget: int) -> None:
    """Send the section back to the queue to wait for the readings it needs
    (3.7): the jobs a pending reading still has, a new reading of a document
    nobody has read for it, or a re-read of the parts whose gaps can pass.

    A cancelled run's section does not wait: it drafts with what it has, as a
    running job of a cancelled run finishes, so it never stays queued."""
    planned: list[dict] = []
    with SessionLocal() as db:
        if not _claim_holds(db, job.id, attempt):
            raise _ClaimLost(job.id)
        row = db.get(SectionJob, job.id)
        run_row = db.get(Run, row.run_id)
        if run_row.status == "cancelled":
            db.rollback()
            return
        g = dict(row.grounding or {})
        local = dict(getattr(job, "grounding", None) or {})
        for key in ("budget_chars", "halvings", "carried"):
            if key in local:
                g[key] = local[key]
        waits_for = list(g.get("waits_for") or [])
        rereads = list(g.get("rereads") or [])
        cause = ("prompt_too_long" if g.get("halvings") else
                 "regeneration" if row.kind == "regeneration" else
                 "retry" if g.get("retried") else "section")
        for need in needs:
            if need["kind"] == "pending":
                waits_for += need.get("job_ids") or []
            elif need["kind"] == "new":
                # another section may have planned it since this one looked
                existing = [j for j in db.scalars(select(SectionJob).where(
                    SectionJob.run_id == run_row.id, SectionJob.kind == READING_KIND,
                    SectionJob.status.in_(("queued", "running")))).all()
                    if (j.grounding or {}).get("doc_id") == need["doc_id"]
                    and any(s.get("section_code") == row.section_code
                            for s in (j.grounding or {}).get("sections") or [])]
                if existing:
                    waits_for += [j.id for j in existing]
                    continue
                sections = _reading_targets(db, run_row, need["doc_id"],
                                            extra_codes=[row.section_code], live_only=True)
                jobs, detail = create_reading_set(
                    db, run_row, need["ref"], sha256=need.get("sha256"),
                    text_chars=need.get("text_chars") or 0, part_chars=budget, cause=cause,
                    sections=sections)
                waits_for += [j.id for j in jobs]
                planned.append(detail)
            elif need["kind"] == "reread":
                jobs, detail = _create_reread(db, run_row, need["doc_id"], need["set_id"],
                                              need["parts"], [row.section_code], "reread")
                rereads.append(need["set_id"])
                waits_for += [j.id for j in jobs]
                if jobs:
                    planned.append(detail)
        g.update({"waits_for": list(dict.fromkeys(waits_for)),
                  "waits": int(g.get("waits") or 0) + 1})
        if rereads:
            g["rereads"] = list(dict.fromkeys(rereads))
        row.grounding = g
        row.status = "queued"
        row.claimed_at = None
        row.heartbeat_at = None
        row.agent_trace = []
        row.tokens_in = row.tokens_out = 0
        claims, case_id, run_id = row.attempts, run_row.case_id, run_row.id
        db.commit()
    for detail in planned:
        emit_reading_planned(run_id, case_id, detail, [job.id])
    audit.emit(settings, action="run.job_requeued", entity_type="run_section",
               entity_id=f"{run_id}:{job.section_code}", case_id=case_id, run_id=run_id,
               detail={"section": job.section_code, "job_id": job.id, "kind": job.kind,
                       "claims": claims, "reason": "waiting_for_reading",
                       "waits_for": g["waits_for"]})
    raise _Waiting(job.id)


def _upstream_reason(exc: BaseException) -> str:
    fields = upstream_fields(getattr(exc, "details", None)) if isinstance(exc, ApiError) else None
    return (fields or {}).get("reason") or ""


def _read_failure(exc: ApiError) -> str:
    """How a failed reading call is handled: `too_long` or `truncated` (read
    in halves), `timeout` (asked again in smaller pieces), `status_400` (a 400
    the provider worded in a way the matching does not know), or "" (raise, and
    the claim is retried)."""
    if exc.code == "prompt_too_long":
        return "too_long"
    if exc.code == "prompt_truncated":
        return "truncated"
    if exc.code == "reply_cut_off":
        # the reply ran to the model's limit: fewer sections a call (D-23)
        return "timeout"
    fields = upstream_fields(exc.details) or {}
    if fields.get("reason") == "timeout":
        return "timeout"
    if fields.get("reason") == "status" and fields.get("status") == 400:
        return "status_400"
    return ""


def _reading_cancelled(run_id: str) -> bool:
    with SessionLocal() as db:
        return db.scalar(select(Run.status).where(Run.id == run_id)) == "cancelled"


def _settle_reading(job_id: str, attempt: int, g: dict, facts: list, trace: list,
                    status: str = "complete", error: str | None = None) -> SectionJob:
    with SessionLocal() as db:
        if not _claim_holds(db, job_id, attempt):
            raise _ClaimLost(job_id)
        row = db.get(SectionJob, job_id)
        row.status = status
        row.finished_at = utcnow()
        row.error = error
        row.grounding = json.loads(json.dumps(g))
        row.facts = list(facts)
        row.agent_trace = list(trace)
        row.tokens_in = sum(int(t.get("tokens_in") or 0) for t in trace)
        row.tokens_out = sum(int(t.get("tokens_out") or 0) for t in trace)
        db.commit()
        db.refresh(row)
        db.expunge(row)
    return row


def _checkpoint(job_id: str, attempt: int, g: dict, facts: list, trace: list) -> None:
    with SessionLocal() as db:
        if not _claim_holds(db, job_id, attempt):
            raise _ClaimLost(job_id)
        row = db.get(SectionJob, job_id)
        row.grounding = json.loads(json.dumps(g))
        row.facts = list(facts)
        row.agent_trace = list(trace)
        row.tokens_in = sum(int(t.get("tokens_in") or 0) for t in trace)
        row.tokens_out = sum(int(t.get("tokens_out") or 0) for t in trace)
        db.commit()


def _gap(g: dict, start: int, end: int, codes, reason: str, upstream: str = "",
         split: bool | None = None) -> None:
    gap = {"start": int(start), "end": int(end),
           "codes": list(codes) if codes is not None else None,
           "reason": reason, "upstream": upstream or ""}
    if split is not None:
        # whether the piece was split before it was given up, so its words do
        # not claim a split that was never tried (VA-06)
        gap["split"] = bool(split)
    g.setdefault("gaps", []).append(gap)


def _knowledge_refused(run_id: str, job_id: str, block_chars: int) -> dict | None:
    """`{"knowledge_chars", "guides"}` when another reading job of this run
    found the run's knowledge block more than half of a prompt the model
    refused at its smallest piece (SEAM-4), else None. The run sends one
    block to every call, so this job's calls would be refused too."""
    if block_chars <= 0:
        return None
    with SessionLocal() as db:
        rows = db.execute(select(SectionJob.id, SectionJob.grounding).where(
            SectionJob.run_id == run_id, SectionJob.kind == READING_KIND,
            SectionJob.id != job_id)).all()
    for _id, grounding in rows:
        for gap in (grounding or {}).get("gaps") or []:
            if (isinstance(gap, dict) and gap.get("reason") == "knowledge_too_long"
                    and int(gap.get("knowledge_chars") or 0) == block_chars):
                return {"knowledge_chars": block_chars, "guides": gap.get("guides") or ""}
    return None


def _cache_part(trace: list[dict], queue: list[dict], start: int, end: int,
                halves: Callable[[int, int], list[tuple[int, int]]] | None = None) -> bool:
    """Whether a reading call on `[start, end)` asks a provider that caches to
    keep the part (FX2R-1). A range is a part, or a piece of one after halving.
    A cache point pays only when a later call reads it, so this is true only
    when the call can read the part, or a later call will:

    - an earlier call on the range sent true and was not refused as too long,
      so it may have written the part (a refused call wrote nothing); or
    - another queued task has the range, so a later call reads what this one
      writes. A task queued on a range that a call was refused on as too long
      (or read only in part) counts as planned on every piece the halving makes
      of that range (`halves`, deterministic), and so on down: that task's call
      is refused and halved the same way.

    Otherwise it is false: a part one group reads, with or without one
    follow-up or retry, is never written. Each call's trace entry records what
    it sent, so a resumed attempt decides the same way. A trace entry written
    before entries recorded it has no `cache_part` and counts as false."""
    calls = [t for t in trace
             if t.get("agent") == "reading" and len(t.get("range") or ()) == 2]
    if any(list(t["range"]) == [start, end] and t.get("cache_part") is True
           and t.get("error") != "prompt_too_long" for t in calls):
        return True
    refused = {(int(t["range"][0]), int(t["range"][1])) for t in calls
               if t.get("error") in ("prompt_too_long", "prompt_truncated")}
    planned = {(int(q["start"]), int(q["end"])) for q in queue}
    seen: set[tuple[int, int]] = set()
    while planned:
        rng = planned.pop()
        if rng == (start, end):
            return True
        if rng in seen:
            continue
        seen.add(rng)
        if halves is not None and rng in refused:
            planned.update(h for h in map(tuple, halves(*rng)) if h != rng)
    return False


def _stop_for_knowledge(g: dict, tasks: list[dict], found: dict) -> None:
    """Name every stretch still to read as not read because the knowledge
    block fills the prompt, and make no more calls (SEAM-4)."""
    for task in tasks:
        gap = {"start": int(task["start"]), "end": int(task["end"]),
               "codes": list(task["codes"]) if task.get("codes") is not None else None,
               "reason": "knowledge_too_long", "upstream": "",
               "knowledge_chars": int(found["knowledge_chars"]),
               "guides": found.get("guides") or ""}
        g.setdefault("gaps", []).append(gap)
    g["queue"] = []


def _billed(exc: ApiError) -> dict:
    """The tokens a provider counted for a call genai then refused to use, a
    prompt it read only in part (VB-7): genai's error details carry them."""
    details = exc.details if isinstance(getattr(exc, "details", None), dict) else {}
    out: dict = {}
    for key, name in (("tokens_counted", "tokens_in"), ("input_tokens", "tokens_in"),
                      ("tokens_out", "tokens_out"), ("output_tokens", "tokens_out")):
        value = details.get(key)
        if name not in out and isinstance(value, int) and not isinstance(value, bool) \
                and value > 0:
            out[name] = value
    if out:
        out["token_method"] = "provider"
    return out


def _name_gap_pages(g: dict, text: str | None, page_map: list | None) -> None:
    """Each gap's pages as a reader names them, and every page a gap covers,
    written while the part's text is in hand: the job never keeps the text."""
    pages: set[int] = set()
    for gap in g.get("gaps") or []:
        if text is not None:
            gap.setdefault("pages", G.range_locator(text, page_map or [],
                                                    [(gap["start"], gap["end"])]))
            pages |= set(G.pages_in(page_map or [], len(text), gap["start"], gap["end"]))
        elif not gap.get("pages") and g.get("pages"):
            gap["pages"] = G.render_pages(g["pages"])
            pages |= set(g["pages"])
    g["unread_pages"] = sorted(pages)


def _emit_reading_completed(row: SectionJob, case_id: str | None) -> None:
    g = row.grounding or {}
    pages = g.get("pages") or []
    try:
        detail = {"section": READING_SECTION_CODE, "kind": READING_KIND, "job_id": row.id,
                  "claims": row.attempts, "doc_id": g.get("doc_id"), "set_id": g.get("set_id"),
                  "part": g.get("part"), "parts": g.get("parts"),
                  "pages": [pages[0], pages[-1]] if pages else [],
                  "facts": len(row.facts or []), "facts_dropped": int(g.get("facts_dropped") or 0),
                  "calls": int(g.get("calls") or 0), "split": int(g.get("split") or 0),
                  "gaps": len(g.get("gaps") or []), "more_left": list(g.get("more_left") or []),
                  "unread_pages": sorted(set(g.get("unread_pages") or []))[:500],
                  "offline": bool(g.get("offline")),
                  **({"reused_from": g["reused_from"]} if g.get("reused_from") else {}),
                  "tokens_in": row.tokens_in, "tokens_out": row.tokens_out,
                  "token_usage": _token_usage(row.agent_trace or []),
                  "agents": [t.get("agent") for t in row.agent_trace or []]}
    except Exception as exc:
        detail = _ids_only(row, exc)
    audit.emit(settings, action="run.reading_completed", entity_type="run_section",
               entity_id=f"{row.run_id}:{READING_SECTION_CODE}", case_id=case_id,
               run_id=row.run_id, detail=detail)


def _copy_reading(g: dict, ref: dict) -> tuple[dict, list[dict]] | None:
    """What an earlier run's reading of this part took, for this job (A7), or
    None when that reading is gone."""
    source = g.get("reuse_from") or {}
    with SessionLocal() as db:
        src = db.get(SectionJob, source.get("job_id")) if source.get("job_id") else None
        if src is None or src.status != "complete":
            return None
        sg = dict(src.grounding or {})
        facts = list(src.facts or [])
    out = dict(g)
    for key in ("range", "pages", "answered", "page_scores", "offline", "facts_dropped"):
        if key in sg:
            out[key] = sg[key]
    out.update({"gaps": [], "calls": 0, "split": 0, "more_left": [],
                "reused_from": {"run_id": source.get("run_id"), "job_id": source.get("job_id")}})
    out.pop("queue", None)
    label = g.get("label") or ref.get("label") or ""
    copied = [{**f, "doc_id": g.get("doc_id"), "source": label} for f in facts
              if isinstance(f, dict)]
    return out, copied


def _run_reading(run_id: str, job_id: str, attempt: int) -> None:
    """Read one part of a long document for every section that uses it (3.5).
    Settles `complete` (gaps carry their reasons) or, after every claim it is
    allowed, `failed` with the facts it had and a gap for the rest."""
    case_id = None
    g: dict = {}
    facts: list[dict] = []
    trace: list[dict] = []
    fetched = False
    try:
        with SessionLocal() as db:
            job = db.get(SectionJob, job_id)
            run = db.get(Run, run_id)
            case_id = run.case_id
            g = json.loads(json.dumps(job.grounding or {}))
            facts = list(job.facts or [])
            trace = list(job.agent_trace or [])
            ref = dict((job.input_docs or [{}])[0] or {})
            knowledge = _knowledge_fields(run)
            block_chars = len(knowledge.get("knowledge_block") or "")
            guides = _guide_names(_used_knowledge(run)) if block_chars else ""
            rules = resolve_agent_rules(run, {
                role: (entry or {}).get("prompt_text")
                for role, entry in ((run.resolution or {}).get("agent_rules") or {}).items()})
            run_status = run.status
        codes = [s.get("section_code") for s in g.get("sections") or []
                 if isinstance(s, dict) and s.get("section_code")]
        sections = {s["section_code"]: s for s in g.get("sections") or [] if isinstance(s, dict)}
        if run_status == "cancelled":
            rng = g.get("range") or [0, int(g.get("text_chars") or 0)]
            _gap(g, rng[0], rng[1], None, "run_cancelled")
            _name_gap_pages(g, None, None)
            row = _settle_reading(job_id, attempt, g, facts, trace)
            _emit_reading_completed(row, case_id)
            return
        if g.get("reuse_from") and not g.get("calls"):
            copied = _copy_reading(g, ref)
            if copied is not None:
                g, facts = copied
                row = _settle_reading(job_id, attempt, g, facts, trace)
                _emit_reading_completed(row, case_id)
                return
            g.pop("reuse_from", None)
        extract = resolver.fetch_document_extract(g["doc_id"])
        fetched = True
        text = extract.get("text") or ""
        page_map = list(extract.get("page_map") or [])
        if (extract.get("sha256") and g.get("doc_sha256")
                and extract["sha256"] != g["doc_sha256"]):
            rng = g.get("range") or [0, len(text)]
            _gap(g, rng[0], rng[1], None, "text_changed")
            _name_gap_pages(g, None, None)
            row = _settle_reading(job_id, attempt, g, facts, trace)
            _emit_reading_completed(row, case_id)
            return
        part, parts = int(g.get("part") or 1), int(g.get("parts") or 1)
        part_chars = int(g.get("part_chars") or len(text) or 1)
        start, end = G.part_range(text, page_map, part_chars, part, parts)
        pages = G.pages_in(page_map, len(text), start, end)
        g["range"], g["pages"] = [start, end], pages
        cap = int(g.get("output_cap") or _reading_output_cap())
        limit_first = int(g.get("facts_per_section") or 12)
        per = G.sections_per_call(cap, limit_first)
        groups = [codes[i:i + per] for i in range(0, len(codes), per)] or [[]]
        g.setdefault("groups", len(groups))
        queue = g.get("queue")
        if queue is None:
            answered = {(a[0], a[1], c) for a in g.get("answered") or [] for c in a[2]}
            queue = [{"start": start, "end": end, "codes": grp, "limit": limit_first,
                      "kind": "first", "level": 0}
                     for grp in groups
                     if grp and not all((start, end, c) in answered for c in grp)]
        g.setdefault("answered", [])
        g.setdefault("gaps", [])
        g.setdefault("page_scores", {})
        g.setdefault("calls", 0)
        g.setdefault("split", 0)
        g.setdefault("more_left", [])
        g.setdefault("facts_dropped", 0)
        g["queue"] = queue
        # Another reading of this run found the knowledge block too long for
        # the model at its smallest piece: this part's calls would carry the
        # same block, so none is made (SEAM-4).
        found = _knowledge_refused(run_id, job_id, block_chars) if g["queue"] else None
        if found:
            _stop_for_knowledge(g, list(g["queue"]), found)
        _checkpoint(job_id, attempt, g, facts, trace)
        solo = G.solo_limit(cap)
        while g["queue"]:
            # the call cap grows with the pieces a part is split into for every
            # section (too long, a timeout), not with a section's follow-ups on
            # halves of it, which are bounded by the cap instead (VA-11)
            pieces = 1 + int(g["split"]) - int(g.get("more_splits") or 0)
            if g["calls"] >= 3 * int(g["groups"]) * pieces + 6:
                for task in g["queue"]:
                    _gap(g, task["start"], task["end"], task["codes"], "call_limit")
                g["queue"] = []
                break
            if _reading_cancelled(run_id):
                for task in g["queue"]:
                    _gap(g, task["start"], task["end"], task["codes"], "run_cancelled")
                g["queue"] = []
                break
            task = g["queue"].pop(0)
            s, e, tcodes = int(task["start"]), int(task["end"]), list(task["codes"])
            payload = {"doctype_code": g.get("doctype_code") or "unknown",
                       "label": g.get("label") or "", "part": part, "parts": parts,
                       "text": text[s:e], "marks": G.marks(text, page_map, s, e),
                       "sections": [{"code": c, "name": sections.get(c, {}).get("name", ""),
                                     "focus": sections.get(c, {}).get("focus", "")}
                                    for c in tcodes],
                       "max_facts_per_section": int(task["limit"]),
                       "agent_rules": rules.get("reading"), **knowledge,
                       "cache_part": _cache_part(
                           trace, g["queue"], s, e,
                           halves=lambda a, b: G.split_range(text, page_map, a, b))}
            _t = time.monotonic()
            failure, resp, billed, refused_chars = "", {}, {}, 0
            # a piece the provider rejects as too long is split while it is
            # longer than twice the smallest split piece, whatever the budget,
            # so a part at the smallest budget is still retried smaller (VA-06)
            splittable = (int(task["level"]) < G.SPLIT_LEVELS
                          and e - s > 2 * G.MIN_SPLIT_CHARS)
            try:
                resp = resolver.genai_read_part(payload)
            except ApiError as exc:
                failure = _read_failure(exc)
                if failure == "status_400":
                    if g.get("assumed_too_long") or not splittable:
                        raise
                    g["assumed_too_long"] = True
                    failure = "too_long"
                if not failure:
                    raise
                billed = _billed(exc)
                refused_chars = _prompt_chars(exc, payload, reading=True)
            g["calls"] += 1
            entry = {"agent": "reading", "model": resp.get("model", "") if resp else "",
                     "tokens_in": int((resp.get("usage") or {}).get("input_tokens", 0)),
                     "tokens_out": int((resp.get("usage") or {}).get("output_tokens", 0)),
                     "ms": int((time.monotonic() - _t) * 1000), **_call_fields(resp),
                     **_cache_counts(resp), "part": part,
                     "pages": [pages[0], pages[-1]] if pages else [], "range": [s, e],
                     "task": task["kind"], "level": int(task["level"]),
                     "sections": len(tcodes), "offline": bool(resp.get("offline")),
                     # what the call asked a provider that caches to do with the
                     # part, so a resumed attempt decides the same way (FX2R-1)
                     "cache_part": bool(payload["cache_part"])}
            method = (resp.get("usage") or {}).get("method")
            if method:
                entry["token_method"] = method
            # a call the provider answered and billed before genai refused it
            entry.update(billed)
            if failure in ("too_long", "truncated"):
                entry["error"] = "prompt_too_long" if failure == "too_long" else "prompt_truncated"
                # Still refused at the smallest piece, with the knowledge block
                # more than half of the prompt: no smaller piece can fit, so the
                # job stops at once and names the rest as not read (SEAM-4). A
                # block found too long by another reading of the run stops this
                # one too. A block that is not most of the prompt splits as before.
                found = None
                if block_chars:
                    if not splittable and _block_fills(block_chars, refused_chars):
                        found = {"knowledge_chars": block_chars, "guides": guides}
                    else:
                        found = _knowledge_refused(run_id, job_id, block_chars)
                if found:
                    _stop_for_knowledge(g, [task] + list(g["queue"]), found)
                elif splittable:
                    halves = G.split_range(text, page_map, s, e)
                    g["queue"][0:0] = [{**task, "start": a, "end": b,
                                        "level": int(task["level"]) + 1} for a, b in halves]
                    g["split"] += 1
                else:
                    _gap(g, s, e, tcodes, entry["error"], split=int(task["level"]) > 0)
                trace.append(entry)
                _checkpoint(job_id, attempt, g, facts, trace)
                continue
            unanswered: list[str]
            timed_out = failure == "timeout"
            if timed_out:
                entry["error"] = "timeout"
                unanswered = list(tcodes)
            elif not resp.get("parse_ok", True):
                unanswered = list(tcodes)
            else:
                missing = set(resp.get("missing_codes") or [])
                reply = resp.get("sections") or {}
                unanswered = [c for c in tcodes if c in missing or c not in reply]
                more: list[str] = []
                kept = 0
                for c in tcodes:
                    if c in unanswered:
                        continue
                    body = reply.get(c) or {}
                    new = [{**f, "section_code": c, "doc_id": g.get("doc_id"), "part": part,
                            "source": g.get("label") or ""}
                           for f in body.get("facts") or [] if isinstance(f, dict)]
                    kept += len(new)
                    facts = G.dedupe_facts(facts + new, per_section=True)
                    scores = g["page_scores"].setdefault(c, {})
                    for entry_p in body.get("pages") or []:
                        try:
                            pg, sc = str(int(entry_p.get("page"))), float(entry_p.get("score"))
                        except (TypeError, ValueError, AttributeError):
                            continue
                        if sc > float(scores.get(pg, 0.0)):
                            scores[pg] = sc
                    g["answered"].append([s, e, [c]])
                    if body.get("more"):
                        more.append(c)
                g["facts_dropped"] += int(resp.get("facts_dropped") or 0)
                entry.update({"facts": kept, "facts_dropped": int(resp.get("facts_dropped") or 0),
                              "missing_codes": len(unanswered), "more": more})
                # A section's follow-ups go to the back of the queue, so every
                # group's first call is made before any follow-up and the call
                # cap only ever cuts follow-ups (VA-11).
                for c in more:
                    if task["kind"] in ("first", "retry"):
                        g["queue"].append({"start": s, "end": e, "codes": [c],
                                           "limit": max(limit_first, solo), "kind": "more",
                                           "level": int(task["level"])})
                    elif task["kind"] == "more" and e - s > G.MIN_PART_CHARS:
                        halves = G.split_range(text, page_map, s, e)
                        g["queue"].extend({"start": a, "end": b, "codes": [c],
                                           "limit": int(task["limit"]), "kind": "more2",
                                           "level": int(task["level"])} for a, b in halves)
                        g["split"] += 1
                        g["more_splits"] = int(g.get("more_splits") or 0) + 1
                    else:
                        _gap(g, s, e, [c], "more_than_limit")
                        if c not in g["more_left"]:
                            g["more_left"].append(c)
            if unanswered:
                if task["kind"] == "retry":
                    for c in unanswered:
                        _gap(g, s, e, [c], "part_failed" if timed_out else "unparsed",
                             "timeout" if timed_out else "")
                elif len(unanswered) > 1:
                    half = (len(unanswered) + 1) // 2
                    g["queue"][0:0] = [{**task, "codes": unanswered[:half], "kind": "retry"},
                                       {**task, "codes": unanswered[half:], "kind": "retry"}]
                elif timed_out and e - s > G.MIN_PART_CHARS:
                    halves = G.split_range(text, page_map, s, e)
                    g["queue"][0:0] = [{**task, "start": a, "end": b, "codes": unanswered,
                                        "kind": "retry"} for a, b in halves]
                    g["split"] += 1
                else:
                    g["queue"].insert(0, {**task, "codes": unanswered, "kind": "retry"})
            if resp:
                key = "offline_calls" if resp.get("offline") else "live_calls"
                g[key] = int(g.get(key) or 0) + 1
            g["offline"] = bool(g.get("offline_calls")) and not g.get("live_calls")
            trace.append(entry)
            _checkpoint(job_id, attempt, g, facts, trace)
        g.pop("queue", None)
        _name_gap_pages(g, text, page_map)
        row = _settle_reading(job_id, attempt, g, facts, trace)
    except _ClaimLost:
        _superseded(job_id)
        return
    except Exception as exc:
        log.exception("reading job %s of run %s failed", job_id, run_id)
        requeued = False
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            row = db.get(SectionJob, job_id)
            if row.attempts < MAX_SECTION_ATTEMPTS:
                # back to the queue under the fence; the next claim resumes
                # from what was checkpointed after each call
                row.status = "queued"
                row.claimed_at = None
                row.heartbeat_at = None
                requeued = True
            else:
                gs = json.loads(json.dumps(row.grounding or {}))
                rng = gs.get("range") or [0, int(gs.get("text_chars") or 0)]
                reason = "part_failed" if fetched else "document_unavailable"
                upstream = _upstream_reason(exc) if fetched else ""
                answered = [(a[0], a[1], c) for a in gs.get("answered") or [] for c in a[2]]
                for c in [s.get("section_code") for s in gs.get("sections") or []]:
                    covered = [(a, b) for a, b, cc in answered if cc == c]
                    covered += [(x["start"], x["end"]) for x in gs.get("gaps") or []
                                if x.get("codes") is None or c in (x.get("codes") or [])]
                    for a, b in G._subtract([tuple(rng)], G.union(covered)):
                        _gap(gs, a, b, [c], reason, upstream)
                gs.pop("queue", None)
                _name_gap_pages(gs, None, None)
                row.grounding = gs
                row.status = "failed"
                row.finished_at = utcnow()
                row.error = str(exc)[:1000]
            db.commit()
            db.refresh(row)
            db.expunge(row)
        if requeued:
            audit.emit(settings, action="run.job_requeued", entity_type="run_section",
                       entity_id=f"{run_id}:{READING_SECTION_CODE}", case_id=case_id,
                       run_id=run_id,
                       detail={"section": READING_SECTION_CODE, "job_id": job_id,
                               "kind": READING_KIND, "claims": row.attempts,
                               "reason": "reading_failed"})
        else:
            _emit_job_failed(row, case_id, cause="exception", exc=exc)
        return
    _emit_reading_completed(row, case_id)


def process_job(job_id: str) -> None:
    with SessionLocal() as db:
        job = db.get(SectionJob, job_id)
        run = db.get(Run, job.run_id)
    set_correlation_id(run.correlation_id)
    # The claim this worker holds. Every result write below is fenced on it, so
    # a worker that lost its lease while it ran writes nothing over the newer
    # claim's job (ADR-0044).
    attempt = job.attempts

    # memo-level cross-section consistency phase (consistency_scope=post_generation)
    if job.kind == "reconcile":
        _run_reconcile(run.id, job_id, attempt)
        return
    if job.kind == "policy":
        _run_policy(run.id, job_id, attempt)
        return
    if job.kind == "deviation":
        _run_deviations(run.id, job_id, attempt)
        return
    if job.kind == READING_KIND:
        _run_reading(run.id, job_id, attempt)
        return

    trace: list[dict] = []
    try:
        result = _run_agent_pipeline(run, job, trace)
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            job = db.get(SectionJob, job_id)
            job.status = "complete"
            job.finished_at = utcnow()
            job.error = None
            job.content = result["content"]
            job.facts = result["facts"]
            job.checks = result["checks"]
            job.agent_trace = result["trace"]
            job.tokens_in = result["tokens_in"]
            job.tokens_out = result["tokens_out"]
            job.untraceable = result["untraceable"]
            job.citations = result.get("citations") or []
            # Pinned so a later re-check measures an accepted revision against
            # THIS contract rather than whatever the master says by then
            # (ADR-0024). Stored whether or not the `structure` check is switched
            # on: the contract is what the section declares, and a bank that turns
            # the check on later still wants an edited section judged by what it
            # declared at the time.
            job.structure_contract = result.get("structure_contract") or {}
            job.grounding_empty = bool(result.get("grounding_empty"))
            job.sources = result.get("sources") or []
            if result.get("grounding") is not None:
                job.grounding = dict(result["grounding"])
            run = db.get(Run, job.run_id)
            if run.model_identity in ("", "pending"):
                run.model_identity = result["model"]
            db.commit()
    except _Waiting:
        # back in the queue for a long document's reading (D-19): nothing was
        # drafted, so nothing settles and the run is not looked at
        return
    except _ClaimLost:
        _superseded(job_id)
        return
    except Exception as exc:
        log.exception("section %s of run %s failed", job.section_code, job.run_id)
        with SessionLocal() as db:
            if not _claim_holds(db, job_id, attempt):
                _superseded(job_id)
                return
            job = db.get(SectionJob, job_id)
            job.status = "failed"
            job.finished_at = utcnow()
            job.error = str(exc)[:1000]
            # The calls the section completed before it failed were made and
            # billed, so they stay on its trace and in its counts (ADR-0006).
            job.agent_trace = trace
            job.tokens_in = sum(int(t.get("tokens_in") or 0) for t in trace)
            job.tokens_out = sum(int(t.get("tokens_out") or 0) for t in trace)
            db.commit()
        # under the case, so it shows wherever the case's events do, and with
        # the model call's own codes where genai's retry point gave up
        _emit_job_failed(job, run.case_id, cause="exception", exc=exc)
    else:
        # Committed under this worker's claim: nothing from here on is a lost
        # claim (ADR-0044). The settlement is written whatever its detail does,
        # and the run is settled below.
        try:
            detail = {"section": job.section_code, "kind": job.kind,
                      # which job: one per party, retry or regeneration under
                      # the one entity id
                      "job_id": job.id,
                      # the claims it had when it settled, so a retry's event
                      # and this one are ordered by claims, not by arrival
                      "claims": job.attempts,
                      "untraceable": job.untraceable,
                      "tokens_in": job.tokens_in,
                      "tokens_out": job.tokens_out,
                      # per-agent token breakdown (immutable record), with
                      # genai's call record where it made one
                      "token_usage": _token_usage(job.agent_trace),
                      "agents": [t["agent"] for t in job.agent_trace],
                      "checks": {k: v.get("passed") for k, v in job.checks.items()}}
        except Exception as exc:
            detail = _ids_only(job, exc)
        audit.emit(settings, action="run.section_completed", entity_type="run_section",
                   entity_id=f"{run.id}:{job.section_code}", case_id=run.case_id,
                   run_id=run.id, detail=detail)

    _after_section(job_id)


def _after_section(job_id: str) -> None:
    with SessionLocal() as db:
        job = db.get(SectionJob, job_id)
        run = db.get(Run, job.run_id)

    if job.kind == READING_KIND:
        # a reading never settles a run: the sections that wait for it are
        # released by the claim's readiness check
        return

    if job.kind == "reconcile":
        # the memo-level phase is done (or failed) — settle/hand off the run
        _maybe_finalize(job.run_id)
        return

    if job.kind == "regeneration" or (run.cam_id and job.status == "complete"):
        # a CAM already exists — the fresh draft joins it: as a new version of
        # the matching section, or as a late-arriving section (a retried
        # failure was never part of the original handoff)
        if run.cam_id and job.status == "complete":
            match, fetched = None, False
            try:
                cam = resolver.fetch_cam(run.cam_id)
                match = next((s for s in cam["sections"]
                              if s["section_code"] == job.section_code), None)
                fetched = True
                if match:
                    resolver.push_section_version(run.cam_id, match["id"], job.content)
                else:
                    resolver.create_cam_section(run.cam_id, {
                        "section_code": job.section_code, "name": job.name,
                        "order": job.order_no, "content": job.content or "",
                        "fixed_format": job.fixed_format})
                audit.emit(settings, action="run.section_regenerated",
                           entity_type="run_section",
                           entity_id=f"{run.id}:{job.section_code}",
                           case_id=run.case_id, run_id=run.id, cam_id=run.cam_id,
                           detail={"section": job.section_code,
                                   "late_join": match is None, "job_id": job.id})
            except Exception as exc:
                log.exception("failed to push regenerated section to output service")
                # The job is complete and the memo never got its draft: on the
                # trail, not only in a log line (ADR-0045). Whether it would have
                # joined late is known only once the memo was read.
                audit.emit(settings, action="run.delivery_failed",
                           entity_type="run_section",
                           entity_id=f"{run.id}:{job.section_code}",
                           case_id=run.case_id, run_id=run.id, cam_id=run.cam_id,
                           detail={"section": job.section_code,
                                   **failure_fields(exc, job=job, cause="exception"),
                                   **({"late_join": match is None} if fetched else {})})
        if job.kind in CONTENT_KINDS:
            # a retried section still settles its run's status (running -> a
            # terminal state) even though the CAM handoff already happened
            _maybe_finalize(run.id)
        return

    _maybe_finalize(run.id)


def _notify_run(run: Run, status: str, cam_id: str | None,
                *, reason: str | None = None) -> None:
    """In-app notification to the run's creator that generation finished
    (FR-D07 addendum). Best-effort: a notification failure never breaks a run."""
    kind = {"complete": "run_complete", "partial": "run_partial"}.get(status, "run_failed")
    borrower = run.borrower_name or "the borrower"
    if reason == "handoff":
        # The sections exist; only the delivery failed. Saying "produced no
        # sections" here would be false, and saying "ready" would be worse.
        title, body = (f"CAM could not be delivered — {borrower}",
                       "Every section was drafted, but handing the memo to the "
                       "output service failed. Open the run and retry — the "
                       "drafted sections are kept, and nothing is generated again.")
    elif status == "failed":
        title, body = (f"CAM generation failed — {borrower}",
                       "The run produced no sections. Open the run to retry.")
    elif status == "partial":
        title, body = (f"CAM ready with gaps — {borrower}",
                       "Generation finished; some sections failed — see the memo's "
                       "data-gap trailer.")
    else:
        title, body = (f"CAM ready — {borrower}",
                       "Your Credit Assessment Memo has finished generating and is "
                       "ready to review.")
    try:
        with SessionLocal() as db:
            db.add(Notification(username=run.created_by, kind=kind, title=title, body=body,
                                run_id=run.id, case_id=run.case_id, cam_id=cam_id))
            db.commit()
    except Exception:  # pragma: no cover - notifications are best-effort
        log.exception("failed to write completion notification for run %s", run.id)
    _email_run_complete(run, kind, title, body, cam_id)


# tests set this True so completion emails dispatch synchronously and can be asserted
_EMAIL_DISPATCH_SYNC = False


def _email_run_complete(run: Run, kind: str, title: str, body: str,
                        cam_id: str | None = None) -> None:
    """Email the run's creator (best-effort, gated by the 'email_notifications'
    master toggle). The blocking work — the contact lookup and the SMTP send — runs
    in a background daemon thread, so it never holds the finalize lock or stalls the
    worker (a slow/unreachable relay can't delay other runs). When no SMTP host is
    configured the mailer logs the message instead of sending (dev/no-op)."""
    if not _email_enabled():
        return
    # snapshot the fields the thread needs so it never touches the ORM object off-session
    job = (run.created_by, run.id, kind, title, body, cam_id)
    if _EMAIL_DISPATCH_SYNC:
        _send_completion_email(*job)
    else:
        threading.Thread(target=_send_completion_email, args=job,
                         name=f"cam-email-{run.id}", daemon=True).start()


def _send_completion_email(created_by: str, run_id: str, kind: str,
                           title: str, body: str, cam_id: str | None = None) -> None:
    try:
        contact = resolver.fetch_user_contact(created_by) or {}
        to = (contact.get("email") or "").strip()
        if not to:
            return
        name = contact.get("display_name") or created_by
        # The button says "Open the memo", so it opens the memo. A run with no
        # CAM — a failed hand-off — goes to the run, which is where the recovery
        # is, and the body for that case says so.
        base = settings.app_base_url.rstrip("/")
        link = f"{base}/cams/{cam_id}" if cam_id else f"{base}/runs/{run_id}"
        text = (f"Hello {name},\n\n{body}\n\nOpen it here: {link}\n\n"
                "— CAM Studio (automated notification)")
        mail.send_email(settings, to, f"CAM Studio · {title}", text,
                        _completion_email_html(name, kind, title, body, link,
                                               "Open the memo" if cam_id
                                               else "Open the run"))
    except Exception:  # pragma: no cover - email is best-effort
        log.exception("completion email failed for run %s", run_id)


def _completion_email_html(name: str, kind: str, title: str, body: str, link: str,
                           cta: str = "Open the memo") -> str:
    """A small, self-contained (inline-styled) HTML email body."""
    from html import escape
    accent = {"run_failed": "#c0392b", "run_partial": "#b7791f"}.get(kind, "#2f855a")
    cta = escape(cta)
    return (
        '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:520px;margin:auto;'
        'color:#1b1740">'
        f'<div style="border-left:4px solid {accent};padding:4px 14px;margin-bottom:16px">'
        f'<h2 style="margin:0 0 4px;font-size:18px">{escape(title)}</h2></div>'
        f'<p style="font-size:14px;line-height:1.55">Hello {escape(name)},</p>'
        f'<p style="font-size:14px;line-height:1.55">{escape(body)}</p>'
        f'<p style="margin:22px 0"><a href="{escape(link)}" '
        'style="background:#5a48e0;color:#fff;text-decoration:none;padding:10px 18px;'
        f'border-radius:8px;font-size:14px;font-weight:600">{cta}</a></p>'
        '<p style="font-size:12px;color:#7a7597">CAM Studio · automated notification. '
        'If the button does not work, paste this link into your browser:<br>'
        f'<span style="color:#5a48e0">{escape(link)}</span></p></div>'
    )


@contextmanager
def _finalize_failure_recorded(run_id: str):
    """Records an exception raised while a run is settled as
    `run.finalize_failed` (ADR-0045), then lets it go on exactly as before.
    Such an exception leaves the run running with every job finished, and no
    sweep enters it again, so without this the trail said nothing at all."""
    try:
        yield
    except Exception as exc:
        case_unread = False
        try:
            with SessionLocal() as db:
                case_id = db.scalar(select(Run.case_id).where(Run.id == run_id))
        except Exception:  # the database may be why settling failed
            case_id, case_unread = None, True
        # Marked only when that read raised: this is the one event the run's
        # audit check lets carry no case, and only so marked (ADR-0045).
        audit.emit(settings, action="run.finalize_failed", entity_type="run",
                   entity_id=run_id, case_id=case_id, run_id=run_id,
                   detail={**failure_fields(exc, cause="exception"),
                           **({"case_unread": True} if case_unread else {})})
        raise


def _maybe_finalize(run_id: str) -> None:
    """When every initial section is terminal, settle the run status and hand
    the CAM (with its gap trailer) to the output service exactly once."""
    # entered before the lock, so a failure is recorded once the lock is free
    with _finalize_failure_recorded(run_id), _finalize_lock:
        with SessionLocal() as db:
            run = db.get(Run, run_id)
            sections = list(db.scalars(select(SectionJob).where(
                SectionJob.run_id == run_id, SectionJob.kind.in_(CONTENT_KINDS))).all())
            if any(s.status in ("queued", "running") for s in sections):
                return
            complete = [s for s in sections if s.status == "complete"]
            failed = [s for s in sections if s.status == "failed"]
            if run.status not in ("queued", "running"):
                # A settled run is normally finished with. The exception is one
                # whose CAM hand-off failed: every section was drafted and paid
                # for, the memo was never delivered, and re-entering here is the
                # only way to deliver it. A run with nothing to deliver stays
                # put — and a CANCELLED run is never delivered, because not
                # producing the memo is the whole point of cancelling it. A job
                # already running when the cancel landed reaches here when it
                # finishes, which is exactly the case this excludes.
                if run.cam_id or not complete or run.status == "cancelled":
                    return
            new_status = "failed" if not complete else ("partial" if failed else "complete")

            # Memo-level consistency phase (consistency_scope=post_generation):
            # once every section is drafted, run one cross-section reconcile pass
            # (which re-drafts only the sections it flags) BEFORE handing off the
            # CAM. Gated so it runs once; a failed reconcile still finalises.
            settings_snap = run.resolution.get("settings") or {}
            wants_reconcile = (
                settings_snap.get("consistency_scope", "post_generation") == "post_generation"
                and settings_snap.get("agents_consistency_enabled", True))
            if wants_reconcile and not run.cam_id and len(complete) >= 2:
                recon = db.scalar(select(SectionJob).where(
                    SectionJob.run_id == run_id, SectionJob.kind == "reconcile"))
                if recon is None:
                    db.add(SectionJob(run_id=run_id, section_code="_reconcile",
                                      name="Cross-section consistency", order_no=9998,
                                      kind="reconcile", status="queued"))
                    db.commit()
                    return  # defer CAM handoff until the reconcile phase completes
                if recon.status in ("queued", "running"):
                    return  # reconcile in flight — wait for it
                # reconcile terminal: re-read sections (revisions updated content)
                sections = list(db.scalars(select(SectionJob).where(
                    SectionJob.run_id == run_id, SectionJob.kind.in_(CONTENT_KINDS))).all())
                complete = [s for s in sections if s.status == "complete"]
                failed = [s for s in sections if s.status == "failed"]
                new_status = "failed" if not complete else ("partial" if failed else "complete")

            # FR-D09: policy/RAC deviation pass — runs once, after the sections
            # (and any reconcile) have settled, so it assesses the final drafts.
            # Its output becomes the memo's deviations section.
            deviation_job = db.scalar(select(SectionJob).where(
                SectionJob.run_id == run_id, SectionJob.kind == "deviation"))
            # Only when the transaction actually HAS a checklist (or resolving it
            # failed, which must be disclosed). With no policy/RAC masters
            # configured the memo is unchanged — no empty section is added.
            has_checklist = bool(run.resolution.get("checklist"))
            checklist_unavailable = bool(run.resolution.get("checklist_unavailable"))
            wants_deviation = (complete and not run.cam_id
                               and settings_snap.get("agents_deviation_enabled", True)
                               and (has_checklist or checklist_unavailable))
            if wants_deviation:
                if deviation_job is None:
                    db.add(SectionJob(run_id=run_id, section_code=DEVIATION_SECTION_CODE,
                                      name="Policy & RAC Deviations", order_no=9997,
                                      kind="deviation", status="queued"))
                    db.commit()
                    return  # defer CAM handoff until the deviation pass completes
                if deviation_job.status in ("queued", "running"):
                    return  # deviation pass in flight — wait for it
            deviation_content = deviation_job.content if deviation_job else None

            if not complete or run.cam_id:
                # no CAM handoff to sequence — commit the terminal status now
                run.status = new_status
                run.finished_at = run.finished_at or utcnow()
                if new_status == "failed" and run.model_identity in ("", "pending"):
                    # a wholly-failed run produced no model output to attribute
                    run.model_identity = "unavailable"
                db.commit()

        if not complete:
            audit.emit(settings, action="run.completed", entity_type="run", entity_id=run.id,
                       case_id=run.case_id, run_id=run.id,
                       detail={"status": "failed", "master_versions":
                               shown_master_versions(run.master_versions, sections)})
            resolver.update_case_status(run.case_id, "open")
            _notify_run(run, "failed", None)
            return

        if run.cam_id:
            # late settle after a retry — the CAM was already delivered; only
            # the run status needed updating (partial -> complete, etc.). The
            # run's end is written again, so the trail's last word on the run
            # is its status now (ADR-0045). The creator was told when the memo
            # arrived, so nobody is notified again.
            audit.emit(settings, action="run.completed", entity_type="run", entity_id=run.id,
                       case_id=run.case_id, run_id=run.id, cam_id=run.cam_id,
                       detail={"status": run.status, "resettled": True,
                               "cam_id": run.cam_id})
            return

        cam_sections = _merge_subject_blocks(complete)
        # the system-generated trailers sit in their own part so they do not fall
        # under the last configured part's heading (template-configurable label)
        gen_part = ((run.resolution or {}).get("template") or {}).get(
            "generated_sections_part") or ""
        if deviation_content:
            cam_sections.append({"section_code": DEVIATION_SECTION_CODE,
                                 "name": "Policy & RAC Deviations", "order": 9997,
                                 "part": gen_part, "content": deviation_content,
                                 "fixed_format": True, "generated": True})
        cam_sections.append({"section_code": "_gaps", "name": "Data Gaps & Disclosures",
                             "order": 9998, "part": gen_part,
                             "content": build_gap_trailer(run, sections),
                             "fixed_format": True, "generated": True})
        # LAST. The appendix is a reference a reviewer turns to while reading the
        # rest, not a disclosure to be met first — and the gap trailer must stay
        # adjacent to the memo it qualifies (ADR-0038).
        cam_sections.append({"section_code": "_sources", "name": "Sources",
                             "order": 9999, "part": gen_part,
                             "content": build_sources_trailer(run, sections),
                             "fixed_format": True, "generated": True})
        # Deliver the CAM BEFORE the run turns terminal: a poller that sees a
        # terminal run status must be able to rely on cam_id being present.
        cam_id = None
        try:
            cam = resolver.create_cam({
                "case_id": run.case_id, "run_id": run.id,
                "title": f"CAM — {run.borrower_name}",
                "template_key": run.template_key, "created_by": run.created_by,
                # what wrote it, so an export can name its model without asking
                # this service — a memo is read and signed long after the run
                "model_identity": run.model_identity or "",
                # the template version the run resolved, printed on every export
                # (CPS Theme A6)
                # (read defensively: a run whose versions are not a mapping still
                # hands its memo over, with the version unrecorded)
                **({"template_version": run.master_versions["template"]}
                   if isinstance(run.master_versions, dict)
                   and isinstance(run.master_versions.get("template"), int) else {}),
                # the deal's own facts, so the assistant that later edits this memo
                # resolves the bank's standing rules against what drafted it
                "placeholders": run_placeholders(run, run.resolution or {}),
                "sections": cam_sections,
                # the block the memo was drafted with, so its chat sends the same
                # one (ADR-0048); absent when there was none
                **_knowledge_fields(run),
            })
            cam_id = cam["id"]
        except Exception:
            log.exception("CAM handoff to output service failed for run %s", run_id)
            # Never report a memo the analyst cannot open. The sections survive,
            # so POST /runs/{id}/retry re-enters this function and delivers them.
            new_status = "failed"
        settled_at = utcnow()
        with SessionLocal() as db:
            fresh = db.get(Run, run_id)
            fresh.status = new_status
            # `fresh` is the session-bound row: anything set on the detached
            # `run` below is for the audit payload only and is never persisted
            fresh.finished_at = fresh.finished_at or settled_at
            if cam_id:
                fresh.cam_id = cam_id
            db.commit()
        run.status = new_status
        run.finished_at = run.finished_at or settled_at
        run.cam_id = cam_id
        if cam_id:
            resolver.update_case_status(run.case_id, "drafted")

        audit.emit(settings, action="run.completed", entity_type="run", entity_id=run.id,
                   case_id=run.case_id, run_id=run.id, cam_id=run.cam_id,
                   detail={"status": run.status,
                           # the guides named only when a section was sent them
                           # (VF-01), as the run record names them
                           "master_versions": shown_master_versions(run.master_versions,
                                                                    sections),
                           "model_identity": run.model_identity,
                           "applied_preferences": run.applied_preferences,
                           "gaps": run.gaps,
                           "input_documents": _merge_by_code(sections, lambda s: s.input_docs),
                           "untraceable": _merge_by_code(
                               [s for s in sections if s.untraceable],
                               lambda s: s.untraceable),
                           "agent_checks": {s.section_code: {k: v.get("passed")
                                                             for k, v in (s.checks or {}).items()}
                                            for s in sections if s.checks},
                           **({} if cam_id else {"handoff_failed": True})})
        # notify the run's creator that their memo is ready (in-app)
        _notify_run(run, run.status, cam_id,
                    reason=None if cam_id else "handoff")


def process_next() -> bool:
    job_id = _claim_next()
    # a live lever read under the claim lock is recorded now it is released
    _record_live_clamps()
    if not job_id:
        return False
    # the lease is renewed for as long as the job runs, whatever its kind and
    # whether the asyncio pool or a synchronous drain() is running it
    with _lease_heartbeat(job_id):
        process_job(job_id)
    return True


def drain(max_jobs: int = 200) -> int:
    """Synchronous queue drain — used by tests and available for CLI ops.

    An empty claim is not the end of the queue: a run whose dependency graph
    cannot be satisfied has queued jobs and nothing claimable, and returning here
    would leave it "running" forever with no error. So an empty claim asks the
    blocked-run detector — with grace 0, because a synchronous drain has no
    concurrent claimer that could be mid-flight — and only stops when that finds
    nothing either. Failing a blocked job releases anything waiting on it (a
    failed dependency is terminal), so the loop resumes rather than returning.
    """
    n = 0
    while n < max_jobs:
        if process_next():
            n += 1
            continue
        try:
            if not fail_blocked_runs(0):
                break
        except Exception:  # pragma: no cover - defensive
            log.exception("blocked-run sweep failed during drain")
            break
    return n


async def worker_loop(stop: asyncio.Event, worker_no: int) -> None:
    log.info("generation worker %d started", worker_no)
    while not stop.is_set():
        try:
            if worker_no == 0:
                await asyncio.to_thread(_maybe_reap)
            # runtime concurrency gate: workers indexed at/above the live active
            # concurrency idle this tick, so the admin setting scales the pool up
            # and down without a restart. Worker 0 is always active (active >= 1).
            if worker_no >= await asyncio.to_thread(_active_concurrency):
                worked = False
            else:
                worked = await asyncio.to_thread(process_next)
        except Exception:
            log.exception("worker %d crashed on a job; continuing", worker_no)
            worked = False
        if not worked:
            try:
                await asyncio.wait_for(stop.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass
    log.info("generation worker %d stopped", worker_no)
