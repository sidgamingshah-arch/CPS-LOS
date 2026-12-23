# BDB fast build, week 4, lane b: brief

Read `docs/handoff/w4-brief-common.md` first; its rules bind this lane.

**Lane b: Theme Q core-banking write-back and the NPA staging pack. Three export feeds for the core banking system (CBS): LIMITS and GL already exist, COLLATERAL is new. A governed CBS endpoint on a new `CBS` egress channel. A delivery outbox that records every attempt and the CBS's ACK / NACK, keeps each answer as evidence and never drops a batch silently. An inbound acknowledgement path through the canonical ingest. A new dual-signed `NPA_STAGING` rule pack that holds every staging cut the ECL engine hard-codes or reads loosely today. Its seed equals today's values, it is pinned on every run, and nothing moves until two people sign a new version. Delivery is OFF as shipped. Nothing here writes a figure of record.**
Branch `claude/bdb-w4-b-cbs-writeback`. Migration block `280`–`289`. Handoff `docs/handoff/w4-lane-b.md`.

Scope: plan Theme Q (`docs/RFP-ROADMAP-PLAN.md`), only the clause "delivery of export batches (limits, collateral, GL) to the CBS through an outbound adapter; NPA staging cuts moved into a pack". Lane a builds Theme Q servicing. Build on:
- **exports** (portfolio `ExportService`, `ExportController` `/api/exports`, `ExportBatch` / `export_batches` with unique `uq_export_idem` on `idempotencyKey`, `ExportBatchRepository`). The contract is helix-common `com.helix.common.export` (`DownstreamSystem`, `Export.Envelope.of(...)`, typed records).
  - `generateLimits` (key `"CORE_BANKING:LIMIT_SANCTION:" + asOf`) quotes limit-service through `DownstreamFeedClient.limitTree`.
  - `generateFinanceGl` (key `"FINANCE_GL:PROVISION_ENTRY:" + asOf`) builds from portfolio's own ECL rows, with `glAccount(stage)`.
  - Quoting feeds persist through `persistInOwnTx` (`keyedLock.lock("export-batch", key)`, re-read, `EXPORT_GENERATED`).
- **the CRM write-back precedent** (helix-common `crm/CrmWriteBackService`, `CrmConnector`, `LiveCrmConnector`). Note its gap: it POSTs inside the transaction with no egress check. Do not copy that.
- **the outbox precedent**: decision `LifecycleOutbox`. A row is claimed in a short transaction, posted with no transaction open, and marked in another short transaction. A 4xx is refused for good; a 5xx keeps backing off until FAILED. The sweep holds a `ClusterLock`.
- **the external-data precedent** (counterparty `extdata/ExternalDataHttp`, `ExternalDataHub`):
  - redirects are never followed;
  - the endpoint host must equal the record's host before `egress.check(...)`;
  - a 200 answer is stored with `dms.store(...)` and checked with `dms.notServedBecause(id)` BEFORE it is parsed;
  - no credential is added.
- **sweeps**: helix-common `notify/ScheduledSweep` + `ScheduledSweepRunner` (`ClusterLock.runIfFree` `<app>.<sweep>`), `/api/sweeps/{name}/run-now` (a person); portfolio `reports/ReportScheduleSweep` is the model.
- **inbound**: helix-common `ingest/IngestionGuard` (`priorIngestion`, `record`), `SourceSystem.CORE_BANKING`, `Canonical`. Portfolio `AccountConductService.KEY_PREFIX = "ACCOUNT_CONDUCT/"` is the namespacing model.
- **egress**: helix-common `llm/LlmEgressPolicy` (`public enum Channel { LLM, OCR, SCAN, DATA }`, `bootKey`, `check`, `snapshot`). The `LLM_EGRESS_ALLOWLIST` master is validated by config `LlmEgressAllowlistValidator`.
- **ECL**: portfolio `EclEngine.compute(e, pack[, restructure])`, `EclResult` / `ecl_results`, `PortfolioService.computeEcl`, `eclPreview`, `provisioningPack`, `fallbackProvisioning`, `PortfolioUpstreamClient.pack(jur, type, fallback)` (returns the fallback on a 404 AND on an outage), `PortfolioDashboardService`, `MisService.eclByStage`.
- **packs**: config `ConfigService.createDraft` / sign-off refusals / `previewAckRefusals`, `RulePackSignoffService.previewAck`, `RulePackSeeder` (`pack`, `unsignedPack`), `GET /config/api/rulepacks?jurisdiction=&type=` (404 when none is in force) and `/rulepacks/lookup?code=&version=`.
- **suites**: `_ai_safety_harness.py` (`Stack`, `free_port`, `second_loopback`, `make_deal`), `scripts/external_data_stub.py` (stub model), `e2e_exports_extended`, `e2e_account_conduct`, `e2e_fixture_blindspots`.

What already exists and what is new (verified by grep at bc85b0c):

| Item | Today | This lane |
|---|---|---|
| LIMITS feed | `POST /portfolio/api/exports/limits`, `CORE_BANKING` / `LIMIT_SANCTION` | reused unchanged |
| GL feed | `POST /portfolio/api/exports/finance-gl`, `FINANCE_GL` / `PROVISION_ENTRY` | reused unchanged |
| COLLATERAL feed | none; no collateral record in `Export` | NEW `CORE_BANKING` / `COLLATERAL_REGISTER` |
| CBS endpoint, channel, outbox, ACK | none (`CBS_ENDPOINT`, `cbs_deliveries`, a `CBS` channel: no match) | NEW |
| `NPA_STAGING` pack | none; cuts are PROVISIONING flat keys + code literals + hard-codes | NEW |

**Priority and cut lines.** Build the tiers in this order.
- Each tier ends regression-green and committed before the next one starts.
- The handoff names the last tier reached.
- A cut item lands only as a written follow-up in the handoff: its scope, anchors and acceptance assertions. Never as a stub endpoint, an empty class or a script with no checks.

