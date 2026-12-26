# U4 lane c — guarantee schemes and vendor empanelment: handoff

- **Branch:** `claude/ubi-u4-c-guarantees-vendors`
- **Cut:** `0e5bdbc1`
- **Briefs:** `docs/handoff/u4-brief-common.md` (wins where they differ) and `docs/handoff/u4-brief-c.md`
- **Reference doc:** `docs/GUARANTEE-SCHEMES-AND-VENDORS.md`, which sets out the masters, the block, the formula, every
  refusal code and the not-built list.

## 1. What was built

| # | Item | Where | Summary |
|---|---|---|---|
| 1 | `GUARANTEE_SCHEME` master | helix-common `facility/GuaranteeSchemePolicy`; one line in `MasterController.gate()`; config `seed/GuaranteeVendorSeeder` (order 52) | A closed payload: label, guarantor, `coverPct`, optional cap / `feeChargeCode` / eligibility (a closed `DealSelector`) / dates, `active`, `illustrative`. Checked at submit, bulk and approval, and again on every read (409 `GUARANTEE_SCHEME_INVALID`). The deal-jurisdiction record beats a global one. Seed: `ILLUSTRATIVE_GUARANTEE`, global, inactive, illustrative. |
| 2 | Facility guarantee cover | origination `GuaranteeCoverService`, `GuaranteeCoverController`, `FacilityGuaranteeCover`, V106.540 | Recorded BESIDE collateral, never in `collaterals`. Propose: a person holding `guarantee-cover-propose`. Confirm: a different person holding `guarantee-cover-confirm`. Withdraw: needs a reason. Strict scheme read; eligibility through `DealSelector.mismatch`; cover amount = min(`coverPct` × amount, cap), HALF_UP to minor units; evidence must be a served document of this deal; the structure lock applies; one PROPOSED cover per facility (`KeyedLock("guarantee-cover")` plus a partial unique index). Also the per-facility read and the deal-of-record read, with `excluded` FACILITY_REMOVED / FACILITY_MOVED. |
| 3 | LGD_MAP `guarantee_cover` block | helix-common `GuaranteeCoverLgdSchema`; `ConfigService` draft (400) and sign-off (409) | `COVERED_SHARE_SUBSTITUTION`, `maxCoverShare`, `schemes.{code}.coveredLgd`. The CAPITAL_SA islamic-block pattern. |
| 4 | The rating reads covers only under such a pack | risk `GuaranteeCoverLgd` (pure), `RiskService` (one block, one expression), `OriginationClient.guaranteeCovers` (strict) | No block means no read, no key, and a byte-identical LGD. With the block, only a fresh `POST /rate` reads covers, and an outage is 502 with no row written. The blend is `(1−s)·base + Σ(aᵢ/EAD)·min(coveredLgd, base)`, pinned in `scoreBreakdown.guaranteeCover`. Existing ratings, overrides and modifiers never move. Capital never sees the cover. |
| 5 | Agency `empanelment` block | helix-common `facility/AgencyPanelPolicy`; one line in `gate()` | Period (inclusive at both ends), suspensions, `reportKinds` (VALUATION_AGENCY only) and rotation. The verdict order: NOT_EMPANELLED, then EMPANELMENT_NOT_STATED, then SUSPENDED, then KIND_NOT_SERVED. The shipped payloads pass byte for byte. A CHARGE_AGENCY block is validated and inert. |
| 6 | Third-party report requests | origination `reports/ReportRequestService`, `ReportRequestController`, `ThirdPartyReportRequest`, V106.541 | A person holding `report-request-assign` (CREDIT_OPS, CAD_OPS; never the RM). The request date is the server's. Strict agency read; 409 on every verdict other than EMPANELLED; rotation under `KeyedLock("report-request", counterpartyRef)`; one REQUESTED request per (application, subject, kind), backed by a partial unique index; the agency, panel and rotation basis are pinned; cancel takes a reason. A later suspension shows as `agencyNow` and never cancels. |
| 7 | Suites, registration, docs | `scripts/e2e_guarantee_schemes.py`, `scripts/e2e_vendor_empanelment.py`, `run_regression.py`, `Masters.tsx`, `config/base-posture/in-force.d/u4-c.json`, `docs/GUARANTEE-SCHEMES-AND-VENDORS.md` | See §4. |
| 8 | (Tier 2) The fee as a `PERCENT_OF_COVER` charge | helix-common `ChargeSchedulePolicy`; decision `ChargeEngine`, `ChargesService`, `UpstreamClient.guaranteeCovers` | `rate` × the cover amount of record, under the schedule's `guaranteeScheme`. Covers are read strictly and only while such a schedule is in force. The fingerprint carries the cover id and scheme version, so a waiver goes STALE when the cover moves. A cover no longer of record gives a NOT_STATED line (`GUARANTEE_COVER_NOT_OF_RECORD`), never a dropped one. |
| 9 | (Tier 2) A received report links to its request | `ReportIntelligenceService` (`AnalyseRequest.requestId`, the lock as the transaction's first statement, `persist`), `ThirdPartyReport.requestId`, V106.542 | The link is checked before the file is read (MISMATCH / NOT_OPEN). The request becomes RECEIVED in the same transaction. A re-analysis carries the link to the new report. An issuer that does not match the agency adds an advisory signal. Without `requestId`, analyse is byte-identical. |
| 10 | (Tier 2) Next-agency proposal | `GET …/report-requests/next-agency` | Deterministic and read-only. It proposes the empanelled agency, within rotation, that was least recently assigned for the subject, ties broken by key. It is advisory. |
| 11 | (Tier 3) Screens | — | **CUT**; see §7. |

## 2. Commits

```
7025e58 guarantee schemes, facility guarantee covers and the LGD pack's guarantee_cover block
f825548 third-party report requests assigned to an empanelled agency
f129f0d e2e_guarantee_schemes
4fafcd6 e2e_vendor_empanelment, both suites registered, GUARANTEE_SCHEME in the masters catalogue
8987bee the guarantee fee as a PERCENT_OF_COVER charge (Tier 2 item 8)
f8cde10 a received report links to its request (Tier 2 item 9, origination V106.542)
7268be6 doc; a dual-role proposer is refused by the SoD rule
6380dee review fixes (stale cover fee NOT_STATED, confirm re-check under the lock, stronger suite checks)
(this handoff is the last commit)
```

## 3. Migrations

**Origination** (each on both lines, `db/migration/` and `db/migration-postgres/`, identical version and description):

| Version | What it does |
|---|---|
| `V106.540__u4c_facility_guarantee_covers` | `facility_guarantee_covers` plus a partial unique index on one open cover per facility |
| `V106.541__u4c_third_party_report_requests` | `third_party_report_requests` plus a partial unique index on one REQUESTED request per subject and kind |
| `V106.542__u4c_report_request_link` | `third_party_reports.request_id bigint` (nullable, no default) plus `idx_tpr_request` |

- `check_migration_parity.py` reports OK.
- **Unused and lost:** origination `V106.543`–`549`, and the whole risk block `V109.540`–`549`. Risk needed no migration, because the LGD pin lives in the existing `scoreBreakdown` JSON.
- **Personal data:** no new table holds borrower-side personal data. The cover rows hold scheme codes, amounts, document ids and staff actor names. The request rows hold agency keys and names (firms, not people) and staff actor names. No catalog entry is proposed.

## 4. Verification

| Check | Result |
|---|---|
| Build | `mvn -o -DskipTests -Dmaven.compiler.release=21 clean package` passed (exit 0). The `javap` / class-file check of the deployed jars found `ChargeSchedulePolicy` carrying `PERCENT_OF_COVER` and `guaranteeScheme`, and `AgencyPanelPolicy.evaluate`, `GuaranteeSchemePolicy` and `GuaranteeCoverLgdSchema` present in the helix-common embedded in the decision, origination and risk jars. |
| `e2e_guarantee_schemes` | **111 passed, 0 failed** (private stack) |
| `e2e_vendor_empanelment` | **80 passed, 0 failed** (private stack) |
| Rows-present proof for V106.542 | `python3 scripts/e2e_flyway_migration.py --service origination-service --version 106.542 --base <copy>`: **25 passed, 0 failed**. Ids and every column of every row stayed byte-identical, `request_id` is NULL, and `idx_tpr_request` exists. See the store note under the table. |
| `e2e_base_posture --live` | Round 1, on the untouched fresh stack: **31 passed, 0 failed**. In round 1 the removed-file case was run once by hand. Round 2 built it as guarantee §14 (`base_posture_pair`): every suite run repeats the clean run against the private stack and a copy of the script with `u4-c.json` removed, which must fail naming the three keys. See §10. |
| Full regression | Fresh `HELIX_DATA_DIR`, `run-all.sh`: **PASS: 260 suites, 20,984 assertions passed, 0 failed, 6,124.6 s** (report `regression-reports/20261225T035614.md`, source `c20198a`, which is code-identical to `6380dee`). That is the reference plus four suites and 345 assertions: this lane's two suites (`e2e_guarantee_schemes` 111 / 0, `e2e_vendor_empanelment` 80 / 0) and lane a's. `e2e_base_posture` 31 / 0 and `e2e_postgres_profile` 142 / 0 inside the run. `e2e_channel_intake_safeguards` (83 / 0) and `ui_chains` passed first time, with no rerun needed. The reference is `a2b8c7a4`: 256 suites, 20,639 assertions passed, 0 failed. |
| Static guards | `check_migration_parity` OK; `check_http_client_timeouts` OK; `check_pinned_supply_chain` OK; `check_masters_catalogue` OK (96 seeded types); `airgap_check` 23 / 0; `gen_http_client_inventory --check` up to date; `check_client_content` 0 (hard, before every push); the commit-message check clean every time. |
| Frontend (`Masters.tsx`, one entry) | `npm ci`, `tsc --noEmit` OK, `vite build` OK; `ui-contract-lint --strict src/pages/Masters.tsx` 0 violations; every `*:selftest` (rtl, i18n, case, workbench, screens, lint) exit 0. Browser suites against Vite on the regression's stack: `browser_smoke` 86 passed / 0 failed with 0 page errors; `ui_contract_sweep` 2,945 assertions over 90 routes, 0 failed; `ui_chains` 129 passed, 0 failed, 4 skipped (the sweep's own unseeded subjects). |

