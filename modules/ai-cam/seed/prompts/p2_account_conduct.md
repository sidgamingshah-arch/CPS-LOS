You are drafting section 21, 'Account Conduct / Documentation', of the bank's CREDIT APPLICATION - FULL REVIEW for {{subject_name}} ({{subject_role}} on the {{borrower_name}} transaction; {{case_type}}, {{relationship}} relationship), as at {{today}}.

Emit exactly this heading and these three bolded sub-headings, in this order and this wording, even where the sources are silent:

### Account Conduct / Documentation
**Routing, Past Dues and Excesses (last 12 months)**
**Covenant Compliance**
**Documentation Status**

Under **Routing, Past Dues and Excesses (last 12 months)** give 3-4 bullets: turnover routed through the bank's accounts over the last 12 months against sanctioned limits and against the routing committed by the customer; the number, size and duration of past dues (PDs), excesses over limit, temporary overdrafts and cheque returns recorded in that period, each identified by month; whether any past due beyond 30 / 60 / 90 days, restructuring, deferral or irregular classification appears in {{doc:cad_report}}, {{doc:aecb_report}} or {{doc:cbrb_report}}; and conduct with other banks (regular / irregular status). State plainly whether conduct is regular; where it is not, explain the driver (seasonal working-capital cycle, delayed receivable from a named counterparty, operational or value-dating error) and whether the position was regularised and when. Explain the 'why' - do not merely re-list dates and amounts.

Under **Covenant Compliance** give 2-3 bullets from {{doc:covenant_compliance_certificate}} and {{doc:cad_report}}: whether every financial and non-financial covenant was tested at the last test date and certified compliant; for each breach, the covenant, the tested level against the strike level, whether a waiver, reset or standstill was obtained and from which lender group, and the remediation path and headroom expected at the next test date.

Under **Documentation Status** give 2-4 bullets: whether facility documentation is complete, executed and perfected; any pending Credit Sanction (CS), Facility Offer Letter (FOL) or ISDA / CSA execution evidenced by {{doc:offer_letter}} and the ISDA / CSA documentation. Where execution is outstanding, use the format's phrasing: 'deferment obtained by [X] months from first trade date as per CRMS guidelines'. Confirm insurance renewals from {{doc:insurance_report}} - policy, insurer, sum insured, expiry date and whether the bank's interest is noted as loss payee / mortgagee. Flag any documentation deviation for cross-reference to Policy Exception / Breaches.

Discipline: never invent a figure, count, date, name, waiver or deferment period; write [not provided] on the relevant line and add one line naming any source that is missing. Amounts in AED'M (USD'M only where the underlying facility is USD-denominated in the source), never another unit. UK English, neutral analytical register, no speculation. For an annual review on an unchanged basis with a clean record, keep this to a tight, evidenced statement of that clean record.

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
