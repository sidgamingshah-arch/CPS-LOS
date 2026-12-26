# Helix — Integration & Ingestion Contracts

This describes the canonical data structures Helix expects from external source
systems (PRD §8) and the connector pattern that ingests them. Every connector is
**idempotent**, stamps **provenance** on each figure, and **surfaces failures** as
warnings rather than dropping them.

## The connector pattern (`com.helix.common.ingest`)

```
Envelope<RAW>            inbound wrapper: { source, vendor, idempotencyKey, payloadVersion, payload }
   │
   ▼
Connector<RAW, CANON>    validate(raw) -> warnings ;  map(raw, provenance) -> canonical object
   │
   ▼
IngestionGuard           idempotency: (source, idempotencyKey) seen before? -> replay is a no-op
   │
   ▼
domain persistence       canonical object -> service entities, audited
   │
   ▼
Ingestion.Result         { accepted, duplicate, source, idempotencyKey, canonicalRef, message, warnings }
```

- **Provenance** `{ sourceSystem, vendor, sourceReference, payloadVersion, retrievedAt }` is attached
  to every canonical record, feeding the figure→source→version trace (PRD §7/§13).
- **Idempotency** is enforced by a shared `ingestion_records` table (unique on
  `source + idempotencyKey`); a replayed payload returns `duplicate=true` and is not re-applied.
- **Failure surfacing**: validation issues and reconciliation mismatches come back in
  `warnings`; they are never silently dropped.

## Canonical schemas (`com.helix.common.ingest.Canonical`)

