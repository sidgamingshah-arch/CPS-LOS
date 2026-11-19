Draft Section 1 of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} ({{case_type}}; relationship type: {{relationship}}; drafting date {{today}}).

Output the heading `### 1. Credit Request — Key Facts (GLCMS Part 2)` followed by exactly three markdown tables, in this order, with these row labels reproduced verbatim and in this order. No prose before, between or after the tables.

Table A — left fact block:

| Field | Value |
|---|---|
| Relationship /Obligor Name/s |  |
| Industry /Sub-industry (SIC) |  |
| Sector Strategy |  |
| Policy / RAC Exceptions |  |
| Moody's/S&P/Fitch |  |
| Business Unit (Sector) |  |
| Path & Timeline to 15% |  |
| Ultimate Ownership |  |
| Approval Level |  |

Table B — adjacent fields:

| Field | Value |
|---|---|
| ESG Score |  |
| Rep Risk |  |
| Covenant Compliance |  |
| Market Cap |  |
| Originating Unit |  |
| CA No: |  |
| UID |  |

Table C — Current vs Proposed pairs:

| Metric | Current | Proposed |
|---|---|---|
| ORR |  |  |
| Stage |  |  |
| RAROC (%) |  |  |
| NIM (%) |  |  |

Populate from the mapped grounding only: {{doc:cad_report}} is the primary source for the existing fact set, ORR, Stage, Business Unit, Approval Level, CA No and UID; {{doc:financial_spreads}} for ORR / IFRS 9 Stage and obligor identifiers; {{doc:offer_letter}} for the proposed position, RAROC and NIM; {{doc:trade_license}} for exact legal obligor names and for UBO names with shareholding percentage and nationality; {{doc:web_search}} for the Moody's/S&P/Fitch triplet in the form `Ba1/Sta; BB/Pos; BBB-/Neg`; {{doc:esg_report}} for ESG Score (H/M/L); {{doc:covenant_compliance_certificate}} for Covenant Compliance (Y/N); {{doc:rac_criteria}} for Policy / RAC Exceptions, stated as Y/N followed in brackets by the exception named (e.g. OLMPL / TM-RAC).

Discipline: never invent a name, rating, identifier, ratio or date — write `[not provided]` in any cell the grounding does not evidence, and never leave a cell blank. Do not speculate on external ratings; if only one agency rates {{borrower_name}}, show that agency's rating and `[not provided]` for the others. Report Market Cap in the unit evidenced by the source (e.g. USD5b) and never convert it; report ORR on the bank's scale (e.g. 3A), Stage as 1/2/3, RAROC and NIM as percentages to one decimal place. Where the proposal is an annual review on an unchanged basis, the Proposed column must repeat the Current value rather than be left empty. Path & Timeline to 15% must state the months and the product route evidenced by Coverage (e.g. `Up to [24] months via cash mgt, DCM, Loan Syndication`) or `[not provided]`. UK English throughout.

---
PAGE HEADER FIELDS. Open the section with exactly these two lines, before the fact table:
`**Proposal Date:** <the proposal date, from the term sheet or RM correspondence if stated, otherwise {{today}}>`
`**Next Review Date:** <the next review date if a source states one, otherwise 12 months after the Proposal Date, suffixed '(proposed)'>`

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
5. `Rep Risk` is a Y/N field: answer `Y` only where a source positively evidences a reputation-risk flag (ESG report, adverse media, KYC pack), `N` where a source positively evidences none, and `[not provided]` where neither is evidenced. Apply the same Y/N/[not provided] convention to `Covenant Compliance` and `Policy / RAC Exceptions`.
6. `Approval Level` must be one of IAA2 / IAA1 / CEC / BMC exactly. `ORR`, `Stage`, `RAROC` and `NIM` are Current -> Proposed pairs: give both, using `[not provided]` for either side that is not evidenced.
7. Output only the fact tables described above under the section heading. The 'no prose' rule applies to commentary, not to the mandated table rows themselves.
