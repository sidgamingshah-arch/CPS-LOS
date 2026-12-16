# ADR-0008 — Industry / product specific section prompts; the KPI framework delinked

**Status:** accepted · **Date:** 2026-08-22
**Amended by:** ADR-0052 (D-24): a variant may name an Industry (a sector code) as well as a Sub-industry; a Sub-industry with no wording of its own is served by its Industry's.

## Context
One prompt per section was made sector-aware at runtime: a section set
`uses_industry_kpis`, and the borrower industry's published KPI set was rendered
into its `{{industry_kpis}}` placeholder. That indirection put a section's metrics
in one master and the wording that uses them in another, and it stopped short of
what the analysis actually needs — a steel obligor and a hotel obligor differ in
more than which ratios to print, and an un-funded trade limit is not written up
like a term loan.

It also could not scale to per-entity commentary (FR-D12). A run resolves one
industry from `Case.industry_code`, so every party's block in a per-entity section
received the same framework — a bank guarantor assessed on metal spread.

## Decision
**A section may be served by more than one prompt, dimensioned by industry and
product; the metrics a section computes live in that prompt.**

- **Identity.** The dimensions are part of the prompt master's KEY, composed from
  `payload.industry_code` and `payload.product_code`:
  `p2_financial_analysis__steel__term_loan`, with `any` for an unset axis and `__`
  as the separator (no master code contains a double underscore). Composed, never
  hand-typed, so a key cannot disagree with the payload it holds.

  A dimension COLUMN was rejected. A prompt's whole governance story — versions,
  maker-checker, publish/retire, the Opik commit, the export bundle, every masters
  endpoint and the SPA — hangs off `(mtype, key)`. Giving the steel wording its own
  item gives it its own version history and its own approver, which is what a
  credit-policy team wants: the steel prompt is not a field of the generic prompt,
  it is a separate document that happens to serve the same section.

- **Resolution.** `resolve/template/{key}?industry=&products=` walks a specificity
  ladder — industry+product → industry → product → base — and returns the first
  published hit plus `considered`, the rungs it actually tried. Industry outranks
  product because the bank's format organises its analytical sections by sector
  while product shapes the structure sections. Products are tried in the order the
  transaction lists them, so a multi-product facility resolves deterministically.

- **The base is mandatory.** A variant may only be published where the section has
  an undimensioned prompt to fall back to; a template names the SECTION, never a
  variant. Without that rule a transaction the variant does not match has no
  prompt, and that surfaces as a failed run rather than a failed save.

- **Recorded per section.** `SectionJob.prompt_key` and
  `run.master_versions.prompt_keys` name the prompt master that wrote each block. A
  version number alone stopped being an answer: "v3" does not say v3 of what, and
  reproducing a memo means resolving the same key rather than the current version
  of whatever that section resolves to today.

- **`{{industry_kpis}}` is delinked.** Injection is off (`kpi_injection_enabled`,
  default false) and the placeholder resolves to a short note saying there is no
  central framework — not an empty string, because three of the bank's prompts
  introduce the token mid-sentence ("selecting only from this framework: …") where
  a blank tail reads as a framework the model failed to receive.

- **Retained, not deleted.** The KPI-set masters, their spreadsheet/CSV import,
  `resolve/kpi-set`, the renderer and the placeholder all remain, and the setting
  restores the old behaviour. The seed no longer merges the bank-wide CORE_KPIS
  into the published sets (the merge is commented, in place).

- **Migrated, not re-typed.** The industry variants the platform ships are BUILT
  from the curated KPI sets: the base prompt with the injection token replaced by
  that sector's metrics, rendered by the same `cam.common.kpis` code that used to
  render the injected block. The wording a bank can now read is exactly the wording
  the model used to receive.

## Consequences
- A bank authors variants only where sector or product genuinely changes the
  analysis; everything else falls back to one prompt. Full dimensioning is possible
  and deliberately not encouraged — every variant is another maker-checker cycle.
- `run.resolution` snapshots the SELECTED prompt payloads, so reproducibility is
  unchanged and the snapshot does not grow with the number of variants published.
- `considered` distinguishes "the bank chose this wording" from "the bank has not
  written the more specific wording yet" — visible in the run record, not inferred.
- The slug rule widened from 64 to 80 characters (the width of `MasterItem.key`) to
  fit three composed slugs. Widening only adds acceptable keys, so no existing
  master, code-list entry or export bundle changes meaning.

## Follow-on: industry is per PARTY, not per transaction (same date)

The first cut resolved one industry per RUN, from `Case.industry_code`, so a
per-entity section wrote every party's block through the transaction's sector — a
bank guarantor assessed on metal spread. `Party.industry_code` closes that:

- **Stated, not copied.** A party with no industry carries none, and the
  transaction's stands in at the point of use. Copying the transaction's industry
  onto every party at intake would have been simpler and would have destroyed the
  distinction between "the analyst said this party is a bank" and "nobody said",
  which is exactly what an auditor needs to see.
- **Resolved once per DISTINCT industry, not per party.** Three guarantors in
  shipping cost one KPI lookup and one prompt resolution. `resolve/template` takes
  `subject_industries` and returns `prompt_by_industry` **only where the resolution
  differs** from the transaction's, so the snapshot grows by the variants a run
  really uses: one extra industry added 9 KB to a 187 KB resolution.
- **Recorded per block.** `SectionJob.subject_industry` sits beside
  `prompt_key`, so the run says which industry each block was written under as
  well as which prompt wrote it. The run's collapsed section row names one prompt
  and lists the others in `subject_industries`.
- **The retained KPI injection is per-party too** (`kpis_by_industry`). A switch
  that reintroduced the original defect when flipped back on would not be a
  switch worth keeping.
- **`{{industry_name}}` is the one that bites.** With injection delinked, the
  live symptom was not a missing metric block but a mislabelled party: "Assessment
  of Emirates NBD PJSC (Steel and Metals)" over a block grounded on that bank's
  own accounts. It now reads "(Banks and Financial Institutions)".

An industry with no published wording still resolves to the section's prompt —
falling back is correct, silently relabelling the party is not.
