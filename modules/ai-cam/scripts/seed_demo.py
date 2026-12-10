"""Seed the platform with a realistic master configuration — entirely through
the public APIs under maker-checker control (admin1 drafts + submits, admin2
approves), exactly as a business admin would (BRD AC-1).

    python scripts/seed_demo.py   # against a running stack (scripts/run_stack.py)
"""
from __future__ import annotations

import os
import sys
import time
from collections import deque

import httpx

# The CPS copy's gateway is on 8092 (CPS's own holds 8080); CAM_GATEWAY_PORT moves
# it, as it moves scripts/run_stack.py's, and CAM_BASE_URL names another host.
GATEWAY = (os.environ.get("CAM_BASE_URL")
           or f"http://localhost:{os.environ.get('CAM_GATEWAY_PORT') or 8092}")
PASSWORD = "Demo#2026"


def login(client: httpx.Client, username: str) -> dict:
    r = client.post(f"{GATEWAY}/api/auth/token",
                    json={"username": username, "password": PASSWORD})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# Seeding is a bulk operation behind the same rate limit that protects the API
# from a runaway client, and three calls per master means a realistic taxonomy
# (73 industries, 50 products, 26 prompts and their variants) trips it. Backing
# off is correct: the limit is not misconfigured, the seed is simply the one
# legitimate caller that hits it.
_RETRY_STATUS = (429, 503)
# Long enough to outlast the gateway's whole 60-second window, because a client
# that has spent its budget cannot be helped by a 2-second wait.
_RETRY_WAITS = (1.0, 5.0, 15.0, 30.0, 60.0)

# The gateway allows 300 requests per rolling minute per user
# (CAM_GATEWAY_RATE_LIMIT_PER_MINUTE). Publishing one master costs three calls,
# so a realistic master set is several times the budget. Pacing UNDER the limit
# beats absorbing 429s: the seed finishes in a predictable time instead of
# stalling for a full window each time it overruns.
_WINDOW_SECONDS = 60.0
_PACE_LIMIT = int(float(os.environ.get("CAM_SEED_PACE_PER_MINUTE", "240")))
_calls: deque[float] = deque()


def _pace() -> None:
    """Block just long enough that the next call stays inside the budget."""
    now = time.monotonic()
    while _calls and now - _calls[0] > _WINDOW_SECONDS:
        _calls.popleft()
    if len(_calls) >= _PACE_LIMIT:
        time.sleep(max(0.0, _WINDOW_SECONDS - (now - _calls[0])) + 0.1)
        return _pace()
    _calls.append(now)


def _post(client: httpx.Client, url: str, headers: dict, json: dict | None = None,
          allow: tuple[int, ...] = ()) -> httpx.Response:
    """POST, paced under the rate limit and retrying if it is hit anyway."""
    for wait in (*_RETRY_WAITS, None):
        _pace()
        r = client.post(url, headers=headers, json=json)
        if r.status_code in allow or r.status_code not in _RETRY_STATUS or wait is None:
            return r
        time.sleep(float(r.headers.get("retry-after") or wait))
    raise AssertionError("unreachable")


def publish(client: httpx.Client, maker: dict, checker: dict, mtype: str, key: str,
            payload: dict, note: str = "seed") -> int:
    """Create (or add a version) → submit → approve. Returns the published version."""
    r = _post(client, f"{GATEWAY}/api/masters/{mtype}", maker,
              {"key": key, "payload": payload, "change_note": note}, allow=(409,))
    if r.status_code == 409:  # item exists — add a new version instead
        r = _post(client, f"{GATEWAY}/api/masters/{mtype}/{key}/versions", maker,
                  {"payload": payload, "change_note": note})
        r.raise_for_status()
        version = r.json()["version_no"]
    else:
        r.raise_for_status()
        version = r.json()["versions"][-1]["version_no"]
    _post(client, f"{GATEWAY}/api/masters/{mtype}/{key}/versions/{version}/submit",
          maker).raise_for_status()
    _post(client, f"{GATEWAY}/api/masters/{mtype}/{key}/versions/{version}/approve",
          checker).raise_for_status()
    return version


