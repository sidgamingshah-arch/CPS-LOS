# ADR-0041 — A document goes stale by a rule on its type, and is flagged, not refused

**Status:** accepted · **Date:** 2026-10-30
**Amends:** ADR-0040 (the industry library's staleness and the lookup's year floor are
read from the document validity master; `retrieval_industry_max_age_years` stays only
as the fallback when no rule is published; a stale entry a longer rule makes valid is
active again on the evidence the startup sweep asks of an active entry, and held
otherwise; a wall or a doubt a lookup meets reaches a stale entry as it does an active
one, a download refused once its bytes were read included; an approval of a report the
rule, or with none published the setting, has expired leaves it stale; bytes any wall
recorded are refused for good, by the lookup, by what it files from the library and by
approve, as revival reads them; an active entry the library will not file, of such bytes,
of bytes withdrawn under another entry or of bytes rejected for another industry with no
approval of its own, is counted among none of the library's reports and is the later
edition of no find, approval or revival; and a published read that is not a list of rows,
or a list holding a row that is no rule, is the master's outage in the retrieval service
too)
**Builds on:** ADR-0003 (one more master type on the generic engine), ADR-0015 and
ADR-0023 (the defaults ship as data and install once)

**Amended by ADR-0042:** the library list applies the `industry_report` rule only while
the master switch for documents from the internet is on. While it is off, or cannot be
read, the list is served as it stands, with no read of the validity master: it stales,
revives, holds and withdraws nothing and emits no
`settings.retrieval_library_validity_applied`, and an approval is refused before the
master is read. A lookup applies the rule, as before, once the switch is on.

## Context

The user asked for "a simple master with period validity of the stored reports. For
example, industry reports can expire after 1 year and so on."

Until now nothing on a credit file aged. A 2019 valuation and a bureau report pulled
three years ago looked as current as last week's, on the case page and in the
readiness check alike. The only clock anywhere was the industry library's two-year
setting, `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS`, and it applied to nothing else.

The user's standing rule for this platform is "record, don't block". An old document
is often still the newest one there is, and the analyst, not the platform, decides
whether the credit policy needs a fresh one.

## Decision

### 1. A `validities` master, keyed by document type

One more type on the generic master engine (ADR-0003), shown as **Document validity**.
Each item is keyed by a doctype code, and its payload stays simple:

```
{doctype_code, valid_for: int, unit: "months"|"years",
 measured_from: "period_end"|"received", note: str ≤500}
```

- `valid_for` is a strict integer, from 1 month to 10 years. Shorter is not a document
  lifetime; longer is "never" written as a number. `true`, `1.0`, `1.5` and `"3"` are
  all refused. Pydantic's lax integer would have stored `true` and `1.0` as 1 and `"3"`
  as 3, so a value the maker never typed as a number would have published as one.
- `period_end` measures from the end of the period the document covers, read from its
  tag's period label. `received` measures from when the platform received it, meaning
  uploaded or filed by the retrieval service.
- The validator refuses a code that is not a doctype item. A retired doctype still
  counts, as it does for every other reference.
- **A type with no published rule never expires.** That is what every type did before
  this change, except the industry library's reports.

The master gets everything a master gets: draft, review, maker-checker approval,
history, diff, rollback, effective-dating, retirement, the Excel sheet, the bundle
import order (after doctypes), and the `master.*` audit trail under
`entity_type="master:validity"`. The master adds no audit action of its own; the
retrieval hook's one, `settings.retrieval_library_validity_applied`, for what the rule
changes in the industry library, is in section 5.

### 2. Computed on read, never stored

A tag's validity is computed when the case's documents are read, from the published
rule and today's UTC calendar day. It is never written onto the document. A stored
expiry date would go stale the moment the bank changed its rule. Computing it on read
is what makes "publish a new rule" re-date every document at once.

- The document service reads the master once per documents read, with a 3-second
  timeout and no cache.
- It reads the master after its database session has closed, so a hung master cannot
  hold a pooled connection.
- If the master cannot be read, every tag is `unassessed` and completeness says
  `validity_assessed: false`. An outage is never reported as "valid", and never as
  "nothing expires".
- **A published read the service cannot parse is the same outage, never "no rule".** A
  body that is not a list, `null` included, or a list holding any row `Rule.from_payload`
  cannot parse (an unknown unit or basis, a length out of range, a field of the wrong type,
  no doctype), makes every tag `unassessed` and `validity_assessed` false, with readiness's
  `validity_unassessed` warning. The read is taken whole, so a well-formed rule beside such
  a row is unassessed too: what the master publishes cannot be known in part. The first
  such row's code and version are logged once per read ("the published document validity
  rule industry_report v3 cannot be parsed, so the document validity master is read as one
  that could not be read"), as the retrieval service logs its own rule row (section 5).
  `rules_by_doctype` in the pure module stays tolerant; the document service checks the
  rows before it calls it.

### 3. Period-end arithmetic, with every assumption stated

The label is read from its start, after qualifiers that contain no digits (`Audited`,
`Annual Report`, `For the year ended`, `as at`). Because no qualifier contains a digit,
no label can be read two ways. The first pattern that matches the label decides; if
that match is not a real date, the label is unreadable, and no later pattern gets a
second try.

- **Dates.** A date names itself. Numeric dates are read day first.
- **Calendar periods.** A month, quarter, half, `9M 2025` or bare year is taken at its
  calendar end.
- **Fiscal periods with no date.** `FY2024`, `FY-2024`, `FY2024-25` and `Q3 FY25` are
  also taken at their calendar end, which is 31 December for a fiscal year (the first
  year's, for a split fiscal year). A sub-period of a split year is the calendar
  sub-period of its first year, whichever way round it is written: `Q3 FY2024-25` and
  `FY2024-25 Q3` are both 30 September 2024, which in any fiscal convention is no later
  than the true end. They are marked assumed.
- **Separators.** A quarter, half or `9M` takes its year after nothing, a space, a
  hyphen or a spaced dash (`Q1 2025`, `Q1-2025`, `Q1 - 2025`), as a month does
  (`Jan - 2026`).
- **Ranges.** A range is read by its end. Two consecutive bare years (`2023-2024`) are
  read as one split year.
- **Two-digit years.** These pivot at 49/50 on a fixed rule, so a label's reading does
  not depend on the day it is read.
- **Fallback.** A label that cannot be read falls back to the received date. So does a
  label that names a period ending more than 366 days after today, because `FY2042`
  typed for `FY2024` would otherwise keep a document current for sixteen years.
- **Month arithmetic.** A PERIOD end that is a month end stays a month end (30 June +
  6 months = 31 December). A receipt keeps its day, clamped to a shorter month (28
  February + 3 months = 28 May; 31 August + 3 months = 30 November), because the last
  day of a month is not a period when it is only the day a file arrived. `valid_until`
  is inclusive: the document is valid through that day and expired from the next.

The tag's `basis` sentence states which of these applied, and the SPA prints it
verbatim. For a fiscal label with no date it says "taken as 31 December 2024: the label
names a fiscal period but not the date it ends, so the calendar period end is
assumed". The integrator kept the brief's 31 December rule for these labels, on the
condition that the assumption is stated where the date is shown.

### 4. It flags and never blocks

- Each tag on the two document reads carries a validity: `valid`, `expiring_soon`
  (within `CAM_DOCUMENT_VALIDITY_WARNING_DAYS`, 30), `expired` or `unassessed`. The SPA
  shows it as a chip wherever case documents are listed.
- Completeness gains `warnings`, whose `severity` is the constant `"warning"`. An
  expired required document still counts as present. Nothing feeds `missing` or
  `can_proceed`, and run creation is untouched, so the memo can still be drafted.
- A credit file holds several years of accounts by design. Warnings are therefore
  grouped by party and document type, and an expired document with a newer readable
  one of its type on file is marked `superseded`, for the SPA to collapse. Every expired
  document is still raised. An expiring-soon document with a newer one is not raised,
  because it is not the document the memo relies on.
  - "Newer" means dated later by its PERIOD, or under a received rule. A document dated
    from its receipt because its label is missing or could not be read says when it
    arrived, not what period it covers, so it supersedes nothing (it can itself be
    superseded).
  - An industry report has no party, and one case can hold reports on several
    industries. So only a later edition of the same report supersedes one: the same
    label once its period and the library's trailing hash are removed (publisher host
    and title stem). A report whose label names nothing but a period is in a group of
    its own.
  - The same bytes filed twice for one party under one period are one document. Filed
    for two parties (group accounts for the borrower and a guarantor) they are two,
    one per party.

### 5. The industry library follows the `industry_report` rule

- The library's staleness (`mark_stale`) and the lookup's `too_old` floor read the
  published `industry_report` rule. `retrieval_industry_max_age_years` stays as the
  fallback when no rule is published.
- For a rule of N whole years from period end, staleness is exactly
  `period_year < today.year - N`, the arithmetic the setting applied. A test pins this.
- A rule measured from receipt sets no period floor, because a report fetched today is
  always received today. The setting decides the floor in that case.
