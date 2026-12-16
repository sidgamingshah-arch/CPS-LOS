"""What happened to a memo AFTER it was drafted — never the memo itself.

The portfolio dashboard could report everything about generation and nothing
about review, because generation lives in the orchestration service and review
lives here. So the dashboard's headline was a median draft time of eighteen
seconds, and the weeks a memo then spends on a reviewer's desk appeared nowhere.

This is the aggregate that closes that gap. Three questions it answers that
nothing else can:

  HOW MUCH OF THE SIGNED MEMO DID A HUMAN WRITE?  `SectionVersion.source`
  distinguishes generated / manual / chat_suggestion / regeneration, so the head
  version of each section says whether the text a committee reads came from the
  model or from a person.

  That is all it says. This module used to add "rolled up per section CODE, a
  high hand-rewrite rate is the strongest available evidence that a PROMPT is
  weak", and that is a CAUSE asserted as arithmetic. The signed text differing
  from the model's draft has at least four other explanations, and this service
  can distinguish none of them: the section's declared evidence was absent from
  the pack, no model was configured so the offline stand-in drafted it, the
  section is the analyst's own judgement and no prompt can produce an opinion an
  accountable officer will sign as theirs, or one person rewrites everything and
  the rate is about them. `redrafts` therefore carries each redraft against the
  RUN it happened on, so a consumer that holds those facts can deduct them
  (ADR-0031).

  HOW LONG DOES A MEMO REALLY TAKE?  `Cam.created_at` to `Cam.finalised_at` is
  the cycle time that matters, and the first and last human edit inside it split
  that span into waiting and working.

  WHICH RUNS PRODUCED A MEMO THAT WAS ACTUALLY SIGNED?  Orchestration's `Run`
  carries `cam_id` but no CAM status, so "of the memos we finalised…" is not a
  question it can ask alone. Every row here carries `run_id` and `status`.

TWO RULES THIS MODULE HOLDS, because a rate computed without them misleads:

  AUTO-GENERATED SECTIONS ARE NOT PART OF ANY EDIT RATE. `_gaps`, `_deviations`
  and `_sources` are produced by the pipeline and refused by every edit path, so
  counting them as "machine-written, never touched" dilutes every denominator
  with sections no human was ever permitted to write. They are reported
  separately, by name.

  FIXED-FORMAT SECTIONS ARE COUNTED APART. Twelve of the twenty-six sections are
  fixed-format and their prompts instruct them to write `[not provided]` rather
  than invent a figure — so an analyst typing a real obligor risk rating by hand
  is the system working as designed, not a prompt failing. Pooling them with the
  narrative sections would put `p1_recommendation` at the top of a
  "worst prompts" ranking forever. Every rate is therefore reported split by
  `fixed_format`, and a consumer that ignores the split has been warned.

AND ONE THING THAT IS NOT A COUNT. `instruction_row` carries a revision request
in the analyst's own words, because what people keep telling the assistant it got
wrong is the strongest evidence there is about a PROMPT, and no tally of it says
what was asked for. It is the second verbatim field here — `reject_reasons` was
the first — and both are an analyst writing ABOUT the memo rather than any of the
memo's own text. Everything drawn from a revision's content is a number: see that
function for what is deliberately not read.

ONE CAVEAT THE PAYLOAD CARRIES RATHER THAN HIDES: `versions_total` UNDERSTATES
editing effort. Autosave extends the open editing SESSION's own version in place
rather than appending (see `SectionVersion`'s docstring), so a sitting of any
length is one row — bounded now, but still one. Head source and "was this touched
at all" are exact; version counts are a floor, and the floor is sittings.
"""
from __future__ import annotations

from cam.common.db import iso

# A version a PERSON is responsible for. `chat_suggestion` is here because a
# suggestion only becomes a version when a human explicitly accepts it —
# proposals never self-apply (FR-E06). `regeneration` is the machine running the
# section again, so it sits with `generated`.
HUMAN_SOURCES = frozenset({"manual", "chat_suggestion"})
MACHINE_SOURCES = frozenset({"generated", "regeneration", "sign_off_amendment"})
# Every source there is. A version whose source is absent from this tuple is
# counted in `versions_total` and dropped from the per-source breakdown, so the
# two stop adding up — which is how a new source becomes a silently wrong
# aggregate rather than a visibly missing column.
SOURCES = ("generated", "manual", "chat_suggestion", "regeneration",
           "sign_off_amendment")