**The store for the rows-present proof.** The brief asked for a data directory that the cut's `e2e_report_intelligence`
populated. I used a store migrated by the cut's own jar (`0e5bdbc1`, head V106.390), with three `third_party_reports`
rows (ids 11, 12, 15) inserted at that old schema by SQL. This is listed under "Decisions taken".

### Mutation proofs

Each was applied to the working tree, built, run, reverted, and followed by a clean rebuild.

| Mutation | Check that failed |
|---|---|
| (a) `RiskService` reads the covers on every rating, block or not | guarantee §8 "risk made ZERO /guarantee-covers reads" (1 → 4), and §9 "the fresh rating made one covers read" |
| (b) `GuaranteeCoverService.confirm`: `if (false && ActorIdentity.same(...))` | The original §4 "the proposer cannot confirm (403)" did **not** fail: `rm.user` holds no confirm role, so the role check refused it. I added a dual-role person (RM and CREDIT_OFFICER). The new check §4 "a proposer holding the confirm role too is still refused" fails under the mutation (105 / 1) and passes restored. |
| (c) `AgencyPanelPolicy`: a payload with no block reads EMPANELLED | vendor §2 "legacy ARGUS_VALUERS … AGENCY_EMPANELMENT_NOT_STATED", plus 3 more (72 / 4) |
| (d) decision ignores origination's `excluded` covers | guarantee §13 "once the covered facility's amount moves, the fee line is NOT_STATED" (110 / 1) |

**Not run, with the reason:**

> Superseded by §10.3 (round 2): every brief mutation has a row; the locks are raced in e2e_postgres_profile §5u.
> Round 3 (§11) makes the report-request races deterministic and adds B15 and B19.

- **The `KeyedLock` and the partial unique index.** On the private SQLite stacks (pool 1) `KeyedLock` is a no-op and the
  single writer serialises the two requests anyway. The race checks (guarantee §2, vendor §5 and §9 / §6) therefore
  cannot fail when the lock is removed. `e2e_postgres_profile` ran green in the regression (142 / 0, so both migration lines match), but it
  does not race these two locks. A two-instance race on them is a follow-up, for the integrator's merged check. The sequential refusals (`GUARANTEE_COVER_PENDING`,
  `REPORT_REQUEST_OPEN`) are asserted with their codes.
- **The other brief mutations**, not run for time: absent block treated as `coveredLgd` 0; counting another currency;
  dropping the `min(coveredLgd, base)` cap; recomputing LGD on override; swallowing the covers-read failure; skipping
  the scheme version check at confirm; dropping the sign-off schema check. Each is asserted directly by §8, §10, §10,
  §9, §11, §4 and §7 respectively, and those checks read the exact codes and values.
- **The confirm re-read of the facility under the lock** (a review fix). It closes a race that cannot be forced
  deterministically on SQLite. It is code-reviewed only.

## 5. Independent review

I used two reviewer agents that did not write the code, rather than a Workflow run: a backend / correctness lens and a
test-honesty lens. No UI lens was needed, because the only UI change is one catalogue line.

**Backend** (no invariant broken; locks, indexes, parity, SoD, strictness and byte-identity all checked):

