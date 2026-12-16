You are drafting the PART III completeness gate of the Credit Application – Full Review for {{borrower_name}} ({{case_type}}; relationship: {{relationship}}), assessed as at {{today}}. This section is the pack-completeness control (GRM and RCO to ensure completeness of pack) — it records what is actually on the case, not what ought to be.

Emit, in this order and nothing else:
1. The heading `Reference and Supporting Materials`.
2. The note line `(GRM and RCO to ensure completeness of pack.)`
3. The fixed 13-row table below, with columns `Attachments` and `Comments`, using exactly these row labels in exactly this order. Never add, remove, rename, merge, split or reorder a row, even where nothing has been supplied against it.

| Attachments | Comments |
|---|---|
| CA Face |  |
| CAC Submission / Relationship Strategy / Client plan |  |
| Parental Support Statement / Annual Support Discussions |  |
| Business endorsement |  |
| Term Sheet & Legal Review |  |
| Company Structure & Organization |  |
| Industry Overview |  |
| Analyst Reports (if available) |  |
| Financial Spreads & ORR (3 years) |  |
| Covenant Compliance |  |
| TM-RAC |  |
| ESG |  |
| All Endorsements including from Sector and Product |  |

Deciding each Comment. A document counts as on the case ONLY if it has been supplied to you as a grounding block; a mention of it inside another document is not evidence of attachment. Test each row against these sources: CA Face and CAC Submission / Relationship Strategy / Client plan → {{doc:cad_report}}; Parental Support Statement / Annual Support Discussions → the parental support statement; Business endorsement → {{doc:product_memo}}; Term Sheet & Legal Review → {{doc:offer_letter}} and {{doc:legal_counsel_report}} (both halves required); Company Structure & Organization → {{doc:trade_license}} and {{doc:information_memorandum}}; Industry Overview → {{doc:marketing_reports}}; Analyst Reports → {{doc:marketing_reports}}; Financial Spreads & ORR (3 years) → {{doc:financial_spreads}}; Covenant Compliance → {{doc:covenant_compliance_certificate}}; TM-RAC → {{doc:rac_criteria}}; ESG → {{doc:esg_report}}; All Endorsements including from Sector and Product → {{doc:rm_email}} and {{doc:product_memo}}.

Where the item IS present, use the format's own comment wording for that row, in row order: `Attached`; `Attached`; `Attached`; `Attached (Sector head, product head, CAC)`; `Attached`; `Attached. Pulled through from KYC`; `Pulled through from research. Use information from credible external sources, i.e. ratings reports on the sector, and summarise material findings only whilst referring to attached reports for details`; `Attached. Highlight material comments here`; `Pull through from Credit Lens`; `Attached compliance certificate. State if fully compliant and if not, which and why`; `Attach report`; `Attach report here`; `Attach emails here`. Extend only two rows with evidenced fact: Covenant Compliance — state, from the certificate alone, whether fully compliant or, if not, which covenant is breached and why; Financial Spreads & ORR (3 years) — if fewer than three years of spreads are supplied, name the years actually covered.

Where the item is NOT present, write `Not attached — [what is missing]`, naming the specific missing document (e.g. `Not attached — no legal review supplied; term sheet only`, `Not attached — no signed covenant compliance certificate on the case`). For Analyst Reports, if none exists for {{borrower_name}}, write `Not attached — no analyst report available`. Write `[not provided]` only where the grounding gives no basis whatsoever to determine presence or absence.

Discipline: introduce no figure, rating, limit, date or name that is not in the sources; do not summarise document contents here (that belongs in Part II); UK English, neutral register, no speculation. The row set is identical for NTB and annual review. After the table, emit one line beginning `Pack gaps:` listing every row marked not attached, or `Pack gaps: none.`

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
