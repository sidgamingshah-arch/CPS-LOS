# Week 4, lane b: handoff (Theme Q core-banking write-back and the NPA staging pack)

Branch `claude/bdb-w4-b-cbs-writeback`, cut `f1cd787`. Migration block `280`–`289` (portfolio only: `V1.280`, `V1.281`).
**Last tier reached: Q6** (every tier Q1–Q6 built, tested and committed; Q7 is follow-ups only, as the brief orders).
Delivery is OFF as shipped: no `CBS_ENDPOINT` record ships, and every seeded `NPA_STAGING` v1 is UNSIGNED and inactive,
so nothing moves on any deployment until people approve a record or sign a pack.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| COLLATERAL_REGISTER feed | portfolio `ExportService.generateCollateral`, `ExportController` `POST /api/exports/collateral`, `DownstreamFeedClient` (two origination reads), helix-common `Export.CollateralLineRecord` | `CORE_BANKING` / `COLLATERAL_REGISTER`, key `CORE_BANKING:COLLATERAL_REGISTER:<asOf>`. The booked book, each exposure's collaterals quoted verbatim from origination's `GET /api/applications/{ref}/collaterals` (the facilities read only maps `facilityId` → reference: FACILITY / DEAL_LEVEL / UNRESOLVED). No free text (`description`, `owner`, `location`, `insurerName`, `counterpartyName`, climate / confirmation fields). A null currency stays null. Any read failure, a 404 included, is 502 with no batch. X-Actor required (400). Idempotent per day; the eight older feeds unchanged. |
| `CBS` egress channel | helix-common `LlmEgressPolicy` (`Channel { LLM, OCR, SCAN, DATA, CBS }`, boot `helix.llm.egress.cbs-allowed-hosts` / `HELIX_CBS_EGRESS_ALLOWED_HOSTS`, loopback; compatibility constructor kept), config `LlmEgressAllowlistValidator` (the coordinator's three byte-identical lines + class comment) | Separate from DATA: approving a host for one never opens the other. |
| `CBS_ENDPOINT` schema | helix-common `export/CbsEndpointPolicy`, called last in config `MasterController.gate()` (submit, bulk, approval) and again by portfolio `CbsEndpointRegistry` on every read | Closed payload (an unknown key 400): key `[A-Z0-9_]{1,40}`; https, or plain http only to `localhost`, `::1` or an IPv4 literal in 127/8; no userinfo / query / fragment; **no host ending in a dot** (review fix); `host` = the endpoint's host in lower case; `feeds` a non-empty, duplicate-free subset of the three CBS feeds; `enabled` + `deliverFromAsOf` required; `ackMode` SYNC / ASYNC (ASYNC needs `ackPrincipal` `apiclient.<id>` + `ackTimeoutHours` 1–168, SYNC refuses both); `timeoutMs` 500–30000, `maxAttempts` 1–50, `backoffBaseSeconds` 5–3600; `purpose`, `owner`. A record failing it on read is HELD, never sent. |
| Delivery outbox (Q2) | portfolio `com.helix.portfolio.cbs` (`CbsDeliveryService`, `CbsDeliverySweep`, `CbsHttp`, `CbsEndpointRegistry`, `CbsDelivery`, `CbsDeliveryAttempt`), V1.280 | `cbs-delivery-sweep` (ScheduledSweepRunner, `portfolio.cbs-delivery-sweep`, 60 s, ≤ 20 posts a pass): strict registry read (outage = `CBS_REGISTRY_UNAVAILABLE`, nothing sent); one row per (endpoint, batch key) under `KeyedLock("cbs-delivery", …)` + unique index; the sha256 pinned over the stored `export_batches.envelope` text verbatim; claim / post with no transaction open / mark; headers `Idempotency-Key`, `X-Helix-Contract: helix.cbs.delivery/1`, `X-Helix-Payload-Sha256`, `X-Helix-Endpoint`; redirects never followed; bounded answer read; every answer stored as DMS evidence and checked for quarantine BEFORE it is parsed; the brief's status table exactly (ACKED / PARTIAL / DISCREPANT / NACKED / AWAITING_ACK + `ackOverdue` / PENDING with doubling backoff capped at 6 h → FAILED / REFUSED for 3xx and 4xx / HELD for egress or record refusals / ANSWER_QUARANTINED / BATCH_CHANGED). `GET /api/cbs/coverage?asOf=` (NOT_CONFIGURED, ENDPOINT_DISABLED, BEFORE_DELIVER_FROM, NOT_GENERATED, NOT_YET_ENQUEUED or the row's status), `GET /api/cbs/deliveries[?status=&endpoint=]`, `/{id}` with attempts and evidence ids, `POST /{id}/requeue {reason}` (person, `cbs-delivery-operate`, from REFUSED / FAILED / ANSWER_QUARANTINED only, history kept, `CBS_DELIVERY_REQUEUED` HUMAN). Audit `CBS_DELIVERY_ENQUEUED` / `_ATTEMPTED` / one per terminal status, `CBS_EGRESS_REFUSED`, all SYSTEM. |
| `cbs-delivery-operate` | helix-common `ProtectedAction` (LOAN_OPS, CREDIT_ADMIN), after `EXTERNAL_DATA_QUOTA_OVERRIDE` | Reads and requeue. |
| Asynchronous acknowledgement (Q4) | `POST /portfolio/api/cbs/acknowledgements/ingest/core-banking`, `CbsAckConnector`, helix-common `Canonical.CbsAcknowledgement` | Canonical envelope, source CORE_BANKING. The caller must be an API client that is some ASYNC endpoint's `ackPrincipal` BEFORE any byte is stored (403 otherwise, nothing kept); a body over `max-ack-bytes` (256 KiB) is 413; the raw bytes stored as evidence first (quarantined 409 `CBS_ACK_QUARANTINED`); guard key `CBS_ACK/<endpoint>/<key>` (≤ 200 chars, replay = prior result); 404 unknown delivery, 409 terminal / not awaiting / key mismatch; then the same status table, `CBS_ACK_INGESTED` SYSTEM. Lock order ingest → cbs-delivery. |
| `NPA_STAGING` pack (Q3) | helix-common `provisioning/NpaStagingSchema` (`helix.npa-staging/1`), config `ConfigService` draft (400) / sign-off (409) blocks, `RulePackSeeder` (`rbi_npa_staging_v1` IN-RBI, AE-CBUAE, BH-CBB lines, UNSIGNED), portfolio `StagingRules`, `PortfolioUpstreamClient.stagingPack`, `EclEngine`, `PortfolioService`, `PortfolioDashboardService` | Every key required, closed, integers only, the brief's orderings, master-scale grades (stage lists disjoint), strict `IracClass` / `EclStage`. Engine lanes: 404 → the PROVISIONING keys verbatim (`PROVISIONING_KEYS`); a valid pack → its rules (`NPA_STAGING` + code / version); outage → keys, WARN, `NPA_STAGING_UNREADABLE`; a pack in force that fails the schema → saved run 409 `NPA_STAGING_INVALID`, transient reads on the keys. `computeEcl`, `summary()`, `exposures()`, `eclPreview` / dashboard all pass the staging rules. Legacy path byte-identical; the row gains only the pins. |
| ECL run pin | `ecl_results.staging_basis / staging_pack_code / staging_pack_version` (V1.281, nullable), `GET /portfolio/api/portfolio/exposures/{ref}/ecl/history` | A row before V1.281 reads "not recorded". |
| Staging Impact Preview (Q5) | portfolio `StagingPreviewService`, `GET /api/provisioning/staging/preview?packCode=&version=`; config `StagingPreviewClient` (`config.staging-preview`), `RulePackSignoffService.previewAck`, `ConfigService.previewAckRefusals` | Read-only, no model call: every booked exposure of the pack's jurisdiction under the rules in force and under the candidate; moved stage / IRAC / SMA / band; ECL / IRAC / reported deltas per currency; capped at 500 with `truncated`; **`incomplete` + `upstreamOutages` when a restructure read failed** (review fix). The model-risk sign-off of an inactive NPA_STAGING is 409 until that signer recorded the ack; config re-reads the preview server-side outside any transaction and stores its sha256; a truncated preview is 409 `PREVIEW_TRUNCATED`, an incomplete one 409 `PREVIEW_INCOMPLETE`. |
| PROVISIONING overlap guard (Q5) | config `ConfigService` | While an NPA_STAGING is in force for the jurisdiction, a PROVISIONING draft (400) or sign-off (409) that moves a flat staging key from the active value is refused `STAGING_OVERLAP`, naming NPA_STAGING. |
| `CBS_DELIVERY_FAILED` notice (Q6) | config `CbsWritebackSeeder` `@Order(31)` (absent-only: the email template + `NOTIFICATION_ROUTE` to LOAN_OPS, no applicant leg); portfolio `LifecycleNoticeService.record` on FAILED, REFUSED, NACKED, PARTIAL, DISCREPANT, ANSWER_QUARANTINED | Dedupe `cbs:<deliveryId>:<status>:<attempts>`. |
| Airgap / posture | `scripts/airgap_check.py` (`EGRESS_CBS`, `LIVE_CBS_ENDPOINT` on enabled records), `scripts/e2e_airgap_check.py` (set's first line + a planted failure), `docs/DEPLOYMENT-AIR-GAPPED.md` §1 row | Superset assertions only. |
| Docs | `docs/INTEGRATIONS.md` `### 2f.` + canonical row; `docs/DEPLOYMENT-HA-DR.md` §4 invariant row, §4 human-gate row (requeue), §7 sweep row; `docs/HTTP-CLIENT-INVENTORY.md` regenerated (`portfolio.cbs-delivery`, `config.staging-preview`) | |
| Suites | `scripts/e2e_cbs_writeback.py`, `scripts/e2e_npa_staging_pack.py`, `scripts/cbs_stub.py` (standard library, OS-assigned port; ACK, NACK, PARTIAL, DISCREPANT, RECEIVED, echo mismatch, 500×n, 400, 302, slow, EICAR, oversized), registered after `e2e_account_conduct` | Both on private stacks. |

## 2. Commits
| Commit | Subject |
|---|---|
| `6555345` | Q1: the COLLATERAL_REGISTER feed, the CBS egress channel and the CBS_ENDPOINT schema |
| `f94351f` | Q2: the CBS delivery outbox with synchronous ACK / NACK |
| `af6871b` | Q3: the NPA_STAGING pack (helix.npa-staging/1) pinned on every ECL run |
| `553aa51` | Q4: the CBS's asynchronous acknowledgement through the canonical ingest |
| `698b274` | Q5: the Staging Impact Preview, its preview-ack gate and the overlap guard |
| `636bb1d` | Q6: the CBS_DELIVERY_FAILED notice, seeded by CbsWritebackSeeder |
| `c4ef4a0` | Review fixes (first session): authorise and bound a CBS acknowledgement before keeping it; loopback is an IP literal |
| `0eba4f2` | Test honesty (first session): probe previews for every governed cut; discriminating checks |
| `681d1cc` | Independent review fixes (this session): an incomplete staging preview cannot be acknowledged; no trailing-dot host |
| this commit | the handoff |

## 3. Migrations
| Service | SQLite | PostgreSQL twin |
|---|---|---|
| portfolio | `V1.280__q_cbs_delivery_outbox.sql` (`cbs_deliveries`, `uq_cbs_delivery_endpoint_key`, `(status, next_attempt_at)` index, append-only `cbs_delivery_attempts` + index) | `V1.280__q_cbs_delivery_outbox.sql` |
| portfolio | `V1.281__q_ecl_staging_pin.sql` (three NULLABLE `ecl_results` columns) | `V1.281__q_ecl_staging_pin.sql` |

Config, limit and origination need none (masters and packs are payload). `check_migration_parity.py` OK.

## 4. Verification
All on this session, JDK 21 (`-Dmaven.compiler.release=21` on the command line only).

1. `mvn -DskipTests -Dmaven.compiler.release=21 clean package`: OK (before and after the review fixes).
2. **Full regression, run 1** (fresh `HELIX_DATA_DIR`, build `0eba4f2`, report `regression-reports/20261223T072300`):
   216 suites, **16,956 passed, 4 failed**, 62 min. The 4 failures are exactly this session's four new review checks
   (`e2e_cbs_writeback` 3a `BAD_TRAILDOT`; `e2e_npa_staging_pack` 5e ×3): the fixed scripts were committed mid-run while
   the stack still ran the pre-fix jars, so this run doubles as the proof that the new checks fail on the unfixed code.
   Every other suite green, including every suite on the brief's stay-green list.
3. **Full regression, run 2** (a second fresh `HELIX_DATA_DIR`, final code `681d1cc`, run at the handoff-draft commit
   `80ae214`, report `regression-reports/20261223T082839`): **216 suites, 16,960 passed, 0 failed**, 63 min, Overall PASS
   (the week-3 head ran 214 suites / 16,714; the two new suites add 245). `e2e_cbs_writeback` 102 / 0,
   `e2e_npa_staging_pack` 143 / 0, `e2e_lifecycle_rekyc` last.
4. Lane suites on the fixed build (private stacks, a scratch copy of the tree): `e2e_cbs_writeback` **102 passed, 0
   failed**; `e2e_npa_staging_pack` **143 passed, 0 failed**.
5. `e2e_flyway_migration.py --service portfolio-service --version 1.281 --base <populated pre-1.281 copy>`: **28 passed,
   0 failed** (4 live `ecl_results` rows: ids and every pre-existing column byte-identical, the three columns NULL on
   every legacy row, no index lost, schema self-check 29/29). How the base was made: no data dir from the cut survived
   the usage-limit pause, so a `sqlite3` backup of run 1's populated `portfolio.db` was rolled back to V1.280 (the
   V1.281 history row deleted and its three columns dropped). V1.280 creates only new tables; it was not run through the
   harness separately.