def retire(client: httpx.Client, maker: dict, checker: dict, mtype: str, key: str,
           reason: str) -> bool:
    """Withdraw a master the bank no longer uses (maker proposes, checker approves).

    Needed because RENAMING a master means publishing a NEW key — the old item
    stays published, keeps appearing in the masters workbench, and keeps travelling
    in the environment-portability export bundle, which the import path accepts.
    So a rename that only publishes is a rename that leaves the old word alive in
    every environment seeded before it.

    Returns False when there is nothing to retire (a fresh database that never
    carried the old key), which is the normal case and not an error.
    """
    base = f"{GATEWAY}/api/masters/{mtype}/{key}/retire"
    r = _post(client, base, maker, {"reason": reason}, allow=(404, 409))
    if r.status_code in (404, 409):
        return False
    r = _post(client, f"{base}/approve", checker, allow=(404, 409))
    return r.status_code < 400


DOCTYPES = {
    "audited_financials": ("Audited financials", ["annual report", "audited accounts"],
                           ["balance sheet", "profit and loss", "auditor's report", "cash flow"]),
    "provisional_financials": ("Provisional financials", ["provisionals"],
                               ["provisional", "unaudited"]),
    "bank_statements": ("Bank statements", ["account statement"],
                        ["statement of account", "closing balance", "utilisation"]),
    "sanction_letter": ("Sanction letter", ["facility letter"],
                        ["sanction", "facility", "terms and conditions", "covenant"]),
    "credit_bureau_report": ("Credit bureau report", ["cibil", "bureau"],
                             ["bureau", "credit score", "dpd"]),
    "project_report": ("Project report", ["dpr"], ["project cost", "dscr", "implementation"]),
    "stock_audit_report": ("Stock audit report", ["asm report"],
                           ["stock audit", "drawing power", "inventory"]),
    "previous_cam": ("Previous CAM", ["last cam"], ["credit assessment memo", "previous review"]),
    # Risk-acceptance criteria are negotiated per obligor, so they are uploaded
    # against a party rather than published as a master (ADR-0010). Without a
    # doctype there is nothing to upload the sheet AS.
    "rac_criteria": ("Risk Acceptance Criteria", ["RAC", "TM-RAC", "risk acceptance sheet"],
                     ["risk acceptance criteria", "must be at least", "must be at most",
                      "classification:", "threshold"]),
}

INDUSTRIES = [
    ("mfg", "Manufacturing", "steel", "Steel"),
    ("mfg", "Manufacturing", "auto_components", "Auto Components"),
    ("svc", "Services", "it_services", "IT Services"),
    ("infra", "Infrastructure", "roads", "Roads & Highways"),
]

KPI_SETS = {
    "steel": [
        {"code": "ebitda_per_tonne", "name": "EBITDA per tonne", "unit": "INR/t",
         "definition": "Operating profit divided by tonnes sold", "polarity": "higher_better",
         "benchmark": "4500", "sections": ["industry_analysis", "financial_analysis"]},
        {"code": "capacity_utilisation", "name": "Capacity utilisation", "unit": "%",
         "definition": "Production as a share of installed capacity",
         "polarity": "higher_better", "benchmark": "80", "sections": ["industry_analysis"]},
        {"code": "net_debt_ebitda", "name": "Net debt / EBITDA", "unit": "x",
         "definition": "Leverage on operating cashflow", "polarity": "lower_better",
         "benchmark": "3.5", "sections": ["financial_analysis", "risk_mitigants"]},
    ],
    "it_services": [
        {"code": "attrition", "name": "Attrition rate", "unit": "%",
         "definition": "Trailing 12m voluntary attrition", "polarity": "lower_better",
         "benchmark": "18", "sections": ["industry_analysis"]},
        {"code": "utilisation", "name": "Billable utilisation", "unit": "%",
         "definition": "Billable hours over available hours", "polarity": "higher_better",
         "benchmark": "78", "sections": ["financial_analysis"]},
    ],
}

