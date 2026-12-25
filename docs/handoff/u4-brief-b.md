# Fast build, week U4, lane b: brief

Read `docs/handoff/u4-brief-common.md` first. Its rules bind this lane, and where this brief and it differ, it wins. It carries forward the U3 common brief's Ground rules, Coordination, Verification and Handoff §1–§9 (`docs/handoff/u3-brief-common.md`).

**Lane b: e-sign and e-stamp for generated documents, through an approved provider.** "Provider" here means a licensed electronic-signature or electronic-stamping service; nothing in this lane names a real one (BUILD-PLAN `docs/rfp/BUILD-PLAN-U1-U5.md:266`, `:419`). The lane covers:
- **Governance in helix-common.** Two new master types, each with ONE validator run at submit, at approval and again on every read:
  - `ESIGN_PROVIDER/<CODE>`: the provider's endpoint, licence, contract and approval;
  - `ESIGN_POLICY/DEFAULT`: the switch, the eligible templates, the signing methods and the caps.
- **A new `ESIGN` egress channel** in `LlmEgressPolicy`. A provider is called only with TWO keys, as for CBS, BROKER and DATA: an APPROVED provider record AND its exact host on the ESIGN channel.
- **The adapter** in a new decision-service package `esign/`:
  - a signing request is a named person's act on a CONFIRMED (or ISSUED) generated document;
  - the provider's answers are DMS evidence;
  - the signed artefact is a NEW stored document with its own sha256, beside the confirmed original, never a change to it.
- **e-stamp** (Tier 2) on the same adapter. The duty amount is ENTERED and authorised by two people; Helix never computes stamp duty.
- **Tests** on a new stub, `scripts/esign_provider_stub.py`, bound to an OS-assigned port.

**Shipped OFF, and enabling waits for legal review.**
- **What ships:** the adapter, its governance and its suite on a stub.
- **What is OFF:** `ESIGN_POLICY/DEFAULT` ships `enabled: false` and `illustrative: true`. No `ESIGN_PROVIDER` record ships (the CBS precedent, `CbsWritebackSeeder.java:18`: "No `CBS_ENDPOINT` record is seeded"). The ESIGN egress list is loopback.
- **Who switches it on:** the bank, by maker-checker, after its own legal review (owner decision Q7, `BUILD-PLAN-U1-U5.md:566`: "No Aadhaar number is stored or used as an ID type … e-sign only through a licensed provider. Legal review before U4b."). The handoff states this in its first paragraph.
- **Where real records go:** a provider record with a real host belongs on a client branch (`client/<name>`), never on base (`BUILD-PLAN-U1-U5.md:510`).

**No national identifier, ever.**
- Helix never sends, receives, stores, logs or audits a signer's national ID number. No ID type is added anywhere.
- The signer authenticates with the provider directly; the provider's ceremony is its own.
- What Helix keeps from the signer side is EVIDENCE: the provider's answer bytes in the DMS, and refs, codes, hashes and timestamps on its own rows.
- An answer carrying an identifier-shaped run of digits is refused BEFORE a byte of it is kept (item 8).

