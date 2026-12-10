"""Re-check a proposed revision the way the draft it revises was checked.

## What was wrong

A model-drafted section passes two deterministic checks before it reaches the
memo (ADR-0018, and the figure-integrity arc): `cam.common.structure.verify`
recomputes every declared total from its own printed constituents and enforces
the section's declared shape, and `cam.common.citations.cite_figures` traces
every printed figure to a fact extracted from that section's own source
documents or to the statements it is computed from.

Accepting a chat suggestion ran **neither**. Those checks live in orchestration,
keyed to the run's job; the output service, which owns editing, had no structure
or citation code at all. So the path a person actually uses to change a memo was
the one path with no arithmetic check on it.

Concretely: a section whose contract mandates a table with a recomputed total,
an analyst asking *"add FY2025 to the table"*, a model adding a column and a
plausible-looking total — accepted as a new version with the total never
re-summed, the new figures never traced, and the Data Gaps annexure (a
generation-time snapshot) still stating that FY2025 statements were not
available. The memo printed figures its own annexure denied existed.

Governing the assistant's prompt (ADR-0022) makes that much less likely. It is
not a check.

## What this does

Two questions, both deterministic and zero-token:

1. **Does the revision hold together?** `structure.verify` against the contract
   the section was drafted under — pinned on the job, not read from today's
   master, for the same reason every other resolution on a run is pinned.
2. **What figures does the revision INTRODUCE, and do they trace?** Only
   introduced figures. A figure already in the text being revised is a
   pre-existing condition; reporting it here would blame this edit for it and
   bury the one finding that matters in noise.

## What it deliberately does not do

- **It does not judge a figure "in no source at all".** The generation-time check
  has the source documents' text in hand and can separate "in the file but not
  among the extracted facts" (an extraction shortfall) from "in no source"
  (fabrication). Here only the facts are available, so the finding is stated as
  exactly what is known: not among the facts extracted for this section.
- **It does not run on every keystroke.** Autosave fires 1.2 seconds after
  typing stops; a gateway hop per save would be absurd. What `verify_revision`
  closes is the MODEL's proposal reaching the memo unchecked when the model's
  draft could not.

  Hand-typed text is covered instead at SIGN-OFF, by `sweep_memo` below — once,
  over the whole memo, at the one moment the text is final and the person acting
  is the person accountable for it.
"""
from __future__ import annotations

import logging

from cam.common import structure
from cam.common import peers
from cam.common.citations import cite_figures
from cam.common.http import gateway_client, gateway_headers, raise_for_error

log = logging.getLogger(__name__)


def fetch_section_evidence(settings, run_id: str, section_code: str) -> dict | None:
    """The pinned contract and the extracted facts for one section of a run.

    Returns None when it cannot be read, which the caller must report as NOT
    ASSESSED. Failing open matters here for the same reason it does for the
    standing rules: an unreachable orchestration must not stop an analyst editing
    a memo. Failing open SILENTLY would be worse than not checking at all — a
    verdict that says "passed" because nothing ran is a lie a reviewer would act
    on.
    """
    try:
        with gateway_client(settings, timeout=10.0) as client:
            resp = client.get(f"/api/runs/{run_id}/sections/{section_code}/evidence",
                              headers=gateway_headers(settings))
            raise_for_error(resp, "section evidence")
            return resp.json() or {}
    except Exception as exc:
        log.warning("section evidence unavailable for run=%s section=%s (%s) — a "
                    "revision accepted now records no verification",
                    run_id, section_code, type(exc).__name__)
        return None


def _merge_blocks(evidence: dict) -> tuple[dict, list[dict]]:
    """One contract and one fact set from a section's blocks.

    A per-entity section (FR-D12) is drafted as one block per party, each from
    that party's own documents, and merged under a single heading — so the text a
    chat suggestion revises is the merged whole. Its figures may trace to any
    party's facts, so the facts are pooled. The contract is the same for every
    block (it comes from the section's prompt master), so the first non-empty one
    is it.
    """
    contract: dict = {}
    facts: list[dict] = []
    for block in evidence.get("blocks") or []:
        if not contract:
            contract = block.get("structure_contract") or {}
        facts.extend(block.get("facts") or [])
    return contract, facts


