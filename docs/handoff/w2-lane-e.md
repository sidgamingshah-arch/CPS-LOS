# Week 2 · Lane e hand-off: Theme R security and OAuth2 client credentials

Branch `claude/bdb-w2-e-security`, cut from `e38f9ee`. No pull request was opened and nothing was merged.
Every commit below is pushed.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| Governed sign-in policy | helix-common `security/LoginPolicy`; master `LOGIN_POLICY/DEFAULT` (governance control: maker and checker each hold `ACCESS_ADMIN`) | One schema, used by config-service's validator, its sign-in path and every service's step-up guard. Shipped values: 5 failures in 15 minutes lock the account, unlock is manual (`autoUnlockMinutes` 0), an 8-hour session (hard ceiling 12 hours, whatever the record or `helix.auth.token-ttl-seconds` says), a 15-minute client token, 20 failures per source address, step-up OFF. Out-of-range values, unknown fields, an unknown action, step-up on with no actions, and step-up on an action whose gate cannot ask for one (rule-pack sign-off) are all 400. With no ACTIVE record the built-in values apply, labelled `BUILT_IN_DEFAULT`. |
| Sign-in audit | config-service `login_events` (V2.190), `LoginSecurityService.record`; `GET /config/api/auth/login-events` | Every sign-in success and failure, lockout, unlock, logout, step-up, client secret issue / rotation / revocation and client token issue / refusal is one row. Each row records the source address (the last `X-Forwarded-For` entry, else the peer), the peer address, the user agent and a reason code. No password, token or client secret is ever written. Readers: `ACCESS_ADMIN`, `COMPLIANCE`, `CRO`. |
| Lockout and unlock | `login_lockouts` (V2.190); `GET /config/api/auth/lockouts`, `POST /config/api/auth/lockouts/{user}/unlock` | The Nth failure in the window locks the account (`ACCOUNT_LOCKED` event plus a SYSTEM audit event). The right password is then refused with the same words as a wrong one, and an unknown username gets the same words and no lockout row. Unlock needs a named person holding `login-unlock` (`ACCESS_ADMIN`), never on their own account, with a reason. |
| Address throttle | `LoginSecurityService.attempt`; index V2.191 | 20 (governed) failed sign-ins from one source address within the window refuse further attempts from it, with the same words and without counting against any account. One source therefore cannot lock every account out. Loopback sources are exempt; the per-account lockout still applies to them. |
| Session cap | `AuthService.login` | A login gets the shortest of what it asked for, the configured default, the policy's `maxSessionSeconds` and 12 hours. |
| API client registry | master `API_CLIENT` (governance control); `api_client_credentials` (V2.190); `ApiClientService`; `/config/api/api-clients/**` | A registration states owner (a person), scopes (`"<METHODS> <PATH>"`, `ApiClientScopes`; internal-only paths are refused at registration), rate tier, expiry (at most 366 days) and purpose. Only the named owner receives the secret, shown once (`hcs_…`); only its PBKDF2 hash is kept, and re-issuing rotates it. Revocation (the owner, or `api-client-revoke`: `ACCESS_ADMIN` / `CRO`, with a reason) is terminal. |
| Client-credentials grant | gateway `GatewayTokenController` `POST /auth/token`; config-service's side is gateway-only | RFC 6749 §4.4 (Basic or form, optional `scope` subset). The token is minted by the ONE `SessionToken` codec with `knd=SERVICE`, `scp`, `tier` and subject `apiclient.<id>`. Its life is the shorter of `clientTokenSeconds` and the client's expiry. Every refusal is `invalid_client` (the reason is recorded, never answered), except `invalid_scope`. |
| Gateway enforcement | `AuthGlobalFilter`, `RevocationCache` (`barredSubjects`), `RateLimitFilter` tiers | A client token reaches only its scopes, on the normal form of the path (otherwise 403). A revoked, expired or retired client is 401. So is a token from before the current secret, or from before the registration version now in force was approved (e.g. narrowed scopes). An `apiclient.*` name in a header, without its token, is 401. Tiers: RESTRICTED 20 / 2, STANDARD 200 / 50, ELEVATED 1000 / 200. The gateway strips any caller-sent `X-Helix-Step-Up-At`, `X-Helix-Client-Address` and `X-Helix-Client-Agent`. PERMISSIVE is unchanged for the UI. |
| A client never acts as a person | helix-common `PrincipalKind` (`apiclient.` is SERVICE by name) | Every person-only gate refuses a client with 403 `forbiddenAutonomy`, even when it also sends a person's X-Actor. |
| Step-up / MFA | helix-common `StepUpGuard` (called by `ActorDirectory.require`), `StepUpGuard.enforce` (config-service's in-process access acts); `POST /config/api/auth/step-up` | OFF as shipped. When the policy lists an action, the act needs a re-authentication within `maxAgeSeconds`. Built-in sign-in: re-enter the password to get a token carrying `sua`, which the gateway forwards. Identity provider: `acr` in `oidcAcrValues`, or `amr` holding one of `oidcAmrValues`, with a recent `auth_time`. Otherwise 403 `STEP_UP_REQUIRED`. |
| Password-protected PDF export | helix-common `dms/ProtectedExportService`; `POST /<svc>/api/documents/{id}/protected-export`, `GET …/protected-exports/{exportId}` | A watermarked copy encrypted AES-256 with a random 20-character password. The password is answered once in the POST body and never put in a URL, a log or the audit. The copy is fetched once, by the same person, within 10 minutes. Person-only, and fails closed on an unknown principal kind. |
| Tokenisation | helix-common `privacy/Tokeniser`; counterparty `GET /api/privacy/test-data/counterparties` | A deterministic keyed token (`tok_<domain>_` + 16 bytes of HMAC-SHA256), declared per field: tokenised, exact, kept or dropped. It cannot be reversed without the key. With no key set (`HELIX_TOKENISATION_KEY`, at least 32 characters) the export is 409. Needs `tokenised-export` (`DATA_PROTECTION_OFFICER` / `COMPLIANCE`) and a person. Audited with the key id, never the key. |
| Portal CAPTCHA | helix-common `portal/captcha/`; `GET /counterparty/api/portal/{token}/captcha`; header `X-Captcha-Token` | A pluggable `CaptchaVerifier`: a bank's bean wins; otherwise `helix.portal.captcha.provider` is `none` (shipped; dev and air-gapped) or `builtin` (a signed, single-use arithmetic question bound to the portal link; no third-party script). The portal screen shows the question only when it is required. |
| User Access & Activity | config `GET /config/api/access-report` (`access-report-read`: `ACCESS_ADMIN` / `COMPLIANCE` / `CRO`); screen `accessreport` (`pages/AccessReport.tsx`, workbench Audit & Data Protection) | Every principal the ACTOR_ROLE master, the sign-in users or any service's audit trail knows, with roles, kind, last sign-in, recent failures, lock state and acts per service. A trail that cannot be read is stated per service. Also tabs for lockouts (Unlock gate), sign-in events and API clients. No report-builder dataset was added (lane c owns those). |
| CI security jobs | `.github/workflows/security.yml`; `scripts/dependency_audit.py`, `scripts/zap_report_gate.py` (+ allowlists) | Three jobs. SAST: Semgrep 1.187.0, `p/java p/typescript p/secrets`, fails on ERROR. Dependency audit: an OSV batch over the Maven runtime tree and the shipped npm packages, failing on HIGH / CRITICAL / UNKNOWN (dev-only npm is reported), plus `npm audit --omit=dev`. ZAP baseline: the zaproxy image by digest against the booted stack, failing on High. Every action is pinned by SHA and existing jobs are untouched. |

## 2. Commits

In order, all on `claude/bdb-w2-e-security`:

| Commit | What |
|---|---|
| `8c2ad96` | Login lockout and sign-in audit, the governed LOGIN_POLICY session cap, the API client registry and the client-credentials grant on the one `SessionToken` codec |
| `43b719c` | The step-up guard for governed sensitive ProtectedActions (OFF as shipped) |
| `d3906da` | Password-protected PDF export, keyed tokenised test-data export, pluggable portal CAPTCHA, the User Access & Activity screen |
| `f276e45` | `e2e_login_hardening` and `e2e_client_credentials`; master lookups that cannot roll back the caller's transaction; API clients on the access report |
| `a73a371` | `e2e_security_extras`, the `access_report_ui` browser suite, suites registered; the access-administrator persona on the demo sign-in |
| `796a96a` | The CI security workflow and its report gates; the HTTP client inventory regenerated |
| `2726b15` | Fixes for the independent review's eleven confirmed findings (section 5) |
| `8cc225e` | This hand-off (draft) |
| `196fb1f` | Suite robustness and the navigation baseline delta for the new screen |
| (this file's final commit) | Hand-off completed |

## 3. Migrations (both lines)

| Service | SQLite | PostgreSQL twin | What |
|---|---|---|---|
| config-service | `V2.190__r_login_security.sql` | `V2.190__r_login_security.sql` | `login_events`, `login_lockouts`, `api_client_credentials` and their indexes |
| config-service | `V2.191__r_login_address_throttle.sql` | `V2.191__r_login_address_throttle.sql` | index `login_events (source_address, occurred_at)` for the address throttle |

`check_migration_parity.py`: OK.

## 4. Verification

All runs below are on the final code (`196fb1f` and later; nothing after it touches code).

| Step | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | BUILD SUCCESS, 12 jars |
| Fresh `HELIX_DATA_DIR`, `run-all.sh`, `run_regression.py` (full) | **PASS: 197 / 197 suites, 14,970 assertions, 0 failed** (report `regression-reports/20261222T035933.md`) |
| `e2e_login_hardening` (new) | 78 / 0 |
| `e2e_client_credentials` (new) | 66 / 0 |
| `e2e_security_extras` (new) | 61 / 0 |
| `e2e_auth_session` | 44 / 0 |
| `e2e_customer_portal` | 63 / 0 |
| `e2e_postgres_profile` (incl. the V2.190 / V2.191 twins, live schema equivalence) | 116 / 0 |
| Frontend: `npm ci`, `tsc --noEmit`, `vite build` | OK |
| `ui-contract-lint --strict` | 0 violations in 189 files |
| Every `npm run *:selftest` (case-rules, work-items, nomenclature, workbench, lint, screens, session) | all pass |
| `e2e/browser_smoke.mjs` | pass, 0 non-benign console errors |
| `e2e/ui_contract_sweep.mjs` (after `contract_fixtures.mjs`) | 0 failed |
| `e2e/access_report_ui.mjs` (new) | 11 / 0 |
| `check_migration_parity`, `check_http_client_timeouts`, `gen_http_client_inventory --check`, `check_pinned_supply_chain`, `airgap_check` | all OK (airgap 18 / 18) |
| `helix-auth` unit tests (`ClientTokenAndScopesTest`) | pass |
| `dependency_audit.py --offline-selftest`, `zap_report_gate.py --selftest` | pass |
| Semgrep 1.187.0 (the CI rule set), run locally | 0 ERROR findings (2 WARNING `weak-ssl-context`, pre-existing, `HttpLlmClient.java`) |
| Dependency audit, run locally against OSV | **fails, as designed**: 25 HIGH / CRITICAL advisories in the Maven runtime tree from the current Spring Boot BOM (open question 3); npm HIGH findings are dev-only and reported |

**What did not run, and why**
- **ZAP baseline:** no Docker daemon in this container. The job is in `security.yml` (image pinned by digest) and its gate's self-test passed.
- **`build_sbom.py --online`:** not needed. No dependency or prompt changed.
- **The earlier full run on the pre-fix build** had 13 failures, all from edits landing mid-run. The suites' new checks, and the V2.191 twin read from disk, ran against older jars. They pass on the run above. No failure needed comparing against `e38f9ee`.

## 5. Independent review

Workflow `wf_679c5834-3e4`: backend and frontend lenses, each followed by an adversarial verifier. All eleven findings were confirmed, and all eleven are fixed in `2726b15`.

| # | Finding | Fix | Proved by |
|---|---|---|---|
| B0 | config-service trusted the forgeable `X-Helix-Client-Address` / `X-Helix-Client-Agent` headers, so a caller could forge the sign-in log's source address and agent | The gateway strips both, and `X-Helix-Step-Up-At`, from every incoming request; only its own calls set them | `e2e_login_hardening` §9 |
| B1 | Step-up was never enforced on config-service's own access acts (in-process authority), yet the policy accepted them | `AccessAdminAuthority.require` runs `StepUpGuard.enforce` on the in-process policy. The validator refuses step-up on the rule-pack sign-off actions, whose gate cannot ask for one | `e2e_login_hardening` §1, §11 |
| B2 | Narrowing a client's scopes or tier left its existing tokens valid | The gateway's not-before for a client is the later of the current secret's issue and the approval of the registration version in force | `e2e_client_credentials` §6b |
| B3 | Lockout as denial of service: anyone could lock any account with five bad passwords | A governed per-source-address throttle (`maxFailuresPerAddress`, default 20, range 5–1000). It refuses with the same words, does not count against the account, and exempts loopback | `e2e_login_hardening` §10 |
| B4 | A retired then re-registered client id revived the old secret | A secret is cleared the first time it is presented with no ACTIVE registration | code path (no retire path exists in the master engine today, see open question 9) |
| B5 | The workflow task and lifecycle outbox doors were grantable to an API client | Added to `ApiClientScopes.INTERNAL_ONLY` | `ClientTokenAndScopesTest`; registration refusal in `e2e_client_credentials` §1 |
| B6 | The ZAP gate read a glob that could match nothing and pass | The gate names both report files | `zap_report_gate.py --selftest` |
| B7 | The protected export failed open on an unknown principal kind | A null kind is refused | `e2e_security_extras` |
| F0 | COMPLIANCE (role-scope fallback) could not open the screen the server lets it read | `accessreport` added to COMPLIANCE's items | `workbench:selftest`; `ui_contract_sweep` M1 |
| F1 | The Unlock button looked usable to COMPLIANCE / CRO, who are then refused | The gate also requires `ACCESS_ADMIN`, and the button says why when it is off | `access_report_ui` |
| F2 | A portal upload refreshed the check question twice | It refreshes on failure only; the reload after success issues the next one | `e2e_customer_portal` |

## 6. Decisions taken

Each was the most conservative available option.

1. **Client principal namespace.** A client's subject is `apiclient.<id>`, SERVICE by the name rule. A client is never a person, at any gate.
2. **Header-only client names.** An `apiclient.*` X-Actor without the client's own token is 401 in every posture.
3. **Unknown client subject.** The gateway fails closed: a client token whose subject is not yet on its refreshed list is refused, after one immediate refresh.
4. **Revocation is terminal.** A revoked client id never gets a new secret; register a new id.
5. **Rotation and narrowing bar older tokens.** A re-issued secret, or a newly approved registration version, refuses every token minted before it.
6. **Unlock.** Manual only as shipped (`autoUnlockMinutes` 0). The unlock is ONE access administrator with a reason (not maker-checker), never on their own account.
7. **Uniform refusal.** Every sign-in refusal (wrong password, unknown user, locked, inactive, address-throttled) is one sentence. The reason is recorded on the log, never answered.
8. **Session cap.** The shortest of the request, `helix.auth.token-ttl-seconds`, the policy and a hard 12 hours. A client token defaults to 15 minutes, at most 1 hour, never past the client's expiry.
9. **Step-up is OFF** as shipped. When the policy cannot be read, a service applies the last policy it read, and before any read the shipped (OFF) one.
10. **Source address.** The last `X-Forwarded-For` entry (the gateway's own view of the peer), else the peer.
11. **Address throttle.** ON at 20 failures per window. Loopback is exempt (the stack's own host, the dev and test harness).
12. **PDF password.** Shown once in the POST response body. The prepared copy is held in memory on that instance for 10 minutes and served once, to the same person.
13. **Tokenisation.** No default key: the export is 409 until a deployment sets `HELIX_TOKENISATION_KEY` (32+ characters).
14. **CAPTCHA.** `none` as shipped. The `builtin` verifier's signing key is random per process.
15. **Dependencies.**
    - Dev-only npm advisories are reported, not failing.
    - No Spring Boot BOM bump in this lane: the Maven runtime advisories are left failing honestly in CI (open question 3).
16. **ZAP** could not run here (no Docker daemon). The job and its gate are in CI; the gate's self-test passed locally.
17. **Semgrep registry rules** are named packs. The tool version is pinned; the packs' content is not.
18. **Unknown usernames are stored** on the sign-in log (needed to see a spraying attack).

## 7. Open questions

1. **Turn step-up on?** Which actions should require a recent re-authentication, and how recent? For example: credit decisions above authority, rule-pack activation, limit release, unlock. Separately: should the identity provider's `acr` / `amr` values be the bank's MFA markers? And should a service fail closed (refuse) rather than use the last policy it read when LOGIN_POLICY cannot be read?
2. **Unlock posture.** Keep manual unlock by one administrator, or allow an automatic release after N minutes? Should an unlock need a second administrator?
3. **Dependency advisories.** The Maven runtime tree carries 25 HIGH / CRITICAL advisories from the current Spring Boot BOM (Tomcat, Spring Web, Netty, Jackson, BouncyCastle, PostgreSQL driver). A BOM upgrade touches every lane, so the CI job fails until one is scheduled. When? The dev-only npm advisories (Vite 5 and its tree) need a Vite major upgrade.
4. **Address throttle.**
   - Is 20 failures per window right?
   - Should a corporate NAT / proxy address be listed so its users are not throttled together?
   - With a load balancer in front of the gateway, which header carries the true client address?
5. **CAPTCHA.** Is a CAPTCHA wanted on the customer portal at all? If so, the built-in one or the bank's own verifier bean? Any third-party service would have to be on the egress list.
6. **Tokenisation key custody.** Where does `HELIX_TOKENISATION_KEY` live (HSM / vault)? Who may rotate it, given that rotation changes every token?
7. **Protected PDF password delivery.** The password is shown once on screen. Should it instead go out of band (SMS / email to the requester)? That needs the notification channel's approval.
8. **Client rate tiers and token life.** Are RESTRICTED 20 / 2, STANDARD 200 / 50 and ELEVATED 1000 / 200, and a 15-minute token, right for the bank's integrations?
9. **Retiring a master record.** The master engine has no retire path today, so a client is retired by revocation or expiry. Should API_CLIENT get one?
10. **Semgrep rule packs.** Should they be vendored, so the rules are pinned as well as the tool?

## 8. Proposed CLAUDE.md text

Append to "Conventions and footguns":

```markdown
- **Sign-in is governed, audited and capped; an API client is a SERVICE principal on the same codec** (Theme R,
  config-service `security/`, helix-common `security/LoginPolicy`). `LOGIN_POLICY/DEFAULT` (governance control,
  ACCESS_ADMIN maker ≠ checker) holds the lockout, the per-address throttle, the session cap (hard ceiling 12 h), the
  client token life and step-up (OFF as shipped). Every sign-in act is a `login_events` row with source address and user
  agent and never a password, token or secret. Every refusal is ONE sentence, and the reason stays on the log. The
  gateway alone sets `X-Helix-Client-Address` / `X-Helix-Client-Agent` / `X-Helix-Step-Up-At` and strips a caller's
  copy. An API client (`API_CLIENT` master: owner, scopes in `ApiClientScopes` grammar, tier, expiry) gets its secret
  once (hash only kept). `POST /auth/token` mints through `SessionToken` with `knd=SERVICE`, subject `apiclient.<id>`.
  The gateway admits only its scopes on the normal path and refuses a revoked / expired client and any token older than
  the current secret or the registration version in force. A NEW internal / service-only door must be added to
  `ApiClientScopes.INTERNAL_ONLY`. A step-up-listed action is enforced by `ActorDirectory.require` (and in config-service
  by `AccessAdminAuthority`); a gate that resolves roles another way must call `StepUpGuard.enforce` or be added to
  `LoginPolicy.NOT_STEP_UP_ENFORCED`. `e2e_login_hardening`, `e2e_client_credentials`.
- **Protected exports, tokenisation and the portal CAPTCHA are opt-in and keyed** (Theme R). A password-protected PDF
  (`/api/documents/{id}/protected-export`) answers its password once in the body, never in a URL or log. A tokenised
  export declares every field (tokenise / exact / keep / drop) in code and needs `HELIX_TOKENISATION_KEY` (no default).
  The portal CAPTCHA is a `CaptchaVerifier` (`none` as shipped; no third-party script). `e2e_security_extras`.
```
