# BDB fast build, week 4, lane a: brief

Read `docs/handoff/w4-brief-common.md` first; its rules bind this lane.

**Lane a: Theme Q servicing (BRD §3.2.1, §3.1.12-c, §3.3.4-c). It covers:**
- **Schedule of record.** A stored repayment schedule of record per facility. Overrides are new, append-only versions.
- **Servicing amendments.** DEFERRAL, POSTPONEMENT and SETTLEMENT, each through the existing amendment + DoA path with a reason code.
- **Settlement quote.** Deterministic, pinned and printed.
- **Facility closure.** A person's act, maker-checker. It refuses while anything is outstanding or open.
- **Limit cancel** in limit-service.
- **Restructure linkage.** A new facility names the facilities it closes, and they close only once the restructure is decided.
- **Repayment simulator.** Stateless and pre-sanction, with print.

**The lane never moves a figure of record.** It does not touch rating, capital, pricing, ECL or exposure, and it leaves the routing of every existing amendment type byte-identical.

Branch `claude/bdb-w4-a-servicing`. Migration block `270`–`279`. Handoff `docs/handoff/w4-lane-a.md`.

**Migrations.** decision `V99.8.270`–`V99.8.273`, limit `V2.270` and origination `V106.270`, each with its PostgreSQL twin.
- Today's highest, equal on both lines, are decision 99.8.260, limit 2.120 and origination 106.210. `ls` both lines first.
- config, risk and portfolio need no migration: the policy is a master, and nothing there changes shape.
- The diff touches `helix-common/` and `helix-auth/`, so always build with `mvn -DskipTests clean package`.

**Scope.** Plan Theme Q, minus lane b's half (CBS delivery and the NPA staging pack). The lane builds on these, all verified at the cut:
- **decision `RepaymentService`.**
  - `schedule(...)` is the computed view behind `GET /api/repayments/{ref}/schedule`. It is never persisted, starts at `LocalDate.now()` and falls back to a `"DEFAULT"` 0.10 rate.
  - `outstandingPrincipal(ref, fac)` is RELEASED drawdowns less CONFIRMED principal.
  - `record` / `confirm` / `reject` sit behind `REPAYMENT_RECORD` / `_CONFIRM` / `_REJECT` (LOAN_OPS), and `bookRelease` releases the limit.
- **decision `FacilityAmendmentService`** (`propose` / `proposeInternal` / `approve` / `reject`) and `FacilityAmendmentController`, which checks `ReasonCodeGuard.require(ReasonCodes.AMENDMENT, …)` outside the transaction.
- **decision routing.** `DoaRouter.resolve` / `route` / `liftTo` / `enforceCommitteeClass` / `hasScopedLevels`, `DoaExposure.matrixCurrency` / `fx` / `dealTotal` and `RoutingFxPin.pin`.
- **decision `CollectionsService`.** `proposeRestructure` calls `amendments.proposeInternal(...)`, and the write-off routes `doaRouter.route(amount, grade, true, doaPack)`.
- **decision state readers.** `CadService` (case COMPLETED / LIMIT_RELEASED), `ChecklistItem` (PENDING · SUBMITTED · COMPLIED · NON_COMPLIED · WAIVED · DEVIATION), `Deviation`, `MerItem` (category DOCUMENT / CONDITION / RENEWAL; `recurring`), `CollectionsCase` (OPEN · RESTRUCTURED · WRITTEN_OFF · LEGAL · CURED · CLOSED) and `Disbursement` (DRAFT · AUTHORIZED · RELEASED · REJECTED · CANCELLED · REVERSED).
- **decision upstream reads.** `UpstreamClient.envelope`, `applicationStrict` (outside a transaction), `riskSummary` (strict; `PricingDto.id` / `acceptedBy`), `mastersStrict`, `doaMatrixStrict` and `applyFacilityAmendment`. Also `LimitClient.resyncFacility` and `nodeForFacility`, which is fail-soft and so not for closure.
- **decision gates and outputs.**
  - `PersonGate.requirePerson` (outside any transaction).
  - `PrintService.indicativeQuote` / `standalone` (nonce CSP first, escaped).
  - `LifecycleNotices.writtenOff`. `LIFECYCLE_SETTLED` and `LIFECYCLE_SETTLED_APPLICANT` are seeded with no emitter: the route is RM + LOAN_OPS, applicant true, and `settlementText` is in `LifecycleNoticeService.APPLICANT_VARS`.
- **limit-service.**
  - `LimitService.setStatus` / `extend` / `resyncFacility` / `nodeByFacility` / `setApplicationStatus` (it skips CLOSED).
  - `UtilisationService` actions RELEASE / RESERVE / RELEASE_RESERVE / REVERSAL, with `adjust()` rolling up to the root.
  - `LimitLedgerLocks`: `lockAll`, `tree`, `obligor`, `transactionRef`, `requireTree` / `requireObligor`, and the `nodes.rootIdOfFacility` projection.
  - `LimitNode.status` is SANCTIONED | ACTIVE | FROZEN | CLOSED. `EodService` and `ExposureNormService` already skip CLOSED.
- **origination.** `OriginationService.assertStructureLockOpen(String)` is package-private in `com.helix.origination.service`. The status is derived (`StatusOfRecord`) and `ApplicationStatus` includes APPROVED, CONDITIONALLY_APPROVED and DISBURSED.
- **helix-common.** `IslamicContract.of(facilityTypes, type)` and `KeyedLock`. For rounding to a currency's minor units, follow `IslamicPricingService` (HALF_UP, `java.util.Currency`).

**Other lanes in the same code.**
- **Lane e** extends `FacilityAmendmentService` this week (Sharia re-review on amendment). Lane a never edits lines 135–149, the Theme T refusal and the PROPOSED check, and keeps one unchanged line between its hunks and those.
- **Lane b** moves the portfolio ECL engine's NPA staging cuts into a pack (its `CollectionsService` cut is a follow-up, so nobody edits `CollectionsService` this week), and delivers export batches to the CBS. Lane a never edits `CollectionsService` or `ExportService`.
  - Portfolio's CORE_BANKING `LIMIT_SANCTION` feed already quotes the node `status`, so a CLOSED node reaches lane b with no edit.
  - Lane a's reads (`GET /limits/api/limits/cancellations`, `GET /decision/api/servicing/{ref}`) are the interface lane b may quote.
- **Lane c** may edit `PrintService`. Lane a's methods go at the anchor below.

**Priority and cut lines.** Build the tiers in order; each ends regression-green and committed before the next starts. The handoff names the last tier reached. A cut item lands only as a written follow-up (scope, anchors, assertions). Within a tier, UI depth is cut before API + suite.
1. **A1 (must): the engine, the policy, the schedule of record and the simulator.**
   - `ServicingPolicy` and the gate line, `ServicingSeeder` (all types disabled), `RepaymentScheduleEngine`.
   - The schedule of record (V99.8.270) and the simulator + print.
   - The schedule and simulator parts of `ServicingCard` and the Pricing Lab mount.
   - Suites `e2e_repayment_simulator` and `e2e_servicing_schedule`.