def _figures(content: str, facts: list[dict]) -> dict[str, dict]:
    """{figure: citation entry} for one text. `cite_figures` already returns one
    entry per DISTINCT figure, keyed by its normalised form.

    The portfolio peer comparison the platform adds to a Financial Analysis block
    (ADR-0050) is left out: its figures are other borrowers' signed figures, which
    trace to their memos (the run's trace names them) and never to this
    section's facts. Counted here, every one would read as a figure an analyst
    typed in, and the sign-off annexure would say so."""
    return {c["figure"]: c for c in cite_figures(peers.without_blocks(content), facts)}


def peer_figures_changed(content: str, reference: str) -> list[str]:
    """Figures a portfolio peer comparison (ADR-0050) prints that the reference
    text's comparisons do not: a peer's figure, or the obligor's row, changed by
    hand. The comparisons' figures trace to the peers' signed memos and never to
    this section's facts, so they are held to the comparison the platform wrote
    instead."""
    return sorted(peers.comparison_figures(content) - peers.comparison_figures(reference))


def verify_revision(current_content: str, proposed_content: str,
                    evidence: dict | None, peer_reference: str | None = None) -> dict:
    """The verdict on one proposed revision.

    ``{assessed, reason, structure: {...}|None, introduced_untraceable: [...],
    arithmetic: [...], peer_figures_changed: [...]}``

    ``peer_figures_changed`` are figures the revision's portfolio peer
    comparisons print that ``peer_reference`` (the comparison the platform
    wrote; by default the text being revised) does not: they are checked without
    the section's evidence, so even an unassessed revision carries them.

    - ``assessed`` is False when the evidence could not be read at all, and the
      reason says which. A caller must render that as unassessed, never as a pass.
    - ``structure`` is None when the section declares no contract — most sections
      do not, and inventing a pass over an empty contract is the failure
      `structure.verify`'s own `checked` list exists to prevent.
    - ``arithmetic`` is the subset of structural violations in which a stated
      total contradicts the constituents printed beside it. It is separated
      because it is the one class a caller may safely REFUSE on: no opinion about
      the contract makes a total that disagrees with its own printed parts right.
    """
    changed = peer_figures_changed(
        proposed_content, current_content if peer_reference is None else peer_reference)
    if evidence is None:
        return {"assessed": False,
                "reason": "the section's contract and facts could not be read, so "
                          "this revision was not checked",
                "structure": None, "introduced_untraceable": [], "arithmetic": [],
                "peer_figures_changed": changed}

    contract, facts = _merge_blocks(evidence)

    verdict = structure.verify(proposed_content, contract) if contract else None
    if verdict is not None and not verdict["checked"]:
        # A contract that declares nothing checks nothing. Reporting `passed: True`
        # from it would put an authoritative tick on a section nobody verified.
        verdict = None

    # Figures this revision ADDS. A figure already in the text being revised was
    # not introduced here, and naming it would blame this edit for it — and hide
    # the one figure that is actually new behind a list of ones that are not.
    before = _figures(current_content, facts)
    after = _figures(proposed_content, facts)
    introduced = [entry for figure, entry in after.items() if figure not in before]

    return {
        "assessed": True,
        "reason": "",
        "structure": verdict,
        # Stated as what is KNOWN: these figures match no fact extracted for this
        # section. Whether they appear in a source document that the extractor did
        # not reach is a question only the generation-time check can answer, and
        # claiming the stronger finding would make an extraction shortfall look like
        # a fabrication.
        "introduced_untraceable": [e["figure"] for e in introduced
                                   if e.get("kind") == "unattributed"],
        "arithmetic": (verdict or {}).get("arithmetic") or [],
        "peer_figures_changed": changed,
    }


#: Version sources whose text NO deterministic check has seen.
#:
#: `generated` and `regeneration` are excluded deliberately. The pipeline already
#: verified those and recorded its verdict on the run — including a FAILED one it
#: chose not to block on, which is generation's decision to have made and not this
#: sweep's to overturn. Re-checking them here would also fail every mandated-table
#: section on a run with no model configured, truthfully but about the offline
#: stand-in rather than about the bank's memo.
UNVERIFIED_SOURCES = ("manual", "chat_suggestion")


