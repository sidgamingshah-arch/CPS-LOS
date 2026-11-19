#!/usr/bin/env python3
"""Generate the specimen documents for the Kestrel Auto Forgings demo case as HTML, ready to be
printed to PDF (render_pdfs.mjs). Every document is FICTIONAL and marked SPECIMEN.

Each label is written once, as "Label: INR <amount>", because the deterministic extractors take the
first "label [:-] [currency] number" match (DocIntelligenceService / CollateralIntelligenceService /
IdentityFieldParser). With a live model configured, the model reads the same text.
"""
from pathlib import Path

OUT = Path(__file__).parent / "html"
OUT.mkdir(exist_ok=True)

CO = "Kestrel Auto Forgings Pvt Ltd"
CIN = "U29300MH2011PTC219877"
PAN = "AAKCK4821M"
GSTIN = "27AAKCK4821M1ZQ"
ADDR = "Plot D-14, MIDC Chakan Industrial Area Phase II, Pune 410501, Maharashtra, India"

CSS = """
@page { size: A4; margin: 18mm 16mm; }
body { font-family: Helvetica, Arial, sans-serif; font-size: 11pt; color: #1b2730; line-height: 1.45; }
.spec { font-size: 8.5pt; letter-spacing: .08em; color: #8a5a00; border: 1px solid #d8b35a;
        background: #fff8e6; padding: 4px 8px; display: inline-block; margin-bottom: 14px; }
h1 { font-size: 17pt; margin: 4px 0 2px; } h2 { font-size: 12.5pt; margin: 18px 0 6px;
     border-bottom: 1px solid #c9d3da; padding-bottom: 3px; }
.sub { color: #55646f; margin-bottom: 10px; } p.l { margin: 3px 0; }
.foot { margin-top: 26px; font-size: 9pt; color: #55646f; border-top: 1px solid #c9d3da; padding-top: 6px; }
ol li { margin: 4px 0; }
.pb { page-break-before: always; }
"""


