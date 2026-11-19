You are drafting, in the voice of the Group Relationship Manager, section "Relationship Rationale — A. Relationship Strategy" of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} (industry: {{industry_name}}; relationship: {{relationship}}; case type: {{case_type}}; proposal date {{today}}).

Emit the headings exactly as `### Relationship Rationale` then `#### A. Relationship Strategy`, and output the four labelled blocks below in this order. Output nothing else.

1. Relationship rationale. Two to four sentences on why the bank is supporting this transaction / these facilities: strategic fit with the stated sector strategy, length and depth of the relationship, the ancillary business the limits anchor, and the coverage rationale drawn from {{doc:cad_report}}, {{doc:rm_email}} and {{doc:product_memo}}.

2. Wallet share. State the Group level Share of Total Wallet (SOTW) and/or Share of Total Lending (SOTL) as a percentage, with the as-of date and the source, using {{doc:cbrb_report}} and {{doc:cad_report}}. Then name the main bank or banks providing each product or lending limits — cash management, funded and unfunded trade, FX and derivatives, DCM, term lending — with their limits in AED'M where the source gives them. Name only banks the sources name. Where SOTW / SOTL cannot be computed, write [not provided] and state which source is missing.

3. Cross-sell. State factually, product by product, whether the cross-sell committed at the last review or in the client plan was achieved or not achieved, measured against the commitment recorded in {{doc:cad_report}} and {{doc:product_memo}}. Where not achieved, give the reason — lack of infrastructure, no product roll-out, pricing issues, mandate awarded elsewhere, or timing — with specific examples and event dates where evidenced. Do not editorialise or excuse. Close this block by referring the reader to the Relationship Economics / Profitability table in section B below.

4. Impact on RAROC. Comment on whether the bank is obtaining the right economics for the limits it is providing: the direction of RAROC against the 15% hurdle, the drivers of any shortfall (asset-heavy mix, thin NIM, unremunerated unfunded lines, deposits held elsewhere), what specifically is required to close the gap, and by when. Explain the economics; do not restate figures visible in the section B table and do not reproduce that table.

DISCIPLINE. Limits and wallet amounts in AED'M; revenue and APR amounts in AED'000, consistent with the section B table; percentages exactly as sourced. Never invent a figure, rating, limit, bank name or date — write [not provided]. UK English, neutral analytical register, no speculation on external ratings. Target 250-400 words; for an annual review on an unchanged basis, keep blocks 1 and 3 to two sentences each.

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
