# Response to the code & security review of 2026-12-13

Each finding was checked against the code before anything was changed. **Verdict**:
CONFIRMED (the code did what the review says), PARTLY (true in part, or true only in a
posture we do not ship to a bank), or NOT CONFIRMED. **Status**: FIXED in this change,
PLANNED (with the plan), or ACCEPTED (a deliberate design choice, with the reason).

## Security

| ID | Finding | Verdict | Status |
|---|---|---|---|
| SEC-01 | Gateway CORS: any origin, any header, with credentials | CONFIRMED (`allowedOriginPatterns: "*"` + `allowCredentials: true`) | FIXED |
| SEC-02 | X-Actor spoofing; token-less reads pass under ENFORCED; insecure defaults | CONFIRMED | FIXED (see the PERMISSIVE note) |
| SEC-03 | Compose publishes 8081-8089; AI CAM trusts every RFC 1918 range | CONFIRMED | FIXED |
| SEC-04 | `/actuator/**` open on every service | CONFIRMED (only `health,info` were exposed, but the open rule covered the whole tree) | FIXED |
| SEC-05 | Tokens in localStorage; `setItem("")`; OIDC without `finally` cleanup or nonce | CONFIRMED | `removeItem`, nonce and `finally`: FIXED. Moving the token out of localStorage: PLANNED |
| SEC-06 | CI: `-DskipTests`, workflow-service missing, unpinned actions, workflow-wide `contents: write`, no PR CI, no container hardening | CONFIRMED | FIXED, except SHA-pinning the actions: PLANNED |
| SEC-07 | Token subject not encoded; no jti / iss / aud | CONFIRMED | Encoding and repeated-claim refusal: FIXED. jti / iss / aud: PLANNED |

### What changed

- **SEC-01.** The gateway's CORS is an allowlist, `HELIX_ALLOWED_ORIGINS`. The default is loopback on
  any port, which covers the Vite dev server and the suites' private UIs. Compose sets the UI's
  published origin. Methods and headers are listed explicitly: `Authorization`, `Content-Type`,
  `Accept`, `Accept-Language`, `X-Actor` and `X-Requested-With`. `Content-Disposition` is exposed
  because the download helper reads it. `allowCredentials` is false: the UI sends its bearer in a
  header and fetches with `credentials: "omit"`, so no cookie needs to cross origins.
- **SEC-02.** `AuthGlobalFilter`:
  - Under `ENFORCED`, **every** request without a valid bearer is 401, reads included. The open set is
    login, `/auth/mode`, the probes, and the login screen's `GET /config/api/security/mode`.
  - Outside PERMISSIVE, a client `X-Actor` never reaches a service. It is stripped on the open paths,
    and in the oidc / ldap resource-server branch with or without a bearer.
  - An `ENFORCED` gateway **refuses to boot** (`GATEWAY_SECRET_FENCE`) on the shipped development
    secret or on a secret shorter than 32 characters. `helix.auth.allow-dev-secret=true` is the
    test-fixture switch. The two suites that boot a private ENFORCED gateway beside the dev stack's
    config-service set it.
  - PERMISSIVE now logs a warning at boot.
- **SEC-03.**
  - `docker-compose.yml` publishes only the gateway (8080) and the UI (5173).
    `docker-compose.debug.yml` is an opt-in override that binds the nine services to `127.0.0.1`
    for local debugging.
  - `aicam-net` has a pinned subnet (`HELIX_AICAM_SUBNET`, default `172.29.92.0/24`), and AI CAM
    trusts only loopback and that subnet.
  - Compose passes `HELIX_AUTH_MODE`, a shared `HELIX_AUTH_SECRET` (gateway and config-service) and
    `HELIX_ALLOWED_ORIGINS` through.
  - Every container runs with `no-new-privileges`.
- **SEC-04.** `HelixSecurityConfig` opens only `/actuator/health`, `/actuator/health/**` and
  `/actuator/info`.
- **SEC-05.**
  - A rejected session removes the token key; it no longer writes an empty string.
  - The OIDC flow sends a `nonce` and refuses an ID token that carries a different one.
  - The verifier, state and nonce, and the `?code=` in the address bar, are cleared in a `finally`,
    whatever the outcome.
- **SEC-06.**
  - `refresh-artifacts.yml`: the build job runs read-only and builds without `-DskipTests`. It also
    runs the migration-parity check and now publishes `workflow-service` too; so do both fetch
    scripts.
  - Only a separate publish job, which runs no repository code, holds `contents: write`.
  - New `ci.yml` runs on every PR:
    - the Maven build;
    - the migration-parity check;
    - the frontend type check;
    - the strict UI-contract lint;
    - the four self-tests;
    - the production build.
  - The service image runs as a non-root user (uid 10001).
- **SEC-07.** The token subject is form-encoded when minted and decoded when verified. A token
  carrying any claim twice is refused, in both helix-common `AuthToken` and the gateway's copy.

### What PERMISSIVE still allows, deliberately

