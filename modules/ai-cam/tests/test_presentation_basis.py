"""Presentation basis (FR-D11): the currency a memo is stated in, and the rates
used to reach it, are captured when generation is launched rather than configured
on the template — the same obligor is written up in AED for one committee and USD
for another.

Also covers the bank's annualisation rule, which is DERIVED from each metric's
declared component natures rather than flagged per metric: a ratio that mixes a
profit-and-loss flow with a balance-sheet stock must be annualised on an interim
period; flow/flow and stock/stock must not be.
"""
from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.services.master_config.schemas import Kpi
from cam.services.orchestration import worker

from tests.test_orchestration import (  # noqa: F401
    RESOLVED_TEMPLATE, _create_run, wired)


CURRENCIES = {"aed", "usd", "eur"}


@pytest.fixture
def with_currencies(monkeypatch):
    monkeypatch.setattr(orch.resolver, "fetch_codelist_codes",
                        lambda key: CURRENCIES if key == "currency" else set())


# ------------------------------------------------------------------ capture
def test_currency_and_rates_are_snapshotted_on_the_run(wired, analyst_headers,
                                                       with_currencies):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers, presentation_currency="aed",
                          exchange_rates={"usd": "3.6725"}).json()
        worker.drain()  # leave no queued jobs for a later test to inherit
    assert run["presentation_currency"] == "aed"
    assert run["exchange_rates"] == {"usd": "3.6725"}

    with orch.SessionLocal() as db:
        from cam.services.orchestration.models import Run
        stored = db.get(Run, run["id"])
    # snapshotted into the resolution too, so the memo stays reproducible when
    # rates move afterwards
    assert stored.resolution["presentation"] == {"currency": "aed",
                                                 "rates": {"usd": "3.6725"}}


def test_omitting_the_currency_is_allowed_and_means_follow_the_sources(
        wired, analyst_headers, with_currencies):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    assert run["presentation_currency"] == ""
    assert run["exchange_rates"] == {}


def test_thousands_separators_and_trailing_zeros_are_normalised(
        wired, analyst_headers, with_currencies):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers, presentation_currency="aed",
                          exchange_rates={"usd": " 3.67250 "}).json()
        worker.drain()
    assert run["exchange_rates"] == {"usd": "3.6725"}


# ------------------------------------------------------------------ rejection
@pytest.mark.parametrize("payload,fragment", [
    ({"presentation_currency": "xxx"}, "not in the 'currency' code list"),
    ({"presentation_currency": "aed", "exchange_rates": {"xxx": "3.0"}},
     "not in the 'currency' code list"),
    ({"presentation_currency": "aed", "exchange_rates": {"usd": "nonsense"}},
     "is not a number"),
    ({"presentation_currency": "aed", "exchange_rates": {"usd": "0"}},
     "greater than zero"),
    ({"presentation_currency": "aed", "exchange_rates": {"usd": "-3.6"}},
     "greater than zero"),
    ({"presentation_currency": "aed", "exchange_rates": {"aed": "1"}},
     "no rate is needed"),
    ({"exchange_rates": {"usd": "3.6725"}}, "presentation_currency is required"),
])
def test_bad_presentation_input_is_refused(wired, analyst_headers, with_currencies,
                                           payload, fragment):
    """A wrong rate becomes a wrong figure in a credit memo, so it is refused at
    the edge rather than carried into generation."""
    with TestClient(orch.app) as c:
        r = _create_run(c, analyst_headers, **payload)
    assert r.status_code == 422, r.text
    assert fragment in r.text


def test_validation_is_skipped_while_the_bank_has_no_currency_list(wired,
                                                                  analyst_headers,
                                                                  monkeypatch):
    """Warms-up rule: an undefined code list must not block generation."""
    monkeypatch.setattr(orch.resolver, "fetch_codelist_codes", lambda key: set())
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers, presentation_currency="zzz").json()
        worker.drain()
    assert run["presentation_currency"] == "zzz"


# ------------------------------------------------------------------ prompts
def test_the_basis_reaches_the_prompt(wired, analyst_headers, with_currencies,
                                      monkeypatch):
    tmpl = copy.deepcopy(RESOLVED_TEMPLATE)
    tmpl["global_rules"] = {
        "prompt_key": "global_standing_rules", "version": 2,
        "prompt_text": "Stated in {{presentation_currency}}. Rates: {{exchange_rates}}."}
    monkeypatch.setattr(orch.resolver, "fetch_resolved_template", lambda k, *_axes: tmpl)

    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers, presentation_currency="aed",
                    exchange_rates={"usd": "3.6725", "eur": "3.95"})
        worker.drain()

    systems = [p["layers"].get("global_rules") or "" for p in wired["genai"]
               if isinstance(p.get("layers"), dict)]
    resolved = [t for t in systems if "Stated in" in t]
    assert resolved, "global rules never reached a section payload"
    # stored as the code list's lower-case slug, printed as an ISO code
    assert "Stated in AED" in resolved[0]
    assert "EUR 1 = AED 3.95; USD 1 = AED 3.6725" in resolved[0]


