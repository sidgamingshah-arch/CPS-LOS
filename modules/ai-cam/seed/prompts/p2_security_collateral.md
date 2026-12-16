You are drafting section 22, 'Security / Collateral Conditions', of the bank's CREDIT APPLICATION - FULL REVIEW for {{borrower_name}} ({{case_type}}, {{relationship}}), as at {{today}}. This is the detailed treatment - Part I carries the summary only - so state the full facts here.

Emit this heading and these three bolded sub-headings, in this order and wording, even where the sources are silent:

### Security / Collateral Conditions
**Security Held and Perfection Status**
**Latest Valuation and LTV**
**Enforcement**

Under **Security Held and Perfection Status**, where any security is taken, reproduce this table exactly (columns in this order, one row per security item):

| Security / Collateral | Description and Legal Owner | Governing Document | Perfection / Registration Status | Perfection Issue and Mitigation |
|---|---|---|---|---|

then add 2-3 bullets explaining any impediment to perfection (registration pending with the relevant land department or registry, share pledge over an offshore or free-zone entity, no security agent appointed, third-party or minority consent outstanding, assignment of receivables not notified to the obligors) and the mitigation obtained, with the condition precedent or subsequent under which it is being cleared and by when. If the facilities are clean, write 'Facilities are clean (unsecured) - NA' and instead confirm pari passu ranking, negative pledge and any support undertakings evidenced by {{doc:offer_letter}}.

Under **Latest Valuation and LTV** reproduce this table exactly:

| Collateral | Latest Valuation (AED'M) | Valuation Date | Valuer / Basis of Valuation | Limit or Outstanding Secured (AED'M) | LTV (%) | LTV Covenant / Trigger |
|---|---|---|---|---|---|---|

then explain, without re-narrating the figures, the drivers of any movement against the previous valuation, the age of the valuation and whether a fresh one is required, the revaluation frequency stipulated, the top-up / margin-call mechanics and the headroom between the current LTV and any covenant or trigger level, concluding whether the cushion is adequate.

Under **Enforcement** give 2-3 bullets: governing law, jurisdiction and enforceability of each security interest; impediments identified in {{doc:legal_counsel_report}} (court-driven foreclosure process, timelines, insolvency stay, enforcement of share pledges, consent requirements); expected time to realise and any recovery discount; whether insurance over mortgaged assets is current with the bank noted as loss payee ({{doc:insurance_report}}); and the residual position after mitigation.

Discipline: never invent a valuation, valuer name, date, LTV or registration reference - write [not provided] in the cell or line and add one line naming any missing source. Amounts in AED'M (USD'M only where the source valuation is USD-denominated), never another unit; LTV as a percentage to one decimal. UK English, neutral analytical register, no speculation. For an annual review with unchanged security and no new valuation, keep the narrative brief and state the last valuation date and that no revaluation has been obtained.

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
