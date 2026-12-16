# D-A4 — Shared obligor identity spine: SCOPE

**Status:** scope only. Nothing is built.

**Basis:** branch `claude/amazing-mayer-kaCZy` at `c526b64`, read from source. I did not start the stack, run any suite or compile anything. Every behaviour stated here is reasoned from code and cited; none of it is an observed HTTP result. Where a claim rests on framework behaviour I did not exercise, it is marked *(not run)*.

**Visibility:** this repo holds Helix only. FinExtract, AI CAM and Auto-scoring are not in it. ALIGNMENT-DECISIONS.md:76 refers to "CAM's one additive column" and to "Workbench". I cannot see either and do not know what they hold.

---

## 1. Helix's identity model today

### 1.1 Keys

| Key | Form | Minted by | Who uses it across services |
|---|---|---|---|
| Counterparty reference | `CP-` + 8 random chars | `References.forCounterparty` (helix-common References.java:16-18), at both create doors | De-facto obligor key everywhere: applications, ratings, exposures, limits (`cif`), audit `subject_id`, ingestion `canonical_ref` |
| Counterparty id | SQLite rowid | DB | origination `LoanApplication.counterpartyId`, `IpNote.counterpartyId`; risk projection reads groups by it (ProjectionDepthService.java:666-667); frontend |
| Group reference | `GRP-CP-XXXXXXXX` | RelationshipService.java:148, CounterpartyService.java:141 | decision group proposals, portfolio GlobalCashflow, `/groups/by-reference` |
| Group id | rowid | DB | `Counterparty.groupId` (Counterparty.java:124), limit `LimitNode.groupId` (never set by buildFromDeal), `/groups/{groupId}` |
| Synthetic group key | `"GRP-" + rowid` | portfolio PortfolioUpstreamClient.java:88 | `exposure_records.group_ref` → GROUP concentration, CRILC, RAROC roll-up |
| `externalId` | `"CRM-" + reference` | InitiationService.java:342 at approve | Nobody external. It is not a CRM or core-banking id |
| CRM id | vendor id | CRM | `crm_profiles.crm_id` (possibly several rows per counterparty), ingestion keys `CRM-OBLIGOR-<id>` and `CRM-CREATE-<id>` |
| "CIF" | actually the CP-reference | limit-service | LimitNode.java:47, Utilisation.java:38, FiTransaction.java:38. Helix holds no core-banking customer id anywhere |

### 1.2 Statutory identifiers (Counterparty.java:50-64, 166-172)

| Field | Normalised | Validated | Written by | Mutable after create |
|---|---|---|---|---|
| pan, gstin, lei, cin | trim + upper | VALIDATION_PARAMETER `COUNTERPARTY_IDENTIFIERS`, ERROR → 400 | create doors only | **no**. No update path exists |
| registrationNo | **no** (raw; quick-onboard writes `""`) | **no** | create doors only | no |
| tan, iec, udyamRegistration | no | rules exist but are **not applied on the writing path** (F9) | profile `PUT` only | yes, single human, no SoD |
| dunsNumber, swiftBic, epf, esic, regulatoryLicenceNo | no | no | profile `PUT` | yes |

- No identifier has a unique index; only `reference` is unique (V1 baseline).
- No repository finds a counterparty by identifier.
- One `gstin` column per counterparty, although a company holds one GSTIN per state.

### 1.3 Doors that create a counterparty

1. **`POST /api/counterparties`** (CounterpartyService.java:67-125). The record lands as `recordType=OBLIGOR`, `lifecycleStatus=ACTIVE` (entity defaults, Counterparty.java:113, 116). No dedup, no negative check, no approval. **Both UI onboarding forms use this door** (Counterparties.tsx:539, :2036).
2. **`POST /api/initiation/prospects`** → PROSPECT/DRAFT. Dedup is advisory. The negative list blocks at approve (InitiationService.java:320-323). Approval is maker≠checker (:329-339). No page calls it; `createProspect` at api.ts:1143 has no caller.
3. **CRM `pull-borrower` / `pull-batch`** → `createProspect`, or an automatic link to the top dedup match (CrmObligorPullService.java:123-140).

There is no merge, link, alias, survivorship or "confirmed not a duplicate" capability. I checked this against the full counterparty-service endpoint inventory and searched for supersede/alias/merge columns.

### 1.4 Dedup, negative check, groups

