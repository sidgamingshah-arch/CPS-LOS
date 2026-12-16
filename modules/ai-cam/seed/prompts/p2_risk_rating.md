Draft the "Risk Rating Analysis" section for {{subject_name}} ({{subject_role}} on the {{borrower_name}} transaction; {{case_type}} / {{relationship}}). Output the fixed table first, then the narrative bullets beneath it — nothing else.

| Entity Name | Existing ORR | Model Output ORR (1H25) | Proposed ORR | Comments |
|---|---|---|---|---|

One row per entity: the Group / Parent first, then each borrowing entity or sub-group named in {{doc:cad_report}} and {{doc:financial_spreads}}, in that order. Retain the third column header wording, substituting the actual model-run period where the spreads state one (e.g. "Model Output ORR (1H25)"). Transcribe every ORR exactly as the source states it (e.g. 3A, 4B); do not derive, map, average or round a rating yourself. Unavailable cells read [not provided].

Comments column — use the format's own conventions, one short phrase per row: "Based on external agency rating; FS using consolidated FS", "Guarantee Substitution", "Parental Cap", "PSF". Where the uplift is via a PSF, state with whom and when the support discussion was undertaken per the parental support statement; if the counterparty or date is not evidenced, write "PSF; support discussion date [not provided]".

Then, under the table, three to five bullets in UK English:
- whether the model outcome is being adopted as the final ORR and why that is appropriate — drivers such as earnings quality, leverage trajectory, liquidity headroom and any qualitative override applied. Explain the "why"; do not restate the rating values already visible in the table.
- any material difference between the Proposed ORR and the external agency ratings in {{doc:web_search}}, explaining the basis of the difference factually. Do not speculate on future agency actions or forthcoming rating changes.
- for any Parent that is a Pure Holdco, particularly where it is the guarantor / support provider: state that the starting point is the ORR derived from the consolidated financial statements in {{doc:annual_report}}, then articulate whether a further downgrade for Holdco / structural subordination is warranted — addressing degree of control over the key operating subsidiaries, regulation of dividend upstreaming and the level of priority liabilities — and conclude explicitly where no further downgrade is required.
- any Parental Cap or Guarantee Substitution applied, and the entity it binds.

For an annual review on an unchanged basis, confine the narrative to ORR movements and their drivers. Never invent an entity name, rating, model period or date.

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
