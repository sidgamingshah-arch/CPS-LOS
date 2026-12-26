# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> **Pull-request policy (repo owner authorization, 2026-07-27):** Claude MAY open pull requests
> for completed, regression-green work on its designated branch **without asking each time** — one
> PR per delivered round, base `main`. A merged PR is finished; follow-up work opens a NEW PR
> rather than reusing it.

Helix is **governed AI for wholesale credit** — an AI-first wholesale loan origination & lifecycle
platform. Java 25 / Spring Boot microservices (9 of them), SQLite-per-service, React + Vite + TS
frontend behind a Spring Cloud Gateway. The product thesis is the spine of every design decision:

> **AI where it helps. Humans where regulation demands. Deterministic figures throughout.**

That triad shows on the outputs themselves, never as slogans in the chrome (the app runs inside a bank,
it is not a pitch — `docs/NAV-REDESIGN.md` §2.4): the AI-ADVISORY ↔ AUTHORITATIVE-UNCHANGED split on Risk
Lab, the PRICING-OF-RECORD-PRESERVED tag on Pricing Lab, provenance badges on AI-drafted output and AI→Human
flow badges on the suggest-confirm screens. The shell has no topbar triad, promise strip, tagline or dark
banner header. See `README.md`, `docs/ARCHITECTURE.md`, `docs/FEATURE-COVERAGE.md`,
`docs/INTEGRATIONS.md`. Pitch artefacts live in `docs/` (see "Pitch & demo assets" below).

## Build · run · test

```bash
mvn -DskipTests package                 # build all jars (~10 modules under one reactor)
bash scripts/run-all.sh                 # start every service; health-gated on 8080-8088
python3 scripts/e2e_smoke.py            # full lifecycle, 550 assertions through the gateway
python3 scripts/e2e_100_obligors.py     # 100-obligor distributed book stress test (~60s)
python3 scripts/e2e_postgres_profile.py # G1: private PostgreSQL 16 cluster + stack, concurrency, HA / DR drills (~20 min)
python3 scripts/check_migration_parity.py   # G1: every SQLite migration has its PostgreSQL twin (static, seconds)
bash scripts/stop-all.sh                # stop
cd frontend && npm install && npm run dev   # UI on :5173, talks to gateway :8080
docker compose up --build               # full stack (UI :5173, gateway :8080)
```

Build a single service: `mvn -q -pl <service> -am package -DskipTests` (e.g. `-pl limit-service`).

**A change confined to `helix-common/` needs `clean`.** `mvn -DskipTests package` will NOT put it into
the running services: each service's own sources are unchanged, so `spring-boot:repackage` treats its
fat jar as up to date and keeps the helix-common it embedded on a previous build. The build reports
success, the stack boots, and every service quietly runs the OLD shared library — which, since
helix-common owns audit, notify, ingest, export, governance, RBAC, workflow, formula and taxonomy,
can invalidate a whole regression run without a single error message. Use
`mvn -DskipTests clean package` whenever the diff touches `helix-common/`. To check what is actually
deployed:

```bash
unzip -p <svc>/target/<svc>.jar BOOT-INF/lib/helix-common-0.1.0.jar > /tmp/hc.jar
# Extract to a FILE. Piping a class to `javap -p /dev/stdin` prints NOTHING here, so the check
# reads as "my change was not deployed" exactly when it WAS — the opposite of the conclusion this
# recipe exists to let you draw safely.
mkdir -p /tmp/hcx && (cd /tmp/hcx && unzip -o -q /tmp/hc.jar 'com/helix/common/<pkg>/<Class>.class' \
  && javap -p com/helix/common/<pkg>/<Class>.class | grep <yourMethod>)
```
Run one in isolation: `SERVER_PORT=8088 java -jar limit-service/target/limit-service.jar`.

E2E tests are a single Python driver — there's no JUnit test runner today. To narrow it,
edit `scripts/e2e_smoke.py` and comment out the sections you don't need (each block is
prefixed with `print("== N. ..."`); the script bails out on the first hard error from `call()`,
so individual asserts are reached by removing earlier blocks. **The e2e is the safety
contract** — it asserts the governance invariants directly (advisory overlays never
move the authoritative rating / pricing; confirmed AI suggestions lock; SoD blocks on
maker-checker; etc.). When you add a new module, add a section to keep this contract.

## Services and routes (gateway :8080 strips the first segment)

