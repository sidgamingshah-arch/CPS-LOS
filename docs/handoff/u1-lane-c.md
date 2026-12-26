# Week U1, lane c: projection validation — handoff

Branch `claude/ubi-u1-c-projection-validation`, cut `3633ce6416381b66e04a45e38d879f012806cedb` (`3633ce64`, product/base).
Both tiers were built: tier 1 (the read, the policy, the suite) and tier 2 (the card).

**What the lane does, in plain terms.** When a deal is a renewal, the bank wants to know whether the borrower did what
the bank expected last time. The read takes the projection the bank confirmed on the PRIOR deal (for example "revenue
880m in year 1") and puts it beside what the renewal's confirmed spread now shows for that year (for example "924m in
FY2026"). It states the difference (+44m, +5%) and whether that is within the tolerance the bank governs (10% for P&L
lines). Where it cannot tell honestly, it says Not stated with the reason. It never guesses, converts or writes
anything.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| The read | risk `api/ProjectionValidationController`, `service/ProjectionValidationService`, `dto/ProjectionValidationDtos` | `GET /risk/api/risk/{ref}/projection-validation`. Answers with the brief's fixed contract. Not `@Transactional`; no row, no audit event, no model call. |
| Origination structure read | risk `client/OriginationClient.structure(ref)` (+ `StructureViewDto`) | On the existing bounded client: 404 → null, anything else → 502. No new HTTP client. |
| Strict master read | risk `client/RiskMasterClient.resolveStrict(type, key, jurisdiction)` | The jurisdiction-aware read: 404 → empty, an outage → 502 (never a pass). |
| The policy validator | helix-common `com.helix.common.policy.ProjectionValidationPolicy` | Static `validate`, `inForce`, `parse`, `seed`. Closed top and line keys; every `lineClass` has a tolerance; no duplicate `line`; no line class or tolerance class with surrounding spaces; `basis` fixed; `minimumPeriods` 1–50, `scale` 0–8, tolerances ≥ 0; record key `DEFAULT`. |
| The gate | config `MasterController.gate()` | One line plus a one-line comment, directly after `ServicingPolicy.validate`. |
| The seed | config `seed/ProjectionValidationSeeder` `@Order(34)` | `DEFAULT`: REVENUE→REVENUE and EBITDA→EBITDA (class PROFIT_AND_LOSS, 0.10); DEBT→TOTAL_DEBT (BALANCE_SHEET, 0.15); `minimumPeriods` 1; `scale` 4; `illustrative: true`; **`active: false`** (not in force). |
| The suite | `scripts/e2e_projection_validation.py`, registered in `run_regression.py` after `e2e_assessment_engines` | 55 assertions. |
| The card | `frontend/src/pages/ProjectionValidationCard.tsx`, mounted in `Projections.tsx` | A read-only card on the Base tab, outside that tab's own early returns: StatusChip, DETERMINISTIC · READ-ONLY badge, the reason, policy / basis / currency, and a DataTable of lines with figures through `ValueView` ("Not stated" for null). GET only. |
| The api client | `frontend/src/api.ts` after `// ---- end [unit 3b-risk] ----` | `riskProjectionValidation(ref)` and its types. |
| The catalogue | `frontend/src/pages/Masters.tsx` after `PROJECTION_SCENARIO_SET` | "Projection validation policy (renewals)", family Rating & Scoring models. |
| Browser suite | `frontend/e2e/projection_validation_ui.mjs` | 11 checks (17 after the integration fixes, round 2). |

**What `ProjectionYear.year` denotes, from the code.** It is an INDEX from 1 to the horizon, counted from the deal's
base year, not a calendar year. The base year is the ordinal-0 spread period that the projection engine reads through
credit-inputs `latestFinancials` when the projection is confirmed. The read therefore dates index `i` as
`year(periodEnd of the prior deal's ordinal-0 period) + i`. It dates nothing unless all of these hold:
- the prior deal's spread is confirmed now;
- its `confirmedAt` is no later than the projection version's `confirmedAt`;
- its ordinal-0 period is 12 months, with an ISO `periodEnd` and a currency.

Otherwise the deal is NOT_STATED ("the prior projection's base year cannot be dated: …").

