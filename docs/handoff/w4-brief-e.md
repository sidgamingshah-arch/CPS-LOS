# BDB fast build, week 4, lane e: brief

Read `docs/handoff/w4-brief-common.md` first; its rules bind this lane.

**Lane e: Theme T at full depth. Close the engine's side door for Sharia votes. Classify Islamic types strictly, bank aliases included. Offer the types in the pickers only where a jurisdiction enables them. Add a governed commodity-broker adapter for Murabaha: the sale can never precede the bank's confirmed ownership, and the money waits for the sale. Re-open the Sharia review as round N+1 for an amendment, for a concession and after a decision. Prove one round per (reference, round) on PostgreSQL. Add optional Islamic capital and the Musharaka profit-sharing ratio as an entered term. Built in a fixed priority order with cut lines.**
Branch `claude/bdb-w4-e-islamic`. Migration block `310`–`319`. Handoff `docs/handoff/w4-lane-e.md`.

Scope: plan Theme T (`docs/RFP-ROADMAP-PLAN.md` §5 and the week-4 row e), and `docs/handoff/w3-lane-e.md` §6–§8. Its decisions stand. Its open questions 1, 1a, 3, 4, 5, 7 and 8 are answered here conservatively. Build on:
- **vocabulary:** helix-common `IslamicContract` (`literal`, `of`, `ofAll`, `composition` → NONE / ISLAMIC / MIXED) and `FacilityTypeResolver` (cached 60 s, stale on an outage, literal-only when never fetched; `canonicalFor`, `isCanonical`, `vocabularyStatus`, `invalidate`); config `FacilityTypeRegistry` (an alias never shadows a literal key); `IslamicFacilityMasterValidator.validate(masterType, recordKey, payload)`, which `MasterController.gate()` already calls for EVERY master type at submit and approve; `CodeValueController` and `CodeValueReader.values`.
- **the Sharia gate:** decision `ShariaReviewService` (`verdict`, `routeGate`, `convene`, `opinion`, `fingerprint` = `sharia-fingerprint/2`; `ClusterLock decision.sharia-convene`; `KeyedLock` `sharia-review` / `sharia-opinion`); V99.8.250 (`ux_sharia_reviews_round`, `ux_sharia_opinions_voter`); `ApprovalGateClient`; `DecisionService.shariaGate`, which calls `routeGate` and needs no edit.
- **engine:** `WorkflowEngine.recordApprovalInTx` / `voteAction(stage)`, `StageWhen.filter`, `POST /instances/{ref}/approval-gates/{key}/record`, V1.250.
- **pricing and capital:** risk `IslamicPricingService.block` (`detail.islamic.facilities[].figures.deferredSalePrice`; Musharaka `profitSharingRatio` NOT_STATED); `PricingExceptionService` (`APPROVED`, `decidedAt`; `GET /risk/api/risk/{ref}/pricing/exception`); `RiskService.computeCapital`, `CapitalEngine`; helix-common `IslamicPricingSchema` (the model for a capital schema).
- **money and amendments:** `CadService.limitRelease`, `DisbursementService.release`, `FacilityAmendmentService` (`proposeInternal`, `approve`).
- **connectors:** helix-common `ingest` (`SourceSystem`, `Connector`, `IngestionGuard` on decision's `ingestion_records`); the DMS and E1 `notServedBecause`; `LlmEgressPolicy`, `LlmEgressAllowlistValidator`, `HelixRestClients`; the D3 hub's refusal pattern (`ExternalDataHub`).
- **tests and content:** `e2e_islamic_finance` (private stack), `stackfree_islamic_finance.mjs`, `e2e_postgres_profile.py` (`parallel`, `pg.rows`, `pg.psql`, the second decision instance `UB`); `config/jurisdiction-packs/BH-CBB/islamic-finance.json` (`loaded: false`).

This lane makes no model call and changes no prompt.

**Priority and cut lines.** Build the tiers in order.
- Each tier ends regression-green and committed before the next one starts. The handoff names the last tier reached.
- A cut item lands only as a written follow-up (scope, anchors, acceptance assertions), never as a stub.

1. **T1 (must): the board's door and the vocabulary.** [T1a] the engine refuses a direct `SHARIA_BOARD_VOTE` (workflow V1.310); [T1b] strict classification and the alias guard; [T1c] jurisdiction-scoped picker values.
2. **T2 (must): the commodity-broker adapter for Murabaha:** decision V99.8.310, the money gates, the `BROKER` egress channel and `CommodityMurabahaCard`.
3. **T3 (must): re-review as round N+1:** amendment rounds, post-decision re-review rounds, pinned concessions, `SHARIA_REVIEW_POLICY`, and decision V99.8.311.
4. **T4 (should): the PostgreSQL proof** of one round per (reference, round), plus T2 / T3's new invariants.
5. **T5 (should): Islamic capital,** an optional `islamic` block on `CAPITAL_SA`.
6. **T6 (should): the Musharaka profit-sharing ratio** as an entered, two-person term, with origination V106.310.
7. **Cut first** (written follow-ups only): early settlement (the Murabaha rebate, Ijara early termination); an inbound broker confirmation door and a confirmation sweep; Tawarruq (the customer's on-sale); an Islamic-figures what-if for an amendment's terms; a SERVICE-only `openApprovalGate` for a Sharia stage; broker authentication.

**Shared files: lane e's anchors.**
- Never move, reflow or re-punctuate a neighbour's lines. Each hunk sits at least one unchanged line from another lane's.
- The coordinator may reassign an anchor; follow it if so.

**`FacilityAmendmentService.java`** (lane a also extends it).
- Replace ONLY lane e's week-3 block in `proposeInternal`: from `// Theme T: an Islamic facility was reviewed by the Sharia board on its amount and tenor; amending it needs a` to the closing brace of its `throw ApiException.conflict("SHARIA_REREVIEW_REQUIRED: ...")`.
  - In T1 the block's `IslamicContract.of(...)` becomes `ofStrict(...)`.
  - In T3 the block refuses only a Murabaha facility with a commodity trade (409 `MURABAHA_TRADE_EXISTS`); every other proposal goes through.
- In `approve`, ONE line directly after `requireAuthorityRank(actor, a.getRequiredAuthority(), a.getId());` and before `// Apply to the systems of record`: `requireShariaAmendmentApproved(a);`.
- The private method and its `@Autowired(required = false) ShariaReviewService` field go in ONE hunk, directly after `private com.helix.common.facility.FacilityTypeResolver facilityTypes;`.

**`ConfigService.java`** (T5).
- A `CAPITAL_SA` draft block directly after the PRICING draft block (`// Theme T2: the optional \`islamic\` block ...`), before `return doCreateDraft(jurisdiction, type, code, payload, effectiveFrom, author, rationale, extra, null);`.
- The sign-off block directly after the PRICING sign-off block (`"PRICING sign-off refused — %d islamic problem(s): %s"`), before `boolean activating = c == Control.POLICY ? ...`.
- Lane b's NPA blocks sit before the WORKFLOW_DEFINITION blocks, so the hunks never touch.

**`ProtectedAction.java`.**
- Append after `SHARIA_BOARD_VOTE("sharia-board-vote", Set.of("SHARIA_BOARD"))`; its `;` becomes `,`. Lanes a, b, c and d insert mid-enum.
- The new actions, each with a javadoc: `COMMODITY_MURABAHA_TRADE` (TREASURY_OPS), `COMMODITY_MURABAHA_SELL` (CREDIT_OPS, CAD_OPS), `ISLAMIC_TERM_ENTER` (RM, CREDIT_OPS), `ISLAMIC_TERM_CONFIRM` (CREDIT_OFFICER, CREDIT_HEAD). Seeded actors already hold these roles, so `MasterSeeder` is untouched.

**`scripts/run_regression.py`.** The new suites go directly after the `("e2e_islamic_finance", ...)` entry and before `("e2e_bahrain_pack", ...)`. `e2e_lifecycle_rekyc` stays LAST.

**`scripts/airgap_check.py`.** Lane b edits the egress tuples and the `check_live` `for` line; lane f adds `check_dms_credentials`. Lane e stays off all of those lines:
- a new `check_broker_egress(env, internal, rep)` (check `EGRESS_BROKER`; returns `{"BROKER": hosts}`) directly before `def check_connectors(env, internal, rep):` (coordinator: moved from `def check_llm`, whose two blank lines above sit directly under lane b's edited tuple line `             ("HELIX_SCAN_EGRESS_ALLOWED_HOSTS", "SCAN"), ("HELIX_DATA_EGRESS_ALLOWED_HOSTS", "DATA"))}`; a diff can slide a new function's blank lines up against it and conflict). Lane f's function goes before `def check_modules`, 25 lines below;
- the `EGRESS_*` docstring line (`every boot egress allow-list (LLM / OCR / SCAN / DATA) ...`) is lane b's: do not edit it; your one docstring line (below) names `EGRESS_BROKER` and `LIVE_COMMODITY_BROKER`;
- in `run`, `    lists.update(check_broker_egress(env, internal, rep))` directly after `    lists = check_egress(env, internal, rep)`;
- in `check_live`, a separate `COMMODITY_BROKER` loop (check `LIVE_COMMODITY_BROKER`; unapproved or inactive records are skipped). It goes directly after the existing loop's last line `                "; ".join(outside))`;
- one docstring line directly after `                  LLM_EGRESS_ALLOWLIST / EXTERNAL_DATA_PROVIDER records, name no outside host`.

**`scripts/e2e_airgap_check.py`** (not hot).
- The plant `({"HELIX_BROKER_EGRESS_ALLOWED_HOSTS": "broker.example.com"}, set(), "EGRESS_BROKER"),` goes directly after the `"OCR"` plant (`({"HELIX_OCR_PROVIDER": "http", ...}, set(), "OCR"),`).
- A separate `check(... "EGRESS_BROKER" in ids ...)` goes directly after the step-1 set check, before `print("\n-- 2. each planted failure is named --")`.

**`frontend/src/ui.tsx`.** `CodeSelect` only: a `jurisdiction` prop on a new line directly after `applyMasterDefault = true,`, `jurisdiction?: string;` at the end of its prop type, and its `useCodes` call passes it.

**`frontend/src/api.ts`.**
- `codeValues.get: (domain: string) => ...` gains an optional `jurisdiction` query parameter.
- The T3 methods go INSIDE `export const sharia = {`.
- A new `commodity` namespace goes directly after the `sharia` namespace's `};`, before `// ---- downstream export feeds (ERM · Finance/GL · CPR) ----`.

**`frontend/src/pages/DealWorkspace.tsx`.**
- `import { CommodityMurabahaCard } from "./CommodityMurabahaCard";` directly after `import { ShariaBoardCard } from "./ShariaBoardCard";`.
- The card mounts inside `<section id="ws-sharia" className="ws-anchor">`, directly after the `<ShariaBoardCard ... />` element.
- `FacilityModal`'s `<CodeSelect domain="FACILITY_TYPE" ...>` gains `jurisdiction={...}` in place, on its existing line (no reflow).

**Expected overlaps with lane b** (CBS). Coordinator's resolution:
- `public enum Channel { LLM, OCR, SCAN, DATA }` becomes `public enum Channel { LLM, OCR, SCAN, DATA, BROKER }`. Change only that line, never the enum's javadoc above it. Lane b adds `CBS` to the same line: this is the ONE planned textual conflict of the week, and the integrator resolves it to `{ LLM, OCR, SCAN, DATA, CBS, BROKER }`.
- `LlmEgressAllowlistValidator`: replace the same three lines lane b replaces, with the byte-identical text below, so the file merges cleanly as an identical edit (12 / 12 / 16 spaces of indentation as today; no import or member is added; lane b alone edits the class comment):
  - `            throw bad(recordKey, "payload.channels is required: a list of LLM, OCR, SCAN and / or DATA");` becomes
    `            throw bad(recordKey, "payload.channels is required: a list of " + com.helix.common.web.HumanText.list(List.of(LlmEgressPolicy.Channel.values())));`
  - `            if (!List.of("LLM", "OCR", "SCAN", "DATA").contains(s)) {` becomes
    `            if (java.util.Arrays.stream(LlmEgressPolicy.Channel.values()).noneMatch(x -> x.name().equals(s))) {`
  - `                throw bad(recordKey, "channel '" + c + "' is not one of LLM, OCR, SCAN, DATA");` becomes
    `                throw bad(recordKey, "channel '" + c + "' is not one of " + com.helix.common.web.HumanText.list(List.of(LlmEgressPolicy.Channel.values())));`

Every other `LlmEgressPolicy` edit avoids lane b's lines:
- the broker boot list is an `@Autowired` `@Value` setter, `helix.llm.egress.broker-allowed-hosts:${HELIX_BROKER_EGRESS_ALLOWED_HOSTS:<loopback>}`, directly before `/** The boot property that lists a channel's hosts. */`;
- an instance initializer gives a policy built outside Spring the loopback default. No constructor changes shape;
- `case BROKER -> "helix.llm.egress.broker-allowed-hosts";` is the FIRST case, directly after `return switch (channel) {`.

**Not hot, but anchored:**
- `SourceSystem.java`: `APPLICATION_INTAKE` gains `,`, then a javadoc and `COMMODITY_BROKER`.
- `CadService.java`: one call directly after the MOE-perfection block (`if (perfection.limitReleaseBlocked(c.getApplicationRef())) { ... }`), before `LimitReleaseOutcome released = releaseLimits(c.getApplicationRef(), actor);`. Coordinator: put the call directly after the block's closing `        }`, above the comment `// The limit-service side FIRST, outside any transaction ...`; the optional `ShariaMoneyGate` field goes directly above `limitRelease`'s javadoc (its `/**` opening `CAD limit release: the checker's act ...`), never between a javadoc and its method.
- `DisbursementService.java`: one call in `release`, directly before `requoteFxAtRelease(d);`. Coordinator: the optional field goes directly after the marker `    // ============================================================ release` (above `release`'s javadoc). Lane a edits `request` only (its field after the `// ============================================================ request` marker, its guard after `roles.require(actor, ProtectedAction.DISBURSEMENT_REQUEST);`), 300 lines above.
- `e2e_postgres_profile.py` (lane e's this week; lanes b and f leave it):
  - the T4 block goes directly after the ELIGIBILITY_POLICY restore `call(U("config"), "POST", f"/api/masters/records/{(er2 or {}).get('id')}/approve", actor="config.checker")`, before `# ================================================================= 6. database backstop`;
  - its insert checks go directly after `check("a duplicate notification key inserted straight into PostgreSQL is refused by uq_notify_idem", refused)`, before `# ================================================================= 7. runtime twin rule`.
- `docs/DEPLOYMENT-AIR-GAPPED.md` §1: the broker row directly BEFORE `| External data connectors (D3) |`. Lane b's CBS row goes after it.
- `docs/INTEGRATIONS.md`: a new `### 2g. A commodity broker → decision (Theme T)` directly BEFORE `### Outbound read: Power BI (and any BI tool) → governed report datasets (\`portfolio-service\`, Theme M)`. (Coordinator: moved; lane d's `#### 2d-P` takes the line before `### 2e.`, and two insertions at one line conflict.) Lane b's 2f goes before `### Wired adapter`; the integrator may reorder the headings after the merge.
- `docs/DEPLOYMENT-HA-DR.md` §4: rows directly after `| one Sharia review round per (reference, round); ...` (that row's own text is edited in place in the same hunk); a human-gate row (trade / sell steps, the Islamic term confirm), if any, in "The human gates" table directly after `| Sharia opinion (Theme T; recorded on the workflow gate first, then projected) | …`.

**No edit to:** `MasterController.java` (the validator dispatches by type); `MasterSeeder.java`; `DecisionService.java`; `PromptNormaliser.PREFIXES` (no new `"<PFX>-" +` generator: a trade is addressed by its id and its idempotency key); helix-auth `ApiClientScopes` (`POST|PUT|PATCH|DELETE /workflow/api/workflow/**` is already INTERNAL_ONLY, and every new door is person-only); the gateway `application.yml` (each new call is bounded well under the 120 s default route); `App.tsx`, `screens.ts`, `screen-loaders.ts`, `case-stages.ts`, `workbenches.ts` (no new screen, so the nav counts do not move).

**Coordinator's cross-lane resolution (binding; see also "Coordination" in the common brief).** Every anchor above was
checked verbatim at the cut; two moved (the `airgap_check.py` function and the `INTEGRATIONS.md` section) and two
gained field placements (CAD, disbursement).
- **Neighbours.** `FacilityAmendmentService`: lane a adds one line before `DealEnvelopeDto env = upstream.envelope(applicationReference);`
  (six lines above your Theme T block), a field directly after the `// ============================================================ approve / reject`
  marker, one line before `String amendmentRef = "AMD-" ...` (after the three comment lines that follow your
  `requireShariaAmendmentApproved(a);`) and one line in `reject`. Keep your hunks inside lines 135–149, after the field
  line `private com.helix.common.facility.FacilityTypeResolver facilityTypes;`, and directly after
  `requireAuthorityRank(...)`. `ConfigService`: lane b's NPA blocks precede the WORKFLOW_DEFINITION blocks.
  `ProtectedAction`: lanes a, b, c, d insert mid-enum; you alone append at the tail. `LlmEgressPolicy`: lane b changes
  the `@Autowired` constructor, adds a compatibility constructor directly after it and `case CBS` after `case DATA`.
  `DealWorkspace.tsx`: lane a's import follows `CollectionsCard`, its section follows `ws-collections`. `api.ts`: lane a
  adds `servicing` after `amendments`, lane c `languageDefault` after `preferences`, lane d methods inside
  `individuals`. `run_regression.py`: lane c inserts after `e2e_arabic_rtl` (with `e2e_data_sources_config` unchanged
  between its block and yours), lane d after `e2e_individuals_privacy`. `e2e_airgap_check.py`: lane b edits the step-1
  set's first line and plants after `EGRESS_DATA`, lane f plants after `CONNECTORS`. `DEPLOYMENT-HA-DR.md` §4: lane a's
  rows follow the CAD row, lane c's the language-preference row.
- **Single owner.** Lane e alone edits `e2e_postgres_profile.py`, `FacilityTypeResolver.java`, `IslamicContract.java`,
  `SourceSystem.java`, `CadService.java`, `WorkflowEngine.java`, `RiskService.java`, `Structuring.tsx` and `ui.tsx`
  this week. Lane f's cache bus calls the existing `FacilityTypeResolver.invalidate()` from
  `FacilityTypeCacheController`; keep that method's name and behaviour.
- **Overlaps.** Lane e owns every Islamic-facility amendment rule. Lane a's servicing amendments (DEFERRAL,
  POSTPONEMENT, SETTLEMENT) refuse an Islamic facility on their own (`SERVICING_ISLAMIC_NOT_SUPPORTED`, with today's
  `IslamicContract.of`): do not build servicing for Islamic facilities. After the merge the integrator switches lane
  a's classification to your `ofStrict`; keep `of` working unchanged.
- **Styles.** Lane c makes every `frontend/src/**/*.css` strict for right to left: add no rule to an existing sheet,
  and write any new style in logical properties only.
- **Generated.** Regenerate and commit `docs/HTTP-CLIENT-INVENTORY.md` for `decision.commodity-broker` on this branch;
  the integrator re-runs the generator after the merge. Suites assert the egress channels and the airgap check ids as
  a superset (`>=`): lane b adds `CBS` / `EGRESS_CBS` on its branch.

**Migrations.** Each has its PostgreSQL twin with the identical version and description. `ls` both lines first; the floors are workflow 1.250, decision 99.8.260, origination 106.210, risk 109.120, config 2.230.

| Tier | Version | Change |
|---|---|---|
| T1 | workflow `V1.310__t_sharia_vote_recorder` | `workflow_approvals.recorded_by` varchar(120), nullable (NULL on every earlier vote) |
| T2 | decision `V99.8.310__t_commodity_murabaha` | `commodity_trades`, `commodity_trade_steps`, unique indexes (T2) |
| T3 | decision `V99.8.311__t_sharia_rounds_after_decision` | `sharia_reviews` + `kind` varchar(20) (NULL = LIFECYCLE), `amendment_id` bigint, `concession_fingerprint` varchar(80); `idx_sharia_reviews_amendment` |
| T6 | origination `V106.310__t_islamic_terms` | `facility_islamic_terms`, indexed on (application_reference, facility_ref) |

- Risk `V109.31x` and config `V2.31x` are reserved but not expected: the capital block is pack payload, its workings fit `CapitalResult.trace`, and masters are payload.
- No new row holds borrower personal data, so no `PersonalDataCatalog` entry is needed. The handoff says so.

## [T1a] The engine accepts a Sharia vote only from the decision service

In `WorkflowEngine.recordApprovalInTx`, directly after `String actorType = actorTypes.derive(actor);`, BEFORE the `humanGate` / autonomy-D checks: the BH-CBB stage ships `"humanGate": true`, so those checks would otherwise refuse the SERVICE recorder with a generic 403 first. When `voteAction(stage) == SHARIA_BOARD_VOTE`:
- **The caller.** X-Actor must be named on `helix.workflow.sharia-vote.recorders` (default `system.decision-service`) AND be a SERVICE principal by `ActorDirectory.principalKind`.
  - Anyone else is 403 `SHARIA_VOTE_THROUGH_DECISION_ONLY` (`forbiddenAutonomy`): a scholar, an unlisted service, an AI agent.
  - The refusal names `POST /decision/api/sharia/{ref}/opinions`. Nothing is written.
- **The scholar.** `onBehalfOf` (a new optional request component) is required (400).
  - From there on, every read of `actor` / `actorType` in the method is the scholar and the scholar's derived kind (HUMAN, else 403). That covers the humanGate / D checks; `requireRole(..., SHARIA_BOARD_VOTE, ...)` with its step-up check against the propagated header (it returns at once for a non-HUMAN type, so the recorder's type would skip it); the excluded convener; one vote per person; the non-HUMAN close guard; the transition; `stampActed`; and `completedBy`.
  - `writeTx` pins the scholar (`pinActor`) before the transaction opens, so `requireRole` reads the pin, not the directory, inside it (#302).
  - The row stores approver = the scholar, approverType HUMAN, and `recorded_by` = the recorder (also in the event detail).
- **Other stages.** A COMMITTEE_VOTE or undeclared stage is byte-identical. `onBehalfOf` there is 400 `ON_BEHALF_NOT_ACCEPTED`, so a service never casts a committee vote.
- **Decision's side.** A new `ApprovalGateClient.recordApprovalOnBehalf(reference, stageKey, outcome, approverRole, rationale, conditions, scholar)` sends X-Actor `system.decision-service` with `onBehalfOf` and `StepUpGuard::propagate`.
  - `ShariaReviewService.opinion` uses it; committees keep `recordApproval`.
  - A week-3 direct vote (`recorded_by` NULL) still reads `uncountedEngineVotes`.

## [T1b] Strict classification and the alias guard

- **The helpers.** helix-common gains `FacilityTypeResolver.canonicalForStrict(value)`, `IslamicContract.ofStrict` and `compositionStrict(resolver, types)`.
  - No read happens when every value is an Islamic contract literal, or a canonical code in a vocabulary loaded within the TTL. An alias never shadows a canonical literal, so neither can be reclassified.
  - Otherwise there is ONE fresh read of `/api/facility-types` (the resolver's named client), which refreshes the cache. An outage is 502 `FACILITY_VOCABULARY_UNAVAILABLE`, never a fallback; a null resolver is the same.
- **Who uses them.** Every Islamic gate classifies strictly: `ShariaReviewService` (`routeGate`, `verdict`, `convene`, `opinion`, the T3 rounds), `FacilityAmendmentService`, the T2 money gates and trade acts, and `IslamicCapitalService` (T5).
- **Pricing.** `IslamicPricingService` stays cached: a price is not a gate.
  - Convene therefore refuses an accepted price whose `detail.islamic.facilities` does not classify every facility as the strict read does: 409 `SHARIA_PRICING_NOT_ISLAMIC`.
  - The remedy is to re-price, accept and convene.
- **The alias guard.** `IslamicFacilityMasterValidator` checks `FACILITY_TYPE_REGISTRY` too (400 at submit and approve):
  - an Islamic contract name is never an alias key (`ISLAMIC_NAME_ALIASED`, so `MURABAHA` can never route as `TERM_LOAN`);
  - an alias of an Islamic type must target that canonical code in the same record;
  - a canonical code is never also an alias key.
- **StageWhen.** `StageWhen.filter` changes ONLY for a stage whose `approval.action` is `SHARIA_BOARD_VOTE`.
  - The application's `facilityType` matches `when.facilityTypes` by its literal OR its canonical form (the cached resolver).
  - A vocabulary that was never loaded keeps the stage, as an unreadable application does today.
  - Every other stage is byte-identical.
- **Acceptance.** A bank alias `COMMODITY_MURABAHA → MURABAHA` (maker-checker) is Islamic everywhere:
  - the stage materialises, and routing is 409 `SHARIA_APPROVAL_REQUIRED` until approved;
  - with config stopped, routing, the verdict and convene are 502, never conventional;
  - a conventional deal on canonical codes routes byte-identically, with no `sharia` key.

## [T1c] Islamic types in the pickers, only where a jurisdiction enables them

- **The scope key.** A CODE_VALUE value may carry an optional `jurisdictions: [..]`: a non-empty list of known jurisdiction profile codes.
  - `GET /config/api/code-values/{domain}?jurisdiction=X` returns the unscoped values plus those scoped to X.
  - Without the parameter (and in `GET /api/code-values`), scoped values are omitted. A domain with no scoped value is byte-identical.
  - `CodeValueReader` gains a reader for the list; its `Value` record is unchanged.
- **Validation.** `IslamicFacilityMasterValidator` refuses (400):
  - a malformed `jurisdictions` on any domain;
  - a `FACILITY_TYPE` value that classifies (in-process) as Islamic but has no `jurisdictions` (`ISLAMIC_TYPE_UNSCOPED`).
- **Nothing is seeded.** The dropdown is the shipped one everywhere. The content file carries the three values scoped to `BH-CBB` as an illustrative CODE_VALUE edit for the bank's maker-checker. `FACILITY_MASTER` rows stay global: a classification is not an offer.
- **Channel intake.** `OriginationMasterClient.codeValueCodesStrict` reads the RAW `CODE_VALUE` payload (`listActiveStrict`), not `/api/code-values`, so as it stands a scoped value WOULD reach a channel. Lane e edits it (no other lane does) to skip a value carrying a non-empty `jurisdictions`. Its only callers are `CHANNEL` and `FACILITY_TYPE`, and it is byte-identical while no value is scoped. Then a channel cannot submit an Islamic type; the handoff names this conservative effect.
- **UI.** `CodeSelect jurisdiction`, with `useCodes(domain, jurisdiction)` cached on both (`code-values.ts`).
  - The new-deal picker in `Deals.tsx` passes the counterparty's jurisdiction, and `FacilityModal` the application's.
  - No other picker changes.

## [T2] The commodity-broker adapter for Murabaha (decision `commodity/`, `/api/commodity-murabaha/**`)

**Governed, OFF as shipped. Two keys, each maker-checker.**
- `COMMODITY_BROKER/<code>`: `{name, approved, baseUrl, host, buyerId, jurisdictions[], commodities[], currencies[], contract: "helix.commodity-broker/1", licence, illustrative}`.
  - `IslamicFacilityMasterValidator` checks it at submit and approve: host = the baseUrl's exact host, https unless loopback, no userinfo, non-empty lists, no secret-shaped key.
  - Nothing is seeded.
- The host on the new `BROKER` egress channel: an `LLM_EGRESS_ALLOWLIST` record naming BROKER, or the boot list (loopback by default).
- **Refusals before a byte leaves.** Each is audited and named:
  - 409 `COMMODITY_BROKER_NOT_APPROVED`;
  - 409 `COMMODITY_BROKER_OUT_OF_SCOPE` (jurisdiction, commodity, currency);
  - 409 `COMMODITY_BROKER_EGRESS_REFUSED`, with the audit event `BROKER_EGRESS_REFUSED`.
- The registry is read strictly (502).
- The client is `HelixRestClients` `decision.commodity-broker`: no redirect followed, a body-size cap. Regenerate `docs/HTTP-CLIENT-INVENTORY.md`.

**Contract** (`INTEGRATIONS.md` §2g). Helix only pulls.
- `POST {baseUrl}/orders {contract, clientOrderId, commodity, amount, currency, buyerId}` returns `{brokerOrderRef, status ACCEPTED|REJECTED, reason}`.
- `GET {baseUrl}/orders/{brokerOrderRef}` returns `{brokerOrderRef, clientOrderId, confirmations: [{type PURCHASE_CONFIRMED|OWNERSHIP_TRANSFERRED, at, commodity, quantity, unit, price, currency, certificateRef, owner}]}`.
- `clientOrderId` = the idempotency key `COMMODITY/<broker>/<ref>/<facilityRef>/<tradeNo>`.
- Stub: `scripts/commodity_broker_stub.py`, on an OS-assigned port. Its modes: normal, reject, a differing re-delivery, no ownership, a wrong amount, slow, redirect, EICAR body.

**Tables (V99.8.310).**
- `commodity_trades`: unique on (reference, facility, `trade_no`); (broker code, broker order ref) unique; amount, currency, commodity, `created_by`.
- `commodity_trade_steps`, append-only. Steps: PURCHASE_ORDERED, ORDER_ACCEPTED / ORDER_REJECTED, PURCHASE_CONFIRMED, OWNERSHIP_TRANSFERRED, CONFIRMATION_DIFFERS, SOLD_TO_CUSTOMER, CANCELLED.
  - Each row: actor, actor type, server `recorded_at`, the broker-stated time, figures, evidence document id + sha256, ingestion key.
  - A nullable `once_key` (`<tradeId>:<step>` for one-time steps) has a unique index on both lines.
- Locking: every act takes `KeyedLock("commodity-trade", ...)` (registered) first in its transaction, keyed on reference|facility for a purchase and on the trade id after it.

**The sequence.** X-Actor is required (400) on every act.

1. **Purchase**: `POST /{ref}/facilities/{facilityRef}/purchase {brokerCode, commodity, note}`.
   - A person holding `COMMODITY_MURABAHA_TRADE`, never the RM of record (read strictly, 502).
   - Refused, in this order:
     - not MURABAHA (strict): `MURABAHA_FACILITY_REQUIRED`;
     - no APPROVE / CONDITIONAL_APPROVE decision of record: `MURABAHA_NOT_SANCTIONED`;
     - the Sharia verdict is not APPROVED: its own code;
     - CAD not COMPLETED (read from `CadCaseRepository`, never `CadService`): `MURABAHA_CAD_NOT_COMPLETE`;
     - an open trade: `MURABAHA_TRADE_OPEN`.
   - The amount is the facility amount of record. PURCHASE_ORDERED commits, the broker is called outside any transaction, then the answer is recorded.
   - `POST /trades/{id}/resend` re-sends the same `clientOrderId`.
2. **Confirmations**: `POST /trades/{id}/confirmations/fetch` (TRADE).
   - The answer's bytes go into the DMS first (E1, subject `CommodityTrade/<id>`). A quarantined answer lands nothing (`COMMODITY_EVIDENCE_QUARANTINED`).
   - Each confirmation lands through a `Connector` + `IngestionGuard` (`SourceSystem.COMMODITY_BROKER`, key `COMMODITY/<broker>/<brokerOrderRef>/<type>`). An identical re-delivery is a replay.
   - CONFIRMATION_DIFFERS records, applies nothing and freezes the trade. It is written for a differing re-delivery, and for a confirmation whose price or currency is not the order's.
3. **Sale**: `POST /trades/{id}/sale {acceptanceDocumentId, note}`.
   - A person holding `COMMODITY_MURABAHA_SELL`. Never the purchase initiator or the RM of record (403).
   - Refused when:
     - **the bank does not own the commodity yet** (the Sharia rule): no OWNERSHIP_TRANSFERRED step, or a broker-stated ownership time later than now: `MURABAHA_OWNERSHIP_NOT_CONFIRMED`;
     - the trade is frozen: `MURABAHA_CONFIRMATION_DIFFERS`;
     - the verdict is not APPROVED;
     - there is no `deferredSalePrice` for this facility in the accepted price of record (strict): `MURABAHA_SALE_PRICE_NOT_STATED`;
     - its cost is not the confirmed purchase price: `MURABAHA_COST_MISMATCH`;
     - the acceptance is not a served DMS document of this application: `MURABAHA_ACCEPTANCE_NOT_SERVED`;
     - the acceptance was stored before the ownership step's `recorded_at`: `MURABAHA_ACCEPTANCE_PRECEDES_OWNERSHIP`.
   - The time of record is the server's, never a client value.
4. **Cancel**: `POST /trades/{id}/cancel {reason}`, before ownership only. After ownership it is 409, and the unwind is an open question.

**The money gates** (one guard, `ShariaMoneyGate`, at the CadService / DisbursementService anchors).
- An ISLAMIC deal (strict) with a verdict that is not APPROVED is refused with the verdict's code.
- A MURABAHA facility with no SOLD_TO_CUSTOMER step is 409 `MURABAHA_SALE_NOT_COMPLETED`, naming the facilities.
- A conventional deal on canonical codes is byte-identical, with no read.
- A product processor's direct UTILISE at limit-service is not covered. The content file recommends the limit pack's `release_required_for_utilisation: true` for BH-CBB, and the question goes to the owner.

**UI.** `pages/CommodityMurabahaCard.tsx` renders `GET /{ref}`: the steps and their evidence, the next step, every precondition with its source, SoD reasons on `GateButton`s, `StatusChip`, `DeterministicBadge`, Not stated where nothing is held, and no raw JSON.

**Air gap.** The posture-table row states that brokers ship unseeded and unapproved, `HELIX_BROKER_EGRESS_ALLOWED_HOSTS` is loopback, and the checks are `EGRESS_BROKER` and `LIVE_COMMODITY_BROKER`. `e2e_airgap_check` plants the failure.

## [T3] Re-review as round N+1

- **Before a decision, week 3 stands.** A STALE or voided round is re-reviewed through a send-back and the engine.
- **After a DECIDED decision, rounds are decision-local.** The engine instance is complete. The round is a `sharia_reviews` row whose `kind` is AMENDMENT (with `amendment_id`) or REREVIEW (the deal as it stands).
  - Numbering continues under `KeyedLock("sharia-review", ref)` + `ux_sharia_reviews_round`, inside `ClusterLock decision.sharia-convene`.
  - One round is open per deal (409 `SHARIA_ROUND_OPEN`).
  - The quorum is max(the standing round's quorum, 2).
- **Convening.** A person holding WORKFLOW_ADVANCE (decision checks it), X-Actor 400.
  - `POST /decision/api/sharia/{ref}/amendments/{amendmentId}/convene {note}`:
    - needs a PROPOSED amendment touching an Islamic facility (strict), a deal verdict APPROVED (else its code), and no trade on a Murabaha facility (`MURABAHA_TRADE_EXISTS`);
    - pins the price of record, `sharia-fingerprint/2` of the live envelope with the proposed amount / tenor substituted, and the concession fingerprint.
  - `POST /decision/api/sharia/{ref}/rereview {note}`:
    - only after a DECIDED decision (else 409 `SHARIA_REREVIEW_BEFORE_DECISION`, naming the send-back);
    - only on a STALE verdict (else `SHARIA_REREVIEW_NOT_NEEDED`), never on a REJECTED one;
    - pins afresh.
- **Opinions** go to the existing `POST /decision/api/sharia/{ref}/opinions`.
  - An optional `roundNo` must match (409 `SHARIA_ROUND_MOVED`).
  - A local round is voted locally under `KeyedLock("sharia-opinion", ref)`, with no engine write.
  - The week-3 voter rules apply, plus: never the amendment's proposer.
  - With `SHARIA_REVIEW_POLICY.rereviewScholarsMustDiffer` true, never a scholar of the standing round (403).
  - A local round closes at quorum (APPROVED) or at the first dissent (REJECTED); later opinions are 409 `SHARIA_REVIEW_CLOSED`. A round whose amendment is no longer PROPOSED is closed (`SHARIA_AMENDMENT_CLOSED`).
- **Concessions pinned.**
  - Every convene, engine or local, pins `concession-fingerprint/1` over the APPROVED concessions (id, `proposedRate`, `decidedAt`). They are read strictly through a new `UpstreamClient` method on `GET /risk/api/risk/{ref}/pricing/exception`.
  - The verdict re-reads them: a moved set is STALE.
  - A week-3 row (NULL pin) is STALE when any concession was APPROVED after its `created_at`.
- **The deal's verdict reads the standing round.** That is the latest lifecycle round, REREVIEW round, or AMENDMENT round whose amendment is APPROVED (applied). Its pins are compared with the live deal.
  - An amendment round of a PROPOSED or REJECTED amendment never moves the deal's verdict (listed under `localRounds`). Its dissent blocks only that amendment.
  - A REREVIEW dissent rejects the deal. REJECTED beats STALE.
  - The keys `standingRound` / `localRounds` appear only when a local round exists, so the week-3 shape is byte-identical.
  - `GET /decision/api/sharia/{ref}/amendments/{id}` is the amendment's verdict.
- **The amendment gate.** `requireShariaAmendmentApproved(a)` classifies the amended facility strictly (envelope, 502). An Islamic facility needs this amendment's latest round APPROVED on unmoved pins: the post-amendment fingerprint recomputed live, the price of record and the concessions.
  - Otherwise 409 `SHARIA_AMENDMENT_REVIEW_REQUIRED` / `SHARIA_REJECTED` / `SHARIA_REVIEW_STALE`, and the amendment stays PROPOSED. A STALE round may be followed by a fresh one.
  - `approve` already writes upstream inside its transaction.
  - A conventional amendment is byte-identical.
- **The policy.** `SHARIA_REVIEW_POLICY/<jurisdiction>` `{rereviewScholarsMustDiffer: boolean, illustrative}`, maker-checker, validated in `IslamicFacilityMasterValidator`.
  - Not seeded. Absent = false, labelled `BUILT_IN_DEFAULT` on the verdict.
  - Read strictly at a local convene and opinion (502).
  - The content file carries an illustrative `false`.
- **UI.** `ShariaBoardCard` shows local rounds, the standing round and the re-review action, with its reason before the click. `Structuring.tsx` mounts `ShariaAmendmentStatus` beside each amendment (one import, one mount).

## [T4] The PostgreSQL proof (`e2e_postgres_profile.py`, anchors above)

- **The fixture.** Factor `e2e_islamic_finance`'s deal-building steps into a new `scripts/_islamic_fixture.py`: the stage and `islamic` packs dual-signed, two SHARIA_BOARD scholars through ACTOR_ROLE maker-checker, a Murabaha deal priced and accepted. `e2e_islamic_finance`'s assertions do not change, and its count does not drop.
- **The new block in section 5,** on one Islamic deal:
  - 8 parallel convenes across `U("decision")` and `UB` give ONE 200; the rest are 409 (`SHARIA_ALREADY_CONVENED` / `SHARIA_CONVENE_BUSY`), never a 5xx;
  - `decision.sharia_reviews` holds ONE row for the reference;
  - one scholar's 6 parallel opinions give ONE row;
  - if T2 landed, 6 parallel purchases of one facility give ONE trade;
  - if T3 landed, 6 parallel re-review convenes give ONE local round.

  The block restores every pack it activated.
- **Section 6.** A duplicate (reference, round_no) inserted straight into PostgreSQL is refused by `ux_sharia_reviews_round`, and a duplicate `once_key` by the T2 index.
- **The HA / DR doc.** The `DEPLOYMENT-HA-DR.md` §4 Sharia row drops "is a week-4 follow-up". Rows are added for one open trade per facility, one step of each one-time kind, and one open local round per deal.

## [T5] Islamic capital (an optional `islamic` block on CAPITAL_SA)

- **The schema.** helix-common `IslamicCapitalSchema` (`problems`, `treatmentFor`) is checked at draft (400) and sign-off (409) at the `ConfigService` anchors, and again by the engine.
  - Its keys are closed: `MURABAHA` / `IJARA` / `MUSHARAKA` → `{treatment, ...}`, `illustrative`, `basis`.
  - The treatments are closed too:
    - `COUNTERPARTY`, any contract: the engine's figure;
    - `COUNTERPARTY_WITH_RESIDUAL`, IJARA only: `residualValueShare` in [0, 1) at `residualValueRiskWeight` in (0, 12.5], with no collateral on the residual;
    - `EQUITY`, MUSHARAKA only: EAD × `riskWeight` in (0, 12.5], with no collateral mitigation.
- **The engine.** Risk `IslamicCapitalService.apply(reference, inputs, capPack, result)` runs only when the block is present, directly before `CapitalResult saved = capitalResults.save(result);` in `RiskService.computeCapital`.
  - It classifies strictly. A MIXED deal is 409 `ISLAMIC_DEAL_MIXED`.
  - It replaces the Islamic facilities' RWA, re-sums RWA and capital, and records `trace.islamic` (per facility: treatment, weights, RWA before and after).
  - It handles both engine paths: `computeAggregate` (2+ facilities, per-facility workings) and `compute` (ONE facility, no per-facility trace: the whole result is that facility's, and `appliedRiskWeight` is restated). Most suite deals take the single path.
  - No block, or a conventional deal, is byte-identical. A stored capital row moves only when capital is next run.
- **The content file** carries `CAPITAL_SA ADD_BLOCK islamic` with illustrative, unsigned values: MURABAHA `COUNTERPARTY`; IJARA residual 0.1 (as its PRICING block) at 1.0; MUSHARAKA `EQUITY` 4.0. `docs/JURISDICTION-PACK-BH-CBB.md` gains a row. The CBB / IFSB values are the owner's.

## [T6] The Musharaka profit-sharing ratio, an entered and confirmed term (origination)

- **The table.** `facility_islamic_terms` (V106.310): reference, facility ref, contract, `term_key` `PROFIT_SHARING_RATIO`, `bank_share`, `customer_share`, the source document id + sha256, `entered_by` / `at`, `confirmed_by` / `at`, status, `superseded_by`. A confirmed row is never edited; a change is a new row.
- **Entry:** `POST /origination/api/applications/{ref}/facilities/{facilityId}/islamic-terms`.
  - A person holding `ISLAMIC_TERM_ENTER`, X-Actor 400, on a MUSHARAKA facility only (strict).
  - Shares are each in (0, 1) and sum to 1 at 4 decimals.
  - The source is a served DMS document of the application.
  - The `STRUCTURE_LOCKED` guard's own rule applies.
  - A loss-sharing key is 400: losses follow capital contributions.
  - It runs under `KeyedLock("islamic-term", ref|facility)`.
- **Confirm:** `POST .../islamic-terms/{id}/confirm`.
  - A person holding `ISLAMIC_TERM_CONFIRM`, never the enterer (403).
  - Only the latest ENTERED row, under the same lock rule.
- **Read:** `GET .../islamic-terms` returns the term of record and its history.
- **Pricing.** Risk's Musharaka branch reads the terms strictly, only for a deal holding a MUSHARAKA facility (502, nothing priced).
  - A confirmed term states `profitSharingRatio {bank, customer}` with its source.
  - Without one, the week-3 NOT_STATED text stays word for word.
- **The fingerprint.** The Sharia fingerprint becomes `sharia-fingerprint/3` only when a term is confirmed (else `/2`, byte-identical). A term confirmed after a review makes the round STALE.

## Tests (the contract)

Each suite boots its own private stack through `_islamic_fixture.py`: `_ai_safety_harness.Stack`, all twelve `*_SERVICE_URL`s pinned, OS-assigned ports. Each asserts that the rating, pricing, capital and decision rows of record are byte-identical across every act that must not move them.

**`e2e_sharia_vote_door` (T1a).**
- A direct engine vote by a scholar, an unlisted SERVICE or an AI agent is 403 `SHARIA_VOTE_THROUGH_DECISION_ONLY`, and no row is written.
- A listed recorder without `onBehalfOf` is 400. On behalf of a non-person, or of a person without the role, it is 403.
- A decision opinion lands with `recorded_by = system.decision-service` and counts.
- A committee stage is byte-identical; `onBehalfOf` there is 400.
- A planted week-3 row is still `uncountedEngineVotes`.

**`e2e_islamic_vocabulary` (T1b + T1c).**
- The three alias-guard 400s, at submit and at approve.
- An aliased Murabaha materialises the stage and is gated. With config stopped, the gates are 502.
- A conventional deal is byte-identical.
- `SHARIA_PRICING_NOT_ISLAMIC`.
- Code values: BH-CBB sees the scoped values; IN-RBI and a request without the parameter do not. An unscoped domain is byte-identical.
- `ISLAMIC_TYPE_UNSCOPED`. A channel intake of an Islamic type is refused.

**`e2e_commodity_murabaha` (T2, on the stub).**
- Every refusal code. The stub's call count proves each "before a byte leaves".
- A quarantined answer lands nothing. A replay is idempotent; a differing re-delivery freezes the trade.
- The sale is refused before ownership, at the wrong price or cost, and with an acceptance stored before ownership. The SoD refusals are 403.
- Limit release and disbursement are 409 `MURABAHA_SALE_NOT_COMPLETED` before the sale and succeed after it.
- An Ijara release waits for an APPROVED verdict. A conventional release is byte-identical.
- `MURABAHA_TRADE_EXISTS`.
- The figures of record are byte-identical across every step.

**`e2e_sharia_rereview` (T3).**
- An Islamic amendment proposes; its approval is 409 until round N+1 is APPROVED, then it applies.
- The proposer and the convener cannot vote. A dissent blocks only the amendment.
- With the policy record true, a scholar of the standing round is 403.
- A concession makes the verdict STALE: before the decision (send-back) and after it (re-review round).
- `SHARIA_REREVIEW_BEFORE_DECISION`.
- A conventional amendment is byte-identical.

**`e2e_islamic_capital` (T5).**
- The block is refused at draft (400) and sign-off (409).
- A conventional deal's capital is byte-identical across the version that adds the block. Murabaha is unchanged.
- The Ijara residual and the Musharaka equity RWA are recomputed independently.
- A mixed deal is 409.

**`e2e_musharaka_terms` (T6).**
- Each entry rule and the SoD refusals.
- The ratio is stated with its source after the confirm, and NOT_STATED before it.
- A term confirmed after a review makes the round STALE.
- Risk is 502 with origination stopped.

**Updates and registration.**
- `e2e_islamic_finance` is updated without lowering its count: its direct-vote checks become the 403, and its amendment check becomes "proposes; approval 409 `SHARIA_AMENDMENT_REVIEW_REQUIRED`". The handoff names each rewritten assertion.
- Registered in this order: `e2e_sharia_vote_door`, `e2e_islamic_vocabulary`, `e2e_commodity_murabaha`, `e2e_sharia_rereview`, `e2e_islamic_capital`, `e2e_musharaka_terms`.
- **Browser:** `frontend/e2e/stackfree_islamic_depth.mjs` (on `stackfree_common.mjs`) renders from fakes: the commodity card in every step and refusal, the local rounds and `ShariaAmendmentStatus`, `CodeSelect` scoped by jurisdiction, SoD reasons before the click, Not stated, and no raw JSON.
- **These stay green:** `e2e_islamic_finance`, `e2e_bahrain_pack`, `e2e_facility_vocabulary`, `e2e_facility_alias_resolution`, `e2e_codevalue`, `e2e_code_default`, `e2e_workflow_engine`, `e2e_committee_ladder`, `e2e_amendment`, `e2e_predisbursement`, `e2e_postdisbursement`, `e2e_cad_docai`, `e2e_capital_facilities`, `e2e_pricing_proposal_acts`, `e2e_connector_hub`, `e2e_ai_safety_boundary`, `e2e_airgap_check`, `e2e_field_policy_forms`, `e2e_postgres_profile` and `e2e_smoke`.

## Decisions taken (the conservative defaults)

1. **The engine's door.** The engine takes a declared Sharia vote only from the listed SERVICE recorder, on behalf of a named scholar. Committee voting is unchanged.
2. **Strict classification.** Every Islamic gate classifies strictly: a fresh read, unless every value is an Islamic literal or canonical in a warm cache. An outage is 502, never conventional. Pricing stays cached, so convene refuses a price that does not match.
3. **Aliases.** An Islamic contract name is never an alias. An alias of an Islamic type targets its canonical code.
4. **Pickers.** Islamic CODE_VALUE values must be jurisdiction-scoped. Nothing is seeded, and unscoped readers (channel intake) never see them. FACILITY_MASTER rows stay global.
5. **The broker.** It is pull-only and unseeded, and is called only with an approved record AND an approved BROKER host. Evidence is stored before it is parsed, confirmations land idempotently, and a difference freezes the trade.
6. **The trade's order.** The purchase waits for the decision, an APPROVED verdict and the completed CAD checklist. The sale waits for confirmed ownership and is priced only from the accepted price. The acceptance must be stored after ownership.
7. **The money.** Limit release and disbursement wait for an APPROVED verdict on every Islamic deal, and for the sale on a Murabaha facility. A Murabaha facility with a trade cannot be amended.
8. **Rounds.** Before a decision, the week-3 send-back is unchanged. After it, rounds are decision-local, one open at a time, with a quorum of max(standing, 2).
9. **Dissents.** A dissent on an amendment round blocks only the amendment. A dissent on a re-review rejects the deal.
10. **Scholars.** The N+1 scholars may be the same people unless `SHARIA_REVIEW_POLICY` says otherwise. The amendment's proposer never votes.
11. **Concessions.** A concession approved after the review makes the round STALE.
12. **Capital.** The block is optional and byte-identical when absent. Its values are illustrative and unsigned; the Ijara residual is stated in the block itself.
13. **The Musharaka ratio.** It is entered and confirmed by two people from a served document. Without a confirmed term it is Not stated. Losses are never a term.
14. **What stays out.** No broker credential and no new reference prefix. The Islamic-window flag stays a note. A decline still needs the review.

## Week-3 open questions inherited, and their treatment

- **1 Direct engine votes:** closed by T1a. A SERVICE-only `openApprovalGate` is cut first.
- **1a Re-review after a change:** amendments re-open as round N+1 (T3). The same scholars may vote again unless the policy says otherwise.
- **2 A decline without the review:** kept; nothing routes until the review is APPROVED.
- **3 Strict classification:** yes (T1b).
- **4 CODE_VALUE enablement:** jurisdiction-scoped values enabled by the bank's maker-checker edit (T1c).
- **5 CBB / IFSB risk weights:** a governed block with illustrative values (T5). The real values are the owner's.
- **6 The Islamic-window flag:** kept as a note.
- **7 The Musharaka ratio:** an entered, two-person term (T6).
- **8 Concessions:** they make the round STALE (T3).
- **9 and 10:** lane f.

## New open questions for the owner (answer-changing only)

1. **Broker access.** Broker authentication (a credential per record), and an inbound confirmation door instead of the pull.
2. **Direct utilisation.** A product processor's direct UTILISE on an Islamic tree: must `release_required_for_utilisation` be mandatory there?
3. **Unwinding and on-sale.** Unwinding a trade after ownership, and Tawarruq.
4. **Amendment dissent.** Should a dissent on an amendment round put the deal itself under review?
5. **The Ijara residual.** Should there be one governed residual share that both packs read?
6. **Early settlement.** The Murabaha rebate policy and Ijara early termination.
7. **Wider scoping.** Jurisdiction scoping for other CODE_VALUE domains, and whether a channel may submit an Islamic type.
