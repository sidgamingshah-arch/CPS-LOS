# Helix on Kubernetes: the reference chart and its offline lint

`deploy/k8s/helix/` is a Helm chart for the same fourteen entries the AWS reference runs (`docs/DEPLOYMENT-AWS.md`):
nine Spring Boot services, the gateway, the UI and the three built-in modules. It is a **reference**, as the Terraform
tree is: the bank supplies every input that names its own estate (images, hosts, database, object store, Secrets,
network ranges, storage class), and an install without those inputs fails on the chart's schema before anything is
created.

The chart is linted offline, render-free and with no binary: `python3 scripts/check_deploy_templates.py --k8s`. This
page is that lint's criteria page. Every row of §4's tables is one check id, and every check id has one row (KL2).

## 1. Shape

| File | What it holds |
|---|---|
| `Chart.yaml` | The chart's identity: `apiVersion: v2`, `name: helix`, `type: application`, a version, an appVersion and `kubeVersion: ">=1.27.0-0"`. No dependencies. |
| `files/services.json` | The catalogue (contract `helix.deploy.k8s-services/1`): every entry's kind, port, health path, replica count, CPU, memory, pool size, calls, callers, environment and secret names; a module's `store` and `storeSize`. |
| `values.yaml` | The bank's inputs, as **strict JSON** (JSON is YAML 1.2): every one empty, so nothing about the bank is guessed, except `network.dns`, which defaults to `kubernetes.io/metadata.name: kube-system` / `k8s-app: kube-dns` (§3 step 8). |
| `values.schema.json` | JSON Schema draft-07 over the values, `additionalProperties: false` throughout; every input required and checked. |
| `templates/_helpers.tpl` | The defines every template includes: labels, image, environment, resources, security contexts, probes and the network policy rules. |
| `templates/*.yaml` | One ServiceAccount, Service and NetworkPolicy per entry; a Deployment and PodDisruptionBudget per replicated entry; a Deployment and a kept claim per module; one default-deny NetworkPolicy and one Ingress. |

**The catalogue mirrors `deploy/aws/services.json`** (KC9). Same keys, kinds, ports, health paths, replica counts, CPU,
memory, pool sizes, calls and callers, and the same environment, value for value, except a closed table of platform
differences: the document store's credentials are `static` (the task role is ECS-only) and its endpoint, bucket,
region and path style are the bank's; the database host is the bank's; the gateway trusts the ingress controller's
addresses (the controller pods' source range as the gateway pod sees it, not an external load balancer's); AI CAM trusts the pod CIDRs. Every Java entry also carries the two S3 key secrets. **Change both catalogues
together.**

**The inputs** (all required): `images` (the fourteen digests), `hosts.ui` / `hosts.api`, `ingress.className` /
`tlsSecretName` (and optional `annotations`, never a snippet), `network` (the ingress controller's namespace and pod
selectors, its proxy CIDRs, the pod CIDRs, the database and object-store CIDRs, the DNS selectors), `database.host`,
`objectStore` (an `https://` endpoint with no port, so on 443, bucket, region, path style), `secrets` (a Secret name and key for each secret
the catalogue names) and `storage.className`. An empty selector, a `/0` range and a plain-HTTP endpoint are refused.

## 2. The lint

The lint reads the chart without rendering it: no `helm`, `kubectl` or `kubeconform`, standard-library Python only.
It can be sound without a renderer because of four rules the chart keeps:

1. `values.yaml` and `files/services.json` are strict JSON, read with a JSON parser.
2. Every template is a pinned header (the catalogue read with `.Files.Get`, a `range` over its entries, at most one
   kind filter) and a pinned footer around a literal YAML skeleton whose only actions are a closed per-file set of
   value actions and `include` lines.
3. Every define in `_helpers.tpl` is pinned whole (whitespace-normalised) under the criterion it serves; a change to a
   define is a change to its pin, its row and its self-test plant together.
4. A narrow block-YAML reader reads each skeleton, every action replaced by a sentinel. It refuses anchors, aliases,
   tags, merge keys, block scalars and flow collections other than `{}` / `[]`.

So what the checks reason on (environment, ports, replicas, probes, policies) is the catalogue's, and what binds the
catalogue to the rendered manifest is the pinned skeletons and defines. **It is a drift guard, not a security
boundary.** What it cannot see: a post-renderer, a Kustomize overlay or `--set` flags applied at install, and the
cluster's own admission and defaulting. A bank that layers an overlay on the chart owns what the overlay changes.

