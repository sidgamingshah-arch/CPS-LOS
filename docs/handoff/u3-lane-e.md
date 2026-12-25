# Week U3, lane e: India adapters I — provider wire mappings (handoff)

Branch `claude/ubi-u3-e-india-adapters`, cut `669c599a` (`product/base`). Tiers 1 to 4 are built and verified. Nothing
was cut (§7). No fix commit was named to this lane, so none was merged.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| The closed catalogue | helix-common `ingest/wire/`: `WireMapping`, `WireRequest`, `WireAnswerContext`, `WireFields`, `SyntheticWire`, `ExternalDataWires` | A wire mapping is code. It has a code, one D3 domain, an adapter version, a wire version, `synthetic`, `sends` (the identifiers it may put on the wire) and `requiresOneOf`. `request(WireRequest)` builds the provider's bytes. `toCanonical(wire, ctx)` returns the full `helix.external-data.response/1` map. `ExternalDataWires.CATALOGUE` is static, ordered and unmodifiable, and is checked when the class loads (code shape, no duplicate, a D3 domain other than AA, `sends` within the domain's identifiers, `requiresOneOf` ⊆ `sends`, versions stated): a bad entry fails the class, never a call. `problem(code, domain)` is the ONE rule the validator, the views and the hub ask. `translate` turns any runtime failure into `InvalidResponse` naming the mapping, never a value. `WireFields` reads text, closed code tables, Y/N flags, strict dates, months, verbatim amounts, whole numbers and currencies; every refusal names `<mapping>` + a field path only. |
| Four SYNTHETIC mappings | `SyntheticRegistryWire` (MCA), `SyntheticCommercialBureauWire` (CIBIL), `SyntheticCrilcWire` (CRILC), `SyntheticGstReturnsWire` (GSTN), on `SyntheticWire` | An invented envelope `{hdr{ver, msgId, ts}, qry{…}}` → `{hdr, res{cd, ref, asOn}, body}`. `cd` 00 FOUND, 04 NO_RECORD, anything else unusable; `res.ref` and `res.asOn` (dd-MM-yyyy) required; `hdr.msgId` must be this request's; `body.unit` absent or 1. Each emits exactly the `data` vocabulary its canonical connector reads (`CounterpartyDomainConnectors.Mca` / `Cibil` / `Crilc`, `FinancialDataConnectors.Gstn`). No real field name, host or licence. |
| Provider selection | config `ExternalDataMasterValidator` (one block after the path rule); counterparty `ExternalDataRegistry` (`Provider.wireMapping`, `view()`), `ExternalDataViews` (one blocker line) | `EXTERNAL_DATA_PROVIDER.payload.wireMapping` is optional. When the key is present: a non-text, blank, padded or null value, an unknown code, another domain's code, or any code on AA is 400 at submit and approval, naming the codes shipped for the domain. At read time a stored record naming an unshipped code stays listed, not callable, with the blocker "wire mapping … is not one this release ships". |
| Catalogue read | `ExternalDataController` `GET /counterparty/api/external-data/wire-mappings`, after `domains()` | `ExternalDataWires.describe()`. |
| Hub hunks | `ExternalDataHub.java` H1–H4 (anchors in §5) | H1: before `String endpoint = p.endpoint(domain);` — the re-check (409 `EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN`, outcome NOT_APPROVED, unmetered) and the mapping's own identifiers (409 `EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE`, unmetered, keys named, never values). H2: the first statement of `requestBody` builds the minimised wire request (only `sends()`, and `SyntheticWire.request` filters again). H3: one line after `raw = json.readValue(ans.body(), MAP);` translates, strictly after `storeEvidence`. H4: the `Attempt` constructor stamps `wireMapping` (`<code>@<version>`, the bare code when unknown); the landed record copies it; `callView` / `recordView` / `provenance` / the `EXTERNAL_DATA_FETCHED` and landing audit details carry it only when non-null. |
| Columns | counterparty `V109.500__u3e_external_data_wire_mapping.sql` + PostgreSQL twin; `ExternalDataCall.wireMapping`, `ExternalDataRecord.wireMapping` | `wire_mapping varchar(80)` (`text` on PostgreSQL), nullable, no default. |
| Reference seeds | config `seed/ExternalDataWireSeeder.java` `@Order(48)` | `REF_MCA_WIRE`, `REF_BUREAU_WIRE`, `REF_CRILC_WIRE`, `REF_GSTN_WIRE`: global, `approved:false`, `baseUrl ""`, `host ""`, no licence, `illustrative:true`, each validated by the injected validator before `seedIfAbsent`. No routing. |
| Overlay | `config/overlays/india-wire-reference/manifest.json` | `helix.overlay/1`, stage `uat`, `illustrative:true`: four `master-patch` `list-add` `/order` steps on `EXTERNAL_DATA_ROUTING/<D>` and one `master-approve`. `apply_overlay.py --validate`: valid (5 steps). |
| Stub + shapes | `scripts/external_data_stub.py` (two hunks: `WIRE = {}` after `EXTRA = {}`; a `/wire/<shape>` branch before the v1 path rule, recording the raw request text); `scripts/external_data_wire_shapes.py` (new) | Fixed, subject-independent fixtures (Lender A / Lender B), the canonical twin of each shape, hand-written expected canonical data, and the modes `ok`, `no_record`, `notfound`, `wire_error`, `unknown_code`, `wire_v2`, `wrong_request`, `unit_scaled`, `bad_date`, `no_ref`, `eicar`, each planting a searchable value. `sample()` and the existing modes are untouched. |
| Screens (Tier 4) | `api.ts` `wireMappings` after `usage`; `DataConnectors.tsx` a "Wire mapping" column after `domainLabel` and a read-only "Wire mappings" fold; `ExternalDataPanel.tsx` one `KeyValue` item after "Evidence" | The column reads the code or "Canonical contract" (its export / filter value too). The fold lists the catalogue with a neutral `StatusChip` SYNTHETIC and "Synthetic reference shapes — not a licensed provider"; no DeterministicBadge. The record line appears only when the record states a mapping. |
| Suite | `scripts/e2e_india_adapters_1.py`, `run_regression.py` after `e2e_data_sources_config` | 174 assertions over 16 sections (§4). |
| Docs | `docs/INTEGRATIONS.md` `#### 2d-W` before `### 2e.` | Code vs configuration, the four mappings, the envelope, how a bank adds a real one, the refusals, provenance, the seeds and the overlay. |

