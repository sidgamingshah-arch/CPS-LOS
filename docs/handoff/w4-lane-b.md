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
| `CBS_ENDPOINT` schema | helix-common `export/CbsEndpointPolicy`, called last in config `MasterController.gate()` (submit, bulk, approval) and again by portfolio `CbsEndpointRegistry` on every read | Closed payload (an unknown key 400): key `[A-Z0-9_]{1,40}`; https, or plain http only to `localhost`, `::1` or an IPv4 literal in 127/8; no userinfo / query / fragment; **no host ending in a dot** (review fix); `host` = the endpoint's host in lower case; `feeds` a non-empty, duplicate-free subset of the three CBS feeds; `enabled` + `deliverFromAsOf` required; `ackMode` SYNC / ASYNC (ASYNC needs `ackPrincipal` `apiclient.<id>` + `ackTimeoutHours` 1–168, SYNC refuses both); `timeoutMs` 500–30000, `maxAttempts` 1–50, `backoffBaseSeconds` 5–3600; `purpose`, `owner`. A record failing it on read is HELD, never sent. **A CBS endpoint is one global record** (integration fix): a jurisdiction is 400 at submit, bulk and approval (`CbsEndpointPolicy.requireGlobal`, called by config `MasterDataService.submit` / `approve`), and two ACTIVE rows of one code, or one on a jurisdiction, read `RECORD_AMBIGUOUS` (none used, every delivery of the code HELD). |
| Delivery outbox (Q2) | portfolio `com.helix.portfolio.cbs` (`CbsDeliveryService`, `CbsDeliverySweep`, `CbsHttp`, `CbsEndpointRegistry`, `CbsDelivery`, `CbsDeliveryAttempt`), V1.280 | `cbs-delivery-sweep` (ScheduledSweepRunner, `portfolio.cbs-delivery-sweep`, 60 s, ≤ 20 posts a pass): strict registry read (outage = `CBS_REGISTRY_UNAVAILABLE`, nothing sent); one row per (endpoint, batch key) under `KeyedLock("cbs-delivery", …)` + unique index; the sha256 pinned over the stored `export_batches.envelope` text verbatim; claim / post with no transaction open / mark (integration fixes: the claim writes the attempt row `IN_FLIGHT` and re-reads `deliverFromAsOf`, holding an earlier batch `BEFORE_DELIVER_FROM`; the first claim after an expired lease records an unanswered post `OUTCOME_UNKNOWN` and posts the same key again, `FAILED` at `maxAttempts`; the mark re-reads its row and never overwrites a status set meanwhile — `LATE_ANSWER` (the outcome kept OUTCOME_UNKNOWN, surfaced, never applied) / already decided, `statusUnchanged: true`); headers `Idempotency-Key`, `X-Helix-Contract: helix.cbs.delivery/1`, `X-Helix-Payload-Sha256`, `X-Helix-Endpoint`; redirects never followed; bounded answer read; every answer stored as DMS evidence and checked for quarantine BEFORE it is parsed; the brief's status table exactly (ACKED / PARTIAL / DISCREPANT / NACKED / AWAITING_ACK + `ackOverdue` / PENDING with doubling backoff capped at 6 h → FAILED / REFUSED for 3xx and 4xx / HELD for egress or record refusals / ANSWER_QUARANTINED / BATCH_CHANGED). `GET /api/cbs/coverage?asOf=` (NOT_CONFIGURED, ENDPOINT_DISABLED, BEFORE_DELIVER_FROM, NOT_GENERATED, NOT_YET_ENQUEUED or the row's status), `GET /api/cbs/deliveries[?status=&endpoint=]`, `/{id}` with attempts and evidence ids, `POST /{id}/requeue {reason}` (person, `cbs-delivery-operate`, from REFUSED / FAILED / ANSWER_QUARANTINED, or AWAITING_ACK past its acknowledgement deadline (integration fix), history kept, `CBS_DELIVERY_REQUEUED` HUMAN). Audit `CBS_DELIVERY_ENQUEUED` / `_ATTEMPTED` / one per terminal status, `CBS_EGRESS_REFUSED`, all SYSTEM. |
| `cbs-delivery-operate` | helix-common `ProtectedAction` (LOAN_OPS, CREDIT_ADMIN), after `EXTERNAL_DATA_QUOTA_OVERRIDE` | Reads and requeue. |
| Asynchronous acknowledgement (Q4) | `POST /portfolio/api/cbs/acknowledgements/ingest/core-banking`, `CbsAckConnector`, helix-common `Canonical.CbsAcknowledgement` | Canonical envelope, source CORE_BANKING. The caller must be an API client that is some ASYNC endpoint's `ackPrincipal` BEFORE any byte is stored (403 otherwise, nothing kept); a body over `max-ack-bytes` (256 KiB) is 413; the raw bytes stored as evidence first (quarantined 409 `CBS_ACK_QUARANTINED`); guard key `CBS_ACK/<endpoint>/<key>` (≤ 200 chars, replay = prior result); the named endpoint's own `ackPrincipal` (403); 404 unknown delivery (or another endpoint's), 409 terminal / never posted (`CBS_ACK_NOT_AWAITING`) / key mismatch; applied to AWAITING_ACK **or to a PENDING / HELD row already posted** (integration fix: an ack may overtake the mark of its RECEIVED answer, or follow a post that timed out here); then the same status table, the ack as the delivery's next attempt row with its evidence id and sha256, `CBS_ACK_INGESTED` SYSTEM. Lock order ingest → cbs-delivery. |
| `NPA_STAGING` pack (Q3) | helix-common `provisioning/NpaStagingSchema` (`helix.npa-staging/1`), config `ConfigService` draft (400) / sign-off (409) blocks, `RulePackSeeder` (`rbi_npa_staging_v1` IN-RBI, AE-CBUAE, BH-CBB lines, UNSIGNED), portfolio `StagingRules`, `PortfolioUpstreamClient.stagingPack`, `EclEngine`, `PortfolioService`, `PortfolioDashboardService` | Every key required, closed, integers only, the brief's orderings, master-scale grades (stage lists disjoint), strict `IracClass` / `EclStage`. Engine lanes: 404 → the PROVISIONING keys verbatim (`PROVISIONING_KEYS`); a valid pack → its rules (`NPA_STAGING` + code / version); outage → keys, WARN, `NPA_STAGING_UNREADABLE`; a pack in force that fails the schema → saved run 409 `NPA_STAGING_INVALID`, transient reads on the keys. `computeEcl`, `summary()`, `exposures()`, `eclPreview` / dashboard all pass the staging rules. Legacy path byte-identical; the row gains only the pins. |
| ECL run pin | `ecl_results.staging_basis / staging_pack_code / staging_pack_version` (V1.281, nullable), `GET /portfolio/api/portfolio/exposures/{ref}/ecl/history` | A row before V1.281 reads "not recorded". |
| Staging Impact Preview (Q5) | portfolio `StagingPreviewService`, `GET /api/provisioning/staging/preview?packCode=&version=`; config `StagingPreviewClient` (`config.staging-preview`), `RulePackSignoffService.previewAck`, `ConfigService.previewAckRefusals` | Read-only, no model call: every booked exposure of the pack's jurisdiction under the rules in force and under the candidate; moved stage / IRAC / SMA / band; ECL / IRAC / reported deltas per currency; capped at 500 with `truncated`; **`incomplete` + `upstreamOutages` when a restructure read failed** (review fix). The model-risk sign-off of an inactive NPA_STAGING is 409 until that signer recorded the ack; config re-reads the preview server-side outside any transaction and stores its sha256; a truncated preview is 409 `PREVIEW_TRUNCATED`, an incomplete one 409 `PREVIEW_INCOMPLETE`. |
| PROVISIONING overlap guard (Q5) | config `ConfigService` | While an NPA_STAGING is in force for the jurisdiction, a PROVISIONING draft (400) or sign-off (409) that moves a flat staging key from the active value is refused `STAGING_OVERLAP`, naming NPA_STAGING. |
| `CBS_DELIVERY_FAILED` notice (Q6) | config `CbsWritebackSeeder` `@Order(31)` (absent-only: the email template + `NOTIFICATION_ROUTE` to LOAN_OPS, no applicant leg); portfolio `LifecycleNoticeService.record` on FAILED, REFUSED, NACKED, PARTIAL, DISCREPANT, ANSWER_QUARANTINED | Dedupe `cbs:<deliveryId>:<status>:<attempts>`. |
| Airgap / posture | `scripts/airgap_check.py` (`EGRESS_CBS`, `LIVE_CBS_ENDPOINT` on enabled records), `scripts/e2e_airgap_check.py` (set's first line + a planted failure), `docs/DEPLOYMENT-AIR-GAPPED.md` §1 row | Superset assertions only. |
| Docs | `docs/INTEGRATIONS.md` `### 2f.` + canonical row; `docs/DEPLOYMENT-HA-DR.md` §4 invariant row, §4 human-gate row (requeue), §7 sweep row; `docs/HTTP-CLIENT-INVENTORY.md` regenerated (`portfolio.cbs-delivery`, `config.staging-preview`) | |
| Suites | `scripts/e2e_cbs_writeback.py`, `scripts/e2e_npa_staging_pack.py`, `scripts/cbs_stub.py` (standard library, OS-assigned port; ACK, NACK, PARTIAL, DISCREPANT, RECEIVED, echo mismatch, 500×n, 400, 302, slow, EICAR, oversized; integration fixes add GARBLED (an HTML 200), BADSTATUS, NOCOUNTS and SLOWRECV), registered after `e2e_account_conduct` | Both on private stacks. |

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
| `80ae2142`, `dc27a595` | the handoff |
| `d01fc39a` | Integration review fixes: CBS outbox ack race, attempt rows, cut-off and global records |
| `7f8c673a` | Integration review fixes: the CBS write-back suite proves the ack race, cut-off and outage paths |
| `2f60b284` | Integration review fixes: the NPA staging suite exercises the restructure floor, the notch rule and the transient reads |
| `a09c9139` | Integration review fixes: §2f, HA-DR §4 and this hand-off ("Integration review fixes" below) |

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
20. (Integration fix.) An acknowledgement that arrives while its delivery is PENDING / HELD after a post is applied at
    once, under the row's lock; the mark that follows only completes its own attempt row. There is no "close" act for an
    overdue AWAITING_ACK row: closing it would state an outcome nobody evidenced. It stays visible (`ackOverdue` on the
    delivery and its coverage line) until the CBS acknowledges it or a person requeues it (the same key and bytes; the
    CBS de-duplicates on `Idempotency-Key`).
21. (Integration fix.) The acknowledgement's bytes stay under DMS subject `CbsAcknowledgement/<client>`: they are stored
    before anything of them is read, so before the delivery they name is known. The delivery's own read reaches them
    through the acknowledgement's attempt row (evidence id, sha256) and `CBS_ACK_INGESTED` on `CbsDelivery/<id>`.
22. (Integration fix.) A `CBS_ENDPOINT` names no jurisdiction; a second line of one code is never resolved by picking
    one, it holds the code (`RECORD_AMBIGUOUS`) until the extra line is gone. The master engine has no retire act (an
    approval supersedes only the prior ACTIVE row of its own scope, and a jurisdiction line can no longer be submitted
    or approved), so the remedy is a database change under the bank's change control (a DBA sets the extra row
    INACTIVE; the held rows resume by themselves) or a new code (its batches enqueue afresh from its own
    `deliverFromAsOf` with the same keys; the old code's rows stay HELD and visible).
23. (Integration fix, round 2.) An answer that comes after its attempt was recorded `OUTCOME_UNKNOWN` is surfaced, never
    applied: the row keeps `OUTCOME_UNKNOWN` (the `maxAttempts` guard reads it), the answer goes on the row
    (`LATE_ANSWER <verdict>` reason, HTTP status, sha256, evidence), the delivery view lists it under `lateAnswers` and a
    decisive one (ACKED / PARTIAL / DISCREPANT / NACKED / AWAITING_ACK / REFUSED) is audited `CBS_DELIVERY_LATE_ANSWER`.
    A delivery FAILED by its last attempt — timed out, or unknown — is recovered by a person's requeue (the same key and
    bytes; the CBS de-duplicates), also when the CBS acknowledges it afterwards (409 `CBS_ACK_ALREADY_TERMINAL`, the
    acknowledgement kept as evidence). Applying a late ACK by itself would change a status nobody re-evidenced.
24. (Integration fix, round 2.) An `IN_FLIGHT` row of a delivery an acknowledgement decided meanwhile is closed
    `OUTCOME_UNKNOWN` by a pass once the LONGEST possible lease (the schema's 30 s timeout ceiling + 60 s) has passed
    since its claim — the delivery's own lease was cleared when it was decided, and the ceiling is safe whatever the
    record says now. The delivery is not touched.
25. (Integration fix, round 2.) A mark that fails after the answer was stored links the stored answer (evidence id,
    sha256, HTTP status) to the still-IN_FLIGHT row in a second short transaction before the error is reported, so the
    `OUTCOME_UNKNOWN` the next claim records names that document; best effort (a failure is logged).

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
8. **The restructure floor in the transient reads** (found while fixing the review, behaviour from before Theme Q and
   unchanged): `PortfolioService.summary()`, `exposures()` and `PortfolioDashboardService` call the engine with no
   restructure context, so a restructured IN-RBI exposure is listed, summed and bucketed unfloored while its saved run
   is floored. Scope: read the collections context (fail-soft, labelled) in those three reads. Acceptance: on the seed
   only a restructured exposure's transient figures change, and they equal its saved run (`e2e_npa_staging_pack` §5
   then compares that exposure with its saved run instead of its own earlier transient read).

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
Exact text, complete as of the round-2 integration review fixes. Add to "Conventions and footguns", after the account-conduct
(D2) entry:

- **The core banking system is written to only through the CBS outbox, only for an approved endpoint, and only on the
  CBS channel** (Theme Q, portfolio `cbs/`, portfolio V1.280, `docs/INTEGRATIONS.md` §2f).
  - **Two keys**, each maker-checker: an APPROVED, `enabled` `CBS_ENDPOINT` record (helix-common `CbsEndpointPolicy`,
    closed; run by `MasterController.gate()` at submit, bulk and approval and again on every read — a record failing it
    is HELD) and its exact host on the `CBS` egress channel (`HELIX_CBS_EGRESS_ALLOWED_HOSTS`, or an
    `LLM_EGRESS_ALLOWLIST` record naming CBS; a DATA approval never opens CBS). A CBS endpoint is ONE global record: a
    jurisdiction is 400 (`CbsEndpointPolicy.requireGlobal`), and two ACTIVE lines of one code, or one on a jurisdiction,
    read `RECORD_AMBIGUOUS` and hold every delivery of the code. No record ships: delivery is OFF.
  - **The cut-off.** `deliverFromAsOf` keeps an enabled endpoint from being flooded with history; it is re-read at every
    claim, so moving it later HOLDS a batch already queued (`BEFORE_DELIVER_FROM`) and moving it back releases it.
  - **The outbox.** The `cbs-delivery-sweep` reads the records strictly (an outage is `CBS_REGISTRY_UNAVAILABLE`,
    nothing sent, no row changed), enqueues one `cbs_deliveries` row per (endpoint, batch key) under
    `KeyedLock("cbs-delivery", …)`, pins the sha256 of the stored `export_batches.envelope` text verbatim and posts
    those bytes with no transaction open, redirects never followed. The claim writes the attempt row `IN_FLIGHT` and
    leases the row; a post whose answer was never recorded is `OUTCOME_UNKNOWN` at the first claim after the lease,
    then posted again with the same `Idempotency-Key` (`FAILED` at `maxAttempts`, never posted beyond it). The mark
    re-reads the row and never overwrites a status set meanwhile ("already decided", `statusUnchanged`) nor an
    `OUTCOME_UNKNOWN` outcome: a late answer is kept on the row (`LATE_ANSWER <verdict>`), listed under `lateAnswers`
    and, when decisive, audited `CBS_DELIVERY_LATE_ANSWER` — surfaced, never applied. An `IN_FLIGHT` row of a delivery
    an acknowledgement decided is closed `OUTCOME_UNKNOWN` by a pass after the longest lease, the delivery untouched.
    Every answer is DMS evidence checked for quarantine before it is parsed.
  - **Never a silent drop.** `GET /portfolio/api/cbs/coverage` states every endpoint × feed. REFUSED (3xx / 4xx),
    FAILED, ANSWER_QUARANTINED and an AWAITING_ACK past its deadline (`ackOverdue`) are requeued only by a named person
    holding `cbs-delivery-operate`, with a reason; NACKED is terminal. There is no close act. A delivery FAILED by its
    last attempt that the CBS did take (a late answer, or an acknowledgement refused 409 `CBS_ACK_ALREADY_TERMINAL`)
    is recovered by that requeue: the same key and bytes, de-duplicated by the CBS.
  - **The acknowledgement.** An ASYNC acknowledgement arrives only through
    `POST /portfolio/api/cbs/acknowledgements/ingest/core-banking`, from the named endpoint's own `ackPrincipal`,
    authorised and size-capped before any byte is kept. It applies to an AWAITING_ACK row or to a PENDING / HELD row
    already posted (it may overtake the mark of its RECEIVED answer), and is the delivery's next attempt row with its
    evidence.
  - Nothing on this path writes an exposure, ECL row, limit, collateral, export batch or status (`e2e_cbs_writeback`).
    The outbox's two-instance PostgreSQL proof is a follow-up in `e2e_postgres_profile`.
- **NPA staging cuts are the `NPA_STAGING` pack, pinned on every ECL run** (Theme Q, helix-common `NpaStagingSchema`,
  portfolio V1.281). With no pack in force the engine reads the PROVISIONING keys exactly as before
  (`PROVISIONING_KEYS`). A valid pack in force stages on its rules, in the saved run (`NPA_STAGING` + code / version on
  the row) and in the transient reads (the exposures list, the summary, the dashboard; these pass no restructure
  context, so a restructured exposure reads unfloored there). An outage is labelled
  `NPA_STAGING_UNREADABLE`; an invalid pack in force refuses the saved run 409 `NPA_STAGING_INVALID`. The seeded v1s are
  UNSIGNED. The model-risk sign-off of an inactive version is 409 until that signer recorded the Staging Impact Preview
  (`GET /portfolio/api/provisioning/staging/preview`; a truncated or incomplete preview is refused). While one is in
  force, a PROVISIONING draft or sign-off moving a flat staging key is refused `STAGING_OVERLAP`. A new staging cut goes
  in the pack's schema, never in `EclEngine`, with a probe preview in `e2e_npa_staging_pack` that moves it away from the
  old literal.

Add to the services table, portfolio row, after "the memo's `cps.account_conduct` section)": ", **core-banking
write-back** `/api/exports/collateral` + `/api/cbs/**` (Theme Q: the CBS delivery outbox, coverage, requeue, the
asynchronous acknowledgement) and the **Staging Impact Preview** `/api/provisioning/staging/preview`".


## Integration review fixes
Nineteen findings from the week-4 integration review of lane b (`fix-args-b`, all CONFIRMED), fixed on `w4fx-b`. No
migration was needed (no column added: the attempt row's outcome is a free-text column, IN_FLIGHT / OUTCOME_UNKNOWN /
LATE are new values in it). Commits: `d01fc39a` (backend), `7f8c673a` (the CBS suite and stub), `2f60b284` (the NPA suite),
`a09c9139` (docs and this section).

| Finding | Fix | Proved by |
|---|---|---|
| b-correctness-1 (medium): an ASYNC ack arriving while the row is still PENDING (it overtook the mark of the RECEIVED answer, or followed a post that timed out here) was refused `CBS_ACK_NOT_AWAITING` and lost | `ingestAck` accepts AWAITING_ACK, or PENDING / HELD with at least one attempt row, under the row's lock; `mark` re-reads its attempt row and, when the status is no longer PENDING, only completes its own row ("already decided", `statusUnchanged: true`, no terminal audit). An overdue AWAITING_ACK is recovered by a named person's requeue (X-Actor 400, SERVICE 403, `cbs-delivery-operate`, audited HUMAN with the status and deadline it came from); decision 20 says why there is no close act | `e2e_cbs_writeback` 12o / 12p (the stub's `SLOWRECV:4000` holds the RECEIVED answer; the ACK lands first; the mark leaves ACKED), 12q (a timed-out post, then the ACK: ACKED, nothing posted again), 12r (overdue requeue: 409 inside the deadline, `ackOverdue` true on the delivery and its coverage line, 400 / 403, requeued and re-posted with the same key and bytes) |
| b-correctness-2: a post the CBS received left no attempt row when the instance died before its mark | the claim inserts the attempt row `IN_FLIGHT` in its own transaction; the mark updates that row; the first claim after the lease records an `IN_FLIGHT` row `OUTCOME_UNKNOWN` (audited `CBS_DELIVERY_ATTEMPTED`, SYSTEM) and posts the same key again; `FAILED` when `maxAttempts` is reached with the last one unknown; a mark arriving after the lease only writes its own row (`LATE`) | 12o (IN_FLIGHT written before any byte left), 15c–15e (portfolio killed during an 8 s post: PENDING under its lease with attempt 1 IN_FLIGHT, nothing posted inside the lease, then attempt 1 OUTCOME_UNKNOWN + attempt 2 ACKED with the same sha and key, audited) |
| b-correctness-3: an applied ack wrote no attempt row | the ack is the delivery's next attempt row (no HTTP status, the verdict as outcome, sha256 of the bytes, evidence id, reason naming the ack key and the prior status); `CBS_ACK_INGESTED` adds `priorStatus` / `attemptNo`. The bytes stay under `CbsAcknowledgement/<client>` (decision 21) | 12i (attempts [1, 2], the second ACKED with no HTTP status, its sha equal to the bytes sent and to the DMS document's, its evidence id in `evidenceDocumentIds`), 12l (the NACK row with its evidence) |
| b-security-1 (medium): `deliverFromAsOf` was applied only at enqueue, so moving it later still sent a batch already queued | `claim()` re-reads the cut-off and HOLDs an earlier batch `BEFORE_DELIVER_FROM` (audited `CBS_EGRESS_REFUSED` on the change); it resumes by itself when the date moves back; coverage reads such a row BEFORE_DELIVER_FROM naming it | 14a (v2 moves the cut-off to tomorrow over a queued row: HELD, 1 post, audited, coverage BEFORE_DELIVER_FROM with the delivery id), 14d (moved back: posted again, same key and bytes, ACKED) |
| b-security-2: a jurisdiction-scoped CBS_ENDPOINT line could sit beside the global one | `CbsEndpointPolicy.requireGlobal` (helix-common), called by config `MasterDataService.submit` (bulk goes through it) and `approve`: 400; `CbsEndpointRegistry.readStrict` reads two ACTIVE rows of one code, or one on a jurisdiction, as `RECORD_AMBIGUOUS` (none used, the code's rows HELD, coverage ENDPOINT_INVALID with the same reason) | 3f (400 at submit, in bulk, and at approval of a stored row given a jurisdiction, which stays PENDING), 14b (two ACTIVE rows planted in config's database: HELD naming both lines, one coverage line), 14b2 (one row on IN-RBI: HELD) |
| b-conformance-1 (medium): `docs/HTTP-CLIENT-INVENTORY.md` out of date on the merged branch | NOT regenerated here, by instruction: the integrator regenerates it after the last lane merge (`python3 scripts/gen_http_client_inventory.py`, then `--check`). It still reports out of date on `w4fx-b` | DOCUMENTED |
| b-conformance-2: the HA-DR §4 cell claimed a PostgreSQL concurrency proof the suite does not run | the cell now reads "`e2e_cbs_writeback` §9 on SQLite (two concurrent run-now passes on one instance: one row, one post) … the two-instance PostgreSQL proof is a follow-up in `e2e_postgres_profile` (owner lane e)", with the new 12o–12q / 15c–15e proofs named; follow-up 5 stays the cross-lane item | `docs/DEPLOYMENT-HA-DR.md` §4 |
| b-conformance-3: §2f stated the ack checks in the wrong order | §2f lists the checks in the order `ingestAck` runs them (API client 403 → 400 / 413 → registry 502 → some ASYNC endpoint's `ackPrincipal` 403, nothing kept → evidence, 409 quarantined → envelope / payload 400 → guard key > 200 400 → the named endpoint's `ackPrincipal` 403, evidence kept → replay / 404 / 409s), plus the PENDING / HELD acceptance, the ack's attempt row, IN_FLIGHT / OUTCOME_UNKNOWN / LATE, BEFORE_DELIVER_FROM at claim, RECORD_AMBIGUOUS and the overdue requeue | `docs/INTEGRATIONS.md` §2f |
| b-conformance-4: approval-time CBS_ENDPOINT validation was not asserted | a valid PENDING record's stored payload is broken in config's database (host ≠ the endpoint's host), then approved by another person: 400 naming the rule, still PENDING_APPROVAL | 3e |
| b-testhonesty-1: §9 could not fail with the outbox's own guards removed | 9a reads both run-now outcomes and asserts RAN + SKIPPED_LOCK_HELD, or two RAN with the second enqueuing nothing and posting 0, labelled as the sweep lock's serialisation; the header and the `run_regression` description say so; the two-instance proof stays follow-up 5 | 9a |
| b-testhonesty-2 (medium): the restructure lane and several governed cuts were never told apart from the code literals | `e2e_npa_staging_pack` books an IN-RBI exposure with a RESTRUCTURED collections case dated now and one downgraded 3 notches after booking to a non-SICR grade (both at 0 DPD, both in the v1 byte-identity check, asserted SUB_STANDARD / STAGE_2 with `restructureFloorApplied` and STAGE_2 by `sicrNotchDowngrade` 3); 5d adds probes for stage2Grades, lossGrades, sma0MaxDpd, d2MaxDpd, notchDowngradeStage2, classificationFloor, stageFloor, holdMonths and daysPerMonth (the restructure dated 365 days back in decision's database for that probe, then restored and re-probed: nothing moves) | §3 / §4 non-vacuity, v1 byte-identity, 5d (16 probes) |
| b-testhonesty-3 (medium): the transient reads were never read after v2 moved a stage | after v2's model-risk signature the suite reads the exposures list, the summary and the dashboard (topN 100) again: the 20-DPD exposure listed STAGE_2 and every listed stage equal to its saved v2 run; byStage moved by exactly STAGE_1 −1 / STAGE_2 +1; every dashboard line's stage, IRAC class and reported provision equal to its saved v2 run; the DPD buckets moved by exactly SMA_2 −1 / SUB_STANDARD +1; the summary's provision per currency equal to the sum of the saved v2 runs and moved by exactly what they moved. The restructured exposure is compared with its own earlier transient read: those reads pass no restructure context (behaviour from before Theme Q, follow-up 8) | §5 (five checks) |
| b-testhonesty-4 (medium): 12c's "another client is 403" was stopped by the pre-store gate, not the per-endpoint one | each 12c refusal is pinned to its message; 12c2 adds a second ASYNC endpoint with its own client: naming the first endpoint is 403 "of an ASYNC CBS endpoint 'CBS_ASYNC'", naming its own code with the first endpoint's delivery is 404; both rows unchanged | 12c, 12c2 |
| b-testhonesty-5 (medium): 10 of the 15 quoted collateral fields were compared only as null == null | §1 sets each through origination's own write paths (perfect, registry asset id, a ruled prior charge with its ranking, instrument + quantity, insurance policy + expiry); the currency is planted in origination's database (no API sets a deal collateral's currency — only obligor holdings carry one); 2d requires every quoted field non-null on some line and equal to origination's read, and the set values to travel as written; 2f checks the USD beside the null ones | 2d, 2f |
| b-testhonesty-6: never a silent drop was asserted only on a healthy stack | §15 stops config-service during a pass (RAN, `registryRead` false, `CBS_REGISTRY_UNAVAILABLE` SYSTEM on `CbsDelivery/registry`, no post, no row changed, coverage 502; delivered once config is back) and kills portfolio during a slow post (15c–15e); 7r points an endpoint at a released port (CONNECTION_FAILED with the 5 s backoff), then a stub listens there: ACKED | 15a–15e, 7r |
| b-testhonesty-7: a HELD row resuming, and a DATA approval not opening CBS, were never exercised | 5e approves an `LLM_EGRESS_ALLOWLIST` record for the outside host on DATA only: still HELD, nothing received; 5f approves it on CBS; 5g: the rows resume by themselves, ACKED, one post each | 5e–5g |
| b-testhonesty-8: the stub never answered malformed bytes | stub modes GARBLED (an HTML 200), BADSTATUS (`status: MAYBE`), NOCOUNTS (an ACK without counts): PENDING `UNREADABLE_ANSWER` with the evidence's sha equal, FAILED after maxAttempts with every answer kept; NOCOUNTS DISCREPANT | 7p, 7q |
| b-testhonesty-9: the backoff checks did not pin the schedule | the delay is read as `nextAttemptAt` − the attempt's `finishedAt`: exactly 5.0 s after the first failure, 10.0 s after the second | 7f, 7m |
| b-testhonesty-10: `ackOverdue: true` was never asserted | the row's deadline is planted in the past: `ackOverdue` true on the delivery read and on its coverage line | 12r |

**Verification on the final build** (`clean package`, JDK 21 on the command line only):
- `mvn -DskipTests clean package` (JDK 21 given on the command line only): exit 0; the config jar's embedded
  helix-common carries `CbsEndpointPolicy.requireGlobal` (checked with `javap` per the CLAUDE.md recipe).
- On a fresh `run-all.sh` stack (SQLite): `e2e_cbs_writeback` **159 passed, 0 failed**; `e2e_npa_staging_pack`
  **172 passed, 0 failed**; `e2e_reporting_exports` **88 passed, 0 failed**; `e2e_airgap_check` **73 passed, 0 failed**.
- `check_migration_parity.py` OK (no migration added); `check_http_client_timeouts.py` OK; `py_compile` of `cbs_stub.py`,
  both suites and `run_regression.py` OK. `gen_http_client_inventory.py --check` still reports out of date
  (b-conformance-1, left to the integrator).

**Mutation proofs** (each guarded line reverted on a build, the suite run, the line restored and rebuilt):
- **Build A**: fifteen guarded lines reverted together in portfolio, then both suites run:
  `e2e_npa_staging_pack` 159 passed, 13 failed; `e2e_cbs_writeback` 142 passed, 17 failed. Each mutant was caught by
  its own check:

  | Mutant (finding) | Line reverted | Failed |
  |---|---|---|
  | M-c1 (correctness-1) | an acknowledgement accepted only from AWAITING_ACK | 12o (409 `CBS_ACK_NOT_AWAITING`), 12p ×2, 12q ×2 |
  | M-s1 (security-1) | the `BEFORE_DELIVER_FROM` hold at claim | 14a (the queued row was posted), 14d |
  | M-t4 (testhonesty-4) | the NAMED endpoint's `ackPrincipal` check | 12c2 ×2 (the other endpoint's client ACKed the row), then 12f / 12h / 12i ×2 / 12j on the row it decided |
  | M-t5 (testhonesty-5) | `registryAssetId` and `instrumentRef` swapped in the COLLATERAL feed | 2d ×3 |
  | M-n1 (testhonesty-2) | `notchDowngradeStage2` read from the PROVISIONING key | probe notchDowngradeStage2 |
  | M-n2 | `holdMonths` read from the PROVISIONING key | probe holdMonths |
  | M-n3 | `daysPerMonth` the literal 30 | probe daysPerMonth |
  | M-n5 | `stageFloor` the literal STAGE_2 | probe stageFloor |
  | M-n6 | `d2MaxDpd` the literal 1460 | probe d2MaxDpd |
  | M-n7 | `stage2Grades` replaced by `SICR_GRADES` | probe stage2Grades |
  | M-n8 | `lossGrades` the literal D | probe lossGrades |
  | M-n9 | `sma0MaxDpd` the literal 30 | probe sma0MaxDpd |
  | M-v1 (testhonesty-3) | the exposures list stages on the PROVISIONING keys | exposures list under v2 |
  | M-v2 | the summary stages on the PROVISIONING keys | summary byStage, summary provision per currency |
  | M-v3 | the dashboard stages on the PROVISIONING keys | dashboard lines, dashboard DPD buckets |

- **Build B**: `classificationFloor` alone replaced by STANDARD (M-n4, kept apart so the other restructure probes could
  not mask it): `e2e_npa_staging_pack` 166 passed, 6 failed — the IN-RBI v1 preview moves nothing, the restructured
  exposure's v1 byte-identity, "under v1 the restructured exposure is still floored", and the classificationFloor,
  holdMonths and daysPerMonth probes.
- Restored afterwards: `git status` showed only the three doc files, then the clean build and the final runs above.

### Round 2
Four findings from the round-2 integration review of lane b (`fix-args-b2`, all CONFIRMED), fixed on `w4fx-b2`. No
migration was needed (`LATE_ANSWER` is a reason prefix and the closer writes the existing outcome column). Commits:
`a350c592` (backend), `97bb6336` (the CBS suite and its `run_regression` description), and the docs commit that
carries this section. Decisions 22 (remedy stated), 23, 24 and 25 and the §9 proposed text are updated to match.

| Finding | Fix | Proved by |
|---|---|---|
| b-r2-1 (medium): the LATE branch of `mark()` overwrote the `OUTCOME_UNKNOWN` a later claim had recorded, so at `maxAttempts` a HELD row was posted once beyond it on resume, and a FAILED row's history read the CBS's ACK while the delivery stayed FAILED | the late branch keeps the row's outcome (`OUTCOME_UNKNOWN`, which `lastOutcomeUnknown()` and the `maxAttempts` guard read) and puts the answer on the row: reason `LATE_ANSWER <verdict>: …` (naming the status left unchanged and the remedy), HTTP status, sha256, evidence; `CBS_DELIVERY_ATTEMPTED` carries `lateAnswer`; the delivery view lists it under `lateAnswers` (`decisive` for ACKED / PARTIAL / DISCREPANT / NACKED / AWAITING_ACK / REFUSED); a decisive one is audited `CBS_DELIVERY_LATE_ANSWER` (SYSTEM, `statusUnchanged`). Conservative default (decision 23): surfaced, never applied; a FAILED delivery the CBS did take is recovered by a person's requeue (same key and bytes); a HELD one at its last attempt is FAILED on resume, its reason naming the late answer | `e2e_cbs_writeback` §16 boots a SECOND portfolio JVM on the same SQLite file (one JVM serialises its passes under the sweep lock, so only a second instance can claim while a post waits). 16a: `maxAttempts` 1, stub `SLOW:12000`; instance 1 posts, the lease is planted expired, instance 2's claim records attempt 1 `OUTCOME_UNKNOWN` and FAILS the row with 1 post; the late ACK leaves outcome `OUTCOME_UNKNOWN`, reason `LATE_ANSWER ACKED:`, HTTP 200, its sha256 and evidence on the row (the document's sha and name checked), the delivery FAILED with the reason it had; `lateAnswers` names it; one `CBS_DELIVERY_LATE_ANSWER`; a person's requeue posts the same key and bytes, ACKED. 16b: the record disabled before instance 2's claim, so the row is HELD at its last attempt; the late ACK is kept, the row still HELD; re-enabled, the next pass FAILS it naming the late answer, one post in all |
| b-r2-2 (low): an ASYNC ack can decide a delivery while its post is IN_FLIGHT; if the mark never came, the row stayed IN_FLIGHT for good (claims read only PENDING / HELD rows) | each pass (after a successful registry read) closes an IN_FLIGHT row of a delivery that is no longer PENDING / HELD, under the delivery's `cbs-delivery` lock, once the LONGEST possible lease (the schema's 30 s timeout ceiling + 60 s, decision 24) has passed since its claim: `OUTCOME_UNKNOWN`, the reason naming the status it left, audited `CBS_DELIVERY_ATTEMPTED` (SYSTEM, `statusUnchanged`); the delivery is not touched; the pass result lists `inFlightClosed`; `hasWork()` also counts an IN_FLIGHT row | 16c: an ASYNC endpoint, stub `SLOWRECV:15000`; instance 2 posts, the ACK (through instance 1) decides ACKED, instance 2 is killed: ACKED, attempt 1 IN_FLIGHT, the ACK attempt 2; a pass inside the longest lease leaves it (no `inFlightClosed`); the claim time planted a day back, a pass records it `OUTCOME_UNKNOWN` naming "decided meanwhile (ACKED)", `inFlightClosed` = [the delivery], every other delivery field equal; one audit event (SYSTEM, status ACKED, `statusUnchanged`); a further pass changes nothing |
| b-r2-3 (nit): 12q's "nothing is posted again" ran inside the 5 s backoff, so it could not fail | the row is planted due (`next_attempt_at = created_at`, as 15a does) before the pass that follows the ACK; the check now reads "…(one post), though the row is due" | 12q (mutant M4 below) |
| b-r2-4 (low): (1) a FAILED / OUTCOME_UNKNOWN-at-`maxAttempts` delivery the CBS did process has its ACK refused `CBS_ACK_ALREADY_TERMINAL`, remedy undocumented; (2) decision 22's "until people remove the extra line" needs database surgery; (3) a mark that throws after the answer was stored left the stored answer unlinked from its row | (1) `INTEGRATIONS.md` §2f "A batch the CBS took after Helix gave up on it": the 409, the evidence kept, the late answer kept but not applied, the remedy a person's requeue (same key and bytes, de-duplicated by the CBS); the same in §9's "Never a silent drop". (2) §2f and decision 22: the master engine has no retire act, so a DBA sets the extra row INACTIVE under change control (the held rows resume by themselves) or the endpoint moves to a new code (enqueued afresh from its own `deliverFromAsOf`, same keys; the old code's rows stay HELD and visible). (3) linked in code (decision 25): when the mark's transaction throws after the answer was stored, a second short transaction writes the evidence id, sha256 and HTTP status on the still-IN_FLIGHT row (best effort, logged) before the error is reported; the `OUTCOME_UNKNOWN` the next claim records names the document in its reason and audit detail (`evidenceDocumentId`) | (1) (2) docs; (3) 16d: a SQLite trigger planted in portfolio's database aborts the mark's update for one endpoint; the row stays PENDING with attempt 1 IN_FLIGHT naming the stored answer (evidence id, HTTP 200, the document's sha256 and name), 1 post; trigger dropped, lease planted expired: attempt 1 `OUTCOME_UNKNOWN` naming "stored as evidence (document n)" (row and audit), then attempt 2 ACKED with the same key, 2 posts |

