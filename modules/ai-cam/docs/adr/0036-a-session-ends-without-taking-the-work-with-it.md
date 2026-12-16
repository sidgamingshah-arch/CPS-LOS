# ADR-0036 — A session ends without taking the work with it

**Status:** accepted · **Date:** 2026-09-24
**Amends:** ADR-0014 (the remedy it names now exists) · ADR-0021 (the version
session is keyed on the writer as well as the clock)

## Context

Three findings, one root: the product had no model of a session ending.

**The token TTL was absolute.** `jwt_ttl_minutes: int = 60`, and
`create_user_token` was called at exactly two sites — password login and SSO
provisioning. Grepping ten services for refresh/renew/reissue returned two
unrelated docstrings.

**The 401 handler navigated the browser away.**

```js
function handleUnauthorized(): void {
  clearToken();
  if (window.location.pathname !== '/login') window.location.assign('/login');
}
```

Section text lives in React state with a debounced autosave. The save's catch
special-cases 409 and toasts everything else — but a 401 never reached a toast,
because this navigated first. So an analyst typing credit rationale for an hour
lost it to the clock, with no warning: `expires_in` was typed and never read,
nothing persisted the buffer, and there was no `beforeunload` guard anywhere.

**There was no credential lifecycle.** `UserPatch` was `{roles?, active?}`. No
DELETE, no self-service change-password, no forgot-password, no script. The
product anticipates this failure and prescribes the missing remedy — `auth/
main.py` refuses a seeded account outside dev mode with *"an administrator must
reset it"* and `DEPLOYMENT.md` repeats it — and the only actual fix was `UPDATE
users.password_hash` by hand. Deactivate-and-recreate is not a remedy: every
own-scoped read keys on the username, so the re-created analyst can see none of
their own prior cases, runs or memos.

And under SSO the same screen misled in the other direction: it required a
password for an account that will meet *"password login is disabled; sign in
with SSO"*, and offered a role editor whose grants the IdP silently overwrites
at the next sign-in.

## Decision

**1. `POST /api/auth/refresh`.** For a caller already holding a valid token, and
the roles come from the DATABASE, not from the presented token — so a withdrawn
role cannot be renewed forever and a deactivated account cannot renew past its
deactivation. The SPA renews at 80% of the server's own `expires_in`.

**2. A 401 re-authenticates in place.** `handleUnauthorized` dispatches
`cam:session-expired`; the shell renders a prompt OVER the current route.
Nothing navigates, so the memo text in the route is still there to save. The
prompt is deliberately not dismissible, and its other button is Sign out, which
says what it costs.

**3. The dirty buffer is persisted before every save attempt.** Per section, in
`localStorage`, cleared once the server has it, offered back with Restore /
Discard. Every accessor is guarded: a private window or blocked storage must
cost the convenience, not the editor. Plus a `beforeunload` guard while dirty.

**4. Credential and contact lifecycle.** `UserPatch` gains `password`,
`display_name` and `email`; `POST /api/auth/password` lets any holder change
their own (every role holds `prefs:own`, including the it_admin who could not
reset their own either). A reset emits `user.password_reset` — a different
security fact from a role change, and one an auditor filters on — and the value
appears in no event.

**5. The users screen reads `GET /api/auth/config`.** Already public, already
fetched by the sign-in page, ignored here. It hides the password field when
password login is off and labels the role editor when group mapping is on.

**6. A zero-role principal lands on `/no-access`.** Reachable and normal under
SSO, where `CAM_OIDC_DEFAULT_ROLES` is empty by default. It used to land on the
output-preferences form: settings for memos the person cannot open.

**7. The version session is keyed on the client as well as the author.**
`SectionVersion.created_by_client`, sent per tab. `_session_is_open` extended
by one condition, because the extend branch does not advance
`current_version_no` — so one analyst with a section open in two tabs passed the
optimistic-lock check in both, and the later save overwrote the earlier
paragraph with no conflict and no version. ADR-0021 closed this in the time
dimension; this is the writer dimension.

## Consequences

- A session no longer ends silently, so the product needs no 60-minute rule in
  a user's head.
- `POST /api/auth/refresh` is the one route gated on authentication rather than
  a capability, and the endpoint-authorisation sweep records that with its
  reason: no capability can express "you are already signed in".
- A password floor of ten characters is asserted here, and the published
  development password is refused outside dev mode — matching what sign-in
  already refuses, so the screen cannot create an account that cannot log in
  and report success.
- Both back-compat directions hold for the client key: a caller that sends none,
  and a version row written before the column existed.
