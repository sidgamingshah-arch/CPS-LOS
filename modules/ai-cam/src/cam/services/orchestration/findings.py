"""What, in this window, somebody should do something about.

The dashboard this replaces reported run counts, token spend and a median draft
time of eighteen seconds under the title "Portfolio dashboard". Those are true
numbers about the machine. No credit officer acts on any of them: generation was
never the bottleneck, and a memo drafted in eighteen seconds that nobody edited
is a worse memo, not a better one. Below the tiles sat the same seven columns
rendered three times — by segment, by industry, and the cross — which is one idea
repeated rather than three insights.

A finding is a different unit. It carries a number AND the rule that produced it,
its threshold, its denominator, who owns it, what to do, and the exact
transactions behind it. That last part is what makes it a dashboard rather than a
report: the reader never has to go and find out which ones.

THREE PANELS, AND THE SECOND TWO ARE NOT DECORATION

  FINDINGS      ranked blocking -> material -> watch. A number with an action.
  CLEARED       rules that RAN and found nothing, each with its denominator. A
                dashboard that shows only problems cannot be distinguished from a
                dashboard whose rules are broken.
  NOT ASSESSED  rules that could not run, with the arithmetic stated — "n=7,
                below this rule's minimum of 20", "the model provider is the
                offline stand-in". NEVER rendered as passed. Silence about a
                control nobody could test is the failure mode this panel exists
                to prevent, and it is the one the old dashboard had: it printed
                "0 deviations" while 86 controls were unassessable.

EVERY RULE DECLARES ITS OWN DEPENDENCIES and degrades on its own. The memo-level
rules need the output service's lifecycle aggregate, which is a cross-service
call and therefore fallible; when it is unavailable those rules move to NOT
ASSESSED rather than vanishing. A dashboard that quietly drops a rule when a
service blinks reads exactly like a clean bill of health.

WHAT THIS MODULE IS NOT: a place for thresholds to hide. Each is a module-level
constant, named, and printed in the finding's own rule line, because a threshold
a reader cannot see is an opinion presented as arithmetic.

AND WHAT A FINDING REQUIRES, which is why one rule was REMOVED from here. Every
finding names an owner and an action, so a measurement that cannot support either
is not a finding however interesting it is. This module used to report that a
narrative section was "rewritten by hand on most memos", attribute it to
Configuration, and say "open the prompt". The signed text differing from the
model's draft has at least four other causes — the section's evidence absent from
the pack, no model configured, a section that is the analyst's own judgement, one
person's house style — so that rule sent a named owner to fix a named thing on
the strength of a cause nobody had established. It now lives on the prompts
workbench as an OBSERVATION, with its explanations deducted per run and no action
attached (ADR-0031). The genuinely actionable part was already here:
`_finalised_on_an_incomplete_pack` reports a memo signed while a required
document was missing, and owns it as Credit.
"""
from __future__ import annotations

# Ranked in this order, always. "Blocking" means a memo the bank has already
# signed is affected; "material" means the process is producing something worse
# than it should; "watch" means it is drifting.
BLOCKING, MATERIAL, WATCH = "blocking", "material", "watch"
_ORDER = {BLOCKING: 0, MATERIAL: 1, WATCH: 2}

# Who acts. Rendered on every row so one list can serve three readers, which is
# the only reason a single dashboard can be honest about serving all of them.
CREDIT, CONFIG, ANALYSIS = "Credit", "Configuration", "Credit analysis"

# --- thresholds, all visible ------------------------------------------------
UNTRACED_CONCENTRATION = 3     # report the worst N sections for untraced figures
STALE_DRAFT_DAYS = 7           # a draft nobody has touched
REJECTION_SHARE = 0.50         # suggestions refused this often on one section
MIN_SUGGESTIONS = 8            # ...over at least this many decisions
MIN_RUNS_FOR_CONCENTRATION = 20   # obligor concentration needs a real book

DRAFTED = ("complete", "partial")


