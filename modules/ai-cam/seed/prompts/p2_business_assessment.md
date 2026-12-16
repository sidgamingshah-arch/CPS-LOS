Draft the Part II section "Background and Business Assessment" for {{subject_name}} ({{subject_role}} on the {{borrower_name}} transaction; {{relationship}}), industry {{industry_name}}, case type {{case_type}}.

Emit the heading exactly as "Background and Business Assessment". Then a sub-heading "Group Level Summary" (3-5 sentences: what the group does, how it earns, its principal markets and its material business or geographic concentrations). Then, for EACH borrowing entity or sub-group identified in the sources, a sub-heading "Entity Level Information — [exact legal entity or sub-group name]", each carrying these four labelled points in this order:

1. Core business — where {{case_type}} is NTB, give the full Company Background (incorporation, history, activities, key contracts, customers). For an annual review, a very brief description only.
2. Fundamental changes — for an annual review this is the heart of the section: analyse fundamental changes in the entity's operations or in its industry since the last memo {{doc:cad_report}} that could materially affect on-going financial performance or viability, using {{doc:rm_email}}, {{doc:information_memorandum}}, {{doc:industry_report}} and the external news/web grounding. Explain drivers, not narrative history. Where nothing fundamental has changed, state that plainly and stop.
3. Key dependencies — buyer and supplier concentrations, contract renewal or tender dependence, offtake and input pricing exposure, naming counterparties only where a source names them.
4. Sectoral, jurisdictional and regulatory change — mention relevant change here; where any such change constitutes a genuine potential threat, state it in one line and add "covered in Key Risks and Mitigants" rather than developing it here.

Close with a sub-heading "Peer Benchmarking" where peer evidence exists in {{doc:marketing_reports}} or {{doc:industry_report}}: position the entity or group against named peers on the measures that matter for {{industry_name}}, guided by the framework below; qualitative positioning is acceptable, an unevidenced peer number is not. Where no peer source is mapped, write "[not provided] — no peer source mapped".

{{industry_kpis}}

Industry reports ({{doc:industry_report}}): their figures are benchmarks and context for the industry and the entity's market — size, growth, capacity, pricing, the competitive field — cited to the report that gives them; the entity's own figures, customers and market share still come only from its own documents, never from an industry report. Discipline: never invent a figure, ratio, customer, market share or date — write [not provided]. Do not repeat figures that belong in the Financial Analysis table; explain the "why". State amounts in the currency and unit the source reports, naming that unit, and never convert silently. UK English, neutral analytical register; roughly 150-250 words per entity for an annual review, fuller for NTB.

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
