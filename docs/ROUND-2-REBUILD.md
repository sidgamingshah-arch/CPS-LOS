# Round 2 — built, verified, and lost. A rebuild brief.

Four units of the full-parity programme were built and independently verified, then **lost before
they were ever pushed**. The branches (`r2-projections`, `r2-cp-config`, `r2-rationale`,
`r2-connectors`) existed only in an ephemeral container, which was recycled between sessions. The
commits (`c9fe8ac`, `0145a9c`, `2cce715`, `3170b90`) are unrecoverable — `git cat-file -e` finds no
object, no branch ever reached `origin`, and the workflow journals that held the agents' own reports
went with the container. Roughly 14,000 insertions across 68 files.

**Why this file exists.** The code is gone but the design decisions are not, and they were the
expensive part. This is the rebuild brief, plus the findings each unit's adversarial verifier
measured — so a rebuild starts with the change-list already applied rather than re-earning it.

**The process failure, recorded so it is not repeated.** The same hazard had already been diagnosed
in this programme: commit `fe9c9de` was found stranded on a local worktree ref, salvaged
deliberately (PR #33), and a task note was written saying "the container is ephemeral, so if that
ref is lost the work is lost". Four larger units were then left unpushed across a session boundary
anyway. A stop-hook even prompted about unpushed commits and only the designated branch was pushed,
not the unit branches.

> **Rule this establishes: work is merged to the designated branch and pushed the moment a unit
> returns — before verification, not after. Preservation precedes judgement.** A verified unit that
> exists in one container is worth less than an unverified one that exists on `origin`.

---

## Unit A — projections depth (risk-service)

Closed the coverage row for 3-scenario / rolling-TTM / consolidation / version control, all of
which were verified absent beforehand (zero capability hits).

**Migration:** `risk-service V106__projection_versions.sql` — one `CREATE TABLE projection_versions`
plus two indexes. No `ALTER` of any existing table, so `projections` kept its exact V1 shape and the
existing view / drivers / sensitivity / confirm / Monte-Carlo behaviour stayed byte-identical. No
table rebuild.

**Design decisions worth keeping:**

- **Scenario deltas come from config, never Java constants.** Resolution was dual-source and both
  sources were config: the `PROJECTION_TEMPLATE` payload's own `scenarios` block first (so a bank
  that authors them on the template it owns wins), else a new governed `PROJECTION_SCENARIO_SET`
  master keyed by template key, shipped by its own `@Order(21)` seeder — `MasterSeeder` is shared
  and must not be edited, and `seedIfAbsent` cannot amend an existing record. Neither present →
  **409**, on the grounds that *a defaulted downside is a fabricated one*.
- **LIKELY is enforced to carry only zero deltas (409 otherwise)**, not merely reported as
  divergent. A "likely case" that differs from the base proforma is a second figure competing with
  the figure of record — the defect class the architecture exists to prevent.
- Deltas apply to the analyst's **effective** drivers (defaults merged with their overrides), not to
  the template default, so a scenario flexes what the analyst actually assumed.
- Amortisation and tax are deliberately not flexed — a contractual schedule and a statutory rate are
  not macro scenarios. A side effect is that the debt path is identical across scenarios, which
  makes the DSCR ordering WORST < LIKELY < BEST unambiguous.
- **TTM never re-derives annualisation.** It scales origination-service's *own* `annualisedValues`
  by `monthsUsed/12`; for a 6-month stub with factor 2.0 that is `reported × 2.0 × 0.5`, exactly the
  stub's own six months. Balance-sheet stocks are quoted as-at the latest period (a closing balance
  has no twelve-month sum). Four explicit not-computable buckets rather than plausible wrong
  numbers: `INCOMPLETE_WINDOW`, `MIXED_CURRENCY`, `NO_FULL_COVERAGE_LINES`, and per-line refusals
  for `DEBT_SERVICE` (flow + stock, would double-count the stock leg) and for any flow line reported
  for fewer than twelve months. `flowLines` is **null**, never `{}`, when nothing can be stated.
- **Consolidation is named for what it is:** `consolidationBasis: UN_ELIMINATED_AGGREGATION` and
  `intercompanyEliminated: false` in the payload, because intercompany eliminations are not
  performed and a field name must not let a reader assume otherwise. Membership comes from the
  existing `Counterparty.groupId` / `CounterpartyGroup` via the same endpoints decision-service's
  group decisioning and portfolio-service's roll-up already use — risk-service stores no parent
  field. Untagged obligor → `SOLO` (a fact); unreadable upstream → 502/409, **never a silent solo**.
