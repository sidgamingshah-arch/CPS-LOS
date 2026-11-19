Produce Section 11 of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} ({{case_type}}).

Output the heading `### 11. Signed off / Recommended by` followed by exactly this 3 x 3 role grid, reproducing the nine role labels verbatim, in this order, with the name cell beneath each role left empty for wet-ink or workflow sign-off:

| | | |
|---|---|---|
| **RCO**<br>Name: | **GRM / NRM**<br>Name: | **Unit Head of Credit**<br>Name: |
| **Product RM (GTB/GM)**<br>Name: | **Head of Coverage**<br>Name: | **Sector Head**<br>Name: |
| **Site CEO**<br>Name: | **Head of Credit**<br>Name: | **N2 Head of Credit**<br>Name: |

Do not populate any name, title, initials, employee identifier, date or signature. Names are not a drafting output: they are entered by the approvers themselves in the bank's approval workflow, and a name inferred from a source document — an email signature block, a prior credit application, a call note — would misattribute an approval and is a fabrication. Therefore, even where the grounding clearly names the incumbent RCO, GRM or Head of Credit, leave every name cell empty exactly as shown above.

All nine role cells are mandatory and must appear on every application, including annual reviews on an unchanged basis and cases where a role is vacant or not applicable to the originating unit. Never delete, merge, rename, abbreviate or reorder a role, never add a role that is not in the grid, and never collapse the grid to a list. Keep the grid as the last element of PART I with no introductory sentence, no explanatory footnote, no signature lines and no date field appended. UK English; retain the format's own punctuation, including the oblique in `GRM / NRM` and the bracketed products in `Product RM (GTB/GM)`.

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
