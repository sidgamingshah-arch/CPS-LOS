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

## 7. The KYC sign-off people gate (week 4)

The CDD sign-off (`POST /counterparty/api/counterparties/{id}/kyc/verify`) can be held back until the counterparty's
people are verified. The rule is governed data: an optional `kycSignOffGate` list in
`INDIVIDUAL_IDENTITY_POLICY / DEFAULT`, **absent as shipped (OFF)**. Each entry is closed:
`{jurisdictions[], appliesTo: NEW_COUNTERPARTIES | ALL, effectiveFrom: YYYY-MM-DD, roles[] ⊆ {UBO, GUARANTOR,
KEY_PERSON}, requireUboCoverage: boolean}`. Every key is required, a jurisdiction is named by one entry only, and a
role is listed once (400 at submit, 409 at sign-off and on every read).

`IndividualKycGate` evaluates it, and the sign-off runs the SAME evaluation between its completeness check and its
status write:

- **No person to count.** If the counterparty has no active role and no PERSON UBO node, the policy is not read at all.
  The sign-off is exactly as before, an outage included (`NOT_APPLICABLE / NO_PEOPLE`).
- **The policy cannot be read** while people exist: 502 `KYC_PEOPLE_GATE_UNAVAILABLE`, gate ON or OFF alike, since
  whether it is on is what could not be read. Nothing is written.
- **No active policy** reads `NOT_CONFIGURED`; **no gate list** reads `OFF`.
- **Not applicable** when no entry names the counterparty's jurisdiction (`JURISDICTION_NOT_GATED`), before
  `effectiveFrom` (`NOT_YET_EFFECTIVE`), or, under `NEW_COUNTERPARTIES`, for a counterparty created before
  `effectiveFrom` (`CREATED_BEFORE_EFFECTIVE_FROM`). A counterparty with no recorded creation time is gated.
- **In force.** Every person holding an active role the entry lists must be `VERIFIED` (the same ID&V state the People
  tab shows). With `requireUboCoverage`, every PERSON UBO node of the current graph must also be named by an active UBO
  role. Otherwise the sign-off is 409 `KYC_PEOPLE_NOT_VERIFIED` naming each person by reference with its state (or the
  node by key). The refusal rolls back with the sign-off, so the counterparty is byte-identical.
- **On success** the `KYC_VERIFIED` event carries `peopleGate {jurisdiction, appliesTo, persons (references),
  uboNodes (keys), policyVersion}`. With the gate not in force the event is byte-identical to before.

`GET /counterparty/api/individuals/kyc-readiness?counterpartyId=` is the gate's own verdict: `gate`, `basis`,
`policyVersion`, `entry`, `persons [{individualRef, roles, idv, passes, reason}]`, `uboNodes [{nodeKey, linked,
individualRef}]`, `blocked`, `reasons`. Rules for the read:

- It is a person's read (X-Actor 400; a SERVICE / AI principal 403), holding `individual-maintain` or
  `individual-idv-verify` (403 otherwise).
- The People tab's readiness card and the *Verify KYC* button's reason read it. They never re-derive the rule.

The gate reads the ID&V state, never the KYC status, and it writes nothing: no KYC status, no person, no role.

## 8. Absorbing the people other screens already name (week 4)

Before Theme P, people were named in four places that are not the register:

- the borrower profile's key persons;
- its PROMOTER shareholders;
- the PERSON nodes of the UBO graph;
- origination's deal guarantors.

`GET /counterparty/api/individuals/candidates?counterpartyId=` lists them as candidates. One source per kind is stated
`READ` or `NOT_STATED` with its reason; the deal book is a remote read, and its failure is never "no guarantors". The
`DEAL_GUARANTOR` reason quotes origination's own message through `UpstreamErrors.reason` ("the deal book of CP-… could
not be read (origination-service: …)"), and the absorb 502 quotes the same.

What each kind offers:

