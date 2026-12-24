# Fast build, week U2, lane a: brief

Read `docs/handoff/u2-brief-common.md` first; its rules bind this lane. That brief is revised for lanes a and d; the points this lane needs from the revision are listed under "Coordination" below. Where it speaks of "your cut" for the early lanes (b, c, e, f, cut at `3633ce64`), read the differences under "The cut" below.

**Lane a: DoA, committee and pool by org unit; rollups.** It covers:
- **One helix-common reader, `OrgUnits`.** It reads the `ORG_STRUCTURE` / `ORG_UNIT` masters (U1 lane f) and the `ACTOR_ROLE` `orgUnit` live. It places a deal by its application's `branchCode` and is never a name rule.
- **Two new `DealSelector` keys,** `orgUnits` and `orgLevels`, accepted only on a path whose evaluator reads the placement. A deal matches `orgUnits` when a named unit is its branch or an ancestor of its branch. A deal with no placement never matches.
- **A DOA_MATRIX scoped level by unit,** which may only RAISE the authority, like every scoped level. A committee by unit is that level naming a committee-class authority with its label and composition.
- **Report-dataset rollups by unit:** the pipeline, the decisions and the task TAT, through new datasets that read with the existing scopes.
- **Tier 3:** a workflow stage `when` by unit, and a work-queue pool by unit.

**An unset org selector is byte-identical.** A DOA pack, workflow definition, template or policy that names no org key routes, materialises, generates and reads exactly as at the cut. In that case no org read is made, so no new outage can refuse it. The existing report datasets keep their fields, sources and rows. An org-scoped level only ever raises the authority. A key is accepted on an authoring path only once that path's evaluator reads the placement; until then it is refused there (item 3 gives the statuses). A deal whose placement is not stated (no branch, a branch that is not ACTIVE, a broken chain) matches no org key, and nothing defaults it to a unit.

**Branch, block, handoff.** Branch `claude/ubi-u2-a-org-routing`. Block `400`–`409` on every service.
- **Migrations:** Tier 1 and Tier 2 need none, because every org fact is read live from its owner. Tier 3 item 8 takes workflow `V1.400__u2a_work_item_pool_key.sql` plus its twin in `db/migration-postgres/`, with a rows-present proof. decision and portfolio take none. All their numbers 400–409 stay unused and are lost, and so are config's. At the cut the floors are decision `V99.8.330` (`V99.8.330__q_closure_limit_in_doubt.sql`), workflow `V1.310` (`V1.310__t_sharia_vote_recorder.sql`), portfolio `V1.281` (`V1.281__q_ecl_staging_pin.sql`) and config `V2.290` (`V2.290__o_language_default_switches.sql`), each on BOTH lines (verified at `9f9ed35a`); `ls` both again at `<cut>`. Lane a writes no decision migration, so its unused decision block sorting below lanes e and f's (`V99.8.441` and `V99.8.450` in their worktrees) costs nothing. No running lane writes a workflow migration (all four stop at `V1.310`), so `V1.400` sorts above every number known this week; it is still merged only under the one-PR rule (common brief, "The week merges as ONE pull request").
- **Seeder:** config seeder order 38 is reserved for this lane and stays unused. Nothing is seeded (no unit, no pool, no pack), so the lane adds no `config/base-posture/in-force.d/` file.
- **Handoff:** `docs/handoff/u2-lane-a.md`.