| Source system | Canonical type | Key fields |
|---|---|---|
| `CREDIT_BUREAU` | `BureauReport` | creditScore, scoreModel, inquiriesLast6m, delinquenciesLast24m, openTradelines, totalOutstanding |
| `CORPORATE_REGISTRY` | `RegistryRecord` | legalName, registrationNo, legalForm, incorporationDate, status, directors[], ownership[] (edges) |
| `GST_TAX` | `GstRecord` | gstin, annualTurnover, filingStatus, lastReturnPeriod |
| `SANCTIONS_SCREENING` | `ScreeningResult` | hits[] { listSource, matchedName, matchScore, severity, matchedAttributes } |
| `CORE_BANKING` | `CoreBankingPosition` | facilityRef, limit, drawn, undrawn, daysPastDue, conductScore, status |
| `MARKET_DATA` | `MarketDataPoint` | instrument, asOf, value, unit |
| `CORE_BANKING` | `AccountConduct` (D2) | counterpartyRef, accountRef, facilityRef, currency, periodStart / periodEnd / periodLabel, metrics[] { code (a governed `ACCOUNT_CONDUCT_METRIC`), value \| codeValue, unit } |
| `CORE_BANKING` | `CbsAcknowledgement` (Theme Q, `helix.cbs.ack/1`) | endpointCode, deliveryId, idempotencyKey (the delivered batch's key, echoed), status (ACK / NACK), cbsReference, recordsAccepted, recordsRejected, errors[] — see §2f |
| `INTERNAL_RATING_SYSTEM` | `ExternalGrade` (D1) | systemCode, applicationReference, requestId, externalRef, systemGrade (verbatim), mappedGrade (authored equivalence, null = UNMAPPED), pd / lgd (when the system publishes them), rationale, approvalStatus / approvedBy (the system's own), ratedAt, modelVersion |
| hub domains (D3) | `ExternalData.Landing` | domain, status (FOUND / NO_RECORD), providerReference, asOf, data (the domain's canonical fields, values verbatim, money with its currency), summary, warnings — plus `HubProvenance` {provider, licence, fetchedAt, evidenceSha256, evidence document, callUid}. Sources `ACCOUNT_AGGREGATOR` and `LITIGATION_REGISTRY` are new; see §2d |
| `AUTOSCORING` | `PdCalibration` | modelCode, revisionId, revision, revisionHash, calibrationHash, status (published), superseded / supersededBy / latestCalibrationHash, publishesPd, grades[] { grade, pd, minScore }, entityTypes, createdBy, publishedBy |

Each carries a `Provenance`. These are the **expected data structures** source data is
mapped onto; raw vendor payloads are mapped to them by a `Connector`.

## Wired reference adapters

### 1. Sanctions/screening vendor → counterparty (`counterparty-service`)

`POST /counterparty/api/counterparties/{id}/ingest/screening`

```jsonc
{
  "source": "SANCTIONS_SCREENING",
  "vendor": "WorldCheck",
  "idempotencyKey": "WC-42-001",
  "payloadVersion": "2024-06",
  "payload": {
    "entityName": "Meridian Steel Pvt Ltd",
    "matches": [
      { "list": "OFAC", "name": "Meridian Steel Pvt Ltd", "score": 0.71, "risk": "HIGH", "fields": ["name", "country:IN"] },
      { "list": "PEP",  "name": "Meridian Steel Pvt Ltd", "score": 0.55, "risk": "MEDIUM", "fields": ["name"] }
    ]
  }
}
```

`ScreeningConnector` maps vendor risk → canonical severity (`CRITICAL→SEVERE`, …) and produces
`ScreeningHit` rows (disposition `OPEN`, provenance-stamped). Replaying the same `idempotencyKey`
returns `duplicate=true` and creates no new hits. This is the real ingestion path the simulated
`/screening/run` stands in for.

### 2. Core-banking conduct/booking → exposure (`portfolio-service`)

`POST /portfolio/api/portfolio/exposures/{reference}/ingest/core-banking`

```jsonc
{
  "source": "CORE_BANKING",
  "vendor": "Finacle",
  "idempotencyKey": "FIN-HLX-2026-XXXX-2026Q2",
  "payloadVersion": "v1",
  "payload": {
    "facilityRef": "FAC-…", "sanctionedLimit": 800000000, "outstanding": 800000000,
    "currency": "INR", "overdueDays": 0, "conductRating": 0.9, "accountStatus": "ACTIVE"
  }
}
```

`CoreBankingConnector` maps to `CoreBankingPosition` and the service updates the exposure's
`daysPastDue`/`status`, performing **round-trip reconciliation** against the booked EAD — a
drawn-vs-EAD divergence is surfaced as a warning. Idempotent on the key.

### 2b. Core-banking ACCOUNT CONDUCT → obligor conduct (`portfolio-service`, roadmap D2)

The same core-banking adapter, extended from the facility position to the account's conduct. One delivery is one
account of one obligor for one period, its metrics keyed by a governed **`ACCOUNT_CONDUCT_METRIC`** code (Master Data;
label, unit `PERCENT · DAYS · COUNT · AMOUNT · CODE`, period basis, aggregation; a CODE metric lists its allowed values).
Fifteen are seeded: `UTILISATION_AVG`, `UTILISATION_PEAK`, `OVERDRAWAL_DAYS`, `OVERDRAWAL_MAX`, `CHEQUE_RETURNS_COUNT`,
`CHEQUE_RETURNS_VALUE`, `ECS_RETURNS_COUNT`, `ECS_RETURNS_VALUE`, `LC_DEVOLVEMENT_COUNT`, `LC_DEVOLVEMENT_VALUE`,
`BG_INVOCATION_COUNT`, `BG_INVOCATION_VALUE`, `SMA_STATUS` (STANDARD · SMA-0 · SMA-1 · SMA-2 · NPA),
`INTEREST_SERVICING_DELAY_DAYS`, `CREDIT_SUMMATIONS` (turnover routed through the account).

`POST /portfolio/api/portfolio/conduct/ingest/core-banking` (X-Actor required: the delivering system's principal)

```jsonc
{
  "source": "CORE_BANKING", "vendor": "Finacle", "idempotencyKey": "FIN-CONDUCT-CP-0001-CA01-2026-10",
  "payloadVersion": "1.0",
  "payload": {
    "counterpartyRef": "CP-…", "accountRef": "CA-01", "facilityRef": "FAC-…", "currency": "INR",
    "periodStart": "2026-10-01", "periodEnd": "2026-10-31", "periodLabel": "Oct 2026",
    "metrics": { "UTILISATION_AVG": 97.0, "UTILISATION_PEAK": 104.5, "OVERDRAWAL_DAYS": 12,
                 "CHEQUE_RETURNS_COUNT": 6, "SMA_STATUS": "SMA-1", "CREDIT_SUMMATIONS": 96000000 }
  }
}
```

- `AccountConductConnector` validates against the ACTIVE definitions, read **strictly** (config-service unreachable is a
  502 and nothing is stored): a code with no definition is **400 `CONDUCT_METRIC_UNGOVERNED`** and nothing in the delivery
  is stored; a value that cannot be read in its unit (non-numeric, negative, a fractional count, a CODE value off its list)
  is 400. Warnings are surfaced, never swallowed: utilisation above 100 %, a period that does not fit the metric's basis,
  an AMOUNT with no account currency.
- Idempotent on `(CORE_BANKING, "ACCOUNT_CONDUCT/" + idempotencyKey)` — namespaced, so a conduct delivery and a position
  delivery from the same core-banking system never claim each other's key.
- A later delivery for the same account, period and metric **restates** the earlier value: both rows are kept, the earlier
  one `RESTATED` with the key that restated it.
- Nothing here touches the exposure, the rating or the pricing of record (`e2e_account_conduct` asserts it byte-identical).

Reads and consumers:

| Read / consumer | What it does |
|---|---|
| `GET /portfolio/api/portfolio/conduct/obligors/{counterpartyRef}` | every account and period's CURRENT values verbatim with the governed unit (currency on AMOUNT only); `latest` = each account's latest period; `stated:false` with the reason when nothing was delivered — never 0 |
| `GET /portfolio/api/portfolio/conduct/metrics` | the governed definitions |
| EWS agent (`POST /portfolio/api/portfolio/exposures/{ref}/ews/scan`) | every `EWS_TRIGGER` record naming a `conductMetric` is evaluated on each account's latest period (`thresholds {amber: ">=7", red: ">=30"}` with the operator read, or `codes {amber: [...], red: [...]}` for a CODE metric); the worst account per trigger raises one `CONDUCT_<metric>` signal (red HIGH, amber MEDIUM), source `CORE_BANKING`, its rationale quoting the value, account, period and delivery key. Seeded: `CONDUCT_OVERDRAWAL`, `CONDUCT_CHEQUE_RETURNS`, `CONDUCT_LC_DEVOLVEMENT`, `CONDUCT_SMA`. Flags only |
| Credit memo (decision-service figures package) | `cps.account_conduct` replaces the AI CAM template's account-conduct section: each account's latest values quoted verbatim (cell = live read at endpoint + pointer), or "not stated" with the read's own reason |
| Customer-360 | the Account conduct card |

### 2c. The bank's own INTERNAL RATING SYSTEM → rating of record (`risk-service`, roadmap D1)

A generic adapter contract for a bank's own rating system of record (an "ICON"-style corporate rating system). No real
bank system is reachable from this repository; `scripts/internal_rating_stub.py` is a **contract stub** (127.0.0.1, an
OS-assigned port) that `e2e_external_rating_adapter` drives.

**Governed configuration (Master Data, maker-checker):**

| Master | Key | Holds |
|---|---|---|
| `RATING_SYSTEM_OF_RECORD` | jurisdiction (`IN-RBI`, `AE-CBUAE`) | `mode`: `INTERNAL_OF_RECORD` (shipped) or `EXTERNAL_OF_RECORD`; `systemCode`. The **mode switch** — never a code branch. EXTERNAL needs a defined system with an authored equivalence (validated) |
| `INTERNAL_RATING_SYSTEM` | system code (`BANK_IRS` seeded) | `endpoint` (blank = not connected), `requestPath`, `payloadVersion`, `timeoutMs`, `scale`, `gradeEquivalence` (system grade → master ladder; off-ladder refused), `publishesPd`, `overrideReasons`, `fallbackReasons`. The seeded scale `IRS1..IRS10` is **illustrative** |
| `INTERNAL_RATING_FIELD_MAP` | system code | `fields[] {target, source, label, mandatory, requireTrue?}` — source paths into CPS's own records: `counterparty.*` (counterparty master), `application.*` (origination credit inputs, incl. `latestFinancials`, `ratios`, `spreadConfirmed`), `envelope.*` (facilities, collaterals, `totalCollateralCover`) |

The endpoint's host must also be on the deployment's egress allow-list `helix.risk.internal-rating.allowed-hosts`
(default `localhost,127.0.0.1`): the governed master names the endpoint, the deployment names the hosts — two keys.

**Outbound — the rating request** (`POST /risk/api/risk/{ref}/external-rating/request`, X-Actor required, a person
holding `external-rating-request`: RM / ANALYST / CREDIT_OFFICER). Refused **409 `RATING_REQUEST_INCOMPLETE`** (naming
the missing labels; nothing logged) until every mandatory field resolves in CPS's records
(`GET /risk/api/risk/{ref}/external-rating/readiness` lists each field, source, presence and value); 409
`RATING_SYSTEM_NOT_CONNECTED` / `RATING_SYSTEM_ENDPOINT_NOT_ALLOWED` otherwise. CPS POSTs to `{endpoint}{requestPath}`:

```jsonc
// POST {endpoint}/ratings/requests          Content-Type: application/json   X-Request-Id: IRQ-<uuid>
{
  "contract": "helix.internal-rating.request/1",
  "requestId": "IRQ-…", "systemCode": "BANK_IRS", "payloadVersion": "1.0", "sentAt": "2026-12-03T10:00:00Z",
  "applicationReference": "HLX-…", "counterpartyRef": "CP-…", "jurisdiction": "IN-RBI", "fieldMapVersion": 1,
  "inboundIngestPath": "/risk/api/risk/external-rating/ingest",
  "data": {                                  // nested by each field's `target`; an absent optional field is omitted
    "obligor":    { "cpsReference": "CP-…", "legalName": "…", "registrationNo": "…", "sector": "…", "segment": "…" },
    "deal":       { "applicationReference": "HLX-…", "requestedAmount": 60000000, "currency": "INR", "tenorMonths": 48,
                    "facilities": [ /* the envelope's facilities, verbatim */ ] },
    "financials": { "spreadConfirmed": true, "revenue": 4.0e9, "ebitda": 9.5e8, "totalDebt": 1.3e9 },
    "ratios":     { "netLeverage": 0.73, "dscr": 3.1 },
    "collateral": { "totalCover": 60000000, "items": [ /* … */ ] }
  }
}
```

**The system's answer** (synchronous 200 body, or the inbound push below):

```jsonc
{ "requestId": "IRQ-…", "status": "RATED",               // RATED · PENDING (ACCEPTED) · INSUFFICIENT_DATA · REJECTED
  "externalRef": "IRS-000123", "idempotencyKey": "BANK_IRS:IRS-000123",   // default systemCode:externalRef
  "grade": "IRS6", "pd": 0.035, "lgd": null, "rationale": "…",
  "approvalStatus": "APPROVED", "approvedBy": "irs.approver", "ratedAt": "2026-12-03T10:00:04Z",
  "modelVersion": "IRS-CORP-2.1",
  "missingFields": [ "…" ], "message": "…" }            // INSUFFICIENT_DATA / REJECTED only
```

A 5xx or no answer within `timeoutMs` is **502 `RATING_SYSTEM_UNAVAILABLE`**, recorded `SYSTEM_UNAVAILABLE`. Every
request row keeps who sent it, when, the exact payload and its **sha256 over the bytes sent**, the response with its
sha256 and HTTP status (`GET /risk/api/risk/{ref}/external-rating/requests`).

**Inbound — the grade** (`POST /risk/api/risk/external-rating/ingest`, X-Actor = the system's principal): an
`Envelope<RawExternalGrade>` with `source: INTERNAL_RATING_SYSTEM`; a PENDING request's later answer names its
`requestId` (an id CPS never sent is 409 `UNKNOWN_RATING_REQUEST`). Both paths run one connector
(`ExternalRatingConnector`) and `IngestionGuard` on `(INTERNAL_RATING_SYSTEM, idempotencyKey)`: a replay is a duplicate.
The grade is kept **verbatim**; its master-ladder grade comes only from `gradeEquivalence` — an unmapped grade is stored
`UNMAPPED` with a warning and is **never a rating of record**. PD: the system's own when `publishesPd`, else the PD of the
`RATING_PD_MAP` active at ingestion; that pack's whole grade-to-PD map is **pinned on the row**. LGD / EAD: the system's
LGD if supplied, else Helix's grade-independent LGD_MAP figure for the deal (pinned) and the requested amount.

**Mode semantics.** The jurisdiction's mode decides the lane of record at READ time (`RatingOfRecordService`):

- `INTERNAL_OF_RECORD` (shipped): Helix's own rating row is of record, exactly as before; the system's grade is a
  reference view. Ingesting or requesting moves nothing.
- `EXTERNAL_OF_RECORD`: `GET /risk/api/risk/{ref}`'s `rating` is the system's CURRENT mapped grade (flag `EXTERNAL`), or
  an authorised override / fallback (`EXTERNAL_OVERRIDE` / `FALLBACK_INTERNAL`), in the same field names; Helix's row is
  the challenger (`ratingOfRecord.other`). Capital, pricing, the optimiser and the concession flow compute on it when next
  run (pricing `detail.ratingOfRecord` states it); routing routes on it (`routingBasis.ratingOfRecord`, the preview's
  `ratingOfRecord`); a fallback adds a routing deviation. With no grade on record the summary's `rating` is null and
  capital / pricing are 404 naming why. Confirmation = the system's own `approvalStatus: APPROVED` (an absent status is recorded `NOT_STATED` and is not confirmed — routing refuses it).
- Switching back restores Helix's lane exactly (nothing was rewritten). The switch rewrites no stored figure.

**Override / fallback** (maker-checker): `POST /risk/api/risk/{ref}/external-rating/authorisations`
`{kind: OVERRIDE|FALLBACK, proposedGrade?, reasonCode, reason}` by a person holding `external-rating-propose`
(ANALYST / CREDIT_OFFICER) — reason ≥ 15 characters, reason code from the system's `overrideReasons` /
`fallbackReasons`, one pending at a time; OVERRIDE needs a mapped grade on record (PD remapped through its pinned map);
FALLBACK needs Helix's rating confirmed and the system's grade absent or its last request failed. Then
`POST /risk/api/risk/external-rating/authorisations/{id}/decision {approve, note}` by a DIFFERENT person holding
`external-rating-authorise` (CREDIT_OFFICER / CREDIT_COMMITTEE / CRO) — the maker is 403. A newer mapped grade
supersedes it. The flag shows on Risk Lab, the case view's rating section and the memo figures package
(`rating.ofRecordFlag`, `rating.systemGrade`, `rating.authorisedBy`).

**Grade migration:** `GET /risk/api/risk/external-ratings/migration[?counterpartyRef=]` — previous vs current external
grade per obligor (notches on the master ladder, positive = downgrade, and on the system's own scale; NOT_COMPARABLE
against an UNMAPPED grade).

### 2d. The external data connector hub → counterparty / origination (roadmap D3)

ONE hub calls every external data provider a bank licenses: counterparty-service `/api/external-data`. **No real
provider is reachable or licensed from this repository.** `scripts/external_data_stub.py` is a multi-domain
**contract stub** (127.0.0.1, an OS-assigned port; a "provider" is a path prefix on it with its own mode) that
`e2e_connector_hub` and `e2e_report_intelligence` drive. The shipped registry records are placeholders — one
`STUB_<DOMAIN>` canonical-contract stub per domain and four `REF_*_WIRE` synthetic wire references (§2d-W) — **not
approved and not connected**; nothing shipped can be called.

| Domain | Data | Canonical source | Lands in | Any one identifier the request needs |
|---|---|---|---|---|
| `MCA` | company master (CIN, status, capital, filings, directors) and charges | `CORPORATE_REGISTRY` | counterparty | `cin` / `registrationNo` |
| `CIBIL` | commercial bureau report (rank, score, facilities with DPD / classification) | `CREDIT_BUREAU` | counterparty | `pan` / `cin` |
| `CRILC` | large-credit repository (exposures per lender, SMA status, wilful / non-cooperative) | `CREDIT_BUREAU` | counterparty | `pan` / `cin` |
| `LITIGATION` | cases (court, role, status, amount claimed) | `LITIGATION_REGISTRY` (new) | counterparty | `legalName` |
| `RATING` | external ratings (agency, instrument, rating, outlook, action) | `RATING_AGENCY` | counterparty | `legalName` |
| `NEWS` | news / adverse media (headline, publisher, sentiment) | `NEWS_MEDIA` | counterparty | `legalName` |
| `GSTN` | GST returns per period (GSTR-3B turnover, filed / due dates) | `GST_TAX` | **origination** | `gstin` |
| `AA` | Account Aggregator bank statement (another bank's account, under consent), only inside a registered live consent | `ACCOUNT_AGGREGATOR` (new) | **origination** | `consentHandle` (from the registered consent) |

**Why GSTN and AA land in origination-service, not portfolio-service.** Both are underwriting inputs read against the
borrower's financials at appraisal — GST turnover and the other bank's credits against the spread's revenue — and
origination owns the spread, its provenance and the E2 triangulation that quotes both sides. portfolio-service keeps
the bank's OWN account conduct (core banking, §2b); an AA statement is the borrower's account at another bank. The
hub still makes the call (registry, approval, quota, egress, metering, evidence) and hands the answer to origination
(`POST /counterparty/api/external-data/retrieve`, the person's X-Actor passed through), which maps it with the SAME
shared connector (`helix-common` `FinancialDataConnectors`) and lands it through its own `IngestionGuard`.

**An AA fetch runs only inside a registered, live consent** (week U3 lane d, `docs/AA-CONSENT.md`). The consent is a
record of counterparty-service (`/counterparty/api/aa-consents`: the AA's consent handle, the customer's AA handle
encrypted and shown masked, the purpose, FI types, data range, validity and fetch frequency, pinned to an approved
`CONSENT_RECORD` of the counterparty), registered by a person holding `aa-consent-manage` while the governed
`AA_CONSENT_POLICY/DEFAULT` is in force (it ships OFF). A fetch names it by `consentRef` (a free-typed `consentHandle`
that is not registered is 409 `AA_CONSENT_NOT_REGISTERED`, nothing sent); the hub's gate checks the counterparty, the
policy, the `CONSENT_RECORD` (withdrawn revokes the consent), the status and validity, the provider, the FI types and
the range, then counts the request against the consent's frequency under the consent's lock together with the
quota's. The request carries `fiRequest` and a minimised subject; an answer outside the consent (period, handle, FI
type) is not handed over (`OUTSIDE_CONSENT`, NOT_STATED), and origination re-checks the terms handed with it. A consent
handle on any other domain's fetch is 400 `AA_CONSENT_HANDLE_NOT_FOR_DOMAIN`.

**Governed configuration (Master Data, maker-checker; `ExternalDataMasterValidator` at submit and at approval):**

| Master | Key | Holds |
|---|---|---|
| `EXTERNAL_DATA_PROVIDER` | provider code | `providerName`, `domain`, `baseUrl` (blank = not connected), `host` (ONE exact name = the baseUrl's host), `path` (default `/v1/<domain>`), `licenceReference`, `licenceValidUntil?`, `coverage`, `quota {calls, period: DAY\|MONTH}`, `unitCost`, `currency`, `refreshDays` (the refresh policy), `approved` (stated true / false), `timeoutMs`, `contractVersion`. Approved needs an endpoint, a licence, coverage and an unexpired licence |
| `EXTERNAL_DATA_ROUTING` | domain | `order: [providerCode…]` — the fallback order (each an active provider of that domain, no repeats) |
| `LLM_EGRESS_ALLOWLIST` | host | the new `DATA` channel: a provider's host must ALSO be approved here (or on the boot list `helix.llm.egress.data-allowed-hosts` / `HELIX_DATA_EGRESS_ALLOWED_HOSTS`, loopback by default) — two keys |

**Before any byte leaves** (`ExternalDataHub`): a named person holding `external-data-fetch` (X-Actor 400, a SYSTEM /
SERVICE / AI principal 403); a subject identifier the domain needs (409 `EXTERNAL_DATA_SUBJECT_INCOMPLETE`); the
registry read fresh and strictly (config-service unreachable = 502 `EXTERNAL_DATA_REGISTRY_UNAVAILABLE`). Each
provider in the governed order is then refused — logged on the call log and audited (`EXTERNAL_DATA_PROVIDER_REFUSED`,
`DATA_EGRESS_REFUSED` on `AiSafety/<host>`) — and the next one tried, when it is not listed, not approved, not
connected, its licence has expired, its endpoint's host is not its approved host, or that host is not on the `DATA`
egress channel. A chain refused throughout is 409 naming each refusal. **Quota**: metered calls this period ≥ quota +
granted extra calls is 409 `EXTERNAL_DATA_QUOTA_EXHAUSTED` and the chain stops (never a silent switch to another
provider); `POST /api/external-data/quota/overrides {providerCode, extraCalls, reason}` by a person holding
`external-data-quota-override` (CREDIT_ADMIN / CREDIT_HEAD / CRO; reason ≥ 15 characters) grants extra calls for the
provider's current period, audited HUMAN.

**The request** (`POST {baseUrl}{path}`, `Content-Type: application/json`, `X-Request-Id`, no redirects followed, the
provider's own timeout; the sha256 of the exact bytes is on the call log):

```jsonc
{ "contract": "helix.external-data.request/1", "requestId": "<uuid>", "domain": "MCA", "providerCode": "MCA_X",
  "licenceReference": "LIC-…", "requestedAt": "2026-12-04T10:00:00Z",
  "subject": { "cpsReference": "CP-…", "legalName": "…", "registrationNo": "…", "cin": "…", "pan": "…",
               "gstin": "…", "country": "IN" } }       // only the identifiers CPS holds
```

An Account Aggregator request (domain `AA`) carries a minimised subject and the consent's terms, directly after it:

```jsonc
{ "contract": "helix.external-data.request/1", "requestId": "<uuid>", "domain": "AA", "providerCode": "AA_X",
  "licenceReference": "LIC-…", "requestedAt": "2026-12-04T10:00:00Z",
  "subject": { "cpsReference": "CP-…", "consentHandle": "…", "country": "IN" },
  "fiRequest": { "consentHandle": "…", "fiTypes": ["DEPOSIT"],
                 "dataRange": { "from": "2025-11-01", "to": "2026-12-04" } } }   // within the registered consent
```

**The answer** (200; anything else is not a record):

```jsonc
{ "contract": "helix.external-data.response/1", "domain": "MCA", "requestId": "<uuid>",
  "status": "FOUND",                         // or NO_RECORD: a stated absence (e.g. no litigation) — a fact, not "not asked"
  "providerReference": "MCA-…-v1",           // the provider's own record id: the idempotency key's last part
  "asOf": "2026-12-01",
  "data": { /* the domain's shape — see scripts/external_data_stub.py `sample()` for each */ } }
```

- A 5xx, a timeout, a refused connection or a 200 the domain's connector cannot use (not JSON, another contract, a
  required field missing, a negative amount, an amount without its currency) is UNAVAILABLE / INVALID_RESPONSE and the
  **next provider in the governed order** is tried (`EXTERNAL_DATA_FALLBACK_USED`). A 4xx is the provider refusing the
  request: the chain stops (REJECTED_BY_PROVIDER). Every provider unavailable is SOURCE_UNAVAILABLE: the domain reads
  **NOT_STATED** with the reason — never an empty list that reads as clean.
- **Metering**: a call is metered when the provider answered 200; the call row keeps the unit cost and currency in
  force then. `GET /api/external-data/usage` states cost per currency, and one total only as `SINGLE_CURRENCY` (two
  currencies are `FX_UNAVAILABLE`, null, with a warning — never added).
- **Evidence**: every 200 answer's exact bytes are stored in the DMS (`ExternalData` / the counterparty reference) BEFORE
  they are read, so E1 scans them; a QUARANTINED answer is EVIDENCE_QUARANTINED and nothing of it lands.
- **Landing**: one connector per domain on Envelope → Connector → IngestionGuard, idempotent on
  `(source, XDATA/<domain>/<provider>/<providerReference>)` — a re-fetch of the same provider record is a DUPLICATE
  (metered, not re-applied); a new record SUPERSEDES the current one (kept). Each record keeps provider, licence,
  fetched-at / by, the evidence sha256 and stored document id, the call uid, the refresh policy it landed under, the
  canonical data, a summary and the warnings (a provider fact that differs from the counterparty master is flagged,
  never applied). Nothing writes the counterparty master or a figure of record.
- **Freshness**: `GET /api/external-data/freshness?asOf=` — every current record (both services) FRESH within its
  provider's `refreshDays`, STALE after. A fetch within the policy is SERVED_FROM_RECORD with no call (ask with `force`).

Reads: `/api/external-data/providers` (each provider with its egress decision, what blocks a call and this period's
usage), `/routing`, `/usage`, `/freshness`, `/calls`, `/records/{id}`, `/counterparties/{id}` (the panel: every
domain STATED / NOT_STATED, both services), `/counterparties/{id}/history`; origination
`/origination/api/external-data/counterparties/{ref}`, `/freshness`, `/records/{id}`. Screens: **Data connectors**
(Administration) and the counterparty's **External data** tab.

**Consumers of landed records (U3 lane c).** Three readers quote what the hub landed and never call a provider
themselves. (1) The EWS scan reads `GET /counterparty/api/external-data/facts?counterpartyRef=&domain=` for every
ENABLED `EWS_TRIGGER` that names an `externalDomain` (NEWS: adverse items, optionally within `lookbackDays`;
LITIGATION: pending cases, or pending as respondent) against string bands `amber` / `red` (`>=1`): red raises HIGH,
amber MEDIUM, source `EXTERNAL_DATA`, the rationale naming the record, provider and freshness and no provider text. A
domain with nothing landed, a subject that is not the counterparty, a stale record breaching nothing or the hub
unreachable is NOT_EVALUATED with its reason under `externalDataChecks`, never a pass; NO_RECORD counts 0. A prior
external signal is carried forward untouched, and named under `externalCarriedForward`, while the hub is unreachable
(`HUB_UNAVAILABLE`) or refuses the read (a 400 / 404, `HUB_REFUSED`), the EWS_TRIGGER list cannot be read, or the
trigger is held; only a read the hub answered (a 200) replaces it. The two
seeded triggers ship `enabled: false`. Once one is enabled, its signal is an open EWS signal like any other, so the
automated decision lane's `ews.openSignals` fact and `noOpenEws` evidence count it (a REFER, never a decline by
itself unless the bank's AUTO_DECISION_POLICY says so). (2) GSTN records may carry `counterparties` (trading parties: a check-digited
GSTIN, legal name, CUSTOMER / SUPPLIER, taxable value, currency, period), validated on landing (one invalid party makes
the answer unusable). F4 reads them as value-chain lead candidates only when `OPPORTUNITY_SCORING.valueChainLeads.sources`
lists `GSTN` (the shipped policy states no sources), from a FRESH record whose GSTIN is the counterparty's own, at or
above `gstnMinSharePct` of the relation's listed value in its currency; no party GSTIN leaves the read. (3) The
industry view quotes the bank's maker-checker `INDUSTRY_OUTLOOK` notes (none ships) — not a hub record, but listed here
because it is the third external-intelligence read.

#### 2d-U. Domains as configuration (Theme U)

The hub's domain list is the maker-checker `EXTERNAL_DATA_DOMAIN` master (config-service; record key = the domain
code; one payload gate, helix-common `ExternalDataDomains`, at submit and approval and again on every read). The
eight D3 domains above are seeded as records byte-identical to the former code list (label, source system, owner,
identifiers, path, served from the record, landing connector = their own code). A new country registry / eKYC /
bureau / AML source is a **domain record + a provider record + a routing record**, no code:

| Payload key | Meaning |
|---|---|
| `label`, `sourceSystem`, `owner` | as for the D3 domains; `owner` is `COUNTERPARTY` for a configured domain |
| `landingConnector` | a D3 code (only for that same domain), `FACTS` (the governed fact mapping below) or `SCREENING` (lands through the existing screening connector; source `SANCTIONS_SCREENING`) |
| `identifiers` | any ONE of these subject keys is enough to ask (never `cpsReference`) |
| `identifierTypes[]` | `{key, label, pattern, source: COUNTERPARTY (with field) \| REQUEST}` — a value without the governed shape is never sent (400 for an entered value, 409 for the master's; the value is not echoed) |
| `facts[]` (FACTS) | `{key, path, type NUMBER\|TEXT\|DATE\|BOOLEAN, required, label}` — a required fact missing makes the answer unusable (NOT_STATED); an optional one is absent with a warning, never 0 |
| `evidence` | exactly the D3 rule `{store: DMS, retain: EXACT_BYTES, scan: true}`; no record may weaken it |
| `freshness` | `{servedFromRecord, maxRefreshDays?}` — a cap on the provider's `refreshDays`; `SCREENING` is never served from a stored record |
| `jurisdictions[]` | optional scope (e.g. `["BH-CBB"]`); another jurisdiction's counterparty is 409 `EXTERNAL_DATA_DOMAIN_OUT_OF_SCOPE` |

Every D3 rule holds for a configured domain: an approved provider, an approved host on the DATA channel, evidence
stored before parsing, idempotent landing (`XDATA/<domain>/<provider>/<ref>`), NOT_STATED vs NO_RECORD.

**An identifier entered with the request is not the counterparty's** (week-2 review, counterparty V109.180). When a
domain asks on a `source: REQUEST` identifier (a CPR a person typed), the call and the record keep the identifier type
and the value masked to its last characters (`subject_identifier_type`, `subject_masked`; the clear value is never
stored). Such a record is never served from record to a later request; two requests on different entered subjects are
not one duplicate; and risk-service refuses it as a scorecard input (409 `BUREAU_SUBJECT_NOT_COUNTERPARTY`, naming the
domain and the masked identifier) — fetch it on the counterparty's registered identifier instead. A record asked on the
master's own identifiers leaves both columns NULL and reads as before. A screening answer's landing key longer than the
connector's column is hashed, never truncated, and a repeat of a superseded answer lands under the CURRENT record's key. An unknown
domain is 400 `EXTERNAL_DATA_DOMAIN_UNKNOWN`; the registry unreadable is 502. Shipped (illustrative, each with an
unapproved stub provider): `SCREENING_RT` (global), `BH_CR_REGISTRY`, `BH_CREDIT_BUREAU`, `BH_EKYC` (BH-CBB). PAN_VERIFY and CKYC
(IN-RBI) are an overlay content file, not applied on base ([JURISDICTION-PACK-IN-RBI.md](JURISDICTION-PACK-IN-RBI.md)).

- **Real-time screening** — `POST /counterparty/api/external-data/counterparties/{id}/screening/realtime
  {domain?, providerCode?, applicationRef?, identifiers?}` (a person holding the fetch role): the answer (`data.screenedName`,
  `data.matches[] {list, name, score, risk?, fields?}`) is ingested through the EXISTING screening connector (hits OPEN for a
  named person, `SCREENING_INGESTED`, idempotent). A refusal or an unusable / unavailable answer is `NOT_PERFORMED`, `clear:
  false`, audited `SCREENING_REALTIME_NOT_PERFORMED` — never a clean result.
- **Facts of record** — `GET /counterparty/api/external-data/facts?counterpartyRef=&domain=` (the current record, or NOT_STATED).
- **Bureau scorecard inputs** — a SCORECARD factor with `source: BUREAU` is read by risk-service through the
  `SCORECARD_BUREAU_INPUT` master (key = the factor key; `{domain, fact}`: an ACTIVE counterparty-owned CREDIT_BUREAU domain,
  a NUMBER fact). A fact not STATED, NO_RECORD, not FRESH or not a number is 409 `INPUTS_MISSING` naming it (never 0);
  an outage is 502 `BUREAU_INPUTS_UNAVAILABLE`. The rating pins what it read in `scoreBreakdown.bureauInputs` (value,
  record id, provider, licence, provider reference, fetched-at, evidence sha256, mapping version). Only a NEW `POST /rate`
  reads; an existing rating never moves (`e2e_bahrain_pack`). Suites: `e2e_data_sources_config`, `e2e_bahrain_pack`.

#### 2d-P. Person screening and eKYC (Theme P)

A person (an individual on the register, `docs/INDIVIDUALS.md`) reaches a provider only through the hub, on a
counterparty the person holds an active role on, as a named person holding `external-data-fetch`. Two kinds of call:

| Call | Domain | Sent | Landed |
|---|---|---|---|
| Online ID&V `POST /counterparty/api/individuals/{ref}/idv/online` | the FACTS domain the individuals policy maps the person's ID type to (`onlineChecks`; CPR → `BH_EKYC` as seeded) | the clear ID as the request's identifier, nothing else of the person | a FACTS record; the check is PENDING_REVIEW for a second person on a match |
| Per-person screening `POST /counterparty/api/individuals/{ref}/screening` | the SCREENING domain the policy's `screening` block names (`SCREENING_RT_PERSON` seeded, unapproved stub provider) | the name (and nationality); never the date of birth or the ID | hits OPEN on the counterparty's screening list, tagged with the hub record |
| A person's consumer bureau report `POST /counterparty/api/individuals/{ref}/bureau` (U4 lane e) | the `personFacts` FACTS domain the policy's `consumerBureau` block names for the person's ID type (`IN_CONSUMER_BUREAU` seeded, IN-RBI only, unapproved stub provider) | the clear ID as the request's one identifier; never the name or the date of birth | a FACTS record with `subject_kind INDIVIDUAL`, withheld from every generic hub view; the check row copies its facts (`docs/INDIVIDUALS.md` §15) |

Both are attributed to the call. An answer counts only when the hub landed it for this call or, for a screening,
repeated the person's own current record or the unpinned record that the same person's latest refused screening on
that counterparty named (the record an earlier screening of that person landed). Anything else is refused 409 and nothing is recorded. A screening row pins its own
call's uid and evidence hash.

A person-screening domain is marked `personScreening: true` on its `EXTERNAL_DATA_DOMAIN` record. The hub refuses it
on its generic counterparty doors (`…/counterparties/{id}/{domain}/fetch`, `…/screening/realtime`) with 409
`EXTERNAL_DATA_PERSON_SCREENING_DOOR` naming the individuals door, before anything is sent or logged, and the
counterparty's panel does not list it. The individuals door refuses an unmarked domain (409
`INDIVIDUAL_SCREENING_NOT_CONFIGURED`; the policy validator 400).

A person-bureau domain is marked `personFacts: true` (a FACTS domain owned by COUNTERPARTY). The hub refuses it on its
generic doors whatever the request carries: the fetch and `/facts` with 409 `EXTERNAL_DATA_PERSON_BUREAU_DOOR`
naming the individuals bureau door, and real-time screening with 400 `EXTERNAL_DATA_NOT_SCREENING`, all before
anything is sent or logged. Its landed record (`subject_kind INDIVIDUAL`) is withheld from the record view and the
counterparty's history (`withheld: PERSON_FACTS`), the panel does not list it, its evidence is stored under the DMS
subject `ExternalDataPerson`, and a `SCORECARD_BUREAU_INPUT` or an `onlineChecks` entry naming it is 400. Only the
individuals bureau door asks it, through `fetchOfPerson`, with the person's identifier only (`docs/INDIVIDUALS.md` §15).

A request identifier is never served from a stored record. Every hub rule holds unchanged: an approved provider, the
DATA egress channel, quota, evidence in the DMS before parsing, routing fallback on an outage, and a 4xx stopping the
chain. A new ID type's online check is four maker-checker records and no code (`docs/INDIVIDUALS.md` §10,
`e2e_individuals_ekyc_config`).

#### 2d-W. Provider wire mappings (U3 lane e)

**What is code and what is configuration.** A source stays configuration (§2d-U: a domain, a provider and a routing
record). A provider whose API does not speak the canonical `helix.external-data.request/1` /
`helix.external-data.response/1` contract needs a **wire mapping**: code in the closed helix-common catalogue
`com.helix.common.ingest.wire.ExternalDataWires`. A mapping builds the provider's own request from the hub's canonical
one, and turns the provider's answer back into the canonical response map that the existing domain connector already
reads. The `EXTERNAL_DATA_PROVIDER` record **selects** a mapping by code (`payload.wireMapping`). With no
`wireMapping`, the provider speaks the canonical contract, byte for byte as before. A mapping adds no domain, no
connector, no HTTP client, no egress channel and no lock. Every hub rule holds unchanged.
`GET /counterparty/api/external-data/wire-mappings` lists the catalogue.

**The four shipped mappings are SYNTHETIC.** Every shape is invented, and no real provider's schema, host or licence is
in the repository. Each states `synthetic: true`, adapter version 1 and wire version "1".

| Code | Domain | Sends | Needs one of |
|---|---|---|---|
| `SYNTH_REGISTRY_WIRE_1` | MCA | `cin`, `registrationNo` | `cin`, `registrationNo` |
| `SYNTH_COMMERCIAL_BUREAU_WIRE_1` | CIBIL | `pan`, `cin` | `pan`, `cin` |
| `SYNTH_CRILC_WIRE_1` | CRILC | `pan`, `cin` | `pan`, `cin` |
| `SYNTH_GST_RETURNS_WIRE_1` | GSTN | `gstin` | `gstin` |

How the synthetic envelope is read:

- **Request.** `{hdr{ver, msgId = the hub's requestId, ts}, qry{…}}`. `qry` holds only the mapping's declared keys
  that the subject states. The counterparty's other identifiers, its name, its reference, its country and the licence
  reference are never sent. The call row's `requestSha256` is the hash of those exact bytes.
- **Answer.** `res.cd` `00` is FOUND and `04` NO_RECORD; any other code is unusable. `res.ref` is required and becomes
  `providerReference`, so the D3 idempotency key stays `XDATA/<domain>/<provider>/<res.ref>`. `res.asOn` (dd-MM-yyyy)
  is required and becomes the ISO `asOf`. `hdr.msgId` must be this request's id.
- **Translation.** Code tables are closed. A closed-table code the shape reads is required: absent or unknown, it is unusable (INVALID_RESPONSE, metered, the next provider tried). An optional amount, whole number or Y/N flag left out is absent from the canonical data, never 0 or false. Dates use a strict pattern. Amounts are
  JSON numbers, never negative or scaled: a stated `body.unit` other than `1` is unusable (Q4). GSTN periods `MMyyyy`
  become yyyy-MM. Each mapping emits exactly the field vocabulary its canonical connector reads.

**How a bank adds a real one.** A real provider's adapter is a new entry in the catalogue, written on base. It may be
written only from a specification the bank is licensed to have published (open question Q1 in
`docs/handoff/u3-lane-e.md`). It carries `synthetic: false` and its own suite on a stub. The provider record then
names its code through the ordinary maker-checker path, together with the DATA-channel host approval. There is no
credential field: authentication is open question Q2.

**Refusals.** A record the validator refuses is never stored, so no provider ever names it. Each read-time refusal
is recorded as a call-log row and an audit event, and nothing is sent. An unusable 200 was sent and answered: it is
metered and recorded the same way, and the chain moves on.

| When | Answer |
|---|---|
| At submit or approval (`ExternalDataMasterValidator`): an unknown code, another domain's code, a non-text, blank or padded value, an explicit null, any code on an AA provider | 400 naming the codes this release ships for the domain |
| At read time: a stored record naming a mapping this release does not ship, or one for another domain | 409 `EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN` (outcome NOT_APPROVED, unmetered). The provider stays listed with the blocker "wire mapping … is not one this release ships" |
| The subject states none of the mapping's `requiresOneOf` (reachable only where a bank has widened the domain's identifiers) | 409 `EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE` (SUBJECT_INCOMPLETE, unmetered). The message names the keys, never a value |
| A 200 the mapping cannot read: a wrong envelope or version, another request's `msgId`, an unknown or absent code, a bad date, no `res.ref`, a scaled unit | INVALID_RESPONSE, metered like every 200. The warning names the mapping and the field path, never a value. Routing falls back to the next provider |

An HTTP 4xx still stops the chain as REJECTED_BY_PROVIDER. Evidence comes first: the WIRE bytes go into the DMS before
any translation, and a quarantined answer is never translated and lands nothing.

**Provenance.** The call row and the counterparty-side record (`wire_mapping`, counterparty V109.500) state
`wireMapping` as `<code>@<adapterVersion>`. So do the landing and `EXTERNAL_DATA_FETCHED` audit details and the
hand-over provenance. Records written before V109.500, and every canonical provider's records, state nothing: the key
is absent, never a default. GSTN is handed to origination with the canonical payload. Origination is unchanged and
stores nothing new, so there the mapping is stated on the hub's call row, and `evidenceSha256` is the wire bytes' sha.

**Reference seeds.** `REF_MCA_WIRE`, `REF_BUREAU_WIRE`, `REF_CRILC_WIRE` and `REF_GSTN_WIRE` ship global, unapproved,
`illustrative: true`, with `baseUrl ""`, `host ""` and no licence. No routing is seeded. `config/overlays/india-wire-reference/`
(stage `uat`) appends them to the routing orders with `list-add`, keeping whatever order the bank holds.
`e2e_india_adapters_1`.

**Mappings II (U4 lane e).** Five more SYNTHETIC mappings join the catalogue after the first four:
`SYNTH_LITIGATION_WIRE_1` (LITIGATION), `SYNTH_NEWS_WIRE_1` (NEWS), `SYNTH_SANCTIONS_WIRE_1` (SCREENING_RT, sends
`legalName`), `SYNTH_CONSUMER_BUREAU_WIRE_1` (FACTS on `IN_CONSUMER_BUREAU`, sends `panNumber`) and
`SYNTH_PERSON_SANCTIONS_WIRE_1` (SCREENING_RT_PERSON, sends `personName` + `nationality`, requires `personName`).
Each states its `connector`: a built-in domain's mapping is its domain's own connector and emits nothing; a configured
domain's is `SCREENING` or `FACTS`, and a FACTS mapping lists the canonical paths it `emits`. Every closed-table code these
shapes read is read as REQUIRED, as §2d-W states for U3 lane e's four: litigation `st` and `rl`, news `cat`, the
screening list code `l` and risk band `r`, and the consumer bureau's file status `fs`. An absent code is
INVALID_RESPONSE ("`<path>` is required"), metered, and the next provider is tried. It is never a record landed with
the code missing, which would, for example, read a pending suit with no role as not against the subject.

| Check (`ExternalDataWires.problem(code, domain)`, at submit, at approval and on every read) | Refusal |
|---|---|
| Any mapping sending a date-of-birth key (`dob`, or a key containing `birth`) | the mapping is not built: it never ships |
| The domain's connector is not the mapping's (LITIGATION edited to land through FACTS, with the litigation mapping's provider on it; SCREENING_RT cannot be edited to FACTS — the domain gate refuses it) | 400 at submit; at read time the blocker, not callable |
| A `requiresOneOf` key is not one of the domain's identifiers | as above |
| A sent key is neither one of the domain's identifiers nor a declared identifier type (`nationality` is a type, not an identifier) | as above |
| A FACTS domain's required fact path is not in the mapping's `emits` | as above |

So a domain edited after its provider was approved (its identifiers changed) refuses the mapped call before any byte
leaves (`EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN`, the mismatch sentence, the providers view's blocker), and a restored
domain makes it callable again. A sanctions or person-screening answer the mapping cannot read is INVALID_RESPONSE and
the screening is NOT_PERFORMED (never clear, no hit opened, `SCREENING_REALTIME_NOT_PERFORMED` on the trail); an empty
hit list is a stated NO_MATCH. A stated sentiment needs its scale (`-1..1`, never converted); a screening score is
`0-1`. `e2e_india_adapters_2`.

### 2e. A sales channel's application → origination / counterparty / decision (Theme I + H.7, W3 lane a)

A bank's online journey, a partner or an API consumer delivers a loan application through ONE canonical connector.
The channel never becomes a person: it cannot adopt, approve, route or decide anything, and nothing it sends sets an
RM of record.

**Channel vocabulary.** `CODE_VALUE/CHANNEL`: `BRANCH` (default — a person's New-deal form), `ONLINE`, `PARTNER`, `API`,
`PORTAL` (the bank's own application page, U3a below; never offered on the New-deal form).
`loan_applications.source_channel` / `source_external_ref` and `counterparties.source_channel` / `source_external_ref`
carry it (nullable; legacy rows read **Not stated**). The New-deal form may name an ACTIVE channel code (400
otherwise) and never an external ref — only the intake writes one. `GET /origination/api/applications?sourceChannel=`
filters (`NOT_STATED` = the null rows); the PIPELINE report dataset has a `sourceChannel` dimension.

**Who a channel is.** A registered API client (`API_CLIENT` master, maker-checker, Theme R), acting as
`apiclient.<clientId>` with its own bearer from `POST /auth/token` (client credentials). The gateway refuses an
`apiclient.*` X-Actor without its token in every posture. A `system.*` name is never a channel principal (any token-less
caller can claim one on PERMISSIVE). The channel's policy names its principals.

**The policy.** `CHANNEL_INTAKE_POLICY/<CHANNEL>` (maker-checker; `ChannelIntakePolicy.validate` at submit, approval
and every read — strict, 502 on an outage). Closed keys: `intakeEnabled`, `instantDecision`, `principals[]`
(`apiclient.<id>` only), `jurisdictions[]`, `requiredDocuments[]` (document types), `schemes[]` (the scheme tags an
intake may set; absent or empty, an intake naming a scheme is 400 and the bank tags it), `decisionLatencyBudgetMs`
(100–60000), `maxDocuments`, `maxDocumentBytes`, `illustrative`. ONLINE / PARTNER / API ship OFF with no principals,
budget 5000 ms, caps 5 documents × 5 MiB (25 MiB of bytes is ≈ 33.4 MiB of base64, under the gateway's 50 MiB request
limit). BRANCH has no policy.

**The bank's own page (U3a).** `PORTAL` is the FIRST-PARTY channel: the bank's application page `#/portal/apply`
(no sign-in), which runs the same intake in-process as `apiclient.portal.first-party` (`ChannelIntakePolicy.FIRST_PARTY_PRINCIPAL`).
That name has a dot, so no API client id can hold it; the validator pins it to `PORTAL` (any other principal on PORTAL,
or the first-party principal on any other channel, is 400), and PORTAL may be enabled only naming it. PORTAL takes no
instant decision and no scheme (the validator refuses either, 400 at submit and approval), and no customer reference:
the door's closed body has no such key (400 `PORTAL_FIELD_UNKNOWN`), and counterparty-service's resolve refuses a
PORTAL delivery naming one (400). It ships OFF and illustrative.
No API client delivers or reads as PORTAL (`POST /origination/api/intake/applications` with vendor `PORTAL` is 403
`PORTAL_FIRST_PARTY_ONLY`; its receipt read is the unknown-ref 404), and no person labels a deal PORTAL (400
`PORTAL_CHANNEL_RESERVED`).
- **The doors**, anonymous, under `/origination/api/portal/applications` — the gateway's only other token-less prefix
  beside the RFI portal's, normal form only (400 otherwise), a caller's `X-Actor` and `Authorization` stripped:
  `GET …/form` (jurisdictions, facility types, segments, required documents, caps, whether a check question is
  needed), `POST …/captcha {token}`, `POST …` (the application, `X-Captcha-Token: <challengeId>:<answer>`) and
  `POST …/status {token}` and `POST …/more-documents {token, documents}` (`X-Captcha-Token` as the submit). Each body
  has closed keys (`PORTAL_FIELD_UNKNOWN` names the extra one).
- **More documents** are taken only while the application is still `INTAKE` and the applicant's view reads
  `INFORMATION_REQUIRED`, and only of a type still required (400 `PORTAL_DOCUMENT_NOT_REQUIRED`). Otherwise 409
  `PORTAL_DOCUMENTS_NOT_EXPECTED`; more than the policy's `maxDocuments` held in all is 409 `PORTAL_DOCUMENT_CAP`. Each
  document is scanned as at submit. An unknown code is the same 404; a closed policy or an intake refusal is the closed
  sentence (`PORTAL_APPLICATIONS_CLOSED`), never a policy fact.
- **The tracking code** is 32 random bytes drawn by the browser, base64url (43 characters), sent only in request
  bodies: the applicant's only credential and the idempotency key. The external ref is
  `PA-` + the first 32 hex of SHA-256(`helix.portal-application/1|` + code); the code itself is stored nowhere. A
  replay with the same body is the same application; another body is 409 `INTAKE_PAYLOAD_DIFFERS` ("start a new one").
  An unknown and a malformed code give the same 404.
- **A check question is required.** With the CAPTCHA provider `none` (shipped), the page is closed: 409
  `PORTAL_CAPTCHA_NOT_CONFIGURED`. A closed or absent policy is 409 `PORTAL_APPLICATIONS_CLOSED`, one sentence naming
  no policy fact.
- **The applicant sees statuses only**: the application reference, its status, the document types still required,
  each document's declared type and status, and when it was received.
- **Identifiers the applicant typed never link.** Every identifier match of a PORTAL delivery is listed
  `MATCH_NOT_LINKED … SELF_ASSERTED_IDENTIFIER` and a NEW prospect is created (never AMBIGUOUS, never linked); and a
  portal prospect not yet adopted by a bank person never takes another channel's identifier link
  (`SELF_ASSERTED_UNADOPTED`), nor a CRM pull's: `pull-borrower` / `pull-batch` set such a match aside, name it in
  the result message and the `CRM_BORROWER_PULLED` detail as an advisory candidate, and proceed as if it were absent
  (the bank's own prospect is created). Adoption is the ordinary channel-prospect adoption; no RM of record is set.
- **The bank's view.** `GET /origination/api/channel-intake/portal-posture` (a person holding `channel-intake-review`;
  internal-only) states whether the page is OPEN or CLOSED and why, the policy's state, the `CODE_VALUE` entry and the
  CAPTCHA provider. The Channel Intake screen shows it as a card, and PORTAL rows carry "Self-asserted identity".

**Scopes a channel client may hold** (none is internal-only):

| Scope | What it reaches |
|---|---|
| `POST /origination/api/intake/applications` | deliver an application (the envelope below) |
| `GET /origination/api/intake/*/*` | the channel's receipt for `{channel}/{externalRef}` (another channel's ref is the same 404 as an unknown one) |
| `GET\|POST /decision/api/channel-decisions/*` | ask for / read the instant decision (H.7, below) |

**Internal-only additions** (`ApiClientScopes.INTERNAL_ONLY`; no API client can hold them): `* /counterparty/api/initiation/intake/**`
(the SERVICE-only resolution door, writers `helix.counterparty.intake.writers` = `system.origination-service`, and the
bank's adoption), `GET /origination/api/intake` (the bank's register), `GET /origination/api/applications/*/intake`
(the documents verdict — deliberately not under the receipt scope), `* /origination/api/channel-intake/**` (U3a: the
bank's view of its application page, `GET …/portal-posture`), `GET /origination/api/applications/*/channel-duplicates`, `POST /origination/api/applications/*/intake/documents/*/type`,
`GET /decision/api/channel-decisions/*/readiness` and `…/record`. The bank's reads are person-only behind
`channel-intake-review` (RM, RM_HEAD, CREDIT_OPS, CREDIT_OFFICER, CREDIT_HEAD, COMPLIANCE); the verdict also admits
`helix.origination.intake.verdict-readers` (shipped `system.decision-service`).

**The envelope.** `{source: "APPLICATION_INTAKE", vendor: <CHANNEL>, idempotencyKey: <the channel's application ref>,
payloadVersion: "helix.intake/1", payload: Canonical.ApplicationIntake}` — a closed record (customer, facility type,
amount, currency, tenor, purpose, collateral, scheme, documents as `{fileName, declaredType, contentType,
contentBase64}`); an unknown key at any level is 400. Refusals in order, before anything is written: no X-Actor 400; a
person / AI principal 403; policy unreadable 502; none 409 `CHANNEL_INTAKE_NOT_CONFIGURED`; principal not on it 403;
off 409 `CHANNEL_INTAKE_DISABLED`; jurisdiction outside it 409 `OUT_OF_SCOPE`; then the payload, the code lists and
FIELD_POLICY `ORIGINATION_APPLICATION` + `COUNTERPARTY_ONBOARDING` (400 naming the field).

**What happens.** Idempotent on (channel, external ref): guard key `INTAKE/<CHANNEL>/<ref>` (its `KeyedLock` is the
first statement of the write, which then re-reads the intake, so a concurrent delivery answers as its replay) and a
unique index; no lock or transaction spans the counterparty call, and a delivery holds at most one pooled connection
(503 `INTAKE_BUSY` when none is had in time). A replay answers the first intake (`duplicate: true`); a replay whose
payload differs says `payloadDiffers` and applies nothing. counterparty-service resolves the customer, bound to the
policy's jurisdictions: the same (channel, customer ref), else exactly one identifier match (two or more in scope 409
`INTAKE_COUNTERPARTY_AMBIGUOUS`), else a NEW PROSPECT with no RM of record, in the policy's own spelling of the
jurisdiction. A match held outside the policy's jurisdictions counts as no match: it is never linked and never
refused, it never makes the intake ambiguous and it never stops the one in-scope match being linked (review fix
a-r2-1 — three deliveries of a customer held only out of scope are answered as three of an unknown customer's); the
match is named for bank users only (`MATCH_NOT_LINKED … MATCH_OUT_OF_SCOPE` in the register). A door replay of an
intake ref whose record can no longer be linked (closed, out of scope or not held: the application was never written)
is resolved afresh in the same locked transaction and its guard record re-pointed (`IngestionGuard.rebind`), never
answered "deliver it again" for ever (review fix a-r2-2); the earlier record is named `RECORD_CLOSED` /
`RECORD_NOT_HELD` for bank users when the fresh resolution does not attach to it. Owner decision
2026-12-22: a DROPPED / DISCARDED prospect under the (channel, customer ref) is REOPENED as a fresh draft (KYC back to
NOT_STARTED, the verifier, drop reason and adoption cleared, each prior value on `INTAKE_PROSPECT_REOPENED`, SYSTEM), so
the checks and adoption start again and the new application attaches to the same counterparty; a customer the negative
list hits now (read strictly at this delivery: an outage is 502, never a pass; a drop's free-text reason is not
parsed), or a closed record that is no longer a prospect, stays refused with the neutral 409
`INTAKE_COUNTERPARTY_CLOSED` (no list, reason or counterparty named; nothing written; the reason only on the bank's
`INTAKE_COUNTERPARTY_REFUSED` audit event). A match whose relationship the bank CLOSED (`CounterpartyService.close`) is
linked as before — no owner decision rules on it yet — and flagged for the bank only: a `RELATIONSHIP_CLOSED` warning
on the register and `relationshipClosed` on `INTAKE_COUNTERPARTY_RESOLVED` / `CHANNEL_INTAKE_ACCEPTED`; the channel's
answer is unchanged (review fix a-r3-5). The door's guard keeps the customer record's digest: the same intake ref
with a different customer is 409 `INTAKE_PAYLOAD_DIFFERS`, nothing applied. A name-only match never links; it is a
possible duplicate, notified as `CHANNEL_DUPLICATE` to the RM of record of the matched counterparty (RM_HEAD when it
has none). Each document goes through the DMS (`storeAsService`, so E1 scans it); a quarantined one is
`NOT_ACCEPTED`. No person is needed for a document to count, but a bank person holding `channel-intake-review` may
correct its type (`POST /origination/api/applications/{ref}/intake/documents/{id}/type {documentType, reason}`; a
reason is required, the channel's declared type and the first classification are kept beside the correction, audited
`INTAKE_DOCUMENT_TYPE_CORRECTED` HUMAN, under `KeyedLock("channel-intake-doc-type", ref)`); the documents verdict
follows the corrected type, and the channel's receipt recomputes its status. A channel prospect becomes an obligor
only after a bank person ADOPTS it (`POST
/counterparty/api/initiation/intake/{id}/adopt`, a person holding originate, with a reason; the adopter is the maker, so
a different person approves). The application's RM arrives only through the ownership handshake (CLAIM / ASSIGN /
REASSIGN). The channel sees statuses only — RECEIVED, or INFORMATION_REQUIRED with `documentsRequired` — never a
negative-list, screening, KYC, eligibility, rating or RM fact. The bank's documents verdict (owner decision
2026-12-22: a channel document counts without a person) states `missing` (the required types no document of that type
of record — as classified on receipt, or as a bank person corrected it — is held for that the integrity gate does not
refuse: what the channel is asked to send) and `complete` (H.7 `DOCUMENTS_COMPLETE`), true exactly when nothing is
missing; `needsReview` lists the documents the classifier flagged, for the bank only, and never blocks. Each of its
`documents` keeps `verdict`, the RECEIVED / NOT_ACCEPTED recorded at intake (what the channel was told; its receipt
still answers that), and states `liveVerdict` (with `liveRefusal`, the integrity gate's reason) from the same
integrity read the verdict counts, so a person's later disposition (a released quarantine, a rejection on review) shows
there and on the Received-via card, never a second rule. Suites: `e2e_channel_intake`, `e2e_channel_intake_safeguards`.

**The instant decision (H.7).** `POST /decision/api/channel-decisions/{ref}` (the channel's principal; body empty or
`{requestRef}`, a steering key such as `outcome` 400). OFF (`instantDecision` false) is 409
`CHANNEL_INSTANT_DECISION_OFF`. A decision of record is answered as `replayed`. Not ready (counterparty approved, an
RM of record, documents complete, spread confirmed, rating present and confirmed, price accepted, no decision, not
withdrawn) is REFER, routing nothing. Ready, it runs ONLY the automated lane (`DecisionService.routeAutomatedOnly`,
under the credit-route lock): AUTO_DECLINE (or a lane-b AUTO_APPROVE) is the decision of record, delivered through the
lifecycle outbox; anything else is REFER and routing is left to the RM of record exactly as today. An outside client's
requests never queue on the bank-wide route lock more than once per application at a time (review fixes): a ready
request is first answered from the record without waiting — a decision of record (`replayed`), or a REFER on the same
facts (`facts_key`: readiness, credit inputs, risk's summary and the in-force automated policy) within
`helix.decision.channel.repeat-window-seconds` (60), recorded `REPEAT_OF_REQUEST: <request id>`, the lane not run.
Only a request that would run the lane tries its application's gate — per-instance load shedding, one request at a
time per reference in this JVM; one decision per deal is the cluster-wide route lock's — for at most the shorter of
`helix.decision.channel.gate-wait-ms` (250) and the policy's budget; one that does not get it reads the record again
(a decision of record or the evaluation ahead is its answer) and is otherwise answered IN_REVIEW, recorded `BUSY`,
routing nothing. A REFER cites exactly the evaluation the lane states it used (the row it wrote, or the earlier row of
the same evaluation it matched, `SAME_EVALUATION_AS_RECORDED`); a lane that evaluated nothing is
`AUTOMATED_LANE_NOT_DECIDING` naming what the lane itself read (OFF, SHADOW, none in force, taken over), and a REFER
whose lane read another pack than the request's facts key carries no facts key. TEST-ONLY, with
`helix.decision.channel.test-budget-override-enabled` (off as shipped, run-all.sh on): `X-Helix-Test-Budget-Ms`
replaces the budget, `X-Helix-Test-Hold-Ms` (at most 15 s) holds a request before its readiness read and
`X-Helix-Test-Gate-Hold-Ms` (same cap) holds it right after it got its application's gate. The channel sees
RECEIVED / INFORMATION_REQUIRED / IN_REVIEW / APPROVED / DECLINED / WITHDRAWN only; an automated outcome is shown only
once `AutomatedDeclineNoticeGate` would send the applicant notice (held by default: IN_REVIEW until a named person
releases it), a decline with the DECLINE_REASON `customerText`; an automated APPROVAL is held the same way (owner
decision 2026-12-22, `ChannelDecisionService.automatedApprovalHold`): IN_REVIEW while superseded or under review, and
otherwise exactly while lane b's `AutomatedDeclineNoticeGate` holds the approval's applicant notice — until a named
person releases it (`…/auto/release-notice`, which accepts an automated approval) where the route flag
`holdApplicantWhenAutomated` is absent or true; where the route says false the notice is not held and the channel reads
APPROVED once it is decided, never IN_REVIEW waiting for a release nothing requires. An automated decision (approval
or decline) with NO decided-notice row, or with a notice that does not state it, falls back to the gate's verdict on
the decision row (held until a release, which lane b records even with no notice row; not held where the route says
false); a notice store that cannot be read is IN_REVIEW, the reason on the bank's log only. Facts are
`LifecycleNoticeService.APPLICANT_VARS` only. Every answer states `latencyMs`, `budgetMs` (the policy's) and `withinBudget`; over budget is audited
`CHANNEL_DECISION_OVER_BUDGET` and changes no outcome. Every request — OFF included — is a `channel_decisions` row
(refs, codes and the channel's view; no personal data). Bank reads: `GET …/{ref}/readiness` (each item MET / NOT_MET /
NOT_STATED with its source) and `GET …/{ref}/record`. Suites: `e2e_channel_instant_decision`,
`e2e_channel_decision_safeguards`.

### 2f. Export batches → the core banking system (Theme Q, CBS write-back, W4 lane b)

**What travels.** Three existing-shape export batches of portfolio-service, each the day's first-call snapshot (one per
feed and as-of day, `uq_export_idem`):

| Feed (`<destination>:<feedType>`) | Generated by | Records |
|---|---|---|
| `CORE_BANKING:LIMIT_SANCTION` | `POST /portfolio/api/exports/limits` | `LimitLineRecord` — every node of every booked deal's sanctioned limit tree, quoted from limit-service |
| `CORE_BANKING:COLLATERAL_REGISTER` (new) | `POST /portfolio/api/exports/collateral` (X-Actor required) | `CollateralLineRecord` — every collateral of every booked deal, quoted from origination's `GET /api/applications/{ref}/collaterals` (and `/facilities` to look a facility id up to its reference): values verbatim in origination's types, a collateral with no currency `null`, `facilityBasis` FACILITY / DEAL_LEVEL / UNRESOLVED; no free text (description, owner, location, insurer, counterparty name, climate fields). Any read failure, a 404 included, is 502 and no batch |
| `FINANCE_GL:PROVISION_ENTRY` | `POST /portfolio/api/exports/finance-gl` | `FinanceProvisionEntry` — the provision of record per booked exposure |

**Two keys before any byte leaves**, each maker-checker: an APPROVED, `enabled` `CBS_ENDPOINT/<CODE>` master record
(helix-common `CbsEndpointPolicy`: closed schema at submit, bulk and approval, and again on every read — endpoint https,
or http only to loopback; `host` = the endpoint's host; `feeds` ⊆ the three above; `enabled` and `deliverFromAsOf`
required; `ackMode` SYNC | ASYNC; `timeoutMs` 500–30000, `maxAttempts` 1–50, `backoffBaseSeconds` 5–3600 doubling,
capped at 6 h; `purpose`, `owner`) AND its exact host on the **CBS egress channel** (`HELIX_CBS_EGRESS_ALLOWED_HOSTS`,
loopback by default, or an ACTIVE `LLM_EGRESS_ALLOWLIST` record naming `CBS`). The CBS channel is not DATA: an approval
for one never opens the other. A CBS endpoint is ONE global record: a `CBS_ENDPOINT` naming a jurisdiction is 400 at
submit, in bulk and at approval, and should two ACTIVE rows of one code exist anyway (or one on a jurisdiction), the
read is `RECORD_AMBIGUOUS` naming the lines, none of them is used and every delivery of the code is held. The master
engine has no retire act, so the extra line goes by a database change under the bank's change control (a DBA sets it
INACTIVE; the held rows then resume by themselves), or the endpoint moves to a new code (its batches are enqueued afresh
under that code from its own `deliverFromAsOf`, with the same keys; the old code's rows stay HELD and visible). No record ships, so delivery is OFF. No credential, signature or key is held by Helix:
the CBS authenticates Helix at the network layer (mTLS at an internal relay, or a network secret on the host).

**The delivery outbox** (portfolio `com.helix.portfolio.cbs`, tables `cbs_deliveries` / `cbs_delivery_attempts`).
The `cbs-delivery-sweep` (60 s; `POST /portfolio/api/sweeps/cbs-delivery-sweep/run-now`, a person) reads the records
strictly (an outage: `CBS_REGISTRY_UNAVAILABLE` on the trail, the pass answers `registryRead: false`, nothing sent
and no row changed), enqueues every batch of a subscribed feed with `asOf >= deliverFromAsOf` (one row per endpoint and
batch key, pinned to the sha256 of the stored `export_batches.envelope` text), and posts at most 20 due rows a pass.
Each post is three steps: a short transaction that locks the row (`KeyedLock cbs-delivery`), re-reads it and the
record (an earlier batch than a `deliverFromAsOf` moved later is HELD `BEFORE_DELIVER_FROM`, never sent), leases it
(timeout + 60 s) and writes the attempt row `IN_FLIGHT`; the post with no transaction open; then a second short
transaction that writes the attempt's outcome. A post whose answer was never recorded (the instance stopped inside the
lease, or its mark failed) is recorded `OUTCOME_UNKNOWN` by the next claim after the lease, which then posts again with
the same key and bytes (the CBS de-duplicates on `Idempotency-Key`); at `maxAttempts` with the last one unknown the row
is `FAILED`, never posted again. An answer that arrives after an acknowledgement decided the row only completes its own
attempt row ("already decided", audited `statusUnchanged: true`). An answer that arrives after its lease ran out
overwrites nothing: the row stays `OUTCOME_UNKNOWN` (so the `maxAttempts` guard still holds), the answer is kept on it
(reason `LATE_ANSWER <verdict>: …`, its HTTP status, sha256 and evidence document), `GET /deliveries/{id}` names it
under `lateAnswers` (`decisive` for ACKED, PARTIAL, DISCREPANT, NACKED, AWAITING_ACK and REFUSED), and a decisive one is
audited `CBS_DELIVERY_LATE_ANSWER` (SYSTEM, `statusUnchanged: true`). It is surfaced, never applied: a delivery FAILED
meanwhile stays FAILED (a FAILED reason written after it names the late answer) and is recovered by a person's requeue.
If the mark itself fails after the answer was stored, the attempt row is linked to the stored answer (evidence id,
sha256, HTTP status) before the error is reported, so the `OUTCOME_UNKNOWN` the next claim records names that document
(only while the row is still `IN_FLIGHT`: a row another instance recorded meanwhile gains a note naming the document,
never applied).
A post still `IN_FLIGHT` on a delivery an acknowledgement decided meanwhile (no claim reads that row again) is recorded
`OUTCOME_UNKNOWN` by a pass once the longest possible lease (the 30 s timeout ceiling + 60 s) has passed since its
claim; the delivery is not touched. The post:

```
POST <endpoint>
Content-Type: application/json
Idempotency-Key: <the batch's idempotencyKey>
X-Helix-Contract: helix.cbs.delivery/1
X-Helix-Payload-Sha256: <sha256 of the body>
X-Helix-Endpoint: <CODE>
X-Helix-Delivery-Id: <delivery id>

<the stored envelope's bytes, verbatim>
```

The CBS answers `helix.cbs.ack/1`: `{status: ACK | NACK | RECEIVED, cbsReference, idempotencyKey (the echo),
recordsAccepted, recordsRejected, errors[]}`. Redirects are never followed; at most 256 KB of an answer is read; every
answer body is stored in the DMS (subject `CbsDelivery/<id>`) BEFORE it is parsed, and a quarantined one is
`ANSWER_QUARANTINED` with nothing read.

| CBS answer | Delivery status |
|---|---|
| 2xx ACK, echo matches, accepted = the batch's record count, rejected 0 | `ACKED` |
| 2xx ACK with rejected > 0, counts reconcile | `PARTIAL` (errors kept) |
| 2xx ACK whose counts do not reconcile | `DISCREPANT` (`CBS_ACK_COUNT_MISMATCH`) |
| 2xx NACK | `NACKED` (errors kept; not requeueable) |
| 2xx RECEIVED from an ASYNC endpoint | `AWAITING_ACK`; past `ackTimeoutHours` the read (and the coverage line) says `ackOverdue: true`, and a person may requeue it (below) |
| 2xx RECEIVED from a SYNC endpoint, a wrong echo (`CBS_ACK_KEY_MISMATCH`), an unreadable or oversized 2xx | `PENDING` with backoff, `FAILED` after `maxAttempts` |
| 3xx (`CBS_REDIRECT_NOT_FOLLOWED`), 4xx | `REFUSED` until a person requeues |
| 5xx, timeout, connection refused | `PENDING` with backoff, `FAILED` after `maxAttempts` |
| host off the CBS channel, record missing / invalid / disabled / `RECORD_AMBIGUOUS`, the batch before a `deliverFromAsOf` moved later (`BEFORE_DELIVER_FROM`) | `HELD` with the reason (`CBS_EGRESS_REFUSED` on a change of state); resumes by itself once the cause is gone |
| the stored envelope no longer matches its pin | `BATCH_CHANGED` (nothing sent) |

**The asynchronous acknowledgement** (an `ASYNC` endpoint):
`POST /portfolio/api/cbs/acknowledgements/ingest/core-banking`, a canonical envelope `{source: CORE_BANKING, vendor,
idempotencyKey, payloadVersion: "helix.cbs.ack/1", payload: {endpointCode, deliveryId, idempotencyKey (the batch key),
status ACK | NACK, cbsReference, recordsAccepted, recordsRejected, errors[]}}`. The checks, in the order the code runs
them:

1. X-Actor missing 400; not an API client (a person, `system.*` or AI) 403 — nothing kept.
2. An empty body 400; over `helix.portfolio.cbs-delivery.max-ack-bytes` (256 KB) 413 `PAYLOAD_TOO_LARGE` — nothing kept.
3. The `CBS_ENDPOINT` records read strictly: an outage 502, nothing kept.
4. The caller must be the `ackPrincipal` of SOME ASYNC endpoint, else 403 — nothing kept.
5. The raw bytes are stored in the DMS (subject `CbsAcknowledgement/<client>`) before anything of them is read; a
   quarantined one is 409 `CBS_ACK_QUARANTINED`, nothing read.
6. The envelope (JSON, source `CORE_BANKING`, `payloadVersion`, its own `idempotencyKey`) and the closed payload: 400
   (an unknown key included), the evidence kept.
7. The guard key `CBS_ACK/<endpointCode>/<envelope idempotencyKey>` over 200 characters: 400.
8. The caller must be the NAMED endpoint's own `ackPrincipal`: another endpoint's client is 403, the evidence kept.
9. Under the guard and then the row's lock: a replay is the prior result (`duplicate: true`); a delivery that does not
   exist or belongs to another endpoint is 404 `CBS_ACK_UNKNOWN_DELIVERY`; a terminal one 409
   `CBS_ACK_ALREADY_TERMINAL`; one never posted (PENDING / HELD with no attempt row) 409 `CBS_ACK_NOT_AWAITING`; a
   wrong echo 409 `CBS_ACK_KEY_MISMATCH` — nothing applied, the evidence kept.

An acknowledgement is applied to an `AWAITING_ACK` row, and equally to a PENDING / HELD row that has been posted at
least once: it may overtake the mark of its own `RECEIVED` answer, or follow a post that timed out here but reached the
CBS. The ACK / NACK goes through the status table above, is the delivery's next attempt row (no HTTP status, the verdict
as outcome, the sha256 of the bytes and the evidence document id, so `GET /deliveries/{id}` names the answer that
decided it while the bytes stay under `CbsAcknowledgement/<client>`), and stamps `CBS_ACK_INGESTED` (SYSTEM, subject
`CbsDelivery/<id>`, with the prior status and the attempt number). Lock order: `ingest` (the guard) then `cbs-delivery`.

**A batch the CBS took after Helix gave up on it.** When the last allowed attempt times out (`FAILED`) or is recorded
`OUTCOME_UNKNOWN` at `maxAttempts`, an acknowledgement that follows is refused 409 `CBS_ACK_ALREADY_TERMINAL` (kept as
evidence under `CbsAcknowledgement/<client>`), and a late answer on the post itself is kept but not applied, though
the CBS may have processed the batch. The remedy is a person's requeue (below): the same key and bytes are posted again,
and the CBS, de-duplicating on `Idempotency-Key`, answers for the batch it already holds.

Reads (`cbs-delivery-operate`: LOAN_OPS, CREDIT_ADMIN): `GET /portfolio/api/cbs/coverage?asOf=` (every endpoint ×
subscribed feed: NOT_CONFIGURED, ENDPOINT_INVALID, ENDPOINT_DISABLED, BEFORE_DELIVER_FROM, NOT_GENERATED,
NOT_YET_ENQUEUED, or the row's status — never a silent drop), `GET /portfolio/api/cbs/deliveries[?status=&endpoint=]`
and `/{id}` (attempt history — `IN_FLIGHT`, each answer's outcome, `OUTCOME_UNKNOWN`, the acknowledgement rows — and
evidence document ids, plus `lateAnswers` when an answer came after its attempt was recorded `OUTCOME_UNKNOWN`). `POST /portfolio/api/cbs/deliveries/{id}/requeue {reason}`: a named person holding
`cbs-delivery-operate` (X-Actor 400, a SERVICE / AI principal 403), from REFUSED / FAILED / ANSWER_QUARANTINED, or an
`AWAITING_ACK` row past its acknowledgement deadline (else 409 `CBS_DELIVERY_NOT_REQUEUEABLE`); the attempt count and
the deadline reset, every earlier attempt is kept, the act is audited HUMAN with the status (and missed deadline) it came
from, and the next pass posts the same key and bytes again. There is no "close" act: an overdue row stays visible
(`ackOverdue`) until the CBS acknowledges it or a person requeues it. Nothing on this path writes an
exposure, ECL row, limit, collateral, export batch or status (`e2e_cbs_writeback`).

#### 2f-F. Charge filings → the central registry of security interests and the companies registry (U4 lane a)

**What travels.** One filing of a charge the bank holds over a deal's collateral: `POST` of a `helix.charge-filing/1`
JSON document to a governed registry endpoint (the registry itself, or the bank's filing relay), one filing per
(deal, collateral, registry kind, filing kind). Registry kinds: `SECURITY_INTEREST_REGISTRY`, `COMPANIES_REGISTRY`.
Filing kind: `CREATION` only (modification and satisfaction are not built; a record naming them is 400
`FILING_KIND_NOT_BUILT`).

**Two keys before any byte leaves**, each maker-checker: an APPROVED, `enabled` `FILING_ENDPOINT/<CODE>` record
(helix-common `FilingEndpointPolicy`, closed schema at submit, bulk and approval and again on every read: `endpoint`
https, or http only to loopback; `host` = the endpoint's host; `registryKind`; `jurisdictions` (at least one);
`filingKinds` ⊆ {CREATION}; `enabled`; `ackMode` SYNC only (`FILING_ACK_MODE_NOT_BUILT`); `timeoutMs` 500–30000,
`maxAttempts` 1–50, `backoffBaseSeconds` 5–3600 doubling; `filerReference`, `purpose`, `owner`; any other key — a
credential included — is 400) AND its exact host on the **FILING egress channel** (`HELIX_FILING_EGRESS_ALLOWED_HOSTS`,
loopback by default, or an ACTIVE `LLM_EGRESS_ALLOWLIST` record naming `FILING`; a DATA or CBS approval never opens it).
A FILING_ENDPOINT is ONE global record: a jurisdiction on the record (or two ACTIVE lines of one code) reads
`RECORD_AMBIGUOUS` and holds every filing it might cover. No record ships: delivery is OFF. Helix holds no registry
credential, certificate or key; the registry or relay authenticates Helix at the network layer.

**Prepare and approve (people).** `POST /decision/api/charge-filings {applicationRef, collateralId, registryKind,
chargeCreatedOn, securedAmount, currency, instrumentDocumentId}` by a person holding `charge-filing-prepare` (CAD_OPS,
CREDIT_OPS): the deal's binding approval of record and an open CAD case are required (409
`CHARGE_FILING_DECISION_NOT_APPROVED` / `CHARGE_FILING_CAD_NOT_OPEN`), a withdrawn application is 409, the instrument
must be a served document of the deal in decision's DMS, one live filing per charge (409 `CHARGE_FILING_EXISTS`,
`KeyedLock("charge-filing", …)` + `uq_charge_filing_live`). An e-signed instrument, which the e-sign adapter stores as
`EsignSigned` under its e-sign request rather than under the deal, counts as the deal's only when that request is
COMPLETED, recorded this very document as its signed artefact, and its generated document and execution package both
name the deal (otherwise 409 `CHARGE_FILING_INSTRUMENT_NOT_THE_DEALS`); once the provider has re-delivered a different
outcome for that request (`redeliveryDiffers`, the status left COMPLETED) its artefact backs no filing, at prepare or at
approval (409 `CHARGE_FILING_INSTRUMENT_SIGNATURE_DISPUTED`, naming the request). Origination, counterparty-service and the rules are read
strictly (502, nothing written). The payload is stored in the DMS and pinned by sha256. Approve by a DIFFERENT person
holding `charge-filing-approve` (CAD_HEAD, CREDIT_ADMIN, LEGAL), which re-reads every quoted fact (409
`CHARGE_FILING_INPUTS_MOVED`), the instrument (`CHARGE_FILING_INSTRUMENT_NOT_SERVED`) and the payload's bytes → QUEUED.
Reject (an approver, never the preparer) and withdraw (the preparer) end a PREPARED filing.

**`helix.charge-filing/1`** (fixed key order; a field is ABSENT when its owner does not state it, never invented):
`contract`, `filingKey` (= the filing's random reference, also the `Idempotency-Key`), `registryKind`, `filingKind`,
`jurisdiction`, `filerReference` (when an endpoint resolves at prepare), `chargor {counterpartyRef, legalName,
legalForm, registrationIdentifier}`, `asset {collateralId, collateralType, description, location, registryAssetId,
chargeRanking}`, `charge {createdOn, securedAmount (a plain decimal string), currency, instrument {documentId,
sha256}}`, `applicationRef`. Headers: `Idempotency-Key`, `X-Helix-Contract`, `X-Helix-Payload-Sha256`,
`X-Helix-Endpoint`, `X-Helix-Filing-Reference`. Redirects are never followed.

**`helix.charge-filing.ack/1`** (the synchronous answer): `{contract, filingKey, status: REGISTERED | REJECTED |
RECEIVED, registryReference, registeredOn, errors[{code}]}`. Every answer is stored in the DMS before it is parsed
(quarantined = `ANSWER_QUARANTINED`, nothing read).

| Answer | Status | Retried |
|---|---|---|
| REGISTERED with a reference (`[A-Za-z0-9._/:-]{1,200}`) and a date on or after the creation date and no later than the day after the server's date (one day of time-zone slack) | REGISTERED (terminal; the work item closed) | — |
| REJECTED | REJECTED_BY_REGISTRY (terminal; only coded errors `[A-Z0-9_]{1,60}` kept, never message text) | no; a corrected filing is prepared |
| RECEIVED on a SYNC endpoint, another filing key, no reference, non-JSON, unknown status, oversized | PENDING (`RECEIVED_UNDER_SYNC`, `CHARGE_FILING_ACK_KEY_MISMATCH`, `UNREADABLE_ANSWER`, `ANSWER_TOO_LARGE`) | yes, to `maxAttempts`, then FAILED |
| 5xx, timeout, connection refused | PENDING | yes, then FAILED |
| 3xx / 4xx | REFUSED (`FILING_REDIRECT_NOT_FOLLOWED` / `HTTP_4xx`) | only by a person's requeue |
| an answer the document integrity check quarantines | ANSWER_QUARANTINED (stored as evidence, nothing of it read) | only by a person's requeue (`charge-filing-operate`) |
| the answer could not be stored as evidence | PENDING (`EVIDENCE_NOT_STORED`, nothing of it read) | yes, to `maxAttempts`, then FAILED |
| (before a post) the payload document no longer matches its pinned sha256 | PAYLOAD_CHANGED (terminal, the live key released, nothing sent) | no; a corrected filing is a new one |

The `charge-filing-sweep` reads the records strictly (an outage is `CHARGE_FILING_REGISTRY_UNAVAILABLE`, nothing sent),
re-resolves the endpoint on every claim (`NO_ENDPOINT`, `ENDPOINT_AMBIGUOUS`, `ENDPOINT_DISABLED`, `RECORD_INVALID`,
`RECORD_AMBIGUOUS`, `FILING_EGRESS_REFUSED` hold it; a filing is pinned to the endpoint of its first post), writes the
attempt `IN_FLIGHT` with a lease and posts with no transaction open; a post whose answer was never recorded is
`OUTCOME_UNKNOWN` after the lease and posted again with the same key and bytes; a late answer is kept and surfaced
(`lateAnswers`, `CHARGE_FILING_LATE_ANSWER`), never applied. `POST …/{ref}/requeue {reason}` by a person holding
`charge-filing-operate` (CAD_OPS, CAD_HEAD, CREDIT_ADMIN) from REFUSED / FAILED / ANSWER_QUARANTINED.

**The deadline** is governed: `CHARGE_FILING_RULE/<KEY>` (helix-common `ChargeFilingRulePolicy`, maker-checker:
registry kind, jurisdictions, filing kind, `daysFromCreation` 1–365, chargor legal forms, optional collateral types,
source, owner). One matching rule gives the due date (`RULE`); none is `DEADLINE_NOT_GOVERNED` (no due date, no work
item); two are `RULE_AMBIGUOUS` (never the shorter). A record that decides nothing (on a jurisdiction, sharing its key
with another ACTIVE record, or failing its schema) but says it covers the filing refuses prepare and approve with 409
`CHARGE_FILING_RULE_NOT_USABLE` naming it: fix or retire the record. No rule ships. A governed due date opens one `CHARGE_FILING_DUE`
work item in `cad.queue`, closed when the charge is registered or a corrected filing supersedes it. Coverage
(`GET /decision/api/charge-filings/coverage?applicationRef=`) states ON_TIME / OVERDUE / REGISTERED_ON_TIME /
REGISTERED_LATE / DEADLINE_NOT_GOVERNED / RULE_AMBIGUOUS / SUPERSEDED (a filing that is not the latest of its charge,
whose deadline the later filing carries) per filing; OVERDUE is noticed once
(`CHARGE_FILING_OVERDUE`), each failure state once (`CHARGE_FILING_FAILED`), to CAD_OPS and CREDIT_ADMIN, with no
applicant leg. `GET …/required/{applicationRef}` lists every collateral a rule covers and the latest filing's state.

Nothing on this path writes a collateral, perfection status, CAD item, decision, limit, exposure or figure of record
(`e2e_charge_filing`).

### Wired adapter: Auto-scoring PD calibration → config-service

Auto-scoring (`modules/autoscoring`, :8093) is the bank's own rating-model workbench: it AUTHORS and
versions a model's grade → PD calibration. config-service is the only place a calibration can become
live, and only as a dual-signed RATING_PD_MAP. risk-service stays the only engine.

- **Pull, server-to-server, read-only.** `POST /config/api/rulepacks/import/autoscoring`
  `{modelCode, revisionId, gradeMap, jurisdiction, expectedRevisionHash?, effectiveFrom?, code?, rationale?}`
  with a named `X-Actor`. config-service reads `GET /api/models/{code}/config/{id}/cps-calibration`
  (RestClient, HTTP/1.1, connect 3 s / read 15 s, `helix.autoscoring.base-url`) with the importer's
  X-Actor and no role header, so the module applies its default analyst role. The browser never posts a PD.
- **Verified by re-fetching, never recomputed.** The package is read twice and both reads must describe
  the same calibration (`AutoscoringCalibrationConnector.sameContent`); a different answer is a 502. The
  importer's `expectedRevisionHash` must match (409 otherwise).
- **Source-side refusals (409).** Not published, superseded (saying whether the PDs actually moved), a
  scale without PDs (an SME model; `publishes_pd` false is served truthfully and refused here), a PD
  outside (0, 1], an empty scale. A malformed package is a 502.
- **The grade map is the human's.** An explicit, total CPS-grade → source-grade map, many-to-one allowed
  (CCC/CC/C → CORP_V1 `C`) and disclosed; equal names are never an implicit mapping. The derived pack
  must pass `PdCalibrationValidator` (400).
- **Idempotent** on `model:revisionId:revisionHash@jurisdiction/base-vHEAD/map-<sha8>` through
  `IngestionGuard` (`ingestion_records`, unique on source + key). An exact replay returns the existing
  draft (`duplicate=true`, no write, no audit); a corrected map is a new draft; the stale guard lets only
  one activate.
- **Draft-only landing.** An INACTIVE, UNSIGNED RATING_PD_MAP draft whose payload keeps the flat
  grade → PD shape and adds `calibration {source:'AUTOSCORING', modelCode, revisionId, revision,
  revisionHash, calibrationHash, gradeMap, sourceGrades, entityTypes, importedBy, importedAt,
  upstreamAuthors:[created_by, published_by], idempotencyKey}`. The response carries the structured diff
  vs the active pack, the warnings (jurisdiction-wide reach, collapsed grades, unused source grades) and
  the canonical `Ingestion.Result`.
- **Sign-off re-verifies the source.** Every sign-off of an inactive imported pack re-fetches the
  revision (outside the transaction) and refuses 409 if it was superseded or its hash changed, 502 if the
  module is unreachable. Identity, SoD and role refusals come first, so a role-less signer is 403 even
  while the module is down.
- **Offline fallback.** With the module down (or too old to serve the route) every import read answers
  502 and names the hand path: a RATING_PD_MAP authored by hand on Rule Packs, which passes the same
  validator and dual sign-off and is labelled `calibrationSource: HAND_AUTHORED` (with `moduleAvailable`)
  on the trail. Nothing is written by a refused or failed import. Docker compose ships no module
  container, so there the import is always the 502.
- **Trail.** RULEPACK_DRAFTED / RULEPACK_PREVIEW_ACKNOWLEDGED / RULEPACK_SIGNOFF are HUMAN,
  RULEPACK_ACTIVATED is SYSTEM. Nothing on this path is AI.

### 2g. A commodity broker → decision (Theme T)

A Murabaha is a sale: the bank BUYS a commodity and SELLS it to the customer at cost plus a disclosed profit, paid on
deferred terms. The bank may sell only what it owns, so Helix records the purchase, the broker's confirmation that
ownership passed to the bank, and the sale, in that order, and the money waits for the sale.

**Helix only pulls.** There is no inbound door: a person asks Helix to send an order and, later, to fetch its
confirmations (`decision-service` `/api/commodity-murabaha/**`). An inbound confirmation door and a confirmation sweep
are follow-ups.

**Two keys, each maker-checker.**
- The broker's `COMMODITY_BROKER/<code>` record: `{name, approved, baseUrl, host, buyerId, jurisdictions[],
  commodities[], currencies[], contract: "helix.commodity-broker/1", licence, illustrative}`. config-service's
  `IslamicFacilityMasterValidator` refuses it (400, every problem named) at submit and at approval: `host` must be the
  base URL's exact host, the URL https (plain http only on loopback) with no credential, query or fragment, the three
  lists non-empty (jurisdictions known profiles), and no secret-shaped key anywhere. **Nothing is seeded.**
- The broker's host on the `BROKER` egress channel: an `LLM_EGRESS_ALLOWLIST` record naming `BROKER`, or the boot list
  `helix.llm.egress.broker-allowed-hosts` (`HELIX_BROKER_EGRESS_ALLOWED_HOSTS`, loopback by default).

A refusal before any byte leaves is a 409 and an audit event: `COMMODITY_BROKER_NOT_APPROVED`,
`COMMODITY_BROKER_OUT_OF_SCOPE` (jurisdiction, commodity or currency), `COMMODITY_BROKER_EGRESS_REFUSED`
(`BROKER_EGRESS_REFUSED`). The registry is read strictly (502). The client is `HelixRestClients`
`decision.commodity-broker`: connect 3 s, the whole exchange 10 s, no redirect followed, at most 256 KiB read. No
credential is sent (broker authentication is an open question; a real key would be the deployment's network secret).

**The contract `helix.commodity-broker/1`.**
- `POST {baseUrl}/orders {contract, clientOrderId, commodity, amount, currency, buyerId}` →
  `{brokerOrderRef, status ACCEPTED | REJECTED, reason}`. `clientOrderId` is the idempotency key
  `COMMODITY/<broker>/<ref>/<facilityRef>/<tradeNo>`: a re-send is the same order. `buyerId` is the broker record's
  when the purchase is ordered, recorded with the trade (`ordered_buyer_id`, decision V99.8.312) and sent unchanged by
  every re-send, whatever the record says since.
- `GET {baseUrl}/orders/{brokerOrderRef}` → `{brokerOrderRef, clientOrderId, confirmations: [{type
  PURCHASE_CONFIRMED | OWNERSHIP_TRANSFERRED, at, commodity, quantity, unit, price, currency, certificateRef, owner}]}`.
  An OWNERSHIP_TRANSFERRED confirmation's `owner` is the order's `buyerId` (the one recorded with the trade; a trade
  ordered before V99.8.312 recorded none and is compared with the broker record as it stands), and its `quantity` and
  `unit` are the PURCHASE_CONFIRMED ones: ownership of the whole purchase passed to the bank.

**What Helix does with an answer.**
- Every answer's exact bytes go into decision-service's DMS first (E1, subject `CommodityTrade/<id>`), the order's
  answer and the confirmations alike, and are parsed only when served. A quarantined order answer is read for nothing:
  the trade is SEND_FAILED with the evidence on the step and the audit event `COMMODITY_EVIDENCE_QUARANTINED` (409); a
  quarantined confirmations answer lands nothing (409 `COMMODITY_EVIDENCE_QUARANTINED`). The ORDER_ACCEPTED /
  ORDER_REJECTED step carries the answer's document id and sha256.
- An order answer that arrives after the trade moved on (a cancel committed while the order was in flight) is recorded,
  not applied: an `ORDER_ANSWER_NOT_APPLIED` step with the broker's status, its order reference and the evidence, and
  the audit event `COMMODITY_ORDER_ANSWER_NOT_APPLIED`; the trade keeps its status. Only a true duplicate (the same
  answer already recorded) is a no-op. The caller is never told to re-send such a trade: a usable late answer is
  answered with the trade view (200, as before), a quarantined or unusable one with 409
  `COMMODITY_ORDER_ANSWER_NOT_APPLIED` naming the status the trade keeps, and no answer at all with 502
  `COMMODITY_BROKER_UNAVAILABLE` saying the trade moved and is not re-sent.
- Each confirmation lands once through the canonical connector and `IngestionGuard` (`SourceSystem.COMMODITY_BROKER`,
  key `COMMODITY/<broker>/<brokerOrderRef>/<type>`). An identical re-delivery is a replay. A differing one, or a
  confirmation whose commodity, price or currency is not the order's, is recorded as `CONFIRMATION_DIFFERS`, applies
  nothing and freezes the trade. An OWNERSHIP_TRANSFERRED naming an owner other than the order's `buyerId`, or a
  quantity / unit other than the landed purchase's, is `CONFIRMATION_DIFFERS` too. Ownership lands only after the
  purchase is confirmed: the purchase is landed first whatever the answer's order, and an ownership with no purchase
  confirmed waits (NOT_LANDED, it lands on a later fetch).
- The trade is `commodity_trades` + the append-only `commodity_trade_steps` (decision V99.8.310): who, the server's
  time, the broker's stated time, the figures, the evidence document and its sha256, the ingestion key.

**The sequence and its gates** (X-Actor 400 on every act; each a person).
1. Purchase (`commodity-murabaha-trade`, TREASURY_OPS; never the RM of record): a MURABAHA facility (strict
   classification), an APPROVE / CONDITIONAL_APPROVE decision of record, an APPROVED Sharia verdict, a COMPLETED CAD
   checklist, no open trade on the facility (`MURABAHA_FACILITY_REQUIRED`, `MURABAHA_NOT_SANCTIONED`, the verdict's
   code, `MURABAHA_CAD_NOT_COMPLETE`, `MURABAHA_TRADE_OPEN`). The amount is the facility amount of record: under the
   trade lock the purchase refuses a facility with a PROPOSED amendment (`MURABAHA_AMENDMENT_PENDING`) and re-reads the
   amount (`MURABAHA_AMOUNT_MOVED`), and an amendment's approval and reject take the same lock before they read the
   amendment, so a purchase and an amendment decision never interleave.
   A re-send of an undelivered order re-runs the Murabaha classification, the decision of record, the Sharia approval
   and the completed CAD checklist; a refusal sends nothing, is audited (`COMMODITY_RESEND_REFUSED`) and names the
   cancel. It does not repeat the two amendment checks: while the trade is live no amendment of the facility can be
   APPROVED (refused under the commodity-trade key, `MURABAHA_TRADE_EXISTS`), so the amount the order names cannot
   move. (A proposal racing a purchase on PostgreSQL can still be recorded beside a live trade; its approval is
   refused.)
2. Confirmations (the same action).
3. Sale (`commodity-murabaha-sell`, CREDIT_OPS / CAD_OPS; never the purchase's initiator or the RM of record): only after
   OWNERSHIP_TRANSFERRED stated at or before now, never on a frozen trade, under an APPROVED verdict, at the accepted
   price of record's `deferredSalePrice` whose cost is the confirmed purchase price, on a served DMS document of the
   application stored after ownership was recorded (`MURABAHA_OWNERSHIP_NOT_CONFIRMED`,
   `MURABAHA_CONFIRMATION_DIFFERS`, `MURABAHA_SALE_PRICE_NOT_STATED`, `MURABAHA_COST_MISMATCH`,
   `MURABAHA_ACCEPTANCE_NOT_SERVED`, `MURABAHA_ACCEPTANCE_PRECEDES_OWNERSHIP`).
4. Cancel (a reason), before ownership only (`MURABAHA_CANCEL_AFTER_OWNERSHIP`). Helix does not tell the broker.

**The money.** CAD limit release and a drawdown release of an ISLAMIC deal need an APPROVED verdict, and a MURABAHA
facility needs its sale (`MURABAHA_SALE_NOT_COMPLETED`, naming the facilities). A conventional deal is unchanged. A
product processor's direct UTILISE at limit-service is not covered: the BH-CBB content recommends the EXPOSURE_LIMITS pack's
`release_required_for_utilisation: true`, and the question is the owner's.

**The stub.** `scripts/commodity_broker_stub.py` (an OS-assigned port) speaks the contract with modes normal, reject,
differ, no_ownership, future_ownership, wrong_amount, wrong_owner, partial_ownership, ownership_only, ownership_first,
duplicate, fine, slow, delay, redirect, eicar, eicar_order and down. Nothing in it is a real broker's
data. Suite: `e2e_commodity_murabaha`.

### 2h. A UDIN verification relay → document integrity (U2c)

A chartered accountant's certificate carries a UDIN (18 characters: the two-digit year, the six-digit membership
number, ten more). The document integrity check (helix-common `CertificateCheck`, run on every stored document in the
store's transaction) reads a UDIN only beside its label, settles a membership mismatch and a future year locally, and
asks the configured verifier about the rest. `helix.dms.udin.provider=http` (helix-common `HttpCertificateVerifier`)
asks an internal RELAY; a bank's own `CertificateVerifier` bean, when present, is used instead.

**The two keys.**
1. **The provider configuration:** `helix.dms.udin.provider=http` (`HELIX_DMS_UDIN_PROVIDER`), the relay's URL
   `helix.dms.udin.http-url` (`HELIX_DMS_UDIN_HTTP_URL`; empty = every UDIN NOT VERIFIED, no call) and the per-document
   budget `helix.dms.udin.timeout-ms` (`HELIX_DMS_UDIN_TIMEOUT_MS`, 5000).
2. **The relay's exact host on the SCAN egress channel** (`HELIX_SCAN_EGRESS_ALLOWED_HOSTS`, loopback by default, or an
   approved `LLM_EGRESS_ALLOWLIST` record naming `SCAN`; a DATA approval never opens it). It is checked before any byte
   leaves, ONCE per document (before its first lookup); a refusal makes every UDIN of the document NOT VERIFIED with no
   call and is audited once, `UDIN_EGRESS_REFUSED` (engine, subject `AiSafety/<host>`, `bytesSent 0`).

**The wire.**

```
POST <helix.dms.udin.http-url>
Content-Type: application/json

{"udin": "25123456ABCDE00001", "membershipNumber": "123456"}
```

Nothing else is sent: never the document's bytes, text, file name or subject, and no credential header (how an
internal relay authenticates its caller is an open question, U2c handoff §8). Only an HTTP 200 whose body (at most
4 KB) is `{"status": "VERIFIED"}` or `{"status": "NOT_FOUND"}` settles the UDIN (`UDIN_VERIFIED` INFO /
`UDIN_NOT_FOUND` WARN). Anything else is `UDIN_NOT_VERIFIED` with one of the verifier's own sentences: another status
(another 2xx, a 3xx — redirects are never followed — 4xx, 5xx), a malformed, oversize or unknown answer, an object
followed by more text, an object naming a key twice (`{"status":"NOT_FOUND","status":"VERIFIED"}` is never read
last-wins: "the UDIN verifier's answer named a key twice"), a timeout. The relay's own error text is never quoted. The client is `common.udin-verifier` (JDK transport, no proxy, connect at most
2 s); the deadline covers the headers AND the body.

**The budget.** At most five UDINs are read per document, and their lookups share ONE budget equal to the resolved read
timeout, taken when the document's check starts: the egress check's own time is spent from it, and each request's
deadline is what is left when it is built. A UDIN left when it is spent is NOT VERIFIED ("the per-document verification
time was spent") with no call. A bank's own bean is not budgeted by Helix.

**Evidence.** Each finding names `verifierProvider` HTTP and `verifierHost` (the host only, never the path or query);
`GET /<svc>/api/documents/integrity/providers` states the provider and the host. A document quarantined NOT_SCANNED
(fail closed) is still checked, so its UDINs reach the relay (U2c handoff §7). A signature-matched document is not.

**The stub.** `scripts/udin_stub.py` (an OS-assigned port) speaks the contract with modes verified, not_found, error500,
nocontent, unknown, malformed, trailing (an object followed by more text), duplicate (an object naming `status` twice),
oversize, redirect, slow and slowbody. It is not the ICAI service. Suite: `e2e_udin_verification`.

### 2i. An e-sign / e-stamp provider → document execution (U4 lane b; e-stamp not built)

**Ships OFF.** `ESIGN_POLICY/DEFAULT` is seeded global, illustrative and `enabled: false`, and no `ESIGN_PROVIDER` is
seeded. Enabling e-sign waits for the bank's legal review of the signing method and the provider's licence. While it
is off every request is 409 `ESIGN_DISABLED` and the readiness read
(`GET /decision/api/esign/readiness/{generatedDocumentId}`) says `legalReviewRequired: true`. e-stamp is NOT built in
this release: the policy refuses `stamp.enabled: true` and any `stampBeforeSign` (400).

**The two keys**, each maker-checker:
1. **An APPROVED `ESIGN_PROVIDER/<CODE>` record** (helix-common `EsignProviderPolicy`, closed, run in
   `MasterController.gate()` at submit, bulk and approval and again on every read). It holds `contract`
   `helix.esign/1`, an https `baseUrl` (plain http only to loopback), `host` (exactly the URL's host), the
   `licenceReference` and `licenceExpiry` (an expired licence is 409 `ESIGN_PROVIDER_LICENCE_EXPIRED`),
   `capabilities` (`ESIGN`) and `methods` (`REMOTE_ONE_TIME_CODE`, `CERTIFICATE_TOKEN`). A secret-looking key is refused
   anywhere: a credential never sits in a master.
2. **The provider's exact host on the ESIGN egress channel** (`HELIX_ESIGN_EGRESS_ALLOWED_HOSTS` /
   `helix.llm.egress.esign-allowed-hosts`, loopback by default, or an approved `LLM_EGRESS_ALLOWLIST` record naming
   `ESIGN`; another channel's approval never opens it). An unlisted host is refused before any byte leaves
   (409 `ESIGN_PROVIDER_EGRESS_REFUSED`, audited `ESIGN_EGRESS_REFUSED`), and checked again before every exchange.

**Who and what.** A request is a named PERSON holding `esign-request` (CAD_OPS, CAD_HEAD, CREDIT_ADMIN; a SERVICE or AI
principal is 403), naming an execution document whose generated document is CONFIRMED or ISSUED, of a template the
policy lists, with 1 to `maxSigners` unsigned signatories each with a side, by a method both the policy and the
provider allow. One open request per document; a document signed once is not sent again (409 `ESIGN_ALREADY_SIGNED`);
an open request blocks the document's withdrawal (409 `ESIGN_REQUEST_OPEN`). A signatory name holding a run of 12 or
more digits is never sent (409).

**The wire** (no transaction is open while it runs; redirects are never followed; connect 3 s, exchange 10 s):

```
POST <baseUrl>/envelopes                Idempotency-Key: <requestRef>
{"contract": "helix.esign/1", "requestRef": "17",
 "document": {"filename", "contentType", "sha256": "<base64 sha256>", "bytesBase64"},
 "signers": [{"seq": 1, "name", "side": "INTERNAL|CUSTOMER", "method"}], "licenceReference"}
-> {"contract", "requestRef", "envelopeRef", "status": "ACCEPTED|REJECTED", "reason"?}

GET  <baseUrl>/envelopes/{envelopeRef}
-> {"contract", "requestRef", "envelopeRef", "status": "PENDING|COMPLETED|DECLINED|EXPIRED",
    "documentSha256", "artefactSha256"?, "completedAt"?,
    "signers": [{"seq", "name", "side", "method", "signedAt", "providerSignerRef"}]}

GET  <baseUrl>/envelopes/{envelopeRef}/artefact   -> the signed PDF
POST <baseUrl>/envelopes/{envelopeRef}/cancel      Idempotency-Key: <requestRef>
                                         {"contract", "requestRef", "envelopeRef"}
-> {"contract", "requestRef", "envelopeRef", "status": "CANCELLED"}   (closed, every key required)
```

The cancel carries the send's key, so a provider must de-duplicate per operation (create and cancel); one that
de-duplicates on the key alone replays the creation answer, and every cancel then reads ANSWER_INVALID.

Every digest is the base64 of the 32-byte sha256. The signing copy is the generated document's HTML, stored in the DMS
(subject `EsignSource`) before it is sent and re-checked against its pin on a re-send.

**Every answer**, in order: over `maxAnswerBytes` is refused; a 3xx is not followed; one holding a run of 12 or more
digits is refused before a byte is stored (`ESIGN_ANSWER_REFUSED`, its sha and status only); the rest is stored in the
DMS as evidence (subject `EsignEvidence`), refused for nothing if quarantined, then parsed strictly (a duplicated key
refused) against the closed key sets. A 4xx to the send is REJECTED (terminal); an unanswered send is SEND_FAILED,
re-sent by a person under the same Idempotency-Key (a PENDING_SEND older than `helix.esign.send-in-doubt-seconds`,
120, is re-sendable too), FAILED at `maxAttempts`.

**Landing.** A COMPLETED answer lands only when its `documentSha256` is the signing copy's and its signers are the
pinned signatories (seq, name folded for case and spacing, side, method; hashed canonically) — otherwise the request
is FROZEN (`ESIGN_DOCUMENT_HASH_MISMATCH` / `ESIGN_SIGNER_MISMATCH`). The artefact must start `%PDF-` and hash to the
stated `artefactSha256` (at most `maxArtefactBytes`, ceiling 20 MB); it is stored in the DMS (subject `EsignSigned`)
and lands once through `IngestionGuard` (source `ESIGN_PROVIDER`); a quarantined artefact holds the request
ARTEFACT_QUARANTINED. A re-delivery after COMPLETED that differs is flagged `redeliveryDiffers` and audited, never
applied. A generated document whose state moved under a request (withdrawn, re-generated) ends the request
SOURCE_WITHDRAWN / FROZEN. Cancel (a reason of at least 10 characters, never a run of 12 or more digits) marks the
request CANCELLED first, then tells the provider, only while the policy is enabled. The CANCEL step says what the
provider answered: PROVIDER_TOLD only for a 2xx of the closed cancel shape naming this request and envelope;
PROVIDER_REFUSED for a 4xx; PROVIDER_NOT_TOLD for a 5xx, an unanswered call, a lane switched off or a provider no
longer callable; ANSWER_INVALID for another 2xx; the screen's own outcomes otherwise. A CANCELLED request holding an
envelope the provider was not told of is cancelled again by a person (`ESIGN_CANCEL_RETRIED`; the first cancel's reason,
person and time kept); once told, another cancel is 409 `ESIGN_NOT_CANCELLABLE`. The `esign-refresh-sweep` refreshes ACCEPTED and ARTEFACT_QUARANTINED requests and does nothing while the
policy is off.

**What it does not do.** It never edits the generated document, never marks a signatory signed, never moves an
execution document's status, and never writes a figure, decision or status. Applying a landed signature to the
execution record is a follow-up (U4 lane b handoff).

**The stub.** `scripts/esign_provider_stub.py` (an OS-assigned port) speaks `helix.esign/1` with a synthetic signed
PDF and no real certificate. It is no real provider. Suite: `e2e_esign_estamp`.

### Outbound read: Power BI (and any BI tool) → governed report datasets (`portfolio-service`, Theme M)

A BI tool reads the same governed datasets the Ad-hoc Reports screen runs over, as JSON, through a read-only
principal: `powerbi.reader` under PERMISSIVE or behind the bank's identity provider (oidc / ldap), a registered API
client under ENFORCED with Helix's own sign-in. There is **no write path**: nothing a BI tool sends can change a
record.

- **Principal.** `powerbi.reader`, seeded as an `ACTOR_ROLE` record (config `ReportingSeeder`, maker-checker like any
  other) with role `REPORT_READER_SERVICE` and **declared `principalKind: SERVICE`** — it is never a person, so every
  person-only gate (decide, sign-off, approve, run-now) refuses it 403 `forbiddenAutonomy`. The platform's own
  internal reader is `system.report-reader` (same role, same kind); portfolio-service uses it to read the owners'
  source APIs. Neither has a login: no password is seeded for them.
- **Read.** `GET /portfolio/api/reports/datasets` lists every dataset with its fields (type, role, the money
  field's currency field), whether it is scoped and the owner read(s) it quotes. `GET
  /portfolio/api/reports/datasets/{key}/rows` returns `{dataset, label, scope, sources, fields, rowCount, rows,
  warnings, provenance: DETERMINISTIC}` — one JSON object per row, capped at `helix.reports.max-rows`. A missing
  X-Actor is 400; a reader holding none of `report-dataset-bankwide`, `report-dataset-own-unit` or `report-dataset-own-book` is 403 (an RM
  gets only their own book — counterparties whose `rmId` they are, read live — and the response says
  `scope: OWN_BOOK`). A unit scope (`report-dataset-own-unit`, `docs/UNIT-SCOPED-READS.md`) is a person's read, so
  `powerbi.reader`, a SERVICE principal, never reads one. Every read is audited `REPORT_DATASET_READ` with the actor and scope.
- **Datasets (Theme M + H.8).** `PIPELINE`, `TASKS_SLA`, `USERS_SLA`, `COLLATERAL_VALIDITY`, `MER`, `DECISIONS`,
  `COMPLIANCE_RULE_EVENTS`, `AUTO_DECISIONS`, plus the earlier `EXPOSURE_BOOK` and siblings. Each reads its OWNER's
  API (origination, workflow, decision, counterparty, the services' audit trails) — never another service's tables —
  and an owner that cannot be read is a 502 naming it, never zero rows. Each `AUTO_DECISIONS` row states its automated
  decision's H.4 overrides and appeals: `NOT_APPLICABLE` when the row recorded no automated decision (a REFER, a
  SHADOW), `none`, or the reversals' statuses oldest first; `overrideCount` / `appealCount` leave out `ROUTE_FAILED`
  (its route was refused, so the decline stands) and are null when not applicable, never 0. `DECISIONS` carries
  `supersedesDecisionId` / `autoReversalId` and `superseded` (`YES` for an AUTOMATED decline a later row names, the rule
  origination's status of record applies), so a BI decline count can leave out a decline that is no longer binding.
- **Money.** A money field names its currency field. A report that sums money across two currencies returns null
  ("Not stated") with `currencies: {field: MIXED}` and a warning; put the currency in the dimensions to get one total
  per currency (`PER_ROW`). The BI tool must not add two currencies either.
- **Read-only guard.** `ReadOnlyPrincipalGuard` (helix-common, every Helix service) refuses any non-GET / HEAD /
  OPTIONS request whose X-Actor is a name on `helix.reports.read-only-principals` (default `powerbi.reader,
  system.report-reader,system.user-admin`) or holds `REPORT_READER_SERVICE`: 403 `READ_ONLY_PRINCIPAL`, before the
  controller runs.
  The role half needs the service's role directory. config-service has none (it sets no
  `helix.config-service.base-url`), so only the name list applies there. The built-in modules (`/aicam`,
  `/finextract`, `/autoscoring`) do not run the guard at all.
- **Authentication.** Under the gateway's PERMISSIVE posture the X-Actor header is enough (demo / e2e only). Under
  ENFORCED every request needs a bearer and the gateway overwrites X-Actor with the token's subject. With Helix's own
  sign-in (`helix.security.mode` `none`) the gateway mints no token for `powerbi.reader`: it has no sign-in, and the
  client-credentials grant mints only for `apiclient.<id>` principals. **Under ENFORCED the BI connector is then a
  registered API client** (`docs/API-PLATFORM.md` §6), set up with two governed records and no code or configuration
  change:
  1. An `API_CLIENT` record `<id>` (Master Data, proposed by one person holding ACCESS_ADMIN and approved by
     another): `owner` the person who will hold the secret, `scopes` exactly `GET /portfolio/api/reports/datasets`
     and `GET /portfolio/api/reports/datasets/*/rows`, `rateTier` `STANDARD`, an `expiresAt` within 366 days and a
     `purpose`.
  2. An `ACTOR_ROLE` record keyed `apiclient.<id>` (the same maker-checker): `roles: ["REPORT_READER_SERVICE"]`,
     `principalKind: SERVICE`. The role grants the rows read (`report-dataset-export`, read `BANKWIDE` through
     `report-dataset-bankwide`). Without it the rows read is 403. The role also marks the principal read-only on every
     service with a role directory. That excludes config-service and the built-in modules, where only the GET-only
     scopes and the name list below apply.
  3. The owner issues the secret once (`POST /config/api/api-clients/{id}/secret`, shown once, `Cache-Control:
     no-store`) and puts it in the BI tool's credential store.
  4. On each refresh the connector posts `grant_type=client_credentials` form-encoded to `POST /auth/token` with HTTP
     Basic `<id>:<secret>`, then sends `GET /portfolio/api/reports/datasets/{key}/rows` with `Authorization: Bearer
     <access_token>`. A token lives at most `LOGIN_POLICY.clientTokenSeconds` (900 s as shipped) and never past the
     client's expiry, so the connector fetches a new one per refresh. In Power Query that is two `Web.Contents`
     calls: the token POST, then the rows GET.

  What is refused:
  - **A write.** The gateway refuses it 403 `SCOPE_REFUSED` because the scopes are GET only, so it never reaches a
    service. If a scope were ever widened to a write, a service with a role directory still refuses it 403
    `READ_ONLY_PRINCIPAL` through the role. config-service does so only when `apiclient.<id>` is on its name list
    (below). The built-in modules have no such guard; only the scope protects them.
  - **Any other read outside the two scopes** (report definitions, audit, an owner's API): 403 `SCOPE_REFUSED`.
  - **The owners' raw source reads** (`/<svc>/api/report-sources/**`) and every other internal door: 403 at the
    gateway ("internal to the platform"). A scope that could reach one is refused 400 at registration.
  - **A person-only gate:** 403, because the client's principal kind is SERVICE.
  - **A revoked or expired client, or a token from before a secret rotation:** 401.

  For a second line of defence that holds on config-service too, and even while the role directory cannot be read,
  set `helix.reports.read-only-principals=powerbi.reader,system.report-reader,system.user-admin,apiclient.<id>` on every
  service. The property replaces the default list, so keep the three defaults in it. `e2e_client_credentials` §11 proves
  this path. Its widened-scope check runs on portfolio-service, which has a role directory.

  **Under `oidc` / `ldap` the API-client steps above do not apply.** `/auth/token` answers 409: the bank's identity
  provider issues the connector's token, and the gateway forwards it without applying client scopes or the
  internal-only list. The token's principal (`helix.security.principal-claim`, `preferred_username` by default, else
  `sub`) must then be read-only: on `helix.reports.read-only-principals`, or holding `REPORT_READER_SERVICE` in the
  role directory, as the seeded `powerbi.reader` is.
- **Scheduled sends.** A `REPORT_SCHEDULE` master record (maker-checker; `ReportScheduleValidator`: an ACTIVE
  `REPORT_DEFINITION`, cadence DAILY / WEEKLY / MONTHLY, 1–20 recipient ROLES each holding `report-run` — the
  ACTIVE `ACTION_ROLE/report-run` override, else the enum's set, read in-process and failing closed (503) — since the
  notice sends its readers to the saved report's run, which `report-run` gates; a role outside it is 400; plain-text
  title) is run by portfolio's `report-schedule-sweep` once per period. It records one `report_schedule_runs` row and ONE lifecycle
  notice (`REPORT_SCHEDULED_SEND`, worded by the `EMAIL_TEMPLATE` of that name) to the roles — the notice names the
  report and the period and carries **no rows and no figures**; the reader opens the report in Helix, under their
  own scope. `GET /portfolio/api/reports/schedule-runs[?schedule=]` lists the runs.

## Contract-only sources (schemas defined, adapters not yet wired)

`MARKET_DATA` has a canonical schema and the `Connector` contract in `helix-common`, ready to wire (it would feed
SA-CCR / CVA). `CREDIT_BUREAU`, `CORPORATE_REGISTRY` and `GST_TAX` are now reached through the external data hub
(§2d) against a contract stub; a real provider is the bank's to license, enter in the registry and approve.
