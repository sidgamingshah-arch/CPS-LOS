# U3 lane b: unit-scoped reads

Branch `claude/ubi-u3-b-unit-reads`, cut from `0e5bdbc1c06049d3b3d9c59c5b2ce07e77fe12e0` (`product/base`). A third
read scope, **OWN_UNIT**, sits beside BANKWIDE and OWN_BOOK on four surfaces: the governed report datasets, the
decision memory, a deal list and a read-only opportunity book. A holder reads the deals booked in their ACTOR_ROLE
`orgUnit` or below it. Every own-unit action ships with **no role**, so as shipped every read is byte-identical. The
operator's reference is `docs/UNIT-SCOPED-READS.md`.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. The shared rule | helix-common `org/UnitScope` (new) | `resolveReader(directory, actor, action, snapshot)`: a person only (403 `UNIT_SCOPE_PERSON_ONLY`, a null kind 503 `UNIT_SCOPE_DIRECTORY_UNREADABLE`); the unit is ACTOR_ROLE `orgUnit`, disambiguated through `recordKeysNaming` (no unit 403 `UNIT_NOT_STATED`, a directory null 503); the org snapshot is read only once a unit is stated (a `Supplier`); absent / inactive unit 403 `UNIT_NOT_ACTIVE`; then step-up. `admitsBranch(code)` places a branch through `OrgPlacement` and admits it when its chain holds the reader's unit (memoised per instance, per request). `fallsBack`, `fallbackNote`, `unavailable` (502 `UNIT_SCOPE_UNAVAILABLE`). |
| 2. Four actions | helix-common `rbac/ProtectedAction` (after `ORG_BRANCH_REASSIGN`) | `REPORT_DATASET_OWN_UNIT`, `DECISION_MEMORY_OWN_UNIT`, `DEAL_LIST_OWN_UNIT`, `OPPORTUNITY_OWN_UNIT`, each `Set.of()`. The seeder writes four ACTION_ROLE records with `roles: []`. Declared in `config/base-posture/in-force.d/u3-b.json`. |
| 3. Report datasets | portfolio `reports/ReportScope`, `ReportScopeResolver`, `ScopeRule`, `ReportEngine`, `api/ReportsController` | OWN_UNIT between BANKWIDE and OWN_BOOK. Strict reads (org snapshot, origination list for `branchCode`, counterparty list for `homeBranchCode`; any failure 502). `ScopeRule` (D6): a row carrying a deal reference is judged by its deal only; a row with none (blank or the datasets' `(unknown)` placeholder) by its counterparty's home branch; then the own book and the actor fields. `/rows` and `/run` carry the fallback note as a warning; `scopeUnit` on `/rows` and in the OWN_UNIT `REPORT_EXECUTED` detail only. The 403 for no scope names all three actions. |
| 4. Decision memory | decision `DecisionMemoryScope` | OWN_UNIT in `resolve`: strict reads through `IntelReadClient` and `ObjectProvider<OrgUnits>`; `admits` judges an entry with an application by its deal, a closure by the home branch, then the book and the reader's acts; `holdsCounterparty` = book ∪ unit-homed ∪ counterparties of in-unit deals; `view()` adds `unit`, `unitDeals`, `bookCounterparties`; the OWN_BOOK view adds `unitNote` on a fallback. `resolveForBankWideRead` (review fix) serves the auto-decision impact preview without the unit reads. |
| 5. Scope statements | frontend `ReportBuilder.tsx:324`, `DecisionMemory.tsx` `ScopeNotice` | "your unit (the deals booked in it and below it)"; "Scope · your unit" with the server's statement and `unitNote`. |
| 6. Suite | `scripts/e2e_unit_scoped_reads.py`, registered after `e2e_org_rollups` | Sections 0, A–H (§4). |
| 7. Docs | `docs/UNIT-SCOPED-READS.md` (new); `docs/INTEGRATIONS.md` one sentence after "`scope: OWN_BOOK`)." | Scopes and precedence, row rules, the four actions and how to grant one, union and fallback, every refusal, what a unit scope is not. The Power BI reader never reads a unit scope. |
| 8. Deal list (Tier 2) | origination `api/ApplicationUnitListController` (new) `GET /api/applications/in-unit`; frontend `api.ts` `inUnit`, `Deals.tsx` "My unit's deals" | The full list's rows, in its order, narrowed by `branchCode`; `{scope, count, applications}`. No audit, no lock. The Deals page's opt-in view; the default view is unchanged. |
| 9. Unit book (Tier 2) | decision `OpportunityUnitBookService` / `OpportunityUnitBookController` (new) `GET /api/opportunities/unit-book`; frontend `api.ts` `unitBook`, `pages/OpportunityUnitBook.tsx` (new), `Opportunities.tsx` tab "Unit book" | The unit's ACTIVE obligors by home branch, scored by `OpportunityService.score` under the governed policy, each with its RM of record and latest action; read only, `advisory: true`, `contactsAnyone: false`. Above `helix.opportunities.unit-book.max-obligors` (200) it is 409 `UNIT_BOOK_TOO_LARGE`, never truncated. |
| 10. USERS_SLA by unit (Tier 3) | — | Cut (§7). |

## 2. Commits

- `9d66733` U3 lane b: own-unit read scope on report datasets and the decision memory
- `cce4938` U3 lane b: the in-unit deal list and the read-only unit book
- `5518729` U3 lane b: the unit deal list and unit book screens; a blank deal reference names no deal
- `83f54f7` U3 lane b: e2e_unit_scoped_reads, registered after the org rollups suite
- `505f132` U3 lane b: docs/UNIT-SCOPED-READS.md; the Power BI read never takes a unit scope
- `bc0f3ac` U3 lane b: review fixes (§5)
- `5dd66b1` the round-1 handoff and regression report

Round 2 (integration review, §10):

- `42dff5c` Merge `origin/product/base` (`747b98c0`) into U3 lane b
- `8ba8f6f` the unit book never shows a previous reader's book under a refusal (u3b-memory-book-3)
- `76e6bf6` docs say what the code does (u3b-tests-docs-12, u3b-memory-book-1, u3b-scope-2)
- `f6f38d2` the unit book's scope sentence states its own rule (u3b-memory-book-4)
- `17165f5` `e2e_unit_scoped_reads` proves what the review found unproven (u3b-scope-1/-3/-4/-5, u3b-tests-docs-2/-3/-5/-6/-8/-9/-10, u3b-memory-book-4/-5)
- `392a86e` the suite's registration says what it now proves (u3b-tests-docs-3, u3b-scope-4)
- the round-2 handoff and regression report (the last commit)

No other lane's branch was merged; `product/base` (the integration line) was, on the integrator's instruction.

## 3. Migrations

None (Decision D1). Unused and therefore lost: portfolio `V1.470`–`V1.479`, decision `V99.8.470`–`V99.8.479`,
origination `V106.470`–`V106.479`, on both lines. Config seeder `@Order(45)` is unused: the lane has no seeder; the
four ACTION_ROLE records come from the existing MasterSeeder loop over `ProtectedAction`.

## 4. Verification

*Round 1 below; round 2's counts, merge and mutation table on the final suite and product are in §10, and supersede these.*

**Lane suite.** `e2e_unit_scoped_reads` 170 passed, 0 failed on the final build (inside the regression, 79 s).

**Full regression** (final build `bc0f3ac`, fresh store, `HELIX_DATA_DIR` exported): 259 suites (the cut registers 258;
this lane adds one), 5,696 s. 256 suites green at the first pass; three failed, all on the built-in modules answering
500 (`e2e_finextract_adoption` 51/1, `e2e_aicam_memo` 30/1 hard error, `e2e_memo_studio` 10/1 hard error). Cause: the
modules were left running from an earlier start whose data folder had been cleared, and the fresh store had no
`aicam/` or `finextract/` folder; their logs read "unable to open database file" / "attempt to write a readonly
database". The lane touches no module. After stopping everything and starting a clean stack, the three ran alone:
52/0, 97/0, 115/0. Total with those reruns: **259 suites, 20,958 passed, 0 failed.** Against the brief's
reference (256 suites, 20,639): this lane adds one suite and 170 assertions; the other 149 assertions and two suites
are on the cut's own list (it registers 258), not reconciled further here. `e2e_channel_intake_safeguards` passed first time (83/0).

**Base posture** `e2e_base_posture --live`: 31 passed, 0 failed (four ACTION_ROLE entries declared in `u3-b.json`).
`e2e_postgres_profile` not run (no new table, migration, lock or uniqueness; parity check passes).

**Deliberate-break proofs** (each a source mutation, rebuilt clean, suite run, source restored; nothing mutated committed):

| Round | Mutations | Result |
|---|---|---|
| 1 | M1 `ScopeRule` judges every row by its counterparty (`if (true)`); memory `admits` falls through from the deal to the counterparty | 134 / 20 failed: exact-row checks on PIPELINE, PIPELINE_BY_ORG, COLLATERAL_VALIDITY, the B4 exclusion, `REPORT_EXECUTED` `scannedRows`, memory search keys, entries 404, precedents, analytics, ask, live scope |
| 2 | `admitsBranch` admits only the unit itself (descendants dropped); M8 `fallsBack` never falls back | 116 / 38 failed (descendant branches missing; `unit.none` 403 instead of OWN_BOOK) |
| 4 | M7 person-only check off; M2 `strictList` returns empty; M9 the resolver falls back without own-book; M11 the unit book truncates; M12 `DEAL_LIST_OWN_UNIT` ships `Set.of("RM")` | 146 / 8 failed: the "seeded with no role" check, `unit.only` UNIT_NOT_STATED (got 200 OWN_BOOK), four `unit.svc` PERSON_ONLY checks (got 200), "origination read dead … 502" (got 200), "unit book over cap … 409" (got 200) |

Not run: M3 (review-only per the brief), M4 (UNIT_NOT_ACTIVE: unreachable through the API, review finding 11), M5, M6,
M10. Round 3 of the plan was folded into round 4 after the owner paused the session mid-round; the source was
restored before the pause.

**Frontend.** `tsc` 0, `vite build` 0; selftests case, work, nomenclature, workbench, lint, screens, session, export,
i18n, rtl all 0; `ui-contract-lint --strict` 0 violations on Deals, Opportunities, OpportunityUnitBook, ReportBuilder,
DecisionMemory (Deals re-checked after the review fix). Browser, on a clean stack seeded by `e2e/contract_fixtures.mjs`:
`browser_smoke` 0 (0 non-benign console errors), `ui_contract_sweep` 0 (`failuresById` empty), `ui_chains` exit 0 with 83 pass, 16 fail, 34 skip. Every miss is on a screen this lane does not touch (Portfolio Dashboard, Book MIS, Exposures, Customer-360, Decision Cockpit, CAD, My Workspace findings), and each says the data is not there ("no IRAC staging row", "no exposure row", no EWS / CAD / rating-review subject). The stack held only the contract fixtures: no booked exposure, signal or CAD case. Not run on the cut for comparison, so "not caused by this lane" rests on the screens named, not on a side-by-side run. No miss names Deals, Opportunities, Report Builder or Decision Memory.
`rtl_ltr_parity` not run (exit 2 by design without a capture).

**Static guards**, all pass: `check_migration_parity`, `check_http_client_timeouts`, `gen_http_client_inventory --check`,
`check_pinned_supply_chain`, `check_masters_catalogue`, `airgap_check`, `check_client_content`; the commit-message deny
grep has zero hits.

**The merge of `product/base`** (round 2). `origin/product/base` at `747b98c0` was merged at `42dff5c` (the
integrator's round-2 instruction: product/base is the integration line, not another lane's branch). It brings U2 lane d
(`e2e_in_rbi_pack`, `e2e_pan_ckyc_domains`), U3 lane d (`e2e_aa_consent`, `ProtectedAction.AA_CONSENT_MANAGE`,
counterparty V109.490 / V109.491, origination V106.490) and U3 lane e (`e2e_india_adapters_1`, counterparty V109.500).
No conflict: `ProtectedAction.java`, `scripts/run_regression.py`, `frontend/src/api.ts` and `docs/INTEGRATIONS.md`
auto-merged. The merged tree registers 263 suites; `e2e_unit_scoped_reads` still follows `e2e_org_rollups`, and
`e2e_lifecycle_rekyc` is still last. The final regression ran on the merged tree (§10).

## 5. Independent review

A Workflow ran three reviewers that did not write the code (backend, frontend, test honesty), each followed by an
adversarial verifier told to refute every finding. All 12 findings were CONFIRMED. Fixed in `bc0f3ac` unless stated.

| # | Lens | Finding | Fix |
|---|---|---|---|
| 1 | backend | `AutoDecisionPreviewService.preview` called `DecisionMemoryScope.resolve`, which for an own-unit holder ran the strict unit reads before the preview refused every non-bank-wide reader: an outage made its 403 a 502, and its text said "own book". | New `DecisionMemoryScope.resolveForBankWideRead`: never resolves a unit; an own-unit holder with own-book reads OWN_BOOK (the preview's 403 as before), one without is refused 403 naming `decision-memory-bankwide`. Suite E asserts the 403 with origination down. |
| 2 | frontend | Deals: under a refused unit read the table showed "No deals on the pipeline yet". | The table is not rendered under the refusal; the RefusalNotice is the answer. |
| 3 | frontend | Deals: the table showed the empty copy while the unit read was in flight. | `loading` follows the unit read in the unit view. |
| 4 | frontend | Deals: an empty unit showed the whole pipeline's empty copy. | A unit empty state: "No deals booked in your unit". |
| 5 | frontend | Deals: a failure of the full list hid a successful unit read. | The global error and ErrorState apply only outside the unit view. |
| 6 | test honesty | Datasets write an absent deal as `(unknown)`; `ScopeRule` (and the suite's mirror) read it as a deal, so a counterparty-level row would never be judged by its home branch. | `ScopeRule` treats `ThemeMDatasets.UNSPECIFIED` as no value; the suite's `present()` too. No shipped compliance event has subject Counterparty, so no report row exercises this path today (§7). |
| 7 | test honesty | E never read a reader holding own-unit AND own-book, so "an outage never falls back" was untested. | E reads `unit.r1rm` on the private portfolio and decision services: 502. |
| 8 | test honesty | The memory's union with the own book, and rows naming the reader, were never tested. | `unit.r1rm`'s B4 deal is now decided: its memory is `{B1 decision, B1-homed closure, own B4 decision}`; a task on the B4 deal assigned to `unit.z1` must be in its TASKS_SLA / TASKS_BY_ORG rows. |
| 9 | test honesty | related / precedents / ask were subset checks that pass on an empty answer. | Each reads the bank-wide answer. Corrected in round 2 (u3b-tests-docs-8): **precedents** — the unit answer must be non-empty where the bank-wide one holds an in-unit precedent, and holds only in-unit ones (now `⊆ {d1, d3, d5}`); **ask** — a NOTE only when the bank-wide answer cites an out-of-unit entry (`OUT` now includes the closure ec4), else 200, non-empty when the bank-wide answer cites an in-unit entry, and never citing `OUT`; **related** — when the bank-wide answer holds an in-unit entry, the unit answer must hold one and no `OUT` entry, else a NOTE. The round-1 text claimed all three had the non-empty check; only precedents did. |
| 10 | test honesty | The REPORT_EXECUTED checks read the oldest event of the window, not the suite's. | They read the newest. |
| 11 | test honesty | UNIT_NOT_ACTIVE and its fallback were never exercised. | Not fixable through the API: U1f refuses to retire a unit an ACTIVE ACTOR_ROLE names, and ACTOR_ROLE refuses an inactive unit, so the state needs a direct store edit. Review-only (as M4 below). |
| 12 | test honesty | USERS_SLA was not checked. | Added: `unit.z1` reads exactly its own row, after a non-vacuity check. |

**NOTE lines of the final suite run** (round 2, u3b-tests-docs-3; copied from the run):

- `MER`, `COMPLIANCE_RULE_EVENTS` and `AUTO_DECISIONS`: NOT EXERCISED ("fixture refs present: []") — the fixture
  produces no MER item, no compliance rule event and no automated decision on its deals, so these datasets are
  checked only for the shipped posture and the scope kind, never for exact unit rows.
- related: NOT EXERCISED for narrowing — the fixture counterparties share no group, promoter, guarantor or collateral
  key, so the bank-wide related answer holds no fixture entry (§7).
- precedents and ask: exercised (no NOTE printed).

The other seven scoped datasets (PIPELINE, PIPELINE_BY_ORG, DECISIONS, DECISIONS_BY_ORG, TASKS_SLA, TASKS_BY_ORG,
COLLATERAL_VALIDITY) are exercised on `/rows` and `/run` with its `REPORT_EXECUTED`; USERS_SLA is checked
apart (the reader's own row).

Co-edited hunks (anchor text quoted):

- `helix-common/.../rbac/ProtectedAction.java`: after `ORG_BRANCH_REASSIGN("org-branch-reassign", …)` (its `;` became `,`), four constants.
- `frontend/src/api.ts`: after `book:` in `opportunities` (`unitBook`), after `list:` in `origination` (`inUnit`).
- `frontend/src/pages/Deals.tsx`: the import line after `} from "../ui";`; after `channelFilter`'s derivation (`unitView`, `unit`, `listed`); `byCp` reads `listed`; the button after `{canCreate && quick}`; the notice after the channel `Notice`; the table's `loading` / `error` / `empty` (review fix).
- `frontend/src/pages/Opportunities.tsx`: the import after `} from "../ui";`, the tab `{ key: "unit", label: "Unit book" }`, the render line after the LeadsTab line.
- `scripts/run_regression.py`: one entry directly after `("e2e_org_rollups", …)`.
- `docs/INTEGRATIONS.md`: one sentence after "`scope: OWN_BOOK`)."
- `decision-service/.../AutoDecisionPreviewService.java:181` (review fix): `scopes.resolve(actor)` → `scopes.resolveForBankWideRead(actor)`. Not a named anchor of any lane brief.

## 6. Decisions taken

D1–D11 of the lane brief stand as written. Beyond them:

- **The snapshot is a `Supplier`.** `UnitScope.resolveReader` takes `Supplier<OrgUnits.Snapshot>`, so a reader with no unit or a non-person never causes an org read (and an org outage never turns their 403 into a 502).
- **`unitNote` is its own field.** On the decision memory's OWN_BOOK scope it is not appended to `statement`, so the screen shows it once.
- **A placeholder deal reference names no deal** (review finding 6): `(unknown)` is read as absent by the OWN_UNIT rule. BANKWIDE and OWN_BOOK paths are unchanged.
- **The bank-wide impact preview never resolves a unit** (review finding 1). Its 403 for an own-unit-only reader names `decision-memory-bankwide` with a new sentence; every other answer of the preview is unchanged.
- **Changed outputs** (D9): the 403 sentence for a reader holding no scope names the own-unit action beside the two existing ones (reports and decision memory; status unchanged); four new ACTION_ROLE records (`roles: []`); with a grant only, the `OWN_UNIT` level, `scopeUnit`, `unitNote` / the warning, and the two new endpoints. Nothing else differs as shipped. What suite A compares (reworded in round 2, u3b-scope-4): the WHOLE answer of each shipped read (`/rows` with its warnings, scope, fields and sources; the memory search with its scope view), with `rows` / results filtered to the fixture, the volatile SLA fields scrubbed (`ageHours`, `slaState`, `slaBreached`, `hoursToDue`, `hoursOverdue`) and the shared stack's counts and timings dropped (`rowCount`, `total` / `count` / `returned`, `tookMs`), before the grants and after they are restored; and, directly, that no shipped answer carries `scopeUnit`, an own-unit warning or a `unitNote`. Rows outside the fixture are not compared: the shared stack's other suites add them.
- **The unit book's scope sentence is its own** (round 2, u3b-memory-book-4). The brief prescribes `scope: UnitScope.view()`. The unit book keeps that shape (every key of the view) but replaces `statement` with a home-branch sentence — "Your unit: the ACTIVE obligors whose home branch is in <name> or a unit under it; an obligor with no home branch, or whose home branch is not active, is in no unit's book." — because the view's own sentence ("the deals booked at a branch in …") describes the deal rule, which is not how the book is drawn. The API answer, not only the screen, states the rule.
- **Mutation proofs ran on the live stack, not in worktrees:** each round edited the source, rebuilt clean, ran the suite and restored the source from a saved copy; nothing mutated was ever committed. A round interrupted by the owner was restored before stopping and rerun later with approval.

## 7. What was cut, and what must follow

- **Item 10, Tier 3 (USERS_SLA by unit, `ThemeMDatasets:91`), and suite section I:** cut. USERS_SLA under OWN_UNIT admits only the reader's own row (the documented consequence; suite C checks it). To follow: a per-person rollup within the unit needs a person → unit read (ACTOR_ROLE `orgUnit` of each assignee), a ScopeRule actor-unit field, and an assertion that a unit reader reads the rows of persons in their unit and no other.
- **`UnitScope.admitsUnit`** (Tier 3): not built.
- **The report rule's counterparty-level path** has no shipped producer: no compliance event has subject Counterparty, and every other scoped dataset carries a deal. The rule (and the `(unknown)` fix) is exercised only by the decision memory's closures and the unit book. To follow: when a dataset gains counterparty-only rows, add them to the suite's non-vacuity check.
- **related** is NOT EXERCISED for narrowing (a NOTE): the fixture counterparties share no group, promoter, guarantor or collateral key. To follow: a fixture group spanning B1 and B4.
- The lane seeds nothing of its own; the MasterSeeder loop writes the four `ACTION_ROLE` records.

Round 2 residuals and follow-ups:

- **Two ACTIVE ACTOR_ROLE lines naming different units** (u3b-scope-2, no code change; pre-existing for U1f / U2a). A
  person's default line and a jurisdiction line can both be ACTIVE; `ActorDirectory.orgUnit` keeps whichever the
  directory lists last, and the read is not refused (stated in `docs/UNIT-SCOPED-READS.md` §5). Follow-up for user
  administration: add `ActorDirectory.orgUnits(actor)` (the distinct normalised units across ACTIVE lines); have
  `UnitScope.resolveReader` refuse 403 `UNIT_SCOPE_AMBIGUOUS` when it returns more than one; test on a private
  config-service with a jurisdiction line beside a default line naming a different unit; mutation: take the first
  unit instead of refusing.
- **Two whole-index counts in the decision memory** (u3b-memory-book-1, docs only; pre-existing for OWN_BOOK):
  `status.index.entries` and `precedents.selectionRule[].excludedCount` are counted over the whole index for OWN_BOOK
  and OWN_UNIT alike (stated in `docs/UNIT-SCOPED-READS.md` §1). Follow-up, for both scopes: when the scope is not
  bank-wide, drop `index.entries` (or replace it with `entriesInScope`) and recompute `excludedCount` over the
  candidates `scope.admits` accepts; then align the OWN_BOOK and OWN_UNIT scope statements ("not counted and not
  shown") and CLAUDE.md's F2 bullet ("never counted"). Test: `unit.z1`'s status carries no `index.entries` above
  `entriesInScope`. Mutation: restore `m.put("index", run)` unconditionally.
- **related is still NOT EXERCISED for narrowing** (above), so its mutation T8 cannot fail on the narrowing check
  (§10); it is caught only where the break short-circuits the B4 refusal.
- **MER, COMPLIANCE_RULE_EVENTS, AUTO_DECISIONS NOT EXERCISED** (§5): to follow, a fixture producing an MER item, a
  compliance rule event and an automated decision on a Z1 and a Z2 deal.
- **The stack-free unit-book case** (`frontend/e2e/stackfree_unit_book.mjs`) was not wired into `package.json` in
  round 2; done in round 3 (§11): `npm run e2e:stackfree:unit-book`. Like the other `stackfree_*` cases it is a
  `package.json` script only; nothing under `.github` runs it.
- **M10's second variant** (`ReportScopeResolver`'s unit application set in a static field) was not run; the first
  (the `UnitScope` memo made static) was (§10).

## 8. Open questions for the owner

Q-b1–Q-b5 of the lane brief stand unchanged (confidentiality boundary; which roles hold the actions; counterparty rows by home branch or by booked deals; service readers of a unit; the unit book's cap as a master). None was answered during the lane, and each default is what shipped.

## 9. Proposed text for the integrator

One CLAUDE.md bullet, after the bullet beginning "**Report datasets read owners, within the reader's scope, in one currency**":

> - **A unit scope reads the deals booked in the reader's org unit and below it, live, and is shipped held by no one** (U3 lane b, helix-common `org/UnitScope`, `docs/UNIT-SCOPED-READS.md`). `report-dataset-own-unit`, `decision-memory-own-unit`, `deal-list-own-unit`, `opportunity-own-unit` ship with NO role; a bank grants one through ACTION_ROLE maker-checker. Precedence BANKWIDE > OWN_UNIT > OWN_BOOK; OWN_UNIT also admits the reader's own book when held, and a holder whose ACTOR_ROLE names no ACTIVE `orgUnit` reads OWN_BOOK with a `unitNote` (or 403 `UNIT_NOT_STATED` / `UNIT_NOT_ACTIVE` without own-book). The reader's unit is ACTOR_ROLE `orgUnit` read strictly (a fail-open null 503); a deal row is judged by its APPLICATION's `branchCode` placed through `OrgPlacement` (never the home branch; unplaced = no unit; a dataset's `(unknown)` placeholder names no deal), a counterparty-level row by `homeBranchCode`. A person only (403 `UNIT_SCOPE_PERSON_ONLY`). An org / application / counterparty read failure is 502 `UNIT_SCOPE_UNAVAILABLE`, never zero rows, and never falls back; an entry outside the scope is a 404 and is counted only in the decision memory's two whole-index counts (`status.index.entries`, `precedents.selectionRule[].excludedCount`, as for OWN_BOOK). A read that only a bank-wide reader may make resolves through `DecisionMemoryScope.resolveForBankWideRead` (no unit reads). `GET /origination/api/applications/in-unit` and `GET /decision/api/opportunities/unit-book` (read only, capped 409 `UNIT_BOOK_TOO_LARGE`, never truncated) are additive; the full list, the deal pages and every act are unchanged. No migration, no figure moves (`e2e_unit_scoped_reads`).

Three in-place amendments, if the integrator agrees:

- In "**The decision memory is a derived index, read within the reader's scope**", after "plus what they routed, decided or voted on;" insert "`decision-memory-own-unit` the deals booked in the reader's unit (U3 lane b);".
- In "**The decision memory is a derived index, read within the reader's scope**", replace "An entry outside the scope is a 404 and is never counted." with "An entry outside the scope is a 404, and is counted only in `status.index.entries` and `precedents.selectionRule[].excludedCount` (whole-index counts; a follow-up, U3 lane b §7)." (round 2, u3b-memory-book-1).
- In "**RM next-best-action is deterministic, governed, and contacts no one**", after "Only the RM of record or an `RM_HEAD` reads a book or records TAKEN / DISMISSED" insert "(a holder of `opportunity-own-unit` reads the read-only unit book)".

FEATURE-COVERAGE (lane c owns it this week), proposed rows: "Unit-scoped report datasets — portfolio `ReportScopeResolver` / `ScopeRule` — `e2e_unit_scoped_reads` C"; "Unit-scoped decision memory — decision `DecisionMemoryScope` — D"; "Unit deal list — origination `GET /api/applications/in-unit` — G"; "Read-only unit opportunity book — decision `GET /api/opportunities/unit-book` — H".

No `docs/DEPLOYMENT-HA-DR.md` row (no lock, no sweep, no in-JVM state: D10), no `requireGlobal` line and no `PromptNormaliser.PREFIXES` entry is needed.

## 10. Round 2 — integration review

The integrator reviewed `5dd66b10` (round 2, cut `0e5bdbc1`): each area got an independent review and then an
adversarial verifier. Below is every finding, what was done and the proof. A "mutation" is a deliberate break: make the
product wrong, run the suite, see the named check fail, then restore the source. Nothing mutated was committed.

### 10.1 Findings, changes and proofs

| Finding | Change | Proof |
|---|---|---|
| **u3b-scope-1 + u3b-tests-docs-5** (medium): no reader at the root HO, so D6 (an unplaced deal is in no unit, even the root's) was untested; M5 / M6 / M10 were not run; the table described an earlier suite and product | New probe `unit.ho` (`[READER_ROLE]`, unit HO). In C, PIPELINE, PIPELINE_BY_ORG and DECISIONS as `unit.ho`: every placed fixture deal is present (d1, d3, d4, d5, d6, dnone; the decided ones for DECISIONS), `dn` is absent, and every row with no deal names the reader or a counterparty with a stated home branch. In G, the in-unit list as `unit.ho`: `dn` absent, every placed deal present. In D, `entries/{key}` is 200 for `unit.ho` on every placed fixture entry. The unit book is not read at HO (it can exceed the 200 cap on the shared stack). The whole table was re-run on the final suite and product (§10.2) | M5, M6, M10 and every other row of §10.2 |
| **u3b-memory-book-3**: the unit book showed the previous reader's book under a refusal after an actor switch | `OpportunityUnitBook.tsx`: the card renders only with no error (`!book.error && b`); a `LoadingState` while the first read is in flight | New stack-free browser case `frontend/e2e/stackfree_unit_book.mjs` (harness `stackfree/harness-unitbook.*`, actor switched in the same mount): 7 passed, 0 failed. Mutation (`!book.error &&` removed): 5 passed, 2 failed (the first reader's obligor shown; the card shown) |
| **u3b-memory-book-4**: the unit book's scope sentence described deals booked in the unit, but the list is obligors by home branch | `OpportunityUnitBookService`: a copy of `unit.view()` with a home-branch `statement`, every other key kept (§6) | H: the statement holds "home branch" and not "deals booked". Mutation B4 (statement back to `unit.view()`) fails it |
| **u3b-scope-5** (with u3b-tests-docs-4): the own-unit application and counterparty list reads were strict but never killed | E's second wave (after the first wave stops; never more than four private JVMs): `pf-orig-dead`, `pf-cp-dead`, `dm-cp-dead`, the org read live on each. Asserted: PIPELINE and DECISIONS `/rows` and DECISIONS `/run` 502 `UNIT_SCOPE_UNAVAILABLE` naming origination-service for `unit.z1` and `unit.r1rm`, `credit.officer`'s DECISIONS 200 as the control; PIPELINE `/rows` and `/run` naming counterparty-service on `pf-cp-dead` (control 200); memory 502 naming counterparty-service for `unit.z1` / `unit.r1rm`, `credit.officer` 200, `rm.user` OWN_BOOK 200, the unit book 502 naming counterparty-service | Mutation S5 (the own-unit application read caught to `List.of()`) fails the DECISIONS 200s and PIPELINE's missing prefix; M2 fails the origination-dead 502 |
| **u3b-tests-docs-2**: precedence BANKWIDE > OWN_UNIT > OWN_BOOK never exercised | New probe `unit.wide` (`RM_HEAD` + the reader role, unit Z1): PIPELINE is BANKWIDE with no `scopeUnit` and the same fixture rows as `credit.officer`; the memory is BANK_WIDE with `credit.officer`'s `entriesInScope`. Cleanup sets its roles back to `[READER_ROLE]` and checks it | Mutations T2 (reports) and T2b (memory): own-unit tried before bank-wide; each fails its check |
| **u3b-memory-book-5**: the memory's mirror case (cp homed out, deal booked in) never indexed; the unit book's action fields never asserted | d5 decided (`e5`); `IN = {e1, e3, e5, ec1}`, `OUT = {e4, e6, ec4, enone}`; `entriesInScope` 4, search, `entries/e5` 200, analytics 3, `unit.r1rm` `{e1, e5, ec1, e6}`, precedents re-checked. H: `rm.user` records TAKEN on cp_b1 BEFORE the snapshots; `latestAction` TAKEN by `rm.user`, `actionCount` +1, `excludedFromBook` holds a CLOSED key ≥ 1 | Mutations B5a (admit a deal only when its home is in the unit too) and B5b (`latestAction` null) each fail |
| **u3b-tests-docs-9**: the fallback was proven only for an empty own book | `cp_none` (RM `unit.none`, no home) with `dnone` at B4, decided. C: `unit.none`'s PIPELINE fixture rows are exactly `{dnone}`, each byte-equal (scrubbed) to its bank-wide row. D: its search holds `decision:<dnone>` and none of e1, e3, e4, e5, e6 | Mutation T9 (fallback returns an empty OWN_BOOK) fails it; M8 fails the fallback checks |
| **u3b-scope-3** (with u3b-tests-docs-7): `trail0` never compared; no trail / list check around E or H | `trail0` compared at the end of A; `trail_e` / `list_e` around both E waves; `list_h` beside H's trail check | Mutation S3 (the in-unit list stamps an audit event per application) fails A's and G's checks |
| **u3b-scope-4** (with u3b-tests-docs-11): "byte-identical" overstated | `snapshot_answers` keeps the whole answers (§6's wording); A and A2 assert directly that no shipped answer carries `scopeUnit`, an own-unit warning or a `unitNote` | Mutation S4 (`scopeUnit` always put) fails the shipped and after-grant checks and `unit.wide`'s |
| **u3b-tests-docs-6**: A's 403 checks passed on any 403 naming the action, so M12 slipped through a seeded store | The in-unit list 403 must say "may not list the deals of a unit" and "no role holds it as shipped", and never UNIT_NOT_STATED; the unit book "may not read a unit book" and "no role holds it as shipped" | Mutation M12 (`DEAL_LIST_OWN_UNIT` ships `Set.of("RM")`) over an already-seeded store fails the four sentence checks |
| **u3b-tests-docs-10**: H's act check was refused by the role gate, not the RM-of-record check | Renamed "(holds no opportunity-act)"; new: `unit.r1rm` (RM + own-unit) acting on cp_b1 (RM of record `rm.user`) is 403 "not the RM of record", and cp_b1's `actionCount` is unchanged | Mutation T10 (the owner check passes for anyone) fails it |
| **u3b-tests-docs-3**: only PIPELINE had `/run` and `REPORT_EXECUTED`; NOT EXERCISED datasets not named | For every exercised dataset, `/run` as `unit.z1` is OWN_UNIT and its newest `REPORT_EXECUTED` records `scopeUnit` Z1 and `scannedRows` equal to the mirror rule's count. NOTE lines copied to §5; the registration reworded (`392a86e`) | Mutation D3 (`scopeUnit` "" for DECISIONS) fails DECISIONS' check |
| **u3b-tests-docs-8**: §5 #9 overstated related / ask | related and ask else-branches as the integrator wrote them (parenthesised form); ask's NOTE condition is `cited_w & OUT`, OUT including ec4; §5 #9 corrected | Mutation T8 (related empty for a non-bank-wide scope): the related narrowing check **cannot fail** on this fixture (it prints the NOTE); the break was caught only by "related from the B4-only counterparty is 403", which it short-circuited |
| **u3b-tests-docs-12**: four doc sentences out of line with the code | `INTEGRATIONS.md` (the 403 names all three actions); `UNIT-SCOPED-READS.md`: `POST …/ask`, the RBAC cache window for a unit move, the 503 row's real conditions | Docs only |
| **u3b-memory-book-1**: two whole-index counts the docs said were never made | Docs only (behaviour pre-existing for OWN_BOOK, unchanged): `UNIT-SCOPED-READS.md` §1 names them; §9 corrected; follow-up in §7 | Docs only |
| **u3b-scope-2** (PLAUSIBLE): two ACTIVE ACTOR_ROLE lines naming different units | No code change (the integrator's second branch: the directory's accessors cannot see every line); residual in `UNIT-SCOPED-READS.md` §5; follow-up in §7 | Docs only |

**Refuted by the integrator, no action:** u3b-memory-book-2 (the tab and button shown without the action — the brief
prescribes it; the refusal shows the server's sentence); u3b-tests-docs-1, -4, -7, -11 (duplicates of scope-1, scope-5,
scope-3, scope-4); u3b-tests-docs-13 (the handoff already disclosed the rerun total; the rerun logs are now committed
beside the report); and the `subject` part of u3b-memory-book-1 (D7: a unit scope is not a confidentiality boundary).

### 10.2 Mutation table on the final suite and product

Final suite: **248 checks**. Final product: `392a86e` (merged `product/base` `747b98c0` plus the round-2 fixes),
built clean. Each round applied its breaks together, rebuilt clean (`mvn -DskipTests -Dmaven.compiler.release=21 clean
package`), started the stack on the kept store, ran the suite alone, then restored the source (`git checkout -- .`)
and confirmed the tree clean. Counts are per round, out of 248.

| Round | Result | Break | Line changed | Check(s) that failed |
|---|---|---|---|---|
| 1 | 213 passed, 35 failed | M5 | `UnitScope.admitsBranch`: `if (code == null) return false;` → `return "HO".equals(reader.unit());` | "PIPELINE / PIPELINE_BY_ORG: unit.ho never holds the unplaced deal"; "unit.ho (the root) lists every placed fixture deal and never the unplaced one" |
| 1 | | M7 | the person-only check `if (kind != PrincipalKind.HUMAN)` → `if (false)` | the four `unit.svc` PERSON_ONLY checks (C, D, G, H) |
| 1 | | M8 | `fallsBack` → `if (true) return false;` | `unit.none` `/rows`, `/run`, fallback rows, memory `unitNote`, memory search |
| 1 | | M12 | `DEAL_LIST_OWN_UNIT` ships `Set.of("RM")`, over the seeded store | the four A in-unit 403 sentence checks ("held by RM"; `rm.user` UNIT_NOT_STATED) |
| 1 | | M1 | `ScopeRule` `if (!namesDeal)` → `if (true)` | exact rows on PIPELINE / PIPELINE_BY_ORG / COLLATERAL_VALIDITY, the B4 exclusion, `scannedRows`, `unit.r1rm`; PIPELINE's `REPORT_EXECUTED`; C2's reassignment and Z2 swap |
| 1 | | M6 | `DecisionMemoryService.status`: `admits` removed | `entriesInScope` |
| 1 | | S3 | the in-unit list stamps an audit event per application | "no read in block A wrote an audit event on a deal", and G's |
| 1 | | D3 | `ReportEngine.run`: `scopeUnit` "" for DECISIONS | "DECISIONS: its REPORT_EXECUTED records scopeUnit…" |
| 2 | 230 passed, 18 failed | M2 | `strictList` returns an empty array on ORIGINATION | "decision, origination read dead: unit.z1 is 502" |
| 2 | | M9 | the resolver falls back without own-book (`if (!UnitScope.fallsBack(e)) throw e;`) | `unit.only` UNIT_NOT_STATED (got 200 OWN_BOOK) |
| 2 | | M11 | the unit book truncates (`subList`) | the cap 409 check |
| 2 | | S5 | `ReportScopeResolver.ownUnit`: the application read caught to `List.of()` | `pf-orig-dead` DECISIONS rows / run 200 for `unit.z1` and `unit.r1rm`; PIPELINE 502 without the prefix |
| 2 | | B4 | unit book statement back to `unit.view()` | the scope-sentence check |
| 2 | | T10 | `OpportunityService.counterpartyOwnedBy`: the owner check `if (false)` | `unit.r1rm` act 403; `actionCount` unchanged; "the RM's /book … byte-identical" |
| 2 | | S4 | `ReportsController`: `scopeUnit` always put | the shipped and after-grant no-leak checks (4); `unit.wide` has no `scopeUnit` |
| 3 | 235 passed, 13 failed | T2 | reports: own-unit tried before bank-wide | `unit.wide` PIPELINE BANKWIDE (got OWN_UNIT) |
| 3 | | T2b | the same in `DecisionMemoryScope.resolve` | `unit.wide` memory BANK_WIDE |
| 3 | | T9 | the fallback returns an empty OWN_BOOK | `unit.none` fallback rows (200, []) |
| 3 | | B5a | `admits` needs the deal AND the home in the unit | `entriesInScope` 3, search, `entries/e5` 404, analytics 2, `unit.r1rm`'s set, `unit.ho` entries 404 |
| 3 | | B5b | unit book `latestAction` null | the `latestAction` check |
| 3 | | T8 | `DecisionMemoryService.related` empty for a non-bank-wide scope | only "related from the B4-only counterparty is 403" (the break short-circuited the refusal). The narrowing check prints NOT EXERCISED and **cannot fail** on this fixture (§7) |
| 4 | 231 passed, 17 failed | M10 (variant 1) | `UnitScope`'s memo made `private static final` (shared across requests) | "unit.z1's orgUnit moved to Z2 swaps its rows"; `unit.r1rm` rows on 7 datasets; `unit.ho` presence (PIPELINE / PIPELINE_BY_ORG / DECISIONS / entries / list); `unit.r1rm` memory |

Not run, with the reason: **M3** (review-only, as the brief allows); **M4** (UNIT_NOT_ACTIVE: unreachable through the
API — U1f refuses to retire a unit an ACTIVE ACTOR_ROLE names, and ACTOR_ROLE refuses an inactive unit, so the state
needs a direct store edit); **M10 variant 2** (`ReportScopeResolver`'s unit application set static; variant 1 was run
and caught, §7); round 1's "descendants dropped" break was not re-run on the final suite (it failed 38 checks on the
round-1 suite; the `unit.ho` presence checks would add to them, but that is not proven here). After round 4 the clean build was re-checked (`javap`: the memo is an instance field).

### 10.3 Counts

- **`e2e_unit_scoped_reads` alone** on the final build: **248 passed, 0 failed** (round 1: 170). NOTE lines: §5.
- **Full regression** (`regression-reports/20261225T172800.{md,json}`): **263 suites, 21,686 passed, 0 failed**, overall
  PASS, 5,374 s, every suite green at the first pass (no rerun needed; `e2e_channel_intake_safeguards` 83/0,
  `e2e_unit_scoped_reads` 248/0, the module suites green). Run on the merged tree `392a86e` built clean, from a clean
  stack: `stop-all.sh` and the three modules stopped, a fresh `HELIX_DATA_DIR` (the modules' `aicam/`, `finextract/`,
  `autoscoring/` folders created by the boot), `HELIX_DATA_DIR` exported. The report's header names `dfcb651f`
  because it reads the SHA when it is written; `dfcb651` is `392a86e` plus the handoff draft only (docs). Against the
  product/base reference `20261225T150144` (262 suites, 21,436): this lane adds one suite (248 checks); the other
  2 more are `e2e_auto_decision_approve` (253 there, 255 here), a suite this lane does not touch; every other suite's
  count is equal.
- **Base posture** `e2e_base_posture --live` on the regression's fresh store: 31 passed, 0 failed.
- **Frontend:** `tsc` 0, `vite build` 0; selftests case, work, nomenclature, workbench, lint, screens, session, export,
  i18n, rtl all 0; `ui-contract-lint --strict` 0 violations on Deals, Opportunities, OpportunityUnitBook, ReportBuilder,
  DecisionMemory; the stack-free unit-book case 8 passed, 0 failed (after N1, §10.4); on a clean stack after the regression (fresh
  store, seeded by `e2e/contract_fixtures.mjs`), with N1 and N2 in place: `browser_smoke` exit 0 (86 passed, 0 failed,
  0 page errors, 0 non-benign console errors), `ui_contract_sweep` exit 0 (`failed` 0, `failuresById` empty), and
  `e2e_unit_scoped_reads` alone again 248 passed, 0 failed.
- **Static guards:** `check_client_content` and the commit-message deny grep before every push (zero hits).

Nothing in round 2 needs an approval nobody was there to give. No migration, lock, sweep or in-JVM state was added.

### 10.4 The verifier's two optional items

After the regression report was committed, the integrator's verifier found everything else in round 2 fixed and
offered two small items. Neither touches Java, so the regression's build is unchanged. N1's screen fix and its check
were done in round 2; N1's `package.json` half (the script that runs the check) was left to the integrator in round 2
(§7) and is done in round 3 (§11, item 1). N2 was done in round 2.

- **N1: the unit book stays hidden while a re-read is in flight.** `useAsync` keeps the last answer while the next
  read is pending, so after an actor switch the previous reader's book showed until the new answer arrived. The card
  now renders only when `!book.error && !book.loading`, and the loading line shows on every read. Proof: the
  stack-free case holds the second actor's answer back and checks that neither the first obligor nor the card is on
  the page meanwhile (8 passed, 0 failed). Mutation: the old condition back (`!book.error && b`) fails that one check
  (7 passed, 1 failed); restored.
- **N2: the A / A2 memory snapshot drops the search's own counts.** It used to drop `total` / `count` / `returned` /
  `tookMs`, which the search answer does not carry; it now drops `matched` and `shown`, the search's whole-scope
  counts, which other suites on the shared stack can move. This loosens a check that could fail for a reason outside
  the lane, so there is no mutation that should make it fail; the results compared are unchanged. Suite alone after
  it: 248 passed, 0 failed.

## 11. Round 3 — three small items

The integrator verified round 2 READY_WITH_FOLLOWUPS at `3a2b347c` and accepted the report `20261225T172800`
(263 suites, 21,686 passed, 0 failed). Three small items, none touching Java or a `run_regression` suite, so the full
regression was not re-run.

1. **The unit book's stack-free case is a script.** `frontend/package.json`: `"e2e:stackfree:unit-book": "node
   e2e/stackfree_unit_book.mjs"`, beside the other `e2e:stackfree:*` scripts. `npm run e2e:stackfree:unit-book`:
   8 passed, 0 failed.
2. **"My unit's deals" no longer lists a previous reader's unit while the next read is in flight.** The same leak as
   N1, on the Deals screen's opt-in unit view (present since round 1): `useAsync` keeps `unit.data` across an actor
   change and `DataTable` shows its skeleton only when the rows are empty, so the previous reader's deals and the
   "Showing the N deals booked in your unit" notice (with the previous scope statement) stayed on screen.
   `frontend/src/pages/Deals.tsx`: the unit view lists no rows while `unit.loading` (the table shows its skeleton), and
   the notice shows only when `unit.data && !unit.loading`. New stack-free case `frontend/e2e/stackfree_unit_deals.mjs`
   (harness `e2e/stackfree/harness-unitdeals.*`, the real Deals screen with filter `unit:mine`, actor changed in
   place), script `e2e:stackfree:unit-deals`: the first actor's deal and notice show; the second actor's answer is
   held back; meanwhile neither the first actor's deal nor the notice is on the page; released, the second actor's
   empty unit shows. 6 passed, 0 failed.
   **Mutation:** the old conditions back (`unit.data?.applications ?? []` and `unit.data ? (`): 4 passed, 2 failed —
   "while it is in flight, the first actor's deal is not on the page" and "…nor the notice"; restored, 6 passed.
3. **§10.4** now says N1's `package.json` half was left in round 2 and done here.

**Checks:** `tsc` 0; `vite build` 0; `ui-contract-lint --strict` 0 violations on `Deals.tsx`, `OpportunityUnitBook.tsx`
and `harness-unitdeals.tsx`; the lint selftest 194 passed, 0 failed; both stack-free cases green through their `npm
run` scripts (8/0 and 6/0).
