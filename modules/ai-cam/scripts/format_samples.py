"""Sample source documents for the CREDIT APPLICATION - FULL REVIEW demonstration.

A UAE wholesale relationship (aviation services group booked in the UAE) with the
documents the format names as its sources, carrying consistent figures so the
extraction agent has real material and the deviation agent has real thresholds to
test. Illustrative data only.

The risk-acceptance sheets live here rather than with the masters because they are
NOT masters (ADR-0010): each is an entity-specific document a relationship team
uploads against a party, so a sample one belongs with the other sample documents.
"""
from __future__ import annotations

BORROWER = "Gulf Aviation Services Group PJSC"
SUBSIDIARY = "GAS Ground Handling LLC"

AUDITED_FY2024 = f"""{BORROWER} — Consolidated Financial Statements
Independent Auditor's Report — year ended 31 December 2024 (audited, Big-4 auditor)
Presentation currency: USD millions. AED/USD 3.6725 (pegged).

Consolidated statement of profit or loss
  Sales Revenue                                 1,240.0   (FY2023: 1,105.0)
  EBITDA                                          210.0   (FY2023: 176.0)
  Net Profit                                        96.0   (FY2023: 71.0)
  Gross interest expense                            50.0

Consolidated statement of financial position
  Total Assets                                   1,980.0
  Tangible Net Worth                               480.0
  Total Debts (External)                           640.0
  Ending Cash + Marketable Securities              150.0
  Total liabilities including contingencies      1,500.0
  Total Equity                                     520.0

Consolidated statement of cash flows
  Net Operating Cash Flow (NOCF)                   185.0
  Capex                                            120.0

Notes: receivable days 78; inventory days 34; supplier credit 46 days. Contingent
liabilities of USD 95.0m comprise performance guarantees issued to airport authorities.
Segment concentration: 62% of revenue from two Gulf carriers.
"""

INTERIM_H1_2025 = f"""{BORROWER} — Interim Condensed Financial Information (unaudited)
Six months ended 30 June 2025. USD millions.

  Sales Revenue                                    660.0
  EBITDA                                           118.0
  Net Profit                                        52.0
  Total Assets                                   2,040.0
  Tangible Net Worth                               512.0
  Total Debts (External)                           705.0
  Ending Cash + Marketable Securities              132.0
  Net Operating Cash Flow                           88.0
  Capex                                             74.0

Management commentary: revenue growth of 12% year on year was driven by the new
ground-handling concession at the second terminal, awarded in November 2024. The
increase in external debt reflects the drawdown of USD 65m under the aircraft
ground-support-equipment facility. Receivable days extended to 91 days on slower
settlement by one government-owned carrier.
"""

FINANCIAL_SPREADS = f"""Credit Lens — Financial Spreads and Obligor Risk Rating
Obligor: {BORROWER}   Spread date: 15 August 2025   Analyst: Credit Risk Unit

Ratio summary (spread from audited FY2023, FY2024 and interim H1 2025 annualised)
                                 FY2023     FY2024     H1-2025 (annualised)
  Gross Leverage (Debt/EBITDA)      3.6x       3.05x      2.99x
  Net Leverage                      2.8x       2.33x      2.43x
  Interest Cover Ratio              3.5x       4.20x      4.05x
  Debt Service Cover Ratio          1.4x       1.60x      1.55x
  Gearing (TL incl cont./Equity)    3.1x       2.88x      2.85x
  Working Capital Days                66         66          79

Obligor Risk Rating
  Existing ORR                      3+
  Model Output ORR (1H25)           4
  Proposed ORR                      3+   (external agency rating notching; consolidated FS)
  IFRS 9 Stage                      1
Subsidiary: {SUBSIDIARY} — model output 6+, proposed 3+ (Parental Cap applied).
"""

AECB_REPORT = f"""AL ETIHAD CREDIT BUREAU — Commercial Credit Report
Subject: {BORROWER}   Report date: 12 September 2025

  AECB Credit Score:                        720 (Low risk band)
  Total outstanding exposure:                AED 1,450 M
    of which funded (FB) exposure:           AED   300 M
  Defaulted contracts:                      None
  Overdue accounts (30+ dpd, 24 months):    None
  Bounced cheques (24 months):              None
  Number of credit facilities reported:     11
"""

