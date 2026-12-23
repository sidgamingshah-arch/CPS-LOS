# Deploying Helix on AWS

Theme S (BDB RFP). This page states what an AWS deployment of Helix must satisfy, as acceptance criteria a reviewer
can check against any template, and describes the reference that ships under `deploy/aws/`. It builds on
`docs/DEPLOYMENT-HA-DR.md` (the PostgreSQL profile, the HA invariants of §4, what is not HA yet in §8) and
`docs/DEPLOYMENT-AIR-GAPPED.md` (the egress posture).

Status: the reference **ships** (week 4): one service catalogue, one Terraform root module, and an offline lint that
checks every criterion on this page against the template. **Nothing here has been applied to an AWS account.** The
template passed `terraform validate` once, locally, with Terraform 1.9.8 and provider `hashicorp/aws` 5.82.2; CI runs
the offline lint only (see §5).

## 1. Shape

- **Compute:** ECS on Fargate, one cluster. Every Java service and the UI run two or more tasks across the
  Availability Zones; each built-in module runs exactly one task on its own EFS file system (§2, D5).
- **Entry:** one internal Application Load Balancer, HTTPS only, behind WAF v2. Its two host rules send the UI host to
  the frontend and the API host to the gateway; everything else is a fixed 404.
- **Inside:** services reach each other only through ECS Service Connect, under the same names and ports as
  `docker-compose.yml` (`http://risk-service:8084`), so no `*_SERVICE_URL` changes between compose and AWS.
- **Data:** RDS for PostgreSQL 16 Multi-AZ (one `helix` database, one schema per service), one S3 bucket for the
  document store (one key prefix per service), one EFS file system per module.
- **No internet:** no internet gateway, no NAT, no public address. Image pulls, logs, secrets, keys and the ECS agent
  reach AWS through VPC endpoints.
- **Region:** a required input with no default. Nothing is copied to another region (R1).

### The catalogue

`deploy/aws/services.json` (contract `helix.deploy.services/1`) is the one list of what runs: for each of the
fourteen entries its kind (`JAVA`, `GATEWAY`, `UI`, `MODULE`), port, health path, task count, CPU and memory, the
JDBC pool size, the `*_SERVICE_URL`s it calls (copied verbatim from compose), a module's callers, its environment and
the NAMES of its secrets. The Terraform reads it (`jsondecode(file(...))`) and generates the task definitions,
services, security-group rules, target groups and IAM from it; nothing in the `.tf` files names a service.
Environment values may carry placeholders the template fills: `{region}`, `{dms_bucket}`, `{db_endpoint}`,
`{ui_hostname}`, `{api_hostname}`, `{alb_subnet_cidrs}`, `{private_subnet_cidrs}`.

### Inputs

| Variable | Default | Note |
|---|---|---|
| `region` | none | the bank's region; the provider uses it and nothing else names one |
| `availability_zones` | none | at least two |
| `vpc_cidr` | `10.40.0.0/16` | task subnets are `/20`s, load balancer subnets `/24`s at the top |
| `client_cidrs` | none | who may reach the load balancer on 443; `0.0.0.0/0` and `::/0` are refused |
| `certificate_arn` | none | the ACM certificate for the two hosts |
| `ui_hostname`, `api_hostname` | none | the bank's DNS names, pointed at the output `alb_dns_name` |
| `image_digests` | none | one `<repository>@sha256:<64 hex>` per catalogue entry, exactly those keys |
| `secret_arns` | none | one Secrets Manager ARN per secret name the catalogue lists |
| `log_retention_days` | none | one of CloudWatch's values, at least 90 |
| `waf_rate_limit` | `20000` | requests per five minutes per address before WAF blocks (at least 2000) |
| `db_engine_version` | `16.6` | must start `16.` |
| `db_instance_class`, `db_allocated_storage` | `db.r6g.large`, `100` | |
| `cpu_architecture` | `X86_64` | or `ARM64`, to match the images |
| `name_prefix` | `helix` | |

There is deliberately **no `backend` block**: the bank names its state backend (an encrypted, versioned S3 bucket
with locking is the usual choice) in a `backend.tf` of its own, next to the reference. The dependency lock file
(`.terraform.lock.hcl`) is not committed either; the bank records the provider hashes it verified on its first
`terraform init`.

## 2. Acceptance criteria

Each criterion is checked by `python3 scripts/check_deploy_templates.py` (offline, standard library), which reads
the catalogue, every `deploy/aws/*.tf`, and the files the catalogue must agree with. A criterion attribute must be a
**literal** in the template: `multi_az = var.multi_az` fails, so an invariant can never be switched off through a
variable. A finding is one line, `file:line: <id> <reason>`. `--selftest` plants one failure per criterion in a
temporary copy and proves the lint reports exactly that criterion and nothing else.

