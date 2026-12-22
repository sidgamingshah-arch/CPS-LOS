# Individuals (Theme P): business owners, guarantors and key persons

A thin slice that is real end to end: **register a person → link them to a counterparty → verify them (manually, and
online) → per-person eligibility on a deal → routing.** Everything lives in counterparty-service's `individual/`
package; origination reads only DERIVED facts; nothing here writes the counterparty master, the UBO graph or a figure
of record.

## 1. What is stored, encrypted and matched

| Table | Holds | At rest |
|---|---|---|
| `individuals` | reference `IND-<8>`, full name, ID type, issuing country, national ID, nationality, date of birth, ID expiry | name, national ID, nationality, date of birth and ID expiry are AES-GCM encrypted (`EncryptedStringConverter`) and never appear in a query predicate, index, ordering or join |
| | `national_id_masked` | the ID type's `keepLast` characters, the rest `*` (fewer than four hidden characters → fully masked) |
| | `id_index` | a keyed HMAC-SHA256 of the normalised ID under a key DERIVED from `HELIX_FIELD_KEY` for this one purpose (`BlindIndex`, `EncryptedStringConverter.derivedKey`) — never a plain hash, never `Tokeniser` |
| | `identity_fingerprint` | a keyed HMAC of ID type + country + ID + date of birth + name + nationality + ID expiry (every stored field a person fact is derived from); every ID&V check pins the one taken at check time |
| `individual_roles` | the person's role on a counterparty: `UBO` (names a PERSON node of the current UBO graph), `KEY_PERSON` (an active `PERSON_TYPE` designation other than `BENEFICIAL_OWNER`), `GUARANTOR` (optionally one application) | append-only: ending a role stamps who, when and why (the reason encrypted) |
| `individual_idv_checks` | append-only ID&V checks: method, status, the document (id, kind, sha256) or the hub's record id / call uid / evidence sha256 / masked subject / declared facts, the pinned fingerprint, the decision | facts are the registry's declared facts only |

**One person per identity.** `KeyedLock("individual-identity", "<idType>|<issuingCountry>|<matchIndex>")` is the first
statement of the registration (and correction) transaction — the key is the match index, never the value — plus the
unique index `uq_individuals_identity` on both migration lines. A second registration of the same identity (any spacing
or case) is 409 `INDIVIDUAL_ALREADY_REGISTERED` naming the existing reference; a guarantor of two companies is ONE
record linked twice.

**The clear national ID** is never returned by any API, written to the audit trail or logged, and is never a lock key.
It leaves the service only as the eKYC request's identifier (the hub records it masked).

## 2. Who may read and do what

| Act | Gate |
|---|---|
| Register, correct (with a reason), link, end a role, record a manual check, run an online check | X-Actor required (400); a PERSON (SERVICE / AI kind 403 `forbiddenAutonomy`); HARD `individual-maintain` (RM, RM_HEAD, ANALYST, CREDIT_OPS, COMPLIANCE). The online check also needs the hub's `external-data-fetch`. |
| Read a person, the counterparty's people, the ID&V history | X-Actor required (400); a PERSON (403 otherwise). The date of birth is returned only to a holder of `individual-maintain` or `individual-idv-verify`; anyone else gets `dateOfBirthStated`. No list carries a date of birth. |
| Verify / reject a check | HARD `individual-idv-verify` (COMPLIANCE, CREDIT_OPS); a person; never the check's recorder or requester (403); only the person's LATEST PENDING_REVIEW check, and only while the identity fingerprint is unchanged (409 `INDIVIDUAL_IDV_STALE`). VERIFIED is valid until `min(verifiedAt + validForDays, the captured ID expiry)`. |