def sweep_memo(sections: list[dict], evidence_for) -> dict:
    """Re-verify every section of a memo whose current text no check has seen.

    ``sections`` is ``[{section_code, name, source, content, platform_content?}]``;
    ``evidence_for`` is a callable taking a section code and returning that
    section's evidence (or None). Returns
    ``{assessed, checked: [code], blocking: [{...}], findings: [{...}],
    unassessed: [code]}``.

    ``platform_content`` is the section's last text the platform wrote (its
    latest generated or regenerated version; ``""`` when it wrote none). A swept
    section's portfolio peer comparisons are held to it (ADR-0050): figures
    changed by hand inside one (``peer_changed``), and a comparison whose obligor
    row no longer shows what the obligor's own table above it says
    (``peer_stale``). Both are reported, neither blocks. A caller that gives no
    ``platform_content`` has no comparison to hold them to, and ``peer_changed``
    is empty.

    ## Why this exists at SIGN-OFF specifically

    The accept path (ADR-0024) checks what the MODEL proposes. It cannot check
    what a person types: autosave fires 1.2 seconds after a keystroke stops, and
    a gateway hop per save is not on. So a figure an analyst typed by hand — a
    total that does not sum, a figure with nothing behind it — reached a signed
    memo with nothing anywhere having looked at it.

    Sign-off is the one moment where a single pass over the whole memo is both
    cheap and exactly right: it happens once, the text is final, and the person
    doing it is the person accountable for what it says.

    ## What blocks and what does not

    Same line as the accept path, for the same reason. A stated total its own
    printed constituents contradict is false on the page and blocks sign-off.
    Everything else — a section that no longer matches its declared shape, a
    figure matching no extracted fact — is REPORTED and recorded on the memo. A
    contract can legitimately be narrower than what a section now needs, and a
    figure can legitimately come from a source the extractor missed; a platform
    that refuses to let a credit committee sign its own memo over either of those
    has stopped being a tool.

    Nothing here blocks when the checks could not RUN. `unassessed` names those
    sections, and `assessed` is False if any of them could not be read — so the
    memo records that its sign-off was not fully checked rather than implying it
    was.
    """
    checked: list[str] = []
    unassessed: list[str] = []
    blocking: list[dict] = []
    findings: list[dict] = []

    for section in sections:
        if section.get("source") not in UNVERIFIED_SOURCES:
            continue
        code = section.get("section_code") or ""
        content = section.get("content") or ""
        # The baseline is empty: at sign-off the question is not "what did this
        # edit introduce" but "what does this section now SAY", so every figure in
        # it is in scope rather than only the ones some revision added.
        reference = section.get("platform_content")
        verdict = verify_revision("", content, evidence_for(code),
                                  peer_reference=reference or "")
        peer_changed = verdict["peer_figures_changed"] if reference is not None else []
        peer_stale = peers.stale_comparisons(content)
        if not verdict["assessed"]:
            unassessed.append(code)
            if peer_changed or peer_stale:
                findings.append({"section_code": code, "name": section.get("name") or code,
                                 "source": section.get("source"), "arithmetic": [],
                                 "structure_violations": [], "untraceable": [],
                                 "peer_changed": peer_changed, "peer_stale": peer_stale})
            continue
        checked.append(code)
        row = {"section_code": code, "name": section.get("name") or code,
               "source": section.get("source"),
               "arithmetic": verdict["arithmetic"],
               "structure_violations": [v for v in
                                        (verdict["structure"] or {}).get("violations", [])
                                        if v not in verdict["arithmetic"]],
               "untraceable": verdict["introduced_untraceable"],
               "peer_changed": peer_changed, "peer_stale": peer_stale}
        if row["arithmetic"]:
            blocking.append(row)
        if (row["arithmetic"] or row["structure_violations"] or row["untraceable"]
                or peer_changed or peer_stale):
            findings.append(row)

    return {"assessed": not unassessed, "checked": checked, "unassessed": unassessed,
            "blocking": blocking, "findings": findings}


#: Source of the version the platform writes onto the Data Gaps annexure at
#: sign-off. Not `generated` — that means the pipeline drafted it, and this text
#: was produced deterministically from the sweep long afterwards; not `manual` —
#: no person typed it, and the sweep must not then try to verify its own output.
AMENDMENT_SOURCE = "sign_off_amendment"

AMENDMENT_NAME = "Amended at sign-off"


