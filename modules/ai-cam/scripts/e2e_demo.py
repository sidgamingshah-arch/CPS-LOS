"""End-to-end acceptance walkthrough of BRD §9 (Definition of Done, v1),
driven entirely through the gateway against a real running stack.

    python scripts/e2e_demo.py          # starts its own stack on a fresh data dir

AC-1  masters end-to-end under maker-checker, rollback demonstrated
AC-2  upload → auto-tag → correct tags → template → generation → edit →
      finalise → DOCX/PDF download, one session
AC-3  conversational edit with in-chat upload → tracked suggestion → accept/reject
AC-4  audit trail reconstructs full lineage for the CAM
AC-5  no client-visible credentials; model plane closed to end users
AC-6  public-document retrieval through the gateway, under the deployment rule:
      the master switch for documents from the internet ships off, and a lookup
      is refused until one business admin switches it on, the flip audited;
      then an uncleared country sends nothing anywhere, the analyst gets the
      fallback, a country decision needs its sign-off, the counts and the trail
      record it; an industry-library lookup is held to the same gate

The stack runs with the retrieval demo overlay OFF (CAM_RETRIEVAL_DEMO_CLEAR_ALL
=false), so no country is cleared and AC-6 makes no outbound request at all: this
container has no route to GLEIF, SerpApi or any regulator, and a walkthrough that
depended on one would be testing the proxy.
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_stack import ROOT, Stack  # noqa: E402
from seed_demo import GATEWAY, login, publish, seed  # noqa: E402

DATA_DIR = ROOT / ".data-e2e"
EXPORT_DIR = DATA_DIR / "exports"
SAMPLE_DIR = DATA_DIR / "samples"
EICAR = r"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"

# Narrative AND the statements behind it, as audited accounts actually carry both.
# The line items reconcile with the narrative — EBITDA 766.0 on revenue 4,210.0 is
# the 18.2% margin, and debt 1,150.0 less cash 205.0 is close to the stated net
# debt — so the ratios a draft computes from them are checkable against the prose.
# The prose alone gave the citation pass nothing to compute FROM.
# Audited accounts as they are actually written: the STATEMENTS, then commentary
# on them.
#
# The order matters twice over. The extraction agent takes the first N facts, so
# line items placed after the narrative fall off the end; and it discards
# sentences under 15 characters, so a bare "EBITDA 766.0." disappears — taking
# every leverage ratio with it. Hence the fuller line labels.
#
# The narrative deliberately does NOT restate the ratios. Accounts state line
# items and a memo computes from them, so leverage, net leverage, cover and margin
# have to be DERIVED here rather than lifted — which is what exercises the
# figure-level citation path for computed figures. Cash is kept clear of the
# interest figure: at 205.0 against interest of 208.0, both (1,150.0 − 205.0) and
# (1,150.0 − 208.0) over 766.0 round to 1.23, and the sample would manufacture an
# ambiguous derivation of its own making.
# One line per statement line, the way a financial statement is actually laid out
# — and the way it has to be laid out here. Rendered as one flowing paragraph,
# fpdf wrapped it at the page width and text extraction handed back
# "(External) 1,150.0." with "Total Debts" stranded on the line above, so the
# label no longer identified the figure and no leverage ratio could be formed.
FIN_LINES = [
    "Acme Steel Ltd - Audited Financial Statements FY2025. Auditor's report: unqualified.",
    # The STATEMENTS. Labels are given in full because the extraction agent
    # discards sentences under 15 characters: a bare "EBITDA 766.0." disappears,
    # taking every leverage ratio with it.
    "Sales Revenue 4,210.0.",
    "EBITDA (before exceptional items) 766.0.",
    "Gross interest expense 208.0.",
    "Total Debts (External) 1,150.0.",
    "Ending Cash + Marketable Securities 240.0.",
    "Total Equity 2,100.0.",
    # Then the commentary, which deliberately does NOT restate the ratios.
    # Accounts state line items and a memo computes from them, so leverage, net
    # leverage, cover and margin have to be DERIVED — which is what exercises the
    # citation path for computed figures. Cash is also kept clear of the interest
    # figure: at 205.0 against interest of 208.0, both (1,150.0 - 205.0) and
    # (1,150.0 - 208.0) over 766.0 round to 1.23, and the sample would manufacture
    # an ambiguous derivation of its own making.
    "Revenue for FY2025 stood at Rs. 4,210 crore, up 12.5% year on year.",
    "Capacity utilisation reached 82% on installed capacity of 3.2 million tonnes.",
    "Cash flow from operations was Rs. 610 crore.",
]
FIN_TEXT = " ".join(FIN_LINES)

STMT_TEXT = (
    "Statement of account - Acme Steel Ltd, working capital account, June 2026. "
    "Closing balance Rs. 12.4 crore. Average utilisation of sanctioned limits was 74% "
    "over the last 6 months. No overdrawals observed. Interest serviced on time.")

SANCTION_TEXT = (
    "Sanction letter - facility terms and conditions for Acme Steel Ltd. "
    "Fund-based working capital limit of Rs. 400 crore and term loan of Rs. 250 crore. "
    "Covenant: net debt to EBITDA not to exceed 3.5. Covenant: promoter shareholding "
    "to remain above 51%. Security: first pari-passu charge on current assets.")

BUREAU_TEXT = ("bureau,credit score,dpd\nAcme Steel Ltd,780,0\n"
               "Note: no suit-filed records; credit score 780; zero DPD in 36 months.")

PREV_CAM_TEXT = ("Credit Assessment Memo - previous review of Acme Steel Ltd (FY2024). "
                 "Facilities renewed at Rs. 600 crore. Conduct satisfactory. "
                 "Promoted by the Mehta family; flagship of the Acme group with two "
                 "subsidiaries in downstream processing.")

STOCK_AUDIT_TEXT = ("Stock audit report - Acme Steel Ltd, Q1 FY2027. Inventory verified at "
                    "Rs. 420 crore; receivables Rs. 380 crore. Drawing power computed at "
                    "Rs. 310 crore against outstanding of Rs. 296 crore. No adverse findings.")

_passed: list[str] = []


def ok(ac: str, message: str) -> None:
    print(f"  ✔ {message}")
    _passed.append(ac)


# The risk-acceptance sheet the relationship team uploads for this obligor
# (ADR-0010). Deliberately written as a bank would write it — prose, a reference
# column, thresholds closed up against their units — because the extraction step
# has to read a document composed for a human. One criterion is stated without a
# basis on purpose: the reader must record that absence rather than assume the
# accounts are annual.
RAC_SHEET_TEXT = """RISK ACCEPTANCE CRITERIA — ACME STEEL LTD
Approved by: Group Credit Committee
Every criterion below is a condition of risk acceptance for this obligor.