## 2. Commits

`15e43497` the catalogue, provider selection, hub hunks, V109.500, stub shapes · `03c03d3` reference seeds, overlay,
suite draft · `cf7703c` the suite green and registered · `e6bdda8` INTEGRATIONS §2d-W · `e8e8050` screens ·
`86f8c18` review fixes (§5) · this handoff.

## 3. Migrations

counterparty-service `V109.500__u3e_external_data_wire_mapping.sql` on both lines (`db/migration`,
`db/migration-postgres`); `check_migration_parity.py` OK. No other service. The block's unused numbers,
`V109.501`–`V109.509`, are lost. Lane d's `V109.490` / `V109.491` sort below `V109.500`: the integrator merges lane d
first and runs the merged regression on a fresh data directory (common brief, "Migration blocks").

## 4. Verification

- **Build.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package` (the flag on the command line only): success.
- **Suite.** `e2e_india_adapters_1`: 173 / 0 alone before the review, **174 passed, 0 failed** inside the full
  regression (after the review fixes, 95 s). Its own private config + counterparty + origination + decision stack on
  OS-assigned ports, the DATA egress boot list `127.0.0.1` only, no consentHandle ever sent. Sections: 1 catalogue;
  2 validator (400s, maker-checker, nothing left pending); 3 reference seeds (409 NOT_APPROVED, nothing sent, the row
  stating the mapping; seeded routing unchanged; the overlay validates); 4 an unlisted host EGRESS_REFUSED; 5
  minimisation (only the envelope and the declared keys; no other identifier, name, reference, country or licence in
  the bytes; the request sha the stub's; SUBJECT_INCOMPLETE on a widened domain); 6 equivalence with the canonical
  twin and the hand-written values; 7 a wire no-hit NO_RECORD, a 404 REJECTED and the chain stopped; 8 every unusable
  200 INVALID_RESPONSE, metered, naming path + mapping, never the planted value or a fixture value, falling back; 9 a
  quarantined answer lands nothing; 10 replay DUPLICATE on `XDATA/MCA/<provider>/<res.ref>`; 11 GSTN through
  origination (yyyy-MM, the wire evidence sha, spread / locks / status byte-identical, locks read 200); 12 the
  read-time re-check of a stored unshipped code; 13 canonical providers byte-identical; 14 nothing of record moves;
  15 config down refuses an APPROVED, connected mapped provider 502 with nothing sent (after a live control); 16 rows
  present (§16 below).
- **Full regression** on a FRESH `HELIX_DATA_DIR`, after `clean package` and `run-all.sh`, seeders settled, on
  `86f8c18`: **257 suites, 20,813 assertions passed, 0 failed, 5,654 s**, overall PASS. The reference is 256 / 20,639
  / 0; the difference is exactly this suite's 174. `e2e_base_posture --live` on the untouched stack first: 31 / 0 (the
  reference seeds are unapproved, so no in-force declaration). In the run: `e2e_smoke` 549 / 0, `e2e_connector_hub`
  98 / 0, `e2e_data_sources_config` 81 / 0, `e2e_bahrain_pack` 52 / 0, `e2e_postgres_profile` 142 / 0,
  `e2e_channel_intake_safeguards` 83 / 0 first time. The report is not committed.
- **Frontend.** `npm ci`, `npx tsc --noEmit -p .`, `npx vite build`: success. `ui-contract-lint --strict` over every
  file: 0 violations. Every `npm run *:selftest` (case, work, nomenclature, workbench, lint, screens, session, export,
  i18n, rtl): pass. Browser suites,
  with `npm run dev` against a fresh `run-all.sh` stack (`contract_fixtures.mjs` first): `browser_smoke.mjs` 47
  passed, 0 failed, 0 non-benign console errors; `ui_contract_sweep.mjs` 2,945 assertions, 0 failed; `ui_chains.mjs`
  78 passed, 16 failed, 39 skipped (10 failed on the first run). The 16 are all on screens this lane does not touch
  (Customer-360, Exposures drills, Decision Cockpit, CAD, My Workspace task links) and are pre-existing: the CUT's
  frontend (`669c599a`, its own Vite on another port, the same stack) fails the IDENTICAL 16. They depend on book data a
  fixtures-only stack does not hold.
- **Static guards.** `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`,
  `check_masters_catalogue` (95 seeded types), `airgap_check` (23 checks), `gen_http_client_inventory --check`,
  `check_client_content` (hard; 0 hits, before every push): all pass. Commit messages name no client.
- **Mutation proofs**, each applied in a throwaway worktree, the named modules rebuilt (`clean package`), the suite run on
  its private stack, then reverted; a clean rebuild after the last. Every one was caught by its own check(s):

| # | Mutation (line changed) | Caught by (suite result) |
|---|---|---|
| 1 | hub H2 + `SyntheticWire.request`: send the whole subject | 5: qry is exactly the declared keys; no other identifier / name / reference / country in the bytes (166 / 8) |
| 2 | hub `reserve`: `requestSha256` over another value than the sent bytes | 5: the row's sha is the sha of the bytes the stub received, all four domains (170 / 4) |
| 3 | hub: the `EVIDENCE_QUARANTINED` return skipped (the EICAR answer is not valid JSON, so it becomes INVALID_RESPONSE "not readable JSON"; nothing can land) | caught by 9's outcome labels: the row and the answer are not EVIDENCE_QUARANTINED (172 / 2). 9's "nothing lands" sub-check is defence in depth: with this fixture nothing could land either way (corrected in round 2) |
| 4 | `SyntheticWire`: an unknown `res.cd` read as FOUND | 8 `wire_error`: INVALID_RESPONSE, names res.cd, falls back (171 / 3) |
| 5 | hub: a 404 read as a 200 answer (`ans.status() != 200 && ans.status() != 404`, the mutation actually run) | 7: HTTP 404 is REJECTED_BY_PROVIDER, NOT_STATED, never NO_RECORD (173 / 1). Round 2 also ran "a 404 continues the chain" (`>= 500 \|\| == 404` → unavailable): 218 / 2, both 7 checks (corrected in round 2) |
| 6 | `WireFields.code`: the offending value appended to the message | 8 `unknown_code`: quotes neither the planted value nor a fixture value, MCA / CIBIL / CRILC / GSTN (170 / 4) |
| 7 | `SyntheticWire`: the `hdr.msgId` comparison dropped | 8 `wrong_request` (171 / 3) |
| 8 | `SyntheticWire`: the `body.unit` refusal dropped | 8 `unit_scaled` (171 / 3). §6's amounts do not catch it: the fixtures state no unit, so scaling by a stated unit has nothing to scale there |
| 9 | hub H1: the registry re-check skipped | 12: the fetch is 409 EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN (it is a 500 from H2's guard; still nothing sent), the NOT_APPROVED row (172 / 2) |
| 10 | `ExternalDataWires.problem`: the domain test dropped | 2: another domain's code 400 and the codes listed; an AA mapping refused; nothing pending (170 / 4) |
| 11 | registry `view()` + hub `recordView` / `callView`: `wireMapping` put unconditionally | 6: the twin's record has no key; 13: canonical record / call views, every provider view by key presence; 16: a copied call has no key (164 / 10; see note) |
| 12 | seeder: `approved: true` | 3: every reference record (the validator refuses an approved record with no baseUrl, so each stays absent) (151 / 23). `e2e_base_posture` was not run on this mutation |
| 13 | V109.500: `DEFAULT ''` on both columns | 16: wire_mapping NULL on every copied row, both tables; a copied call has no key (153 / 21; see note) |
| 14 | `SyntheticWire`: `res.ref` optional | 8 `no_ref`: INVALID_RESPONSE, names res.ref, falls back (171 / 3) |
| 15 | the stamp moved from the `Attempt` constructor into H1 | 3: each reference provider's NOT_APPROVED row states its mapping (170 / 4) |

  **A flaw in the driver, stated plainly.** A mutation confined to counterparty or config rebuilt only that module, so
  the OTHER module kept the jar of the mutation before it. Mutation 11 (counterparty only) ran with mutation 10's
  config-service jar, and its run also shows §2's four domain-test failures. Mutation 13 (counterparty only) ran with
  mutation 12's config-service jar, and its run also shows §3's reference-record failures. Each is still caught by
  its OWN checks, listed above, which no left-over jar can produce: the view keys are counterparty code, and the
  NULL check reads the counterparty store. Every other run rebuilt every module its mutation and its predecessor
  touched.
- **What did not run.** `e2e_base_posture` under mutation 12 (the suite alone catches it). `rtl_ltr_parity.mjs`
  and `arabic_docs_ui.mjs` (lane f's, not this lane's). No PostgreSQL run of the new suite (no lock, no invariant;
  `e2e_postgres_profile` 142 / 0 in the regression compares both schemas with V109.500 on both lines).

## 5. Independent review

A Workflow: a backend lens, a frontend lens and a test-honesty lens, none of which wrote the code, each followed by
an adversarial verifier. Backend: no finding. Every other finding was confirmed and fixed in `86f8c18`:

| Lens | Finding | Fix |
|---|---|---|
| frontend | The SYNTHETIC chip borrowed `status="PENDING"` (amber, "awaiting") | `status="SYNTHETIC"` with an explicit, commented `tone="neutral"` |
| frontend | The "Wire mapping" column had no `value`, so CSV / Excel / filter read a blank for "Canonical contract" | `value: p.wireMapping ?? "Canonical contract"` |
| tests | §15 ran after `switch_off`, so "nothing sent" held for an unconnected provider; 403 was accepted | A live control (the mapped probe approved and seen to send), then config down; 502 only |
| tests | §8 searched only the unknown code's token and the fixture leaves | Each mode plants a distinctive value (`PLANTED_CD`, `PLANTED_VER`, `PLANTED_UNIT`, the date, the random msgId), and every mode's message is searched for it |
| tests | §6's GSTN "hand-written" comparison took the landed `returns` as its own expectation | Hand-written returns, with the connector's `late` flag written by hand (`gstn_as_stored`) |
| tests | §13 counted a `wireMapping: null` key as "no mapping" | Key presence |
| docs | §2d-W said every refusal is a call-log row and nothing is sent | A validator refusal is never stored; an unusable 200 was sent and metered |

Also fixed before the review, while the suite was first brought to green: the GSTN record is origination's (it states
no mapping; the hub's call row does); a GSTIN embeds its PAN, so the leak search blanks the sent values first; the
locks read needs decision-service on the stack; `domainVersion` (the governed domain record's version) is not a fact.

**Co-edited hunks, by their anchor text:**
- `ExternalDataHub.java`: H1 immediately before `String endpoint = p.endpoint(domain);` · H3 one line right after
  `raw = json.readValue(ans.body(), MAP);` · the `EXTERNAL_DATA_FETCHED` detail's `"subjectMasked",
  a.row.getSubjectMasked()` (+ `"wireMapping", …`) · the landing record build, after `rec.setSubjectMasked(a.row.getSubjectMasked());` ·
  the landing audit detail's `"subjectMasked", a.row.getSubjectMasked()` · the `Attempt` constructor, directly after
  `row.setLicenceReference(p == null ? null : cut(p.licenceReference(), 200));` · `recordView` and `callView`, each
  one line after their `"subjectSource", "REQUEST"` block · `provenance`, after `"callUid", a.row.getCallUid()` · H2
  as the first statement of `requestBody` (signature unchanged).
- `ExternalDataCall.java` / `ExternalDataRecord.java`: after `private String subjectMasked;`.
- `run_regression.py`: one entry after `("e2e_data_sources_config", …)`; `e2e_lifecycle_rekyc` still last.
- `api.ts`: after `usage: () => call<any>("/counterparty/api/external-data/usage", "GET"),`.
- `ExternalDataPanel.tsx`: after the record's `["Evidence", …]` row.
- `INTEGRATIONS.md`: immediately before `### 2e. A sales channel's application`.

