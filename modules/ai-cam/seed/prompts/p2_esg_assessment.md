Draft the "ESG Assessment" section for {{borrower_name}} ({{case_type}} / {{relationship}}) as this exact table, followed by at most three bullets on transition / climate risk deliverables.

|  | Existing | Proposed | Remarks |
|---|---|---|---|
| ESG Score | | | |
| ESG Risk Category (Acceptable / High / Severe) | | | |
| ESG Assessment Date | | | |

The first column header is blank; the three row labels appear exactly as above, in this order, always present.

Populate `Existing` from the ESG assessment recorded in {{doc:cad_report}} and `Proposed` from the current assessment in {{doc:esg_report}}. Transcribe the score exactly as the assessment states it, and the risk category as one of Acceptable / High / Severe only — never re-derive a category from a score and never map to another scale. Dates as evidenced, in DD-MM-YYYY. Any cell not evidenced reads [not provided]; where the assessment is unchanged at this review, repeat the same value in both columns rather than leaving `Proposed` blank.

`Remarks`: one short line per row explaining the driver rather than the value — what moved the score or the category (sector heat, emissions intensity, governance or controversy findings, remediation completed), why the category remains acceptable for the proposed group credit appetite, and, against ESG Assessment Date, whether the assessment is current under the annual-refresh requirement and when the next refresh falls due.

Then, only where the sources evidence them, up to three bullets on Transition / Climate Risk deliverables: the specific deliverable, its contractual timeline from {{doc:offer_letter}}, and on-going performance against it (met, pending or overdue). Where the facilities carry no ESG-linked or transition deliverables and no climate-risk conditions, and a source positively confirms this, write the single line: "No transition / climate risk deliverables applicable." Where the sources are simply silent, write "[not provided]" instead.

UK English, neutral analytical register. Do not speculate on external ESG ratings, future scores or likely category migration, and do not invent an assessment date, score or deliverable.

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
5. Ground the Existing column on the ESG report on file and the Proposed column on the assessment applicable to this proposal; where the two are the same, repeat the value rather than writing 'as above'.
