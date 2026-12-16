# Helix — delivery status at `4b66b6a` (2026-11-21)

Branch `claude/amazing-mayer-kaCZy`. Every number below is from a committed report under
`regression-reports/` or from the tree at `4b66b6a`. Detail lives in `KNOWN-DEFECTS.md` (open
defects), `ROUND-5-VERIFICATION.md` (adversarial rounds), `REVIEW-ASSESSMENT.md` (external review:
plan, demo blockers, owner questions) and `ALIGNMENT-DECISIONS.md` (decisions of record).

## What is built

| Area | State | Where |
|---|---|---|
| Gateway (:8080) and nine services (:8081-8089: config, counterparty, origination, risk, decision, portfolio, copilot, limit, workflow), plus three built-in Python modules (FinExtract :8091, AI CAM :8092 with its services on 8101-8110, Auto-scoring :8093) | Built. In compose, the modules are optional services (`b33aaf6`). | CLAUDE.md, `docker-compose.yml` |
| Earlier remediation programme (FUNCTIONAL-REVIEW phases A-R) | Delivered (`81f472d` and before). | `FUNCTIONAL-REVIEW.md` |
| Module replacement: FinExtract adoption, Auto-scoring answers behind `/model/suggest`, AI CAM narrative around CPS figures | Delivered. Each built-in is the labelled offline fallback. | `ALIGNMENT-DECISIONS.md` steps 2, 3a, 4 |
| PD configuration engine, phase 1: governed calibration import, validator, dual sign-off, impact preview, calibration pins | Delivered (config `V2`, risk `V109.15`). | `ALIGNMENT-DECISIONS.md` step 3b |
| UI redesign: screen registry, 11-group nav, hash deep links, binding UI contract with lint / sweep / chains / smoke | Delivered (gate `20261120T162544`). | `UI-CONTRACT.md`, `UI-REDESIGN-PLAN.md` |
| Demo truth (U1-U6) | Delivered (gate `20261121T014120`). DoA on the deal total; committee-class invariant; routing evidence (decision `V99.1`); fail-closed RBAC default; CAD by product × security; financials lock; SIMULATED refusal; synthetic `NO_SOURCE_TEXT`; CPT / annexure provenance (decision `V99.5`); DEMO ENVIRONMENT banner; lanes from held roles. | `KNOWN-DEFECTS.md` ledger |
| Refute round: 19 fixes (all 3 blockers, all 16 majors) | Delivered (gate `20261121T062618`). Structure lock; routing in the DOA_MATRIX currency on current facility amounts plus the obligor's live decisions; strict DOA read; spread-of-record gate at route; governed FX writes; CAD checker gate; governance-control masters behind ACCESS_ADMIN; workflow lifecycle acts gated; disposer set (risk `V109.16`). | `ROUND-5-VERIFICATION.md` § Refute round |

## Gates (fresh stack, `scripts/run_regression.py`)

| Report | At | Suites · assertions · failures |
|---|---|---|
| `20261119T055513` | `595db3e` (Round 5) | 141 · 8050 · 0 |
| `20261120T025703` | `6663456` (modules step 4) | 146 · 8726 · 0 |
| `20261120T162544` | `cf4f47b` (UI redesign) | 146 · 8730 · 0 |
| `20261121T014120` | `1a408f3` (demo truth) | 146 · 9261 · 0 |
| **`20261121T062618`** | **`13791d3`** (refute round) | **146 · 9525 · 0** |

Non-gate runs are kept as the record: `20261120T021525` (6 failed), `20261120T161228` (2),
`20261121T012945` (1) and `20261121T055912` (4 failed, plus a non-zero exit). The first preceded the step-3 gate
`20261120T023119` (`3b7bedb`, 145 · 8640 · 0). The KNOWN-DEFECTS ledger names the fixing commit for
each of the other three.

**Not covered by these gates:**
- Every gate runs `provider: none` (D5).
- The last recorded migration-harness run over populated rows is `03e5e99`, at `595db3e`
  (flyway 39/0, rebuild 34/0, upgrade 20/0, r10l-revolving 16/0). Decision `V99.1` / `V99.5` and
  risk `V109.16` have no committed harness result.
- The compose module images were never built in these rounds (no Docker daemon).

Migration floors at `4b66b6a`: config 2 · copilot 1.5 · counterparty 108.5 · decision 99.5 ·
limit 2.5 · origination 106 · portfolio 1.5 · risk 109.16 · workflow 1.10. Decision-service also
carries `V97`, so its floor can never drop below 97.

## What is open

- **D5:** no recorded-provider lane. The advisory invariant has only been proven on the
  deterministic fallback.
- **14 refute-round minors**, plus the deferred FX pin into `routingBasis`. See `KNOWN-DEFECTS.md`
  → *Still open*.
- **0B and later** (REVIEW-ASSESSMENT (c)/(g)):
  - P0-1 lifecycle endpoint (`PATCH …/status` is still unguarded), SANCTIONED nodes, re-seed in
    real order, workflow packs;
  - P0-3b committee gates for ICR / notings / collections / amendments;
  - P0-3c `principalKind`, and the committee roles held by `credit.officer.bot` and `demo.user`;
  - v2 DOA packs and pack validation;
  - CAP-PROPERTY;
  - `CadService.updateItem` role gate and WAIVED refusal;
  - covenant / MER date fixes, real queue items, seed ties and periodEnd, P1-LBL-c chip, P1-WS-b
    queues.
- **Residues:** D3 (template zero-denominator convention), D7 (`DocumentVersion` authorship), the
  ROUND-5 R3 majors and the non-linear `prev_` money lines.
- **Demo assets:** the Kestrel README's expected-outputs table is not re-measured after the routing
  change. `demo-script.md` and the pitch viewer still put Spreading before Doc Intelligence. The
  screenshots predate the redesign.

## Owner decisions pending

Nothing below has been decided by the owner. The code runs a default for each, described in
REVIEW-ASSESSMENT (h) *at `4b66b6a`*.

1. Re-seed or migrate the demo book.
2. CAP-PROPERTY and the eligible-collateral list.
3. Committee quorum, chair, composition and rosters; whether RM_HEAD / CREDIT_OFFICER are committees.
4. `release_required_for_utilisation` and perfection-before-release.
5. DoA exposure basis. Today: deal total plus the obligor's live decisions, in the DOA_MATRIX
   currency.
6. Qualitative factors in the grade of record.
7. `demo.user` (today: DEMO SUPER-USER, and the second Kestrel committee voter).
8. Risk Lab / Pricing Lab rename timing.
9. Production default-deny as a phased round.
10. DD-document routing.
11. The source FDD / BRD.
12-22. The PD-engine defaults recorded in `ALIGNMENT-DECISIONS.md`.

Also: three four-product alignment questions (audit ingress vs federate, provider consolidation,
four SPAs), and the new questions in REVIEW-ASSESSMENT (h) (DOA_MATRIX currency, REFER lock,
`hurdle_grade`, committee identities in suites).

The previous hand-off in this file (33 suites, 1228 assertions, FUNCTIONAL-REVIEW phases A-R) is
superseded. It is in git history at `81f472d`.
