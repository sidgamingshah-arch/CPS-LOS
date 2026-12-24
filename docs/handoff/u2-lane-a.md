# Week U2, lane a handoff: DoA level and committee by org unit, rollups by org unit

Branch `claude/ubi-u2-a-org-routing`, cut `b87fa35f095e0d27c8417a17b235f509658c9501` (`product/base`, U1 integrated). No pull request opened, nothing merged. Tiers 1 and 2 are built and verified; of Tier 3, item 6 (TASKS_BY_ORG) is built and items 7 and 8 are cut (§7).

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| **1. Org reads** | helix-common `org/OrgUnits.java`, `org/OrgPlacement.java` | `OrgUnits` (a bean when `helix.config-service.base-url` is set; client `common.org-units` on `${helix.org-units.base-url:${helix.config-service.base-url}}`) reads `ORG_STRUCTURE` and `ORG_UNIT` LIVE, with no cache, and strictly: an outage is 502 `ORG_UNITS_UNAVAILABLE`, never an empty tree. The default (no-jurisdiction) line wins. `OrgUnits.reasonOf(e)` gives the bare reason for a caller that words its own refusal. `actorUnit(actor)` is `ActorDirectory.orgUnit`. `OrgPlacement.placementOf(branchCode, snapshot)` is pure: PLACED with the chain branch → root (each parent exactly one level up, ending at level 0, cycle-checked), or NOT_STATED with `NO_BRANCH` / `BRANCH_NOT_ACTIVE` / `NOT_A_BRANCH` / `CHAIN_BROKEN`. The placement comes from the APPLICATION's `branchCode` only, never the counterparty's `homeBranchCode`. |
| **2. DealSelector org keys** | helix-common `policy/DealSelector.java` | `orgUnits` / `orgUnit` and `orgLevels` / `orgLevel`, kept OUT of `keys()` (so every existing message and key list is unchanged). `Facts` gains a trailing `OrgPlacement org` (`withOrg`). `orgUnits` is a subtree match (the deal's chain holds the unit); `orgLevels` only qualifies it; an unplaced deal matches no org key (the mismatch reason names why). The org check runs LAST in `mismatch`, so an existing selector's first failing reason is unchanged. |
| **3. Refused where not evaluated** | `DealSelector.problems` / `closedProblems` (default forms) | The default forms refuse every org key: "`<path>.orgUnits` is not evaluated on this path: it needs the deal's placement". That covers a stage `when`, a template variant `when`, an ELIGIBILITY_POLICY scope, an AUTO_DECISION_POLICY scheme scope and (after the merge) lane e's charge-schedule rule, with no edit to their validators. Only an opt-in overload (`orgEvaluated = true`) checks shape: unit codes, level codes, never `orgLevels` alone. |
| **4. DOA level by org unit** | config `DoaMatrixValidator.java` (+ public `activeUnits()` / `activeLevels()` in `OrgStructureValidator.java`); decision `DoaOrgPlacement.java` (new), `DoaRouter.java` (`hasOrgScopedLevels`, scope text), `DecisionService.java` (three granted hunks), `FacilityAmendmentService.java`, `ServicingAmendmentService.java`, `UpstreamClient.LoanApplicationRefDto.branchCode` | A DOA_MATRIX level may name `orgUnits` / `orgLevels` (draft 400 and sign-off 409 on an unknown unit, a retired unit, a level not in the structure, a unit not at the named level, `orgLevels` alone, a malformed code). As every scoped level, it may only RAISE the authority the ladder gives. Routing reads the placement STRICTLY and only when the pack declares an org-scoped level (502 `ORG_PLACEMENT_UNAVAILABLE`, nothing routed or recorded), and records `routingBasis.orgPlacement`; the exposure-norm preview does the same. A pack without one reads nothing and is byte-identical. The facility amendment and the servicing amendment carry the placement into their route facts and record `orgPlacement` beside `scopedDoaLevel`. |
| **5. Rollups** | portfolio `reports/OrgRollupDatasets.java` (new), `ThemeMDatasets.java` (row / field code factored into package-private statics, behaviour byte-identical, three registrations), `ReportSourceClient.orgSnapshot` | `PIPELINE_BY_ORG` and `DECISIONS_BY_ORG`, each listed right after its base: the base's rows from the base's own row code plus `branchCode`, `orgPlacement` (PLACED / `NOT_STATED:<reason>`), `orgPath` (root down, " / "), `orgUnitAtLevel1..9` (NOT_APPLICABLE below the chain). Same scope rule as the base; no `-own-unit` scope. The org masters and the application list are read strictly (502 naming the read, never zero rows). Money keeps `FieldSpec.money` (MIXED over two currencies). |
| **6. TASKS_BY_ORG** | the same | TASKS_SLA's rows plus the org dimensions, by the application the task's `subjectRef` names; a task on another subject reads NOT_APPLICABLE throughout. |
| **Suites** | `scripts/e2e_org_routing.py`, `scripts/e2e_org_rollups.py`, registered after `e2e_org_hierarchy` in one hunk (`e2e_lifecycle_rekyc` still last) | See §4. |

## 2. Commits

`e235d30` org reads, DealSelector org keys, DOA level by org unit · `b3df388` the three datasets · `ef90728` `e2e_org_routing` and the HTTP client inventory · `7f39e63` `e2e_org_rollups`, registration · `173e120` review fixes · `cbb75fc` / `fcf3985` / `0e1e499` handoff and regression report · `4dd64aa` round 2 (the integration review, §10) · and the commit carrying this file. No integrator message named a green count or a `product/base` fix commit, so nothing was merged.

## 3. Migrations

None. Item 8's workflow migration (`V1.400__u2a_work_item_pool_key.sql` + twin) was not written because item 8 is cut. **Block numbers left unused:** 400–409 on every service (decision, portfolio, config, workflow included). Nothing was applied, so none is burnt by this lane.

## 4. Verification

- **Build:** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`: passed (every build, the final one included; release flag on the command line only).
- **Suites on a freshly built stack** (fresh `HELIX_DATA_DIR`): `e2e_org_routing` 74 passed, 0 failed; `e2e_org_rollups` 44 passed, 0 failed (both inside the full regression, and again on the restored stack after the mutation proofs, with `e2e_org_hierarchy` 149 / 0).
- **Full regression** (fresh `HELIX_DATA_DIR`, alone on the stack, after the final build): **252 suites, 19,976 assertions passed, 0 failed**, overall PASS (`regression-reports/20261224T082255.{md,json}`, committed). `e2e_base_posture` 31 / 0; `e2e_channel_intake_safeguards` 83 / 0 first time. Reference on integrated U1 code: 250 suites, 19,855 assertions, 0 failed. An earlier full run on the pre-review build was stopped (by an interruption of this session) after 189 suites, all green.
- **Static guards:** `check_migration_parity` OK; `check_http_client_timeouts` OK; `check_pinned_supply_chain` OK (14 files); `airgap_check` 22 checks, 0 failed; `gen_http_client_inventory --check` up to date (`common.org-units` row); `check_client_content` 0 hits; `check_masters_catalogue` OK. No commit message names a client.
- **Frontend:** no file under `frontend/` changed. `npx tsc --noEmit -p .` 0; `npm run build` OK; every `*:selftest` 0 (case, work, nomenclature, workbench, lint, screens, session, export, i18n, rtl). No browser suite is due.
- **The existing-datasets pin** was read from portfolio-service BUILT AT THE CUT (a worktree at `b87fa35f`, booted privately): its twelve listing entries hash `8037c8a3…5b74`, equal to the twelve on this branch.
- **Mutation proofs** (each planted in a separate worktree, its jar swapped into the stack, the suite seen to fail naming the case, then reverted):

| # | Mutation | Caught by |
|---|---|---|
| m01 | decision `DealSelector.mismatch` ignores the org check | e2e_org_routing 67 / 7: the other-zone and no-branch deals take the scoped level |
| m02 | decision placement built from the counterparty's home branch | e2e_org_routing 69 / 5: the no-branch deal reads PLACED, not NOT_STATED NO_BRANCH |
| m03 | decision skips the placement read | e2e_org_routing 60 / 14: the zone deal stays CREDIT_OFFICER, no placement |
| m04 | decision placement read fails soft (NOT_STATED instead of 502) | e2e_org_routing 70 / 4 on the private outage boot: the route and the norm preview are 200, a decision row is written. The shared-stack swap alone did not reach it (74 / 0), because the outage section boots its own decision-service from `target/`; the proof placed the mutant there and put the real jar back (sha256 checked) |
| m05 | decision reads the placement for every pack | e2e_org_routing 67 / 7: the control previews carry an orgPlacement |
| m06 | config `DoaMatrixValidator` does not check the unit is ACTIVE | e2e_org_routing 71 / 3: an unknown unit drafts |
| m07 | config default `problems` accept org keys | e2e_org_routing 66 / 8: a stage `when` and a template variant naming orgUnits are accepted |
| m08 | config `closedProblems` accept org keys | e2e_org_routing 70 / 4: same cases |
| m09 | config `keys()` lists the org keys | e2e_org_routing 72 / 2: the unknown-key and scheme-in-variant refusals no longer read as at the cut |
| m10 | decision facility amendment routes without the placement | e2e_org_routing 71 / 3: the amendment routes CREDIT_OFFICER, no scoped level on its evidence |
| m11 | portfolio DECISIONS_BY_ORG does not join the application | e2e_org_rollups 43 / 1: the routed decision reads NOT_STATED |
| m12 | portfolio changes a field of an existing dataset | e2e_org_rollups 43 / 1: the twelve listing entries differ from the cut's hash |

All twelve caught. The stack was restored to the real jars after each, and the three org suites re-run green (above).

- **Not run:** the automated lane's dry tier over a zone deal (an APPROVE_AND_DECLINE scheme REFERring `APPROVAL_AUTHORITY:`): the recipe needs an activated APPROVE_AND_DECLINE line with its preview ack and an earlier DECLINE_ONLY version, which did not fit; the dry tier reads the same `reads.dealFacts()` the hook places, and the "skip the placement read" mutation stands for it. The servicing amendment's `withOrg` is not exercised by a suite (§7). `e2e_postgres_profile` ran inside the full regression (its own private PostgreSQL cluster).

## 5. Independent review

A Workflow ran three reviewers that did not write the code (backend correctness, test honesty, brief compliance), each followed by an adversarial verifier.

| Finding | Verdict | Fix |
|---|---|---|
| The routing preflight counted every rule-pack row (any version, status), so the suite's own superseded pack and refused draft made a second run on the same stack fail. | CONFIRMED | The preflight reads ACTIVE packs only (the brief's "seeds and ACTIVE records"). |
| The no-branch deal's real route could not catch a home-branch fallback (its home branch was retired before the route) and asserted only that `orgPlacement` was present. | CONFIRMED | The counterparty's home branch is now a zone branch that stays ACTIVE; the route asserts `NOT_STATED` / `NO_BRANCH`. |
| The own-book checks of DECISIONS_BY_ORG / TASKS_BY_ORG compared two empty sets. | CONFIRMED | The second RM's deal is rated and routed and carries a task; each check asserts their row in and another RM's out. |
| "One currency" checked only that MIXED was absent. | CONFIRMED | Asserts `currencies == {"total": "INR"}`. |
| The AUTO_DECISION_POLICY refusal did not check that nothing was drafted. | CONFIRMED | History of the private line checked empty. |
| On a config outage the refusal nested two codes and two closing clauses. | CONFIRMED | `OrgUnits.reasonOf`; decision and portfolio state one reason; both suites assert it. |
| The servicing amendment's `withOrg` is not exercised by any suite. | CONFIRMED | Not fixed: §7. |
| Figures of record compare rating / pricing / capital only (no exposure or ECL is booked for these deals). | CONFIRMED | Not fixed: the deals book no exposure; routing writes none. Stated here. |
| `Snapshot.units()` keeps retired units (the brief's item 1 says keep a unit only when active). | PLAUSIBLE (no consumer affected) | Kept on purpose, documented on the class: it mirrors config's `activeUnits()`, and `OrgPlacement` applies `unitActive` to every unit of a chain. A future consumer must do the same (§7). |

## 6. Decisions taken, and outputs that are not byte-identical

- **Decisions** (the brief's 1–11 stand; those that applied): the deal's unit is the application's `branchCode`, never the counterparty's, with no fallback (1); no placement, no match (2); `orgUnits` a subtree match qualified by `orgLevels` (3); a retired unit is refused at draft and sign-off, an ACTIVE pack naming one is not re-judged and its level matches nothing, nothing reports it (4); a reassigned branch moves no recorded route (5); rollups are new datasets with level-index dimensions (6); noting / ICR / collections / servicing-concession routes stay on the unscoped ladder (7); variant by unit not built (9).
- **Lane decisions:** an unplaced deal's `branchCode` dimension reads NOT_STATED like every other org dimension (round 2, a-rollup-1: the integrator's decision, following the brief; the reason stays in `orgPlacement`); a decision whose application is not in origination's list reads `NOT_STATED:NO_APPLICATION`; a task on a subject that is not an application reads NOT_APPLICABLE; `keys()`'s order is a `Map.of`'s (salted per JVM), so the suite pins the existing messages' key SETS, not their order.
- **Not byte-identical:** `routingBasis.orgPlacement`, the preview's `orgPlacement` and the amendments' `orgPlacement` appear ONLY under a pack declaring an org-scoped level; the new refusal names an org key on a path that does not evaluate it; the dataset listing grows by the three new entries (the twelve existing are byte-identical to the cut). No existing message changes.
- **Preflight (item 3):** on the fresh stack no rule pack and no ACTIVE master other than ACTOR_ROLE carries an org spelling, and no seed in the repository does (grep). The lane went ahead.
- **The facility amendment's org read** runs inside its existing `@Transactional` propose, beside the `upstream.creditInputs` read already made there: no new transaction shape. The servicing route runs before its `tx.execute`, so its read is outside the transaction.
- **No cache:** `OrgUnits` reads live and holds no cache, so there is no cache-bus registration and no HA-DR §8 row. No new lock.

## 7. What was cut, and what must follow

- **Item 8, pools by unit (cut).** `<queue>@<unit>` pools in `WorkItemService` / `WorkflowEngine` (routed owner) / `WorkflowMasterClient`, one `else if` in `OrgStructureValidator.validate` beside the ACTOR_ROLE branch (a unit pool's unit cannot be retired), migration workflow `V1.400__u2a_work_item_pool_key.sql` (nullable `pool_key`) + twin with a rows-present proof, admission only for actors whose `orgUnit` is exactly the pool's unit, `ORG_UNREADABLE` on an outage. Assertions: the brief's "Tier 3, pools" list.
- **Item 7, stage `when` by unit (cut).** `ConfigService.stageWhenProblems` (`:294-300`, below lane b's CAPITAL_SA hunk with an unchanged line between) calls the opt-in `closedProblems(…, true)`; `StageWhen` evaluates with the SERVICE facts' `branchCode`, else the application's read live, KEEPING the stage on doubt; `asCanonical` carries `withOrg`. Until then the stage `when` refuses the keys (proved). Assertions: the brief's "Tier 3, stage `when`".
- **Template variant `when` by unit** (lane e's `DocGenService.selectVariant` `:816-818`), and the org spellings in `DocGenService.UNEVALUABLE_SELECTOR_KEYS` (`:844`).
- **The servicing amendment's org path has no suite case.** A DEFERRAL / POSTPONEMENT on a zone deal under an org-scoped pack should route to the org level and record `orgPlacement`; it needs `e2e_servicing_amendments`' fixture (enabled SERVICING_POLICY, a confirmed schedule).
- **Committee membership by unit** (who may vote on a zone committee), not built: the org level sets authority, quorum, label and composition text only.
- **Retiring a unit an ACTIVE pack names** is not blocked; and a **readiness report** listing ACTIVE packs naming a retired unit (readiness checks only inactive packs, `ConfigService.java:1120`).
- **`OrgUnits.Snapshot.units()`** keeps retired units; a consumer listing units (an own-unit scope, a pool) must apply `OrgStructurePolicy.unitActive`.
- **The automated lane's dry tier** over a zone deal (§4, not run).

## 8. Open questions for the owner

1. Should a deal with no branch fall back to the counterparty's home branch for routing? (Shipped: no fallback; it routes the ladder.)
2. Should retiring a unit that an ACTIVE DOA pack names be refused, rather than leaving that level matching nothing?
3. Should an org committee restrict its voters to people placed in the unit?
4. ~~Should an unplaced deal's rollup `branchCode` show the stated code or NOT_STATED?~~ Answered by the integrator (round 2): NOT_STATED, as the brief says.

## 9. Proposed text for the integrator

**CLAUDE.md**, one bullet after "**Reason codes, scoped DOA levels, stage `when`, template variants are optional overlay keys** (Theme K). …":

> - **A DOA level can be scoped by org unit; nothing else reads a deal's placement yet** (U2a, helix-common `org/OrgUnits` / `OrgPlacement`, `DealSelector`). The selector keys `orgUnits` / `orgLevels` sit OUTSIDE `keys()`: the default `closedProblems` / `problems` refuse them ("not evaluated on this path: it needs the deal's placement"), and only a caller passing `orgEvaluated = true` (the DOA_MATRIX level) accepts them. A deal is placed by its APPLICATION's `branchCode` through `OrgUnits` (ORG_STRUCTURE / ORG_UNIT read live, no cache, 502 `ORG_UNITS_UNAVAILABLE`), never by a name rule and never by the counterparty's home branch; an unplaced deal matches no org key. A level naming them is refused at draft / sign-off on an unknown or retired unit, a wrong level or `orgLevels` alone, only RAISES the authority (at the same committee-class authority as the ladder's, its quorum may not be lower: draft 400, sign-off 409, and routing raises it for an older pack), and records `routingBasis.orgPlacement`. A route's committee terms (flag, quorum, label, composition) come only from a level that APPLIES to the deal: the matched scoped level, else the first level naming the authority that is unscoped, or scoped and in scope and in band (`DoaRouter.termsLevel`); a pack with no scoped level routes byte-identically; routing, the exposure-norm preview and the facility / servicing amendments read the placement strictly (502 `ORG_PLACEMENT_UNAVAILABLE`, nothing routed) only when the pack declares such a level, so a pack without one is byte-identical. `PIPELINE_BY_ORG` / `DECISIONS_BY_ORG` / `TASKS_BY_ORG` roll up by unit under the base datasets' scopes (no `-own-unit` scope). `e2e_org_routing`, `e2e_org_rollups`.

**docs/DEPLOYMENT-HA-DR.md:** no row. No new lock, no new in-JVM state (`OrgUnits` holds no cache).

**requireGlobal:** no line (the ORG masters are U1 f's).

## 10. Round 2: the integration review

The integrator's review of tip `fcf3985` against the U2 integration tree (lanes b, c, e, f merged; lane f selects committee-meeting agenda items by `committeeLabel`) confirmed ten findings. All ten are fixed on `4dd64aa`, with the integrator's decisions applied.

**Scope deviation (granted by the integrator).** Edited `DoaRouter.enforceCommitteeClass`, `tier()`, `liftTo(…, facts)` and `resolve()`, `ExposureNormEscalation.apply`, and `DoaMatrixValidator`. Because the norm lift now needs the deal's grade, three one-line call sites gained a trailing argument: `DecisionService.java:562` and `:827` (`risk.rating().finalGrade()`) and `FacilityAmendmentService.java:259` (`grade`). The `:827` line sits in the granted `:819` hunk; `:562` is one hunk beyond the three originally granted. An unscoped-only pack routes byte-identically: with no scoped level, `termsLevel` is the first level naming the authority, as before, and `enforceCommitteeClass` keeps a committee routing's quorum, which is that same level's. This is asserted by `e2e_config_dimensions` 31 / 0, `e2e_exposure_norm_escalation` 95 / 0, `e2e_auto_decisioning` 77 / 0, `e2e_auto_decision_approve` 257 / 0, `e2e_servicing_amendments` 160 / 0, `e2e_doa_matrix_validation` 90 / 0, `e2e_decisioning` 294 / 0 and `e2e_smoke` 549 / 0, all on the round-2 build, and by the full regression below.

**The suite's deals carry a below-RAROC-hurdle deviation** (pricing on the fixture's spread), so `deviation_escalates_one_level` lifts each tier one step. The CREDIT_COMMITTEE tier is therefore reached at 1.5e8 INR (the ladder's CREDIT_OFFICER tier, escalated), not at the 5e8 the review suggested. 5e8 lands on the ladder's CREDIT_COMMITTEE and escalates to BOARD_COMMITTEE, where both the old and the new code take the ladder's board level.

| Finding | Change (file:line) | Assertion that proves it |
|---|---|---|
| **a-routing-1** (HIGH) | `DoaRouter.enforceCommitteeClass` `:384-410`: a routing already in committee mode keeps its quorum (floored by the pack default); only an undeclared committee looks a level up, and then only an UNSCOPED one | `e2e_org_routing` §4 "CC tier: the other-zone / no-branch deal routes with the control route's authority, quorum, committee, label, composition and rule", and "… preview equals its control apart from orgPlacement and the pack version"; "second pack: an other-zone deal routes at the ladder committee's quorum 4, not the zone's 2" |
| **a-routing-2** (HIGH) | `DoaRouter.tier()` `:192-206`: the matched scoped level's own terms when there is no escalation, else `termsLevel` `:266-275` (the first level naming the authority that is unscoped, or scoped and in scope and in band, `inBand` `:278`); `liftTo(…, amount, grade)` `:236-256`; `ExposureNormEscalation.apply(…, grade)` `:202-212` | `e2e_org_routing` §4 "second pack: a zone deal above the zone level's band routes CREDIT_COMMITTEE with the ladder's label and composition and quorum 4, and no scopedDoaLevel". The optional B4 lift case was not added: a SECTOR breach needs a sector book large enough to breach, which the suite does not build. The same `termsLevel` serves it. |
| **a-routing-3** | `scripts/e2e_org_routing.py` §0 / §1 / §4: CC-tier deals CZ / CO / CN (control routes), O2 / N2 (org pack), Z4 / O3 (second pack), Z5 (planted pack) | The cases above; each fails against the round-1 code (mutation proofs r2m1, r2m2 below) |
| **a-routing-4** | `DoaMatrixValidator` `:405-419` (same-authority committee quorum below the ladder's is a problem: dry run, draft 400, sign-off 409, one validator); `DoaRouter.resolve` `:89-104` raises it at routing and records `quorumRaisedFrom` / `quorumRaisedTo` in `scopedDoaLevel` (only when it raises) | §2 "dry run refuses a scoped committee smaller than the ladder's at the same authority", "the draft is 400 …", "… at the ladder's quorum it adds no problem"; §4 "planted pack: the zone deal routes on the zone level at the LADDER's quorum 4, never the zone's 2", "… the basis records the raise", "… the rule text says so". The planted pack rewrites the active row in place (the `e2e_decisioning` precedent for "a pack activated before the check"). A sign-off 409 cannot be reached for this rule, because the payload cannot change between draft and sign-off. It is the same validator run. |
| **a-routing-5** | §1 routes CZ / CO / CN under the shipped pack; §6 routes a fresh zone deal ZR after the restore | "control route: … routingBasis has no orgPlacement and no scopedDoaLevel"; "the zone deal's and the other-zone / no-branch deal's routingBasis are equal (deal references aside)"; "after the restore, a fresh zone deal routes with no orgPlacement and the pre-pack control route's basis". The restore re-authors the shipped pack in the validator's form, which states the currency, so `matrixCurrencySource` reads PACK for JURISDICTION_DEFAULT (`doa_governed.py`). That one value is normalised; everything else is compared. |
| **a-routing-6** | §0 a probe deal booked through `_servicing_fixture.build_deal` (exposure registered, ECL run, never routed), snapshotted with `_servicing_fixture.snapshot` before §1 and after §6; figures of record now cover every routed deal | "the booked probe deal's rating, pricing, capital, facilities, exposure, ECL, limits and status are byte-identical before and after"; "figures of record of <ref> … byte-identical" for all eleven routed deals |
| **a-routing-7** | §4 filled (round 1) on `0e1e499`; this section adds the round-2 counts | §4 and below. The servicing amendment's org path stays an explicit §7 follow-up. |
| **a-rollup-1** | `OrgRollupDatasets.putOrg` `:149` (the write-back removed), class doc `:21-22`, `:28` | `e2e_org_rollups` §2 "the deal at a retired branch is NOT_STATED:BRANCH_NOT_ACTIVE throughout, its branchCode included"; §3 "grouped by branchCode, the retired-branch and no-branch deals are ONE NOT_STATED cell" (3.0e7) |
| **a-rollup-2** | `scripts/e2e_org_rollups.py`: `BASE_OF["DECISIONS_BY_ORG"]` keyed by `decisionId`, the suite's rows looked up by the two routed decision ids | §2 "<dataset>: as many rows as <base> (each base row exactly once)", "… as a multiset, its rows less the org dimensions are <base>'s rows" (all three datasets); §3 "DECISIONS_BY_ORG SUM(amount) by orgUnitAtLevel1: zone A is the two routed decisions, 4e7 + 6e7, in INR" |
| **a-rollup-3** | §4 filled (round 1) on `0e1e499`, one line per mutation in the brief's list; Tier 3 lines cut with items 7 and 8 | §4 table |

**Round-2 counts** (fresh `HELIX_DATA_DIR` after `mvn -DskipTests clean package`): `e2e_org_routing` 109 passed, 0 failed; `e2e_org_rollups` 52 passed, 0 failed.

**Round-2 mutation proofs.** Each defect was re-planted in a worktree at `4dd64aa`, its jar swapped into the stack, the suite run, and the real jar restored.

| # | Re-planted defect | Caught by |
|---|---|---|
| r2m1 | a-routing-1: `enforceCommitteeClass` takes the quorum from the first level naming the authority, scope unchecked | `e2e_org_routing` 102 / 7: the CC-tier other-zone and no-branch previews and routes read quorum 3 (the zone's) instead of the control's 2 |
| r2m2 | a-routing-2: the terms come from the first APPLYING level, band unchecked | `e2e_org_routing` 108 / 1: the zone deal above the band reads the zone committee's label and quorum 2 |
| r2m3 | a-routing-4: no same-authority quorum check in the validator | `e2e_org_routing` 106 / 3: the dry run and the draft accept the smaller committee, and a draft is written |
| r2m4 | a-routing-4: no quorum raise at routing | `e2e_org_routing` 106 / 3: the planted pack routes at the zone's quorum 2, with no raise recorded |
| r2m5 | a-rollup-2: each decision row emitted twice (`out.add(r); out.add(r);` in `decisionsByOrg`) | `e2e_org_rollups` 49 / 3: row count 350 vs 175, the multiset, and the zone A sum 2e8 instead of 1e8 |
| r2m6 | a-rollup-1: the unplaced deal's stated code written back to `branchCode` | `e2e_org_rollups` 50 / 2: the retired-branch row and the branchCode grouping (two cells instead of one) |

**Full regression on the round-2 tip:** 252 suites, 20,019 assertions passed, 0 failed, overall PASS (`regression-reports/20261224T104810.md` / `.json`, a fresh stack on code tip `4dd64aa`).