| # | Finding | Verdict and action |
|---|---|---|
| 1 | A stale cover's fee line silently vanished: decision read only `coversOfRecord` | CONFIRMED, FIXED. A NOT_STATED line `GUARANTEE_COVER_NOT_OF_RECORD`, plus a mutation proof (d). |
| 2 | The deal-of-record read never re-checks that the scheme is still in force | BY DESIGN (the cover pins its scheme version), recorded as a decision and as Q3 |
| 3 | The charges read makes the strict covers read whenever any PERCENT_OF_COVER schedule is in force | ACCEPTED, conservative: an outage is 502 rather than a guessed "no cover" (Q7) |
| 4 | Confirm checked `facilityMoved` before the lock | FIXED: re-read inside the transaction |
| 5 | Every DMS exception was mapped to "not served" | The DMS read is local and throws only 404, so it was moot. Narrowed to 404 anyway. |
| 6 | A cover line with no amount used the facility's wording | FIXED: `GUARANTEE_COVER_AMOUNT_NOT_STATED` |
| 7 | One person can withdraw a CONFIRMED cover | A decision (the brief's "either role"); Q2 |

**Test honesty:**

| Finding | Action |
|---|---|
| The "another application" mismatch passed on the collateral check | FIXED: a deal-level request, asserting `applicationReference` |
| Vendor non-person refusals were reachable through the role check | FIXED: a declared SERVICE and an AI agent that hold CREDIT_OPS, asserting "person's act" |
| Guarantee confirm / withdraw never reached the person-only gate | FIXED: an AI agent and a SERVICE principal that hold CREDIT_OFFICER |
| No sequential `REPORT_REQUEST_OPEN`; the race asserted the status only | FIXED |
| Next-agency was never tested with rotation in play | FIXED: Agency A at 2 / 2 is ineligible and not proposed |
| Linked vs unlinked findings compared only `fieldKey` | FIXED: full findings without ids |
| Races cannot detect a removed lock on SQLite | Stated in §4 |
| The status-only checks and untested guards it listed | Not all addressed, for time; see the list below |

The untested guards are: withdraw of a SUPERSEDED cover; scheme expiry and a quarantined source at confirm;
`GUARANTEE_SCHEME_INVALID` on a stored record; the facility amount / currency NOT_STATED; `coverOf` under another
facility; `LGD_COVER_INVALID` at rate time; `COVER_AMOUNT_NOT_POSITIVE` / `EAD_NOT_POSITIVE`;
`REPORT_REQUEST_MOVED`; the 404s for an unknown request. Each is a follow-up assertion, and the code is in place.

**Co-edited hunks, with their anchor text:**

- `MasterController.gate()`, directly after `ServicingPolicy.validate(...)`:
  - `com.helix.common.facility.GuaranteeSchemePolicy.validate(masterType, recordKey, payload);   // U4c: GUARANTEE_SCHEME`
  - `com.helix.common.facility.AgencyPanelPolicy.validate(masterType, recordKey, payload);   // U4c: agency empanelment`
- `ProtectedAction`:
  - `REPORT_REQUEST_ASSIGN("report-request-assign", Set.of("CREDIT_OPS", "CAD_OPS"))` after `REPORT_OBSERVATION_CLOSE`;
  - `GUARANTEE_COVER_PROPOSE` / `GUARANTEE_COVER_CONFIRM` after `ISLAMIC_TERM_CONFIRM`.
- `ConfigService`: the LGD_MAP draft block after the CAPITAL_SA draft block, and the sign-off block after the CAPITAL_SA
  sign-off refusals.
- `RiskService`: one block after the `lgdCalibration` block, one expression at `rating.setLgd(...)`.
  `OriginationClient`: `guaranteeCovers` after the last read.
- `ReportIntelligenceService`: `AnalyseRequest` gains a last component `Long requestId`; the link pre-check after the
  kind check; `requestLinks.lockAndRecheck(fLink)` as the `tx.execute` lambda's first statement; `persist` takes the
  link. `ThirdPartyReport`: one field `private Long requestId;`.
- `ChargeSchedulePolicy` (BASES, SCHEDULE_KEYS, BASIS_FIELDS, the own / other loop, the `PERCENT_OF_LIMIT`,
  `PERCENT_OF_COVER` case, the `guaranteeScheme` check); `ChargeEngine.gross` `case "PERCENT_OF_COVER"`;
  `ChargesService` (the covers read, the per-facility filter, `line(..., cover)`, `amountBasis`); `UpstreamClient`
  (records and `guaranteeCovers` after `islamicTerms`).
- `Masters.tsx`, after the `SERVICING_POLICY` entry:
  `{ key: "GUARANTEE_SCHEME", label: "Guarantee schemes", family: "Facilities, Collateral & Covenants" },`
- `run_regression.py`: two entries after `e2e_musharaka_terms`, before `e2e_bahrain_pack`, in the order
  `e2e_guarantee_schemes`, `e2e_vendor_empanelment`. `e2e_bahrain_pack` is unchanged.

## 6. Decisions taken

1. **Withdraw** accepts a person holding either the propose or the confirm action. A CONFIRMED cover can be withdrawn
   by one such person with a reason; it is not maker-checker. (Q2)
2. **Lock key.** The cover lock key is `ref|facilityRef`. A request's lock is its counterparty ref, falling back to
   `application|<ref>` when the counterparty is not stated.
3. **Reasons** (withdraw, cancel, suspension) need at least 5 characters.
4. **Rotation** for a subject counts that subject's non-CANCELLED requests across ALL report kinds. (Q5)
5. **The rows-present proof** was seeded by SQL over a store migrated by the cut's jar, not by the cut's
   `e2e_report_intelligence`. The columns written are the old schema's own, and the harness checks every column of
   every row.
6. **kindBasis.** When the kind comes from the request, the report's `kindBasis` stays `DECLARED`.
7. **Re-analysis.** A re-analysis carrying a link re-checks, under the lock, that the request is RECEIVED with the same
   `report_id`; otherwise it is 409 `REPORT_REQUEST_MOVED`.
8. **The issuer signal** is added only when the parser states an issuer. No issuer means no signal and no claim.
9. **Cover lines.** A cover line's amount and currency are the cover's (`amountBasis: GUARANTEE_COVER_AMOUNT`), and
   ONE_TIME is the only frequency exercised.
10. **A cover no longer of record** (its facility moved) gives a NOT_STATED fee line naming the reason. A removed
    facility gives no line at all, because it has no facility.
11. **The scheme on later reads.** The deal-of-record read does not re-read the scheme: a confirmed cover keeps its
    pinned scheme version even if the scheme is later retired. The LGD effect still needs an LGD pack that names the
    scheme. (Q3)
12. **Origination outage.** Any PERCENT_OF_COVER schedule in force makes the charges read strict on origination: an
    outage is 502 for that deal's charges.
13. **Changed outputs that are not byte-identical:**
    - The `excluded` entries of `GET …/guarantee-covers` gain `facilityId` and `schemeVersion` (new in this lane).
    - Every other output is byte-identical without the new blocks, schedules or `requestId`: shipped LGD_MAPs, agency
      records, U2e charge lines and analyse.
14. **Structure lock.** The lock window is the deal's structure lock: propose, confirm and withdraw are 409
    `STRUCTURE_LOCKED` once the deal is routed.

## 7. What was cut, and what must follow

- **Cut: Tier 3 item 11, the screens.** These are `GuaranteeCoverCard.tsx` in `DealWorkspace.tsx` after the collateral
  section, the RatingCard "Guarantee cover" `KeyValue`, the `ReportRequestsTab.tsx` "Requests" tab in
  `ThirdPartyReports.tsx`, and `api.ts` `guaranteeCovers` / `reportRequests` after `thirdPartyReports`. The API is
  complete without them. A follow-up builds them at the brief's anchors (u4-brief-c item 11), runs
  `ui-contract-lint --strict`, `browser_smoke` and `ui_contract_sweep`, and checks whether the curated
  `config-forms.tsx` agency form drops the `empanelment` key.
- **Follow-up assertions:** see the untested guards in §5, and §10.5 (the PostgreSQL races still missing).
- **Types the seeder writes.** `GuaranteeVendorSeeder` writes `GUARANTEE_SCHEME` only (one record,
  `ILLUSTRATIVE_GUARANTEE`). MasterSeeder's existing ProtectedAction loop writes the three `ACTION_ROLE` keys, which are
  declared in `u4-c.json`. No pack and no agency record is changed.

## 8. Open questions for the owner

| # | Question | Shipped default |
|---|---|---|
| Q1 | Should a guarantee cover ever reach capital (credit-risk mitigation substitution) rather than only LGD? | Never |
| Q2 | Should withdrawing a CONFIRMED cover be maker-checker? | One person with a reason |
| Q3 | Should a cover stop counting once its scheme is retired or past `effectiveTo`? | It keeps its pinned version |
| Q4 | Should a cover be allowed in a currency other than the deal's (with governed FX)? | Not counted (today such a cover can only sit on a non-primary facility: COVER_FACILITY_NOT_IN_EAD; COVER_CURRENCY_DIFFERS is a guard) |
| Q5 | Should rotation count per report kind rather than across kinds? | Across kinds |
| Q6 | Should the RM be allowed to request a report? | The RM is deliberately excluded |
| Q7 | Should the charges read be fail-soft when origination is down and no facility is covered? | Strict 502 |
| Q8 | Is a CHARGE_AGENCY empanelment block to be read by a later charge-filing path? | Validated and inert |
| Q9 | Should an issuer mismatch hold the report rather than add an advisory signal? | Advisory |
| Q10 | Should the rating's EAD be the deal total (main-line facilities in the deal currency, sublimits counted once), so that a cover on any facility counts? That would change rating, capital and pricing for every deal. | EAD is the primary facility's amount (the requested amount); only a cover on a facility inside EAD counts, every other confirmed cover is listed `COVER_FACILITY_NOT_IN_EAD` and moves nothing |

## 9. Proposed text for the files the integrator edits

### CLAUDE.md

One bullet after "Ratings pin their calibration" (the common brief's co-edit table; round 1 anchored it after the charges bullet):

> - **A guarantee scheme's cover sits beside collateral and reaches LGD only through the LGD pack** (U4 lane c,
>   origination `GuaranteeCoverService`, V106.540–542, helix-common `facility/`). `GUARANTEE_SCHEME` (maker-checker,
>   `GuaranteeSchemePolicy` at submit, bulk, approval and on every read; a jurisdiction allowed, the deal's beats a
>   global one) states `coverPct`, an optional cap and eligibility (a closed `DealSelector`); the seed is inactive and
>   illustrative. A cover is a `facility_guarantee_covers` row, never a collateral: proposed by a person holding
>   `guarantee-cover-propose` and confirmed by a different one holding `guarantee-cover-confirm`
>   (`ActorIdentity.same`), the scheme read strictly, the amount min(coverPct × amount, cap) HALF_UP, the evidence a
>   served document of the deal, one PROPOSED per facility (`KeyedLock("guarantee-cover")` and a partial unique
>   index), the structure lock applying. An LGD_MAP moves LGD only when it declares `guarantee_cover`
>   (`GuaranteeCoverLgdSchema`, draft 400, sign-off 409) and only on a fresh `POST /rate`, which then reads the covers
>   strictly (502, no row) and pins `scoreBreakdown.guaranteeCover`. Only a cover on a facility inside EAD counts: EAD is
>   the requested amount, the primary facility's, so every other cover reads `COVER_FACILITY_NOT_IN_EAD` and moves nothing
>   (Q10 asks whether EAD should be the deal total). With no block there is no read and no key.
>   Capital never sees a cover, and an existing rating never moves. A `PERCENT_OF_COVER` charge is `rate` × the cover
>   of record, and a cover no longer of record is a NOT_STATED line (`e2e_guarantee_schemes`).

One bullet after "A third-party report finding is a quote on a page…":

> - **A third-party report is requested only from an agency empanelled today** (U4 lane c, origination
>   `ReportRequestService`). The optional `empanelment` block on `VALUATION_AGENCY` / `CHARGE_AGENCY`
>   (`AgencyPanelPolicy`, in `gate()` and on every read) states a period (inclusive), suspensions, the kinds served and
>   a rotation limit; a record with no block is `AGENCY_EMPANELMENT_NOT_STATED`, never empanelled. A request is a
>   person holding `report-request-assign` and never the counterparty's RM of record, whatever else they hold (`rmId`
>   read live and strictly, 502 on an outage; 403 `forbiddenAutonomy`; a counterparty with no `rmId` is not refused on
>   this ground), dated by the server, refused 409 on every other verdict and
>   on rotation (`KeyedLock("report-request", counterpartyRef)`, a partial unique index on one REQUESTED request per
>   subject and kind). It pins the agency version and the bases, and a later suspension never cancels it. Analyse with
>   `requestId` links the report (MISMATCH / NOT_OPEN before the file is read, the lock first in the transaction);
>   without it analyse is byte-identical; a re-analysis's carried link is checked for kind and collateral before the
>   file is read. A rotation refusal names only the agencies the same request would accept now. The next-agency proposal
>   is deterministic and writes nothing
>   (`e2e_vendor_empanelment`).

