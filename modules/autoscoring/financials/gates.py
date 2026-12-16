"""Ordered ingest gates.

Twelve gates, in a fixed order, each with a declared disposition. A REJECT means
the submission cannot be confirmed. A FLAG means it can, with the finding shown to
the analyst. A BLOCK_PARAMETER means the submission is fine but specific numeric
parameters cannot be resolved -- they become insufficient_evidence rather than
silently scoring.

The ordering matters: schema before arithmetic, arithmetic before plausibility.
There is no point reconciling a balance sheet whose account codes are unknown.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any, Callable, List, Mapping, Optional, Sequence, Set

from .accounts import ACCOUNTS, is_known, account
from .contract import AuditStatus, Basis, DeclarationKind, PeriodType, ProposedSubmission
from .normalise import to_canonical, minor_unit_factor, CurrencyError

# Tolerance for the balance-sheet identity, in minor units, scaled by size.
BS_TOLERANCE_FRACTION = Decimal("0.005")


class Severity(str, Enum):
    REJECT = "reject"
    FLAG = "flag"
    BLOCK_PARAMETER = "block_parameter"


@dataclass(frozen=True)
class Finding:
    gate: str
    severity: Severity
    message: str
    period_end: Optional[str] = None
    accounts: Sequence[str] = ()


@dataclass
class GateContext:
    submission: ProposedSubmission
    case_entity: Mapping[str, Any]
    document_entity_id: Optional[str] = None
    required_accounts: Set[str] = field(default_factory=set)
    expected_basis: Optional[str] = None
    known_source_refs: Set[str] = field(default_factory=set)
    previous_confirmed: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    assessment_date: Optional[str] = None
    formula_month_spans: Mapping[str, int] = field(default_factory=dict)


def run_gates(ctx: GateContext) -> List[Finding]:
    findings: List[Finding] = []
    for gate in _GATES:
        findings.extend(gate(ctx))
        if any(f.severity is Severity.REJECT for f in findings):
            # Stop at the first rejecting gate: later gates assume earlier ones passed.
            break
    return findings


# -- 1: account codes ------------------------------------------------------
def _g1_accounts(ctx):
    out = []
    for p in ctx.submission.periods:
        unknown = [ln.account_code for ln in p.lines if not is_known(ln.account_code)]
        if unknown:
            out.append(Finding("1_account_codes", Severity.REJECT,
                               "unknown account codes: %s" % ", ".join(sorted(unknown)),
                               p.period_end, tuple(sorted(unknown))))
        dupes = _duplicates([ln.account_code for ln in p.lines])
        if dupes:
            out.append(Finding("1_account_codes", Severity.REJECT,
                               "duplicate account codes: %s" % ", ".join(sorted(dupes)),
                               p.period_end, tuple(sorted(dupes))))
    return out


# -- 1a: page anchors ------------------------------------------------------
def _g1a_anchors(ctx):
    out = []
    for p in ctx.submission.periods:
        for ln in p.lines:
            if ln.not_reported_reason:
                continue
            if not ln.source_ref_id:
                out.append(Finding("1a_page_anchor", Severity.REJECT,
                                   "%s has no source_ref_id -- a figure with no page "
                                   "anchor cannot be confirmed" % ln.account_code,
                                   p.period_end, (ln.account_code,)))
            elif ctx.known_source_refs and ln.source_ref_id not in ctx.known_source_refs:
                out.append(Finding("1a_page_anchor", Severity.REJECT,
                                   "%s cites %s, which is not a page of a case document"
                                   % (ln.account_code, ln.source_ref_id),
                                   p.period_end, (ln.account_code,)))
    return out


# -- 2: declarations -------------------------------------------------------
def _g2_declarations(ctx):
    out = []
    for p in ctx.submission.periods:
        try:
            minor_unit_factor(p.currency)
        except CurrencyError as exc:
            out.append(Finding("2_declarations", Severity.REJECT, str(exc), p.period_end))
        if p.scale <= 0:
            out.append(Finding("2_declarations", Severity.REJECT,
                               "scale must be positive, got %r" % p.scale, p.period_end))
        if p.declaration_source.kind is DeclarationKind.HEADER_CITATION:
            if ctx.known_source_refs and \
               p.declaration_source.source_ref_id not in ctx.known_source_refs:
                out.append(Finding("2_declarations", Severity.REJECT,
                                   "declaration cites %s, which is not a page of a case "
                                   "document" % p.declaration_source.source_ref_id,
                                   p.period_end))
    return out


# -- 3: entity match -------------------------------------------------------
def _g3_entity(ctx):
    ref = ctx.submission.entity_ref or {}
    case = ctx.case_entity or {}
    for key in ("reg_no", "legal_name"):
        a, b = ref.get(key), case.get(key)
        if a and b and _norm(a) != _norm(b):
            return [Finding("3_entity", Severity.REJECT,
                            "submission %s %r does not match the case entity %r"
                            % (key, a, b))]
    if not ref.get("reg_no") and not ref.get("legal_name"):
        return [Finding("3_entity", Severity.REJECT,
                        "submission carries no entity reference")]
    return []


# -- 4: value xor reason (parse-time too, re-checked here) ----------------
def _g4_value_xor_reason(ctx):
    out = []
    for p in ctx.submission.periods:
        for ln in p.lines:
            if (ln.value is None) == (ln.not_reported_reason is None):
                out.append(Finding("4_value_xor_reason", Severity.REJECT,
                                   "%s must carry exactly one of value / "
                                   "not_reported_reason" % ln.account_code,
                                   p.period_end, (ln.account_code,)))
    return out


# -- 5: balance-sheet identity --------------------------------------------
def _g5_balance_sheet(ctx):
    out = []
    for p in ctx.submission.periods:
        vals = {}
        for code in ("TOTAL_ASSETS", "TOTAL_LIABILITIES", "TOTAL_EQUITY"):
            ln = p.line(code)
            if ln is None or not ln.reported:
                vals = None
                break
            vals[code] = to_canonical(ln.value, p.scale, p.currency)
        if not vals:
            continue
        lhs = vals["TOTAL_ASSETS"]
        rhs = vals["TOTAL_LIABILITIES"] + vals["TOTAL_EQUITY"]
        tol = int(Decimal(abs(lhs)) * BS_TOLERANCE_FRACTION) + minor_unit_factor(p.currency)
        if abs(lhs - rhs) > tol:
            out.append(Finding(
                "5_balance_sheet", Severity.REJECT,
                "assets %d != liabilities + equity %d (difference %d minor units, "
                "tolerance %d)" % (lhs, rhs, lhs - rhs, tol), p.period_end,
                ("TOTAL_ASSETS", "TOTAL_LIABILITIES", "TOTAL_EQUITY")))
    return out


# -- 6: sign checks --------------------------------------------------------
def _g6_signs(ctx):
    out = []
    for p in ctx.submission.periods:
        wrong = []
        for ln in p.lines:
            if not ln.reported:
                continue
            expected = account(ln.account_code).sign
            if expected is None or ln.value == 0:
                continue
            if (ln.value > 0) != (expected > 0):
                wrong.append(ln.account_code)
        if wrong:
            out.append(Finding("6_signs", Severity.FLAG,
                               "unexpected sign on: %s" % ", ".join(sorted(wrong)),
                               p.period_end, tuple(sorted(wrong))))
    return out


# -- 7: consolidation basis ------------------------------------------------
def _g7_basis(ctx):
    """Reports which basis was selected. It no longer rejects.

    This gate used to reject any period whose basis differed from the one the
    model declared, which meant a borrower whose statements only came standalone
    could not be rated at all. The rule is now: consolidated when both are
    available, otherwise whichever one is -- so the model's declaration is a
    preference, and disagreeing with it is worth an analyst's attention rather
    than a refusal.

    Both facts are flagged rather than one, because each is a different thing
    for a reviewer to know: that a choice was made between two columns, and that
    the choice differs from what the methodology asked for.
    """
    submission = ctx.submission
    chosen = submission.select_basis()
    if chosen is None:
        return []

    out = []
    if len(submission.bases) > 1:
        out.append(Finding(
            "7_basis", Severity.FLAG,
            "the statements carry both %s columns; %s was taken, and the other "
            "periods are excluded from scoring"
            % (" and ".join(b.value for b in submission.bases), chosen.value),
            submission.latest.period_end))

    if ctx.expected_basis and chosen.value != ctx.expected_basis:
        out.append(Finding(
            "7_basis", Severity.FLAG,
            "the model declares %s but only %s is available, so %s was used"
            % (ctx.expected_basis, chosen.value, chosen.value),
            submission.latest.period_end))

    # A period on the discarded basis contributes nothing, so say so once rather
    # than letting a figure quietly not appear.
    discarded = [p for p in submission.periods if p.basis is not chosen]
    if discarded:
        out.append(Finding(
            "7_basis", Severity.FLAG,
            "%d period(s) on the %s basis are not used"
            % (len(discarded),
               ", ".join(sorted({p.basis.value for p in discarded}))),
            submission.latest.period_end))
    return out


# -- 8: period duration ----------------------------------------------------
def _g8_period_duration(ctx):
    out = []
    for p in ctx.submission.periods:
        months = p.months
        if p.period_type is PeriodType.ANNUAL and months != 12:
            out.append(Finding("8_period_duration", Severity.REJECT,
                               "declared annual but spans %d months -- a part-year P&L "
                               "against a period-end balance sheet distorts every flow "
                               "ratio" % months, p.period_end))
        if months <= 0:
            out.append(Finding("8_period_duration", Severity.REJECT,
                               "period_end is not after period_start", p.period_end))
    for formula, span in (ctx.formula_month_spans or {}).items():
        latest = ctx.submission.latest
        if span == 12 and latest.months != 12:
            out.append(Finding("8_period_duration", Severity.BLOCK_PARAMETER,
                               "formula %s needs a 12-month period; latest is %d months"
                               % (formula, latest.months), latest.period_end))
    return out


# -- 9: prior-period continuity -------------------------------------------
def _g9_continuity(ctx):
    out = []
    for p in ctx.submission.periods:
        prior = (ctx.previous_confirmed or {}).get(p.period_end)
        if not prior:
            continue
        moved = []
        for ln in p.lines:
            if not ln.reported or ln.account_code not in prior:
                continue
            now = to_canonical(ln.value, p.scale, p.currency)
            was = prior[ln.account_code]
            if now != was:
                moved.append("%s %d->%d" % (ln.account_code, was, now))
        if moved and p.audit_status is not AuditStatus.RESTATED:
            out.append(Finding(
                "9_continuity", Severity.FLAG,
                "prior period changed without a restated flag: %s" % "; ".join(moved),
                p.period_end, tuple(m.split()[0] for m in moved)))
    return out


# -- 10: required-account coverage ----------------------------------------
def _g10_coverage(ctx):
    if not ctx.required_accounts:
        return []
    latest = ctx.submission.latest
    absent = []
    for code in sorted(ctx.required_accounts):
        ln = latest.line(code)
        if ln is None or not ln.reported:
            absent.append(code)
    if absent:
        return [Finding("10_coverage", Severity.BLOCK_PARAMETER,
                        "required account(s) not reported: %s -- dependent parameters "
                        "become insufficient_evidence, not zero" % ", ".join(absent),
                        latest.period_end, tuple(absent))]
    return []


# -- 11: staleness ---------------------------------------------------------
def _g11_staleness(ctx):
    if not ctx.assessment_date:
        return []
    latest = ctx.submission.latest
    months = _months_between(latest.period_end, ctx.assessment_date)
    if months is None:
        return []
    if months < 0:
        return [Finding("11_staleness", Severity.REJECT,
                        "period ends after the assessment date", latest.period_end)]
    if months > 18:
        return [Finding("11_staleness", Severity.FLAG,
                        "newest period is %d months before the assessment date"
                        % months, latest.period_end)]
    return []


# -- 12: audit status ------------------------------------------------------
def _g12_audit_status(ctx):
    latest = ctx.submission.latest
    if latest.audit_status in (AuditStatus.PROVISIONAL, AuditStatus.ESTIMATED):
        return [Finding("12_audit_status", Severity.FLAG,
                        "newest period is %s, not audited" % latest.audit_status.value,
                        latest.period_end)]
    return []


_GATES: Sequence[Callable] = (
    _g1_accounts, _g1a_anchors, _g2_declarations, _g3_entity, _g4_value_xor_reason,
    _g5_balance_sheet, _g6_signs, _g7_basis, _g8_period_duration, _g9_continuity,
    _g10_coverage, _g11_staleness, _g12_audit_status,
)


def _duplicates(items):
    seen, dupes = set(), set()
    for i in items:
        if i in seen:
            dupes.add(i)
        seen.add(i)
    return dupes


def _norm(s):
    return "".join(ch for ch in str(s).lower() if ch.isalnum())


def _months_between(start_iso, end_iso):
    try:
        sy, sm, _ = (int(x) for x in start_iso.split("-"))
        ey, em, _ = (int(x) for x in end_iso.split("-"))
    except (ValueError, AttributeError):
        return None
    return (ey - sy) * 12 + (em - sm)