**The read's order:**
1. This deal's spread of record (an unknown reference is 404, an outage 502).
2. The policy: a blank jurisdiction, no record, an invalid record or a record not in force → NOT_EVALUATED, naming the master.
3. The structure: no `copiedFromReference` → NOT_EVALUATED "not a renewal".
4. The same counterparty on both deals (see §6) → otherwise NOT_EVALUATED.
5. The prior deal's latest CONFIRMED projection version → otherwise NOT_STATED "the prior deal has no confirmed projection".
6. This deal's spread state: SIMULATED_SPREAD or SPREAD_NOT_CONFIRMED → NOT_STATED.
7. The projection basis SOLO → otherwise NOT_STATED.
8. The dating rule above.
9. The lines, each with its own status, then the overall status.

## 2. Commits

| Commit | Subject |
|---|---|
| `8674812` | Projection validation: the risk read and its governed policy |
| `d00a7d3` | e2e_projection_validation, registered after e2e_assessment_engines |
| `610e80a` | e2e_projection_validation: reject any wrongly accepted submission so a mutated run leaves no pending record |
| `5b217c9` | read-only card on the Projections screen, the api client and the masters catalogue entry |
| `7220e42` | card: the policy as text; browser suite projection_validation_ui.mjs |
| `7641b7b` | review fixes: same-counterparty renewals only, line classes without spaces, the card outside the base tab's gates, suite audit per subject |
| `414a000` | suite: the validator refuses spaced line classes; renewal fixtures on the prior's counterparty |
| `01a4b9a` | the handoff |
| (this commit) | the owner's answers: exact tolerance comparison; the two intermittent suites fixed; the handoff updated |

No product/base fix commit was merged. The integrator reported none needed (see §4).

## 3. Migrations

None, on either line. The read persists nothing and the policy is a master record. Block 360–369 is unused on every
service; it is lost.

`config/base-posture/in-force.d/` does not exist at the cut. The seeded policy is not in force (`active: false`), so I
added no file there.

## 4. Verification

**Reference for the cut (from the integrator).** The full regression on `3633ce64`, run alone on a fresh
`HELIX_DATA_DIR` after a clean build, passed 241 suites and 19,267 assertions, with 0 failed (Overall PASS, 73
minutes).

