"""Ratio library and numeric parameter resolution.

Ratios are pure code over confirmed canonical values. No LLM, ever: extraction
proposes operands, a human confirms them, and the arithmetic happens here.

Band lookup lives here rather than in the ingest service on purpose. Mapping a
value to an option code is score-bearing interpretation of frozen config, so it
belongs inside the replay boundary where the golden tests cover it. Ingest
normalises and validates; it does not score.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Callable, Dict, Mapping, Optional, Sequence

from rating_engine.models import Band, ParamState, Parameter


class ResolutionOutcome(str, Enum):
    RESOLVED = "resolved"
    MISSING_OPERAND = "missing_operand"
    DENOMINATOR_ZERO = "denominator_zero"
    NO_BAND = "no_band"


@dataclass(frozen=True)
class Resolution:
    outcome: ResolutionOutcome
    value: Optional[Decimal] = None
    option_code: Optional[str] = None
    operands: Mapping[str, Optional[int]] = None
    detail: str = ""

    @property
    def state(self) -> ParamState:
        return (ParamState.ANSWERED if self.outcome is ResolutionOutcome.RESOLVED
                else ParamState.INSUFFICIENT_EVIDENCE)


class MissingOperand(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class DenominatorZero(Exception):
    pass


class _Operands:
    """Operand accessor that raises rather than defaulting a missing account to 0."""

    def __init__(self, values: Mapping[str, Optional[int]]):
        self._values = values
        self.used: Dict[str, Optional[int]] = {}

    def __call__(self, code: str) -> Decimal:
        if code not in self._values or self._values[code] is None:
            raise MissingOperand(code)
        self.used[code] = self._values[code]
        return Decimal(self._values[code])


def _div(numerator: Decimal, denominator: Decimal) -> Decimal:
    if denominator == 0:
        raise DenominatorZero()
    return numerator / denominator


# -- the ratios -------------------------------------------------------------
def _tol_tnw(get):
    return _div(get("TOTAL_LIABILITIES"), get("TANGIBLE_NET_WORTH"))


def _debt_equity(get):
    return _div(get("TOTAL_DEBT"), get("TOTAL_EQUITY"))


def _current_ratio(get):
    return _div(get("CURRENT_ASSETS"), get("CURRENT_LIABILITIES"))


def _interest_cover(get):
    return _div(get("EBIT"), get("INTEREST_EXPENSE"))


def _dscr(get):
    return _div(get("CASH_FROM_OPERATIONS"),
                get("INTEREST_EXPENSE") + get("SCHEDULED_DEBT_REPAYMENT"))


def _ebitda_margin(get):
    return _div(get("EBITDA"), get("REVENUE")) * Decimal(100)


def _roce(get):
    return _div(get("EBIT"), get("TOTAL_EQUITY") + get("TOTAL_DEBT")) * Decimal(100)


def _debt_ebitda(get):
    return _div(get("TOTAL_DEBT"), get("EBITDA"))


# -- the SME REM's ratios, on DIRECT reported figures -----------------------
# The REM defines each of these over Annexure 1 ADJUSTED figures. Annexure 1
# was never supplied, and on the methodology owner's instruction these are
# computed from the figures AS REPORTED in the statements instead. That makes
# them reproducible and engine-derived rather than model-measured, at the cost
# of not being the REM's adjusted basis -- a difference that is recorded
# against every parameter rather than left implicit, because an adjusted and
# an unadjusted ratio are indistinguishable once they are a number in a band.
def _sme_operating_margin(get):
    """Operating PBITDA / net sales, per cent. Distinct from
    ratio.ebitda_margin_pct only in name and audit trail -- kept separate so a
    later switch to the adjusted basis changes this and not the corporate
    model's ratio."""
    return _div(get("EBITDA"), get("REVENUE")) * Decimal(100)


def _sme_interest_cover(get):
    """Operating PBITDA / interest.

    NOT EBIT-based. The corporate model's ratio.interest_coverage divides EBIT
    by interest; the REM states this one on PBITDA, which is the larger
    numerator and a materially different figure on a
    depreciation-heavy manufacturer. Using the existing ratio here would have
    understated coverage across the whole SME book.
    """
    return _div(get("EBITDA"), get("INTEREST_EXPENSE"))


def _sme_roce(get):
    return _div(get("EBIT"), get("TOTAL_EQUITY") + get("TOTAL_DEBT")) \
        * Decimal(100)


def _sme_debt_tnw(get):
    return _div(get("TOTAL_DEBT"), get("TANGIBLE_NET_WORTH"))


def _sme_nca_debt(get):
    """Net cash accruals / total debt. NCA is PAT plus depreciation -- the
    cash the business generates for repayment, which is why this and interest
    cover can disagree sharply on a borrower with a large depreciation
    charge."""
    return _div(get("PROFIT_AFTER_TAX") + get("DEPRECIATION"),
                get("TOTAL_DEBT"))