- **Dedup.** `findAll()` scan (InitiationService.java:171). Name token Jaccard ≥ 0.82 OR a same-field identifier match over the `DEDUP_RULES` fields (seed MasterSeeder.java:98-102: registrationNo, pan, gstin, lei, cin; combineWith OR). Only `DISCARDED` is excluded (:172).
- **Negative check.** Name Jaccard plus country against `NEGATIVE_LIST` (InitiationService.java:242-260). It never consults an identifier.
- **Groups.**
  - Membership is one nullable `groupId` per counterparty, with no history.
  - Retagging is a single human act (RelationshipService.java:161-176).
  - Free-text `groupTag` on create does a find-or-create by name (CounterpartyService.java:131-150).
  - Group names are not unique.
  - AI group identification only suggests (GroupIdentificationService). I checked this and it is clean.
- **UBO graph.** ENTITY nodes (holdcos) carry an encrypted name and no link to any Counterparty or group (UboNode.java).

### 1.5 Provenance and ingestion

- **SourcedProfileField** is advisory and PENDING until a named human accepts. Its closed whitelist deliberately excludes every identity field (SourcedProfileFieldWriter.java:11-25). Clean; this invariant must survive the spine.
- **Ingestion contract.** `Envelope(source, vendor, idempotencyKey, payloadVersion, payload)`. Uniqueness on `(source, idempotency_key)` is **enforced by the database, per service DB** (counterparty V108.5, read back by IngestionGuaranteeCheck).
- **SourceSystem** has no value for FinExtract, AI CAM or Auto-scoring (SourceSystem.java:4-43).
- **Encryption.** EncryptedStringConverter is non-deterministic AES-GCM, so an encrypted column can never be an equality match key.
- **Audit.** `subject_id` is the CP-reference and the trail is append-only. Exception: OWNERSHIP_REJECTED (F13).

### 1.6 How the rest of Helix holds a counterparty

| Service | Columns | Validated against counterparty-service? |
|---|---|---|
| origination | `loan_applications.counterparty_id / _ref / _name` (caller-supplied), `collaterals`, `collateral_allocations`, `collateral_monitoring_items`, `collateral_charge_searches`, `ip_notes` (`counterparty_ref`), `deal_participants.external_ref`, `scf_programs.anchor_ref`, `scf_spokes.spoke_ref`, `deal_structures.group_reference` | **No.** The only reads are a fail-soft sector lookup and profile suggestions (CounterpartyClient.java:38-80). `financial_periods` are keyed by **application**, not obligor |
| risk | `ratings`, `rating_history`, `rating_review_items`, `raroc_cases` (`counterparty_ref`, `group_reference`) | no; copied from credit-inputs. Ratings are per deal |
| decision | `client_planning_templates` (cp + group ref), `icr_review_lines`; `credit_decisions`, `cad_cases`, `mer_items`, `collections_cases` carry **name only** | reads by ref with 404/502 surfaced |
| portfolio | `exposure_records.counterparty_ref`, `group_ref` (synthetic); `global_cashflow_assessments.group_reference` (real); exports `obligorRef` / `borrowerRef` | fail-soft (F4) |
| limit | `limit_nodes.cif`, `utilisations.cif`, `fi_transactions.cif` (= CP-ref), `limit_nodes.group_id` | no |
| workflow / helix-common | `work_items.subject_ref`, `crm_write_back.subject_ref` (Helix ref sent to CRM, not the CRM id) | — |

---

## 2. Defects the spine would inherit (found while mapping)

"Blocker" means a stated invariant can be violated today. All are **pre-existing**. None was introduced by D-A4.

**Verdicts.** CONFIRMED means traced through the code on more than one read. PLAUSIBLE means it depends on behaviour I did not exercise.

