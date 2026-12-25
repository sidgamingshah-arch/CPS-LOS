# Fast build, week U5, lane b: brief

Read the U5 common brief (`docs/handoff/u5-brief-common.md`) first. Its rules bind this lane, and so do the rules it carries forward from `docs/handoff/u3-brief-common.md`. Where this brief and the common brief differ, the common brief wins; record the difference in your handoff §6.

**Lane b: a Kubernetes / Helm reference and its offline lint, and an ISO control-to-evidence map.** The lane covers:
- **A Helm chart** under `deploy/k8s/helix/` for the fourteen catalogue entries: the nine Java services, the gateway, the UI and the three built-in modules. It is the Kubernetes twin of `deploy/aws/`, and it is held to the same criteria where they have a Kubernetes meaning.
- **Its lint.** `scripts/check_deploy_templates.py --k8s` reads the chart against a new criteria page, `docs/DEPLOYMENT-K8S.md`. It does so through a new, stdlib-only reader in `scripts/_deploy_k8s_lint.py`, with a `--k8s --selftest` that plants one failure per criterion id, as the Terraform lint does.
- **The supply-chain check** extended to the chart (SEC-06: images only by digest).
- **`docs/ISO-CONTROLS.md`.** An ISO/IEC 27001:2022 and ISO/IEC 42001:2023 Annex A control-to-evidence map. Each control points to a file, suite or doc section, or reads NOT_EVIDENCED. A later tier adds a checker that keeps the map honest.
- **A CI job `deploy-helm-static`**, proposed with exact text (see Decision 13).

**How the lint reads the chart. It is render-free, stdlib-only, and needs no helm, kubectl or kubeconform binary.** The lint never evaluates a Go template, and no YAML library is vendored. Four rules make that sound:
1. **Strict JSON.** `values.yaml` is written in strict JSON syntax (JSON is YAML 1.2, so Helm reads it as written), and the deploy catalogue is a JSON file in the chart, `files/services.json`. The lint reads both with `json`.
2. **Pinned skeletons.** Every template is a pinned header and footer wrapped around a literal YAML skeleton. The header holds the `.Files.Get` of the catalogue, the `range` over its entries and the kind filter; the footer holds the matching `end`s. The skeleton's only Go-template actions are a closed, per-file set of value actions and `include` lines, each compared whole after whitespace normalisation.
3. **Pinned defines.** Every `define` in `_helpers.tpl` is pinned whole under the criterion it serves, the way the Terraform lint pins expressions (`RENDERED_ENV_HEAD` `check_deploy_templates.py:180-181`).
4. **A narrow reader.** A block-YAML reader in the module reads each skeleton, with every action replaced by a sentinel. It refuses anchors, aliases, tags, merge keys, flow collections other than `{}` / `[]`, and multi-line scalars.

So the env, ports, replicas, probes and policies the lint checks are the catalogue's, and what binds the catalogue to the rendered manifest is the pinned skeletons and defines. This is a drift guard, not a security boundary (DEPLOYMENT-AWS §2, `docs/DEPLOYMENT-AWS.md:65-70`). A real render is Tier 3 and local only, and only if a helm binary is already on the lane's machine. It is never installed, and never run in CI.

**Nothing of record moves.** The lane changes no service, no migration, no master and no image. `deploy/aws/` and the default (no-flag) run of `check_deploy_templates.py` stay byte-identical, so `e2e_deploy_templates` passes unchanged.

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u5-b-k8s-helm`, cut at `<cut>`.
- **Services:** none. The lane touches deploy, scripts and docs only.
- **Migrations:** none. The lane's block is 590–599, in each service's version form (decision `V99.8.59x`, origination `V106.59x`, counterparty `V109.59x`, portfolio `V1.59x`, config `V2.59x`, risk `V109.59x`, workflow `V1.59x`, limit `V2.59x`). It stays unused: no Flyway file on either line.
- **Seeder:** none. Config `@Order(57)` is reserved for this lane and stays unused.
- **Suites:** new stack-free `scripts/e2e_deploy_k8s.py`. CI `deploy-helm-static` runs the lint's self-test and the lint, plus the ISO checker in Tier 2.
- **Handoff:** `docs/handoff/u5-lane-b.md`.
- **Dependencies:** none on any lane.
- **Off limits:** see "Do not touch".

## What exists already

Every anchor below was measured in `product/base` at `cd91fc72`. Re-check each one verbatim at `<cut>`; line numbers move, the quoted text is the anchor.

- **The plan.** `docs/rfp/BUILD-PLAN-U1-U5.md:430` is the U5 row b: "**K8s / Helm and its lint.** The chart under `deploy/k8s/`, linted against the `DEPLOYMENT-AWS.md` criteria by `check_deploy_templates.py`. An ISO 27001 / 42001 control-to-evidence mapping doc. | deploy, scripts, docs | none | CI `deploy-helm-static` | none". The other U5 rows that touch this ground:
  - `:429` U5a: module HA, active/passive behind the F5 guard, `e2e_module_failover`.
  - `:431` U5c: perf and the Auto-scoring adapter, `perf_load_suite.py --selftest` in CI.
  - `:267` the UB15 theme row.
- **Nothing exists yet.** `deploy/` holds only `aws/`. There is no `deploy/k8s/`, no `docs/DEPLOYMENT-K8S.md` and no `docs/ISO-CONTROLS.md`.
- **The criteria page** (`docs/DEPLOYMENT-AWS.md`). The tables are C1–C8 `:108-115`, N1–N5 `:121-125`, E1–E6 `:131-136`, D1–D7 `:142-148`, S1–S8 `:154-161`, and P1 / R1 / L1 / L2 `:167-170`. The lint's philosophy is §2 `:65-70`, known gaps §4 `:210-244`, and checks §5 `:246-254` ("CI's `deploy-perf-static` job runs the self-test and the lint on every push").
  - **E4** (`:134`): `idle_timeout` at least the gateway's longest route timeout ("today **900 s**").
  - **D5** (`:146`): each module runs "**exactly one task**" with maximum 100 % and minimum 0 %.
  - **D6** (`:147`): "9 services × 2 tasks × 11 × 200 % = 396 ≤ 500".
  - **S5** (`:158`): no privilege, drop ALL, one port, no metrics.
  - **S7** (`:160`): the guard CMD and the COPY line before it.
- **The AWS lint** (`scripts/check_deploy_templates.py`, 2964 lines).
  - **Constants.** `CHECK_IDS` `:48-49`; `PLACEHOLDERS` / `SAMPLE` `:51-56`; `SECRET_SHAPE` `:57`, `SECRET_SHAPE_ALLOWED` `:58-59`, `S5_TEST_SWITCHES` `:60-62`; `ECS_START_PERIOD_CAP = 300` `:68`, `MODULE_GUARD_WAIT = 180` `:69`; `REFUSED_CHARS` `:378`.
  - **Readers.** `read_compose(text, path)` `:744` (a narrow YAML reader for compose; this lane copies its style). `class Tree` `:815`, whose `load` `:839` reads `deploy/aws` only.
  - **`check_catalogue(t)` `:966-1090`** reads the tree only through `t.f`, `t.read` and `t.services` (C1 from `run-all.sh`'s `declare -A SERVICES=(...)` `:970`, C2 from compose `:976`, then C3–C8).
  - **The guard helpers.** `MODULE_DOCKERFILES` `:1093`, `GUARD_COPY` `:1095`, `_module_cmd` `:1098`, `guard_waits` `:1110` and `guard_problems(t, dfile)` `:1121-1151`. The last needs only `t.read`, through `_module_cmd`.
  - **The template checks.** `check_template` `:1215`. E4 reads the longest gateway route `:1434-1440`. The S4 airgap block (`ac.run(env, internal)`) is `:1816-1839`, and the S5 metrics check `:1840-1844`.
  - **L1 / L2** end at `:2195-2220`, and `lint(root)` is `:2223-2227`.
  - **The self-test.** The plant helpers `_sub` `:2232`, `_cat` `:2242`, then `_add` / `_write` / `_resub` / `_all` / `_move` / `_cr_hide` / `_crlf`. `PLANTS` `:2363-2410`, `EXTRA_PLANTS` `:2413`, `ACCEPTED_PLANTS` `:2853-2861`. `selftest()` `:2864-2940` copies the paths it plants into a temporary root.
  - **`main()` `:2943-2960`.** `--selftest`, `--json` and `--root` are its only flags. It prints `check_deploy_templates: N checks, M findings`.
- **The AWS lint's suite.** `scripts/e2e_deploy_templates.py` asserts four things:
  - the `--json` ids equal the doc rows `^\|\s*([A-Z]\d+)\s*\|`;
  - the report line;
  - the self-test count, len(ids) + 1 + len(EXTRA_PLANTS) + len(ACCEPTED_PLANTS);
  - "every module runs one task".

  It is registered at `scripts/run_regression.py:295`, directly after `e2e_gateway_trusted_proxy` (`:294`) and before `e2e_cache_invalidation_bus` (`:296`). `e2e_lifecycle_rekyc` is LAST (`:338`, checked at `:384-385`).
- **The AWS catalogue** (`deploy/aws/services.json`, contract `helix.deploy.services/1` `:2`). It has fourteen entries.
  - **The nine JAVA entries** (ports 8081–8089) each have desiredCount 2, cpu 1024, memory 2048 and poolSize 10. Their env: `SERVER_FORWARD_HEADERS_STRATEGY` `NONE`, `HELIX_DB` postgres, `HELIX_DB_URL` `jdbc:postgresql://{db_endpoint}:5432/helix?sslmode=require` and the S3 store with `HELIX_DMS_S3_CREDENTIALS` `task-role` (e.g. `:31`). Their secrets: `HELIX_DB_PASSWORD` and `HELIX_FIELD_KEY`, plus `HELIX_AUTH_SECRET` on config and `HELIX_TOKENISATION_KEY` on counterparty.
  - **`gateway-service`** (`:332`) is GATEWAY 8080, with cpu 512 and memory 1024. Its env: `HELIX_AUTH_MODE` ENFORCED, origins `https://{ui_hostname}`, and `HELIX_GATEWAY_TRUSTED_PROXIES` `{alb_subnet_cidrs}` (`:358`).
  - **The modules** have desiredCount 1 and explicit `callers`: `finextract` `:364` (8091, `/health`), `aicam` `:381` (8092, `/health`, `CAM_CPS_TRUSTED_CLIENTS` `127.0.0.1/32,::1/128,{private_subnet_cidrs}` `:398`) and `autoscoring` `:402` (8093, `/api/health`).
  - **`frontend`** `:422` is UI 8080, health `/`, desiredCount 2, cpu 256, memory 512.
