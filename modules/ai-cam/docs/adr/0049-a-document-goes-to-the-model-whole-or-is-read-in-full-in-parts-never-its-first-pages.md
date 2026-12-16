# ADR-0049 — A document goes to the model whole, or is read in full in parts; never its first pages

**Status:** accepted · **Date:** 2026-11-11 · **Amended:** 2026-11-11, fix round 2 (below)
**Amended by:** ADR-0051 (D-23): on a model that reports its window, a run's document text per call is that window less 48,000 tokens and the knowledge-base block, so reading in parts happens only beyond it; the setting is the figure for a model that reports none (20,000 to 10,000,000). A reading call's reply runs to the model's own maximum (`CAM_READING_MAX_OUTPUT_TOKENS` is gone), so a part's sections go in fewer calls.
**Decisions:** D-19 (`.rearchitecture/DECISIONS.md`). D-6 to D-9 hold here as everywhere: tests run
offline, a bad value is refused when it is written, new audit actions join an existing family, and
a recorded error carries codes only.
**Builds on:** ADR-0005 (genai stays the only way to a model), ADR-0026 (external material is never
evidence), ADR-0034 (an unreadable document is not a document), ADR-0038 (a locator claims no
precision the evidence lacks), ADR-0043 (one retry point and one deadline), ADR-0044 (a running job
renews its lease), ADR-0045 (the run's audit record is checked), ADR-0046 (one table of limits),
ADR-0048 (the knowledge block goes first in every memo call).
**Replaces:** the retrieval design of `architecture.md` §7 before this build, and every cut of a
document or a section's output to its first 30,000 characters.

## Context

Before this build (commit `e728598`), a memo call saw at most the first 30,000 characters of each
document: genai's document wrapper cut every document there (`assembly.MAX_DOC_CHARS`). A section
that used another section's output saw its first 30,000 characters (`worker._DEP_CONTENT_CAP`).
Retrieval was optional and off by default. With it on, a section got the 6 passages of each document
that matched best (`rag_top_k`), and a document the index did not hold fell back to its first
30,000 characters. A spreadsheet kept 200 rows a sheet. A PDF with some scanned pages was read from
its text layer only: OCR ran only when no page had text. A 300-page annual report is about 900,000
characters, so a section drafted from one read about its first 10 pages.

The owner wrote, in two messages:

> "Needl.ai uses a modified lexical search, should we even use a RAG ? Also i want LLm to be passed
> all documents or maybe most releavnt never the first 10 pages or 30,000 characters"

and, after the first plan (send a document whole when it fits, otherwise only its most relevant
passages):

> "Whole document reading has to be there"

and, on 10 November 2026, while the build was specified:

> "While we do this let us also keep in mind the caching aspect which is bound to be helpful"

The evidence the plan rested on is the checked rows of the research note behind it (A4 below: rows a
checker confirmed or corrected; search summaries are not cited). The ones that shaped this decision:

- With a whole filing in the prompt, two long-context models scored 76% and 79% on FinanceBench,
  against 85% when given only the evidence pages. One vector store shared by all 360 filings gave
  19%. The benchmark itself cut filings that did not fit to their first 95,000 to 100,000 tokens
  (arXiv 2311.11944).
- Over 13,628 questions, whole long context beat the best retrieval set-up, 56.3% against 49.0%;
  about 10% of questions were answered only by retrieval (arXiv 2501.01880). Another study of 2,326
  cases found no universal winner; on annual reports at 128,000 tokens retrieval led for four of
  six models (arXiv 2502.09977).
- In a test of 20 models, the strongest hosted models held up to about 100,000 tokens of context.
  Most open models were effective only to about 16,000 to 32,000 tokens (arXiv 2411.03538).
- The right section of a filing beat the ten best retrieved passages by a wide margin: 66.48
  against 33.89 on one model (arXiv 2504.15800); 72.3 against 41.3 on text-and-table data
  (arXiv 2506.12071).
- A fact in the middle of a long context is found less often than one at its start or end
  (arXiv 2307.03172). Putting a whole filing before the question raised accuracy on FinanceBench,
  and the vendors' prompting guides advise long documents above the question.
- BM25 is a strong baseline that many dense retrievers fail to beat outside their own domain
  (arXiv 2104.08663). On 23,088 financial text-and-table questions, BM25 beat a large embedding
  model (recall at 5: 0.644 against 0.587), and fusing the two did better (0.695)
  (arXiv 2604.01733).

## Decision

### 1 — The rule, the defaults and where the build departs from them

The owner's rule (R1 to R5) is not open to change:

- **R1.** No borrower document reaches a model call that drafts, extracts facts for, checks or
  revises memo text cut to its opening part.
- **R2.** A section's documents go to the model whole when they fit the call's document budget.
- **R3.** A document that does not fit is still read whole by the model: a reading pass reads it
  once per run, part by part, and takes from every part, with short exact quotes and page numbers,
  the facts each section that uses it needs. Each section then gets its facts from the whole
  document, plus the most relevant passages chosen from the whole document. No page goes unread,
  and a document's opening pages are never the default choice.
- **R4.** Nothing falls back to the opening slice: not a retrieval outage, not an unindexed
  document, not a provider error. A prompt the provider rejects as too long is retried with smaller
  parts. A part that still cannot be read is named, with its pages, in the section's sources, the
  run trace and the memo's gap trailer.
- **R5.** The memo's sources and the run trace say, for each document, whether it went whole or was
  read in parts, how many facts it gave the section, and which passages were sent.

The lead's defaults (L1 to L11) and addendum (A1 to A7) are each a setting or a small switch the
owner can reverse: one budget setting, 200,000 characters, snapshotted per run (L1); a built-in
lexical ranking with no index (L2); water-filling of the budget (L3); a query made from the
section's subject (L4); the reading pass as run jobs (L5); the reading's facts added to the
section's own (L6); the chat under the same rule (L7); Word tables in place, every spreadsheet row up
to a cap, scanned pages by OCR page by page (L8); classification may read the start (L9); three
builders with disjoint files (L11). A1: the reading call also scores the part's pages for each
section. A2: a hybrid ranking when a real embedding model is set up. A3: the budget's help text. A4:
follow-ups. A5: the mock embedder never ranks. A6: prompt caching, which overrides the caching part
of L10; the lead amended A6(a) and A6(d) in fix round 2 (§8, and *Fix round 2* below). A7: reuse
of a reading across runs.

Four defaults did not work as worded in this code, and the nearest default that does was built:

| Default | What the code showed | What was built |
|---|---|---|
| L5: one call per part reads every section | A reading reply is about 90 tokens a fact. The output cap is at most 8,192 tokens, and a call has 150 s. Ten sections at 12 facts each do not fit one reply | One call reads up to `sections_per_call` sections of a part (5 at the defaults). A section with more facts gets follow-up calls of its own (§3) |
| L6: a figure in the document's full text counts as traced | Counting the whole text of a document not read in full clears figures from pages no model read | A figure counts as traced when it is in a fact's quote, in the text sent, or in a stretch the reading pass read (`source_numbers`) |
| L3: the reading's facts count against the budget first | Taking facts off the budget first sends a document as passages even when every document fits, which breaks R2 | When everything fits, everything goes whole and no reading facts are added. Facts count first only when something does not fit |
| L1's help text | A3 amends it | The A3 wording, on the Settings tab and in `.env.example` |

### 2 — Whole when it fits

`cam.common.grounding.plan_call` (`cam-platform/src/cam/common/grounding.py:999`) decides what one
call is sent. Its items are the section's documents, its external material, its risk acceptance
parameters and the outputs of the sections it depends on. When their lengths add up to no more than
the budget, every item goes whole and nothing else is done: no ranking, no reading, no facts. When
they do not fit:

1. The reading facts of the documents that do not fit their share come first, deduplicated and held
   to "Facts per model call" and to half the budget.
2. The risk acceptance parameters go whole when they fit what is left.
3. The rest of the budget is water-filled over the other items (`water_fill`,
   `grounding.py:876`): an item shorter than an even share goes whole; the rest is shared evenly
   by the longer ones.
4. A longer item is sent as its passages most relevant to the section (§4). What an item sent as
   passages leaves of its share is passed on once to the items still cut.

The budget is the run's "Document text per model call" (§5). The same plan serves the
fact-extraction call, the drafting call, its revisions and re-drafts, the chat and the memo-level
calls (§11). The checks are sent no documents (§8).

### 3 — The reading pass

A document longer than its share for a section is read in full before that section is drafted.

**When.** When the run is created, `_plan_run_readings`
(`cam-platform/src/cam/services/orchestration/main.py:1159`) compares each drafted section's
documents, by the lengths the case listing gives, with the budget (`reading_needs`,
`grounding.py:1142`). A document longer than its water-filled share for at least one section gets
one **reading set**, made for every section that maps it; only the sections that need it wait for
it. A document the listing gives no length for, or one pushed out of its share only by the facts, is
planned when its section is claimed. A section whose budget was halved (§6), a regeneration and an
analyst's retry plan their own readings too, and a retry or regeneration reads again the parts whose
gaps a later reading may clear (`part_failed`, `unparsed`, `call_limit`, `document_unavailable`),
once.

**The jobs.** A set is one job per part (`create_reading_set`,
`cam-platform/src/cam/services/orchestration/worker.py:3750`): `kind: "reading"`, section code
`_reading`, claimed before any section. A reading job is queued, claimed, leased, heartbeated,
fenced and retried like a section job (ADR-0044). It never settles a run and is not a memo section.
A section that needs a reading goes back to the queue with `waits_for` set, and is claimable again
once every job it names is settled; it waits at most 3 times (`MAX_READING_WAITS`), then drafts
with what it has and names what was not read. The section of a cancelled run does not wait.

**The parts.** A document of L characters is read in `ceil(L / (0.9 × (P − 2,000)))` parts of the
part size P, the run's budget, with 2,000 characters of overlap (`part_count`, `grounding.py:1162`).
A cut moves back, by at most a tenth of a part, to a page start, else a paragraph or line break or
a sentence end, so no fact is split. The part size is never below 20,000 characters.

**One call.** `POST /api/genai/read-part` reads one part for a group of sections. The request
carries the part's text with a `[page N]` or `[passage N]` marker where each page or passage starts,
each section's code, name and focus (its query words), and whether a provider that caches should
keep the part (`cache_part`, §8). The model takes, for each section, at most "Facts per section
from each part" facts (12), each with an item, a value, a unit, a period and a quote of at most 160
characters copied from the part, and scores at most 20 of the part's pages from 0 to 1 (A1). genai keeps a fact only when the part holds its quote, and sets its page from where
the quote sits, never from the model's own number (`read_part_reply`,
`cam-platform/src/cam/services/genai/agents.py:1176`). A group holds as many sections as a reply
can carry: `floor(0.8 × cap / (facts × 90 + 200))`, 5 at an output cap of 8,192 tokens and 12
facts. A document used by ten sections takes two calls a part.

