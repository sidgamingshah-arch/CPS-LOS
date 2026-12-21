# Lane D hand-off: the 2026-12-13 review's deferred items

Branch `claude/bdb-w1-d-review-fixes`. No pull request was opened, and nothing was merged into `main`.
Every unit below is pushed. Status per item is in `docs/REVIEW-RESPONSE-2026-12-13.md`
("Follow-up (2026-12-21)").

## Units and commits

| Unit | Review items | Commits (on the branch) | Independent review |
|---|---|---|---|
| B1 | SEC-07 + ENG-05 | `54980de`, `2ef56d1` | Fixes landed before `54980de` |
| B4 | SEC-06 remainder | `91936b2` (merge `78d92ad`), fixes `314631c` | Done; findings fixed |
| F4 | ENG-08 | `758ed20` (merge `99ef424`), fixes `e6f6ab1` (merge `17f03b5`) | Done; findings fixed |
| B2 | ENG-03 | `896ded0`, `eb0cca1` (merge `8a16999`), fixes `831948f` (merge `d85144c`) | Done; findings fixed |
| B3 | ENG-04 | `2a6c329` (merge `91e41b2`), fixes `1ace569` | Done; findings fixed |
| F1, F2, F3, F5 | SEC-05, ENG-06, ENG-07, ENG-09 | `57116be`, `2c87612`, `a9e748e`, `60e184c` (merge `fdb2814`), fixes `6382519` | Two reviews (F1+F2, F3+F5); findings fixed |
| Docs | REVIEW-RESPONSE update, this file | the commit that adds this file | — |

**Review findings fixed:**
- **B1:**
  - the gateway leaked the revocation list on `//` and other odd path spellings;
  - revocation rows were never purged;
  - an `iat` in the future was accepted;
  - an in-flight refresh could stay pinned;
  - the suite was not registered in `run_regression`.
- **B4:** the pinning guard missed composite actions, workflow `container` / `services` images,
  `COPY --from` / `RUN --mount from`, and quoted keys. The compose health budget was too short.
- **F4:** four lint false negatives.
- **B2:**
  - decision and portfolio model routes were missing from the long gateway routes;
  - the large-body clients now use a per-read transport;
  - the guard missed multi-line and builder-derived constructions;
  - a WARN on a suspected units mistake.
  - The B2 review had assumed that the JDK factory's read timeout does not bound the body. It was
    measured: it does (a total deadline). The docs say so.
- **B3:**
  - Rows stored under an older country / department spelling were hidden or duplicated by the new
    normaliser; they are now found and updated in place, and no row is rewritten.
  - The EOD per-tree lock ceiling (`max_locks_per_transaction`) is documented.
  - Drill coverage widened: all four trees, and every EOD run checked.
- **F1–F5:**
  - A late 401 for an old token wiped a fresh sign-in.
  - Logout had no timeout.
  - A sign-in re-ran every page read, including POST-backed ones; now only the shared reads and the
    refused (401) reads re-run.
  - A failed PII-policy read was cached for the session.
  - The legacy token was deleted only lazily; it is now deleted at boot.
  - A loading skeleton locked a dialog open; now only a busy button does.

## Verification

Each check ran on a fresh stack (fresh `HELIX_DATA_DIR`, `bash scripts/run-all.sh`). Builds used
`mvn -DskipTests clean package -Dmaven.compiler.release=21` on the command line only. This JDK is 21,
and no pom was changed for it.

**Final merged tree, after every review fix** (data dir `data3`):

| Check | Result |
|---|---|
| `e2e_smoke` | 542 passed, 0 failed |
| `e2e_auth_session` (new) | 44 / 0 |
| `e2e_auth` | 13 / 0 |
| `e2e_auth_sso` | 18 / 0 |
| `e2e_gateway_open_paths` | 70 / 0 |
| `e2e_customer_portal` | 63 / 0 |
| `e2e_gateway_module_trust` | 47 / 0 |
| `e2e_limit_ledger_partition` (new; private PostgreSQL 16 + private services) | 26 / 0 |
| `e2e_limit_sanctioned` | 81 / 0 (see note) |
| `e2e_fx_persistence` | 22 / 0 |
| `e2e_http_timeouts` (new) | OK |
| `e2e_100_obligors` | all assertions passed |
| `e2e_postgres_profile` | 113 / 0 (run by the B3 unit on its tree, including `e2e_smoke` on PostgreSQL at 542 / 0) |
| `check_migration_parity.py` | OK |
| `check_http_client_timeouts.py` (+ selftest) | OK |
| `gen_http_client_inventory.py --check` | up to date |
| `check_pinned_supply_chain.py` (+ selftest) | OK, 13 files |
| helix-auth JUnit | 7 / 7 |