2. **A2 (must): limit cancel and facility closure for REPAID.**
   - Limit cancel (limit V2.270) with every CLOSED guard, and the SERVICE closure door.
   - Facility closure with reason REPAID (V99.8.271), plus the FACILITY_CLOSED guards on amend / draw / repay.
   - Suites `e2e_limit_cancel` and `e2e_facility_closure` (§1–§6).
3. **A3 (should): settlement.** The settlement quote + print (V99.8.272), the SETTLEMENT amendment (V99.8.273), and closure SETTLED with the `LIFECYCLE_SETTLED` notice. Suite `e2e_servicing_amendments` (settlement half), and `e2e_facility_closure` §7.
4. **A4 (should): DEFERRAL and POSTPONEMENT** over the schedule of record. Suite `e2e_servicing_amendments` (the rest).
5. **A5 (cut first): restructure linkage.** Origination V106.270 and closure RESTRUCTURED. Suite `e2e_restructure_link`.

**Cut order if time runs short:**
1. A5's UI;
2. all of A5;
3. POSTPONEMENT, keeping DEFERRAL;
4. the Pricing Lab mount, keeping the Deal Workspace;
5. the quote's print page, keeping the record.

**The validator follows what was built.** `ServicingPolicy.validate` accepts `enabled: true` only for an amendment type whose implementation landed. For any other type it is 400 `SERVICING_TYPE_NOT_BUILT`, so no switch can be turned ON ahead of its safety net.

**Shared files: lane a's anchors.** Never move, reflow or re-punctuate a neighbour's lines; each hunk sits at least one unchanged line away from another lane's.
- **`FacilityAmendmentService.java`**: five small hunks, all away from lines 135–149.
  - In `proposeInternal`, ONE line directly before `        DealEnvelopeDto env = upstream.envelope(applicationReference);` (unique in the file), after the actor check: `if (servicing != null) servicing.guardPropose(applicationReference, facilityRef);`.
    - It takes `KeyedLock("facility-servicing", "<ref>/<facilityRef>")` before the first read.
    - It refuses 409 `FACILITY_CLOSED` / `FACILITY_CLOSURE_PENDING`.
    - It covers every amendment type, the collections restructure included. Lock order is always `collections-case` → `facility-servicing`.
  - Directly after the marker line `    // ============================================================ approve / reject`, the optional field `@Autowired(required = false) private ServicingAmendmentService servicing;`. It is not in the field block.
  - In `approve`, ONE line directly before `        String amendmentRef = "AMD-" + a.getApplicationReference() + "-" + a.getId();` (unique; it follows the three-line `// Apply to the systems of record …` comment): `if (servicing != null && servicing.handles(a)) return servicing.approveServicing(a, comment, actor);`.
    - Lane e's brief puts `requireShariaAmendmentApproved(a);` directly after `requireAuthorityRank(actor, a.getRequiredAuthority(), a.getId());`. The blank line and the three comment lines stay unchanged between the two hunks, so lane e's check runs first.
    - Never anchor at `requireAuthorityRank` or above the comment.
  - In `reject`, ONE line directly before `        audit.human(actor, "FACILITY_AMENDMENT_REJECTED", "FacilityAmendment", String.valueOf(id),`: `if (servicing != null) servicing.onRejected(saved, actor);`.
  - Nothing else in the file. `ServicingAmendmentService` must not depend on `FacilityAmendmentService` (no circular bean).
- **`ProtectedAction.java`**: the eight new constants (table below) directly after `COLLECTIONS_WRITEOFF_PROPOSE("collections-writeoff-propose",` / `Set.of("COLLECTIONS_OPS", "COLLECTIONS_HEAD", "CREDIT_OPS")),` and before `/** Execute a saved or inline ad-hoc report — read-only over the book. */`. Each has a one-line javadoc.
- **`MasterController.java` `gate()`**: a two-line `// Theme Q: SERVICING_POLICY …` comment plus `com.helix.common.facility.ServicingPolicy.validate(masterType, recordKey, payload);`. They go directly after `        if (opportunityScoring != null) opportunityScoring.validate(masterType, recordKey, payload);` and before the `// D3 / E2:` comment.
- **`MasterSeeder.java`**: untouched. Add `config-service/.../seed/ServicingSeeder.java` at `@Order(30)` (the highest today is 29), seeding absent-only through `masters.seedIfAbsent`:
  - `SERVICING_POLICY/DEFAULT`, jurisdiction null, `illustrative: true`;
  - `AMENDMENT_REASON` `AR_DEFERRAL`, `AR_POSTPONEMENT` and `AR_SETTLEMENT`, as `DecisioningSeeder.reason(...)` does.
- **`PromptNormaliser.PREFIXES`**: the new `"<PFX>-" +` generators `FCL-` (closure), `LCN-` (limit cancellation) and `SQ-` (quote), each in its alphabetical place on its EXISTING line without re-wrapping:
  - `"FAC", "FCL", "FID"` on line 2;
  - `"JG", "LCN", "LMT"` on line 2;
  - `"RSW", "SQ", "SRM"` on line 3.
  - Do NOT bump `PromptNormaliser.VERSION`, whatever the `e2e_llm_cassette` hint says (week-3 precedent).
