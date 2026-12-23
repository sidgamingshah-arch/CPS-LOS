# Fast build, week U1, lane c: brief

Read `docs/handoff/u1-brief-common.md` first; its rules bind this lane.

**Lane c: projection validation.** It covers:
- **The read.** A deterministic, read-only risk read comparing what a renewed deal's PRIOR deal projected against what this deal's confirmed spread of record now shows, line by line, against governed tolerances.
- **The policy.** The `PROJECTION_VALIDATION_POLICY` master that governs the lines and tolerances.
- **The card.** A read-only card on the Projections screen.

**The lane writes nothing.** No row and no audit event. It never moves a rating, price, capital figure, assessment, routing or status.

**Branch, block, handoff.** Branch `claude/ubi-u1-c-projection-validation`. Block `360`–`369` on every service; none expected (the read persists nothing). Handoff `docs/handoff/u1-lane-c.md`. The diff touches helix-common, so build with `clean`.

**What this lane builds on** (verified at `aa72df5f` and re-read on `product/base` at `16ad25b8`. The six relabel commits changed no line count in code; PR #53's `08ebe0d1`, under them, added one `run_regression.py` entry at `:249`, so the `SUITES` lines after `:248` are one later than at `aa72df5f`, and the numbers here are the `16ad25b8` ones. Re-check each one verbatim at `<cut>`):
- **risk `api/ProjectionController.java`** (`@RequestMapping("/api/risk")`, `:31`):
  - `GET /{reference}/projection` (`:42`) and `POST /{reference}/projection/confirm` (`:62`), which your fixture uses;
  - `GET /{reference}/projection/versions` (`:115-116`), the append-only chain, oldest first;
  - `POST /{reference}/projection/versions` `captureVersion` (`:128-129`).
- **risk `dto/ProjectionDtos.java`:** `ProjectionYear(int year, Map<String, Double> values)` (`:9`); `ProjectionView` (`:15`); `ProjectionVersionView` (`:219`: `versionNo`, `status`, `years`, `confirmedBy`, `confirmedAt`); `ProjectionVersionChain` (`:230`).
- **risk `client/OriginationClient.java`:**
  - `spreadOfRecord(ref)` (`:199`), whose `SpreadOfRecordDto.PeriodDto` (`:183`) carries `label`, `ordinal`, `currency`, `periodEnd` and `periodMonths`. Origination serves it at `OriginationController.java:270`. `AssessmentService` already uses it.
  - Origination's structure read is `GET /api/applications/{ref}/structure` (`DealStructureController.java:40`). It carries `structure.copiedFromReference`; see how `FiguresPackageService.java:121-122` parses it.
- **`MasterController.gate()`:** `ServicingPolicy.validate` at `:128`, a static helix-common validator to copy.
- **Frontend:**
  - `frontend/src/pages/Projections.tsx` (and `ProjectionVersions.tsx`);
  - `api.ts` projection reads at `:2742` (view) and `:2751` (versions);
  - the catalogue entry `PROJECTION_SCENARIO_SET` at `Masters.tsx:81`.

**Other lanes.** Lane b is the only consumer and builds to the contract below. Do not edit `FiguresPackageService.java` or `CreditProposalService.java`.

**Priority and cut lines.**
- **Tier 1 (must):** items 1–2, the read and the policy, with the suite.
- **Tier 2:** item 3, the frontend card. Cut it first.

### Items

1. **`GET /risk/api/risk/{ref}/projection-validation`,** in a new `ProjectionValidationController` / `ProjectionValidationService`. The response contract is FIXED; lane b builds to it:
   ```
   {reference, status: EVALUATED | NOT_EVALUATED | NOT_STATED, reason,
    policy {recordKey, version},
    basis {projection {reference, versionNo, confirmedBy}, actual {reference, spreadVersionNo}},
    currency,
    lines[{line, period, projected, actual, variance, variancePct, tolerancePct, withinTolerance, status, reason}]}
   ```
   - **The policy.** `PROJECTION_VALIDATION_POLICY` for the deal's jurisdiction, through config's jurisdiction-aware read `GET /config/api/masters/{type}/{key}?jurisdiction=`.
     - None in force → status `NOT_EVALUATED`, with the master named in the reason.
     - Config unreachable → 502, never a pass.
   - **The prior deal.** `copiedFromReference` from origination's structure read. Add a `structure(ref)` method to the existing `OriginationClient`; it is not a new HTTP client.
     - None → `NOT_EVALUATED`, reason "not a renewal".
     - An outage → 502.
   - **Projected.** The prior deal's latest CONFIRMED projection version from the version chain. None → `NOT_STATED`, reason "the prior deal has no confirmed projection".
   - **Actual.** This deal's spread of record. A SIMULATED or unconfirmed spread → `NOT_STATED` with reason `SIMULATED_SPREAD` / `SPREAD_NOT_CONFIRMED`, the codes the assessment engine uses. A read answers 200 with what it can; only an unknown reference is a 404 and only an outage a 502.
   - **Pairing.**
     - A projection year Y pairs with the one spread period whose `periodEnd` falls in Y and whose `periodMonths` is 12.
     - No match → that line is `NOT_STATED`, reason "no actual period for Y". Two candidates → `NOT_STATED`, "ambiguous".
     - Never guess. State in the handoff what `ProjectionYear.year` denotes, from the code.
   - **Lines.** Only the lines the policy names. Each maps a `projectionKey` (a key of `ProjectionYear.values`) to a `spreadLine` explicitly; never infer one from a name.
   - **Figures.**
     - `variance = actual − projected` and `variancePct = variance / |projected|`, in BigDecimal, rounded HALF_UP to the policy's `scale`.
     - A projected 0 gives `variancePct` null, line status `NOT_STATED`.
     - `withinTolerance` compares `|variancePct|` with the line class's `tolerancePct`.
   - **Currency.** If the projection and the period differ in currency, the line is `NOT_COMPARABLE` (null figures). Nothing is converted.
   - **Overall status.** `EVALUATED` when at least `minimumPeriods` periods have an evaluated line, else `NOT_EVALUATED` with the count.
   - **No side effects.** No audit event, no write, no model call.
2. **`PROJECTION_VALIDATION_POLICY` master.**
   - **Payload:** `{lines:[{line, projectionKey, spreadLine, lineClass}], tolerancePct:{<lineClass>: number ≥ 0}, minimumPeriods: int ≥ 1, scale: int 0–8, basis: "PRIOR_CONFIRMED_PROJECTION_VS_SPREAD_OF_RECORD", illustrative?: boolean, active?: boolean}`.
   - **Validator.** helix-common `com.helix.common.policy.ProjectionValidationPolicy.validate(masterType, recordKey, payload)`, static and 400 naming the key. It requires closed keys (the five required keys, plus the optional `illustrative` and `active`), every `lineClass` in `tolerancePct`, and no duplicate `line`.
     - It is called in `gate()` directly after `ServicingPolicy.validate` (`:128`), with a one-line comment.
     - The read runs the same validator; an invalid record in force answers `NOT_EVALUATED`, never a computation.
   - **In force.** A policy is in force when the record the jurisdiction-aware read returns is ACTIVE and its payload's `active` is not `false`. The read and the suite apply this one rule.
     - Why a payload key: `masters.seedIfAbsent` always creates an ACTIVE record (`MasterDataService.java:332-333`; `seedActive` at `:367`), so "shipped inactive" is a payload `active:false`, as for the seeded `ELIGIBILITY_POLICY` (`EligibilitySeeds.java:38-40`) and `DOCUMENT_LANGUAGE/ar` (`DocumentLanguageSeeder.java:75`).
     - A bank brings a policy into force with a maker-checker version whose payload says `active: true` (or omits the key).
   - **Seed.** `config-service/.../seed/ProjectionValidationSeeder.java` `@Order(34)` seeds `DEFAULT` with `illustrative: true` and `active: false`. A read is NOT_EVALUATED until a bank approves a version in force. Declare nothing in force.
   - **Catalogue.** A `Masters.tsx` entry after `PROJECTION_SCENARIO_SET` (`:81`).
3. **Frontend.**
   - A client `risk.projectionValidation(ref)` in `api.ts` after `// ---- end [unit 3b-risk] ----` (`:4324`).
   - A read-only card on `Projections.tsx`: `DeterministicBadge`, `StatusChip` per line, `ValueView` figures; Not stated with the reason; no raw JSON; labels through `term()`.

**Suite `scripts/e2e_projection_validation.py`,** after `e2e_assessment_engines` (`:258`).
- **The fixture.** A prior deal with a confirmed projection, and a renewal created through copy-from (`POST /origination/api/applications/{ref}/structure/copy-from/{sourceRef}`, `DealStructureController.java:66`) with a confirmed spread. Follow the fixture style of `e2e_assessment_engines`.
- **It asserts:**
  - every line equals the suite's own recomputation from both sources;
  - a probe policy version moving one tolerance flips exactly that line's flag (brought into force maker-checker with `active: true`, restored in `finally`);
  - no policy in force gives NOT_EVALUATED (the seeded record as shipped: ACTIVE, with payload `active:false`); not a renewal gives NOT_EVALUATED; a SIMULATED spread gives NOT_STATED; a different currency gives NOT_COMPARABLE; an unknown reference is 404;
  - the validator's 400s (an unknown key, a non-boolean `active`, a `lineClass` missing from `tolerancePct`, a duplicate `line`), and the seeded payload re-submitted unchanged, `active:false` included (accepted);
  - nothing is written (audit counts, and the rating, pricing and assessment of record are byte-identical).

**Shared files: lane c's anchors.**
- `MasterController.gate()` after `:128`.
- `Masters.tsx` after `:81`.
- `api.ts` after `:4324`.
- `run_regression.py` after `:258`.

**Do NOT edit:** `FiguresPackageService.java`, `CreditProposalService.java`, `ProjectionController.java` (add your own controller), `MasterSeeder.java`.

**Mutation proofs:**
- swap `actual` and `projected` (the recomputation fails);
- drop the currency check (NOT_COMPARABLE fails).

**Proposed CLAUDE.md text:** one bullet after "The rating OF RECORD is a governed lane". It covers projection validation: governed lines, prior confirmed projection vs spread of record, never guessed, read-only.