### `docs/DEPLOYMENT-HA-DR.md`

§4, the invariant table:

| Invariant | Guard |
|---|---|
| One PROPOSED guarantee cover per facility; confirm / withdraw serialised with propose | `KeyedLock("guarantee-cover", "<ref>\|<facilityRef>")` first in the transaction, plus the partial unique index on `facility_guarantee_covers` (both lines) |
| One REQUESTED report request per (application, subject, kind); rotation; the request ↔ analyse link and cancel | `KeyedLock("report-request", <counterpartyRef>)` first in the transaction, plus the partial unique index on `third_party_report_requests` (both lines) |

§4, the key map:

| Namespace | Key |
|---|---|
| `guarantee-cover` | `<applicationRef>\|<facilityRef>` |
| `report-request` | `<counterpartyRef>`, or `application\|<ref>` when the counterparty is not stated |

Both are raced across two origination instances by `e2e_postgres_profile` §5u (round 2).

### `requireGlobal`

None. `GUARANTEE_SCHEME` may carry a jurisdiction (common brief), and the agency types are unchanged.

### `docs/FEATURE-COVERAGE.md`

| Feature | Where | Suite |
|---|---|---|
| Guarantee schemes and facility guarantee covers (beside collateral; LGD only under an LGD_MAP `guarantee_cover` block, on a fresh rating) | origination `GuaranteeCoverService`, risk `GuaranteeCoverLgd`, helix-common `facility/` | `e2e_guarantee_schemes` |
| Guarantee fee as a `PERCENT_OF_COVER` charge | decision `ChargesService` | `e2e_guarantee_schemes` §13 |
| Vendor empanelment and third-party report requests (period, suspensions, kinds, rotation; the received report linked) | origination `ReportRequestService`, helix-common `AgencyPanelPolicy` | `e2e_vendor_empanelment` |