6. Frontend (no UI change in this lane): `npm ci`, `tsc --noEmit`, `vite build`, `ui-contract-lint --strict` (0
   violations, 202 files), every `npm run *:selftest` (case 268, export 27, i18n 210, lint 194, nomenclature 14, rtl 0
   failures, screens 18, session 66, work 110, workbench 139; all 0 failed). The browser suites were not run: no screen
   changed.
7. Static guards: `check_migration_parity` OK, `check_http_client_timeouts` OK, `check_pinned_supply_chain` OK,
   `airgap_check` 20 checks 0 failed, `gen_http_client_inventory --check` up to date. `sbom/` untouched (no prompt,
   prompt site, dependency or frontend bundle change).

## 5. Independent review
**This session** ran a Workflow of three reviewers that did not write the code (backend correctness / governance,
security, test honesty), each followed by an adversarial verifier told to refute every finding.

| Finding | Lens | Verdict | Fix |
|---|---|---|---|
| The Staging Impact Preview read the restructure context fail-soft: with decision-service down every exposure read as not restructured, the preview said nothing, and config stored it as the model-risk signer's evidence (a `holdMonths` / `classificationFloor` change could preview as no effect) | backend | CONFIRMED | Strict read per exposure; the preview states `incomplete` + `upstreamOutages`; the ack is 409 `PREVIEW_INCOMPLETE` (also when completeness is not stated). Suite 5e. |
| `http://localhost./cbs` passed the loopback rule (the egress normaliser strips the dot; the resolver sends `localhost.` to DNS) | security | CONFIRMED | `CbsEndpointPolicy` refuses an endpoint host ending in a dot. Suite 3a `BAD_TRAILDOT`. |
| `raise Abort("origination did not come back")` was not counted as a FAIL, so the suite could skip §2c–13 and exit 0 | tests | CONFIRMED | `main()` counts every abort as a FAIL. |
| The 409 at NPA_STAGING sign-off was never exercised (only a vacuous negative readiness check) | tests | CONFIRMED | A valid BH-CBB draft's stored payload is broken in config's database and signed: 409 naming the ordering, inactive, no signature. |
| Approval-time CBS_ENDPOINT validation not asserted | tests | REFUTED (portfolio re-validates every record on read and HOLDs an invalid one; a weaker assertion, no reachable defect) | none |
| Four of the eight older feeds compared by shape only | tests | REFUTED (the diff touches no older feed's code) | none |

**The first session** also ran a review round before the pause (commits `c4ef4a0`, `0eba4f2`): an acknowledgement is
authorised and size-bounded before any byte is kept; plain-http loopback is an IP literal (`127.evil.example` refused);
probe previews for every governed cut; the self-approval and SERVICE-requeue checks pinned to their exact refusals. Its
findings table was not committed before the pause, so only what those commits contain is known.

## 6. Decisions taken (conservative defaults)
The brief's decisions 1–14 stand as written; in short: portfolio owns batches and outbox; no free text in the
COLLATERAL feed*; a separate `CBS` channel, two maker-checker keys*; `CBS_ENDPOINT` generic maker-checker with one
helix-common validator also run on read; no record ships, `enabled` / `deliverFromAsOf` required; no credential in
Helix*; the request is the stored envelope's bytes pinned by sha256, `ExportBatch.status` never changes; 4xx REFUSED
until a person requeues, NACKED terminal and not requeueable*, egress / disabled HOLD; the sweep never generates a
batch*; no `ApiClientScopes` or gateway edit; `NPA_STAGING` a new pack type with an unsigned seed of the SHIPPED values*;
a config outage fail-soft and labelled*; MIS, the collections cut and the GL account map unchanged*. Added by this lane:

15. The acknowledgement door authorises the caller (an ASYNC endpoint's `ackPrincipal`) and caps the body (256 KiB,
    413) BEFORE storing evidence, so a stranger cannot fill the DMS. (The brief said "store first"; storing only an
    authorised caller's bytes is the narrower reading.)
16. Plain http is allowed only to `localhost`, `::1` and IPv4 literals in 127/8, and never to a host ending in a dot.
17. An incomplete Staging Impact Preview is still answered (it is a read), but its ack is refused, as H.6's
    `PREVIEW_INCOMPLETE`. A preview that does not state its completeness is treated as incomplete.
18. Every new property is read with an `@Value` default (no `application.yml` edited): `helix.portfolio.cbs-delivery.*`
    (`sweep-interval-ms` 60000, `max-per-pass` 20, `max-answer-bytes` 262144, `max-ack-bytes` 262144),
    `helix.portfolio.staging-preview.max-exposures` 500, `helix.staging-preview.base-url` (→ `PORTFOLIO_SERVICE_URL`,
    default `http://localhost:8086`), `helix.llm.egress.cbs-allowed-hosts`.
19. No `PromptNormaliser.PREFIXES` line: delivery ids are numeric.

## 7. What was cut, and what must follow (Q7, follow-ups only; nothing stubbed)
1. **CBS delivery panel (UI).** Scope: a Loan Ops screen over `/portfolio/api/cbs/coverage`, `/deliveries`, `/{id}` and
   the requeue (GateButton, reason via `useConfirm`, `StatusChip` per status, attempts table, evidence links). Anchors:
   `screens.ts`, `screen-loaders.ts`, the Operations workbench in `workbenches.ts`, `api.ts` (new `cbs` block) and the
   nav pins. Acceptance: a browser suite shows every coverage state, a requeue refused for a non-holder and the SoD
   reason before the click; `ui_contract_sweep` green.
2. **GL account map as a governed master.** Scope: `glAccount(stage)` in `ExportService.generateFinanceGl` read from a
   maker-checker `GL_ACCOUNT_MAP` master, seeded byte-identical, fallback labelled `BUILT_IN_DEFAULT`. Acceptance: the
   PROVISION_ENTRY envelope byte-identical before and after on the seed; a changed record moves only the account field.
3. **`MisService.eclByStage` on the governed packs** instead of `mis_fallback`. Acceptance: byte-identical with no
   NPA_STAGING in force; follows a signed v2 exactly as the saved runs do.
4. **The collections cut** `exp.getDaysPastDue() >= 90` in `monitorSweep` read from `irac.substandardDpd` of the pack in
   force (CollectionsService had no owner this week). Acceptance: unchanged on the seed; a v2 at 60 opens cases at 60.
5. **PostgreSQL concurrency proof** of the outbox in `e2e_postgres_profile.py` (lane e owns that file this week): two
   instances, two concurrent passes, one row and one post per (endpoint, batch).
6. **The Theme I status-out webhook** (inherited): reuse this outbox shape on its own `CHANNEL` egress channel with
   signing-key custody decided by the owner; never on the CBS channel.
7. **`NPA_STAGING` in `frontend/src/pages/RulePacks.tsx` `TYPES`** (with AUTO_DECISION_POLICY and ASSESSMENT_METHOD);
   signing goes through the API today.

## 8. Open questions for the owner (answer-changing only)
1. Confirm a separate `CBS` channel rather than DATA.
2. How does the CBS authenticate Helix, and Helix the CBS's ack: mTLS at a relay, a network secret, or a signed payload?
   If signed, who holds the key?
3. Which feeds may a CBS subscribe to? Shipped: a closed list of three.
4. Does the CBS need any excluded collateral field (owner, location, description), masked under DPDP?
5. How is a NACKed day corrected: a restated, versioned batch key, or a person's re-export? Batches are one per day and
   immutable today.
6. Should Helix generate the CBS batches on its own schedule instead of waiting for a POST?
7. Should a PARTIAL / DISCREPANT answer open a work item, and for which role?
8. Should the saved ECL run refuse (502) when config-service is unreadable, for both packs?
9. Should the CRM write-back move onto an outbox and an egress channel? (It POSTs inside a transaction with no egress
   check today; left unchanged.)
10. How long are delivery rows and answer evidence kept? The DMS has no delete.
11. Should the PROVISIONING flat staging keys be retired after a window, and should MIS read the governed packs?
12. Is storing only an authorised caller's acknowledgement bytes (decision 15) acceptable, or must every inbound body be
    kept as evidence even when refused?

## 9. Proposed CLAUDE.md text
Add to "Conventions and footguns":

- **The core banking system is written to only through the CBS outbox, only for an approved endpoint, and only on the
  CBS channel** (Theme Q, portfolio `cbs/`, portfolio V1.280). Two keys, each maker-checker: an APPROVED, `enabled`
  `CBS_ENDPOINT` record (helix-common `CbsEndpointPolicy`, closed; run by `MasterController.gate()` and again on every
  read — a record failing it is HELD) and its exact host on the `CBS` egress channel (`HELIX_CBS_EGRESS_ALLOWED_HOSTS`, or
  an `LLM_EGRESS_ALLOWLIST` record naming CBS; a DATA approval never opens CBS). No record ships: delivery is OFF, and
  `deliverFromAsOf` keeps an enabled endpoint from being flooded with history. The `cbs-delivery-sweep` enqueues one
  `cbs_deliveries` row per (endpoint, batch key) under `KeyedLock("cbs-delivery", …)`, pins the sha256 of the stored
  `export_batches.envelope` text verbatim and posts those bytes with no transaction open, redirects never followed;
  every answer is DMS evidence checked for quarantine before it is parsed. A batch is never dropped: the coverage read
  `GET /portfolio/api/cbs/coverage` states every endpoint × feed. 4xx / 3xx REFUSED and FAILED / ANSWER_QUARANTINED are
  requeued only by a person holding `cbs-delivery-operate` with a reason; NACKED is terminal. An ASYNC acknowledgement
  arrives only through `POST /portfolio/api/cbs/acknowledgements/ingest/core-banking`, from the endpoint's own
  `ackPrincipal`, authorised and size-capped before any byte is kept. Nothing on this path writes an exposure, ECL row,
  limit, collateral, export batch or status (`e2e_cbs_writeback`).
- **NPA staging cuts are the `NPA_STAGING` pack, pinned on every ECL run** (Theme Q, helix-common `NpaStagingSchema`,
  portfolio V1.281). With no pack in force the engine reads the PROVISIONING keys exactly as before (`PROVISIONING_KEYS`);
  a valid pack in force stages on its rules (`NPA_STAGING` + code / version on the row); an outage is labelled
  `NPA_STAGING_UNREADABLE`; an invalid pack in force refuses the saved run 409 `NPA_STAGING_INVALID`. The seeded v1s are
  UNSIGNED. The model-risk sign-off of an inactive version is 409 until that signer recorded the Staging Impact Preview
  (`GET /portfolio/api/provisioning/staging/preview`; a truncated or incomplete preview is refused). While one is in
  force, a PROVISIONING draft or sign-off moving a flat staging key is refused. A new staging cut goes in the pack's
  schema, never in `EclEngine` (`e2e_npa_staging_pack`).

Add to the services table, portfolio row: "**core-banking write-back** `/api/exports/collateral` + `/api/cbs/**` (Theme Q:
the CBS delivery outbox, coverage, requeue, asynchronous acknowledgement) and the **Staging Impact Preview**
`/api/provisioning/staging/preview`".