| # | Sev | Finding | Where | Failure scenario |
|---|---|---|---|---|
| F1 | **blocker** · CONFIRMED | Negative list "blocks obligor creation" (FEATURE-COVERAGE.md:40) is bypassable: the direct door mints an ACTIVE OBLIGOR with no negative check, and it is the UI's door | CounterpartyService.java:67-125; Counterparty.java:113,116; Counterparties.tsx:539,2036 | `POST /api/counterparties {"legalName":"Acme Shell Holdings","country":"KP",…}` → ACTIVE OBLIGOR. The same subject via `/prospects/{id}/approve` → 409 |
| F2 | **blocker** · CONFIRMED | Negative check fails OPEN. An unreachable config-service reads as an empty list. CLAUDE.md requires a conservative fallback or BAD_GATEWAY. The dedup fallback also silently narrows from 5 identifiers to registrationNo | ConfigMasterClient.java:95-103, 105-114; InitiationService.java:320-323 | config-service down → approve of a negative-listed prospect returns 200 |
| F3 | **blocker** · CONFIRMED | The "single-name" exposure norm is measured per DEAL root, not per name (FEATURE-COVERAGE.md:156 claims "single-name enforced per transaction") | LimitService.java:279-282 (one root per applicationRef), :715-717 (`findFirst` root), :728-732 | Obligor with deal A outstanding 4bn and deal B 5bn; cap 7.5bn; a 1bn draw on B is tested against A: 5 ≤ 7.5 → PASS. The real exposure is 10bn. Duplicate counterparties (F1) fragment it further |
| F4 | **blocker** · CONFIRMED | The group key is synthesised from a rowid, and any lookup failure silently (DEBUG log) makes the member its own group, permanently snapshotted. GROUP concentration and CRILC aggregation understate. e2e_r10_d_raroc_rollup.py:248-250 certifies the rowid form, while e2e_global_cashflow.py:130,140 keys the same group by its real reference | PortfolioUpstreamClient.java:81-94 (88, 91, 93); PortfolioService.java:83; MultiDimConcentrationService.java:53; ExportService.java:202-203 | counterparty-service blips while one of three group members is booked → group exposure is split and both the 25% GROUP cap and the CRILC aggregate understate |
| F5 | major · CONFIRMED | CRM pull auto-binds identity on **name alone**, and onto DROPPED records. It picks `matches.get(0)` even when identifiers point at different counterparties, then binds the CRM id → ref permanently in the ingest guard. Javadoc says "Dedup against identifiers" (:38, :122). The e2e header says "no duplicate obligors, ever" (e2e_crm_obligor.py:12-13); its section 3 tests only an identifier match | InitiationService.java:172, 175-181; CrmObligorPullService.java:112-117, 124-132 | (a) US "Acme Steel LLC" links to Indian "Acme Steel Ltd" (Jaccard 1.0). (b) A link to a DROPPED prospect cannot ever be approved (InitiationService.java:317-318) and every re-pull returns it. (c) PAN matches A and GSTIN matches B → silently one of them. Audited as HUMAN `CRM_BORROWER_PULLED` (:134) though no human saw the candidates |
| F6 | major · CONFIRMED | `externalId` is fabricated, not mapped. FEATURE-COVERAGE.md:47 claims "CRM/core ID mapping ✅". e2e_smoke.py:473 asserts only truthiness, so it passes on the fabricated value (a **certifying assertion**) | InitiationService.java:342 | Any consumer treating `externalId` as the CRM id joins to nothing |
| F7 | major · CONFIRMED | A deal's obligor is three unreconciled caller-supplied fields: no existence, agreement, recordType, lifecycle or KYC check. Risk projection resolves by rowid, everyone else by ref, several decision entities by name. The new-business gate is published but its own javadoc says it is unenforced | origination Dtos.java:16-18; OriginationService.java:230-232; ProjectionDepthService.java:666-667 (HEAD); CounterpartyLifecycleController.java:48-54 | `{counterpartyId: B.id, counterpartyRef: A.ref}` → projection uses B's group while limits and exposure use A. A PROSPECT, DROPPED, CLOSED or non-existent ref can be originated, rated and booked |
| F8 | major · CONFIRMED (key) / PLAUSIBLE (impact) | Parent-support identity is checked on the wrong key. "A deal cannot be its own parent" compares deal refs, so a second deal of the same obligor can be its "parent". The parent's group membership is never checked. `requireGroupStructure` checks the structure TYPE only, and `groupReference` is unvalidated free text reported as "Group structure validated" | RatingModifierService.java:372-374; RatingModifierEngine.java:143-152; DealStructureService.java:68, 238-243 | The uplift is anchored on the same obligor's other deal. It still needs a confirm by a different human (RatingModifierService.java:175-179), so this feeds a human gate rather than moving a grade unattended |
| F9 | major · CONFIRMED | Identifier format validation runs on the door that cannot write tan/iec/udyam and is absent on the only door that does. SourcedProfileFieldWriter.java:22-24 says they have "their own governed, format-validating endpoint" (**the javadoc denies the defect**). e2e_hygiene.py:247-265 accepts 200 **or** 400, so it passes on both | CounterpartyService.java:77, 407-421; BorrowerProfileService.java:50-53, 273-275 | `PUT /profile {"udyamRegistration":"UDYAM-1-2-3"}` → 200 and stored |
| F10 | major · CONFIRMED (code) / PLAUSIBLE (500, framework *(not run)*) | Group identity is a non-unique name looked up as if unique. Two same-named groups make an onboarding `groupTag` fail with IncorrectResultSizeDataAccessException. A single same-named group silently absorbs an unrelated borrower. No maker-checker on tagging | V1 `counterparty_groups.name` not unique; RelationshipService.java:146-149; CounterpartyService.java:137 | Create "Acme" twice via `/groups`, then onboard with `groupTag:"acme"` → 500 |
| F11 | major · CONFIRMED | The creation summary's "blockers" (duplicates, external-check HITs) do not block. Approve consults neither, and the UI shows them beside an enabled Promote button. No disposition exists for "these are the same" / "not a duplicate". e2e_smoke.py:438-473 approves p1 while its known duplicate p2 exists | InitiationService.java:279-284 vs 315-344; Counterparties.tsx:848-858 | Approve with an unresolved duplicate → 200 |
| F12 | major · CONFIRMED | Identifier match is same-field only and partly unnormalised. The same CIN in A.registrationNo and B.cin never matches. A GSTIN never matches its embedded PAN. registrationNo is raw. Two divergent name normalisers | InitiationService.java:45-47, 110, 197-215; GroupIdentificationService.java:48-51 | FinExtract sees a GSTIN and CAM a PAN for one company → no match |
| F13 | minor · CONFIRMED | OWNERSHIP_REJECTED audits subject = rowid, while its twin OWNERSHIP_ACCEPTED uses the reference | RelationshipService.java:132 vs :123 | Subject-scoped audit reads miss rejections |
| F14 | minor · CONFIRMED | Stale doc: it says registry/GST/bureau are contract-only and "a registry adapter would populate identity". They are wired, and identity is deliberately refused | INTEGRATIONS.md:96-99 vs SourcedProfileFieldWriter.java:11-25 | A spine designer would assume feeds may write identity |
| F15 | latent · PLAUSIBLE | Vanished-subject recovery re-points one of the two ingest keys a pull writes. `CRM-CREATE-<id>` still names the vanished subject, so the CRM profile is not attached to the recreated subject. Unreachable today (counterparties are never deleted); **reachable once a spine merge re-keys a canonical ref** | CrmObligorPullService.java:111-131, 146-155; CrmFetchSource.java:185 | A merge followed by a CRM re-pull |