### Catalogue

| # | Criterion |
|---|---|
| C1 | The JAVA and GATEWAY entries are exactly `scripts/run-all.sh`'s `SERVICES`, with the same ports. |
| C2 | The entries are exactly `docker-compose.yml`'s services; each states kind, port, health, task count, CPU, memory, calls, environment and secrets (a JAVA entry also its pool size); the contract is `helix.deploy.services/1`. |
| C3 | Each entry's `calls` equals its compose service's `*_SERVICE_URL`s, value for value. |
| C4 | A module's `callers` are exactly the other members of its compose network (the module trust of `e2e_gateway_module_trust`). |
| C5 | The gateway calls exactly the `*_SERVICE_URL`s its routes use (`gateway-service/src/main/resources/application.yml`), on the same ports. |
| C6 | Each health path is the one its image probes: `/actuator/health` for a Java service (the only open actuator path), the module Dockerfile's `HEALTHCHECK` path for a module, and the compose health check's port and path for each. |
| C7 | No secret-shaped name (`PASSWORD`, `SECRET`, `TOKEN`, `KEY`, `CREDENTIAL`) appears under `environment` (except `HELIX_DMS_S3_KEY_PREFIX` and `HELIX_DMS_S3_CREDENTIALS`, which name a path and a source); every JAVA entry lists `HELIX_DB_PASSWORD` and `HELIX_FIELD_KEY` as secrets; a secret is a name, never a value. |
| C8 | No entry sets a test-only switch: every `HELIX_*` that `scripts/run-all.sh` exports for its own stack (other than the data directory, the model config file and the database selection), plus `HELIX_LLM_CASSETTE_ENABLED`, `HELIX_ORIGINATION_STATUS_PATCH_MODE`, `HELIX_AUTO_DECISION_CONTROL_TEST_FAULT_ENABLED`, `HELIX_SHARIA_OPINION_TEST_PAUSE_ENABLED`, `HELIX_AUTH_ALLOW_DEV_SECRET` and `HELIX_ALLOW_DEV_KEY`. |

### Network

| # | Criterion |
|---|---|
| N1 | One VPC with **private subnets in at least two Availability Zones** (one per entry of `availability_zones`, at least two by validation), none assigning a public address. |
| N2 | **No NAT gateway, no internet gateway, no elastic IP, no route** beyond each route table's local one, and no task with a public address. Helix is air-gapped by default (G2), and nothing it ships needs the internet. |
| N3 | An S3 **gateway** endpoint, and **interface** endpoints with private DNS for ECR (`ecr.api`, `ecr.dkr`), CloudWatch Logs, Secrets Manager, KMS and the ECS agent (`ecs`, `ecs-agent`, `ecs-telemetry`), so image pulls, logs, secrets, keys and Service Connect never leave the VPC. AWS documents the three ECS endpoints as required for Service Connect without internet access. |
| N4 | Security groups mirror the compose trust. Every rule is a separate rule resource (none inline). A service's ingress comes only from the groups of the entries that call it (generated from `calls`), on its own port: FinExtract only from origination and the gateway, AI CAM only from decision and the gateway, Auto-scoring only from risk, config and the gateway. The only CIDR source is the load balancer's 443 from `client_cidrs`; the only prefix list is the S3 endpoint's. No `0.0.0.0/0` or `::/0` appears anywhere outside the validation that refuses it. |
| N5 | Every `*_SERVICE_URL` is a catalogue entry's Service Connect name and port; no entry reaches the gateway or the UI (that is, the load balancer), and no entry's environment names the load balancer's hosts except the gateway's CORS allowlist. |

### Entry point

| # | Criterion |
|---|---|
| E1 | One Application Load Balancer, `internal = true`. An internet-facing one is the bank's decision (open question). |
| E2 | Listeners are HTTPS on 443 with a TLS 1.2+ policy from a fixed allowlist and the certificate from `certificate_arn`; plain HTTP is not served, not even as a redirect. |
| E3 | `drop_invalid_header_fields = true`. |
| E4 | `idle_timeout` is at least the gateway's longest route timeout (today **900 s**, the longest `response-timeout` in the gateway's routes), and `xff_header_processing_mode = "append"` (the gateway trusts the last entry, F3). |
| E5 | WAF v2 (REGIONAL) on the load balancer with `AWSManagedRulesCommonRuleSet` and `AWSManagedRulesKnownBadInputsRuleSet`. `SizeRestrictions_BODY` is overridden to **count**: the gateway's 413 `PAYLOAD_TOO_LARGE` (Theme L) is the limit of record, and a WAF block would hide its plain-language refusal. A rate-based rule at `waf_rate_limit` **blocks**. WAF logs go to an `aws-waf-logs-*` group with the `authorization` and `cookie` headers redacted. |
| E6 | The gateway runs `HELIX_AUTH_MODE=ENFORCED` with `HELIX_AUTH_SECRET` a secret (the gateway refuses to boot on the development secret or one under 32 characters, `GATEWAY_SECRET_FENCE`), config-service holds the same secret to sign tokens, `HELIX_GATEWAY_TRUSTED_PROXIES` is the load balancer subnets, and `HELIX_ALLOWED_ORIGINS` is `https://{ui_hostname}`. |

