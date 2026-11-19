# Validation Guide

How to prove the platform works on your machine, in increasing order of
confidence and cost.

---

## The short version

```bash
cd cam-platform
make install && make test     # ~15 min total -> 10449 passed, 2 skipped
make e2e                      # ~2 min        -> ALL ACCEPTANCE CRITERIA PASSED (31 checks)
```

If both of those pass, the platform is working. Neither needs credentials, a
database server, or network access to a model provider — nor any outbound access
at all: the public-document retrieval tests run against recorded and hand-built
responses, and the walkthrough's retrieval checks run with no country cleared (and
first with the master switch for documents from the internet off, as it ships).

---

## Level 1 — the backend suite

```bash
make test                                    # or: .venv/bin/python -m pytest tests/
```

Expected tail, with the time of one run on a shared 4-core machine (2026-11-17, at 4c01172):

```
10449 passed, 2 skipped in ~876s
```

In an earlier run (10362 passed, 733 s), with the portfolio peer comparison on by default and the
disk 67% full, all 34 of the
screen's speed cases (`test_adversarial_runs_screen_in_well_under_a_second`) passed. In earlier
runs on a disk that was nearly full, one or two of them ran over their one-second bound; run
alone, they passed.

The suite collects 10451 tests. Both skips are in `tests/test_compliant_drafts.py`, for the
two checked sections whose narrative is their content and which set no cap on loose prose
(`max_extra_lines`); they are not failures.

The test files mint their service tokens when they are imported. A deployment's service
tokens live 10 minutes (`SERVICE_TOKEN_MINUTES` in `common/security.py`), shorter than one
whole run, so `tests/conftest.py` sets that constant to 180 for the test run. If a late
test fails with `401` "token expired", the run took longer than three hours: rerun the files
that failed.

`pyproject.toml` sets `addopts = "-q"`, so passing `-q` yourself gives `-qq` and
**suppresses the summary line you are looking for**. Use `-p no:warnings` to
quieten output instead:

```bash
.venv/bin/python -m pytest tests/ -p no:warnings      # keeps the count visible
.venv/bin/python -m pytest tests/test_prompt_demand.py -v
```

188 test files. The suite is pure — no service needs to be running, and it uses
its own throwaway databases.

**The retrieval suites prove behaviour against documented API shapes, not against
the live services.** Fourteen files (`tests/test_retrieval_*.py`,
`tests/test_internet_documents_retrieval.py`, `tests/test_genai_read_terms.py`) drive the
real `PoliteFetcher` over an
`httpx.MockTransport`, so they count every request that would have reached a wire,
and the eight spec acceptance criteria are one test each in
`tests/test_retrieval_acceptance.py`. Four of them (`tests/test_retrieval_industry*.py`)
cover industry reports, against publishers, re-upload hosts and search results built
in `tests/industry_harness.py` (ADR-0040). The master switch for documents from the internet
(ADR-0042) is stubbed ON for every suite by an autouse fixture in `tests/conftest.py`; its
own tests, in `tests/test_internet_documents_retrieval.py` and
`tests/test_internet_documents_settings.py`, set it off or unreadable. SEC EDGAR, Companies House, EDINET,
OpenDART, GLEIF, SerpApi and every publisher have never been called from this
repository; the first live run in a market is the first contact with the real
service.

## Level 2 — the shipped configuration

```bash
make seed-check
```

Validates the 26 section prompts, the CAM template, document types, code lists,
KPI sets and credit policy **the way the API would** — placeholder references,
doctype bindings, structural contracts — offline, with no stack running. This is
the fastest way to find a configuration mistake after editing anything in
`seed/`.

## Level 3 — the acceptance walkthrough

```bash
make e2e
```

Starts its own isolated stack on `.data-e2e`, exercises the BRD §9 acceptance
criteria end to end, and prints 31 checks. Expected tail:

```
ALL ACCEPTANCE CRITERIA PASSED (31 checks) — exports in .../.data-e2e/exports
```

What it actually proves, by group:

