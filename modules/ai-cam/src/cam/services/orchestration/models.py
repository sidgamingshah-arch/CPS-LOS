from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cam.common.citations import citation_summary
from cam.common.db import Base, iso, new_id, utcnow


def _token_method(sections: list["SectionJob"]) -> str:
    """Where a run's token figures came from, across every agent call it made."""
    methods = {step.get("token_method") or "unknown"
               for job in sections for step in (job.agent_trace or [])
               if step.get("tokens_in") or step.get("tokens_out")}
    if not methods:
        return "none"
    if methods == {"provider"}:
        return "provider"
    if "provider" not in methods:
        return "estimated"
    return "mixed"


# Trace steps that call no model, so they are not agent calls: the step that
# records which knowledge-base block the calls after it sent (ADR-0048), and the
# portfolio peer comparison the platform writes itself (ADR-0050; its commentary
# call, `peers:commentary`, is one and is counted).
_NOT_AGENT_CALLS = frozenset({"knowledge", "peers"})


def _agent_calls(sections: list["SectionJob"]) -> int:
    return sum(1 for job in sections for step in (job.agent_trace or [])
               if step.get("agent") not in _NOT_AGENT_CALLS)


def knowledge_sent(frozen: dict | None, sections) -> dict | None:
    """The run's knowledge-base record as its sections bear it out (ADR-0048).

    The run froze a block when it was created; whether any model call sent it
    is what each section's trace records, in its `knowledge` step, which the
    worker writes only when the calls below it carry the block. So a record
    frozen as `used` claims the guides only once a section's trace holds that
    step, and names only the guides those steps name. Before then, or when
    none ever did (the block was switched off before any section ran, or no
    section was drafted), it is `not_sent` and names no guide (VF-01). Every
    other record (empty, unavailable, off, or none at all on a run from
    before the knowledge base) claims nothing and is returned as it is.

    A step written before the steps named their guides sent the frozen block,
    whose guides it is then taken to name."""
    if not isinstance(frozen, dict) or frozen.get("status") != "used":
        return frozen
    steps = [step for job in sections or []
             for step in (getattr(job, "agent_trace", None) or [])
             if isinstance(step, dict) and step.get("agent") == "knowledge"]
    if not steps:
        return {**frozen, "status": "not_sent", "guides": []}
    guides: list[dict] = []
    seen: set = set()
    for step in steps:
        named = step.get("guides")
        for guide in (frozen.get("guides") or []) if named is None else named:
            if not isinstance(guide, dict):
                continue
            key = (guide.get("guide_id"), guide.get("version_no"))
            if key not in seen:
                seen.add(key)
                guides.append({"guide_id": guide.get("guide_id"), "name": guide.get("name"),
                               "version_no": guide.get("version_no")})
    return {**frozen, "status": "used", "guides": guides}


def shown_master_versions(versions: dict | None, sections) -> dict | None:
    """The run's master versions as a reader is shown them: as frozen, with
    the knowledge-base record as its sections bear it out."""
    if not isinstance(versions, dict) or "knowledge" not in versions:
        return versions
    return {**versions, "knowledge": knowledge_sent(versions["knowledge"], sections)}


def _cache_usage(sections: list["SectionJob"]) -> dict:
    """Prompt-cache figures across every model call the run made (A6): the
    input tokens served from a provider's cache, those written to it, and the
    share of all input tokens served from it. A provider that reports nothing
    counts as no cache."""
    read = write = 0
    for job in sections:
        for step in job.agent_trace or []:
            if not isinstance(step, dict):
                continue
            call = step.get("call") if isinstance(step.get("call"), dict) else {}
            read += _count(step.get("cache_read_tokens", call.get("cache_read_input_tokens")))
            write += _count(step.get("cache_write_tokens",
                                     call.get("cache_creation_input_tokens")))
    total = sum(j.tokens_in or 0 for j in sections)
    return {"cache_read_tokens": read, "cache_write_tokens": write,
            "cache_share": round(read / total, 4) if total and read else 0.0}


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _reading_usage(sections: list["SectionJob"]) -> dict:
    """The reading pass's model calls against what it read (VA-11): the parts
    read, the calls made, and how many of those were not a group's first call
    on a part or on a piece split off it (a section's further facts, a retry).
    A part reused from an earlier run makes no call. Empty for a run with no
    reading, so its usage keeps exactly the keys it had."""
    jobs = [j for j in sections if j.kind == "reading"]
    if not jobs:
        return {}
    calls = [t for j in jobs for t in j.agent_trace or []
             if isinstance(t, dict) and t.get("agent") == "reading"]
    return {"reading_parts": len(jobs), "reading_calls": len(calls),
            "reading_follow_up_calls": sum(1 for t in calls if t.get("task") != "first")}