CBRB_REPORT = f"""CENTRAL BANK RISK BUREAU (CBRB) — Consolidated Borrower Position
Subject: {BORROWER}   Report as at: 30 September 2025

  Banking relationships:                    6 banks — all reported "Regular Status"
  Total available limits:                   AED 3,200 M  (USD 871 M)
  Current outstandings:                     AED 1,980 M  (USD 539 M)
  Classified / restructured exposure:       Nil
  Reported past dues:                       Nil

Bank-level limits (AED M): EIB 176.0 | Invest Bank 273.0 | UAB 275.0 |
this bank 196.0 | others 2,280.0.
"""

PREVIOUS_CA = f"""CREDIT APPLICATION — FULL REVIEW  {BORROWER}  (previous approval)
Proposal Date: 20 October 2024      Next Review Date: 31 October 2025
Approval Level: CEC        CA No: 1109        UID: 44821

Group Credit Appetite (AED'M) as approved
  Funded Limit                    900.0
  Unfunded Limit                1,100.0
  PSR Limit                       150.0
  Sub-Total                     2,150.0
  Single Issuer Risk                Nil
  Debt Underwriting Limit           Nil
  Grand Total                   2,150.0
  Settlement Limit                 75.0

  Existing ORR 3+ / Stage 1. RAROC (Direct APR) achieved 12.4% against the 15%
  aspiration; path to 15% agreed over 24 months via cash management mandates and
  DCM participation. Sector Strategy: Grow. OLMPL headroom: 18%.
  Policy / RAC exceptions at last review: RAROC below aspiration (accepted, CEC).
  Ultimate ownership: Ahmed Al Marri 55% (UAE); Fatima Holdings LLC 30% (UAE);
  International Finance Partners 15% (multilateral).
"""

TERM_SHEET = f"""INDICATIVE TERM SHEET — {BORROWER}
Date: 1 October 2025

  Facility:            Term Loan (new money)
  Amount:              AED 400 M (USD 109 M)
  Purpose:             Part-financing of ground-support equipment and terminal fit-out
  Tenor:               5 years from first drawdown, including 12-month availability
  Repayment:           16 equal quarterly instalments after a 12-month grace period
  Security:            Assignment of concession receivables; charge over equipment;
                       corporate guarantee from {BORROWER}
  Financial covenants: Gross Leverage not to exceed 4.00x (tested semi-annually)
                       Debt Service Cover Ratio not less than 1.25x
                       Interest Cover Ratio not less than 3.00x
  Pricing:             3M EIBOR + 195 bps; upfront fee 40 bps
  Conditions:          Pari-passu with existing senior lenders; no negative pledge waiver
"""

COVENANT_CERT = f"""COVENANT COMPLIANCE CERTIFICATE — {BORROWER}
Test date: 30 June 2025 (certified by the Group Chief Financial Officer)

  Gross Leverage (Debt/EBITDA)      2.99x   Covenant: not more than 4.00x   COMPLIANT
  Debt Service Cover Ratio          1.55x   Covenant: not less than 1.25x   COMPLIANT
  Interest Cover Ratio              4.05x   Covenant: not less than 3.00x   COMPLIANT
  Tangible Net Worth          USD 512.0m    Covenant: not less than 400.0m  COMPLIANT

No breach, waiver or amendment has been sought during the period. The next test date
is 31 December 2025.
"""

KYC_PACK = f"""KYC / OWNERSHIP PACK — {BORROWER}
Refreshed: 5 August 2025    Trade Licence: CN-1094882 (Abu Dhabi), expiry 14 March 2026

Ultimate beneficial owners
  Ahmed Al Marri                       55.0%   UAE national
  Fatima Holdings LLC                  30.0%   UAE (ultimately Mariam Al Suwaidi, UAE)
  International Finance Partners       15.0%   multilateral institution

Group structure: {BORROWER} (parent, consolidated FS) owns 100% of {SUBSIDIARY}
(ground handling, UAE) and 74% of Gulf Aviation Technics FZE (MRO, free zone).
Board: six directors; the CEO was appointed in February 2025 following the
retirement of the founding chief executive. No politically exposed persons identified.
"""

ESG_REPORT = f"""ESG ASSESSMENT — {BORROWER}
Assessment date: 30 June 2025

  ESG Score:              Medium (M)
  ESG Risk Category:      Acceptable
  Reputation risk flag:   No

Transition risk: the group has committed to replacing 40% of its diesel ground-support
fleet with electric units by 2028; two of five milestones are complete and on schedule.
Scope 1 and 2 emissions are reported annually. No environmental enforcement actions.
"""

