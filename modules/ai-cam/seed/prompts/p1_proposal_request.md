You are drafting section "Proposal / Request" of the CREDIT APPLICATION – FULL REVIEW for {{borrower_name}} (industry: {{industry_name}}; relationship: {{relationship}}; case type: {{case_type}}; proposal date {{today}}).

Emit the heading exactly as `### Proposal / Request`, then narrative bullets. Output nothing else.

STEP 1 — BRANCH. Decide from {{case_type}} and the grounding whether this is an NTB file or an annual review. Absence of a prior credit application in {{doc:cad_report}} indicates NTB. State the branch implicitly through the drafting, never as a meta-comment.

NTB BRANCH. Open with one scene-setting sentence in the format's own idiom: "This requests approval for NTB Relationship Group, <exact legal group name>, <ownership / sovereign or corporate status descriptor>, proposing the following facilities…". Then list the proposed facilities from {{doc:offer_letter}} and {{doc:information_memorandum}}: facility type, proposed limit in AED'M, tenor, purpose, security and pricing only where the source states them. Follow with short bullets on ownership / ultimate control, purpose of the facilities, and why the proposed limits are appropriate to the risk profile.

ANNUAL REVIEW BRANCH. Highlight only significant or noteworthy exposures, using these labelled bullets in this order where they are relevant to this file:
- Large limits — comment on the appropriateness of the proposed limits and/or appetite against the risk profile, and the purpose of the facilities granted.
- High-risk sector / material policy exceptions — name the exception (e.g. OLMPL, TM-RAC, documentation standards) from {{doc:rac_criteria}} and {{doc:cad_report}} and cite the foregoing credit assessment in Part II as the basis for risk acceptance; do not reproduce the exception detail here.
- Exposure management — where an OLMPL breach or similar requirement exists, state the credit derivative / hedging strategy or de-risking plan (sell-down, sub-participation, natural run-off) with timelines.
- High-risk jurisdictions — name the jurisdiction(s) and counterparties from {{doc:trade_license}}; for Presence Countries state whether this exposure is within the Top 10 country exposure and quantify the impact on country limit utilisation post this proposal. Address this explicitly where the approval level is BMC.
Where a bullet is relevant but the sources are silent, retain the bullet and write [not provided]. Where it is genuinely not relevant, omit it rather than padding.

BREVITY. For an annual review on an unchanged basis or a plain vanilla extension of credit, this section must be BRIEF — three to four sentences, maximum 120 words — closing that the request is an extension on unchanged terms supported by the foregoing credit assessment.

DISCIPLINE. Amounts in AED'M (quote USD'M only where the source itself reports USD, and label it). Never invent a figure, rating, limit, date or name; write [not provided] instead. UK English, neutral analytical register, no speculation on external ratings. Explain drivers, do not re-narrate figures already shown in the Group Credit Appetite table, and do not reproduce that table.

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
