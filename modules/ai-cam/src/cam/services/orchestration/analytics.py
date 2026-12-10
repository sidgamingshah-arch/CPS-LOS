"""What the runs say when you stand back from them.

A run view answers "what happened to this memo". Nobody could ask the portfolio
question — how many reviews has the bank drafted, in which segments and
industries, how long they take, how often the pack was incomplete, and what the
policy assessment actually found across all of them.

Pure aggregation, deliberately: it takes rows and returns a summary, so it is
tested against fixed inputs rather than against a database. The endpoint's job is
to load as little as possible (never a section's `content`) and hand the rows over.

Two rules the numbers follow, both learned elsewhere in this codebase:

  - **Policy and RAC counts are never pooled.** A credit-policy deviation is a
    control the bank requires and the pack failed; a RAC exception is a
    negotiated parameter the transaction sits outside. Adding them produces a
    number that means neither (ADR-0012).
  - **An estimated token count must not read like a measured one.** A run whose
    figures came from a tokeniser rather than the model API says so, and a mixed
    population says so too.
"""
from __future__ import annotations

from collections.abc import Iterable

# The two halves of the assessment, in the vocabulary each half uses. Mirrors
# worker.POLICY_STATUSES / RAC_STATUSES — imported there rather than re-listed, so
# a new outcome cannot appear in one place and not the other.
from .worker import POLICY_STATUSES, RAC_STATUSES

NOT_STATED = "__not_stated__"

# Which run statuses count as "the memo got drafted". `partial` does: the format
# is 26 sections and a partial run still produces a memo, with the sections that
# failed named in its data-gap trailer. Counting it as a failure would understate
# what the bank has actually produced.
DRAFTED = ("complete", "partial")


def _percentile(values: list[int], pct: float) -> int | None:
    """Nearest-rank percentile. No numpy, and no interpolation: these are
    millisecond timings of a handful of runs, where an interpolated value invents
    a duration no run had."""
    ordered = sorted(v for v in values if v is not None)
    if not ordered:
        return None
    rank = max(0, min(len(ordered) - 1, round((pct / 100) * (len(ordered) - 1))))
    return ordered[rank]


def _token_method(methods: Iterable[str]) -> str:
    """How a POPULATION of runs was counted. Same three-way answer the run view
    gives for one run: a mixed population must not read as a measured one."""
    seen = {m for m in methods if m and m != "none"}
    if not seen:
        return "none"
    if seen == {"provider"}:
        return "provider"
    if "provider" not in seen:
        return "estimated"
    return "mixed"


def _blank_tally() -> dict:
    return {"runs": 0, "memos": 0, "complete": 0, "partial": 0, "failed": 0,
            "running": 0, "blocks_total": 0, "blocks_failed": 0,
            "blocks_skipped": 0, "untraceable_figures": 0,
            "runs_with_missing_documents": 0, "tokens_in": 0, "tokens_out": 0,
            "_draft_ms": [], "_token_methods": [],
            "policy_deviations": 0, "rac_exceptions": 0}


def _add(tally: dict, run: dict) -> None:
    tally["runs"] += 1
    status = run.get("status") or "queued"
    if status in DRAFTED:
        tally["memos"] += 1
    if status in ("complete", "partial", "failed"):
        tally[status] += 1
    elif status in ("queued", "running"):
        tally["running"] += 1
    blocks = run.get("blocks") or {}
    tally["blocks_total"] += blocks.get("total", 0)
    tally["blocks_failed"] += blocks.get("failed", 0)
    tally["blocks_skipped"] += blocks.get("skipped", 0)
    tally["untraceable_figures"] += run.get("untraceable", 0)
    if run.get("gaps"):
        tally["runs_with_missing_documents"] += 1
    tally["tokens_in"] += run.get("tokens_in", 0)
    tally["tokens_out"] += run.get("tokens_out", 0)
    tally["_token_methods"].append(run.get("token_method") or "none")
    # Only a run that FINISHED contributes a draft time. Including a live one
    # would drag the median down by however recently it started.
    if status in DRAFTED and run.get("elapsed_ms") is not None:
        tally["_draft_ms"].append(run["elapsed_ms"])
    counts = run.get("policy_counts") or {}
    tally["policy_deviations"] += (counts.get("policy") or {}).get("deviation", 0)
    tally["rac_exceptions"] += (counts.get("rac") or {}).get("outside", 0)


def _settle(tally: dict) -> dict:
    draft_ms = tally.pop("_draft_ms")
    methods = tally.pop("_token_methods")
    return {**tally,
            "median_draft_ms": _percentile(draft_ms, 50),
            "p90_draft_ms": _percentile(draft_ms, 90),
            "drafts_timed": len(draft_ms),
            "token_method": _token_method(methods)}


def _grouped(runs: list[dict], field: str, labels: dict[str, str]) -> list[dict]:
    """One row per distinct value, busiest first. A run that stated nothing is
    reported as such rather than dropped: a dashboard that quietly excludes rows
    misstates the total its own headline shows."""
    buckets: dict[str, dict] = {}
    for run in runs:
        key = run.get(field) or NOT_STATED
        _add(buckets.setdefault(key, _blank_tally()), run)
    rows = [{"key": key, "label": labels.get(key) or _default_label(key, field),
             **_settle(tally)} for key, tally in buckets.items()]
    return sorted(rows, key=lambda r: (-r["runs"], r["label"]))


