# ADR-0047 — The approver sees what a change affects, and scheduled dependents block retirement

**Status:** accepted · **Date:** 2026-11-07
**Amends:** ADR-0003 (the retire rules: a dependent in a published version scheduled to come
into force now blocks a retirement as one in force does, when the retirement is proposed
and again when it is approved; and the refusal is the impact report's own blocking list)
**Builds on:** ADR-0033 (a report that left something unassessed never reads as "nothing is
affected"), ADR-0016 (a master-config report names masters, never a case)

## Context

The approver of a master change saw a JSON diff and, on a retirement only, a 409 naming at
most five blockers, read from the version in force today. A template v2 published to come
into force next month could require a document type that was then retired without a word,
and on v2's day every run of the template failed on a type with no published version. What a
change merely weakens (a policy no longer checked, a prompt variant no longer used) was not
said at all.

## Decision

### 1 — One report for both decisions

- `master_config/impact.py` is pure. `main.py` reads the rows and the one setting the report
  needs and hands them to a `Catalogue` of the current and scheduled published versions,
  which answers `retire_impact(mtype, key)` and `publish_impact(mtype, key, version)`.
- **`GET /api/masters/{mtype}/{key}/impact`**, with an optional `?version=N`, for
  `masters:read`. Without `version` it reports retiring the item; with it, publishing that
  version. A draft or in-review version also needs `masters:draft` or a service token, as
  reading the version does ("only published versions are visible to this role").
- The answer is `{mtype, key, change, version, replaces, effective_from, blocking, affected,
  changes, not_assessed}`. Each entry of `blocking` and `affected` is
  `{mtype, key, version, via, effect, message}`, with effect `blocks_runs` (run creation
  would fail with `not_published`), `degrades` (something silently weakens) or
  `informational`.
- It writes nothing, so it emits no audit event, and it names masters, never a case.

### 2 — The retire guard is the report

- `_retire_blockers` returns the report's blocking messages, so the refusal and what the
  approver was shown cannot disagree. The existing messages are unchanged, and the 409 still
  names at most five; the report lists them all.
- A dependent in a scheduled published version now blocks, with its own message, for example
  "template 't' (v2, in force from 2027-01-01) requires it". This applies when the
  retirement is proposed and when it is approved, so a retirement proposed before this
  release is refused at approval too.

### 3 — Reported, never blocking

- `{{doc:x}}` placeholders, policy `evidence_doc_types`, validity rules, `kpi.sections`
  (shown with the current `kpi_injection_enabled`), a variant's `product_code`, code-list
  children and a document type's `active` flag are listed and never block.
- `not_assessed` names what lives elsewhere: the house heading mapping, the industry library,
  runs already created ("each keeps the master versions it was created with"), and, where
  they apply, cases and the platform's own code.

### 4 — What the screens show

- The approve and retire modals of `MasterDetail.tsx` and `PromptEditor.tsx` render the
  report in an impact panel, and their confirmation hints are worded from it.

### Corrected after review

- **FX-W3-6: retiring a policy or a prompt variant says what it weakens.** A policy's
  retirement adds a `degrades` entry, "every new run for a case exposed to country {KEY}
  stops checking its {n} item(s)", or, for the generic policy, "every new run, for any case,
  stops checking its {n} item(s)", and adds cases to `not_assessed`. A variant's retirement
  adds a `degrades` entry saying new runs for the transactions it matches are drafted from
  the base prompt instead, and names up to three other in-force variants that can take them
  (accepted deviation, fix gate point 10). Both are affected, never blocking. This changes
  R-W3I-4's list; the ruling wins.
- **FX-W3-7: a version that comes back broken is reported, not refused.** When retiring
  brings a shadowed version back into force, or a scheduled version brings the item back on
  its day, that version's own outbound references are checked as a publish checks them. Each
  one it needs that will not be in force is an affected `blocks_runs` entry naming the
  returning version, the master it needs, and what to do: publish that master, or retire the
  returning version too. The guard is unchanged: an admin can reach a shadowed version only
  by retiring the one in front of it. The "brings vN back" and "comes into force on" entries
  come from the timeline the retirement leaves, and the withdrawn entries appear only when
  nothing of the item stays in force (fix gate point 10).
- **FX-W3-8 and FX-E2E-2: the confirmation text agrees with the panel beside it.** Approving
  a future-dated version says the version before it stays in force until that day; a plain
  replacement says approving retires the version before it; a first version says approving
  publishes it as the first published version, and never that anything is retired. Retiring
  says it brings vN back, or that a scheduled version comes into force on its day, and only
  otherwise that the item stops resolving for every new transaction. One helper words the
  hint on both screens, and MasterDetail's page hint never claims a retirement (fix gate
  point 11).
- **FX-E2E-4: a publish panel does not say "Blocking".** On a publish confirmation the
  heading is "Would stop new runs (N)", with "Approving is still allowed. Publish what is
  named here first, or new runs of this version will fail." A retirement keeps
  "Blocking (N)".
- **FX-E2E-8: the panel's wording.** A first version lists no field changes; "the co-pilot"
  is "the assistant" in every sentence; `informational` entries render under "For information
  (N)", outside the "Affected (N)" count; the `via` code moves into a tooltip; and the approve
  button's tooltip is the same on both screens. This changes R-W3I-5's change list for a
  first version; the ruling wins.
- **FX-E2E-10: retiring a type the platform reads by its code.** Retiring a document type the
  services read by fixed code (`READ_BY_CODE`, 11 codes, among them `rac_criteria` and
  `industry_report`) adds a `degrades` entry, "the platform's own code names this type, so
  ...", and every document type retirement's `not_assessed` says the platform's own code may
  read a type by its code beyond the ones the report names. A test holds the list to each
  reader's constant.
- **FX3-4: the policy retirement names its scope as the screens do**: the country in
  capitals.
- **FX4-4: the generic policy's reason is not about countries.** Retiring the generic policy
  adds the plain cases reason ("the document service keeps them, and this report names
  none"); a country policy keeps the exposure reason.
- **FX4-7 and FX5-6: one flow names the item one way.** The retire modal, the retirement
  toast, the version modal and the approve and reject titles name a country policy as the
  screens show a country ("Retire IN"), through `itemName(mtype, key)`.

## Consequences

- An approver sees, before deciding, what the change blocks, what it weakens, what it changes
  and what the report could not assess.
- A retirement that would break a scheduled version is refused before that version's day,
  not discovered on it.

## Residuals

- **A version that never comes into force.** A version dated after a higher-numbered version
  that is in force on its day never comes into force. The engine approves it without a word,
  and its publish report shows it replacing that version. Handling it needs a ruling on what
  `replaces` and `changes` mean for it.
- **Item order on PostgreSQL** is store order, with no ORDER BY, as before.
- **Unused prompts still block.** A prompt's `source_doc_types` is labelled `blocks_runs` even
  when no template uses the prompt, as the guard always held it.
- **A retirement report with nothing to retire.** For an item that has only a scheduled
  version, the report still lists its facts, while the retire routes refuse it as having no
  published version.
- The version editor titles its modal "New version — in" for a country policy
  (`VersionEditorModal.tsx`), and MasterDetail's header and the masters list show a country
  policy's key in lower case.
- MasterDetail keeps the amber "retirement proposed by" chip on a version already retired.
