# ADR-0023 — The product ships its own configuration, and installing it never overwrites

**Status:** accepted · **Date:** 2026-09-02

## Context

A bank installed the platform and got a masters store with nothing in it.

The transaction form describes a transaction using the bank's published code
lists — segment, relationship, exposure country, product. All four answered
`200` with zero entries, so the form showed four silently empty pickers and a
Create button that could never enable. There was no CAM format to run against
either: no template, no section prompts, no standing rules.

The defaults existed. They were `scripts/seed_cbuae_format.py`, run by hand
against a live gateway, signing in as `admin1` and `admin2` to satisfy
maker-checker. That script could not be the answer for three independent
reasons:

1. **Those accounts only exist in dev mode.** The auth adapter seeds the
   walkthrough accounts behind `dev_mode`, and the default being off is what
   stops a deployment shipping them (ADR-0014). A deployment has no `admin1` to
   sign in as.
2. **The script is not in the wheel.** `[tool.hatch.build.targets.wheel]`
   packages `src/cam`. `scripts/` and `seed/` are repository tooling, absent
   from an installed platform.
3. **It is a manual step nobody is told about.** `make stack` started ten
   services and printed a gateway URL. Nothing said "and now run the seeder".

The immediate fix attempted was a dev-mode-only seed in `run_stack.py`: on a
data directory with no marker file, shell out to the seeder. That made a
developer's `make stack` work and left the actual reported problem — a real
installation with empty dropdowns — exactly where it was. It also put these
defaults in the wrong category. Dev mode means "demonstration scaffolding a
deployment must not carry". The bank's code lists are not scaffolding. They are
the product's fields.

## Decision

**The configuration the product ships with is product content, installed by the
product, on first start, in every mode — and never overwritten afterwards.**

### 1. The content lives in the package

`scripts/format_masters.py`, `format_prompts.py` and `format_prompt_variants.py`
become `cam.baseline.content`, `cam.baseline.prompts` and
`cam.baseline.variants`. They were always pure loaders over `seed/`; what they
lacked was a location the service could import.

The data files stay authored at `seed/` — one editable copy, the one the docs
and the tests point at — and are carried into the wheel as `cam/baseline_data`
by a `force-include` entry. `cam.baseline.content` resolves the directory
packaged-first, with `seed/` as the source-checkout fallback and
`CAM_BASELINE_DATA_DIR` overriding both for a bank that maintains its own
starting configuration. Copying the files into the package would give the
repository two answers to "what does the product ship with", and the copy would
be the one that shipped.

### 2. The service installs it

`cam.baseline.install.install_baseline` runs from master-config's `startup()`,
gated on `install_baseline_masters` (default **on**). 167 masters: twelve
reference code lists, 73 industries, the 25-entry document list, the standing
rules, seven agents' rules, 26 section prompts with 11 variants, nine sector
metric sets, the CREDIT APPLICATION — FULL REVIEW template, and two policy
checklists.

It is handed the service's own `_validate`, so the baseline passes exactly the
checks an administrator's publish passes. A separate validation path would let
the product ship a payload its own API refuses — the shapes drift, and the drift
only surfaces when a bank edits the master and finds it cannot save what it was
given.

Not installed: anything about a transaction. No parties, documents, runs, memos
or user accounts. Those are a fixture's business (`seed_showcase.py`,
`seed_demo.py`) and they stay there. **That is the line this ADR draws** —
configuration ships, demonstration data does not.

### 3. Installed once, per item, and never again

The unit of "already there" is the individual master. For each key: if a
`MasterItem` with that type and key exists, the install does nothing to it,
ever. One rule, three properties:

- **An administrator's edits survive.** They amend the exposure-country list,
  publish v2 under maker-checker, restart — v2 is still published. Overwriting
  on start would silently revert the bank's own configuration on every
  deployment, which is the worst failure available here: it looks like nothing
  happened.
- **A deliberate withdrawal stays withdrawn.** A retired master has an item and
  no published version. The item exists, so nothing is resurrected.
  Re-appearing after a restart would be the platform arguing with the bank about
  its own vocabulary.
- **A later release can add to it.** A new code list is a key that has never
  existed, so it installs; every key the bank already has is untouched. No
  migration, no version stamp to compare, no ordering problem.

### 4. Nobody approved it, and the record says so

A baseline version is written as `status="published"` with `created_by` =
`system:product-baseline` and **`approved_by` left null**.

That is not a hole in the audit trail — it is the accurate entry. Maker-checker
records that one named human proposed a change and a different named human
approved it. No human did either here: the configuration arrived with the
software. Stamping a plausible admin name on it would forge the one fact
maker-checker exists to establish, and there is no admin account to borrow in a
deployment anyway.

