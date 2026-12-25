# Guarantee schemes and vendor empanelment (U4 lane c)

This page covers two things:

1. **Guarantee schemes.** A credit guarantee scheme can cover part of a facility, and that cover can lower the
   facility's loss given default (LGD).
2. **Vendor empanelment.** A third-party report (a valuation, stock audit or inspection) is ordered only from an
   agency that is on the bank's panel on the day it is asked for.

Both are governed data. Neither changes a figure of record unless a governed pack says so.

---

## 1. Guarantee schemes

### 1.1 The scheme record: `GUARANTEE_SCHEME`

- Maker-checker master. Validator: helix-common `facility/GuaranteeSchemePolicy`. It runs at submit, bulk and approval
  (`MasterController.gate()`), and again on every read: a stored record that fails it NOW is held, 409
  `GUARANTEE_SCHEME_INVALID`.
- Key: the scheme code, `[A-Z][A-Z0-9_]{2,39}`. A record may name a jurisdiction. The deal jurisdiction's record beats a
  global one. A record held only for another jurisdiction is 409 `GUARANTEE_SCHEME_OUT_OF_SCOPE`.

The payload is closed:

| Key | Meaning |
|---|---|
| `label`, `guarantor` | Plain text, required. |
| `coverPct` | Required. Above 0 and at most 1, at most 4 decimals (0.75 is 75%). |
| `cap` | Optional `{amount > 0, currency}`. The currency is ISO 4217. The amount has no more decimals than the currency's minor units. |
| `feeChargeCode` | Optional, informational. It names the `CHARGE_SCHEDULE` code; the fee is the schedule's, never the scheme's. |
| `eligibility` | Optional. A closed `DealSelector` with segments, facility types, schemes, sectors and an amount band. A band names its `amountCurrency`. `jurisdictions` and the org keys are refused: the jurisdiction is the record's own scope. |
| `effectiveFrom`, `effectiveTo` | Optional dates, from ≤ to. |
| `active` | Required boolean. |
| `illustrative` | Optional boolean. |

- **Seed.** One record ships: `ILLUSTRATIVE_GUARANTEE`. It is global, invented, `active: false` and
  `illustrative: true` (`GuaranteeVendorSeeder`). No jurisdiction's real scheme ships on base.

### 1.2 A cover on a facility, beside collateral

A cover is a row of origination's `facility_guarantee_covers` table (V106.540), never a `collaterals` row. So capital,
the UNSECURED exposure norm, LTV, the CBS feed and the CAD security key do not see it.

**Propose:** `POST /origination/api/applications/{ref}/facilities/{id}/guarantee-covers`

- Body: `{schemeCode, sourceDocumentId, note?}`. Any other key is 400.
- Who: a named person holding `guarantee-cover-propose` (RM, CREDIT_OPS).
  - No X-Actor is 400.
  - A non-person principal or a missing role is 403.
- The scheme is read STRICTLY: config down is 502 and nothing is written.
  - An unknown scheme is 404.
  - A scheme not in force (`active: false` or outside its dates) is 409 `GUARANTEE_SCHEME_NOT_IN_FORCE`.
- Eligibility runs through `DealSelector.mismatch` on the facility (type, amount, currency). A miss is 409
  `GUARANTEE_SCHEME_NOT_ELIGIBLE: <the selector's reason>`.
- A cap in another currency is 409 `GUARANTEE_SCHEME_CURRENCY_MISMATCH`. Nothing is converted.
- Cover amount = min(`coverPct` × facility amount, cap), HALF_UP to the facility currency's minor units. The cap basis
  is stated as NO_CAP, CAPPED or UNCAPPED. A facility with no amount above 0 is 409 `FACILITY_AMOUNT_NOT_STATED`; one
  with no currency is 409 `FACILITY_CURRENCY_NOT_STATED`.
- The evidence is a served document of THIS application. Another deal's document, a quarantined one or a missing one
  is 409 `GUARANTEE_COVER_SOURCE_NOT_SERVED`.
- The structure lock's own rule applies (409 `STRUCTURE_LOCKED` once routed). It is checked before the transaction, as
  `IslamicTermService` does.