# Rendered and exported, never editable — see GENERATED_SECTION_CODES in main.py.
# Duplicated as a frozenset here so this module stays a pure function of its
# inputs and can be tested without importing the service.
AUTO_SECTION_CODES = frozenset({"_gaps", "_deviations", "_sources"})


# How much of one revision instruction is carried out of this service. An
# instruction is a sentence or two of intent ("tighten the liquidity paragraph");
# a pasted section is memo content, and this module's whole claim is that it
# serves none. Truncated rather than dropped: a long instruction still says what
# it asked for in its first line.
MAX_INSTRUCTION = 400

# Redrafted (run, section) pairs carried per window. Only the REDRAFTED ones are
# listed — the denominator is already exact in `by_section_code[].cams`, so a
# truncated list degrades the ATTRIBUTION of a rate and never the rate itself,
# and `redrafts_truncated` says when that has happened.
MAX_REDRAFTS = 2000

# The corpus, newest first. A prompt author reads a section's requests to see
# what recurs, and forty of them make that case as well as four thousand do.
MAX_INSTRUCTIONS = 500


def instruction_row(row: dict) -> dict:
    """One revision request, as evidence about the PROMPT that drafted the text.

    The strongest evidence available about a prompt is what people keep telling
    the assistant it got wrong, and `summarise` above only COUNTS those requests.
    This is the request itself, joined to the section CODE — the unit a prompt is
    published on, which a `Suggestion` row cannot reach alone because it carries
    a section id.

    Verbatim on ONE field and counts everywhere else:

      * `instruction` is the analyst's own words, which is the entire signal.
        Verbatim analyst free text on this aggregate is not new — `reject_reasons`
        has been published beside it since it existed, at the same gate, for the
        same reason.
      * `verification` is reduced to two NUMBERS. Its `violations`, its
        `introduced_untraceable` figures and its arithmetic findings all quote the
        memo, so the strings stop here and only the counts leave.
      * `proposed_content`, `diff` and `block_review` are not read at all. They
        are the memo, and a caller cannot widen a parameter to reach what was
        never selected.

    `fixed_format` comes from the section rather than from the revision, and
    carries most of what a prompt author wants from the distinction anyway: a
    request against a mandated-table section is answered in that section's
    `checks` contract, a request against prose in its prompt text.
    """
    verification = row.get("verification") or {}
    return {
        "section_code": row["section_code"],
        "fixed_format": bool(row.get("fixed_format")),
        "status": row["status"],
        "instruction": (row.get("instruction") or "").strip()[:MAX_INSTRUCTION],
        "created_at": iso(row.get("created_at")),
        "decided_at": iso(row.get("decided_at")),
        # Whether the deterministic checks had anything against it. An accepted
        # revision that contradicted its own arithmetic is evidence about the
        # REQUEST as much as about the prompt, and a prompt author about to
        # enshrine a recurring instruction should be able to see that.
        "arithmetic": len(verification.get("arithmetic") or []),
        "introduced_untraceable": len(verification.get("introduced_untraceable") or []),
    }


def _blank_sources() -> dict:
    return {s: 0 for s in SOURCES}


def _ms(start, end) -> int | None:
    if start is None or end is None:
        return None
    return max(0, int((end.replace(tzinfo=None) - start.replace(tzinfo=None))
                      .total_seconds() * 1000))


def _blank_code_tally() -> dict:
    return {"cams": 0, "head": _blank_sources(), "versions": _blank_sources(),
            "versions_total": 0, "cams_touched_by_hand": 0, "head_written_by_hand": 0}


def _settle_code(tally: dict) -> dict:
    """Rates are left to the consumer; the denominator is published instead.

    A rate computed here would be a rate computed once, and every caller wants a
    different denominator — all memos, finalised memos, one segment. What must not
    be left to the caller is the denominator itself, so it is always stated.
    """
    return {**tally,
            "hand_written_share": (round(tally["head_written_by_hand"] / tally["cams"], 4)
                                   if tally["cams"] else None)}


