# CPS/Helix: what to take from the external functional review

Owner decision document. Every claim below was checked against the code and the live demo stack using read-only GETs. Nothing in the repo was edited. Migration floors were checked on disk: config V1.5, counterparty V108.5, decision V98.60, limit V2.5, origination V105.10, portfolio V1.5, risk V108.10, workflow V1.10. Every new migration named here sits above its service's floor.

> **Read section (i) with the rest.** After the plan was written, a completeness check found 22 gaps. Section (i) gives each one and its correction, and **where (i) conflicts with sections (c) to (h), (i) wins**. The corrections that change the plan most:
> - The DoA routing on the deal total, the CAD attestation fix, the covenant and MER date fixes and real task creation move into **0B**.
> - The fail-closed RBAC seed moves into **0A**, so a fresh re-seed does not come back fail-open.
> - The PD engine's scope includes model structure, weights and grade scale, as you already decided. Only the order is open.

## (a) Verdict

1. The review is accurate. We confirmed or partly confirmed every observation, and the three P0s are worse than the reviewer could see from a snapshot.
   - Across 94 deals the application status is only ever SPREADING or APPROVED.
   - Every workflow instance is stuck at INTAKE.
   - All 43 committee-tier decisions were signed by one person, 41 of them by `credit.officer.bot`, which is typed HUMAN.
2. Two of its fixes are governance defects, not cosmetics: making the case lifecycle canonical, and making committee authority need a real quorum.
3. Verification also found three figure-path defects the reviewer did not raise. Each is serious enough to block a demo to an Indian risk audience.
   - Property and receivables collateral gets 0% risk weight on the secured portion, which suppresses about ₹3,418 crore of RWA.
   - The DoA routes on the primary facility's amount, not on the deal total.
   - The built-in extractor and the seed data invent figures and provenance.
4. We adopt the review's operating model: three levels, a case workspace, a stage navigator, an action panel and the 7-part navigation. We change it wherever it would weaken the invariants:
   - status is derived from the domain acts that carry maker-checker, never typed in;
   - approval binds to a pinned snapshot, not a mutable record;
   - AI drafts sit inside sections only after a human confirms them;
   - no LLM chooses the next credit action.
5. Auto-scoring's configuration engine comes in for PD modelling, as you asked, with three roles kept apart:
   - Auto-scoring authors and measures a calibration;
   - config-service activates it, only through the existing dual sign-off;
   - risk-service alone computes grade and PD;
   - every rating pins the calibration it was rated under.

## (b) What to retain

| # | Reviewer's "retain" point | Evidence | Status |
|---|---|---|---|
| R-1 | Broad lifecycle coverage | Every module the reviewer names exists, with APIs and e2e coverage. | Retain. The modules exist, but the journey between them breaks: status, context and release are not joined up. |
| R-2 | Source traceability in spreading | `SpreadCell` keeps extractedValue, override and reason. | Qualified. Provenance is a filename string. The seed writes P12/tbl1/0.95, the sample loaders write 0.93/0.97, doc-intel stores a line number in `sourcePage`, and the template fallback invents pages. Retain the concept and make it truthful (5.3.2, 5.3.10). |
| R-3 | Advisory vs authoritative separation | The e2e asserts that grade and pricing are byte-identical after the overlays run. | Retain; this is the thesis. Two qualifications. The chrome over-claims AI on deterministic outputs (P1-LBL). Inline `advisoryNarrative` calls put model prose into persisted proposal versions with no confirm step (5.8-c). |
| R-4 | Multi-facility, sublimits, interchangeability, collateral | The entities exist. | Qualified. All 94 live deals are single-facility. The interchangeable-group cap is defined three different ways. The DoA ignores every facility except the primary (5.5-3). |
| R-5 | Maker-checker, routing, versioning, audit | Implemented across about 15 flows. | Qualified. Gaps: `CadService.updateItem` lets anyone waive; any two names can edit the RBAC masters; committee authority is satisfied by one signatory (P0-2e, P0-3a, 5.9-b). |

## (c) Demo blockers

The reviewer named the three P0s as blockers. We add the figure-path and data defects a banker or risk reviewer would see in the first ten minutes. Two tranches:

- **0A, hotfix (about 6-8 dev-days):** remove false claims.
- **0B, credibility (about 25-30 dev-days):** make the flagship deal tell a true story. The book is then re-seeded into a fresh `HELIX_DATA_DIR`. Decided rows and audit rows are append-only, so we never mutate them.

