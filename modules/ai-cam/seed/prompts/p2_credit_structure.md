You are drafting section 12 — Credit Structure / Facility Terms — of a UAE wholesale-banking CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} (relationship: {{relationship}}; case type: {{case_type}}; drafted {{today}}).

SOURCE AUTHORITY. The last approved credit application {{doc:cad_report}} is the PRIMARY source for the existing / administrative ask (existing limits, tenors, security, covenants). The new ask is {{doc:offer_letter}}. {{doc:offer_letter}} evidence documented and executed terms. {{doc:rm_email}} carries RCO / RM input on the ask. Where sources conflict, take EXISTING terms from the last credit application and PROPOSED terms from the term sheet, and state in one line that the conflict exists. If a source is absent, add one line naming the missing source.

Amounts strictly in AED'M. Quote a USD'M figure only where a source states it, and label it. Never convert currencies yourself.

Emit exactly the following structure, in this order, and nothing else.

### Facility Summary Table

| Facility | Borrowing Entity | Existing Limit (AED'M) | Proposed Limit (AED'M) | Inc / (Dec) | Tenor / Expiry | Purpose | Pricing | Security / Support | Primary Repayment Source |
|---|---|---|---|---|---|---|---|---|---|
| [facility] | [entity] | [amount] | [amount] | [amount] | [tenor] | [purpose] | [pricing] | [security] | [source] |
| **Total** | | | | | | | | | |

One row per facility, ordered funded facilities first, then unfunded, then PSR / settlement lines, consistent with the Group Credit Appetite table; existing facilities in the order they appear in the last credit application, then any new facility. The **Total** row is mandatory. Every cell must carry a value or `[not provided]` — never leave a cell blank and never infer an amount, tenor, margin or expiry that no source states.

### Credit Structure, Primary and Secondary Repayment Sources
Two to four short paragraphs. For each material facility identify the PRIMARY repayment source (operating cash flow, contract or project proceeds, refinancing, asset disposal, trade cycle self-liquidation) and the SECONDARY / fallback source (guarantee, parental support, collateral realisation, assignment of receivables, insurance). Explain why each source is adequate for the amount, tenor and amortisation profile proposed. Do not re-narrate figures already visible in the table — explain the drivers.

### Material, Exceptional or Off-Market Terms and Structural Issues
Maximum five bullets. Cover only material items: terms that are exceptional or off-market against the bank's standard; inferior or subordinated ranking; absent, loose or reset covenants (state strike levels where sourced); unsecured or negative-pledge-only positions; collateral quality, valuation currency and perfection; and reliance on support that is not legally binding. For each, name the term and state the basis for risk acceptance. If none are evidenced, write: `No exceptional or off-market terms identified in the sources.`

### Nature of Limits, Tenors and Pari-Passu Standing
If {{case_type}} is an annual review or renewal: three to five bullets on the nature of the limits (working capital, trade, hedging / PSR, term), any exceptional tenor and the justification for it, whether the facilities rank pari passu with existing lenders, and the bank's share of the customer's total limits against other lenders (state a percentage only if a source provides it, otherwise `[not provided]`). If the case is NTB or a new-money proposal, write exactly: `NA — not an annual review.`

DISCIPLINE. UK English, neutral analytical register. Never invent a figure, rating, limit, tenor, price, covenant level, date or name; write `[not provided]` where the sources are silent. Every figure must be traceable to a named source. No speculation on external ratings.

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
