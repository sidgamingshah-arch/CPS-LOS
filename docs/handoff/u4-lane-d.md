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
| Seeder | config `seed/UserAdminSeeder` (`@Order(53)`) | ACTOR_ROLE `system.user-admin` (declared SERVICE) only. The ACTION_ROLE rows `user-admin-propose` / `user-admin-approve` are not this seeder's: `MasterSeeder` (:949) writes one ACTION_ROLE row per `ProtectedAction` enum value, so the two new enum values bring them |
| Role-cache push (round 2, Q-c) | config `client/RbacCachePushClient` (`config.user-admin-rbac-push`) | after an approval that removes a role commits, each of the eight services is told to drop its actor-directory cache; the outcome per service is on the answer (`rbacCachePush`), a failure stamped `USER_CHANGE_RBAC_PUSH_FAILED` |
| Base posture | `config/base-posture/in-force.d/u4-d.json` | the three seeds above, each with its reason |
| Screen | `frontend/src/pages/UserAdmin.tsx` (+ registry entries) | Governance & audit → User Administration: People and Changes tabs, propose dialogs, GateButtons with the SoD reason, the Readiness panel, the one-time credential dialog |
| First sign-in dialog | `frontend/src/SetPasswordDialog.tsx`, `pages/Login.tsx` | opens when `passwordChangeRequired`; the sign-in page gains "Use another user name" (typed entry) so a joiner who is not a demo persona can sign in |
| Suites | `scripts/e2e_user_admin.py` (§A–N, registered after `e2e_client_credentials`), `frontend/e2e/user_admin_ui.mjs` | see §4 |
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
0626c07 / 7dc3526 / 3055db2  round-1 handoff
--- round 2 (§10) ---
130eb55 Merge product/base (d94c71d7) into U4 lane d
b01085e U4 lane d round 2 (u4d-backend-1): credential custody refusal
d9fcf63 U4 lane d round 2 (u4d-backend-3): a mover cannot clear a supervisor
dd0e4f0 U4 lane d round 2 (u4d-backend-5): a mover's refusals name the mover
fefb862 U4 lane d round 2 (Q-c): push a removed role to every service's role cache
9a22f46 U4 lane d round 2: suite cases for the review's suite findings
2870221 U4 lane d round 2: the screen states the server's refusal; the credential dialog stays
dd31557 U4 lane d round 2: the guide and the suite description
5377db2 U4 lane d round 2: full regression report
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

This section is the round-1 record; round 2's counts are in §10.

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
| Other services' `ActorDirectory` caches keep a leaver's roles until their TTL | CONFIRMED, pre-existing (the same as any ACTOR_ROLE approval through Master Data) | Built in round 2 (owner Q-c): the role-cache push after the commit (`fefb862`, suite §N). A generic Master Data approval still pushes nothing |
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
| `frontend/scripts/case-rules-selftest.mjs` / `workbench-selftest.mjs` totals (note) | The totals here (journey 93 / modules 45 / nav screens 90) are right for this lane alone. U5 lane e adds one screen too (94 / 46 / 91); the integrator resolves the merge of these counts and of the nav-baseline deltas |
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
- **Seeder types written:** `UserAdminSeeder` writes only `ACTOR_ROLE` (`system.user-admin`). The `ACTION_ROLE` rows
  (`user-admin-propose`, `user-admin-approve`) come from the `ProtectedAction` enum through `MasterSeeder` (:949). No new
  master type.

## 8. Open questions for the owner

The owner answered Q4, the pre-release sessions, Q-c and Q11 (2026-12-25); the integrator's round 2 then put Q-c in this
lane and left Q4 and Q11 to the owner's next step.

