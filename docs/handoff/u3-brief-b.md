# Fast build, week U3, lane b: brief

Read `docs/handoff/u3-brief-common.md` first, including the lane-b addendum at its end. Its rules bind this lane, and so do the rules it carries forward from `u2-brief-common.md`. Where this brief and the common brief differ, the section **Differences from the common brief** below says so and why. On those points this brief wins, because the common brief was written before U2 lane a merged and said lane b "starts later with its own brief" (`u3-brief-common.md:10`). The U4 lanes run beside this one from the same `<cut>`: read the co-edited-files table of `docs/handoff/u4-brief-common.md` too (no U4 lane edits a file at one of lane b's anchors; the nearest are U4 lane f's `run_regression.py` entries at `:156-157`).

**Lane b: unit-scoped reads.** Beside the two read scopes the platform has today (`-bankwide`: every row; `-own-book`: the counterparties whose RM of record is the reader), it adds a third: **`-own-unit`**. This is the rows of the deals booked in the reader's org unit or any unit under it. It covers four read surfaces:
- **Report datasets** (portfolio `reports/`): every `DatasetSpec.scoped` dataset, U2a's three `_BY_ORG` rollups included, admits a row by the reader's unit.
- **The decision memory** (F2): search, entries, related, precedents, analytics and questions all run over the unit's entries.
- **Book next-best-action** (F4): a new read-only **unit book** scores the active obligors whose home branch is in the unit. TAKEN / DISMISSED stay with the RM of record or an RM head, as today.
- **The deal list:** a new additive read lists the applications booked in the unit, and the Deals page gets an opt-in "My unit" view. The existing list is byte-identical.

**How the unit is read.** A person's unit is their ACTOR_ROLE `orgUnit` (U1 lane f), read strictly. A deal's unit is its APPLICATION's `branchCode`, placed through U2a's `OrgPlacement.placementOf` against `OrgUnits.snapshotStrict()`. These are read live on every request, so a branch reassignment or an ACTOR_ROLE change moves the scope at once. The rule for each kind of row:
- A deal-level row is judged by the deal's own branch, never by the counterparty's home branch. This is the U2a routing rule.
- A counterparty-level row (a relationship closure, an opportunity, a report row that names only a counterparty) is judged by the counterparty's `homeBranchCode`.
- An unplaced deal (no branch, a retired branch, a broken chain) is in no unit's scope.

**Scope is RBAC, never a name rule.** Each surface gets its own new ProtectedAction, shipped with **no role**. A bank grants it through the `ACTION_ROLE` master (maker-checker, ACCESS_ADMIN maker ≠ checker). As shipped, no one holds an own-unit scope, so every existing read answers exactly as on `<cut>`. Three more rules:
- An entry outside the scope is a 404 and is never counted.
- An org read outage is 502 `UNIT_SCOPE_UNAVAILABLE`, never an empty list.
- A null from the RBAC directory under the fail-open posture is 503. This is the common brief's rule (`u3-brief-common.md:88`).