**Build.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`: exit 0. This was the full reactor, and it was
re-run after the review fixes.

**Full regression, run 1** (before the review fixes, fresh data dir, alone on the stack): 236 OK, 4 FAIL, 81 min.
- `e2e_projection_validation`: 51/2. The suite file was edited mid-run for the review fixes while the old jars were still deployed. It is 54/0 on the fixed build.
- `e2e_pd_calibration` (I0) and `e2e_doa_matrix_validation` (E0), each "the live config.db is readable": both suites look for `config.db` under `HELIX_DATA_DIR`, and my regression shell had not exported it, so they read `./data`. That is an environment artefact. Rerun with it exported, they pass 204/0 and 90/0.
- `e2e_rating_history`, "the trail is time-ordered": its timestamps `…05Z` and `…05.018Z` sort wrongly as strings when a millisecond is exactly .000. That is an intermittent pre-existing defect in that suite, not in this lane, and it passed 80/0 on rerun. It is listed in §8.

**Full regression, run 2** (after the fixes, clean build, a fresh data dir, `HELIX_DATA_DIR` exported, alone):
242 suites (the cut's 241 plus `e2e_projection_validation`), 19,320 assertions passed, 1 failed, 78 minutes.
- The one failure is `e2e_governance_posture` (134/1), check (a): "no enforcement probe was even run (… stub untouched)". Its stub config-service received one `/api/auth/revocations` request, the revocation-list refresh of the suite's own private gateway. That is timing inside the suite, on code this lane does not touch: the gateway, its revocation cache and config's security mode.
- Rerun alone on the same stack three times, it passed 135/0 each time. It passed in run 1 too.
- Every other suite is green, `e2e_projection_validation` included (54/0).
- Against the cut's reference (241 suites, 19,267 passed): +1 suite, and +53 assertions, of which this lane's suite accounts for 54. Counts in other suites vary slightly from run to run (for example by the posture suite's failed check).

**Lane suites on the fixed build:**
- `e2e_projection_validation`: 54 passed, 0 failed.
- `frontend/e2e/projection_validation_ui.mjs`: 11 passed, 0 failed.

**Frontend:**
- `npm ci` ok; `npx tsc --noEmit` ok; `npx vite build` ok.
- `ui-contract-lint --strict` on `Projections.tsx`, `ProjectionValidationCard.tsx`, `Masters.tsx` and `api.ts`: 0 violations.
- Every selftest passed: case, work, nomenclature, workbench, lint, screens, session, export, i18n, rtl.
- `browser_smoke.mjs`: 85 passed, 0 failed.
- `contract_fixtures.mjs` ok, then `ui_contract_sweep.mjs`: 2914 assertions, 0 failed.

**Static guards:** `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`, `airgap_check` and
`gen_http_client_inventory --check` all exit 0. `perf_load_suite --selftest` was not run: `config/perf/` is untouched.
The client-name grep (`git diff --name-only 3633ce64 | xargs grep -nE` with both deny patterns) returns no hit.

**Mutation proofs.** Each was reverted afterwards and the suite was green again.

| Mutation | Result | Failing checks |
|---|---|---|
| `variance = projected − actual` (swapped) | 46/4 | the recomputation; +5% / +25%; "variance = actual − projected"; scale 2 rounding |
| the currency check replaced by `if (false)` | 48/2 | NOT_COMPARABLE with null figures; "0 periods evaluated" |
| the in-force check replaced by `if (false)` | 49/1 | "no policy in force: NOT_EVALUATED" |
| the gate line in `MasterController` commented out | 42/8 | every validator 400 |
| the counterparty check replaced by `if (false && …)` | 53/1 | "another counterparty's deal copied from P: NOT_EVALUATED" |

The first four were run on the 50-assertion version of the suite; the counterparty mutation on the 54-assertion one.

**What did not run:** nothing required. `perf_load_suite --selftest` was not needed (above).

## 4.1 After the owner's answers (2026-12-25)

Three changes, on a fresh stack (the earlier one had stopped while the session was idle). The suites were re-run
alone, not the full regression; none of the three changes touches another service.

- **Exact comparison.** risk `ProjectionValidationService` now flags on the exact percentage, and the suite's own recomputation does the same.
  - New check: REVENUE 2026 is exactly +5%. Under a 4.99% tolerance at scale 0 it is shown as 0 but flagged OUTSIDE_TOLERANCE.
  - Mutation proof: comparing the rounded figure again → 54/1 (that check). Restored → 55/0.
- **`e2e_rating_history`.** Its two "time-ordered" checks compared timestamps as text, so `…05Z` sorted after `…05.018Z`. They now compare instants with the suite's own `to_dt`. The failing run's timestamps sort wrong as text and right as instants. 80/0.
- **`e2e_governance_posture` check (a).** "No enforcement probe was run" now means no request on the probe's own path (`/api/security/whoami`). The gateway's revocation-list refresh polls the same stub on its own timer and no longer counts. 135/0.

On the fixed build: `e2e_projection_validation` 55/0, `projection_validation_ui.mjs` 11/0.

## 5. Independent review

A Workflow ran three reviewers that had not written the code: backend, frontend and test honesty. Each was followed by
an adversarial verifier.

| Id | Finding | Verdict | Fix |
|---|---|---|---|
| C-BE-1 | A line class or tolerance key with surrounding spaces passed the validator; `parse` stripped only one side, so a null tolerance threw a 500 | CONFIRMED | The validator refuses surrounding spaces on every line field and tolerance class; `parse` strips both sides; a null tolerance is a NOT_STATED line, never a 500. Two suite cases added. |
| C-BE-2 | No check that the renewal and its copy-from source are the same counterparty: another borrower's projection could be compared | PLAUSIBLE, fixed conservatively | Both deals' `counterpartyRef` are read through credit-inputs: a mismatch is NOT_EVALUATED "not a renewal of this counterparty"; a missing counterparty on either side is NOT_EVALUATED; a prior deal origination does not hold is NOT_STATED. Suite case and mutation proof added. |
| C-BE-3 | A SIMULATED prior spread could date the base year | REFUTED | Spread confirm refuses SIMULATED cells (409), and the read needs a confirmed prior spread. |
| FE-1 | The card sat inside BaseTab after its early returns, so it was hidden when this deal's own projection read failed or had no actuals | CONFIRMED | Rendered in ProjectionBody on the Base tab, outside BaseTab's gates. |
| T1 | A failed restore of the policy in `finally` only printed WARN, so the exit stayed 0 | CONFIRMED | It is now a counted FAIL. |
| T2 | The safety snapshot compared 404 with 404 (decisions) and [] with [] (assessments); the capital POST was unchecked | CONFIRMED | Capital is `must()`; "rating, capital and pricing exist" is asserted; the two empty reads are stated as such in the suite and here (N has no assessment run and no credit decision). |
| T3 | The docstring said the audit check covers config, but the code sampled decision | CONFIRMED (nit) | The check now covers risk, origination and decision for every fixture deal, plus config for the policy subject, and the docstring says so. |
| T4 | — | REFUTED | — |
| T5 | The service-wide `/audit/actors` comparison could flake on a background SYSTEM sweep | PLAUSIBLE | Replaced by per-subject event-id lists (a sweep on other subjects cannot change them; a new event is the newest, so it cannot hide outside the latest-1000 window), with a non-empty guard. |

The fixes were re-verified by the suites, the browser suite, the lint, tsc, the selftests and a new mutation proof
(§4).

## 6. Decisions taken

Where the brief left a choice open, I took the most conservative option. Each is also listed in §8 where the owner
might decide otherwise.

1. **Record key `DEFAULT` only.** The read resolves `PROJECTION_VALIDATION_POLICY/DEFAULT` for the deal's jurisdiction (a jurisdiction override, else global), and the validator refuses any other key. A blank jurisdiction is NOT_EVALUATED, because the unscoped read can fall back across jurisdictions.
2. **`variancePct` is a fraction,** as is `tolerancePct`: `0.05` means 5%, the same unit as the policy's tolerances. It is computed at full precision (DECIMAL128) and then rounded HALF_UP to `scale`.
3. **The EXACT `|variancePct|` is compared with the tolerance** (owner decision, 2026-12-25; first built as the rounded figure). The figure shown is rounded to `scale`, the flag is not. For example, an exact +5% shown as 0 at scale 0 is OUTSIDE a 4.99% tolerance; 0.10004 shown as 0.1000 at scale 4 is outside a 0.10 tolerance.
4. **`projected` and `actual` are quoted unrounded,** exactly as their sources hold them; only `variance` and `variancePct` are rounded.
5. **The dating rule (§1).** NOT_STATED unless the prior base period is provably the projection's base: confirmed, confirmed no later than the projection, 12 months, a dated `periodEnd`, a currency.
6. **Currency.** A period with no stated currency, or one that differs from the prior base period's, is NOT_COMPARABLE with every figure null. Nothing is converted.
7. **Same counterparty only (C-BE-2).** A copy-from source is a renewal's prior deal only when both deals name the same `counterpartyRef`. Origination lets a structure be copied from any deal, and pairing one borrower's projection with another's actuals would be a guess.
8. **A basis other than SOLO is NOT_STATED.** A group or consolidated projection is not compared with a solo spread.
9. **The api client is a standalone export** `riskProjectionValidation(ref)`, not `risk.projectionValidation`. The `risk` object is defined at another anchor of `api.ts` (`:1047`), and extending it would edit outside this lane's anchor. Lane b consumes the backend read, not this client.
10. **The card shows the policy as text** (`PROJECTION_VALIDATION_POLICY DEFAULT vN`), not a link into Master Data, because a reader without Master Data access (for example the analyst) could not use one.
11. **Nothing in `config/base-posture/in-force.d/`** (§3).

Changed outputs that are not byte-identical: none outside the new endpoint, the new master type, the new card and
the new catalogue entry. The seed adds one ACTIVE master record whose payload says `active: false`, so no existing
read changes.

## 7. What was cut, and what must follow

Nothing was cut; both tiers are built and verified.

Follow-ups:
- Lane b consumes the fixed contract unchanged.
- A bank brings a policy into force with a maker-checker version whose payload says `active: true`. Until then every read is NOT_EVALUATED, naming the master.

## 8. Open questions for the owner

Each would change an answer:
Answered by the owner on 2026-12-25:
- **Same-counterparty rule: no.** A prior deal of another member of the same group does not count. Only the same counterparty is compared; anything else stays NOT_EVALUATED (§6.7, unchanged).
- **Rounded vs exact comparison: exact.** The flag compares the exact percentage (§6.3, changed; suite check and mutation proof in §4.1).
- **The two intermittent suites: fix them.** Both are fixed on this branch (§4.1). The integrator carries them into base with this lane.

Still open:
1. **Undatable base year.** Is NOT_STATED right when the prior deal's spread was re-confirmed after its projection (its base may have moved), or should the read date from the version of record at projection time? The latter needs an origination read that does not exist today.
2. **Group / consolidated projections.** Should a non-SOLO projection basis be compared with a consolidated spread? As built it is NOT_STATED.

## 9. Proposed CLAUDE.md text

After the bullet "**The rating OF RECORD is a governed lane, resolved at read time**":

- **Projection validation compares a renewal's prior CONFIRMED projection with its spread of record, never a guess**
  (U1 lane c, risk `ProjectionValidationService`, helix-common `policy/ProjectionValidationPolicy`).
  - **The read.** `GET /risk/api/risk/{ref}/projection-validation` is read-only: no row, no audit event, no model call.
  - **The policy.** `PROJECTION_VALIDATION_POLICY/DEFAULT` (maker-checker; one validator at submit, approval and read) governs the lines (`projectionKey` → `spreadLine` stated explicitly, never inferred from a name), the tolerance per line class (a fraction), `minimumPeriods` and `scale`.
    - It is seeded `illustrative` with payload `active: false`, so every read is NOT_EVALUATED until a bank approves a version in force.
    - No record, an invalid one or one not in force is NOT_EVALUATED; config unreachable is 502.
  - **The prior deal** is origination's `copiedFromReference`, and only for the SAME counterparty. Otherwise the read is NOT_EVALUATED "not a renewal".
  - **The comparison.** Its latest CONFIRMED projection version (SOLO) is compared with this deal's confirmed spread of record (SIMULATED_SPREAD / SPREAD_NOT_CONFIRMED are NOT_STATED).
  - **Dating.** `ProjectionYear.year` is an index from the prior deal's ordinal-0 period, so it is dated only when that period is confirmed no later than the projection, 12 months and dated.
  - **Pairing.** A year pairs with exactly one 12-month period ending in it; none or two is a NOT_STATED line.
  - **Figures.** `variance = actual − projected` and `variancePct = variance / |projected|` (HALF_UP to `scale`); the tolerance flag compares the EXACT percentage, never the rounded figure. A projected 0 is NOT_STATED; another currency is NOT_COMPARABLE with null figures, never converted.
  - **Overall.** EVALUATED once `minimumPeriods` periods have an evaluated line.
  - **Consumers.** Nothing reads it into a rating, price, capital figure, assessment, routing or status (`e2e_projection_validation`, `frontend/e2e/projection_validation_ui.mjs`).

## Integration fixes (round 2)

Two low findings from the integration review, both on the card and its browser suite. No backend change, no new
migration, nothing the read returns has moved.

- **The card's units (F3).** The card's sub-text said "Variance and tolerance are fractions of the projected figure".
  The column headed "Variance (actual − projected)" is an amount in the read's currency (`variance = actual −
  projected`); only `variancePct` and `tolerancePct` are fractions. The sub now reads: "Projected, Actual and Variance
  are amounts in the currency shown; Variance ÷ |projected| and Tolerance are fractions of the projected figure (0.10 =
  ten per cent); nothing is converted between currencies." (`frontend/src/pages/ProjectionValidationCard.tsx`). No
  catalogue or pinned label held the old sentence.
- **Three browser checks that could not fail (F5)** in `frontend/e2e/projection_validation_ui.mjs`, which now has 17
  checks (it had 11):
  - **Writes.** The "writes nothing" check recorded only requests to `/projection-validation`, a GET-only path. It now
    records every request from the browser context during the reload and requires that no non-GET request is sent.
    Sign-in, session (`/auth/login|token|logout|step-up`) and preference (`/config/api/preferences/me`) calls are
    named in the check text and excepted. A separate check still requires that the card read the validation with a
    GET.
  - **The reason.** The not-in-force reason was met by the Policy row, which always prints the master's name. The
    check now reads the read's reason from the API (NOT_EVALUATED, naming `PROJECTION_VALIDATION_POLICY`). It requires
    the card's notice body (`.notice .notice-body`) to equal that reason.
  - **The basis.** The basis was met by the "Spread of record" label alone. The KeyValue rows are now read by label,
    and each value must carry the read's own data:
    - Policy: `DEFAULT v<n>`.
    - Prior projection: P's reference and `version <versionNo>`.
    - Spread of record: N's reference and `version <spreadVersionNo>`.
    - Currency: the read's currency.

    A value that reads Not stated fails.
  - **The sub.** A new check requires the reworded sub, and refuses the old sentence.
- Run: `node --check` on the suite, `npx tsc --noEmit -p .`, `node scripts/ui-contract-lint.mjs --strict
  src/pages/ProjectionValidationCard.tsx` (0 violations), and `npm run i18n:selftest` (402 passed). The browser suite
  needs the stack and was not run here. The integrator runs it.
