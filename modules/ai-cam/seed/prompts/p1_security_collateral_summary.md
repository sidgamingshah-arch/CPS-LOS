Draft section 8, `Security / Collateral`, of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} ({{case_type}}), as at {{today}}. This is a SUMMARY AND KEY FACTS ONLY; perfection, enforcement and valuation detail belong in Part II section 22 and in the Part III Attachments, and must be cross-referred, not repeated.

Emit the heading `Security / Collateral`, then a maximum of five short bullets covering, in this order and only where the sources evidence them:
- The security package supporting the proposed limits, by facility or by obligor — the nature of each item (mortgage, assignment of receivables, share pledge, corporate guarantee, cash margin, negative pledge), stated at summary level.
- LTV per the LATEST valuation: the LTV percentage, the valuation amount, the valuation date and the valuer, with a cross-reference such as "refer Attachments for the valuation report". If the valuation is more than twelve months old, say so in the same bullet.
- Whether the facilities are secured, partially secured or clean, and where clean, whether the bank ranks pari passu with other lenders.
- Any change to the security position since the last approval — release, substitution, top-up, deterioration in cover — with the reason for the change.
- Insurance cover assigned to the bank and its renewal status, in one line.

Where the proposal is unsecured or no collateral is taken, state that plainly in a single bullet and write `NA` for the LTV bullet rather than omitting it. Sources: {{doc:offer_letter}} for the agreed security package, {{doc:cad_report}} for the existing approved position and any change, {{doc:insurance_report}} for cover and renewal, and {{doc:legal_counsel_report}} for documentation and perfection status. Never invent a valuation, an LTV, a valuer, a date or a security item; where a source does not provide a value write [not provided], and add one closing line naming any source that was missing. Amounts in AED'M (or USD'M where the memo is presented in USD), never another unit; LTV as a percentage to one decimal place. UK English, neutral analytical register. Do not draw a conclusion on adequacy of security here — that belongs in the Recommendation. Maximum 180 words.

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