- **Q3. Who receives the initial credential** (follow-up)? As built: the approver, once. Because that person can sign in
  as the joiner and, in that first session, set the joiner's password and keep the identity (Q4), round 2 adds a
  **custody link**: the joiner and that approver may never decide a change the other proposed (round 2) nor a change
  about the other (round 3), in either direction, for good (403 `credential custody`,
  `UserAdminService.requireNoCredentialCustody`). Either may still propose such a change; a third person decides it.
  A sealed hand-over of the credential straight to the joiner (the approver never sees it) would close the gap
  everywhere, this gate and all the uncovered ones below. **Not transitive** (round 3, ND4): if the holder Ravi
  approved Meera and Meera later approves Arun, Ravi and Arun are not linked, though Ravi could reach Arun through
  Meera's identity; chaining it would refuse ever-growing sets of people on a link nobody can see, so it is left to
  the sealed hand-over. **Not covered**, and named so nobody assumes it is: master-data
  maker-checker (the pair can still be maker and checker of one ordinary master record), rule-pack sign-off, and every
  other service's segregation-of-duties check (CAD, pricing, decisions …). Example: Ravi approved Meera's joiner; Ravi
  cannot approve Meera's user-administration proposal, but could still check a Master Data record Meera made.
- **Q4. Restrict the first session to the password change** — owner: **Yes**, not built here (the integrator assigned it
  to the owner's next step: it needs a token claim the gateway enforces). As built: each session on the initial
  credential is at most 900 s, but the credential signs in again for up to 72 hours until it is changed or expires, and
  in the first session the holder can set the joiner's own password and keep the identity. In plain terms: whoever
  holds the one-time password can become the joiner, not just act for 15 minutes.
- **Q-b. End a leaver's pre-release sessions too** — owner: let it be, the product is not yet deployed, so there are
  no pre-release sessions to end. Unchanged: they would end at their own expiry.
- **Q-c. Push a removed role to every service's cache at once** — owner: **Yes**, **built in round 2**: after the
  approval commits, every LEAVER and every MOVER whose roles lose one is pushed to the eight services' actor-directory
  caches; each outcome is on the answer, a failure is logged and audited and never blocks the approval (guide §4).
  What it does not cover: under oidc / ldap the push is not delivered (each service asks a bearer and the push carries
  none: eight FAILED, the role ends at each cache life, 5 s by default; round 3, ND2); a MOVER that only narrows the
  org unit pushes nothing (round 3, ND3: the push is decided by roles, and no service on this branch reads an org unit
  for access — U3 lane b's unit scope is not here; once it is, a narrowed unit should push too; *integrator, batch 3:
  done after the U3b merge — a MOVER whose org unit changes in any way is pushed through the same path, and
  `e2e_user_admin` §N proves a narrowed unit reaches a unit-scoped read at once*); a service that could
  not be told keeps the old roles until its own cache life; a second
  instance of a service on PostgreSQL relies on that service's own invalidation bus (its endpoint publishes it); a
  generic Master Data ACTOR_ROLE approval pushes nothing (as before).
- **Q-d (decided).** The owner chose to hand off without `ui_contract_sweep` and `ui_chains` (2026-12-25); the
  integrator's post-merge browser pass covers them. Watch the sign-in page there: this lane added a button to it.
- **Q11. A leaver's unsigned rule-pack drafts** — owner: **retired**, not built here (assigned to the owner's next step:
  no act retires a draft today). As built: listed, not blocking.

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
>   `passwordChangeRequired` — a screen rule, not a restricted token. The approver answered a joiner's credential and
>   that joiner never decide a change the other proposed nor a change about the other (403 `credential custody`, both
>   directions, for good; not transitive; no other maker-checker reads the link). A MOVER cannot clear a supervisor (`hierarchy: null` 400). Every built-in session is registered by jti
>   (`SessionRegistry`, under `login`, fail closed) before it is handed out; a LEAVER approval disables the login and ends
>   every registered session in its own transaction (`lockAll` of `master-records`, `user-admin`, `login`, then
>   `auth-revocation`); a session minted before V2.551 ends at its own expiry. A leaver is refused while an owner holds
>   their work: tasks, RM of record and transfers are read before the lock (NOT_STATED is 502
>   `LEAVER_READINESS_UNREADABLE`, never clear), reports / pools / API clients / pending approvals under it (409
>   `LEAVER_BLOCKED`); a MOVER that removes RM is refused the same way under its own codes (409
>   `ROLE_STILL_EXERCISED`, 502 `ROLE_STILL_EXERCISED_UNREADABLE`); the act never writes `rmId`. After an approval that
>   removes a role commits, each of the eight services' actor-directory caches is told to drop it
>   (`RbacCachePushClient`, `POST /api/governance/rbac/cache/invalidate`, no X-Actor); each outcome is on the answer as
>   `rbacCachePush`, a failure logged and stamped `USER_CHANGE_RBAC_PUSH_FAILED`, never blocking or rolling back the
>   approval. ACCESS_ADMIN never falls below `helix.user-admin.min-access-admins` (2), counted at approval under
>   `master-records` (`e2e_user_admin`, `user_admin_ui`).