def summarise(cams: list[dict], sections: list[dict], versions: list[dict],
              suggestions: list[dict], *, scope: str) -> dict:
    """Roll up the review half of the memo lifecycle.

    Every argument is a list of plain dicts of only the columns the endpoint
    loaded — never a `content` field. Pure: no session, no clock, no network, so
    the whole shape is testable from literals.
    """
    versions_by_section: dict[str, list[dict]] = {}
    for v in versions:
        versions_by_section.setdefault(v["section_id"], []).append(v)
    sections_by_cam: dict[str, list[dict]] = {}
    for s in sections:
        sections_by_cam.setdefault(s["cam_id"], []).append(s)
    suggestions_by_cam: dict[str, list[dict]] = {}
    for s in suggestions:
        suggestions_by_cam.setdefault(s["cam_id"], []).append(s)

    # per section CODE, split three ways: narrative, fixed-format, auto-generated
    by_code: dict[tuple[str, str], dict] = {}
    rows: list[dict] = []

    # Every (run, section) where the signed text is NOT the model's draft, with
    # who wrote it. Emitted per run rather than only as a rate, because the rate
    # alone cannot be de-confounded: whether a redraft says anything about the
    # PROMPT depends on facts held by the orchestration service about that
    # particular run — whether the section's declared evidence was in the pack,
    # and whether a real model drafted it at all (ADR-0031). This aggregate has
    # every input to attribute a redraft to its run and was simply rolling it up
    # a step too early.
    redrafts: list[dict] = []

    for cam in cams:
        own = sections_by_cam.get(cam["id"], [])
        editable = [s for s in own if s["section_code"] not in AUTO_SECTION_CODES]
        head_sources = _blank_sources()
        all_sources = _blank_sources()
        touched, human_stamps, versions_total = 0, [], 0

        for section in own:
            vs = versions_by_section.get(section["id"], [])
            versions_total += len(vs)
            head = next((v for v in vs
                         if v["version_no"] == section["current_version_no"]), None)
            human = [v for v in vs if v["source"] in HUMAN_SOURCES]
            human_stamps.extend(v["created_at"] for v in human if v["created_at"])
            auto = section["section_code"] in AUTO_SECTION_CODES
            if human and not auto:
                touched += 1

            for v in vs:
                if v["source"] in all_sources:
                    all_sources[v["source"]] += 1
            if head and head["source"] in head_sources:
                head_sources[head["source"]] += 1

            kind = ("auto" if auto
                    else "fixed_format" if section.get("fixed_format") else "narrative")
            tally = by_code.setdefault((section["section_code"], kind),
                                       _blank_code_tally())
            tally["cams"] += 1
            tally["versions_total"] += len(vs)
            for v in vs:
                if v["source"] in tally["versions"]:
                    tally["versions"][v["source"]] += 1
            if head and head["source"] in tally["head"]:
                tally["head"][head["source"]] += 1
            if head and head["source"] in HUMAN_SOURCES:
                tally["head_written_by_hand"] += 1
                if not auto and cam["run_id"]:
                    redrafts.append({
                        "run_id": cam["run_id"],
                        "cam_id": cam["id"],
                        "section_code": section["section_code"],
                        "kind": kind,
                        # DISTINCT authors, so a consumer can see whether the
                        # rewriting of a section is spread across a desk or is
                        # one person's hand. Sorted, because the set is small and
                        # an unstable order in a payload is a diff nobody wanted.
                        "rewriters": sorted({v["created_by"] for v in human
                                             if v.get("created_by")}),
                    })
            if human:
                tally["cams_touched_by_hand"] += 1

        first_human = min(human_stamps) if human_stamps else None
        last_human = max(human_stamps) if human_stamps else None
        decided = suggestions_by_cam.get(cam["id"], [])
        rows.append({
            "cam_id": cam["id"],
            # the join key back to orchestration, which knows a run's segment,
            # industry and gaps but not whether its memo was ever signed
            "run_id": cam["run_id"],
            "case_id": cam["case_id"],
            "status": cam["status"],
            "created_by": cam["created_by"],
            "created_at": iso(cam["created_at"]),
            "finalised_by": cam["finalised_by"],
            "finalised_at": iso(cam["finalised_at"]),
            "model_identity": cam.get("model_identity") or "",
            "sections": len(own),
            "editable_sections": len(editable),
            "head_sources": head_sources,
            "version_sources": all_sources,
            "versions_total": versions_total,
            "sections_touched_by_hand": touched,
            # the three spans that split a memo's life into waiting and working
            "draft_to_final_ms": _ms(cam["created_at"], cam["finalised_at"]),
            "draft_to_first_touch_ms": _ms(cam["created_at"], first_human),
            "last_touch_to_final_ms": _ms(last_human, cam["finalised_at"]),
            "first_touch_at": iso(first_human),
            "last_touch_at": iso(last_human),
            "suggestions": {
                "pending": sum(1 for s in decided if s["status"] == "pending"),
                "accepted": sum(1 for s in decided if s["status"] == "accepted"),
                "rejected": sum(1 for s in decided if s["status"] == "rejected"),
                # verbatim, capped: a reviewer's own words on why a proposal was
                # wrong are the most useful text in this payload
                "reject_reasons": [s["reject_reason"] for s in decided
                                   if s["status"] == "rejected" and s.get("reject_reason")][:5],
            },
        })

    finalised = [r for r in rows if r["status"] == "final"]
    drafts = [r for r in rows if r["status"] != "final"]
    return {
        "scope": scope,
        "cams": rows,
        # Capped, and the cap is stated. The RATE above is always exact; only the
        # per-run attribution below can be short.
        "redrafts": redrafts[:MAX_REDRAFTS],
        "redrafts_truncated": len(redrafts) > MAX_REDRAFTS,
        "by_section_code": sorted(
            ({"section_code": code, "kind": kind, **_settle_code(t)}
             for (code, kind), t in by_code.items()),
            key=lambda r: (-(r["hand_written_share"] or 0), r["section_code"])),
        "totals": {
            "cams": len(rows),
            "finalised": len(finalised),
            "drafts": len(drafts),
            # the assurance question in one number: a signed memo no person
            # edited anywhere is one the model wrote and a human only signed
            "finalised_with_no_human_edit": sum(
                1 for r in finalised if r["sections_touched_by_hand"] == 0),
            "median_draft_to_final_ms": _median(
                [r["draft_to_final_ms"] for r in finalised
                 if r["draft_to_final_ms"] is not None]),
            "median_draft_to_first_touch_ms": _median(
                [r["draft_to_first_touch_ms"] for r in rows
                 if r["draft_to_first_touch_ms"] is not None]),
            "suggestions": {
                key: sum(r["suggestions"][key] for r in rows)
                for key in ("pending", "accepted", "rejected")
            },
        },
        # Stated in the payload, not only in a docstring, because a consumer that
        # reads `versions_total` as "edits" will overstate its case.
        "caveats": [
            "versions_total is a FLOOR: autosave extends the open editing "
            "session's own version rather than appending, so one sitting of any "
            "length is one row. head_sources and sections_touched_by_hand are exact.",
            "by_section_code splits every section code by kind — narrative, "
            "fixed_format or auto. Pooling them ranks the fixed-format sections "
            "worst by design: their prompts require a human to supply figures the "
            "sources did not evidence.",
            "auto sections (_gaps, _deviations, _sources) are excluded from "
            "sections_touched_by_hand: no edit path accepts them.",
            "a high head-written-by-hand share is NOT evidence that a prompt is "
            "weak. The signed text differing from the model's draft has several "
            "causes this service cannot distinguish — the section's evidence "
            "absent from the pack, no model configured, a section that is the "
            "analyst's own judgement, or one person's house style. `redrafts` "
            "carries each one per RUN so a consumer holding those facts can "
            "deduct them (ADR-0031).",
        ],
    }


def _median(values: list[int]) -> int | None:
    """Nearest-rank, no interpolation — the same rule orchestration's analytics
    uses, so two services never disagree about what a median is."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.5 * len(ordered)))]
