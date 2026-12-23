# Week 4 · Lane f hand-off: Theme S at full depth (AWS reference, task-role S3, cluster caches, module guard, load gates)

Branch `claude/bdb-w4-f-aws-perf`, cut from `f1cd787`. No pull request was opened, nothing was merged, and every
commit below is pushed.

Tiers reached:

| Tier | Status |
|---|---|
| T1 (must) | done |
| T2 (must) | done |
| T3 (should) | done |
| T4 (should) | done, one measured run |
| T5 (cut first) | CUT, written follow-ups in section 7 |

No migration was needed. No UI changed.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| **F1** Task-role S3 credentials | helix-common `dms/S3Credentials` (new), `dms/S3DocumentStore` | `helix.dms.s3.credentials` is `static` (default, byte-identical to before) or `task-role`. Task-role reads the ECS container credentials endpoint only. It uses `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI` against the literal `169.254.170.2`, or `AWS_CONTAINER_CREDENTIALS_FULL_URI` on a literal `169.254.170.2` / `127.x.x.x` / `::1`, http(s), with no userinfo; only the FULL_URI form sends the authorization token. IMDS is never read. The endpoint is read on `HelixRestClients.named(...).urlConnection().noProxy().noRedirects()`, so a JVM-wide proxy never sees the request or its token and a redirect is never followed. It signs SigV4 with `x-amz-security-token` and refreshes 5 minutes before expiry. A failed refresh while the key is still valid keeps serving that key and re-polls at most every 10 s (`RETRY_BACKOFF`), never on every request; a key the endpoint returns already inside the 5-minute margin is used while it is valid and the endpoint re-polled at most every 10 s too. A failed fetch with no valid key is a 502 remembered for 2 s (`FAILURE_BACKOFF`): inside that window every caller gets the same 502 at once, with no fetch and no wait on the lock. Boot refusals: `S3_CREDENTIALS_UNKNOWN`, `S3_CREDENTIALS_AMBIGUOUS` (static keys set with task-role), `S3_TASK_ROLE_UNAVAILABLE`, `S3_CREDENTIALS_ENDPOINT_REFUSED`. `helix.dms.s3.key-prefix` (default empty) is one lower-case segment ending in `/`, so each service's task role can be scoped to `<bucket>/<service>/*`. |
| S3 stub and suite | `scripts/s3_stub.py`, `scripts/e2e_s3_document_store.py` | The stub is a SigV4-verifying S3 plus credentials endpoint on an OS-assigned port. The suite covers both modes: byte-identical sha256 after every round trip, a rotated key id, the outage back-off, the margin re-poll, the 2 s failure window under a burst, expiry refusal, a refused write leaving no row, the prefix, and (section 3b) a recording JVM-wide proxy that never sees the credentials request. |
| Air-gap check | `scripts/airgap_check.py` `DMS_S3_CREDENTIALS`; `scripts/e2e_airgap_check.py` | Mirrors the Java rule: the scheme, userinfo, host literal and AMBIGUOUS case all FAIL. There are three new plants. |
| **F3** Client address behind the ALB | gateway `ClientAddress` (new); `GatewayTokenController`, `RateLimitFilter` delegate to it | `helix.gateway.trusted-proxies`: a list of CIDRs, empty by default. With it empty the X-Forwarded-For header is ignored, byte-identical to before. With it set, the gateway uses the LAST XFF entry, and only when the socket peer is inside a listed CIDR (one hop). An unparseable entry refuses to boot (`GATEWAY_TRUSTED_PROXIES_INVALID`). `e2e_gateway_trusted_proxy`. |
| **F2** The AWS reference | `deploy/aws/services.json` (14 entries), `deploy/aws/*.tf` (15 files, Terraform 1.9.8 / aws 5.82.2) | ECS Fargate, Service Connect, and an internal ALB (`internal = true` as a literal) with WAFv2 (body size counted, rate rule blocking). RDS PostgreSQL 16 Multi-AZ, with its master password managed by RDS. S3 SSE-KMS, one EFS per module, private subnets with VPC endpoints (ecs, ecs-agent, ecs-telemetry among them), least-privilege task roles (S3 `GetObject` / `PutObject` on `<bucket>/<service>/*` only), and CloudWatch Logs under KMS with no default retention. No secret value is in Terraform: secrets are input ARNs. `terraform validate` returned Success and `fmt -check` passed, both run locally (not in CI, section 7). |
| Offline deploy lint | `scripts/check_deploy_templates.py` (+ `--selftest`), `scripts/e2e_deploy_templates.py`, CI step in `.github/workflows/ci.yml` job `deploy-perf-static` | 38 checks, by group: catalogue C1–C8, network N1–N5, entry point E1–E6, data D1–D7, services S1–S8, pins P1, residency R1, the lint itself L1–L2. They run on an HCL brace-matching parse, standard library only, with no Terraform binary. S8 holds each policy document to a closed action vocabulary and refuses any wildcard in an action, NotAction / NotResource / NotPrincipal, `managed_policy_arns` / `inline_policy` on a role, an Allow without a Sid or a literal Action, and S3 resources other than exactly `<bucket>/${each.key}/*`. S7 ties each module's guard `--store` to its Dockerfile VOLUME, its EFS `containerPath` and every module data-path environment variable. The selftest plants a failure for every id, plus extra plants: six at the lane's hand-off, 130 after the three integration-review rounds below, each failing exactly its id. It is a CI guard against accidental drift of the reference, not a security boundary against a deliberate author (`docs/DEPLOYMENT-AWS.md` §2). |
| AWS doc | `docs/DEPLOYMENT-AWS.md` (rewritten) | Covers the shape, the catalogue, the inputs, every criterion as a table row with its check id, and the one-time database setup (C collation, one schema per service). Known gaps are listed. |
| **F4** Cluster cache-invalidation bus | helix-common `cache/ClusterCacheInvalidation` (new); the five cache controllers (rbac, ai-governance, facility-types, llm-config, notification-templates); `DatabaseInfoController` | On PostgreSQL only, with `helix.cache.invalidation.bus` = `auto` (default) or `off`; anything else refuses to boot (`CACHE_INVALIDATION_BUS_INVALID`). It does nothing on SQLite. An invalidate on one instance publishes `pg_notify` on the one shared channel `helix_cache_invalidate`, with the payload `<service>|<cache>|<instance>`. Every instance listens on a dedicated connection, keeps only the notices whose payload names its own service (and not itself), and runs that cache's own invalidate (a received notice drops it, as the endpoint did on the sending instance). Repeats are coalesced on the trailing edge (1 s), so the last one is never lost. Every successful LISTEN (the first included, and every reconnect) EXPIRES every registered cache, keeping its last copy: the next read refreshes, and a refresh that fails serves the last copy at WARN, as a lapsed TTL does (a cache whose received notice was still deferred gets that notice's drop instead). A `SELECT 1` probe every 15 s under a 10 s socket timeout detects a half-open connection and reconnects (back-off 1 s → 30 s); the back-off returns to 1 s only once the new connection has answered its first probe, so a link that LISTENs and drops again keeps backing off. A failed publish is a WARN; the TTL stays the backstop. `GET /<svc>/api/schema/database` reports `cacheInvalidation` (mode, listening, caches, received, applied, reconnects, lastResyncAt). `e2e_cache_invalidation_bus` (NOTE-skips without PostgreSQL) first proves the stale control, so a pass cannot come from the TTL. It then covers delivery, the resync after reconnect, a frozen listener backend (SIGSTOP) being detected and recovered, the back-off reset only after a probe (5c), and a resync with config-service down that keeps every cache's last copy (7). |
| **F5** Module single-writer guard | `docker/module_single_writer.py`; `docker/Dockerfile.finextract`, `.aicam`, `.autoscoring` | Before it execs the module's unchanged command, the guard takes an `fcntl.lockf` lock on `<store>/.helix-single-writer.lock`. The fd is inheritable and exec keeps the PID, so the lock lives exactly as long as the module process. A second writer waits up to `--wait-seconds` (180) and then exits 75 (`MODULE_STORE_HELD`) without starting. It waits only while another process holds the lock (EACCES / EAGAIN): any other lock errno (ENOLCK, EINVAL / EOPNOTSUPP, EIO) exits 71 (EX_OSERR) at once with `MODULE_STORE_LOCK_UNSUPPORTED` naming the error, and never runs the command. The original CMD is byte-identical behind `--`. `e2e_module_single_writer` also checks that byte identity against the cut (read from `scripts/fixtures/module_cmd_cut_golden.json`) and exit 71 for each such errno (section 6). |
| **F6** HA inventory | `docs/DEPLOYMENT-HA-DR.md` §7 (the bus listener row), §8 (the in-JVM state table, the module-guard paragraph) | Every per-instance cache and in-memory state is classified BUS, TTL-BOUNDED, SAFE, KNOWN GAP or SINGLE-INSTANCE-GUARDED. KNOWN GAP: `ProtectedExportService` caps and `BuiltinCaptchaVerifier` challenges. The collateral-journey config refresh reaches only the instance it is called on (not on the bus). |
| **F7** Load-suite gates | `scripts/perf_load_suite.py`, `config/perf/targets.json` | Adds a gated `degradation` block: peak p95 / max(nominal p95, 50 ms) ≤ 2.0 per class. It also adds per-endpoint percentiles (reported, not gated), connection-error counts, and a durable-commit cluster (fsync, synchronous_commit and full_page_writes on, stated in the report). The selftest includes a byte-identity check against the cut's evaluator. It is not in `run_regression.py`, and CI runs only the selftest. |
| One measured run | `docs/handoff/w4-lane-f-perf/report.md`, `report.json` | PASS on every gate; the figures are below. |

