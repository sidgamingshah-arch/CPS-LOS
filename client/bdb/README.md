# `client/bdb`: the BDB overlay

This branch is `product/base` plus this one directory. Everything the BDB deployment needs beyond the standard product
lives here, as **data and documents only**. No file outside `client/bdb/` differs from `product/base`.

## What is here

| Path | What it holds |
|---|---|
| `OPEN-QUESTIONS.md` | The Bahrain-specific questions, eleven of them, each quoted verbatim from `aa72df5f` with its `path:line`. |
| `docs/` | Verbatim copies, at the same relative path, of every base document the relabel rewrote beyond a label or whose label marked it as a BDB record (listed below, with sha256). |
| `overlay/` | `manifest.json`, a `helix.overlay/1` manifest: the ordered, governed steps that turn the standard product into the BDB configuration (`scripts/apply_overlay.py` on base runs it). `content/` holds byte-for-byte copies of the base content it applies (listed below, with sha256). `inputs.schema.json` describes every `$input` key the manifest reads; the inputs file itself is the bank's and is never committed. |
| `suites/` | `e2e_bdb_overlay.py`: it applies the overlay to a private ENFORCED stack and proves the result. |
| `regression.json` | The client suite entry `scripts/run_regression.py` picks up (`e2e_bdb_overlay`). |
| `perf-targets.json` | This bank's response-time classes, for `scripts/perf_load_suite.py --targets client/bdb/perf-targets.json` (a reference measurement, never regression). |
| `deploy/` | `bdb.properties`: the reporting and jurisdiction currencies (BRANCH-PLAN §5.5), loaded with `SPRING_CONFIG_ADDITIONAL_LOCATION`; no secrets. |
| `handoff/` | The authoring briefs and handoffs of the work done on this branch. |

The Bahrain jurisdiction pack itself (BH-CBB, BHD, Islamic finance, Arabic) is **product**, not client content. It ships
on base as illustrative, unsigned and inactive (`docs/JURISDICTION-PACK-BH-CBB.md`). This overlay supplies the bank's own
values, signers and switches through the same maker-checker acts any bank would use.

## Verbatim copies (source at `aa72df5f`, the week-4 tip)

The base relabel series (on `product/base`, after `aa72df5f`) takes the client label out of comments, suite
descriptions, four runtime strings and the documents. Bahrain wording is product content (the BH-CBB jurisdiction) and
stays on base. The files below are kept here exactly as they stood, so this branch never depends on base history:

| Source | Copy | sha256 (first 16) |
|---|---|---|
| `docs/PRODUCT-ROADMAP.md` | `docs/PRODUCT-ROADMAP.md` | `4f576098ceb81e05` |
| `docs/RFP-ROADMAP-PLAN.md` | `docs/RFP-ROADMAP-PLAN.md` | `800823dcd23aade6` |
| `config/perf/targets.json` | `docs/config/perf/targets.json` | `3fdbc8b3de4e030c` |
| `docs/handoff/lane-a.md` | `docs/handoff/lane-a.md` | `5e90eb5c16e9a490` |
| `docs/handoff/w2-lane-b.md` | `docs/handoff/w2-lane-b.md` | `d86522ce1e794638` |
| `docs/handoff/w3-brief-a.md` | `docs/handoff/w3-brief-a.md` | `02429ffce080601d` |
| `docs/handoff/w3-brief-b.md` | `docs/handoff/w3-brief-b.md` | `68889fdcfaddba13` |
| `docs/handoff/w3-brief-c.md` | `docs/handoff/w3-brief-c.md` | `c7aa65dd86682f7c` |
| `docs/handoff/w3-brief-common.md` | `docs/handoff/w3-brief-common.md` | `2134f3046edefd9b` |
| `docs/handoff/w3-brief-d.md` | `docs/handoff/w3-brief-d.md` | `436c51edbb0d1c0c` |
| `docs/handoff/w3-brief-e.md` | `docs/handoff/w3-brief-e.md` | `0c6508c78ac2963e` |
| `docs/handoff/w3-lane-b.md` | `docs/handoff/w3-lane-b.md` | `d0af084759ec41de` |
| `docs/handoff/w4-brief-a.md` | `docs/handoff/w4-brief-a.md` | `d3e43ad20bdee35c` |
| `docs/handoff/w4-brief-b.md` | `docs/handoff/w4-brief-b.md` | `e0d0c213304ed694` |
| `docs/handoff/w4-brief-c.md` | `docs/handoff/w4-brief-c.md` | `42b6123b7431d879` |
| `docs/handoff/w4-brief-common.md` | `docs/handoff/w4-brief-common.md` | `27f79f600a9d5bb2` |
| `docs/handoff/w4-brief-d.md` | `docs/handoff/w4-brief-d.md` | `11c590bcbfeb7c46` |
| `docs/handoff/w4-brief-e.md` | `docs/handoff/w4-brief-e.md` | `09572b7b3d45c023` |
| `docs/handoff/w4-brief-f.md` | `docs/handoff/w4-brief-f.md` | `f128095483f42e60` |
| `docs/handoff/w4-lane-a.md` | `docs/handoff/w4-lane-a.md` | `d5ccdd9eeeb1de88` |

Each copy was written with `git show aa72df5f:<source> > <copy>` and checked with `cmp`.

## Overlay content copies (source at `d307592d`)

The content the manifest applies is copied here, so a later rewrite of the base file never reaches the overlay (rule 4):

| Source | Copy | sha256 (first 16) |
|---|---|---|
| `config/jurisdiction-packs/BH-CBB/islamic-finance.json` | `overlay/content/islamic-finance.json` | `18abf11610b47706` |

The copy was written with `git show d307592d:<source> > <copy>` and checked with `cmp`.

## Rules

1. **Base flows forward only.** After every merged base PR (and at least weekly), run `git merge --no-ff product/base`
   into `client/bdb`. Never merge or cherry-pick `client/bdb` into base. A generic fix found here is re-implemented on
   base and then merged forward.
2. **A conflict means the overlay was breached.** Resolve it to base's version. Then move the client change into
   `client/bdb/` as data, or take it to base as a generic change. A client edit to a base file is never kept.
3. **No migration, no seeder, no code.** Flyway refuses a migration numbered below one already applied, so a client-only
   migration would break every later base migration on BDB deployments. A seeder or a code path here would be a code
   branch. Every BDB value goes through a governed act: a master record, a rule-pack draft with its two signatures, an
   FX proposal and its approval, or the default-language switch.
4. **Copies, not references.** A file base deletes later is deleted here by the next merge. So the overlay keeps
   copies of any base content it applies.
5. **Secrets and people stay outside git.** The apply-time inputs (signers, hosts, rates) live in a file the bank
   holds. Only their schema is kept here.
   - A production inputs file still carries `broker.*` and `data.*`, as placeholders: `apply_overlay.py` resolves
     every `$input` of every step before it filters by stage, so without them `--stage production` exits 2. They are
     never applied at production (every step that reads them is uat only). The handoff proposes the base change.
   - `broker.host` and `data.host` must differ: an `LLM_EGRESS_ALLOWLIST` record is keyed by its host, so two steps
     writing one host supersede each other and the overlay never converges.
