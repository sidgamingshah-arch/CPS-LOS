# API platform, observability and branding (Themes L and N)

What an integrator, a platform owner and a bank's monitoring team need to know. Everything here is additive: with the
shipped settings nothing that ran before is refused, and with no BRANDING record the UI is the shipped look.

## 1. OpenAPI documents

- Every Java service publishes its OpenAPI 3 document at `/v3/api-docs` (springdoc `springdoc-openapi-starter-webmvc-api`,
  pinned `2.8.13` in the root `pom.xml`; the API-docs starter only — no Swagger UI, no web jar, nothing fetched at run
  time). Read it through the gateway: `GET /<prefix>/v3/api-docs` (`/config`, `/counterparty`, `/origination`, `/risk`,
  `/decision`, `/portfolio`, `/copilot`, `/limits`, `/workflow`).
- The document's one `server` is the gateway prefix, so a generated client calls the gateway, never a service port. The
  bearer scheme is declared (a token from `POST /config/api/auth/login` or the bank's identity provider).
- **The index:** `GET /v3/api-docs` on the gateway lists every service's document (`specUrl`, title, version, path and
  operation counts, or `UNAVAILABLE` with the reason). It is an ordinary gateway ROUTE (`id: openapi-index`), not a
  gateway controller, so every global filter runs first: under `HELIX_AUTH_MODE=ENFORCED` it needs a bearer like any
  other read, and the authentication filter's open-path list is unchanged. The index reads each document with the
  caller's own identity. A write to it is 405. It forwards the caller's bearer to each URL in
  `helix.gateway.openapi.services`, so list only the internal service addresses there (the same ones the routes use);
  it is not cached, so each read regenerates nine documents — it is meant for integrators, not for polling.
- Under the oidc / ldap profiles the services are resource servers and `/v3/api-docs` needs a credential there too
  (`HelixSecurityConfig` opens only the health / info probes).
- The Python modules (FinExtract, AI CAM, Auto-scoring) are not in the index.

## 2. Gateway limits

Two global filters of their own (`RequestSizeLimitFilter` order -90, `RateLimitFilter` order -80), both AFTER the
authentication filter (order -100), so an unauthenticated caller still gets 401 and the limits count against the
verified principal. Neither reads or changes a credential.

| Setting | Env | Shipped |
|---|---|---|
| `helix.gateway.limits.rate.enabled` | `HELIX_GATEWAY_LIMITS_RATE_ENABLED` | `true` |
| `helix.gateway.limits.rate.capacity` (burst per principal + route) | `HELIX_GATEWAY_LIMITS_RATE_CAPACITY` | `5000` |
| `helix.gateway.limits.rate.refill-per-second` | `HELIX_GATEWAY_LIMITS_RATE_REFILL_PER_SECOND` | `1000` |
| `helix.gateway.limits.rate.routes.<routeId>.capacity` / `.refill-per-second` | `SPRING_APPLICATION_JSON` | — |
| `helix.gateway.limits.size.enabled` | `HELIX_GATEWAY_LIMITS_SIZE_ENABLED` | `true` |
| `helix.gateway.limits.size.max-bytes` | `HELIX_GATEWAY_LIMITS_SIZE_MAX_BYTES` | `52428800` (50 MiB, above every Java service's 30 MB multipart ceiling and AI CAM's shipped 25 MB) |
| `helix.gateway.limits.size.routes.autoscoring-module` | `HELIX_GATEWAY_LIMITS_SIZE_AUTOSCORING_BYTES` | `75497472` (72 MiB: Auto-scoring accepts a 64 MiB document body) |
| `helix.gateway.limits.size.routes.<routeId>` | `SPRING_APPLICATION_JSON` | — |

- **Rate:** a token bucket per (principal, route id). The principal is the `X-Actor` after authentication — the token's
  subject under `ENFORCED`; under `PERMISSIVE` it is the client's own, client-asserted header, so a caller can evade it
  by changing names (the demo posture is not a security boundary) — else the caller's address. An empty bucket is
  **429** `{"code":"RATE_LIMITED","message":"Rate limit reached for principal '…' on route … Retry after N s."}` with a
  `Retry-After`. CORS preflights are never counted.
- **Bounded table.** Buckets idle 10 minutes AND refilled to capacity are swept (at most every 10 s, only once the table
  passes 10 000). At 50 000 buckets a NEW principal is counted on its caller address's bucket instead, so inventing a
  fresh `X-Actor` per request (PERMISSIVE) neither grows the table without bound nor escapes the limit past that point.
  Under PERMISSIVE the limit is advisory; under ENFORCED it is per verified subject. Under `oidc` / `ldap` the gateway
  strips the client `X-Actor` before this filter, so every caller is keyed on the socket address: behind one load
  balancer, all users share one bucket per route. Until the limiter keys on the verified token there, raise the
  limits for those modes or rely on the load balancer's own limiting.
- **No forwarded header is trusted.** An unauthenticated request (login, `/auth/mode`) is keyed on the socket address;
  behind a load balancer every such caller shares the balancer's bucket. Keep the shipped generous capacity, or limit
  login at the balancer, which sees the real client.
- **Size:** a declared `Content-Length` over the limit, or a chunked body once its bytes pass it, is **413**
  `{"code":"PAYLOAD_TOO_LARGE","message":"Request body … is larger than the N-byte limit on route …"}` before it reaches a
  service. For a chunked body the bytes up to the limit have already been streamed to the service when the 413 is
  returned; the service sees an aborted, incomplete request and stores nothing from it.
