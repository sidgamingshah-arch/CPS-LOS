# Four-product alignment — decisions of record

Helix, FinExtract, AI CAM and Auto-scoring are converging. The seams between them were mapped
earlier in this programme; four of the open questions have now been **decided by the repo owner**
and are recorded here before any code is built on them, so a later reader can tell a decision from
a default.

Three of the seven remain open and are listed at the end.

---

## D-A1 — A model-derived figure may reach a figure of record only through a human adoption, and that adoption may be made **per batch**

**Decided: adoptable in bulk, per batch.**

A named human adopts a whole FinExtract batch in one governed act rather than field by field. The
machinery already exists and is already asserted — `ModelEngine`'s recommendation path holds
machine-sourced values out of the scored set, withholds the composite while any is unadopted, and
bars the adopter from confirming the composite they fed.

**What this decision trades, stated plainly.** Per-batch adoption records that *someone accepted
four hundred numbers*, not that *someone checked this one*. That is a weaker claim than per-figure
adoption and the trail must not dress it up as the stronger one. So the implementation obligation
that comes with this decision is:

* the adoption event names the BATCH and its size, and says in terms that it is a batch acceptance;
* every figure carries its batch's adoption reference, so a reader of any single figure can see it
  was accepted as one of N rather than individually;
* the adopter is still barred from confirming anything the batch feeds — bulk adoption changes the
  granularity of the act, not its segregation of duties.

Rejected alternative worth recording: *trusted source, audited only*. It was the cheapest and would
have ended the property the e2e asserts today — that no model output reaches an authoritative figure
without a named human. That property is the product.

---

## D-A2 — origination-service remains the SOLE owner of period length and annualisation

**Decided: origination stays sole owner.** FinExtract supplies raw periods; origination computes
`periodMonths` and the annualisation factor exactly as it does now.

This preserves a property the platform already depends on in two places: the rolling-TTM path scales
origination's own `annualisedValues` rather than reconstructing a factor, and `ModuleSourceResolver`
quotes the ratio set origination published rather than re-deriving it. A second owner of the factor
would make both of those a guess about which owner was right.

FinExtract's own period figures become INPUTS, not answers. Where they disagree with origination's,
that is data to surface, not a figure to choose between — and nothing in this decision authorises
silently preferring either.

---

## D-A3 — FinExtract's chart of accounts is authored as a governed `FINANCIAL_TEMPLATE`

**Decided: FinExtract authors a FINANCIAL_TEMPLATE.**

Rather than a new concept, FinExtract's chart becomes a master record in config-service and inherits
the machinery that already exists around templates: maker-checker with SoD, the payload gate that
refuses a formula which would silently resolve to 0, `StandardRatios`' undefined-denominator rules,
and the authoring validator. No mapping layer, and no second vocabulary to drift.

Rejected alternative worth recording: *a mapping layer at the seam*. It ships fastest and it is the
wrong shape here — a mapping between two charts of accounts drifts, and drift in a chart of accounts
is a **wrong figure**, not a wrong label.

The known cost: FinExtract's chart must be expressible in the template grammar. Where it is not,
that is a gap to report against the grammar — not a reason to keep a private chart.

---

## D-A4 — build the FULL shared identity spine

**Decided: full shared identity spine**, not the minimal step.

The minimal option on the table was "take CAM's one additive column now, leave Workbench alone, and
write FinExtract's scoping question down". The owner chose the complete spine instead, so obligor
identity is unified across all four products.

**This is the largest single change in the programme and must not be started blind.** It touches
every product's persistence, and Helix alone resolves obligor identity through
`Counterparty.groupId` / `CounterpartyGroup`, the dedup and negative-check masters, the
`SourcedProfileField` provenance rows and the initiation lifecycle. The next step is therefore a
written scope — what identity means in each product, which product owns a minted identifier, what
happens to the identifiers already issued, and what the migration does to rows that exist — and not
a first commit.

Recorded as the decision; the scope is the deliverable that follows it.

---

## Still open

Three of the seven have not been decided and are not guessed here:

* **Audit: ingress vs federate** — whether the other products' audit events land in Helix's
  append-only trail, or stay in their own and are federated for reading. Note the constraint this
  programme has established the hard way: an audit event's `actorType` must be a fact about what
  happened on that run, so a federated read has to carry each source's own attribution rather than
  flatten it.
* **OCR / LLM provider consolidation** — whether the four products share one provider boundary. This
  intersects `KNOWN-DEFECTS.md` D5: today every advisory-invariant assertion in Helix's gate runs
  with `provider: none`, so consolidating providers without a recorded-provider lane would widen a
  surface nothing exercises.
* **Four React SPAs** — whether they merge, share a design system, or stay separate. Helix's
  governance vocabulary (`AiBadge` / `HumanBadge` / `DeterministicBadge` / `GovFlow` /
  `ProvenanceBadge`) is the part that must survive any merge: it is how the product states which
  outputs a model touched, and three rounds of this programme went into making those labels true.

---

## Replacement decisions (owner, 2026-11-19): your products replace Helix's counterparts

- **Auto-scoring → answers only.** Auto-scoring (AI-Model-scoring) supplies the per-question answers with evidence and citations behind Risk Lab's auto-score. A named human adopts each answer. Helix's deterministic rating engine stays the grade of record.
- **AI CAM → Helix figures go in as input.** Helix passes its figures of record to AI CAM as input. Sections that are purely figures stay deterministic, rendered by Helix and never re-typed by a model. AI CAM writes the narrative around them.
- **Built-ins → offline fallback (owner revised the same day).** The imported module is the primary path. Helix's existing counterpart stays only as the offline fallback when the module is unreachable. The fallback is clearly labelled and audited as such (SYSTEM / modelCall=false), never presented as the module's output.
- **FinExtract basis → the analyst picks per deal.** The person adopting a FinExtract run as a batch (D-A1; one run is one batch) chooses consolidated or standalone. The choice is recorded with the adoption.

Blockers found in the products themselves, to be fixed upstream or with a thin sidecar:
- Auto-scoring only accepts requests from localhost and uses session-cookie sign-in with CSRF.
- AI CAM's gateway uses port 8080, which is Helix's.
- None of the three accepts Helix's user identity, so each records a service account. Helix's own audit trail keeps the named human.

- **Auto-scoring's configuration engine → PD modelling (owner, 2026-11-19).** Auto-scoring's configuration engine, the governed authoring of model structure, weights, grade scale and grade-to-PD calibration, is brought in for PD modelling in CPS. Read together with the "answers only" decision, CPS's deterministic engine still computes the grade and PD of record. The configuration engine becomes where the PD model is authored and versioned. Design in progress: how a published configuration enters CPS's governed MODEL_DEFINITION / RATING_PD_MAP under maker-checker and dual sign-off, and how the version is pinned on every rating.