GLOBAL_RULES = {
    "section_code": "global_standing_rules", "section_name": "Global standing rules",
    "scope": "global", "source_doc_types": [], "uses_industry_kpis": False,
    "prompt_text": ("House-wide rules for every CAM section: use formal UK-English credit "
                    "language; never speculate on external ratings; state amounts in INR "
                    "crore as reported in sources; disclose every assumption explicitly."),
}

# Governed standing rules for the pipeline agents (tunable like any prompt,
# maker-checker controlled, carried by the export bundle).
AGENT_RULES = {
    "agent_extraction_rules":
        "Prefer audited figures over provisional ones when both exist; capture the "
        "financial year or period with every figure; never compute derived ratios.",
    "agent_summarisation_rules":
        "Every paragraph must be attributable to the extracted facts; keep covenant "
        "language verbatim from the sanction documents.",
    "agent_materiality_rules":
        "Treat as material: any exposure above INR 100 crore, any covenant with "
        "headroom under 10%, every KPI in the industry framework, and any "
        "year-on-year deterioration above 20%.",
    "agent_consistency_rules":
        "Figures must match the extracted facts exactly (no rounding drift); flag any "
        "statement that contradicts another section's figures for the same item.",
}

SECTION_PROMPTS = [
    ("exec_summary", "Executive Summary & Recommendation",
     "Draft the executive summary for {{borrower_name}} ({{industry_name}}, {{case_type}}, "
     "{{relationship}}). Summarise the credit ask, key strengths and key risks from "
     "{{doc:audited_financials}} and {{doc:sanction_letter}}. End with a recommendation "
     "placeholder for the analyst.",
     ["audited_financials", "sanction_letter"], False, True),
    # per-entity (see TEMPLATE): addressed to the party whose block is being
    # drafted, and naming that party's own industry
    ("borrower_profile", "Borrower Profile & Group Structure",
     "Describe {{subject_name}}'s business, promoters and group structure "
     "({{subject_role}} on the {{borrower_name}} transaction, industry "
     "{{industry_name}}), based on {{doc:audited_financials}} and {{doc:previous_cam}}.",
     ["audited_financials", "previous_cam"], False, False),
    ("industry_analysis", "Industry & Market Analysis",
     "Assess the {{industry_name}} industry outlook as it affects {{borrower_name}}. "
     "Evaluate the borrower against these industry KPIs:\n{{industry_kpis}}",
     ["audited_financials"], True, False),
    # per-entity (see TEMPLATE): addressed to {{subject_name}}, the party whose
    # block is being drafted, not to the transaction's borrower
    ("financial_analysis", "Financial Analysis",
     "Analyse the financial performance and position of {{subject_name}} "
     "({{subject_role}} on the {{borrower_name}} transaction, {{industry_name}}) using "
     "{{doc:audited_financials}} and {{doc:provisional_financials}}. Cover growth, "
     "profitability, leverage and liquidity. Apply relevant KPIs:\n{{industry_kpis}}",
     ["audited_financials", "provisional_financials"], True, False),
    ("banking_conduct", "Banking Conduct & Account Behaviour",
     "Review account conduct of {{borrower_name}} from {{doc:bank_statements}} and "
     "{{doc:credit_bureau_report}}: utilisation, overdrawals, bureau flags.",
     ["bank_statements", "credit_bureau_report"], False, False),
    ("facility_structure", "Facility Structure, Security & Covenants",
     "Set out the proposed facilities, security and covenants for {{borrower_name}} "
     "from {{doc:sanction_letter}}.",
     ["sanction_letter"], False, False),
    ("risk_mitigants", "Risk Analysis & Mitigants",
     "Identify the key credit risks for {{borrower_name}} and available mitigants, "
     "grounded on all mapped sources. Apply relevant KPIs:\n{{industry_kpis}}",
     ["audited_financials", "bank_statements", "sanction_letter"], True, False),
]

