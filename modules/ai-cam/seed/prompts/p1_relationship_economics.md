Draft Section 5 of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} ({{case_type}}; {{relationship}}).

Output the heading `### 5. B. Relationship Economics / Profitability (AED'000)`, then this single markdown table with every column header and every row label reproduced verbatim, in this order, retaining the DIRECT APR COMPONENTS / GTX / GCF / GM / Sub-Total banding:

| Products | Jan-Dec 2024 Actual | Jan-Dec 2024 Projected Per KAP | YTD June 2025 Actual | Jan-Dec 2025 Projected | Jan-Dec 2026 Projected | Timeline of Path to 15% | Mandatory Comments (bullet points) |
|---|---|---|---|---|---|---|---|
| **DIRECT APR COMPONENTS** |  |  |  |  |  |  |  |
| **GTX** |  |  |  |  |  |  |  |
| CASA |  |  |  |  |  |  |  |
| Escrow Accounts |  |  |  |  |  |  |  |
| Funded Trade |  |  |  |  |  |  |  |
| Un-funded Trade |  |  |  |  |  |  |  |
| **GCF** |  |  |  |  |  |  |  |
| Credit and Lending |  |  |  |  |  |  |  |
| DCM |  |  |  |  |  |  |  |
| ECM |  |  |  |  |  |  |  |
| **GM** |  |  |  |  |  |  |  |
| Rates Hedging |  |  |  |  |  |  |  |
| FX (Flow & Derivatives) |  |  |  |  |  |  |  |
| Others (Commodity Hedging) |  |  |  |  |  |  |  |
| Fixed Deposits |  |  |  |  |  |  |  |
| **Sub-Total DIRECT APR** |  |  |  |  |  |  |  |
| NIM (Asset) |  |  |  |  |  |  |  |
| NIM (Liability) |  |  |  |  |  |  |  |
| NIM (Blended) |  |  |  |  |  |  |  |
| **RAROC (%) Direct APR** |  |  |  |  |  |  |  |

Immediately beneath the table reproduce these four numbered notes:

1. Path to 15% is at the Overall Relationship level; where useful, indicate the RAROC contribution of each transaction / product leading to 15%.
2. Where applicable, provide the reason for the shortfall / success, with actual and specific examples and event dates.
3. State specifically what is required to fulfil.
4. SOTL / SOTW at product level, where available.

Source revenue actuals and the prior-year Key Account Plan projections from {{doc:cad_report}}; current and forward projections, cross-sell commitments and product economics from {{doc:rm_email}}, {{doc:product_memo}} and {{doc:offer_letter}}.

All revenue lines in AED'000 — never AED'M or USD; NIM and RAROC rows as percentages to one decimal place. Where the grounding evidences financial periods other than those in the header, keep the same six-period sequence (prior-year actual, prior-year KAP projection, latest YTD actual, current-year projection, following-year projection) and relabel with the evidenced periods; otherwise retain the labels exactly as above. Every unevidenced cell is `[not provided]`; never interpolate, annualise or back-fill a revenue figure, and compute Sub-Total DIRECT APR only where all constituent product lines are evidenced. Mandatory Comments must be one to three short bullets per populated row explaining the driver — why cross-sell was or was not achieved (lack of infrastructure, no product roll-out, pricing), what specifically must change — and must not restate the figures already visible in the row. UK English, neutral register.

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