_EN_DASH = "–"


def _pages_label(pages: list) -> str:
    nums = [p for p in pages or [] if isinstance(p, int)]
    if not nums:
        return ""
    lo, hi = min(nums), max(nums)
    return f"p. {lo}" if lo == hi else f"pp. {lo}{_EN_DASH}{hi}"


def _readings(sections: list["SectionJob"]) -> list[dict]:
    """The run's reading jobs (D-19), by document then part: what each part is,
    how far it got and what it could not read, with the server's words. Ids,
    pages, counts and reasons only."""
    from cam.common.grounding import reason_words
    out = []
    for job in sections:
        if job.kind != "reading":
            continue
        g = job.grounding or {}
        gaps = []
        for gap in g.get("gaps") or []:
            if not isinstance(gap, dict):
                continue
            gaps.append({"pages": gap.get("pages") or "", "reason": gap.get("reason") or "",
                         "words": reason_words(gap.get("reason") or "",
                                               upstream=gap.get("upstream"),
                                               split=gap.get("split"),
                                               knowledge_chars=gap.get("knowledge_chars"),
                                               guides=gap.get("guides"))})
        out.append({"job_id": job.id, "doc_id": g.get("doc_id"),
                    "name": job.name or "", "part": g.get("part"), "parts": g.get("parts"),
                    "pages": _pages_label(g.get("pages") or []), "status": job.status,
                    "facts": len(job.facts or []), "calls": int(g.get("calls") or 0),
                    "offline": bool(g.get("offline")),
                    **({"reused_from": g["reused_from"]} if g.get("reused_from") else {}),
                    "gaps": gaps})
    return sorted(out, key=lambda r: (str(r["doc_id"] or ""), int(r["part"] or 0),
                                      r["job_id"] or ""))


def _ms_between(start: datetime | None, end: datetime | None) -> int | None:
    """Milliseconds between two instants, or None when either is unknown.

    SQLite hands back naive datetimes while ``utcnow()`` is tz-aware, so one side
    of a subtraction can be naive and the other aware. Both are UTC either way,
    so the tzinfo is dropped rather than guessed at.
    """
    if start is None or end is None:
        return None
    a = start.replace(tzinfo=None)
    b = end.replace(tzinfo=None)
    return max(0, int((b - a).total_seconds() * 1000))


def _job_list(sections: list["SectionJob"]) -> list[dict]:
    """Every job of a run, one entry each, whatever its kind or status: the
    reconcile phase, a draft its regeneration replaced, a skipped section. An
    entry says which job it is, of which section and party, and how far it got,
    and nothing the job drafted, found or failed with. In one order, however
    the jobs were read: the section's place in the memo, the party, the initial
    draft before anything that followed it, when the job last changed, and its
    id where nothing else tells two apart."""
    ordered = sorted(sections, key=lambda j: (j.order_no, j.subject_name or "",
                                              0 if j.kind == "initial" else 1,
                                              j.updated_at, j.id or ""))
    return [{"id": j.id, "section_code": j.section_code, "name": j.name, "kind": j.kind,
             "status": j.status, "subject_name": j.subject_name or ""} for j in ordered]


