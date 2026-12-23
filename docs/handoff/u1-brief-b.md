# Fast build, week U1, lane b: brief

Read `docs/handoff/u1-brief-common.md` first; its rules bind this lane.

**Lane b: renewal pack I.** It covers:
- **`cps.assessment`.** The confirmed facility assessment of record in the figures package.
- **`cps.prior_conditions`.** The prior deal's conditions, covenants and deviations, with their status.
- **`cps.projection_validation`.** The consumer of lane c's read.
- **Conduct in the credit proposal**, through the core-banking conduct read.
- **`PROPOSAL_FORMAT/RENEWAL_CAM`**, an explicit-pick layout.
- **The AI CAM section map and module sections** for the new figures sections.
- **A synthetic renewal of the existing demo case.**

**Every addition is a read.** It never moves a rating, price, capital figure, assessment, routing or status.

**Branch, block, handoff.** Branch `claude/ubi-u1-b-renewal`. Block `350`–`359` on every service; none expected. If a table proves unavoidable it goes in decision `V99.8.350`+, with its twin. Handoff `docs/handoff/u1-lane-b.md`.

**What this lane builds on** (verified at `aa72df5f` and re-read on `product/base` at `16ad25b8`. The six relabel commits changed no line count in code; PR #53's `08ebe0d1`, under them, added one `run_regression.py` entry at `:249`, so the `SUITES` lines after `:248` are one later than at `aa72df5f`, and the numbers here are the `16ad25b8` ones. Re-check each one verbatim at `<cut>`):
- **`decision-service/.../service/FiguresPackageService.java`:**
  - the CPS part marker `CPS_PART` (`:47`, after `SCHEMA` at `:46`) and the `Extras` record (`:106-113`);
  - `extras()` (`:115-130`), which reads origination structure `copiedFromReference` (`:121-122`);
  - `notStated` entries (`:460-467`);
  - the main build: `figuresSha` (`:495`), the text concatenation `renderText + renewalText + conductText` (`:496-498`), the sections list (`:499-503`, the `conductSection` add at `:503`);
  - `renewalText` (`:511`), `conductText` (`:562`, returns at `:576`), `conductSection` (javadoc `:579-583`, method `:584`, closes `:599`), `themeASections` (`:602`);
  - `figureSections` (`:779`), whose CPS-only sections take orders 990–994 (`cps.facilities` `:792` … `cps.routing` `:820`), and `section()` (`:825`).
  - `themeASections`' `cps.projections_vs_actuals` (`:628-629`) is spread history plus RAROC projected vs actual. It is not a projection-line pairing; that is lane c's read.
- **`decision-service/.../service/CreditProposalService.java`:**
  - `renderSection` (`:832-866`): `account_conduct` at `:858`, `regulatory_compliance` at `:864`. The `default` at `:865` SKIPS a key it has no case for, so no default case is needed.
  - `secAccountConduct` (`:1266`). Its text at `:1270-1272` says the conduct feed is not wired.
  - `secDeviations` (`:1398`); format resolution (`:1592-1597`).
- **`MasterSeeder.java:1435`:** `seedShipped("PROPOSAL_FORMAT", "FULL_CAM", …)`, explicit-pick (`"segment", ""`).
- **The case view's read of the assessment of record** (`CaseViewService.java:156`, parsed at `:959`): risk `GET /api/assessments/{ref}/of-record`.
- **`decision-service/.../service/AiCamSectionMap.java`:**
  - `DEFAULT` (`:38-77`) maps module section codes to figures sections, for example `fig("p2_account_conduct", "cps.account_conduct")` at `:56`.
  - The javadoc (`:13-19`) says an `AICAM_SECTION_MAP` master can override it.
- **AI CAM's own section list:** `modules/ai-cam/seed/sections.json` (26 codes, none for an assessment), `seed/template.json` and one `seed/prompts/<code>.md` per code.
  - `seed/template.json` names `p2_credit_structure` six times. Its own row in the `sections` list is at `:200-201` (`"order": 12`, `"section_code": "p2_credit_structure"`). The other five, at `:36`, `:51`, `:93`, `:167` and `:353`, are `depends_on` entries of other rows.
  - The seed loader's `_check` (`src/cam/baseline/prompts.py:131`) compares the rows with `sections.json`: every row's code needs a prompt master and every prompt master a row (`:138-152`), the row orders must be a strict sequence (`:163-165`), and every `depends_on` must name a known code (`:168`). It runs at import (`:230`), so every seed test that imports the module (`tests/test_seed_data.py:38-39`) runs it.
  - The code-side subject table `SECTION_SUBJECTS` (`src/cam/baseline/prompts.py:117`).
  - Its tests: `tests/test_seed_data.py:108-111` (SECTION_SUBJECTS equals the seed's codes) and `:124` (exactly 26 prompts), `tests/test_section_subjects.py:176-183`, and the "26 sections" text in `tests/test_runs_dashboard.py:135` and `tests/test_run_observability.py`.
  - The comment at `src/cam/services/orchestration/analytics.py:34`.
  - Packaging: `pyproject.toml:52-57` copies `seed/` to `cam/baseline_data` at build time.
- **`scripts/e2e_aicam_memo.py`:**
  - `:292-303` reads `figureSections` and checks `len(secs) == 12` (`:301`);
  - `:432-435` holds the exact `SKIPPED` set and `:438` checks it;
  - `:442-446` checks the figure-section reason tuple.
  - Its regression description (`run_regression.py:238`) says "eleven CPS-rendered figure sections".
- **The demo case is Kestrel** (`docs/demo-case/README.md:1`, `:10`; `run_case.py:81`). Copy-from is `POST /origination/api/applications/{ref}/structure/copy-from/{sourceRef}` (`DealStructureController.java:66`).

**Other lanes in the same code.**
- Lane c builds `GET /risk/api/risk/{ref}/projection-validation`. Lane b is its only consumer. The contract (from lane c's brief) is:
  ```
  {reference, status: EVALUATED | NOT_EVALUATED | NOT_STATED, reason,
   policy {recordKey, version},
   basis {projection {reference, versionNo, confirmedBy}, actual {reference, spreadVersionNo}},
   currency,
   lines[{line, period, projected, actual, variance, variancePct, tolerancePct, withinTolerance, status, reason}]}
  ```
  On your branch the route is absent: a 404 becomes NOT_STATED, reason "projection validation is not installed". Any other non-200 is NOT_STATED with `UpstreamErrors.reason`.
- Lane d edits `AiCamMemoService` and `NarrativeHolds`. Lane b never does.

**Priority and cut lines.**
- **Tier 1 (must):** items 1–4, the three figures sections and their e2e update.
- **Tier 2 (must):** items 5–6, conduct in the proposal and `RENEWAL_CAM`.
- **Tier 3:** item 7, the module section codes.
- **Tier 4 (first to cut):** item 8, the renewal case builder.

### Items

1. **`cps.assessment`.**
   - Quote risk `GET /api/assessments/{ref}/of-record` verbatim, reusing the case view's parsing (`CaseViewService.java:959`).
   - With no confirmed assessment, the section is `NOT_STATED` with the reason, through `notStated` (`:460-467`), never a 0.
   - Always present.
2. **`cps.prior_conditions`.**
   - The prior deal is `copiedFromReference` (`:121-122`). With none, the section is NOT_STATED, reason "not a renewal".
   - List the prior deal's sanction CPs, covenants (tracking state) and CAD deviations / waivers from decision's own registers. Each row gives its text, source and status (MET / BREACHED / WAIVED / OPEN / NOT_STATED, quoting the register's own state).
   - Deterministic, quoted, read-only. Always present.
3. **`cps.projection_validation`.** Quote lane c's read verbatim, with the 404 rule above. Always present.
4. **Placement and the package.**
   - The three sections are CPS-only sections at orders 995, 996 and 997 in `figureSections`.
   - Their text is appended at `:496-498`, after `conductText`. The sections are added after the `conductSection` add (`:503`), and the new methods go after `conductSection` (closes `:599`).
   - Every package now has 15 figure sections (12 today, `e2e_aicam_memo.py:301`). In `e2e_aicam_memo.py:301`, replace `len(secs) == 12` with the exact key set (list all 15 keys), and update the description at `run_regression.py:238`.
   - Grep `scripts/` for `figureSections`, `packageSha` and "twelve" / "eleven", and update every pin.
   - In the handoff, state how the change moves `packageSha256` / `packageTextSha256` for every deal, and what AI CAM does with a memo imported before (staleness). Do not fix that; report it.
5. **Conduct in the proposal.**
   - `secAccountConduct` (`:1266`) quotes portfolio's per-obligor conduct read, the read `conductSection` already makes (`:584`), verbatim.
   - An undelivered metric is absent, never 0. An outage shows the upstream reason through `UpstreamErrors`.
   - This changes FULL_CAM's `account_conduct` output. Say so, with the reason, and grep the suites for the old sentence (`:1270-1272`).
6. **`PROPOSAL_FORMAT/RENEWAL_CAM`.**
   - `config-service/.../seed/RenewalPackSeeder.java` `@Order(33)`, absent-only, active, explicit-pick (`"segment", ""`).
   - It holds FULL_CAM's sections (`MasterSeeder.java:1435` onwards) plus `assessment`, `prior_condition_compliance` and `projection_validation`, placed after `account_conduct`.
   - The `renderSection` cases go after `regulatory_compliance` (`:864`); the new `sec…` methods go before `secDeviations` (`:1398`).
   - Declare it in `config/base-posture/in-force.d/u1-b.json`: an active layout that is in force only when chosen.
7. **Module section codes** (`modules/ai-cam`).
   - Add `p2_assessed_limits` and `p2_prior_conditions` to `seed/sections.json` (26 → 28), to `seed/template.json` as two new `sections` rows after the `p2_credit_structure` row (`:200-201`, keeping the orders a strict sequence; add a `depends_on` entry only where a row should depend on them), and to `SECTION_SUBJECTS` (`src/cam/baseline/prompts.py:117`), each with a `seed/prompts/<code>.md` (the seed test counts one prompt per code). Update the format doc `docs/formats/credit-application-full-review.md` and the comment at `analytics.py:34`.
   - Move the tests to 28 (`test_seed_data.py:108-111`, `:124`; `test_section_subjects.py:176-183` if a new code belongs in a subject set; the "26 sections" text in `test_runs_dashboard.py:135` and `test_run_observability.py`).
   - In `AiCamSectionMap.DEFAULT`, after `:56`, add `fig("p2_assessed_limits", "cps.assessment")` and `fig("p2_prior_conditions", "cps.prior_conditions")`.
   - In `e2e_aicam_memo.py`, the `SKIPPED` set (`:432-435`) and the reason tuple (`:442-446`) each gain the two codes.
   - Find out how the module reloads its seed on an existing store (baseline handling), and what it does with a skip code it does not hold; state both. If an existing store keeps 26 sections, say what an operator must do; never write to a store from CPS.
8. **The renewal case.**
   - `docs/demo-case/run_case.py --renewal` builds a renewal of the existing Kestrel case through copy-from, after the prior deal is decided.
   - It is synthetic and labelled. There is no second fixture.

**Suite `scripts/e2e_renewal_pack.py`,** after `e2e_memo_studio` (`:239`). It asserts:
- each new figures section equals its source, re-read;
- NOT_STATED where the source holds nothing (a non-renewal; no assessment);
- `cps.projection_validation` follows the 404 rule on this branch and quotes the read verbatim when it answers. Print which path ran, so that the integrator can confirm READ after the merge;
- a RENEWAL_CAM proposal renders all three sections;
- FULL_CAM for a non-renewal is byte-identical except `account_conduct`;
- rating, pricing, capital, the assessment of record, routing and the case view are byte-identical before and after;
- the seeded RENEWAL_CAM payload re-submitted through the API is accepted.

**Shared files: lane b's anchors.**
- `run_regression.py`: the `:238` description, and the insert after `:239`.
- `FiguresPackageService.java` and `CreditProposalService.java`: lane b only.

**Do NOT edit:** `MasterSeeder.java`, `AiCamMemoService.java`, `NarrativeHolds.java`, `MasterController.java` (RENEWAL_CAM needs no new validator), any risk-service file, `Masters.tsx`.

**Mutation proofs:**
- point `cps.assessment` at a stale field (the re-read check fails);
- drop the not-a-renewal branch (the NOT_STATED check fails).

**Proposed CLAUDE.md text:** one bullet after "Facility assessments are deterministic, governed and pinned". It covers the renewal figures sections, RENEWAL_CAM and the NOT_STATED rules.