- Money lines are summed; **ratio lines are re-derived** with the same evaluator (summing a ratio is
  meaningless — three members at DSCR 1.5 do not consolidate to 4.5). The split is read from the
  formula's own identifier set rather than a hand-maintained list that would drift.
- A solo consolidation reproduces the solo grid byte-for-byte — the cheapest proof the path adds no
  second implementation.
- **Version chain:** a re-run supersedes by pointer; a CONFIRMED version requires a written reason
  (409 without) and a different named human (403 `forbiddenAutonomy`), and the override stamps a
  HUMAN audit event.

**Verifier findings not yet fixed (apply these on rebuild):**

1. *(medium)* A no-financials obligor turned the consolidated proforma into an **empty grid still
   labelled `CONSOLIDATED`** — measured live: `status "CONSOLIDATED"`, `currency null`,
   `includedCount 0`, `excludedCount 5`, `years[0] == {"year":1,"values":{}}` — and cascaded into
   excluding every healthy sibling as `CURRENCY_MISMATCH` against "(unstated)", because the
   obligor's currency is only set *after* the `continue` that skips an excluded parent. Refuse, with
   an explicit bucket, rather than labelling an empty grid consolidated.
2. *(medium)* The confirmed-projection supersede lock is **cleared by a no-op driver edit**.
   `setDrivers` sets status `DRAFT` unconditionally — including for `{"drivers":{}}`, which changes
   nothing — and that endpoint has neither SoD nor a reason requirement, while the act it unlocks
   demands both. Measured: confirm → supersede refused 409 → empty driver edit → supersede
   succeeds 200. A lock with a no-op key is not a lock.

---

## Unit B — CP configuration depth (config-service + decision-service)

Screens and sections keyed by (facility type × counterparty type), mandatory-vs-editable as separate
axes, a pre-populate toggle, and payload validation at maker-submit **and** checker-approve so a
checker sees a finding rather than a JSON diff.

**Verifier findings not yet fixed — one is HIGH:**

1. *(high)* **One governed record had two answers.** `CpConfigValidator` reads `editable`,
   `prePopulate` and `targetDays` off *flat-shape* items and tallies them into its authoring summary,
   while `ConditionPrecedentService` hardcoded the flat item to `editable=true`,
   `populateMode=NOT_APPLICABLE`, `targetDays=null`. So the control the unit existed to add —
   "mandatory must not be removable, non-editable must not be amendable, enforced server-side" — did
   not exist for the 18 shipped flat records, and the authoring screen counted axes the consumer
   discarded. **Fix: stop hardcoding; read the declared values.** The validator already parses them
   and the data model already carries them — the consumer was the liar, not the schema.
2. *(medium)* Same root cause, pointing the other way: the gate **hard-refused a flat payload it
   could not prove wrong**, with a reason that is factually false for that shape (it called a
   condition unsatisfiable when the consumer forced `editable=true`, making it amendable). The brief
   said refuse only what you can *prove* wrong; warn on the merely unusual.

**Carry forward:** backward compatibility is the sharp edge. Eleven CP_MASTER templates ship in the
flat `{items:[...]}` shape and existing suites assert against them. The structured shape must be
additive or migrated, and either way every existing CP assertion must still pass.

Also preserve R10-G's fix here: the CP consumer previously treated "a record exists" as a literal
hit, so an **empty literal template shadowed a populated canonical one** and seeded zero CPs. The
alias-aware `LITERAL_THEN_CANONICAL` lookup must stay, and the suite should keep asserting it.

---

## Unit C — historical-rationale retrieval (decision-service)

Precedent retrieval for the credit decisioning template. Read-only over decision history;
`CreditDecision.rationale` and `CommitteeVote.rationale` are the real columns.

