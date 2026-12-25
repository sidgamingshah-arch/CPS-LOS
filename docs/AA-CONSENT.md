# Account Aggregator consents

Week U3, lane d. An Account Aggregator (AA) statement is fetched **only inside a consent the bank has registered, while
that consent is live**, and only for what it covers. This page describes the register, the gate the external data hub
runs before an AA request leaves the bank, the answer check, the refusal codes, the personal data kept, and what is not
built. The connector contract is in `docs/INTEGRATIONS.md` §2d.

Everything here is synthetic as shipped: the policy is ILLUSTRATIVE and OFF, no Account Aggregator is connected, and the
suites run on a contract stub.

## 1. The policy

`AA_CONSENT_POLICY/DEFAULT` (Master Data, maker-checker; helix-common `AaConsentPolicy`, validated in
`MasterController.gate()` at submit, in a bulk and at approval). It is one global record.

| Key | Holds |
|---|---|
| `purposes` | `{code, label, processingPurpose}`: the purposes a consent may state, each serving a G3 `PROCESSING_PURPOSE` |
| `fiTypes` | `{code, label, landable}`: the FI types a consent may cover. Only `DEPOSIT` may be `landable` (the shipped connector lands a deposit-account statement only) |
| `accountTypes` | an answer's `accountType` → the FI type it is (shipped `CURRENT` / `SAVINGS` → `DEPOSIT`) |
| `fetchTypes`, `frequencyUnits` | `ONETIME` / `PERIODIC`; `DAY` / `MONTH` / `YEAR` |
| `maxFrequencyValue`, `maxValidityMonths`, `maxRangeMonths` | the caps (1–31, 1–60, 1–120; shipped 4, 12, 24) |
| `customerHandlePattern` | the anchored shape of a customer's AA handle |
| `active`, `illustrative` | shipped `false`, `true` |

With the policy OFF (as shipped), or with no valid record, every registration and every AA fetch is refused 409
`AA_CONSENT_POLICY_OFF` / `AA_CONSENT_POLICY_INVALID`; config-service unreachable is 502 `AA_CONSENT_UNREADABLE`.

## 2. The register and its lifecycle

`/counterparty/api/aa-consents` (counterparty-service, `aaconsent/`; tables `aa_consents`, `aa_consent_events`,
counterparty V109.490).

- **Register** `POST /api/aa-consents` — a named PERSON holding `aa-consent-manage` (RM, CREDIT_OPS, COMPLIANCE):
  `{counterpartyRef, aaProviderCode, consentHandle, customerHandle, purposeCode, fiTypes, dataFrom, dataTo,
  consentStart, consentExpiry, fetchType, frequency {unit, value}, consentRecordKey}`. Checked in this order: the
  person and the action; the policy in force; the counterparty (unknown 404, not live 409); the provider is an AA
  provider in the registry (409 `AA_CONSENT_PROVIDER_NOT_AA`); the terms (400 `AA_CONSENT_TERMS`, never echoing the
  customer handle); the G3 `CONSENT_RECORD` named (`NOT_FOUND`, `AMBIGUOUS`, `WITHDRAWN`, `SUBJECT`, `PURPOSE`,
  `AA_PURPOSE_NOT_ACTIVE`, `SCOPE` — a record stating data categories must include `AA_STATEMENTS` — and
  `AA_CONSENT_BEFORE_RECORD`). The write takes `KeyedLock("aa-consent", "handle/<provider>|<handle>")` first; a held
  handle is 409 `AA_CONSENT_HANDLE_TAKEN`. The consent is `AAC-<id>`, ACTIVE, with event 1 (REGISTERED, the person).
- **States.** ACTIVE ⇄ PAUSED; ACTIVE / PAUSED → REVOKED; EXPIRED once `consentExpiry` has passed. REVOKED and EXPIRED
  are terminal. A consent before `consentStart` is ACTIVE but not live (its view states `notBefore`).
- **Moves** `POST /api/aa-consents/{ref}/pause|resume|revoke {reason}` — a person holding `aa-consent-manage`, with a
  reason (400 without), under the consent's `ref/` key; any other move is 409 `AA_CONSENT_TRANSITION_REFUSED`. A
  resume re-reads the `CONSENT_RECORD`: withdrawn, the consent is REVOKED by SYSTEM and the resume is 409.