- **The ECS shapes** (`deploy/aws/ecs.tf`).
  - The read-only root filesystem is off under an owner question (`:38-39`).
  - There is one `http` port mapping (`:40-46`), and secrets are referenced by `valueFrom` (`:48`).
  - Capabilities drop ALL (`:49-54`).
  - The health check is startPeriod 300, interval 30, timeout 10, retries 10 (`:55-61`).
  - Modules mount `/data` (`:62`).
  - The module service is desired 1, maximum 100 / minimum 0, with grace 600 (`:176-187`).
- **The supply-chain check** (`scripts/check_pinned_supply_chain.py`, 315 lines). `DIGEST` `@sha256:[0-9a-f]{64}$` and `IMAGE_LINE` are at `:40-46`, `is_compose` at `:148-149`. `scan(root)` `:152-176` walks the tree for workflow files, Dockerfiles and compose files only; the last branch is `problems += check_compose(...)` `:174-175`. Chart YAML is not scanned today. The self-test is `:247-296`.
- **CI** (`.github/workflows/ci.yml`, 127 lines). `permissions:` is at `:11`. `deploy-perf-static` is `:31-41`, its lint step `:40-41`, then the blank line `:42` and `content-guard:` `:43`. Every checkout is `actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0` with `persist-credentials: false`. The three static jobs have `timeout-minutes: 5` (`supply-chain` `:21`, `deploy-perf-static` `:33`, `content-guard` `:45`); `backend` has 30 (`:69`) and `frontend` 20 (`:96`). The proposed job is a static job and takes 5.
- **The service-link hazard.**
  - `docs/DEPLOYMENT-DEFAULTS.md:64-70`: "A Service named `helix-deployment-<x>` would put `HELIX_DEPLOYMENT_<X>_SERVICE_HOST` into every pod … Do not name a Service `helix-deployment-*`, or set `enableServiceLinks: false` on the pods."
  - A second, concrete case: `docker/Dockerfile.autoscoring:35` sets `ENV AUTOSCORING_PORT=8093`, and its CMD (`:48`) reads `port="$AUTOSCORING_PORT"`. A Service named `autoscoring` with links on injects `AUTOSCORING_PORT=tcp://<ip>:8093`, which overrides the image ENV, so the module would not start.
- **Forwarded headers.** `docs/handoff/w4-lane-f.md:151` (follow-up 1): "Helm chart for EKS. It must set `SERVER_FORWARD_HEADERS_STRATEGY=NONE`. Spring Boot detects Kubernetes and would otherwise trust forwarded headers, bypassing `helix.gateway.trusted-proxies`. The lint needs equivalent checks for the chart." The same is at `w4-brief-f.md:334` and `:361`, and `docs/handoff/u2-lane-b.md:188-190` records the service-link hazard as docs-only.
- **Images.**
  - `docker/Dockerfile.service:25` `USER 10001`, `:26` `EXPOSE 8080`.
  - `frontend/Dockerfile:19` `USER 101`, `:20` `EXPOSE 8080`.
  - The module Dockerfiles have no `USER` (they run as root):
    - `Dockerfile.finextract` `VOLUME /data` `:39`, COPY guard `:48`, CMD `:49`;
    - `Dockerfile.autoscoring` VOLUME `:40`, COPY `:47`, CMD `:48`;
    - `Dockerfile.aicam` VOLUME `:64`, COPY `:71`, CMD `:72`.
  - Each module CMD starts `python /opt/helix/module_single_writer.py --store /data --wait-seconds 180 --`.
- **Compose.** `docker-compose.yml` sets the x-java-health start_period 300s `:41-44`. The module networks are `autoscoring-net` on config `:70` / risk `:153`, `finextract-net` on origination `:134`, `aicam-net` on decision `:184`, all three on the gateway `:298`, and the modules at `:327` / `:345` / `:360`. Networks are `:387-398`.
- **The S3 store.** `helix-common/.../dms/S3DocumentStore.java:47` is `@ConditionalOnProperty(name = "helix.dms.store", havingValue = "s3")`. Its keys (`:72-79`): `endpoint`, `region`, `bucket`, `access-key`, `secret-key`, `path-style`, `credentials` (default `static`) and `key-prefix`. The task-role source reads only the ECS container endpoint (CLAUDE.md "On AWS, the S3 credential is the task role"), so on Kubernetes the source is `static`, with the two keys as secrets.
- **The air-gap check.** `scripts/airgap_check.py` `check_dms_credentials` `:256-296`: static passes with a NOTE that the keys belong in the secret store, and task-role mixed with static fails. `run(env, internal, …)` is at `:620`.
- **AI CAM trust.** `modules/ai-cam/src/cam/common/embedded.py:231-238` `client_trusted`. The trust applies only to requests carrying X-Actor (`:250-255`), so a kubelet `httpGet` probe on `/health` is unaffected. FinExtract and Auto-scoring, in embedded mode, trust `X-Actor` / `X-CPS-Roles` with no peer check at all; on compose that is safe only because each module is alone on its internal network with its callers (`docker-compose.yml:319-360`, `:388-397`).
- **Auto-scoring refuses an unlisted Host on EVERY path, health included.** `_dispatch` runs `_check_host()` before routing (`modules/autoscoring/api/server.py:1510-1512`), and `_check_host` refuses any Host outside the allowed list with 421 `bad_host` (`:1599-1616`); `/api/health` is a public route (`:306`) but is still behind it. A kubelet `httpGet` probe sends `Host: <pod IP>:<port>` by default, so an Auto-scoring pod probed that way never becomes ready. The catalogue's `CPS_AUTOSCORING_ALLOWED_HOSTS` is `autoscoring,localhost,127.0.0.1` (`deploy/aws/services.json:417`); AWS avoids the issue because its health check runs inside the container against `127.0.0.1` (`deploy/aws/locals.tf:54-60`). FinExtract, AI CAM, the Java services and the UI (`frontend/nginx.conf:4`, `server_name _`) do not check Host.
- **Gateway timeouts.** `gateway-service/src/main/resources/application.yml:19` is the default `response-timeout: ${HELIX_GATEWAY_RESPONSE_TIMEOUT:120s}`, and the per-route `response-timeout:` lines come after it (`:68`, `:85`, …). The longest is what E4 computes.
- **Evidence sources for the ISO map** (all present at `cd91fc72`):
  - `.github/workflows/security.yml` (jobs `sast` `:27`, `dependency-audit` `:58`, `zap-baseline` `:97`; header `:1-10`);
  - `sbom/helix-ai-bom.json`, `sbom/helix-maven.cdx.json`, `sbom/helix-frontend.cdx.json`;
  - scripts: `build_sbom.py`, `dependency_audit.py`, `zap_report_gate.py`, `check_http_client_timeouts.py`, `check_migration_parity.py`, `eval_harness.py`, `airgap_check.py`, `check_client_content.py`;
  - docs: `DEPLOYMENT-HA-DR.md` (§6 Runbooks `:277`, §8 `:320`), `DEPLOYMENT-AIR-GAPPED.md`, `EVAL-HARNESS.md`, `KNOWN-DEFECTS.md`, `REVIEW-RESPONSE-2026-12-13.md`;
  - helix-common `AuditService.java`, `EncryptedStringConverter.java`, `BlindIndex.java`, `PromptFence.java`, `GovernedLlmClient.java`, and helix-auth `SessionToken.java`;
  - registered suites `e2e_login_hardening`, `e2e_auth_session`, `e2e_data_protection`, `e2e_individuals`, `e2e_postgres_profile`, `e2e_document_integrity`, `e2e_eval_harness`, `e2e_ai_telemetry`, `e2e_ai_safety_boundary`, `e2e_auto_decision_monitoring`, `e2e_airgap_check`, `e2e_gateway_path_normal_form`, `e2e_api_platform`, `e2e_masters` and `e2e_smoke`;
  - standalone harnesses, NOT registered: `e2e_flyway_migration`, `e2e_rebuild_migration`, `e2e_http_timeouts`.
- **Floors** (both Flyway lines, measured):
  - config 2.290, counterparty 109.390, decision 99.8.450, limit 2.410, origination 106.390, portfolio 1.281, risk 109.120, workflow 1.310, copilot 1.120.
  - The 590–599 block is above every one, and unused.
  - Config `@Order` values in use are 20–37, 40, 42, 43 and 60.

## Priority and cut lines

- **Tier 1 (must): items 1–9.** Items 1–8 ship together or none of them ships. A chart that its lint does not fully cover is not allowed, the rule `deploy/aws` already lives by (CLAUDE.md "a `.tf` file the lint does not cover is not allowed"). If the lint cannot be finished, cut `deploy/k8s/` and every k8s file. Item 9, the ISO doc, then ships alone.
- **Build order and a mid-session checkpoint.** Tier 1 is large (a chart, a reader, 33 checks with plants, and a 131-row map), so it is built in this order: (1) the catalogue, values and schema (item 1) with KC1–KC9; (2) the templates and the reader (items 2–3) with KL1 / KP1; (3) the remaining K checks with their plants (items 4–5), the doc's tables beside them (item 7); (4) the supply-chain hook and the suite (items 6, 8); (5) the ISO map (item 9), which shares no code with the rest. At the session's midpoint the lane records in its handoff whether steps 1–3 report 0 findings with every plant firing. If they do not, the cut rule above applies at once: the k8s files are dropped, and the rest of the session goes to the ISO map and its checker, so the week still ships one complete deliverable rather than two halves.
- **Tier 2: item 10,** the ISO checker and its CI step. If it is cut, the doc ships unchecked: its preamble says so, and `e2e_deploy_k8s` §8 is skipped with a printed NOTE.
- **Tier 3 (cut first): item 11,** a one-time local `helm lint` / `helm template`. It runs only if a helm binary is already present. Its result goes in the handoff only, never in CI or a suite.

