"""The CREDIT APPLICATION - FULL REVIEW format, loaded from ``seed/``.

Two things come from the seed data and are joined here:

  seed/prompts/<section_code>.md   what to write for that section — the authored
                                   prompt, as editable Markdown
  seed/sections.json               what it may read and how it renders
  seed/template.json              the document: which sections, in what order,
                                   under which PART heading, and what each
                                   depends on

They are separate files because they change for different reasons and by
different hands: a credit-policy team rewords a prompt; a format owner reorders
the document. Joining them here means neither can drift out of the other's sight
— a section in the template with no prompt, or a prompt no template uses, stops
the seeder rather than shipping a format with a hole in it.

`required_doc_types` is NOT authored on the template. The documents a full review
cannot be written without are marked `critical` on the bank's own document list
in seed/doctypes.json, and read from there — so the required set is always a
subset of the documents the bank actually has.
"""
from __future__ import annotations

from .content import (CRITICAL_DOCTYPES, DOCTYPES, SEED, SeedError, _json,
                      _text)

_TEMPLATE = _json("template.json")
_SECTIONS = _json("sections.json")

# ------------------------------------------------------------ prompt masters
# One per section of the format: the section's own instructions, the document
# types it is allowed to read, whether it takes the industry metric framework,
# external context or the obligor's negotiated RAC parameters, and WHICH CHECKS
# it gets — the critics are per section, because one materiality question asked
# of a business assessment and of an eight-row mandated table serves neither.
SECTIONS: list[dict] = []
for _s in _SECTIONS:
    _code = _s["section_code"]
    _entry = {
        "section_code": _code,
        "section_name": _s["section_name"],
        "prompt_text": _text(f"prompts/{_code}.md"),
        "source_doc_types": sorted(set(_s.get("source_doc_types") or [])),
        "uses_industry_kpis": bool(_s.get("uses_industry_kpis")),
        "uses_external_context": bool(_s.get("uses_external_context")),
        "external_queries": list(_s.get("external_queries") or []),
        "uses_rac_parameters": bool(_s.get("uses_rac_parameters")),
        "rendering_hints": _s.get("rendering_hints", ""),
    }
    if _s.get("checks"):
        _entry["checks"] = _s["checks"]
    SECTIONS.append(_entry)

# ----------------------------------------------------------------- the format
# ONE template. The bank runs a single CREDIT APPLICATION - FULL REVIEW document,
# so `any` on both dimensions is the truthful configuration: three copies of the
# same sections differing only in a name and a required-documents list was
# dimensioning for its own sake, and it meant a segment added through the code
# list master had no template and could not generate.
TEMPLATES: list[dict] = [{
    "key": _TEMPLATE["key"],
    "payload": {
        "name": _TEMPLATE["name"],
        "segment": _TEMPLATE["segment"],
        "relationship": _TEMPLATE["relationship"],
        # this one format serves every product in the segment
        "products": list(_TEMPLATE.get("products") or []),
        "template_instructions": _TEMPLATE["template_instructions"],
        "generated_sections_part": _TEMPLATE["generated_sections_part"],
        "sections": [dict(row) for row in _TEMPLATE["sections"]],
        # linked from the bank's document list, never typed here
        "required_doc_types": list(CRITICAL_DOCTYPES),
    },
}]

# back-compat single-template handle used by the loader and the seeders
TEMPLATE = TEMPLATES[0]

# --------------------------------------------------------- section subjects
# WHO each section is written about, and whether the parties are covered together
# or one at a time (FR-D12).
#
#   subject=transaction        the deal itself. One commentary, about the
#                              borrower's transaction, whoever ends up repaying it.
#   subject=repayment_source   whoever the memo must actually assess: the
#                              obligors, or — where repayment depends wholly on a
#                              guarantor or insurer — those providers, treated as
#                              the obligors.
#   commentary=per_entity      one labelled block per party in that set, each
#                              grounded ONLY on that party's own documents.
#   commentary=combined        one commentary spanning them all.
#
# This is the bank's judgement, not the platform's, so it is carried on the
# template's own rows in seed/template.json and amended through the masters UI
# under maker-checker. Nothing here is compiled in.
DEFAULT_SUBJECT = ("transaction", "combined")

SECTION_SUBJECTS: dict[str, tuple[str, str]] = {
    row["section_code"]: (row.get("subject") or DEFAULT_SUBJECT[0],
                          row.get("commentary") or DEFAULT_SUBJECT[1])
    for row in TEMPLATE["payload"]["sections"]}