**docs/DEPLOYMENT-HA-DR.md §4, invariants table** — directly after the row beginning
"| one PENDING default-language switch, and the two LANGUAGE records it rewrites moved together (Theme O, week 4) |" (`:124`):

> | one PENDING user change per person; ACCESS_ADMIN never below the minimum and a change applied only on the records it pinned; a leaver's registered sessions ended with the login disabled (U4 d) | config `UserAdminService.propose` / `approve`, `SessionRegistry.register` | `KeyedLock.lockAll` of `master-records` / `all`, `user-admin` / `<key>` and `login` / `<username>` as the first statement, then `auth-revocation` inside; `ux_user_admin_change_pending` (partial, both lines); a sign-in registers under `login` and re-reads the login row | `e2e_user_admin` I1–I3, E4, G1–G7 (on SQLite; the two-instance PostgreSQL proof is a follow-up) |

**docs/DEPLOYMENT-HA-DR.md §4, key map** — directly after the row beginning
"| default-language switch request / approve / reject (Theme O, week 4) |" (`:215`):

> | user change propose / approve / reject / withdraw; sign-in session registration; password change (U4 d) | `UserAdminService`, `SessionRegistry`, `AuthService.changePassword` | `master-records` / `all`, `user-admin` / `<actor key>`, `login` / `<username>` in one `lockAll`; `auth-revocation` always after `login`, never before |

**docs/FEATURE-COVERAGE.md** — two rows:

> | Joiner / mover / leaver with maker-checker; the leaver's work and sessions | `/config/api/users` (JOINER / MOVER / LEAVER, two access administrators, the leaver readiness from the owners, the sessions ended), Governance & audit → User Administration | Built (U4 d) |
> | One-time initial password and first-sign-in password change | approval answers it once; `POST /config/api/auth/password` | Built (U4 d); the first session is short, not restricted (Q4) |

**Read-only principal list** (`helix.reports.read-only-principals`, `ReadOnlyPrincipalGuard`):
`system.user-admin` holds `REPORT_READER_SERVICE`, so the guard already refuses it every write (seen in round 2: its
first role-cache push was answered 403 `READ_ONLY_PRINCIPAL` by every service, which is why the push carries no
X-Actor, like every other caller of that endpoint). Listing it by name as well is still worth it: the name list holds
during a directory outage, when the guard skips the role check. Proposed, not applied (the guard's default is outside
this lane's files): `powerbi.reader,system.report-reader,system.user-admin`.
*Integrator (batch 3):* applied as proposed. `system.user-admin` only reads (one GET in `UserAdminReadClient`; the
role-cache push carries no X-Actor), so the guard's default list now names it; no deployment file sets the property.

**Timeout tuple:** none (`e2e_user_admin` runs in about 45 s, within the default 900 s).

**`requireGlobal` lines:** none (the lane adds no master type).

## 10. Round 2 — integration review

The integrator's review at `3055db26` (round 2). `origin/product/base` (`d94c71d7`) merged first (`130eb55`, a clean
auto-merge). Each CONFIRMED finding was fixed on this branch, minimal, one commit per finding or tight group; each suite
finding has the case that would have caught it, proved by a mutation. The integrator assigned Q-c to this lane and Q4 /
Q11 to the owner (§8).

### Findings, changes and proofs