| Source kind | What is offered | Roles it may become |
|---|---|---|
| `PROFILE_KEY_PERSON` | each named key person; a KMP suggests the KEY_MANAGEMENT designation | KEY_PERSON |
| `PROFILE_SHAREHOLDER` | PROMOTER holders only (a public or institutional holder is not a person to register), flagged `mayBeEntity` | UBO, KEY_PERSON |
| `UBO_NODE` | PERSON nodes no active UBO role names; a named node stays listed only while its latest decision is LINKED (a DISMISSED or reopened node an active role names drops out) | UBO (on that node) |
| `DEAL_GUARANTOR` | GUARANTOR participants on the counterparty's deals whose external reference is not a counterparty | GUARANTOR (on that deal) |

A candidate's key is a keyed digest (`BlindIndex` purpose `individual.absorption-source`) of its kind, the
counterparty and its natural key, so it carries no name. Each candidate is `OPEN`, `LINKED` (with the person, the role
and whether the role is still active) or `DISMISSED` (with who, when and why).

A LINKED candidate whose person has been anonymised (G3 erasure) withholds the reference, the role and the role id:
it reads `personAnonymised: true` with a note, so the source's clear name is never shown beside the person it named.
The `INDIVIDUAL_CANDIDATE_LINKED` event on the person's trail carries the absorption id and kind, never the source
key; the dismiss and reopen events, on the counterparty's trail with no person, keep it.

**Absorbing a candidate never registers anyone.**

- `POST /counterparty/api/individuals/candidates/absorb {counterpartyId, sourceKind, sourceKey, individualRef, role,
  designation?, uboNodeKey?, applicationRef?}` links a person who is ALREADY registered (one identity, one record).
- It goes through the ordinary link rule (`IndividualService.planLink` / `saveLink`). It needs the role the kind
  allows (400), the candidate as currently listed (409 `INDIVIDUAL_CANDIDATE_UNKNOWN`), and a scope that still matches
  (409 `INDIVIDUAL_CANDIDATE_CHANGED`).
- Under `KeyedLock("individual-absorption")` plus the role lock, twenty parallel absorbs give one link and 19 × 409.
- A deal guarantor while the deal book cannot be read is 502 `INDIVIDUAL_CANDIDATES_UNAVAILABLE`.
- A PROMOTER holder absorbed as UBO names the PERSON node of the graph (`uboNodeKey`); the People tab asks for it.
- The same person absorbed from a second candidate with the same role (two entries for one director) is 409
  `INDIVIDUAL_ROLE_ALREADY_ACTIVE`, serially or in parallel; the second candidate stays OPEN.
- On the People tab an OPEN candidate offers *Register this person*: the register form opens with the candidate's name
  prefilled and editable. A registration (or the 409 naming an already registered `IND-…`) offers *Absorb into IND-…*,
  which absorbs that reference into the candidate. The registration is the ordinary `POST /counterparty/api/individuals`.
