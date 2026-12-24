# Week U2, lane e: the charges schedule (handoff)

Branch `claude/ubi-u2-e-charges`, cut `0c88bf44` (`product/base`, code identical to `3633ce64`). Tiers 1 to 3 are
built and verified. Tier 4 (the screens, brief item 8) was cut: see §7.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| Masters `CHARGE_SCHEDULE`, `TAX_RATE` | helix-common `charges/ChargeSchedulePolicy.java`; `MasterController.gate()` one line after the validity-rules hook | One static validator for both types, run at submit, bulk and approval and again on every read. Refuses 400 naming the field: an unknown key, a basis's own field missing or another basis's present, money with no currency or below 0, a FLAT amount of 0, `min > max`, slabs not strictly ascending or not ending open, a MARGINAL slab with an amount, a slab or percent rate outside its range, any frequency but ONE_TIME (naming the follow-up), and a `when` failing `DealSelector.closedProblems` or naming anything but `segments` / `facilityTypes`. `active:false` means not in force everywhere. |
| Seed | config `seed/ChargesSeeder.java` `@Order(42)`; `i18n/doc-clause-text-charges-en.json` | Writes only what is absent, and validates each payload first. `TAX_RATE/GST` IN-RBI rate 0.18, `illustrative:true`, `active:false` (inert). `DOC_CLAUSE_TEXT en:charges_schedule` ACTIVE, `illustrative:true`. No CHARGE_SCHEDULE is seeded. |
| Catalogue | `frontend/src/pages/Masters.tsx` after `SYNDICATION_FEE_MASTER` | Two entries, family "Pricing & Funding". |
| Engine | decision `charges/ChargeEngine.java` | Pure `BigDecimal` arithmetic, no model. FLAT, PERCENT_OF_LIMIT, SLAB (WHOLE_AMOUNT, where an amount equal to `upTo` falls in that slab; MARGINAL). Clamped to min / max, HALF_UP to the facility currency's minor units, tax HALF_UP(net × rate). NOT_STATED, never 0 and never converted, for: no facility currency, `CHARGE_CURRENCY_MISMATCH`, `CURRENCY_MINOR_UNITS_NOT_STATED`, `TAX_RATE_NOT_STATED`. |
| Read | decision `charges/ChargesService.java`, `ChargesController.java`: `GET /decision/api/charges/{ref}`, `GET …/{ref}/waivers` | One line per (main-line facility, applying code), carrying the schedule and tax pins (code, version, jurisdiction), the waiver and a sha256 line fingerprint. The deal jurisdiction's record is the one read for its code even when retired (no fall-back to the global record); another jurisdiction's record is never read. Totals are kept per currency (null when any of its lines is NOT_STATED). There is one deal total only as `SINGLE_CURRENCY`; otherwise it is null with `MIXED_CURRENCY` / `NOT_STATED` / `NO_CHARGES` and a warning. Masters are read strictly through the new client `decision.charges.config` (`helix.charges.config-base-url`); an outage is 502 naming config-service. Not `@Transactional`; it writes nothing. |
| Waivers | decision `V99.8.440__u2e_charge_waivers.sql` + twin; `entity/ChargeWaiver`, `repo/ChargeWaiverRepository`; `ProtectedAction.CHARGE_WAIVER_PROPOSE` / `_APPROVE` | Propose: `POST /decision/api/charges/{ref}/waivers`. Decide: `POST …/waivers/{id}/approve|reject`. X-Actor 400, reason 400, a person (403), the hard role, decider ≠ proposer by `ActorIdentity.same`, never the RM of record (read strictly, 502). Every remote read runs before the transaction. `KeyedLock("charge-waiver", "<ref>/<fac>/<code>")` is the transaction's first statement, then the PROPOSED / EXISTS / DECIDED / MOVED checks run. A partial unique index allows one PROPOSED waiver per line on both migration lines. An approved waiver applies only while its fingerprint equals the line's; otherwise it reads STALE. `audit.human` records `CHARGE_WAIVER_PROPOSED` / `_APPROVED` / `_REJECTED`. |
| Proposal section `charges` | `charges/ChargesProposalSection.java`; two hunks in `CreditProposalService` (the `case` line after `provenance`, the block before format resolution) | Fail-soft: an outage reads NOT_STATED with the reason, and the proposal is never refused. No citation is added. It names its read in one plain line. No shipped format lists it. |
| Clause `charges_schedule` | `ClauseTexts` (`charges` requirable, `{{chargesTable}}`), `charges/ChargesClauseTable.java`, `DocGenService.weaveCharges`, `LanguageMasterValidator.chargesClauseRule` | Charges are woven (`vars.put`, so a caller's `charges` is overwritten) ONLY when the resolved clause keys name `charges_schedule`. The document is refused 409 `CHARGES_NOT_STATED` (no line, or NOT_STATED lines, named) or `CHARGE_WAIVER_PENDING` before anything is saved; an outage is 502. Every value in the table goes through `h`. The table quotes the read's amounts and totals and sums nothing itself. Any non-shipped `<lang>:charges_schedule` is 400, and `{{chargesTable}}` / `requires: [charges]` are accepted only in `en:charges_schedule`. |
| Base posture | `config/base-posture/in-force.d/u2-e.json` | Two `ACTION_ROLE` records and `DOC_CLAUSE_TEXT en:charges_schedule`. |
| Suite | `scripts/e2e_charges_schedule.py`, `scripts/fixtures/docgen_golden_charges_en.json`, `run_regression.py` after `e2e_bilingual_documents` | 157 assertions (§4). |
| Inventory | `docs/HTTP-CLIENT-INVENTORY.md` | Regenerated for `decision.charges.config`. |

## 2. Commits

`3638d3e2` masters, validator, gate hook, seeder, authorities, catalogue · `7d7caf5e` engine, read, waivers (V99.8.440 +
twin) · `e97406d9` proposal section · `ced56152` clause, table, letter refusals, seed · `f7fac6aa` base-posture
declaration · `40e63f0c` suite, golden, regression entry, inventory (and a master outage that names config-service) ·
`01b71e8d` review fixes · this handoff. No `product/base` fix commit was named to this lane, so none was merged.

## 3. Migrations

decision-service `V99.8.440__u2e_charge_waivers.sql` on both lines (`db/migration` and `db/migration-postgres`);
`check_migration_parity.py` OK. config needs none. The block's unused numbers, 441–449, are lost.

## 4. Verification

- **Build.** `mvn -DskipTests clean package` (JDK 21, `-Dmaven.compiler.release=21` on the command line only): success.
- **Suite.** `e2e_charges_schedule`: **157 passed, 0 failed** alone on the working stack (about 40 s, including two
  private decision-service boots on OS-assigned ports), and **166 passed, 0 failed** inside the full regression (more
  shipped proposal formats exist there by then, each compared before and after).
- **Full regression** on a FRESH `HELIX_DATA_DIR` after `mvn clean package` and `run-all.sh`, on `01b71e8d`:
  **242 suites, 19,436 assertions passed, 0 failed, 4,506 s**, overall PASS. The reference is 241 / 19,267 / 4,356 s;
  the difference is this suite (166) plus 3. `e2e_smoke` 549 / 0, `e2e_bilingual_documents` 114 / 0 and
  `e2e_arabic_rtl` 83 / 0 passed in that run, unchanged. `e2e_channel_intake_safeguards` passed first time. The report is not
  committed (as for the reference).
- **Frontend.** `npm ci`, `npx tsc --noEmit -p .`, `npx vite build`: success. `ui-contract-lint --strict
  src/pages/Masters.tsx`: 0 violations. Every `npm run *:selftest` (case, work, nomenclature, workbench, lint, screens,
  session, export, i18n, rtl): pass.
  Because `Masters.tsx` changed, with `npm run dev` against the fresh stack after the regression: `browser_smoke.mjs`
  85 passed, 0 failed, 0 non-benign console errors; `ui_contract_sweep.mjs` 2,914 assertions, 0 failed;
  `ui_chains.mjs` 129 passed, 0 failed, 4 skipped.
- **Static guards.** `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`,
  `airgap_check` (22 checks), `gen_http_client_inventory --check`: all pass. The client-name greps over the changed files
  and the commit messages (whole words, case-sensitive) find nothing.
- **Mutation proofs.** Each was applied to the source, the owning service rebuilt and restarted, and the suite run;
  every one was caught by its own check(s):

| # | Mutation (line changed) | Caught by |
|---|---|---|
| 1 | `ChargeEngine`: `if (false && usesMoney(schedule) && …)` (computes across currencies) | 7: CHARGE_CURRENCY_MISMATCH; figures null; currency totals null |
| 2 | `ChargesService.decide`: SoD `ActorIdentity.same(actor, proposer)` → `false` | 6: the proposer may not approve / reject their own waiver |
| 3 | `decide`: fingerprint comparison dropped | 6: approve after the line moved → 409 CHARGE_LINE_MOVED |
| 4 | `DocGenService`: `if (true) weaveCharges` (every template) | 4: the shipped SANCTION_LETTER / FACILITY_AGREEMENT stored variables carry no `charges` |
| 5 | `LanguageMasterValidator`: the non-shipped `charges_schedule` refusal → `if (false)` | 1: `ar:charges_schedule` 400 (both records) |
| 6 | `ChargeEngine`: HALF_EVEN for HALF_UP | 3: ZZ_TIE 100.005 → 100.01; totals; the golden |
| 7 | `resolve`: a retired deal-jurisdiction record no longer shadows the global one | 3: no ZZ_RET line; 7: TAX_RATE_NOT_STATED over a retired IN-RBI tax |
| 8 | `ChargesService`: `!ChargeSchedulePolicy.inForce(…)` → `!true` (active:false read as in force) | 2, 3, 7: twenty checks |
| 9 | `DocGenService`: `vars.putIfAbsent("charges", …)` | 4: a caller's `variables.charges` does not reach the document |
| 10 | `decide`: RM-of-record check → `if (false)` | 6: approve by the RM of record → 403 |
| 11 | `decide`: `!"PROPOSED".equals(…)` in the transaction → `false` | 6: approve / reject a decided waiver → 409 CHARGE_WAIVER_DECIDED; EXISTS |
| 12 | suite: the probe PROPOSAL_FORMAT given `segment: MID_CORPORATE` | 0: the no-format preview resolves STANDARD; 5: the no-format preview byte-identical |
| 13 | read: the latest approved waiver whatever its fingerprint (the review's finding, §5) | 6: the line moved back, the earlier waiver applies |
| 14 | `decide`: `persons.requirePerson` removed | 6: approve by a principal DECLARED SERVICE holding the role → 403 |

  A flaw in the first driver run, stated plainly: it reverted each source file but rebuilt a service only when the
  next mutation of that same service ran. So mutation 4's decision-service build was still running during mutation 5,
  and mutation 5's config-service build during mutations 6–11. Those runs show extra failures from the build left
  over. Each mutation is still caught by its own checks, listed above, apart from those extras. Mutations 12–14 ran
  with a clean rebuild after each one. A clean run afterwards passed 157 / 157.
- **What did not run.** `e2e_base_posture` (U1 a's, not on the cut; the integrator runs it reading `u2-e.json`).
  `check_masters_catalogue.py` and `check_client_content.py` are not on the cut either. PostgreSQL profile:
  `e2e_postgres_profile` was not run for this lane. The twin is checked statically by parity, and the partial unique
  index carries `NULLS FIRST` like `V99.8.271`.

## 5. Independent review

A review workflow over the diff, with three lenses (backend; documents and proposal; test honesty) and one
adversarial verifier per lens:

- **Confirmed, fixed (`01b71e8d`).** The read applied only the latest approved waiver, while propose refused
  `CHARGE_WAIVER_EXISTS` on any approved waiver matching the line. A line moved away and back was then charged in
  full, with no way to waive it. The read now applies the latest approved waiver that matches the line, else shows the
  latest one STALE. Suite case added; mutation 13 proves it.
- **Confirmed, fixed.** Test honesty: the "role 403" approve ran as the proposer (so SoD answered it), and the two
  "person 403" cases used an actor with no role (so the role gate answered them). The suite now seeds
  `charges.rm.two` (RM only) and `charges.service.bot` (declared SERVICE, holding RM and CREDIT_OFFICER), and asserts
  each gate's own message. Mutation 14 proves the person gate.
- **Refuted.** "9A's NOT_STATED / config-service match is not scoped to the section": no other section of the
  proposal emits that pair.
- The documents and proposal lens found nothing.

## 6. Decisions taken (the conservative defaults)

1. Only ONE_TIME frequency is built; every other frequency is refused, naming the follow-up.
2. A percent charge is on the facility's CURRENT deal amount (the origination facility), not the limit tree.
3. Nothing is converted: there is no FX path, and a mixed deal total is null with `MIXED_CURRENCY`.
4. No CHARGE_SCHEDULE is seeded; the GST tax rate is seeded inert (`active:false`), so a fresh stack states no charge.
5. A retired deal-jurisdiction record shadows an in-force global one: no line for that code, or TAX_RATE_NOT_STATED
   for a tax code. The deal's own regulator retired it, so the global record is not assumed to apply.
6. The letter REFUSES when there are no charges (409 `CHARGES_NOT_STATED`) rather than printing "no charges". A
   template that names the clause is asserting charges apply.
7. A `when` narrows by segment and facility type only. Amount bands, schemes, sectors and jurisdictions are refused.
8. There is no tax literal in code. A schedule with no `taxCode` states tax 0.00 (total = net). A tax code with no
   rate in force is NOT_STATED, and a waiver of such a line is refused (`CHARGE_LINE_NOT_STATED`).
9. `charges_schedule` is English only: its table headers are English, and a column never mixes languages.
10. An approved waiver cannot be withdrawn. It stops applying when the line moves (STALE), and a new waiver can then be
    proposed for the line as it now stands.
11. Charges are not pinned at decision time. They are read live and are not part of the price of record.
12. There is no posting to core banking.
13. A stored record that fails its schema makes the whole read 409 `CHARGE_MASTER_INVALID`, rather than silently
    skipping one charge.
14. `chargesTotals` is a second woven variable beside `charges`, so the clause table never sums anything itself.

**Changed outputs that are not byte-identical:** none of the shipped outputs. Every shipped document, letter and
proposal format, including the no-format default, is byte-identical with probe schedules in force (suite §4 and §5).
The only new outputs are the read, the waivers, the probe-only section and the clause.

## 7. What was cut, and what must follow

- **Cut: Tier 4, the screens (brief item 8).** The TAX_RATE and CHARGE_SCHEDULE forms in `config-forms.tsx` (after
  `:213`, slabs as a `type: "list"` with `itemFields`), the `ChargesCard` with `DeterministicBadge` in `PricingLab.tsx`
  after `<RepaymentSimulatorFold dealRef={dealRef} />`, and its client in `api.ts` before the Theme T Sharia comment.
  Until these land, both masters are authored through the generic Master Data editor. The follow-up must run
  `ui-contract-lint --strict`, `browser_smoke.mjs` and `ui_contract_sweep.mjs`.
- **Waiting for U1:**
  - `check_masters_catalogue.py`: `CHARGE_SCHEDULE` goes on its authored-only list (it is not seeded).
  - This lane's seeder writes two types: `TAX_RATE` (`ChargeSchedulePolicy.TAX_TYPE`, through a constant) and
    `DOC_CLAUSE_TEXT`. Confirm the check's static parse finds both.
  - `e2e_base_posture` must read `config/base-posture/in-force.d/u2-e.json`. Reshape the file if U1 a's README
    differs.
  - `ProtectedAction` (U1 f) and `CreditProposalService` (U1 b) hunks sit at this lane's named anchors.
- **Follow-ups (not in U2):** a shipped `PROPOSAL_FORMAT` (or `RENEWAL_CAM`) listing `charges`, and a figures-package
  `cps.charges`; recurring frequencies; effective-dated tax rates; posting charges to core banking; a UI for waivers.

## 8. Open questions for the owner

1. When the deal's own jurisdiction RETIRES a charge or tax rate, should the global record apply again? The shipped
   answer is no: no line, or TAX_RATE_NOT_STATED.
2. With no charge in force, should a letter that names `charges_schedule` print "no charges are payable" instead of
   being refused?
3. Should a percent charge be computed on the sanctioned limit (limit tree) rather than the facility's deal amount?

## 9. Proposed text for the integrator

**CLAUDE.md**, a new bullet after "**Islamic profit-rate pricing is a figure beside the price, never a second price**":

> - **Charges are governed data, computed per facility, and never part of the price** (U2 e, decision `charges/`,
>   V99.8.440). `CHARGE_SCHEDULE` and `TAX_RATE` (helix-common `ChargeSchedulePolicy`, one validator at submit, approval
>   and read; maker-checker; a jurisdiction allowed) hold every amount, rate, slab, clamp and tax code — never a literal
>   in code. `GET /decision/api/charges/{ref}` computes one line per (main-line facility, applying code) with
>   `BigDecimal`, HALF_UP to the facility currency's minor units, pinned to each record's code + version +
>   jurisdiction. The deal jurisdiction's record is read even when retired, so it never falls back to the global one.
>   Nothing is converted: a mismatch, missing minor units or a tax code with no rate in force is NOT_STATED, never 0.
>   Totals are per currency, and the one deal total is only `SINGLE_CURRENCY`. A waiver is two persons (proposer ≠
>   approver, never the RM of record), applies only while its line fingerprint holds (else STALE), and takes
>   `KeyedLock("charge-waiver", "<ref>/<fac>/<code>")` first. The proposal section `charges` is fail-soft. The clause
>   `charges_schedule` (English only) is woven only when a template names it, refusing `CHARGES_NOT_STATED` /
>   `CHARGE_WAIVER_PENDING` before anything is saved, so every other document is byte-identical. Nothing here writes a
>   price, rating, capital, routing or status (`e2e_charges_schedule`).

**docs/DEPLOYMENT-HA-DR.md §4**, a KeyedLock row:

> | `charge-waiver` | `<ref>/<facilityRef>/<chargeCode>` | decision `ChargesService.propose` / `decide` | one PROPOSED waiver per charge line (also the partial unique index `ux_charge_waiver_proposed` on both lines); PENDING / EXISTS / DECIDED / MOVED decided after the key | `e2e_charges_schedule` §6 |

**requireGlobal:** none. Both `CHARGE_SCHEDULE` and `TAX_RATE` may carry a jurisdiction (common brief, "Global-only
masters").
