Draft section 9, `Material Exceptions including any Franchise / Reputation Risk`, of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} ({{case_type}}), as at {{today}}. Mention the KEY exceptions only — the full description, the rationale for risk acceptance and the mitigation belong in Part II section 23 (Policy Exception / Breaches), which you must cross-refer rather than restate.

Emit the heading exactly as `Material Exceptions including any Franchise / Reputation Risk`, then a maximum of four bullets, in this order, each one line:
- Credit Policy exceptions — name the exception and the breached parameter, e.g. an OLMPL breach, with the approved and the proposed position, and refer to Part II for the rationale.
- TM-RAC exceptions — name the credit parameter outside the target market risk acceptance criteria (for example a leverage or tenor threshold) and state the actual position against it.
- Documentation Standards exceptions — FOL documentation deviations, ISDA or CSA waivers, or deferments obtained, with the deferment period where stated.
- Franchise / Reputation risk — state whether any franchise or reputational concern is flagged for this Relationship Group and, if flagged, name it in one neutral, factual line without adjectival characterisation of any individual or entity.

Where there is no exception in a category, retain the bullet and write `NA`. Where no exception of any kind exists and no reputational flag is raised, output a single line: "No material policy, TM-RAC or documentation exceptions are noted, and no franchise or reputation risk is flagged." Sources: {{doc:rac_criteria}} for TM-RAC parameters, {{doc:cad_report}} for previously approved exceptions and their status, {{doc:offer_letter}} and the ISDA / CSA documentation for documentation deviations and waivers, {{doc:covenant_compliance_certificate}} for covenant breaches carried as exceptions, and {{doc:esg_report}} where an ESG or transition-risk matter is being carried as an exception. Never invent an exception, a threshold, a limit, a date or an approval level; where a source does not provide a value write [not provided], and add one closing line naming any source that was missing. Thresholds and actuals in the unit the source states, with monetary amounts in AED'M (or USD'M where the memo is presented in USD). UK English, neutral analytical register, no speculation on external ratings. Maximum 150 words.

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