RAC_LEV_01  Total Debt / EBITDA must be at most 2.00x, tested on an annualised basis. \
Classification: deviation.
RAC_DSCR_02  Debt Service Cover Ratio must be at least 1.25x, tested against the forward \
twelve-month schedule. Classification: breach.
RAC_TEN_03  Facility tenor must be at most 7 years. Classification: advisory.
RAC_UTIL_04  Capacity utilisation must be at least 70%. Classification: deviation.
"""


def make_samples() -> dict[str, Path]:
    from docx import Document as Docx
    from fpdf import FPDF

    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    for line in FIN_LINES:
        pdf.multi_cell(180, 6, line)
    fin = SAMPLE_DIR / "Acme_audited_financials_FY2025.pdf"
    pdf.output(str(fin))

    docx = Docx()
    docx.add_heading("Sanction Letter", level=1)
    for line in SANCTION_TEXT.split(". "):
        docx.add_paragraph(line)
    sanction = SAMPLE_DIR / "Acme_sanction_letter.docx"
    docx.save(str(sanction))

    stmt = SAMPLE_DIR / "Acme_bank_statement_Jun2026.txt"
    stmt.write_text(STMT_TEXT)
    bureau = SAMPLE_DIR / "Acme_credit_bureau_report.csv"
    bureau.write_text(BUREAU_TEXT)
    malware = SAMPLE_DIR / "vendor_invoice.txt"
    malware.write_text(EICAR)
    stock = SAMPLE_DIR / "Acme_stock_audit_report_Q1.txt"
    stock.write_text(STOCK_AUDIT_TEXT)
    rac = SAMPLE_DIR / "Acme_risk_acceptance_criteria.txt"
    rac.write_text(RAC_SHEET_TEXT)

    repo = DATA_DIR / "repository"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "previous_cam_acme_fy2024.txt").write_text(PREV_CAM_TEXT)
    return {"fin": fin, "sanction": sanction, "stmt": stmt, "bureau": bureau,
            "malware": malware, "stock": stock, "rac": rac}


def upload(client: httpx.Client, headers: dict, case_id: str, path: Path,
           origin: str | None = None, period_label: str | None = None) -> dict:
    data = {}
    if origin:
        data["origin"] = origin
    if period_label:
        data["period_label"] = period_label
    with open(path, "rb") as fh:
        r = client.post(f"{GATEWAY}/api/cases/{case_id}/documents",
                        files={"file": (path.name, fh)}, data=data, headers=headers)
    assert r.status_code == 201, f"upload {path.name}: {r.status_code} {r.text}"
    return r.json()


def ac1_masters(client: httpx.Client) -> None:
    print("\nAC-1 — masters under maker-checker, with rollback")
    versions = seed(client)
    ok("AC1", f"{len(versions)} master versions published via draft→submit→approve")

    admin1, admin2 = login(client, "admin1"), login(client, "admin2")
    # maker-checker enforced: maker cannot approve own change
    r = client.post(f"{GATEWAY}/api/masters/doctypes/project_report/versions",
                    headers=admin1, json={"payload": {
                        "code": "project_report", "name": "Project report (amended)",
                        "description": "amended", "synonyms": ["dpr"],
                        "keywords": ["project cost"], "active": True},
                        "change_note": "amend"})
    v2 = r.json()["version_no"]
    client.post(f"{GATEWAY}/api/masters/doctypes/project_report/versions/{v2}/submit",
                headers=admin1)
    r = client.post(f"{GATEWAY}/api/masters/doctypes/project_report/versions/{v2}/approve",
                    headers=admin1)
    assert r.status_code == 409 and r.json()["error"]["code"] == "maker_checker_violation", r.text
    ok("AC1", "maker cannot approve own change (maker_checker_violation)")
    client.post(f"{GATEWAY}/api/masters/doctypes/project_report/versions/{v2}/approve",
                headers=admin2).raise_for_status()

    # one-click rollback: clone v1 → new draft → publish
    r = client.post(f"{GATEWAY}/api/masters/doctypes/project_report/versions/1/rollback",
                    headers=admin1)
    v3 = r.json()["version_no"]
    client.post(f"{GATEWAY}/api/masters/doctypes/project_report/versions/{v3}/submit",
                headers=admin1).raise_for_status()
    client.post(f"{GATEWAY}/api/masters/doctypes/project_report/versions/{v3}/approve",
                headers=admin2).raise_for_status()
    item = client.get(f"{GATEWAY}/api/masters/doctypes/project_report", headers=admin1).json()
    assert item["published_version"] == v3
    payload = client.get(f"{GATEWAY}/api/masters/doctypes/project_report/versions/{v3}",
                         headers=admin1).json()["payload"]
    assert payload["name"] == "Project report"  # v1 content restored
    diff = client.get(f"{GATEWAY}/api/masters/doctypes/project_report/diff?from=2&to=3",
                      headers=admin1).json()["diff"]
    assert "amended" in diff
    ok("AC1", f"rollback demonstrated: v{v2} (amended) → v{v3} restores v1 payload; diff view works")

    # configuration portability: published masters export/import as a bundle
    bundle = client.get(f"{GATEWAY}/api/masters/export-bundle", headers=admin1).json()
    report = client.post(f"{GATEWAY}/api/masters/import-bundle", headers=admin1,
                         json={"masters": bundle["masters"]}).json()
    assert report["errors"] == [] and report["created"] == [] and report["updated"] == []
    ok("AC1", f"masters bundle: {len(bundle['masters'])} published masters export/import "
              "round-trip cleanly (identical entries skipped)")


def ac2_case_to_download(client: httpx.Client, samples: dict) -> tuple[dict, str, dict]:
    print("\nAC-2 — upload → auto-tag → correct → generate → edit → finalise → download")
    analyst = login(client, "analyst1")
    client.put(f"{GATEWAY}/api/auth/preferences", headers=analyst,
               json={"tonality": "crisp", "structure_bias": "bullets",
                     "table_usage": "auto", "length": "standard"}).raise_for_status()

    # a full transaction: exposure country + products (a group proposal, so
    # documents can be attributed to individual borrowers)
    r = client.post(f"{GATEWAY}/api/cases", headers=analyst,
                    json={"borrower_name": "Acme Steel Ltd", "segment": "corporate",
                          "relationship": "etb", "industry_code": "steel",
                          # WHAT KIND of application: `{{case_type}}` resolves
                          # from this, and four shipped prompts branch on it
                          "review_type": "annual_review",
                          "exposure_countries": ["in"],
                          "products": ["term_loan", "working_capital"],
                          "group_proposal": True,
                          "borrowers": ["Acme Auto Components Pvt Ltd"],
                          # the second obligor is in a different sector, so its
                          # blocks are written under ITS industry, not the group's
                          "party_industries": {"Acme Auto Components Pvt Ltd":
                                               "auto_components"}})
    assert r.status_code == 201, r.text
    case = r.json()
    assert case["exposure_countries"] == ["in"]
    assert case["products"] == ["term_loan", "working_capital"]
    assert len(case["borrowers"]) == 2, case["borrowers"]
    stated = {p["name"]: p["industry_code"] for p in case["parties"] if p["industry_code"]}
    assert stated == {"Acme Auto Components Pvt Ltd": "auto_components"}, stated
    ok("AC2", f"transaction created for {case['borrower_name']} "
              f"(exposure {'+'.join(c.upper() for c in case['exposure_countries'])}, products "
              f"{'+'.join(case['products'])}, group of {len(case['borrowers'])}, "
              "the second obligor in its own sector)")

    # multi-file UX = strictly sequential single-file backend submissions (NFR-07)
    docs = {}
    docs["fin"] = upload(client, analyst, case["id"], samples["fin"], period_label="FY2025")
    docs["stmt"] = upload(client, analyst, case["id"], samples["stmt"])
    docs["sanction"] = upload(client, analyst, case["id"], samples["sanction"])
    docs["bureau"] = upload(client, analyst, case["id"], samples["bureau"])
    # the obligor's own risk-acceptance sheet — a document, not a master (ADR-0010)
    docs["rac"] = upload(client, analyst, case["id"], samples["rac"])
    quarantined = upload(client, analyst, case["id"], samples["malware"])
    assert quarantined["status"] == "quarantined" and quarantined["quarantine_reason"]
    ok("AC2", f"VAF quarantined the EICAR file ({quarantined['quarantine_reason'][:50]}…), "
              "other files unaffected")

    r = client.post(f"{GATEWAY}/api/cases/{case['id']}/pull", headers=analyst,
                    json={"source": "repository", "external_ref": "previous_cam_acme_fy2024.txt"})
    assert r.status_code == 201, r.text
    docs["prev"] = r.json()

    expected = {"fin": "audited_financials", "stmt": "bank_statements",
                "sanction": "sanction_letter", "bureau": "credit_bureau_report",
                "prev": "previous_cam", "rac": "rac_criteria"}
    for key, want in expected.items():
        tags = docs[key]["tags"]
        assert tags, f"no auto tag on {key}: {docs[key]}"
        got = tags[0]["doctype_code"]
        assert got == want, f"{key}: auto-tagged {got}, expected {want}"
    ok("AC2", "auto-tagging classified all 5 usable documents correctly (with confidence scores)")

    # analyst corrections: confirm one tag, add provisionals as a second tag (split-tag)
    fin_tag = docs["fin"]["tags"][0]
    client.patch(f"{GATEWAY}/api/documents/{docs['fin']['id']}/tags/{fin_tag['id']}",
                 headers=analyst, json={"confirmed": True}).raise_for_status()
    r = client.post(f"{GATEWAY}/api/documents/{docs['fin']['id']}/tags", headers=analyst,
                    json={"doctype_code": "provisional_financials", "period_label": "FY2026"})
    assert r.status_code == 201, r.text
    ok("AC2", "tag review: confirmed the auto tag, added a second doctype tag manually")

    r = client.get(f"{GATEWAY}/api/cases/{case['id']}/completeness?template_key=corp-etb",
                   headers=analyst)
    comp = r.json()
    assert comp["missing"] == [], comp
    ok("AC2", f"completeness check vs template: required={len(comp['required'])}, missing=0")

    r = client.post(f"{GATEWAY}/api/runs", headers=analyst,
                    json={"case_id": case["id"], "template_key": "corp-etb"})
    assert r.status_code == 202, r.text
    run = r.json()
    assert run["applied_preferences"]["source"] == "user"
    assert run["master_versions"]["template"] >= 1 and run["master_versions"]["prompts"]

    deadline = time.monotonic() + 120
    while run["status"] in ("queued", "running"):
        assert time.monotonic() < deadline, f"run stuck: {run['status']}"
        time.sleep(1.0)
        run = client.get(f"{GATEWAY}/api/runs/{run['id']}", headers=analyst).json()
    statuses = {s["section_code"]: s["status"] for s in run["sections"]}
    assert run["status"] == "complete", (run["status"], statuses)
    assert statuses.pop("project_review") == "skipped"  # conditional section, no DPR on case
    assert set(statuses.values()) == {"complete"}
    assert run["cam_id"]
    # The case lifecycle status is an ADVISORY notification from the output service
    # to the document service (see output.update_case_status: "fail-open — a broken
    # status update must never block CAM operations"), so it lands a moment after
    # the run turns terminal. Asserting it in the same breath as the run status made
    # this check fail on a ~50ms ordering wobble. Poll it briefly instead: the
    # contract is that it arrives, not that it is simultaneous.
    deadline = time.monotonic() + 15
    while True:
        case_state = client.get(f"{GATEWAY}/api/cases/{case['id']}", headers=analyst).json()
        if case_state["status"] == "drafted" or time.monotonic() > deadline:
            break
        time.sleep(0.5)
    assert case_state["status"] == "drafted", case_state["status"]
    ok("AC2", f"async generation complete: {len(statuses)} sections drafted, 1 conditional "
              f"section skipped, model={run['model_identity']}; case moved to 'drafted'")

    # agentic pipeline: extraction → summarisation → materiality → consistency,
    # with the revision loop bounded by the agent_revision_limit setting
    fin = next(s for s in run["sections"] if s["section_code"] == "financial_analysis")
    agents_seq = [t["agent"] for t in fin["agent_trace"]]
    assert agents_seq[:2] == ["extraction", "summarisation"], agents_seq
    assert fin["facts_count"] > 0
    materiality = fin["checks"]["materiality"]
    consistency = fin["checks"]["consistency"]
    assert materiality["passed"] is True and consistency["passed"] is True, fin["checks"]
    limit = client.get(f"{GATEWAY}/api/masters/settings",
                       headers=login(client, "admin1")).json()["agent_revision_limit"]
    assert 0 <= materiality["revisions"] <= limit, (materiality["revisions"], limit)
    ok("AC2", f"agentic pipeline ran {len(agents_seq)} agent steps: materiality passed "
              f"after {materiality['revisions']} revision(s) (bounded at {limit}), "
              f"consistency passed, {fin['facts_count']} facts extracted")

    # the transaction's INDUSTRY picked the prompt: this is a steel borrower, and
    # the bank has published a steel wording of Financial Analysis, so that is what
    # wrote the section — every other section fell back to its base prompt
    variant_served = {s["section_code"]: s["prompt_key"] for s in run["sections"]
                      if s.get("prompt_key") and s["prompt_key"] != s["section_code"]}
    assert set(variant_served) == {"financial_analysis", "industry_analysis", "risk_mitigants"}, \
        variant_served
    assert run["master_versions"]["prompt_keys"]["financial_analysis"] == \
        "financial_analysis__steel__any"
    ok("AC2", f"industry-specific prompts resolved for {len(variant_served)} of "
              f"{len(run['sections'])} sections (steel), the rest on their base prompt; "
              "the run records which prompt master wrote each one")

    # FR-D12 + per-party industry: Borrower Profile is drafted obligor by obligor,
    # and the second obligor is in a sector the bank has published no wording for —
    # so its block falls back to the section's prompt but is still NAMED as its own
    # industry. A silent relabel is the defect this guards: an auto-components
    # subsidiary written up as a steel mill.
    profile = next(s for s in run["sections"] if s["section_code"] == "borrower_profile")
    assert sorted(profile.get("subjects") or []) == ["Acme Auto Components Pvt Ltd",
                                                    "Acme Steel Ltd"], profile.get("subjects")
    assert profile.get("subject_industries") in ([], None, ["auto_components"], ["steel"]), \
        profile.get("subject_industries")
    profile_cam = next(s for s in client.get(f"{GATEWAY}/api/cams/{run['cam_id']}",
                                            headers=analyst).json()["sections"]
                       if s["section_code"] == "borrower_profile")
    assert "### Acme Auto Components Pvt Ltd" in profile_cam["content"], profile_cam["content"][:400]
    assert "Auto Components" in profile_cam["content"]
    assert "### Acme Steel Ltd" in profile_cam["content"]
    ok("AC2", "Borrower Profile drafted obligor by obligor: each block written under "
              "its OWN party's industry (the subsidiary as Auto Components, not as "
              "the group's Steel), falling back to the section prompt where the bank "
              "has published no sector wording")

    # FR-D04: every figure in a drafted section traced back to the fact behind it,
    # INCLUDING the computed ones. The offline provider computes the ratios a real
    # draft computes (leverage, cover, margin), so the derivation path is exercised
    # here and not only in unit tests — a stand-in that never performed arithmetic
    # made the demo silent on exactly the figures this feature exists for.
    ev = client.get(
        f"{GATEWAY}/api/runs/{run['id']}/sections/financial_analysis/evidence",
        headers=analyst).json()
    ev_block = ev["blocks"][0]
    assert ev_block["facts"], "no extracted facts to cite"
    assert ev_block["summary"]["figures"] > 0, ev_block["summary"]
    assert ev_block["summary"]["quoted"] > 0, ev_block["summary"]
    quoted = next(c for c in ev_block["citations"] if c["kind"] == "quoted")
    cited_fact = ev_block["facts"][quoted["fact_indexes"][0]]
    # the citation resolves to a real source and a real sentence, and the figure
    # is actually in that sentence — a citation pointing at the wrong quote is
    # worse than none, because the reviewer stops checking
    assert cited_fact["source"] and cited_fact["quote"]
    assert quoted["figure"].replace(".", "") in \
        cited_fact["quote"].replace(",", "").replace(".", ""), (quoted, cited_fact)
    # and no figure inside the section is claimed as derived from a YEAR
    for c in ev_block["citations"]:
        for d in c.get("derivations", []):
            for i in d["fact_indexes"]:
                v = ev_block["facts"][i]["value"]
                assert not (v.isdigit() and 1900 <= int(v) <= 2100), (c, ev_block["facts"][i])
    summary = run["sections"][0].get("citation_summary")
    assert summary is not None, "the run view carries citation counts"

    # A COMPUTED figure cites the statements it is computed from. Checked across
    # the memo rather than in one section, because which section carries a ratio
    # depends on which documents were mapped to it.
    derived = []
    for row in run["sections"]:
        if not (row.get("citation_summary") or {}).get("derived"):
            continue
        blocks = client.get(
            f"{GATEWAY}/api/runs/{run['id']}/sections/{row['section_code']}/evidence",
            headers=analyst).json()["blocks"]
        for blk in blocks:
            for c in blk["citations"]:
                if c["kind"] != "derived":
                    continue
                top = c["derivations"][0]
                # the arithmetic must actually reproduce the figure from the cited
                # operands — a derivation that does not is a false citation
                values = [float(blk["facts"][i]["value"]) for i in top["fact_indexes"]]
                if top["operation"] == "ratio":
                    got = values[0] / values[1]
                elif top["operation"] == "percent":
                    got = values[0] / values[1] * 100
                elif top["operation"] == "net_ratio":
                    got = (values[0] - values[1]) / values[2]
                else:
                    got = float(c["figure"])
                places = len(c["figure"].split(".")[1]) if "." in c["figure"] else 0
                assert round(got, places) == float(c["figure"]), (c, values)
                derived.append((row["section_code"], c["figure"], top["operation"]))
    assert derived, "no computed figure was traced to its operands"
    # Which arithmetic forms appear depends on the line items the sample documents
    # carry, so the assertion is on the arithmetic being re-checkable and on more
    # than one form being exercised — not on a fixed mix this fixture happens to
    # produce. All four forms are held by tests/test_citations.py.
    operations = {op for _s, _f, op in derived}
    assert len(operations) >= 2, sorted(operations)
    ok("AC2", f"figure-level citations: {ev_block['summary']['figures']} figures in "
              f"Financial Analysis, {ev_block['summary']['quoted']} traced to the source "
              f"sentence behind them; {len(derived)} computed figures across the memo "
              "traced to the statements they are computed FROM, arithmetic re-checked "
              f"({', '.join(sorted({op for _s, _f, op in derived}))})")

    cam = client.get(f"{GATEWAY}/api/cams/{run['cam_id']}", headers=analyst).json()

    # FR-D09: the deviation agent assessed the memo against the resolved policy +
    # RAC checklist and wrote its own (non-editable) section
    deviations = next((s for s in cam["sections"] if s["section_code"] == "_deviations"), None)
    assert deviations is not None, [s["section_code"] for s in cam["sections"]]
    body = deviations["content"]
    # the renderer prints "## <section name>"; the content must not repeat it
    assert deviations["name"] == "Policy & RAC Deviations"
    assert not body.lstrip().startswith("#"), body[:120]
    # ADR-0012: the two halves are reported APART, in their own vocabularies
    assert "credit-policy check(s)" in body and "risk-acceptance parameter(s)" in body
    assert "### Credit policy" in body and "### Risk-acceptance criteria (TM-RAC)" in body
    # a departure from appetite is an exception to justify, not a failed control
    assert "not a breach of a control" in body, body
    versions = run["master_versions"]["checklist"]
    # the credit POLICY still resolves from masters: bank-wide plus the exposure
    # country, each contributing version captured
    assert set(versions["policy"]) == {"generic", "in"}, versions
    # ...and RISK ACCEPTANCE resolves from the UPLOADED SHEET. A document has no
    # version number, so the snapshot is document identity — the hash is what
    # lets an auditor say which sheet the memo was judged against, and the
    # criterion count is what proves the sheet was read rather than merely filed.
    sheets = versions["rac_documents"]
    assert len(sheets) == 1, sheets
    sheet = sheets[0]
    assert sheet["document_id"] == docs["rac"]["id"], (sheet, docs["rac"]["id"])
    assert sheet["sha256"] == docs["rac"]["sha256"], sheet
    assert sheet["criteria"] == 4 and sheet["unreadable"] is False, sheet
    # A finding is attributed by the NAME of the policy or sheet it came from, never
    # by its key: the memo is read by a credit committee and `policy:in:...` is a
    # platform identifier. The refs are still on the stored findings, checked below.
    assert "India country credit policy" in body, body
    assert "policy:in:" not in body, body
    assert "rac:rac_criteria:" not in body, body
    # the basis stated in the sheet's prose survived into what the agent assessed
    assert "forward twelve-month schedule" in body, body
    # ...and a criterion the sheet left unqualified did NOT acquire one
    tenor = next(line for line in body.splitlines() if "Facility tenor" in line)
    assert "tested" not in tenor, tenor
    dev_job = next(s for s in run["sections"] if s["section_code"] == "_deviations") \
        if any(s["section_code"] == "_deviations" for s in run["sections"]) else None
    checked = (dev_job or {}).get("checks", {}).get("deviation", {})
    # the counts are kept per half: a control being met and a parameter sitting
    # inside an envelope are not the same statement, so they are never pooled
    policy, rac = checked.get("policy") or {}, checked.get("rac") or {}
    assert set(policy) >= {"items", "deviation", "compliant", "not_assessable"}, checked
    assert set(rac) >= {"items", "outside", "within", "not_positioned"}, checked
    assert rac["items"] == sheet["criteria"], (rac, sheet)
    # a parameter is never silently favourable: with nothing positioned it is
    # disclosed as unpositioned, never counted as within appetite
    assert rac["outside"] + rac["within"] + rac["not_positioned"] == rac["items"], rac
    ok("AC2", f"policy & RAC assessment kept apart: {policy['items']} credit-policy control(s) "
              f"from the {'+'.join(c.upper() for c in case['exposure_countries'])} masters "
              f"({policy['deviation']} deviation, {policy['compliant']} compliant, "
              f"{policy['not_assessable']} not assessable), and {rac['items']} target-market "
              f"parameter(s) READ OUT of the obligor's uploaded sheet "
              f"({rac['outside']} exception(s), {rac['within']} within, "
              f"{rac['not_positioned']} not positioned) — attributed by hash, basis preserved "
              "from the sheet's prose")
    return case, run["id"], cam


def ac3_workspace(client: httpx.Client, samples: dict, case: dict, run_id: str,
                  cam: dict) -> dict:
    print("\nAC-3 — workspace: inline edit, conversational edit with in-chat upload, HITL")
    analyst = login(client, "analyst1")
    cam_id = cam["id"]
    fin = next(s for s in cam["sections"] if s["section_code"] == "financial_analysis")
    trailer = next(s for s in cam["sections"] if s["section_code"] == "_gaps")
    # FR-D05: the trailer must disclose the skipped conditional section
    assert "Sections skipped" in trailer["content"] and "Project Review" in trailer["content"]

    # inline edit: autosave then a named version, with optimistic locking
    edited = fin["content"] + "\n\nAnalyst note: leverage remains comfortable at 1.24."
    r = client.put(f"{GATEWAY}/api/cams/{cam_id}/sections/{fin['id']}", headers=analyst,
                   json={"content": edited, "base_version_no": fin["current_version_no"]})
    assert r.status_code == 200, r.text
    v_after = r.json()["version_no"]
    r = client.put(f"{GATEWAY}/api/cams/{cam_id}/sections/{fin['id']}", headers=analyst,
                   json={"content": edited, "version_name": "analyst-pass-1",
                         "base_version_no": v_after})
    assert r.status_code == 200, r.text
    stale = client.put(f"{GATEWAY}/api/cams/{cam_id}/sections/{fin['id']}", headers=analyst,
                       json={"content": "x", "base_version_no": 1})
    assert stale.status_code == 409
    ok("AC3", "inline edit with autosave, named version and edit-conflict protection")

    # conversational edit grounded on an in-chat upload (FR-E05)
    chat_doc = upload(client, analyst, case["id"], samples["stock"], origin="chat")
    assert chat_doc["tags"] and chat_doc["tags"][0]["doctype_code"] == "stock_audit_report"
    r = client.post(f"{GATEWAY}/api/cams/{cam_id}/chat", headers=analyst,
                    json={"scope": "section", "section_id": fin["id"],
                          "message": "Re-analyse working capital using the new stock audit report",
                          "attached_document_ids": [chat_doc["id"]]})
    assert r.status_code == 200, r.text
    suggestion = r.json()["suggestion"]
    assert suggestion and suggestion["status"] == "pending" and suggestion["diff"]
    assert "310" in suggestion["proposed_content"]  # figure from the in-chat document
    r = client.post(f"{GATEWAY}/api/cams/{cam_id}/suggestions/{suggestion['id']}/accept",
                    headers=analyst)
    assert r.status_code == 200, r.text
    section = next(s for s in client.get(f"{GATEWAY}/api/cams/{cam_id}",
                                         headers=analyst).json()["sections"]
                   if s["id"] == fin["id"])
    assert "310" in section["content"]
    ok("AC3", "in-chat upload → tracked suggestion (pending) → accept applied it as a new version")

    r = client.post(f"{GATEWAY}/api/cams/{cam_id}/chat", headers=analyst,
                    json={"scope": "section", "section_id": fin["id"],
                          "message": "shorten this section"})
    s2 = r.json()["suggestion"]
    # human-in-the-loop gate: cannot finalise with a pending AI proposal
    r = client.post(f"{GATEWAY}/api/cams/{cam_id}/finalise", headers=analyst)
    assert r.status_code == 409
    client.post(f"{GATEWAY}/api/cams/{cam_id}/suggestions/{s2['id']}/reject",
                headers=analyst, json={"reason": "keep the detail"}).raise_for_status()
    ok("AC3", "second suggestion rejected; finalise correctly blocked while it was pending")

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    draft_docx = client.get(f"{GATEWAY}/api/cams/{cam_id}/export.docx", headers=analyst)
    assert draft_docx.content[:2] == b"PK"
    r = client.post(f"{GATEWAY}/api/cams/{cam_id}/finalise", headers=analyst)
    assert r.status_code == 200 and r.json()["status"] == "final"
    final_docx = client.get(f"{GATEWAY}/api/cams/{cam_id}/export.docx", headers=analyst)
    final_pdf = client.get(f"{GATEWAY}/api/cams/{cam_id}/export.pdf", headers=analyst)
    assert final_docx.content[:2] == b"PK" and final_pdf.content[:4] == b"%PDF"
    (EXPORT_DIR / "CAM_Acme_draft.docx").write_bytes(draft_docx.content)
    (EXPORT_DIR / "CAM_Acme_final.docx").write_bytes(final_docx.content)
    (EXPORT_DIR / "CAM_Acme_final.pdf").write_bytes(final_pdf.content)
    case_state = client.get(f"{GATEWAY}/api/cases/{case['id']}", headers=analyst).json()
    assert case_state["status"] == "finalised", case_state["status"]
    ok("AC3", f"finalised; DOCX ({len(final_docx.content)//1024} KB) and PDF "
              f"({len(final_pdf.content)//1024} KB) downloaded to {EXPORT_DIR}")
    return {"cam_id": cam_id}


def ac4_lineage(client: httpx.Client, cam_id: str, run_id: str) -> None:
    print("\nAC-4 — audit trail reconstructs full lineage")
    auditor = login(client, "auditor1")
    r = client.get(f"{GATEWAY}/api/audit/lineage/cam/{cam_id}", headers=auditor)
    assert r.status_code == 200, r.text
    lineage = r.json()
    record = lineage["run_record"]
    assert record["master_versions"]["template"] >= 1
    assert record["master_versions"]["prompts"]["financial_analysis"] >= 1
    assert record["master_versions"]["kpi_set"] >= 1
    assert record["model_identity"]
    assert record["applied_preferences"]["tonality"] == "crisp"
    hashes = [d.get("sha256") for d in lineage["document_hashes"] if d.get("sha256")]
    assert len(hashes) >= 5
    edit_actions = {e["action"] for e in lineage["edits"]}
    assert {"cam.section_edited", "cam.suggestion_accepted", "cam.suggestion_rejected",
            "cam.finalised"} <= edit_actions
    ok("AC4", f"lineage: template/prompt/KPI versions + model + preferences + "
              f"{len(hashes)} document hashes + {len(lineage['edits'])} edit events")

    tag_events = client.get(f"{GATEWAY}/api/audit/events?action=tag.auto_applied&limit=20",
                            headers=auditor).json()["events"]
    # `method` is stored provenance: it must name what actually classified the
    # document. This harness runs the OFFLINE provider, so `offline` is the correct
    # value and `llm` would be a false claim in the audit trail — it used to record
    # `llm` regardless of which provider ran.
    methods = {e["detail"].get("method") for e in tag_events}
    assert methods == {"offline"}, methods
    ok("AC4", f"document tagging audited on all {len(tag_events)} auto-tags with the "
              "method that actually ran (method=offline, ai_first mode)")

    chain = client.get(f"{GATEWAY}/api/audit/verify-chain", headers=auditor).json()
    assert chain["intact"] is True and chain["checked"] > 40
    exported = client.get(f"{GATEWAY}/api/audit/export?format=csv", headers=auditor)
    assert exported.status_code == 200 and len(exported.text.splitlines()) > 40
    ok("AC4", f"hash chain intact over {chain['checked']} events; auditor CSV export works")

    # The run's own rows against its trail (ADR-0045): every job that settled,
    # and the run's end, has its event, and none disagrees with the run.
    r = client.get(f"{GATEWAY}/api/runs/{run_id}/audit-completeness", headers=auditor)
    assert r.status_code == 200, r.text
    check = r.json()
    assert check["state"] == "complete", check
    assert check["found"] == check["expected"] and check["expected"] >= 4, check
    ok("AC4", f"audit record complete for the run: {check['found']} of "
              f"{check['expected']} expected events on the trail, none disagreeing")


def ac5_security(client: httpx.Client) -> None:
    print("\nAC-5 — security posture")
    r = client.get(f"{GATEWAY}/api/cases")
    assert r.status_code == 401
    analyst = login(client, "analyst1")
    r = client.post(f"{GATEWAY}/api/genai/generate", headers=analyst, json={})
    assert r.status_code == 403  # NFR-10: model plane closed to end users
    r = client.post(f"{GATEWAY}/api/auth/token",
                    json={"username": "analyst1", "password": "Demo#2026"})
    body = r.json()
    assert "password" not in str(body).lower() or "password_hash" not in str(body)
    # the sign-in payload carries identity, roles and the resolved capabilities the
    # SPA gates affordances on — and still no credential material
    assert set(body["user"].keys()) == {"id", "username", "display_name", "email",
                                        "roles", "active", "capabilities"}
    assert "case:read" in body["user"]["capabilities"]
    ok("AC5", "unauthenticated calls rejected at the gateway; GenAI plane closed to user "
              "tokens; no credential material in any client-visible payload")


def ac6_retrieval(client: httpx.Client, case: dict) -> None:
    print("\nAC-6 — public-document retrieval, deployment rule (no country cleared)")
    analyst = login(client, "analyst1")
    reviewer = login(client, "reviewer1")
    admin = login(client, "admin1")
    auditor = login(client, "auditor1")

    # The master switch for documents from the internet ships off (ADR-0042):
    # a lookup is refused before anything is written, and the cards are told.
    status = client.get(f"{GATEWAY}/api/retrieval/status", headers=analyst).json()
    assert status == {"internet_documents": "off"}, status
    r = client.post(f"{GATEWAY}/api/retrieval/lookups", headers=analyst, json={
        "case_id": case["id"], "legal_name": "Acme Steel DE Holdings", "country": "DE",
        "kinds": ["annual_report"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "internet_documents_off", r.text
    assert client.get(f"{GATEWAY}/api/retrieval/lookups?case_id={case['id']}",
                      headers=analyst).json()["items"] == []
    # One business admin switches it on: no maker-checker, and the flip has an
    # event of its own on the trail
    current = client.get(f"{GATEWAY}/api/masters/settings", headers=admin).json()
    assert current["internet_documents_enabled"] is False, current
    r = client.put(f"{GATEWAY}/api/masters/settings", headers=admin,
                   json={"internet_documents_enabled": True, "rev": current["_rev"]})
    assert r.status_code == 200 and r.json()["internet_documents_enabled"] is True, r.text
    assert r.json()["_rev"] and r.json()["_rev"] != current["_rev"], r.json()
    flips = client.get(f"{GATEWAY}/api/audit/events?action=settings.internet_documents_changed"
                       "&limit=20", headers=auditor).json()["events"]
    assert [(e["actor"], e["detail"].get("before"), e["detail"].get("after"),
             e["detail"].get("via")) for e in flips] == [("admin1", False, True, "settings")], flips
    # the retrieval service reads it at most ten seconds stale
    deadline = time.monotonic() + 20
    while True:
        status = client.get(f"{GATEWAY}/api/retrieval/status", headers=analyst).json()
        if status["internet_documents"] == "on" or time.monotonic() > deadline:
            break
        time.sleep(0.5)
    assert status == {"internet_documents": "on"}, status
    ok("AC6", "the master switch for documents from the internet ships off and refuses a "
              "lookup (409) with nothing written; one business admin switched it on, and the "
              "trail records the flip")

    countries = client.get(f"{GATEWAY}/api/retrieval/countries", headers=analyst).json()
    assert len(countries["countries"]) == 50 and countries["demo_clear_all"] is False
    assert not any(c["effective_cleared"] for c in countries["countries"])
    ok("AC6", f"countries table seeded: 50 countries of {countries['edition'][:40]}..., "
              "none cleared, demo overlay off")

    started = []
    for iso2, code in (("RU", "on_hold"), ("PE", "country_unclassified"),
                       ("DE", "country_not_cleared")):
        r = client.post(f"{GATEWAY}/api/retrieval/lookups", headers=analyst, json={
            "case_id": case["id"], "legal_name": f"Acme Steel {iso2} Holdings",
            "country": iso2, "registration_number": "U27100MH2004PLC123456",
            "kinds": ["annual_report", "audited_financials"]})
        assert r.status_code == 202, r.text
        started.append((r.json()["id"], code))
    for lookup_id, code in started:
        # the lookup runs on the service's own thread: poll it to its end
        deadline = time.monotonic() + 30
        while True:
            lookup = client.get(f"{GATEWAY}/api/retrieval/lookups/{lookup_id}",
                                headers=analyst).json()
            if lookup["status"] != "running" or time.monotonic() > deadline:
                break
            time.sleep(0.2)
        assert lookup["status"] == "on_hold", lookup
        assert {o["reason_code"] for o in lookup["outcomes"]} == {code}, lookup
    ok("AC6", "three lookups in an on-hold, an unclassified and an uncleared country each "
              "stopped at the country gate before any request was sent")

    fallbacks = client.get(f"{GATEWAY}/api/retrieval/fallbacks?case_id={case['id']}&status=open",
                           headers=analyst).json()["items"]
    assert len(fallbacks) == 6, fallbacks
    r = client.post(f"{GATEWAY}/api/retrieval/fallbacks/{fallbacks[0]['id']}/resolve",
                    headers=analyst, json={"dismiss": True, "note": "not needed"})
    assert r.status_code == 200 and r.json()["status"] == "dismissed", r.text
    ok("AC6", "each kind is an analyst fallback on the case, and the analyst can close one")

    assert client.get(f"{GATEWAY}/api/retrieval/review-queue", headers=reviewer).status_code == 200
    assert client.get(f"{GATEWAY}/api/retrieval/register", headers=admin).status_code == 403
    r = client.post(f"{GATEWAY}/api/cases/{case['id']}/documents/retrieved", headers=analyst,
                    files={"file": ("x.txt", b"x")}, data={"meta": "{}"})
    assert r.status_code == 403, r.text
    ok("AC6", "the review queue is a reviewer's, the register is not business_admin's, and "
              "a person cannot file a document as `retrieved`")

    r = client.patch(f"{GATEWAY}/api/retrieval/countries/RU", headers=admin,
                     json={"classification": {"q6": "Sanctions counsel review pending."}})
    assert r.status_code == 422 and "signoff_ref" in r.text, r.text
    r = client.patch(f"{GATEWAY}/api/retrieval/countries/RU", headers=admin, json={
        "classification": {"q6": "Sanctions counsel review pending."},
        "signoff_ref": "E2E-LEGAL-RU-001"})
    assert r.status_code == 200 and r.json()["history"][-1]["by"] == "admin1", r.text
    assert r.json()["cleared"] is False
    stats = client.get(f"{GATEWAY}/api/retrieval/stats", headers=admin).json()
    ru = next(row for row in stats["by_country"] if row["iso2"] == "RU")
    # stopped at the gate: counted as blocked, and nothing added to the
    # fallback pile layer 3 reads as the case for a licence
    assert ru["lookups"] >= 1 and ru["blocked"] >= 1 and ru["fallback_items"] == 0, ru
    events = client.get(f"{GATEWAY}/api/audit/events?action=retrieval.lookup_completed&limit=20",
                        headers=auditor).json()["events"]
    assert len(events) >= 3 and all(e["case_id"] == case["id"] for e in events), events
    ok("AC6", "a country decision is refused without its sign-off and recorded with one; "
              "the per-country counts (a gate stop is blocked, not a fallback) and the "
              "case's audit trail show every lookup")

    # The industry library (rulings R3, R4): the case's industry and its first
    # country of exposure (India, uncleared), gated before the library is read.
    r = client.post(f"{GATEWAY}/api/retrieval/industry-lookups", headers=analyst,
                    json={"case_id": case["id"]})
    assert r.status_code == 202, r.text
    lookup_id = r.json()["id"]
    deadline = time.monotonic() + 30
    while True:
        industry = client.get(f"{GATEWAY}/api/retrieval/industry-lookups/{lookup_id}",
                              headers=analyst).json()
        if industry["status"] != "running" or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    assert industry["status"] == "blocked", industry
    assert (industry["industry_code"], industry["country"]) == ("steel", "IN"), industry
    assert industry["filed"] == [] and industry["fetched"] == 0, industry
    library = client.get(f"{GATEWAY}/api/retrieval/library?industry_code=steel",
                         headers=analyst)
    assert library.status_code == 200 and library.json()["items"] == [], library.text
    assert client.get(f"{GATEWAY}/api/retrieval/library", headers=admin).status_code == 403
    # the completion event is emitted once the lookup's record is committed,
    # so it can trail the status read above by a moment
    deadline = time.monotonic() + 15
    while True:
        events = client.get(f"{GATEWAY}/api/audit/events?action=retrieval.industry_lookup"
                            "&limit=20", headers=auditor).json()["events"]
        phases = {e["detail"].get("phase") for e in events}
        if phases >= {"requested", "completed"} or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    assert phases == {"requested", "completed"}, events
    assert next(e for e in events if e["detail"].get("phase") == "completed")["detail"][
        "status"] == "blocked", events
    assert all(e["case_id"] == case["id"] for e in events), events
    ok("AC6", "an industry-library lookup in an uncleared country stopped at the country "
              "gate: nothing searched, fetched or filed, and the trail records the request")


def main() -> None:
    if DATA_DIR.exists():
        shutil.rmtree(DATA_DIR)
    samples_ready = make_samples()

    # The product's shipped configuration is NOT installed for this run. The
    # harness's fixture (`seed_demo.seed`) publishes its own vocabulary — three
    # segments the bank's list does not carry, and a country policy for a country
    # it does not carry either — so with both present a fixture `segment` v2 would
    # orphan the parent_code of all 50 shipped products and the counts every check
    # below asserts on would describe two configurations at once. The install is
    # covered by tests/test_shipped_baseline.py, which turns it on deliberately.
    os.environ["CAM_INSTALL_BASELINE_MASTERS"] = "false"
    # The deployment rule for retrieval, not the demo overlay: see the docstring.
    os.environ["CAM_RETRIEVAL_DEMO_CLEAR_ALL"] = "false"

    # the acceptance harness IS a development context: it signs in as the
    # walkthrough accounts and runs on the built-in key
    with Stack(data_dir=str(DATA_DIR), dev=True):
        with httpx.Client(timeout=60.0) as client:
            ac1_masters(client)
            case, run_id, cam = ac2_case_to_download(client, samples_ready)
            result = ac3_workspace(client, samples_ready, case, run_id, cam)
            ac4_lineage(client, result["cam_id"], run_id)
            ac5_security(client)
            ac6_retrieval(client, case)

    print(f"\nALL ACCEPTANCE CRITERIA PASSED ({len(_passed)} checks) — "
          f"exports in {EXPORT_DIR}")


if __name__ == "__main__":
    main()
