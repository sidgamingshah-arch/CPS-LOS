# Fast build, week U4, lane d: brief

Read `docs/handoff/u4-brief-common.md` first. Its rules bind this lane, and where this brief and it differ, it wins. It carries forward the earlier common briefs' rules: branch from `<cut>`; clean build when `helix-common/` changes; every migration with its PostgreSQL twin, above the floor; no client named anywhere; the shared hot files edited only at the anchors named here; `e2e_lifecycle_rekyc` stays last.

**Lane d: user administration.** It covers:
- **Joiner, mover, leaver as one governed act.** A person's access is a set of records today: the ACTOR_ROLE record (roles, display name, the optional `orgUnit`), the USER_HIERARCHY record (supervisor, department, role label) and, for built-in sign-in, the `app_users` login row. No API creates or disables the login row; `UserSeeder` writes them at boot. This lane adds ONE act that changes them together.
  - A person holding ACCESS_ADMIN proposes the change with a reason.
  - A DIFFERENT person holding ACCESS_ADMIN approves or rejects it. Neither may be the person the change is about.
  - On approval, every record moves in one transaction.
- **The login row.** It is created and disabled only through the act. A joiner's initial credential is shown ONCE, to the approver, and only its hash is kept. It expires if unused. The first session on it is short. The person sets their own password.
- **A leaver leaves cleanly.** Approval is refused while the person still holds work; each blocker is listed with its source. Blockers:
  - open tasks assigned to them;
  - counterparties they are RM of record for, and ownership transfers waiting on them (moved only through the existing reassignment handshake, never by this act);
  - people who report to them;
  - pools, API clients and pending approvals they hold.
  - On approval the login is disabled, every role is removed, and every live built-in session they hold is ended.
- **An access-review campaign** (Tier 2). A reviewer certifies or revokes each person's roles. A revocation is a maker-checker act. The campaign states its coverage, and an undecided item is never counted as certified.
- **A new screen**, User Administration, under the UI contract.

**No figure moves.** No rating, price, capital, ECL, limit, exposure, routing, status, spread, counterparty or task field is written. Every write is in config-service. The lane calls no model.

**What stays as it was.**
- The 26 seeded demo logins sign in exactly as before, and their login answer keeps its keys.
- The generic Master Data path for ACTOR_ROLE and USER_HIERARCHY is unchanged (decision D1).
- With nobody using the new screen, base behaviour is unchanged.

**Branch, block, handoff.** Branch `claude/ubi-u4-d-user-admin`. Block `550`–`559`:
- config `V2.550` (the change register), `V2.551` (login lifecycle columns and the session registry) and, with Tier 2, `V2.552` (access review). Each has its PostgreSQL twin.

No other service has a migration. Config seeder `@Order(53)` (one ACTOR_ROLE: the lane's read-only service principal). Suites:
- `e2e_user_admin` (API);
- `frontend/e2e/user_admin_ui.mjs` (browser, run against a running Vite like `access_report_ui.mjs`, not registered).

Handoff `docs/handoff/u4-lane-d.md`. Depends on U1 lane f (ACTOR_ROLE `orgUnit`, `OrgStructureValidator`), which is on the cut.

**What this lane builds on.** Anchors were read at product/base `cd91fc72`. Re-check each one verbatim at `<cut>`.

- **Floors** (both lines, Flyway numeric order).
  - config `db/migration` and `db/migration-postgres` both top out at `V2.290__o_language_default_switches.sql`. The PostgreSQL line's baseline is `V2.85__postgres_baseline.sql`.
  - `V2.550` is above the floor. U4 lanes a–c have lower blocks (520–549). If any of them writes a config migration, it sorts below this one. That is safe only because the week reaches `main` as one pull request, and the merged regression runs on a fresh data directory. `ls` both lines again at `<cut>`.
- **Seeder orders.** Taken: 20–37, 40, 42, 43 and 60. U3 claims 44–49. U4 claims 50–55 in lane order; this lane's is 53, and it needs it (Item 5).
- **Who may change access today** (config `service/GovernanceControlAuthority.java`).
  - `GOVERNED_TYPES` (`:68-71`) holds ACTOR_ROLE, ACTION_ROLE, ASSIGNMENT_POOL, LOGIN_POLICY, API_CLIENT and GOVERNANCE_POSTURE. USER_HIERARCHY is NOT one of them.
  - Maker and checker each hold ACCESS_ADMIN (`:74`, `:77`, `:80`).
  - `requireMaker(type, key, actor)` (`:140-146`) and `requireChecker(record, actor, decision)` (`:152-158`) refuse a system / AI principal, a non-holder, and the subject of an ACTOR_ROLE record.
  - `requireApprovableMaker` (`:165-193`) re-verifies the maker at approval.
  - The rule is applied inside `MasterDataService.approve` (`:158-207`): lock `:160`, maker ≠ checker, then `:172-173`.
  - Only two people hold ACCESS_ADMIN as seeded: `config.admin` and `config.checker` (`MasterSeeder.java:922-923`).
- **The person gate with step-up** (config `security/AccessAdminAuthority.java`).
  - `requirePerson` (`:46-66`): 400 with no actor. 403 `forbiddenAutonomy` for an API client, a `system.*` name, an AI_AGENT holder, or an identity declared SERVICE / AI_AGENT.
  - `require(actor, action, act)` (`:69-78`) checks the ENUM's role set, so an ACTION_ROLE override cannot widen it. It then runs `StepUpGuard.enforce(stepUpPolicy(), action)` (`:76`), so any action LOGIN_POLICY lists needs a recent re-authentication.
  - Not step-up enforceable: only the three actions in `LoginPolicy.NOT_STEP_UP_ENFORCED_REASONS` (`LoginPolicy.java:101-110`). The new actions are not among them.
- **One act that writes several master records** (the precedent to copy).
  - `LanguageDefaultSwitchService` (`service/LanguageDefaultSwitchService.java:39`):
    - `request` (`:96-149`), `approve` (`:153-192`) and `reject` take `KeyedLock("master-records","all")` first.
    - Requester and approver must differ (`pending`, `:219-231`, 403).
    - It pins the records' versions and refuses a moved head (`LANGUAGE_SWITCH_STALE`, `:170`) or a pending record of the same key (`requireNoPendingRecords`, `:233-244`).
  - It writes through the package-private `MasterDataService.applyLanguageDefaultSwitch` (`MasterDataService.java:239-282`):
    - the next version with maker = requester and checker = approver;
    - prior versions INACTIVE;
    - `MASTER_APPROVED` naming the switch;
    - then the end state validated.
  - Its migration (`V2.290`, both lines) uses a partial unique index for "one PENDING". Do not copy its header comment: it names a client.
- **The org rules** (config `service/OrgStructureValidator.java`). `validate(type, key, payload)` (`:43`) checks ACTOR_ROLE `orgUnit` against the ACTIVE units (`:170-181`). It is re-run under the approval lock (`MasterDataService.java:187-188`). A unit an ACTIVE ACTOR_ROLE names cannot be retired (`:121-130`). `activeUnits()` (`:207`) and `activeLevels()` (`:197`) are public reads.
- **The login row** (config `entity/AppUser.java`).
  - Fields: username (unique), displayName, actorKey, PBKDF2 `passwordHash`, `active` (`:35-57`).
  - V1 DDL: `V1__baseline_schema.sql:18`; PostgreSQL `V2.85__postgres_baseline.sql:14-24`.
  - `AppUserRepository` has only `findByUsername` (`:9`).
  - Sign-in (`security/LoginSecurityService.java`): `attempt` (`:162`) takes `KeyedLock("login", username)`. It records a sign-in event per outcome and refuses an INACTIVE user (`:216-218`) with the same words as every other refusal.
  - `AuthService.login` (`service/AuthService.java:69-84`) mints the session. `stepUp` (`:92-107`) mints a fresh one and revokes the old (`:105`). `LoginResult` is `:54-56`.
- **Shown once** (the precedent to copy). `ApiClientService.issueSecret` (`security/ApiClientService.java:184-233`):
  - the secret comes from `SecureRandom`, and only its PBKDF2 hash is stored;
  - it is never audited;
  - it is answered once with `shownOnce: true` and Cache-Control no-store (`AccessSecurityController.java:47-52`).
- **Sessions do not end today when a login is disabled.**
  - The gateway refuses a person's token only by its `jti` (`AuthGlobalFilter.java:255-257`). The barred-subject list applies to API clients only (`:293-295`).
  - Revocation rows are written only from a presented token (`TokenRevocationService.java:77-106`, `KeyedLock("auth-revocation", jti)`).
  - The gateway re-reads the list every 10 s, and treats it as stale after 60 s (`RevocationCache.java:62-63`).
  - So a disabled person keeps a live session until it expires, up to the session cap (at most 12 h). Item 4 closes this in config-service alone.
- **Where a leaver's work is read** (all read-only, today's endpoints).
  - Workflow `GET /api/report-sources/tasks` (`workflow-service/.../api/ReportSourceController.java:37-50`) returns every WorkItem with `assignee` and `status`. Open means OPEN / ASSIGNED (`WorkItem.java:66-68`).
    - It is gated by `ReportSourceGate.require` (`helix-common/.../report/ReportSourceGate.java:22-31`), which needs REPORT_DATASET_BANKWIDE (`ProtectedAction.java:70-72`). ACCESS_ADMIN does not hold it; REPORT_READER_SERVICE does.
    - A principal holding REPORT_READER_SERVICE is refused every write on every service (`ReadOnlyPrincipalGuard.java:37`, `:44`). The precedent principal is seeded at `ReportingSeeder.java:44-51`.
  - Counterparty `GET /api/counterparties` (`CounterpartyController.java:177-180`) lists every counterparty with `rmId` (`Counterparty.java:121`).
  - Counterparty `GET /api/initiation/ownership/pending` (`InitiationController.java:178-182`), with no `rm` parameter, lists every pending transfer: from, to, requester and mode (`RelationshipService.java:302-327`).
  - The handshake that moves an RM's book is `POST /api/initiation/ownership/reassign-book` plus the receiving RM's batch decision (`InitiationController.java:164-176`).
  - The access report's fan-out (`AccessReportService.java:60-67`, client `config.access-report`) is the precedent for config calling the other services by their `*_SERVICE_URL`.