| Finding | Change | Commit | Proof |
|---|---|---|---|
| u4d-backend-1 — the approver answered a joiner's credential could later approve the joiner's proposals (and the reverse): one person on both sides | `requireNoCredentialCustody`: either direction 403 `credential custody`, for good; guide §3, handoff Q3 | `b01085e` | D10–D19; M13 |
| u4d-backend-2 — `gateway_refuses` probed `/config/api/auth/me`, which config-service refuses itself: it never proved the gateway | probe `GET /workflow/api/tasks/subject?...` with the bearer and no X-Actor: 401, body exactly `{status, error, message}`, "Token revoked"; `/auth/me` kept as a second check; C6, C6b, G2, G3 | `9a22f46` | M18 (gateway rebuilt) |
| u4d-backend-3 — a MOVER `hierarchy: null` read APPLIED while the old supervisor stood | 400 at proposal; the Move dialog's first option is "Unchanged (<current>)", no "No supervisor", hierarchy sent only for a different supervisor | `d9fcf63` | D9b; M14 |
| u4d-backend-4 + docs-3 — the guide said Master Data is blocked while a change is pending; bodies, lock order, session count, Q1 gap undocumented | guide §1 / §2 / §4 rewritten (STALE / PENDING_RECORDS, bodies per kind, lock order, change-view count, the D1 statement, "through this act") | `dd31557` | doc |
| u4d-backend-5 — an RM-removing MOVER was refused with the LEAVER's codes | 409 `ROLE_STILL_EXERCISED`, 502 `ROLE_STILL_EXERCISED_UNREADABLE`; LEAVER unchanged; guide §5 | `dd0e4f0` | F2b / F2c, H4; M15, M16 |
| u4d-backend-6 + docs-12 — K3 passed on any answer; private dirs never scanned; L1 / J6 weak | K3 reads three audit queries, 200 and non-empty; K2b / K2b' / K2c scan each private dir's logs and store before removal; L1 equals C7's words; J6 reads `/api/schema/health` | `9a22f46` | M22, M23 (private jar only), M24 |
| u4d-ui-suites-docs-4 — §F did not cover pools, transfers, pending approvals or sessions | §F as the review asked (pool, claimed task, pending ASSIGN, pending record, a signed-in leaver; F3 byte-identical across the refusal; each cleared by its own act; F6 / F8) | `9a22f46` | M19. The second asked mutation ("the approval completes or reassigns the task") is **not proved**: by F5 the task is completed by the leaver, so no product line in the approval can reach it, and making one would add a workflow write path to the act; F8 reads the task by its own GET (200) and compares it byte for byte across the approval |
| u4d-ui-suites-docs-5 — §J's fallback breaks on a store that holds a later migration | out-of-order for that path only, with a NOTE; J1 labelled by the path; and run once on a real cut-populated store | `9a22f46` | S1 (control), S2; cut-populated run below |
| u4d-ui-suites-docs-6 — the screen showed "Already decided" over the server's sentence | `conflict: (m) => m` on every act; the last 409 / 400 sentence in the Refused notice; browser step 5 | `2870221` | U1 |
| docs-7 — the credential dialog could be dismissed by Escape or the scrim | `dismissable={false}`, the note says it is not shown again; browser step 3 | `2870221` | U2 |
| docs-8 — no browser proof of a server refusal inside the set-password dialog | browser step 4b | `2870221` | U3 |
| docs-9 — maker / checker and org unit not asserted on the records | B28 / B29 / D2 / D7, J1 at the vocabulary's first unit, D2b | `9a22f46` | M20 |
| docs-10 — a crash or exit could leave private JVMs running and the run silent | `atexit` stops every private JVM; an uncaught error is a stated FAIL, exit 1 (`sys.excepthook`, the module-level equivalent of wrapping the body in try / except) | `9a22f46` | M21: ABORT stated, no java PID left |
| docs-11 — the private minimum 4 broke when the shared stack held a third holder | minimum = holders + 2, clamped to 10 (a stated FAIL above it); E3–E5 derive from it | `9a22f46` | S3 |
| docs-13 — §1 / §7 said UserAdminSeeder writes the ACTION_ROLE rows | corrected: they come from the enum via `MasterSeeder` (:949) | this commit | doc |
| docs-15 — the selftest totals clash with U5 lane e | §5 note: right for this lane alone; the integrator resolves the merge | this commit | doc |
| docs-16 — dates printed raw | `fmt.dateTime` | `2870221` | browser green |
| docs-17 — check 1 passed on a name anywhere on the page | check 1 reads the table's rows, the reader's own included | `2870221` | U4 |
| Q-c (owner: Yes) — push a removed role to every service's cache | `RbacCachePushClient` through the eight existing `*_SERVICE_URL`s (no new host, so no airgap posture row), named `HelixRestClients` client, after the commit, every LEAVER and every role-losing MOVER, outcome per service on the answer, failure logged and audited `USER_CHANGE_RBAC_PUSH_FAILED`, never blocking; limitsNote, guide §4, §8 corrected; `HTTP-CLIENT-INVENTORY` regenerated | `fefb862` | N0–N6 on a private risk-service with `-Dhelix.rbac.cache-ttl-seconds=600` reading a private config (all twelve `*_SERVICE_URL`s pinned); M17 |
| Refuted: docs-1, docs-2, docs-14, part of docs-12 | no change | — | — |