- **helix-auth `ApiClientScopes.INTERNAL_ONLY`**: `"POST /limits/api/limits/cancellations/facility-closure",` directly after `            "POST /limits/api/limits/*/extend",` in the service-to-service writes block. It is the only new SERVICE-only door.
- **`scripts/run_regression.py`**: directly after the `("e2e_collections", …)` row, in this order: `e2e_repayment_simulator`, `e2e_servicing_schedule`, `e2e_limit_cancel`, `e2e_facility_closure`, `e2e_servicing_amendments`, `e2e_restructure_link`. Each tier registers only its own suites. `e2e_lifecycle_rekyc` stays LAST.
- **Frontend.**
  - **`api.ts`**: a `servicing` namespace directly after the `amendments` namespace, before `// ---- client planning template (CPT) ----`. It covers the decision `/servicing`, limit `/cancellations` and origination `restructure-links` calls. Print pages go through `fetchText` + `printing.openHtmlWindow`, as `autoDecisionQuote.printHtml` does.
  - **`pages/DealWorkspace.tsx`**:
    - `import { ServicingCard } from "./ServicingCard";` directly after `import CollectionsCard from "./CollectionsCard";`. Lane e owns the line after the `ShariaBoardCard` import;
    - the section entry `{ id: "ws-servicing", label: "Servicing" },` directly after `{ id: "ws-collections", label: "Collections" },`;
    - `servicing: "ws-servicing",` in `FOCUS_SECTION` directly after `collections: "ws-collections",`;
    - a `<section id="ws-servicing" className="ws-anchor">` directly after the `ws-collections` section's `</section>`, before `<Fold label="Show Credit Intel for this deal">`.
  - **`pages/PricingLab.tsx`** (lane a is its only editor this week; lane e's Islamic panel lives in its own `IslamicContractPanel.tsx`): one import directly after `import { IslamicContractPanel } from "./IslamicContractPanel";`, and one mount directly after `<Concessions dealRef={dealRef} focusExc={focusExc} exceptionsQ={exceptionsQ} />`.
  - **`pages/Masters.tsx`**: `{ key: "SERVICING_POLICY", label: "Servicing policy", family: "Facilities, Collateral & Covenants" },` directly after the `VALUATION_AGENCY` row.
  - **No new screen.** `screens.ts`, `screen-loaders.ts`, `workbenches.ts`, `case-stages.ts`, `App.tsx`, `ui.tsx` and the pinned nav counts are untouched. A browser suite that pins the Deal Workspace section list is updated in the same commit.
- **Lane-owned, non-hot files**, with exact anchors.
  - `PrintService.java`: new methods directly after the `section(StringBuilder body, String title, List<String> items)` method and before `/** Escapes a value for text or an attribute (quotes too). */`.
  - `LifecycleNotices.java`: `settled(FacilityClosure c)` directly after `writtenOff(...)` and before `    private void record(Notice n) {`.
  - `RepaymentService.record` and `DisbursementService.request`: ONE guarded line each, directly after `roles.require(actor, ProtectedAction.REPAYMENT_RECORD);` / `roles.require(actor, ProtectedAction.DISBURSEMENT_REQUEST);`. It takes the `facility-servicing` KeyedLock (both methods are `@Transactional`) and refuses 409 `FACILITY_CLOSED`, and 409 `FACILITY_CLOSURE_PENDING` while a closure is REQUESTED: otherwise a repayment / drawdown recorded between approve's step 1 and step 3 is stranded on a CLOSED node. `RepaymentService.ingest` (the core-banking SYSTEM lane) gets the same guard after its replay and payload checks, so a replay still answers and an event on a closed facility is refused with nothing written (without it, it fails later as an opaque "Limit release failed"). (Coordinator: the field moves, so it never splits a javadoc from its method.) The optional `FacilityServicingState` field goes directly after the section marker above the method: in `RepaymentService` after `    // ============================================================ manual lane (maker-checker)` (that method has no javadoc), in `DisbursementService` after `    // ============================================================ request` (above `request`'s javadoc `/**`). Lane e edits `DisbursementService.release` only (its field after the `// ============================================================ release` marker, its call before `requoteFxAtRelease(d);`), so the hunks are 300 lines apart.
  - limit-service `LimitService.setStatus` / `extend` / `resyncFacility` and `UtilisationService.applyOne`: the CLOSED guard (Limit cancel below).
- **Do NOT edit.** `DecisionService`, `ConfigService`, `CollectionsService`, `ExportService`, `Structuring.tsx`, `Disbursement.tsx`, `Limits.tsx`, `_ai_safety_harness.py`, `e2e_postgres_profile.py`, the gateway `application.yml` (`/decision/**`, `/limits/**` and `/origination/**` already route), and `airgap_check.py` (no outbound path).

**Coordinator's cross-lane resolution (binding; see also "Coordination" in the common brief).** Every anchor above was
checked verbatim at the cut and is distinct from every other lane's.
- **Neighbours at your anchors.** `ProtectedAction`: lane d inserts after `INDIVIDUAL_IDV_VERIFY`, lane b after
  `EXTERNAL_DATA_QUOTA_OVERRIDE`, lane c after `TRANSLATION_VERIFY`, lane e appends at `SHARIA_BOARD_VOTE`.
  `MasterController.gate()`: lane b adds one line after the LAST line (`ChannelIntakePolicy.validate`). `api.ts`: lane
  c's `languageDefault` goes before `// ---- copilot ----`, lane e's `commodity` before `// ---- downstream export feeds`.
  `Masters.tsx`: lane c's two rows go after `TNC_MASTER` (five lines below your `VALUATION_AGENCY` anchor).
  `DealWorkspace.tsx`: lane e's import follows the `ShariaBoardCard` import and its card mounts inside `ws-sharia`.
  `ApiClientScopes`: lane d's line follows `"* /counterparty/api/individuals/**",`. `run_regression.py`: no other lane
  is near `e2e_collections`.
- **`PrintService.java`.** Lane c edits `renderDocument` (one block after `GeneratedDocument d = docGen.get(id);`),
  `documentHtml`'s `return standalone(...)` line, and adds a `standalone` overload directly after the existing
  five-argument `standalone(...)` method's closing brace. Lane c keeps the five-argument signature and its output
  byte-identical, so your new print pages call it unchanged. Never touch `renderDocument`, `documentHtml` or
  `standalone`; lane c never touches the lines between `section(...)` and `attr(...)`.
- **Seeds.** `ServicingSeeder` `@Order(30)` stands (lane b's `CbsWritebackSeeder` is 31, lane c's
  `DocumentLanguageSeeder` 25). `MasterSeeder` is lane d's alone. `LIFECYCLE_SETTLED_APPLICANT_AR` is lane c's: seed
  no `_AR` template.
- **PromptNormaliser.PREFIXES.** Lane a is the only lane that edits the existing list lines (2 and 3).
- **Overlaps.** Lane e owns every Islamic-facility amendment rule (do not build one): classify with today's
  `IslamicContract.of` and refuse `SERVICING_ISLAMIC_NOT_SUPPORTED`; the switch to lane e's `ofStrict` is an
  integrator follow-up. Lane b owns every CBS feed and delivery (do not build one): its LIMIT_SANCTION feed quotes a
  CLOSED node verbatim. Your restructure link never feeds `EclEngine`'s restructure input.
- **Styles.** Lane c makes every `frontend/src/**/*.css` strict for right to left: add no rule to an existing sheet,
  and write any new style (inline or a new sheet) in logical properties only.
- **Generated.** Regenerate and commit `docs/HTTP-CLIENT-INVENTORY.md` for `ServicingClient`; the integrator
  re-runs the generator after the merge. No prompt-site file is touched, so `sbom/` is untouched.

**Protected actions** (person-only, X-Actor 400 when absent, `PersonGate`-style kind check outside the transaction, 403 `forbiddenAutonomy` for maker = checker):

| Constant | key | Roles |
|---|---|---|
| `SERVICING_SCHEDULE_PROPOSE` | `servicing-schedule-propose` | LOAN_OPS, CREDIT_OPS |
| `SERVICING_SCHEDULE_CONFIRM` | `servicing-schedule-confirm` | LOAN_OPS, CREDIT_OPS (≠ proposer) |
| `SETTLEMENT_QUOTE` | `settlement-quote` | LOAN_OPS, CREDIT_OPS, RM |
| `FACILITY_CLOSURE_REQUEST` | `facility-closure-request` | LOAN_OPS, CREDIT_OPS, CAD_OPS |
| `FACILITY_CLOSURE_APPROVE` | `facility-closure-approve` | CAD_HEAD, CREDIT_ADMIN, CREDIT_HEAD (≠ requester) |
| `LIMIT_CANCEL_REQUEST` | `limit-cancel-request` | CREDIT_OPS, CAD_OPS |
| `LIMIT_CANCEL_APPROVE` | `limit-cancel-approve` | CAD_HEAD, CREDIT_ADMIN, CREDIT_HEAD (≠ requester) |
| `RESTRUCTURE_LINK` | `restructure-link` | RM, CREDIT_OPS |

The servicing amendments reuse `FACILITY_AMEND_PROPOSE` and the existing DoA approve / reject. The seeded actors that suites use are `loan.ops` / `loan.checker` (LOAN_OPS), `credit.ops`, `cad.maker` (CAD_OPS), `credit.head` (CREDIT_HEAD) and `rm.user`.