- **The screen registry** (frontend).
  - `screens.ts:394-396` (`accessreport`, group `GROUP_CONFIG`).
  - `screen-loaders.ts:93`.
  - `workbenches.ts:131` (`wb-audit`: audit, dataprotection, accessreport).
  - `case-stages.ts:168` (`accessreport: "modules"`).
  - `role-scope.ts:139` (COMPLIANCE items) and `:393` (`ROLE_QUICK.ACCESS_ADMIN: ["masters"]`).
  - The screen to copy: `pages/AccessReport.tsx` (PageHeader + Tabs `:37-38`; `useAction`, and `GateButton` with its reason `:100-133`).
  - Sign-in: `pages/Login.tsx:78-88`; `api.ts` `LoginResult` `:244-247`, `auth` `:248-262`, `accessSecurity` `:4949-4959`.
- **Pins that move when a screen is added** (precedent: `docs/handoff/u2-lane-f.md:30`).
  - `case-rules-selftest.mjs:113` (92 screens) and `:119-121` (modules 44).
  - `workbench-selftest.mjs:93` (the wb-audit row), `:119` / `:121` (89 tabs), `:178` (COMPLIANCE's wb-audit tabs) and `:278` ("the 89 tabs").
  - `frontend/e2e/fixtures/nav-baseline.json` (`:9-10`, the stated deltas).
- **Regression order.** `e2e_login_hardening` (`run_regression.py:331`), then `e2e_client_credentials` (`:332`); `e2e_lifecycle_rekyc` stays last (`:338`, checked `:384-385`).

## Priority and cut lines

- **Tier 1 ships whole: Items 1–7.** Joiner / mover / leaver cannot ship without its safety nets:
  - the credential shown once with expiry;
  - the leaver blockers failing closed;
  - the session end.
  If time runs short, cut Tier 2, never a piece of Tier 1.
- **Tier 2 (Items 8–9), the access-review campaign, is planned to ship.** It can be cut whole: its migration `V2.552`, its two protected actions and their base-posture entries, its tab and its suite sections. It is then a follow-up.
- **Tier 3 (Items 10–11)** is cut freely.
- **Build order inside Tier 1:** 1 → 2 → 3 → 4 → 5 → the API suite §A–§L → 6 (screen, dialog, registry and pins) → the browser suite. The API and its suite are the safety contract. If the session must stop inside Tier 1, it stops after the API suite with Item 6 handed off as NOT BUILT (the registry and the pins then stay unchanged), never with a safety net missing.
- Nothing here is a switch that ships ON. The new acts do nothing until a person uses them.

## Items

### Tier 1

**Item 1 — the user-change register and its protected actions.**
- **helix-common `rbac/ProtectedAction.java`**: two constants, directly after `API_CLIENT_REVOKE` (`:437`), before `TOKENISED_EXPORT` (`:442`). Not at the enum's end (`:478`), where other lanes add. `clean` build.
  - `USER_ADMIN_PROPOSE("user-admin-propose", Set.of("ACCESS_ADMIN"))`.
  - `USER_ADMIN_APPROVE("user-admin-approve", Set.of("ACCESS_ADMIN"))`: approve and reject.
  - Javadoc for each: a HUMAN principal, resolved in-process by config-service against the enum, step-up when LOGIN_POLICY lists it.
  - Reads reuse `ACCESS_REPORT_READ` (ACCESS_ADMIN, COMPLIANCE, CRO; `:431`).
- **config entity `entity/UserChange.java`**, repo `repo/UserChangeRepository.java`, table `user_admin_changes`. Fields:
  - id, `change_ref` (the numeric id as text, unique; no letter prefix: a new `"<PFX>-" +` generator would have to join `PromptNormaliser.PREFIXES`, U4 common brief). The column is nullable and is set from the id in the same transaction, right after the insert;
  - `kind` JOINER / MOVER / LEAVER (REVOCATION with Tier 2);
  - `actor_key` (canonical lower case), `username`;
  - `proposed` (JSON end state: displayName, roles, orgUnit, hierarchy {supervisor, department, role}, login true / false);
  - the pins `pinned_role_version` / `pinned_hierarchy_version` (null for a joiner with no record);
  - `reason`, status PENDING / APPLIED / REJECTED / WITHDRAWN;
  - `proposed_by` / `proposed_at`, `decided_by` / `decided_at`, `decision_comment`;
  - `blockers` (JSON: the readiness read the approval was decided on);
  - `source_item_id` (Tier 2).
- **Migration `V2.550__u4d_user_admin_changes.sql` + twin.**
  - CREATE TABLE.
  - `ux_user_admin_change_ref` (unique).
  - `ux_user_admin_change_pending` on (`actor_key`) WHERE status = 'PENDING' (partial unique: one PENDING change per person; PostgreSQL `NULLS FIRST` per the twin rule).
  - `idx_user_admin_change_status` (status, id).
  - A new table only; the header comment names no client.
- **config `service/UserAdminService.java`** (package `com.helix.config.service`, so it can call the package-private writer of Item 2). The kinds:
  - **JOINER** `{actorKey, username?, displayName, roles[], orgUnit?, hierarchy?, login, reason}`:
    - `actorKey` is 3-80 characters of lower-case letters, digits, `.`, `_`, `-`;
    - never `system` / `engine` / `system.*` / `engine.*` / `apiclient.*` (`PrincipalKind.byName != null`, `PrincipalKind.java:43-48`, is 400 `NOT_A_PERSON_KEY`);
    - a `principalKind` key in the request is 400 (a service principal stays in Master Data);
    - `username` defaults to `actorKey`.
  - **MOVER** `{actorKey, displayName?, roles?, orgUnit? (explicit null clears it), hierarchy?, reason}`. A change that changes nothing is 409 `USER_CHANGE_EMPTY`.
  - **LEAVER** `{actorKey, reason}`.
  - Reason: at least 10 characters, at most 500.
- **Validation at proposal, and again at approval:**
  - Roles are from the vocabulary: the union of every ProtectedAction's roles and the roles held in ACTIVE ACTOR_ROLE records. Otherwise 400 `ROLE_UNKNOWN`. `AI_AGENT` and `REPORT_READER_SERVICE` are 400 `ROLE_NOT_FOR_PERSONS`.
  - `orgUnit` through `OrgStructureValidator.validate("ACTOR_ROLE", key, payload)`.
  - The supervisor must be a person with an ACTIVE ACTOR_ROLE record that is not a leaver, never the person themselves. A chain of more than 20 levels, or a cycle, is 400 `SUPERVISOR_CYCLE`.
  - A JOINER for a key that has an ACTIVE ACTOR_ROLE record with roles, or an active login, is 409 `PERSON_EXISTS` (use MOVER).
  - A username held by another key is 409 `USERNAME_TAKEN`.
  - A JOINER for a leaver (record with roles [], login disabled) is a return: same key and same username.
  - **Every kind is about a person** (D13). The subject's ACTIVE record must read HUMAN by the platform's rule: the name rule, then a declared `principalKind` SERVICE / AI_AGENT (`GovernanceControlAuthority.declaredKind`, `:125-134`), then a held `AI_AGENT` role. Anything else is 400 `NOT_A_PERSON_KEY` for a MOVER and a LEAVER too, nothing written (a LEAVER of `powerbi.reader` would otherwise empty a service principal's roles). A JOINER over a record that declares a kind or holds `AI_AGENT` is refused the same way, since the writer carries the prior payload's other keys into the person's record.
  - **The key as the directory reads it.** Roles are matched on the record key EXACTLY and are the union of EVERY ACTIVE ACTOR_ROLE line of that key, any jurisdiction (`GovernanceControlAuthority.rolesFor`, `:101-116`). So:
    - a JOINER's key is lower case (above), and is 409 `PERSON_EXISTS` when an ACTIVE record's key equals it ignoring case;
    - a MOVER / LEAVER names the record's key exactly as stored; the lock keys and the `actor_key` column use its lower-case form;
    - the act writes the default (no-jurisdiction) line only, so a key holding an ACTIVE jurisdiction line of ACTOR_ROLE or USER_HIERARCHY is 409 `USER_RECORD_LINES`, naming each line, at proposal and at approval, nothing written. A leaver could otherwise keep roles on a line the act never saw.
  - **At most one login row per key.** `app_users.actor_key` is not unique in the schema, so `findByActorKeyIgnoreCase` returns a `List`, and more than one row is 409 `LOGIN_ROWS_AMBIGUOUS`, nothing written. A return keeps the existing row's username; a different `username` in the request is 400.
- **Gates** (proposal: `AccessAdminAuthority.require(actor, USER_ADMIN_PROPOSE, …)`, plus `GovernanceControlAuthority.requireMaker("ACTOR_ROLE", actorKey, actor)`):
  - no X-Actor is 400;
  - a non-person is 403;
  - a non-holder is 403;
  - the subject is 403.
- **One pending change per person.** The proposal's first statement is `KeyedLock("user-admin", actorKey)`. A second PENDING change is 409 `USER_CHANGE_PENDING` naming the first; the partial index is the database guarantee.
- **Withdraw.** The proposer may withdraw a PENDING change with a reason; status WITHDRAWN.
- **Audit.** Every act is audited HUMAN: `USER_CHANGE_PROPOSED` / `_APPLIED` / `_REJECTED` / `_WITHDRAWN`, subject `UserChange/<ref>`, detail the before / after. No credential, ever.
- **config `api/UserAdminController.java`**, `/api/users`:
  - `GET /api/users`: the people. Every ACTIVE ACTOR_ROLE record of a person, plus any login row with no record (flagged `LOGIN_WITHOUT_ROLE_RECORD`). Each row has key, display name, roles, orgUnit, hierarchy, the login (username, active, locked, `passwordChangeRequired`, last sign-in), status ACTIVE / NO_LOGIN / LEFT, and the pending change.
  - `GET /api/users/vocabulary`: roles, active units, eligible supervisors.
  - `GET /api/users/changes?status=`, `GET /api/users/changes/{ref}` (with before / after and the latest readiness).
  - `POST /api/users/changes`.
  - `POST /api/users/changes/{ref}/approve | reject | withdraw`.
  - `GET /api/users/{actorKey}/leaver-readiness` (Item 5).
  - Every write requires X-Actor (400 when missing, never defaulted).
  - Reads: ACCESS_REPORT_READ.

**Item 2 — applying an approved change: one transaction, through the master engine.**
- **Approve** (`UserAdminService.approve`). The order is fixed:
  1. The person gate `require(actor, USER_ADMIN_APPROVE, …)` (step-up applies).
  2. SoD: the approver ≠ the proposer by `ActorIdentity.same` (403). The approver is not the subject: `requireChecker` on a transient ACTOR_ROLE `MasterRecord` keyed by the subject, never saved (403).
  3. For a LEAVER, and a MOVER or (Tier 2) REVOCATION that removes RM, the remote readiness reads (Item 5). These run OUTSIDE any transaction: `approve` itself is not `@Transactional`; step 4 is a `TransactionTemplate`.
  4. One transaction. Its first statement is `keyedLock.lockAll` of `master-records`/`all`, `user-admin`/`<actorKey>` and `login`/`<username>`.
     - Key forms. `<actorKey>` is lower case. `<username>` is exactly the form `LoginSecurityService.attempt` locks (`cleanUsername(...)` lower-cased, `:163-166`); any other spelling never serialises with a sign-in on PostgreSQL.
     - Registration. `lockAll` refuses an unregistered namespace even on SQLite (`KeyedLock.java:171-177`), and `lock()` registers only when first called. `UserAdminService` therefore registers `user-admin`, `master-records`, `login` and `auth-revocation` as static constants (`KeyedLock.register`, idempotent); otherwise the first approval after a boot can fail with a 500.
     - A Tier 2 REVOCATION adds `access-review`/`<source_item_id>` to the same `lockAll`. The id is read as a scalar before the lock and re-checked after it.
     - Re-read the change: not PENDING is 409 `USER_CHANGE_NOT_PENDING`.
     - Re-verify the proposer is still a person holding ACCESS_ADMIN (for a Tier 2 REVOCATION: a role of `ACCESS_REVIEW_DECIDE`, since its maker is the reviewer, D9): else 409 `USER_CHANGE_MAKER_NOT_GOVERNED`. A governed person can still reject it.
     - Re-check the pins: an ACTOR_ROLE or USER_HIERARCHY head that moved since the proposal is 409 `USER_CHANGE_STALE` (a null pin moves when a record appears). So is a PENDING_APPROVAL master record of either type for the key (`USER_CHANGE_PENDING_RECORDS`). Nothing written.
     - Re-run the Item 1 validation.
     - Re-read the local blockers and decide (Item 5).
     - Check the minimum (below).
     - Write.
- **The writer.** A new package-private `MasterDataService.applyUserChange(...)` goes directly after `applyLanguageDefaultSwitch` (`:239-282`), before the `delivered` javadoc (`:284`). It is modelled on that method:
  - It writes the next ACTOR_ROLE version (`{displayName, roles, orgUnit?}` plus the prior payload's other keys verbatim). For a leaver that is roles `[]` with no `orgUnit`, plus `leftAt` and `leftBy` (decision D3).
  - It writes the next USER_HIERARCHY version when the hierarchy changes.
  - Each version has maker = the proposer and checker = the approver. The prior version goes INACTIVE. `MASTER_APPROVED` names the change ref.
  - Then `OrgStructureValidator.validate` runs on the written ACTOR_ROLE.
- **The login row** (Item 3) is written in the same transaction.
- **At least two people hold ACCESS_ADMIN.** A change that removes ACCESS_ADMIN from a holder (a leaver, a mover, a Tier 2 revocation) and would leave fewer than the minimum of ACTIVE ACTOR_ROLE records of a person holding it is 409 `ACCESS_ADMIN_MINIMUM`, at proposal and again at approval. A change that adds or keeps the role is never refused by it.
  - A boot property `helix.user-admin.min-access-admins` (default 2) is clamped to 2..10. It may only be raised. It exists so the suite can prove the approval-time re-check without moving a seeded person.
- **Reject** takes the same lock, needs a comment of at least 10 characters, and writes no record.

**Item 3 — the login row: created, disabled, the credential once, and the person's own password.**
- **Migration `V2.551__u4d_login_lifecycle.sql` + twin.** On `app_users` (`ADD COLUMN`; the table holds rows, so each NOT NULL column carries a DDL default):
  - `password_change_required boolean default 0 not null` (PostgreSQL `boolean DEFAULT false NOT NULL`);
  - `credential_expires_at timestamp` (PostgreSQL `timestamp(6) with time zone`);
  - `disabled_at timestamp`;
  - `disabled_by varchar(120)` (PostgreSQL `text`).
  - The same file creates `auth_sessions` (Item 4).
  - `AppUser.java` gains the four fields after `:50`. `AppUserRepository` gains `List<AppUser> findByActorKeyIgnoreCase(String)` (a list: see "At most one login row per key").
- **JOINER with `login: true`, or a return.** The approval creates (or re-activates) the row. A return also clears `disabled_at` / `disabled_by`; a lockout row of the username stays until an access administrator unlocks it, and the change view says so. The row:
  - `passwordHash = PasswordHasher.hash(<initial>)`;
  - `password_change_required = true`;
  - `credential_expires_at = approvedAt + helix.user-admin.initial-credential-hours` (default 72, clamped 1..168).
  - The initial credential is at least 16 characters from `SecureRandom` over an unambiguous alphabet. It is the approval answer's `credential {username, initialPassword, expiresAt, shownOnce: true, note}`, with Cache-Control no-store, to the APPROVER only (decision D4).
  - It is never stored in clear, logged, audited or put in the change view. A `GET` of the change never carries it.
  - A lost credential is a new change (Tier 3, Item 11); it is never re-shown.
- **Under `helix.security.mode` oidc / ldap** (helix-auth `SecurityModes.java:20-23`) the act writes no login row and issues no credential. The change states `login: NOT_APPLICABLE (the identity provider owns credentials)`.
- **LEAVER.**
  - `active = false`, `disabled_at`, `disabled_by` = the approver.
  - The password hash stays: it is unusable while inactive, and a return replaces it.
  - A sign-in is then refused by the existing INACTIVE branch, with the uniform words.
- **Expiry.** In `LoginSecurityService.attempt`, directly after the INACTIVE branch (`:216-218`): a row whose `credential_expires_at` has passed is refused. It is recorded `LOGIN_FAILED` with reason `INITIAL_CREDENTIAL_EXPIRED`, with the same REFUSAL words.
- **The first session is short.** In `AuthService.login` (`:69-84`), a login with `password_change_required` gets `min(ttl, 900)` seconds.
  - `LoginResult` (`:54-56`) gains `Boolean passwordChangeRequired`, annotated `@JsonInclude(NON_NULL)` and null unless true. Every seeded login's answer keeps exactly its keys.
- **The person's own password.** `POST /config/api/auth/password {currentPassword, newPassword}` in `AuthController`, directly after `/step-up` (`:119-126`). It takes the bearer, like step-up:
  - an API client's token is 403;
  - the token's subject must have a built-in login.
  - It runs `loginSecurity.attempt(username, current, origin, "PASSWORD_CHANGE")`, so a wrong current password counts toward the lockout.
  - The new password: at least 12 characters, ≠ the current, not containing the username or key, ≠ `UserSeeder.DEMO_PASSWORD` (400, one sentence each).
  - The hash is replaced, and `password_change_required` and `credential_expires_at` are cleared.
  - Recorded as a `PASSWORD_CHANGED` sign-in event and audited HUMAN with no password.
  - It answers a fresh `LoginResult` under the normal cap (no-store), and revokes the presented token and every other registered session of the person (Item 4).
  - No new gateway path: it is an ordinary bearer request on the config route.

**Item 4 — ending a leaver's sessions (config-service only).**
- **Table `auth_sessions`** (in `V2.551`, both lines):
  - `jti` (unique), `subject`, `username`, `kind` LOGIN / STEP_UP / PASSWORD_CHANGE;
  - `issued_at`, `expires_at`;
  - `ended_at`, `ended_by`, `ended_reason`;
  - index (`subject`, `expires_at`).
- **`security/SessionRegistry.java`.** After `AuthService.login` (`:82`), `stepUp` (`:103-104`) and the password change mint a token, the registry records its `jti` (read back with `SessionToken.check(...).claims().tokenId()`). It does so in a transaction whose first statement is `KeyedLock("login", username)`.
  - **The race fix.** Under that lock (the same key form as `attempt`, above) it re-reads `app_users.active`. If the row is inactive now, the token is revoked at once and the sign-in is refused with the uniform words. A sign-in racing a leaver approval either registers before the approval's sweep (and is swept), or sees the disabled row.
  - **Fail closed.** If the registration cannot be written (any exception), the sign-in, step-up or password change is refused with the uniform words and the token is never returned. No token is handed out unregistered, because an unregistered token is one the leaver sweep cannot end.
  - **Lock order.** Every path that holds both `login` and `auth-revocation` takes `login` first: the approval (its `lockAll`, then `revokeRegistered` per session), the registry, the password change. Logout and step-up's revoke of the old token take `auth-revocation` alone, and `attempt`'s `login` transaction commits before the mint. No path takes `auth-revocation` and then `login`.
- **The sweep.** The leaver approval (Item 2, same transaction, under `login`/`<username>`) writes an `auth_revocations` row for every unexpired registered session of the subject: `ended_reason` `LEAVER`, `ended_by` the approver, the change ref.
  - This goes through a new `TokenRevocationService.revokeRegistered(jti, subject, expiresAt, actor)`, directly after `revoke` (`:77-106`). It takes `KeyedLock("auth-revocation", jti)` and is idempotent on the jti.
  - The gateway refuses those tokens from its next refresh (10 s as shipped).
- **Housekeeping.** The existing purge (`purgeExpired`, `:140-141`, `ClusterLock` `auth-revocation-purge`) also deletes `auth_sessions` rows that expired over an hour ago.
- **Stated limits** (docs and the change view):
  - Sessions minted before this lane deploys are not registered: they end at their own expiry, at most the session cap.
  - Under oidc / ldap the identity provider owns sessions. The leaver's roles are gone within the directory TTL (5 s, `ActorDirectory` `helix.rbac.cache-ttl-seconds`).

**Item 5 — a leaver's blockers, read from their owners, fail closed at approval.**
- **`GET /api/users/{actorKey}/leaver-readiness`** answers `{ready, sections[]}`. Each section is `{key, source, status READ | NOT_STATED, reason?, blocking, items[]}`:
  - `tasks`: open WorkItems (OPEN / ASSIGNED) whose `assignee` is the person (compared ignoring case). Source: workflow `GET /api/report-sources/tasks`.
  - `rmOfRecord`: counterparties whose `rmId` is the person (case-insensitive). Source: counterparty `GET /api/counterparties`.
    - The remedy is stated: an RM head reassigns the book (`POST /counterparty/api/initiation/ownership/reassign-book`) and the receiving RM accepts. The act never writes `rmId`.
  - `ownershipTransfers`: pending transfers whose `toRm`, `fromRm` or `requestedBy` is the person. Source: counterparty `GET /api/initiation/ownership/pending`.
  - `reports`: ACTIVE USER_HIERARCHY records naming the person as `supervisor` (config-local). The remedy is a MOVER of each report. A report who has LEFT is listed but does not block: D3 leaves a leaver's record as it is, so blocking on it could hold the supervisor forever.
  - `pools`: ACTIVE ASSIGNMENT_POOL records naming the person in `members` or `supervisors` (config-local; changed through Master Data).
  - `apiClients`: ACTIVE API_CLIENT records whose `owner` is the person (config-local; an owner change retires the old secret).
  - `pendingApprovals`: everything the person made that still awaits a second person (config-local):
    - PENDING_APPROVAL master records made by them;
    - rule-pack drafts they authored (`RulePack.createdBy`, inactive, a signature missing) are LISTED, `blocking: false`. No act rejects or withdraws a rule-pack draft (`ConfigController` has none), so blocking on one would hold the leaver forever, and signer ≠ author still holds after the author leaves (Q11);
    - a PENDING default-language switch they requested;
    - PENDING user changes they proposed.
  - Every section blocks a LEAVER, except the items marked not blocking above. Each blocking item names its remedy: a pending master record is approved or rejected by a checker; a language switch or a user change is rejected or withdrawn. For a MOVER or REVOCATION that removes RM, `rmOfRecord` and `ownershipTransfers` block (`ROLE_STILL_EXERCISED`); the rest are stated, not blocking.
- **The remote reads.**
  - A new `client/UserAdminReadClient.java` (beside `client/StagingPreviewClient.java`), named client `config.user-admin` through `HelixRestClients.named(...)` (`AccessReportService.java:84` is the pattern): 2 s connect / 5 s read.
  - URLs from `WORKFLOW_SERVICE_URL` / `COUNTERPARTY_SERVICE_URL` (defaults as in `AccessReportService.java:60-67`).
  - They are called as the lane's principal `system.user-admin`, seeded by config **`seed/UserAdminSeeder.java` `@Order(53)`**: absent-only, ACTOR_ROLE `{displayName: "User administration readiness reader (read-only service principal)", roles: ["REPORT_READER_SERVICE"], principalKind: "SERVICE"}`. It calls `seedIfAbsent(..., auditDelivery)` with the delivery audited on an existing install, decided as `IndividualsSeeder.populatedBeforeThisBoot()` decides it (`:184-191`): every earlier seeder of this boot has already written ACTOR_ROLE records, so "anything present" is not the signal.
    - A `system.*` name is non-human by the name rule. It holds only the read-only role, so it is refused every write everywhere (`ReadOnlyPrincipalGuard`).
    - Do not borrow `system.report-reader`: that is portfolio-service's principal.
  - A failed read makes its section `NOT_STATED` with `UpstreamErrors.reason`, never an empty clean list.
- **At approval** the readiness is read again before the transaction:
  - any `NOT_STATED` section that would block is 502 `LEAVER_READINESS_UNREADABLE`, nothing written;
  - any blocking item is 409 `LEAVER_BLOCKED`, naming each section with its counts and references through `HumanText`;
  - the config-local sections are re-read under the lock.
  - The answer the approval was decided on is stored in `blockers`.
- **The window.** The readiness is read before the lock, so a task assigned in that window lands on a person who holds no role by the time it is worked. Stated in Risks and in the doc; not closed this week.
- **Generated file.** `docs/HTTP-CLIENT-INVENTORY.md` is regenerated for the new client (`scripts/gen_http_client_inventory.py`). The integrator re-runs the generator at the merge.

**Item 6 — the screen, the sign-in dialog, the registry.** Under `docs/UI-CONTRACT.md`.
- **`frontend/src/pages/UserAdmin.tsx`** (new; screen key `useradmin`, title "User Administration").
  - One `PageHeader lanes={["human","det"]} context="config"` and `Tabs`: People, Changes (and Access review with Tier 2).
  - **People.** A `DataTable` (`id="user-admin-people"`): key, display name, roles, org unit, supervisor, login `StatusChip` (ACTIVE / NO LOGIN / CHANGE REQUIRED / LOCKED / LEFT), pending change.
    - "New joiner", "Move" and "Leaver" are `GateButton`s that show the reason before the click: not an access administrator; "nobody changes their own access"; a change already pending.
    - The ask dialog comes from `useAction` / `useConfirm`, with fields from `GET /api/users/vocabulary` and a required reason.
  - **Changes.** A `DataTable` of changes. A selected change shows its before / after through `KeyValue` and `ValueView` (no raw JSON), and for a leaver the readiness panel: each section with its source, READ / Not stated, its items, and the remedy as text.
    - Approve / Reject / Withdraw are `GateButton`s that show the server's own SoD rule before the click: you proposed it; it is about you; you are not an access administrator.
    - A refusal is shown as the server's sentence.
  - **The one-time credential.** A joiner's approval opens a `DialogShell` (`[data-one-time-credential]`) showing the credential once, with a copy button and "I have handed it over". The value lives only in that dialog's state. It is never put in the query cache, sessionStorage or a URL, and closing the dialog drops it.
  - Labels go through the shared label points (`term()`), statuses through `StatusChip`. No AI badge: nothing here is AI output.
- **`frontend/src/SetPasswordDialog.tsx`** (new).
  - `pages/Login.tsx:83-84`: when `r.passwordChangeRequired`, the dialog opens before `onLogin`. Current password prefilled from what was typed, new twice, the server's sentence on refusal. `onLogin` receives the fresh token it answers.
  - `api.ts`: `LoginResult` (`:244-247`) gains `passwordChangeRequired?: boolean`. `auth` (`:248-262`) gains `changePassword(initialToken, current, next)`.
    - It sends the INITIAL token it is given as the bearer, through `fetch` on the gateway as `session.ts`'s step-up does, never through `call()`. Before `onLogin` the tab holds no session, so `call()` would send no bearer (or a stale one). The initial token lives only in the dialog's state, never in sessionStorage or the query cache.
    - A wrong current password answers 401. So `/config/api/auth/password` joins `AUTH_EXEMPT_PATHS` (`api.ts:26-31`, beside `STEP_UP_PATH`), with one comment line. Otherwise the generic 401 interceptor would open the sign-in-again dialog over the set-password dialog.
  - A new `userAdmin` block goes directly after `accessSecurity` (`:4949-4959`).
- **Registry.** Each edit goes only at its anchor:
  - `screens.ts`: a new `S("useradmin", "User Administration", "Administration", GROUP_CONFIG, "config", …)` directly after `:394-396`.
  - `screen-loaders.ts`: after `:93`.
  - `workbenches.ts:131`: `T("useradmin")` after `T("accessreport")`; no new workbench (D12).
  - `case-stages.ts`: after `:168` (`useradmin: "modules"`).
  - `role-scope.ts:139`: COMPLIANCE items gain `"useradmin"` (compliance reviews access with Tier 2 and reads people).
  - `role-scope.ts:393`: `ROLE_QUICK.ACCESS_ADMIN` becomes `["useradmin", "masters"]`.
- **Pins.**
  - `case-rules-selftest.mjs:113` 92→93 and `:119-121` modules 44→45.
  - `workbench-selftest.mjs:93` (+`useradmin`), `:119` / `:121` 89→90, `:178` (+`useradmin` for COMPLIANCE) and `:278` "the 90 tabs".
  - `nav-baseline.json`: one numbered `_about` delta (User Administration joins `wb-audit`, the COMPLIANCE items and the access administrator's quick access) plus the persona `add` keys.
  - Run `npm run case:selftest`, `workbench:selftest`, `screens:selftest`, `lint:selftest`, `i18n:selftest`, `rtl:selftest` and `node frontend/scripts/ui-contract-lint.mjs --strict` on the new files.
- **No `ar:` text** this week (D14). `node frontend/scripts/i18n-unreached-texts.mjs` lists the screen's texts, as for any English-only screen.

**Item 7 — the suite `scripts/e2e_user_admin.py`, registration, base posture, docs.**
- Registered in `run_regression.py` directly after `("e2e_client_credentials", …)` (`:332`), with a one-line description.
- Every person the suite creates is named `ua<run>.*`. It ends as a LEAVER (roles `[]`, login disabled), so later suites meet nothing new with a role. The seeded `config.admin` / `config.checker` ACTOR_ROLE and login rows are byte-identical at the end (asserted).
- Sections:
  - **A. Gates.**
    - No X-Actor is 400 on every write.
    - A `system.*` name, `powerbi.reader` (declared SERVICE), an AI_AGENT holder and an `apiclient.*` name are 403 `forbiddenAutonomy`.
    - `rm.user` (no ACCESS_ADMIN) is 403 on propose / approve, and 403 on the reads.
    - `compliance.officer` reads people but cannot propose (403).
  - **B. Joiner.**
    - `config.admin` proposes `ua<run>.rm` (RM, an ACTIVE unit, supervisor `rm.head`, login).
    - Every validation refusal is 400 with nothing written: bad key, `system.`-like key, `principalKind` key, unknown role, `AI_AGENT`, retired unit, unknown supervisor, cycle, short reason.
    - A MOVER and a LEAVER of `powerbi.reader` (declared SERVICE) and of `system.report-reader` are 400 `NOT_A_PERSON_KEY`, with their ACTOR_ROLE versions unchanged.
    - A second proposal is 409 `USER_CHANGE_PENDING`. The proposer approving is 403.
    - `config.checker` approves. The answer carries the credential once, with Cache-Control no-store.
    - ACTOR_ROLE v1 has maker `config.admin` and checker `config.checker`; USER_HIERARCHY likewise. The login row is active with `passwordChangeRequired`.
    - `GET` of the change carries no credential.
  - **C. First sign-in.**
    - Through the gateway the credential signs in with `expiresInSeconds ≤ 900` and `passwordChangeRequired: true`.
    - Password change: a wrong current password is 401 and counted (the lockout row moves); each weak password is 400.
    - Success answers a token under the normal cap. The old token is 401 at the gateway within the refresh. The initial credential is then refused with the uniform words, and the new password signs in with no `passwordChangeRequired` key.
    - A seeded login's answer keys are exactly as before.
  - **D. Mover.**
    - Roles, unit and supervisor change; one version each, maker / checker as proposed / approved.
    - `USER_CHANGE_EMPTY` 409.
    - A generic Master Data edit of the person's ACTOR_ROLE between proposal and approval is 409 `USER_CHANGE_STALE`, and a pending generic record is 409 `USER_CHANGE_PENDING_RECORDS`, nothing written either time.
    - A joined access administrator `ua<run>.admin` cannot approve a change about themselves (403).
  - **E. The minimum.**
    - On the shared stack the suite first COUNTS the ACTIVE person holders of ACCESS_ADMIN from `GET /api/users` and prints the count. Earlier suites grant and revoke the role (`e2e_governance_posture` §1b), so the count is measured, never assumed. With exactly two, a proposal removing ACCESS_ADMIN from `config.checker` is 409 `ACCESS_ADMIN_MINIMUM`, nothing written. With more, the proposal is PENDING, and the suite withdraws it and says so. The refusal itself is then proved on the private boot below, which runs either way.
    - The private config boot: OS-assigned port, its own `HELIX_DATA_DIR`, `helix.user-admin.min-access-admins=4`, and every `*_SERVICE_URL` pinned to the shared stack, so a leaver's readiness reads READ. It holds the seeded pair; the suite joins three holders (a change that adds the role is never refused). Then:
      - with five holders, two leavers are proposed (each valid alone);
      - the first is approved (four left);
      - the second is 409 at approval, with nothing written.
      - A fourth leaver proposed with four holders left is 409 at proposal.
  - **F. Leaver blockers.**
    - `ua<run>.rm` creates a counterparty (so it is their RM of record) and holds a claimed probe task on a probe pool of the suite's own. The task is created through `POST /workflow/api/tasks` (`TaskController.java:82-89`) and claimed as them (`:169-173`); read the exact body at `<cut>`.
    - `ua<run>.analyst` reports to them, and they own an API client registered by the suite.
    - The leaver proposal is accepted. The readiness lists each section with its source.
    - Approval is 409 `LEAVER_BLOCKED` naming each section; ACTOR_ROLE version, login row and sessions are unchanged.
    - Clearing:
      - `rm.head` reassigns the book to `rm.user`, and `rm.user` accepts;
      - the task is completed;
      - a MOVER re-points the analyst;
      - the API client's owner moves.
    - Approval then succeeds:
      - ACTOR_ROLE has roles `[]` and no `orgUnit`;
      - the sign-in is refused with the uniform words;
      - the counterparty's `rmId` is `rm.user` (set by the handshake);
      - the counterparty and task rows the readiness read are byte-identical across the approval itself: the act writes no other service.
  - **G. Session end.**
    - The leaver's live token (signed in before) is 401 "Token revoked" through the gateway within 15 s of the approval. Another person's token is unaffected.
    - The `auth_sessions` rows are ended with `LEAVER` and the change ref.
    - A token whose registration races a disabled row is refused. Prove it by approving the leaver between two sign-in calls, never with a sleep inside the server.
  - **H. Fail closed.** A private config boot (the §E data directory restarted, or its own) with `WORKFLOW_SERVICE_URL` / `COUNTERPARTY_SERVICE_URL` on a closed OS-assigned port and every other `*_SERVICE_URL` pinned:
    - the readiness reads `NOT_STATED` with the reason, never an empty list;
    - the approval is 502 `LEAVER_READINESS_UNREADABLE`, nothing written.
  - **I. Concurrency.** Two simultaneous approvals of one change: one 200, one 409. Two simultaneous proposals for one person: one PENDING. A PostgreSQL two-instance race is a follow-up in `e2e_postgres_profile`, stated in the handoff.
  - **J. Rows-present migration** (private boot, precedent `docs/handoff/u1-lane-f.md:50`).
    - The lane's own jar cannot boot below `V2.551`. `UserSeeder` reads `app_users` on every boot (`findByUsername`, `UserSeeder.java:71`), and `AppUser` maps the new columns, so a boot at `spring.flyway.target=2.290` or `2.550` fails on that first read. For the same reason CLAUDE.md's ADD COLUMN harness (`e2e_flyway_migration.py --service config-service --version 2.551`) cannot run its phase-1 boot at the predecessor. Say so in the handoff; do not work around it with a test switch.
    - The pre-migration rows come from a `config.db` the `<cut>` build populated. Keep a copy from the lane's first `run-all.sh` at `<cut>`, before its own config jar is deployed. If none was kept, boot the cut's config-service jar (built in a scratch checkout of `<cut>`) once on an empty private data directory.
    - Boot the lane's jar on a COPY of it (private port, own `HELIX_DATA_DIR`, every `*_SERVICE_URL` pinned). Flyway applies `V2.550` and `V2.551`; the history shows both SUCCESS.
    - Every `app_users` row keeps its id and is byte-identical in every old column (read with `sqlite3` before and after). `password_change_required` is false and the new timestamps are NULL. `auth_sessions` and `user_admin_changes` exist and are empty. The boot log has no schema self-check complaint, and a seeded login's answer has no new key.
  - **K. No secret anywhere.** The initial and the changed passwords appear in no audit event, sign-in event, change view, readiness answer, access-report row or service log line the suite can read (the private boot's log file).
  - **L. Credential expiry.** On a private config boot (its own `HELIX_DATA_DIR`), approve a joiner, stop the boot, set that row's `credential_expires_at` to its own `created_at` with Python's `sqlite3` on the private store (a past instant, in the storage format the column already uses), and boot again: the unused credential is refused `INITIAL_CREDENTIAL_EXPIRED`, recorded on the sign-in event, with the same words as any other refusal. No clock property or test-only switch is added; the shared stack's store is never touched.
- **Base posture.** `config/base-posture/in-force.d/u4-d.json` (the lane's own file, `helix.base-posture/1`) declares:
  - ACTION_ROLE `user-admin-propose` and `user-admin-approve` (Tier 2 adds `access-review-manage` and `access-review-decide`);
  - ACTOR_ROLE `system.user-admin`.
  - Each with a reason. Run `python3 scripts/e2e_base_posture.py` and `--selftest`.
- **Docs.**
  - New `docs/USER-ADMINISTRATION.md`: the act, the gates, the credential rule, the session end and its limits, the blockers and their sources, the minimum, the access review.
  - `docs/DEPLOYMENT-HA-DR.md` §4 is the integrator's file (U4 common brief). PROPOSE in handoff §9, each with its anchor: one row for the invariants table directly after `:124` (one PENDING change per person; the ACCESS_ADMIN minimum and the pins under `master-records`; a leaver's sessions ended under `login`), and one row for the key map directly after `:215` (`user-admin`, `login`, `auth-revocation` in one `lockAll`).
  - The handoff `docs/handoff/u4-lane-d.md` with a proposed CLAUDE.md bullet after "**Sign-in is governed, audited and capped; an API client is a SERVICE principal on the same codec**" (Theme R). No other U4 lane anchors there. The integrator edits CLAUDE.md.

### Tier 2

**Item 8 — the access-review campaign (config).**
- **`ProtectedAction`**, after Item 1's two:
  - `ACCESS_REVIEW_MANAGE("access-review-manage", Set.of("ACCESS_ADMIN"))`: open and close a campaign.
  - `ACCESS_REVIEW_DECIDE("access-review-decide", Set.of("ACCESS_ADMIN", "COMPLIANCE"))`: certify or revoke an item.
- **Migration `V2.552__u4d_access_review.sql` + twin.**
  - `access_review_campaigns`: ref (the numeric id as text, no letter prefix, as `change_ref`), title, `scope_org_unit` (null = every person), status OPEN / CLOSED, `due_at`, opened by / at, closed by / at, close reason, `coverage` JSON at close. Index `ux_access_review_campaign_open` partial unique on status WHERE status = 'OPEN' (one OPEN campaign).
  - `access_review_items`: `campaign_id`, `actor_key`, display name, `roles` snapshot, `role_version`, `org_unit`, `supervisor`, status PENDING / CERTIFIED / REVOCATION_PENDING / REVOKED, `revoke_roles`, reason, decided by / at, `change_ref`. Index `ux_access_review_item` unique (`campaign_id`, `actor_key`).
- **Entities and services**: `entity/AccessReviewCampaign.java`, `entity/AccessReviewItem.java`, repos, `service/AccessReviewService.java`, `api/AccessReviewController.java` (`/api/access-reviews`).
- **Open** (`KeyedLock("access-review", "open")` first; a second OPEN campaign is 409 `ACCESS_REVIEW_OPEN`).
  - One item per person with an ACTIVE ACTOR_ROLE record holding at least one role, by the person rule: not `system.*` / `apiclient.*`, not declared SERVICE / AI_AGENT, not an AI_AGENT holder.
  - With a unit scope: only persons whose `orgUnit` is in that unit's subtree (from `OrgStructureValidator.activeUnits()`). The campaign states `outOfScope {noOrgUnit, otherUnits}` counts.
  - Each item snapshots the roles and the record version, and names the USER_HIERARCHY supervisor as `suggestedReviewer` (informative, D9).
- **Decide.** The first statement is ONE `lockAll` of `access-review`/`c<campaignId>`, `access-review`/`<itemId>` and, for a REVOKE, `user-admin`/`<actorKey>`, each read as a scalar from the item first (`access-review` is registered with Item 2's namespaces). A decide on a CLOSED campaign is 409 `ACCESS_REVIEW_CLOSED`. The reviewer holds `access-review-decide` and is never the subject (403). A reason of at least 10 characters is required.
  - An item whose ACTOR_ROLE moved since the snapshot is 409 `ACCESS_REVIEW_ITEM_STALE`: the reviewer reviews what the person holds now, after a re-snapshot by the manager.
  - **CERTIFY** closes the item.
  - **REVOKE** names a non-empty subset of the snapshot's roles. It opens a REVOCATION user change (removal only; `source_item_id`) with `proposed_by` = the reviewer. The item reads REVOCATION_PENDING.
    - The change is approved through Item 2 by a person holding ACCESS_ADMIN who is neither the reviewer nor the subject (D9). It then writes the next ACTOR_ROLE version without those roles, and the item reads REVOKED.
    - A rejected revocation returns the item to PENDING, with its history on the trail.
    - The ACCESS_ADMIN minimum applies.
- **Coverage.** `GET /api/access-reviews/{ref}` states `coverage {total, certified, revoked, revocationPending, notReviewed}` with the items. An undecided item reads NOT_REVIEWED and is never counted as certified.
- **Close.** Close takes `access-review`/`c<campaignId>` first, so a decide and a close never interleave. Closing with any PENDING or REVOCATION_PENDING item needs a reason. The coverage is frozen on the campaign, and those items stay NOT_REVIEWED.
- Every act is audited HUMAN (`ACCESS_REVIEW_OPENED` / `_CERTIFIED` / `_REVOKE_REQUESTED` / `_CLOSED`).

**Item 9 — the Access review tab and its suite sections.**
- **The tab.** Campaigns, the open campaign's items `DataTable`, Certify / Revoke `GateButton`s with the reason shown first, the coverage as `Stat`s, and Close.
- **`e2e_user_admin` §M.**
  - Open; a second OPEN is 409.
  - `compliance.officer` certifies one item.
  - The subject reviewing themselves is 403.
  - `compliance.officer` revokes RM from a `ua<run>` person. `compliance.officer` approving the revocation is 403; `config.admin` approves it, and the role is gone in one version.
  - A rejected revocation returns its item to PENDING.
  - Moving the person's record makes the item 409 STALE.
  - A unit-scoped campaign lists only its subtree, with `outOfScope` stated.
  - Close with undecided items: without a reason 400, with one 200. Coverage counts NOT_REVIEWED apart and never as certified.
- **The browser suite** gains a section for it.

### Tier 3

**Item 10 — more blockers, stated, not blocking.** The decision `GET /api/report-sources/mer` rows (`decision-service/.../ReportSourceController.java:110-128`, field `owner`) give MER items the person owns that are not cleared or waived. They are listed in the readiness as a `merItems` section, `blocking: false`, until an owner-move act for MER items is read at `<cut>` (Q8).

**Item 11 — a credential reset.** A RESET_CREDENTIAL change, maker-checker like a joiner. It issues a new initial credential once (expiry, first-session cap, change required), ends the person's registered sessions, and clears no lockout (unlock stays its own act).

**`frontend/e2e/user_admin_ui.mjs`** (Tier 1 for its People / Changes sections). Against a running Vite and stack:
  1. An access administrator opens User Administration: one page header, the tabs, no raw JSON.
  2. Proposes a joiner through the dialog (the reason asked). The Changes row is PENDING, and the proposer's Approve gate shows the SoD reason before any click.
  3. As the second administrator: approves. The one-time credential dialog shows it once; after closing and reopening the change, no credential is on the page.
  4. Signs in as the joiner with it: the set-password dialog is mandatory, and the app opens after it.
  5. A leaver of a person with a blocker: the readiness panel names the section and its source, and Approve shows the server's 409 sentence.
  6. COMPLIANCE sees People (and Access review) and no Propose gate.
  7. With Tier 2: open a campaign, certify, revoke.

## Mutation proofs (each must turn the suite red; record them in the handoff)

1. Drop the approver ≠ proposer check: B and D go red.
2. Skip the pin re-check at approval: D's STALE case goes red.
3. Treat a `NOT_STATED` readiness section as clear: H goes red.
4. Drop the `rmOfRecord` section from the gate: F goes red.
5. Skip the session sweep: G goes red.
6. Return the credential on `GET /api/users/changes/{ref}`: B and K go red.
7. Drop the ACCESS_ADMIN minimum at approval only: E's private-boot case goes red.
8. Skip the registry's re-read of `active`: G's race case goes red.
9. (Tier 2) Count NOT_REVIEWED as certified at close: M goes red.
10. (Tier 2) Apply a REVOKE without the checker: M goes red.
11. Skip the person-kind check for a MOVER / LEAVER: B's `powerbi.reader` case goes red.
12. Drop `/config/api/auth/password` from `AUTH_EXEMPT_PATHS`: the browser suite's wrong-current-password step goes red (the sign-in-again dialog opens).

## Decisions taken (conservative defaults)

- **D1.** The act is added beside the generic Master Data path, which stays open for ACTOR_ROLE and USER_HIERARCHY. Existing suites, overlays and the demo use it, and closing it is an owner call (Q1).
  - The login row, the credential, the session end and the leaver blockers exist only through the act.
  - The doc says plainly that a generic ACTOR_ROLE edit bypasses the blockers and the minimum.
- **D2.** Maker and checker each hold ACCESS_ADMIN, by the enum (no ACTION_ROLE widening). Each is a person, they are different people, and neither is the subject. The proposer is re-verified at approval. Step-up applies wherever LOGIN_POLICY lists the action.
- **D3.** A leaver keeps an ACTIVE ACTOR_ROLE record with roles `[]` and no `orgUnit`. Their name still resolves on every trail, they hold nothing, and their unit can be retired.
  - Their own USER_HIERARCHY record is left as it is.
  - Records naming them as supervisor block.
- **D4.** The initial credential is shown once, to the approver: the second person, after both have seen the change. It is hashed only, expires after 72 hours unused, and its first session is capped at 900 s.
  - Changing it is required by the sign-in dialog. The server caps that session rather than refusing other calls, because a hard refusal needs the gateway (Q4).
  - Under oidc / ldap there is no built-in login.
- **D5.** Blockers gate the APPROVAL of a leaver, not its proposal, so a leaver can be queued while the work is handed over. The approval reads them strictly (502 on an outage, nothing written).
- **D6.** The remote reads go as a new declared, read-only service principal, `system.user-admin`, never borrowing portfolio's report reader.
- **D7.** The act never moves an RM of record, a task, a pool or an API client. It names the existing act that does.
- **D8.** At least two people hold ACCESS_ADMIN, at proposal and at approval. The bound may be raised by a property, never lowered.
- **D9.** (Tier 2) Reviewers hold `access-review-decide` (ACCESS_ADMIN, COMPLIANCE) and are never the subject. The supervisor is suggested, not required.
  - A REVOKE removes only. Its maker is the reviewer, and its checker an ACCESS_ADMIN who is neither the reviewer nor the subject.
  - A removal can only narrow access, so a COMPLIANCE reviewer originating it does not let anyone alone widen access (Q6).
- **D10.** (Tier 2) One OPEN campaign at a time. NOT_REVIEWED is never certified, and closing with undecided items needs a reason.
- **D11.** No new master type. The credential life, the first-session cap, the password length and the minimum are code constants or bounded boot properties, stated in the doc (Q7). So `MasterController.gate()`, `Masters.tsx` and `check_masters_catalogue.py` are untouched.
- **D12.** The screen is a tab of the Audit & Data Protection workbench, beside User Access & Activity. There is no seventeenth workbench, and the sixteen-workbench statements stay true.
- **D13.** The act is for persons only. Service and AI principals stay in Master Data, where their `principalKind` declaration lives.
- **D14.** No Arabic catalogue group this week.
- **D15.** Staff identities are not borrower-side personal data: nothing is added to a `PersonalDataCatalog` (Q9).

## Open questions (for the owner)

- **Q1.** Close the generic Master Data path for a PERSON's ACTOR_ROLE (leaving it for service and AI principals), so every person change goes through the act and its blockers? As built: open (D1).
- **Q2.** Make USER_HIERARCHY a governance-control type (ACCESS_ADMIN maker ≠ checker)? Today any master maker can re-point a supervisor, and the SLA escalation follows it. As built: unchanged; only the act's own hierarchy writes are maker-checker by ACCESS_ADMIN.
- **Q3.** Who should receive a joiner's initial credential: the approver (as built), the proposer, or a sealed hand-over to the joiner? As built: the approver (D4).
- **Q4.** Enforce "change your password before anything else" at the gateway (a restricted first session)? It needs a gateway change, outside this lane. As built: no; the first session is capped at 900 s (D4).
- **Q5.** Should a campaign require the person's line manager (USER_HIERARCHY supervisor) as the reviewer? As built: suggested, not required (D9).
- **Q6.** May a COMPLIANCE reviewer originate a revocation (as built), or only certify, with an access administrator originating every revocation? As built: yes, removal only (D9).
- **Q7.** Should the credential life, the first-session cap and the password rules move into LOGIN_POLICY? As built: code constants and bounded boot properties (D11).
- **Q8.** Which further work should block a leaver: MER items owned, committee seats, a pending Sharia opinion? Is there an act to move an MER owner? As built: the Item 5 sections; MER items stated, not blocking (Item 10).
- **Q9.** Should staff identities (logins, user changes, review items) get G3 retention rules? As built: none (D15).
- **Q10.** Should a campaign repeat on a schedule (quarterly, say)? Not built. As built: a person opens each campaign.
- **Q11.** Should a leaver's unsigned rule-pack drafts be retired, and by which act? As built: listed, not blocking (Item 5), because no act withdraws a draft today.

## Shared files and anchors (edit only here)

| File | Anchor | What |
|---|---|---|
| `helix-common/src/main/java/com/helix/common/rbac/ProtectedAction.java` | directly after `API_CLIENT_REVOKE` (`:437`), before `TOKENISED_EXPORT` (`:442`); U3 lane d adds after `:306`, other lanes at the end (`:478`) | `USER_ADMIN_PROPOSE`, `USER_ADMIN_APPROVE` (+ Tier 2 `ACCESS_REVIEW_MANAGE`, `ACCESS_REVIEW_DECIDE`). `clean` build |
| `config-service/.../service/MasterDataService.java` | directly after `applyLanguageDefaultSwitch` (`:239-282`), before the `delivered` javadoc (`:284`); never the requireGlobal lines (`:102-112`, `:178-183`) U3 lane d proposes | package-private `applyUserChange(...)` |
| `config-service/.../service/AuthService.java` | `LoginResult` `:54-56`; `login` `:69-84` (after the mint `:82`); `stepUp` `:92-107` (after `:103-104`) | the `passwordChangeRequired` key (NON_NULL), the first-session cap, the session registration |
| `config-service/.../security/LoginSecurityService.java` | directly after the INACTIVE branch `:216-218` | the `INITIAL_CREDENTIAL_EXPIRED` refusal |
| `config-service/.../api/AuthController.java` | directly after `/step-up` `:119-126` | `POST /api/auth/password` |
| `config-service/.../service/TokenRevocationService.java` | directly after `revoke` `:77-106`; inside `purgeExpired` `:140-141` | `revokeRegistered(...)`; the `auth_sessions` purge |
| `config-service/.../entity/AppUser.java`, `repo/AppUserRepository.java` | after `:50`; after `:9` | four fields; `findByActorKeyIgnoreCase` |
| `frontend/src/screens.ts` | directly after `:394-396` (U3 lane a edits `:373-375`) | the `useradmin` entry |
| `frontend/src/screen-loaders.ts` | after `:93` | the loader |
| `frontend/src/workbenches.ts` | `:131` | `T("useradmin")` after `T("accessreport")` |
| `frontend/src/case-stages.ts` | after `:168` | `useradmin: "modules"` |
| `frontend/src/role-scope.ts` | `:139` (COMPLIANCE items); `:393` (`ROLE_QUICK.ACCESS_ADMIN`) | `"useradmin"` |
| `frontend/src/api.ts` | `AUTH_EXEMPT_PATHS` `:26-31` (after `STEP_UP_PATH`); `LoginResult` `:244-247`; `auth` `:248-262`; new block directly after `accessSecurity` `:4949-4959` (U3 lanes a / d / e edit `:2414`, `:811`, `:833-836`) | the password path exempt from the 401 interceptor; `passwordChangeRequired?`, `changePassword`, `userAdmin` |
| `frontend/src/pages/Login.tsx` | `submitPassword` `:83-84` | open `SetPasswordDialog` when required |
| `frontend/scripts/case-rules-selftest.mjs` | `:113`; `:119-121` | 92→93; modules 44→45 |
| `frontend/scripts/workbench-selftest.mjs` | `:93`, `:119`, `:121`, `:178`, `:278` | wb-audit tabs; 89→90 |
| `frontend/e2e/fixtures/nav-baseline.json` | `deltas._about` (`:10`) and the persona `add` lists | one numbered delta |
| `scripts/run_regression.py` | directly after `e2e_client_credentials` (`:332`), before `e2e_channel_intake` (`:333`). At `cd91fc72` the U3 lanes anchor after `e2e_rm_opportunities` (`:278`), at `e2e_connector_hub` / after `e2e_report_intelligence` (`:282-283`), after `e2e_charges_schedule` (`:303`), after `e2e_data_sources_config` (`:306`), at the `e2e_base_posture` description (`:315`) and after `e2e_channel_decision_safeguards` (`:336`); the full order is the common brief's table | `e2e_user_admin` |
| `docs/DEPLOYMENT-HA-DR.md` (the integrator's) | PROPOSED in handoff §9: §4 invariants after `:124`; key map after `:215` | one row each |
| `docs/HTTP-CLIENT-INVENTORY.md` | generated | regenerated for `config.user-admin`; the integrator re-runs the generator at the merge |

When another lane must edit one of these files, it uses its own anchor. At the merge, the integrator sums the screen and tab counts in the selftest pins and in `nav-baseline.json` across the week's lanes.

## Do not touch

- U2 lane d's files: `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md`, the PAN_VERIFY / CKYC `EXTERNAL_DATA_DOMAIN` data.
- The five in-flight U3 lanes' claimed files and anchors (the U3 common brief, "Coordination", and the U4 common brief's co-edited files table). In particular:
  - gateway `AuthGlobalFilter.java` and helix-auth `ApiClientScopes.java` (U3 lane a). This lane changes nothing in the gateway.
  - `ExternalDataHub.java`, `DataProtectionSeeds.java`, `LanguageMasterValidator.java`, `studio.css`, `e2e_base_posture.py`.
- `MasterController.java` (no new master type), `Masters.tsx`, `check_masters_catalogue.py`.
- `MasterSeeder.java`, `UserSeeder.java` (the seeded logins stay exactly as they are), `ReportingSeeder.java`.
- helix-common `LoginPolicy.java` (no new field), `ReadOnlyPrincipalGuard.java`, `ReportSourceGate.java`, `ActorDirectory.java`.
- workflow-service and counterparty-service: read only, no edit.
- `ui-translation-ar.json`, `i18n-pinned-labels.json`, `docs/OVERLAYS.md`, `scripts/airgap_check.py` (no new outbound host: the reads are the platform's own services), `scripts/check_client_content.py` and its policy.
- `CLAUDE.md`, `.github/workflows/`.
- The FinExtract ICON template.

## Risks

- **The readiness window.** The remote readiness is read before the approval's lock, so a task assigned in that window is not seen. The person holds no role by the time it is worked; the window is stated, not closed.
- **Pre-deployment sessions.** Sessions minted before deployment are not registered, so they end at their own expiry (at most the session cap).
- **Bypassing the act.** The generic ACTOR_ROLE path bypasses the blockers and the minimum (D1, Q1).
- **`LoginResult` is on the sign-in path** of every suite. The new key must be absent for every seeded login (§C and §J assert it; also run `e2e_auth_session`, `e2e_login_hardening` and `npm run` the session selftest).
- **`ProtectedAction.java` is helix-common.** Use `mvn -DskipTests clean package`, and check the deployed jar as CLAUDE.md shows.
- **Persons left behind.** Persons the suite creates remain in the directory as leavers. The access report lists them, and `e2e_login_hardening` reconciles against ACTIVE ACTOR_ROLE records dynamically. Check that no later suite pins a person count.
- **Merge arithmetic.** If another U4 lane also adds a screen, the selftest pins and `nav-baseline.json` conflict at the merge (integrator arithmetic, above).
- **Private boots.** §E and §L share one (URLs at the shared stack); §H restarts it, or boots its own, with the two read URLs on a closed port; §J boots its own copy. All on OS-assigned ports, with every `*_SERVICE_URL` pinned. None in 8091-8093 / 8101-8110.
- **PERMISSIVE posture.** Under the demo posture the approver who receives the one-time credential is whoever asserts the approver's X-Actor, as for an API client's secret today. Under ENFORCED it is the token's subject. The doc says so.
- **The read-only guard in an outage.** `ReadOnlyPrincipalGuard` refuses `system.user-admin`'s writes by its REPORT_READER_SERVICE role, a check it skips when the directory cannot be read (`ReadOnlyPrincipalGuard.java:72-84`, the outage branch `:80`). Its name list (the `helix.reports.read-only-principals` default in the guard, `:44`; no service overrides it) does not carry the new principal, and this lane does not edit it. The principal only reads, and every person gate refuses a `system.*` name by name. Proposed in handoff §9 for the integrator: add it to that list.
- **Registration failure is not exercised.** The suite has no fault switch for the `auth_sessions` write, so fail-closed registration (Item 4) is a code-review item. Name it in the handoff.
- **Lock keys on PostgreSQL.** The key forms (Item 2) matter only on PostgreSQL, where a misspelt `login` key would not serialise with a sign-in. SQLite cannot show it; `e2e_postgres_profile`'s follow-up (§I) can.

## Verification notes

- Clean build, then the deployed-jar check for `ProtectedAction` in config-service.
- Then:
  - `python3 scripts/check_migration_parity.py`;
  - `python3 scripts/gen_http_client_inventory.py --check` after regenerating;
  - `python3 scripts/check_http_client_timeouts.py`;
  - `python3 scripts/e2e_base_posture.py --selftest` and the live run;
  - `e2e_user_admin`;
  - `e2e_login_hardening`, `e2e_client_credentials`, `e2e_auth_session`, `e2e_security_extras`, `e2e_rbac_config`, `e2e_org_hierarchy`, `e2e_rm_reassignment`, `e2e_governance_posture`;
  - the frontend selftests listed in Item 6;
  - `user_admin_ui.mjs`, `access_report_ui.mjs`, `ui_contract_sweep.mjs`.
- Then the merged regression as the common brief says.
- Grep the branch for the content guard's deny patterns before handing off.
- State the reference green count only as the integrator's session prompt gives it; do not invent it.

## Verification notes (brief check against `cd91fc72`)

Every anchor this brief cites was re-read at product/base `cd91fc72`, read only.

**Changed:**
1. **A MOVER or LEAVER could name a service principal.** Only the JOINER refused a non-person key. A LEAVER of `powerbi.reader` would have emptied a declared SERVICE principal's roles. Every kind now requires a HUMAN subject by the full rule: the name rule, then the declared kind (`declaredKind`, `:125-134`), then the AI_AGENT role. Otherwise 400 `NOT_A_PERSON_KEY` (Item 1, §B, mutation 11). The JOINER's key wording now matches `PrincipalKind.byName` (`engine` / `engine.*`, not `engine*`).
2. **Roles are a union across lines, matched exactly.** `rolesFor` (`:101-116`) unions every ACTIVE ACTOR_ROLE line of the exact key, any jurisdiction. The writer touches the default line only, so a leaver could have kept roles on a jurisdiction line. Such a key is now 409 `USER_RECORD_LINES`. A JOINER colliding with an existing key ignoring case is 409 `PERSON_EXISTS`, and MOVER / LEAVER use the stored key exactly.
3. **`app_users.actor_key` is not unique** (V1 `:18`, V2.85 `:14-24`). `findByActorKeyIgnoreCase` returns a `List`; more than one row is 409 `LOGIN_ROWS_AMBIGUOUS`. A return keeps the existing row's username.
4. **A COMPLIANCE-originated revocation could never be approved** (Tier 2). Item 2 re-verified every proposer against ACCESS_ADMIN, but D9 makes the reviewer the maker. A REVOCATION's maker is now re-verified against `ACCESS_REVIEW_DECIDE`. A REVOCATION that removes RM reads the readiness, as a MOVER does.
5. **Lock namespaces must be registered.** `lockAll` throws on an unregistered namespace even on SQLite (`KeyedLock.java:171-177`), and `login` / `master-records` register only when first locked. The service now registers all four statically. The `login` key must be the form `attempt` locks (`cleanUsername` lower-cased, `:163-166`).
6. **Lock order stated.** It is `login` before `auth-revocation` on every path that holds both, and no path is reversed. Tier 2's decide / close / revocation keys are now taken in one `lockAll` with a per-campaign key, so a decide and a close cannot interleave.
7. **Session registration fails closed.** A token is never returned unregistered.
8. **The set-password dialog would not have worked.**
   - Before `onLogin` the tab holds no session (`Login.tsx:83-84`), so `call()` sends no bearer. `changePassword` now sends the initial token explicitly.
   - A wrong current password is 401, which the generic interceptor treats as an expired session. `/config/api/auth/password` now joins `AUTH_EXEMPT_PATHS` (`api.ts:26-31`). The shared-files table gains that anchor, and so does the common brief's `api.ts` row. No other lane edits `:26-31`.
9. **Leaver deadlocks.**
   - No act withdraws a rule-pack draft (`ConfigController` has sign-off and preview-ack only), so an author's unsigned draft would have blocked them forever. It is now listed as not blocking (Q11).
   - A report who has already LEFT no longer blocks their supervisor.
   - Each blocking item names its remedy.
10. **§J could not run as written.** The lane's jar cannot boot below `V2.551`, because `UserSeeder.java:71` reads `app_users` on every boot. So no store can be "built at V2.290" with it, and `e2e_flyway_migration.py`'s phase-1 boot fails for both versions. §J now boots the lane's jar on a copy of a `<cut>`-populated `config.db` and compares every row.
11. **§E assumed two ACCESS_ADMIN holders.** `e2e_governance_posture` §1b grants and revokes the role earlier in the regression. The suite now measures the count. The private boot pins every URL to the shared stack (a leaver approval reads the readiness strictly) and proves both the proposal-time and the approval-time refusal.
12. **§L's timestamp format.** The expiry is now set from the row's own `created_at`, so the storage format is never guessed.
13. **Smaller fixes.**
    - `run_regression.py` neighbours are restated in `cd91fc72` numbering (the U3 numbers were measured at `669c599a`, +2).
    - `AccessSecurityController.java:47-52`.
    - The seeder's delivery audit follows `IndividualsSeeder.populatedBeforeThisBoot()` (`:184-191`).
    - `change_ref` is nullable, so it can be set from the id.
    - A return clears `disabled_*` and keeps any lockout.
    - A Tier 1 build order and stop point were added.
    - Every open question now states its as-built default.
    - Mutation proofs 11–12 were added.

**Verified unchanged:**
- **Floor:** config `V2.290` on both lines; PG baseline `V2.85`. Seeder order 53 is free.
- **`GovernanceControlAuthority`:** `GOVERNED_TYPES` `:68-71` (no USER_HIERARCHY), `:74` / `:77` / `:80`, `requireMaker` `:140`, `requireChecker` `:152`, `requireApprovableMaker` `:165-193`. `requireChecker` reads only type and key, so a transient record works.
- **`AccessAdminAuthority`:** `:46-66`, `:69-78`, step-up `:76`. `LoginPolicy.NOT_STEP_UP_ENFORCED_REASONS` `:101-110`.
- **Precedents:** `LanguageDefaultSwitchService` `:39`, `:96-149`, `:153-192`, `:170`, `:219-231`, `:233-244`. `MasterDataService` approve `:158-207` (lock `:160`), `applyLanguageDefaultSwitch` `:239-282`, `delivered` `:284`, `requireGlobal` `:102-112` / `:178-183`. `OrgStructureValidator` `:43`, `:121-130`, `:170-181`, `:197`, `:207`; it is the only validator `gate()` runs on ACTOR_ROLE.
- **Seeds:** `MasterSeeder.java:922-923` (only `config.admin` / `config.checker` hold ACCESS_ADMIN; `demo.user` does not). `UserSeeder` has 26 seeds and `DEMO_PASSWORD` `:26`.
- **The login row:** `AppUser` `:35-57`, `AppUserRepository:9`.
- **Sign-in:**
  - `AuthService` `:54-56`, `:69-84`, `:92-107`. Step-up keeps the old token's remaining life, so it cannot extend the 900 s first session.
  - `LoginSecurityService` `attempt` `:162`, INACTIVE `:216-218`. `login_events.event_type` is 32 characters, so `PASSWORD_CHANGE_SUCCEEDED` fits.
  - `AuthController` `/step-up` `:119-126`.
  - `TokenRevocationService` `revoke` `:77-106` (`@Transactional`; a nested call joins), purge `:140-141`.
  - `RevocationCache` `:62-63`. `AuthGlobalFilter` `:255-257` checks the jti on every verified bearer, PERMISSIVE included, so §G runs on the shared stack. `:293-295` is the clients-only bar.
- **Shown once:** `ApiClientService` `:184-233`.
- **Leaver reads:**
  - Workflow `ReportSourceController` `:37-50`, `WorkItem` `:66-68`, `ReportSourceGate` `:22-31` (REPORT_DATASET_BANKWIDE `ProtectedAction.java:70-72`, which REPORT_READER_SERVICE holds).
  - `ReadOnlyPrincipalGuard` refuses by name OR by role (`:37`, `:72-84`). `ReportingSeeder` `:44-51`.
  - Counterparty `list()` `:177-180`. `rmId` `:121`. `InitiationController` `:164-176`, `:178-182`. `RelationshipService.pendingTransfers` `:302-327`. `reassignBook` moves the RM's whole book whatever the status (`findByRmIdIgnoreCaseOrderByIdAsc`).
  - `AccessReportService` `:60-67`, `:84`. `StagingPreviewClient` exists.
- **Tasks and modes:** `TaskController` `:82-88`, `:169-173`. `SecurityModes` `:20-23`. Decision MER source `:110-128` (field `owner`).
- **Frontend:**
  - `screens.ts` `:394-396` / `:373-375`, `screen-loaders.ts:93`, `workbenches.ts:131`, `case-stages.ts:168`, `role-scope.ts:139` / `:393`.
  - ACCESS_ADMIN has no `FALLBACK` scope entry, so it sees every screen.
  - `AccessReport.tsx` `:37-38`, `:100-133`. `Login.tsx` `:78-88`.
  - `api.ts` `:26-31`, `:244-262`, `:4949-4959`.
- **Selftest pins:** `case-rules-selftest.mjs:113` (92), `:119-121` (modules 44; `useradmin` is "modules", so the 43 stage-mapped keys stay). `workbench-selftest.mjs` `:93`, `:119`, `:121`, `:178`, `:278`. `nav-baseline.json` `:9-10`.
- **Docs and regression:** `u2-lane-f.md:30`, `u1-lane-f.md:50`. HA-DR `:124`, `:215`. `run_regression.py` `:331`, `:332`, `:338`, `:384-385`.
- **No collision.** No U3 lane or other U4 lane edits the sign-in files (`AuthService`, `AuthController`, `LoginSecurityService`, `TokenRevocationService`, `AppUser`, `Login.tsx`, `session.ts`), the frontend registry files, or `api.ts:26-31`.
- **Content guard and model identifiers:** none named.

**Residual risks:**
- Under PERMISSIVE the one-time credential goes to whoever asserts the approver's name, as for an API client's secret today.
- `system.user-admin` is not on the read-only guard's name list, so in a directory outage only its `system.*` name keeps person gates shut; the list edit is proposed to the integrator.
- Fail-closed registration and the lock key forms are not exercised by the SQLite suite: the first has no fault switch, the second matters only on PostgreSQL.
- The readiness window (a task assigned between the read and the lock) and pre-deployment sessions stay stated limits.
- Tier 1 is large (five backend items, a screen, twelve suite sections, three private boots). The stop point keeps the safety nets whole, but the screen may hand off as NOT BUILT.