def _industry_prompt_variants() -> list[tuple[str, dict]]:
    """Industry wordings for the sections that ask for a metric framework.

    Built from the KPI sets rather than hand-written, for the same reason the
    bank's own format does it (scripts/format_prompt_variants.py): the framework a
    section used to receive by injection becomes the framework its prompt states,
    rendered by the same code, so the two can never drift.
    """
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    from cam.common.kpis import kpi_line, kpis_for_section
    from cam.services.master_config.variants import compose_key

    token = "{{industry_kpis}}"
    out: list[tuple[str, dict]] = []
    for code, name, text, sources, uses_kpis, _fixed in SECTION_PROMPTS:
        if token not in text:
            continue
        for industry_code, kpis in KPI_SETS.items():
            metrics = kpis_for_section(kpis, code)
            if not metrics:
                continue
            block = "\n".join(kpi_line(k) for k in metrics)
            out.append((compose_key(code, industry_code, ""), {
                "section_code": code, "section_name": name, "scope": "section",
                "industry_code": industry_code, "product_code": "",
                "prompt_text": text.replace(token, block),
                "source_doc_types": sources,
                "uses_industry_kpis": False,   # the framework is in the text now
                "uses_external_context": False}))
    return out


TEMPLATE = {
    "name": "Corporate CAM — ETB", "segment": "corporate", "relationship": "etb",
    # products this template can generate for (transaction screen offers only
    # product combinations a published template covers)
    "products": ["term_loan", "working_capital"],
    "template_instructions": ("House style: UK English, amounts in INR crore, neutral "
                              "analytical register. Where a section references prior-year "
                              "data, state the financial year explicitly."),
    "sections": [
        {"order": 1, "section_code": "exec_summary", "mandatory": True,
         "include_if_doctype": None, "length_guidance": "250 words", "fixed_format": True},
        # Assessed obligor by obligor (FR-D12): each block grounded on that
        # party's own papers and written under that party's own industry, which is
        # what makes a group spanning two sectors readable.
        {"order": 2, "section_code": "borrower_profile", "mandatory": True,
         "subject": "repayment_source", "commentary": "per_entity",
         "include_if_doctype": None, "length_guidance": "300 words", "fixed_format": False},
        {"order": 3, "section_code": "industry_analysis", "mandatory": True,
         "include_if_doctype": None, "length_guidance": "300 words", "fixed_format": False},
        {"order": 4, "section_code": "financial_analysis", "mandatory": True,
         "include_if_doctype": None, "length_guidance": "400 words", "fixed_format": False},
        {"order": 5, "section_code": "banking_conduct", "mandatory": True,
         "include_if_doctype": None, "length_guidance": "250 words", "fixed_format": False},
        {"order": 6, "section_code": "facility_structure", "mandatory": True,
         "include_if_doctype": None, "length_guidance": "300 words", "fixed_format": True},
        {"order": 7, "section_code": "risk_mitigants", "mandatory": True,
         "include_if_doctype": None, "length_guidance": "300 words", "fixed_format": False},
        {"order": 8, "section_code": "project_review", "mandatory": False,
         "include_if_doctype": "project_report", "length_guidance": "", "fixed_format": False},
    ],
    "required_doc_types": ["audited_financials", "bank_statements", "sanction_letter"],
}

PROJECT_PROMPT = ("project_review", "Project Review",
                  "Review the capital project of {{borrower_name}} from {{doc:project_report}}: "
                  "cost, means of finance, DSCR and implementation status.",
                  ["project_report"], False, False)


