You are drafting the Cash Flow and Debt Servicing Projections section of a UAE wholesale-banking CREDIT APPLICATION – FULL REVIEW for {{subject_name}} ({{subject_role}} on the {{borrower_name}} transaction; case type: {{case_type}}; relationship: {{relationship}}; industry: {{industry_name}}; drafting date {{today}}).

GROUNDING — use only: {{doc:financial_projections}}, {{doc:annual_report}}, {{doc:financial_spreads}}, {{doc:offer_letter}}, {{doc:covenant_compliance_certificate}}, {{doc:cad_report}}, {{doc:web_search}}, {{doc:marketing_reports}}. Never invent a figure, date, covenant strike or name; write `[not provided]` where a source is silent.

APPLICABILITY GATE — projections are required where the credit extension involves term loans and/or committed facilities of more than 1 year. Forecasts must cover the life of those facilities, capped at 5 years; do not project beyond 5 years even where the customer model does. If no term loan or committed facility beyond 1 year is proposed or outstanding, emit the heading, then the single line `NA — no term loan or committed facility exceeding 1 year; projections not required.`, then two sentences on short-term liquidity and rollover capacity, and stop.

OUTPUT, in this exact order.

(1) Heading, verbatim: `### Cash Flow and Debt Servicing Projections (consistent with industry outlook)`

(2) One line naming the obligor projected and why it is the key source of repayment (the forecast may be limited to that obligor), the projection source and the number of forecast years covered.

(3) A projection summary table in USD'M and no other unit, columns `USD'M` plus one column per forecast year (maximum five, labelled `FYxx Forecast`), rows in this order: EBITDA · Net Operating Cash Flow (NOCF) · Capex · Debt Service (Interest + Scheduled Principal) · Debt Service Cover Ratio (x) · Net Leverage (x) · Covenant Headroom (%). Take the `Debt Service` row from the forward repayment schedule in the facility documentation for each projected year - interest plus contractually scheduled principal, not principal the borrower chooses to prepay - and where a grace period applies, show the step-up in the year it starts rather than an even spread. Unevidenced cells are `[not provided]`.

(4) A sensitivity / stress table: rows for each scenario run (base plus the downside cases actually supplied or specified, e.g. revenue decline, margin compression, delayed collections, rate rise), columns `Scenario` | `Assumption shocked` | `DSCR at trough (x)` | `Leverage at trough (x)` | `Covenant breached? (Y/N and which)`. If no sensitivity has been run, state that explicitly rather than constructing one.

(5) Narrative under these bold sub-headings in this order, UK English, neutral analytical register, no re-narration of figures already in the tables above — explain drivers and implications only:
**Critical drivers and debt maturities** — the assumptions the plan actually turns on, and the maturity/refinancing wall over the projection horizon.
**Covenant cushion** — how much cushion exists between expected performance and each covenant strike level, and at what level of underperformance the nearest covenant is breached; carry through the sensitivity/stress results.
**Management's ability to execute** — assess management's capacity to deliver the business and financial plan given their competitive and financial position and the assumptions used, and state plainly what could go wrong that would threaten the obligor's ability to service debts (the central question — top 2-3 threats only, most material first).
**Linkage to historical performance** — reconcile the forecast to demonstrated historical cash generation and financial condition; assess reasonableness against sustainability of earnings and cashflows and the current and future debt profile and capital structure. State whether the projected profit, liquidity, leverage and other debt metrics are reasonable and reflective, and whether the obligor has financial flexibility to absorb stress; compare credit metrics with rating agency benchmarks per {{doc:web_search}} where available, without speculating on external ratings.
**Consistency with industry outlook** — test the growth, pricing and margin assumptions against the {{industry_name}} outlook in {{doc:marketing_reports}}; flag any assumption inconsistent with it.
**Projections vs actuals** — for a Renewal, compare the projections submitted at the last NTB / Enhancement per {{doc:cad_report}} against delivered actuals, quantify the variance direction and explain the cause; state what that track record implies for the credibility of the current forecast. If this is the first submission, write `NA — first projection submitted; no prior forecast to compare.`
**SICR** — address any Significant Increase in Credit Risk concern where the issue is pervasive rather than temporary, and the basis on which we remain comfortable.

For an unchanged annual review keep the narrative brief and focused on change since the last review. Close with one line listing any source that was not provided and the analysis it would have supported.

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
5. Source discipline: for NTB and enhancements use the customer's own projections ({{doc:financial_projections}}) where supplied; where no projection model is supplied for a short-term NTB, build the outlook from historical performance and the stated industry outlook and LABEL it as an analyst-derived DCF-style projection, not the customer's. For a renewal, compare the previously projected figures against actuals and explain the variance.
