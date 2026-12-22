# Deploying Helix on AWS — acceptance criteria

Theme S (BDB RFP, week 3). This page states what an AWS deployment of Helix must satisfy, written as acceptance
criteria a reviewer can check against any template, whether it is the reference under `deploy/aws/` (when it lands)
or the bank's own. It builds on `docs/DEPLOYMENT-HA-DR.md` (the PostgreSQL profile, the HA invariants of §4, what is
not HA yet in §8) and `docs/DEPLOYMENT-AIR-GAPPED.md` (the egress posture).

Status: the criteria are written; **no Terraform reference ships this week** (the S3 tier was cut — see the lane
handoff `docs/handoff/w3-lane-e.md`). Nothing on this page has been run against an AWS account.

## 1. Scope and shape

- **Compute:** ECS on Fargate is the reference shape. ECS against EKS / Helm is an open question for the bank.
- **Region:** the region is a required input with no default. There is no cross-region replication: data residency is
  the bank's decision and is recorded as an open question.
- **One service catalogue:** a single catalogue lists every service and module, with name, port, health path,
  instance count and image digest. The template is generated from it, and it must agree with `scripts/run-all.sh`
  (SERVICES and ports) and with `docker-compose.yml` (services, `*_SERVICE_URL`s and module networks).

## 2. Acceptance criteria

Each criterion can be checked by reading the template.

### Network

| # | Criterion |
|---|---|
| N1 | One VPC with **private subnets in at least two Availability Zones**. |
| N2 | **No NAT gateway and no internet gateway.** Helix is air-gapped by default (G2), and nothing it ships needs the internet. |
| N3 | VPC endpoints for S3 (gateway endpoint), ECR (api + dkr), CloudWatch Logs, Secrets Manager and KMS, so that image pulls, logs, secrets and keys never leave the VPC. |
| N4 | Security groups mirror the compose module trust (`e2e_gateway_module_trust`): FinExtract accepts only origination and the gateway; AI CAM only decision and the gateway; Auto-scoring only risk, config and the gateway. A Java service accepts the gateway and the services that call it, and nothing else. |
| N5 | Every `*_SERVICE_URL` is a Service Connect (or Cloud Map) name inside the VPC; no service reaches another through the load balancer. |

### Entry point

| # | Criterion |
|---|---|
| E1 | An Application Load Balancer that is **internal by default**. An internet-facing one is the bank's decision (open question). |
| E2 | HTTPS only, with a TLS 1.2+ security policy; plain HTTP is not served, not even as a redirect. |
| E3 | `drop_invalid_header_fields = true`. |
| E4 | `idle_timeout` is at least the gateway's longest route timeout: **900 s** today (the longest `response-timeout` in `gateway-service/src/main/resources/application.yml`). |
| E5 | WAF v2 in front of the ALB, with managed rule groups. `SizeRestrictions_BODY` is set to **count**, not block: the gateway's own 413 `PAYLOAD_TOO_LARGE` (Theme L) is the limit of record, and a WAF block would hide its plain-language refusal. Add a rate-based rule and WAF logging. |
| E6 | The gateway runs `HELIX_AUTH_MODE=ENFORCED`, with a secret of at least 32 characters that is not the shipped development secret; the gateway refuses to boot otherwise (`GATEWAY_SECRET_FENCE`). |

### Data

| # | Criterion |
|---|---|
| D1 | RDS for PostgreSQL 16, **Multi-AZ**, storage encrypted with KMS, deletion protection on, **35-day automated backups**, not publicly accessible. |
| D2 | A parameter group with `rds.force_ssl = 1`. |
| D3 | The `helix` database is created with **C collation**, one schema per service (`limits` for limit-service). This is a documented setup step, as in `docs/DEPLOYMENT-HA-DR.md` §2. Services run `HELIX_DB=postgres`, with `HELIX_DB_URL` naming the cluster endpoint. |
| D4 | The document store is S3 (`helix.dms.store=s3`). The bucket is versioned, with SSE-KMS, all four public-access blocks on, a bucket policy that refuses non-TLS requests and any request not from the VPC endpoint, and **no expiration rule**. Retention is G3's governed sweep, never a bucket lifecycle. |
| D5 | Each built-in module (FinExtract, AI CAM, Auto-scoring) runs at **exactly one task** on EFS, with deployment maximum 100 % and minimum 0 %. Two writers then never share one SQLite file, even during a deploy. Its RTO / RPO are **Not stated** until measured (`docs/DEPLOYMENT-HA-DR.md` §8). |

### Services

| # | Criterion |
|---|---|
| S1 | Every Java service runs **2 or more tasks** across the AZs, on the PostgreSQL profile. A deployment of one instance must not depend on in-JVM state (`docs/DEPLOYMENT-HA-DR.md` §4 lists what makes this safe). |
| S2 | Every image is referenced **by digest**, never by tag. Provider versions are pinned exactly, as `scripts/check_pinned_supply_chain.py` requires. |
| S3 | Secrets (database password, gateway secret, S3 keys, tokenisation key) are only in the task definition's `secrets` (Secrets Manager). No secret-shaped name appears under `environment`. |
| S4 | The rendered task environment passes `python3 scripts/airgap_check.py --env-file <rendered> --internal-hosts <S3, RDS, Service Connect hosts>`: every egress list is loopback or internal, and every connector base URL is empty or internal. |
| S5 | No Prometheus endpoint is exposed (`MetricsScrapeListener` stays off, or bound to loopback for a sidecar). No test-only switch is set: `HELIX_LLM_CASSETTE_ENABLED`, `HELIX_ORIGINATION_STATUS_PATCH_MODE=ADMIN`, `helix.auto-decision.control.test-fault-enabled`, `helix.sharia.opinion-test-pause-enabled` (`HELIX_SHARIA_OPINION_TEST_PAUSE_ENABLED`), `HELIX_AUTH_ALLOW_DEV_SECRET`. |
| S6 | Health checks use `/<route>/actuator/health`, the only actuator path that is open. |

## 3. Known gaps

- **S3 credentials.** `helix-common` `S3DocumentStore` signs requests with static keys
  (`helix.dms.s3.access-key` / `secret-key`) and has no ECS task-role support. A deployment therefore keeps the keys
  in Secrets Manager (criterion S3). Task-role credentials are a week-4 open question.
- **Template validation.** No `terraform validate` runs in this environment (no binary). CI with a pinned Terraform
  is an open question.
- **Caches are per instance** (`docs/DEPLOYMENT-HA-DR.md` §8): after a governed change, call every task's
  `…/cache/invalidate`, or accept the TTL.
- **Sharia review concurrency on PostgreSQL** (Theme T): the round is protected by `ClusterLock` + `KeyedLock` + a
  unique index on both migration lines. Only the SQLite proof exists this week (`e2e_islamic_finance`); the
  two-instance proof in `e2e_postgres_profile` is week 4.