**Found by the new case itself.** N3 first failed: the push went as `system.user-admin`, which holds
`REPORT_READER_SERVICE`, so every service's `ReadOnlyPrincipalGuard` answered 403 `READ_ONLY_PRINCIPAL`. The push now
carries no X-Actor, like every existing caller of that endpoint, and quotes a failure through `UpstreamErrors.reason`.

### Mutation table (each applied, rebuilt where it is product code, the suite run, then restored)

| Mutation | Finding | Checks red |
|---|---|---|
| M13 custody check deleted | u4d-backend-1 | D11, D12, D13, D14, D15, D16, D18 (both directions answer 200) |
| M14 hierarchy null accepted (pre-fix line restored) | u4d-backend-3 | D9b (proposal 200) |
| M15 mover 409 code back to LEAVER_BLOCKED | u4d-backend-5 | F2b |
| M16 mover 502 code back to LEAVER_READINESS_UNREADABLE | u4d-backend-5 | H4 |
| M17 the push skipped | Q-c | N3, N4, N5 |
| M18 gateway RevocationCache.isRevoked returns false (gateway rebuilt) | u4d-backend-2 | C6, C6b, G2, G3 (the workflow probe answers 200; /auth/me alone still 401) |
| M19 pools section non-blocking | u4d-ui-suites-docs-4 | F1, F2 |
| M20 nextRolePayload drops orgUnit | docs-9 | B28, D2, D2b |
| M21 the tasks section deleted | docs-10 | F1, F2, then ABORT (uncaught KeyError → stated FAIL, exit 1); no java PID left afterwards |
| M22 the expired refusal reworded | docs-12 | L1 |
| M23 log.info of initialPassword, jar of the private boots only (shared config on the unmutated jar) | docs-12 | K2b (config.log of the private dir) |
| M24 decision_comment removed from V2.550 (SQLite) | docs-12 | J6 (SCHEMA_DRIFT on UserChange); E2 also (the copied store's checksum no longer matches) |
| S1 control: a 2.552 history row planted in the §J copy, fix in place | docs-5 | none: J1 "booted out-of-order (applied above 2.551: 2.552)", NOTE printed, 156/0 |
| S2 the same row, the out-of-order path removed | docs-5 | J1 |
| S3 a third ACCESS_ADMIN holder planted in the private copy only | docs-11 | E3 (round 2's fix: the minimum still read the shared stack; re-recorded in §11 after round 3's fix) |
| U1 the Refused notice shows only 403 refusals again | docs-6 | browser 5 |
| U2 credential dialog dismissable | docs-7 | browser 3 (then the run stops: the dialog is gone) |
| U3 SetPasswordDialog calls onCancel in its catch | docs-8 | browser 4b (then the run stops) |
| U4 the reader's own row filtered from the people table | docs-17 | browser 1 |

Cut-populated §J: scratch checkout of 0e5bdbc1, config-service built and booted once on an empty data dir (flyway 15 rows to 2.85, 26 logins, 699 master records), then UA_CUT_POPULATED_DB=<its config.db>: e2e_user_admin 156/0, J1-J7 green, J3 "every login row (26)".

M13's run aborted early and left a custody joiner holding ACCESS_ADMIN on the scratch store, which then broke E3 in the
next runs under the old fixed minimum of 4: that is docs-11's failure seen live, and the reason the minimum is now
derived. After every mutation the true code was rebuilt (`recfg.sh` / `regw.sh`) before the next step.

### Counts

| Check | Result |
|---|---|
| `mvn -DskipTests -Dmaven.compiler.release=21 clean package` after the last code change | EXIT 0 |
| `e2e_user_admin` on the true code | 156 / 0 (was 128 / 0) |
| `e2e_user_admin` with `UA_CUT_POPULATED_DB` (a scratch checkout of `0e5bdbc1`, config-service built and booted once on an empty data dir: flyway to 2.85, 26 logins, 699 master records) | 156 / 0; J1 "boots over a store populated by the cut's jar", J3 "every login row (26)" |
| `user_admin_ui.mjs` | 20 / 0 (was 18 / 0) |
| Static guards | `check_migration_parity` OK · `check_http_client_timeouts` OK · `airgap_check` 23 / 0 · `check_masters_catalogue` OK · `check_client_content` 0 hits · `check_pinned_supply_chain` OK · `check_deploy_templates --selftest` 172 / 0 · `e2e_base_posture --selftest` 26 / 0 |
| Frontend | `tsc --noEmit` clean · `ui-contract-lint --strict` 0 violations · lint / case / workbench / screens / nomenclature / i18n / rtl selftests ok |
| **Full `run_regression.py`** (fresh store, alone on the stack) | **262 suites, 21,356 passed, 0 failed, PASS, 84.6 min** (report `regression-reports/20261225T154911`, stamped `6013f0d`, the draft handoff, on the jars of `dd31557`). Against the reference (261 / 21,200 at `fbbfb684`): +1 suite, +156 assertions, exactly `e2e_user_admin` |
| Named suites in that run | `e2e_user_admin` 156/0 · `e2e_login_hardening` 94/0 · `e2e_client_credentials` 115/0 · `e2e_auth_session` 44/0 · `e2e_security_extras` 86/0 · `e2e_rbac_config` 7/0 · `e2e_governance_posture` 135/0 · `e2e_cache_invalidation_bus` 63/0 · `e2e_org_hierarchy` 149/0 · `e2e_rm_reassignment` 53/0 · `e2e_airgap_check` 84/0 |
| `e2e_base_posture --live` | 31 / 0 on a fresh, untouched stack (as in round 1). Run on the store the regression had just used it is 29 / 2: `e2e_bahrain_pack` signs and activates BH-CBB packs during the run, which the live audit rightly reports; not a lane finding |

**Not run here, with the exact command for whoever can:** `ui_contract_sweep` / `ui_chains` (owner Q-d:
`node frontend/e2e/contract_fixtures.mjs && node frontend/e2e/ui_contract_sweep.mjs && node frontend/e2e/ui_chains.mjs`
against Vite on :5173 and the gateway on :8080), and the two-instance PostgreSQL proof of the `user-admin` lock
(`python3 scripts/e2e_postgres_profile.py`, once a case for it is added).

## 11. Round 3

The integrator's round-3 review of `299f9bc9` (READY_WITH_FOLLOWUPS). Nothing merged from product/base this round. Commits:

```
88e9346 U4 lane d round 3 (ND1): the custody link also stands between the checker and the change's subject
8a54982 U4 lane d round 3 (docs-11): the private minimum counts the holders in the copy it boots on
8db3733 U4 lane d round 3 (ND2, ND3): the oidc / ldap note says the role-cache push is not delivered
24a7e55 U4 lane d round 3 (ND5): the private config reboot retries on a port taken meanwhile
ddbd45e U4 lane d round 3 (ND6): F2 matches the transfer item as the refusal renders it
(this handoff is the last commit)
```

| Item | Change | Commit | Proof | Mutation (product rebuilt, suite run, restored) |
|---|---|---|---|---|
| 1 ND1 — custody checked between proposer and checker only | `requireNoCredentialCustody` also takes the change's subject: the holder may not decide a change about the joiner, nor the joiner a change about the holder (403 `credential custody`, the joiner change ref, segregation of duties, the sentence worded for the subject); the joiner change is never matched against itself (it would answer B32's "not pending" with custody). Guide §3, Q3, §9, the suite description | `88e9346` | D20a (ADMIN proposes a mover about CHECKER, A2 approves) and D20b (ADMIN proposes a mover about A2, CHECKER approves): each 403 `credential custody` naming the change and segregation of duties, history unchanged, then withdrawn; D19 now has CHECKER propose A2's leaver and ADMIN approve it | M25, the round-2 method back: D20a and D20b red (both approvals 200), and Z2 red as well (the applied probe changed `config.checker`'s record) |
| 2 docs-11 (FIXED_WEAKLY) — the minimum read the shared stack, not the copy | the holders are counted in the copy's `config.db` by `accessAdminHolders`' rule (ACTIVE ACTOR_ROLE, not a service by name, not declared SERVICE / AI_AGENT, no AI_AGENT role); E2 also checks the private `accessAdmins` equals that count | `8a54982` | S3 re-recorded: `UA_PLANT_COPY_ADMIN=1` plants a third holder in the copy before the boot: E2 "minimum 5 (3 holders in the copy + 2)", E3 green, 158 / 0 | S4, the shared-stack count back with the plant in place: E3 red (the leaver is accepted, 200) |
| 3 ND2 — the oidc / ldap note claimed the push is in force | limitsNote and guide §4: under oidc / ldap the push is not delivered (each service asks a bearer, the push carries none), a removed role takes effect at each service's cache life (`helix.rbac.cache-ttl-seconds`, 5 s by default) | `8db3733` | text only | — |
| 4 ND3 — an org-unit-only mover is not pushed | recorded: Q-c "does not cover" and guide §4 (the push is decided by roles; no service on this branch reads an org unit for access, U3 lane b's unit scope is not here) | `8db3733` and this commit | — | — |
| 5 ND4 — custody is not transitive | recorded in Q3 with the reason | this commit | — | — |
| 6 Q3 wording | Q3 and guide §3: the holder can set the joiner's password and keep the identity (Q4's wording); a sealed hand-over of the credential to the joiner closes the gap everywhere | `88e9346` and this commit | — | — |
| 7 ND5 — cport unbound during the private risk boot | when config does not come up and its log since that try says the port is in use, both are stopped and booted again on a new port, at most three tries, with a NOTE | `24a7e55` | `UA_HOLD_CPORT=1` holds the first port during the first try: "port … was taken; booting both again (try 2)", L0 green, 158 / 0 | S5, one try only with the port held: L0 red |
| 8 ND6 — `TR_REF in m` passed on any digit run | F2 matches `ownershipTransfers: 1 (<ref>;` as `blockingSummary` renders it | `ddbd45e` | F2 green | M26, the item's ref set to the fixed text `TRANSFER` (the section still listed): F1 and F2 red |
| 9 ND7 — handoff layout | the cut-populated §J paragraph moved below the mutation table; S3's row points here | this commit | — | — |

