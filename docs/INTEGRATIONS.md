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

## Contract-only sources (schemas defined, adapters not yet wired)

`CREDIT_BUREAU`, `CORPORATE_REGISTRY`, `GST_TAX` and `MARKET_DATA` have canonical schemas and
the `Connector` contract in `helix-common`, ready to wire. A bureau adapter would enrich the
counterparty; a registry adapter would populate identity + the declared UBO structure; market
data would feed SA-CCR/CVA. None require core changes — each is a new `Connector` + a thin
ingestion service following the two reference adapters above.