- Every remote read (origination's guarantors, the PERSON_TYPE codes, the deal book) is made BEFORE the locked write
  transaction, as the ordinary link door does; inside it only the profile, the UBO graph and the decision history are
  re-read. A guarantor is checked against the strict read made just before the lock.
- A LINKED candidate whose role was ended stays LINKED here; the person (or another) is linked again through the
  ordinary link door, which names the node or application directly.

**Dismiss and reopen.** `…/candidates/dismiss` and `…/candidates/reopen {counterpartyId, sourceKind, sourceKey,
reason}`:

- A reason is required (400) and kept, encrypted, on the `individual_absorptions` row. The trail says only that one was
  given.
- Only an OPEN candidate is dismissed, and only a DISMISSED one reopened. A LINKED candidate is final: its role is ended
  through the role.

Every read and act is a named person holding `individual-maintain`. Nothing here writes the profile, the UBO graph, a
deal participant or the counterparty master, and no path but `POST /counterparty/api/individuals` creates a person.

`individual_absorptions` (counterparty `V109.300`) is declared in `CounterpartyPersonalData` as
`INDIVIDUAL_ABSORPTIONS`:

- the reason is anonymised;
- the retention clock is the counterparty's activity (no person linked) or the person's last relationship;
- it is added to the KYC_AML and CREDIT_APPRAISAL purposes with a seeded retention rule.

## 9. FIELD_POLICY INDIVIDUAL (week 4)

The register form is a governed form like onboarding: `FIELD_POLICY / INDIVIDUAL` is seeded absent-only with the seven
fields of the create request (`fullName`, `idType`, `issuingCountry`, `nationalId`, `nationality`, `dateOfBirth`,
`idExpiry`) and no rule, so registration behaves exactly as before until a bank authors one.

How a rule is enforced:

- `POST /counterparty/api/individuals` checks the person first (X-Actor, a person, `individual-maintain`). A role
  without the action learns nothing about the form.
- It then calls `FieldPolicyService.enforceRecord("INDIVIDUAL", req)` outside the write transaction. A required field
  left blank is 400 `Field policy [INDIVIDUAL] … <label> is required`, under the bank's label (NOMENCLATURE applies),
  and never echoes a value.
- The People tab renders issuing country, nationality, date of birth and ID expiry through `PolicyField`, and keeps
  *Register person* disabled while a field the policy requires is blank, naming it.
- Full name, ID type and the national ID stay required by the service's own rule. A policy cannot hide them.

## 10. The eKYC pattern: a new ID type's online check is configuration (week 4)

The online ID&V path holds no ID type, country or provider in code. A bank adds an online check for another ID type
with four maker-checker records and no release:

1. **`EXTERNAL_DATA_DOMAIN / <CODE>`** with `landingConnector: FACTS`, the identifier as an `identifierTypes` entry
   with `source: REQUEST` (its governed `pattern`), the match fact (and, optionally, an expiry fact), the D3 evidence
   rule, and `jurisdictions` only if the source is country-bound.
2. **`EXTERNAL_DATA_PROVIDER / <CODE>`**, one per provider: approved, a licence reference, coverage, the exact host,
   quota and cost. The host must also be on the DATA egress channel.
3. **`EXTERNAL_DATA_ROUTING / <domain>`**: the order the providers are tried in. A provider that is unavailable or
   answers unusably passes the call to the next one. A 4xx stops the chain: the subject was refused, so it is not
   sent on.
4. **`INDIVIDUAL_IDENTITY_POLICY / DEFAULT`**: one more `onlineChecks` entry `{idType, domain, identifierKey,
   matchFact, matchValues, expiryFact?}`. Config's validator refuses (400) a domain that is not FACTS or does not
   declare the identifier as a REQUEST identifier.

Every rule of the shipped CPR check holds unchanged. The match is PENDING_REVIEW for a second person. The check
counts only when the hub landed a record for this call. The clear number leaves only as the request's identifier and
is never served from a stored record. `scripts/e2e_individuals_ekyc_config.py` proves the pattern with a suite-only
passport domain and two providers. It found no CPR-only assumption, so no code changed.

## 11. The running-bank procedure (week 4)

A deployment that was running before Theme P holds the seeded records it was installed with. The seeds are
absent-only: no seeder ever writes an ACTIVE version of a record that already exists. So the items Theme P added to
EXISTING records are added by people. Each step below is one maker-checker version of one record (Master Data, maker ≠
checker; a self-approval is refused). Read the active record, change only what the step says, submit, and have a
second person approve.

1. **`CODE_VALUE / COUNTRY`.** Add `{code: BH, label: Bahrain}` directly after `QA`, with no other change. A fresh
   install's list already has it there, so later codes in a fresh list sort one place later than in an installed one.
2. **`PII_MASKING_POLICY / DEFAULT`.** Append these three identifiers to `identifiers`, exactly as
   `PiiMaskingPolicy.defaults()` states them, skipping any already present:
   - `{kind: CPR, label: "Bahrain CPR (personal number)", fields: [cpr, cprNumber], pattern: "^[0-9]{9}$", keepLast: 3}`;
   - `{kind: DATE_OF_BIRTH, label: "Date of birth", fields: [dateOfBirth], pattern: null, keepLast: 0}`;
   - `{kind: NATIONALITY, label: "Nationality", fields: [nationality], pattern: "^[A-Z]{2}$", keepLast: 0}`.
3. **`PROCESSING_PURPOSE / KYC_AML` and `PROCESSING_PURPOSE / CREDIT_APPRAISAL`** (two versions). Append to
   `dataCategories`, in this order and skipping any already present: `INDIVIDUALS`, `INDIVIDUAL_IDV_CHECKS`,
   `INDIVIDUAL_ROLES`, `INDIVIDUAL_ABSORPTIONS`, `INDIVIDUAL_SCREENINGS`.
4. **Check the new-key records arrived on restart** (they are new keys, so the absent-only seed delivers them):
   - `RETENTION_RULE / INDIVIDUALS`, `/INDIVIDUAL_IDV_CHECKS`, `/INDIVIDUAL_ROLES`, `/INDIVIDUAL_ABSORPTIONS` and
     `/INDIVIDUAL_SCREENINGS`;
   - `FIELD_POLICY / INDIVIDUAL`;
   - `INDIVIDUAL_IDENTITY_POLICY / DEFAULT`;
   - `EXTERNAL_DATA_DOMAIN / SCREENING_RT_PERSON`, `EXTERNAL_DATA_PROVIDER / STUB_SCREENING_RT_PERSON` (unapproved) and
     `EXTERNAL_DATA_ROUTING / SCREENING_RT_PERSON`;
   - `EMAIL_TEMPLATE` and `NOTIFICATION_ROUTE` for `INDIVIDUAL_ID_EXPIRING` and `INDIVIDUAL_ID_EXPIRED`.

   A missing one means the restart has not run this release's config-service.

After the four steps every record equals the fresh-install payload. `scripts/e2e_individuals_lifecycle.py` proves it:

- it approves versions that remove those items (a pre-Theme-P install);
- it runs each step as a maker with a different checker;
- it compares each record with the payload it read at the start, and restores in a `finally`.

The KYC sign-off gate (§7) is never switched on by this procedure. It is the bank's own decision, made as a separate
version of the individuals policy.

## 12. Per-person screening (week 4)

A person is screened on ONE counterparty they hold an active role on, through the SCREENING domain the policy's
`screening` block names: `{domain, nameKey, nationalityKey?, validForDays, requireScreening? (on a gate entry)}`. Shipped
absent, so nothing is screened per person until a bank authors it. The seeded `SCREENING_RT_PERSON` domain has an
unapproved stub provider.

- `POST /counterparty/api/individuals/{ref}/screening {counterpartyId}`: a person holding `individual-maintain` (the hub
  also needs `external-data-fetch`). The name and nationality are sent; the date of birth and the ID never are.
- The domain must be marked `personScreening: true` on its `EXTERNAL_DATA_DOMAIN` record (seeded on
  `SCREENING_RT_PERSON`; the individuals policy validator refuses a screening block naming an unmarked domain, 400, and
  the act refuses one, 409 `INDIVIDUAL_SCREENING_NOT_CONFIGURED`). The flag reaches a store only through the seeder's
  absent-only seed. A data directory seeded by a week-4 build from before the flag holds `SCREENING_RT_PERSON` without
  it: re-author `EXTERNAL_DATA_DOMAIN/SCREENING_RT_PERSON` with `personScreening: true` by maker-checker, or start from a
  fresh data directory. Until then every person screening is 409 NOT_CONFIGURED (fail closed). A marked domain is
  fenced from the hub's generic doors: `POST /counterparty/api/external-data/counterparties/{id}/{domain}/fetch` and
  `…/screening/realtime` answer 409 `EXTERNAL_DATA_PERSON_SCREENING_DOOR` naming this door, before anything is sent or
  logged, and the counterparty's external-data panel does not offer it.
- The call runs outside any transaction. The answer counts only when it is attributable to this call. Otherwise it is
  409 `INDIVIDUAL_SCREENING_UNATTRIBUTABLE` and nothing is recorded. Attributable is one of:
  - `LANDED`: the hub landed a record from this call;
  - `REPEATED_CURRENT`: the hub repeated the person's own latest record for the same subject;
  - `ADOPTED_CURRENT`: the hub repeated a record that is CURRENT, pinned by no person's screening, and landed by a
    non-duplicate call on this counterparty and domain with this masked subject, AND this person's latest refused
    screening on that counterparty and domain that left a record behind named it. A STALE refusal, or one whose save
    failed (`SAVE_FAILED`), records `hubRecordId` and `landingCallUid` on its `INDIVIDUAL_SCREENING_NOT_PERFORMED`
    detail. A masked subject is not a person: two names can share it. So another person's repeat of that record stays
    409 UNATTRIBUTABLE. It is re-checked under the lock.
- Every row pins ITS OWN call: the call uid and evidence hash of the call this screening made (for a repeat, the
  DUPLICATE call), never the landing call's.
- The write takes `KeyedLock("individual-screening", ref)` first and re-checks the identity. A landing or an adoption
  takes `lockAll` over `[ref, hub-record:<id>]`, so the two serialise on the record. A correction during the call is
  409 STALE and nothing is recorded; this person's next screening adopts the record that call landed.
- Known gap (fails closed): the binding is the refusal's own trail write, which is best-effort. If that write fails as
  well (a database outage at the moment the save failed), no refusal names the landed record, and this person's
  re-screens are 409 UNATTRIBUTABLE until a later landing on the same counterparty and domain supersedes it. Binding the
  landing call to the person atomically (a nullable column on the hub's call row) is the follow-up.
- Hits land OPEN on the counterparty's own screening list, tagged with the hub record. A named person disposes of them
  there, as for any screening hit.
- `GET …/screening?counterpartyId=` derives the state on that counterparty: NONE, CLEAR, MATCH_OPEN, MATCH_EXIT,
  DISPOSED, STALE (the identity changed since) or EXPIRED (older than `validForDays`). An open hit outranks STALE and
  EXPIRED.
- A KYC gate entry with `requireScreening: true` blocks the sign-off unless the person's state is CLEAR or DISPOSED
  (a STALE screening after a name correction blocks it, naming the STALE screening).
- Rows are `individual_screenings` (V109.301), declared to G3 as `INDIVIDUAL_SCREENINGS`.

Nothing here writes a KYC status, the counterparty master or the person (`e2e_individuals_screening`).

## 13. ID-expiry reminders (week 4)

The `individual-id-expiry-sweep` (counterparty, cron `helix.counterparty.individuals.id-expiry-sweep.cron`, default
04:23 daily, `ScheduledSweepRunner`) reads the policy's `idExpiryReminders {daysBefore}` block (1 to 365). The block
is absent as shipped: the run reports NOT_CONFIGURED and records nothing. With it:

- one `INDIVIDUAL_ID_EXPIRING` notice per person per live counterparty when the ID expires within `daysBefore` days,
  and one `INDIVIDUAL_ID_EXPIRED` once it has expired. A person with several roles on one counterparty gets one notice;
  a CLOSED, DROPPED or DISCARDED counterparty gets none, and neither does an anonymised person;
- the notice goes to the counterparty's RM of record (and the `NOTIFICATION_ROUTE` roles, COMPLIANCE as seeded). Its
  vars are the reference, the role text, the ID type, the MASKED ID, the state, `daysBefore` and the counterparty's
  reference and name. The expiry date is never sent;
- the dedupe key is `id-expiry:<ref>:<counterparty>:<keyed digest of the expiry>:<state>`, so a run repeated holds
  one notice, and a corrected expiry is a new notice;
- the policy unreadable or invalid fails the run (outcome FAILED, `SCHEDULED_SWEEP_FAILED`), never a silent skip.

The sweep moves no status and no row; `POST /counterparty/api/sweeps/individual-id-expiry-sweep/run-now` is a named
person's act (`e2e_individuals_exposure_expiry`).

## 14. A person's connected exposure (week 4)

`GET /counterparty/api/individuals/{ref}/exposure?reportingCurrency=`: a person holding `individual-exposure-read`
(CREDIT_OFFICER, CREDIT_HEAD, RM_HEAD, CRO, COMPLIANCE). Counterparty-service groups the person's active roles:

- **GUARANTOR**: a guarantee scoped to an application reads that application; one on the whole relationship reads
  the counterparty's book;
- **CONNECTED**: UBO and KEY_PERSON roles read their counterparties' books.

It sends the groups to portfolio's SERVICE-only `POST /portfolio/api/portfolio/exposures/connected` (callers
`helix.portfolio.connected-exposure.callers`, default `system.counterparty-service`; on `ApiClientScopes.INTERNAL_ONLY`,
method by method, so GET portfolio scopes stay grantable). Portfolio counts each ACTIVE exposure once per group and
states each group in ONE currency with a basis (`BookMoney`). The figure is the EAD of the exposures the person is
connected to, NOT the guarantee's own amount, and the groups are never added (an exposure can be in both).

A person with no active role is answered with no groups and no portfolio call. Portfolio unreadable is 502
`INDIVIDUAL_EXPOSURE_UNAVAILABLE`, never an empty exposure. Every read is audited `INDIVIDUAL_EXPOSURE_READ`. Nothing
is written to portfolio. The People tab shows it as the *Connected exposure* card.

Suites: `scripts/e2e_individuals.py`, `scripts/e2e_individuals_privacy.py`, `scripts/e2e_individuals_lifecycle.py`,
`scripts/e2e_individuals_screening.py`, `scripts/e2e_individuals_exposure_expiry.py`, `scripts/e2e_individuals_ekyc_config.py`,
`frontend/e2e/individuals_ui.mjs`, `frontend/e2e/individuals_lifecycle_ui.mjs` (live stack), and the stack-free `frontend/e2e/stackfree_individuals.mjs` (`npm run e2e:stackfree:individuals` in
`frontend/`: a private Vite on an OS-assigned port and a fake gateway, no Helix service).

## 15. A person's consumer bureau report (U4 lane e)

A person's consumer-bureau report is asked on their ID through the external data hub's **person-bureau domain**: a
FACTS domain marked `personFacts: true` on its `EXTERNAL_DATA_DOMAIN` record (`IN_CONSUMER_BUREAU` is seeded,
illustrative, IN-RBI only, identifier `panNumber`). The report belongs to the person on ONE counterparty they are
linked to. It is never a fact of the counterparty, and nothing of it moves a figure of record.

**The door.** `POST /counterparty/api/individuals/{ref}/bureau {counterpartyId, providerCode?}` asks;
`GET /counterparty/api/individuals/{ref}/bureau?counterpartyId=` lists the person's checks there, newest first. Each
check carries `stale` (the identity moved since) and `expired` (past the block's `validForDays`; null with a
`policyNote` when the policy cannot be read). The steps run in this order, and each refusal leaves no row and sends
nothing:

| Step | Refusal |
|---|---|
| The X-Actor is present | 400 |
| The actor is a PERSON (a SERVICE or AI principal, by name or declared kind, is refused) | 403 `forbiddenAutonomy` |
| The actor holds `individual-maintain` | 403 |
| The identity policy is read STRICTLY (an outage is never "not configured") | 502 |
| The policy states a `consumerBureau` block | 409 `INDIVIDUAL_BUREAU_NOT_CONFIGURED` |
| The block names a check for the person's ID type | 409 `INDIVIDUAL_BUREAU_NO_CHECK_FOR_ID_TYPE` |
| The person is not anonymised | 409 `INDIVIDUAL_ANONYMISED` |
| The person holds an ACTIVE role on the counterparty | 409 `INDIVIDUAL_BUREAU_NO_ROLE` |
| The consent register is read strictly | 502 `INDIVIDUAL_BUREAU_CONSENT_UNREADABLE` |
| The latest consent record is GIVEN (below) | 409 `INDIVIDUAL_BUREAU_NO_CONSENT` |
| Every hub rule: `external-data-fetch`, an APPROVED provider on the DATA egress channel, quota, the wire mapping, the subject | the hub's own refusal (403 / 409), nothing sent |
| The answer is STATED | 502 `INDIVIDUAL_BUREAU_NOT_PERFORMED`, naming only the hub's outcome code and the call uid, never a provider's text |
| The hub LANDED a record for THIS call: its call row names this asker, counterparty, domain, record and masked subject | 409 `INDIVIDUAL_BUREAU_UNATTRIBUTABLE` (a DUPLICATE answer, a repeat of a report on record, included) |
| Under `KeyedLock("individual-bureau", <ref>)`, the identity fingerprint is unchanged since the ask began | 409 `INDIVIDUAL_BUREAU_STALE` |

The block (`consumerBureau {checks: [{idType, domain, identifierKey}], consentPurpose, validForDays}`, closed keys,
validated at submit, approval and read) names a `personFacts` domain, an ACTIVE `PROCESSING_PURPOSE`, at most one
check per ID type, and never a date-of-birth identifier. The clear ID leaves only as the request's one identifier: the
person's name and date of birth are never sent, and the clear ID is never written to an audit event, a log or a lock
key. A recorded check pins the hub record, the call (a unique `call_uid`), the evidence hash, the masked subject, the
identity fingerprint, the consent key + version and the policy version, and copies the record's result status and
facts. It audits `INDIVIDUAL_BUREAU_RECORDED` (HUMAN). A refusal after the policy read audits
`INDIVIDUAL_BUREAU_NOT_PERFORMED` (HUMAN). Neither event carries the ID or the facts.

**Consent.** The candidate records are the ACTIVE `CONSENT_RECORD`s whose `subjectRef` is the person, whose `purpose`
is the block's `consentPurpose`, whose `counterpartyRef` is THIS counterparty, and whose `givenAt` is no later than now.
The latest of them (the highest record id), GIVEN or WITHDRAWN, decides. Consent stands only when that latest record is
GIVEN. A withdrawal recorded under any key (a new version of the same key, or a later key) means no consent, whatever
earlier records say. A GIVEN record later than a withdrawn one restores consent. A consent naming another counterparty
or none, and a consent given in the future, does not count.

**What the hub shows.** The person's record lands on the counterparty's hub with `subject_kind INDIVIDUAL`. The
record view and the counterparty's history state `withheld: PERSON_FACTS` with no data, summary or warnings. The
generic fetch and `/facts` refuse the domain (409 `EXTERNAL_DATA_PERSON_BUREAU_DOOR`) even when the request carries an
identifier. Real-time screening refuses it (400). The counterparty's panel does not list it. A
`SCORECARD_BUREAU_INPUT` or an `onlineChecks` entry naming it is 400. The answer's bytes are DMS evidence under subject
`ExternalDataPerson`, read only by a person holding `individual-maintain` or `individual-idv-verify`
(`DocumentReadGuards`).

**The derived `bureauScore` person fact** (eligibility facts, `PERSON_FACTS`). It is stated only when all of these hold:
- the person's LATEST check on the counterparty is FOUND, with a SCORED file that states a number;
- the check was taken on the identity as it stands;
- it is within `validForDays` of the check's UTC recorded date at the request's `asOf`;
- the check's pinned consent key is still GIVEN for the same person, purpose and counterparty;
- the latest consent record for them is GIVEN.

Otherwise the fact is absent, never 0. A NO_RECORD or NO_HISTORY latest check, a stale one and an expired one state
none. An earlier FOUND check is not read past a later one.

**Personal data (G3).** Two categories are declared in `CounterpartyPersonalData`.
- `INDIVIDUAL_BUREAU_CHECKS`: the check rows. Anonymised as facts `{}`, subject_masked `[ANONYMISED]` and
  identity_fingerprint NULL.
- `INDIVIDUAL_BUREAU_REPORTS`: the hub's `subject_kind INDIVIDUAL` records, matched through the check row that pins
  them. Anonymised as data `{}`, summary `{}` and subject_masked `[ANONYMISED]`.

A row is erasable only once every relationship of the person is closed. While one is live, an erasure row reads
REFUSED_PURPOSE_ACTIVE before any rule is read. No `RETENTION_RULE` ships for either category.

**Gaps, stated.**
- No retention rule ships for the two categories (Q1 of U4 lane e).
- The DMS evidence of a person's report is kept and guarded, but it is not a G3 category, so an erasure does not reach
  the bytes (Q9).
- The hub keeps a provider's error text on its call log (`external_data_calls.message`) and in its own unavailable
  audit (follow-ups, docs/handoff/u4-lane-e.md).

`e2e_india_adapters_2`.