**Checked and clean:**

- Identifiers are excluded from every feed.
- Core identifiers are immutable after create (every writer probed).
- Ingest idempotency is enforced by the database.
- AI group identification only suggests, and its actorType follows `modelDrafted`.

---

## 3. What an identity IS (proposed)

- **Party.** One legal entity in the world, identified by an opaque, never-reused **party id**. It is not a Helix relationship, a deal, a CIF or a product-local record.
- **Product record.** Each product's local record (a Helix `Counterparty`, a FinExtract entity, a CAM borrower, an Auto-scoring subject) *links* to exactly one party. A party may have many linked records, including more than one Helix counterparty, but only after a human-confirmed merge.
- **Helix state stays Helix's.** Prospect/obligor, KYC, CDD tier, negative list and lifecycle remain Helix's local state on its own record. The party carries identity facts only.
- **Groups** become parties of kind GROUP, with membership edges that carry history (a later phase).
- **Natural persons** (proprietors, guarantors, UBO persons) are **out of scope** until the owner decides on PII (§12).

### Why the party id must be opaque and must not be derived from a statutory id

- PAN is absent for foreign entities.
- GSTIN is one-per-state.
- A CIN's first character encodes listed (L) / unlisted (U), so the CIN changes when a company lists.
- registrationNo means "CIN" in IN-RBI and "trade licence" in AE-CBUAE.

## 4. Who mints

Recommended: a **party registry module inside counterparty-service**, exposed as `/api/parties`, with an API shaped so it can be extracted into its own service later without the id changing.

- **It sits next to what it needs.** Dedup rules, identifiers, maker-checker, the ingest guard and the audit trail are already in counterparty-service.
- **The backfill can stay in SQL.** It can be a Flyway `INSERT … SELECT` inside one SQLite database. A separate identity service would need a cross-database backfill job, and CLAUDE.md's migration harnesses cannot see that kind of failure.
- **The other three products are consumers.** They submit *claims* and hold the party id as a foreign reference. They never mint.

Alternatives are listed in §12.

## 5. Identifiers already issued

- **`CP-` references are never re-keyed.** They are the audit trail's subject keys (append-only), the ingest guard's `canonical_ref`, and a column in five other services. The party id is added beside them and resolved in one place.
- **`GRP-CP-` references** become the only group key. The rowid forms (`groupId` across services, `"GRP-<n>"` in portfolio) are retired (Phase 0).
- **`externalId`** stops being presented as a mapping (F6).
- **CRM ids** become party-link rows `(product=CRM, local_id=crmId)` with their provenance, instead of a guard key alone.
- **Downstream feeds** (ERM / Finance-GL / CRILC / rating / RAROC) gain a `partyId` field in a **new feed version**. Existing `ExportBatch` rows are idempotent per as-of day and must not change.