**More facts, timeouts, bad replies.** A section that has more facts than it was given (`more`)
gets a follow-up call of its own on the part, which asks for up to 70 facts at the default cap; if
it still has more, it is asked again on each half of the part, and what does not fit then is a gap
(`more_than_limit`). Follow-ups wait until every group's first call is made, so the call cap (3
calls per group per piece, plus 6) only ever cuts follow-ups. A group whose reply times out or
cannot be read is split into halves of its sections; one section that times out is asked again on
halves of the part. What fails again is a gap with its reason. A reading call may use the whole call
deadline in one attempt, so a long reply is not cut while time is left.

**Gaps.** Every stretch not read is kept as a gap with its reason, its pages and, for the reading
jobs, the words the server renders for it (`REASON_WORDS`, `grounding.py:698`). A job whose calls
fail after every claim it is allowed settles `failed` with the facts it had and a gap for the rest.
The reading job keeps ids, ranges, pages, facts, page scores and reasons; never the part's text.

### 4 — How passages are chosen

A document too long for its share is sent as passages chosen from its whole length
(`_passage_plan` and `choose`, `grounding.py:474`):

- **Units.** A PDF's or a workbook's pages, from its page map (a page longer than 6,000 characters
  is split into windows). A document with no pages is cut into windows of about 2,400 characters at
  paragraph breaks, never longer than 4,000.
- **The query.** The section's subject: its title (weight 3), its KPI and metric names, table rows
  and headings (2), the party's name (1) and the content words of its prompt (1). Never the prompt's
  instruction wording, the template wording every prompt repeats, placeholders or bare numbers
  (`section_query`, `grounding.py:178`). At most 40 words.
- **The built-in ranking.** BM25 with IDF, computed on the fly over the document's own units, with
  no index and no embedding model, offline. A page that looks like a contents or index page scores a
  tenth of its BM25 score.
- **Order.** First the pages the section's facts cite, then the pages the reading scored for the
  section (A1), then the rest by the ranking.
- **The hybrid ranking (A2).** When the stored passage ranking is "Built-in plus embedding" and an
  OpenAI-compatible or Azure embedding model is set up, the BM25 and embedding rankings of an indexed
  document are merged by reciprocal rank fusion (k = 60). The mock embedder is a test stand-in and
  never ranks a real document (A5). With no embedding model, or for a document the index does not
  hold, the built-in ranking is used and the trace says so. It never falls back to the opening
  slice.
- **Filling the share.** The best units are taken first, a tie going to the unit in spread order,
  so the opening pages never win one; then, while room is left, unscored units spread across the
  document; then the best unit not taken, cut at a paragraph break to fill what is left. Each
  passage's header and the blank line before it count against the share. When no unit fits the
  share, one window is cut from the best unit, or from the middle of the document when none scores.

### 5 — The budget, and how to size it

"Document text per model call" (`grounding_budget_chars`) is a business admin's setting on Masters >
Settings > Long documents: 200,000 characters by default, 20,000 to 2,000,000, snapshotted on each
run and held to the table of limits there (ADR-0046). At about 4 characters a token it is 55,000 to
80,000 tokens with tables and figures, which leaves room for the knowledge block, the prompts and the
answer in a 128,000-token window. The same number is the size of the reading pass's parts.

The help text says, as A3 asks: size it to the model in use, not to its advertised window. In
published tests strong hosted models held up to about 100,000 tokens, while many open models run on
the bank's own servers were effective only to 16,000 to 32,000 tokens; for those, 60,000 to 100,000
characters may suit. Whatever the number, the reading pass reads every page: a smaller number means
more reading calls, a larger one longer prompts.

Two more settings: "Facts per model call" (`grounding_max_facts`, 120, 20 to 1,000), the most facts
one call is given, and "Facts per section from each part" (`reading_facts_per_section`, 12, 5 to
80). What a cap leaves out is counted in the trace. `CAM_READING_MAX_OUTPUT_TOKENS` (8,192, 64 to
8,192) is the output cap of one reading call: a provider slower than about 45 tokens a second may
not finish 8,192 tokens inside the 150 s call deadline, and should use 4,096; groups get smaller and
calls more numerous. `CAM_GROUNDING_BUDGET_CHARS` (200,000) is read only by the chat when
orchestration does not answer.

### 6 — A prompt that is too long

A provider's "too long" is a 413, or a 400 whose error code or message says the prompt is over the
context window; the words are matched and never kept (`reliability.too_long`,
`cam-platform/src/cam/services/genai/reliability.py:254`). It is never retried as it was: genai
answers `413 prompt_too_long`, and its details carry `chars_sent`, the length of the system and
user turns genai built (`_read_in_full`, `cam-platform/src/cam/services/genai/main.py:154`,
FX2H-3). A server that silently keeps only its window is caught by a second test on the drafting,
fact-extraction, chat and reading calls: a prompt of at least 16,000 characters for which the
provider counted fewer than one token for every 8 characters was not read in full, and genai
answers `413 prompt_truncated` (`_require_read_in_full`, `:129`). Its details carry `chars_sent`,
the tokens the provider counted and, when it reported them, the output tokens it billed; the
worker adds those to the step, the job and the run (RC-VB7-RES). A count the provider did not
report is never tested.

The worker measures a refused prompt by `chars_sent`. A genai older than this round sends none,
and then the worker adds up the fields it sent, genai's fixed reading words for a reading call
(`READING_FIXED_CHARS`, 1,734) and the knowledge block's preamble and fence when a block was sent
(`KNOWLEDGE_WRAP_CHARS`, 566; `_prompt_chars`,
`cam-platform/src/cam/services/orchestration/worker.py:2251`). The reading pass and the section's
error use this one measure, so one run gives one cause (FX2H-3).

- **Drafting and fact extraction.** The job's budget is halved, at most three times, and the section
  is planned again: documents that no longer fit are read in parts at the smaller size, and the
  section waits for them. The calls already made are kept in its trace, with a `prompt_rejected`
  step. A rejection after the third halving fails the section, with words that name the budget, the
  knowledge block's size and the facts, and say which setting to lower (`_too_long_error`,
  `worker.py:2292`); "Facts per model call" is named only when the refused call carried facts.
  When the knowledge block is more than half of the refused prompt, no setting can help: the words
  name the guides and their size and say that an admin should shorten them in the knowledge base
  (SEAM-4). A section keeps halving as before even when a reading of the run found the block too
  long, since a section's prompt can still fit at a smaller budget where a reading call's could not.
- **The reading pass.** A part the provider rejects is split in halves while it is longer than
  8,000 characters, at most three times, at any budget. What still cannot be read is a gap: "it is
  too long for the model" (or "... even when split"). When a piece is still refused at its
  smallest size and the knowledge block is more than half of that prompt, no smaller piece can fit,
  so the job stops at once: every stretch left is a gap with reason `knowledge_too_long`, whose
  words name the guides and their size and say that an admin should shorten them in the knowledge
  base. Another reading job of the run that finds a gap for a block of the same size makes no call
  (SEAM-4). A large block that is not most of the prompt splits as before.
- **The checks** carry no documents block (§8), so a check is no longer refused for the documents
  a drafting call fitted close to the limit (RC-N1).
- **The chat** plans again at half the budget once, then answers with the error.
- **The prompt sandbox** sends the pasted sample whole, and a rejection reads "The sample text is
  longer than the model accepts. Shorten it and test again."

### 7 — Provenance

Every document a section was drafted from is in its `sources`, with `read` (`whole`, `parts`,
`passages` or `none`), its length and pages, the parts and the pages read, the facts it gave the
section, the passages sent with their pages and scores, the ranking used, and `unread`: each stretch
not read, with its pages, reason and words. A reading in parts says "read in full in 6 parts" only
when every part was read and nothing is unread; otherwise "read in 6 parts", then "pages not read:
..." (`reading_status` `complete` or `partial`). One part is "1 part". A file nothing could be read
from is listed with `read: "none"` and its reason, not left out (ADR-0034). A page label stored
before this build, a workbook sheet's title, is read as one plain line of at most 120 characters,
with control and format characters dropped, as the document service now stores it
(`page_entries`, `cam-platform/src/cam/common/grounding.py:241`; RC-VB4-RES).

- **The memo.** The Sources appendix prints one line per document, for example "Annual report —
  FY2025 (contoso-ar-2025.pdf), read in full in 6 parts (pp. 1–300); passages sent: pp. 4–7, 12";
  a document not read in full says so; pages not read are named; a reading reused from earlier runs
  ends with the reuse words of §9 (`_source_line`, `worker.py:440`). The gap trailer gains "Pages
  not read" (section, document, pages, why), "Sections drafted without a section they use", and
  "Risk acceptance sheets read by the rule-based reader".
- **The trace.** The extraction step records the budget, the knowledge block's size, the query
  words, the facts from the reading, the facts sent and left out, and one grounding record per item
  with the same fields as the sources and the line the run page prints. Every step that carries
  facts records how many it sent. Each reading call's step records what it sent as `cache_part`
  (§8).