No tier turns anything on. The chart deploys nothing by itself: an install without the bank's values fails on the schema by design. That covers the images, secrets, hosts, CIDRs, database and object store (Decision 5).

## Items

1. **The chart's frame and catalogue.** New `deploy/k8s/helix/`:
   - **`Chart.yaml`.**
     - `apiVersion: v2`, `name: helix`, `type: application`, `version: 0.1.0`, `appVersion: "0.1.0"`, `kubeVersion: ">=1.27.0-0"`, and a description line.
     - No `dependencies` key. Nothing else under the chart: no `charts/`, `Chart.lock`, `crds/`, `templates/tests/`, `NOTES.txt` or `.helmignore`.
   - **`files/services.json`** (new contract `helix.deploy.k8s-services/1`).
     - **Fields.** The same fourteen keys and the SAME field names as the AWS catalogue: `kind`, `port`, `health`, `desiredCount`, `cpu`, `memory`, `poolSize`, `calls`, `callers`, `environment`, `secrets`. That is what lets item 4 reuse `check_catalogue` unchanged.
     - **Module-only fields:** `store` (`"/data"`) and `storeSize` (a Kubernetes quantity).
     - **Values.** Copied from `deploy/aws/services.json` except a closed table of platform differences, each with its reason (KC9):
       - `HELIX_DMS_S3_CREDENTIALS` `static`. The task role is ECS-only.
       - `HELIX_DMS_S3_ENDPOINT` `{object_store_endpoint}`, `HELIX_DMS_S3_BUCKET` `{object_store_bucket}`, `HELIX_DMS_S3_REGION` `{object_store_region}` and `HELIX_DMS_S3_PATH_STYLE` `{object_store_path_style}`. The store is the bank's, possibly on-premises.
       - `HELIX_DB_URL` `jdbc:postgresql://{db_host}:5432/helix?sslmode=require`.
       - `HELIX_GATEWAY_TRUSTED_PROXIES` `{ingress_proxy_cidrs}`.
       - `HELIX_ALLOWED_ORIGINS` `https://{ui_hostname}`. Unchanged; it is listed only because its placeholder set is shared.
       - `CAM_CPS_TRUSTED_CLIENTS` `127.0.0.1/32,::1/128,{pod_cidrs}`.
       - Every JAVA entry's `secrets` gains `HELIX_DMS_S3_ACCESS_KEY` and `HELIX_DMS_S3_SECRET_KEY`.
     - **Placeholders** are the closed set `{db_host}`, `{object_store_endpoint}`, `{object_store_bucket}`, `{object_store_region}`, `{object_store_path_style}`, `{ui_hostname}`, `{api_hostname}`, `{ingress_proxy_cidrs}`, `{pod_cidrs}`. Each Service is named by its catalogue key, so every compose-shaped `http://<name>:<port>` URL resolves unchanged.
   - **`values.yaml`, strict JSON.** It holds the bank's inputs only, all empty:
     - `images {}`;
     - `hosts {ui, api}`;
     - `ingress {className, tlsSecretName, annotations {}}`;
     - `network`: `ingressController {namespaceSelector, podSelector}`, `ingressProxyCidrs`, `podCidrs`, `databaseCidrs`, `objectStoreCidrs`, and `dns {namespaceSelector, podSelector}`. The `dns` selectors default to `kubernetes.io/metadata.name: kube-system` and `k8s-app: kube-dns`, the only defaults;
     - `database {host}`;
     - `objectStore {endpoint, bucket, region, pathStyle}`;
     - `secrets {}`;
     - `storage {className}`.

     Nothing else: no env, replicas, resources or probes. Those come from the catalogue, which `--set` cannot reach (Decision 2).
   - **`values.schema.json`** (JSON Schema draft-07, which every Helm 3 schema engine reads). `additionalProperties: false` at every level, so a typo or an `extraEnv` is refused.
     - `images`: `required` is all fourteen keys, each matching `^[^@\s]+@sha256:[0-9a-f]{64}$` (the AWS S2 pattern).
     - `secrets`: `required` is the union of the catalogue's secret names, each `{secretName, key}` with Kubernetes name patterns.
     - Hosts are hostnames with `minLength 1`; the object store endpoint is `^https://`.
     - CIDR arrays have `minItems 1`. The pattern accepts prefix lengths 1–32 (v4) and 1–128 (v6) only, so every `/0` spelling is refused, not only the two literals AWS refuses (`docs/DEPLOYMENT-AWS.md` N4 and §4).
     - `ingress.annotations` maps strings to strings, and `propertyNames` refuses any key containing `snippet`, spelled as a character-class pattern (`[Ss][Nn][Ii][Pp][Pp][Ee][Tt]`) so every engine reads it the same way (Decision 14).
     - `storage.className` has `minLength 1`.
2. **Templates.** `deploy/k8s/helix/templates/`, the closed set (KL1):
   - **`_helpers.tpl`**, every define pinned whole:
     - **`helix.labels` / `helix.selectorLabels`:** `app.kubernetes.io/name: <entry>`, `app.kubernetes.io/part-of: helix`, `app.kubernetes.io/component: <kind lower-case>`.
     - **`helix.image`:** `required` on `$.Values.images.<entry>`, then `regexMatch` of the digest pattern or `fail`. This is the second layer behind the schema.
     - **`helix.env`:** renders each catalogue `environment` pair with the placeholder `replace` chain for exactly the closed set, then `calls` (the `*_SERVICE_URL`s, as `local.rendered_env` merges them on AWS), then each `secrets` name as `valueFrom.secretKeyRef {name, key}` from `$.Values.secrets.<NAME>`. It sets no literal value for a secret name.
     - **`helix.resources`:** requests `cpu` = `cpu × 1000 / 1024` m and `memory` = `<memory>Mi`; limits `memory` = the same. There is no CPU limit (Decision 17).
     - **`helix.podSecurity`:** `seccompProfile: RuntimeDefault`. For JAVA / GATEWAY / UI also `runAsNonRoot: true` with the image's user (10001 / 101). For a MODULE no user is stated, because its image runs as root (Open question 2).
     - **`helix.containerSecurity`:** `privileged: false`, `allowPrivilegeEscalation: false`, `capabilities: {drop: [ALL]}`, `readOnlyRootFilesystem: false` (carried from the AWS owner question, `ecs.tf:38-39`).
     - **`helix.probes`:** `httpGet` on the catalogue health path and the named port `http`, with `httpHeaders: [{name: Host, value: localhost}]` on every probe. Auto-scoring refuses the kubelet's default Host (the pod IP) with 421 on `/api/health` too (`server.py:1510-1512`, `:1599-1616`), and `localhost` is in its allowed list (`CPS_AUTOSCORING_ALLOWED_HOSTS`, copied from AWS); nothing else checks Host, so one uniform header keeps the define pinned whole. The readiness and liveness timings mirror `ecs.tf:55-61`: period 30, timeout 10, failure threshold 10. The `startupProbe` budget (period × failure threshold) is 300 s, or 600 s for a MODULE (`ecs.tf:187`).
     - **`helix.edges`:** the caller set of an entry, derived from every other entry's `calls` (the `local.edges` rule, `check_deploy_templates.py:118-119`). For a module, KN1 also checks that the derived set equals its catalogue `callers` (which C4 ties to the compose network).
     - **`helix.peers`:** renders a list of `podSelector` peers.
     - **`helix.ingressAnnotations`:** `toYaml` of `$.Values.ingress.annotations`, the only `toYaml` of values allowed.
   - **`serviceaccount.yaml`:** one ServiceAccount per entry, `automountServiceAccountToken: false`.
   - **`service.yaml`:** one ClusterIP Service per entry (`type: ClusterIP` literal), named by its catalogue key, with one port `http` (port = `$svc.port`, `targetPort: http`).
   - **`deployment.yaml`** (every entry but MODULE):
     - `replicas: {{ $svc.desiredCount }}`;
     - `strategy {type: RollingUpdate, rollingUpdate {maxSurge: 1, maxUnavailable: 0}}`;
     - the pod spec: `serviceAccountName`, `automountServiceAccountToken: false`, `enableServiceLinks: false`, `terminationGracePeriodSeconds: 60`, and the two topology spreads below;
     - one container: `name`, `image` (the include), `imagePullPolicy: IfNotPresent`, one port, `env`, `resources`, `securityContext` and the three probes;
     - no `command`, `args`, `lifecycle`, `envFrom`, `volumeMounts`, `initContainers` or `hostAliases`.

     The two topology spreads are `kubernetes.io/hostname` `DoNotSchedule`, and `topology.kubernetes.io/zone` `ScheduleAnyway` (Open question 6).
   - **`deployment-module.yaml`** (MODULE only):
     - `replicas: 1` (literal) and `strategy {type: Recreate}`;
     - a `store` volume from the claim `<entry>-store`, mounted at `{{ $svc.store }}`;
     - the same pod and container keys as above, except the spreads;
     - no `command` or `args`, so the image's guard CMD runs.
   - **`pvc.yaml`** (MODULE only): `<entry>-store`, `accessModes [ReadWriteOnce]`, `storageClassName` from values, size `$svc.storeSize`, and the literal annotation `helm.sh/resource-policy: keep` (Decision 8).
   - **`pdb.yaml`** (every entry but MODULE): `maxUnavailable: 1`.
   - **`networkpolicy.yaml`.**
     - **Default deny.** One `helix-default-deny` over `podSelector {matchLabels: {app.kubernetes.io/part-of: helix}}`, with `policyTypes [Ingress, Egress]` and no rules.
     - **Per entry, ingress:** from `helix.edges` on its own port. The gateway and the UI also allow the ingress controller's namespace and pod selectors from values, on their port.
     - **Per entry, egress:** to each callee on the callee's port, and DNS 53 UDP + TCP to the `dns` selectors. A JAVA entry also gets TCP 5432 to `network.databaseCidrs` and TCP 443 to `network.objectStoreCidrs`. A MODULE and the UI get DNS only.
     - There is no other `ipBlock` and no empty peer.
   - **`ingress.yaml`:** exactly one Ingress `helix`.
     - `ingressClassName` and annotations come from values.
     - `tls [{hosts: [ui, api], secretName}]`.
     - Two rules: the UI host `/` Prefix → `frontend:8080`, and the API host `/` Prefix → `gateway-service:8080`.
     - No `defaultBackend`.
   - **Template form.** Each file is the pinned header `{{- $cat := .Files.Get "files/services.json" | fromJson }}` / `{{- range $name, $svc := $cat.services }}` plus at most one kind filter, then `---`, the skeleton, and the pinned footer. Inside `range`, values are read as `$.Values…`. The Ingress and the default deny have no range.
