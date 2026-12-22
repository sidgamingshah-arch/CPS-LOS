# Lane C handoff: API platform and observability (Theme L), branding (Theme N)

Branch `claude/bdb-w1-c-api-branding`, based on `35e0fcf`. No pull request opened and nothing merged.
The operating guide is `docs/API-PLATFORM.md`.

## 1. What is done

| Commit | What |
|---|---|
| `e1ad39f` | **Theme L, part 1:**<br>• OpenAPI on every service through springdoc (`springdoc-openapi-starter-webmvc-api`, pinned at `2.8.13` in the root pom; API docs only, no Swagger UI).<br>• A gateway OpenAPI index route at `GET /v3/api-docs`.<br>• Gateway rate limit (429) and request-size limit (413) filters.<br>• A pull-only Prometheus registry served on a separate internal scrape listener.<br>• A per-service `GET /api/platform/api-usage`. |
| `08dc21a` | **WIP commit made at the pause:**<br>• `BrandingValidator` and the pre-login branding source.<br>• The decision-service aggregator `GET /decision/api/platform/usage`. |
| `93d451b` | **Frontend:**<br>• Branding applied to the Studio `:root` tokens, the brand mark, the sign-in page and the browser title.<br>• New **Branding** and **API Usage** screens. |
| `069c89b` | • `e2e_api_platform`.<br>• `airgap_check` now accepts the pull-only Prometheus registry and still fails any push exporter.<br>• The chunked-body 413 hardened. |
| `c910fa6` | • `e2e_branding` (API).<br>• `frontend/e2e/branding_ui.mjs` (browser).<br>• Both registered in `run_regression.py`. |
| `6321221` | • `docs/API-PLATFORM.md`.<br>• Maven SBOM regenerated (it now lists springdoc and micrometer-registry-prometheus). |
| `680a8a5` | **Independent-review fixes (§3).** |
| `87947e4` | **UI contract sweep:**<br>• Nav-baseline delta (6) adds the two new screens.<br>• Branding's queue link enlarged to button size (P6). |
| this commit | This handoff. |

Hard constraints and where they stand:
- **Gateway auth classes:** `AuthGlobalFilter`, `GatewayAuthToken`, `AuthToken` and `AuthService` are untouched. The limits are separate global filters at orders -90 (size) and -80 (rate), after the auth filter at -100.
- **Open paths:** the list is not widened.
  - The OpenAPI index is an ordinary route, so under ENFORCED it needs a bearer.
  - Pre-login branding rides the existing open `GET /config/api/security/mode` answer.
- **Actuator exposure:** still `health,info` on every service. `/<route>/actuator/prometheus` is 404 through the gateway, and the scrape listener is off by default and binds loopback.
- **Lane colours:** `--ai`, `--human` and `--det` are not brandable. They are refused by name.
- **No active BRANDING record:** the `security/mode` answer has no `branding` key, nothing is written to `<html>`, and the shipped markup branch renders.
- **Migrations:** none used.
- **CI files:** `CLAUDE.md`, `.github/workflows/*` and `docs/REVIEW-RESPONSE-2026-12-13.md` are not edited.

## 2. What ran, and the results

All of it ran on a fresh stack: a new `HELIX_DATA_DIR`, `bash scripts/run-all.sh`, jars from `mvn -DskipTests clean package -Dmaven.compiler.release=21`. The release flag was passed on the command line only; the JDK here is 21. Everything below is the run after the review fixes.

| Check | Result |
|---|---|
| `scripts/e2e_api_platform.py` | 95 passed, 0 failed |
| `scripts/e2e_branding.py` with `HELIX_BRANDING_UI=1` (runs `frontend/e2e/branding_ui.mjs`) | 38 passed, 0 failed |
| `scripts/e2e_smoke.py` | 542 passed, 0 failed |
| `scripts/e2e_gateway_open_paths.py` | 69 passed, 0 failed |
| `scripts/e2e_auth.py` | 13 passed, 0 failed |
| `scripts/e2e_airgap_check.py` | 46 passed, 0 failed |
| `scripts/airgap_check.py` | exit 0 |
| `scripts/check_migration_parity.py` | OK (no migrations added) |
| `frontend/e2e/browser_smoke.mjs` against Vite | exit 0, 0 non-benign console errors |
| `frontend/e2e/ui_contract_sweep.mjs` against Vite | 0 failed |
| `npm run build` | OK |
| `ui-contract-lint --strict` on the 7 changed screens and modules | 0 violations |
| Selftests | case 268/268, work 110/110, workbench 130/130, nomenclature 14/14 |