- **The run.** `GET /api/runs/{id}` lists the reading jobs under `readings` (one row per part:
  pages, status, facts, calls, gaps in the server's words, `reused_from`) and counts the reading
  calls in `usage`. The run page shows them under "Long documents read in full" when every part was
  read with no gap, and under "Long documents read in parts" otherwise; the trace's extraction step
  has "Documents:" lines.
- **The sources panel.** A reading in parts shows a grey "read in full" chip only when the server
  calls it complete and names no page as not read, the rule of the memo's line. Any other reading
  in parts shows an amber "read in parts" chip, and its title and the panel's hint drop "in full"
  (RC-VA08-SPA). The reuse chip says the words of §9.
- **Two shapes named `reused_parts`.** The `run.reading_planned` event's `reused_parts` is the list
  of the set's part numbers copied from an earlier run. A source entry's and a trace record's
  `reused_parts` is a list of `{run_id, parts}`: each earlier run and the parts it gave. They are
  different shapes, and neither is renamed (FX2H-4).
- **The audit trail.** `run.reading_planned`, `run.reading_completed` and `run.reading_failed`
  (run family, ADR-0021), and `run.job_requeued` with `reason: "waiting_for_reading"` when a section
  goes back to wait. The run's audit check (ADR-0045) holds each reading job to one settlement like
  any job.

### 8 — Prompt caching (A6, as amended in fix round 2)

Caching is there to cut cost and time. A call is laid out so that what repeats comes first and a
provider can serve it from its cache; nothing is added to a call only so that it shares a prefix.

- **The calls that need the documents.** Fact extraction, drafting, its revisions and re-drafts,
  retries, regenerations and chat revisions carry, in this order: the knowledge block (ADR-0048);
  one fixed line naming the task (`MEMO_TASK_LINE`,
  `cam-platform/src/cam/services/genai/assembly.py:526`); the section's documents block; then what
  differs by call type: the agent's instructions, the facts and the question. The documents block
  is the file's own documents first, then material from outside the file, each group ended by a
  cache point; whole documents before passages; documents in the section master's document-type
  order, then upload order; the same wrapper and labels byte for byte; nothing in it that changes
  between calls. So these calls of a section share one prefix, and the documents come before the
  question, the order the vendors advise. The extraction call is never shown external material
  (ADR-0026), so it shares the prefix up to the first cache point.
- **The checks** (A6(a) as amended). The materiality check, its recheck and the consistency check
  carry no documents block. They are laid out as at `e728598`, with D-19's fact lines, and with the
  RAC parameters and the context the worker sends: the knowledge block, then the check's
  instructions; the user turn is, for materiality, the section task, the KPI framework, the
  obligor's RAC parameters when they are sent, the facts and the draft, and, for consistency, the
  context when it is sent, the facts, the figures the other sections use and the draft
  (`build_materiality_user` and `build_consistency_user`,
  `cam-platform/src/cam/services/genai/agents.py:202` and `:226`). They share the knowledge
  block's prefix only. The documents had been added to these calls only so that they would share
  the section's prefix: that never made a call cheaper, added about 0.8 million input tokens a memo
  without a cache, slowed each check, and let a check too long for the model fail its section
  (RC-N1).
- **The reading calls** (A6(d), as amended by FX2H-1 and FX2R-1). A reading call carries the
  knowledge block; the fixed reading instructions with the bank's reading rules, the same for every
  reading call of the run (`READING_SYSTEM`, `agents.py:807`); the part with its page or passage
  markers, ended by the cache point when the worker sends `cache_part` true; then the group's list
  of sections with what each covers and how many facts to take; then the one-line reminder of the
  answer format (`build_read_part_user`, `agents.py:929`). Every call on one part, each group's and
  each follow-up, sends the same bytes through the end of the part, so a provider that caches
  serves the part from its cache after the call that wrote it. The long text comes first and the
  question after it, the order the vendors advise for long documents. In the synthetic case 30 of
  the 48 reading calls read their part from the cache.
- **Where a part's cache point goes** (FX2H-1, as amended by FX2R-1). A cache point costs a write,
  1.25 times the input price at the five-minute lifetime, and pays only when a later call reads it.
  The worker sends `cache_part` true only when the call can read the part, or a later call will
  (`_cache_part`, `worker.py:4013`):
  - an earlier call on the same range sent true and was not refused as too long, so it may have
    written the part (a refused prompt writes nothing);
  - another queued task has the same range, so a later call reads what this one writes; or
  - a task is queued on a range that a call was refused on as too long (or read only in part), and
    the halving of that range reaches this range: `split_range` is deterministic, so that task's
    call will be refused and halved the same way.

  Otherwise it sends false, and genai leaves the cut out: no Anthropic marker at the end of the
  part and no point for the offline stand-in cache, so the part is neither written nor read. The
  prompt's bytes are the same either way, so `reading_prompt_version` and the reuse key do not
  depend on it. A range is a part, or a piece of one after halving. So a part that one group reads,
  with or without one follow-up or one retry, is never written; a part that two groups read is
  written by the first call and read by every later one; and a part refused whole and read in
  halves by two groups has the first group's halves written and the second group's halves read.
  Each reading call's trace entry records `cache_part`, so a resumed attempt decides the same way
  from the restored trace; an entry without the key counts as false (Residuals). The one caller of
  `POST /api/genai/read-part` is the worker's reading job, which serves a run's reading pass and the
  readings a chat starts (§12).
- **The fence** (FX2H-7, FX2R-3, FX2T-1, FX2T-2, FX2U-1). A document's text, in a memo call's
  documents block or a reading call's part, goes in a `<document>` fence. `sanitize_doc_text`
  (`assembly.py:160`) writes the "<" of a `<document` or `</document` tag in it as "&lt;" when the
  tag is written in any letter case, with whitespace or invisible characters between its "<", its
  "/" and the word, or with invisible characters between the word's letters. Invisible characters
  are the control and format characters (Unicode categories Cc and Cf) and Unicode's
  default-ignorable code points, but not whitespace: whitespace between the letters makes two
  words, so `</docu ment>` is no tag. So the closing tag at the end of the part is the platform's,
  and so are the section list and the reminder after it. Text without such a tag is returned byte
  for byte, so cached prefixes and the offline digest do not move. Every star in the check is
  possessive, so each "<" costs one pass over the run after it. The same tag rule (`fence_tag`,
  `assembly.py:121`) serves the three other places that fence text: the knowledge block's fence,
  the terms reader's, and `neutralise`, for the knowledge base's edit-notes and merge fences. None
  of them catches a tag written with look-alike characters from another script (Residuals).
- **The layout applies only to a block a provider can cache.** A documents block under 1,024
  tokens (`CACHE_MIN_TOKENS`, `assembly.py:523`) is laid out as it always was, byte for byte, which
  keeps the offline digest unchanged.
- **Anthropic** gets a cache marker on the knowledge block, as before, and one at each cache point
  of the user turn: at most three on a memo call and two on a reading call, within its limit of
  four.
- **OpenAI-compatible and Azure endpoints**, and servers on the bank's own hardware that cache
  prefixes, cache an identical prefix by themselves; the same order serves them, and `cache_part`
  changes nothing for them.
- **Back to back.** A section's calls run one after another in one job, and so do a part's: each
  part has one reading job, which makes each group's first call in order, then the follow-ups, with
  retries and halves taken first. A cache entry can be read only once the response that wrote it has
  started, and provider caches expire after minutes without use.
- **Measured.** Each trace step records `cache_read_tokens` and `cache_write_tokens` where the
  provider reports them (Anthropic's counts; `prompt_tokens_details.cached_tokens` and the counts a
  gateway passes on for OpenAI-compatible endpoints). The run's `usage` sums them and gives
  `cache_share`, the share of its input tokens served from a cache; the run page shows it as
  "Input from cache". The offline provider keeps a stand-in cache that reports, deterministically,
  what a provider would have served when a long prefix repeats, so the figures are tested offline.

### 9 — Reuse of a reading across runs (A7)

A part already read by an earlier run of the same case is not read again when everything it depends
on is the same. The reuse key (`_reuse_key`, `worker.py:3663`) is the sha256 of: the document's text
(its sha256), the part size and the part count, the sections (each one's code, its prompt master's
key and version, and its focus), the reading model (genai's provider and model), the reading
prompt's version, the version of the bank's reading rules, the knowledge block's sha256, the facts
per section and the output cap. Anything different is read again. An earlier part is reused only if
it settled `complete`, with no gap, and answered every section of the new set over the part's whole
range. When genai cannot say which model it calls, nothing is reused. Reuse is on by default;
"Reuse a reading from an earlier run" on Masters > Settings turns it off for the runs that follow.
A reused part makes no call.

**The reading prompt's version** is genai's (`reading_prompt_version` on `GET /api/genai/config`,
which orchestration reads through `resolver.fetch_genai_config`): the first 12 hex digits of the
sha256 of the reading prompt's fixed words and layout, and of the system and user turns built for
one fixed synthetic request, which hold what the code writes between them: the section lines, the
joins, where the cache point falls, and the fence neutraliser's work on text that imitates the fence
(`reading_prompt_version`, `agents.py:876`; FX2H-9). A change to any of them changes the version,
and so forces a fresh reading. In this round it moved from `f9a3113a4dc9` to `af8f9e7932db` (the
part first, A6(d)), `4ad5ef6990f6` (the rendered turns, FX2H-9, and the fence in any case,
FX2H-7), `0a9e6a73b388` (format characters inside a tag, FX2R-3) and `3e11dbe81808` (every
character a reader does not see, FX2T-2). None of the versions between was released. So a reading
stored before this round is read again once, by the first run of its case after the upgrade, and
that reading is reused after it.

**What a reused reading says** (RC-REUSE-LINE). "reused from run <id>" when every part came from
that one run; otherwise one clause per run, "parts 1, 3–4 reused from run <id>" ("part 2 reused
from run <id>" for one part), joined by "; ", with a range written with an en dash, as pages are
(`reuse_words`, `cam-platform/src/cam/common/grounding.py:1430`). The memo's source line, the
section's reading line and the trace line say these words, and the sources panel builds the same
words from `reused_parts` and `parts`. A source stored before `reused_parts` keeps "reused from run
<id>". The part's row on the run page names the run it came from.

**An accepted guide change reads the long documents of the cases that use the guide again**
(SEAM-5, an open point for the owner). The knowledge block's sha256 is in the key. A run's block is
the general guide and the guides of the run's sectors (`knowledge_block`,
`cam-platform/src/cam/services/document/knowledge/service.py:1685`): the sectors of the primary
borrower's industry, of each other party's and of the transaction's (`_knowledge_sectors`,
`cam-platform/src/cam/services/orchestration/main.py:565`). So a case can have more than one
sector: when a party, or the transaction, is in another sector than the borrower, the block holds
both sectors' guides. An accepted change to the general guide, or a hand edit of it, makes the
first later run of every case read each of its long documents again. An accepted change to a
sector's guide, or a hand edit of it, does so only for the cases whose runs use that guide. Unless
an admin names another guide, a memo's analysts' edits are suggested to the guide of the sector of
its case's industry, or to the general guide when the case has no industry or its industry maps to
no sector (ADR-0048 §5b). The runs after that reuse the new reading while the guides stay the same.
In the synthetic case one such reading is 48 calls, about 1.86 million input tokens (about 1.0
million input-token equivalents on a provider that caches, at 0.1 a read), and 24 to 40 minutes
before the annual-report sections draft at the default `worker_concurrency`. The key stays as it is
until the owner decides (Open points; ADR-0048 §5b).

### 10 — What a stored extract holds and records (L8)

- **Word.** Tables stand where they are in the body. Tracked insertions are read; deleted and
  moved-away text, comments and drawing fallbacks are left out. Footnotes, endnotes, and headers and
  footers follow the body under `[footnotes]`, `[endnotes]` and `[headers and footers]`. A nested
  table is written `[a | b ; c | d]` in its cell.
- **Workbooks.** Every row is read to the last one the sheet holds, whatever dimension the file
  declares, up to `CAM_XLSX_MAX_ROWS_PER_SHEET` (50,000, 1,000 to 1,000,000). No more than the cap
  and one row are read from a sheet, for every caller: case intake, the knowledge base (200 rows)
  and the retrieval service's checks (200 rows) (SEAM-1). The rows are written one at a time as they
  are read, so a wide sheet near its cap is never held whole (FX2R-2). A row is padded to the
  declared width, never past the widest row read. A formula cell with no saved value is read as its
  formula, and counted. The formulas are read only from the first kept row that holds a cell with
  no saved value, so a workbook whose kept cells all have values is opened once (FX2H-5;
  `_xlsx`, `cam-platform/src/cam/services/document/extraction.py:327`). A sheet under its cap gives
  the text it always gave, byte for byte. A cut sheet ends with `[sheet T: the file states N rows;
  rows after K were not kept]` when the file states its size and that size is at least the rows
  read, and otherwise with `[sheet T: rows after K were not kept]` (FX2H-6). The cut's `total` is
  the size the file states, or null when it states none or fewer rows than were read; every reader
  of the cut works without it.
- **PDFs.** Each page is read on its own and classed as text, empty, image-like, garbled or failed.
  With OCR on, the pages without usable text are sent to OCR page by page and their text takes the
  page's place, so they can be cited by page (`ocr_pages`,
  `cam-platform/src/cam/services/document/ocr.py:165`). With OCR off, each such page is recorded
  with its reason.
