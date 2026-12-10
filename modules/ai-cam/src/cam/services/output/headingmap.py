"""Which heading in the bank's own template anchors each section of the memo.

The formatter matched a section to a heading by REDUCED TEXT: strip the
numbering and punctuation, lower-case, then look for an exact hit and fall back
to containment in either direction. That works when the bank's template happens
to use the platform's words, and it is exactly as good as the words being
similar — which is not the same thing as the headings meaning the same thing.

A bank that calls the section "Obligor Background & Group Structure" shares no
substring with "Borrower Profile". Reduced-text matching finds nothing, and the
section's content is appended at the end of the document instead of landing
where the committee reads it. That is disclosed in the report, so nothing is
silent — but on a template written in a bank's own voice it can happen to a
great many of the twenty-six sections at once, and the answer cannot be "ask the
bank to rename its headings".

So the ladder gains a rung that can read MEANING rather than characters, and the
module exists to keep that rung in its place.

THE LADDER, and the order is the whole design:

    exact       the reduced keys are equal. Cheap, certain, and it wins.
    contains    one reduced key contains the other. Still deterministic.
    ai          a model chose from the headings still unclaimed.
    unmapped    nothing did. The caller appends the content and discloses it.

A rung only ever sees what the rungs above it could not place, so adding the
model changed no outcome that was already decided. There is no configuration in
which the model overrules a deterministic match, because it is never asked
about one.

WHY THIS IS NOT A MODEL DECIDING WHERE CREDIT CONTENT GOES

Three constraints, and the first is the one that matters:

  IT IS A CHOICE FROM A CLOSED SET. The model is handed the headings the
  template actually carries and returns one of them or nothing. It cannot invent
  a heading, because a heading it invented would not be in the set and is
  discarded — see `apply_ai`. A hallucinated anchor is structurally impossible
  rather than merely unlikely.

  IT RUNS ONCE, AT UPLOAD, AND THE ANSWER IS STORED. `house.py` opens by saying
  it is a formatter and not an agent, and that export is a pure function of
  stored content plus the template. That remains true: no model is consulted
  during an export. What the model produces is CONFIGURATION — decided once,
  recorded with the identity of the model that proposed it, visible to an
  administrator, and editable by hand. The same reasoning that lets a bank tune
  a prompt lets it correct a mapping.

  A WEAK GUESS IS NOT APPLIED. Below `MIN_AI_CONFIDENCE` the proposal is
  dropped and the section falls through to `unmapped`, where it is appended and
  disclosed. Appending content the committee can see is a visible imperfection;
  filing it under the wrong heading is an invisible one, and between the two this
  module prefers the visible every time.

Pure throughout: no database, no network, no model client. The AI rung is
consumed as data the caller fetched, which is what lets the whole ladder be
tested from literals.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Where a mapping entry came from, most to least authoritative. A caller
# rendering these to an administrator should say so: "exact" needs no review and
# "ai" is a proposal until somebody has looked at it.
EXACT = "exact"
CONTAINS = "contains"
AI = "ai"
MANUAL = "manual"
UNMAPPED = "unmapped"

# The rungs, in the order they are walked. `manual` is not here: an
# administrator's own choice is not a rung to be tried, it is an answer that
# pre-empts the ladder entirely.
LADDER = (EXACT, CONTAINS, AI)

# A model proposal below this is discarded. Deliberately high: the cost of a
# wrong placement is content under a heading it does not belong to, in a
# document a credit committee acts on, and the alternative — appending the
# section at the end with a disclosure — is a failure somebody can SEE.
MIN_AI_CONFIDENCE = 0.70

# How much of a section's governed prompt is offered to the mapping call as its
# statement of purpose. The opening of a section prompt says what the section is
# for, which is what distinguishes "Obligor Background" from "Borrower Profile";
# the rest is drafting instruction and formatting rules that would only add
# tokens. Bounded so a long prompt cannot dominate the request.
MAX_PURPOSE_CHARS = 400


@dataclass
class Entry:
    """One section's anchor, and how it was arrived at."""
    section_code: str
    heading: str = ""
    source: str = UNMAPPED
    # 0.0 for the deterministic rungs — not because they are uncertain but
    # because a confidence on them would be a number nobody computed.
    confidence: float = 0.0
    reason: str = ""

    def as_dict(self) -> dict:
        return {"section_code": self.section_code, "heading": self.heading,
                "source": self.source, "confidence": round(self.confidence, 3),
                "reason": self.reason}


