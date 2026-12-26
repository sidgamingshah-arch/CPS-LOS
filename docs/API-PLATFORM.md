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

Before all of them, `PathNormalFormFilter` (a WebFilter at the highest precedence, so it runs before every handler mapping, the route lookup included,
and before every global filter, in every posture) refuses with **400** `{"code":"PATH_NOT_NORMAL"}` and one plain sentence any
raw path that is not in normal form: an empty segment, a `.` / `..` segment, a percent-encoded `/`, `\` or `.` at any depth
(`%2F`, `%252F`, …), a backslash, or a `;` parameter on a module route. It applies on every module route and every route
with a `-blocked` twin (as shipped `/config`, `/finextract`, `/aicam`, `/autoscoring`, read from the route table and logged
at startup), because a literal `-blocked` predicate matches only the normal form while the module behind it decodes
whatever it is sent (review 2026-12-23, `e2e_gateway_path_normal_form`). A route is a module route when its id ends
`-module` (or contains `-module-`) or it strips `X-CPS-Roles`, and a blocked twin when its id ends `-blocked` or it
answers a `SetStatus` itself; either signal is enough, and the gateway's `PathNormalFormScopeTest` fails the CI build on a
shipped route that carries one without the other, or that forwards to an upstream other than the nine Java services
without being a module route. Only routes bound from the gateway's configuration are read (nothing else ships a route). It is counted with route `none`. Other routes reach Java services:
`StripPrefix` collapses an empty segment there and the service's own firewall refuses the encoded and dot spellings, so
their existing answers are unchanged. The refusal is written before CORS processing, so a cross-origin browser sees it
as a CORS failure rather than the sentence; no path the UI builds is ever refused.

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
  strips the client `X-Actor` before this filter, so every caller is keyed on its address (`ClientAddress`, next
  bullet). Without `helix.gateway.trusted-proxies` that is the socket peer: behind one load balancer, all users share
  one bucket per route, so for that case only raise the limits for those modes or rely on the load balancer's own
  limiting. With the balancer's subnets listed (the AWS reference lists them) it is each caller's own client address.
- **A forwarded header is trusted only from a listed proxy, one hop** (Theme S, F3; gateway `ClientAddress`). By
  default (`helix.gateway.trusted-proxies` / `HELIX_GATEWAY_TRUSTED_PROXIES` empty) no forwarded header is trusted: an
  unauthenticated request (login, `/auth/mode`) is keyed on the socket address, and behind a load balancer every such
  caller shares the balancer's bucket. Listing the balancer's subnets (comma-separated CIDRs) makes the client address
  the LAST `X-Forwarded-For` entry when the socket peer is inside one of them — the entry that balancer appended —
  and only when it is an IPv4 / IPv6 literal (never a name, never a DNS lookup); a caller's own entries to its left
  are ignored, and a peer outside the list is its own address. That one answer is the `X-Helix-Client-Address` the
  sign-in log and config's per-address throttle read, the logout record and the address-keyed rate bucket. A `/0` or
  a malformed CIDR refuses to boot (`GATEWAY_TRUSTED_PROXIES_INVALID`). The gateway still strips a caller's
  `X-Helix-Client-*`. Keep `SERVER_FORWARD_HEADERS_STRATEGY=NONE` (the AWS reference sets it) so the platform's own
  forwarded-header handling never rewrites the socket peer first.
- **Size:** a declared `Content-Length` over the limit, or a chunked body once its bytes pass it, is **413**
  `{"code":"PAYLOAD_TOO_LARGE","message":"Request body … is larger than the N-byte limit on route …"}` before it reaches a
  service. For a chunked body the bytes up to the limit have already been streamed to the service when the 413 is
  returned; the service sees an aborted, incomplete request and stores nothing from it.
- **A `-long` route is a route id of its own.** A path moved to a `<service>-long` route
  (`docs/HTTP-CLIENT-INVENTORY.md`) leaves `<service>`'s rate bucket (a tier client's bucket is then
  `<service>-long#<tier>`) and reads `rate.routes.<service>-long` and `size.routes.<service>-long` where it read
  `<service>`'s entries; with none set it takes the global capacity, refill and `max-bytes` (a configured tier's own
  values still apply), so a deployment that sets a per-route override for `<service>` sets it for `<service>-long` as
  well. The refusal metric's `route` label is the route id too: a 429 or 413 on a moved path is counted under
  `helix_gateway_refusals_total{route="<service>-long"}`, not under `route="<service>"`: an alert or dashboard on
  `route="<service>"` must name the `-long` route as well (`route=~"<service>(-long)?"`).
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

