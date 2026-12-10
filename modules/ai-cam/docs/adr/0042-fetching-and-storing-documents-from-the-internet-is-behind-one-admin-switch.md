# ADR-0042 — Fetching and storing documents from the internet is behind one admin switch

**Status:** accepted · **Date:** 2026-11-02
**Amends:** ADR-0039 (the operator contact is no longer the only thing that keeps the
retrieval service off the internet: a business admin's switch, off until it is switched on,
is read first, before every request, and before anything is filed; a lookup it stops opens
no analyst fallback and counts as `blocked`); ADR-0040 (while the switch is off the industry
library keeps every report it holds and files, opens, approves and rejects none of them, so
"a lookup with no operator contact still files from the library" holds only while it is on);
ADR-0041 (the library list applies the document validity rule only while the switch is on)
**Builds on:** ADR-0014 (the precedent: one switch, off by default, with everything it
governs behind it)

## Context

The user asked: "All this fetching of documents from net and storage should stay behind an
admin config." Asked how, they decided four things:

1. **Off until enabled.** A new installation and an upgrade alike start with the switch off.
   They also said they "hope the document fetch and just serpapi fetch are two different
   items".
2. **One master switch** covers all fetching of documents from the internet and the storing
   of what is fetched.
3. **While it is off, the industry library's stored reports are kept but not served.** They
   are not filed into cases and not opened, and nothing is deleted.
4. **One business admin may change it**, audited like the other switches on the Settings tab.
   There is no maker-checker.

Before this, three levers touched outbound document traffic, and none of them was that
switch:

- **`CAM_RETRIEVAL_CONTACT`** (ADR-0039). With it empty nothing is sent. It is an
  environment variable, set at deployment by whoever runs the platform, not by the bank's
  business admin, and it is about naming the operator, not about permission. It also stops
  only the sending: an industry lookup with no contact still files the library's stored
  reports into the case (ADR-0040).
- **Country clearances** (ADR-0039 §8). Per country, under a legal sign-off. A lookup with no
  country given still asks GLEIF once before the gate can refuse it.
- **`CAM_RETRIEVAL_LOOKUP_PROVIDER`**, which switches the SerpApi market lookup off and
  nothing else.

The memo connectors (`connectors_search_enabled`, `connectors_news_enabled`) are a different
thing. They run in orchestration when a run is created, return titles and snippets, and
fetch no document (architecture.md §6). They read the same `connector_serpapi_*`
settings as retrieval's market lookup, and the user asked for the two to stay different
items.

## Decision

### 1 — One setting, off until a business admin switches it on

`internet_documents_enabled` in master-config's settings, `False` in `DEFAULT_SETTINGS`. A key
with no stored row reads as its default, so an upgraded deployment, which has no row for it,
is off exactly as a new one is. The name avoids "retrieval", which on the Settings tab and in
the environment already means large-document RAG (`rag_mode`, `CAM_RETRIEVAL_BACKEND`).

- **Only a stored value that is exactly `True` is on.** The bundle import stored settings
  unchecked before this, so a row may hold `"true"` or `1`; neither is on.
- **Strict everywhere it is written.** `PUT /api/masters/settings` types it `StrictBool`:
  `"yes"`, `1` or `"true"` is a `422`. `POST /api/masters/import-bundle` restores it only when
  the bundle holds a real `true` or `false`; anything else is left out of `settings_restored`,
  and the response's note says
  `(internet_documents_enabled was not true or false, so it was not restored)`.
- **One business admin changes it** (`masters:settings`), on the Settings tab under the
  heading "Documents from the internet", with the checkbox "Fetch and store documents from the
  internet", placed above "External connectors". Its hint says what it covers, that it starts
  off, what stops while it is off, that documents already filed in cases are not affected, and
  that it is independent of the web search and negative-news connectors below it.
- **The flip has its own audit event.** `settings.updated` is emitted as before, and beside it
  `settings.internet_documents_changed` (`entity_type: settings`, `entity_id: global`,
  `detail: {before: bool, after: bool, via: "settings" | "bundle", rev_before, rev_after}`),
  only when the effective value changes. The Settings tab sends every key on every save, so
  `settings.updated` alone could not single the flip out of an ordinary save. The event is
  configuration-family, so it is on the business admin's *Configuration changes* page, which
  draws it as the flip it is, with the two revisions as rows of their own. `rev_before` is the
  settings revision read under the hold before anything was written (the one a PUT's `rev` is
  checked against), and `rev_after` the one the save left, the `_rev` the next read gives:
  the import reads its rows back as stored before hashing them, as the PUT does. In sequence,
  one flip's `rev_after` is the next one's `rev_before`, so a trail that received two flips in
  the other order can be put back in order by them. The flip is emitted first, after the
  commit: before `settings.updated` in the PUT, and before `master.bundle_imported` and
  `settings.updated` in the bundle import, since each of those emits may wait out its timeout
  ahead of it (P2, below).
- **The PUT now returns `_rev`.** Without it the tab's next save sent no revision, skipped the
  `stale_settings` check, and could silently undo another admin's flip made in between. It
  is the `_rev` the next read gives, whatever session the rows came from: `_settings_rev`
  takes each row's `updated_at` as the UTC instant it is (a naive one as UTC already), and
  the PUT reads its rows back as stored (`db.expire_all()`) before it hashes them. Hashed as
  the save's own session still held them, a row the save had updated carried a stamp other
  than the one stored, and every second save on the screen was refused as stale (B1, below).
  It hashes the rows of the keys in `DEFAULT_SETTINGS` and nothing else the table holds: the
  LLM egress keys `PUT /api/masters/llm-config` writes are kept in the same table, and hashed
  with them, an admin's save of the LLM endpoint made every open Settings screen stale (P1,
  below). The GET, the PUT's check and the `_rev` it returns all come from `_settings_rev`.
