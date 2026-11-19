"""Call C: case-scoped adjudication.

Calls A and B look at one document and one parameter. Neither can see that
"management quality: strong" is sitting next to "governance: material concerns",
because nothing in a per-parameter pipeline ever holds the whole scorecard.

Two rules shape this package.

CALL C FLAGS; IT NEVER ANSWERS. A finding cannot change an option code, a state or
a score. If it could, Call C would be a second scoring authority and the plan's
central claim -- the configured model determines the score -- would stop being
true. Findings are routing signals: they force review on the parameters they name
and the analyst decides.

DETERMINISTIC CHECKS RUN FIRST, AND SOME RUN INSTEAD. §1.1's argument for an
evidence ledger was that cross-parameter contradiction detection becomes a query.
Anything a rule can express is a rule: config-declared coherence rules evaluated by
the same AST evaluator the rating engine uses, plus shared-evidence polarity
conflicts and stale-only citations. The model is asked only for the incoherence a
rule cannot state.
"""
from .models import (
    AdjudicationResult, Finding, FindingKind, Severity, findings_by_parameter,
)
from .checks import run_checks
from .prompts import ADJUDICATION_SYSTEM_PROMPT, RESPONSE_SCHEMA, render_prompt
from .validation import validate_findings
from .runner import adjudicate

__all__ = [
    "AdjudicationResult", "Finding", "FindingKind", "Severity",
    "findings_by_parameter", "run_checks", "ADJUDICATION_SYSTEM_PROMPT",
    "RESPONSE_SCHEMA", "render_prompt", "validate_findings", "adjudicate",
]
