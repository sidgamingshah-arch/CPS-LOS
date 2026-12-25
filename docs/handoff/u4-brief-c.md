# Fast build, week U4, lane c: brief

Read `docs/handoff/u4-brief-common.md` first. Its rules bind this lane. Where this brief and the common brief differ, the common brief wins. It carries forward the earlier weeks' Ground rules, Coordination, Verification and Handoff §1–§9 (`docs/handoff/u3-brief-common.md`).

**Lane c: guarantee schemes and vendor empanelment.** The lane covers two subjects:

- **A guarantee scheme as a security kind.** `GUARANTEE_SCHEME` is a new governed master: one maker-checker record per scheme, holding the cover percentage, an optional cap, the fee's charge code and the eligibility rule. A named person proposes a scheme's cover on a facility, and a different person confirms it. The cover is a facility-level security recorded BESIDE collateral, never as a `collaterals` row (Decision 1).
  - **The LGD effect comes ONLY through the LGD pack.** It works only where the LGD_MAP version in force declares an optional `guarantee_cover` block, and only on a fresh `POST /rate`. It never moves an existing rating.
  - **The fee goes ONLY through U2 lane e's charges schedule** (`docs/handoff/u2-lane-e.md`). A new basis `PERCENT_OF_COVER` applies to a covered facility only.
- **Vendor empanelment.** `VALUATION_AGENCY` and `CHARGE_AGENCY` gain an optional `empanelment` block: a period, suspensions, the report kinds served, and a rotation limit. A new third-party report REQUEST (E2, origination `reports/`) assigns an agency. The assignment is refused (409) unless the agency is empanelled on the request date, is not suspended, serves the kind, and is within its rotation limit. A received report links back to its request.

**Nothing of record moves until a person re-rates.**
- With every shipped LGD_MAP (none declares the block), the following are byte-identical, and the rating path makes NO new read:
  - a rating and its breakdown;
  - capital, pricing and the exposure booked from the rating;
  - routing, the CAD checklist and the exposure-norm figures.
