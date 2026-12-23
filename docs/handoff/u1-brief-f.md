# Fast build, week U1, lane f: brief

Read `docs/handoff/u1-brief-common.md` first; its rules bind this lane.

**Lane f: org hierarchy I.** It covers:
- **The masters.** Governed org levels and org units (`ORG_STRUCTURE/DEFAULT`, `ORG_UNIT`).
- **Branch fields.** An optional branch on the loan application and a home branch on the counterparty, governed through FIELD_POLICY.
- **The reassign gate.** A person-only branch reassignment with a reason.
- **ACTOR_ROLE `orgUnit`**, an optional key on a person's role record.

**Nothing reads a branch for routing, pools, lists or scope this week** (U2a does). Routing, routingBasis, DoA, pools and every list are byte-identical with and without a branch.

**Branch, block, handoff.** Branch `claude/ubi-u1-f-org-hierarchy`. Block `390`–`399` on every service. Handoff `docs/handoff/u1-lane-f.md`. The diff touches helix-common, so build with `clean`.

**Migrations.** `ls` both lines of each service first. The floors are origination V106.310 and counterparty V109.301.
- origination `V106.390__loan_application_branch_code.sql`: `ALTER TABLE loan_applications ADD COLUMN branch_code varchar(32)`, nullable (`LoanApplication.java:23` `@Table`). The field goes after `sourceChannel` (`:83`).
- counterparty `V109.390__counterparty_home_branch.sql`: `ALTER TABLE counterparties ADD COLUMN home_branch_code varchar(32)`, nullable (`Counterparty.java:30`). The field goes after `rmId` (`:121`).
- Each has a PostgreSQL twin in `db/migration-postgres/` with the identical version and description (`text` for varchar).
- Both columns are nullable, so no default is needed. `check_migration_parity.py` must pass.
- One rows-present proof (the `e2e_flyway_migration` pattern): a store built at the floor and populated first boots with the new column, every row is unchanged, and the column is null.

