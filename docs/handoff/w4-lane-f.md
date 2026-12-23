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
| **F1** Task-role S3 credentials | helix-common `dms/S3Credentials` (new), `dms/S3DocumentStore` | `helix.dms.s3.credentials` is `static` (default, byte-identical to before) or `task-role`. Task-role reads the ECS container credentials endpoint only. It uses `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI` against the literal `169.254.170.2`, or `AWS_CONTAINER_CREDENTIALS_FULL_URI` on a literal `169.254.170.2` / `127.x.x.x` / `::1`, http(s), with no userinfo; only the FULL_URI form sends the authorization token. IMDS is never read. It signs SigV4 with `x-amz-security-token` and refreshes 5 minutes before expiry. A failed refresh while the key is still valid keeps serving that key and backs off 10 s (no fetch per request). Boot refusals: `S3_CREDENTIALS_UNKNOWN`, `S3_CREDENTIALS_AMBIGUOUS` (static keys set with task-role), `S3_TASK_ROLE_UNAVAILABLE`, `S3_CREDENTIALS_ENDPOINT_REFUSED`. `helix.dms.s3.key-prefix` (default empty) is one lower-case segment ending in `/`, so each service's task role can be scoped to `<bucket>/<service>/*`. |
| S3 stub and suite | `scripts/s3_stub.py`, `scripts/e2e_s3_document_store.py` | The stub is a SigV4-verifying S3 plus credentials endpoint on an OS-assigned port. The suite covers both modes: byte-identical sha256 after every round trip, a rotated key id, the outage back-off, expiry refusal, a refused write leaving no row, and the prefix. |
| Air-gap check | `scripts/airgap_check.py` `DMS_S3_CREDENTIALS`; `scripts/e2e_airgap_check.py` | Mirrors the Java rule: the scheme, userinfo, host literal and AMBIGUOUS case all FAIL. There are three new plants. |
| **F3** Client address behind the ALB | gateway `ClientAddress` (new); `GatewayTokenController`, `RateLimitFilter` delegate to it | `helix.gateway.trusted-proxies`: a list of CIDRs, empty by default. With it empty the X-Forwarded-For header is ignored, byte-identical to before. With it set, the gateway uses the LAST XFF entry, and only when the socket peer is inside a listed CIDR (one hop). An unparseable entry refuses to boot (`GATEWAY_TRUSTED_PROXIES_INVALID`). `e2e_gateway_trusted_proxy`. |
| **F2** The AWS reference | `deploy/aws/services.json` (14 entries), `deploy/aws/*.tf` (15 files, Terraform 1.9.8 / aws 5.82.2) | ECS Fargate, Service Connect, and an internal ALB (`internal = true` as a literal) with WAFv2 (body size counted, rate rule blocking). RDS PostgreSQL 16 Multi-AZ, with its master password managed by RDS. S3 SSE-KMS, one EFS per module, private subnets with VPC endpoints (ecs, ecs-agent, ecs-telemetry among them), least-privilege task roles (S3 `GetObject` / `PutObject` on `<bucket>/<service>/*` only), and CloudWatch Logs under KMS with no default retention. No secret value is in Terraform: secrets are input ARNs. `terraform validate` returned Success and `fmt -check` passed, both run locally (not in CI, section 7). |
| Offline deploy lint | `scripts/check_deploy_templates.py` (+ `--selftest`), `scripts/e2e_deploy_templates.py`, CI step in `.github/workflows/ci.yml` job `deploy-perf-static` | 38 checks, by group: catalogue C1–C8, network N1–N5, edge E1–E6, data D1–D7, secrets / supply chain / IAM S1–S8, perf P1, region R1, logs L1–L2. They run on an HCL brace-matching parse, standard library only, with no Terraform binary. S8 refuses any wildcard in an action, NotAction / NotResource / NotPrincipal, `managed_policy_arns` / `inline_policy` on a role, an Allow without a Sid or a literal Action, and S3 resources other than exactly `<bucket>/${each.key}/*`. S7 ties each module's guard `--store` to its Dockerfile VOLUME, its EFS `containerPath` and every module data-path environment variable. The selftest plants a failure for every id, plus six extra plants. |
| AWS doc | `docs/DEPLOYMENT-AWS.md` (rewritten) | Covers the shape, the catalogue, the inputs, every criterion as a table row with its check id, and the one-time database setup (C collation, one schema per service). Known gaps are listed. |
| **F4** Cluster cache-invalidation bus | helix-common `cache/ClusterCacheInvalidation` (new); the five cache controllers (rbac, ai-governance, facility-types, llm-config, notification-templates); `DatabaseInfoController` | On PostgreSQL only, with `helix.cache.invalidation.bus` = `auto` (default) or `off`; anything else refuses to boot (`CACHE_INVALIDATION_BUS_INVALID`). It does nothing on SQLite. An invalidate on one instance publishes `pg_notify` on the one shared channel `helix_cache_invalidate`, with the payload `<service>|<cache>|<instance>`. Every instance listens on a dedicated connection, keeps only the notices whose payload names its own service (and not itself), and drops the named cache. Repeats are coalesced on the trailing edge (1 s), so the last one is never lost. Every successful LISTEN (the first included) resyncs every registered cache. A `SELECT 1` probe every 15 s under a 10 s socket timeout detects a half-open connection and reconnects (back-off 1 s → 30 s). A failed publish is a WARN; the TTL stays the backstop. `GET /<svc>/api/schema/database` reports `cacheInvalidation` (mode, listening, caches, received, applied, reconnects, lastResyncAt). `e2e_cache_invalidation_bus` (NOTE-skips without PostgreSQL) first proves the stale control, so a pass cannot come from the TTL. It then covers delivery, the resync after reconnect, and a frozen listener backend (SIGSTOP) being detected and recovered. |
| **F5** Module single-writer guard | `docker/module_single_writer.py`; `docker/Dockerfile.finextract`, `.aicam`, `.autoscoring` | Before it execs the module's unchanged command, the guard takes an `fcntl.lockf` lock on `<store>/.helix-single-writer.lock`. The fd is inheritable and exec keeps the PID, so the lock lives exactly as long as the module process. A second writer waits up to `--wait-seconds` (180) and then exits 75 (`MODULE_STORE_HELD`) without starting. The original CMD is byte-identical behind `--`. `e2e_module_single_writer` also checks that byte identity against the cut. |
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
| L7 | Every LISTEN resyncs every registered cache. | A gap in listening can never leave a stale cache. |
| L8 | S3 refresh back-off is 10 s. | Bounded load on a failing endpoint, and a still-valid key keeps serving. |
| L9 | The `degradation` block ships in `config/perf/targets.json`. | The bound is configuration, not code. |
| L10 | The collateral-journey config refresh is not put on the bus (recorded in HA-DR §8). | It is outside the five caches the brief names, so it was documented rather than widened. |