3. **The k8s reader** (new `scripts/_deploy_k8s_lint.py`, stdlib only).
   - **`K8sTree`** carries `root`, `read()`, `f(cid, file, line, reason)` and `services` (the k8s catalogue). It is a duck-typed twin of `Tree` that `check_catalogue` and `guard_problems` accept (they use only `t.f` / `t.read` / `t.services`).
   - **Imports, read-only, from `check_deploy_templates`:** `read_compose`, `check_catalogue`, `MODULE_DOCKERFILES`, `GUARD_COPY`, `_module_cmd`, `guard_waits`, `guard_problems`, `SECRET_SHAPE`, `SECRET_SHAPE_ALLOWED`, `S5_TEST_SWITCHES`, `MODULE_GUARD_WAIT` and `REFUSED_CHARS`. Nothing in `check_deploy_templates.py` changes for this, and nothing is copied (one rule, one owner). These names are also what U5 lane a's drill and the F5 suite import (`_module_cmd`, `guard_problems`), so none is renamed.
   - **The import cycle is deliberate and side-effect free.** `main()` imports `_deploy_k8s_lint` lazily, inside `if a.k8s:`, and the module does `import check_deploy_templates` by name (never `from __main__`). Run as a script, that loads a second copy of the lint module; this is harmless because `check_deploy_templates.py` runs nothing at import (`if __name__ == "__main__": sys.exit(main())`, its last lines). The module never imports `_deploy_k8s_lint` at the top level.
   - **The reader.** Each template is read with `newline=''`; CRLF, a lone CR and the `REFUSED_CHARS` set are KL1 findings. The pinned header and footer are matched and stripped. Every remaining `{{ … }}` must be a member of that file's closed action table. A standalone `{{- include "helix.<x>" … | nindent N }}` line becomes a block sentinel, and an inline action becomes a scalar sentinel.
   - **The YAML subset** is block mappings, block sequences, plain / single / double-quoted scalars, `{}`, `[]` and `#` comments (comments are allowed in templates, never in `values.yaml`). Anything else is a KL1 finding naming the line.
   - **Defines.** The `_helpers.tpl` reader splits on `{{- define "…" -}}` … `{{- end -}}` and compares each define with the module's pinned text (whitespace-normalised), and each define name with the closed set.
4. **The K criteria checks** (in the module; one finding = `(file, line, id, reason)`, reasons plain sentences). Ids, in table order: KC1–KC9, KN1–KN3, KE1–KE4, KD1–KD5, KS1–KS9, KP1, KL1, KL2 (33).
   - **KC1–KC8.** Run `check_catalogue(K8sTree)` and relabel its findings `C<n>` → `KC<n>`, with the file `deploy/aws/services.json` → `deploy/k8s/helix/files/services.json`. Then the same run-all.sh, compose, gateway-route and Dockerfile truths hold for the k8s catalogue, with no second copy of the rules.
   - **KC9, parity with the AWS catalogue.** The same keys, kinds, ports, health paths, `desiredCount` (modules included), `cpu`, `memory`, `poolSize`, `calls` and `callers`, and the same environment keys and values except the closed difference table (item 1). The secrets are the AWS set, plus the two S3 keys on JAVA. The contract is `helix.deploy.k8s-services/1`. A module `store` equals its Dockerfile VOLUME.
   - **KN1, NetworkPolicies mirror the compose trust** (AWS N2 / N4):
     - the default deny exists over the part-of selector, with both policy types and no rules;
     - every entry has exactly one policy whose ingress peers are exactly `helix.edges`, plus the controller for the gateway and the UI;
     - egress is exactly callees + DNS, + DB 5432 and object store 443 for JAVA only;
     - the only `ipBlock`s are the three values-supplied CIDR lists, never an empty peer;
     - the text `0.0.0.0/0` or `::/0` appears nowhere in the chart.
   - **KN2.** No `hostNetwork`, `hostPID`, `hostIPC` or `hostPort`. Every Service is `type: ClusterIP` with no `externalIPs` and no `ExternalName`.
   - **KN3 (AWS N5).** Every `*_SERVICE_URL` is `http://<catalogue key>:<its port>`. None names `gateway-service` or `frontend`, and no environment names `{ui_hostname}` / `{api_hostname}` except the gateway's CORS origin.
   - **KE1 (E1).** Exactly one Ingress with exactly the two host rules to `frontend:8080` and `gateway-service:8080`, and no `defaultBackend`.
   - **KE2 (E2).** `tls` covers both hosts with `secretName` from values, `ingressClassName` comes from values, and the schema requires both.
   - **KE3 (E3 / E4 / E5, doc-pinned).** `docs/DEPLOYMENT-K8S.md` states the ingress controller's duties: refuse plain HTTP, drop invalid headers, read timeout at least N s, and a WAF in front. N must equal the longest gateway route as E4 computes it (`check_deploy_templates.py:1434-1437`), so the doc cannot drift from the gateway.
   - **KE4 (E6).**
     - The gateway entry has `HELIX_AUTH_MODE=ENFORCED`, `HELIX_AUTH_SECRET` among its secrets, and the same secret name on config-service.
     - `HELIX_GATEWAY_TRUSTED_PROXIES` is `{ingress_proxy_cidrs}`, and `HELIX_ALLOWED_ORIGINS` is `https://{ui_hostname}`.
     - Every JAVA and GATEWAY entry carries `SERVER_FORWARD_HEADERS_STRATEGY=NONE` (`w4-lane-f.md:151`).
   - **KD1.** `database.host` has no default and is required, and `network.databaseCidrs` is required. D1 / D2 / D7 have no chart meaning; the bank's database, parameters and keys are §5 gaps in `docs/DEPLOYMENT-K8S.md` (its §4 is the criteria tables).
   - **KD2 (D3).** Every JAVA entry has `HELIX_DB=postgres`, the URL above, `HELIX_DB_USER`, and `HELIX_DB_POOL_SIZE` equal to `poolSize`.
   - **KD3 (D4).** `HELIX_DMS_STORE=s3`, `HELIX_DMS_S3_CREDENTIALS=static`, both key secrets, `HELIX_DMS_S3_KEY_PREFIX` `<entry>/`, and an endpoint that is `{object_store_endpoint}` (schema `^https://`).
   - **KD4 (D5).**
     - **The template:** every module runs `replicas: 1` (a literal in the template) with `strategy Recreate`, its claim is `ReadWriteOnce` with the keep annotation, and its mount equals its Dockerfile VOLUME.
     - **No scaler:** no PodDisruptionBudget or HPA selects a module.
     - **The start-up budget** is at least 600 s.
     - **Parity:** the AWS catalogue's module `desiredCount` is 1. If it is not (no U5 lane changes it; U5 lane a's active / passive is an opt-in compose override only), KD4 fails naming "the k8s chart models one replica; active/passive is not modelled here". It never passes silently.
   - **KD5 (D6, doc-pinned).** `docs/DEPLOYMENT-K8S.md` states the database connection floor. It must equal Σ over JAVA of (desiredCount + maxSurge) × (poolSize + 1), today 9 × 3 × 11 = 297, with every chart upgrade rolling every Deployment at once as the worst case.
   - **KS1 (S1).**
     - Every non-module entry has `desiredCount ≥ 2`, `RollingUpdate` with maxSurge 1 / maxUnavailable 0, and a PDB `maxUnavailable: 1`.
     - The start-up budget is at least the compose Java start_period (`docker-compose.yml:41-44`, 300 s).
     - The two spreads are present as pinned.
   - **KS2 (S2).**
     - **The image:** every `image:` is exactly the `helix.image` include, the define is pinned, and `imagePullPolicy` is `IfNotPresent`.
     - **The values:** `values.yaml` `images` is `{}`, and the schema requires all fourteen keys with the digest pattern.
     - **The supply chain:** item 6 makes the supply-chain check enforce the same.
   - **KS3 (S3).**
     - **What the chart refuses:** no `kind: Secret` in the chart, no `envFrom`, and no `value:` for a secret-shaped name.
     - **Secret references:** every catalogue secret reaches the pod only through `secretKeyRef`.
     - **Schema and env:** the schema's required secret names equal the catalogue's union, and the rendered env is exactly `helix.env` over the catalogue.
   - **KS4 (S4).** Each entry's rendered environment, with the `SAMPLE`-style placeholder values, passes `airgap_check.run(env, internal)`. The internal hosts are the sample database host, the sample object-store host and the catalogue names, as at `check_deploy_templates.py:1816-1839`.
   - **KS5 (S5).**
     - **The security contexts:** the pinned pod and container defines.
     - **The container:** exactly one container port, named `http`, and a closed container key set.
     - **No metrics:** no `HELIX_METRICS_SCRAPE_PORT` and no `MANAGEMENT_ENDPOINTS_WEB_EXPOSURE*` (`:1840-1844`), and no ServiceMonitor / PodMonitor (closed kinds).
     - **No pod debugging:** ephemeral containers are not a chart field. That is a §5 gap of `docs/DEPLOYMENT-K8S.md`, the analogue of ECS Exec.
   - **KS6 (S6).** Every probe is `httpGet` on the catalogue health path (C6's paths) and the port `http`, and carries `httpHeaders` with exactly `Host: localhost`. The Host value must be in every MODULE entry's allowed-hosts list where the catalogue states one (`CPS_AUTOSCORING_ALLOWED_HOSTS`), so a later edit of that list cannot silently make the pod never ready.
   - **KS7 (S7).**
     - **The images:** `guard_problems` passes for each module Dockerfile.
     - **The pod:** the module container sets no `command` or `args`, its mount path equals the guard's `--store`, and no module data directory or database in the catalogue env lies outside it (the AWS S7 rule).
     - **The wait:** `guard_waits` is at most the module start-up budget.
   - **KS8 (S8).** One ServiceAccount per entry, `automountServiceAccountToken: false` on both it and the pod. No Role, ClusterRole or binding, and no `serviceAccountName` other than the entry's own.
   - **KS9 (the service-link hazard).**
     - Every pod spec carries `enableServiceLinks: false` (`DEPLOYMENT-DEFAULTS.md:64-70`; `Dockerfile.autoscoring:35`, `:48`).
     - No object name begins `helix-deployment-`.
     - **The collisions are computed and must be listed, never assumed absent.** The lint computes every variable a Service link would inject for each catalogue key `K` (upper-cased, `-` → `_`): `K_SERVICE_HOST`, `K_SERVICE_PORT`, `K_SERVICE_PORT_HTTP`, `K_PORT`, `K_PORT_<port>_TCP`, `K_PORT_<port>_TCP_PROTO`, `K_PORT_<port>_TCP_PORT` and `K_PORT_<port>_TCP_ADDR`. It intersects that set with the ENV every image sets (the `ENV` lines of the module Dockerfiles, `Dockerfile.service` and `frontend/Dockerfile`) and with every catalogue `environment` / `secrets` name. The result must equal EXACTLY the collisions named in `docs/DEPLOYMENT-K8S.md`'s KS9 row: today one, `AUTOSCORING_PORT` (`Dockerfile.autoscoring:35`, read by the CMD at `:48`). An unlisted collision, or a listed one that no longer exists, is a finding. The shipped chart therefore passes, and the hazard stays visible if a later edit turns links back on. (A rule that refused any collision outright would fail the shipped chart, since the Service must be named `autoscoring` for the callers' URLs.)
   - **KP1 (P1).** `Chart.yaml` is exactly the pinned keys, with no `dependencies`. There is no `charts/`, `Chart.lock` or `crds/`, and no `helm.sh/hook` annotation anywhere.
   - **R1** has no chart meaning and no K id: the chart replicates nothing, and its closed kinds include no replicating object. The doc's mapping table says so, and KL1's kinds back it.
   - **KL1 (L1).**
     - **Files:** exactly the files listed in items 1–2 under `deploy/k8s/`, with no dot-file and no other file or directory.
     - **Content:** each file UTF-8 with LF only, `values.yaml` and `files/services.json` strict JSON, and the closed kinds (ServiceAccount, Service, Deployment, PersistentVolumeClaim, PodDisruptionBudget, NetworkPolicy, Ingress) with their apiVersions pinned (`v1`, `apps/v1`, `policy/v1`, `networking.k8s.io/v1`).
     - **Actions:** the closed action tables. No `tpl`, `lookup`, `.Files.Glob`, `.Capabilities`, `.Release` or `.Chart` in any action, and no `.Files.Get` of any other path.
   - **KL2 (L2).** Every id in `docs/DEPLOYMENT-K8S.md`'s tables (`^\|\s*(K[A-Z]\d+)\s*\|`) has a check, and every check has a row.