## 6. Decisions taken

The brief's decisions 1–17 apply as written. In addition:
1. **The mapping's subject check is reachable only on a widened domain.** The domain-level identifier check runs
   first in `run()`, and every shipped domain's identifiers equal a mapping's `requiresOneOf`, so §5 widens the MCA
   domain (`[cin, registrationNo, pan]`) on its private store to reach `EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE`, then
   restores it. The refusal is kept as the guard for a bank that widens a domain.
2. **A blank or non-text `wireMapping` on a stored record reads as unknown, never as canonical**: the registry keeps
   the trimmed text, so it fails `problem()` and refuses (409), rather than silently speaking the canonical contract.
3. **An explicit `wireMapping: null` is 400** at submit: absent is the only way to say "canonical".
4. **`res.asOn` is required** (not only `res.ref`): an answer with no as-of date is unusable, never dated by the hub.
5. **No AA mapping, enforced in the catalogue** (a bad entry fails class load) as well as in the validator.
6. **Defence in depth on minimisation**: the hub filters the subject to `sends()`, and `SyntheticWire.request` filters
   again.
7. **The §15 control re-approves one probe on the suite's private store** just before config-service is stopped; the
   store is discarded with the stack.

**Changed outputs that are not byte-identical:** none for a canonical provider. A provider view, call view, record view,
provenance map or audit detail gains `wireMapping` only when its provider names a mapping. `GET …/wire-mappings` is new.

