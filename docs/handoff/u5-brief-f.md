# Fast build, week U5, lane f: brief

Read the U5 common brief (`docs/handoff/u5-brief-common.md`) first. Its rules bind this lane, and so do the rules it carries forward from `docs/handoff/u3-brief-common.md`. Where this brief and the common brief differ, the common brief wins; record the difference in your handoff §6.

**Lane f: image forensics and propensity.** It has two independent parts, which ship or are cut separately:
- **JPEG / PNG tamper indicators.**
  - A new helix-common analyser, `ImageForensics`, sits beside `PdfForensics` in `dms/integrity`. It reads the file's own bytes: JPEG markers, EXIF, XMP and the Photoshop resource block; PNG chunks, CRCs and text chunks.
  - Its findings are E1 findings like every other: advisory, with evidence, never a verdict. They are stamped `audit.engine` through the existing `DOCUMENT_INTEGRITY_CHECKED` event. A named person who is not the uploader dispositions an open one. Only a quarantine (malware) stops a document being served, and no image finding is blocking.
  - Every detector is deterministic. There is no model, no pixel decoding in Tiers 1–2 and no new dependency.
  - The stored bytes never change.
- **A governed propensity factor.**
  - `OPPORTUNITY_SCORING` (F4) gains an OPTIONAL positive factor, `PROPENSITY`, with a closed grammar in helix-common `OpportunityScoringPolicy` (one validator: config's gate and decision's read).
  - Its signal combines two components with governed shares:
    - **repeat borrowing:** sanctioned applications origination holds for the obligor in a lookback;
    - **approach response:** verified conversions ÷ approaches recorded on decision's own `opportunity_actions`.
  - Each component states its facts and the read it came from. A component with no data is NOT_STATED and contributes 0. Shares are never renormalised.
  - It is deterministic and advisory, it contacts no one, and it is not an opportunity type an RM can act on.