# ---------------------------------------------------------------- invariants
# Sections whose content is composed by the orchestration worker rather than
# drafted by a model, so the agent pipeline (and everything on `checks`) never
# runs for them. Kept here because the seed is what would otherwise silently
# author dead configuration against them.
WORKER_BUILT_SECTIONS = frozenset({"p2_policy_exceptions"})


def _check() -> None:
    """Refuse to load a format that cannot be published.

    Every one of these used to be discoverable only from a 409 out of
    resolve/template, on a section nobody had edited, part-way through a seed.
    """
    prompt_codes = [s["section_code"] for s in SECTIONS]
    row_codes = [row["section_code"] for row in TEMPLATE["payload"]["sections"]]

    duplicates = sorted({c for c in prompt_codes if prompt_codes.count(c) > 1})
    if duplicates:
        raise SeedError(f"sections.json lists these section codes twice: {duplicates}")

    missing_prompt = [c for c in row_codes if c not in prompt_codes]
    if missing_prompt:
        raise SeedError(f"template.json orders sections with no prompt master: "
                        f"{missing_prompt} — add sections.json entries and "
                        f"seed/prompts/<code>.md files")
    unused = [c for c in prompt_codes if c not in row_codes]
    if unused:
        raise SeedError(f"prompt masters that no template section uses: {unused} — "
                        f"add them to template.json's sections or remove them")

    empty = [s["section_code"] for s in SECTIONS if not s["prompt_text"].strip()]
    if empty:
        raise SeedError(f"empty prompt files: {[str(SEED / f'prompts/{c}.md') for c in empty]}")

    dangling = {s["section_code"]: sorted(set(s["source_doc_types"]) - set(DOCTYPES))
                for s in SECTIONS if set(s["source_doc_types"]) - set(DOCTYPES)}
    if dangling:
        raise SeedError(f"sections ground on document types that do not exist: {dangling}")

    orders = [row["order"] for row in TEMPLATE["payload"]["sections"]]
    if orders != sorted(orders) or len(set(orders)) != len(orders):
        raise SeedError(f"template.json section orders are not a strict sequence: {orders}")

    known = set(row_codes)
    bad_deps = {row["section_code"]: sorted(set(row.get("depends_on") or []) - known)
                for row in TEMPLATE["payload"]["sections"]
                if set(row.get("depends_on") or []) - known}
    if bad_deps:
        raise SeedError(f"sections depend on sections the template does not carry: {bad_deps}")

    # ---- the per-section checks. `validate_payload` catches a contract that is
    # internally incoherent; these are the three ways a coherent one can still be
    # pointless, and only the seed knows enough to see them.
    rows = {row["section_code"]: row for row in TEMPLATE["payload"]["sections"]}
    checked = {s["section_code"]: s["checks"] for s in SECTIONS if s.get("checks")}

    # A structural contract on a free-prose section: `fixed_format` is what tells
    # generation the section's shape is mandated, so a contract without it is
    # policing a shape the template never promised.
    loose = sorted(code for code, c in checked.items()
                   if c.get("structure") and not rows[code].get("fixed_format"))
    if loose:
        raise SeedError(f"sections declare a structural contract but are not "
                        f"fixed_format in template.json: {loose}")

    # p2_policy_exceptions is built by the worker (kind='policy'), never drafted by
    # a model, so it never reaches the pipeline that reads `checks`.
    inert = sorted(code for code in checked if code in WORKER_BUILT_SECTIONS)
    if inert:
        raise SeedError(f"sections carry checks but are built deterministically by "
                        f"the worker, so nothing would read them: {inert}")

    # And the reverse: a mandated shape with nobody checking it. Not fatal — a bank
    # may not have written the contract yet — but it must be a deliberate silence,
    # so the codes are listed here and the test suite pins the list.
    unchecked = sorted(code for code, row in rows.items()
                       if row.get("fixed_format") and code not in WORKER_BUILT_SECTIONS
                       and not (checked.get(code) or {}).get("structure"))
    if unchecked:
        raise SeedError(f"fixed_format sections with no structural contract: {unchecked} "
                        f"— add `checks` in sections.json, or list the code in "
                        f"format_prompts.WORKER_BUILT_SECTIONS if a model never writes it")

_check()