@dataclass
class Resolution:
    """The mapping, and everything about how it was built.

    `mapping` is what the formatter consumes. `entries` is what an administrator
    reads, and it carries the sections that mapped to NOTHING as well — a
    resolution that lists only its successes cannot be reviewed.
    """
    mapping: dict[str, str] = field(default_factory=dict)
    entries: list[Entry] = field(default_factory=list)
    # headings the template carries that no section claimed. Usually a cover
    # page or an appendix; sometimes a section the bank named unrecognisably,
    # which is the case worth an administrator's eye.
    unclaimed: list[str] = field(default_factory=list)
    # Why the AI rung did not run, empty when it did. Named rather than implied:
    # a mapping that is deterministic-only because no model is configured looks
    # identical to one that is deterministic-only because nothing needed the
    # model, and those are very different situations to be in.
    ai_skipped: str = ""
    model_identity: str = ""

    def unmapped(self) -> list[str]:
        return [e.section_code for e in self.entries if e.source == UNMAPPED]

    def by_source(self) -> dict[str, int]:
        out = {s: 0 for s in (*LADDER, MANUAL, UNMAPPED)}
        for e in self.entries:
            out[e.source] = out.get(e.source, 0) + 1
        return out

    def as_dict(self) -> dict:
        return {"mapping": dict(self.mapping),
                "entries": [e.as_dict() for e in self.entries],
                "unclaimed": list(self.unclaimed),
                "unmapped": self.unmapped(),
                "counts": self.by_source(),
                "ai_skipped": self.ai_skipped,
                "model_identity": self.model_identity}


def purpose_of(prompt_payload: dict | None) -> str:
    """A section's statement of purpose, for the mapping call.

    Taken from the governed prompt rather than invented here, and bounded. This
    is the one thing beyond names that leaves the platform on a mapping call, and
    it is the bank's own configuration text — never borrower data, never memo
    content, never a figure.
    """
    text = ((prompt_payload or {}).get("prompt_text") or "").strip()
    return " ".join(text.split())[:MAX_PURPOSE_CHARS]


def candidates(sections: list[dict], headings: list[str], mapping: dict[str, str],
               *, key) -> tuple[list[dict], list[str]]:
    """What the AI rung is allowed to see: the leftovers, and only the leftovers.

    Sections the deterministic rungs already placed are not offered, and neither
    are the headings they claimed — so the model is answering a strictly smaller
    question than the one the ladder started with, and cannot revisit a decision
    that was already certain.
    """
    claimed = set(mapping.values())
    open_sections = [s for s in sections
                     if s.get("section_code") and s["section_code"] not in mapping]
    open_headings = [h for h in headings if h not in claimed]
    return open_sections, open_headings


def deterministic(sections: list[dict], headings: list[str], *, key) -> Resolution:
    """The two rungs that need no model: exact on the reduced key, then
    containment in either direction.

    `key` is the caller's reducer — `house.match_key` in practice — passed in
    rather than imported so this module stays free of the docx machinery and so
    the two can never disagree about what a heading reduces to.

    A heading already claimed is not claimed twice, and ambiguity is refused
    rather than guessed: the same rule the formatter has always held.
    """
    by_key: dict[str, str] = {}
    for text in headings:
        by_key.setdefault(key(text), text)

    resolution = Resolution()
    claimed: set[str] = set()

    for section in sections:
        code = section.get("section_code") or ""
        if not code:
            continue
        name_key = key(section.get("name") or "")
        code_key = key(code.replace("_", " "))

        hit, source = None, UNMAPPED
        for candidate_key in (name_key, code_key):
            if candidate_key and candidate_key in by_key and by_key[candidate_key] not in claimed:
                hit, source = by_key[candidate_key], EXACT
                break
        if hit is None and name_key:
            for other_key, text in by_key.items():
                if text in claimed or not other_key:
                    continue
                if name_key in other_key or other_key in name_key:
                    hit, source = text, CONTAINS
                    break

        if hit is None:
            resolution.entries.append(Entry(code, reason="no heading matched by text"))
            continue
        claimed.add(hit)
        resolution.mapping[code] = hit
        resolution.entries.append(Entry(
            code, heading=hit, source=source,
            reason=("the reduced heading and section name are identical"
                    if source == EXACT else
                    "one reduced key contains the other")))

    resolution.unclaimed = [h for h in headings if h not in claimed]
    return resolution