Two of these needed fixes along the way:
- **`ui_contract_sweep`:** the first run had 4 failures.
  - Three were the sidebar baseline, which pinned 81 items while the demo, CRO and policy-officer personas now also reach `apiusage` and `branding`. Recorded as delta (6) in `e2e/fixtures/nav-baseline.json`.
  - One was a tap target: the 18-px link on Branding.
  - Both fixed, and the rerun was green.
- **Selftests:** `workbench-selftest` and `case-rules-selftest` pin the screen counts. Their expectations rose by the two screens (additive).

What did not run, and why:
- **`frontend/e2e/ui_chains.mjs` and the other browser suites:** not in the brief's list, and not run.
- **`scripts/e2e_postgres_profile.py` (about 20 minutes):** not run. No migration or entity was added; the only database read added is through the existing master engine.
- **The full `run_regression.py`:** not run end to end. The suites the brief names were run individually.
- **The OIDC / LDAP profiles:** not exercised. `/v3/api-docs` stays behind `HelixSecurityConfig` there (only health and info are open), confirmed by reading the code, not by a run.

## 3. Independent review

A code-reviewer subagent read the diff (the code only, not my conclusions). It reported no definite correctness bug, and confirmed every hard constraint above. Fixed in `680a8a5`:
- **Rate-limit table:**
  - It was unbounded, and swept on every request under PERMISSIVE when a caller invents a fresh `X-Actor` each time.
  - Now the sweep runs at most every 10 s, and evicts only buckets that are idle AND refilled.
  - At 50 000 buckets, a new principal is counted on its caller-address bucket instead.
- **Usage aggregator:** it read the services one after another (worst case more than 80 s). It now reads them in parallel under one 12-second deadline, and a late service is NOT_STATED.
- **Open `security/mode`:** it re-validated the logo on every call, and a failure was swallowed silently.
  - The verdict is now cached per record id, version and payload.
  - A record that fails validation is logged and not served.
  - A failing read is logged.
- **Invisible formatting characters:** bidi overrides and zero-width marks are now refused in text fields. `e2e_branding` asserts it.
- **Scrape listener:** a pool of two threads instead of one.
- **`charAt(0)`:** the brand-mark letter no longer splits an emoji.
- **Documented, not changed** (`docs/API-PLATFORM.md`):
  - No forwarded header is trusted, so login callers behind a load balancer share its bucket.
  - A chunked body over the limit has already streamed the bytes up to the limit to the service.
  - Each JVM needs its own scrape port.
  - The index forwards the bearer to the configured service URLs; list internal ones only. It is uncached.
  - PERMISSIVE rate limits are advisory.
- **Not fixed (cosmetic):**
  - If config's branding read fails, the shell shows the shipped look until the next good read.
  - The localStorage branding cache is not keyed per user. It holds no personal data, only the public branding.

## 4. Conservative choices taken where the plan left a choice

- **Scrape listener:** off unless `HELIX_METRICS_SCRAPE_PORT` is set, and loopback by default. A non-loopback bind is a NOTE in `airgap_check`.
- **springdoc:** the API-docs starter only. No Swagger UI and no web jar.
- **API usage reads:** a hard role gate, `ProtectedAction.API_USAGE_READ`:
  - roles: ACCESS_ADMIN, CREDIT_ADMIN, CRO, RISK_OFFICER, COMPLIANCE
  - a missing `X-Actor` is 400
  - config-service, which has no ActorDirectory, checks the same roles in process (`InProcessRoles`)
