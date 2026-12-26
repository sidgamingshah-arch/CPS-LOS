# Deployment on PostgreSQL — high availability and disaster recovery (G1)

Roadmap item G1 (`docs/PRODUCT-ROADMAP.md`, Theme G). SQLite stays the default store for development, tests and the
demo; this document is the PostgreSQL profile a bank runs in production, and how it meets **99.9 % availability,
RPO ≤ 15 min and RTO ≤ 4 h**. Everything here is proved by `scripts/e2e_postgres_profile.py` against a private
PostgreSQL 16 cluster (section numbers in brackets).

## 1. Targets and how the design meets them

| Target | Meaning | How |
|---|---|---|
| 99.9 % availability | ≤ 8 h 46 min unplanned downtime a year | a streaming hot standby promoted in minutes (§6); every service reconnects through a multi-host URL with no restart; two or more instances of every service except the ones listed in §8 |
| RPO ≤ 15 min | at most 15 minutes of committed work lost in a disaster | streaming replication (seconds behind, 0 with a synchronous standby) for the loss of a node; WAL archived at least every 60 s (`archive_timeout`) for the loss of the cluster; base backups daily |
| RTO ≤ 4 h | service restored within 4 hours | node loss: promote the standby (measured in seconds in the drill [9]); cluster loss: restore the last base backup and replay the archive to a point in time [9] — bounded by the restore of one base backup |

## 2. The profile

`HELIX_DB=postgres` (helix-common `DatabaseProfileEnvironmentPostProcessor`) activates the Spring profile `postgres` in
every data service. Unset or `sqlite` changes nothing; **any other value refuses to start** [8] — a node must never
fall back to a local SQLite file while it believes it writes to the cluster.

| Variable | Default | Meaning |
|---|---|---|
| `HELIX_DB` | (unset = SQLite) | `postgres` selects this profile |
| `HELIX_DB_URL` | `jdbc:postgresql://localhost:5432/helix?targetServerType=primary` | multi-host for failover: `jdbc:postgresql://pg-a:5432,pg-b:5432/helix?targetServerType=primary` |
| `HELIX_DB_USER` / `HELIX_DB_PASSWORD` | `helix` / empty | from the secret store — never committed |
| `HELIX_DB_SCHEMA` | the service's short name | the schema this service owns |
| `HELIX_DB_POOL_SIZE` | **10** (governed default) | Hikari maximum per instance; SQLite stays 1 |
| `HELIX_DB_KEYED_LOCK_TIMEOUT_MS` | 30000 | bound on a check-then-act lock wait; past it the request is 409 `BUSY`, nothing written |

The shared settings live in helix-common `helix-db-postgres.yml` (imported by each service's
`application-postgres.yml`, which names only its schema): the PostgreSQL driver, `HelixPostgreSQLDialect`,
`db/migration-postgres`, `baseline-on-migrate: false`, fail-fast connection settings (`connectTimeout` 5 s,
`socketTimeout` 120 s, TCP keep-alive, Hikari `keepalive-time`, `initialization-fail-timeout`).

**One database, one schema per service.** The nine services share one database `helix` and each owns one schema:
`config`, `counterparty`, `origination`, `risk`, `decision`, `portfolio`, `copilot`, **`limits`** (LIMIT is a reserved
word in PostgreSQL) and `workflow`. Each service's Flyway history lives in its schema, its pool's `search_path` is its
schema, and no service reads another's tables [1]. Why not a database per service: replication, PITR, failover and
backups are per CLUSTER anyway, so one database costs no isolation that matters and saves nine connection targets,
nine sets of grants and nine restore procedures; per-service ownership is kept by the schema and, in production, a
role per service with rights on its own schema only (`GRANT USAGE, CREATE ON SCHEMA risk TO risk_svc` — the reference
compose uses one role). The database is created with the **C collation** so strings sort in byte order, as SQLite
sorts them.

## 3. Two Flyway lines in parity

Each data service carries `db/migration` (SQLite) and `db/migration-postgres` (PostgreSQL).

* The PostgreSQL line STARTS with one generated baseline, `V<b>__postgres_baseline.sql`, where `b` is the SQLite line's
  highest version when it was cut: the END SHAPE of SQLite V1..b. The SQLite-only table rebuilds need no PostgreSQL
  counterpart — PostgreSQL starts at the shape they arrive at. `scripts/pg_twin_baseline.py` renders it by applying the
  SQLite line to a scratch database and translating `sqlite_master`; it is never hand-edited and never regenerated over
  a different `b`.
* **Every later migration is a pair**: the same version and description on both lines, each in its store's dialect,
  strictly above the service's highest (the numbering rule in `CLAUDE.md` applies to the pair).
* Three checks keep the lines in parity: `scripts/check_migration_parity.py` (static: a SQLite migration above `b`
  with no twin, a twin with no SQLite migration, or a baseline that no longer equals a fresh render of SQLite V1..b,
  fails) [0]; `MigrationParity` inside every service before Flyway runs (on the postgres profile a one-line-only
  migration REFUSES to boot, naming it, nothing migrated [7]; on SQLite it is reported) and
  `GET /api/schema/database`; and the live **schema-equivalence check** [2], table by table (tables, columns, type
  families, NOT NULL, defaults, primary / unique keys, index names) and **entity by entity** (every column each entity
  maps, from `GET /api/schema/entity-columns`, present on both stores in the family it is read as), with
  `SchemaSelfCheck` probing every entity on PostgreSQL [1].

Translation (SQLite → PostgreSQL), chosen so PostgreSQL behaves like SQLite:

| SQLite | PostgreSQL | Why |
|---|---|---|
| `id integer` primary key | `bigint GENERATED BY DEFAULT AS IDENTITY` | explicit ids still insert (copy / rebuild keep ids) |
| `integer` / `bigint` | `bigint` | SQLite INTEGER is 64-bit |
| `float` | `double precision` | |
| `varchar(n)` / `clob` | `text` | SQLite never enforced a length — `varchar(n)` would refuse rows SQLite stores |
| `numeric(p,s)` | `numeric` | SQLite never rounded to a scale |
| `timestamp` | `timestamptz` | every mapped timestamp is an `Instant` |
| `boolean` default 0/1 | `boolean` default false/true | |
| `blob` | `bytea` | |
| index | same name, columns `NULLS FIRST` | SQLite sorts NULL smallest; the dialect renders that order and the index serves it |

`HelixPostgreSQLDialect` closes the two behavioural gaps: `@Lob` strings bind as text (not PgJDBC large objects), and
an `ORDER BY` with no explicit precedence sorts NULL first ascending / last descending, as SQLite does — otherwise every
"latest X" read (`findFirstBy…OrderBy…Desc`) over a nullable column would return the NULL row. No native SQL exists in
the services; the one catalogue read (`IngestionGuaranteeCheck`) reads `pg_catalog` on PostgreSQL. No column or table
name is a PostgreSQL reserved word (checked when the baseline was cut).

**How to add a migration**: `ls` both lines; take a version strictly above the highest; write the SQLite file and its
PostgreSQL twin with the same name; run `python3 scripts/check_migration_parity.py`; a change to an existing table is
verified over populated rows on SQLite (`e2e_flyway_migration` / `e2e_rebuild_migration` shapes) — the PostgreSQL line
is never rebuilt (`ALTER TABLE … ALTER COLUMN` exists there).

## 4. Concurrency: what SQLite's single writer used to guarantee

With Hikari pool 1, one write transaction at a time was each service's write mutex, so every "read, check, write"
inside a transaction was serial. With a pool of 10 (and two instances) those sections run at once. Two primitives in
helix-common `com.helix.common.db` put the serialisation into the DATABASE, both **no-ops on SQLite** (byte-identical
SQLite behaviour):