def seed(client: httpx.Client) -> dict:
    admin1 = login(client, "admin1")
    admin2 = login(client, "admin2")
    versions: dict[str, int] = {}

    # reference code lists (front-end dropdown sources) — published before templates
    #
    # WARNING: this is the E2E FIXTURE's own segment vocabulary, not the bank's.
    # It publishes to the same `segment` master key as the product baseline,
    # so running this seeder against a stack already carrying the bank's format
    # publishes a v2 that replaces corporate/institutional/privileged with these
    # three — orphaning the parent_code of all 50 products, since a product whose
    # segment no longer exists disappears from the dependent dropdown. Both
    # seeders are only ever run against their OWN data directory (e2e_demo.py
    # uses .data-e2e); keep it that way.
    versions["codelist:segment"] = publish(client, admin1, admin2, "codelists", "segment", {
        "name": "segment", "description": "Lending / relationship segment",
        "entries": [{"code": "corporate", "label": "Corporate", "active": True, "order": 1},
                    {"code": "fi", "label": "Financial Institution", "active": True, "order": 2},
                    {"code": "project_finance", "label": "Project Finance", "active": True, "order": 3}]})
    # WHAT KIND of application. `{{case_type}}` resolves from this — it used to
    # resolve from the SEGMENT, which can only be corporate/fi/project_finance
    # here, so the four shipped prompts that branch on "annual review" or "NTB"
    # were interrogating a value that could never hold either.
    versions["codelist:review_type"] = publish(
        client, admin1, admin2, "codelists", "review_type", {
            "name": "review_type",
            "description": "Nature of the credit application",
            "entries": [
                {"code": "ntb", "label": "NTB — new relationship", "active": True, "order": 1},
                {"code": "annual_review", "label": "Annual Review — unchanged basis",
                 "active": True, "order": 2},
                {"code": "enhancement", "label": "Enhancement / new money",
                 "active": True, "order": 3}]})
    versions["codelist:relationship"] = publish(client, admin1, admin2, "codelists", "relationship", {
        "name": "relationship", "description": "Borrower relationship with the bank",
        "entries": [{"code": "etb", "label": "Existing to Bank (ETB)", "active": True, "order": 1},
                    {"code": "ntb", "label": "New to Bank (NTB)", "active": True, "order": 2}]})
    versions["codelist:exposure_country"] = publish(
        client, admin1, admin2, "codelists", "exposure_country", {
            "name": "exposure_country",
            "description": "Country the transaction is exposed to",
            "entries": [{"code": "in", "label": "India", "active": True, "order": 1},
                        {"code": "sg", "label": "Singapore", "active": True, "order": 2},
                        {"code": "ae", "label": "United Arab Emirates", "active": True, "order": 3}]})
    # product is a DEPENDENT list: each entry names the segment it belongs to, so
    # the transaction screen filters products by the selected segment
    versions["codelist:product"] = publish(client, admin1, admin2, "codelists", "product", {
        "name": "product", "description": "Credit product", "parent_list": "segment",
        "entries": [
            {"code": "term_loan", "label": "Term Loan", "parent_code": "corporate",
             "active": True, "order": 1},
            {"code": "working_capital", "label": "Working Capital", "parent_code": "corporate",
             "active": True, "order": 2},
            {"code": "trade_finance", "label": "Trade Finance", "parent_code": "corporate",
             "active": True, "order": 3},
            {"code": "project_loan", "label": "Project Loan", "parent_code": "project_finance",
             "active": True, "order": 4},
            {"code": "fi_line", "label": "FI Credit Line", "parent_code": "fi",
             "active": True, "order": 5}]})

    for code, (name, synonyms, keywords) in DOCTYPES.items():
        versions[f"doctype:{code}"] = publish(client, admin1, admin2, "doctypes", code, {
            "code": code, "name": name, "description": name, "synonyms": synonyms,
            "keywords": keywords, "active": True})

    for sector_code, sector_name, code, name in INDUSTRIES:
        versions[f"industry:{code}"] = publish(client, admin1, admin2, "industries", code, {
            "sector_code": sector_code, "sector_name": sector_name,
            "industry_code": code, "industry_name": name})

    for industry_code, kpis in KPI_SETS.items():
        versions[f"kpi:{industry_code}"] = publish(client, admin1, admin2, "kpi-sets",
                                                   industry_code,
                                                   {"industry_code": industry_code, "kpis": kpis})

    versions["prompt:global"] = publish(client, admin1, admin2, "prompts",
                                        "global_standing_rules", GLOBAL_RULES)
    for rule_key, rule_text in AGENT_RULES.items():
        versions[f"prompt:{rule_key}"] = publish(client, admin1, admin2, "prompts", rule_key, {
            "section_code": rule_key,
            "section_name": rule_key.replace("_", " ").title(),
            "scope": "global", "source_doc_types": [], "uses_industry_kpis": False,
            "prompt_text": rule_text})
    # sections that benefit from external market/news context when a connector
    # is enabled (no effect while connectors stay off — the default)
    external_sections = {"industry_analysis", "risk_mitigants"}
    for code, name, text, sources, uses_kpis, _fixed in [*SECTION_PROMPTS, PROJECT_PROMPT]:
        versions[f"prompt:{code}"] = publish(client, admin1, admin2, "prompts", code, {
            "section_code": code, "section_name": name, "scope": "section",
            "prompt_text": text, "source_doc_types": sources,
            "uses_industry_kpis": uses_kpis,
            "uses_external_context": code in external_sections})
    # An INDUSTRY-SPECIFIC wording of one section, published after its base.
    # This is the shape the platform now expects: the metrics a section computes
    # are IN the prompt, not injected into it, so a steel transaction and an IT
    # services transaction reach the model with different words. Everything else
    # falls back to the base prompt.
    for key, payload in _industry_prompt_variants():
        versions[f"prompt:{key}"] = publish(client, admin1, admin2, "prompts", key, payload)

    versions["template:corp-etb"] = publish(client, admin1, admin2, "templates",
                                            "corp-etb", TEMPLATE)

    # ---- deviation checklist: credit policy only (bank-wide + exposure country).
    # Risk-acceptance criteria stopped being masters (ADR-0010): they are
    # negotiated per obligor and uploaded as a `rac_criteria` document, so the
    # demo transaction carries its own sheet rather than the bank publishing one.
    versions["policy:generic"] = publish(client, admin1, admin2, "policies", "generic", {
        "country_code": "generic", "name": "Group credit policy",
        "description": "Bank-wide policy applied to every proposal",
        "items": [
            {"code": "kyc_complete", "category": "onboarding", "severity": "breach",
             "requirement": "KYC and beneficial-ownership verification must be complete "
                            "for every borrower in the proposal.",
             "guidance": "Obtain and attach the KYC pack before submission.",
             "evidence_doc_types": []},
            {"code": "audited_accounts", "category": "financials", "severity": "deviation",
             "requirement": "Audited financial statements for the latest financial year "
                            "must be on file and analysed.",
             "guidance": "Where unaudited, obtain management accounts plus an auditor timeline.",
             "evidence_doc_types": ["audited_financials"]},
            {"code": "banking_conduct", "category": "conduct", "severity": "advisory",
             "requirement": "Bank statement conduct for the last 12 months must be reviewed "
                            "for returns, overdrawn days and irregularities.",
             "guidance": "", "evidence_doc_types": ["bank_statements"]}]})
    versions["policy:in"] = publish(client, admin1, admin2, "policies", "in", {
        "country_code": "in", "name": "India country credit policy",
        "description": "Additional requirements for facilities booked in India",
        "items": [
            {"code": "single_borrower_cap", "category": "exposure", "severity": "deviation",
             "requirement": "Aggregate exposure to a single borrower must not exceed 15% of "
                            "the bank's eligible capital base.",
             "guidance": "Exposures above the cap need Group Credit Committee approval.",
             "evidence_doc_types": ["sanction_letter"]},
            {"code": "security_perfection", "category": "security", "severity": "breach",
             "requirement": "Charge on primary security must be registered with the "
                            "Central Registry within 30 days of disbursement.",
             "guidance": "", "evidence_doc_types": []}]})
    return versions


if __name__ == "__main__":
    with httpx.Client(timeout=30.0) as client:
        try:
            versions = seed(client)
        except httpx.ConnectError:
            sys.exit("gateway not reachable — start the stack first: python scripts/run_stack.py")
    print(f"seeded {len(versions)} published master versions (maker-checker exercised on each)")