### Timeout tuple

None. Both suites fit the default 900 s.

## 10. Round 2 — integration review

The integration review (round 2, at `e146d201`) confirmed one product defect (u4c-backend-1) and a set of lower
findings. It refuted u4c-backend-6 and folded u4c-suites-docs-10 into u4c-backend-5. Each finding was fixed on this
branch in its own commit, or in one commit per tight group. `origin/product/base` (`3c0195e4`) was merged first
(`5dcf806`, no conflict), and `d94c71d7` before the final regression (`371b8f1`, no conflict). The migrations V106.540–542 were not renumbered.

### 10.1 Commits

```
5dcf806 Merge origin/product/base (3c0195e4) into U4 lane c
737c4fe u4c-backend-1: a cover counts only when its facility is inside EAD
0ce58fc u4c-backend-2, -3, -4: report request register fixes
16af388 u4c-backend-7: the charges note names the cover basis only on a cover line
bf97b01 guarantee suite cases for the review findings
f07abab vendor suite cases; the RM-of-record outage names counterparty-service
30c9297 u4c-backend-5, suites-docs-11, -13: the two-instance race, the doc, the V106.542 seed
aeccac6 u4c-backend-5: the races run in rounds so a removed lock is caught
480d962 u4c-backend-5: vendor §9 asserts request_id declares no default (mutation B18)
371b8f1 Merge origin/product/base (d94c71d7) into U4 lane c
(the regression report and this handoff are the last commit)
```

### 10.2 Findings, changes and proofs

| Finding | Change | Proof |
|---|---|---|
| **u4c-backend-1** (high), with suites-docs-5: covers on facilities outside EAD moved the deal's LGD | `RiskService.rate` builds the set of facility references inside EAD: the `primary()` entries of `in.facilities()`, which today is the facility whose amount is the requested amount. A null or empty list counts nothing. `GuaranteeCoverLgd.apply` takes that set, and its FIRST per-cover test is `COVER_FACILITY_NOT_IN_EAD` (counted false, moves nothing); `COVER_CURRENCY_DIFFERS` stays as a guard. Docs §1.3 state the rule. Q10 added to §8. The §9 CLAUDE.md text states the rule. | Guarantee §10: the uncovered-primary case (a 5,000,000 second facility with a confirmed S50 cover) rates LGD 0.45, `applied` false with `NO_COVER_COUNTED`, and the row counted false with `COVER_FACILITY_NOT_IN_EAD`. The USD case now expects `COVER_FACILITY_NOT_IN_EAD`. The over-EAD case asserts the side S60 row is not counted. Mutation G1. |
| **u4c-backend-2**: an RM who also holds CREDIT_OPS could assign the agency on their own deal | New `RmOfRecordRead` (origination), shared with `EligibilityService.rmOfRecord`: `GET /api/counterparties/{id}` read live and strictly; 404 stays 404; an outage or empty answer is 502 naming counterparty-service. `ReportRequestService.request` reads it after the `ROTATION_SUBJECT_NOT_STATED` check and before the transaction, and refuses `ActorIdentity.same(who, rmId)` with 403 `forbiddenAutonomy` naming the RM of record and Decision 20, "nothing was recorded". A counterparty with no `rmId` is not refused on this ground. Cancel is unchanged. New named client `origination.report-request.counterparty` (3 s / 10 s); `docs/HTTP-CLIENT-INVENTORY.md` regenerated. Q6 stays open. | Vendor §2: `vendor.rm.ops` (RM + CREDIT_OPS) becomes the RM of record by ASSIGN / accept, then is 403 naming the RM of record with the request rows unchanged; the control request on `main` is 200 and is cancelled. The closing section stops counterparty-service first: 502 naming counterparty-service, rows unchanged. Mutations V1, V2. |
| **u4c-backend-3**: the alternatives a rotation refusal named ignored each agency's own rotation | One static `check(...)` (problems, the verdict for today, the rotation subject stated, the run below `maxConsecutive` on its own subject) is used by `nextAgency` and, inside the transaction on the refusal path, by `request()`, from the same history read. The message reads "accepted for this request today: …", or says none would be. | Vendor §4: the COUNTERPARTY refusal names AGENCY_PLAIN and neither AGENCY_A nor AGENCY_B; the c1 / c2 case names AGENCY_B and not AGENCY_C. Mutation V4. |
| **u4c-backend-4**: a carried re-analysis link was not checked for kind or collateral | `Link` gained `collateralId`. `ReportIntelligenceService.analyse` computes the carried link right after `REPORT_ALREADY_ANALYSED` and before `dms.retrieveInternal`, and `checkCarried` refuses a stated kind or collateral that differs (409 `REPORT_REQUEST_MISMATCH` naming the field). With no kind stated, the link's kind is used. | Vendor §9: a re-analysis stating STOCK_AUDIT, and one naming another collateral, are each 409 naming the field; the request stays RECEIVED with its `reportId`, and the report count is unchanged. Mutation V5. |
| **u4c-backend-5** (with suites-docs-10): no mutation table row per brief mutation; no race on PostgreSQL | `e2e_postgres_profile` §5u: a second origination instance on the same schema. (1) 8 rounds of 10 parallel proposals on one facility across both instances, each winner withdrawn before the next round: one PROPOSED row, one 200, nine 409 `GUARANTEE_COVER_PENDING`, no 5xx, every round. (2) 30 rounds of two parallel requests of DIFFERENT kinds for one collateral, to a global agency rotating per COLLATERAL at `maxConsecutive − 1`: exactly one 200 and one 409 `AGENCY_ROTATION_REQUIRED`, every round. The mutation table is §10.3. | Green on the branch (§10.4). Mutations PG1, PG2. One round was not enough: with the propose lock and the index both removed, a single round of 10 still passed, because the window between the read and the insert is narrow. With rounds, it fails. |
| **u4c-backend-7**: the charges note said "current deal amount" for a cover line | `ChargesService` appends " A PERCENT_OF_COVER charge is on the facility's confirmed guarantee cover amount of record." only when some line's basis is PERCENT_OF_COVER. Every other deal is byte-identical. | Guarantee §13: ch0's note equals the U2e text verbatim; with GUARANTEE_FEE in force the note contains "guarantee cover". Mutations G4, G5. |
| **u4c-suites-docs-1**: §14 was claimed but not built | Guarantee §14 (`base_posture_pair`), before `F.setup()`, without editing `e2e_base_posture.py`: it runs `--live` against the private stack (`HELIX_DATA_DIR`, `HELIX_GATEWAY`), expecting exit 0 and 0 failed; then a temp-tree copy (the script, `_knowledge_harness.py`, `client_content_policy.json`, the README, `in-force.d/` without `u4-c.json`), expecting a non-zero exit naming the three keys. §4's row is corrected. | Mutation G9. |
| **u4c-suites-docs-2**: the zero-read check ran with no schedule in force | §13 approves `LIMIT_FEE_E2E` (PERCENT_OF_LIMIT 0.0025 on TERM_LOAN, BH-CBB) before ch0. With no cover schedule in force there are zero cover reads, the lines are 2,500 / 500 / 750 BHD, hand-computed, on FACILITY_DEAL_AMOUNT and EXEMPT, and the note is the U2e text. The schedule is then retired. With GUARANTEE_FEE in force a failing proxy gives 502 naming origination. | Mutations G2, G3. |
| **u4c-suites-docs-3**: cancel of a RECEIVED request was untested | Vendor §9: after the matching analyse, cancelling `rq` is 409 `REPORT_REQUEST_NOT_OPEN`; it stays RECEIVED with `reportId` unchanged. | Mutation V3. |
| **u4c-suites-docs-4**: the seed was never re-submitted through the gate | Guarantee §1 re-submits the seeded payload (200), rejects it as the checker, and finds the ACTIVE seed byte-identical by id. | Mutation G6. |
| **u4c-suites-docs-6**: the verdict order was tested at one point only | Three ineligible agencies: AGENCY_OFF_NO_BLOCK (409 `AGENCY_NOT_EMPANELLED`), AGENCY_SUSP_VAL_ONLY asked for STOCK_AUDIT (`AGENCY_SUSPENDED`), AGENCY_ENDED_VAL_ONLY asked for STOCK_AUDIT (`AGENCY_NOT_EMPANELLED`). | Mutations V6, V7. |
| **u4c-suites-docs-7**: no test checked WHICH agency is proposed | Vendor §8, as the entry rebuilt it: on `xc`, PLAIN then B gives AGENCY_A; then A gives AGENCY_C; at deal level, on a fresh counterparty, every eligible agency assigned once (PLAIN first) gives AGENCY_PLAIN, and every eligible row has `lastAssignedRequestId`. | Mutation V8. |
| **u4c-suites-docs-8**: §12 had no CAD read | `record_of` opens a CAD case (`POST /decision/api/cad/cases` as `cad.officer`) and keeps `checklistKey`, the item descriptions and the CAD_INITIATED basis; a non-vacuity check that the CAD snapshot was read. | Mutation G7. |
| **u4c-suites-docs-9**: eligibility probes ran only on the primary | Guarantee §2: SBAND on a 300,000 facility and SRCF on a REVOLVING_CREDIT facility, each 200, then withdrawn and the facilities deleted. | Mutation G8. |
| **u4c-suites-docs-11**: the reference doc missed refusal codes | `docs/GUARANTEE-SCHEMES-AND-VENDORS.md` §1.2 (FACILITY_AMOUNT / CURRENCY_NOT_STATED, the confirm re-reads, withdraw `GUARANTEE_COVER_NOT_OPEN`), §1.3 (the EAD rule, `COVER_FACILITY_NOT_IN_EAD`, `NO_COVER_OF_RECORD`, `NO_COVER_COUNTED`, `EAD_NOT_POSITIVE`), §1.4 (the strict 502, the NOT_STATED lines, the conditional note), §2.2 (the RM of record, `application\|<ref>`, the alternatives rule, `AGENCY_NOT_HELD`, `WITHIN_ROTATION`), §2.3 (the carried-link MISMATCH, `REPORT_REQUEST_MOVED`), §3 (the suites, §14, pg §5u). | No suite needed. |
| **u4c-suites-docs-12**: the CLAUDE.md anchors | §9 re-anchored: the guarantee bullet after "Ratings pin their calibration", the report bullet after "A third-party report finding is a quote on a page". Both updated for the EAD rule and the RM-of-record rule. | Text only. |
| **u4c-suites-docs-13**: the V106.542 seed SQL was not committed; the review had no adversarial verifier | The seed is committed: `scripts/fixtures/v106_542_rows_present/seed.sql` (three synthetic `third_party_reports` rows, every column named), with the command in its header. Re-run over a store built from it: §10.4. **Open item for the integrator:** round 1's review used two reviewer agents with no adversarial verifier, against common brief step 6. This merged review, which had a verifier per area, covers it. | §10.4 |
| **Refuted:** u4c-backend-6 (Q3 stays open, Decision 11 stands) and u4c-suites-docs-10 (folded into backend-5) | No change | — |

