# Fast build, week U3, lane e: brief

Read `docs/handoff/u3-brief-common.md` first. Its rules bind this lane, and where this brief and it differ, it wins. It carries forward the U2 common brief's Ground rules, Coordination, Verification and Handoff §1–§9 (`docs/handoff/u2-brief-common.md`).

**Lane e: India data adapters I.** "Provider" here means a registry / bureau / tax data vendor; nothing in this lane names a real one. The lane covers:
- **A closed wire-mapping catalogue in helix-common.** A wire mapping is the code that does two things: it turns the hub's canonical request into a provider's own wire request, and it turns that provider's wire answer back into the canonical `helix.external-data.response/1` map that the existing domain connectors already read. The lane ships four SYNTHETIC reference mappings, on the existing MCA, CIBIL, CRILC and GSTN domains.
- **Selection by configuration.** A new optional `wireMapping` key on `EXTERNAL_DATA_PROVIDER` names a catalogue entry. It is validated at submit and at approval, and checked again on every registry read. With no key the provider speaks the canonical contract, byte for byte.
- **Four hub hunks.**
  - The request is built by the mapping and sends only the subject keys the mapping declares.
  - The answer is translated after its bytes are stored as evidence and pass the quarantine check, and before the domain connector runs.
  - Two new refusals happen before any byte leaves.
  - `wire_mapping` provenance goes on the call and record rows.
- **Records** (later tiers). Four unapproved, unconnected, illustrative reference providers that name the four mappings. A routing overlay manifest that base does not apply.
- **Tests** on `scripts/external_data_stub.py`, extended with synthetic per-provider shapes.

**What is code and what is configuration.** Theme U makes a new SOURCE configuration: a domain record, a provider record, a routing record. This lane adds no source, no domain and no connector (BUILD-PLAN §1.1, `docs/rfp/BUILD-PLAN-U1-U5.md:207`).
- **Code (the catalogue):** a provider's wire format, meaning its field names, code tables, date format, error and no-hit signals, envelope and request shape. That is parsing logic, and Helix keeps parsing logic in a closed set of code, the same way the domain connectors are code.
- **Configuration (the provider record):** which mapping a provider speaks, its endpoint, licence, quota and approval. The record selects a mapping and never defines one.
- **The safety rule:** a provider is still called only through the hub, only when APPROVED, and only on a host on the DATA channel. Nothing calls a provider directly, ever.

**No real host, credential or licensed schema** goes into the repo. Every shape is invented, every adapter carries `synthetic: true`, and every reference provider ships unapproved with `baseUrl ""` / `host ""`, so no host is on the DATA egress channel.

**Nothing of record moves.**
- The counterparty master, every figure of record and the seeded routing records stay byte-identical.
- So does every canonical provider's request shape and answer path.
- `e2e_connector_hub` and `e2e_data_sources_config` pass unchanged.

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u3-e-india-adapters`, cut at `<cut>`.
- **Migrations:** block counterparty `V109.500`–`509`. The lane uses `V109.500` only, plus its PostgreSQL twin. Config needs no migration.
- **Seeder:** config `@Order(48)`.
- **Handoff:** `docs/handoff/u3-lane-e.md`.
- **Dependencies:** none on any lane.
- **Off limits:** U2 lane d's PAN_VERIFY / CKYC domains and `config/jurisdiction-packs/IN-RBI/`.

**What this lane builds on.** Anchors were measured in the U2 integration tree: `product/base` plus U2 lanes b, c, e and f merged. Re-check each one verbatim at `<cut>`.
- **Floors.**
  - counterparty `db/migration` and `db/migration-postgres` both top out at `V109.390__counterparty_home_branch.sql`; config both lines at `V2.290`.
  - U3 lane d holds counterparty `V109.490`–`499`, below this block (see Risks).
  - Config seeder orders 20–37, 40, 42, 43 and 60 are taken; 38 (U2a) and 41 (U2d) are reserved; U3 takes 44–49 in lane order, and this lane takes 48.
- **Contract and domains.**
  - `ExternalData.java:42-43`: `REQUEST_CONTRACT = "helix.external-data.request/1"` and `RESPONSE_CONTRACT = "helix.external-data.response/1"`.
  - `:55-67`: the `Domain` enum. MCA takes cin / registrationNo, CIBIL and CRILC take pan / cin, GSTN takes gstin and is ORIGINATION-owned.
  - `:102-103`: `FOUND` / `NO_RECORD`. `:131`: `InvalidResponse`. `:138-149`: `idempotencyKey(...)`. The key is `XDATA/<domain>/<provider>/<providerReference>`; the response sha stands in ONLY when `providerReference` is blank (`:144-146`).
  - `ExternalDataDomains.java:14-40` holds the payload javadoc; `:55` holds `BUILT_IN_SUBJECT_KEYS`.
- **The hub** (`counterparty-service/.../extdata/ExternalDataHub.java`).
  - Refusals before any byte leaves start at `:381` (`// ---- refusals before any byte leaves`): `if (p == null) {` `:382`, `if (!p.approved()) {` `:394`, `if (p.licenceExpired(today)) {` `:406`, `String endpoint = p.endpoint(domain);` `:413`, `egress.check(LlmEgressPolicy.Channel.DATA, endpoint)` `:422`.
  - `byte[] body = requestBody(requestId, domain, p, subject);` `:443`. The request sha is taken over exactly those bytes in `reserve` (`:501` `a.row.setRequestSha256(sha256(body));`).
  - The nothing-answered 409 carries `lastRefusalCode` (`:460-466`).
  - `callReserved` (`:529-603`): a 4xx stops the chain (`:552` `if (ans.status() != 200) {` → `REJECTED_BY_PROVIDER`). A 200 is metered whatever it carries, and its bytes are stored first (`:564` `storeEvidence`, quarantined = `EVIDENCE_QUARANTINED`). Then `:573` `raw = json.readValue(ans.body(), MAP);`, the connector map or the `FinancialDataConnectors` check (`:574-583`), and `catch (ExternalData.InvalidResponse e)` → `invalid(...)`, next provider.
  - `landOrHandOver` (`:627-628`): the D3 key is `:679` `ExternalData.idempotencyKey(domain.code(), p.code(), providerRef, a.row.getResponseSha256())`, with `providerRef` read from the answer's `providerReference` (`:629`); the WIRE bytes' sha is used only when that is blank. The hand-over to origination is `:710` `out.put("payload", raw);`; the `EXTERNAL_DATA_FETCHED` detail above it is `:702-708`.
  - Views: `recordView` `:1030`, `callView` `:1067`.
  - The `Attempt` inner class (`:856-884`): its constructor (`:859-879`) receives the provider `p` and stamps the row before any refusal runs (`row.setLicenceReference(...)` `:874`). The refusals at `:382-431` all run on that row, so a field stamped there is on every refused row too.
  - `subject(...)` (`:1118`) puts all eight base keys for EVERY domain (`:1121-1128`). `requestBody` (`:1256`) sends them all (`:1266` `body.put("subject", subj);`). That is the over-send U2 lane d raised.
