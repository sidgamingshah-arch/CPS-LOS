"""Placeholder/variable framework for prompt and template text (FR-A04).

Syntax: ``{{name}}`` for scalar case variables, ``{{doc:<doctype_code>}}`` to
reference a mapped document's content, ``{{industry_kpis}}`` for the KPI
injection block (FR-A11). Validated at save time; resolved at generation time.
"""
from __future__ import annotations

import re

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_:.\-]+)\s*\}\}")

# APPEND-ONLY. Adding a scalar is safe; removing one breaks prompts that are
# already published, because placeholder validation runs at save time and the
# failure would only surface at generation.
ALLOWED_SCALARS = {
    "borrower_name", "case_type", "relationship", "industry_name",
    "industry_kpis", "today",
    # Presentation basis, chosen by the analyst when generating (FR-D11): the
    # currency the memo is stated in, and the rates used to reach it. The bank's
    # format prints the rate in its own "<ccy> @ Exchange Rate" row, so the rate
    # is memo content, not just a conversion input.
    "presentation_currency", "exchange_rates",
    # Structure and third-party support, declared at intake (FR-C01a). The
    # last one matters most: where repayment depends wholly on a guarantor or
    # insurer, the obligor's own cover ratios are not the repayment test, and a
    # prompt has to be able to say so.
    "structured_transaction", "guarantors", "insurers",
    "repayment_support_dependent",
    # WHO the current block is about (FR-D12). On a per-entity section this is the
    # party whose block is being drafted — which on a support-dependent facility is
    # a guarantor, not the borrower. Deliberately separate from {{borrower_name}}:
    # that one keeps meaning the transaction's borrower, so the 26 authored prompts
    # do not change meaning under them. Falls back to the borrower where a section
    # has no single subject, so a prompt can use it unconditionally.
    # ... and WHAT that party is to the transaction: obligor, guarantor or
    # insurer / ECA. A per-entity section is drafted once per party, and a
    # guarantor's block must not read like an obligor's.
    "subject_name", "subject_role",
    # WHERE THE TRANSACTION IS EXPOSED. One scalar for what is one intake field:
    # rendered as upper-case country codes, which is the register a credit memo
    # uses, and `none stated` where the analyst declared none.
    "exposure_countries",
}


def find_placeholders(text: str) -> list[str]:
    return PLACEHOLDER_RE.findall(text or "")


def validate_placeholders(text: str, known_doctype_codes: set[str] | None = None) -> list[str]:
    """Return a list of error strings (empty = valid)."""
    errors: list[str] = []
    for token in find_placeholders(text):
        if token in ALLOWED_SCALARS:
            continue
        if token.startswith("doc:"):
            code = token[4:]
            if known_doctype_codes is not None and code not in known_doctype_codes:
                errors.append(f"unknown document type in placeholder '{{{{{token}}}}}'")
            continue
        errors.append(f"unknown placeholder '{{{{{token}}}}}'")
    return errors


def resolve_placeholders(text: str, mapping: dict[str, str]) -> tuple[str, list[str]]:
    """Substitute known placeholders; return (resolved_text, missing_tokens).

    ``doc:`` placeholders are substituted with a short reference marker — the
    actual document content travels separately as structured grounding blocks
    (never inlined into instructions; NFR-09).
    """
    missing: list[str] = []

    def sub(match: re.Match) -> str:
        token = match.group(1)
        if token in mapping:
            return mapping[token]
        if token.startswith("doc:"):
            return f"[see attached document: {token[4:]}]"
        missing.append(token)
        return "[not available]"

    return PLACEHOLDER_RE.sub(sub, text or ""), missing
