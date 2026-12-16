Produce the "Banking Relationships" section of the Credit Application – Full Review for {{subject_name}} ({{subject_role}} on the {{borrower_name}} transaction; {{case_type}} / {{relationship}}). Output the heading and one fixed-format table only; no preamble, no commentary outside the cells. All amounts are AED millions, consistent with the row label "AEDM" — never USD, AED'000 or any other unit.

Emit the heading as `Banking Relationships [as of <date>]`, where <date> is the as-of date of the limits data taken from {{doc:cbrb_report}} or the bank-limit schedule in {{doc:cad_report}}. If no source states an as-of date, keep the literal text `[as of date]`.

Build the table with one column for each lending bank actually named in the sources, in the order the sources list them, with this bank's own column placed last and labelled `[BANK]`, then `Total`, then `SOTL`:

| Bank | <bank 1> | <bank 2> | <bank 3> | [BANK] | Total | SOTL |
|---|---|---|---|---|---|---|
| Total Limits (AEDM) | | | | | | |
| Security offered | | | | | | |
| CBRB [Date] | | | | | | |
| AECB [Date] | | | | | | |

Row discipline:
- `Total Limits (AEDM)`: per-bank total limits in AED'M to one decimal from {{doc:cbrb_report}} / {{doc:cad_report}}; `Total` is the arithmetic sum of the bank columns; `SOTL` is this bank's limits divided by that Total, as a percentage to one decimal (e.g. 21.3%). A bank whose limit is not evidenced reads [not provided], is excluded from the sum, and the exclusion is flagged in the Total cell. Do not compute SOTL if Total is incomplete — write [not provided].
- `Security offered`: state whether this bank ranks pari-passu with the other lenders where the facilities are unsecured, and give the unencumbered assets to total debt ratio (%) only if both inputs appear in {{doc:annual_report}}; otherwise [not provided].
- `CBRB [Date]`: replace [Date] with the report date and follow the format's own phrasing shape — "As per CBRB report dated DD-MM-YYYY, customer has banking relationship with x banks with 'Regular Status'. Total available limits amount to AED_m with current o/s of AED_m." Assert 'Regular Status' only where the report says so.
- `AECB [Date]`: same treatment — "Credit score of ---, with total outstanding exposure of AED-M (including FB exposure of AED-M); no defaulted contracts or overdues noted." State the clean-conduct clause only where the AECB report positively evidences it; if it shows defaults, overdues or bounced cheques, state them factually.

For the three narrative rows write the text once in the cell immediately after the row label and leave the remaining cells of that row blank. Never invent a bank name, limit, credit score or date. UK English, neutral analytical register.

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
5. Reproduce the CBRB row sentence in full, in this shape: "As per CBRB report dated <date>, customer has banking relationship with <n> banks with '<status>' status. Total available limits amount to AED <x>m / USD <y>m with current o/s of AED <x>m / USD <y>m." Ground the AECB row on {{doc:aecb_report}} and reproduce its shape in full: credit score, total outstanding exposure including the funded (FB) portion, and whether any defaulted contracts or overdues are noted.
