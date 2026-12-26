# User administration

Who may sign in, what each person may do, who they report to and when they leave are all managed in one
place: **Governance & audit → User Administration** (`#/useradmin`), backed by config-service
`/config/api/users`. Every change made **through this act** is proposed by one access administrator and takes
effect only when a **second** access administrator approves it. Through this act nobody can grant themselves
access, and nobody can remove the last people who could undo a mistake. (A Master Data edit of ACTOR_ROLE or
USER_HIERARCHY is its own maker-checker act and is not gated by this one: see §2.)

## 1. The act

A change is one of three kinds, recorded as a `user_admin_changes` row (its reference is the row's number):

| Kind | What it does when approved | Example |
|---|---|---|
| **JOINER** | Creates the person's roles (ACTOR_ROLE), reporting line (USER_HIERARCHY, optional) and, on the built-in sign-in, a login with a one-time initial password | A new credit officer starts on Monday |
| **MOVER** | Changes roles, supervisor, org unit or display name of a person already here | An RM is promoted to RM head |
| **LEAVER** | Empties the person's roles, removes the org unit, stamps `leftAt` / `leftBy` / `leftByChange`, disables the login and ends every live session | A credit officer resigns |

Nothing is deleted. A leaver's records stay (with no roles), so the audit trail can always name who did
what. A person who left cannot be moved or made to leave again (409 `PERSON_LEFT`); someone who comes back
joins again.

A change moves PENDING → APPLIED (approved), REJECTED (by the second person) or WITHDRAWN (by the proposer).
A person has at most **one** PENDING change at a time (409 `USER_CHANGE_PENDING`), enforced under
`KeyedLock("user-admin", <key>)` and a partial unique index. A pending change does **not** block Master Data:
the person's ACTOR_ROLE / USER_HIERARCHY records can still be edited there. The change then cannot be
approved: if such an edit was approved after the proposal, the approval is 409 `USER_CHANGE_STALE`; if one is
still awaiting its own approval, 409 `USER_CHANGE_PENDING_RECORDS`. Example: a change proposes a new role for
Asha; meanwhile someone corrects her display name in Master Data and it is approved; approving the change is
refused STALE, and the administrator proposes it again on the corrected record.

| Endpoint | Purpose |
|---|---|
| `GET /config/api/users` | People: roles, supervisor, org unit, login state, any pending change |
| `GET /config/api/users/vocabulary` | The roles a person may hold, the minimum, the credential life |
| `GET /config/api/users/changes`, `/changes/{ref}` | The change register and one change, with the before / after view (the change view also states the person's live registered session count) |
| `POST /config/api/users/changes` | Propose a change; the body depends on the kind (below) |
| `POST /config/api/users/changes/{ref}/approve` · `/reject` · `/withdraw` | Decide or withdraw, with a reason |
| `GET /config/api/users/{actorKey}/leaver-readiness` | What still stands in the way of the person leaving |
| `POST /config/api/auth/password` | The person's own password change (first sign-in) |

Every answer is `Cache-Control: no-store`.

The proposal body, by kind (any other field is 400):

| Kind | Body |
|---|---|
| JOINER | `{kind, actorKey, username?, displayName, roles, orgUnit?, hierarchy?: {supervisor, department?, role?}, login, reason}`: `login` is `true` or `false` |
| MOVER | `{kind, actorKey, displayName?, roles?, orgUnit?, hierarchy?, reason}`: only what changes. `hierarchy: null` is 400, a mover cannot clear a supervisor; leave `hierarchy` out to keep the current one |
| LEAVER | `{kind, actorKey, reason}` |

## 2. The gates

- **Propose** needs `user-admin-propose` (ACCESS_ADMIN, step-up applies) and a person allowed to make
  ACTOR_ROLE changes (`GovernanceControlAuthority.requireMaker`). A service, an AI agent, `powerbi.reader`,
  `system.report-reader` and any `apiclient.*` name are refused 403.
- **Approve / reject** needs `user-admin-approve` (ACCESS_ADMIN, step-up) and a person who is **not the
  proposer** (`ActorIdentity.same`, trimmed and case-insensitive): 403 otherwise. Only the proposer may withdraw.
- **Who may be administered:** a person key only. A service, AI-agent or read-only reporting principal is
  `NOT_A_PERSON_KEY`, and a role that is not for persons (AI_AGENT, the reporting service roles) is
  `ROLE_NOT_FOR_PERSONS`. Unknown roles, an unknown supervisor and a reporting-line loop are refused 400
  (`ROLE_UNKNOWN`, `SUPERVISOR_UNKNOWN`, `SUPERVISOR_CYCLE`).
- **Stale check.** A change pins the person's ACTOR_ROLE and USER_HIERARCHY records as they stood at
  proposal. If either moved before approval, the approval is 409 `USER_CHANGE_STALE`: re-propose on what is
  there now.
- Compliance (`access-report-read`) can read the register but cannot propose or decide.
- **What this act does not gate (owner Q1).** A generic Master Data edit of ACTOR_ROLE / USER_HIERARCHY is not
  checked against the leaver blockers or the ACCESS_ADMIN minimum: it is Master Data's own maker-checker act.
  A pending change it overtakes is refused at approval (`USER_CHANGE_STALE`, above).

## 3. The initial credential

On the built-in sign-in, approving a JOINER creates the login with a **20-character password** from an
unambiguous alphabet. It is shown **once**: in the approval answer and in the approver's dialog
(`[data-one-time-credential]`), with Copy and "I have handed it over". It is:

- stored only as a hash, never in clear;
- **a custody link between two people.** The approver who was answered a joiner's credential can sign in as
  that joiner, and in that first session can set the joiner's password and keep the identity. So the joiner and
  that approver may never decide a change the other proposed, nor a change about the other, in either direction
  and for good, even after the password is changed: 403 `credential custody` (segregation of duties). Example:
  Ravi approves Meera's joiner and hands her the password; neither may ever approve or reject a change the other
  proposed, nor a change about the other (Ravi cannot approve a move of Meera, Meera cannot approve a move of
  Ravi); a third access administrator does. Either may still PROPOSE such a change. The link is between those two
  only: it does not chain (if Meera later approves Arun's joiner, Ravi and Arun are not linked). Other
  maker-checker gates (Master Data, rule-pack sign-off, other services' SoD) do not read this link (handoff Q3);
- in no audit event, sign-in event, change view, readiness answer or log line (suite §K checks every one);
- **for a short first session**: a sign-in on it lasts at most 15 minutes and answers
  `passwordChangeRequired: true`, and the screen then asks for a new password before anything else. This is a
  screen rule, not a server one: the token carries the person's roles like any other, so whoever holds the
  credential can act as the person for those 15 minutes, sign in again for up to 72 hours until it is changed
  or expires, and in that first session set the joiner's own password and keep the identity. A restricted
  first session needs a gateway change and is the owner's open question (handoff Q4). The new password
  (`POST /config/api/auth/password`) is at least 12 characters and is checked before the current one, so a
  weak choice never uses up a lockout attempt. Changing it ends every other registered session of the
  person, in one transaction;
- **unused after `helix.user-admin.initial-credential-hours`** (default 72, clamped to 1–168): refused
  `INITIAL_CREDENTIAL_EXPIRED`, with the same words as any other refusal. A new credential is a new change.

Under `oidc` / `ldap` the identity provider owns credentials: no login row is written and the change view
says `login: NOT_APPLICABLE`.

## 4. Ending a leaver's sessions, and the limits

Since this lane every built-in session is **registered** by its token id (`auth_sessions`) before the token
is handed out (`SessionRegistry`; if the registration fails the sign-in is refused). Approving a LEAVER, in
one transaction that takes `master-records`, `user-admin` and `login` in one `lockAll`, then `auth-revocation`
per token id as each session is revoked:

1. disables the login (`disabledAt`, `disabledBy`), so any later sign-in is refused;
2. ends every live registered session and revokes its token (`ended_reason` names the change);
3. a sign-in racing the approval either registered first (and is ended) or sees the disabled login and its
   token is revoked at once.

What it does **not** cover:

- **Tokens issued before this lane** have no registry row. They are not ended and expire at their own
  `exp` (at most the session cap, hard ceiling 12 hours).
- **The gateway's revocation cache** refreshes on its own schedule (`helix.auth.revocation.*`). Until it
  refreshes, a revoked token may still pass; under ENFORCED a list older than `max-staleness-seconds` is
  refused 503.
- **oidc / ldap sessions** belong to the identity provider; disabling the person there is the bank's step.

**Removed roles and moved org units reach every service at once (owner Q-c).** Each service keeps a short-lived
copy of who holds which role and which org unit (`helix.rbac.cache-ttl-seconds`). After an approval that removes a
role (every LEAVER, and a MOVER whose roles lose one) or moves the org unit (a MOVER whose `orgUnit` changes in any
way) has committed, config-service tells each of the eight services (counterparty,
origination, risk, decision, portfolio, copilot, limits, workflow, at their `*_SERVICE_URL`) to drop that copy
(`POST /api/governance/rbac/cache/invalidate`). The approval answer states each service's outcome as
`rbacCachePush` (PUSHED, or FAILED with the reason; with a moved unit it also names `orgUnit` before and after). A
service that could not be told is logged and stamped `USER_CHANGE_RBAC_PUSH_FAILED` on config's audit trail with the
service and the reason; the approval still stands, and that service keeps the old roles and unit until its own cache
life ends. Example: a credit officer is moved
back to analyst while workflow-service is restarting; the answer lists workflow-service FAILED, and for at
most one cache life workflow still treats them as a credit officer. Under oidc / ldap the push is not delivered:
each service asks a bearer on its governance endpoints and the push carries none, so the answer lists every service
FAILED and a removed role or moved unit takes effect at each service's own cache life (`helix.rbac.cache-ttl-seconds`,
5 s by default). A MOVER that keeps the roles and only narrows the org unit is pushed too: a unit-scoped read (U3
lane b) takes the reader's unit from that cache, so a service must not keep reading the wider unit (handoff Q-c, ND3).

## 5. Leaver blockers and their sources

A LEAVER is refused 409 `LEAVER_BLOCKED` while anything below names the person, and 502
`LEAVER_READINESS_UNREADABLE` when a blocking section cannot be read. A MOVER that removes the RM role is
refused under its own codes: 409 `ROLE_STILL_EXERCISED` (the person is still an RM of record, or in a pending
transfer) and 502 `ROLE_STILL_EXERCISED_UNREADABLE`. The readiness read
(`/leaver-readiness`, and the Readiness panel on screen) lists each section with its source and remedy.
The remote sections are read **before** the approval's transaction; the local ones are re-read under its lock.

| Section | Source | Remedy |
|---|---|---|
| Open tasks | workflow-service task list (OPEN / ASSIGNED to the person) | complete or reassign in the Workflow Tracker |
| RM of record | counterparty-service `rmId` | an RM head reassigns the book, the receiving RM accepts. This act never writes `rmId` |
| Ownership transfers | counterparty-service pending transfers (from / to / requested by) | the transfer is decided or withdrawn |
| Reports | config USER_HIERARCHY naming the person as supervisor (a report who has left does not block) | a MOVER of each report names a new supervisor |
| Pools | config ASSIGNMENT_POOL members / supervisors | remove the person in Master Data |
| API clients | config API_CLIENT owned by the person (a revoked one does not block) | move the owner or revoke the client |
| Pending approvals | config pending master records, default-language switches and user changes the person made | a checker decides each, or it is withdrawn. Unsigned rule-pack drafts they authored are listed but do not block: no act withdraws a draft, and signer ≠ author still holds after they leave |

A section that cannot be read is **NOT_STATED** with the reason, and that **blocks**. An outage is never
read as "nothing pending". Example: if workflow-service is down, the leaver waits; it does not go through
with tasks still assigned. The remote sections are read before the lock, so a task assigned in that short window
lands on a person who holds no role by the time it is worked; the answer states this window. A MOVER that
removes the RM role is blocked by the RM-of-record and transfer sections in the same way, under the
`ROLE_STILL_EXERCISED` codes.

## 6. The ACCESS_ADMIN minimum

A change that removes ACCESS_ADMIN from its holder (a MOVER or a LEAVER) is refused 409
`ACCESS_ADMIN_MINIMUM` if fewer than `helix.user-admin.min-access-admins` persons (default 2, clamped to
2–10) would still hold it. The count is taken at approval, under the `master-records` lock, so two
approvals cannot each leave one administrator. Grant the role to someone else first.

## 7. Access review

Not built in this lane (Tier 2, cut; see `docs/handoff/u4-lane-d.md` §7). The access report
(`#/accessreport`) remains the read-only view of who holds what.

## 8. Tests

`scripts/e2e_user_admin.py` (API, §A–N, including a pre-lane store migrated in place, the sign-in race,
the credential expiry and the role-cache push on private boots) and `frontend/e2e/user_admin_ui.mjs` (the screen end to end).