| Service | Port | Gateway prefix | Owns |
|---|---|---|---|
| config-service | 8081 | `/config` | Jurisdiction profiles + versioned rule packs; **generic Master-Data engine** (`/api/masters/{type}`) with maker-checker + bulk; **governed PD calibration import** `/api/rulepacks/import/autoscoring` (an Auto-scoring PUBLISHED revision, pulled server-side from :8093, lands as an INACTIVE, UNSIGNED RATING_PD_MAP draft with its calibration provenance; `PdCalibrationValidator` runs on every RATING_PD_MAP draft at draft time and again at sign-off; the module down is a 502 naming the hand-authored path) |
| counterparty-service | 8082 | `/counterparty` | KYC/CDD/UBO/screening + **credit-initiation lifecycle** `/api/initiation` (prospect→obligor, dedup, negative check, source-system check façade, **RM ownership + reassignment** `/api/initiation/ownership/*` (ASSIGN by the owner · CLAIM decided by the owner or an RM head, never the claimer · REASSIGN / book reassignment by `RM_HEAD` with a reason, accepted by the receiving RM; the RM of record is who may withdraw the counterparty's deals), groups, **AI group identification** `POST /counterparties/{id}/group/suggest` — advisory parent-group + sibling fuzzy match, human still tags), and the **external data connector hub** `/api/external-data/**` (roadmap D3: every call to an MCA / CIBIL / CRILC / GSTN / Account Aggregator / litigation / rating / news provider, under the governed `EXTERNAL_DATA_PROVIDER` registry and `EXTERNAL_DATA_ROUTING` fallback order; MCA, CIBIL, CRILC, litigation, ratings and news land here, GSTN / AA are handed to origination; the call log, quota / cost, freshness and the per-counterparty panel), and the **data-protection hub** `/api/privacy` (G3, DPDP Act 2023: overview of the governed purposes / consents / retention rules / legal holds and every service's personal-data inventory; retention sweeps — a dry run until a person other than the requester approves, each service re-checking every row; the data-subject request register with a read-only export across services and an erasure refused with the reason under a retention obligation; the PII masking policy per reader) |
| origination-service | 8083 | `/origination` | Applications, document classification, financial spreading with provenance, **structure / financials lock verdict** `GET /api/applications/{ref}/locks` (the write guards' own rule, one owner), **proposed facilities + sublimits + interchangeability**, collaterals, **specialised deal structures** (`/api/applications/{ref}/structure` — group / joint / dual-obligor / syndication / FI ICR / copy-from), **GenAI document intelligence** (`/api/doc-intel` — extract / confirm / normalise / translate / checks), **FinExtract adoption** (`/api/applications/{ref}/fin-extract` — the built-in FinExtract module on :8091 extracts the statement; CPS keeps a hashed advisory snapshot; a named human adopts it as ONE batch on a chosen basis, drafting an unconfirmed spread whose adopter cannot confirm it; Doc Intelligence is the labelled offline fallback), **collateral intelligence** (`/api/collateral-intel` — type-aware extraction per PROPERTY/VEHICLE/INSURANCE/TITLE/BOND/PG with missing-mandatory list, LTV-driven revaluation alerts with human apply-gate, and charge-Excel CSV export), **GSTN / Account Aggregator data** `/api/external-data/**` (D3: landed from the hub beside the spread), and **third-party report intelligence** `/api/applications/{ref}/third-party-reports/**` + `/api/third-party-reports/**` (E2: findings with page anchors from valuation / legal-title / stock-audit / inspection / LIE / other-lender sanction reports, cross-report comparisons and triangulation quoting both sides, confirm / reject by a person other than the analyst, the observation tracker, the multiple-banking record), **cross-lingual document AI** (E3: `/api/doc-intel/documents/{id}/pages` — per-page / per-block language and tables kept as rows and cells; `/translations` — a side-by-side, glossary-governed, deterministically-scored machine translation, original only with no model, verified by a person other than the requester; `/api/applications/{ref}/documents/corpus` — the read the Q&A retrieves over), and **channel application intake** `/api/intake/**` (Theme I: a sales channel's API client delivers a `helix.intake/1` envelope; the bank adopts the prospect; the channel reads statuses only) |
| risk-service | 8084 | `/risk` | Scorecard rating (PD/LGD/EAD, notch-limited overrides), capital projection for RAROC, RAROC pricing, **advisory overlays** (`/api/risk/{ref}/rag`, `/macro-impact`), **pricing optimiser + concession-approval sub-workflow** (`/pricing/optimise`, `/pricing/exception`), **Auto-scoring answers** behind `POST /api/risk/{ref}/model/suggest` (the built-in Auto-scoring module on :8093 answers the qualitative questions a governed `AUTOSCORING_MAP` names, with verified citations; CPS keeps a hashed advisory snapshot; every other question is the built-in heuristic labelled BUILT_IN; adoption is a named human and the adopter cannot confirm), **calibration pins** (every rating stores the PD / LGD / scorecard pack code + version, model key + version and calibration source it was rated under; overrides and modifiers remap through the PINNED pack, never the currently active one) and the **Calibration Impact Preview** `GET /api/risk/calibration/preview?packCode=&version=` (read-only; the model-risk signer records it before a RATING_PD_MAP can activate), and the **facility assessment engines** `/api/assessments/{ref}` (Theme B1–B3: `preview` · `run` · `versions/{n}` · `versions/{n}/confirm` · `of-record`; one deterministic engine under the governed `ASSESSMENT_METHOD` pack — turnover, MPBF I / II, cash budget, the bank's cash-flow formula, packing credit, bill discounting, vendor / dealer, LC, BG, SBLC, term-loan DSCR with schedule options and stress — every run an append-only version pinned to its pack), and the **internal-rating-system adapter** (roadmap D1, `ExternalRatingController`: the bank's own rating system as the rating OF RECORD when the jurisdiction's `RATING_SYSTEM_OF_RECORD` says EXTERNAL_OF_RECORD — readiness against the governed `INTERNAL_RATING_FIELD_MAP`, the mapped outbound request with its request / response log, the grade ingested idempotently, maker-checker override / fallback, grade migration; `GET /api/risk/{ref}/rating-of-record`). All AI / overlay paths are advisory; the authoritative `PricingResult` is never mutated |
| decision-service | 8085 | `/decision` | DoA approval, **case view** `GET /api/case/{ref}` (one read-only, fail-soft aggregation of the case state's facts), **client planning template** `/api/cpt` (AI-drafted, RM-confirmed: client overview · exposure rollup · cross-sell whitespace · 3-scenario wallet sizing · industry headwinds/tailwinds · completeness nudges; deterministic figures quoted verbatim), covenants + **tracking workflow** (`/api/covenants/tracking`) + **covenant intelligence** `/api/covenants/intel` (AI extraction of covenant defs/thresholds from CP free text → human-confirm materialises a real covenant; compliance-certificate assessment with taxonomy-mismatch + deterministic-recompute disagreement detection), credit proposal, **CAD** `/api/cad` (checklist from master, 2-level waiver/deviation, limit-release trigger), **MER** `/api/mer` (deferred docs, renewals, reminders, escalation sweep, DMS feed), **document generation** `/api/docs` (DOC_TEMPLATE / TNC clauses + clause surgery + human-confirm lock), **AI narrative commentary** `/api/commentary` (grounded section drafters, advisory), **group decisioning** `/api/decisions/groups/{ref}` (advisory rollup insights + combined credit proposal across every member, member figures unchanged), **AI CAM memo narrative** `/api/aicam/**` (Theme A: AI CAM drafts the narrative around CPS's figures package, sent with the deal's origination documents and its request type / relationship / industry — derived from origination data or sent empty with the reason, never invented; `proceed_with_gaps` is false by default (master `AICAM_MEMO_POLICY`), so missing required documents are a `NEEDS_INFORMATION` memo with prompts until a named person proceeds with a reason; a section failing a grounding / numeric / policy check imports `HELD` and is released (reason, releaser ≠ approver) or rewritten by a named person; an edit needs a reason and appends a MANUAL version (`aicam_narrative_versions`, the AI draft kept as v1, written to AI CAM too) with a word redline `/narratives/{id}/redline`; evidence with page / paragraph anchors `/narratives/{id}/evidence` and the document viewer; AI CAM's Word / PDF export `/applications/{ref}/memos/{id}/export.docx|pdf`, refused while a section is HELD), and the **memo template studio** `/api/aicam/studio/**` (AI CAM's templates / prompts / code lists, versions, diff, impact, submit / approve / reject / retire / rollback; writes need a person holding `memo-template-govern`, maker ≠ approver checked before the module's own), and the **policy and circular library** `/api/policy-library/**` (F1: versioned policies / circulars uploaded by a person holding `policy-library-govern` and published or rejected by a DIFFERENT one, earlier versions SUPERSEDED and kept, in force until the day before; `POST /ask` answers only from published, in-force documents — BM25 over page / section passages, the model (`policy-answer`) sees them fenced, every sentence must cite a retrieved passage and every figure be in it or the answer ABSTAINS, `provider: none` = the ranked passages with citations; `GET /policy-items` links AI CAM's testable policy items to the circulars they cite), the **decision memory** `/api/decision-memory/**` (F2: a derived index of past decisions, amendments and closures with the proposal version of record, conditions, deviations, covenants and memo narratives; `search` with filters + BM25, `entries/{key}`, `related` (group / promoter / UBO / guarantor / collateral), `precedents/{ref}` (the unchanged deterministic precedent retrieval, split approved / declined with the reasons recorded), deterministic `analytics` and its cited `analytics/narrative`, cited `ask` (`decision-memory-answer`) — all within the reader's scope: `decision-memory-bankwide` or `-own-book`), **company and industry intelligence** `/api/company-intel/**` (F3: a counterparty profile and a sector view assembled from the owners' reads, NOT_STATED where Helix holds nothing; a cited, advisory narrative (`company-intel`) reviewed by someone other than its requester), and **book next-best-action** `/api/opportunities/**` (F4: the RM's book scored on the governed `OPPORTUNITY_SCORING` master with every factor explained; TAKEN / DISMISSED with a reason, verified conversions, value-chain leads only when the policy allows them; never contacts anyone), and **questions across a deal's documents** `/api/deal-documents/{ref}/ask` (E3: BM25 over every block and machine translation of the deal's documents, `CitedAnswerCheck` — cited to document, page and block, or abstained), and **channel instant decisions** `/api/channel-decisions/{ref}` (H.7: the automated lane only, the channel shown only what the applicant would be told) |
| portfolio-service | 8086 | `/portfolio` | ECL/IRAC, EWS, concentration, stress, **RAROC actual/projected tracking**, MIS incl. Customer-360 + Portfolio-360, **CAP** `/api/cap`, **downstream canonical export feeds** `/api/exports` (ERM / Finance-GL / CPR — idempotent ExportBatch per as-of day), **core-banking account conduct** `/api/portfolio/conduct` (roadmap D2: governed `ACCOUNT_CONDUCT_METRIC` values per obligor / account / period through the canonical ingest; the per-obligor read; EWS_TRIGGER records naming a `conductMetric` raise `CONDUCT_*` signals; the memo's `cps.account_conduct` section), **core-banking write-back** `/api/exports/collateral` + `/api/cbs/**` (Theme Q: the CBS delivery outbox, coverage, requeue, the asynchronous acknowledgement) and the **Staging Impact Preview** `/api/provisioning/staging/preview` |
| copilot-service | 8087 | `/copilot` | Persona-scoped, grounded, non-binding conversational copilot (read-only fan-out) |
| limit-service | 8088 | `/limits` | Multi-level limit tree (built from deal facilities/sublimits), fungibility roll-up, exposure norms, product-processor View/Validation/Utilisation APIs (UTILISE/RELEASE/RESERVE/REVERSAL, override, freeze), **exposure-norm evaluation** `POST /api/limits/norms/evaluate` (B4: read-only, deterministic; routing escalates on a breach), country + department limits, FI transaction workflow, **EOD batch** `/api/limits/eod` (FX refresh + sanctioned-amount revaluation + utilisation reconciliation, idempotent run history) |
| gateway-service | 8080 | — | Spring Cloud Gateway; strips first path segment |

`helix-common/` is a shared library (not a service): canonical `Enums`, append-only `AuditEvent`,
JSON attribute converters, web cross-cutting, **canonical connector ingestion** contracts in
`com.helix.common.ingest` (Envelope / Provenance / Connector / IngestionGuard), and the
**symmetric outbound export contract** in `com.helix.common.export` (DownstreamSystem enum +
typed `Export.Envelope` / `ErmRiskRecord` / `FinanceProvisionEntry` / `CprPortfolioLine`).
Every service that includes helix-common automatically exposes `/api/audit` and `/api/audit/subject`, `/api/data-protection` (G3: inventory, subject rows, retention dry run, erasure assessment, the hub-only executor, the act log), the DMS
`/api/documents` and its **document integrity** reads (`com.helix.common.dms.integrity`, E1: `/api/documents/{id}/integrity`,
`/api/documents/integrity?subjectRef=|ids=`, `/gaps`, `/providers`, `/findings/{id}/disposition`, `/{id}/watermarked`).

## Architecture in one paragraph

A new regime is **overlay data, never a code branch**. `config-service` owns two things —
**versioned, dual-signed rule packs** (capital, ECRA, PD/LGD, provisioning, DoA, limits,
pricing, workflow definitions) and the **generic Master-Data engine** behind every "X Master"
in the platform (dedup rules, negative list, covenant library, facility/collateral masters,
RAROC masters, EWS triggers, email templates, checklists, doc templates, T&C, …) with
maker-checker + bulk upsert + SoD. All downstream engines fetch packs/masters at runtime; the
rating, capital, ECL, and pricing paths are **deterministic** (no GenAI in the figure path).
AI sits at the boundaries — document classification + extraction, screening rationale, narrative
drafting, language normalisation, translation, RAG scoring, macro overlays, pricing optimisation,
document generation, copilot — with explicit autonomy levels (`[A] / [C] / [D]`) and **never
produces credit-consequential figures or decisions**; the e2e asserts this directly (the
authoritative grade/pricing/PD are byte-identical before/after running the overlays). Inter-service
reads use Spring `RestClient` with graceful fallback to conservative built-in packs when
config-service is unreachable. Every write action takes an `X-Actor` header that is persisted in
each service's append-only `audit_events` table; the trail records actorType ∈ {HUMAN, AI, SYSTEM}.

The credit lifecycle is one spine: `counterparty-service` initiates → `origination-service`
captures facilities/sublimits/collateral + spreads with cell-level provenance + sets specialised
deal structure + runs doc-intel → `risk-service` rates + projects capital + recommends RAROC
pricing (+ advisory RAG/macro overlays + goal-seek optimiser + concession approvals) →
`decision-service` routes per DoA, captures the named-human decision, generates the credit
proposal + AI commentary, runs the CAD checklist + limit-release trigger, the covenant tracking
workflow, the MER register, and document generation with clause surgery + confirm-lock →
`limit-service` builds the limit tree from the deal, exposes the product-processor APIs, and
runs the EOD revaluation + ledger reconciliation → `portfolio-service` books exposure, runs
ECL/IRAC, tracks projected-vs-actual RAROC, the EWS agent, the Customer-360 / Portfolio-360
aggregations, the CAP workflow, and emits the canonical outbound feeds to ERM / Finance-GL / CPR.

## Conventions and footguns

- **SQLite by default, a PostgreSQL profile beside it** (G1, `docs/DEPLOYMENT-HA-DR.md`). By default each service
  runs on its SQLite file in `$HELIX_DATA_DIR` (default `./data`), dialect
  `org.hibernate.community.dialect.SQLiteDialect`, **Hikari pool size 1** (SQLite is
  single-writer). The audit `AuditService` therefore **joins the caller's transaction** —
  do NOT use `@Transactional(REQUIRES_NEW)`, it deadlocks the one-connection pool. `HELIX_DB=postgres` (helix-common
  `DatabaseProfileEnvironmentPostProcessor`; any value but `sqlite` / `postgres` refuses to boot) activates the
  `postgres` profile: each service's `application-postgres.yml` imports helix-common `helix-db-postgres.yml` (URL / user
  / password from `HELIX_DB_URL` / `HELIX_DB_USER` / `HELIX_DB_PASSWORD`, a multi-host URL for failover, pool
  `HELIX_DB_POOL_SIZE` default 10, `HelixPostgreSQLDialect` — `@Lob` strings as text, NULL sorted smallest as on SQLite),
  ONE database `helix` (C collation) with ONE schema per service (limit-service's is `limits`: LIMIT is reserved).
  `GET /<svc>/api/schema/database` names the store; `/api/schema/entity-columns` lists every mapped column.
  `scripts/run-all.sh` stays on SQLite; `docker-compose.postgres.yml` is the primary + streaming-replica reference.
- **A check-then-act is serialised by the single SQLite writer; on PostgreSQL it needs a database guarantee** (G1).
  With pool 1, "read whether X exists, refuse or insert it" inside one transaction could never interleave; with a pool
  of 10 and two instances it does. A NEW invariant of that shape takes helix-common `KeyedLock.lock(namespace, key)` as
  the FIRST statement of its transaction (`pg_advisory_xact_lock`: the second request waits, then reads the first —
  the answer SQLite gave; a no-op on SQLite) and, where it is a uniqueness, a unique index on BOTH migration lines. A
  critical section that is not one transaction (it calls other services between its read and its write) or a
  scheduled sweep uses `ClusterLock` (the in-JVM lock plus a session advisory lock: `acquire`, or `runIfFree` for a
  scheduler, one instance per tick) — never a bare `synchronized` / `ReentrantLock`, which holds for one JVM only.
  Lock BEFORE the first read of the entity it protects (a later read returns the already-managed, stale instance).
  PostgreSQL's refusal of a loser (23505 / 40001 / 40P01 / 55P03) answers 409. The audit of every invariant, the
  scheduled-job table and what is not HA yet (per-instance caches; the filesystem DMS — the FX table is persisted since
  limit V2.102, `e2e_fx_persistence`) are in `docs/DEPLOYMENT-HA-DR.md` §4, §7, §8; `scripts/e2e_postgres_profile.py` proves them.
- **Flyway owns the schema; Hibernate runs `ddl-auto: none` and issues NO DDL.** Migrations live
  in `<service>/src/main/resources/db/migration/` as `V<n>__<name>.sql`, with `V1__baseline_schema.sql`
  generated from the pre-Flyway entity-derived schema. **Changing an entity is only half a change —
  you MUST add a migration for it**, or the column will not exist at runtime.
  - A **new NOT NULL column MUST carry a DDL default** (`ADD COLUMN x float DEFAULT 0 NOT NULL`).
    SQLite refuses `ADD COLUMN ... NOT NULL` with no default on a table that already holds rows.
    Prefer a nullable column when there is no truthful default.
  - An existing deployment has the V1 schema but no history table; `baseline-on-migrate` stamps it
    at V1 **without executing V1** and then applies V2+. A fresh database runs V1 normally.
  - `ddl-auto: validate` is NOT usable here: the SQLite dialect CREATES an identity primary key as
    `integer` (only exactly `INTEGER PRIMARY KEY` is a rowid alias, which autoincrement needs) while
    Hibernate's own validator demands `bigint` for a `Long id`, so validation rejects the dialect's
    own DDL. Schema/entity drift is caught instead by helix-common's `SchemaSelfCheck`, which probes
    every mapped entity at startup and reports a missing column loudly.
  - **RELAXING a NOT NULL, or changing a column's type, needs a table REBUILD** — SQLite has no
    `ALTER TABLE ... ALTER COLUMN`. The pattern is create-copy-drop-rename: create `<table>_<tag>`
    with the corrected shape, `INSERT INTO ... SELECT` **naming every column explicitly** (a
    positional `SELECT *` silently mis-maps the moment the shapes differ), `DROP TABLE`, then
    `RENAME TO`. Two things are easy to lose and neither is caught by a fresh-stack run:
    **every index goes with the dropped table** and must be re-created in the same migration, and
    the **id/rowid high-water mark** only survives because the ids are copied verbatim (no
    `AUTOINCREMENT` is used anywhere, so the next rowid is `max(rowid)+1`). Quote any column whose
    name is a keyword (`"trigger"`) throughout the rebuild.
  - **Migration numbering: claim your version by SERVICE, and always ABOVE that service's
    highest.** Two parallel units both picked `risk-service/V2` once; Flyway treats a duplicate
    version in one service as a **hard startup failure**, so each was individually correct and
    jointly fatal — a defect that exists only in the merge. But "any free number" is not the rule:
    `out-of-order` is unset in every service's `application.yml` (so it defaults to **false**) and
    `validate-on-migrate` is explicitly **true**, which makes a migration sorting *below* one a
    database has already applied its own **hard startup failure** — not a warning, not a skip. So
    `ls <service>/src/main/resources/db/migration/` first and take a version **strictly above the
    highest already there**; a gap left underneath is not a free slot, it is unusable ground. When
    work is happening in parallel and you cannot see the other branches, distinguish yourself with a
    **dotted** version *above* that floor (`V4.10`, `V4.11` while the service is at `V4`) — dotted
    versions are for splitting parallel work above the floor, never for slotting in beneath it. And
    know what a high reserved block costs: it does not merely reserve space, it **burns the whole
    space beneath it**. decision-service already carries `V97__r9g_document_versioning.sql`, so its
    floor is permanently 97 — every future decision-service migration must be numbered above it, or
    it is rejected on any deployment that has applied V97 (its `V2.10`/`V2.11` can never be joined by
    a `V2.12`). Renumbering later is safe **only** while the migration has not been applied anywhere.
  - **Every migration has a PostgreSQL TWIN** (G1). Each data service also carries
    `db/migration-postgres/`: one generated `V<b>__postgres_baseline.sql` (the END SHAPE of SQLite V1..b, rendered by
    `scripts/pg_twin_baseline.py` — never hand-edited, never re-cut once a PostgreSQL deployment applied it (`--at=<v>` re-cuts an unapplied one); the rebuilds need
    no twin), then one twin per later SQLite migration with the IDENTICAL version and description, in PostgreSQL's
    dialect (`text` for varchar / clob, `bigint`, `double precision`, `timestamptz`, boolean `false` / `true`, index
    columns `NULLS FIRST`). The numbering rule above applies to the PAIR: `ls` both lines, take a version strictly
    above the highest. `python3 scripts/check_migration_parity.py` fails a migration on one line only (and a baseline
    that no longer equals a fresh render); a postgres-profile service REFUSES to boot on one (`MigrationParity`,
    MIGRATION_PARITY); `e2e_postgres_profile` compares both live schemas table by table and entity by entity. A
    branch that adds a SQLite migration without its twin is caught at the merge by those checks.
  - Migration safety is asserted by two standalone harnesses, one per shape:
    `scripts/e2e_flyway_migration.py` covers **ADD COLUMN** (a NOT NULL-with-default migration
    applies over live rows, and a NOT NULL-without-default migration **aborts startup** rather than
    booting "healthy" and 500ing at runtime); `scripts/e2e_rebuild_migration.py` covers the
    **table REBUILD** (a database built at V1 and *populated first* keeps every column of every row
    byte-identical with its id, the backfill derives values rather than inventing them, the indexes
    come back, and the relaxed column works through the live API). **A fresh-stack regression
    cannot see either failure** — it applies migrations to empty tables — so a migration that
    touches an existing table is not verified until one of these has run against rows.
- **Ratings pin their calibration** (risk V109.15). A remap of an existing rating (override, modifier)
  must resolve its PD through `PinnedPdPackResolver` (the rating's own pack code + version), never
  `activePack` — activating a new RATING_PD_MAP must not move an existing rating. A deal moves to a
  new calibration only by a fresh `POST /rate`, which pins the then-active pack.
- **A guarantee scheme's cover sits beside collateral and reaches LGD only through the LGD pack** (U4 lane c,
  origination `GuaranteeCoverService`, V106.540–542, helix-common `facility/`). `GUARANTEE_SCHEME` (maker-checker,
  `GuaranteeSchemePolicy` at submit, bulk, approval and on every read; a jurisdiction allowed, the deal's beats a
  global one) states `coverPct`, an optional cap and eligibility (a closed `DealSelector`); the seed is inactive and
  illustrative. A cover is a `facility_guarantee_covers` row, never a collateral: proposed by a person holding
  `guarantee-cover-propose` and confirmed by a different one holding `guarantee-cover-confirm`
  (`ActorIdentity.same`), the scheme read strictly, the amount min(coverPct × amount, cap) HALF_UP, the evidence a
  served document of the deal, one PROPOSED per facility (`KeyedLock("guarantee-cover")` and a partial unique
  index), the structure lock applying. An LGD_MAP moves LGD only when it declares `guarantee_cover`
  (`GuaranteeCoverLgdSchema`, draft 400, sign-off 409) and only on a fresh `POST /rate`, which then reads the covers
  strictly (502, no row) and pins `scoreBreakdown.guaranteeCover`. Only a cover on a facility inside EAD counts: EAD is
  the requested amount, the primary facility's, so every other cover reads `COVER_FACILITY_NOT_IN_EAD` and moves
  nothing (Q10 asks whether EAD should be the deal total). With no block there is no read and no key. Capital never
  sees a cover, and an existing rating never moves. A `PERCENT_OF_COVER` charge is `rate` × the cover of record, and a
  cover no longer of record is a NOT_STATED line (`e2e_guarantee_schemes`).
- **Facility assessments are deterministic, governed and pinned** (Theme B1–B3, risk V109.60). The `ASSESSMENT_METHOD`
  pack (config; one schema, helix-common `AssessmentMethodSchema`, run at draft 400, sign-off 409 and again by the engine)
  holds the method vocabulary, the selection rules (first match on facility type / segment / sector / amount band), the
  line definitions (`TCA`, `OCL`, `NWC`, `TURNOVER` as formulas over spread lines) and every margin, cap and threshold —
  never a code branch. `POST /risk/api/assessments/{ref}/run` (X-Actor = the maker) reads origination's
  `GET /api/applications/{ref}/spread-of-record` and refuses a SIMULATED (409 `SIMULATED_SPREAD`) or unconfirmed
  (`SPREAD_NOT_CONFIRMED`) spread, a method reading a projection with none confirmed (`PROJECTIONS_REQUIRED`) and a
  second currency (`ASSESSMENT_CURRENCY_MISMATCH` — nothing is converted), all before anything is written. A missing
  input is `INPUTS_MISSING` naming it, never a 0; a line read as nil only when the pack lists it in `absentMeansZero`.
  Each run is the next append-only version with its inputs + sources, workings, limits, variances and policy refs;
  `rerunOf` re-runs under THAT version's pinned pack code + version (strict read, no fallback), a fresh run pins the
  active one. Confirm (`ASSESSMENT_CONFIRM`: CREDIT_OFFICER / CREDIT_HEAD, person-only, runner ≠ confirmer, latest DRAFT
  only, complete, inputs not moved) supersedes the prior assessment of record; the case view quotes it as `assessment`.
  Advisory to the credit decision: nothing reads it into rating, capital, pricing or routing (`e2e_assessment_engines`).
- **The renewal pack quotes, never computes** (U1b, decision `RenewalPackReads`). A renewal is a deal whose structure
  was copied (`copiedFromReference`) from a prior deal of the SAME counterparty; a copy of another counterparty's deal
  is "not a renewal of this counterparty" for the prior conditions, the projection validation and Theme A5's renewed
  limits (risk's projection validation applies the same rule). The figures package's CPS-only `cps.assessment` (risk's
  assessment of record), `cps.prior_conditions` (the prior deal's CP / covenant-tracking / CAD registers, the
  register's own state beside MET / BREACHED / WAIVED / OPEN / NOT_STATED) and `cps.projection_validation` (risk's
  read; a 404 is "projection validation is not installed") are each a verbatim read with endpoint + pointer,
  NOT_STATED with the reason otherwise, outside `figuresSha256`. A fraction is shown as a fraction or as its stated
  percentage (the proposal's Variance % / Tolerance % are risk's fractions × 100), never a fraction under a % header.
  The proposal's RENEWAL_CAM sections and account conduct's core-banking block read through `RenewalPackReads.pack`,
  taken BEFORE the proposal's transaction. `PROPOSAL_FORMAT/RENEWAL_CAM` is explicit-pick and illustrative; AI CAM's
  `p2_assessed_limits` / `p2_prior_conditions` are NOT_IMPORTED (their content is the CPS-only sections). Nothing
  moves a rating, price, capital figure, assessment or route (`e2e_renewal_pack`).
- **The rating OF RECORD is a governed lane, resolved at read time** (roadmap D1, risk V109.70). The jurisdiction's
  `RATING_SYSTEM_OF_RECORD` master (maker-checker) is `INTERNAL_OF_RECORD` (shipped, both jurisdictions: Helix's row,
  byte-identical to before) or `EXTERNAL_OF_RECORD` (the bank's own rating system's ingested grade, or an authorised
  override / fallback of it, flagged `EXTERNAL` / `EXTERNAL_OVERRIDE` / `FALLBACK_INTERNAL`; Helix's row the challenger).
  `RatingOfRecordService` decides it; `GET /risk/api/risk/{ref}` returns the lane's rating plus a `ratingOfRecord` block.
  Capital, pricing, the optimiser and the concession flow compute on `RiskService.figuresOfRecord` (== `latestRating` in
  the INTERNAL lane; a TRANSIENT, never-saved rating in the EXTERNAL lane); Helix's own paths (override, confirm,
  modifiers, trail, explain, RAG) keep `latestRating`. The mode switch is the ONLY act that moves the lane and it rewrites
  no stored figure (capital / pricing follow when next run; switching back restores). An external grade is mapped only
  through the system's authored `gradeEquivalence` (UNMAPPED is never of record) and pins its RATING_PD_MAP's whole
  grade-to-PD map, through which an override remaps. Shapes added only in the EXTERNAL lane (pricing
  `detail.ratingOfRecord`, `routingBasis.ratingOfRecord`, the memo's `rating.ofRecordFlag`), so INTERNAL output is
  unchanged. Requests need the governed `INTERNAL_RATING_FIELD_MAP`'s mandatory fields (409 `RATING_REQUEST_INCOMPLETE`)
  and an endpoint on `helix.risk.internal-rating.allowed-hosts`; override / fallback is maker (`external-rating-propose`)
  ≠ checker (`external-rating-authorise`), both persons (`e2e_external_rating_adapter`; contract in docs/INTEGRATIONS.md).
- **Projection validation compares a renewal's prior CONFIRMED projection with its spread of record, never a guess**
  (U1c, risk `ProjectionValidationService`, helix-common `policy/ProjectionValidationPolicy`). `GET
  /risk/api/risk/{ref}/projection-validation` is read-only (no row, no audit event, no model call).
  `PROJECTION_VALIDATION_POLICY/DEFAULT` (maker-checker; one validator at submit, approval and read) states each line
  (`projectionKey` → `spreadLine`, never inferred from a name), the tolerance per line class (a FRACTION),
  `minimumPeriods` and `scale`; seeded illustrative with `active: false`, so every read is NOT_EVALUATED until a bank
  approves a version in force (no / invalid / not-in-force record NOT_EVALUATED, config down 502). The prior deal is
  `copiedFromReference` of the SAME counterparty only (else NOT_EVALUATED). Its latest CONFIRMED SOLO projection is
  compared with this deal's confirmed spread (SIMULATED_SPREAD / SPREAD_NOT_CONFIRMED NOT_STATED);
  `ProjectionYear.year` is an index from the prior deal's ordinal-0 period, dated only when that period is confirmed
  no later than the projection, 12 months and dated; a year pairs with exactly one 12-month period ending in it.
  `variance = actual − projected`, `variancePct = variance / |projected|` (HALF_UP to `scale`; the EXACT percentage is
  compared with the tolerance (owner decision 2026-12-25); only the shown figure is rounded); a projected 0 is
  NOT_STATED, another currency NOT_COMPARABLE with null figures, never converted. Nothing reads it into a rating,
  price, capital figure, assessment, routing or status (`e2e_projection_validation`, `projection_validation_ui`).
- **Account conduct is governed core-banking data, never a figure of record** (roadmap D2, portfolio V1.70). Values
  arrive only through `POST /portfolio/api/portfolio/conduct/ingest/core-banking` (canonical Envelope, key namespaced
  `ACCOUNT_CONDUCT/`), each code a governed `ACCOUNT_CONDUCT_METRIC` (an ungoverned code is 400 and nothing is stored; the
  definitions are read strictly, 502 on an outage); a re-delivery restates (both rows kept). The per-obligor read quotes
  them verbatim (an undelivered metric is absent, never 0). EWS reads an `EWS_TRIGGER` with `conductMetric`; the memo
  renders `cps.account_conduct` (`p2_account_conduct` is CPS_FIGURES now). Nothing here moves an exposure, rating or price
  (`e2e_account_conduct`).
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
- **A charge is filed with a registry only through the charge filing outbox, only for an approved endpoint, and only
  on the FILING channel** (U4 lane a, decision `filing/`, decision V99.8.520, `docs/INTEGRATIONS.md` §2f-F). Two
  keys, each maker-checker: an APPROVED, `enabled` `FILING_ENDPOINT` record (helix-common `FilingEndpointPolicy`,
  closed, ONE global record per code scoped by `jurisdictions`, SYNC and CREATION only, no credential field; run at
  submit, bulk and approval and on every read) and its exact host on the `FILING` egress channel
  (`HELIX_FILING_EGRESS_ALLOWED_HOSTS`, or an `LLM_EGRESS_ALLOWLIST` record naming FILING; DATA / CBS never open it).
  A `FILING_ENDPOINT` or `CHARGE_FILING_RULE` record with a jurisdiction is 400 at submit, bulk and approval
  (`FilingEndpointPolicy` / `ChargeFilingRulePolicy.requireGlobal`). No record ships: delivery is OFF. A person
  holding `charge-filing-prepare` prepares (binding approval and an open CAD case required; origination,
  counterparty-service, the rules and the records read strictly, 502 with nothing written; the payload stored in the
  DMS and pinned by sha256; one live filing per charge under `KeyedLock("charge-filing", …)` +
  `uq_charge_filing_live`); a DIFFERENT person holding `charge-filing-approve` approves after every quoted fact is
  re-read (409 `CHARGE_FILING_INPUTS_MOVED`). The `charge-filing-sweep` re-resolves the endpoint on every claim and pins it at the
  first post, writes the attempt `IN_FLIGHT` with a lease, posts with no transaction open (same `Idempotency-Key` = the
  reference every time, redirects never followed), stores the answer in the DMS before parsing it, never overwrites a
  decided status or an `OUTCOME_UNKNOWN`, and keeps late answers surfaced, never applied; REFUSED / FAILED /
  ANSWER_QUARANTINED go back only by a person's requeue (`charge-filing-operate`). The window is a governed
  `CHARGE_FILING_RULE` (one rule `RULE`, none `DEADLINE_NOT_GOVERNED`, two `RULE_AMBIGUOUS`, never the shorter; a
  covering rule the reader cannot use refuses the prepare 409 `CHARGE_FILING_RULE_NOT_USABLE`, nothing written); a
  governed due date opens one `CHARGE_FILING_DUE` item in `cad.queue` that follows the charge, not the filing. No rule
  ships. Nothing here writes a collateral, perfection step, CAD item, decision, limit or figure of record, and
  REGISTERED perfects nothing (`e2e_charge_filing`).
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
- **Servicing is governed, deterministic and closes in two acts** (Theme Q, decision `Servicing*` /
  `SettlementQuoteService` / `FacilityClosureService`, limit `LimitCancellationService`, origination
  `RestructureLinkService`; decision V99.8.270–274 and V99.8.330, limit V2.270, origination V106.270).
  - **Policy.** `SERVICING_POLICY/DEFAULT` (helix-common `ServicingPolicy`, one validator at submit, approval and read)
    holds the schedule vocabulary and the amendment types.
    - A type is enabled only when it is in `ServicingPolicy.BUILT_TYPES` (SETTLEMENT, DEFERRAL, POSTPONEMENT; else 400
      `SERVICING_TYPE_NOT_BUILT`). All ship disabled; never add a type ahead of its suite.
    - Approval re-reads the policy (409 `SERVICING_TYPE_NOT_ENABLED` / `SERVICING_POLICY_MOVED`). An amendment's
      approver and rejecter differ from its proposer by `ActorIdentity.same`.
  - **Schedule of record.** `RepaymentScheduleEngine` (`servicing-schedule/1`, HALF_UP to minor units, no model). Maker
    ≠ confirmer by `ActorIdentity.same` (trimmed, case-insensitive), both persons, and every change is a new version.
    - An ORIGINAL version states a schedule, it never defers one (`requireBounds`, at propose and again at confirm): the
      first instalment at most one period after today (409 `SCHEDULE_FIRST_DUE_TOO_LATE`); the last on or before the
      first RELEASED drawdown's date + the facility's tenor (409 `SCHEDULE_PAST_MATURITY`; no release date is
      `SCHEDULE_MATURITY_NOT_STATED`); over an ACTIVE version no longer period, no first instalment after the record's
      next one, and no more principal left scheduled on any date from today than the record leaves plus what was
      released since, beyond the engine's rounding allowance on that date `u × (s(k_t) + s(j_t))` (the rows of each
      schedule due by `t`, the record's counted from its first row), `s(n) = ((1+r)^n − 1) / r` at the record's periodic
      rate (409 `SCHEDULE_RECUT_DEFERS`, pointing to a DEFERRAL / POSTPONEMENT). When the re-cut's rate is the server's
      CURRENT rate of record (a moved benchmark, a newly accepted price; no request carries a rate) and differs from the
      record's, that test runs on the proposed terms recomputed at the record's rate — never skipped.
    - A DEFERRAL / POSTPONEMENT re-cut is a DRAFT version stored at proposal and decided only through its amendment (409
      `SCHEDULE_DECIDED_BY_AMENDMENT`).
    - A POSTPONEMENT also moves the facility and limit tenor by absolute, retry-safe targets.
  - **Settlement.** A settlement quote (`SQ-<id>`) is stated only on a current ledger (409
    `SETTLEMENT_ARREARS_NOT_STATED`): the outstanding at most the scheduled balance, and the interest CONFIRMED on
    repayments value-dated after the schedule's `interestFrom` at least its interest due — interest paid before the
    schedule never masks an unpaid instalment. It is re-verified by fingerprint at proposal and approval. Its print is a
    person's act (a SERVICE / AI principal is 403; the render is audited HUMAN). A SETTLEMENT waives only accrued
    interest / the fee, is lifted to the concession's own tier (converted into the DOA_MATRIX currency at
    limit-service's governed FX), and moves nothing.
  - **Closure.**
    - A facility closes only through `FacilityClosureService` (REPAID; SETTLED on an APPROVED settlement; RESTRUCTURED
      when an ACTIVE origination restructure link names it, its take-out facility is still on the new deal
      (`RESTRUCTURE_TAKEOUT_MISSING`) and the new deal is sanctioned — a linked facility closes no other way).
    - Readiness names every blocker with its source; requester ≠ approver.
    - The limit leaves the book only through limit-service's SERVICE door. Approve and reject of one closure share
      `ClusterLock decision.facility-closure-decide/<ref>/<fac>`, and a reject is 409 `CLOSURE_LIMIT_ALREADY_CANCELLED`
      once limit-service holds a CANCELLED cancellation sourced from the closure (the approval is re-run; the door is
      idempotent on the closure ref; the refusal names the blockers the approval meets now).
    - A door call answered 502 (outage, timeout, 5xx; its client reads 45 s) is in doubt: the closure is marked
      `limitInDoubtAt` and a reject is 409 `CLOSURE_LIMIT_IN_DOUBT` until
      `helix.servicing.closure.limit-in-doubt-seconds` (120) have passed, then decided by the strict read; a completed
      approval or reject clears the mark. A door refusal (4xx) marks nothing.
    - REPAID / SETTLED record one `LIFECYCLE_SETTLED`.
  - **Status.** `GET /decision/api/servicing/{ref}` states per facility `servicingStatus` CLOSED / CLOSURE_REQUESTED
    from the closure of record, else `LIMIT_CANCELLED` (with `limitCancellationRef`) when the limit line is CLOSED, else
    OPEN; `limitStatus` is read fail-soft (`NO_LIMIT_NODE`, or `NOT_STATED` with its reason).
  - **Guards.**
    - Every servicing write calls `FacilityServicingState.requireOpen` first INSIDE its transaction
      (`KeyedLock("facility-servicing", "<ref>/<fac>")`, then the closure re-read) — schedule propose AND confirm
      included. So do the approve AND reject of a servicing amendment; a new servicing write does the same.
    - A CLOSED limit node refuses utilise / reserve / status / extend / resync, and a sub-limit under it or under any
      CLOSED ancestor (409 `LIMIT_CLOSED`). `LimitCancellationService` takes its ENG-04 keys from scalar projections
      only (`idOfFacility`, `rootIdOfFacility`) and reads nodes after `lockAll`.
    - A facility an ACTIVE restructure link names on either side is never removed (409 `RESTRUCTURE_LINKED_FACILITY`);
      the link and the removal share the `restructure-link` key `takeout/<ref>/<fac>`, built from the records' own
      references (a link stores those, never the path's spelling).
  - **Suites:** `e2e_repayment_simulator`, `e2e_servicing_schedule`, `e2e_limit_cancel`, `e2e_facility_closure`,
    `e2e_servicing_amendments`, `e2e_restructure_link`, `e2e_limit_ledger_partition` (g),
    `frontend/e2e/servicing_ui.mjs`. The fixture books each deal's exposure and ECL, so a figures-of-record snapshot
    never compares two 404s.
- **Credit-decision routing is on the deal total, and committee-class authority is a real committee.**
  `DecisionService.initiate` routes on the sum of main-line facilities (sublimits / interchangeable
  groups count once, inside their parent) at their CURRENT amounts, plus the obligor's other live
  decisions, each converted into the DOA_MATRIX currency (pack `currency`, else the jurisdiction default,
  else the FX base) at limit-service's governed FX. The snapshot is pinned in `routingBasis.fxSnapshot`;
  an unknown, ungoverned or moved rate is a 409 before anything is saved (`FX_RATE_UNGOVERNED` /
  `FX_MOVED_DURING_ROUTING`), and an amendment pins its own (decision V99.7.40). The decision records
  `routedExposure`, `routingBasis`, the DOA pack code + version, `ruleApplied` and `decisionMode`
  (decision V99.1; NULL on legacy rows, shown LEGACY_SINGLE_SIGNATORY).
  `DoaRouter` lifts every committee-class authority to committee mode with quorum = max(2, declared,
  committee_default_quorum) for credit decisions; other `route()` callers are unchanged (deferred P0-3b).
- **A committee meeting is a record of the committee, never a vote** (U2 lane f, decision `committee/`, V99.8.450).
  `COMMITTEE_MEETING_POLICY/DEFAULT` (one global record, helix-common `CommitteeMeetingPolicy`: a jurisdiction is 400
  at submit, bulk and approval; the agenda cap; the narrative switch OFF) is pinned at open. A secretary holding
  WORKFLOW_ADVANCE opens a meeting for one routed `committeeLabel` and date, naming a chair holding COMMITTEE_VOTE
  (never the secretary), stored as the actor directory's own record; a committee sits once per date and only a
  cancellation frees it (`MEETING_ALREADY_OPEN`). Every secretary act re-checks the secretary of record under the
  meeting lock (409 `MEETING_MOVED`). The agenda takes PENDING committee-mode decisions, the latest per deal, each
  answered with a reason; origination's status and the engine's gate are pre-read with no transaction open
  (`APPLICATION_WITHDRAWN` / `WORKFLOW_NOT_ACTIVE`) within one time budget
  (`helix.decision.committee-meeting.build-read-budget-seconds`, 20; past it `NOT_READ_IN_TIME`, nothing written), and
  a decision that moved after them is `CHANGED_DURING_BUILD`. An attendee is a person the actor directory holds (400
  `PERSON_NOT_IN_DIRECTORY`; an external observer is a follow-up). A person counts as eligible only with a
  COMMITTEE_VOTE role AND a role ranking at least the routed authority (`Authorities.ranksAtLeast`, decide's rule),
  against the higher of the routed and the gate's quorum, for information only. The minutes (`committee-minutes/1`;
  one head per rule in `HEADS`, never edited — a new head is a new rule) state the decision's round of record (its
  deciding round, else the gate's current round), list every other round's votes apart and flagged, and flag votes,
  never filter them; they read the engine with no transaction open, never through `DecisionService.votes`, each item's
  reads side by side on a bounded pool (`helix.decision.committee-minutes.read-parallelism`, 8) within one budget
  (`helix.decision.committee-minutes.read-budget-seconds`, 90; past it 503 `MINUTES_READS_TIMED_OUT`, nothing
  recorded). The chair confirms the latest draft into the DMS after ONE re-render before the transaction
  (`MINUTES_MOVED`; a change after that render is not caught) and an integrity check (`MINUTES_INTEGRITY`). A
  secretary or chair is replaced only by a third person, with a reason, recorded in the minutes. Nothing here casts,
  counts, moves or drops a vote, arms a gate or changes a quorum; the figures of record, decision rows, `/votes` and the
  gate are byte-identical around every act (`e2e_committee_meetings`, `committee_meeting_ui`).
- **An exposure-norm breach ESCALATES the route, it never refuses it** (B4). Before anything is written,
  routing sends the facilities it counted, the deal's collateral and the obligor's other live decisions to
  limit-service's read-only `POST /api/limits/norms/evaluate` — limit-service owns the rule and the figures:
  SINGLE_NAME / GROUP (× `capital_base`), SECTOR / GEOGRAPHY (× `portfolio_base`; the pack's `home_country` is
  NOT_APPLICABLE), UNSECURED (the deal less its effective collateral, × `capital_base`) over its book (each live
  tree once, classified by counterparty-service's `POST /api/counterparties/classification`), in ONE currency with
  a basis. The required authority becomes the higher of the DoA tier and each breached norm's `breach_escalation`
  authority (`DoaRouter.liftTo`, then the committee rules), the rule text carries the note, `EXPOSURE_NORM_ESCALATED`
  goes on the trail and `routingBasis.exposureNorms` records evaluation + escalation; no breach leaves the routing
  byte-identical. STRICT like the DOA read: limit-service unreachable is 502 `EXPOSURE_NORMS_UNAVAILABLE`, its
  refusal 409, nothing routed. An amount-increasing amendment is evaluated the same way (`exposure_norms`, decision
  V99.7.70). The pre-B4 keys of EXPOSURE_LIMITS are required (absent = 409); the B4 keys fall back to
  `ExposureNormDefaults` (= the seed, labelled BUILT_IN_DEFAULT). `GET /decision/api/decisions/{ref}/exposure-norms`
  is the read-only preview the routing screen shows (`e2e_exposure_norm_escalation`).
- **A DECLINE closes the application, and CAD refuses a closed case or a WITHDRAWN deal.** Routing refuses a deal
  whose decision of record is DECIDED / DECLINE (409 `APPLICATION_DECLINED`; a declined borrower returns as a new
  application, since workflow's DECLINED instance is terminal). Every decide, the single signature included, shares
  `DecisionService.routeLock` with routes, and a committee route re-checks its inputs before it convenes the gate
  (convening a decided deal sends its lifecycle back, which a later 409 cannot undo). CAD `complete` refuses a
  COMPLETED / LIMIT_RELEASED case (409 `CAD_CASE_CLOSED`), and `complete` / `limit-release` re-read origination and
  refuse a WITHDRAWN application (409 `APPLICATION_WITHDRAWN`), outside the write transaction.
- **Only the deal's own RM withdraws it** (owner decision 2026-12-02). `helix.origination.withdraw.owner-only` is ON by
  default and `helix.origination.withdraw.override-roles` is empty: the withdrawer must be counterparty-service's RM of
  record (`rmId`) for the deal's counterparty (an outage is 502; anyone else, an RM head included, is 403 naming the owner
  and the REASSIGN remedy). An absent or departed RM is handled by **reassignment**, never by widening who withdraws: an
  RM head REASSIGNs the counterparty (or the RM's whole book) with a reason, the receiving RM accepts, and the new owner
  withdraws. `rmId` moves only on an ACCEPTED transfer, nobody decides a transfer they asked for, one pending transfer
  per counterparty (`e2e_rm_reassignment`). A suite that boots a private origination for another subject sets
  owner-only false explicitly. **The Workflow Tracker's *Withdraw case* follows the same rule** (owner decision
  2026-12-03): `POST /workflow/api/workflow/instances/{ref}/withdraw` needs a named PERSON (a SYSTEM / AI principal,
  by name or declared kind, is 403 — no service calls it; a deal withdrawal reaches the engine as APPLICATION_WITHDRAWN
  evidence), WORKFLOW_ADVANCE, an ACTIVE instance, and then the owning RM (`helix.workflow.withdraw.owner-only` ON,
  `helix.workflow.withdraw.override-roles` empty), read from origination + counterparty-service BEFORE the write
  transaction (502 fail closed; no deal of record or unknown counterparty 404; no `rmId` 403). It ends the workflow
  only, never the application's status. A test that withdraws a workflow does it on a REAL deal as its RM of record.
- **A branch is a governed org unit, recorded on a deal and a counterparty, and moved only by a person** (U1f,
  helix-common `org/`, config `OrgStructureValidator`, origination V106.390, counterparty V109.390).
  `ORG_STRUCTURE/DEFAULT` holds the ordered levels (shipped HO / ZONE / REGION / BRANCH, illustrative; labels rename
  through NOMENCLATURE, a level in use keeps its position). `ORG_UNIT/<code>` is `{code, level, parent, name,
  active}`: one ACTIVE root, every other unit under an ACTIVE parent exactly one level up, never retired while it has
  ACTIVE children or an ACTIVE ACTOR_ROLE names it as its `orgUnit`; the rules run in `MasterController.gate()` and
  again under the approval lock. The optional `branchCode` (application) / `homeBranchCode` (counterparty) must name
  an ACTIVE BRANCH-level unit, read strictly (anything else 400, config down 502; null allowed and absent from the
  JSON); they are FIELD_POLICY fields with no shipped rule, and channel intake never states one. `POST
  /origination/api/applications/{ref}/branch` and `POST /counterparty/api/counterparties/{id}/home-branch` take
  `{branchCode, reason}` from a named PERSON holding `org-branch-reassign` (CREDIT_HEAD, RM_HEAD): no X-Actor / reason
  400, a non-person 403, the same code 409 `BRANCH_UNCHANGED`; `KeyedLock("org-branch", <ref>)` first; audited HUMAN
  with both codes; the RM of record and the status untouched. ACTOR_ROLE's optional `orgUnit` names an ACTIVE unit
  (`ActorDirectory.orgUnit`). A DOA level may be scoped by org unit (U2a), and the unit scopes read a deal's placement
  and the reader's `orgUnit` (U3 lane b); pools and a stage `when` read neither (`e2e_org_hierarchy`,
  `org_branch_ui`).
- **Financials of record are locked past PRICING** (409 `FINANCIALS_LOCKED` on spread writes, overrides
  and doc-intel population once the deal is past PRICING or has a routed / decided credit decision), and
  **a spread holding any `SIMULATED` cell can never be confirmed** (409 `SIMULATED_SPREAD`, checked before
  SoD). A document with no extractable text yields a synthetic `NO_SOURCE_TEXT` extraction that cannot
  populate a spread — never fabricated figures or confidence. The **structure** (facility / collateral /
  sublimit add, edit, delete) locks on the same rule (409 `STRUCTURE_LOCKED`); both fail closed (502) when
  decision-service's history cannot be read. To SHOW a lock, read origination's own verdict
  `GET /origination/api/applications/{ref}/locks` (`structureLocked`, `financialsLocked`, `reasons`,
  `basis`), computed by the guards' own code — never re-derive the rule in another service or the UI.
- **RBAC posture defaults to FAIL-CLOSED** (`helix.rbac.fail-closed-default:true` in helix-common
  `ActorDirectory`): when the directory is unreachable, a protected action is refused. The directory client is bounded (connect 2 s /
  read 3 s); `helix.rbac.invalidate-keeps-stale` (default false) is the opt-in owner call that keeps the stale directory
  serving known actors across an `invalidate()` during an outage. Suites that need the
  old posture must set it explicitly; the simulated-outage switch is test-only.
- **The gateway's auth posture** (review 2026-12-13, `docs/REVIEW-RESPONSE-2026-12-13.md`). `PERMISSIVE` (default) is the
  demo / e2e contract: a token-less request passes with its client `X-Actor`. `ENFORCED` needs a bearer on EVERY request,
  reads included, except login, `/auth/mode`, `GET /config/api/security/mode` and the `/<route>/actuator/health|info`
  probes. It strips a client `X-Actor` and refuses to boot (`GATEWAY_SECRET_FENCE`) on the shipped dev secret or one
  under 32 characters. A suite booting a private ENFORCED gateway beside the dev stack's config-service sets
  `HELIX_AUTH_ALLOW_DEV_SECRET=true`. oidc / ldap always strip a client `X-Actor`. CORS is the `HELIX_ALLOWED_ORIGINS`
  allowlist (default loopback, any port; no credentials); a NEW request header the UI sends must be added to
  `allowedHeaders`. Only `/actuator/health`, `/actuator/health/**` and `/actuator/info` are open on the services.
  `docker-compose.yml` publishes only the gateway and the UI; `docker-compose.debug.yml` binds the services to
  loopback. In both postures `PathNormalFormFilter` (a WebFilter, before any route is chosen) refuses a raw path that is
  not in normal form (an empty or dot segment, an encoded `/` `\` `.` at any depth, a backslash, a `;` on a module
  route) with 400 `PATH_NOT_NORMAL` on every module route (id `-module`, or it strips `X-CPS-Roles`) and every route
  with a `-blocked` twin (id `-blocked`, or a `SetStatus` route), read from the route table, because a literal
  `-blocked` predicate matches only the normal form; a new block or module route carries both signals, and
  a route to an upstream that is not one of the nine Java services must be a module route (`PathNormalFormScopeTest`
  fails the CI build otherwise; the local `-DskipTests` build does not run it). The gateway's actuator never publishes the route-admin endpoint
  (`management.endpoint.gateway.access: none`), and an unknown or blank `helix.security.mode` refuses to boot everywhere
  (`SECURITY_MODE_UNKNOWN`, helix-auth `SecurityModes`; `e2e_gateway_path_normal_form`).
- **"Is this a person?" is the principal KIND, not the name** (P0-3c). helix-common
  `ActorDirectory.principalKind` (config-service resolves the same rule in-process): the
  `system` / `engine` name rule, then the ACTOR_ROLE record's declared `payload.principalKind`, then the
  AI_AGENT role, else HUMAN. A person-only gate (credit authority, sign-off, governance control, limit
  release) refuses a non-HUMAN kind with 403 `forbiddenAutonomy` naming it; a name check alone misses an
  identity DECLARED SERVICE with an ordinary dotted name. `GET /<svc>/api/governance/rbac/principal?actor=`.
- **The CAD checklist resolves by product × security** (CHECKLIST_MASTER keyed per facility product and
  the securities attached), reported as basis `PRODUCT_SECURITY` / `MIXED` / `LEGACY` / `WILDCARD` (no security fell back to the legacy list, but some facility matched only a wildcard record). The seeded lists are
  illustrative (`illustrative:true`) until the bank's CAD policy supplies the real ones.
- **`provider: recorded` is a TEST-ONLY cassette replay, fenced and boot-only** (KNOWN-DEFECTS D5,
  `docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md`). `GovernedLlmClient` answers from `<dir>/<capability>.json` only with
  `HELIX_LLM_CASSETTE_ENABLED=true` (plus `_MODE=replay` and `_DIR`); a real provider with `_MODE=record` also writes
  each usable answer there. The LLM_CONFIG master can neither select `recorded` (PUT 400) nor move a `recorded` boot
  off it. A replay hit is a model call: AI / capability, `modelCall: true`, `llmModel` `recorded:<label>`, ledger
  `provider=recorded`; a miss falls back (SYSTEM) and lands in `_misses.jsonl`. The cassette keys bind through
  `config/llm.yml` placeholders (relaxed binding would read `..._MODEL_LABEL` as `model.label`), so a private boot
  must load that file (`HELIX_LLM_CONFIG`). A cassette never holds the key, a header, the base-url or the
  provider's model identifier (a `model-label` stands in). `GET /<svc>/api/governance/llm/effective` reports a
  service's live lane. A NEW `"<PFX>-" +` reference generator must be added to `PromptNormaliser.PREFIXES`
  (`e2e_llm_cassette` fails otherwise), and a prompt must be byte-reproducible run to run: never render a
  `Map.of` / `Set.of` into one, since its order is salted per JVM (F7). The AI CAM module's egress list is enforced
  where each model / embedding client is built (`model_egress_refused`, no socket, no mock fallback;
  `e2e_aicam_model_lane`); the module has no recorded lane yet, and D5a needs the owner's recording.
- **Untrusted text reaches a model only fenced, a model call reaches only an approved host, and a guess is an
  abstention** (Theme C1-C3, helix-common `llm/`). `GovernedLlmClient` sends `PromptFence.govern(request)`: the standing
  rules appended to every system prompt (data is not instructions; no actions; `ABSTAIN(<KIND>): …` / `[not provided]`,
  never a guess; one case only) and the whole user prompt in `<case_data>` with fence tags neutralised (AI CAM's tag
  rule). A NEW call site still fences a document's / a person's free text with `PromptFence.document(label, text)` and
  an entered name with `PromptFence.plain(s, n)`, and is added to `INVENTORY` in `e2e_ai_safety_boundary.py`; the rules
  text must never say "JSON object" or carry `capability=`. Every answer is screened (`PromptSafety.assess`): an
  override / role-change / exfiltration directive, an echo of the data's approval / figure / status directive, or a web
  address the data lacks is WITHHELD (`LlmResult.withheld`: configured, not usable — the caller's deterministic path runs),
  audited `AI_SAFETY_FLAGGED` (SYSTEM, subject `AiSafety/<ref>`); the call's `LlmSafety` rides on the result and an
  advisory output shows it as `promptSafety` (UI `SafetyFlags`). Egress: the provider's host must be on
  `helix.llm.egress.allowed-hosts` (`HELIX_LLM_EGRESS_ALLOWED_HOSTS`, loopback by default — a deployment that points
  base-url at a provider MUST list its host) or an ACTIVE maker-checker `LLM_EGRESS_ALLOWLIST` record for its channel
  (`LLM` / `OCR`; one exact host, a purpose) — never a field of LLM_CONFIG, whose save is one step. An unlisted host is
  refused before any byte leaves (`EGRESS_REFUSED`, `LLM_EGRESS_REFUSED` / `OCR_EGRESS_REFUSED`), redirects are never
  followed, and the origination OCR `http` provider checks the OCR channel the same way. A structured model value the
  source text does not state is an abstention cell / a withheld threshold (value null, reason without the guessed
  number), never a figure; the ledger's `outcome` (ANSWERED / ABSTAINED / QUARANTINED / EGRESS_REFUSED / FAILED /
  NOT_CONFIGURED) and `safety_flags` count them apart from answers. `provider: none` is unchanged (nothing screened,
  nothing flagged). The screen reads every view of the text with the same rules: the look-alike fold (NFKC plus
  `PromptSafetyViews.CONFUSABLES`; an accented Latin word holding a look-alike is folded), bounded decoders (base64 /
  percent / HTML entities, depth 2, never a count cap) and the closed `InjectionLexicon` (imperative forms, fr / hi /
  ar). An obfuscated directive reports its plain twin's directive and fence signals; URLs (EXTERNAL_URL and the
  answer-URL rule) are read in the plain view only; a look-alike fence is flagged FENCE_BREAKOUT, never rewritten
  (prompt bytes unchanged). Each decoded segment is its own view (a directive split across two segments is not read);
  a bare Arabic imperative is not read (the request lead is required); a Hindi familiar imperative is read only at a
  clause end. An unpadded base64 run that does not decode is retried without its last 1 to 3 characters, and a wholly
  valid UTF-8 decoding wins over a readable prefix. A Hindi figure directive after "if" or before "then" is not read,
  unless the "then" opens a polite "it would be good" tail. What the screen still does not read is KNOWN-DEFECTS TC-6.
  A NEW lexicon rule ships with a positive and a near-miss case in `scripts/fixtures/adversarial-pack/obfuscation.json`
  and must pass the clean-corpus scan (`e2e_ai_safety_boundary`, `e2e_prompt_injection`). A suite that boots private
  services pins ALL twelve `*_SERVICE_URL`s (`_ai_safety_harness.Stack`), or its services fall through to the shared
  stack's localhost:808x defaults.
- **An imported AI CAM narrative is screened and attributed; a hold is a person's to decide** (U1 lane d, decision
  `NarrativeGuardrails` / `NarrativeAttributionCheck`).
  - **Screen.** Each imported section runs `PromptSafety.assess` against the figures package text plus the sent
    documents' corpus (fenced with `PromptFence.document`, read outside the write transaction).
  - **What holds `AI_SAFETY_FLAGGED`** (audited SYSTEM, subject `AiSafety/<ref>`, `promptSafety` kept, nothing
    withheld): instruction-like text in the INPUT, which holds every section of that memo; a quarantine (an override, a
    role change, an exfiltration directive, an echo of an approval / figure / status directive the input carried, a web
    address the input lacks); approval language in the section.
  - **What does not hold.** A figure or status directive found only in the section (ordinary enhancement prose) is
    recorded in `promptSafety` and holds nothing; the figure checks below still judge its figures. A sent document the
    screen could not read holds `AI_SAFETY_SCREEN_INCOMPLETE`.
  - **Attribution.** `cps-figure-attribution/1` reads the governed `NARRATIVE_METRIC_TERMS/DEFAULT` (helix-common
    `NarrativeMetricTerms`, one validator in `gate()`, seeded ACTIVE and illustrative). It is ONE global record: a
    jurisdiction is 400 at submit, bulk and approval (`NarrativeMetricTerms.requireGlobal` in `MasterDataService`). A
    figure is paired with the nearest term (same sentence, within the record's `window`) only when its own unit fits
    the metric's (`%`, `x`, money, days / months, bps). A figure separated from the term by a nearer figure the term
    could describe keeps the term's verdict only when every gap between the printed figures is separators and the
    closed `CONNECTIVES` list (to, from, against, a, and, …); any other word ends the pairing. A term on the figure's
    far side is an alternative only when no fitting figure lies between them. A paired figure must be that metric's
    package value or covenant threshold at the record's rounding, else `FIGURE_MISATTRIBUTED`. The seed is five ratios
    (the DSCR also by AI CAM's "debt service cover ratio"); AI CAM's ICR / interest cover, gearing and debt-to-EBITDA
    labels are defined differently from CPS's figures and are NOT seeded — add a term only once its definition matches.
    An unreadable, invalid or jurisdiction-only record (stored before the global rule) is
    `FIGURE_ATTRIBUTION_UNCHECKED`, never a skip. `NarrativeFigureCheck` stays byte-identical.
  - **Rewrites.** A person's rewrite of a held section is judged by the same rule on the person's own text; an
    input-side flag or `AI_SAFETY_SCREEN_INCOMPLETE` never holds a rewrite. A rewrite that passes leaves no
    `holdReasons` (the `AICAM_NARRATIVE_EDITED` event keeps them as `holdsBefore`), and the row's `figureAttribution` is
    always the latest text's. An edit of a DRAFT section runs no hold (a known gap).
  - **Request type.** The memo's request type is a renewal only through the figures package's `renewedFrom`
    (`RenewalPackReads.renewalOf`). A copy of another counterparty's deal is derived as a deal with no prior, the copy
    named in `derivation.renewalSource`.
  - **Module egress.** AI CAM's settings API refuses a model host off `CAM_LLM_EGRESS_ALLOWED_HOSTS` (loopback by
    default, passed by `cps-run.sh`), including `llm_provider: anthropic` unless the host it calls (`ANTHROPIC_BASE_URL`,
    else the SDK's public default) is listed (422 `validation_error`). Airgap `MODULE_AICAM` judges the same hosts.
  - Nothing here moves a figure of record (`e2e_cam_guardrails`, on `aicam_answer_stub.py` and the synthetic
    `fixtures/adversarial-pack`).
- **Auto-scoring's OpenAI-compatible lane is OFF as shipped** (U5c). `AUTOSCORING_LLM=openai-compatible`
  (`cps-run.sh`) calls `AUTOSCORING_LLM_BASE_URL`, and only a host on `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS` (loopback
  by default, an exact match, checked at boot and before every call; no proxy, no redirect, https off loopback). The
  label (`AUTOSCORING_LLM_MODEL_LABEL`) is what every artefact and CPS's snapshot carry; the server's model name goes
  only in the request body and is scrubbed, as a token and by structure, from stored errors and failed raw bodies.
  Airgap `MODULE_AUTOSCORING` judges the same rules. It runs through `modules/autoscoring/cps-run.sh` only; the
  container image (`docker/Dockerfile.autoscoring`) still accepts only its earlier `AUTOSCORING_LLM` values, an owner
  follow-up (U5c Q1).
- **AI telemetry is the ledger and the gates, priced by provider + model LABEL, and a rate without a denominator is
  Not stated** (Theme C4). The ONE ledger (`llm_usage`) carries per row `model_call`, `model_label`, `abstention_kind`
  and `confidence` (all nullable; a pre-C4 row states none). An abstention a capability decides WITHOUT a model call is
  one row through `LlmClient.recordAbstention(cap, subjectRef, abstention)` (ABSTAINED, `modelCall=false`, the effective
  provider, 0 tokens) — never an audit-trail count — and `/summary`'s `calls` / `abstainedCalls` exclude it
  (`noCallAbstentions`), so the recorded lane's "every call a replay hit" check holds. A capability that states a
  confidence for its output reports it with `LlmClient.reportConfidence(cap, c)` right after the call. Cost: the
  maker-checker `LLM_PRICE` master, key `<provider>:<modelLabel>`, `{inputPer1k, outputPer1k, currency}`; the label is
  `helix.llm.model-label` (`HELIX_LLM_MODEL_LABEL` via `config/llm.yml`) / LLM_CONFIG `modelLabel`, a capability on its
  own `capability-models` override is unlabelled, a replay's label is its cassette's. Never key a price by the
  provider's model identifier. The aggregator `GET /decision/api/ai/telemetry` states cost in ONE currency with a basis
  (`SINGLE_CURRENCY`, `NOT_STATED` when any model call has no price or label, `NO_MODEL_CALL`, `FX_UNAVAILABLE` for two
  currencies — never 0, never added). Human rates come from the gates' own audit events (`AiHumanGates`): a NEW human
  gate over AI output states `modelDrafted` (the output's own flag) and, when the confirm takes edits, `edited` on its
  event detail, and is added to `AiHumanGates.GATES`; rates are over model-drafted outputs. A source that cannot be read
  is `NOT_STATED` with its reason, never zero calls. `e2e_ai_telemetry`.
- **Evaluation thresholds are governed configuration; only first-pass output is scored** (Theme C5,
  `docs/EVAL-HARNESS.md`). `scripts/eval_harness.py --dataset <dir> [--provider-lane none|recorded|live]` drives the real
  APIs through the gateway and reads its thresholds from the `EVAL_ACCEPTANCE` master (one record per metric, a ratio in
  [0, 1] or `REPORT`; seeded ILLUSTRATIVE) — never a threshold in code. Every metric is pooled AND per stratum: a stratum
  that fails fails the metric, a thin stratum is INCONCLUSIVE, no threshold is NOT_ASSESSED, abstention is REPORTED. It
  refuses a stack on another lane (exit 2), measures on its own probe applications, and asserts the measured steps wrote
  nothing to a figure of record. The shipped `scripts/golden_datasets/synthetic_v1` is SYNTHETIC and labelled so; a
  bank's dataset follows the same `helix.eval.dataset/1` format. `e2e_eval_harness`.
  A measurement outside the harness (`e2e_scanned_ocr` part C) assesses through `eval_harness.stratum_verdict` /
  `metric_verdict`, never a second copy of the rules.
- **Every stored document is scanned and checked; only a quarantine changes anything** (E1, helix-common
  `dms/integrity`). `DocumentStoreService.store` runs `DocumentIntegrityService.check` in its own transaction: the malware
  scan (`helix.dms.scan.provider` builtin | command | http, or a bank's `MalwareScanner` bean; the built-in EICAR /
  executable check always runs first and reports `NO_KNOWN_SIGNATURE`, never CLEAN; an HTTP scanner's host must be on the
  `SCAN` egress channel — `helix.llm.egress.scan-allowed-hosts` or an `LLM_EGRESS_ALLOWLIST` record naming SCAN; a scan that
  could not run is `NOT_SCANNED` and quarantines under `helix.dms.scan.fail-closed`, default true), PDF tamper indicators
  (`PdfForensics`), the UDIN (`CertificateCheck`; `helix.dms.udin.provider` none = NOT VERIFIED) and the validity read
  (`DOCUMENT_VALIDITY_RULE` master, `ValidityRules` falls back to its seeded defaults labelled `BUILT_IN_DEFAULT`). Findings
  are advisory with evidence (`audit.engine`), never a verdict. A QUARANTINED or REJECTED document is refused 409 by
  `retrieve` / `retrieveInternal` / the watermarked copy, its text is not extracted (method `QUARANTINED`) and doc-intel /
  collateral extraction refuse it; a caller reading stored bytes for their content asks `notServedBecause(id)` first. A
  disposition is a named person's act outside the write transaction (X-Actor 400, reason 400, non-person 403, the uploader
  403, soft gate `document-integrity-disposition`); a matched signature can only be rejected. A document stored before E1
  reads NOT_CHECKED, never clean. The stored bytes never change: `/watermarked` is a copy carrying the original's sha256.
  Text for any service goes through helix-common `DocumentText` (PDFBox now sits on helix-common; origination's
  `TextExtractionService` delegates its PDF / text branches to it and keeps OCR). `e2e_document_integrity`.
  - **Images** (U5 lane f). JPEG / PNG files are read by helix-common `ImageForensics`, which is chosen by the bytes' magic and never by the declared type. Bytes that also carry `%PDF-` in their first 1024 bytes, and any image file declared a PDF by name or content type (`DocumentText.isPdf`, the test that sends bytes to PDFBox, which loads a declared PDF with no header), are read by `PdfForensics` too. Its findings, one non-blocking `IMG_EMBEDDED_PDF` WARN and `checks.tamper.pdf {coverage}` are added where PDFBox reads the bytes with at least one page (text, or a scanned page; a parse failure or a load with no page does not count), or where `PdfForensics` finds PDF structure: an object its parser matches, or a `%PDF-` / `%FDF-` header anywhere. Both are decided before the image walk, whose budget counts the `pdf` key. So a plain image named `.pdf` adds nothing, and a PDF body its object pattern cannot match (NUL between the tokens, object numbers over 7 digits) keeps its raw-byte findings wherever PDFBox reads a page of it. The indicators:
    - editor software from EXIF Software, XMP CreatorTool or history agents, PNG text, or a Photoshop APP13 block: INFO (a listed editor counts only as a whole word, and a version may follow);
    - modification more than 24 h after capture: WARN;
    - modification before capture: WARN beyond 60 s for a JPEG; beyond the 24 h zone tolerance for a PNG and for a JPEG pair of one zoned and one zone-less date (`dateZones: MIXED`);
    - data after the image end: WARN unless the file itself declares it (an MPF index reaching the end of the file, an XMP container whose lengths sum to it, a motion photo's `MicroVideoOffset` equal to it, or a Samsung SEF trailer whose blocks tile it exactly, alone or after the MPF / container items) or it is at most 4096 bytes of padding; the declarer is labelled `trailerDeclaredBy`. An undeclared trailer's `IMG_DATA_AFTER_END` states the trailing bytes' length (`trailingBytes`), whether they start with an SOI marker (`startsWithSoi`) and at most their first 8 bytes as hex (`startsWithHex`); the trailer's text is never quoted;
    - PNG CRC and chunk-order anomalies: WARN;
    - a declared-vs-detected type note: INFO;
    - two INFO notes: standard (IJG) quantisation tables on an image whose EXIF Make / Model names a device, and an EXIF thumbnail whose aspect differs from the image's.

    Compressed PNG text is inflated at most 64 KB per chunk and 262 144 bytes per file (`inflatedBytes`). The tamper map is capped at 1400 characters as stored, `pdf` included: summary keys are dropped and `summaryTruncated` is set. A structure the walk cannot follow is one INFO `IMG_STRUCTURE_UNREADABLE` (coverage INCOMPLETE): never clean, never a tamper finding, and it states no absence. No image finding blocks or quarantines. GPS / owner / serial / author metadata is reported only as present; a personal PNG keyword counts as present even when its compressed body does not inflate. XMP is scanned as text, never parsed as XML. `e2e_image_forensics`.
- **OCR languages are governed, and a UDIN leaves only to an approved relay** (U2 lane c). Tesseract gets `-l` only
  from an ACTIVE `OCR_LANGUAGES/DEFAULT` (helix-common `OcrLanguages`, a closed code table); the argument is built from
  the table's values, never the payload. The record is global: a jurisdiction is 400 at submit, bulk and approval
  (`OcrLanguages.requireGlobal`, beside `CbsEndpointPolicy.requireGlobal`), and one held from before the guard reads
  AMBIGUOUS. The list is read strictly BEFORE the write transaction (`TextExtractionService.ocrLanguagesBeforeStore`),
  only on a tesseract deployment and only when an image or PDF is among the documents (the upload, a channel intake, a
  mail accept): unreadable is 502 `OCR_LANGUAGES_UNREADABLE` with nothing written; an invalid or ambiguous record
  stores the document with no OCR and says why; with no active record the command is today's. A NEW path that stores
  and extracts a document inside a transaction reads the list before it and passes it in. The Indic glossary pairs ship
  inactive in `IndicGlossarySeeds`, never in `defaults()`. `helix.dms.udin.provider=http` posts only
  `{udin, membershipNumber}`, only to a host on the SCAN channel, checked once per document (one
  `UDIN_EGRESS_REFUSED`), within one time budget per document that the egress check is spent from; redirects are never
  followed, and an unclear answer (a key named twice, trailing text) is NOT_VERIFIED. A document quarantined
  NOT_SCANNED still sends its UDINs (follow-up). `GET /origination/api/doc-intel/ocr` states the provider and the
  decision, never the command path. `e2e_indic_documents`, `e2e_scanned_ocr`, `e2e_udin_verification`.
- **A policy-library answer cites or abstains** (F1, decision-service). Only PUBLISHED / SUPERSEDED versions in force on
  the as-of date are retrieved (`PolicyLibraryService.inForce`); BM25 with the `MIN_COVERAGE` gate decides relevance, so an
  out-of-library question is ABSTAINED with no model call. The model's draft is shown only when every sentence carries a
  `[Pn]` marker naming a retrieved passage and every figure it states is in a cited passage (`PolicyRetrieval`); otherwise
  the platform abstains and the draft is discarded. Passages reach the model only through `PromptFence.document`; a
  passage with instruction-like text is flagged at upload and on every answer. Publish / reject: publisher ≠ uploader
  (403). Nothing in the library writes a rule pack, master, figure or status. `e2e_policy_library`.
- **One citation rule for every cited answer** (F1–F3). `CitedAnswerCheck` (on `PolicyRetrieval`'s sentence / marker /
  figure machinery) decides whether a draft is shown: every sentence ends with a `[Pn]` marker, every marker names a
  passage that was retrieved and sent, every figure is in a passage the sentence cites — else ABSTAINED (by the
  platform) and the draft is discarded. The policy library, the decision memory (questions and the analytics narrative)
  and the company narrative all use it; a NEW cited-answer feature reuses it and BM25 rather than writing a second one.
- **Hybrid retrieval ranks, it never answers** (U5 d, decision `retrieval/`, helix-common
  `retrieval/HybridRetrievalPolicy`).
  - The policy library, the decision memory's questions and the deal-documents Q&A may fuse BM25 with a LOCAL embedding
    (RRF), only under three keys:
    - the boot embedder `helix.retrieval.embedding.provider` (`none` as shipped | `bundled`, the pinned deterministic
      `helix-concept-hash/1`, its lexicon checked by sha256 at boot; `http` refuses to boot as not built);
    - the AI_GOVERNANCE capability `retrieval-embedding` (OFF as shipped, fail-closed; off = BM25 byte for byte, no
      policy read; separate from each feature's drafted-answer capability, which gates only the model draft);
    - the maker-checker `HYBRID_RETRIEVAL/DEFAULT` (global: a jurisdiction is 400 at submit and approval,
      `HybridRetrievalPolicy.requireGlobal`; `enabled` false as shipped; mode SHADOW | ON; the fusion method, `k`,
      weights with `bm25` > 0, similarity floor, depth and embedding budget).
  - The BM25 coverage gate is still the only abstention gate: dense ranking never opens it, and every answer passes
    `CitedAnswerCheck` or abstains.
  - `none` reads nothing and adds no key.
  - An unreadable, absent, scoped or invalid policy, an unlisted feature or an unmatched embedder is BM25 only,
    labelled, never a refusal. A model embedder (not built) goes through `GovernedLlmClient`.
  - No vector is stored.
  - A new feature that ranks passages reuses `HybridRetrieval.retrieve`. `e2e_hybrid_retrieval`.
- **The decision memory is a derived index, read within the reader's scope** (F2, decision V99.8.40).
  `DecisionMemoryIndexer` copies each DECIDED decision, decided amendment and relationship closure from the rows of
  record (the proposal VERSION of record = the latest signed off by the decision time, else the latest generated by it)
  and the owners' reads, rebuilt by fingerprint; nothing of record lives there. Scope is RBAC, never a name rule:
  `decision-memory-bankwide` reads every entry, `decision-memory-own-book` (RM) the counterparties whose `rmId` is the
  reader — read LIVE, so an accepted reassignment moves it — plus what they routed, decided or voted on;
  `decision-memory-own-unit` the deals booked in the reader's unit (U3 lane b); neither is 403. An entry outside the
  scope is a 404, and is counted only in `status.index.entries` and `precedents.selectionRule[].excludedCount`
  (whole-index counts; a follow-up, U3 lane b §7). An amount band names its currency (400 otherwise) and compares each
  entry in its own. Precedents reuse `PrecedentRetrievalService` unchanged. A related collateral needs a registry asset
  id, an instrument reference, or a description AND a location. `e2e_decision_memory`.
- **Company intelligence quotes owners and says NOT_STATED** (F3). `GET /decision/api/company-intel/{cpRef}` and
  `/industry/{sector}` assemble sections that are `READ` (with the gateway path they were quoted from) or `NOT_STATED`
  with the reason — never a 0. Filings and charges read the external data hub's MCA domain and the court registry its
  LITIGATION domain, from the per-counterparty panel: READ, NO_RECORD (a provider's stated absence), STALE (past its
  refresh policy, still quoted) or NOT_STATED with the panel's reason (the profile still 200); a registry answer that
  is not READ never hides a profile-stated suit (`registry` keeps its status); optional `?asOf=`; AI CAM's sector
  guide is read through `AiCamClient` as the named person (analyst role), its signed-memo peers are NOT_STATED (a
  service-only route). The narrative is drafted only from numbered facts fenced with `PromptFence.document`, cited or
  abstained, and reviewed by a person other than its requester (403). `e2e_company_intelligence`.
- **External intelligence is read, never a figure** (U3 lane c). An `EWS_TRIGGER` naming `externalDomain` (NEWS /
  LITIGATION; key `EXTERNAL_*`, closed payload, helix-common `ExternalEwsTrigger`) is evaluated by the EWS scan on the
  hub's landed record (`GET /counterparty/api/external-data/facts`) only while enabled: red HIGH, amber MEDIUM, never
  SEVERE; no landed record, an outage, a request-entered identifier or a clean STALE record is NOT_EVALUATED with its
  reason, never a pass; the rationale carries no provider text; a prior external signal is carried forward untouched,
  named under `externalCarriedForward`, while the hub is unreachable or refuses the read, the EWS_TRIGGER list cannot
  be read, or the trigger is held — only a read the hub answered replaces it; an enabled one is an ordinary EWS signal
  to every reader, the automated lane's `ews.openSignals` included. `INDUSTRY_OUTLOOK` notes (maker-checker,
  `IndustryOutlookNotes`, authored only) are quoted verbatim in F3's industry view and as fenced narrative facts,
  NOT_STATED when none. `OPPORTUNITY_SCORING.valueChainLeads.sources` may list `GSTN`: parties from a FRESH GSTN record
  of the counterparty's own GSTIN become lead candidates, no GSTIN stored. All shipped OFF; nothing moves a rating,
  price, exposure or status (`e2e_external_ews`, `e2e_industry_outlook`, `e2e_gst_value_chain`).
- **An EWS ratio that is not a figure is NOT_EVALUATED, never a pass; the masters catalogue is checked** (U1e). `POST
  /portfolio/api/portfolio/exposures/{ref}/ews/run` states each leverage / coverage rule EVALUATED / NOT_EVALUATED /
  RULE_DISABLED with its reason (absent, no ratios, no financial period, or NET_LEVERAGE's EBITDA fallback). The
  firing rules are unchanged, so signals are byte-identical while `EWS_TRIGGER/RATIO_DATA_GAP` (seeded
  `enabled:false`, illustrative) is off; enabled, it raises one MEDIUM signal naming the gaps. A new ratio rule states
  its check the same way and never reads an absent value as a default. `scripts/check_masters_catalogue.py` (CI) fails
  a seeded master type with no `Masters.tsx` catalogue entry: a new seeded type gets an entry, or an `EXCLUDED` line
  with its reason. The decline / send-back / amendment dialogs offer the governed reason codes (`ReasonCodePicker`,
  optional; an unreadable list is a DegradedNotice and the body is byte-identical without a code) (`e2e_ews_data_gap`,
  `reason_code_ui`).
- **RM next-best-action is deterministic, governed, and contacts no one** (F4). Scores come from the `OPPORTUNITY_SCORING`
  master (helix-common `OpportunityScoringPolicy`: one validator in `MasterController.gate()`, the seed, and the
  decision-service fallback labelled `BUILT_IN_DEFAULT`) — never weights in code. Every number in the policy must be
  finite: a numeric string is read as its number (except `valueChainLeads.gstnMinSharePct`, which takes a JSON number
  only), so a `"NaN"` / `"Infinity"` is refused by the check that reads it, never scored, and a new numeric key tests
  `Double.isFinite` before its range (NaN compares false with every bound).
  Each factor states weight, signal, contribution, facts and the read they came from; a factor with no data is
  NOT_STATED and contributes 0. Only the RM of record or an `RM_HEAD` reads a book or records TAKEN / DISMISSED (reason
  required, the server's score snapshot kept), and a holder of `opportunity-own-unit` reads the read-only unit book (U3
  lane b); a conversion is verified in origination (same counterparty, created after the action). Value-chain leads
  exist only when `valueChainLeads.enabled` is true (OFF as shipped) and need `value-chain-lead-approve` ≠ the proposer.
  `e2e_rm_opportunities`.
  - **PROPENSITY** (U5 lane f). An optional `PROPENSITY` factor is absent as shipped. Its grammar is closed, its numbers are held to the finite rule above, and its weight counts in the 100. It combines governed shares of two components:
    - repeat borrowing: the applications origination holds that were CREATED within `lookbackMonths` and are APPROVED / CONDITIONALLY_APPROVED / DISBURSED; an undated one is counted apart; signal min(1, n ÷ `fullAtApplications`);
    - approach response: CONVERTED ÷ TAKEN actions acted within `lookbackMonths`, whoever acted (a DISMISSED is never an approach); NOT_STATED below `minApproaches`.

    An unstated component contributes 0 and the rest are never renormalised. The factor is NOT_STATED only when no component is stated, and an origination outage leaves repeat borrowing NOT_STATED with the upstream's reason, never 0. Its extra reads run only while the factor is in force. It is never an opportunity type (`actionable: false`; an action of type PROPENSITY is 400). `e2e_rm_opportunities` §6b.
- **An external data provider is called only through the hub, only when APPROVED, and only on an approved host** (D3,
  counterparty `extdata/`, docs/INTEGRATIONS.md §2d). Never add a direct provider call elsewhere. Two keys, each
  maker-checker: the `EXTERNAL_DATA_PROVIDER` record (`approved`, licence, coverage, quota, unit cost + currency,
  `refreshDays`, the exact `host` = the baseUrl's host; `ExternalDataMasterValidator` at submit and approval) AND the
  host on the `DATA` egress channel (`LLM_EGRESS_ALLOWLIST` channel `DATA`, or boot `helix.llm.egress.data-allowed-hosts`,
  loopback by default). Every refusal before any byte leaves is a call-log row and an audit event; the registry is read
  strictly (502 on an outage). Past quota is 409 `EXTERNAL_DATA_QUOTA_EXHAUSTED` (no silent switch); the override is a
  person holding `external-data-quota-override` with a reason. Fallback follows `EXTERNAL_DATA_ROUTING` on an unavailable
  / unusable answer only (a 4xx stops the chain). Every 200 answer's bytes go into the DMS as evidence BEFORE they are
  parsed (E1; quarantined = nothing lands). Landing is one connector per domain through `IngestionGuard` (key
  `XDATA/<domain>/<provider>/<providerReference>`); GSTN / AA are handed to origination, which lands them with the shared
  `FinancialDataConnectors`. A domain with no usable answer is NOT_STATED (never an empty clean list); NO_RECORD is a stated
  absence. Nothing writes the counterparty master or a figure of record. No real provider is reachable here — the
  suites use `scripts/external_data_stub.py` on an OS-assigned port (`e2e_connector_hub`).
- **An Account Aggregator fetch runs only inside a registered, live consent of the same counterparty** (U3 lane d,
  counterparty `aaconsent/`, counterparty V109.490 / V109.491, origination V106.490, `docs/AA-CONSENT.md`).
  - **The policy.** `AA_CONSENT_POLICY/DEFAULT` (helix-common `AaConsentPolicy`, one validator in `gate()`, the seeder
    and the reader) states purposes → G3 processing purposes, FI types (only DEPOSIT landable), account types, fetch
    types, frequency and validity caps and the customer-handle pattern. It is global: a jurisdiction is 400 at submit,
    bulk and approval (`AaConsentPolicy.requireGlobal`). It ships OFF and illustrative. OFF turns the AA lane off,
    never the gate.
  - **The register.** A named person holding `aa-consent-manage` registers a consent against an approved
    `CONSENT_RECORD` (read strictly before the write; `KeyedLock("aa-consent", "handle/<provider>|<handle>")` first,
    `ux_aa_consent_handle` on both lines). The customer handle is encrypted, blind-indexed and shown masked, and
    never returned, logged, audited or exported in clear. Transitions are append-only events under `ref/<AAC-n>`;
    EXPIRED and a withdrawn CONSENT_RECORD are recorded once as SYSTEM (by the first write that meets them, or the
    `aa-consent-sweep`).
  - **The gate** (`AaConsentGate`, in the hub before any byte leaves): the consent's own AA only, its registered
    handle only, a minimised subject, the FI types / range within it. The frequency is counted on the call log
    inside ONE `lockAll` of the consent key and the quota key (rolling; a request that may have left counts).
    Every refusal is audited `AA_FETCH_REFUSED` with its code. The answer is checked against the terms in the hub
    and again in origination before it lands. AA is never served from record. A consent handle is an identifier
    of the AA domain only (400 on any other domain's request or record).
  - **Upgrading.** Before upgrading a deployment, re-author (one maker-checker edit each) every `EXTERNAL_DATA_DOMAIN`
    record whose `landingConnector` is not `AA` but whose `identifiers` include `consentHandle`, any record keyed `AA`
    whose connector is not `AA`, and any record declaring `sourceSystem` `ACCOUNT_AGGREGATOR` whose connector is not
    `AA`. After the upgrade such a record fails the registry's re-validation on every read: it is skipped with a WARN
    only and its domain stops being served (`docs/AA-CONSENT.md` §6).
  - Nothing here writes a figure of record (`e2e_aa_consent`, `aa_consent_ui`).
- **The hub's domains are a governed master, not code** (Theme U, helix-common `ingest/ExternalDataDomains`). Every
  domain is an `EXTERNAL_DATA_DOMAIN` record (maker-checker; one gate at submit, approval and on every read; the eight D3
  domains seeded byte-identical). A new source is a domain + provider + routing record: `landingConnector` FACTS
  (declared, typed facts — a required one missing is NOT_STATED, an optional one absent never 0) or SCREENING (lands
  through the existing screening connector; a failure is NOT_PERFORMED, never clear; a landing key too long for its
  column is hashed, never truncated). Identifier shapes are on the record (`identifierTypes`; refused before sending,
  the value never echoed); scope by `payload.jurisdictions` (409 OUT_OF_SCOPE). Unknown domain 400, registry down 502.
  **An identifier entered with the request is not the counterparty's** (counterparty V109.180): the call and record keep
  its type and a masked value (`subject_identifier_type`, `subject_masked`, never the clear value), it is never served
  from record, and risk refuses it as a scorecard input (409 `BUREAU_SUBJECT_NOT_COUNTERPARTY`). A scorecard factor
  `source: BUREAU` reads a bureau fact of record through `SCORECARD_BUREAU_INPUT` (INPUTS_MISSING 409 when not STATED /
  NO_RECORD / STALE; pinned in `scoreBreakdown.bureauInputs`; only a NEW rate reads). BH-CBB (Bahrain, BHD) ships
  illustrative, unsigned and inactive (`docs/JURISDICTION-PACK-BH-CBB.md`). `e2e_data_sources_config`, `e2e_bahrain_pack`.
- **The IN-RBI pack review is content; nothing in it is in force** (U2d, `config/jurisdiction-packs/IN-RBI/`,
  `docs/JURISDICTION-PACK-IN-RBI.md`). `pack-review.json` states every regulatory leaf of the seeded IN-RBI packs once:
  with its RBI source (a verbatim quote from rbi.org.in, its figure in the quote), or NOT_STATED, or BANK_SUPPLIED. It
  never holds a figure from memory. A sourced change is a `pack-patch` in the `pack-revisions` overlay. Applied, it
  drafts an UNSIGNED, INACTIVE version over the seeded v1, which stays in force until a policy signer and a different
  model-risk signer sign the draft. No overlay step signs. PAN_VERIFY and CKYC are the `identity-domains` overlay, not
  seeds: IN-RBI only, the identity policy's PAN pattern, unapproved and unconnected stubs, minimal facts, no Aadhaar.
  An unapplied base is byte-identical. `e2e_in_rbi_pack`, `e2e_pan_ckyc_domains`.
- **A provider's wire format is a closed catalogue in code, selected by the provider record** (U3 lane e,
  helix-common `ingest/wire/ExternalDataWires`, counterparty V109.500). `EXTERNAL_DATA_PROVIDER.wireMapping` is
  optional (absent = the canonical contract, byte for byte); it is validated at submit and approval (400) and again on
  every read (409 `EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN`, nothing sent). A mapping sends only its declared identifiers
  (409 `EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE`) and translates to the canonical response only after the evidence
  passed quarantine; the idempotency key stays `XDATA/<domain>/<provider>/<res.ref>`. An unknown code, unit, version,
  date or request echo is INVALID_RESPONSE naming the mapping and a field path, never a value. Provenance is
  `wireMapping` `<code>@<version>`, absent on canonical rows. Base ships SYNTHETIC mappings only and four unapproved,
  unconnected reference providers; no host, credential or licensed schema (`e2e_india_adapters_1`).
- **A wire mapping on a configured domain is checked against that domain's ACTIVE record** (U4e). helix-common
  `ingest/wire/ExternalDataWires.problem(code, Spec)`, run at submit, approval, registry read and call time. A mapping
  declares its connector kind (SCREENING / FACTS) and, for FACTS, every required fact path it emits; it sends only
  identifiers or declared identifier types of the domain. No mapping may send a date of birth (the catalogue refuses
  to load). Code tables are closed and scales are never converted. A sanctions answer a mapping cannot read is
  NOT_PERFORMED, never clean. A provider's refusal or outage text is kept only with every subject value it echoes (four
  characters or more, any case, longest first) masked before any cut (`e2e_india_adapters_2`).
- **A person's bureau report is asked only through the individuals door, on a recorded consent, and leaves only
  derived** (U4e, counterparty V109.560). An `EXTERNAL_DATA_DOMAIN` marked `personFacts` (FACTS, CREDIT_BUREAU,
  REQUEST identifiers only) is refused on every generic hub door (409 `EXTERNAL_DATA_PERSON_BUREAU_DOOR`), on real-time
  screening, as a scorecard input and as an ID&V domain. `POST /counterparty/api/individuals/{ref}/bureau` needs a
  person holding `individual-maintain` and `external-data-fetch`, the policy's `consumerBureau` block (absent as
  shipped: 409), an active role on the counterparty and, for its purpose and that counterparty, a latest
  `CONSENT_RECORD` that is GIVEN (a withdrawn latest record, under any key, is no consent), read strictly (502); it
  sends the clear ID only, is attributed to its call and re-checked under `KeyedLock("individual-bureau")`. The hub
  record is withheld (`PERSON_FACTS`) and its evidence sits under the guarded DMS subject `ExternalDataPerson`. The
  only derived fact is `bureauScore` (unstale, within `validForDays`, the pinned consent and the latest consent record
  still given). Both tables are G3 categories; no retention rule ships (`e2e_india_adapters_2`).
- **A third-party report finding is a quote on a page, and only a person other than the analyst confirms it** (E2,
  origination `reports/`). The deterministic `ReportTextParser` always runs; a model (`report-extract`, pages fenced with
  `PromptFence.document`) only LOCATES findings — one is kept only if its quote is on the cited page and the parser reads
  the claimed figure from that quote, and it never overrides a figure the parser read. Comparisons / triangulation are a
  pure read quoting both sides (`REPORT_INTEL_POLICY` thresholds; different currencies NOT_COMPARABLE; a deal collateral
  with no currency is in the deal's). Confirm / reject (`third-party-finding-confirm`, confirmer ≠ analyst) moves no
  figure of record — only a confirmed other-lender facility creates an `other_lender_exposures` row; a valuation is never
  applied (that is the revaluation's apply gate). Observations: closer ≠ responder (`report-observation-close`).
  `e2e_report_intelligence` asserts the application, collateral, facilities, spread and locks byte-identical.
- **A third-party report is requested only from an agency empanelled today** (U4 lane c, origination
  `ReportRequestService`). The optional `empanelment` block on `VALUATION_AGENCY` / `CHARGE_AGENCY`
  (`AgencyPanelPolicy`, in `gate()` and on every read) states a period (inclusive), suspensions, the kinds served and
  a rotation limit; a record with no block is `AGENCY_EMPANELMENT_NOT_STATED`, never empanelled. A request is a
  person holding `report-request-assign` and never the counterparty's RM of record, whatever else they hold (`rmId`
  read live and strictly, 502 on an outage; 403 `forbiddenAutonomy`; a counterparty with no `rmId` is not refused on
  this ground), dated by the server, refused 409 on every other verdict and on rotation (`KeyedLock("report-request",
  counterpartyRef)`, a partial unique index on one REQUESTED request per subject and kind). It pins the agency version
  and the bases, and a later suspension never cancels it. Analyse with `requestId` links the report (MISMATCH /
  NOT_OPEN before the file is read, the lock first in the transaction); without it analyse is byte-identical; a
  re-analysis's carried link is checked for kind and collateral before the file is read. A rotation refusal names
  only the agencies the same request would accept now. The next-agency proposal is deterministic and writes nothing
  (`e2e_vendor_empanelment`).
- **A translation sits beside its original; with no model the original stands alone** (E3, origination
  `CrossLingualService`, helix-common `lang/` + `dms/DocumentLayout`). Language is DETECTED, never guessed:
  `LanguageDetector` (script ranges + a small stop-word model; a figures-only block is `und` at 0). Pages keep their
  structure where the layer gives it (PDF glyph positions → rows × cells `PDF_LAYOUT`; an OCR JSON layout kept as
  `OCR_LAYOUT`; a scan the layer could not segment stays a paragraph). Each block goes through `GovernedLlmClient` fenced
  (`doc-translation`, gated by the AI capability control); the governed `TRANSLATION_GLOSSARY` (maker-checker, one record
  per pair `<src>-<tgt>`, fallback `BUILT_IN_DEFAULT`) is applied before (required renderings) and after (POST replace /
  UNSATISFIED); the confidence is deterministic (detection × glossary × figures × length × table shape) and reported to
  the ledger; every translated block says "machine translation — verify". provider `none` / capability off / a withheld
  answer = `NOT_TRANSLATED`, translated null — never a stand-in (the snippet `/translate` keeps its prompt byte-identical
  when no glossary term applies, and its `confidence` is the DETECTION's, the same on every lane). Verify / reject:
  person-only, never the requester (`translation-verify`; on `AiHumanGates`). Nothing learns: no answer or review is
  written back into the glossary. `e2e_cross_lingual`.
- **A question across a deal's documents cites a page and a block, or abstains** (E3, decision `DealDocumentQaService`).
  The corpus is origination's `GET /api/applications/{ref}/documents/corpus` (strict: unreadable = 502; a quarantined or
  textless document is listed as not searched); retrieval is F1's BM25 + coverage gate under `PolicyRetrieval.unicodeTerms`
  over each block's original AND its latest un-rejected translation; the answer passes `CitedAnswerCheck` or abstains, and
  a citation says when the cited text is a machine translation. `PolicyRetrieval.figures` starts a figure only at a
  number's start (it used to read "025" out of "FY2025").
- **Air-gapped is the default posture; `scripts/airgap_check.py` proves it** (G2, `docs/DEPLOYMENT-AIR-GAPPED.md`). Every
  egress list is loopback, every connector base-url empty, the modules' outbound fetchers off, no telemetry exporter
  built in. A local model is an OpenAI-compatible server on an internal host that IS on `HELIX_LLM_EGRESS_ALLOWED_HOSTS`.
  A NEW outbound path must be added to the posture table and to `airgap_check.py` (`e2e_airgap_check` plants each
  failure). SBOM / AI-BOM: `scripts/build_sbom.py` (the CycloneDX plugin is managed, never bound to a phase — an offline
  build must not need it); the AI-BOM lists model LABELS only and a hash per prompt site — regenerate `sbom/` when a
  prompt or a dependency changes. Each bundled font is a CycloneDX `file` component in `sbom/helix-frontend.cdx.json`
  (`build_sbom.py`); regenerate when a font changes.
- **Base names no client; an overlay is applied, never coded** (U1, `docs/OVERLAYS.md`).
  - **The content guard.** `scripts/check_client_content.py` reads every deny pattern, exclusion and allow row from
    `scripts/client_content_policy.json`; the script names no client. It matches each line with its excludeLines spans
    blanked (a `data:` URI with its base64 body, a 200-character base64 run, a lockfile integrity hash): a token inside
    a span is skipped, a token beside one on the same line is a hit. CI runs it hard (no `--report`). In base mode a
    top-level `client/` directory fails it. A client branch keeps everything in `client/<name>/`, and
    `check_overlay_thin.py` (`--no-renames`) fails any other difference from base. A client's
    `client/<name>/regression.json` suites run before the rekyc suites, which stay last (`run_regression.py`, exit 2
    otherwise).
  - **The overlay tool.** `scripts/apply_overlay.py` applies a `helix.overlay/1` manifest through the governed public
    APIs only: masters, master patches, packs, pack patches, sign-offs, preview-acks, FX and the default language. It
    never uses a SERVICE door, `auto-decision/control` or a `_test` switch. `module-setting` is NOT_PROVED (exit 2).
  - **Roles.** Each person runs only their `--role`, with their own bearer under ENFORCED (`--actor` only under
    PERMISSIVE). The tool checks HUMAN, the authority and maker ≠ checker before any write; the server still enforces
    every rule.
  - **`after` and `stages`.** An `after` step WAITS until its named steps are in force. A step outside the run's
    `stages` is SKIPPED_BY_STAGE.
  - **Stale check.** A `pack-patch` re-reads its line before the POST against the receipt's base / latest / head, and
    reads `basedOnVersion` back. A pending master-patch record that the live record has moved past is refused STALE.
  - **Production.** It refuses an `illustrative:true` payload and a seeded illustrative base.
  - **Two homes.** Generic overlays go under `config/overlays/<name>/`; a client's goes in
    `client/<name>/overlay/manifest.json` on its branch only.
  - **`JURISDICTION_AVAILABILITY/<profile>` `{onboarding: boolean}`** is global only: `requireGlobal` runs in
    `MasterDataService` submit and approve, and a jurisdiction is 400. The key is an existing profile, written exactly.
    An absent record means the jurisdiction is offered. AE-CBUAE and BH-CBB ship `false`. It hides a jurisdiction when
    onboarding a NEW counterparty and blocks nothing at the API. An IP note, like a deal, is booked under its
    counterparty's own jurisdiction, shown read-only and never picked from the onboarding list (the server does not yet
    compare an IP note's jurisdiction with its counterparty's).
  - **Reason texts.** An edited DECLINE_REASON may keep or correct a `customerTexts` language that the live record
    already carries, even once that LANGUAGE is retired. A new key, or a new record, needs an ACTIVE language.
  - **Base posture.** `e2e_base_posture` (read-only; `--live` on a merged stack; `--selftest` offline) fails any
    in-force seed not declared, exactly and with a reason, in `config/base-posture/in-force.d/*.json` (format:
    `config/base-posture/README.md`; one entry per seed, no wildcard; a pack entry names jurisdiction + type + code and
    covers every version of that line). Those files declare base seeds only. Under `--live` every `rule_packs` row
    counts whoever drafted it: an ACTIVE person-drafted new line is reported undeclared (a finding for that
    deployment, never an entry in base), and the BH-CBB unsigned / inactive check reads every BH-CBB row. A seeded,
    dual-signed pack re-signed later keeps its declaration. A NEW seed that ships in force adds its entry.
  - **Suites:** `e2e_overlay_applier`, `e2e_jurisdiction_availability`, `e2e_reason_text_languages`,
    `e2e_base_posture`.
- **Personal data is declared by its owner, acted on only on a second person's approval, and the trail is never in
  scope** (G3, helix-common `privacy/`, counterparty `/api/privacy`). A service declares its categories in code
  (`PersonalDataCatalog`: table, export / anonymise columns, retention clock, eligibility, subject link) — never from a
  master or a request, and never an append-only table (`DataProtection.NEVER_IN_SCOPE`). The masters
  (`PROCESSING_PURPOSE`, `CONSENT_RECORD`, `RETENTION_RULE`, `LEGAL_HOLD`, `PII_MASKING_POLICY`) are validated by
  `DataProtectionMasterValidator` (a rule may never act inside its own obligation; a consent names an ACTIVE purpose and
  evidence; a withdrawal is a new version). A sweep is a dry run until a person ≠ the requester approves it (a future
  as-of is a forecast, 409); the executor `POST /api/data-protection/execute` takes only the hub's service principal
  (`helix.data-protection.executors`) and re-reads the rules and holds itself (unreadable = 502, nothing touched), every
  row re-checked, every act on the append-only `dp_actions`. An erasure under a retention obligation, a legal hold or a
  live purpose is REFUSED with the reason and the request cannot be recorded FULFILLED. A DataTable column keyed by a
  field `PII_MASKING_POLICY` names is masked for a reader without an unmasked role (`frontend/src/pii.ts`; display
  only). A NEW table holding borrower-side personal data must be declared in its service's catalog. `e2e_data_protection`.
- **An individual is one encrypted record per identity, read only by people, and its facts leave only derived**
  (Theme P, counterparty `individual/`, V109.240). Name, ID, nationality, date of birth and expiry are encrypted
  (`EncryptedStringConverter`); the ID is matched only by helix-common `BlindIndex` (HMAC under a derived key) and
  shown masked — the clear ID is never returned, logged, audited or used as a lock key, and leaves only as the eKYC
  request's identifier. `KeyedLock("individual-identity" | "individual-role" | "individual-idv")` first, with a unique
  index on both lines. Every read and write is a named PERSON (`individual-maintain`; `individual-idv-verify` decides
  a check, never its recorder or requester, only the latest performed check, only while the identity is unchanged).
  The governed `INDIVIDUAL_IDENTITY_POLICY` holds ID types and online mappings (`onlineMatchNeedsReview` true). An
  online check counts only when the hub LANDED a record for THIS call (else 409 `INDIVIDUAL_IDV_UNATTRIBUTABLE`).
  Eligibility person rules (`applies`, `minPersons`, closed `PERSON_FACTS`) read the SERVICE-only
  `GET /counterparty/api/individuals/eligibility-facts` (callers `helix.counterparty.individuals.facts-callers`; on
  `ApiClientScopes.INTERNAL_ONLY`); missing evidence is NOT_EVALUATED, never a decline; a policy without person rules
  is byte-identical. A NEW door exposing derived personal facts is SERVICE-only and on INTERNAL_ONLY, and a NEW
  personal column is declared in `CounterpartyPersonalData` and masked by `PII_MASKING_POLICY`.
  A person's identity document (DMS subject `Individual`) is read — bytes and integrity reads alike, through
  helix-common `DocumentReadGuards` — only by a person holding `individual-maintain` / `individual-idv-verify`; an
  RBAC outage refuses (the posture's refusal, or 503), never a false 403 or a silently filtered list.
  `e2e_individuals`, `e2e_individuals_privacy`, `individuals_ui`.
  **People across the lifecycle** (Theme P week 4, counterparty V109.300 / V109.301). The KYC sign-off people gate is
  the policy's optional `kycSignOffGate` (shipped absent = OFF; `IndividualKycGate` is the one rule behind the sign-off
  and `GET …/individuals/kyc-readiness`): in force, every person with an active gated role reads VERIFIED (and, with
  `requireScreening`, CLEAR or DISPOSED) and every PERSON UBO node is linked, else 409 `KYC_PEOPLE_NOT_VERIFIED` naming
  references and states only; the policy is not read for a counterparty without people, and is fail closed (502) for
  one with people. People named elsewhere (profile key persons, PROMOTER holders, PERSON UBO nodes, non-counterparty
  deal guarantors) are absorption CANDIDATES: a named person links an already-registered individual through the
  ordinary link rule, never a new person, never an edit to the source; remote reads run before the locked transaction.
  Per-person screening goes only through the policy's SCREENING domain (name + nationality, never the date of birth),
  counts only when attributable to the call and only for the counterparty asked. ID-expiry reminders
  (`idExpiryReminders`, OFF as shipped) are lifecycle notices with no applicant leg, name or date. A person's connected
  exposure is EAD of ACTIVE exposures per group (GUARANTOR / CONNECTED), one currency with a basis, never summed, read
  from portfolio's SERVICE-only `POST /api/portfolio/exposures/connected` (on INTERNAL_ONLY). A new eKYC ID type is
  configuration (domain + providers + routing + mapping), not code. `e2e_individuals_lifecycle`,
  `e2e_individuals_screening`, `e2e_individuals_exposure_expiry`, `e2e_individuals_ekyc_config`,
  `individuals_lifecycle_ui`.
- **Ports 8091-8093 and 8101-8110 belong to the built-in modules** (FinExtract, AI CAM and its ten
  services, Auto-scoring). A suite that boots a private service must bind an OS-assigned free port
  (see `_free_port()` in `e2e_customer_portal.py`), never a fixed one in that range.
- **No raw JSON on screen** (UI-CONTRACT §8A). Render values through `ValueView` / `humanizeKey` /
  `plainText` (`ui.tsx`), never `JSON.stringify`, a `<pre>` dump or an object's default text. Raw JSON is
  allowed only behind an **Advanced · raw JSON** tab whose container carries `[data-raw-json-editor]`, or
  in a labelled download. Lint `no-raw-json` (`--strict`) and contract-sweep check **P10** fail on it.
- **A unit is shown only where the source declares it.** Canonical-chart lines are money;
  FINANCIAL_TEMPLATE lines show their plain number under the template's label (`pages/statement-lines.ts`);
  ratios format through the one shared table `pages/ratio-format.tsx`, pinned to helix-common
  `StandardRatios.KEYS`. Never infer a unit from a key name (`pct`, `days`, `x`).
- **Book money is stated in ONE currency with a basis.** Keep every aggregate per currency first, then
  state one figure as `SINGLE_CURRENCY`, `FX_CONVERTED` (at limit-service's governed FX, snapshot recorded)
  or `FX_UNAVAILABLE` (null + a warning). Never add two currencies as one unit. A null figure reads
  **Not stated**, never 0 (`BookMoney` in portfolio, `BookAmount` in the UI).
- **A deployment default is a `helix.deployment.*` property whose unset value is the shipped literal; the FX base is
  fixed per store** (U2 lane b, helix-common `deployment/`, limit V2.410, `docs/DEPLOYMENT-DEFAULTS.md`). Five keys:
  `jurisdiction` (`IN-RBI`), `base-currency` (`INR`), `currency-by-jurisdiction`, `currency-by-country`,
  `capital-due-diligence-jurisdictions` (the FALLBACK only: a CAPITAL_SA pack in force stating the optional boolean
  `due_diligence_required` decides, validated at draft 400 / sign-off 409, read by `CapitalEngine.dueDiligenceRule`;
  the capital trace and a RAROC case's `capitalTrace` add `dueDiligenceRuleSource` PACK / DEPLOYMENT_DEFAULT and
  `dueDiligenceRuleValue`; a non-boolean in force is 409 `CAPITAL_DUE_DILIGENCE_RULE_UNREADABLE`); read only through
  `DeploymentDefaults` (a `defaultValue` uses `"${helix.deployment.jurisdiction}"`), never a new India literal in code.
  An invalid value refuses to boot `DEPLOYMENT_DEFAULT_INVALID`, any other `helix.deployment.*` name (one Spring would
  not bind included) `DEPLOYMENT_DEFAULT_UNKNOWN`; a NEW key is added to the holder first (the planned
  `helix.deployment.profile` too, before any launcher exports it). Existing service properties win
  (`helix.portfolio.reporting-currency` still INR under an AED base). Every service of a deployment carries the same
  values (`GET /<svc>/api/platform/deployment-defaults`); when any key is SET, each boot of each service stamps ONE
  `DEPLOYMENT_DEFAULTS_BOUND` (engine, subject `Deployment/defaults`) naming every SET key and value — nothing is
  written when none is set. limit-service records its store's base on the first boot (`FxStoreBaseGuard`,
  `KeyedLock("fx-table","all")`, one `fx_store_base` row by its `singleton` unique index; a pre-existing store is
  backfilled INR / PRE_EXISTING) and refuses another (`FX_BASE_MISMATCH`, `_UNRECORDED`, `_RECORD_AMBIGUOUS`); a
  non-shipped base seeds only itself, refuses an unrated currency 409 `FX_RATE_NOT_IN_FORCE` and a blank one 409
  `FX_CURRENCY_NOT_STATED`, and stores a padded one trimmed (under INR the 1.0 fallback and the stored spelling are
  unchanged). `GET /limits/api/limits/eod/fx/base`. `e2e_deployment_defaults`.
- **Refusal and list text is for people.** An upstream failure is quoted through helix-common
  `UpstreamErrors.reason` / `refusal` (the upstream's own message, never its body). A collection in prose
  goes through `HumanText` (`list` / `sorted` / `pairs`), never a Java `toString`. A plain upstream 404
  stays a 404 naming what it does not hold; only an outage is a 502.
- **A domain service closes its own queue row** on the domain act, through helix-common
  `TaskClient.closeMirror` / `closeMirrorAfterCommit` (inside a transaction): workflow's SERVICE-only
  `POST /api/tasks/mirror/close`, as `system.<service>`, naming the human in `onBehalfOf` — never by
  completing the task as the human. A refused close is logged and stamped `QUEUE_MIRROR_CLOSE_FAILED`
  on the service's own trail, never swallowed, and never blocks the domain act.
- **The case view `GET /decision/api/case/{ref}` is a pure, fail-soft aggregation.** Each section quotes
  the existing read it names in `sources`, verbatim. A failed read makes that section (or fact)
  `NOT_STATED` with the upstream's reason — never a 5xx, never a 0 / false. It derives nothing, writes
  nothing, and is not `@Transactional`. A new case fact needs an owning service's read first;
  `e2e_case_view` re-reads every source and compares.
- **The application status is DERIVED, never typed** (P0-1a/P0-1b, `docs/LIFECYCLE-PLAN.md`). Past PRICING it moves only
  through origination's SERVICE-only `POST /api/applications/{ref}/lifecycle {event, decisionId}` (`system.decision-service`,
  written to decision's transactional lifecycle OUTBOX in the act's own transaction and delivered after commit by
  `LifecycleNotifier`, a sweep retrying what is left — `GET /decision/api/decisions/lifecycle/outbox`; origination's
  WITHDRAWN emitters use the same outbox), which RE-READS decision's history and derives the target (basis
  `LIFECYCLE`; 409 `LIFECYCLE_EVENT_MISMATCH` / 502 when unreadable; every other body key is ignored). The PATCH
  `/status` is `WITHDRAW_ONLY` by default (a human holding `application-withdraw`); `ADMIN`
  (`HELIX_ORIGINATION_STATUS_PATCH_MODE`, set only by a suite's PRIVATE boot — `run-all.sh` runs the shipped `WITHDRAW_ONLY`
  since P0-2c) is a test fixture that refuses to boot unless
  `helix.security.mode=none` (`STATUS_PATCH_FENCE`) and can never relabel a LIFECYCLE status — a private boot that PATCHes a
  fixture status must set it itself. Workflow evidence `POST /workflow/api/workflow/instances/{ref}/evidence {act,
  evidenceRef}` is likewise SERVICE-only and RE-FETCHED from the owner (attributedTo the human, completedBy the SYSTEM
  recorder); the engine closes its own `STAGE_<key>` rows whenever it closes a stage (`ENGINE_STAGE_CLOSED`, beside
  the domain mirror's `SYSTEM_MIRROR`), so assert "closed on behalf of X" by either path. Catch-up is `OFF` by default
  (`GAP_BEHIND_ACT`), `NOT_RECORDED` on run-all.sh only. D-L2 is DECIDED (2026-12-03, option (d)): PRICING closes on the
  price of record ACCEPTED by a named RM / credit officer (risk `POST /api/risk/{ref}/pricing/accept`, `pricing-accept`) and
  CREDIT_PROPOSAL on the latest proposal SIGNED OFF by someone other than its generator (decision
  `POST /api/decisions/{ref}/credit-proposal/sign-off`), both re-fetched by the catch-up like RATING (`e2e_pricing_proposal_acts`);
  KYC_CDD is unchanged and routing is not gated on either act. Neither reconcile accepts a status or evidence.
- **SQL reserved words bite**: column names matching SQLite keywords (`primary`, `limit`)
  fail at DDL time. Use `@Column(name = "is_primary")` / `dept_limit` — the codebase already
  has both fixes; copy the pattern when adding new columns.
- **Entities** use Lombok `@Getter`/`@Setter`; **DTOs are Java records**. Every
  `@SpringBootApplication` scans `com.helix` so shared audit/web beans (in helix-common) are
  picked up automatically — keep that scan base.
- **`X-Actor` header** on every write; persisted into the audit trail. A NEW human gate never defaults it: a missing
  or blank X-Actor is 400, never a seeded person's name standing in for the caller (route / decide, commentary and
  AI CAM review, FinExtract adopt, inbound-mail and registry gates already follow this). About 300 older endpoints
  still carry a `defaultValue`; it only matters under `helix.security.mode=none` (secure modes overwrite X-Actor with
  the validated identity) and they are being retired — do not copy the pattern.
- **A term's name comes from NOMENCLATURE; a form field's behaviour from FIELD_POLICY.** NOMENCLATURE (Master
  Data → Nomenclature, payload `{term, label, termPlural?, labelPlural?, active?}`, gated by `NomenclatureValidator`)
  renames a term once for every screen: the shared label points pass their text through `term()`
  (`frontend/src/nomenclature.ts`, rule in `nomenclature-rules.ts`, selftest `npm run nomenclature:selftest`) —
  `Field` label + hint, `DataTable` headers (and CSV), `Stat`, `KeyValue`, `Tabs`, `PageHeader`, `EntityPicker`, the
  confirm-dialog fields, the navigation and the browser tab title — and the server's field-rule messages use helix-common
  `Nomenclature`. A NEW label point must call `term()` too; never hard-code a rename. FIELD_POLICY (one record per
  form: ORIGINATION_APPLICATION, COUNTERPARTY_ONBOARDING, FACILITY, COLLATERAL, DRAWDOWN_REQUEST) keys each field by
  the create request's own component name: the create endpoint calls `FieldPolicyService.enforceRecord(form, req)`
  outside its transaction, and the screen renders the field through `PolicyField` (or `policyAskFields` for a confirm
  dialog). A newly governed form needs all three plus a seeded field list with no rule. `e2e_field_policy_forms`
  (API) and `frontend/e2e/nomenclature_ui.mjs` (browser) assert both.
- **Screen language is governed data; the default language is the shipped UI byte for byte** (Theme O,
  `docs/ARABIC-RTL.md`, UI-CONTRACT §10A).
  - **Masters.** `LANGUAGE` (ISO 639-1 key; `direction` decides `<html dir>`; exactly one active default) and
    `UI_TRANSLATION` (`<lang>:<namespace>`, exact English text → translation, in the language's script, no markup or
    `{{`) are maker-checker, validated by config `LanguageMasterValidator`.
  - **`term()`.** NOMENCLATURE first, then an exact whole-text lookup, else English. A NEW label point calls `term()`;
    never add a second lookup.
  - **Right to left only.** Bidi (Field `dir`, DataTable cell `dir`, `ltrFigure` on figures) applies only under RTL.
    Layout uses logical CSS (`npm run rtl:selftest`; a physical side needs `/* rtl-ok: <why> */` on its line (every
    sheet is strict; `rtl-css-baseline.json` must stay empty — an entry fails the check). A direction glyph takes the ONE class `dir-glyph` only under RTL, through
    `dirGlyph(cls)` / `<Fwd />`; a screen never writes it literally, only `ui.tsx`'s own primitives may, behind
    `isRtl()` (`npm run i18n:selftest`, run by CI).
  - **Fonts.** A new font goes in `src/assets/fonts/fonts-manifest.json` with its sha256 and licence
    (`airgap_check.py` FONTS); a print face is added to `PrintFaces`, the decision-service pom includes and the
    manifest together.
  - **Preference.** The person's language is `GET/PUT /config/api/preferences/me`: a person, `KeyedLock`
    `user-preference`, `USER_LANGUAGE_SET`.
  - **Shipped vs default (week 4).** The SHIPPED language is `en`, the code's own text (helix-common
    `ShippedLanguage`, frontend `SHIPPED_LANGUAGE`): never translated, never retired, and the shipped UI byte for byte
    whatever the default is. Every language rule (catalogue lookup, bidi, `dir-glyph`, the export variants, the
    validators' "not the shipped language") tests the SHIPPED language, never `isDefault`. The DEFAULT is the LANGUAGE
    record marked default and moves ONLY through `POST /config/api/languages/default-switch` (request → a DIFFERENT
    holder of `LANGUAGE_DEFAULT_SWITCH` (ACCESS_ADMIN, COMPLIANCE) approves; no X-Actor 400, a non-person 403; one
    PENDING switch; STALE / PENDING_RECORDS 409), which rewrites both LANGUAGE records in one transaction under
    `master-records`/`all`. A single-record default change is refused. With `en` as the default the UI is the shipped UI
    byte for byte. A notice leg / document with no preference is decided against the governed default
    (`NoticeMasterReader.defaultLanguageCode()`, throws when unreadable, so the notice retries). A seeder validates only
    a record it is about to insert.
  - **Applicant notices.** The applicant leg uses `<EVENT>_APPLICANT_<LANG>` only when its language (the counterparty's
    `APPLICANT_CHANNEL_PREFERENCE.language`, else the governed default) is not the shipped language, the template
    resolves and every reason code states `customerTexts.<lang>`. Otherwise it is sent in the shipped `en`
    (`<EVENT>_APPLICANT`): a fallback row ends `; language fallback: <why>; language: en`, and
    `LIFECYCLE_NOTICE_LANGUAGE_FALLBACK` reads "told in the shipped language (en)" — the language actually sent.
  - **Customer documents are governed text.** Clause text is `DOC_CLAUSE_TEXT` `<lang>:<clauseKey>`, global: a record
    of it or of `DOCUMENT_LANGUAGE` with a jurisdiction is 400 (submit and approval). The `en:` records are the
    pre-week-4 Java output byte for byte (`scripts/fixtures/docgen_golden_en.json`); a template naming no clauses renders
    helix-common `DocTemplateClauses.DEFAULT`, which the retirement guard counts too. A non-shipped
    `approved_facilities` states `labels`. A template is bilingual only while an ACTIVE `DOCUMENT_LANGUAGE/<lang>`
    (either direction, but only for a language whose script has a bundled print face of that direction — helix-common
    `PrintFaces`: ARABIC rtl, DEVANAGARI ltr; the direction and script are pinned on the document, absent = rtl /
    ARABIC; shipped `ar` and `hi` inactive) lists it; then the counterparty's preference, else the
    default. Missing text = English only with `languageNote`; an unreadable master 502 `DOCUMENT_LANGUAGE_UNREADABLE`.
    English edits mark the counterpart stale; confirm 409 `BILINGUAL_TEXT_INCOMPLETE`; Word / Excel 409
    `BILINGUAL_FORMAT_NOT_SUPPORTED`. The print page embeds its face as `data:` (CSP `font-src data:`). A person's clause
    text is never parsed as HTML in the app.
  - **Every sheet is strict.** `rtl-css-check.mjs` walks every `*.css` under `frontend/src` and checks each as strict
    whatever the baseline lists; a baseline entry fails the check, naming the sheet. A deliberate physical side carries
    `rtl-ok` beside a `[dir="rtl"]` mirror. `frontend/e2e/rtl_ltr_parity.mjs` proves ltr unchanged since the cut
    (re-capture with `--capture` at a cut).
  - **Catalogue.** New screens get a NEW `ar:<namespace>` (never extend a shipped one), pinned as a group in
    `i18n-pinned-labels.json`; only texts that reach `term()`, none held twice. A text written outside a label point
    stays English; `node frontend/scripts/i18n-unreached-texts.mjs` lists them per screen and component.
  - **Tests.** `e2e_arabic_rtl`, `e2e_language_default_switch`, `e2e_arabic_notices`, `e2e_bilingual_documents`,
    `frontend/e2e/arabic_rtl_ui.mjs`, `frontend/e2e/arabic_docs_ui.mjs`, `frontend/e2e/rtl_ltr_parity.mjs`.
- **Print / PDF pages run in the APP's origin.** The frontend opens them as blob URLs (`printing.openHtmlWindow`),
  and a blob inherits its creator's origin, so script there could read the signed-in user's token. Every value woven
  into document HTML is HTML-escaped (`DocGenService.h`, `CreditProposalService` builder, `CompanyRating` `esc`), and
  every print page's FIRST head element is a nonce Content-Security-Policy that runs only its own auto-print script
  (`PrintService.standalone`, `CompanyRating.buildPrintHtml`) — no inline handlers. Keep both when adding a print page. The frontend's actor
  selector drives this; the e2e scripts pass per-step actors so SoD checks trigger.
- **Maker-checker / segregation of duties** is enforced server-side in: master records
  (config); rule-pack sign-off — X-Actor is REQUIRED with no default on draft and sign-off (400);
  each control is a ProtectedAction, `RULEPACK_SIGNOFF_POLICY` (POLICY_APPROVER) /
  `RULEPACK_SIGNOFF_MODEL_RISK` (MODEL_RISK), resolved in-process from ACTOR_ROLE against the enum
  (an ACTION_ROLE override cannot widen it); signer ≠ author/importer, signer ∉ the imported
  Auto-scoring revision's created_by/published_by, policy ≠ model-risk; system/engine principals and
  AI_AGENT holders are refused as makers and signers (all `forbiddenAutonomy` 403); the ACTIVATING
  sign-off is 409 if the line's head moved since the draft (stale guard, `based_on_version`); and the
  model-risk sign-off of any inactive RATING_PD_MAP is 409 until THAT signer recorded the Calibration
  Impact Preview (`POST /api/rulepacks/{id}/preview-ack`, itself limited to an eligible model-risk
  signer); rating overrides, CAD deviations (raiser ≠ approver, L1 ≠ L2),
  covenant action approvals, FI transaction approvals, ownership transfers (the receiving RM accepts an
  ASSIGN / REASSIGN; a CLAIM is decided by the owner or an RM head, never the claimer; a head never reassigns to themself), FinExtract batch adoption (adopter ≠ spread confirmer), MER verify (verifier ≠ submitter) and MER waive (waiver ≠ owner), document-integrity dispositions (disposer ≠ uploader), translation verification (verifier ≠ requester), retention sweeps and erasures (approver ≠ requester / proposer), policy-library publish / reject (publisher ≠ uploader), third-party report findings (confirmer ≠ analyst) and observation closure (closer ≠ responder), company-intelligence narrative review (reviewer ≠ requester), value-chain lead approval (approver ≠ proposer), pricing-exception
  decisions (proposer ≠ approver, L1 ≠ L2), document-generation confirm-lock, commentary review,
  and CAP close (closer ≠ owner). Match this pattern when adding new approval flows — and use
  `ApiException.forbiddenAutonomy(...)` (403) for SoD violations, not a generic 400.
- **The AI / advisory invariant** (most important): no advisory engine, optimiser, drafter, or
  extractor may mutate an authoritative figure. The pattern is:
  1. Persist a separate, advisory entity (e.g. `RagAssessment`, `MacroImpactAssessment`,
     `PricingException`, `DocExtraction`, `ProposalCommentary`, `GeneratedDocument`).
  2. Mark it `advisory = true` and stamp `audit.ai("<capability>", "<EVENT>", ...)`.
  3. Provide a human-gate transition (CONFIRMED / APPROVED / REJECTED) that stamps `audit.human`.
  4. Add an e2e assertion proving the authoritative figure is unchanged after the advisory
     run (see sections 37, 40, 41 in `scripts/e2e_smoke.py` for the template).
- **Regime-specific values live in rule packs** (config-service), never in code branches.
  When adding a new computation parameter, add it to the relevant pack type's payload and
  read it via the consumer's `ConfigClient` (or `ConfigMasterClient` for masters).
- **Cross-service calls** use `RestClient` (not Feign). For new clients, follow the existing
  pattern: try the call, on failure log a warning and return a conservative fallback or
  `BAD_GATEWAY` — never silently swallow.
- **Canonical connector ingestion** (`com.helix.common.ingest`) is the contract for any new
  source-system feed: `Envelope<RAW>` → `Connector.validate/map` → `IngestionGuard` (idempotent
  on `(source, idempotencyKey)`) → domain persistence → `Ingestion.Result` (with warnings).
  Reference adapters: screening-vendor → counterparty, core-banking → exposure (and → account conduct, D2), the bank's internal rating system → rating of record (D1), and the external data hub's eight domain connectors (D3).
- **Canonical outbound exports** (`com.helix.common.export`) is the symmetric contract for any
  new downstream feed: assemble typed records into `Export.Envelope.of(destination, feedType,
  idempotencyKey, version, records)`, persist as an `ExportBatch` keyed by idempotencyKey
  (per as-of day), and stamp `audit.engine("EXPORT_GENERATED", ...)`. Re-running the same
  as-of day must return the existing batch.
- **JSON Map<String, Object> persistence** uses `@Convert(converter =
  JsonAttributeConverters.MapConverter.class)` + a sized `@Column(length = ...)`. Use
  `StringListConverter` for `List<String>`. Anything more complex needs a converter or a
  child entity.
- **Reason codes, scoped DOA levels, stage `when`, template variants are optional overlay keys** (Theme K). The
  `DECLINE_REASON` / `RETURN_REASON` / `AMENDMENT_REASON` masters validate an optional `reasonCode` on decide (DECLINE
  only), send-back and amendments. A DOA_MATRIX level, a WORKFLOW_DEFINITION stage `when` and a DOC_TEMPLATE_MASTER
  `variants[].when` use ONE selector (helix-common `DealSelector`; stage / variant selectors are CLOSED — an unknown key
  is 400); first match wins; absent keys are byte-identical to before. A scoped DOA level may only RAISE the
  authority the ladder gives (`routingBasis.scopedDoaLevel`), and a template variant `when` naming scheme / sector is 400. Workflow `facts` are accepted only from a SERVICE
  principal. `e2e_config_dimensions`.
- **A DOA level can be scoped by org unit; a deal's placement is read only by routing, the org roll-ups and the unit
  scopes** (U2a, helix-common `org/OrgUnits` / `OrgPlacement`, `DealSelector`). The selector keys `orgUnits` /
  `orgLevels` sit OUTSIDE `keys()`: the default `closedProblems` / `problems` refuse them ("not evaluated on this path:
  it needs the deal's placement"), and only a caller passing `orgEvaluated = true` (the DOA_MATRIX level) accepts them
  (a stage `when` or a template variant naming one is refused; workflow pools read no placement). A deal is placed by
  its APPLICATION's `branchCode` through `OrgUnits` (ORG_STRUCTURE / ORG_UNIT read live, no cache, 502
  `ORG_UNITS_UNAVAILABLE`), never by a name rule and never by the counterparty's home branch; an unplaced deal matches
  no org key. A level naming them is refused at
  draft / sign-off on an unknown or retired unit, a wrong level or `orgLevels` alone, only RAISES the authority (at
  the same committee-class authority as the ladder's, its quorum may not be lower: draft 400, sign-off 409, and
  routing raises it for an older pack), and records `routingBasis.orgPlacement`. A route's committee terms (flag,
  quorum, label, composition) come only from a level that APPLIES to the deal: the matched scoped level, else the
  first level naming the authority that is unscoped, or scoped and in scope and in band (`DoaRouter.termsLevel`); a
  pack with no scoped level routes byte-identically; routing, the exposure-norm preview and the facility / servicing
  amendments read the placement strictly (502 `ORG_PLACEMENT_UNAVAILABLE`, nothing routed) only when the pack declares
  such a level, so a pack without one is byte-identical. `PIPELINE_BY_ORG` / `DECISIONS_BY_ORG` / `TASKS_BY_ORG` roll
  up by unit under the base datasets' scopes; the `-own-unit` scopes that read the placement are U3 lane b's (below).
  `e2e_org_routing`, `e2e_org_rollups`.
- **Eligibility is deterministic and blocks routing only when a policy applies** (H.1, origination V106.110).
  `ELIGIBILITY_POLICY` (schema in helix-common `EligibilityPolicySchema`), append-only `eligibility_assessments`, 409
  `ELIGIBILITY_NOT_MET`; a SOFT override needs `eligibility-override`, a person, never the RM of record, a current
  fingerprint. `e2e_eligibility`.
- **The automated decision lane declines, and approves only under APPROVE_AND_DECLINE** (H.2/H.3, week 3).
  - **The pack.** `AUTO_DECISION_POLICY` (validator: OFF / SHADOW / DECLINE_ONLY / APPROVE_AND_DECLINE, closed vocabulary, advisory sources refused) runs inside `DecisionService.initiate` before DoA routing, under the route lock + `KeyedLock("auto-decision", ref)`.
  - **What an approving scheme states.** Every evidence item plus `pricingAccepted` / `noDeviations`, `approveCaps {maxAmount, maxTenorMonths, maxPd, maxAuthority}` (never committee-class), at most 20 `standardConditions`, and `AUTO_APPROVE` in `qaSampleOutcomes`.
  - **Activation.** An APPROVE_AND_DECLINE version activates only when every approving scheme ran in an earlier dual-signed DECLINE_ONLY version of the same line (409 `AUTO_DECISION_ROLLOUT_ORDER`).
  - **When the lane approves.** Only with eligibility exactly ELIGIBLE, within the caps, on a dry DoA tier (`DecisionService.dryApprovalTier`) no higher than `maxAuthority` and not norm-lifted, and never over a standing approval (read as `StatusOfRecord` reads it) or a person's pending round. Otherwise it REFERs: `APPROVAL_CAP:` / `APPROVAL_ELIGIBILITY:` / `APPROVAL_AUTHORITY:` / `STANDING_DECISION:` / `IN_PEOPLES_HANDS:`, and routing is byte-identical.
  - **The write.** An approval is `decisionMode AUTOMATED`, `decidedBy policy:<code>@<v>`, `authorisedBy` the two signers, delivered through the lifecycle outbox, principal `system.auto-decision` (declared SERVICE); standard conditions make it CONDITIONAL_APPROVE with SANCTION CPs.
  - **Reversal.** An approval is overridden only before CAD (409 `AUTO_APPROVAL_IN_CAD`) and only to DECLINE / CONDITIONAL_APPROVE; it is never appealed. Its applicant leg is held like a decline's; the release is 409 `DECISION_UNDER_REVIEW` while people hold a later round (pending, or sent back), and 409 `DECISION_SUPERSEDED` once a later decision supersedes it.
  - **Workflow.** APPROVAL closes on the re-fetched `CREDIT_DECISION_DECIDED_BY_POLICY` admission.
  - Never add a decide-as-system endpoint; the UI shows `DETERMINISTIC · POLICY`, never an AI badge (UI-CONTRACT §3.8). `e2e_auto_decisioning`, `e2e_auto_decision_approve`.
- **An automated decline is reversed only by people, append-only** (H.4, decision V99.8.150).
  - **Override** `POST /decision/api/decisions/{ref}/auto/override`: a person with authority at least the tier the case
    routes to NOW (a lock-free dry route, `DecisionService.evaluateReversalRoute`, re-checked under the lock), within the
    pack's `overrideWindowDays`, never the RM of record, never a signer of the pinned OR the in-force pack. It decides
    through the ordinary route + decide path; the new row carries `supersedesDecisionId` / `autoReversalId`.
  - **Appeal** `…/auto/appeal`: the RM of record (read live) within `appealWindowDays`, one open appeal, routed to people.
  - **Workflow first.** The human route goes ahead only once workflow has applied the reopen (`AUTO_DECISION_REVERSED`
    evidence EVIDENCED / ALREADY_EVIDENCED / NOT_CONFIGURED); otherwise the reversal is ROUTE_FAILED and the caller gets
    `WORKFLOW_NOT_REOPENED` (502, or 409 when workflow refused). An OPEN reversal no decision names after
    `ABANDONED_AFTER` (15 min) is recovered as ROUTE_FAILED under the route lock by the next override / appeal / release.
  - **Taken over means people.** A re-route of a deal with any superseding row never runs the automated lane in a
    deciding mode (REFER, nothing written); SHADOW still records. Origination treats a superseded AUTOMATED decline as
    non-binding.
  - **Applicant notice.** The applicant leg of an AUTOMATED decline is HELD (route flag `holdApplicantWhenAutomated`,
    default true) until a named non-signer releases it (`…/auto/release-notice`, retryable while PENDING / FAILED /
    NOT_SENT). `AutomatedDeclineNoticeGate` keeps holding while the decline is superseded or a reversal is OPEN / ROUTED,
    whatever the flag. The text is the DECLINE_REASON `customerText`. `e2e_auto_decision_override`.
- **An AUTO_DECISION_POLICY that decides anything activates only after its preview** (H.6).
  `GET /decision/api/auto-decision/preview?packCode=&version=` (on the gateway's decision-service-long route) runs the pack
  over the bank-wide decision memory: an agreement matrix and the approved deals it would decline, with later
  performance. It writes nothing and makes no model call. On the DECISION_OF_RECORD basis, pricing facts are NOT_STATED
  (a stored 0 / false is not a price), so a pricing rule REFERs. The run has a time budget
  (`helix.decision.auto-preview.time-budget-seconds`, 45) and a 500-case cap, both stated on the answer, and lists
  upstream outages (a failed service is not read again). The model-risk sign-off of an inactive version above SHADOW is
  409 until that signer recorded it (`preview-ack`); an ack of a TRUNCATED preview (`PREVIEW_TRUNCATED`) or one whose
  run hit an outage that affects the rule facts (`PREVIEW_INCOMPLETE`; a later-performance outage alone does not) is
  refused. A suite that activates such a pack records the ack first.
  `e2e_auto_decision_preview`.
- **A sales channel is an API client, never a person, and its application is a prospect the bank adopts** (Theme I,
  origination `intake/`, counterparty `ChannelIntakeService`, docs/INTEGRATIONS.md §2e).
  - **The door.** A channel delivers only through `POST /origination/api/intake/applications`, a canonical
    `helix.intake/1` envelope.
  - **Who may call it.** Its principal is an `apiclient.<id>` named on the maker-checker `CHANNEL_INTAKE_POLICY/<CHANNEL>`
    (validated at submit, approval and read; shipped OFF). A person or `system.*` is 403.
  - **Idempotency.** It is idempotent on (channel, external ref): the local write is one transaction whose first
    statement is the guard key's `KeyedLock` (no lock held across the counterparty call; the counterparty door is
    idempotent on its own guard per intake ref). Every refusal writes nothing.
  - **Documents** go through `storeAsService` (E1 scanned; a quarantined one is NOT_ACCEPTED). They count without a
    person; a person holding `channel-intake-review` may correct a type with a reason (the declared type kept beside it).
  - **The customer** resolves by (channel, customer ref), else exactly ONE identifier match, else a NEW PROSPECT with
    no RM of record. A name-only match never links: it is a `CHANNEL_DUPLICATE` notice. A dropped / discarded prospect
    under the customer ref is reopened as a fresh draft (checks and adoption again), unless the negative list hits now
    (read STRICTLY before the write: an outage is 502, never a pass). A match held outside the policy's jurisdictions
    never links, and a match to a CLOSED relationship is flagged on the bank's record only (`RELATIONSHIP_CLOSED`).
  - **Adoption.** A channel prospect is approved only after a bank person holding originate adopts it with a reason.
    The adopter is the maker, so another person approves. The RM arrives only through the ownership handshake.
  - **What the channel sees.** Statuses only, never a negative-list, screening, KYC, eligibility, rating or RM fact;
    each document's receipt is what the channel was told at intake, while the bank's reads add its live integrity state.
  - **Bank reads** are person-only behind `channel-intake-review` and on `ApiClientScopes.INTERNAL_ONLY`.
  - Suites: `e2e_channel_intake`, `e2e_channel_intake_safeguards`, `frontend/e2e/channel_intake_ui.mjs`.
- **The bank's own application page is the first-party channel PORTAL** (U3a, origination `intake/Portal*`). It has
  anonymous doors under `/origination/api/portal/applications` (form, captcha, submit, status, more-documents), the
  only other token-less gateway prefix, on the `origination-service-long` route. The browser's 256-bit tracking code,
  in POST bodies only, is the credential and the idempotency key (its digest is the external ref). The submit needs a
  CAPTCHA: with provider `none` the page is closed (`PORTAL_CAPTCHA_NOT_CONFIGURED`). It runs the existing intake
  in-process as `apiclient.portal.first-party`, a principal no API client can hold, and that `ChannelIntakePolicy`
  pins to PORTAL. PORTAL never takes an instant decision, a scheme or a customer ref, and no API client or person
  delivers, reads or labels as it (`PORTAL_FIRST_PARTY_ONLY`, `PORTAL_CHANNEL_RESERVED`). An identifier the applicant
  typed never links (`SELF_ASSERTED_IDENTIFIER`: always a new prospect), and an unadopted portal prospect never takes
  another channel's link (`SELF_ASSERTED_UNADOPTED`), nor a CRM pull's (`pull-borrower` / `pull-batch` set it aside
  as an advisory candidate). A missing document is sent later only while the application is INTAKE and reads
  INFORMATION_REQUIRED, only a type still required, within the cap, under `KeyedLock`
  `portal-application-documents` + `channel-intake-doc-type`. The bank reads the page's state at
  `GET /origination/api/channel-intake/portal-posture` (`channel-intake-review`, a person). `e2e_portal_application`,
  `portal_application_ui`.
- **A channel's instant decision runs only the automated lane, and the channel sees only what the applicant would be
  told** (H.7, decision `ChannelDecisionService`, V99.8.210, V99.8.260).
  - **The request.** `POST /decision/api/channel-decisions/{ref}`: the channel's principal, and no steering keys.
  - **When it routes.** It routes only when the deal is ready (nine readiness items, each with its source). Then it
    calls `DecisionService.routeAutomatedOnly`, which never routes to people: a REFER leaves routing to the RM
    byte-identical.
  - **Showing an automated outcome.** It is shown only when `AutomatedDeclineNoticeGate` would send (or sent) the
    applicant notice, for a decline and an approval alike: the gate's verdict on the decided notice, its decision-row
    verdict when no notice row states the decision (fail closed); otherwise, under review or when either cannot be
    read, the channel sees IN_REVIEW. Facts are `APPLICANT_VARS` only.
  - **One request at a time per application.** A per-reference gate with a bounded wait (the policy's latency budget)
    serialises requests: a second one is answered BUSY within its budget, routing nothing, and a request on facts
    already evaluated is answered from that evaluation (`REPEAT_OF_REQUEST`), never a second lane run.
  - **The record.** Every request is a `channel_decisions` row with latency against the policy's budget; over budget
    changes no outcome.
  - **Never add** a decide or route door for a channel principal.
  - Suites: `e2e_channel_instant_decision`, `e2e_channel_decision_safeguards`.
- **An indicative quote is recorded, never a decision** (H.7, decision V99.8.220).
  - **Endpoint and who may quote.** `POST /decision/api/auto-decision/quote`: a person holding `auto-decision-quote` (RM, RM_HEAD, CREDIT_OFFICER, CREDIT_HEAD).
  - **What may be entered.** Facts only: an unknown key, a non-numeric figure, a non-standard ratio and any evidence flag are 400.
  - **How it is evaluated.** `AutoDecisionEvaluator.quote` runs over the pack in force (read strictly, 502), reporting every evidence item `TO_BE_EVIDENCED`.
  - **What it records.** An append-only `auto_decision_quotes` row (`ADQ-<id>`, a fingerprint over the entered facts and the pinned pack + eligibility records), read back only by its quoter (404 otherwise). Replay writes nothing.
  - **The print page.** `PrintService.indicativeQuote`, escaped, with the nonce CSP first, headed INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER.
  - **Invariant.** It writes no decision, automated row, eligibility assessment, outbox row or notice (`e2e_auto_decision_quote` counts them).
- **The automated lane has a kill switch, a QA sample and a drift alert, all deterministic** (H.5, config V2.160,
  decision V99.8.160).
  - **Switch.** `AUTO_DECISION_CONTROL` (scope ALL / PACK / SCHEME; it absorbed `AUTO_DECISION_SUSPENSION`, now refused)
    is written ONLY through decision-service `/api/auto-decision/control`; the generic master submit / bulk / approve /
    reject of either type is 400, config's store is SERVICE-only. One person holding `auto-decision-suspend` (CRO,
    CREDIT_HEAD) suspends at once under the credit-route lock; resuming is maker-checker (`auto-decision-resume`,
    requester ≠ approver). Unreadable = suspended (REFER). The `/control/_test` fault switch exists only with
    `helix.auto-decision.control.test-fault-enabled` (run-all.sh only).
  - **QA.** A decision is sampled when SHA-256(`helix.auto-decision.qa|<id>`) < the PINNED pack's `qaSampleRate` and its
    outcome is in `qaSampleOutcomes`: one `AUTO_DECISION_QA` WorkItem (the governed pool's slaHours), opened under
    `KeyedLock("auto-decision-qa-review", id)`. Confirm / flag (`auto-decision-qa-review`, a reason, never a signer of the
    pack) closes it via `closeMirrorAfterCommit`.
  - **Monitoring / drift.** `GET /decision/api/auto-decision/monitoring` states every rate with numerator + denominator
    (NOT_STATED with none); REFERs the switch or an unreadable reason-code register caused are counted apart
    (`referredByRegister`), never as policy behaviour. Drift reads only the pack's `driftThresholds` and alerts once per
    metric per day (`auto-decision-drift` sweep). `e2e_auto_decision_monitoring`.
- **An Islamic deal routes only on an approved Sharia review, and only opinions recorded through the review count**
  (Theme T, decision V99.8.250, workflow V1.250). A deal whose facilities and sublimits are all MURABAHA / IJARA /
  MUSHARAKA (helix-common `IslamicContract`) is ISLAMIC; any mix is 409 `ISLAMIC_DEAL_MIXED`. The one `readRoute` line
  `shariaGate` refuses every route (automated, human, H.4) until `GET /decision/api/sharia/{ref}` is APPROVED
  (`SHARIA_APPROVAL_REQUIRED` / `SHARIA_REJECTED` / `SHARIA_REVIEW_STALE`); a conventional deal has no `sharia` key.
  - A WORKFLOW_DEFINITION stage may declare `approval: {action, minQuorum ≥ 2}` (draft 400, sign-off 409). The engine
    then checks that action on the gate, never COMMITTEE_VOTE.
  - Convene: a person with WORKFLOW_ADVANCE, after the price is accepted, under `ClusterLock decision.sharia-convene`.
  - Opinion: `SHARIA_BOARD_VOTE`, never the RM of record or the convener. A vote cast directly on the engine is 403
    `SHARIA_VOTE_THROUGH_DECISION_ONLY` (T1a); a week-3 engine-only row still reads `uncountedEngineVotes`, never
    counted.
  - A send-back to or before the stage voids the round (the engine's entry stamp moved), a STALE one too:
    NOT_CONVENED with `voidedRound`, opinions 409 `SHARIA_ROUND_VOIDED`, and convene opens the next round on fresh
    pins (on a re-entered stage only the engine's last convener, `voidedRound.reconveneOnlyBy`). A projection is
    matched to its engine vote by `engineApprovalId` in any round, so a vote the engine recorded on the next entry
    counts there, an approval only in a round on the pins it was given on (else `OTHER_PINS`, and convene on such an
    entry is 409 `SHARIA_ENTRY_HOLDS_OTHER_PINS` until a send-back to before the stage); a dissent stands across a
    void and wherever the engine holds it. The test-only opinion pause (`helix.sharia.opinion-test-pause-enabled`) is
    set only on a suite's private boot.
  - The verdict reads risk strictly once a round exists (an outage is 502, never STALE); an act whose read-back fails
    answers NOT_STATED with the act as recorded.
  - The round pins the accepted pricing id and `sharia-fingerprint/2` (facilities + sublimits); either moving is
    STALE. REJECTED beats STALE. An amendment touching an Islamic facility proposes; it is approved only on its own
    APPROVED decision-local round (409 `SHARIA_AMENDMENT_REVIEW_REQUIRED`).
  - The seed grants no one SHARIA_BOARD.
  - `DealStructure.islamic` (the Islamic-window flag) is a note, not a trigger. `e2e_islamic_finance`.
- **Islamic profit-rate pricing is a figure beside the price, never a second price** (Theme T2). A PRICING pack's optional
  `islamic` block (helix-common `IslamicPricingSchema`; draft 400, sign-off 409, engine) adds `detail.islamic` with
  `profitRate == recommendedRate` and the Murabaha installment / profit / sale price or Ijara rental, rounded HALF_UP to
  the currency's minor units. The Musharaka ratio is Not stated until a CONFIRMED T6 term states it with its source.
  `recommendedRate`, `raroc`, `breakdown` and capital are byte-identical; a conventional deal carries no
  `detail.islamic`.
- **Charges are governed data, computed per facility, and never part of the price** (U2 lane e, decision `charges/`,
  V99.8.440 / V99.8.441). `CHARGE_SCHEDULE` and `TAX_RATE` (helix-common `ChargeSchedulePolicy`, one validator at
  submit, bulk, approval (409 `CHARGE_MASTER_INVALID`) and read; maker-checker; a jurisdiction allowed) hold every
  amount, rate, slab, clamp and tax code — never a literal in code. No schedule ships (authored only). Every schedule
  states `taxCode`, a TAX_RATE code or `EXEMPT` (tax 0, `taxBasis: EXEMPT`); a stored schedule without one fails the
  read-time re-validation (409 `CHARGE_MASTER_INVALID`) before any line is computed, never read as 0. A FLAT / SLAB /
  min / max schedule states its currency, and no money value has more decimals than its minor units.
  `GET /decision/api/charges/{ref}` computes one line per (main-line facility, applying code) with `BigDecimal`,
  HALF_UP to the facility currency's minor units, on the facility's current deal amount (`amountBasis`), pinned to
  each record's code + version + jurisdiction. The deal jurisdiction's record is read even when retired, so it never
  falls back to the global one. Nothing is converted: a currency mismatch, missing minor units or a tax code with no
  rate in force is NOT_STATED. Totals are per currency; the one deal total is only `SINGLE_CURRENCY`. A waiver is two
  persons (proposer ≠ approver, never the RM of record), applies only while its line fingerprint holds (else STALE),
  and takes `KeyedLock("charge-waiver", "<ref>/<fac>/<code>")` first. The clause `charges_schedule` (English only) is
  woven only when a template names it, refusing `CHARGES_NOT_STATED` / `CHARGE_WAIVER_PENDING` before anything is
  saved, and the document stores the charges' fingerprint; its confirm reads the charges first, then locks the
  document and every line's waiver key in one `lockAll` and refuses `CHARGE_WAIVER_PENDING` / `CHARGES_MOVED` (a
  document naming the clause with no fingerprint too). Every other document is byte-identical and confirms as before.
  Nothing here writes a price, rating, capital, routing or status (`e2e_charges_schedule`).
- **A Sharia vote reaches the engine only through decision-service** (Theme T1a, workflow V1.310). On a stage declaring
  `approval.action: SHARIA_BOARD_VOTE` the engine records a vote only from a principal on
  `helix.workflow.sharia-vote.recorders` that is a declared SERVICE, `onBehalfOf` a named PERSON holding the action
  (`recorded_by` kept); anything else is 403 `SHARIA_VOTE_THROUGH_DECISION_ONLY`. A committee stage takes no
  `onBehalfOf` (400). Every Islamic gate classifies STRICTLY (`IslamicContract.ofStrict` / `compositionStrict`: an
  unreadable vocabulary is 502, never conventional); pricing stays cached. An Islamic CODE_VALUE value must carry
  `jurisdictions`, and so must a value a FACILITY_TYPE_REGISTRY alias would make Islamic (400 `ISLAMIC_TYPE_UNSCOPED`
  at submit and approve, on either record); the unscoped read and origination's strict read drop any value that
  classifies as Islamic, and channel intake never sees a scoped value: an authored FACILITY_TYPE list withheld to
  nothing refuses every type, and an Islamic type is refused even with no list. `e2e_sharia_vote_door`,
  `e2e_islamic_vocabulary`.
- **A Murabaha's commodity is bought and sold only through the broker adapter, and the money waits for the sale**
  (Theme T2, decision `commodity/`, V99.8.310, V99.8.312). A broker is called only with an APPROVED record AND its
  exact host on the BROKER egress channel. Every broker answer (the order's and the confirmations) goes into the DMS
  before it is parsed, and a quarantined one is read for nothing; an order answer arriving after the trade moved on
  (a cancel in flight) is an `ORDER_ANSWER_NOT_APPLIED` step, never dropped, and the caller is never told to re-send
  that trade. The order's `buyerId` is recorded with the trade and sent unchanged by every re-send. A confirmation
  lands once (a replay is compared at the stored precision); a differing one (commodity, price, currency, an owner
  other than the `buyerId` the order named, a quantity other than the purchase's) freezes the trade, never relabels
  a SOLD one; ownership lands only after the purchase. Purchase: decided, Sharia APPROVED, CAD complete, under
  `KeyedLock("commodity-trade", ref|facility)`, refused over a PROPOSED amendment (409 `MURABAHA_AMENDMENT_PENDING`)
  or a moved amount (409 `MURABAHA_AMOUNT_MOVED`); an amendment's approval and reject take the same key first, its
  key read as scalars before the amendment is. A re-send re-runs the Murabaha, decision of record, Sharia approval
  and CAD checks (a refusal sends nothing, `COMMODITY_RESEND_REFUSED`); while the trade is live no amendment of the
  facility can be approved (refused under the key), so the amount the order names cannot move. Sale: confirmed
  ownership, a person other than the purchaser and the RM, priced from the accepted deferred sale price. `ShariaMoneyGate` holds CAD limit release and drawdown release. The
  test-only purchase pause (`helix.commodity.purchase-test-pause-enabled`) is set only on a suite's private boot.
  `e2e_commodity_murabaha` (on `scripts/commodity_broker_stub.py`).
- **A generated document is signed only through an approved provider, and the signed copy is a new document** (U4
  lane b, decision `esign/`, helix-common `dms/esign/`, decision V99.8.530; e-stamp is not built).
  - **Two keys.** An APPROVED, licensed, global `ESIGN_PROVIDER` (`EsignProviderPolicy`, checked at submit,
    approval and every read; a jurisdiction on it or on `ESIGN_POLICY` is 400, `requireGlobal`) and its exact host on
    the `ESIGN` egress channel (`HELIX_ESIGN_EGRESS_ALLOWED_HOSTS`, loopback by default). `ESIGN_POLICY/DEFAULT` ships
    `enabled: false` and no provider ships: enabling waits for the bank's legal review.
  - **The request** is a person's act (`esign-request`) on a CONFIRMED / ISSUED document, one open per document
    (`KeyedLock("esign-document")` with the document's `generated-document` key in one `lockAll`, plus a unique
    index). The typed provider code and method are checked against their closed shapes before anything is audited.
    The confirmed html's UTF-8 bytes are pinned by sha256 and stored as the signing copy. A cancel waits for a send
    in flight (`ESIGN_SEND_IN_PROGRESS`); a cancel's step states the provider's answer (only a matching 2xx is
    `PROVIDER_TOLD`), and a cancelled request the provider was not told of is cancelled again by a person.
  - **No national identifier** is sent, stored or audited. An answer with a run of 12+ digits (any script, JSON
    escapes decoded) is refused before a byte is kept. Every other answer is DMS evidence, checked for quarantine
    before it is parsed against a closed schema.
  - **Landing.** The signed artefact lands only when the document hash, the signers and its recomputed sha256 match,
    as a NEW StoredDocument (E1), idempotent through `IngestionGuard` (`SourceSystem.ESIGN_PROVIDER`). A differing
    re-delivery is recorded, never relabelled. An open request blocks the document's withdrawal.
  - **Unchanged:** the `GeneratedDocument`, the execution tracker and every figure of record (`e2e_esign_estamp`).
- **After the credit decision a Sharia round is decision-local** (Theme T3, V99.8.311): AMENDMENT or REREVIEW rows,
  one open per deal, pinned to the price, the post-amendment fingerprint and the concessions, convened ONLY over a
  DECIDED decision (409 `SHARIA_REREVIEW_BEFORE_DECISION`; before it a STALE or voided review is re-reviewed through a
  send-back, and a local round blocks the lifecycle convene only once the deal is DECIDED). An Islamic amendment is
  approved only on its own APPROVED round and with no live Murabaha trade; an amendment's dissent stands (never
  re-convened); a re-review's dissent rejects the deal. `e2e_sharia_rereview`.
- **Islamic capital is an optional CAPITAL_SA `islamic` block** (Theme T5, `IslamicCapitalSchema`); absent =
  byte-identical. **The Musharaka ratio is an entered, two-person term** (Theme T6, origination V106.310): stated only
  from a CONFIRMED term with its source, read strictly by pricing; a confirmed term moves the fingerprint to
  `sharia-fingerprint/3` (else `/2`). Losses are never a term. `e2e_islamic_capital`, `e2e_musharaka_terms`.
- **`scripts/perf_load_suite.py` is a reference measurement, not a regression suite** (Theme S2). It runs on a private
  PostgreSQL + `PerfStack` (own JVM flags, OS-assigned ports) with targets from `config/perf/targets.json`. It is NOT
  in `run_regression.py`. CI runs `--selftest` only (`deploy-perf-static`). Exit 2 = not run.
- **On AWS, the S3 credential is the task role, and only the container endpoint supplies it** (Theme S F1).
  `helix.dms.s3.credentials` `static` (default) | `task-role`. Task-role reads only the ECS credentials endpoint
  (`169.254.170.2`, or a loopback FULL_URI literal; never IMDS, never a hostname) and is never mixed with static keys
  (`S3_CREDENTIALS_AMBIGUOUS`); its client is `urlConnection().noProxy().noRedirects()`. `helix.dms.s3.key-prefix`
  scopes each service to `<bucket>/<service>/*`. `airgap_check.py` `DMS_S3_CREDENTIALS` mirrors the rule.
  `e2e_s3_document_store` uses `scripts/s3_stub.py`.
- **The gateway trusts X-Forwarded-For only from listed proxies, one hop** (F3). `helix.gateway.trusted-proxies` (CIDRs,
  empty = the header is ignored). The client address for the rate limiter, the login throttle and
  `X-Helix-Client-Address` comes only from `ClientAddress`. Never read XFF anywhere else. `e2e_gateway_trusted_proxy`.
- **`deploy/aws` is linted offline, and a `.tf` file the lint does not cover is not allowed** (F2).
  `scripts/check_deploy_templates.py` (CI, with `--selftest`) checks `services.json` against the repo and the Terraform
  against `docs/DEPLOYMENT-AWS.md`'s criteria (C/N/E/D/S/P/R/L). A new service is added to `services.json`. A new
  criterion gets a check id, a selftest plant and a doc row. IAM stays inline, Sid'd and wildcard-free. The lint reads
  the shapes §2 names, not AWS: §4 lists what it does not check.
- **`deploy/k8s` is linted offline too, render-free and with no helm binary** (U5 lane b).
  `scripts/check_deploy_templates.py --k8s` reads `deploy/k8s/helix/` against `docs/DEPLOYMENT-K8S.md`. `values.yaml`
  and `files/services.json` are strict JSON, every template is a pinned header and footer around a literal skeleton
  with a closed set of actions, and every `_helpers.tpl` define is pinned whole. Every pod sets
  `enableServiceLinks: false` and `automountServiceAccountToken: false`; modules run one replica with `Recreate` on a
  kept RWO claim; images only by digest; secrets only by `secretKeyRef`; `SERVER_FORWARD_HEADERS_STRATEGY=NONE` on
  every JVM. The k8s catalogue mirrors `deploy/aws/services.json` (KC9): change both. Every ranged part begins with its
  own `---`, no value action trims and no action sits on a comment line, `values.yaml` ships no default but
  `network.dns`, and every schema object node is closed but the two open maps. A new template, kind, action or define
  gets its check and a selftest plant first. CI job `deploy-helm-static` runs the self-test and the lint.
- **A per-instance cache invalidated by an API call goes on the bus** (F4). On PostgreSQL,
  `ClusterCacheInvalidation.register(cache, invalidate, expire)` and `publish(cache)` reach every instance of the same
  service (`helix.cache.invalidation.bus` auto | off). A received notice runs `invalidate`; every (re)LISTEN runs
  `expire`, which must keep the last copy so that a failed refresh still serves it. A NEW cache with an invalidate
  endpoint registers both. A NEW in-JVM state is added to HA-DR §8's table with its class. `e2e_cache_invalidation_bus`.
- **A built-in module runs behind its single-writer guard** (F5). Each module image's CMD is
  `module_single_writer.py --store <volume> --wait-seconds 180 -- <command>`. A second writer exits 75
  `MODULE_STORE_HELD`; a lock error that is not contention exits 71 `MODULE_STORE_LOCK_UNSUPPORTED` at once. Keep
  the guard's store equal to the VOLUME, the EFS mount and the module's data paths (lint S7).
  `e2e_module_single_writer`.
- **A built-in module's HA is opt-in: a standby guard and one front per module** (Theme U5a, `docs/MODULE-HA.md`).
  - **Guard standby.** `HELIX_SINGLE_WRITER_MODE=standby` on `module_single_writer.py`. Absent, empty or `single` is F5 byte for byte; any other value exits 78.
    - Standby waits on the store lock with no deadline. A lock error that is not contention still exits 71 at once.
    - A lock file or history file it cannot open or write exits 71 in one line (`MODULE_STORE_LOCK_FILE_UNWRITABLE` / `MODULE_STORE_HISTORY_UNWRITABLE`), never a traceback.
    - It writes a local STANDBY / ACTIVE state file, never in the store. A state file naming another live process exits 78.
    - It appends one fsynced history line per acquisition, waits 5 s to settle only on a takeover, then execs as F5 does.
  - **The front** (`docker/module_front.py`, stdlib only).
    - It forwards to one sticky healthy backend (rise / fall), and answers 503 `MODULE_UNAVAILABLE` when none is healthy.
    - Two backends serving is judged on each one's latest probe: 503 `MODULE_TWO_INSTANCES_SERVING`, latched until all but one backend have failed `fall` probes.
    - It never retries, replays or round-robins.
    - It relays headers verbatim, strips hop-by-hop and forwarding headers, and adds none.
    - It refuses an ambiguous framing with 400.
    - A relayed body below `--body-min-rate` (1024 B/s after `--body-grace` 30 s) gets 408 `MODULE_FRONT_BODY_TOO_SLOW`, never re-sent.
    - A 408 or 400 says whether anything reached the instance. Before the connect, nothing was sent. Once the instance's headers were sent, the front reset its request.
    - **Resets.** Once the instance has a request's headers, the relay's `finally` resets (`abort_upstream`, `SO_LINGER` 0) any body not sent to its end, never a FIN.
      - It does so whatever ended the body: the caller gone or resetting (a caller the gateway's 300 s route cut included), a body too slow, a malformed later chunk, the instance not reading until `--read-timeout`, or any other error.
      - A FIN only after a complete body, the chunked terminator included. An instance reading Content-Length bytes then gets a failed read, never a short body it keeps.
      - A NEW early-end path needs no per-path call. `started = done = False` is set before the outer `try`, because a failed connect reaches the `finally` too. Never move where `started` / `done` are set true, or the `finally`'s choice between reset and close.
    - Only relayed requests count against `--max-connections` (64). A refusal drains at most 1 MiB and 2 s in total, uncounted.
    - A sender at or just above the minimum rate is never cut. Through the gateway it holds its slot up to the 300 s module-route timeout, so 64 such senders make every other caller 503 `MODULE_FRONT_BUSY`.
    - Its read timeout (`--read-timeout`, 300 s) is never set below the longest caller's: 300 s, the gateway's module routes.
    - Its connection to the instance carries TCP keepalive (`--upstream-keepalive`, 5 s idle, a probe a second, three): a dead copy whose FIN / reset never reached the front is answered 502 `MODULE_CONNECTION_LOST` within seconds, not at `--read-timeout`. A live host answers the probes, so a long call is never cut (`e2e_module_failover` 1q, MH-4).
    - A body line the caller's stream ends before its line end (a cut chunk size) is the caller gone (`BodyInput.readline` raises `ClientGone`), never a short line read as a size (MH-1). A refused or timed-out connect drains the body reader the relay already opened, re-bounded to the drain's 1 MiB / 2 s, never a fresh reader (MH-2).
    - It logs no request: its stderr is one line per state change. A refused or timed-out connect to the selected copy logs nothing, and nor does a caller that resets before the connect; nothing is answered or relayed. A reset while the front reads the request line or headers (an idle keep-alive connection) is silenced only by `Handler.handle`'s `ConnectionError` catch. A reset before a chunked body's first size line is caught first by the pre-connect body read's `except (ClientGone, OSError)`, with `Handler.handle` behind it, so removing either catch alone leaves `e2e_module_failover` 1i3 (b) green (with the `handle()` override removed only 1i3 (a) fails). A refusal before the connect has its own catches (`drain`, `refuse`). An instance-side error is still answered 502 / 504 where it happens; never widen either catch to swallow one. `e2e_module_failover` 1i3, 1k and each module drill's takeover read the front's stderr for a traceback.
    - FinExtract's front runs `--fall 5`.
  - **A hung active copy** is `restart`ed, named from `/tmp/module-front.status` `selected`. Never `kill` or `stop` it alone: `restart: unless-stopped` does not bring a stopped container back.
  - **Turning HA off** is all three modules or none: `down` with both compose files (never `-v`: the stores are the named volumes), then `up -d --build` on the base file. The compose layout has no one-module HA-off.
  - **Scope.** The module images, `deploy/aws` and `deploy/k8s` stay single-copy. Standby exists only in the opt-in `docker-compose.module-ha.yml`. A new module joins with its own front, two copies on its one volume, and a drill section.
  - **Module side.** A module reading Content-Length bytes must refuse a short read itself, because the front protects only relayed requests. Auto-scoring's `raw_body` / `json_body` answer 400 `short_body` and store nothing.
  - **Proven** on one host, a local file system and process death, for Auto-scoring and FinExtract only (`e2e_module_failover`; its takeover bound, `TAKEOVER_BOUND` 120 s, is judged on writes SENT after the kill and stays below the writes' client timeout, `WRITE_TIMEOUT`; a failed run keeps its temporary directory; `scripts/_module_failover_mutrun.py <row>` re-runs one mutation row). Not proven across hosts, for a power loss, for a supervisor-only kill, or for AI CAM.
- **The load suite gates degradation** (F7). `config/perf/targets.json` `degradation` (peak p95 / max(nominal p95,
  floor) ≤ bound) is configuration. A measured run states its durability settings.
- **The load suite's AI lane measures what Helix adds around a model call** (U5c). `perf_load_suite.py --ai` points
  the private stack at `scripts/perf_llm_responder.py`: deterministic, loopback-only, on an OS-assigned port, with a
  stated SYNTHETIC latency profile — never a model. The run gates the overhead (latency − the modelled call) per AI
  class from `config/perf/targets.json` `ai`, and requires every measured answer to be model-drafted (a fallback is
  never a sample); the ledger must agree, and the AI deals' figures of record must be byte-identical (read strictly).
  `--model-base-url` measures a real internal server instead: latency is reported only, and the label goes in the
  report, never the model name. Without `--ai` the classic path, `evaluate()` (golden) and the report's keys, gate list
  and `ai`-free `targets` copy are the cut's (selftest). GPU figures live in `docs/SIZING-AI.md`, Not stated until
  measured.
- **A lifecycle act notifies through its notice row, never inline** (Theme J, helix-common `notify/LifecycleNoticeService`,
  every service's `lifecycle_notices`).
  - **Recording.** The act calls `record(Notice)` in its own transaction: one row, idempotent on `event|subject|dedupe`, no HTTP.
  - **Delivery** happens after commit, OUTSIDE any transaction:
    - the service's `LifecycleNoticeEnricher`s state the applicant and named people; an owner outage throws, so the notice is retried, never sent to fewer people;
    - `NOTIFICATION_ROUTE` gives the roles and `payload.applicant`, and `EMAIL_TEMPLATE` the wording (`<EVENT>` internal, `<EVENT>_APPLICANT` customer-facing). The applicant leg sends only `LifecycleNoticeService.APPLICANT_VARS` and is skipped (`NOT_STATED`) when no `<EVENT>_APPLICANT` template is held — never the internal wording;
    - the governed `APPLICANT_CHANNEL_PREFERENCE` (per counterparty ref, EMAIL / SMS) decides the applicant legs. An unreadable preference retries; an absent one is recorded `NOT_STATED`, never guessed.
  - **Failure.** A failed enqueue stays PENDING with its error. It is stamped `LIFECYCLE_NOTICE_FAILED`, retried with backoff by the sweep (`ClusterLock.runIfFree`), and becomes FAILED after max attempts. It never rolls back or blocks the act. A notice that cannot be built is stamped `LIFECYCLE_NOTICE_NOT_BUILT`.
  - **Content.** The decided notice carries `decisionMode` and any reason codes generically.
  - **Invariant.** Nothing on this path writes a status, figure or decision (`e2e_lifecycle_notifications`).
  - **A NEW lifecycle act** records a notice with a stable dedupe key (an id or an audit-event id, never the clock), and seeds its template and route.
- **SLA notices are derived, once per state, and never move a task** (workflow `SlaNoticeService`).
  - `ABOUT_TO_BREACH` is at the governed `SLA_NOTICE_POLICY.aboutToBreachShare` of `slaHours` (seeded 0.8) and goes to the assignee (the pool supervisors when nobody holds it).
  - `BREACHED` goes to the assignee, the pool supervisors and the `USER_HIERARCHY` manager. Reminders follow every `reminderEveryHours`, at most `maxReminders`, each one level further up.
  - Dedupe is `sla:<clock>:<dueAt>:<state>[#r<k>]`. The test-gated `asOf` what-if uses a `whatif:` namespace.
- **A book-wide sweep runs through `ScheduledSweepRunner`** (helix-common; `ClusterLock.runIfFree` under `<app>.<sweep>`), registered as a `ScheduledSweep`.
  - `POST /<svc>/api/sweeps/{name}/run-now` takes the same lock and is a named person's act (403 for a SERVICE / AI principal). It is synchronous (the pass runs in the request thread), so a sweep whose pass can outlast its gateway route's response timeout lists its EXACT run-now path on its service's `-long` route, with a probe in `e2e_http_timeouts`. For decision- and portfolio-service the suite reads each sweep's name from its class's `static final String NAME` literal (which `name()` returns) and probes every one, so a new or renamed sweep there fails until its path is on `-long` or in the suite's `RUN_NOW_STAYS` with its reason.
  - MER renewal items in their window are ONE `MER_RENEWAL` WorkItem per cycle for their owner, closed on clear / waive.
- **The API platform is additive and never opens a path** (Theme L, `docs/API-PLATFORM.md`).
  - **OpenAPI:** every service publishes `/v3/api-docs` (springdoc API-docs starter, version pinned in the root pom). The gateway's `GET /v3/api-docs` is an ordinary ROUTE (`openapi-index`) behind every global filter, so ENFORCED needs a bearer.
  - **Gateway limits:** `RequestSizeLimitFilter` (-90) and `RateLimitFilter` (-80) run after the auth filter. They are in-process and per instance. Refusals are 429 `RATE_LIMITED` (with `Retry-After`) and 413 `PAYLOAD_TOO_LARGE`, with a plain message. The shipped limits are generous; a suite tightens them on a private gateway.
  - **Prometheus:** the registry is pull-only. The actuator `prometheus` endpoint is NEVER exposed. The scrape is `MetricsScrapeListener` (`HELIX_METRICS_SCRAPE_PORT`, off by default, loopback; one port per JVM).
  - **API usage:** read through `GET /<svc>/api/platform/api-usage` and the aggregate `GET /decision/api/platform/usage`, which needs `api-usage-read`. A service that cannot be read is NOT_STATED.
  - **Adding a filter:** a new gateway filter never edits `AuthGlobalFilter`.
  - **Adding an outbound metrics path:** add it to `airgap_check.py`.
- **Report datasets read owners, within the reader's scope, in one currency** (Theme M, portfolio `reports/`).
  - A governed dataset is a `DatasetSpec.scoped(...)` whose reader quotes an owner's API through `ReportSourceClient`
    (as `system.report-reader`; an outage is 502, never zero rows) — never another service's tables. The run, saved
    run and rows doors ride the gateway's `portfolio-service-long` route (their strict reads reach about 315 s, except
    `COMPLIANCE_RULE_EVENTS`: 31 audit reads, past that route too, with no run budget yet).
  - `report-dataset-bankwide` reads every row, `report-dataset-own-book` (RM) the counterparties whose `rmId` is the
    reader (read live) and their deals; neither is 403.
  - A money field is `FieldSpec.money(name, currencyField)`: an aggregate over two currencies, an unstated one or no
    stated amount is null with `currencies` MIXED / NOT_STATED and a warning.
  - `powerbi.reader` / `system.report-reader` / `system.user-admin` (declared SERVICE) are refused every write by
    helix-common `ReadOnlyPrincipalGuard` (403 `READ_ONLY_PRINCIPAL`); `helix.reports.read-only-principals` REPLACES
    its default list, so keep `powerbi.reader,system.report-reader,system.user-admin` in it.
  - A `REPORT_SCHEDULE` (maker-checker; every recipient role must hold `report-run`, read in-process, 503 fail closed;
    an inactive schedule can always be switched off) is sent once per period by `report-schedule-sweep` as ONE notice
    with no rows or figures. `e2e_reporting_exports`.
- **A unit scope reads the deals booked in the reader's org unit and below it, live, and is shipped held by no one**
  (U3 lane b, helix-common `org/UnitScope`, `docs/UNIT-SCOPED-READS.md`). `report-dataset-own-unit`,
  `decision-memory-own-unit`, `deal-list-own-unit`, `opportunity-own-unit` ship with NO role; a bank grants one through
  ACTION_ROLE maker-checker. Precedence BANKWIDE > OWN_UNIT > OWN_BOOK; OWN_UNIT also admits the reader's own book when
  held, and a holder whose ACTOR_ROLE names no ACTIVE `orgUnit` reads OWN_BOOK with a `unitNote` (or 403
  `UNIT_NOT_STATED` / `UNIT_NOT_ACTIVE` without own-book). The reader's unit is ACTOR_ROLE `orgUnit` read strictly (a
  fail-open null 503); a deal row is judged by its APPLICATION's `branchCode` placed through `OrgPlacement` (never the
  home branch; unplaced = no unit; a dataset's `(unknown)` placeholder names no deal), a counterparty-level row by
  `homeBranchCode`. A person only (403 `UNIT_SCOPE_PERSON_ONLY`). An org / application / counterparty read failure is
  502 `UNIT_SCOPE_UNAVAILABLE`, never zero rows, and never falls back; an entry outside the scope is a 404 and is
  counted only in the decision memory's two whole-index counts (`status.index.entries`,
  `precedents.selectionRule[].excludedCount`, as for OWN_BOOK). A read that only a bank-wide reader may make resolves
  through `DecisionMemoryScope.resolveForBankWideRead` (no unit reads). `GET /origination/api/applications/in-unit` and
  `GET /decision/api/opportunities/unit-book` (read only, capped 409 `UNIT_BOOK_TOO_LARGE`, never truncated) are
  additive; the full list, the deal pages and every act are unchanged. No migration, no figure moves
  (`e2e_unit_scoped_reads`).
- **A dashboard runs every widget as its reader** (U5e, portfolio `dashboard/`, V1.620, `docs/DASHBOARD-DESIGNER.md`).
  - **Shared.** A shared dashboard is a maker-checker `DASHBOARD_DEFINITION` record. helix-common
    `report/DashboardDefinitionPolicy` runs in `gate()`; portfolio's reference check runs at lint, save and every read.
    A failing record is HELD whole (409 `DASHBOARD_DEFINITION_INVALID`). It is drawn only when a person made it and a
    different person approved it (else `DASHBOARD_NOT_PERSON_APPROVED`). It is one global record: a jurisdiction is
    400 at submit, bulk and approval (`DashboardDefinitionPolicy.requireGlobal`); the read-time `DASHBOARD_NOT_GLOBAL`
    hold stays for a row written beneath the API.
  - **Personal.** A personal dashboard is its owner's alone (404 to anyone else). Its widget run, save and delete are
    409 when the version they name, or the definition's sha256 when sent, has moved; the page always sends both. A
    deleted and re-saved key restarts at v1.
  - **A widget** is ONE request. The reader's scope is resolved before any read, and the engine runs as the reader. An
    unscoped dataset answers only a bank-wide reader. An owner outage is that widget's NOT_STATED, never zero rows.
    Never run a widget as its author. An OWN_UNIT answer names `scopeUnit` (and `scopeUnitName` when stated), as the
    rows read does. The three widget-run doors and the three reads that resolve the reader's scope (the list, GET
    shared / personal `{key}`) ride the gateway's `portfolio-service-long` route (600 s); one `-long` route per service
    is kept, so the PUT / DELETE on that personal path ride it too (harmless: the directory and a local write). The
    personal list and the lint door stay on the default route.
  - **Money.** A money measure over a field that declares its `currencyField` is bound to one currency
    (`DASHBOARD_WIDGET_CURRENCY_UNBOUND`). EXPOSURE_BOOK `ead` / `rwa` / `capitalRequired` and RATING_BOOK `ead`
    declare none yet, so they are not bound. The screen takes a currency only from that declaration, never from a key
    name, and a null draws no mark.
  - **The page** draws no inline style (the `.grid` classes; strict lint). `e2e_dashboard_designer`,
    `dashboard_designer_ui`.
- **Every DataTable exports Excel and Print / PDF from the CSV's values** (`frontend/src/table-export.ts`): the visible
  exportable columns, `term()` headers, PII masked as shown, the on-screen sort and filter. The `.xlsx` is a
  hand-written stored ZIP of inline strings (never a formula or macro); the print page escapes every value, its first
  head element is the nonce CSP, and `openHtmlWindow` opens it `noopener,noreferrer` (no sessionStorage clone of the
  bearer). Never add a spreadsheet library.
- **Branding is a governed master, never a code branch** (Theme N).
  - **The record:** `BRANDING/DEFAULT`, maker-checker, checked by `BrandingValidator` at submit, at approval and on every read. The palette is restricted to the brandable tokens. The provenance lanes `ai` / `human` / `det` are refused, and WCAG AA is enforced on the listed pairs. The logo is a stored PNG / JPEG data URI of at most 8 KB; no remote reference anywhere.
  - **Pre-login:** the sign-in page reads branding from the open `security/mode` answer. The key is present only when a validated record is ACTIVE.
  - **Frontend:** `branding.ts` applies the tokens as inline properties on `<html>`. With no record the UI is the shipped one, byte for byte.
  - **Adding a token:** a new brandable token goes in BOTH the validator's `TOKENS` / `PAIRS` and `branding-rules.ts`.
- **One session-token codec; logout revokes** (SEC-07 / ENG-05). `helix-auth` (no dependencies) `SessionToken` is
  the ONLY codec: config-service mints through helix-common `AuthToken`, the gateway verifies with it. A token
  carries sub / iat / exp / jti / iss / aud (`helix.auth.issuer` / `helix.auth.audience`); all six are required, a
  repeated claim, a wrong issuer / audience or an `iat` in the future is refused. `POST /auth/logout` (gateway: 204;
  401 on no / invalid / revoked bearer; 409 under oidc / ldap) records the jti in config-service's `auth_revocations`
  (SERVICE-only `/api/auth/revocations`, writers `helix.auth.revocation.writers`, blocked at the gateway for every
  path spelling); the gateway's `RevocationCache` refreshes it (`helix.auth.revocation.*`) and under ENFORCED a
  list older than `max-staleness-seconds` is 503 `REVOCATION_LIST_STALE` — PERMISSIVE unchanged. Never add a second
  token codec (`e2e_auth_session`).
- **Sign-in is governed, audited and capped; an API client is a SERVICE principal on the same codec** (Theme R,
  config-service `security/`, helix-common `security/LoginPolicy`, config V2.190).
  - `LOGIN_POLICY/DEFAULT` (governance control, ACCESS_ADMIN maker ≠ checker; `SecurityMasterValidator` at submit, bulk
    and approve) holds the lockout, the per-address throttle, the session cap (hard ceiling 12 h), the client token life
    and step-up (OFF as shipped). Every sign-in act is a `login_events` row with source address and user agent, never a
    password, token or secret; every refusal is ONE sentence.
  - The gateway alone sets `X-Helix-Client-Address` (the accepted socket peer) / `X-Helix-Client-Agent` /
    `X-Helix-Step-Up-At`, on EVERY request, and strips a caller's copy.
  - An API client (`API_CLIENT` master: owner, scopes in `ApiClientScopes` grammar, tier, expiry) gets its secret once
    (hash only kept). `POST /auth/token` mints through `SessionToken` with `knd=SERVICE`, subject `apiclient.<id>`. The
    gateway admits only its scopes and refuses a revoked / expired client and any token older than the current secret
    or registration; an owner change retires the old secret for good.
  - `ApiClientScopes.INTERNAL_ONLY` closes every service-only door and the batches the platform runs on its own
    schedule. A NEW internal / service-only door goes on it; a NEW batch with NO in-process schedule must NOT (under
    ENFORCED a scheduler's narrowly scoped client is its only automated trigger).
  - **Step-up** for a listed action is enforced by `ActorDirectory.requireStepUp` (called by `require` /
    `requireRecognised`; in config-service through `InProcessRoles.stepUpPolicy`); principals that are services by name
    or DECLARED SERVICE / AI_AGENT are never asked. A gate that resolves roles another way must call it, or the action
    belongs in `LoginPolicy.NOT_STEP_UP_ENFORCED` with its reason. The UI answers STEP_UP_REQUIRED with a
    re-authentication dialog. `e2e_login_hardening`, `e2e_client_credentials`.
- **A person joins, moves and leaves only through user administration, two access administrators apart** (U4 lane d,
  config `UserAdminService`, `/config/api/users`, V2.550 / V2.551, `docs/USER-ADMINISTRATION.md`). A JOINER /
  MOVER / LEAVER is a `user_admin_changes` row proposed by a person holding `user-admin-propose` and approved or
  rejected by a DIFFERENT one holding `user-admin-approve` (both ACCESS_ADMIN, step-up applies; never the subject; a
  service, API-client or AI principal is 403 / `NOT_A_PERSON_KEY`); one PENDING change per person
  (`KeyedLock("user-admin", key)` + a partial unique index); the records are written through
  `MasterDataService.applyUserChange` (maker = proposer, checker = approver) and the change pins the ACTOR_ROLE /
  USER_HIERARCHY versions it read (409 `USER_CHANGE_STALE`). A joiner's initial credential is answered ONCE to the
  approver, hashed only, never logged or audited, expires unused (`INITIAL_CREDENTIAL_EXPIRED`), and its first session
  lasts at most 900 s with `passwordChangeRequired` — a screen rule, not a restricted token. The approver answered a
  joiner's credential and that joiner never decide a change the other proposed nor a change about the other (403
  `credential custody`, both directions, for good; not transitive; no other maker-checker reads the link). A MOVER cannot clear a supervisor (`hierarchy: null`
  400). Every built-in session is registered by jti (`SessionRegistry`, under `login`, fail closed) before it is
  handed out; a LEAVER approval disables the login and ends every registered session in its own transaction
  (`lockAll` of `master-records`, `user-admin`, `login`, then `auth-revocation`); a session minted before V2.551 ends
  at its own expiry. A leaver is refused while an owner holds their work: tasks, RM of record and transfers are read
  before the lock (NOT_STATED is 502 `LEAVER_READINESS_UNREADABLE`, never clear), reports / pools / API clients /
  pending approvals under it (409 `LEAVER_BLOCKED`); a MOVER that removes RM is refused the same way under its own
  codes (409 `ROLE_STILL_EXERCISED`, 502 `ROLE_STILL_EXERCISED_UNREADABLE`); the act never writes `rmId`. After an
  approval that removes a role or moves the org unit (stored and proposed units compared trimmed, blank = none)
  commits, each of the eight services' actor-directory caches is told to drop it
  (`RbacCachePushClient`, `POST /api/governance/rbac/cache/invalidate`, no X-Actor); each outcome is on the answer as
  `rbacCachePush`, a failure logged and stamped `USER_CHANGE_RBAC_PUSH_FAILED`, never blocking or rolling back the
  approval. ACCESS_ADMIN never falls below `helix.user-admin.min-access-admins` (2), counted at approval under
  `master-records` (`e2e_user_admin`, `user_admin_ui`).
- **Protected exports, tokenisation and the portal CAPTCHA are opt-in and keyed** (Theme R). A password-protected PDF
  (`/api/documents/{id}/protected-export`) answers its password once in the body, never in a URL or log, under per-document,
  per-person and per-instance caps (`helix.dms.protected-export.*`). A tokenised export declares every field (tokenise /
  exact / keep / drop) in code and needs `HELIX_TOKENISATION_KEY` (no default). The portal CAPTCHA is a `CaptchaVerifier`
  (`none` as shipped; no third-party script). `e2e_security_extras`.
- **Every outbound HTTP client has a connect and a read timeout** (ENG-03). Build `RestClient` / `WebClient` /
  `HttpClient` only through helix-common `HelixRestClients` (named client, `helix.http.*` defaults, per-client
  `helix.http.clients.<name>.*`); a large body goes on the per-read transport (`urlConnection()`). A non-positive
  value falls back with a WARN, never "no timeout". `scripts/check_http_client_timeouts.py` (CI) fails a bare
  construction; regenerate `docs/HTTP-CLIENT-INVENTORY.md` with `scripts/gen_http_client_inventory.py`. A gateway
  route's response timeout must be at least the called service's worst-case chain — a model-backed path, a pass over
  a list or a chain of strict reads (35 s each at the defaults) that can outlast the route goes on its service's
  `-long` route by its exact path, probed in `e2e_http_timeouts` (it boots its own gateway and stub and is not in
  `run_regression.py`, so it is run by hand after a route change); a door counted and left on the default route is
  named with its chain in the inventory generator's *Counted and left on the default route.* paragraph.
- **The limit ledger is locked by partition, in one order** (ENG-04). Never `KeyedLock("limit-ledger","all")`: a
  write takes its keys from `LimitLedgerLocks` (limit-tree / limit-obligor / limit-reference / limit-cap) in ONE
  `KeyedLock.lockAll` as the first statement of its transaction, keys derived from scalar projections, entities read
  after, then `requireTree` / `requireHeld`. A namespace must be registered (`KeyedLock.register`). Country codes go
  through `CountryKeys` (DEPLOYMENT-HA-DR §4 key map; `e2e_limit_ledger_partition`).
- **Supply chain is pinned** (SEC-06). Every action by commit SHA, every image by digest;
  `scripts/check_pinned_supply_chain.py` (CI) fails anything else. Compose health checks use the JRE-only probe
  (`docker/HealthProbe.java`).
- **The UI lint is on the TypeScript syntax tree** (ENG-08). A new rule in `ui-contract-lint.mjs` needs fixtures
  under `scripts/lint-fixtures/` and `npm run lint:selftest`.
- **The bearer never touches localStorage** (SEC-05). It lives in memory + the tab's sessionStorage (`session.ts`);
  a browser suite seeds `sessionStorage`, never `localStorage`. Reads go through the one TanStack Query client
  (`query.ts`); a 401 opens the sign-in-again dialog (`[data-session-refused]`), never a reload. Dialogs are
  `DialogShell` (Radix) — only a busy BUTTON keeps one open — and `DataTable` is on TanStack Table with masking,
  `term()` and CSV unchanged. A new screen is added to `screen-loaders.ts` (`npm run screens:selftest`).

## Frontend: governance design system

The "AI / Human / Deterministic" thesis is built into the UI, not just narrated over it.
When adding a new screen, reuse these primitives from `frontend/src/ui.tsx`:

- `AiBadge` · `HumanBadge` · `DeterministicBadge` — colour-coded chips (purple / green / blue) shown
  inline on an output that is AI-drafted, human-gated, or a deterministic figure. Never in the shell.
- `Unchanged` — green-dashed `● UNCHANGED` / `PRESERVED` tag for an authoritative figure an
  AI overlay left untouched (the visual proof that the e2e's "unchanged" assertion is true).
- `GovSplit` — the signature left/right frame: **AI · ADVISORY** on the left, an arrow, and
  **AUTHORITATIVE · UNCHANGED** on the right. Risk Lab uses it (advisory RAG band beside the
  authoritative grade); reuse it whenever an AI output should sit next to an unchanged
  source-of-record value.
- `GovFlow({ai, human, note})` — an inline "AI EXTRACTS → HUMAN CONFIRMS" flow badge for
  suggest/confirm screens (Document Intelligence / Document Generation / Proposal Commentary).
- **No slogans at the top of a screen.** `PageHeader` records its `lanes` as `data-lanes` and draws no
  lane chips (it shows only "AI suggestions off" when the page's capability is switched off); the dark
  `gov-banner` header is retired (lint `no-gov-banner`). The RBAC posture chip shows only a fail-open
  posture, and the DEMO ENVIRONMENT banner renders nothing under the bank's identity provider.

**The UI contract (`docs/UI-CONTRACT.md`) is binding for every screen** and is enforced, not just
documented: `node frontend/scripts/ui-contract-lint.mjs --strict <files>` (no raw tables / native dialogs
/ AI tints on non-AI output / literal provenance flags without an `allow` reason), and
`frontend/e2e/ui_contract_sweep.mjs` + `frontend/e2e/ui_chains.mjs` + `frontend/e2e/browser_smoke.mjs`
against a running Vite. Every routed screen renders one `PageHeader` (lanes, deal / counterparty context
bar; one on screen: the active tab's); statuses go through `StatusChip` / `statusTone`; human gates are `GateButton`s that show the SoD
reason before the click; confirmations use `useAction` / `useConfirm` (never `window.confirm`); an
output's provenance comes from the object's own flag via `ProvenanceBadge` / `GovFlow` / `GovSplit`
(`modelDrafted` true / false), and with no flag the honest third state is **PROVENANCE NOT STATED**.
Screens and navigation come from the registry in `frontend/src/screens.ts` and its workbenches (`workbenches.ts`).

**Case navigator** (`docs/CASE-NAV-PLAN.md`; contract §12.1 / §17) over **sixteen workbenches** (`workbenches.ts`, `docs/WORKBENCH-IA-PLAN.md`; contract §12): a workbench is a set of existing screens shown as tabs; the screen key stays the route (`#/wb-<key>` is only an alias, resolved to the last-used or first openable tab), and a tab the reader cannot open is absent (lint `workbench-place`, selftest `npm run workbench:selftest`). Two modes: **By case** (default for deal workers: My Workspace and a case frame — case band with stepper and the case-wide links Deal file · Workflow & SLA · Notings, Next action, the stage summary strip, then the page title with its stage's tabs grouped by workbench) and **By module** (a workbench tab strip above the page, only with 2+ openable tabs). Stages are made of workbenches plus embeds, each with a landing (`case-stages.ts`); the stage hubs are retired and `#/stage-*` redirects to the landing. Status / readiness / next action come only from the pure `case-rules.ts` (selftest `npm run case:selftest`), and `case-state.ts` reads the case view `GET /decision/api/case/{ref}` once, falling back to the per-endpoint reads only when it fails. The shell (`docs/NAV-REDESIGN.md` §2.5, contract §1.8) wears the **Studio skin** (`frontend/src/studio.css`, the studio-ui design system; every rule scoped under `html[data-skin="studio"]`, set in `index.html`; DM Sans + Manrope bundled under `src/assets/fonts`, no font CDN): a white 248-px **step sidebar** — brand mark, **+ New deal**, My Workspace, **Quick access** (the held roles' workbenches by full name, filtered by `canOpen`), **All screens** (the Case section, then the workbench index by tier; a flyout unless pinned) and the signed-in person at its foot; a top bar with the crumb (Workspace › workbench › screen; `document.title` still names the screen for the suites), search, Credit Intel, the bell and the account menu (identity, By case / By module, Logout); the **mode bar** under it (the DEMO ENVIRONMENT notice as one plain sentence, rendering nothing under the bank's identity provider); and an eyebrow on every unframed page head (workbench / deal / as-at date). One accent (deep teal) marks where you are and the primary action; the one dark block on a page holds the single next step (My Workspace's hero, the case frame's Next action). Status chips are colour + icon + label. Provenance lanes (`--ai` / `--human` / `--det`) stay semantic. Evidence & Financials and CAM Authoring Studio offer opt-in **Side by side** (≥ 1280 px; the second pane gets a compact `header.pane-header`, never a second `.page-header`). A Deals row / new deal / recent case goes through `ctx.openCase`: the ACTIVE stage's landing, or the tab its next action names there, REPLACING the history entry.

The CSS variables are scoped under `:root` in `frontend/src/styles.css`: `--ai`, `--ai-soft`,
`--human`, `--human-soft`, `--det`, `--det-soft`. Stick to those tokens so the language stays
coherent.

## Pitch & demo assets

- `docs/helix-pitch-demo.html` — auto-advancing slide viewer (loads from `docs/demo-assets/`).
  Two cuts toggled in the top bar: **Executive · 2:30** (10 beats, CRO/Head-of-Credit) and
  **Product Deep-Dive · 5:30** (20 beats, lifecycle). Two motion centerpieces are themselves
  the pitch: the **Risk Lab signature split** (full-bleed AI-ADVISORY ↔ AUTHORITATIVE-UNCHANGED
  with a pulsing `● UNCHANGED` ring) and the **Pricing governance chain** (animated
  Target→Optimiser→Concession→L1✓→L2✓→`● PRESERVED`). Plus a **Copilot** beat. Every shot beat
  has Ken-Burns + spotlight motion.
- `docs/helix-pitch-demo-standalone.html` — same viewer, all screenshots base64-inlined
  (~17 MB single file, no server, no internet).
- `docs/demo-assets/` — 19 PNG screenshots captured against the live UI (incl. `19-copilot.png`).
  To refresh after a UI change: start services + Vite dev, then re-shoot via Playwright (see
  prior runs of `/tmp/shot_demo_refresh.mjs` for the pattern) and re-bundle the standalone with
  `python3 /tmp/bundle_demo.py` (the bundler reads the source HTML, base64-encodes every
  `demo-assets/*.png`, and emits the standalone).
- `docs/demo-script.md` — the read-aloud narration script for both cuts, with timings,
  voiceover register, and beat-by-beat screen direction.

The live UI WebMs (`/tmp/helix-live-demo-governed.webm`) are real Playwright screen captures of
the running React app driven through the lifecycle, not animated slides.

## Adding a new service (quick recipe)

1. Add `<module>foo-service</module>` to the root `pom.xml`.
2. Create the module with the same shape as an existing data-service (pom inherits the parent;
   `application.yml` sets `server.port`, the SQLite URL `jdbc:sqlite:${HELIX_DATA_DIR:./data}/foo.db`,
   Hikari `maximum-pool-size: 1`, the community SQLite dialect, and any `helix.<svc>.base-url`
   it needs).
3. Add an `@SpringBootApplication(scanBasePackages = "com.helix")` class.
4. Wire a route in `gateway-service/src/main/resources/application.yml` (`Path=/foo/**`, `StripPrefix=1`).
5. Add the port to `scripts/run-all.sh` (SERVICES map + start loop + health-check ports) and
   `scripts/stop-all.sh`.
6. Add a service + volume entry to `docker-compose.yml`, and the `*_SERVICE_URL` env on the
   gateway service.

## Adding a new AI / advisory feature (recipe)

1. Define a separate entity with `advisory: boolean` (default true) and a JSON `factors` /
   `breakdown` / `contributions` map via `JsonAttributeConverters.MapConverter`.
2. Persist via its own repository; expose a `POST /…` to produce the advisory output and a
   `GET /…` to read history.
3. Stamp `audit.ai("<capability-name>", "<EVENT_NAME>", ...)` on every output.
4. Add a human-gate transition (`confirm` / `approve` / `reject`) with SoD if appropriate;
   stamp `audit.human(...)` on the gate.
5. In `frontend/src/ui.tsx` reuse `AiBadge` + `GovFlow` (suggest→confirm) or `GovSplit` (if
   the screen pairs the advisory output with an authoritative figure).
6. **Add an e2e assertion** proving the authoritative figure is unchanged after the advisory
   run. This is non-negotiable; it is the safety contract.