- Each facility has at most one PROPOSED cover: a second is 409 `GUARANTEE_COVER_PENDING`. The guards are
  `KeyedLock("guarantee-cover", ref|facilityRef)` as the first statement and the partial unique index
  `ux_guarantee_cover_open`.

**Confirm:** `…/guarantee-covers/{id}/confirm`

- Who: a named person holding `guarantee-cover-confirm` (CREDIT_OFFICER, CREDIT_HEAD), never the proposer
  (`ActorIdentity.same`, 403).
- The scheme is re-read strictly (config down is 502), and the source document is checked again.
- Refusals:
  - The scheme's version or jurisdiction moved: 409 `GUARANTEE_SCHEME_MOVED`.
  - The scheme is no longer in force: 409 `GUARANTEE_SCHEME_NOT_IN_FORCE`.
  - The source document is no longer served: 409 `GUARANTEE_COVER_SOURCE_NOT_SERVED`.
  - The facility amount or currency moved, or the facility left the deal: 409 `GUARANTEE_COVER_STALE`. This is checked
    before the transaction and again on the facility re-read under the lock.
  - The cover is not PROPOSED: 409 `GUARANTEE_COVER_NOT_PROPOSED`.
- The earlier CONFIRMED cover becomes SUPERSEDED and keeps its values.

**Withdraw:** `…/{id}/withdraw {reason ≥ 5 characters}`

- Who: either role.
- Under the same lock, and the structure lock applies.
- Only a PROPOSED or CONFIRMED cover is withdrawn: any other is 409 `GUARANTEE_COVER_NOT_OPEN`.

**Reads:**

- `GET …/facilities/{id}/guarantee-covers` gives the facility's cover of record and its history.
- `GET /origination/api/applications/{ref}/guarantee-covers` is the deal-of-record read that risk and decision use:
  - the latest CONFIRMED cover per facility still on the deal;
  - covers whose facility was removed or moved, listed under `excluded` (`FACILITY_REMOVED` / `FACILITY_MOVED`);
  - no LGD or fee figure.

### 1.3 LGD: only through the LGD pack, only on a fresh rating

An `LGD_MAP` pack may declare an optional `guarantee_cover` block. Its schema is helix-common `GuaranteeCoverLgdSchema`:
draft 400, sign-off 409, and the rating engine 409 `LGD_COVER_INVALID`.

```json
"guarantee_cover": {
  "method": "COVERED_SHARE_SUBSTITUTION",
  "maxCoverShare": 0.9,
  "schemes": {"S60": {"coveredLgd": 0.10}}
}
```

- **No block** (every shipped pack): risk reads nothing, writes no key, and the LGD is byte-identical.
- **With a block**, a fresh `POST /risk/api/risk/{ref}/rate` reads the deal's covers STRICTLY. An outage is 502, and no
  rating row is written.
- EAD is the deal's requested amount, which is the primary facility's amount. **Only a cover on a facility inside EAD
  counts**, so today only a cover on the primary facility counts, and the blend has at most one counted cover. A cover on
  any other facility is listed with `COVER_FACILITY_NOT_IN_EAD` and moves nothing. Whether EAD should be the deal total
  (so that a cover on any facility counts) is an open owner question.
- The rating then computes, with base = the pack's LGD for the deal, and only covers inside EAD, in the deal currency,
  whose scheme the block names:

  ```
  coveredLgd_i = min(coveredLgd, base)
  s            = min(maxCoverShare, Σaᵢ / EAD)      (covers scaled down when Σaᵢ > s·EAD)
  LGD          = (1 − s) · base + Σ (aᵢ / EAD) · coveredLgd_i      HALF_UP to 4 decimals
  ```

  Example: base 0.45 and a 60% cover at 0.10 give 0.4 × 0.45 + 0.6 × 0.10 = **0.24**.
- Covers that are not counted are listed with a reason: `COVER_FACILITY_NOT_IN_EAD`, `COVER_CURRENCY_DIFFERS` (a guard:
  the primary is always in the deal currency), `SCHEME_NOT_IN_LGD_PACK` or `COVER_AMOUNT_NOT_POSITIVE`.