- Recording, confirming or withdrawing a cover changes no rating, capital, price, collateral, facility, spread or lock.
- A report request changes no collateral, report, finding or application.
- `e2e_charges_schedule`, `e2e_report_intelligence`, `e2e_rating_pins` and `e2e_base_posture` pass unchanged.

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u4-c-guarantees-vendors`, cut at `<cut>`.
- **Services:** origination, risk, config, helix-common. Tier 2 item 8 adds decision-service (charges) but no decision migration.
- **Migrations:** block origination `V106.540`–`549` and risk `V109.540`–`549`.
  - The lane uses origination `V106.540` and `V106.541` (Tier 1) and `V106.542` (Tier 2), each with its PostgreSQL twin.
  - Risk takes NO migration: the cover provenance is a key of the existing `score_breakdown` JSON (Decision 16), so all ten risk numbers stay unused. Config and decision need none either.
- **Seeder:** config `@Order(52)`, one new seeder (item 1).
- **Suites:** `e2e_guarantee_schemes`, `e2e_vendor_empanelment`.
- **Handoff:** `docs/handoff/u4-lane-c.md`.
- **Depends on:** U2 lane e (the charges schedule), which is on the cut.
- **Off limits:**
  - U2 lane d's `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md` and the PAN_VERIFY / CKYC domain data;
  - every file a U3 lane's co-edits list names, except at the anchors below.

**What this lane builds on.** Anchors were measured at `cd91fc72` (`product/base`). Re-check each one verbatim at `<cut>`; if a line moved, anchor on the same text.

- **Migration floors on BOTH lines** (`db/migration/` and `db/migration-postgres/`): origination `V106.390__loan_application_branch_code.sql`, risk `V109.120__j_lifecycle_notices.sql`, config `V2.290__o_language_default_switches.sql`. Both of this lane's blocks are above them.
  - U3 claims origination `V106.460`–`469` (a) and `V106.490` (d). U4 lane a claims origination `V106.520`–`529`. All of these sort below `V106.540`.
- **Seeder orders in use:** 20–37, 40, 42, 43 and 60 (`@Order(` across `config-service/.../seed/`). U3 holds 44–49. Order 52 is this lane's.
- **LGD today.**
  - `RatingEngine.lgd` (`risk-service/.../service/RatingEngine.java:254-257`) is `lgdPack.number(lgdKey(in), …)`.
  - `lgdKey` (`:264-271`) is FULLY_COLLATERALISED / SENIOR_SECURED / SENIOR_UNSECURED, decided from `secured` and `collateralValue`.
  - EAD is `requestedAmount` (`:274-276`).
  - `RiskService.rate` (`:210-211`, `@Transactional`) reads `creditInputs` (`:212`) and the LGD_MAP in force (`:217`), computes (`:226`), writes the `lgdCalibration` block (`:266-272`) and sets `rating.setLgd(c.lgd())` (`:356`) before `ratings.save` (`:365`).
  - Pricing reads `rating.getLgd()` (`:1113`). Portfolio books it at booking (`portfolio-service/.../service/PortfolioService.java:111`). Capital (SA) does not read LGD.
  - Two other paths read the LGD pack through `RatingEngine.lgd` and stay unchanged (item 4): `ExternalRatingService` (LGD_MAP `:570`, `RatingEngine.lgd` `:584`, `setLgd` / `setLgdSource` `:612-617`) and `RarocCaseService` (LGD_MAP `:245`, `RatingEngine.lgd` `:256`).
  - The breakdown is `ratings.score_breakdown` (`varchar(8000)` on SQLite, which does not enforce it; `text` in the PostgreSQL baseline `V109.90`), so a 50-cover pin fits on both lines.
  - No LGD_MAP validator exists. `ConfigService.createDraft` has per-type blocks ending with CAPITAL_SA (`config-service/.../service/ConfigService.java:282-294`, then `:295` `return doCreateDraft(...)`). The sign-off refusals end with CAPITAL_SA (`:736-746`, then `:747` `boolean activating`).
  - Fallback `DefaultRulePacks.lgdMap()` (`risk-service/.../client/DefaultRulePacks.java:29`). Seeds `RulePackSeeder.java:105` (IN-RBI), `:140` (AE-CBUAE), `:180` (BH, unsigned).
  - `RulePackDto.map(key)` (`risk-service/.../dto/RulePackDto.java:18`) returns a nested block or an empty map.
- **Why a cover is not a collateral row.** Each of these reads every `collaterals` row:
  - `CapitalEngine` haircuts each row from `crm_collateral_haircuts`, with a default of 0.5 for an unknown type (`CapitalEngine.java:75`, `:178`, `:267`).
  - `OriginationService.creditInputs` maps every row into `collaterals` (`origination-service/.../service/OriginationService.java:2737-2740`, return `:2742`).
  - The exposure-norm UNSECURED figure, the LTV revaluation, the CBS collateral feed and the CAD checklist's product × security key do the same (CLAUDE.md B4, Theme Q, CAD).
  - So a cover row would move capital and norms through a code default.
  - `addCollateral` is `OriginationService.java:3273`, under `FIELD_POLICY` form COLLATERAL (`api/OriginationController.java:346-351`).
- **The two-person term template:** `IslamicTermService`, in the SAME package as `OriginationService` (`origination-service/.../service/IslamicTermService.java`).
  - `KeyedLock.register("islamic-term")` (`:51`); `enter` person-checked (`:81-82`).
  - `origination.assertStructureLockOpen(reference)` outside the transaction (`:116`; the method is package-private, `OriginationService.java:2972`, so the new service must live in `service/`).
  - `confirm`: the enterer is refused 403 (`:157`); `ISLAMIC_TERM_NOT_ENTERED` / `ISLAMIC_TERM_NOT_LATEST` 409 (`:170`, `:176`); the earlier row is SUPERSEDED (`:183`); `servedSource` (`:280`) with its `ISLAMIC_TERM_SOURCE_NOT_SERVED` 409 (`:297`).
  - Controller `api/IslamicTermController.java:20-51`. Migration pair `V106.310__t_islamic_terms.sql` (table + index, the PostgreSQL twin in `text` / `bigint` / `timestamptz`, `NULLS FIRST`).
  - Strict reads of it: risk `client/OriginationClient.java:272-282` and decision `client/UpstreamClient.java:494-502`.
- **E2 reports today.**
  - `reports/ThirdPartyReportController.java` (115 lines): analyse `:29-34` (`X-Actor required=false`, checked by `requirePerson`), list `:36`, `/{id}` `:79`, findings `:84-96`, observations `:98-114`.
  - `ReportIntelligenceService` (915 lines):
    - `AnalyseRequest(documentId, storedDocumentId, reportKind, collateralId, reanalyse)` (`:110-112`);
    - `analyse` (`:116-`) with `requirePerson` + `THIRD_PARTY_REPORT_ANALYSE` (`:117-118`);
    - `persist` (`:232-`) builds the row and sets `issuer` from the parser (`:264`), saved at `:269`;
    - `requirePerson` (`:895-908`), `norm` (`:891`).
  - `ReportTextParser.KINDS` (`:24-25`): VALUATION, LEGAL_TITLE, STOCK_AUDIT, INSPECTION, LIE, OTHER_LENDER_SANCTION.
  - There is no request or assignment concept: no route, table or class.
- **Agencies today.**
  - Seeds: `MasterSeeder.java:430` `VALUATION_AGENCY/ARGUS_VALUERS` (global, `{name, empanelled: true}`), `:431` `CHARGE_AGENCY/MCA_ROC` IN-RBI, `:432` `CHARGE_AGENCY/EIRC` AE-CBUAE (`{name, country}`).
  - No Java reads either type; only the catalogue (`frontend/src/pages/Masters.tsx:63-64`), the curated forms (`frontend/src/config-forms.tsx:180-191`), `e2e_config_rollout.py:150` / `:180-181` and the regression snapshot (`run_regression.py:478`).
  - U2 lane d's pack review records `CHARGE_AGENCY/MCA_ROC` "as shipped", change NONE (`docs/handoff/u2-brief-d.md:11`, `:192`).
  - The shipped `CHARGE_AGENCY` records are charge REGISTRIES (`MCA_ROC`, `EIRC`: `{name, country}`), not vendors. U4 lane a files charges through its own `FILING_ENDPOINT` and lists both agency masters as do-not-touch (`u4-brief-a.md:294`): nothing in U4 reads `CHARGE_AGENCY` besides this lane's validator.
  - A third vendor list exists: `VENDOR_MASTER` (portfolio `MonitoringArtifactService.java:229-246`, the stock-audit RFQ: a person picks a vendor key, checked only for membership). This lane does not touch it (Decision 21, Q11).
  - `MasterController.gate()` (`config-service/.../api/MasterController.java:103-178`) runs at submit, bulk (`:240`) and approval (`:263`). `ServicingPolicy` is hooked at `:135`.
- **Charges today (U2e).**
  - `ChargeSchedulePolicy` (`helix-common/.../charges/ChargeSchedulePolicy.java`):
    - `BASES` (`:63`), `SCHEDULE_KEYS` (`:71-72`), `BASIS_FIELDS` (`:75-78`);
    - the own / other basis-field loop (`:200-209`, which refuses a field another basis owns) and the per-basis switch (`:210-`, `PERCENT_OF_LIMIT` at `:219`);
    - `minorUnits` (`:112`), `inForce` (`:131`);
    - `when` narrowed to segments / facility types (`:276-295`).
  - `ChargeEngine.gross` switch (`decision-service/.../charges/ChargeEngine.java:63-68`).
  - `ChargesService.compute` (`:128-153`) resolves the in-force schedules and matches each facility by `DealSelector.Facts` (`:141-142`). `line` (`:155-`) takes the facility's deal amount (`:160`) and its fingerprint (`:170-173`). `lineView` sets `amountBasis` (`:320`).
- **The one selector:** `DealSelector` (`helix-common/.../policy/DealSelector.java`): keys `:70-78`, `Facts.of` `:57`, `mismatch` `:151-182`. An amount band with no `amountCurrency` compares across currencies (`:169-180`), so this lane's validator requires the currency.
- **Base posture:**
  - `config/base-posture/in-force.d/u2-e.json` declares each new `ACTION_ROLE` that `MasterSeeder`'s ProtectedAction loop writes (`MasterSeeder.java:949`).
  - Its note: a seed with `active: false` + `illustrative: true` is ILLUSTRATIVE and is NOT declared.
- **Partial unique index precedent:** `V2.290__o_language_default_switches.sql` (`… WHERE status = 'PENDING'`) and `V99.8.271__q_facility_closures.sql`, on both lines.

**Priority and cut lines.**
- **Tier 1 (must): items 1–7.**
  - Items 3 and 4 ship together or neither ships. If item 4 is cut, item 3's schema refuses every `guarantee_cover` block (400 at draft, 409 at sign-off: "guarantee cover in an LGD_MAP is not built in this release"), so no pack can claim an effect the engine does not apply.
  - Items 5 and 6 ship together. If item 6 is cut, item 5 still validates the block and nothing reads it.
  - **Build order inside Tier 1:** 1 → 2 → 3 + 4 → `e2e_guarantee_schemes` §1–§12 green → 5 → 6 → `e2e_vendor_empanelment` §1–§7 green. If the session cannot finish Tier 1, stop at that boundary: items 5–6 are handed off as NOT BUILT (handoff §1 says so), never shipped without their suite.
- **Tier 2: items 8–10.**
  - If item 8 is cut, `GuaranteeSchemePolicy` refuses `feeChargeCode` (400 "the guarantee fee through the charges schedule is not built in this release") and U2e is untouched.
  - If item 9 is cut, analyse is untouched and `V106.542` is not added.
- **Tier 3 (cut first): item 11**, the screens. The API is complete without them.

No tier turns anything ON:
- every shipped LGD_MAP declares no block;
- the seeded scheme is inactive;
- no agency record carries a block, so nothing is assignable until a bank authors one through maker-checker.

### Items

1. **`GUARANTEE_SCHEME`, the master** (Tier 1).
   - **Validator:** new `helix-common/src/main/java/com/helix/common/facility/GuaranteeSchemePolicy.java`, with `validate(type, key, payload)` (400 listing every problem) and `problems(key, payload)`. Hooked as ONE line in `MasterController.gate()` directly after `ServicingPolicy.validate` (`:135`). It does not move the record key or the existing gate order, and it runs at submit, bulk and approval (`:263`).
   - **Record:** key `[A-Z][A-Z0-9_]{2,39}`, global or jurisdiction-scoped (the record's own scope; the deal-jurisdiction record beats a global one of the same key, as charges `resolve` does).
   - **Payload: closed keys.**
     - `label` (required, ≤ 200);
     - `guarantor` (required text: the guaranteeing institution, as text, never a counterparty link);
     - `coverPct` (required: a number in (0, 1], at most 4 decimals);
     - `cap` (optional `{amount > 0, currency}`, ISO currency, the amount within `ChargeSchedulePolicy.minorUnits`);
     - `feeChargeCode` (optional `[A-Z][A-Z0-9_]{1,39}`, naming a CHARGE_SCHEDULE code, shape only; item 8);
     - `eligibility` (optional): a `DealSelector` checked by `DealSelector.closedProblems(e, "eligibility")`. `jurisdictions` and the org keys are refused (the record's own scope is the jurisdiction). `minAmount` / `maxAmount` require `amountCurrency`;
     - `effectiveFrom` / `effectiveTo` (optional ISO dates, from ≤ to);
     - `illustrative` (boolean);
     - `active` (boolean, required).
   - **Readers** re-run `problems` on every read and HOLD a failing record: origination answers 409 `GUARANTEE_SCHEME_INVALID` naming it.
   - **Seed:** new `config-service/.../seed/GuaranteeVendorSeeder.java`, `@Order(52)`, absent-only, each payload validated by `GuaranteeSchemePolicy` before `seedIfAbsent` (the `ChargesSeeder.java:74-80` pattern: skip a delivered record, validate, `seedIfAbsent`). It seeds ONE record, `GUARANTEE_SCHEME/ILLUSTRATIVE_GUARANTEE`:
     - GLOBAL (jurisdiction null);
     - `{label: "Illustrative guarantee scheme (not a real scheme; every value invented)", guarantor: "Illustrative guarantor", coverPct: 0.5, illustrative: true, active: false}`;
     - no cap, no fee code, no eligibility. Base posture classifies it ILLUSTRATIVE (not declared).
     - Scheme content for a jurisdiction is NOT seeded (Decision 18, Q9).
   - **Catalogue:** `Masters.tsx`, one row directly after `SERVICING_POLICY` (`:65`): `{ key: "GUARANTEE_SCHEME", label: "Guarantee schemes", family: "Facilities, Collateral & Covenants" }`. The type is seeded, so `check_masters_catalogue.py`'s AUTHORED_ONLY is untouched.

2. **The facility guarantee cover** (Tier 1). Origination, modelled on `IslamicTermService`.
   - **Files:**
     - `entity/FacilityGuaranteeCover.java`;
     - `repo/FacilityGuaranteeCoverRepository.java`;
     - `service/GuaranteeCoverService.java` (in `service/`, for `assertStructureLockOpen`);
     - `api/GuaranteeCoverController.java`.
   - **Migration** `V106.540__u4c_facility_guarantee_covers.sql` + twin (identical version and description). Table `facility_guarantee_covers`:
     - id, application_reference, facility_id, facility_ref;
     - scheme_code, scheme_version, scheme_jurisdiction;
     - cover_pct `numeric(10,4)`, cap_amount `numeric(22,4)` NULL, cap_currency NULL;
     - facility_amount `numeric(22,4)`, facility_currency, cover_amount `numeric(22,4)`, currency;
     - the precision and scale are the same on both lines (the U2e `V99.8.440__u2e_charge_waivers.sql` convention), and the entity's `BigDecimal` columns declare them;
     - eligibility_basis (JSON text: the selector and its verdict);
     - source_document_id, source_sha256;
     - status (PROPOSED · CONFIRMED · SUPERSEDED · WITHDRAWN);
     - proposed_by / _at, confirmed_by / _at, withdrawn_by / _at, withdraw_reason, superseded_by, note.
     - Every new column is nullable or set at insert; no default is invented.
     - Index `(application_reference, facility_ref)`.
     - Partial unique index `ux_guarantee_cover_open ON facility_guarantee_covers (application_reference, facility_ref) WHERE status = 'PROPOSED'`, on both lines.
     - No personal data: a guarantor is an institution's name. The table is declared nowhere in `PersonalDataCatalog`, and its handoff §3 says so.
   - **Endpoints** (`/api/applications/{reference}`; X-Actor REQUIRED with no default, 400):
     - `POST /facilities/{facilityId}/guarantee-covers` `{schemeCode, sourceDocumentId, note?}`;
     - `POST /facilities/{facilityId}/guarantee-covers/{coverId}/confirm`;
     - `POST /facilities/{facilityId}/guarantee-covers/{coverId}/withdraw` `{reason}`;
     - `GET /facilities/{facilityId}/guarantee-covers`;
     - `GET /guarantee-covers`: the deal of record, `{applicationReference, coversOfRecord[], excluded[{id, reason}]}`, read strictly by risk (item 4) and decision (item 8).
   - **Propose:**
     - a PERSON holding `GUARANTEE_COVER_PROPOSE` (new ProtectedAction `("guarantee-cover-propose", Set.of("RM", "CREDIT_OPS"))`). A SERVICE / AI principal is 403 `forbiddenAutonomy`.
     - The scheme is read STRICTLY through the existing `OriginationMasterClient.listActiveStrict("GUARANTEE_SCHEME")` (`client/OriginationMasterClient.java:62-71`; an outage is 502 and nothing is written). This is done before the transaction, with the structure lock check (`assertStructureLockOpen`, 409 `STRUCTURE_LOCKED`) and the served-source check (a served document of THIS application, else 409 `GUARANTEE_COVER_SOURCE_NOT_SERVED`, the `IslamicTermService.servedSource` rule).
     - Refusals:
       - an unknown scheme 404 naming it;
       - a record failing `problems` 409 `GUARANTEE_SCHEME_INVALID`;
       - `active` false or outside `effectiveFrom`..`effectiveTo` 409 `GUARANTEE_SCHEME_NOT_IN_FORCE`;
       - a scheme of another jurisdiction 409 `GUARANTEE_SCHEME_OUT_OF_SCOPE`;
       - `DealSelector.mismatch(eligibility, Facts.of(app jurisdiction, segment, [facility type], app scheme tag, sector, facility amount, facility currency))` non-null: 409 `GUARANTEE_SCHEME_NOT_ELIGIBLE: <the selector's reason>`;
       - a cap in another currency than the facility's 409 `GUARANTEE_SCHEME_CURRENCY_MISMATCH` (nothing converted);
       - a facility with no positive amount 409 `FACILITY_AMOUNT_NOT_STATED`.
     - **Cover amount** = min(coverPct × facility amount, cap.amount) in the facility currency, `BigDecimal`, HALF_UP to `minorUnits(currency)`. The view states `capBasis` CAPPED / UNCAPPED / NO_CAP.
     - Inside `tx.execute`, the FIRST statement is `keyedLock.lock(LOCK, reference + "|" + facilityRef)` with `LOCK = KeyedLock.register("guarantee-cover")`. A second open proposal is then 409 `GUARANTEE_COVER_PENDING` (the unique index is the backstop; a 23505 answers 409).
     - Audit `GUARANTEE_COVER_PROPOSED` (HUMAN).
   - **Confirm:**
     - a PERSON holding `GUARANTEE_COVER_CONFIRM` (`("guarantee-cover-confirm", Set.of("CREDIT_OFFICER", "CREDIT_HEAD"))`), never the proposer: `ActorIdentity.same`, 403 `forbiddenAutonomy`;
     - the structure lock;
     - the scheme re-read strictly: its version moved since the proposal is 409 `GUARANTEE_SCHEME_MOVED`; the facility amount or currency moved is 409 `GUARANTEE_COVER_STALE`;
     - under the lock: not PROPOSED is 409 `GUARANTEE_COVER_NOT_PROPOSED`. The earlier CONFIRMED cover of the facility is marked SUPERSEDED with `superseded_by`.
     - Audit `GUARANTEE_COVER_CONFIRMED` (HUMAN).
   - **Withdraw:** a holder of either action, a person, a reason of at least 5 characters, the structure lock; inside `tx.execute` the FIRST statement is the same `guarantee-cover` lock, then the row is re-read; a PROPOSED or CONFIRMED row goes WITHDRAWN (anything else 409 `GUARANTEE_COVER_NOT_OPEN`). Audit `GUARANTEE_COVER_WITHDRAWN`.
   - **The structure lock is checked before the transaction, as `IslamicTermService` does (`:116`, no re-check inside).** `assertStructureLockOpen` reads decision-service, so it cannot run with origination's one connection held. A route landing between the check and the write can let one cover act through just after routing. That act moves no figure (a cover reaches LGD only on a fresh `POST /rate`), and the handoff §8 states the window.
   - **Deal-of-record read.** For each facility still on the deal: its latest CONFIRMED cover.
     - A cover whose facility was removed is listed under `excluded` (`FACILITY_REMOVED`).
     - So is a cover whose facility amount or currency now differs from the one it was computed on (`FACILITY_MOVED`).
     - Each cover row states `lgdEffect: "only through an LGD_MAP in force that declares guarantee_cover, on a fresh rating"` and `fee: "on the deal's charges read"`. Origination states no LGD and no fee figure.
   - **Base posture:** the two new `ACTION_ROLE` records are declared in `config/base-posture/in-force.d/u4-c.json` (the `u2-e.json` shape: kind, type, key, reason).

3. **The LGD pack's `guarantee_cover` block** (Tier 1, one unit with item 4).
   - **Schema:** new `helix-common/src/main/java/com/helix/common/facility/GuaranteeCoverLgdSchema.java`, `problems(lgdPayload)`. An absent block = no problem.
   - **Block:**
     - `{method: "COVERED_SHARE_SUBSTITUTION"}` (a closed set of one);
     - `schemes` (a non-empty map, scheme code → `{coveredLgd}` in [0, 1], at most 4 decimals);
     - optional `maxCoverShare` in (0, 1] (default 1);
     - no other key.
   - **Hooks in `ConfigService`:**
     - draft: one `if ("LGD_MAP".equalsIgnoreCase(type))` block directly after the CAPITAL_SA block (`:282-294`), before `:295`, 400 "LGD_MAP draft refused — N guarantee_cover problem(s): …";
     - sign-off: the same after the CAPITAL_SA refusals (`:736-746`), before `:747`, 409.
   - It is the CAPITAL_SA islamic-block pattern exactly; no other pack type is touched.
   - LGD_MAP stays dual-signed (policy + model risk) with no preview gate (Q10).

4. **The rating reads the cover only under such a pack** (Tier 1).
   - **The pure calculator:** new `risk-service/.../service/GuaranteeCoverLgd.java`, a static function `apply(block, baseLgd, ead, dealCurrency, covers)` returning `Result(lgd, applied, pin)`.
     - A cover counts only when its currency equals the deal's (`in.currency()`; else `COVER_CURRENCY_DIFFERS`) and its scheme is in `block.schemes` (else `SCHEME_NOT_IN_LGD_PACK`).
     - Each counted cover's covered LGD is min(`coveredLgd`, base LGD), so a cover never raises LGD; `cappedAtBase` is stated.
     - If EAD ≤ 0: `EAD_NOT_POSITIVE`, no blend.
     - Covered share s = min(maxCoverShare, Σ counted / EAD), each cover scaled by s·EAD / Σ when Σ exceeds it, taken in id order.
     - LGD = Σ (aᵢ / EAD)·Lᵢ + (1 − s)·base, `BigDecimal` from `BigDecimal.valueOf`, HALF_UP to 4 decimals. With no counted cover the result is `baseLgd` itself, unrounded.
   - **`RiskService.rate`:**
     - directly after `breakdown.put("lgdCalibration", lgdCalibration);` (`:272`), when `lgdPack.map("guarantee_cover")` is non-empty:
       - it runs `GuaranteeCoverLgdSchema.problems` (non-empty is 409 `LGD_COVER_INVALID`, nothing saved);
       - it reads `origination.guaranteeCovers(reference)`;
       - it puts `breakdown.guaranteeCover` = {method, packCode, packVersion, baseLgd, ead, currency, coveredShare, lgd, covers[{id, facilityRef, schemeCode, schemeVersion, amount, currency, counted, reason, coveredLgd, cappedAtBase}] (at most 50), excluded[]}. With no counted cover it reads `applied: false` with the reason.
     - `:356` sets `rating.setLgd(cover == null ? c.lgd() : cover.lgd())`.
     - With no block there is no read and no key: byte-identical.
   - **New strict read:** `client/OriginationClient.guaranteeCovers(ref)` (the `islamicTerms` pattern, inserted directly after `:282`) on the existing `risk.origination` client. An outage is 502 "… the guarantee covers of <ref> cannot be read …; nothing was rated", and the `@Transactional` rate writes nothing. No new HTTP client, so `docs/HTTP-CLIENT-INVENTORY.md` is untouched.
   - **Unchanged:**
     - Overrides and modifiers never recompute LGD (the comment at `:356` stands);
     - `ExternalRatingService` (`:570`, `:612-617`), `RarocCaseService` (`:245`) and `CalibrationPreviewService` (Q5);
     - `RatingEngine` itself.
   - The cover reaches price and exposure only when those next run on the new rating.

5. **Agency empanelment** (Tier 1).
   - **Validator:** new `helix-common/src/main/java/com/helix/common/facility/AgencyPanelPolicy.java`, for `VALUATION_AGENCY` and `CHARGE_AGENCY` only. It is hooked as ONE line directly after item 1's line in `gate()`.
   - **What it checks:** ONLY the optional top-level `empanelment` key. Other top-level keys are left as they are, so the shipped payloads (`MasterSeeder.java:430-432`) and anything a bank authored stay valid byte for byte.
   - **The block (closed inside):**
     - `from` (required ISO date), `to` (optional ISO date ≥ from);
     - `suspensions` (optional list of `{from, to?, reason ≥ 5}`, each inside the period, none overlapping);
     - `reportKinds` (required on VALUATION_AGENCY, a non-empty subset of {VALUATION, STOCK_AUDIT, INSPECTION}; refused on CHARGE_AGENCY);
     - `rotation` (optional `{subject: COLLATERAL | COUNTERPARTY, maxConsecutive: 1..10}`).
   - **The legacy `empanelled`:** `false` stays the bank's "not empanelled", whatever the block says; `true` with a block is coherent.
   - **Panel read** `AgencyPanel.evaluate(record, kind, date)` in the same class returns EMPANELLED or one of these reasons:
     - `AGENCY_NOT_EMPANELLED` (legacy false, or the date outside the period);
     - `AGENCY_EMPANELMENT_NOT_STATED` (no block);
     - `AGENCY_SUSPENDED` (with the window and reason);
     - `AGENCY_KIND_NOT_SERVED`.
     - Origination (item 6) is its only reader in U4, and only for `VALUATION_AGENCY`. It is a pure function in helix-common, so a later reader calls it rather than copying the rule.
   - **A `CHARGE_AGENCY` block is validated and inert.** No report kind is assigned to a charge agency (item 6) and no U4 lane reads the type, so the block only records what a bank authors for a later reader. The handoff §3 and the doc say so in those words (Q12).

6. **Third-party report requests** (Tier 1). Origination `reports/`.
   - **Files:** new `ThirdPartyReportRequest.java`, `ThirdPartyReportRequestRepository.java`, `ReportRequestService.java` and `ReportRequestController.java` (a NEW controller; `ThirdPartyReportController.java` is not edited).
   - **Migration** `V106.541__u4c_third_party_report_requests.sql` + twin. Table `third_party_report_requests`:
     - id, application_reference, application_id, counterparty_ref, collateral_id NULL;
     - subject_key (the collateral id, or `DEAL`);
     - report_kind, agency_type, agency_key, agency_version, agency_jurisdiction, agency_name;
     - request_date (date);
     - panel_basis (JSON text: the period, suspensions and kind evaluated);
     - rotation_basis (JSON text: the rule and the prior assignments counted);
     - status (REQUESTED · RECEIVED · CANCELLED);
     - requested_by / _at, cancelled_by / _at, cancel_reason, report_id NULL.
     - Indexes `(application_reference)` and `(counterparty_ref, agency_key)`.
     - Partial unique `ux_report_request_open ON third_party_report_requests (application_reference, subject_key, report_kind) WHERE status = 'REQUESTED'`.
   - **Endpoints:**
     - `POST /api/applications/{ref}/report-requests` `{reportKind, agencyKey, collateralId?, note?}`;
     - `GET /api/applications/{ref}/report-requests`;
     - `GET /api/report-requests/{id}`;
     - `POST /api/report-requests/{id}/cancel` `{reason}`.
     - The paths are distinct from every E2 route (`/third-party-reports/**`).
     - The reference is the numeric id: no `"<PFX>-" +` generator, because one would have to be added to `PromptNormaliser.PREFIXES`, which no lane edits.
   - **Request:**
     - X-Actor 400; a PERSON holding `REPORT_REQUEST_ASSIGN` (new `("report-request-assign", Set.of("CREDIT_OPS", "CAD_OPS"))`; the RM is deliberately absent, Decision 20); non-person 403.
     - Body refusals (400): OTHER_LENDER_SANCTION (never assigned); any request date in the body (the date is the server's); a collateral not on the deal.
     - The agency type follows from the kind: VALUATION, STOCK_AUDIT and INSPECTION go to VALUATION_AGENCY; LEGAL_TITLE and LIE are 409 `REPORT_KIND_HAS_NO_PANEL` (Q7).
     - The agency record is read STRICTLY (`listActiveStrict`, 502, before the transaction). The deal-jurisdiction record beats a global one. Unknown is 404; another jurisdiction's is 409 `AGENCY_OUT_OF_SCOPE`. A record whose block fails `AgencyPanelPolicy.problems` NOW is held: 409 `AGENCY_RECORD_INVALID` naming the problems (item 1's read-time rule).
     - Then `AgencyPanel.evaluate(record, kind, today)`: anything but EMPANELLED is 409 with its reason code and the period or window quoted.
     - A record whose `rotation.subject` is COLLATERAL on a request with no `collateralId` is 409 `ROTATION_SUBJECT_NOT_STATED` (nothing is counted against the deal instead).
     - Inside `tx.execute`, the FIRST statement is `keyedLock.lock(LOCK, counterpartyRef)` (`LOCK = KeyedLock.register("report-request")`; the rotation subject can span the counterparty's applications). The counterparty ref comes from the application, read before the transaction.
     - Then rotation: when the record states `rotation`, count the most recent non-CANCELLED requests for the subject (the collateral, or every application of the counterparty) with an unbroken run of this `agencyKey`, newest first. If the count is ≥ `maxConsecutive`, it is 409 `AGENCY_ROTATION_REQUIRED` naming the count, the limit and the agencies that would pass. With no `rotation` the basis reads `NOT_STATED_ON_RECORD`.
     - A second open request for the subject and kind is 409 `REPORT_REQUEST_OPEN` (the index is the backstop).
     - Audit `REPORT_REQUEST_ASSIGNED` (HUMAN).
   - **Cancel:** the same action, a person, a reason. The row's `counterparty_ref` is read as a scalar before the transaction; inside `tx.execute` the FIRST statement is the same `report-request` lock, then the row is re-read: REQUESTED only (409 `REPORT_REQUEST_NOT_OPEN` otherwise). Audit `REPORT_REQUEST_CANCELLED`. Cancel and item 9's link take the same key, so a cancel and a receipt of one request never both succeed.
   - **The read** states the panel verdict NOW beside the one recorded (`agencyNow: EMPANELLED | <reason>`). A later suspension never cancels a request (Decision 15).
   - **Base posture:** the `ACTION_ROLE` `report-request-assign` is declared in `u4-c.json`.

7. **Suites, registration, docs** (Tier 1).
   - **Suites:** `scripts/e2e_guarantee_schemes.py` and `scripts/e2e_vendor_empanelment.py` (sections below).
   - **Registration:** `run_regression.py`, both entries directly after `e2e_musharaka_terms` (`:313`) and before `e2e_bahrain_pack` (`:314`). `e2e_lifecycle_rekyc` stays last.
   - **Docs:**
     - new `docs/GUARANTEE-SCHEMES-AND-VENDORS.md`: the masters, the block, the formula, every refusal code, the not-built list;
     - `docs/handoff/u4-lane-c.md` §1–§9.
     - Text for `docs/FEATURE-COVERAGE.md` and CLAUDE.md is PROPOSED in handoff §9 (U3 lane c owns FEATURE-COVERAGE).
     - The `docs/DEPLOYMENT-HA-DR.md` §4 rows for the two new KeyedLock namespaces (`guarantee-cover`, `report-request`) and their partial unique indexes are PROPOSED in handoff §9 too (the integrator's file).

8. **The guarantee fee through the charges schedule** (Tier 2). helix-common + decision; no decision migration.
   - **`ChargeSchedulePolicy`:**
     - `BASES` gains `PERCENT_OF_COVER`;
     - `SCHEDULE_KEYS` gains `guaranteeScheme`, required with that basis and refused with any other;
     - `BASIS_FIELDS` maps `PERCENT_OF_COVER → {rate}`.
     - The own / other loop (`:200-209`) refuses a field only when the schedule's OWN basis does not list it. Otherwise `rate`, shared by two bases, would be refused for both.
     - The refusal stays one line per owning basis ("rate belongs to basis PERCENT_OF_COVER …", "rate belongs to basis PERCENT_OF_LIMIT …"), never one merged line: `e2e_charges_schedule.py:332` asserts the substring "belongs to basis PERCENT_OF_LIMIT" for a FLAT schedule stating `rate`.
     - The switch's `default` branch is SLAB (`:227-230`), so `PERCENT_OF_COVER` needs its own `case`, in the validator and in `ChargeEngine.gross` (whose `default` is `slab(...)`, `:66-67`).
     - The switch gains the `PERCENT_OF_COVER` rate check beside `PERCENT_OF_LIMIT` (`:219`, same bounds).
     - `validateAtApproval` follows unchanged.
   - **`ChargeEngine.gross`** (`:63-68`): `PERCENT_OF_COVER → amount × rate`, where `amount` is the cover amount the caller passes.
   - **`ChargesService.compute`:** only when a resolved, in-force schedule has basis `PERCENT_OF_COVER`, it reads the covers ONCE through a new strict `UpstreamClient.guaranteeCovers(ref)`.
     - The method is inserted directly after `islamicTerms` (`:494-502`), on the existing `decision.origination` client. It uses `readFailure`, so an outage is 502 and the proposal section reads NOT_STATED, as today.
     - Such a schedule makes a line only for a facility whose cover of record is under `guaranteeScheme`. The line's amount is that cover's amount and currency.
     - The fingerprint's code part gains `|cover:<id>@<schemeVersion>` (`:170-173`), so a waiver reads STALE when the cover moves.
     - `lineView` `amountBasis` = `GUARANTEE_COVER_AMOUNT` (`:320`).
     - Every other schedule and deal is byte-identical, with no covers read.
   - **The scheme's `feeChargeCode`** is informational (the cover view names it). The charge comes from the schedule, never from the scheme.
   - **Frequency** stays ONE_TIME (U2e). An annual fee is Q3.

9. **A received report links to its request** (Tier 2).
   - `AnalyseRequest` gains a LAST component `Long requestId` (`:110-112`). With it absent, analyse is byte-identical.
   - With it present, the request must be REQUESTED, on this application, of this kind and for this collateral (409 `REPORT_REQUEST_MISMATCH`, naming the field). This is checked before any read of the file.
     - The kind is the request's: a stated `reportKind` that differs is the mismatch, and an absent one is taken from the request, never inferred from the text (inference runs only after the file is read, `:190-197`).
     - `requestId` with `reanalyse` is 400. A re-analysis of a linked report (no `requestId`) copies its `request_id` onto the new report and moves the request's `report_id` to it, under the lock below; the request stays RECEIVED.
   - **The link is locked.** The request's `counterparty_ref` is read as a scalar before the transaction. The `tx.execute` lambda's FIRST statement, before `persist` supersedes anything, is `keyedLock.lock("report-request", counterpartyRef)`, then the request is re-read: not REQUESTED is 409 `REPORT_REQUEST_NOT_OPEN` and nothing is persisted. Item 6's cancel takes the same key, and so does a second analyse of the same request.
   - `persist` sets `ThirdPartyReport.requestId` and moves the request to RECEIVED with `report_id`, in the same transaction.
   - When the parser's `issuer` does not contain the assigned `agency_name` (normalised by `ReportIntelligenceService.norm`), the report's `signals` gain "issuer differs from the assigned agency <key>". This is advisory: no refusal, nothing moved.
   - **Migration** `V106.542__u4c_report_request_link.sql` + twin: `ALTER TABLE third_party_reports ADD COLUMN request_id bigint` (nullable, no default) plus an index. The table holds rows, so it needs a rows-present proof (vendor §10).
   - `e2e_report_intelligence` is run unchanged. Lane c does not edit it (U3 lane d edits `:430-441`).

10. **The next-agency proposal** (Tier 2). `GET /api/applications/{ref}/report-requests/next-agency?reportKind=&collateralId=`, a deterministic, read-only advisory.
    - It lists every agency record of the type with its panel and rotation verdict for today.
    - It proposes the EMPANELLED one, within rotation, least recently assigned for the subject. Ties go by record key.
    - It writes nothing and is never applied: a person still requests.
    - Shown as `DETERMINISTIC`, never an AI badge.

11. **Screens** (Tier 3).
    - **`frontend/src/pages/GuaranteeCoverCard.tsx`** (new), mounted in `DealWorkspace.tsx` as one `<section id="ws-guarantee-covers">` directly after the collateral section (`:330-333`, its `</section>` at `:333`), before `CollateralIntelBlock` (`:335`).
      - A `DataTable` of covers: scheme, cover amount, cap basis, status through `StatusChip`.
      - `GateButton`s for propose / confirm / withdraw that show the SoD reason before the click, and `useAction` confirmations.
      - `HumanBadge` on a confirmed cover, `DeterministicBadge` on the cover amount, and the plain line "Moves LGD only on a fresh rating under an LGD pack that declares guarantee cover".
    - **`RatingCard`** (`:1381`; LGD at `:1425`): one `KeyValue` "Guarantee cover" when `scoreBreakdown.guaranteeCover` is present, values through `ValueView`.
    - **`ThirdPartyReports.tsx`**: a "Requests" tab added to the `Tabs` list (`:365-366`) and one render line after `:370`, from new `frontend/src/pages/ReportRequestsTab.tsx`. The request dialog is a `DialogShell`; a refusal is a `RefusalNotice`.
    - **`api.ts`**: `guaranteeCovers` and `reportRequests` as two new exported objects directly after `thirdPartyReports` (`:886-911`).
    - **Rules:** no raw JSON; values through `ValueView`; `term()` reaches every label through the primitives. The new texts stay English (`i18n-unreached-texts.mjs` lists them; no `ar:` namespace). No new screen, so `screen-loaders.ts` is untouched.
    - Run `ui-contract-lint --strict` on each file, then `browser_smoke.mjs` and `ui_contract_sweep.mjs`.
    - **The curated forms** (`config-forms.tsx:180-191`): first check whether saving through the curated form keeps a payload key it does not list.
      - If it drops `empanelment`, add a note to the form ("the empanelment block is edited in Advanced · raw JSON"), and the handoff states it.
      - If it keeps it, leave the file alone. No nested editor is built.

### Suites

**`scripts/e2e_guarantee_schemes.py`** runs on a PRIVATE stack over `_ai_safety_harness.Stack`: OS-assigned ports, all twelve `*_SERVICE_URL`s pinned, and the services the deal fixture needs (config, counterparty, origination, risk, decision, limit, workflow). Read `e2e_musharaka_terms.py` / `_islamic_fixture.py` for the shape; do not edit either.
- Risk's `ORIGINATION_SERVICE_URL` points at a small forwarding proxy inside the suite (stdlib, OS-assigned port). It counts `/guarantee-covers` requests and, on a switch, answers 503 for that path only.
- Each section:
  1. The `GUARANTEE_SCHEME` validator.
     - 400 for each problem: unknown key, `coverPct` 0 / 1.00001 / five decimals, cap without currency, an amount band without `amountCurrency`, `jurisdictions` in eligibility, an org key, `effectiveFrom` > `effectiveTo`, a bad `feeChargeCode` shape.
     - Maker-checker: the maker approving is 403.
     - The seeded `ILLUSTRATIVE_GUARANTEE` is inactive and illustrative.
  2. Propose refusals, each writing nothing (row count before = after):
     - X-Actor 400; an AI agent / a declared SERVICE / no role 403;
     - unknown scheme 404; inactive 409 `GUARANTEE_SCHEME_NOT_IN_FORCE`; outside its dates 409; another jurisdiction's 409 `GUARANTEE_SCHEME_OUT_OF_SCOPE`;
     - an eligibility miss 409 quoting the `DealSelector` reason (facility type, then amount band, then currency);
     - cap currency 409 `GUARANTEE_SCHEME_CURRENCY_MISMATCH`;
     - a source not served 409 (another deal's document, a quarantined one);
     - config stopped 502;
     - a second PROPOSED 409 `GUARANTEE_COVER_PENDING`, and two parallel proposals giving one row.
  3. Cover amounts, recomputed by hand: uncapped, capped, a HALF_UP tie at the minor unit, and a zero-minor-unit currency.
  4. Confirm: the proposer 403; a person with the role 200; twice 409; a scheme version moved 409 `GUARANTEE_SCHEME_MOVED`; a facility amount moved 409 `GUARANTEE_COVER_STALE`; a newer confirmed cover supersedes the earlier one, which keeps its values.
  5. Withdraw: needs a reason (400). Once the deal is routed, propose / confirm / withdraw are 409 `STRUCTURE_LOCKED`.
  6. The deal-of-record read: covers of record; `FACILITY_REMOVED` / `FACILITY_MOVED` under `excluded`; no LGD or fee figure in the answer.
  7. The LGD pack schema. Draft 400 for each problem. Sign-off 409 for a block that fails NOW, proved the way `e2e_islamic_capital` proves its sign-off refusal (read it first). A valid block drafts.
  8. **Byte-identity under the shipped pack.**
     - On a deal with a CONFIRMED cover, `POST /rate` gives the same `lgd` as an identical deal with none.
     - The breakdown has no `guaranteeCover` key, and its key set equals the uncovered deal's.
     - The proxy counted ZERO `/guarantee-covers` requests.
  9. **Activation and pins.**
     - An LGD_MAP version with the block is dual-signed (a policy signer ≠ a model-risk signer).
     - The EXISTING rating row is byte-identical (the read and the database row), and so is its price.
     - An override on it keeps its `lgd`.
     - A fresh `POST /rate` gives the hand-computed blended LGD: base 0.45, a 60% share at `coveredLgd` 0.10 gives 0.24. `breakdown.guaranteeCover` carries the pack code + version, cover ids, scheme versions, amounts and share, and `lgdPackVersion` pins the new version.
     - A re-price after the fresh rating moves the price (proving the LGD reached pricing), while capital is unchanged.
  10. Not counted:
      - a cover in another currency (`COVER_CURRENCY_DIFFERS`, LGD = base);
      - a scheme not in the block (`SCHEME_NOT_IN_LGD_PACK`);
      - covers above EAD (share capped at `maxCoverShare`);
      - a `coveredLgd` above base (capped, `cappedAtBase` true, LGD = base).
  11. Strictness: with the proxy failing `/guarantee-covers`, `POST /rate` is 502 naming origination and the covers, and no rating row is added.
  12. **Figures of record across every cover act** (propose, confirm, supersede, withdraw):
      - byte-identical: the rating rows, capital, pricing, collaterals, facilities, spread, `GET /origination/api/applications/{ref}/locks`, `GET /decision/api/decisions/{ref}/exposure-norms` and the CAD checklist basis;
      - the application status is unchanged.
  13. (Tier 2, item 8) Fees.
      - The `PERCENT_OF_COVER` validator: `guaranteeScheme` required / refused, and `rate` accepted on both percent bases.
      - A covered facility's line = rate × cover amount, recomputed. An uncovered facility, and a cover under another scheme, give no line.
      - A waiver goes STALE after the cover is superseded.
      - With no such schedule, the proxy counts zero decision → origination cover reads, and the lines equal the U2e goldens.
      - `e2e_charges_schedule` is run unchanged.
  14. The base posture: `e2e_base_posture --live` is clean with `u4-c.json` (the three `ACTION_ROLE` keys) and fails with it removed.

**`scripts/e2e_vendor_empanelment.py`** runs on a private stack (config, counterparty, origination, decision for the structure reads).
- Each section:
  1. The validator.
     - 400 for: `to` < `from`; a suspension outside the period or overlapping another; a reason under 5 characters; `reportKinds` empty or naming LEGAL_TITLE; `reportKinds` on CHARGE_AGENCY; `maxConsecutive` 0 / 11; an unknown key inside the block.
     - The three shipped payloads re-submitted unchanged pass, and `MCA_ROC` / `EIRC` / `ARGUS_VALUERS` stay byte-identical.
  2. Request refusals, each writing nothing:
     - X-Actor 400; non-person / no role 403; an RM 403; a body date 400; OTHER_LENDER_SANCTION 400; a collateral not on the deal 400;
     - unknown agency 404; another jurisdiction's record 409; LEGAL_TITLE 409 `REPORT_KIND_HAS_NO_PANEL`;
     - legacy `ARGUS_VALUERS` (no block) 409 `AGENCY_EMPANELMENT_NOT_STATED`; `empanelled: false` 409 `AGENCY_NOT_EMPANELLED`;
     - the day before `from` and the day after `to` 409 `AGENCY_NOT_EMPANELLED` (and `from` / `to` themselves pass: inclusive);
     - inside a suspension 409 `AGENCY_SUSPENDED` with its window and reason;
     - a kind not served 409 `AGENCY_KIND_NOT_SERVED`;
     - a record whose stored block was made invalid after approval (planted the way `e2e_islamic_capital` plants a stored pack) 409 `AGENCY_RECORD_INVALID`;
     - a COLLATERAL rotation rule and no `collateralId` 409 `ROTATION_SUBJECT_NOT_STATED`;
     - config stopped 502.
  3. Assignment pins the agency key + version, the panel basis and the rotation basis (`NOT_STATED_ON_RECORD` with no rule).
  4. Rotation.
     - COLLATERAL, `maxConsecutive` 2: the third consecutive request to Agency A is 409 `AGENCY_ROTATION_REQUIRED`, naming 2 / 2 and Agency B.
     - A CANCELLED request does not count, and Agency B in between resets the run.
     - COUNTERPARTY subject: across two applications of one counterparty.
  5. Concurrency: two parallel requests for one subject give exactly one row and one 409.
  6. Cancel: needs a reason; RECEIVED / CANCELLED 409 `REPORT_REQUEST_NOT_OPEN`. (Tier 2) A cancel and an analyse naming the same request, sent in parallel: exactly one succeeds, and the request ends either CANCELLED with no report linked or RECEIVED with one.
  7. A suspension authored after assignment leaves the request REQUESTED and reads `agencyNow: AGENCY_SUSPENDED`.
  8. (Tier 2, item 10) The next-agency proposal is deterministic run to run, never an ineligible agency, and writes nothing (row counts).
  9. (Tier 2, item 9) The analyse link.
     - A mismatched kind / collateral / application is 409 `REPORT_REQUEST_MISMATCH` before any file read (a quarantined file shows it: the mismatch answers, not the quarantine).
     - With no `reportKind` in the body, the request's kind is used; `requestId` with `reanalyse` is 400.
     - A matching one links the report and makes the request RECEIVED. A second analyse naming it is 409 `REPORT_REQUEST_NOT_OPEN`, and two in parallel link exactly one report.
     - A re-analysis of the linked file (no `requestId`) carries the link to the new report: the request stays RECEIVED and its `report_id` names the new report.
     - A different issuer adds the signal, and the findings are unchanged.
     - Analyse without `requestId` returns the same report shape as before.
  10. Rows-present proof for `V106.542`.
      - The rows must be written at the OLD schema. The lane's own jar cannot write them below `V106.542`: its `ThirdPartyReport` maps `request_id`, so an analyse there fails. Use a data directory the `<cut>` stack itself populated (`e2e_report_intelligence` leaves `third_party_reports` rows), copied.
      - Run CLAUDE.md's ADD COLUMN harness over that copy: `python3 scripts/e2e_flyway_migration.py --service origination-service --version 106.542 --base <copy>`. It boots the lane's jar at the predecessor (`106.541`), then at `106.542`, then at the head, on a private port. Quote its output in the handoff.
      - Every column of every row stays byte-identical with its id, `request_id` is NULL, and the index exists.
      - Both lines run (SQLite here; the PostgreSQL twin through `check_migration_parity.py`).
  11. Figures of record: collateral rows, reports, findings, observations, the application and its locks are byte-identical across every request act.

### Shared files: lane c's anchors

These are verbatim; see "Coordination" in the common brief.

- **`helix-common/.../rbac/ProtectedAction.java`:**
  - `REPORT_REQUEST_ASSIGN` directly after `REPORT_OBSERVATION_CLOSE` (`:332-333`);
  - `GUARANTEE_COVER_PROPOSE` / `_CONFIRM` directly after `ISLAMIC_TERM_CONFIRM` (`:472`).
  - Never after the last constant (`:478`, whose `;` every end-appending lane would change). U3 lane d anchors after `:306`.
- **`config-service/.../api/MasterController.java`:** two lines directly after `ServicingPolicy.validate` (`:135`). U3 lane d anchors after `:173`.
- **`config-service/.../service/ConfigService.java`:** draft before `:295`, sign-off before `:747`.
- **`risk-service/.../service/RiskService.java`:** one block after `:272`, one expression at `:356`. **`risk-service/.../client/OriginationClient.java`:** after `:282`.
- **`origination-service/.../reports/ReportIntelligenceService.java`** (Tier 2): `AnalyseRequest` `:110-112`, a check in `analyse` after the kind check (`:170`), the `tx.execute` lambda (`:228-229`, the request lock as its first statement when `requestId` is present), and `persist` (`:232-270`). **`ThirdPartyReport.java`:** one field.
- **Tier 2 (U2e's code):**
  - `helix-common/.../charges/ChargeSchedulePolicy.java` (`:63`, `:71-72`, `:75-78`, `:200-209`, `:219`);
  - `decision-service/.../charges/ChargeEngine.java` (`:63-68`);
  - `ChargesService.java` (`:128-153`, `:170-173`, `:320`);
  - `client/UpstreamClient.java` (after `:502`).
- **`frontend/src/pages/Masters.tsx`:** after `:65` (U3 c after `:93` / `:109`, d after `:171-172`).
- **`scripts/run_regression.py`:** after `:313` (`e2e_musharaka_terms`), before `:314` (`e2e_bahrain_pack`). U3 f edits the `e2e_base_posture` description at `:315`, so `:314` must stay unchanged between the two hunks. Other anchors: U3 c `:278`, U3 d `:282-283`, U3 f `:303`, U3 e `:306`, U2 d `:318`, U3 a `:336`.
- **Tier 3:** `frontend/src/pages/DealWorkspace.tsx` (after `:333`; RatingCard near `:1425`), `ThirdPartyReports.tsx` (`:365-370`), `frontend/src/api.ts` (after `:911`; U3 anchors `:811`, `:833-836`, `:2414`), possibly `config-forms.tsx` (`:180-191`).
- **New files:**
  - helix-common `facility/GuaranteeSchemePolicy.java`, `GuaranteeCoverLgdSchema.java`, `AgencyPanelPolicy.java`;
  - origination `entity/FacilityGuaranteeCover.java`, `repo/FacilityGuaranteeCoverRepository.java`, `service/GuaranteeCoverService.java`, `api/GuaranteeCoverController.java`, `reports/ThirdPartyReportRequest.java`, `reports/ThirdPartyReportRequestRepository.java`, `reports/ReportRequestService.java`, `reports/ReportRequestController.java`;
  - the three origination migration pairs;
  - risk `service/GuaranteeCoverLgd.java`;
  - config `seed/GuaranteeVendorSeeder.java`;
  - `config/base-posture/in-force.d/u4-c.json`;
  - both suites;
  - `docs/GUARANTEE-SCHEMES-AND-VENDORS.md`, `docs/handoff/u4-lane-c.md`;
  - Tier 3 `GuaranteeCoverCard.tsx`, `ReportRequestsTab.tsx`.

**Do NOT edit:**
- `MasterSeeder.java` (the agency seeds stay as shipped), `RulePackSeeder.java` (no shipped LGD_MAP gains the block), `MasterDataService.java`, `DecisionService.java`, `CLAUDE.md`, any `application.yml`.
- `RatingEngine.java`, `CapitalEngine.java`, `ExternalRatingService.java`, `RarocCaseService.java`, `CalibrationPreviewService.java`, `PricingEngine`.
- `ThirdPartyReportController.java`, `ReportTextParser.java`, `ReportComparisonService.java`, `scripts/e2e_report_intelligence.py`, `scripts/e2e_charges_schedule.py`, the U2e goldens, `scripts/_ai_safety_harness.py`, `scripts/_islamic_fixture.py`, `scripts/e2e_smoke.py`, `scripts/run-all.sh`.
- `OriginationMasterClient.java` (its strict list is enough), `DealSelector.java`, `PromptNormaliser.java`, `docs/HTTP-CLIENT-INVENTORY.md` (no new client), `airgap_check.py` (no outbound path), `check_masters_catalogue.py`, `screen-loaders.ts`, `workbenches.ts`, `case-stages.ts`, the `ar` catalogue files.
- The `collaterals` table, `AddCollateralRequest` and the COLLATERAL `FIELD_POLICY`.
- Everything U2 lane d owns, and the FinExtract ICON template.

### Mutation proofs

Each runs on a throwaway stack and is reverted; state the failing case in the handoff.
- Read the covers on every rating, block or not: guarantee §8 (proxy count) fails.
- Blend with the shipped pack's absent block treated as `coveredLgd` 0: §8 fails.
- Count a cover in another currency: §10 fails.
- Drop the min(coveredLgd, base) cap: §10 `cappedAtBase` fails.
- Recompute LGD on override: §9 fails.
- Swallow the covers read failure as "no cover": §11 fails, because a rating row is written.
- Let the proposer confirm: §4 fails.
- Drop the `KeyedLock` and the partial unique index: §2 parallel proposals and vendor §5 fail.
- Skip the scheme version check at confirm: §4 `GUARANTEE_SCHEME_MOVED` fails.
- Drop the sign-off schema check: §7 fails.
- Treat a legacy `empanelled: true` record with no block as empanelled: vendor §2 fails.
- Make `to` exclusive: vendor §2's boundary case fails.
- Accept a body date: vendor §2 fails.
- Count CANCELLED requests in the run: vendor §4 fails.
- Lock by application instead of counterparty: vendor §4's COUNTERPARTY case and §5 fail.
- (Tier 2) Apply `PERCENT_OF_COVER` to an uncovered facility: §13 fails.
- (Tier 2) Keep the `rate` other-basis refusal: §13's validator case fails.
- (Tier 2) Write `request_id DEFAULT 0`: vendor §10's NULL check fails.
- (Tier 2) Drop the `report-request` lock from the analyse link: vendor §6's parallel cancel / analyse and §9's two parallel analyses fail.
- (Tier 2) Merge the shared-field refusal into one line: `e2e_charges_schedule` §1 fails on "belongs to basis PERCENT_OF_LIMIT".
- Skip the read-time `AgencyPanelPolicy.problems`: vendor §2's `AGENCY_RECORD_INVALID` case fails.

### Decisions taken (conservative defaults)

1. **A cover is a facility-level security beside collateral, not a `collaterals` row.** A row would be haircut into capital by a code default, reduce the UNSECURED norm figure, enter LTV, the CBS feed and the CAD security key, and flip `secured`-driven LGD keys. "A collateral type" in the plan is honoured as the security kind the UI shows next to collateral.
2. The LGD effect exists only where an LGD_MAP in force declares `guarantee_cover`. Absent means no read, no key and byte-identical figures.
3. `COVERED_SHARE_SUBSTITUTION` is the one method: a covered share at the pack's covered LGD, the rest at the base. It is closed and named, so another method is a new value, not a code branch elsewhere.
4. A cover never raises LGD (min with the base). The share is capped at `maxCoverShare`, which defaults to 1.
5. Only covers in the deal currency count. Nothing is converted, and the rest are listed with the reason.
6. Only a fresh `POST /rate` reads covers. Overrides, modifiers, the trail, and the EXTERNAL lane's own LGD are unchanged. An existing rating never moves.
7. Capital, the exposure norms, the CAD checklist and LTV do not see the cover (Q1, Q4).
8. The fee is U2e's ONE_TIME charge on the cover amount. The scheme record names its code and never holds a fee figure.
9. A cover needs a served document of the application as its evidence, recorded and not judged (Q2).
10. Proposer ≠ confirmer, both persons, by `ActorIdentity.same`, with the roles above. The cover follows the structure lock, because it is a rating input.
11. Eligibility is the one `DealSelector`, closed. The jurisdiction is the record's scope, and an amount band names its currency.
12. Empanelment is ONE nested `empanelment` block on the existing records. The top-level keys stay as they are (this lane validates only the block), and the shipped payloads stay valid byte for byte. On `CHARGE_AGENCY` the block is validated and read by nothing in U4.
13. No block means not assignable (`AGENCY_EMPANELMENT_NOT_STATED`), even with `empanelled: true`. The period is inclusive at both ends. The request date is the server's.
14. Rotation is per agency record (the plan extends "those two masters", no `VENDOR_PANEL`): the maximum consecutive assignments per subject, CANCELLED excluded.
15. An assignment is judged on its request date. A later suspension flags it and never cancels it.
16. Risk takes no migration. The pin is the JSON breakdown, at most 50 covers listed.
17. Ids only, no `<PFX>-` reference (`PromptNormaliser` is off limits).
18. The seeded scheme is global, invented, inactive and illustrative. No jurisdiction's real scheme content ships on base (R1, U2 lane d's sourcing rule).
19. No new HTTP client, egress channel, model call or outbound path. Every cross-service read is on an existing named client.
20. The RM does not hold `report-request-assign`: rotation exists to keep valuer choice away from the deal's owner (Q6).
21. `VENDOR_MASTER` is untouched. The portfolio stock-audit RFQ keeps choosing from it with no panel check; the report request (item 6) reads `VALUATION_AGENCY` only (Q11).

### Open questions

These are for the owner; the defaults above apply until answered.
- **Q1.** Should a scheme guarantee also be recognised in capital (risk-weight substitution under a `CAPITAL_SA` key)? Default: no.
- **Q2.** Should a cover count for LGD before the guarantor issues its certificate, or only on a certificate document kind? Default: it counts once confirmed on the named evidence.
- **Q3.** Annual (recurring) guarantee fees need a frequency U2e does not have. Build it in a later week? Default: ONE_TIME only (Decision 8).
- **Q4.** Should a confirmed cover reduce the B4 UNSECURED norm figure? Default: no (Decision 7).
- **Q5.** Under EXTERNAL_OF_RECORD, should Helix's challenger LGD or the standalone RAROC case read covers? Default: no (Decision 6).
- **Q6.** Should rotation be a bank-wide rule rather than per record, and should the RM be allowed to request? Default: per record, RM excluded (Decisions 14, 20).
- **Q7.** LEGAL_TITLE and LIE reports have no panel master (advocates, LIEs). Add masters later, or allow those kinds on `VALUATION_AGENCY`? Default: 409 `REPORT_KIND_HAS_NO_PANEL`.
- **Q8.** Should a valuation report be REQUIRED to arrive through an assigned request (a switch, shipped OFF)? Default: not built; `requestId` stays optional.
- **Q9.** Real scheme content (cover %, caps, fees, eligibility) for India: sourced the way U2 lane d sources pack values, and shipped as an overlay or on a client branch? Default: none on base (Decision 18).
- **Q10.** Should an LGD_MAP declaring `guarantee_cover` need an impact preview before the model-risk sign-off, as RATING_PD_MAP does? Default: no preview gate; the dual sign-off stands.
- **Q11.** Should the portfolio stock-audit RFQ (`VENDOR_MASTER`) apply the panel too, or should STOCK_AUDIT / INSPECTION requests draw from `VENDOR_MASTER`? Default: no (Decision 21).
- **Q12.** The shipped `CHARGE_AGENCY` records are registries. Does empanelment apply to them, and who would read it? Default: the block is validated and inert.

### Cut lines

These are the tier list above.
- Items 3 and 4 are one unit. Item 3's refuse-every-block fallback is the safety net.
- Item 8 cut: `feeChargeCode` is refused.
- Item 9 cut: no `V106.542`.
- Item 10 cut: no proposal read.
- Item 11 cut: API only.

### Risks

- **The rating hot path.** `RiskService.rate` is every deal's figure path. The block-absent branch must make no call and add no key (§8 and its mutation proof).
- **U2e's code** (Tier 2). `ChargeSchedulePolicy`'s shared-field change alters a refusal message's trigger, so run `e2e_charges_schedule` unchanged and diff its goldens.
- **E2's service** (Tier 2). `e2e_report_intelligence` is run unchanged. U3 lane d edits that suite at `:430-441`; lane c does not touch it.
- **`CHARGE_AGENCY`.** No U4 lane reads it (U4 lane a files through `FILING_ENDPOINT` and lists the agency masters as do-not-touch), and U2 lane d's review records `MCA_ROC` as shipped. Lane c validates only `empanelment`, changes no seed, and states that a `CHARGE_AGENCY` block is inert.
- **The structure-lock window** (item 2): checked before the transaction, as the Islamic-term precedent does. It cannot move a figure, but one cover act can land just after a route. The handoff §8 states it.
- **The analyse link** (Tier 2, item 9) adds a lock as the first statement of E2's persist transaction when `requestId` is present. Without `requestId` the transaction is unchanged; `e2e_report_intelligence` proves it.
- **Migration order.** `V106.540`–`542` sort above U3's `V106.460`–`469` / `V106.490` and U4 lane a's `V106.520`–`529`. A store that applied lane c's migrations first will refuse those (`out-of-order` false). The integrator merges in block order on a fresh data directory, and the rows-present proof boots at the cut's floor.
- **Shared library.** helix-common changes need `mvn -DskipTests clean package`. Verify `GuaranteeCoverLgdSchema` and `AgencyPanelPolicy` in the deployed jars with the `javap` recipe.
- **The curated agency forms** may drop the nested block on save (item 11's check).
- **`DealWorkspace.tsx`.** Lane c is its only U4 editor (U4 lane a mounts its panel in `Perfection.tsx`; no U3 lane edits the file). Lane c's anchor is the line after the collateral `</section>` only.

### Proposed CLAUDE.md text

Two bullets, for the integrator.
- **After "Ratings pin their calibration":**
  > **A guarantee scheme moves LGD only through the LGD pack, and only on a fresh rating** (U4c, origination V106.540). `GUARANTEE_SCHEME` (helix-common `GuaranteeSchemePolicy`, maker-checker) holds cover %, an optional cap, eligibility (`DealSelector`) and the fee's charge code. A cover is proposed and confirmed by two people (`guarantee-cover-propose` ≠ `-confirm`) beside collateral, never as a `collaterals` row, under the structure lock. Risk reads covers (strictly, 502) only when the LGD_MAP in force declares `guarantee_cover` (`GuaranteeCoverLgdSchema`; draft 400, sign-off 409, engine 409). The method is `COVERED_SHARE_SUBSTITUTION` in the deal currency, never above the base LGD, pinned in `scoreBreakdown.guaranteeCover`. The fee is U2e's `PERCENT_OF_COVER` charge. Capital, norms and existing ratings are unchanged (`e2e_guarantee_schemes`).
- **After "A third-party report finding is a quote on a page":**
  > **A third-party report is requested only from an agency empanelled on the request date** (U4c, origination V106.541). `VALUATION_AGENCY` / `CHARGE_AGENCY` carry an optional `empanelment` block (helix-common `AgencyPanelPolicy`: period, suspensions, report kinds, rotation). `POST /origination/api/applications/{ref}/report-requests` is a person holding `report-request-assign`, under `KeyedLock("report-request", <counterparty>)`. It is 409 `AGENCY_NOT_EMPANELLED` / `AGENCY_EMPANELMENT_NOT_STATED` / `AGENCY_SUSPENDED` / `AGENCY_KIND_NOT_SERVED` / `AGENCY_ROTATION_REQUIRED`. Nothing of record moves (`e2e_vendor_empanelment`).

### Verification notes

Checked against `cd91fc72` (`product/base`), read-only.

**Changed:**
1. **The U4 lane a claim was false.** `u4-brief-a.md:294` lists `CHARGE_AGENCY` / `VALUATION_AGENCY` as do-not-touch, and lane a files through its own `FILING_ENDPOINT`. Removed "shared with U4 lane a" and "later, U4 lane a reads it" from item 5, Decision 12 and Risks. A `CHARGE_AGENCY` block is now stated as validated and inert, and its seeds are noted as registries (Q12).
2. **Item 6 cancel and item 9 link had no lock.** Both now take `KeyedLock("report-request", counterpartyRef)` as the FIRST statement of their transaction, with the key read as a scalar first and the row re-read after the lock (409 `REPORT_REQUEST_NOT_OPEN`). Without that, a cancel and a receipt of one request could both succeed, and two analyses could link one request twice.
3. **Item 9 checked the kind before the kind exists.** With no `reportKind`, analyse infers it only after reading the file (`ReportIntelligenceService.java:190-197`). With `requestId`, the kind is now the request's. `requestId` with `reanalyse` is 400, and a re-analysis carries the link to the new report.
4. **Item 6 gaps.** Added the read-time hold (`AGENCY_RECORD_INVALID`) and `ROTATION_SUBJECT_NOT_STATED` for a COLLATERAL rule with no collateral.
5. **Item 2 withdraw** now takes the `guarantee-cover` lock first. The structure-lock check outside the transaction is stated as a residual window, matching the `IslamicTermService` precedent (`:116`, no re-check inside).
6. **Item 8 would have broken `e2e_charges_schedule`.** `e2e_charges_schedule.py:332` asserts "belongs to basis PERCENT_OF_LIMIT" for a FLAT `rate`, so the shared-field refusal stays one line per owning basis. Also noted that the validator's switch (`:227-230`) and `ChargeEngine.gross` (`:66`) default to SLAB, so `PERCENT_OF_COVER` needs its own case in both.
7. **Rows-present proof (vendor §10) could not be built as written.** The lane's own jar cannot write `third_party_reports` below `V106.542`, because its entity maps `request_id`. It now uses a data directory the cut's stack populated, under `scripts/e2e_flyway_migration.py --service origination-service --version 106.542`.
8. **Numeric columns** now carry the U2e precision on both lines (`numeric(22,4)` amounts, `numeric(10,4)` share; `V99.8.440`).
9. **Anchors corrected.**
   - `DealWorkspace.tsx`: the collateral section is `:330-333` and `CollateralIntelBlock` is `:335`, so the insert goes after `:333`.
   - `run_regression.py`: added U3 f's `e2e_base_posture` description edit at `:315`, with `:314` unchanged between the two hunks, and U2 d at `:318`.
   - The other LGD readers now cite `ExternalRatingService` `:570` / `:584` / `:612-617` and `RarocCaseService` `:245` / `:256`.
   - The E2 persist lambda is `:228-229`.
10. **`VENDOR_MASTER`** (portfolio stock-audit RFQ, `MonitoringArtifactService.java:229-246`) is now named, with Decision 21 (untouched) and Q11.
11. **Build order and stop point inside Tier 1**: the guarantee half and its suite first. Every open question now carries its default.
12. **Co-edit record** `u4-coedits-c.json` updated to match.

**Verified unchanged:**
- **Floors.** Origination `V106.390`, risk `V109.120` and config `V2.290` on both lines; `V106.540`–`542` are free. Seeder order 52 is free.
- **Risk.**
  - `RatingEngine` `:254-257` / `:264-271` / `:274-276`.
  - `RiskService.rate` `:210-212`, `:217`, `:226`, `:266-272`, `:356`, `:365`, `:1113`.
  - `RulePackDto.map`, `DefaultRulePacks:29`, `RulePackSeeder` `:105` / `:140` / `:180`.
  - `CapitalEngine` `:75` / `:178` / `:267`, `PortfolioService:111`.
- **Config.**
  - `ConfigService` `:282-295` / `:736-747` (the CAPITAL_SA islamic precedent).
  - `MasterController.gate()` `:103-178` with `:135`, called at `:226` / `:240` / `:263`.
  - The `MasterSeeder` ProtectedAction loop `:949-953`; `ChargesSeeder` `:74-80` (the `delivered` check, validate, then `seedIfAbsent`).
- **Charges (U2e).**
  - `ChargeSchedulePolicy` `:63`, `:71-72`, `:75-78`, `:112`, `:131`, `:200-219`, `:275-296`.
  - `ChargeEngine` `:63-68`; `ChargesService` `:128-152`, `:141-142`, `:155`, `:160`, `:170-173`, `:320`.
  - `DealSelector` `:57`, `:70-78`, `:151-182`.
- **Origination.**
  - `OriginationMasterClient.listActiveStrict` `:62-71` (its DTO carries `version`).
  - `IslamicTermService` anchors; E2 controller and service anchors; `ReportTextParser.KINDS`.
  - Frontend anchors: `ThirdPartyReports.tsx` `:365-370`, `api.ts` `:886-911`, `Masters.tsx` `:63-65`, `config-forms.tsx` `:180-191`.
- **ProtectedAction** `:332-333`, `:472`, `:478`.
- **Base posture.** `u2-e.json` shape; the three ACTION_ROLE keys.
- **`_islamic_fixture.SERVICES`** includes the gateway, and `Stack(per_service_env=…)` lets risk alone point `ORIGINATION_SERVICE_URL` at the suite's proxy.
- **Guarantee §9 arithmetic.** 0.6 × 0.10 + 0.4 × 0.45 = 0.24.
- **Invariants.** No client name, no model identifier, no new HTTP client or egress path, no PromptFence site. No borrower personal data: guarantors and agencies are institutions.

**Residual risks:**
- The structure-lock window (item 2).
- A `CHARGE_AGENCY` block nothing reads (Q12).
- The two-hunk adjacency in `run_regression.py` around `:314`.
- `RiskService.rate` stays on the figure path, guarded by §8 and its mutation proofs.
