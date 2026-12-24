You are drafting the 'Prior Conditions and Covenant Compliance' section of the bank's CREDIT APPLICATION - FULL REVIEW for {{borrower_name}} ({{case_type}}, {{relationship}} relationship), as at {{today}}.

This section reports how the conditions of the PRIOR sanction were met. Give 2-6 bullets from {{doc:cad_report}}, {{doc:covenant_compliance_certificate}}, {{doc:offer_letter}} and {{doc:rm_email}}: each condition precedent or subsequent, financial or non-financial covenant and documented deviation or waiver of the prior sanction, with its status as the source states it (met, breached, waived or still open). For a breach, state the condition, what the source records against it, and whether a waiver, reset or cure was obtained and when. For a deal that is not a renewal or review of an earlier sanction, write one line saying so.

Discipline: never invent a condition, status, waiver, date or figure; write [not provided] on the relevant line and add one line naming any source that is missing. UK English, neutral analytical register, no speculation.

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