def page(title, subtitle, body):
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>
<style>{CSS}</style></head><body>
<div class="spec">SPECIMEN · FICTIONAL ENTITY · FOR HELIX DEMONSTRATION ONLY</div>
<h1>{title}</h1><div class="sub">{subtitle}</div>
{body}
<div class="foot">{CO} · CIN {CIN} · {ADDR}</div>
</body></html>"""


def lines(pairs):
    return "\n".join(f'<p class="l">{k}: {v}</p>' for k, v in pairs)


DOCS = {}

# Schedule III (Ind AS) layout, one statement per page, so FinExtract classifies each page by its
# title. The figures are the deal's: revenue 684 Cr, EBITDA 134 Cr, total borrowings 218 Cr.
DOCS["01_Audited_Financial_Statements_FY2025"] = page(
    "Statement of Profit and Loss for the year ended 31 March 2025",
    f"{CO} · Standalone · Ind AS · amounts in INR",
    # Each statement title stays on ONE line: a title that wraps puts its year on a line of its own,
    # and the extractor then reads the period as "for the year ended 31 March" with no year.
    "<style>h1 { font-size: 13.5pt; white-space: nowrap; }</style>"
    + "<h2>Income</h2>" + lines([
        ("Revenue from operations", "INR 6,840,000,000"),
    ])
    + "<h2>Expenses</h2>" + lines([
        ("Cost of materials consumed", "INR 4,380,000,000"),
        ("Employee benefits expense", "INR 520,000,000"),
        ("Other expenses", "INR 600,000,000"),
        ("Finance costs", "INR 210,000,000"),
        ("Depreciation and amortisation expense", "INR 290,000,000"),
        ("Total expenses", "INR 6,000,000,000"),
        ("Profit before tax", "INR 840,000,000"),
        ("Total tax expense", "INR 230,000,000"),
        ("Profit for the year", "INR 610,000,000"),
    ])
    + "<h2>Memo</h2>" + lines([("EBITDA", "INR 1,340,000,000")])
    + '<div class="pb"></div><h1>Balance Sheet as at 31 March 2025</h1>'
      f'<div class="sub">{CO} · Standalone · Ind AS · amounts in INR</div>'
    + "<h2>Assets</h2><h2>Non-current assets</h2>" + lines([
        ("Property, plant and equipment", "INR 4,250,000,000"),
        ("Other non-current assets", "INR 440,000,000"),
        ("Total non-current assets", "INR 4,690,000,000"),
    ])
    + "<h2>Current assets</h2>" + lines([
        ("Inventories", "INR 1,240,000,000"),
        ("Trade receivables", "INR 1,310,000,000"),
        ("Cash and cash equivalents", "INR 540,000,000"),
        ("Other current assets", "INR 170,000,000"),
        ("Total current assets", "INR 3,260,000,000"),
        ("Total assets", "INR 7,950,000,000"),
    ])
    + "<h2>Equity and liabilities</h2><h2>Equity</h2>" + lines([
        ("Equity share capital", "INR 400,000,000"),
        ("Other equity", "INR 3,210,000,000"),
        ("Total equity", "INR 3,610,000,000"),
    ])
    + "<h2>Non-current liabilities</h2>" + lines([
        ("Borrowings", "INR 1,420,000,000"),
        ("Deferred tax liabilities (net)", "INR 180,000,000"),
        ("Other non-current liabilities", "INR 760,000,000"),
        ("Total non-current liabilities", "INR 2,360,000,000"),
    ])
    + "<h2>Current liabilities</h2>" + lines([
        ("Borrowings", "INR 760,000,000"),
        ("Trade payables", "INR 980,000,000"),
        ("Other current liabilities", "INR 240,000,000"),
        ("Total current liabilities", "INR 1,980,000,000"),
        ("Total equity and liabilities", "INR 7,950,000,000"),
    ])
    + '<div class="pb"></div><h1>Statement of Cash Flows for the year ended 31 March 2025</h1>'
      f'<div class="sub">{CO} · Standalone · Ind AS · amounts in INR</div>'
    + lines([
        ("Profit before tax", "INR 840,000,000"),
        ("Net cash from operating activities", "INR 960,000,000"),
    ])
    + "<h2>Audit</h2>" + lines([
        ("Statutory auditor", "Mehra Joshi & Associates, Chartered Accountants (specimen firm)"),
        ("Audit opinion", "Unmodified"),
    ]),
)

DOCS["02_Certificate_of_Incorporation_and_KYC"] = page(
    "Certificate of Incorporation and KYC Summary",
    "Constitution and identity documents · specimen",
    lines([
        ("Name of the company", CO),
        ("Registration No", CIN),
        ("Date of incorporation", "14 March 2011"),
        ("Place of incorporation", "Maharashtra, India"),
        ("Registered office address", ADDR),
        ("Constitution", "Private limited company"),
        ("Nature of business", "Closed-die forgings and machined components for automotive and tractor OEMs"),
        ("PAN", PAN),
        ("TAN", "PNEK04821C"),
        ("IEC", "0311098765"),
        ("Employee count", "1,240"),
        ("Industry code", "NIC 25910 — forging, pressing, stamping of metal"),
    ])
    + "<h2>Directors and shareholding</h2>" + lines([
        ("Managing director", "Aditya R. Kulkarni (specimen)"),
        ("Promoter shareholding", "74% (Kulkarni family trust); 26% (private equity, specimen)"),
    ]),
)

DOCS["03_GST_Registration_and_Returns"] = page(
    "GST Registration and Annual Return Summary",
    "Goods and Services Tax · FY2025 · specimen",
    lines([
        ("GSTIN", GSTIN),
        ("Legal name", CO),
        ("State", "Maharashtra (27)"),
        ("Aggregate turnover", "INR 6,812,000,000"),
        ("Return filing status", "All GSTR-1 and GSTR-3B returns filed on time for FY2025"),
    ]),
)

DOCS["04_Bank_Statement_Summary"] = page(
    "Bank Statement Summary — 12 months to March 2025",
    "Operating account · specimen",
    lines([
        ("Lead bank", "Western India Commercial Bank (specimen)"),
        ("Banking arrangement", "Consortium of three banks; working capital under consortium, term debt bilateral"),
        ("Account No", "009812345678"),
        ("Average balance", "INR 186,000,000"),
        ("Account conduct", "Satisfactory — no cheque returns, no overdrawn days, limits within drawing power"),
    ]),
)

DOCS["05_Commercial_Credit_Bureau_Report"] = page(
    "Commercial Credit Bureau Report",
    "Company credit report · specimen",
    lines([
        ("Name of bureau", "Commercial Credit Bureau (specimen)"),
        ("Bureau score", "8"),
        ("Report date", "28 April 2025"),
        ("Defaulter status", "Not a defaulter"),
        ("Willful defaulter", "No"),
        ("CRILC reported", "No — no SMA classification in the last 24 months"),
    ]),
)

DOCS["06_Facility_Term_Sheet_CPs_and_Covenants"] = page(
    "Indicative Term Sheet — Term Loan",
    "Capacity expansion: new 4,000-tonne forging line at Chakan · specimen",
    "<p>This term sheet sets out the indicative terms and conditions of the facility.</p>"
    + lines([
        ("Name of borrower", CO),
        ("Facility type", "TERM_LOAN"),
        ("Facility amount", "INR 1,500,000,000"),
        ("Currency", "INR"),
        ("Tenor (months)", "84"),
        ("Purpose", "Capex for a new 4,000-tonne forging line and machining cell at Chakan"),
        ("Indicative rate", "9.35"),
        ("Rate type", "FLOATING"),
        ("Benchmark", "MCLR 1Y"),
        ("Spread (bps)", "185"),
    ])
    + "<h2>Security</h2><p>First pari passu charge on the land, building and plant at Plot D-14, MIDC "
      "Chakan, with a market value of not less than 1.4 times the facility, and hypothecation of the "
      "new forging line. Personal guarantee of the managing director.</p>"
    + "<h2>Conditions precedent to first drawdown</h2><ol>"
      "<li>Board resolution authorising the borrowing and the creation of security.</li>"
      "<li>Execution of the facility agreement and the deed of hypothecation.</li>"
      "<li>Creation and registration of the mortgage with the central registry within 30 days.</li>"
      "<li>Insurance of the secured assets with the bank named as loss payee.</li>"
      "<li>Promoter contribution of not less than INR 450,000,000 brought in as equity.</li></ol>"
    + "<h2>Financial covenants</h2><ol>"
      "<li>The borrower shall maintain a DSCR of not less than 1.30x, tested annually on audited accounts.</li>"
      "<li>Total debt to EBITDA shall not exceed 3.0x, tested semi-annually.</li>"
      "<li>The borrower shall maintain a current ratio of not less than 1.25x, tested annually.</li>"
      "<li>Interest coverage shall be not less than 3.0x, tested annually.</li></ol>"
    + "<h2>Information covenants</h2><ol>"
      "<li>Audited financial statements within 180 days of the financial year end.</li>"
      "<li>A quarterly compliance certificate signed by the chief financial officer.</li></ol>",
)

DOCS["07_Valuation_Report_Chakan_Plant"] = page(
    "Valuation Report — Land, Building and Plant",
    "Prepared for the lender · specimen",
    lines([
        ("Valuer", "Deshpande Valuers & Engineers (specimen), registered valuer"),
        ("Valuation date", "15 May 2025"),
        ("Address", ADDR),
        ("Area", "185,000 sq ft built-up on 9.2 acres"),
        ("Market value", "INR 2,250,000,000"),
        ("Distressed sale value", "INR 1,690,000,000"),
        ("Basis", "Market approach for land; depreciated replacement cost for building and plant"),
    ]),
)

DOCS["08_Insurance_Policy_Fire_and_Perils"] = page(
    "Insurance Policy Schedule — Fire and Special Perils",
    "Standard fire and special perils policy · specimen",
    lines([
        ("Policy number", "FSP/2025/PNE/0048817"),
        ("Type of policy", "Standard fire and special perils"),
        ("Insurer", "Bharatiya General Insurance (specimen)"),
        ("Beneficiary", "Helix Bank as loss payee"),
        ("Sum insured", "INR 2,000,000,000"),
        ("Premium", "INR 3,150,000"),
        ("Valid until", "31 May 2026"),
    ]),
)

DOCS["09_Compliance_Certificate_Q1_FY2026"] = page(
    "Covenant Compliance Certificate — Q1 FY2026",
    "Quarter ended 30 June 2025 · signed by the chief financial officer · specimen",
    "<p>We certify that, for the quarter ended 30 June 2025, the borrower's position against the "
    "financial covenants of the term loan facility was as follows:</p>"
    + lines([
        ("DSCR", "1.62x against a minimum of 1.30x — complied"),
        ("Total debt to EBITDA", "1.7x against a maximum of 3.0x — complied"),
        ("Current ratio", "1.58x against a minimum of 1.25x — complied"),
        ("Interest coverage", "6.1x against a minimum of 3.0x — complied"),
    ])
    + "<p>No event of default has occurred and is continuing.</p>"
    + lines([("Signed", "Priya S. Menon, Chief Financial Officer (specimen)"), ("Date", "12 August 2025")]),
)

for name, html in DOCS.items():
    (OUT / f"{name}.html").write_text(html)
print(f"wrote {len(DOCS)} documents to {OUT}")