TMRAC_REPORT = f"""TM-RAC ASSESSMENT — {BORROWER}   Sector: Transport and Logistics / Aviation
Assessed: 20 September 2025

  Gross Leverage            2.99x   Parameter: not more than 5.00x     WITHIN
  Interest Cover            4.05x   Parameter: not less than 2.00x     WITHIN
  Gearing                   2.85x   Parameter: not more than 2.00x     EXCEPTION
  Tangible Net Worth   USD 512.0m   Parameter: positive                WITHIN
  RAROC (Direct APR)        12.4%   Aspiration: not less than 15%      EXCEPTION

Sector strategy: Grow. Target market: acceptable. Two parameters fall outside the
target-market criteria and require a stated rationale for risk acceptance.
"""

INDUSTRY_RESEARCH = """AVIATION SERVICES — GCC SECTOR OUTLOOK (external research extract)
Regional passenger traffic recovered to 108% of 2019 levels in 2024 and is forecast to
grow 6-7% annually to 2028, underpinned by fleet orders at the two largest Gulf carriers
and expanding terminal capacity. Ground-handling concessions are typically 7-10 years
and awarded by airport authorities, creating high revenue visibility but also
concentration on a small number of counterparties. Margin pressure is expected from
labour cost inflation and mandated electrification of ground fleets. Working capital is
sensitive to settlement behaviour of government-owned carriers, where 90-120 day terms
are common. Peer EBITDA margins range from 14% to 19%.
"""

# WHICH PARTY each document belongs to, by doctype code. Absent = the TRANSACTION,
# which is what a consolidated or market document is: the group's audited accounts,
# the group facility offer, the sector outlook. A transaction-level document is
# available to every party's block, which is correct — the parent's consolidated
# statements are evidence about the subsidiary too.
#
# This matters because attributing everything to the lead obligor STARVES the
# others: with all eleven documents filed against the parent, the subsidiary's
# per-entity blocks had no source at all and the gap trailer truthfully reported
# five sections with no facts. That was a modelling error in the sample, not a
# product defect — and it was hidden while the upload sent an unknown field name
# and every attribution fell through to a name-match guess.
DOCUMENT_PARTY: dict[str, str] = {
    # A trade licence is issued to ONE legal entity, so each obligor has its own.
    "trade_license": "primary",
}

# doctype_code -> (filename, text)
DOCUMENTS: dict[str, tuple[str, str]] = {
    "annual_report": ("GASG_annual_report_FY2024.txt", AUDITED_FY2024),
    "financial_spreads": ("GASG_credit_lens_spreads_ORR.txt", FINANCIAL_SPREADS),
    "aecb_report": ("GASG_AECB_report.txt", AECB_REPORT),
    "cbrb_report": ("GASG_CBRB_report.txt", CBRB_REPORT),
    "cad_report": ("GASG_CAD_report_2024.txt", PREVIOUS_CA),
    "offer_letter": ("GASG_offer_letter_Oct2025.txt", TERM_SHEET),
    "covenant_compliance_certificate": ("GASG_covenant_certificate_Jun2025.txt", COVENANT_CERT),
    "trade_license": ("GASG_trade_license.txt", KYC_PACK),
    "esg_report": ("GASG_esg_assessment.txt", ESG_REPORT),
    "marketing_reports": ("GCC_aviation_services_outlook.txt", INDUSTRY_RESEARCH),
    # The interim accounts have no doctype on the bank's list; the spreads carry
    # the interim columns, so the interim statements ground the same section
    # through that code rather than being dropped from the demo entirely.
    "management_discussion": ("GASG_management_discussion_H1_2025.txt", INTERIM_H1_2025),
}

SUBSIDIARY_TRADE_LICENCE = f"""TRADE LICENCE / KYC RECORD — {SUBSIDIARY}
Refreshed: 5 August 2025    Trade Licence: CN-2210447 (Abu Dhabi), expiry 30 September 2026

Legal form: limited liability company, incorporated Abu Dhabi 2009.
Shareholding: {BORROWER} 100.0% (UAE).
Licensed activities: aircraft ground handling, ramp services, passenger handling.
Authorised signatories: two of three named directors, jointly.
Registered capital AED 15.0m. Employees 1,180.
Concession: ground-handling concession at Abu Dhabi International, expiring 2029, renewable
once for five years subject to the airport operator's service review.
"""