def _default_label(key: str, field: str) -> str:
    if key == NOT_STATED:
        return "not stated"
    # a code the master no longer publishes still has to render as something a
    # reader can act on, so it keeps its code rather than becoming "unknown"
    return key


def summarise(runs: list[dict], *, scope: str,
              segment_labels: dict[str, str] | None = None,
              industry_labels: dict[str, str] | None = None) -> dict:
    """The portfolio view of a set of runs.

    `runs` are the lightweight per-run facts assembled by the endpoint — never
    the run's `resolution` and never a section's `content`.
    """
    segment_labels = segment_labels or {}
    industry_labels = industry_labels or {}

    totals = _blank_tally()
    for run in runs:
        _add(totals, run)

    # The segment x industry cross, which is the question that needs both
    # dimensions at once: a segment can look healthy while one industry inside it
    # accounts for every incomplete pack.
    cells: dict[tuple[str, str], dict] = {}
    for run in runs:
        key = (run.get("segment") or NOT_STATED, run.get("industry_code") or NOT_STATED)
        _add(cells.setdefault(key, _blank_tally()), run)

    assessment = {"runs_assessed": 0,
                  "policy": {"items": 0, **{s: 0 for s in POLICY_STATUSES}},
                  "rac": {"items": 0, **{s: 0 for s in RAC_STATUSES}}}
    for run in runs:
        counts = run.get("policy_counts")
        if not counts:
            continue
        assessment["runs_assessed"] += 1
        for half, statuses in (("policy", POLICY_STATUSES), ("rac", RAC_STATUSES)):
            side = counts.get(half) or {}
            assessment[half]["items"] += side.get("items", 0)
            for status in statuses:
                assessment[half][status] += side.get(status, 0)

    return {
        "scope": scope,
        "totals": _settle(totals),
        "by_segment": _grouped(runs, "segment", segment_labels),
        "by_industry": _grouped(runs, "industry_code", industry_labels),
        "matrix": [
            {"segment": seg, "industry": ind,
             "segment_label": segment_labels.get(seg) or _default_label(seg, "segment"),
             "industry_label": industry_labels.get(ind) or _default_label(ind, "industry_code"),
             **_settle(tally)}
            for (seg, ind), tally in sorted(cells.items(), key=lambda kv: -kv[1]["runs"])
        ],
        "assessment": assessment,
    }


def run_facts(run, sections: list[dict]) -> dict:
    """Reduce one run and its section rows to the handful of numbers the summary
    needs.

    `sections` are tuples-as-dicts of only the columns loaded — status, kind,
    tokens, timings, untraceable, checks. Loading `content` here would pull the
    whole memo corpus into memory to count how many sections there were.
    """
    # neither the reconcile phase nor a reading of a long document (D-19) is a
    # block of the memo; their tokens still count below
    memo = [s for s in sections if s.get("kind") not in ("reconcile", "reading")]
    # The assessment stores its per-half tallies spread onto `checks["policy"]`
    # (`**assessed["counts"]`), so they arrive as `policy` and `rac` keys beside
    # the findings — not under a `counts` key. Read live: looking for the wrong
    # one reported every assessed run as unassessed and every deviation as zero.
    policy_counts = None
    for s in sections:
        stored = (s.get("checks") or {}).get("policy") or {}
        if stored.get("policy") or stored.get("rac"):
            policy_counts = {"policy": stored.get("policy") or {},
                             "rac": stored.get("rac") or {}}
            break
    return {
        "run_id": run.id,
        "segment": run.segment or "",
        "industry_code": run.industry_code or "",
        "status": run.status,
        "created_at": run.created_at,
        "has_memo": bool(run.cam_id),
        "elapsed_ms": _ms(run.started_at, run.finished_at),
        "gaps": len(run.gaps or []),
        "tokens_in": sum(s.get("tokens_in") or 0 for s in sections),
        "tokens_out": sum(s.get("tokens_out") or 0 for s in sections),
        "token_method": _population_method(sections),
        # BLOCKS, not sections. A section configured for per-entity commentary
        # produces one job per party, merged under the single section heading at
        # CAM assembly — so a 26-section format yields more than 26 jobs, and
        # calling this "sections" invited a reader to compare it with 26.
        "blocks": {
            "total": len(memo),
            "complete": sum(1 for s in memo if s.get("status") == "complete"),
            "failed": sum(1 for s in memo if s.get("status") == "failed"),
            "skipped": sum(1 for s in memo if s.get("status") == "skipped"),
        },
        "untraceable": sum(len(s.get("untraceable") or []) for s in memo),
        "policy_counts": policy_counts,
    }


def _population_method(sections: list[dict]) -> str:
    return _token_method(
        step.get("token_method") or "unknown"
        for s in sections for step in (s.get("agent_trace") or [])
        if step.get("tokens_in") or step.get("tokens_out"))


def _ms(start, end) -> int | None:
    if start is None or end is None:
        return None
    return max(0, int((end.replace(tzinfo=None) - start.replace(tzinfo=None)).total_seconds() * 1000))
