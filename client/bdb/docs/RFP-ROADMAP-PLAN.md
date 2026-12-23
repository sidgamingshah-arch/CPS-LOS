# Roadmap batch 6 — what the LOS BRD (Bahrain, 2026-12) asks for, as product

**Source.** A 211-line alignment of the LOS business-requirements document (sections 3.1 to 7) against the Helix code
base, each line rated with its evidence (summary: 32 met, 14 configurable, 91 partial, 26 adapter, 11 deployment,
3 by-design-different, 29 gap, 5 vendor). This plan takes the lines that recur in bank RFPs and turns them into
product. Section numbers below (§3.1.10 …) are the BRD's.

**How lines were sorted.**

| Kind of line | Where it goes |
|---|---|
| Recurs across bank RFPs, or cheap on the existing foundation | **This roadmap** (Themes H to U) |
| One bank's or one country's systems (WATHIQ, MOIC Sijilat, BCRB, Tamkeen, the bank's digital channels, AML engine, CBS) | **Implementation adapters**, built on Theme U so a new source is configuration, not code |
| Organisational or contractual (certifications, escrow, support SLAs, UX designer, pen-test) | **The bid response** |
| Outside an origination system (the bank's own balance sheet, income and cash-flow statements, §3.4.1–3.4.3) | **Not built**; Helix keeps its credit-portfolio share (composition, provisions, RAROC) |

Sizes and horizons are the ones in `docs/PRODUCT-ROADMAP.md` (S ≤ 1 round, M 2–3, L 4+; Now = next quarter, Next =
3–6 months, Later = 6–12 months).

---

## Owner decision (2026-12-10): automated credit decisions are in scope

> **Decided.** Helix will make automatic credit decisions — approve, decline, or refer to people — as banks now do
> for defined products. The decision is made by a **deterministic policy that named people signed**, inside limits
> they set; **AI never decides**, and no AI output is an input to an automated decision.

This changes the product's one-line thesis from "a named human decides" to:

> **AI where it helps. A named human decides — or a signed policy decides, inside limits named humans set.
> Deterministic figures throughout.**

What does **not** change: every figure of record stays deterministic; the AI / advisory invariant stands (no advisory
engine moves an authoritative figure or decision); the human decision endpoint keeps refusing a non-person (403); and
an automated decision is attributable, reproducible, reversible by a person and monitored. Theme H is the design.

---

## Theme H — Automated decisioning (the centrepiece)

**BRD lines it closes:** §3.1.7-h eligibility, §3.1.10-a automated approve / decline, §3.1.10-e report on automated
declines, §3.1.12-b instant approval from the calculator, §3.1.13-a/b real-time decision rules, §3.1.2-b and §3.1.3-c
business / individual eligibility, §3.4.7 applications decided automatically with reasons.

### H.0 The rules of the automated lane (the invariants the e2e asserts)

1. **Only a signed policy decides.** The `AUTO_DECISION_POLICY` rule pack is dual-signed like `RATING_PD_MAP`
   (policy approver + model-risk signer, neither its author, both persons). Unsigned, inactive or suspended ⇒ nothing
   is decided automatically; every case **refers** to the normal DoA route, byte-identical to today.
2. **Deterministic inputs only.** The policy's input vocabulary is a closed list of figures and facts of record:
   rating of record (grade, PD, pinned pack), price of record, confirmed spread ratios, the eligibility assessment
   (H.1), bureau facts of record, KYC / screening state, exposure-norm evaluation, deviations, EWS signals, amounts in
   one currency at governed FX. The validator **refuses** a pack that names an advisory source (RAG, macro overlay,
   AI CAM, commentary, Credit Intel, Auto-scoring suggestions, extractions not confirmed).
3. **Narrow and explicit scope.** Per scheme: jurisdictions, segments, products, a maximum deal amount and obligor
   aggregate (one currency), maximum tenor, minimum grade / maximum PD. Outside scope ⇒ REFER.
4. **Three outcomes only.** `AUTO_APPROVE` (with the scheme's standard conditions), `AUTO_DECLINE` (with reason codes
   from the `DECLINE_REASON` list, customer-facing text included) and `REFER` (normal routing). A rule that cannot be
   evaluated — a missing or stale input — is REFER, never a decision.
5. **Pinned and reproducible.** Every automated decision records the pack code + version, the rule that fired, and
   every input by id + version (rating, price, spread, eligibility, bureau, screening, FX snapshot). Re-running the
   same pack over the same pins gives the same outcome (`/replay` endpoint, asserted).
6. **Attributable.** Actor `system.auto-decision` (declared `principalKind: SERVICE`), actorType SYSTEM, the decision
   carrying `decisionMode: AUTOMATED`, `decidedBy: policy:<code>@<version>` and the pack's signers as `authorisedBy`.
   Audit: `AUTO_DECISION_MADE` / `AUTO_DECISION_REFERRED`.
7. **A person can always reverse it.** Override by a person holding the authority the case would have routed to
   (reason required); appeal of an automated decline by the RM of record (routes to people). Both are human gates.
8. **Watched.** Post-decision QA sampling, outcome monitoring with drift thresholds, and a kill switch that a CRO-role
   person can pull instantly (maker-checker to resume).
9. **Shadow first.** A scheme starts in `SHADOW` mode: the engine records what it *would* have decided beside the
   human decision and decides nothing. Promotion to `DECLINE_ONLY`, then `APPROVE_AND_DECLINE`, is a new signed
   version, gated by the impact preview (H.6).

### H.1 Eligibility rule engine — M, Now

- **Master / pack:** `ELIGIBILITY_POLICY` (maker-checker; one record per jurisdiction × segment × product or scheme):
  criteria as `{id, label, applies: subject|ubo|guarantor, expr, severity: HARD|SOFT, reasonCode}` over the bounded
  formula grammar in helix-common `formula` (the same one ASSESSMENT_METHOD uses), with a first-match selector (the
  `SCORING_APPROVAL_POLICY` pattern). One schema in helix-common (`EligibilityPolicySchema`), run at draft, at
  sign-off and by the evaluator (the B1 pattern).
- **Evaluator:** pure, in helix-common (`EligibilityEvaluator`), so origination, decision and the calculator share it.
- **Runs at:** prospect summary (counterparty), application create (origination — a HARD fail warns and blocks
  routing, it does not block capture), and before routing (decision). Each run is an append-only
  `EligibilityAssessment` with inputs, results per criterion, pack pin. A SOFT fail needs a person's override with a
  reason (SoD: overrider ≠ RM of record).
- **API:** `POST /origination/api/applications/{ref}/eligibility/evaluate`, `GET …/eligibility`, `POST
  …/eligibility/{id}/override`. UI: an Eligibility card on Deal Workspace and the New-deal modal (PASS / FAIL with
  each reason).
- **e2e:** `e2e_eligibility` (HARD / SOFT, override SoD, pinning, no figure of record moved).

### H.2 `AUTO_DECISION_POLICY` rule pack — M, Now

- Payload per scheme: `mode` (`OFF | SHADOW | DECLINE_ONLY | APPROVE_AND_DECLINE`, default OFF), `scope`, `requires`
  (evidence list: KYC verified, screening clear, spread confirmed *or* bureau-only for tickets under a cap, eligibility
  PASS, norms not breached, no deviations, no open EWS, rating confirmed), `declineRules[]`, `approveRules[]` (each
  `{id, expr, reasonCode}`), `standardConditions[]`, `qaSampleRate`, `driftThresholds`, `appealWindowDays`.
- Validator `AutoDecisionPolicyValidator` (helix-common): closed input vocabulary (H.0 rule 2), every reason code
  exists in `DECLINE_REASON`, approve rules strictly inside scope, amounts with a currency. 400 at draft, 409 at
  sign-off; activation of a mode above SHADOW needs the impact-preview acknowledgement (H.6), like the Calibration
  Impact Preview.
- Seeded: one illustrative SME scheme per jurisdiction, mode OFF, labelled ILLUSTRATIVE.

### H.3 The automated decision path — M, Now

- `AutoDecisionService` in decision-service, called inside `DecisionService.initiate` **before** DoA routing, under
  the same `routeLock` and `KeyedLock("auto-decision", ref)`; idempotent per application + pack version.
- Outcome REFER ⇒ routing exactly as today (asserted byte-identical). AUTO_* in an allowed mode ⇒ a `CreditDecision`
  in status DECIDED with `decisionMode AUTOMATED` and the pins (H.0 rule 5), written to the lifecycle outbox so
  origination's derived status, workflow evidence, CAD, sanction letter, limits and MER follow unchanged. SHADOW ⇒
  an `AutoDecisionShadow` row beside the human route; nothing decided.
- The human `decide` endpoint is untouched (still person-only). There is **no** endpoint that accepts "decide as
  system"; the automated path is reachable only from routing.
- Migrations (decision-service, SQLite + PostgreSQL twin, numbered above the floor): `auto_decisions`,
  `auto_decision_shadows`, columns on `credit_decisions` (`decided_by_policy`, `policy_pack_version`, `pins`).
- **e2e:** `e2e_auto_decisioning` — OFF / unsigned / suspended / out of scope / missing evidence all REFER with the
  route byte-identical; AUTO_APPROVE and AUTO_DECLINE land with pins and reasons; an advisory source in a pack is
  refused; the human decide endpoint still 403s a non-person; replay reproduces; two instances race once
  (`e2e_postgres_profile` addition).

### H.4 Override, appeal and customer reasons — M, Next

- **Override:** `POST /decision/api/decisions/{ref}/auto/override {outcome, reason}` by a person whose authority is ≥
  the tier the case would have routed to (DoA evaluated, recorded), within the policy's window; supersedes the
  automated decision (append-only, both kept).
- **Appeal:** the RM of record appeals an automated decline (`…/auto/appeal {reason}`) ⇒ the case routes to people
  with `REFERRED_ON_APPEAL` on the trail.
- **Reasons:** a `DECLINE_REASON` CODE_VALUE list with customer-facing text (shared with Theme K's reason codes);
  the decline notice to the RM and the applicant goes through Theme J's notifications.
- **e2e:** override authority, window, SoD, appeal routing, notice text.

### H.5 Monitoring, QA and the kill switch — M, Next

- **QA sampling:** `qaSampleRate` of automated approvals open a review WorkItem for a credit officer (confirm / flag);
  flags count against the scheme.
- **Monitoring screen** (AI & Controls workbench): volumes and approve / decline / refer rates per scheme and period,
  override and appeal rates, QA flag rate, and early-delinquency of automated vs human approvals (DPD > 30 within 6
  months, from portfolio exposures), each stated with its basis; drift beyond `driftThresholds` raises an alert.
- **Kill switch:** `AUTO_DECISION_CONTROL` master — suspend all or one scheme; suspension is one person (CRO role) and
  takes effect at once; resuming is maker-checker. Suspended ⇒ everything REFERs.
- **e2e:** sampling counts, drift alert, suspend / resume, metrics reconcile with the rows.

### H.6 Impact preview before activation — S, Next

- `GET /decision/api/auto-decision/preview?packCode=&version=` runs the candidate pack over the decision memory's
  past cases (F2) and states what it would have decided vs what people decided (agreement matrix, the would-be
  approvals that later went delinquent). The model-risk signer acknowledges it before any mode above SHADOW
  activates (the RATING_PD_MAP preview-ack pattern).

### H.7 Instant decisions in the calculator and the channels — M, Next (needs Theme I)

- **Calculator** (§3.1.12): `POST /decision/api/auto-decision/quote` evaluates eligibility + policy on entered figures
  in quote mode — an indicative outcome, recorded as a quote, never a decision; printable.
- **Channel intake** (§3.1.13): an application arriving through Theme I's intake API gets a synchronous outcome
  (AUTO_APPROVE / AUTO_DECLINE / REFER with reasons) once the evidence it needs is present; otherwise REFER with what
  is missing. Latency budget stated and tested.

### H.8 Reporting — S, Next

- An `AUTO_DECISIONS` report-builder dataset (scheme, outcome, rule, reasons, pins, overrides, appeals); automated
  decisions in the decision memory with their reasons (§3.1.10-e, §3.4.7).

---

## Theme I — Channels and intake — M, Next

§3.1.8, §3.1.14, §3.3.3-a, §3.4.7, §4.1-g, §5 (3rd-party platforms).

- `source_channel` (CODE_VALUE `CHANNEL`: BRANCH, ONLINE, PARTNER, API …) and `external_ref` on applications and
  counterparties (migration pairs); a pipeline column and filter.
- **Intake API**: an `APPLICATION_INTAKE` connector on the canonical ingest contract (Envelope → Connector →
  IngestionGuard, idempotent on channel + external ref) creating prospect → obligor → application, with documents
  into the scanned DMS.
- **Cross-channel duplicate warning** on create (same customer, open application, other channel) to the user and the
  RM of record.
- **Status out**: the lifecycle outbox publishes to a per-channel webhook (signed, retried, egress-governed on a
  `CHANNEL` channel), replacing the uncalled CRM write-back for this purpose.
- e2e: `e2e_channel_intake`.

## Theme J — Notifications wired to the lifecycle and SLAs — S–M, Now

§3.1.9, §3.1.10-c, §3.1.14-c, §3.2.2-a/f, §3.3.3-c/e, §3.3.4-d.

- Lifecycle events (routed, returned, decided — approve / decline / conditional, withdrawn, disbursed, closed,
  written off, settled) enqueue `NotificationService` messages from the lifecycle outbox, routed by
  `NOTIFICATION_ROUTE`, worded by `EMAIL_TEMPLATE`.
- SLA: `slaSweepNow` notifies the assignee, the pool supervisors and the `USER_HIERARCHY` manager on breach; an
  **about-to-breach** state at a configurable share of `slaHours`; reminders escalate.
- The MER, rating-review and collateral sweeps run on a schedule (`ClusterLock.runIfFree`, as `NotificationSweeper`
  does); renewal items become WorkItems for their owner.
- Applicant channel preference (e-mail / SMS) per counterparty.
- e2e: `e2e_lifecycle_notifications`.

## Theme K — Configuration dimensions and reason codes — M, Now

§3.1.4-a/b/c, §3.1.10-b/c/d, §3.1.11-d, §3.2.1-e, §3.3.1-d.

- Optional `segment` / `facilityType` / `scheme` / amount-band keys on `DOA_MATRIX` levels (first match wins).
- A per-stage `when` predicate in `WORKFLOW_DEFINITION` (product, amount band, scheme) evaluated when the flow is
  created — this is also how a **site visit** stage is triggered by rule (entry hook creates the PLANT_VISIT artifact).
- A first-match selector on `DOC_TEMPLATE_MASTER` by segment / product / amount band.
- Numeric operators (GT / GTE / LT / LTE) and cross-form facts in `FIELD_POLICY` conditions.
- `DECLINE_REASON`, `RETURN_REASON`, `AMENDMENT_REASON` lists with a validated `reasonCode` on decide, send-back and
  amendments.
- e2e additions to `e2e_field_policy`, `e2e_workflow_engine`, `e2e_decisioning`, `e2e_docgen_versioning`.

## Theme L — API platform and observability — S–M, Now

§4.7-c/f/g, §7-f/h/s/t.

- springdoc OpenAPI in helix-common (`/v3/api-docs` per service, aggregated at the gateway).
- Gateway rate limiting (per principal and route, configurable) and request size limits; 429 with a reason.
- Micrometer + Prometheus registry; gateway `http.server.requests`; an API usage / error / latency view.
- Client-credentials (OAuth2) for third-party API clients, scoped to routes.

## Theme M — Reporting and exports — M, Next

§3.3.3-d, §3.4.4-a/e, §3.4.5, §3.4.6, §3.4.8, §4.5-g/k/q.

- Excel (SpreadsheetML / xlsx) and PDF / print on every DataTable and dashboard.
- Report-builder datasets: pipeline, tasks / SLA, collateral and insurance validity, MER, decisions, compliance-rule
  events, users vs SLA; scheduled report sends.
- Portfolio dashboard: DPD buckets, related-party exposure, average yield, top-N ECL, top defaulters.
- Power BI: a read-only service principal for the JSON datasets, or DirectQuery on the PostgreSQL replica (G1).

## Theme N — Branding — S, Now

§3.3.1-e, §4.5-c. A `BRANDING` master (product name, logo, palette tokens) applied to the Studio skin's `:root`
tokens at boot; maker-checker; nomenclature already renames terms.

## Theme O — Arabic and right-to-left — L, Later

§4.5-d/i/j. An i18n layer over the existing label points (`term()`), `dir="rtl"` and logical CSS properties in the
Studio skin, a bundled Arabic face (offline-safe), `dir="auto"` on inputs and cells, language preference per user and
per counterparty, Arabic templates for customer-facing documents and notices.

## Theme P — Individuals: business owners and guarantors — M–L, Later

§3.1.3, §3.1.5-a. Person records for UBOs / guarantors / key persons with national ID, nationality, date of birth and
ID expiry (encrypted, in the G3 catalogue); a per-person ID&V record (manual with document, or online through a
channel connector); per-person eligibility through H.1; an eKYC connector pattern on Theme U.

## Theme Q — Servicing and core-banking write-back — L, Later

§3.2.1, §3.1.12-c, §3.3.4-c, §5 CBS. Deferral / postponement / settlement as amendment types over a stored schedule
override; a settlement quote and facility closure; limit cancel; restructure linkage to the facilities it closes;
a stateless pre-sanction repayment simulator with print; delivery of export batches (limits, collateral, GL) to the
CBS through an outbound adapter; NPA staging cuts moved into a pack.

## Theme R — Security hardening — M, Next

§7. MFA / step-up through the identity provider for sensitive acts; login audit, lockout and a capped token
lifetime on the built-in login; SAST (CodeQL / Semgrep), dependency audit and a ZAP baseline in CI; password-protected
PDF export of sensitive documents; CAPTCHA on any external surface; tokenisation of identifiers for analytics / test
data; a user access and activity report.

## Theme S — AWS deployment and performance — M, Later

§4.2, §4.6. Helm / ECS and Terraform reference for AWS (RDS PostgreSQL Multi-AZ, S3 DMS, ALB, WAF); HA for the built-in
modules and caches; a k6 / Gatling suite on the PostgreSQL profile with p90 / p95 gates for the BRD's 2 s / 3 s / 5 s
targets and peak degradation.

## Theme T — Islamic finance — M, Later

§5 commodity booking. Murabaha / Ijara / Musharaka facility types in `FACILITY_MASTER` with profit-rate pricing in
the RAROC pack, Sharia-board approval as a configurable workflow stage, and a commodity-broker adapter.

## Theme U — Data sources as configuration, and jurisdiction packs — M, Next

§3.1.2-a, §3.1.3-a, §3.1.5-b, §3.1.7-c, §4.4-a, §5.

- The external-data hub's domain list becomes a governed master (`EXTERNAL_DATA_DOMAIN`: identifier types, landing
  connector, evidence rules) instead of a code enum, so a country's registry, eKYC, bureau or AML screening source
  is a provider record + mapping, not a release.
- A **BUREAU** source kind for scorecards (bureau facts of record as scorecard inputs) — also an H.2 input.
- An outbound **real-time screening request** adapter (answer lands through the existing screening connector).
- **Jurisdiction packs as product content**: a CBB / Bahrain pack (profile, BHD, rule packs, PDPL retention values,
  CPR identifiers) authored once, reused for every Bahrain bank.

---

## Sequencing

| Horizon | Items | Why first |
|---|---|---|
| **Now** | H.1 eligibility · H.2 policy pack · H.3 automated path (SHADOW and DECLINE_ONLY first) · J notifications · K configuration dimensions + reason codes · L API platform · N branding | The most-cited BRD gaps; H needs K's reason codes and J's notices; all build on existing engines |
| **Next** | H.4 override / appeal · H.5 monitoring + kill switch · H.6 impact preview · H.7 calculator + channel decisions · H.8 reporting · I channels + intake · M reporting · R security · U data sources + Bahrain pack | APPROVE_AND_DECLINE is switched on only once H.4–H.6 exist; H.7 needs I |
| **Later** | O Arabic / RTL · P individuals · Q servicing + CBS write-back · S AWS + performance · T Islamic finance | Larger builds that open new segments |

**Dependency spine:** K (reason codes) → H.1 → H.2 → H.3 (SHADOW / DECLINE_ONLY) → H.6 + H.4 + H.5 → H.3
APPROVE_AND_DECLINE → H.7 (with I).

## What changes in the repo's rules when Theme H lands

- `CLAUDE.md` thesis line and the "AI / advisory invariant" section gain the automated lane (H.0), and the
  person-only rule is restated: **credit authority is a person's or a signed policy's, never an AI's**.
- `e2e_smoke.py` gains the automated-lane section; the existing assertions (advisory overlays never move figures,
  human decide refuses a non-person) stay as they are.
- `docs/UI-CONTRACT.md` gains the provenance of an automated decision (`DETERMINISTIC · POLICY <code> v<n>` with its
  signers), never an AI badge.

## Owner decisions (2026-12-21): the five Theme H questions, recommended defaults taken

1. **Rollout per scheme:** SHADOW → DECLINE_ONLY → APPROVE_AND_DECLINE, each mode change a newly signed pack version.
   Week 1 ships SHADOW and DECLINE_ONLY; APPROVE_AND_DECLINE is refused by the validator until H.4–H.6 exist.
2. **Signers for activation:** the policy approver + the model-risk signer, neither the author, both persons (the
   RATING_PD_MAP pattern). No third (CRO) signature.
3. **Bureau-only approvals:** not allowed as shipped. `requires.spreadConfirmed` is mandatory; a bureau-only cap is
   a pack field whose seeded value is absent (= no bureau-only path). Revisit when a scheme needs it.
4. **QA sample rate and appeal window:** 10 % of automated approvals sampled; appeal window 15 days. Both pack
   fields; these are the seeded values.
5. **Kill switch:** a CRO or Head of Credit, one person, takes effect at once; resuming is maker-checker.

## Fast build (2026-12-21): parallel lanes, one branch each

Each lane is a separate cloud session on its own branch from `claude/amazing-mayer-kaCZy`, merged by the
integrating session at the end of the week after a full regression.

| Week | Lane | Scope | Branch |
|---|---|---|---|
| 1 | a | Theme K reason codes + config dimensions, H.1 eligibility, H.2 policy pack, H.3 automated path (SHADOW, DECLINE_ONLY) | `claude/bdb-w1-a-autodecision` |
| 1 | b | Theme J notifications wired to the lifecycle and SLAs | `claude/bdb-w1-b-notifications` |
| 1 | c | Theme L API platform + observability, Theme N branding | `claude/bdb-w1-c-api-branding` |
| 1 | d | Redo of the 2026-12-13 review items SEC-05/06/07, ENG-03..09 (work lost with a container) | `claude/bdb-w1-d-review-fixes` |
| 2 | a | H.4 override / appeal / customer reasons, H.6 impact preview before activation | `claude/bdb-w2-a-override-preview` |
| 2 | b | H.5 monitoring, QA sampling, kill switch (`AUTO_DECISION_CONTROL`) | `claude/bdb-w2-b-monitoring` |
| 2 | c | Theme M reporting and exports, H.8 `AUTO_DECISIONS` dataset (the report builder's datasets stay in one lane) | `claude/bdb-w2-c-reporting` |
| 2 | d | Theme U data sources as configuration, BUREAU source kind, real-time screening request, CBB / Bahrain pack | `claude/bdb-w2-d-data-sources` |
| 2 | e | Theme R security hardening, client-credentials for third-party API clients (moved from Theme L) | `claude/bdb-w2-e-security` |
| 3 | a | Theme I channels and intake, H.7 channel instant decisions | `claude/bdb-w3-a-channel-intake` (restarted as `claude/bdb-w3-a2-channel-intake`) |
| 3 | b | H.3 APPROVE_AND_DECLINE switched on, H.7 indicative quote | `claude/bdb-w3-b-auto-approve` |
| 3 | c | Theme O thin slice: Arabic and right-to-left | `claude/bdb-w3-c-arabic-rtl` |
| 3 | d | Theme P thin slice: individuals | `claude/bdb-w3-d-individuals` |
| 3 | e | Theme T thin slice (the Sharia gate, profit-rate pricing) and Theme S (HA notes, load suite) | `claude/bdb-w3-e-islamic-aws` |
| 4 | a | Theme Q servicing: deferral, postponement, settlement, closure, limit cancel, restructure linkage, repayment simulator | `claude/bdb-w4-a-servicing` |
| 4 | b | Theme Q core-banking write-back (export delivery to the CBS) and the NPA staging pack | `claude/bdb-w4-b-cbs-writeback` |
| 4 | c | Theme O full depth: customer-facing documents in Arabic, the default-language switch, the rest of the screens and styles | `claude/bdb-w4-c-arabic-docs` |
| 4 | d | Theme P full depth: people across the lifecycle | `claude/bdb-w4-d-individuals` |
| 4 | e | Theme T full depth: the commodity-broker adapter, Islamic types and aliases, re-review on amendment, Islamic capital | `claude/bdb-w4-e-islamic` |
| 4 | f | Theme S full depth: the AWS Terraform reference and its lint, HA of the modules and caches, the load suite's gates | `claude/bdb-w4-f-aws-perf` |

**Migration blocks per lane** (CLAUDE.md numbering rule, applied to both the SQLite line and its PostgreSQL twin):
take the service's current highest version and replace its LAST component with the lane's block — lane a
`110`–`119`, lane b `120`–`129`, lane c `130`–`139`, lane d `140`–`149` (e.g. decision-service `V99.8.101` →
lane a `V99.8.110`; config-service `V2.101` → lane b `V2.120`). Never below the floor, never outside the block.

**Week 2** (started 2026-12-22 from the week-1 integration head, PR #50): five lanes, blocks a `150`–`159`, b `160`–`169`,
c `170`–`179`, d `180`–`189`, e `190`–`199` (every service's highest is at most `…140` after week 1). APPROVE_AND_DECLINE
stays refused through week 2: it is switched on at the start of week 3, after H.4–H.6 are integrated and verified
together, with H.7.

**Week 3** (started 2026-12-22 from the week-2 integration head, PR #51): five lanes, blocks a `210`–`219` (its review
fix rounds `260`–`269`), b `220`–`229`, c `230`–`239`, d `240`–`249`, e `250`–`259`. Merged as PR #52.

**Week 4** (started 2026-12-23 from the week-3 integration head, PR #52): six lanes, because week 3's lane e had to cut
the AWS reference to fit Theme T. Blocks a `270`–`279`, b `280`–`289`, c `290`–`299`, d `300`–`309`, e `310`–`319`,
f `320`–`329` (every service's highest is at most `…260` after week 3). The rules for every lane are in
`docs/handoff/w4-brief-common.md`, and each lane's brief is `docs/handoff/w4-brief-<x>.md`.