## 6. API clients (OAuth2 client credentials, Theme R)

A third-party system (a BI tool, a downstream feed, a product processor) calls Helix as a **registered API client**,
never as a person and never under a person's name. Its principal is `apiclient.<clientId>`, of kind SERVICE, so every
person-only gate refuses it 403.

- **Registration.** An `API_CLIENT` master record keyed by the client id (`[a-z0-9][a-z0-9-]{2,47}`). It is proposed
  by one person holding ACCESS_ADMIN and approved by another (an RM is 403; the maker cannot approve). The payload:
  - `name`;
  - `owner`: the person who receives the secret;
  - `scopes`: 1 to 50;
  - `rateTier`: `RESTRICTED`, `STANDARD` or `ELEVATED`, the gateway's per-tier bucket;
  - `expiresAt`: at most 366 days ahead;
  - `purpose`.

  A new approved version replaces the scopes, and tokens minted before it are refused after the gateway's next
  refresh. `GET /config/api/api-clients` lists the registry; the secret is never in it.
- **Scopes** (helix-auth `ApiClientScopes`, one copy shared by the validator and the gateway). A scope is
  `<METHODS> <PATH>`:
  - `METHODS` is `*` or e.g. `GET|POST`; `GET` admits `HEAD`.
  - `PATH` is the gateway path `/<route>/api/<resource>/…`. The route and resource are named; `*` matches one
    segment; a last `**` matches one or more. A segment starting with `_` is never a client's.

  A scope that could reach an **internal-only** door is refused 400 at registration, and the gateway refuses the
  request again whatever a token says. These doors admit any SERVICE principal or are the platform's own plumbing:
  - sign-in and tokens, the client registry and the access report;
  - governance / RBAC controls, data protection, masters and rule packs;
  - the sweeps' run-now and the batches the platform already runs on its own schedule (MER ageing and reminders,
    rating review, the notification and lifecycle-notice sweeps);
  - the lifecycle, evidence, queue-mirror and work-queue doors, and every write to the workflow engine;
  - the auto-decision kill switch;
  - the reporting engine's raw owner reads (`/<svc>/api/report-sources/**`);
  - the service-to-service writes with no person gate (facility amend, limit re-sync and extend, limit root and
    child construction outside a deal, the monitoring sweep's collections auto-open
    `POST /decision/api/collections/*/monitoring/open`);
  - the read-cache invalidations and the schema diagnostics;
  - the built-in modules' server-to-server planes;
  - every `_test` / `_simulate` endpoint.

  The batches with no in-process schedule are **not** internal. They are "on demand (API)" (`docs/DEPLOYMENT-HA-DR.md`
  §7): the limits EOD (`POST /limits/api/limits/eod/run`), the re-KYC sweep, the initiation auto-cleanup, the covenant
  alerts send, the CAP sweep and the portfolio monitoring sweep. Under ENFORCED the bank's job scheduler runs each as
  an API client whose scope names exactly that method and path (e.g. `POST /limits/api/limits/eod/run`, tier
  `RESTRICTED`). These batches have no person or role gate, so that scope is the whole grant: give each batch its own
  client, and never a wildcard over a batch's parent.

  A write door is listed by its method, so a GET scope over its parent stays grantable. A wildcard that reaches a
  write door is refused: `POST /limits/api/limits/*` reaches `resync-facility`, so name `POST
  /limits/api/limits/utilise` instead. For the same reason `POST /limits/api/limits/build/*` is refused (it also
  matches `*/child` and `*/extend`); a build scope names the deal, `POST /limits/api/limits/build/<ref>`.
- **Roles.** A client holds no role until an `ACTOR_ROLE` record keyed `apiclient.<clientId>` grants one, under the
  same maker-checker. The scope decides which paths the gateway lets through; the role decides what the service then
  allows. Grant only the role the scopes need.