class Labels:
    """Codes the bank's own masters gave a name to, printed as that name.

    A finding a credit officer cannot read is a finding nobody acts on, and
    `bank_statements` is a slug rather than a document. Both maps fail OPEN to the
    code itself — the same choice `_codelist_labels` makes on the aggregate
    endpoint, because a dashboard that cannot reach master-config should show
    codes, not an error. An empty Labels() therefore behaves exactly as the
    unlabelled version did, which is what keeps this module a pure function of
    its arguments.
    """

    def __init__(self, *, sections: dict | None = None, doctypes: dict | None = None,
                 codes: dict[str, dict] | None = None):
        self._sections = dict(sections or {})
        self._doctypes = dict(doctypes or {})
        # one map per DIMENSION — segment, industry, exposure_country, product,
        # relationship — because the book draws all five and each has its own
        # governed code list
        self._codes = {key: dict(value) for key, value in (codes or {}).items()}

    def section(self, code: str) -> str:
        return self._sections.get(code) or code or "?"

    def doctype(self, code: str) -> str:
        return self._doctypes.get(code) or code or "?"

    def code(self, dimension: str, value: str) -> str:
        return (self._codes.get(dimension) or {}).get(value) or value


def _pct(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)}%" if whole else "—"


def _finding(sev, fig, headline, rule, owner, action, records, columns=()):
    return {"severity": sev, "figure": str(fig), "headline": headline, "rule": rule,
            "owner": owner, "action": action,
            "columns": list(columns), "records": records}


def _cleared(statement, denominator):
    return {"statement": statement, "denominator": denominator}


def _blocked(rule, why):
    """A rule that could not run. `why` states the arithmetic or the missing
    dependency — never a hedge, because the reader's alternative reading is
    'it passed'."""
    return {"rule": rule, "why": why}


# =============================================================================
# the rules
# =============================================================================
def _finalised_on_an_incomplete_pack(runs, memo_by_run, names, labels):
    """The most serious thing this dashboard can find: the bank signed a memo
    while a document its own template required was absent.

    `Run.gaps` is computed against `template.required_doc_types`, so a gap IS a
    required document by construction — there is no separate criticality lookup
    to get wrong.
    """
    hits = []
    for run in runs:
        memo = memo_by_run.get(run["run_id"])
        if not memo or memo.get("status") != "final":
            continue
        codes = [labels.doctype(g.get("doctype_code", "?"))
                 for g in (run.get("gaps") or [])]
        if codes:
            hits.append([names.get(run["run_id"], run["run_id"][:8]),
                         ", ".join(sorted(codes)),
                         memo.get("finalised_by") or "—",
                         (memo.get("finalised_at") or "")[:10]])
    if not hits:
        return None
    finalised = sum(1 for r in runs
                    if (memo_by_run.get(r["run_id"]) or {}).get("status") == "final")
    return _finding(
        BLOCKING, len(hits),
        f"{'A memo was' if len(hits) == 1 else f'{len(hits)} memos were'} finalised "
        "while a required document was missing",
        f"Run.gaps against the template's required set x Cam.status = final · "
        f"{len(hits)} of {finalised} finalised · threshold: any",
        CREDIT,
        # A finalised CAM is immutable: `_ensure_editable` refuses every edit path
        # and there is no reopen endpoint. So the action cannot be "reopen it".
        "Re-run and re-sign, or log the exception",
        hits, ("Borrower", "Missing", "Signed by", "On"))


