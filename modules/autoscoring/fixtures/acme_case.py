"""One fixture case: Acme Speciality Chemicals Limited.

Deliberately not a clean pass. The fixture contains, on purpose:
  * a statement whose scale is stated in the header (lakhs) so the declaration is
    cited rather than inferred;
  * an EBITDA figure extraction reads wrong, which the analyst corrects at
    confirmation -- so the correction path is exercised;
  * a governance parameter where the model cites a quote that is NOT in the
    source, so quote verification fails and the answer is downgraded;
  * a competitive-position parameter where the model cites only one item although
    two are required, so the minimum-evidence rule downgrades it even though the
    reasoning reads perfectly well;
  * an adverse-developments parameter the model correctly returns as
    insufficient_evidence.
"""

CASE = {
    "case_id": "CASE-2026-0417",
    "entity_id": "ENT-ACME",
    "borrower_name": "Acme Speciality Chemicals Limited",
    "assessment_date": "2026-08-27",
    "entity": {"reg_no": "U24100MH2009PLC194512",
               "legal_name": "Acme Speciality Chemicals Limited"},
}

DOCUMENTS = [
    {"id": "DOC-01", "doc_type": "annual_report",
     "filename": "acme-annual-report-fy2025.pdf",
     "reporting_date": "2025-03-31", "period_start": "2024-04-01",
     "period_end": "2025-03-31", "consolidation": "consolidated"},
    {"id": "DOC-02", "doc_type": "credit_appraisal",
     "filename": "acme-cam-2026.pdf", "reporting_date": "2026-07-15"},
]

# (document_id, page_no, source_ref_id, text)
PAGES = [
    ("DOC-01", 2, "SR-0002",
     "Consolidated Financial Statements for the year ended 31 March 2025. "
     "(All amounts in Rs. lakhs unless otherwise stated)"),
    ("DOC-01", 34, "SR-0034",
     "Board of Directors. The Managing Director, Mr R Venkataraman, has 18 years of "
     "experience in speciality chemicals manufacturing and has led the Company since "
     "2016. The Board comprises nine directors, of whom four are independent."),
    ("DOC-01", 41, "SR-0041",
     "Auditors' Report. We have audited the accompanying consolidated financial "
     "statements. In our opinion, the financial statements give a true and fair view. "
     "We draw attention to Note 34 regarding a qualification on the recoverability of "
     "trade receivables of Rs. 1,204 lakhs outstanding beyond 365 days."),
    ("DOC-01", 58, "SR-0058",
     "Revenue from operations for the year was Rs. 48,120.50 lakhs. "
     "Earnings before interest, tax, depreciation and amortisation stood at "
     "Rs. 6,240.00 lakhs. Finance costs were Rs. 1,486.00 lakhs."),
    ("DOC-01", 59, "SR-0059",
     "Balance Sheet. Total assets Rs. 62,340.00 lakhs. Total liabilities "
     "Rs. 43,890.00 lakhs. Total equity Rs. 18,450.00 lakhs. Borrowings "
     "Rs. 21,900.00 lakhs. Current assets Rs. 28,410.00 lakhs. Current liabilities "
     "Rs. 22,150.00 lakhs."),
    ("DOC-02", 7, "SR-1007",
     "Customer profile. The top five customers accounted for 47 per cent of revenue "
     "in FY2025, with the largest single customer at 19 per cent."),
    ("DOC-02", 11, "SR-1011",
     "Market position. The Company is the third largest domestic producer of "
     "speciality intermediates by installed capacity, with an estimated 11 per cent "
     "market share. Capacity utilisation was 78 per cent in FY2025."),
    ("DOC-02", 14, "SR-1014",
     "Conduct. The account has been conducted satisfactorily. One instance of "
     "temporary overdrawing in September 2025, regularised within 11 days."),
]

# Evidence ledger: (id, kind, claim, quote, source_ref_id, tier, doc_type, observed)
EVIDENCE = [
    ("EV-01", "fact",
     "The Managing Director has 18 years of industry experience and has led the "
     "company since 2016.",
     "Mr R Venkataraman, has 18 years of experience in speciality chemicals "
     "manufacturing and has led the Company since 2016",
     "SR-0034", 2, "annual_report", "2025-06-30"),
    ("EV-02", "fact",
     "The board has nine directors, four of them independent.",
     "The Board comprises nine directors, of whom four are independent.",
     "SR-0034", 2, "annual_report", "2025-06-30"),
    ("EV-03", "fact",
     "The auditor issued a qualification on recoverability of trade receivables of "
     "Rs 1,204 lakhs outstanding beyond 365 days.",
     "We draw attention to Note 34 regarding a qualification on the recoverability "
     "of trade receivables of Rs. 1,204 lakhs outstanding beyond 365 days.",
     "SR-0041", 2, "annual_report", "2025-06-30"),
    ("EV-04", "fact",
     "Top five customers were 47 per cent of FY2025 revenue; largest single customer "
     "19 per cent.",
     "The top five customers accounted for 47 per cent of revenue in FY2025, with "
     "the largest single customer at 19 per cent.",
     "SR-1007", 2, "credit_appraisal", "2026-07-15"),
    ("EV-05", "fact",
     "Third largest domestic producer by installed capacity, roughly 11 per cent "
     "market share, 78 per cent utilisation.",
     "the third largest domestic producer of speciality intermediates by installed "
     "capacity, with an estimated 11 per cent market share",
     "SR-1011", 2, "credit_appraisal", "2026-07-15"),
    ("EV-07", "fact",
     "Capacity utilisation was 78 per cent in FY2025.",
     "Capacity utilisation was 78 per cent in FY2025.",
     "SR-1011", 2, "credit_appraisal", "2026-07-15"),
    ("EV-06", "event",
     "One instance of temporary overdrawing in September 2025, regularised in 11 days.",
     "One instance of temporary overdrawing in September 2025, regularised within "
     "11 days.",
     "SR-1014", 2, "credit_appraisal", "2026-07-15"),
]