A finding is one line, `file:line: <id> <reason>`. `--k8s --selftest` plants one failure per criterion (and one per
tightened rule) in a temporary copy and proves the lint reports exactly that criterion and nothing else; it also proves
the accepted shapes (a comment line in a template, a reordered mapping, a bumped chart version, a non-snippet ingress
annotation in a bank's values, checked against the schema) report nothing.

## 3. Bank steps

1. **Build and push the fourteen images** (the module Dockerfiles, `docker/Dockerfile.service` per service,
   `frontend/Dockerfile`) and record each digest in `images.<entry>` as `<repository>@sha256:<64 hex>`. A tag is
   refused.
2. **Build the UI image with `VITE_GATEWAY_URL=https://<api host>`.** The gateway's URL is baked into the bundle at
   build time; the chart cannot change it.
3. **Create the Secrets** before install, one per name under `secrets` (`HELIX_AUTH_SECRET`, `HELIX_DB_PASSWORD`,
   `HELIX_DMS_S3_ACCESS_KEY`, `HELIX_DMS_S3_SECRET_KEY`, `HELIX_FIELD_KEY`, `HELIX_TOKENISATION_KEY`), and name each
   Secret and key in values. The chart never creates a Secret.
4. **Create the `helix` database with C collation** before install, as on AWS (§3 of `docs/DEPLOYMENT-AWS.md`), on
   PostgreSQL 16 with `max_connections` at least KD5's floor.
5. **Choose the ingress controller and meet KE3**: TLS 1.2 or higher only, invalid headers dropped, the read timeout,
   the body size, a WAF in front, and the client address it accepted (its peer, or the address a trusted load
   balancer passed it) as the last `X-Forwarded-For` entry. Set
   `network.ingressProxyCidrs` to the controller pods' source range as the gateway pod sees it, not the external load
   balancer's range.
6. **Run a CNI that enforces NetworkPolicy. This is a MUST.** The three modules' `X-Actor` trust depends on it, and so
   does the nine Java services': they run security mode `none` and take `X-Actor` as the acting person (§5).
   Check it before the modules are installed: from a pod that is not one of a module's callers, opening that module's
   port must fail.
7. **Choose the storage class** for the module claims: `ReadWriteOnce`, on storage whose lock semantics the bank has
   verified (§5).
8. **Check `network.dns` against the cluster.** Set it to the namespace and pod labels of the cluster's DNS pods. The
   chart allows DNS egress on port 53 only, to the pods it selects (§5). Helm deep-merges the bank's `network.dns`
   into the shipped default, so to replace a default label set it to `null` (for example `"k8s-app": null`).
   Otherwise a podSelector of `app.kubernetes.io/name: coredns` is ANDed with `k8s-app: kube-dns` and matches no pod.

## 4. Criteria

### Catalogue

| # | Criterion |
|---|---|
| KC1 | The JAVA and GATEWAY entries are exactly `scripts/run-all.sh`'s `SERVICES`, with the same ports (the AWS lint's C1 on this catalogue). |
| KC2 | The entries are exactly `docker-compose.yml`'s services, each stating its kind, port, health, replica count, CPU, memory, calls, environment and secrets (C2). |
| KC3 | Each entry's `calls` equals its compose service's `*_SERVICE_URL`s, value for value (C3). |
| KC4 | A module's `callers` are exactly the other members of its compose network (C4). |
| KC5 | The gateway calls exactly the `*_SERVICE_URL`s its routes use, on the same ports (C5). |
| KC6 | Each health path is the one its image probes (C6). |
| KC7 | No secret-shaped name under `environment`; every JAVA entry lists `HELIX_DB_PASSWORD` and `HELIX_FIELD_KEY` as secrets (C7). |
| KC8 | No entry sets a test-only switch (C8). |
| KC9 | The catalogue mirrors `deploy/aws/services.json`: the same entries and fields, the same environment outside the closed difference table, the AWS secrets plus the two S3 keys on JAVA, the contract `helix.deploy.k8s-services/1`, and each module `store` its Dockerfile's VOLUME; the container resources are the `helix.resources` define (the ECS units: CPU / 1024 cores as requests, memory in MiB as request and limit). |

### Network

