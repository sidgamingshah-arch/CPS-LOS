"""Canonical chart of accounts.

A methodology asset, not an engineering one: the methodology owner reviews it and
it is versioned. Kept deliberately small -- the accounts a rating model actually
reads, not a full Ind AS chart.

`sign` is the expected sign of a well-formed value and is what catches a debit
extracted as a credit. None means either sign is legitimate (profit can be a loss).
"""
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class Statement(str, Enum):
    BALANCE_SHEET = "balance_sheet"
    PROFIT_AND_LOSS = "profit_and_loss"
    CASH_FLOW = "cash_flow"


@dataclass(frozen=True)
class Account:
    code: str
    label: str
    statement: Statement
    sign: Optional[int]     # +1 expected positive, -1 expected negative, None either


def _a(code, label, statement, sign=1):
    return Account(code, label, statement, sign)


ACCOUNTS = {a.code: a for a in [
    # balance sheet
    _a("TOTAL_ASSETS", "Total assets", Statement.BALANCE_SHEET),
    _a("TOTAL_LIABILITIES", "Total liabilities", Statement.BALANCE_SHEET),
    _a("TOTAL_EQUITY", "Total equity", Statement.BALANCE_SHEET, None),
    _a("TANGIBLE_NET_WORTH", "Tangible net worth", Statement.BALANCE_SHEET, None),
    _a("INTANGIBLES", "Intangible assets", Statement.BALANCE_SHEET),
    _a("TOTAL_DEBT", "Total borrowings", Statement.BALANCE_SHEET),
    _a("SHORT_TERM_DEBT", "Short-term borrowings", Statement.BALANCE_SHEET),
    _a("CURRENT_ASSETS", "Current assets", Statement.BALANCE_SHEET),
    _a("CURRENT_LIABILITIES", "Current liabilities", Statement.BALANCE_SHEET),
    _a("CASH_AND_EQUIVALENTS", "Cash and cash equivalents", Statement.BALANCE_SHEET),
    # profit and loss
    _a("REVENUE", "Revenue from operations", Statement.PROFIT_AND_LOSS),
    _a("EBITDA", "EBITDA", Statement.PROFIT_AND_LOSS, None),
    _a("EBIT", "EBIT", Statement.PROFIT_AND_LOSS, None),
    _a("INTEREST_EXPENSE", "Finance costs", Statement.PROFIT_AND_LOSS),
    _a("DEPRECIATION", "Depreciation and amortisation", Statement.PROFIT_AND_LOSS),
    _a("PROFIT_AFTER_TAX", "Profit after tax", Statement.PROFIT_AND_LOSS, None),
    # cash flow
    _a("CASH_FROM_OPERATIONS", "Net cash from operating activities",
       Statement.CASH_FLOW, None),
    _a("SCHEDULED_DEBT_REPAYMENT", "Scheduled repayment of borrowings",
       Statement.CASH_FLOW),
]}


def account(code: str) -> Account:
    return ACCOUNTS[code]


def is_known(code: str) -> bool:
    return code in ACCOUNTS