5. **The `--k8s` entry and the self-test.**
   - **`check_deploy_templates.py`, two hunks in `main()`, nothing else.**
     - After `ap.add_argument("--json", action="store_true")` (`:2947`): `ap.add_argument("--k8s", action="store_true", help="lint deploy/k8s against docs/DEPLOYMENT-K8S.md instead")`.
     - After `a = ap.parse_args(argv)` (`:2949`): `if a.k8s:` → `import _deploy_k8s_lint as k8s` → `return k8s.main(a)`.
     - The `--root` line (`:2948`) stays between the two hunks.
     - The default path is untouched, and its report line and `--json` stay byte-identical.
   - **`_deploy_k8s_lint.main(a)`** honours `a.selftest`, `a.json` and `a.root`. It prints `check_deploy_templates --k8s: N checks, M findings` and returns exit 0 / 1. `--json` gives `{"checks": K_CHECK_IDS, "findings": [...]}`.
   - **The self-test** copies `deploy/k8s/`, `deploy/aws/services.json`, `scripts/run-all.sh`, `docker-compose.yml`, the gateway `application.yml`, the module Dockerfiles, `docker/Dockerfile.service`, `frontend/Dockerfile`, `docker/module_single_writer.py`, `docs/DEPLOYMENT-K8S.md` and `scripts/airgap_check.py` into a temporary root. A clean copy must report zero findings.
   - **`PLANTS`, one per id.** Each must report exactly that id. Suggested plants:

     | Id | Suggested plant |
     |---|---|
     | KC1 | a JAVA port 8081 → 8181 |
     | KC2 | drop `health` from one entry |
     | KC3 | a call URL's port |
     | KC4 | a caller added to `finextract` |
     | KC5 | the gateway's Auto-scoring URL removed |
     | KC6 | health `/actuator/info` |
     | KC7 | `HELIX_FIELD_KEY` under environment |
     | KC8 | `HELIX_ORIGINATION_STATUS_PATCH_MODE` set |
     | KC9 | frontend memory 1024 |
     | KN1 | a literal `ipBlock` 10.0.0.0/8 |
     | KN2 | `hostNetwork: true` |
     | KN3 | a URL to `gateway-service` |
     | KE1 | a `defaultBackend` |
     | KE2 | the `tls` block dropped |
     | KE3 | the doc's timeout 600 |
     | KE4 | one JAVA entry without `SERVER_FORWARD_HEADERS_STRATEGY` |
     | KD1 | a default `database.host` |
     | KD2 | pool 12 vs poolSize 10 |
     | KD3 | credentials `task-role` |
     | KD4 | a module `RollingUpdate` |
     | KD5 | the doc's figure 290 |
     | KS1 | `maxUnavailable: 1` in a strategy |
     | KS2 | `helix.image` without `regexMatch` |
     | KS3 | a `templates/secret.yaml` holding `kind: Secret` |
     | KS4 | a non-loopback `HELIX_LLM_EGRESS_ALLOWED_HOSTS` |
     | KS5 | `allowPrivilegeEscalation: true` |
     | KS6 | a probe on port 8081 by number |
     | KS7 | a module `command:` |
     | KS8 | a `kind: Role` |
     | KS9 | `enableServiceLinks` dropped from one pod spec |
     | KP1 | `dependencies:` in `Chart.yaml` |
     | KL1 | a `{{ lookup … }}` action |
     | KL2 | a doc row removed |

   - **`EXTRA_PLANTS`, second variants:**
     - KS9: a Service named `helix-deployment-x`; `AUTOSCORING_PORT` removed from the doc's KS9 row (an unlisted collision); an extra name listed there that no image sets (a stale collision).
     - KS6: the `Host` header dropped from `helix.probes`; its value changed to `autoscoring-0` (not in the allowed list).
     - KN1: `0.0.0.0/0` in a schema default, and `/00` as a prefix.
     - KS2: a tag-only default in `values.yaml` `images`.
     - KL1: a YAML comment in `values.yaml`, a lone CR, a `.helmignore`, a `templates/NOTES.txt`, and an anchor `&a`.
     - KD4: `ReadWriteMany`, and the keep annotation dropped.
     - KS3: `envFrom`.
     - KE4: `PERMISSIVE`.
     - KD4: the AWS module `desiredCount` 2 (an active / passive catalogue, which no lane ships this week).
   - **`ACCEPTED_PLANTS`, edits that must stay clean:** a `#` comment line in a template; key order swapped inside a mapping; a bumped chart `version`; an extra non-snippet `ingress.annotations` key in a bank's values (schema-level, asserted by the self-test's schema reader).
   - **The schema reader** is minimal and in the module: required lists, patterns, `additionalProperties` and `propertyNames`, enough for the KS2 / KS3 / KN1 / KD1 / KE2 checks. The self-test plants exercise it; it does not validate arbitrary JSON Schema.
   - **AWS plants never run the k8s lint, and k8s plants never run the AWS lint** (they share sources such as compose and `run-all.sh`, so one plant would otherwise fire twice).
6. **The supply-chain hook** (`scripts/check_pinned_supply_chain.py`, additive).
   - **`is_chart_file(path, root)`**, after `is_compose` (`:148-149`): true for any file under `deploy/k8s/`.
   - **`check_chart(rel, text)`:**
     - in a template, any `image:` line must be exactly the `helix.image` include form;
     - in `values*.json` / `values.yaml` (JSON), every `images` value, if any, must be a digest;
     - any literal `@sha256:` reference elsewhere must match `DIGEST`.
   - **`scan`:** one `elif is_chart_file(...)` branch directly after the compose branch (`:174-175`).
   - **Fixtures:** `GOOD_CHART_TEMPLATE`, plus `BAD_CHART` entries for a tag image, a `latest` image and a values tag. The selftest prints `chart, <case>` labels, so `e2e_deploy_k8s` §7 can see them.
   - **Unchanged:** workflow, Dockerfile and compose behaviour, and the CI `supply-chain` job.
