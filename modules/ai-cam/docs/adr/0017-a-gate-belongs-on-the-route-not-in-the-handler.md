# ADR-0017 — A gate belongs on the route, not in the handler

**Status:** accepted · **Date:** 2026-08-25

## Context

Two endpoints shipped with no authorisation at all — `POST /api/audit/events`
accepted any authenticated principal, and `GET /api/runs/{id}` plus its
section-evidence endpoint carried no capability — and both were found by reading
route signatures rather than by any test. The commit that closed them added
`tests/test_endpoint_authorisation.py`, whose last test walks every route in every
service and fails on one that is neither capability-gated nor explicitly excused.

That test needed an escape hatch, because eight routes really did check a
capability — on the first line of the handler, invisible to a signature scan. It
got one: `ENFORCED_IN_BODY`, a dict of route → the marker call that does the
checking, asserted to still be present.

Eight exemptions is most of the reason to have the guard. And the reason all eight
were in bodies was not laziness. Every one of them expresses a DISJUNCTION:

- **Reading a memo** (seven routes in the output service — the memo list, a memo in
  full, a section's version history, one historic version, the diff between two,
  the assistant conversation, the assistant's pending suggestions) is permitted to
  anyone who *can edit a memo, OR can download one, OR can read the audit trail*.
  Four roles arriving by three different capabilities.
- **Classifying a document** is permitted to *a service token, OR the business
  administrator who configures the doctype masters* — the document service calls it
  on every upload, and an administrator may call it by hand to check that a change
  to the masters tags a sample file as intended.

`require(*capabilities)` is an AND: `require("a", "b")` means *holds both*. There
was no dependency shape in the codebase that could say "any one of these", so the
rule had nowhere to go but the handler. The shape was missing, not skipped.

## Decision

### `require_any` — the OR to `require`'s AND

`make_auth_dependencies` now returns a fourth dependency factory. All nine
services unpack it; two use it.

```python
require_view = require_any("cam:edit", "cam:download", "audit:read")
require_classify = require_any("masters:settings", service=True)
```

`service=True` also admits a service token. It tests `typ`, not a capability, on
purpose: being internal is a property of the token the services mint for each
other, not a permission a role can be granted.

The refusal names every way in — `requires cam:edit, cam:download or audit:read` —
because a bare 403 leaves the caller guessing which of three things they were
supposed to hold.

### One rule, named once, applied seven times

`VIEW_CAPABILITIES` stays the single definition and `require_view` is bound from it
once at module level; the seven routes carry `Depends(require_view)`. Spelling the
three capabilities into seven signatures would have made the rule visible in the
route table at the cost of making it driftable, which is a bad trade for a
security rule. A test asserts one binding and seven uses.

### Why the move matters when the old code was correct

In all eight handlers the check WAS the first statement, so nothing ran before it.
Nothing was exploitable. Three things were true anyway:

1. **The rule was not in the endpoint's contract.** "Who can read a finalised
   memo?" was answered by a constant two-thirds of the way down a 900-line file,
   nowhere near where every other authorisation answer lives.
2. **The failure mode was silence, not refusal.** A `Depends(...)` gate is applied
   by the framework before the handler runs; a handler *cannot* forget it. A body
   check is a line a person has to remember to type — and the next memo endpoint,
   copied from the seven above it, would ship authenticated and ungated while
   looking exactly right, because its neighbours all carried `current_principal`
   in their signatures too. That is precisely how `GET /api/runs/{id}` happened.
3. **Nothing structurally kept the check first.** Add a "load the cam so we can 404
   early" line above it and a 403 becomes a 404-or-200 — with every role-based
   test still green, because they assert the outcome for allowed and refused roles
   and both survive the check merely MOVING.

A test now asserts a refusal cannot depend on the handler: it_admin asking for a
cam that does not exist gets 403, not the 404 the handler would have reached for.

### The sweep resolves aliases, and trusts nothing else

`Depends(require_view)` names a dependency rather than calling a factory inline, so
the sweep resolves module-level `<name> = require*(...)` bindings. That resolution
is the one place the sweep trusts a NAME, so it accepts only a call to a known gate
factory: `require_view = current_principal` under a reassuring name stays
unresolved and the routes it guards are reported ungated. Verified by mutation —
regressing one route to `current_principal` turns four tests red including the
sweep; rebinding the alias to `current_principal` turns the sweep red on its own.

### `service` is not a role a person can hold

Found while deciding what `service=True` should test, and fixed here because the
answer depended on it. `POST /api/auth/users` validated `roles` against the five
human roles. `PATCH /api/auth/users/{id}` did not validate at all — so an it_admin
could edit any user into `roles: ["service"]`, the internal identity, which carries
`case:read`, `internal:write` and `genai:call`. A privilege grant by role name,
through the ordinary user-admin screen, with no capability check able to see it.

Both paths now call `_check_roles` against `rbac.ASSIGNABLE_ROLES`, derived as the
matrix minus `service` so a new role cannot be added to one and forgotten in the
other. The OIDC group mapper's own hardcoded copy of the same list is now that
constant too.

## Consequences

- `ENFORCED_IN_BODY` is empty, and the test that reads it asserts BOTH that any
  entry's marker really appears AND that the dict is empty — so it can never go
  vacuous, and a gate moving back into a body fails loudly with the reason.
- The mechanism stays, because a body check can be legitimate: a rule that depends
  on the REQUEST rather than only on the principal cannot be a dependency. An entry
  needs justifying, not just adding.
- Seven memo routes and the classifier keep exactly the role sets they had. Verified
  live through the gateway: analyst, reviewer, auditor and business_admin get 200 on
  all seven; it_admin gets 403 on all seven; business_admin and services classify,
  everyone else 403.
- `require_any` is now the shape to reach for when a rule is a disjunction, instead
  of widening `require` or writing the check by hand. `require_any()` with no
  capabilities raises at import — that gate is `require_service`.
- Whether business_admin should hold memo read AT ALL is still open and deliberately
  untouched: `VIEW_CAPABILITIES` includes `audit:read`, so it reads any finalised
  memo's full text. ADR-0016 records that as a standing decision; this change moved
  where the rule is enforced and not what it says.
