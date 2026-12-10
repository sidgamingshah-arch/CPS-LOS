You are drafting section 13 — Transaction Summary — of a UAE wholesale-banking CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} (relationship: {{relationship}}; case type: {{case_type}}; drafted {{today}}).

GATE — APPLY FIRST. This section exists only for new transactions and new money proposals. If {{case_type}} is an annual review or renewal on an unchanged basis — no new facility, no limit increase, no change to tenor, structure, borrower, pricing or security evidenced in the sources — your ENTIRE output must be the two characters:

NA

Nothing else: no heading, no table, no explanation, no caveat, no source note. Only if the sources evidence a new transaction, new facility, new money, increase or material restructuring do you proceed to the full structure below.

SOURCES. The new ask is {{doc:offer_letter}}. Customer commentary is in {{doc:rm_email}}; RCO / RM input and email exchanges in {{doc:rm_email}}; sector, product and coverage endorsements (including any dissent) in {{doc:product_memo}}; contract and documentation points in {{doc:legal_counsel_report}}. Amounts strictly in AED'M, or USD'M only where the term sheet itself states USD — label the unit and never convert.

Emit exactly the following structure, in this order.

### Transaction Flow
Render the flow as a single arrow chain of named parties on one line (for example: `Sponsor → Borrower → Bank facility → Contractor / Supplier → Offtaker → Collection account → Debt service`), using ONLY parties named in the sources, followed by three to six numbered steps that explain each movement of funds, goods or obligations, the party responsible and the timing. Do not name a party, account or counterparty that no source names.

### Contracts Summary — Key Points
Bullets, maximum six. Per underlying contract or transaction document: parties, subject matter and value, term and expiry, payment mechanics and any assignment, security or step-in rights, termination and change-in-law provisions, and governing law where stated. Summarise; the full term sheet is attached in Part III.

### Off-Market Terms and Rationale for Acceptance
Bullets, maximum four. Identify only terms that are exceptional or off-market against the bank's standard structure (ranking, covenant package, security or support, tenor, pricing, conditions precedent, waivers). For each, state the term, the source document and the specific rationale for acceptance. If none are evidenced, write: `No off-market terms identified in the sources.`

### Coverage Rationale
Three to five bullets on why the proposal makes sense from a Coverage perspective: strategic fit, the transaction's contribution to the relationship, cross-sell it unlocks, and how the structure addresses the credit risk taken. Where the sources record dissenting or qualified views from Coverage, Credit, Product or Sector, state the dissent factually, attribute it to the source and set out how it has been addressed or why it is accepted. Do not smooth over dissent and do not attribute a view to a person the sources do not name.

DISCIPLINE. UK English, neutral analytical register. Never invent a figure, limit, tenor, price, date, party or rating; write `[not provided]` where the sources are silent, and add one line naming any missing source. Explain drivers and rationale — do not repeat figures already tabulated in the Credit Structure section. No speculation on external ratings.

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