## 6. What the migration does to existing rows

CLAUDE.md rules apply throughout.

- **counterparty-service** (floor today **V108.5**; next is V109 unless a parallel unit claims counterparty-service, in which case coordinate a dotted version above the floor before either merges).
  - New tables, created with `CREATE TABLE`: `parties`, `party_identifiers`, `party_links`, later `party_merge_requests`. No `ALTER` of `counterparties` is needed if links live in `party_links`.
  - Backfill is **exactly one party per existing counterparty**, ids minted in SQL. **The migration never merges.** A merge is a credit-consequential human act (it changes group, concentration and CRILC aggregation).
  - Existing conflicts are inserted with `status=CONFLICT` and feed a review queue.
  - The `(type, value)` uniqueness is a **partial** unique index over `BOUND` rows only. A plain unique index would abort startup on existing duplicates (compare V108.5's quarantine pattern).
  - Every `INSERT … SELECT` names every column.
  - `""` and whitespace are treated as absent: quick-onboard rows carry `registrationNo=""`.
  - **Verify against a populated V108.5 database** in the style of `e2e_flyway_migration.py`. A fresh-stack run cannot see this backfill.
- **Other services: no `party_id` columns in early phases.** Their `counterparty_ref` stays the internal foreign key. If one later needs it, add it **nullable** (there is no truthful default) and fill it with an audited runtime job. Flyway cannot join across per-service SQLite files.
- **portfolio `exposure_records.group_ref`.** Existing `"GRP-<n>"` values map to real references only with counterparty-service's data (cross-database). Choose between a governed re-snapshot job and fixing new bookings only (§12). The second option leaves mixed key forms in GROUP concentration.
- **Audit** is never rewritten. A merged-away reference stays resolvable forever as an alias, and subject reads expand aliases.
- **Rebuild footgun.** Do not put a SQL VIEW over `counterparties`. The documented SQLite table-rebuild procedure requires views on the table to be dropped and re-created, so it would add a step every future rebuild of `counterparties` must remember *(behaviour of the bundled SQLite not run)*.

## 7. Dedup when four products can propose the same obligor

- **A claim, not a create.** A product submits `Envelope<PartyClaim>`. New `SourceSystem` values are added: FINEXTRACT, AI_CAM, AUTO_SCORING. The idempotency key is `(product, productLocalId, claimVersion)`, enforced by the database index that already exists.
- **Claims never write `Counterparty` columns and never create a Helix counterparty.** Creating a Helix obligor stays the initiation lifecycle. This preserves the SourcedProfileField principle.
- **Every claimed identifier carries provenance:** HUMAN_ENTERED, REGISTRY_VERIFIED, PRODUCT_ASSERTED or MODEL_EXTRACTED. **A MODEL_EXTRACTED identifier can never bind an identity.** That would let an AI output decide identity, and FinExtract may learn a PAN *from the document it extracts*.
- **Deterministic bind** happens only on an exact match of a normalised, checksum-valid, non-model identifier of a type the `DEDUP_RULES` master marks bind-eligible (strength per type, under maker-checker). It is stamped SYSTEM.
- **Name similarity only ever yields advisory candidates.** This reverses F5.
- **Conflicting identifiers** (PAN → A, GSTIN → B) yield CONFLICT and a human review. Never "pick the first".
- **Cross-type derivations** (PAN = GSTIN[3..12]; registrationNo ≡ CIN in IN-RBI) are labelled `DERIVED` and are never silently equal.
- **One normaliser and validator**, shared by every product's adapter, replaces the two divergent Helix name normalisers and the raw registrationNo.
- **The negative list stays Helix's obligor-creation gate, not a spine function**, and it must fail closed (F2).

## 8. Governance invariants that must stay true (each needs an e2e)

1. **No AI output binds, merges or splits identity.** AI or fuzzy matches are persisted as advisory candidates, and a human confirms them.
2. **Merge and unmerge are maker-checker.** Proposer ≠ approver, returned as `forbiddenAutonomy` 403.
3. **Identity operations leave authoritative figures byte-identical.** Binding or merging leaves every per-deal grade, PD, LGD, EAD, pricing and limit unchanged. A merge's change to aggregates (group, concentration, CRILC) is surfaced as flags for human re-review (the DealRerateFlag pattern), not applied silently.
4. **Every door that creates an obligor runs the same dedup and negative check** (F1), and the negative check fails closed (F2).
5. **Feeds and claims never write identifier columns.**
6. **actorType is a fact about the run.** Deterministic bind is SYSTEM, a confirm is HUMAN, and AI appears only when a model drafted.
7. **Idempotency is enforced by the database.** A replayed claim never creates a second party.
8. **Audit stays append-only.** Aliases resolve and nothing is rewritten.
9. **The audit service joins the caller's transaction.** No `REQUIRES_NEW` (the single-connection pool deadlocks).
10. **Hygiene for every e2e:**
    - every `all()` has a length guard;
    - every negative control uses a fixture that *would* produce a hit if the filter were deleted (for example, two blank-PAN rows that must not form a conflict group);
    - exact-set equality, not membership.

## 9. What cannot be known without the other three codebases

- What each product calls an obligor, its local key format, and whether it has prospect vs obligor states or groups.
- Which identifiers each holds, how normalised and validated, and with what provenance. In particular, whether FinExtract's identifiers are model-extracted.
- Each product's persistence and migration tooling, row counts, and existing internal duplicates.
- What "CAM's one additive column" holds, and what "Workbench" is (ALIGNMENT-DECISIONS.md:76).
- Whether Auto-scoring scores obligors or applications. Helix rates per deal, so an obligor-level score has no single Helix target.
- Network and auth between products, and whether they can reach Helix's gateway. Helix's SQLite single-writer pool limits how many claims one registry can absorb.
- Their audit models. This depends on the still-open "audit ingress vs federate" decision.

## 10. Phases

- **P0 — Helix hygiene the spine depends on** (independent units; each changes behaviour and needs its own e2e):
  - 0.1 Negative check fails closed. The direct-create door gets the negative check and dedup, or is routed through initiation (F1, F2).
  - 0.2 One group key: the counterparty response carries `groupReference`; portfolio stamps it, warns, and refuses rather than fragmenting; e2e_r10_d is corrected (F4, F10, F13).
  - 0.3 CRM pull binds on strong identifiers only, never on name, never onto DROPPED or DISCARDED records; a conflict is refused with candidates; registrationNo is normalised (F5, F12, F15).
  - 0.4 Application identity coherence plus enforcement of the new-business gate (F7).
  - 0.5 Single-name aggregation across every root of a CP-ref (F3).
  - Plus doc and certifying-assertion fixes (F6, F9, F11, F14).
- **P1 — Identifier census (first unit):** read-only. See the first-unit brief.
- **P2 — Party registry:** tables, minting at both create doors, the 1:1 backfill, a resolve API, and the populated-database migration harness.
- **P3 — Claims API for the other products:** SourceSystem additions, provenance, deterministic bind, advisory candidates, a human review queue.
- **P4 — Merge and unmerge:** maker-checker, aliases, audit alias reads, ingest `canonical_ref` re-pointing, re-review flags for aggregates.
- **P5 — Groups as parties:** effective-dated membership, and an end to name find-or-create.
- **P6 — `partyId` on downstream feeds:** a new feed version.
- **P7 — Adoption in FinExtract, AI CAM and Auto-scoring:** outside this repo.

## 11. Risks

| Risk | Why it matters |
|---|---|
| Cross-database backfills are invisible to Flyway and to fresh-stack runs | A broken backfill would pass a fresh-stack gate |
| Many of the 141 suites create counterparties through the direct door | Changing that door (0.1) will ripple across suites; budget for it |
| A merge changes credit-consequential aggregates | It must flag the aggregates for re-review, never recompute them silently |
| Migration numbering | counterparty floor V108.5, risk V108.10, decision V98.50. A parallel unit that claims the same service collides |
| PII | Identifiers stored in clear and shared across products. AES-GCM cannot be used for matching, so cross-product matching may need a keyed hash |
| Rowid instability | `groupId` and `counterpartyId` as cross-service keys break on any database rebuild |
| Load | SQLite single-writer contention once four products submit claims |

## 12. Decisions needed

See `decisionsNeededFromOwner`.

---

## Decisions needed from the owner

1. Who mints the party id.
   - (a) A registry module inside counterparty-service.
   - (b) A new standalone identity service in this repo.
   - (c) An external MDM or one of the other three products.
   - Recommendation: (a). It sits in the same SQLite database as the identifiers, dedup rules, maker-checker and audit, so the backfill stays a single-database Flyway `INSERT … SELECT`. Design `/api/parties` so it can be extracted later without the id changing. (b) forces a cross-database backfill that the migration harnesses cannot see. (c) cannot be assessed: I can't see those codebases.

2. Identifier format.
   - (a) Opaque (for example "PTY-" plus a random Crockford string).
   - (b) Derived from a statutory id.
   - (c) The existing CP- reference promoted to the shared id.
   - Recommendation: (a). PAN is absent for foreign entities, GSTIN is one-per-state, and a CIN changes when a company lists (U to L). (c) welds Helix's prospect lifecycle and the "CP-" prefix onto the other products.

3. What a party is.
   - (a) A legal entity only.
   - (b) Legal entities plus natural persons (proprietors, guarantors, UBO persons).
   - Recommendation: (a) first. Natural persons bring PII-sharing questions across four products, and the UBO person names are encrypted today precisely so they are never matched.

4. When a party is minted.
   - (a) On the first claim that survives deterministic resolution, as PROVISIONAL.
   - (b) Only on Helix obligor approval.
   - (c) On any prospect or claim.
   - Recommendation: (a). (b) leaves the other products without a handle for months. (c) multiplies duplicates at the spine level.

5. Auto-bind policy.
   - (a) A deterministic bind on an exact, normalised, checksum-valid, non-model identifier of a bind-eligible type, set per type in DEDUP_RULES under maker-checker.
   - (b) Always a human.
   - (c) Including name matches.
   - Recommendation: (a). Never (c); F5 is that mistake today. A MODEL_EXTRACTED identifier never binds under any option.

6. Merging duplicates already in Helix.
   - (a) Human maker-checker merge with aliases, an unmerge, and nothing re-keyed.
   - (b) Merge by migration.
   - Recommendation: (a). A merge changes group, concentration and CRILC aggregation, which are credit-consequential, so it must surface re-review flags (the DealRerateFlag pattern) rather than recompute silently. Unmerge is needed because merges will be wrong sometimes.

7. The direct `POST /api/counterparties` door (F1). It is the UI's door and mints an ACTIVE OBLIGOR with no negative check.
   - (a) Route it through initiation, so it creates a prospect.
   - (b) Keep it but apply the negative check and dedup.
   - (c) Leave it as is.
   - Recommendation: (b) now, as a P0 unit, and (a) later. Option (a) ripples through many of the 141 suites that create counterparties this way.

8. Historical portfolio `exposure_records.group_ref` values in the "GRP-<rowid>" form (F4).
   - (a) A governed, audited re-snapshot job.
   - (b) Fix new bookings only.
   - Recommendation: (a). (b) leaves GROUP concentration and the CRILC aggregation mixing two key forms for the same group.

9. CRILC and ERM keys. Should the regulatory CRILC borrower key be the party id, the PAN, or stay the Helix ref?
   - Recommendation: the party id plus PAN in a new feed version. Get regulatory confirmation; I won't guess RBI's requirement.

10. PII across products. Share identifiers in clear, or match on a keyed hash (HMAC) at the product boundary?
    - Recommendation: a keyed hash for cross-product matching, with clear values kept only where they are already held.

11. Audit. This depends on the open "ingress vs federate" decision. Spine events (claim, bind, merge) must carry each product's own actorType whichever way that goes. That needs deciding before P3.

12. Scope of groups. Recommendation: unify Helix's three group key forms in P0, and make groups shared parties only in P5.

## First unit brief

UNIT P1 — read-only identifier census. counterparty-service only, no migration, no write paths.

PURPOSE
Show the owner how many conflicts a real book holds before any minting or backfill design is fixed (decisions 4, 6 and 8). It is purely a read, so it cannot violate an invariant.

SCOPE (files)
- New counterparty-service/src/main/java/com/helix/counterparty/api/IdentityController.java at `@RequestMapping("/api/identity")`. Reachable through the gateway as /counterparty/api/identity/...
- New service/IdentifierCensusService.java.
- New dto/IdentityDtos.java (Java records).
- New scripts/e2e_identity_census.py, registered in the SUITES list in scripts/run_regression.py.

Do not touch:
- helix-common (that would need a `clean` build);
- any entity;
- any migration (the counterparty floor stays V108.5);
- the frontend;
- CRM pull, dedup or the create doors.

Use a native SELECT through JdbcTemplate or EntityManager. Do not use a SQL VIEW: it would add a drop/recreate step to every future rebuild of `counterparties`. Do not use a new table: it would drift from the counterparty columns.

THE QUERY
A UNION ALL over `counterparties`, one branch per identifier. Each row returns:
- id
- reference
- legal_name
- record_type
- lifecycle_status
- kyc_status
- jurisdiction
- id_type
- norm_value = upper(trim(col))
- raw_value
- basis

Types and bases:
- PAN, GSTIN, LEI, CIN and REGISTRATION_NO with basis DIRECT. TAN, IEC and UDYAM with basis DIRECT may be added, labelled as profile-captured.
- Two DERIVED rows:
  - PAN from GSTIN: substr(upper(trim(gstin)), 3, 10), basis DERIVED_FROM_GSTIN.
  - CIN from registrationNo when its normalised value matches the CIN regex and the jurisdiction is IN-RBI, basis DERIVED_FROM_REGISTRATION_NO.
- Every branch has `WHERE col IS NOT NULL AND trim(col) <> ''`. This blank guard is load-bearing: quick-onboard writes registrationNo "".
- Do not exclude any lifecycle status. Report it per member instead. Today's dedup excludes only DISCARDED, and the census must show everything.

ENDPOINTS (all `@Transactional(readOnly = true)`, no audit write, no `X-Actor` required)
- `GET /api/identity/counterparties/{id}/identifiers`: that counterparty's normalised identifiers, with basis.
- `GET /api/identity/resolve?type=PAN&value=...`: every counterparty holding the normalised value under that type, any basis. Unknown type → 400.
- `GET /api/identity/conflicts[?type=]`: every (type, norm_value) held by ≥ 2 distinct counterparties, listing members with basis and lifecycle status. Plus a summary: identifiersIndexed, conflictKeys, counterpartiesInConflict, directOnlyConflicts, derivedOnlyConflicts.
- Mark every output deterministic (`deterministic: true`). There is no AI anywhere in this path.

E2E (run-unique suffix; fixtures created through the direct POST /counterparty/api/counterparties door unless stated)
Build valid PANs with the format ^[A-Z]{5}[0-9]{4}[A-Z]$ and the run suffix encoded. Build GSTINs only if you implement the GSTIN checksum in the fixture; otherwise put the derived case on a prospect whose GSTIN passes the CHECKSUM rule.

1. Fixture:
   - A and B share a PAN, with different names and countries.
   - C has a unique PAN.
   - D and E have no PAN and registrationNo "" (the quick-onboard shape).
   - F and G have registrationNo "u12345abc " and "U12345ABC".
   - H has a GSTIN whose embedded PAN equals A's PAN.
   - Assert the preconditions explicitly: two or more rows with a blank PAN, and two or more with registrationNo "".
2. `resolve(PAN, A.pan)`: the set of ids equals exactly {A, B, H}. A and B have basis DIRECT, H has DERIVED_FROM_GSTIN.
3. `resolve(PAN, C.pan)`: exactly {C}. This is a non-empty positive control. C must appear in no conflict group.
4. `conflicts`: contains a PAN group whose members include {A, B, H} and a REGISTRATION_NO group containing {F, G}. It contains NO group whose norm_value is "" or null for any type. Because of the precondition in step 1, deleting the blank filter would make this assertion fail, so it is a real negative control and not a count of zero.
5. `resolve` with an unknown type → 400.
6. Read-only proof, done after steps 2-5:
   - GET each fixture counterparty before and after; the JSON is byte-identical.
   - /counterparty/api/audit/subject for A has the same count before and after.
   - No new rows are listed by /counterparty/api/ingest guarantee or audit for these subjects.
7. Guard every `all()` with a length check first. Use exact-set equality, not membership.

BUILD AND ACCEPT
- `mvn -q -pl counterparty-service -am package -DskipTests`.
- The new suite is green, and the full `scripts/run_regression.py` stays green with no other suite's count changed.
- `ls counterparty-service/src/main/resources/db/migration` is unchanged.
- Report the suite's actual assertion count only from a run you made.
- Out of scope, so do not fix them here: F1-F15, any minting, any UI. Name any of them you trip over in the PR text.

## Estimated units

About 17 Helix units, plus at least 3 outside this repo whose size is unknown.

- P0 Helix hygiene: 5 units. Negative-check fail-closed plus the direct door (F1/F2); one group key (F4/F10/F13); CRM strong-identifier binding (F5/F12/F15); application identity coherence plus the new-business gate (F7); single-name aggregation across roots (F3). The doc and certifying-assertion fixes (F6/F9/F11/F14) fold into these.
- P1 identifier census: 1 unit (the first unit; read-only, no migration).
- P2 party registry, mint and 1:1 backfill, with the populated-database migration harness: 2 units.
- P3 claims API for the other products: 3 units.
- P4 merge and unmerge, with aliases and re-review flags: 3 units.
- P5 groups as parties: 2 units.
- P6 versioned partyId on downstream feeds: 1 unit.
- P7 adoption in FinExtract, AI CAM and Auto-scoring: at least 1 unit per product, size unknown (not in this repo).

P0 units can run in parallel only if they claim different services' migrations. 0.2 and 0.5 touch portfolio and limit; 0.1 and 0.3 both touch counterparty-service and must be sequenced or coordinated. P1 can start immediately and in parallel with P0, because it changes no write path and adds no migration.
