"""Confirmation: the human gate between a proposal and the engine.

Extraction proposes; an analyst confirms against the cited page. That is two
distinct actors by construction, so the two-eyes property does not need a rule.

Confirmation is where financial_line rows are written and where proposed values
become canonical minor units. An analyst may correct a value; both the proposed and
the corrected figure are retained, which is what makes extraction accuracy
measurable per account code and statement format.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence

from rating_engine.models import ParameterAnswer, ParamState, Parameter

from .contract import ConfirmedLine, Period, ProposedSubmission
from .normalise import to_canonical
from .ratios import Resolution, ResolutionOutcome, resolve_numeric_parameter


@dataclass
class Confirmation:
    submission_id: str
    confirmed_by: str
    lines: List[ConfirmedLine] = field(default_factory=list)
    corrections: List[str] = field(default_factory=list)

    def values(self, period_end: str) -> Dict[str, Optional[int]]:
        """account_code -> canonical minor units, for one period."""
        return {ln.account_code: ln.canonical_value
                for ln in self.lines if ln.period_end == period_end}


def confirm_submission(
    submission: ProposedSubmission,
    confirmed_by: str,
    corrections: Optional[Mapping[str, Mapping[str, float]]] = None,
) -> Confirmation:
    """Write confirmed lines. `corrections` is {period_end: {account_code: value}}."""
    corrections = corrections or {}
    result = Confirmation(submission.submission_id, confirmed_by)

    for period in submission.periods:
        period_fixes = corrections.get(period.period_end, {})
        for line in period.lines:
            proposed = line.value
            final = period_fixes.get(line.account_code, proposed)
            corrected_by = confirmed_by if line.account_code in period_fixes else None
            if corrected_by:
                result.corrections.append(
                    "%s %s: %s -> %s" % (period.period_end, line.account_code,
                                         proposed, final))
            result.lines.append(ConfirmedLine(
                account_code=line.account_code,
                period_start=period.period_start, period_end=period.period_end,
                period_type=period.period_type, basis=period.basis,
                audit_status=period.audit_status,
                canonical_value=to_canonical(final, period.scale, period.currency),
                canonical_currency=period.currency.upper(),
                declared_scale=period.scale,
                declaration_source=period.declaration_source,
                source_ref_id=line.source_ref_id,
                not_reported_reason=line.not_reported_reason,
                proposed_value=proposed, corrected_by=corrected_by))
    return result


def numeric_answers(
    parameters: Sequence[Parameter],
    values: Mapping[str, Optional[int]],
) -> Dict[str, ParameterAnswer]:
    """Resolve every numeric parameter, or leave it insufficient_evidence.

    There is no fallback option code and no path from an absent account to a score.
    """
    answers: Dict[str, ParameterAnswer] = {}
    for param in parameters:
        if param.kind.value != "numeric_derived":
            continue
        resolution = resolve_numeric_parameter(param, values)
        answers[param.parameter_code] = ParameterAnswer(
            state=resolution.state, option_code=resolution.option_code,
            source="engine")
    return answers


def rule_variables_from(
    confirmation: "Confirmation",
    period_end: str,
    assessment_date: str,
) -> Dict[str, Any]:
    """Rule-pipeline variables that come from the confirmed financials.

    Account codes are exposed lowercased, so a rule predicate can read any
    confirmed account (`tangible_net_worth < 0`). Values stay in canonical minor
    units -- rules compare against thresholds, and sign and ordering are preserved.

    `months_since_period_end` is computed HERE, at the I/O boundary, and passed to
    the engine as an integer. The engine must not read a clock: a calendar-dependent
    cap would make the replay test drift, with the same case recomputing to a
    different grade next quarter.
    """
    out: Dict[str, Any] = {}
    for line in confirmation.lines:
        if line.period_end != period_end or not line.reported:
            continue
        out[line.account_code.lower()] = line.canonical_value
    out["months_since_period_end"] = _months_between(period_end, assessment_date)
    return out


def _months_between(start_iso: str, end_iso: str) -> int:
    sy, sm = int(start_iso[0:4]), int(start_iso[5:7])
    ey, em = int(end_iso[0:4]), int(end_iso[5:7])
    return (ey - sy) * 12 + (em - sm)


def numeric_derivations(
    parameters: Sequence[Parameter],
    values: Mapping[str, Optional[int]],
) -> Dict[str, Resolution]:
    """The full derivation for each numeric parameter, for the audit trail and UI."""
    return {p.parameter_code: resolve_numeric_parameter(p, values)
            for p in parameters if p.kind.value == "numeric_derived"}