class Run(Base):
    """One generation run (FR-D01). Immutable snapshot of everything that went
    in — template/prompt/KPI/doctype versions, preferences, gaps — so the audit
    trail can reconstruct exactly what produced the draft (FR-F01/FR-A07)."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    template_key: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    # queued | running | complete | partial | failed | cancelled
    #
    # `cancelled` is terminal with NO CAM hand-off, which is what distinguishes
    # it from `failed`: nothing went wrong, an analyst stopped it. Before it
    # existed a run could not be stopped at all — the wrong template meant
    # paying for every section and landing a second CAM on the case.
    cam_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    # Observability (FR-D13). created_at is when the run was ACCEPTED; a queued
    # run waits for a concurrency slot, so queue wait and generation time are
    # different numbers and a slow memo needs them told apart.
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    correlation_id: Mapped[str] = mapped_column(String(64), default="")
    borrower_name: Mapped[str] = mapped_column(String(256), default="")
    # The two portfolio dimensions, denormalised from the case onto the run.
    #
    # Both are already inside `resolution`, but that blob holds the whole resolved
    # bundle — 26 section prompts and their variants — so grouping a few hundred
    # runs by segment would mean loading megabytes of prompt text to read two
    # strings. Copied here at creation, and snapshotted like everything else on a
    # run: if the case is later re-segmented, what this memo was drafted under
    # does not change.
    segment: Mapped[str] = mapped_column(String(32), default="")
    industry_code: Mapped[str] = mapped_column(String(64), default="")
    applied_preferences: Mapped[dict] = mapped_column(JSON, default=dict)
    master_versions: Mapped[dict] = mapped_column(JSON, default=dict)
    resolution: Mapped[dict] = mapped_column(JSON, default=dict)  # full resolved bundle snapshot
    model_identity: Mapped[str] = mapped_column(String(128), default="pending")
    gaps: Mapped[list] = mapped_column(JSON, default=list)  # [{doctype_code, reason}]
    # presentation basis captured at generation: the currency the memo is stated
    # in, and {source_currency: rate} where rate is presentation units per 1 unit
    presentation_currency: Mapped[str] = mapped_column(String(16), default="")
    exchange_rates: Mapped[dict] = mapped_column(JSON, default=dict)
    proceed_with_gaps: Mapped[bool] = mapped_column(Boolean, default=False)
    # Which events this run writes for its audit check to rely on (ADR-0045),
    # set when the run is created and written into `run.started` too. A column,
    # not only the event: if `run.started` were the only marker, a lost
    # `run.started` would read as a run from before the check existed. NULL is
    # such a run, which the check reports it cannot assess. Not in to_dict.
    audit_contract: Mapped[int | None] = mapped_column(Integer, nullable=True)

    def to_dict(self, sections: list["SectionJob"]) -> dict:
        # One entry per section: a regeneration (FR-D06) supersedes the original
        # job for the same section_code, so collapse to the latest job per code
        # (by updated_at; regeneration wins ties) — otherwise the run would show
        # duplicate rows and a poller could match the stale original. The
        # internal reconcile phase (kind="reconcile") is not a memo section, and
        # neither is a reading of a long document (kind="reading", D-19): those
        # are listed under `readings`.
        memo = [s for s in sections if s.kind not in ("reconcile", "reading")]
        # A per-entity section (FR-D12) has one job per party sharing the code, so
        # the collapse key includes the subject; the run view then re-groups them
        # into ONE row per section, whose status is the least-advanced of its
        # subjects — a section is not complete while any of its parties is pending.
        latest: dict[tuple[str, str], "SectionJob"] = {}
        for s in sorted(memo, key=lambda x: (x.updated_at, 0 if x.kind == "initial" else 1)):
            latest[(s.section_code, s.subject_id or "")] = s
        by_code: dict[str, list["SectionJob"]] = {}
        for job in latest.values():
            by_code.setdefault(job.section_code, []).append(job)
        rows = []
        for code, jobs in by_code.items():
            jobs.sort(key=lambda x: x.updated_at)
            row = jobs[-1].to_dict()
            subjects = [j.subject_name for j in jobs if j.subject_name]
            # The row shows ONE prompt, but the section may have been drafted
            # under several industries — one per party in a different sector. Name
            # the others, or a reader takes the row's prompt for the whole section.
            others = sorted({j.subject_industry for j in jobs
                             if j.subject_industry
                             and j.subject_industry != (jobs[-1].subject_industry or "")})
            if others:
                row["subject_industries"] = others
            if len(jobs) > 1:
                row["status"] = _aggregate_status([j.status for j in jobs])
                row["subjects"] = subjects
            elif subjects:
                row["subjects"] = subjects
            # ADR-0054: per-entity blocks merge their own model records — the
            # section counts as drafted offline only when every block was
            cps_recs = [(j.grounding or {}).get("cps") for j in jobs
                        if (j.grounding or {}).get("cps")]
            if cps_recs:
                row["cps"] = {"drafted_offline": all(bool(c.get("drafted_offline"))
                                                     for c in cps_recs)}
            rows.append(row)
        # Run-level cost and elapsed (FR-D13). Summed over EVERY job including the
        # reconcile phase and each party's block, not over the collapsed rows: the
        # question "what did this memo cost" is about work done, and a per-entity
        # section did that work once per party. Derived rather than stored, so it
        # cannot disagree with the sections it is a total of.
        usage = {
            "tokens_in": sum(j.tokens_in or 0 for j in sections),
            "tokens_out": sum(j.tokens_out or 0 for j in sections),
            "agent_calls": _agent_calls(sections),
            "section_jobs": len(sections),
            # summed job time; with several jobs running at once this exceeds the
            # wall clock, which is the point — one measures cost, the other waiting
            "section_ms": sum(j.duration_ms or 0 for j in sections),
            # 'provider' only when EVERY call was counted by the model API;
            # 'estimated' when none was, 'mixed' when some were. A run whose
            # figures are estimates must not read like one that was measured.
            "token_method": _token_method(sections),
            # what the providers' prompt caches served and stored (A6), and the
            # share of the run's input tokens served from a cache
            **_cache_usage(sections),
            # the reading pass's calls, beside the parts it read
            **_reading_usage(sections),
        }
        queued_ms = _ms_between(self.created_at, self.started_at)
        # a run still generating reports elapsed-so-far, which is what a watcher
        # wants; a finished one reports the settled figure
        elapsed_ms = _ms_between(self.started_at, self.finished_at or utcnow())
        readings = _readings(sections)
        return {
            "id": self.id, "case_id": self.case_id, "template_key": self.template_key,
            "status": self.status, "cam_id": self.cam_id, "created_by": self.created_by,
            "created_at": iso(self.created_at), "correlation_id": self.correlation_id,
            "applied_preferences": self.applied_preferences,
            # the guides named only once a section was sent them (VF-01); the
            # column keeps what the run froze
            "master_versions": shown_master_versions(self.master_versions, sections),
            "model_identity": self.model_identity,
            "gaps": self.gaps,
            "presentation_currency": self.presentation_currency or "",
            "exchange_rates": dict(self.exchange_rates or {}),
            "started_at": iso(self.started_at) if self.started_at else None,
            "finished_at": iso(self.finished_at) if self.finished_at else None,
            "queued_ms": queued_ms, "elapsed_ms": elapsed_ms,
            "usage": usage,
            "sections": sorted(rows, key=lambda r: r["order"]),
            # Every job by id, which the rows collapse away: the run's audit
            # check names each item by its job's id, and this is how a reader
            # names that job as the run page does (ADR-0045).
            "jobs": _job_list(sections),
            # the parts of long documents read before drafting (D-19); a run
            # that read none keeps the keys it had
            **({"readings": readings} if readings else {}),
            # ADR-0054: the acknowledgement of CPS's structured input, only on a
            # run that was given one
            **({"cps_input": _cps_ack((self.resolution or {})["cps_input"])}
               if (self.resolution or {}).get("cps_input") else {}),
        }


def _cps_ack(cps: dict) -> dict:
    """The CPS structured-input acknowledgement echoed on a run (ADR-0054)."""
    return {"source": cps.get("source"), "reference": cps.get("reference"),
            "package_sha256": cps.get("package_sha256"),
            "text_sha256": cps.get("text_sha256"), "chars": cps.get("chars"),
            "skipped": sorted((cps.get("skip") or {}).keys())}


# order matters: the least-advanced status of a section's subjects is the one the
# run reports, so a section is never "complete" while a party is still pending
_STATUS_RANK = {"queued": 0, "running": 1, "failed": 2, "skipped": 3, "complete": 4}


def _aggregate_status(statuses: list[str]) -> str:
    return min(statuses, key=lambda s: _STATUS_RANK.get(s, 0)) if statuses else "queued"


class SectionJob(Base):
    """Queue row + immutable generated draft for one section (FR-D02/D03)."""

    __tablename__ = "section_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(String(36), index=True)
    section_code: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(160), default="")
    order_no: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(16), default="initial")
    # initial      a drafted section
    # policy       the format's Policy Exception table, RENDERED from the policy
    #              assessment rather than drafted (ADR-0011). Counts as a section of
    #              the memo — see worker.CONTENT_KINDS
    # regeneration a re-draft of one section, on a run that already handed off
    # reconcile    memo-level cross-section consistency phase
    # deviation    the Policy & RAC Deviations annexure
    # reading      one part of a long document, read for every section that uses
    #              it before they are drafted (D-19). Section code `_reading`,
    #              claimed first (order_no -1); never a section of the memo, and
    #              it never settles a run. Its `prompt_key` is `reading:<key>`,
    #              the key under which a later run may reuse what it read
    # Two of these were missing from this comment while both were in live use, which
    # is how a query filtering on `initial` looked exhaustive and was not.
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    # queued | running | complete | failed | skipped
    skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # section interlinking (FR-D08): section_codes whose output feeds this section
    # and which must be terminal before it is claimed
    depends_on: Mapped[list] = mapped_column(JSON, default=list)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # When the worker holding the claim last renewed its lease (ADR-0044). The
    # reaper measures the lease from this, or from claimed_at before the first
    # beat; a claim resets it. Not claimed_at itself, which a duration runs
    # from, and not updated_at, which decides the run view. Not in to_dict.
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # set once, when the job reaches a terminal status. updated_at cannot serve:
    # any later write (a CAM push, a status settle) moves it, so a duration
    # derived from it drifts upwards after the work is over.
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    prompt_version: Mapped[int] = mapped_column(Integer, default=0)
    # WHICH prompt master wrote this block: the section's base prompt, or the
    # industry/product variant that matched the transaction. Kept beside the
    # version because the version alone is ambiguous once a section can be served
    # by more than one prompt — the auditor's question is "why does the steel
    # block read differently", and the answer is a key, not a number.
    prompt_key: Mapped[str] = mapped_column(String(80), default="")
    fixed_format: Mapped[bool] = mapped_column(Boolean, default=False)
    # structural grouping label carried from the template (e.g. "PART I: ...");
    # rendered as a part heading by the exporters, never sent to the model
    part: Mapped[str] = mapped_column(String(256), default="")
    # WHO this job writes about (FR-D12). A section configured for per-entity
    # commentary produces one job per party, each grounded only on that party's
    # documents; the blocks are merged under the single section heading at CAM
    # assembly, so the memo's structure is unchanged. Blank subject = the section
    # covers its parties together, or is about the transaction.
    subject_id: Mapped[str] = mapped_column(String(36), default="")
    subject_name: Mapped[str] = mapped_column(String(256), default="")
    subject_kind: Mapped[str] = mapped_column(String(16), default="")
    # WHAT the subject does, where it differs from what the transaction does — a
    # bank guarantor on a steel facility is assessed as a bank. Blank means the
    # party stated no industry and the transaction's stands in.
    subject_industry: Mapped[str] = mapped_column(String(64), default="")
    length_guidance: Mapped[str] = mapped_column(String(256), default="")
    input_docs: Mapped[list] = mapped_column(JSON, default=list)  # [{doc_id, doctype_code, label}]
    # This section's mapped documents were all EMPTY — every one of them read as
    # an empty string, so the block was written from the prompt and nothing else.
    # Recorded per section because a run-level gap cannot say which block it is
    # about, and a committee reading one section needs to know.
    grounding_empty: Mapped[bool] = mapped_column(Boolean, default=False)
    # WHICH DOCUMENTS this block was drafted from and WHERE IN THEM — one entry
    # per document mapped to it, each saying how it was read (D-19): `whole`,
    # `parts` (read in full in parts, then sent as its facts and the passages
    # most relevant to the section), `passages` (not read in full) or `none`
    # (nothing could be read), with a rendered `locator`: "whole document" for
    # a document sent whole, the pages of the passages sent where the page map
    # pins them, passage numbers for a document without pages. Pages not read
    # are named with their reason. The locator is stored as RENDERED TEXT so
    # the memo's sources trailer and the workspace cannot word the same
    # evidence differently. External (connector) material is in here too,
    # flagged `external`: it feeds prose and can never be what a figure rests
    # on (ADR-0026), and a reader has to be able to see which. `input_docs` is
    # what was MAPPED to the section; this is what the draft actually rests on.
    sources: Mapped[list] = mapped_column(JSON, default=list)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    facts: Mapped[list] = mapped_column(JSON, default=list)        # extraction-agent output
    checks: Mapped[dict] = mapped_column(JSON, default=dict)       # materiality/consistency verdicts
    agent_trace: Mapped[list] = mapped_column(JSON, default=list)  # per-agent execution record
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    untraceable: Mapped[list] = mapped_column(JSON, default=list)
    # Figure-level evidence: one entry per distinct figure in the drafted content,
    # keyed by the figure rather than by position so an analyst's edit cannot
    # misalign it. A figure the analyst types by hand simply has no entry, which is
    # the truth about it. See cam.common.citations.
    citations: Mapped[list] = mapped_column(JSON, default=list)
    # The section's STRUCTURAL CONTRACT as it stood when this block was drafted
    # (ADR-0018's `checks` block, resolved from the prompt master that wrote it).
    # Pinned rather than looked up, for the reason every other resolution on a run
    # is pinned: the master moves on, and a revision accepted in June has to be
    # measured against the contract the memo was written under in March — not
    # against a contract nobody applied to it. Empty for a section with no
    # contract, and for jobs written before this existed.
    structure_contract: Mapped[dict] = mapped_column(JSON, default=dict)
    # Long documents (D-19). On a reading job: which part of which document it
    # reads, for which sections, what it read and what it could not, with why,
    # and its page scores; never the part's text. On a section: the readings it
    # waits for (`waits_for`, `waits`), its budget after a too-long prompt
    # (`budget_chars`, `halvings`), the case's unreadable files for its
    # doctypes (`unreadable`), and the re-reads it asked for (`rereads`).
    grounding: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    @property
    def duration_ms(self) -> int | None:
        """Wall-clock the job spent generating, or None while it is still running.

        A skipped job never ran, so it has no duration rather than a zero — zero
        would read as instantaneous work in an average.
        """
        return _ms_between(self.claimed_at, self.finished_at)

    def to_dict(self) -> dict:
        return {
            "section_code": self.section_code, "name": self.name, "order": self.order_no,
            "kind": self.kind, "status": self.status, "skip_reason": self.skip_reason,
            "depends_on": self.depends_on or [],
            "attempts": self.attempts, "error": self.error,
            "prompt_version": self.prompt_version, "fixed_format": self.fixed_format,
            # falls back to the section code so an older job (written before
            # prompts could be dimensioned) still names its prompt
            "prompt_key": self.prompt_key or self.section_code,
            "part": self.part or "",
            "subject_name": self.subject_name or "",
            "subject_kind": self.subject_kind or "",
            "subject_industry": self.subject_industry or "",
            "claimed_at": iso(self.claimed_at) if self.claimed_at else None,
            "finished_at": iso(self.finished_at) if self.finished_at else None,
            "duration_ms": self.duration_ms,
            "input_documents": self.input_docs, "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out, "untraceable": self.untraceable,
            "facts_count": len(self.facts or []), "checks": self.checks or {},
            # counts only on the run view, which polls every 1.5s while a run is
            # live; the evidence itself is read one section at a time
            "citation_summary": citation_summary(self.citations or []),
            "agent_trace": self.agent_trace or [],
            "updated_at": iso(self.updated_at),
            # ADR-0054: the module's own record of model use, CPS runs only
            **({"cps": dict((self.grounding or {})["cps"])}
               if (self.grounding or {}).get("cps") else {}),
        }


class Notification(Base):
    """A per-user notification (e.g. 'your run finished'). Delivered in-app: the
    run's creator polls their unread notifications and the header shows a count."""

    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(64), index=True)  # recipient (run creator)
    kind: Mapped[str] = mapped_column(String(32), default="run_complete")
    # run_complete | run_partial | run_failed
    title: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    case_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    cam_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    read: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "title": self.title, "body": self.body,
            "run_id": self.run_id, "case_id": self.case_id, "cam_id": self.cam_id,
            "read": self.read, "created_at": iso(self.created_at),
        }