**What ND1 means for the people using it.** Whoever approved a person's account and saw the first password can never
approve a later change about that person (a move, a departure), and that person can never approve a change about
them. With only two access administrators nothing locks: the holder PROPOSES the change and the other approves it.
Example: Ravi approved Meera's account. To move Meera, Ravi proposes the move and Priya approves it; if Priya
proposes it, Ravi cannot approve it, and a third administrator would. The suite now does the same with its own
people: J1's and FR's joiners are proposed by CHECKER and approved by ADMIN (B24, B28, B29, B32 follow), and the
D11–D18 probes run on a person joined without a login (`{P}.ou`), so the subject link does not overlap the proposer
link they prove.

**Results** (on a fresh `HELIX_DATA_DIR`, `run-all.sh`, config-service rebuilt with `mvn -q -o -DskipTests
-Dmaven.compiler.release=21 -pl config-service -am package`; helix-common untouched):

| Check | Result |
|---|---|
| `py_compile` of the suite and `run_regression.py` | ok |
| `e2e_user_admin` on the true code, after the last mutation was restored and rebuilt | **158 / 0** (was 156: D20a, D20b) |
| the same with `UA_PLANT_COPY_ADMIN=1 UA_HOLD_CPORT=1` | 158 / 0 |
| `check_client_content` (hard), commit-message check | 0 hits, none |
| frontend lint / selftests, `check_migration_parity` | not run: no frontend file or migration changed |
| full regression | not re-run (the integrator runs it at merge) |