Note on `e2e_limit_sanctioned`: its first run gave 79 / 2, failing section E. That section boots a
private limit-service whose decision-service URL is a port it bound and released. My stack-free
browser suites were starting private Vite servers on OS-assigned ports at the same moment, and one
answered on that port. A re-run with nothing else running was 81 / 0. The suite's "dead port"
technique is racy under parallel load. That is worth knowing, but it is not a defect of this lane.

**Frontend, merged tree:**
- `tsc --noEmit`: clean.
- Strict lint: 0 violations in 183 files.
- `npm run build`: OK.
- Selftests:
  - case 268
  - work 110
  - nomenclature 14
  - workbench 130
  - lint 190
  - session 36
  - screens 18
- Stack-free suites:
  - query + session 28 / 0
  - dialogs + table 55 / 0
  - chunk timing 6 / 0
- Stack-backed suites against Vite on :5173: see the table below.

| Suite | Result |
|---|---|
| `browser_smoke` | 84 passed, 0 failed |
| `ui_contract_sweep` | 0 failed |
| `ownership_ui` | 12 / 0 |
| `nomenclature_ui` | 11 / 0 |
| `case_nav` | 647 passed, 1 failed, 47 skipped (after `contract_fixtures.mjs`) — the one failure is PRE-EXISTING (below) |
| `ui_chains` | 9 failed (after `contract_fixtures.mjs`) — every one PRE-EXISTING (below) |

**The case_nav and ui_chains failures are not this lane's.** I ran both suites against the
pre-frontend tree (`d85144c`, its own Vite on an OS-assigned port) on the same stack and book.
- **ui_chains:** the base tree gave 11 failures. Our tree gave the same 11, plus one "element not
  stable" click that passed by dispatch. After seeding `contract_fixtures.mjs`, our tree gave 9, all
  of them among the base tree's 11.
- **The causes are in the book.** The suites' sample deal `HLX-2026-XE6WWU` is APPROVED but not
  booked, so Customer-360 shows "no booked exposure yet" without the links. My Workspace has no CAD,
  rating-review or inbound-mail items for those personas.
- **case_nav:** its `[discover]` check wants 8 of the 14 core deal shapes in the book. The book has 6
  to 7 (the same on the base tree), and `contradiction` cannot be produced under WITHDRAW_ONLY, as
  its own NOTE says.
- Both need a book seeded by the suites that produce those shapes, such as a full `run_regression`.

**Did not run, and why:**
- **No Docker image was built and `docker compose up` was not run.** There is no Docker daemon in this
  container. `docker compose config -q` passes. The Java health probe was tested against stub servers.
  The nginx-unprivileged UI image, the digests and the compose health ordering need one
  `docker compose up --build` on a machine with Docker.
- **`e2e_postgres_profile` was not re-run after the B3 review fixes.** It ran green (113 / 0) on the
  B3 commit. The fixes touch only the country / department lookups, the drill script and a doc. The
  drill itself, which uses PostgreSQL, was re-run on the final tree: 26 / 0.
- The new stack-free browser suites are not in CI, because they need Chromium.

## Open questions for the integrator

1. **Default posture.** PERMISSIVE is still the shipped default, so revocation only fails closed under
   ENFORCED (Planned item 1 in the review response).
2. **The httpOnly cookie.** It is the second step of SEC-05 and is not started. The token is still
   readable by script in its own tab.
3. **`sbom/helix-ai-bom.json`.** Its prompt hashes had drifted before this lane began, so I did not
   regenerate it. `sbom/helix-maven.cdx.json` was regenerated and lists `helix-auth`. Regenerate the
   AI-BOM once the prompt changes on the other lanes have landed.
