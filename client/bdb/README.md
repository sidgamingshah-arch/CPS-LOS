# `client/bdb`: the BDB overlay

This branch is `product/base` plus this one directory. Everything the BDB deployment needs beyond the standard product
lives here, as **data and documents only**. No file outside `client/bdb/` differs from `product/base`.

## What is here

| Path | What it holds |
|---|---|
| `docs/BRD-ALIGNMENT-PLAN.md` | The BRD alignment plan, copied verbatim from `docs/RFP-ROADMAP-PLAN.md` at `aa72df5f` (the week-4 tip). On base that document is rewritten in neutral, any-bank wording. |
| `docs/OPEN-QUESTIONS.md` | The Bahrain-specific open questions from the week-3 and week-4 briefs and handoffs, verbatim, each with its source `path:line`. |
| `overlay/` *(coming)* | A `helix.overlay/1` manifest: the ordered, governed steps that turn the standard product into the BDB configuration, and copies of the content it applies. `scripts/apply_overlay.py` on base runs it, and it arrives with UBI week U1 lane a. |
| `suites/` *(coming)* | `e2e_bdb_overlay.py`: it applies the overlay to a private stack and proves the result. |

The Bahrain jurisdiction pack itself (BH-CBB, BHD, Islamic finance, Arabic) is **product**, not client content. It ships
on base as illustrative, unsigned and inactive (`docs/JURISDICTION-PACK-BH-CBB.md`). This overlay supplies the bank's own
values, signers and switches through the same maker-checker acts any bank would use.

## Rules

1. **Base flows forward only.** After every merged base PR (and at least weekly), run `git merge --no-ff product/base`
   into `client/bdb`. Never merge or cherry-pick `client/bdb` into base. A generic fix found here is re-implemented on
   base and then merged forward.
2. **A conflict means the overlay was breached.** Resolve it to base's version. Then move the client change into
   `client/bdb/` as data, or take it to base as a generic change. A client edit to a base file is never kept.
3. **No migration, no seeder, no code.** Flyway refuses a migration numbered below one already applied, so a client-only
   migration would break every later base migration on BDB deployments. A seeder or a code path here would be a code
   branch. Every BDB value goes through a governed act: a master record, a rule-pack draft with its two signatures, or a
   jurisdiction profile switch.
4. **Copies, not references.** A file base deletes later is deleted here by the next merge. So the overlay keeps
   copies of any base content it applies.
5. **Secrets and people stay outside git.** The apply-time inputs (signers, hosts, rates) live in a file the bank
   holds. Only their schema is kept here.