**No figure moves.** Every surface is read-only. The lane writes:
- no rating, price, capital, ECL, exposure, routing, decision, limit, covenant, proposal or application status;
- no master record, apart from the four ACTION_ROLE seeds that the existing `MasterSeeder` loop writes for every ProtectedAction;
- no migration.

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u3-b-unit-reads`, cut from `<cut>`. `<cut>` is `product/base` with U2 lane a merged. This brief was measured on `cd91fc72` ("Week U2 lane a: org placement in routing and org rollups"); re-check every anchor verbatim at `<cut>`.
- **Services:** helix-common (one new class, four enum constants), portfolio, decision and origination. config-service and counterparty-service get no source edit.
  - config-service seeds the four new ACTION_ROLE records only because it embeds helix-common. It needs `mvn -DskipTests clean package` (see the CLAUDE.md footgun on helix-common changes).
  - counterparty-service is read only, through `GET /api/counterparties` (`rmId`, `homeBranchCode`).
- **Migration block 470–479:** portfolio `V1.470`–`V1.479`, plus decision `V99.8.470`–`479` and origination `V106.470`–`479` in their forms. **None is expected** (Decision D1). Every block is stated unused in the handoff, and is lost.
- **Config seeder:** `@Order(45)` is reserved for this lane and **unused**. No seeder is added: the ACTION_ROLE records come from `MasterSeeder.java:949-953`.
- **Suite:** `e2e_unit_scoped_reads`, registered directly after `e2e_org_rollups` (`run_regression.py:148`).
- **Handoff:** `docs/handoff/u3-lane-b.md`.
- **Depends on:** U2 lane a, merged on the cut (`OrgUnits`, `OrgPlacement`, `OrgRollupDatasets`, `ReportSourceClient.orgSnapshot`), and U1 lane f (ACTOR_ROLE `orgUnit`, `branchCode`, `homeBranchCode`, the branch reassignment gate). It depends on no U3 lane's code, and no U3 lane depends on it. U5 lane e (the dashboard designer) consumes this lane's report scope.

## Differences from the common brief

1. **The cut.** Lanes a, c, d, e and f were cut from `669c599a`, before U2a merged. Lane b is cut from `<cut>`, which includes U2a. Between the two, `git diff --stat 669c599a cd91fc72` touches only the following among lane b's shared files:
   - `scripts/run_regression.py` (+2 lines: `e2e_org_routing` and `e2e_org_rollups` after `e2e_org_hierarchy`, so every common-brief anchor below `:146` is +2 here);
   - `ReportSourceClient.java` (+24, `orgSnapshot`);
   - `ThemeMDatasets.java`;
   - the new `OrgRollupDatasets.java`.

   The anchors in `api.ts`, `Deals.tsx`, `Opportunities.tsx`, `ProtectedAction.java`, `docs/INTEGRATIONS.md` and `CLAUDE.md` are the same line numbers the other U3 lanes quote.
2. **U2a's files are on the cut, not beside it.** The common brief lists U2a's files as "read them, never edit them" (`:114-124`), because U2a was running. For lane b they are merged code:
   - Lane b **consumes** `OrgUnits`, `OrgPlacement`, `OrgStructurePolicy`, `ReportSourceClient.orgSnapshot` and the `DoaOrgPlacement` pattern, and edits none of them.
   - It edits `ThemeMDatasets.java` only in Tier 3, at one line (`:91`, the `USERS_SLA` scope rule).
   - It never edits `DealSelector`, `DoaRouter`, `StageWhen`, the workflow pool code, `DoaMatrixValidator`, the amendment services, `DecisionService.java` or `OrgStructureValidator.java`.
3. **Floors.** U2a added no migration (its handoff: "Migrations: none (400-409 unused)"). The floors at the cut are therefore those of `u3-brief-common.md:48`, re-measured on both lines at `cd91fc72`: portfolio `V1.281`, decision `V99.8.450`, origination `V106.390`, config `V2.290`, counterparty `V109.390`, workflow `V1.310`. The common brief's "U2 lane a adds workflow `V1.400`" did not happen. Block 470–479 sorts above every one of those floors and below lanes c–f's blocks; with no migration that ordering is moot.
4. **Lane b adds ProtectedActions.** The common brief says "No other U3 or U2 lane adds an action this week" (`:161`). Lane b adds up to four (item 1), at a **different anchor**: the enum's END, after `ORG_BRANCH_REASSIGN(...)` (`ProtectedAction.java:478`), never next to lane d's `AA_CONSENT_MANAGE` after `EXTERNAL_DATA_QUOTA_OVERRIDE` (`:306`). The two hunks are 170 lines apart.
5. **Lane b's ground.** The common brief reserved for lane b the portfolio `reports/` readers, `ReportScopeResolver.java`, `ScopeRule.java`, `DecisionMemoryScope.java`, the scope code in `OpportunityService.java` and origination's deal-list reads (`:134`).
   - Lane b edits the first four.
   - It does **not** edit `OpportunityService.java` at all. The unit book is a new class in the same package that calls the package-private `score(...)` (`:236`) and `actionView(...)` (`:654`), so lane c's four hunks and its `knownGstins` statement after the `:725-728` loop meet no lane b line there. The "expect a textual merge" risk in lane c's brief does not arise.
   - It does not edit `OriginationController.java`: the deal-list read is a new controller.
6. **The PR.** Lane b may land in the same PR as the other U3 lanes or in a later one (`u3-brief-common.md:326`). With no migration and no seeder order, nothing in lane b depends on which.
7. **The integrator's merge order** (d, e, c, a, f, `:301`) is unchanged. Lane b merges last if it is ready, after f.

## What exists already

Every file:line below was opened on `cd91fc72`. Re-check each one verbatim at `<cut>`.

- **Floors (both lines, `db/migration` and `db/migration-postgres`, equal):**

  | Service | Floor | Lane b block |
  |---|---|---|
  | portfolio | `V1.281` | `V1.470`–`V1.479` (unused) |
  | decision | `V99.8.450` | `V99.8.470`–`V99.8.479` (unused) |
  | origination | `V106.390` | `V106.470`–`V106.479` (unused) |
  | config, counterparty, workflow | `V2.290`, `V109.390`, `V1.310` | none |

- **Config seeder orders in use:** 20–37, 40, 42, 43, 60 (`grep -rhoE '@Order\([0-9]+\)' config-service/src/main/java`). 45 is free and reserved for lane b; lanes a–f claim 44, 46–49.

- **The person's unit (U1f).**
  - `ActorDirectory.orgUnit(actor)` (`ActorDirectory.java:159-174`) returns the ACTOR_ROLE payload's `orgUnit`. It returns `null` when the record names none **and** when the directory is unreadable under fail-open (fail-closed throws 403). That null is ambiguous.
  - `recordKeysNaming(actor)` (`:183-201`) returns `null` only on that outage, and a (possibly empty) list otherwise. Lane b uses it to tell "names no unit" from "could not read" (item 2).
  - The records come from one cached snapshot with a TTL, served stale on a failed refresh (`records()`, `:623-653`). Two calls in one request read the same snapshot unless the TTL expires between them.
  - `principalKind(actor)` (`:210`).
  - U2a's `OrgUnits.actorUnit(actor)` (`OrgUnits.java:82-85`) follows the same posture, so it is not strict either.
- **The org masters and placement (U2a).**
  - `OrgUnits.snapshotStrict()` (`OrgUnits.java:57-71`) reads `ORG_STRUCTURE/DEFAULT` and the `ORG_UNIT` records live, with no cache. It is 502 `ORG_UNITS_UNAVAILABLE` (`:37`) on either failure.
  - `Snapshot(levels, units)` (`:40-45`) keeps a retired unit's payload, so a consumer applies `OrgStructurePolicy.unitActive` (`OrgStructurePolicy.java:181`).
  - `OrgPlacement.placementOf(branchCode, snapshot)` (`OrgPlacement.java:48-83`) answers PLACED with the chain from branch to root only when the branch and every ancestor are ACTIVE and one level apart, else NOT_STATED (`NO_BRANCH` / `BRANCH_NOT_ACTIVE` / `NOT_A_BRANCH` / `CHAIN_BROKEN`).
  - The bean pattern for a strict deal placement is decision's `DoaOrgPlacement` (`DoaOrgPlacement.java:28-88`): `ObjectProvider<OrgUnits>`, 502 with the reason, 404 passed through.
- **Report scopes (Theme M).**
  - `ReportScope(kind, actor, counterpartyRefs, applicationRefs)` has `BANKWIDE` / `OWN_BOOK` (`ReportScope.java`).
  - `ReportScopeResolver.resolve` (`ReportScopeResolver.java:31-66`): X-Actor 400; no directory or null roles 403; bankwide first (with `requireStepUp`); otherwise own-book or 403 naming both actions. The own-book sets come from `sources.list("Own-book scope", "counterparty", "/api/counterparties")` filtered by `rmId` (`:53-58`) and then `/api/applications` filtered by those counterparties (`:59-64`).
  - `ScopeRule.admits` (`ScopeRule.java:14-29`) admits a row when ANY application-ref, counterparty-ref or actor field matches.
  - `DatasetSpec.read` (`DatasetSpec.java:45-53`) resolves the scope BEFORE any source is read and narrows the rows before filter and count.
  - `ReadContext` resolves lazily, so an unscoped (legacy) dataset never resolves a scope.
  - `ReportSourceClient.list` (`ReportSourceClient.java:83-91`) is strict (502 naming the dataset and service). `orgSnapshot(dataset)` (`:65-79`) is 502 "… is unavailable: … Refusing to report zero rows."
  - `ReportEngine` stamps the scope kind on the result and in the `REPORT_EXECUTED` detail (`ReportEngine.java:144-160`, `"scope", sc == null ? "UNSCOPED" : sc.kind()`).
  - `ReportsController.rows`:
    - `:217-262`: REPORT_DATASET_EXPORT or REPORT_RUN, step-up;
    - `:242-245`: an unscoped dataset is refused to every reader who is not BANKWIDE;
    - `:261`: `out.put("scope", scope.kind())`.
- **The scoped datasets and their rules** (`ThemeMDatasets.java`):
  - `byDeal` (`:59`, `applicationReference` + `counterpartyRef`);
  - TASKS_SLA (`:76`, `subjectRef` + actor `assignee`);
  - TASKS_BY_ORG (`:87`);
  - USERS_SLA (`:91`, actor `assignee` only);
  - MER (`:182`, + actor `owner`);
  - DECISIONS (`:221`, + `routedBy` / `decidedBy`);
  - DECISIONS_BY_ORG (`:232`);
  - COMPLIANCE_RULE_EVENTS (`:238`, + `counterpartyRef`, actor `actor`);
  - AUTO_DECISIONS (`:293`).

  U2a's rollups are scoped on the base rules (`OrgRollupDatasets.java:52`, `:68`, `:90`); they place a row by `app.get("branchCode")` (`:141`, `putOrg` `:146-166`). The four legacy datasets (`EXPOSURE_BOOK`, `RAROC_TRACKING`, `RATING_BOOK`, `EWS_SIGNALS`) use `DatasetSpec.of` (`DatasetRegistry.java:71`, `:121`, `:153`, `:206`) and stay bankwide-only on `/rows`.
- **Decision memory scope (F2).**
  - `DecisionMemoryScope.resolve` (`DecisionMemoryScope.java:86-133`): BANK_WIDE if the roles reach `decision-memory-bankwide` (`:96-104`); 403 if they reach neither (`:105-110`); otherwise OWN_BOOK. Under a fail-open directory outage (`held == null`) it takes the narrowest scope, OWN_BOOK. The own-book counterparty read is FAIL-SOFT: an unreadable book narrows to "what you routed, decided or voted on" with `bookReason` (`:111-133`).
  - `Scope.admits` (`:53-61`): book counterparty, or the reader as routedBy / decidedBy / voter. `holdsCounterparty` (`:63-65`). `view()` (`:67-79`).
  - Consumers (`DecisionMemoryService.java`):
    - `pool` `:106` / `:117`;
    - `status` `:154-174` (`entriesInScope`);
    - entry `:298-308` (404 "within your scope");
    - `related` `:404-418` (403 when the start is outside the book) and `:450`;
    - precedents `:508-542` (`shownInScope`).

    The answer service records `scope.level` (`DecisionMemoryAnswerService.java:203-206`, `:327`) in a `varchar(20)` column (`DecisionMemoryAnswer.java:51-52`), which `OWN_UNIT` fits.
  - Reads use `IntelReadClient` (`IntelReadClient.java:33` `Upstream { COUNTERPARTY, ORIGINATION, … }`, never throws, `:72-87`).
- **F4 opportunities.**
  - `OpportunityService`:
    - `reader` requires `OPPORTUNITY_ACT` (`:148-155`);
    - `targetRm` allows self, or any RM for an `RM_HEAD` (`BOOK_OVERSIGHT_ROLE`, `:62`, `:157-169`);
    - `book` (`:173-233`) reads `/api/counterparties`, keeps ACTIVE OBLIGORs whose `rmId` is the target, scores each with `score(c, policy, watch)` (package-private, `:236`), adds `latestAction` via `actionView` (static package-private, `:654`) and states `STATEMENT` (`:59-60`);
    - `policy()` is public (`:131`).
  - `OpportunityController` is `@RequestMapping("/api/opportunities")` (`:23`), `GET /book` (`:37-41`).
- **The deal list.**
  - `GET /origination/api/applications` (`OriginationController.java:141-149`) is unscoped and needs no X-Actor. Services read it (portfolio `ReportSourceClient`, the decision readers), and so does every screen through `useDeals()` (`frontend/src/ui.tsx:2736-2739`; `case-state.ts:213`, `:278`; `case-frame.tsx:228`, `:616`; `Deals.tsx:27`).
  - Literal sub-paths sit beside `{reference}` already (`/by-counterparty/{counterpartyRef}`, `:151-154`; `/{reference}`, `:156-159`).
- **The ProtectedActions** (`ProtectedAction.java`):
  - `REPORT_RUN` (`:59-61`, every reporting role);
  - `REPORT_DATASET_BANKWIDE` (`:70-72`, includes RM_HEAD);
  - `REPORT_DATASET_OWN_BOOK` (`:74`, RM);
  - `DECISION_MEMORY_BANKWIDE` (`:261-263`, includes RM_HEAD);
  - `DECISION_MEMORY_OWN_BOOK` (`:270`, RM);
  - `OPPORTUNITY_ACT` (`:286`, RM, RM_HEAD);
  - an EMPTY role set precedent, `APPLICATION_LIFECYCLE("application-lifecycle", Set.of())` (`:168`);
  - the enum's last constant, `ORG_BRANCH_REASSIGN("org-branch-reassign", Set.of("CREDIT_HEAD", "RM_HEAD"));` (`:478`).

  `allowedRolesFor` (`ActorDirectory.java:343-357`) uses a NON-EMPTY ACTION_ROLE list, else the enum's set. So an ACTION_ROLE record holding `roles: []` falls back to the enum's empty set: nobody.
- **The ACTION_ROLE seed and the base posture.**
  - `MasterSeeder.java:949-953` seeds one ACTION_ROLE per `ProtectedAction.values()`, byte-identical to the enum.
  - `e2e_base_posture.master_class` (`:131-135`, `OFF_KEYS` `:65`) classes such a record IN_FORCE (no off key), so every new one needs an entry in `config/base-posture/in-force.d/` (format: `u1-f.json`, which declares `ACTION_ROLE/org-branch-reassign`).
  - `u1-a.json:24` declares `application-lifecycle`: an empty-role action is declared too.
- **The UI.**
  - `ReportBuilder.tsx:324` prints the scope ("your own book" / "bank-wide" / the raw kind).
  - `DecisionMemory.tsx:29-33` `ScopeNotice` titles BANK_WIDE / "your book only".
  - `Opportunities.tsx`: the `Tabs` at `:221`, the renders at `:223-225`, the imports at `:11-18`.
  - `Deals.tsx`:
    - `channelFilter` `:57`;
    - the rows pipeline `:58-64` (`byCp` `:58-61`, `rows` `:62-64`);
    - the `PageHeader` actions `:145-149`;
    - the channel `Notice` `:163-167`;
    - the table `:173`;
    - the `../ui` import `:4-8` (it holds neither `useAsync` nor `RefusalNotice`; both are exported by `ui.tsx`, `useAsync` at `:419`, `RefusalNotice` at `:2971`);
    - it imports `useBranchLabel` from `../org-branch` (`:13`).
  - `api.ts`: `opportunities.book` (`:791`), `origination.list` (`:929`).
- **Suite precedents.**
  - `e2e_org_hierarchy.py`: `unit()` `:141`, `seed_actor(key, roles, kind, org_unit)` `:160`, `free_port` `:247`, `class Private` `:258`.
  - `e2e_org_rollups.py`:
    - its tree and cleanup `:135-143`;
    - `cp_body(tag, rm, home)` / `deal(tag, amount, branch, home, …)` `:97-114`;
    - the dead-org private portfolio `:341-368`, which kills only the org read and leaves the directory live.
  - `_knowledge_harness.py`: `seed_actor` `:98`, `invalidate_rbac` `:106`, `make_cp` `:128`, `make_deal` `:142`, `route_and_decide` `:182`, `figures_of_record` `:199`.
  - `e2e_decision_memory.py:63-110` (three decided deals, the scope checks).
- **Regression anchors** (`run_regression.py`):
  - `e2e_org_hierarchy` `:146`;
  - `e2e_org_routing` `:147`;
  - `e2e_org_rollups` `:148`;
  - `e2e_decision_memory` `:275`;
  - `e2e_rm_opportunities` `:278`;
  - `e2e_reporting_exports` `:300`;
  - `e2e_lifecycle_rekyc` `:338`, LAST (asserted at `:384`).

## Priority and cut lines

- **Tier 1 (must ship):**
  - item 1: `UnitScope` and the action pattern;
  - item 2: the strict reader-unit read;
  - item 3: report datasets OWN_UNIT;
  - item 4: decision memory OWN_UNIT;
  - item 5: the two scope statements in the UI;
  - item 6: `e2e_unit_scoped_reads` sections A–F;
  - item 7: docs and handoff.
- **Tier 2:**
  - item 8: the deal-list read and the Deals "My unit" view, with suite section G;
  - item 9: the F4 unit book and its tab, with suite section H.

  Each ships or is cut on its own.
- **Tier 3 (cut first):**
  - item 10: person rows (`USERS_SLA`) placed by the person's ACTOR_ROLE unit, with suite section I.
- **Never** leave a switch ON without its safety net, and never ship an action whose reader was cut. Each own-unit ProtectedAction is added by the item that reads it. If item 8 is cut, `DEAL_LIST_OWN_UNIT` is not added, nor its base-posture line; likewise item 9 and `OPPORTUNITY_OWN_UNIT`. Every action ships with no role, so nothing is ON as shipped.

## Items

### Tier 1

1. **The unit scope primitive** (new helix-common `com.helix.common.org.UnitScope`; a NEW file beside U2a's, which stay unedited; needs a `clean` build).
   - **Pure part.**
     - `UnitScope.of(Reader reader, OrgUnits.Snapshot snapshot)` holds the reader's unit and the snapshot.
     - `admitsBranch(String branchCode)` is true only when `OrgPlacement.placementOf(branchCode, snapshot)` is PLACED and its chain contains the reader's unit code. It is memoised per branch code within one request, never across requests.
     - `admitsUnit(String unitCode)` (Tier 3) walks `parent` links from `unitCode` with `unitActive` and the level-step check `placementOf` uses, and is true when the walk meets the reader's unit.
     - `view()` returns `{level: "OWN_UNIT", unit, unitLevel, unitName, statement}`.
   - **The reader record:** `Reader(actor, unit, unitLevel, unitName)`.
   - **Codes** (constants on the class; the message of each refusal begins with its code):
     - `UNIT_SCOPE_UNAVAILABLE` (502): the org masters, the application list or the counterparty list could not be read;
     - `UNIT_SCOPE_DIRECTORY_UNREADABLE` (503): item 2's ambiguous null;
     - `UNIT_NOT_STATED` (403): the reader's ACTOR_ROLE names no `orgUnit`;
     - `UNIT_NOT_ACTIVE` (403): the unit it names is not an ACTIVE unit in the snapshot;
     - `UNIT_SCOPE_PERSON_ONLY` (403): a principal whose kind is not HUMAN.
     - Every 403 here is `ApiException.forbiddenAutonomy(...)`, as `ReportScopeResolver` and `DecisionMemoryScope` already refuse; the 503 is `new ApiException(HttpStatus.SERVICE_UNAVAILABLE, …)` and the 502 `new ApiException(HttpStatus.BAD_GATEWAY, …)`, each message beginning with its code. The reader's unit code is compared after `OrgStructurePolicy.normaliseCode` (`:186`), as `OrgPlacement` normalises a branch code; harmless, since the ACTOR_ROLE validator already demands capitals.
   - **A unit at the root** (the HO unit) admits every PLACED deal and no unplaced one. The statement says so ("every deal booked at a branch; a deal with no branch is in no unit"). It is not bank-wide, and its `level` stays `OWN_UNIT`.
   - **The action pattern.** Each surface's action is added by its item, after `ORG_BRANCH_REASSIGN(...)` (`ProtectedAction.java:478`; its `;` becomes `,`), in this order: `REPORT_DATASET_OWN_UNIT("report-dataset-own-unit", Set.of())`, `DECISION_MEMORY_OWN_UNIT("decision-memory-own-unit", Set.of())`, then Tier 2's `DEAL_LIST_OWN_UNIT("deal-list-own-unit", Set.of())` and `OPPORTUNITY_OWN_UNIT("opportunity-own-unit", Set.of())`.
     - Each carries a javadoc in the style of `:168`: "EMPTY as shipped: no role holds it until a bank grants it through ACTION_ROLE (maker-checker); a person only; read through `UnitScope`".
     - `MasterSeeder`'s loop seeds each as `ACTION_ROLE/<key>` `{roles: [], description}`, with no seeder edit.
     - Each needs one line in the NEW `config/base-posture/in-force.d/u3-b.json` (`helix.base-posture/1`, `lane: "u3-b"`): `{"kind": "master", "type": "ACTION_ROLE", "key": "<key>", "reason": "The own-unit read scope's action; shipped with no role (nobody holds it) until a bank grants it through ACTION_ROLE maker-checker. Read-only; it moves no figure."}`.
   - **No lock** (read-only). **No migration.** **No new HTTP client:** every read below uses an existing named client (`docs/HTTP-CLIENT-INVENTORY.md` unchanged, `--check` green).

2. **The strict reader-unit read** (`UnitScope.resolveReader(ActorDirectory d, String actor, ProtectedAction action, OrgUnits.Snapshot snapshot)`, static, in the same new class; no `ActorDirectory` edit).
   - Called only after the caller has read `rolesFor(actor)` NON-null and found the roles reach `action` through `allowedRolesFor(action)`.
   - **Refusals:**
     - **Not a person.** `d.principalKind(actor)` is not HUMAN → `UNIT_SCOPE_PERSON_ONLY`. A `null` kind is the fail-open outage (`ActorDirectory.java:213-214`: the roles could not be read), never "not a person": it is 503 `UNIT_SCOPE_DIRECTORY_UNREADABLE`, like the unit read below.
     - **The unit read.** `d.orgUnit(actor)`. When it is null, call `d.recordKeysNaming(actor)`. If THAT is null, the directory is unreadable under fail-open → 503 `UNIT_SCOPE_DIRECTORY_UNREADABLE` ("…; nothing was shown or counted"). If it is not null, the record names no unit → `UNIT_NOT_STATED`, naming the ACTOR_ROLE `orgUnit` field and the master to set it in.
     - **The unit itself.** `snapshot.units().get(unit)` is absent or not `unitActive` → `UNIT_NOT_ACTIVE`, naming the code.
   - **Step-up.** `d.requireStepUp(actor, action)`, as the other two scopes do.
   - **The fallback (Decision D4).** When the reader ALSO reaches the surface's own-book action, item 2's `UNIT_NOT_STATED` / `UNIT_NOT_ACTIVE` do not refuse. The caller falls back to OWN_BOOK exactly as today and adds a one-sentence `unitNote` (for example "You hold report-dataset-own-unit, but your ACTOR_ROLE names no org unit, so your own book is shown"). The 503 and the person-only refusal never fall back.

3. **Report datasets: OWN_UNIT** (portfolio `reports/`: `ReportScope.java`, `ReportScopeResolver.java`, `ScopeRule.java`; `ReportEngine.java`; `api/ReportsController.java`).
   - **`ReportScope`** gains `OWN_UNIT` and four components: `unit` (a `UnitScope.view()`-shaped map, or null), `unitApplicationRefs` and `unitCounterpartyRefs` (sets), and `note` (nullable). The two existing construction sites (`ReportScopeResolver.java:45`, `:65`) pass empty sets and nulls. `bankwide()` is unchanged.
   - **`ReportScopeResolver.resolve` order:** BANKWIDE (unchanged, first) → OWN_UNIT when the roles reach `REPORT_DATASET_OWN_UNIT` and item 2 passes → OWN_BOOK (unchanged) → 403.
     - **The 403 text** now names three actions. This is a changed output: the text only, with the status and the condition unchanged (Decision D9).
     - **For OWN_UNIT:**
       - the snapshot is `sources.orgSnapshot("Own-unit scope")`;
       - `unitApplicationRefs` = the references of `sources.list("Own-unit scope", "origination", "/api/applications")` whose `branchCode` the scope admits;
       - `unitCounterpartyRefs` = the references of `sources.list("Own-unit scope", "counterparty", "/api/counterparties")` whose `homeBranchCode` it admits.

       Each read is strict. An outage is the client's 502, and its text is prefixed `UNIT_SCOPE_UNAVAILABLE`.
     - **The union (Decision D3).** If the reader also reaches `REPORT_DATASET_OWN_BOOK`, the same counterparty and application lists give the existing own-book sets, so no second read is made.
   - **`ScopeRule.admits(row, scope)`** for OWN_UNIT admits when:
     - (a) the row carries a value in ANY `applicationRefFields` field: it is admitted when that value is in `unitApplicationRefs`, and the counterparty rule is then NOT applied (a deal-level row is judged by its deal); or
     - (b) the row carries no application value: it is admitted when a `counterpartyRefFields` value is in `unitCounterpartyRefs`; or
     - (c) the existing own-book rule over the own-book sets (empty unless held); or
     - (d) an `actorFields` value is the reader.

     BANKWIDE and OWN_BOOK take exactly the existing code path, unchanged.
   - **Consequences, stated in `docs/UNIT-SCOPED-READS.md`:**
     - a TASKS_SLA row on a non-application subject is admitted only by (d);
     - USERS_SLA admits only the reader's own row until item 10;
     - the `_BY_ORG` rollups narrow like their bases.
   - **The result.** It states `scope: "OWN_UNIT"`. The note (the D4 fallback's `unitNote`, which can sit on an OWN_BOOK scope too) reaches BOTH answers, because the scope resolves lazily inside `ds.read(ctx)` and the resolver has no `ReadContext` to warn on:
     - `/run` (`ReportEngine.run`): directly after `ReportScope sc = ctx.resolvedScope();` (`:144`) and before the `ReportResult` is built (`:145`), `if (sc != null && sc.note() != null) warnings.add(sc.note());` — `ctx.warnings()` was already copied into `warnings` at `:143`, so a `ctx.warn` there would be lost.
     - `/rows` (`ReportsController.rows`): directly after `ReportScope scope = ctx.scope();` (`:241`), `if (scope.note() != null) ctx.warn(scope.note());`, so `out.put("warnings", ctx.warnings())` (`:266`) carries it.
     - `ReportEngine` puts `"scopeUnit": <unit code>` in the `REPORT_EXECUTED` detail only for OWN_UNIT (ten pairs, still within `Map.of`'s limit); for the other scopes the `Map.of(...)` call (`:150-160`) stays exactly as it is. The `/run` RESULT carries the kind only (`ReportResult`'s `scope`), so `scopeUnit` is read back from that audit detail, never from the result.
     - `ReportsController.rows` adds `"scopeUnit"` after `"scope"` (`:261`) only for OWN_UNIT.
     - Every other answer is byte-identical.
   - **Unscoped datasets** stay bankwide-only on `/rows` (`:242-245`, unchanged): an OWN_UNIT reader is refused 403 as an OWN_BOOK reader is. `/run` over an unscoped dataset never resolves a scope (unchanged).
   - The Power BI principal is declared SERVICE. It holds BANKWIDE and never reaches OWN_UNIT, and person-only would refuse it anyway.

4. **Decision memory: OWN_UNIT** (decision `DecisionMemoryScope.java`; no `DecisionMemoryService` edit).
   - **The `Scope` record** gains `OWN_UNIT`, `unit` (map or null), `unitApplications`, `unitHomeCounterparties`, `unitDealCounterparties` (sets) and `unitNote`. The two existing constructions (`:101`, `:133`) pass empty sets and nulls.
   - **`resolve` order:** BANK_WIDE (unchanged) → OWN_UNIT when `held != null`, the roles reach `DECISION_MEMORY_OWN_UNIT` and item 2 passes → the existing OWN_BOOK path → 403 naming three actions (changed text, D9).
     - **A fail-open outage** (`held == null`) never reaches OWN_UNIT and keeps today's narrowest OWN_BOOK.
     - **The reads for OWN_UNIT** are STRICT, unlike own-book's fail-soft book (Decision D5). Each read is 502 `UNIT_SCOPE_UNAVAILABLE` naming it. No entry is searched and none is counted. The reads are:
       - the snapshot (`ObjectProvider<OrgUnits>`, `DoaOrgPlacement`'s pattern; absent bean = 502);
       - `reads.get(ORIGINATION, "/api/applications")` for `branchCode`;
       - `reads.get(COUNTERPARTY, "/api/counterparties")` for `homeBranchCode`, plus `rmId` when the reader also holds own-book (the union, D3).
   - **`admits(e)`:**
     - BANK_WIDE unchanged.
     - OWN_UNIT: an entry with an `applicationReference` is admitted when it is in `unitApplications`, and is never judged by its counterparty. An entry without one (a CLOSURE) is admitted when its `counterpartyRef` is in `unitHomeCounterparties`. The three unit sets are built upper-cased and compared upper-cased, as `bookRefs` already are (`:46-80`), so a reference's case never decides a scope.
     - Then, as today, the own-book book (when held) and the routed / decided / voted rule.
   - **`holdsCounterparty`:** unitHome ∪ unitDeal (a counterparty an in-unit deal names) ∪ the own book. `related` still filters every result through `admits` (`:450`), so starting from a counterparty an in-unit deal names shows only in-scope entries.
   - **`view()`.** For OWN_UNIT it adds `unit`, `unitDeals` (= `unitApplications.size()`), `bookCounterparties` when the union applies, and `unitNote`. The statement is "Your unit only: decisions of the deals booked at <unit> and the units under it, relationship closures of counterparties whose home branch is there, and decisions you routed, decided or voted on (decision-memory-own-unit). Other decisions are not searched, not counted and not shown."
   - **Out of scope:** an entry outside the scope is the existing 404 (`:301-302`) and is never counted in `entriesInScope`, `shownInScope`, analytics or retrieval (all go through `admits`). `related` from a counterparty outside `holdsCounterparty` is the existing 403 (`:416-418`), whose text names the level.
   - **The answer service** stores `scope = "OWN_UNIT"` (fits `varchar(20)`; no migration).

5. **Scope statements in the UI** (under the UI contract; no new screen, no raw JSON, text through the existing label points).
   - `ReportBuilder.tsx:324`: `OWN_UNIT` → "your unit (the deals booked in it and below it)". Any `warnings` already render.
   - `DecisionMemory.tsx:29-33` `ScopeNotice`: an `OWN_UNIT` title "Scope · your unit", `kind="warn"`, the server's `statement`, and `unitNote` when present.
   - Lint `--strict` on both files. `browser_smoke` / `ui_contract_sweep` / `ui_chains` run because frontend files change.

6. **`e2e_unit_scoped_reads`** (new `scripts/e2e_unit_scoped_reads.py`, through the gateway plus private boots on OS-assigned ports; imports `e2e_org_hierarchy as H` and `_knowledge_harness as K` as the precedents do).
   - **Fixture.**
     - A tree under the seeded HO: zone `Z1<SUF>` → region `R1<SUF>` → branches `B1<SUF>`, `B2<SUF>`; region `R2<SUF>` → branch `B3<SUF>`; zone `Z2<SUF>` → region `R3<SUF>` → `B4<SUF>`. Retired in reverse in `finally` (`e2e_org_rollups.cleanup`, `:135-143`), but only AFTER every probe's ACTOR_ROLE has been moved off the tree (resubmitted with no `orgUnit`, approved): `OrgStructurePolicy` refuses to retire a unit an ACTIVE ACTOR_ROLE names (U1f), and `e2e_org_rollups`'s own probes carry no `orgUnit`, so its cleanup never met this. The `finally` asserts every probe reads no unit and every tree unit reads inactive; a refusal is a FAIL, never swallowed.
     - Probe identities through ACTOR_ROLE (maker `config.admin`, checker `config.checker`):
       - `unit.z1.<SUF>` (roles `["E2E_UNIT_READER"]`, `orgUnit` Z1);
       - `unit.r1rm.<SUF>` (roles `["RM", "E2E_UNIT_READER"]`, `orgUnit` R1);
       - `unit.none.<SUF>` (roles `["RM", "E2E_UNIT_READER"]`, no `orgUnit`);
       - `unit.only.<SUF>` (roles `["E2E_UNIT_READER"]`, no `orgUnit`);
       - `unit.svc.<SUF>` (declared SERVICE, `["E2E_UNIT_READER"]`, `orgUnit` Z1).
     - Deals by `rm.user` (and one by `unit.r1rm`) at B1, B3 and B4, and one with no branch. Counterparties with home branches B1, B4 and none, including a counterparty homed at B4 whose deal is booked at B1.
     - **Fixture helpers.** `K.make_cp(tag, rm, …)` (`_knowledge_harness.py:128`) takes no home branch and `K.make_deal(cp, …)` (`:142`) no branch, so the suite writes its own `cp_at(tag, rm, home)` and `deal_at(cp, branch, …)`: K's request bodies verbatim plus `homeBranchCode` / `branchCode` (as `e2e_org_rollups.cp_body` `:97` and `deal` `:108`, through `H.app_body(cp, amount, branch=)`), keeping K's rated path (spread, confirm, rate, confirm, capital, pricing) so `K.route_and_decide` (`:182`) works on them unchanged.
     - Three deals decided through `K.route_and_decide` (at B1, B3 and B4). Two relationship closures, each of a SEPARATE counterparty with no deal (`POST /counterparty/api/counterparties/{id}/close {reason}` as `relationship.manager`, as `e2e_lifecycle_rekyc.py:109`): one homed at B1 (must be present for `unit.z1`) and one homed at B4 (must be absent). Never close a counterparty that owns a fixture deal: that would drop it from the unit book's ACTIVE filter (H) and entangle the scope cases.
     - **The index.** After every decide and closure, and before section D, refresh the decision memory with `POST /decision/api/decision-memory/index` as `credit.officer` (timeout 600 s), as `e2e_decision_memory.py` does (`:103`); an entry absent because the index was not rebuilt would pass the "absent" checks vacuously. D asserts the B1 / B3 decisions and the B1 closure ARE present in the BANK_WIDE read first.
     - The decided B4 deal belongs to the B1-HOMED counterparty, so the memory (D) and the reports (C) each meet a deal-level entry whose counterparty IS homed in the unit while the deal is booked outside it; it must be absent (judged by its deal). The B4-homed counterparty with a deal at B1 is the mirror case (present).
     - `before = K.figures_of_record(ref)` for every deal.
   - **A. Shipped posture.**
     - The ACTION_ROLE records `report-dataset-own-unit` and `decision-memory-own-unit` exist with `roles: []` (and, with Tier 2, the other two).
     - The probes resolve as today: `unit.z1` is 403 on both surfaces, but for two different reasons, and the check says which. On the decision memory it is the scope refusal. On reports it is the `report-run` refusal: `unit.z1` holds no reporting role, so the scope resolver is never reached. `unit.r1rm` is OWN_BOOK.
     - `rm.user` OWN_BOOK and `credit.officer` BANKWIDE / BANK_WIDE answers are byte-identical before and after the lane's grants are restored (canonical JSON, a scrubbed timestamp only).
     - `GET /origination/api/applications` is byte-identical before and after EACH read-only block (A, C's reads, D, and G–I when they ship). The suite's own acts — creating its deals, the branch reassignment, the ACTOR_ROLE moves — happen only between blocks, so "the whole suite" is never claimed: the suite itself changes the list.
   - **B. Grants, in this order.** First `report-run` = the enum's roles + `E2E_UNIT_READER` (so `unit.z1` can run reports), approved and the caches invalidated (`K.invalidate_rbac`); then `unit.z1`'s report read is asserted 403 with the D9 text naming `report-dataset-own-unit` (the shipped scope refusal, now reachable). Only then one ACTION_ROLE override per own-unit action, `roles: ["E2E_UNIT_READER"]`, each submitted and approved, the caches invalidated. `finally` restores every shipped payload and asserts the read-back equals it.
   - **C. Report datasets.** For `PIPELINE`, `DECISIONS`, `MER`, `TASKS_SLA`, `COMPLIANCE_RULE_EVENTS`, `AUTO_DECISIONS` and U2a's `PIPELINE_BY_ORG`, `DECISIONS_BY_ORG` and `TASKS_BY_ORG` (rows and `/run`):
     - **Non-vacuity first.** Each dataset's check begins by asserting that its BANKWIDE read holds at least one row of an in-unit fixture deal (B1 or B3) and one of an out-of-unit one (B4 or unplaced). A dataset where the fixture cannot produce both is reported NOT EXERCISED (a printed NOTE naming it, never a PASS) and named in handoff §5. `PIPELINE`, `PIPELINE_BY_ORG`, `DECISIONS` and `DECISIONS_BY_ORG` must be exercised (the fixture creates their rows; their NOT EXERCISED is a FAIL). `MER`, `COMPLIANCE_RULE_EVENTS`, `AUTO_DECISIONS` (the automated lane ships OFF, so it normally holds no fixture row), `TASKS_SLA` and `TASKS_BY_ORG` follow the rule.
     - `unit.z1` gets `scope: OWN_UNIT` (both answers), `scopeUnit` Z1 (the `/rows` answer; for `/run` the `REPORT_EXECUTED` detail, since the `/run` result carries the kind only), and exactly the rows of the B1 and B3 deals plus rows naming it. Each row is byte-equal to the BANKWIDE row for the same key.
     - No B4 row and no unplaced-deal row; the B4-homed counterparty's B1 deal IS in scope, and the B1-homed counterparty's B4 deal is NOT (both judged by the deal).
     - `rowCount` and `scannedRows` count only those rows (the `REPORT_EXECUTED` detail read back from the audit, with `scope` OWN_UNIT and `scopeUnit` Z1).
     - `unit.r1rm` gets R1's rows (B1 only) ∪ its own book (its B4 counterparty's rows), and is told OWN_UNIT.
     - `unit.none` falls back to OWN_BOOK with the `unitNote` in `warnings`, on `/rows` AND on `/run`.
     - `unit.only` is 403 `UNIT_NOT_STATED`; `unit.svc` is 403 `UNIT_SCOPE_PERSON_ONLY`.
     - An unscoped dataset's `/rows` is 403 for `unit.z1`.
     - **Live scope.** The B1 deal reassigned to B4 (`POST /origination/api/applications/{ref}/branch` by `credit.head` with a reason) leaves `unit.z1`'s rows at once. Moving `unit.z1`'s `orgUnit` to Z2 (approved, caches invalidated) swaps its rows.
   - **D. Decision memory.**
     - `unit.z1` reads `level: OWN_UNIT` with `unitDeals` stated.
     - `search` returns the B1 / B3 decisions and the B1-homed closure, never the B4-homed closure and never the B4 decision — although that decision's counterparty is homed at B1 (an entry with an `applicationReference` is judged by its deal).
     - `entries/{key}` of the B4 entry is 404 with the existing "within your scope" text (it never confirms the entry exists), and `status.entriesInScope` excludes it.
     - `related` from the B4-only counterparty is 403; from the B4-homed counterparty with a B1 deal it is 200, its results filtered.
     - `precedents/{ref}` shows only in-unit precedents (`shownInScope`).
     - `analytics` counts cover the unit only.
     - `ask` with no provider abstains or cites only in-unit entries.
     - `unit.none` falls back to OWN_BOOK with `unitNote`; `unit.only` 403; `unit.svc` 403.
   - **E. Outage.** A private portfolio-service and a private decision-service (`H.Private`, OS-assigned ports, every `*_SERVICE_URL` pinned) whose org read is a released port, the directory still live. `H.Private.boot(label, target, extra)` strips every `HELIX_*` variable and takes no environment, so the settings go in `extra` as arguments, exactly as `e2e_org_rollups:341-350` does: `--helix.org-units.base-url=http://127.0.0.1:{priv.dead}` plus the shared stack's `--helix.<svc>-service.base-url=http://127.0.0.1:808x` for every other service (never the `HELIX_ORG_UNITS_BASE_URL` variable, which the boot would strip):
     - `unit.z1` gets 502 `UNIT_SCOPE_UNAVAILABLE` naming config-service, never 200 with no rows;
     - `credit.officer` BANKWIDE / BANK_WIDE and `rm.user` OWN_BOOK still read 200 (no org read for them).

     A second private decision-service whose `--helix.origination-service.base-url` is a released port (every other `--helix.*-service.base-url` and the org read on the shared stack) answers `unit.z1` 502 naming origination-service, while its BANK_WIDE read is 200.
   - **F. Figures of record.** Every deal's `K.figures_of_record` is byte-identical after A–E (and G–I). `figures_of_record` holds the application `status`, not its `branchCode` (`_knowledge_harness.py:199`), so the suite's own branch reassignment does not move it; say so in the check's text. No READ writes an audit event about a deal: each deal's trail in origination, risk and decision (`/api/audit/subject`) is counted right before and right after every read-only block and the counts are equal. The suite's own acts (the branch reassignment, the ACTOR_ROLE moves, the deals it creates) run outside those windows and are excluded by name. The reads' own `REPORT_EXECUTED` / `REPORT_DATASET_READ` events are on portfolio's trail only.
   - **Registration** after `("e2e_org_rollups", …)` (`run_regression.py:148`). The description names cases A–F, plus G–I when they ship.

