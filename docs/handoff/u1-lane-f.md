# Week U1, lane f handoff: org hierarchy I

Branch `claude/ubi-u1-f-org-hierarchy`, cut `3633ce6416381b66e04a45e38d879f012806cedb` (`product/base`). No pull request opened, nothing merged. All three tiers are built; nothing was cut.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| **ORG_STRUCTURE/DEFAULT** | helix-common `org/OrgStructurePolicy`; config `seed/OrgStructureSeeder` (`@Order(37)`) | The ordered levels `[{code, label}]`, 2 to 10 of them, unique codes, BRANCH present and not first, labels plain text up to 60 characters, closed keys (`levels`, `illustrative`, `description`). Seeded absent-only, ACTIVE and illustrative: HO "Head office", ZONE "Zone", REGION "Region", BRANCH "Branch". A level in use by ACTIVE units keeps its position: a new version may only add levels below the ones in use. |
| **ORG_UNIT/&lt;code&gt;** | helix-common `OrgStructurePolicy` (payload rules); config `service/OrgStructureValidator` (rules that read other records); both called in `MasterController.gate()` after `CbsEndpointPolicy.validate` | Payload `{code, level, parent, name, active}` (plus `illustrative`), closed keys, `code` = record key (capitals, digits, `_`, `-`), `active` a required boolean. **Rules:** the level must be in the ACTIVE structure; one ACTIVE root at the first level, which has no parent; any other unit has an ACTIVE parent exactly one level up (so no cycle can pass; a cycle walk stays as a second check); a unit with ACTIVE children cannot be retired, nor moved to a level its children would no longer sit under; a unit that an ACTIVE ACTOR_ROLE names as its `orgUnit` cannot be retired. All of these run at submit, bulk and approval. Seeded: ORG_UNIT/HO, the root, ACTIVE and illustrative. Both declared in `config/base-posture/in-force.d/u1-f.json`. Catalogue entries after USER_HIERARCHY in `Masters.tsx`. |
| **branchCode / homeBranchCode** | origination `CreateApplicationRequest.branchCode`, `LoanApplication.branchCode`, `ApplicationBranchService.requireBranch`; counterparty `CreateCounterpartyRequest.homeBranchCode`, `Counterparty.homeBranchCode`, `HomeBranchService.requireBranch`; helix-common `org/OrgBranches.requireBranch` | Optional. When stated (trimmed, upper-cased), the code must name an ACTIVE ORG_UNIT at level BRANCH, read STRICTLY from config-service. An unknown, retired, malformed or other-level code is 400 and nothing is written. Config-service unreadable is 502. Null and absent are allowed, and the JSON then carries no key (`@JsonInclude(NON_NULL)`), so a branch-less record is byte-identical to before. Both fields go through FIELD_POLICY (origination adds `branchCode` to its `enforce` map; counterparty's `enforceRecord` reads the record component). The shipped lists name neither field, so neither carries a rule. Channel intake and the IP note pass `null`, and intake's own FIELD_POLICY map is unchanged. |
| **The branch reassign gate** | origination `POST /api/applications/{ref}/branch`; counterparty `POST /api/counterparties/{id}/home-branch`; helix-common `ProtectedAction.ORG_BRANCH_REASSIGN("org-branch-reassign", {CREDIT_HEAD, RM_HEAD})`, `OrgBranches.person / reason / target` | Body `{branchCode, reason}`. **Refusals:** no X-Actor 400 (no `defaultValue`); a principal KIND other than HUMAN (declared SERVICE, `system.*`, an AI_AGENT holder) 403 `forbiddenAutonomy`; a person without the role 403 (step-up runs through `ActorDirectory.require`); no or blank reason 400 (up to 500 characters); no branchCode 400; a non-branch target 400; the same code again 409 `BRANCH_UNCHANGED`; an unknown deal or counterparty 404. The branch read happens before the transaction. The transaction's first statement is `KeyedLock("org-branch", <reference>)` (registered; HA-DR §4 row added). The act is audited HUMAN (`APPLICATION_BRANCH_REASSIGNED` / `COUNTERPARTY_HOME_BRANCH_REASSIGNED`) with the previous code (`""` when none), the new code and the reason. The RM of record and the deal's status are untouched. A reassignment cannot clear a branch. |
| **ACTOR_ROLE `orgUnit`** | config `OrgStructureValidator.actorRole`; helix-common `ActorDirectory.orgUnit(actor)` | Optional. When present, it must be a unit code naming an ACTIVE unit (400 otherwise). `ActorDirectory.orgUnit` returns it or null; an outage follows the RBAC posture (refused under fail-closed). Nothing reads it this week. |
| **Frontend** | `src/api.ts` `orgUnits` (before Theme L); `src/org-branch.tsx` `BranchPicker`, `useBranchLabel`; `pages/Deals.tsx`, `pages/Counterparties.tsx` | An `EntityPicker` of ACTIVE BRANCH units through `PolicyField`, each labelled with its name and its parent's name, with "None stated" first. One item per code, the default (no-jurisdiction) line winning, as the server resolves it. A held code that is no longer offered reads "No longer an active branch", never "None stated". The deal field is labelled with ORG_STRUCTURE's BRANCH label, and Field applies `term()`. The onboarding field reads "Home branch". A failed unit read shows a DegradedNotice, and the record is then created without a branch. The body carries the key only when a branch was picked. |
| **Suites** | `scripts/e2e_org_hierarchy.py` (registered after `e2e_rm_reassignment`); `frontend/e2e/org_branch_ui.mjs` | See §4. |

**Nothing reads a branch** for routing, pools, lists or scope: no routing, DoA, workflow, report or list code was touched, and section 5 of the suite proves it (§4).

## 2. Commits

`c10cbb65` masters, fields, gate · `83086466` suite, catalogue, HA-DR row, base-posture declaration · `5d7593dc` suite comparison fixes · `be3cb7e1` API client and pickers · `bf3c0f6d` browser suite · `12d41ffa` review fixes · `fcf67105` browser suite fixes · and the commit carrying this file. No `product/base` fix commit was named (integrator message, §4), so none was merged.

## 3. Migrations

| Service | SQLite | PostgreSQL twin |
|---|---|---|
| origination-service | `V106.390__loan_application_branch_code.sql` (`ADD COLUMN branch_code varchar(32)`, nullable) | same version and description (`text`) |
| counterparty-service | `V109.390__counterparty_home_branch.sql` (`ADD COLUMN home_branch_code varchar(32)`, nullable) | same version and description (`text`) |

The floors were origination V106.310 and counterparty V109.301, checked on both lines. **Unused block numbers:** 391–399 on origination and counterparty, and 390–399 on every other service. Once these two are applied, the unused numbers of this block that sit below them on those services become unusable ground (out-of-order is off). `check_migration_parity.py`: OK.

## 4. Verification

**Reference for the cut (integrator, 2026-12-23):** the full regression on `3633ce64`, run alone on a fresh HELIX_DATA_DIR after a clean build, was **241 suites, 19,267 assertions passed, 0 failed, Overall PASS**.

- **Build:** `mvn -DskipTests -Dmaven.compiler.release=21 clean package` passed, on every build, the final one included. The release flag was on the command line only.
- **Static guards:** all pass.
  - `check_migration_parity`: OK.
  - `check_http_client_timeouts`: OK.
  - `check_pinned_supply_chain`: OK, 14 files.
  - `airgap_check`: 22 checks, 0 failed.
  - `gen_http_client_inventory.py --check`: up to date.
  - The client-name check (`python3 scripts/check_client_content.py`, the deny patterns of `scripts/client_content_policy.json`): no match.
- **`e2e_org_hierarchy`, 131 passed / 0 failed on the final build, on a fresh stack.**
  1. The seeded payloads are re-submitted and approved (the gate at submit and at approval), and every ORG_STRUCTURE refusal is checked.
  2. A tree is built through maker-checker and read back. Every ORG_UNIT refusal is checked, with its message. The approval-time gate is checked: a pending unit whose parent was retired is 400 at approval. The ACTOR_ROLE `orgUnit` checks are run, and so is the retire guard.
  3. The create fields. The shipped FIELD_POLICY lists do not name them. A create with an unknown, retired, REGION, ZONE, head-office or malformed code is 400 and writes nothing. A create without the field, or with an explicit null, passes the shipped policy, and its JSON carries no key. A stated code is normalised.
  4. The gate. Each refusal is checked: X-Actor, reason, branchCode, a role-less person, an RM, a declared SERVICE principal holding CREDIT_HEAD, `system.*`, an AI agent holding CREDIT_HEAD, a REGION target and a retired target. The person's act succeeds (CREDIT_HEAD on the deal, RM_HEAD on the counterparty), is audited HUMAN with both codes, and is 409 on a repeat. The RM of record and the status are unchanged.
  5. **Byte-identity.** The deal's exposure-norm preview is identical before and after a reassignment. (The DoA ladder is read before and after as well, but only as a control that no DoA pack was written: it takes a jurisdiction and no deal, so it is not evidence that routing ignores a branch. See Integration fixes, T4.) The deal and counterparty lists are identical apart from the reassigned row's own branch field and `updatedAt`. Two fresh deals are compared: one with a branch on the deal and its counterparty, one with neither. Their figures of record (rating, pricing, capital), authority, rule, mode, routed exposure, DoA pack, committee, grade, RAROC, routingBasis (references scrubbed) and work-item pools (task type, queue, status, SLA) are identical, and no decision names a branch.
  6. **Private boots.** The rows-present migration proof, one per service: a store is built at the floor by Flyway, then populated with the shared stack's rows. At the head, the version is applied, the column exists, every row is byte-identical, the new column is NULL, and the API JSON carries no key. A second check boots with config-service unreachable: a stated branch is 502, and the same create without one is not 502.
- **Mutation proofs** (on the earlier build, reverted, then re-run green). Three changes were applied together, and 24 checks failed:
  - **M1** dropped the BRANCH-level check. A REGION, a ZONE and the head office were accepted on create and as a reassign target.
  - **M2** dropped the person-kind check. A declared SERVICE principal holding CREDIT_HEAD reassigned both records. This also cascaded into the later reassignment, audit and list checks.
  - **M3** dropped the "exactly one level up" check, and both parent-level refusals failed.
- **Other suites on the fresh stack, run before the review fixes:**
  - `e2e_field_policy_forms` 28/0 (unmodified)
  - `e2e_rm_reassignment` 53/0
  - `e2e_channel_intake` 144/0
  - `e2e_config_dimensions` 31/0
- **Full `run_regression.py`, run 1, on the pre-review build.** It ran alone on a fresh data dir. 235 suites had finished, all green, when the container restarted, at uptime zero, during `e2e_client_credentials`. The stack and the runner went with it, so this run is incomplete.
- **Full `run_regression.py`, run 2, on the final build:** a clean build, a fresh data dir, `run-all.sh`, the runner alone on the stack: **242 suites, 19,401 assertions passed, 0 failed, Overall PASS** (5,302 s). Against the cut's 241 / 19,267, that is `e2e_org_hierarchy` (131 / 0) plus 3 assertions from suites whose count follows the data they meet. `e2e_channel_intake_safeguards` passed (83 / 0). The report file was kept out of the repository, like the integrator's.
- **Frontend:**
  - `npm ci` passed.
  - `tsc --noEmit` passed.
  - `vite build` passed.
  - `ui-contract-lint --strict` on the changed files: 0 violations.
  - All ten selftests pass: case, export, i18n, lint, nomenclature, rtl, screens, session, work, workbench.
  - On `npm run dev`:
    - `org_branch_ui.mjs` 19/0. Both forms list the active branch with its region and "None stated" first, and never the region, the zone, the head office or the retired branch. Onboarding through the form records `homeBranchCode`. A deal created through the form records `branchCode`, and one created with "None stated" carries no key.
    - `nomenclature_ui.mjs` 11/0, unmodified.
    - `browser_smoke.mjs` 46/0.
    - `ui_contract_sweep.mjs` (after `contract_fixtures.mjs`): 89 routes at 1440 and 390 wide, 2,914 assertions, 0 failed.

## 5. Review

An independent review ran as a Workflow with three lenses (backend, frontend, test honesty), each followed by an adversarial verifier given only the diff. It made 16 findings, of which 13 were confirmed.

**Fixed (`12d41ffa`):**
- **The suite's routing comparison was hollow (important).** It compared two deals that both carried branch B by the time they were routed. Section 5 now compares a fresh pair that really differs in branch, on the deal and the counterparty.
- **The picker did not prefer a unit's default line (important).** It listed every ACTIVE line and did not de-duplicate, so a scoped line could offer a code the server refuses. It now keeps one line per code, the default winning.
- **A stale picker value read "None stated".** It now reads "No longer an active branch".
- **A unit named by an ACTIVE ACTOR_ROLE `orgUnit` could be retired.** It is now refused.
- **Test honesty:**
  - Two `check(..., True)` lines are replaced by read-backs.
  - The cycle and level-move refusals now have needles. The cycle check is renamed: the level rule refuses the attempt first.
  - The ladder's two HTTP statuses are checked.
  - The config-down boot has a control create without a branch.
  - A comment about the re-submitted seeds was corrected: they are approved, which adds an identical version on each run.
  - The browser suite now checks the head office (by name).

**Not fixed, recorded:**
- **The race on the gate's cross-record reads (important, confirmed).** `OrgStructureValidator`'s reads run in `gate()`, before `MasterDataService.approve` takes `KeyedLock("master-records", "all")`. Two concurrent approvals could therefore both pass, for example retiring a zone while a new region under it is approved. The fix is to re-run the validator under that lock, as `LanguageMasterValidator` is. That is in `MasterDataService`, which this lane may not edit. See §8, Q1.
- **The FIELD_POLICY seed lists do not name the new fields.** The brief forbids editing `MasterSeeder`, and an unlisted field carries no rule by design. See §8, Q4.
- **The onboarding label "Home branch" does not follow a renamed BRANCH level.** It renames through NOMENCLATURE (`term("Home branch")`). See §6.
- **No suite delivers a channel application with the field present.** `e2e_channel_intake` (144/0) and the regression cover intake. The intake map is unchanged, and the call passes `null`.

Refuted by the verifiers:
- The claim that a channel could be refused mid-way under a branch rule. The intake pre-check refuses identically before any counterparty call.
- The claim that the seed list blocks governing the field. The FIELD_POLICY editor takes any field key.

## 6. Decisions taken (most conservative option; each also an open question where it is the owner's)

1. **Channel intake stays byte-identical.** It never states a branch: it passes `null`, and intake's own FIELD_POLICY map is unchanged.
2. **JSON is unchanged for a branch-less record**, through `@JsonInclude(NON_NULL)` on both new fields.
3. **A reassignment can only move to another branch.** It can never clear one (`branchCode` is required), and the same code again is 409. Q2.
4. **Level codes are fixed identifiers.** Only labels rename, through NOMENCLATURE or a new structure version. BRANCH must exist and cannot be first, because the fields name it.
5. **The cycle rule is subsumed by "exactly one level up".** The cycle walk is kept as a second check.
6. **ORG_UNIT has no `requireGlobal`.** That is lane a's, in `MasterDataService`. The readers and the picker prefer the default line. Q3.
7. **Retiring a branch that deals or counterparties name is not blocked.** It makes the code unusable for new creates and for reassignment targets, but the existing records keep it. Q5.
8. **The onboarding field is labelled "Home branch"** and is renamed through NOMENCLATURE. The deal field takes the structure's BRANCH label.
9. **The pool comparison excludes the assignee.** The assignee is least-loaded allocation and follows the queue's load, not the deal.
10. **The `in-force.d/u1-f.json` shape.** The lane wrote it in its own reading of lane a's format; the integration commit `596faf40` re-cut it to `helix.base-posture/1`, and the integration fixes add the `ACTION_ROLE/org-branch-reassign` declaration (X1).

## 7. Cut

Nothing was cut. All three tiers were built, the pickers included.

## 8. Open questions

1. **Should `MasterDataService.approve` re-run `OrgStructureValidator` under `master-records` (integrator or lane a)?** This closes the concurrent-approval race. It is a one-line call beside the `LanguageMasterValidator` re-run.
2. **Should a branch ever be clearable** (back to none) by the reassign gate, and by whom?
3. **Should ORG_UNIT and ORG_STRUCTURE be global masters** (a jurisdiction 400, `requireGlobal`), or may a jurisdiction carry its own units?
4. **Should the shipped FIELD_POLICY lists name `branchCode` / `homeBranchCode`**, with no rule, so the field shows in the shipped list? Doing so needs a `MasterSeeder` change, which this lane may not make.
5. **Should retiring a branch be refused while live deals or counterparties name it**, or should their branch move with it? U2a reads branches.

## 9. Proposed CLAUDE.md bullet (after "Only the deal's own RM withdraws it")

- **A branch is a governed org unit, recorded on a deal and a counterparty, and moved only by a person** (U1, helix-common `org/`, config `OrgStructureValidator`, origination V106.390, counterparty V109.390). `ORG_STRUCTURE/DEFAULT` holds the ordered levels: shipped HO / ZONE / REGION / BRANCH, illustrative. A level's label renames through NOMENCLATURE, and a level in use keeps its position. `ORG_UNIT/<code>` holds `{code, level, parent, name, active}`: one ACTIVE root, every other unit under an ACTIVE parent exactly one level up, never retired while it has ACTIVE children or an ACTIVE ACTOR_ROLE names it as its `orgUnit`. Both validators run in `MasterController.gate()`. The optional `branchCode` (application) and `homeBranchCode` (counterparty) must name an ACTIVE BRANCH-level unit, read strictly: anything else is 400, config down is 502, and null is allowed and absent from the JSON. They are FIELD_POLICY fields with no shipped rule; channel intake never states one. `POST /origination/api/applications/{ref}/branch` and `POST /counterparty/api/counterparties/{id}/home-branch` take `{branchCode, reason}` from a named PERSON holding `org-branch-reassign` (CREDIT_HEAD, RM_HEAD). No X-Actor or no reason is 400, a non-person kind is 403, and the same code is 409 `BRANCH_UNCHANGED`. The transaction's first statement is `KeyedLock("org-branch", <reference>)`, and the act is audited HUMAN with both codes. The RM of record and the status are untouched. ACTOR_ROLE's optional `orgUnit` names an ACTIVE unit (`ActorDirectory.orgUnit`). Nothing reads a branch or `orgUnit` for routing, pools, lists or scope until U2a; `e2e_org_hierarchy` proves routing, DoA, pools, figures and lists byte-identical with and without one (`org_branch_ui`).

## 10. Integration fixes (U1 trial)

Confirmed findings of the integration review of the merged U1 trial, fixed in lane f's files only. The counts of the two
suites below were not re-run by the fixer (no stack); the integrator runs them. Expected when every check holds:
`e2e_org_hierarchy` 149 checks (131 + 18 in section 3b), `org_branch_ui.mjs` 39 checks (19 + 20).

- **X1 — the reassign action's ACTION_ROLE seed was undeclared.** `ProtectedAction.ORG_BRANCH_REASSIGN` makes config-service's
  `MasterSeeder` seed `ACTION_ROLE/org-branch-reassign` (no OFF key, no jurisdiction: IN_FORCE), and no `in-force.d` file
  declared it, so `e2e_base_posture` would list it as an undeclared in-force seed. `config/base-posture/in-force.d/u1-f.json`
  now declares it (`kind: master`, `type: ACTION_ROLE`, `key: org-branch-reassign`, with its reason). The declared ACTION_ROLE
  keys across the `helix.base-posture/1` files now equal the 90 `ProtectedAction` keys. A lane that adds a `ProtectedAction`
  declares its ACTION_ROLE seed in its own `in-force.d` file.
- **X3 — this handoff named the client labels.** The §4 static-guard line quoted the client-name grep literally. It now names
  the check (`scripts/check_client_content.py` and its policy file) without the labels. `check_client_content.py --report`
  lists no lane f file.
- **F1 — the deal field's label check could not fail.** The structure's shipped BRANCH label and the hook's fallback are both
  "Branch". `frontend/e2e/org_branch_ui.mjs` section 3a now serves the `ORG_STRUCTURE/DEFAULT` read (`page.route`, nothing
  written) with the BRANCH label `Sales office <suffix>`, and checks that the form read it, that the field shows that label,
  and that no field is labelled "Branch". The existing check on the stack's own label is kept.
- **F3 — "None stated" was checked on the stored record only.** The server stores `""` and null alike as no key, so only the
  request shows what the form sent. The suite now captures the create request bodies (`page.on("request")`) of
  `POST /counterparty/api/counterparties` and `POST /origination/api/applications`: with a branch picked the body carries the
  code; with "None stated" it has no `homeBranchCode` / `branchCode` key. Each body is tied to its form (legal name,
  counterparty reference). A second onboarding left at "None stated" is added (body and stored record without the key).
- **T4 — the DoA ladder comparison was counted as routing evidence.** The ladder takes a jurisdiction and no deal, so it
  cannot see a branch. In `scripts/e2e_org_hierarchy.py` section 5 it is now named a control ("the reassignments wrote no DoA
  pack"), and the suite's description and §4 above no longer count it as evidence. The per-deal proofs are the exposure-norm
  preview and the fresh-pair route comparison.
- **T5 — no check proved that a FIELD_POLICY rule on the branch fields is enforced.** Section 3b of `e2e_org_hierarchy`
  approves a REQUIRED rule on `branchCode` (ORIGINATION_APPLICATION) and on `homeBranchCode` (COUNTERPARTY_ONBOARDING)
  through maker-checker (`config.admin` makes, `config.checker` approves), each with a label unique to the run. A create
  without the field (and, for the deal, with an explicit null) is 400 naming the form and the label, and writes nothing; a
  create with the ACTIVE branch passes and records it. In `finally` the shipped payloads are approved again, read back
  byte-identical, and a create without the field passes once more. While the rules are in force, channel intake would be
  refused as well (its pre-check reads the same forms); the case is short and restores the shipped posture before the
  suite continues.