**What this lane builds on** (verified at `aa72df5f` and re-read on `product/base` at `16ad25b8`. The six relabel commits changed no line count in code; PR #53's `08ebe0d1`, under them, added one `run_regression.py` entry at `:249`, so the `SUITES` lines after `:248` are one later than at `aa72df5f`, and the numbers here are the `16ad25b8` ones. Re-check each one verbatim at `<cut>`):
- **`USER_HIERARCHY`** is the only hierarchy today (`MasterSeeder.java:184-193`).
- **`MasterController.java`:**
  - the `@Autowired(required = false)` field pairs end with `reportSchedules` (`:66-67`), `language` (`:68-69`) and `security` (`:70-71`);
  - `gate()` ends with `CbsEndpointPolicy.validate` (`:155`), then `}` (`:156`).
- **`ProtectedAction.java`:** the last constant is `ISLAMIC_TERM_CONFIRM("islamic-term-confirm", Set.of("CREDIT_OFFICER", "CREDIT_HEAD"));` (`:461`).
- **FIELD_POLICY `enforceRecord`:**
  - callers: origination `OriginationController.java:58`, `:84`; counterparty `CounterpartyController.java:55`;
  - channel intake also calls it: origination `ChannelIntakeService.java:941`, counterparty `ChannelIntakeService.java:177`.
  - The create requests are records: origination `dto/Dtos.java:15` `CreateApplicationRequest`, built with `new` at `intake/ChannelIntakeService.java:247` and `service/IpNoteService.java:262`; counterparty `dto/Dtos.java:17` `CreateCounterpartyRequest`, built with `new` nowhere.
  - `FieldPolicyService.enforce` (helix-common `fieldpolicy/FieldPolicyService.java:101`) loops over the record's own field specs only, so a request component the record does not list carries no rule. `enforceRecord` (`:149`, `:158`) reads every record component into that map.
- **Frontend:**
  - catalogue `USER_HIERARCHY` at `Masters.tsx:118`;
  - `api.ts` `// ---- Theme L: API platform ----` at `:4748`;
  - `PolicyField` and `EntityPicker` in `ui.tsx`.

**Priority and cut lines.**
- **Tier 1 (must):** the masters, the migrations and the create fields, with the suite.
- **Tier 2 (must):** the reassign gate.
- **Tier 3:** ACTOR_ROLE `orgUnit` and the frontend pickers. Cut the pickers first; the fields stay API-only.

### Items

1. **`ORG_STRUCTURE/DEFAULT`.**
   - It holds the ordered levels `[{code, label}]`. The shipped levels are HO / ZONE / REGION / BRANCH, with English labels "Head office", "Zone", "Region" and "Branch".
   - Labels reach the screen through `term()`, so a bank renames them with NOMENCLATURE. Its own level names are data.
2. **`ORG_UNIT/<code>`.**
   - Payload `{code, level, parent, name, active}`.
   - **The rules:**
     - one root, at the first level;
     - `parent` ACTIVE and exactly one level up;
     - no cycle;
     - a unit with active children cannot be retired;
     - `code` equals the record key.
   - **Two validators:**
     - helix-common `com.helix.common.org.OrgStructurePolicy` (static, payload rules);
     - a config bean `config-service/.../service/OrgStructureValidator.java` (rules that read other records), field pair after the `reportSchedules` pair (`:66-67`).
   - Both are called in `gate()` after `CbsEndpointPolicy.validate` (`:155`).
   - Seeded by `config-service/.../seed/OrgStructureSeeder.java` `@Order(37)`: the levels and one HO unit, illustrative, active. Declare both in `config/base-posture/in-force.d/u1-f.json`.
   - Catalogue entries after `USER_HIERARCHY` (`Masters.tsx:118`).
3. **Branch on the application and the counterparty.**
   - `branchCode` on `CreateApplicationRequest` and `homeBranchCode` on `CreateCounterpartyRequest`, as new record components. Update the 2 origination call sites (`ChannelIntakeService.java:247`, `IpNoteService.java:262`); both pass null, and channel intake is byte-identical.
   - The field goes through FIELD_POLICY (`ORIGINATION_APPLICATION`, `COUNTERPARTY_ONBOARDING`) via `enforceRecord`. The seeded lists (`MasterSeeder.java:157-176`) do not name it, and seeds are absent-only, so existing installs keep their list. As read above, an unlisted field carries no rule; assert it in the suite (a create with and without the field passes the shipped policy), and do not edit `MasterSeeder.java`. These are the only new FIELD_POLICY create fields in U1.
   - When given, the code must be an ACTIVE BRANCH-level `ORG_UNIT`, read strictly through `ConfigMasterClient`. Unknown, inactive or another level is 400; config unreachable is 502. Null is allowed.
4. **The branch reassign gate.**
   - `POST /origination/api/applications/{ref}/branch {branchCode, reason}` and `POST /counterparty/api/counterparties/{id}/home-branch {branchCode, reason}`.
   - The caller must be a person holding `ORG_BRANCH_REASSIGN("org-branch-reassign", Set.of("CREDIT_HEAD", "RM_HEAD"))`, appended after `ISLAMIC_TERM_CONFIRM` (`:461`, whose `;` becomes `,`), with a javadoc line.
   - **Refusals:** no X-Actor 400; no reason 400; a non-person KIND 403 `forbiddenAutonomy`; a missing role 403.
   - **Locking.** `KeyedLock("org-branch", ref)`, registered with `KeyedLock.register`, as the first statement of the transaction. Add its row to `docs/DEPLOYMENT-HA-DR.md` §4.
   - **Audit.** Audited HUMAN with the old and new codes. The RM of record is unaffected.
5. **ACTOR_ROLE `orgUnit`.**
   - An optional payload key. When present, the config bean validates that it names an ACTIVE unit.
   - `ActorDirectory` exposes it (`orgUnit(actor)`). Nothing reads it this week.
6. **Frontend.**
   - A client in `api.ts` immediately before `// ---- Theme L: API platform ----` (`:4748`).
   - A branch `EntityPicker` through `PolicyField` on the new-deal and counterparty forms.
   - Level labels through `term()`.

**Suite `scripts/e2e_org_hierarchy.py`,** after `e2e_rm_reassignment` (`:145`). It asserts:
- every validator refusal, plus the seeded payloads re-submitted (accepted);
- 400 for an unknown, inactive or non-BRANCH code on create;
- null accepted;
- the person-only reassign with a reason, and 403 otherwise (a role-less person; a SERVICE-kind principal);
- routing, routingBasis, DoA, pools and the deal / counterparty lists byte-identical with and without a branch;
- the rows-present migration proof.

`e2e_field_policy_forms` and `frontend/e2e/nomenclature_ui.mjs` must still pass unmodified.

**Shared files: lane f's anchors.**
- `MasterController.java`: the field pair after `:66-67`; gate after `:155`.
- `ProtectedAction.java`: after `:461` (lane f only).
- `Masters.tsx` after `:118`.
- `api.ts` before `:4748`.
- `run_regression.py` after `:145`.

**Do NOT edit:** `MasterSeeder.java` (the USER_HIERARCHY seed stays), `FieldPolicyService` beyond what the new field needs (state any change), routing / DoA / workflow code, any report dataset.

**Mutation proofs:**
- drop the level check (a REGION code is accepted as a branch);
- drop the person-kind check (a SERVICE principal reassigns).

**Proposed CLAUDE.md text:** one bullet after "Only the deal's own RM withdraws it". It covers the org units, the branch fields and the reassign gate.