7. **`docs/DEPLOYMENT-K8S.md`** (new, the criteria page):
   - **§1 Shape:** the files, the catalogue and its parity rule, the values inputs, and what an install without them does (fails on the schema).
   - **§2 The lint:** render-free, stdlib-only, no binaries; the four rules above; "a drift guard, not a security boundary"; what a post-renderer or Kustomize overlay can defeat.
   - **§3 Bank steps:**
     - build and push the fourteen images and record their digests;
     - create the Secrets (names / keys per `secrets`);
     - create the `helix` database with C collation before install (as AWS §3);
     - choose the ingress controller and meet KE3;
     - run a CNI that enforces NetworkPolicy (a MUST: the modules' `X-Actor` trust depends on it, §5), and check it before the modules are installed, e.g. that a pod outside a module's callers cannot open its port;
     - choose the storage class for the module claims;
     - `VITE_GATEWAY_URL` is baked into the UI image at build: build it with `https://<api host>`.
   - **§4 Criteria tables:** KC, KN, KE, KD, KS, KP, KL. Each row is the criterion in one or two sentences. A separate mapping table (not a criteria table, so KL2 does not read it) lists every AWS id → its K id or "no chart meaning" with the reason: N1, N3, D1, D2, D7, R1 (KL1's closed kinds back it), and E3 / E5 (doc-pinned under KE3).
   - **§5 Known gaps:**
     - controller-specific TLS, timeouts, header hygiene and WAF;
     - NetworkPolicy inert without an enforcing CNI, and the kubelet-probe allowance it relies on. Stated with its consequence: the three modules' `X-Actor` trust rests on NetworkPolicy ALONE on Kubernetes (FinExtract and Auto-scoring check no peer at all in embedded mode; AI CAM trusts every address in `{pod_cidrs}`), so without enforcement any pod in the cluster can act as any person on a module. The doc says an install on a CNI that does not enforce NetworkPolicy is unsupported, and §3's CNI step is a MUST, not a recommendation;
     - egress beyond the database, the object store and DNS: the chart ships none (the air-gapped default: every egress list loopback, every connector base-url empty). A bank that allows an internal model, OCR, scanner, data-provider, CBS or broker host on an egress channel also needs a NetworkPolicy egress rule for it, which is a chart change with its KN1 check and plant, never a values key;
     - modules running as root;
     - `readOnlyRootFilesystem` false;
     - RWO lock semantics unverified on the bank's storage (the EFS question carried from week 4);
     - no render in CI;
     - static S3 keys (no workload identity);
     - `sslmode=require`, not `verify-full`;
     - no TLS between pods.
   - **§6 Checks:** the CI job and the two commands.
8. **The suite and the registration.**
   - **New `scripts/e2e_deploy_k8s.py`**, stack-free, `aborted = FAIL`, sections:
     1. **The shipped chart passes.** `--k8s` exits 0 with the report line `check_deploy_templates --k8s: 33 checks, 0 findings`. The count is `len(ids)`, not a literal in the assert.
     2. **Ids both ways.** The `--k8s --json` ids equal the doc's rows, and the module's `K_CHECK_IDS`.
     3. **The self-test.** `--k8s --selftest` passes, with count = len(ids) + 1 + len(EXTRA_PLANTS) + len(ACCEPTED_PLANTS).
     4. **Catalogue facts, recomputed by the suite** (not by calling the lint):
        - fourteen entries;
        - modules `desiredCount` 1, all others ≥ 2;
        - every JAVA / GATEWAY entry `SERVER_FORWARD_HEADERS_STRATEGY` NONE;
        - an ENFORCED gateway;
        - S3 static with both key secrets;
        - parity with `deploy/aws/services.json` outside the difference table.
     5. **Independent text reads of the chart:**
        - `enableServiceLinks: false` and `automountServiceAccountToken: false` in each of the two Deployment templates;
        - the `helix.probes` define in `_helpers.tpl` carries `name: Host` with `value: localhost`, and `localhost` is in the catalogue's `CPS_AUTOSCORING_ALLOWED_HOSTS`;
        - no `kind: Secret`, `hostNetwork`, `NodePort`, `LoadBalancer`, `0.0.0.0/0` or `::/0`;
        - every `image:` the include;
        - a module template with `replicas: 1` and `Recreate`.
     6. **AWS unchanged.** `check_deploy_templates.py` with no flag exits 0 and reports `check_deploy_templates: <len(AWS ids)> checks, 0 findings`. Its `--json` checks equal `DEPLOYMENT-AWS.md`'s rows, so no K id leaks into the AWS run. The AWS `--selftest` is NOT re-run here: `e2e_deploy_templates` already runs it and checks its count, and running it twice only doubles the suite's time. This section adds one dispatch check instead: in a subprocess, `check_deploy_templates.main([])` (and `["--json"]`) runs with `_deploy_k8s_lint` never imported (`sys.modules`), so no AWS path can depend on the k8s module.
     7. **The supply chain.** `check_pinned_supply_chain.py` passes, and its `--selftest` passes with `chart,` cases present.
     8. **The ISO map** (Tier 2). `check_iso_controls.py` and its `--selftest` pass, and the doc has 93 + 38 control rows. If item 10 is cut, a printed NOTE stands in and the section is not counted.
   - **Registered after `e2e_deploy_templates`** (`run_regression.py:295`). `e2e_lifecycle_rekyc` stays LAST.
   - **The CI job, as text for handoff §9** (Decision 13):

     ```yaml
     deploy-helm-static:
       runs-on: ubuntu-latest
       timeout-minutes: 5
       steps:
         - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
           with:
             persist-credentials: false
         - name: Kubernetes chart lint (catalogue, every DEPLOYMENT-K8S criterion; self-test first; no helm binary)
           run: python3 scripts/check_deploy_templates.py --k8s --selftest && python3 scripts/check_deploy_templates.py --k8s
         # Tier 2:
         - name: ISO 27001 / 42001 control map (self-test first)
           run: python3 scripts/check_iso_controls.py --selftest && python3 scripts/check_iso_controls.py
     ```

     It is inserted as its own block between the blank line `:42` and `  content-guard:` (`:43`), indented under `jobs:` as its neighbours are, and followed by one blank line. It uses the same pinned checkout as every job, so `check_pinned_supply_chain.py` passes over it. If the chart is cut (Tier 1 cut rule), §9 proposes the job with the ISO step only and says why; if item 10 is cut too, no job is proposed.
9. **`docs/ISO-CONTROLS.md`** (new).
   - **The preamble.**
     - It is a product self-assessment of where this repository holds evidence. It is not a certification, an audit opinion or a statement of applicability.
     - Organisational, people and physical controls are largely the bank's ISMS / AIMS.
     - NOT_EVIDENCED means this repository holds nothing, not that the bank lacks the control.
     - Evidence is as of the commit the file is read at.
     - No text of either standard is reproduced: each row gives the control's id and a short label written by the lane (eight words at most).
   - **Two parts:**
     - **ISO/IEC 27001:2022 Annex A:** 5.1–5.37, 6.1–6.8, 7.1–7.14, 8.1–8.34 (93 rows).
     - **ISO/IEC 42001:2023 Annex A:** A.2.2–A.2.4, A.3.2–A.3.3, A.4.2–A.4.6, A.5.2–A.5.5, A.6.1.2–A.6.1.3, A.6.2.2–A.6.2.8, A.7.2–A.7.6, A.8.2–A.8.5, A.9.2–A.9.4, A.10.2–A.10.4 (38 rows).
   - **Columns:** `| Control | Label | Owner | Status | Evidence | Note |`.
     - Owner is `PRODUCT`, `BANK` or `SHARED`.
     - Status is `EVIDENCED`, `PARTLY_EVIDENCED` or `NOT_EVIDENCED`.
     - Evidence is backticked tokens: a path (optionally `:line` or `§n`), a suite name `e2e_*`, or a CI job `ci:<job>`.
   - **The honesty rules** (item 10 checks them):
     - **EVIDENCED** needs at least one EXECUTABLE token: a suite registered in `run_regression.py`, a script a workflow step runs, or a workflow job. Prose-only evidence caps a row at PARTLY_EVIDENCED.
     - **NOT_EVIDENCED** cites nothing and names in its note who would hold the evidence.
     - **No inference.** A control is never marked from a feature's name; each row is checked by opening the cited file.
   - **Starting points.** The lane verifies every one when it writes the row; none is pre-decided here:
     - **Secure coding / testing** (8.25, 8.28, 8.29): `ci:sast`, `ci:zap-baseline` (`.github/workflows/security.yml`), the UI contract lint.
     - **Vulnerabilities / supply chain** (8.8, 5.21): `ci:dependency-audit`, `ci:supply-chain`, `scripts/check_pinned_supply_chain.py`, `sbom/`.
     - **Access, authentication, privileged access** (5.15, 5.17, 5.18, 8.2, 8.5): `e2e_login_hardening`, `e2e_auth_session`, `e2e_client_credentials`, `helix-auth/.../SessionToken.java`, the fail-closed RBAC.
     - **Segregation of duties** (5.3): the maker-checker suites (`e2e_masters` and others).
     - **Logging / monitoring** (8.15, 8.16): `AuditService.java`, `e2e_api_platform`.
     - **Cryptography** (8.24): `EncryptedStringConverter.java`, `BlindIndex.java`, `e2e_individuals`.
     - **PII** (5.34, 8.11, 8.10): `e2e_data_protection`.
     - **Malware** (8.7): `e2e_document_integrity`.
     - **Network / segregation** (8.20, 8.22): the AWS and k8s lints (the AWS lint and `e2e_gateway_module_trust` only, if the chart is cut). A NetworkPolicy the CNI may not enforce caps the k8s part at PARTLY_EVIDENCED in its note.
     - **Change management / configuration** (8.32, 8.9): `scripts/check_migration_parity.py`, dual-signed rule packs.
     - **Continuity / backup / redundancy** (5.30, 8.13, 8.14): `docs/DEPLOYMENT-HA-DR.md` §6, `e2e_postgres_profile`.
     - **Web filtering / egress** (8.23): `e2e_airgap_check`.
     - **Physical (7.x) and people (6.x):** BANK, NOT_EVIDENCED.
     - **42001:**
       - A.4.2–A.4.4: `sbom/helix-ai-bom.json`, `scripts/build_sbom.py`.
       - A.6.2.4 (verification / validation): `scripts/eval_harness.py`, `e2e_eval_harness`, `docs/EVAL-HARNESS.md`.
       - A.6.2.6 / A.6.2.8 (operation, event logs): `e2e_ai_telemetry`, `e2e_auto_decision_monitoring`.
       - A.9.x (responsible / intended use): the advisory invariant in `e2e_smoke`, `e2e_ai_safety_boundary`, `PromptFence.java`.
       - A.10.3 (suppliers): the egress allowlist in `GovernedLlmClient.java`, `e2e_ai_safety_boundary`.
       - A.2.x (AI policy), A.3.3 (reporting concerns) and A.5.x (impact assessment): expect BANK / NOT_EVIDENCED or PARTLY_EVIDENCED. Neither model-risk preview (calibration, auto-decision) is an AI system impact assessment; say so in the note.
   - **Scope.** The rows describe the tree at `<cut>`. In-flight lanes (U4 d's user administration, U4 f's prompt-safety depth, U5 a's module failover) are added by the integrator after their merge; handoff §9 lists the rows they would touch.
10. **The ISO checker** (Tier 2; new `scripts/check_iso_controls.py`, stdlib only).
    - **It reads** the two parts' tables and checks:
      - the id set of each part, compared EXACTLY with the pinned sets above, with no duplicates and in order;
      - owner and status in their vocabularies;
      - each path token exists, and its `:line` is no greater than the file's length;
      - each `e2e_*` token has `scripts/<name>.py`;
      - each `ci:<job>` is a job in `.github/workflows/*.yml`;
      - each EVIDENCED row carries an executable token: a suite in `run_regression.py`'s `SUITES` / `LANE_SUITES`, a `scripts/<x>.py` named in a workflow `run:` line, or a job;
      - a NOT_EVIDENCED row cites nothing;
      - the label is at most eight words.
    - **`--selftest`** plants each failure in an in-memory copy: a missing id, an extra id, a duplicate, a bad status, a bad owner, EVIDENCED with doc-only evidence, a missing path, a line past the end of the file, an unknown suite, an unknown job, NOT_EVIDENCED with evidence, and a long label. Each must be reported. The clean doc passes.
    - **Its CI step** is the second step of the job in item 8.
11. **A local render** (Tier 3). Only if `helm` is already on the lane's PATH. Never install it, and never use the network for it.
    - **Run:** `helm lint` and `helm template` against a SCRATCH values file outside the repo, with fake digests and sample hosts.
    - **Assert:** the render succeeds; the schema refuses an empty values file, a tag image and a `/0` CIDR; every rendered pod spec has `enableServiceLinks: false`; every rendered probe carries `httpHeaders` `Host: localhost`.
    - **Record:** the exact commands and the Helm version in handoff §3. Commit nothing from this item.
    - **If helm is absent:** record "render NOT RUN" and the residual risk (the analogue of "terraform validate passed locally"): a skeleton the reader accepts may still be a template Helm refuses.

## Decisions taken (conservative defaults)

1. **The lint is render-free, stdlib-only, with no vendored YAML library and no binaries** in CI or the suites. A render is local, one time, and only with a helm binary already present (item 11).
2. **Values cannot reach the runtime shape.** `values.yaml` is strict JSON and holds only the bank's inputs. Env, replicas, resources, probes and policies come from `files/services.json`, read with `.Files.Get`, so `--set` cannot change them.
3. **The k8s catalogue uses the AWS catalogue's field names and values**, with a closed, reasoned difference table (KC9), and `check_catalogue` is reused through a duck-typed tree. A change to one catalogue is a change to both, and the lint says so.
4. **The default lint path is byte-identical.** `--k8s` is a separate entry, so `e2e_deploy_templates` and the existing CI step are untouched.
5. **There are no defaults for images, secrets, hosts, CIDRs, the database or the object store.** An install without the bank's values fails on the schema, never deploys a placeholder.
6. **S3 credentials on Kubernetes are `static`, from a Secret by reference.** The store supports only `static` and the ECS task role (`S3DocumentStore.java:72-79`). Workload identity is Open question 4.
7. **The NetworkPolicy default deny is scoped to `app.kubernetes.io/part-of: helix`,** so other workloads in the namespace are not affected. It is inert without an enforcing CNI, and that is a §5 gap, not a pass.
8. **Module claims carry `helm.sh/resource-policy: keep`,** so `helm uninstall` never deletes a module store.
9. **Module pods state no user.** Their images run as root, and the chart does not pretend otherwise; JAVA, GATEWAY and UI pods run as non-root (Open question 2).
10. **The connection floor (297) and the controller timeout (E4's figure) are doc-pinned figures, not values keys.** A values key that renders into nothing would be a claim with no effect.
11. **The chart ships no NOTES.txt, hooks, tests, subcharts, CRDs, HPA, ServiceMonitor or Secret.**
12. **The ISO map is a self-assessment** with lane-written labels, no text of either standard, and an executable-evidence rule for EVIDENCED.
13. **The CI job is proposed verbatim in handoff §9, not edited by the lane,** following the week-3 rule that workflows are the integrator's (`u3-brief-common.md:58`). The U5 common brief confirms it: the integrator adds the job from §9, at the anchor in item 8, as one block.
14. **Ingress annotations are allowed from values, but any key containing `snippet` is refused by the schema.** The chart stays controller-neutral.
15. **The object store's path style is a values input** (`objectStore.pathStyle`), because an on-premises store often needs it.
16. **AI CAM's trusted clients are the pod CIDRs** (`{pod_cidrs}`), the Kubernetes twin of the private subnets on AWS. That peer check admits every pod in the cluster, so the control that actually limits AI CAM (and FinExtract and Auto-scoring, which check no peer) to its callers is the per-entry NetworkPolicy (KN1). The doc says so in §5 and does not present the CIDR list as a boundary.
17. **Requests are set and memory is limited; there is no CPU limit.** That avoids throttling a JVM at start-up, and memory = limit avoids an eviction surprise. KC9 pins the conversion from the ECS units.
18. **Zone spread is a preference (`ScheduleAnyway`) and host spread is required (`DoNotSchedule`).** A single-zone cluster still schedules, and two replicas never share a node.
19. **No CLAUDE.md, `DEPLOYMENT-AWS.md`, `DEPLOYMENT-DEFAULTS.md`, `airgap_check.py` or workflow edit by the lane.** Each is proposed in handoff §9 (below).

## Proposed text for handoff §9 (the integrator applies)

- **CLAUDE.md**, a new bullet after "**`deploy/aws` is linted offline, and a `.tf` file the lint does not cover is not allowed**":
  > **`deploy/k8s` is linted offline too, render-free and with no helm binary** (U5 lane b). `scripts/check_deploy_templates.py --k8s` reads `deploy/k8s/helix/` against `docs/DEPLOYMENT-K8S.md`. `values.yaml` and `files/services.json` are strict JSON, every template is a pinned header and footer around a literal skeleton with a closed set of actions, and every `_helpers.tpl` define is pinned whole. Every pod sets `enableServiceLinks: false` and `automountServiceAccountToken: false`; modules run one replica with `Recreate` on a kept RWO claim; images only by digest; secrets only by `secretKeyRef`; `SERVER_FORWARD_HEADERS_STRATEGY=NONE` on every JVM. The k8s catalogue mirrors `deploy/aws/services.json` (KC9): change both. A new template, kind, action or define gets its check and a selftest plant first.
- **`docs/DEPLOYMENT-AWS.md`:** one sentence at the end of §5 Checks: "The Kubernetes chart has its own criteria page, `docs/DEPLOYMENT-K8S.md`, linted by the same script with `--k8s`."
- **`docs/DEPLOYMENT-DEFAULTS.md`:** one sentence after "or set `enableServiceLinks: false` on the pods." (`:64-70`): "The Helm chart under `deploy/k8s/` sets it on every pod (KS9)."
- **`docs/DEPLOYMENT-HA-DR.md`:** no row. The chart adds no in-JVM state.
- **`scripts/airgap_check.py`:** no change. The chart adds no outbound path.
- **`.github/workflows/ci.yml`:** the job in item 8, at its anchor.
- **The ISO map after the merge:** the rows U4 d, U4 f and U5 a would move, each listed with the evidence they would add.

## Open questions

1. **The ingress controller.** Which controller does the bank run? Refusing plain HTTP, a read timeout of at least the longest route, dropping invalid headers and the WAF are its settings. The chart stays neutral and the doc states the duties (KE3).
2. **Module images run as root** (no `USER` in the three module Dockerfiles). Adding a user is an image change that no U5 lane makes (lane a adds only the new `Dockerfile.module-front`, which runs as non-root); it is an owner follow-up. Until then the module pods cannot be `runAsNonRoot`.
3. **The read-only root filesystem** stays false, carried from the AWS owner question (`ecs.tf:38-39`).
4. **S3 credentials.** Should the store gain a workload-identity source for Kubernetes? Until it does, static keys in a Secret are the only source.
5. **Module storage.** Is `ReadWriteOnce` with the guard enough, or should it be `ReadWriteOncePod` (stricter, needs CSI support)? U5 lane a's active / passive is an opt-in compose override only: `deploy/aws` and this chart stay at one replica. Modelling it here (shared RWX storage that serves POSIX locks, a second replica, the standby environment) is a follow-up; KD4 fails loudly if the AWS module count ever moves.
6. **Zone spread.** Should it be `DoNotSchedule`, matching AWS's two-AZ rule, at the cost of Pending pods on an unbalanced cluster?
7. **TLS between pods and `sslmode=verify-full`.** Both are carried from the week-4 owner questions (`w4-lane-f.md`, owner table #1 and #2).
8. **The ISO id sets.** The checker pins the published Annex A numbering of both standards. The owner confirms it against the organisation's licensed copies; the repository holds no text of either standard.
9. **The minimum Kubernetes version:** `>=1.27.0-0`, or the bank's own floor?

## Risks

- **U5 lane a (module HA) changes the guard** (`docker/module_single_writer.py`: a standby mode, its CMD contract and exit codes unchanged) and adds `docker/module_front.py`, `docker/Dockerfile.module-front` and an opt-in `docker-compose.module-ha.yml`. It edits none of `check_deploy_templates.py`, `deploy/aws/`, `docs/DEPLOYMENT-AWS.md`, `e2e_deploy_templates.py` or the module Dockerfiles. This lane's self-test copies the guard, and KS7 reads the module CMD, so the integrator merges this lane first and re-runs `e2e_deploy_k8s` and both self-tests after lane a. `Dockerfile.module-front` is not a catalogue entry; `check_pinned_supply_chain.py` scans it as every `Dockerfile.*`.
- **U5 lane c changes no deployment file and no CI step.** It leaves `deploy/aws/services.json`, `docker/Dockerfile.autoscoring`, `docker-compose.yml` and `deploy-perf-static` untouched, so KC9 and the CI anchor (after the blank line `:42`) do not move. After lanes c and d merge, KS4's `airgap_check.run` meets their new checks; both pass on the shipped defaults, and the integrator re-runs `e2e_deploy_k8s` after each.
- **The suite registration** sits after `e2e_deploy_templates` (`:295`). Another lane registering a suite there too would need ordering by the integrator.
- **The reader's subset may be narrower than what Helm accepts, never wider.** A skeleton the reader accepts but Helm rejects is possible without item 11's render. Item 11, or the bank's first `helm template`, closes it.
- **A post-renderer, Kustomize overlay or `--set` on a key the schema allows** can change what is deployed. The lint covers the chart as shipped (§2 of the doc).
- **NetworkPolicy enforcement and the kubelet-probe allowance are CNI behaviour,** stated in the doc as assumptions to verify. On Kubernetes the modules' `X-Actor` trust rests on that enforcement alone (§5, Decision 16).
- **The probe Host header is a module behaviour the chart depends on.** If Auto-scoring's allowed-hosts default or the catalogue's list changes, KS6 fails; if the module ever checked Host differently, only a render or a live install would show it (Tier 3).

## Do not touch

- **Read-only for this lane:** `deploy/aws/**`, `docs/DEPLOYMENT-AWS.md`, `scripts/e2e_deploy_templates.py`, and `scripts/check_deploy_templates.py` beyond the two `main()` hunks.
- **Images and the guard:** every Dockerfile, `docker/module_single_writer.py`, `docker/HealthProbe.java`.
- **The integrator's files:** `docker-compose*.yml`, `scripts/run-all.sh`, `stop-all.sh`, every `application.yml`, the root `pom.xml`, `.github/workflows/*` (Decision 13), `CLAUDE.md`, `docs/DEPLOYMENT-HA-DR.md`, `docs/DEPLOYMENT-DEFAULTS.md`, `scripts/airgap_check.py`.
- **Other U5 lanes' ground:** `modules/autoscoring/**`, `scripts/perf_load_suite.py` and `config/perf/**` (U5 lane c); `docker/module_single_writer.py`, `docker/module_front.py`, `docker/Dockerfile.module-front` and `docker-compose.module-ha.yml` (U5 lane a). `modules/ai-cam/**` is U4 lane f's. Lane a edits nothing under `modules/`.
- **In-flight lanes' files:**
  - U2 lane d's `config/jurisdiction-packs/IN-RBI/` and `docs/JURISDICTION-PACK-IN-RBI.md`;
  - every U3 brief and its claims (`docs/handoff/u3-brief-*.md`);
  - U4 lanes a–f: the FILING and ESIGN channels, guarantee schemes, user administration, adapters, and helix-common `llm/`.
- **Product-wide rules:** no service code, migration, master type or seeder. The FinExtract templates are untouched.
- **Naming:** no client is named in any file the lane writes. A client branch is written `client/<name>`; grep for the content guard's deny patterns before each commit.

## Checks before handoff (the lane)

1. `python3 -m py_compile scripts/_deploy_k8s_lint.py scripts/e2e_deploy_k8s.py scripts/check_iso_controls.py`.
2. `python3 scripts/check_deploy_templates.py --k8s --selftest`, `--k8s` and `--k8s --json`.
3. The default path is unchanged: `python3 scripts/check_deploy_templates.py`, `--selftest` and `--json`. Diff each output against the same command at `<cut>`; the outputs are identical.
4. `python3 scripts/e2e_deploy_templates.py` and `python3 scripts/e2e_deploy_k8s.py`.
5. `python3 scripts/check_pinned_supply_chain.py` and `--selftest`.
6. `python3 scripts/check_iso_controls.py` and `--selftest` (Tier 2).
7. The content guard, as CI's `content-guard` job runs it, and `python3 scripts/check_migration_parity.py` (unchanged).
8. **Mutation proofs.** For four K checks (KS9's computed-collision rule, KS6's probe Host rule, KD4, KE4), revert the check in a scratch copy and show that its plant then passes unreported; record this in handoff §3. No stack is needed. The full regression runs at the integrator's merge, against the reference green count the session prompt gives.

## Verification notes

Adversarial check of this brief against `cd91fc72`; every cited file:line was opened.
- **Confirmed verbatim:** `BUILD-PLAN-U1-U5.md:267`, `:429-431`; `DEPLOYMENT-AWS.md` criteria rows (`:108-115`, `:121-125`, `:131-136`, `:142-148`, `:154-161`, `:167-170`), §2 `:65-70`, §4, §5 `:246-254`; the AWS lint (`:48-69`, `:118-119`, `:180-181`, `:378`, `:744`, `:815`, `:839`, `:966-1090` reading only `t.f` / `t.read` / `t.services` with `cat_file` hard-coded so the relabel works, `:1093-1151`, `:1215`, `:1434-1440`, `:1816-1844`, `:2223-2227`, `:2232`, `:2242`, `:2363`, `:2413`, `:2853`, `:2864`, `main()` `:2943-2960` with `--root` suppressed at `:2948`); `services.json` entries and `:358`, `:398`, `:417`; `ecs.tf:38-62`, `:176-187`; `check_pinned_supply_chain.py:40-46`, `:130-149`, `:152-176`, `:247`; `ci.yml` jobs and lines `:11`, `:31-43`; `security.yml:27`, `:58`, `:97`; `DEPLOYMENT-DEFAULTS.md:64-70`; `w4-lane-f.md:151`; `Dockerfile.service:25-26`, `frontend/Dockerfile:19-20`, the module VOLUME / COPY / CMD lines; compose `:41-44`, `:70`, `:134`, `:153`, `:184`, `:298`, `:327`, `:345`, `:360`; `S3DocumentStore.java:47`, `:72-82`; `airgap_check.py:256-296`, `:620`; `embedded.py:231-238`, `:250-255`; gateway `:19`; every ISO evidence file exists, and the three standalone harnesses are indeed unregistered; the Flyway floors, the free 590-599 block and the free `@Order(57)` (in use 20-37, 40, 42, 43, 60); KD5 9 × 3 × 11 = 297; 93 + 38 ISO rows. Nothing this lane builds exists yet (no `deploy/k8s`, no `DEPLOYMENT-K8S.md`, no `ISO-CONTROLS.md`, no `--k8s`).
- **Fixed, would have failed on the shipped chart:**
  - KS9's third rule refused any Service-link name that equals an image ENV; the chart must name a Service `autoscoring` and `Dockerfile.autoscoring:35` sets `AUTOSCORING_PORT`, so "33 checks, 0 findings" was unreachable. KS9 now computes the collision set and requires it to equal the doc's listed set (today `AUTOSCORING_PORT`), with plants for an unlisted and a stale collision.
  - Auto-scoring checks Host before routing, `/api/health` included (`server.py:1510-1512`, `:1599-1616`); a kubelet `httpGet` sends the pod IP as Host and gets 421, so the Auto-scoring pod would never be ready (AWS escapes this by probing 127.0.0.1 inside the container, `locals.tf:54-60`). `helix.probes` now sends `Host: localhost`; KS6, two plants, a suite text read and the Tier 3 render assert it.
- **Fixed, wrong statements:** only the three static CI jobs have `timeout-minutes: 5` (backend 30, frontend 20); `e2e_deploy_templates` sits directly after `e2e_gateway_trusted_proxy` (`:294`), not after `e2e_deployment_defaults`; two "§4 gap" references pointed at the K8s doc's criteria section (its gaps are §5).
- **Fixed, security gaps not stated:** on Kubernetes the three modules' `X-Actor` trust rests on NetworkPolicy alone (FinExtract and Auto-scoring check no peer; AI CAM trusts all `{pod_cidrs}`). §5, §3's CNI step (now a MUST with a check), Decision 16 and the risks say so. An internal model / OCR / scanner / data / CBS / broker host needs an egress rule the chart does not ship; adding one is a chart change with its check, never a values key.
- **Fixed, suite and scope:** `e2e_deploy_k8s` §6 no longer re-runs the AWS self-test (`e2e_deploy_templates` owns it) and instead proves the AWS path never imports the k8s module; the import cycle between the lint and `_deploy_k8s_lint` is stated as lazy and side-effect free; Tier 1 gains a build order and a mid-session checkpoint that triggers the existing cut rule; the ISO row for 8.20 / 8.22 and the proposed CI job say what happens when the chart is cut.
- **Checked, no change needed:** no service, migration, seeder, master, screen or image; no figure of record is touched, so no figures-unchanged proof applies; nothing is sent to a model; workflows stay the integrator's (proposed in §9 only); lane a's registration (after `:297`) and this lane's (after `:295`) do not collide; no client name, no model identifier, and the FinExtract template line is unchanged.
- **Residual risks:** no Helm render runs in CI, so a skeleton the reader accepts may still be refused by Helm unless Tier 3 ran; NetworkPolicy enforcement is the bank's CNI; the ISO id sets need the owner's check against licensed copies; the probe Host header depends on Auto-scoring's Host rule staying as it is (KS6 catches a list change, not a behaviour change).
