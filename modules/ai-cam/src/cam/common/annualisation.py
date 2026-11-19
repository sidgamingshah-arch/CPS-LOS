"""The bank's annualisation rule, in one place.

"Any ratio which is a combination of profit and loss and balance sheet item has
to be annualised."  Two parties need that rule and they must not disagree: the
master-config validator (which decides whether a KPI definition is coherent) and
the orchestration worker (which writes the instruction the model actually
follows).  It lived in both, and the two copies had drifted — the worker told the
model to annualise the already-annual side of a trailing-twelve-month ratio while
the KPI's own prose said the opposite.  A rule that reaches the prompt from one
service and is validated in another has to be defined once.

Every side of a ratio is declared as one of four natures:

``flow``
    a profit-and-loss or cash-flow amount for the accounting period — revenue,
    EBITDA, interest, tonnes sold.  This is the only nature that scales with the
    length of the period, and therefore the only one that is ever annualised.
``flow_annual``
    a period measure the definition already states annually — trailing
    twelve-month revenue, rated annual capacity.  Scaling it would double count.
``stock``
    a balance at the reporting date — debt, inventory, equity, a valuation, a
    headcount, a room count.  It does not scale with the period.
``schedule``
    a contractual amount for a stated window — a repayment schedule, a charter
    commitment.  Like a stock it does not scale with the period, and unlike a
    stock it is not a balance; the distinction matters because pairing a
    six-month cash flow with a twelve-month repayment schedule prints a covenant
    breach that did not happen.
"""

from typing import Literal

Measure = Literal["flow", "flow_annual", "stock", "schedule"]

# Kept for documentation and for anything that wants to reason about the
# vocabulary; the rule itself needs neither, because it turns on ``flow`` alone.
PERIOD_MEASURES = frozenset({"flow", "flow_annual"})
FIXED_MEASURES = frozenset({"stock", "schedule"})

_WHY = {
    "stock": "a period measure over a point-in-time balance",
    "schedule": "a period measure over a contractual amount for a fixed window",
    "flow_annual": "an interim flow against a figure already stated annually",
}


def annualisation_side(numerator: str | None, denominator: str | None) -> str | None:
    """Which side of a ratio must be scaled to a year on an interim period.

    Returns ``"numerator"``, ``"denominator"`` or ``None``.  The whole rule is
    that a side is annualised when it is a ``flow`` and the other side is not,
    which yields every case the bank cares about:

    * ``flow``/``flow`` cancels — scaling one side alone is a real error, turning
      a 4.05x interest cover into 8.10x;
    * ``flow`` against a ``stock`` is the bank's stated rule (leverage, days);
    * ``flow`` against a ``schedule`` is the same mismatch in a costlier form;
    * ``flow`` against a ``flow_annual`` is the mirror case — six months of
      throughput read against rated annual capacity halves utilisation;
    * nothing else has a ``flow`` to scale.

    A side declared ``None`` means the metric is a level rather than a ratio, and
    the format prints levels as reported.
    """
    if not numerator or not denominator or numerator == denominator:
        return None
    if numerator == "flow":
        return "numerator"
    if denominator == "flow":
        return "denominator"
    return None


def annualisation_instruction(numerator: str | None, denominator: str | None) -> str:
    """The imperative the section prompt carries, or "" where none applies.

    Derived rather than authored per metric, so the instruction can never
    contradict the definition sitting beside it.
    """
    side = annualisation_side(numerator, denominator)
    if not side:
        return ""
    other = denominator if side == "numerator" else numerator
    why = _WHY.get(other or "", "a period measure against one that does not scale")
    return (f" [interim periods: ANNUALISE the {side} — this ratio puts {why}; "
            f"state it as annualised]")