| # | Criterion |
|---|---|
| KN1 | NetworkPolicies mirror the compose trust: a default deny over `app.kubernetes.io/part-of: helix` with both policy types and no rule; one policy per entry admitting exactly its callers (plus the ingress controller for the gateway and the UI) on its port, and allowing egress exactly to its callees, DNS, and for JAVA only the database on 5432 and the object store on 443 from the values' CIDR lists. No other `ipBlock`, no empty peer, an empty selector or a `/0` range refused by the schema, and `0.0.0.0/0` / `::/0` nowhere in the chart. |
| KN2 | No `hostNetwork`, `hostPID`, `hostIPC` or `hostPort`; every Service is `type: ClusterIP` with one `http` port and no `externalIPs`, `externalName` or node port. |
| KN3 | Every `*_SERVICE_URL` is `http://<catalogue key>:<its port>`; none reaches the gateway or the UI, and no environment names the ingress hosts except the gateway's CORS origin. |

### Entry point

| # | Criterion |
|---|---|
| KE1 | Exactly one Ingress, `helix`, with exactly two rules: the UI host to `frontend:8080` and the API host to `gateway-service:8080`, and no `defaultBackend`. |
| KE2 | Its `tls` covers both hosts with the values' Secret, its class is the values', both required by the schema, and its annotations come only from the bank's values: `values.yaml` ships none (`ingress.annotations` is `{}`), and the schema refuses any key containing `snippet` (any case). |
| KE3 | The ingress controller refuses plain HTTP (TLS 1.2 or higher only, no redirect), drops an invalid header field, has a WAF in front of it, and reads an upstream for at least **900 s** (the gateway's longest route timeout). The controller and the WAF admit request bodies up to the gateway's largest size limit, **72 MiB** (the Auto-scoring route's; the default is 50 MiB), so nothing in front refuses a body the gateway accepts; the gateway's 413 `PAYLOAD_TOO_LARGE` is the limit of record. It passes the client address it accepted as the LAST `X-Forwarded-For` entry: it appends the client address it accepted (its peer, or the address a trusted load balancer passed it) and never forwards a client-supplied entry as the last (the gateway trusts the last entry from `{ingress_proxy_cidrs}`). The bank configures these on its controller; the lint pins both numbers to the gateway. |
| KE4 | The gateway runs `HELIX_AUTH_MODE=ENFORCED` with `HELIX_AUTH_SECRET` a secret it shares with config-service, trusts `{ingress_proxy_cidrs}` and allows the origin `https://{ui_hostname}`; every JAVA and GATEWAY entry sets `SERVER_FORWARD_HEADERS_STRATEGY=NONE` (Spring Boot otherwise trusts forwarded headers when it detects Kubernetes). |

### Data

| # | Criterion |
|---|---|
| KD1 | `database.host` has no default and is required (an install without the bank's values fails on it), and `network.databaseCidrs` is required. |
| KD2 | Every JAVA entry runs `HELIX_DB=postgres`, `HELIX_DB_URL=jdbc:postgresql://{db_host}:5432/helix?sslmode=require`, a `HELIX_DB_USER`, and `HELIX_DB_POOL_SIZE` equal to its `poolSize`. |
| KD3 | Every JAVA entry stores documents in S3 (`HELIX_DMS_STORE=s3`) with `HELIX_DMS_S3_CREDENTIALS=static`, both key secrets, the key prefix `<entry>/` and the endpoint `{object_store_endpoint}`, which the schema requires to be `https://` with no port (the store is on 443, the only port the JAVA egress rule allows it). |
| KD4 | Each module runs `replicas: 1` (a literal) with strategy `Recreate`, mounts its own `ReadWriteOnce` claim `<entry>-store` (annotated `helm.sh/resource-policy: keep`) at its catalogue store, has no PodDisruptionBudget or autoscaler, and a start-up budget of at least 600 s. The AWS catalogue's modules run one task too; were it otherwise the lint fails, since this chart models one replica and active / passive is not modelled here. |
| KD5 | The database must admit at least **297** connections: Σ over JAVA of (desiredCount + maxSurge) × (poolSize + 1), today 9 × (2 + 1) × 11, every Deployment rolling at once on a chart upgrade as the worst case. |

### Services

| # | Criterion |
|---|---|
| KS1 | Every entry but a module runs two or more replicas, `RollingUpdate` with maxSurge 1 and maxUnavailable 0, a PodDisruptionBudget of `maxUnavailable: 1`, the two pinned topology spreads (hostname, DoNotSchedule; zone, ScheduleAnyway), and a start-up budget at least compose's Java `start_period`. |
| KS2 | Every image is exactly the `helix.image` include, which requires `images.<entry>` and refuses anything but `<repository>@sha256:<64 hex>`; `imagePullPolicy: IfNotPresent`; `values.yaml`'s `images` is `{}` and the schema requires all fourteen by the digest pattern. |
| KS3 | Secrets reach a pod only by `secretKeyRef`, from the values' Secret name and key for each catalogue secret: no `kind: Secret`, no `envFrom`, no literal value for a secret-shaped name, the schema's secret names exactly the catalogue's, and the environment exactly the `helix.env` define over the catalogue, which renders each name unquoted, so every catalogue key is a Kubernetes name and every environment, call and secret name matches `[A-Z_][A-Z0-9_]*`. |
| KS4 | Each entry's rendered environment (sample values for the bank's placeholders) passes `scripts/airgap_check.py`, with the sample database host, the sample object-store host and the catalogue names as the internal hosts. |
| KS5 | The pinned pod and container security contexts (seccomp `RuntimeDefault`; not privileged, no privilege escalation, every capability dropped; the Java and UI images non-root), one container with one `http` port and a closed key set, a closed pod spec, and no metrics exposure (`HELIX_METRICS_SCRAPE_PORT`, an actuator exposure setting, a ServiceMonitor or PodMonitor). |
| KS6 | Every probe is `httpGet` on the catalogue's health path and the port `http`, carrying exactly `Host: localhost`, and that Host is in every allowed-hosts list the catalogue states (`CPS_AUTOSCORING_ALLOWED_HOSTS`); Auto-scoring answers an unlisted Host 421, so the pod would never be ready. |
| KS7 | Each module image starts under the single-writer guard (`guard_problems` passes for its Dockerfile); the pod sets no `command` or `args`; its mount is the guard's `--store`, every module data path in the catalogue lies inside it, and the guard's wait is within the module start-up budget. |
| KS8 | One ServiceAccount per entry, named by it, with `automountServiceAccountToken: false` on it and on the pod, which runs under no other account; no Role, ClusterRole or binding. |
| KS9 | Every pod sets `enableServiceLinks: false`, and no object name or catalogue key (which names every per-entry object) begins `helix-deployment-`. A Service link injects `<KEY>_SERVICE_HOST`, `<KEY>_PORT` and the like for every Service; the lint computes those names for every catalogue key and intersects them with every image's ENV and every catalogue environment and secret name. The result must equal the list here, so the hazard stays visible if links are ever turned back on. Listed collisions: `AUTOSCORING_PORT`. |

### Pins and the lint itself

| # | Criterion |
|---|---|
| KP1 | `Chart.yaml` is exactly the pinned keys with no `dependencies`; no `charts/`, `Chart.lock` or `crds/`, no CustomResourceDefinition, and no `helm.sh/hook` annotation anywhere. |
| KL1 | Exactly the chart's files under `deploy/k8s/` (no dot-file, no other file or directory), each UTF-8 with LF line ends and no control or non-ASCII whitespace character; `values.yaml` and the catalogue strict JSON; every template its pinned header and footer around the closed kinds (ServiceAccount, Service, Deployment, PersistentVolumeClaim, PodDisruptionBudget, NetworkPolicy, Ingress) at their pinned apiVersions, in the YAML subset, with only its closed actions; no `tpl`, `lookup`, `.Files` beyond the header, `.Capabilities`, `.Release` or `.Chart`; and a complete bank values file passes the schema. |
| KL2 | Every criterion id in this page's tables has a check in the lint, and every check id has a row here. |

### From the AWS criteria

Each AWS criterion and where it lives here (this table is not a criteria table: the lint reads only rows whose first
cell is a K id).

| AWS id | Here |
|---|---|
| C1–C8 | KC1–KC8, the same rules run on this catalogue. |
| N1 | No chart meaning: the cluster's network and zones are the bank's. |
| N2, N4 | KN1. |
| N3 | No chart meaning: private image, log and secret access is the cluster's. |
| N5 | KN3. |
| E1 | KE1. |
| E2 | KE2 (the certificate) and KE3 (TLS 1.2 or higher). |
| E3, E5 | Doc-pinned under KE3: the controller's duties, the body size admitted up to the gateway's largest limit among them. |
| E4 | KE3 (timeout and X-Forwarded-For). |
| E6 | KE4. |
| D1, D2, D7 | No chart meaning: the database, its parameters and the keys are the bank's (§5, "The bank's database"). |
| D3 | KD2. |
| D4 | KD3. |
| D5 | KD4. |
| D6 | KD5. |
| S1–S4, S6–S8 | KS1–KS4, KS6–KS8. |
| S5 | KS5, without `initProcessEnabled` (§5, "No init process"). |
| P1 | KP1. |
| R1 | No chart meaning: the chart replicates nothing, and KL1's closed kinds include no replicating object. |
| L1, L2 | KL1, KL2. |

## 5. Known gaps

- **The ingress controller's TLS, timeouts, header hygiene and WAF** are controller-specific. KE3 states them; the
  bank configures them, and the lint cannot see that it did.
- **The bank's database.** The chart names only its host; the database itself is the bank's to provision, and §3
  step 4's collation and connection floor are not all it needs. The AWS reference states the rest as D1, D2 and D7:
  - (D1) PostgreSQL 16 with high availability and backups, encrypted at rest, and not publicly reachable;
  - (D2) server-side TLS required (the services ask `sslmode=require`; the server must refuse a plain connection),
    `max_locks_per_transaction` at least 256 for the limit EOD batch (`docs/DEPLOYMENT-HA-DR.md` §8, "Lock granularity"; the default 64 fails
    the batch once the book has more trees than the lock table holds), and `max_connections` at least KD5's floor;
  - (D7) the bank's own keys for the database, the object store, the storage class behind the module claims and the
    image registry, and at least 90 days' retention for the database's logs and the cluster's container logs.
- **NetworkPolicy is inert without an enforcing CNI**, and the kubelet's probes rely on the CNI admitting node-local
  traffic. The consequence is serious: on Kubernetes the three modules' `X-Actor` trust rests on NetworkPolicy
  **alone**. FinExtract and Auto-scoring check no peer at all in embedded mode, and AI CAM trusts every address in
  `{pod_cidrs}` (the twin of the private subnets on AWS, not a boundary). The nine Java services are in the same position:
  no catalogue entry sets `HELIX_SECURITY_MODE`, so they run security mode `none`, whose filter chain permits every
  request and takes `X-Actor` as the acting person; the gateway's ENFORCED bearer check is not on a pod-to-pod path.
  Without enforcement any pod in the cluster can act as any person on every service, not only on the modules: decide
  a credit decision, sign a rule pack, or call a SERVICE-only door as `system.<service>`. An install on a CNI that does not enforce NetworkPolicy is unsupported, and §3's CNI
  step is a MUST.
- **DNS is assumed on port 53 at the pods `network.dns` selects** (kube-dns / CoreDNS). NetworkPolicy ports match the
  destination pod's port, so OpenShift (`dns-default` listening on 5353) and a node-local DNS cache (a link-local
  address no pod selector matches) need a chart change with its KN1 check and plant, never a values key. Without it,
  under an enforcing CNI, no service name resolves and nothing starts.
- **No egress beyond the database, the object store and DNS.** The chart ships the air-gapped default: every egress
  list loopback, every connector base URL empty. A bank that allows an internal model, OCR, scanner, data-provider,
  CBS or broker host on an egress channel also needs a NetworkPolicy egress rule for it. That is a chart change with
  its KN1 check and self-test plant, never a values key.
- **No init process.** ECS runs every container with an init as PID 1 (`initProcessEnabled`, S5); the chart has none.
  The single-writer guard execs the module's command in place, so the Auto-scoring server is PID 1, and it handles no
  SIGTERM (only an interrupt), which the kernel ignores for a namespace's init. Each Auto-scoring stop therefore waits
  the full 60 s grace period before it is killed (every upgrade under `Recreate`, every drain, every eviction), and no
  init reaps orphaned children in a module pod. FinExtract and AI CAM handle SIGTERM. The remedy is an open question
  (the lane's handoff §8).
- **The modules run as root** (their images set no user) and **`readOnlyRootFilesystem` is false** on every container
  (the images write outside their stores today).
- **The modules' RWO lock semantics are unverified on the bank's storage.** The single-writer guard's lock is a file
  lock on the claim; whether a given storage class honours it across nodes is the bank's to verify (the question
  carried from week 4 for EFS).
- **No render in CI.** The lint is render-free by design; a `helm template` / `kubeconform` run is the bank's.
- **Static S3 keys.** No workload identity (the Kubernetes twin of the task role) is modelled.
- **`sslmode=require`, not `verify-full`**, and **no TLS between pods**, as on AWS.
- **No pod debugging** is modelled: ephemeral containers are not a chart field (the analogue of ECS Exec being off).

## 6. Checks

```bash
python3 scripts/check_deploy_templates.py --k8s              # every criterion above, offline
python3 scripts/check_deploy_templates.py --k8s --selftest   # one planted failure per criterion
python3 scripts/e2e_deploy_k8s.py                            # both, as a regression suite
```

A CI job running the self-test and the lint is proposed in the lane's handoff (`docs/handoff/u5-lane-b.md` §9).
