# BDB fast build, week 4, lane f: brief

Read `docs/handoff/w4-brief-common.md` first; its rules bind this lane.

**Lane f: Theme S at full depth. It delivers the AWS reference that week 3 cut: ECS Fargate Terraform generated from one service catalogue, with an offline lint that checks every `docs/DEPLOYMENT-AWS.md` criterion. It also delivers task-role S3 credentials for the document store, the client address behind the load balancer, cluster-wide cache invalidation, a single-writer guard for the built-in modules, and a degradation gate on the load suite. Nothing in this lane touches a figure, a decision or a governed value of record.**
Branch `claude/bdb-w4-f-aws-perf`. Migration block `320`–`329`. Handoff `docs/handoff/w4-lane-f.md`.

## Scope

The scope is plan Theme S at full depth (`docs/RFP-ROADMAP-PLAN.md`), plus `docs/handoff/w3-lane-e.md` §7 (S3 was cut whole: no `.tf`, no `deploy/aws/services.json`, no lint) and its §8 questions 9–10. Build on these:
- **Acceptance criteria:** `docs/DEPLOYMENT-AWS.md` N1–N5, E1–E6, D1–D5, S1–S6 and its "Known gaps"; `docs/DEPLOYMENT-HA-DR.md` §4 (`KeyedLock` / `ClusterLock`), §7 (scheduled jobs), §8 (caches, the filesystem DMS, the per-module table) and §9.
- **Stack sources the catalogue must agree with:**
  - `scripts/run-all.sh` `declare -A SERVICES=(...)`: ten JVMs, 8080–8089;
  - `docker-compose.yml`: 14 services, every `*_SERVICE_URL`, the three `internal: true` module networks, and `x-java-health` `start_period: 300s`;
  - the gateway's `application.yml` route `response-timeout` values (the longest is 900000 ms, on `decision-service-long`);
  - the module Dockerfiles' `HEALTHCHECK` paths: FinExtract `/health`, AI CAM `/health`, Auto-scoring `/api/health`.
- **Document store:** helix-common `dms/S3DocumentStore`.
  - It is a hand-rolled SigV4 signer with static `helix.dms.s3.access-key` / `secret-key` and the `HelixRestClients.named("common.s3-document-store")` client. Its methods are `put`, `get`, `objectUri` and `signedHeaders`.
  - `DocumentStoreService` writes a random UUID storage key with no per-service prefix.
  - No suite has ever run the S3 store (`e2e_dms_crm` covers the filesystem default only).
- **Caches:**
  - five per-instance invalidate endpoints:
    - `ActorRbacCacheController` (`/api/governance/rbac/cache/invalidate`);
    - `AiGovernanceCacheController` (`/api/governance/ai/cache/invalidate`);
    - `LlmConfigCacheController` (`/api/governance/llm/cache/invalidate`, which drops `LlmConfigClient` + `LlmEgressPolicy`);
    - `FacilityTypeCacheController` (`/api/facility-types/cache/invalidate`);
    - `NotificationController` (`/api/notifications/template-cache/invalidate`);
  - TTL-only caches: `Nomenclature`, `FieldPolicyService`, `FieldAccessService` and `ConfigValidator` (5 s), `StepUpGuard` (15 s), `ValidityRules` (15 s), and risk `RatingSystemModes` (3 s);
  - `PinnedPdPackResolver` caches immutable pack versions;
  - `helix-common db/DatabaseInfoController.database()` is `GET /api/schema/database`.
- **Gateway client address:**
  - `GatewayTokenController.address(ServerHttpRequest)` (used by `AuthGlobalFilter` and `GatewayLogoutController`) and `RateLimitFilter.addressPrincipal(ServerHttpRequest)` both take the socket peer;
  - config `security/ClientOrigin` prefers the gateway's `X-Helix-Client-Address`, else the last `X-Forwarded-For` entry;
  - `docs/API-PLATFORM.md` says "No forwarded header is trusted".
- **Modules:** `docker/Dockerfile.finextract`, `Dockerfile.aicam` and `Dockerfile.autoscoring`, each with a `/bin/sh -c "... exec python ..."` CMD and its SQLite store under `/data`.
- **Load suite:** `scripts/perf_load_suite.py` (`percentile`, `validate_targets`, `evaluate`, `degradation`, `selftest`, `PerfStack`, `write_report`), `config/perf/targets.json` (`helix.perf.targets/1`), and the week-3 report in `docs/handoff/w3-lane-e-perf/`.
- **Harnesses and guards:**
  - `_pg_harness.PgCluster` (`start(extra_conf)`, `psql`, `rows`) and `_ai_safety_harness` (`Stack(services, env, label, per_service_env)`, `free_port`, `second_loopback`, `call`);
  - `scripts/airgap_check.py` (`run(env, internal)`, `check_connectors`; `HELIX_DMS_S3_ENDPOINT` is under CONNECTORS) and `scripts/e2e_airgap_check.py`;
  - `scripts/check_pinned_supply_chain.py`;
  - `.github/workflows/ci.yml` job `deploy-perf-static`;
  - helix-common `util/EncryptedStringConverter` (`HELIX_FIELD_KEY`; it refuses the dev key under a `prod` profile unless `HELIX_ALLOW_DEV_KEY=true`).

## Priority and cut lines

Build the tiers in this order.
- Each tier ends regression-green and committed before the next one starts. The handoff names the last tier reached.
- A cut item lands only as a written follow-up in the handoff. Never as a stub class, an empty script, or a `.tf` file the lint does not cover.