# Documents filed against a NAMED PARTY rather than the transaction. Kept as a list
# because a doctype can legitimately appear once per entity — the DOCUMENTS dict
# above is keyed by doctype and cannot hold two trade licences.
PARTY_DOCUMENTS: list[tuple[str, str, str, str]] = [
    ("trade_license", "subsidiary", "GAS_Ground_Handling_trade_license.txt",
     SUBSIDIARY_TRADE_LICENCE),
]

# The RAC sheets a relationship team uploads (ADR-0010). Rendered from the same
# structured criteria the tests assert the round trip against, so the demo proves
# the reader on the document a bank would actually send rather than on a
# serialisation of our own payload.
#
# `party` is "" for a sheet governing the transaction and "primary" for one
# governing the lead obligor — which is what stops an FI guarantor being judged
# against the borrower's sector parameters.
# ------------------------------------------------ risk acceptance criteria
# NOT masters (ADR-0010). Each entry is an entity-specific RAC sheet that a
# relationship team UPLOADS against a party, and the deviation phase extracts its
# criteria from the document instead of resolving a master. The criteria are kept
# in structured form here so the sample document can be RENDERED from them and
# the extraction round-trip can be asserted: what is uploaded is what comes back.
#
# `party` names the obligor the sheet governs; "" is a sheet that governs the
# transaction as a whole (the document service's existing party attribution, so a
# guarantor is never judged against the borrower's sheet).
RAC_DOCUMENTS: list[dict] = [
    {"key": "rac_group", "party": "",
     "name": "Risk Acceptance Criteria — Group Credit Parameters",
     "approved_by": "Group Credit Committee",
     "criteria": [
        {"code": "rac_lev_01", "metric": "Gross Leverage (Debt/EBITDA)", "operator": "lte",
         "threshold": "5.0", "unit": "x", "severity": "deviation",
         "guidance": "Leverage above 5.0x is a RAC exception requiring stated rationale for "
                     "risk acceptance and a deleveraging path.", "basis": "annualised"},
        {"code": "rac_icr_02", "metric": "Interest Cover Ratio", "operator": "gte",
         "threshold": "2.0", "unit": "x", "severity": "deviation", "guidance": "",
         "basis": "annualised"},
        # written the way the bank's own spreads label it, because a real RAC sheet
        # and a real Credit Lens spread use one house vocabulary — and a parameter
        # nothing in the pack can be matched to is a parameter nobody positions
        {"code": "rac_gear_03", "metric": "Gearing (TL incl cont./Equity)",
         "operator": "lte", "threshold": "2.0", "unit": "x", "severity": "advisory",
         "guidance": "Assess contingent liabilities carefully for contracting obligors.",
         "basis": "as_reported"},
        {"code": "rac_tnw_04", "metric": "Tangible Net Worth", "operator": "gte",
         "threshold": "0", "unit": "USD'M", "severity": "breach",
         "guidance": "Negative tangible net worth requires parental support or security.",
         "basis": "as_reported"},
        {"code": "rac_rar_05", "metric": "RAROC (Direct APR)", "operator": "gte",
         "threshold": "15", "unit": "%", "severity": "advisory",
         "guidance": "Below the 15% aspiration, state the path and timeline, and whether the "
                     "relationship remains returns-accretive.", "basis": "annualised"},
     ]},
    {"key": "rac_term_loan", "party": "",
     "name": "Risk Acceptance Criteria — Term Loan",
     "approved_by": "Credit Executive Committee",
     "criteria": [
        {"code": "rac_dscr_01", "metric": "Debt Service Cover Ratio", "operator": "gte",
         "threshold": "1.25", "unit": "x", "severity": "breach",
         "guidance": "Test net operating cash flow against the forward twelve-month repayment "
                     "schedule, annualising an interim cash flow onto that window first. Below "
                     "1.25x the facility must be restructured, additionally secured or "
                     "supported.", "basis": "forward_12m"},
        {"code": "rac_ten_02", "metric": "Facility tenor", "operator": "lte", "threshold": "7",
         "unit": "years", "severity": "deviation",
         "guidance": "Tenors beyond 7 years are an exception requiring CEC endorsement."},
        {"code": "rac_hor_03", "metric": "Forecast horizon covering facility life",
         "operator": "qualitative", "threshold": "life of facility, capped at 5 years",
         "unit": "", "severity": "deviation",
         "guidance": "Committed facilities over 1 year require projections for the life of the "
                     "facility, capped at 5 years."},
     ]},
    {"key": "rac_trade_unfunded", "party": "",
     "name": "Risk Acceptance Criteria — Un-funded Trade (LC / LG)",
     "approved_by": "Credit Executive Committee",
     "criteria": [
        {"code": "rac_cgear_01",
         "metric": "Total Liabilities including contingencies / Total Equity", "operator": "lte",
         "threshold": "2.5", "unit": "x", "severity": "deviation",
         "guidance": "Contingent exposure must be included in gearing, especially for "
                     "contractors.", "basis": "as_reported"},
        {"code": "rac_track_02", "metric": "Track record on issued guarantees/LCs",
         "operator": "qualitative", "threshold": "no crystallised guarantee in 24 months",
         "unit": "", "severity": "deviation", "guidance": ""},
     ]},
]