An RBAC directory outage is never read as a role verdict: under the fail-closed posture every gate above answers the
posture's own 403 ("the ACTOR_ROLE directory is unavailable"); under the opt-in fail-open posture, where the principal's
kind cannot be read, the register answers 503 `RBAC_DIRECTORY_UNAVAILABLE` (never "unresolved principal" or "holds
neither role"). Only the date-of-birth DISPLAY reads an outage as "not shown".

The derived ID&V state on every read: VERIFIED · PENDING · REJECTED · NO_MATCH · EXPIRED · STALE · NONE. STALE means
what the check stands on moved since it was taken, and `stateReason` says which: the identity was corrected (any
fingerprinted field — so correcting the ID expiry or the nationality behind a VERIFIED check, like the date of birth,
needs a new check and a second person's verify), the person was anonymised, or the document a pending / verified
manual check was taken on has since been QUARANTINED or REJECTED on integrity review. A NOT_PERFORMED attempt never
changes it. A verify re-reads the document's integrity at the decision (409 `INDIVIDUAL_IDV_DOCUMENT_NOT_SERVED`; a
reject stays open), and no check of an anonymised person is decided (409 `INDIVIDUAL_ANONYMISED`).

### Manual and online ID&V

- **Manual.** The document must be in counterparty-service's DMS for subject `Individual` / this reference, and served
  (`notServedBecause` null: a QUARANTINED / REJECTED document, e.g. one carrying the EICAR test string, is 409 and
  nothing is recorded). The check is PENDING_REVIEW.
- **The identity document itself.** An `Individual` document in counterparty-service's DMS is read — bytes, watermarked
  or protected copy, metadata, verification, and its integrity report and findings — only by a named PERSON holding
  `individual-maintain` or `individual-idv-verify` (`IndividualDocumentGuard`, a helix-common `DocumentReadGuard`,
  applied by `DocumentReadGuards` in both `DocumentController` and `DocumentIntegrityController`): no X-Actor 400, a
  SERVICE / AI principal or an API client 403, any other person 403. The integrity reads are guarded because a report
  names the file and its findings' evidence quotes the text drawn on the page (a text-layer ID card's clear CPR, name
  or date of birth): `GET /{id}/integrity` and a finding's disposition (refused before it acts) follow the rule above.
  For anyone else, a listing that names the subject type (`?subjectType=Individual` on the documents, the integrity
  reports or the gap report) is refused (400 / 403 as above); any other listing (`?subjectRef=`, `?ids=`) leaves those
  documents out, and the gap report then states `withheldDocuments` and `withheldNote` (how many documents of a
  governed validity kind it left out; both absent when it left none out). The directory is read strictly: an outage
  refuses the read, or a listing that holds such a document, with the posture's own 403 (fail-closed) or 503
  `RBAC_DIRECTORY_UNAVAILABLE` (fail-open), never answers it with the documents silently left out; a listing that holds
  none reads no directory. Every other subject type's documents are unchanged.
- **Online.** The policy must map the person's ID type (409 `INDIVIDUAL_IDV_NO_ONLINE_CHECK`) and the person must hold
  an active role on the counterparty named (409). The hub is called in-process, OUTSIDE any transaction, with every
  hub rule standing (approved provider and host, quota, evidence before parsing, the domain's jurisdictions — BH_EKYC is
  BH-CBB only). A refusal or outage is passed through and audited `INDIVIDUAL_IDV_NOT_PERFORMED`; nothing is recorded.
- **Attribution.** An answer counts only when the hub's outcome is LANDED (a record created by THIS call), the call-log
  row (`findFirstByCallUid`) was made by this actor on this counterparty and domain with `recordId` = the returned
  record, the row's masked subject equals the hub's mask of this person's ID (a consistency check only), and — under
  `KeyedLock("individual-idv", ref)` — the person's match index and fingerprint are unchanged since before the call.
  A DUPLICATE or a served record is 409 `INDIVIDUAL_IDV_UNATTRIBUTABLE`. Consequence: two people on one counterparty
  whose IDs end in the same three characters, asked under one provider reference while the first is the CURRENT record,
  are never confused — the second is refused until another subject is current.
- **Result.** The match fact in `matchValues` → PENDING_REVIEW (a person decides; `onlineMatchNeedsReview` must be
  true); a non-match or NO_RECORD → NO_MATCH; NOT_STATED → NOT_PERFORMED. A registry expiry that differs from the
  captured one is flagged `expiryMismatch`, never written onto the person.

## 3. The SERVICE-only facts door

`GET /counterparty/api/individuals/eligibility-facts?counterpartyId=&applicationRef=&asOf=&tenorMonths=` returns, per
active role, the reference, role and designation; `ageYears` and `ageAtMaturityYears` in whole years; `idExpired`,
`idValidAtMaturity`; nationality; `idvVerified` (true only for a current VERIFIED check, false for REJECTED / NO_MATCH,
ABSENT otherwise); the UBO `sharePct`. It returns no name, ID number or date of birth.

The caller must be principal kind SERVICE **and** listed in `helix.counterparty.individuals.facts-callers` (default
`system.origination-service`); this is checked directly, never through `ActorDirectory.require`, so no ACTION_ROLE can
widen it. No X-Actor is 400; anyone else 403. The path is outside `/api/counterparties/**` on purpose, and
`ApiClientScopes.INTERNAL_ONLY` closes `/counterparty/api/individuals` and `/counterparty/api/individuals/**` to every
API client.

**Per-person eligibility (H.1).** An `ELIGIBILITY_POLICY` rule may say `applies: UBO | GUARANTOR | KEY_PERSON |
ANY_PERSON` (default `SUBJECT`) and `minPersons` (absent = 1) over a closed `PERSON_FACTS` list. Origination reads the
facts only when an active, jurisdiction-matching policy has a person rule (strict: an outage is 502). Each person is one
rule result carrying `subject {individualRef, role}`; a missing fact, or no linked person in the role, is NOT_EVALUATED
(a HARD rule reads INCOMPLETE and routing is blocked), never a pass or a decline. A policy without person rules keeps
its results, inputs, fingerprint and verdict byte for byte.

## 4. The policy master