`docs/DEPLOYMENT-HA-DR.md` §4 (the CBS row: the closer, "nor an `OUTCOME_UNKNOWN` outcome", the §16 proof) and §7 (the
sweep also runs while an IN_FLIGHT post exists) are updated. The outbox's two-instance proof on PostgreSQL stays
follow-up 5 (§16 runs two JVMs on one SQLite file, where `KeyedLock` is a no-op and the single writer serialises the
transactions; it proves the outcome logic across instances, not PostgreSQL's locks).

**Verification on the final build** (`clean package`, JDK 21 on the command line only):
- `mvn -DskipTests clean package`: exit 0 (12 jars); the deployed portfolio class carries the closer, the stored-answer
  link and `lateAnswerOf` (checked with `javap`).
- `e2e_cbs_writeback` on its private stack (SQLite): **173 passed, 0 failed** (159 before this round + 14: §16's 14
  checks; 12q's third check renamed, not added) — twice: before the mutant builds (169 s) and after the final clean
  build (151 s). The suite's private stack and the second portfolio instance stop with it.
- `check_migration_parity.py` OK (no migration added); `check_http_client_timeouts.py` OK; `py_compile` of
  `e2e_cbs_writeback.py`, `cbs_stub.py` and `run_regression.py` OK. `gen_http_client_inventory.py --check` still
  reports out of date (b-conformance-1, left to the integrator; no HTTP client was added here).

**Mutation proofs** (each guarded line reverted on a portfolio build, the suite run on a private stack, the source
restored before the run and the clean build redone afterwards):
- **Build A** — M1 alone (b-r2-1, the medium finding): `rowOutcome = a.getOutcome();` deleted from the late branch of
  `mark()`, so the late answer's verdict overwrites the row's `OUTCOME_UNKNOWN` again. `e2e_cbs_writeback`
  **168 passed, 5 failed**: 16a ×3 (the row read `ACKED`; no `lateAnswers`; after the requeue attempt 1 still read
  `ACKED`) and 16b ×2 (the row read `ACKED`, and released, the delivery was **posted a second time beyond
  `maxAttempts` 1** and read ACKED: posts 2, attempts [ACKED, ACKED] — the defect as reported).
- **Build B** — three mutants with disjoint checks: M2 (b-r2-2) the closer's call replaced by an empty list; M3
  (b-r2-4 (3)) the `linkStoredAnswer` call removed; M4 (b-r2-3) `ingestAck` accepting a PENDING row only while it has an
  IN_FLIGHT post (so the ACK after a timed-out post is refused). `e2e_cbs_writeback` **167 passed, 6 failed**: 12q ×2
  (M4: 409 `CBS_ACK_NOT_AWAITING`, and with the row planted due it was **posted again** — 2 posts, the check that could
  not fail before), 16c ×2 (M2: attempt 1 still IN_FLIGHT after the longest lease, no audit), 16d ×2 (M3: the IN_FLIGHT
  row and then its `OUTCOME_UNKNOWN` named no evidence document).
- The sources were restored right after each mutant build (`git status` clean for `portfolio-service`), then the clean
  build and the final run above.
