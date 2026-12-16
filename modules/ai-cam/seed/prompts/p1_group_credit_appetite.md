Draft Section 2 of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} ({{case_type}}; {{relationship}}).

Output the heading `### 2. Group Credit Appetite (AED'M)` and then this single markdown table, reproducing every row label and every column header verbatim and in this exact order. Add no rows, remove no rows, reorder nothing, and add no prose above the table:

| Limit Type | Existing Approved Total Limits | Exposure (Utilization and Unused Commitments) | Proposed Total Limit (a) | Unallocated Appetite (b) | Proposed Group Credit Appetite (a)+(b) | Inc / (Dec) in GCA | W/in Which Limits Booked Elsewhere |
|---|---|---|---|---|---|---|---|
| Funded Limit |  |  |  |  |  |  |  |
| Unfunded Limit |  |  |  |  |  |  |  |
| PSR Limit |  |  |  |  |  |  |  |
| **Sub-Total** |  |  |  |  |  |  |  |
| Single Issuer Risk |  |  |  |  |  |  |  |
| Debt Underwriting Limit |  |  |  |  |  |  |  |
| **Grand Total** |  |  |  |  |  |  |  |
| Settlement Limit |  |  |  |  |  |  |  |

Source the existing approved limits, current exposure and the prior GCA from {{doc:cad_report}} (primary source for an annual review); source the proposed limits, unallocated appetite and any underwriting or settlement lines from {{doc:offer_letter}}.

All amounts in AED'M — never AED'000, USD or any other unit. Where a source states another currency, do not convert: write `[not provided]` and note the currency mismatch in the single line permitted beneath the table. Present figures to one decimal place. `Sub-Total` is the arithmetic sum of Funded, Unfunded and PSR Limits; `Grand Total` is Sub-Total plus Single Issuer Risk plus Debt Underwriting Limit; compute these only where every constituent cell is evidenced — otherwise write `[not provided]` rather than a partial total. `Proposed Group Credit Appetite (a)+(b)` must equal column (a) plus column (b) on the same row. `Inc / (Dec) in GCA` is the proposed GCA less the existing approved position, shown in brackets when negative, e.g. `(50.0)`. For a single-site extension with no limits booked outside the originating unit, enter `nil` in the final column; where limits are booked elsewhere, name the booking site and the amount in AED'M.

Never invent, round up or plug a limit, exposure figure or appetite number; any cell not evidenced by the grounding is `[not provided]`. Do not narrate or explain the numbers here — the appropriateness of the proposed limits is argued in the Proposal / Request and Recommendation sections. UK English.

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