1. **Q1 (must): the COLLATERAL feed, the `CBS` egress channel and the `CBS_ENDPOINT` record.** Includes the airgap and posture-table edits and the first `e2e_cbs_writeback` sections.
2. **Q2 (must): the delivery outbox with synchronous ACK / NACK.** The sweep, attempts and backoff, answer evidence, requeue by a person, the coverage read, the docs rows, and the delivery sections of `e2e_cbs_writeback`.
3. **Q3 (must): the `NPA_STAGING` pack.** The schema, seeds, engine lane, run pin, history read and `e2e_npa_staging_pack`.
4. **Q4 (should): the asynchronous acknowledgement** through the canonical ingest, and its suite sections.
5. **Q5 (should): the Staging Impact Preview and its preview-ack gate on the model-risk sign-off; the PROVISIONING overlap guard.**
6. **Q6 (should): the `CBS_DELIVERY_FAILED` lifecycle notice** (template + route in a new seeder).
7. **Q7 (cut first, follow-ups only):**
   - a CBS delivery panel in the UI;
   - the GL account map (`glAccount(stage)`) as a governed master;
   - `MisService.eclByStage` reading the governed packs instead of its `mis_fallback` constant;
   - the collections cut `exp.getDaysPastDue() >= 90` in `monitorSweep`;
   - the PostgreSQL concurrency proof in `e2e_postgres_profile.py`;
   - the Theme I status-out webhook (see inherited questions);
   - an `NPA_STAGING` row in `frontend/src/pages/RulePacks.tsx` `TYPES` (today it lists neither AUTO_DECISION_POLICY nor ASSESSMENT_METHOD; signing goes through the API).

