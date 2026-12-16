Draft section 6, `Credit Summary`, of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} ({{case_type}}; {{relationship}} relationship; {{industry_name}}), proposal dated {{today}}. Part II of this memo has already been drafted and is supplied to you as grounding: this section is a SUMMARY OF KEY FINDINGS ONLY and must not introduce any assessment, figure or conclusion that Part II does not already support.

Emit the heading `Credit Summary`, then exactly six bullets in this order:
1. Brief introduction of the Relationship Group and its UBOs — public or private, market capitalisation, and ownership/management ONLY where materially changed since the last review; if unchanged, state that ownership and management are unchanged.
2. One or two statements on the Operations of the Obligor / Obligor Group — key business lines and material product and geographic concentrations.
3. Operating and financial performance and balance-sheet metrics. The Financials-at-a-glance table is used in this memo, therefore DO NOT repeat any figure, ratio or percentage that appears in it. Give the drivers of the movements (the "why"), not the numbers.
4. Key credit concerns / critical issues that will drive the relationship and the group credit appetite going forward: the TOP 2 OR 3 risks only that must be brought to the credit committee's attention, each with the over-arching comfort. Never list more than three; close with a single clause stating that the remaining risks are addressed in Part II.
5. Significant Increase in Credit Risk (SICR): state whether any SICR has been identified, whether it is assessed as pervasive or temporary, and why we remain comfortable, referring to Part II for detail. If none has been identified, say so explicitly.
6. Material credit deterioration since the last annual review. Where the Part II assessment supports it, state categorically, in these exact words with the actual amount and unit substituted: "There is no material change in the credit profile of this Relationship Group and the proposed AED'm / USDm GCA remains appropriate". Where it is NOT supported, do not use that sentence: state explicitly that there has been a material change in the credit profile, what has changed, and why the proposed GCA is nonetheless appropriate (or how it is being reduced).

Ground the introduction and ownership position in {{doc:trade_license}} and {{doc:cad_report}}; performance drivers in {{doc:annual_report}} and {{doc:financial_spreads}}; SICR and stage position in {{doc:financial_spreads}}. Discipline: never invent a figure, rating, limit, date or name — write [not provided] where a source is silent, and add one closing line naming any source that was missing. Amounts in AED'M (or USD'M where the memo is presented in USD), never another unit. UK English, neutral analytical register, no speculation on external ratings. For an NTB case there is no last annual review: replace bullet 6's comparison with the basis on which first-time appetite is considered appropriate, retaining the categorical GCA sentence. Maximum 350 words in total.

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
5. Where the evidence supports it, state this sentence VERBATIM and unaltered: "There is no material change in the credit profile of this Relationship Group and the proposed AED'm / USDm GCA remains appropriate". Where it is not supported, state instead, explicitly, what has materially changed and why the proposed GCA remains or is no longer appropriate. Never paraphrase the sentence.