| Ref | Evidence | Root cause | Fix (demo slice) | Effort |
|---|---|---|---|---|
| P0-1 | HLX-2026-CSWVZR shows status APPROVED and workflow INTAKE/IN_PROGRESS (SLA breached), and every pill done. 44 of 94 statuses are wrong; 91 of 94 instances report an SLA breach. | Three status sources, none derived from the others. Only an unguarded PATCH (used by scripts) sets APPROVED. `WorkflowClient.record` has no production caller. The pills are computed client-side. | `POST /applications/{ref}/lifecycle`, called fail-loud by decision-service on route and decide, behind a guarded transition graph. Narrow the PATCH to WITHDRAWN. Header shows an Application chip plus a stage strip derived from domain evidence. Hide the raw tracker strip and SLA badge until P0-1b. Gate Book exposure on an approving outcome. Apply the freeze guard to addFacility/addSublimit. | M |
| P0-1d/e | CSWVZR drawdown RELEASED before its CAD case existed; CAD was never LIMIT_RELEASED; collateral unperfected. The other 32 booked deals have no limits and no CAD. | Release is a freeze side-effect, not a state. The seeder runs out of order and PATCHes statuses. | `buildFromDeal` requires an approving decision and creates SANCTIONED nodes; CAD release moves them to ACTIVE. Re-seed through the real order: decide → CAD → limits → release → CP → drawdown → book. Add a post-seed coherence check. | M |
| P0-1f | 44 instances, including the flagship, run `fallback_workflow` v0. | Workflow packs exist only for MID_CORPORATE and SME. | Seed packs for LARGE_CORPORATE, PF, TF and FI. Show a fallback chip. | S |
| P0-2a/b/g | The "RBAC FAIL-OPEN" chip sits in the governance triad. RoleDashboard copy claims "server enforces" FIELD_ACCESS, but no write path calls it. Demo users and hooks are seeded unconditionally. | The fail-open default was shipped as-is. The copy describes intent, not behaviour. There is no deployment-profile concept. | Remove the chip from the triad. Add a non-dismissable DEMO ENVIRONMENT banner. Delete the false copy. Flip `GOVERNANCE_POSTURE` to fail-closed on the demo stack by maker-checker. Reorder e2e_governance_posture. | S |
| P0-3a | CSWVZR: BOARD_COMMITTEE authority, committeeMode false, quorum 1, no votes. 0 of 116 decisions are in committee mode. | No DOA_MATRIX level declares a committee. `DoaRouter` defaults to a single approver, including in the fall-through and outage packs. | Code invariant: committee-class authority forces committee mode with quorum ≥ 2. Pack validation rejects anything weaker. Ship v2 RBI and CBUAE packs. Rewrite e2e_smoke §8 to test both directions. The MAJORS committee fixes are already merged (ba4cdd7, c526b64, e38f97f). Run the post-merge integration gate on them first (see (i) #8). | M |
| P0-3c | `credit.officer.bot` holds BOARD_COMMITTEE and is typed HUMAN. Precedent retrieval quotes "Seed decision: approve on grade A". | Stress-test identities were reused as deciders. ACTOR_ROLE has no principal kind. | Add `principalKind` (HUMAN/SERVICE/AI_AGENT). Refuse credit authority to non-HUMAN principals. Strip bot and demo.user committee roles. Record bulk loads as `system.seed`. Add named fictional committee rosters. | M |
| P0-3d | The Committee Room renders raw columns. The rule text prints a 309-digit `Double.MAX_VALUE`. The voter is a free-text field. On the committee path, `decidedBy='COMMITTEE'` is stamped HUMAN. | No sanction record exists; the routing basis is not persisted. | Decision V99.x adds nullable decisionMode, doaPack/version, ruleApplied and proposalVersion. A Sanction record card shows tier, rule, approver, roster, votes and rationale. The voter is `ctx.actor` only. LEGACY_SINGLE_SIGNATORY label for old rows. | M |
| P1-CTX-a/b | CAD opens on "Select a case". Disbursement re-asks for the deal and offers all 94 applications, then silently picks the first facility. | Pages ignore `ctx.ref`. | CAD filters by applicationRef. Disbursement lists sanctioned deals only and needs an explicit facility pick when there are several. | S |
| P1-CTX-c (slice) | The topbar chip names a different deal from the page; Dashboard writes `stage:STAGE_3` into the deal ref. | Context is one untyped string, copied once per page. | Write selection back to context. Move list filters to their own channel. | S |
| P1-WS-a/b | demo.user lands on admin links. "Awaiting my decision" filters on a status that never occurs. The noting query returns 400 and the error is swallowed. | See-all collapses to the ADMIN persona. Queues are inferred from proxies. | Compute lanes from held roles. Wire `decision.pending()` with the correct noting status. Route tasks by subjectType. Show load errors. | S+M |
| P1-WS-c | Seeded tasks point at DEMO-RR-* subjects that return 404. rm.user has STAGE_INTAKE tasks on approved deals. | Domain events do not create tasks; the seeder fakes them. | The re-seed drives real flows: pending decisions, open CAD cases, queries, one send-back, one PENDING_L1 concession. | M |
| P1-UNIT-a (slice) | The same screen shows '₹339.1 Cr' and '3.39 Bn'. | `fmt.money(v,"")` selects the international scale. | Pass the deal currency at the 24 DealWorkspace, Cockpit and Spreading call sites. | S |
| P1-LBL-a/b/c | A deterministic scorecard wears an "EXPLAINABLE AI" chip. The RAG band is engine-computed (SYSTEM audit) under an "AI · ADVISORY" head. The approver is not shown. | `ExplainCard` and `GovSplit` hard-code `AiBadge`. | Add `origin`/`modelDrafted` props driven by API flags. New banner copy. A "GRADE OF RECORD · APPROVED by X" chip, shipped together with the persona seed. | S |
| CAP-PROPERTY | Kestrel: PROPERTY collateral of 2.25bn gives RWA 75M (5% of exposure); without CRM it would be 750M. Price understated by about 81bps. Book-wide about ₹3,418 Cr RWA suppressed. | One haircut map treats every type as eligible financial collateral. An unmapped type is recognised at 0.5. | CAPITAL_SA v2 adds a `crm_eligible_collateral` list (CASH, GOVT_SECURITIES, main-index EQUITY). The single-facility path reads the collateral register (5.6-2). One governed dual-signed recalibration with a regression rebase. | M |
| 5.5-3(a) *(moved in by (i) #4)* · **DONE** (`da23b8a`, `10f1bdf`; see status below) | `DecisionService.initiate` routes on `inputs.requestedAmount()`, the primary facility only. A multi-facility deal can route below its tier. | The router is given one facility's amount. | Route on the sum of main-line facilities in base currency at cited FX. Sublimits and interchangeable groups count once, at their cap. e2e: primary under a threshold and total over it routes up; single-facility routing is byte-identical. | S |
| 5.9-b slice *(moved in by (i) #16)* | The CAD limit-release form posts every attestation as `true` with 'all set'; Comply writes docRef 'DMS-1'; `CadService.updateItem` accepts WAIVED from anyone. | Demo convenience left in the human gate. | Explicit per-attestation checkboxes and a comment, no defaults. Document ids are picked from the deal's stored documents. `updateItem` gets a ProtectedAction and refuses WAIVED (waivers go through the deviation flow). | S |
| Covenant / MER dates *(moved in by (i) #15)* | A missing ratio is tested as 0.0, so a `<=` covenant shows COMPLIANT. MER insurance due is now+1y, not the policy expiry. | Defaults stand in for missing data. | Missing ratio → NOT_TESTABLE. Test only schedules that are due. MER insurance due = `insuranceExpiry`. Audit covenant deactivation. | S |
| Real queue items *(moved in by (i) #17)* | credit.officer's inbox is empty despite 3 pending CREDIT_OFFICER decisions. | `DecisionService.initiate` creates no WorkItem. | `TaskClient.createTask` on route (approval queue by authority) and on CAD open; complete it on decide / CAD complete. | S |
| 5.3.8 | 'Auto-spread sample financials' shows on the approved flagship. One click wipes the confirmed spread and resets the deal to SPREADING. | `spread()` has no status guard and writes application status. | `assertFinancialsEditable` returns 409 past PRICING. Remove the status side-effect. Hide the sample buttons. | S |
| 5.3.10 / 5.3.2 | The template fallback invents revenue at 0.86-0.94 confidence; on the flagship it says 11.19bn against 23.41bn in the spread. The seed and sample loaders fabricate provenance. | A "never empty for demos" path is still live in the product. | Return NO_SOURCE_TEXT, or a synthetic flag that spreading refuses. Store sourceLine separately from sourcePage. Null provenance on sample and seed data. Use the real Kestrel PDFs for the provenance beat. | S |
| 5.3.4 (seed) | 72 of 75 confirmed spreads leave a material CF_UNEXPLAINED (flagship 4.77bn on 23.41bn revenue). periodEnd is null everywhere. | The seed generator does not tie its statements. | Seed balancing lines and periodEnd. The checks gate itself comes in Phase 3. | S |
| 5.1-G / 5.2-A | Three ACTIVE "Kestrel Auto Forgings" obligors; the README claims dedup catches them. The seeded group joins three unrelated companies. Group identification comes after extraction in the demo. | The UI and seed use the direct obligor path, which has no dedup. | Clean the stack. Make run_case idempotent. Correct the README. Reorder the demo docs (onboard → DD/group → application → extraction). Seed a credible group with evidence. | S |
| 3-AI (beat) | The DEMO-MANUAL closing beat ("switch a capability off") hides Risk Lab and Pricing Lab, which host the human override and the concession decision. | The AI off-switch hides whole screens. | Pull the beat from the script now. The proper fix (`isAiActionEnabled`) lands in Phase 1. | S |

The demo runs on named personas: rm.user, analyst.user, credit.officer, committee members, cro. If demo.user is kept at all, it is badged DEMO SUPER-USER.

### Status of the demo blockers at `4b66b6a`

This was added after the UI redesign, the demo-truth round (U1-U6) and the refute round. Gates:
`regression-reports/20261120T162544` (146 · 8730 · 0), `20261121T014120` (146 · 9261 · 0) and
`20261121T062618` (146 · 9525 · 0). The table above is kept as written.

| Ref | Status | Evidence |
|---|---|---|
| **5.5-3(a)** DoA on the deal total | **DONE** | U1 `da23b8a`: routing on the sum of main-line facilities; sublimits and interchangeable groups count once; FX from limit-service; decision `V99.1` records `routedExposure`, `routingBasis`, the DOA pack + version, `ruleApplied` and `decisionMode`. The refute round `10f1bdf` made it hold: conversion into the DOA_MATRIX currency (pack `currency`, else the jurisdiction default, else the FX base), not the deal's headline currency; every facility at its CURRENT amount, so a single facility no longer routes on the stale `requestedAmount`; plus the obligor's other live decisions; strict DOA read (409 `NO_GOVERNED_DOA` / 502). The structure lock `6308e4b` stops a facility being added or enlarged after routing. Pinned by `e2e_decisioning` §0, §0b, §0f-0i, `e2e_smoke` §8 and `e2e_deal_edit`. |
| P0-3a | **DONE (code invariant)**; v2 packs and pack validation remain | `da23b8a`: `DoaRouter` lifts committee-class authority to committee mode with quorum = max(2, declared, `committee_default_quorum`), router excluded. `10f1bdf`: `decide()` refuses a legacy committee-class single-signatory row (409); a committee-class amendment is 409 until P0-3b. `e2e_smoke` §8 tests both directions. **Open:** an individual tier declared `committee:true` can still resolve to quorum 1 (refute minor 2). |
| P0-3d | **DONE (slice)** | decision `V99.1` (nullable). Committee Room and Decision Cockpit show the routing record, with LEGACY_SINGLE_SIGNATORY for NULL rows (`845cc77`). The voter is `ctx.actor` (UI redesign). `proposalVersion` is not built ((i) #10). |
| P0-2a/b/g | **DONE** for the chip, banner and copy; the live-record flip is an operator act | Posture chip out of the triad (UI redesign). DEMO ENVIRONMENT banner and FIELD_ACCESS copy (`d7d0e52`). Fail-closed is the seeded and cold-start default (`dc8a14f`; CLAUDE.md "RBAC posture defaults to FAIL-CLOSED"). Governance-control masters need a named ACCESS_ADMIN maker and checker (`8b33aa9`). **Open:** the banner hides under a gateway-reported `oidc` / `ldap` (refute minor 12) and does not show on Login or the portal. |
| P1-CTX-a/b | **DONE** | CAD opens on the deal; Disbursement lists sanctioned deals (UI redesign); an explicit facility pick when there are several (`845cc77`). |
| P1-CTX-c (slice) | **DONE** | context write-back and a separate filter channel (UI redesign, `app-context.tsx`). |
| P1-WS-a/b | **DONE for a**; b open | lanes from held roles and the DEMO SUPER-USER badge (`d7d0e52`). **Open:** `ROLE_LANES` has no CREDIT_HEAD entry (refute minor 9). P1-WS-b queue wiring is not built. |
| P1-UNIT-a (slice) | **DONE** | currency passed at the DealWorkspace / Cockpit / Spreading call sites (UI redesign). |
| P1-LBL-a/b | **DONE**; P1-LBL-c open | ExplainCard / GovSplit take `modelDrafted`; the default is PROVENANCE NOT STATED (UI redesign). The "GRADE OF RECORD · APPROVED by X" chip is not built. |
| 5.3.8 | **DONE** | `0a5481b`: financials locked past PRICING or on a routed / decided decision. `6308e4b`: the lock reads the whole decision history. Sample buttons only in demo builds (UI redesign). |
| 5.3.10 / 5.3.2 | **DONE** | `9f28df2`: synthetic `NO_SOURCE_TEXT` extraction, no model call without text, `sourceLine` beside `sourcePage`. `3352114`: honest synthetic provenance in the seed and the 100-obligor book. **Open:** a legacy `doc-intel-v1` row's stored field confidences still render (refute minor 10). |
| 3-AI (beat) | **DONE** | `88ef20b`: the beat is pulled from DEMO-MANUAL. `isAiActionEnabled` (Phase 1) is not built. |
| 5.1-G / 5.2-A | **DONE in part** | `5083ecb`: run_case onboarding is idempotent on the kit's CIN; due-diligence step added; demo docs reordered (`88ef20b`). **Open:** the kit README's "Expected engine outputs" table was not re-measured after the routing change. Regenerate it with `docs/demo-case/run_case.py`. |
| 5.9-b slice | **UI half DONE**; backend half in part | Attestations carry no defaults (UI redesign). `611afed` added the CAD checker gate on complete and limit-release (a CAD role, maker ≠ checker, release only under an approving decision). **Open:** `CadService.updateItem` checks only for a named X-Actor. It has no role gate, and it accepts any status, WAIVED included, from anyone named (checked in the code at `4b66b6a`). |
| P0-1, P0-1d/e, P0-1f | **OPEN** | The tracker strip and SLA badge are hidden (`845cc77`). The lifecycle endpoint, the SANCTIONED nodes, the re-seed in real order and the workflow packs are not built. `PATCH /applications/{ref}/status` is still unguarded. |
| P0-3c | **OPEN** | No `principalKind`. `credit.officer.bot` still holds committee roles and fills suite quorums (refute minor 3). |
| CAP-PROPERTY | **OPEN** | owner decision (h) 2. |
| Covenant / MER dates, Real queue items, 5.3.4 seed | **OPEN** | not taken in these rounds. |

## (d) Every review point

Decision key: **Adopt** as recommended · **Adapt** = adopt with the modification shown · **Defer** · **Reject**. Phases are defined in (g). No review recommendation is rejected outright; the rejections are interpretations (section e).

### Section 2 · P0 #1: canonical case lifecycle
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| P0-1 | Confirmed | Adapt | One event spine feeding three records. (A) Application status: origination, guarded, mirrors the decision-service outcome. (B) Active task: workflow projection. (C) Facility status: level-1 LimitNode. Header has three chips. decision-service stays the outcome authority. | L | MAJORS gate auth; P0-3; 4A/4B/5.9 |
| P0-1a | Confirmed | Adopt | Lifecycle endpoint with events ROUTED / DECIDED / ROUTE_VOIDED / WITHDRAWN; illegal moves return 409. Map APPROVE / CONDITIONAL / DECLINE / REFER to APPROVED / CONDITIONALLY_APPROVED / DECLINED / RETURNED; REFER is split later in 5.8-e. Old RATING/CAPITAL/PRICING values display as "In appraisal". The freeze and segment-change block go live. | M | 5.8-e; UI-ALIGN status vocabulary |
| P0-1b | Confirmed | Adapt | `lifecycleRole` key on pack stages. `recordRole` wired from domain acts with the acting human. record() catch-up and an idempotent reconcile mark stages EVIDENCED, with separate `attributedTo` (the domain actor) and `recordedBy` (SYSTEM) fields, never a forged HUMAN completion. Advance allowed only where no evidence source exists. Prerequisite: MAJORS U1. | L | MAJORS U1, round pinning |
| P0-1c | Confirmed | Adapt | Case header with Application / Now / Facilities chips. Navigator built from instance stages. DECLINED shown in bad tone, not ✓. Next action keyed to the stage role. | M | UI-ALIGN PageHeader, statusTone |
| P0-1d | Design gap | Adapt | SANCTIONED → ACTIVE on CAD release. Build requires an approving decision. Portfolio register requires an approving outcome. `release-status` endpoint. Enforcement under the pack flag `release_required_for_utilisation`, after fixture migration. | M | 5.9-a; 5.6 perfection |
| P0-1e | Confirmed | Adopt | Delete the APPROVED PATCHes (11 scripts). Real BOOKED order for all 24 booked deals. Park 4 deals at CAD in progress. Terminal declines. Named humans. Coherence check. Fresh data dir; reconcile for existing installs. | M | P0-3c; P1-WS-c |
| P0-1f | Confirmed | Adopt | WORKFLOW_DEFINITION packs for LC, PF, TF and FI, with queues and lifecycleRole. Fallback chip in the header. | S | 5.1-H |

### Section 2 · P0 #2: RBAC fail-open and default-permissive access
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| P0-2a | Confirmed | Adapt | Fail-closed default for the property and the seed. Fail-open only as an expiring break-glass record, and every ALLOW it grants is audited `RBAC_POSTURE_ALLOW`. All AI capabilities fail-closed in production. Posture moves to the Governance page and is aggregated across services. | M (demo slice S) | UI-ALIGN badges; P0-2g |
| P0-2b | Confirmed | Adapt | Delete the false copy now. Field access becomes closed-world per authored form. Wire `enforce` into origination writes, with the role resolved server-side. Add FIELD_ACCESS and USER_HIERARCHY to the Masters picker. | M | P0-2d |
| P0-2c | Design gap | Adapt | `helix.deployment.profile`, default production. A production boot refuses to start unless: security mode is oidc or ldap; the secret is not the default; the test hooks are off; an ActorDirectory exists; the gateway enforces all methods. Launchers export `demo`. Add e2e_deployment_profile. | L | MODULES gateway routes; FinExtract demo_mode |
| P0-2d | Confirmed | Adapt | Phase 1: production-only hard `requireRecognised` / `requireApproverRole`. Phase 2: `@Protected` interceptor plus a startup inventory. Phase 3: bind all 440 handlers and roster the 105 test identities. New module acts bound from day one. | XL | MODULES adoption acts; MAJORS |
| P0-2e | Design gap | Adopt | MASTER_SUBMIT / MASTER_APPROVE actions. A SECURITY master class with security-admin and security-approver roles. Grantee ≠ checker. A MODEL_RISK approver for model masters and the PD engine. Roster the demo master actors. | M | PD track; UI-ALIGN Masters |
| P0-2f | Confirmed | Adapt | Production: an unroled user sees Overview only; `canRole(empty)` is false; an AI fetch failure hides AI. Demo behaviour unchanged, under the banner. | S | UI-ALIGN nav |
| P0-2g | Design gap | Adopt | DEMO-only seeds and hooks. Marker-file guards in both directions. Banner, response header and an audit `deploymentProfile` stamp in the JSON detail. Named personas in the script. | M (banner S) | P0-3c |

### Section 2 · P0 #3: committee evidence
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| P0-3a | Confirmed | Adapt | COMMITTEE_CLASS forces committee mode with quorum ≥ 2 in code, covering the fall-through and the outage pack. Pack validation. v2 packs as unsigned drafts on live installs. Relabel individual tiers. Implement `hurdle_grade` or drop the claim. Two-direction e2e. | M | MAJORS round pinning; P0-1 |
| P0-3b | Design gap | Defer | Move amendment, noting, collections and ICR to the engine gate at committee class, before any pilot. Meanwhile label single-signatory honestly and refuse in production. | L | MAJORS gate auth |
| P0-3c | Confirmed | Adapt | principalKind on ACTOR_ROLE. Non-human principals refused authority. `system.seed`. Fictional committee rosters. Rename the `credit.committee` login. Re-seed into a fresh data dir. | M | P0-2; precedent citations |
| P0-3d | Confirmed | Adapt | Evidence columns (V99.x). Sanction record card. Vote as `ctx.actor` only. Cockpit verbs. Committee finalisation stamped `audit.engine` with members named. | M | UI-ALIGN; 5.8-d |
| P0-3e | Design gap | Adapt | `CommitteeMinutes` entity (DRAFT → CONFIRMED by the chair, secretary ≠ chair). Gates sanction issue and release. Deterministic draft. | M | 5.9 |
| P0-3f | Confirmed | Adapt | Every decision goes through the engine gate; individual tiers at quorum 1 with the router excluded. Owned by P0-1b. | M | P0-1b; MAJORS |
| P0-3g | Confirmed | Adopt | `requireAuthorityRank` fails closed on a directory outage for decide, votes and the equivalent flows. Refusals audited. | S | P0-2 |

### Section 2 · P1 rows
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| P1-CTX-a (CAD) | Confirmed | Adopt | Filter by ref. Auto-select a single case. Restricted picker with an explanation when there are several. Pre-filled Open-case only for approving outcomes. | S | UI-ALIGN context |
| P1-CTX-b (Disbursement) | Confirmed | Adapt | Seed from context. Sanctioned deals only. Explicit pick when there are several facilities; drop the first-facility auto-select. Banker labels. | S | 5.5 |
| P1-CTX-c (typed context) | Confirmed | Adapt | `useCaseContext` {applicationRef, counterpartyRef, facilityRef, cadCaseId, proposalVersion}, mirrored to the URL hash, two-way. Separate navFilter. A `<DealSelector>` replaces the 24 seed-once selects; add it to the 15 pages that ignore context. | M (slice S) | = UI-ALIGN deal-context |
| P1-CTX-d (proposal version) | Design gap | Defer | Arrives with the sanction snapshot (5.8-d) after round pinning. Nullable `decision_id` / `proposal_version` on cad_cases (decision V99.x), derived backfill. | M | MAJORS round pinning |
| P1-WS-a (empty workspace) | Confirmed | Adapt | Separate nav scope from persona. Union of lanes for held roles. Work entry points. Every persona lands on My Work. A lane chip never impersonates. | S | 3-NAV-1 |
| P1-WS-b (empty queues) | Exists but hidden | Adopt | `decision.pending()`, correct noting status, KPI counts its own card, route by subjectType, fan out queries across services, show errors. | M | P0-1 |
| P1-WS-c (seed queues) | Partly confirmed | Adapt | No direct WorkItem inserts. `TaskClient` called on route and on CAD open. The seeder drives real flows with distinct actors. Remove fake subjects. | M | P0-1b; P0-3 |
| P1-PATHS (triple paths) | Confirmed | Adapt | The case workspace becomes the shell. Stage tabs mount existing pages in embedded mode. OPEN_IN retired. Specialist screens stay standalone and in ⌘K for cross-deal work. | L | S3; UI-ALIGN nav |
| P1-UNIT-a (screen units) | Confirmed | Adapt | `fmt.amount(v, ccy)` with a required currency. ₹ crore at 2 dp for INR, million otherwise. One unit per table; full figure on hover. `<Money>` / `<AmountTh>`. Grep guard. Spread inputs entered as printed. | M | UI-ALIGN DataTable; FinExtract units |
| P1-UNIT-b (document units) | Confirmed | Adapt | helix-common `MoneyFormat` used in the proposal, explanations and drafters, applied to new versions only (locked versions never re-rendered). AI CAM input carries {currency, unit}. Clean build. | M | AI CAM |
| P1-UNIT-c (facility ids) | Confirmed | Adapt | `facilityLabel()` gives "Facility 1 — Term loan (primary)"; the FAC ref becomes secondary. Limit view gains facilityRef. `max(ordinal)+1` stops duplicate ordinals. Stored ordinals unchanged; numbering frozen at sanction. | M | 5.5 |
| P1-UNIT-d (raw enums) | Exists but hidden | Adopt | `<CodeLabel>` / `useLabel` for display and in the proposal generator. Factor display names authored in the model payload. | M | UI-ALIGN status vocabulary |
| P1-LBL-a (EXPLAINABLE AI) | Confirmed | Adopt | ExplainCard gets `origin` / `modelDrafted` / `standing`. "Why this grade". Reconciles Δ 0.00. Fix the "AI [D]" javadoc. | S | UI-ALIGN badges |
| P1-LBL-b (AI claims) | Confirmed | Adapt | GovSplit takes `origin`. Frame becomes "ADVISORY OVERLAY ↔ OF RECORD" with a producer chip. Truthful banner. Keep the pitch visual; re-shoot the assets. | S | pitch assets |
| P1-LBL-c (approval status) | Confirmed | Adopt | Standing chip from the rating row (approved by / proposed / override), shipped with the persona seed. | S | P0-3c; 4A.7 |
| P1-LBL-d ("advisory" wording) | Confirmed | Adapt | Two-axis vocabulary. Standing: ADVISORY / PROPOSED / OF_RECORD / APPROVED / SUPERSEDED. Producer: ENGINE / AI / HUMAN / SOURCE / FALLBACK. Fix the RAROC and composite labels. Update the two proposal heading e2e asserts. | M | 5.7-2 |
| P1-LBL-e (badges) | Design gap | Adapt | Typed `<OriginChip>` generated from API fields, UNKNOWN by default. Badges become wrappers. Covers batch adoption ("1 of N") and FALLBACK. Delivered as UI-ALIGN's badge spec. | L | UI-ALIGN; D-A1 |
| P1-LBL-f (model version) | Exists but hidden | Adopt | The OF RECORD chip names the scorecard and PD map pinned on the rating, plus a stale marker. Once the PD track lands it shows the calibration ref. | S | PD track |

### Section 3: the proposal as the organising unit, and navigation
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| S3 (core) | Confirmed | Adapt | Route `case/<ref>[/<stage>]` renders CaseShell (header, navigator, action panel, stage body). Pages run in caseMode. Fix the Dashboard ref pollution first. | L | P1-PATHS; UI-ALIGN |
| S3-L1 (borrower record) | Exists but hidden | Adopt | Borrower record tabs, including Credit applications (`by-counterparty`) and Sanctioned facilities. Customer-360 re-keyed by counterparty. Dedup in the demo kit. | M | D-A4; 3-NAV-2 |
| S3-L2 (proposal version) | Design gap | Adapt | No new aggregate: `LoanApplication.reference` is the proposal number. Origination ProposalVersion snapshot (V106.x), cut at submit and at route. The decision pins `proposal_version_no`; 5.8-d builds the snapshot design on this. | L | MAJORS round pinning; 5.8-d |
| S3-L3 (facility record) | Exists but hidden | Adopt | Limits view exposes applicationRef / facilityRef. Read-only facility record join. Facility grid in the post-sanction stages. | M | MAJORS U6/U7; 5.5 |
| S3-FDD (older Indian CPS FDD) | Depends on unavailable docs | Adapt | Adopt the principle only: ProposalVersion pins the spread version or FinExtract batch, and a newer source flags the stage stale. FDD specifics parked until the document is supplied. | S | FinExtract |
| S3-NAV | Confirmed | Adapt | Seven groups on stable nav keys. Keyed registration replaces the title-based `push`. Title alias map in `resolveWorkspace`. Remap role-scope. Playwright per-role sidebar smoke. The sidebar drops from 71 to about 48 entries. | M | = UI-ALIGN nav IA |
| S3-NAV-1 (My Work) | Exists but hidden | Adapt | Tabs: Assigned · Team · Awaiting my approval · Queries · Returned · Overdue. Built on DataTable. No in-list approve. Stage SLA hidden until P0-1b. | M | P1-WS |
| S3-NAV-2 (Customers & Groups) | Exists but hidden | Adopt | Borrower record (S3-L1) plus the initiation lifecycle UI. | M | 5.2 |
| S3-NAV-3 (Credit Applications) | Design gap | Adapt | Nullable `request_type` / `parent_application_ref`. Pipeline columns with saved views. Flow selection stays with WORKFLOW_DEFINITION selectors until the BRD arrives. | L | 5.1-B; 4A.3 |
| S3-NAV-4 (Sanction & CA) | Exists but hidden | Adopt | Regroup as queues opening the case at its stage. Fix the hard-coded release attestations before giving them prominence. | S | 5.9 |
| S3-NAV-5 (Monitoring & Reviews) | Exists but hidden | Adopt | Regroup. "Initiate renewal" creates a linked application. Review calendar. | M | 5.10 |
| S3-NAV-6 (Reports) | Partly confirmed | Adapt | Regroup now. PIPELINE and APPROVALS datasets only after P0-1, otherwise they report everything at INTAKE. | M | P0-1 |
| S3-NAV-7 (Administration) | Confirmed | Adopt | Sub-sections, including Models (Model Builder, Formula Builder, PD calibration import / diff / preview / sign-off) and Users & roles. | S | PD track; P0-2e |
| S3-AI | Confirmed | Adapt | Business-activity names. `isAiActionEnabled` hides only the AI action, never human or authoritative surfaces. Copilot dock only. AI configuration in Administration. GovSplit `lane` prop first. | M | MODULES; 5.7-1 |

### Section 4: the case workspace
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| 4A (header) | Partly confirmed | Adapt | Read-only CaseView in workflow-service (`GET /api/workflow/cases/{ref}`), best-effort fan-out with as-of stamps, no audit writes. `<CaseHeader>`. Interim header composed client-side for the demo. | L | UI-ALIGN PageHeader |
| 4A.1 (borrower and group) | Exists but hidden | Adopt | Borrower block. An unconfirmed AI group link shows as "suggested". | S | 5.2-D |
| 4A.2 (proposal and version) | Partly confirmed | Adapt | Shows proposal vN plus the sanctioned version and a "working copy differs" link. Interim: relabel the badge "Memo v1". | S | S3-L2 |
| 4A.3 (request type) | Design gap | Adapt | Nullable `request_type`, `parent_application_ref`, `customer_relationship`. REQUEST_TYPE code values. Parent validated server-side. Locked at route. Master-driven mapping to AI CAM `case_type`. | M | AI CAM; 5.1 |
| 4A.4 (segment and unit) | Partly confirmed | Adapt | Nullable `originating_unit`, defaulted from USER_HIERARCHY. ORG_UNIT master. Frozen at route if the DoA uses it. | S | Reports |
| 4A.5 (exposure) | Partly confirmed | Adapt | Existing (excluding this case's own nodes), proposed (main lines only), incremental against the parent. Group line. "How derived" popover. Never feeds DoA. | M | 5.5-3 |
| 4A.6 (stage, owner, due) | Confirmed | Adapt | Same root cause as P0-1. We keep LoanApplication.status as a guarded mirror (P0-1a) instead of retiring it. Stage comes from domain evidence, with the engine as a second opinion. Domain services close their own WorkItems. | L | P0-1; MAJORS U1 |
| 4A.7 (rating and validity) | Exists but hidden | Adopt | Chip: grade · PD · approved by · valid to (from rating-review) · pinned model and PD map. | S | PD track |
| 4A.8 (blockers) | Partly confirmed | Adapt | Exception rollup merged with a pre-sanction collector. BLOCKING mirrors a real server refusal; MATERIAL marks a disclosure. Each item links to where it is resolved. | M | 5.8; 5.9-b |
| 4B (stage navigator) | Design gap | Adapt | `phase` key on pack stages plus a default map. Status from domain evidence. Clicking navigates and never calls `advance()`. Re-order sections so Proposal comes before Sanction. Workflow V1.20. | L | P0-1; MODULES |
| 4C (action panel) | Partly confirmed | Adapt | Deterministic `CaseActionPlanner`, never an LLM. Each action has why, consequence, authority and SoD, and calls the existing governed endpoint. Refusals shown inline. | M | P1-WS; MAJORS U1 |
| 4C-labels | Confirmed | Adapt | Consequence verbs. DecideForm split into one button per outcome, with no prefilled rationale. Modal confirm on material acts. New outcomes deferred to 5.8-e. | S | 5.8-e |

### 5.1 Initiation and 5.2 Due diligence
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| 5.1-A (NTB/ETB) | Partly confirmed | Adapt | Derived from the book, not typed: application_type plus its basis (V106.x). Override needs a reason. Remove DUAL_OBLIGOR from the borrower type. | S | 4A |
| 5.1-B (request type, prior sanction) | Confirmed | Adapt | REQUEST_TYPE code values. `requestType` / `priorApplicationRef`. Reuse copyFrom, SRM and FacilityAmendment. INITIATION_POLICY master. No backfill from purpose text. | M | 5.10-g |
| 5.1-C (parties) | Exists but hidden | Adapt | Parties step. Guarantors and co-obligors resolve to counterparties so DD applies. Group members derived from approved links. | M | 5.2-D |
| 5.1-D (incremental exposure) | Confirmed | Adapt | existingLimitRef and existingSanctioned copied deterministically. Incremental derived. DoA `exposureBasis` pack switch, default PROPOSED. Net CPT rollups. | L | 5.5 |
| 5.1-E (repayment source) | Confirmed | Adopt | REPAYMENT_SOURCE code values plus narrative, passed to AI CAM. | S | 5.4 |
| 5.1-F (eligibility) | Design gap | Adapt | PRODUCT_POLICY master evaluated into EligibilityFinding rows. DEVIATION findings feed routing only when a policy exists. Illustrative seed. | L | 5.8 |
| 5.1-G (dedup, open application) | Confirmed | Adapt | UI moves to the prospect path. The raw API runs dedup and the negative check (a negative hit returns 409). DedupDisposition gate (counterparty V109). 409 on a duplicate open application. Kestrel cleanup now. | M | D-A4 |
| 5.1-H (workflow selection) | Confirmed | Adapt | Seed the 4 packs now. WORKFLOW_SELECTION_POLICY rule master; the matched rule is pinned on the instance (workflow V2). Explicit labelled fallback. Selected once at materialise. | L | P0-1; MAJORS |
| 5.1-I (guided initiation) | Confirmed | Adopt | Four-step wizard: borrower, request, facilities and parties, checks. Opens the workspace. | L | UI-ALIGN |
| 5.1-J (KYC preliminary checks) | Confirmed | Adapt | Create refuses DROPPED/DISCARDED counterparties. Route refuses unverified or expired KYC, per pack. Gate at route, not create; 95 scripts create, 17 verify. | M | P0-1 |
| 5.2-A (group early) | Confirmed | Adopt | Reorder the demo. Suggest runs in the DD view and writes nothing. Credible seeded group. | S | 5.2-D |
| 5.2-B (DD sections) | Exists but hidden | Adapt | Consolidated DD view with computed statuses. Mandatory fields raised as policy data. One accept queue. Seeded profiles. | M | UI-ALIGN |
| 5.2-C (verification, expiry, discrepancy) | Partly confirmed | Adopt | CHECK_VALIDITY master. Deterministic discrepancy detector. Gates the DD stage only. | M | 5.10 |
| 5.2-D (governed group link) | Confirmed | Adopt | CounterpartyRelationship (type, basis, evidence, origin, PROPOSED → APPROVED with SoD, effective dates). groupId becomes a cache. LEGACY_TAG backfill tested over populated rows. | L | AS `has_parent`; AI CAM |
| 5.2-E (connected-group limit) | Confirmed | Adapt | connected_group check over APPROVED links only. Reported first, binding behind a pack flag. | M | limits |

### 5.3 Documents and spreading
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| 5.3.1 (side by side) | Partly confirmed | Adapt | SourcePane fed by FinExtract page image and bbox, with the DMS PDF or "no source file" as fallback. Cells gain source document id, run, page and bbox. Fix FEATURE-COVERAGE row 61. | L | FinExtract |
| 5.3.2 (click to source) | Confirmed | Adapt | Truthful locators first (`locator_kind`). Then controlled cells: click selects, an explicit edit action edits. | M | 5.3.10 |
| 5.3.3 (basis, period, status, units) | Confirmed | Adapt | Nullable entity, basis, audit status, printed scale and auditor on periods. Stored values stay absolute. PROJECTED refused at spread. Period header band. | M | FinExtract units |
| 5.3.4 (reconciliation) | Confirmed | Adopt | Template mandatoryLines and tieChecks. Checks endpoint. Reasoned acceptance by a non-maker. Confirm refuses an unaccepted ERROR. FinExtract results imported. Seed fixed now. | M | FinExtract |
| 5.3.5 (separate the three steps) | Partly confirmed | Adapt | Adopt (FinExtract `adopt-run`) → Adjust (append-only SpreadAdjustment) → Verify & release. Non-destructive re-spread. Adopter barred from checking. | L | D-A1 |
| 5.3.6 (reasons, originals) | Partly confirmed | Adopt | Reason code and note on every adjustment. Threshold moved to a pack. Confirm re-snapshots the version. Provenance chain drawer. | M | FinExtract |
| 5.3.7 (which version feeds) | Exists but hidden | Adapt | Pins on Rating, Pricing, Projection, Proposal and Decision; the read path is unchanged. Version drawer. Shares the risk V109 pin migration with the PD track. | M | PD track; MAJORS |
| 5.3.8 (stale, not overwrite) | Confirmed | Adapt | Lock now. Computed staleness pre-decision; DoA refuses stale inputs. A FINANCIALS_UPDATED flag after decision. Borrower-level repository deferred. | L | P0-1 |
| 5.3.9 (purposeful gates) | Confirmed | Adopt | Three acts only. SPREAD_CONFIRM becomes a projection of confirmSpread. Document verify, projection confirm and ASR confirm are retired or repurposed. | M | MAJORS |
| 5.3.10 (honest fallback) | Confirmed | Adapt | NO_SOURCE_TEXT, or a synthetic flag spreading refuses. Labelled SYSTEM fallback. e2e moved to the Kestrel PDFs. | S | Built-ins decision |

### 5.4 Appraisal beyond rating
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| 5.4 (overall) | Confirmed | Adapt | Appraisal stage composes facts (CPS), narrative (AI CAM, CPS fallback), assessment (adopted answers) and review status. Appraisal / AppraisalSection (decision V99.x). Qualitative factors enter the grade of record only through a governed model-of-record path (owner decision). | XL | AS; AI CAM |
| 5.4.1 (business and industry) | Partly confirmed | Adapt | Section built from SECTOR_OUTLOOK facts plus p2_business_assessment and BUSINESS answers. | M | AS; AI CAM |
| 5.4.2 (management and governance) | Partly confirmed | Adapt | Section with counterparty facts plus auditor and opinion as captured facts, and MGMT answers. | M | FinExtract |
| 5.4.3 (financial performance) | Exists but hidden | Adapt | Figure-only CPS section: multi-period table, cash conversion, FCF, CF tie. Add the keys to the format master. | M | AI CAM |
| 5.4.4 (banking conduct) | Exists but hidden | Adopt | Decision reads the confirmed ASR and Customer-360 conduct. Lock the ASR after confirm. | M | 5.3.9 |
| 5.4.5 (repayment capacity) | Partly confirmed | Adapt | Method per facility type: pinned projection DSCR for term facilities, MPBF or turnover for working capital. Indian norms deferred pending FDD/BRD. | L | MAJORS projection |
| 5.4.6 (group and contingent) | Partly confirmed | Adapt | Contingent lines added as FINANCIAL_TEMPLATE inputs from FinExtract notes. Group section composes existing views. | M | D-A3 |
| 5.4.7 (risks and mitigants) | Partly confirmed | Adapt | RiskItem register linked to covenants and CPs. Thresholds moved to a pack. AI suggestions advisory until accepted. Fix the RiskNotes mislabel. | L | 5.10 |
| 5.4.8 (sensitivities) | Exists but hidden | Adopt | Surface the scenarios, Monte Carlo (advisory), TTM and consolidated views. Deterministic breakeven. Proposal section. | M | MAJORS projection |
| 5.4.9 (recommendation) | Design gap | Adapt | Recommendation record captured by "Submit with recommendation". Decider ≠ recommender (403). AI drafts the text only. | M | 5.8-e |

### 5.5 Facilities, 5.6 Security, 5.7 Pricing
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| 5.5-1 (facility grid) | Design gap | Adapt | changeType, existingLimitRef, facilityStatus (V106.x). Read model `facility-grid` that quotes each owning service. DataTable. Seed a multi-facility deal. | L | UI-ALIGN; AI CAM |
| 5.5-2 (expandable detail) | Design gap | Adapt | Repayment profile, moratorium, availability, margins and DP basis stored once on the facility. Fund/non-fund from the master. DP inherits margins. | M | 5.10 |
| 5.5-3 (derivation, no double count) | Confirmed | Adopt | (a) DoA routes on the deal total, Σ main lines in base currency: S and first. (b) Explicit group cap, also enforced in limit-service (limit V3). (c) Exposure-derivation read. (d) Facility-level interchangeability deferred. | L | MAJORS |
| 5.6-1 (security lifecycle) | Partly confirmed | Adapt | Derived `securityStage`. PERFECTED only from a completed PerfectionCase. Retire one-click `/perfect`. DMS evidence ids. Security tab. | L | MAJORS U6 |
| 5.6-2 (not a capital input) | Confirmed | Adapt | Capital treatment shown as its own sub-panel. Single-facility path reads the register. "Internal margin" rename. Ships in the CAP-PROPERTY event. | M | CAP-PROPERTY |
| 5.6-3 (allocation, shortfall) | Partly confirmed | Adapt | Allocation register generalised to deal-scoped collateral. Required cover ratio. Shortfall and unallocated values. Fix the 360. Capital keeps pro-rata pooling. | L | MAJORS U6 |
| 5.6-4 (prior charges) | Exists but hidden | Adopt | Registry UI. Available value nets only human-CONFIRMED prior charges. | M | MAJORS U6 |
| 5.6-5 (valuation, legal) | Partly confirmed | Adapt | ASSESSED requires valuation details. Structured legal opinion (CLEAR / QUALIFIED / ADVERSE). Optional advisory extraction. | M | 5.6-1 |
| 5.6-6 (ROC/CERSAI) | Exists but hidden | Adapt | Per-collateral registration record. ROC_FILING step in the master. CPs satisfied by reference to it. | M | MAJORS U7 |
| CAP-PROPERTY (found in verification) | Confirmed | Adapt | `crm_eligible_collateral` in CAPITAL_SA v2, dual-signed. Eligibility caveat on the legacy path. Rebase e2e §6 and capital_facilities. The bank's capital-policy owner confirms the list. | M | 5.6-2 |
| 5.7-1 (rename) | Confirmed | Adopt | "Pricing & Profitability". Keep the route key. Optimiser badges become Deterministic. | S | 3-AI |
| 5.7-2 (price states) | Design gap | Adapt | Append-only FacilityPrice: MODEL → RM_PROPOSED → APPROVED → CUSTOMER_ACCEPTED → BOOKED (risk V109.x, decision V99.x). PricingResult stays byte-identical. Consumers quote APPROVED with a citation. First increment: an approved concession reaches the letter and the schedule. | L | MAJORS; AI CAM |
| 5.7-3 (build-up) | Partly confirmed | Adapt | Additive breakdown keys: target capital, min spread, PD source. Waterfall. Fees go on the proposed price, not the model price. | M | PD track |
| 5.7-4 (explicit adoption) | Confirmed | Adopt | "Propose this scenario" creates RM_PROPOSED with a run citation; the exception gains feeBps. The collateral scenario opens a task instead of a price. | M | 5.7-2 |
| 5.7-5 (price amendment) | Confirmed | Adapt | RATE_CHANGE / FEE_CHANGE amendments. Impact checks. Letter supersede. Stale flags; no silent recompute. | L | 5.7-2 |

### 5.8 Proposal and approval, 5.9 Sanction to release, 5.10 Monitoring
| Ref | Verdict | Decision | Concrete change | Effort | Overlaps |
|---|---|---|---|---|---|
| 5.8-a (progressive) | Confirmed | Adapt | Section status READY / MISSING / STALE. "Freeze version for review" records an inputs hash. Route requires a frozen, fresh version (pack key). Seed freezes before routing. | M | S3-L2 |
| 5.8-b (12-part structure) | Exists but hidden | Adapt | New CREDIT_PROPOSAL format as the corporate default; STANDARD left byte-identical. Builders for decision requested, existing vs proposed, group, recommendation and approval record. | M | AI CAM |
| 5.8-c (AI in section) | Confirmed | Adapt | Narrative slots filled only from ProposalCommentary, with provenance and citations. Frozen versions embed only CONFIRMED narrative. Remove inline model calls. AI CAM drafts arrive as DRAFT rows. | M | AI CAM; MAJORS U5 |
| 5.8-d (approval binds version) | Confirmed | Adopt | Sanction snapshot on CreditDecision: proposal id, version, sha, approved_terms (V99.x, shared with round pinning). Votes on a stale version refused. Rationale mandatory. Structured conditions. Downstream reads the snapshot. | L | MAJORS round pinning |
| 5.8-e (distinct actions) | Partly confirmed | Adapt | Terminal outcomes {APPROVE, CONDITIONAL, DECLINE}. REFER = re-route upward. RETURN = send-back (application RETURNED). DEFER = block that preserves votes. RECOMMEND = non-quorum record with SoD. helix-common clean build. | L | MAJORS |
| 5.9-a (separate statuses) | Confirmed | Adapt | Derived per-facility milestone read model with evidence. Gates enforced behind pack keys. Tracker replaces "Book exposure". Demo slice covered by P0-1d/e. | L | P0-1 |
| 5.9-b (condition attributes) | Partly confirmed | Adopt | Timing, owner, due date, submit/verify SoD, DoA-ranked waiver authority, waiver expiry, DMS evidence. Close the `updateItem` waiver bypass. Overdue sweep. | L | MAJORS U7 |
| 5.9-c (product branches) | Confirmed | Adapt | FACILITY_OPERATION master: TL disbursement, CC/OD activation at min(sanction, DP), LC/BG issuance with RESERVE. CAD checklist chosen by product × security (S fix early). | XL | 5.5 |
| 5.10-a (inherit obligations) | Partly confirmed | Adopt | Materialise CPs, CS and covenant schedules from the snapshot. Lock sanctioned covenants; amendment path for changes. Audit `deactivate`. | L | 5.8-d |
| 5.10-b (covenant definition) | Partly confirmed | Adopt | Definition ref, basis, measurement, source, first test date. `runDue` tests due schedules only. A missing ratio becomes NOT_TESTABLE, never 0.0. Advance once per period. | M | FinExtract basis |
| 5.10-c (CS and deferred documents) | Exists but hidden | Adapt | Feed MER from the snapshot, from deviations with deferred_to, and from notings. Auto-build at CAD completion. Real owner. | M | 5.9-b |
| 5.10-d (insurance and valuation expiry) | Confirmed | Adopt | Real expiry dates in the DTO. One register. Audit fetch failures. | M | 5.6 |
| 5.10-e (review and sanction expiry) | Design gap | Adopt | Snapshot carries valid_until, review_due and facility expiry from packs. Limit expiry set. Lapse and review sweep. | M | 5.8-d |
| 5.10-f (breach lifecycle) | Partly confirmed | Adapt | Breach opens a CAP item. CURED_PENDING_CLOSURE until a human closes it (closer ≠ owner). DoA-ranked waiver. Checker UI. | M | portfolio CAP |
| 5.10-g (renewal from sanction) | Partly confirmed | Adapt | Renewal is a new application seeded from the predecessor snapshot. Existing terms read-only beside proposed. Deterministic diff. SRM only for no-change reviews. FDD carry-forward rules pending. | L | 5.1-B |

## (e) Where we adapt or reject, and why

**Governance invariants that shaped the adaptations.**

1. *Status is derived, never typed.* We reject making the tracker, the UI or the seeder a writer of status.
   - Application status stays on LoanApplication, because the structure freeze and the segment-change block key on it. Only decision-service acts move it.
   - This overrides 4A.6's suggestion to retire LoanApplication.status as a display source.
   - Reconcile may mark stages EVIDENCED, citing the domain record's human. It never records a HUMAN completion in the reconciler's name.
   - We reject relaxing `record()` to SYSTEM to make the wiring work: that would reopen the MAJORS "SYSTEM can close autonomy=D" defect. The fix is authorisation against the stage's own ProtectedAction.
2. *Deterministic figures only.*
   - Incremental exposure, ETB derivation, eligibility, DD validity, cover and shortfall, breakeven and covenant tests are all engine-computed.
   - Display units never reach the figure path: values are stored absolute, and the printed scale is metadata, not a multiplier.
   - Credit-consequential switches (DoA exposure basis, eligibility deviations, connected-group binding, release-before-draw, CRM eligibility) are dual-signed pack keys that default to today's behaviour.
3. *Human gates with SoD, not clicks.* Following the reviewer's own refinement, spreading collapses to three acts, and gates that feed nothing are retired. New gates (group link, dedup disposition, recommendation, minutes, CP verify, waiver authority) each carry a distinct owner, SoD and evidence.
4. *Advisory AI.*
   - An AI group suggestion writes nothing and never drives the connected-group limit.
   - AI CAM narrative enters a frozen proposal only after a human confirms it.
   - The next-action planner is deterministic. We reject an LLM-ranked action panel.

**Interpretations we reject.**
- Inserting WorkItems to "seed queues". Queues must mirror domain state.
- A separate Proposal aggregate or service. Every service keys on `applicationRef`; a pinned snapshot is enough.
- A "view as" persona switch that changes X-Actor, which would corrupt the maker-checker evidence.
- Renaming the `.bot` identities as people. Automated acts become SYSTEM instead.
- Hard dedup or a KYC block at create on the raw API. That would break about 78 suites for no extra safety; dedup becomes a human disposition and KYC is gated at route.
- Renumbering stored facility ordinals.
- Re-rendering locked proposal versions in the new unit format.
- Silently re-rating in-flight deals after a model or calibration change. They are flagged stale instead.
- Defaulting `helix.security.mode` to oidc. It fails with an unhelpful error; the profile guard gives a named refusal.

**Conflicts between assessments, resolved.**
- *REFER.* Phase 0 maps today's REFER to RETURNED. 5.8-e later splits it into refer-up and return.
- *Proposal versions.* S3-L2 (origination ProposalVersion) and 5.8-d (decision snapshot) become one design: the decision pins the ProposalVersion and holds approved_terms, in one decision migration together with round pinning.
- *Capital.* One recalibration event (CAP-PROPERTY plus 5.6-2). Allocation-driven capital (5.6-3) is not part of it.
- *Navigation.* Exports go to Administration › Integrations; Workflow Tracker and the Portfolio Dashboard go to Reports.

## (f) PD configuration engine (your request)

**What Auto-scoring actually has today.**
- Its governed lifecycle (draft → diff → shadow → publish, with immutable published rows, hash-pinned cases and append-only results) covers prompt text only.
- `rating_scale`, weights, bands and rules are structural. Publishing a change to them returns 409 `structural_change`.
- The PD is a fixed number per grade in the JSON. CORP_V1 has 8 grades; SME publishes no PD.
- After the first workbook publish, the file is never read again, so Auto-scoring has no path to change a PD at all.
- There is no outcome data, so Gini, KS and PSI are unavailable.
- Publishing has no maker-checker. The CPS gateway strips `X-CPS-Roles`, so Auto-scoring's approver routes are unreachable from CPS.
- So bringing the engine in means bringing its lifecycle machinery and extending it to calibration.

**Recommended approach: three roles, never merged.**
1. **Auto-scoring authors and measures.** A published revision means "candidate ready", never "live".
   - A new read-only route `GET /api/models/{code}/config/{id}/cps-calibration` returns published revisions only. It is reachable at analyst role.
   - Phase 3 adds a calibration revision kind that lets only `rating_scale.grades[*].pd` change. Its shadow run is a deterministic replay of `compute()`, not an LLM call.
2. **config-service is the only activation point.**
   - `POST /config/api/rulepacks/import/autoscoring` needs a named X-Actor.
   - It follows the canonical connector contract with `SourceSystem.AUTOSCORING` (a helix-common change, so a clean build). It is idempotent on model:revision:hash.
   - CPS pulls the package with RestClient and fails with BAD_GATEWAY if the module is down. It re-fetches to verify the hash rather than recomputing it across languages.
   - The result lands as an **inactive, unsigned RATING_PD_MAP draft**.
3. **risk-service is the only engine.** Auto-scoring's `rating_engine` never sits in the figure path.

**The gate: `PdCalibrationValidator` runs on every RATING_PD_MAP draft, imported or not, at draft time and again at sign-off.** It requires:
- a total ladder, with no unknown keys;
- every PD in (0,1];
- PD monotonic as the grade worsens;
- D = 1.0;
- an explicit, total grade map. Equal names are never a mapping: Auto-scoring "C" is 22%, CPS "C" is 40%, and CORP_V1 has no CCC or CC;
- a source that actually publishes a PD, so SME is refused;
- a source revision that is published and not superseded.

It also removes the per-grade silent fallback: a partial pack is rejected whole and the rating is stamped BUILT_IN.

**How it maps onto existing governance.**

| Control | Mechanism |
|---|---|
| Maker | The importing human is `createdBy`. Upstream authors (Auto-scoring created_by and published_by) are stored. |
| Dual sign-off | Existing policy and model-risk sign-offs. Signer ≠ importer, signer ∉ upstream authors, policy signer ≠ model-risk signer (403 `forbiddenAutonomy`). Bound as ProtectedActions with a MODEL_RISK role (P0-2e). |
| Stale guard | `based_on_version` is stored; the activating sign-off returns 409 if the active version has moved. This closes today's last-signer-wins revert. |
| Evidence | Model-risk sign-off returns 409 without a Calibration Impact Preview. The preview (`GET /api/risk/calibration/preview`) is read-only: per-grade counts, PD and EL deltas, and routing changes. The trail and UI state plainly that there is no outcome-based discriminatory evidence. |
| Pinning | Risk V109 adds nullable PD / LGD / scorecard pack ids and versions, model key and version, and calibration source and ref on ratings and rating_history. Backfill parses `pdSource`. The same migration carries the 5.3.7 spread-version pin. |
| No retroactive movement | Activation touches no existing rating or booked exposure. Overrides and modifiers read the rating's pinned pack. A re-rating sweep is a separate audited act. |
| Display | RulePacks import dialog: ladder grid, structured diff, preview, sign-off buttons disabled for authors. GovSplit "Auto-scoring rN · AUTHORED (inactive)" ↔ "RATING_PD_MAP vK · AUTHORITATIVE · UNCHANGED". RiskLab and case-header chips name the pinned calibration. No AiBadge anywhere: this is not AI. |

**Phases.**
- **Phase 1:** calibration-only import, jurisdiction-wide, onto the CPS 10-grade ladder. About 9-12 dev-days, plus about 1 day for the decision record.
- **Phase 2:** model-scoped `MODEL_PD_CALIBRATION` pack and a cut-point reader. The model-of-record path currently uses hard-coded `MasterScale.fromScore`. About 5-7 days.
- **Phase 2b:** translating structure into MODEL_DEFINITION. About 6-10 days. This is committed scope: you have already decided that structure, weights and grade scale come in (see (i) #11). The grammar is extended first, with byte-identity tests. CPS grammar cannot express Auto-scoring's tree path, multipliers, `parameter_refs`, exclusive band bounds or option codes; a ratio exactly on a threshold would land one band off.
- **Phase 3:** the Auto-scoring calibration revision kind. About 4-6 days.

**e2e: new `e2e_pd_calibration.py` in the regression suite.** It proves:
- every refusal case;
- a valid import changes nothing until both sign-offs;
- all SoD 403s, including no X-Actor;
- the preview writes nothing;
- the stale guard returns 409;
- a module outage returns 502 with the rating path unaffected;
- after activation, a new deal uses the new pack while old deals and exposures stay byte-identical;
- an override on an old deal remaps through the OLD pack;
- the audit trail has HUMAN draft and sign-off events, a SYSTEM activation, and no AI event.

Update e2e_r10_a to expect the pinned pack. e2e_model_of_record_gate stays green.

**Alternatives considered.**
- Porting the lifecycle machinery into Java: the fallback if decision 7 is no.
- Auto-scoring writing directly into CPS: rejected, it bypasses sign-off.
- Making `modelPd` authoritative: rejected, single maker-checker only.
- Running Auto-scoring `compute()` as the engine of record: rejected.
- Name-based ladder mapping: rejected.
- Link-only provenance: rejected as not meeting your decision.

## (g) Phased incorporation plan

| Phase | Goal | Contents | Built on, so nothing is built twice | Effort |
|---|---|---|---|---|
| 0A Demo hotfix | Remove every false claim | Posture chip, banner, false copy, governed fail-closed flip. ExplainCard / GovSplit origin props and banner copy. Currency pass. Hide tracker strip and SLA badge. Financials lock and hidden sample buttons. NO_SOURCE_TEXT and null sample/seed provenance. CAD and Disbursement context. Context write-back and filter channel. demo.user lanes. Kestrel cleanup and README. Reorder demo docs. Pull the AI-off beat. CAD checklist by product × security. | The UI props are the first slice of UI-ALIGN's OriginChip and deal-context specs, not throwaway code. | M (6-8 dd) |
| 0B Demo credibility | The flagship tells one true story | Post-merge integration gate on the merged MAJORS fixes ((i) #8). P0-1a lifecycle hooks and freeze guard. Book gating. P0-1d build guard and SANCTIONED. P0-1f packs. P0-3a invariant and v2 packs. P0-3c principal kind and rosters. P0-3d sanction record (decision V99.1). P1-WS-b queue wiring. P1-LBL-c chip. CAP-PROPERTY plus 5.6-2 recalibration. Seed fixes (ties, periodEnd, covenant schedules, group). Re-seed into a fresh data dir with the coherence check. e2e lifecycle-coherence, committee two-direction and capital eligibility. Re-shoot pitch assets. | MAJORS committee items; config dual sign-off. | L (25-30 dd) |
| 1 Lifecycle and governance foundations | Domain events drive the tracker; production defaults to deny | MAJORS U1 first. P0-1b wiring, reconcile and lifecycleRole. P0-3f every decision via the gate. P0-1c full chips. TaskClient on route and CAD open. P0-1d enforcement flag. P0-3g. 5.5-3(a) DoA on deal total. P0-2c deployment profile, P0-2d phases 1-2, P0-2e, P0-2f, P0-2g full. 3-AI `isAiActionEnabled`. 5.3.9 gate map. | MAJORS gate auth (U1) and round pinning (U2). | L-XL |
| P PD configuration engine (your request) | Governed calibration authoring into CPS | Decision record. Validator for all PD drafts. Import connector. SoD, stale and evidence gates. Risk V109 pins, shared with 5.3.7. Pinned override reads. Preview. RulePacks UI. e2e_pd_calibration. Then phase 2, then 2b if approved, then 3. | MODULES Auto-scoring; P0-2e MODEL_RISK role; Administration › Models home. Runs in parallel with Phase 1 after the owner decisions. | M-L (P1 9-12 dd) |
| 2 Case-centric workspace and IA | The case is the primary journey | Typed case context with URL hash. CaseView with CaseHeader. StageNavigator (workflow V1.20). Deterministic ActionPanel. 4C labels and DecideForm split. Case shell embedding (P1-PATHS / S3). 7-group nav with keyed registration, aliases and Playwright smoke. My Work. Borrower record. Regroups. fmt.amount, Money, OriginChip, facilityLabel and CodeLabel primitives. Server MoneyFormat. 5.7-1 rename. 3-AI renames. | = UI-ALIGN, resumed with these specs: deal-context, PageHeader, nav IA, DataTable, status vocabulary, badges. | L-XL |
| 3 Functional depth | The banker's substance | 3a request and initiation (5.1, 4A.3-5, S3-NAV-3; origination V106.x, counterparty V109, workflow V2). 3b DD and groups (5.2). 3c FinExtract seam and spreading (5.3.1-8). 3d proposal and sanction primitive (S3-L2 + 5.8-d in one decision V99.x with round pinning; P1-CTX-d; 5.8-a/b/c/e; 5.4; 5.4.9). 3e facilities, security, pricing (5.5, 5.6 after MAJORS U6, 5.7). 3f post-sanction and monitoring (5.9-a/b after MAJORS U7, 5.10). | MODULES FinExtract (adopt-run), AI CAM (narrative slots, case_type, input contract), Auto-scoring answers; MAJORS U5/U6/U7, projection, CPT. | XL |
| 4 Pre-pilot hardening | Close the remaining authority gaps | P0-3b other DoA flows on the gate. P0-3e minutes. P0-2d phase 3 (440 handlers). 5.9-c product operations. Reports datasets. | MAJORS. | XL |

**0A status at `4b66b6a`.** Each item of the 0A row, in order:

| 0A item | Status | Evidence |
|---|---|---|
| Posture chip out of the triad | DONE | UI redesign (`PostureChip.tsx` is a neutral badge in the identity cluster). |
| DEMO ENVIRONMENT banner | DONE | `d7d0e52`. Internal shell only. It hides under a gateway-reported `oidc` / `ldap` (refute minor 12). |
| False copy | DONE | 'HUMAN SIGNS' removed (UI redesign). FIELD_ACCESS copy now says the screens do not apply it yet (`d7d0e52`). |
| Governed fail-closed flip | DONE as the default | `dc8a14f`: seed and cold-start property. Changing a live stack's existing GOVERNANCE_POSTURE record is an operator act. That record now needs ACCESS_ADMIN maker and checker (`8b33aa9`). |
| ExplainCard / GovSplit origin props, banner copy | DONE | UI redesign. |
| Currency pass | DONE | UI redesign. |
| Hide tracker strip and SLA badge | DONE | `845cc77`. |
| Financials lock, hidden sample buttons | DONE | `0a5481b`, `6308e4b`; sample buttons only when `VITE_HELIX_DEMO=true`. |
| NO_SOURCE_TEXT, null sample/seed provenance | DONE | `9f28df2`, `3352114`. Legacy `doc-intel-v1` field confidences are still stored and rendered (refute minor 10). |
| CAD and Disbursement context | DONE | UI redesign; explicit facility pick `845cc77`. |
| Context write-back, filter channel | DONE | UI redesign. |
| demo.user lanes | DONE | `d7d0e52`. CREDIT_HEAD has no lane (refute minor 9). |
| Kestrel cleanup and README | DONE in part | A read-only check found one Kestrel obligor on the live stack. Idempotent onboarding is `5083ecb`. The README's expected-outputs table is not re-measured. |
| Reorder demo docs | DONE in part | `88ef20b`. `demo-script.md`'s deep-dive table and the pitch viewer still put Spreading before Doc Intelligence until the 0B re-shoot. |
| Pull the AI-off beat | DONE | `88ef20b`. |
| CAD checklist by product × security | DONE | `f86d1b4`, `611afed` (union of the product and per-security lists; every collateral accounted for). The seeded lists are `illustrative:true`. |

0B items delivered early: 5.5-3(a) (above), the P0-3a code invariant, the P0-3d slice (decision `V99.1`), and the CAD checker gate.
The rest of 0B is open; see the demo-blocker status table in (c).

Ordering rules:
- Sanctioned-state work (5.8-d, 5.9, 5.10) waits for the post-merge integration gate. Round pinning itself already landed in ba4cdd7 (decision V98.60).
- `record()` wiring waits for U1.
- Collateral work waits for the collateral-registry major.
- Every tranche whose diff touches `helix-common/` needs `mvn -DskipTests clean package` and the CLAUDE.md javap check on the deployed jar before regression. That covers 0A, 0B, 1, P, 2 and 3. In 0A/0B the classes are Enums.ApplicationStatus, ActorDirectory, ActorTypeResolver, WorkflowClient and AuditService; later tranches add SourceSystem, DecisionOutcome, MoneyFormat and the deployment profile.
- Migration versions follow the ledger in (i) #9, strictly increasing in delivery order per service.
- Every migration over populated tables is run through the Flyway harnesses against real rows.

## (h) Owner decisions needed

**Demo and data**
1. Demo stack: re-seed a fresh data dir (recommended; decisions and audit are append-only) or migrate the live book and label legacy rows?
2. Ship CAP-PROPERTY before the next demo? RWA rises about 3.4× on property-secured deals, about 2.5× on receivables-secured deals and about 2.9× combined. On Kestrel it rises 10×, and the price rises about 81bps. Your capital-policy owner must confirm the eligible list. Recommended yes.

**Authority and committee**
3. Committee quorum, chair and composition per tier (the v2 values are placeholders). Is a chair's emergency sanction needed? If yes, it is built as PROVISIONAL, pending ratification.

**Release and DoA switches**
4. Switch on `release_required_for_utilisation` and the perfection-before-release gate for IN-RBI, and when?
5. DoA exposure basis: PROPOSED (today) or AGGREGATE_RELATIONSHIP?

**Rating and appraisal**
6. Should qualitative factors enter the grade of record in this programme? If yes, through the CPS model-of-record path with per-question Auto-scoring answer adoption. That requires the grammar extension in PD decision 9.

**Personas and naming**
7. Keep demo.user, badged DEMO SUPER-USER, or demo only with named personas? Recommended: personas.
8. Timing of the Risk Lab / Pricing Lab renames relative to the pitch assets.

**Production access**
9. Accept production default-deny as its own phased round (P0-2c/d), keeping demo behaviour unchanged until test identities are rostered?

**Due diligence**
10. Should DD-document routing (bureau, bank statement, GST, KYC) stay in CPS at counterparty level, or move to FinExtract?

**Source documents**
11. Supply the older Indian CPS FDD and the LOS BRD. Without them, we cannot specify:
    - the request-type taxonomy;
    - eligibility thresholds;
    - working-capital assessment norms;
    - renewal carry-forward rules;
    - the ROC/CERSAI fields;
    - lakh vs crore for SME files.

**PD configuration engine**
12. PD scope: jurisdiction-wide RATING_PD_MAP, or model-scoped MODEL_PD_CALIBRATION?
13. Canonical ladder: keep the CPS 10 grades and require calibrations to target them (recommended), or admit model ladders with an explicit, total map?
14. Who authors SME PDs, given that Auto-scoring publishes none?
15. Does Auto-scoring also author score→grade cut-points? If yes, replace `MasterScale.fromScore`, proving byte-identity first.
16. Overrides and modifiers: remap through the pinned pack (recommended) or the active pack (today)?
17. Freeze the MODEL_DEFINITION version at resolve (breaks e2e_rating_questionnaire's live re-authoring assert), or keep it floating?
18. How the engine comes in (already decided that it does): extend Auto-scoring's workbook to allow PD revisions with a deterministic replay (recommended), or port its lifecycle machinery into config-service?
19. Keep Auto-scoring's publish off the CPS path (recommended), or map a CPS permission to its approver role?
20. Which MODEL_DEFINITION grammar extensions to build first: tree path, multipliers, `parameter_refs`, exclusive band bounds, option codes? Anything that cannot be expressed exactly is refused, never approximated.
21. After activation: no retroactive movement (recommended), or an audited re-rating and ECL sweep?
22. Validator rules: D = 1.0 always? Signers distinct from Auto-scoring's author and publisher? Impact preview mandatory before model-risk sign-off? Recommended yes to all three.


### (h) at `4b66b6a`: what the code does today, pending your decision

None of these was decided by the owner in these rounds. The "built today" column is what the code
does at `4b66b6a`. It is a default you can overturn. Items 12-22 are recorded with their basis in
`docs/ALIGNMENT-DECISIONS.md` (step 3b, "Owner decisions … what was taken, pending your
confirmation").

| # | Built today (default, not an owner decision) | Still needs you |
|---|---|---|
| 1 | No re-seed. Legacy rows are labelled instead: LEGACY_SINGLE_SIGNATORY when `decision_mode` is NULL, and `unstated:cpt-generator` from the `V99.5` backfill. | Re-seed or migrate. |
| 2 | CAP-PROPERTY not shipped. Property and receivables collateral still get CRM on the secured portion. | Ship it, and the eligible list. |
| 3 | Code floor only: committee-class authority (CREDIT_COMMITTEE, BOARD_COMMITTEE) is a committee with quorum max(2, declared, `committee_default_quorum`), router excluded. The RM_HEAD and CREDIT_OFFICER tiers stay single-signatory although the seeded pack labels them committees; the UI shows "decided by one signatory". No chair emergency sanction. | Quorum, chair, composition, rosters, and whether those two tiers are committees. |
| 4 | `release_required_for_utilisation` and the perfection-before-release gate are not switched on. CAD limit-release does now require a DECIDED APPROVE / CONDITIONAL_APPROVE and a CAD-role checker (`611afed`). | Switch on, and when. |
| 5 | Neither PROPOSED nor AGGREGATE_RELATIONSHIP as specified. Routing is the deal's main-line total plus the same counterparty's other live decisions (PENDING_APPROVAL or approved, application not WITHDRAWN / DECLINED) at their current envelopes (`10f1bdf`, refute RF-M3), converted into the DOA_MATRIX currency. Group members and booked exposure without a live decision are not counted. | The basis. |
| 6 | Qualitative factors reach the grade of record only through the opt-in model-of-record path, where each Auto-scoring answer is adopted per question by a named human. The default scorecard is unchanged. | In or out for this programme. |
| 7 | demo.user kept, badged DEMO SUPER-USER (`d7d0e52`). It is the second BOARD_COMMITTEE voter in the Kestrel kit. | Keep, or personas only. |
| 8 | Risk Lab and Pricing Lab are not renamed. The UI redesign renamed Document Intelligence, Doc Versions, Book MIS and TAT · Operations Reports, and added Proposal Commentary to the nav. Pitch assets are not re-shot. | Timing of the two renames against the re-shoot. |
| 9 | Fail-closed on a directory outage is the default (`dc8a14f`). Production default-deny (P0-2c/d, deployment profile) is not built. | Accept the phased round. |
| 10 | DD-document routing stays in CPS at counterparty level (status quo). | Stay or move to FinExtract. |
| 11 | Not supplied. The CAD checklist lists are seeded `illustrative:true`. | The FDD and the BRD. |
| 12-22 | As recorded in ALIGNMENT-DECISIONS. 16 (remap through the pinned pack) is implemented: risk `V109.15` and `PinnedPdPackResolver`. 22 (impact preview before model-risk sign-off) is enforced for every inactive RATING_PD_MAP. | Confirmation of each default. |

New questions raised by the rounds (not in the list above):
- **DOA_MATRIX currency.** The thresholds carried no currency. The code now reads the pack's
  `currency`, then the jurisdiction default, then the FX base. Confirm that rule, and whether the
  packs should state their currency explicitly.
- **REFER and the financials lock.** A DECIDED REFER with nothing binding beneath it reopens the
  financials for rework. The U3 note says one early return locks it, if you want REFER locked.
- **`hurdle_grade`.** RulePackSeeder's comment says the router honours it. `DoaRouter` does not
  read it; `DecisionService` only publishes it on the DoA view. Implement it or drop the claim.
- **Committee identities in the suites.** `credit.officer.bot` is typed HUMAN and fills committee
  quorums in six suites and the one-obligor demo (refute minor 3). This is tied to P0-3c
  `principalKind`.

## (i) Corrections from the completeness check
These override sections (c) to (h) where they conflict. Each correction keeps the governance invariants in (e).

### 1. The lifecycle endpoint must not become a second way to type a status

**Gap.** Governance (c): the P0-1a lifecycle endpoint POST /api/applications/{ref}/lifecycle {event, decisionId, outcome} becomes a second way to type a status. The gateway routes /origination/** to anyone, and the demo runs security.mode=none, so any caller can POST DECIDED/APPROVE. That breaks the plan's own rule that status is derived and never typed. P0-1b's reconcile/EVIDENCED catch-up has the same weakness: it accepts an evidenceRef from the caller, which is the SYSTEM-closes-a-gated-stage hole (open KD major) under another name.

**Correction.** P0-1a: origination ignores any outcome sent in the body. It re-reads GET decision-service /api/decisions/{ref} through RestClient and fails closed with 502 if that call fails. It derives the target status from that decision of record (status, outcome, decidedBy with principalKind HUMAN), refuses with 409 when the posted event does not match, and binds the endpoint to a ProtectedAction that no HUMAN role holds (service principal only). P0-1b: reconcile and EVIDENCED closure also re-fetch the evidence from the owning service and stamp audit.engine. Add e2e asserts: a forged POST {event:DECIDED, outcome:APPROVE} on a pending deal returns 409/403 and the status is unchanged; reconcile given a fabricated evidenceRef closes nothing.

### 2. SANCTIONED limit nodes only behind the pack flag in 0B

**Gap.** Sequencing contradiction (d): 0B ships P0-1d 'limit build guard and SANCTIONED nodes', while the plan says enforcement is 'under the pack flag release_required_for_utilisation, after fixture migration'. In the code, SANCTIONED is enforced the moment nodes are created that way: UtilisationService.java:70 and :187 reject every status other than ACTIVE, and EodService.java:102 skips them. 17 scripts build limit trees and only 4 call a limit release, so 0B would break the regression run it depends on.

**Correction.** In 0B, buildFromDeal adds only the approving-decision guard. It creates SANCTIONED nodes only when the DOA_MATRIX/LIMITS pack key release_required_for_utilisation=true; otherwise it creates ACTIVE nodes, as today. The flag defaults to false and is set true only on the fresh demo re-seed pack. The release op (SANCTIONED→ACTIVE) and the CadService.limitRelease change ship in 0B. EodService is changed to revalue SANCTIONED nodes in the same change. The 13 build-without-release suites move to the release path in Phase 1, before the flag defaults on for IN-RBI. Drop the 5.9-a assessment's competing 'FROZEN at build' design and state that SANCTIONED is the single design.

### 3. A returned deal needs a rework path

**Gap.** P0-1a's transition graph has no rework path. REFER→RETURNED is terminal in the graph listed (INTAKE→SPREADING→PENDING_APPROVAL→APPROVED|CONDITIONALLY_APPROVED|DECLINED|RETURNED, +WITHDRAWN). RETURNED is not in STRUCTURE_EDITABLE_STATUSES (OriginationService.java:129-132), and 5.3.8's new assertFinancialsEditable returns 409 past PRICING. Once the freeze goes live, a returned deal can be neither edited nor re-routed: the edit returns 409 and ROUTED from RETURNED is an illegal move.

**Correction.** Add RETURNED (helix-common Enums.ApplicationStatus) to STRUCTURE_EDITABLE_STATUSES and to the 5.3.8 financials-editable set. Add the graph edge RETURNED→PENDING_APPROVAL on ROUTED, guarded by refuseRerouteOverLiveRound, and RETURNED→WITHDRAWN. Bind the narrowed WITHDRAWN PATCH to a ProtectedAction (APPLICATION_WITHDRAW, RM owner) and refuse it after DECIDED. Extend the lifecycle-coherence e2e: REFER → RETURNED → edit facility 200 → re-route → PENDING_APPROVAL, with grade, PD and pricing byte-identical.

### 4. DoA on the deal total moves into 0B

**Gap.** Internal contradiction in demo-blocker scope (d). Verdict (a)3 calls 'DoA routes on the primary facility's amount, not on the deal total' a figure-path defect 'serious enough to block a demo to an Indian risk audience'. Yet 5.5-3(a) sits in Phase 1 and is missing from demoBlockers. The defect is verified: DecisionService.java:94 calls router.route(inputs.requestedAmount(), …), and FacilityAmendmentService routes on Σ facilities. 5.1-D also claims that 'default PROPOSED' keeps every route byte-identical, which stops being true for multi-facility deals once 5.5-3(a) lands.

**Correction.** Move 5.5-3(a) into 0B with P0-3a, since both change DecisionService.initiate and DoaRouter in one place. Route on Σ main-line facilities converted to base currency at cited FX; sublimits and interchangeable groups are counted once at their cap. Add an e2e section in which a multi-facility deal whose primary amount is under a tier threshold but whose total is over it routes to the higher tier. Add a single-facility case asserting byte-identical routing. Add the item to demoBlockers. Define 5.1-D's exposureBasis=PROPOSED as that Σ, and limit its 'byte-identical' claim to single-facility deals.

### 5. P0-2a and P0-2b in full belong to Phase 1

**Gap.** Coverage in phasing (a/d): P0-2a and P0-2b appear in table (d) with Adapt decisions but are scheduled only as their demo slices. Phase 1 lists P0-2c, P0-2d phases 1-2, P0-2e, P0-2f and P0-2g, and never P0-2a or P0-2b in full. That leaves these items in no phase: the break-glass record with 24h expiry, the RBAC_POSTURE_ALLOW audit that replaces the bare log.warn at ActorDirectory.java:111, AI capabilities failing closed in production, the aggregated posture view, closed-world FIELD_ACCESS, wiring FieldAccessService.enforce into origination writes with the role resolved server-side, and FIELD_ACCESS/USER_HIERARCHY/GOVERNANCE_POSTURE in the Masters picker.

**Correction.** Add to Phase 1's items: 'P0-2a in full (property and seed fail-closed default, expiring break-glass, RBAC_POSTURE_ALLOW audit joining the caller's transaction (never REQUIRES_NEW), production AI capabilities fail-closed, posture aggregated across services with config-service reported N/A)' and 'P0-2b in full (closed-world per authored form, FieldAccessService.enforce beside fp.enforce at OriginationService.java:225 with the role from ActorDirectory or AuthContext, never ?role=, the picker additions, e2e_field_access section D rebased)'. Add both to the Phase 1 dependsOn of P0-2d.

### 6. The fail-closed seed moves into 0A

**Gap.** 0A flips GOVERNANCE_POSTURE to fail-closed on the live record only. 0B then re-seeds into a fresh HELIX_DATA_DIR, where MasterSeeder.java:655-660 seeds {failClosed:false} and ActorDirectory's property default is fail-open (ActorDirectory.java:56). The demo stack would therefore come back fail-open after 0B. Reordering e2e_governance_posture to a fail-closed default would also fail on every fresh stack.

**Correction.** Move P0-2a(1) into 0A: the MasterSeeder GOVERNANCE_POSTURE seed becomes {failClosed:true} and helix.rbac.fail-closed-default becomes true. Because ActorDirectory is in helix-common, build with `mvn -DskipTests clean package` and verify the jar with the CLAUDE.md javap recipe. The live-record maker-checker flip stays only for installs that are not re-seeded. Reorder e2e_governance_posture in the same change, so its section 1 asserts the seeded fail-closed default on a fresh stack.

### 7. The clean-build rule covers every helix-common tranche

**Gap.** The helix-common clean-build rule is incomplete for 0A and 0B. The ordering rules list only SourceSystem, DecisionOutcome, MoneyFormat, the audit stamp and the deployment profile. 0A/0B also change helix-common: Enums.ApplicationStatus gains RETURNED (helix-common/src/main/java/com/helix/common/model/Enums.java:51) in P0-1a; ActorDirectory gains principalKind and the fail-closed default (helix-common/.../rbac/ActorDirectory.java) in P0-3c and P0-2a; ActorTypeResolver moves from workflow-service into helix-common in P0-3c; WorkflowClient changes in P0-1b and P1-WS-c. A plain `package` would leave every service on the old library, so the 0B regression and re-seed would silently test old code.

**Correction.** Change the rule to 'every tranche whose diff touches helix-common/ (0A, 0B, 1, P, 2, 3) builds with `mvn -DskipTests clean package` and verifies the deployed jar with the javap recipe before regression'. Name the 0A/0B classes explicitly: Enums.ApplicationStatus, ActorDirectory, ActorTypeResolver, WorkflowClient and AuditService.

### 8. The MAJORS committee fixes are already merged

**Gap.** Stale MAJORS dependencies (d). The plan says to 'First finish … the MAJORS committee fixes (ba4cdd7, c526b64, 595db3e)', makes 'Sanctioned-state work (5.8-d, 5.9, 5.10) wait for round pinning', and bundles 'one decision V99.x migration with round pinning' into Phase 3d. All three commits are already in HEAD. Round pinning landed in ba4cdd7 with V98.60 (deciding_entry_stamp on credit_decisions, conditions_precedent on committee_votes). The registry prior-charge fix also landed (e38f97f). The last regression gate ran at 595db3e, before ba4cdd7. The real open items are the KD gate-authorization majors ('SYSTEM … can close an autonomy=D stage'; 'routed owner of a seeded humanGate stage is refused', docs/ROUND-5-VERIFICATION.md).

**Correction.** 0B item 1 becomes: 'Run the post-merge integration gate (clean build, fresh stack, full regression, migration harnesses) and adversarially verify ba4cdd7/c526b64/e38f97f'. Replace 'waits for round pinning' with 'waits for that gate'. Remove round pinning from the Phase 3d migration bundle: 5.8-d builds on the existing deciding_entry_stamp. Keep U1 (gate authorization) as the only committee/workflow MAJORS prerequisite, for P0-1b. Re-derive the 'collateral work waits for the collateral-registry major' rule against what e38f97f already shipped.

### 9. Migration version ledger

**Gap.** Migration-version collisions (c, CLAUDE.md numbering rule). Counterparty 'V109' is claimed twice, by 5.1-G DedupDisposition and 5.2-D CounterpartyRelationship; a duplicate version in one service is a hard startup failure. P0-1b needs new workflow_stage_states columns (lifecycleRole, attributedTo, recordedBy, completion kind, evidenceRef) but has no migration, while 4B claims workflow V1.20 and 5.1-H claims V2. Decision 'V99.x' is used by about 12 items from 0B to 3f, and risk 'V109' by the PD pins (phase P), 5.3.7, 5.7-2 and 5.7-4, with no ordering. Because phases ship in sequence and out-of-order=false, an earlier phase taking a higher dotted number burns the lower numbers for every later phase.

**Correction.** Add a migration ledger, strictly increasing in delivery order per service. *(Update 2026-11-19: origination V106 was taken by the FinExtract adoption (module step 2), so every origination entry below moves above V106.)* *(Update 2026-11-19: risk V109.10 was taken by the Auto-scoring answers (module step 3a, `V109.10__autoscoring_answers.sql`, which must apply after P's V109), so 3c moves to risk V109.20 and 3e to V109.30.)* decision: 0B V99.1 (P0-3d), 1 V99.10, 3d V99.20 (S3-L2 / 5.8-d / P1-CTX-d / 5.4 / 5.4.9), 3e V99.30, 3f V99.40. origination: 0B V106 (if needed), 3a V106.10, 3c V106.20, 3e V106.30. counterparty: 3a V109 (DedupDisposition), 3b V109.10 (CounterpartyRelationship). workflow: 1 V1.20 (P0-1b columns), 2 V1.30 (4B phase), 3a V2 (5.1-H selection pin). risk: P V109 (rating pins), 3c V109.10 (5.3.7 PricingResult/Projection pins), 3e V109.20 (FacilityPrice, PricingException.feeBps). limit: 3e V3. config: P V2. Each entry is re-checked with `ls` against the floor at merge time.

### 10. One proposal-version pin, not three

**Gap.** Duplicate proposal-version columns. In 0B, P0-3d adds a nullable 'proposalVersion' to credit_decisions (decision V99.x) before any proposal version exists. The only number available then is CreditProposal.version, which 4A.2 shows is the memo-regeneration counter. Phase 3d then adds proposal_version_no (S3-L2) and proposal_id/proposal_version/proposal_sha256 (5.8-d). The result is three columns for one concept, the first filled with a different meaning.

**Correction.** Drop proposalVersion from the 0B P0-3d migration. If 0B needs something on the Sanction record card, add memo_version_cited, labelled 'memo vN (not a sanctioned proposal version)'. Phase 3d defines one pin, proposal_version_no plus proposal_sha256 referencing the origination ProposalVersion, and S3-L2 and 5.8-d both use that column.

### 11. PD scope includes structure, as already decided

**Gap.** PD scope (e, the user's request). docs/ALIGNMENT-DECISIONS.md:124 already records the owner's decision (2026-11-19) that Auto-scoring's configuration engine, 'the governed authoring of model structure, weights, grade scale and grade-to-PD calibration', is brought in and enters MODEL_DEFINITION / RATING_PD_MAP under maker-checker and dual sign-off. The plan delivers only calibration in Phase 1, makes structure/weight translation (Phase 2b) 'only if you say yes', and asks again as PD decision 9 ('Translate … at all?') and decision 18. That reopens a decided question and leaves most of the request out of the committed scope.

**Correction.** Make structure, weights and grade scale committed scope. Phase 2b becomes 'extend the MODEL_DEFINITION grammar (tree path, multipliers, parameter_refs, exclusive band bounds, option codes) with byte-identity tests, then translate; refuse whatever cannot be expressed exactly'. Reword PD decision 9 to 'which grammar extensions to build first'. Restate decision 18 as a 'how' question, since the owner has already decided that the engine comes in. Add Phase 2b's effort to Phase P's total.

### 12. Model-of-record definitions need dual sign-off

**Gap.** PD governance (e): MODEL_DEFINITION is a generic master with single maker-checker (ModelDefinitionValidator plus the MasterDataService approve path). A record with ratingModelOfRecord=true already makes the model composite the grade of record (RiskService.java:197-205, gradeSource MODEL_OF_RECORD, MasterScale.fromScore). The plan rejects 'making modelPd authoritative' because it has 'single maker-checker only', yet routes Phase 2 (cut-point reader), Phase 2b (structure into MODEL_DEFINITION) and owner decision 6 (qualitative factors into the grade) through this same single-checker path. So a weaker gate than the dual-signed SCORECARD/RATING_PD_MAP packs can move the grade of record.

**Correction.** Require dual sign-off (policy plus model-risk, signer ≠ maker ≠ upstream author, policy signer ≠ model-risk signer) for every MODEL_DEFINITION version that sets ratingModelOfRecord=true, carries score→grade cut-points or feeds MODEL_PD_CALIBRATION. Either move that flag and those cut-points into a dual-signed RATING_MODEL_OF_RECORD pack, or add the RulePack sign-off gate to those master records. Pin modelKey/modelVersion on the rating (risk V109) under the same no-retroactive-movement rule. Add an e2e: a single-checker-approved MODEL_DEFINITION with ratingModelOfRecord=true leaves gradeSource SCORECARD until both sign-offs are recorded.

### 13. PD sign-off needs a named, role-holding human

**Gap.** PD dual sign-off can be met by header-less calls, and Phase P has no hard dependency on its role gate. ConfigController.java:55-60 defaults X-Actor to 'policy.officer' on /rulepacks/{id}/signoff, and :63-67 defaults it to 'config.author' on draft creation. ConfigService.signOff (:129-155) checks only that signer ≠ author and policy ≠ model-risk, with no role check and no principal kind. One header-less call plus any second name therefore activates a calibration. The plan's MODEL_RISK role is P0-2e, in Phase 1, while Phase P 'runs in parallel with Phase 1' and depends only on 0B. The plan's e2e ('all SoD 403s, including no X-Actor') covers only the import route.

**Correction.** Phase P's first items are: X-Actor is required with no default on POST /rulepacks and /rulepacks/{id}/signoff; signoff requires ProtectedAction RULEPACK_SIGNOFF_POLICY / RULEPACK_SIGNOFF_MODEL_RISK (roles POLICY_APPROVER / MODEL_RISK); a non-HUMAN principalKind is refused (P0-3c rule extended to sign-off). Either pull this P0-2e slice into Phase P or set P's dependsOn to include it. Extend e2e_pd_calibration: a header-less signoff returns 400, a signoff by a signer without the role returns 403, and a signoff by a bot principal returns 403.

### 14. The ladder map must be authorable from CORP_V1

**Gap.** Phase 1 of the PD design has no real source that can pass its own validator (e). The validator needs a total, explicit map onto the CPS 10-grade ladder (AAA…C, D in RulePackSeeder.java:304-309) and refuses SME, which publishes no PD. CORP_V1 has 8 grades with no CCC or CC (modules/autoscoring/config/models/corp_v1.json), and Phase 3's revision kind may change only grades[*].pd, so no future Auto-scoring revision can add the missing grades. With the recommended decision 13 (keep the CPS ladder), nothing importable exists on day one. Separately, 'a partial pack is rejected whole and the rating is stamped BUILT_IN' would, at rating time, move PDs on new ratings for any install whose already-active pack is partial, with no governed event.

**Correction.** Specify the map semantics in the validator: an explicit CPS-grade→source-grade map that the human authors and signs with the pack. Many-to-one is allowed (e.g. CCC/CC/C→CORP_V1 'C' 0.22), non-decreasing PD, D=1.0, and the map appears in the structured diff. Collapsing grades is a disclosed modelling choice, never interpolated. Add an e2e that imports the real CORP_V1 revision. Apply whole-pack rejection only at draft and sign-off. An already-active partial pack keeps per-grade behaviour at rating time, is stamped PARTIAL_PACK in the pin, and is reported at startup, never silently swapped to BUILT_IN.

### 15. Covenant and MER date fixes move into 0B

**Gap.** 0A's goal is to 'remove every false claim', but 0B seeds covenant schedules and MER through code that invents figures and dates on the flagship. CovenantWorkflowService.java:122 uses ratios.getOrDefault(metric, 0.0), so a '<=' NET_LEVERAGE or GEARING covenant shows a false COMPLIANT; :117 tests schedules that are not yet due and the due date advances on every run. MerService.java:112/124/139 sets deferred-document, insurance and annual-review dates to now+90d / now+1y rather than the real insuranceExpiry; :133 is `catch (Exception ignore)`. CovenantService.deactivate (:64-68) writes no audit event, which breaks the CLAUDE.md rule that every write is audited. The plan leaves all of these in Phase 3f.

**Correction.** Pull these S fixes into 0B, ahead of the covenant and MER seed: runDue tests only schedules with currentDueDate ≤ today, records a missing ratio as NOT_TESTABLE (never 0.0), and advances the due date once per tested period; MER INSURANCE due = Collateral.insuranceExpiry, with insuranceExpiry added to CollateralViewDto; fetch failures are logged and audited instead of swallowed; deactivate gets a role check and audit.human. Add e2e asserts for NOT_TESTABLE and for MER insurance due = insuranceExpiry.

### 16. CAD attestations must not be pre-filled (0B)

**Gap.** 0B makes CAD limit-release the act that activates a sanctioned facility, and re-seeds the flagship through CAD. The UI path for that act fabricates human attestations: Cad.tsx:173 posts {processingFeeAmortised:true, lienMarked:true, cashMarginCaptured:true, comment:'all set'}; Cad.tsx:130 writes docRef 'DMS-1'; Perfection.tsx:142 writes evidence 'DMS-PERF'. CadService.updateItem (:145-155) has no role gate and accepts status WAIVED, which bypasses the two-level deviation flow. The plan acknowledges these (R-5, S3-NAV-4) but schedules the fixes in Phase 3f.

**Correction.** Add a '5.9-b demo slice' to 0B: the limit-release form requires explicit per-attestation checkboxes and a comment, with no defaults; Comply and Complete take a DMS document id chosen from the deal's stored documents and fabricated ids are removed; CadService.updateItem gets ProtectedAction CAD_ITEM_UPDATE, an allowed-status set without WAIVED (waivers only through the deviation flow) and complier ≠ submitter. Add an e2e asserting that updateItem with status WAIVED returns 403.

### 17. Real task creation moves into 0B

**Gap.** The P1-WS-c demo blocker says 'the re-seed drives real queue items with distinct actors' in 0B, but the piece that creates those items, 'TaskClient on route and on CAD open', sits in Phase 1. The evidence confirms DecisionService.initiate creates no WorkItem, which is why credit.officer has an empty inbox despite 3 CREDIT_OFFICER pending decisions. After 0B the approvers' Assigned lanes would still be empty, so P1-WS-c's demo claim would not hold.

**Correction.** Move 'TaskClient.createTask on DecisionService.initiate (approval.queue, keyed by requiredAuthority) and on CAD case open (cad.queue)' into 0B. This needs only TaskClient, not record(), so it does not depend on MAJORS U1. Completing the mirror WorkItem on decide and on CAD complete ships in the same change, which also closes stale items such as TSK-SETDZ7. Keep the record()/advance() wiring in Phase 1.

### 18. One owner per figure

**Gap.** Duplicate read models and figure derivations (d). Per-facility and exposure views are specified five times: the 5.5-1 facility-grid (origination), the S3-L3 facility record join (origination GET /applications/{ref}/facilities/{facRef}/record), the 5.9-a sanction status (decision GET /decision/api/sanction/{ref}/status), the P0-1d release-status (limits GET /api/limits/by-application/{ref}/release-status), and the 4A.5 CaseView exposure. CaseView computes existing/proposed/incremental 'by deterministic arithmetic' in workflow-service, while 5.5-3(c) and 5.1-D compute the same figures in origination. That is two derivation paths for one figure, contrary to 'computed once in origination'.

**Correction.** Name one owner per figure. Origination's exposure-derivation read (5.5-3c), which includes 5.1-D's incremental, is the only computation of existing/proposed/incremental. The facility-grid row expansion is the S3-L3 record; there is no second endpoint. Decision's sanction-status read model is the only release-milestone derivation, and it consumes limit-service release-status as an input. CaseView (4A) and the P0-1c Facilities chip quote those endpoints verbatim with source and asOf, and never compute. Add an e2e asserting CaseView.exposure is byte-identical to origination's derivation endpoint.

### 19. CAP-PROPERTY: stale handling, CBUAE, correct multiples

**Gap.** CAP-PROPERTY (c/d) leaves three things open. (1) It does not say what happens to routed or decided deals after CAPITAL_SA v2 activates. The assessment says 're-run capital and pricing for open deals', which conflicts with the plan's own rejection of 'silent re-rating of in-flight deals … flagged stale instead'. (2) The AE-CBUAE pack shares capitalSa() (RulePackSeeder.java:123), so it keeps the same 0%-on-property defect and gets only a caveat. (3) Owner decision 2 says RWA 'rises about 3.4×'. The plan's own numbers give property (7.78+18.93)/7.78 ≈ 3.4×, receivables (10.12+15.25)/10.12 ≈ 2.5×, about 2.9× combined, and 10× on Kestrel.

**Correction.** Specify the following. Activation touches no existing CapitalResult (they already pin capitalPackCode/Version). Pre-route deals pick up v2 on their next human-triggered compute. Routed and decided deals show CAPITAL/PRICING STALE (v1 pinned) and are re-computed only by an audited human act. Add cbuae_sa_basel3 v2 with the same crm_eligible_collateral key, or record an explicit owner decision to leave CBUAE on the legacy path. Correct decision 2's figure to 'property ≈3.4×, receivables ≈2.5×, ≈2.9× combined; Kestrel 10× RWA, +81bps'.

### 20. Forms vary by customer, product and amount too

**Gap.** Coverage (a), 5.1: the review asks for 'different forms and flows by customer, product and amount'. The plan's 5.1-H row adopts only flow selection (WORKFLOW_SELECTION_POLICY). It drops the assessment's form-side change ('Extend FIELD_POLICY conditions with requestType, segment, product and amount') and leaves forms only as a vague deferral ('beyond the selector framework').

**Correction.** Add to 5.1-H (Phase 3a): FIELD_POLICY visibleWhen/requiredWhen conditions accept requestType, applicationType (NTB/ETB), segment, product and exposureBand, using the same selector grammar as WORKFLOW_SELECTION_POLICY. Seed illustrative values. Add an e2e asserting existing forms are byte-identical when no condition is authored. Only BRD-specific form content stays deferred.

### 21. Collateral owner, charge type and custody

**Gap.** Coverage (a), 5.6: the review's 'offered (owner, asset, value, proposed charge)' and 'perfected (… custody …)' get no concrete change. Collateral.owner is a free string (Collateral.java:117), so third-party security providers never go through DD, unlike guarantors in 5.1-C. The charge type (mortgage, hypothecation, pledge, lien) and the custody of title documents are not captured anywhere in 5.6-1.

**Correction.** Extend 5.6-1 (origination V106.30): owner_counterparty_ref, which must resolve to a CP- counterparty when owner ≠ borrower, so screening and KYC apply; proposed_charge_type from a CHARGE_TYPE code value; and custody fields (custodian, location, DMS receipt id) captured on the MOE execution step. PERFECTED requires custody evidence.

### 22. CLAUDE.md learns each new gate

**Gap.** The P0-3a committee invariant (committee-class authority needs quorum ≥2 distinct HUMAN members, with the router excluded) and the new SoD gates are not added to the CLAUDE.md maker-checker list. CLAUDE.md is how later units learn the pattern ('Match this pattern when adding new approval flows'). The new gates include recommender ≠ decider (5.4.9), secretary ≠ chair (P0-3e), CP submitter ≠ verifier (5.9-b), group-link proposer ≠ approver (5.2-D), dedup disposition, PD signer ∉ upstream authors and principalKind HUMAN for credit authority. The P0-3a assessment called for this update; the plan dropped it.

**Correction.** Add a Phase 0B/1 item: update the CLAUDE.md 'Maker-checker / segregation of duties' bullet in the same commit that lands each gate, naming the gate and its ApiException.forbiddenAutonomy refusal. Add a 'Deployment profile' note to Build·run·test when P0-2c lands (HELIX_DEPLOYMENT_PROFILE=demo exported by run-all.sh, docker-compose and run_regression).

## Status after the lifecycle round (docs/LIFECYCLE-PLAN.md)

| Item | Status | Evidence |
|---|---|---|
| **P0-1a** — the application status is typed by an unguarded PATCH; nothing moves a deal past PRICING | **Closed (built; integrated gate pending).** The status is derived from the decision of record: SERVICE-only `POST /lifecycle`, origination re-reads the history (502 fail-closed), a mismatched event is 409, a forged `{event:DECIDED,outcome:APPROVE}` on a pending deal is 403 / 409 and nothing moves. The PATCH is WITHDRAW_ONLY by default; ADMIN is a fenced test-stack fixture. | `e2e_lifecycle_coherence` §A-§D, §I, §J, §L, §M (the §M private boots — dead decision 502, the WITHDRAW_ONLY stub, the literal forgery, the ADMIN+oidc fence — proved on private boots), §N; `e2e_lifecycle_migration` (origination V106.5 over populated rows) |
| **P0-1b** — the engine never moves; stage rows go stale beside a decided deal | **Closed (built; integrated gate pending).** Evidence posts carry only `{act, evidenceRef}`; the engine re-fetches from the owner, closes COMPLETE/EVIDENCED with `attributedTo` the human and `completedBy` the SYSTEM recorder, closes its own STAGE rows on every close path, and publishes `tracking` (owner verdict, stage SLA with basis). Fabricated / foreign evidence is 409; a reconcile carrying an evidenceRef is 400 and changes nothing. | `e2e_lifecycle_coherence` §A, §D-§H, §K, §L, §M (catch-up OFF → `GAP_BEHIND_ACT`, proved on a private boot), §O; `e2e_queue_truth` §3-§4 rebased; `e2e_lifecycle_migration` (workflow V1.20) |
| D-L2, withdrawal authority, reconcile role | D-L2 **decided 2026-12-03** (option (d) for PRICING and CREDIT_PROPOSAL, built; KYC unchanged); withdrawal authority **decided 2026-12-02**; the reconcile role is still an **open owner call** | ALIGNMENT-DECISIONS, *Lifecycle round*; `e2e_pricing_proposal_acts`, `e2e_rm_reassignment` |