## 7. What was cut, and what must follow

Nothing was cut. The seeder writes ONE type: `EXTERNAL_DATA_PROVIDER` (four records). Follow-ups: real-provider
adapters (Q1), credentials (Q2), units (Q4); U4e's litigation, news, real-time screening and consumer-bureau mappings
through the same interface; the two-instance PostgreSQL proof is not needed (no lock, no new invariant).

## 8. Open questions for the owner

Q1–Q6 as the brief states them (licensed wire schemas; credentials; declarative mappings; units; minimised subject for
canonical providers; where the routing overlay lives). One more:
- **Q7.** Should the mapping's own `SUBJECT_INCOMPLETE` refusal stay, given it is reachable only where a bank widens a
  domain's identifiers (decision 1)? Default: keep it.

## 9. Proposed text for the integrator

**CLAUDE.md**, one bullet after U2 lane d's IN-RBI bullet (which follows "The hub's domains are a governed master, not
code"):

> - **A provider's wire format is a closed catalogue in code, selected by the provider record** (U3 lane e,
>   helix-common `ingest/wire/ExternalDataWires`, counterparty V109.500). `EXTERNAL_DATA_PROVIDER.wireMapping` is
>   optional (absent = the canonical contract, byte for byte); it is validated at submit and approval (400) and again on
>   every read (409 `EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN`, nothing sent). A mapping sends only its declared identifiers
>   (409 `EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE`) and translates to the canonical response only after the evidence
>   passed quarantine; the idempotency key stays `XDATA/<domain>/<provider>/<res.ref>`. An unknown code, unit, version,
>   date or request echo is INVALID_RESPONSE naming the mapping and a field path, never a value. Provenance is
>   `wireMapping` `<code>@<version>`, absent on canonical rows. Base ships SYNTHETIC mappings only and four unapproved,
>   unconnected reference providers; no host, credential or licensed schema (`e2e_india_adapters_1`).