# Operator wording used BOTH to render a sample RAC sheet and to read one back.
# A real sheet is prose, not a table dump, so the phrasing has to survive the
# round trip — see cam.common.rac.parse_criteria.
RAC_OPERATOR_WORDS = {"lte": "at most", "gte": "at least", "eq": "equal to",
                      "range": "within", "qualitative": ""}
# Verbatim the vocabulary orchestration._checklist_items already uses, so a
# criterion means the same thing whether it arrived from a master or a document.
RAC_BASIS_WORDS = {"as_reported": "tested as reported, without annualising",
                   "annualised": "tested on an annualised basis",
                   "ltm": "tested on a trailing-twelve-month basis",
                   "forward_12m": "tested against the forward twelve-month schedule"}


def rac_document_text(doc: dict, entity: str = "") -> str:
    """Render one RAC_DOCUMENTS entry as the sheet a bank would actually upload.

    Deliberately prose, with an explicit reference code per line the way a real
    RAC sheet carries one: the extraction step must cope with a document written
    for a human, not with a serialisation of our own dataclass.
    """
    head = [doc["name"].upper()]
    if entity:
        head.append(f"Obligor: {entity}")
    head += [f"Approved by: {doc['approved_by']}",
             "Every criterion below is a condition of risk acceptance for this obligor.",
             ""]
    lines = []
    for c in doc["criteria"]:
        op = RAC_OPERATOR_WORDS.get(c.get("operator", ""), "")
        unit = c.get("unit", "")
        # "1.25x" and "60%" are written closed up; "7 years" and "USD'M 0" are not
        value = (f"{c['threshold']}{unit}" if unit in ("x", "%")
                 else " ".join(x for x in [c["threshold"], unit] if x))
        claim = (f"must be {op} {value}".replace("  ", " ") if op
                 else f"is required: {value}")
        line = f"{c['code'].upper()}  {c['metric']} {claim}"
        if c.get("basis") in RAC_BASIS_WORDS:
            line += f", {RAC_BASIS_WORDS[c['basis']]}"
        line += f". Classification: {c['severity']}."
        if c.get("guidance"):
            line += f" {c['guidance']}"
        lines.append(line)
    return "\n".join(head + lines) + "\n"


# The industry sheet, kept separate because it is the one that demonstrates
# entity attribution: it governs the aviation obligor, not its FI guarantor.
RAC_DOCUMENTS.append(
    {"key": "rac_aviation", "party": "primary",
     "name": "Risk Acceptance Criteria — Aviation Services",
     "approved_by": "Sector Head, Transport and Logistics",
     "criteria": [
        {"code": "rac_conc_01", "metric": "Revenue from the top two carriers", "operator": "lte",
         "threshold": "60", "unit": "%", "severity": "deviation",
         "guidance": "Concentration above 60% on two counterparties requires comment on "
                     "contract tenor, renewal history and the consequence of losing one.",
         "basis": "as_reported"},
        {"code": "rac_cten_02", "metric": "Remaining weighted concession tenor",
         "operator": "gte", "threshold": "facility tenor", "unit": "", "severity": "breach",
         "guidance": "Concession cover must at least match the facility tenor; otherwise "
                     "amortisation must be accelerated to within the concession period."},
        {"code": "rac_gdd_03", "metric": "Government / quasi-government debtor days",
         "operator": "lte", "threshold": "90", "unit": "days", "severity": "advisory",
         "guidance": "Comment on settlement behaviour and any liquidity buffer held.",
         "basis": "annualised"},
     ]})


RAC_SHEETS: list[tuple[str, str, str, str]] = [
    (doc["key"], doc["party"], f"GASG_{doc['key']}.txt",
     rac_document_text(doc, "Gulf Aviation Services Group PJSC"))
    for doc in RAC_DOCUMENTS
]