| | Asserts |
|---|---|
| **AC-1** masters | 41 master versions published through draft → submit → approve; a maker cannot approve their own change; rollback restores an earlier payload as a *new* version; the masters bundle round-trips |
| **AC-2** the pipeline | a transaction for a 2-obligor group; an EICAR file quarantined while the others pass; all 5 usable documents auto-classified; completeness checked against the template; 8 sections drafted and 1 conditional section skipped; industry-specific prompts resolved for 3 of 9 sections; per-obligor sections drafted under each party's *own* industry; 9 figures cited with 5 traced to source sentences and 16 computed figures re-checked; policy and target-market assessment kept apart |
| **AC-3** the workspace | inline edit with autosave and edit-conflict protection; in-chat upload → tracked suggestion → accept as a new version; a rejected suggestion; finalise correctly *blocked* while one was pending; then finalised and exported |
| **AC-4** the audit trail | full lineage — template/prompt/KPI versions, model identity, preferences, 7 document hashes, 21 edit events; a hash chain intact over 193 events; the auditor CSV export |
| **AC-5** security | unauthenticated calls rejected at the gateway; the GenAI plane closed to user tokens; no credential material in any client-visible payload |
| **AC-6** public documents | first, the master switch for documents from the internet ships off: the status route says `off`, a lookup is refused (`409 internet_documents_off`) and none is written; `admin1` switches it on (one admin, no maker-checker), the PUT returns a new `_rev`, the trail holds one `settings.internet_documents_changed` (`admin1`, off → on, `via: settings`), and the status route is polled until it says `on` (the retrieval service's read is cached for up to ten seconds). Then, run with the demo overlay OFF, the deployment rule: 50 countries seeded and none cleared; lookups in an on-hold, an unclassified and an uncleared country each stop at the country gate having sent nothing; each kind becomes an analyst fallback the analyst can close; the review queue is a reviewer's, the register is refused to business_admin, and a person cannot file a document as `retrieved`; a country decision is refused without its sign-off reference and recorded with one; the per-country counts show every lookup, a gate stop counted as blocked and adding nothing to the fallback pile, and so does the case's audit trail. An industry-library lookup in the same uncleared country stops at the gate with nothing searched, fetched or filed, the library is refused to business_admin, and the trail records the lookup's request and its completion. It makes no outbound request, by design: a walkthrough that depended on reaching a regulator would be testing the network |

It leaves real artefacts behind, which are worth opening:

```
.data-e2e/exports/CAM_Acme_draft.docx     ~40 KB
.data-e2e/exports/CAM_Acme_final.docx     ~40 KB
.data-e2e/exports/CAM_Acme_final.pdf      ~50 KB
```

**One stack at a time.** The walkthrough binds the same ports as `make stack`;
kill any running stack first:

```bash
ps -eo pid,cmd | grep -E "uvicorn cam|run_stack" | grep -v grep | awk '{print $1}' | xargs -r kill -9
```

## Level 4 — the front end

```bash
cd frontend && npm ci && npm run build
```

`tsc -b && vite build` — the TypeScript build is part of it, so this is also the
type check. Expected: `✓ built in ~3s`, no errors. `make frontend` runs the same
thing, and so does CI (`.github/workflows/ci.yml`, job `cam-frontend`).

> **Do not substitute `npx tsc --noEmit -p tsconfig.json`. It checks nothing.**
>
> `frontend/tsconfig.json` is a TypeScript *solution* file: `"files": []` plus
> references to `tsconfig.app.json` and `tsconfig.node.json`. Pointed at it
> directly with `-p`, `tsc` compiles **zero files** and exits 0 — on a tree with
> a deliberately malformed component in it, and on a tree with none. The
> references are only followed in build mode, which is what the `-b` in
> `npm run build` is for.
>
> This is worth a warning rather than a footnote because the command looks like
> the obvious fast check, it is what you would reach for after a one-line edit,
> and its success means nothing. It was relied on during one change to ~20
> frontend files; the production build at the end of that change found three
> real defects it had waved through, including a malformed ternary that stopped
> the bundle compiling at all. CI would have caught them, which is the backstop —
> but a green no-op is a worse signal than no signal, and it is the same defect
> class as the one [ADR-0033](adr/0033-a-report-that-says-clean-must-be-able-to-say-otherwise.md)
> was written about: a check that cannot report failure.
>
> A fast inner-loop check that does work: `npx tsc -b --noEmit` (build mode,
> follows the references), or leave `npm run dev` running, which type-checks on
> save.

```bash
cd frontend && npm test          # -> 478 pass, 0 fail
```

The retrieval screens' readings of the payload — a receipt that filed nothing, a
register row whose terms forbid robots, a lookup stopped because
`CAM_RETRIEVAL_CONTACT` is unset, an industry receipt's licence notes, a library
entry's status, the switch for documents from the internet on the Settings tab, the case
cards, the library tab and a receipt the switch stopped — are pinned by `frontend/tests/`,
which renders the components with `react-dom/server` under `node --test`, from fixture payloads
and with no browser. Two limits: the test files sit outside `src`, so `npm run
build` does not type-check them, and CI runs the build only, not `npm test`.

`npm audit` currently reports 9 advisories (3 high). See *Known Limitations* in
[HANDOFF.md](../../HANDOFF.md) — most are dev-server-only and do not ship in the
production bundle, but two are worth reading before this goes anywhere real.

## Level 5 — by hand, in the product

Nothing beats generating a memo. [RUN.md](RUN.md) §"A first pass through the
product" walks it. The things worth checking deliberately:

- a **figure** in the memo traces to the sentence it came from;
- a **missing document** produces a disclosed gap rather than invented content;
- **finalise refuses** while a suggestion is pending, and refuses a stated total
  its own printed constituents contradict;
- the **audit trail** finds the borrower by *name*, and the chain verifies.

---

## Was this verified from a clean clone?

Yes — on **2026-09-09**, against `git clone` into a scratch directory with no
access to the original working tree:

| Step | Result |
|---|---|
| `git clone` | 379 files, 23 MB, no `.venv` / `node_modules` / `.data` / `.env` leakage |
| `make install` | exit 0 — every dependency resolved from `pyproject.toml` |
| `make test` | **1704 passed, 2 skipped** |
| `npm ci` | exit 0 — 79 packages from `package-lock.json` |
| `npm run build` | exit 0 |
| `make e2e` | **23 checks passed** |
| `./start-linux.sh` | gateway HTTP 200, SPA served, 7 accounts seeded |

No `.env` file was created for any of it.

The counts in this table are that run's. The suite has grown since — to 10451
tests, 31 walkthrough checks and 490 front-end tests, run on 2026-11-17 in
the development tree, not from a fresh clone — and the clean-clone check has not
been repeated.

### One caveat worth knowing

`pyproject.toml` specifies **minimum** versions (`fastapi>=0.111`), not pins, so
a fresh install takes the latest release of each library. That is what the run
above did, and it passed. But it means a future install could pick up a breaking
major version and fail through no change of yours. If you need a byte-identical
environment, install from the lock instead:

```bash
.venv/bin/pip install -r deploy/requirements.lock.txt
```

which pins 106 packages, including every optional backend.