- Because staleness is stored on the entry, four more rules apply:
  - **Revival, on evidence.** A stale entry the rule finds valid again is read as the
    retrieval service's startup sweep reads an entry, so that revival leaves nothing the
    sweep would change. This amends ADR-0040's "it does not revive a stale entry":
    without it, the shipped 1-year default would stale the 2024 cohort for good, and a
    bank that set 2 years could not get it back. In this order:
    1. bytes that read today as a licensed copy are withdrawn and walled, as the sweep
       withdraws a stale one;
    2. bytes a wall records, bytes withdrawn for any industry, or a stored paywall that
       covers the entry leave it stale, as approval is refused for it;
    3. bytes a reviewer rejected for any industry, its own included, leave it stale,
       whatever approval the entry itself has, because no lookup files them either;
    4. bytes another industry holds on a doubt, or the entry's own licence conflict,
       hold it for the strongest of those reasons; an entry a reviewer approved stays
       stale instead, because a doubt never moves an approved entry to held;
    5. otherwise it is active again only on evidence of a free release: a reviewer's
       approval, or a receipt whose `free_release` check passed (on E2 alone, only while
       its bytes still state a named open licence). With none it is held
       `no_free_release` for a reviewer, its detail exactly "Held when a longer document
       validity rule made it valid again: it has no approval and no evidence of a free
       release." and the reason it has none in its note.

    Revived active, the lookup's supersession then decides between it and any other
    edition, so one with a newer active edition ends `superseded`, unless the library
    will not file that newer edition (below), which then supersedes nothing. Only a `stale` entry
    is read; a withdrawal, a retirement, a hold and a newer edition are not about age.
    The revived note is appended to the note that says why it went stale. One pass sees
    its own changes: each is flushed as it is made, the entries no reviewer approved are
    read before the approved ones, and one copy wall is written per licensed copy's
    bytes.
  - **What a lookup meets reaches a stale entry.** Because revival reads only what is
    stored, a doubt or a wall that a lookup meets for a report applies to a stale entry
    exactly as to an active one. A wall withdraws a stale or superseded entry, and
    records its bytes on the wall as refused, so the record's own window never frees
    them. A doubt holds a stale entry, with the doubt's reason: rule (c)'s selling page,
    a doubt met at its address, and a doubt met for its bytes, in every industry. **What
    a lookup meets for bytes it then refuses reaches their entries too.** A download
    refused once its bytes were read (too old by the rule's floor, off its topic, out of
    its scope, with no period, or no full report) keeps what the lookup met for those
    bytes: the page's doubt, the file's own licence conflict or sample wording, a selling
    page linking or printing them, and a wall covering an address, a stem, a year or the
    bytes. Once the lookup has decided every candidate, the wall withdraws every active,
    held, stale or superseded entry of the bytes and records them as refused, and the
    strongest doubt holds every active or stale entry of them, in every industry. And
    when the library's own answer ends a row (a later edition, withdrawn or rejected
    bytes), a doubt the lookup met still holds every entry of the bytes first. Nothing
    is fetched for it that the lookup would not have fetched. **Bytes a lookup downloads
    and refuses under ANY wall withdraw every entry of them**, whichever lookup met that
    wall: an active, held, stale or superseded entry of the bytes, in every industry, is
    withdrawn by its bytes alone, never by the earlier wall's addresses, and is listed in
    the lookup's event. **And bytes refused as sold are refused for good**: bytes a stored
    wall records (a copy wall's own, or bytes any wall refused) are refused whatever the
    record's time, as revival already reads them, so a lookup refuses a download of them,
    files no library entry of them, and approve refuses them (`409`). A lapsed record's
    addresses, titles and years still cover nothing. **One predicate says which active
    entries the library will not file** (`industry.will_not_file`): bytes a stored wall
    records, whatever the record's time; bytes withdrawn under another entry; and bytes a
    reviewer rejected for another industry while nobody approved this entry. It only
    reads, and changes no status. The file plan refuses by it, reading the entry as it
    stands then; the lookup's plan counts **no such entry among the reports the library
    holds for the industry**, so the lookup still searches when it is all the library
    holds, and its note names the entry once; and **no such entry is the later edition**
    a lookup's find, an approval or a revival gives way to: a free older edition found
    on a refresh is filed rather than skipped as `superseded`, and an approved or
    revived edition beside it stays `active`, while such an edition is left as it is,
    superseding nothing. Every library entry says whether a stored wall records its bytes
    (`bytes_refused`); approve's `409` for bytes that only a record past its window holds
    names that wall and the day it was met; the file route's `410` for an entry of them
    of any status but `withdrawn` says "Refused as a paid report; the library does not
    serve it."; and the library tab says beside every such row but a withdrawn one why
    the library will not file it (ADR-0040, Decision 10).
  - **Approval under the rule.** Approving a held entry reads the rule once, before the
    session opens. An entry the rule says has expired is left `stale`, its approval
    kept, so a later, longer rule revives it on that approval. With no rule published,
    the age setting decides the same way, by `mark_stale`'s own arithmetic: an entry
    whose period is older than `retrieval_industry_max_age_years` is left `stale`, its
    approval kept and the setting's stale note appended, and there is no `503` on that
    path. While the master cannot be read, or answers with a rule row that cannot be
    parsed, a body that is not a list of rows, or a list holding a row that is no rule,
    nothing is approved (`503`).
  - **Outage.** On a read where the master could not be read, nothing is marked stale
    and nothing is revived. A stale mark is stored, and one made on a guess would outlive
    the outage. **A published `industry_report` row that `Rule.from_payload` cannot
    parse** (an unknown unit or basis, a length out of range, a value that is no
    integer) **is the same outage, never "no rule"**: read as no rule, the setting
    staled, filed and approved by its own arithmetic over what the bank published. Each
    read that meets one logs the row's doctype code and version once ("the published
    document validity rule industry_report v3 cannot be parsed, so it is read as a
    master that could not be read"), and the lookup's and the list's own outage warnings
    follow it. **A `200` whose body is not a list of rows** (`null`, a string, an object
    wrapping the rows) **is that outage too**, as the document service reads it: the
    resolver logs "the published document validity rules are not a list of rows, so the
    document validity master is read as one that could not be read" and raises, so the
    list marks nothing, approve answers `503`, and the lookup takes the outage path. Read
    as "no rule", such a body let the setting stale the list, approve straight to active
    and file what the bank's rule had expired, while the same case's documents said their
    validity could not be checked. **So is a list holding a row that is no rule**: a row
    that is not an object, or one with no string `doctype_code`, a blank one included, as
    the document service reads it. The resolver logs "the published document validity
    rule (no doctype) v<version, or ?> cannot be parsed, so the document validity master
    is read as one that could not be read", in the document service's words for the same
    row, and raises. Skipped, such a row left no `industry_report` row to find, and the
    same "no rule" followed. An empty list, or one of rows for other types only, is still
    "no rule" in both services. The lookup's year floor falls back to the setting, and so does what it
    files from the library: an entry the setting's age limit would stale is not filed,
    in memory, with nothing marked, and the note says the reports filed from the library
    were not checked against the published rule.
- The rule-reading and date arithmetic live in the pure module `cam.common.validity`,
  which has no network, no database and no clock. The retrieval service can therefore
  import it without breaching its single-caller boundary, and fetches the rule only
  from its resolver.

**The retrieval hook.** The master, the shared module, the document service and the
SPA landed first, and the retrieval hook after the retrieval team's concurrent changes,
as planned. It is now applied:
- `resolver.fetch_validity_rule(doctype_code)` reads `GET
  /api/masters/published/validities` with a 3-second timeout and returns the matching
  row or `None`, as published. It raises when the master cannot be read, when the
  `200` body is not a list of rows, and when the list holds a row that is not an object
  or has no string doctype, so an outage is never read as "no rule". The library
  reads the row through
  `industry.read_validity_rule`, which raises `UnreadableRule` for a row it cannot
  parse, so that row is the same outage.
- `Collaborators.validity_rule` is the last field, defaulting to `None`, so a test's
  fake asks no master; `default_collaborators` passes the resolver's fetch.
- An industry lookup reads the rule once, after the country gate and before the
  library, with no database session open; then `mark_stale(rule=…)`, and
  `revive_valid` when a rule is published. Its notes say what was marked stale, what
  was revived or superseded, what revival held or withdrew, and, when the master could
  not be read, "the document validity master could not be read, so no library report
  was marked stale or valid again on this lookup, and the reports filed from the library
  were not checked against the published document validity rule: the age limit in
  retrieval_industry_max_age_years (N year[s]) applied instead". The lookup's `too_old`
  floor is `min_period_year` on the same rule.
- `GET /api/retrieval/library` reads the rule once before its session opens, and does
  the same. A list whose master cannot be read, whose rule row cannot be parsed, or
  whose published read is no list of rows or holds a row that is no rule, answers `200`
  and marks nothing.
- `POST /api/retrieval/library/{id}/approve` reads the rule once before its session
  opens: an entry the rule has expired, or with no rule published the setting, is
  approved `stale`, and an unreadable master, an unparseable rule row, a body that is
  not a list or a list holding a row that is no rule answers `503`.
- A lookup or a list that changes anything under the rule logs one line ("<where>: the
  industry library under the document validity master (vN): a marked stale, b valid
  again, c held, d withdrawn, e superseded") and writes one audit event,
  `settings.retrieval_library_validity_applied` (`entity_type` `retrieval_library`,
  `entity_id` `industry_report`, no `case_id`), its detail the rule and the counts and
  entry ids of the five changes: `stale`, `revived`, `held`, `withdrawn` and
  `superseded`, the last the active editions a revived entry superseded. It carries no
  case, so it is a configuration action, beside the library's approve and retire
  events, and the business admin's Configuration changes page lists it; the SPA's audit
  page renders its counts, the rule's version and span, and each change's entry ids.
  With no rule published, or nothing changed, it writes neither.
- A lookup's own `retrieval.industry_lookup` completion event names every library entry
  the lookup moved that no other event names: `library_held` (`[{id, reason}]`, each entry
  moved to held by a doubt, from any path), `library_superseded` (each edition a report it
  filed superseded) and `library_stale` (each entry the age setting staled where no rule is
  published; under a rule the stale marks are in the validity event above). `withdrawn`
  lists every entry a wall withdrew, bytes refused under an earlier lookup's wall included.

With no rule published, every code path is the one that ran before, except two: a
wall or a doubt a lookup meets reaches a stale entry whatever made it stale (H1 and U1,
below), because an entry the setting staled is stored just as one the rule staled; and
approval leaves `stale` an entry the setting has expired (U3, below), as the next list
would mark it. A lookup's own event also names what the setting staled on it
(`library_stale`, X2, below), which changes what is recorded and not what is filed. Two readings
of the hook fail closed, and the integrator accepted both. A stale licensed copy the rule
finds valid is withdrawn and its bytes walled, rather than left stale for the next
startup sweep to withdraw, so a library list can now write a paywall record (D1); the
audit event above makes that visible. And an approved entry whose bytes another industry
holds on a doubt stays stale rather than being held, because a doubt never moves an
approved entry; it is filed into no case either way (D2). Pinned by
`tests/test_retrieval_industry_validity.py`, among them
`test_a_one_year_rule_stales_a_2024_report_with_the_rules_note_and_keeps_2025`,
`test_a_two_year_rule_stales_exactly_the_entries_the_two_year_setting_did`,
`test_a_longer_rule_makes_a_report_a_shorter_one_staled_active_again`,
`test_a_revived_report_is_active_only_on_evidence_of_a_free_release`,
`test_revival_never_revives_bytes_a_wall_refused`,
`test_revival_withdraws_and_walls_a_stale_report_whose_bytes_read_as_a_licensed_copy`,
`test_revival_holds_bytes_another_industry_holds_on_a_doubt`,
`test_the_startup_sweep_changes_nothing_after_a_revival`,
`test_an_unreadable_master_marks_nothing_and_the_floor_falls_back_to_the_setting`,
`test_a_lookup_under_a_one_year_rule_refuses_a_2024_report_as_too_old`,
`test_a_lookup_reads_the_master_once_and_never_inside_a_database_session` and
`test_the_library_list_applies_the_published_rule_and_revives_by_it`. The existing
industry tests pass unchanged, on the no-rule path.

### 6. Retiring a doctype does not retire its rule, and is not blocked by it

A retire blocker exists to stop a withdrawal that would make generation fail later
with `not_published`. A validity rule cannot cause that failure, because the document
service only looks the code up. Retiring a doctype means it is no longer accepted for
new documents. The documents already filed under it keep their rule and keep being
dated. Retiring the rule means the type no longer expires.

### Corrected after review

An adversarial review of the built backend found seven defects in the shared module,
and the SPA review found the third again from the readiness banner. Each is fixed
above, with a regression test in `tests/test_document_validity.py` (and, for F3, on the
wire in `tests/test_document_validity_service.py`) seen failing first:

- **F1.** The FY separator was written `[ -']`, the character range space to
  apostrophe. `FY-2024` could not be read and fell back to receipt, so an expired
  annual report read valid for two more years, while `FY!2024` was read.
- **F2.** `Q1 - 2025` was read as the range "Q1 .. 2025" and dated 31 December, nine
  months late, with a basis saying the label named only a year.
- **F3.** A document with no label, or an unreadable one, was dated from receipt and
  counted as newer. It folded the current accounts' "Obtain a current one" away, and
  silenced an expiring-soon warning outright.
- **F4.** Duplicates were found without the party, so one party's copy of shared group
  accounts was dropped with its warning.
- **F5.** A receipt on a month end was moved to the target month's end (28 February +
  3 months was 31 May), keeping every three-month received rule up to three days late.
- **F6.** Every industry report on a case was one group, so a cement outlook
  superseded an expired steel outlook.
- **F7.** `Q3 FY2024-25`, `H1 FY2024-25` and `9M FY2024-25` could not be read, and
  `Q3 FY2024-2025` was read as a range ending 31 December 2025.
- **V1** (found when the fixes were verified). The F2 fix let a two-digit year follow a
  quarter, half or nM after a spaced dash, so the day of `Q1 - 31 Mar 2025` was read
  as the year and the label dated 31 March 2031; an interim report labelled
  `Q4 - 31 Dec 2024` read valid two years after it expired. A two-digit year there may
  no longer be followed by a month name.

### Corrected after review: the retrieval hook

An adversarial review of the retrieval hook as built found two MEDIUM fail-open defects
(V-1 and V-2) and six LOW ones (V-3 to V-8), and the eighth review of the industry library
(ADR-0040) one more LOW, about rejected bytes. The integrator ruled on each (H1 to H7),
and accepted the hook's two declared readings, D1 and D2 (section 5). Each fix is
described above and pinned by a test seen failing first, in
`tests/test_retrieval_industry_validity.py` unless an SPA test is named. Everything was
checked on the fake web and the test harnesses only. Every other review probe, the
industry library's and the entity path's, kept its outcome.

- **H1 (MEDIUM fail-open, V-1 and V-2): what a lookup meets reaches a stale entry.** A
  lookup applied a doubt and a wall only to active and held entries. Doubts are stored
  nowhere, so a doubt met while an entry was stale ("Request a sample" on its landing
  page) was applied to nothing, and when a longer rule was published revival read only
  the old E1 receipt and filed the report into every new case. A wall met while it was
  stale withdrew nothing and recorded neither its bytes nor any refused bytes; the wall's
  record ran out after one terms re-read window, and revival then filed the paid report.
  A wall now withdraws a stale or superseded entry and records its bytes on the wall as
  refused, and a doubt holds a stale entry by rule (c), at its address and by its bytes,
  in every industry. Approve did not check the rule at all: approving a held entry the
  published rule had expired made it active, so any lookup whose master read then failed
  filed it. It now leaves such an entry `stale`, its approval kept (section 5). The
  build reads the ruling in four places, each holding, staling or refusing more. Doubts
  reach active and stale entries, not superseded ones; walls reach superseded ones too,
  as ruled. Refused bytes are recorded only for the stale and superseded entries a wall
  withdraws, because an active or held entry's own withdrawn status already walls its
  bytes everywhere. A doubt met on a download of bytes this industry holds stale holds
  that entry before the library is asked about them; asked first, the library answered
  "stale" and the doubt reached nothing (under a rule measured from receipt, where the
  floor admits the download). Under a period-end rule the floor refuses those bytes as
  too old before they reach the hold, so what the lookup met for them (the page's doubt,
  the file's own licence conflict or sample wording, a selling page linking or printing
  them, a wall covering an address they were read at) is kept for the bytes and reaches
  every active or stale entry of them in every industry once the lookup is decided
  (V2-1, U1 below), as it is for every other refusal after the bytes are read (off
  topic, out of scope, no period, not a full report). When the library's own answer
  refuses the row (a later edition, withdrawn or rejected bytes), the doubt still
  reaches every entry of the bytes first. And approval answers `503` while the master
  cannot be read, after the `404` and the not-held `409`. *With no rule published,
  approve was unchanged in this round; the second review found that it then made a
  report the setting had expired active, and U3 below has it apply the setting.* One review
  control moved, as H1 requires: its "within the wall's window" case now ends withdrawn
  rather than stale, and nothing is filed either way. Pinned by
  `test_a_doubt_met_for_a_stale_reports_address_holds_it_and_a_longer_rule_files_nothing`,
  `test_a_selling_page_linking_a_stale_report_among_other_files_holds_it`,
  `test_a_doubt_met_for_a_reports_bytes_holds_their_stale_entry_in_another_industry`,
  `test_a_doubt_met_on_a_download_of_a_stale_reports_bytes_holds_it`,
  `test_a_wall_met_for_a_stale_report_withdraws_it_and_records_its_bytes_for_good` (400
  days later, under a 3-year rule, still withdrawn, its bytes in `walled_bytes`),
  `test_a_wall_met_for_a_superseded_report_withdraws_it`,
  `test_approving_a_held_report_the_published_rule_has_expired_leaves_it_stale` (a later
  3-year rule then revives it on the approval) and
  `test_approval_is_refused_while_the_validity_master_cannot_be_read`;
  `test_approving_a_held_report_the_published_rule_finds_valid_files_it_as_before` is
  the control.
- **H2 (LOW): bytes a reviewer rejected are never revived.** Bytes a reviewer rejected
  for another industry were revived to active. No lookup filed them, but the library
  listed them active beside the rejection. Revival now leaves stale every entry whose
  bytes a reviewer rejected for any industry, its own included. The build reads the
  ruling in one place, which is stricter than a lookup's own reading: a rejection leaves
  even an approved entry stale, where a lookup lets an entry's own approval stand over
  another industry's rejection. It is read by bytes, not by address. Pinned by
  `test_revival_leaves_stale_bytes_a_reviewer_rejected_in_any_industry` (rejected in
  another industry, in its own, and beside an approval);
  `test_a_rejection_of_other_bytes_does_not_stop_revival` is the control.
- **H3 (LOW, V-3): the outage note says what it could not check.** On an outage the note
  said only that nothing was marked stale or valid again, and not that what the lookup
  filed from the library went unchecked against the published rule. It now says both
  (section 5). The build reads the ruling in one place beyond the note, so that "applied
  instead" is true of the library too: the setting's age limit is applied in memory to
  what is filed from the library, by `mark_stale`'s no-rule arithmetic, with nothing
  marked; an entry it leaves out is not counted as active, and the lookup notes "N
  library report(s) are older than the age limit in retrieval_industry_max_age_years and
  were not filed; none was marked stale". One existing test moved from filed to not
  filed: in `test_an_unreadable_master_marks_nothing_and_the_floor_falls_back_to_the_setting`,
  the 2024 entry under a setting of 1 stays active and is no longer filed, and the test
  expects the new note. Pinned by
  `test_an_unreadable_master_says_the_librarys_reports_went_unchecked_and_holds_them_to_the_setting`.
  What is left is accepted (*What this does not do*).
- **H4 (LOW, V-4): the library's own writes are logged and audited.** A library GET that
  withdrew a report and wrote a copy wall (D1) left no audit event and no log line,
  where every other withdrawal path reports itself. A lookup or a library list that
  stales, revives, holds or withdraws anything under the rule now logs one line and
  writes one event (section 5), its detail `{via, rule, counts, entry_ids, lookup_id}`
  (`lookup_id` on a lookup's alone). The action is
  declared in the SPA's audit vocabulary and in contracts §8's canonical list. The build
  reads the ruling in four places. It is written on the rule path only, and only when
  something changed; the no-rule path stays unaudited, as before. "Revived" counts an
  entry that ends active or superseded. The action's `retrieval.` prefix filed it in the
  case family, though it carries no case: the actor is whoever made the request. And it
  is written after the session closes. *The second review found it on no screen but an
  auditor's "Everything", and U4 below renamed it to
  `settings.retrieval_library_validity_applied`; U2 adds a fifth list, `superseded`.*
  Pinned by
  `test_a_library_list_that_applies_the_rule_logs_one_line_and_writes_one_audit_event`
  (one entry of each change, counted with its id, and a second list writing nothing),
  `test_a_lookup_that_applies_the_rule_logs_one_line_and_writes_one_audit_event` and
  `tests/test_audit_trail.py::test_the_filter_offers_every_action_the_backend_emits`;
  `test_a_library_list_with_no_rule_published_audits_nothing_as_before` is the control.
- **H5 (LOW, V-5 and V-6): one pass sees its own changes.** The session factory does not
  autoflush, and revival did not flush, so a doubt hold one pass made for one industry
  was invisible to another industry's approved entry of the same bytes, which was
  revived active where D2 leaves it stale; and a licensed copy held in two industries got
  two copy walls. Nothing was filed either way, because a lookup's own check blocked it,
  but the library's statuses disagreed with the sweep's. Revival now flushes each change
  as it makes it, and writes at most one copy wall per SHA-256 in a pass. The build reads
  the ruling in one place beyond its words: the entries no reviewer approved are read
  before the approved ones, a stable sort that keeps each group's period order, because
  flushing alone does not help when the approved entry is read first. Pinned by
  `test_one_revival_pass_sees_the_doubt_it_holds_beside_an_approved_entry` (both period
  orders) and `test_one_revival_pass_writes_one_copy_wall_for_one_licensed_copy`.
- **H6 (LOW, V-7): a revival hold says so.** A revival hold for want of evidence reused
  the startup sweep's detail, so the library tab told the reviewer that the service had
  held the report when it started and had searched for nothing then, where a library
  list or a lookup under the validity master had held it. A revival's `no_free_release`
  hold now carries its own detail (section 5), and why it has no evidence stays in its
  note. In the SPA, `isValidityHold` matches that detail in any capitals, and the held
  row's explanation, its headline and the receipt's free-release line say "A longer
  document validity rule made this report valid again, but it has no approval and no
  evidence of a free release, so a reviewer must approve it before it is filed."; the
  sweep's `isSweepHold` does not match it. The build reads the ruling in two places: the
  detail is used on the `no_free_release` revival holds alone, a doubt's or a conflict's
  hold keeping its reason's own words, and the headline's wording is the build's own.
  Pinned by `test_a_revival_hold_says_a_longer_rule_made_it_valid_again` (no receipt, a
  receipt with no pass, and an E2 line no longer open),
  `test_a_revived_report_is_active_only_on_evidence_of_a_free_release` (re-fixtured to
  assert the exact detail, and the reason on the note) and, in the SPA, *library
  (validity): a report a longer rule made valid again and revival held says so, not that
  the service held it at startup*; `test_the_startup_sweeps_own_hold_keeps_its_words` is
  the control.
- **H7 (LOW, V-8): no summary sentence for an invalid rule.** The validity form printed
  its summary sentence beside the inline error for a length out of range ("Valid for 11
  years from the end of the period it covers."), though Save stayed disabled.
  `ValidityForm` now prints the sentence only when the form's values pass the validator.
  Pinned by the SPA's *the rule form prints no summary sentence for a length the master
  would refuse*: 11 years, 0 months, 121 months, 1.5 years and a value that is no number
  show the error and no sentence, and 18 months, 10 years, 1 month and 120 months still
  show the sentence.

### Corrected after review (round 2): the retrieval hook

A second adversarial review of the hook, after H1 to H7, found one MEDIUM fail-open
(V2-1) and six LOW findings (V2-2 to V2-7). The integrator ruled on each (U1 to U7), under
the industry library's round-nine rule that a change may move an outcome toward held,
stale or withdrawn, and toward filed only where a ruling names it (ADR-0040). Each fix is
described above and pinned by a test seen failing first, in
`tests/test_retrieval_industry_validity.py` unless an SPA test is named. Everything was
checked on the fake web and the test harnesses only. The entity path's probes and every
industry library probe kept their outcomes, messages and end states.

- **U1 (MEDIUM fail-open, V2-1): what a lookup meets on bytes reaches every entry of
  them, whatever the row's skip.** H1 had a doubt met on a download of a stale report's
  bytes hold that entry, but only once the download reached the hold. Under the shipped
  period-end rule the lookup's floor refused those same bytes as `too_old` first, so a
  doubt met for them at a new address was lost: a 2024 report filed on E1 and staled by
  the 1-year rule was linked again from a page saying "Request a sample", the refresh
  recorded `too_old` and left the entry stale, and when a 2-year rule was published the
  next lookup revived it and filed it into the next case. What a lookup meets for a
  download refused once its bytes were read is now kept for those bytes and reaches
  every entry of them (section 5). The file's own licence conflict and sample wording are
  read before the confirmation, where read after it they were never read for a file the
  floor refused. The build reads the ruling in six places, each holding, withdrawing or
  moving nothing. The evidence is kept for the bytes when the row is skipped, and
  applied with the lookup's other doubts once every candidate is decided, walls first,
  as `doubted_at` already is, so a wall met later still withdraws first and nothing is
  held mid-search. A refused download's bytes are held for rule (c) and for N-L1 too,
  exactly what a found report's bytes are held for. A wall met later in the lookup that
  covers a refused download's address, stem, year or bytes records the bytes as refused
  and withdraws every entry of them. Every refusal after the bytes are read is covered,
  not only `too_old`: `off_topic`, `out_of_scope`, `period_unknown` and
  `not_full_report`, so a steel lookup that reads a cement entry's bytes behind a
  doubtful page holds the cement entry. When the library's own answer refuses the row (a
  later edition here, or bytes withdrawn, retired or rejected), the doubt holds every
  active or stale entry of the bytes first, other industries' included. And the skips
  before the bytes are read (`infected`, `not_a_report`) carry no evidence for them,
  because no library entry can hold such bytes; the page's doubt still reaches any entry
  at that address. No skip before a download reads a year from its link: `too_old` is
  raised only by the confirmation and by the outage floor in the plan, and every path
  before the download already treats a stale entry as an active one. Nothing is fetched
  that the lookup would not have fetched. Pinned by
  `test_a_doubt_met_on_a_stale_reports_bytes_at_a_new_address_holds_it_and_a_longer_rule_files_nothing`
  (the review's shape: the row stays `too_old`, the entry ends held `doubt_on_page`,
  nothing else is fetched, and the 2-year rule files nothing),
  `test_a_files_own_sample_wording_met_at_a_new_address_holds_its_stale_entry`,
  `test_a_doubt_met_on_bytes_the_lookup_cannot_use_holds_every_entry_of_them`
  (`off_topic` and `out_of_scope`),
  `test_a_doubt_on_a_report_the_library_answers_for_still_reaches_every_entry_of_its_bytes`,
  `test_a_doubt_met_on_a_second_page_linking_a_download_already_refused_reaches_its_bytes`
  (the file still fetched once),
  `test_a_wall_met_for_a_refused_downloads_address_withdraws_every_entry_of_its_bytes`
  and `test_a_selling_catalogue_linking_a_refused_downloads_address_holds_its_bytes`;
  `test_a_download_refused_as_too_old_on_a_clean_page_leaves_its_stale_entry_stale` is
  the control, and so is the review's same doubt met while the entry is active.
- **U2 (LOW, V2-2): the audit names every entry a pass moved.** Revival runs the
  lookup's supersession, which moved an older active edition to `superseded`, but the
  pass's event named only the entries revival itself changed, so a report taken out of
  every new case was in no event and no log line. `revive_valid` now hands back the
  editions supersession moved, the event's detail gains a fifth list, `superseded`, in
  its counts and its entry ids, and the log line ends "…, d withdrawn, e superseded". The
  build reads the ruling in one place: an entry the same pass revived and then saw
  superseded is listed once, under `revived`, as before, and `superseded` lists only the
  active editions a revival superseded. The two existing count tests,
  `test_a_library_list_that_applies_the_rule_logs_one_line_and_writes_one_audit_event`
  and `test_a_lookup_that_applies_the_rule_logs_one_line_and_writes_one_audit_event`,
  were re-fixtured to expect `superseded: 0`, `[]` and ", 0 superseded". Pinned by
  `test_a_revival_that_supersedes_an_active_edition_names_it_in_the_audit_and_the_log`
  (a library list's event and its log line) and
  `test_a_lookups_revival_that_supersedes_an_active_edition_names_it_in_the_audit`.
- **U3 (LOW fail-closed, V2-3): with no rule, approve applies the age setting.** Approve
  checked the rule only, so with none published a held 2023 report under the 2-year
  setting was approved straight to `active`; the SPA said it would be filed on the next
  lookup, and the next list staled it. With no rule published, approve now applies the
  setting by `mark_stale`'s own arithmetic (`expired_by_setting`, which `mark_stale` now
  writes its note through): an entry the setting has expired is left `stale`, its
  approval and its "approved:" note kept, "then its period (…) is older than N years
  (retrieval_industry_max_age_years), as of …" appended, and supersession not run. There
  is no `503` on that path. H1's accepted change on the no-rule path, a doubt moving a
  setting-staled entry to held, is unchanged. Pinned by
  `test_with_no_rule_approval_leaves_a_report_the_setting_expired_stale`;
  `test_with_no_rule_approval_files_a_report_the_setting_keeps_valid` is the control.
- **U4 (LOW, V2-4): the event lands on the Configuration log.** It carried no case, but
  its `retrieval.` prefix filed it as case-family, so `scope=configuration` returned
  nothing: the business admin's Configuration changes page offered the action in its
  picker and showed "No audit events match", and only an auditor's "Everything" showed a
  withdrawal the validity master had made. The action is renamed from
  `retrieval.library_validity_applied` to `settings.retrieval_library_validity_applied`,
  beside the library's approve and retire events, at both emit sites, in the SPA's
  `AUDIT_ACTIONS`, in contracts §8's canonical list and in the tests, with no legacy
  alias, because the old name never shipped outside this branch. The audit trail's guard
  reads the names from the code and needed no edit. The SPA's audit page has per-action
  renderers, so the event has one of its own (`LibraryValidity`): it leads with the
  counts ("1 marked stale, 1 valid again, 1 held, 1 withdrawn, 0 superseded — under the
  document validity master (v4)") where the generic table had said "4 field(s) — see
  JSON". The build reads the ruling in two places: the action moved within
  `AUDIT_ACTIONS` to sit beside approve and retire, and the renderer also shows the
  rule's span and each change's entry ids, and prints no count the event did not
  record. The first review's replay of V-4 (`test_fix_v4`) looks for the old name and
  fails on the ruled rename; replayed under the new name its end state holds. Pinned by
  `test_the_validity_event_is_on_the_business_admins_configuration_log` (the event a
  library list emits, posted to the audit service: `scope=configuration` returns it and
  `scope=case` does not) and, in the SPA, *audit (validity): the validity master changes
  to the library are a configuration action, beside approve and retire* and *audit
  (validity): the event's detail says what the rule changed and which rule, not "see
  JSON"*.
- **U5 (LOW latent fail-open, V2-5): a rule row that cannot be parsed is an outage, not
  "no rule".** `Rule.from_payload` answers None for a row it cannot parse, and the
  lookup, the list and approve each read that as no rule, so the setting staled, filed
  and approved by its own arithmetic over the bank's published rule, and the lookup's
  notes said nothing. `industry.read_validity_rule` now raises `UnreadableRule` for such
  a row, so it is read exactly as an unreadable master (section 5): the lookup gives
  H3's note and age floor, the list marks nothing, and approve answers `503`. The
  resolver's docstring says the row is returned as published and read through it. The
  build reads the ruling in one place: a published row carries no id, so the warning
  names its doctype code and version, once per read, and the lookup's and the list's
  own outage warnings follow it, two lines for one row. The review's probe still passes,
  and cannot fail as written: under the 2-year setting the outage floor is 2024, so the
  2024 report it looks for is filed, as on any outage (H3's accepted residual, *What
  this does not do*); the lookup's note now says the master could not be read. Making
  it fail would need a malformed row read more strictly than an outage, which the
  ruling does not say; that is left for a ruling. Pinned by
  `test_a_lookup_reads_a_published_rule_it_cannot_parse_as_an_outage` (`weeks`, `"1"`,
  `issued`, 0 months and `True`: H3's note, nothing marked, only the 2025 report filed,
  one log line naming the row),
  `test_the_library_list_reads_a_published_rule_it_cannot_parse_as_an_outage` and
  `test_approval_is_refused_while_the_published_rule_cannot_be_parsed`; the review's
  control, the same row well formed, files nothing.
- **U6 (LOW, V2-6): the approve dialog's wording.** The dialog promised that approving
  made the report active and filed it on the next lookup, even when the published rule
  had expired it. Right after the sentence about the next industry lookup it now says
  "If the document validity rule says it has expired, approving leaves it stale instead,
  with your approval kept, and it is filed into no case until a longer rule makes it
  valid again.", in both of its branches, and the notice after an approval that ended
  stale says "so it is filed into no new case" where it said "so no case is filed it".
  Pinned by the SPA's *library (validity): Approve's dialog says a report the rule has
  expired stays stale, the approval kept* and *library (validity): an approval the
  library lists as stale says it is filed into no new case*. *The third review found the
  sentence named the rule alone, where the age setting also expires an approval; X4 below
  replaced it, and the first of these tests is now "…a report the rule or the age setting
  has expired stays stale, the approval kept".*
- **U7 (LOW, V2-7): the withdrawn status says who withdrew it.** The status's text said
  "A later lookup found this report behind a paywall …", where a library list under a
  longer rule, or the startup sweep, had withdrawn it as a licensed copy. It now says the
  service withdrew it, and every way it comes to: "The service withdrew this report as a
  paid report, not a free release: a lookup found it behind a paywall on its publisher's
  site — a page selling it by its title or its address, or these same bytes refused as
  sold, as a copy licensed to a buyer or behind a wall, by a lookup for this industry or
  any other — or the startup check, or a longer document validity rule being applied,
  found it to be a copy licensed to a buyer. It is no longer filed into new cases.
  Unclear means no: evidence that only might tie the report to a sale withdraws it too.
  Copies already filed stay on their cases until removed there." The entry's note says
  which it was. Pinned by the SPA's *library (validity): a withdrawn report says the
  service withdrew it, and what found it*; the existing withdrawn-status tests still
  pass.

### Corrected after review (round 3): the retrieval hook

A third adversarial review of the hook, after U1 to U7, found one MEDIUM fail-open (F1),
which every tree since the hook's first build had, and three LOW findings (F2 to F4); it
also recorded, for information, that the document service read a malformed rule row as
"no rule". The integrator ruled on each (X1 to X5), under the industry library's rule that
a change may move an outcome toward held, stale or withdrawn, and toward filed only where
a ruling names it (ADR-0040). Each fix is described above and pinned by a test seen failing
first, in `tests/test_retrieval_industry_validity.py` unless another file or an SPA test is
named. Everything was checked on the fake web and the test harnesses only. The review's
four defect probes now fail on their own assertions; its five replays, its 350-shape
sweep matrix and the first two reviews' replays hold; the entity path's probes and every
industry library probe outside the review's own file kept their outcomes, messages and end
states, and no survey shape moved.

- **X1 (MEDIUM fail-open, F1): bytes refused under any stored wall are refused for good,
  everywhere.** A lookup that refused a download as paywalled under a wall an EARLIER
  lookup had met recorded the bytes on that wall, but its withdrawal read only its own
  walls, so the active entry of those same bytes stayed active; what it filed from the
  library checked only its own refusals, a withdrawn twin and a rejection; and approve read
  only walls whose record had not run out, where revival and the file route read every
  record's bytes whatever its age. In the review's shape a 2025 report filed on E1 had the
  same bytes as a file an earlier lookup's shop sold under another title; a later lookup
  reached that file through a clean page's redirect and skipped it as paywalled, and the
  entry stayed active and was filed into the next case while the file route refused it
  (`410`); once the wall's record ran out, a held entry of the same bytes was approved
  straight to active. Bytes refused under any lookup's wall now withdraw every active,
  held, stale or superseded entry of them, in every industry, by their bytes alone, its
  note saying "withdrawn on <date> by industry lookup <id>: its bytes were downloaded on
  this lookup and refused as sold under a wall industry lookup <id> met: …", and each is
  listed in the lookup's event; and every
  SHA-256 a stored wall records, a copy wall's own or bytes any wall refused, is refused
  whatever the record's time (`walls_recording_bytes`), by the lookup, by what it files
  from the library ("… and bytes refused as sold are refused for good") and by approve,
  through its existing `409` ("a paywall now covers this report: …"), so nothing the file
  route answers `410` for is filed. *Round eleven's `409` for bytes only a lapsed record
  holds names the wall that refused them and the day it was met (Z3, below).* The build reads the ruling in five places, each
  withdrawing or refusing more. The review's control `test_ctl3_the_stale_twin_is_never_revived`
  expected the stale entry to stay stale after the lookup; the ruling withdraws "every
  active, held, stale or superseded entry", so it ends withdrawn, and its purpose holds:
  it is never revived, and nothing is filed. Bytes only a lapsed record holds are refused
  wherever the lookup meets them, so such a download is refused as paywalled (it was
  filed or held) and every entry of the bytes withdrawn, and a report found with them is
  refused; a lapsed record's addresses, titles and years still cover nothing. A download
  refused at an address an earlier lookup's wall covers, whose bytes round nine already
  recorded on that wall, now withdraws every entry of them too. What the lookup files from
  the library reads the records afresh, with no lookup left out, as the file route does;
  an active entry of such bytes still counts toward the reports the library holds, so a
  lookup whose only entries are walled searches for nothing and files nothing, and the
  entry is not withdrawn there, because the ruling says only that it is filed nowhere.
  *Round eleven counts such an entry for nothing and reads it as no later edition (Z2,
  below), and round twelve reads it, with bytes withdrawn or rejected elsewhere, through
  one predicate that approval's and revival's supersession read too (M1, below).* And
  the startup sweep is untouched: it leaves an active entry of walled bytes active, and
  the lookup and approve refuse it. The round-eight informational probe of a lapsed wall
  still passes, unchanged: that wall refused no bytes, and only a record's bytes are read
  whatever its age. Pinned by
  `test_bytes_refused_under_an_earlier_lookups_wall_withdraw_every_entry_of_them` (no
  twin; an active, held, stale or superseded twin in another industry; a shop met by
  another industry's lookup),
  `test_a_lookup_files_no_entry_of_bytes_a_wall_refused_once_its_record_runs_out`,
  `test_a_report_found_with_bytes_a_wall_refused_once_its_record_runs_out_is_refused`,
  `test_approval_is_refused_for_bytes_a_wall_refused_whatever_its_records_age` (a lapsed
  page wall's refused bytes, and a lapsed copy wall's own) and
  `test_a_stale_entry_whose_bytes_are_refused_under_an_earlier_wall_is_withdrawn_for_good`;
  `test_the_same_bytes_under_a_wall_this_lookup_met_first_are_withdrawn_as_before`,
  `test_a_lapsed_wall_that_refused_no_bytes_still_lets_its_addresses_go` and
  `test_approval_of_bytes_no_wall_records_is_unchanged_by_a_lapsed_wall_elsewhere` are the
  controls.
- **X2 (LOW, F2): every entry a lookup moves is named in its audit event.** A lookup that
  moved an existing entry to held by a doubt, from any of its paths (the page's doubt met
  at an address or for the bytes, rule (c), another industry's doubt, a refused
  download's evidence), said so in its notes only: its event listed `held`, the entries
  held for the reports it decided, so in the second review's V2-1 shape the stale entry
  ended held with `held: []` and no event naming it. The lookup's
  `retrieval.industry_lookup` completion event now carries `library_held`, a list of `{id,
  reason}` for every entry moved to held through any of those paths; `held` keeps its
  meaning, and an entry can be in both. The ruling also asked that every withdrawal,
  stale mark, revival and supersession be named in an event the lookup emits. Two were
  not, and are added: `library_superseded`, each edition a report the lookup filed
  superseded, and `library_stale`, each entry the age setting staled where no rule is
  published, which writes no validity event; under a rule the stale marks stay in
  `settings.retrieval_library_validity_applied` alone. Pinned by
  `test_a_lookup_names_a_stale_entry_it_moved_to_held_in_its_audit_event` (a refused
  download's evidence),
  `test_a_lookup_names_an_active_entry_it_moved_to_held_in_its_audit_event` (a doubt met at
  its address, across industries),
  `test_a_lookup_names_the_active_entry_a_report_it_held_moved_with_it`,
  `test_a_lookup_names_an_entry_it_held_for_another_industrys_doubt`,
  `test_a_lookup_names_the_edition_its_filing_superseded_in_its_audit_event` and
  `test_a_lookup_names_the_entries_the_age_setting_staled_in_its_audit_event`;
  `test_a_lookup_under_a_rule_names_its_stale_marks_in_the_validity_event_alone` is the
  control.
- **X3 (LOW, F3): "1 year", not "1 years".** The audit page's renderer printed the rule's
  `valid_for` beside the stored plural unit, so the shipped rule read "1 years from the end
  of the period", where the service's own `Rule.span()` says "1 year". A length of 1 now
  takes the singular ("1 year", "1 month"), and every other length the plural. Pinned by
  the SPA's *audit (validity): a rule of one unit reads "1 year" and "1 month", as the
  service says it*.
- **X4 (LOW, F4): the approve dialog names both sources.** U6's sentence named only the
  rule, but with no rule published U3 has the age setting expire an approval too, and its
  promise "until a longer rule makes it valid again" did not hold, since nothing revives
  such an entry until a rule is published. In both of the dialog's branches it now says
  exactly "If the document validity rule — or, where no rule is published, the age limit
  in the retrieval settings — says it has expired, approving leaves it stale instead, with
  your approval kept, and it is filed into no case until a published document validity
  rule makes it valid again." Pinned by the SPA's *library (validity): Approve's dialog
  says a report the rule or the age setting has expired stays stale, the approval kept*,
  re-worded to assert the sentence whole.
- **X5 (LOW latent fail-open): the document service reads a rule row it cannot parse as
  an unreadable master.** `V.rules_by_doctype` drops a row it cannot parse, so a malformed
  `industry_report` row was "no rule" on the case page: nothing of that type was dated and
  readiness said nothing, where an outage tells the analyst so. The document service now
  reads the published list as the retrieval service reads its own rule row (U5): a body
  that is not a list, or that holds a row `Rule.from_payload` cannot parse, is the
  master's outage, so every tag is `unassessed`, `validity_assessed` is false, and
  readiness gives its `validity_unassessed` warning (section 2). The build reads the
  ruling in two places, each reading more as an outage: one unparseable row makes the
  whole read an outage, so a well-formed rule beside it is unassessed too; and a body
  that is not a list, `null` included, is the outage as well, where it read as "no
  rules". Re-fixtured with a comment:
  `tests/test_document_validity_service.py::test_fetch_validity_rules_reads_the_published_route_with_a_short_timeout`
  asserted the drop this reverses, and its malformed row moved to the new outage test.
  Pinned in that file by
  `test_a_published_row_that_cannot_be_parsed_is_an_outage_never_no_rule` (weeks, a
  string, `issued`, 0 months, a boolean, no doctype and no row at all, each read as None
  with one log line), `test_a_published_read_that_is_no_list_is_an_outage_never_no_rules`
  (an object, a string and `null`) and
  `test_an_unparseable_rule_row_reaches_the_case_as_unassessed_with_the_outage_warning`;
  `test_fetch_validity_rules_reads_nothing_published_as_no_rules` and
  `test_the_same_rule_row_well_formed_reaches_the_case_assessed` are the controls.
  *Round eleven has the retrieval service read a body that is not a list as the same
  outage (Z1, below), and round twelve a list holding a row that is not an object or has
  no string doctype (M2, below).*

Not ruled, and kept as a follow-up: the startup sweep's withdrawals and holds are logged
but not audited (*What this does not do*). This predates the hook.

### Corrected after review (round 4): the retrieval hook

A fourth adversarial review of the hook, after X1 to X5, found no HIGH and no MEDIUM of
either kind, and judged the hook ready by the ship criteria. It found one LOW latent
fail-open (V4-1), the mirror of X5 in the retrieval service, and two LOW effects of X1,
one fail-closed (V4-2) and one in the words the routes and the SPA use (V4-3). The
integrator ruled on each (Z1 to Z3), under the industry library's rule that a change may
move an outcome toward held, stale or withdrawn, and toward filed only where a ruling names
it (ADR-0040). Each fix is described above and pinned by a test seen failing first, in
`tests/test_retrieval_industry_validity.py` unless another file or an SPA test is named.
Everything was checked on the fake web, fake gateway reads and the test harnesses only. Of
the review's 20 probes, its seven probes of V4-1's two services, approve and lookup, and of
V4-2 now fail on their own assertions; its eight controls and its two informational probes
pass; and its three probes of the library list pass for the reason Z1 gives. The third
review's five replays and 350-shape sweep matrix, the first two reviews' replays and the
round-ten replays hold; the entity path's probes and every industry library probe outside
the review's own file kept their outcomes and end states, and the only messages that moved
are the third review's approve probe, in its own file and in the industry review's rewrite
of that file, which fails on both trees on the `409`, now in Z3's words.

- **Z1 (LOW latent fail-open, V4-1): a `200` that is not a list is the master's outage in
  the retrieval service too.** `resolver.fetch_validity_rule` read `rows or []` and kept
  the rows that were objects, so a published read of `{"items": […]}`, `null` or a string
  was "no rule". With the 1-year rule wrapped that way, the library list left a 2024
  report active under the 2-year setting; approve answered `200` active, where the same
  rule in a list leaves the entry stale and an unparseable row answers `503`; and a lookup
  filed the 2024 report into a new case with no note that the master went unread, while the
  document service, since X5, marked the same case's documents "validity could not be
  checked". The resolver now logs one warning ("the published document validity rules are
  not a list of rows, so the document validity master is read as one that could not be
  read") and raises when the body is not a list, so every caller takes its existing
  unreadable-master path: the list marks nothing, approve answers `503`, and the lookup
  notes the outage, marks nothing and holds what it files from the library to the setting.
  The build declares two readings. A row that is not an object inside a list is still
  skipped, as before and as the existing resolver test pins,
  where the document service reads such a row as an outage; the ruling names only a body
  that is not a list. And the review's three probes of the library list still pass, and
  cannot fail as written: they assert that the 2024 entry stays active, which the ruled
  outage path, marking nothing, leaves it too. A rewrite that tells the outage from "no
  rule" passes on the tree before the fix and fails now. Pinned by
  `test_a_published_read_that_is_no_list_is_the_masters_outage_never_no_rule` (an object,
  a string and `null`, each raised by the resolver and by `read_validity_rule` with one log
  line, as the document service's `_published_rules` reads them),
  `test_a_published_read_that_is_no_list_lists_the_library_with_nothing_marked`,
  `test_approval_is_refused_while_the_published_read_is_no_list` (`503`, the entry still
  held) and `test_a_lookup_reads_a_published_read_that_is_no_list_as_the_outage`;
  `test_the_same_rule_in_a_list_is_read_as_the_rule_through_the_resolver` is the control.
  *Round twelve reads a list holding a row that is not an object, or has no string doctype,
  as the outage too, as the document service does (M2, below).*
- **Z2 (LOW fail-closed, V4-2): an active entry of refused bytes is not counted, and
  supersedes nothing.** After X1, `_file_plan` filed no entry whose bytes a stored wall
  records, but `_plan_from_library` still counted such an active entry toward the
  industry's minimum, so with the minimum met the lookup searched for nothing; and
  `_library_says` took it as the later edition of a free older one a refresh found, which
  was skipped as `superseded`, so the case got neither. The startup sweep left it active.
  After X1 the state is reached only from a library carried over from round nine where
  F1's shape ran, or from a lookup that stopped on an internal error between its refusal
  and its withdrawal. Such an entry, read by the same set `_file_plan` refuses
  (`walls_recording_bytes`, whatever the record's time), is now neither planned nor
  counted, and is no later edition: the next later edition decides, and with none left
  the older one found is filed. The lookup's note names it once, whichever reads it first:
  "'<title>' was not filed from the library, is not counted among the active reports it
  holds for <industry name>, and is no later edition of any report this lookup finds: a
  paywall the library recorded refused these same bytes as a paid report (<where>,
  '<quote>'), and bytes refused as sold are refused for good". For an entry planned from
  the library it replaces `_file_plan`'s shorter note, which stays for entries planned
  another way, and "the library holds N active report(s) …, so nothing was searched" keeps
  its words, N now leaving these entries out. No status is changed by this, and the
  startup sweep and `_file_plan` are unchanged. The build reads the ruling in five places.
  An entry of such bytes past the case's cap is left out of the count too, and named in
  the note. It no longer counts among the reports the case already holds when the case
  holds a copy of its bytes: the case keeps its copy, and the search looks for what the
  case is owed. `_library_says` names an edition it passed over only when no other later
  edition remains. When the search then files a later edition, the passed-over entry can
  end `superseded`, by the lookup's existing supersession, since Z2 itself changes no
  status. And approval's supersession, revival's and the lookup's own filing still take an
  active edition of refused bytes as the later one, because reading it otherwise there
  would move outcomes toward active, which no ruling names (*What this does not do*).
  Pinned by `test_an_active_entry_of_bytes_a_wall_refused_is_not_counted_so_the_lookup_searches`
  (a lapsed record and a live one: the search runs, the free 2026 report is filed, the
  note is exact at both ends, and the entry stays active, after the startup sweep too) and
  `test_a_newer_edition_of_bytes_a_wall_refused_is_no_later_edition_on_a_refresh` (lapsed
  and live: the free 2025 edition is filed, the 2026 entry stays active, and the note
  names it); `test_an_active_entry_of_bytes_no_wall_records_is_counted_and_filed_as_before`
  and `test_a_newer_active_edition_no_wall_records_still_supersedes_the_older_one_found` are
  the controls. The review's two V4-2 probes now end filed, and its control, the same entry
  withdrawn, still searches and files. *Round twelve reads bytes withdrawn under another
  entry, and bytes a reviewer rejected for another industry, by the same rule, through
  one predicate, and stops approval's and revival's supersession taking any such edition
  as the later one (M1, below).*
- **Z3 (LOW, wording, V4-3): a held entry of refused bytes says why it is a dead end.**
  The library tab said of it "The library holds no file for it, so there is no held copy
  to open.", though the bytes are there, refused as a paid report; it offered Approve,
  which since X1 answers `409` every time, and said "a paywall now covers this report: …"
  of a record whose time had run out 135 days before; and the file route answered `410`
  "Withdrawn as a paid report" of an entry that is held. Since X1 the state is permanent,
  and it arises only from data written before round ten, because X1 withdraws a held
  entry of refused bytes. Now:
  1. every `LibraryEntry` the library list, retire and approve routes serve carries
     `bytes_refused`, true when a `PaywallRecord` records its SHA-256, as its `sha256` or
     in its `refused_sha256`, whatever the record's window (`walled_bytes`, the set every
     route reads);
  2. approve first asks whether a wall in its window covers the entry
     (`live_wall_covering`), and keeps "a paywall now covers this report: <where>
     ('<quote>'), so it is not approved as a free release" for one; bytes that only a
     record past its window holds answer "these bytes were refused as a paid report under
     <the wall's url> on <the day it was met, yyyy-mm-dd>: '<quote>', and bytes refused as
     sold are refused for good, so it is not approved as a free release". `paywall_covering`
     answers in exactly the cases it did;
  3. the file route's `410` for a held entry of such bytes says "Refused as a paid report;
     the library does not serve it."; every other `410` keeps "Withdrawn as a paid report;
     the library does not serve it.";
  4. the library tab's held row of such bytes says "Its file was refused as a paid report,
     so it cannot be opened or approved." where it said the library held no file for it,
     offers no Approve and no "Open the held copy", and keeps Reject.

  The build reads the ruling in four places, each changing words only. A live licensed-copy
  wall of these bytes on any domain counts as covering them, so that case keeps the "now
  covers" `409`; it is a `409` either way. The wall the new `409` names is the newest that
  records the bytes, its day is when it was met ("a day not recorded" if that is not
  stored), its quote is in single quotes, and the sentence ends as its neighbours do. Only
  a held entry's `410` says "Refused": an active, stale or superseded entry of refused
  bytes still says "Withdrawn", as the ruling scopes it, and its row says nothing of
  `bytes_refused`. And the SPA change is to held rows alone, where "Open the held copy" is
  withheld for `bytes_refused` even were `has_file` true. Re-fixtured with a comment:
  `test_approval_is_refused_for_bytes_a_wall_refused_whatever_its_records_age` asserts the
  new message, in both its cases, and
  `tests/test_retrieval_industry.py::test_the_library_entry_records_what_the_contract_names`
  adds `bytes_refused`, false, to the keys it names. Pinned by
  `test_a_library_entry_says_whether_a_wall_refused_its_bytes` (the list, approve and retire
  responses),
  `test_approving_bytes_only_a_lapsed_record_holds_says_they_were_refused_under_that_wall`
  (a lapsed page wall's refused bytes, and a lapsed copy wall's own, each with the exact
  message), `test_the_file_route_says_a_held_entry_of_refused_bytes_was_refused_not_withdrawn`
  and the SPA's *library (validity): a held report whose file a wall refused says so, and
  offers Reject but no Approve*; `test_approving_bytes_a_live_wall_refused_still_says_a_paywall_now_covers_it`,
  `test_the_file_route_still_says_withdrawn_of_a_withdrawn_entry` and the SPA's *library
  (validity): a held report whose file no wall refused is offered Approve as before* are
  the controls. The third review's approve probe still fails on its `409`, now in these
  words. *Round twelve says "Refused" of every entry of such bytes but a withdrawn one, and
  says beside an active, stale, superseded or retired row of them that the library will
  not file it or open it (M3, below).*

Not ruled, and kept as follow-ups (*What this does not do*): no route releases a
`PaywallRecord`, so bytes a wall recorded under a reading since corrected can never be
approved, and an audited admin route that releases one is wanted; the startup sweep's
withdrawals and holds are logged but not audited, which predates the hook; and with no
rule published, the library list's marks by the age setting are on no audit event.

### Corrected after review (round 5): the retrieval hook

A fifth adversarial review of the hook, after Z1 to Z3, found no HIGH and no MEDIUM of
either kind, and judged the hook ready by the ship criteria. It found two LOW fail-closed
findings (V5-1, the rest of V4-2, which every tree since round five's N-M4 had; and V5-2,
Z2's seventh declared reading, confirmed end to end), one LOW latent fail-open (V5-3, the
rest of V4-1, Z1's second declared reading) and one LOW in the words the file route and
the SPA use (V5-4, Z3's tenth and eleventh declared readings). The integrator ruled on
them (M1 to M3), under the industry library's rule that a change may move an outcome
toward held, stale or withdrawn, and toward filed or active only where a ruling names it
(ADR-0040). Each fix is described above and pinned by a test seen failing first, in
`tests/test_retrieval_industry_validity.py` unless another file or an SPA test is named.
Everything was checked on the fake web, fake gateway reads and the test harnesses only.
Of the review's 29 probes, the 22 probes of its findings now fail on their own
assertions, five of them M1's, sixteen M2's and one M3's, and its seven controls pass.
The fourth review's controls, the third review's five replays and 350-shape sweep matrix,
the first two reviews' replays, the round-ten replays and the accepted rewrites hold; the
entity path's probes and every industry library probe outside the review's own file kept
their outcomes and end states. No API field was added.

- **M1 (LOW fail-closed, V5-1 and V5-2): one predicate for "the library will not file
  this entry".** `_file_plan` refused more active entries than the rest of the lookup
  knew: bytes a stored wall records, bytes withdrawn under another entry, and bytes a
  reviewer rejected for another industry while nobody approved this one (`_overruled`).
  Z2 taught `_plan_from_library` and `_library_says` the first alone, so an active entry
  of rejected or withdrawn bytes still met the industry's minimum: nothing was searched
  and nothing filed, the note saying "nothing was searched" beside "'…' was not filed from
  the library: a reviewer rejected …"; and on a refresh it was still the later edition a
  free older one was skipped `superseded` for. And `supersede_on_approval`, which approve
  and revival both run, read no wall at all, so a free edition approved or revived beside
  an active edition of refused bytes ended `superseded` by an edition no case is ever
  filed; end to end, "Tin Market Outlook 2024", revived by a three-year rule, ended
  "superseded by 'Tin Market Outlook 2026' (2026), already in the library", an edition
  whose bytes a wall had refused. The rejection shape arises in normal use, where two
  industries share one report's bytes and a reviewer rejects it in one of them. Now
  `industry.will_not_file(db, entry, *, recorded)` is the one predicate, true for each of
  the three, each reason that holds set on its `NotFiled`, and it only reads.
  `_plan_from_library` neither plans nor counts an entry it is true for, after the
  unchanged check for a doubt elsewhere, past the case's cap too, and the note names it;
  `_file_plan` reads it on the entry as it stands then, its order and its notes
  unchanged; `_library_says` never takes such an edition as the later one; and
  `supersede_on_approval` never takes it as newer and leaves it as it is, while still
  superseding older editions, refused ones among them. For an entry planned from the
  library the lookup's note names the wall first, in Z2's words, and otherwise
  `_file_plan`'s reason: "'<title>' was not filed from the library, is not counted among
  the active reports it holds for <industry name>, and is no later edition of any report
  this lookup finds: the same bytes are withdrawn from the library as '<twin title>'", or
  "…: a reviewer rejected the same bytes as '<rejected title>' for the <industry>
  industry, and no reviewer has approved them for this one". `_file_plan`'s own
  "'<title>' was not filed from the library: <why>" stays for an entry refused during the
  lookup or planned by its address, and "the library holds N active report(s) …, so
  nothing was searched" keeps its words, N now leaving these entries out. A find older
  than such an edition is filed, where it was skipped `superseded` with "the library
  holds a later edition from <site>: '<title>' (<edition>)"; and approve beside such a
  newer edition answers `200` with `"status": "active"` and `"superseded_by": null`, its
  audit event's `superseded_by` empty, and the note gains no "| superseded by '…',
  already in the library". The build reads the ruling in five places. The predicate
  changes no status, so what follows comes from the existing supersession rule: the
  refused newer edition is left untouched, the approved or revived edition supersedes
  older ones, and a filed find supersedes still-older ones, the moves to filed and active
  the ruling names. The plan's note names the wall first, as Z2's did, where `_file_plan`
  keeps its own order, so where several reasons hold the two can name different ones. A
  withdrawn twin is an entry whose status is `withdrawn`, as before, so a twin retired
  after its withdrawal is not added. The address path (`_decide_known`) and the lookup's
  own supersession when it files a find (`_into_library`) do not read the predicate,
  which the ruling does not name for them, and the startup sweep, `mark_stale`, revival's
  refused set and the models are unchanged (*What this does not do*). And an active entry
  with a withdrawn or rejected twin still shows nothing of it in the library tab, since
  `bytes_refused` is the wall's alone. Re-fixtured with a comment: one assertion of
  `tests/test_retrieval_industry.py::test_a_rejection_for_one_industry_overrules_another_industrys_unapproved_entry`
  now expects the plan's note. Pinned by
  `test_an_active_entry_whose_bytes_are_rejected_or_withdrawn_elsewhere_is_not_counted`
  (rejected and withdrawn: the search runs, the free report is filed, the note is exact),
  `test_a_newer_edition_whose_bytes_are_rejected_or_withdrawn_elsewhere_is_no_later_edition`,
  `test_revival_never_supersedes_a_free_edition_by_one_the_library_will_not_file` (a lapsed
  wall, a live one, a rejection and a withdrawn twin),
  `test_approval_never_keeps_an_edition_superseded_by_one_the_library_will_not_file` and
  `test_one_predicate_says_which_active_entries_the_library_will_not_file`;
  `test_an_active_entry_a_reviewer_approved_is_counted_beside_a_rejection_elsewhere` and
  `test_an_approved_newer_edition_still_supersedes_an_older_one_the_library_will_not_file`
  are the controls. The review's two probes of an entry still counted and its refresh
  probe now end filed, and its revival and approve probes fail on their own assertions.
- **M2 (LOW latent fail-open, V5-3): a published list holding a row that is no rule is
  the master's outage in the retrieval service too.** After Z1 the resolver still skipped
  a row that was not an object, and matched nothing on a row with no doctype, so for
  `["junk"]`, `[null]`, a row written as a list or a row whose `doctype_code` is null the
  retrieval service read "no rule", where the document service reads the master's outage:
  the two-year setting staled a 2023 entry in the list, a stored mark; approve answered
  `200` active for a 2024 entry, where a body that is no list answers `503`; and a lookup
  marked entries by the setting and wrote no outage note. It is latent, because
  master-config's published route builds every row as an object carrying a
  `doctype_code`. `resolver.fetch_validity_rule` now raises on any row that is not an
  object or has no string `doctype_code`, logging once per read in the document service's
  own words ("the published document validity rule (no doctype) v<version, or ?> cannot
  be parsed, so the document validity master is read as one that could not be read"), so
  the list marks nothing, approve answers `503` and leaves the entry held, and the lookup
  writes the outage note. An empty list, and a list of other types' rows only, are still
  "no rule". The exception's own words, which no route serves, are "the published
  document validity read holds a row that is no rule (<type> with no doctype)". The build
  reads the ruling in one place, which holds more: a blank `doctype_code` is no doctype,
  as the document service reads it, so it is the outage too. Re-fixtured with a comment:
  `test_the_resolver_reads_the_published_rule_and_raises_when_it_cannot` lost its
  `"junk"` row, which is now the outage. Pinned by
  `test_a_published_list_holding_a_row_that_is_no_rule_is_the_masters_outage` (a string
  row, a null row, a row as a list, no doctype, a numeric doctype, a blank doctype and a
  good row beside a string, each raised by the resolver and by `read_validity_rule` with
  one log line per read, as the document service's `_published_rules` reads them),
  `test_a_published_list_holding_a_row_that_is_no_rule_lists_the_library_with_nothing_marked`,
  `test_approval_is_refused_while_the_published_list_holds_a_row_that_is_no_rule` (`503`)
  and `test_a_lookup_reads_a_published_list_holding_a_row_that_is_no_rule_as_the_outage`;
  `test_a_list_of_readable_rows_is_read_as_before_and_an_empty_one_is_no_rule` is the
  control, and so are the review's empty list, no rule in both services, and its body
  that is no list, still `503`.
- **M3 (LOW, wording, V5-4): say why for every status.** The file route answered an
  active, stale or superseded entry of refused bytes `410` "Withdrawn as a paid report;
  the library does not serve it.", though nothing had withdrawn it, Z3 having scoped
  "Refused" to a held entry; and the library tab showed such an entry as plain "active",
  with Retire and nothing to say the library would never file it. Now:
  1. the file route's `410` says "Refused as a paid report; the library does not serve
     it." of every entry whose bytes a stored wall records, unless the entry is
     `withdrawn`; a withdrawn entry, and a copy a wall took out that no record names,
     keep "Withdrawn as a paid report; the library does not serve it.";
  2. the library tab says in the status cell of an active, stale, superseded or retired
     row with `bytes_refused` "Its file was refused as a paid report, so the library will
     not file it or open it."; the held row keeps Z3's sentence and offers no Approve;
     Retire and Reject stay where they were offered; and a withdrawn row says nothing
     more, its status saying it already.

  The build reads the ruling in two places, each changing words only. The sentence sits
  in the status cell, so a reader without `retrieval:review` sees it too. And "unless the
  entry is withdrawn" is read by status: a retired entry of walled bytes says "Refused",
  one retired after its withdrawal included, and a legacy withdrawn copy that no record
  names keeps "Withdrawn"; it is a `410` either way. Pinned by
  `test_the_file_route_says_refused_of_every_entry_of_refused_bytes_but_a_withdrawn_one`
  (active, stale, superseded and retired, each left as it was) and the SPA's *library
  (validity): an active, stale, superseded or retired row whose file a wall refused says
  the library will not file it*; `test_the_file_route_still_serves_an_entry_of_bytes_no_wall_records`,
  the SPA's *library (validity): a held row keeps its own sentence, and a withdrawn row
  says nothing more* and *library (validity): a row whose file no wall refused says
  nothing of a refusal* are the controls, and
  `test_the_file_route_still_says_withdrawn_of_a_withdrawn_entry` still passes. The
  review's file-route probe now fails on its own assertion.

Not ruled, and kept as follow-ups, unchanged (*What this does not do*): no audited route
releases a `PaywallRecord`; the startup sweep's withdrawals and holds are logged but not
audited; and with no rule published, the library list's marks by the age setting are on
no audit event.

### Reviewed again (round 6): the retrieval hook ships with four residuals

A sixth adversarial review of the hook, after M1 to M3, found no HIGH and no MEDIUM of
either kind, and judged the hook ready by the ship criteria. M1 to M3 fixed every finding
they were ruled for: of the fifth review's 29 probes, the 22 probes of its findings fail
on their own assertions and its seven controls hold, and every earlier review's controls,
replays and accepted rewrites hold. It found four LOW findings, V6-1 to V6-4, each already
on the tenth and eleventh rounds' trees, so none came in with round twelve. Everything was
checked on the fake web, fake gateway reads and a scratch stack only. The integrator ruled
that the hook ships as it is and that no further fix round runs; ADR-0040's one further
change, S1, was tried and withdrawn, so the library beside the hook is as the reviews read
it too. Each of the four is accepted for this release as a residual, not fixed (*What
this does not do*):

- **V6-1 (LOW fail-closed):** M1's predicate leaves out a fourth reason the file plan
  files nothing, an approved active entry whose bytes another industry holds on a doubt,
  so approval's, revival's and the lookup's later-edition reads still take it as the
  later edition. Normal use reaches it. A follow-up for a ruling.
- **V6-2 (LOW, latent fail-open, legacy data only):** a twin withdrawn and later retired,
  with no wall record of its bytes, is refused by revival and the file route but not by
  the predicate, approve or the later-edition check. It needs a withdrawal written before
  round five.
- **V6-3 (LOW, latent, reviewer-only, legacy data only):** for the same unrecorded twin
  the file route serves the held copy, and approve then answers `409`.
- **V6-4 (LOW fail-closed):** the later edition is read without its scope. A publisher
  whose editions name different markets from year to year reaches it. A follow-up for a
  ruling.

The review's 33 probes, kept with the review and not in the suite, all pass on the tree
as it ships: a probe of a finding passes while its defect is present, and the controls
hold. The follow-ups are the three above, now with V6-1 and V6-4 beside them, and the
audited route that releases a `PaywallRecord` matters more after round twelve: G1 and G5
move several of round eleven's walls toward held or filed (R12-C5, R12-C1), yet a
deployment that ran round eleven keeps those bytes refused for good.

## Consequences

- **Twelve illustrative defaults ship as data** in `seed/validities.json`:
  - `industry_report` is 1 year from period end, the user's own example;
  - annual and interim reports, rating reports, the two bureau reports, valuation,
    insurance, trade licence, screening, web search and account conduct have defaults;
  - every note begins "Illustrative default — set to the bank's credit policy";
  - the 21 types where expiry makes no sense are listed with a reason under `no_rule`.

  The shipped baseline is 187 masters.
- **On an existing deployment the rules publish at the first restart** after the
  upgrade (ADR-0023), effective at once and with no maker-checker step, as every shipped
  master does. The library's next read after the upgrade marks its 2024 reports stale.
  This is the user's request, and revival makes it reversible: a bank that publishes a
  longer rule gets back each report with evidence of a free release. One with none is
  held for a reviewer, a licensed copy is withdrawn, and one behind a wall or a
  reviewer's rejection stays stale. A report a lookup met a doubt or a wall for while it
  was stale is held or withdrawn then, so revival does not bring it back.
- There is one masters read per documents read, including the orchestration and
  retrieval services' internal reads, which ignore the field. Each read fails open.
  The retrieval service adds one read per industry lookup, one per library list and one
  per library approval, each made with no database session open. An approval is the
  one read that fails closed: it answers `503` while the master cannot be read, or
  answers with a rule row that cannot be parsed, a body that is not a list of rows, or a
  list holding a row that is no rule.
- What the rule changes in the industry library is on the audit trail, as one
  `settings.retrieval_library_validity_applied` event per lookup or list that changed
  anything, on the Configuration log beside the library's approvals and retirements.
- An outage is `unassessed`, never `valid`.

## Alternatives rejected

- **A field on the doctype master.** The brief made validity a separate type, so the
  rule has its own maker-checker history and can be retired without touching the list.
- **An expiry date stored on the document.** It goes stale when the rule changes, and
  it would need a migration every time the bank tuned its policy.
- **Blocking or deleting an expired document.** The user's rule is "record, don't
  block". An old document is often the newest there is, and the analyst decides.
- **Keeping the retrieval setting as a second authority.** Two clocks for one document
  type would disagree. The setting is now only the fallback.
- **Reading dates inside documents.** That would make the expiry a model's guess. The
  period label is what an analyst typed or the retrieval service wrote, and the basis
  quotes it.
- **A TTL cache on the rules.** It would make "publishing a rule re-dates everything at
  once" false for the length of the TTL.
- **A retire blocker for a doctype with a rule** (section 6).
- **Normalising 12 months to 1 year.** What the maker typed is what is published and
  diffed.

## What this does not do

- **It does not read dates inside documents.** A document is dated from its label or
  its receipt.
- **It does not disclose expiry beyond the case page.** The memo's trailer, the run
  snapshot, the sign-off sweep and the portfolio view do not mention it yet. Each of
  those is a recorded or committee-facing claim, and the simple master asked for here
  does not need it. This is a follow-up.
- **It does not track an insurance policy's or a licence's own expiry date.** Receipt
  stands in for it, and the seed notes say so.
- **The FY and year-only assumption is late for some labels.** It is up to nine months
  late for a fiscal label naming the year a fiscal year ENDS in (India's "FY25", the
  year to 31 March 2025). It is up to a year late for the retrieval service's own
  `FY{year}` labels on interim reports and ratings. The basis states the assumption, and
  the seed notes tell a bank to write a dated label where it matters. A follow-up will
  make the retrieval service write the feed's own period date (EDINET, SEC, Companies
  House and DART all give it) as a dated label.
- **A library copy is "received" when it was filed into the case**, not when the
  library fetched it. This matters only under a received rule or for an undated
  label, and no shipped rule is affected. A follow-up will send the library's
  `fetched_at` with the filing.
- **Documents tagged with a renamed doctype code** (`doctypes.json` `superseded`) get no
  rule, just as they get no completeness credit today. The remedy is a rule keyed on
  the old code.
- **A rule change dated forward is not previewed before its day.** A document can go
  from valid to expired overnight when a shorter rule takes effect.
- **Dates are UTC calendar days**, for "today" and for every anchor.
- **The no-rule path writes no validity event.** Where no rule is published, the setting
  stales library entries as it always did, with the entry's note and the lookup's notes,
  and no `settings.retrieval_library_validity_applied`. A lookup's own completion event
  names what the setting staled on it (`library_stale`, X2), but a library list's marks by
  the setting are on no audit event. Under a published rule, what the rule changes is
  audited (section 5). An approval the setting leaves stale is audited as any approval is
  (`settings.retrieval_library_entry_approved`, its detail's `status` `stale`).
- **The startup sweep is not audited.** What the retrieval service's startup sweep
  withdraws, walls and holds is logged, with a count of each, and is on each entry's note,
  but no audit event names it. This predates the hook, no ruling has taken it up, and it
  is a follow-up.
- **No route releases a paywall record.** Bytes a stored wall records are refused for
  good, whatever the record's age (X1), and nothing clears a `PaywallRecord`, so a
  reviewer can never release bytes a wall refused, a wall written by a reading since
  corrected included (round nine's R10-C1 and R10-C2 walls, in a deployment that ran round
  nine); a record 1,100 days old still gets the `409`. Before X1, approval reopened once
  the record's time ran out. An audited admin route that releases a record is a
  follow-up.
- **Two paths do not read the one predicate** (M1, as the build reads it). The lookup's
  address path (`_decide_known`) and its own supersession when it files a find
  (`_into_library`) are not routed through `will_not_file`, which the ruling names only
  for the plan, the file plan, the later-edition check and approval's and revival's
  supersession; the startup sweep, `mark_stale` and revival's refused set read as before.
  A find the lookup files still supersedes its older active editions, one the library
  will not file among them, which moves nothing toward filed.
- **An active entry whose bytes are withdrawn or rejected elsewhere says nothing of it in
  the library tab.** `bytes_refused` is true only for bytes a stored wall records, so such
  an entry is counted for nothing and filed nowhere (M1), while its row reads as plain
  "active" with Retire; the lookup's note names it.
- **An approved entry whose bytes another industry holds on a doubt is still a later
  edition** (V6-1, LOW fail-closed, already on the tenth and eleventh rounds' trees).
  `will_not_file` reads three reasons, a stored wall, a withdrawn twin and a rejection
  elsewhere with no approval here, but `_file_plan` also files nothing for bytes another
  industry holds on a doubt (`_doubted_elsewhere`), and the plan counts no such entry: an
  unapproved one moves to held, and an approved one stays active (ADR-0040's P-O4).
  `_library_says` and `supersede_on_approval` still take that approved entry as the later
  edition. So a lookup, not satisfied by it, searches, then skips the free 2025 report it
  finds as `superseded` by the approved 2026 and files nothing, on a refresh too; revival
  leaves a free 2024 edition `superseded` by it; approving a held 2025 edition beside it
  answers `200` `superseded`; and approving a held edition of the doubted bytes supersedes
  the free active older edition. The industry files neither edition until the other
  industry's review is settled. End to end, "Zinc Market Outlook 2024", revived by a
  three-year rule, ended superseded by an approved "Zinc Market Outlook 2026" held for
  cement on a doubt, and the 2026 row said nothing of the doubt. It is outside M1's three
  ruled reasons, and reached in normal use, where two industries share one report's bytes;
  a ruling on the doubt elsewhere as the predicate's fourth reason is a follow-up.
- **A twin withdrawn and later retired, with no wall record of its bytes, reads as
  refused to some readers and not to others** (V6-2, LOW, latent fail-open, legacy data
  only). Revival (`withdrawn_copy`) and the file route (`served_to_no_one`) read such a
  twin as refused; the predicate's `_withdrawn_twin`, approve's twin check and
  `_library_says` read `status == "withdrawn"` alone, as M1's build reads it, so they do
  not. Another industry's active entry of those bytes is then counted and filed from the
  library, a held one is approved to `200` active, and a stale one is never revived. A
  withdrawal since round five refuses the bytes everywhere: every other entry of them is
  withdrawn too, and a stale or superseded one has its bytes recorded on the wall. So the
  shape needs a withdrawal written before round five and later retired.
- **The file route and `bytes_refused` disagree with the predicate over an unrecorded
  withdrawn twin** (V6-3, LOW, latent, reviewer-only, legacy data only). An active or held
  entry whose bytes are withdrawn under a twin, with no wall record, behaves as any entry:
  the file route serves it (`200`), `bytes_refused` is false and `has_file` true, while
  the predicate files it nowhere and the twin's own route answers `410` "Withdrawn". A
  reviewer then sees Approve, Reject and "Open the held copy" on the held row, opens it,
  and approve answers `409` naming the withdrawal ("these bytes were withdrawn from the
  library as '…' (the cement industry's entry) because a paywall covered them…"). It
  reaches only a reviewer, on the legacy shape of V6-2.
- **The later edition is read without its scope** (V6-4, LOW fail-closed, already on the
  tenth and eleventh rounds' trees). `_library_says` and `supersede_on_approval` take any
  active edition of the same stem from the same publisher as the later one, whatever
  markets it covers. So a 2026 edition scoped to Saudi Arabia alone, filed into no UAE
  case, makes a UAE case's free 2025 find skip as `superseded`, and supersedes a revived
  2024 global edition, and the UAE case files nothing. A publisher whose editions name
  different markets from year to year reaches it. This is long-standing supersession, not
  round twelve's; a ruling on supersession that reads the edition's scope is a follow-up.
- **On an outage the library is held to the setting, not the rule.** While the master
  cannot be read, what a lookup files from the library is checked against
  `retrieval_industry_max_age_years`, so a published rule shorter than the setting is not
  applied on that lookup: under a 1-year rule and the 2-year default, a 2025 report is
  still filed on 4 January 2027. The ruling accepts this; the lookup's note says the
  reports it filed went unchecked against the rule. A published rule row that cannot be
  parsed is the same outage (U5), and so are a `200` whose body is not a list of rows (Z1)
  and a list holding a row that is no rule (M2),
  so under a malformed 1-year row and the 2-year setting a 2024 report is still filed in
  2026; the second review's probe of that shape passes
  for this reason. The third review read that probe as unable, as written, to tell an
  outage from "no rule", and its three rewrites, which can, fail on the tree after U5. No
  ruling has read a malformed row more strictly than an outage.
- **A lapsed wall does not keep a revived entry stale by its address.** A stored wall
  past its window covers nothing by its addresses, titles or years, so a stale entry that
  such a record names by address alone, with no bytes recorded, is revived once the
  record runs out (a wall met for a stale entry before H1 left exactly such a record);
  approve behaves the same. The bytes a record holds are refused whatever its age, by
  revival, the lookup and approve alike (X1). The review rated this informational, and
  the second review found it reachable only through planted data, because a wall met for
  an entry today, at any status, withdraws it and records its bytes for good (H1), as
  does one met for a download of its bytes refused once read (U1), and a download of
  them refused under an earlier lookup's wall withdraws every entry of them (X1). The
  integrator keeps it as a residual; the round-eight probe of it still passes, as it did.
- **A stale licensed copy the rule still finds expired waits for the startup sweep.**
  Revival reads only the entries the rule finds valid, so a stale purchaser's copy the
  rule leaves expired is withdrawn by the next service start, or by a wall a lookup meets
  for it, not by the next read.
- **Some stale entries are read again on every read.** While the rule finds an entry
  valid but a wall, a reviewer's rejection, or an approval beside a doubt elsewhere keeps
  it stale, its bytes are read again on every industry lookup and every library list.