**No figure moves, and as shipped the propensity part changes no answer.**
- `OpportunityScoringPolicy.defaults()` and the seed are unchanged and name no `PROPENSITY`. So every book, score, band, suggestion and action snapshot is byte-identical until a bank adds the factor by maker-checker. Adding it also means rebalancing the positive weights to 100.
- The image part changes integrity reports only, and only for files that start with a PNG or JPEG signature (Decision D9 lists every changed output).
- The rating, price, capital, ECL, booked exposure, routing, decisions, limits, application status, document serving and extraction are byte-identical.

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u5-f-image-forensics-propensity`, cut from `<cut>`.
- **Services:**
  - helix-common: `dms/integrity` and `policy`. This needs `mvn -DskipTests clean package`, because every service embeds helix-common.
  - decision-service: the scorer.
  - frontend: one filter line.
  - scripts and docs.
  - config-service gets no source edit: its `OpportunityScoringValidator` calls the helix-common rule unchanged. origination and counterparty get no source edit either: they run the new analyser through helix-common.
- **Migration block:** decision `V99.8.630`–`V99.8.639`. **None is expected** (Decision D1). The block is stated unused in the handoff and is lost.
- **Config seeder:** `@Order(62)` is reserved for this lane and **not used**: nothing is seeded (D1, D10).
- **Suites:**
  - `e2e_image_forensics` (new; a private stack). It is registered directly after `e2e_document_integrity`.
  - `e2e_rm_opportunities` (extended by section 6b; shared stack).
- **Handoff:** `docs/handoff/u5-lane-f.md`.
- **Depends on:** nothing. It reads E1 (`dms/integrity`) and F4 (`/api/opportunities`) as they stand on `<cut>`.

## What exists already

Anchors were verified on product/base `cd91fc72` (`/home/user/CPS-LOS-base`). Re-check each one verbatim at `<cut>`. Every line cited here was opened.

- **Floors.** Both lines of every service, `db/migration` and `db/migration-postgres`, sorted numerically:

  | Service | Floor (both lines) | Lane f block |
  |---|---|---|
  | decision | `V99.8.450` | `V99.8.630`–`V99.8.639` (none expected) |
  | config | `V2.290` | none |
  | counterparty | `V109.390` | none |
  | origination | `V106.390` | none |
  | portfolio | `V1.281` | none |
  | risk | `V109.120` | none |
  | workflow | `V1.310` | none |
  | limit | `V2.410` | none |
  | copilot | `V1.120` | none |

  The decision block is strictly above its floor and above U3's (460–519) and U3b / U4's (470–479, 520–579) blocks. If a migration proves necessary after all (D1), take decision `V99.8.630` with its PostgreSQL twin and a rows-present proof. Never go below.
- **Seeder orders (config).** In use: 20 (×4), 21 (×4), 22 (×2), 23–26, 27 (×2), 28, 29 (×2), 30–37, 40, 42, 43, 60. decision-service has no ordered seeder. U3 claims 44–49 and U4 claims 50–55. Lane f's 62 stays unused.
- **The one integrity call site.**
  - `DocumentStoreService.java:110-116` runs `checks.check(saved, content)` (`:115`) on every store, in the store's transaction. It is the only caller of `DocumentIntegrityService.check` in the tree (grep).
  - **So a document stored before this lane keeps its report.** Nothing re-checks old documents (D8).
- **The tamper branch** (`helix-common/.../dms/integrity/DocumentIntegrityService.java`).
  - `:41-42` (javadoc): `<li><b>Tamper indicators</b> ({@link PdfForensics}, PDFs): incremental updates, ...`.
  - `:96-97`: `@Transactional` / `public DocumentIntegrityReport check(StoredDocument doc, byte[] content) {`.
  - `:100`: `checks` is ONE `LinkedHashMap` for every check. The malware entry is put at `:101-106`, the tamper entry in the branch below, the certificate at `:162-167` (after the text read `:158-161`) and the validity read at `:168-175`. The whole map is the report's one `checks` column (see "The finding contract").
  - `:140-143`: an INFECTED file sets `checks.put("tamper", "NOT_RUN — the document is quarantined");`.
  - `:146-157`, the branch this lane extends (`:144` is `} else {`, `:145` is the `try {` whose catch is `:176-180`; neither line changes):
    ```java
    boolean pdf = DocumentText.isPdf(doc.getFilename(), doc.getContentType(), content);
    if (pdf) {
        PdfForensics.Report f = PdfForensics.analyse(content);
        drafts.addAll(f.findings());
        Map<String, Object> t = new LinkedHashMap<>();
        t.put("coverage", f.coverage());
        t.put("summary", f.summary());
        checks.put("tamper", t);
    } else {
        checks.put("tamper", "NOT_APPLICABLE — the tamper indicators read PDF structure; this is "
                + (doc.getContentType() == null ? "not a PDF" : doc.getContentType()));
    }
    ```
    `pdf` is not read again after `:147` (awk over `:96-246`).
  - `:176-180`: any `RuntimeException` in the branch becomes one INFO `INTEGRITY_CHECK_INCOMPLETE` (category CHECK).
  - `:217`: `f.setStatus("INFO".equals(d.severity()) && !d.blocking() ? "NOTED" : "OPEN");`.
  - `:236-242`: `DOCUMENT_INTEGRITY_CHECKED` (`audit.engine`) carries `findings` = every finding code.
  - `:249-266` `refresh`, the status ladder: REJECTED, QUARANTINED (blocking + OPEN), FINDINGS_OPEN (any OPEN), REVIEWED (any ACCEPTED), NOTES_ONLY (any finding), else NO_FINDINGS.
  - `:396-409` `refusal`: only REJECTED or QUARANTINED is refused.
  - The disposition (`:441-526`) applies these rules, in this order:
    1. `requirePerson` before the transaction (`:444`, `:528`);
    2. X-Actor 400 (`:450`);
    3. ACCEPT / REJECT_DOCUMENT (`:453-454`);
    4. a reason under 5 characters (stripped) 400 (`:456-457`);
    5. disposer ≠ uploader 403 (`:463-466`);
    6. `MALWARE_NOT_ACCEPTABLE` 409 (`:485`, MALWARE category only);
    7. `FINDING_NOT_OPEN` 409 (`:489`).

    The lane reuses all of it unchanged.
- **The PDF analyser to sit beside** (`PdfForensics.java`).
  - `:43` `static final Duration MODIFIED_TOLERANCE = Duration.ofHours(24);`.
  - `:46-48` `EDITOR_PRODUCERS` (a lower-case code list).
  - `:68` `public record Report(List<IntegrityFindingDraft> findings, Map<String, Object> summary, String coverage)`.
  - `:75-80` `analyse(byte[])` returns `NOT_APPLICABLE` on empty input. `:262-276` coverage FULL / PARTIAL, and a catch-all that returns INFO `INTEGRITY_CHECK_INCOMPLETE` with `INCOMPLETE`.
  - The severity calibration this lane mirrors:
    - `PDF_MODIFIED_BEFORE_CREATED` / `PDF_METADATA_DATE_MISMATCH` are WARN (`:509`, `:515`);
    - `PDF_PRODUCER_CHANGED` is WARN (`:528`);
    - `PDF_EDITOR_PRODUCER` is INFO (`:533-538`);
    - `PDF_INCREMENTAL_UPDATE` is WARN (`:123`).
- **The finding contract.**
  - `IntegrityFindingDraft.java:18-24`: `(category MALWARE|TAMPER|CERTIFICATE|VALIDITY|CHECK, code, severity INFO|WARN|HIGH, title, evidence, blocking)`. `of(...)` is non-blocking.
  - `DocumentIntegrityFinding.java`: category length 20 (`:39-40`), code 60 (`:42-43`), evidence a `MapConverter` JSON of length 4000 (`:51-53`). `DocumentIntegrityReport.java:89-90`: checks of length 2000.
  - The lengths are declared only. SQLite's varchar does not enforce them, and the PostgreSQL twins are `text`. **So the analyser caps its own output** (item 1), and no migration is needed.
  - The 2000 characters are for the WHOLE `checks` map (malware + tamper + certificate + validity, `:100-175`), not for the tamper entry alone. The other three entries take roughly 400–500 characters on an image today (the lane measures them on the clean fixtures and records the figure in the handoff). So the tamper entry's own budget is 1400 (item 1), and the suite measures the whole map (item 5, "Shape").
- **Detection today.** `DocumentText.java:43-47` `isPdf` is true by declared type, by file name, or by the `%PDF-` magic. Nothing detects an image: a PNG or JPEG goes to the `NOT_APPLICABLE` string. A JPEG named `*.pdf` goes to `PdfForensics`, which finds no structure and states nothing about it.
- **Who reads an integrity status.**
  - Only the refusal gates anything: `DocIntelligenceService.java:98`, `CollateralIntelligenceService.java:189` and `CrossLingualService.java:129` call `refusalFor`.
  - `NO_FINDINGS` / `NOTES_ONLY` / `FINDINGS_OPEN` appear only in the UI's chip tones (`frontend/src/ui.tsx:171`, `:194`, `:224`; `pages/doc-integrity.tsx:47`).
  - **So a WARN image finding changes no serving, extraction or routing.**
- **The UI already renders any finding.** In `pages/doc-integrity.tsx`, evidence goes through `ValueView` (`:111`), the checks through `ValueView` (`:164`), and `chipFor` (`:35-57`) covers every status. The doc comment at `:5` says "PDF tamper indicators". No UI code change is needed.
- **Image uploads in existing suites** (a Python check run offline over each literal, read only):
  - `e2e_scanned_ocr.py:64` (8 uploads) and `e2e_cross_lingual.py:178`: a 69-byte "1×1 PNG". IHDR's CRC is valid, but its IDAT declares 13 bytes and the file ends one byte short. The chunk walk breaks, so it is **malformed, not tampered**.
  - `e2e_doc_ocr.py:373` and `e2e_collateral_upload.py:330`: IHDR, then a garbage length (`0x00010203`). The walk breaks.
  - `e2e_policy_library.py:413` and `e2e_prompt_injection.py:414`: the PNG signature followed by zeros, so the first chunk type is not four letters.
  - `e2e_dms_crm.py:125`: the PNG signature followed by text.
  - `e2e_customer_portal.py:254`: `\x89PNG\r\n` with no `\x1a\n`. This is not a PNG signature, so the file stays NOT_APPLICABLE.
  - `e2e_cam_guardrails.py:721-723`: a 66-byte hex PNG through `H.upload` to origination. IHDR's CRC is valid, the IDAT's stored CRC is `0` (computed `85538d26`), and the walk then reads the IEND CRC as a chunk header whose length runs past the file. The walk breaks, so it lands in `IMG_STRUCTURE_UNREADABLE` (NOTES_ONLY) like the rest, with no CRC finding (D4). The suite asserts AI CAM's screen-incomplete hold, which reads no integrity status.
  - `e2e_scanned_ocr.py` part C (`run_c` `:513-525`, images from `draw()` `:413-434`): **well-formed** Pillow PNGs (IHDR, consecutive IDATs, IEND; no text chunks), 12 uploads through `H.upload`, run only when Pillow and tesseract are installed. They read `NO_FINDINGS` before and after this lane; only their `checks.tamper` changes, from the NOT_APPLICABLE string to `{coverage: FULL, summary}`. These are the only well-formed images any existing suite stores.
  - No suite uploads a JPEG to the DMS. `e2e_branding.py:149` is a data URI, not a DMS store. (`draw()`'s noisy stratum round-trips through an in-memory JPEG but uploads the PNG.)
  - **No suite asserts an image's integrity status.** `NO_FINDINGS` / `FINDINGS_OPEN` are asserted only on PDFs, in `e2e_document_integrity.py` and `e2e_individuals_privacy.py`. No suite reads `checks.tamper` (grep over `scripts/` and `frontend/`).
- **The E1 suite to copy** (`scripts/e2e_document_integrity.py`).
  - Helpers: `raw_get` `:63`, `dms_store` `:76`, `integrity` `:82`, `codes` / `finding` `:86-94`, `sha` `:97`. Hand-built PDFs `:101-205`, with no dependency.
  - `main()` `:210-229`: `H.Canary()`, `H.Stack(["counterparty", "origination"], {}, "integrity", per_service_env=per)`. The `per_service_env` map is how that suite sets its scanner / UDIN properties per service; copy the shape, not its values.
  - `run()` `:232-243`: `H.make_counterparty`, an application, and `app_before = H.canon(...)`.
  - Most of its cases store through `H.upload` (`_ai_safety_harness.py:124`, the application-document upload, which answers the document row with its `extractionMethod`); `dms_store` is the direct DMS store used for the counterparty case.
  - Disposition calls go to `/api/documents/integrity/findings/{id}/disposition` (`:280-289`).
- **The scoring policy** (helix-common `policy/OpportunityScoringPolicy.java`, 159 lines).
  - Constants: `:36-40` the five factor names, `:43-44` `POSITIVE_FACTORS` (four), `:45-46` `ALL_FACTORS` (five).
  - `defaults()` `:52-65`: weights 30 / 25 / 25 / 20, CONDUCT_EWS penalty 40, bands, and `valueChainLeads` OFF (`:63`).
  - `validate()` `:68-137`:
    - `:75-79`: the unknown factor, "is not a known factor (one of …)".
    - `:80-93`: the positive loop, where each factor is required with a weight of 0–100.
    - `:94-96`: "the positive factor weights must sum to 100 (they sum to …)".
    - `:97-111`: the per-factor keys.
    - `:112-123`: CONDUCT_EWS.
    - `:124-129`: bands.
    - `:130-135`: `valueChainLeads`, U3 lane c's ground.
  - The config hook is `OpportunityScoringValidator.java:23-26`. The seed is `MasterSeeder.java:844-850` `seedShipped(... defaults())`; do not edit it.
- **The scorer** (`decision-service/.../service/OpportunityService.java`, 897 lines).
  - `:63-65` `TYPES` = the four positive factors + `GENERAL`. `act` refuses any other type 400 (`:517`).
  - `Policy` `:94-129`: `factor(name)` returns `Map.of()` for an absent factor (`:96-99`).
  - `policy()` `:131-144`: a payload that fails `validate` is read as `BUILT_IN_DEFAULT` with warnings.
  - `book()` `:173-186` is not `@Transactional`; it reads the counterparties and the EWS watchlist through `IntelReadClient`.
  - `score(JsonNode c, Policy policy, Read watch)` `:236-272` (package-private; U3 lane b's new unit book calls it, see "Shared files"):
    ```java
    factors.add(renewal(tree, policy));
    factors.add(headroom(tree, policy));
    ClientPlanningTemplate cpt = latestCpt(ref);
    factors.add(crossSell(cpt, ref, policy));
    factors.add(walletShare(cpt, ref, policy));
    factors.add(conductEws(ref, watch, policy));
    ```
    (`:240-245`). A suggestion is kept only when `signal > 0` (`:255`).
  - `factor(...)` `:274-290`: signal to 3 dp, contribution = (±)weight × signal to 1 dp, status, source, facts, reason, suggestion.
  - `crossSell` `:390-409` names its source `"/decision/api/cpt/" + ref`. `conductEws` `:450-483` ends before the `// ---- acting on an opportunity` comment at `:485`.
  - `act` `:505-521` computes `score(...)` BEFORE `tx.execute` (`:520-521`), so no read is inside a transaction.
  - `convert` `:556-601` moves a TAKEN row's status to CONVERTED only on an origination application of the same counterparty created after the action (`CONVERSION_NOT_VERIFIED`).
  - `private static Instant parse(String)` `:603-614` reads an application's `createdAt`: `Instant.parse`, else a `LocalDateTime` at UTC, else null. Origination serialises `LoanApplication.createdAt` (an `Instant`, `@CreationTimestamp`, `LoanApplication.java:127-129`) as ISO-8601, and `listByCounterparty` returns the entities (`OriginationService.java:452-455`).
  - `conversionSummary` `:634-651` counts TAKEN as taken + converted.
- **The action row** (`entity/OpportunityAction.java`). `TAKEN` / `DISMISSED` / `CONVERTED` (`:36-38`); `action` keeps TAKEN, and `status` becomes CONVERTED. `actedAt` (`:63-65`, an `Instant`, `@CreationTimestamp`). The snapshot is length 40000 (`:73`). The repository has `findByCounterpartyRefOrderByIdDesc(String)`.
- **The reads.**
  - `IntelReadClient.java:33`: `Upstream { COUNTERPARTY, ORIGINATION, PORTFOLIO, LIMITS, RISK }`.
  - `Read(outcome, body, status, reason, source)` `:36-44`.
  - `get` (`:72`) never throws, and its `source` is the gateway path. Its named clients are the existing ones (`decision.intel-read.origination`).
  - Origination answers `GET /api/applications/by-counterparty/{counterpartyRef}` (`OriginationController.java:151-154` → `OriginationService.java:453-454`, every application of the counterparty).
  - `Enums.ApplicationStatus` (`helix-common/.../model/Enums.java:51-71`): DRAFT … PENDING_APPROVAL, APPROVED, CONDITIONALLY_APPROVED, DECLINED, DISBURSED, WITHDRAWN, RETURNED.
- **The screen.** `frontend/src/pages/Opportunities.tsx`.
  - `FactorTable` `:22-36` is generic: facts through `ValueView`, and a status chip that reads READ else NOT STATED.
  - `:41`: `const types = (o.factors ?? []).filter((f: any) => !f.penalty).map(...)`. **So a new positive factor would be offered as an opportunity type that the server refuses 400.**
  - `Masters.tsx:173-174`: the OPPORTUNITY_SCORING entry and its note. The master editor is generic: there is no structured OPPORTUNITY_SCORING form (grep).
- **The F4 suite** (`scripts/e2e_rm_opportunities.py`, 243 lines).
  - `MASTER` `:47`; helpers `obligor` / `factor` / `submit_policy` `:50-64` (maker `config.admin`, checker `config.checker`).
  - Sections:
    - 0 setup `:66-85` (P with a deal approved, limits and a CPT; Q empty; R another RM's; `before = K.figures_of_record(refP)`);
    - 1 policy refusals `:86-99` ("sum to 100", "not a known factor");
    - 3 score checks `:113-148` (Q NOT_STATED except CONDUCT_EWS, `:144-145`);
    - 4–5 actions and conversion (P 1 taken → converted);
    - 6 leads in `try` / `finally` `:195-232`;
    - 7 figures of record `:234-239`.
  - Entry `K.main_with` `:242-243`.
  - `_knowledge_harness.private_stack` `:269` and `e2e_company_intelligence.py:399-430` `outage_case` show the pattern for a private decision-service with one upstream behind a 503 proxy, every URL pinned via `_ai_safety_harness.URL_ENV`.
- **Registration and posture.**
  - `scripts/run_regression.py:273` `e2e_document_integrity`, `:278` `e2e_rm_opportunities`, `:338` `e2e_lifecycle_rekyc` (LAST; guard `:384-385`).
  - `config/base-posture/in-force.d/u1-a.json:546` declares OPPORTUNITY_SCORING / DEFAULT in force. It stays true: the seed is unchanged.
- **Docs.** `docs/FEATURE-COVERAGE.md:30` is the E1 row ("reads PDF tamper indicators …", `e2e_document_integrity` (68 checks)). `:34` is the F4 row, which U3 lane c edits.

## Priority and cut lines

- **Tier 1 (must ship):**
  - items 1–5: `ImageForensics` (core, JPEG, PNG), the hook, and `e2e_image_forensics`;
  - items 6–8: the PROPENSITY grammar, its scorer with the UI filter, and `e2e_rm_opportunities` §6b;
  - item 9: docs and handoff.
- **Tier 2:**
  - item 10: quantisation-table quality estimate and the software re-save note;
  - item 11: the EXIF thumbnail mismatch.
- **Tier 3 (cut first):** item 12, a double-compression signal from the DCT coefficient histogram.
- **Within Tier 1, the image part's cut order** (if time runs short): item 2's `IMG_DATA_AFTER_END` and its accounting go together or not at all; then the PNG anomaly list; the hook, `IMG_STRUCTURE_UNREADABLE`, the editor and date rules and the CRC rule are the floor that ships with the suite.
- **The two parts are independent.**
  - If items 6–8 are cut, `OpportunityScoringPolicy`, `OpportunityService` and `Opportunities.tsx` do not change at all, and §6b is not added (handoff §7).
  - If items 1–5 are cut, `DocumentIntegrityService` does not change, and `e2e_image_forensics` is not registered.
- **Never leave a switch ON without its safety net.**
  - PROPENSITY ships absent. Its UI filter (item 7) ships with its grammar, never after it.
  - `IMG_DATA_AFTER_END` ships only with its declared-trailer accounting (item 2). Otherwise every phone motion photo would read FINDINGS_OPEN.
  - A key whose reader was cut is refused 400: the PROPENSITY grammar is closed.

## Items

### Tier 1

1. **`ImageForensics`: the analyser's frame** (new `helix-common/src/main/java/com/helix/common/dms/integrity/ImageForensics.java`, plus a package-private `ImageMetadataReader.java` for the TIFF / EXIF, XMP and PNG-text reading).
   - **API.**
     - `public enum Format { JPEG, PNG }`.
     - `public static Format detect(byte[] b)` reads the magic only:
       - JPEG is `FF D8 FF`;
       - PNG is the full 8-byte `89 50 4E 47 0D 0A 1A 0A`;
       - anything else is `null`.
     - `public static Report analyse(byte[] bytes, String filename, String contentType)`.
     - `public record Report(List<IntegrityFindingDraft> findings, Map<String, Object> summary, String coverage)`, the same shape as `PdfForensics.Report`.
   - **Never throws.** Every parse runs inside one `try`. A `RuntimeException`, or a structure the walk cannot follow, gives exactly one finding: `CHECK` / `IMG_STRUCTURE_UNREADABLE` / INFO ("The image's structure could not be read to its end; the tamper checks are incomplete"). The evidence is `{format, readToByte, sizeBytes, reason}`, and the coverage is `INCOMPLETE`. The walk's other findings are dropped (D4).
   - **Coverage.**
     - FULL: the walk reached EOI / IEND and every metadata block parsed.
     - PARTIAL: a metadata block (EXIF IFD, XMP, zTXt) was unreadable or capped. Say which in `summary.notInspected`.
     - INCOMPLETE: as above.
   - **Bounds**, all constants with their reason in the javadoc:
     - `MAX_SEGMENTS = 4096` JPEG segments / PNG chunks;
     - `MAX_IFD_ENTRIES = 512` per IFD, with every IFD offset kept in a visited set (a loop is PARTIAL), and offsets checked against the APP1 / eXIf bounds;
     - `MAX_XMP_CHARS = 262_144`;
     - a zTXt / iTXt inflate through `java.util.zip.Inflater`, capped at 65 536 bytes per chunk and 262 144 per file (a bomb is PARTIAL, `textChunkTruncated: true`).

     A file of any size is walked once, linearly.
   - **Output caps.**
     - Every string in evidence or summary is control-character-stripped and cut to 160 characters.
     - Lists are cut to 12 items, with `…and N more`.
     - The serialised `{coverage, summary}` stays under 1400 characters: the declared 2000-character `checks` column holds the whole map (malware, tamper, certificate, validity; "The finding contract"), and the other three entries take roughly 400–500. The analyser enforces the 1400 itself (it drops the per-format summary keys, last first, and states `summaryTruncated: true`), because neither line enforces the declared length. The suite measures the tamper entry AND the whole serialised `checks` on every case.
   - **Privacy** (D6).
     - These are never read into evidence or summary: GPS coordinates (IFD 0x8825), Artist (0x013B), Copyright (0x8298), CameraOwnerName (0xA430), BodySerialNumber (0xA431), ImageUniqueID (0xA420), UserComment (0x9286), XPAuthor / XPComment (0x9C9D / 0x9C9C), the XMP `dc:creator` / `photoshop:AuthorsPosition`, and the PNG `Author` / `Comment` / `Description` text keywords.
     - The summary states only `gpsPresent: true|false` and `personalFieldsPresent: [<tag names>]`.
     - Make, Model, Software, CreatorTool, the dates, dimensions and table facts are kept.
   - **XMP is text, never XML** (D7). The packet is decoded as UTF-8 (capped) and scanned with bounded regexes for:
     - `xmp:CreatorTool`;
     - `xmp:CreateDate` / `xmp:ModifyDate`;
     - the `xmpMM:History` `stEvt:action` / `stEvt:softwareAgent` pairs;
     - `Container:Directory` items with `Item:Length` / `Item:Semantic`;
     - `GCamera:MicroVideoOffset`.

     No XML parser is constructed: no DOCTYPE, entity or external resource is ever resolved.
   - **Editors.** `static final List<String> IMAGE_EDITORS` is a lower-case code list in the shape of `PdfForensics.EDITOR_PRODUCERS`: `"adobe photoshop", "photoshop", "gimp", "paint.net", "pixelmator", "affinity photo", "photopea", "snapseed", "picsart", "lightroom", "canva", "fotor", "pixlr", "luminar", "photoscape", "corel paintshop"`. Q-f1 asks whether to govern it.
   - **Tolerance.** It reuses `PdfForensics.MODIFIED_TOLERANCE` (same package, read only): one 24-hour tolerance for both analysers.
   - **Summary keys** (both formats): `format`, `sizeBytes`, `width`, `height`, `readToByte`, `trailingBytes`, `software` (as read), `creatorTool`, `captureDate`, `modifyDate`, `gpsPresent`, `personalFieldsPresent`, `notInspected` (when PARTIAL). Then per format:
     - JPEG: `progressive`, `components`, `segments` (marker name → count), `exifPresent`, `xmpPresent`, `photoshopResources`, `adobeApp14`, `mpfImages`, `trailerDeclaredBy`;
     - PNG: `colourType`, `bitDepth`, `chunks` (type → count), `textKeywords` (the non-personal ones).
2. **JPEG detectors** (inside `ImageForensics`, all `IntegrityFindingDraft.of`, so none is blocking).
   - **The walk.**
     - SOI, then length-prefixed segments to SOS. The entropy-coded data is scanned for the next marker (a `FF` not followed by `00` or `D0`–`D7`). Further scans (progressive) are followed to EOI.
     - A missing EOI, or a segment length running past the file, is `IMG_STRUCTURE_UNREADABLE`.
     - The SOF (C0–C3, C5–C7, C9–CB, CD–CF) gives the width, height, components and `progressive`.
   - **`IMG_EDITOR_SOFTWARE`** (TAMPER, INFO). It fires when the EXIF `Software` (0x0131), the XMP `CreatorTool` or any history `softwareAgent` contains an `IMAGE_EDITORS` entry, or when a Photoshop `APP13 "Photoshop 3.0"` resource block is present.
     - Title: "The image was last written by an image editing tool (<the matched list entry>), not by the device that captured it". The title quotes the list entry, never the raw tag.
     - Evidence: `{software, creatorTool, historyAgents, photoshopResources}`.
     - A camera's firmware string (`"Ver.1.00"`, `"HDR+ 1.0"`) matches nothing, so there is no finding.
   - **`IMG_MODIFIED_AFTER_CAPTURE`** (TAMPER, WARN). EXIF `DateTime` (0x0132, the file-change date) is later than `DateTimeOriginal` (0x9003) by more than `MODIFIED_TOLERANCE`. XMP `ModifyDate` vs `CreateDate` is used when EXIF has no pair.
     - Evidence: `{captureDate, modifyDate, differenceHours, toleranceHours, source: EXIF|XMP}`.
   - **`IMG_MODIFIED_BEFORE_CAPTURE`** (TAMPER, WARN). The modify date is earlier than the capture date by more than 60 seconds. Both are EXIF local times of the same unknown zone, so there is no zone tolerance; the 60 seconds is `PdfForensics`' own allowance for the same rule (`PdfForensics.java:508`, `modified.isBefore(created.minusSeconds(60))`), copied as a named constant `BEFORE_ALLOWANCE = Duration.ofSeconds(60)` with that reference in its javadoc.
   - **Dates** are parsed only in the EXIF form `yyyy:MM:dd HH:mm:ss` (or XMP ISO-8601). A blank, `0000:00:00 00:00:00` or unparseable date is in the summary as read, and raises no finding.
   - **`IMG_DATA_AFTER_END`** (TAMPER, WARN). There are bytes after the first image's EOI that no declaration accounts for.
     - Accounted, and so no finding (summary `trailerDeclaredBy`):
       - an `APP2 "MPF"` index whose entries (offsets relative to the MP header, sizes) cover the trailing bytes exactly, each starting with SOI;
       - an XMP `Container:Directory` whose items' `Item:Length` sum to the trailing length;
       - a `GCamera:MicroVideoOffset` equal to the trailing length;
       - trailing bytes that are all `00` or `FF` padding (up to 4096).
     - Evidence: `{trailingBytes, startsWithHex (first 8 bytes as hex), startsWithSoi, declaredBy: null}`. The trailing CONTENT is never quoted.
   - **The trailer is accounted from the JPEG's own declarations, never from the file name.**
3. **PNG detectors.**
   - **The walk.** Signature; then chunks of `length (≤ 2^31-1) | type | data | CRC`.
     - The walk is well-formed only when:
       - every type is four ASCII letters;
       - every length fits the file;
       - IHDR is first (13 bytes);
       - IEND is reached.
     - Otherwise the result is `IMG_STRUCTURE_UNREADABLE` and nothing else from the walk (D4). Every existing suite fixture above lands here.
   - **`IMG_CHUNK_CRC_MISMATCH`** (TAMPER, WARN). In a well-formed walk, a chunk's stored CRC differs from the CRC-32 of its type and data: the bytes were changed after encoding.
     - Evidence: `{chunk, index, offset, storedCrc, computedCrc}` (hex). At most 12 chunks are listed.
   - **`IMG_STRUCTURE_ANOMALY`** (TAMPER, WARN), one finding with `anomalies: [...]`, each one of:
     - `IDAT_NOT_CONSECUTIVE`;
     - `PLTE_AFTER_IDAT`;
     - `DUPLICATE_IHDR`;
     - `UNKNOWN_CRITICAL_CHUNK:<type>` (an upper-case first letter outside IHDR / PLTE / IDAT / IEND);
     - `CHUNK_AFTER_IEND` (counted as trailing instead, see below).

     Evidence: `{anomalies, chunkOrder (first 24 types)}`.
   - **`IMG_DATA_AFTER_END`** (TAMPER, WARN): bytes after IEND, with the same evidence shape as JPEG. Nothing declares a PNG trailer, so there is no accounting beyond all-zero padding.
   - **`IMG_EDITOR_SOFTWARE`** (TAMPER, INFO), when either of these names an `IMAGE_EDITORS` entry:
     - a `tEXt` / `iTXt` / `zTXt` keyword `Software`;
     - the XMP in `iTXt "XML:com.adobe.xmp"` with its CreatorTool.
   - **Dates.** `eXIf` (raw TIFF) gives `DateTimeOriginal` (local time). `tIME` (UTC, the last modification) gives `modifyDate`.
     - `IMG_MODIFIED_AFTER_CAPTURE`: `tIME` is later than capture by more than `MODIFIED_TOLERANCE`.
     - `IMG_MODIFIED_BEFORE_CAPTURE`: `tIME` is earlier than capture by more than `MODIFIED_TOLERANCE`. The two clocks differ by up to 14 hours of zone, so PNG has no strict rule.
4. **The hook and the declared type** (`DocumentIntegrityService.java:146-157`, one hunk inside the existing `try` (`:145`); javadoc `:41-42`).
   - **Magic before declaration** (D5):
     ```java
     ImageForensics.Format img = ImageForensics.detect(content);
     if (img != null) {
         ImageForensics.Report f = ImageForensics.analyse(content, doc.getFilename(), doc.getContentType());
         drafts.addAll(f.findings());
         Map<String, Object> t = new LinkedHashMap<>();
         t.put("coverage", f.coverage());
         t.put("summary", f.summary());
         checks.put("tamper", t);
     } else if (DocumentText.isPdf(doc.getFilename(), doc.getContentType(), content)) {
         ... the PdfForensics lines, unchanged ...
     } else {
         checks.put("tamper", "NOT_APPLICABLE — the tamper indicators read PDF, JPEG and PNG structure; this is "
                 + (doc.getContentType() == null ? "not a PDF or a JPEG / PNG image" : doc.getContentType()));
     }
     ```
   - The PDF branch is byte-identical for every file that is not an image by its bytes. Its `checks.tamper` map keeps exactly `{coverage, summary}`. The image map has the same two keys, and the format is inside the summary.
   - **`IMG_TYPE_MISMATCH`** (CHECK, INFO), in `ImageForensics`. The declared content type or file extension names a different format from the bytes: JPEG bytes declared `image/png` / `.png`, PNG bytes declared `image/jpeg` / `.jpg` / `.jpeg`, or either declared `application/pdf` / `.pdf`.
     - Evidence: `{detected, declaredContentType, extension}`.
     - A generic declaration (`application/octet-stream`, none) is not a mismatch.
   - The javadoc `:41-42` becomes "Tamper indicators ({@link PdfForensics}, PDFs; {@link ImageForensics}, JPEG / PNG): …", naming the image indicators.
   - **Unchanged:**
     - the INFECTED path (`:140-143`, NOT_RUN);
     - the catch-all (`:176-180`), still there for anything outside `analyse`;
     - the certificate and validity reads: an image has no text layer, so `DocumentText.pages` still reads UNSUPPORTED and the certificate is NOT_ASSESSABLE as before;
     - `DocumentText`, `DocumentStoreService` and every entity.
   - Every service embeds helix-common, so every DMS store (origination, counterparty, portfolio, decision, the portal, channel intake via `storeAsService`) analyses images. Build with `mvn -DskipTests clean package`, and check that it is deployed with the javap recipe on `com/helix/common/dms/integrity/ImageForensics.class` in `origination-service.jar` and `counterparty-service.jar`.
5. **`e2e_image_forensics`** (new `scripts/e2e_image_forensics.py`).
   - **Setup.** It runs on its own private stack: `H.Stack(["counterparty", "origination"], {}, "image-forensics")` with the built-in scanner and OS-assigned ports, every `*_SERVICE_URL` pinned by the harness, plus an `H.Canary()` for the entity probe. It is registered in `run_regression.py` directly after `e2e_document_integrity` (`:273`).
   - **Fixtures.** All are built in the suite in pure Python (`struct` + `zlib`), with no dependency and no real photograph, and labelled synthetic.
     - **A minimal baseline JPEG:**
       - SOI, APP0 JFIF;
       - DQT with NON-standard tables (camera-like, e.g. every entry `2`);
       - SOF0 8×8, one component;
       - DHT with the Annex K luminance DC / AC tables;
       - SOS, one all-zero block: DC category 0 = `00`, EOB = `1010`, padded with 1-bits, which is the single entropy byte `0x2B`;
       - EOI.

       Builders then add:
       - EXIF IFD0 (Make, Model, Software, DateTime), the Exif IFD (DateTimeOriginal), an optional GPS IFD / Artist / BodySerialNumber, and IFD1 with an embedded thumbnail;
       - an XMP APP1;
       - an `APP13 "Photoshop 3.0"`;
       - an `APP2 "MPF"` index;
       - trailing bytes.
     - **A valid PNG:** IHDR 1×1 RGBA, an IDAT from `zlib.compress(b"\x00" + 4 pixel bytes)`, IEND, every CRC from `zlib.crc32`. Builders add `tEXt` / `zTXt` / `iTXt` / `tIME` / `eXIf` / unknown chunks, flip a byte, or append data.
     - The lane checks once, locally, that a reference decoder opens the clean fixtures (Pillow if installed), and records that in the handoff. The suite does not depend on it.
   - **Sections and what each asserts.** "Served" means `GET /api/documents/{id}` is 200 with bytes identical to the upload. "Intact" means `/verify` reports intact with the upload's sha256.
     - **A. Clean images.** The clean JPEG and the clean PNG each read status `NO_FINDINGS`, no `IMG_` code, and `checks.tamper` = `{coverage: FULL, summary: {format, width, height, ...}}`. Each is served and intact. The scan reads `NO_KNOWN_SIGNATURE`, never clean.
     - **B. Editor software.**
       - A JPEG whose EXIF Software is `Adobe Photoshop 25.0 (Windows)` gets `IMG_EDITOR_SOFTWARE` INFO, finding `NOTED`, report `NOTES_ONLY`, and is served. The title quotes `adobe photoshop`.
       - A PNG `tEXt Software=GIMP 2.10` gets the same finding.
       - A camera firmware Software `Ver.1.00` gets no finding (M9).
     - **C. Dates.**
       - DateTime 3 days after DateTimeOriginal: `IMG_MODIFIED_AFTER_CAPTURE` WARN, `OPEN`, report `FINDINGS_OPEN`, **still served**, with evidence `differenceHours` 72 and `toleranceHours` 24.
       - 2 hours after: no finding.
       - DateTime two minutes before the original: `IMG_MODIFIED_BEFORE_CAPTURE` WARN. DateTime 30 seconds before: no finding (the 60-second allowance).
       - A PNG with `tIME` 3 days after its `eXIf` capture: AFTER. With `tIME` 10 hours BEFORE the capture: no finding (zone tolerance).
       - `0000:00:00 00:00:00`: no finding, and the date is in the summary as read.
     - **D. Trailing data.**
       - The JPEG + 2048 non-padding bytes after EOI: `IMG_DATA_AFTER_END` WARN, `trailingBytes` 2048, and `startsWithHex` of 16 hex characters. The evidence JSON does not contain the trailing bytes' text (the fixture's trailer is an ASCII marker sentence; assert it is absent). The finding is `blocking: false`, the report is `FINDINGS_OPEN` (never `QUARANTINED`), and the file is **served** and intact (the check M3 needs).
       - An MPF index covering a second embedded JPEG: no finding, `summary.mpfImages` 2, `trailerDeclaredBy` `MPF`.
       - An XMP `Container:Directory` whose item length equals the trailer: no finding, `trailerDeclaredBy` `XMP_CONTAINER`.
       - 512 `00` bytes: no finding.
       - The PNG + bytes after IEND: WARN.
     - **E. PNG structure.**
       - One flipped byte inside IDAT data, CRC not fixed: `IMG_CHUNK_CRC_MISMATCH` WARN with `chunk` IDAT and stored ≠ computed CRC.
       - IDAT, tEXt, IDAT: `IMG_STRUCTURE_ANOMALY` with `IDAT_NOT_CONSECUTIVE`.
       - A chunk `QQQQ`: `UNKNOWN_CRITICAL_CHUNK:QQQQ`.
       - A lower-case unknown ancillary chunk `qqQq`: no finding.
       - A zTXt of 10 MB of zeros, deflated: the upload answers within 10 s, coverage `PARTIAL`, `textChunkTruncated` true, and no hang.
     - **F. Malformed is never clean, and never tampered.**
       - The exact 69-byte PNG of `e2e_scanned_ocr.py:64`, copied as a literal (do not import that suite): exactly one finding, `IMG_STRUCTURE_UNREADABLE` INFO `NOTED`, coverage `INCOMPLETE`, report `NOTES_ONLY` (never `NO_FINDINGS`), no WARN, served.
       - The same for `\x89PNG\r\n\x1a\n` + 64 zero bytes, and for a JPEG cut inside its APP1.
       - `\x89PNG\r\n` + text (the portal fixture's shape): `checks.tamper` is the NOT_APPLICABLE string, with no `IMG_` finding.
     - **G. Declared vs detected.**
       - The clean JPEG uploaded as `statement.pdf` / `application/pdf`: analysed as an image (`summary.format` JPEG), no `PDF_` code, and `IMG_TYPE_MISMATCH` INFO with `detected` JPEG and `declaredContentType` `application/pdf`.
       - The PNG as `photo.jpg` / `image/jpeg`: mismatch INFO.
       - The PNG as `application/octet-stream`: no mismatch.
     - **H. Privacy and entities.**
       - A JPEG with a GPS IFD (a recognisable latitude value), Artist `Example Person`, BodySerialNumber `SN-PRIVATE-123`, a PNG `tEXt Author`, and an XMP with `<!DOCTYPE x [<!ENTITY e SYSTEM "<canary>/xxe">]>` and `&e;` inside `dc:creator`.
       - Assert that the canary's `/xxe` count is unchanged: nothing was fetched.
       - Assert that neither the report JSON nor the audit detail contains the artist, the serial, the author or the latitude digits.
       - Assert that `summary.gpsPresent` is true and `personalFieldsPresent` lists the tag names.
     - **I. Disposition**, on an image WARN, reusing E1 unchanged:
       - no X-Actor is 400;
       - the uploader is 403 "uploader";
       - `system.origination` is 403;
       - a reason under 5 characters is 400;
       - `credit.ops` ACCEPT with a reason gives finding ACCEPTED, report `REVIEWED`, served;
       - on a second image, REJECT_DOCUMENT gives `REJECTED`; the download is 409 `DOCUMENT_REJECTED`; `/verify` is intact.
       - `DOCUMENT_INTEGRITY_CHECKED` (SYSTEM) lists the `IMG_` codes, and the dispositions are audited HUMAN.
     - **J. Every service.** The WARN JPEG stored on counterparty-service (`dms_store` against counterparty's own DMS; each service has its own document and integrity tables) gives the same codes, proving that the analyser runs from helix-common and not from origination.
     - **K. The PDF and text paths are unchanged.**
       - A clean hand-built PDF (the `e2e_document_integrity` builder pattern, copied) has no finding, coverage `FULL`, and a `checks.tamper.summary` without a `format` key.
       - A white-out PDF still reads its `PDF_TEXT_OVER_WHITEOUT` WARN.
       - A `.txt` reads the new NOT_APPLICABLE wording.
     - **L. Nothing of record moved.**
       - The application of record `H.canon(GET /api/applications/{ref})` equals `app_before`.
       - Every stored image is intact.
       - No document row's extraction method is `QUARANTINED`. For this check to have rows, the image cases of A–I store through `H.upload` (the application-document upload, as `e2e_document_integrity` does; its answer carries `extractionMethod`), at least the clean JPEG, the clean PNG, the WARN JPEG of D and the 69-byte PNG of F. Only J and the direct-store cases use `dms_store`. The suite asserts at least four rows were checked, so the check is never vacuous.
       - No integrity report is `QUARANTINED`: no image finding is blocking.
     - **Shape.** For every case, `len(json.dumps(checks["tamper"])) < 1400`, `len(json.dumps(checks)) < 2000` (the whole map the 2000-character column holds), and every finding's evidence serialises under 4000. The largest measured `checks` is printed and recorded in the handoff.
   - `--selftest` (offline, no stack) checks the fixture builders' own invariants: CRCs, segment lengths, and MPF offsets. It is not CI-wired (lanes do not edit `.github/workflows`).
6. **The PROPENSITY grammar** (`helix-common/.../policy/OpportunityScoringPolicy.java`).
   - **Constants.** After `:40`, add `public static final String PROPENSITY = "PROPENSITY";`. After `:45-46`, add `OPTIONAL_FACTORS = List.of(PROPENSITY)`, `KNOWN_FACTORS` (ALL + OPTIONAL), and `PROPENSITY_COMPONENTS = List.of("REPEAT_BORROWING", "APPROACH_RESPONSE")`.
     - `POSITIVE_FACTORS` and `ALL_FACTORS` are unchanged, so "factors is required: …" (`:72`) reads as before.
   - **Javadoc.** One line after `:21`: `PROPENSITY? {weight, lookbackMonths, components {REPEAT_BORROWING? {share, fullAtApplications}, APPROACH_RESPONSE? {share, minApproaches}}}`, an optional positive factor.
   - **Payload, closed:**
     ```
     "PROPENSITY": {"weight": 10, "lookbackMonths": 24,
                    "components": {"REPEAT_BORROWING":  {"share": 0.5, "fullAtApplications": 2},
                                   "APPROACH_RESPONSE": {"share": 0.5, "minApproaches": 2}}}
     ```
   - **Validation.**
     - `:75-79` checks `KNOWN_FACTORS`. The message lists them, PROPENSITY included (a changed refusal text, D9).
     - Between `:93` and `:94`: when PROPENSITY is present, its weight (0–100) joins `sum`. So the 100 rule covers it, and the shipped four alone must then sum to 100 minus its weight.
       - In the same place, before the sum check, PROPENSITY that is not an object adds `factors.PROPENSITY must be an object {weight, lookbackMonths, components}`, and a weight that is missing, not a number, below 0 or above 100 adds `factors.PROPENSITY.weight must be a number from 0 to 100` (the shipped factors' own wording, `:89`). An invalid weight never joins `sum`.
       - The sum check runs only when no error was recorded before it (`:94`, `errors.isEmpty() && …`). So a refusal for an invalid PROPENSITY weight names the weight alone, never "sum to 100". The block below comes after the sum check, so its errors never suppress it, and it runs only when PROPENSITY is an object (a non-object is the one message above, never a cascade of key errors).
     - One new block between `:123` and `:124` (after CONDUCT_EWS, before the bands; U3 lane c's `:130-135` is untouched). Each failure is a 400 through `OpportunityScoringValidator`, naming the field:
       - `factors.PROPENSITY.<k> is not a known key (one of weight, lookbackMonths, components)`;
       - `factors.PROPENSITY.lookbackMonths must be a whole number of months from 1 to 120`;
       - `factors.PROPENSITY.components must name at least one of REPEAT_BORROWING, APPROACH_RESPONSE`;
       - `factors.PROPENSITY.components.<c> is not a known component (one of …)`;
       - `factors.PROPENSITY.components.<c>.<k> is not a known key (…)`;
       - `factors.PROPENSITY.components.<c>.share must be a number above 0 and at most 1`;
       - `the PROPENSITY component shares must sum to 1 (they sum to …)` (tolerance 0.0001);
       - `…REPEAT_BORROWING.fullAtApplications must be a whole number from 1 to 50`;
       - `…APPROACH_RESPONSE.minApproaches must be a whole number from 1 to 50`.
   - **`defaults()` `:52-65` is NOT changed** (D10). The shipped record, the seed and the BUILT_IN_DEFAULT fallback name no PROPENSITY.
   - Config needs no source edit. Maker ≠ checker is the master engine's. The rule runs at submit, bulk and approve through the existing gate, and again on decision's read (`policy()` `:136`).
7. **The propensity scorer and the UI filter.**
   - **Files:**
     - new `decision-service/src/main/java/com/helix/decision/service/OpportunityPropensity.java`: pure, static, no Spring, testable;
     - `OpportunityService.java`: one line in `score()` and one private method;
     - `Opportunities.tsx:41`.
   - **`OpportunityService.score()`:** one statement between `:244` (`walletShare`) and `:245` (`conductEws`):
     `if (!policy.factor(OpportunityScoringPolicy.PROPENSITY).isEmpty()) factors.add(propensity(ref, policy));`.
     The display order keeps the penalty last. An absent factor adds nothing: the list, the score and the snapshot are byte-identical.
   - **`propensity(ref, policy)`**, a new private method after `conductEws` (which ends at `:483`), before the `:485` `// ---- acting on an opportunity` comment.
     - **Reads**, only when the factor is in force:
       1. `reads.get(Upstream.ORIGINATION, "/api/applications/by-counterparty/{r}", ref)`, which uses the existing `decision.intel-read.origination` client, a gateway-path `source`, and never throws;
       2. `actions.findByCounterpartyRefOrderByIdDesc(ref)`, decision's own table, read in-process.
     - It then calls `OpportunityPropensity.evaluate(cfg, appsRead, actionRows, Instant.now())` and builds the factor with the existing `factor(...)`.
     - Both reads run where `score()` already runs, outside any transaction (`act` `:520-521`, `book` is not transactional).
   - **REPEAT_BORROWING.**
     - The origination read is not OK: the component is NOT_STATED with the read's reason (`UpstreamErrors`-style text from `Read.reason`), never 0.
     - OK: count the applications whose `createdAt` is within `lookbackMonths` of now (UTC) and whose `status` ∈ `{APPROVED, CONDITIONALLY_APPROVED, DISBURSED}`. Signal = `min(1, sanctioned ÷ fullAtApplications)`.
     - An empty list is a READ 0: origination holds none.
     - `createdAt` is read by the same rule `convert` already uses (`OpportunityService.parse`, `:603-614`: `Instant.parse`, else a `LocalDateTime` at UTC, else null). That method is private; `OpportunityPropensity` carries its own copy with a comment naming the original, and the original's visibility is not changed. `lookbackFrom` is now (UTC) minus `lookbackMonths` calendar months.
     - An application with no parseable `createdAt` is not counted and is reported as `undated`.
     - Facts: `{applicationsInLookback, sanctionedInLookback, byStatus (sorted), undated, countedStatuses, lookbackFrom}`. Source: the read's gateway path.
   - **APPROACH_RESPONSE.**
     - Approaches = the rows with `action` TAKEN and `actedAt` in the lookback. Converted = those with `status` CONVERTED. DISMISSED rows are not approaches (reported as `dismissedNotCounted`).
     - Approaches < `minApproaches`: NOT_STATED, "fewer than N approaches recorded in the last M months (k)".
     - Else signal = converted ÷ approaches.
     - Source: `/decision/api/opportunities/actions`.
     - A conversion is already a verified fact (`convert`, `CONVERSION_NOT_VERIFIED`).
   - **The factor.**
     - Signal = Σ share × component signal over the STATED components. An unstated one contributes 0 and is **not** renormalised (D10).
     - Status READ when at least one component is stated. Otherwise NOT_STATED with the components' reasons joined through `HumanText.list`.
     - Facts: `{components: [{component, share, status, signal, facts, reason?, source}], lookbackMonths}`. Source: the component sources joined with `"; "`.
     - Label: "Propensity (repeat borrowing, approach response; last M months)".
     - No suggestion (null), so it never adds a suggested action.
     - `actionable: false` is put on this factor's map only. The other factors gain no key.
   - **No outcome learns.** The shares and thresholds are the policy's. Nothing written by this path changes them. The counts are re-read on each call.
   - **`TYPES` (`:63-65`) is unchanged.** `POST /actions` with `opportunityType: PROPENSITY` stays 400.
   - **The UI** (`Opportunities.tsx:41`):
     `.filter((f: any) => !f.penalty && f.actionable !== false)`.
     So the type picker never offers PROPENSITY. `FactorTable` (`:22-36`) renders the row and its components through `ValueView` unchanged. There is no new label text, so no `term()` or i18n catalogue change.
   - **Cost.** One origination read and one local `opportunity_actions` query per obligor per book read, only while PROPENSITY is in force. `book()` already bulk-reads the actions (`:197`), but passing those rows into `score()` would change its signature, which U3 lane b's unit book calls, so the per-obligor query is the price of keeping it. The handoff states both beside the existing limits and conduct reads (two per obligor).
   - **Checking the filter.** No suite exercises the type picker with PROPENSITY in force (`browser_smoke`, `ui_contract_sweep` and `ui_chains` run on the shipped policy, which has none). So the lane checks it by hand once: with the §C probe policy in force on the dev stack (`npm run dev`), RM A's Opportunities screen shows the PROPENSITY row in the factor table and its type picker does NOT offer it. Then the shipped payload is restored by maker-checker. The handoff records what was seen. The lane adds no browser suite and edits none.
8. **`e2e_rm_opportunities` §6b** (the same file, shared stack).
   - **Placement.**
     - The docstring (`:10-30`) gains item 6b.
     - The new code is a function `propensity_section(...)`, defined after `submit_policy` (`:64`) and called on one line between the end of §6's `finally` (`:232`) and §7's print (`:234`).
     - So §7 still proves the whole run's figures of record, the propensity round-trip included.
   - **A. Absent is byte-identical.**
     - The policy read in §1 has no `PROPENSITY`.
     - In the §2 book, P's factors are exactly `[RENEWAL_DUE, UTILISATION_HEADROOM, CROSS_SELL_WHITESPACE, WALLET_SHARE, CONDUCT_EWS]`, none carries `actionable`, and the book's JSON contains no `PROPENSITY`.
     - The opportunity-action count on P and Q is the same before and after a book read: scoring writes nothing.
   - **B. Grammar**, each `submit_policy(..., approve=False)` refused 400 with its message, and the policy version unchanged afterwards.
     - The first case starts from the §1 payload: PROPENSITY weight 10 on top of the shipped four ("sum to 100", they sum to 110).
     - Every other case starts from the §C probe payload (WALLET_SHARE 10 + PROPENSITY 10, which sums to 100 and is valid), with ONE fault planted. The refusal must name that fault, and must NOT contain "sum to 100" or any other case's message. `validate` collects every error (`OpportunityScoringPolicy.java:67-137`), so a case built on an invalid base would still be 400 with M16 applied; only a valid base makes each mutation visible. The faults:
       - an unknown component `SOCIAL_SIGNAL`;
       - shares 0.5 + 0.4;
       - an unknown key `decayRate`;
       - `lookbackMonths` 0;
       - `minApproaches` 1.5;
       - an empty `components`;
       - PROPENSITY `weight` 150 (the refusal names `factors.PROPENSITY.weight must be a number from 0 to 100`, and, because the weight error precedes the sum check, does NOT say "sum to 100");
       - PROPENSITY given as the number `10` instead of an object (the refusal names `factors.PROPENSITY must be an object`).
     - The probe payload itself is first submitted with `approve=False` and must be ACCEPTED as a draft (then rejected by the checker), so "the base is valid" is a checked fact, not an assumption.
   - **C. In force, both components stated.**
     - The probe is the §1 payload with `WALLET_SHARE.weight` 20 → 10, plus PROPENSITY `{weight 10, lookbackMonths 24, components {REPEAT_BORROWING {share 0.5, fullAtApplications 2}, APPROACH_RESPONSE {share 0.5, minApproaches 1}}}`, applied by maker-checker in a `try` whose `finally` restores the §1 payload.
     - Before the probe, Q gets one new application through `POST /origination/api/applications` (left unrouted, so DRAFT / INTAKE): a counted-but-not-sanctioned row.
     - Then RM A's book:
       - P's PROPENSITY reads READ, weight 10, `actionable` false, and no suggestion from it.
       - REPEAT_BORROWING's `sanctionedInLookback` equals the oracle over `GET /origination/api/applications/by-counterparty/{P}` (the statuses in the set, created in the last 24 months), and its signal is `min(1, n/2)`.
       - APPROACH_RESPONSE's approaches and converted equal the oracle over `GET /decision/api/opportunities/actions` (P's TAKEN rows; 1 and 1 from §4–5), and its signal is 1.0. The scorer counts every row on the counterparty whoever acted; in this suite only RM A acts on P, and the oracle asserts that too (every P row's `actedBy` is RM A), so a per-RM filter could not pass by coincidence.
       - The factor signal is `0.5·s1 + 0.5·s2` (3 dp), and the contribution is `10 × signal` (1 dp).
       - P's score equals the sum of the contributions, and its band follows the policy (the §3 checks, re-run on this book).
       - Q's REPEAT_BORROWING is READ with `applicationsInLookback` 1 and `sanctionedInLookback` 0. Its APPROACH_RESPONSE is NOT_STATED (its §4 DISMISSED is `dismissedNotCounted` 1). The factor is READ with signal 0.
       - `POST /actions` with `opportunityType: PROPENSITY` is 400.
   - **D. No renormalisation.**
     - The suite first asserts `s1 > 0` (P holds the sanctioned application from §0 and the DRAFT that §5's conversion created, so `s1` is 0.5), so `0.5·s1 ≠ s1` is a real distinction and M12 cannot pass by coincidence.
     - A second probe version with `minApproaches` 2: P's APPROACH_RESPONSE is NOT_STATED (1 < 2), and the factor signal is `0.5·s1`, not `s1` (M12).
     - Restored in the same `finally`.
   - **E. An origination outage is NOT_STATED, never 0.**
     - The §C probe is in force. A private decision-service boots beside the shared stack (the `e2e_company_intelligence.outage_case` pattern: an OS-assigned port, every `*_SERVICE_URL` pinned via `_ai_safety_harness.URL_ENV`, its origination behind a proxy that answers `/api/applications/by-counterparty/` 503 and forwards everything else).
     - On it, RM A's book reads P's REPEAT_BORROWING NOT_STATED with the 503's reason (never READ 0), and the factor NOT_STATED with contribution 0 (APPROACH_RESPONSE has no rows on the private store).
     - It is skipped only when the gateway is not the default shared one, with a printed NOTE, as the precedent does. The regression runs it.
   - **F. Restored.** After the `finally`, `GET /policy`'s payload is byte-equal (`K.canon`) to §1's, and RM A's book again matches A (no PROPENSITY anywhere).
   - §7 is unchanged and runs last.
   - **Duration.** §6b adds about eight maker-checker round-trips (the B drafts, two probe versions, the restore) and one private decision-service boot. The suite must stay under `run_regression.py`'s 900 s default (`:421-422`). The handoff records the measured time before and after the lane. If it exceeds 600 s, the lane proposes the suite for the 1800 s set in handoff §9; it never edits `:421-422`, which U4 lane f edits.
9. **Docs and handoff.**
   - `docs/FEATURE-COVERAGE.md:30` (the E1 row): one clause, "and JPEG / PNG tamper indicators (EXIF / XMP software and dates, data after the image end unless the file declares it, PNG CRC and chunk-order anomalies, declared vs detected type; malformed is a note, never clean) — `e2e_image_forensics` (N checks)".
   - The F4 row (`:34`) is U3 lane c's. The propensity sentence for it goes in handoff §9 for the integrator.
   - `frontend/src/pages/doc-integrity.tsx:5`, comment only: "PDF / image tamper indicators".
   - `Opportunities.tsx:4-6`, comment only: one clause naming the optional propensity factor.
   - The `run_regression.py` description of the new suite, plus the updated `e2e_rm_opportunities` description: that line is `:278`, and U3 lane c inserts three entries directly after it. So the new description text goes in handoff §9; do not edit `:278`.
   - The handoff `docs/handoff/u5-lane-f.md`, sections 1–9 per the common brief, with:
     - the changed outputs (D9) in §6;
     - the cost line (item 7);
     - the fixture-decoder note (item 5);
     - the proposed CLAUDE.md text (below) in §9.

### Tier 2

10. **Quantisation tables** (inside `ImageForensics`).
    - Each DQT table is converted from zig-zag to natural order. It is compared with the Annex K luminance / chrominance tables scaled by the IJG formula (`scale = q < 50 ? 5000/q : 200 - 2q`; `clamp((std·scale + 50)/100, 1, 255)`) for q = 1…100.
    - An exact match for every table present gives `summary.quantTables {standard: true, estimatedQuality: q}`. Otherwise `{standard: false}`, with a sha256-8 per table.
    - **`IMG_QUANT_TABLES_SOFTWARE`** (TAMPER, INFO): standard tables AND an EXIF Make / Model naming a device. The image was likely re-encoded by software. Many phones also use the standard tables, which is why this is INFO (Q-f3).
    - Suite case M: standard q = 75 tables with Make / Model gives INFO. With no Make, there is no finding but the summary is stated. Camera-like tables give `standard: false`.
11. **The EXIF thumbnail** (inside `ImageForensics`).
    - IFD1 with Compression 6 gives `JPEGInterchangeFormat` / `Length`, relative to the TIFF header. The analyser reads the thumbnail's own SOF.
    - **`IMG_THUMBNAIL_MISMATCH`** (TAMPER, INFO): the thumbnail's aspect ratio differs from the main image's by more than 3%, allowing the swap for Orientation 5–8. This is the classic crop indicator, but a camera's fixed-size padded thumbnail is an innocent cause, hence INFO (Q-f3).
    - Evidence: `{mainWidth, mainHeight, thumbWidth, thumbHeight, orientation}`.
    - A thumbnail that cannot be parsed is PARTIAL, `notInspected: [THUMBNAIL]`.
    - Suite case N: a 16×8 main with an 8×8 thumbnail gives INFO. 16×8 with 16×8 gives none.

### Tier 3

12. **The double-compression signal.**
    - Baseline only: a progressive or arithmetic-coded image is `notInspected: [DCT_HISTOGRAM]`.
    - It decodes the Huffman data of at most the first 4096 luminance blocks (bounded), and builds the histograms of low-frequency AC coefficients. A periodic-gap pattern is evidence of a second quantisation.
    - **`IMG_DOUBLE_COMPRESSION`** (TAMPER, INFO), evidence `{coefficients, periodicityScore, threshold}`. The threshold is a code constant, stated in the evidence.
    - Suite case O: a fixture whose coefficients were quantised twice in the builder (q 50 then q 90 tables) gives INFO. A single quantisation gives none.
    - Cut first. If it is cut, no `IMG_DOUBLE_COMPRESSION` code exists anywhere.

## Suites

- `e2e_image_forensics`: new, a private stack, registered after `e2e_document_integrity` (`run_regression.py:273`). Sections A–L for Tier 1, M–N for Tier 2, O for Tier 3.
- `e2e_rm_opportunities`: extended by §6b A–F. The registration line is unchanged, and its new description goes in handoff §9.
- **Re-run unchanged:**
  - on image outputs: `e2e_document_integrity`, `e2e_scanned_ocr` (part C needs Pillow and tesseract; record in the handoff whether it ran), `e2e_cross_lingual`, `e2e_doc_ocr`, `e2e_collateral_upload`, `e2e_policy_library`, `e2e_prompt_injection`, `e2e_dms_crm`, `e2e_cam_guardrails`, `e2e_customer_portal`, `e2e_channel_intake`, `e2e_channel_intake_safeguards`, `e2e_individuals_privacy`;
  - on the scorer: `e2e_unit_scoped_reads` (U3 lane b's new suite, section H the unit book), once U3 lane b has merged: its unit book calls `score()`, and with PROPENSITY absent its answers must be byte-identical;
  - on the scoring policy: `e2e_base_posture`;
  - then the full regression against `<reference>`.

## Shared files: lane f's anchors

- **`DocumentIntegrityService.java`:** `:41-42` (javadoc) and `:146-157` (the branch, inside the `try` at `:145`). Nothing else in the file. This lane is the file's only editor this week: U4 lane b works in helix-common `dms/` but lists `DocumentIntegrityService.java` among the files it does not edit (`u4-brief-b.md`, its "Do NOT edit" list). Quote the neighbouring lines in the handoff all the same, so a moved line number is easy to place.
- **`OpportunityScoringPolicy.java`:**
  - the javadoc after `:21`;
  - the constants after `:40` and after `:46`;
  - `:75-79` (the known-factor check);
  - one statement between `:93` and `:94` (the sum);
  - one block between `:123` and `:124`.

  U3 lane c owns `:130-135`, and `defaults()` `:52-65` is untouched.
- **`OpportunityService.java`:** one statement between `:244` and `:245`, and one private method between `:483` and `:485`. Nothing else: not `reader`, `targetRm`, `oversees`, the book filter, `bookRefs`, `Policy` (`:94-129`), `TYPES`, `act`, `convert`, `parse`, `valueChainNames`, `leads`, `proposeLead` or `decideLead`.
  - U3 lane c edits the file at `:113-117`, `:683`, `:725-730`, `:745` and `:790` (value-chain leads).
  - U3 lane b edits NOTHING in the file (`u3-brief-b.md`, item 9: "`OpportunityService.java` and `OpportunityController.java` are NOT edited"). Its new `OpportunityUnitBookService` (`GET /api/opportunities/unit-book`, capped at 200 obligors by `helix.opportunities.unit-book.max-obligors`) calls the package-private `score(c, policy, watch)` (`:236`) and the static `actionView` (`:654`). **So once a bank puts PROPENSITY in force, the unit book carries the factor too**, at one origination read per obligor (up to 200 per unit-book read). Keep `score`'s signature and package-private visibility unchanged, keep `propensity(...)` free of any transaction or lock, and keep `actionable: false` on the factor map: the unit book is a read-only `DataTable` with no type picker, so it needs no filter. State the unit-book cost in the handoff beside the book's.
- **`Opportunities.tsx`:** `:41`, plus the comment `:4-6`. U3 lane c is after `:157`.
- **`doc-integrity.tsx`:** `:5` (comment).
- **`scripts/e2e_rm_opportunities.py`:** the docstring `:10-30`, one function after `:64`, and one call between `:232` and `:234`. This lane is the suite's only editor this week: U3 lane b re-runs it unchanged, and U3 lane c registers its suites after the suite's `run_regression.py` line without editing the file. Keep every hunk at these anchors.
- **`scripts/run_regression.py`:** one entry directly after `:273`.
- **`docs/FEATURE-COVERAGE.md`:** `:30` (the E1 row).
- **New files:**
  - helix-common `dms/integrity/ImageForensics.java` and `dms/integrity/ImageMetadataReader.java`;
  - decision `service/OpportunityPropensity.java`;
  - `scripts/e2e_image_forensics.py`;
  - `docs/handoff/u5-lane-f.md`.

## Do not touch

- **The common brief's list:** `CLAUDE.md`, every `application.yml`, `run-all.sh`, the compose files, `.github/workflows`, `scripts/e2e_smoke.py`, `scripts/_ai_safety_harness.py`, `scripts/_knowledge_harness.py`, `MasterSeeder.java`, `MasterDataService.java`, `DecisionService.java`, `docs/DEPLOYMENT-HA-DR.md`, `scripts/airgap_check.py`, `docs/HTTP-CLIENT-INVENTORY.md`, `sbom/`, the i18n catalogues and the root pom.
- **E1's other parts:** `PdfForensics.java` (read only; its `MODIFIED_TOLERANCE` is reused), `CertificateCheck`, `ValidityCheck`, `MalwareScanService` and the scanners, `DocumentText.java`, `DocumentStoreService.java`, `DocumentReadGuards`, the integrity entities and every integrity migration.
- **U4's ground:** lane b's e-sign / e-stamp files in helix-common `dms/` (the ESIGN channel) and lane f's helix-common `llm/`. This lane adds no egress channel, no `LlmEgressPolicy` change and no prompt.
- **F4's other parts:** `OpportunityScoringPolicy.defaults()` and `:130-135`; `OpportunityScoringValidator.java`; `MasterController.java`; `IntelReadClient.java` (read only); `UpstreamClient.java`; `OpportunityAction.java` and its repository; `TYPES`.
- **Owner-facing screens:** `screens.ts` (the F4 description at `:123` stays as is), `RoleDashboard.tsx` and `api.ts` (no new call).
- **The suites that upload images:** no edits. Their integrity output changes (D9), but none asserts it. Re-run them.
- **U2 lane d's files:** `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md` and the PAN_VERIFY / CKYC domain data.
- **The FinExtract ICON template:** leave it alone.

## Mutation proofs

One per guard. Name in the handoff each line reverted and the check that failed.

- **M1.** Report CRC mismatches on a broken walk → `e2e_image_forensics` F fails (a WARN appears on the 69-byte fixture).
- **M2.** Return no finding for an unreadable image → F fails (no `IMG_STRUCTURE_UNREADABLE`, report `NO_FINDINGS`).
- **M3.** Make `IMG_DATA_AFTER_END` blocking → D's first case (`blocking: false`, `FINDINGS_OPEN`, served) and L's no-quarantine check fail.
- **M4.** Put the EXIF Artist / GPS into the summary → H fails.
- **M5.** Detect by declaration before magic → G fails (the JPEG named `.pdf` goes to `PdfForensics`).
- **M6.** Drop the MPF / XMP-container accounting → D's MPF and container cases fail.
- **M7.** Parse XMP with an entity-resolving XML parser → H's canary count fails.
- **M8.** Apply PNG's 24-hour tolerance to JPEG's before-capture rule → C's two-minute case fails.
- **M8b.** Drop the 60-second allowance (strict to the second) → C's 30-second case fails.
- **M9.** Match any Software tag → B's firmware case fails.
- **M10.** Remove the inflate cap → E's zTXt case fails (time or size).
- **M11.** Add PROPENSITY to `defaults()` → `e2e_rm_opportunities` 6b-A fails. The shipped record is seeded only when absent (`MasterSeeder.java:844-850` `seedShipped`), so this proof needs a FRESH `HELIX_DATA_DIR` (a new stack from `run-all.sh` on an empty data directory); on a stack that already holds the record the mutation is invisible and proves nothing.
- **M12.** Renormalise shares over the stated components → 6b-D fails.
- **M13.** Read an origination outage as READ 0 → 6b-E fails.
- **M14.** Count DISMISSED rows as approaches → 6b-C's Q case fails.
- **M15.** Count every status as sanctioned → 6b-C's Q `sanctionedInLookback` 0 fails.
- **M16.** Drop the shares-sum check → 6b-B fails.
- **M17.** Add PROPENSITY to `TYPES` → 6b-C's 400 fails.
- **M17b.** Drop the PROPENSITY weight range check (let any number join the sum) → 6b-B's weight-150 case fails: the refusal says "sum to 100" (they sum to 240) instead of naming the weight.
- **M18.** Drop the PDF branch's `else if` ordering (call `PdfForensics` for an image) → K or G fails.

## Decisions taken (conservative defaults)

- **D1. No migration, no seeder.** The findings and the report already hold every output, and the lane caps its own sizes because the declared lengths are not enforced (item 1). Decision `V99.8.630`–`639` is left unused and lost. `@Order(62)` is unused: propensity is absent from the seed, and the editor list is a code constant like `PdfForensics.EDITOR_PRODUCERS`. If review shows a column is needed, take `V99.8.630` with its twin and a rows-present proof (`e2e_flyway_migration.py`), and say why.
- **D2. Deterministic, byte-level, no new dependency.**
  - There is no model, and no pixel decoding in Tiers 1–2. No JDK `ImageIO` either: decoding untrusted images is a known bomb and parser-bug surface that the marker / chunk walk avoids.
  - Tier 3 decodes only Huffman data, bounded.
  - No AI-BOM / SBOM change, no egress path, no HTTP client.
- **D3. Severities mirror `PdfForensics`.**
  - Date inconsistencies, data after the end, a CRC mismatch and chunk anomalies are WARN: a person looks.
  - An editor's name, a type mismatch, standard tables and a thumbnail mismatch are INFO: noted.
  - Nothing is HIGH or blocking.
- **D4. Malformed is not tampered, and it is never clean.** A structure the walk cannot follow is one INFO `IMG_STRUCTURE_UNREADABLE` with coverage INCOMPLETE, and the walk's other findings are dropped. A truncated file produces no fake CRC or anomaly finding. Every existing suite's image fixture lands here.
- **D5. Magic before declaration.** The bytes decide which analyser runs. A declaration that disagrees is a stated INFO, never a reason to skip the check.
- **D6. No personal metadata leaves the file.** GPS, owner, artist, serial, comments and author fields are reported only as present / absent. Nothing new is declared in a data-protection catalogue, because nothing personal is stored.
- **D7. XMP is scanned as bounded text.** No XML parser, so no entity resolution and no fetch.
- **D8. Only new stores are analysed.** There is no re-check path (`DocumentStoreService.java:115` is the only call site). An image stored before the lane keeps its report, NOT_APPLICABLE tamper string included.
- **D9. Changed outputs** (handoff §6). These are the lane's only answers that are not byte-identical:
  - a stored file starting with a JPEG / PNG signature gets `checks.tamper` = `{coverage, summary}` instead of the NOT_APPLICABLE string;
  - a malformed image reads `NOTES_ONLY` (one INFO) instead of `NO_FINDINGS`. This applies to every malformed image fixture in `e2e_scanned_ocr` (part A), `e2e_cross_lingual`, `e2e_doc_ocr`, `e2e_collateral_upload`, `e2e_policy_library`, `e2e_prompt_injection`, `e2e_dms_crm` and `e2e_cam_guardrails`, and none asserts it;
  - a well-formed image with no indicator (`e2e_scanned_ocr` part C's Pillow PNGs) stays `NO_FINDINGS`; only its `checks.tamper` becomes `{coverage: FULL, summary}`;
  - an image declared as a PDF is analysed as an image;
  - the NOT_APPLICABLE wording now names PDF, JPEG and PNG;
  - the unknown-factor refusal lists PROPENSITY.

  With PROPENSITY absent, every book, score, band, suggestion and action snapshot is byte-identical.
- **D10. PROPENSITY is optional, closed and non-actionable.**
  - It is absent as shipped.
  - Its weight counts in the 100.
  - Unstated components are not renormalised: a missing read can only lower the signal.
  - An outage is NOT_STATED, never 0.
  - The extra read happens only while it is in force, and outside any transaction.
  - It adds no suggestion and is not an opportunity type.
- **D11. Repeat borrowing counts sanctioned applications only** (APPROVED, CONDITIONALLY_APPROVED, DISBURSED). A declined, withdrawn, returned or in-flight application is listed in the facts but does not raise the signal (Q-f4).
- **D12. Mixed versions fail safe.** A decision-service older than this lane reads a payload naming PROPENSITY as invalid (`validate`), so it scores on BUILT_IN_DEFAULT with the warning (`OpportunityService.java:131-144`). It never half-reads it.

## Open questions

For the owner; only those that would change an answer.

- **Q-f1.** Should the image-editor list be governed (a maker-checker master read by every service's DMS) rather than a code constant like the PDF editor list? Default: a code constant; adding a tool is a code change.
- **Q-f2.** Should unaccounted data after the image end be WARN (a person dispositions it) or INFO? Default: WARN, with MPF, XMP-container, motion-photo and padding trailers accounted.
- **Q-f3.** Should the standard-table re-save note and the thumbnail mismatch be WARN? Default: INFO, because phones that use the standard tables and cameras that pad fixed-size thumbnails are innocent causes.
- **Q-f4.** Should a declined or withdrawn application count toward repeat borrowing (it shows appetite), and are these two components the bank's intended reading of "propensity"? Default: sanctioned applications plus verified conversions only.
- **Q-f5.** Should the shipped `OPPORTUNITY_SCORING` carry PROPENSITY, with the positive weights rebalanced? Default: absent; a bank adds it by maker-checker.
- **Q-f6.** Should HEIC, TIFF or WebP uploads be analysed? Default: no. They read NOT_APPLICABLE, as every non-PDF file does today.

## Proposed CLAUDE.md text

For the integrator. Two edits.

- After "a matched signature can only be rejected." in the bullet beginning "**Every stored document is scanned and checked; only a quarantine changes anything**":

  > JPEG / PNG files are read by helix-common `ImageForensics` (chosen by the bytes' magic, never the declared type): EXIF / XMP editor and date indicators, data after the image end unless the file itself declares it (MPF, XMP container), PNG CRC and chunk-order anomalies, a declared-vs-detected type note. A structure the walk cannot follow is one INFO `IMG_STRUCTURE_UNREADABLE` (coverage INCOMPLETE), never clean and never a tamper finding. No image finding blocks; GPS / owner / serial / author metadata is reported only as present; XMP is scanned as text, never parsed as XML. `e2e_image_forensics`.
- After "need `value-chain-lead-approve` ≠ the proposer." in the bullet beginning "**RM next-best-action is deterministic, governed, and contacts no one**":

  > An optional `PROPENSITY` factor (absent as shipped; closed grammar; its weight counts in the 100) combines governed shares of repeat borrowing (sanctioned applications origination holds in `lookbackMonths`) and approach response (verified conversions ÷ TAKEN actions, `minApproaches`); an unstated component contributes 0 and is never renormalised, an outage is NOT_STATED, and it is never an opportunity type (`actionable: false`). `e2e_rm_opportunities` §6b.

No `docs/DEPLOYMENT-HA-DR.md` row is needed: the lane adds no lock, sweep, cache or in-JVM state. No `airgap_check.py` row is needed: no outbound path. No `HTTP-CLIENT-INVENTORY` change is needed: no new client.

## Verification notes

Read-only pass on `/home/user/CPS-LOS-base` (product/base `cd91fc72`). Re-check every anchor verbatim at `<cut>`.

1. **Floors** were computed numerically on both lines: decision `V99.8.450`. The block `V99.8.630`–`639` is above it and unused.
2. **Seeder orders** in use were listed from the tree. 62 is free and stays unused.
3. **One call site** for the integrity check (`DocumentStoreService.java:115`). `pdf` is not read after `:147`.
4. **Only refusal gates.** `refusal` (`:396-409`) refuses only REJECTED / QUARANTINED, and the three origination consumers call `refusalFor` (`DocIntelligenceService.java:98`, `CollateralIntelligenceService.java:189`, `CrossLingualService.java:129`).
5. **Existing PNG fixtures were parsed offline.** The two 69-byte fixtures break at IDAT, the two 97-byte ones break after IHDR, and the zero-padded ones have no valid first chunk type. This is why D4 exists: under a strict CRC rule, `e2e_scanned_ocr` alone would have produced eight FINDINGS_OPEN reports.
6. **No suite reads `checks.tamper`.** `NO_FINDINGS` / `FINDINGS_OPEN` are asserted on PDFs only.
7. **The scorer's reads run outside transactions** (`act` `:520-521`; `book` is not transactional). `Policy.factor` returns `Map.of()` for an absent factor (`:96-99`), so the absent path needs no `Policy` edit.
8. **`TYPES` excludes any new factor** (`:63-65`, refused `:517`), and the UI offers every non-penalty factor (`Opportunities.tsx:41`). That is why the filter ships with the grammar.
9. **U3 lane c's claims** (`OpportunityScoringPolicy.java:130-135`; `OpportunityService.java` `:113-117`, `:683`, `:725-730`, `:745`, `:790`; `Opportunities.tsx` after `:157`; the `run_regression.py` entries after `e2e_rm_opportunities`; the FEATURE-COVERAGE F4 row) are not touched by any hunk here.
10. **No client name and no model identifier appear in this brief.**

**Residual risks.**
- U4 lane b also works in helix-common `dms/`, but does not edit `DocumentIntegrityService.java`; a moved line number in a neighbouring file is the only residual risk.
- No other lane edits `e2e_rm_opportunities.py` (U3 lane b only re-runs it). Its new `run_regression.py` description goes in handoff §9, because U3 lane c inserts three entries directly under `:278`.
- Both lanes' `run_regression.py` neighbours may move.
- A bank that enables PROPENSITY adds one origination read per obligor per book read.
- A phone format that appends an undeclared trailer would read FINDINGS_OPEN until a person accepts it (Q-f2).

## Verification notes (adversarial pass)

A second read-only pass on `/home/user/CPS-LOS-base` (product/base `cd91fc72`) opened every line this brief cites. What it changed, and why:

1. **The branch anchor is `:146-157`, not `:145-157`.** `:144` is `} else {` and `:145` the `try {` whose catch is `:176-180`; the hunk sits inside the `try`. Fixed in "What exists", item 4, "Shared files" and `u5-brief-f.coedits.json`.
2. **The 2000-character `checks` column holds the whole map** (malware `:101-106`, tamper, certificate `:162-167`, validity `:168-175`, one `LinkedHashMap` from `:100`), not the tamper entry alone. The 1800 budget for tamper alone could overflow the declared length by itself. Now: tamper ≤ 1400, enforced by the analyser with `summaryTruncated`, and the suite measures the whole map (< 2000) on every case.
3. **E1 suite helper lines** were off by two to three: `raw_get :63`, `dms_store :76`, `integrity :82`, `codes` / `finding :86-94`, `sha :97`, `main() :210-229`, `run() :232-243`. `doc-integrity.tsx` reads checks through `ValueView` at `:164`, not `:162`. Scorer anchors: `score` `:236-272`, `crossSell` `:390-409`, `convert` `:556-601`, `OpportunityAction.actedAt` `:63-65`. The seeder list now names 27 (×2).
4. **A disposition rule was missing:** a reason under 5 characters is 400 (`:456-457`), between the action check and the uploader check. The suite's case I already asserted it.
5. **Missed image fixtures.** `e2e_cam_guardrails.py:721-723` (a 66-byte PNG whose IDAT CRC is 0 and whose walk then runs past the file, so it is UNREADABLE / NOTES_ONLY, with no CRC finding), and `e2e_scanned_ocr.py` part C (12 well-formed Pillow PNGs that stay `NO_FINDINGS` with only `checks.tamper` changed). Both are added to "What exists", D9 and the re-run list. Neither suite asserts integrity (parsed offline, read only).
6. **The JPEG before-capture rule** now copies `PdfForensics`' own 60-second allowance (`:508`) instead of being strict to the second. This keeps "severities and allowances mirror `PdfForensics`" true. Suite C: 2 minutes before is WARN, 30 seconds before is none. M8 was updated and M8b added.
7. **Mutation visibility.**
   - §6b-B's fault cases now start from a VALID base (the §C probe, itself checked as an accepted draft). `validate` collects every error, so a fault planted on the 110-sum base would stay 400 under M16.
   - §6b-D asserts `s1 > 0` before comparing `0.5·s1` with `s1`.
   - §6b-C asserts only RM A acted on P.
   - Case D's first case asserts not-blocking, FINDINGS_OPEN and served (M3).
   - Case L stores its images through `H.upload`, so "no extraction QUARANTINED" has rows.
   - M11 needs a fresh `HELIX_DATA_DIR`, because the seed is absent-only.
8. **Case J's "the same shared store" was wrong.** Each service has its own DMS and integrity tables; what J proves is that the analyser runs from helix-common.
9. **U3 lane b's ground was misstated.** U3 lane b edits nothing in `OpportunityService.java`. It calls `score(...)` (`:236`) and `actionView` (`:654`) from a new unit-book class (cap 200). So PROPENSITY, once in force, also reaches the unit book (up to 200 origination reads per unit-book read). "Shared files", the coedits risks and the re-run list (`e2e_unit_scoped_reads`, after U3 lane b merges) now say so.
10. **The parse rule for `createdAt`** is `OpportunityService.parse` (`:603-614`, private), copied into `OpportunityPropensity` without changing visibility. Origination serialises the `Instant` as ISO-8601 (`LoanApplication.java:127-129`, entities returned by `OriginationService.java:452-455`).
11. **A duration budget for `e2e_rm_opportunities`** was added: under the 900 s default (`run_regression.py:421-422`), measured and recorded. It is proposed for the 1800 s set only in handoff §9, because U4 lane f edits those lines.
12. **A Tier 1 cut order for the image part** was added, so a short week ships a coherent floor and never `IMG_DATA_AFTER_END` without its accounting.
13. **Re-checked and found correct:**
    - the floors and the decision block;
    - seeder 62 free;
    - the single call site `DocumentStoreService.java:115`;
    - refusal-only gating;
    - the `OpportunityScoringPolicy` constants and validate ranges;
    - `TYPES` / `act` `:517`;
    - `Opportunities.tsx:41`;
    - U4 lane b's "Do NOT edit" list naming `DocumentIntegrityService.java`;
    - no client name and no model identifier in the brief.

**Residual risks (adversarial pass).**
- The other three `checks` entries were sized from the code, not measured on a live stack. If the lane measures more than about 600 characters on an image, the 1400 tamper budget must come down, and the handoff says by how much.
- With PROPENSITY in force, the unit book's cost scales with the unit (up to 200 extra origination reads per read). It is not measured by any suite this week.
- `e2e_scanned_ocr` part C runs only where Pillow and tesseract are installed. On a machine without them, the only well-formed-image regression evidence is this lane's own suite.

## Verification notes (third pass)

A third read-only pass on `/home/user/CPS-LOS-base` (`cd91fc72`). What it changed, and why:

1. **The PROPENSITY weight had no refusal.** Item 6 said the weight (0–100) joins the sum, but listed no message for a bad weight or a non-object factor, and §6b-B had no case for either. Added: `factors.PROPENSITY.weight must be a number from 0 to 100` (the shipped wording, `OpportunityScoringPolicy.java:89`) and `factors.PROPENSITY must be an object …`, both recorded before the sum check. Added the §6b-B cases weight 150 and a non-object PROPENSITY, and M17b. The sum check at `:94` runs only when no earlier error exists (`errors.isEmpty() && …`), so a weight refusal names the weight alone. The brief now says so, and says that the key block runs only for an object, so the "no other case's message" assertion holds.
2. **The UI filter had no proof.** No suite runs the type picker with PROPENSITY in force. Added a one-time manual check under item 7, recorded in the handoff (see the residual risks).
3. **The per-obligor cost was understated.** `propensity()` also queries `opportunity_actions` once per obligor, although `book()` bulk-reads them at `:197`. That stays, because `score()`'s signature is U3 lane b's call site. The cost bullet now names both reads.
4. **Anchors corrected:** certificate `:162-167` and validity `:168-175` (were `:159-166` / `:167-175`, in "What exists" and in adversarial note 2); disposer ≠ uploader `:463-466` (was `:465`).
5. **Re-checked and found correct:**
   - `DocumentText.pages` answers a PDF parse failure without throwing (`DocumentText.java:81-121`), so case G's JPEG named `.pdf` reads its certificate NOT_ASSESSABLE with no `INTEGRITY_CHECK_INCOMPLETE`;
   - `Opportunities.tsx:41` filters `!f.penalty` only;
   - `factor()` always puts `penalty` (`OpportunityService.java:274-290`);
   - the U3 lane b / lane c claims;
   - `MasterSeeder.java:844-850` absent-only (M11's fresh-store note);
   - no client name and no model identifier anywhere in the brief.

**Residual risks (third pass).**
- The type-picker filter is checked by hand once. No regression suite would catch it if it were dropped later.