`provenance.baseline` carries the same statement in a form the API can serve, so
the workbench prints **"shipped with the product"** in the approver column
rather than rendering the empty `approved_by` as a dash — which reads as a gap in
the record instead of as the statement. The item listing carries
`on_shipped_baseline`, so an administrator sees at a glance which masters are
still the defaults and which their bank has reviewed. The first edit to any of
them goes through ordinary maker-checker and produces a v2 with a real maker and
a real checker.

One audit event, `master.baseline_installed`, records the install with its
counts. Not 167 events: on a fresh install that would bury every real
maker-checker entry on the one screen a maker-checker participant reads.

### 5. A failure is skipped, not fatal

Each master installs in its own transaction. A payload that fails validation is
logged with its key and skipped. A service that refuses to start because one
default is malformed takes the whole platform down; the gap it leaves instead is
visible on the intake screen, which names the missing lists and their master
keys. `make seed-check` runs the same validator over all 167 offline, and
`tests/test_shipped_baseline.py` asserts none of them fails.

## Consequences

**`make stack` and a real deployment now behave the same way**, which is the
point. Both come up with every dropdown populated, the format loaded and one
template serving corporate/term-loan. Verified live: 3 segments, 2
relationships, 9 exposure countries, 50 products, 73 industries,
`ca-full-review` v1.

**The seeder's job changed.** `seed_cbuae_format.py` now iterates the same
`baseline_masters()` list and, without `--force`, skips any key already
published — a no-op against a configured platform ("left alone: 167 masters").
It fills gaps (install switched off, or a payload that failed) and, with
`--force`, re-applies a shipped default the bank has since changed, through
maker-checker like any other change. `check_seed.py` reads the same list. All
three used to derive the payloads separately, and that cost two real bugs:
`uses_rac_parameters` and later `checks` were each absent from the seeder while
present in the loader, and because both default to a benign value the sections
published silently without them — every section with the generic critics and no
structural verification.

**The fixture harnesses run with the install off.** `seed_demo` publishes its own
segment vocabulary (`corporate`/`fi`/`project_finance`) against the same
`segment` key. With both present, a fixture v2 would orphan the `parent_code` of
all 50 shipped products. `e2e_demo`, `browser_check` and `live_check` set
`CAM_INSTALL_BASELINE_MASTERS=false`; the install is covered by its own suite,
which turns it on deliberately against its own database.

**Unit tests run with it off too.** Nearly every suite publishes the masters it
is about and asserts on exactly those; 167 shipped masters would change what
"the published templates" means in a hundred assertions.

**A bank's first sight of the platform is someone else's configuration.** The
shipped code lists are Gulf-weighted, the format is the CBUAE full review, and
the policy checklists are a group entry plus a UAE one. That is a deliberate
trade: a working starting position an administrator narrows is more useful than
an empty one they must build, and the workbench now says which masters are still
defaults so nothing masquerades as the bank's own decision.

**A default is not silently corrected in place.** Fixing a shipped code list in
a later release does not reach a platform that already installed the old one —
the key exists, so the install skips it. That is the same rule that protects the
bank's edits, and it cannot distinguish "the bank changed this" from "the bank
never touched it". `seed_cbuae_format.py --force` is the deliberate route, and
it goes through maker-checker so a human sees the diff.

## Alternatives rejected

**A marker file in the data directory** (what the dev-only attempt used). One
flag for 167 masters: a release that adds a list cannot install it, a single
failed payload marks the whole set done, and there is nothing to consult per
master. The first version of that function did not even work — it probed
`/api/masters/published/codelist/segment` unauthenticated, and that route is
gated on `masters:read`, so the `401` read as "already configured" and the
function silently did nothing on every run.

**Compare payloads and update where they differ.** Then every restart quietly
reverts the bank's configuration to the shipped one, which is the failure mode
this decision exists to prevent.

**A migration that installs the baseline once, versioned by release.** More
machinery than the per-item rule, and it still needs the per-item rule to decide
what a bank has customised. The key's existence already answers the question.

**Ship it as a bundle for an administrator to import.** The export/import bundle
already exists and works, and this would be one more manual step nobody is told
about — the same defect, moved.

**Sign the baseline as a real admin under maker-checker.** There is no admin
account in a deployment to sign as, and inventing one would put a fabricated
approval in the record that a maker-checker report is meant to be trustworthy
about.

**Ship the reference lists but not the format.** Tempting, since a bank's CAM
format is genuinely theirs. But then a fresh platform has populated dropdowns
and still cannot produce a memo, and the 26 prompts are the product's substance
— they are masters precisely so a bank can rewrite them into its own wording.
Shipping them and marking them as defaults says what they are.