* `KeyedLock.lock(namespace, key)` — `pg_advisory_xact_lock`, first statement of the transaction: a second
  transaction on the same key waits until the first commits, then reads what it wrote — the losing request gets the
  same answer it got on SQLite (a replay, a 409 naming the winner), across every instance. Bounded (409 `BUSY`).
  `KeyedLock.lockAll(keys)` takes several keys in one global order (no deadlock between overlapping sets; the
  ordering rule is under limit-service's key map below); its namespaces must be `KeyedLock.register`ed, and every
  namespace in use is listed on `GET /api/schema/database` (`keyedLockNamespaces`).
* `ClusterLock` — the in-JVM fair lock the platform used (`routeLock`, the sweeps' `synchronized`) PLUS, on
  PostgreSQL, a session advisory lock on a held connection: a second instance waits too; if the holder dies its
  connection drops and the lock goes with it (a lease that expires with its holder). `runIfFree` is the scheduler form.

PostgreSQL's own refusals of a loser (unique violation 23505, serialization 40001, deadlock 40P01, lock wait 55P03)
answer **409**, never 500 (`GlobalExceptionHandler`, matched on SQLSTATE only, so SQLite answers as before).

| Invariant | Code | Guarantee on PostgreSQL | Proved [5] |
|---|---|---|---|
| a delivery is applied once per (source, idempotency key); a replay answers as a duplicate | `IngestionGuard` (every connector) | `KeyedLock` in `priorIngestion` + the existing `uq_ingest_source_key` | 20 parallel ingests: 1 row, 1 set of hits, 19 replays |
| one application per (channel, external ref) (Theme I) | origination `ChannelIntakeService` | no lock across the counterparty call (whose door is idempotent per intake ref, with the customer's digest); the write is one transaction whose first statement is the `IngestionGuard` key `INTAKE/<CHANNEL>/<ref>`'s `KeyedLock`, then a re-read of `channel_intakes` (a concurrent delivery answers as its replay) + `uq_channel_intake_ref` / `uq_application_source_ref` (V106.210, both lines). At most one pooled connection per delivery; a connection not had in time is 503 `INTAKE_BUSY` | `e2e_channel_intake` (two parallel deliveries of one ref: one application, one prospect), `e2e_channel_intake_safeguards` (16 refs in parallel: no 5xx) |
| one counterparty resolution per (channel, customer ref, else intake ref) (Theme I) | counterparty `ChannelIntakeService.resolve` | `KeyedLock` `channel-intake-cp` (one sorted `lockAll` over the ref key and every identifier the dedup matches on) as the first statement + `uq_counterparty_source_ref` (V109.210, both lines); reopening a dropped prospect (owner decision 15) happens under the same lock, so two deliveries reopen it once; a door replay whose record can no longer be linked is resolved afresh and its guard record re-pointed (`IngestionGuard.rebind`) under the same locks and the guard key's own, so a concurrent delivery of that intake ref waits and replays it (review fix a-r2-2) | `e2e_channel_intake`, `e2e_channel_intake_safeguards` (§5b, §7b) |
| one adoption per channel prospect (Theme I) | counterparty `ChannelIntakeService.adopt` | `KeyedLock` `channel-intake-adopt` before the read; a second adoption is 409 | `e2e_channel_intake` |
| one type of record per channel document at a time (Theme I, owner decision 14) | origination `ChannelIntakeService.correctDocumentType` | `KeyedLock` `channel-intake-doc-type` (per application) as the first statement of the write transaction, then the read; the same type again is 409 `DOCUMENT_TYPE_UNCHANGED` | `e2e_channel_intake` |
| a late document from the bank's own application page stays within the cap and never races a reviewer's type correction (U3 a) | origination `ChannelIntakeService.moreDocumentsFirstParty` | `KeyedLock` `portal-application-documents` on `<external ref>` (`PA-…`), taken in ONE `lockAll` with `channel-intake-doc-type` on `<application ref>` as the first statement | `e2e_portal_application` |
| one decision per channel request id; one automated decision per deal (H.7) | decision `ChannelDecisionService` | the credit-route `ClusterLock` (`routeAutomatedOnly`) + `KeyedLock` `channel-decision` on the record + `ux_channel_decision_request` (V99.8.210, both lines). In front of the route lock, a per-application gate in each JVM (a fair `ReentrantLock`, NOT a `ClusterLock`: on PostgreSQL every waiter would hold a pooled connection while the holder waits for the route lock) sheds load only — at most `helix.decision.channel.gate-wait-ms` (250) or the budget, then the record is read again and the request is answered from it or `BUSY`; correctness stays the route lock's and the lane's re-reads' (see §8) | `e2e_channel_instant_decision` (two concurrent requests: one decision, one replay), `e2e_channel_decision_safeguards` |
| one PENDING ownership transfer per counterparty; `rmId` moves only on an ACCEPTED one | `RelationshipService` | `KeyedLock` on request / decide / book reassign / batch decide + partial unique `uq_ownership_one_pending` (both lines); a superseded transfer is flushed before its replacement is inserted | 20 parallel claims: 1 PENDING, 19 × 409 naming it; direct duplicate insert refused [6] |
| one export batch per feed and as-of day | `ExportService` (8 feeds) | `KeyedLock` on the key + `uq_export_idem` (declared, now physical) | 20 ERM + 10 RATING exports: one batch each |
| one CBS delivery per (endpoint, batch); a delivery row claimed and marked once (Theme Q) | portfolio `CbsDeliveryService` | `KeyedLock` `cbs-delivery` on `<endpoint>|<batch key>` as the first statement of the enqueue, claim, mark, requeue and (Q4) acknowledgement transactions + `uq_cbs_delivery_endpoint_key` (portfolio V1.280, both lines); the post itself runs with no transaction open, behind a lease (`nextAttemptAt` pushed past the record's timeout) so another instance's pass skips a claimed row, its attempt row written `IN_FLIGHT` at the claim and closed `OUTCOME_UNKNOWN` by the first claim after the lease if its answer was never recorded (on a delivery an acknowledgement decided meanwhile, by a pass once the longest lease has passed); the mark re-reads the row and never overwrites a status set meanwhile, nor an `OUTCOME_UNKNOWN` outcome (a late answer is kept on the row and surfaced, so `maxAttempts` holds whichever instance claims); the sweep under `ClusterLock.runIfFree` `portfolio-service.cbs-delivery-sweep` | `e2e_cbs_writeback` §9 on SQLite (two concurrent run-now passes on one instance: one row, one post), §12o–12q (an acknowledgement applied while the post is in flight, or after it timed out here: the mark never overwrites it), §15c–15e (an instance killed mid-post: the next claim after the lease records the attempt `OUTCOME_UNKNOWN` and posts the same key once more) and §16 (a second portfolio instance on the same SQLite file claims the first one's post after its lease while that post still waits: the late answer never overwrites `OUTCOME_UNKNOWN` and nothing is posted beyond `maxAttempts`; an acknowledged post whose instance is killed is closed after the longest lease, the delivery untouched); the two-instance PostgreSQL proof is a follow-up in `e2e_postgres_profile` (owner lane e) |
| one live charge filing per (deal, collateral, registry kind, filing kind); a filing claimed and marked once (U4 a) | decision `ChargeFilingService` / `ChargeFilingOutbox` | `KeyedLock` `charge-filing` on the live key (prepare) and on the filing's lock key (approve, reject, withdraw, requeue, claim, mark, the closer, overdue) as the first statement of each transaction + `uq_charge_filing_live` (decision V99.8.520, both lines); the post runs with no transaction open behind a lease (`nextAttemptAt` = timeout + 60 s), its attempt row `IN_FLIGHT` and closed `OUTCOME_UNKNOWN` by the first claim after the lease; the mark never overwrites a status set meanwhile nor an `OUTCOME_UNKNOWN`; the sweep under `ClusterLock.runIfFree` `decision-service.charge-filing-sweep` | `e2e_charge_filing` §3g (two concurrent prepares) and §11 (decision killed mid-post); the two-instance proof and the PostgreSQL proof are follow-ups |
| one open e-sign request per generated document (U4 b) | decision `EsignService.request` | `KeyedLock.lockAll` of `esign-document` and `generated-document` on `<generatedDocumentId>` as the first statement of the request transaction + `ux_esign_requests_open (open_document_key)` (decision V99.8.530, both lines); no HTTP call while it is held | `e2e_esign_estamp` |
| a send, refresh or cancel mark never overwrites a status decided meanwhile; a landing and a document withdrawal serialise (U4 b) | decision `EsignService` (send, refresh, cancel, landing), `DocGenService.withdraw` | `KeyedLock.lockAll` of `esign-request` on `<request_ref>` and `generated-document` on the document; the provider is called with neither held, and the status re-read under them before the mark | `e2e_esign_estamp` |
| a scheduled report is sent once per schedule and period (Theme M) | portfolio `ReportScheduleSweep` | `KeyedLock` `report-schedule` on `<schedule>|<period>` before the in-transaction re-check + `uq_report_schedule_period` (portfolio V1.170, both lines); the notice is idempotent on `report-schedule:<schedule>:<period>` | `e2e_reporting_exports` (run-now twice: one run row, one notice) |
| one language preference row per person (Theme O) | config `PreferenceService` | `KeyedLock` `user-preference` on the canonical actor as the first statement + `uq_user_preferences_actor` (config V2.230, both lines) | `e2e_arabic_rtl` (concurrent PUTs: one row) |
| one PENDING default-language switch, and the two LANGUAGE records it rewrites moved together (Theme O, week 4) | config `LanguageDefaultSwitchService` | `KeyedLock` `master-records` / `all` (the master engine's own lock) as the first statement of request, approve and reject + `ux_language_default_switch_pending` (partial, `status = 'PENDING'`; config V2.290, both lines); approve re-reads both records' versions under the lock (409 `STALE`) | `e2e_language_default_switch` (concurrent requests: one PENDING) |
| one PENDING user change per person; ACCESS_ADMIN never below the minimum and a change applied only on the records it pinned; a leaver's registered sessions ended with the login disabled (U4 d) | config `UserAdminService.propose` / `approve`, `SessionRegistry.register` | `KeyedLock.lockAll` of `master-records` / `all`, `user-admin` / `<key>` and `login` / `<username>` as the first statement, then `auth-revocation` inside; `ux_user_admin_change_pending` (partial, both lines); a sign-in registers under `login` and re-reads the login row | `e2e_user_admin` I1–I3, E4, G1–G7 (on SQLite; the two-instance PostgreSQL proof is a follow-up) |
| a notification once per (event, subject, dedupe) | `NotificationService` | `KeyedLock` + `uq_notify_idem` (declared, now physical) | 10 parallel enqueues: 1 row; direct duplicate refused [6] |
| a CRM write-back once per case and day; a syndication feed once per deal and day | `CrmWriteBackService`, `SyndicationService` | `KeyedLock` + `uq_crm_idem` / `uq_syndfeed_idem` | — |
| an outbox row is claimed and marked once | decision / origination `LifecycleOutbox` | per-row and per-act `KeyedLock`; the sweep under `ClusterLock` | sweep waits for an outside holder |
| routes and decides never interleave | `DecisionService.routeLock` | `ClusterLock` `decision.credit-route` (was in-JVM only — safe for one instance, not two) | 10 routes over TWO instances: 10 decisions, no ROUTING_MOVED; a route waits for an outside holder |
| one Sharia review round per (reference, round); convening calls workflow between its read and its write (Theme T) | decision `ShariaReviewService.convene` | `ClusterLock` `decision.sharia-convene` around the read, the workflow gate and the write; the round insert takes `KeyedLock` `sharia-review` (per deal) as its first statement, backed by `ux_sharia_reviews_round` (decision V99.8.250, both lines) | `e2e_islamic_finance` on SQLite (a second convene 409 while the round stands; the index refusing a duplicate row on its round columns and accepting the next round; a round the workflow voided re-convened as round 2); `e2e_postgres_profile` section 4j: 8 convenes over TWO instances, one round, the rest 409 `SHARIA_ALREADY_CONVENED` / `SHARIA_CONVENE_BUSY`; 6 parallel opinions by one scholar, one row; section 6: a duplicate (reference, round) row refused by the index |
| one open commodity Murabaha trade per facility (Theme T2), never at an amount the facility no longer holds | decision `CommodityMurabahaService.purchase`, decision `FacilityAmendmentService.approve` / `reject` | `KeyedLock` `commodity-trade` on (reference, facility) as the first statement of the purchase transaction, backed by `ux_commodity_trades_no` and `ux_commodity_trades_broker_order` (decision V99.8.310, both lines); under the lock the purchase refuses a facility with a PROPOSED amendment (409 `MURABAHA_AMENDMENT_PENDING`) and re-reads the amount of record (409 `MURABAHA_AMOUNT_MOVED`); an amendment's approval and its reject read only the amendment's (reference, facility) as scalars (`FacilityAmendmentRepository.facilityOf`), take the SAME key, and only then load the amendment and check PROPOSED (a servicing amendment's decision then takes the servicing lock: the one order everywhere), so neither interleaves with a purchase and two decisions of one amendment are one decision, the second reading the first's; the broker is called after commit | `e2e_commodity_murabaha` on SQLite (a purchase over a PROPOSED amendment refused; a purchase held by the test-only pause while the amendment is approved refused with the moved amount, no order sent); `e2e_postgres_profile` section 4j: 6 purchases over TWO instances, one trade, the rest 409 `MURABAHA_TRADE_OPEN`; section 4k: with the facility's key held from psql, two approvals of one amendment (one per instance) both wait and, released, one is 200 and the other 409 `Amendment is APPROVED` with ONE decision event; an approval and a reject likewise both wait, one decides, the other is 409 naming it, and the facility of record is amended only when the approval won (the purchase-against-approval interleaving itself has no PostgreSQL concurrency proof yet: the suite does not boot the test-only purchase pause, and 4k's amendment is conventional, so no purchase contends for its key) |
| one step of each one-time kind per trade (purchase confirmed, ownership, sale, ...) (Theme T2) | decision `CommodityMurabahaService` step writers | `KeyedLock` `commodity-trade` on `trade:<id>` first, backed by `ux_commodity_trade_steps_once` (decision V99.8.310, both lines) | `e2e_commodity_murabaha` (a re-delivered confirmation lands nothing); `e2e_postgres_profile` section 6: a duplicate once-key row refused by the index |
| one FX store base per limit store, recorded at the first boot (U2 b) | limit `FxStoreBaseGuard` | `KeyedLock` `fx-table` (`all`) as the first statement of the guard's transaction: two instances booting an empty store record one FIRST_BOOT base, the second checks its own against it; the `singleton` unique index of `fx_store_base` (limit V2.410, both lines) refuses a second row at the insert, and a store found with two rows refuses `FX_BASE_RECORD_AMBIGUOUS` | `e2e_deployment_defaults`; the two-instance proof in `e2e_postgres_profile` is a follow-up |
| one PROPOSED waiver per charge line; a document carrying charges never confirms across a waiver act of its lines (U2 e) | decision `ChargesService.propose` / `decide`; `DocGenService.confirm` of a document carrying charges | `KeyedLock` `charge-waiver` on `<ref>/<facilityRef>/<chargeCode>` first (the confirm takes `generated-document` and every line's key in one `lockAll`), backed by the partial unique index `ux_charge_waiver_proposed` (decision V99.8.440, both lines); PENDING / EXISTS / DECIDED / MOVED decided after the key. The charges' remote reads (origination envelope, config masters) run before the transaction; a master or facility moving between that read and the commit is not locked (a remote owner) and is caught at the next confirm | `e2e_charges_schedule` §6 / §6c |
| one non-cancelled committee meeting per (label, date) (U2 f) | decision `CommitteeMeetingService.open` | `KeyedLock` `committee-meeting` on `open/<label lower>/<date>` as the first statement, then `findFirstByOpenKey`; backed by `ux_committee_meetings_open` (`open_key`, cleared on CANCEL only; decision V99.8.450, both lines) | `e2e_committee_meetings` A2 (two parallel opens: one 200, one 409 `MEETING_ALREADY_OPEN`), A3 (a cancellation frees the date), A4 (an ADJOURNED meeting holds it); the two-instance proof in `e2e_postgres_profile` is a follow-up |
| a decision on at most one open meeting's agenda, once per meeting (U2 f) | decision `CommitteeMeetingService.buildAgenda` / `removeItem` | the remote pre-reads first, with no transaction open; then `KeyedLock.lockAll` of `committee-meeting` (the meeting) and `committee-meeting-item` (each candidate decision id) as the first statement, a candidate the pre-reads did not see `CHANGED_DURING_BUILD`; backed by `ux_committee_meeting_items_decision` (meeting_id, decision_id) and `ux_committee_meeting_items_open` (`open_decision_key`, cleared on adjourn / cancel) | `e2e_committee_meetings` A3 / A4 (`ON_ANOTHER_OPEN_MEETING`, released on adjourn; idempotent rebuild), P2b (`CHANGED_DURING_BUILD`); the two-instance proof is a follow-up |
| one attendance row per (meeting, person) (U2 f) | decision `CommitteeMeetingService.recordAttendance` | the attendee resolved to the directory's record before the transaction; `committee-meeting` lock first; backed by `ux_committee_meeting_attendance` (meeting_id, attendee_key) | `e2e_committee_meetings` A5 (a case variant is one row) |
| one minutes version per (meeting, version) (U2 f) | decision `CommitteeMeetingService.draftMinutes` | the render with no transaction open; `committee-meeting` lock first, the next version read under it; backed by `ux_committee_minutes_version` | `e2e_committee_meetings` A6 |
| one Islamic contract term of record per facility (Theme T6): only the latest ENTERED term is confirmed, a confirm supersedes the prior CONFIRMED term | origination `IslamicTermService.enter` / `confirm` | `KeyedLock` `islamic-term` on (reference, facility) as the first statement of the enter and confirm transactions; the confirm re-reads the facility's rows under the lock (409 `ISLAMIC_TERM_NOT_LATEST` / `ISLAMIC_TERM_NOT_ENTERED`) | `e2e_musharaka_terms` on SQLite; no PostgreSQL concurrency proof yet |
| one PROPOSED guarantee cover per facility; confirm / withdraw serialised with propose (U4 c) | origination `GuaranteeCoverService` | `KeyedLock` `guarantee-cover` on `<applicationRef>\|<facilityRef>` first in the transaction + the partial unique index on `facility_guarantee_covers` (origination V106.540–542, both lines) | `e2e_guarantee_schemes`; raced across two origination instances by `e2e_postgres_profile` §5u |
| one REQUESTED report request per (application, subject, kind); rotation; the request ↔ analyse link and cancel (U4 c) | origination `ReportRequestService` | `KeyedLock` `report-request` on `<counterpartyRef>` (or `application\|<ref>` when the counterparty is not stated) first in the transaction + the partial unique index on `third_party_report_requests` (both lines) | `e2e_vendor_empanelment`; on PostgreSQL, `e2e_postgres_profile` §5u holds the `report-request` key from psql, and each pair (one call per origination instance) WAITS until it is released: two requests of different kinds for one collateral (rotation per COLLATERAL, two rounds); (B15) one request on each of two applications of one counterparty (rotation per COUNTERPARTY: one 200, one 409 `AGENCY_ROTATION_REQUIRED`); (B19) a cancel against an analyse naming one REQUESTED request (exactly one wins: CANCELLED with no report linked, or RECEIVED naming the report) |
| one open decision-local Sharia round per deal (amendment review or re-review, Theme T3) | decision `ShariaReviewService.conveneLocal` | `ClusterLock` `decision.sharia-convene`, then `KeyedLock` `sharia-review` (per deal) as the first statement of the round insert, re-checking for an open round under the lock; opinions take `sharia-opinion` | `e2e_sharia_rereview` on SQLite; `e2e_postgres_profile` section 4j: 6 parallel re-reviews over TWO instances, one REREVIEW round, the rest 409 `SHARIA_ROUND_OPEN` / `SHARIA_CONVENE_BUSY` |
| one automated decision per application, pack version and facts (approvals included) | `AutoDecisionService.evaluate` inside `DecisionService.routeUnlocked` | `KeyedLock("auto-decision", ref)` under the `decision.credit-route` `ClusterLock`; a STANDING_DECISION re-route REFERs, never a second automated approval | e2e_auto_decisioning / e2e_auto_decision_approve on SQLite; two instances in `e2e_postgres_profile` 4i-b |
| utilisation never exceeds the line; outstanding = ledger; a transaction ref books once; country limit outstanding; a tree is built once; an FI transaction is decided once | `UtilisationService`, `LimitService`, `EodService`, `CountryAndFiService` | `KeyedLock.lockAll` on the PARTITIONS each write reads-then-writes (ENG-04, key map below): its tree(s), obligor, transaction / deal / FI reference and country cap — one ordered acquisition, first statements of the transaction | 20 parallel 1/10-of-headroom draws: exactly 10 confirmed, outstanding = ledger; 10 replays of one ref: 1 booking [5]; different trees run in parallel, the same tree waits, opposite-order two-tree draws + EOD never deadlock, one ref across two trees books once, 4 approvals of one FI tx decide once (`e2e_limit_ledger_partition`) |
| version lines (`max + 1`) and one ACTIVE version per line | rule packs (draft, import, sign-off, preview ack), master records (submit, approve, reject), credit proposals, CPT, document versions, IM (`imRef`), escrow budget lines, AI CAM narrative versions | `KeyedLock` per line; `idx_im_ref`, `ux_docver_chain_version` | 10 parallel submits: versions 1..10 |
| one workflow instance, one exposure per deal | `WorkflowEngine.materialiseWith`, `PortfolioService.register` | `KeyedLock` per deal (the unique `application_reference` existed — the lock makes the loser read the winner, 200 not 409) | 10 + 10 parallel: one row each |
| CAD complete / limit release once per case | `CadService` | `KeyedLock` per case before the in-transaction re-check | — |
| one open closure per facility; nothing amends, draws on or repays a closed / closing one (Theme Q) | `FacilityClosureService`, `FacilityServicingState.requireOpen` | `facility-servicing` (`<ref>/<facility>`) first in the closure's and each guarded act's transaction; the closure request re-checks the local facts under it; approve and reject of one closure under `ClusterLock` `decision.facility-closure-decide/<ref>/<facility>` (the limit cancellation is a remote write outside the transaction), and a reject refuses once limit-service holds a CANCELLED cancellation sourced from the closure (409 `CLOSURE_LIMIT_ALREADY_CANCELLED`, the approval is re-run), or while an approval's door call that failed without an answer is in doubt (`limit_in_doubt_at`, decision V99.8.330: 409 `CLOSURE_LIMIT_IN_DOUBT` for `helix.servicing.closure.limit-in-doubt-seconds`; residual in SERVICING.md) | `ux_facility_closure_open` |
| one ACTIVE repayment schedule version per facility (Theme Q) | `ServicingScheduleService` | `FacilityServicingState.requireOpen` (the `facility-servicing` lock, then the closure re-read) first in the propose and the confirm transaction, before the version read; the superseded version is saved and flushed first | `ux_repayment_schedule_active`, `ux_repayment_schedule_version` |
| one open limit cancellation per line, executed once (Theme Q) | limit `LimitCancellationService` | ONE `lockAll`: the facility's tree, its obligor, the cancellation / closure ref and, on execution, every RELEASE_RESERVE ref and line key of the subtree — every key from a scalar projection (`idOfFacility`, `rootIdOfFacility`), no node read before the lock (a node read first is handed back stale and saved over a concurrent UTILISE: `e2e_limit_ledger_partition` g) | `ux_limit_cancel_open`, `ux_limit_cancel_source` |
| one ACTIVE restructure link per facility taken out (Theme Q A5) | origination `RestructureLinkService` | `restructure-link` (`<closesRef>/<closesFacility>`) first in the link's and the withdrawal's transaction; the link's `lockAll` also takes `takeout/<ref>/<facility>`, which the take-out facility's removal takes first in its transaction (a facility an ACTIVE link names is 409 `RESTRUCTURE_LINKED_FACILITY`; the closes side is a decided deal whose structure is locked) | `ux_restructure_link_active` (two concurrent links: one 200, one 409, `e2e_restructure_link`) |
| a reference names one record | `References` (random), artifact / escrow / GCF / execution / perfection / annexure / query refs | random 6-8 characters; the declared uniques made physical (G1 indexes); counterparty / deal references were unique already | — |
| one limit per country / country × department | `CountryAndFiService` upsert | `limit-cap` `COUNTRY/<ISO>` (the key through `CountryKeys.normalise`, as the row) + `idx_country` / `idx_dept` | ' sg ' / 'sg-mas' name the SG cap (`e2e_limit_ledger_partition`) |
| seeders insert once | config seeders, counterparty backfill | `StartupSerialiser`: the runners of a service run on one instance at a time | two config instances booted at once seed once [9] |
| one CURRENT external-data record per (counterparty, domain); a provider answer lands once | D3 `ExternalDataHub` (counterparty), `FinancialDataService` (origination) | `KeyedLock` on (counterparty, domain) before the supersede-then-insert, + the ingest key lock | — |
| one registration per (AA, consent handle); one consent transition / fetch reservation at a time (U3 d) | counterparty `AaConsentService.register` / transitions, `ExternalDataHub.reserve` | `KeyedLock` `aa-consent` on `handle/<provider>\|<handle>` (registration) and `ref/<AAC-n>` (every transition, the sweep's per-consent move, and the reservation, taken in ONE `lockAll` with `external-data-quota` `<provider>\|<period>`, now registered statically) as the first statement; then the consent re-read and its frequency counted on the call log; backed by `ux_aa_consent_handle` and `ux_aa_consent_event_seq` (counterparty V109.490, both lines) | `e2e_aa_consent` E (four parallel requests on a consent allowing two send exactly two, on SQLite); the two-instance PostgreSQL proof is a follow-up |
| one person per identity (ID type, issuing country, national ID) | Theme P `IndividualService.register` / `correct` (counterparty) | `KeyedLock` `individual-identity` `<idType>\|<country>\|<keyed match index>` (never the value) + unique `uq_individuals_identity` (and `uq_individuals_reference`) on both lines | 20 parallel registrations = 1 + 19 × 409 (`e2e_individuals`) |
| one active role per (person, counterparty, role, application) | Theme P `IndividualService.link` / `endRole` | `KeyedLock` `individual-role` + partial unique `uq_individual_role_active` `WHERE ended_at IS NULL` on both lines | a duplicate active link 409 (`e2e_individuals`) |
| an ID&V check is recorded / decided against the identity it was taken on | Theme P `IndividualIdvService` (manual, online, verify / reject) | `KeyedLock` `individual-idv` `<person ref>` first in the write transaction; the fingerprint re-read under it (STALE 409); the online call runs OUTSIDE the transaction | a correction during the call is STALE, nothing recorded |
| a candidate named elsewhere (profile key person / PROMOTER holder / PERSON UBO node / deal guarantor) is absorbed, dismissed or reopened at most once per decision | Theme P week 4 `IndividualAbsorptionService` | `KeyedLock.lockAll` `individual-absorption` `<counterparty id>|<kind>|<source key>` + `individual-role` (absorb only) first in the write transaction; the candidate re-read under it (the deal book read before, OUTSIDE it); the latest decision row decides | twenty parallel absorbs: one link, 19 × 409; a dismiss racing an absorb leaves one decision |
| a person's screening is recorded against the identity it was asked on | Theme P week 4 `IndividualScreeningService.screen` | `KeyedLock` `individual-screening` `<person ref>` first in the write transaction; the identity fingerprint re-read under it (STALE 409); the hub call runs OUTSIDE the transaction | a correction during the call is STALE, nothing recorded |
| one bureau check per hub call, recorded only while the person's identity is the one asked on (U4 e) | counterparty `IndividualBureauService.record` | `KeyedLock` `individual-bureau` on the individual's reference (never the ID) first; the fingerprint and the pinned hub record re-read under it; unique `ux_individual_bureau_checks_call (call_uid)` (counterparty V109.560, both lines) | `e2e_india_adapters_2` |
| a decision-memory entry is upserted by its key | F2 `DecisionMemoryIndexer` | `KeyedLock` per entry key (`idx_dm_entry_key` was unique already: the loser waits instead of a 409) | — |
| a value-chain lead is proposed once per (source, relation, name) | F4 `OpportunityService` | the duplicate check repeated inside the write transaction under `KeyedLock` `value-chain-lead` on the source counterparty ref (U3 c's GSTN leads take the same key; it ran before the transaction: a race on SQLite too, now closed on both) | — |
| one personal dashboard per (owner, key); at most `helix.dashboards.personal.max-per-owner` (20) per owner; a save or delete applies only at the version it names (and the definition sha256, when it sends one) (U5 e) | portfolio `PersonalDashboardService.save` / `delete` | `KeyedLock` `personal-dashboard` on the owner key (the canonical owner, lower-cased) as the first statement of the transaction, then the reads; unique `uq_personal_dashboard_owner_key` (owner_key, dashboard_key) (portfolio V1.620, both lines) | `e2e_dashboard_designer` §8, a SQLite smoke check only (two concurrent creates: one 200, one 409, one row; the single writer serialises it, so it cannot fail without the lock); the two-instance PostgreSQL proof is a follow-up |
| a conditional sign-off / acceptance | `markAccepted`, `markSignedOff` | already atomic (`UPDATE … WHERE … IS NULL`): safe as is | — |
| the audit append | `AuditService` | insert-only, identity ids, no chain: safe as is | — |

**limit-service's ledger key map (ENG-04).** The one `limit-ledger:all` key is gone. Every write takes exactly the
partitions it reads-then-writes, in ONE `KeyedLock.lockAll` call as the first statements of its transaction
(`LimitLedgerLocks`, the key map in code):

| Namespace | Key | Protects | Taken by |
|---|---|---|---|
| `limit-tree` | the tree's ROOT node id (`coalesce(root_id, id)`) | every node of the tree (balances, sanctioned / base amounts, status, expiry, children, revolving provenance) and the tree's ledger rows the EOD reconciles | utilisation (the line's tree), add child, freeze / unfreeze, extend, resync after an amendment, release / freeze / re-resolve by application (EVERY tree of the deal), FI decision (via its utilisation), EOD (EVERY tree) |
| `limit-obligor` | the CIF, trimmed | the obligor-wide reads a utilisation makes (the single-name check on the obligor's root) and the creation of a tree for the obligor | utilisation, create root, build from deal |
| `limit-reference` | `TXN/<transactionRef>` · `APP/<applicationRef>` · `FI/<fi id>` | an idempotency check-then-insert: a transaction ref books once (on whichever tree), a deal's tree is built once, an FI transaction is decided once | utilisation with a ref; build from deal; FI decision (its `FI/` key and its FID as `TXN/`) |
| `limit-cap` | `COUNTRY/<ISO>` | the country cap row and its departments (outstanding, the department sum under the cap, gross OSUC) | country / department upsert, FI submit, FI decision, a utilisation of a line whose root's country has a cap row |

* **Ordering rule.** `lockAll` sorts the keys by the two ints the advisory lock is taken on —
  `(namespace.hashCode(), String.valueOf(key).hashCode())`, signed — de-duplicates equal pairs and takes them in that
  order, so two transactions with overlapping sets meet on the lowest shared key and cannot deadlock (a nested call,
  e.g. the FI decision's utilisation, re-takes a subset it holds: re-entrant, no wait). Several candidate roots (a deal
  with more than one tree, EOD's whole book) are all locked; equal hashes are one lock, ordered by the key's text. A
  hash collision only over-serialises. A NEW key taken after a higher one is logged (`KeyedLock`) and, should it
  deadlock, is PostgreSQL's 40P01 → 409.
* **Deriving the keys before the lock.** A write names a node / line / deal / FI transaction, not its tree. It reads
  only the identifying columns first, as scalar projections that load no entity (root id, the root's CIF and country —
  none of which any write changes once the node exists), locks, THEN reads the entities and re-checks
  (`requireTree` / `requireObligor` / `requireCountry`): a node that appeared in between is a 409 `LOCK_SET_MOVED`,
  retried, never an unprotected write. EOD locks every tree it projected and leaves a tree committed after that out of
  the run (logged; the next run revalues it).
* **One country key.** `CountryKeys.normalise` (trim, drop a `-<regulator>` suffix, upper-case: `IN-RBI` → `IN`) is
  used by every country-limit read, write, comparison and the `limit-cap` key; a department code is trimmed and
  upper-cased the same way.
* Only a country with a cap ROW is a lock: utilisations of different obligors in an uncapped country do not wait for
  each other; under one capped country they serialise on the cap (it is one counter). Reads (`/view`, `/validate`, the
  fungibility / interchangeable roll-up, `/exposure`, the norms evaluation) take no lock.
* `scripts/e2e_limit_ledger_partition.py` (its own private cluster, config + limit-service only, ~3 min) holds a tree key from an outside psql session and shows the other
  tree's draw complete while the held one waits; on SQLite every one of these calls is a no-op that issues no query.

The G1 indexes are migrations `V<major>.100` (decision `V99.8.100`) `g1_concurrency_guarantees` on BOTH lines — the
`.100` slot sorts above every `.99` / `.9x` of the same line, so a later migration of those services takes `.101` or
the next major. On a SQLite
database that already holds a duplicate, the surplus rows are KEPT: a key is suffixed `#G1DUP<id>`, a surplus PENDING
transfer is SUPERSEDED by `system.g1-migration`, each recorded in `g1_unique_quarantine` — proved over a populated V1
database [8].

**The human gates (closed 2026-12-07).** Every human gate that reads a PENDING record and writes its decision now
takes `KeyedLock` on the record as the first statement of its write transaction and re-reads the status under it, so a
second eligible person deciding the same record in the same instant waits, then gets the same refusal a sequential
second decision gets today. On SQLite the lock is a no-op and nothing changes:

| Gate | Where | Lock |
|---|---|---|
| CAD deviation / waiver L1 + L2 | `CadService.decideDeviation` | `cad-deviation` (a concurrent second L1 approver becomes the L2 approver, as sequentially; L1 = L2 is still 403) |
| CAD doc verification accept / reject | `CadDocAiService.decide` | `cad-doc-verification` |
| covenant action approve / reject | `CovenantWorkflowService.decide` | `covenant-action` |
| MER submit / verify / waive | `MerService` | `mer-item` |
| document confirm-lock, withdraw, add / remove / edit clause | `DocGenService` | `generated-document` (a clause edit never lands on a document confirmed meanwhile; the confirm takes it through `lockAll` (namespace registered as `DocGenService.DOC_LOCK`), together with the charge lines' `charge-waiver` keys when the document carries charges, U2 e) |
| default-language switch request / approve / reject (Theme O, week 4) | `LanguageDefaultSwitchService` | `master-records` / `all` (the approval writes both LANGUAGE records in one transaction; requester ≠ approver) |
| user change propose / approve / reject / withdraw; sign-in session registration; password change (U4 d) | config `UserAdminService`, `SessionRegistry`, `AuthService.changePassword` | `master-records` / `all`, `user-admin` / `<actor key>`, `login` / `<username>` in one `lockAll`; `auth-revocation` always after `login`, never before |
| commentary review / edit | `CommentaryService` | `proposal-commentary` |
| collections transitions; one OPEN case per facility | `CollectionsService` | `collections-case`; `collections-facility` before the existing-case read |
| schedule of record propose / confirm / reject; facility closure request / approve / reject (Theme Q) | `ServicingScheduleService`, `FacilityClosureService` | `facility-servicing` (inside each transaction, propose and confirm included); a closure's approve and reject also share `ClusterLock` `decision.facility-closure-decide/<ref>/<facility>` around the remote limit cancellation, and the reject reads limit-service's cancellations under it (409 `CLOSURE_LIMIT_ALREADY_CANCELLED`), after waiting out an in-doubt door call (409 `CLOSURE_LIMIT_IN_DOUBT`; `e2e_facility_closure` §6b / §6c / §6d) |
| limit cancellation request / approve / reject, the facility-closure door (Theme Q) | limit `LimitCancellationService` | the ledger partition keys (`LimitLedgerLocks`) in one `lockAll`, derived from scalar projections before any node is read (`e2e_limit_ledger_partition` g) |
| noting submit / approve / CAD-authorise / reject / reverse / withdraw | `NotingService` | `noting` |
| monitoring-artifact transitions | portfolio `MonitoringArtifactService` | `monitoring-artifact` |
| CAP close | portfolio `CorrectiveActionService.close` | `cap-close` |
| CBS delivery requeue (Theme Q; a named person holding `cbs-delivery-operate`, with a reason) | portfolio `CbsDeliveryService.requeue` | `cbs-delivery` (per endpoint and batch) |
| charge filing prepare / approve / reject / withdraw / requeue (U4 a; a named person) and the outbox's claim / mark | decision `ChargeFilingService`, `ChargeFilingOutbox` | `charge-filing` (the live key `<ref>\|<collateral>\|<kind>\|<filing kind>` at prepare; the filing's lock key after) |
| e-sign request / cancel (U4 b; a named person holding `esign-request`) and the send / refresh / landing marks | decision `EsignService` | `esign-document` (request) or `esign-request` (after), each with `generated-document` in one `lockAll` |
| concession (pricing exception) L1 / L2 | risk `PricingExceptionService.decide` | `pricing-exception-decision` |
| Sharia opinion (Theme T; recorded on the workflow gate first, then projected) | decision `ShariaReviewService.opinion` | `sharia-opinion` (per deal), backed by `ux_sharia_opinions_voter` (one opinion per scholar per round: a scholar already projected on the round is refused before the engine write, and the projection looks the pair up first, so the index never refuses it after the engine accepted the vote; a vote the engine recorded on the stage's next entry is projected with its engine approval id and counted there) |
| Sharia opinion on a decision-local round (Theme T3; an amendment review or a re-review, recorded locally with outcome LOCAL) | decision `ShariaReviewService.opinionLocal` | `sharia-opinion` (per deal), re-checking the round's state under the lock, backed by `ux_sharia_opinions_voter` |
| commodity Murabaha purchase / sale / treasury acts (Theme T2) | decision `CommodityMurabahaService` | `commodity-trade` (per facility for a purchase, per trade after; an amendment's approval and reject take the facility key too, derived from a scalar projection before the amendment is read) |
| Islamic contract term enter / confirm (Theme T6) | origination `IslamicTermService` | `islamic-term` (per reference and facility; only the latest ENTERED row is confirmed, a confirm supersedes the prior CONFIRMED row; confirmer ≠ enterer) |
| guarantee cover propose / confirm / withdraw (U4 c; confirmer ≠ proposer) | origination `GuaranteeCoverService` | `guarantee-cover` (`<applicationRef>\|<facilityRef>`) |
| report request (`report-request-assign`, never the RM of record) / cancel, and the analyse link to a request (U4 c) | origination `ReportRequestService` | `report-request` (`<counterpartyRef>`, or `application\|<ref>` when the counterparty is not stated) |
| branch reassignment (org hierarchy I, U1; a named person holding `org-branch-reassign`, with a reason) | origination `ApplicationBranchService.reassign`, counterparty `HomeBranchService.reassign` | `org-branch` (per application reference / counterparty reference; the record is re-read under the lock, an unchanged branch is 409 `BRANCH_UNCHANGED`) |
| rating confirm | risk `RiskService.confirmRating` | `rating-confirm` (per deal) |
| F3 company-narrative review | `CompanyIntelService.review` | `company-intel-narrative` |
| F4 value-chain lead decision, conversion, opportunity action | `OpportunityService` | `value-chain-lead-decision`, `opportunity-action`, `opportunity` |
| charge waiver propose / approve / reject (U2 e; proposer ≠ approver, never the RM of record) | decision `ChargesService` | `charge-waiver` (per charge line; the line fingerprint re-read under it) |
| committee meeting cancel / agenda remove / attendance / start / end / minutes draft (U2 f; the secretary) | decision `CommitteeMeetingService` | `committee-meeting` (per meeting; an agenda removal also takes `committee-meeting-item` of its decision) |
| committee minutes confirm (U2 f; the chair, never the secretary, recorded PRESENT, after one re-render before the transaction) | decision `CommitteeMeetingService.confirmMinutes` | `committee-meeting` (per meeting; the status, the chair of record, the latest draft and the stored html's sha256 are re-read under the lock) |
| committee meeting role reassignment (U2 f; a third person holding WORKFLOW_ADVANCE and COMMITTEE_VOTE, never the secretary, the chair or the incoming person, with a reason) | decision `CommitteeMeetingService.reassign` | `committee-meeting` (per meeting; the outgoing holder, the other role and the status are re-read under the lock) |
| Theme P week 4 candidate absorb / dismiss / reopen | `IndividualAbsorptionService` | `individual-absorption`, `individual-role` |
| Theme P week 4 person screening | `IndividualScreeningService` | `individual-screening` |
| person bureau check (U4 e; a named person holding `individual-maintain` and `external-data-fetch`) | counterparty `IndividualBureauService` | `individual-bureau` (the individual's reference, never the ID) |
| AA consent register / pause / resume / revoke (U3 d; a named person holding `aa-consent-manage`) and the sweep's SYSTEM moves | counterparty `AaConsentService` | `aa-consent` (`handle/<provider>\|<handle>` at registration, `ref/<AAC-n>` after) |
| FX proposal approve / reject | limit `FxService` | `fx-proposal`, then the table lock `fx-table` |

`e2e_postgres_profile` races two committee approvers on one PENDING concession (one 200, one 409, one decision event).
Still open: a rating confirm has no "already confirmed" refusal even sequentially, so the lock only orders two
confirms (owner decision §9).

**D3's per-provider call quota is strict (closed 2026-12-07).** The hub RESERVES the call: one short transaction takes
`KeyedLock("external-data-quota", provider|period)`, counts the metered and IN_FLIGHT calls plus the granted overrides,
and writes either the existing QUOTA_EXHAUSTED refusal or this call's row as `IN_FLIGHT`; the provider is called outside
any transaction and the same row takes the outcome (an outcome that was never metered gives its slot back).
`e2e_connector_hub` §5b fires 8 concurrent calls at a quota of 3: exactly 3 reach the provider. A JVM dying mid-call
leaves its IN_FLIGHT row counting until the period rolls over (under-use, never overshoot).

**OCR languages are read before the write (U2 c).** The `OCR_LANGUAGES` read runs before the upload's, the channel intake's and the mail accept's write transaction (`TextExtractionService.ocrLanguagesBeforeStore`). The UDIN relay's SCAN egress decision is still read inside the document store's integrity check, once per document, as the http malware scanner's already is.

## 5. Topology

```
            ┌──────────── gateway (2+, stateless) ────────────┐
            │                                                  │
   service instances (2+ each, stateless except §8)   built-in modules (own stores, §8)
            │  multi-host JDBC: pg-a,pg-b ?targetServerType=primary
   ┌────────┴────────┐  streaming (async, or sync for RPO 0)  ┌──────────────┐
   │ PostgreSQL      │ ─────────────────────────────────────▶ │ hot standby  │
   │ primary         │  WAL archive (≤ 60 s) ─▶ object store  │ (promotable) │
   └─────────────────┘  base backup (daily)  ─▶ object store  └──────────────┘
```

`docker-compose.postgres.yml` (an override of `docker-compose.yml`) is the reference: `pg-primary` (WAL archiving,
`docker/postgres/postgresql.conf`), `pg-replica` (pg_basebackup -R, hot standby), health checks gating the services
on the primary, and every service on the multi-host URL. Production runs the same settings on a managed PostgreSQL /
Patroni cluster (automatic failover, fencing), with pgBackRest or WAL-G shipping WAL and backups to object storage.
`scripts/run-all.sh` stays on SQLite; `HELIX_DB=postgres HELIX_DB_URL=… bash scripts/run-all.sh` runs the local stack
on a cluster you provide (it starts no database).

Health: `/actuator/health` includes the datasource (`db` UP/DOWN); `GET /api/schema/database` names the store, schema,
Flyway line, pool and parity; `GET /api/schema/health` is the entity probe.

## 6. Runbooks

**Backups.** Daily base backup (`pg_basebackup -D <dir> -X stream -c fast`, or pgBackRest `backup --type=full`, plus
incrementals); WAL archived continuously (`archive_mode=on`, `archive_timeout=60`). Keep 35 days of base backups and
the WAL between them; test a restore monthly (below). The archive must be on different storage from the cluster.

**Point-in-time restore** (cluster lost, or a bad write to undo) — proved in the drill [9]:
1. Stop the services (or point them at nothing): a restore is a new timeline.
2. Restore the newest base backup taken BEFORE the target time into an empty data directory.
3. In its `postgresql.conf`: `restore_command = 'cp /archive/%f %p'` (or the backup tool's), `recovery_target_time =
   '<UTC timestamp>'`, `recovery_target_action = 'promote'`; create an empty `recovery.signal`.
4. Start it; PostgreSQL replays the archive to the target and promotes. Verify (`select pg_is_in_recovery()` false,
   the last expected rows present, the next absent).
5. Point `HELIX_DB_URL` at it (or move the DNS name) and start the services; Flyway validates each schema's history.
6. Re-create the standby from the restored node (pg_basebackup -R).

**Failover drill** (node lost) — proved [9]: the primary crashes; `pg_ctl promote -D <standby data>` (Patroni does
this itself); every service's pool evicts its dead connections and the multi-host URL connects to the node that now
accepts writes — no restart, no config change; committed, replicated writes are all present. Then turn the old
primary into a standby of the new one with `pg_rewind` (`wal_log_hints=on` is set for it) or a fresh pg_basebackup.
Run the drill quarterly; record the time from crash to the first successful write (the drill measures it).

**Replica lag** — `select now() - pg_last_xact_replay_timestamp()` on the standby; alert above 60 s.

**Module failover** (a module copy lost; `docs/MODULE-HA.md` §4) — proved on one host by `e2e_module_failover`: the
active copy's process group dies; the standby, waiting on the store's lock, acquires it, appends history epoch N+1,
settles 5 s and starts the module; the front selects it after `rise` passing probes. The callers keep their address and
see 502 / 503 meanwhile (each owning service's fallback applies). A hung active (its health failing, its lock held) is
NOT taken over: the front answers 503 until it is replaced. Name the active copy from the front's status file
(`/tmp/module-front.status`, field `selected`: its host is the copy's service name), then `docker compose -f
docker-compose.yml -f docker-compose.module-ha.yml restart <active>` (or `kill <active>` then `start <active>`): the
standby takes over and the restarted copy returns as the new standby. A copy stopped by `docker kill` or `docker stop`
alone stays stopped (`restart: unless-stopped` restarts only a process that dies inside its container).

## 7. Scheduled jobs and multiple instances

| Job | Service | Interval | Two instances? |
|---|---|---|---|
| lifecycle-outbox retry sweep | decision | 30 s (`helix.decision.lifecycle-outbox.sweep-interval-ms`); its door `POST /decision/api/decisions/lifecycle/outbox/sweep` rides `decision-service-long` (900 s) | SAFE: `ClusterLock` `decision.lifecycle-outbox.sweep` (one sweeps; the other waits, then finds nothing due); each row claimed / marked under a per-row lock |
| lifecycle-outbox retry sweep | origination | 30 s | SAFE: as above (`origination.lifecycle-outbox.sweep`) |
| CBS delivery sweep (Theme Q) | portfolio | 60 s (`helix.portfolio.cbs-delivery.sweep-interval-ms`; not run while no `CBS_ENDPOINT` record, no open row and no `IN_FLIGHT` post exists); run-now rides `portfolio-service-long` (600 s) | SAFE: `ClusterLock.runIfFree` `portfolio-service.cbs-delivery-sweep` — one instance per tick; each row claimed / marked under `cbs-delivery`, with a lease across the post; at most `max-per-pass` (20) posts a pass |
| charge filing sweep (U4 a) | decision | 60 s (`helix.decision.charge-filing.sweep-interval-ms`; not run while nothing is claimable, `IN_FLIGHT`, owed a work item or overdue); run-now rides `decision-service-long` (900 s) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `decision-service.charge-filing-sweep`) — one instance per tick; each filing claimed / marked under `charge-filing`, with a lease across the post; at most `helix.decision.charge-filing.max-per-pass` (20) posts a pass |
| e-sign refresh sweep (U4 b) | decision | 300 s (`helix.esign.refresh-sweep-seconds`); run-now rides `decision-service-long` (900 s) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `decision-service.esign-refresh-sweep`) — one instance per tick; refreshes ACCEPTED / ARTEFACT_QUARANTINED requests, each under its `esign-request` key; refreshes nothing while `ESIGN_POLICY/DEFAULT` is disabled or unreadable |
| MER sweep (Theme J) | decision | cron `0 17 2 * * *` (`helix.mer.scheduled-sweep.cron`; `helix.mer.scheduled-sweep.enabled`); run-now, `POST /decision/api/mer/sweep` and `POST /decision/api/mer/reminders/send` ride `decision-service-long` (900 s) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `decision-service.mer-sweep`); notices idempotent per item and due date, one `MER_RENEWAL` WorkItem per item and cycle (dedupe `mer:<id>:cycle:<n>`) |
| automated-lane QA sampling catch-up (H.5) | decision | cron `0 23 * * * *` (`helix.auto-decision.qa-sweep.cron`; `helix.auto-decision.qa-sweep.enabled`); run-now rides `decision-service-long` (900 s) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `decision-service.auto-decision-qa`); each review item opened under `auto-decision-qa-review` |
| automated-lane drift check (H.5) | decision | cron `0 31 3 * * *` (`helix.auto-decision.drift-sweep.cron`; `helix.auto-decision.drift-sweep.enabled`); run-now rides `decision-service-long` (900 s) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `decision-service.auto-decision-drift`); one alert per metric per window end |
| rating-validity review sweep (Theme J) | risk | cron `0 41 2 * * *` (`helix.risk.rating-review.scheduled-sweep.cron`; `helix.risk.rating-review.scheduled-sweep.enabled`) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `risk-service.rating-review-sweep`); the review items are raised / refreshed idempotently |
| collateral monitoring sweep (Theme J) | origination | cron `0 7 3 * * *` (`helix.origination.collateral-monitoring.scheduled-sweep.cron`; `helix.origination.collateral-monitoring.scheduled-sweep.enabled`) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `origination-service.collateral-monitoring-sweep`); each holding scanned in its own transaction, a failed one retried next pass |
| notification sweep (scheduled dispatch, reminders, scheduled query release) | every service | 60 s (`helix.notify.sweep-interval-ms`) | SAFE: `ClusterLock.runIfFree` `<service>.notification-sweep` — one instance per tick, the other skips it |
| SLA sweep | workflow | cron `0 */5 * * * *` | SAFE: `runIfFree` `workflow.sla-sweep` |
| auto-movement sweep | workflow | cron `0 */5 * * * *` | SAFE: `runIfFree` `workflow.auto-movement-sweep` |
| report schedule sweep (Theme M) | portfolio | cron `0 41 * * * *` (`helix.reports.schedule-sweep.cron`; `helix.reports.schedule-sweep.enabled`); run-now rides `portfolio-service-long` (600 s) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `portfolio-service.report-schedule-sweep`) and, per send, the `report-schedule` KeyedLock + unique index above |
| individual ID-expiry sweep (Theme P week 4) | counterparty | cron `0 23 4 * * *` (`helix.counterparty.individuals.id-expiry-sweep.cron`); OFF in effect until the policy's `idExpiryReminders` block is set | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `counterparty-service.individual-id-expiry-sweep`) and the notice row's unique `event\|subject\|dedupe` key |
| AA consent sweep (U3 d) | counterparty | cron `0 37 3 * * *` (`helix.counterparty.aa-consent-sweep.cron`) | SAFE: `ScheduledSweepRunner` (`ClusterLock.runIfFree` `counterparty-service.aa-consent-sweep`); each consent moved under its `aa-consent` `ref/` key, idempotently (a terminal consent gets no second event) |
| RATING_PD_MAP coverage scan | risk | once at startup | SAFE: read-only; each instance reports its own scan |
| PD calibration / DoA matrix health | config | once at startup | SAFE: read-only warnings |
| seeders and backfills | config, counterparty | at startup | SAFE: `StartupSerialiser` (`<service>.startup`) |
| cache invalidation bus listener (Theme S F4) | every data service, PostgreSQL only | continuous (one daemon thread, `helix.cache.invalidation.bus`) | SAFE: one per JVM by design, on its own non-pooled connection (`application_name` `helix-cache-bus:<service>`); it only invalidates caches, never writes; a received notice runs that cache's own invalidate, and after every (re)LISTEN it EXPIRES every registered cache once, never drops it (the next read refreshes; a refresh that fails serves the last copy exactly as a lapsed TTL does, so a reconnect during a config-service outage never fails a disabled AI capability open, refuses a known actor or loses a held template); a lost connection reconnects with backoff (WARN), and the backoff is reset only once the new connection has answered its first probe |
| EOD batch | limit | on demand (API) | SAFE: one `lockAll` over EVERY `limit-tree` key (ENG-04) — it waits for in-flight writes on any tree and single-tree writes wait for it; one global order, so it never deadlocks with them; a tree created after its key projection joins the next run |
| escalation sweeps, CRILC, exports | decision, portfolio | on demand (API) | SAFE: idempotent per day under the export keys |

## 8. What is NOT HA yet

* ~~limit-service's FX table is in JVM memory~~ — **persisted (2026-12-07, limit V2.102 on both lines)**: `fx_rates`
  (one row per currency with its provenance), `fx_rate_proposals` (the maker-checker moves), `fx_day_anchors`. Every
  read queries the table (no cache); the seed is written only into an empty table, under `StartupSerialiser`; approve /
  reject lock the proposal and the table. `e2e_fx_persistence` restarts limit-service over its data. Between the web
  server starting and the seed running on a FIRST boot, a rate read returns the 1.0 default: put the health check
  behind the FX read (as the suite does) before routing traffic to a brand-new database.
* **Caches and other in-JVM state** (Theme S F6). Every piece of state a service holds in its JVM, and why it is safe
  (or not) with two or more instances. Verdicts: **SAFE** (correct with any number of instances), **BUS** (an
  invalidate on one instance reaches every instance of the service through the cluster cache-invalidation bus on
  PostgreSQL, F4; on SQLite there is one instance), **TTL-BOUNDED** (another instance can serve the previous value for
  at most the TTL after a governed change), **SINGLE-INSTANCE-GUARDED** (one instance by construction and refused
  otherwise), **KNOWN GAP** (wrong behind two instances today; follow-up named).

  | State | Class | TTL property (default) | Invalidate path | Verdict |
  |---|---|---|---|---|
  | ACTOR_ROLE directory (roles, principal kind, posture) | helix-common `ActorDirectory` | `helix.rbac.cache-ttl-seconds` (5 s); posture `helix.rbac.posture-cache-ttl-seconds` (5 s) | `POST /api/governance/rbac/cache/invalidate` (cache `rbac`) | BUS (TTL-BOUNDED if a notice is lost: the listener expires every cache on reconnect, keeping the last copy) |
  | AI_GOVERNANCE capability controls | helix-common `AiGovernanceClient` | `helix.ai-governance.cache-ttl-seconds` (5 s) | `POST /api/governance/ai/cache/invalidate` (`ai-governance`) | BUS |
  | FACILITY_TYPE_REGISTRY vocabulary | helix-common `FacilityTypeResolver` | `helix.facility-types.cache-ttl-seconds` (60 s) | `POST /api/facility-types/cache/invalidate` (`facility-types`) | BUS |
  | LLM_CONFIG overlay + LLM_EGRESS_ALLOWLIST approvals | helix-common `LlmConfigClient`, `LlmEgressPolicy` | `helix.llm.config-cache-ttl-ms` (10 s) | `POST /api/governance/llm/cache/invalidate` (`llm-config`) | BUS |
  | EMAIL_TEMPLATE / NOTIFICATION_ROUTE | helix-common `NotificationTemplateResolver` | `helix.notify.cache-ttl-seconds` (10 s) | `POST /api/notifications/template-cache/invalidate` (`notification-templates`) | BUS |
  | notice masters, notification contacts | helix-common `NoticeMasterReader`, `NotificationContactResolver` | `helix.notify.cache-ttl-seconds` (10 s) | none | TTL-BOUNDED |
  | NOMENCLATURE | helix-common `Nomenclature` | `helix.nomenclature.cache-ttl-seconds` (5 s) | none | TTL-BOUNDED |
  | FIELD_POLICY | helix-common `FieldPolicyService` | `helix.fieldpolicy.cache-ttl-seconds` (5 s) | none | TTL-BOUNDED |
  | field access rules | helix-common `FieldAccessService` | `helix.fieldaccess.cache-ttl-seconds` (5 s) | none | TTL-BOUNDED |
  | validation rules | helix-common `ConfigValidator` | `helix.validation.cache-ttl-seconds` (5 s) | none | TTL-BOUNDED |
  | LOGIN_POLICY step-up list | helix-common `StepUpGuard` | `helix.auth.step-up.policy-ttl-seconds` (15 s) | none | TTL-BOUNDED |
  | DOCUMENT_VALIDITY_RULE | helix-common `ValidityRules` | `helix.dms.validity.cache-ttl-ms` (15 s) | none | TTL-BOUNDED |
  | RATING_SYSTEM_OF_RECORD mode | risk `RatingSystemModes` | `helix.risk.internal-rating.mode-cache-ms` (3 s) | none | TTL-BOUNDED |
  | rating-modifier / scoring-approval policies | risk `RatingModifierPolicyClient`, `ScoringApprovalPolicyClient` | `helix.rating-modifier.cache-ttl-seconds`, `helix.scoring-approval.cache-ttl-seconds` (5 s) | none | TTL-BOUNDED |
  | master listings | origination `OriginationMasterClient` | 60 s (constant) | `POST /api/collateral-journey/config/refresh` — THIS instance only (not on the bus) | TTL-BOUNDED |
  | TRANSLATION_GLOSSARY | origination `CrossLingualService` | 5 s (constant) | none | TTL-BOUNDED |
  | pinned PD packs (by id, by code + version) | risk `PinnedPdPackResolver` | none | none needed | SAFE: a signed pack version is immutable |
  | the revocation list | gateway `RevocationCache` | `helix.auth.revocation.*` (polled) | none needed | SAFE: each instance polls config-service; under ENFORCED a list older than `max-staleness-seconds` is 503 `REVOCATION_LIST_STALE` |
  | rate-limit and token-endpoint buckets | gateway `RateLimitFilter`, `GatewayTokenController` | none | none | SAFE as load shedding, PER INSTANCE: the effective limit is the configured limit × the instance count; the load balancer's WAF rate rule is the cluster-wide one |
  | the channel decision's per-application gate | decision `ChannelDecisionService` | none | none | SAFE (per instance, see the bullet below) |
  | deployment defaults (`helix.deployment.*`, U2 b) | helix-common `DeploymentDefaults` | none: per-JVM boot state, bound once by the environment post-processor and immutable after | none needed | SAFE when every instance of every service carries identical `HELIX_DEPLOYMENT_*` values; checked by the pre-flight read of `GET /<svc>/api/platform/deployment-defaults` on each instance (`docs/DEPLOYMENT-DEFAULTS.md`) |
  | lock bookkeeping, sweep counters, HTTP client registry, prompt-fence patterns, image-metadata patterns (U5 f) | helix-common `ClusterLock`, `ScheduledSweepRunner`, `HelixRestClients`, `PromptFence`, `ImageMetadataReader` (its compiled XMP patterns, built once per property name from constants) | none | none | SAFE: per-JVM bookkeeping of a cluster-wide mechanism, or immutable |
  | test-only switches (notice failure arming, Sharia opinion pause, commodity purchase pause, cassette store) | helix-common `LifecycleNoticeService`, decision `ShariaOpinionTestPause`, decision `CommodityPurchaseTestPause`, helix-common `CassetteStore` | none | none | SAFE: off unless a suite's private boot sets them; never set in a deployment (`deploy/aws` lint C8) |
  | a prepared protected-export copy | helix-common `ProtectedExportService` | `helix.dms.protected-export.ttl-seconds` (600 s) | none | KNOWN GAP: the prepared copy is in one JVM, so its GET can land on another instance and 404; the per-person / per-instance caps are per instance. Follow-up: a per-service store (migrations `.320` on both lines) |
  | the built-in CAPTCHA key and spent answers | helix-common `BuiltinCaptchaVerifier` | `helix.portal.captcha.ttl-seconds` (600 s) | none | KNOWN GAP: a per-process key, so a challenge issued by one instance fails on another, and the spent-answer set is per instance. The bank's own application page (U3 a) adds no in-JVM state and reuses it: with more than one origination instance, a challenge must be answered on the instance that issued it (`CAPTCHA_NOT_ISSUED_HERE` otherwise), or the bank plugs in its own `CaptchaVerifier`. Shipped `none`; the same follow-up as above |
  | the built-in modules' SQLite stores | FinExtract, AI CAM, Auto-scoring | none | none | SINGLE-INSTANCE-GUARDED (one writer; a standby copy waits on the lock): one task (`deploy/aws` D5) and `docker/module_single_writer.py` refuses a second writer on the store in the single mode (exit 75 `MODULE_STORE_HELD`; a lock error that is not contention exits 71 `MODULE_STORE_LOCK_UNSUPPORTED`, F5). Hot standby on one host: the guard's standby mode behind `docker/module_front.py` (`docker-compose.module-ha.yml`, `docs/MODULE-HA.md`), still one writer under one lock |
  | Auto-scoring's write lock (batch 4: a request body is read before it is taken) | `modules/autoscoring/api/server.py` `_write_lock` (one `threading.Lock` in the module's one process) | none | none | SINGLE-INSTANCE-GUARDED: it serialises the module's writes only because the guard lets one process write the store (a standby copy has not started the module). Every handler reads its request body before taking it, and a refused body (413, 400 `short_body` / `bad_json` / `bad_length`) stores nothing, so a caller that stalls or trickles a body, through the front or not, holds no other write behind it (`modules/autoscoring/tests/test_intake.py` `OverHttp`, documents and financials) |
  | the module HA front's probe results, selected copy, two-serving latch and in-flight count (U5 a) | `docker/module_front.py` (one Python process per module, only with `docker-compose.module-ha.yml`) | a probe every `--interval` (2 s); `--rise` (2) / `--fall` (2), FinExtract's `--fall` 5 | none: rebuilt from the probes when the front restarts; published to `--status-file` | SAFE: one front per module, and the one-writer rule is the guard's store lock, never the front's state. A standby does not listen, so a front can only ever reach the copy that holds the lock; the latch and the `--max-connections` count are per front |

* **Documents on the filesystem store** (`HELIX_DATA_DIR`) are per instance: run more than one instance only with the
  S3 store (`helix.dms.store=s3`) or a shared volume. The recorded-provider cassette directory is test-only.
* **The built-in modules** keep their own SQLite stores (SQLAlchemy URLs) and are not covered by G1. Per module:

  | Module | State | Instances | Recovery | While it is down, the owning service… |
  |---|---|---|---|---|
  | FinExtract (:8091) | its own SQLite store (extractions, statements) on its volume | 1 writer (+1 standby with `docker-compose.module-ha.yml`) | EFS backup / restore of the volume (AWS); RTO / RPO **Not stated** until measured | origination offers the labelled Doc Intelligence fallback; nothing is adopted from FinExtract and no figure is invented |
  | AI CAM (:8092) and its ten internal services (8101-8110, inside its container) | its own SQLite stores (memos, narratives, templates) on its volume | 1 container (+1 standby container with `docker-compose.module-ha.yml`; its takeover not proven by a drill) | EFS backup / restore of the volume; RTO / RPO **Not stated** until measured | decision-service answers 502 naming AI CAM; no memo, narrative or export is drafted in its place |
  | Auto-scoring (:8093) | its own SQLite store (models, revisions) on its volume | 1 writer (+1 standby with `docker-compose.module-ha.yml`) | EFS backup / restore of the volume; RTO / RPO **Not stated** until measured | risk answers the qualitative questions with the BUILT_IN heuristic, labelled; the PD calibration import is 502 naming the hand-authored RATING_PD_MAP path |

  More than one instance of a module needs its own store moved to a shared database first; that is not built.
  Every module image starts under `docker/module_single_writer.py` (F5): it holds an exclusive lock on the store's
  `.helix-single-writer.lock` for the life of the module and execs the module as the same process; in the single mode,
  a second instance on the same store waits 180 s (a crashed task's lock lease), then exits 75 with `MODULE_STORE_HELD` without starting.
  Only a held lock (EACCES / EAGAIN) is waited for: any other lock error (ENOLCK: no lock manager; EINVAL / EOPNOTSUPP:
  a file system without POSIX locks; EIO) exits 71 at once with `MODULE_STORE_LOCK_UNSUPPORTED` naming the error, and
  the module does not start either; the store belongs on a file system that serves POSIX locks.
  Whether EFS honours that lock across hosts is not proven here (owner question).
  A standby copy (`HELIX_SINGLE_WRITER_MODE=standby`) waits on the same lock with no deadline and starts the module
  only once it holds it; the health-gated front (`docker/module_front.py`) keeps the callers' address and forwards to
  the one healthy copy, refusing when none or two answer. This is proven for Auto-scoring and FinExtract on one host
  and a local file system, against process death (`e2e_module_failover`); AI CAM's takeover is not proven (its drill
  was cut). The images, `deploy/aws` and `deploy/k8s` stay single.
* **Lock granularity**: the limit ledger is partitioned by tree, obligor, reference and country cap (ENG-04, §4):
  different trees of different obligors run in parallel. What still serialises: every draw on one tree (its root is one
  balance), every draw of one obligor across its trees (the single-name check reads the obligor's root), every draw
  under one CAPPED country (one counter row), and the EOD batch against every tree write while it runs (it locks the
  whole book; run it off-peak). EOD holds one transaction-scoped advisory lock PER TREE, and PostgreSQL's shared lock
  table holds about `max_locks_per_transaction` (default 64) × `max_connections` entries: a book with more trees than
  that fails the EOD with "out of shared memory". Size `max_locks_per_transaction` to the tree count (e.g. 256 ×
  100 connections ≈ 25 600 trees) before the book grows past it; batching EOD per tree range is the follow-up if that is
  not enough. Ownership transfers and rule-pack / master-record writes are one lock each per
  service. Correct, and enough for human-rate acts.
* **Fairness across instances**: `ClusterLock` is fair within a JVM; across instances the database grants the waiter
  that polls first (bounded waits keep it live).
* **The channel decision's per-application gate is per instance** (H.7 review fixes a-channelsecurity-2 / a-r2-4): a
  deliberate exception to "never a bare `ReentrantLock`", because it is load shedding, not an invariant. Behind two
  instances one deal can have one lane run in flight per instance; the cluster-wide credit-route lock serialises them
  and the second finds the decision of record under it (the route refuses a decided deal, or the lane hands back the
  decision it made, answered `replayed`), so the deal still gets one decision. What is per instance is
  only how many of an outside client's requests reach the route lock at once (at most one per deal per instance).
* **The residual human gates** listed at the end of §4.
* **Moving an existing SQLite deployment** to PostgreSQL needs a data copy (table by table, ids kept, identity
  sequences reset with `setval(pg_get_serial_sequence(…), max(id))`); no tool for it is built.

## 9. Owner decisions

1. Synchronous replication (RPO 0 against the loss of the primary host, slower commits, a second standby so a standby
   outage does not block writes) or asynchronous (RPO = seconds) — the reference config is asynchronous.
2. ~~Persist limit-service's FX table~~ — done 2026-12-07 (§8).
3. ~~Guard the residual human gates of §4~~ — done 2026-12-07 (§4). Remaining: should a second confirm of an
   already-confirmed rating be refused (409) rather than recorded? Today it is recorded, sequentially and concurrently.
4. A SQLite → PostgreSQL data-copy tool for existing deployments, or "PostgreSQL from day one" only.
5. A role per service in production (schema-scoped grants) versus the single application role of the reference.