# What extraction proposes. EBITDA is deliberately wrong: 6420 read for 6240,
# a transposition an analyst catches against page 58.
EXTRACTED_PROPOSAL = {
    "submission_id": "SUB-2026-0417-01",
    "case_id": CASE["case_id"],
    "document_id": "DOC-01",
    "extraction_run_id": "EXR-0007",
    "entity_ref": CASE["entity"],
    "periods": [{
        "period_start": "2024-04-01",
        "period_end": "2025-03-31",
        "period_type": "annual",
        "basis": "consolidated",
        "audit_status": "audited",
        "currency": "INR",
        "scale": 100000,
        "declaration_source": {
            "kind": "header_citation",
            "source_ref_id": "SR-0002",
            "quote": "(All amounts in Rs. lakhs unless otherwise stated)",
        },
        "lines": [
            {"account_code": "REVENUE", "value": 48120.50, "source_ref_id": "SR-0058",
             "extracted_quote": "Revenue from operations for the year was Rs. 48,120.50 lakhs"},
            {"account_code": "EBITDA", "value": 6420.00, "source_ref_id": "SR-0058",
             "extracted_quote": "EBITDA stood at Rs. 6,240.00 lakhs"},
            {"account_code": "EBIT", "value": 4980.00, "source_ref_id": "SR-0058",
             "extracted_quote": "derived from EBITDA less depreciation"},
            {"account_code": "INTEREST_EXPENSE", "value": 1486.00,
             "source_ref_id": "SR-0058", "extracted_quote": "Finance costs were Rs. 1,486.00 lakhs"},
            {"account_code": "TOTAL_ASSETS", "value": 62340.00, "source_ref_id": "SR-0059",
             "extracted_quote": "Total assets Rs. 62,340.00 lakhs"},
            {"account_code": "TOTAL_LIABILITIES", "value": 43890.00,
             "source_ref_id": "SR-0059", "extracted_quote": "Total liabilities Rs. 43,890.00 lakhs"},
            {"account_code": "TOTAL_EQUITY", "value": 18450.00, "source_ref_id": "SR-0059",
             "extracted_quote": "Total equity Rs. 18,450.00 lakhs"},
            {"account_code": "TANGIBLE_NET_WORTH", "value": 17980.00,
             "source_ref_id": "SR-0059", "extracted_quote": "equity less intangibles"},
            {"account_code": "TOTAL_DEBT", "value": 21900.00, "source_ref_id": "SR-0059",
             "extracted_quote": "Borrowings Rs. 21,900.00 lakhs"},
            {"account_code": "CURRENT_ASSETS", "value": 28410.00,
             "source_ref_id": "SR-0059", "extracted_quote": "Current assets Rs. 28,410.00 lakhs"},
            {"account_code": "CURRENT_LIABILITIES", "value": 22150.00,
             "source_ref_id": "SR-0059", "extracted_quote": "Current liabilities Rs. 22,150.00 lakhs"},
            {"account_code": "INTANGIBLES", "not_reported_reason": "not_separately_disclosed"},
        ],
    }],
}

ANALYST_CORRECTIONS = {"2025-03-31": {"EBITDA": 6240.00}}