| Tier | Items | Notes |
|---|---|---|
| **T1 (must)** | F1 task-role S3 credentials and the per-service key prefix, the S3 stub, `e2e_s3_document_store`, the airgap check | Small and testable. It comes first because T2's IAM and secrets layout depends on it. Budget at most 15 % of the session. |
| **T2 (must)** | F2 `deploy/aws/services.json` + Terraform + `scripts/check_deploy_templates.py` (+ `--selftest`) + the CI step + `e2e_deploy_templates`; F3 the client address behind the ALB + `e2e_gateway_trusted_proxy`; `docs/DEPLOYMENT-AWS.md` rewritten | The `.tf` files and the lint land together. A partial cut keeps the catalogue with its catalogue checks (C1–C8), and the Terraform becomes the written follow-up. |
| **T3 (should)** | F4 cluster-wide cache invalidation + `e2e_cache_invalidation_bus`; F5 the module single-writer guard + `e2e_module_single_writer`; F6 the HA-DR §7 / §8 inventory | F5's Dockerfile check in the lint (S7) lands with F5, with its doc row. |
| **T4 (should)** | F7 the load suite's degradation gate, per-endpoint figures, the durable-commit cluster; one measured run committed | It is not in `run_regression.py`. |
| **T5 (cut first)** | F8 a Helm chart for EKS; a two-instance load measurement; protected exports and the built-in CAPTCHA across instances; `terraform validate` in CI; a module restart RTO drill | Each is a written follow-up unless time remains after T4. |

## Shared files: lane f's anchors (proposed; the coordinator may move them)

- **Rules for every hunk.** Never move, reflow or re-punctuate a neighbour's lines. Each hunk sits at least one unchanged line away from another lane's.
- **`.github/workflows/ci.yml`** (lane f is the only lane that edits workflows). Add ONE step in job `deploy-perf-static`, directly after its last line `        run: python3 scripts/perf_load_suite.py --selftest`:
  - `- name: Deploy templates lint (catalogue, every DEPLOYMENT-AWS criterion; self-test first)`;
  - `run: python3 scripts/check_deploy_templates.py --selftest && python3 scripts/check_deploy_templates.py`;
  - stdlib only, no setup step, no new action. `check_pinned_supply_chain.py` must still pass.
- **`scripts/run_regression.py`.** Insert directly after the entry that begins `    ("e2e_fx_persistence",  "limit-service's governed FX table is persisted (G1 known gap,`, and before `e2e_api_platform`. In order: `e2e_s3_document_store`, `e2e_gateway_trusted_proxy`, `e2e_deploy_templates`, `e2e_cache_invalidation_bus`, `e2e_module_single_writer`. `e2e_lifecycle_rekyc` stays LAST.
- **`scripts/airgap_check.py`:**
  - the new `check_dms_credentials(env, internal, rep)` directly before `def check_modules(env, internal, rep):`;
  - its call in `run()` directly after `    check_connectors(env, internal, rep)`;
  - one docstring line directly after the `CONNECTORS` paragraph.
- **Gateway `application.yml`: NOT edited.** The new property is read with an `@Value` default (env `HELIX_GATEWAY_TRUSTED_PROXIES`).
- **Not touched:** `AuthGlobalFilter`, every frontend file, `MasterController`, `MasterSeeder`, `ConfigService`, `ProtectedAction`, `DecisionService`, `FacilityAmendmentService`, `PromptNormaliser.PREFIXES`, helix-auth `ApiClientScopes` (no new door), and `e2e_postgres_profile.py` (lane e has a section there; lane f proves its PostgreSQL behaviour in its own suite).
- **Non-hot files, with anchors:**
  - `scripts/e2e_airgap_check.py`: planted tuples directly after `        ({"HELIX_BUREAU_BASE_URL": "https://bureau.example.com"}, set(), "CONNECTORS"),`.
  - helix-common `db/DatabaseInfoController.database()`: one additive block directly after `        out.put("keyedLockNamespaces", List.copyOf(KeyedLock.namespaces()));`.
  - The five cache controllers: one bus call inside each existing invalidate method (anchors: `@PostMapping("/api/governance/rbac/cache/invalidate")`, `@PostMapping("/api/governance/ai/cache/invalidate")`, `@PostMapping("/api/facility-types/cache/invalidate")`, `LlmConfigCacheController`'s `@PostMapping("/cache/invalidate")`, `NotificationController`'s `@PostMapping("/template-cache/invalidate")`). Each response body stays byte-identical.
  - The gateway's `GatewayTokenController.address(...)` and `RateLimitFilter.addressPrincipal(...)` bodies delegate to the new `ClientAddress`.
  - The three module Dockerfiles: their `CMD` lines, plus ONE `COPY docker/module_single_writer.py /opt/helix/module_single_writer.py` line each, directly before the CMD (F5). Today each image copies only `modules/<name>/`, so without that line the guard is not in the image and the container cannot start. The build context is the repository root and `.dockerignore` keeps `docker/` in.
  - `docs/DEPLOYMENT-HA-DR.md`:
    - §7: a row directly after `| seeders and backfills | config, counterparty | at startup |`;
    - §8: the bullet beginning `* **Caches are per instance**` is replaced by the F6 table;
    - §8: text after `  More than one instance of a module needs its own store moved to a shared database first; that is not built.`;
    - lane f adds no §4 row (lanes a, b, c, d and e add theirs at their own anchors); the §7 bus-listener row goes in the same hunk as the row above (after `| seeders and backfills | config, counterparty | at startup |`), never after the `| EOD batch |` or `| escalation sweeps, CRILC, exports |` rows; lanes b and d add §7 rows after the origination outbox row and the report schedule sweep row;
    - §9 (owner decisions) is not edited: lane f's answers to its items 1, 4 and 5 go in the handoff, and the integrator folds them in.
  - `docs/DEPLOYMENT-AIR-GAPPED.md`: a posture row directly after `| Document store | filesystem | filesystem, or an internal S3-compatible endpoint | \`CONNECTORS\` |`.
  - `docs/API-PLATFORM.md`: the bullet `- **No forwarded header is trusted.** …` is restated.
  - `README.md`: the `helix.dms.s3.*` row.
  - `docs/DEPLOYMENT-AWS.md`: lane f owns it.
