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
8. There is no tax literal in code. *(Changed in Round 2, e-correctness-1.)* Every schedule states `taxCode`: a
   TAX_RATE code, or the literal `EXEMPT` (tax 0.00, `taxBasis: EXEMPT`, printed "(exempt)"). A record without one is
   refused 400 at submit / bulk and 409 at approval; a stored one fails the read-time re-validation (409
   `CHARGE_MASTER_INVALID`) before any line is computed, never read as 0. *(Corrected in Round 3.)* The line-level
   `TAX_CODE_NOT_STATED` branch is defence in depth only, not reachable today.
   A tax code with no rate in force is NOT_STATED, and a waiver of such a line is refused (`CHARGE_LINE_NOT_STATED`).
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
  Until these land, a CHARGE_SCHEDULE or TAX_RATE record can be authored on screen ONLY through the Master Data
  editor's **Advanced · raw JSON** tab (through the API, the bulk upsert runs the same validator): the inferred form's
  "+ Add field" offers Text / Number / Yes-No / List-of-text only, so it cannot enter `when` (an object) or `slabs` (a
  list of objects). Tier 4 is not built in Round 2 (owner decision on e-ui-1). The follow-up must run
  `ui-contract-lint --strict`, `browser_smoke.mjs` and `ui_contract_sweep.mjs`.