# 1 lakh = 100,000 rupees, and canonical values are in MINOR units (paise),
# so a lakh is 10,000,000 canonical units.
CANONICAL_PER_LAKH = Decimal(10_000_000)


def _sme_tangible_net_worth(get):
    """Tangible net worth in LAKHS -- an absolute amount, not a ratio.

    THE UNIT CONVERSION IS THE WHOLE FUNCTION, and leaving it out was a real
    bug caught by running a real case. Every other parameter here is a ratio,
    where the unit cancels and the canonical scale is invisible. This one is
    an absolute amount banded by the REM in LAKHS, while `canonical_value` is
    in minor units -- paise. Returning the account unconverted compared
    18,420,000,000 against a threshold of 4,401 and handed a company with
    Rs 18.4 crore of net worth the BEST band, reserved for Rs 44 crore and
    above. Ten million times out, in the direction that flatters the
    borrower, and invisible on screen because the band label reads
    ">=4401 lakhs" either way.
    """
    return _div(get("TANGIBLE_NET_WORTH"), CANONICAL_PER_LAKH)


def _sme_cash_debt(get):
    return _div(get("CASH_AND_EQUIVALENTS"), get("TOTAL_DEBT")) * Decimal(100)


RATIOS: Dict[str, Callable] = {
    "ratio.total_outside_liabilities_to_tangible_net_worth": _tol_tnw,
    "ratio.debt_to_equity": _debt_equity,
    "ratio.current_ratio": _current_ratio,
    "ratio.interest_coverage": _interest_cover,
    "ratio.dscr": _dscr,
    "ratio.ebitda_margin_pct": _ebitda_margin,
    "ratio.roce_pct": _roce,
    "ratio.debt_to_ebitda": _debt_ebitda,
    # SME REM, on direct reported figures.
    "ratio.sme_operating_margin_pct": _sme_operating_margin,
    "ratio.sme_interest_coverage": _sme_interest_cover,
    "ratio.sme_roce_pct": _sme_roce,
    "ratio.sme_total_debt_to_tangible_net_worth": _sme_debt_tnw,
    "ratio.sme_nca_to_total_debt": _sme_nca_debt,
    "ratio.sme_tangible_net_worth": _sme_tangible_net_worth,
    "ratio.sme_cash_to_debt_pct": _sme_cash_debt,
}

# Flow ratios need a full-year numerator; the gate checks period span for these.
FLOW_RATIOS = frozenset({
    "ratio.interest_coverage", "ratio.dscr", "ratio.ebitda_margin_pct",
    "ratio.roce_pct", "ratio.debt_to_ebitda",
    # A part-year numerator would understate every one of these. NCA-to-debt
    # is a flow over a stock, so it belongs here too; tangible net worth is a
    # pure stock and does not.
    "ratio.sme_operating_margin_pct", "ratio.sme_interest_coverage",
    "ratio.sme_roce_pct", "ratio.sme_nca_to_total_debt",
})


VALUE_PLACES = Decimal("0.0001")


def format_value(value: Optional[Decimal]) -> Optional[str]:
    """Canonical text form of a derived value.

    Used both when persisting a derivation and when replaying it. Going through a
    float would drop trailing zeros, so a stored 12.3420 and a replayed 12.342 would
    compare unequal and the replay test would report drift that is not there.
    """
    if value is None:
        return None
    return str(Decimal(value).quantize(VALUE_PLACES))


def band_for(value: Decimal, bands: Sequence[Band]) -> Optional[str]:
    """First band whose upper bound the value falls within.

    The band decides how its own upper bound closes -- exclusive or inclusive
    -- because the SME REM uses both conventions, sometimes for ratios sitting
    in the same silo. The final band must be open.
    """
    for band in bands:
        if band.contains(value):
            return band.option_code
    return None


def resolve_numeric_parameter(
    parameter: Parameter, values: Mapping[str, Optional[int]]
) -> Resolution:
    """Compute a numeric parameter's option code, or explain why it cannot be."""
    fn = RATIOS.get(parameter.formula)
    if fn is None:
        return Resolution(ResolutionOutcome.MISSING_OPERAND, operands={},
                          detail="unknown formula %r" % parameter.formula)
    operands = _Operands(values)
    try:
        value = fn(operands)
    except MissingOperand as exc:
        return Resolution(ResolutionOutcome.MISSING_OPERAND, operands=operands.used,
                          detail="required account %s is not reported" % exc.code)
    except DenominatorZero:
        return Resolution(ResolutionOutcome.DENOMINATOR_ZERO, operands=operands.used,
                          detail="denominator is zero")
    except (InvalidOperation, ZeroDivisionError) as exc:
        return Resolution(ResolutionOutcome.DENOMINATOR_ZERO, operands=operands.used,
                          detail=str(exc))

    option = band_for(value, parameter.bands)
    if option is None:
        return Resolution(ResolutionOutcome.NO_BAND, value=value,
                          operands=operands.used,
                          detail="value %s falls outside every band" % value)
    return Resolution(ResolutionOutcome.RESOLVED, value=value, option_code=option,
                      operands=operands.used)