- **Generated files.** F1 adds one HTTP client, so regenerate `docs/HTTP-CLIENT-INVENTORY.md` with `gen_http_client_inventory.py` and commit it on this branch (CI runs `--check`); the integrator re-runs the generator after the merge, never hand-merging it. No prompt and no dependency changes, so `sbom/` is untouched.

**Coordinator's cross-lane resolution (binding; see also "Coordination" in the common brief).** Every anchor above was
checked verbatim at the cut and is distinct from every other lane's.
- **Neighbours.** `run_regression.py`: lane c inserts after `e2e_arabic_rtl`, three entries below `e2e_api_platform`;
  nobody else is near `e2e_fx_persistence`. `airgap_check.py`: lane b edits the `EGRESS_*` docstring line, the two
  egress tuple lines and the `check_live` loop; lane e adds `check_broker_egress` directly before
  `def check_connectors(env, internal, rep):`, one line after `    lists = check_egress(env, internal, rep)` in `run()`
  (two unchanged lines above your call after `    check_connectors(env, internal, rep)`), a `check_live` loop and a
  docstring line after the `LIVE_*` paragraph. Your docstring line after the `CONNECTORS` paragraph (it ends
  `mail, S3, identity provider) is empty or internal; notifications stay in the outbox / an internal relay`) and your
  function before `def check_modules(env, internal, rep):` touch none of those. `e2e_airgap_check.py`: lane b plants
  after `EGRESS_DATA` and edits the step-1 set's first line, lane e plants after the `"OCR"` plant and adds a check
  after the set, lane c edits §4 only; your plants after the `CONNECTORS` bureau plant stand. If you add a check id,
  do not add it to the step-1 set's first line (lane b's): add your own `check(...)` after the 2b FONTS block.
  `DEPLOYMENT-AIR-GAPPED.md` §1: lanes b and e add rows on either side of the D3 row; your row after `Document store`
  stands (the `Source-system connectors` row is unchanged between them).