4. **Country / department spellings.** Rows stored under an older spelling are found, but they are
   not rewritten. If the bank wants one spelling everywhere, a data migration that merges duplicate
   rows needs an owner decision on how to merge them.
5. **EOD lock ceiling.** EOD holds one advisory lock per tree. Past roughly
   `max_locks_per_transaction` × `max_connections` trees, it needs batching (DEPLOYMENT-HA-DR §8).
6. **Blank FI department.** `submitFi` now answers 400 for a blank department. It used to store `""`.
   Confirm that this is wanted.

## Migration versions used

- **config-service:** `V2.140__sec07_auth_revocations.sql`, on both the SQLite and the PostgreSQL
  lines. Parity is OK.
- **No other service** has a new migration. B3 needed none.

## Proposed CLAUDE.md text

I have not edited CLAUDE.md. This is the proposed text, to go under "Conventions and footguns":

```markdown
- **One session-token codec; logout revokes** (SEC-07 / ENG-05). `helix-auth` (no dependencies) `SessionToken` is
  the ONLY codec: config-service mints through helix-common `AuthToken`, the gateway verifies with it. A token
  carries sub / iat / exp / jti / iss / aud (`helix.auth.issuer` / `helix.auth.audience`); all six are required, a
  repeated claim, a wrong issuer / audience or an `iat` in the future is refused. `POST /auth/logout` (gateway: 204;
  401 on no / invalid / revoked bearer; 409 under oidc / ldap) records the jti in config-service's `auth_revocations`
  (SERVICE-only `/api/auth/revocations`, writers `helix.auth.revocation.writers`, blocked at the gateway for every
  path spelling); the gateway's `RevocationCache` refreshes it (`helix.auth.revocation.*`) and under ENFORCED a
  list older than `max-staleness-seconds` is 503 `REVOCATION_LIST_STALE` — PERMISSIVE unchanged. Never add a second
  token codec (`e2e_auth_session`).
- **Every outbound HTTP client has a connect and a read timeout** (ENG-03). Build `RestClient` / `WebClient` /
  `HttpClient` only through helix-common `HelixRestClients` (named client, `helix.http.*` defaults, per-client
  `helix.http.clients.<name>.*`); a large body goes on the per-read transport (`urlConnection()`). A non-positive
  value falls back with a WARN, never "no timeout". `scripts/check_http_client_timeouts.py` (CI) fails a bare
  construction; regenerate `docs/HTTP-CLIENT-INVENTORY.md` with `scripts/gen_http_client_inventory.py`. A gateway
  route's response timeout must be at least the called service's worst-case chain — a model-backed path goes on a
  `-long` route (`e2e_http_timeouts`).
- **The limit ledger is locked by partition, in one order** (ENG-04). Never `KeyedLock("limit-ledger","all")`: a
  write takes its keys from `LimitLedgerLocks` (limit-tree / limit-obligor / limit-reference / limit-cap) in ONE
  `KeyedLock.lockAll` as the first statement of its transaction, keys derived from scalar projections, entities read
  after, then `requireTree` / `requireHeld`. A namespace must be registered (`KeyedLock.register`). Country codes go
  through `CountryKeys` (DEPLOYMENT-HA-DR §4 key map; `e2e_limit_ledger_partition`).
- **Supply chain is pinned** (SEC-06). Every action by commit SHA, every image by digest;
  `scripts/check_pinned_supply_chain.py` (CI) fails anything else. Compose health checks use the JRE-only probe
  (`docker/HealthProbe.java`).
- **The UI lint is on the TypeScript syntax tree** (ENG-08). A new rule in `ui-contract-lint.mjs` needs fixtures
  under `scripts/lint-fixtures/` and `npm run lint:selftest`.
- **The bearer never touches localStorage** (SEC-05). It lives in memory + the tab's sessionStorage (`session.ts`);
  a browser suite seeds `sessionStorage`, never `localStorage`. Reads go through the one TanStack Query client
  (`query.ts`); a 401 opens the sign-in-again dialog (`[data-session-refused]`), never a reload. Dialogs are
  `DialogShell` (Radix) — only a busy BUTTON keeps one open — and `DataTable` is on TanStack Table with masking,
  `term()` and CSV unchanged. A new screen is added to `screen-loaders.ts` (`npm run screens:selftest`).
```