**`SERVICING_POLICY`** (one record, key `DEFAULT`; a per-jurisdiction record is an open question).
- Read strictly through a lane-owned `ServicingClient`: an outage is 502, and no ACTIVE record is 409 `SERVICING_POLICY_NOT_STATED`.
- Every output pins the record's id and version.
- The payload has closed keys at every level; an unknown key is 400. Seeded:
  - `schedule {methods [EMI, EQUAL_PRINCIPAL, BULLET], frequencies [MONTHLY, QUARTERLY], maxTenorMonths 360, maxMoratoriumMonths 24}`;
  - `deferral {enabled false, maxInstalments 6, recovery [SPREAD, END]}`;
  - `postponement {enabled false, maxMonths 12}`;
  - `settlement {enabled false, waivable [ACCRUED_INTEREST, PREPAYMENT_FEE]}`;
  - `quote {dayCountBasis 365, prepaymentFeeRate 0.0, maxSettlementDays 7}`.
- Validator `ServicingPolicy.validate` (helix-common `facility/`, static, beside `IslamicPricingSchema`):
  - methods and frequencies are non-empty subsets of the closed sets;
  - maxTenorMonths 1..480; maxMoratoriumMonths 0..60, below maxTenorMonths;
  - maxInstalments 1..24; recovery a non-empty subset of {SPREAD, END}; maxMonths 1..36;
  - waivable ⊆ {ACCRUED_INTEREST, PREPAYMENT_FEE}. `PRINCIPAL` is refused, naming the collections write-off as its path;
  - dayCountBasis ∈ {360, 365}; prepaymentFeeRate in [0, 0.10]; maxSettlementDays 1..30;
  - plus `SERVICING_TYPE_NOT_BUILT` (above).
- The validator is called by `gate()` (submit, bulk, approve). Decision-service re-runs it on read, so an invalid stored record is 409, never used.

**A1. The schedule engine and the schedule of record** (decision).
- **The engine.** `RepaymentScheduleEngine` is pure, static, BigDecimal (`MathContext.DECIMAL128`) and versioned `servicing-schedule/1`. It is the ONE engine behind the schedule of record, its overrides, the quote and the simulator.
  - Each row has n, dueDate, opening, principal, interest, payment and closing.
  - Due dates are `firstDueDate.plusMonths(k × period)`; java.time clamps month ends.
  - Interest per row is opening × annualRate × periodMonths / 12, rounded HALF_UP to the currency's minor units (`java.util.Currency`; an unknown currency is 409 `CURRENCY_MINOR_UNITS_NOT_STATED`). It is periodic, not day-count, as the computed view is today.
  - Moratorium rows are interest-only (SERVICED); capitalisation is a follow-up.
  - EMI uses P·r/(1−(1+r)^−n) over the post-moratorium rows; EQUAL_PRINCIPAL is P/n; BULLET puts all principal on the last row. The last row absorbs the residue, so the principals sum to P EXACTLY.
  - Tenor and moratorium must be multiples of the period, or 400.
- **The schedule of record.** A version line per (application, facility), with status DRAFT → ACTIVE → SUPERSEDED, or REJECTED. Basis is ORIGINAL / DEFERRAL / POSTPONEMENT. `version_no` is max + 1 under the lock.
  - Propose: `POST /decision/api/servicing/{ref}/facilities/{facilityRef}/schedules {method, frequency, firstDueDate, tenorMonths?, moratoriumMonths?}`.
  - **Principal** is `outstandingPrincipal` > 0 (else 409 `NOTHING_OUTSTANDING`). Every RELEASED drawdown and CONFIRMED repayment must be in the facility's currency, or 409 `SERVICING_CURRENCY_MIXED` (nothing is converted).
  - **Rate.** A floating facility uses its benchmark (`mastersStrict("BENCHMARK")`) + `spreadBps`. Otherwise it is the ACCEPTED price of record: `riskSummary(ref).pricing()` with `acceptedBy` non-null, pinning `pricing.id`. Never the facility's indicative rate and never 0.10: 409 `SCHEDULE_RATE_NOT_STATED`.
  - **Tenor** defaults to the facility of record's and may be shorter, never longer (409 `SCHEDULE_TENOR_EXCEEDS_FACILITY`). The policy caps apply (400).
  - An Islamic facility is 409 `SERVICING_ISLAMIC_NOT_SUPPORTED` (the Islamic schedule belongs to Theme T).
- **Confirm and reject.** `POST /decision/api/servicing/schedules/{id}/confirm` and `/reject {reason}`.
  - Confirmer ≠ proposer. Only the latest DRAFT can be confirmed, and never while a servicing amendment on the facility is PROPOSED (409 `AMENDMENT_PENDING`).
  - The input fingerprint is recomputed: sha256 over the principal, currency, rate + source + pricing id, method, frequency, tenor, moratorium, firstDueDate, policy version and the ledger row ids + statuses. A moved input is 409 `SCHEDULE_INPUTS_MOVED`.
  - Confirm supersedes the prior ACTIVE version. Save and `flush()` the SUPERSEDED row before activating the new one: PostgreSQL checks `ux_repayment_schedule_active` per statement.
- **Reads.** `GET …/facilities/{facilityRef}/schedules` (every version with rows) and `…/schedule-of-record` (404 when none). A read never writes.
- **The existing view stays byte-identical.** `GET /api/repayments/{ref}/schedule` is not refactored onto the engine.

**A1. The repayment simulator** (stateless).
- `GET /decision/api/servicing/simulate` and `GET /decision/api/servicing/simulate/print` take a CLOSED parameter set; an unknown key is 400 naming it. The set is `principal`, `currency`, `annualRate` (a decimal), `tenorMonths`, `method`, `frequency`, `moratoriumMonths`, `firstDueDate`, and the optional `applicationReference` + `facilityRef`.
- **Prefill.** With a deal named, a missing amount, currency and tenor come from the facility of record. The rate comes from the price of record (accepted or not, said so), else the indicative rate.
  - Every input states its `source`: ENTERED / FACILITY / PRICING_OF_RECORD / FACILITY_INDICATIVE / BENCHMARK.
  - No rate is 400 `SIMULATION_RATE_NOT_STATED`, never a default. A default `firstDueDate` is one period from today, labelled `DEFAULT_ONE_PERIOD`.
- **Output.** The answer says `DETERMINISTIC · SIMULATION — not a schedule of record`.
- **Print.** The print page is `PrintService.repaymentSimulation(...)`, headed REPAYMENT SIMULATION — NOT A SCHEDULE OF RECORD, NOT AN OFFER, escaped, with the nonce CSP first.
- **Writes nothing.** Neither the simulator nor its print writes a row, an audit event or a notice.
- **Reachable from** Pricing Lab (pre-sanction) and the Deal Workspace servicing section, through `pages/RepaymentSimulator.tsx` (DeterministicBadge, source labels, `term()` labels).