**Residue on the scratch store, recorded.** Each M25 run applied the D20a probe, so that scratch store's
`config.checker` record carries a probe display name (Z2 caught it). The shipped code cannot do this. With two
administrators it cannot be put back through this act (the proposer cannot approve, and CHECKER cannot approve a
change about themselves). The store is disposable. D20's display names now carry the run id, so a later run does not
propose an empty change. A failed D20a no longer stops the run before D20b, since its withdraw is not `must()`.

The open rbac cache-invalidate door (the owner question) is unchanged.

## 12. Round 4

The integrator's round-4 review of `65dd60b1` (READY_WITH_FOLLOWUPS): one item. No product code changed, so nothing
was rebuilt; the stack ran the round-3 jars (config-service at `65dd60b1`) with Vite on :5173.

```
35229f0 U4 lane d round 4 (ND8): the browser suite's cleanup respects credential custody and is checked
(this handoff is the last commit)
```

**ND8.** Step 3 has config.checker approve the browser joiner (with a login), so since `88e9346` config.checker holds
its credential custody, and the cleanup's leaver (config.admin proposes, config.checker approves) was refused 403
`credential custody`. The catch printed only a NOTE, so the run read green while it left the joiner ACTIVE with a
working login and a leaver nobody could approve. Now `applyChange` takes a proposer and an approver (default today's
pair). In the cleanup, config.checker proposes the joiner's leaver and config.admin approves it (as `e2e_user_admin`
D19). BR keeps today's pair, since it was joined without a login. Each person's ACTOR_ROLE history is re-read and
checked (`cleanup: <k> ends as a leaver`; an empty history passes), the joiner's answer is checked to be
`outcome.login === "DISABLED"`, and an exception is a FAIL before the count, so the exit code turns red.