**Changed wording outside this lane's new code.** `EligibilityService`'s RM-of-record outage message now names
counterparty-service through the shared read (`RmOfRecordRead` prefixes a reason that does not already name it). Its
status codes (404, 502) are unchanged; `e2e_eligibility` was re-run (§10.4).

### 10.3 Mutation table

Each mutation was applied to the working tree, built, run, and reverted with `git checkout --`, followed by a clean
rebuild. "Round" says where it ran. The brief's 21 come first, then this round's.

| # | Mutation | Round | Result: the check that failed |
|---|---|---|---|
| B1 | Read the covers on every rating, block or not | 1 | Caught: guarantee §8 "ZERO /guarantee-covers reads" (1 → 4), §9 "one covers read" |
| B2 | Blend the shipped pack's absent block at `coveredLgd` 0 (`if (true)` around the block, and a scheme the block does not name counted at 0) | 2 | Caught: §8 "same lgd as an identical deal with none" (0.18 vs 0.45), "no guaranteeCover key", "ZERO reads" (1 → 4); §10 SCHEME_NOT_IN_LGD_PACK (123 / 5) |
| B3 | Count a cover in another currency | — | **Not detectable through the API after u4c-backend-1.** Only a cover on a facility inside EAD counts, which today is the primary, and the primary is always in the deal currency. The currency test is now unreachable from the API; it stays as a guard. |
| B4 | Drop the min(coveredLgd, base) cap | 2 | Caught: §10 "capped at it (cappedAtBase true) and LGD = base" (LGD 0.72) |
| B5 | Recompute LGD on override (the override reads the covers) | 2 | Caught: §9 "an override … keeps its lgd (0.45) and reads no cover", and §9 "the fresh rating made one covers read" (0 → 2) |
| B6 | Swallow the covers read failure as "no cover" (risk) | 2 | Caught: §11 "POST /rate is 502 naming origination" (200) and "no rating row was added" |
| B7 | Let the proposer confirm (`if (false && ActorIdentity.same(...))`) | 1 | Caught after the dual-role case was added: §4 "a proposer holding the confirm role too is still refused" (105 / 1) |
| B8 | Drop the `KeyedLock` and the partial unique index | 2 | **Undetectable on SQLite** (pool 1, `KeyedLock` a no-op: the second transaction's scan sees the first one's commit). On PostgreSQL, PG1 below: caught. |
| B9 | Skip the scheme version check at confirm | 2 | Caught: §4 "confirm is 409 GUARANTEE_SCHEME_MOVED" (200) |
| B10 | Drop the sign-off schema check | 2 | Caught: §7 "refused at sign-off (409), nothing activated" (200, the invalid block activated; the suite then stops on LGD_COVER_INVALID) |
| B11 | Treat a legacy `empanelled: true` record with no block as empanelled | 1 | Caught: vendor §2 "AGENCY_EMPANELMENT_NOT_STATED" and 3 more (72 / 4) |
| B12 | Make `to` exclusive | 2 | Caught: vendor §2 "AGENCY_TO_TODAY: the boundary day itself is empanelled (200)" (409 AGENCY_NOT_EMPANELLED) |
| B13 | Accept a body date | 2 | Caught: vendor §2 "a request with a body date is 400" (200), and the request-row count moved |
| B14 | Count CANCELLED requests in the run | 2 | Caught: vendor §4 "a CANCELLED request does not count" (409 AGENCY_ROTATION_REQUIRED) |
| B15 | Lock by application instead of counterparty | 3 | **Undetectable on SQLite** (pool 1). On PostgreSQL, caught by §5u's B15 case (round 3, §11): with `lockKey = "application|" + ref` neither request waits on the held counterparty key, and both are 200 (rotation breached). |
| B16 | (Tier 2) Apply `PERCENT_OF_COVER` to an uncovered facility | 2 | Caught: §13 "the charges read makes exactly one cover read" (500), the covered line and the note (121 / 4) |
| B17 | (Tier 2) Keep the `rate` other-basis refusal | 2 | Caught: §13's in-force PERCENT_OF_LIMIT probe is refused 400 "rate belongs to basis PERCENT_OF_COVER" (the suite stops there) |
| B18 | (Tier 2) Write `request_id DEFAULT 0` | 2 | **Not caught at first:** on a fresh store JPA writes an explicit NULL, and the rows-present harness accepts a declared default as the column's own (it reported "every legacy row carries the declared default 0", 25 / 0). Added vendor §9 "request_id is nullable with NO default" (`480d962`), which now fails (96 / 1). |
| B19 | (Tier 2) Drop the `report-request` lock from the analyse link | 3 | **Undetectable on SQLite** (pool 1). On PostgreSQL, caught by §5u's B19 case (round 3, §11): with the lock removed from `lockAndRecheck` the analyse does not wait on the held key. |
| B20 | (Tier 2) Merge the shared-field refusal into one line | 2 | Caught: `e2e_charges_schedule` §1 "refuses another basis's field present" (only "belongs to basis PERCENT_OF_COVER", no PERCENT_OF_LIMIT line) |
| B21 | Skip the read-time `AgencyPanelPolicy.problems` | 2 | Caught: vendor §2 "AGENCY_RECORD_INVALID" (409 AGENCY_KIND_NOT_SERVED) and "none of the refusals wrote a request row" (0 → 1) |
| R1-d | Decision ignores origination's `excluded` covers | 1 | Caught: §13 "the fee line is NOT_STATED" (110 / 1) |
| G1 | Delete the facility-in-EAD test in `apply()` (u4c-backend-1) | 2 | Caught: four §10 checks (LGD 0.135) |
| G1b | `countedLgd.get(0)` in place of `get(i)` | — | **Not detectable through the API after u4c-backend-1:** at most one cover counts. |
| G2 | Every in-force schedule reads the covers (drop the basis test) | 2 | Caught: §13 "ZERO cover reads" with LIMIT_FEE_E2E in force |
| G3 | Swallow the charges' covers read failure | 2 | Caught: §13 502 naming origination (200) |
| G4 | Append the cover note unconditionally | 2 | Caught: §13 "ch0's note equals the U2e text" |
| G5 | Drop the cover note | 2 | Caught: §13 "the note contains guarantee cover" |
| G6 | `validate()` refuses an inactive coverPct 0.5 scheme (the gate path the seeder bypasses) | 2 | Caught: §1 re-submission of the seed (400) |
| G7 | The CAD resolver adds an item per CONFIRMED cover | 2 | Caught: §12 after confirm and after supersede |
| G8 | Eligibility facts from the application, not the facility | 2 | Caught: both §2 probes 409 |
| G9 | Remove `report-request-assign` from `u4-c.json` | 2 | Caught: §14's shipped run (30 / 1) |
| V1 | Drop the RM-of-record comparison | 2 | Caught: vendor §2 403 (200) |
| V2 | The RM-of-record read fails open | 2 | Caught: vendor last section 502 naming counterparty-service (200) |
| V3 | Cancel allowed on RECEIVED | 2 | Caught: vendor §9 cancel of a RECEIVED request 409 (200) and its cascade |
| V4 | Evaluate-only alternatives | 2 | Caught: both §4 alternatives checks |
| V5 | Drop `checkCarried` | 2 | Caught: both §9 mismatch checks (200) |
| V6 | Swap the first two returns in `evaluate()` | 2 | Caught: AGENCY_OFF_NO_BLOCK reads AGENCY_EMPANELMENT_NOT_STATED |
| V7 | Move the kind check above the suspension loop | 2 | Caught: AGENCY_SUSP_VAL_ONLY reads KIND_NOT_SERVED |
| V8 | `last > bestLast` | 2 | Caught: §8 proposes B, then A, then VAL_ONLY |
| PG1 | Remove the propose lock in `GuaranteeCoverService.propose` and drop `origination.ux_guarantee_cover_open` (psql, on the suite's throwaway cluster) | 2 | Caught by `e2e_postgres_profile` §5u: rounds holding 5, 3 and 5 PROPOSED rows (the first three failing rounds listed). A single round had passed under the same mutation, which is why the race now runs 8 rounds. |
| PG2 | Remove `keyedLock.lock(LOCK, lockKey)` in `ReportRequestService.request` | 2, 3 | Round 2: caught by chance (two 200s in rounds 6, 13 and 14 of 30; once missed at 8 rounds). Round 3: caught deterministically, on the first run, by every request wait check in §5u (§11). |


### 10.4 Verification

| Check | Result |
|---|---|
| Merges | `origin/product/base` `3c0195e4` (`5dcf806`), then `d94c71d7` with U3 lane d (`371b8f1`), per the integrator's later notice that the final regression had not yet started. No conflict either time. |
| Build | `mvn -o -DskipTests -Dmaven.compiler.release=21 clean package` on the merged tree: exit 0. Every mutation run used a clean build. One run that did not (a two-module build, leaving the risk jar and the embedded helix-common mutated) was discarded and repeated. |
| Static guards | `check_migration_parity` OK; `check_http_client_timeouts` OK; `gen_http_client_inventory --check` up to date (after the regeneration for `origination.report-request.counterparty`); `check_masters_catalogue` OK (97 seeded types after the merge); `check_client_content` 0 hits (before every push); `check_pinned_supply_chain` OK; `airgap_check` 23 / 0. |
| `e2e_base_posture --live` | First, on an untouched fresh stack (`HELIX_DATA_DIR` exported, `run-all.sh`): **31 passed, 0 failed**. Also guarantee §14 on every suite run (clean pass; copy without `u4-c.json` fails naming the three keys). |
| Re-runs on that fresh stack | `e2e_charges_schedule` 200 / 0; `e2e_rating_pins` 93 / 0; `e2e_config_rollout` 26 / 0; `e2e_eligibility` 34 / 0 |
| `e2e_guarantee_schemes` | 128 passed, 0 failed (in the regression) |
| `e2e_vendor_empanelment` | 97 passed, 0 failed (in the regression) |
| `e2e_report_intelligence` | 70 passed, 0 failed (in the regression; product/base changed this suite) |
| `e2e_postgres_profile` | Before the merge, on the branch: 146 / 0 (`HELIX_G1_SMOKE=0`). In the regression: **147 passed, 0 failed**, with every §5u check passing (8 cover rounds, 30 rotation rounds). |
| V106.542 rows-present proof | A store migrated by the cut's jar (V106.390), its `third_party_reports` emptied and refilled from the committed `scripts/fixtures/v106_542_rows_present/seed.sql`, then `python3 scripts/e2e_flyway_migration.py --service origination-service --version 106.542 --base <that dir>`: **25 passed, 0 failed**, "declared `bigint` → default=None; on the 3 legacy row(s): NULL=3". |
| Full regression | Fresh `HELIX_DATA_DIR`, `run-all.sh`, source `371b8f1`: **PASS: 263 suites, 21,430 assertions passed, 0 failed, 5,982.0 s** (report `regression-reports/20261225T151051.md`). The reference is `fbbfb684` (product/base `d94c71d7`'s own report): 261 suites, 21,200 passed, 0 failed. The difference is exactly this lane: +2 suites (`e2e_guarantee_schemes`, `e2e_vendor_empanelment`) and +230 assertions = 128 + 97 + the 5 `[U4c]` checks in `e2e_postgres_profile`. |
| Browser suites | Not re-run this round: the only UI change on this branch is round 1's one `Masters.tsx` catalogue line, unchanged since round 1's green browser runs. |


### 10.5 Follow-ups and items for the integrator

- **The two PostgreSQL races B15 and B19** are built in round 3 (§11).
- **Migration order after the U3d merge.** product/base `d94c71d7` brings origination `V106.490`, which sorts BELOW this
  lane's `V106.540`–`542`. A fresh store applies them in order (the regression below), and so does a store at the cut
  (the V106.542 proof above starts at V106.390). A store that has already applied V106.540+ without V106.490 would
  refuse to boot (`out-of-order` is false). No deployment holds this lane's migrations today, so nothing needs to change.
  The integrator should know it before any build of this branch is deployed ahead of U3d.
- **Review deviation (suites-docs-13):** round 1's review used two reviewer agents and no adversarial verifier. This
  merged review, which had a verifier per area, covers it.
- **The aeccac6 commit message** says "3 of 8 cover rounds". The suite listed only the first three failing rounds, so the
  accurate statement is "at least 3", as §10.3 says.

## 11. Round 3

The round-2 verdict at `a0f61013` was READY_WITH_FOLLOWUPS. The round-3 items are on this branch as new commits; product/base
was NOT merged this round. No item touched helix-common or a migration.

### 11.1 Items

| Item | Change | Proof |
|---|---|---|
| **u4c-r2-n1** (low): the rotation race caught a removed lock only by chance | `e2e_postgres_profile` §5u holds `(jhash('report-request'), jhash(<the application's counterpartyRef>))` from psql (the suite's `HeldLock`, as the commodity-trade case does), starts the two requests one per origination instance, checks that neither has returned after 4 s, releases, and requires exactly one 200 and one 409 `AGENCY_ROTATION_REQUIRED`. The 30 rounds became 2 (each deterministic). The module docstring's U4 lane c entry is updated. | Green; under PG2 every wait check fails on the first run (below). |
| **B15** (follow-up): lock by application | A second application of the same counterparty and a global agency `G1_ROT_CP` rotating per COUNTERPARTY (max 2) with one earlier request. With the counterparty key held, one request per application, one per instance: both wait; released, one 200 and one 409 `AGENCY_ROTATION_REQUIRED`. | Green; under the B15 mutation both return at once and both are 200. |
| **B19** (follow-up): the analyse link | One REQUESTED request on a fresh collateral. With its key held, a cancel on one instance and an analyse naming the request on the other: both wait; released, exactly one succeeds, and the request ends CANCELLED with no report linked, or RECEIVED naming the report (`origination.third_party_reports.request_id` read directly). | Green; under the B19 mutation the analyse does not wait. |
| **u4c-r2-n2** (nit) | `run_regression.py`'s `e2e_guarantee_schemes` description: "a cover outside EAD (only the primary counts) / scheme not in the block / above EAD / covered LGD above base", ending "; §14 the base posture clean and removed". Text only. | `py_compile` |
| **u4c-r2-n3** (nit) | §8 Q4's shipped default: "Not counted (today such a cover can only sit on a non-primary facility: COVER_FACILITY_NOT_IN_EAD; COVER_CURRENCY_DIFFERS is a guard)". | — |
| **u4c-r2-n4** (nit) | §4's "Not run, with the reason" block opens with the line pointing to §10.3 and to this section. | — |

The owner questions (Q3, Q6, Q10) are unchanged, and so are those behaviours.

### 11.2 Mutations

Each was applied to `ReportRequestService.java`, built with `mvn -pl origination-service -am package`, run with
`HELIX_G1_SMOKE=0 python3 scripts/e2e_postgres_profile.py` on its own private cluster and stack, and reverted with
`git checkout --`; origination was rebuilt after the last one (exit 0) and the tree is clean.

| # | Mutation | Result |
|---|---|---|
| PG2 | Line 181: `keyedLock.lock(LOCK, lockKey)` removed from `request()` | **Caught on the first run** (150 / 3): the wait checks of COLLATERAL rounds 1 and 2 and of B15 fail (`waited=False`). B19, whose cancel and analyse keep their locks, passes. |
| B15 | Line 174: `String lockKey = "application\|" + ref;` | **Caught** (149 / 4): the three request wait checks fail, and B15's outcome check fails with both requests 200 (rotation breached). |
| B19 | Line 350: `keyedLock.lock(LOCK, link.lockKey())` removed from `lockAndRecheck` | **Caught** (152 / 1): B19's wait check fails (the analyse returned 200 at once, the cancel then 409 REPORT_REQUEST_NOT_OPEN). The outcome check alone passes, since one call still wins. That is why the wait check is the case's proof. |

### 11.3 Verification

| Check | Result |
|---|---|
| `e2e_postgres_profile` (`HELIX_G1_SMOKE=0`), green, before the mutations, on the same sources | **153 passed, 0 failed**: every §5u check passes, the seven new ones included |
| `python3 -m py_compile` on `scripts/e2e_postgres_profile.py` and `scripts/run_regression.py` | OK |
| `check_client_content` | 0 hits, before every push |
| Full regression | Not re-run, as instructed: the integrator runs it at merge. |