- **Gateway limit defaults:** generous, so every existing suite passes: rate capacity 5000 per principal and route, refilling 1000 per second; size 50 MiB. Suites tighten them on a private gateway.
- **Branding:** one record key `DEFAULT`, all jurisdictions.
  - Logo: PNG or JPEG data URI only (SVG refused), at most 8 KB, 16–256 px.
  - Text: no remote addresses or style references anywhere.
  - WCAG AA: 4.5 : 1 on twelve text pairs.
  - The record is re-validated on every read, so a record approved before a rule tightened is never served.

## 5. Open questions for the owner

1. **Gateway 429 / 413 counts:** they are only on the gateway's own scrape (`helix_gateway_refusals_total`), not in the UI's API Usage view, because the gateway does not depend on helix-common. Should the gateway get its own authorised usage read?
2. **Python modules:** FinExtract, AI CAM and Auto-scoring are not in the OpenAPI index. Should they publish theirs?
3. **Rate limiting under PERMISSIVE:** the `X-Actor` is client-asserted, so the limit is advisory until the address-fallback cap. Should PERMISSIVE key on address + actor?
4. **Branding before sign-in:** the product name, palette and logo are readable without signing in, through `security/mode`. That is needed to brand the sign-in page, and none of it is personal or secret. Please confirm.
5. **AI-BOM drift:** regenerating with `build_sbom.py --online` changed `sbom/helix-ai-bom.json` for reasons unrelated to this lane. I reverted that file. Someone owning the prompts should regenerate it.

## 6. Proposed CLAUDE.md text (not applied)

> - **The API platform is additive and never opens a path** (Theme L, `docs/API-PLATFORM.md`).
>   - **OpenAPI:** every service publishes `/v3/api-docs` (springdoc API-docs starter, version pinned in the root pom). The gateway's `GET /v3/api-docs` is an ordinary ROUTE (`openapi-index`) behind every global filter, so ENFORCED needs a bearer.
>   - **Gateway limits:** `RequestSizeLimitFilter` (-90) and `RateLimitFilter` (-80) run after the auth filter. They are in-process and per instance. Refusals are 429 `RATE_LIMITED` (with `Retry-After`) and 413 `PAYLOAD_TOO_LARGE`, with a plain message. The shipped limits are generous; a suite tightens them on a private gateway.
>   - **Prometheus:** the registry is pull-only. The actuator `prometheus` endpoint is NEVER exposed. The scrape is `MetricsScrapeListener` (`HELIX_METRICS_SCRAPE_PORT`, off by default, loopback; one port per JVM).
>   - **API usage:** read through `GET /<svc>/api/platform/api-usage` and the aggregate `GET /decision/api/platform/usage`, which needs `api-usage-read`. A service that cannot be read is NOT_STATED.
>   - **Adding a filter:** a new gateway filter never edits `AuthGlobalFilter`.
>   - **Adding an outbound metrics path:** add it to `airgap_check.py`.
> - **Branding is a governed master, never a code branch** (Theme N).
>   - **The record:** `BRANDING/DEFAULT`, maker-checker, checked by `BrandingValidator` at submit, at approval and on every read. The palette is restricted to the brandable tokens. The provenance lanes `ai` / `human` / `det` are refused, and WCAG AA is enforced on the listed pairs. The logo is a stored PNG / JPEG data URI of at most 8 KB; no remote reference anywhere.
>   - **Pre-login:** the sign-in page reads branding from the open `security/mode` answer. The key is present only when a validated record is ACTIVE.
>   - **Frontend:** `branding.ts` applies the tokens as inline properties on `<html>`. With no record the UI is the shipped one, byte for byte.
>   - **Adding a token:** a new brandable token goes in BOTH the validator's `TOKENS` / `PAIRS` and `branding-rules.ts`.

## 7. CI changes wanted

None are required. `e2e_api_platform` and `e2e_branding` are registered in `scripts/run_regression.py`. If CI runs the browser step, set `HELIX_BRANDING_UI=1` for `e2e_branding`.

## 8. Migration versions used

None. BRANDING lives in the existing generic master table, and `API_USAGE_READ` is an enum value.
