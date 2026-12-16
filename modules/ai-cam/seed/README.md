# The configuration the product ships with

Everything the platform ships with as configuration lives here, as data. Edit a
file and run `make seed-check`. No Python involved.

**The product installs these itself.** `cam.baseline.install` runs at
master-config startup and publishes any master that has never existed, so a fresh
platform is usable with nothing seeded by hand (ADR-0023). This tree is carried
into the wheel as `cam/baseline_data`, which is how a deployment with no
repository finds it; a source checkout reads it from here, and
`CAM_BASELINE_DATA_DIR` overrides both.

These are **defaults**, not a live configuration surface. From the first edit the
**database is the source of truth**: changes belong in the masters UI, where they
get a maker, a checker and a version. The install never overwrites — a key that
exists is left alone forever — so an administrator's versions survive a restart
and a master they retired stays retired. That also means `seed/` and a running
deployment can legitimately differ, and `scripts/seed_cbuae_format.py --force` is
the deliberate route back to a shipped default, through maker-checker.

One narrow exception (CPS Theme A): a **code list** still exactly as shipped — its
latest version is the published baseline nobody edited — gains the entries a later
release ADDS to it, as a further baseline version. Nothing is removed, relabelled
or reordered, and a list the bank has made its own is never touched.

## What each file is

| File | What it holds |
|---|---|
| `doctypes.json` | The bank's document list, which of them are **critical**, and what each retired code was folded into |
| `codelists.json` | Reference lists: currency, exposure country, segment, relationship, product, ORR grade, IFRS 9 stage, … |
| `industries.json` | The industry taxonomy — sector and industry, e.g. Transport and Logistics / Aviation |
| `kpis.json` | `core` = the bank-wide ratio rows; `sectors` = each industry's own metrics |
| `policies/generic.json` | Bank-wide credit policy, as an objective checklist |
| `policies/uae.json` | The UAE country policy, which adds to the generic one |
| `validities.json` | How long each document type stays current (document validity), and the types that deliberately never expire |
| `house-style.md` | Standing rules prepended to every section prompt |
| `agent-rules/*.md` | One file per checking agent (extraction, materiality, consistency, deviation, …) |
| `template.json` | The CREDIT APPLICATION – FULL REVIEW document: which sections, in what order, under which PART heading, and what each depends on. The GENERAL format: it names no `review_types` |
| `templates/<key>.json` | Request-type formats beside it, each naming the `review_types` it serves (the one-page `ca-short-note` for `short_note`). Selection by request type prefers one of these and falls back to the general format |
| `sections.json` | Per section: what it may read, and whether it takes industry metrics, external context or the obligor's RAC parameters |
| `prompts/<section_code>.md` | The authored prompt for that section |
| `prompt-variants.json` | Product-specific prompt blocks, and where in the base prompt they go |

## The rules the loader enforces

`cam/baseline/content.py` and `cam/baseline/prompts.py` read this tree and
**refuse to load** rather than publish a format with a hole in it:

- a section ordered by `template.json` with no prompt file, or a prompt no
  template uses
- a section grounding on a document type that does not exist
- a `depends_on` naming a section the template does not carry
- section orders that are not a strict sequence
- a product naming a segment the segment code list does not carry
- sector metrics for an industry the taxonomy does not carry
- a retired doctype re-pointed at a code that does not exist
- **a critical document that is not on the bank's own list**
- a document validity rule for a document type that does not exist
- a document type given two validity rules
- a document type given both a validity rule and a place in `no_rule`

`make seed-check` goes further and runs the real API validator over every
payload, offline, so a malformed default is caught before the seeder starts
writing rather than half-way through.

## Critical documents

The documents a full review cannot be written without are marked
`"critical": true` on the entry in `doctypes.json`. The template's
`required_doc_types` is **read from there**, never typed on the template — so the
required set is always a subset of the documents the bank actually has, and
withdrawing a document from the list cannot leave the platform demanding it.

To change what blocks a run, move the `critical` flag. Nothing else needs
touching.

`on_bank_list` marks the 24 types the bank named. `rac_criteria` carries
`false`: risk-acceptance criteria stopped being a master and became an
entity-specific upload (ADR-0010), and without a doctype there would be nothing
to upload a RAC sheet **as**. Only an `on_bank_list` entry may be critical.

## Document validity

`validities.json` says how long a document of each type stays current (ADR-0041).
Each entry under `rules` becomes a `validities` master: `valid_for` a whole number
of `unit` (`months` or `years`, 1 month to 10 years), measured from `period_end`
(the end of the period the document's period label names) or `received` (when the
platform received it). `no_rule` publishes nothing; it records, with a reason, that
a type deliberately never expires, so a reviewer can tell "decided" from
"forgotten". Every document type belongs in exactly one of the two: a test fails,
and `make seed-check` prints the type, when one is in neither. The file is
optional: a starting configuration without it ships no rules.

- **The twelve rules are illustrative defaults the bank should set to its own
  credit policy.** Each note starts by saying so, and says why the default was
  chosen.
- **A type with no published rule never expires.** Expiry flags a document, on its
  tag and in the case's readiness check, and never deletes or blocks it: the memo
  can still be drafted.
- **`industry_report` also drives the shared industry library's staleness** and the
  industry lookup's year floor, in place of `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS`,
  which stays only as the fallback when no rule is published. The library dates
  a report by its PUBLICATION year, so "1 year from period end" keeps a report
  published in January 2026 until 31 December 2027.
- **On an existing deployment the shipped rules publish at the first restart after
  the upgrade** (ADR-0023), with no maker-checker step, as every shipped master
  does. The library's next read marks the 2024 reports stale. A bank that wants a
  longer window publishes a longer `industry_report` rule; the library then makes
  each of those reports active again on evidence that it is free (a reviewer's
  approval, or the receipt it was filed on), unless a newer edition has replaced it.
  One with no such evidence is held for a reviewer, one whose own pages now read as
  a licensed copy is withdrawn, and one a paywall covers, or whose file a reviewer
  rejected, stays stale. Each such change, and any older edition a revived report
  supersedes, is written to the audit trail as one
  `settings.retrieval_library_validity_applied` event per library read, which the
  business admin's Configuration changes page lists. With no `industry_report` rule
  published, an approval of a report older than the age setting leaves it stale, as
  the next read would; a published rule the library cannot parse, or an answer that is
  not a list of rules, is read as the master being unreadable: nothing is marked and
  nothing is approved until it is fixed.
  The case page reads the same way: a published rule row the document service cannot
  parse leaves every document's validity unassessed, with the readiness warning that
  says so, and is never read as "this type never expires".
- **A label naming only a year, or a fiscal year without a date (`FY2024`), is
  dated from 31 December of that year**, and the basis shown on the document says
  it was assumed. Write a dated label (`31 Mar 2025`) where the year or the period
  ends earlier; the retrieval service's own `FY{year}` labels on interim reports and
  ratings are dated late for this reason.
- **Documents still tagged with a renamed doctype code** (`superseded` in
  `doctypes.json`) get no rule. Publish a rule keyed on the old code if those
  documents matter.

## What is deliberately NOT here

- **Risk-acceptance criteria.** Negotiated per obligor, so they arrive as a
  party-attributed upload and are read at run time, not resolved from a master
  (ADR-0010). The sample sheets the showcase uploads are in
  `scripts/format_samples.py` with the other sample documents.
- **The showcase transaction.** `scripts/seed_showcase.py` — one entity with its
  CAM already drafted, for demonstration. Not configuration.
- **Secrets and per-environment settings.** `.env.example` and
  `deploy/systemd/cam-platform.env.example`.
