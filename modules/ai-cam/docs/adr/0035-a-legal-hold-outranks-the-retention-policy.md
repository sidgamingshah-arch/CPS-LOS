# ADR-0035 — A legal hold outranks the retention policy, and a purge must be findable

**Status:** accepted · **Date:** 2026-09-24
**Amends:** `common/retention.py` (three rules) · ADR-0021 (registers the
`retention.` family, which belonged to neither)

## Context

Retention destroyed on row age and nothing else:

```python
select(Case).where(Case.created_at < cut)      # document
select(Cam).where(Cam.created_at < cut)        # output — no Cam.status predicate
select(Run).where(Run.created_at < cut)        # orchestration
```

Four separate problems followed, and a review found all four in one subsystem.

**No hold.** A signed memo on a file under dispute went on its seventh
birthday. The only lever was `retention_enabled`, which is bank-wide: switching
retention off for every transaction to protect one is not a control, it is the
absence of one.

**A dry run that could not say what was at stake.** `{"cams": 137, "sections":
…}` does not tell an operator whether any of the 137 was signed. Forty signed
memos and forty abandoned drafts are the same number and not remotely the same
sweep.

**Destruction that no search could find.** The purge emitted `entity_id="*"`
with counts — no `case_id`, no `cam_id`, no label — and `retention.` matched
neither `CONFIGURATION_PREFIXES` nor `CASE_PREFIXES`. Probed live: a
borrower-name search returned nothing, a `case_id` filter returned nothing,
`scope=case` returned nothing, and the action was absent from the SPA's picker.
ADR-0021 states the rule that breaks: *"an action in neither is an event no
screen shows."*

The guard test that should have caught the last of these **passed while being
violated**, because it scanned for `action="literal"` and the sweeps pass
`action = "retention.scan" if dry else "retention.purged"` through a variable.

**An ordering effect.** The document sweep anchors on `Case.created_at` and the
output sweep on `Cam.created_at`, and a case is always created before its memo —
so the documents grounding a LIVE memo were destroyed first, leaving that memo's
figure-level citations pointing at deleted sources.

## Decision

**1. The hold lives on the Case, and every sweep honours it.** `Case.legal_hold`
with a reason, a placer and a timestamp; `PATCH /api/cases/{id}/legal-hold`
under a new `case:hold` capability. The reason is required to place one and
ignored to lift one, because "why is this file exempt from the bank's own
retention policy" is the question a records officer will be asked, and an
unexplained hold is indistinguishable from a bug.

**2. The other two services read it, and do not delete if they cannot.**
`GET /api/cases/holds`, one call per sweep, through
`retention.held_case_ids` — which raises `HoldsUnavailable` rather than
returning an empty set, because an empty hold list and an unreachable service
are the same value and opposite facts. Every other cross-service read in this
platform fails open; the cost there is a worse memo, and the cost here is
destroying a file the bank was required to keep.

**3. A dry run reports what is at stake.** `counts_by(rows, "status", prefix)`
puts `cam_final`/`cam_draft`, `case_open`/`case_drafted`, `run_complete`/… in
every summary, alongside `held` and `deferred_pending_memo_purge` — so a sweep
that destroys nothing says why.

**4. One audit event per destroyed entity.** Carrying the `case_id`, the
`cam_id`, the borrower's name as `entity_label`, the status, the signer and the
retention window. `retention.` is registered in `CASE_PREFIXES`, because a purge
destroys a TRANSACTION's data. A dry run emits the summary and no per-entity
event: a row saying a memo was purged when it was not is worse than no row.

**5. The guard test resolves a ternary.** `_emitted_actions` walks assignments
and `ast.IfExp`, and `test_audit_scoping` now shares that one extractor instead
of keeping a regex of its own. Over-collecting a name can only make the scan see
MORE actions, and an action it cannot see is the failure.

**6. A case outlives its memos.** The document sweep asks the output service
which cases still hold a CAM (`GET /api/cams/case-ids`, service-only) and defers
those. The memo goes on the sweep before its case does.

## Consequences

- `case:hold` is granted to `auditor` and `reviewer`: the two roles that already
  read every case. A dedicated records role is the natural next step and needs a
  case surface of its own; a business admin reads no case identity by design
  (ADR-0016), so it cannot name the transaction to hold.
- Two sweeps now decline rather than run when a cross-service read fails. That
  is a deliberate availability-for-safety trade, logged at WARNING, and the
  summary says `skipped` with the reason.
- The hold is one flag in one place rather than a flag per service kept in step
  by a fan-out. A fan-out that half-fails leaves a hold that does not hold.
