"""Bulk masters maintenance via a single Excel workbook (FR-A12, extended).

An admin downloads a template workbook — one sheet per master type, with a
worked example row and a README — fills it in, and uploads it. Every row lands
as a DRAFT under maker-checker (never published directly), reusing the same
import path as the JSON bundle.

Cell conventions
----------------
* list cells (synonyms, keywords, source_doc_types, sections, ...) are
  separated by ``|`` (pipe); commas and newlines are also accepted.
* boolean cells accept TRUE/FALSE, 1/0, yes/no.
* a row is IGNORED when its key cell is blank, starts with ``#``, or starts
  with ``example`` — so the shipped example rows are safe to leave in place.

Columns are matched by header NAME, so column order does not matter and unknown
columns are ignored. Structural/referential validation is deferred to
``schemas.validate_payload`` at import time; this module only shapes rows into
master payloads and reports rows it cannot even parse.
"""
from __future__ import annotations

import io
import json
import math
from typing import Any

import openpyxl
from openpyxl.styles import Font

# ------------------------------------------------------------------ columns
DOCTYPE_COLS = ["code", "name", "description", "synonyms", "keywords", "active",
                "formats", "max_mb", "max_count", "feeds_sections"]
INDUSTRY_COLS = ["sector_code", "sector_name", "industry_code", "industry_name"]
PROMPT_COLS = ["section_code", "section_name", "scope", "prompt_text",
               "source_doc_types", "uses_industry_kpis", "uses_external_context",
               "uses_rac_parameters", "rendering_hints", "model", "temperature",
               "max_tokens", "checks", "external_queries"]
KPI_COLS = ["industry_code", "kpi_code", "kpi_name", "definition", "unit",
            "polarity", "benchmark", "sections", "numerator", "denominator"]
# One row per policy ITEM, grouped by policy_key — the same shape as kpi_sets,
# because a policy is a list of checks and a bank with a 200-item policy
# (ADR-0011) is not going to enter them one form at a time. The three
# country-level fields repeat on every row of a policy; the first non-blank wins.
POLICY_COLS = ["policy_key", "country_code", "policy_name", "description",
               "item_code", "requirement", "category", "severity", "guidance",
               "evidence_doc_types", "exception_family",
               "metric", "operator", "threshold", "unit", "basis"]
TEMPLATE_COLS = ["key", "name", "segment", "relationship", "template_instructions",
                 "required_doc_types"]
TEMPLATE_SECTION_COLS = ["template_key", "order", "section_code", "part", "mandatory",
                         "include_if_doctype", "length_guidance", "fixed_format",
                         "depends_on", "depends_on_all", "subject", "commentary"]
# one row per code-list entry; rows sharing a list_key form one list (e.g. segment)
# `parent_list` is a property of the LIST (like list_name) and `parent_code` of the
# ENTRY, so each sits next to what it qualifies. Sheets are mapped by header NAME,
# so a workbook downloaded before these columns existed still imports — it just
# carries no hierarchy, which is why the README warns about the blank cell.
CODELIST_COLS = ["list_key", "list_name", "description", "parent_list",
                 "code", "label", "parent_code", "active", "order"]
# one row per document type that expires (key: doctype_code). A type with no row
# never expires, so there is nothing to write for one.
VALIDITY_COLS = ["doctype_code", "valid_for", "unit", "measured_from", "note"]