**Design bounds that must survive a rebuild:** `AuditEvent`'s queryable columns are exactly `id,
service, actor, actorType, eventType, subjectType, subjectId, summary, occurredAt` — **there is no
full-text index and no vector store**, so semantic similarity is not available and must not be
implied. Deterministic selection by comparable attributes the platform already holds (segment,
sector, facility type, grade band, exposure band, jurisdiction, outcome), quoting recorded rationale
verbatim with a citation a reader can follow back to the row.

Governance shape: retrieval is decision *support*, not a decision. Quote, never summarise into a new
claim; any AI synthesis over the retrieved set is advisory with its own entity, `audit.ai`, and a
human-confirm gate. Every precedent carries a citation or is not returned. The **selection rule is
stated in the response** so a reader can tell why a precedent is in the set. Be honest about
thinness — one comparable is reported as one, never padded by silently widening the criteria.

**Verifier findings not yet fixed:**

1. *(medium)* A deal-subject retrieval returned **the subject's own obligor's other deals as
   independent precedent** — `ownApplicationReferences = Set.of(reference)` passed only the subject
   deal, where `ClientPlanningTemplateService` passes *every* application of the client. Proved via
   the API: one counterparty, two decided deals, `matched=1`, sufficiency driven entirely by that
   borrower's own history. It is the evidence-inflation the unit's own `SUPERSEDED_DECISION` filter
   exists to prevent, arriving by a different call order.
2. *(medium)* Two of the nine published selection criteria (`CURRENCY_MISMATCH`, `GRADE_BAND` /
   `GRADE_UNKNOWN`) had **no negative control** — deleting both filters left the suite 80/0, because
   all 18 fixture rows shared one currency and one grade band. The "bucket asserted at count 0"
   pattern. A fixture must contain a row each filter actually excludes.

---

## Unit D — collateral inbound e-mail + `COLLATERAL_REGISTRY` (helix-common + origination-service)

Two gaps on one seam. `COLLATERAL_REGISTRY` was the last declared `SourceSystem` with no adapter
(every other source had 2–5 consumer files). Inbound e-mail was absent entirely — the twelve
`EMAIL_TEMPLATE` files are all outbound.

Both built on the canonical contract: `Envelope<RAW>` → `Connector.validate/map` → `IngestionGuard`
(idempotent on `(source, idempotencyKey)`) → domain → `Ingestion.Result`, following the shipped
screening-vendor and core-banking adapters rather than inventing a second ingestion shape. A
simulated provider is correct — swapping a real endpoint in must be config, not code.

**The invariant that matters most here, and must be re-asserted:** the human apply-gate is the sole
writer of `Collateral.marketValue`. An e-mail is an unauthenticated, unsolicited input — the least
trustworthy thing that can enter the platform — so it reaches a figure only through the same
named-human gate a hand-uploaded document does, and never one step further. Mail content is
**data, never instructions**. A registry-reported prior charge must not silently re-rank the bank's
security: surface it, gate it. The registry's credit-consequential field is whether a **prior
charge** exists — the bank's security ranking behind someone else's.

**`helix-common` is touched, so the build needs `clean`.**

**Verifier finding not yet fixed:**

1. *(medium)* `chargePosture` could not distinguish a **partially searched** deal from a fully
   searched clean one: `searched` was a deal-level boolean derived from `!rows.isEmpty()`, the
   response carried no holdings count, and the "not searched" caveat was emitted only when the
   finding list was empty. Measured: a deal with four PROPERTY holdings, one searched clean, reported
   `searched: true` with the advisory-evidence note and no mention of the other three. Report
   coverage, not just presence.

---

## Round 2 scoping facts, still valid

Verified by capability probe, not by reading the status table:

| Gap | Status at the time |
|---|---|
| Multi-actor approval state machine | **Not a gap** — `WorkflowEngine` (949 lines) is one: guarded advance/record, block/unblock, send-back, withdraw, parallel stage groups, `ANY`/`ALL`/`QUORUM:n` joins, SLA + auto-movement sweeps. The real residue is that decision-service's committee/DoA approval runs its own `CommitteeVote` quorum instead of calling it. **Decision taken: fully route committee approval through `WorkflowEngine`**, not merely delegate the arithmetic. |
| 3-scenario / rolling / consolidation / version | Real — unit A |
| CP screen/section configuration | Real — unit B |
| Historical-rationale retrieval | Real — unit C (rationale text existed in 33 files; retrieval did not) |
| Inbound e-mail collateral capture | Real — unit D |
| `COLLATERAL_REGISTRY` feed | Real — unit D |
| Connector per-source depth | **Same gap** as the row above, not a separate one |

**Method note that cost something to learn:** "check against the code, not the row text" is not
enough. A grep for a class name you invented proves only that you guessed the name wrong — the
`WorkflowEngine` row was mis-marked exactly that way. Probe by **capability** (the behaviour, the
endpoint, the enum value, the column) and treat a zero result as a question, not an answer.
