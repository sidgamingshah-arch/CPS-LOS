# Deploying Helix on AWS

Theme S (BDB RFP). This page states what an AWS deployment of Helix must satisfy, as acceptance criteria a reviewer
can check against any template, and describes the reference that ships under `deploy/aws/`. It builds on
`docs/DEPLOYMENT-HA-DR.md` (the PostgreSQL profile, the HA invariants of §4, what is not HA yet in §8) and
`docs/DEPLOYMENT-AIR-GAPPED.md` (the egress posture).

Status: the reference **ships** (week 4): one service catalogue, one Terraform root module, and an offline lint that
checks every criterion on this page against the template. **Nothing here has been applied to an AWS account.** The
template passed `terraform validate` locally (on the cut, and again after the integration review's fixes) with
Terraform 1.9.8 and provider `hashicorp/aws` 5.82.2; CI runs the offline lint only (see §5).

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
| `secret_arns` | none | one Secrets Manager secret's full ARN per secret name the catalogue lists; a wildcard is refused |
| `log_retention_days` | none | one of CloudWatch's values, at least 90 |
| `waf_rate_limit` | `20000` | requests per five minutes per address before WAF blocks (at least 2000) |
| `db_engine_version` | `16.6` | must start `16.` |
| `db_instance_class`, `db_allocated_storage` | `db.r6g.large`, `100` | |
| `cpu_architecture` | `X86_64` | or `ARM64`, to match the images |
| `name_prefix` | `helix` | |

There is deliberately **no `backend` block** in the reference: the bank names its state backend (an encrypted,
versioned S3 bucket with locking is the usual choice) in an optional `deploy/aws/backend.tf` of its own that holds only
`terraform { backend "<type>" {} }`, and passes the backend's settings at `terraform init -backend-config=...` from
outside the tree. The lint accepts exactly that file (P1) and skips the `.terraform/` directory `terraform init`
creates (L1). The dependency lock file (`.terraform.lock.hcl`) is not committed either; the bank records the provider
hashes it verified on its first `terraform init`, and may keep the lock file beside the reference (L1 accepts it).

## 2. Acceptance criteria

Each criterion is checked by `python3 scripts/check_deploy_templates.py` (offline, standard library), which reads
the catalogue, every `deploy/aws/*.tf`, and the files the catalogue must agree with. A criterion attribute must be a
**literal** in the template: `multi_az = var.multi_az` fails, so an invariant can never be switched off through a
variable, and a string is read as Terraform decodes it (`"\u002a"` is `*`). An expression a criterion pins (a policy
statement, a security-group rule's shape or a group's members, the rendered environment, a key of the container
definition) is compared whole, whitespace outside quoted strings aside (`"aws: SecureTransport"` is not
`"aws:SecureTransport"`). A finding is one line, `file:line: <id> <reason>`. `--selftest` plants one
failure per criterion, and one per tightened rule, in a temporary copy and proves the lint reports exactly that
criterion and nothing else; it also proves the accepted shapes (the bank's `backend.tf`, a `.terraform/` directory)
report nothing.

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
| C8 | No entry sets a test-only switch: every `HELIX_*` that `scripts/run-all.sh` exports for its own stack (other than the data directory, the model config file and the database selection), plus `HELIX_LLM_CASSETTE_ENABLED`, `HELIX_ORIGINATION_STATUS_PATCH_MODE`, `HELIX_AUTO_DECISION_CONTROL_TEST_FAULT_ENABLED`, `HELIX_SHARIA_OPINION_TEST_PAUSE_ENABLED`, `HELIX_COMMODITY_PURCHASE_TEST_PAUSE_ENABLED`, `HELIX_AUTH_ALLOW_DEV_SECRET` and `HELIX_ALLOW_DEV_KEY`. |

### Network

| # | Criterion |
|---|---|
| N1 | One VPC with **private subnets in at least two Availability Zones** (one per entry of `availability_zones`, at least two by validation), none assigning a public address. |
| N2 | **No NAT gateway, no internet gateway, no elastic IP, no route** beyond each route table's local one, and no task with a public address. Helix is air-gapped by default (G2), and nothing it ships needs the internet. |
| N3 | An S3 **gateway** endpoint, and **interface** endpoints with private DNS for ECR (`ecr.api`, `ecr.dkr`), CloudWatch Logs, Secrets Manager, KMS and the ECS agent (`ecs`, `ecs-agent`, `ecs-telemetry`), so image pulls, logs, secrets, keys and Service Connect never leave the VPC. AWS documents the three ECS endpoints as required for Service Connect without internet access. Every endpoint carries a policy (one without gets AWS's full-access default): the S3 gateway endpoint allows exactly `GetObject` / `PutObject` on the document store's objects and `GetObject` on the region's ECR layer bucket (`prod-<region>-starport-layer-bucket/*`), and nothing else (which is why S4 may count the region's S3 host as internal); every Allow of the interface endpoints' policy is conditioned on `aws:PrincipalAccount` being this account (the caller's account, since `ecr:GetAuthorizationToken` has no resource account), and its `OwnAccountPrincipalsOnly` statement is exactly the shipped text (principal `"*"`, bounded by that condition). |
| N4 | Security groups mirror the compose trust. Every rule is a separate rule resource (none inline) and one of a closed set of shapes, on `tcp` and one port (`from_port = to_port`): a service's ingress only from the groups of the entries that call it (generated from `calls`), on its own port (FinExtract only from origination and the gateway, AI CAM only from decision and the gateway, Auto-scoring only from risk, config and the gateway); the load balancer's 443 from `client_cidrs`; the gateway and the UI from the load balancer on their port; the endpoints' 443 from every entry; RDS 5432 only from the Java entries; a module's NFS 2049 only from that module; and the matching egress. The locals that derive the trust (`java`, `modules`, `behind_alb`, `edges`) are pinned, and so are the two they read: `local.catalogue` is exactly `jsondecode(file("${path.module}/services.json"))` and `local.services` exactly `local.catalogue.services`, so no merge can add an edge, rewrite a kind or inject an environment key between the catalogue the lint reads and what Terraform builds. Each member holds exactly its own group: each ECS service's `network_configuration.security_groups` is `[aws_security_group.service[each.key].id]` (and the service is the one over `local.replicated` or the one over `local.modules`, running `aws_ecs_task_definition.service[each.key]`, so no entry's container runs under another entry's key), the database's `vpc_security_group_ids` is `[aws_security_group.rds.id]`, the load balancer's `security_groups` `[aws_security_group.alb.id]`, the interface endpoints' `[aws_security_group.endpoints.id]` (the mount targets' is D5's). The only CIDR source is the load balancer's 443 from `client_cidrs`; the only prefix list is the S3 endpoint's. No `0.0.0.0/0` or `::/0` appears anywhere outside the validation that refuses it. |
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
| D4 | The document store is S3 (`HELIX_DMS_STORE=s3`) over the regional endpoint with the **task role's** credentials (`HELIX_DMS_S3_CREDENTIALS=task-role`) and one key prefix per service (`<service>/`). The bucket is never force-destroyed, versioned, SSE-KMS with the customer-managed key and a bucket key, all four public-access blocks on, a policy of exactly two denials (any non-TLS request on the bucket or its objects; every object action, `s3:*` on `<bucket>/*`, not through the VPC endpoint), and **no lifecycle rule**: retention is G3's governed sweep, never a bucket rule. Bucket-level actions are deliberately not tied to the endpoint: the deploying principal manages the bucket (its policy, versioning, encryption; `HeadBucket` is `s3:ListBucket`) from outside the VPC, and no task role holds a bucket-level permission (S8). |
| D5 | Each built-in module (FinExtract, AI CAM, Auto-scoring) runs **exactly one task** with deployment maximum 100 % and minimum 0 %, so two writers never share its SQLite store even during a deploy, and a health-check grace period covering the start-up of the longest module. There is exactly one ECS service over `local.modules`, and `local.replicated` is exactly every entry but the modules (`{ for k, v in local.services : k => v if v.kind != "MODULE" }`), so no module also runs as a replicated service. Its store is an encrypted EFS file system with backups, a mount target for every (module, Availability Zone) pair in that zone's subnet under the module's own security group, an access point, and encryption in transit. Its RTO / RPO are **Not stated** until measured (`docs/DEPLOYMENT-HA-DR.md` §8). |
| D6 | `max_connections` covers every Java task's pool plus one, across a deploy: Σ(desiredCount × (poolSize + 1)) × the deployment maximum percent ÷ 100 ≤ `max_connections`. Today 9 services × 2 tasks × 11 × 200 % = 396 ≤ 500. There is exactly one ECS service over `local.replicated` (a second would run every Java entry's tasks again, outside the budget). Each entry's `HELIX_DB_POOL_SIZE` equals its `poolSize`. |
| D7 | One customer-managed KMS key with rotation on encrypts the database, the bucket, the file systems, the image repositories (`kms_key` is the key's ARN) and every log group; every log group's retention is `log_retention_days`, which has no default and a validation of exactly `contains([...], var.log_retention_days)` or `var.log_retention_days >= N` that admits nothing under 90. |

### Services

| # | Criterion |
|---|---|
| S1 | Every entry but a module runs **2 or more tasks** (a precondition refuses fewer), behind a deployment circuit breaker with rollback, with a container health check whose start period (a literal of the container's `healthCheck` object) covers the compose Java start period (capped at ECS's 300 s) and a grace period at least that long. A deployment of more than one instance must not depend on in-JVM state (`docs/DEPLOYMENT-HA-DR.md` §4, §8). |
| S2 | Every image is exactly `var.image_digests[<entry>]` (the container's `image` key, no expression around it), validated as `@sha256:<64 hex>` with no default; the repositories are immutable, scanned on push and KMS-encrypted. |
| S3 | Secrets reach a task only as `secrets` with `valueFrom` the ARN the bank supplies for each catalogue secret name; the environment is the catalogue's and nothing else. `container_definitions` is exactly `jsonencode([ { ... } ])`: one literal container object (no `merge`, `concat` or `for` around it), each key once (Terraform keeps the last of two equal keys) and only the keys the lint reads (no `environmentFiles`); its `secrets` is exactly the for-expression over `each.value.secrets`, its `environment` exactly `[for name, value in local.rendered_env[each.key] : { name = name, value = value }]`, and `local.rendered_env` is exactly each entry's `calls` merged with its catalogue `environment`, every placeholder of the closed set replaced once, each filled from its pinned source (`{region}` = `var.region`, `{dms_bucket}` = the template's bucket name, `{db_endpoint}` = the RDS address, the two hostnames from their variables, the two CIDR lists from the template's subnets). Terraform never holds a secret value (no `aws_secretsmanager_secret_version`, no `aws_ssm_parameter`). |
| S4 | Each entry's rendered environment passes `scripts/airgap_check.py` (every egress list loopback or internal, every connector base URL empty or internal, the S3 credentials source closed, F1) with the region's S3 host, the database endpoint and the catalogue names as the internal hosts. |
| S5 | No container is privileged (`privileged` is the literal `false`), every one drops all Linux capabilities and adds none (`linuxParameters` is exactly the shipped `initProcessEnabled` + `capabilities { drop = ["ALL"] }`), publishes exactly its catalogue port (`portMappings` is exactly the one `http` mapping on `each.value.port`), and has ECS Exec off. No entry exposes metrics (`HELIX_METRICS_SCRAPE_PORT`, an actuator exposure setting). |
| S6 | Every container health check and every target-group health check probes the catalogue's health path (the container's `healthCheck` is a literal object whose `command` is exactly `local.health_command[each.key]`). |
| S7 | Each module image starts under the single-writer guard on its store: the one top-level `CMD` begins `python /opt/helix/module_single_writer.py --store <the image's VOLUME> --wait-seconds <n> --`, the line directly before it is the one `COPY docker/module_single_writer.py /opt/helix/module_single_writer.py`, the module task mounts its EFS store at that same path, every module data directory or database in the catalogue lies inside it, and no task definition overrides the command. A second task on the same store waits, then exits 75 (`MODULE_STORE_HELD`) instead of writing (`docs/DEPLOYMENT-HA-DR.md` §8). D5's grace period covers the guard's wait plus the module's start-up. |
| S8 | IAM is least privilege, and the lint reads every statement: the role policies' documents and every `jsonencode` policy (key, bucket, file system, VPC endpoint), each statement with a literal Sid and Effect and no element but Sid, Effect, Principal, Action, Resource and Condition. A policy document is its literal `statement` blocks only (`for_each` aside): no `source_policy_documents`, `override_policy_documents` or other attribute, no `dynamic` block, and a statement holds only `sid`, `effect`, `actions`, `resources`, `principals` and `condition`. No `NotAction` / `NotResource` / `NotPrincipal` (`not_actions` / `not_resources` / `not_principals`); no wildcard action (a partial one such as `s3:Get*` included, and one written as an escape such as `"\u002a"`), resource (`"*"` or an ARN holding `*` or `?`) or principal in an Allow but a named exception. A document's `resources` is a list of literal strings, resource ARNs (`aws_<type>.<name>[each.key].arn`) or the service's own S3 prefix, or exactly one of `values(var.secret_arns)` (the only variable a resource reads), the service's own log groups' streams or its own repositories: never a local. In a role policy a `"*"` resource is only for `ecr:GetAuthorizationToken` (the API takes no resource), and the only wildcard ARNs are the service's own `<bucket>/<service>/*` (S3 only `GetObject` / `PutObject`, on exactly that one resource, for that service's task role) and its own log groups' streams; KMS only through a named service (a condition `StringEquals` on `kms:ViaService`, each value `<service>.${var.region}.amazonaws.com`). A role trusts only `ecs-tasks.amazonaws.com` through a checked policy document; only inline role policies from a checked policy document (no `jsonencode` role policy, no managed policy, no `managed_policy_arns` or `inline_policy` on a role, no user). Each task definition runs under its own entry's task role (`task_role_arn = aws_iam_role.task[each.key].arn`, `execution_role_arn = aws_iam_role.execution.arn`), the execution role's document (which reads every input secret) is attached only to the execution role, and a per-entry document only to `aws_iam_role.task[each.key]`. Outside the named exceptions a `jsonencode` Allow names its Resource as literal ARNs or a resource's own ARN and trusts only a role of this tree (`{ AWS = aws_iam_role.<name>[each.key].arn }`; no literal account, local or variable). `secret_arns` is a `map(string)` whose validation is exactly `alltrue([for k, v in var.secret_arns : can(regex("^arn:aws[a-z-]*:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]+$", v))])`, so the execution role reads exactly whole secrets. The named exceptions, each pinned WHOLE (Principal and Condition included): the key policy's `AccountAdministers` (`kms:*` on the key for this account's root, AWS's default key policy) and `CloudWatchLogsEncrypts` (the regional CloudWatch Logs service, this account's log groups; a `"*"` resource in a key policy is the key itself), the interface endpoints' `OwnAccountPrincipalsOnly` and the S3 endpoint's two statements, whose exact text N3 pins. |

### Pins, residency, the lint itself

| # | Criterion |
|---|---|
| P1 | One `terraform` block pinning Terraform exactly (`= 1.9.8`) and every provider exactly (`= 5.82.2`); no `backend` or `cloud` block (the bank names its own) but in the bank's optional `backend.tf`, which holds only `terraform { backend "<type>" {} }` (an empty body: the settings are given at `terraform init -backend-config=...`); no sub-module. |
| R1 | The provider's region is `var.region` (no default, never a literal), and nothing copies data to another region: no S3 / ECR / EFS replication, no cross-region backup or read replica, no global cluster or replica key. |
| L1 | Every resource and data type in the tree is one the lint knows (a new type gets its checks first), every file under `deploy/aws` is one the lint reads (`*.tf`, `services.json`, and the bank's `.terraform.lock.hcl`; no `*.tf.json`, no other file or directory, the `.terraform/` working directory skipped), and every `.tf` file parses. No name starting with `.` but those two (Terraform ignores such a file, so a block moved into `.policy.tf` would satisfy the lint and never be applied; the lint refuses it unread) and no name ending `~` (an editor backup, ignored too). No override file (`override.tf`, `*_override.tf`), whose content Terraform would merge over a checked block, and no second resource, data source, variable, output, module or local of the same name. |
| L2 | Every criterion id in this page's tables has a check in the lint, and every check id has a row here. |

## 3. One-time setup and operation

1. Create the KMS-encrypted state backend, add the optional `deploy/aws/backend.tf` holding only
   `terraform { backend "<type>" {} }`, and run `terraform init -backend-config=<the bank's settings>` (§1).
2. Create the secrets in Secrets Manager (`HELIX_DB_PASSWORD` for the application role, `HELIX_FIELD_KEY`,
   `HELIX_AUTH_SECRET` of at least 32 characters, `HELIX_TOKENISATION_KEY`) and pass their full ARNs in `secret_arns`.
3. Create the image repositories first, with every other input given:
   `terraform apply -target=aws_ecr_repository.service -var 'image_digests={}'`. This creates only the
   customer-managed key and the repositories; nothing that runs an image is planned, so the empty map is accepted.
4. Build each image and push it to the repository the output `ecr_repositories` names. The UI's gateway address is
   fixed when its bundle is built, so build the frontend image with
   `--build-arg VITE_GATEWAY_URL=https://<api_hostname>` (one UI image per API host name; the compose default,
   `http://localhost:8080`, would send every call, sign-in included, to the user's own machine).
5. `terraform apply` with `image_digests` set to the pushed digests (`<repository>@sha256:<64 hex>`, one per catalogue
   entry) and every service's desired count as shipped. The services will not become healthy until step 6; if the
   circuit breaker marks a first deployment failed meanwhile, start it again after step 6 with
   `aws ecs update-service --force-new-deployment` for each service.
6. Once, from a host inside the VPC, connect with `psql` as the RDS master (the output `db_master_secret_arn`) to the
   output `db_endpoint` and create the application role and the database. The reference itself opens no route from
   such a host to the database (§4, known gaps: an owner decision). The password is never typed into SQL:
   `\password` prompts for it (enter the value of the `HELIX_DB_PASSWORD` secret) and sends only the verifier psql
   computes, so neither psql's history nor the server's log (which records a failed statement's text) holds it:

   ```
   CREATE ROLE helix_app LOGIN;
   \password helix_app
   CREATE DATABASE helix OWNER helix_app TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C';
   ```

   Each service then creates and migrates its own schema (Flyway), exactly as on the reference cluster of
   `docs/DEPLOYMENT-HA-DR.md` §2.
7. Point `ui_hostname` and `api_hostname` at the output `alb_dns_name` in the bank's DNS.

The client address the gateway records (sign-in events, the per-address throttle, the rate limiter) is the last
`X-Forwarded-For` entry, trusted only because the request came from a load balancer subnet
(`HELIX_GATEWAY_TRUSTED_PROXIES`, F3). With Service Connect the server-side proxy forwards to the container on
loopback, so AI CAM's own trusted-client list sees loopback; its security group is its real trust boundary.

## 4. Known gaps

- **S3 credentials:** closed (F1). The store reads the task role's credentials from the ECS credentials endpoint and
  never the instance metadata service; static keys remain for the S3 stub and on-premises stores.
- **Template validation:** `terraform validate` passed locally (§1). CI runs the offline lint, not Terraform:
  a pinned Terraform in CI is a follow-up (`docs/handoff/w4-lane-f.md`).
- **Caches** are per instance; on PostgreSQL the cluster invalidation bus carries an invalidate to the other tasks
  of the same service (`docs/DEPLOYMENT-HA-DR.md` §8 lists every cache and its verdict).
- **Protected exports and the built-in CAPTCHA** live in one task: a prepared protected-export copy is held by the task
  that prepared it, so its download can reach another task and answer 404, and a built-in CAPTCHA challenge issued by
  one task is refused by another; their caps are per task too (`docs/DEPLOYMENT-HA-DR.md` §8, KNOWN GAP). With S1's
  two or more tasks this is a functional gap, not only a counter one (the CAPTCHA ships `none`). Follow-up: a
  per-service store (migrations `.320` on both lines).
- **Modules** are single-instance on EFS; moving their stores to the shared database is not built.
- **The one-time database setup has no route in the reference** (owner decision needed). §3 step 6 runs `psql` "from
  a host inside the VPC", but the RDS security group admits 5432 only from the Java services' task groups (N4), and
  the reference has no bastion or setup group. The interactive `\password` step also rules out a one-off
  non-interactive ECS task (ECS Exec is off, S5). Until the owner chooses a setup path, the bank needs a temporary,
  out-of-template ingress rule for its setup host on the RDS group, removed after the setup (the lint refuses it as a
  rule of the template, N4).
- **Nothing has been applied to an AWS account**: the criteria are checked by reading the template.

## 5. Checks

```bash
python3 scripts/check_deploy_templates.py              # every criterion above, offline
python3 scripts/check_deploy_templates.py --selftest   # one planted failure per criterion
python3 scripts/e2e_deploy_templates.py                # both, as a regression suite
```

CI's `deploy-perf-static` job runs the self-test and the lint on every push.