- **Text files** are decoded by their byte-order mark, a UTF-16 pattern, strict UTF-8 or
  Windows-1252, and replaced characters are counted.
- **What every document records.** `text_chars`, `extract_cuts` (each cut at intake),
  `empty_pages` (each page that gave no usable text, with its reason), `extract_sha256` and
  `no_text_reason`. The case listing fills them in once for a document stored before this build,
  from its stored extract. Sources, the trace and the trailer name every cut and empty page.
- **The intake cap** (`CAM_MAX_EXTRACT_CHARS`) is 5,000,000 characters, about 1,500 pages, up from
  2,000,000. It still keeps a file's first characters (§14).
- **The passage index.** The document service indexes an upload only when the stored passage
  ranking is not off: with "Built-in plus embedding" (`rag_mode` `embedding`) it stores the
  passages with their vectors, and the index only picks which pages of a long document are sent in
  full (§4). `CAM_RAG_MODE` is what the document service falls back to when master-config cannot be
  reached. A stored legacy `rag_mode` of `keyword` still indexes the passages' text with no vectors,
  which no run reads (Follow-ups).

### 11 — Memo-level calls and dependency outputs

These go beyond R1 to R5, by this build's own decision. A section's dependency outputs are items of
its plan: whole when they fit their share, otherwise their passages most relevant to the section,
never their first 30,000 characters. The memo-level reconcile and the policy and deviation
assessment send the memo's text whole when it fits the run's budget; otherwise each section whole
within its share and a longer one as its paragraphs most relevant to the call (`_budget_memo_text`,
`worker.py:3309`). The trace records each section sent as passages, and the assessment records the
facts it left out.

### 12 — The chat (L7)