**Shared files: lane b's anchors.**
- Other lanes have their own anchors; the coordinator assigns the final ones. Never move, reflow or re-punctuate a neighbour's lines. Each hunk sits at least one unchanged line away from another lane's.
- **helix-common `llm/LlmEgressPolicy.java`** (needs `mvn -DskipTests clean package`):
  - `public enum Channel { LLM, OCR, SCAN, DATA }` becomes `public enum Channel { LLM, OCR, SCAN, DATA, CBS }`. (Coordinator: lane e adds `BROKER` to the same line on its branch. This is the ONE planned textual conflict of the week; the integrator resolves it to `{ LLM, OCR, SCAN, DATA, CBS, BROKER }`. Change only that line, never the enum's javadoc above it; `Channel.values()` picks the new constant up everywhere else.)
  - the `@Autowired` constructor gains a fifth list, `@Value("${helix.llm.egress.cbs-allowed-hosts:${HELIX_CBS_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}")`, directly after the `data-allowed-hosts` parameter; `boot.put(Channel.CBS, ...)` after `boot.put(Channel.DATA, hosts(dataHosts));`; and the log line names CBS.
  - the current six-argument constructor stays as a compatibility constructor ("the D3 shape", CBS = loopback). The E1 and pre-E1 shapes stay. `scripts/llm_cassette/AiSafetySelfCheck.java` calls the four-argument one.
  - `bootKey`: `case CBS -> "helix.llm.egress.cbs-allowed-hosts";` directly after `case DATA -> "helix.llm.egress.data-allowed-hosts";`.
- **config `LlmEgressAllowlistValidator.java`** (coordinator: lane e makes the SAME change, so the file merges cleanly as an identical edit; copy these three lines byte for byte, 12 / 12 / 16 spaces of indentation as today, and add no import or member):
  - the line `            throw bad(recordKey, "payload.channels is required: a list of LLM, OCR, SCAN and / or DATA");` becomes
    `            throw bad(recordKey, "payload.channels is required: a list of " + com.helix.common.web.HumanText.list(List.of(LlmEgressPolicy.Channel.values())));`
  - the line `            if (!List.of("LLM", "OCR", "SCAN", "DATA").contains(s)) {` becomes
    `            if (java.util.Arrays.stream(LlmEgressPolicy.Channel.values()).noneMatch(x -> x.name().equals(s))) {`
  - the line `                throw bad(recordKey, "channel '" + c + "' is not one of LLM, OCR, SCAN, DATA");` becomes
    `                throw bad(recordKey, "channel '" + c + "' is not one of " + com.helix.common.web.HumanText.list(List.of(LlmEgressPolicy.Channel.values())));`
  - lane b alone edits the class comment (the `<li>no channel, or a channel other than ...` item) to name CBS; lane e leaves it.
- **helix-common `export/Export.java`**: the new `CollateralLineRecord` directly after `RarocRecord`'s closing brace, before the class's last `}`.
- **helix-common `ingest/Canonical.java`** (Q4): `CbsAcknowledgement` directly after the `ApplicationIntake` record's closing brace, at the end of the class.
- **helix-common `rbac/ProtectedAction.java`**: insert `CBS_DELIVERY_OPERATE("cbs-delivery-operate", Set.of("LOAN_OPS", "CREDIT_ADMIN")),` directly after `EXTERNAL_DATA_QUOTA_OVERRIDE("external-data-quota-override", Set.of("CREDIT_ADMIN", "CREDIT_HEAD", "CRO")),`. Mid-enum, never at the `SHARIA_BOARD_VOTE` tail.
- **config `MasterController.java`**: one static call directly after `com.helix.common.ingest.ChannelIntakePolicy.validate(masterType, recordKey, payload);` (the last line of `gate()`): `com.helix.common.export.CbsEndpointPolicy.validate(masterType, recordKey, payload);`. No new field. `gate()` already runs on approval.
- **config `ConfigService.java`**:
  - the `NPA_STAGING` draft block (and the Q5 PROVISIONING overlap check in the same hunk) directly after the `AUTO_DECISION_POLICY` draft block, before `if ("WORKFLOW_DEFINITION".equalsIgnoreCase(type)) {`;
  - the sign-off block directly after the `AUTO_DECISION_POLICY` sign-off block, before `if ("WORKFLOW_DEFINITION".equalsIgnoreCase(pack.getType())) {`;
  - Q5: the preview-ack sign-off check directly after the whole block that opens with `if (pdMap && c == Control.MODEL_RISK && !ActorIdentity.same(pack.getPreviewAckBy(), actor)) {`, before that method's `return out;`;
  - Q5: an `NPA_STAGING` branch in `previewAckRefusals` directly before `} else if (!PdCalibrationValidator.isPdMap(pack.getType())) {`, and the third value in `previewSource` / `previewName`.
- **config `RulePackSeeder.java`**:
  - `unsignedPack("rbi_npa_staging_v1", "NPA_STAGING", "IN-RBI", npaStagingIn());` directly after `pack("ind_as_109_sicr_v2", "PROVISIONING", "IN-RBI", provisioningIn());`;
  - the AE-CBUAE line directly after `pack("ifrs_9_sicr_v1", "PROVISIONING", "AE-CBUAE", provisioningAe());`;
  - the BH-CBB line directly after `unsignedPack("cbb_ifrs_9_sicr_illustrative", "PROVISIONING", BH, provisioningAe());`;
  - the builders `npaStagingIn()` / `npaStagingAe()` directly after `provisioningAe()`.
- **config `RulePackSignoffService.java`** (Q5): the portfolio branch beside `decisionPreview.preview(...)` / `riskPreview.preview(...)` in `previewAck`.
- **`scripts/run_regression.py`**: `e2e_cbs_writeback` then `e2e_npa_staging_pack`, directly after the `("e2e_account_conduct", ...)` entry and before `("e2e_ai_telemetry", ...)`. `e2e_lifecycle_rekyc` stays LAST.
- **`scripts/airgap_check.py`**:
  - the docstring line `EGRESS_*        every boot egress allow-list (LLM / OCR / SCAN / DATA) names only loopback or a declared internal host` names CBS;
  - `("HELIX_CBS_EGRESS_ALLOWED_HOSTS", "CBS")` directly after `("HELIX_DATA_EGRESS_ALLOWED_HOSTS", "DATA")` in BOTH places that tuple appears (the check loop and the returned dict);
  - `check_live`: `for mtype, field in (("LLM_EGRESS_ALLOWLIST", "host"), ("EXTERNAL_DATA_PROVIDER", "host")):` gains `("CBS_ENDPOINT", "host")`, skipping a record whose `enabled` is false. The skip is an edit of the one line `            if p.get("active") is False or (mtype == "EXTERNAL_DATA_PROVIDER" and not p.get("approved")):` (or one new line directly after it); the loop's lines below it stay unchanged, because lane e inserts its broker loop directly after the loop's last line `                "; ".join(outside))`.
  - Coordinator: nothing else in the file. Lane b does NOT edit the `LIVE_*` docstring lines (lane e inserts directly after `LLM_EGRESS_ALLOWLIST / EXTERNAL_DATA_PROVIDER records, name no outside host`), `run()` (lanes e and f), or add a function (lane e's goes before `def check_connectors`, lane f's before `def check_modules`).
- **`scripts/e2e_airgap_check.py`**: `"EGRESS_CBS", ` added on the expected-check set's FIRST line only (directly after `"EGRESS_DATA", ` on the line that starts `{"EGRESS_LLM", "EGRESS_OCR", "EGRESS_SCAN", "EGRESS_DATA",`); lane e adds its own separate check after that set's last line. A planted `HELIX_CBS_EGRESS_ALLOWED_HOSTS` failure directly after the `EGRESS_DATA` plant `        ({"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "bureau.example.com"}, set(), "EGRESS_DATA"),` (lane e's plant follows the `"OCR"` plant, lane f's the `"CONNECTORS"` plant).
- **Docs**:
  - `docs/DEPLOYMENT-AIR-GAPPED.md` §1: a CBS write-back row directly after the `| External data connectors (D3) |` row;
  - `docs/DEPLOYMENT-HA-DR.md` §4: a row directly after `| one export batch per feed and as-of day |`; §7: a row directly after the origination `| lifecycle-outbox retry sweep | origination |` row; a human-gate row (the requeue by a person), if any, in §4's "The human gates" table directly after `| CAP close | portfolio \`CorrectiveActionService.close\` | \`cap-close\` |`;
  - `docs/INTEGRATIONS.md`: a new `### 2f.` section directly before `### Wired adapter: Auto-scoring PD calibration → config-service`, and a canonical-table row directly after the ``| `CORE_BANKING` | `AccountConduct` (D2) |`` row (line 43).
- **Do NOT edit**: `CLAUDE.md`, `.github/workflows/*`, helix-auth `ApiClientScopes` (no new INTERNAL_ONLY entry: the ack door must stay grantable to the CBS's own client, and run-now is already covered), the gateway `application.yml`, `MasterSeeder.java`, `_ai_safety_harness.py`, `e2e_postgres_profile.py`, `e2e_exports_extended.py`, and every frontend file.
- **Generated files**: two new HTTP clients (`portfolio.cbs-delivery`, Q5 `config.staging-preview`), both built through `HelixRestClients`. Run `check_http_client_timeouts.py`. Regenerate `docs/HTTP-CLIENT-INVENTORY.md` with `gen_http_client_inventory.py` and commit it on this branch (CI runs `--check`); the integrator never hand-merges it and re-runs the generator after the merge. No prompt or dependency changes, so `sbom/` is untouched.

**Coordinator's cross-lane resolution (binding; see also "Coordination" in the common brief).** Every anchor above was
checked verbatim at the cut and is distinct from every other lane's.
- **Neighbours.** `ProtectedAction`: lanes a, c, d insert mid-enum at their own constants and lane e appends at
  `SHARIA_BOARD_VOTE`. `MasterController.gate()`: lane a inserts after `opportunityScoring.validate(...)`, 26 lines
  above your last-line anchor. `ConfigService`: lane e's CAPITAL_SA blocks sit after the PRICING blocks, below the
  WORKFLOW_DEFINITION blocks your NPA blocks precede. `LlmEgressPolicy`: lane e adds an `@Autowired` setter plus an
  instance initializer directly before `/** The boot property that lists a channel's hosts. */` and `case BROKER` as
  the FIRST case after `return switch (channel) {`; your compatibility constructor goes directly after the
  `@Autowired` constructor's closing brace (before the `/** The E1 shape ...` javadoc) and `case CBS` after
  `case DATA`, so the hunks never touch. `run_regression.py`: no other lane is near `e2e_account_conduct`.
  `DEPLOYMENT-AIR-GAPPED.md`: lane e's broker row goes directly BEFORE the D3 row, yours directly after it.
  `DEPLOYMENT-HA-DR.md` §7: lane d's row follows the `report schedule sweep` row and lane f's the `seeders and
  backfills` row. `INTEGRATIONS.md`: lane d's `#### 2d-P` goes before `### 2e.`, lane e's `### 2g` before
  `### Outbound read: Power BI`; your `### 2f.` before `### Wired adapter` stands.
- **Single owner.** Lane b alone edits `Export.java`, `Canonical.java`, `RulePackSeeder.java`,
  `RulePackSignoffService.java` and `ExportService.java` this week.
- **Overlaps.** Lane a owns limit cancellation, facility closure and the CLOSED node status (do not build them): the
  LIMIT_SANCTION feed quotes the node's status verbatim, with no edit. Lane a's take-out restructure link (closure
  RESTRUCTURED) never reaches `EclEngine`; your `NPA_STAGING` restructure cuts read the collections restructure exactly
  as today. Lane e owns `e2e_postgres_profile.py`; prove your concurrency in `e2e_cbs_writeback`.
- **PromptNormaliser.PREFIXES.** Lane a owns the existing list lines. If a `"<PFX>-" +` reference generator proves
  unavoidable (prefer a numeric id), add it on ONE new line directly after `    public static final List<String> PREFIXES = List.of(`
  and name it in the handoff.
- **Suites.** Assert the channel set and the airgap check ids as a superset (`>=`), never equality: lane e adds
  `BROKER` / `EGRESS_BROKER` and lane f a DMS-credentials check.

**Q1. The COLLATERAL feed.**
- `POST /portfolio/api/exports/collateral` (X-Actor, default-free: 400 when blank). `generateCollateral` copies `generateLimits`. Key `"CORE_BANKING:COLLATERAL_REGISTER:" + asOf`; envelope `Export.Envelope.of(DownstreamSystem.CORE_BANKING, "COLLATERAL_REGISTER", key, VERSION, recs)`.
- The population is the booked book (`exposures.findAll()`), as for LIMITS. For each exposure it quotes origination's owner reads:
  - `GET /api/applications/{ref}/collaterals`;
  - `GET /api/applications/{ref}/facilities`, used only to look up `facilityId` → the facility `reference`.
  - Both go through two new `DownstreamFeedClient` methods. The base-url is `helix.origination-service.base-url` (already in portfolio's `application.yml`). Use the same 5 s / 30 s client.
- Never read `/api/report-sources/collaterals` (INTERNAL_ONLY) or any table of origination.
- Fail loud: any failure, a 404 included, is 502 through `unavailable(...)` naming the path. No batch is persisted (a CBS cannot tell an empty day from an outage).
- `CollateralLineRecord`:
  - fields: `collateralId`, `applicationRef`, `obligorRef`, `facilityRef`, `facilityBasis` (FACILITY | DEAL_LEVEL | UNRESOLVED), `collateralType`, `currency`, `marketValue`, `valuationDate`, `valuationSource`, `haircut`, `perfectionStatus`, `perfectionDate`, `chargeRanking`, `priorChargeStatus`, `registryAssetId`, `instrumentRef`, `instrumentQuantity`, `insurancePolicyRef`, `insuranceExpiry`, `asOf`;
  - values are verbatim in origination's own types (`marketValue` and `haircut` stay `double`), never rounded or converted;
  - a collateral with no currency is `currency: null` (w2-lane-c decision 14), never the deal's;
  - a null `facilityId` is DEAL_LEVEL; an id absent from the facilities read is UNRESOLVED with `facilityRef: null`, never guessed;
  - excluded on purpose (free text, possibly personal): `description`, `owner`, `location`, `insurerName`, `counterpartyName`, and the climate and confirmation fields.
- Idempotent per as-of day: the first call is the day's snapshot (as for LIMITS). `persistInOwnTx` then `EXPORT_GENERATED` (SYSTEM).
- The eight existing feeds are byte-identical; `ExportBatch.status` stays `GENERATED` for every feed (delivery state lives only in the outbox).

**Q1. The CBS endpoint and the `CBS` egress channel.**
- **Two keys, each maker-checker:**
  1. an APPROVED, `enabled` `CBS_ENDPOINT/<CODE>` master record;
  2. its exact host on the `CBS` channel: boot `HELIX_CBS_EGRESS_ALLOWED_HOSTS` (loopback by default), or an ACTIVE `LLM_EGRESS_ALLOWLIST` record naming channel `CBS`.
  - Approving a host for DATA never approves it for CBS, and the reverse.
- **Why a new channel and not DATA** (the conservative choice): DATA is for inbound fetches from licensed third parties. CBS write-back sends the bank's own figures of record out, which is a different risk class. One host approval must never open both.
- **`CBS_ENDPOINT` payload**, closed: an unknown key is 400. It is checked by helix-common `com.helix.common.export.CbsEndpointPolicy.validate` at submit, bulk and approval (through `gate()`), and again by portfolio on every read; a record failing it is HELD, never sent:
  - the record key: `[A-Z0-9_]{1,40}`;
  - `endpoint`: https, or http only to a loopback host; no userinfo, query or fragment;
  - `host`: exactly the endpoint's host, in lower case;
  - `feeds`: a non-empty subset, with no duplicates, of `CORE_BANKING:LIMIT_SANCTION`, `CORE_BANKING:COLLATERAL_REGISTER`, `FINANCE_GL:PROVISION_ENTRY`;
  - `enabled` (boolean) and `deliverFromAsOf` (ISO date), both required: enabling an endpoint never floods it with history;
  - `ackMode`: `SYNC` | `ASYNC`. `ackPrincipal` (an `apiclient.<id>`) and `ackTimeoutHours` (1–168) are required for ASYNC and refused for SYNC;
  - `timeoutMs` (500–30000), `maxAttempts` (1–50), `backoffBaseSeconds` (5–3600; doubling, capped at 6 h);
  - `purpose` and `owner`: non-blank text.
- No record ships. Every coverage read then says `NOT_CONFIGURED` and the sweep sends nothing.
- **No credential in Helix.** Authenticity is the deployment's network layer: mTLS at an internal relay, or a network secret on the host. Owner question 2.
- A refused send is audited `CBS_EGRESS_REFUSED` (SYSTEM, subject `CbsDelivery/<id>`), with nothing sent. This covers a host off the channel, a host not equal to the record's, and a record that fails validation.

**Q2. The delivery outbox** (portfolio `com.helix.portfolio.cbs`).
- **Enqueue.** The `cbs-delivery-sweep` (`ScheduledSweep` through `ScheduledSweepRunner`; lock `portfolio.cbs-delivery-sweep`; `helix.portfolio.cbs-delivery.sweep-interval-ms` 60000) runs in this order:
  1. It reads the `CBS_ENDPOINT` records STRICTLY. On an outage the pass ends, records `CBS_REGISTRY_UNAVAILABLE`, and sends nothing.
  2. For each enabled record and subscribed feed, it enqueues every batch with `asOf >= deliverFromAsOf` that has no row yet.
  3. One `cbs_deliveries` row per (endpoint, batch idempotency key), under `KeyedLock("cbs-delivery", <endpoint>|<key>)` (registered) as the first statement, plus unique `uq_cbs_delivery_endpoint_key` on both lines.
  4. At enqueue it pins `payload_sha256` (the canonical bytes of the stored envelope). Risk to check: the envelope is a `Map` through `MapConverter`, so "canonical bytes" must be ONE definition, the stored `export_batches.envelope` text verbatim, used at the pin, at the send and in the suite, never a fresh re-serialisation.
  5. Each pass is bounded: `helix.portfolio.cbs-delivery.max-per-pass`, 20 attempts.
- **Attempt.** Claim the row in a short transaction (KeyedLock first, re-read, status PENDING and due). Then:
  - send with NO transaction open: POST the stored envelope's bytes verbatim, re-checking their sha256 against the pin first. A mismatch is terminal `BATCH_CHANGED`;
  - headers: `Idempotency-Key: <batch idempotencyKey>`, `X-Helix-Contract: helix.cbs.delivery/1`, `X-Helix-Payload-Sha256`, `X-Helix-Endpoint`;
  - client: `HelixRestClients.named("portfolio.cbs-delivery").jdk(b -> b.followRedirects(HttpClient.Redirect.NEVER))`, with the per-request timeout from the record and a bounded answer read (`max-answer-bytes`, 262144);
  - mark the row and append one `cbs_delivery_attempts` row in a second short transaction.
- **Answer evidence.** Every answer body is stored BEFORE it is parsed: `dms.storeAsService("CbsDelivery", "<deliveryId>", ..., "system.cbs-delivery")`, then `dms.notServedBecause(id)`. A quarantined answer is `ANSWER_QUARANTINED`: nothing parsed, nothing applied.
- **The `helix.cbs.ack/1` answer**: `{status ACK | NACK | RECEIVED, cbsReference, idempotencyKey (echo), recordsAccepted, recordsRejected, errors[]}`. How each answer is treated:

| CBS answer | Row status | Terminal? |
|---|---|---|
| 2xx ACK, echo matches, accepted = recordCount, rejected 0 | `ACKED` | yes |
| 2xx ACK with rejected > 0 (counts reconcile) | `PARTIAL` (errors kept) | yes |
| 2xx ACK whose counts do not reconcile | `DISCREPANT` (`CBS_ACK_COUNT_MISMATCH`) | yes |
| 2xx NACK | `NACKED` (errors kept) | yes, not requeueable |
| 2xx RECEIVED under ASYNC | `AWAITING_ACK`; past `ackTimeoutHours` it shows `ackOverdue: true` | no |
| 2xx RECEIVED under SYNC, an echo mismatch (`CBS_ACK_KEY_MISMATCH`), or an unreadable 2xx | stays PENDING with backoff | after `maxAttempts`: `FAILED` |
| 3xx | `REFUSED` (`CBS_REDIRECT_NOT_FOLLOWED`) | until a person requeues |
| 4xx | `REFUSED` | until a person requeues |
| 5xx, timeout, connection refused | stays PENDING with backoff | after `maxAttempts`: `FAILED` |
| egress refused, record disabled or invalid | `HELD` with the reason | no; resumes by itself once allowed (audited on a state change only) |

- **Never a silent drop.** `GET /portfolio/api/cbs/coverage?asOf=` lists every endpoint × subscribed feed with one state each: `NOT_CONFIGURED`, `ENDPOINT_DISABLED`, `BEFORE_DELIVER_FROM`, `NOT_GENERATED` (no batch that day; this lane never generates one), `NOT_YET_ENQUEUED`, or the row's status.
- **Reads.** `GET /portfolio/api/cbs/deliveries[?status=&endpoint=]` and `/{id}` (with its attempts and evidence document ids).
- **Requeue.** `POST /portfolio/api/cbs/deliveries/{id}/requeue {reason}`:
  - a named PERSON: X-Actor 400, reason 400, a non-HUMAN kind 403 `forbiddenAutonomy`;
  - holding `cbs-delivery-operate`;
  - only from `REFUSED`, `FAILED` or `ANSWER_QUARANTINED`, else 409 `CBS_DELIVERY_NOT_REQUEUEABLE`;
  - under the same KeyedLock. It resets the attempt count, keeps every earlier attempt, records `requeued_by` / reason, and stamps `CBS_DELIVERY_REQUEUED` (HUMAN).
- Reads need `cbs-delivery-operate` too; an RBAC outage follows the posture.
- **Audit**: `CBS_DELIVERY_ENQUEUED`, `CBS_DELIVERY_ATTEMPTED`, and one event per terminal status, all SYSTEM.
- **Invariant**: nothing on this path writes an exposure, ECL row, limit, collateral, export batch or status.

**Q3. The `NPA_STAGING` pack** (contract `helix.npa-staging/1`; helix-common `com.helix.common.provisioning.NpaStagingSchema`).
- Every key is required; there are no defaults and no literal fallbacks, so `e2e_fixture_blindspots` sees nothing new. An unknown key is a problem.
- Today's sources and the IN-RBI seed (AE-CBUAE and BH-CBB use the code defaults where PROVISIONING has no key):

| Key | Today's source | IN-RBI seed |
|---|---|---|
| `eclStaging.stage2Dpd` / `stage3Dpd` | `sicr_dpd_stage2` / `sicr_dpd_stage3` | 30 / 90 |
| `eclStaging.stage2Grades` | `SICR_GRADES = List.of("CCC", "CC", "C")` | CCC, CC, C |
| `eclStaging.stage3Grades` | `"D".equalsIgnoreCase(grade)` in `stage(...)` | D |
| `eclStaging.notchDowngradeStage2` | `sicr_notch_downgrade_stage2` (0 = off) | 3 |
| `eclStaging.lifetimePdHorizonYears` | `Math.pow(1 - pd12m, 3)` | 3 |
| `irac.substandardDpd` / `doubtfulDpd` | `irac_dpd_substandard` / `irac_dpd_doubtful` | 90 / 365 |
| `irac.lossGrades` / `lossMinDpd` | `"D"` and `dpd >= doubtfulDpd` in `iracClass(...)` | D / 365 |
| `irac.doubtfulBands.d1MaxDpd` / `d2MaxDpd` | `irac_doubtful_d1_max_dpd` / `_d2_` | 730 / 1460 |
| `sma.enabled`, `sma0MaxDpd` / `sma1MaxDpd` / `sma2MaxDpd` | `sma_enabled`, `sma_0/1/2_max_dpd` | true, 30 / 60 / 90 (AE: false) |
| `restructure.holdMonths` / `classificationFloor` | `restructure_npa_hold_months` / `restructure_classification_floor` | 12 / SUB_STANDARD (AE: 0) |
| `restructure.stageFloor` / `daysPerMonth` | `EclStage.STAGE_2` / `days / 30` in `monthsSince` | STAGE_2 / 30 |

- **Schema rules**:
  - integers only;
  - `0 < stage2Dpd <= stage3Dpd`;
  - `substandardDpd < doubtfulDpd <= lossMinDpd`;
  - `doubtfulDpd <= d1MaxDpd < d2MaxDpd`;
  - `sma0 < sma1 < sma2 <= substandardDpd`;
  - grades on the AAA..D master scale (`NpaStagingSchema.MASTER_SCALE`, in lock-step with portfolio `GradeLadder.GRADES`), with the stage-2 and stage-3 lists disjoint;
  - `classificationFloor` is an `IracClass`, never parsed loosely (today's `parseIrac` silently falls back to SUB_STANDARD);
  - `stageFloor` is an `EclStage`;
  - `daysPerMonth` is 28–31 and `lifetimePdHorizonYears` 1–30.
- The schema runs at draft (400), at sign-off (409), and in the engine.
- What stays in PROVISIONING, unchanged: IRAC enablement (`irac_provision_rates`, empty means disabled), the rates, the age-band rates, `ecl_macro_overlay`, `reported_provision_policy`, the CRILC threshold and the `dp_*` keys.
- **Seeds.** `unsignedPack(...)` as v1, UNSIGNED and INACTIVE, on an empty line in each jurisdiction, so nothing changes on any deployment until two people sign. The policy and model-risk signatures go through the existing sign-off (POLICY_APPROVER + MODEL_RISK, signer ≠ author, policy ≠ model risk).
- **Engine.** A new `StagingRules` input, built per jurisdiction by `PortfolioUpstreamClient.stagingPack(jur)`. Unlike `pack(...)`, it tells the three cases apart:

| Config answer | Engine path | `stagingBasis` |
|---|---|---|
| 404: no pack in force | today's `pack.number("…", literal)` reads, left verbatim in `EclEngine` | `PROVISIONING_KEYS` |
| a pack that passes the schema | the pack's rules | `NPA_STAGING`, with code and version |
| an outage | the PROVISIONING keys, fail-soft like the PROVISIONING read today; a WARN | `NPA_STAGING_UNREADABLE` |
| a pack in force that fails the schema | saved run: 409 `NPA_STAGING_INVALID`, nothing saved; transient reads: the keys | `NPA_STAGING_INVALID` |

- Every caller that passes a jurisdiction's PROVISIONING pack also passes its staging rules: `computeEcl`, `summary()`, `exposures()` (the listed stage), `eclPreview` / `PortfolioDashboardService`. `MisService.eclByStage` keeps its `mis_fallback` constant (Q7).
- On the legacy path every figure and classification of `EclResult`, its trace and the `ECL_COMPUTED` audit text stay byte-identical; the row gains only the three pin fields below (`PROVISIONING_KEYS`, nulls). The NPA path adds only the trace keys `stagingBasis` and `stagingPack` and the audit detail `stagingPack`.
- **Pin.** Nullable `ecl_results` columns `staging_basis`, `staging_pack_code` and `staging_pack_version` are written on every new row. A row written before this lane reads "not recorded". Add `GET /portfolio/api/portfolio/exposures/{reference}/ecl/history` (read-only), so a test can see that earlier rows keep their pins.
- **Q5 Staging Impact Preview** `GET /portfolio/api/provisioning/staging/preview?packCode=&version=`:
  - read-only, with no model call;
  - it reads the candidate through `/rulepacks/lookup` (strict, 502) and runs every booked exposure of the pack's jurisdiction under the rules in force and under the candidate;
  - it reports each moved stage / IRAC / SMA / band, and the ECL / IRAC / reported-provision deltas per currency (BookMoney: never added across currencies);
  - it is capped at 500 exposures, stated with `truncated`.
- **Q5 preview-ack.** The model-risk sign-off of an inactive `NPA_STAGING` is 409 until that signer recorded the ack. Config re-reads the preview server-side (`config.staging-preview`, base-url `@Value("${helix.staging-preview.base-url:${PORTFOLIO_SERVICE_URL:http://localhost:8086}}")`, as `DecisionPreviewClient` / `AccessReportService` do: config's `application.yml` holds no portfolio URL and `run-all.sh` sets none, so a placeholder with no default stops config-service booting) outside any transaction and stores its sha256. A truncated preview is 409 `PREVIEW_TRUNCATED`.
- **Q5 overlap guard.** While an `NPA_STAGING` is in force for the jurisdiction, a PROVISIONING draft (400) or sign-off (409) that changes a flat staging key from the active PROVISIONING value is refused, naming `NPA_STAGING`.

**Q4. The asynchronous acknowledgement.**
- `POST /portfolio/api/cbs/acknowledgements/ingest/core-banking` with a canonical `Envelope` (source `CORE_BANKING`).
- The guard key is `CBS_ACK/<endpointCode>/<envelope idempotencyKey>` (at most 200 characters, else 400). A replay returns the prior result.
- The caller (X-Actor) must be an API client (`PrincipalKind.isApiClient`) equal to the endpoint's `ackPrincipal`. A person, `system.*` or another client is 403.
- The raw body is stored as DMS evidence first; quarantined is 409 `CBS_ACK_QUARANTINED`, with nothing applied.
- The connector maps the body to `Canonical.CbsAcknowledgement`, then refusals apply:
  - an unknown delivery is 404 `CBS_ACK_UNKNOWN_DELIVERY` (evidence kept, nothing applied);
  - a delivery already terminal is 409 `CBS_ACK_ALREADY_TERMINAL`;
  - a key echo mismatch is 409 `CBS_ACK_KEY_MISMATCH`.
- Otherwise it applies the same status table and stamps `CBS_ACK_INGESTED` (SYSTEM).
- Lock order: `ingest` (the guard) then `cbs-delivery`. Nothing takes them in the reverse order.

**Q6. The notice.** `CBS_DELIVERY_FAILED` through `LifecycleNoticeService.record(...)` on `FAILED`, `REFUSED`, `NACKED`, `PARTIAL`, `DISCREPANT` and `ANSWER_QUARANTINED`.
- Dedupe `cbs:<deliveryId>:<status>:<attempts>`. Route: LOAN_OPS. No applicant leg.
- Seeded by a new `@Order(31)` `CbsWritebackSeeder` (coordinator: lane a's `ServicingSeeder` holds 30); `MasterSeeder` is not touched.

**Data model and migrations** (portfolio only; each with its PostgreSQL twin, the same version and description; `check_migration_parity.py` green):
- `V1.280__q_cbs_delivery_outbox.sql`:
  - `cbs_deliveries`: id, endpoint_code, idempotency_key, export_batch_id, feed, as_of, payload_sha256, status, attempts, next_attempt_at, last_reason, cbs_reference, records_accepted, records_rejected, errors, ack_overdue_at, requeued_by, requeue_reason, created_at, updated_at;
  - unique `uq_cbs_delivery_endpoint_key` on (endpoint_code, idempotency_key), and an index on (status, next_attempt_at);
  - `cbs_delivery_attempts` (append-only): id, delivery_id, attempt_no, started_at, finished_at, endpoint_host, http_status, outcome, reason (through `UpstreamErrors.reason`), response_sha256, evidence_doc_id; index on delivery_id.
- `V1.281__q_ecl_staging_pin.sql`: three NULLABLE `ecl_results` columns (no truthful default exists).
- Config, limit and origination need none: masters and packs are payload, and the feeds read existing APIs. Leave `V2.28x` / `V106.28x` unused.
- Prove the `ecl_results` ADD COLUMN over live rows with `e2e_flyway_migration.py --service portfolio-service --version 1.281 --base <a populated portfolio data dir taken BEFORE V1.280>` (a private OS-assigned port; a base already at 1.281 is refused, so keep a copy of the cut's data dir). Never the no-argument PROBE mode: it binds 8086 and calls `stop-all.sh`.

**e2e.**
- **`e2e_cbs_writeback`**: a private `_ai_safety_harness.Stack` with the services `make_deal`, booking (`POST /portfolio/api/portfolio/exposures/{ref}/register`) and the limit tree (`POST /limits/api/limits/build/{applicationRef}`) need. Portfolio boots with `HELIX_CBS_EGRESS_ALLOWED_HOSTS=127.0.0.1`. A new standard-library `scripts/cbs_stub.py` runs on an OS-assigned port. Its modes: ACK, NACK, PARTIAL, DISCREPANT, RECEIVED, echo mismatch, 500 n times, 400, 302, slow, EICAR body and oversized body. It answers per Idempotency-Key and records every request. Assertions:
  - collateral feed:
    - each line equals origination's read field by field;
    - the excluded fields are absent;
    - a collateral with no currency has a null currency;
    - DEAL_LEVEL / UNRESOLVED are stated;
    - a dead origination is 502 with no batch;
    - the same day returns the same batch id;
    - the eight older feeds are byte-identical;
  - `CBS_ENDPOINT` validation: every rule 400 at submit and at approval; maker ≠ checker;
  - with no record, coverage is `NOT_CONFIGURED` and the stub receives nothing;
  - a host on `second_loopback()` (approved record, host not on the channel) is `HELD` / `CBS_EGRESS_REFUSED`, and the stub saw no byte;
  - an approved, enabled record with `deliverFromAsOf` today:
    - LIMITS, COLLATERAL and GL are delivered and `ACKED`;
    - the stub's body sha256 equals the pin and the stored envelope;
    - the Idempotency-Key equals the batch key;
  - every row in the status table, the attempt rows, the backoff schedule, and `FAILED` after `maxAttempts`;
  - a redirect not followed;
  - an EICAR answer `ANSWER_QUARANTINED`;
  - requeue: X-Actor 400, reason 400, a SERVICE principal 403, `NACKED` 409; then delivered again with the history kept;
  - two concurrent run-now passes give one row and one ACK;
  - Q4: an ASYNC ack from the right client applies; a replay returns the prior result; a person / other client 403; unknown 404; terminal 409;
  - Q6: one notice per failure state;
  - exposures, ECL rows, the limit tree, collaterals and every export envelope are byte-identical before and after every delivery act;
  - `CBS_*` audit events are SYSTEM and the requeue is HUMAN.
- **`e2e_npa_staging_pack`**: a private stack (signing a pack on the shared stack would move every later suite). Book IN-RBI and AE-CBUAE exposures, then set DPD 0 / 20 / 45 / 75 / 100 / 400 / 800 / 1500 through the core-banking ingest, with grades CCC and D on two of them. Assertions:
  - the seeded v1 is UNSIGNED and inactive in all three jurisdictions;
  - its values equal the table above, and an off-scale grade or a broken ordering is 400 at draft and 409 at sign-off;
  - with no pack in force, runs are `PROVISIONING_KEYS`;
  - after two persons sign v1 (and record the Q5 ack), stage, IRAC, SMA, band, ECL, IRAC provision, reported provision and every legacy trace key are BYTE-IDENTICAL, and the row pins `NPA_STAGING` v1;
  - summary, exposures list and dashboard figures are byte-identical too;
  - a v2 (IN-RBI; the CCC / D grades sit on other exposures) moving `stage2Dpd` 30→15, `substandardDpd` 90→60, `sma1MaxDpd` 60→50 and `sma2MaxDpd` 90→60. All four are needed: `substandardDpd` 60 alone breaks `sma2 <= substandardDpd` and is refused at draft. The v2:
    - changes nothing after the policy signature alone;
    - after the model-risk signature, moves exactly the 20-DPD (stage) and 75-DPD (IRAC, SMA) exposures; 45 DPD stays SMA_1 and stage 2;
  - earlier rows keep their v1 pins (history read);
  - a config outage gives `NPA_STAGING_UNREADABLE` (labelled, not refused);
  - Q5: preview figures recomputed independently in the suite; a truncated preview's ack 409; the overlap guard 400 / 409.
- **Stay green**: `e2e_exports_extended`, `e2e_account_conduct`, `e2e_connector_hub`, `e2e_airgap_check`, `e2e_fixture_blindspots`, `e2e_india_rbi`, `e2e_sicr_notch`, `e2e_reporting_exports`, `e2e_rating_pins`, `e2e_100_obligors`, `e2e_smoke`.
- Every abort is a FAIL. Never a vacuous pass: assert at least one line per feed and at least one moved exposure.
- Risk to check: `run_regression.py` gives each suite 900 s, on a shared timeout line lane b must not edit. Drive backoff with a short `backoffBaseSeconds` and run-now, never by waiting for the 60 s sweep.
- **Browser check**: none. This lane adds no UI (Q7).

**Decisions taken** (each also an open question below where marked *):
1. portfolio-service owns every batch and the outbox, beside `ExportBatch`. LIMITS and GL are reused unchanged; COLLATERAL is new and quotes origination's reads.
2. The COLLATERAL feed carries no free text (`description`, `owner`, `location`, `insurerName`, `counterpartyName`).*
3. A new `CBS` egress channel, not DATA. Two keys, each maker-checker.*
4. `CBS_ENDPOINT` is generic maker-checker, not an ACCESS_ADMIN governance control. Its one validator lives in helix-common and also runs on every read.
5. No record ships, and `enabled` / `deliverFromAsOf` are required: delivery is OFF as shipped.
6. No credential, signature or key in Helix.*
7. The request is the stored envelope's bytes, pinned by sha256. `ExportBatch.status` is never changed.
8. 4xx is REFUSED until a person requeues it. NACKED is terminal and not requeueable.* Egress and disabled records HOLD a row and never drop it.
9. The sweep never generates a batch; a missing one is `NOT_GENERATED` on the coverage read.*
10. No `ApiClientScopes` edit and no gateway edit. Each pass is bounded instead of using a long route.
11. `NPA_STAGING` is a new pack type with an unsigned seed, so nothing moves until two people sign it. IRAC enablement and rates stay in PROVISIONING.
12. The seed holds the SHIPPED values, not a copy of each deployment's live PROVISIONING (the preview shows any drift).*
13. A config outage stays fail-soft and labelled, as today; only an invalid pack in force refuses the saved run.*
14. MIS, the collections cut and the GL account map are unchanged this week (Q7).*

**Inherited week-3 and week-2 questions, and how this lane treats each.**
1. *Status-out webhook* (w3-brief-a: "moves to week 4 with Theme Q's outbound adapter"; it needs a `CHANNEL` channel and signing-key custody). Not in lane b's scope list, so it is not built. The CBS channel never carries it; Q7 writes the follow-up reusing this outbox shape on its own channel.
2. *Collateral currency* (w2-lane-c decision 14): applied, and the currency is left null.
3. *DPD buckets from the governed PROVISIONING classes* (w2-lane-c decision 7): the dashboard shows the engine's classes, so it follows `NPA_STAGING` once one is signed. It is byte-identical until then.
4. *Rollout order for AUTO_DECISION_POLICY* (w3-lane-b question 1): untouched. `NPA_STAGING` has no modes and no rollout rule.
5. *The CRM write-back posts without an egress check* (observed in code, not raised before): left unchanged, and owner question 9 asks.

**Owner questions this lane adds** (answer-changing only).
1. Confirm a separate `CBS` channel rather than DATA.
2. How does the CBS authenticate Helix, and Helix the CBS's ack: mTLS at a relay, a network secret, or a signed payload? If signed, who holds the key?
3. Which feeds may a CBS subscribe to? Shipped: a closed list of three.
4. Does the CBS need any excluded collateral field (owner, location, description), masked under DPDP?
5. How is a NACKed day corrected: a restated, versioned batch key, or a person's re-export? Batches are one per day and immutable today.
6. Should Helix generate the CBS batches on its own schedule instead of waiting for a POST?
7. Should a PARTIAL / DISCREPANT answer open a work item, and for which role?
8. Should the saved ECL run refuse (502) when config-service is unreadable, for both packs?
9. Should the CRM write-back move onto an outbox and an egress channel?
10. How long are delivery rows and answer evidence kept? The DMS has no delete.
11. Should the PROVISIONING flat staging keys be retired after a window, and should MIS read the governed packs?
