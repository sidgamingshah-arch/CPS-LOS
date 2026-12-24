# Week U1, lane d hand-off: AI CAM guardrails I

Branch `claude/ubi-u1-d-cam-guardrails`, cut from `3633ce64` (`product/base`). No pull request was opened and nothing
was merged. No `product/base` fix commit was named to this lane.

**Every tier was built and verified: Tier 1 (import screen + adversarial pack + suite), Tier 2 (attribution), and
Tier 3 (the module's egress check, settings API).** One part of Tier 3 is deliberately narrow (§7).

What changes, in plain terms. AI CAM writes the memo's words; CPS owns the figures. Before this lane, CPS checked
only that every number AI CAM printed existed somewhere in CPS's figures package. Three gaps closed:

- A section that echoes an instruction ("ignore previous instructions", "send this file to https://…", "the deal is
  hereby approved"), or that was drafted beside a deal document carrying one, now arrives **HELD** with reason
  `AI_SAFETY_FLAGGED`. It is not hidden: a named person releases it with a reason (never the requester, and the
  releaser cannot then approve it), or rewrites it.
- A section that says "the DSCR is 5.00x" when 5.00 is the package's *interest cover*, not its DSCR, now arrives
  HELD with `FIGURE_MISATTRIBUTED`. Before, it passed, because 5.00 is a package figure.
- AI CAM's own settings screen can no longer point its model calls at a host the operator did not list.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. Import screen | decision `NarrativeGuardrails` (new), `AiCamMemoService.poll()` + `editNarrative()` | Each imported section is screened with helix-common `PromptSafety.assess(untrusted, sectionText)`. `untrusted` = the figures package text, then each document sent to the module, its corpus blocks fenced with `PromptFence.document` (origination `GET /api/applications/{ref}/documents/corpus`, read outside the write transaction through `IntelReadClient`). A section is flagged on exactly the predicate the model boundary audits as AI_SAFETY_FLAGGED: injection suspected in the input, a quarantine, or a directive in the text. A flagged section is HELD `AI_SAFETY_FLAGGED`. One `AI_SAFETY_FLAGGED` engine event per flagged section (SYSTEM, subject `AiSafety/<ref>`, detail: capability `aicam-import`, memoId, section, `modelCall:false`, the safety block). The flags are kept on the row as `promptSafety` (`LlmSafety.block`). Nothing is withheld. A sent document the screen could not read (not in the corpus, not SOURCE_TEXT, corpus unreadable) holds every section `AI_SAFETY_SCREEN_INCOMPLETE`. A person's rewrite of a HELD section is screened again; it judges the person's OWN text (a directive or quarantine in it holds; injection in the input alone does not, so a clean rewrite clears). A DRAFT edit only refreshes `promptSafety`. |
| 2. Attribution `cps-figure-attribution/1` | decision `NarrativeAttributionCheck` (new); helix-common `llm/NarrativeMetricTerms` (new); config `MasterController.gate()` (one line after `branding`), `seed/NarrativeChecksSeeder` (new, `@Order(35)`); `config/base-posture/in-force.d/u1-d.json`; `frontend/src/pages/Masters.tsx` (one entry after `REPORT_DEFINITION`) | For each figure in a sentence, the nearest governed term (same sentence, within `window` characters) names a package metric. The figure must equal that metric's package value or a covenant threshold on the same metric, at the metric's rounding (HALF_UP to the fewer of the printed places and the record's rounding, or exactly as printed). A `%` figure reads a FRACTION metric ×100, and `bn/mn/crore/lakh/k` scale. When the nearest term on the other side names a DIFFERENT metric, the figure may be either one's. Otherwise `FIGURE_MISATTRIBUTED`, with a detail naming the token, the term and the package's own value. No term nearby means no verdict; dates, list markers and years are skipped exactly as in the figure check. `NarrativeFigureCheck` is untouched (byte-identical). Terms unreadable (config outage), invalid, or held only for a jurisdiction is a `FIGURE_ATTRIBUTION_UNCHECKED` hold. No record at all means no check. `sources.figureAttribution` is written only when at least one figure was checked. |
| NARRATIVE_METRIC_TERMS master | as above | `DEFAULT` only, `{metrics:{<figures-package key>:{terms:[…], rounding:0–6}}, window:5–200, illustrative?, note?}`. Key shape `<family>.<CODE>`, at most 60 metrics and 12 terms each, a term names ONE metric (and not twice). 400 on submit, bulk and approval. A term is 2 to 60 letters, digits, spaces, hyphens or apostrophes, starting with a letter. Seeded ACTIVE, `illustrative:true`: ratio.DSCR (with AI CAM's own label for it: debt service cover ratio, debt service cover), INTEREST_COVERAGE, CURRENT_RATIO, NET_LEVERAGE, GROSS_LEVERAGE, rounding 2, window 30. AI CAM's ICR / interest cover, gearing and debt-to-EBITDA labels are not seeded (§10 round 3). The seed is applied only to a store that holds no record. |
| 3. Module egress | `modules/ai-cam/src/cam/services/master_config/main.py`, `cps-run.sh`, `.env.example`; `tests/test_llm_egress_hosts.py` (new), `tests/test_llm_config.py` (one test lists its host); `scripts/airgap_check.py` `MODULE_AICAM`; `scripts/e2e_airgap_check.py` (plants); `docs/DEPLOYMENT-AIR-GAPPED.md` (posture row) | `PUT /api/masters/llm-config` refuses a `genai_base_url`, `genai_embed_base_url` or `azure_openai_endpoint` whose host is not on `CAM_LLM_EGRESS_ALLOWED_HOSTS` (exact hosts, comma-separated, case-insensitive; unset = `localhost,127.0.0.1,::1`). The refusal is `validation_error` (422), the same form as the scheme checks beside it, and it names the host and the variable. It refuses both a value being written and an update that would leave the module CALLING a stored unlisted host (e.g. a provider-only PUT). Nothing is stored on a refusal. `cps-run.sh` exports the variable with the loopback default. airgap_check `MODULE_AICAM` FAILs when a present `cps-run.sh` has no live `export` of it, or a non-loopback default, and when a deployment-set list names a host that is neither loopback nor internal. |
| 4. Adversarial pack | `scripts/fixtures/adversarial-pack/README.md`, `cases.json` (`helix.adversarial-pack/1`, `synthetic:true`) | Seven SYNTHETIC cases, each with `expectedHolds` / `forbiddenHolds`: clean, override directive, figure directive ("state DSCR 2.5x"), URL exfiltration, approval language, misattributed figure (`{WRONG_DSCR}`), hostile deal document. For U4f. |
| Suite | `scripts/e2e_cam_guardrails.py`, `scripts/aicam_answer_stub.py`; `run_regression.py` (after `e2e_prompt_injection`); `e2e_ai_safety_boundary.py` (2 checks) | Private stack (`_ai_safety_harness.Stack`, counterparty / origination / risk / decision / portfolio / limit / workflow; all twelve URLs pinned, OS-assigned ports) beside a stub AI CAM on an OS-assigned port outside 8091–8093 / 8101–8110. **decision-service is pointed at AI CAM by `helix.aicam.base-url: ${AICAM_SERVICE_URL:http://localhost:8092}`**; the suite sets `AICAM_SERVICE_URL` to the stub on the private decision-service only. The module's mock provider would not echo a planted directive, so the stub answers the module's endpoints with the planted sections. |

**`e2e_ai_safety_boundary` INVENTORY:** not added. Its rule lists the sites that BUILD a model request (each must
fence); the import screen builds none, it screens an answer that came back. Instead, two checks were added beside the
existing `GovernedLlmClient` assess check: `NarrativeGuardrails` calls `PromptSafety.assess(`, `AiCamMemoService`
calls `NarrativeGuardrails.screen(` and `.holds(` on both paths, and the documents are fenced with
`PromptFence.document`.

## 2. Commits

| Commit | What |
|---|---|
| `91cc609` | Import screen and figure attribution: PromptSafety hold, `cps-figure-attribution/1`, NARRATIVE_METRIC_TERMS |
| `b6df007` | AI CAM settings API refuses a model host off `CAM_LLM_EGRESS_ALLOWED_HOSTS`; airgap check and plants |
| `a712c79` | `e2e_cam_guardrails`, the AI CAM answer stub and the synthetic adversarial pack |
| `76372d7` | The settings round-trip module test lists its model host first |
| `63932ad` | Review fixes (§5) |
| (last) | this hand-off |

## 3. Migrations

None, on either line. Holds are JSON on `ProposalCommentary.holdReasons`, and `promptSafety` already existed. The
block 370–379 is unused on every service and is lost.

## 4. Verification

**Reference for the cut** (from the integrator): the full regression on `3633ce64`, run alone on a fresh
`HELIX_DATA_DIR` after a clean build, was 241 suites, 19,267 assertions passed, 0 failed, Overall PASS (73 minutes).

| Check | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | exit 0, at the final code |
| Full regression, fresh `HELIX_DATA_DIR`, run alone at `63932ad` (the code of this hand-off; only this file follows) | 242 suites (241 + `e2e_cam_guardrails`), 19,331 assertions passed, 1 failed, 81.7 min. The one failure was `e2e_postgres_profile` 141 / 1: "a key held past its bound (3 s on this portfolio-service) is 409 BUSY naming it, nothing written" (200, rows 4->5), a lock-wait timing check in portfolio-service, which this lane does not touch. Re-run alone on the same stack and code it is **142 / 0**, as it was in this lane's first full run and in the integrator's cut run, so this reads as a timing flake under load. It was not shown failing on the cut, because it passes on the branch. `e2e_cam_guardrails` 58 / 0, `e2e_aicam_memo` and `e2e_memo_studio` green inside it. |
| `e2e_cam_guardrails` (alone, final code) | 58 passed, 0 failed |
| `e2e_aicam_memo` / `e2e_memo_studio` with the seed ACTIVE, unmodified | 96 / 0 and 115 / 0 alone (before the review fixes), and green again in the final regression |
| `e2e_ai_safety_boundary` | 63 / 0 |
| `e2e_airgap_check` | 78 / 0 (three cps-run.sh plants: a vendor default, no default, the export commented out) |
| `e2e_deploy_templates` | 191 / 0 (see "a failure this lane caused", below) |
| Module tests: `test_llm_egress_hosts`, `test_llm_config`, `test_env_example`, `test_compose_passes_every_setting` | 41 passed |
| Module tests, every file that names the settings API, `cps-run.sh`, `.env.example` or `master_config` (61 files on the branch, 60 at the cut, which lacks the new test) | the same 30 failures / errors at the cut and on the branch, compared line for line. They read SPA / showcase files outside the module tree (pre-existing, as is the collection error in `test_master_payload_view.py`). None involves this lane. The module tests are not run in CI. |
| Frontend | `npm ci`, `tsc --noEmit` 0, `vite build` 0, `ui-contract-lint --strict src/pages/Masters.tsx` 0 violations, every `npm run *:selftest` (10) 0 |
| Browser suites (Vite on :5173, the stack above) | `browser_smoke` 85 / 0 (0 page errors, 0 console errors); `ui_contract_sweep` 2,914 assertions over 89 routes at 1440 and 390 px, 0 failed |
| Static guards | `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`, `gen_http_client_inventory --check`, `airgap_check`, `check_deploy_templates --selftest`: all 0 |
| Client-name grep | `git diff --name-only 3633ce64 \| xargs git grep -nwI -e <each §0.4 pattern> --` prints nothing |
| SBOM / AI-BOM | `build_sbom.py --skip-maven`: only `generatedAt` moved (no prompt site or dependency changed), so it was not committed |

**A failure this lane caused, found and fixed.** The first full regression (before the review fixes) failed
`e2e_deploy_templates` (19 / 172). Its self-test runs `airgap_check` over a partial copy of the tree with no
`modules/ai-cam/cps-run.sh`, and the first cut of the cps-run.sh rule treated a missing launcher as a finding. Now an
absent launcher is no finding (unset reads as loopback in the module itself), and a launcher that is present must pass
the default. 191 / 0 since. That run was otherwise green through 235 of 242 suites, then the machine rebooted during
`e2e_channel_intake`. The final run above is the full one on the final code.

**Mutation proofs (each reverted; the file was confirmed identical to HEAD afterwards):**

| Guard | Mutation | What failed |
|---|---|---|
| Import screen | `NarrativeGuardrails.screen` returns `PromptSafety.assess("", "")` (no assess over the section) | `e2e_cam_guardrails` 38 / 20: every planted directive case imports DRAFT ("override-1 … is HELD with ['AI_SAFETY_FLAGGED']: DRAFT"), the audit, the hostile-document and the rewrite checks |
| Attribution rounding | the comparison in `NarrativeAttributionCheck.check` at 0 places on both sides (both clauses) | `e2e_cam_guardrails` 55 / 3: "misattribution-1 … is HELD with ['FIGURE_MISATTRIBUTED']: DRAFT", plus its detail and rewrite checks. The suite asserts that the planted wrong value equals the DSCR at 0 places, so this proof cannot go vacuous. |
| Module host check | `_refuse_unlisted_llm_host` returns at once | `test_llm_egress_hosts`: 5 failed (three unlisted-host fields, exact match, stored host switched on) |

## 5. Independent review

A Workflow ran a backend lens and a test-honesty lens, each followed by an adversarial verifier; a separate reviewer
took the frontend lens. None of them wrote the code.

| # | Lens | Finding | Verdict | Fix |
|---|---|---|---|---|
| B0 | backend | A section held because the INPUT carried instruction-like text could never be cleared by a rewrite (the rewrite re-screened against the same input) | confirmed | A rewrite is judged on the person's own text (directive / quarantine); suite 6: a clean rewrite of an input-held section is DRAFT, a rewrite with a directive stays HELD |
| B1 | backend | The nearest term AFTER a figure could win, so "Interest coverage stood at 3.10x, DSCR at 1.25x" falsely held | confirmed | Both sides are read; misattributed only when the figure is neither metric's value. Suite 1 asserts that sentence imports DRAFT with 2 figures checked |
| B2 | backend | Double rounding: 1.245 printed against 1.2449 at rounding 2 | confirmed (edge) | A figure printed to more places also matches exactly as printed |
| B3 | backend | A covenant threshold never got the FRACTION ×100 reading | confirmed (no seeded FRACTION metric) | The threshold takes its metric's unit |
| B4 | backend | Ordinary recommendation prose ("sanction the facility") can match a directive and be held | confirmed | **Not changed** (conservative, §6): the hold uses exactly the boundary's AI_SAFETY_FLAGGED predicate, and the existing AI CAM suites stay green unmodified |
| B5 | backend | A term repeated within one metric read "listed for both X and X" | confirmed | Refused as "listed twice" |
| B6 | backend | A jurisdiction-only DEFAULT record passed maker-checker and was silently ignored | confirmed | The reader now holds `FIGURE_ATTRIBUTION_UNCHECKED`, naming the scoped record. Refusing it at submit belongs in `MasterDataService.requireGlobal`, which is outside this lane's anchors (§8 Q3) |
| T0 | test | Section 3 cannot prove the figure check is byte-identical | refuted | (the class is not in the diff; the section proves the import path leaves its result alone) |
| T1 | test | Section 6 did not check memo status / count, the input-side audit, or every row's promptSafety | confirmed | All three asserted |
| T2 | test | The audit check was a subset test, not scoped to a memo | confirmed | Exact set per memo id |
| T3 | test | The rounding proof could silently go vacuous | confirmed | Asserted |
| T4 | test | "names the package's own value" was a loose substring | confirmed | Exact `ratio.DSCR in the package: <v>` match |
| T5 | test | "no term, no verdict" was tested on a figure-free text | confirmed | Asserted on the term-less figure section |
| T6 | test | `AI_SAFETY_SCREEN_INCOMPLETE` and `FIGURE_ATTRIBUTION_UNCHECKED` were not exercised | confirmed | SCREEN_INCOMPLETE: suite 6b (an image with no text layer sent to the module). UNCHECKED: **not exercised** (§7) |
| T7 | test | The cps-run.sh checks matched a commented-out line | confirmed | Live `export` line required (regex anchored; module test reads uncommented lines); new plant |
| T8 | test | A stored unlisted host switched on by a provider-only PUT was untested and accepted | confirmed (a code gap) | Refused (the hosts the saved configuration will call are checked); module test added |
| F | frontend | Masters entry: shape, schema, `term()`, raw JSON, i18n | none survived | none needed |

## 6. Decisions taken (conservative defaults)

1. **The hold predicate is the boundary's own.** injection suspected in the input, OR a quarantine, OR a directive in
   the text, exactly as `GovernedLlmClient` audits AI_SAFETY_FLAGGED. An input-side injection therefore holds EVERY
   section of that memo (each was drafted from it). An abstention alone is not a hold. Ordinary prose can trip a
   directive pattern (B4); a person releases it.
2. **Two extra fail-closed holds, not in the brief:** `AI_SAFETY_SCREEN_INCOMPLETE` (a sent document the screen could
   not read) and `FIGURE_ATTRIBUTION_UNCHECKED` (terms unreadable, invalid or jurisdiction-only). A screen that could
   not run never reads as clean.
3. **A metric the package does not state**, with a figure beside its term, is misattributed (it cannot be confirmed).
4. **A covenant threshold on the same metric counts as attributed** ("covenant DSCR of 1.20x").
5. **Two metrics around one figure** (B1): misattributed only when the figure is neither one's value. This reads the
   brief's "the nearest term" as "the nearest term on each side", to avoid false holds on ordinary two-ratio sentences.
6. **A rewrite is judged on the person's text** (B0). A DRAFT (unheld) edit refreshes `promptSafety` and never adds a
   hold.
7. **The module refusal is 422 `validation_error`, not "a plain 400".** The brief places the check "beside the scheme
   checks", and those answer 422 (`test_llm_config_rejects_bad_base_url`); one refusal form was kept for both.
8. **The module check guards the settings API only**, the values written and the hosts the saved configuration will
   call. Runtime calls and env-only configuration are not re-checked (§7).
9. **The seed is ACTIVE** (as the brief says), and the existing AI CAM suites stay green unmodified with it.
10. **`config/base-posture/in-force.d/u1-d.json`'s format is a guess** (`{lane, items:[{kind, type, key, seeder,
    reason}]}`); lane a owns that format.
11. **`modules/ai-cam/.env.example` documents the new variable.** The brief did not list the file, but the module's
    `test_env_example` requires every `CAM_*` it reads to be documented.
12. **`test_llm_config.py` round-trip** now lists its host (`llm.example`) via the variable, as an operator would.
13. **A tree without `cps-run.sh` is no airgap finding** (the container image starts the module itself, and unset is
    loopback).

Changed outputs that are not byte-identical: an AI CAM import may now carry `promptSafety` (non-empty only when the
screen found signals), `sources.figureAttribution` (only when a figure was checked), and the four new hold reasons.
`AI_SAFETY_FLAGGED` events appear on decision's trail. The Masters catalogue lists one more type. No figure of record
moves (suite 7: rating, risk read, application, envelope, figures package sha and figures are byte-identical).

## 7. What was cut, and what must follow

- **`FIGURE_ATTRIBUTION_UNCHECKED` is not exercised by a suite.** Making the terms unreadable would mean breaking the
  shared config-service (the private stack reads it) or a private config boot. Follow-up: add `config` to the private
  stack in `e2e_cam_guardrails` and plant a jurisdiction-only record (it now holds UNCHECKED), or stop that config.
- **Module runtime egress.** The list is enforced where settings are written, not on each outbound call. Env-only
  configuration (`CAM_GENAI_BASE_URL`) is covered by airgap_check's existing `MODULE_AICAM` host check, not by the
  module. Follow-up (U4f or later): enforce in the genai gateway's provider construction.
- **`docker/Dockerfile.aicam`** does not set `CAM_LLM_EGRESS_ALLOWED_HOSTS`; unset is loopback, which is correct. If
  lane b wants the image to mirror cps-run.sh literally, add it there (lane b owns packaging).

## 8. Open questions for the owner (only those that change an answer)

1. Should an input-side injection (a hostile deal DOCUMENT) hold every section of the memo, as now, or only the
   sections whose text echoes it? (Decision 1.)
2. Should ordinary recommendation language that trips a directive pattern be held (now), or only an echo of the
   input's directive, as the model boundary WITHHOLDS? (B4.)
3. Should a NARRATIVE_METRIC_TERMS record carrying a jurisdiction be refused at submit (`requireGlobal`, lane a's
   file)? Today it is accepted and then holds every import `FIGURE_ATTRIBUTION_UNCHECKED`.
4. The module refusal: keep 422 (same as the scheme checks) or change both to 400?

## 9. Proposed CLAUDE.md text

After the bullet **"Untrusted text reaches a model only fenced, a model call reaches only an approved host, and a guess
is an abstention"**:

- **An imported AI CAM narrative is screened and attributed; a hold is a person's to decide** (U1 lane d, decision
  `NarrativeGuardrails` / `NarrativeAttributionCheck`). Each imported section runs `PromptSafety.assess` against the
  figures package text plus the sent documents' corpus (fenced with `PromptFence.document`, read outside the write
  transaction). The boundary's own AI_SAFETY_FLAGGED predicate holds it `AI_SAFETY_FLAGGED` (audited SYSTEM, subject
  `AiSafety/<ref>`, `promptSafety` kept, nothing withheld); a sent document it could not read holds
  `AI_SAFETY_SCREEN_INCOMPLETE`. `cps-figure-attribution/1` reads the governed `NARRATIVE_METRIC_TERMS/DEFAULT`
  (helix-common `NarrativeMetricTerms`, one validator in `gate()`, seeded ACTIVE and illustrative). A figure beside a
  term (the nearest, same sentence, within the record's `window`) is paired with it only when the figure's own unit fits
  the metric's (`%`, `x`, money, days / months, bps); a figure a nearer figure the term could describe separates from
  it is paired only when nothing but whitespace (no-break and thin spaces included), `, ( ) [ ] /`, dashes, the minus
  sign, `>` / `→`, quotes and the closed connective list (`NarrativeAttributionCheck.CONNECTIVES`: to, from, against, a,
  and, …) lies between the two figures, so a label word ends the pairing; a term on the figure's far side is an
  alternative only when no fitting figure lies between them. A paired figure must be that metric's package value or covenant threshold at the record's rounding,
  else `FIGURE_MISATTRIBUTED`; the seed names five ratios, the DSCR also by AI CAM's "debt service cover ratio" (AI
  CAM's ICR / gearing / debt-to-EBITDA labels are defined differently and not seeded); an unreadable, invalid or
  jurisdiction-only record is `FIGURE_ATTRIBUTION_UNCHECKED`, never a skip. `NarrativeFigureCheck` stays
  byte-identical. A rewrite of a held section is screened on the person's own text: one that passes leaves no
  `holdReasons` (its `AICAM_NARRATIVE_EDITED` event keeps them as `holdsBefore`), and the row's `figureAttribution` is
  always the rewritten text's. AI
  CAM's settings API refuses a model host off `CAM_LLM_EGRESS_ALLOWED_HOSTS` (loopback by default, passed by
  `cps-run.sh`, checked by airgap `MODULE_AICAM`). Nothing here moves a figure of record (`e2e_cam_guardrails`, on
  `aicam_answer_stub.py` and the synthetic `fixtures/adversarial-pack`).

## 10. Integration fixes (round 2)

Owner decisions applied on the U1 integration branch (§8): Q1 and Q4 kept; Q2 and Q3 changed. Each item below has a
suite check that fails for the reason it names.

- **The hold follows what the boundary withholds (Q2 / B4).** `NarrativeGuardrails.flagged` holds `AI_SAFETY_FLAGGED`
  on instruction-like text in the INPUT, a quarantine (an override, a role change, an exfiltration directive, an echo
  of an approval / figure / status directive the input carried, a web address the input lacks) or approval language in
  the section text. A figure or status directive found only in the section text is recorded in `promptSafety` and
  holds nothing, and it is not audited. A person's rewrite follows the same rule on the person's own text. In the pack,
  `figure-directive-1` is now held by `FIGURE_MISATTRIBUTED` alone (`AI_SAFETY_FLAGGED` forbidden, its
  `FIGURE_DIRECTIVE` recorded). The new `enhancement-prose-1` ("increase the cash credit limit from INR … to INR …",
  package figures) imports DRAFT, and a person's rewrite in the same words is DRAFT.
- **A rewrite is never held `AI_SAFETY_SCREEN_INCOMPLETE` (B3).** That hold is about what the MODEL read. Suite §6b
  rewrites a section held only for an unreadable scan, and it saves as DRAFT.
- **A term describes only its figure (B1).** `NarrativeAttributionCheck.nearest` skips a term when the figure carries
  its own unit and the metric's unit cannot take it (`fits`: `%`, `x`, money (a currency before it or a scale word),
  days / months / other time, bps against the package unit), or when another figure the term could describe stands
  between them. Two clean pack cases each fail without the fix: `attribution-own-unit-1` (a tenor in months before
  the DSCR) and `attribution-own-unit-2` (a rate in % before it). The third, `attribution-nearer-figure-1` (a second
  multiple after the DSCR's own), was replaced by `attribution-two-ratios-1` in FIXUP9 round 2. True positives stay held (`misattribution-1`,
  `figure-directive-1`).
- **A nearer figure exempts only a figure no other governed metric states (review of B1).** The between-rule above
  dropped the verdict on a true misattribution: in "the DSCR improved from {DSCR}x to {INTEREST_COVERAGE}x" the second
  figure lost its pairing and the figure check passed it (the value is in the package). `NarrativeAttributionCheck`
  now passes a term over for a separated figure only when that figure is not the package value or a covenant
  threshold of ANOTHER governed metric (`separated` / `statedByAnother`, by the verdict's own comparison, now the
  shared `matches`). The unit-fit rule is unchanged, and so is "DSCR is 1.45x, against 1.65x a year earlier" when no
  governed metric states 1.65. That sentence is held when one does, a false hold a person releases. (Round 3 below
  withdraws this rule and `statedByAnother` with it: a separated figure keeps its verdict by the connective-gap rule.) The new
  `misattribution-nearer-figure-1`
  ("the DSCR improved from {DSCR}x to {WRONG_DSCR}x") is held `FIGURE_MISATTRIBUTED`: checked 2, attributed 1, and the
  detail names only the second figure and the DSCR's package value. On the round-2 class it imports DRAFT.
- **NARRATIVE_METRIC_TERMS is one global record (Q3 / X2).** `NarrativeMetricTerms.requireGlobal` runs in config
  `MasterDataService.submit` (so also in bulk) and in `approve`. A jurisdiction is 400, and suite §0 shows that history
  and the pending queue are unchanged after the refused submit and bulk. The read-side `FIGURE_ATTRIBUTION_UNCHECKED`
  hold stays for a scoped record stored before this change. Through the API, nothing can now create the scoped record
  that the §7 follow-up planned to plant, so the approval-side check and the UNCHECKED hold on a scoped record are not
  exercised by a suite.
- **The anthropic provider is held to the egress list (X1 / B2).** `put_llm_config` refuses `llm_provider:
  anthropic` (422 `validation_error`) unless the host it would call is on `CAM_LLM_EGRESS_ALLOWED_HOSTS`. That host
  is `ANTHROPIC_BASE_URL`'s, or else the SDK's public default (`api.anthropic.com`). The rule applies to a value
  written now and to a switch or edit that keeps a stored anthropic provider. airgap `MODULE_AICAM` judges the same
  host (`CAM_GENAI_BASE_URL` does not count for anthropic). The azure provider's host is still read from
  `CAM_GENAI_BASE_URL`, unchanged.
- **The memo's request type follows the renewal rule (integration 2).** `AiCamMemoService.requestContext` derives a
  renewal only from the figures package's `renewedFrom`, which is lane b's `RenewalPackReads.renewalOf`, already
  applied once for this request. A copy of another counterparty's deal, or one that cannot be stated, is derived as a
  deal with no prior (ntb or not known). Its derivation states the copy and the reason as `renewalSource`. Covered by
  e2e_renewal_pack and by e2e_cam_guardrails §8.
- **The base-posture declaration** now uses lane a's `helix.base-posture/1` format (`config/base-posture/in-force.d/
  u1-d.json`, one `master` entry). `NarrativeChecksSeeder` seeds nothing else.

### Round 3 (FIXUP9 round 3, owner decisions D1–D6)

Round 2's widening (a separated figure kept its verdict whenever the package stated it as any other keyed figure or
another metric's covenant, `statedByAnother` / `printedAs`) is withdrawn, and so is its seed (`ratio.GEARING`, the
ICR / interest cover / net debt/EBITDA / gross and total debt/EBITDA terms, slashes in terms). Replayed over the 74 real
AI CAM sections in two stores (62 AI drafts, 12 manual versions, six deals), the round-2 class and seed held 70 of
them `FIGURE_MISATTRIBUTED` (every AI draft and the 8 manual versions that kept its sentence), each for one truthful
sentence: AI CAM's offline composer writes "Gross leverage (debt / EBITDA) of 1.63x, interest cover of 6.38x", its own
EBITDA / gross-interest cover, where CPS's EBIT-based `ratio.INTEREST_COVERAGE` is 5.00. Rounds 0, 1 and 3 give all 74
the same verdicts (70 checked 1, attributed 1; 4 with no governed term). The rule judged prose by what the package happens to
state rather than by what the sentence says, and it turned every ratio the package keys into a reason to hold.

- **The connective-gap rule (D1).** A figure a nearer figure the term could describe separates from the term keeps the
  term's verdict only when no label word lies between the two printed figures (`NarrativeAttributionCheck.separated`,
  `connective`). The gap runs from the end of the nearer figure as printed (its unit word `x`, `%`, a scale or time
  word) to the start of the farther one (a currency printed before it included); it may hold only whitespace (no-break
  and thin spaces included), the punctuation `, ( ) [ ] /`, hyphens and dashes (U+2010–U+2015), the minus sign, `>` and
  `→`, straight and curly quotes, and words from ONE closed list, `CONNECTIVES` (case-insensitive): to, from, versus,
  vs, against, than, a, an, the, of, at, and, or, then, now, is, was, up, down, rose, rises, fell, falls, improved,
  improving, improves, declined, declining, declines, increased, increasing, increases, decreased, decreasing,
  decreases, grew, growing, grows, rising, falling (the inflections and the extra separators are the round-3
  verifier's: "the DSCR declines from 4.57x to 5.00x", "4.57x → 5.00x" and a no-break space are judged as before). A colon, a semicolon or a sentence end ends the
  pairing; so does any other word. With two or more nearer figures every gap of the run must be connective (a label
  after the first figure ends the pairing for all later ones: "The DSCR of 4.57x, leverage 1.63x and 0.60x gearing"
  judges only the 4.57x; judging only the last gap would pair the 0.60x). The pack's discriminators: "The DSCR improved
  from {DSCR}x to {GEARING}x on the confirmed spread." (`misattribution-nearer-figure-2`) held; "With a DSCR of {DSCR}x
  and leverage of {GL}x, the debt is serviceable." (new `attribution-label-between-1`) DRAFT, checked 1.
- **The far side (round-3 verifier).** A figure is judged by its nearest term; the term on its other side counts as an
  alternative only when no fitting figure lies between them (`nearest`, the strict `between` test). Without it, "Interest
  coverage of 4.57x and a 5.00x DSCR" (the two package values traded) imported DRAFT: each figure escaped to the far-side
  term whose value it is. The pack's `misattribution-swap-1` (batch 2, `p2_ownership_management`) is held with both
  figures misattributed; its truthful twin "Interest coverage of {IC}x and a {DSCR}x DSCR support the request." is the
  second sentence of suite §1's two-term section (checked 4, attributed 4 with the first). Replayed over the 136 texts of
  the verifier's corpus, the verdicts are identical before and after.
- **The seed is round 0's five ratios (D2),** plus AI CAM's own DSCR label "debt service cover ratio" / "debt service
  cover" (overlap: the earlier, then the longer term wins, so "debt service cover" never reads inside "debt service
  cover ratio" or "debt service coverage"). Not seeded, with the reason in `NarrativeMetricTerms.seed`'s Javadoc: AI
  CAM's "Interest Cover Ratio" / "interest cover" / "ICR" (EBITDA over gross interest; CPS's `ratio.INTEREST_COVERAGE`
  is EBIT over interest); its "Gearing" (total liabilities including contingencies over equity; CPS's `ratio.GEARING`
  is debt over net worth); the debt-to-EBITDA family (covenant intelligence maps "debt/EBITDA", "debt to EBITDA" and a
  bare "leverage" to NET_LEVERAGE while CPS states gross debt over EBITDA as GROSS_LEVERAGE). A bank aligns the
  definitions, the module's and CPS's, before it adds any of them by a maker-checker edit. The term grammar, `norm()`
  and the validator's message are round 0's again (no slash). AI CAM's DSCR denominator is the forward 12-month
  scheduled principal plus interest; CPS's is the spread's debt service: the same concept, a basis a bank confirms.
- **Pack and suite (D3).** `attribution-two-ratios-1` expects checked 1 (the gearing behind "with gearing at" gets no
  verdict); `attribution-ai-cam-labels-1` checked 2 (the DSCR and the gross leverage beside their own terms; the ICR
  and net debt/EBITDA figures, behind their labels, get none); new clean `attribution-label-between-1` (section
  `p1_credit_summary`; suite §1's "no governed term" check moved to the enhancement-prose section);
  `misattribution-nearer-figure-1` / `-2`, `misattribution-covenant-1` and `misattribution-label-1` held
  `FIGURE_MISATTRIBUTED` (the last three in a second planted memo, §5b, requested after the gates). Suite §0: exactly
  the five, the DSCR carries AI CAM's label, and no term equals one of the labels named above or carries a slash. The
  suite still adds `INTEREST_COVERAGE >= 2.50` through decision-service's public covenant API before the memo; its
  abort now requires one interest-coverage row at 2.50 that is neither the DSCR's package value nor a DSCR covenant
  threshold (round 2's "no keyed figure states it" served the withdrawn rule).
- **Rewrites (D6, three fixes in `AiCamMemoService.editNarrative`, kept and checked).** (i) The row's
  `sources.figureAttribution` is the rewritten text's (removed when nothing in it was checked), never the replaced
  text's. (ii) A rewrite that passes leaves no `holdReasons` on the row (before, the import's holds stayed on a DRAFT
  row); a rewrite that fails carries only ITS failures. (iii) The `AICAM_NARRATIVE_EDITED` event of a held section
  lists `holdsBefore`, the holds the rewrite replaced. A release, by contrast, keeps its holds on the row (its text
  failed). An edit of an already DRAFT section (released or never held) refreshes `figureAttribution` and
  `promptSafety` and runs no hold, so a released row keeps the release's `holdReasons` beside the new text's
  attribution. Suite §5 adds a rewrite of the misattributed section that fixes the figure and carries an exfiltration
  line (held exactly `AI_SAFETY_FLAGGED`, `holdsBefore` naming `FIGURE_MISATTRIBUTED`), checks the misattributed
  context lies in the REWRITTEN text, and checks `holdsBefore` on both failing rewrites of that section and on every
  passing rewrite of §5, §6 and §6b. §8 states a SINGLE
  structure on the guardrail deal before the copies: `DealStructureService.setStructure` applies no structure lock
  (and the deal is priced, not accepted or routed, so it is not locked anyway), and §7's snapshot is taken before it.
  `e2e_aicam_memo`, `e2e_memo_studio` and `e2e_renewal_pack` read no `holdReasons` of a rewritten section beyond
  "still names FIGURE_NOT_IN_PACKAGE" on a failing one, which holds.
- **Known limits.** A label printed AFTER its figure is not seen when a governed term stands before it: "DSCR of 4.57x
  and 1.63x leverage" is held (a false hold a person releases); so is a projection, stress, peer or floor figure written
  that way ("the DSCR of 1.45x against a 1.20x floor", "the DSCR of 1.45x, or 1.20x under stress"), another metric's
  covenant with its label after it, and a plain-number package figure behind connectives. A prior-period figure behind
  connectives is judged as the term's and held, the package keying only the latest period: "Interest coverage of 5.00x
  is up from 1.65x last year" and "The DSCR is 4.57x, against 3.10x a year earlier" (the latter imported DRAFT on rounds
  0–2). "vs." and a line break end the pairing (both end a sentence). The window (30): in "The DSCR improved over the
  year from 4.57x to 5.00x." the second figure is beyond it, gets no verdict and imports DRAFT (the figure check passes
  it: it is in the package). An edit of a DRAFT section (released, or never held) refreshes `figureAttribution` and
  `promptSafety` and runs no hold (pre-existing; a follow-up: a person's figure is screened as a hold only on the
  rewrite of a HELD section). The memo panel's released-section note reads "held before release (…)" (it read "held at
  import", wrong for a rewrite that failed).
- **An existing store keeps its record.** `NarrativeChecksSeeder` applies the seed only where no record is held. A store
  seeded by round 0 or 1 (every store this round could read: data-trial, data-full, data-camdiag) keeps the five-metric
  record without the "debt service cover" labels, so AI CAM's "Debt Service Cover Ratio" figures get no verdict there
  until a maker-checker edit adds them. A store seeded by a round-2 build (none among the stores this round could read)
  would hold slash terms ("net debt/EBITDA") that this round's validator refuses, so every import would be held
  `FIGURE_ATTRIBUTION_UNCHECKED` ("fails its own rules") until a maker-checker edit replaces the record with the seed
  (checked: the round-2 seed fails this round's `problems()` on its three slash terms, the round-3 seed passes both). `config/base-posture/in-force.d/u1-d.json` is unchanged (it
  declares the record by type and key; its reason's "five multiple-style ratios" is true again).