| Run | Result |
|---|---|
| `node --check frontend/e2e/user_admin_ui.mjs` | ok |
| `cd frontend && node e2e/user_admin_ui.mjs` with the fix | **23 / 0**, exit 0 (the three cleanup checks PASS) |
| mutation A: the old pair back for the joiner's leaver (config.admin proposes, config.checker approves) | 21 / 1, exit 1: `cleanup: uaui….joiner ends as a leaver` FAIL naming `credential custody` (the exception check) |
| mutation B: the joiner's leaver call skipped | 21 / 1, exit 1: `cleanup: uaui….joiner ends as a leaver` FAIL, the latest payload still `roles: ["ANALYST"]` (the history check) |
| restored, run again | 23 / 0, exit 0 |
| `python3 scripts/e2e_user_admin.py` | **158 / 0** |

**Residue, recorded.** Each mutation run leaves its browser joiner ACTIVE (ANALYST, with a working login) on this
session's scratch store: `uaui449030.joiner` (A, plus its PENDING leaver nobody can approve) and `uaui466150.joiner`
(B). The store is disposable; no shipped path leaves one.

Not touched, as instructed: ND3 (the integrator's, after own-unit reads merge), and ND1's subject-side strictness, ND4
and the rbac cache-invalidate door (the owner's).

---

ASSUMPTIONS
- Round 2's reference is product/base report 20261225T093652 at fbbfb684 (261 suites, 21,200 passed); the merge
  brings this lane's one suite on top, so 262 is expected.
- The push's eight targets are the services that hold an `ActorDirectory` cache through the existing
  `*_SERVICE_URL`s; config-service drops its own cache in-process, and the gateway holds none.

UNVERIFIED ITEMS
- Round 3's intermediate commits were not each run; the suite was run on the final tree (158 / 0) and with each mutation.
- The `user-admin` lock under two writers (PostgreSQL, two instances) — not run here.
- The cache push on PostgreSQL with several instances of one service: the push reaches the instance the URL lands on,
  and the existing rbac bus carries it to the others (F4); proved on SQLite only (§N).
- `ui_contract_sweep` / `ui_chains` — not run (owner Q-d).

OPEN QUESTIONS
- Q4 (restrict the first session) and Q11 (a leaver's unsigned drafts): the owner's, not built (§8).
- Q-b, Q-d as in §8.