**Nothing of record moves.**
- The confirmed `GeneratedDocument` (html, status, confirmedBy, confirmedAt, clauses, languages) stays byte-identical. So do its execution package and signatories, every figure of record and the application's status.
- The facade e-sign path of the execution tracker (`DocumentExecutionService`) is untouched. `e2e_doc_execution` passes unchanged.

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u4-b-esign-estamp`, cut at `<cut>`.
- **Migrations:** block decision `V99.8.530`–`539`. Tier 1 uses `V99.8.530` and Tier 2 uses `V99.8.531`, each with its PostgreSQL twin. Config needs no migration.
- **Seeder:** config `@Order(51)`, one seeder, `EsignSeeder`. It is needed: the policy record must exist so that the shipped state is a governed OFF, not an absent record.
- **Handoff:** `docs/handoff/u4-lane-b.md`.
- **Dependencies:** Q7, handled as above (the lane ships OFF). None on any other lane's code.
- **Off limits:** U2 lane d's `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md` and the PAN_VERIFY / CKYC domain data. Leave the FinExtract ICON template alone.

**What this lane builds on.** Anchors were measured at `cd91fc72`. Re-check each one verbatim at `<cut>`; where they moved, the quoted TEXT is the anchor.
- **Floors.**
  - decision `db/migration` and `db/migration-postgres` both top out at `V99.8.450__u2f_committee_meetings.sql`; the U3 lane c claim is `V99.8.480`–`489`. `V99.8.530` sorts above both.
  - Config seeder orders 20–37, 40, 42, 43 and 60 are in use; U3 claims 44–49; U4 takes 50–55 in lane order, and this lane takes 51.
- **Generated documents.**
  - `GeneratedDocument` (`decision-service/.../entity/GeneratedDocument.java`): table `generated_documents`, `status` `:77` (`DRAFT | CONFIRMED | ISSUED | WITHDRAWN`), the withdrawn fields `:94-98`, `isModelAuthored()` `:139-146`.
  - `DocGenService.java`:
    - `ALLOWED_STATUS` `:51` and `CONFIRM_LOCKED_STATUS = Set.of("CONFIRMED", "ISSUED")` `:59`;
    - `KeyedLock.register("generated-document")` `:73`;
    - `confirm` `:716-727` and `confirmLocked` `:729-764` (maker ≠ checker 403);
    - `withdraw` `:812-869`, which locks `generated-document` at `:819` and needs a third person on a locked document;
    - `get` `:877`.
  - `DocGenController.java`: confirm `:89-93` and withdraw `:101-106`.
- **The facade execution tracker.**
  - `DocumentExecutionService.java`: `ENROLLABLE_SOURCE_STATUS` `:53-54`. `setStatus` `:192-215` stamps a facade `ESN-` envelope id on SENT (`:203-205`, through `newEnvelopeId()` `:402-404`, `"ESN-" + randomAlnum(10)`) and makes no external call. `receiveWithUpload` `:242-263` stores the executed file under DMS subject `ExecutionDocument`.
  - **How an execution row names its source.** `createPackage` (`:76-108`) stores each document's `docRef` string trimmed. `requireEnrollableSource` (`:310-323`) parses it as a `GeneratedDocument` id. A non-numeric (external) ref, and a numeric one naming no `GeneratedDocument`, are ALLOWED and never verified. So an execution row is tied to a generated document ONLY through a numeric `docRef` that resolves. There is no generated-document id column.
  - `DocumentExecution.java` (`document_executions`): `docRef`, `status` `:52`, `esignEnvelopeId` `:56`.
  - `Signatory.java` (`signatories` `:21`): `documentId` `:34` (the execution row), `signatoryName` `:37`, `side` `:43` (INTERNAL | CUSTOMER), `status` `:46` (PENDING | SIGNED). There is no sequence column: the facade lists them by id ascending (`findByDocumentIdOrderByIdAsc`). `addSignatory` (`:131-149`) can add a row at any time, and its audit already carries the name.
  - `DocumentExecutionController.java` `/api/execution` `:33`, signatories `:58-66`.
- **Printing.** `PrintService.renderDocument` `:76-110` renders HTML for the browser, with a nonce CSP. That page is not byte-reproducible, so this lane never signs a print render (Decision 3). There is no server-side PDF renderer.
- **The adapter pattern to copy** (Theme T2, the commodity broker):
  - `CommodityBrokerRegistry.java`: strict registry read, `MASTER_TYPE` `:20`.
  - `CommodityBrokerHttp.java`: the named client `decision.commodity-broker`, redirects NEVER, a body cap (`docs/HTTP-CLIENT-INVENTORY.md:135`).
  - `CommodityMurabahaService.java`: the two-keys javadoc `:60-95`, `SUBJECT` `:103`, the order answer stored before it is read `:340-356`, the confirmations `:515-530`.
- **DMS** (helix-common `dms/`).
  - `DocumentStoreService.store(subjectType, subjectRef, filename, contentType, content, actor)` `:50` and `storeAsService` `:61-66` both run E1.
  - `notServedBecause` `:126`; `verify` `:220`.
  - `PdfForensics` reads a signed PDF (`/ByteRange` + `/Sig`, `:100`) as advisory evidence.
  - `StoredDocument` has no derived-from column. This lane does not add one: that would need a migration in every service.
- **Egress.** `LlmEgressPolicy.java`:
  - `enum Channel { LLM, OCR, SCAN, DATA, CBS, BROKER }` `:69` (the two-key javadoc `:60-67`);
  - the constructor boot lists `:97-117`;
  - the two `bootOnly` overloads `:135-143`;
  - the BROKER comment `:145-148`, its initializer `:149-151` and setter `:158-162`;
  - `bootKey` `:164-174` (`return switch (channel) {` `:166`, `case BROKER` `:167`, `case CBS` `:172`).
  - The `LLM_EGRESS_ALLOWLIST` validator accepts any `Channel.values()`, so an ESIGN approval record needs no validator change.
- **Policy pattern.** `CbsEndpointPolicy.java` (closed KEYS, `problems`, `validate`, `requireGlobal`). For the URL, host and secret-key rules, copy `IslamicFacilityMasterValidator.validateBroker` `:208-279` (`LOOPBACK` `:201`, `SECRET_KEY` `:203-204`).
- **Config.**
  - `MasterController.gate()` `:103-178`: `ProjectionValidationPolicy.validate` `:137`; `ChannelIntakePolicy` `:172`, `CbsEndpointPolicy` `:173` (U3 lane d inserts after `:173`).
  - `MasterDataService.submit` `requireGlobal` block `:101-112`, which is the integrator's.
  - `MasterSeeder` seeds one `ACTION_ROLE` per `ProtectedAction` (`:944-953`). A new action is therefore an IN-FORCE seed (`config/base-posture/README.md`).
  - Seeder pattern: `CommitteeMeetingSeeder` (`@Order(43)`), which validates through `problems` before `seedIfAbsent`.
- **RBAC.** `ProtectedAction.java`: `DOCUMENT_INTEGRITY_DISPOSITION` `:232-239`, `POLICY_LIBRARY_GOVERN`'s javadoc `:240`, `COMMODITY_MURABAHA_TRADE` `:457`, the last entry `:478`. U3 lane d inserts after `:306`.
- **Ingest.** `SourceSystem.java`: `APPLICATION_INTAKE,` `:100`, the COMMODITY_BROKER javadoc `:101`, `COMMODITY_BROKER` with no trailing comma `:108`. `ExternalDataDomains.java:215` lists `SourceSystem.values()` in a refusal message.
- **Scripts.**
  - `airgap_check.py`: docstring `:26`, `check_broker_egress` `:216-228`, the live COMMODITY_BROKER block `:602-617`, `run()` `:620-634` (`lists = check_egress(...)` `:622`, `lists.update(check_broker_egress(...))` `:623`).
  - `e2e_airgap_check.py:97`, the EGRESS_BROKER plant.
  - `_ai_safety_harness.py`: `free_port` `:76`, `Stack` `:168`, `make_counterparty` `:532`, `make_deal` `:543`, `figures_of_record` `:567`, `state_of_record` `:591`, `audit` `:616`.
  - `e2e_commodity_murabaha.py`: decision env `:201`, the LOCALNAME / OFFSITE egress pair `:313-314`.
  - `e2e_doc_execution.py`: the generate / confirm / package fixture `:100-160`.
  - `run_regression.py`: `e2e_doc_execution` `:172`, `e2e_doc_compare` `:173`, `e2e_commodity_murabaha` `:310`; `e2e_lifecycle_rekyc` `:338` stays LAST (`:384-385`).
  - `check_masters_catalogue.py`: `AUTHORED_ONLY` `:35-39` (U3 lane c adds `INDUSTRY_OUTLOOK` there).
- **Frontend.**
  - `frontend/src/pages/Masters.tsx`: the "Documents, CAD & CAM" family `:67-77` (`NOTING_TYPE` `:75`, `OCR_LANGUAGES` `:76-77`).
  - `frontend/src/api.ts` `execution` block `:1991-2007`; the screen is `frontend/src/pages/Execution.tsx`.
- **Docs.** `docs/INTEGRATIONS.md`: `### 2g.` `:705`, `### 2h.` `:798`, `### Outbound read: Power BI` `:846`. `docs/DEPLOYMENT-AIR-GAPPED.md`: the commodity-broker posture row `:22`.

**Priority and cut lines.**
- **Tier 1 (must):** items 1–12. Items 1, 2 and 6 ship together or none ships: a policy that names a provider no channel can reach, or a channel with no governed record, is half a key. If item 8 (refresh and landing) is cut, item 7 is cut too, and the validator refuses `enabled: true` (400 "e-sign requests are not built in this release").
- **Tier 2:** items 13–15 (e-stamp, cancel and the refresh sweep, the withdraw guard). If item 13 is cut, `ESIGN_POLICY` refuses `stamp.enabled: true` and any `stampBeforeSign` template (400 "e-stamp is not built in this release"), so no policy can demand a stamp the code cannot take. Item 15 ships only with item 14 (item 15).
- **Tier 3:** item 16 (apply a completed signing to the execution tracker).
- **Tier 4 (cut first):** item 17 (screens). The API stays complete without them.

No tier turns anything ON. The policy ships disabled, no provider ships, and the only path to a call is the bank's own maker-checker approval of a provider record plus its host on the ESIGN channel, after legal review.

### Items

1. **Governance classes** (helix-common, new package `com.helix.common.dms.esign`; no existing `dms/` file is edited). The build is a `clean` build: config and decision both embed it. Verify the deployed classes with the `javap` recipe in CLAUDE.md.
   - **`EsignContract`** holds the constants and the pure checks:
     - `CONTRACT = "helix.esign/1"`;
     - the closed answer schemas (item 8);
     - the closed signing-method vocabulary `METHODS = [REMOTE_ONE_TIME_CODE, CERTIFICATE_TOKEN]`. Methods name how a signer authenticates to the provider, never an identifier or a national scheme. Which scheme a licensed provider runs behind them is its licence's matter, recorded on the provider record's `licenceReference`;
     - `identifierRun(byte[] utf8)`: true when the text holds a run of 12 or more digits, with at most one space or hyphen between digits (`(?<!\d)(?:\d[ -]?){11,}\d(?!\d)`). It answers yes or no, never the digits or where they are;
     - `REFERENCE = [A-Za-z][A-Za-z0-9._-]{0,63}` for an envelope or signer reference.
     - **Digests in every answer are base64** (RFC 4648, padded, 44 characters) of the 32-byte sha256, never hex. A 64-character hex digest holds a run of 12 digits about one time in five, which the screen would refuse; a base64 digest almost never does. Helix decodes and compares bytes. A provider reference holding a 12-digit run is refused by the same screen, and the contract says so.
   - **`EsignProviderPolicy`** (`ESIGN_PROVIDER`). It follows the `CbsEndpointPolicy` shape: closed `KEYS`, `problems(key, payload)`, `validate(type, key, payload)` and `requireGlobal(type, key, jurisdiction)`.
     - **Keys:** `active`, `approved`, `label`, `contract`, `baseUrl`, `host`, `licenceReference`, `licenceExpiry` (ISO date), `capabilities` (subset of `ESIGN`, `ESTAMP`), `methods` (subset of `METHODS`), `illustrative`, `note`.
     - **The record key** matches `[A-Z][A-Z0-9_]{2,31}`.
     - **An unapproved record** may carry `baseUrl ""` / `host ""`.
     - **An approved record needs:**
       - `contract == CONTRACT`;
       - `baseUrl` https, or http only to a loopback host (`LOOPBACK` rule);
       - `host` equal to the baseUrl's host, exact and lower-case;
       - no userinfo, query or fragment;
       - `licenceReference` (1–120 chars) and a `licenceExpiry`;
       - at least one capability and one method.
     - **Always refused:** any key matching the `SECRET_KEY` rule (`IslamicFacilityMasterValidator.java:203-204`), and any key not in `KEYS`. A credential is never a master field (open question B8).
     - **At read only:** `licenceExpiry` before today makes an approved record NOT approved (`ESIGN_PROVIDER_LICENCE_EXPIRED`). It is not refused at submit, so an expired record can still be authored and switched off.
   - **`EsignPolicy`** (`ESIGN_POLICY/DEFAULT`, the only key).
     - **Keys:** `enabled`, `illustrative`, `templates` (DOC_TEMPLATE codes eligible to be sent), `methods` (subset of `METHODS`), `maxSigners` (1–10), `maxAttempts` (1–10), `maxAnswerBytes` (1 KB – 256 KB), `maxArtefactBytes` (1 KB – 20 MB, a hard ceiling in code), `stamp` (`{enabled, articles: [{code, label}], stampBeforeSign: [template codes]}`, item 13), `note`.
     - **`enabled: true` needs** at least one template and one method.
     - **Refused:** an unknown key, at any depth.
   - **Hook** both validators in `MasterController.gate()` as TWO lines directly after `com.helix.common.policy.ProjectionValidationPolicy.validate(masterType, recordKey, payload);` (`:137`), before the D3 / E2 comment (`:138`). They are well away from U3 lane d's line after `:173`.
   - **`requireGlobal`** for both types is the integrator's (`MasterDataService.java:101-112`). The lane proposes the two lines in handoff §9: after `CommitteeMeetingPolicy.requireGlobal` in `submit` (`:112`) and at the same place in `approve`. Until they land, the decision reader refuses a jurisdiction-carrying ACTIVE record (`ESIGN_RECORD_NOT_GLOBAL`, item 6), as the U3 common brief requires.
2. **The ESIGN egress channel** (`LlmEgressPolicy.java`, one file, four hunks, each at least one unchanged line from U4 lane a's FILING hunks; see Risks).
   - **H1, the enum** `:69`: `public enum Channel { LLM, OCR, SCAN, DATA, CBS, BROKER, ESIGN }`. U4 lane a edits the same line. The integrator writes `{ …, BROKER, FILING, ESIGN }`.
   - **H2, the javadoc** `:60-67`: one sentence after "an approved {@code COMMODITY_BROKER}." naming ESIGN and `ESIGN_PROVIDER`.
   - **H3, the boot list:** a comment, an instance initializer `boot.put(Channel.ESIGN, hosts(LOOPBACK_DEFAULT));` and a setter `setEsignHosts(@Value("${helix.llm.egress.esign-allowed-hosts:${HELIX_ESIGN_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}") String)` that logs the list. They go as one block between `bootOnly`'s closing brace (`:143`, then the blank `:144`) and the Theme T2 BROKER comment (`:145`), so this lane inserts BEFORE the broker block and lane a (expected) after it.
   - **H4, `bootKey`:** `case ESIGN -> "helix.llm.egress.esign-allowed-hosts";` between `return switch (channel) {` (`:166`) and `case BROKER` (`:167`). The switch is exhaustive, so H1 and H4 compile only together.
   - No `application.yml` edit: the `@Value` default carries the property (U3 common brief, "Files no lane edits").
3. **The action** (`ProtectedAction.java`): `ESIGN_REQUEST("esign-request", Set.of("CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN"))`, with a javadoc. It goes directly after `DOCUMENT_INTEGRITY_DISPOSITION` (`:237-239`, ending `"RISK_OFFICER", "ANALYST")),`) and before `POLICY_LIBRARY_GOVERN`'s javadoc (`:240`). That is far from U3 lane d's `:306` and from the end `:478`.
   - It gates send, re-send, refresh and cancel. The gate is the hard `ActorDirectory.require` behind a person-only check (`principalKind` HUMAN, else 403 `forbiddenAutonomy`).
   - Step-up: the action is not on the step-up list. A bank can add it through `LOGIN_POLICY`, because the gate calls `require`, which calls `requireStepUp`.
   - `MasterSeeder` seeds its `ACTION_ROLE` record from the enum (`:944-953`), so `config/base-posture/in-force.d/u4-b.json` declares `ACTION_ROLE/esign-request` with its reason (item 12).
4. **The seeder** (`config-service/.../seed/EsignSeeder.java`, `@Order(51)`, absent-only on the `CommitteeMeetingSeeder` pattern).
   - It seeds `ESIGN_POLICY/DEFAULT`, global, after `EsignPolicy.problems` returns none:
     `{enabled: false, illustrative: true, templates: [], methods: ["REMOTE_ONE_TIME_CODE", "CERTIFICATE_TOKEN"], maxSigners: 4, maxAttempts: 3, maxAnswerBytes: 65536, maxArtefactBytes: 10485760, stamp: {enabled: false, articles: [], stampBeforeSign: []}, note: "Illustrative and OFF. Enabling e-sign waits for the bank's legal review (owner decision Q7) and an approved ESIGN_PROVIDER with its host on the ESIGN egress channel."}`.
   - It seeds NO `ESIGN_PROVIDER` record. `ESIGN_PROVIDER` therefore goes in `check_masters_catalogue.py`'s `AUTHORED_ONLY`, with its reason (item 12).
   - It seeds no `EMAIL_TEMPLATE` or route: this lane sends no notice (Decision 12).
   - `e2e_base_posture` classes the policy ILLUSTRATIVE (and SHIPPED_OFF), so it needs no in-force declaration. Only the action of item 3 (and Tier 2's two actions) need one.
5. **Migration `V99.8.530__u4b_esign_requests.sql`** with its twin `db/migration-postgres/V99.8.530__u4b_esign_requests.sql`. Both are new tables only; no existing table is touched. Style: the V99.8.450 committee migration (`integer` ids on SQLite, `bigint` / `text` / `timestamptz` on PostgreSQL, a nullable `open_key` unique index, "Twin of …" comments).
   - **`esign_requests`** columns:
     - `id`; `request_ref` (unique; the numeric id as text, no letter prefix: a new `"<PFX>-" +` generator would have to join `PromptNormaliser.PREFIXES`, U4 common brief); no kind column (e-stamp rows live in their own table, `estamp_requests`);
     - `generated_document_id`, `execution_document_id`, `template_code`;
     - `source_sha256` (64), `source_document_id` (the DMS signing copy);
     - `signer_ids` (clob, a JSON list of `Signatory` ids), `signers_sha256` (64), `method`;
     - `provider_code`, `provider_version`, `policy_version`;
     - `status`, `status_reason`, `open_document_key` (nullable, unique: the generated document id while the request is open, NULL once terminal);
     - `envelope_ref`, `attempts` (`DEFAULT 0 NOT NULL`);
     - `requested_by`, `requested_at`, `sent_at`, `completed_at`;
     - `signed_document_id`, `signed_sha256`, `last_evidence_document_id`, `redelivery_differs` (`DEFAULT 0 NOT NULL` / `DEFAULT false NOT NULL`);
     - `created_at`, `updated_at`.
     - It holds NO signer name, contact detail or identifier (Decision 7).
   - **`esign_steps`** (append-only) columns: `id`, `request_kind` (`ESIGN`; Tier 2 adds `ESTAMP`, whose `request_id` names an `estamp_requests` row), `request_id`, `seq` (unique with `request_kind` and `request_id`), `kind` (`SEND` | `RESEND` | `REFRESH` | `ARTEFACT` | `CANCEL`; Tier 2 adds `AUTHORISE` and `CERTIFICATE`), `outcome`, `http_status`, `answer_sha256`, `evidence_document_id`, `actor`, `at`, `note` (a code and a sentence; never a body, name or digit run).
   - **Indexes:** `request_ref` unique; `open_document_key` unique; `(generated_document_id)`; `(request_kind, request_id, seq)` unique (`request_kind` says whether `request_id` names an e-sign or, with Tier 2, an e-stamp row; one shape from V99.8.530 on, so Tier 2 changes no index). Re-create nothing (no rebuild).
   - Static check: `python3 scripts/check_migration_parity.py`. The rows-present harnesses do not apply (no existing table is touched); say so in the handoff.
6. **Registry and HTTP** (decision `esign/`).
   - **`EsignRegistry`** reads `ESIGN_POLICY` and `ESIGN_PROVIDER` STRICTLY from config-service's `GET /api/masters/{type}` (ACTIVE records only). An outage is 502 `ESIGN_REGISTRY_UNAVAILABLE`, nothing sent.
     - **Its own named client, because the row pins versions.** `UpstreamClient.MasterRecordDto` (`UpstreamClient.java:187-188`) has NO `version` field, and `mastersStrict` (`:241-251`) returns that DTO. So the registry cannot use it, as `CommodityBrokerRegistry` does, and still fill `provider_version` / `policy_version`. Copy `ChargesService` instead: its own client `HelixRestClients.named("decision.charges.config")` (`ChargesService.java:92-94`) reads maps carrying `recordKey`, `jurisdiction`, `version` and `payload` (`:635`, `version()` `:704-705`). The registry's client is `decision.esign.config` (connect 3 s, read 8 s, as there). `UpstreamClient.java` is not edited.
     - **Every read re-runs the helix-common validator.** An invalid policy is 409 `ESIGN_POLICY_INVALID`; an invalid provider is not approved, with its problems listed.
     - **Lines and jurisdictions.** The master engine keys a record by (type, key, jurisdiction), so "two ACTIVE lines of one key" means a global line plus a jurisdiction line (or two jurisdiction lines). The precedence is fixed:
       - one ACTIVE line, and it carries a jurisdiction: `ESIGN_RECORD_NOT_GLOBAL`;
       - two or more ACTIVE lines of one key: `RECORD_AMBIGUOUS`, whatever their jurisdictions (the `CbsEndpointPolicy` precedent);
       - for `ESIGN_PROVIDER` the refusal holds every request naming that key; for `ESIGN_POLICY` ANY line other than the one global `DEFAULT` holds every request (409, nothing sent).
       - The master engine has no retire act (`MasterController` offers submit, bulk, approve and reject only). An ACTIVE jurisdiction line therefore cannot be removed through the API, and the suite plants these cases only on throwaway `ESIGN_PROVIDER` keys (item 11, section 1).
     - **`approved`** means: `approved`, `active`, contract matched, licence not expired, valid, one global line.
   - **`EsignProviderHttp`** follows `CommodityBrokerHttp`:
     - the named client `HelixRestClients.named("decision.esign-provider")`, JDK transport with `followRedirects(NEVER)`;
     - a per-exchange timeout `EXCHANGE` (10 s);
     - the body read up to the policy's `maxAnswerBytes`, or `maxArtefactBytes` for the artefact, then `overCap`;
     - `Answer(status, body, overCap, contentType)`.
     - **Paths** are built from the APPROVED `baseUrl` plus a `REFERENCE`-checked envelope ref, never from a URL in an answer:
       - `POST /envelopes`;
       - `GET /envelopes/{ref}`;
       - `GET /envelopes/{ref}/artefact`;
       - Tier 2: `POST /envelopes/{ref}/cancel`, `POST /stamps`, `GET /stamps/{ref}`, `GET /stamps/{ref}/certificate`.
     - **Headers:** `Idempotency-Key: <request_ref>` on every POST, and `Content-Type: application/json`. Nothing else: no authentication (B8).
   - **The egress check** `egress.check(Channel.ESIGN, baseUrl)` runs before EVERY call: send, re-send, refresh and artefact. A refusal is 409 `ESIGN_PROVIDER_EGRESS_REFUSED`, audited `ESIGN_EGRESS_REFUSED` (SYSTEM), with no byte sent.
7. **The signing request.**
   - **The door.** `POST /decision/api/esign/requests` with the closed body `{executionRef, executionDocumentId, providerCode, method}`. An unknown key is 400. X-Actor is REQUIRED with no default (400). A non-person is 403 `forbiddenAutonomy`; a role without `esign-request` is 403.
   - **Reads before the write** (no transaction):
     - the policy is read strictly; `enabled: false` is 409 `ESIGN_DISABLED`;
     - the provider must be approved (409 `ESIGN_PROVIDER_NOT_APPROVED` / `ESIGN_PROVIDER_LICENCE_EXPIRED` / `RECORD_AMBIGUOUS` / `ESIGN_RECORD_NOT_GLOBAL`, 404 `ESIGN_PROVIDER_UNKNOWN`) and hold `ESIGN`;
     - the method must be in policy ∩ provider (409 `ESIGN_METHOD_NOT_ALLOWED`);
     - the egress check (item 6);
     - **the source, as a scalar.** The execution row is read by `(executionRef, executionDocumentId)` (404 when absent) and only its `docRef` is kept. A `docRef` that is not a decimal id, or one that names no `GeneratedDocument`, is 409 `ESIGN_SOURCE_NOT_GENERATED` ("only a document Helix generated and confirmed can be sent for e-sign"), nothing written. The facade allows such rows (`requireEnrollableSource` `:310-323`), so this lane must refuse them itself. The resulting `generatedDocumentId` is what every lock below is keyed by.
   - **The transaction.**
     - **The first statement** is ONE `keyedLock.lockAll([Key("esign-document", genId), Key("generated-document", genId)])`, with the Long id as the key (the same key `DocGenService.withdraw` locks at `:819`; `KeyedLock.Key` hashes `String.valueOf(key)`).
       - `esign-document` is registered with `KeyedLock.register` in the lane's class.
       - `generated-document` is already registered by `DocGenService.DOC_LOCK` (`:73`, package-private). The lane calls `KeyedLock.register("generated-document")` again in its own class, which is idempotent; it never reaches into `DocGenService`.
       - Holding `generated-document` serialises the request with `withdraw` (and confirm): a withdraw cannot commit between the status read below and the row's write. On SQLite both are no-ops under the single writer; on PostgreSQL this is what makes the check hold.
     - **Then the reads.** The execution row is re-read; its `docRef` must still equal the pre-read (409 `ESIGN_SOURCE_MOVED` otherwise). Then the `GeneratedDocument` is read.
     - **The document** must be `CONFIRMED` or `ISSUED` (409 `ESIGN_SOURCE_NOT_CONFIRMED`), and its template must be listed (409 `ESIGN_TEMPLATE_NOT_ELIGIBLE`).
     - **The signers** are the execution row's `Signatory` rows in id order, at least one, at most `maxSigners`, all PENDING (409 `ESIGN_NO_SIGNATORIES` / `ESIGN_TOO_MANY_SIGNATORIES` / `ESIGN_SIGNATORY_ALREADY_SIGNED`). `seq` is the 1-based position in that order; `Signatory` has no sequence column.
       - A signatory name holding an identifier-shaped run (`EsignContract.identifierRun`) is 409 `ESIGN_SIGNATORY_NAME_NOT_SENDABLE`, naming the signatory id, never the name. This keeps the "no national identifier is sent" rule true on the way out, and it keeps a provider's echo of the name from tripping the answer screen on every refresh.
       - A signatory added to the execution row AFTER the request is not part of it: the request covers the pinned `signer_ids` only, and Tier 3's apply touches only those.
     - **One open request per document** (409 `ESIGN_REQUEST_OPEN`, naming its ref), backed by the unique `open_document_key`. A PostgreSQL 23505 answers 409.
     - **With Tier 2,** a template on `stampBeforeSign` with no COMPLETED stamp is 409 `ESTAMP_REQUIRED`.
     - **The signing copy.** The row is saved first, so that its id gives the `request_ref` the copy is filed under; the copy's id is then written to `source_document_id` in the same transaction. `html.getBytes(UTF_8)` is pinned by sha256 and stored with `documentStore.store("EsignSource", <request_ref>, "<docRef>-signing-copy.html", "text/html; charset=utf-8", bytes, actor)`, which joins this transaction (`DocumentStoreService.store` is a plain `@Transactional`; E1's `check` runs in it).
       - A quarantined copy is NOT rolled back. The row commits `FROZEN` `ESIGN_SOURCE_QUARANTINED` (terminal, so the open slot stays free), the stored copy and its integrity report are kept as evidence, and the door answers 409 naming the ref after the commit. Nothing is sent. A rollback would erase the quarantine record and leave the stored bytes orphaned.
     - **The row** is written `PENDING_SEND`, holding `signer_ids`, `signers_sha256` (a sha256 over the canonical `[seq, name, side, method]` list) and the pinned provider and policy versions (read through `decision.esign.config`, item 6). The step is `SEND`. The audit is `ESIGN_REQUESTED`, HUMAN, with ids, refs, codes and hashes only.
   - **The post** happens after commit, with no transaction open. The body is:
     `{contract, requestRef, document: {filename, contentType, sha256, bytesBase64}, signers: [{seq, name, side, method}], licenceReference}`.
     The signer names leave Helix ONLY here, to the approved provider.
   - **The mark** is its own transaction: `KeyedLock("esign-request", ref)`, then the row is re-read. A status set meanwhile is never overwritten (`ALREADY_DECIDED` step). The answer goes through item 8's steps (a)–(f), on the send answer's closed schema `{contract, requestRef, envelopeRef?, status: ACCEPTED|REJECTED, reason?}`:
     - 2xx with `status: ACCEPTED` and a `REFERENCE` envelope ref → `ACCEPTED` (`ESIGN_SENT`, SYSTEM);
     - a 4xx, or `status: REJECTED` → `REJECTED`, terminal (`ESIGN_REJECTED`);
     - a 3xx (a redirect is never followed), 5xx, timeout, over cap or unusable answer → `SEND_FAILED`, which stays open;
     - the attempt that reaches `maxAttempts` → `FAILED`, terminal, with the note "the provider's outcome is not known" (the CBS rule: never posted beyond it).
   - **Re-send.** `POST /decision/api/esign/requests/{ref}/resend` (same gate) applies to a `SEND_FAILED` request, or to a `PENDING_SEND` one older than `helix.esign.send-in-doubt-seconds` (default 120, above the exchange timeout). It re-runs every read above. Its claim transaction takes ONE `lockAll([Key("esign-request", ref), Key("generated-document", genId)])` first (the id from the row's `generated_document_id`, read as a scalar before the transaction), then re-reads the row and the `GeneratedDocument`: a withdrawn source is `SOURCE_WITHDRAWN` and a moved sha is 409 `ESIGN_SOURCE_MOVED` (then FROZEN), both terminal and nothing sent. It claims the row by moving it to `PENDING_SEND` under those locks (a concurrent re-send is 409 `ESIGN_SEND_IN_PROGRESS`). It posts the STORED signing copy's bytes under the same `Idempotency-Key`. Any refusal sends nothing (`ESIGN_RESEND_REFUSED`).
8. **Refresh and landing** (polling only; there is no inbound door, open question B7).
   - **The door.** `POST /decision/api/esign/requests/{ref}/refresh` (same gate) applies to `ACCEPTED` or `ARTEFACT_QUARANTINED`. The registry and the egress check run again first; the `GET` happens after the read transaction, with no transaction open.
   - **Each answer is processed in this order.** Nothing of an answer is read before (d):
     - **(a)** HTTP status and size cap; over cap or a 3xx is unusable, nothing is kept.
     - **(b)** `EsignContract.identifierRun` over the raw bytes. A hit is refused BEFORE any byte is kept: the step is `ANSWER_REFUSED` with the code `ESIGN_ANSWER_CARRIES_IDENTIFIER` and the sentence "the answer carries a run of 12 or more digits; nothing of it was kept". The step records the answer's `answer_sha256` and `http_status` only: no body, no digits, no position, and `evidence_document_id` stays NULL. On a refresh the status is unchanged (only sends count toward `maxAttempts`); on a send it is an unusable answer (`SEND_FAILED`).
     - **A deliberate, recorded deviation from E1's "store, then parse".** Step (b) reads the bytes before they are stored, and it is the ONLY read before (c). It is a byte scan that keeps nothing and parses nothing, and it exists because storing a national identifier would itself breach the rule. The handoff names it as such.
     - **(c)** `documentStore.storeAsService("EsignEvidence", <ref>, …, "system.esign-adapter")`, which runs E1 (Decision 5).
     - **(d)** `notServedBecause(id)`: quarantined is the step `ANSWER_QUARANTINED`, nothing parsed.
     - **(e)** The closed JSON schema:
       `{contract, requestRef, envelopeRef, status: PENDING|COMPLETED|DECLINED|EXPIRED, documentSha256, artefactSha256?, completedAt?, signers: [{seq, name, side, method, signedAt, providerSignerRef}]}`.
       `documentSha256` and `artefactSha256` are base64 digests (item 1). An unknown key at any depth, a missing key, a non-ISO time, a digest that is not 32 bytes or a non-`REFERENCE` ref is unusable (the step `ANSWER_INVALID`, status unchanged). The schema has no certificate or identifier field (Decision 8).
     - **(f)** `contract`, `requestRef` and `envelopeRef` must equal the row's; otherwise `ANSWER_INVALID`.
   - **No HTTP call is ever made with a transaction open** (the CBS and commodity rule; SQLite's pool is one connection). Each refresh is therefore a fixed sequence of short transactions and calls:
     - **R1, the status GET**, outside any transaction, then steps (a)–(f). The `storeAsService` of (c) is its own short transaction.
     - **D1, the decision transaction.** Its first statement is ONE `lockAll([Key("esign-request", ref), Key("generated-document", genId)])`; then the row and the `GeneratedDocument` are re-read.
       - **The source withdrawn** → `SOURCE_WITHDRAWN`, terminal, nothing lands, whatever the answer says. A moved html sha → `FROZEN` `ESIGN_SOURCE_MOVED`.
       - **`PENDING`** → no change (the step `REFRESHED`).
       - **`DECLINED` / `EXPIRED`** → terminal (`ESIGN_DECLINED` / `ESIGN_EXPIRED`). The provider enforces its own ceremony expiry (Decision 11).
       - **`COMPLETED`.** `documentSha256 ≠ source_sha256` → `FROZEN` `ESIGN_DOCUMENT_HASH_MISMATCH`. Otherwise the signers are compared to the pinned `Signatory` rows: the same count and seqs; the name trimmed and case-folded; the same side and method; the canonical list's sha256 equal to `signers_sha256`. Anything else → `FROZEN` `ESIGN_SIGNER_MISMATCH`. A match records the step `ARTEFACT_DUE` (status unchanged) and D1 commits.
     - **R2, the artefact GET** (`GET …/artefact`), outside any transaction, after the egress check runs again. The checks:
       - status 200, `%PDF-` magic and at most `maxArtefactBytes`;
       - the sha256 recomputed must equal `artefactSha256`. A mismatch is the step `ARTEFACT_HASH_MISMATCH`: nothing lands and the status is unchanged, so a refresh may retry it;
       - the artefact is not run through the identifier screen (compressed bytes; B4).
     - **S, storing the artefact**, its own short transaction: `storeAsService("EsignSigned", <ref>, "<docRef>-signed.pdf", "application/pdf", bytes, "system.esign-adapter")`, a NEW StoredDocument with its own sha256. E1 runs: the malware scan, `PdfForensics` (a signed PDF reads as such, advisory) and the validity read.
     - **D2, the landing transaction.** Again ONE `lockAll([Key("esign-request", ref), Key("generated-document", genId)])` first, then the row and the `GeneratedDocument` are re-read, because a withdraw can commit between D1 and D2.
       - A source withdrawn or moved since D1 → `SOURCE_WITHDRAWN` / `FROZEN` `ESIGN_SOURCE_MOVED`; the stored artefact stays as evidence, linked from the step, and nothing lands.
       - A status set meanwhile (a cancel, Tier 2) → the step `ANSWER_NOT_APPLIED`, nothing lands.
       - **Quarantined** (`notServedBecause` on S's document) → `ARTEFACT_QUARANTINED`, which stays open. A later refresh re-checks THAT stored document's `notServedBecause` and lands it once a person's E1 disposition releases it; it never downloads a second copy while the stored one stands.
       - **Landing.** The landing is idempotent through `IngestionGuard` with a new `SourceSystem.ESIGN_PROVIDER` and the key `ESIGN/<provider>/<envelopeRef>/<recomputed artefact sha256, hex>` (at most 6 + 32 + 1 + 64 + 1 + 64 characters, inside `ingestion_records.idempotency_key` varchar(200)). It sets `COMPLETED`, `signed_document_id`, `signed_sha256` and `completed_at`, and audits `ESIGN_COMPLETED` (SYSTEM, engine).
     - The `generated-document` lock in D1 and D2 is what keeps the landing and `DocGenService.withdraw` from interleaving. The lane takes it with `lockAll`, never as a second `lock` call after `esign-request` (one sorted acquisition, so no lock-order deadlock with `withdraw`'s single `lock`).
     - **A replay** is a duplicate with nothing new.
     - **After COMPLETED,** a re-delivery with a different `artefactSha256` or signer list is the step `REDELIVERY_DIFFERS` with `redelivery_differs = true`, audited `ESIGN_REDELIVERY_DIFFERS`. It is never relabelled and nothing lands (the commodity "never relabels a SOLD one" rule).
   - **`SourceSystem.java`:** insert `ESIGN_PROVIDER,` with its javadoc directly after `APPLICATION_INTAKE,` (`:100`), before the COMMODITY_BROKER javadoc (`:101`), so `:108` (no trailing comma) is untouched. A side effect to state in the handoff: `ExternalDataDomains.java:215`'s refusal message lists the new value too.
   - **What never changes:** the `GeneratedDocument`, the signing copy, the execution row and its signatories. No figure, status or decision of record changes either.
9. **Reads** (`EsignController`, `/api/esign`; open like every decision read, since the rows hold no personal data; no write).
   - `GET /requests?generatedDocumentId=` and `GET /requests/{ref}`: the row, its steps, and its DMS ids with their integrity summary. The steps state codes and sentences, never a body.
   - `GET /readiness/{generatedDocumentId}` states every blocker with its source. A blocker is one of: policy disabled; template not eligible; no approved provider; a provider's host off the ESIGN channel; the document not confirmed; no signatories; an open request. While the policy is disabled it also states `legalReviewRequired: true` with the sentence "Enabling e-sign waits for the bank's legal review." It writes nothing. The suite proves the OFF posture through it.
10. **The stub** `scripts/esign_provider_stub.py`.
    - It follows `commodity_broker_stub.py`: it binds 127.0.0.1 on an OS-assigned port, refuses 8080-8093 and 8101-8110, and runs standalone with `--port 0`.
    - It speaks `helix.esign/1`, records every request (path, headers, body sha256) and counts calls.
    - It de-duplicates POSTs on `Idempotency-Key`, returning the same envelope ref.
    - It builds a synthetic signed PDF: a minimal PDF carrying `/ByteRange` and `/Sig`, with no real certificate.
    - **Modes:** `accept`, `reject4xx`, `slow` (over the timeout), `redirect`, `pending`, `complete`, `declined`, `expired`, `idrun` (a 12-digit grouped run in a signer field), `unknown_key`, `over_cap`, `eicar_answer`, `eicar_artefact`, `doc_sha_differs`, `artefact_sha_differs`, `signer_name_differs`, `signer_extra`, `redeliver_differs`, `wrong_request_ref`. With Tier 2 it adds the stamp modes `stamp_ok`, `stamp_amount_differs` and `stamp_currency_differs`.
    - It holds no real host, schema, credential or certificate.
11. **The suite** `scripts/e2e_esign_estamp.py`, on its OWN private stack (the `e2e_commodity_murabaha` pattern).
    - **The stack:** `_ai_safety_harness.Stack(["config", "counterparty", "origination", "risk", "decision", "gateway"], …)`, with every `*_SERVICE_URL` pinned. Decision is booted with `HELIX_ESIGN_EGRESS_ALLOWED_HOSTS=127.0.0.1`.
    - **The fixture:** a counterparty and an application; two documents generated by `cad.officer`; A confirmed by `credit.officer`, B left DRAFT; an execution package over A with two signatories, INTERNAL and CUSTOMER (`e2e_doc_execution.py:100-160`).
    - **The requester** is `cad.maker` (CAD_OPS). The refusals use `rm.user` (RM) and a declared SERVICE principal.
    - A failed fixture step aborts as a FAIL, never a skip. Sections (each prints `== N. …`):
    - **0. Shipped posture.** `ESIGN_POLICY/DEFAULT` is seeded `enabled: false, illustrative: true`, and no `ESIGN_PROVIDER` record exists. Readiness lists `POLICY_DISABLED` and `legalReviewRequired`. A request is 409 `ESIGN_DISABLED`, with the stub call count 0 and nothing written (request and DMS counts unchanged).
    - **1. Validators** (submit AND approve, each as a person). The `ESIGN_PROVIDER` refusals: http to a non-loopback host; host ≠ the baseUrl host; approved with no licence or expiry; a wrong contract; an `apiKey` field; an unknown key; a record key that breaks the key pattern. The `ESIGN_POLICY` refusals: an unknown method; `maxSigners: 11`; `maxArtefactBytes` over the ceiling; an unknown nested key; `enabled: true` with no template. Each is 400 naming the field.
      - **Jurisdiction lines, on throwaway provider keys only.** A record that carries a jurisdiction stays ACTIVE for the rest of the run (there is no retire act), so the suite NEVER plants one on `ESIGN_POLICY/DEFAULT` or on the provider key the later sections use. It uses two throwaway `ESIGN_PROVIDER` keys:
        - `JURONLY`: one approved line with a jurisdiction and no global line → a request naming it is 409 `ESIGN_RECORD_NOT_GLOBAL`;
        - `JURBOTH`: a global approved line plus a jurisdiction line → 409 `RECORD_AMBIGUOUS` (the precedence of item 6).
        - Once the integrator's `requireGlobal` lands, each submit is 400 instead and nothing is planted; the check accepts either outcome, and says which it saw.
      - **The same rule for `ESIGN_POLICY`** is not planted live: one jurisdiction line would hold every later request on the stack. It shares the reader's code path with the provider cases, and the handoff says so; the mutation "skip the line count for the policy" is stated as not run.
    - **2. Two keys.** The policy is enabled by maker-checker with the template listed. Then each case is a 409 before a byte leaves, with the stub count unchanged and an audit event:
      - an unapproved provider → `ESIGN_PROVIDER_NOT_APPROVED`;
      - approved, with a host off the list (the LOCALNAME / OFFSITE pair) → `ESIGN_PROVIDER_EGRESS_REFUSED`;
      - an expired licence → `ESIGN_PROVIDER_LICENCE_EXPIRED`;
      - the two throwaway keys of section 1 → `ESIGN_RECORD_NOT_GLOBAL` / `RECORD_AMBIGUOUS`;
      - a provider record whose ESIGN host is listed but that holds only `ESTAMP` → 409 (the capability check);
      - a provider listed only by an ACTIVE `LLM_EGRESS_ALLOWLIST` record on ANOTHER channel (`BROKER`) → `ESIGN_PROVIDER_EGRESS_REFUSED` (an approval on one channel never opens another).
      - The provider key the later sections use (`STUBSIGN`) is approved only after these cases, and is the only line of its key.
    - **3. Person rules.** No X-Actor → 400. A SERVICE principal → 403 `forbiddenAutonomy`. `rm.user` → 403. DRAFT document B → 409 `ESIGN_SOURCE_NOT_CONFIRMED`. A template not listed → 409. No signatories → 409. A method off the list → 409. An unknown body key → 400.
      - **Sources Helix did not generate.** A package row whose `docRef` is an external text ref, and one whose numeric `docRef` names no `GeneratedDocument` (both allowed by the facade), → 409 `ESIGN_SOURCE_NOT_GENERATED`, nothing written, stub count unchanged.
      - **A signatory name with a 12-digit grouped run** → 409 `ESIGN_SIGNATORY_NAME_NOT_SENDABLE`; the answer names the signatory id, and the digits appear in no answer, step or audit detail.
    - **4. Send.**
      - **ACCEPTED.** The DMS signing copy's sha256 equals sha256(html UTF-8), equals the row's pin, and equals the sha of the bytes the stub received.
      - **The signers sent** are the two signatories, with no other personal field.
      - **One open request:** a second request is 409 `ESIGN_REQUEST_OPEN`. Two concurrent requests on a fresh confirmed document give exactly one open row.
    - **5. Refresh and land.**
      - **`pending`** → no change.
      - **`complete`** → COMPLETED. The signed artefact is a NEW document under `EsignSigned`, whose sha256 equals the stated sha and differs from the source copy's. Its integrity read (`GET /decision/api/documents/{id}/integrity`) exists, and `checks.tamper.summary.digitallySigned` is true (`PdfForensics.java:100-101`, stored by `DocumentIntegrityService.java:148-153`).
      - **A replay refresh** → no second artefact, and IngestionGuard reports a duplicate.
      - **Byte-identical:** the `GeneratedDocument` before and after (html, status, confirmedBy, confirmedAt, clauses, languages), the signing copy, the execution row and the signatories.
    - **6. Answer refusals.**
      - **`idrun`:** refused before storing. The `EsignEvidence` DMS count is unchanged, the status is unchanged, and the step is `ANSWER_REFUSED`. The planted digits appear in NO audit detail, step note, log line the suite can read, or API answer.
      - **`unknown_key` / `wrong_request_ref`:** stored as evidence, then `ANSWER_INVALID`, status unchanged.
      - **`over_cap`:** nothing kept.
      - **`redirect`:** never followed; the redirect target's count is 0.
      - **`eicar_answer`:** quarantined, nothing parsed.
      - **`eicar_artefact`:** `ARTEFACT_QUARANTINED`, nothing completes. A second refresh downloads nothing new.
      - **`doc_sha_differs`:** FROZEN `ESIGN_DOCUMENT_HASH_MISMATCH`.
      - **`artefact_sha_differs`:** the step is recorded and nothing lands.
      - **`signer_name_differs` / `signer_extra`:** FROZEN `ESIGN_SIGNER_MISMATCH`.
      - **`redeliver_differs` after COMPLETED:** stays COMPLETED with `redeliveryDiffers`, and no second artefact.
    - **7. Failures.**
      - **`slow`** → SEND_FAILED; a re-send carries the SAME `Idempotency-Key` (the stub's record) and returns the same envelope.
      - **`maxAttempts`** reached → FAILED; a re-send of a FAILED request is 409 and sends nothing.
      - **`reject4xx`** → REJECTED, terminal; a new request on the same document is then allowed.
      - **`declined` / `expired`** → terminal.
    - **8. Withdrawn source.** On a fresh confirmed document C with its own package (generated by `cad.officer`, confirmed by `credit.officer`), a request is ACCEPTED and the stub is set to `complete`. The withdrawer is a third person, `compliance.officer`, with a reason of at least the minimum length (`DocGenService.withdraw` `:830-845`).
      - **Without item 15 (the shipped Tier 1 shape):** the withdraw succeeds; the refresh → `SOURCE_WITHDRAWN`, terminal; no `EsignSigned` document is stored or linked, and the stub's artefact count is 0.
      - **With item 15 built:** the withdraw is 409 `ESIGN_REQUEST_OPEN` naming the request, and the document stays CONFIRMED (byte-identical). Then cancel (item 14) with a reason, then the withdraw succeeds, and a refresh of the cancelled request is 409 (only ACCEPTED / ARTEFACT_QUARANTINED refresh) with the stub's call count unchanged. `SOURCE_WITHDRAWN` stays in the code as defence in depth (D1 and D2 both re-read the source); its proof is then the mutation "disable the item 15 guard", which makes the Tier 1 assertions above run and pass.
      - The suite never infers the shape from the answer (a broken guard would then pass as "Tier 1"). A constant at the top of the suite, `WITHDRAW_GUARD_BUILT`, states whether item 15 shipped; the handoff states its value, and the branch that does not match it is a FAIL.
    - **9. Nothing of record moves.** `H.figures_of_record` and `H.state_of_record` are equal before the first send and after the last section. `document_executions.esign_envelope_id` is unchanged (the facade untouched). No decision, workflow or application status moved.
    - **10. The trail.** `ESIGN_REQUESTED` is HUMAN; `ESIGN_SENT` / `ESIGN_COMPLETED` / `ESIGN_EGRESS_REFUSED` are SYSTEM. No audit detail holds a signer name, an answer body or a digit run of 12 or more.
    - **11. e-stamp maker-checker (Tier 2).** `stamp.enabled` false → 409 `ESTAMP_DISABLED`; the maker authorising their own stamp → 403 `forbiddenAutonomy` and no byte sent; `credit.officer` authorises → `stamp_ok` lands the certificate as a NEW `EstampCertificate` document; a `stampBeforeSign` template refuses an e-sign request before it (409 `ESTAMP_REQUIRED`) and accepts one after.
    - **12. Certificate mismatch (Tier 2).** `stamp_amount_differs` / `stamp_currency_differs` → FROZEN `ESTAMP_CERTIFICATE_MISMATCH`; an amount finer than the currency's minor units → 400; no payment, ledger, limit or charge row written (counts unchanged).
    - **13. Cancel and the sweep (Tier 2).** Cancel without a reason → 400; cancel frees the open slot; an answer after the cancel is `ANSWER_NOT_APPLIED`; `run-now` by a SERVICE principal → 403; the sweep with the policy disabled refreshes nothing (stub count unchanged).
    - **14. Apply (Tier 3).** Apply a COMPLETED request once (a second apply 409); the pinned signatories read SIGNED and the row's received document is the signed artefact; the `GeneratedDocument` is still byte-identical.
    - **Registration:** the `run_regression.py` entry goes directly after `("e2e_doc_execution", …)` (`:172`), before `("e2e_doc_compare", …)` (`:173`). `e2e_lifecycle_rekyc` stays last.
12. **Static and generated edits.**
    - **`frontend/src/pages/Masters.tsx`:** two entries in "Documents, CAD & CAM" directly after `NOTING_TYPE` (`:75`), before `OCR_LANGUAGES` (`:76`). They are `ESIGN_POLICY` ("E-sign / e-stamp policy") and `ESIGN_PROVIDER` ("E-sign / e-stamp providers"), each with a plain `note` stating OFF as shipped, the two keys and the legal-review sentence.
    - **`scripts/check_masters_catalogue.py`:** `"ESIGN_PROVIDER"` in `AUTHORED_ONLY`, with its reason ("no provider ships; a bank authors and approves each, after legal review"). It goes directly after the `"AICAM_SECTION_MAP"` entry (`:36`), so U3 lane c's `INDUSTRY_OUTLOOK` near `:39` stays one unchanged line away.
    - **`docs/HTTP-CLIENT-INVENTORY.md`:** regenerated on the branch (`scripts/gen_http_client_inventory.py`) for the two new named clients, `decision.esign-provider` (item 6, the provider) and `decision.esign.config` (item 6, the version-pinned registry read), and `--check` passes. `check_http_client_timeouts.py` passes on both. At the merge the integrator takes either side and re-runs the generator.
    - **`config/base-posture/in-force.d/u4-b.json`:** `ACTION_ROLE/esign-request`, plus with Tier 2 `ACTION_ROLE/estamp-request` and `ACTION_ROLE/estamp-authorise`. If Tier 2 is cut, its two entries go too: a stale entry fails the audit.
    - **`docs/INTEGRATIONS.md`:** a new `### 2i. An e-sign / e-stamp provider → decision documents (U4 lane b)` immediately before `### Outbound read: Power BI` (`:846`). It states the contract, the two keys, the identifier rule, the evidence order and what never moves. U4 lane a adds its filing section as `#### 2f-F` inside §2f (before `:663`), so §2i is this lane's alone and nothing else is inserted before `:846`.
    - **The air-gap posture** (a NEW outbound path, so CLAUDE.md requires it):
      - **`scripts/airgap_check.py`:** a `check_esign_egress` function (`EGRESS_ESIGN`, reading `HELIX_ESIGN_EGRESS_ALLOWED_HOSTS`) immediately BEFORE `def check_broker_egress` (`:216`); one `lists.update(check_esign_egress(env, internal, rep))` line directly after `lists = check_egress(env, internal, rep)` (`:622`), before the broker line (`:623`); a `LIVE_ESIGN_PROVIDER` block immediately BEFORE `# Theme T2: an APPROVED, active COMMODITY_BROKER record` (`:602`), reading `/config/api/masters/ESIGN_PROVIDER` on the same approved/active/host rule; and the docstring line directly BEFORE `:26` (`  EGRESS_BROKER / LIVE_COMMODITY_BROKER  (Theme T2) …`), after the `LIVE_*` continuation line `:25`. U4 lane a's docstring line goes after `:26`.
      - **`scripts/e2e_airgap_check.py`:** two edits.
        - **Step 1, the presence check:** one `check(...)` that `EGRESS_ESIGN` is in `ids` and PASSes on the shipped loopback default, on the shape of the BROKER check. It goes directly after the UDIN check (`:83-85`, ending `str(sorted(ids)))`), before the blank line `:86` and `print("\n-- 2. each planted failure is named --")` (`:87`). U4 lane a's FILING check goes after the BROKER check (`:80-82`), so the UDIN check stays unchanged between the two. Without it a lane that forgot to wire `check_esign_egress` into `run()` would still pass the plant list's other cases.
        - **Step 2, the plant:** `({"HELIX_ESIGN_EGRESS_ALLOWED_HOSTS": "esign.example.com"}, set(), "EGRESS_ESIGN")` directly after the EGRESS_CBS plant (`:92`), before the first LLM_BASE_URL plant (`:93`). U4 lane a's FILING plant goes after the EGRESS_BROKER plant (`:97`).
      - **`docs/DEPLOYMENT-AIR-GAPPED.md`:** one posture row directly after the commodity-broker row (`:22`).
      - In U4 these three files are co-edited by lanes a, b and f at the anchors the U4 common brief fixes (U3 kept them with the integrator because no U3 lane added an outbound path). The lane edits them directly.
    - **Not touched:** `e2e_ai_safety_boundary.py` (no model call anywhere in this lane) and `PromptNormaliser` (no prompt).

13. **e-stamp** (Tier 2; migration `V99.8.531__u4b_estamp_requests.sql` and its twin; table `estamp_requests`, with its steps in `esign_steps` under `request_kind = ESTAMP`).
    - **One open stamp per document**, as for e-sign: `estamp_requests` carries its own nullable `open_document_key` with a unique index on BOTH migration lines, and the stamp request's transaction takes ONE `lockAll([Key("esign-document", genId), Key("generated-document", genId)])` as its first statement (the same keys as item 7, so a stamp and a signing request on one document serialise, and `stampBeforeSign` reads a settled state). The authorisation and the certificate landing take `lockAll([Key("esign-request", "stamp/" + <stamp ref>), Key("generated-document", genId)])` (the `stamp/` prefix keeps a stamp ref apart from a signing ref of the same number, with no new namespace) and re-read the source, as item 8's D1 / D2. Its steps are `esign_steps` rows with `request_kind = ESTAMP` (item 5's index already covers them).
    - **Actions** (after item 3's line): `ESTAMP_REQUEST("estamp-request", CAD_OPS, CAD_HEAD, CREDIT_ADMIN)` and `ESTAMP_AUTHORISE("estamp-authorise", CAD_HEAD, CREDIT_OFFICER, CREDIT_HEAD)`.
    - **The request.** `POST /decision/api/esign/stamps {generatedDocumentId, providerCode, articleCode, dutyAmount, dutyCurrency, reason}`. The maker ENTERS the governed article (`stamp.articles`, illustrative and empty as shipped) and the duty amount and currency. Helix never computes, looks up or suggests a duty.
      - The amount is a decimal string at most the currency's minor units (HALF_UP is never applied; a finer amount is 400). The currency is ISO 4217.
      - Refused: policy `stamp.enabled` false (409 `ESTAMP_DISABLED`); the provider lacking `ESTAMP`; the document not confirmed.
    - **The authorisation.** `POST …/stamps/{ref}/authorise {reason}` by a DIFFERENT person (`ActorIdentity.same` → 403 `forbiddenAutonomy`) holding `estamp-authorise`. Only then is the post sent: `POST /stamps` with `Idempotency-Key`, outside any transaction.
    - **The certificate.** It is fetched like the artefact and stored as a NEW StoredDocument `EstampCertificate` (E1). The certificate answer's stated `dutyAmount` and `dutyCurrency` must equal the entered ones, compared at the stored precision; otherwise `FROZEN` `ESTAMP_CERTIFICATE_MISMATCH`.
    - **`stampBeforeSign`.** A template on the list needs a COMPLETED stamp on that document before item 7 sends (409 `ESTAMP_REQUIRED`).
    - **No money moves.** No payment, ledger, limit or charge row is written; the duty is a stated figure on the stamp row only. A `CHARGE_SCHEDULE` link is out of scope (B6).
14. **Cancel and the refresh sweep** (Tier 2).
    - **Cancel.** `POST /decision/api/esign/requests/{ref}/cancel {reason}` (same gate, a reason ≥ 10 chars) applies to an open request. It posts `…/cancel` when an envelope exists and marks the request `CANCELLED`, terminal, which frees the open slot. An answer arriving after a cancel is the step `ANSWER_NOT_APPLIED`, never dropped and never applied.
    - **The sweep.** `esign-refresh-sweep` is a `ScheduledSweep` through `ScheduledSweepRunner` (`ClusterLock.runIfFree` under `decision.esign-refresh-sweep`). It refreshes ACCEPTED and ARTEFACT_QUARANTINED requests, as `system.esign-adapter` declared SERVICE.
      - It does NOTHING while the policy is disabled or unreadable (it logs why).
      - `run-now` is a named person's act (403 for a SERVICE or AI principal).
      - Its interval is `helix.esign.refresh-sweep-seconds` (default 300), read with an `@Value` default.
15. **The withdraw guard** (Tier 2, optional). U3 lane f is in flight on `DocGenService.java` and is NOT on `<cut>`; the integrator merges this lane's one hunk beside lane f's at the quoted text. It is one block in `DocGenService.withdraw` directly after the `generated-document` lock (`:819`): a document with an OPEN e-sign or e-stamp request is 409 `ESIGN_REQUEST_OPEN`, naming it, until the request is cancelled. That is far from lane f's anchors (`:327-356`, `:1048-1096`, `:1154`, `:1209-1221`, `:1296-1299`). Without it, item 8's `SOURCE_WITHDRAWN` already makes a withdrawn document land nothing.
    - **Item 15 needs item 14.** Without cancel, a request the provider never closes (ACCEPTED forever) would block the withdraw of a confirmed document for good. So item 15 ships only with item 14; if item 14 is cut, item 15 is cut too.
    - **The guard only reads.** It queries the open rows (`open_document_key = docId`) through a small read bean in `esign/`, under the `generated-document` lock withdraw already holds. It takes no second lock: the request transaction holds `generated-document` too (item 7), so the two serialise on that one key, and a second `lock` call inside withdraw could deadlock against a `lockAll`.
    - **The suite** runs section 8's item 15 branch (`WITHDRAW_GUARD_BUILT = True`).
16. **Apply to the execution tracker** (Tier 3). `POST /decision/api/esign/requests/{ref}/apply {reason}` (a person holding `esign-request`; COMPLETED only; once) calls two NEW methods in `DocumentExecutionService`. They mark each pinned `Signatory` SIGNED and record the signed artefact's DMS id as the row's received document. The existing facade methods and their paths stay byte-identical, so `e2e_doc_execution` passes unchanged. Suite section 14 covers it (`e2e_doc_execution` unchanged).
17. **Screens** (Tier 4). `frontend/src/pages/Execution.tsx` gets an "E-sign" fold per document:
    - readiness as a list of blockers with their sources;
    - the requests in a `DataTable`, status through `StatusChip`;
    - Send / Refresh / Re-send as `GateButton`s showing the refusal before the click;
    - the signed artefact and the evidence as DMS links with their integrity state.
    - **Badges.** No `AiBadge`; nothing here is AI. No `DeterministicBadge` on provider state (UI-CONTRACT §3.1).
    - **The client.** `api.ts` gets an `esign` block directly after the `execution` block's `};` (`:2007`).
    - **Checks.** Run `ui-contract-lint --strict` on both files, then `browser_smoke.mjs` and `ui_contract_sweep.mjs`. Texts stay English and the lane adds no `ar:` namespace.

**Suites.** `scripts/e2e_esign_estamp.py` (and the stub). No browser suite of its own; if item 17 ships, `browser_smoke.mjs` and `ui_contract_sweep.mjs` cover it. Run unchanged: `e2e_doc_execution`, `e2e_doc_compare`, `e2e_document_integrity`, `e2e_commodity_murabaha`, `e2e_cbs_writeback`, `e2e_base_posture`, `e2e_airgap_check`, `check_migration_parity.py`, `check_masters_catalogue.py`, `check_http_client_timeouts.py`, `gen_http_client_inventory.py --check`.

**Shared files: lane b's anchors** (verbatim; see "Coordination" in the common brief).
- **`LlmEgressPolicy.java`:** H1 `:69` (a same-line edit with U4 lane a); H2 inside `:60-67`; H3 between `:144` and `:145`; H4 between `:166` and `:167`.
- **`ProtectedAction.java`:** after `:239`, before `:240`.
- **`SourceSystem.java`:** after `:100`, before `:101` (U4 lane a's Tier 3 constant, if built, goes after `IDENTITY_REGISTRY,` `:92`).
- **`MasterController.java`:** two lines after `:137`.
- **`run_regression.py`:** after `:172`.
- **`Masters.tsx`:** after `:75`.
- **`check_masters_catalogue.py`:** after `:36`.
- **`docs/INTEGRATIONS.md`:** before `:846`.
- **`api.ts` (Tier 4):** after `:2007`.
- **`Execution.tsx` (Tier 4)** and **`DocumentExecutionService.java` (Tier 3):** new methods only, appended before the class's closing brace.
- **`DocGenService.java` (Tier 2, item 15 only):** after `:819`.
- **Air-gap files:** as item 12: `airgap_check.py` before `:26`, before `:216`, before `:602`, after `:622`; `e2e_airgap_check.py` after `:83-85` (step 1) and after `:92` (plant); `DEPLOYMENT-AIR-GAPPED.md` after `:22`.
- **New files:**
  - helix-common `dms/esign/*`;
  - decision `esign/*`;
  - `EsignSeeder.java`;
  - both `V99.8.530` files (and both `V99.8.531` files with Tier 2);
  - `esign_provider_stub.py` and `e2e_esign_estamp.py`;
  - `config/base-posture/in-force.d/u4-b.json`;
  - `docs/handoff/u4-lane-b.md`.

**Do NOT edit:**
- `MasterSeeder.java` and `MasterDataService.java` (propose `requireGlobal` in §9). Also off limits: `DecisionService.java`, `CLAUDE.md`, any `application.yml`, `run-all.sh`, `_ai_safety_harness.py` (use it, never edit it), `e2e_smoke.py`, `e2e_doc_execution.py`, `commodity_broker_stub.py`.
- `DocumentStoreService.java`, `StoredDocument.java`, `DocumentIntegrityService.java` and `PdfForensics.java`: the signed artefact uses the store as it is.
- The facade paths of `DocumentExecutionService` (`setStatus`, `receiveWithUpload`, the `ESN-` id) and `DocumentExecution.java` / `Signatory.java`.
- `DocGenService.java` outside item 15; `ClauseTexts.java`, `PrintFonts.java`, `PrintService.java` (U3 lane f's).
- `CommodityBroker*` and `CbsEndpointPolicy.java`: they are copied, not shared.
- U2 lane d's `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md` and the PAN_VERIFY / CKYC domain data.
- `scripts/check_client_content.py` and `scripts/client_content_policy.json`.
- The FinExtract ICON template.

**Mutation proofs** (each run on a throwaway stack and reverted; state the failing case in the handoff):
- skip the egress check on refresh (2's off-list refresh reaches the stub);
- read `approved` without the licence expiry (2's expired case sends);
- store the answer before the identifier screen (6 `idrun`'s DMS count grows);
- parse the answer before `notServedBecause` (6 `eicar_answer` lands);
- follow redirects (6 `redirect` target count 1);
- accept an unknown answer key (6 `unknown_key` lands);
- compare the signer list without the side (6 `signer_extra` / a side swap completes);
- skip the `documentSha256` check (6 `doc_sha_differs` completes);
- take the artefact sha from the answer instead of recomputing it (6 `artefact_sha_differs` lands);
- write the signed bytes over the signing copy (5's byte-identical check fails);
- skip the source re-read at landing (8's Tier 1 branch lands on a withdrawn document; with item 15 built, run it with the guard disabled too);
- accept a `docRef` that names no `GeneratedDocument` (3's `ESIGN_SOURCE_NOT_GENERATED` case sends);
- skip the signatory-name screen (3's digit-run name is sent, and the stub's record holds it);
- roll back on a quarantined signing copy instead of committing FROZEN (a planted EICAR clause text leaves no request row and no integrity report). This one needs a document whose html carries the EICAR string, which only a private-stack clause text can give; if the lane cannot plant one without touching `ClauseTexts.java` (off limits), it states the case and the mutation as not run;
- disable the item 15 guard, when built (8's item 15 branch fails: the withdraw succeeds while a request is open);
- a fresh `Idempotency-Key` per attempt (7's same-key check fails);
- drop the `open_document_key` index (4's concurrency check finds two open rows);
- put the signer name in the audit detail (10 fails);
- seed `enabled: true` (0 fails, and so does `e2e_base_posture`);
- Tier 2: let the maker authorise (11's SoD check fails), and compare the duty after rounding (12 `stamp_amount_differs` passes wrongly).

**Decisions taken (conservative defaults).**
1. OFF as shipped: the policy disabled and illustrative, no provider record, the ESIGN list loopback. Enabling waits for the bank's legal review (Q7); the readiness read and the handoff say so.
2. No national identifier anywhere: no ID type, no identifier field in any request, answer schema, row, audit or log. The signer authenticates to the provider directly. An answer with an identifier-shaped digit run is refused before a byte is kept.
3. **What is signed** is the confirmed document's stored `html` as UTF-8 bytes, pinned by sha256 and stored as the signing copy. It is never a print render (its nonce CSP differs per render) and never a server-side PDF (Helix has none; B2).
4. The signed artefact is a NEW StoredDocument (`EsignSigned`) with its own sha256. The confirmed original, the signing copy and the `GeneratedDocument` never change. No derived-from column is added to `stored_document`. The link lives on `esign_requests` (`source_document_id`, `signed_document_id`).
5. Provider bytes (answers, artefact, certificate) are stored `storeAsService` as `system.esign-adapter`, so the trail does not call them a person's upload. The signing copy, the bank's own document, is stored under the person (`store`). This differs on purpose from the commodity adapter, which stores broker answers under the person.
6. A provider's answer is stored and checked for quarantine before it is parsed (E1). The only pre-store check is the byte-level identifier screen, which keeps nothing.
7. The e-sign tables hold refs, codes, hashes and timestamps only: no signer name, contact detail or identifier. The names stay in `signatories`. So decision-service needs no `PersonalDataCatalog` for this lane (it has none today); the provider's evidence lives in the DMS (B9).
8. The answer schema carries no certificate or identifier field. The certificate exists only inside the signed artefact, which Helix does not parse beyond E1 (B4).
9. Polling only, by a named person, plus the Tier 2 sweep. There is no inbound callback door (B7).
10. No SoD on sending beyond the gate: the content was four-eyed at confirm, and the pin guarantees the confirmed bytes are what is sent. e-stamp IS maker-checker, because it states money (Tier 2).
11. Ceremony expiry is the provider's. Helix records the provider's EXPIRED and never invents a clock (no test clock either).
12. No notice, email template or route is added (nothing seeded in force beyond the action).
13. A FROZEN, FAILED, REJECTED, DECLINED, EXPIRED, CANCELLED or SOURCE_WITHDRAWN request is terminal and frees the document for a new request. History is kept.
14. One provider per request, chosen by the person from the approved list. There is no routing master and no fallback (a fallback would send a customer's document to a second party without a person choosing it).
15. JSON over POST / GET, base64 document bytes, no authentication header in this lane (B8).
16. No AI path, no model call, nothing for the AI safety inventory.

**Open questions** (for the owner; the defaults above apply until answered). They are numbered B1–B10 so that they are never confused with the build plan's owner decision Q7.
- **B1. Legal review (Q7).** Which licensed provider class, which signing methods and which documents may be signed electronically under the bank's legal review? Until it is answered, the lane ships OFF and base carries no provider.
- **B2. Signing copy format.** Will the chosen provider sign the HTML copy, or does it need a PDF? A server-side HTML-to-PDF render is a follow-up: it brings a renderer dependency (SBOM, air-gap) and a reproducibility rule for the pin.
- **B3. Signer contact details.** Helix sends names and sides only, and the provider's invitation flow is its own. If the bank wants Helix to send an email or mobile number, that is personal data: a `PersonalDataCatalog` declaration in decision-service, `PII_MASKING_POLICY` fields and a retention rule.
- **B4. Identifiers inside the signing certificate.** A signed PDF embeds the signer's certificate, and Helix cannot screen or redact compressed artefact bytes. The legal review must confirm that the chosen provider's certificate profile carries no national ID number in clear.
- **B5. Masked identifier in evidence.** Should the answer carry a masked identifier (for example the last four digits) for the bank's own reconciliation? Default: no identifier field at all.
- **B6. Stamp duty.** Default: entered and authorised by two people, never computed. Should a later week add a governed duty table, or link the duty to the U2 charges schedule?
- **B7. Inbound callbacks.** A provider webhook would be a SERVICE-only door on `ApiClientScopes.INTERNAL_ONLY` under the provider's API client, on the Theme Q acknowledgement pattern. Wanted, or is polling enough?
- **B8. Provider credentials.** A real provider needs authentication. The default is nowhere in this lane; a follow-up could add a secret REFERENCE on the record, resolved from the deployment's secret store, never a master field.
- **B9. Retention.** Should e-sign evidence and artefacts carry their own `RETENTION_RULE` under G3, and is the signed artefact the bank's record of execution for retention purposes?
- **B10. Roles.** Is `CAD_OPS` / `CAD_HEAD` / `CREDIT_ADMIN` the right set to send, and should the sender differ from the document's generator?

**Cut lines.** These are the tier list above.
- Items 1, 2 and 6 are one unit. Items 7 and 8 are one unit; the item 1 fallback (refuse `enabled: true`) is the safety net if they are cut.
- Item 13 cut → the policy refuses `stamp.enabled` and `stampBeforeSign`.
- Item 14 cut → no cancel and no sweep. A stuck request ends only on the provider's own terminal answer or the attempt cap, so say it in the handoff.
- Item 15 cut → `SOURCE_WITHDRAWN` covers it. Item 14 cut → item 15 is cut too (a stuck request would block withdraw).
- Item 16 cut → the execution tracker stays manual.
- Item 17 cut → API only.

**Risks.**
- **`LlmEgressPolicy.java:69`** is ONE enum line that U4 lane a (FILING) edits too: an unavoidable same-line conflict. The integrator resolves it to `{ LLM, OCR, SCAN, DATA, CBS, BROKER, FILING, ESIGN }`. Every other hunk here is placed BEFORE the broker block and BEFORE `case BROKER`, expecting lane a to append after them. The integrator checks the two lanes' hunks are an unchanged line apart. The exhaustive `bootKey` switch fails to compile if either lane's case is lost.
- **`airgap_check.py`, `e2e_airgap_check.py`, `DEPLOYMENT-AIR-GAPPED.md` and `docs/INTEGRATIONS.md`** are touched by U4 lane a too. This lane inserts before the broker anchors (docstring before `:26`, plant after `:92`) and lane a after them (docstring after `:26`, plant after `:97`); each pair is at least one unchanged line apart. In `docs/INTEGRATIONS.md` lane a adds `#### 2f-F` before `:663` and this lane `### 2i.` before `:846`.
- **Shared library.** helix-common changes need `mvn -DskipTests clean package`. Verify `EsignPolicy`, `Channel.ESIGN` and `SourceSystem.ESIGN_PROVIDER` in the deployed decision and config jars with the `javap` recipe.
- **`SourceSystem`** gains a value that `ExternalDataDomains.java:215`'s message lists. An `EXTERNAL_DATA_DOMAIN` record could name it as its source system, as it can `COMMODITY_BROKER` today. This is harmless but stated.
- **New in-force seeds.** `ACTION_ROLE/esign-request` (and the Tier 2 pair) must be declared in `u4-b.json` exactly, or `e2e_base_posture` fails. A suite counting `ProtectedAction` values (for example `e2e_rbac`) is run unchanged and checked.
- **Migration order.** Block 530 sorts above U3 lane c's decision 480s and below U4 lanes c–f's decision blocks (if any). A store that applied a higher sibling version refuses this lane's on boot (`out-of-order` false). The integrator merges in lane order on a fresh data directory, and the week reaches `main` as one pull request.
- **Q7 scope.** If the legal review says e-sign is not permitted for a document class, it is a policy `templates` edit, not code. If it forbids a provider class entirely, the feature simply stays OFF.
- **The identifier screen will refuse some real answers.** A stamp certificate number or a provider reference that holds a run of 12 or more digits is refused by item 8 (b), conservatively: nothing of it is kept. A real provider whose references look like that cannot be onboarded on this contract without a follow-up (a governed, per-field exemption the legal review approves). Stated in the handoff as a known limit, never worked around by weakening the screen.
- **Signer names reach the DMS.** The provider's answers echo signer names, and they are kept as `EsignEvidence` (and the artefact embeds them). Decision-service has no `PersonalDataCatalog` (`ChannelDecision.java:21` notes it needs none), and the existing `signatories` table, which already holds the names, is undeclared too. The lane keeps names off its own tables (Decision 7) and does not add a catalogue; B3 and B9 put the declaration and retention to the owner.
- **Lock order.** The lane holds `generated-document` together with an e-sign key only through ONE `lockAll`, and `DocGenService.withdraw` takes `generated-document` alone. Nothing takes `generated-document` and then a second key with a separate `lock` call, so no acquisition order can invert.

**Proposed CLAUDE.md text** (the integrator's): one bullet after "A Murabaha's commodity is bought and sold only through the broker adapter, and the money waits for the sale" (U4 lane a's bullet goes after the core-banking write-back bullet, so the two never meet):

> **"A generated document is signed or stamped only through an approved provider, and the signed copy is a new document."** (U4 lane b, decision `esign/`, helix-common `dms/esign/`, decision V99.8.530–531). Two keys: an APPROVED, licensed, global `ESIGN_PROVIDER` (`EsignProviderPolicy`, at submit, approval and every read) and its exact host on the `ESIGN` egress channel (`HELIX_ESIGN_EGRESS_ALLOWED_HOSTS`, loopback by default). `ESIGN_POLICY/DEFAULT` ships `enabled: false` and no provider ships: enabling waits for the bank's legal review. A request is a person's act (`esign-request`) on a CONFIRMED / ISSUED document, one open per document (`KeyedLock("esign-document")` with the document's `generated-document` key in one `lockAll`, + a unique index); the confirmed html's UTF-8 bytes are pinned by sha256 and stored as the signing copy. No national identifier is sent, stored or audited: an answer with a run of 12+ digits is refused before a byte is kept; every other answer is DMS evidence checked for quarantine before it is parsed against a closed schema. The signed artefact lands only when the document hash, the signers and its recomputed sha256 match, as a NEW StoredDocument (E1), idempotent through `IngestionGuard` (`SourceSystem.ESIGN_PROVIDER`); a differing re-delivery is recorded, never relabelled. e-stamp duty is entered by one person and authorised by another, never computed. The `GeneratedDocument`, the execution tracker and every figure of record are unchanged (`e2e_esign_estamp`).

**Proposed `docs/DEPLOYMENT-HA-DR.md` rows** (handoff §9):
- §4, the invariants: `esign-document` / `<generatedDocumentId>` (one open request, plus the unique index on both lines) and `esign-request` / `<request_ref>` (a mark never overwrites a decided status; Tier 2's stamps use `stamp/<ref>` under the same namespace), each taken in ONE `lockAll` with the existing `generated-document` / `<generatedDocumentId>` key, so a request, a landing and `DocGenService.withdraw` serialise on the document.
- §7, the scheduled jobs (Tier 2): `decision.esign-refresh-sweep`, run by `ClusterLock.runIfFree`, once per tick, nothing while disabled.
- §8: no new in-JVM state.

## Verification notes

- Every anchor above was opened at `cd91fc72`. Re-check verbatim at `<cut>`; the reference green count is the one the integrator sends, never assumed.
- Before handoff, grep the brief, the handoff and every new file for the client-content deny patterns (`scripts/client_content_policy.json`) and for any model identifier: zero hits. The branch id is an identifier and is allowed.
- The suite never binds a fixed port: the stub and the stack use OS-assigned ports. `_ai_safety_harness.SERVICE_JARS` includes `gateway` (`:39-46`), so the six-service `Stack` call is valid.
- **Changed by the adversarial check (this draft):**
  - The facade `ESN-` cite was wrong: it is `newEnvelopeId()` `:402-404`, not `:385-387` (that is `requireDoc`). The constructor and `bootOnly` ranges of `LlmEgressPolicy` were corrected to `:97-117` and `:135-143`.
  - **The request lock was circular.** It was keyed by the generated document id before the execution row (which holds that id as a numeric `docRef`) was read. The `docRef` is now pre-read as a scalar; a non-numeric or unresolved one is refused (`ESIGN_SOURCE_NOT_GENERATED`; the facade allows both). The transaction's first statement is ONE `lockAll` of `esign-document` AND `generated-document`, so a request cannot interleave with `DocGenService.withdraw` (`:819`).
  - **The landing could interleave with withdraw**, and it fetched the artefact inside its transaction. Refresh is now R1 → D1 → R2 → S → D2, with no HTTP call while a transaction is open, and D1 / D2 each take `esign-request` + `generated-document` in one `lockAll` and re-read the source. The re-send's claim does the same.
  - **Version pins had no source.** `UpstreamClient.MasterRecordDto` carries no version, so the registry reads through its own named client `decision.esign.config` (the `ChargesService` pattern). The HTTP inventory note and the common brief's named-client line now list it.
  - **Section 8 contradicted item 15.** With the withdraw guard built, the withdraw is refused, so `SOURCE_WITHDRAWN` was unreachable. Section 8 now has two branches chosen by a declared constant (never inferred from the answer), item 15 requires item 14, and `SOURCE_WITHDRAWN` stays as defence in depth with its own mutation proof.
  - **Jurisdiction tests would have poisoned the stack.** There is no master retire act, so they run only on throwaway `ESIGN_PROVIDER` keys, and the precedence of `ESIGN_RECORD_NOT_GLOBAL` vs `RECORD_AMBIGUOUS` is fixed.
  - **A quarantined signing copy was rolled back**, erasing its evidence. It now commits `FROZEN` with the stored copy and its report kept.
  - **The step table had two meanings for `kind`** (the step's kind and the request's kind). `esign_steps` gains `request_kind`; the unique index is `(request_kind, request_id, seq)` from V99.8.530 on. e-stamp gets its own `open_document_key` and the same lock keys.
  - **Names on the way out are screened.** A signatory name with a 12-digit run is refused before sending, so the no-identifier rule holds both ways.
  - `e2e_airgap_check.py` gains a step-1 presence check for `EGRESS_ESIGN` (after the UDIN check `:83-85`, distinct from lane a's after `:80-82`). Section 5 reads `checks.tamper.summary.digitallySigned` (`PdfForensics.java:100-101`, `DocumentIntegrityService.java:148-153`). `ANSWER_REFUSED` records `answer_sha256` and `http_status`, never the bytes. The screen before storage is a named, deliberate deviation from E1.
- **Checked and unchanged:** the migration block (decision floor `V99.8.450` on both lines), seeder order 51, the `ProtectedAction` anchor (`:237-239` / `:240`), `MasterController.gate()` `:137` / `:138`, `SourceSystem.java:100` / `:101` / `:108`, the `airgap_check.py` anchors, `run_regression.py:172-173`, `Masters.tsx:75-76`, `check_masters_catalogue.py:36`, `api.ts:2007`, the `INTEGRATIONS.md` anchors, `CbsWritebackSeeder.java:18`, the BUILD-PLAN rows `:266`, `:419`, `:510`, `:566`. No exhaustive switch on `LlmEgressPolicy.Channel` exists outside `bootKey`; `check` (`:203`) reads `boot.get(channel)`, so the ESIGN initializer is required, and `snapshot()` lists the new channel with no edit.
