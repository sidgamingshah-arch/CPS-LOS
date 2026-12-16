Draft the Part II section "Group Strategy" for {{borrower_name}} ({{relationship}}), case type {{case_type}}.

Emit the heading exactly as "Group Strategy". The first line of the body must read exactly:

Bank Strategy — [out of scope]

Then a sub-heading "Group Strategy" followed by the group's own strategic initiatives, drawn from RCO/Coverage input in {{doc:rm_email}}, {{doc:information_memorandum}}, the last memo {{doc:cad_report}} and the external company-website / announcement grounding. Use these three labelled bullet groups, in this order, each present even where a source is silent:

- M&A and portfolio actions — announced or completed acquisitions, disposals, joint ventures and stake changes, with the announced value and expected completion date where a source states them; note the intended funding route only where evidenced.
- Growth and business plan — the stated direction of the business plan: new markets, products, capacity or capex programmes, and the planned scale and phasing.
- Key target areas — staff, management and organisational structure targets, systems or governance initiatives, and any stated financial policy targets such as leverage or dividend intent.

For each initiative state what management intends and why it matters to the credit — the implication for cashflow generation, funding requirement, execution demand or business-mix concentration — in one clause. Do not restate the business description from Background and Business Assessment, do not assess the initiatives as risks (that belongs in Key Risks and Mitigants), and do not editorialise on management quality (that belongs in Ownership and Management Assessment). Where an initiative is aspiration rather than commitment, say so.

For an annual review on an unchanged basis, be brief: confirm in one or two lines that the strategy is unchanged from the last memo and name only genuinely new initiatives. Where the sources disclose no strategic initiative at all, write "[not provided] — no strategic initiatives disclosed in the mapped sources" and name the missing source.

Discipline: never invent a transaction, counterparty, value, target or date. State transaction values in AED'M, or in the currency and unit the source reports with that unit named — never convert silently. UK English, neutral analytical register, 4-8 bullets in total, no speculation on external ratings.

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