# Scripted model output, one entry per AI parameter.
MODEL_RESPONSES = {
    "MANAGEMENT_EXPERIENCE": {
        "parameter_code": "MANAGEMENT_EXPERIENCE",
        "status": "completed",
        "recommended_option": "B",
        "confidence": 0.82,
        "rationale": "The managing director has 18 years of relevant industry "
                     "experience and nine years leading this company, and the board "
                     "carries four independent directors. There is no evidence of "
                     "performance through a material industry downturn, which the "
                     "rating guidance treats as capping this parameter at B.",
        "positive_evidence": ["EV-01", "EV-02"],
        "negative_evidence": [],
        "contradictions": [],
        "missing_information": ["Track record through a material industry downturn"],
        "quotes": {
            "EV-01": "has 18 years of experience in speciality chemicals manufacturing",
            "EV-02": "The Board comprises nine directors, of whom four are independent.",
        },
    },
    # Cites a quote that does not appear in the source: quote verification fails.
    "GOVERNANCE": {
        "parameter_code": "GOVERNANCE",
        "status": "completed",
        "recommended_option": "B",
        "confidence": 0.91,
        "rationale": "Governance appears adequate with an unmodified audit opinion "
                     "and no related-party concerns identified.",
        "positive_evidence": ["EV-02", "EV-03"],
        "negative_evidence": [],
        "contradictions": [],
        "missing_information": [],
        "quotes": {
            "EV-02": "The Board comprises nine directors, of whom four are independent.",
            "EV-03": "The auditors issued an unmodified opinion with no qualifications.",
        },
    },
    "COMPETITIVE_POSITION": {
        "parameter_code": "COMPETITIVE_POSITION",
        "status": "completed",
        "recommended_option": "B",
        "confidence": 0.74,
        "rationale": "Third largest domestic producer with an estimated 11 per cent "
                     "share and 78 per cent utilisation indicates an established but "
                     "not leading position.",
        "positive_evidence": ["EV-05"],
        "negative_evidence": [],
        "contradictions": [],
        "missing_information": ["Pricing power relative to peers"],
        "quotes": {
            "EV-05": "the third largest domestic producer of speciality intermediates "
                     "by installed capacity, with an estimated 11 per cent market share",
        },
    },
    # Only one admissible item, two required: downgraded by the minimum-evidence rule.
    "CUSTOMER_CONCENTRATION": {
        "parameter_code": "CUSTOMER_CONCENTRATION",
        "status": "completed",
        "recommended_option": "B",
        "confidence": 0.68,
        "rationale": "Top five at 47 per cent with the largest at 19 per cent is "
                     "moderate concentration.",
        "positive_evidence": ["EV-04"],
        "negative_evidence": [],
        "contradictions": [],
        "missing_information": [],
        "quotes": {
            "EV-04": "The top five customers accounted for 47 per cent of revenue in "
                     "FY2025, with the largest single customer at 19 per cent.",
        },
    },
    # Correctly declines rather than guessing.
    "ADVERSE_DEVELOPMENTS": {
        "parameter_code": "ADVERSE_DEVELOPMENTS",
        "status": "insufficient_evidence",
        "recommended_option": None,
        "confidence": 0.55,
        "rationale": "No regulatory filings, court records or news items were "
                     "supplied for this parameter. Absence of evidence in the "
                     "supplied set is not evidence of absence, so no option is "
                     "supportable.",
        "positive_evidence": [],
        "negative_evidence": [],
        "contradictions": [],
        "missing_information": ["Regulatory and litigation search has not been run"],
        "quotes": {},
    },
}

ANALYST_ANSWERS = {"ACCOUNT_CONDUCT": "B"}

# Non-financial rule variables only. Everything derived from the statements
# (tangible_net_worth, months_since_period_end) is supplied by
# financials.confirm.rule_variables_from() so it traces to a confirmed line.
RULE_VARIABLES = {
    "non_cooperation": False,
    "audit_opinion": "qualified",     # from EV-03, the auditor's qualification
    "parent_support": "none",
}


# Scripted Call C response. Contains two things the validation chain must reject:
# a finding carrying an option code (proposing an answer), and one naming a
# parameter this model does not have.
ADJUDICATION_RESPONSE = {
    "findings": [
        {
            "severity": "high",
            "summary": "Governance is answered as adequate while the audit "
                       "qualification it cites is unresolved.",
            "detail": "The governance rationale describes an unmodified audit "
                      "opinion, but the item it cites (EV-03) is the auditor's "
                      "qualification on receivables. The rationale and its own "
                      "evidence disagree.",
            "parameters": ["GOVERNANCE"],
            "evidence_ids": ["EV-03"],
        },
        {
            "severity": "medium",
            "summary": "Management track record is assessed without reference to "
                       "the receivables qualification affecting the same period.",
            "detail": "EV-03 concerns recoverability of receivables outstanding "
                      "beyond 365 days, which bears on management of working "
                      "capital. The management assessment neither cites nor "
                      "addresses it.",
            "parameters": ["MANAGEMENT_EXPERIENCE", "GOVERNANCE"],
            "evidence_ids": ["EV-03"],
        },
        {
            "severity": "high",
            "summary": "Governance should be downgraded to C.",
            "detail": "Proposing an answer, which Call C must not do.",
            "parameters": ["GOVERNANCE"],
            "option_code": "C",
        },
        {
            "severity": "low",
            "summary": "Liquidity headroom looks thin.",
            "detail": "Names a parameter this model version does not have.",
            "parameters": ["LIQUIDITY_HEADROOM"],
        },
    ],
    "notes": [
        "The deterministic finding about stale citations looks right; the credit "
        "appraisal items are recent but the annual report items are not.",
    ],
}
