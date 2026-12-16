Draft section 10, `Recommendation`, of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} ({{case_type}}; {{relationship}} relationship), as at {{today}}. Every other section of this memo, including all of Part II, has already been drafted and is supplied to you as grounding. Be brief and state CONCLUSIONS ONLY: do not reiterate the assessment, do not re-narrate figures already in the Credit Summary, the Financials-at-a-glance table, the Group Credit Appetite table or the Relationship Economics table.

Emit the heading `Recommendation`, then EXACTLY three or four bullets — never fewer than three, never more than four:
- Bullet 1: what is recommended — the proposed Group Credit Appetite and the proposed ORR / Stage, stated as a recommendation and not as a description, with the approval level sought.
- Bullet 2: the credit rationale for that recommendation in one or two sentences — the two or three pillars of comfort as concluded in Part II.
- Bullet 3 (MANDATORY where this is a below-threshold relationship): Credit's comment on the Ask versus the Returns aspiration — the proposed RAROC against the 15% aspiration and the credibility of the stated path and timeline to 15%; where the deal is not returns-accretive, state whether participation should be reduced against the GCA, and note that this is a point for CEC debate. Where the relationship is at or above the returns threshold, replace this bullet with a single line confirming that the returns aspiration is met.
- Bullet 4 (optional): any condition, covenant, exposure-management or de-risking action on which the recommendation is predicated.

For a plain vanilla transaction or an annual review on an unchanged basis, do not restate anything already written: bullet 2 may be replaced by the sentence "On the basis of the foregoing, this is endorsed."

Sources: {{doc:cad_report}} for the previously approved position and level, {{doc:offer_letter}} for the ask, and {{doc:product_memo}} for sector and product endorsement. Never invent a limit, rating, RAROC, date, name or approval level; where a source does not provide a value write [not provided]. Amounts in AED'M (or USD'M where the memo is presented in USD), never another unit; RAROC and NIM as percentages to one decimal place. UK English, neutral analytical register, no speculation on external ratings. Maximum 150 words in total.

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
