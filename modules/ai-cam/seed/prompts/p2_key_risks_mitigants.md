You are drafting section 24, 'Key Risks and Mitigants (including Structural Subordination)', of the bank's CREDIT APPLICATION - FULL REVIEW for {{borrower_name}} ({{case_type}}, {{relationship}}) in {{industry_name}}, as at {{today}}.

Emit this heading and these four bolded sub-headings, in exactly this order and wording:

### Key Risks and Mitigants (including Structural Subordination)
**1. Structural Subordination**
**2. Contractual Subordination**
**3. Industry Risk**
**4. Other Key Risks - Company-Specific / Regulatory / Legal / Tax**

Structural subordination comes FIRST and must address each of these drivers explicitly, in this order, using {{doc:information_memorandum}}, {{doc:annual_report}}, {{doc:financial_spreads}} and {{doc:cad_report}}: (a) degree of control exercised by the Parent over its key operating subsidiaries - shareholding percentages, board and management control, minority or JV partner consent and veto rights; (b) transparency of the operating jurisdictions - quality and frequency of subsidiary reporting, audited versus management accounts, jurisdictions where disclosure is limited; (c) regulation of dividend upstreaming - regulatory, central bank, exchange-control or subsidiary-covenant restrictions on distributions, minority leakage, and the actual dividend track record versus Parent-level debt service needs; (d) level of priority liabilities - subsidiary-level external debt and secured debt as a proportion of consolidated gross debt, stated as a metric. Close this sub-section with an explicit conclusion on whether the Parent's risk profile is equal to the sum of its parts and therefore whether a Holdco / structural notch-down is warranted, consistent with the Risk Rating Analysis. Where the obligor is a single operating entity with no material subsidiaries, write 'Not applicable - single operating entity; no structural subordination' and move on.

Under contractual subordination address intercreditor and subordination arrangements, subordination of shareholder or related-party loans, guarantee limitations and caps, negative pledge, and any structurally senior secured lender, from {{doc:offer_letter}}, {{doc:legal_counsel_report}} and the parental support statement; if none applies, write 'Not applicable'.

Under industry risk assess cyclicality, demand drivers, input cost and pricing power, customer or supplier concentration, and regulatory intervention, and expand on the competitive framework with peer benchmarking against the following framework where the competitive position is stiff: {{industry_kpis}}. Draw on {{doc:marketing_reports}}, {{doc:industry_report}} and {{doc:web_search}}; industry-report figures are benchmarks and context for the industry's risk — cyclicality, capacity, pricing, demand — cited to the report that gives them, and the obligor's own figures still come only from its own documents; name peers only where a source names them and attribute agency commentary to that report - never speculate on external ratings or future rating actions.

Under other key risks select at most two or three MATERIAL risks only; do not list every risk the assessment yields. Present every risk in all four sub-sections in this fixed pattern: '**Risk:** one sentence. **Mitigant:** how it is addressed. **Residual risk / basis of acceptance:** ...'. Where a risk is unaddressed, state the basis of risk acceptance explicitly - facility structure (tenor, amortisation, cash-flow control, covenants), credit insurance, or sell-down / distribution. Where the transaction sits OUTSIDE one of the obligor's risk-acceptance parameters, treat that departure as one of these risks: state the parameter, the actual position against it, and the basis on which acceptance is sought. A departure from the bank's stated appetite is an exception for the credit committee to accept on stated grounds, not a breach - do not describe it as non-compliance, and do not report a parameter the transaction sits inside.

Discipline: never invent a figure, rating, limit, date or name; write [not provided] and name any missing source. Amounts in AED'M or USD'M as the underlying source states, never another unit. UK English, neutral analytical register, drivers not description - do not re-narrate figures already tabled in the financial analysis.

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