def apply_ai(resolution: Resolution, proposals: list[dict], headings: list[str],
             *, model_identity: str = "") -> Resolution:
    """Fold a model's proposals into a resolution, discarding anything unsafe.

    Every proposal is checked against the template's OWN headings and against
    what is still free, so four classes of bad answer cannot take effect:

      * a heading the template does not carry — invented, discarded;
      * a heading a deterministic rung already claimed — the model does not get
        to overrule certainty;
      * a second proposal for a heading another proposal just took — first wins,
        and both are visible in the entries;
      * a section the ladder already placed, or one the memo does not have.

    ...and one class that is merely weak: below `MIN_AI_CONFIDENCE` the proposal
    is dropped and the section stays unmapped, which appends its content with a
    disclosure rather than filing it somewhere plausible and wrong.

    Mutates and returns the resolution, because a resolution is one section's
    answer per row and splitting it would mean merging it back.
    """
    resolution.model_identity = model_identity or resolution.model_identity
    offered = set(headings)
    taken = set(resolution.mapping.values())
    by_code = {e.section_code: e for e in resolution.entries}

    for proposal in proposals or []:
        code = str(proposal.get("section_code") or "")
        heading = str(proposal.get("heading") or "")
        entry = by_code.get(code)
        # only a section the ladder left open, and only one the memo has
        if entry is None or entry.source != UNMAPPED or not heading:
            continue
        try:
            confidence = max(0.0, min(1.0, float(proposal.get("confidence", 0.0))))
        except (TypeError, ValueError):
            confidence = 0.0
        reason = str(proposal.get("reason") or "")[:300]

        if heading not in offered:
            entry.reason = "the model named a heading this template does not carry"
            continue
        if heading in taken:
            entry.reason = f"the model chose '{heading[:60]}', already claimed"
            continue
        if confidence < MIN_AI_CONFIDENCE:
            entry.confidence = confidence
            entry.reason = (f"the model proposed '{heading[:60]}' at "
                            f"{confidence:.2f}, below the {MIN_AI_CONFIDENCE:.2f} "
                            "floor — appended instead")
            continue

        taken.add(heading)
        resolution.mapping[code] = heading
        entry.heading, entry.source, entry.confidence = heading, AI, confidence
        entry.reason = reason or "matched by meaning"

    resolution.unclaimed = [h for h in headings if h not in taken]
    return resolution


def apply_manual(resolution: Resolution, overrides: dict[str, str],
                 headings: list[str]) -> Resolution:
    """An administrator's own answer, which pre-empts every rung.

    An override to the empty string is a DELIBERATE unmapping — "append this
    section at the end" — and is honoured rather than treated as a blank to be
    re-guessed. That distinction is the point of having the surface at all: the
    bank's template may genuinely have no home for a section, and saying so once
    should stop the platform proposing one on every upload.

    An override naming a heading the template does not carry is refused, for the
    same reason the model's are: the anchor has to exist.
    """
    offered = set(headings)
    by_code = {e.section_code: e for e in resolution.entries}

    for code, heading in (overrides or {}).items():
        entry = by_code.get(code)
        if entry is None:
            continue
        if heading and heading not in offered:
            continue
        # free whatever this section held, so a re-point does not leave the old
        # heading claimed by nobody
        resolution.mapping.pop(code, None)
        if heading:
            resolution.mapping[code] = heading
            entry.heading, entry.source = heading, MANUAL
            entry.reason = "set by an administrator"
        else:
            # Recorded in `mapping`, not only on the entry. `mapping` is what is
            # stored on the template and handed to the formatter, and
            # `house.match` reads an empty value there as THE ANSWER — the one
            # case where the stored mapping beats the ladder. Leaving the code
            # out of it instead, which an earlier version did, made the
            # administrator's decision unreachable: the formatter saw a section
            # it had no record of, sent it back down the ladder, and re-anchored
            # it under the very heading they had rejected.
            resolution.mapping[code] = ""
            entry.heading, entry.source = "", MANUAL
            entry.reason = "an administrator chose to append this section"
        entry.confidence = 0.0

    taken = {h for h in resolution.mapping.values() if h}
    resolution.unclaimed = [h for h in headings if h not in taken]
    return resolution
