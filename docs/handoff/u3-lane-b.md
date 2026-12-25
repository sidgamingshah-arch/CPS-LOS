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
- this handoff (the last commit)

No integrator fix commit was named, and none was merged. No other lane was merged.

## 3. Migrations

None (Decision D1). Unused and therefore lost: portfolio `V1.470`–`V1.479`, decision `V99.8.470`–`V99.8.479`,
origination `V106.470`–`V106.479`, on both lines. Config seeder `@Order(45)` is unused: the lane has no seeder; the
four ACTION_ROLE records come from the existing MasterSeeder loop over `ProtectedAction`.

## 4. Verification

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

**Not done, from the integrator's later note.** A scheduled note (2026-12-25 14:38 UTC) said `product/base` moved to
`d94c71d7` and asked lanes that had not merged it to merge it. This lane's instructions say never to merge other
lanes, and the final regression had already run on the cut, so nothing was merged: the branch is on
`0e5bdbc1` plus this lane's commits only. Its only co-edit near U3 lane d is `scripts/run_regression.py` (one line
after `e2e_org_rollups`).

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
| 9 | test honesty | related / precedents / ask were subset checks that pass on an empty answer. | Each now reads the bank-wide answer; where it holds an out-of-unit fixture entry the unit answer must be non-empty and drop it, otherwise a NOTE says it was not exercised. |
| 10 | test honesty | The REPORT_EXECUTED checks read the oldest event of the window, not the suite's. | They read the newest. |
| 11 | test honesty | UNIT_NOT_ACTIVE and its fallback were never exercised. | Not fixable through the API: U1f refuses to retire a unit an ACTIVE ACTOR_ROLE names, and ACTOR_ROLE refuses an inactive unit, so the state needs a direct store edit. Review-only (as M4 below). |
| 12 | test honesty | USERS_SLA was not checked. | Added: `unit.z1` reads exactly its own row, after a non-vacuity check. |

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
- **Changed outputs** (D9): the 403 sentence for a reader holding no scope names the own-unit action beside the two existing ones (reports and decision memory; status unchanged); four new ACTION_ROLE records (`roles: []`); with a grant only, the `OWN_UNIT` level, `scopeUnit`, `unitNote` / the warning, and the two new endpoints. Nothing else differs as shipped (suite A: the shipped answers are byte-identical before the grants and after they are restored).
- **Mutation proofs ran on the live stack, not in worktrees:** each round edited the source, rebuilt clean, ran the suite and restored the source from a saved copy; nothing mutated was ever committed. A round interrupted by the owner was restored before stopping and rerun later with approval.

## 7. What was cut, and what must follow

- **Item 10, Tier 3 (USERS_SLA by unit, `ThemeMDatasets:91`), and suite section I:** cut. USERS_SLA under OWN_UNIT admits only the reader's own row (the documented consequence; suite C checks it). To follow: a per-person rollup within the unit needs a person → unit read (ACTOR_ROLE `orgUnit` of each assignee), a ScopeRule actor-unit field, and an assertion that a unit reader reads the rows of persons in their unit and no other.
- **`UnitScope.admitsUnit`** (Tier 3): not built.
- **The report rule's counterparty-level path** has no shipped producer: no compliance event has subject Counterparty, and every other scoped dataset carries a deal. The rule (and the `(unknown)` fix) is exercised only by the decision memory's closures and the unit book. To follow: when a dataset gains counterparty-only rows, add them to the suite's non-vacuity check.
- **related** is NOT EXERCISED for narrowing (a NOTE): the fixture counterparties share no group, promoter, guarantor or collateral key. To follow: a fixture group spanning B1 and B4.
- The lane seeds nothing of its own; the MasterSeeder loop writes the four `ACTION_ROLE` records.

## 8. Open questions for the owner

Q-b1–Q-b5 of the lane brief stand unchanged (confidentiality boundary; which roles hold the actions; counterparty rows by home branch or by booked deals; service readers of a unit; the unit book's cap as a master). None was answered during the lane, and each default is what shipped.

## 9. Proposed text for the integrator

One CLAUDE.md bullet, after the bullet beginning "**Report datasets read owners, within the reader's scope, in one currency**":

> - **A unit scope reads the deals booked in the reader's org unit and below it, live, and is shipped held by no one** (U3 lane b, helix-common `org/UnitScope`, `docs/UNIT-SCOPED-READS.md`). `report-dataset-own-unit`, `decision-memory-own-unit`, `deal-list-own-unit`, `opportunity-own-unit` ship with NO role; a bank grants one through ACTION_ROLE maker-checker. Precedence BANKWIDE > OWN_UNIT > OWN_BOOK; OWN_UNIT also admits the reader's own book when held, and a holder whose ACTOR_ROLE names no ACTIVE `orgUnit` reads OWN_BOOK with a `unitNote` (or 403 `UNIT_NOT_STATED` / `UNIT_NOT_ACTIVE` without own-book). The reader's unit is ACTOR_ROLE `orgUnit` read strictly (a fail-open null 503); a deal row is judged by its APPLICATION's `branchCode` placed through `OrgPlacement` (never the home branch; unplaced = no unit; a dataset's `(unknown)` placeholder names no deal), a counterparty-level row by `homeBranchCode`. A person only (403 `UNIT_SCOPE_PERSON_ONLY`). An org / application / counterparty read failure is 502 `UNIT_SCOPE_UNAVAILABLE`, never zero rows, and never falls back; an entry outside the scope is a 404 and never counted. A read that only a bank-wide reader may make resolves through `DecisionMemoryScope.resolveForBankWideRead` (no unit reads). `GET /origination/api/applications/in-unit` and `GET /decision/api/opportunities/unit-book` (read only, capped 409 `UNIT_BOOK_TOO_LARGE`, never truncated) are additive; the full list, the deal pages and every act are unchanged. No migration, no figure moves (`e2e_unit_scoped_reads`).

Two in-place amendments, if the integrator agrees:

- In "**The decision memory is a derived index, read within the reader's scope**", after "plus what they routed, decided or voted on;" insert "`decision-memory-own-unit` the deals booked in the reader's unit (U3 lane b);".
- In "**RM next-best-action is deterministic, governed, and contacts no one**", after "Only the RM of record or an `RM_HEAD` reads a book or records TAKEN / DISMISSED" insert "(a holder of `opportunity-own-unit` reads the read-only unit book)".

FEATURE-COVERAGE (lane c owns it this week), proposed rows: "Unit-scoped report datasets — portfolio `ReportScopeResolver` / `ScopeRule` — `e2e_unit_scoped_reads` C"; "Unit-scoped decision memory — decision `DecisionMemoryScope` — D"; "Unit deal list — origination `GET /api/applications/in-unit` — G"; "Read-only unit opportunity book — decision `GET /api/opportunities/unit-book` — H".

No `docs/DEPLOYMENT-HA-DR.md` row (no lock, no sweep, no in-JVM state: D10), no `requireGlobal` line and no `PromptNormaliser.PREFIXES` entry is needed.