- When nothing moves the LGD, the pin states `applied: false` with its reason: `NO_COVER_OF_RECORD` (no cover),
  `NO_COVER_COUNTED` (covers, none counted) or `EAD_NOT_POSITIVE`.
- The pin is `scoreBreakdown.guaranteeCover`. It holds the pack code and version, the method, the base, the EAD, the
  share, and each cover with its id, scheme version, amount, whether it was counted and whether it was capped at base.
  At most 50 covers are listed.
- An existing rating never moves. An override or modifier keeps the stored LGD. Capital does not see the cover.

### 1.4 The fee: a `PERCENT_OF_COVER` charge

A `CHARGE_SCHEDULE` with basis `PERCENT_OF_COVER` states `rate` and `guaranteeScheme`. The `guaranteeScheme` field is
required with that basis and refused with any other.

- `rate` is shared by the two percent bases. A FLAT schedule stating `rate` is refused with one line per owning basis.
- Decision-service reads the covers (strictly, once) only while such a schedule is in force. While one is, an outage of
  that read is 502 naming origination, never a charges view without the fee line. With none in force there is no read.
- A line is made only for a facility whose cover of record is under that scheme. Its amount is `rate` × the cover amount,
  in the cover's currency, with `amountBasis: GUARANTEE_COVER_AMOUNT`.
- The line fingerprint carries `|cover:<id>@<schemeVersion>`, so a waiver reads STALE once the cover moves.
- A confirmed cover that is no longer of record (its facility removed or moved) gives a NOT_STATED fee line with reason
  `GUARANTEE_COVER_NOT_OF_RECORD`, and a cover stating no amount above 0 gives `GUARANTEE_COVER_AMOUNT_NOT_STATED`. The
  fee is never silently dropped.
- The charges note adds "A PERCENT_OF_COVER charge is on the facility's confirmed guarantee cover amount of record."
  only when a line is on that basis; every other deal's note is unchanged.
- Frequency stays ONE_TIME.

## 2. Vendor empanelment and report requests

### 2.1 The `empanelment` block on `VALUATION_AGENCY` / `CHARGE_AGENCY`

One nested block is checked by helix-common `AgencyPanelPolicy`. The records' other keys stay as they are, and the
shipped payloads pass byte for byte.

```json
"empanelment": {
  "from": "2027-01-01", "to": "2027-12-31",
  "suspensions": [{"from": "2027-03-01", "to": "2027-03-31", "reason": "licence under review"}],
  "reportKinds": ["VALUATION", "STOCK_AUDIT", "INSPECTION"],
  "rotation": {"subject": "COLLATERAL", "maxConsecutive": 2}
}
```

- `from` is required. `to` must be on or after it.
- Suspensions must fall inside the period, must not overlap, and each needs a reason of at least 5 characters.
- `reportKinds` is required on VALUATION_AGENCY and refused on CHARGE_AGENCY. On CHARGE_AGENCY the block is validated
  and read by nothing in U4.
- `rotation` has a `subject` (COLLATERAL or COUNTERPARTY) and `maxConsecutive` from 1 to 10.

The verdict for a day is checked in this order. The period is inclusive at both ends.

| Verdict | When |
|---|---|
| `AGENCY_NOT_EMPANELLED` | The legacy `empanelled: false`, or the day is outside the period. |
| `AGENCY_EMPANELMENT_NOT_STATED` | There is no block, even with `empanelled: true`. |
| `AGENCY_SUSPENDED` | The day is inside a suspension. |
| `AGENCY_KIND_NOT_SERVED` | The agency does not serve the report kind. |
| `EMPANELLED` | None of the above. |

### 2.2 Report requests: `POST /origination/api/applications/{ref}/report-requests`

- Body: `{reportKind, agencyKey, collateralId?, note?}`. Any key containing "date" is 400: the request date is the
  server's.
- Who: a named person holding `report-request-assign` (CREDIT_OPS, CAD_OPS). The RM is deliberately absent.
- **The RM of record never assigns**, whatever other role they hold: the counterparty's `rmId` is read live and
  strictly from counterparty-service, and a requester who is that RM (`ActorIdentity.same`) is 403. An outage is 502
  naming counterparty-service, and nothing is written. A counterparty with no RM of record is not refused on this
  ground.