- **The revision check and the writes are one compare-and-set.** The PUT holds the settings
  table before it reads the rows it checks (`_hold_settings`): `BEGIN IMMEDIATE` on SQLite,
  the transaction's first statement, and `LOCK TABLE settings IN SHARE ROW EXCLUSIVE MODE`
  on PostgreSQL. It keeps the hold until it commits, and reads its rows back and hashes them
  before the commit, so the `_rev` it returns is of what it saved and of nothing saved after
  it. Of two saves made from one revision, the second waits for the first to commit, reads
  what it wrote, and is refused `409 stale_settings` ("these settings were changed elsewhere
  (by another admin, or on another screen) since this screen loaded them; reload and re-apply
  your change", true also when the save that won was the same admin's, P5), and the trail
  credits the flip to the admin who made it, once. The hold is the database's own, so it
  holds across workers and processes; it is a table lock rather than a row lock because a row
  another save is inserting, or a table with no rows yet, has no row to lock. It blocks every
  other write to the table, and no read: the switch's own route answers during a save. The
  bundle import takes the same hold before it reads anything, whenever it restores settings.
  `settings.updated` and the flip event are emitted after the commit, so no audit call is
  made while the table is held (C1, below). PostgreSQL waits on the lock for as long as it is
  held. SQLite waits for its write lock for the driver's busy timeout, five seconds, which
  `make_engine` leaves as it is; a save, or an import restoring settings, kept waiting longer
  is refused `409 settings_busy` ("another configuration change was being saved at that
  moment; try saving again"), with nothing read or written, where it answered `500` (P3,
  below). The Settings tab reloads the settings for `stale_settings` and shows the message;
  for `settings_busy` it shows the message alone and keeps the edit, which the admin saves
  again.

### 2 — What it covers

**Every request the retrieval service sends to the internet.** All of it goes through
`PoliteFetcher.get` (ADR-0039 §1), so all of it is covered:

- GLEIF, even before the country gate;
- the registry feeds: SEC EDGAR, Companies House, EDINET and DART;
- the SerpApi searches retrieval runs: the market lookup that finds a company's site, and the
  industry open search with its landing searches;
- robots.txt and terms pages;
- company pages and documents, publisher pages and report files.

**Storing what is fetched, and serving what was stored:**

- the industry library's file store (`<data_dir>/retrieval/library/`) and its new entries;
- filing a fetched copy, or a library copy, into a case;
- opening a stored library copy, and approving or rejecting a held one.

### 3 — What it does not cover, and never reads

- **The memo connectors.** `connectors_search_enabled` and `connectors_news_enabled` keep their
  own switches. Orchestration never reads `internet_documents_enabled`, and the switch keys off
  none of the `connector_serpapi_*` settings the two share. This is the user's "two different
  items": retrieval's own SerpApi calls find documents, so they are under this switch; the
  connectors' do not.
- **Case copies already filed.** A copy fetched from a company's site, or filed from the
  library, is a case document under that case's own retention and legal hold. It stays
  readable in the viewer, in memo grounding, in RAG and in chat.
- **Manual paths.** An analyst's own upload, and `POST /api/retrieval/fallbacks/{id}/resolve`,
  which names a document the analyst added.
- **Reads of records.** Receipts, the link register, the review queue and its decisions,
  lookups, fallbacks, and the library list, which is metadata.
- **Links a person's own browser follows** (the SPA's outbound links). The platform fetches
  nothing there.
- **Other outbound traffic:** model egress, OIDC, SMTP, Opik, Azure Blob and the AV scan.

### 4 — Read by the services that act, failing closed, at most ten seconds stale

- **Master-config serves the switch alone**: `GET /api/masters/settings/internet-documents` →
  `{"enabled": bool}`, under `masters:read`, which the service identity holds. It reads the
  stored row and nothing else. The settings GET asks the genai gateway for its `_llm` block for
  up to five seconds; a reader with a three-second timeout that fails closed would read every
  slow gateway as off.
- **The retrieval service's read** is `resolver.fetch_internet_documents_enabled()`, with a
  3-second timeout. It returns `True` only for `{"enabled": true}` and `False` only for
  `{"enabled": false}`, and raises `SwitchUnreadable` on an outage, an error or any other body.
  One read answers for 10 seconds (`INTERNET_DOCUMENTS_TTL_SECONDS`), success and failure
  alike: an EDINET lookup alone can send up to 400 requests, each one asked about first. The
  10 seconds run from when a read begins, and the timeout bounds each wait of the read, not
  the read as a whole, so a read of master-config that takes longer than that is used once, for
  the request that waited on it. The switch is asked before the fetcher waits out the host's
  pacing interval and resolves the host, so that wait and that resolution add to the lag (the
  lag bound, a residual, *What this does not do*). The lookup
  reaches it through a new last field of `Collaborators`, `internet_documents`, which
  `default_collaborators` wires to that function; `None`, a test fake built without one, is
  not gated, as for `validity_rule`. The routes ask the collaborator when one is set and the
  resolver's own read otherwise, so production is always gated.
- **The document service reads it for itself** (`document/resolver.py`, the same route, 3
  seconds, the same 10-second cache), returning `True`, `False`, or `None` when it cannot be
  read. The receiving end of a filing holds even while the sending end's cache lags.
- **Unreadable is off, everywhere.** Only the words differ: "could not be read" rather than
  "is switched off", so an admin sent to the Settings tab is not told to change what is already
  on. What a stop records says which it was, `"off"` or `"unreadable"`, so the screens can
  keep the two apart (§6).

### 5 — Where it is enforced

Each layer closes a hole the others leave.

**R1. The two lookup routes refuse first.** `POST /api/retrieval/lookups` and
`POST /api/retrieval/industry-lookups` read the switch on their first line, after the
permission check and the body's validation and before the case is scoped, the country gate,
the operator contact or anything else:

- off: `409`, code `internet_documents_off`, "Fetching documents from the internet is switched
  off. A business admin can switch it on under Masters > Settings.";
- unreadable: `503`, code `upstream_unavailable`, "Whether fetching documents from the internet
  is switched on could not be read, so nothing was fetched.".

Nothing is written: no lookup row, no audit event, no fallback, no per-country count. The
industry route is refused even when the library alone would answer it, because filing a
library copy into a case is serving it. A refusal for a case the caller could not see says
nothing about that case.

**R2. Before every request is sent, each redirect hop included.** `_Guarded.get` asks the
lookup's `_before_send` before it calls the fetcher, and again before every redirect hop after
the first, because each hop is a request of its own (up to `MAX_REDIRECTS`, five, each paced
and waited on). Off, or unreadable, the lookup stops the way it stops for a missing operator
contact: every kind still open is given the switch's reason, a note says "the lookup stopped:
<reason>", and `_Halt` unwinds it. It never raises a `FetchError` (GLEIF would note it and
carry on, a feed would read it as unavailable, robots.txt as unreadable) or a `Barrier` (a
barrier record and a cool-down nobody met). Once a lookup has read the switch off, it stays
off for that lookup.

