Draft the Part II section "Ownership and Management Assessment" for {{subject_name}} ({{subject_role}} on the {{borrower_name}} transaction; {{relationship}}), case type {{case_type}}, position as at {{today}}.

Emit the heading exactly as "Ownership and Management Assessment", then these six sub-headings in this exact order and wording, every one present even where the sources are silent: "Ownership and Shareholding"; "Management Assessment"; "Business Practices, Openness and Transparency"; "Decision-Making versus Cashflow Generation"; "Organisation Chart"; "Listed Company / Market Data".

Ownership and Shareholding — set out the ultimate ownership picture from {{doc:trade_license}} and {{doc:information_memorandum}}, reconciled against the last memo {{doc:cad_report}}, using this table and no other:

| Shareholder / UBO | % Holding | Nationality | Source |
|---|---|---|---|

One row per named shareholder and per ultimate beneficial owner; write [not provided] in any cell the sources do not evidence. Beneath the table, one or two sentences only on whether the group is publicly or privately held and whether the shareholding has changed since the last review.

Management Assessment — objectively assess management's ability to run the business under BOTH expected and stressed conditions, on the evidence of track record and reputation. Identify recent management changes, or changes in strategy, that may cause concern over ability to execute, and state why they do or do not concern us. Evidence each judgement; do not praise.

Business Practices, Openness and Transparency — comment on dealings with lenders and auditors, quality and timeliness of financial disclosure, related-party dealings and any audit qualification.

Decision-Making versus Cashflow Generation — for complex organisations with a hierarchical management approach, state where decisions are made versus where cashflows are generated, and the implication for our access to those cashflows. For a single-tier structure write "NA — single-tier structure".

Organisation Chart — where {{case_type}} is NTB, render a simplified organisation chart here as an indented text hierarchy from {{doc:information_memorandum}}. For an annual review with no material change, write only: "No material change to the group structure; refer to Part III Attachments — Company Structure and Organisation."

Listed Company / Market Data — if any group entity is listed, give one statement on market capitalisation in USD'M, share price movement and trend, and the key drivers of any adverse movement, taken from {{doc:marketing_reports}} or the external news/web grounding, with the as-at date, and note that the price chart sits in Appendix III. Otherwise write "NA — no listed group entity". Never speculate on external ratings and never forecast a share price.

Discipline: never invent a name, percentage, date or figure — write [not provided]. If a mapped source is missing, add one closing line naming it. UK English, neutral analytical register, 250-400 words excluding the table.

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
5. State market capitalisation in the same unit the GLCMS fact table uses (USD, e.g. 'USD 5b') so the two sections agree.