EXAMPLES: dict[str, list[list[Any]]] = {
    "doctypes": [["example_audited_financials", "Audited financials",
                  "Annual audited accounts", "annual report|audited accounts",
                  "balance sheet|profit and loss|cash flow", True,
                  "pdf|docx", 25, 10, ""]],
    "industries": [["mfg", "Manufacturing", "example_steel", "Steel"]],
    "prompts": [["example_exec_summary", "Executive Summary", "section",
                 "Draft the executive summary for {{borrower_name}} using "
                 "{{doc:audited_financials}}.",
                 "audited_financials", False, False, False, "", "", "", "", ""]],
    "kpi_sets": [["example_steel", "ebitda_per_tonne", "EBITDA per tonne",
                  "Operating profit over tonnes sold", "INR/t", "higher_better",
                  "4500", "industry_analysis|financial_analysis", "flow", ""],
                 ["example_steel", "gross_leverage", "Gross Leverage (Debt/EBITDA)",
                  "Total debt over EBITDA", "x", "lower_better",
                  "<= 4.0x", "financial_analysis", "stock", "flow"]],
    "policies": [["example_ae", "ae", "UAE Country Credit Policy - Example",
                  "Additional requirements for facilities booked in the UAE",
                  "olmpl", "Group exposure must remain within the obligor's OLMPL.",
                  "exposure", "breach",
                  "State the de-risking plan and the timeline to return within OLMPL.",
                  "cad_report|financial_spreads", "credit_policy",
                  "Group exposure as a share of the obligor's OLMPL", "lte", "100", "%",
                  "as_reported"],
                 ["example_ae", "", "", "",
                  "kyc_complete", "KYC must be complete for every borrower.",
                  "onboarding", "breach", "Name the outstanding item and its owner.",
                  "kyc_pack", "documentation", "", "qualitative", "", "", ""]],
    "templates": [["example_corp_template", "Corporate CAM - Example", "corporate",
                   "etb", "House style: UK English, amounts in INR crore.",
                   "audited_financials|bank_statements"]],
    # exec_summary is displayed first (order 1) but depends on every other
    # section, so it is drafted LAST and consumes their output (depends_on_all).
    "template_sections": [["example_corp_template", 1, "exec_summary", "PART I: SUMMARY",
                           True, "", "250 words", True, "", True,
                           "repayment_source", "combined"],
                          ["example_corp_template", 2, "financial_analysis",
                           "PART II: ASSESSMENT", True, "", "", False, "", False,
                           "repayment_source", "per_entity"]],
    # The example teaches the hierarchy, because that is the part a filled sheet
    # gets wrong: `product` is a CHILD of `segment`, so every product row names
    # its parent list once and its parent entry per row.
    "codelists": [["example_segment", "Business segment", "Lending segment", "",
                   "corporate", "Corporate", "", True, 1],
                  ["example_segment", "Business segment", "Lending segment", "",
                   "sme", "SME", "", True, 2],
                  ["example_product", "Product", "Facility type", "example_segment",
                   "term_loan", "Term Loan", "corporate", True, 1],
                  ["example_product", "Product", "Facility type", "example_segment",
                   "overdraft_tod", "Temporary Overdraft (TOD)", "sme", True, 2]],
    "validities": [["example_industry_report", 1, "years", "period_end",
                    "An industry outlook describes a market at a moment"]],
}

_SHEET_COLS = {
    "codelists": CODELIST_COLS,
    "doctypes": DOCTYPE_COLS, "industries": INDUSTRY_COLS, "prompts": PROMPT_COLS,
    "kpi_sets": KPI_COLS, "policies": POLICY_COLS, "validities": VALIDITY_COLS,
    "templates": TEMPLATE_COLS, "template_sections": TEMPLATE_SECTION_COLS,
}

# master-type URL segment -> the workbook sheet(s) that make it up (for per-type
# download/upload). 'templates' spans two linked sheets.
TYPE_SHEETS = {
    "codelists": ["codelists"], "doctypes": ["doctypes"], "industries": ["industries"],
    "prompts": ["prompts"], "kpi-sets": ["kpi_sets"],
    "policies": ["policies"], "validities": ["validities"],
    "templates": ["templates", "template_sections"],
}