- **Secret.** Only the owner receives it: `POST /config/api/api-clients/{id}/secret`, shown once, `Cache-Control:
  no-store`; anyone else is 403. Issuing a new one retires the old secret and every token minted before it.
- **Token.** `POST /auth/token` (the gateway; form-encoded only): `grant_type=client_credentials`, with the id and
  secret as HTTP Basic or as `client_id` / `client_secret`. An optional `scope` (space-separated `METHODS:PATH`)
  narrows the token to a subset. The answer is RFC 6749 §5: `access_token`, `token_type`, `expires_in`, `scope`.
  Every credential failure is `invalid_client` 401 with the same words (the reason is recorded in the sign-in log,
  never answered); a scope not granted is `invalid_scope` 400. A token lives at most `LOGIN_POLICY.clientTokenSeconds`
  (900 s as shipped) and never past the client's expiry. Each caller address may try 20 times at once, refilled one
  every 3 s. Under `oidc` / `ldap` the endpoint answers 409: the bank's identity provider issues client tokens.
- **At the gateway**, in every posture (PERMISSIVE included), a client bearer:
  - is 401 when the client is revoked, expired, retired, or the token predates a secret rotation;
  - is 403 `SCOPE_REFUSED` on a path that is not plain, on an internal-only path ("internal to the platform") and on
    any method and path its scopes do not admit;
  - is otherwise forwarded with `X-Actor: apiclient.<clientId>` (a client-sent X-Actor is replaced) under its tier's
    rate bucket.

  A header-only `X-Actor: apiclient.*` with no token is 401.
- **Revocation.** The owner revokes with a reason (`POST /config/api/api-clients/{id}/revoke`); the client's tokens are
  401 after the gateway's next refresh, and a new token or secret is refused.
- **When the internal-only list grows.** A token request re-checks the registration's scopes. A client whose scope
  now reaches a newly internal door gets no token (`invalid_client`, recorded `REGISTRATION_UNUSABLE`) until it is
  re-registered with narrower scopes. Check the registry against the list before deploying a change to it.

### A BI connector (Power BI) under ENFORCED

With Helix's own sign-in (`helix.security.mode` `none`), `powerbi.reader` has no sign-in, so the gateway mints no
token for it; it serves only the PERMISSIVE posture. Under ENFORCED, register the connector as an API client. The full
steps are in `docs/INTEGRATIONS.md`, "Outbound read: Power BI".

1. `API_CLIENT` `<id>` with exactly `GET /portfolio/api/reports/datasets` and `GET
   /portfolio/api/reports/datasets/*/rows`, tier `STANDARD`.
2. `ACTOR_ROLE` `apiclient.<id>` with `roles: ["REPORT_READER_SERVICE"]` and `principalKind: SERVICE`. This grants the
   rows read, `BANKWIDE`. It also marks the principal read-only on every service that reads the role directory. That
   is not config-service, which has no role directory, and not the built-in modules (`/aicam`, `/finextract`,
   `/autoscoring`), which do not run the guard.
3. The owner issues the secret; the connector posts `/auth/token` per refresh and reads the rows with the bearer.

What is refused:
- **A write:** 403 `SCOPE_REFUSED` at the gateway, because the two scopes are GET only. Had a scope been widened to a
  write, a service with a role directory refuses it 403 `READ_ONLY_PRINCIPAL` through the role. On config-service
  only the `helix.reports.read-only-principals` name list applies. To cover that service too, set it to
  `powerbi.reader,system.report-reader,system.user-admin,apiclient.<id>`: the property replaces the default list, so
  keep the defaults. On the built-in modules only the GET-only scope applies.
- **Any other path:** 403 `SCOPE_REFUSED`.
- **The owners' raw source reads:** 403, as internal to the platform.
- **Without the ACTOR_ROLE record:** the rows read is 403.

Under `oidc` / `ldap` the steps above do not apply: `/auth/token` answers 409, the bank's identity provider issues the
connector's token, and the gateway forwards it without applying client scopes or the internal-only list. The token's
principal (`helix.security.principal-claim`, `preferred_username` by default, else `sub`) must then be read-only: on
`helix.reports.read-only-principals` or holding `REPORT_READER_SERVICE` in the role directory, as the seeded
`powerbi.reader` is.

`e2e_client_credentials` §11 runs this path end to end.