- **Single owner.** Lane f alone edits `.github/workflows/*`, `docs/DEPLOYMENT-AWS.md`, `deploy/aws/**`, `README.md`,
  `docs/API-PLATFORM.md`, `DatabaseInfoController`, `S3DocumentStore`, the five cache controllers, the gateway
  `GatewayTokenController` / `RateLimitFilter`, the module Dockerfiles, `perf_load_suite.py` and
  `config/perf/targets.json`. Do NOT edit `FacilityTypeResolver.java` (lane e's this week): the bus listener calls its
  existing `invalidate()`. Do NOT edit `_pg_harness.py` or `_ai_safety_harness.py`: wrap them in your own fixture.
- **Suites.** Assert the airgap check ids as a superset (`>=`): lanes b and e add `EGRESS_CBS` / `EGRESS_BROKER` and
  their `LIVE_*` checks.

## F1. Task-role S3 credentials (T1)

- **The property.** New `helix.dms.s3.credentials` = `static` (the default: byte-identical, today's keys) | `task-role`. Anything else refuses to boot with `S3_CREDENTIALS_UNKNOWN`.
- **The provider.** New helix-common `dms/S3Credentials` (a small interface and two implementations). `S3DocumentStore` asks it for `{accessKeyId, secretAccessKey, sessionToken?}` per request.
- **`task-role` reads the ECS container credentials endpoint:**
  - `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI` against the fixed host `169.254.170.2`; or
  - `AWS_CONTAINER_CREDENTIALS_FULL_URI`, accepted only when its host is loopback or `169.254.170.2`. Its `Authorization` comes from `AWS_CONTAINER_AUTHORIZATION_TOKEN` or `_TOKEN_FILE`. Any other host refuses to boot with `S3_CREDENTIALS_ENDPOINT_REFUSED`.
  - It never reads the EC2 instance metadata address `169.254.169.254`.
- **The HTTP client.** One new client, `HelixRestClients.named("common.s3-task-role-credentials")`, with `noProxy()`, `noRedirects()`, connect 1 s and read 2 s.
- **Boot refusals:**
  - `S3_CREDENTIALS_AMBIGUOUS`: `task-role` while a static key is set. Two sources are never mixed.
  - `S3_TASK_ROLE_UNAVAILABLE`: `task-role` while neither URI is set.
- **Refresh:**
  - credentials are cached until five minutes before `Expiration`;
  - one refresh at a time, under an in-JVM lock. This is a per-JVM credential cache, not a shared check-then-act, so `ClusterLock` does not apply (state this in the javadoc);
  - a failed refresh keeps using credentials that are still valid (WARN);
  - expired credentials with the endpoint down: `put` / `get` answer 502 "The document store could not be reached: the task role's credentials could not be read (…)" through `UpstreamErrors.reason`. Today `put` catches every `Exception`, an `ApiException` included, and re-wraps it as "S3 put failed for <key>: …". So resolve the credentials BEFORE the `try`, or let an `ApiException` through as `get` already does, or the message is mangled;
  - it never falls back to static keys;
  - the token, the secret and the signature are never logged.
- **Signing.** A session token adds a signed `x-amz-security-token` header. Without a token, the canonical request is byte-identical to today's.
- **Key prefix.** New `helix.dms.s3.key-prefix` (default empty: byte-identical). It must match `^([a-z0-9][a-z0-9-]*/)?$`, else boot is refused with `S3_KEY_PREFIX_INVALID`.
  - `objectUri` puts it before the storage key, and the returned `location` names it.
  - The AWS reference sets `<service>/` so each task role is scoped to its own prefix.
  - Changing the prefix under existing documents orphans them. The docs say so; the stored key is unchanged.
- **Air gap.**
  - `airgap_check.py` gains `DMS_S3_CREDENTIALS`:
    - PASS when the store is not `s3`;
    - for `static`, PASS with a NOTE that the keys belong in secrets;
    - for `task-role`, PASS only when the FULL_URI host (if set) is loopback or `169.254.170.2`;
    - FAIL on any other host or mode.
  - `e2e_airgap_check.py` plants a bad mode and a FULL_URI on `10.0.0.5`.
  - The posture table gains the row (anchor above).
  - Owner question 6 asks whether this should be an egress channel.
- **`scripts/s3_stub.py`** (stdlib, OS-assigned port):
  - S3 PUT / GET by path or virtual host;
  - it recomputes the SigV4 signature independently with the secret it issued and refuses a mismatch with 403;
  - a container-credentials route with a settable expiry, a rotation and an outage;
  - it records every request.
- **`e2e_s3_document_store.py`** (a private stack: config + one data service, `HELIX_DMS_STORE=s3`). It asserts:
  - static mode: upload, then download is byte-identical (sha256); the stub verified the signature; there is no `x-amz-security-token`; the row's backend is `S3`;
  - a wrong static secret gives 502, with no row and nothing stored;
  - task role (FULL_URI on the stub's loopback with a token):
    - the token is in `SignedHeaders`, and two uploads make one credentials fetch;
    - a rotation inside the margin makes a second fetch with the new key id;
    - a refresh outage with valid credentials still uploads;
    - an outage after expiry gives 502 naming the task role, with no row, and the stub's S3 route saw NO request after the expiry (static keys cannot be set beside `task-role`, so "no request under the static key id" would pass vacuously);
  - each boot refusal above (the code in the log, the process not up);
  - the prefix puts objects under `<prefix>/` and `location` names it;
  - control: with `HELIX_DMS_STORE` unset the backend is `FILESYSTEM`;
  - a stub self-check that a request signed with the wrong key is 403 (so the signature check cannot pass vacuously).

## F2. The AWS reference and its lint (T2)

**The catalogue `deploy/aws/services.json`** (contract `helix.deploy.services/1`). One entry per compose service (14):
- **Fields:** `kind` (JAVA / GATEWAY / UI / MODULE), `port`, `health`, `desiredCount`, `cpu`, `memory`, `poolSize` (JAVA), `calls` (the `*_SERVICE_URL` targets), `callers` (MODULE), `environment` (with a closed placeholder set: `{region}`, `{dms_bucket}`, `{db_endpoint}`, `{ui_hostname}`, `{api_hostname}`, `{alb_subnet_cidrs}`, `{private_subnet_cidrs}`) and `secrets` (names only).
- **URLs.** `*_SERVICE_URL`s are the compose values verbatim (`http://<name>:<port>`), served by ECS Service Connect client aliases of the same names.
- **Environment the catalogue states:**
  - every JAVA service: `HELIX_DB=postgres`, `HELIX_DB_URL` with `sslmode=require`, `HELIX_DMS_STORE=s3`, `HELIX_DMS_S3_ENDPOINT=https://s3.{region}.amazonaws.com`, `HELIX_DMS_S3_BUCKET={dms_bucket}`, `HELIX_DMS_S3_CREDENTIALS=task-role`, `HELIX_DMS_S3_KEY_PREFIX=<name>/`, `HELIX_DMS_S3_REGION={region}`, `HELIX_DMS_S3_PATH_STYLE=false`, and `SERVER_FORWARD_HEADERS_STRATEGY=NONE` (so platform detection never trusts forwarded headers). `S3DocumentStore` needs the endpoint AND the bucket (either blank: it boots with a WARN and every upload fails), and S4's `CONNECTORS` check reads the endpoint's host, so both are stated;
  - secrets: `HELIX_DB_PASSWORD` and `HELIX_FIELD_KEY` everywhere; `HELIX_AUTH_SECRET` on config and the gateway; `HELIX_TOKENISATION_KEY` where the lane finds it read;
  - gateway: `HELIX_AUTH_MODE=ENFORCED`, `HELIX_ALLOWED_ORIGINS=https://{ui_hostname}`, `HELIX_GATEWAY_TRUSTED_PROXIES={alb_subnet_cidrs}`;
  - AI CAM: `CAM_CPS_TRUSTED_CLIENTS` = loopback + `{private_subnet_cidrs}`. On AWS the security group, not the subnet, is AI CAM's trust boundary (N4); the docs say so.

**Terraform, `deploy/aws/*.tf`** (one root module, no sub-modules, no backend block; the docs name the bank's state backend):
- **Inputs and pins:**
  - `terraform { required_version = "= x.y.z" }` and every provider pinned exactly. The lane picks versions it can name; the lock file is owner question 13;
  - `variable "region"` has no default, and no provider block names a region literal;
  - `image_digests` is a map with no default, its validation requiring `@sha256:<64 hex>`, keyed exactly by the catalogue;
  - `jsondecode(file("${path.module}/services.json"))` feeds every `for_each`.
- **Network.** A VPC with task subnets and dedicated ALB subnets in `var.availability_zones` (validation: length ≥ 2). `map_public_ip_on_launch = false`. No `aws_internet_gateway`, `aws_nat_gateway` or `aws_eip`. Endpoints: the S3 gateway endpoint plus interface endpoints for ecr.api, ecr.dkr, logs, secretsmanager and kms. Risk to check (no AWS access here): whether Service Connect's proxy needs a further interface endpoint in subnets with no NAT. The handoff cites AWS's documentation for the answer, and any endpoint it names joins N3 and the lint.
- **Security groups.**
  - One per catalogue entry, each ingress exactly from its callers' groups on its port (the modules per N4). The ALB group takes 443 from `var.client_cidrs` (required; validation refuses `0.0.0.0/0` and `::/0`).
  - Egress only to callee groups, the endpoint group, the S3 prefix list, RDS 5432 and EFS 2049.
  - No `0.0.0.0/0` or `::/0` anywhere.
- **KMS and logs.** One CMK with `enable_key_rotation = true`; KMS-encrypted log groups with `retention_in_days` from a validated variable (owner question 4).
- **ECR.** `image_tag_mutability = "IMMUTABLE"`, scan on push, KMS.
- **RDS.**
  - `aws_db_instance`: engine postgres, `engine_version` validated `^16\.`, `multi_az = true`, `storage_encrypted = true` with the CMK, `deletion_protection = true`, `backup_retention_period = 35`, `publicly_accessible = false`, `skip_final_snapshot = false`, `manage_master_user_password = true`, and no `password =` anywhere;
  - a `postgres16` parameter group with `rds.force_ssl = 1`, `max_locks_per_transaction` ≥ 256 (HA-DR §8, EOD) and an explicit `max_connections`;
  - the C-collation `helix` database and the application role are a documented step (D3).
- **S3 DMS bucket.**
  - Versioning Enabled; SSE `aws:kms` with the CMK and `bucket_key_enabled`; all four public-access blocks; `force_destroy = false`; no lifecycle configuration at all.
  - A bucket policy that denies `aws:SecureTransport = false` and any request whose `aws:SourceVpce` is not the endpoint.
- **EFS** (modules only). Encrypted; `aws_efs_backup_policy` ENABLED; one access point per module; mount targets in every AZ; NFS only from that module's group.
- **ALB:**
  - `internal = true` as a LITERAL (no variable; E1), `drop_invalid_header_fields = true`, `idle_timeout` ≥ the gateway's longest route timeout, and `xff_header_processing_mode = "append"`;
  - only HTTPS listeners, with `ssl_policy` from a TLS 1.2+ allowlist and `var.certificate_arn`, and no HTTP listener;
  - host rules: `ui_hostname` goes to the frontend, `api_hostname` to the gateway.
- **WAF v2** (REGIONAL), associated with the ALB:
  - `AWSManagedRulesCommonRuleSet` with `SizeRestrictions_BODY` overridden to count (E5), plus `KnownBadInputs`;
  - a rate-based rule that blocks at a high variable threshold (owner question 3);
  - logging to `aws-waf-logs-*` with `authorization` and `cookie` redacted, so a bearer never lands in a WAF log.
- **IAM:**
  - one task role per service: `s3:GetObject` / `s3:PutObject` on `<bucket>/<name>/*` only, and `kms:GenerateDataKey` / `kms:Decrypt` on the CMK with `kms:ViaService = s3.<region>.amazonaws.com`;
  - one execution role: ECR pull, logs, and `secretsmanager:GetSecretValue` on the input ARNs only;
  - no `"*"` action. A `"*"` resource is allowed only where the API requires it (`ecr:GetAuthorizationToken`), and the lint names that exception.
- **Secrets** are input ARNs (`var.secret_arns`, no default). Terraform never holds a secret value.
- **ECS:**
  - Java / gateway / UI: `desired_count` from the catalogue with a `precondition` of ≥ 2, the deployment circuit breaker with rollback, and `health_check_grace_period_seconds` ≥ the compose `start_period`. Risk to check: ECS has historically accepted the grace period only on a service with a load balancer, and most Java services sit behind Service Connect only. Each task definition's container `healthCheck.startPeriod` is therefore ALSO set (ECS caps it at 300 s, which equals the compose `start_period`), and the lint checks both;
  - modules: a separate resource with LITERAL `desired_count = 1`, `deployment_maximum_percent = 100`, `deployment_minimum_healthy_percent = 0` and the EFS volume (D5);
  - `enable_execute_command = false`; capabilities drop ALL; no `privileged`;
  - each image is `var.image_digests[each.key]`;
  - `secrets` use `valueFrom`; awslogs; no port beyond the catalogue port (S5).

**`scripts/check_deploy_templates.py`** (stdlib, offline, no terraform binary):
- **The readers.**
  - A brace-matching HCL reader: strings with `${}`, heredocs, `#` / `//` / `/* */`, `jsonencode({...})`.
  - A narrow YAML reader for the compose keys it needs. Anchors are tolerated; an unreadable construct in a read key fails closed.
  - It imports `airgap_check.run`.
- **Check ids:** C1–C8 (catalogue), each criterion id of `DEPLOYMENT-AWS.md`, P1 (pins), R1 (residency) and L1 (coverage):
  - C1: run-all.sh names and ports;
  - C2: compose service set;
  - C3: each entry's `calls` equals its compose `*_SERVICE_URL`s, with identical URLs;
  - C4: module `callers` equal the module network members;
  - C5: the gateway's calls equal the URLs in its routes;
  - C6: health paths (Java `/actuator/health`; modules from their Dockerfile `HEALTHCHECK`);
  - C7: no secret-shaped name (`PASSWORD|SECRET|TOKEN|KEY|CREDENTIAL`) under `environment`, with a named allowlist (for example `HELIX_DMS_S3_KEY_PREFIX`), and `HELIX_FIELD_KEY` in `secrets` for every JAVA entry;
  - C8: no test-only switch. The list is DERIVED from every `export HELIX_*` in `run-all.sh` except `HELIX_DATA_DIR`, `HELIX_LLM_CONFIG` and `HELIX_DB*`, plus the fixed S5 list and `HELIX_ALLOW_DEV_KEY`, so a future test switch is refused without a lint edit;
  - S4: the rendered environment of every entry passes `airgap_check.run` with the S3, RDS and Service Connect hosts declared internal;
  - E4: the 900 s is read from the gateway yml, never hard-coded;
  - D6, the connections check: Σ desiredCount × (poolSize + 1) ≤ the parameter group's `max_connections`. Every check id needs a row in the rewritten doc, this one included;
  - R1: no `aws_s3_bucket_replication_configuration`, `aws_db_instance_automated_backups_replication`, `aws_efs_replication_configuration`, `aws_ecr_replication_configuration`, `aws_rds_global_cluster`, backup `copy_action` or `replicate_source_db`;
  - L1: every resource type in the tree is one the lint knows, else FAIL "add its checks or remove it";
  - every criterion id in `DEPLOYMENT-AWS.md`'s tables has a check, and every check id is in the doc.
- **Literal rule.** A criterion attribute must be a LITERAL in the template. `multi_az = var.x` fails: an invariant can never be weakened through a variable.
- **Exit codes.** 0 clean, 1 with one `file:line: <id> <reason>` per finding.
- **`--selftest`.** It copies `deploy/aws/`, the catalogue and the sources into a temporary directory and plants one failure per check id. Each plant must fail exactly that id, and the shipped tree must pass.
- **`e2e_deploy_templates.py`** (stack-free, registered) runs both modes and parses their counts, as `e2e_airgap_check` does.

## F3. The client address behind the ALB (T2)

- **The problem.** Behind the ALB, the gateway reports the ALB node as every caller's address. One throttle bucket then covers all sign-ins, and the sign-in audit records the ALB (`API-PLATFORM.md` already names this).
- **The rule.** New gateway `ClientAddress`, `helix.gateway.trusted-proxies` (CIDRs, default empty = byte-identical):
  - when the socket peer is inside a listed CIDR, the client address is the LAST `X-Forwarded-For` entry (the one the ALB appended), and only when it is an IPv4 / IPv6 literal (never a DNS lookup). Otherwise it is the socket peer;
  - exactly one trusted hop;
  - `0.0.0.0/0`, `::/0` or a malformed CIDR refuses to boot with `GATEWAY_TRUSTED_PROXIES_INVALID`.
- **Where it applies.** `GatewayTokenController.address` and `RateLimitFilter.addressPrincipal` delegate to it. The gateway still strips a caller's `X-Helix-Client-*`.
  - Both are `static` today, and `AuthGlobalFilter` (not touched) calls `GatewayTokenController.address(original)` statically to set `X-Helix-Client-Address`.
  - So keep both signatures. `ClientAddress` holds the parsed CIDRs in a static field, set once by a `@Component` at boot; with that field unset, the answer is the socket peer.
  - That single change also moves the header config-service records, the logout record and the rate bucket.
- **`e2e_gateway_trusted_proxy.py`** (a private gateway + config, OS-assigned ports, PERMISSIVE and ENFORCED with `HELIX_AUTH_ALLOW_DEV_SECRET=true`):
  - default: an XFF is ignored, and the `login-events` `sourceAddress` is the peer;
  - trusted `127.0.0.1/32`: the last XFF entry is recorded, and a caller's left-hand entries are ignored;
  - an untrusted peer: the XFF is ignored. Do NOT build this from `second_loopback()`: connecting TO 127.0.0.2 still arrives from 127.0.0.1 (checked here), which is the trusted peer, so the case would pass vacuously. Boot with `HELIX_GATEWAY_TRUSTED_PROXIES=127.0.0.2/32` and connect normally (peer 127.0.0.1, not trusted). Alternatively, bind the client's SOURCE address to 127.0.0.2 (`http.client.HTTPConnection(..., source_address=("127.0.0.2", 0))`) against a trusted `127.0.0.1/32`;
  - use documentation addresses (`203.0.113.0/24`) as XFF values. Once the recorded address is not loopback, config's loopback exemption in `LoginSecurityService` stops applying, so failed sign-ins count against the suite's own private config;
  - a hostname entry falls back to the peer;
  - the boot refusals;
  - the address-keyed rate bucket follows the trusted address;
  - under ENFORCED, the gateway's own `/actuator/health` answers 200 without a bearer (the ALB target health path).

## F4. Cluster-wide cache invalidation (T3)

- **The bus.** New helix-common `cache/ClusterCacheInvalidation`. `helix.cache.invalidation.bus` = `auto` (default) | `off`.
- **On SQLite** (and when `off`), the bus is a no-op and no key is added anywhere.
- **On PostgreSQL:**
  - `publish(cache)` runs `pg_notify('helix_cache_invalidate', '<service>|<cache>|<instance>')`;
  - one daemon listener per JVM holds a DEDICATED non-pooled connection (`DriverManager`, `application_name` `helix-cache-bus:<service>`). It `LISTEN`s and reads `org.postgresql.PGConnection.getNotifications` reflectively through `unwrap`, so the helix-common pom does not change;
  - it applies only its own service's notices and ignores its own instance's;
  - it coalesces repeats within 1 s;
  - on any connection loss it reconnects with backoff and then invalidates EVERY registered cache (notices missed while it was down);
  - reconnect failures log at WARN, never at ERROR (so `e2e_postgres_profile` 7b stays green);
  - it never blocks boot.
- **Wiring.** Each of the five invalidate methods does its local invalidate (unchanged), then `publish`, and registers its handler at construction. The response bodies are unchanged. Scope is the same service only (owner question 5).
- **A received notice never publishes.** The registered handler is the LOCAL invalidate only (for example `directory.invalidate()`), never the controller method. Otherwise B re-publishes what A sent, A re-publishes B's notice, and the two instances ping-pong until the 1 s coalescing is the only brake. The suite asserts that one invalidate on A gives exactly one notice (`received` on B moves by one, A's by zero).
- **Visibility.** `GET /api/schema/database` gains `cacheInvalidation {mode, listening, caches, received, applied (per cache), reconnects, lastResyncAt}`, on PostgreSQL only.
- **`e2e_cache_invalidation_bus.py`.** A private `PgCluster`; config + decision A + decision B with `HELIX_RBAC_CACHE_TTL_SECONDS=600`. It skips with a NOTE (exit 0) without PostgreSQL binaries. It asserts:
  - both instances report LISTEN_NOTIFY and listening;
  - an ACTOR_ROLE change approved through maker-checker;
  - control: B still answers the stale roles through `GET /api/governance/rbac/principal`;
  - A's invalidate makes B fresh within 5 s;
  - each of the other four endpoints raises B's `applied[cache]`;
  - a config-service invalidate does not reach decision B. Config serves only the LLM and notification invalidates: the RBAC, AI-governance and facility-type controllers are `@ConditionalOnProperty("helix.config-service.base-url")`, so they are absent there. Use one of the two it serves;
  - `pg_terminate_backend` of B's listener, then a role change and A's invalidate while B is down: B reconnects, `lastResyncAt` moves and B is fresh;
  - no ERROR line in either log;
  - a SQLite decision-service has no `cacheInvalidation` key and an unchanged invalidate body.

## F5. The module single-writer guard (T3)

- **The launcher.** New `docker/module_single_writer.py` (stdlib), the first word of each module Dockerfile's CMD:
  - `python /opt/helix/module_single_writer.py --store /data --wait-seconds 180 -- <the existing command>`, in the exec form given under "The image" below;
  - it takes `fcntl.lockf` on `/data/.helix-single-writer.lock` and keeps the descriptor inheritable across `exec`, so the module runs as the same PID and receives SIGTERM directly;
  - a held lock is polled until the wait ends, then exit 75 with `MODULE_STORE_HELD: another instance holds /data; one instance per module store (docs/DEPLOYMENT-HA-DR.md §8)`.
- **The wait** covers an NFS lease of a crashed task on EFS.
- **Unchanged:** `cps-run.sh` and `run-all.sh`.
- **The image.** The guard is copied in by the one `COPY` line per Dockerfile (anchors above). The CMD becomes the exec form `["python", "/opt/helix/module_single_writer.py", "--store", "/data", "--wait-seconds", "180", "--", "/bin/sh", "-c", "<today's script, byte-identical>"]`. The script's own `exec python ...` keeps the PID, and the lock survives both execs only while the descriptor is NOT close-on-exec. Python opens it non-inheritable by default, and a POSIX lock is dropped when its descriptor closes, so `os.set_inheritable(fd, True)` is required.
- **Health during the wait** (a risk to check). A waiting guard is not healthy. ECS caps a container health check's `startPeriod` at 300 s, and the 180 s wait plus AI CAM's boot (its Dockerfile `--start-period=180s`) exceeds that. The module services take `health_check_grace_period_seconds` ≥ wait + boot, or the wait is shortened, and the handoff says which.
- **Lint check S7** (lands with F5, with its row in the doc): each module CMD starts with the guard on its store, and each module Dockerfile copies it.
- **`e2e_module_single_writer.py`** (stack-free). It asserts:
  - a second guard exits 75 within its wait, and its child never ran (marker absent);
  - after the first is stopped, a new one acquires within 1 s;
  - guard PID == child PID;
  - the Dockerfile check.
- **What is not proven.** EFS lock semantics are not proven here (owner question 10).

## F6. The HA inventory (T3)

`DEPLOYMENT-HA-DR.md` §8 gets one table. Each row: the state, its class, TTL property, invalidate path and a verdict (SAFE / BUS / TTL-BOUNDED / SINGLE-INSTANCE-GUARDED / KNOWN GAP). The lane completes the list by grepping `ConcurrentHashMap` and `cache-ttl` in components. Known rows:
- the five bus caches, and the TTL-only caches above;
- `PinnedPdPackResolver` (SAFE: immutable);
- the gateway `RevocationCache` (SAFE: polled, 503 when stale under ENFORCED);
- the gateway rate limiter (per instance: the effective limit is × instances);
- the channel decision gate (already in §8);
- `ProtectedExportService` (KNOWN GAP: the prepared copy is in one JVM, so its GET can land on another instance and 404);
- `BuiltinCaptchaVerifier` (KNOWN GAP: a per-process key, shipped `none`);
- the modules (SINGLE-INSTANCE-GUARDED).

§7 gains the bus listener row. `DEPLOYMENT-AWS.md` lists the two known gaps under T5.

## F7. The load suite's gates (T4)

- **`targets.json`** gains an optional `degradation {percentile: 95, maxPeakOverNominal: 2.0, floorMs: 50}`. The contract stays `/1`: the block is additive and validated when present.
- **New gate `DEGRADATION`** per class: peak_p / max(nominal_p, floorMs) ≤ bound. A class with no sample at either level fails. A targets file without the block keeps today's gates list byte-identical (degradation reported only).
- **Report additions** (reported, not gated):
  - per-endpoint p50 / p90 / p95;
  - status 0 (connection error or timeout) is listed apart.
- **The measured cluster** starts with `extra_conf` `fsync = on`, `synchronous_commit = on`, `full_page_writes = on` (later lines win), and the report says so.
- **Selftest** adds: the block validation (bad bound, percentile not gated, floor < 0), the gate pass / fail at the bound, an empty level failing, and the absent-block byte-identity.
- **One measured run** goes in `docs/handoff/w4-lane-f-perf/`. Failures are reported, never tuned away; exit 2 is reported as NOT RUN.
- **No k6 / Gatling**, and no new tool in CI.

## F8 and the rest of T5 (written follow-ups unless time remains)

- **Helm for EKS.** It must set `SERVER_FORWARD_HEADERS_STRATEGY=NONE`, because Spring Boot detects Kubernetes and would otherwise trust forwarded headers.
- **Two-instance load** behind a local round-robin.
- **Protected export / CAPTCHA across instances.** This needs a per-service store and migrations in `.320` on both lines.
- **`terraform validate` in CI** with a SHA-pinned setup action.
- **A module restart RTO drill.**

## Migrations

None are expected: F1–F7 add no column. If one becomes necessary, it takes `.320`–`.329` on that service's line, above its floor, with its PostgreSQL twin (for example decision `V99.8.320`, config `V2.320`). `check_migration_parity.py` must pass.

## Suites

| Suite | Tier | Where | Asserts (beyond the design sections) |
|---|---|---|---|
| `e2e_s3_document_store` | T1 | registered | the stored bytes are byte-identical (sha256) after every round trip, and a refused write leaves no row |
| `e2e_gateway_trusted_proxy` | T2 | registered | the default is byte-identical (the XFF is ignored) |
| `e2e_deploy_templates` | T2 | registered + CI | the lint is clean, and the selftest catches every planted id |
| `e2e_cache_invalidation_bus` | T3 | registered (NOTE-skip without PG) | the stale control first, so a pass cannot come from the TTL |
| `e2e_module_single_writer` | T3 | registered | the second writer never starts |
| `perf_load_suite.py` | T4 | NOT registered; selftest in CI | the figures of record re-read after the run are byte-identical (`CORRECTNESS_UNDER_LOAD`) |

- **No figure of record is on this lane's path.** The byte-identical assertions are on the stored document bytes and on the figures under load.
- **These stay green:** `e2e_dms_crm`, `e2e_document_integrity`, `e2e_security_extras`, `e2e_login_hardening`, `e2e_client_credentials`, `e2e_api_platform`, `e2e_auth_session`, `e2e_gateway_open_paths`, `e2e_gateway_module_trust`, `e2e_airgap_check`, `e2e_postgres_profile`, `e2e_fx_persistence`, `e2e_finextract_adoption`, `e2e_aicam_memo`, `e2e_autoscoring_answers`; the standalone `e2e_http_timeouts`; and the static guards.
- **No UI.** No screen changes and no browser suite; the pinned nav counts do not move.

## Decisions taken (conservative defaults)

1. **ECS Fargate** is the reference; Helm / EKS is cut first.
2. **The ALB is `internal = true` as a literal** with no variable. Making it internet-facing is a deliberate edit.
3. **WAF is always attached:** body size counted, so the gateway's 413 stays the limit of record; the rate rule blocks at a high threshold.
4. **The task role is the only S3 credential on AWS.** It is never mixed with static keys and never falls back to them. Static keys remain the default elsewhere.
5. **The credentials endpoint is a closed rule in code** (`169.254.170.2`, or loopback for FULL_URI), not a configurable egress channel. IMDS is never read.
6. **Per-service key prefixes** scope each task role; the default prefix is empty.
7. **No secret value in Terraform:** RDS manages its master password; the other secrets are input ARNs.
8. **`sslmode=require`** for the database, not `verify-full` (owner question 2).
9. **Service-to-service traffic is plain HTTP inside the private subnets,** with security groups mirroring the compose trust (owner question 1).
10. **One trusted proxy hop,** with the last XFF entry; the default trusts none.
11. **The cache bus is on by default on PostgreSQL only,** scoped to the same service; the TTL stays the backstop. Approving a master does not invalidate anything automatically.
12. **The modules run as a single instance with a guard;** their stores are not moved to PostgreSQL.
13. **Degradation bound 2.0** at p95 with a 50 ms floor. The measured cluster runs with durable commits.
14. **The stdlib driver stays.** No k6 / Gatling, and no Terraform binary in CI.
15. **`readonlyRootFilesystem` stays off** (it is unproven for the JVMs). The CPU architecture is a variable.

## Inherited week-3 open questions

- **9, the BRD endpoint mapping:** the default map stays, extended only with endpoints the lane verifies in a controller. **The degradation bound:** now gated at decision 13.
- **10, the tooling and AWS shape:**
  - k6 / Gatling: decision 14;
  - ECS vs EKS: decision 1;
  - data residency: R1 enforces no cross-region;
  - the internal ALB: decision 2;
  - task-role credentials: built in F1;
  - `terraform validate`: T5.
- **DEPLOYMENT-AWS "Known gaps":** S3 credentials are closed by F1; template validation stays open; caches are covered by F4; Sharia on PostgreSQL is lane e's.
- **HA-DR §9:**
  - 1: RDS Multi-AZ is a synchronous standby, so RPO 0 on AZ loss; say so;
  - 4: no data-copy tool;
  - 5: a single application role.

## Owner questions this lane adds

1. Should Service Connect use TLS between services (AWS Private CA)?
2. Should the database connection use `sslmode=verify-full`, with the RDS CA bundle baked into the images?
3. WAF on an internal ALB: keep it, at what rate threshold, and block or count?
4. What CloudWatch log retention?
5. Should one invalidate call reach every service, and should a master approval invalidate caches by itself?
6. Should the credentials endpoint be an egress channel?
7. Protected exports and the built-in CAPTCHA across instances: build the shared store (T5)?
8. Is the degradation bound (2.0, 50 ms floor) acceptable?
9. Should the module stores move to the shared PostgreSQL for multi-instance modules?
10. Who verifies EFS lock semantics on AWS?
11. Which CPU architecture: x86_64 or ARM64?
12. Should the root filesystem be read-only?
13. Should the Terraform provider lock file be committed, and from which `terraform init`?