**The cut.** Lane a is cut from `product/base` after U1 merges: the U2-late cut, `<cut>`. Unlike the early lanes:
- **U1 code IS on your cut,** and this lane is built on it: U1 lane f's org masters (`OrgStructurePolicy`, `OrgStructureValidator`, `ApplicationBranchService`, `branchCode` / `homeBranchCode`, ACTOR_ROLE `orgUnit`, `e2e_org_hierarchy`), plus `config/base-posture/`, `scripts/check_client_content.py` (hard) and `run_regression.py --list`. Use them.
- **Lanes b, c, e and f are NOT on your cut.** They sit on a local integration branch. Each edits `run_regression.py` at its own anchor, and lanes c, e and f regenerate `docs/HTTP-CLIENT-INVENTORY.md`. Only one other file is shared (checked against their worktrees): lane b edits `ConfigService.java` in its two CAPITAL_SA blocks, the draft one ending just above `return doCreateDraft(` and the sign-off one. Lane a edits `ConfigService.java` only for item 7, inside `stageWhenProblems` (`:294-300`, just below lane b's draft hunk). Keep at least one unchanged line between the two hunks and quote the anchor text in §5. Lane e's charge-schedule rule calls `DealSelector.closedProblems`, so item 2's default form refuses org keys there after the merge with no edit.
- **The line numbers in the common brief are at `3633ce64`; the ones here are at `9f9ed35a`.**

**What this lane builds on.** Every anchor was verified verbatim on the U1 integration tree at `9f9ed35a`, which becomes `<cut>` once merged into `product/base`. Re-check each at `<cut>`; if one moved, use the same text, not the same number.
- **The selector (helix-common `policy/DealSelector.java`).**
  - **The type.** `:47-48` `public record Facts(String jurisdiction, String segment, Collection<String> facilityTypes, String scheme, String sector, Double amount, String currency) {`, and `:50` `Facts.of(...)` with the same seven arguments. No `new Facts(` exists outside the record.
  - **The keys.** `:58` `private static final Map<String, List<String>> LIST_KEYS = Map.of(` lists the five list dimensions. `:69` `keys()` returns them, then the min, max and currency keys. A `Map.of` iterates in a salted order (CLAUDE.md F7), and its table is sized by entry count, so adding entries to it would reorder the five existing keys. That order shows in `keys()`, in `DoaRouter`'s rule text and in refusal messages.
  - **The rule.** `:83` `spellings(String canonical)`, `:101` `declaresAny`, `:108` `matches`, and `:113` `mismatch`, which checks jurisdictions, segments, schemes, sectors, facility types, then the amount band. `:151` `closedProblems` refuses an unknown key ("is not a selector key (one of …)") and an empty map; `:166` `problems` checks shapes only. `:213` `if (fact == null || fact.isBlank()) return canonical + ": the deal states none";`, and the javadoc at `:31` reads "A key that is present needs the fact".
  - **No caller uses an org key at the cut.** A grep for `orgUnit` / `orgLevel` finds the ACTOR_ROLE payload key (`ActorDirectory.java`, `OrgStructureValidator.java`, `e2e_org_hierarchy.py`, and the comments `MasterController.java:168` / `MasterDataService.java:39`), the frontend's `orgUnits` API object (`api.ts`, `org-branch.tsx`) and the `run_regression.py:146` description. None of them is a selector key.
- **The selector's callers.**
  - **Closed** (an unknown key is refused today, so no ACTIVE record can carry an org key):
    - a stage `when`: `ConfigService.java:294` `stageWhenProblems` (draft `:268`, sign-off `:718`);
    - a template variant `when`: `DecisioningMasterValidator.java:62` `variantProblems` (its `closedProblems` call `:79`), with `:104-106` `GENERATOR_UNEVALUABLE_KEYS` built from `DealSelector.spellings("schemes")` and `("sectors")`, and `:109` `generatorKeys()`.
  - **Shape-only** (`problems`; an unknown key was ignored):
    - a DOA level: `DoaMatrixValidator.java:265-266` `scopedLevelProblems`;
    - eligibility scope: `EligibilityPolicySchema.java:137`, evaluated at `EligibilityEvaluator.java:137`;
    - automated-lane scope: `AutoDecisionPolicyValidator.java:215`, evaluated at `AutoDecisionEvaluator.java:105`.
  - **Lane e's charge schedule** (not on your cut) calls `closedProblems` and then refuses every `keys()` key that is not a `segments` / `facilityTypes` spelling, so item 2's default form refuses org keys there with no change.
- **The router (decision `DoaRouter.java`).**
  - **Resolution.** `:54` `public record Resolution(Routing routing, Map<String, Object> scopedLevel)`. `:73` `resolve` returns early with no basis when the matched level is unscoped (`:75-77`). Otherwise it computes the ladder with `facts == null`, lifts a lower scoped routing through `liftTo`, and builds the basis `scope`, `scopedAuthority`, `scopedRule`, `ladderAuthority`, `ladderRule`, `lifted`, `requiredAuthority`, `rule`.
  - **Helpers.** `:113` `scopeOf` and `:244` `scopeClause` iterate `DealSelector.keys()`. `:228` `hasScopedLevels(RulePackDto doaPack)`. `:238` `applies` is `facts != null && DealSelector.matches(level, facts)` for a scoped level.
  - **Lane f's anchor,** read only by both lanes: `committeeQuorum` `:337`, which ends at `:341` with `return Math.max(MIN_COMMITTEE_QUORUM, Math.max(declared, packDefault));`.
  - **A scoped level** may carry `committee_label` (`:180`, `:222`) and a `composition`.
- **Where routing builds the deal's facts (decision).**
  - **`DecisionService.java`:**
    - `:515` `com.helix.common.policy.DealSelector.Facts dealFacts = dealFacts(inputs, exposure);` in `readRoute`, before `:516` `shariaGate`;
    - `:744` `static … dealFacts(CreditInputsDto inputs, RoutedExposure exposure)`, which ends `Facts.of(inputs.jurisdiction(), inputs.segment(), types, inputs.scheme(), inputs.sector(), exposure.amount(), exposure.matrixCurrency())`;
    - `:553-554` `router.resolve(…, doaPack, dealFacts)`;
    - `:558-559` `if (resolution.scopedLevel() != null) { exposure.basis().put("scopedDoaLevel", resolution.scopedLevel());`;
    - `:289` `dryApprovalTier` and `:297` `reads.dealFacts()` (the automated lane's `maxAuthority` reads the same facts);
    - the exposure-norms preview `:822` `previewFacts = dealFacts(inputs, exposure)`, `:823` `resolve`, `:826` `out.put("scopedDoaLevel", …)`;
    - the optional-bean pattern at `:2185-2186` `@org.springframework.beans.factory.annotation.Autowired(required = false) private ShariaReviewService shariaReviews;`.
  - **The amendments:**
    - `FacilityAmendmentService.java:225-235` builds `amendFacts` only `if (DoaRouter.hasScopedLevels(doaPack))`, resolves at `:238`, and records `:302` `detail.put("scopedDoaLevel", …)`;
    - `ServicingAmendmentService.java:698-709` and `:734` do the same.
  - **Without facts** (`router.route(…)`, the unscoped ladder for every scoped level, as at the cut): `NotingService.java:143` (lane b's file), `IcrCountryReviewService.java:580` / `:630`, `CollectionsService.java:368` and the servicing concession route `ServicingAmendmentService.java:359`. They stay so (decision 7).
  - **The exposure-norm lift** `ExposureNormEscalation.apply(…, doaPack, facts)` re-resolves through `liftTo` with the facts routing passes, so it sees the placement with no edit.
- **The deal's branch.**
  - **Origination's record:** `LoanApplication.java:88-89` `@com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)` / `private String branchCode;`, served by `GET /api/applications/{reference}` (`OriginationController.java:156`) and the list (`:141-142`).
  - **Decision's read of it:**
    - `UpstreamClient.java:678-683` `@JsonIgnoreProperties(ignoreUnknown = true) public record LoanApplicationRefDto(String reference, … String statusAttributedTo)`. It is never constructed with `new`, so a trailing `String branchCode` component is additive.
    - `:691` `applicationStrict` is bounded, keeps a 404 a 404 and answers anything else 502, called outside any transaction.
    - Do NOT use `CreditInputsDto` (`:95`): `ChannelDecisionService.java:800` constructs it.
- **The org masters (U1 lane f).**
  - **The policy.** `OrgStructurePolicy.java`: `:35-39` `STRUCTURE_TYPE` / `STRUCTURE_KEY` / `UNIT_TYPE` / `BRANCH_LEVEL`, `:42` `MAX_LEVELS = 10`, `levels(...)` `:163`, `indexOf` `:175`, `unitActive` `:181` ("True when a unit payload is switched on ({@code active} is exactly true)"). Its javadoc says "Nothing reads a unit for routing, pools, lists or scope in U1".
  - **What "retired" is.** A retired unit is still an ACTIVE master record; its payload's `active` is not `true`. So a reader filters the ACTIVE records through `unitActive`, and when a code has several lines the default (no-jurisdiction) line wins: `OrgStructureValidator.activeUnits()` `:202-209` and `ApplicationBranchService.activeUnit` `:89-97` both do this. Copy that rule.
  - **The rules U1 f enforces:** a parent exactly one level up, one root, no cycle, no retiring a unit with ACTIVE children or one an ACTIVE `ACTOR_ROLE` names, and a branch code on create must be an ACTIVE `BRANCH` unit. A deal may keep a branch retired later (U1 f's open question 5).
  - **Config's validator.** `OrgStructureValidator.java:43-52` dispatches on `ORG_UNIT` / `ORG_STRUCTURE` / `ACTOR_ROLE`, reading in-process (`activeLevels()` `:196`, `activeUnits()` `:202`). It is called at submit by `MasterController.java:170` `if (orgStructure != null) orgStructure.validate(masterType, recordKey, payload);` and again under the approval lock by `MasterDataService.java:181-182`. A new rule there reaches both sites with no edit to either file.
  - **The actor's unit.** `ActorDirectory.java:159` `public String orgUnit(String actor)` keeps the posture semantics: fail-closed throws, fail-open is null.
- **The bean pattern (helix-common).** `ActorDirectory.java:67`, `FieldPolicyService.java:44-45` and `Nomenclature.java:38-39` are `@Component @ConditionalOnProperty(name = "helix.config-service.base-url")`, with `HelixRestClients.build("common.<name>", baseUrl)` (`FieldPolicyService.java:60`). config-service sets no such property, on purpose (`config-service/…/application.yml:53-56`), so the bean never instantiates there. decision, workflow and portfolio set it (`application.yml` `:112`, `:62`, `:62`). Masters are read with `GET /api/masters/{type}` (`NoticeMasterReader.java:234`).
- **DOA validation (config).**
  - `DoaMatrixValidator.java:111` `problems(Map<String, Object> payload, Set<String> fxQuotable)`.
  - `ConfigService` calls it at four sites: the dry run `:146`, the draft `:216` (400), sign-off `:683` (409) and readiness `:1121` (`fxQuotable` null).
  - The scoped-level rules are at `:151` (the top tier must be unscoped) and `:264-341` (a scoped level's own checks, and one below the ladder refused).
- **Workflow.**
  - **Stage `when`.** `StageWhen.java:37` `declaresWhen`. `:56-64` keeps every stage when the application cannot be read. `:65-69` builds `Facts.of` from the JSON it is given. `:74-75` never drops the APPROVAL stage. `:87-89` (`asCanonical`) rebuilds a `Facts.of(...)` for a facility-type alias. It is called from `WorkflowEngine.java:227`.
  - **Which JSON it reads.** `WorkflowEngine.java:227-235`: when the caller sent facts, StageWhen reads THOSE (plus jurisdiction and segment), and reads the application (`spreadMakers.application`) only when none were sent. Facts are accepted only from a SERVICE principal (`WorkflowController.java:84-91`). Origination's create sends facts without `branchCode` (`OriginationService.java:407-415`), so on the shipped path StageWhen never sees the application's branch.
  - **Reads stay outside the write transaction.** `DirectoryPin`, `WorkflowEngine.java:238-241` and `:291-292`, comment `read outside (#302)`. The assignment masters are prefetched outside it too: `:245` `masterSnapshot` ("Prefetch the assignment masters (outside any transaction)"), `:250` `pinnedMasters`, `:265` `writeTx`.
  - **The stage-entry mirror.** `WorkflowEngine.java:2558` `fireStageEntryHook` creates `new CreateTaskRequest("WorkflowInstance", applicationReference, "STAGE_" + …, stage.getQueueKey(), …)`, best-effort. It runs INSIDE the transition transactions (called at `:392`, `:1253`, `:1754`, `:2379`), so it can make no outbound read of its own.
  - **The routed owner.** `:746` `isRoutedOwner` admits by `workItems.routesTo(queueKey, actor)`.
  - **The pool code.** `WorkItemService.java:99-100` `@Transactional public WorkItem create`, `:124` `PoolSpec pool = resolvePool(req.queueKey());` (also `:182`, `:228`), `:1085` `resolvePool`, `:1198` `routesTo`.
  - **The pool record.** `WorkflowMasterClient.java:153` `assignmentPool(queueKey)` matches `recordKey` case-insensitively. ASSIGNMENT_POOL is a governance control (`GovernanceControlAuthority.java:69`). No config validator checks its key today.
- **Reports (portfolio `reports/`).**
  - **The datasets.** `ThemeMDatasets.java:23-24` `NOT_STATED` / `NOT_APPLICABLE`; `:58` `register`; `:59` `ScopeRule byDeal = new ScopeRule(List.of("applicationReference"), List.of("counterpartyRef"), List.of());`. Among its eight datasets are PIPELINE `:61` (from origination `/api/applications`, `FieldSpec.money("requestedAmount", "currency")`), TASKS_SLA `:109` (`subjectRef` / `assignee`; rows from `taskRow` `:452-471`) and DECISIONS `:264` (from decision `/api/report-sources/decisions`, which carries `applicationReference`, `ReportSourceController.java:82`).
  - **Twelve datasets in all.** `DatasetRegistry.java:71-206` registers four more, unscoped (`DatasetSpec.of`): EXPOSURE_BOOK, RAROC_TRACKING, RATING_BOOK and EWS_SIGNALS, then `:55` `ThemeMDatasets.register(specs, sources)`. "The existing datasets" below means all twelve.
  - **The read.** `DatasetSpec.java:33` `scoped(...)`; `:45-53` narrows rows to the scope before anything is counted. `ReportsController.java:222` serves `GET /datasets/{key}/rows`.
  - **The scopes.** `ProtectedAction.java:70` `REPORT_DATASET_BANKWIDE` and `:74` `REPORT_DATASET_OWN_BOOK`. No `own-unit` scope exists anywhere.
- **Suite precedents.**
  - `e2e_coi.py:126-138` `author_coi_pack` authors and dual-signs a transient IN-RBI DOA_MATRIX (`pack.author.alice`, `policy.betty`, `modelrisk.carol`) and `:141-151` `restore_original_pack` re-authors the original. Both send `governed(original_payload)` (`scripts/doa_governed.py:24`, imported at `e2e_coi.py:32`): a v1-shaped DOA draft is 400 since P0-3a, so the suite builds its pack the same way.
  - `e2e_config_dimensions.py:102` uses the dry run `POST /config/api/rulepacks/doa-matrix/validate`, `:121` the private jurisdiction `KW-<SUF>`, `:134-136` the materialise helper.
  - `e2e_org_hierarchy.py`: `unit()` `:141`, `seed_actor(…, org_unit=)` `:160`, `free_port` `:247`, `class Private` `:258` (all twelve URLs pinned), `migration_proof` `:338`, and section 5 `:804` (routing byte-identical with and without a branch).

**Priority and cut lines.**
- **Tier 1 (must):** items 1–4, with `e2e_org_routing`.
- **Tier 2 (must):** item 5 (PIPELINE and DECISIONS by unit), with `e2e_org_rollups`.
- **Tier 3:** item 6 (TASKS_BY_ORG), item 7 (stage `when`) and item 8 (pools; the only migration).
- **Cut order:** item 8 first, then 7, then 6. A cut item's key stays refused at authoring (item 3), so nothing is accepted that nothing evaluates. Each cut becomes a written follow-up in handoff §7 with its anchors.
- **If Tier 1 runs long,** Tier 2 is cut whole after Tier 3: item 5 and `e2e_org_rollups` become a §7 follow-up. Tier 1 does not depend on it; item 6 does (it uses item 5's dimensions), and item 6 is cut before it. Tier 1 is never shipped partly. Items 1–4 and `e2e_org_routing` ship together, or the lane ships item 1 and item 2 with every org key refused on every path (item 3 including the DOA level), and routing is the follow-up.
- **Not this week:** the template variant `when` by unit. It needs the placement in `DocGenService.selectVariant` (`:816-818`), and `DocGenService.java` is lane e's alone. The key stays refused there (item 3) and the follow-up goes in §7, together with adding the org spellings to `DocGenService.UNEVALUABLE_SELECTOR_KEYS` (`:844`).

### Items

1. **`com.helix.common.org.OrgUnits` and `OrgPlacement` (helix-common, new).**
   - **The bean.** `@Component @ConditionalOnProperty(name = "helix.config-service.base-url")`. Its client is `HelixRestClients.build("common.org-units", …)` on `@Value("${helix.org-units.base-url:${helix.config-service.base-url}}")`, an `@Value` default with no yml edit; the suite's outage proof points it at a dead port.
   - **Live, with no cache.** It holds no cache, so there is no cache-bus registration and no HA-DR §8 row. State that in handoff §6.
   - **`snapshotStrict()`.** One read of ORG_STRUCTURE/DEFAULT and of the ACTIVE ORG_UNIT records, keeping a unit only when `unitActive` and taking the default line first (the rule above). An unreadable read throws 502 `ORG_UNITS_UNAVAILABLE: <reason>` through `UpstreamErrors.reason`, never an empty tree. It is strict everywhere and never returns null: copy only the GET from `NoticeMasterReader.records` (`:226-245`), not its cache, its in-transaction short-circuit or its stale fallback.
   - **`placementOf(branchCode, snapshot)`** is pure and static on `OrgPlacement`, so it is testable without a stack. It is `PLACED` with the chain `[{code, level}]` from the branch up to the root, at most `MAX_LEVELS` long. Otherwise it is `NOT_STATED` with a reason:
     - `NO_BRANCH`;
     - `BRANCH_NOT_ACTIVE` (no ACTIVE unit holds the code);
     - `NOT_A_BRANCH` (the unit is not at `BRANCH`);
     - `CHAIN_BROKEN` (a parent missing or not ACTIVE, or longer than the levels).
   - **`actorUnit(actor)`** delegates to `ActorDirectory.orgUnit` with its posture.
   - **No name rule.** Never match on a code's spelling (no prefix or "contains" rule). A unit is a record, and an ancestor is a parent link.
   - Regenerate `docs/HTTP-CLIENT-INVENTORY.md` (`scripts/gen_http_client_inventory.py`); `check_http_client_timeouts.py` must pass. The diff touches helix-common: build with `mvn -DskipTests clean package`.
2. **`DealSelector` gains `orgUnits` / `orgUnit` and `orgLevels` / `orgLevel`, accepted only where the caller opts in.**
   - **`keys()` stays exactly as it is.** Leave `LIST_KEYS` (`:58`) and `keys()` (`:69`) unchanged. Add a separate insertion-ordered `ORG_KEYS` and a new `orgKeys()`. Every caller of `keys()` is then byte-identical: the "name one of …" refusal (`:154`), `DecisioningMasterValidator.generatorKeys()` (`:109-111`) and its message, `DoaRouter.scopeOf` / `scopeClause` for a level with no org key, and lane e's charge-schedule rule. `spellings` also answers `orgUnits` / `orgLevels`. `declaresAny` (`:101`) also sees the org keys, so an org-only level is a scoped level (and an org-only top tier is refused by the existing rule, `DoaMatrixValidator.java:145`).
   - **Refused unless the caller opts in.** The existing `closedProblems(selector, path)` and `problems(selector, path)` refuse any org spelling: "`<path>.<key>` is not evaluated on this path: it needs the deal's placement". New overloads with an `orgEvaluated` flag check the shape instead: a string or a list of non-blank strings, each matching `OrgStructurePolicy.UNIT_CODE` / `LEVEL_CODE`. Only `DoaMatrixValidator.scopedLevelProblems` (item 4) and, with item 7, `stageWhenProblems` call them.
   - **`Facts` gains a trailing `OrgPlacement org` component.** `Facts.of(...)` keeps its seven arguments and sets `org` null; `withOrg(OrgPlacement)` returns a copy with the placement. No caller changes. `AutoDecisionEvaluator.dealMap` (`:239`) reads components by name and is unchanged.
   - **Matching.** `mismatch` checks the org keys LAST, after the amount band, so an existing selector's first failing reason is unchanged.
     - `org == null` reads `orgUnits: the deal's placement was not read`.
     - `NOT_STATED` reads `orgUnits: the deal states no branch` (or names the reason).
     - Otherwise the deal matches when a named unit is in the chain. With `orgLevels`, the matching unit's level must also be one of the named levels.
   - **`orgLevels` alone is refused** by the opt-in forms: "orgLevels names no unit". Every placed deal sits under every level above its branch, so on its own it would match every placed deal.
   - **`declaresOrg(selector)`** is a new helper, true when any org spelling is present.
3. **Every path whose evaluator does not read the placement refuses the org keys, through item 2's default forms, with no edit of its own.** A rule pack (a workflow definition, AUTO_DECISION_POLICY, DOA_MATRIX) refuses 400 at draft and 409 at sign-off. A master (ELIGIBILITY_POLICY, DOC_TEMPLATE_MASTER) refuses 400 at submit and 400 again at approval, through the existing gate. Each refusal names the key and says that path does not evaluate it.
   - **Workflow stage `when`:** `stageWhenProblems` (`ConfigService.java:294`, its `closedProblems` call `:300`), until item 7 opts it in.
   - **Template variant `when`:** `variantProblems` calls the default `closedProblems` (`DecisioningMasterValidator.java:79`). The file is U1 lane a's and is NOT edited. `GENERATOR_UNEVALUABLE_KEYS` (`:104-106`), `generatorKeys()` and their message ("state no scheme and no sector", `:83-86`) stay byte-identical because `keys()` does. The generator's side (`DocGenService.UNEVALUABLE_SELECTOR_KEYS`) is the §7 follow-up (lane e's file).
   - **Eligibility scope:** `EligibilityPolicySchema.java:137` calls the default `problems`; no edit. Origination's facts (`EligibilityService.java:238`) carry no placement, so a unit-scoped policy would silently never apply. The evaluator re-runs the same schema (`EligibilityEvaluator.java:131`) and skips a failing record as "invalid payload", so see the preflight below.
   - **Automated-lane scope:** `AutoDecisionPolicyValidator.java:215` calls the default `problems`; no edit.
   - **Lane e's charge schedule** calls the default `closedProblems` (its `ChargeSchedulePolicy`), so after the merge it refuses the org keys with this message and needs no edit.
   - **The DOA level** opts in (item 4). If item 4's routing hunk is not granted (Coordination), `scopedLevelProblems` stays on the default form, so the DOA level refuses them as well, and item 4 is a follow-up.
   - **Preflight, before any code.** The three shape-only paths ignored an unknown key, so an ACTIVE record could already carry an org spelling. A DOA level, an ELIGIBILITY_POLICY scope or an AUTO_DECISION_POLICY scheme scope carrying one would change behaviour after this change: the DOA level would stop raising the authority for an unplaced deal, the eligibility policy would be skipped, and the scheme would REFER. Grep every seed and every ACTIVE record on the stack for any org spelling, and state the result in handoff §6. If one is found, STOP: do not ship item 2, and record it in §8.
4. **DOA scoped level by unit, and committee by unit (decision + config).**
   - **Authoring (config).**
     - **The ACTIVE-unit check.** `DoaMatrixValidator.problems` gains an ACTIVE-unit check for org-scoped levels: each named unit must be an ACTIVE ORG_UNIT whose payload passes `unitActive`, at a named level when `orgLevels` is present. config-service reads them in-process (expose `OrgStructureValidator` `activeUnits()` / `activeLevels()` as a public read; `activeUnits()` returns retired units' payloads too, so the check applies `unitActive` itself).
     - **Where it runs.** All four `ConfigService` sites run it with no `ConfigService` edit, because each calls `doaValidator.problems`: draft 400, sign-off 409, the dry run, and readiness, where it is reported only. Inject `OrgStructureValidator` through an `ObjectProvider`, as `MasterDataService.java:40` does, so no bean cycle forms. Readiness runs the DOA validator only for an INACTIVE pack (`ConfigService.java:1120`), so nothing reports an ACTIVE pack that names a unit retired later (decision 4).
     - **No other new rule.** The existing scoped-level rules apply unchanged: the top tier stays unscoped, and a scoped level below the ladder is refused.
   - **Placement read (decision, new class `DoaOrgPlacement`).**
     - **When it reads.** It reads only when `DoaRouter.hasOrgScopedLevels(doaPack)` (new, beside `:228`): `UpstreamClient.applicationStrict(ref).branchCode()` (new trailing component), then `OrgUnits.snapshotStrict()`.
     - **On an outage.** The route is refused 502 `ORG_PLACEMENT_UNAVAILABLE` before anything is written, as the DOA read is.
     - **The basis.** It puts `routingBasis.orgPlacement` `{status, reason?, branchCode?, chain}` into `exposure.basis()` and returns `facts.withOrg(placement)`.
     - **No org level, no read.** A pack with no org-scoped level reads nothing and adds no key, so it is byte-identical.
   - **The hunks.**
     - **`DecisionService.java`, the lane's one exception (Coordination).** Wrap the two call sites `:515` and `:822` as `orgPlacement.place(dealFacts(inputs, exposure), reference, doaPack, exposure.basis())` (the preview puts the placement in `out`). Add one `@Autowired(required = false)` field after `:2186`. Nothing else in the file changes. `dryApprovalTier` and every H.4 / channel route inherit the placement through `reads.dealFacts()`.
     - **The amendments.** `FacilityAmendmentService.java:234` and `ServicingAmendmentService.java:706` add `.withOrg(…)` under `hasOrgScopedLevels`, and record `orgPlacement` beside `scopedDoaLevel` (`:302`, `:734`). An amount-increasing amendment must never route below the org-scoped level its deal met. `FacilityAmendmentService` builds its facts inside a `@Transactional` propose (`:105` / `:113`), where `upstream.creditInputs` (`:227`) already makes a read. The org read joins that existing posture and adds no new transaction shape; the handoff states it in §6. `ServicingAmendmentService.route` (`:676`, called at `:354` / `:466`) runs before its `tx.execute`, so there the read is outside the transaction.
   - **The router.** In `DoaRouter`, only `scopeOf` (`:113`) and `scopeClause` (`:244`) change: they iterate `keys()` and then `orgKeys()`, so a level with no org key reads byte-identically. `resolve` already lifts a lower scoped routing. A committee by unit is a level such as `{orgUnits: [<zone>], authority: CREDIT_COMMITTEE, committee: true, quorum: 3, committee_label, composition, max_amount, min_grade}`. `enforceCommitteeClass` and `committeeQuorum` apply as to any level.
   - **Not built:** a committee whose members are limited by unit. Voters stay as the gate defines them, and lane f's meetings own attendance. This is a follow-up and an open question.
5. **Rollups: `PIPELINE_BY_ORG` and `DECISIONS_BY_ORG` (portfolio, Tier 2).**
   - **New datasets, existing ones unchanged.** Each is registered beside its base dataset in `ThemeMDatasets.register`, with the base's own scope rule (`byDeal`; DECISIONS' rule). Its rows are the base's rows, built by the same row code (factor it, do not copy it), plus the org dimensions below.
   - **The org dimensions:**
     - `branchCode` and `orgPlacement` (`PLACED`, or `NOT_STATED:<reason>`);
     - `orgPath` (the chain's codes from the root down, joined with ` / `);
     - `orgUnitAtLevel1` … `orgUnitAtLevel9` (the count is `OrgStructurePolicy.MAX_LEVELS - 1`): the unit at `ORG_STRUCTURE` `levels[i]` (level 0 is always the root). A level the deal's chain does not reach reads `NOT_APPLICABLE`, and every org dimension of an unplaced deal reads `NOT_STATED`.
   - **Sources.** The datasets' sources list the owners' reads, including the config ORG read. DECISIONS_BY_ORG joins each decision's `applicationReference` to the application list (`ReportSourceClient.list(...)`, origination `/api/applications`), as the reader already reads.
   - **On an outage.** Either read unreadable is 502, never zero rows. The existing twelve datasets (ThemeMDatasets' eight and `DatasetRegistry`'s four) gain no field, no source and no new outage.
   - **Money.** It stays `FieldSpec.money(…, "currency")`, so the engine's MIXED / NOT_STATED rule decides every total, and nothing adds two currencies.
   - **No new reader scope** (no `-own-unit`; that is U3 lane b's, which consumes `OrgUnits`). An own-book reader sees exactly its own-book rows of the base dataset, with dimensions.
6. **`TASKS_BY_ORG` (Tier 3).** This is TAT by unit: TASKS_SLA's rows (`taskRow`) plus the item 5 dimensions, where `subjectRef` names an application of record. Any other task reads `orgPlacement` `NOT_APPLICABLE`. `ageHours`, `slaHours`, `slaState` and `slaBreached` equal TASKS_SLA's. workflow's own `/api/tasks/tat` and `/mis` are unchanged.
7. **Stage `when` by unit (workflow, Tier 3).**
   - **When it reads.** `StageWhen.filter` adds the placement only when the definition declares an org key in some `when` (`declaresOrg`). The read is made outside the write transaction, as `DirectoryPin` does.
   - **Where the branch comes from.** On the shipped path the facts are origination's SERVICE facts, which carry no `branchCode` (`OriginationService.java:407-415`), and StageWhen then never reads the application (`WorkflowEngine.java:227-235`). Read with the existing rule alone, the feature would be vacuous. So the branch is the SERVICE facts' `branchCode` when present (facts are trusted only from a SERVICE, `WorkflowController.java:84-91`). Otherwise it is the application's `branchCode` (`spreadMakers.application`), read only when an org key is declared. Origination's facts stay as they are: the lane edits no origination file.
   - **Keep the placement through the alias path.** `asCanonical` (`StageWhen.java:87-89`) rebuilds a `Facts.of(...)`; it must carry `.withOrg(facts.org())`, or an aliased facility type silently drops the org match.
   - **Never dropped on doubt.** A stage whose `when` names an org key is KEPT when the placement is `NOT_STATED`, cannot be read, or the org read fails. This is the existing rule for an unreadable application (`:56-64`) and for the Sharia stage.
   - **A placed deal** keeps the stage or excludes it by the match, with the reason in `excluded`. The APPROVAL stage is never dropped.
   - **Authoring.** `stageWhenProblems` switches to the opt-in `closedProblems`. It is `static`, so item 4's ACTIVE-unit check runs as an instance step beside its two calls (draft `:268`, sign-off `:718`). Those are lane a's other two hunks in `ConfigService.java`, each away from lane b's CAPITAL_SA blocks. Every other path keeps item 3's refusal.
8. **Pools by unit (workflow, Tier 3, the migration).**
   - **The pool record.** A unit pool is the ASSIGNMENT_POOL record `<queueKey>@<UNIT>`. `OrgStructureValidator` gains the ASSIGNMENT_POOL branch: the suffix must name an ACTIVE ORG_UNIT (400), and an ORG_UNIT that an ACTIVE unit pool names cannot be retired (400 at submit and again under the approval lock), as U1 f does for ACTOR_ROLE.
   - **Choosing the pool.** `fireStageEntryHook` runs inside the transition transactions, so it may not read anything itself. Extend the existing prefetch instead: where `masterSnapshot` (`:245`) is taken outside the transaction, and only when some ACTIVE ASSIGNMENT_POOL record starts with `<queueKey>@`, also read the placement there and pin it beside the snapshot (`pinnedMasters` `:250`, `writeTx` `:265`). The hook reads only the pinned value. The nearest unit pool up the deal's chain wins; with none, or an unplaced deal, the queue's own pool is used, as today.
   - **The column.** The chosen key is stored on the WorkItem: `work_items.pool_key`, nullable, with no backfill, where NULL means the queue's own pool (every row at the cut). `resolvePool` reads the item's pool key. `routesTo(queueKey, actor)` (`:1198`) and `isRoutedOwner` (`:746`) check a QUEUE, not an item, today, so they gain an item-aware form that reads the open stage item's `pool_key`. A NULL key gives exactly today's answer.
   - **Admission by role.** A unit pool's role-based admission also needs the actor's `orgUnit` to equal the pool's unit exactly; named members are admitted as today.
   - **On an outage.** A placement or directory outage creates the item OPEN and unassigned with `poolBasis: ORG_UNREADABLE`, and admits nobody through the pool. That is never wider than today, and `isRoutedOwner` is only ever an extra admission.

**Suites.** Both are registered after `e2e_org_hierarchy` (`run_regression.py:146`), each within the 900 s default (`:398`, `:411`). Each builds its own unit tree with a run suffix through maker-checker, under the shipped HO / ZONE / REGION / BRANCH structure, where a unit's parent is exactly one level up: under the seeded root, two zones each with one region, two branches under the first zone's region and one under the second's. It also makes a probe `ACTOR_ROLE` with `orgUnit`. In `finally` it first restores any transient pack (so no ACTIVE pack names the tree), then clears the probe actor's `orgUnit` and retires the tree bottom-up, where U1 f's rules allow (a unit with ACTIVE children, or one an ACTIVE ACTOR_ROLE names, cannot be retired).
- **`scripts/e2e_org_routing.py` (Tier 1; Tier 3 cases when built).**
  - **Control.** Before any org pack is in force, deals at a branch, elsewhere and with no branch route with no `orgPlacement` key, and their basis equals section 5's control.
  - **Authoring.** Each of these is refused through the dry run, the draft (400, nothing drafted) and the sign-off (409):
    - an unknown unit, a retired unit, `orgLevels` alone, `orgLevels` naming the wrong level, a malformed code;
    - a scoped level below the ladder;
    - a unit retired between draft and sign-off (409).
  - **Routing under a transient IN-RBI pack** (the `e2e_coi.py:126-151` pattern, built with `doa_governed.governed`) with one org-scoped committee level for the suite's zone:
    - a deal under the zone routes `CREDIT_COMMITTEE`, committee mode, quorum `max(2, 3, default)`, the label, the rule text's ` [scoped level; orgUnits …]`, and `scopedDoaLevel.scope.orgUnits`, with `orgPlacement` PLACED and its chain;
    - a deal under the other zone and a deal with no branch route the ladder (their authority and rule equal the control's), with `orgPlacement` PLACED / NOT_STATED `NO_BRANCH`;
    - the no-branch deal's counterparty carries a `homeBranchCode` under the zone, which proves there is no fallback;
    - a deal whose branch is retired after creation is `BRANCH_NOT_ACTIVE` and routes the ladder.
  - **Preview, amendment, automated lane.**
    - The exposure-norms preview agrees.
    - An amount-increasing facility amendment on the zone deal records the same level and placement.
    - The automated lane's dry tier reads the same facts (`reads.dealFacts()`, `DecisionService.java:297`), so an approving scheme over the zone deal REFERs `APPROVAL_AUTHORITY:`. Assert it only if `e2e_auto_decision_approve`'s APPROVE_AND_DECLINE recipe fits the time budget; otherwise handoff §4 says it did not run and why, and the mutation "skip the placement read" stands for it.
  - **Outage** (a `Private` decision-service). `Private.boot` (`e2e_org_hierarchy.py:266-270`) strips every `HELIX_*` variable and pins all twelve `*_SERVICE_URL`s to a DEAD port. Pass, as `extra` arguments, `--helix.org-units.base-url=` the dead port, and re-point only the reads the route makes before the placement to the shared stack: config, origination, risk, limit and counterparty (re-check `readRoute` `:452-515` at `<cut>`). Leave `WORKFLOW_SERVICE_URL` on the dead port. Route on it only where the answer must be a refusal. If a planted fail-soft mutation lets a route through, it writes only to the private store and convenes no gate on the shared engine. A lifecycle event it sends is re-read by the shared origination against the SHARED decision's history and refused (`LIFECYCLE_EVENT_MISMATCH`), so the deal's status cannot move; the suite asserts that. The private store also holds none of the shared deal's earlier rows, so reroute guards that read them are blind there. That is a second reason never to route a shared deal on it for real.
    - routing the zone deal is 502 `ORG_PLACEMENT_UNAVAILABLE`, the private store holds no decision row, and the shared deal's status is unchanged;
    - the exposure-norms preview of the zone deal is 502 too;
    - after the restore (so the IN-RBI pack has no org level), the zone deal's preview on the outage boot is 200 with no `orgPlacement`, which proves no read. Do not use an AE-CBUAE deal for this: U1 a ships AE-CBUAE hidden from onboarding (`JurisdictionAvailabilitySeeder`).
  - **Refusals elsewhere:** a stage `when`, a variant `when`, an ELIGIBILITY_POLICY scope and an AUTO_DECISION_POLICY scope naming `orgUnits` are each 400, and nothing is written. The existing refusals for an unknown selector key and for a scheme in a variant `when` read byte-identically to `<cut>`'s (pinned in the suite).
  - **Restore.** The original IN-RBI payload is re-authored and compared canonically, and the control route is byte-identical again. A probe deal's rating, pricing, capital, ECL, exposure and status are byte-identical before and after.
  - **Tier 3, stage `when`:** in a private jurisdiction `KW-<SUF>` (the `e2e_config_dimensions.py:120-140` pattern), materialise fresh references through its `mat()` helper as `system.origination-service`, with SERVICE facts carrying `branchCode`. A real deal already has an instance, so `materialise` would only return it. The zone reference keeps the stage, the other zone's excludes it with the reason, and a reference with no branch keeps it. The application-read fallback needs a store with no instance for a real deal, so it runs on a `Private` workflow (own store; config and origination re-pointed to the shared stack). There, `mat()` of a REAL zone application's reference, with facts that carry no `branchCode`, is decided by the application's branch. Rebooted with its org URL dead, the same private workflow keeps the stage for a fresh reference.
  - **Tier 3, pools:**
    - a `<queue>@<zone>` pool routes the zone deal's stage task to the zone officer (`pool_key` set) and the other deal's to the queue pool;
    - the zone officer is a routed owner on the zone deal only;
    - a role holder placed elsewhere is not admitted;
    - retiring the zone while the pool is ACTIVE is 400;
    - the outage (the private workflow with its org URL dead) gives an OPEN item with `ORG_UNREADABLE`;
    - the rows-present proof of `V1.400` (`migration_proof`): existing rows are NULL and byte-identical.
- **`scripts/e2e_org_rollups.py` (Tier 2; TASKS_BY_ORG when built).**
  - **Rows.** Each new dataset's rows, row by row, equal the base dataset's row for the same reference on every base field. Its org dimensions equal the suite's tree, with NOT_STATED for the no-branch deal and NOT_APPLICABLE below its depth.
  - **Totals.** A run grouped by `orgUnitAtLevel1` with SUM(`requestedAmount`) equals the zone's deals in one currency. One second-currency deal in the zone makes the total null, MIXED, with a warning; PER_ROW with `currency` gives each currency's figure.
  - **Scope.** The own-book RM sees exactly its own-book PIPELINE references; bank-wide sees all; neither is 403; no X-Actor is 400. `powerbi.reader` reads `/rows` and is 403 `READ_ONLY_PRINCIPAL` on a write.
  - **Existing datasets.** All twelve existing datasets' field lists and `sources` equal those at `<cut>` (pinned in the suite), and the dataset list grows by exactly the new keys.
  - **Outage.** On a `Private` portfolio whose org URL is dead (`--helix.org-units.base-url`), with origination, decision, workflow and config re-pointed to the shared stack so the base datasets can read, the new datasets are 502 naming the read, and PIPELINE is 200.
  - **Figures of record** are byte-identical.
- **Run unchanged:** `e2e_org_hierarchy`, `e2e_config_dimensions`, `e2e_doa_matrix_validation`, `e2e_committee_ladder`, `e2e_decisioning`, `e2e_exposure_norm_escalation`, `e2e_amendment`, `e2e_servicing_amendments`, `e2e_eligibility`, `e2e_auto_decision_approve`, `e2e_reporting_exports`, `e2e_coi`, `e2e_rationale_precedent`, `e2e_postgres_profile`, `check_migration_parity.py`.

**Shared files: lane a's anchors** (verbatim; see "Coordination" in the common brief).
- **`scripts/run_regression.py`:** both suites after `e2e_org_hierarchy` (`:146`), one hunk. `e2e_lifecycle_rekyc` (`:330`) stays LAST. The early lanes' anchors (`e2e_committee_ladder` `:196`, `e2e_cross_lingual` `:282`, `e2e_fx_persistence` `:285`, `e2e_bilingual_documents` `:295`) are far from it.
- **`docs/HTTP-CLIENT-INVENTORY.md`:** regenerated for `common.org-units`. Lanes c, e and f also regenerate it, and the integrator regenerates it after the merge.
- **Decision `UpstreamClient.java`:** the trailing `branchCode` component of `LoanApplicationRefDto` (`:681-682`) only. No early lane edits the file.
- **`ConfigService.java` (lane b also edits it):** item 7 only, inside `stageWhenProblems` (`:294-300`) and beside its calls at `:268` / `:718`. Lane b's hunks are the CAPITAL_SA blocks just above `return doCreateDraft(` and in the sign-off checks.
- **`OrgStructureValidator.java` (U1 f's; the second exception under "Coordination"; no early lane edits it):** a public read of `activeUnits()` / `activeLevels()`, and with item 8 one `else if` branch in `validate` beside the ACTOR_ROLE one (`:49-51`).
- **Frontend:** none. Routing shows the existing `ruleApplied` text, which names the org keys. No new master type is added, so `Masters.tsx` and `screens.ts` are untouched and no browser suite is due. If the lane does change a screen, it adds a browser suite and takes `screens.ts` lines only through lane f (the single owner).

**Do NOT edit:**
- **Files other lanes own:** `DocGenService.java`, `ClauseTexts.java` and `charges/` (lane e); `NotingService.java`, `PortfolioController.java` and `DecisionController.java` (lane b); `CommitteeMeeting*`, `PrintService.java`, `screens.ts`, `screen-loaders.ts` and `workbenches.ts` (lane f).
- **The refusing validators:** `DecisioningMasterValidator.java` (U1 lane a's), `EligibilityPolicySchema.java` and `AutoDecisionPolicyValidator.java`. Item 2's default forms refuse the org keys there.
- **Scope and RBAC code:** `ProtectedAction.java` (no new action); `DecisionMemoryScope.java`, `OpportunityService.java`, `ReportScopeResolver.java` and `ScopeRule.java` (lane a owns them in U2 and changes none: rollups are not a scope).
- **Shared plumbing:** `MasterController.java` (reached through `:170`), `MasterDataService.java` (through `:181-182`), `MasterSeeder.java`, `RulePackSeeder.java`, origination `dto/Dtos.java`, `LoanApplication.java` and `OriginationService.java` (no origination file at all), `CreditInputsDto` (`ChannelDecisionService.java:800`), `ApplicationBranchService.java`; every `application.yml`; `_ai_safety_harness.py`, `airgap_check.py` (no external path).
- **Docs:** `docs/DEPLOYMENT-HA-DR.md` (no new lock or in-JVM state; say so in §9); `CLAUDE.md`.
- **`DecisionService.java`,** beyond the three granted lines.

**Mutation proofs:** plant each, see the suite fail naming the case, then revert.
- `mismatch` ignores `orgUnits`: the other zone's deal routes to the committee.
- A no-branch deal is placed by the counterparty's `homeBranchCode`: the no-branch deal routes to the committee.
- Skip the placement read: the zone deal routes the ladder.
- Make the read fail-soft: the outage boot's zone route is not `ORG_PLACEMENT_UNAVAILABLE`. It routes the ladder into the private store, or fails later on the dead workflow URL.
- Read the placement for every pack: the post-restore preview on the outage boot is 502.
- Drop the ACTIVE-unit check: the unknown-unit draft is accepted.
- Let the default `problems` accept org keys: the ELIGIBILITY_POLICY and AUTO_DECISION_POLICY drafts are accepted.
- Let the default `closedProblems` accept org keys: the variant `when` record and the stage `when` draft are accepted.
- Append the org keys to `keys()`: the existing-message pin (an unknown selector key, a scheme in a variant `when`) fails.
- Skip the amendment's `withOrg`: the amendment routes below the committee.
- Drop the DECISIONS join: the zone decision's dimensions read NOT_STATED.
- Add a field to PIPELINE: the existing-datasets pin fails.
- Tier 3: drop "kept on doubt": the no-branch deal loses the stage. Drop the application-read fallback: the real zone deal on the private workflow keeps the stage only by doubt, and its `excluded` reason is the not-stated one. Drop `withOrg` in `asCanonical`: a zone reference whose facility type is an alias loses a stage whose `when` names both a facility type and the zone (the suite carries that case). Admit role holders from any unit: the officer placed elsewhere is admitted.

**Coordination: what the revised common brief carries for lane a.** Both exceptions below are GRANTED in the common brief's "Revision 2: lanes a and d"; the fallbacks they name ("If the revision does not grant …") do not apply.
- **The exception.** `DecisionService.java` is on "Files no lane edits". Lane a needs three lines there (`:515`, `:822`, one field after `:2186`); no early lane edits the file (verified against b, c, e, f). If the revision does not grant them, item 4 stops at the validator, the DOA level refuses org keys too (item 3), and the routing is a §7 follow-up.
- **The second exception: a U1-owned file.** The common brief says "No U2 lane edits any other U1-owned file". Lane a needs U1 lane f's `OrgStructureValidator.java` for two things: a public read of `activeUnits()` / `activeLevels()` (item 4), and, with item 8 only, one `else if` branch in `validate`. No early lane edits it. If the revision does not grant it, item 4's ACTIVE-unit check reads the units through `MasterDataService.listActive` in its own class instead, and item 8 is cut. The new classes in helix-common `org/` (beside U1 f's `OrgStructurePolicy` / `OrgBranches`) are new files, not edits.
- **Lane a's single-owner files:** `DealSelector.java`, `DoaRouter.java`, `StageWhen.java`, the workflow pool code (`WorkItemService.java`, `WorkflowEngine.java`'s hook and routed owner, `WorkflowMasterClient.java`), `ThemeMDatasets.java`, `DoaMatrixValidator.java`, `ConfigService.java`'s `stageWhenProblems` (item 7 only; lane b holds its CAPITAL_SA blocks), `FacilityAmendmentService.java`, `ServicingAmendmentService.java` and the new `org/` classes. Lane d's brief must not take any of them.
- **The branch name** above, and the reference regression count at `<cut>` (the integrator's).

**Decisions taken** (each the conservative choice, and each an open question in handoff §8):
1. **The deal's unit** is the application's `branchCode`, never the counterparty's `homeBranchCode`, with no fallback.
2. **No placement, no match:** an unstated placement matches no org key, so a DOA level falls to the ladder (as a missing segment does) and a pool to the queue's own pool. A stage is kept (never dropped on doubt).
3. **`orgUnits` is a subtree match,** and `orgLevels` only qualifies it.
4. **A retired unit:** a pack naming it is refused at draft and sign-off; an ACTIVE pack is not re-judged and its level matches nothing. Nothing reports it: readiness checks only an inactive pack (`ConfigService.java:1120`), so the handoff states this in §6 and the report is a §7 follow-up. Retiring a unit an ACTIVE DOA / workflow pack names is not blocked. A unit pool's unit cannot be retired.
5. **A branch reassigned after routing** does not move the recorded route; a re-route reads it live.
6. **Rollups are new datasets** with level-index dimensions, not new fields on the existing datasets. The alternative, one row per deal per level behind a required level filter, is an engine change.
7. **The noting, ICR, collections and servicing-concession routes** stay on the unscoped ladder, as for every scoped level today.
8. **A unit pool admits by role** only for actors whose `orgUnit` is exactly the pool's unit.
9. **The template variant by unit** is not built this week (lane e's file).
10. **A stage `when`'s branch** is the SERVICE facts' `branchCode` when sent, else the application's, read live. It is never the counterparty's, and origination's facts are not changed.
11. **An org spelling already on an ACTIVE record** of a shape-only path (the preflight in item 3) stops the lane before item 2 ships. Nothing is migrated or re-judged automatically.

**Proposed CLAUDE.md text:** one bullet after "Reason codes, scoped DOA levels, stage `when`, template variants are optional overlay keys". It says:
- the `DealSelector` keys `orgUnits` / `orgLevels` (outside `keys()`, refused by the default `closedProblems` / `problems`, accepted only where a caller opts in) place a deal by its application's `branchCode` through helix-common `OrgUnits` (ORG_STRUCTURE / ORG_UNIT read live, ACTOR_ROLE `orgUnit`), never a name rule and never the counterparty's home branch, and an unplaced deal matches none;
- a DOA level naming them only raises the authority, records `routingBasis.orgPlacement`, and is read strictly (502 `ORG_PLACEMENT_UNAVAILABLE`) only when the pack declares one, so a pack without one is byte-identical;
- a path that does not read the placement refuses the keys at authoring;
- the `*_BY_ORG` datasets roll up by unit with the existing scopes, and there is no `-own-unit` scope;
- the suites are `e2e_org_routing` and `e2e_org_rollups`.

**What the handoff must contain** (the common brief's §1–§9, plus):
- §3: the block numbers left unused on decision, portfolio, config and, if item 8 is cut, workflow.
- §6: every output that is not byte-identical: the new basis key appears only under an org pack, and the new refusal names an org key on a path that does not evaluate it. No existing message changes, because `keys()` does not. Also: the preflight's result (item 3) and the facility amendment's org read inside its existing transaction (item 4).
- §7: the variant `when` follow-up, any cut item, the committee-membership-by-unit follow-up, the retire-a-unit-named-by-a-pack follow-up, and the readiness report of an ACTIVE pack naming a retired unit (decision 4).
- §9: the CLAUDE.md bullet, "no HA-DR row", and no `requireGlobal` line (ORG masters are U1 f's).