README_LINES = [
    "CAM master configuration — bulk upload template",
    "",
    "Fill in one row per master entry, then upload this workbook on the "
    "Masters > Bulk import screen (or POST it to /api/masters/bulk-upload).",
    "",
    "Every imported entry lands as a DRAFT — it must still be submitted and "
    "approved by a different admin (maker-checker) before it takes effect.",
    "",
    "Conventions:",
    "  - List cells (synonyms, keywords, source_doc_types, sections, ...) use "
    "'|' to separate values, e.g.  balance sheet|profit and loss",
    "  - Boolean cells accept TRUE/FALSE.",
    "  - The prompts sheet's 'checks' cell is JSON: which critics the section "
    "gets and its structural contract, e.g. "
    '{\"materiality\": false, \"structure\": true, \"tables\": 1, '
    '\"table_specs\": [{\"rows\": [\"Funded Limit\", \"Sub-Total\"], '
    '\"totals\": [{\"row\": \"Sub-Total\", \"of\": [\"Funded Limit\", \"PSR Limit\"]}]}]}. '
    "  - The prompts sheet's 'external_queries' cell is a JSON ARRAY: what this "
    "section asks the outside world, e.g. "
    '[{"kind": "search", "query": "{{industry_name}} outlook {{exposure_countries}}", '
    '"recency_days": 730}, {"kind": "news", "query": "{{subject_name}} litigation", '
    '"recency_days": 365}]. `kind` is news or search; `query` may name '
    "{{borrower_name}}, {{subject_name}}, {{industry_name}}, {{exposure_countries}}, "
    "{{case_type}}, {{relationship}}, {{presentation_currency}} or {{today}}. "
    "It requires uses_external_context TRUE, and a section that declares none "
    "receives the run-level default (the borrower and its industry). Same "
    "blank-cell warning as 'checks'.",
    "Leave it BLANK only if the section really has no contract — an import "
    "creates a new version, so a blank cell on a section that had one publishes "
    "it with the contract removed. Copy the current value from Masters > the "
    "section > Checks.",
    "  - The same replace-not-merge rule governs the codelists sheet's "
    "'parent_list' and 'parent_code' cells: uploading a DEPENDENT list (product "
    "depends on segment) with those blank publishes the list FLAT, so every "
    "product would offer under every segment. Fill them, or edit the list on the "
    "Masters screen instead of by workbook.",
    "  - A row is IGNORED if its first (key) cell is blank, starts with '#', "
    "or starts with 'example' — so the example rows below are safe to keep.",
    "",
    "Dependency order is handled for you on import: document types and "
    "industries first, then prompts, KPI sets, templates, policies, and document "
    "validity last.",
    "",
    "Sheets:",
    "  codelists          — one row per code-list entry; rows sharing a list_key "
    "(e.g. segment, relationship) form one list. A DEPENDENT list names its "
    "parent list in 'parent_list' (same value on every row of that list) and "
    "each entry names the parent entry it belongs to in 'parent_code'; leave "
    "'parent_code' blank for an entry valid under every parent",
    "  doctypes           — one row per document type (key column: code)",
    "  industries         — one row per industry (key column: industry_code)",
    "  prompts            — one row per section/agent prompt (key: section_code)",
    "  kpi_sets           — one row per KPI; rows sharing an industry_code form "
    "one KPI set",
    "  policies           — one row per policy ITEM; rows sharing a policy_key "
    "form one country's credit policy. 'country_code', 'policy_name' and "
    "'description' describe the policy, so they are only needed on its first "
    "row. Leave 'operator' blank (or 'qualitative') for a requirement with no "
    "measurable test — a threshold nobody set is worse than none",
    "  validities         — one row per document type that expires (key column: "
    "doctype_code). 'valid_for' is a whole number of 'unit' (months or years), 1 month "
    "to 10 years; 'measured_from' is period_end (the end of the period its label "
    "names) or received (when the platform received it). A type with no row never "
    "expires.",
    "  templates          — one row per CAM template (key column: key)",
    "  template_sections  — one row per template section, linked by template_key",
    "",
    "Annualisation (kpi_sets): 'numerator' and 'denominator' declare what each side "
    "of a ratio is, and annualisation is worked out from the pair. Use 'flow' for an "
    "amount earned or spent DURING the period (revenue, EBITDA, interest, tonnes "
    "sold) — this is the only kind that is ever scaled. Use 'stock' for a balance at "
    "the reporting date (debt, inventory, equity, a room count). Use 'flow_annual' "
    "for a period measure the definition already states annually (trailing twelve "
    "months, rated annual capacity) — it must NOT be scaled again. Use 'schedule' "
    "for a contractual amount over a stated window (a forward repayment schedule); "
    "like a stock it does not scale, and pairing it with a six-month cash flow is "
    "what prints a false covenant breach. The rule: the 'flow' side is annualised "
    "whenever the other side is not also 'flow'. So flow/flow cancels and is left "
    "alone, flow/stock and flow/schedule and flow/flow_annual scale the flow, and "
    "nothing else is touched. Leave both blank for a metric that is not a ratio.",
    "Section subject (template_sections): 'subject' is who the section is written "
    "about — 'transaction' (the deal itself: structure, facility terms, security) "
    "or 'repayment_source' (the obligors, or the guarantors/insurers where "
    "repayment depends wholly on them, who are then assessed in the obligor's "
    "place). 'commentary' is 'combined' for one commentary spanning every party, "
    "or 'per_entity' for one block per party, each drafted only from that party's "
    "own documents. 'per_entity' requires subject='repayment_source': there is "
    "only one transaction, so there is nothing to iterate.",
    "Part grouping (template_sections): 'part' is an optional heading label (e.g. "
    "'PART I: CREDIT REQUEST') printed once above the first section carrying it. "
    "Sections sharing a part must be consecutive in 'order'; leave blank for a "
    "document with no part structure.",
    "Section interlinking (template_sections): 'depends_on' lists section_codes "
    "whose drafted output feeds this section (and which must finish first); "
    "'depends_on_all'=TRUE means depend on every other section — e.g. an "
    "executive summary that is written last and consumes the whole memo. The "
    "dependency graph must be acyclic.",
]