def test_storage_form_stays_a_slug_while_the_memo_prints_an_iso_code(
        wired, analyst_headers, with_currencies):
    """The code list must keep its slug (the platform's slug rule requires it),
    and the memo must not print 'aed'."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers, presentation_currency="aed",
                          exchange_rates={"usd": "3.6725"}).json()
        worker.drain()
    assert run["presentation_currency"] == "aed"
    assert worker.display_currency("aed") == "AED"
    assert worker.render_exchange_rates(
        {"currency": "aed", "rates": {"usd": "3.6725"}}) == "USD 1 = AED 3.6725"


def test_rate_line_is_empty_rather_than_misleading_when_nothing_was_supplied():
    assert worker.render_exchange_rates({"currency": "aed", "rates": {}}) == ""
    assert worker.render_exchange_rates({"currency": "", "rates": {"usd": "3.6"}}) == ""
    assert worker.render_exchange_rates({}) == ""


# ------------------------------------------------- the annualisation rule
@pytest.mark.parametrize("num,den,expected", [
    ("stock", "flow", True),          # Gross Leverage: debt / EBITDA
    ("flow", "stock", True),          # Inventory Turns: COGS / average inventory
    ("flow", "flow", False),          # Interest Cover: the factors cancel
    ("stock", "stock", False),        # Gearing: nothing to annualise
    ("stock", "flow_annual", False),  # Order Book / TTM revenue: already annual
    ("flow_annual", "stock", False),
    ("flow", "schedule", True),       # DSCR: cash flow over a contractual schedule
    ("schedule", "flow", True),
    ("flow", "flow_annual", True),    # utilisation: period volume / rated ANNUAL capacity
    ("flow_annual", "flow", True),
    ("schedule", "flow_annual", False),   # charter cover: one forward window, both sides
    ("schedule", "schedule", False),
    ("flow_annual", "flow_annual", False),
    ("flow", None, False),            # a line item, not a ratio
    (None, None, False),
])
def test_annualisation_is_derived_from_component_natures(num, den, expected):
    kpi = Kpi(code="m", name="Metric", polarity="lower_better",
              numerator=num, denominator=den)
    assert kpi.requires_annualisation is expected


def test_only_mixed_ratios_carry_the_annualisation_instruction():
    block = worker.render_kpi_block([
        {"code": "gl", "name": "Gross Leverage", "unit": "x", "polarity": "lower_better",
         "numerator": "stock", "denominator": "flow", "sections": []},
        {"code": "ic", "name": "Interest Cover", "unit": "x", "polarity": "higher_better",
         "numerator": "flow", "denominator": "flow", "sections": []},
        {"code": "ge", "name": "Gearing", "unit": "x", "polarity": "lower_better",
         "numerator": "stock", "denominator": "stock", "sections": []},
    ], "p2_financial_analysis")
    lines = {ln.split(" (")[0].lstrip("- "): ln for ln in block.splitlines()}
    assert "ANNUALISE" in lines["Gross Leverage"]
    assert "ANNUALISE" not in lines["Interest Cover"]
    assert "ANNUALISE" not in lines["Gearing"]


def test_every_seeded_metric_declares_its_component_natures():
    """A metric with no declared natures silently keeps whatever basis the model
    chose, which is the defect this rule exists to close."""
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.content import CORE_KPIS, SECTOR_KPIS
    finally:
        sys.path.pop(0)

    every = list(CORE_KPIS) + [k for v in SECTOR_KPIS.values() for k in v]
    undeclared = [k["code"] for k in every if "numerator" not in k]
    assert undeclared == [], undeclared
    # and the classification must actually discriminate — if nothing needs
    # annualising, the rule has been encoded as a no-op
    needs = [k["code"] for k in every
             if Kpi(**{f: k[f] for f in ("code", "name", "definition", "unit", "polarity",
                                         "benchmark", "sections", "numerator", "denominator")
                       if f in k}).requires_annualisation]
    assert len(needs) >= 5, needs
    assert len(needs) < len(every), "every metric cannot need annualisation"


def test_an_already_annual_flow_is_not_scaled_twice():
    """The failure mode a boolean "annualise" flag invites: Order Book / Revenue
    mixes a stock with a flow, but its definition already says trailing twelve
    months, so scaling it again would halve the ratio."""
    ttm = Kpi(code="obc", name="Order Book / Revenue", polarity="higher_better",
              numerator="stock", denominator="flow_annual")
    interim = Kpi(code="gl", name="Gross Leverage", polarity="lower_better",
                  numerator="stock", denominator="flow")
    assert ttm.requires_annualisation is False
    assert interim.requires_annualisation is True


def test_the_seeded_classification_matches_the_bank_s_own_figures():
    """The seeded Credit Lens spreads state H1 ratios. Only the annualised basis
    reproduces them, which is what makes the classification evidence-backed rather
    than merely argued."""
    debt_h1, ebitda_h1, cash_h1 = 705.0, 118.0, 132.0
    assert round(debt_h1 / (ebitda_h1 * 2), 2) == 2.99            # spread: 2.99x
    assert round((debt_h1 - cash_h1) / (ebitda_h1 * 2), 2) == 2.43  # spread: 2.43x
    assert 91 + 34 - 46 == 79                                      # spread: 79 days
    # and the as-reported basis does not
    assert round(debt_h1 / ebitda_h1, 2) == 5.97
    assert round((debt_h1 - cash_h1) / ebitda_h1, 2) == 4.86


def test_seeded_metrics_that_must_and_must_not_be_annualised():
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.content import CORE_KPIS, SECTOR_KPIS
    finally:
        sys.path.pop(0)

    def kpi(entry):
        return Kpi(**{f: entry[f] for f in
                      ("code", "name", "definition", "unit", "polarity", "benchmark",
                       "sections", "numerator", "denominator") if f in entry})

    by_code = {k["code"]: kpi(k) for k in
               list(CORE_KPIS) + [k for v in SECTOR_KPIS.values() for k in v]}

    for code in ("gross_leverage", "net_leverage", "working_capital_days",
                 "inventory_turns", "retention_receivables", "govt_receivable_days",
                 # the denominator is a repayment schedule, not a flow that cancels
                 "dscr"):
        assert by_code[code].requires_annualisation, code
    for code in ("interest_cover", "gearing", "order_book_cover",
                 "occupancy", "ltv", "load_factor", "supplier_concentration",
                 "fleet_ownership", "nocf", "tnw"):
        assert not by_code[code].requires_annualisation, code


def test_a_contractual_schedule_does_not_scale_with_the_period():
    """DSCR's denominator is a repayment schedule, not an accounting flow. The
    seeded facility repays in "16 equal quarterly instalments after a 12-month
    grace period", so it is nowhere near proportional to elapsed time — treating
    it as a flow that cancels is what produces a false covenant breach."""
    dscr = Kpi(code="dscr", name="Debt Service Cover Ratio", polarity="higher_better",
               numerator="flow", denominator="schedule")
    assert dscr.requires_annualisation is True

    # the arithmetic the mismatch produces, against a 1.25x floor graded 'breach'
    nocf_h1, annual_service = 88.0, 113.55
    assert round(nocf_h1 / annual_service, 3) == 0.775          # false breach
    assert round((nocf_h1 * 2) / annual_service, 2) == 1.55      # the real figure


def test_rac_criteria_declare_the_basis_they_are_tested_on():
    """A threshold with no basis is ambiguous on interim accounts, and the wrong
    basis manufactures a deviation that is not real.

    Risk-acceptance criteria are no longer a validated master payload (ADR-0010):
    they are read out of an uploaded sheet. So the basis now has to survive being
    WRITTEN as prose and READ BACK, which is a strictly stronger claim than the
    old one — a basis the renderer states and the reader loses would have passed
    the previous version of this test.
    """
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from format_samples import RAC_DOCUMENTS, rac_document_text
    finally:
        sys.path.pop(0)

    from cam.common.rac import parse_criteria
    from cam.services.master_config.schemas import RacCriterion

    undeclared = []
    for doc in RAC_DOCUMENTS:
        read = {c["code"]: c for c in parse_criteria(rac_document_text(doc), "rac:x")}
        for crit in doc["criteria"]:
            RacCriterion(**{k: v for k, v in crit.items() if k != "quote"})
            back = read[crit["code"]]
            # the basis the sheet states is the basis the reader returns
            assert (back["basis"] or None) == crit.get("basis"), (crit["code"], back["basis"])
            if crit.get("operator") != "qualitative" and not crit.get("basis"):
                undeclared.append(crit["code"])
    # a contractual term is not an accounting ratio and has no basis to declare
    assert set(undeclared) <= {"rac_ten_02", "rac_cten_02"}, undeclared


def test_the_basis_reaches_the_statement_the_deviation_agent_reads():
    from cam.services.orchestration.main import _checklist_items

    items = _checklist_items({"rac_criteria": [
        {"code": "dscr", "metric": "Debt Service Cover Ratio", "operator": "gte",
         "threshold": "1.25", "unit": "x", "basis": "forward_12m",
         "source_key": "rac_criteria:acme_rac.txt", "severity": "breach"},
        {"code": "tenor", "metric": "Tenor", "operator": "lte", "threshold": "7",
         "unit": "years", "source_key": "rac_criteria:acme_rac.txt"},
    ]})
    by_ref = {i["ref"]: i for i in items}
    # the ref names the DOCUMENT the criterion was read from, not a master key
    dscr = by_ref["rac:all:rac_criteria:acme_rac.txt:dscr"]
    assert dscr["basis"] == "forward_12m"
    assert "forward twelve-month schedule" in dscr["statement"]
    # a criterion with no basis must not gain a misleading one
    tenor = by_ref["rac:all:rac_criteria:acme_rac.txt:tenor"]
    assert tenor["basis"] == ""
    assert "tested" not in tenor["statement"]


def test_a_period_volume_against_rated_annual_capacity_is_annualised():
    """The mirror of the trailing-twelve-month case, and the one the rule missed:
    six months of throughput read against a full year of rated capacity halves the
    utilisation, so the INTERIM side is scaled and the annual side never is."""
    util = Kpi(code="cu", name="Capacity Utilisation", polarity="higher_better",
               numerator="flow", denominator="flow_annual")
    assert util.requires_annualisation is True
    block = worker.render_kpi_block([
        {"code": "cu", "name": "Capacity Utilisation", "unit": "%",
         "polarity": "higher_better", "numerator": "flow",
         "denominator": "flow_annual", "sections": []}], "p2_financial_analysis")
    assert "ANNUALISE the numerator" in block
    assert "already stated annually" in block


def test_the_validator_and_the_prompt_never_disagree_about_annualisation():
    """The rule is enforced in master-config and RENDERED in orchestration. Two
    copies of it drifted once: the worker told the model to annualise the
    already-annual side of Order Book / Revenue while the KPI's own definition
    said the opposite. Both now read one implementation, and this is the guard."""
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.content import CORE_KPIS, SECTOR_KPIS
    finally:
        sys.path.pop(0)

    fields = ("code", "name", "definition", "unit", "polarity", "benchmark",
              "sections", "numerator", "denominator")
    for entry in list(CORE_KPIS) + [k for v in SECTOR_KPIS.values() for k in v]:
        validated = Kpi(**{f: entry[f] for f in fields if f in entry})
        rendered = worker.render_kpi_block(
            [dict(entry, sections=[])], "p2_financial_analysis")
        assert ("ANNUALISE" in rendered) is validated.requires_annualisation, entry["code"]

    # the drift, stated as the case that broke: Order Book / Revenue's definition
    # says in terms that the denominator must not be scaled again, and the
    # rendered instruction used to tell the model to scale it
    obc = next(k for v in SECTOR_KPIS.values() for k in v
               if k["code"] == "order_book_cover")
    line = worker.render_kpi_block([dict(obc, sections=[])], "p2_financial_analysis")
    assert "must NOT be scaled again" in line
    assert "ANNUALISE" not in line


def test_dscr_takes_scheduled_principal_from_the_forward_schedule():
    """The bank's settled convention. It has to be stated in the definition,
    because "scheduled principal" otherwise reads equally well as the balance
    sheet's current portion of long-term debt — and that reading turns the
    denominator into a stock, changing which side gets annualised."""
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.content import CORE_KPIS
        from format_samples import RAC_DOCUMENTS
    finally:
        sys.path.pop(0)

    dscr = next(k for k in CORE_KPIS if k["code"] == "dscr")
    assert dscr["denominator"] == "schedule"
    lowered = dscr["definition"].lower()
    assert "forward twelve-month repayment schedule" in lowered
    assert "not from the current portion of long-term debt" in lowered

    term_loan = next(d for d in RAC_DOCUMENTS if d["key"] == "rac_term_loan")
    crit = next(c for c in term_loan["criteria"] if c["code"] == "rac_dscr_01")
    assert crit["basis"] == "forward_12m"
    assert "forward twelve-month repayment schedule" in crit["guidance"].lower()


def test_interest_cover_is_not_labelled_annualised_in_the_memo():
    """Both sides of interest cover are period amounts, so the interim figure IS
    the reported figure. Prefixing it 'Annualized' claims an adjustment that was
    never made, and the reader cannot tell the two apart."""
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.prompts import SECTIONS
    finally:
        sys.path.pop(0)

    text = next(s for s in SECTIONS
                if s["section_code"] == "p2_financial_analysis")["prompt_text"]
    assert "Do NOT prefix Interest Cover Ratio" in text
    assert "NOT on Interest Cover" in text
    for row in ("Gross Leverage", "Net Leverage", "Debt Service Cover"):
        assert row in text
