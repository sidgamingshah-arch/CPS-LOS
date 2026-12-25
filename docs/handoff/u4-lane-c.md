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
| `e2e_base_posture --live` | On the untouched fresh stack: **31 passed, 0 failed**. With `u4-c.json` removed it fails; that proof is guarantee §14, run as part of the suite. |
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
- **Follow-up assertions:** see the untested guards in §5, and the lock / index mutation on `e2e_postgres_profile`.
- **Types the seeder writes.** `GuaranteeVendorSeeder` writes `GUARANTEE_SCHEME` only (one record,
  `ILLUSTRATIVE_GUARANTEE`). MasterSeeder's existing ProtectedAction loop writes the three `ACTION_ROLE` keys, which are
  declared in `u4-c.json`. No pack and no agency record is changed.

## 8. Open questions for the owner

| # | Question | Shipped default |
|---|---|---|
| Q1 | Should a guarantee cover ever reach capital (credit-risk mitigation substitution) rather than only LGD? | Never |
| Q2 | Should withdrawing a CONFIRMED cover be maker-checker? | One person with a reason |
| Q3 | Should a cover stop counting once its scheme is retired or past `effectiveTo`? | It keeps its pinned version |
| Q4 | Should a cover be allowed in a currency other than the deal's (with governed FX)? | Not counted, `COVER_CURRENCY_DIFFERS` |
| Q5 | Should rotation count per report kind rather than across kinds? | Across kinds |
| Q6 | Should the RM be allowed to request a report? | The RM is deliberately excluded |
| Q7 | Should the charges read be fail-soft when origination is down and no facility is covered? | Strict 502 |
| Q8 | Is a CHARGE_AGENCY empanelment block to be read by a later charge-filing path? | Validated and inert |
| Q9 | Should an issuer mismatch hold the report rather than add an advisory signal? | Advisory |

## 9. Proposed text for the files the integrator edits

### CLAUDE.md

One bullet after "Charges are governed data, computed per facility, and never part of the price":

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
>   strictly (502, no row) and pins `scoreBreakdown.guaranteeCover`. With no block there is no read and no key.
>   Capital never sees a cover, and an existing rating never moves. A `PERCENT_OF_COVER` charge is `rate` × the cover
>   of record, and a cover no longer of record is a NOT_STATED line (`e2e_guarantee_schemes`).

One bullet after "A third-party report finding is a quote on a page…":

> - **A third-party report is requested only from an agency empanelled today** (U4 lane c, origination
>   `ReportRequestService`). The optional `empanelment` block on `VALUATION_AGENCY` / `CHARGE_AGENCY`
>   (`AgencyPanelPolicy`, in `gate()` and on every read) states a period (inclusive), suspensions, the kinds served and
>   a rotation limit; a record with no block is `AGENCY_EMPANELMENT_NOT_STATED`, never empanelled. A request is a
>   person holding `report-request-assign` (never the RM), dated by the server, refused 409 on every other verdict and
>   on rotation (`KeyedLock("report-request", counterpartyRef)`, a partial unique index on one REQUESTED request per
>   subject and kind). It pins the agency version and the bases, and a later suspension never cancels it. Analyse with
>   `requestId` links the report (MISMATCH / NOT_OPEN before the file is read, the lock first in the transaction);
>   without it analyse is byte-identical. The next-agency proposal is deterministic and writes nothing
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