The first question is asked outside the fetcher's per-hop screen. A hop's question is asked
inside it, and so is the robots.txt of a redirect hop's host, which the screen reads through
the same guarded fetcher (the entity's `_judge_hop` among them), so the switch can read off
inside a screen. An exception raised from a screen becomes a refused URL
(`PoliteFetcher._ask`: "the screen could not decide (_Halt)"), which robots.txt reads as
"could not be read", and that flags the site for review. So `_Guarded` is told whether the
lookup's switch has read off (`halted`), and a `FetchError` from a request during which it
read off is raised again as `_Halt`. The halt never comes out as `refused_url`, as a site's
terms failing `terms_unclear`, as a review item or a `retrieval.site_flagged` event, or as an
industry `fetch_failed` row ("the report could not be fetched: …", naming `_Halt`). While the
switch reads on, every `FetchError` is raised exactly as the fetcher raised it, so a hop its
screen refuses is refused as before (B2, below).

- A halt in the middle of an industry search reaches the filing steps in its `finally`
  block, which all run to their end on the switch's skip.
- The landing check, which catches every exception, says the switch and never "stopped on an
  internal error"; the report it could not check is neither kept nor filed.
- A landing search the switch stops says the switch's reason, not "no request may be sent".

**R3. Before anything is filed.** The entity lookup reads the switch before its session opens
whenever it downloaded anything for a kind, and `_file` then files nothing. Its kinds are
neither `fetch_failed` nor put back as analyst fallbacks. The industry lookup checks before it
opens a library copy (`_file_plan`, before `read_report`) and before it files a copy
(`_file_copy`), and skips with `internet_documents_off`, a new code in `SKIP_CODES`.

**R4. Before anything is stored.** Before `store_report` (in `_hold`, for a held report, and
`_into_library`, for a new active one) the switch is asked. Off, nothing is written to the
library's file store and no `LibraryEntry` is made; the report is skipped with the switch's
reason.

Nor is an entry rewritten once the switch has read off. The `finally` filing steps still
decide what the lookup found, and two of them used to open a stored copy or write an
entry's scope. An active entry found again by its address, and scoped to another market, is
no longer rescoped from its stored copy: `_known_row` skips it with `internet_documents_off`
before `_rescope`. The same bytes found again at an address the library does not hold leave
the entry's scope as it is: `_scoped_as` returns the entry untouched, and the filing after
it is refused for the switch (`_file_copy`), so the row gets the switch's reason and its
download a `refused` receipt. And a lookup that reads the switch off when it starts, after
the country gate, runs no validity hook of its own (`_flow`): the validity master is not
read, and `mark_stale` and `revive_valid` do not run, as on the library list (R6), since the
hook stales, revives, holds and withdraws, reading stored copies to do it (B3 and B4, below).

**R5. In the document service, as defence in depth.**
`POST /api/cases/{id}/documents/retrieved` reads the switch itself, before anything else and
before a session opens, and refuses with `409 internet_documents_off` when it is off ("…, so
nothing fetched from it is filed into a case. …") or cannot be read. The refusal's
`details.switch` says which read refused it, `"off"` or `"unreadable"`. Retrieval reads that
refusal as the switch, never as `fetch_failed` or `filing_refused`, and by that read
(`filing_switch_reason`): `FILING_SWITCH_UNREADABLE` for `"unreadable"`, else
`FILING_SWITCHED_OFF`, whose words also allow that the setting could not be read there, for a
refusal that does not say.

**R6. The library routes.**

| Route | While the switch is off |
|---|---|
| `GET /api/retrieval/library` | Listed: it is metadata. The validity hook does not run, so the list stales, revives, holds and withdraws nothing and emits no `settings.retrieval_library_validity_applied`; a lookup re-applies the rule before it files anything once the switch is on. The response adds `"internet_documents": "on" \| "off" \| "unreadable"` |
| `GET /api/retrieval/library/{id}/file` | `409 internet_documents_off`, checked first; the stored copy is not opened |
| `POST /api/retrieval/library/{id}/approve` | `409 internet_documents_off`, checked first. The reviewer cannot open the copy, so cannot judge it, and an approved report is filed into every later case |
| `POST /api/retrieval/library/{id}/retire` on a `held` entry (the reject) | `409 internet_documents_off`, after the `404` and the `409` "already retired". A reject deletes the stored bytes, which the switch keeps |
| `POST /api/retrieval/library/{id}/retire` on any other entry | Retired as ever: that only narrows what is filed, and keeps the bytes |

Where a route refuses and the switch cannot be read, the answer is `503 upstream_unavailable`
instead, saying what was not done: "the stored copy was not opened", "the report was not
approved", "the held report was not rejected".

**R7. Startup and the sweeps run regardless, and never read the switch.** The startup sweep
(`_hold_unevidenced_entries`) only narrows what can be filed and sends nothing;
`_abandon_interrupted_lookups` and the receipt retention sweep are housekeeping. Master-config
may be down when the service boots, and startup has no `try`.

### 6 — What a lookup the switch stopped records

- **An entity lookup** ends `blocked`, or `partial` when it had already retrieved some of
  its kinds (a country-gate stop, a failure and a barrier still take precedence, as before).
  Every kind it had not retrieved, whatever else that kind had met, is an outcome with
  `status: "blocked"`,
  `reason_code: "internet_documents_off"`, `fallback_id: null`, the `receipt_id` of its
  download when it had one, and `switch: "off" | "unreadable"`, which read of the switch
  stopped it. The reason is one of four sentences in `models.py`, which `engine.py` imports:
  the switch is off (`SWITCHED_OFF`), it could not be read (`SWITCH_UNREADABLE`), or the
  document service refused the filing for it, off there (`FILING_SWITCHED_OFF`) or unreadable
  there (`FILING_SWITCH_UNREADABLE`). `SWITCH_STATES` maps each to `"off"` or `"unreadable"`.
  `SWITCH_UNREADABLE` reads "whether fetching documents from the internet is switched on could
  not be read, so the lookup stopped as it does when the switch is off: nothing more was sent,
  stored or filed", and never calls a read that failed "read as off" or "switched off". The
  words it first had ("…could not be read, so it was read as off: …") are kept as
  `_SWITCH_UNREADABLE_BEFORE`, mapped to `"unreadable"` too, so a lookup stored with them
  still says which read stopped it (P4). `FILING_SWITCHED_OFF` is the one sentence for a
  refusal whose `details.switch` is `"off"` and for one that does not say, so its words hedge:
  "…switched off there, or could not be read: …". An admin's setting is nothing for an analyst
  to fetch by hand, so it opens no fallback.
- **The per-country counts** take it as `blocked` and add nothing to `fallback_items`, as they
  do for a country-gate stop and a missing operator contact. It is not a licence case.
- **An industry lookup** gives each report it did not keep or file a `skipped` row with
  `reason_code: "internet_documents_off"`, the reason, the `receipt_id` of its download (null
  for a library copy left unopened, which was never downloaded) and `switch: "off" |
  "unreadable"`, and ends `blocked` when the case holds no report. A report already chosen
  whose own request the switch stopped (its robots.txt, the request, or a hop of its
  redirect) is never a `fetch_failed` row: `_fetch_report` gives it such a row at the report's
  address, with no receipt, since nothing was downloaded, and the halt goes on (C2). A halt on a
  page before any report was chosen leaves no row, as for a report the search had not
  reached.
- **A report that was to be held is not said to be held.** When the switch keeps a report the
  lattice would have held out of the library (`_hold`, then `_unstored`), nothing is held:
  its receipt is `refused`, and its `free_release` check, `pass: null`, reads "Not held for an
  analyst's review, and not filed: the switch for documents from the internet stopped the
  lookup before the report was kept. It would have been held because <the held reason in
  plain words>" (`unheld_words`), never "Held for an analyst's review: …" (C4).
- **Each lookup says whether the switch stopped it, and by which read.** `stopped_by_switch`,
  on an entity lookup and an industry lookup alike, is `"off"`, `"unreadable"` or `null`. It
  is read back from the note every lookup the switch stopped keeps, "the lookup stopped:
  <reason>" (`stopped_by_switch` in `models.py`), so it needs no migration, is set when the
  lookup stopped before it wrote any row, and reads a lookup recorded before the field as
  well. Rows and checks recorded before carry no `switch` or `state`; the screens chip them
  as off and tell them in words that allow the setting could not be read (C3, P8).
- **Receipts are written for the requests actually sent.** A download the switch kept out of
  the case or the library gets its receipt, `outcome: "refused"`, with a check
  `internet_documents: {pass: false, detail: <the reason>, state: "off" | "unreadable"}`. The
  bank owes the record of a request it made (spec AC6), and a receipt is that record, not
  document storage, although it holds the robots.txt and terms text read for it. Receipts are
  kept and stay readable.
- **The halt itself opens no review item and writes no barrier record.** Review items and
  barrier records from real answers the lookup met before it stopped are kept, because
  dropping a real barrier would lose the memory that keeps the next lookup off that site.

### 7 — What the screens say

- **`GET /api/retrieval/status`** (`retrieval:run` or `retrieval:read`) →
  `{"internet_documents": "on" | "off" | "unreadable"}`, for the case cards to say before
  anyone asks for a lookup. A business admin, who owns the switch, holds neither capability
  and is refused; they read the switch on the Settings tab.
- **The Public documents and Industry reports cards** show it to every reader, an auditor
  included. The case page reads it once for both cards, for a reader who holds
  `retrieval:run` or `retrieval:read`, and passes the one reading down
  (`checkInternetDocuments`, into an `InternetDocumentsReading`). Off, the cards show
  "Fetching documents from the internet is switched off. A business admin can switch it on
  under Masters > Settings."; unreadable, "Whether fetching documents from the internet is
  switched on could not be read, so no lookup can be started now: the service would refuse it,
  with nothing fetched. Try again shortly." "Look up documents", "Find industry reports" and
  the "Refresh from the web" box are disabled unless the status reads `on`, while it is still
  loading included. Lookups already listed, their receipts and
  fallback resolve are untouched. A `409 internet_documents_off` from a run on either card
  turns both to off. The banner, off or unreadable, offers "Check again", which reads
  `GET /api/retrieval/status` again for both cards at once ("Checking…", disabled, while it
  does) and gives the run controls back on both when it reads `on` (S5, C5). When it reads
  the same answer as before, the banner says so and why it may: "Still switched off. A change
  made under Masters > Settings can take up to about ten seconds to show here.", or "Still
  could not be read. Once it can be read again, it can take up to about ten seconds to show
  here." (C6). An answer that changed, off to unreadable or back, shows that state's banner
  with no "Still". Every screen says a read that failed "could not be read", as the service,
  the rows and the receipts do, and the chips "switch unreadable" (P9).
- **A lookup the switch stopped is labelled by the switch, and by which read.** A `blocked`
  lookup reads "stopped — switched off", or "stopped — switch unreadable" when the read
  failed, on either card, never "blocked — nothing fetched" over the receipt of a download it
  made. The label keys on the lookup's `stopped_by_switch` when it is set, so an industry
  lookup the switch stopped before it wrote any row has it too, and on its rows' `switch` for
  a lookup from before the field; a lookup that ends `partial` keeps its own label. An entity
  row the switch stopped reads "not filed — switched off" when it names a receipt for its
  download, and "not fetched — switched off" when it names none, the first no longer
  beginning "Not fetched" (S2); an industry row reads "not filed — switched off", where it
  read plain "not filed" (C9). Stopped by a read that failed, each says "switch unreadable"
  in place of "switched off", and its words say the platform could not read the setting and
  that the lookup can be run again once it can, never that it is off (C7). A row's words for
  off follow what its record says (`switchSaid`, `switchRowText`, `industrySwitchRowText`):
  where its `switch` says `"off"` they say it was switched off, with no hedge
  (`SWITCHED_OFF_UNFILED_ROW`, `SWITCHED_OFF_ROW`, `INDUSTRY_SWITCHED_OFF_ROW`); where it does
  not say, a row from before the field, or where its reason is `FILING_SWITCHED_OFF`, whose
  own words hedge, they add "…, or the setting could not be read, …"
  (`SWITCH_UNSAID_UNFILED_ROW`, and the code's own words for `internet_documents_off`). The
  chips say "switched off" for both (P8).
- **A receipt the switch stopped says so.** On an entity receipt and an industry one alike, a
  receipt that is neither filed nor held, whose `internet_documents` check did not pass or
  whose row carries the code, is headlined "Nothing was filed from this download: fetching
  documents from the internet was switched off before it could be filed.", with the chip "not
  filed — switched off" (S1). The note under it follows what the record says, as a row's
  words do (`receiptSwitch`, P8): where the check's `state`, or with no failed check carrying
  one the row's `switch`, says `off`, it is "No site refused this download."; where neither
  says, or the check's own detail is `FILING_SWITCHED_OFF`'s, it is "Or the setting could not
  be read, which stops it the same way. No site refused this download."
  (`RECEIPT_SWITCH_UNSAID`). When the check's `state`, or with no failed check the row's
  `switch`, says `unreadable`, it is headlined
  "Nothing was filed from this download: whether fetching documents from the internet is
  switched on could not be read, so it was not filed.", followed by "The platform files
  nothing while it cannot read that setting, whichever way it stands. No site refused this
  download.", with the chip "not filed — switch unreadable" (C7, `receiptSwitch`). Its check
  is drawn as "Documents from the internet switched on" under its own heading, "Checked on
  this platform before filing", and is neither among the four checks nor among the checks
  made on the report itself (S1). Inside the receipt a check's label wraps
  (`.rt-receipt .rt-checks th`), so the free-release check's label, a sentence long, no
  longer pushes its chip and detail off the dialog; every other detail table keeps its labels
  on one line (C8). The label column is 40% of its table, so every check table on a receipt
  lines up and at desktop widths only labels longer than about 45 characters wrap: at 1440
  wide each label column is 304 pixels, where they were 146 to 410 (P6). A check's detail and
  a value of the receipt's summary list wrap anywhere (`.rt-receipt .rt-checks td`,
  `.rt-receipt .kv dd`), and at 600 pixels wide and under a chip inside the receipt wraps
  between its words, so the dialog's body fits at 390 wide (348 pixels of 348), as it already
  did at 480, 800 and 1440 (P7). Nothing outside the receipt changes.
- **The Industry library tab** shows the banner from the list's own `internet_documents`, its
  own reading, since it is not on the case page. On a held row it shows a
  line saying why in place of Approve, Reject and "Open the held copy"; Retire stays on rows
  that are not held. While the switch reads off, the line says it is off until a business
  admin switches it on; while it could not be read, it says so in the unreadable banners'
  words and never that it is off: "Whether fetching documents from the internet is switched
  on could not be read, so this held report cannot be opened, approved or rejected now. It is
  kept in the library meanwhile." (S4, P9). "Reload the library to check again." is the
  banner's alone, said once rather than in every held row (C10). A `409
  internet_documents_off` from Approve, Reject, Retire or "Open the held copy" turns the tab
  to off, banner and held rows included, without a reload; a `503` does not change it (S3).
  The tab offers no "Check again". Its header says reports are filed from here into every
  case "only while fetching and storing documents from the internet is switched on".
- **The vocabulary** has words for the reason and the skip code, and for the `409` in the
  library's action and held-copy errors.

### Corrected after review

Two reviews read the build. The fail-open review found no HIGH and no MEDIUM fail-open, one
MEDIUM fail-closed (F1) and five LOW findings (F2 to F6). The end-to-end review, on a scratch
stack and in the browser, found one HIGH regression (F1), one MEDIUM (F2) and five LOW (F3
to F7). The integrator ruled on each (B1 to B6 for the services, S1 to S5 for the screens).
Each fix is described above and pinned by tests seen failing first on the build's tree, in
`tests/test_internet_documents_retrieval.py`, `tests/test_internet_documents_settings.py` or
`frontend/tests/internet.test.tsx`; a control and the two that pin B5's residual pass on both
trees. With the switch on, nothing moved: the entity probes of
rounds 3 to 6 and the industry probe sets kept every outcome and every message.

- **B1 (HIGH fail-closed, end-to-end F1): the revision a save returns is the next read's.**
  The PUT's `_rev` hashed a row the save had just updated as its own session held it, with
  `onupdate`'s timezone-aware stamp, where the next read hashed the stored, naive one; rows
  updated in one batch also held one row's stamp for all. The Settings tab's second save
  without a reload was refused as `stale_settings`. `_settings_rev` now takes each stamp as
  the UTC instant it is, and the PUT reads its rows back as stored before hashing (§1). Pinned
  by `test_a_save_that_updates_a_row_returns_the_revision_the_next_save_passes`,
  `test_a_save_returns_the_revision_the_next_read_gives`,
  `test_the_revision_is_one_instant_however_its_stamp_was_held` and
  `test_after_a_bundle_import_the_read_revision_saves_and_so_does_the_next`;
  `test_a_revision_another_admin_saved_past_is_still_refused` pins that the check still
  refuses what it is for. No other revision in the services hashes a timestamp this way: the
  audit chain hashes its stamp already in UTC, before the insert.
- **B2 (MEDIUM fail-closed, F1, and its industry half, F6, LOW; LOW fail-open, F2): every
  hop is asked, and the halt is never a refusal.** Asked once per request, up to five redirect
  hops went on the wire with nobody asking. And a halt raised inside a hop's screen came out
  as a refused URL: on an entity lookup a site's terms failed `terms_unclear` and a review
  item and `retrieval.site_flagged` were written for a lookup the switch had stopped; on an
  industry lookup the report's row said `fetch_failed`, naming `_Halt`. R2 now covers both.
  Pinned by
  `test_each_redirect_hop_is_a_request_the_switch_is_asked_about`,
  `test_the_switch_read_off_inside_a_redirects_screen_opens_no_review_item` and
  `test_an_industry_report_redirect_the_switch_stops_says_the_switch`;
  `test_while_on_a_hop_its_screen_refuses_is_refused_as_it_was` is the control.
- **B3 (LOW fail-open, F3): no entry is rescoped once the switch has read off.** In the
  `finally` filing steps `_rescope` opened a stored copy and rewrote an entry's scope after the
  halt, and `_scoped_as` wrote a scope the same way (R4). Pinned by
  `test_after_the_switch_read_off_an_entry_found_again_is_not_rescoped_from_its_copy` and
  `test_after_the_switch_read_off_the_same_bytes_found_again_leave_the_entrys_scope`.
- **B4 (LOW fail-open, F4): the lookup's own validity hook asks the switch.** A lookup the
  route admitted inside the cache window ran `mark_stale` and `revive_valid` with the switch
  already off; it now neither reads the validity master nor runs the hook (R4). Pinned by
  `test_a_lookup_that_reads_the_switch_off_runs_no_validity_hook`.
- **B5 (LOW fail-open, F5): not fixed, a residual.** A switch refusal from the document
  service at filing leaves the stored bytes with no entry. The ruling allowed deleting them only
  through a delete the library already uses for exactly this, and there is none (*What this
  does not do*). Pinned, as a residual, for the switch's refusal and for `filing_refused`
  alike, by `test_a_switch_refusal_at_filing_makes_no_entry_and_leaves_the_bytes_as_a_refusal_does`.
- **B6: `REASON_CODES` is unchanged.** It is the list of reasons a fallback can carry, and
  nothing validates an outcome against it; `internet_documents_off` is an outcome's reason only,
  never a fallback's, and a comment beside the list now says so. ADR-0039's 23 reason codes are
  still the fallback codes.
- **S1 (MEDIUM, end-to-end F2): the receipt names the switch.** It headlined "the document
  service refused it", with the chip "not filed — refused", and drew the switch's check as a
  bare "internet documents" row among the four checks or the report's own (§7).
- **S2 (LOW, F3): the lookup's label names the switch.** An industry lookup the switch stopped
  after a download read "blocked — nothing fetched" beside the receipt of that download; the
  entity card's labels had the same mismatch, and are fixed too (§7).
- **S3 (LOW, F4): the library tab turns itself off.** After a `409 internet_documents_off` it
  kept offering Approve, Reject and "Open the held copy" until a reload, each refused (§7).
- **S4 (LOW, F5): the unreadable held line.** The held row said "until a business admin switches
  it on" while the switch could not be read, sending an admin to a setting already on (§7).
- **S5 (LOW, F7): "Check again".** A case card read the status once, on load, so a card left
  open while an admin switched it on stayed disabled until a reload (§7).

The screens' twelve tests are in `frontend/tests/internet.test.tsx`; one existing test's
assertion that the held row says "switched off" while the switch is unreadable, which was F5
itself, now applies to off alone. Ruled out of scope and kept as residuals: the switch marking
every kind not retrieved as blocked (end-to-end F6), and review items and barrier records made
before the halt (*What this does not do*).

### Corrected after the second review

Two reviews read the fixes again. The fail-open re-check found no HIGH and no MEDIUM, and
three LOW findings: N1, new with B1, the audit trail wrong under a race; N2, from B2, an
industry lookup halted at a report's redirect with no row naming the switch; and N3, the lag
bound, which was there before. The end-to-end re-check found seven LOW findings (numbered 1 to
7 below). The integrator ruled C1 to C4 for the services and C5 to C10 for the screens, and
N3 for the docs alone. Each fix is described above and pinned by tests seen failing first on
the first fix round's tree. In the services that is 27 test cases, in
`tests/test_internet_documents_retrieval.py` and `tests/test_internet_documents_settings.py`:
25 failed there, and the other two are controls that pass on both trees. With the switch on,
nothing moved: the entity probes of rounds 3 to 6 and the industry probe sets kept every
outcome and every message.

- **C1 (LOW fail-open, N1): the settings save is one compare-and-set.** The revision check
  and the writes had nothing held between them, so two saves made from one screen revision
  both passed, and the second, its rows read before the first committed, was credited in the
  trail with the first admin's flip. The PUT also read its rows back after it committed, so a
  save made the moment after it was folded into the `_rev` it returned. The PUT now holds the
  settings table before it reads anything and reads back before it commits, and the bundle
  import holds it too when it restores settings (§1). Pinned by
  `test_two_saves_from_one_revision_at_once_the_second_is_refused_as_stale` (two real threads,
  the second started once the first has read the rows),
  `test_a_bundle_import_and_a_save_at_once_record_the_one_flip_once` and
  `test_the_revision_a_save_returns_is_of_what_it_saved_not_of_a_save_after_it`. The three
  failed first, and now pass, on PostgreSQL 16 as well, with every other settings and
  master-config test.
- **C2 (LOW fail-closed, N2): a report the switch stopped at its own request has its row.**
  With no row, only the notes named the switch, and the lookup read "blocked — nothing
  fetched" with the report's request on the wire (§6). Pinned by
  `test_an_industry_report_the_switch_stopped_at_its_request_has_a_row_naming_the_switch`, at
  the report's robots.txt, at its request and at a hop of its redirect;
  `test_while_on_a_report_whose_request_fails_has_its_row_as_before` is the control.
- **C3 (LOW, end-to-end 3): off is told apart from unreadable, in the data.** A stop by a read
  that failed was chipped and headlined "switched off", which sends an admin to a setting
  that may well be on. Rows carry `switch`, the receipt's check `state`, each lookup
  `stopped_by_switch`, and the document service's refusal `details.switch` (§5 R5, §6), all
  inside existing JSON or derived from the stored note, so no migration. Pinned by
  `test_an_entity_lookup_says_which_read_stopped_it`,
  `test_an_entity_lookup_stopped_before_it_sent_anything_says_which`,
  `test_a_filing_the_document_service_refused_says_which_read_refused_it` (a refusal saying
  off, saying unreadable, and saying neither),
  `test_an_industry_lookup_says_which_read_stopped_it_on_its_rows_and_receipt`,
  `test_an_industry_lookup_stopped_before_any_row_still_says_which`,
  `test_library_copies_the_switch_kept_out_say_which_read` and
  `test_the_document_service_says_which_read_refused_the_filing`;
  `test_while_on_no_entity_row_or_receipt_carries_a_switch_mark` and
  `test_while_on_no_industry_row_or_receipt_carries_a_switch_mark` pin that nothing is marked
  while it is on.
- **C4 (LOW, end-to-end 4): nothing held is said to be held.** A report the switch kept out of
  the library before it could be held had its free-release check read "Held for an analyst's
  review: …" on a receipt whose report was neither held nor filed (§6). Pinned by
  `test_a_report_the_switch_stopped_before_it_was_kept_is_not_said_to_be_held`;
  `test_while_on_a_report_held_for_its_landing_check_is_still_said_to_be_held` is the control.
- **C5 (LOW, end-to-end 1): "Check again" refreshes both cards.** Each card read the switch for
  itself, so a press on one enabled it and left the other switched off until a reload (§7).
- **C6 (LOW, end-to-end 2): a "Check again" that reads the same answer says so.** Pressed
  inside the ten-second cache after an admin's change, it read the old value with no word why
  (§7).
- **C7 (LOW, end-to-end 3, the screens' half): no screen calls an unreadable stop "switched
  off".** The lookup chip, the row chips and words, and the receipt's headline, note and chip
  key on the new fields; a record without them was read as off, in round 1's words (§7; P8
  keeps those words for such a record alone).
- **C8 (LOW, end-to-end 5): the receipt no longer overflows at desktop width.** The
  free-release label, kept on one line by `.detail-table th`, made an industry receipt's
  dialog body 1220 pixels wide where 858 showed; at 1440 wide it is 858 of 858 now, and at 800
  wide 758 of 758 (§7). At phone width it still overflowed, until P7.
- **C9 (LOW, end-to-end 6): an industry row the switch stopped is chipped by the switch,** as
  the entity row was, not plain "not filed" (§7).
- **C10 (LOW, end-to-end 7): "Reload the library to check again." is said once,** in the
  library's unreadable banner, not again in every held row (§7).

The screens' nine tests are in `frontend/tests/internet.test.tsx`. All nine failed with the
new names missing. With the names stubbed at the first fix round's behaviour, eight failed on
what they assert; the ninth, C5's, tests the shared reading, and the defect was in how the two
cards were wired to it, which a real browser showed: after one "Check again" on the Public
documents card, the Industry reports card kept its banner on the first fix round's build, and
neither card did on this one. C8 was measured in a real browser too.

### Corrected after the third review

Two reviews read the second fixes again. The fail-open re-check found no HIGH and no MEDIUM,
and three LOW findings in the settings save, L1 to L3. The end-to-end re-check found six LOW
findings (numbered 1 to 6 below): two of layout and four of wording. The integrator ruled each
in, P1 to P5 for the services and P6 to P9 for the screens. Each fix is described above and
pinned by tests seen failing first on the second fix round's tree. In the services that is 8
test cases, in `tests/test_internet_documents_settings.py` and
`tests/test_internet_documents_retrieval.py`: 7 failed there, and the eighth is a guard that
passes on both trees. Five assertions in four existing tests pinned the flip's detail exactly;
they now compare its `before`, `after` and `via` alone (`_flip`). On PostgreSQL 16 the tests
of P1, P2 and P5 failed first too, and the settings tests and master-config's all pass there
now, the two busy cases of P3, which are SQLite's, skipped. The reviewer's L1 probe, on
SQLite, and L2 and L3, on SQLite and on PostgreSQL 16, now fail, as a fixed defect's probe
does. With the switch on, nothing moved: the entity probes of rounds 3 to 6 kept every outcome
and every message.

- **P1 (LOW fail-closed, L2): an LLM-configuration save leaves the settings revision.**
  `_settings_rev` hashed every row of the settings table, the LLM egress keys included, so
  one admin's save of the LLM endpoint made another's open Settings screen stale, though none
  of its settings had changed. It now hashes the keys of `DEFAULT_SETTINGS` alone (§1).
  Pinned by `test_an_llm_config_save_in_between_does_not_make_a_settings_save_stale`, which
  also pins that a change to one of the settings still makes the screen stale.
- **P2 (LOW fail-open, audit only, L3): two flips can be put back in order.** The flip was
  emitted after `settings.updated`, whose call may wait out its 10-second timeout, and the
  audit service orders events as it receives them. An admin who switched it off and was slow
  to emit was listed after the admin who then switched it back on, so the trail's last flip
  said off while the switch was on. The flip now carries `rev_before` and `rev_after`, which
  chain, and is emitted first (§1). Pinned by
  `test_each_flip_carries_the_revisions_it_was_made_between_and_they_chain`: a save, an import
  and a save, each a flip, the first one's `rev_before` the revision the screen loaded, each
  `rev_after` the next one's `rev_before`, the last one's the next read's `_rev`, and each
  flip emitted before its `settings.updated`. The *Configuration changes* page shows the two
  revisions as rows of the flip's panel, with nothing else changed.
- **P3 (LOW fail-closed, SQLite only, L1): a save kept waiting is refused as busy.** On SQLite
  a save that waited longer than the five-second busy timeout for the hold answered `500`
  ("database is locked"), for what might be an admin switching it off. `_hold_settings` now
  answers `409 settings_busy` for the settings PUT and for the import's restore alike, with
  nothing written; any other database error is raised as before, and the timeout itself is
  unchanged (§1). Pinned by
  `test_a_save_kept_waiting_past_the_busy_timeout_is_refused_as_busy`, for a save and for an
  import, with a quarter-second timeout and a hold of one second; it is skipped on PostgreSQL,
  which waits on its lock.
- **P4 (LOW, wording, end-to-end 3): an unreadable stop is never called "read as off".**
  `SWITCH_UNREADABLE`, the detail under each row it stopped, the lookup's note and the
  receipt's check detail, said "…could not be read, so it was read as off: …". It now says
  "…so the lookup stopped as it does when the switch is off: …", and keeps its opening. The
  ruling's example, "as it does when switched off", was not used:
  `test_a_report_the_switch_stopped_before_it_was_kept_is_not_said_to_be_held` refuses
  "switched off" in an unreadable stop's words (C7). The earlier sentence stays in
  `SWITCH_STATES` (§6). Pinned by
  `test_an_entity_lookup_an_unreadable_read_stopped_never_says_read_as_off` and
  `test_an_industry_lookup_an_unreadable_read_stopped_never_says_read_as_off`;
  `test_a_lookup_stored_with_the_earlier_words_still_says_which_read_stopped_it` is the guard.
- **P5 (LOW, wording, end-to-end 6): the stale refusal is true either way.** It said "changed
  by somebody else" also when the save that won was the same admin's, on another screen; it
  now says "changed elsewhere (by another admin, or on another screen)" (§1). Pinned by
  `test_the_stale_refusal_is_true_of_the_same_admin_on_another_screen`.
- **P6 (LOW, layout, end-to-end 1): a receipt's check labels line up, and short ones keep to
  one line.** Since C8 each check table sized its own label column, from 146 to 410 pixels
  across the receipts measured at 1440 wide, and labels as short as "No login, human check or
  block" took two lines. The column is now 40% of its table, 304 pixels in every table at 1440
  (§7). The ruling's example of 34% left 240 pixels for the text, which wrapped three short
  labels; 40% leaves 286, which fits every label up to "Bots permitted by the publisher's
  terms of use".
- **P7 (LOW, layout, end-to-end 2): the receipt fits at phone width.** At 390 wide an entity
  receipt's body was 377 pixels where 348 showed, and an industry one's 425: a check's
  detail, the summary's timestamp and the chip "demo default — not a legal sign-off" did not
  fit. Every receipt measured is 348 of 348 at 390 now, and unchanged at 480, 800 and 1440
  (§7). With the chips allowed to wrap, the cell's inherited `overflow-wrap: anywhere` broke a
  check's "pass" one letter a line, so the receipt's chips keep `overflow-wrap: normal`.
- **P8 (LOW, wording, end-to-end 4): a record that says off is told as off.** Where the data
  said `off`, the receipt's note and the entity and industry off rows still allowed "or the
  setting could not be read". The hedge is now kept only where the record does not say, or its
  reason is `FILING_SWITCHED_OFF`, whose own words hedge (§7, `switchSaid`). Round 1's "the
  check below says which" is gone from the hedged note: such a receipt may have no switch
  check, or one whose words hedge as well.
- **P9 (LOW, wording, end-to-end 5): one state, one verb.** The banners, the library and the
  held row said the switch "could not be checked", the rows and receipts "could not be read",
  and the "Still" line both. Every screen now says "could not be read", as the service does;
  the chips keep "switch unreadable" (§7).

The screens' ten new tests are in `frontend/tests/internet.test.tsx`: one each for P6 and P7,
which read the receipt's rules in `src/styles.css` since the test runner has no layout engine,
five for P8, one for P9, and two guards, that the audit panel reads a flip carrying its
revisions and that `settings_busy` and `stale_settings` show the service's own words. Four
existing tests changed with P9's verb. Run against the second fix round's `frontend/src`, with
the two new names stubbed as missing, 12 of the file's 58 tests failed; stubbed at their
intended values, 11 failed on what they assert; the two guards pass there, as they should. P6
and P7 were measured in a real browser, before and after, on receipts serialised from the
reviewer's planted records, off and unreadable, entity and industry; no rule outside the
receipt changed.

## Consequences

- **An upgrade stops a live deployment fetching, at its first restart, until a business admin
  switches it on.** That is the user's decision. Every lookup is refused with a `409` and the
  cards say why. The library keeps everything and files nothing, the held queue can be neither
  approved nor rejected, and nothing is deleted. Switching it on is one save on the Settings
  tab, and the trail records who made it.
- **The local stack starts off too.** This is a stored setting, not `CAM_DEV_MODE`, and
  developer mode does not turn it on. The demo overlay still clears every country there, but
  nothing is fetched until `admin1` ticks the box. `make e2e` asserts the off state first (the
  status route says `off`, a lookup answers `409` and writes nothing), then switches it on as
  `admin1`, asserts the `settings.internet_documents_changed` event, and waits for the status
  route to say `on` before the rest of AC-6.
- **Switching it off takes about ten seconds to reach a lookup already running.** That lookup
  stops at its next request, or its next redirect hop, after its cached read expires. What it
  fetched before is neither filed nor stored, and its receipts are kept. The host's pacing
  wait, the host's name resolution, a read of master-config slower than the ten seconds and a
  validity hook already running each stretch that (the lag bound, *What this does not do*).
- **Switching it on re-runs nothing.** There is no queue: a lookup refused while it was off is
  not retried, and the analyst runs it again. The case page reads the status for both cards
  when it loads and again on either banner's "Check again", so a switch turned on is seen
  without a reload; the library tab reads it with its list.
- **The switch is read before every other rule.** Switched on, the country gate, the operator
  contact, the provider setting and every check of ADR-0039 and ADR-0040 apply as before.
- **The library's statuses can lag the validity rule while it is off,** because the list no
  longer applies the rule. Nothing is lost: every lookup applies it before it files.
- **A configuration bundle carries the switch.** `export-bundle` includes it, and importing a
  bundle exported with it on turns it on, audited with `via: "bundle"`. An import that
  restores settings holds the settings table while it runs, its masters included, so a save
  made meanwhile waits for it (under a second for the 187 shipped masters). On SQLite, a save
  kept waiting more than five seconds is refused `409 settings_busy`, with nothing written,
  and the admin reloads and saves again.
- **The first save of the Settings tab after the upgrade** shows the new key as "unset →
  false" in `settings.updated`, whose `before` lists stored rows only. Nothing changed, so no
  `settings.internet_documents_changed` is emitted.
- **Tests:** an autouse fixture in `tests/conftest.py` switches it on for every suite and
  empties both readers' caches; the switch's own tests set it off or unreadable.

## What this does not do

- **It deletes and hides nothing.** Stored reports, receipts and case copies are kept, and the
  library list, receipts, the register and the review queue stay readable.
- **It does not gate case copies already filed,** in the viewer, memo grounding, RAG or chat.
  Switching it off is not a way to withdraw a report from a case.
- **It does not gate the memo connectors,** nor any other egress.
- **It does not stop the startup sweep,** which reads stored bytes from disk and may still hold
  or withdraw an entry and write its paywall record. It only narrows what can be filed.
- **A filing the document service refuses for the switch leaves the report's bytes named by no
  entry** (LOW fail-open, within the lag of the two services' independent caches; B5,
  *Corrected after review*). `_into_library` keeps a new report's bytes before it files them,
  so a filing that succeeds always has them to be filed from again. When the document
  service's own read says off while the lookup's still said on, the filing is refused, no
  `LibraryEntry` is made, and the bytes stay in the library's file store, exactly as a
  `filing_refused` leaves them. Nothing serves or files them. They are not deleted: the
  library's one delete, `delete_held_report`, is for rejecting a held entry, and a lookup
  filing the same bytes beside this one may already rely on them, its own `store_report`
  having found the file there.
- **A lookup the switch stopped marks every kind it had not retrieved as blocked, with no
  fallback** (LOW fail-closed, by design). Once a lookup reads the switch off, each such kind
  takes `internet_documents_off`, a kind whose own reason the lookup had already met included,
  opens no fallback, and is counted as `blocked` with no fallback items. The analyst runs the
  lookup again once the switch is on.
- **Review items and barrier records made before the halt are kept** (by design). Those from
  real answers the lookup met before the switch stopped it stay, because dropping a real
  barrier would lose the memory that keeps the next lookup off that site; the halt itself
  makes none.
- **The lag is bounded per request, not outright** (LOW fail-open, bounded; N3, *Corrected
  after the second review*). Every request and every redirect hop asks the switch, and one
  read answers for 10 seconds. The switch is asked before the fetcher waits out the host's
  pacing interval (`retrieval_min_host_interval_seconds`, 1 second by default) and resolves
  the host's name, so a request can follow a switch-off by the 10 seconds, plus that wait,
  plus that resolution. The cache is stamped when a read begins, and the 3-second timeout
  bounds each wait of the read, not the read as a whole, so a master-config read slower than
  the 10 seconds is still used once, for the request that waited on it, before the next
  request reads again. And a lookup's own validity hook, asked about the switch once when the
  lookup starts (R4), runs to its end if the switch goes off while it runs, reading stored
  copies as it goes. The fetcher was not changed to ask again after its wait.
- **The revisions put two flips back in order only where they chain** (LOW, audit only; from
  P2). The flip is emitted first now, but its own call can still be slow, so two flips can
  still reach the trail in the other order. One flip's `rev_after` is the next one's
  `rev_before` only when no other settings save came between them: `settings.updated`
  carries no revisions, so a save between them that flipped nothing leaves a gap in the
  chain, and the two flips either side of it cannot be ordered by their revisions alone. Each
  flip is still recorded once, and credited to the admin who made it.
- **A filing the document service refused saying off is still told in words that hedge** (LOW,
  wording; from P8). Retrieval gives one sentence, `FILING_SWITCHED_OFF` ("…switched off
  there, or could not be read: …"), to a refusal whose `details.switch` is `"off"` and to one
  that does not say, so the rows and receipt of either are marked `off` and told with "or the
  setting could not be read". The screens tell such a record apart by its reason's words
  (`FILING_UNSAID` in `vocabulary.ts`), so a rewording of `FILING_SWITCHED_OFF` must move that
  pattern with it; a sentence of its own for a refusal that says off would let the screens
  drop the hedge there too.
- **An LLM-config save kept waiting on SQLite still answers `500`** (LOW fail-closed, SQLite
  only, which is dev and test). `PUT /api/masters/llm-config` takes no hold and maps no lock
  error, so one that waits past the driver's five-second busy timeout behind a settings save
  or an import fails "database is locked". It writes no switch and no flip; the admin saves
  it again.
- **Lookups stored before the third review keep the earlier unreadable words** in their
  detail line ("…so it was read as off…"). Their chips and row texts say unreadable, since
  `SWITCH_STATES` maps the earlier sentence too; only records made on this branch before the
  rewording carry it.
- **The case page does not poll the status.** It reads it for both cards on load and on either
  card's "Check again", and both turn to off on a `409` from a run on either; the library tab
  takes it from its list, and turns to off on a `409` from an action.
- **business_admin still cannot see the library.** The admin owns the switch and reads its
  state on the Settings tab; what the switch holds back is on the reviewers' screens.

## Alternatives rejected

- **`CAM_RETRIEVAL_CONTACT` as the switch.** An environment variable for the operator's
  identity, set at deployment, not a bank admin's audited choice; and it never stopped filing
  from the library.
- **One switch for the connectors too.** The user asked for document fetching and the search
  connectors to be two different items, and the connectors fetch no document.
- **Separate switches for fetching and for storing.** The user asked for one.
- **Deleting, or hiding, the library's reports while off.** The user asked for them to be kept.
- **Maker-checker on the flip.** The user asked for one business admin, audited.
- **Reading `GET /api/masters/settings`.** Its nested genai call would make a three-second
  reader read a slow gateway as off; a longer timeout would hold every request of a lookup.
- **Failing open, or reading the switch once at startup.** Open, an outage of master-config
  would fetch what the admin had switched off; at startup, switching it off would wait for a
  restart, and startup must not depend on master-config.
- **No cache.** One round trip through the gateway per request sent; up to 400 for one EDINET lookup.
- **A `blocked` lookup row instead of refusing at the route.** An entity lookup would need its
  fallbacks, inflating the per-country pile, and the industry route would still file from the
  library.
- **The check inside the fetcher's screen, or as a `FetchError` or a `Barrier`.** Each turns
  the switch into something else: a refused URL, an unreadable robots.txt and a review item, or
  a barrier record and a cool-down nobody met.
- **The check only in `default_fetcher_factory` or the `file_document` collaborator.** The
  fetcher is built once per lookup, so a lookup already running would never see the switch,
  and test fakes replace both.
- **Following developer mode, as ADR-0014's switch does.** The user said off until enabled. A
  stored setting cannot follow `CAM_DEV_MODE` without a second reader overlaying it, and the
  walkthrough now shows the switch being turned on instead.