## 7. What was cut (T5), as written follow-ups

1. **Helm chart for EKS.** It must set `SERVER_FORWARD_HEADERS_STRATEGY=NONE`. Spring Boot detects Kubernetes and would otherwise trust forwarded headers, bypassing `helix.gateway.trusted-proxies`. The lint needs equivalent checks for the chart.
2. **Two-instance load measurement** behind a local round-robin, with the bus on, reporting the cross-instance invalidation latency.
3. **Protected exports and the built-in CAPTCHA across instances.** Each needs a per-service store and migrations in `.320` on both lines. Until then, HA-DR §8 records both as KNOWN GAP: per-instance caps, and a challenge must be answered on the instance that issued it.
4. **`terraform validate` in CI**, using a SHA-pinned setup action and a pinned Terraform version. Today it is run locally only, and CI runs the offline lint.
5. **Module restart RTO drill**: kill the module task, measure the time until the replacement holds the lock and answers health, and record it in HA-DR §8. Module RTO / RPO stay Not stated until then.

## 8. Open questions for the owner

These are the brief's questions 1–13, each with the default the lane shipped.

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
  (`S3_CREDENTIALS_AMBIGUOUS`). `helix.dms.s3.key-prefix` scopes each service to `<bucket>/<service>/*`. `airgap_check.py`
  `DMS_S3_CREDENTIALS` mirrors the rule. `e2e_s3_document_store` uses `scripts/s3_stub.py`.
- **The gateway trusts X-Forwarded-For only from listed proxies, one hop** (F3). `helix.gateway.trusted-proxies` (CIDRs,
  empty = the header is ignored). The client address for the rate limiter, the login throttle and `X-Helix-Client-Address`
  comes only from `ClientAddress`. Never read XFF anywhere else. `e2e_gateway_trusted_proxy`.
- **`deploy/aws` is linted offline, and a `.tf` file the lint does not cover is not allowed** (F2).
  `scripts/check_deploy_templates.py` (CI, with `--selftest`) checks `services.json` against the repo and the Terraform
  against `docs/DEPLOYMENT-AWS.md`'s criteria (C/N/E/D/S/P/R/L). A new service is added to `services.json`. A new
  criterion gets a check id, a selftest plant and a doc row. IAM stays inline, Sid'd and wildcard-free.
- **A per-instance cache invalidated by an API call goes on the bus** (F4). On PostgreSQL,
  `ClusterCacheInvalidation.register(cache, clear)` and `publish(cache)` reach every instance of the same service
  (`helix.cache.invalidation.bus` auto | off). A NEW cache with an invalidate endpoint registers. A NEW in-JVM state is
  added to HA-DR §8's table with its class. `e2e_cache_invalidation_bus`.
- **A built-in module runs behind its single-writer guard** (F5). Each module image's CMD is
  `module_single_writer.py --store <volume> --wait-seconds 180 -- <command>`. A second writer exits 75
  `MODULE_STORE_HELD`. Keep the guard's store equal to the VOLUME, the EFS mount and the module's data paths (lint S7).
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

---

- **ASSUMPTIONS:**
  - The coordinator's anchors for `run_regression.py` (after `e2e_fx_persistence`, before `e2e_api_platform`) and the
    CI job `deploy-perf-static` hold at the merge.
  - EFS byte-range locks behave like the local `lockf` (owner question 10).
- **UNVERIFIED ITEMS:**
  - The Terraform has never been applied to an AWS account. Only `validate` and the offline lint have run.
  - EFS lock semantics on AWS.
  - The Multi-AZ failover time quoted in 8a is AWS's published behaviour, not measured here.
- **OPEN QUESTIONS:** section 8, items 1, 2, 7, 10 and 13 change what is built next.
