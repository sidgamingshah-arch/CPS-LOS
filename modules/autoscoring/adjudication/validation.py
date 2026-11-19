"""Validation for Call C output.

Same posture as the Call B chain: every check is code-side, and the chain can only
DROP a finding, never add one or strengthen one. A model cannot invent a parameter,
cite evidence that is not in the case, escalate its own severity past what the
schema allows, or smuggle an answer through a field that should not exist.
"""
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .models import Finding, FindingKind, Severity

# Anything that would amount to proposing an answer. Present as a check rather than
# a comment because the schema is advisory to the model and enforced only here.
FORBIDDEN_KEYS = frozenset({
    "option", "option_code", "recommended_option", "recommendation", "score",
    "recommended_score", "rating", "final_grade", "grade", "notches",
    "suggested_option", "answer",
})

MAX_FINDINGS = 25
MAX_TEXT = 2000


def validate_findings(
    payload: Optional[Mapping[str, Any]],
    valid_parameters: Sequence[str],
    valid_evidence_ids: Sequence[str],
) -> Dict[str, Any]:
    """Returns {findings, notes, dropped}. `dropped` explains every rejection."""
    findings: List[Finding] = []
    notes: List[str] = []
    dropped: List[str] = []

    if not isinstance(payload, Mapping):
        return {"findings": [], "notes": [],
                "dropped": ["no usable payload from the model"]}

    parameters = set(valid_parameters)
    evidence = set(valid_evidence_ids)

    for note in payload.get("notes") or ():
        if isinstance(note, str) and note.strip():
            notes.append(note.strip()[:MAX_TEXT])

    raw_findings = payload.get("findings")
    if not isinstance(raw_findings, list):
        return {"findings": [], "notes": notes,
                "dropped": ["`findings` was not a list"]}

    for index, raw in enumerate(raw_findings):
        if len(findings) >= MAX_FINDINGS:
            dropped.append("findings beyond %d were ignored" % MAX_FINDINGS)
            break
        if not isinstance(raw, Mapping):
            dropped.append("finding %d was not an object" % index)
            continue

        # -- a model must not propose an answer, in any field ---------------
        offending = sorted(set(raw) & FORBIDDEN_KEYS)
        if offending:
            dropped.append(
                "finding %d carried %s, which would amount to proposing an answer"
                % (index, ", ".join(offending)))
            continue

        summary = str(raw.get("summary") or "").strip()
        detail = str(raw.get("detail") or "").strip()
        if not summary:
            dropped.append("finding %d had no summary" % index)
            continue

        try:
            severity = Severity(str(raw.get("severity")))
        except ValueError:
            dropped.append("finding %d had severity %r, which is not one of %s"
                           % (index, raw.get("severity"),
                              [s.value for s in Severity]))
            continue

        named = [p for p in (raw.get("parameters") or ()) if isinstance(p, str)]
        known = [p for p in named if p in parameters]
        unknown = [p for p in named if p not in parameters]
        if not known:
            dropped.append(
                "finding %d named no parameter this model version has (%s)"
                % (index, ", ".join(named) or "none"))
            continue
        if unknown:
            dropped.append("finding %d also named unknown parameter(s) %s, which "
                           "were removed" % (index, ", ".join(unknown)))

        cited = [e for e in (raw.get("evidence_ids") or ()) if isinstance(e, str)]
        real = [e for e in cited if e in evidence]
        fabricated = [e for e in cited if e not in evidence]
        if fabricated:
            dropped.append("finding %d cited %s, which are not in this case; "
                           "removed" % (index, ", ".join(sorted(fabricated))))

        findings.append(Finding(
            kind=FindingKind.NARRATIVE_INCOHERENCE, severity=severity,
            summary=summary[:MAX_TEXT], detail=detail[:MAX_TEXT],
            parameters=tuple(dict.fromkeys(known)),
            evidence_ids=tuple(dict.fromkeys(real)), source="model"))

    return {"findings": findings, "notes": notes, "dropped": dropped}