### Data

| # | Criterion |
|---|---|
| D1 | RDS for PostgreSQL 16 (`engine_version` from a variable that must start `16.`), **Multi-AZ**, storage encrypted with the customer-managed key, deletion protection on, **35-day automated backups**, not publicly accessible, a final snapshot on delete, and the master password **managed by RDS** in Secrets Manager. No password appears in Terraform. |
| D2 | A `postgres16` parameter group with `rds.force_ssl = 1`, `max_locks_per_transaction` at least 256 (the limit EOD batch), and `max_connections` stated (D6). |
| D3 | Every Java service runs `HELIX_DB=postgres` with `HELIX_DB_URL=jdbc:postgresql://{db_endpoint}:5432/helix?sslmode=require`. The `helix` database is created once with **C collation** before the services start (§3). |
| D4 | The document store is S3 (`HELIX_DMS_STORE=s3`) over the regional endpoint with the **task role's** credentials (`HELIX_DMS_S3_CREDENTIALS=task-role`) and one key prefix per service (`<service>/`). The bucket is never force-destroyed, versioned, SSE-KMS with the customer-managed key and a bucket key, all four public-access blocks on, a policy that refuses non-TLS requests and any request not through the VPC endpoint, and **no lifecycle rule**: retention is G3's governed sweep, never a bucket rule. |
| D5 | Each built-in module (FinExtract, AI CAM, Auto-scoring) runs **exactly one task** with deployment maximum 100 % and minimum 0 %, so two writers never share its SQLite store even during a deploy, and a health-check grace period covering the start-up of the longest module. Its store is an encrypted EFS file system with backups, a mount target in every Availability Zone, an access point, and encryption in transit. Its RTO / RPO are **Not stated** until measured (`docs/DEPLOYMENT-HA-DR.md` §8). |
| D6 | `max_connections` covers every Java task's pool plus one, across a deploy: Σ(desiredCount × (poolSize + 1)) × the deployment maximum percent ÷ 100 ≤ `max_connections`. Today 9 services × 2 tasks × 11 × 200 % = 396 ≤ 500. Each entry's `HELIX_DB_POOL_SIZE` equals its `poolSize`. |
| D7 | One customer-managed KMS key with rotation on encrypts the database, the bucket, the file systems, the image repositories and every log group; every log group's retention is `log_retention_days`, which has no default and is at least 90. |

### Services