- **Events** are append-only, one per move, `seq` gap-free, each with the actor, its type (HUMAN / SYSTEM), the
  source (REGISTERED, MANUAL, EXPIRY, CONSENT_RECORD_WITHDRAWN) and the reason. Every move is audited
  (`AA_CONSENT_REGISTERED` / `_PAUSED` / `_RESUMED` / `_REVOKED` / `_EXPIRED`).
- **Reads** `GET /api/aa-consents?counterpartyRef=&status=`, `GET /api/aa-consents/{ref}` (with the events, the live
  `CONSENT_RECORD` state, and the frequency window `{windowFrom, used, allowed, nextAllowedAt}`), for a person holding
  `external-data-fetch` or `aa-consent-manage`. No read returns the clear customer handle or its index.
- **The sweep** `aa-consent-sweep` (daily, `ScheduledSweepRunner`; `POST /api/sweeps/aa-consent-sweep/run-now` is a
  person's act) records EXPIRED for every consent past its expiry and REVOKED for every consent whose
  `CONSENT_RECORD` is withdrawn, once each, as SYSTEM. The records are read once, strictly: an outage changes nothing.

## 3. The gate

An AA fetch (`POST /origination/api/external-data/counterparties/{ref}/AA/fetch`, handed by the hub's
`/api/external-data/retrieve`) names the consent by `consentRef` (or a registered `consentHandle`), and may narrow
`fiTypes`, `dataFrom`, `dataTo`. `AaConsentGate` checks, in this order, before any byte leaves; every refusal is
audited `AA_FETCH_REFUSED` with its code:

1. a consent named (409 `AA_CONSENT_REQUIRED`); registered (409 `AA_CONSENT_NOT_REGISTERED`; a reference and a handle
   naming two consents 400 `AA_CONSENT_AMBIGUOUS`); this counterparty's (409 `AA_CONSENT_OTHER_COUNTERPARTY`);
2. the counterparty live; the policy in force;
3. the `CONSENT_RECORD`: withdrawn → the consent is REVOKED (SYSTEM) and 409 `AA_CONSENT_RECORD_WITHDRAWN`; moved
   (missing, ambiguous, another subject, purpose or scope) 409 `AA_CONSENT_RECORD_MISMATCH`; its purpose inactive 409
   `AA_PURPOSE_NOT_ACTIVE`;
4. live: a derived expiry is recorded first; PAUSED, REVOKED, EXPIRED or not yet started 409 `AA_CONSENT_NOT_LIVE`;
5. the provider is the consent's (409 `AA_CONSENT_PROVIDER_MISMATCH`);
6. the FI types: by default the consent's landable ones; one the consent does not cover 409
   `AA_CONSENT_FI_TYPE_NOT_COVERED`, one the policy does not mark landable 400 `AA_FI_TYPE_NOT_LANDABLE`;
7. the range: by default `[dataFrom, min(dataTo, today)]`; outside the consent 409 `AA_CONSENT_RANGE_NOT_COVERED`.

**The frequency.** In the reservation transaction, `KeyedLock.lockAll` takes the consent's `ref/` key and the
provider's quota key together; the consent is re-read (a revoke committed first wins: 409 `AA_CONSENT_NOT_LIVE`) and
its requests counted on the call log. ONETIME allows one request ever; PERIODIC allows `frequency.value` requests in
the rolling unit (a day, a month, a year) before now. Past it: 409 `AA_CONSENT_FREQUENCY_EXHAUSTED`, a call-log row,
nothing sent. Only a request that was sent (or may have been: an attempt that ended unexpectedly is kept `ABANDONED`)
counts; a refusal does not, a quota refusal included. AA is never served from record: every fetch is a request.

**On the wire** the subject is minimised to `{cpsReference, consentHandle, country}` and `fiRequest {consentHandle,
fiTypes, dataRange {from, to}}` follows it. A consent handle on any other domain's fetch is 400
`AA_CONSENT_HANDLE_NOT_FOR_DOMAIN`, nothing sent. The same rule holds in configuration: an `EXTERNAL_DATA_DOMAIN`
record whose `landingConnector` is not `AA` may not list `consentHandle` among its identifiers (400 at submit, in a
bulk and at approval: "a consent handle is sent only to the Account Aggregator that issued it, under its consent").
Nor can the AA domain be re-pointed: a record keyed `AA` must keep the `AA` connector, and a record of any other key
may not declare `sourceSystem` `ACCOUNT_AGGREGATOR` (400 at submit, in a bulk and at approval). The hub's
counterparty-side fetch refuses the AA domain, or any Account Aggregator source, as well (400 `AA_CONSENT_REQUIRED`,
nothing sent): AA data is fetched only through origination's consent-checked door.

## 4. The answer check

An answer is handed to origination only when it is within the consent it was asked under (`AaConsentTerms.outside`):
the statement's `consentHandle` is the consent's, its `periodFrom` / `periodTo` lie within the requested range, and its
FI type (`fiType`, else the policy's `accountTypes[accountType]`) is one requested. Otherwise the call row is
`OUTSIDE_CONSENT`, the answer NOT_STATED (`AA_ANSWER_OUTSIDE_CONSENT`, audited SYSTEM on `AaConsent/<ref>`), nothing
lands, the evidence stays in the DMS and the request counts. Origination re-checks the same terms handed with the
answer and lands nothing outside them (409 `AA_ANSWER_OUTSIDE_CONSENT`); the landed record keeps `aaConsentRef`
(origination V106.490), as does the call row (counterparty V109.491).

## 5. Personal data

- `AA_CONSENTS` (counterparty-service): the register. The customer's AA handle is encrypted at rest
  (`EncryptedStringConverter`), matched by a keyed index and shown masked; a DSR export carries the MASKED handle only.
  Anonymised once the relationship has ended (CLOSED / DROPPED / DISCARDED). Retention rule `AA_CONSENTS`: 2920 days,
  ANONYMISE, the obligation being evidence of the lawful basis of the statements fetched under it (illustrative).
- `AA_STATEMENTS` (origination-service): the landed records (`domain = 'AA'`), with `data` and `summary` anonymised.
  Eligible only when the record's application is DECLINED / WITHDRAWN. Retention rule `AA_STATEMENTS`: 2920 days,
  ANONYMISE, the bank's credit-file policy (illustrative).
- Both are named by `PROCESSING_PURPOSE/CREDIT_APPRAISAL` and `/LOAN_MONITORING`.
- `aa_consent_events` is not declared: an event row holds a reference, states, the actor and a reason, not the
  customer's handle.

## 6. Existing deployments

A fresh deployment seeds the policy (OFF), the action and the two retention rules, and its purposes already name the
two categories. A deployment whose `PROCESSING_PURPOSE` records were seeded before this lane keeps them as they were
(a seeder never overwrites a record). Its data-protection officer runs one maker-checker edit per purpose in Master
Data → Processing purposes:

1. `CREDIT_APPRAISAL`: insert `AA_CONSENTS`, `AA_STATEMENTS` directly after `DOCUMENT_TRANSLATIONS`.
2. `LOAN_MONITORING`: insert `AA_CONSENTS`, `AA_STATEMENTS` directly after `DEAL_DOCUMENTS`.
3. A second person approves each. The result equals a fresh deployment's payload byte for byte (`e2e_aa_consent` §K).

**Before upgrading**, list the `EXTERNAL_DATA_DOMAIN` records whose `landingConnector` is not `AA` and whose
`identifiers` include `consentHandle` (Master Data → External data domains), and re-author each without it, one
maker-checker edit per record. Do the same for a record keyed `AA` whose connector is not `AA`, and for a record whose
`sourceSystem` is `ACCOUNT_AGGREGATOR` and whose connector is not `AA`. After the upgrade the registry re-validates every
record on each read, so such a record is skipped with only a WARN in the log and its domain is no longer served.

Until then the categories are declared and retained (`RETENTION_RULE/AA_CONSENTS`, `/AA_STATEMENTS`), but the purposes
register does not name them. To switch AA fetching on: approve an `AA_CONSENT_POLICY/DEFAULT` with `active: true`
(and the bank's own purposes, FI types and caps), an approved AA provider with its host on the DATA egress channel,
and register each consent under the customer's `CONSENT_RECORD`.

## 7. Not built

- Inbound AA notifications (consent status, FI-ready): the register moves only by a person, the gate and the sweep.
- Retention of the fetched data by the consent's own data-life (the FI data life the customer granted): the shipped
  rules retain by the bank's obligation; a data-life purge is a follow-up.
- FI types beyond deposit-account statements (term deposits, mutual funds, insurance, GST): listed as non-landable
  types only; landing them needs a connector per type.
- A two-instance PostgreSQL proof of the frequency reservation (the `aa-consent` and quota keys under contention across
  two JVMs) is a follow-up in `e2e_postgres_profile`.

## 8. Suites

`e2e_aa_consent` (§A–§M, its own private stack); `e2e_connector_hub` §9 and `e2e_report_intelligence` fetch AA on a
registered consent (`scripts/_aa_consent_fixture.py`).