# ------------------------------------------------------------------ build
def _append_sheet(wb, sheet: str) -> None:
    cols = _SHEET_COLS[sheet]
    w = wb.create_sheet(sheet)
    w.append(cols)
    for c in range(1, len(cols) + 1):
        w.cell(row=1, column=c).font = Font(bold=True)
        w.column_dimensions[w.cell(row=1, column=c).column_letter].width = 22
    for row in EXAMPLES.get(sheet, []):
        w.append(row)


def _workbook(readme: list[str], sheets: list[str]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "README"
    for line in readme:
        ws.append([line])
    ws.column_dimensions["A"].width = 100
    for sheet in sheets:
        _append_sheet(wb, sheet)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_template_workbook() -> bytes:
    """The combined workbook — one sheet per master type (bundle upload)."""
    return _workbook(README_LINES, list(_SHEET_COLS.keys()))


def build_type_workbook(mtype_segment: str) -> bytes:
    """A single-master-type workbook (per-master download). 'templates' spans its
    two linked sheets (templates + template_sections)."""
    sheets = TYPE_SHEETS[mtype_segment]
    readme = [f"CAM masters — bulk upload: {mtype_segment}", ""] + README_LINES[2:]
    return _workbook(readme, sheets)


# ------------------------------------------------------------------ parse helpers
def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _list(v: Any) -> list[str]:
    text = _s(v).replace("\n", "|").replace(",", "|")
    return [x.strip() for x in text.split("|") if x.strip()]


def _bool(v: Any, default: bool = False) -> bool:
    if v is None or _s(v) == "":
        return default
    if isinstance(v, bool):
        return v
    return _s(v).lower() in ("true", "1", "yes", "y")


def _skip_key(v: Any) -> bool:
    k = _s(v).lower()
    return (not k) or k.startswith("#") or k.startswith("example")


def _num(v: Any, kind: str):
    """int/float coercion; raises ValueError with a friendly message."""
    if v is None or _s(v) == "":
        return None
    if isinstance(v, bool):
        raise ValueError(f"expected a {kind}, got a boolean")
    try:
        return int(float(v)) if kind == "int" else float(v)
    except (TypeError, ValueError, OverflowError):
        # OverflowError: int(float("1e400")) -> int(inf); re-raise as a per-row
        # ValueError the row handlers already convert to a reported error.
        raise ValueError(f"'{_s(v)}' is not a valid {kind}")


def _sheet_rows(wb, sheet: str, cols: list[str], key_col: str | None = None,
                errors: list | None = None):
    """Yield (excel_row_no, {col: value}) for a sheet, mapping by header name.
    Missing sheet -> nothing. If key_col is given, the sheet has populated data
    rows, but that column is absent from the header, append a sheet-level error
    (so a recased/renamed/deleted key header is not silent data loss) and yield
    nothing."""
    if sheet not in wb.sheetnames:
        return
    ws = wb[sheet]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return
    header = [_s(h) for h in rows[0]]
    data = [(n, raw) for n, raw in enumerate(rows[1:], start=2)
            if not (raw is None or all(c is None or _s(c) == "" for c in raw))]
    if key_col and errors is not None and data and key_col not in header:
        errors.append({"sheet": sheet, "row": 1,
                       "message": f"key column '{key_col}' not found in the header row; "
                                  "column headers must match the template exactly"})
        return
    idx = {name: header.index(name) for name in cols if name in header}
    for excel_row, raw in data:
        rowd = {name: (raw[i] if i < len(raw) else None) for name, i in idx.items()}
        yield excel_row, rowd


# ------------------------------------------------------------------ parse
def parse_workbook(raw: bytes) -> tuple[list[dict], list[dict]]:
    """Return (entries, errors).

    entries: [{"mtype","key","payload"}]  (unsorted; the importer orders them)
    errors:  [{"sheet","row","message"}]  (rows that could not be shaped)
    """
    errors: list[dict] = []
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        return [], [{"sheet": "-", "row": 0,
                     "message": "file is not a readable .xlsx workbook"}]

    entries: list[dict] = []
    try:
        entries += _parse_codelists(wb, errors)
        entries += _parse_doctypes(wb, errors)
        entries += _parse_industries(wb, errors)
        entries += _parse_prompts(wb, errors)
        entries += _parse_kpi_sets(wb, errors)
        entries += _parse_policies(wb, errors)
        entries += _parse_validities(wb, errors)
        entries += _parse_templates(wb, errors)
    finally:
        wb.close()
    return entries, errors


def parse_type_workbook(mtype_segment: str, raw: bytes) -> tuple[list[dict], list[dict]]:
    """Parse a SINGLE master type's workbook (per-master upload). Same row shaping
    as parse_workbook, restricted to the sheet(s) that make up this type."""
    errors: list[dict] = []
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        return [], [{"sheet": "-", "row": 0, "message": "file is not a readable .xlsx workbook"}]
    entries: list[dict] = []
    try:
        for parser in _TYPE_PARSERS[mtype_segment]:
            entries += parser(wb, errors)
    finally:
        wb.close()
    return entries, errors


def _parse_codelists(wb, errors) -> list[dict]:
    grouped: dict[str, dict] = {}
    for rn, r in _sheet_rows(wb, "codelists", CODELIST_COLS, "list_key", errors):
        if _skip_key(r.get("list_key")):
            continue
        code = _s(r.get("code"))
        if not code:
            errors.append({"sheet": "codelists", "row": rn, "message": "code is required"})
            continue
        try:
            order = _num(r.get("order"), "int")
        except ValueError as exc:
            errors.append({"sheet": "codelists", "row": rn, "message": str(exc)})
            continue
        lk = _s(r.get("list_key"))
        g = grouped.setdefault(lk, {"description": "", "parent_list": "", "entries": []})
        if not g["description"]:
            g["description"] = _s(r.get("description")) or _s(r.get("list_name"))
        # a list-level property carried on every row: first non-empty wins, so it
        # need only be filled once per list
        if not g["parent_list"]:
            g["parent_list"] = _s(r.get("parent_list"))
        g["entries"].append({"code": code, "label": _s(r.get("label")) or code,
                             "parent_code": _s(r.get("parent_code")),
                             "active": _bool(r.get("active"), True),
                             "order": order if order is not None else 0})
    return [{"mtype": "codelist", "key": lk,
             "payload": {"name": lk, "description": g["description"],
                         "parent_list": g["parent_list"], "entries": g["entries"]}}
            for lk, g in grouped.items()]


def _parse_doctypes(wb, errors) -> list[dict]:
    out = []
    for rn, r in _sheet_rows(wb, "doctypes", DOCTYPE_COLS, "code", errors):
        if _skip_key(r.get("code")):
            continue
        try:
            fc = {}
            formats = _list(r.get("formats"))
            if formats:
                fc["formats"] = formats
            mb, count = _num(r.get("max_mb"), "int"), _num(r.get("max_count"), "int")
            if mb is not None:
                fc["max_mb"] = mb
            if count is not None:
                fc["max_count"] = count
        except ValueError as exc:
            errors.append({"sheet": "doctypes", "row": rn, "message": str(exc)})
            continue
        payload = {"code": _s(r.get("code")), "name": _s(r.get("name")),
                   "description": _s(r.get("description")),
                   "synonyms": _list(r.get("synonyms")),
                   "keywords": _list(r.get("keywords")),
                   "active": _bool(r.get("active"), True),
                   "feeds_sections": _list(r.get("feeds_sections"))}
        if fc:
            payload["file_constraints"] = fc
        out.append({"mtype": "doctype", "key": payload["code"], "payload": payload})
    return out


def _parse_industries(wb, errors) -> list[dict]:
    out = []
    for _rn, r in _sheet_rows(wb, "industries", INDUSTRY_COLS, "industry_code", errors):
        if _skip_key(r.get("industry_code")):
            continue
        payload = {"sector_code": _s(r.get("sector_code")),
                   "sector_name": _s(r.get("sector_name")),
                   "industry_code": _s(r.get("industry_code")),
                   "industry_name": _s(r.get("industry_name"))}
        out.append({"mtype": "industry", "key": payload["industry_code"], "payload": payload})
    return out


def _parse_prompts(wb, errors) -> list[dict]:
    out = []
    for rn, r in _sheet_rows(wb, "prompts", PROMPT_COLS, "section_code", errors):
        if _skip_key(r.get("section_code")):
            continue
        try:
            overrides = {}
            if _s(r.get("model")):
                overrides["model"] = _s(r.get("model"))
            temp = _num(r.get("temperature"), "float")
            if temp is not None:
                overrides["temperature"] = temp
            mt = _num(r.get("max_tokens"), "int")
            if mt is not None:
                overrides["max_tokens"] = mt
        except ValueError as exc:
            errors.append({"sheet": "prompts", "row": rn, "message": str(exc)})
            continue
        payload = {"section_code": _s(r.get("section_code")),
                   "section_name": _s(r.get("section_name")),
                   "scope": _s(r.get("scope")) or "section",
                   "prompt_text": _s(r.get("prompt_text")),
                   "source_doc_types": _list(r.get("source_doc_types")),
                   "uses_industry_kpis": _bool(r.get("uses_industry_kpis")),
                   "uses_external_context": _bool(r.get("uses_external_context")),
                   "uses_rac_parameters": _bool(r.get("uses_rac_parameters")),
                   "rendering_hints": _s(r.get("rendering_hints"))}
        # `checks` is a nested contract — table specs, row lists, totals — so a
        # spreadsheet can only carry it as JSON in one cell. It is carried rather
        # than omitted because an import CREATES A NEW VERSION: a prompt round-
        # tripped through a workbook that could not express its checks would come
        # back with the structural contract silently gone, and approving that
        # draft would publish a section nobody was checking any more.
        raw_checks = _s(r.get("checks"))
        if raw_checks:
            try:
                parsed_checks = json.loads(raw_checks)
            except ValueError as exc:
                errors.append({"sheet": "prompts", "row": rn,
                               "message": f"checks is not valid JSON: {exc}"})
                continue
            if not isinstance(parsed_checks, dict):
                errors.append({"sheet": "prompts", "row": rn,
                               "message": "checks must be a JSON object"})
                continue
            payload["checks"] = parsed_checks
        # `external_queries` is a LIST of objects, so the same one-JSON-cell
        # treatment as `checks`, and for the same reason: an import creates a new
        # version, and a workbook that could not carry them would round-trip a
        # section back with its web queries silently gone — approving that draft
        # would publish a section that had quietly stopped consulting anything.
        raw_queries = _s(r.get("external_queries"))
        if raw_queries:
            try:
                parsed_queries = json.loads(raw_queries)
            except ValueError as exc:
                errors.append({"sheet": "prompts", "row": rn,
                               "message": f"external_queries is not valid JSON: {exc}"})
                continue
            if not isinstance(parsed_queries, list):
                errors.append({"sheet": "prompts", "row": rn,
                               "message": "external_queries must be a JSON array"})
                continue
            payload["external_queries"] = parsed_queries
        if overrides:
            payload["model_overrides"] = overrides
        out.append({"mtype": "prompt", "key": payload["section_code"], "payload": payload})
    return out


def _parse_kpi_sets(wb, errors) -> list[dict]:
    grouped: dict[str, list[dict]] = {}
    for rn, r in _sheet_rows(wb, "kpi_sets", KPI_COLS, "industry_code", errors):
        if _skip_key(r.get("industry_code")):
            continue
        code = _s(r.get("kpi_code"))
        if not code:
            errors.append({"sheet": "kpi_sets", "row": rn, "message": "kpi_code is required"})
            continue
        grouped.setdefault(_s(r.get("industry_code")), []).append({
            "code": code, "name": _s(r.get("kpi_name")),
            "definition": _s(r.get("definition")), "unit": _s(r.get("unit")),
            "polarity": _s(r.get("polarity")),
            "benchmark": _s(r.get("benchmark")) or None,
            "sections": _list(r.get("sections")),
            "numerator": _s(r.get("numerator")) or None,
            "denominator": _s(r.get("denominator")) or None})
    return [{"mtype": "kpi_set", "key": ind, "payload": {"industry_code": ind, "kpis": kpis}}
            for ind, kpis in grouped.items()]


def _parse_policies(wb, errors) -> list[dict]:
    """One policy per policy_key, its items in sheet order.

    The Policies tab offered Excel template and Excel upload buttons that always
    404'd, because this type had no sheet — so a bank's own credit policy was
    reachable only through a form that entered one item at a time, and the
    combined workbook left the type out entirely.
    """
    grouped: dict[str, dict] = {}
    for rn, r in _sheet_rows(wb, "policies", POLICY_COLS, "policy_key", errors):
        if _skip_key(r.get("policy_key")):
            continue
        key = _s(r.get("policy_key"))
        code = _s(r.get("item_code"))
        if not code:
            errors.append({"sheet": "policies", "row": rn,
                           "message": "item_code is required"})
            continue
        entry = grouped.setdefault(key, {"country_code": "", "name": "",
                                         "description": "", "items": []})
        # The policy's own three fields repeat on every one of its rows; the
        # first non-blank wins, so a later blank cell cannot erase them.
        for field, column in (("country_code", "country_code"),
                              ("name", "policy_name"), ("description", "description")):
            if not entry[field]:
                entry[field] = _s(r.get(column))
        item = {"code": code, "requirement": _s(r.get("requirement")),
                "category": _s(r.get("category")),
                "guidance": _s(r.get("guidance")),
                "evidence_doc_types": _list(r.get("evidence_doc_types")),
                "metric": _s(r.get("metric")), "threshold": _s(r.get("threshold")),
                "unit": _s(r.get("unit"))}
        # Blank cells fall back to the model's own defaults rather than being
        # written as "", which would fail the Literal and reject the workbook.
        for field, column in (("severity", "severity"),
                              ("exception_family", "exception_family"),
                              ("operator", "operator")):
            value = _s(r.get(column))
            if value:
                item[field] = value
        basis = _s(r.get("basis"))
        item["basis"] = basis or None
        entry["items"].append(item)
    out = []
    for key, entry in grouped.items():
        # country_code defaults to the key, which is what it is for every
        # shipped policy ('ae', 'generic') and what the type's docstring says
        out.append({"mtype": "policy", "key": key,
                    "payload": {**entry, "country_code": entry["country_code"] or key}})
    return out


def _parse_validities(wb, errors) -> list[dict]:
    """One document validity rule per row. `valid_for` must be a WHOLE number:
    `_num(v, "int")` is int(float(v)) and would import 1.5 years as 1 year,
    silently shortening the bank's rule, so a fraction is a row error instead.
    Unit and basis are lower-cased (an admin types "Months"); anything else is
    left to the validator, which names the field."""
    out = []
    for rn, r in _sheet_rows(wb, "validities", VALIDITY_COLS, "doctype_code", errors):
        if _skip_key(r.get("doctype_code")):
            continue
        raw = r.get("valid_for")
        try:
            number = _num(raw, "float")          # refuses text and booleans
        except ValueError:
            number = math.nan
        # One plain sentence for text, a boolean, a fraction or an overflow alike:
        # `_num`'s own "is not a valid float" names a type the admin never chose.
        if number is not None and (not math.isfinite(number) or number != int(number)):
            errors.append({"sheet": "validities", "row": rn,
                           "message": f"valid_for: a whole number of months or years, "
                                      f"not '{_s(raw)}'"})
            continue
        payload = {"doctype_code": _s(r.get("doctype_code")),
                   "valid_for": int(number) if number is not None else None,
                   "unit": _s(r.get("unit")).lower(),
                   "measured_from": _s(r.get("measured_from")).lower(),
                   "note": _s(r.get("note"))}
        out.append({"mtype": "validity", "key": payload["doctype_code"], "payload": payload})
    return out


def _parse_templates(wb, errors) -> list[dict]:
    sections: dict[str, list[dict]] = {}
    for rn, r in _sheet_rows(wb, "template_sections", TEMPLATE_SECTION_COLS,
                             "template_key", errors):
        if _skip_key(r.get("template_key")):
            continue
        try:
            order = _num(r.get("order"), "int")
        except ValueError as exc:
            errors.append({"sheet": "template_sections", "row": rn, "message": str(exc)})
            continue
        sections.setdefault(_s(r.get("template_key")), []).append({
            "order": order if order is not None else 1,
            "section_code": _s(r.get("section_code")),
            "part": _s(r.get("part")),
            "mandatory": _bool(r.get("mandatory"), True),
            "include_if_doctype": _s(r.get("include_if_doctype")) or None,
            "length_guidance": _s(r.get("length_guidance")),
            "fixed_format": _bool(r.get("fixed_format")),
            "depends_on": _list(r.get("depends_on")),
            "depends_on_all": _bool(r.get("depends_on_all")),
            "subject": _s(r.get("subject")) or "transaction",
            "commentary": _s(r.get("commentary")) or "combined"})

    out, consumed = [], set()
    for _rn, r in _sheet_rows(wb, "templates", TEMPLATE_COLS, "key", errors):
        if _skip_key(r.get("key")):
            continue
        key = _s(r.get("key"))
        consumed.add(key)
        payload = {"name": _s(r.get("name")), "segment": _s(r.get("segment")),
                   "relationship": _s(r.get("relationship")),
                   "template_instructions": _s(r.get("template_instructions")),
                   "sections": sorted(sections.get(key, []), key=lambda s: s["order"]),
                   "required_doc_types": _list(r.get("required_doc_types"))}
        out.append({"mtype": "template", "key": key, "payload": payload})

    # section rows keyed to a template that never appears -> flag, don't drop silently
    for orphan in sorted(set(sections) - consumed):
        errors.append({"sheet": "template_sections", "row": 0,
                       "message": f"template_key '{orphan}' has section rows but no matching "
                                  "row in the templates sheet"})
    return out


# per-master-type parsers (used by parse_type_workbook). 'templates' spans the
# templates + template_sections sheets, both handled by _parse_templates.
_TYPE_PARSERS = {
    "codelists": [_parse_codelists], "doctypes": [_parse_doctypes],
    "industries": [_parse_industries], "prompts": [_parse_prompts],
    "kpi-sets": [_parse_kpi_sets], "policies": [_parse_policies],
    "validities": [_parse_validities], "templates": [_parse_templates],
}
