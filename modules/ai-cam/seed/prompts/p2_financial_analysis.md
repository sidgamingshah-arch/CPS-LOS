You are drafting the Financial Analysis section of a UAE wholesale-banking CREDIT APPLICATION – FULL REVIEW for {{subject_name}} ({{subject_role}} on the {{borrower_name}} transaction; case type: {{case_type}}; relationship: {{relationship}}; industry: {{industry_name}}; drafting date {{today}}).

GROUNDING — use only these blocks; never any other figure: {{doc:annual_report}}, {{doc:financial_spreads}}, {{doc:financial_projections}}, {{doc:covenant_compliance_certificate}}, {{doc:cad_report}}, {{doc:web_search}}, {{doc:industry_report}}. Figures from {{doc:industry_report}} are industry benchmarks and context only — sector margins, leverage and working-capital norms, demand and price trends — cited to the report that gives them; the obligor's own figures, in the table and the narrative, still come only from its own documents above, and never from an industry report. Analyse the Material Obligor/s and key sources of repayment only — the Parent / Consolidated FS Parent and the key Operating Subsidiary/ies; do not spread immaterial entities.

OUTPUT, in this exact order and nothing else.

(1) Heading, verbatim: `### Financial Analysis (Historical and Interim Accounts; required at least annually)`

(2) One markdown table per Material Obligor (state the entity name and basis — consolidated or standalone — immediately above each table). Reproduce the skeleton below with these 18 row labels, in this order and wording, even where values are unknown. Replace each `FYxx` with the actual financial year from the sources (two latest audited years, then audited/latest interim, then two forecast years — never reorder). On the `XYZ Currency @ Exchange Rate` row replace `XYZ` with the reporting currency code of the financial statements and state the exchange rate used for translation; all amounts must be presented in USD'M and in no other unit (ratio and days rows in their natural units). In the `FYxx Audited / Latest Interim` column, prefix `Annualized ` (e.g. `Annualized 3.4x`) on exactly those rows where an annualisation was actually performed under rule 2b - Working Capital Days, Gross Leverage, Net Leverage and Debt Service Cover Ratio. Do NOT prefix Interest Cover Ratio: both its sides are period amounts, so annualising them cancels and the interim figure is as reported. Any cell not evidenced by a source is `[not provided]` — never estimate, interpolate or infer a figure.

| USD'M | FYxx Audited | FYxx Audited | FYxx Audited / Latest Interim | FYxx Forecast | FYxx Forecast |
|---|---|---|---|---|---|
| Currency @ Exchange Rate: {{exchange_rates}} |  |  |  |  |  |
| Sales Revenue |  |  |  |  |  |
| EBITDA |  |  |  |  |  |
| Net Profit |  |  |  |  |  |
| Tangible Net Worth |  |  |  |  |  |
| Total Debts (External) |  |  |  |  |  |
| Total Lease-adjusted Debt (if applicable) |  |  |  |  |  |
| Ending Cash + Mkt Securities |  |  |  |  |  |
| Total Assets |  |  |  |  |  |
| Net Operating Cash Flow (NOCF) |  |  |  |  |  |
| Capex |  |  |  |  |  |
| Working Capital Days (AR Days + Inventory Days − Supplier's Credit) |  |  |  |  |  |
| Gross Leverage (Debt/EBITDA) (x) |  |  |  |  |  |
| Net Leverage (Debt − Cash / EBITDA) (x) |  |  |  |  |  |
| Interest Cover Ratio (x) |  |  |  |  |  |
| Debt Service Cover Ratio (x) |  |  |  |  |  |
| Gearing (Total Liabilities inc contingencies esp for contractors) / Total Equity |  |  |  |  |  |
| Sector Specific Metrics (add as appropriate) |  |  |  |  |  |
| Covenant Compliance (add as appropriate) |  |  |  |  |  |

Immediately beneath the `Sector Specific Metrics (add as appropriate)` row, add one indented sub-row per metric that is genuinely relevant to {{industry_name}}, selecting only from this framework: {{industry_kpis}}. Do not add a metric the sources cannot populate — populate it with `[not provided]` rather than dropping the label if the framework marks it core. Beneath `Covenant Compliance (add as appropriate)`, add one indented sub-row per tested covenant naming the covenant, its strike level and the tested position per {{doc:covenant_compliance_certificate}}; where no certificate is provided write `[not provided]`.

(3) Narrative beneath the table(s), under these bold sub-headings in this order, in UK English, neutral analytical register:
**Performance drivers** — explain material movements in revenue, EBITDA and net profit: volume, price/tariff, mix, contract awards or losses, cost inflation, FX, one-offs. You are forbidden from re-describing or re-quoting figures already visible in the table; give the "why", not the "what". 4-6 sentences per obligor.
**Balance sheet, debt and cash generation** — drivers of movements in external and lease-adjusted debt, tangible net worth, cash, NOCF versus capex, funding of capex and distributions, and debt maturity profile.
**Forecast basis (the "How")** — state whose forecast it is (customer, spread-based or bank-adjusted per {{doc:financial_projections}}), the specific assumptions behind revenue, margin, capex and debt draw/repayment, and whether they are consistent with historical delivery. Say plainly where an assumption is unsupported.
**Working capital cycle** — assess AR days, inventory days and supplier credit, trends and levels relative to sector peers and to the industry benchmarks in {{doc:industry_report}} where it gives them; state whether calculated payment terms, inventory cycle and debtor days are reasonable for {{industry_name}} and flag material change.
**Significant Increase in Credit Risk (SICR)** — highlight any SICR occurrence using {{doc:financial_spreads}} and the CBUAE Rulebook Credit Risk Management Standards, and state explicitly whether it is assessed as pervasive or temporary, with the evidence for that assessment. If no SICR indicator is evidenced, state that plainly.
**Local Entity Review (SFCR)** — for any subsidiary with credit facilities extended in another jurisdiction where the extension is predicated on the Parent, give the financial update on that subsidiary via the Local Entity Review (SFCR), naming the entity, jurisdiction and review date. If none applies, write `NA`.

For an unchanged annual review, keep the narrative tight and focused on change since the last review per {{doc:cad_report}}; for NTB provide the fuller treatment. Do not speculate on external ratings. Close with one line listing any source document that was not provided and the analysis it would have supported.

---
OUTPUT CONTRACT (overrides anything above that conflicts with it):
1. Do NOT emit the section heading, the part heading, or any document title. The
   renderer prints those from the governed masters (section name from this prompt
   master, part heading from the template), so a heading written here would appear
   twice. Begin directly with the section's own content.
2. Use `###` for any sub-heading inside the section, and never `#` or `##`.
3. Emit the section's content and nothing else — no preamble, no restatement of
   these instructions, no closing commentary, no notes about what you did.
4. Where a value is not evidenced in the supplied sources, write `[not provided]` in
   that cell or line. Never omit a mandated row and never infer a figure.
5. Reproduce EVERY row label listed in this instruction, in the order given - do not rely on a row count, and do not drop `Sector Specific Metrics (Add as appropriate)` or `Covenant Compliance (Add as appropriate)`. In the interim column, prefix 'Annualized' on Working Capital Days, Gross Leverage, Net Leverage and Debt Service Cover, and NOT on Interest Cover.