def _signed_with_a_failed_contract(runs, memo_by_run, names, labels):
    """A section that failed its deterministic structure contract, inside a memo
    that was then signed. Offline drafts are excluded: the stand-in writes no
    tables, so its failure is evidence about the provider, not the section."""
    hits = []
    for run in runs:
        memo = memo_by_run.get(run["run_id"])
        if not memo or memo.get("status") != "final":
            continue
        for sec in run.get("sections") or []:
            st = (sec.get("checks") or {}).get("structure") or {}
            if st.get("passed") is False and not st.get("drafted_offline"):
                hits.append([names.get(run["run_id"], run["run_id"][:8]),
                             labels.section(sec.get("section_code", "?")),
                             "; ".join(st.get("violations") or [])[:120] or "—"])
    if not hits:
        return None
    return _finding(
        BLOCKING, len(hits),
        f"{len(hits)} signed section{'' if len(hits) == 1 else 's'} failed "
        "the structure contract the bank published for it",
        "checks.structure.passed = false, excluding drafts from the offline "
        "stand-in · threshold: any",
        CREDIT, "The contract or the memo is wrong — decide which",
        hits, ("Borrower", "Section", "Violation"))


def _untraced_concentration(runs, labels):
    """Figures the platform could not trace to a source sentence. Reported by
    SECTION, because a total is not actionable and a section is."""
    per_section: dict[str, int] = {}
    per_section_runs: dict[str, set] = {}
    total = 0
    blocks = 0
    for run in runs:
        for sec in run.get("sections") or []:
            n = len(sec.get("untraceable") or [])
            blocks += 1
            if n:
                code = sec.get("section_code", "?")
                per_section[code] = per_section.get(code, 0) + n
                per_section_runs.setdefault(code, set()).add(run["run_id"])
                total += n
    if not total:
        return None
    worst = sorted(per_section.items(), key=lambda kv: -kv[1])[:UNTRACED_CONCENTRATION]
    covered = sum(n for _c, n in worst)
    return _finding(
        MATERIAL, covered,
        f"Untraced figures concentrate in {len(worst)} section"
        f"{'' if len(worst) == 1 else 's'}",
        f"{covered} of {total} untraced figures sit in {len(worst)} of "
        f"{len(per_section)} affected sections · {blocks} blocks drafted",
        CONFIG, "Tighten the grounding on those prompts",
        [[labels.section(code), n, f"{len(per_section_runs[code])} run(s)"]
         for code, n in worst],
        ("Section", "Untraced", "Seen in"))


def _suggestions_mostly_refused(memos):
    """A section where reviewers refuse most of what the assistant proposes. The
    rejection REASONS are carried verbatim: a reviewer's own words on why a
    proposal was wrong are the most useful text on this screen."""
    decided = sum(m["suggestions"]["accepted"] + m["suggestions"]["rejected"]
                  for m in memos)
    rejected = sum(m["suggestions"]["rejected"] for m in memos)
    if decided < MIN_SUGGESTIONS or not decided:
        return None
    if rejected / decided < REJECTION_SHARE:
        return None
    reasons: dict[str, int] = {}
    for m in memos:
        for reason in m["suggestions"].get("reject_reasons") or []:
            reasons[reason] = reasons.get(reason, 0) + 1
    return _finding(
        MATERIAL, _pct(rejected, decided),
        "Most assistant suggestions are being refused",
        f"Suggestion.status = rejected · {rejected} of {decided} decided · "
        f"threshold: {round(REJECTION_SHARE * 100)}% over {MIN_SUGGESTIONS}+ decisions",
        CONFIG, "Read the reasons — they are the reviewers' own words",
        [[reason, n] for reason, n in sorted(reasons.items(), key=lambda kv: -kv[1])]
        or [["no reason was recorded", rejected]],
        ("Reason given", "Times"))


def _stale_drafts(memos, names, now_iso):
    """A draft nobody has touched. The clock is the last human edit, not the
    creation date: a memo drafted this morning and worked on since is not stale,
    and one drafted a month ago and never opened is."""
    hits = []
    for m in memos:
        if m.get("status") == "final":
            continue
        stamp = m.get("last_touch_at") or m.get("created_at")
        days = _days_between(stamp, now_iso)
        if days is not None and days >= STALE_DRAFT_DAYS:
            hits.append([names.get(m.get("run_id"), (m.get("cam_id") or "")[:8]),
                         f"{days}d", m.get("created_by") or "—",
                         "never opened" if not m.get("last_touch_at") else "since last edit"])
    if not hits:
        return None
    hits.sort(key=lambda r: -int(r[1].rstrip("d")))
    return _finding(
        WATCH, len(hits),
        f"{len(hits)} draft{'' if len(hits) == 1 else 's'} untouched for over "
        f"{STALE_DRAFT_DAYS} days",
        f"last human edit, or creation where there is none · status draft · "
        f"threshold: {STALE_DRAFT_DAYS} days",
        ANALYSIS, "Pick up or reassign",
        hits, ("Borrower", "Standing", "With", "Measured from"))


