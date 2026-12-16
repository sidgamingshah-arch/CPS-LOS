"""Normalisation to canonical minor units.

This is the control that actually stops the 100x error. Declaring the scale is not
enough: an honestly-extracted `scale: 1000` against thresholds written in lakhs is
still wrong by 100x. So no consumer ever reads the declared value -- everything
downstream reads canonical_value, in minor units of the canonical currency.

Integer minor units, not floats: money compared with float arithmetic eventually
produces a band boundary that flips on a rounding error.
"""
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

MINOR_UNITS = {"INR": 100, "USD": 100, "EUR": 100, "GBP": 100, "JPY": 1}


class CurrencyError(Exception):
    pass


def minor_unit_factor(currency: str) -> int:
    try:
        return MINOR_UNITS[currency.upper()]
    except KeyError:
        raise CurrencyError(
            "currency %r has no declared minor-unit factor; add it deliberately "
            "rather than assuming 100" % currency)


def to_canonical(value: Optional[float], scale: float, currency: str) -> Optional[int]:
    """Declared value x scale -> integer minor units. None passes through."""
    if value is None:
        return None
    factor = minor_unit_factor(currency)
    exact = (Decimal(str(value)) * Decimal(str(scale)) * Decimal(factor))
    return int(exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_canonical(minor: Optional[int], currency: str) -> Optional[Decimal]:
    """Back to major units, for display only."""
    if minor is None:
        return None
    return Decimal(minor) / Decimal(minor_unit_factor(currency))
