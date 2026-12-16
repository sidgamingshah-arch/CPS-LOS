# ADR-0050 — A Financial Analysis is set beside its signed portfolio peers, by the platform

**Status:** accepted · **Date:** 2026-11-16
**Amended by:** ADR-0052 (D-24): the industry is called the Sub-industry and the sector the Industry; a case filed at the Industry level is compared within its Industry.
**Decisions:** D-20 (`.rearchitecture/DECISIONS.md`). D-6 to D-9 hold here as everywhere: tests run
offline with invented names, a bad value is refused when it is written, new audit actions join an
existing family, and a recorded error carries codes only.
**Builds on:** ADR-0005 (genai stays the only way to a model), ADR-0018 (a section's shape is
checked by a parser), ADR-0024 (an accepted revision is verified), ADR-0045 (the run's audit record
is checked), ADR-0048 (frozen on the run when it is created), ADR-0049 (what a memo call is sent).

## Context

A memo had no peer comparison. The owner asked:

> "Basis past CAMs generated can we get peer table and some commentry generated ?"

and, given seven questions, answered: "Named / All / Ok with reco / Minimum 3 / Ok / I need it
without changing the template incorporated in one of the sections / Only portfolio to start with".
In order, that is:

1. Peers are named: other borrowers' names and figures may appear in a memo.
2. Everyone who can read the memo sees them. An analyst's own-case scoping does not apply.
3. Signed memos only; each borrower's latest signed memo; its latest audited year, within 24 months.
4. At least 3 peers; the sector when the industry has fewer.
5. Audited figures only: no interim, forecast or covenant figures.
6. No template change: the table and its commentary sit inside an existing section.
7. Portfolio peers only: no industry-report or published figures.

## Decision

### 1. Where it sits

At the end of each obligor's block of the Financial Analysis (`p2_financial_analysis`). It is the
one section that has the obligor's audited ratios in front of it, it is drafted per obligor, and
its prompt already asks for working capital "relative to sector peers". Business Assessment has no
financial documents and its hint says "no tables"; Key Risks says "No tables".

The section's contract allows exactly one table per obligor and redrafts on any other count
(`structure.verify`). So the comparison is not asked of the drafting call. The platform appends it
after every check and revision of the block (`orchestration/worker.py` `_with_peers`), and `structure.verify` leaves
out any table whose first header cell is `Portfolio peer` (`structure.PEER_TABLE_HEAD`). The
template, its sections, their order, `depends_on`, the section prompt and its checks are unchanged.

### 2. Reading signed memos (output service)

A memo is read once, when it is signed: after the commit, on a thread, so a slow lookup never makes
the person signing wait (`output/main.py` `_capture_after_signing`; tests read it inline). Memos signed before
this existed, and reads that failed, are read before orchestration's request is answered: up to 25
a time, newest signed first (`output/peers.py` `BACKFILL_BATCH`, `pending`).

