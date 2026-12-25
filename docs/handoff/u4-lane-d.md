# U4 lane d — user administration (handoff)

Branch `claude/ubi-u4-d-user-admin`, cut `0e5bdbc1c06049d3b3d9c59c5b2ce07e77fe12e0` (`product/base`). Block
`550`–`559`. Tier 1 built in full; Tier 2 (the access review) cut whole; nothing from Tier 3.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| Protected actions | helix-common `rbac/ProtectedAction.java` | `USER_ADMIN_PROPOSE` (`user-admin-propose`) and `USER_ADMIN_APPROVE` (`user-admin-approve`, approve and reject), both ACCESS_ADMIN only |
| Change register | config `entity/UserChange`, `repo/UserChangeRepository`, V2.550 | `user_admin_changes` (reference = the row's number): kind JOINER / MOVER / LEAVER, the proposed end state, the pinned ACTOR_ROLE / USER_HIERARCHY versions, the readiness it was decided on, the outcome; one PENDING change per person (partial unique index, both lines) |
| The act | config `service/UserAdminService`, `api/UserAdminController` (`/api/users`) | people, vocabulary, changes, change, propose, approve, reject, withdraw, leaver readiness; every answer `no-store` |
| Records through the master engine | config `MasterDataService.applyUserChange` | one new ACTOR_ROLE / USER_HIERARCHY version each, maker = proposer, checker = approver, under the engine's `master-records` lock |
| Login lifecycle | config `entity/AppUser` (+4 fields), V2.551 | `password_change_required`, `credential_expires_at`, `disabled_at`, `disabled_by` |
| One-time initial credential | `UserAdminService.approve` | 20 characters from an unambiguous alphabet, answered once to the approver, only its hash kept, expires after `helix.user-admin.initial-credential-hours` (72, clamped 1–168) unused: `INITIAL_CREDENTIAL_EXPIRED` (`LoginSecurityService`) |
| First session and password change | `AuthService.login` / `changePassword`, `AuthController` `POST /api/auth/password` | a sign-in on an initial credential lasts at most 900 s and answers `passwordChangeRequired: true` (NON_NULL: every other answer keeps its keys); the change checks the new password first (≥ 12, ≤ 200, not the current, not containing the username, not the demo password), then the current one as a counted attempt, and answers a fresh, registered session; the old token and every other registered session are ended in one transaction |
| Session registry | config `security/SessionRegistry`, `entity/AuthSession`, V2.551 | every built-in session (LOGIN / STEP_UP / PASSWORD_CHANGE) registered by jti under `KeyedLock("login", <user>)` before it is handed out, the login row re-read (fail closed); a leaver approval ends them all in its own transaction |
| Leaver readiness | `UserAdminService.remoteSections` / `withLocal`, `client/UserAdminReadClient` (`system.user-admin`) | tasks, RM of record, ownership transfers (read from workflow / counterparty before the lock, NOT_STATED blocks: 502 `LEAVER_READINESS_UNREADABLE`); reports, pools, API clients, pending approvals (config-local, re-read under the lock): 409 `LEAVER_BLOCKED` |
| ACCESS_ADMIN minimum | `UserAdminService.requireMinimum` | `helix.user-admin.min-access-admins` (2, clamped 2–10), counted at proposal and again at approval under `master-records` |
| Seeder | config `seed/UserAdminSeeder` (`@Order(53)`) | ACTION_ROLE `user-admin-propose`, `user-admin-approve`; ACTOR_ROLE `system.user-admin` (declared SERVICE) |
| Base posture | `config/base-posture/in-force.d/u4-d.json` | the three seeds above, each with its reason |
| Screen | `frontend/src/pages/UserAdmin.tsx` (+ registry entries) | Governance & audit → User Administration: People and Changes tabs, propose dialogs, GateButtons with the SoD reason, the Readiness panel, the one-time credential dialog |
| First sign-in dialog | `frontend/src/SetPasswordDialog.tsx`, `pages/Login.tsx` | opens when `passwordChangeRequired`; the sign-in page gains "Use another user name" (typed entry) so a joiner who is not a demo persona can sign in |
| Suites | `scripts/e2e_user_admin.py` (§A–L, registered after `e2e_client_credentials`), `frontend/e2e/user_admin_ui.mjs` | see §4 |
| Docs | `docs/USER-ADMINISTRATION.md`, `docs/HTTP-CLIENT-INVENTORY.md` (regenerated) | |

## 2. Commits

```
82a3fc8 U4 lane d: user administration backend (joiner / mover / leaver)
d75a928 U4 lane d: e2e_user_admin API suite (sections A to L)
5c8d07a U4 lane d: User Administration screen and first-sign-in password dialog
779b207 U4 lane d: user_admin_ui browser suite; set-password dialog outside the form
3f77067 U4 lane d: docs/USER-ADMINISTRATION.md
6c514d0 U4 lane d: user administration guide states the rule-pack draft and window rules
e020111 U4 lane d: the guide states that the first session is short, not restricted
1f0d8ec U4 lane d: a password change ends the other sessions in one transaction
50ffa98 U4 lane d: e2e_user_admin proves a password change ends the other sessions
a10f648 U4 lane d: F1 fails, never crashes, on a missing readiness section; the guide names the table
(this handoff is the last commit)
```

## 3. Migrations

| Version | SQLite | PostgreSQL twin |
|---|---|---|
| config `V2.550__u4d_user_admin_changes` | `user_admin_changes` + `ux_user_admin_change_ref`, `ux_user_admin_change_pending` (partial: one PENDING per actor key), `idx_user_admin_change_status` | same, PostgreSQL dialect |
| config `V2.551__u4d_login_lifecycle` | `app_users` + 4 columns (`password_change_required` DEFAULT 0 NOT NULL, three nullable); `auth_sessions` + `ux_auth_sessions_jti`, `idx_auth_sessions_subject` | same (`DEFAULT false`, `timestamptz`) |

Both sit above config's floor at the cut (`V2.290`). **Unused and lost:** `V2.552` (Tier 2, cut) and `V2.553`–`V2.559`.

**Personal data.** Neither table holds borrower-side personal data. `user_admin_changes` and `auth_sessions` hold the bank's
own staff (actor key, display name, username, roles, org unit, session times). No `PersonalDataCatalog` entry is proposed.
Neither table, and no log line, holds a password or a token: `auth_sessions` keeps the jti only.

## 4. Verification

| Check | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` | EXIT 0 (JDK 21; the flag never committed) |
| `javap` on the deployed helix-common in config-service's jar | `USER_ADMIN_PROPOSE`, `USER_ADMIN_APPROVE` present |
| Fresh `HELIX_DATA_DIR`, `run-all.sh`, then `e2e_base_posture --live` on the untouched stack | 31 passed, 0 failed (`--selftest` 26 / 0) |
| **Full `run_regression.py`** (alone on the stack, fresh store) | **259 suites, 20,918 passed, 0 failed, PASS, 89.1 min** |
| Reference | 256 suites / 20,639 at `a2b8c7a4`; the cut's own `run_regression.py --list` names **258** suites, so the lane adds exactly one (`e2e_user_admin`). The assertion difference includes the suites the cut gained after `a2b8c7a4`; no cut regression was re-run here |
| `e2e_user_admin` | 125 / 0 in the regression; **128 / 0** after the review fix (C1b, C6b, C6c added), again 128 / 0 on the true code after the mutation proofs |
| Named suites (regression) | `e2e_login_hardening` 94/0 · `e2e_client_credentials` 115/0 · `e2e_auth_session` 44/0 · `e2e_security_extras` 86/0 · `e2e_rbac_config` 7/0 · `e2e_org_hierarchy` 149/0 · `e2e_rm_reassignment` 53/0 · `e2e_governance_posture` 135/0 · `e2e_channel_intake_safeguards` 83/0 |
| After the review fix (config rebuilt) | `e2e_login_hardening` 94/0 · `e2e_client_credentials` 115/0 · `e2e_auth_session` 44/0 · `e2e_security_extras` 86/0 · `e2e_user_admin` 128/0 |
| Static guards | `check_migration_parity` OK · `check_http_client_timeouts` OK · `check_pinned_supply_chain` OK (14 files) · `check_masters_catalogue` OK (95 seeded types; the lane adds none) · `airgap_check` 23 / 0 · `e2e_airgap_check` 84 / 0 · `gen_http_client_inventory --check` current · `check_client_content` (hard) pass before every push · commit-message check: no hits |
| Frontend | `npm ci`; `tsc --noEmit` clean; `vite build` ok; `ui-contract-lint --strict` 0 violations (219 files); `lint:selftest` 194/0 · `case:selftest` 268/0 · `workbench:selftest` 139/0 · `screens:selftest` 18/0 · `i18n:selftest` 433/0 · `rtl:selftest` 13/0 · `nomenclature:selftest` 14/0 |
| Browser | `user_admin_ui.mjs` 18/0 · `browser_smoke.mjs` exit 0 · `ui_contract_sweep` / `ui_chains`: **NOT RUN** — a first attempt stopped with "no sanctioned deal" on the fresh store; after `contract_fixtures.mjs` wrote one, the run was stopped mid-way by the owner's pause and not re-run; the owner chose to hand off without them (§8) |

**Regression note.** The report stamps `1f0d8ec` because the runner reads HEAD at the end; the jars it ran were built
before the review fix (`1f0d8ec`, config-service only). After the fix config-service was rebuilt and the five suites
above re-run green.

**A throttle interaction (not a defect, recorded).** Running `e2e_login_hardening`, `e2e_security_extras` and
`e2e_user_admin` back to back from one address crosses LOGIN_POLICY's `maxFailuresPerAddress` within its window; the
private boots of §E / §J / §L copy the live store, sign-in events included, so their sign-ins are then
`ADDRESS_THROTTLED` (L1, J7). Alone, or in the regression's order, the suite is green; re-run after the window: 128 / 0.

### Mutation proofs (each line reverted, config-service rebuilt, `e2e_user_admin` run, then restored)

| # | Guard | Line reverted | Checks that failed |
|---|---|---|---|
| 1 | approver ≠ proposer | `UserAdminService.requireChecker`: `if (ActorIdentity.same(a, c.getProposedBy()))` → `if (false && …)` | B24 the proposer cannot approve (403) — answered 200 |
| 2 | the pin re-check | `approve`: `requirePins(c, s);` removed | D5 the pinned record moved: 409 USER_CHANGE_STALE — answered 200 |
| 3 | NOT_STATED is never clear | `approve`: the `LEAVER_READINESS_UNREADABLE` throw behind `if (false && …)` | H2 the approval is 502, nothing written — answered 200 (and H3 after it) |
| 4 | the RM of record blocks | `remoteSections`: `sections.add(rm);` removed | F1 the readiness names every blocker; F2 the refusal names each section |
| 5 | the leaver's sessions are ended | `approve`: `ended = sessions.endAllInCaller(…)` → `List.of()` | G2 the leaver's token is refused at the gateway; G3 every racing token refused; G5 no registered session live |
| 6 | the credential is never stored or read back | `approve`: also `loginOutcome.put("initialPassword", initial)` | B31 no read carries the credential; K1 not in the config store; K3 not in the audit trail |
| 7 | the minimum at approval | `approve`: `requireMinimum(s, end, "approved");` removed | E4 the count moved meanwhile: 409 ACCESS_ADMIN_MINIMUM — answered 200 |
| 8 | the registration re-reads the login row | `SessionRegistry.register`: `if (u == null \|\| !u.isActive())` → `if (u == null)` | G3 every token minted by a racing sign-in refused (27 minted, 1 refused); G5 |
| 11 | a person key only | `subject`: `if (PrincipalKind.byName(key) != null)` → `if (false && …)` | B3 a service key by its name 400 NOT_A_PERSON_KEY; B4 an API-client key by its name — both answered 200 |
| 9–10 | Tier 2 | — | not built (§7) |
| 12 | `AUTH_EXEMPT_PATHS` | — | no guard to prove: `auth.changePassword` calls `fetch` directly, outside the 401 interceptor (§7) |

Each run restored the file (`git checkout`), and the true code was rebuilt after the last one. M4 first crashed the
suite on the missing section; the read was made tolerant (`setdefault`), and the re-run fails F1 / F2 as checks.
M6's leaking build left a credential in one change row of the scratch store, which then failed B31 on M7, M8 and
M11 (B31 reads the whole register). It is residue of the deliberately broken build and was stripped from the scratch
store; the shipped code never writes it (K1 / K3 / B31 green on every true build).

## 5. Independent review

Two reviewers that did not write the code read `git diff <cut>..HEAD`: a code-quality / concurrency / test-honesty lens
and a security lens. The frontend files were read by the security lens only through `api.ts`; a frontend lens beyond
the UI-contract lint, the selftests and the browser suites did not run (stated, not hidden).

| Finding | Verdict | Action |
|---|---|---|
| The first session on an initial credential is not restricted server-side: its token carries the joiner's roles for up to 900 s | CONFIRMED, as designed (brief D4, Q4: a restricted session needs a gateway change outside this lane) | The guide overstated it ("can do nothing but set a new password"); corrected (`e020111`). Open question Q4 below |
| `changePassword` ended the other sessions one transaction each after the old token was revoked: a failure part-way left some alive | CONFIRMED | `SessionRegistry.endAllExcept`, one transaction under `login` (`1f0d8ec`); proved by C1b / C6b / C6c (`50ffa98`) |
| Sessions minted before this release have no registry row and are not ended by a leaver approval | CONFIRMED, known limit | Already stated in the approval answer (`limits.sessions`) and the guide §4; a per-subject "not before" is a follow-up |
| The owners' sections (tasks, RM book, transfers) are read before the approval's lock and not re-read | CONFIRMED, known window | Stated in every readiness answer (`window`) and the guide §5; the readiness the approval was decided on is stored on the change |
| Other services' `ActorDirectory` caches keep a leaver's roles until their TTL | CONFIRMED, pre-existing (the same as any ACTOR_ROLE approval through Master Data) | Follow-up: publish an invalidation on the bus (`ClusterCacheInvalidation`) on approval; not in this lane's anchors |
| A LEAVER proposed with no login, approved after a login appeared, would not hold the `login` lock | PLAUSIBLE, not reachable as built: a login row is created only by a JOINER approval, and a pending change blocks one for the same key | Recorded; follow-up: take the key from the live login inside the transaction |
| I1 / I2 (concurrent proposals / approvals) pass on SQLite even without the `user-admin` lock (the unique index and the status re-check catch the loser) | CONFIRMED (test honesty) | Recorded: the lock is proved only where the writer is not single; the two-instance PostgreSQL proof is a follow-up in `e2e_postgres_profile` |
| `propose` takes the `user-admin` lock on the raw key before validating it | CONFIRMED, harmless | No change |
| Self-approval, service / API-client / AI principals, the minimum under concurrency, credential leaks, the leaver / sign-in race, input validation | RULED OUT by the security lens | — |

**Co-edited hunks** (anchor text quoted from the diff):

| File | Anchor (the line each hunk follows) |
|---|---|
| `helix-common/.../rbac/ProtectedAction.java` | `API_CLIENT_REVOKE("api-client-revoke", Set.of("ACCESS_ADMIN", "CRO")),` |
| `config-service/.../service/MasterDataService.java` | the end of `applyLanguageDefaultSwitch(MasterRecord from, MasterRecord to, String requester, String approver,` (`return out;`); the `requireGlobal` lines untouched |
| `config-service/.../service/AuthService.java` | `public record LoginResult(String token, String actor, String displayName,` · `long ttl = loginSecurity.sessionSeconds(ttlSecondsOverride, defaultTtlSeconds);` · `SessionToken.Extra.steppedUp(System.currentTimeMillis()));` |
| `config-service/.../security/LoginSecurityService.java` | `return new Attempt(null, "INACTIVE");` |
| `config-service/.../api/AuthController.java` | `.body(auth.stepUp(authz.substring("Bearer ".length()).trim(), req.password(), ClientOrigin.of(http)));` |
| `config-service/.../service/TokenRevocationService.java` | `private final org.springframework.transaction.support.TransactionTemplate tx;` · `.info("purged {} expired session revocation(s)", n);` |
| `config-service/.../entity/AppUser.java` · `repo/AppUserRepository.java` | `private boolean active = true;` · `Optional<AppUser> findByUsername(String username);` |
| `frontend/src/screens.ts` | the `accessreport` entry ("User access and activity (Theme R): …") |
| `frontend/src/screen-loaders.ts` | `accessreport: () => import("./pages/AccessReport"),` |
| `frontend/src/workbenches.ts` | `T("accessreport")` in `wb-audit` |
| `frontend/src/case-stages.ts` | `accessreport: "modules",` |
| `frontend/src/role-scope.ts` | COMPLIANCE items (after "sign-off are compliance's own acts …"); `ROLE_QUICK` after `MODEL_RISK: ["rulepacks", "calibrationpreview"],` |
| `frontend/src/api.ts` | `STEP_UP_PATH,` (AUTH_EXEMPT_PATHS) · `expiresInSeconds: number; roles: string[];` (LoginResult) · `policy: () => call<any>("/config/api/auth/policy", "GET"),` (the end of `accessSecurity`; `userAdmin` follows) |
| `frontend/src/pages/Login.tsx` | `const r = await auth.login(username.trim(), password);` · `<Field label="User">` · `{card}` |
| `frontend/scripts/case-rules-selftest.mjs` | `const count = (p) => regKeys.filter((k) => S.JOURNEY[k] === p).length;` (92→93; modules 44→45) |
| `frontend/scripts/workbench-selftest.mjs` | the `wb-audit` tabs; `${placed.length} nav screens` (89→90) |
| `frontend/e2e/fixtures/nav-baseline.json` | `deltas._about` gains "(13) Lane d of week U4 …"; `"accessreport",` in each persona's `add` (demo.user, compliance.officer, cro, policy.officer) |
| `scripts/run_regression.py` | `("e2e_client_credentials", "OAuth2 client credentials (Theme R): …` |

## 6. Decisions taken

- **D-a. Who proposes, who approves.** Both ACCESS_ADMIN, a person, different people (`ActorIdentity.same`), never the
  subject. Compliance reads, never acts. Example: `config.admin` proposes a new analyst as a joiner; `config.admin`'s Approve
  is blocked and shows why, and `config.checker` (another access administrator) approves it.
- **D-b. The new password is checked before the current one**, so a weak choice never uses up a lockout attempt.
- **D-c. Unknown request keys are 400**, roles are non-empty for a JOINER / MOVER, a MOVER / LEAVER of a person who left
  is 409 `PERSON_LEFT` (their return is a JOINER of the same key), an exact-key miss is 404.
- **D-d. Revoked API clients are listed, not blocking**; unsigned rule-pack drafts are listed, not blocking (brief Q11);
  a report who has left does not block their supervisor.
- **D-e. A MOVER updates the login's display name** (the sign-in answer names the person as the register does).
- **D-f. A sign-in that lost the race to a leaver approval** has its token revoked in a committed transaction and is
  refused with the uniform words.
- **D-g. "Use another user name" on the sign-in page.** The persona list cannot hold a joiner, so the page offers a
  typed user name; its label avoids "Sign in", which every browser suite's login helper clicks.
- **D-h. Roles are entered as a comma-separated list** in the propose dialog (`useAction` has no multi-select field);
  the server validates each.
- **D-i. §J's rows-present proof** uses a cut-populated store when `UA_CUT_POPULATED_DB` is set, else derives the
  pre-lane shape from a copy of the live store (new tables and columns dropped, flyway rows 2.550 / 2.551 deleted).
  The lane's jar cannot boot below V2.551, so `e2e_flyway_migration` phase 1 cannot run it.
- **Changed outputs that are not byte-identical:** the sign-in page gains one button; the Governance & audit
  workbench gains one tab and four personas' sidebars one entry (the nav baseline delta (13)); config-service's
  ACTION_ROLE / ACTOR_ROLE listings gain the three seeds. Every seeded login's sign-in answer keeps exactly its keys (C10, J7).

## 7. What was cut

- **Tier 2 — the access review (Items 8–9), whole.** Not built: `ACCESS_REVIEW_MANAGE` / `ACCESS_REVIEW_DECIDE`,
  `V2.552`, `AccessReviewService`, its tab and suite §M. Reason: the lane's time went to Tier 1's verification; building
  it after the full regression would have needed a second one. What must follow: the brief's Items 8–9 as written,
  with a config version strictly above the config floor at that time (V2.552–V2.559 are
  unused here), the protected actions after `USER_ADMIN_APPROVE`, mutation proofs 9–10.
- **Mutation proof 12 (`AUTH_EXEMPT_PATHS`)** has no guard to prove: `auth.changePassword` calls `fetch` directly, so
  the 401 interceptor never sees the path; the entry is defensive, for a future caller through the shared client.
- **Seeder types written:** `ACTION_ROLE` (`user-admin-propose`, `user-admin-approve`) and `ACTOR_ROLE`
  (`system.user-admin`). No new master type.

## 8. Open questions for the owner

- **Q4. Restrict the first session to the password change** (at the gateway, from a token claim)? As built: the session
  is capped at 900 s and the screen asks first, but the token carries the joiner's roles. In plain terms: whoever
  holds the one-time password could, for 15 minutes, act as the new joiner without setting their own password.
- **Q-b. End a leaver's pre-release sessions too** (a per-subject "not before" the gateway checks)? As built: they end
  at their own expiry, at most the session cap.
- **Q-c. Push a leaver's role removal to every service's cache at once** (the invalidation bus)? As built: each
  service sees it within its directory cache life, as for any ACTOR_ROLE approval today.
- **Q-d (decided).** The owner chose to hand off without `ui_contract_sweep` and `ui_chains` (2026-12-25); the
  integrator's post-merge browser pass covers them. Watch the sign-in page there: this lane added a button to it.
- **Q11 (brief).** Retire a leaver's unsigned rule-pack drafts, and by which act? As built: listed, not blocking.

## 9. Proposed text for the integrator's files

**CLAUDE.md** — a new bullet directly after the bullet beginning
"**Sign-in is governed, audited and capped; an API client is a SERVICE principal on the same codec**" (Theme R):

> - **A person joins, moves and leaves only through user administration, two access administrators apart** (U4 lane d,
>   config `UserAdminService`, `/config/api/users`, V2.550 / V2.551, `docs/USER-ADMINISTRATION.md`). A JOINER /
>   MOVER / LEAVER is a `user_admin_changes` row proposed by a person holding `user-admin-propose` and approved or rejected by
>   a DIFFERENT one holding `user-admin-approve` (both ACCESS_ADMIN, step-up applies; never the subject; a service,
>   API-client or AI principal is 403 / `NOT_A_PERSON_KEY`); one PENDING change per person (`KeyedLock("user-admin",
>   key)` + a partial unique index); the records are written through `MasterDataService.applyUserChange` (maker =
>   proposer, checker = approver) and the change pins the ACTOR_ROLE / USER_HIERARCHY versions it read (409
>   `USER_CHANGE_STALE`). A joiner's initial credential is answered ONCE to the approver, hashed only, never logged or
>   audited, expires unused (`INITIAL_CREDENTIAL_EXPIRED`), and its first session lasts at most 900 s with
>   `passwordChangeRequired` — a screen rule, not a restricted token. Every built-in session is registered by jti
>   (`SessionRegistry`, under `login`, fail closed) before it is handed out; a LEAVER approval disables the login and ends
>   every registered session in its own transaction (`lockAll` of `master-records`, `user-admin`, `login`, then
>   `auth-revocation`); a session minted before V2.551 ends at its own expiry. A leaver is refused while an owner holds
>   their work: tasks, RM of record and transfers are read before the lock (NOT_STATED is 502
>   `LEAVER_READINESS_UNREADABLE`, never clear), reports / pools / API clients / pending approvals under it (409
>   `LEAVER_BLOCKED`); the act never writes `rmId`. ACCESS_ADMIN never falls below
>   `helix.user-admin.min-access-admins` (2), counted at approval under `master-records` (`e2e_user_admin`,
>   `user_admin_ui`).

**docs/DEPLOYMENT-HA-DR.md §4, invariants table** — directly after the row beginning
"| one PENDING default-language switch, and the two LANGUAGE records it rewrites moved together (Theme O, week 4) |" (`:124`):

> | one PENDING user change per person; ACCESS_ADMIN never below the minimum and a change applied only on the records it pinned; a leaver's registered sessions ended with the login disabled (U4 d) | config `UserAdminService.propose` / `approve`, `SessionRegistry.register` | `KeyedLock.lockAll` of `master-records` / `all`, `user-admin` / `<key>` and `login` / `<username>` as the first statement, then `auth-revocation` inside; `ux_user_admin_change_pending` (partial, both lines); a sign-in registers under `login` and re-reads the login row | `e2e_user_admin` I1–I3, E4, G1–G7 (on SQLite; the two-instance PostgreSQL proof is a follow-up) |

**docs/DEPLOYMENT-HA-DR.md §4, key map** — directly after the row beginning
"| default-language switch request / approve / reject (Theme O, week 4) |" (`:215`):

> | user change propose / approve / reject / withdraw; sign-in session registration; password change (U4 d) | `UserAdminService`, `SessionRegistry`, `AuthService.changePassword` | `master-records` / `all`, `user-admin` / `<actor key>`, `login` / `<username>` in one `lockAll`; `auth-revocation` always after `login`, never before |

**docs/FEATURE-COVERAGE.md** — two rows:

> | Joiner / mover / leaver with maker-checker; the leaver's work and sessions | `/config/api/users` (JOINER / MOVER / LEAVER, two access administrators, the leaver readiness from the owners, the sessions ended), Governance & audit → User Administration | Built (U4 d) |
> | One-time initial password and first-sign-in password change | approval answers it once; `POST /config/api/auth/password` | Built (U4 d); the first session is short, not restricted (Q4) |

**Read-only principal list** (`helix.reports.read-only-principals`, `ReadOnlyPrincipalGuard`): proposed — add
`system.user-admin` beside `powerbi.reader,system.report-reader`. It only reads (workflow tasks, counterparties,
transfers); no write path needs it. Not applied here (the guard is outside this lane's files).

**Timeout tuple:** none (`e2e_user_admin` runs in about 45 s, within the default 900 s).

**`requireGlobal` lines:** none (the lane adds no master type).

---

ASSUMPTIONS
- The reference count (256 / 20,639 at `a2b8c7a4`) predates the cut; the cut lists 258 suites, so the lane's +1 is
  read against that list, not against a re-run of the cut.

UNVERIFIED ITEMS
- The `user-admin` lock under two writers (PostgreSQL, two instances) — not run here.

OPEN QUESTIONS
- Q4, Q-b, Q-c, Q11 above.
