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

TBD

## 3. Migrations (both lines)

| Service | SQLite | PostgreSQL twin | What |
|---|---|---|---|
| config-service | `V2.190__r_login_security.sql` | `V2.190__r_login_security.sql` | `login_events`, `login_lockouts`, `api_client_credentials` and their indexes |
| config-service | `V2.191__r_login_address_throttle.sql` | `V2.191__r_login_address_throttle.sql` | index `login_events (source_address, occurred_at)` for the address throttle |

`check_migration_parity.py`: OK.

## 4. Verification

TBD

## 5. Independent review

TBD

## 6. Decisions taken

TBD

## 7. Open questions

TBD

## 8. Proposed CLAUDE.md text

TBD