**A2. Limit cancel** (limit-service, `LimitCancellationService` / `LimitCancellationController` at `/api/limits/cancellations`).
- **Person path.** `POST /api/limits/cancellations {applicationRef, facilityRef, reason}` (LIMIT_CANCEL_REQUEST) → REQUESTED. Then `POST …/{id}/approve` or `/reject {reason}` (LIMIT_CANCEL_APPROVE, ≠ requester), and `GET …?applicationRef=`.
  - Only the facility node `nodeByFacility` returns can be cancelled. A node in an `interchangeableGroup` is 409 `LIMIT_CANCEL_INTERCHANGEABLE` (its roll-up counts once; a follow-up).
  - It refuses outstanding > 0 at request AND approve (409 `LIMIT_UTILISED`, naming the outstanding and its currency). An already CLOSED node is 409 `LIMIT_CLOSED`.
- **Locks.** Every write takes ONE `locks.lockAll(...)` as the FIRST statement: the facility's tree (`nodes.rootIdOfFacility`), the obligor (`LimitLedgerLocks.obligor(cif)`, cif read by the existing `nodes.cifOfNode` projection) and `LimitLedgerLocks.transactionRef("LCN-<id>")` on approve. Then `requireTree` / `requireObligor`. Partial unique `ux_limit_cancel_open` (one REQUESTED per facility node).
  - The RELEASE_RESERVE bookings go through `UtilisationService.apply` (`applyOne` is private), whose own `lockAll` takes `transactionRef("LCN-<id>/<node ref>")` and `locks.lineKeys(<node ref>)`, which includes the country cap key (`limit-cap`, first in the order) when a cap exists. Put ALL of them in the ONE first `lockAll` (the subtree's node refs read as a scalar projection first), so `apply` re-takes only held keys. A key taken late logs a WARN and can deadlock against a sibling's UTILISE on PostgreSQL.
  - Release every `reserved` BEFORE any node becomes CLOSED: the new `applyOne` guard refuses every action on a CLOSED node.
- **Execute (approve, or the SERVICE door).**
  - Each node's `reserved` in the facility's subtree is released through UtilisationService's own RELEASE_RESERVE booking (ledger row, `adjust()` roll-up, txnRef `LCN-<id>/<node ref>`), never by writing `reserved`.
  - Each node in the subtree becomes CLOSED with `closed_at`, `closed_by` and `closure_ref`.
  - The facility's `baseAmount` comes off every ancestor's `baseAmount`.
  - Each ancestor's `sanctionedAmount` drops by the node's `sanctionedAmount` when the currencies match, by its `baseAmount` when the ancestor is in the base currency, else 409 `LIMIT_CANCEL_CURRENCY` with nothing written.
  - Audit `LIMIT_CANCELLED` (human).
- **SERVICE door.** `POST /api/limits/cancellations/facility-closure {applicationRef, facilityRef, closureRef, requestedBy, approvedBy, reason}`.
  - Callers are only those in `helix.limit.closure.writers` (default `system.decision-service`): a person or another service is 403.
  - Idempotent on `closureRef` (`ux_limit_cancel_source`). A node already CLOSED by a person's cancellation answers that row with `alreadyClosed: true`.
  - It runs the same execution and the same refusals.
- **CLOSED guards** (409 `LIMIT_CLOSED`):
  - `setStatus`: directly before `if (STATUS_ACTIVE.equals(status) && n.awaitingRelease()) {`. Today a single-node unfreeze can resurrect a CLOSED line;
  - `extend`: directly before `n.setExpiryDate(expiry);`;
  - `resyncFacility`: directly after its `locks.requireTree(node);`;
  - `UtilisationService.applyOne`: every action, directly before `if ("UTILISE".equals(action) || "RESERVE".equals(action)) {`, after the idempotency replay (a replay of an earlier booking still answers).
- **Pre-existing, report only:** `resyncFacility` rolls a native-currency delta into the parent's `sanctionedAmount`.

**A2. Facility closure** (decision `FacilityClosureService`; reason REPAID in A2, SETTLED in A3, RESTRUCTURED in A5).
- **Readiness.** `GET /decision/api/servicing/{ref}/facilities/{facilityRef}/closure-readiness` lists every check with its value and source (read-only). Each blocker is a 409 code:
  - `FACILITY_OUTSTANDING`: outstanding principal > 0;
  - `REPAYMENT_PENDING`: a RECORDED repayment;
  - `DRAWDOWN_IN_FLIGHT`: a DRAFT or AUTHORIZED drawdown;
  - `LIMIT_UTILISED`: the node's outstanding > 0, read STRICTLY through `ServicingClient` (404 → `LIMIT_NODE_NOT_FOUND`, outage 502);
  - `CAD_ITEMS_OPEN`: any item of the deal's CAD case PENDING / SUBMITTED / NON_COMPLIED, or DEVIATION without an APPROVED `Deviation`. This is deal-level;
  - `MER_ITEMS_OPEN`: a DOCUMENT or CONDITION item OPEN / SUBMITTED / OVERDUE / ESCALATED. Recurring RENEWAL items are listed, not blocking;
  - `AMENDMENT_PENDING`: a PROPOSED amendment on the facility;
  - `COLLECTIONS_OPEN`: a case OPEN or LEGAL on the facility;
  - `RESTRUCTURE_LINKED` / `RESTRUCTURE_NOT_DECIDED` (A5).
- **Request.** `POST …/closure {reason, settlementAmendmentId?, note}` (FACILITY_CLOSURE_REQUEST).
  - The reads run outside the transaction. Every blocker is refused in ONE sentence (`HumanText.list`).
  - Then the transaction: `facility-servicing` KeyedLock first, re-check the local facts, insert REQUESTED (`FCL-<id>`). Partial unique `ux_facility_closure_open` covers REQUESTED / APPROVED.
- **Approve.** `POST /decision/api/servicing/closures/{id}/approve` (FACILITY_CLOSURE_APPROVE, ≠ requester).
  1. Re-run every check fresh, outside the transaction.
  2. Call the limit door as `system.decision-service`, naming both persons.
  3. In the transaction, under the lock, re-check REQUESTED. Then store APPROVED with the cancellation ref and the check snapshot.
  4. A retry after a failed step 3 finds the cancellation by `closureRef`.
- **Reject.** `/reject {reason}` (same role, ≠ requester).
- **Interest.** Helix holds no interest receivable, so a closure states `interestReceivable: NOT_STATED`, never 0.
- **After APPROVED**, each of these is 409 `FACILITY_CLOSED`: amendment propose, drawdown request, repayment record and the core-banking repayment ingest. While REQUESTED they are 409 `FACILITY_CLOSURE_PENDING`. Origination's facility amount is untouched, and `DoaExposure` still counts the facility (conservative).
- **Notice (A3).** On APPROVED REPAID or SETTLED, `LifecycleNotices.settled(c)` records `LIFECYCLE_SETTLED` in the act's transaction, with dedupe `closure:<id>`.
  - The vars are `reference`, `facilityRef`, `closureRef`, `reason`, and a customer-safe `settlementText` ("repaid in full and closed on <date>" / "settled and closed on <date>").
  - No `amount` / `currency` key and no concession figure, so the applicant leg carries no internal figure. RESTRUCTURED sends none.

**A3. Settlement quote** (decision `SettlementQuoteService`; append-only `settlement_quotes`, `SQ-<id>`).
- **Request.** `POST …/facilities/{facilityRef}/settlement-quotes {settlementDate?}` (SETTLEMENT_QUOTE). It needs an ACTIVE schedule of record (409 `SCHEDULE_OF_RECORD_REQUIRED`). The settlement date:
  - defaults to today;
  - may not be past (400) or more than `maxSettlementDays` ahead (400);
  - must be before the next due date (409 `SETTLEMENT_DATE_PAST_DUE_DATE`).
- **Figures,** one currency:
  - principal = `outstandingPrincipal`;
  - accrued interest = principal × the schedule's rate × days / `dayCountBasis`, HALF_UP to minor units. Days run from the later of the last due date on or before the settlement date and the schedule's start;
  - prepayment fee = principal × `prepaymentFeeRate`;
  - total = the sum.
- **Arrears.** A quote is stated only when the ledger is current: cumulative CONFIRMED principal and interest ≥ the scheduled amounts due by the settlement date. Otherwise 409 `SETTLEMENT_ARREARS_NOT_STATED` (allocation and penal interest are a follow-up).
- **Pins.** The schedule version, policy version, pricing id, a ledger fingerprint and `settlement-quote/1`.
- **Reads.** `GET …/settlement-quotes/{id}` (+ `/replay`: recompute, `inputsMoved` true / false, write nothing) and `…/print`.
  - The print is `PrintService.settlementQuote(...)`: escaped, nonce CSP first, headed SETTLEMENT QUOTE — FOR <date>, NOT A CLOSURE, audited `SETTLEMENT_QUOTE_RENDERED` (the `indicativeQuote` pattern).

**A3 / A4. Servicing amendments** (decision `ServicingAmendmentService`; `POST /decision/api/servicing/{ref}/facilities/{facilityRef}/amendments {type, reasonCode, reason, terms}`, FACILITY_AMEND_PROPOSE).
- **Before anything is written:**
  - the reason code is required (400 `REASON_CODE_REQUIRED`) and checked by `ReasonCodeGuard.require(ReasonCodes.AMENDMENT, …)` outside the transaction;
  - the type must be enabled in the policy (409 `SERVICING_TYPE_NOT_ENABLED`);
  - an Islamic facility is 409 `SERVICING_ISLAMIC_NOT_SUPPORTED`, whatever lane e's re-review allows;
  - `facility-servicing` lock first, one PROPOSED amendment per facility as today.
- **The row.** Each is a `FacilityAmendment` row with the new `amendmentType`, `servicing_terms` (JSON), `settlement_quote_id` and `schedule_version_id`.
- **Routing** is the TENOR_EXTENSION shape: the current deal total through `DoaExposure.dealTotal` (no overrides), `RoutingFxPin.pin` when FX is used, `DoaRouter.resolve` with the scoped facts when `hasScopedLevels`, then `enforceCommitteeClass`. No norms are evaluated, since the amount does not change.
  - The suite proves the shapes equal: a DEFERRAL's `requiredAuthority`, `ruleApplied`, `routedExposure`, `doaPackVersion` and `fxSnapshot` equal those of a TENOR_EXTENSION proposed (then rejected) on the same facility a moment before.
  - The `facility_amendments` row has no `doaPackCode` / `doaPackVersion` / `matrixCurrency` column: `proposeInternal` puts them only in the `FACILITY_AMENDMENT_PROPOSED` audit detail (beside `requiredAuthority`, `routedExposure`, `fxSnapshot`, `committeeClass`, `quorumRequired`). The servicing propose stamps that event with the SAME detail keys, and the suite compares both events' details from the decision audit trail (`/decision/api/audit/subject`).
  - Committee-class stays refused at approve, as today.
- **DEFERRAL** `{fromInstalment k, count n ≤ maxInstalments, recovery SPREAD|END}` over the ACTIVE schedule.
  - Only future rows (409 `SERVICING_ROW_PAST`). Rows before k are copied byte-identical. Rows k..k+n−1 carry interest only. Interest is recomputed on the higher balances.
  - The deferred principal is spread equally over the rows after the block (SPREAD; none left is 409 `DEFERRAL_NO_RECOVERY_ROWS`) or added to the last row (END).
  - Tenor and amount are unchanged.
- **POSTPONEMENT** `{fromInstalment k, months m ≤ maxMonths, a multiple of the period}`.
  - Interest-only rows at the gap's original due dates, then rows k.. shift by m. The tenor grows by m, within `maxTenorMonths`.
  - On approval it applies the tenor through the existing `upstream.applyFacilityAmendment(ref, fac, null, newTenor, amendmentRef, actor)` and `limits.resyncFacility(..., null, newTenor, ...)`.
- **Proposal and decision.** Both types store a DRAFT schedule version (basis DEFERRAL / POSTPONEMENT, pinned to its base version) at proposal, so the approver sees the exact rows.
  - `approveServicing` takes the lock and re-reads the status with a scalar query. It activates the version (409 `SCHEDULE_MOVED` if the base is no longer ACTIVE), and stamps `FACILITY_AMENDMENT_APPROVED` with the type.
  - `onRejected` marks the version REJECTED.
- **SETTLEMENT** `{quoteId, waive {ACCRUED_INTEREST?, PREPAYMENT_FEE?}}`.
  - Each waiver is ≤ the quote's figure and in `waivable`. A principal waiver is 409 `SETTLEMENT_PRINCIPAL_CONCESSION` (the collections write-off is its path).
  - A total of 0 is 400 `SETTLEMENT_NO_CONCESSION` (pay the quote and close as REPAID). An expired quote is 409 `SETTLEMENT_QUOTE_EXPIRED`.
  - Routing: the base route above, lifted with `doaRouter.liftTo(base, <the authority doaRouter.route(concession in the matrix currency, grade, true, doaPack) gives>, "settlement concession …", doaPack)`, the write-off pattern.
  - Approval re-verifies the quote's fingerprint (409 `SETTLEMENT_QUOTE_MOVED`) and moves NOTHING: no facility, limit or schedule write.
  - The borrower's payment is an ordinary repayment. Closure SETTLED then cites the APPROVED settlement amendment (409 `SETTLEMENT_NOT_APPROVED` otherwise) and still needs every other check.
- **No RESTRUCTURE amendment type.** An in-place restructure stays the collections path, and a take-out restructure is A5.

**A5. Restructure linkage** (origination `RestructureLinkService` in `com.helix.origination.service`, `RestructureLinkController`).
- **Create.** `POST /origination/api/applications/{ref}/facilities/{facilityRef}/restructure-links {closesApplicationReference, closesFacilityRef, reason}` (RESTRUCTURE_LINK).
  - `assertStructureLockOpen(ref)` runs before the write (409 `STRUCTURE_LOCKED`).
  - It refuses with 409: `RESTRUCTURE_SELF`, `RESTRUCTURE_COUNTERPARTY_MISMATCH`, `RESTRUCTURE_SOURCE_NOT_SANCTIONED` (the closed facility's deal is not APPROVED / CONDITIONALLY_APPROVED / DISBURSED) and `RESTRUCTURE_ALREADY_LINKED`. An unknown facility is 404.
  - `KeyedLock("restructure-link", "<closesRef>/<closesFacilityRef>")` first. Partial unique `ux_restructure_link_active` on both lines.
- **Withdraw and read.** `POST /origination/api/restructure-links/{id}/withdraw {reason}` needs the lock open. `GET /origination/api/applications/{ref}/restructure-links` lists links on either side, and `GET /origination/api/restructure-links/closing?applicationReference=&facilityRef=` returns the ACTIVE link or 404.
- **Closure.** A facility with an ACTIVE link closes only as RESTRUCTURED (REPAID / SETTLED is 409 `RESTRUCTURE_LINKED`), and only once the restructuring deal's status is APPROVED / CONDITIONALLY_APPROVED / DISBURSED.
  - The status comes from `upstream.applicationStrict`, read outside the transaction (409 `RESTRUCTURE_NOT_DECIDED` naming it).
  - Outstanding must still be 0: the take-out is an ordinary repayment of the old facility.
  - RESTRUCTURED without a link is 409 `RESTRUCTURE_LINK_REQUIRED`.

**Data model and migrations** (SQLite, then the PostgreSQL twin with the same version and description: `text`, `bigint GENERATED BY DEFAULT AS IDENTITY`, `numeric(22,4)`, `timestamp(6) with time zone`, index columns `NULLS FIRST`). Every money column is `numeric(22,4)` holding values rounded to minor units, because BHD has 3 decimals.
- **decision `V99.8.270__q_repayment_schedules`.**
  - `repayment_schedules`: id, application_reference, facility_ref, version_no, basis, status, method, frequency, principal, currency, annual_rate, rate_source, pricing_id, tenor_months, moratorium_months, first_due_date, interest_from, policy_record_id, policy_version, engine_version, fingerprint, base_version_id, amendment_id, proposed_by / at, decided_by / at, decision_note.
  - `repayment_schedule_rows`: schedule_id, n, due_date, opening, principal, interest, payment, closing.
  - `ux_repayment_schedule_active` (partial, status = 'ACTIVE') and `ux_repayment_schedule_version`.
- **decision `V99.8.271__q_facility_closures`.** `facility_closures`: closure_ref, application_reference, facility_ref, reason, settlement_amendment_id, restructure_link_id, restructuring_application_reference, status, checks (JSON), limit_cancellation_ref, requested_by / at, decided_by / at, note. Plus `ux_facility_closure_open`.
- **decision `V99.8.272__q_settlement_quotes`.** `settlement_quotes` with every figure, `day_count_basis`, `settlement_date`, the pins and both fingerprints.
- **decision `V99.8.273__q_servicing_amendment_terms`.** Nullable `servicing_terms`, `settlement_quote_id` and `schedule_version_id` on `facility_amendments`. `amendment_type` needs no rebuild: SQLite does not enforce varchar length, the twin baseline is `text`, and the longest new value is 12 characters.
- **limit `V2.270__q_limit_cancellations`.**
  - `limit_cancellations`: id, ref, application_ref, facility_ref, node_id, status, reason, source (PERSON / FACILITY_CLOSURE), source_ref, requested_by / at, approved_by / at, released_reserved, currency;
  - `ux_limit_cancel_open` and `ux_limit_cancel_source`;
  - nullable `closed_at`, `closed_by` and `closure_ref` on `limit_nodes`.
- **origination `V106.270__q_restructure_links`.** `facility_restructure_links` and `ux_restructure_link_active`.
- Each tier's migration lands with its tier. None of these tables holds personal data, so no `PersonalDataCatalog` change.
- V2.270 (`limit_nodes`) and V99.8.273 (`facility_amendments`) add columns to tables that hold rows, so a fresh-stack run cannot verify them (CLAUDE.md). Run `e2e_flyway_migration.py --service limit-service --version 2.270 --base <dir>` and `--service decision-service --version 99.8.273 --base <dir>`, each over a populated data dir copied BEFORE the lane's migrations (a base already at the version is refused). Never its no-argument PROBE mode: it binds 8086 and calls `stop-all.sh`.
- `KeyedLock.register` `facility-servicing` (in `FacilityServicingState`) and `restructure-link`.
- The new `ServicingClient` (decision; named clients through `HelixRestClients`) means `docs/HTTP-CLIENT-INVENTORY.md` is regenerated and `check_http_client_timeouts.py` passes. No new outbound host, so `airgap_check.py` is untouched.

**UI** (`pages/ServicingCard.tsx`, new, in the Deal Workspace section).
- **What it shows.** Per facility: the servicing status (OPEN / CLOSURE_REQUESTED / CLOSED · reason / LIMIT_CANCELLED) from `GET /decision/api/servicing/{ref}`.
- **Schedule.** The schedule of record as a `DataTable` with a `DeterministicBadge`, its versions, and propose / confirm / reject.
- **Quote.** The settlement quote and its print.
- **Servicing amendments.** Propose, and approve / reject through the existing `amendments.*` calls.
- **Closure.** The readiness checks and request / approve / reject.
- **Limit cancel.** Request / approve / reject.
- **Simulator.** In a `Fold`.
- **Restructure links (A5).**
- **The UI contract.** Every gate is a `GateButton` showing the SoD reason before the click. Use `useAction` / `useConfirm` and `StatusChip`, and no raw JSON. Figures show in the facility's currency, and a null reads Not stated.
- **`SERVICING_POLICY` edits** use the generic inferred master form. A `config-forms.tsx` schema is a cut-first follow-up.

**e2e suites.** All on the shared stack, through the gateway, with per-step actors.
- **Fixture.** A shared `scripts/_servicing_fixture.py` builds its OWN released, drawn deal, following `e2e_postdisbursement.py` §0, with the price ACCEPTED (`/risk/api/risk/{ref}/pricing/accept`). It never imports another suite.
- **Shared state.** Every suite that enables a policy type does it maker-checker and restores it in `finally`.
- **Figures of record.** Each suite asserts byte-identical, before and after: the rating, pricing, capital, portfolio exposure / ECL, origination facility, and the limit nodes it does not cancel.
- **`e2e_repayment_simulator`.**
  - Rows recomputed in Python `Decimal` (ROUND_HALF_UP) equal the answer for EMI, EQUAL_PRINCIPAL and BULLET, monthly and quarterly, with a moratorium and BHD.
  - The principals sum to P exactly. The prefill sources are labelled.
  - 400 for an unknown parameter, no rate, or a tenor that is not a multiple of the period.
  - Audit, schedule and quote counts are unchanged after simulate and print.
  - The print's first head element is the nonce CSP, and the page is headed NOT A SCHEDULE OF RECORD.
- **`e2e_servicing_schedule`.**
  - Refusals: `NOTHING_OUTSTANDING` before a draw; `SCHEDULE_RATE_NOT_STATED` with the price unaccepted.
  - Gates: maker = checker 403; a SERVICE principal, an AI principal and a person without the role 403; X-Actor 400.
  - The rows equal the Python recompute, and also equal the simulator's answer on the same inputs.
  - v2 confirm supersedes v1. Two concurrent confirms leave one ACTIVE. A confirmed repayment between propose and confirm is 409 `SCHEDULE_INPUTS_MOVED`.
  - The policy validator refusals at submit. `GET /api/repayments/{ref}/schedule` is byte-identical before and after.
- **`e2e_limit_cancel`.**
  - Cancel an undrawn facility with a RESERVE on it: reserved goes to 0 with RELEASE_RESERVE rows, the subtree is CLOSED, and the ancestors are reduced by exactly the facility's amounts. The sibling nodes are byte-identical.
  - A drawn facility is 409 `LIMIT_UTILISED`. Requester = approver 403. Two concurrent requests give one REQUESTED.
  - `LIMIT_CLOSED` on unfreeze, freeze, extend, resync and UTILISE; the application-level freeze skips the node.
  - The SERVICE door: a person 403, `system.decision-service` 200, a replay returns the same row, and a person-closed node answers `alreadyClosed`.
  - `POST /limits/api/limits/norms/evaluate` no longer counts the node. Evaluate as ANOTHER application of the same obligor: the evaluating deal's own tree is always excluded (`ownTreeExcluded`), so evaluating as the cancelled deal passes vacuously. Assert the tree counted the facility before the cancel and not after.
- **`e2e_facility_closure`.**
  - §1–§6: each blocker is refused naming its value. Repay in full, then request (`loan.ops`) and approve (`credit.head`): APPROVED, and the limit node CLOSED.
  - While REQUESTED, a repayment record and a drawdown request are 409 `FACILITY_CLOSURE_PENDING`. After closure: amend / draw / repay and a core-banking ingest are 409 `FACILITY_CLOSED` (the ingest writes no row and no guard record), and a second closure is 409.
  - A concurrent closure request and amendment propose (and closure request and repayment record): exactly one wins.
  - §7 (A3): SETTLED needs the approved settlement amendment. Exactly one `LIFECYCLE_SETTLED` notice row, with no `amount` in the applicant vars. RESTRUCTURED sends no notice.
- **`e2e_servicing_amendments`.**
  - Gating and reason codes: disabled is 409; reason code missing or unknown is 400.
  - The TENOR_EXTENSION routing equality.
  - DEFERRAL: the rows before k are byte-identical and the principals sum unchanged. Approve activates the version, and the facility amount, tenor and limit node are unchanged.
  - POSTPONEMENT: tenor + m in origination and on the limit node.
  - SETTLEMENT:
    - the quote figures equal the Python recompute for a settlement 5 days ahead;
    - refusals: the principal waiver, a 0 concession, and a quote that has expired or moved;
    - the route is never below the concession's own tier;
    - approve moves nothing;
    - then SETTLED closure.
  - `e2e_amendment` and `e2e_collections` stay green, unchanged.
- **`e2e_restructure_link`.**
  - Link refusals (mismatch, self, double), a concurrent double gives one link, and withdraw. Past PRICING it is `STRUCTURE_LOCKED`.
  - Closure `RESTRUCTURE_LINKED` / `_NOT_DECIDED`; it succeeds once the new deal is decided and the take-out repaid. A declined restructure stays refused.
- **Browser** `frontend/e2e/servicing_ui.mjs` (seed `sessionStorage`):
  - the Deal Workspace servicing section, the schedule table and each gate's SoD reason;
  - the simulator in Pricing Lab and its print (window open intercepted);
  - the `SERVICING_POLICY` row on Masters;
  - no raw JSON.
- **PostgreSQL.** The uniques and locks are on both lines. Running the concurrency checks on the PostgreSQL profile is optional; state whether it ran.

**Docs.**
- `docs/SERVICING.md` (new): the engine's rules, every endpoint and refusal code, the policy, and the gaps listed under cuts.
- `docs/DEPLOYMENT-HA-DR.md` §4: four rows directly after `| CAD complete / limit release once per case | \`CadService\` | …`:
  - one open amendment / closure per facility, with nothing amending a closed one;
  - one ACTIVE schedule version;
  - one open limit cancellation, executed once;
  - one ACTIVE restructure link.
- `docs/DEPLOYMENT-HA-DR.md` §4 "The human gates" table (coordinator): any gate row (schedule confirm, closure approve,
  limit-cancel approve) goes directly after `| collections transitions; one OPEN case per facility | \`CollectionsService\` | …`.
  Lane c's row sits after the `DocGenService` row and lane b's after the `CAP close` row, each one unchanged line away.
- `CLAUDE.md` text goes in the handoff only.

**Decisions taken** (conservative defaults; list each as an open question for the owner)
1. Every servicing amendment type ships disabled. The validator refuses enabling a type that was not built.
2. The schedule of record's rate is the ACCEPTED price of record or benchmark + spread, never an indicative or default rate. Interest is periodic (rate × period / 12); a day count is used only for a quote's accrual.
3. A schedule of record is maker-checker, and every change is a new version. Nothing edits or deletes a row.
4. A settlement concession may waive accrued interest and the prepayment fee only. A principal haircut stays the collections write-off. A settlement moves no figure: the payment is a repayment and the closure is a second act.
5. A quote is stated only on a current ledger. Arrears, penal interest and allocation are refused as NOT_STATED.
6. Closure refuses on deal-level open CAD items and on open DOCUMENT / CONDITION MER items. Recurring renewals are listed, not blocking. Helix states no interest receivable.
7. A closed facility still counts in `DoaExposure`'s deal total, and origination's facility amount is untouched. Only the limit node leaves the book (norms, EOD).
8. The facility closure is an operational maker-checker act, not a DoA-routed decision. The limit cancel is the same.
9. Servicing on an Islamic facility is refused this week (schedule, quote and amendments). A REPAID closure is allowed.
10. A restructure is a take-out by a new, separately decided deal. The old facility closes only on that decision, with its balance repaid by an ordinary repayment. No balance is transferred automatically.
11. `LIFECYCLE_SETTLED` goes out on REPAID and SETTLED closures through the seeded route, applicant leg included. No figure goes to the applicant.
12. One `SERVICING_POLICY` (key `DEFAULT`) for every jurisdiction.
13. A core-banking repayment event on a closed or closing facility is refused 409 with nothing written; the CBS redelivers once the closure is decided or rejected.

**Inherited week-3 questions, and how this lane treats them**
- **w3-lane-e 1a** (re-review after a change): unchanged. Lane e owns the amendment re-review, and lane a refuses servicing on Islamic facilities on its own.
- **w3-lane-b 4** (overriding an automated approval after CAD through an amendment): unchanged. A servicing amendment on an automatically approved deal routes to people like any amendment.
- **lane-b (week 1) 4** (should settlement notify the applicant?): the seeded route says yes, and decision 11 follows it. Restated for the owner.

**Owner questions added by this lane**
1. Should a closed facility leave the routing deal total and origination's view? Today it is counted (decision 7).
2. Are arrears allocation and penal interest in a settlement quote needed? Should accrued interest use a day count in the schedule itself?
3. Should DEFERRAL also allow capitalised interest, and should a floating schedule re-cut on a rate reset?
4. Should the CAD / MER closure blockers be per facility rather than per deal?
5. Should the policy be per jurisdiction, and should a reason code map to one servicing type?
6. Should a core-banking event on a closed facility be accepted (for example a late interest credit) rather than refused (decision 13)?