PERMISSIVE remains the default because the demo and the ~120 e2e suites drive per-step actors
through `X-Actor`, which is how they prove maker-checker. That is the review's point: in PERMISSIVE
the caller *is* whoever it says it is. Nothing about that is hidden:
- the DEMO ENVIRONMENT notice says so;
- the RBAC posture chip shows it;
- the gateway now logs it at boot;
- the README's authentication section now states, in a table, that a bank deployment runs
  `HELIX_AUTH_MODE=ENFORCED` (or `oidc` / `ldap`).

Flipping the default would mean re-plumbing every suite onto minted tokens. That is planned as a
separate change (below), not done blind.

### Planned

1. **Default posture.** Make ENFORCED (or oidc) the shipped default, with the suites minting tokens
   through one helper in the regression driver. Until then the fence and warning stand.
2. **SEC-05 token storage.** Hold the bearer in memory plus `sessionStorage` (per tab, cleared on
   close) instead of `localStorage`. Then move to an httpOnly, SameSite=Strict session cookie issued
   by the gateway. This touches the browser suites, which seed `helix.token`.
3. **SEC-06.**
   - Pin every action to a full commit SHA. This needs the SHAs resolved against the action
     repositories, which this session cannot reach.
   - Add Dependabot for `github-actions`.
   - Give the UI image a non-root nginx (`nginx-unprivileged`, listening on 8080).
   - Add compose health checks: the Temurin JRE image has no HTTP client, so they need a tiny
     Java probe or a `wget` layer.
4. **SEC-07.** Add `jti`, `iss` and `aud` claims, checked by the gateway, with a short revocation
   list keyed by `jti` for logout. Better still, retire the home-grown HMAC token in favour of the
   oidc branch, which already validates standard JWTs.

## Engineering

| ID | Finding | Verdict | Status |
|---|---|---|---|
| ENG-01 | Nine services for one team | PARTLY — the split follows the credit lifecycle and lets the figure engines (risk, limits, portfolio) deploy and scale apart from the AI-facing ones; the cost is real | ACCEPTED, revisit at G1 HA |
| ENG-02 | SQLite workarounds (pool 1, rebuild migrations) | CONFIRMED | PLANNED: PostgreSQL profile (G1) is the bank target; SQLite stays for demo / laptop |
| ENG-03 | `RestClient` without timeouts | CONFIRMED — 134 `RestClient.builder()` sites, timeouts set in only 39 files | PLANNED |
| ENG-04 | Global `limit-ledger` "all" lock | CONFIRMED | PLANNED |
| ENG-05 | `AuthToken` duplicated in the gateway | CONFIRMED (the reactive gateway does not depend on servlet helix-common) | PLANNED |
| ENG-06 | Manual fetch state; `window.location.reload` on 401 | CONFIRMED | PLANNED |
| ENG-07 | Hand-rolled table / dialog primitives | PARTLY — they carry the governance contract (provenance, SoD reasons); a headless library would sit under them, not replace them | PLANNED |
| ENG-08 | Regex lint | CONFIRMED | PLANNED |
| ENG-09 | Lazy-chunk waterfalls | CONFIRMED | PLANNED |

### Plans

- **ENG-03.**
  - Add helix-common `HelixRestClients.builder()`, which applies a request factory with connect and
    read timeouts from `helix.http.connect-timeout` / `helix.http.read-timeout`.
  - Override per client where a call is known to be long: model calls, AI CAM narrative, FinExtract
    extraction.
  - Replace the 134 sites in one sweep, then add a CI grep that fails a bare `RestClient.builder()`.
  - Not done in this change: a blind default read timeout would cut off today's long module calls,
    and each override needs its regression run.
- **ENG-04.**
  - Partition the ledger lock by limit tree (the obligor's root) instead of one `all` key, using the
    existing `ClusterLock` namespace.
  - Keep one ordered multi-key acquisition for the cross-tree operations: EOD revaluation and
    fungibility roll-up.
  - Proof is `e2e_100_obligors` with concurrent utilisations across trees, plus
    `e2e_postgres_profile`'s concurrency drill.
- **ENG-05.**
  - Move the token codec to a dependency-free `helix-auth` module, used by both the gateway and
    helix-common.
  - Or retire it entirely (SEC-07 item 4).
- **ENG-06.** Adopt TanStack Query for reads: cache, retry, request de-duplication and the 401
  handling in one place. Replace the reload on 401 with a session-expired state that keeps the
  user's page and unsent form input. Do it screen by screen, behind the existing `api.ts` functions.
- **ENG-07.** Build `DataTable` and the dialogs on a headless library (TanStack Table, Radix Dialog)
  for keyboard handling and focus management, keeping the governance props.
- **ENG-08.** Port `ui-contract-lint` rules to an ESLint plugin over the TypeScript AST, one rule at a
  time, with the existing fixture files as its tests.
- **ENG-09.** Prefetch a workbench's tab chunks when its first tab opens. Add `modulepreload` for
  the shell's own chunks. Measure with the browser suites' timing.