7. **Docs and handoff.**
   - New `docs/UNIT-SCOPED-READS.md`: the three scopes and their precedence; the row rules (deal by its branch, counterparty-level by home branch, unplaced in no unit); the four actions and how a bank grants one; the union and the fallback; every refusal code; what is not a unit boundary (Decision D7).
   - `docs/INTEGRATIONS.md:862-864` (the Power BI read): one sentence after "`scope: OWN_BOOK`)." stating that a unit scope is a person's, so `powerbi.reader` never reads one.
   - `docs/handoff/u3-lane-b.md` with sections 1–9 of the common brief.
   - Proposed CLAUDE.md text and the FEATURE-COVERAGE rows go to the integrator (lane c owns `docs/FEATURE-COVERAGE.md` this week).

### Tier 2

8. **The deal list in the unit, and the Deals page "My unit" view.**
   - **Backend.** New origination `api/ApplicationUnitListController.java`, `@RequestMapping("/api/applications")`, `@GetMapping("/in-unit")`; a literal path beside `{reference}`, as `/by-counterparty/...` already is. `OriginationController.java` is NOT edited.
     - **Refusals:** X-Actor missing is 400. `rolesFor` null is 403 (fail-closed posture) or 503 `UNIT_SCOPE_DIRECTORY_UNREADABLE` (fail-open). Roles not reaching `DEAL_LIST_OWN_UNIT` are 403, naming the action and saying it is granted through ACTION_ROLE. Then item 2 (no own-book fallback: a deal list has no own-book action; `UNIT_NOT_STATED` / `UNIT_NOT_ACTIVE` / person-only are 403).
     - **The answer.** The snapshot is read through `ObjectProvider<OrgUnits>` (absent or failed = 502 `UNIT_SCOPE_UNAVAILABLE`). The answer is `{scope: UnitScope.view(), count, applications}`: the subsequence of `origination.list()`, in its order, whose `branchCode` the scope admits, each the same `LoanApplication` object the list serialises. An application outside the unit is neither listed nor counted.
     - **Read-only:** no audit event and no lock.
     - `GET /api/applications` and `GET /api/applications/{reference}` are byte-identical (Decision D7).
   - **Frontend.**
     - `api.ts`: `inUnit: (actor: string) => call<any>("/origination/api/applications/in-unit", "GET", undefined, actor),` directly after `list:` (`:929`).
     - `Deals.tsx`:
       - one NEW import line directly after the `../ui` import's closing `} from "../ui";` (`:8`): `import { RefusalNotice, useAsync } from "../ui";` — a separate line, so the shared `:4-8` block is not re-wrapped;
       - a `unitView = filter === "unit:mine"` const and `const unit = useAsync(() => unitView ? origination.inUnit(ctx.actor) : Promise.resolve(null), [unitView, ctx.actor]);` after the `channelFilter` const (`:57`). `useAsync(fn, deps)` (`ui.tsx:419`) has no `enabled` option and always runs, so the request is skipped by the function itself; never call the hook conditionally;
       - the rows pipeline (`:58-64`: `byCp` starts from `unitView ? unit.data?.applications ?? [] : deals` in place of `deals`);
       - one `Button kind="subtle"` "My unit's deals" after `{canCreate && quick}` (`:148`);
       - one `Notice` directly after the channel `Notice` (`:163-167`): the server's `statement`, `count`, and "Show all deals". A refusal shows through `RefusalNotice` with the server's sentence, never an empty table.
       - Lane a's `CodeSelect` (`:353`) is not touched.
     - The view is a person's read, not a human gate, so it uses a plain `Button`, not a `GateButton` (the UI cannot know a grant made through ACTION_ROLE before it asks).
   - **Suite section G.**
     - Shipped: everyone is 403 naming `deal-list-own-unit`.
     - Granted: `unit.z1` lists exactly the B1 / B3 deals (each byte-equal to its row in the full list), with `count` equal to their number; the unplaced and B4 deals are absent.
     - The branch reassignment moves a deal out at once. `unit.svc` is 403; `unit.only` 403 `UNIT_NOT_STATED`.
     - The private origination with a dead org read is 502. The full list is byte-identical before and after each G read (the branch reassignment between them is the suite's own act).

9. **The F4 unit book** (new decision `service/OpportunityUnitBookService.java` and `api/OpportunityUnitBookController.java`, `GET /api/opportunities/unit-book`; `OpportunityService.java` and `OpportunityController.java` are NOT edited).
   - **Reader.** X-Actor missing is 400. The roles must reach `OPPORTUNITY_OWN_UNIT` (403 otherwise), then item 2 (no fallback: the unit book is its own read). `OPPORTUNITY_ACT` is not required: the unit book is a read only, and it records nothing.
   - **The book.**
     - The snapshot is read through `ObjectProvider<OrgUnits>`; `reads.get(COUNTERPARTY, "/api/counterparties")` is STRICT (502 `UNIT_SCOPE_UNAVAILABLE` on failure, as `book()` is 502 at `:177-180`).
     - The book is the ACTIVE OBLIGORs (the `book()` filter, `:184-193`, applied with "home branch in the unit" in place of `rmId`). Other lifecycle states and record types are counted in `excludedFromBook`, as `book()` counts them.
     - Each obligor is `opportunities.score(c, opportunities.policy(), watch)` (package-private, same package) plus `rmId` (the RM of record, read live), `latestAction` / `actionCount` via `OpportunityService.actionView` and the `OpportunityActionRepository`, sorted as `book()` sorts.
     - **A cap.** A unit book over `helix.opportunities.unit-book.max-obligors` (an `@Value` default of 200; no `application.yml` edit) is refused 409 `UNIT_BOOK_TOO_LARGE`, naming the count and the cap and suggesting a lower unit. It is never truncated.
   - **The answer:** `{scope: UnitScope.view(), readBy, policy, obligors, bookSize, excludedFromBook, basis, statement: OpportunityService.STATEMENT, advisory: true, contactsAnyone: false}`, plus `ewsWarning` exactly as `book()` states it.
   - **Unchanged:** TAKEN / DISMISSED, convert and leads stay the RM of record or an RM head (`reader`, `targetRm`, `decideLead` untouched). The unit tab offers no act button.
   - **Frontend.**
     - New `pages/OpportunityUnitBook.tsx`, a `DataTable id="opp-unit-book"` with the factor explanation reusing the page's pattern, a `Notice` with the scope statement, and `RefusalNotice` on a refusal.
     - `Opportunities.tsx`: one import line after `} from "../ui";` (`:18`); `{ key: "unit", label: "Unit book" }` appended inside the `Tabs` list (`:221`); one render line after `{tab === "leads" && <LeadsTab rm={rm} />}` (`:225`).
     - `api.ts`: `unitBook: (actor: string) => call<any>("/decision/api/opportunities/unit-book", "GET", undefined, actor),` directly after `book:` (`:791`).
     - Lane c's hunk after `:157` is not touched.
   - **Suite section H.**
     - Shipped: 403 for everyone.
     - Granted:
       - `unit.z1`'s book is exactly the ACTIVE OBLIGORs homed at B1 / B3;
       - each obligor's score, factors and band are byte-equal to the same counterparty's entry in its RM's `/book` (read as `rm.user`);
       - `rmId` is stated, `contactsAnyone` false, `advisory` true.
     - An RM's `/book` and the RM head's `/book?rm=` are byte-identical before and after.
     - `POST /actions` by `unit.z1` is still 403 (not the RM of record).
     - The cap is proven on a private decision-service booted with `--helix.opportunities.unit-book.max-obligors=1` in `extra` (plus the shared stack's base-url arguments; `H.Private.boot` strips `HELIX_*` variables): 409 naming 1.
     - The dead org read is 502.

### Tier 3

10. **Person rows placed by the person's unit** (`ScopeRule` gains an optional fourth component `unitPersonFields`, with the existing three-argument constructor kept, so every other construction site is untouched; `ThemeMDatasets.java:91`, `USERS_SLA`, passes `List.of("assignee")`).
    - **Under OWN_UNIT**, a USERS_SLA row is admitted when its `assignee`'s ACTOR_ROLE `orgUnit` is admitted by `UnitScope.admitsUnit`.
      - Each assignee's unit is read from the same directory snapshot, per row and memoised.
      - A directory outage on that read is 503 `UNIT_SCOPE_DIRECTORY_UNREADABLE`, never "not in unit".
      - An assignee with no unit is not admitted (only rule (d)).
    - **Suite section I:** USERS_SLA for `unit.z1` lists the persons whose unit is Z1 or below (probe persons at B1 and Z2), never a Z2 person, and the shipped bases are byte-identical.

## Suites

`e2e_unit_scoped_reads` is registered as ONE entry directly after `("e2e_org_rollups", …)` (`run_regression.py:148`), before `("e2e_notify_lifecycle_events", …)` (`:149`). Its description names sections A–F, plus G, H and I when they ship. `e2e_lifecycle_rekyc` stays last.

No browser suite is added. `browser_smoke.mjs`, `ui_contract_sweep.mjs` and `ui_chains.mjs` cover the changed screens; run them because `ReportBuilder.tsx`, `DecisionMemory.tsx`, `Deals.tsx` and `Opportunities.tsx` change. Re-run unchanged:
- `e2e_reporting_exports`, `e2e_decision_memory`, `e2e_rm_opportunities` and `e2e_org_rollups`: their scope checks must stay green (they assert statuses, not the 403 wording; D9);
- `e2e_base_posture --live`: the new declarations.

## Shared files: lane b's anchors

Verbatim; see "Coordination" in the common brief. Line numbers are at `cd91fc72`; match on the quoted text.

- **`helix-common/.../rbac/ProtectedAction.java`:** after `ORG_BRANCH_REASSIGN("org-branch-reassign", Set.of("CREDIT_HEAD", "RM_HEAD"));` (`:478`), whose `;` becomes `,`. Lane d's `AA_CONSENT_MANAGE` goes after `EXTERNAL_DATA_QUOTA_OVERRIDE` (`:306`); the two hunks never touch.
- **`scripts/run_regression.py`:** one entry after `("e2e_org_rollups", …)` (`:148`). No other U3 lane's anchor is within 100 lines: lane c is after `e2e_rm_opportunities` (`:278` here, `:276` on their cut), d at `:282-283`, f after `:303`, e after `:306`, a after `:336`.
- **`frontend/src/api.ts`:** `inUnit` after `list:` in `origination` (`:929`, Tier 2); `unitBook` after `book:` in `opportunities` (`:791`, Tier 2). Lane e is at `:811`, d at `:833-836`, a at `:2414-2431`.
- **`frontend/src/pages/Deals.tsx`** (Tier 2): the new import line after `:8`, `:57`, `:58-64`, `:148`, after the channel `Notice` `:163-167`. Lane a's is `:353` only.
- **`frontend/src/pages/Opportunities.tsx`** (Tier 2): the import after `:18`, the `Tabs` list `:221`, one line after `:225`. Lane c's is after `:157`. If lane c also adds an import, both go after `:18`. Then the integrator keeps both lines; the order does not matter.
- **`frontend/src/pages/ReportBuilder.tsx`:** `:324` only. **`frontend/src/pages/DecisionMemory.tsx`:** `:29-33` only. No other U3 lane edits either.
- **portfolio `reports/`:**
  - `ReportScope.java` (the record);
  - `ReportScopeResolver.java` (`resolve`, `:31-66`);
  - `ScopeRule.java` (`admits`, `:14-29`; Tier 3 the constructor);
  - `ReportEngine.java` (`:143` the warning, `:150-160` the detail);
  - `ThemeMDatasets.java` (`:91`, Tier 3 only).

  `ReportSourceClient.java` and `OrgRollupDatasets.java` are not edited. No other U3 lane edits these files.
- **portfolio `api/ReportsController.java`:** one `put` after `out.put("scope", scope.kind());` (`:261`).
- **decision `service/DecisionMemoryScope.java`:** the whole `Scope` record and `resolve` (lane b's ground).
- **`docs/INTEGRATIONS.md`:** one sentence after "`scope: OWN_BOOK`)." (`:864`). The other lanes are at `:254`–`:424`.
- **`config/base-posture/in-force.d/u3-b.json`:** new, lane b's own.
- **CLAUDE.md** and **`docs/FEATURE-COVERAGE.md`** (the integrator; lane c owns FEATURE-COVERAGE this week): proposed text only, in the handoff.

## Do not touch

- `OrgUnits.java`, `OrgPlacement.java`, `OrgStructurePolicy.java`, `OrgBranches.java`, `DoaOrgPlacement.java`, `OrgRollupDatasets.java` and `ReportSourceClient.java`: consume only.
- `ActorDirectory.java`: item 2 uses its public methods. A strict `orgUnit` is a later refactor, not this lane's.
- `OpportunityService.java`, `OpportunityController.java`, `OriginationController.java`, `DecisionMemoryService.java`, `DecisionMemoryAnswerService.java`: the new reads are new classes, or reach these through the scope objects.
- `GET /origination/api/applications` and `/{reference}`, the case view, `useDeals()` and every screen that lists deals other than the Deals page's opt-in view.
- Every file the common brief gives the integrator (`:173-192`): `MasterSeeder.java`, `DecisionService.java`, `MasterDataService.java`, every `application.yml`, `run-all.sh`, compose files, `docs/HTTP-CLIENT-INVENTORY.md`, `docs/DEPLOYMENT-HA-DR.md`, `screen-loaders.ts`, `workbenches.ts`, `case-stages.ts`, the Arabic catalogue and its pins, `airgap_check.py`, the content guard files.
- U2 lane d's files (`config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md`, the `PAN_VERIFY` / `CKYC` domain data) and every single-owner file of U3 lanes a, c, d, e and f (`u3-brief-common.md:143-149`).
- The FinExtract ICON template: leave it alone.

## Mutation proofs

One per guard. Name in the handoff each line reverted and the check that failed.

- **M1.** Judge a deal-level row by its counterparty's home branch (drop rule (a)'s "counterparty rule not applied") → C's "the B4-homed counterparty's B1 deal is in scope, its B4 sibling deal is not" fails.
- **M2.** Return an empty application set on the origination outage → E's second private decision-service check fails (200 instead of 502).
- **M3.** Read `OrgUnits.actorUnit` instead of item 2 (posture-following null) → the 503 path is unreachable from a suite. This proof is a code-review item: the handoff states it was reviewed, not run.
- **M4.** Drop the `unitActive` check on the reader's unit → I (or a C case with a probe whose unit was retired through a direct record edit on a private config) fails. If the U1f guard makes that state unreachable, record it as review-only.
- **M5.** Admit an unplaced deal at the root unit → C's "the unplaced deal is absent" fails, for a probe at HO.
- **M6.** Count before narrowing (the `entriesInScope` loop without `admits`) → D's count check fails.
- **M7.** Drop the person-only check → C / D `unit.svc` 403 fails.
- **M8.** Drop the own-book fallback → C / D `unit.none` fails (403 instead of OWN_BOOK with `unitNote`).
- **M9.** Apply the fallback to `unit.only` → C's `UNIT_NOT_STATED` fails.
- **M10.** Cache the unit sets across requests → C's live reassignment check fails.
- **M11.** Truncate the unit book at the cap instead of refusing → H's cap check fails.
- **M12.** Seed an own-unit action with a role → A's shipped-posture check fails.

## Decisions taken (conservative defaults)

- **D1. No migration, no seeder.** The scope is resolved from live reads on every request. No branch or unit is copied into the decision memory index, a report row or an opportunity action, so a reassignment can never leave a stale scope behind. Blocks portfolio `V1.470`–`479`, decision `V99.8.470`–`479` and origination `V106.470`–`479` are unused and lost; config `@Order(45)` is unused. If review shows a column is needed, the lane takes the block's first version with its PostgreSQL twin and a rows-present proof, and says why.
- **D2. Every own-unit action ships with no role.** No seeded role models a unit head; RM_HEAD already holds the bank-wide report and memory scopes. A bank grants an action through ACTION_ROLE maker-checker. As shipped, every read is byte-identical. Q-b2 asks which roles should hold them.
- **D3. OWN_UNIT includes the reader's own book when they hold it.** Precedence is BANKWIDE > OWN_UNIT > OWN_BOOK. A person who is granted a unit scope therefore never sees fewer rows than the own-book scope they already held, and never more than the two together. The answer states both.
- **D4. Fallback, never a silent narrowing.** A reader who holds own-unit and own-book, but whose ACTOR_ROLE names no unit or a unit not ACTIVE, reads OWN_BOOK exactly as today, with a `unitNote` that says why. The outage (503 / 502) and the person-only refusal never fall back.
- **D5. Strict, unlike own-book's fail-soft book.** An unreadable org master, application list or counterparty list is 502 `UNIT_SCOPE_UNAVAILABLE` and nothing is shown or counted. The decision memory's own-book path keeps its existing fail-soft narrowing (unchanged).
- **D6. Where a row belongs.**
  - A deal-level row belongs to the deal's own branch (U2a's routing rule), never the counterparty's home branch, with no fallback.
  - A counterparty-level row belongs to the home branch.
  - An unplaced deal is in no unit, so even the root unit's scope is not bank-wide.
  - Q-b3 asks whether counterparty rows should follow where the deals are booked.
- **D7. The unit scope is a read scope on four surfaces, not a confidentiality boundary on the deal.** `GET /api/applications`, `/{reference}`, the case view and every other screen read as today. "My unit" on the Deals page is an opt-in view. Q-b1 asks whether a unit should ever hide another unit's deals.
- **D8. A unit scope is a person's.** A declared SERVICE or AI principal is refused (`UNIT_SCOPE_PERSON_ONLY`), so the Power BI reader and API clients keep their scopes. Q-b4 asks about per-unit service readers for dashboards.
- **D9. Changed outputs** (the handoff §6 records each):
  - the 403 sentence for a reader holding no scope now names the own-unit action beside the two existing ones (reports and decision memory; status and condition unchanged);
  - the four new ACTION_ROLE records exist (`roles: []`);
  - with a grant, the new `OWN_UNIT` level, `scopeUnit` key and `unitNote` warning.

  Nothing else differs as shipped.
- **D10. No lock, no sweep, no in-JVM state.** The per-request memo dies with the request. No `docs/DEPLOYMENT-HA-DR.md` row is needed.
- **D11. No new HTTP client, no outbound path, no prompt change.** The HTTP inventory, `airgap_check.py` and the AI-BOM are unchanged. Retrieval for `ask` already runs over the scoped pool, so no prompt site moves.

## Open questions

For the owner; only those that would change an answer.

- **Q-b1.** Should an own-unit scope ever be a confidentiality boundary: should a unit-scoped person be unable to open another unit's deal, case view or counterparty? Default: no. The unit scope narrows four reads, and the pipeline and the deal pages read as today.
- **Q-b2.** Which roles should hold `report-dataset-own-unit`, `decision-memory-own-unit`, `deal-list-own-unit` and `opportunity-own-unit` as shipped? For example, should a new branch or zonal head role exist, or should RM_HEAD move from the bank-wide report and memory scopes to the unit ones? Default: none holds them; RM_HEAD keeps bank-wide.
- **Q-b3.** A counterparty-level row (a relationship closure, the opportunity book, a report row that names only a counterparty) is placed by the counterparty's home branch. Should it instead follow the branches its deals are booked at? Default: the home branch.
- **Q-b4.** Should a declared SERVICE principal (a per-unit dashboard feed, a BI tool) be able to read a unit scope? This bears on U5 lane e's dashboard designer. Default: no; a unit scope is a person's, and a dashboard reads as the person viewing it.
- **Q-b5.** Should the unit book's cap (200 obligors) be configuration on a master rather than a property? Default: a property, refused 409 above it, never truncated.

## Proposed CLAUDE.md text

For the integrator. One bullet, after the bullet beginning "**Report datasets read owners, within the reader's scope, in one currency**" (`CLAUDE.md:1271`):

> - **A unit scope reads the deals booked in the reader's org unit and below it, live, and is shipped held by no one** (U3 lane b, helix-common `org/UnitScope`). `report-dataset-own-unit`, `decision-memory-own-unit` (Tier 2: `deal-list-own-unit`, `opportunity-own-unit`) ship with NO role; a bank grants one through ACTION_ROLE maker-checker. Precedence BANKWIDE > OWN_UNIT > OWN_BOOK; OWN_UNIT also admits the reader's own book when held, and a holder whose ACTOR_ROLE names no ACTIVE `orgUnit` reads OWN_BOOK with a `unitNote` (or 403 `UNIT_NOT_STATED` / `UNIT_NOT_ACTIVE` without own-book). The reader's unit is ACTOR_ROLE `orgUnit` read strictly (a fail-open null 503); a deal row is judged by its APPLICATION's `branchCode` placed through `OrgPlacement` (never the home branch; unplaced = no unit), a counterparty-level row by `homeBranchCode`. A person only (403 `UNIT_SCOPE_PERSON_ONLY`). An org / application / counterparty read failure is 502 `UNIT_SCOPE_UNAVAILABLE`, never zero rows; an entry outside the scope is a 404 and never counted. `GET /origination/api/applications/in-unit` and `GET /decision/api/opportunities/unit-book` are additive reads; the full list, the deal pages and every act are unchanged. Read-only: no migration, no figure moves (`e2e_unit_scoped_reads`).

Two in-place amendments, if the integrator agrees:
- In the bullet "**The decision memory is a derived index, read within the reader's scope**", after "plus what they routed, decided or voted on;" insert "`decision-memory-own-unit` the deals booked in the reader's unit (U3 lane b);".
- In "**RM next-best-action is deterministic, governed, and contacts no one**", after "Only the RM of record or an `RM_HEAD` reads a book or records TAKEN / DISMISSED" insert "(a holder of `opportunity-own-unit` reads the read-only unit book)".

No `docs/DEPLOYMENT-HA-DR.md` row, no `requireGlobal` line and no `PromptNormaliser.PREFIXES` entry is needed.

## Verification notes

Adversarial pass against `/home/user/CPS-LOS-base` at `cd91fc72`. Every cited file:line was opened.

1. **`orgUnit` is not strict.** Its null covers both "no unit" and the fail-open outage (`ActorDirectory.java:159-174`), and so does `OrgUnits.actorUnit` (`:82-85`). Fixed: item 2 disambiguates through `recordKeysNaming` (`:183-201`), with no `ActorDirectory` edit. Residual: the TTL can expire between the two reads. Then the second read could see an outage the first did not. The answer is still a refusal or the existing own-book scope, never a wider one.
2. **`ScopeRule`'s ANY-field rule** would admit a deal-level row whose counterparty is homed in the unit while the deal is booked elsewhere. Fixed: rule (a) judges a row that carries an application value by its deal only, plus M1.
3. **The memory's own-book is fail-soft** (`DecisionMemoryScope.java:111-133`). A fail-soft unit scope would be an org outage read as "no deals in your unit". Fixed: D5, strict, plus M2.
4. **Granting an own-unit action to RM** (the obvious grant) would have refused every RM with no `orgUnit`. Fixed: D4's fallback, plus M8 and M9.
5. **`OpportunityService` co-edit risk with lane c.** Removed: the unit book is a new class calling the package-private `score` (`:236`) and the static `actionView` (`:654`). `policy()` is public (`:131`).
6. **The legacy datasets** stay bankwide-only on `/rows` (`ReportsController.java:242-245`). An OWN_UNIT reader is refused there as an OWN_BOOK reader is, and `/run` over them never resolves a scope (`ReadContext`), unchanged.
7. **An ACTION_ROLE record with `roles: []`** falls back to the enum's empty set (`ActorDirectory.java:343-357`). This was confirmed against the shipped empty-role precedent `APPLICATION_LIFECYCLE` (`ProtectedAction.java:168`) and its declaration (`u1-a.json:24`). The base posture classes the record IN_FORCE (`e2e_base_posture.py:131-135`), so `u3-b.json` is required.
8. **The answer's `scope` column is `varchar(20)`** (`DecisionMemoryAnswer.java:51-52`, `V99.8.40`). `OWN_UNIT` fits, so no migration.
9. **Confirmed fine:**
   - The floors on both lines.
   - Seeder 45 is free.
   - The `run_regression.py` anchors moved +2 below `:146` with U2a.
   - `api.ts` / `Deals.tsx` / `Opportunities.tsx` / `ProtectedAction.java` / `INTEGRATIONS.md` / `CLAUDE.md` did not move between the other lanes' cut and this one (`git diff --stat 669c599a cd91fc72`).
   - `IntelReadClient` has the ORIGINATION and COUNTERPARTY upstreams with no body cap (`:33`, `:52-63`), and portfolio's `ReportSourceClient.list` is strict (`:83-91`). No new named client is needed.
   - No client name and no model identifier appear in this brief.

**Residual risks.**
- A unit at the root reads every placed deal. A bank that grants HO-level units should know this is close to bank-wide (D6).
- The resolver and a `_BY_ORG` dataset each read the org snapshot once per request, so a unit retired between the two reads could disagree for that one request.
- The unit book scores each obligor with the same upstream reads `book()` makes; the cap bounds it.

## Verification notes (second adversarial pass)

Every file:line this brief cites was re-opened in `/home/user/CPS-LOS-base` at `cd91fc72`. Fixed in place:

1. **Anchors.** `ActorDirectory.orgUnit` is `:159-174` (was `:159-176`); `recordKeysNaming` starts at `:183` (was `:185`). The `Deals.tsx` channel `Notice` is `:163-167` and the rows pipeline `:58-64`; the "Shared files" line, `u3-coedits-b.json` and the addendum row said `:166-170` / `:58-63`, and now also name the new import line after `:8`. Lane c's `OpportunityService` edits are four hunks, not five.
2. **`useAsync` has no `enabled` option** (`ui.tsx:419`; it always runs). Item 8 now calls it unconditionally, with the skip inside the function and `[unitView, ctx.actor]` as the dependencies.
3. **Private boots.** `H.Private.boot` strips every `HELIX_*` variable and takes no environment (`e2e_org_hierarchy.py:266-277`), so `HELIX_ORG_UNITS_BASE_URL` and `HELIX_OPPORTUNITIES_UNIT_BOOK_MAX_OBLIGORS` would never have reached the JVM. Sections E and H now pass `--helix.org-units.base-url=…`, `--helix.origination-service.base-url=…` and `--helix.opportunities.unit-book.max-obligors=1` in `extra`, with the shared stack's `--helix.*-service.base-url` arguments (`e2e_org_rollups.py:341-350`). `OrgUnits` reads `helix.org-units.base-url` in every service (`OrgUnits.java:50`).
4. **Fixture helpers.** `K.make_cp` / `K.make_deal` take no branch (`_knowledge_harness.py:128`, `:142`). The suite now writes its own branch-aware helpers on K's bodies and K's rated path.
5. **The decision-memory index is derived.** D would have passed its "absent" checks against a stale index. The suite now refreshes the index (`POST /decision/api/decision-memory/index`, as `e2e_decision_memory.py:103`) and asserts the in-unit entries ARE present bank-wide first.
6. **The closure fixture** closed the B1-homed counterparty that owns the B4 deal. That entangled the unit book's ACTIVE filter (H) with the memory's closure case (D). It now closes two separate counterparties with no deal, one at B1 (present) and one at B4 (absent).
7. **Section A ordering.** Before `report-run` is granted, `unit.z1`'s report 403 is the REPORT_RUN refusal, so "403 (no scope)" was not proven. B now grants `report-run` first, asserts the D9 scope text, and then grants the own-unit actions.
8. **Non-vacuity in C.** `MER`, `COMPLIANCE_RULE_EVENTS`, `AUTO_DECISIONS` (the lane ships OFF) and the task datasets may hold no fixture row. A scope check over an empty dataset passes vacuously. Each dataset now first proves an in-unit and an out-of-unit row bank-wide, or reports NOT EXERCISED (never a PASS); four datasets must be exercised. `DECISIONS_BY_ORG` and `TASKS_BY_ORG` are added: item 3 claims every scoped dataset.
9. **Refusal types are stated.** 403 is `forbiddenAutonomy`, as the resolvers already refuse (`ReportScopeResolver.java:36-48`, `DecisionMemoryScope.java:106`). 503 and 502 are `ApiException` with the status. Codes are compared after `OrgStructurePolicy.normaliseCode` (`:186`).
10. **Collision re-check.** Every shared-file anchor of lane b was compared against `u3-coedits-{a,c,d,e,f}.json` and `u4-coedits-{a..f}.json`. No hunk meets a lane b line. The nearest are U4 lane f's `run_regression.py` entries (`:156-157`), eight lines below `:148`, and lane c's `Opportunities.tsx` hunk after `:157`. The header now points to the U4 common brief's co-edited table.
11. **Content guard.** No bank or bid name and no model identifier appear in this brief, its addendum or its co-edits file. The branch ref is lower case.

**Residual risks (added).**
- Section C proves `MER` / `COMPLIANCE_RULE_EVENTS` / `AUTO_DECISIONS` only if the fixture's acts produce rows there. Otherwise they are reported NOT EXERCISED, and their OWN_UNIT rule is proven by `ScopeRule` sharing one code path with the exercised datasets, not by a live row.
- The fixture now builds about six rated deals plus two closures and an index refresh. Keep the suite inside the default 900 s timeout; the timeout block in `run_regression.py` is U4 lane f's.