| # | Criterion |
|---|---|
| S1 | Every entry but a module runs **2 or more tasks** (a precondition refuses fewer), behind a deployment circuit breaker with rollback, with a container health check whose start period covers the compose Java start period (capped at ECS's 300 s) and a grace period at least that long. A deployment of more than one instance must not depend on in-JVM state (`docs/DEPLOYMENT-HA-DR.md` §4, §8). |
| S2 | Every image is `var.image_digests[<entry>]`, validated as `@sha256:<64 hex>` with no default; the repositories are immutable, scanned on push and KMS-encrypted. |
| S3 | Secrets reach a task only as `secrets` with `valueFrom` the ARN the bank supplies for each catalogue secret name; the environment is the catalogue's and nothing else. Terraform never holds a secret value (no `aws_secretsmanager_secret_version`, no `aws_ssm_parameter`). |
| S4 | Each entry's rendered environment passes `scripts/airgap_check.py` (every egress list loopback or internal, every connector base URL empty or internal, the S3 credentials source closed, F1) with the region's S3 host, the database endpoint and the catalogue names as the internal hosts. |
| S5 | No container is privileged, every one drops all Linux capabilities and adds none, publishes exactly its catalogue port, and has ECS Exec off. No entry exposes metrics (`HELIX_METRICS_SCRAPE_PORT`, an actuator exposure setting). |
| S6 | Every container health check and every target-group health check probes the catalogue's health path. |
| S7 | Each module image starts under the single-writer guard on its store: the one top-level `CMD` begins `python /opt/helix/module_single_writer.py --store <the image's VOLUME> --wait-seconds <n> --`, the line directly before it is the one `COPY docker/module_single_writer.py /opt/helix/module_single_writer.py`, the module task mounts its EFS store at that same path, every module data directory or database in the catalogue lies inside it, and no task definition overrides the command. A second task on the same store waits, then exits 75 (`MODULE_STORE_HELD`) instead of writing (`docs/DEPLOYMENT-HA-DR.md` §8). D5's grace period covers the guard's wait plus the module's start-up. |
| S8 | IAM is least privilege: no wildcard action (a partial one such as `s3:Get*` included; every Allow statement of a `jsonencode` policy names its actions literally, with a Sid), a `"*"` resource only for `ecr:GetAuthorizationToken` (the API takes no resource), S3 only `GetObject` / `PutObject` on exactly the one resource `<bucket>/<service>/*` for that service's task role, KMS only through a named service (`kms:ViaService`), only inline role policies from a checked policy document (no managed policy, no `managed_policy_arns` or `inline_policy` on a role, no user). The key policy's account-administers statement is AWS's default key policy and the one wildcard allowed. |

### Pins, residency, the lint itself

| # | Criterion |
|---|---|
| P1 | One `terraform` block pinning Terraform exactly (`= 1.9.8`) and every provider exactly (`= 5.82.2`); no `backend` or `cloud` block (the bank names its own); no sub-module. |
| R1 | The provider's region is `var.region` (no default, never a literal), and nothing copies data to another region: no S3 / ECR / EFS replication, no cross-region backup or read replica, no global cluster or replica key. |
| L1 | Every resource and data type in the tree is one the lint knows (a new type gets its checks first), every file under `deploy/aws` is one the lint reads, and every `.tf` file parses. |
| L2 | Every criterion id in this page's tables has a check in the lint, and every check id has a row here. |

## 3. One-time setup and operation

1. Create the KMS-encrypted state backend and add `backend.tf`.
2. Create the secrets in Secrets Manager (`HELIX_DB_PASSWORD` for the application role, `HELIX_FIELD_KEY`,
   `HELIX_AUTH_SECRET` of at least 32 characters, `HELIX_TOKENISATION_KEY`) and pass their ARNs in `secret_arns`.
3. `terraform apply` with every service's desired count as shipped. The services will not become healthy until
   step 5; the circuit breaker holds the deployment.
4. Push each image to the repository the output `ecr_repositories` names; pass the digests in `image_digests`.
5. Once, from a host inside the VPC, connect as the RDS master (the output `db_master_secret_arn`) to the output
   `db_endpoint` and create the application role and the database:

   ```sql
   CREATE ROLE helix_app LOGIN PASSWORD '<the value of HELIX_DB_PASSWORD>';
   CREATE DATABASE helix OWNER helix_app TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C';
   ```

   Each service then creates and migrates its own schema (Flyway), exactly as on the reference cluster of
   `docs/DEPLOYMENT-HA-DR.md` §2.
6. Point `ui_hostname` and `api_hostname` at the output `alb_dns_name` in the bank's DNS.

The client address the gateway records (sign-in events, the per-address throttle, the rate limiter) is the last
`X-Forwarded-For` entry, trusted only because the request came from a load balancer subnet
(`HELIX_GATEWAY_TRUSTED_PROXIES`, F3). With Service Connect the server-side proxy forwards to the container on
loopback, so AI CAM's own trusted-client list sees loopback; its security group is its real trust boundary.

## 4. Known gaps

- **S3 credentials:** closed (F1). The store reads the task role's credentials from the ECS credentials endpoint and
  never the instance metadata service; static keys remain for the S3 stub and on-premises stores.
- **Template validation:** `terraform validate` passed once locally (§1). CI runs the offline lint, not Terraform:
  a pinned Terraform in CI is a follow-up (`docs/handoff/w4-lane-f.md`).
- **Caches** are per instance; on PostgreSQL the cluster invalidation bus carries an invalidate to the other tasks
  of the same service (`docs/DEPLOYMENT-HA-DR.md` §8 lists every cache and its verdict).
- **Protected exports and the built-in CAPTCHA** keep their counters per instance (`docs/DEPLOYMENT-HA-DR.md` §8,
  KNOWN GAP).
- **Modules** are single-instance on EFS; moving their stores to the shared database is not built.
- **Nothing has been applied to an AWS account**: the criteria are checked by reading the template.

## 5. Checks

```bash
python3 scripts/check_deploy_templates.py              # every criterion above, offline
python3 scripts/check_deploy_templates.py --selftest   # one planted failure per criterion
python3 scripts/e2e_deploy_templates.py                # both, as a regression suite
```

CI's `deploy-perf-static` job runs the self-test and the lint on every push.