- **Registry** (`ExternalDataRegistry.java`). `record Provider(...)` `:48-52`; `connected()` `:54`; `endpoint(spec)` `:59` (the provider's `path`, else the domain's default); `view()` `:71-98`; `static Provider toProvider(...)` `:184`, the only constructor call (`:200`).
- **Views** (`ExternalDataViews.java:67-87`): the `blockers` list (texts `"not approved"` `:68`, `"not connected (no endpoint)"` `:69`), then `callable` = blockers empty.
- **Validator** (`config-service/.../service/ExternalDataMasterValidator.java`): `private void provider(String key, Map<String, Object> p)` `:77`; the path rule `:112`; `if (approved) {` `:151`. It is hooked at `MasterController.java:141` `if (externalData != null) externalData.validate(masterType, recordKey, payload);` (gate `:103`), so no `gate()` edit is needed.
- **Seeds** (`MasterSeeder.java:1025-1067`, `seedExternalDataHub`). One `"STUB_" + d.name()` provider per D3 domain (`:1042`): `baseUrl ""`, `host ""`, unapproved, illustrative, routing `{order:[STUB_X]}`. `e2e_connector_hub.py:205-212` asserts `order[0] == "STUB_" + domain`, so seeded routing must not move.
- **Canonical connectors.** `CounterpartyDomainConnectors.java`:
  - the envelope rule, `Base.validate` (`:49-73`): contract, domain, status FOUND / NO_RECORD, data, asOf;
  - `Mca` `:105`, `Cibil` `:177`, `Crilc` `:236` with `SMA_ORDER` `:234`.
  - `FinancialDataConnectors.java:86` `Gstn`, which needs `period` as yyyy-MM (`:100-104`).
  - Origination lands `answer.get("payload")` (`FinancialDataService.java:110`, mapped `:117-118`) and keeps `evidenceSha256` (`:166`). It is unchanged.
- **Stub** (`scripts/external_data_stub.py`).
  - Existing members: `DOMAINS` `:56`; `EXTRA = {}` `:61`; `sample()` `:105`; `class Stub` `:209`; the path rule `:265` `if len(parts) < 3 or parts[-2] != "v1" ...` (`parts` `:264`; the prefix before `v1` names the probe provider, and modes, versions, delays and references are keyed by it, `:276-279`); every request recorded with its sha and body (`:274`); modes from `:282`; `set` `:316`; `hits` `:334`.
  - The existing samples name real institutions. New shapes use `Lender A` / `Lender B` only.
- **Harness.**
  - `_ai_safety_harness.Stack` always boots a private config (`:173`) and pins every `*_SERVICE_URL`; `stop(keep_data=True)` is at `:222`.
  - The private-stack shape is `e2e_data_sources_config.py:437-453`, and its config-down case is `:420-429`.
  - `e2e_connector_hub.py`: `Hub.provider` `:127-136` (path `/v1/<domain>`), `ofetch` `:147`, `master_snapshot` `:180`.
  - Rows-present proof: `e2e_org_hierarchy.py:338` `migration_proof(...)`, with `flyway_ok` `:311` and `flyway_head` `:320`.
- **Posture.**
  - `e2e_base_posture.py:134` classes an `illustrative:true` master as ILLUSTRATIVE, and `:346-347` asserts that no provider is approved.
  - `airgap_check.py:583-592` skips unapproved providers. No in-force declaration and no airgap change is needed.
- **Screens.** `Masters.tsx:167-172` already lists the three types. `DataConnectors.tsx:38-58` holds the provider columns (`RegistryTab`, `:36`). `api.ts:807-812` opens `externalData` (`usage` `:811`); lane d edits `fetchFinancial` (`:833-835`) and adds a block after `:836`.
- **Docs.** `docs/INTEGRATIONS.md`: §2d `:237`, §2d-U `:329`, §2d-P `:375`, §2e `:401`.

**Priority and cut lines.**
- **Tier 1 (must):** items 1–6. Items 2 and 3 ship together or neither ships. A validator that accepts `wireMapping` while the hub ignores it would send a canonical request to a wire endpoint. If item 3 is cut, item 2's validator refuses every `wireMapping` (400 "wire mappings are not built in this release").
- **Tier 2:** item 7, the reference provider seeds. If it is cut, base ships the catalogue with no record naming it, and nothing changes for any shipped record.
- **Tier 3:** item 8, the routing overlay manifest. It is never applied on base. Cutting it removes one file.
- **Tier 4 (cut first):** item 9, the screens. The API stays complete without them.

No tier turns anything ON: every provider stays unapproved, and the only lane that can call a wire provider is a bank's own maker-checker approval with its host on the DATA channel.

### Items