- Kinds:
  - OTHER_LENDER_SANCTION is 400.
  - LEGAL_TITLE and LIE are 409 `REPORT_KIND_HAS_NO_PANEL`.
- Agency checks:
  - The VALUATION_AGENCY list is read strictly: an outage is 502.
  - An unknown agency is 404. An agency held only for another jurisdiction is 409 `AGENCY_OUT_OF_SCOPE`.
  - A stored block that fails its schema now is 409 `AGENCY_RECORD_INVALID`.
  - Any verdict other than EMPANELLED on today's date is 409 with that verdict's code.
  - A COLLATERAL rotation rule with no `collateralId` is 409 `ROTATION_SUBJECT_NOT_STATED`.
- Under `KeyedLock("report-request", counterpartyRef)` (`application|<ref>` for an application with no counterparty
  reference):
  - Only one REQUESTED request per (application, subject, kind): a second is 409 `REPORT_REQUEST_OPEN`, backstopped by
    the partial unique index.
  - Rotation is the unbroken run of this agency over the subject's non-CANCELLED requests, newest first. Once it
    reaches `maxConsecutive`, the request is 409 `AGENCY_ROTATION_REQUIRED`, naming the run, the maximum and the agencies
    this same request would accept today: each one empanelled for the kind, its own rotation subject stated, and its
    own run on its own subject below its maximum (the proposal's rule).
- The row pins the agency key, version and name, the panel basis and the rotation basis (`NOT_STATED_ON_RECORD` when the
  record states no rule).
- A later suspension never cancels a request: the read shows `agencyAtRequest: EMPANELLED` beside `agencyNow` (a
  verdict code, or `AGENCY_NOT_HELD` when the record is gone).
- **Cancel:** `POST /origination/api/report-requests/{id}/cancel {reason}`, under the same lock. Only a REQUESTED request
  is cancelled; a RECEIVED or CANCELLED one is 409 `REPORT_REQUEST_NOT_OPEN`.
- **Next agency:** `GET …/report-requests/next-agency?reportKind=&collateralId=` is a DETERMINISTIC, read-only
  proposal. It picks the eligible agency least recently assigned for the subject, with ties broken by key. Each row
  states its panel verdict, its rotation (`WITHIN_ROTATION`, `AGENCY_ROTATION_REQUIRED`, `ROTATION_SUBJECT_NOT_STATED` or
  `NOT_STATED_ON_RECORD`) and `lastAssignedRequestId`.

### 2.3 A received report links to its request

`POST …/third-party-reports` accepts `requestId` (origination V106.542 adds `third_party_reports.request_id`, nullable).

- **Checks before the file is read:**
  - The request must be on this application, of this kind and for this collateral, else 409 `REPORT_REQUEST_MISMATCH`
    naming the field.
  - It must be REQUESTED, else 409 `REPORT_REQUEST_NOT_OPEN`.
  - `requestId` with `reanalyse` is 400.
  - With no `reportKind`, the request's kind is used.
- **Inside the transaction:** the first statement is the request lock, then the request is re-read. The report stores
  `request_id`, and the request becomes RECEIVED with its `report_id`.
- **A re-analysis** of a linked report carries the link to the new report. The carried link is checked like a named
  one, before the file is read: a stated kind other than the request's, or another collateral, is 409
  `REPORT_REQUEST_MISMATCH` naming the field. With no kind stated, the request's kind is used. Inside the transaction a
  request that no longer names the superseded report is 409 `REPORT_REQUEST_MOVED`.
- **An issuer** that does not contain the assigned agency's name adds an advisory signal.
- **Without `requestId`**, analyse is byte-identical.

## 3. Suites

- `e2e_guarantee_schemes`: §1–§14 on a private stack. Risk and decision read origination through a counting proxy.
  §14 runs `e2e_base_posture --live` on the untouched store, and a copy of it without `u4-c.json`.
- `e2e_vendor_empanelment`: §1–§9 and §11 on a private stack.
- `e2e_postgres_profile` §5u: the two lock invariants raced across two origination instances on PostgreSQL.
- The V106.542 rows-present proof: `scripts/e2e_flyway_migration.py --service origination-service --version 106.542`
  over a store migrated by the cut's jar.