No `docs/DEPLOYMENT-HA-DR.md` row (no lock, cache or in-JVM state), no `requireGlobal` line (the reference records are
global like the stubs; the type allows a jurisdiction as before), no `PromptNormaliser.PREFIXES` entry (no prompt).

## Round 2 — integration review

The integrator's review of 9c4eef7c named 11 confirmed findings and one refuted one. I took every confirmed finding as
stated. `origin/product/base` (0e5bdbc) was merged first (885a71a, pushed). Migration parity holds after the merge
(V109.390 from base, then V109.500).

### Findings and changes

| Finding | Change (commit) | Proof |
|---|---|---|
| u3e-wire-1 (medium) | CRILC `sma` / `ac` and the bureau `typ` / `ac` are read `required=true`; Y/N flags stay optional; `WireFields.code` documents the rule and keeps the `required` overload (0844870) | new stub mode `absent_code` and §8 cases for MCA / CIBIL / CRILC (+ GSTN through origination): INVALID_RESPONSE, metered, the message names the path (`body.exp[0].sma is required`) and the mapping, the twin lands, and for CRILC no record reads worstSmaStatus STANDARD. Mutation `codes_optional` (all four back to false): 213 / 7 |
| u3e-suite-1 / u3e-wire-3 | §5: each declared key carries the counterparty's own value (f5aa43f) | mutation `value_swap` (`r.subject().get(sends().get(0))`): 217 / 3 (MCA, CIBIL, CRILC) |
| u3e-suite-2 (medium) | stub mode `sparse` (drops optional numbers and flags) and `EXPECTED_SPARSE_ABSENT`, written by hand; §6b: mapped == twin == the sparse expectation, every dropped key absent (f5aa43f) | mutation `amount_zero` (an absent optional amount read as 0): 212 / 8, all four domains; `flag_false` (an absent flag read as false): 216 / 4, CIBIL and CRILC |
| u3e-wire-4 | the hub's constructor calls `ExternalDataWires.describe()` (7dc435b) | corrected in round 3: the regression's own boot only shows that a VALID catalogue boots. Round 3 planted a duplicate mapping and booted counterparty-service from that build: it refused at `externalDataHub` ("wire mapping SYNTH_REGISTRY_WIRE_1 is listed twice"), Tomcat never started (see Round 3, N1) |
| u3e-cfg-1 | `ExternalDataWireSeeder` skips a record already `delivered` before validating it (ChargesSeeder's pattern) (931d3ad) | run: the clean build, the fresh-data first boot (the four records seeded, `e2e_base_posture --live` 31 / 0) and the suite's §3. Not run: a second boot over a store that already holds them with a stricter validator |
| u3e-ui-1 | the Wire mapping column reads the key's presence: absent = "Canonical contract", a blank stated value = "(blank) — not a shipped mapping", in the cell and in the export (80533ac) | tsc, vite build, the UI-contract lint (0). No browser check was run for this column |
| u3e-docs-1 | INTEGRATIONS.md and the screen (header comment and notice) name both kinds of shipped record (80533ac) | text only |
| u3e-suite-3 | rows 3 and 5 of the mutation table above corrected | row 5 re-run as "a 404 continues the chain": 218 / 2. I did not plant EICAR as valid JSON; 9's landing sub-check is defence in depth |
| u3e-suite-4 | stub mode `no_record_no_ref` (`res` with `cd 04` and no `ref`); §8 case: INVALID_RESPONSE, metered, names `res.ref` and the mapping, the twin lands (f5aa43f) | mutation `ref_found_only` (`ref` required only on FOUND): 217 / 3 |
| u3e-suite-5 | §6: the mapped provider's EXTERNAL_DATA_FETCHED detail states `<code>@1`, the twin's has no key; GSTN: the hand-over provenance (read from the hub's own `/retrieve`, because origination keeps it only in its columns) and the hand-over event the same; §13: the canonical STUBSHAPE landing event has no key (f5aa43f) | mutation `no_wire_in_audit` (`wireMapping` removed from both audit compacts and the provenance): 216 / 4 |
| u3e-suite-6 | new §0 lands one canonical record per compared domain (cpA: LITIGATION / RATING / NEWS; cpX: MCA / CIBIL / CRILC) through canonical probe providers, asserts each STATED, then the snapshots are taken, so §14 compares STATED records (f5aa43f) | 6 new checks pass. No mutation: these are preconditions |
| u3e-suite-7 | the stub records the sha256 of the exact bytes it sent, on every wire-branch answer including the 404 path; §6, §10 and §11 assert evidence sha == record == call row == the stub's sha (f5aa43f) | checks pass. No dedicated mutation; round 1's `sha_over_canonical` covers the request side |
| u3e-wire-2 (refuted) | no change | see Q8 |

The new suite is 220 checks (174 in round 1). Each mutation ran in a throwaway worktree with helix-common, config and
counterparty all rebuilt, which avoids round 1's stale-jar problem (rows 11 and 13 above).

### For U4e

The rule a new mapping follows: a closed-table code (a status, a class, a type) is read `required=true`, so an absent
code is INVALID_RESPONSE and never a missing value. A Y/N flag and an optional number stay optional: absent means the key
is absent, never false or 0. §6b's sparse case and §8's `absent_code` case are the templates.

### Open question

- **Q8 (u3e-wire-2, refuted by the integrator).** An absent list (`acc`, `exp`, `chg`, `rtn`) is read as empty. That
  matches the canonical contract, where an absent list is an empty one. Should a licensed schema that says "the list
  is always present" make an absent list INVALID_RESPONSE? Default: no change until a licensed schema says so.

### Counts

Run on f5aa43f (the round 2 fixes over the product/base merge):

- Clean build (`mvn -DskipTests clean package`, release 21 on the command line only): OK.
- `e2e_india_adapters_1`: 220 / 0 alone and in the regression.
- Full regression on fresh data (`run-all.sh` over an empty `data/`): **259 suites, 21,013 passed, 0 failed, about 6,080 s**,
  Overall PASS. Round 1 was 257 / 20,813; the merge from product/base brought two suites. Among them: `e2e_smoke` 549,
  `e2e_connector_hub` 98, `e2e_data_sources_config` 81, `e2e_bahrain_pack` 52.
- `e2e_base_posture --live`: 31 / 0.
- Static checks, all passing: migration parity, HTTP client timeouts, pinned supply chain, masters catalogue, airgap,
  HTTP client inventory `--check`, client content.
- Frontend: tsc, vite build, UI-contract lint `--strict` 0 violations, lint selftest. No browser suite was re-run in
  round 2.
- Mutations, each in a throwaway worktree, each caught (passed / failed): `value_swap` 217 / 3, `amount_zero` 212 / 8,
  `flag_false` 216 / 4, `codes_optional` 213 / 7, `ref_found_only` 217 / 3, `no_wire_in_audit` 216 / 4,
  `http404_continues` 218 / 2.

## Round 3 — integration review

The integrator verified round 2 at 2ffd986a and named four items plus one wording fix, all low. I took each as stated;
none is judged wrong. `origin/product/base` (3c0195e) was merged before the final regression (e9d3085, no conflict,
pushed); it adds U2 lane d's content, with no Java and no migration, and two private-stack suites.

### Findings and changes

| Finding | Change (commit) | Proof |
|---|---|---|
| N1 | `ExternalDataMasterValidator`'s constructor calls `ExternalDataWires.describe()`, so config-service builds the catalogue at every boot whatever the store holds; the `ExternalDataWires` javadoc names both constructors. The seeder is unchanged (eec288f) | a boot, not a suite case (see below) |
| N2 | the stub's `absent_code` drops any entry of the hand-written `ABSENT_CODES_AT` (`absent_code` = entry 0, `absent_code:1` = entry 1); §8 adds MCA `body.chg[0].st`, CIBIL `body.acc[0].typ`, CRILC `body.exp[1].ac` and, through origination, GSTN `body.st`, each with the same checks as before (4df0fc5) | the new cases pass; `crilc_ac_only` and `bureau_typ_only` each fail only their own case |
| u3e-ui-1 | §12 plants an approved, connected `WIRE_E2E_BLANK` probe and writes its ACTIVE payload `wireMapping: ""` in the same SQLite write as the CIBIL plant. After the restart: the view keeps the key with `""`, `callable` false, the blocker `wire mapping  is not one this release ships`, and a fetch naming it sends nothing (4df0fc5). The column and `wireLabel` are exported, and the new stack-free `frontend/e2e/stackfree_data_connectors.mjs` (`npm run e2e:stackfree:data-connectors`, 6 checks) renders the cell and its export value for no key, a shipped code, `""` and whitespace (165eed9) | §13's key-presence check still passes with the probe in it. Mutation `registry_blank_as_absent` (`ExternalDataRegistry.java:211` through `str()`): the three new checks and §13's fail. Stack-free mutation (a blank or whitespace read as canonical in `wireLabel` and the cell): 3 / 3 |
| N3 | INTEGRATIONS §2d-W's Translation bullet states the rule (a closed-table code absent or unknown is INVALID_RESPONSE, metered, the next provider tried; an optional amount, whole number or flag left out is absent, never 0 or false); the unusable-200 row reads "an unknown or absent code" (9b6083e) | text only |
| screens.ts | the registry description reads "contract stubs and synthetic wire references, not licensed sources" (6ebd201) | `npm run build`, `screens:selftest` 18 / 0, UI-contract lint `--strict` 0 on the changed files |

### N1 boot proof

All boots used OS-assigned ports.
1. The cut's config-service booted once over an empty data directory. The four `REF_*_WIRE` records were then ACTIVE.
2. In a throwaway worktree I listed `SyntheticRegistryWire` twice in `CATALOGUE` and rebuilt helix-common, config and
   counterparty clean.
3. Config-service from that build, over a copy of step 1's directory: the start failed, naming
   `externalDataMasterValidator` and "wire mapping SYNTH_REGISTRY_WIRE_1 is listed twice". Health never answered, and
   no "Tomcat started" line appeared.
4. Counterparty-service from the same build (the optional half): refused at `externalDataHub` with the same message.
   Tomcat never started.
5. The validator's constructor line removed, the duplicate kept, rebuilt: the same config boot over a fresh copy came
   up healthy. That is the N1 failure.
6. The worktree was discarded and the main tree rebuilt clean.

### Mutation table (round 3)

Each mutation ran in a throwaway worktree with helix-common, config and counterparty rebuilt clean (passed / failed of
`e2e_india_adapters_1`):

| Mutation | Result | Failed checks |
|---|---|---|
| `crilc_ac_only`: `SyntheticCrilcWire.java:56` `ac` back to `false` | 233 / 3 | only CRILC `absent_code:1` (`body.exp[1].ac`): outcome, message, fallback |
| `bureau_typ_only`: `SyntheticCommercialBureauWire.java:57` `typ` back to `false` | 233 / 3 | only CIBIL `absent_code:1` (`body.acc[0].typ`) |
| `registry_blank_as_absent`: `ExternalDataRegistry.java:211` through `str()` | 232 / 4 | §12's three blank-probe checks and §13's key presence |
| stack-free: a blank read as canonical in `wireLabel` and the cell | 3 / 3 | the `""`, whitespace and rule checks |

### Counts

Run on e9d3085 (the round 3 fixes plus the product/base 3c0195e merge):

- Clean build (`mvn -DskipTests clean package`, release 21 on the command line only): OK. Also clean after the
  mutation worktrees were discarded.
- `e2e_india_adapters_1`: 236 / 0 (220 in round 2; +16 from N2's four cases and u3e-ui-1's three checks).
- Full regression on fresh data (`run-all.sh` over an empty `data/`): **261 suites, 21,209 passed, 0 failed, about
  5,490 s**, Overall PASS. Report of record: `regression-reports/20261225T111039.md` / `.json`, committed. Against
  product/base 20261225T031019 at 3bced540 (260 suites, 20,973): one more suite, and 21,209 = 20,973 + 236 exactly.
  Among them: `e2e_connector_hub` 98, `e2e_data_sources_config` 81, `e2e_in_rbi_pack` 112, `e2e_pan_ckyc_domains`
  68, `e2e_smoke` 549.
- `e2e_base_posture --live`: 31 / 0.
- Static checks after the merge, all passing: migration parity, HTTP client timeouts, pinned supply chain, masters
  catalogue, airgap, HTTP client inventory `--check`, client content.
- Frontend: `npm run build`, `screens:selftest` 18 / 0, UI-contract lint `--strict` 0 on the changed files, the new
  stack-free suite 6 / 0.

product/base moved to d94c71d (U3 lane d, `e2e_aa_consent`) while this regression was running. As the integrator said
to, I did not merge again: this branch carries 3c0195e, and the integrator's merge brings d94c71d.

### Owner approvals pending

None. Every step ran without needing one.