def build_annexure_amendment(report: dict) -> str:
    """What the Data Gaps annexure must say once the memo has been edited.

    ## The contradiction this closes

    The annexure (FR-D05) is a generation-time snapshot: it discloses the inputs
    the RUN did not have, including figures the drafter could not trace. It is
    never editable, and it is never recomputed.

    So a memo could be signed asserting figures that the same memo's annexure
    said were unavailable. Not a wrong statement about the run — a statement that
    had stopped describing the document it sits in. A reviewer checking one part
    of the memo against another found it arguing with itself, which is worse than
    a plain error: it costs the reader their reason to trust any of it.

    ## What is appended, and what is not

    Appended: the figures the sweep found in text added after drafting, and the
    edited sections it could not re-check. Both are the annexure's own subject —
    *what this memo does not have behind it*.

    NOT appended: structural findings. A table that no longer matches its declared
    shape is a formatting matter, and putting it here would make the annexure
    about two things and dilute the one thing a reviewer reads it for. Those stay
    on `Cam.verification` and in the sign-off dialog.

    Returns "" when there is nothing to add, and the annexure then stays exactly
    as the run wrote it.
    """
    blocks: list[str] = []

    added = [(row["name"], row["untraceable"]) for row in report.get("findings") or []
             if row.get("untraceable")]
    if added:
        blocks.append(
            "**Figures added after this draft was written (verify before relying on "
            "them):**\n"
            + "\n".join(f"- {name}: {', '.join(figures)}" for name, figures in added)
            + "\n\nThe disclosures above describe the documents this draft was written "
              "from. These figures were added to the memo afterwards — typed by an "
              "analyst, or accepted from an assistant's proposal — and match no fact "
              "extracted from those documents. They may come from a source the "
              "extraction did not reach. Nothing above accounts for them.")

    changed = [(row["name"], row["peer_changed"]) for row in report.get("findings") or []
               if row.get("peer_changed")]
    if changed:
        blocks.append(
            "**Figures changed by hand in a portfolio peer comparison:**\n"
            + "\n".join(f"- {name}: {', '.join(figures)}" for name, figures in changed)
            + "\n\nThe platform set these comparisons beside the obligor from the peers' "
              "signed memos. These figures are not the ones it set there, and nothing "
              "traces them to a signed memo.")
    stale = [(row["name"], entry) for row in report.get("findings") or []
             for entry in row.get("peer_stale") or []]
    if stale:
        blocks.append(
            "**Portfolio peer comparisons the obligor's own table no longer matches:**\n"
            + "\n".join(f"- {name}, {entry['party_name']}: {', '.join(entry['measures'])}"
                         for name, entry in stale)
            + "\n\nThe table above the comparison was changed after it was written, and "
              "the comparison still shows the figures it had then.")

    unassessed = report.get("unassessed") or []
    if unassessed:
        blocks.append(
            "**Sections edited after drafting that could not be re-checked at "
            "sign-off:**\n"
            + "\n".join(f"- `{code}`" for code in unassessed)
            + "\n\nThe check that reads a section's declared format and its extracted "
              "facts was unavailable when this memo was signed. Their text is neither "
              "verified nor known to be wrong.")

    if not blocks:
        return ""
    return ("\n\n---\n\n*Amended at sign-off. The disclosures above were written when "
            "this memo was drafted; what follows was added when it was signed, and "
            "describes the memo as signed.*\n\n" + "\n\n".join(blocks))


def sweep_blocking_reason(report: dict) -> str | None:
    """Why this memo cannot be signed, or None.

    Names the sections rather than summarising a count: "one section states a
    total its own figures contradict" tells the signer there is a problem and not
    where it is, and they cannot act on the first without the second.
    """
    blocking = report.get("blocking") or []
    if not blocking:
        return None
    parts = [f"{row['name']}: " + "; ".join(row["arithmetic"]) for row in blocking]
    return ("this memo states totals its own figures contradict, so it cannot be "
            "signed as it stands — " + " · ".join(parts))


def blocking_reason(verdict: dict) -> str | None:
    """The one finding a revision is refused for, or None.

    Only arithmetic. A missing mandated row, wrong decimal places or an
    untraceable figure are all recorded and none of them is refused: a contract
    can legitimately be narrower than what the bank now wants a section to say,
    and a figure can legitimately come from a source the extractor missed.
    Refusing on those would make the assistant unusable on exactly the sections
    whose contracts are strictest — and a platform that blocks a credit officer's
    edit because a deterministic check disagreed with it has overruled the person
    accountable for the memo.

    A total that contradicts the constituents printed beside it is different in
    kind. It is not a disagreement; it is false on the page.
    """
    problems = verdict.get("arithmetic") or []
    if not problems:
        return None
    return ("this revision states a total its own figures contradict — "
            + "; ".join(problems)
            + ". Ask again so the assistant recomputes it, or reject this one.")