- **Per instance.** The buckets live in the gateway's memory (no Redis or other shared store). Behind a load balancer of
  N gateways a principal can reach up to N × the configured rate; a restart empties the buckets. A bank that needs one
  limit across instances puts it in front (its API manager / load balancer) or sets each instance to rate / N.
- Every refusal is counted on the gateway's registry: `helix_gateway_refusals_total{reason,route}`.

## 3. Metrics (Micrometer + Prometheus)

- Each service and the gateway carry the Prometheus registry (`micrometer-registry-prometheus`, version from the Spring
  Boot BOM) — **pull only**: nothing is pushed anywhere, so the air-gapped posture holds (`scripts/airgap_check.py`
  accepts this registry and still fails any push registry, a push gateway or
  `MANAGEMENT_PROMETHEUS_METRICS_EXPORT_PUSHGATEWAY_ENABLED=true`).
- `http.server.requests` is recorded on every service and the gateway (with a per-instance median and 95th percentile);
  the gateway also records `spring.cloud.gateway.requests` per route.
- **The actuator `prometheus` endpoint is never exposed.** The service port still exposes only `/actuator/health`,
  `/actuator/health/**` and `/actuator/info`, and the gateway routes only to that port, so no metric is reachable through
  the gateway (`/<route>/actuator/prometheus` is 404).
- **The scrape** is served by a separate internal listener (`MetricsScrapeListener`, helix-common; a copy in the
  gateway): `GET /metrics` on `HELIX_METRICS_SCRAPE_ADDRESS` (default `127.0.0.1`) and `HELIX_METRICS_SCRAPE_PORT`
  (**off** unless set). Only GET / HEAD of exactly `/metrics`; anything else 404 / 405. docker-compose publishes no
  scrape port.

### How a bank scrapes it

1. Give each process its own scrape port, e.g. gateway 9180, config 9181 … workflow 9189
   (`HELIX_METRICS_SCRAPE_PORT=918x` in EACH process's own environment). Never set one value for every JVM: only the
   first to start binds it, the others log an error and are not scrapeable.
2. Either run the Prometheus agent on the same host and keep the loopback default, or bind to the host's management
   interface (`HELIX_METRICS_SCRAPE_ADDRESS=10.20.0.15`) and allow only the Prometheus server to reach that port
   (firewall / security group / Kubernetes NetworkPolicy). Never publish it on the public or user-facing network;
   `airgap_check.py` reports a non-loopback bind as a NOTE.
3. Scrape job: `metrics_path: /metrics`, `static_configs: [{targets: ['10.20.0.15:9180', '10.20.0.15:9181', …]}]`.
   The listener has no authentication of its own: network placement is its control.

## 4. API usage view

- `GET /<prefix>/api/platform/api-usage` (every service, helix-common): that instance's requests, client (4xx) and server
  (5xx) errors and latency per endpoint (method + URI template) since it started (`IN_PROCESS_SINCE_START`).
- `GET /decision/api/platform/usage`: the aggregate across the nine services. Fail-soft: a service that cannot be read is
  `NOT_STATED` with the reason, never zero. Requests and errors add; a mean is re-weighted by requests; a percentile or a
  max is never added. The eight remote reads run at once under one 12-second deadline; a service that has not answered
  by then is `NOT_STATED` ("did not answer within 12 s").
- Both are authorised reads: a named reader (`X-Actor`, 400 otherwise) holding `api-usage-read`
  (`ProtectedAction.API_USAGE_READ`: ACCESS_ADMIN, CREDIT_ADMIN, CRO, RISK_OFFICER, COMPLIANCE; 403 otherwise; an
  `ACTION_ROLE` record may change it as data). config-service, which has no ActorDirectory, checks the same roles in
  process.
- UI: **Integrations & Outbox → API Usage** (`#/apiusage`), which also lists the OpenAPI index.

## 5. Branding (Theme N)

- One `BRANDING` master record, key `DEFAULT`, maker-checker like every master (Master Data queue; the maker cannot
  approve). Prepared on **Credit Policy & Rules Studio → Branding** (`#/branding`) with a live contrast check.
- Payload: `productName` (1–40), `tagline` (≤ 60), `palette` `{token: "#rrggbb"}`, `logo` `{dataUri, alt}`, `active`.
- `BrandingValidator` (at submit and again at approval, and on every read): brandable tokens only — `page`, `canvas`,
  `ink`, `body`, `ocean-8`, `ocean-7`, `accent-ink`, `accent-quiet`, `brand-deep`, `brand-deep-line`, `hero-ink`; the
  provenance lanes (`ai`, `human`, `det` and `-soft`) are refused by name; twelve text pairs must meet WCAG AA 4.5 : 1
  (the refusal names each failing pair and its ratio); the logo is a stored PNG / JPEG data URI that decodes as its
  declared type, ≤ 8 KB, 16–256 px (SVG refused); no remote address, style reference, invisible formatting character
  (direction override, zero-width mark) or unknown field anywhere. The open read re-validates a record once per
  id + version (cached), and a record that fails is logged and not served.
- Applied by the frontend (`branding.ts`): the tokens as inline custom properties on `<html>` (they win over
  `:root[data-skin="studio"]`; `ocean-8` also drives `--ocean-6`, the primary button; `brand-deep` / `brand-deep-line` /
  `hero-ink` also drive `--surface-dark` / `--surface-dark-2` / `--on-dark-soft`), the brand mark, the sign-in page and
  the browser title.
- The sign-in page is branded BEFORE a token exists without opening a path: config-service adds a `branding` block to
  its existing open `GET /config/api/security/mode` answer, only when a validated record is ACTIVE. With none the answer
  is byte-identical to before, nothing is written to `<html>` and every name and title is the shipped one.