1. **The wire catalogue.** New package `helix-common/src/main/java/com/helix/common/ingest/wire/`. It is a `clean` build: config and counterparty both embed it.
   - **The interface: `WireMapping`.**
     - Identity: `code()` (`[A-Z][A-Z0-9_]{2,47}`), `domain()` (a domain code), `adapterVersion()` (int), `synthetic()` and `wireVersion()` (the version string the wire's own header must state).
     - Subject: `sends()`, the subject keys it may send, and `requiresOneOf()`, a non-empty subset of `sends()`.
     - `byte[] request(WireRequest r)`. `WireRequest` carries requestId, domain, providerCode, licenceReference, requestedAt, and the subject ALREADY filtered to `sends()`.
     - `Map<String, Object> toCanonical(Map<String, Object> wire, WireAnswerContext c)`. The context carries requestId, providerCode and domain. It throws only `ExternalData.InvalidResponse`.
   - **The registry: `ExternalDataWires`.**
     - The CATALOGUE is a static, ordered, immutable map.
     - `find(code)`.
     - `problem(code, domainCode)` returns null, or one sentence: unknown code, or a mapping of another domain. The validator and the counterparty registry both call it.
     - `translate(mapping, wire, ctx)` wraps any non-`InvalidResponse` `RuntimeException` as `InvalidResponse("the <code> wire mapping could not read the answer")`, so an adapter defect is never read as "not JSON".
     - `describe()` returns code, domain, adapterVersion, wireVersion, synthetic, sends and requiresOneOf.
   - **Shared reading rules: `WireFields`.**
     - `code(map, path, table)` is a closed-table translation, and an absent or unknown code is `InvalidResponse`.
     - `date(map, path, pattern)` reads one declared format and gives ISO.
     - `amount(map, path)` reads the figure verbatim (`BigDecimal.valueOf` of the JSON number, no scaling).
     - Required and optional reads.
     - Every message names the FIELD PATH and the mapping code, never a value and never the body. The existing connectors echo values; wire messages must not.
   - **Four synthetic adapters.** The shapes are this lane's invention and are documented in each class javadoc and in `scripts/external_data_wire_shapes.py`.
     - **Common envelope.** The wire answer is `{hdr {ver, msgId, ts}, res {cd, ref, asOn dd-MM-yyyy}, body {...}}`. `res.cd` `00` = FOUND; `04` = NO_RECORD, an explicit no-hit; any other code = `InvalidResponse` ("an error inside a 200").
     - **`res.ref` is required** (FOUND and NO_RECORD alike); missing or blank is `InvalidResponse` naming `res.ref`. The D3 key is the provider's reference, and its sha fallback could never repeat for a wire answer: the bytes echo the request's `msgId` and carry a `ts` (Decision 10).
     - **Header checks.** `hdr.msgId` must equal the requestId (else `InvalidResponse`, "the answer is for another request"). `hdr.ver` must equal `wireVersion()`. A body-level `unit` other than absent or `"1"` is `InvalidResponse` (no scaling, Decision 5).
     - **`SYNTH_REGISTRY_WIRE_1` (MCA).** sends `cin`, `registrationNo`; requires one of them. `body.co` has a short-named company block with a coded status, `body.chg[]` charges with coded status and `dd-MM-yyyy` dates.
     - **`SYNTH_COMMERCIAL_BUREAU_WIRE_1` (CIBIL).** sends `pan`, `cin`; requires one. It carries a score block, Y/N flags, the enquiry count and `acc[]` facilities with coded type and asset class.
     - **`SYNTH_CRILC_WIRE_1` (CRILC).** sends `pan`, `cin`; requires one. It carries `exp[]` with fund / non-fund amounts and a coded SMA status, `STD`/`S0`/`S1`/`S2`/`NPA` → `STANDARD`/`SMA-0`/`SMA-1`/`SMA-2`/`NPA` (`SMA_ORDER`, `:234`), plus Y/N wilful / non-cooperative flags.
     - **`SYNTH_GST_RETURNS_WIRE_1` (GSTN).** sends `gstin`; requires it. It carries `rtn[]` with the period `MMyyyy` → yyyy-MM, coded return type, filed / due dates and taxable turnover / tax paid.
     - **Canonical output.** Each adapter emits the full canonical envelope: `contract` = `RESPONSE_CONTRACT`, `domain`, `requestId`, `providerReference` = `res.ref`, `asOf`, `status`, `data`. The `data` fields and their value vocabulary are EXACTLY the ones the canonical connector reads (`Mca` `:105-176`, `Cibil` `:177-233`, `Crilc` `:236-285`, `Gstn` `FinancialDataConnectors.java:86-`). Read them there; this brief does not restate them.
     - **Request side.** It builds `{hdr {ver, msgId, ts}, qry {...declared keys only}}`. It never sends `cpsReference`, `legalName`, `country` or the licence reference unless the mapping declares it, and none of the four does.
   - **Code checks.** The catalogue's static initialiser refuses to load in three cases: a `requiresOneOf` key that is not in `sends`; a `sends` key that is not one of `ExternalData.Domain.<D>`'s identifiers; or two mappings with one code. It fails loudly at startup, never silently.
2. **Provider selection.**
   - **Validator.** In `ExternalDataMasterValidator.provider()`, after the path rule (`:112-117`) and before `if (approved) {` (`:151`): an optional `wireMapping`. A non-string or blank value is 400. `ExternalDataWires.problem(code, domain)` non-null is 400, naming the code and listing the codes for that domain. Submit and approval both run it (`gate()` `:141`). There are no other rule changes: an approved wire provider still needs its baseUrl, licence and coverage (`:151-160`).
   - **Registry.** `Provider` gains a `String wireMapping` component (last, so `toProvider` `:200` is the only edit), read from `payload.wireMapping`. `view()` puts `wireMapping` ONLY when non-null (the `personScreening` pattern, `ExternalDataDomains.java:158` `if (personScreening) m.put("personScreening", true);`), so a canonical provider's view is byte-identical.
   - **Views.** Add a blocker "wire mapping <code> is not one this release ships" when `problem(...)` is non-null, as ONE line after `:70` (the licence blocker) inside `ExternalDataViews.java:67-80`, and keep the provider listed.
   - **Catalogue read.** `GET /counterparty/api/external-data/wire-mappings` returns `describe()`. It is read-only, under the same read rule as `/domains`, and placed directly after the `domains()` method (`ExternalDataController.java:89-92`), i.e. after `:92`.
3. **Hub hunks** (`ExternalDataHub.java`). Each hunk is one contiguous block; nothing else in the file moves.
   - **H1, before `String endpoint = p.endpoint(domain);` (`:413`).** This is a refusal, so nothing is sent and nothing is metered, and the chain continues.
     - A mapping with a non-null `problem(...)` → `refuse(a, "NOT_APPROVED", ...)`, `lastRefusalCode = "EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN"`.
     - When none of `requiresOneOf()` has a value in the subject → `refuse(a, "SUBJECT_INCOMPLETE", "provider <code>'s wire mapping needs one of <keys>, and <cpRef> states none")`, `lastRefusalCode = "EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE"`. The message names keys, never values.
   - **H2, in `requestBody` (`:1256`).**
     - With a mapping: filter `subject` to `sends()` (non-null values only) and return `mapping.request(...)`.
     - Without one: the method is unchanged, byte for byte.
     - The request sha (`:501`) is then over the bytes actually sent, with no change.
   - **H3, in `callReserved`, inside the existing `try` right after `:573`.** `if (wire != null) raw = ExternalDataWires.translate(wire, raw, ctx);`. The existing `InvalidResponse` catch (`:584`) then records INVALID_RESPONSE (metered, as every 200 is) and tries the next provider. The translation runs strictly AFTER `storeEvidence` (`:564`): a quarantined answer is never translated. `raw` is the canonical map from here on, so the connector map, `providerReference`, the idempotency key (still over the WIRE bytes' sha) and the GSTN hand-over (`:710`) all see canonical data. Origination is untouched.
   - **H4, provenance.**
     - The attempt row gets `wireMapping` in the `Attempt` CONSTRUCTOR, as ONE line directly after `row.setLicenceReference(...)` (`:874`): `"<code>@<adapterVersion>"` when the provider names a known mapping, the bare code when it names an unknown one, null when `p` is null or names none. Only the constructor runs before the `NOT_APPROVED` refusal (`:394`), which comes before H1, so this is the only place where §3's NOT_APPROVED row can state it.
     - The landed record copies it.
     - `callView` (`:1067`) and `recordView` (`:1030`) put `wireMapping` only when non-null.
     - The hand-over's `provenance(a, p)` map (`:1109`) adds it only when non-null. Origination ignores the key and stores nothing new.
   - **Audit.** `EXTERNAL_DATA_FETCHED` (the hand-over detail, `:702-708`) and the landing event detail add `wireMapping` only when non-null.
   - **Unchanged.** There is no new audit event type, and no change to quota, locks (`external-data-quota`, `external-data-current`), the HTTP client (`counterparty.external-data-provider`: no new header, no auth, redirects never followed) or `subject()` (`:1118`).
4. **Migration** `counterparty-service/src/main/resources/db/migration/V109.500__u3e_external_data_wire_mapping.sql`.
   - **SQLite:** `ALTER TABLE external_data_calls ADD COLUMN wire_mapping varchar(80);` and the same on `external_data_records`. Both are nullable, NULL on every existing row and on every canonical call.
   - **PostgreSQL twin** `db/migration-postgres/V109.500__u3e_external_data_wire_mapping.sql`, with the same version and description, `text` columns. Copy the `V109.180__u_external_data_subject.sql` pair's comment shape.
   - **Entities.** `ExternalDataCall.java` (after `subjectMasked`, `:120`) and `ExternalDataRecord.java` (after `subjectMasked`, `:90`) get `@Column(name = "wire_mapping", length = 80) private String wireMapping;`.
   - **Checks.** No index. No personal data (a code), so no `CounterpartyPersonalData` change. Run `python3 scripts/check_migration_parity.py`.
5. **Stub and shapes.**
   - **`scripts/external_data_stub.py`, two additive hunks.**
     - `WIRE = {}` after `EXTRA = {}` (`:61`). A suite registers `WIRE[shape] = fn(request_json, mode, version, reference) -> (status, dict | bytes)`.
     - Immediately before the path rule (`:265`), a branch for `len(parts) >= 3 and parts[-2] == "wire" and parts[-1] in WIRE` (a prefix is required, as on the canonical route, because modes and delays are keyed by it). It records the request exactly as `:274` does, with `domain = "wire:" + shape`. It applies `down` / `slow` / `reject` / `invalid` / `eicar` as the canonical route does, and otherwise calls the shape function with the mode.
     - Existing modes and paths are unchanged.
   - **New `scripts/external_data_wire_shapes.py`.**
     - It registers four shapes into `XS.WIRE` on import: `registry_v1`, `commercial_bureau_v1`, `crilc_v1`, `gst_returns_v1`.
     - It also registers four CANONICAL twins (`canonical_<d>`): they serve the same fixture as a `helix.external-data.response/1` envelope, for an unmapped provider on the same stub.
     - Wire modes: `ok`, `no_record` (`res.cd 04`), `notfound` (HTTP 404 with a no-hit body), `wire_error` (`res.cd 91` in a 200), `unknown_code` (an unknown status code planted with a distinctive token), `wire_v2` (`hdr.ver "2"`), `wrong_request` (a `hdr.msgId` mismatch), `unit_scaled` (`unit "100000"`), `bad_date` (`asOn` in another format), `no_ref` (`res.ref` absent).
     - Fixtures use `Lender A` / `Lender B`, synthetic identifiers and INR amounts.
     - A hand-written `expected_canonical(shape, subject)` gives the values the suite compares, without calling Java.
     - The module never edits `sample()`.
6. **Suite** `scripts/e2e_india_adapters_1.py`, registered after `e2e_data_sources_config` (`run_regression.py:304`). `e2e_lifecycle_rekyc` (`:336`) stays LAST (checked at `:382`).
   - **Stack.** Private config + counterparty + origination, in the `e2e_data_sources_config.py:437-453` shape: `HELIX_DATA_EGRESS_ALLOWED_HOSTS=127.0.0.1` on counterparty, the stub and the shapes on an OS-assigned port. Probe codes are `WIRE_E2E_<D>` (mapped) and `WIREC_E2E_<D>` (the canonical twin), all governed maker-checker.
   - **Sections and what each asserts:**
     1. **The catalogue.** `GET .../wire-mappings` lists exactly the four codes, each `synthetic: true`, with domain, versions, `sends` and `requiresOneOf`.
     2. **The validator.** An unknown code, a code of another domain, a non-string and a blank are each 400 at submit. Approval runs the same `gate()` (`MasterController.java:141`): a valid mapped record is approved by a second person (maker ≠ checker, self-approval 403). Nothing is left pending. An approved wire provider with no baseUrl is still 400.
     3. **The reference seeds** (Tier 2). Four providers: approved false, connected false, illustrative true, `wireMapping` named, callable false with blockers "not approved" and "not connected (no endpoint)" (the texts at `ExternalDataViews.java:68-69`). The seeded routing for the four domains is unchanged (`order[0] == STUB_<D>`, the reference provider in no order). An explicit `providerCode` fetch of each is 409 `EXTERNAL_DATA_PROVIDER_NOT_APPROVED` with zero stub hits, a NOT_APPROVED call row stating `wireMapping`, and unmetered.
     4. **Egress.** An approved mapped provider on `localhost` (not on the DATA list) is 409 `EXTERNAL_DATA_EGRESS_REFUSED`, with `DATA_EGRESS_REFUSED` on the trail and zero hits.
     5. **Minimisation, per domain.**
        - The recorded wire request holds only the shape's envelope plus the mapping's `sends` keys.
        - The counterparty's other identifiers, its `legalName` and its `cpsReference` appear NOWHERE in the raw request bytes (byte search).
        - The call row's `requestSha256` equals the stub's sha of those bytes.
        - A counterparty with no CIN and no registration number, on the registry mapping, is 409 `EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE`: zero hits, unmetered, a `SUBJECT_INCOMPLETE` row.
     6. **Equivalence, per domain.**
        - The mapped provider and its canonical twin serve one fixture to two counterparties. The landed records' `data`, `summary`, `resultStatus`, `asOf` and `providerReference` are equal.
        - Hand-computed spot values hold: `S1` → `SMA-1`, `dd-MM-yyyy` → ISO, `MMyyyy` → yyyy-MM, and amounts equal to the fixture's.
        - The mapped record and call state `wireMapping` `<code>@1`; the twin's record view has NO `wireMapping` key.
        - The evidence document's sha equals the sha of the WIRE bytes the stub sent.
     7. **NO_RECORD.** Wire `res.cd 04` lands `NO_RECORD`, a stated absence. HTTP 404 (`notfound`) is `REJECTED_BY_PROVIDER`, NOT_STATED, and the chain stops: the canonical twin next in a probe order gets zero hits.
     8. **Unusable 200s.** For each of `wire_error`, `unknown_code`, `wire_v2`, `wrong_request`, `unit_scaled`, `bad_date` and `no_ref`:
        - the call is INVALID_RESPONSE and metered;
        - its message names the field path and the mapping code and contains NEITHER the planted token NOR any fixture value;
        - the probe order's canonical twin answers, with `fallbackUsed` true and `EXTERNAL_DATA_FALLBACK_USED`.
     9. **Evidence first.** `eicar` on the wire route is `EVIDENCE_QUARANTINED`: no record, NOT_STATED.
     10. **Replay.** Two fetches answered with the same `res.ref` and the same fixture (the stub's `reference` per prefix; the wire bytes still differ, since `hdr.msgId` echoes each request) are DUPLICATE the second time: one record, the key `XDATA/MCA/WIRE_E2E_MCA/<res.ref>` in the D3 shape (the reference, not a sha). Both evidence documents are kept, each with its own wire bytes' sha.
     11. **GSTN through origination.** `ofetch` with the mapped GSTN provider lands in origination with yyyy-MM periods and `evidenceSha256` = the wire bytes' sha. The application's spread and its `GET /origination/api/applications/{ref}/locks` are byte-identical before and after.
     12. **Read-time re-check.**
         - Stop the stack with `keep_data=True`, rewrite one approved mapped provider's stored payload in the private config store to an unknown code, and start again.
         - The fetch is 409 `EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN` with zero hits, and the providers view lists the blocker.
         - This is the line that holds when a release drops a mapping.
     13. **Canonical unchanged.** A `STUB_`-shaped canonical probe's request still has the top-level keys `contract, requestId, domain, providerCode, licenceReference, requestedAt, subject` in that order, with its subject keys as before. Every canonical provider view has no `wireMapping` key.
     14. **Nothing of record moves.**
         - `master_snapshot` (`e2e_connector_hub.py:180`) is byte-identical for every counterparty across every step.
         - Other domains' facts of record are unchanged.
         - There are no AI-actor audit events.
         - Every probe provider is set `approved:false`, `baseUrl ""`, `host ""` in `finally`, and the probe order is restored.
     15. **Config down.** Terminate config as at `e2e_data_sources_config.py:420-429`. A mapped fetch is 502 (or the fail-closed directory's 403) with zero hits.
     16. **Rows present.** `migration_proof` in the `e2e_org_hierarchy.py:338` shape for `external_data_calls` and `external_data_records`. Boot a private counterparty at `--spring.flyway.target=109.390`, read the FLOOR store's column list of each table, copy this suite's own landed rows over those columns only, then boot at the head. Expect `wire_mapping` present and NULL on every copied row, every floor column of every row identical, and `flyway_ok(109.500)`. Compare over the floor's columns, never the head's: after the merge U3 lane d's `V109.491` adds `aa_consent_ref` to `external_data_calls` too.
   - **Also run unchanged:** `e2e_connector_hub`, `e2e_data_sources_config`, `e2e_bahrain_pack`, `e2e_base_posture`, `e2e_smoke` and `scripts/airgap_check.py`.
   - **Docs.** A new `#### 2d-W. Provider wire mappings (U3 lane e)` immediately before `### 2e.` (`docs/INTEGRATIONS.md:401`). It covers what is code and what is configuration, the four synthetic mappings, how a bank adds a real one (an adapter in the catalogue on base, with a licence the bank holds; see Q1), the refusals, and the provenance.
7. **Reference provider seeds** (Tier 2). New `config-service/.../seed/ExternalDataWireSeeder.java`, `@Order(48)`, in the `DocumentAiDepthSeeder` shape: absent-only, `populatedBeforeThisBoot`, `seedIfAbsent(type, key, null, payload, rollout)`.
   - **Records:** `REF_MCA_WIRE`, `REF_BUREAU_WIRE` (CIBIL), `REF_CRILC_WIRE`, `REF_GSTN_WIRE`. Each is global (no jurisdiction, as the STUB seeds are).
   - **Payload:** `providerName` "Synthetic <domain label> wire reference — not a licensed provider", `domain`, `wireMapping`, `baseUrl ""`, `host ""`, `path "/wire/<shape>"`, `coverage` "Synthetic reference shape; no licence held", quota 100 / MONTH, `unitCost` 0, `currency` INR, `refreshDays` 30, `approved:false`, `illustrative:true`, `contractVersion "1"`.
   - **Validation:** each payload goes through `ExternalDataMasterValidator.validate` (injected) BEFORE `seedIfAbsent`. A refused one stays absent and is logged. No `MasterSeeder.java` edit.
   - **Routing:** none seeded or changed.
   - **Base posture:** ILLUSTRATIVE (`e2e_base_posture.py:134`), so no `in-force.d` file.
8. **Routing overlay** (Tier 3). New `config/overlays/india-wire-reference/manifest.json` (`helix.overlay/1`, the `config/overlays/demo/manifest.json` shape, `illustrative: true`, `stages: ["uat"]`).
   - One `master-patch` per domain on `EXTERNAL_DATA_ROUTING/<D>` (global, no jurisdiction): `{"op": "list-add", "path": "/order", "value": "<REF>"}` with `<REF>` = `REF_MCA_WIRE`, `REF_BUREAU_WIRE` (CIBIL), `REF_CRILC_WIRE`, `REF_GSTN_WIRE`, then one `master-approve`. `list-add` appends and keeps whatever order the bank holds (`apply_overlay.py:128-168`); a `merge` would overwrite it.
   - It depends on item 7: cut item 8 whenever item 7 is cut (the order would name a provider that does not exist).
   - Applying it changes nothing callable: both providers stay unapproved.
   - Prove it with `python3 scripts/apply_overlay.py --validate config/overlays/india-wire-reference/manifest.json` (exit 0) in section 3. It is never applied on base.
9. **Screens** (Tier 4).
   - `DataConnectors.tsx`: a "Wire mapping" column after `domainLabel` (`:41`), reading `wireMapping` when stated or "Canonical contract" when not. A read-only "Wire mappings" fold lists the catalogue in a `DataTable`, with a `StatusChip` "SYNTHETIC" and the plain line "Synthetic reference shapes — not a licensed provider" when `synthetic`. No `DeterministicBadge`: UI-CONTRACT §3.1 (`docs/UI-CONTRACT.md:113`) forbids it on provider state, and a catalogue entry is not a figure.
   - `ExternalDataPanel.tsx`: one `KeyValue` item directly after the record's "Evidence" row (`:140`) states the wire mapping only when the record does.
   - `api.ts`: `wireMappings` inside `externalData` directly after `usage` (`:811`).
   - Rules: values through `ValueView`, headers through `DataTable` (so `term()`), no raw JSON. Run `ui-contract-lint --strict` on both files, then `browser_smoke.mjs` and `ui_contract_sweep.mjs`. The new texts stay English (`i18n-unreached-texts.mjs` lists them); this lane adds no `ar:` namespace.

**Suites.** `scripts/e2e_india_adapters_1.py`. No browser suite of its own; if item 9 ships, `browser_smoke.mjs` and `ui_contract_sweep.mjs` cover it.

**Shared files: lane e's anchors** (verbatim; see "Coordination" in the common brief).
- **`ExternalDataHub.java`.** H1 before `:413`, H2 inside `requestBody` (`:1256`), H3 after `:573`, H4 as ONE line in the `Attempt` constructor after `:874` plus `callView` / `recordView` / `provenance` and the landing record build (`:752-777`). U3 lane d (the AA consent lifecycle) edits this file too, and merges first. Lane e owns the BODY of `requestBody` (`:1256-1272`): H2 is its first statement, and the signature does not change. Lane e stays out of:
  - `fetch` / `retrieve` (`:149-201`), the `run` signature (`:339`), the line lane d adds directly after the `Attempt` construction (`:380`), `subject()` (`:1118-1127`), `reserve` / `releaseIfUnfinished` (`:483-523`);
  - the `Attempt` class's field list: lane d adds ONE field directly after `:857`. Lane e's constructor line goes after `:874`, so `:858-873` stay unchanged by both lanes;
  - the request call site and the reserve call and throw (`:443-448`), where lane d wraps `requestBody(...)` to add its AA `fiRequest`;
  - the `else` branch of `callReserved` (`:578-582`), where lane d checks an AA answer against its consent. H3 is ONE line between `:573` and `:574`, and `:574-577` stay unchanged by both lanes;
  - the handover line lane d adds after `:714` (`contractVersion`). Lane e's handover edit is only the `EXTERNAL_DATA_FETCHED` detail (`:702-708`) and the `provenance` body (`:1109-1114`).
  - Lane d's `withFiRequest` wrap at `:443` reads AA request bytes back as the canonical request contract. This lane ships no AA mapping, and `ExternalDataWires.problem` refuses an AA provider naming any mapping (no mapping of that domain), so the wrap never sees wire bytes.
- **`ExternalDataRegistry.java`:** the `Provider` record's last component, `toProvider` `:200`, `view()` `:71-98`.
- **`ExternalDataViews.java`:** one blocker line after `:70`.
- **`ExternalDataController.java`:** one GET after `:92` (the end of `domains()`).
- **`ExternalDataCall.java` / `ExternalDataRecord.java`:** one field each.
- **`ExternalDataMasterValidator.java`:** one block between `:117` and `:151`. Lane e is its only U3 editor: lane d's `AA_CONSENT_POLICY` validator is a new helix-common class hooked in `MasterController.gate()`.
- **`scripts/external_data_stub.py`:** after `:61`, and before `:265`.
- **`scripts/run_regression.py`:** after `:304`.
- **`docs/INTEGRATIONS.md`:** before `:401`. Lane d anchors its AA text at `:254`, after `:262` and at `:284-292`; lane c adds one paragraph after `:327`; neither is near `:401`.
- **`frontend/src/pages/ExternalDataPanel.tsx` (Tier 4):** one item in the record's `KeyValue` list directly after the "Evidence" row (`:140`). Lane d mounts its consent panel after `:131` and edits `:56` / `:71`.
- **No consent handle on a non-AA request.** After lane d merges, a `consentHandle` sent with any domain but AA is 400 `AA_CONSENT_HANDLE_NOT_FOR_DOMAIN`. This lane's suite never sends one (GSTN included), so it passes before and after the merge.
- **`frontend/src/pages/DataConnectors.tsx`** and **`frontend/src/api.ts`:** after `:811`.
- **New files:** `helix-common/.../ingest/wire/*`, both `V109.500` files, `ExternalDataWireSeeder.java`, `external_data_wire_shapes.py`, `e2e_india_adapters_1.py`, `config/overlays/india-wire-reference/manifest.json`, `docs/handoff/u3-lane-e.md`.

**Do NOT edit:**
- `MasterSeeder.java`, `MasterDataService.java`, `MasterController.java` (already hooked at `:141`), `CLAUDE.md` and any `application.yml`.
- `scripts/run-all.sh`, `scripts/_ai_safety_harness.py`, `scripts/e2e_smoke.py`, `scripts/e2e_connector_hub.py` and `scripts/e2e_data_sources_config.py` (run both unchanged).
- The stub's `sample()` and its existing modes.
- `CounterpartyDomainConnectors.java`, `FinancialDataConnectors.java` and `GovernedConnectors.java`: the canonical shapes are the contract.
- Origination `extdata/`, `ExternalDataHttp.java`, `ExternalData.java` and `ExternalDataDomains.java`.
- `airgap_check.py` (no new outbound path) and `docs/HTTP-CLIENT-INVENTORY.md` (no new client).
- Everything U2 lane a owns (common brief, Revision 2).
- U2 lane d's `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md` and the PAN_VERIFY / CKYC domain data.
- The FinExtract ICON template.

**Mutation proofs** (each run on a throwaway stack and reverted; state the failing case in the handoff):
- send the full subject on a mapped provider (section 5's byte search fails);
- compute the request sha over the canonical body (5's sha equality fails);
- translate before `storeEvidence`, and land a quarantined answer (9 fails);
- read an unknown `res.cd` as FOUND (8 `unknown_code` fails);
- read HTTP 404 as NO_RECORD (7 fails);
- put the offending value in an `InvalidResponse` message (8's planted-token check fails);
- skip the `hdr.msgId` check (8 `wrong_request` fails);
- multiply by a stated `unit` (8 `unit_scaled` and 6's amounts fail);
- drop the registry re-check in H1 (12 sends a byte);
- drop the domain test in `ExternalDataWires.problem` (2's domain-mismatch 400 fails);
- write `wireMapping: null` into every view (13's canonical-view check fails);
- seed `approved:true` (3 fails, and so does `e2e_base_posture`);
- declare the column `DEFAULT ''` (16's NULL check fails).
- accept a blank `res.ref` (8 `no_ref` fails, and 10's key is a sha);
- stamp `wireMapping` in H1 instead of the `Attempt` constructor (3's NOT_APPROVED row states no `wireMapping`).

**Decisions taken (conservative defaults).**
1. A wire format is CODE in a closed helix-common catalogue, selected by `wireMapping`. It is never a declarative mapping master, a script, an expression language or a code table in a master.
2. Everything on base is synthetic and labelled so: `SYNTH_` codes, `synthetic: true`, invented field names. No licensed schema, host or credential.
3. JSON over POST only, through the existing HTTP client: no new header, no authentication, no redirects. XML, GET, multipart and signed requests are follow-ups.
4. Code translation is through closed tables. An unknown or absent code makes the answer unusable (INVALID_RESPONSE, metered, the next provider tried), never a guess.
5. Amounts are read verbatim. A wire that states any unit but 1 is refused, never scaled.
6. A date is read in the one format its shape declares; anything else is refused.
7. Only an explicit no-hit inside a 200 is NO_RECORD. An HTTP 404 stays REJECTED and stops the chain, as every 4xx does today.
8. An error inside a 200 and a request-id mismatch are INVALID_RESPONSE.
9. Wire refusal and translation messages name a field path and a mapping code, never a value or the body.
10. The evidence is the wire bytes. The record holds the canonical translation. The idempotency key is unchanged code: `XDATA/<domain>/<provider>/<providerReference>`, the reference coming from `res.ref`. Because the wire bytes differ on every request (`hdr.msgId`, `hdr.ts`), the sha fallback for a blank reference would never de-duplicate, so every mapping REQUIRES `res.ref` (a missing one is INVALID_RESPONSE). The canonical contract keeps `providerReference` optional, unchanged.
11. Origination is unchanged: the GSTN hand-over carries the canonical payload.
12. Only mapped providers send a minimised subject. Canonical providers keep their request byte-identical (U2 lane d's open question stays open for them, Q5).
13. A missing required identifier is refused before sending (`SUBJECT_INCOMPLETE`, unmetered) and the chain continues. It is never a request with nulls.
14. Seeded routing never changes. The reference providers are reachable only by explicit `providerCode` or a bank's own maker-checker routing change, or the uat-only overlay.
15. The reference providers are global, unapproved, unconnected and illustrative, so there is no in-force declaration.
16. No new ProtectedAction, egress channel, HTTP client, lock or audit event type. `external-data-fetch` is unchanged.
17. A mapping names exactly one domain code. U4e adds litigation, news, real-time screening and consumer-bureau mappings through the same interface.

**Open questions** (for the owner; the defaults above apply until answered).
- **Q1. Licensed wire schemas.** R1 keeps code off client branches, and this lane keeps licensed schemas out of the repo. How should a real provider's adapter arrive? Options: (a) written on base from the provider's public or bank-licensed specification once the bank confirms that publishing the field mapping is permitted; (b) delivered by the provider as a reviewed contribution; (c) the bank's own integration layer translating to the canonical contract, so Helix needs no adapter for that provider.
- **Q2. Credentials.** A real provider needs authentication. Where does that credential live? The default is nowhere in this lane. A follow-up could add a secret REFERENCE on the provider record, resolved from the deployment's secret store, never stored in a master.
- **Q3. Declarative mappings.** Should a later week add a governed, maker-checker mapping master for simple field renames, with code adapters kept for code tables and envelopes?
- **Q4. Units.** Some providers report amounts in a multiple: thousands, or the Indian lakh / crore units. Should an adapter scale a declared unit, with the unit recorded on the record, or keep refusing?
- **Q5.** Should canonical providers also send only the identifiers a domain needs? This is U2 lane d's subject-keys question, and it would change canonical request bytes.
- **Q6.** Should the routing overlay stay on base (uat-only, illustrative), or live only on a `client/<name>` branch?

**Cut lines.** These are the tier list above. Items 2 and 3 are one unit, and the item 2 fallback (refuse every `wireMapping`) is the safety net if item 3 is cut. Item 7 cut → no reference record; item 8 cut → no overlay file; item 9 cut → API only.

**Risks.**
- **Migration order.** Lane d's counterparty `V109.490` / `V109.491` sort below `V109.500`. A store that applied `V109.500` before lane d merged will refuse to boot on lane d's migrations (`out-of-order` false, `validate-on-migrate` true). The integrator merges lane d before lane e AND runs the merged regression on a fresh data directory; the week reaches `main` as one pull request (common brief, "Migration blocks"). Lane e's own stores are private and disposable. Its rows-present proof boots at the floor (`109.390`), never at a sibling lane's version, so it holds after the merge too.
- **Shared library.** A helix-common change needs `mvn -DskipTests clean package`. Verify the deployed catalogue with the `javap` recipe on `ExternalDataWires`.
- **`ExternalDataHub.java`** is co-edited with lane d (anchors above). Lane c reads record views, which gain a key only for mapped records.
- **The merged `external_data_calls` has two new columns** (lane d's `aa_consent_ref`, this lane's `wire_mapping`). §16 compares over the floor's columns so it holds on either branch and after the merge.

**Proposed CLAUDE.md text:** one bullet after "The hub's domains are a governed master, not code". U2 lane d proposes its IN-RBI bullet at the same place and merges first, so lane e's bullet goes after U2 lane d's:

> **"A provider's wire format is a closed catalogue in code, selected by the provider record."** helix-common `ingest/wire/ExternalDataWires`; `EXTERNAL_DATA_PROVIDER.wireMapping`, validated at submit, approval and registry read (400; 409 `EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN`). The mapping sends only its declared identifiers (409 `EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE`) and translates to the canonical response only after the evidence passes quarantine. Unknown codes, units, versions or request echoes are INVALID_RESPONSE naming a field path, never a value. Provenance is `wire_mapping`. Base ships synthetic mappings only; no host, credential or licensed schema (`e2e_india_adapters_1`).

## Verification notes

Checked against the U2 integration tree (HEAD `e280987e`), every cited file:line opened. Changes made by the verifier:

1. **H4 could not state a NOT_APPROVED row.** The `NOT_APPROVED` refusal (`ExternalDataHub.java:394`) runs before H1 (`:413`), so a stamp in H1 never reached §3's row. The stamp moved to the `Attempt` constructor, one line after `:874` (the constructor receives `p`, `:859-860`); the bare code is stamped when the mapping is unknown.
2. **The idempotency key is the provider's reference, not the wire sha.** `ExternalData.idempotencyKey` uses the sha only for a blank reference (`ExternalData.java:144-146`). Since wire bytes carry `msgId` / `ts`, a blank-reference wire answer would never de-duplicate. Decision 10 rewritten; `res.ref` is now required (new mode `no_ref` in §8); §10 now asserts the reference key.
3. **No DeterministicBadge on the catalogue** (`docs/UI-CONTRACT.md:113` forbids it on provider state); a `StatusChip` "SYNTHETIC" instead.
4. **The overlay** used a whole-order set and a non-existent `REF_CIBIL_WIRE` code. It is now `list-add` on `/order` (`apply_overlay.py:128-168`) with the four real codes, and is cut together with item 7.
5. **§16 rows-present** now compares over the floor's columns: after the merge lane d's `V109.491` adds `aa_consent_ref` to `external_data_calls`.
6. **Anchors corrected.** The `/wire-mappings` GET goes after `domains()` (`ExternalDataController.java:89-92`), not between its annotation and method; the blocker text is "not connected (no endpoint)" (`ExternalDataViews.java:69`); the `EXTERNAL_DATA_FETCHED` detail is `:702-708`; `idempotencyKey` `:138-149`; `DataConnectors.tsx:38-58`; `Masters.tsx:167-172`. Lane d's `Attempt` field (after `:857`) and its line after `:380` are added to "stays out of".
7. **Stub wire branch** now requires a prefix (`len(parts) >= 3`), since modes, delays and references are keyed by it (`external_data_stub.py:264-279`).
8. Confirmed unchanged and correct: the validator hook (`MasterController.java:141`, `gate()` `:103`), the single `Provider` construction (`ExternalDataRegistry.java:200`, none elsewhere), `personScreening` view pattern (`ExternalDataDomains.java:158`), the entity anchors (`ExternalDataCall.java:120`, `ExternalDataRecord.java:90`), `e2e_base_posture.py:134` / `:346-347`, the `V109.180` pair, the floors (`V109.390`), seeder order 48, and that only `Domain.AA` lists `consentHandle` (`ExternalData.java:63-64`), so lane d's `AA_CONSENT_HANDLE_NOT_FOR_DOMAIN` never fires on this lane's requests.

Residual risks: the `V109.500` > `V109.490` / `V109.491` ordering holds only if lanes d and e reach `main` in one pull request; the four mappings are synthetic, so real-provider behaviour (authentication, XML, units, Q1–Q4) is untested by design; H1's subject check runs on the subject `subject()` builds, which lane d narrows only for AA.