A document attached to a chat message is planned as the memo's calls are, at the run's budget:
whole when it fits; otherwise the facts the run's reading took from every part plus the passages
most relevant to the message. The attachments are labelled and ordered as the run did, whole
documents first, so a chat on a section whose documents went whole shares its cached prefix; on a
section read in parts the passages are chosen for the message, so only the knowledge block is
shared (RC-VA04-RES). A document no reading has covered is sent as its most relevant passages; the
reply says which pages it did not read ("Not read for this answer: pp. 41–300 of
contoso-ar-2025.pdf ...") and a reading of it is started, so the next message has it. The reading
calls a chat starts are the run's reading jobs, under the same `cache_part` rule (§8).

### 13 — Risk acceptance sheets

An uploaded risk acceptance sheet is read by the model at run creation when it fits the budget. A
longer sheet, or one the model could not read in time, is read whole by the rule-based reader, as
before; this is now disclosed: its `rac_documents` entry says `read: "rule_based"` and why
(`too_long`, `timeout` or `outage`), and the gap trailer names it. Whether R3 covers the sheet is an
open point.

### 14 — What still reads only the start of a document, and why

- **Classification** reads the first 6,000 characters of a document (the tagging service and its
  keyword scorer; genai's `CLASSIFY_TEXT_CHARS`). It names the document's type and writes nothing of
  the memo (L9). An analyst confirms or changes the type.
- **Party inference** reads the same 6,000 characters to suggest which party a document belongs
  to. It writes nothing of the memo, and the analyst can change it.
- **The heading map** reads no borrower document: it maps the bank's template headings to its section
  prompts (ADR-0032).
- **The intake cap** keeps the first 5,000,000 characters of a longer file. It is the one leading
  cut left on a borrower document. The cut is recorded, and sources, the trace and the trailer say
  "the file is longer than the text the platform stores (5000000 characters)" every time.
- **The retrieval service's checks of a fetched file** read its first pages to confirm the entity,
  the year, a licence marker and its scope (ADR-0039, ADR-0040). They decide whether a file is filed,
  not what the memo says; a filed document is read like any other.
- **Knowledge-base uploads** keep their caps (2,000,000 characters) and their Word reader. They are
  the bank's guidance, not borrower evidence (ADR-0048), and each upload is read chunk by chunk with
  no part unread.

### 15 — The owner's first question

The built-in ranking is a lexical ranking with IDF, BM25, of the kind the question describes. It
needs no index and no embedding model, and works offline. Embeddings are optional and only ever merged
with it. But the ranking is not what makes every page read: the reading pass is. A document that
fits is sent whole; one that does not is read in full in parts, and the ranking only chooses which
passages go with the facts. How Needl.ai's search works is not public; only search summaries of its
pages were seen, and they are not cited here.

### Where the build departs from its spec

- `readings` is on a run only when the run has reading jobs, so a run that read nothing keeps
  exactly the keys it had (the spec said a run "lists them under readings").
- The Settings save sends 19 keys, not 18: the reuse switch is a field on the tab.
- A risk acceptance sheet's source carries `read` and `reason` only when the rule-based reader read
  it (the spec said `read: model | rule_based`).
- With the real section query, a contents page that names every topic still landed in the top 3 for
  3 of 8 common sections (the spec's 1 of 8 came from a prototype query with an industry word). The
  test asserts what holds: each section's own topic page ranks first for 8 of 8.
- A reading fact's page always comes from where its quote sits; the model's own number is not used
  (a kept quote always has a place in the part). The part is folded once per reply: 101 facts on a
  2,000,000-character part take well under 2 s.
- The reading's follow-ups wait for every group's first call, a part rejected as too long is split
  at any budget while longer than 8,000 characters, and a reading planned after a halving uses parts
  of at least 20,000 characters.
- No room is reserved for facts when readings are planned at run start; a document pushed out of
  its share only by the facts is planned when its section is claimed.
- The check calls were first built with the section's documents block, so that they would share its
  cached prefix (A6 as first written). Fix round 2 took the block out (A6(a) as amended, §8): it
  added document tokens on a provider that does not cache and never made a call cheaper.
- The trace keys of an offline run changed (`test_worker_call_record.py`): the extraction step gains
  `budget_chars`, `facts_from_reading`, `query_words`, `grounding`, `facts_sent` and
  `knowledge_chars`; summarisation, materiality and consistency gain `facts_sent` and
  `knowledge_chars`.
- The default of 12 facts per section from each part is kept, not the reviewer's 40: at 40 a group
  falls to one section, and a document used by 10 sections would take 10 calls a part instead of 2.

### Fix round 2

The second fix round ran on the integrated head (`592e9c7`: whole-document reading merged with the
knowledge base's fourth round and the learning from analysts' edits); its code ends at `02f5598`.
Its rulings are the lead's. Each item was built with a test written first and seen failing on the
code before it, recorded here, or left for the owner. The offline mock digest did not move
(`b045b35de70cd7e3`), and `screen.py`, `common_words.py` and `market_words.py` are byte for byte as
at `592e9c7`.

**The lead's two amendments to A6.**

- **A6(a): the checks carry no documents block** (§8). The documents were added to the materiality
  check, its recheck and the consistency check only so that they would share the section's cached
  prefix, as genai's own comment said. Adding them never made a call cheaper: without a prompt
  cache they added about 0.8 million input tokens a memo in the synthetic case (3.4 million became
  4.2 million); with one they were still billed at the cache-read rate, and they slowed each check.
  They also let a check too long for the model fail the section and the run (RC-N1). The checks
  were built and validated to work from the draft and the facts. Orchestration sends no
  `grounding_docs` to a check; genai's two request models dropped the field, and a key an older
  caller still sends is ignored, as any field these models do not have is. RC-N1 is closed, and its
  probe is kept as a test that a check never carries the documents block. Amended again by FX2V-1
  and FX2H-2 (below), A6(a) reads: laid out as at `e728598`, with D-19's fact lines, and with the
  RAC parameters and the context the worker sends.
- **A6(d): in a reading call the part comes before the section list** (§8). A part is read by two
  or more calls, one per group of sections and each follow-up. With the section list first, each
  call's prefix differed after the instructions, so every call paid for the whole part again. With
  the part first, every call on a part shares the prefix through the end of the part, and a
  provider that caches serves the part after the first call: about 30 of the 48 reading calls in
  the synthetic case. The instructions it no longer caches across parts are about 600 tokens. It is
  also the order the vendors advise: the long text first, the question after it. A part's calls
  already ran back to back in its own job; a test now holds that order. Amended by FX2H-1 and
  FX2R-1 (below): a part is written to the cache only where a later call is queued to read it, and
  is read wherever an earlier call may have written it. So the calls that read a part send the cache
  point too: that is how they read it.

**The recheck's findings.**

- **RC-N1** (a check rejected as too long failed its section): closed by A6(a).
- **RC-NOTE** (genai's reading note ignored `status` and `page_unit`). A partial reading now says
  "It was read in N parts; the pages named below were not read" (or "some pages were not read"),
  and never "read in full" or "Pages not shown were read, not skipped". A workbook is counted in
  sheets: "N sheets long", "Sheets not shown". A complete reading of pages gives the note it always
  gave, byte for byte, so the cached prefix and the mock digest do not move.
- **RC-VA08-SPA** (the sources panel said "read in full" for every reading in parts): the chip and
  its title follow `reading_status` and the pages not read (§7).
- **RC-VB4-RES** (a stored sheet title reached the sources and the trace as stored): orchestration
  reads every stored page label by the document service's plain-label rule (§7).
- **RC-REUSE-LINE** (a partial reuse said "reused from run <id>"): the lines name the parts each
  earlier run gave (§9). The reading view gains `reused_parts`, a source entry and a trace record
  carry it whenever they carry `reused_from`, and `reused_from` is unchanged. One pure helper gives
  the words; the SPA builds the same words.
- **RC-VB7-RES** (a call read only in part was billed without its output tokens): genai's
  `prompt_truncated` details carry the output tokens the provider reported, and the step, the job
  and the run count them (§6).
- **The sign-in page** said "Large-document retrieval across 300+ page filings". It now says
  "Every page of a long filing is read".
- **Stale wording.** Code comments and docstrings that still called this "large-document retrieval
  (RAG)", and the export's Sources introduction ("pages or retrieved passages"), now say what is
  true: a document goes whole or is read in full in parts, and passage ranking (the built-in
  keyword ranking, or the hybrid one with a real embedding model) only picks which pages of a long
  document are sent in full. Tests keep the old phrases out.

**The seam review's findings** (on `592e9c7`).

- **SEAM-1 (built).** A guide workbook was read row by row twice, so one near the 25 MB cap ran past
  the gateway's 180 s. No more than the cap and one row are now read from a sheet, for every caller,
  and the formulas only for the rows kept (§10). A deterministic test holds that no more than the
  cap and one row are pulled.
- **SEAM-2 (the owner's).** The screen keeps an amount whose currency code follows it in brackets,
  "4,210 crore (INR)", and an edit's 12 context words carry such figures to the edit-notes call.
  Recorded in ADR-0048 §9 as an open point for the owner, with its options. `screen.py` is not
  changed.
- **SEAM-3 (built).** A compose deployment passed no `CAM_KNOWLEDGE_*` setting, so
  `CAM_KNOWLEDGE_EDITS_AUTO=false` and `CAM_KNOWLEDGE_BLOCK_ENABLED=false` did nothing there. Compose
  now passes every setting the services read from a `CAM_` variable, at the `.env.example`
  defaults, except five named in a test with their reasons: `CAM_SERVICE_NAME`, `CAM_RAG_TOP_K`,
  `CAM_KNOWLEDGE_RUN_INLINE`, `CAM_RETRIEVAL_RUN_INLINE` and `CAM_OPIK_ENABLED`.
- **SEAM-4 (built).** A knowledge block that alone filled the model's window failed the run, and the
  words named neither the guides nor a fix that works. A reading stops at its smallest piece and
  names the guides, and a section's error names them too, when the block is more than half of the
  refused prompt (§6). In the probe, read-part calls fell from 39 to 3.
- **SEAM-5 (the owner's).** An accepted change to the general guide stops every later reuse of a
  reading made before it; a change to a sector's guide stops it for the cases whose runs use that
  guide (FX2D-1). The key stays as it is; recorded in §9 and ADR-0048 §5b, with the cost, as an
  open point.
- **SEAM-6 (built).** A prompt too long on a knowledge model call was shown as an outage. The
  knowledge screens now say the text was too long for the model; for a file or a memo they say an
  admin can send it in smaller pieces by lowering the deployment setting `CAM_KNOWLEDGE_CHUNK_CHARS`
  (no Settings field holds it) and add it again; for edits, that they were too long for this
  model.
- **SEAM-7 (docs).** `contracts.md` names `413 prompt_too_long` beside `502` for the knowledge
  routes, and the reading calls, in a run or started by a chat, are in the lists of calls that
  carry the knowledge block, here and in ADR-0048 §6.

**The rulings on the verifiers' findings** (on `7735402`).

- **FX2H-1 and FX2V-2: a part's cache point only where a later call reads it** (amends A6(d)). In
  the seed's mapping, `esg_report` (4 sections), `marketing_reports`, `product_memo` and
  `rac_criteria` (5 each) are read by one group, as is any long document a smaller template uses;
  each such part was written to the cache and never read. The read-part request gained
  `cache_part`, default true, so a caller that sends nothing keeps the layout as built; with false,
  genai leaves out the cut at the end of the part. FX2H-1 first had a follow-up or a retry after a
  first call sent with false send true. FX2R-1 (below) replaced that clause: such a call can read
  nothing, since nothing was written, and it wrote a part no later call read. So a part is written to
  the cache only where a later call is queued to read it, and is read wherever an earlier call wrote
  it; a queued task on a range a call was refused on counts as planned on its halves; a call refused
  as too long counts as having written nothing; and `cache_part` is in the trace (§8).
- **FX2H-2: the checks get what the worker sends** (amends A6(a)). Since `4dac52e` the worker had
  sent `rac_parameters` to the materiality check and `context` (the case values, the KPI framework
  and the RAC parameters) to the consistency check, and the routes had dropped both. Until A6(a)
  the RAC document reached the checks only through the documents block. The materiality route now
  passes the RAC parameters to its builder, and the consistency route passes the context, in a
  block before the facts labelled as context the draft may rely on (benchmarks, parameters and case
  values, not the borrower's results). Each block appears only when its field is not blank, so with
  both blank the turns are `e728598`'s byte for byte. The checks still carry no documents block.
- **FX2H-3: one measure of a refused prompt.** genai puts `chars_sent` in the details of a
  `413 prompt_too_long` too, and the reading pass's SEAM-4 test and the section's error use that
  one value, with an estimate that counts genai's own words when an older genai sends none (§6). A
  6,000-character block that is 46% of the refused prompt halves as before, and the reading gap and
  the section error then give one cause, not two.
- **FX2H-4 (docs).** This section, §8, the Residuals and the cost note, with SEAM-7; the two shapes
  named `reused_parts` are said in §7.
- **FX2H-5: a workbook whose kept cells all have values is opened once** (§10). At 120,000 rows that
  state no size, at the 200-row cap: 16.82 s at `592e9c7`, 5.14 s at `7735402`, 3.63 s at
  `b92933f`.
- **FX2H-6: a cut sheet's note says what the file states** (§10). The cut's `total` stays the stated
  size, documented as the size the file states.
- **FX2H-7: the fence in any letter case and with spaces inside the tag** (§8), widened by FX2R-3 and
  FX2T-2 (below). Text without such a tag is unchanged byte for byte.
- **FX2H-8: "1 part".** A complete reading of pages in two or more parts keeps its note byte for
  byte.
- **FX2H-9: the reading prompt's version follows the code** that writes the turns (§9). The value
  changed again, and stored readings are read again once.
- **FX2V-1: the checks keep D-19's fact lines** (amends A6(a) again). A6(a)'s byte-for-byte clause
  holds for everything but the facts table. The checks list facts as every other call has since
  D-19: each fact with its page, sheet or passage, up to the 1,000-fact safety cap with its
  disclosure line. Going back to `e728598`'s 60 facts without locators would hide most of a long
  document's facts from the checker (105 to 117 facts a section in the cost run), and the locator
  tells the checker where a fact sits. The golden fixture
  (`cam-platform/tests/fixtures/genai/check_turns_73dd813.json`, 16 cases) says which builder made
  each case: `73dd813`'s for the ten it had, which `e728598` builds the same and which hold the
  byte-for-byte rule for facts without a page, sheet or passage and at most 60 facts; this tree's
  for six that pin D-19's fact lines and the two new blocks.
- **FX2V-3 and FX2R-5: the architecture deck.** Slide 10 says how a long document is read: whole
  when it fits; otherwise read in full in parts, and its facts and its most relevant pages sent;
  passage ranking only picks those pages; pages not read are named with the reason. Slide 6 says
  the document service indexes an upload when passage ranking uses an embedding model, and that the
  index only picks which pages of a long document are sent in full. The deck was rebuilt; only those
  slides changed.
- **FX2V-4: old retrieval words in comments.** "extraction shortfall" and "separately ranked
  passages", held by a test.

**The rulings on the first recheck's findings** (on `b92933f`).

- **FX2R-1: `cache_part` true only when the call can read the part, or a later call will** (§8).
  It replaces FX2H-1's clause on follow-ups and retries. The trade-off is in the cost note.
- **FX2R-2: a workbook's rows are read one at a time again.** FX2H-5 had held each sheet's kept rows
  in a list, which doubled peak memory on a wide sheet: 323 MB against 165 MB for a 21.5 MB,
  60-column workbook at the 50,000-row cap. The values stream again, and the formulas workbook opens
  at the first kept row with an empty value and starts there: 160 MB, with the same text, and still
  one load for a workbook whose kept cells all have values.
- **FX2R-3: format characters inside a fence tag** are skipped too (§8). Widened by FX2T-2.
- **FX2R-4 (docs).** This round's docs.

**The rulings on the second recheck's findings** (on `5380a64`).

- **FX2T-1: the fence check runs in linear time** (FX2S-1). The check after each "<" had two greedy
  stars around an optional "/", so after a "<" with a long run of spaces or format characters and no
  tag the engine tried every split of the run: one read-part call on a 40,000-character run took
  15.6 s, and a part at the default 200,000 characters would have taken about 6 to 7 minutes. Every
  star is now possessive, and no class holds "/" or a letter, so the matches are the same. 50,000
  spaces after a "<" took about 31 s and now take under a millisecond. In the third recheck, a
  "<" or "</" followed by 200,000 spaces or invisible characters took at most 19 ms in
  `sanitize_doc_text` and at most 0.15 s through one read-part call on the offline provider. A
  sweep of every regular expression added or changed in `e728598..HEAD` that runs on a document's
  text or a model's output found two more of the same shape, and both are now linear and give the
  same answers: the contents-page rule (`_LEADER`, `grounding.py:366`), whose time grew with the cube
  of a run (800 spaces took 1.06 s), and the edit keys' punctuation rule (`_EDGES`,
  `cam-platform/src/cam/services/document/knowledge/edits.py:47`), whose time grew with its square
  (16,000 dashes took 1.40 s).
- **FX2T-2: every character a reader does not see** (FX2S-2). Inside a tag the check skips the
  control and format characters (Cc and Cf, from Python's `unicodedata`) and the
  Default_Ignorable_Code_Point ranges of `DerivedCoreProperties.txt` of Unicode 15.0.0, written in
  the code as a fixed list (`_DEFAULT_IGNORABLE`, `assembly.py:87`), but no whitespace: 4,254 code
  points in 29 runs, built once at import. Between "<", "/" and the word whitespace is skipped too;
  between the letters only the invisible characters are. So `</docu` NUL `ment>`, `</docu` U+034F
  `ment>` and `<` U+FE0F `/document>` are neutralised, and `</docu ment>` is not. unicode.org could
  not be reached from here; the list was checked against Perl 5.38's copy of the Unicode 15.0.0
  data. The docstrings say which tags are neutralised and claim no more. A tag written with
  look-alike characters from another script is not caught (Residuals).
- **The second finisher's refinement of FX2R-1, ratified.** A call refused as too long does not
  count as one that may have written the part, since a refused prompt writes nothing. A trace entry
  without `cache_part` counts as false; that touches only a job in flight across the upgrade, which
  then reads nothing on that range for its remaining calls. Both are in the cost note.

**The rulings on the third recheck's findings** (on `578d045`).

- **FX2U-1: one tag rule for every fence.** `fence_tag` (`assembly.py:121`) builds the rule once
  for a list of words, with possessive stars, and four places use it: `sanitize_doc_text`, for the
  `<document>` fence; the terms reader's fence (`_fence_terms`, `agents.py:758`); the knowledge
  block's fence, for `<document` and `<knowledge_base` (`assembly.py:477`); and `neutralise`
  (`cam-platform/src/cam/services/genai/knowledge.py:80`), for the edit notes' tags and the
  merge's `<guide>` and `<notes>`. Each place turns only the "<" into "&lt;", and text without a
  tag is unchanged byte for byte. Before, the terms reader caught `<document` and `</document`
  only in lower case, and the other two caught any letter case but not whitespace or an invisible
  character inside the tag. The terms reader keeps its own function; only the rule is shared. The
  comments say what each place catches, and that a tag written with look-alike characters from
  another script is not caught. Look-alike characters are not caught, apart from four that
  case-insensitive matching reads as letters of a word (FX2W-2): the Kelvin sign (U+212A) as "k",
  the long s (U+017F) as "s", and the capital I with a dot (U+0130) and the dotless i (U+0131) as
  "i". So the knowledge block's fence catches the Kelvin sign and the long s in `knowledge_base`,
  as in `</` U+212A `nowledge_base>`, and the edit-notes and merge fences catch the long s and the
  two i's in their words, as they did before this round; "document" has none of these letters.
  `sanitize_doc_text` behaves as before. No version or digest moved: the reading prompt's version
  stays `3e11dbe81808`, since the knowledge block of the request it is built from has no "<", and
  the offline mock digest stays `b045b35de70cd7e3`. A knowledge block without such a tag keeps its
  cached prefix. `cam-platform/tests/test_fence_tag_rule.py` holds each place, and the terms
  reader, the knowledge block and the edit notes through their routes too: the recheck's
  reproductions; upper case, a space after "<" or "/", U+200B and U+034F between the letters, and
  NUL; whitespace between the letters, which makes no tag; text without a tag, byte for byte; and
  "<" or "</" followed by 200,000 spaces or U+200B, in under 2 s (at most 25 ms measured). Of its
  163 cases, 99 failed on `c705d46`.
- **FX2U-2: the placeholder pattern in linear time.** `_PLACEHOLDER` (`grounding.py:78`) is now
  `\{\{[^}]*+(\}\})?`, and `_without_placeholders` (`grounding.py:81`) writes a space only where
  the closing braces matched; elsewhere it gives back what it matched. The old pattern,
  `\{\{[^}]*\}\}`, started again at each "{" of a run with no "}}" after it, so its time grew with
  the square of the run: 200,000 "{" took 18 s through `section_query` and 17 s through
  `chat_query` on `c705d46`. They now take about 2 ms. The output is the old pattern's on every
  string of up to 10 characters over "{", "}" and "a", and on 100,000 random strings. The pattern
  has no length bound, and the chat message has no new limit. The query tests pass unchanged.
  `cam-platform/tests/test_grounding_plan.py` holds it with seven new cases, all failing on
  `c705d46`: 200,000 "{", "x{{" repeated and "{{a" repeated, each through `chat_query` and
  `section_query` in under 2 s, and the same output as the old pattern.
- **The widened sweep.** Every regular expression added or changed in `e728598..HEAD` that runs
  on text a person or a file supplies was listed and timed: 84 patterns in the Python sources and
  scripts, the four sets of fence words, and two in the SPA. Each was run on 245 inputs built to
  make a pattern try again, at 2,000 and 8,000 characters. The callers outside the screen were
  run end to end at 50,000 and 200,000 characters, and the screen at 10,000 and 40,000. One more
  grew faster than its input. The SPA took the full stops off the end of the server's reason
  words, which can hold a sheet title from a file and the guides' names, with `/\.+$/`. That
  pattern starts again at each dot of a run that does not end the words: 100,000 dots took 4.7 s.
  A loop does it now, with the same output (`withoutEndStops`,
  `cam-platform/frontend/src/pages/cams/SourcesPanel.tsx:173`), on the sources panel and the run
  page. `cam-platform/frontend/tests/readingwords.test.tsx` holds it with three new tests; the two
  timing tests failed on `c705d46`. Every other pattern is linear. Two patterns outside the range,
  unchanged since before `e728598`, grow with the square of a run; they are recorded and not
  changed (Residuals).

**The rulings on the fourth recheck and the docs check** (on `1dc7a23`).

- **FX2W-1: what a "<" costs.** `fence_tag`'s docstring said each "<" costs one pass over the
  run after it. The check reads the gap after a "<" once, then tries each word in turn, and a
  word that starts with the letter after the gap reads on until it fails. So a "<" costs one
  pass over the gap, and at most one more for each such word: two of the edit notes' words start
  with "c" and two with "s". The time still grows with the length of the text. The docstring now
  says this; no code changed.
- **FX2W-2: the four look-alike letters the rule catches** (FX2U-1, above).
  `cam-platform/tests/test_fence_tag_rule.py` pins them with 38 cases: over every code point
  outside ASCII, the rule built from the 26 letters reads only these four as letters, and a tag of
  the knowledge block's, the edit notes' or the merge's fences written with one of them is
  neutralised. They pin what `1dc7a23` does, so they pass there; with `re.ASCII` added to the rule
  in a scratch copy, 34 of them fail.
- **FX2D-1 to FX2D-6 (docs).** SEAM-5's cost is stated for the cases a changed guide reaches (§9,
  Open point 8, ADR-0048 §5b). The cache point is stated as FX2R-1 states it wherever it is summed
  up (A6(d) above, the cost note, HANDOFF and STATE). The compose and `.env.example` comments say
  that the retrieval product token is checked when a fetcher is made, not at startup. Line
  references that had moved are fixed: the bare one in §2, the four that the docstring above moved,
  and an older one in HANDOFF that was a line off. The whole-suite time is given with the commit it
  was measured on. The Follow-ups say that nothing calls `resolver.fetch_document_page_maps` now.
- **F5-1: the run page's cache tooltip.** It said that a section's calls start with the same
  knowledge block and documents, which A6(a) made false for the checks. It now says that a call
  that carries the run's knowledge block starts with it, that a section's extraction and drafting
  calls share its documents when the documents are long enough to cache, and that the calls that
  read one part of a long document share that part. A test holds the words.
- **F5-2: the test setup removes its data folder.** `tests/conftest.py` made a `cam-tests-*`
  folder for each test session and never removed it; one machine held about 12,000 of them. It now
  removes that folder, and no other, when the test process exits normally: when the tests pass or
  fail, or Ctrl-C stops them. A process killed by a signal, such as SIGTERM, still leaves it
  (FX2X-1). A test runs a child process that loads the conftest and checks it.

**Open items recorded.**

- The checks' facts table: the golden fixture holds A6(a)'s byte-for-byte rule for facts without a
  locator and at most 60 facts; beyond that the checks list facts as every other call does
  (FX2V-1). Going back to 60 facts without locators would bring back the cap `4dac52e` found had
  hidden an obligor's gearing.
- SEAM-4, the section side: no change (§6).
- Reuse ranges are written with an en dash ("parts 1, 3–4"), as page ranges are ("pp. 1–3"), on
  the server and in the SPA.
- `resolver.fetch_document_page_maps`, which nothing calls now, is left in place, as ruled
  (Follow-ups).
- `CAM_OPIK_ENABLED` is not passed in compose; the test names it with its reason (Residuals).
- A knowledge-base merge refused as too long keeps its words and the "Merge again" button, which
  can work once an admin shortens the guide.
- "Retrieved passages (RAG):" stays on the run page for a run made before D-19, which a test pins.
- The third recheck, on `578d045`, found FX2T-1 and FX2T-2 built as ruled and nothing HIGH or MEDIUM.
  Its two LOW findings, FX2U-1 and FX2U-2, were outside this round's diff; the lead ruled on them,
  and both are built (above).
- The fourth recheck, on `1dc7a23`, found FX2U-1, FX2U-2 and the widened sweep built as ruled and
  nothing HIGH or MEDIUM. Its two LOW findings, FX2W-1 and FX2W-2, and the docs check's six,
  FX2D-1 to FX2D-6, are built as the lead ruled (above), with the lead's F5-1 and F5-2.
- The fifth recheck, on `2785f63`, found FX2W-1, FX2W-2, F5-1 and F5-2 built as ruled and nothing
  HIGH or MEDIUM, and a second check of the docs found nothing wrong. The recheck's two LOW
  findings are fixed in the words. F5-2 is stated for a test process that exits normally
  (FX2X-1). STATE's gate records no longer say the ports were free where the check beside them
  used `ss`, which the machine the passes ran on does not have, so it could not see a listener
  (FX2X-2).

## Consequences

- No memo call sees a borrower document cut to its opening part, except through the intake cap,
  which is disclosed.
- A section whose documents fit gets them whole, in every mode, with no index and no ranking at
  all. The old fixed top 6 is gone; `rag_top_k` is stored and accepted but read by no run,
  and a stored `rag_mode` of `off` or `keyword` reads as the built-in ranking, so old bundles and
  runs keep working.
- A long document costs reading calls and time before its sections draft (the cost note). A second
  run on the same case, with the same documents, settings, model and guides, reuses the reading.
- A provider that caches serves each section's documents block and each part read by two or more
  calls from its cache; nothing is sent only to share a prefix.
- Every page, part or file not read is named, with its reason, in the sources, the trace, the
  memo's appendix and trailer, and the run page.

## Cost note

The synthetic case of the build spec: three annual reports of 300 pages (900,000 characters each)
mapped to 10 sections; a financial model (60,000) and a term sheet (20,000) mapped to 4; a valuation
(40,000) and a site visit note (15,000) mapped to 3; 2 sections from case facts; an executive summary
using the other 19 (about 5,000 characters each) and the term sheet. 30% of sections take a
materiality revision and recheck, 10% a reconcile re-draft. Budget 200,000; 80 reading facts of about
220 characters for each annual-report section. Each report is read in 6 parts, in 2 group calls a
part, plus 4 follow-ups: 48 reading calls of about 155,000 characters each. Tokens at about 4
characters each. The knowledge block is the same in every column and is left out. The layout is
the one fix round 2 left (§8): the checks carry no documents, and a reading call sends the part
first. A part is written to the cache only where a later call is queued to read it, and is read
wherever an earlier call may have written it, so the calls that read a part send the cache point
too.

| | Before (`e728598`) | As built, provider with no prompt cache | As built, provider that caches | A later run that reuses every reading, provider that caches |
|---|---|---|---|---|
| Document text per call, annual-report sections | 90,000 (3 × 30,000) | 200,000 | 200,000 | 200,000 |
| Calls per section that carry documents | 2.4 | 2.4 | 2.4 | 2.4 |
| Section document text per memo | about 3.2 million characters | about 6.2 million | about 6.2 million | about 6.2 million |
| Reading input per memo | 0 | about 7.4 million characters | about 7.4 million | 0 (every part reused) |
| Model calls per memo | about 77 | about 125 | about 125 | about 77 |
| Input tokens per memo | about 0.8 million | about 3.4 million | about 3.4 million | about 1.56 million |
| of which read from the cache | — | none | about 2.0 million (59%) | about 0.85 million (54%) |
| of which written to the cache | — | none | about 1.35 million | about 0.65 million |
| of which neither read nor written | about 0.8 million | about 3.4 million | about 0.07 million | about 0.07 million |
| Cost-weighted input, a read at 0.1 | about 0.8 million | about 3.4 million | about 1.95 million | about 0.96 million |
| Cost-weighted input, a read at 0.05 | about 0.8 million | about 3.4 million | about 1.85 million | about 0.92 million |
| Reading time before the annual-report sections draft | none | 24 to 40 minutes | 24 to 40 minutes | none |

**How the columns are counted.** In each section the first call that carries the documents, fact
extraction, writes the documents block: 2.6 million characters (650,000 tokens) over all sections.
Drafting and the 0.3 revisions read it; the reconcile re-draft, made after every section, is
counted as a miss. Each report's parts are each read by two groups, so every reading call sends
`cache_part` true: the 18 first calls on a part write it (about 0.7 million tokens) and the other 30
read it (about 1.16 million). The instructions, the section lists and the reminders are left out,
as the note counts document text only. Sections given the same whole documents in the same order
also share a prefix, which the table does not count. On a provider with no prompt cache, the later
run pays all of its 1.56 million input tokens.

**Prices.** The cost-weighted rows are input-token equivalents at the provider's published prompt
cache prices: a token neither read nor written counts 1; a token written to the cache 1.25, at the
five-minute lifetime the platform uses (2 at the one-hour lifetime); a token read from the cache
about 0.1, and 0.05 on some of the provider's current models. A read can land only where an earlier
request wrote a cache point, and only once the response that wrote it has started, so a cache point
pays for itself only when a later call reads it. Each provider publishes its own rates; output
tokens are left out.

**Against the layout before this round.** The checks carried the documents block, which made 4.2
million input tokens a memo with no prompt cache (0.8 million of them the checks' documents), and a
reading call sent the section list before the part, so each group's call on a part paid for the
whole part again.

**Time.** The 18 reading jobs run in about 9 rounds of 2.7 calls at the default
`worker_concurrency` of 2, which adds about 24 to 40 minutes, at 60 to 100 s a call, before the
annual-report sections draft. At a concurrency of 4 it is about 14 to 23 minutes. Raising
`worker_concurrency` (Masters > Settings, 1 to 64) shortens it, within the provider's rate limits.
A call that reads its part from a provider's cache need not process the part again, which a
provider answers sooner; the offline run cannot measure that. Reading output is at most 8,192
tokens a call, about 390,000 tokens per memo at most; most replies are far shorter.

### The measured check

This round's cost probe builds the case as near as the seed allows and runs a whole memo through the
worker, with every genai call sent to the real genai app on the offline provider, three ways: with
the stand-in prompt cache off (a provider with no prompt cache), with it on, and as a second run of
the same case that reuses every reading (the stand-in cache cleared first, as a provider's would have
expired). Where it differs from the note: the seed has no term-sheet or site-visit type, so an offer
letter and a technical evaluation stand in; the 20 sections are the seed's, with their prompts,
combined and not fixed-format; the executive summary depends on the other 19; there is no knowledge
block. Tokens are the platform's own estimate, about 4.0 characters a token on the reading calls.
"Before" is the same probe on `e728598`, which has no reading pass and no stand-in cache.

| On `578d045` | Model | Measured |
|---|---:|---:|
| Before: calls | 77 | 65 |
| Before: input tokens | 800,000 | 750,300 |
| No cache: calls | 125 | 113 |
| No cache: input tokens | 3,420,000 | 3,295,295 |
| Cache: tokens read from the cache | 2,005,000 | 1,822,621 |
| Cache: tokens written to the cache | 1,350,000 | 1,191,965 |
| Cache: tokens neither read nor written | 65,000 | 280,709 |
| Cache: share of input from the cache | 59% | 55.3% |
| Cache: cost-weighted, a read at 0.1 | 1,953,000 | 1,952,927 |
| Cache: cost-weighted, a read at 0.05 | 1,852,750 | 1,861,796 |
| Reuse: calls | 77 | 65 |
| Reuse: input tokens | 1,560,000 | 1,419,118 |
| Reuse: tokens read from the cache | 845,000 | 666,325 |
| Reuse: tokens written to the cache | 650,000 | 497,735 |
| Reuse: cost-weighted, a read at 0.1 | 962,000 | 943,859 |
| Reading: calls | 48 | 48 |
| Reading: input tokens | 1,860,000 | 1,876,177 |
| Reading: tokens read from the cache | 1,160,000 | 1,156,296 |
| Reading: tokens written to the cache | 700,000 | 694,230 |

Why they differ:

- **Calls.** The offline stand-in fails materiality only on a section with no facts, so it revised 2
  of 20 sections, against the note's 30%; its reconcile found every section consistent, so no
  re-draft, against 10%; and the probe's template has no policy or RAC checklist and no other
  memo-level call. That is 12 calls fewer, before (65 against 77) and after (113 against 125).
- **Input.** The model counts document text only. The measured input also counts the instructions,
  the seed prompts, the facts (105 to 117 per annual-report section, against the note's 80) and the
  drafts (396 characters on average, against about 5,000 for the executive summary's inputs). The
  checks' own words, facts and drafts are 110,335 tokens; the missing revisions and re-drafts are
  260,000 in the model.
- **Read and written, the sections.** The reading facts take their share of the budget first, so an
  annual-report section's documents block holds less than 200,000 characters: extraction writes
  497,735 tokens, and drafting reads 582,030, the same block plus what extraction itself read,
  against the model's 650,000. No revision was made on a section with documents, so the model's
  195,000 revision reads are missing. Extraction reads 84,295 where sections are given the same
  whole documents (the four on the financial model and term sheet, the three on the valuation and
  site note), which the model does not count.
- **Neither read nor written.** In the model these are the re-drafts only. Measured, they are the
  checks (110,335 tokens; with no knowledge block they read nothing), what drafting and extraction
  send after the documents block (110,224 and 27,115: the facts and the instructions), and the
  reading calls' section lists and reminders after the cache point (25,651).
- **Cost-weighted.** Within 0.1% of the model at 0.1 a read and 0.5% at 0.05, by chance: fewer
  reads and writes than the model are offset by more plain tokens.
- **The reading pass.** Within 1% of the model on calls, input, reads and writes: 18 parts of about
  151,000 to 154,000 characters, two group calls a part and 4 follow-ups a report. Every reading call
  sent `cache_part` true, and 30 of the 48 read their part from the cache.
- **The later run** makes no reading call; its section calls are those of the run before, so its
  differences are theirs.

### A document read by one group

In the seed's mapping, `esg_report` (4 sections), `marketing_reports`, `product_memo` and
`rac_criteria` (5 each) are read by one group of sections, as is any long document a smaller
template uses. The probe reads one 300-page report of six parts for four sections, with no
follow-up and then with one follow-up on every part. Its reading calls, cost-weighted at a read of
0.1:

| Rule | No follow-up | One follow-up a part |
|---|---:|---:|
| No cache point | 229,796 | 459,159 |
| `7735402`: every call writes | 286,425 | 311,340 |
| `b92933f`: FX2H-1 as first built | 229,796 | 516,013 |
| `578d045`: FX2R-1 | 229,796 | 459,159 |

The probe measured each row again on these three trees, with the stand-in cache off and on, and got
the same figures to within half a token of rounding. On `578d045` every reading call of this case
sends `cache_part` false and nothing is written or read: 6 calls and 229,796 input tokens with no
follow-up, 12 calls and 459,159 with one. At `7735402` the six parts were written (226,514 tokens)
and never read without a follow-up; with one, the first call wrote each part and the follow-up read
it (227,414 tokens each). At `b92933f` the follow-up sent true and wrote each part (227,414 tokens),
and no call read it, 12% more than with no cache point.

**The trade-off.** A part that one group reads and that then needs a follow-up is read twice at
full price: 459,159 under FX2R-1, against 311,340 had the first call written the part. Writing
every first call pays only when more than about 28% of such parts get a follow-up (26% at the 0.05
read price; measured here, 27.7% and 26.2%). The cost run's seed has no document read by one group:
its 12 follow-ups fell on 36 group calls on parts that two groups read. A follow-up comes when a
section reaches the facts cap of one call, so raising that cap (an open point for the owner) makes
follow-ups rarer.

**The case FX2R-1 records.** A task queued on a range that a call was refused on as too long counts
as a planned call on every piece the halving makes, so the first group's call on each half writes
it. When the second group's call on the whole part is not refused, because its section list is
short enough to fit where the other group's did not, the halves written for it are not read. The
second recheck measured it at a 40,900-character limit: part 1 costs 23,986, against 21,267 with no
cache point (23,747 at `b92933f`), while the whole run costs 56,780, against 69,311 with no cache
point (77,656 at `b92933f`). There the two groups' whole-part prompts differed by 349 characters,
so the case needs a model window in that narrow band.

**The two points of the ratified refinement.** A call refused as too long does not count as one that
may have written the part, since a refused prompt writes nothing: in the split case the second
group's refused call on the whole part sends false, and had it fitted it would not also have written
the whole part for nothing. A trace entry without `cache_part` counts as false: only a reading job
in flight across the upgrade has one, and its remaining calls on that range then read nothing from
the cache (in the second recheck's probe, 28,997 against 25,357).

## Residuals

Closed in fix round 2: RC-N1 (a check rejected as too long failed its section), RC-NOTE (genai's
reading note ignored `status` and `page_unit`), RC-VA08-SPA (the sources panel said "read in full"
for every reading in parts), RC-VB4-RES (a stored sheet title reached the sources as stored),
RC-REUSE-LINE (a partial reuse was called whole), RC-VB7-RES (a call read only in part was billed
without its output tokens), the sign-in page's "Large-document retrieval" line, the checks'
documents block on a provider with no cache, FX2U-1 (three other fences caught less than the
documents fence) and FX2U-2 (the placeholder pattern on a long run of "{"). Of the seam review's
findings, SEAM-1, SEAM-3, SEAM-4 and SEAM-6 are built and SEAM-7 is in the docs; SEAM-2 and SEAM-5
are the owner's (Open points).

- **A chat on a section read in parts shares only the knowledge block with the section's calls
  (RC-VA04-RES).** The chat picks passages for the message (L7), so its documents block differs
  from the section's.
- **The `prompt_rejected` trace step's `call` is the name of the rejected call (a string)**, not the
  call record it is on other steps (`worker.py:2457`). The run page reads it defensively.
- **A second group's call on a refused range that fits (FX2R-1).** The first group's halves are
  written for a call that, when it fits, reads the whole part instead; the cost note gives the
  second recheck's figures.
- **A trace entry without `cache_part`** counts as false: a reading job in flight across the upgrade
  reads nothing from the cache on that range for its remaining calls (cost note).
- **No fence catches a tag written with look-alike characters from another script (FX2T-2,
  FX2U-1):** a Cyrillic "о", a fullwidth "＜", a small-form "﹤". The four places that fence text
  share one tag rule: the documents fence, the knowledge block's, the terms reader's, and the
  knowledge base's edit-notes and merge fences. Nor are blank-looking or visible characters
  outside the invisible class caught, such as U+2800 (braille pattern blank) or a combining mark
  such as U+0301. No rule on characters can catch them all.
- **Two patterns outside the widened sweep's range grow with the square of a run** (unchanged
  since before `e728598`, recorded and not changed). The offline provider's chat answer splits a
  sentence of the draft on `\s*\|\s*` (`_trim_quote`,
  `cam-platform/src/cam/services/genai/providers.py:191`): 50,000 spaces with no "|" take 2.7 s,
  and 200,000 take 40 s. It runs only with the offline provider. The knowledge base's screen
  checks the amount next to a short currency code or word ("BD", "QR", "RO", "RM", "euro",
  "rands") with `_SHORT_OK` (`cam-platform/src/cam/services/document/knowledge/screen.py:1171`),
  whose `\d+[.,]\d+` gives a run of digits back one digit at a time, from every start in the run.
  Through `screen_text`, 8,000 digits take 0.31 s and 32,000 take 5.0 s; next to a rare code or
  no code, 32,000 take 0.02 s. The screen runs on a guide edit, the model's notes and the merge's
  output. `screen.py` stays byte for byte as at `592e9c7`. For the lead.
- **Workbooks.** A sheet with an empty kept cell still loads the formulas workbook as well, which
  parses its formula sheet from its first row; a sheet that states no size is parsed whole when a
  workbook is loaded. At 120,000 rows that state no size, at the 200-row cap: 3.64 s with no empty
  cell and 6.54 s with one in every row, against 7.28 s and 7.16 s at `7735402`, measured on
  `b92933f` under load. Peak memory on a 21.5 MB, 60-column workbook at the 50,000-row cap is 160 MB
  (165 MB at `7735402`).
- **SEAM-4, the section side.** A section still halves its budget three times before it fails with
  the guide words, even when a reading of the run has found the block too long (§6).
- **The intake cap** still keeps a file's first 5,000,000 characters, disclosed every time (§14).
- **Pages after the last page with text** in a PDF stored before this build cannot be known; the
  listing records the pages its page map skips.
- **A spreadsheet stored with the old 200-row cut stays cut**, disclosed, until it is uploaded again:
  the re-extract route is not built.
- **A risk acceptance sheet longer than the budget** is read by the rule-based reader, disclosed (§13).
- **The output service's check of an accepted revision** counts a figure as traced when it is among
  the section's facts, which now include the reading's, and does not see a document's full text.
- **A server that cuts a prompt and also misreports its token count** is not caught by the
  8-characters-a-token test.
- **A bank cannot yet govern reading rules.** The read-part route takes `agent_rules`, but the
  masters have no `reading` agent-rules role (`AGENT_RULE_KEYS`), and none is seeded.
- **`CAM_OPIK_ENABLED` is not passed by compose.** It is true, false or unset; a blank value does not
  parse, and compose cannot pass unset. The compose test names it with that reason.
- **"Retrieved passages (RAG):"** stays on the run page for a run made before D-19, whose trace has a
  retrieval step; a test pins it.

## Follow-ups

- A4's items: a short block of key passages repeated after the documents; a test set of 20 or more
  past case files with gold facts and pages, to compare today's cap, the old retrieval, whole
  documents, the reading pass and the passage choosers. (Documents above the task with the task
  stated before and after them is built in part: one fixed task line before the documents, the
  instructions after them. Per-page OCR is built, §10.)
- A route to re-extract a stored document, so an old 200-row sheet or an old PDF can be read again.
- A governed `reading` agent-rules role, with its seed and the tests that hold seeds.
- `resolver.fetch_document_page_maps`
  (`cam-platform/src/cam/services/orchestration/resolver.py:155`): nothing calls it now, since each
  page map comes with its extract. It is left in place, as ruled, and removing it is a follow-up.
- A stored legacy `rag_mode` of `keyword` still indexes an upload's text, with no vectors
  (`cam-platform/src/cam/services/document/vaf.py:374`), and no run reads that index: a run reads
  `keyword` as the built-in ranking, and only the hybrid ranking calls the retrieve route. Indexing
  only for `embedding` would stop the unused work.
- Model reading of long risk acceptance sheets as run jobs, if the owner rules that R3 covers them.
- The knowledge base's Word reader, to read tables in place as case intake now does.
- The two patterns outside the widened sweep's range that grow with the square of a run, for the
  lead (Residuals).

## Open points for the owner

Each with its options and a recommendation.

1. **Whether R3 covers the risk acceptance sheet.** (a) It does: model reading of a long sheet is
   built as run jobs, since the sheet is read inside `POST /api/runs`, which waits 60 s and holds the
   reply to 2,000 tokens. (b) It does not: a sheet longer than the budget stays with the rule-based
   reader, which reads it whole and says so. Recommendation: (b) for now, since the sheet is the
   bank's own parameters and is read whole; (a) if the bank's sheets often pass the budget.
2. **The intake cap** (5,000,000 characters, at most 50,000,000), the only leading cut left on a
   borrower document. (a) Keep it, disclosed every time. (b) Raise it per deployment with
   `CAM_MAX_EXTRACT_CHARS`. (c) Replace it with a rule that stores a longer text in pieces.
   Recommendation: (a) as the default, with (b) for a bank whose filings pass about 1,500 pages.
3. **Cost and time.** In the synthetic case a memo goes from about 0.8 million to about 3.4 million
   input tokens and from 77 to 125 calls, and waits 24 to 40 minutes more at the default
   concurrency. On a provider that caches, that is about 1.95 million input-token equivalents at a
   read of 0.1 (2.0 million tokens read from the cache, 1.35 million written), and a later run that
   reuses every reading is about 0.96 million. Options: (a) accept it; (b) raise `worker_concurrency`
   (Masters > Settings) within the provider's rate limits; (c) use a provider or a bank server that
   caches prompts; (d) tune the reading settings. Recommendation: (c) and (b): a caching provider
   cuts the weighted input to about 57% of the no-cache figure, and a concurrency of 4 brings the
   wait to about 14 to 23 minutes; keep reuse on.
4. **The re-extract route is not built**, so a sheet stored with the old 200-row cut stays cut until
   the analyst uploads it again. (a) Build the route. (b) Leave it to a new upload. Recommendation:
   (a) as a follow-up; the cut is disclosed until then.
5. **Removing the leading cuts of memo text (§11)** goes beyond R1 to R5. (a) Keep it as this build's
   own decision. (b) Split it into its own change. Recommendation: (a): it applies R1's reasoning to
   the memo's own text, and the trace records each section sent as passages.
6. **12 facts per section from each part, and the facts cap of one call.** A section with more facts
   gets a follow-up call, which is cheap on a part that two groups read and costs a full reading of
   the part on one that a single group reads (cost note). (a) Keep 12. (b) Raise it: follow-ups get
   rarer, but a group holds fewer sections (3 at 16 or 20 facts, 1 at 40, against 5 at 12), so a
   document used by many sections takes more calls a part. Recommendation: (a), the setting being
   bounded 5 to 80 and on the Settings tab for a bank whose documents are denser.
7. **SEAM-2: an amount with its currency code in brackets** ("4,210 crore (INR)") stays in a guide,
   and an edit's 12 context words carry such figures to the edit-notes call (ADR-0048 §9). (a) Record
   the form as a residual and leave it to the admin's review. (b) Add one narrow rule to the screen
   for a currency code in brackets right after an amount, held to the over-removal bounds.
   Separately from the screen, the figures in the context words could be masked before the call.
   Recommendation: mask the figures in the context words, which needs no change to the screen and
   loses nothing, since a change of figures alone is already no change; keep (a) for the screen
   until it is next opened.
8. **SEAM-5: an accepted guide change reads long documents again** (§9). A change to the general
   guide reaches every case; a change to a sector's guide reaches the cases whose runs use that
   guide. (a) Keep the block's sha256 in the reuse key: a reading is reused only when it was made
   under the same prompt, and each accepted change costs one reading pass for each case it reaches
   that runs again. (b) Drop it from the key but keep sending the block: no re-reading, but a
   reading made under other guidance is reused. (c) Send no block to the reading calls and drop it
   from the key: a reading then never depends on the guides. Recommendation: (a) while accepted
   changes are occasional; (c) if they become frequent, since a reading notes what a document
   states.