- **Waiting for U1:**
  - `check_masters_catalogue.py`: `CHARGE_SCHEDULE` goes on its authored-only list (it is not seeded).
  - This lane's seeder writes two types: `TAX_RATE` (`ChargeSchedulePolicy.TAX_TYPE`, through a constant) and
    `DOC_CLAUSE_TEXT`. Confirm the check's static parse finds both.
  - `e2e_base_posture` must read `config/base-posture/in-force.d/u2-e.json`. *(Done in Round 2: the file is now the
    `helix.base-posture/1` contract, validated with U1's own loader.)*
  - `ProtectedAction` (U1 f) and `CreditProposalService` (U1 b) hunks sit at this lane's named anchors.
- **Follow-ups (not in U2):** a shipped `PROPOSAL_FORMAT` (or `RENEWAL_CAM`) listing `charges`, and a figures-package
  `cps.charges`; recurring frequencies; effective-dated tax rates; posting charges to core banking; a UI for waivers.
- **A clause removed after generate keeps the charges guard** *(recorded in Round 3; no code change)*. A document
  generated with charges keeps its `chargesFingerprint` after its `charges_schedule` clause is removed by clause
  surgery (`DocGenService.removeClause`, `:618`, changes the clauses, order and html only), so `carriesCharges`
  (`:145`, a fingerprint OR the clause named) still holds and its confirm is still guarded: 409
  `CHARGE_WAIVER_PENDING` while a waiver of its lines awaits a decision, 409 `CHARGES_MOVED` once the charges differ
  from the ones it was generated on. This is conservative by design: the document was generated on those charges, and
  its stored variables still carry `charges` / `chargesTotals` (`weaveCharges`, `:108`; `removeClause` leaves the
  variables and the fingerprint as they were). To confirm the document without charges, generate it again from a
  template that does not name the clause.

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

## Round 2 — integration review (U2)

Review `review-e.json` (9 findings, 1 missed, 3 open questions), fixed on branch `u2fx-e` on top of the lane head. The
owner's decisions are applied as given; where they differ from the reviewer's fix (e-correctness-1, e-design-1,
e-ui-1) the owner's decision is the one built. Everything is uncommitted: the integrator commits.

### Findings

| id | what changed (file:line) or why not |
|---|---|
| e-integration-1 | `config/base-posture/in-force.d/u2-e.json` is now `{"contract":"helix.base-posture/1","lane":"u2-e","inForce":[…]}` with three `master` entries, each with a reason: `ACTION_ROLE/charge-waiver-propose`, `ACTION_ROLE/charge-waiver-approve`, `DOC_CLAUSE_TEXT/en:charges_schedule`. `TAX_RATE/GST@IN-RBI` is NOT declared: U1's loader classes it ILLUSTRATIVE (`active:false` + `illustrative:true`), and the file's `note` says why. Validated by importing U1's `scripts/e2e_base_posture.py` read-only (`doc_problems` → no problem, every entry matches its class, `load_declarations` over a scratch copy → 3 declarations, no problem). |
| e-missed-1 (medium) | The document confirm re-runs the charges guards. `GeneratedDocument.chargesFingerprint` (entity `:126`, column `charges_fingerprint`, NULL and absent from the JSON on every other document) is stored at generate (`DocGenService.java:310`, `:384`): `weaveCharges` (`:108`) now reads `ChargesService.snapshot` (`ChargesService.java:543`) and returns its `documentFingerprint` (`:584`, sha256 of `charges-document/1` + per line: facility, code, line fingerprint, label, currency, status, gross, waiver id / state / amount, net, tax basis, tax, total). `confirm` (`DocGenService.java:716`) is no longer `@Transactional`: it reads the charges BEFORE its write transaction (only for a DRAFT the actor did not generate that carries charges — a refused confirm is refused as before, 404 / 409 / 403), then `confirmLocked` (`:729`) takes the document key and every line's `charge-waiver` key in ONE `lockAll` (`:740`), re-reads the deal's waivers under it (`ChargesService.waiversNow`, `:565`) and calls `requireChargesUnchanged` (`:149`, from `:755`, after the SoD and bilingual checks). Rule (`carriesCharges`, `:145`): it applies to a document holding a fingerprint OR naming `charges_schedule` now; 409 `CHARGE_WAIVER_PENDING` when a waiver of its lines awaits a decision now; 409 `CHARGES_MOVED` (one sentence, "generate it again") when the fingerprint differs from the charges now; a document naming `charges_schedule` with NO fingerprint (a clause added by hand, or one generated before V99.8.441) is 409 `CHARGES_MOVED` too ("no record of the charges it was generated on"); a waiver decided between the read and the lock is 409 `CHARGES_MOVED` ("confirm it again"). Every other document takes exactly the old path, with no charges read. Migration `V99.8.441__u2e_document_charges_fingerprint.sql` on both lines (SQLite `varchar(64)`, PostgreSQL `text`, nullable, ADD COLUMN only). Suite §6c (`e2e_charges_schedule.py:412`): unchanged → 200; waiver proposed after generate → 409 PENDING naming it, still DRAFT; the waiver approved → 409 CHARGES_MOVED (one sentence), still DRAFT; regenerated → new fingerprint, 200; a FACILITY_AGREEMENT carries no fingerprint and confirms 200; a FACILITY_AGREEMENT with a hand-added `charges_schedule` clause → 409 CHARGES_MOVED. |
| e-testhonesty-1 | The figures-of-record snapshot now runs on every deal a waiver was proposed or decided on. deal B (unrated, unbooked by design, `figures(..., booked=False)`): `fb_0` at the start of §6 (`:756`), compared before each facility-amount PATCH and after the confirm cases and §7's refused waiver, in three windows split at the two PATCHes (which move the facilities by design). The decided, booked deal S: §8 (`section_waivers_on_decided`, `:466`, called at `:961`) puts two waivable TERM_LOAN probes in force, reads its RM of record (`rmId`) and checks it is not the approver, proposes as `rm.user`, approves as `credit.officer`, rejects a second as `credit.head`, sees the waiver APPLIED, and only then compares `figures(deal_s)` with section 0's. |
| e-correctness-1 | Owner's rule, not the reviewer's `taxExempt` flag. `taxCode` is required on every schedule: a TAX_RATE code or the literal `EXEMPT` (`ChargeSchedulePolicy.java:61`, `:266`; lower-case is 400 `:271`; a TAX_RATE keyed `EXEMPT` is 400 "reserved", `:141`). `ChargesService.line` (`:160`–`:232`): EXEMPT → tax 0.00, `taxBasis: EXEMPT`, tax pin `EXEMPT`, no TAX_RATE read; a code with a rate in force → `TAX_RATE`; no rate in force → `NOT_STATED` (`TAX_RATE_NOT_STATED`). A stored schedule with no taxCode fails the read-time re-validation in `resolve()` (`:653`, 409 `CHARGE_MASTER_INVALID`) before `line` is reached, never 0; the line-level `TAX_CODE_NOT_STATED` branch (`:199`–`:206`: NOT_STATED, tax and total null) is defence in depth only, not reachable today *(corrected in Round 3)*. The line view states `taxCode` (`:326`) and `taxBasis` (`:344`). The clause table and the proposal print "INR 0.00 (exempt)" (`ChargesClauseTable.java:38`, `:58`; `ChargesProposalSection.java:62`). No seed changed (no CHARGE_SCHEDULE ships; GST is a TAX_RATE). Fixture: the five exempt Tax cells of `docgen_golden_charges_en.json` hand-edited to `INR 0.00 (exempt)` (html and clause text, nothing else). Suite: helpers default `taxCode: "EXEMPT"`; §1 cases (no taxCode, lower-case `exempt`, TAX_RATE keyed EXEMPT); §3 asserts every line's taxBasis / taxCode / taxRate; §4 asserts the five "(exempt)" cells. |
| e-design-1 | Owner's rule: a money-bearing schedule states its currency. `ChargeSchedulePolicy.java:229` makes every SLAB money-bearing (a rate-only SLAB used to pass with no currency); FLAT and min / max already were; the message is `:251`. 400 at submit / bulk, 409 at approval (e-correctness-2 row). The engine's mismatch reason is now "CHARGE_CURRENCY_MISMATCH: schedule in INR, facility in USD; nothing is converted" (`ChargeEngine.java:60`; "no currency" when the schedule states none), and `usesMoney` (`:87`) counts SLAB. Suite §1: a SLAB with no currency and a percent with `min` and no currency are 400; §7 asserts the exact reason. Neither `when.currencies` nor a `notApplied` list was built (no new feature). |
| e-ui-1 | Owner's decision: tier 4 not built. §7 above now says that, until it lands, these records are authored on screen only through the Master Data editor's Advanced · raw JSON tab (the bulk upsert through the API), and why. |
| e-correctness-2 | `ChargeSchedulePolicy.minorUnits` (`:112`, `java.util.Currency`, null when unknown) and the scale check `:258`: `amount`, `min`, `max` and every `slabs[i].amount` with more decimal places than the record currency's minor units is refused ("has more decimal places than INR allows (2)"); `upTo` is a facility-amount bound, not a charge, and is not checked. It runs wherever the validator runs: submit, bulk, `resolve()` at read, and approval, where `validateAtApproval` (`:100`, called from `MasterController.java:242` before `gate()`) turns a failure into 409 `CHARGE_MASTER_INVALID` (400 at submit). Suite §1: FLAT 1499.999, `min` 7500.001, a slab amount 10.005 (INR) and a JPY 1000.5 are 400. *(Recorded in Round 3.)* helix-common had no minor-units table, so `ChargeSchedulePolicy.minorUnits` was added beside decision-service's `RepaymentScheduleEngine.minorUnits` (`RepaymentScheduleEngine.java:68`). Both read the JDK's ISO 4217 table (`java.util.Currency.getDefaultFractionDigits`) and agree today on every currency it states; they differ only in how a currency it does not state is answered (the policy returns null, so the validator skips the scale check; the engine throws 409 `CURRENCY_MINOR_UNITS_NOT_STATED`, which `ChargeEngine.gross` (`ChargeEngine.java:52`) turns into a NOT_STATED line). Aligning them (one delegating to the other) is a follow-up, NOT done now, because `RepaymentScheduleEngine` is the servicing schedule of record. |
| e-display-1 | `ChargesService.displayAmount` (`:611`): a waiver amount is shown at its currency's minor units (`2500.00`), falling back to the plain amount only when the minor units are not stated; used by the line's waiver (`:221`), the waiver list (`:520`) and the proposal audit text (`:436`). `fingerprint()` is unchanged, so stored line fingerprints stay valid. Suite §6 asserts `"2500.00"` on the line and the list. |
| e-testhonesty-2 | Suite 9A: the read, the waiver proposal and the letter's 502 each assert the message names `config-service` and the `CHARGE_SCHEDULE` master (`:1051` onward). |
| e-deadcode-1 | Made reachable honestly: `ChargesService.java:160` passes a facility amount of 0 or less (the envelope's primitive `double` reads an absent amount as 0) to the engine as null, so `ChargeEngine.java:47` is `FACILITY_AMOUNT_NOT_STATED` with a stated reason. The clause's second variant stays, documented in its `_about` as RESERVED for open question 2 (the clause validator requires a last variant that requires nothing). No suite case: origination refuses a facility amount that is not positive, so it cannot be planted through the API. |

### Open questions: the defaults applied

1. **Retired deal-jurisdiction record, fall back to global?** Default applied (conservative, no new feature): no
   fallback. The seeded GST label now says it shadows any global GST for IN-RBI deals while it is not in force
   (`ChargesSeeder.java:62`–`:65`; an already delivered record is not re-seeded, so this is the label on a fresh store).
2. **No charge in force: print "no charges are payable"?** Default applied: keep refusing 409 `CHARGES_NOT_STATED`.
   The clause's second variant is documented as reserved (`doc-clause-text-charges-en.json` `_about`).
3. **Percent of the deal amount or of the limit tree?** Default applied: the facility's current deal amount, now stated
   on every percent / slab line (`amountBasis: FACILITY_DEAL_AMOUNT`, `ChargesService.java:320`) and in the read's
   note (`:305`). **Follow-up:** rename the basis `PERCENT_OF_LIMIT` → `PERCENT_OF_FACILITY_AMOUNT` before any bank
   authors records with the old name (a vocabulary change with a migration of authored records; not done here).

### Proposed text (CLAUDE.md is NOT edited; this replaces §9's bullet)

> - **Charges are governed data, computed per facility, and never part of the price** (U2 e, decision `charges/`,
>   V99.8.440 / V99.8.441). `CHARGE_SCHEDULE` and `TAX_RATE` (helix-common `ChargeSchedulePolicy`, one validator at
>   submit, bulk, approval (409 `CHARGE_MASTER_INVALID`) and read; maker-checker; a jurisdiction allowed) hold every
>   amount, rate, slab, clamp and tax code — never a literal in code. Every schedule states `taxCode`, a TAX_RATE code
>   or `EXEMPT` (tax 0, `taxBasis: EXEMPT`); a stored schedule without one fails the read-time re-validation (409
>   `CHARGE_MASTER_INVALID`) before any line is computed, never read as 0 (the line-level `TAX_CODE_NOT_STATED` is
>   defence in depth only). A FLAT / SLAB / min / max schedule states its currency, and no money value has more
>   decimals than its minor units. `GET /decision/api/charges/{ref}` computes one line per (main-line facility,
>   applying code) with `BigDecimal`, HALF_UP to the facility currency's minor units, on the facility's current deal
>   amount (`amountBasis`), pinned to each record's code + version + jurisdiction. The deal jurisdiction's record is
>   read even when retired, so it never falls back to the global one. Nothing is converted: a mismatch ("schedule in
>   X, facility in Y"), missing minor units or a tax code with no rate in force is NOT_STATED. Totals are per
>   currency; the one deal total is only `SINGLE_CURRENCY`. A waiver is two persons (proposer ≠ approver, never the RM
>   of record), applies only while its line fingerprint holds (else STALE), and takes
>   `KeyedLock("charge-waiver", "<ref>/<fac>/<code>")` first. The clause `charges_schedule` (English only) is woven
>   only when a template names it, refusing `CHARGES_NOT_STATED` / `CHARGE_WAIVER_PENDING` before anything is saved,
>   and the document stores the charges' fingerprint; its confirm reads the charges first, then locks the document and
>   every line's waiver key in one `lockAll` and refuses `CHARGE_WAIVER_PENDING` / `CHARGES_MOVED` (a document naming
>   the clause with no fingerprint too). Every other document is byte-identical and confirms as before. Nothing here
>   writes a price, rating, capital, routing or status (`e2e_charges_schedule`).

**docs/DEPLOYMENT-HA-DR.md §4** (replaces §9's row, and amends the `generated-document` row):

> | `charge-waiver` | `<ref>/<facilityRef>/<chargeCode>` | decision `ChargesService.propose` / `decide`; `DocGenService.confirm` of a document carrying charges (in one `lockAll` with `generated-document`) | one PROPOSED waiver per charge line (also the partial unique index `ux_charge_waiver_proposed` on both lines); PENDING / EXISTS / DECIDED / MOVED decided after the key; a confirm never lands across a waiver act of its lines | `e2e_charges_schedule` §6 / §6c |
>
> `generated-document` / `<docId>`: `DocGenService.confirm` now takes it through `lockAll` (namespace registered as
> `DocGenService.DOC_LOCK`), together with the charge lines' `charge-waiver` keys when the document carries charges.
> The charges' remote reads (origination envelope, config masters) run before the transaction; a master or facility
> moving between that read and the commit is not locked (a remote owner), and is caught at the next confirm.

### Compiled and run

- `cd /home/user/CPS-LOS-u2fx-e && nice -n 10 timeout 1800 flock …/mvn.lock mvn -B -q -o -Dmaven.compiler.release=21
  -DskipTests clean package -pl helix-common,config-service,decision-service -am` — PASS (twice; the second after
  the last source change). The deployed decision-service jar's helix-common carries `ChargeSchedulePolicy.TAX_EXEMPT`,
  `validateAtApproval` and `minorUnits` (javap, the CLAUDE.md recipe).
- Offline, no stack (jshell over the built jar's classes): every new validator refusal fires with the suite's needle
  (no taxCode, lower-case `exempt`, `EXEMPT` as a TAX_RATE key, INR / JPY scale, a SLAB amount, a SLAB and a
  percent-with-min with no currency), `validateAtApproval` is 409 `CHARGE_MASTER_INVALID` and passes other types;
  `ChargeEngine.gross` gives `FACILITY_AMOUNT_NOT_STATED` for a null amount and the new mismatch reason (also for a
  SLAB with no currency); `displayAmount` gives `2500.00` / `3.000` (BHD) / the plain amount for XXX;
  `documentFingerprint` ignores `pendingWaiverId` and moves with an applied waiver.
- `python3 scripts/check_migration_parity.py` — OK. `python3 scripts/check_http_client_timeouts.py` — OK.
  `python3 scripts/gen_http_client_inventory.py --check` — up to date (no client added).
- `py_compile` of `scripts/e2e_charges_schedule.py` and an `ast` parse of `scripts/run_regression.py` — OK; the
  three JSON files changed parse. U1's base-posture loader accepts `u2-e.json` (above).
- NOT run (no stack, by the rules): `e2e_charges_schedule`, `e2e_bilingual_documents`, `e2e_base_posture`,
  `e2e_postgres_profile`, any browser suite. The golden fixture was hand-edited, not re-captured.

### What the integrator must do

1. Build with `clean` (helix-common changed). Merge the shared files at their anchors: `MasterController.approve`
   (the `validateAtApproval` line before `gate()`), `GeneratedDocument` (the field after `languageNote`),
   `DocGenService` (setters, `weaveCharges`, `generateInternal`, `confirm`).
2. Flyway: decision `V99.8.441` sorts below u2f's `V99.8.450`, like `V99.8.440`; merge both before booting any data
   dir that applied 450, or start fresh. Re-run `check_migration_parity.py` on the merged tree.
3. Run on a FRESH `HELIX_DATA_DIR`: a store from the old suite holds ZZ_ schedules with no `taxCode`, which the read now
   refuses 409 (section 0 re-versions ZZ_ probes, but nothing else). Then run `e2e_charges_schedule` (if the golden
   differs, re-capture with `--capture-golden` and compare the diff: only the five "(exempt)" cells may move),
   `e2e_bilingual_documents`, `e2e_base_posture`, `e2e_smoke`; and `e2e_postgres_profile` for the confirm `lockAll`.
4. Carry the proposed CLAUDE.md bullet and HA-DR §4 rows above; add `CHARGE_SCHEDULE` to U1's
   `check_masters_catalogue.py` authored-only list (not in this tree).
5. The 409 at approval (`validateAtApproval`) cannot be reached through the API, because submit runs the same
   validator; it guards a record stored before a rule tightened.

## Round 3 — verifier residuals (U2)

The round-2 verifier closed every finding and left four nits. All are applied on branch `u2fx-e` on top of the round-2
commit, uncommitted (the integrator commits). No refusal, gate or shipped default changed, and no assertion was weakened (four relabelled, three premise checks added).

| item | what was done (file:line) |
|---|---|
| 1. `TAX_CODE_NOT_STATED` is defence in depth only | Fixed. Comment at the branch, `ChargesService.java:200`–`:203` (the branch is `:199`–`:206`): a stored schedule without `taxCode` fails `resolve()`'s read-time re-validation (`:653`, 409 `CHARGE_MASTER_INVALID`) before `line` is reached; the branch is not reachable today and still answers NOT_STATED, never 0. Docs corrected to say exactly that: §6 item 8 (`:112`–`:117`), the e-correctness-1 row (`:206`) and the proposed CLAUDE.md bullet (`:228`; its taxCode sentence `:231`–`:234`). The round-2 `ChargesService` line references after `:199` moved by +2 with the comment and are updated in the round-2 rows. |
| 2. deal B's figures checks relabelled, absence pinned | Fixed in `scripts/e2e_charges_schedule.py`. `B_FIGURES` (`:284`) is the one label of the four checks (`:841`, `:877`, `:898`, `:947`): "deal B's facilities, limit nodes and application status (its risk / exposure / ECL / decision reads stay absent: no rating, capital or pricing on the risk read, 404 on the exposure, ECL and decision reads, before and after)". `figures()` now records the decision read's HTTP status (`decisionRead`, `:276`; the same on both sides of every comparison, deal S's included). `b_absent()` (`:289`) checks the premise, and it is asserted on `fb_0` (`:757`) and again at each later window's start, `fb_1` (`:848`) and `fb_2` (`:882`): a waiver that created a rating, capital, a price, an exposure, an ECL run or a decision reads as a change, never as two equal absences or two equal outages. **One deviation from the item's wording:** the risk read of an unrated deal is NOT 404. `GET /risk/api/risk/{ref}` (`RiskController.java:155`, `RiskService.summary` `:1274`) answers 200 with `rating`, `capital` and `pricing` null, so that is what is asserted; asserting a 404 would fail on a correct stack. The exposure (`PortfolioService.java:155`), ECL (`:243`) and decision (`DecisionService.java:2171`) reads are 404, as asserted. `b_absent` was exercised offline on synthetic snapshots (absent: no problem; rated, booked, decided and an outage: each named). |
| 3. two minor-units helpers | Recorded as a follow-up in the e-correctness-2 row (`:209`): helix-common had no minor-units table, so `ChargeSchedulePolicy.minorUnits` was added beside `RepaymentScheduleEngine.minorUnits` (`RepaymentScheduleEngine.java:68`); both read the JDK's ISO 4217 table and agree today (they differ only in how an unstated currency is answered: null vs 409). Not aligned now because `RepaymentScheduleEngine` is the servicing schedule of record. |
| 4. a removed `charges_schedule` clause keeps the guard | Recorded in §7 (`:150`): the fingerprint survives `removeClause`, so the confirm is still guarded (`CHARGE_WAIVER_PENDING` / `CHARGES_MOVED`); conservative by design; regenerate without the clause. No code change. |

### Compiled and checked

- `cd /home/user/CPS-LOS-u2fx-e && nice -n 19 timeout 1800 flock …/mvn.lock mvn -B -q -o -Dmaven.compiler.release=21
  -DskipTests -pl decision-service -am compile` — PASS (exit 0; only a comment changed in Java).
- `py_compile` of `scripts/e2e_charges_schedule.py` (pycache prefix in the scratchpad, none left in the tree) — OK.
- `check_migration_parity.py` — OK; `check_http_client_timeouts.py` — OK; `gen_http_client_inventory.py --check` — up
  to date. No migration, client or JSON changed.
- NOT run (no stack, by the rules): `e2e_charges_schedule` and every other suite. The new premise checks are first
  exercised by the integrator's run on a fresh `HELIX_DATA_DIR`.