The read takes the signed text of the memo's Financial Analysis, splits it into obligor blocks by
their `### name` headings (one block, the memo's borrower, when there are none), and from each
block reads the first table whose first header cell is a currency and a unit (`USD'M`, `AED'000`,
`(SAR mn)`; `cam.common.peers.read_section`, `amount_head`):

- the column: the right-most one headed `Audited` with a financial year, and none of unaudited,
  interim, forecast, projected, budget, annualised, estimate, pro forma, management or latest; a
  split year (`FY2023/24`) is the year it ends in;
- the figures by row label: revenue, EBITDA (margin = EBITDA ÷ revenue), gross and net leverage,
  interest cover, debt service cover, gearing (a `%` read as a multiple) and working capital days.
  A row is the template's label or a name banks commonly give it (`Total revenue`, `Net debt /
  EBITDA`, `Interest coverage ratio`, `Cash conversion cycle`); an indented sub-row is never a main
  row. Amounts in thousands or billions are scaled to millions; the currency is kept;
- the month the financial year ends: from the column header (`FY Mar-24`, `31.03.2024`), else a
  sentence of the block (`year ended 31 March 2024`), else the month most of the periods of the
  facts extracted for the block give for that year (`output/resolver.py` `fetch_section_periods`).
  Where none says, December, recorded as `assumed`;
- the party's kind, industry (the party's, else the transaction's) and customer identifier from
  the case, and the industry's sector from master-config as it is when the memo is read.

One row per obligor goes to `peer_figures`, and one record per memo to `peer_captures`: `captured`,
`skipped` with its reason (final: a signed memo does not change), or `failed` when a lookup failed
(read again, at most 5 times, `output/peers.py` `MAX_ATTEMPTS`). Memos are read whether the switch (§6) is on or
off, so turning it on finds the portfolio already read. The retention sweep removes a memo's rows
and record with it.

A memo already read is not read again. Two requests that read one memo at once both get as far
as recording it; the store's key on the memo refuses the second record, and its rows with it
(`output/peers.py` `_commit`, `already_read`).

Orchestration asks through one service-only route, `POST /api/cams/peer-candidates`
`{industry_code, sector_code, industry_codes}`: the rows of each borrower's latest signed memo in
the industry or the sector. Given `industry_codes`, the industries the sector holds now, rows are
found by those, so a change to the industry-to-sector mapping moves memos read before it. "Latest"
is over all the borrower's rows, so a borrower whose newest memo sits in another industry is not a
peer here on the strength of an old one.

### 3. Choosing the peers (orchestration, when the run is created)

Only when the run's settings have `peer_benchmark_enabled` true (`orchestration/main.py`
`_peer_set`). For each
subject of the Financial Analysis (its obligors, or the providers when repayment rests on them),
the published industries once (the sector each is in now), one request per industry and sector,
then `cam.common.peers.peer_group`:

- out: this transaction's memos, and any row that is the same borrower as a party of this
  transaction (`same_borrower`). The bank's customer identifier decides where both carry one;
  where either lacks one, the names do, compared case-folded, `&` as `and`, punctuation and a
  trailing legal form (LLC, PJSC, Ltd …) removed;
- each borrower's latest signed memo, borrowers grouped the same way, and only if its audited year
  ended within 24 months of the run's date, on the last day of the month the year ends in;
- the industry when it has at least 3 borrowers left, else the sector, else none.

The set is frozen on the run (`resolution["peers"]`), so a retried, reconciled or regenerated block
is compared with the same peers. When the output service cannot be read, the run goes on and the set
says `unavailable`. One audit event, `run.peers_selected`, names the memos each subject's peers
came from: counts and memo ids, no names or figures.

### 4. The block (worker)

`**Portfolio Peer Comparison** — ` then one paragraph saying against whom (industry or sector,
and why the sector), the window and the as-of date, then the table, then the commentary:

- the obligor's row (`<name> (this memo)`), read from its own drafted block with the same reader;
- up to 8 peers nearest to it in revenue (by the ratio of revenues), else newest signed first;
- `Peer median (number of peers)`: each measure's median over the listed peers, shown only where
  at least 3 of them have it.

The commentary is one model call through genai's `generate`, with a fixed instruction
(`COMMENTARY_PROMPT`) and one source: the intro, the table, and where the obligor sits against each
median with the measure's direction ("lower is stronger"). It stands only when the reply is not the
offline stand-in's, genai traces every figure in it to that source (`untraceable_numbers` empty),
it is prose (no heading, table or list line) and at most 1,500 characters, and every comparison it
makes is true of the table (`cam.common.peers.claims_check`, below). Otherwise the platform writes
it: where the obligor is stronger and weaker than the median, the widest gaps, its scale, and what
was not compared. The trace records why a reply was set aside (`refused`).

The claim check splits each sentence where it turns and at its commas and `and`s, and holds each
part that names a measure and a comparing word to the table: `stronger` or `weaker` by whether the
measure is better high or low, `above` or `below` by the figures, `in line` to within a tenth of the
median, against the peer median or the peer the part names. It reads the common kin of those
words (`exceeds`, `falls short of`, `compares favourably`). What it cannot hold to the table it
refuses: a measure set against the peers in words it does not read (figures merely set side by
side, `against` or `compared with`, make no claim), a negation, a word of degree, change over
time, rank, a comparing word with no measure, a figure set beside a measure it is not the figure
of. The prompt asks for sentences of the form the
check reads. The platform's own sentences pass the same check.

The FY cell says `FY24 (Mar)` where a source stated a year ending in another month. A peer whose
table is in another currency keeps its ratios and loses its revenue, and the intro says how many
do, and for how many listed peers the year-end was assumed.

When the peers could not be read, when fewer than 3 were found, when the obligor has no industry,
or when its own table gives no audited year, the block ends with one line saying so instead. A
fault in building the comparison leaves the block as drafted; the section completes and the trace
says the comparison failed, by error type.

### 5. What else reads the section

- **The memo-level reconcile** reads each Financial Analysis without its comparison: other
  borrowers' figures are not this memo's, and the comparison is not the drafter's to reconcile. A
  re-draft is compared with the previous text without its comparison, and a changed draft gets a
  fresh one (`cam.common.peers.without_blocks`, which removes every comparison of a joined
  section).
- **The figure checks at accept and at sign-off** (`output/verify.py` `verify_revision`, `sweep_memo`) trace a
  section's figures without its comparisons. Counted, every peer figure would read as typed by an
  analyst, and the sign-off amendment of the gaps annexure would say so. The comparisons are held
  to the comparison the platform wrote instead: at accept, `peer_figures_changed` names figures a
  proposal's comparisons print that the text it revises does not; at sign-off, against the latest
  generated or regenerated version, `peer_changed` names figures changed by hand and `peer_stale`
  names a comparison whose obligor row no longer matches the obligor's own table above it. Both are
  shown before signing and written into the annexure amendment. Neither blocks.
- **The run's agent count** leaves out the `peers` step, which calls no model, as it leaves out
  the knowledge step; the commentary call, `peers:commentary`, is counted. Both steps carry
  `trigger: "reconcile"` when a reconcile re-draft wrote them.

### 6. The switch

`peer_benchmark_enabled` in master-config's settings: a strict bool, default true, on the
Settings tab under "Portfolio peer comparison". It is on by the owner's decision (D-22); a
business admin turns it off when memos must not print other borrowers' names and signed figures,
and back on, and each change is recorded as `settings.updated`. A settings row saved while the
default was false keeps its value: a deployment whose Settings tab was saved then has it off
until it is ticked. A run uses the setting it was created with; a run's settings that do not
say true (a template resolved before the switch existed) read as off. The minimum of 3 peers, the
24-month window and the 8 listed peers are fixed in `cam.common.peers`.

### 7. Audit

- `cam.peers_captured` (output, memo family): `{status, reason, rows, skipped: [reason]}`.
- `run.peers_selected` (orchestration, run family): `{unavailable, as_of, subjects: [{subject_id,
  level, industry_code, sector_code, candidates, cam_ids}]}`.
- `case.party_updated` (document, case family): `{party, kind, customer_ref: {from, to}}`, when a
  party's customer identifier is set or cleared after intake (`PATCH
  /api/cases/{id}/parties/{party_id}`). The identifier given at intake is in `case.created`'s
  detail (`party_refs`).

## Consequences

- A memo's Financial Analysis can name other borrowers and print their signed figures. Anyone who
  can read the memo can read them, by the owner's decision.
- A borrower's figures are as its latest memo was signed, edits included. A later signed memo
  replaces them as its peer row; an unsigned draft is never read.
- Run creation makes one more request when the switch is on, which it is by default. The first
  requests after turning it on also read up to 25 earlier memos each.
- The bank's prompts, checks and template are untouched; the platform owns the block.

## Closed after review

The first build left seven items open. Each is closed in code and tests
(`tests/test_peers_closed.py`, `tests/test_peers_closed_services.py`,
`frontend/tests/peers.test.tsx`).

- **The commentary's claims are checked, not only its figures** (was MEDIUM). A sentence that quotes
  the table right but calls a weaker figure stronger is refused (`claim_contradicts_table`), and the
  platform's sentences stand. See §4.
- **An edit inside the comparison is traced** (was LOW). At accept and at sign-off, see §5. The
  SPA shows "Peer comparison changed" on a proposal and the two findings before signing.
- **Borrowers are told apart by the bank's customer identifier** (was LOW). A party may carry one
  from intake (`party_refs`), when added, or later (`PATCH /api/cases/{id}/parties/{party_id}`); the
  peer row records it. Where a row has none, the name decides, with a trailing legal form removed.
- **The year-end is read, not assumed** (was LOW), wherever the column, the block or the facts
  behind it say it. See §2.
- **Other tables are read** (was LOW): any currency and unit in the first header cell, common row
  names, sub-rows ignored, split years. See §2.
- **Sector as now** (residual). Rows are found by the industries the sector holds when the run
  starts, and each row is shown under its industry's sector as it is then.
- **Two runs at once** (residual). The second read of one memo gives way to the first; no second
  record and no duplicate rows.

## Residuals

- **The claim check refuses what it cannot read.** A true sentence in a form it does not read (a
  comparison carried by a verb it does not know, or the peer median stated on its own) is set
  aside, and the platform's sentences stand. That costs the model's wording, not a wrong claim.
  A clause that both sets figures side by side (`against`) and compares them with a verb the check
  does not know is not held to the table.
- **The customer identifier is optional.** Where a party or a stored row has none, names decide as
  before. Memos read before this change carry no identifier, a December year-end recorded as
  assumed, and USD; they are not read again.
- **A year-end no source states is still December**, and the intro says for how many peers.
- **A hand edit is reported, not refused.** The signer sees it and the annexure records it.
- **With no industries published**, rows are found by the sector recorded when each memo was read,
  as before.

## Tests

`tests/test_peers_pure.py` (the reader, the choice, the table, the commentary checks, the strip),
`tests/test_peers_output.py` (reading at sign-off and later, the route, retention, the figure
checks at sign-off), `tests/test_peers_orchestration.py` (the switch, the frozen set, the block, the
commentary kept or replaced, the reconcile, two obligors, the gateway accepting the request, a fault
in the comparison), `tests/test_peers_closed.py` and `tests/test_peers_closed_services.py` (the
items closed after review), `frontend/tests/peers.test.tsx` (the switch on the Settings tab, the
agent count, the audit filter, the customer ID on a party, the peer findings at review and
sign-off). Every name in them is invented.
