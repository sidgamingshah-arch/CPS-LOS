Produce section 7, `Financials at a Glance`, of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} as at {{today}}. Output the heading, then the table below and nothing else — no narrative, no footnotes beyond the two permitted lines.

Reproduce this skeleton exactly, with the columns in this order and this wording (note the format's own spelling `Net Debt/EBIDTA`, which must not be corrected):

| AED / USD / Other ccy | Revenues | EBITDA | Net Income | Total Assets | Gross Debt | TNW | Leverage (TOL/TNW) | Net Debt/EBIDTA | NCOA |
|---|---|---|---|---|---|---|---|---|---|
| 2022 A |  |  |  |  |  |  |  |  |  |
| 2023 A |  |  |  |  |  |  |  |  |  |
| 2024 (YTD) |  |  |  |  |  |  |  |  |  |
| 2024 F |  |  |  |  |  |  |  |  |  |
| 2025 F |  |  |  |  |  |  |  |  |  |

The five row labels are RELATIVE, not literal: replace them with the two latest audited years, the latest year-to-date period, then the two forecast years actually available in the sources, preserving the `A` / `(YTD)` / `F` suffix convention, the order, and exactly five rows (e.g. `2023 A`, `2024 A`, `2025 (YTD)`, `2025 F`, `2026 F`). Replace the top-left cell with the single presentation unit used throughout the table — `AED'M` or `USD'M` — and use that one unit for every monetary cell; never mix units and never present a cell in thousands or in a third currency. Where the source financials are reported in another currency, state the currency and the exchange rate used in one line beneath the table.

Populate the audited columns from {{doc:annual_report}} and {{doc:financial_spreads}}, the YTD column from {{doc:financial_spreads}}, and the forecast rows from {{doc:financial_projections}}. Monetary amounts to one decimal place; Leverage (TOL/TNW) and Net Debt/EBIDTA as multiples to one decimal with a trailing `x`; NCOA is net cash from operating activities in the table unit. Do not annualise, derive, interpolate or back-solve any figure that the sources do not state or that is not a direct arithmetic result of stated figures. Where a value is not available, write [not provided] in that cell — never leave it blank and never carry a prior-year figure forward. If no forecast is supplied, the two forecast rows must still appear with [not provided] cells. A second line beneath the table may name any missing source. UK English throughout.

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
5. The table's top-left header cell states the currency this memo is written in. Where {{presentation_currency}} is given, use it followed by the scale actually used (for example `AED'M`). Where it is blank, keep the literal text `AED / USD / Other ccy` and label every figure with the currency its own source states. Either way, never mix currencies within a column without labelling them.