**Measured run:** PostgreSQL 16.16, 4 CPUs, JDK 21.0.13.1.

| Class | Nominal p95 (4 VUs) | Peak p95 (12 VUs) | Degradation (peak / nominal) |
|---|---|---|---|
| Read | 132 ms | 129 ms | 0.97 |
| Write | 112 ms | 116 ms | 1.04 |
| Compute | 108 ms | 112 ms | 1.04 |

There were zero 5xx answers and zero connection errors. The figures re-read after the run were byte-identical.

## 2. Commits

| Commit | What |
|---|---|
| `0ed5ab53` | F1: task-role S3 credentials, the per-service key prefix, the S3 stub and suite, the air-gap check |
| `ff33401f` | F3: the client address behind the load balancer |
| `cceec98b` | F2: the AWS reference (catalogue, Terraform, offline lint, CI step, suite) |
| `90c1eefa` | F4: the cluster cache-invalidation bus |
| `2e109d1d` | F5: the module single-writer guard |
| `8f5629a4` | F6: the HA inventory of in-JVM state |
| `eebc5778` | F7: the degradation gate, per-endpoint figures, the durable cluster |
| `cbf64d2e` | Fixes for the independent review's confirmed findings (section 5) |
| `bb7c1bd8` | F7: one measured load run |
| `4d49d163` | Hand-off draft |
| (this file's commit) | Hand-off final: the full regression result |

## 3. Migrations

None. F1–F7 add no column. The lane's block, `.320`–`.329`, is unused, and `check_migration_parity.py` passes.

## 4. Verification

The final code state is `cbf64d2e`. Nothing after it touches code: `bb7c1bd8` is the report, `4d49d163` the hand-off
draft, and this commit the final hand-off. The clean build, the static guards, the frontend checks and the selftests
below were all re-run in the resuming session on `4d49d163`, with the same results.

| Step | Result |
|---|---|
| Clean build `mvn -DskipTests clean package -Dmaven.compiler.release=21` | OK. The helix-common embedded in the service jars was checked for `ClusterCacheInvalidation`. |
| Full regression on a FRESH `HELIX_DATA_DIR` after `run-all.sh` (219 entries) | **PASS: 219 suites, 16,926 passed, 0 failed** (47 min, run on `4d49d163`, whose code equals `cbf64d2e`). Report `regression-reports/20261223T072000.md`. The week-3 head was 214 suites / 16,714; the five new suites add 201 assertions and `e2e_airgap_check` grew. |
| New suites standalone, on the final code | `e2e_s3_document_store` 47/0 · `e2e_gateway_trusted_proxy` 29/0 · `e2e_deploy_templates` 64/0 · `e2e_cache_invalidation_bus` 40/0 · `e2e_module_single_writer` 21/0 · `e2e_airgap_check` 66/0 |
| `check_deploy_templates.py` / `--selftest` | 0 findings / 45 passed, 0 failed |
| `terraform validate` + `fmt -check` (local) | Success / OK |
| `perf_load_suite.py --selftest` | PASS |
| Frontend `npm ci`, `tsc`, `vite build` | OK (no UI change) |
| `ui-contract-lint.mjs --strict` | 0 violations in 202 files |
| Selftests: case, work, nomenclature, workbench, lint, screens, session, export, i18n, rtl | all exit 0 |
| Static guards: migration parity, HTTP client timeouts, pinned supply chain (14 files), airgap (20 checks), HTTP client inventory | OK / OK / OK / 20 passed, 0 failed / up to date |

The measured load run was made on `eebc5778`, before the review fixes. None of those fixes touches a request path the
suite measures. The bus probe adds one `SELECT 1` per instance every 15 s, and the S3 back-off only applies to S3.
`report.md`'s "Source tree" line lists every later change, the integration review's included, and which of them sit on
the measured path.

## 5. Independent review

Workflow `wf_ae503ed6-edc` ran three lenses (runtime code, tests and self-checks, deploy templates), and each lens had
an adversarial verifier. Nine findings were raised. All nine were confirmed real and all nine are fixed in `cbf64d2e`.

| # | Finding | Fix |
|---|---|---|
| 1 | The bus listener could not detect a half-open connection, for example on a failover with no RST: `listening` stayed true and notices were lost until the TTL. | A periodic `SELECT 1` under a socket timeout; a failure triggers reconnect + resync. The suite freezes the listener's backend with SIGSTOP and expects a reconnect. |
| 2 | No resync after the FIRST LISTEN, so invalidations sent while the instance booted or backed off were lost. | Resync after every successful LISTEN. The suite asserts the first-LISTEN resync. |
| 3 | Inside the refresh margin with the credentials endpoint down, every S3 call took a failing fetch while holding the lock. | A 10 s back-off while the cached key is still valid. The suite asserts no fetch inside the back-off. |
| 4 | The S3 rotation check depended on timing (cold-JVM first fetch). | The sleep is measured from the stub's recorded fetch time. |
| 5 | The air-gap check passed configurations the service refuses: a `127.evil.example` host, an ftp scheme, userinfo, static keys with task-role. | Mirrors the Java rule; three new plants. |
| 6 | Lint S8 ignored `managed_policy_arns` / `inline_policy` on `aws_iam_role`. | Both are refused; plants added. |
| 7 | Lint S8 missed partial wildcards (`s3:Get*`) and list-form jsonencode actions. | Any `*` or `?` in an action is refused. Every jsonencode Allow needs a Sid and a literal Action. Not* elements are refused. |
| 8 | Lint S8 accepted wider S3 resources beside the per-service one. | Resources must be exactly `["${aws_s3_bucket.X.arn}/${each.key}/*"]`, with only GetObject / PutObject. |
| 9 | Lint S7 / D5 did not tie the guard's store to the EFS `containerPath` or the module's data-path environment. | Both are tied; plants added. |

The week-4 integration review later refined fixes 1-3 (the resync expires rather than drops, the back-off resets only
after a probe, the S3 failure window and margin re-poll): see "Integration review fixes (runtime)" below.

Two more fixes came from my own pass:

- The CloudWatch Logs KMS grant lists its seven actions explicitly instead of a wildcard.
- A security.tf comment was corrected.

## 6. Decisions taken

The brief's conservative defaults 1–15 are all taken as written:

1. ECS Fargate.
2. The ALB is internal, as a literal.
3. WAF is always attached.
4. The task role is the only S3 credential on AWS.
5. The credentials-endpoint rule is closed, in code.
6. Per-service key prefixes.
7. No secret value in Terraform.
8. `sslmode=require`.
9. Plain HTTP inside the VPC.
10. One trusted hop.
11. The bus is on by default on PostgreSQL only, and a master approval does not invalidate by itself.
12. The modules run single-instance with the guard.
13. Degradation bound 2.0 at p95, with a 50 ms floor.
14. The standard-library driver stays.
15. `readonlyRootFilesystem` stays off; the CPU architecture is a variable.

The lane also took these:

| # | Decision | Why (the conservative choice) |
|---|---|---|
| L1 | The task role reads `RELATIVE_URI` first; the authorization token is sent only on the FULL_URI form; only address literals are accepted, never a hostname. | No DNS answer can redirect the credentials fetch. |
| L2 | D6 sizes the connection budget with a ×2 deploy-overlap factor (max_connections 500 against 396 needed at double task count). | A rolling deploy briefly runs old and new tasks together. |
| L3 | `log_retention_days` has no default; the lint requires at least 90. | Retention is a records-policy decision (owner question 4). |
| L4 | The Terraform lock file and the backend block are not committed. | Owner question 13; the reference must not pick an account's state store. |
| L5 | The module health-check grace period is 600 s, rather than shortening the guard's 180 s wait. | A replacement task during a rolling deploy waits for the old writer instead of being killed. |
| L6 | The bus coalesces on the trailing edge rather than dropping a repeat. | The last invalidate always lands after the last write. |
| L7 | Every (re)LISTEN EXPIRES every registered cache, keeping its last copy; a received notice still drops its cache. | After a gap in listening the next read of every cache refreshes from its source, so a notice missed in the gap cannot outlive that read; if the source cannot answer, the last copy is served, as a lapsed TTL does, rather than taken away (a reconnect often coincides with the source's own outage). |
| L8 | S3 re-poll is at most every 10 s while a key is valid (a failed refresh, or a key returned inside the 5-minute margin); a failed fetch with no valid key is remembered for 2 s. | Bounded load on a failing endpoint, a still-valid key keeps serving, and callers with no key are refused at once instead of queueing on the lock. |
| L9 | The `degradation` block ships in `config/perf/targets.json`. | The bound is configuration, not code. |
| L10 | The collateral-journey config refresh is not put on the bus (recorded in HA-DR §8). | It is outside the five caches the brief names, so it was documented rather than widened. |

## 7. What was cut (T5), as written follow-ups

1. **Helm chart for EKS.** It must set `SERVER_FORWARD_HEADERS_STRATEGY=NONE`. Spring Boot detects Kubernetes and would otherwise trust forwarded headers, bypassing `helix.gateway.trusted-proxies`. The lint needs equivalent checks for the chart.
2. **Two-instance load measurement** behind a local round-robin, with the bus on, reporting the cross-instance invalidation latency.
3. **Protected exports and the built-in CAPTCHA across instances.** Each needs a per-service store and migrations in `.320` on both lines. Until then, HA-DR §8 records both as KNOWN GAP: per-instance caps, and a challenge must be answered on the instance that issued it.
4. **`terraform validate` in CI**, using a SHA-pinned setup action and a pinned Terraform version. Today it is run locally only, and CI runs the offline lint.
5. **Module restart RTO drill**: kill the module task, measure the time until the replacement holds the lock and answers health, and record it in HA-DR §8. Module RTO / RPO stay Not stated until then.

## 8. Open questions for the owner

These are the brief's questions 1–13, each with the default the lane shipped, and question 14, raised by the
integration review.

| # | Question | Shipped default |
|---|---|---|
| 1 | TLS between services (Service Connect with AWS Private CA)? | Plain HTTP inside private subnets, with security groups mirroring the compose trust. |
| 2 | `sslmode=verify-full` with the RDS CA bundle in the images? | `sslmode=require`. |
| 3 | WAF on an internal ALB: rate threshold, block or count? | Kept. Rate rule blocks at 20,000 requests per 5 minutes per address (variable `waf_rate_limit`); body size counted, so the gateway's 413 stays the limit of record. |
| 4 | CloudWatch log retention? | No default; the deployer must state at least 90 days. |
| 5 | Should one invalidate reach every service, and should a master approval invalidate by itself? | Same service only; approval invalidates nothing; TTL backstop. |
| 6 | Should the credentials endpoint be an egress channel? | No: a closed rule in code (decision 5). |
| 7 | Build the shared store for protected exports and CAPTCHA (T5)? | Not built; KNOWN GAP. |
| 8 | Is the degradation bound (2.0, 50 ms floor) acceptable? | Gated at 2.0; measured 0.97–1.04. |
| 9 | Move the module stores to PostgreSQL for multi-instance modules? | No: single instance plus the guard. |
| 10 | Who verifies EFS lock semantics on AWS? | Not verified on AWS. The guard relies on EFS's NFSv4 byte-range locks, and the suite proves the guard on a local filesystem only. Proposed: the deployer's first-environment acceptance runs the guard twice against the mounted EFS. |
| 11 | CPU architecture: x86_64 or ARM64? | A variable, x86_64 by default. |
| 12 | Read-only root filesystem? | Off (unproven for the JVMs). |
| 13 | Commit the Terraform lock file, from which `terraform init`? | Not committed. |
| 14 | How does the one-time database setup (`docs/DEPLOYMENT-AWS.md` §3 step 6) reach RDS? The RDS security group admits 5432 only from the Java services' task groups (N4), the reference has no bastion or setup group, and the interactive `\password` step rules out a one-off non-interactive ECS task (ECS Exec is off, S5). | Known gap, recorded in DEPLOYMENT-AWS §4: no route in the reference. Until the owner chooses a setup path (a setup security group and host, or a scripted setup task with its own secret), the bank adds a temporary, out-of-template ingress rule for its setup host and removes it after the setup; the lint refuses it as a rule of the template (N4). |

## 8a. Lane f's answers to HA-DR §9 items 1, 4 and 5, for the integrator

§9 itself is not edited. These are proposed for folding in.

- **Item 1 (synchronous vs asynchronous).** On the AWS reference, RDS Multi-AZ keeps a synchronous standby in a second availability zone. So RPO is 0 against the loss of the primary's host or zone, with automatic failover in about one to two minutes. This holds whatever the self-managed reference config does, which stays asynchronous streaming replication. Cross-region DR is not built: lint R1 refuses a cross-region resource. RPO against a region loss is therefore the last snapshot, Not stated as a figure.
- **Item 4 (data-copy tool).** None is built. The AWS reference assumes **PostgreSQL from day one**. An existing SQLite deployment moving to AWS needs a separate migration, which is still the owner's decision.
- **Item 5 (role per service).** The reference uses the **single application role**: one RDS secret and one schema per service, as in `docs/DEPLOYMENT-AWS.md`'s one-time setup. Per-service roles with schema-scoped grants remain the owner's option. The catalogue's per-service secret ARN input already allows it without template changes.

## 9. Proposed CLAUDE.md text

These are proposed additions to "Conventions and footguns", not applied.

- **On AWS, the S3 credential is the task role, and only the container endpoint supplies it** (Theme S F1).
  `helix.dms.s3.credentials` `static` (default) | `task-role`. Task-role reads only the ECS credentials endpoint
  (`169.254.170.2`, or a loopback FULL_URI literal; never IMDS, never a hostname) and is never mixed with static keys
  (`S3_CREDENTIALS_AMBIGUOUS`); its client is `urlConnection().noProxy().noRedirects()`. `helix.dms.s3.key-prefix`
  scopes each service to `<bucket>/<service>/*`. `airgap_check.py` `DMS_S3_CREDENTIALS` mirrors the rule. `e2e_s3_document_store` uses `scripts/s3_stub.py`.
- **The gateway trusts X-Forwarded-For only from listed proxies, one hop** (F3). `helix.gateway.trusted-proxies` (CIDRs,
  empty = the header is ignored). The client address for the rate limiter, the login throttle and `X-Helix-Client-Address`
  comes only from `ClientAddress`. Never read XFF anywhere else. `e2e_gateway_trusted_proxy`.
- **`deploy/aws` is linted offline, and a `.tf` file the lint does not cover is not allowed** (F2).
  `scripts/check_deploy_templates.py` (CI, with `--selftest`) checks `services.json` against the repo and the Terraform
  against `docs/DEPLOYMENT-AWS.md`'s criteria (C/N/E/D/S/P/R/L). A new service is added to `services.json`. A new
  criterion gets a check id, a selftest plant and a doc row. IAM stays inline, Sid'd and wildcard-free.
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
- **The load suite gates degradation** (F7). `config/perf/targets.json` `degradation` (peak p95 / max(nominal p95,
  floor) ≤ bound) is configuration. A measured run states its durability settings.

## Integration review fixes (deploy reference and lint)

The week-4 integration review (lane f, deploy lens) confirmed seventeen findings on the AWS reference, its lint and its
documents. All seventeen are fixed on branch `w4fx-f-d`: `fb3841c9` (the Terraform), `0da5a363` (the lint, its
selftest and `e2e_deploy_templates.py`) and the documents commit after them. Each tightened rule has a selftest plant
that fails exactly its id (29 new plants, named below as `--selftest` prints them), and two accepted shapes must report
nothing. The lint as it stood at the cut misses every new plant except four whose rule already held (the C2 one, the two
P1 refusals and the directory beside the reference); those plants now keep their rule from being lost.

| Finding | Fix | Proof |
|---|---|---|
| f-security-2: S8 never read a `jsonencode` policy's Resource or Principal, took a wildcard ARN in a policy document, ignored `not_resources`, exempted `sts:AssumeRole` on `"*"` | Every statement of every `jsonencode` policy (role, key, bucket, file system, endpoint) is read: literal Sid and Effect, no Not* element, no wildcard action, resource or principal in an Allow but the named exceptions (`S8_EXCEPTIONS`: the key policy's `AccountAdministers` and `CloudWatchLogsEncrypts`, the endpoints' three statements). Policy documents: no `not_actions` / `not_resources` / `not_principals`; a wildcard resource only for `ecr:GetAuthorizationToken`, the service's own S3 prefix or its own log streams; the trust principal only `ecs-tasks.amazonaws.com`. A role policy and a trust policy must be policy documents. The `sts:AssumeRole` exemption is gone. `secret_arns` is validated as whole secret ARNs (`variables.tf`). | S8 plants: a jsonencode role policy reading every secret; sts:AssumeRole on every role; a wildcard secret ARN in a policy document; not_resources in a policy document; a role that trusts every principal; a wildcard principal in a file system policy; a key policy the lint cannot read; secret ARNs that may be wildcards |
| f-security-3: no VPC endpoint carried a policy (AWS's full-access default) | `network.tf`: the S3 gateway endpoint allows only `GetObject` / `PutObject` on the document store's objects and `GetObject` on `prod-<region>-starport-layer-bucket/*`; every interface endpoint allows only principals of this account (`aws:PrincipalAccount`; `aws:ResourceAccount` is not used, since `ecr:GetAuthorizationToken` has no resource account). N3 pins both texts. | N3 plants: the S3 endpoint with AWS's default full-access policy; an interface endpoint Allow not bounded to the account |
| f-security-4: the setup typed the application password into SQL | `docs/DEPLOYMENT-AWS.md` §3 step 6: `CREATE ROLE helix_app LOGIN;` then psql's `\password helix_app`, which sends only the verifier; the plaintext is never typed into SQL. | D3 still finds the C-collation `CREATE DATABASE helix` in the doc (lint 0 findings) |
| f-conformance-1: override files and second blocks were never modelled | L1 refuses `override.tf` / `*_override.tf` (not parsed) and a second resource, data source, variable, output, module or local of one name. | L1 plants: an override file; a resource declared twice |
| f-conformance-2: `*.tf.json` and other files passed L1 unread | L1 admits only `*.tf`, `services.json` and `.terraform.lock.hcl`; anything else, `*.tf.json` included, is a finding. | L1 plants: Terraform JSON configuration; a directory beside the reference |
| f-conformance-4: N4 checked neither ports, protocol nor extra rules | Every security-group rule must be one of the closed shapes (`SG_RULE_SHAPES`, on `tcp`, `from_port = to_port`), and the trust locals (`java`, `modules`, `behind_alb`, `edges`) are pinned. | N4 plants: a module reachable from every service on every protocol; a service-to-service edge on every protocol and port; the database reachable from the load balancer; the Java trust widened to every entry but the UI |
| f-conformance-5: the endpoint deny covered five object actions | `s3.tf`: `DenyOutsideTheVpcEndpoint` denies `s3:*` on `<bucket>/*`. Deviation, recorded in D4: bucket-level actions are not tied to the endpoint, so the deploying principal can manage the bucket from outside the VPC (`HeadBucket` is `s3:ListBucket`); no task role holds a bucket-level permission. D4 pins the policy as exactly its two statements. | D4 plants: the endpoint deny narrowed to one action; a third statement in the bucket policy |
| f-conformance-6: S3 never read `local.rendered_env` | The container's `environment` must be the rendered one, `local.rendered_env` exactly the catalogue's `calls` + `environment` with each placeholder replaced once, and `local.placeholders` filled from the pinned sources. | S3 plants: a key injected into the rendered environment; a placeholder filled from outside the template; a container value that is not the rendered one |
| f-conformance-7: ECR's key and the retention floor were not checked | D7: each repository's `kms_key` is the customer-managed key's ARN; the `log_retention_days` validation must be exactly a `contains([...])` list or a `>=` bound, with a floor of at least 90. | D7 plants: the image repositories on the AWS-managed key; log retention allowed below 90 days |
| f-conformance-8: the documented `backend.tf` and `.terraform/` failed the lint | P1 accepts one optional `deploy/aws/backend.tf` holding only `terraform { backend "<type>" {} }` and refuses anything more; L1 skips `.terraform/`. `versions.tf` and the doc name the same mechanism (`terraform init -backend-config=...`). | P1 plants: a backend.tf holding more than the backend; a backend block in the reference itself. Accepted shapes, zero findings: the bank's backend.tf; terraform init's .terraform/ and the lock file. Terraform 1.9.8 validates the reference with that `backend.tf` beside it. |
| f-conformance-9: nothing said to build the UI for the API host | §3 step 4: build the frontend with `--build-arg VITE_GATEWAY_URL=https://<api_hostname>`. | Document only |
| f-conformance-10: D5 read a substring of the mount target's `for_each` | D5 pins the mount target exactly: one per (module, zone) pair, in that zone's subnet, under the module's group; NFS only from the module is N4's shape. | D5 plant: mount targets in one Availability Zone only; N4 plant: a module reachable from every service on every protocol |
| f-conformance-11: `terraform apply` ran before any image existed | §3 steps 3-5: `terraform apply -target=aws_ecr_repository.service -var 'image_digests={}'`, then build and push, then the full apply with the digests. | A `terraform test` with a mock provider, on a scratch copy: the targeted plan adds 15 (the key and the 14 repositories); a full plan with `{}` fails (invalid index); a full plan with 14 digests passes |
| f-conformance-12: the gap read as "counters per instance" | §4 states HA-DR §8's verdict: a prepared copy or a challenge can fail on another task (404 / refused), the caps are per task, follow-up the per-service store (`.320` on both lines). | Document only |
| f-conformance-13: API-PLATFORM said oidc / ldap share one bucket behind a balancer | The bullet now says the limiter keys on the caller's address: the socket peer without `helix.gateway.trusted-proxies` (raise the limits for that case only), the client address with the balancer's subnets listed. | Document only |
| f-conformance-14: the F4 and F5 rows named the wrong channel and lock | F4: one shared channel `helix_cache_invalidate`, each instance keeping only notices naming its own service. F5: `<store>/.helix-single-writer.lock`. | Checked against `ClusterCacheInvalidation.CHANNEL` and `module_single_writer.py` `LOCK_NAME` |
| f-testhonesty-3: the C2 plant only removed a field | A second C2 plant adds a compose service with no catalogue entry. Making C2's comparison one-way (`set(svcs) - set(compose)`) leaves that plant with no finding, so the selftest fails. | C2 plant: a compose service with no catalogue entry |

Verification on `w4fx-f-d`: `check_deploy_templates.py` 38 checks, 0 findings; `--selftest` 76 passed, 0 failed;
`e2e_deploy_templates.py` 95 passed, 0 failed (it now also counts the accepted shapes); Terraform 1.9.8 (SHA256SUMS
signature checked) `fmt -check` and `init -backend=false && validate` on a scratch copy: OK / Success. The endpoint
policies are **not verified on AWS**: the first environment's acceptance must pull an image, write a log, read a secret
and start Service Connect through them.

### Round 2 (branch `w4fx-f-2`)

The round-2 verifier reproduced bypasses of three of the findings above and one new one. All are closed in
`14f2161b` (L1) and `ad3c65d2` (S8, N3, N4, D4, D5, D6, S1–S6), with the rows of `docs/DEPLOYMENT-AWS.md` §2 stating
each tightened rule; no `.tf` file and no Java changed. Every new plant gave 0 findings under the lint as it stood
before the round (`bc0c4fee`) and gives exactly its id now, except the editor backup, which L1 already refused and
which now keeps that rule from being lost (40 plants, 39 of them proven bypasses).

| Finding | Fix | Plants (as `--selftest` prints them) |
|---|---|---|
| f-security-2 (S8) | A policy document is its literal `statement` blocks only (`for_each` aside): no `source_policy_documents` / `override_policy_documents` / other attribute, no `dynamic` block; a statement holds only `sid`, `effect`, `actions`, `resources`, `principals`, `condition`, and `principals` only `type` + `identifiers`. A document's `resources` is literal strings, resource ARNs (`aws_<type>.<name>[each.key].arn`) or the service's own S3 prefix, or exactly `values(var.secret_arns)` (the only variable), the service's log streams or its repositories, never a local. String literals are read as Terraform decodes them (`"\u002a"` is `*`), and the exact comparison ignores whitespace outside quoted strings only (so D4's pinned deny cannot gain a space inside its condition key). `kms:ViaService` is a `StringEquals` on `<service>.${var.region}.amazonaws.com`. The key policy's `AccountAdministers` and `CloudWatchLogsEncrypts` are pinned WHOLE, Principal and Condition included; any other `jsonencode` Allow names literal or resource ARNs and trusts only a role of this tree. `secret_arns` is a `map(string)` whose validation is exactly the whole-secret regex. Each task definition runs under its own task role, and the execution document is attached only to the execution role. | S8: an override document merged into a policy document; a source document merged into a policy document; a dynamic statement in a policy document; a wildcard resource through a local; a wildcard action and resource written as escapes; KMS through any service; the key administrator moved to another account; the logs grant repurposed to another account; a file system policy resource through a local; a file system policy principal through a local; a file system policy that trusts another account; a secret ARN validation with an escape; secret ARNs typed as anything; every task run under one Java service's role; the execution role's policy attached to a module's task role. D4: a space inside the TLS-only deny's condition key |
| f-conformance-4 (N3, N4, D5, D6) | N3 pins the interface endpoints' `OwnAccountPrincipalsOnly` statement whole. N4 pins `local.catalogue = jsondecode(file("${path.module}/services.json"))` and `local.services = local.catalogue.services` exactly, so no trust local can be widened through them, and every membership: each `aws_ecs_service` has exactly one, non-dynamic `network_configuration` whose `security_groups` is `[aws_security_group.service[each.key].id]` and runs `aws_ecs_task_definition.service[each.key].arn`; the database is in `[aws_security_group.rds.id]`, the load balancer in `[aws_security_group.alb.id]`, the interface endpoints in `[aws_security_group.endpoints.id]`. D5 / D6: one service over `local.modules`, one over `local.replicated`, and `local.replicated` pinned. | N3: the interface endpoint statement given another account's principal. N4: a frontend edge injected through local.services; a module's kind swapped through local.services; an environment key injected through local.services; the catalogue's text rewritten in local.catalogue; a module service holding a Java service's group; the load balancer's group on every replicated service; the database in a second group; the load balancer in the gateway's group; the interface endpoints in a service's group; a module's container run under a Java service's key. D5: a second service over the modules; the replicated services widened to the modules. D6: a second service over the replicated entries |
| f-conformance-6 (S1, S2, S3, S5, S6) | `container_definitions` must be a `jsonencode` of a literal one-object list, each key once and none outside the known set (no `environmentFiles`); `environment` is exactly the rendered for-expression over `local.rendered_env[each.key]`, `secrets` exactly the one over `each.value.secrets`, `image` exactly `var.image_digests[each.key]`, `privileged` the literal `false`, `linuxParameters` and `portMappings` exactly the shipped ones, the health check's `command` exactly `local.health_command[each.key]` and its `startPeriod` a literal in range. | S3: the container environment replaced through a merge; a second environment key in the container definition; environment files beside the rendered environment. S2: an image chosen by a condition on the digest. S5: privileged computed to true; a capability added under a quoted key. S1: a start period computed below the compose start period. S6: a health check command chosen by a condition |
| new-d-559 (L1) | Terraform ignores a name starting with `.` (and one ending `~`), so a block moved there satisfied the lint and was never applied. L1 refuses every such name under `deploy/aws`, unread, except `.terraform/` (skipped) and `.terraform.lock.hcl` (accepted); `~` stays refused. The verifier's own probe (the bucket policy moved to `.policy.tf`) now reports L1 and D4 (the policy D4 requires is missing), so the L1-only plant moves the file system policy, which no check requires present. | L1: a checked block moved to a dot-prefixed file Terraform ignores; an editor backup Terraform ignores |

Verification on `w4fx-f-2`: `check_deploy_templates.py` 38 checks, 0 findings; `--selftest` 116 passed, 0 failed (38
id plants, 75 extra plants, two accepted shapes, the shipped tree in a copy); `e2e_deploy_templates.py` 135 passed, 0
failed; `e2e_module_single_writer.py` 44 passed, 0 failed (it imports the lint's module helpers); Terraform 1.9.8
`fmt -check` and `init -backend=false && validate` on a scratch copy: OK / Success; `check_pinned_supply_chain.py` OK
(14 files); `airgap_check.py` 20 checks, 0 failed.

### Round 3 (branch `w4fx-f-3`)

The round-2 verifier left twelve items open (`f-security-2`, `f-conformance-4`, `f-conformance-6`, `new-d-559`,
`r3-new-1` to `r3-new-8`). The framing for this round: the lint is a CI guard against ACCIDENTAL drift of the
reference, not a proof against an author deliberately writing Terraform to defeat it; that is caught by reviewing
`terraform plan` and by the bank's own policy-as-code. `docs/DEPLOYMENT-AWS.md` §2 now opens with that paragraph, each
row says exactly what the lint checks, and §4 lists what it does not. No `.tf` file and no Java changed. Every new plant
gave 0 findings under the lint as it stood before the round (`155adbff`) and gives exactly its id now (55 plants).

| Finding | Fix | Plants (as `--selftest` prints them) |
|---|---|---|
| r3-new-1; new-d-559 A, B; f-security-2 B1; f-conformance-4 B2; f-conformance-6 B3 (the HCL reader) | `8b9ab289`. Each `.tf` file is read with `newline=''`, CRLF one newline. L1 refuses a lone CR, every other control character but TAB / LF (C0, DEL, C1) and any non-ASCII whitespace, anywhere; a heredoc ends where HCL ends it (the closing line trimmed of Go's whitespace set). A file that is not UTF-8 is an L1 finding. | L1: a checked block on CR-separated lines behind a comment (Terraform reads one comment); a vertical tab after a heredoc's closing marker (Terraform ends the heredoc there); a form feed in a comment; a no-break space in a comment; an escape character in a comment. Accepted: CRLF line ends throughout a .tf file |
| r3-new-2; new-d-559 C1–C4; f-conformance-4 T1; f-conformance-6 T1; f-security-2 T2 (`count`, `for_each`) | `8b9ab289` refuses `count` on every resource and data block (L1). `87e00bb2` pins every `for_each` to exactly its collection (`FOR_EACH_PINS`, under the criterion of the block's type); a block of a pinned type the table does not name takes none. | L1: count = 0 on the bucket's public access block; count = 0 on the bucket policy; count = 0 on the WAF association. S3: a secret injected through the task definition's for_each. S8: the document-store policy given to every entry through its for_each; the task roles filtered to the replicated entries. D5: the module backups filtered to none. N4: a module's file system group filtered out. D7: the log groups filtered to the Java services. S2: the image repositories filtered. S6: a target group filtered. |
| r3-new-3 (one block per one-object type) | `87e00bb2`: `SINGLETONS`, exactly one of the database, its two groups, the bucket and every `aws_s3_bucket_*` type, the web ACL, its association and logging configuration, the load balancer, the key, every `aws_efs_*` type. | D4: a second public access block on the bucket, every block off; a second bucket policy replacing the two denials; a second versioning block suspending versions. E5: a second web ACL with no rules on the load balancer; a second WAF logging configuration without redaction. D1: a second database instance beside the checked one. D7: a second customer-managed key. D5: a second, disabled backup policy on every module store; a second set of mount targets in the load balancer subnets. |
| r3-new-4 (attachments) | `87e00bb2`: the database's parameter and subnet groups, every `aws_s3_bucket_*` `bucket`, the WAF association's two ARNs, the logging configuration's ACL and destination, every `aws_efs_*` `file_system_id`, each exact. | D2: the database on AWS's default parameter group. D1: the database in another subnet group. E5: the load balancer associated with a web ACL outside the template; WAF logging configured on another web ACL. D4: encryption configured on another bucket; the public access block on another bucket. D5: a module's backups pointed at another module's store. |
| r3-new-5 (E5) | `c3f2092f`: a managed group's rule has `override_action` exactly `none {}`, any other rule an action of exactly `block {}`; the only rule action override is SizeRestrictions_BODY to exactly `action_to_use { count {} }`; no `scope_down_statement`, no dynamic block in the web ACL. | E5: the common rule set in count mode; the known-bad-inputs rule set in count mode; a second rule action override in the common rule set; the common rule set scoped down to one path; an allow rule ahead of the managed rule groups; a dynamic rule in the web ACL. |
| r3-new-6; f-conformance-4 V2 (validations) | `c3f2092f`: `availability_zones` (N1), `client_cidrs` (N4), `db_engine_version` (D1) and `image_digests` (S2) are compared exactly with the shipped condition and type; the substring needles are gone. | N4: a client CIDR validation that admits the internet. S2: an image validation that admits a tag; image digests typed as anything. D1: a database version validation that admits any version. N1: an Availability Zone validation that admits one zone. |
| f-conformance-4 E1 (security groups) | `c3f2092f`: an `aws_security_group` holds no ingress / egress attribute or block and no `dynamic` block. | N4: a dynamic ingress block on the database's group. |
| f-security-2 G1, G2, F1 (S8 least privilege) | `2ac89c40`: a closed action vocabulary per policy document, compared as written (a document not in the table is refused); no `iam:` / `sts:` action outside the trust document, in a document or in a `jsonencode` Allow (a Deny only narrows); `values(var.secret_arns)`, the log streams and the repositories only in the execution document; every role assumes exactly `ecs_tasks_assume`, whose `aws:SourceAccount` condition is pinned; the EFS file system policy pinned whole (and required, D5); the key policy exactly its two named exceptions; `task_s3` / `task_efs` `for_each` pinned (T2, the `for_each` row above; B1 is the reader row). | S8: every input secret read through a module's task-role document; a task role that may rewrite its own policy; a task role that may assume the execution role; a KMS action spelled in capitals, outside the ViaService rule; the execution role allowed to push images; a module's mount as root without its access point; the module store's TLS-only deny removed; a third statement in the key policy; the trust policy's source-account condition removed; a role trusting another document; a policy document this lint has no vocabulary for. |
| r3-new-7 (doc rows) | `docs/DEPLOYMENT-AWS.md` §2: the threat-model paragraph, the three cross-row rules (for_each, one block per type, attachments), and the N1, N4, E1, E5, D1, D2, D4, D5, D7, S2, S3, S6, S8 and L1 rows re-worded to what is checked. §4 lists what is not: the resources each action names inside a vocabulary, the `client_cidrs` validation's two spellings, the provider / meta-argument / top-level blocks the lint does not read. | none (L2 checks only that every id has a row, not what the row says) |
| r3-new-8 (this row) | The offline-lint row above now groups the checks as the lint and §2 do. | none |

The round-2 plant "a checked block moved to a dot-prefixed file Terraform ignores" now moves the KMS alias: D5 now
requires the file system policy it used to move, which would add D5 to that plant.

Verification on `w4fx-f-3`: `check_deploy_templates.py` 38 checks, 0 findings; `--selftest` 172 passed, 0 failed (38
id plants, 130 extra plants, three accepted shapes, the shipped tree in a copy); `e2e_deploy_templates.py` 191 passed,
0 failed; `e2e_module_single_writer.py` 44 passed, 0 failed (it imports the lint's module helpers, kept);
`check_pinned_supply_chain.py` OK (14 files); `airgap_check.py` 20 checks, 0 failed. No `.tf` file changed, so
Terraform was not re-run; the 55 new plants were each run against the lint at `155adbff` (0 findings) and now (exactly
their id).

## Integration review fixes (runtime)

The week-4 integration review (lane f, runtime lens) confirmed eleven findings on the S3 credentials, the cache bus,
the module guard and their suites. All eleven are fixed on branch `w4fx-f-r` (`dc7ad9d5`, `7ce090ff`, `afa16603`,
`5db5ee06`, `cf59c65b`, `e7b3474a`, `e817d6a9`), merged at `db760c90`. No migration and no pom change was needed.

| Finding | Fix | Proof |
|---|---|---|
| f-correctness-1: the resync after a (re)LISTEN dropped every cache, so a reconnect during config-service's outage took away the RBAC directory, the AI controls and the templates; the back-off reset right after LISTEN | Each cache registers two handlers: `invalidate` (run on a received notice, unchanged) and `expire` (run on every resync; the next read refreshes and a failed refresh serves the last copy at WARN, as a lapsed TTL does). Expire was added to the AI-governance client, the notification template and route resolver and the RBAC directory (directory, action-role and posture snapshots, whatever `invalidate-keeps-stale` says); facility types already kept their copy, and the LLM config passes one handler twice (it has no stale path). A cache whose notice was still deferred gets that notice's drop. The back-off returns to its initial value only once the new connection has answered its first `SELECT 1` probe. HA-DR §7 and §8 updated. | `e2e_cache_invalidation_bus` section 7: with config-service stopped across B's reconnect, B still authorises the known actor, still refuses covenant-intel 403 and still holds the template; every refresh failure is a WARN serving stale and "fetch failed and no snapshot" never appears. Section 5c: B's listener dropped before its first probe waits 18000 ms, dropped after a probe answered waits the initial 9000 ms |
| f-correctness-2: with no valid key and the endpoint down, every S3 call made its own failing fetch under the lock | A failed fetch with no valid key is remembered for `FAILURE_BACKOFF` (2 s, from the failure): every caller in the window gets the same 502 at once, with no fetch and no wait on the lock (checked before and after taking it); a successful fetch clears it. Static keys unchanged. | `e2e_s3_document_store` section 3: inside the window the next upload is the same 502 with NO fetch; after it, a burst of 5 uploads makes exactly ONE fetch, every one 502, and no row is written |
| f-correctness-3: a key returned already inside the 5-minute margin was refetched on every call | `retryAfter` becomes the earlier of now + `RETRY_BACKOFF` (10 s) and the key's expiration: the key is reused while valid and the endpoint polled at most every 10 s. | Section 3: after the margin key is issued, the next upload makes NO fetch and is signed by that (third) key id |
| f-correctness-4: the module guard polled on every lock errno, so a file system without POSIX locks waited 180 s and read as "held" | It polls only on EACCES / EAGAIN. Any other errno (ENOLCK, EINVAL / EOPNOTSUPP, EIO) exits 71 (EX_OSERR) at once with `MODULE_STORE_LOCK_UNSUPPORTED` (strerror, errno number and name, "not another instance", HA-DR §8), closes the fd and never runs the command. HA-DR §7 and §8 document exit 71. | `e2e_module_single_writer` section 6: for ENOLCK, ENOTSUP, EINVAL and EIO, exit 71 within 2 s under a 5 s wait, the errno named, no `MODULE_STORE_HELD`, no "waiting up to", no marker; control: EAGAIN and EACCES through the same patch wait 1 s and exit 75 |
| f-security-1: the credentials client's `noProxy()` did not take effect on the JDK transport, so a JVM-wide proxy saw the credentials request and its token | The client is `HelixRestClients.named(...).urlConnection().noProxy().noRedirects()`; the `HelixRestClients.noProxy()` javadoc no longer says the JDK transport uses no proxy. `docs/HTTP-CLIENT-INVENTORY.md` regenerated (`--check` passes). | Section 3b: a task-role service under `-Dhttp.proxyHost` with an empty `http.nonProxyHosts` (loopback proxied too); positive control, the recording proxy saw its config-service reads; it never saw `/creds` or any S3 request; second control, a default JDK `HttpClient` under the same flags sends `/creds` and its Authorization header through the proxy |
| f-testhonesty-1: B's stale controls were read inside the RBAC TTL and the resync could pass on `lastResyncAt` alone | B's stale reads are 6.5 s or more after its own read (past the 5 s TTL); section 5 raises B's initial back-off to 9000 ms so it is still away, and asserts `applied` rose for each of the five caches. | `e2e_cache_invalidation_bus` sections 2 and 5 |
| f-testhonesty-2: the cut comparisons ran `git show` of the cut and fell back to a shape check without history | Goldens generated from the cut's own code: `scripts/fixtures/perf_evaluate_cut_golden.json` (6 cases, 46 gates, compared byte for byte) and `scripts/fixtures/module_cmd_cut_golden.json` (the three CMDs). A missing or unreadable golden is a FAIL; the shape-only fallback is gone. | `perf_load_suite.py --selftest`; `e2e_module_single_writer` section 7 |
| f-testhonesty-4: "the wrong-secret write stored nothing" could not fail | The stub must record exactly ONE PUT for the attempt, under `AKIASTATICSTUB`, with `verified` false (no retry, no fallback); the no-row check stays. | `e2e_s3_document_store` section 2 |
| f-testhonesty-5: the refresh-outage log check matched the message at any level | One line must carry both ` WARN ` and "task-role credentials refresh failed", and no ` ERROR ` line may carry the message. | `e2e_s3_document_store` section 3 |
| f-testhonesty-6: "another service's invalidate does not reach B" passed when nothing was sent | A psql session LISTENs on `helix_cache_invalidate` first; positive control, config-service's `llm-config` and `notification-templates` payloads went over the channel; only then is B's `received` asserted unmoved, and config-service is asserted to run the bus with its two caches. | `e2e_cache_invalidation_bus` section 4 |
| f-testhonesty-7: a load report did not say which source tree it measured | `build_provenance()` records `git rev-parse HEAD` and a dirty flag (or Not stated with the reason) before measuring; `report.json` gets `build`, `report.md` a "Source tree:" line. The measured run was not repeated: `docs/handoff/w4-lane-f-perf/report.md` names `eebc5778` and every later change, and which sit on the measured path. | `perf_load_suite.py --selftest` renders a report into a temporary directory and asserts both |

Not tested locally: the `RELATIVE_URI` form (`169.254.170.2`), for want of a link-local credentials server; the proxy
case is proven on the loopback `FULL_URI` form, and the JDK's default proxy selector was checked separately to proxy
`169.254.170.2` under `http.proxyHost`.

---

- **ASSUMPTIONS:**
  - The coordinator's anchors for `run_regression.py` (after `e2e_fx_persistence`, before `e2e_api_platform`) and the
    CI job `deploy-perf-static` hold at the merge.
  - EFS byte-range locks behave like the local `lockf` (owner question 10).
- **UNVERIFIED ITEMS:**
  - The Terraform has never been applied to an AWS account. Only `validate` and the offline lint have run.
  - EFS lock semantics on AWS.
  - The Multi-AZ failover time quoted in 8a is AWS's published behaviour, not measured here.
  - The task role's `RELATIVE_URI` form (`169.254.170.2`); the suites prove the loopback `FULL_URI` form only.
- **OPEN QUESTIONS:** section 8, items 1, 2, 7, 10, 13 and 14 change what is built next.