`INDIVIDUAL_IDENTITY_POLICY / DEFAULT` (maker-checker), one schema (`IndividualIdentityPolicySchema`) run at submit
(400), approval and on every read (an invalid or absent active record is 409 and nothing is written). Config's
`IndividualIdentityPolicyValidator` also checks each online mapping against its `EXTERNAL_DATA_DOMAIN` record (FACTS,
the identifier declared with source REQUEST, the match / expiry facts declared). Seeded ILLUSTRATIVE by
`IndividualsSeeder` (absent-only): CPR (`^[0-9]{9}$`, BH, keep 3), PASSPORT, EMIRATES_ID, PAN; document kinds ID_CARD,
PASSPORT_BIO_PAGE, TAX_ID_CARD; `validForDays` 365; CPR → `BH_EKYC`; `onlineMatchNeedsReview: true`. AADHAAR is not
seeded (the law limits storing it).

## 5. Personal data (G3)

`INDIVIDUALS`, `INDIVIDUAL_IDV_CHECKS` and `INDIVIDUAL_ROLES` are declared in `CounterpartyPersonalData`. The export
shows the masked ID, never the clear one; ANONYMISE writes `[ANONYMISED]` over the encrypted columns (the role's end
reason and the check's decision reason included), `{}` over the facts and NULL over the match index and fingerprint
(the person can never be matched again). A retention act is eligible only when no linked counterparty is live.
Retention rules (KYC obligation) for the three categories and the two purposes are seeded for fresh installs; the PII
masking kinds `CPR`, `DATE_OF_BIRTH`, `NATIONALITY` are in the built-in policy.

- **The subject is the person.** A data-subject request names the person by `INDIVIDUAL_REF`. The access export
  matches the three categories on `INDIVIDUAL_REF` only: a `COUNTERPARTY_REF` would hand one requester the identity
  of every co-guarantor, UBO and key person ever linked to that counterparty.
- **Erasure.** An ERASURE names a `COUNTERPARTY_REF`, an `INDIVIDUAL_REF`, or both; the hub assesses, plans, executes
  and completes it over EVERY subject it names, so a person's rows are refused with their reason (a legal hold, the
  KYC obligation and its end date, a counterparty they are linked to still live) or anonymised on a second person's
  approval — and the request cannot be recorded FULFILLED while any of them is refused (409
  `ERASURE_REFUSED_IN_PART`).
- **Legal holds.** A SUBJECT `LEGAL_HOLD` on a counterparty also holds the rows of every person who is or was linked to
  it (the category's `relatedRefsSql`): that relationship decides their retention. A hold on the person's own
  reference holds them too.
- **The trail.** The verify / reject reason and the role's end reason are kept on their rows (encrypted, read by a
  person, anonymised with the rest); the audit event records only that a reason was given. A correction's reason has
  no other home, so it stays on the trail (an owner question: an encrypted correction log in the catalog). ANONYMISE
  writes `[ANONYMISED]` over `end_reason` on every role row of the person, an active one included (the export shows the
  column as stored); a role read states `endReason` only for a role that ended, so an active role never reads as a
  reason recorded and erased. The `INDIVIDUAL_CORRECTED` event's `identityFingerprintMoved` compares the fingerprint of
  the stored fields and of the corrected ones under the same (current) formula.
- Left outside the catalog: the person facts pinned in origination's `eligibility_assessments`, ID document images in
  the DMS (guarded, above), the BH_EKYC answers on the hub's records and call log.
- **The hub's eKYC evidence is not under this guard** (an owner question). The hub keeps every provider answer as DMS
  evidence under subject type `ExternalData` and the counterparty's reference, whatever the domain (company registries,
  bureaus, screening, eKYC), and a read guard decides by subject type; guarding `ExternalData` with the register's roles
  would refuse the hub's own readers every company-registry and bureau answer. The contract stub's BH_EKYC data is the
  match result, the card status and its expiry (no name or date of birth). A bank whose eKYC provider answers the
  person's identity needs a per-domain evidence rule on the hub — who reads which domain's evidence — which is the hub
  owner's decision, not the individuals register's.

## 6. What a bank must supply

- Its accepted ID types, patterns, normalisation and `keepLast` (a maker-checker version of the policy).
- Its eKYC provider: an approved `EXTERNAL_DATA_PROVIDER` for `BH_EKYC` (or another FACTS domain) with its host on the
  DATA egress channel; the shipped `STUB_BH_EKYC` is unapproved and unconnected.
- `BH` in the `CODE_VALUE/COUNTRY` list (fresh installs: one value in MasterSeeder's list; a running bank: a
  maker-checker COUNTRY version). Until then nationality and issuing country are checked by shape only.
- On a running installation: add the three categories to its KYC_AML / CREDIT_APPRAISAL purposes and the three PII
  masking kinds by maker-checker (the purpose and masking seeds are absent-only; the three retention rules are new keys,
  delivered on restart).
- A person whose ID&V was verified before the fingerprint took in nationality and ID expiry reads STALE once and is
  verified again (the slice is new this release, so no bank holds such a check yet).

Suites: `scripts/e2e_individuals.py`, `scripts/e2e_individuals_privacy.py`, `frontend/e2e/individuals_ui.mjs` (live
stack), and the stack-free `frontend/e2e/stackfree_individuals.mjs` (`npm run e2e:stackfree:individuals` in
`frontend/`: a private Vite on an OS-assigned port and a fake gateway, no Helix service).