def _days_between(a_iso: str | None, b_iso: str | None) -> int | None:
    """Whole days between two ISO stamps, without importing a clock — the caller
    supplies 'now', so this module stays a pure function of its arguments and the
    tests need no time control."""
    if not a_iso or not b_iso:
        return None
    from datetime import datetime
    try:
        a = datetime.fromisoformat(a_iso.replace("Z", "+00:00")).replace(tzinfo=None)
        b = datetime.fromisoformat(b_iso.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None
    return max(0, (b - a).days)


# =============================================================================
# assembling the screen
# =============================================================================
def _every_draft_came_from_the_stand_in(runs) -> bool:
    """Whether the model that wrote this window was the offline stand-in.

    Read from the RUNS, not from `settings.llm_provider`: the setting says what is
    configured now, and these memos were drafted under whatever was configured
    then. Each structure verdict records `drafted_offline` at the time it ran, so
    the runs carry their own evidence.
    """
    verdicts = [(s.get("checks") or {}).get("structure") or {}
                for r in runs for s in (r.get("sections") or [])]
    seen = [v for v in verdicts if "drafted_offline" in v]
    return bool(seen) and all(v.get("drafted_offline") for v in seen)


def summarise(runs: list[dict], *, lifecycle: dict | None, lifecycle_error: str = "",
              borrower_names: dict[str, str], now_iso: str, scope: str,
              labels: "Labels | None" = None) -> dict:
    """Everything the findings screen renders.

    `runs` are per-run facts including their section rows. `lifecycle` is the
    output service's aggregate, or None when that call failed — in which case
    every rule that needs it moves to NOT ASSESSED and says so.
    """
    findings: list[dict] = []
    cleared: list[dict] = []
    blocked: list[dict] = []

    drafted = [r for r in runs if r.get("status") in DRAFTED]
    memos = (lifecycle or {}).get("cams") or []
    memo_by_run = {m["run_id"]: m for m in memos}
    finalised = [m for m in memos if m.get("status") == "final"]

    # ---- rules that need only this service ---------------------------------
    def add(rule):
        if rule:
            findings.append(rule)
        return rule

    labels = labels or Labels()
    if not add(_untraced_concentration(runs, labels)):
        blocks = sum(len(r.get("sections") or []) for r in runs)
        cleared.append(_cleared("Every figure was traced to a source",
                                f"{blocks} blocks drafted"))

    failed_blocks = [(r, s) for r in runs for s in (r.get("sections") or [])
                     if s.get("status") == "failed"]
    if failed_blocks:
        findings.append(_finding(
            MATERIAL, len(failed_blocks),
            f"{len(failed_blocks)} section{'' if len(failed_blocks) == 1 else 's'} "
            "failed to draft at all",
            "SectionJob.status = failed · threshold: any",
            CONFIG, "Retry the section, or read its error on the run page",
            [[borrower_names.get(r["run_id"], r["run_id"][:8]),
              labels.section(s.get("section_code", "?")),
              (s.get("error") or "—")[:90]]
             for r, s in failed_blocks],
            ("Borrower", "Section", "Error")))
    else:
        cleared.append(_cleared("Every section drafted without failing",
                                f"{sum(len(r.get('sections') or []) for r in runs)} blocks"))

    # ---- rules that need the memo lifecycle --------------------------------
    if lifecycle is None:
        blocked.append(_blocked(
            "Everything about signed memos — incomplete packs, failed contracts, "
            "hand-rewritten sections, refused suggestions, stale drafts",
            f"the output service did not answer, so this run of the rules could "
            f"not see which memos were finalised or who edited them"
            + (f" ({lifecycle_error})" if lifecycle_error else "")))
    elif not memos:
        blocked.append(_blocked(
            "Everything about signed memos",
            "no memo exists in this window"))
    else:
        if not add(_finalised_on_an_incomplete_pack(runs, memo_by_run,
                                                   borrower_names, labels)):
            cleared.append(_cleared(
                "No memo was signed while a required document was missing",
                f"{len(finalised)} finalised memo(s)"))
        if not add(_signed_with_a_failed_contract(runs, memo_by_run,
                                                 borrower_names, labels)):
            cleared.append(_cleared(
                "No signed section failed its structure contract",
                f"{len(finalised)} finalised memo(s)"))

        decided = sum(m["suggestions"]["accepted"] + m["suggestions"]["rejected"]
                      for m in memos)
        if decided >= MIN_SUGGESTIONS:
            if not add(_suggestions_mostly_refused(memos)):
                cleared.append(_cleared(
                    "Most assistant suggestions were accepted",
                    f"{decided} decisions"))
        else:
            blocked.append(_blocked(
                "Suggestion rejection rate",
                f"n={decided}, below this rule's minimum of {MIN_SUGGESTIONS}"))

        if not add(_stale_drafts(memos, borrower_names, now_iso)):
            cleared.append(_cleared(
                "No draft has been left untouched",
                f"threshold {STALE_DRAFT_DAYS} days · "
                f"{len(memos) - len(finalised)} draft(s)"))

        # A control the platform ENFORCES, re-performed here rather than assumed.
        # `finalise()` refuses over a pending suggestion, so this can only ever be
        # clear — which is exactly why it belongs in CLEARED and not in FINDINGS:
        # a rule that cannot fire is not a finding, it is a re-performed control.
        pending_on_final = sum(1 for m in finalised if m["suggestions"]["pending"])
        if pending_on_final:
            findings.append(_finding(
                BLOCKING, pending_on_final,
                "A memo was signed with an assistant suggestion still pending",
                "Suggestion.status = pending x Cam.status = final · threshold: any",
                CREDIT, "Investigate: finalise is supposed to refuse this",
                [[borrower_names.get(m["run_id"], m["cam_id"][:8]),
                  m["suggestions"]["pending"]] for m in finalised
                 if m["suggestions"]["pending"]],
                ("Borrower", "Pending")))
        else:
            cleared.append(_cleared(
                "No memo was signed with a suggestion still pending",
                f"finalise already refuses over one · {len(finalised)} memo(s)"))

        four_eyes = [m for m in finalised
                     if m.get("finalised_by") and m["finalised_by"] == m.get("created_by")]
        if four_eyes:
            findings.append(_finding(
                MATERIAL, len(four_eyes),
                f"{len(four_eyes)} memo{'' if len(four_eyes) == 1 else 's'} "
                "signed by the same person who ran the generation",
                "Cam.created_by = Cam.finalised_by · threshold: any",
                CREDIT, "Four-eyes is enforced on masters but not on a memo — decide whether it should be",
                [[borrower_names.get(m["run_id"], m["cam_id"][:8]), m["finalised_by"]]
                 for m in four_eyes], ("Borrower", "Both roles")))
        elif finalised:
            cleared.append(_cleared("Four-eyes held on every finalisation",
                                    f"created_by ≠ finalised_by on {len(finalised)} of "
                                    f"{len(finalised)}"))

    # ---- rules nothing can assess yet -------------------------------------
    if _every_draft_came_from_the_stand_in(runs):
        blocked.append(_blocked(
            "Credit-policy deviations",
            "the configured model provider is the offline stand-in, which returns "
            "compliant or not-assessable but never a deviation, so no control in "
            "this window could produce one"))
    if len(runs) < MIN_RUNS_FOR_CONCENTRATION:
        blocked.append(_blocked(
            "Obligor concentration",
            f"n={len(runs)}, below this rule's minimum of "
            f"{MIN_RUNS_FOR_CONCENTRATION}"))
    # The honest one. Verified against the schema: `Case` carries no amount,
    # currency, limit or tenor anywhere, so a concentration panel would be a count
    # of transactions in which a very large facility weighs the same as a small
    # overdraft. An absent panel is better than one this audience would read as
    # exposure.
    blocked.append(_blocked(
        "Exposure concentration by country and sector",
        "intake carries no facility amount, currency or tenor, so any "
        "concentration would be a count of transactions in which a very large "
        "facility weighs exactly as much as a small overdraft"))

    findings.sort(key=lambda f: _ORDER[f["severity"]])
    return {
        "scope": scope,
        "verdict": _verdict(findings, runs, drafted, finalised),
        "findings": findings,
        "cleared": cleared,
        "not_assessed": blocked,
        "counts": {"runs": len(runs), "drafted": len(drafted),
                   "memos": len(memos), "finalised": len(finalised),
                   "findings": len(findings), "cleared": len(cleared),
                   "not_assessed": len(blocked),
                   "blocking": sum(1 for f in findings if f["severity"] == BLOCKING)},
        "book": _book(runs, labels),
    }


def _verdict(findings, runs, drafted, finalised) -> str:
    """One sentence, because a reader who takes nothing else from the screen
    should still be able to repeat this."""
    if not findings:
        return (f"Nothing to act on across {len(runs)} run(s) and "
                f"{len(finalised)} finalised memo(s).")
    blocking = sum(1 for f in findings if f["severity"] == BLOCKING)
    tail = (f" {blocking} {'is' if blocking == 1 else 'are'} about a memo already "
            "signed." if blocking else "")
    return (f"{len(findings)} finding{'' if len(findings) == 1 else 's'} across "
            f"{len(runs)} run(s) and {len(finalised)} finalised memo(s).{tail}")


def _book(runs: list[dict], labels: Labels) -> list[dict]:
    """The shape of what was written, as COUNTS OF TRANSACTIONS and labelled as
    such. Deliberately not scored and deliberately not called exposure: without a
    facility amount it cannot be either."""
    def tally(field, dimension):
        out: dict[str, int] = {}
        for run in runs:
            value = run.get(field)
            for item in (value if isinstance(value, list) else [value]):
                # labelled here rather than in the front end: "not stated" is not
                # a code and has no label, so it falls through unchanged and the
                # rows still add up to the headline
                key = labels.code(dimension, str(item)) if item else "not stated"
                out[key] = out.get(key, 0) + 1
        return [{"key": k, "runs": v}
                for k, v in sorted(out.items(), key=lambda kv: -kv[1])]

    def flag(field, yes, no):
        on = sum(1 for r in runs if r.get(field))
        return [{"key": yes, "runs": on}, {"key": no, "runs": len(runs) - on}]

    return [
        {"label": "Segment", "parts": tally("segment", "segment")},
        {"label": "Industry", "parts": tally("industry_code", "industry")[:6]},
        {"label": "Exposure countries",
         "parts": tally("exposure_countries", "exposure_country")},
        {"label": "Products", "parts": tally("products", "product")[:6]},
        {"label": "Relationship", "parts": tally("relationship", "relationship")},
        {"label": "Group proposal", "parts": flag("group_proposal", "Group", "Single obligor")},
        {"label": "Structured", "parts": flag("structured_transaction", "Structured", "Bilateral")},
        # not a stored field: a transaction is supported if it has either leg
        {"label": "Guaranteed or insured",
         "parts": [{"key": "Supported", "runs": sum(1 for r in runs
                                                    if r.get("has_guarantor")
                                                    or r.get("has_insurance"))},
                   {"key": "Neither", "runs": sum(1 for r in runs
                                                  if not (r.get("has_guarantor")
                                                          or r.get("has_insurance")))}]},
    ]
