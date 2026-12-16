# CAM Platform — AI-Assisted Credit Assessment Memo Generation

Configurable, **agentic** AI platform that turns borrower documents into
first-draft Credit Assessment Memos. Every section runs a governed multi-agent
pipeline — **extraction → summarisation → materiality check → consistency
check**, with bounded revision loops and a per-agent audit trace — and
document tagging is AI-based (LLM classification primary, keyword scoring as
corroboration). Business-administered masters (prompts, agent rules, industry
KPIs, templates, document types) under maker-checker control drive it all;
analysts review, edit, converse with the AI (human-in-the-loop tracked
suggestions) and finalise to DOCX/PDF — with a tamper-evident audit trail
reconstructing every CAM's full lineage.

Built against the v0.1 BRD. Requirement-by-requirement status:
**[docs/traceability.md](docs/traceability.md)** · architecture:
**[docs/architecture.md](docs/architecture.md)** · API contracts:
**[docs/contracts.md](docs/contracts.md)** · decisions: **[docs/adr/](docs/adr/)**.

## Quickstart

**One click.** **Windows:** double-click **`start-windows.bat`**. **Linux/macOS:**
run **`./start-linux.sh`**. On first run it creates the Python virtualenv, builds
the web UI, seeds demo data, starts every service, and opens your browser at
http://localhost:8080 (the gateway serves the SPA, so it's a single origin — no
separate dev server). Subsequent runs skip setup and start in seconds.
Prerequisites: Python 3.10+ (required) and Node.js 18+ (for the UI). Ctrl-C to stop.
Production installs (systemd, Windows service, containers) are in
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

**Make (developers, no external dependencies):**

```bash
make install     # venv + backend deps
make test        # the backend suite — 10451 tests (10449 pass, 2 skip), ~15 min
make e2e         # full BRD §9 acceptance walkthrough: starts all 11 services,
                 # seeds masters via maker-checker, uploads/tags docs (incl. a
                 # quarantined EICAR file), generates a CAM, edits + chats with
                 # in-chat upload, finalises, exports DOCX/PDF, verifies lineage,
                 # and runs public-document retrieval under the deployment rule
```

Interactive demo:

```bash
make stack       # gateway :8080 + 10 services (SQLite, offline model, worker on)
                 # comes up CONFIGURED — the product installs its own masters
make showcase    # one transaction with its CAM already drafted, to look at
make seed        # only if you switched the install off: fills any gaps
make frontend    # or `make frontend-dev` for the SPA on :5173
make structure   # with a LIVE model: what each section's contract could pin
```

`make structure` reads the memos a live model has drafted and reports, per section
and per constraint the contract does not yet declare, whether every draft agreed
(safe to pin), whether they differed (pinning it would fail correct output), or
whether there are too few drafts to say — then prints the `checks` JSON to paste
into the section's prompt master. It changes nothing and never proposes removing a
constraint. With no model configured it says so rather than returning a thin
report; see ADR-0018.

Sign in at http://localhost:5173 — the local stack runs in **developer mode**
(`CAM_DEV_MODE=1`, set by `scripts/run_stack.py`), which seeds one account per role
on the password `Demo#2026`: `admin1`/`admin2` (business admins, maker-checker
pair), `itadmin`, `analyst1`/`analyst2`, `reviewer1`, `auditor1`. The sign-in page
lists them only in developer mode.

**None of that happens without it.** With `CAM_DEV_MODE` unset, a service refuses
to start on the built-in signing key, no accounts are seeded, and the sign-in page
offers no account list — so provision the first user through SSO, or set
`CAM_BOOTSTRAP_USERNAME` + `CAM_BOOTSTRAP_PASSWORD` for a single IT-admin account
with credentials you choose. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

Containerised (PostgreSQL): `docker compose up --build` (gateway on :8080).

## Using a real model

The default GenAI provider is `mock` — deterministic, offline, and honest with
the no-fabrication trace check. To use the bank-approved endpoint:

```bash
CAM_LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=... make stack
# model defaults to claude-opus-4-8; override with CAM_GENAI_MODEL
```

Or point at **your own OpenAI-compatible endpoint** (vLLM, LiteLLM, Azure
OpenAI, Ollama, a bank-hosted gateway):

```bash
CAM_LLM_PROVIDER=openai CAM_GENAI_BASE_URL=https://llm.internal/v1 \
CAM_GENAI_MODEL=your-model CAM_GENAI_API_KEY=... make stack
python scripts/llm_smoke.py     # validate the endpoint first
```

Full walkthrough — including bulk-loading your prompt library and the
search/negative-news connectors — is in **[docs/LIVE_RUN.md](docs/LIVE_RUN.md)**.
Bedrock/Vertex are further provider additions behind the same interface (ADR-0005).

### Long documents

A document that fits in one model call is sent whole. A longer one — a 300-page
annual report — is read in full, in parts, before the memo is drafted: each part
is read for the sections that need it, up to five sections a call, and the
facts it gives each section are kept with their pages. Each section is
then sent those facts from every part, plus the pages that best fit its subject.
The pages are ranked by a built-in lexical ranking (BM25), which needs no index
and no embedding model. Nothing is cut to its first pages, and nothing falls
back to a slice when a service is down: a page, part or file that could not be
read is named, with its reason, in the section's sources, the run trace and the
memo's Sources (**[ADR-0049](docs/adr/0049-a-document-goes-to-the-model-whole-or-is-read-in-full-in-parts-never-its-first-pages.md)**).

Size *Document text per model call* (*Masters → Settings → Long documents*,
200,000 characters by default) to the model in use, not to its advertised
window; the reading pass reads every page whatever the number. The run page lists
each part read, and a second run on the same case, settings and model reuses
the reading. On a provider that caches prompts, a part that two groups of sections
read is served from the cache to the second, and a section's documents to its
drafting call; the checks are sent no documents. An embedding model is optional: with *Built-in plus embedding*, an
indexed document's two rankings are merged. Embeddings are configured
independently of chat (Anthropic has no embeddings API), so chat can run on
Anthropic while embeddings run on an OpenAI-compatible endpoint. See
**[docs/LIVE_RUN.md](docs/LIVE_RUN.md) §4b**.

### Portfolio peer comparison

On by default; a business admin turns it off, and back on, under *Masters →
Settings → Portfolio peer comparison*. When on, each obligor's Financial Analysis
block ends with a table
of its latest audited figures beside named borrowers in the same industry (the
sector when the industry has fewer than 3), taken from the bank's own signed
memos: each borrower's latest one, audited years ending within 24 months only.
The platform writes the table after the section's checks, so the template and
the section's prompt do not change. One model call writes the commentary, which
stands only when every figure in it is in the table and every comparison it makes
is true of it; otherwise the platform's own sentences do. A party may carry the
bank's customer ID, which tells one borrower from another where names drift. A
figure changed by hand inside the comparison is shown before signing and noted
in the annexure. Signed memos are read into peer figures whether the setting is
on or off (**[ADR-0050](docs/adr/0050-a-financial-analysis-is-set-beside-its-signed-portfolio-peers-by-the-platform.md)**).

## Exporting onto the bank's own CAM template

Out of the box, a DOCX export is built from scratch: the content is the bank's, the
presentation is ours. Upload the bank's own CAM document in *Masters → CAM template*
and every export is rendered onto it instead — section content placed under the
matching heading, and a table **already drawn** under that heading populated cell by
cell, keyed on its row labels and column headers rather than on position, so the
bank's borders, banding, widths and fonts survive exactly.

It is a formatter, not an agent: no model runs at export, so the exported text is the
memo that was reviewed and finalised, byte for byte (**[ADR-0019](docs/adr/0019-the-house-template-is-populated-by-a-formatter-not-an-agent.md)**).
Nothing is dropped — a row the template did not draw is appended as a clone of the
table's last row, and a section the template anchors no heading for goes to the end
under a heading of its own. Every such adjustment is counted and named, and
**Template check** on a memo runs the whole export as a dry run so a gap is found
before a committee pack goes out rather than in the room. `?house=false` on the export
forces the generic render for comparison; the audit event records which one produced
each file, by hash.

## Going back to what a section used to say

Every editing SESSION on a section is a version an analyst can return to. Autosave
extends the open session rather than minting a row per keystroke, but a session
closes — the same author coming back after half an hour starts a new one — so
yesterday's text is still there today. It used not to be: coalescing had no time
bound, so an analyst who edited on Monday and returned on Tuesday overwrote
Monday's row and Monday's text was gone, with nothing in the history saying it had
existed (**[ADR-0021](docs/adr/0021-a-version-that-can-be-overwritten-forever-is-not-a-version.md)**).

**History** on any section lists every version with its span — "14:02 → 14:41" for
a sitting typed over forty minutes — who wrote it, and whether it came from the
model or from a person. Tick two to compare them, or **Restore** one. Restoring
appends: the text comes back as a new version named *Restored from v3*, and the
version restored away from stays in the list. Nothing in the history is ever
removed, and a finalised memo's history stays readable while its text can no
longer change.

## The assistant follows the bank's rules, not its own

The chat panel beside a section is the same model, under the same rules, as the one
that drafted it. Both are composed from the bank's **standing rules** master (the
house method — presentation currency, how to annualise a part-year figure, when
third-party support may be credited, the bank's rating notation) and from a
role-specific master; the assistant's is `agent_copilot_rules`, published under
maker-checker like the other six agents' rules. Change either master and the next
turn changes; no deployment.

The rules are resolved before the assistant sees them. A rule that reads *"write up
in `{{presentation_currency}}`"* arrives as *"write up in AED"*, filled from the
placeholder set captured on the run and snapshotted onto the memo — so an assistant
editing a memo signed in March is bound by the rules and the rate it was written
under, not by June's.

This is about **method, not fabrication**. Asked to "add the interest cover" against
a section printing AED 400mn of EBITDA and AED 98.8mn of finance costs, an
ungoverned assistant writes 4.05x: correct arithmetic, real figures, and wrong by the
bank's method, which credits a guarantor's committed support and makes it 8.10x. Two
halves of one memo then contradict each other with nothing to say which followed
policy. Every suggestion now records the model that wrote it and the two master
versions that bound it, so the question is answerable after the fact
(**[ADR-0022](docs/adr/0022-the-editor-is-bound-by-what-bound-the-drafter.md)**).

If the masters service is unreachable the turn still happens, composed from the
platform's own no-fabrication core alone, and the suggestion's rule versions are
blank — the gap is recorded rather than guessed at.

## The platform arrives configured

Start it and it works. The master-config service installs the configuration the
product ships with on its first start — the twelve reference code lists (segment,
relationship, exposure country, product, currency, ORR grade, IFRS 9 stage and the
rest), the 24-type document list, the 73-industry taxonomy, the bank standing
rules, seven agents' rules, and the 26-section **CREDIT APPLICATION — FULL REVIEW**
with its section prompts, variants, sector metrics and policy checklists, plus twelve
document validity rules. 187 masters, and a transaction can be created and drafted
against them with nothing seeded by hand.

It used not to: a fresh installation had nothing published, so the transaction form
showed four silently empty pickers and a Create button that could never enable. The
defaults existed as a repository script that signs in as two dev-mode admin
accounts a deployment does not have.

**Every one of them is a master, so all of it is the bank's to change.** Amend a
code list, rewrite a section prompt, retire a list you do not use — under
maker-checker, with a maker, a checker, a version and a diff, like any other
configuration change. The workbench marks a master still on the shipped default
so an administrator can see what their bank has reviewed and what it has not, and
the version that arrived with the software names **no approver** — because nobody
approved it, and a plausible name in that column would forge the one fact
maker-checker exists to record.

**The install never overwrites.** It creates only masters that have never existed,
so an administrator's own versions survive a restart, a list they retired stays
retired, and a later release adding a new list installs just that one
(**[ADR-0023](docs/adr/0023-the-product-ships-its-own-configuration.md)**).

Configuration ships; demonstration data does not. No parties, documents, runs or
memos arrive with the product — `make showcase` is what puts a drafted memo in
front of you, and it says it is illustrative.

## A document goes out of date by a rule the bank sets

**Masters > Document validity** says, per document type, how long a document stays
current: a whole number of months or years, from the end of the period its label
names (`FY2024`, `Q3 2025`, `31 Mar 2026`) or from when the platform received it. An
industry report ships valid for 1 year from its period; annual reports, interim
reports, ratings, bureau reports, valuations, insurance, trade licences, screening,
web search and account conduct ship with illustrative defaults the bank should set to
its own credit policy. A type with no rule never expires. Expiry **flags and never
blocks**: each tag on the case's documents shows "valid until", "expires" or
"expired" with the basis it was dated on, and the case's readiness check lists
expired and expiring documents as warnings while the memo can still be drafted. The
`industry_report` rule also decides when the shared industry library's reports go
stale, and how old a newly found report may be, in place of
`CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS`, which stays only as the fallback when no rule is
published. A longer rule brings a stale report back only on evidence that it is free (a
reviewer's approval, or the receipt it was filed on), never one a reviewer rejected, and
holds it for a reviewer otherwise; what it changes in the library is on the audit trail,
on the business admin's Configuration changes page. A published rule the library cannot
parse is read as the master being unreadable, never as "no rule". "Expiring soon" is
`CAM_DOCUMENT_VALIDITY_WARNING_DAYS` (30)
(**[ADR-0041](docs/adr/0041-a-document-goes-stale-by-a-rule-on-its-type-and-is-flagged-not-refused.md)**).

## Each section asks the outside world its own question

External grounding used to be one search per run — the borrower's name and its
industry — handed whole to every section that had opted in. So the section on
sector outlook and the section on management reputation received identical
snippets, and Financial Analysis, whose figures must come from the statements,
received them too.

A section now declares its own queries on its own prompt master, under
maker-checker with its wording and its structural contract:

```json
"external_queries": [
  {"kind": "search", "query": "{{industry_name}} demand outlook {{exposure_countries}}",
   "recency_days": 730},
  {"kind": "news", "query": "{{subject_name}} litigation OR adverse", "recency_days": 365}
]
```

Every distinct question is resolved, de-duplicated and searched **once per run**,
then snapshotted on the run and routed back only to the section that asked. Two
sections asking the same thing cost one search; a retry re-reads the snapshot
rather than a changed web; and a memo can still answer, a year later, what it
searched for. A query naming `{{subject_name}}` is fanned out per assessed party,
so a guarantor's adverse media lands in the guarantor's block and not in the
obligor's.

Declaring queries on a section that has not opted into external context is
refused — otherwise they would be stored, approved and silently never run. A
section that declares none keeps the run-level default, so a bank that has
authored no queries sees no change
(**[ADR-0025](docs/adr/0025-a-section-asks-its-own-question.md)**).

### Where a connector query actually goes

`connector_news_provider` and `connector_search_provider` select the backend per
kind — `endpoint` (the default: POST the URL the bank configures) or `serpapi`.
Per kind because buying general web search from a search vendor and adverse
media from a specialist is the normal arrangement; `endpoint` by default because
for some banks a licensed feed is the only lawful source, and upgrading must not
move them off it. There is no `off`: the business-admin toggle already owns
that.

The vendor gets the section's own question, verbatim — the borrower's name is
not appended, because the query is a governed value on an approved prompt master
and a platform that edits it is searching for something nobody approved. The
declared `recency_days` becomes an **exact** date window rather than one of
Google's `qdr` buckets, which would drop the filter entirely on a 730-day
question while the annexure still disclosed it as two years. The API key is read
from the env var named by `connector_serpapi_key_env` and never stored — and
because the vendor authenticates by query parameter, the request URL is itself a
secret, so no log line on that path ever carries it. The vendor is called with
no platform credential and no correlation id.

**A search that did not happen is now disclosed rather than dropped.** Every
connector failure used to return an empty list — which is also what a screen
that ran and found nothing adverse returns. So an outage, a refusal, a malformed
body or an exhausted search plan were indistinguishable from a clean screen: no
findings, no gap, nothing in the trailer. With a bank-built endpoint that was a
latent defect; with a metered vendor a rate limit is a Tuesday, and the memo
would quietly assert a clearance nobody obtained. Now:

- **the search ran** → its documents, possibly none (zero hits is a real
  finding, and must not be dressed up as an outstanding screen);
- **the search did not run** → a stand-in document that says so and names the
  reason, so the memo discloses the screen as outstanding
  (**[ADR-0027](docs/adr/0027-a-search-vendor-is-one-provider-among-two.md)**).

`connector_max_queries_per_run` caps the distinct queries one run may perform.
It **ships at 0 — no cap**, because a spend ceiling is a commercial decision, but
the knob is there: a 26-section format declaring four queries each is 104
searches for one memo in the worst case, and de-duplication bounds the size of
each answer rather than the number of questions. Where a cap is set, the
questions taken are the first N in template order, and a question the cap refuses
is disclosed in the memo like any other search that did not run — a budget that
quietly shrinks a credit memo is worse than no budget.

Still open before this is switched on in anger: nothing reports what a run spent
(it is derivable from the run's snapshot but has no surface), and
confidentiality — sending a borrower's name to a search vendor tells that vendor
the bank is looking at that borrower, which some jurisdictions will refuse
outright and which wants a per-country switch rather than a global toggle.

### Web text is context for prose, never a source for a figure

A number in a news snippet used to become evidence. The extraction agent was
handed every grounding document, connector documents included; it returned facts
with a source and a verbatim quote; and figure tracing then followed a printed
figure to one of those facts and marked it **quoted from a source** — the same
green chip, the same evidence card, as a figure traced to the audited accounts. A
reviewer clicking through could not tell them apart, which is the one thing the
evidence panel exists to let them do.

The distinction is not a matter of degree. A document the bank holds arrived
through intake: received from a named party, virus-scanned, hashed, tagged to a
doctype, attributed to an obligor. A web snippet is a paragraph a vendor's ranker
returned.

So external material is now **withheld from the fact extractor** at the genai
boundary — deterministically, rather than by asking a model to report its own
sources honestly — and **kept for the drafter**, because prose legitimately quotes
a sector outlook and the no-fabrication backstop needs the same text or it
reports a figure genuinely present in the snippet as invented.

A figure whose only source is external is therefore never `quoted` and never
`derived`. It is unattributed, flagged `in_external`, and said out loud in three
places: a purple chip in the evidence panel, a separate `external_only` count on
the run view, and — the one that matters, because a credit committee never opens
the app — a line in the memo's own Data Gaps trailer:

> **Figures taken from external material only** (context, not evidence — no
> credit figure may rest on these):
> - Business & Operations: 31.4, 8.7

A figure the bank's own file also states is not downgraded, and neither is a
placeholder value a search result happens to repeat — flagging either would be a
false finding, and false findings are how a disclosure surface stops being read
(**[ADR-0026](docs/adr/0026-external-grounding-is-not-evidence.md)**).

Still open before a vendor goes live: a memo drafted partly from the web should
say which searches ran, not only which figures rest on them.

### The memo names what each section was drafted from

Figure-level citations answer "where did this number come from". They say nothing
about a section that carries no numbers, and nothing about prose — a paragraph on
concentration risk is a *reading* of a receivables ageing, not a restatement of
it, so there is no sentence in the file to point at.

So the pack now carries a **Sources** appendix: per section, the documents that
block was drafted from, each with the tightest locator its evidence actually
supports.

> **Sources**
>
> *Documents this draft was generated from, by section. Each line says whether a
> document was sent whole or read in parts, which passages were sent, and any pages
> not read. A locator names pages only where the evidence pins them, and otherwise
> passage numbers or the whole document.*
>
> **4. Financial Analysis**
> Annual report — FY2025 (Contoso_annual_report_FY2025.pdf), read in full in 6 parts (pp. 1–300); passages sent: pp. 4–7, 12
> Management accounts — Jun-2025 (Contoso_MA_Jun2025.pdf), whole document
>
> **3. Industry & Market Analysis**
> Industry report — Steel (external), whole document

Three locators, because three different things are known. **Pages** when the
document's own page map pins the passages a section was sent to pages a reviewer
can turn to. **Passages** when the document was narrowed but its format maps
nothing to pages. **Whole document** when the drafter was handed the file entire
— which is every document that fits the call, and is a complete answer rather
than a missing one. Citing "pp. 4–7" of a file nobody narrowed would be the
invented precision this platform refuses everywhere else. A long document also
says how it was read: in full in parts before drafting, or "not read in full"
when no reading covered it, and any pages not read are named, with their reason
in the gap trailer (ADR-0049).

This closes half of the open item above: an external search that fed a section is
now named on the page, beside the documents, marked external. What a reader still
cannot tell from the appendix is **which** page backed **which** sentence — that
is figure-level citation's job, and only figures have it
(**[ADR-0038](docs/adr/0038-a-locator-claims-no-precision-the-evidence-lacks.md)**).

## An entity's published documents, and its industry's reports, fetched only where the source allows it

On a case, the **Public documents** card takes one entity — a party of the
transaction, or any company by name, with its LEI, country, registration number or
stock code if the analyst has them — and fetches what it publishes: the annual
report and audited financials, and also interim reports, results announcements,
investor presentations, call transcripts, ESG and governance reports, ratings and
prospectuses (all ten ticked by default). It is the eleventh service,
`retrieval` on :8110, behind the gateway at `/api/retrieval`.

What it does depends on the country, which is the bank's specification (§7)
rather than a choice made here:

- **An official feed** — SEC EDGAR (US), Companies House (UK), EDINET (Japan),
  OpenDART (Korea) — for the kinds that feed carries. No search runs for those.
  Brazil's CVM is named a feed by the specification and is still unconfirmed, so it
  sends nothing until the bank confirms it.
- **The company's own website** everywhere else that is cleared: a SerpApi search
  that only FINDS links, then the four checks of §4 — the terms of use do not
  forbid robots, robots.txt leaves the investor section open, the file is on the
  company's own site and not an exchange's or a regulator's, and there is no login,
  human check or block. The checks hold for every hop: a company's link that
  redirects to an exchange, to a path robots.txt shuts or to another party's host
  is never sent, exactly as if it had been linked directly. The site must also
  prove it is the entity: its exact legal name and a registration number or stock
  code on the page.
- **An analyst**, whenever any of that fails or cannot be told. The card lists each
  document the tool could not fetch with the reason in plain words and the links it
  found, so the analyst starts where the tool stopped.

**What it will never do, whoever asks.** Every request leaves through one fetcher
that sends GET and nothing else, keeps and sends no cookie, names itself honestly
instead of posing as a browser, and stops at the first login, captcha, block or
rate limit without a second attempt. A static test fails the build if any other
module opens a connection of its own. Getting past such a control can be
unauthorised access under the law of several target markets, and a document
obtained that way cannot be defended in a credit file — so a barrier is a stop and
a person, never a puzzle. **The stop outlives the lookup.** A site that refused is
sent nothing by any later lookup, for any entity, until a reviewer decides its
review item. An official feed, GLEIF or the search vendor that refused is sent
nothing until a cool-down ends: its own `Retry-After`, capped at a day, or else an
hour for a rate limit and a day for anything else. A GLEIF refusal costs only
identification: the lookup goes on with what the analyst typed. A captcha
**widget** is judged by what the tool asked for. On a long page the tool asked for
as a page, such as an investor page with a newsletter signup, it guards a form the
tool never submits. In answer to a request for a report, or for robots.txt, it is
the gate. **Unclear means no**: terms the tool cannot read with
confidence are a fail, and a model reading the terms may resolve only what the
reader could not read (another language, an unfamiliar phrasing), never overrule
words the specification has already called a fail, such as "personal use only".

**Nothing is fetched until a business admin switches it on.** One setting, *Masters →
Settings → Documents from the internet* ("Fetch and store documents from the internet",
`internet_documents_enabled`), covers everything this service sends to the internet —
GLEIF, the registry feeds, the searches that find a company's site and an industry's
reports, robots.txt, terms, pages and files — and keeping what it fetches in the industry
library and filing it into cases. It **ships off**, on a new installation and after an
upgrade alike, and developer mode does not turn it on. While it is off, the Public
documents and Industry reports cards say so and offer no lookup, the service refuses one
(`409 internet_documents_off`) before writing anything, a lookup already running stops at
its next request (about ten seconds after the change) with nothing more sent, stored or
filed, and the industry library keeps its reports but files, opens, approves and rejects
none of them. Documents already filed in cases, receipts, uploads and the memo's web search
and news connectors are not affected: the connectors have their own switches. A setting
that cannot be read counts as off. One business admin switches it, with no maker-checker,
and the change is on the audit trail as `settings.internet_documents_changed`
(**[ADR-0042](docs/adr/0042-fetching-and-storing-documents-from-the-internet-is-behind-one-admin-switch.md)**).

**Nothing is sent until the operator is named.** Every request carries the
operator's own contact in its User-Agent, so a site that objects has somebody to
tell. **`CAM_RETRIEVAL_CONTACT` is required to fetch anything**: with it empty the
service sends no request at all — not to GLEIF, a feed or a site — and every kind
falls back to an analyst as `fetch_failed`, with a reason the case card shows as an
operator's setup step. No default contact ships anywhere, because one copied from
an example would name somebody else; the service logs a warning at startup, and
`make stack` and the start scripts print one.

**A site the gate could not clear goes to a review queue** (Governance → Public
documents). A reviewer's verdict is remembered in the link register and reused for
every later entity on that site, so the queue shrinks as the register fills. A
reviewer may settle terms the tool could not read with confidence — the terms as
they read them, so a change asks again — and may vouch for a CDN that serves the
company's files. A reviewer can never clear terms that forbid robots, which would
lower the permission bar (the queue refuses `allowed` on such a site and says why),
and never robots.txt or a barrier, which are the site's own live instruction and
are re-read on every visit. Deciding a barrier's item lets the tool ask that site
again, and the site's answer decides. When a site's terms change to permit robots,
the tool closes its "terms forbid" items itself.

**What arrives is evidence, with a receipt.** A fetched document is filed into the
case through the ordinary intake pipeline — scanned, hashed, typed by its kind —
stamped `retrieved`, beside a **permission receipt** holding robots.txt as read
that day, the terms as last read and the date of that reading (`terms_read_at`;
§8 re-reads them yearly, or when robots.txt changes), where the file was found, its
hashes and the time. **Every download gets a receipt**, filed or not: its
`outcome` says whether it was filed, or was not the document, was quarantined,
was refused by the document service, or failed the virus scan.
Unlike a web search result (ADR-0026), an entity's own published audited accounts
are primary evidence, and figures in them can be cited like those in any other
document in the file. A filing published as HTML or XML is filed as its text, with
the original's hash on the receipt.

**No country is cleared until the bank clears it.** Clearance is a per-country
legal sign-off (§10): `PATCH /api/retrieval/countries/{iso2}` refuses any change
without the sign-off reference it rests on. `make stack` runs in developer mode,
and there an overlay treats every country as cleared so the demonstration works;
the overlay is never written to the countries table, waives only the sign-off —
every check and barrier still applies — stamps each receipt `demo_default`, and
shows a banner saying it is not a legal sign-off. A deployment, with dev mode off,
fetches nowhere until a country has a recorded sign-off.

### Industry reports: fetched once, filed into every case of the industry

On a case, the **Industry reports** card, after Public documents, asks for the
case's industry's reports:
outlooks and sector reviews written by somebody other than the borrower, such as a
consultancy, a trade body or a research house. The industry comes from the case and
the country from its first country of exposure. The analyst can change the industry,
choose another of the case's countries of exposure, or choose **Global**, which asks
for reports about no one country and is gated on the case's first country. The
service refuses a country the case is not exposed to. They come from **open web
search**, with no list of approved publishers, which is the user's decision. They are
kept in a **shared library**:

- **Fetched once.** A report is downloaded once for its industry and country. Every
  later case of that industry is filed the library's copy with no request to anyone.
  The search runs only while the library holds fewer than three active reports
  (`CAM_RETRIEVAL_INDUSTRY_MIN_REPORTS`), or when the analyst ticks "Refresh from the
  web". A report whose file a paywall once refused is not counted among them, since no
  case is ever filed it.
- **Each case keeps its own copy.** A report is filed into each case as that case's
  own document, so each case's retention and legal hold apply to exactly what it
  holds. A shared document would answer to whichever case filed it. It is filed into
  a case once: a report the analyst removed is not filed back. It never has a
  party inferred for it, fetched or uploaded, because it is about the market, not
  one obligor, so it reaches every obligor's part of a per-entity section. A party
  the analyst chooses is kept.
- **Only from the publisher's own site.** Every request goes through the same fetcher
  and the same four checks, read for the publisher's site. A copy on a re-upload,
  document-sharing or library-mirror site (Scribd, dokumen.pub, ebin.pub, PDFCOFFEE,
  Course Hero, ResearchGate, the Z-Library and Library Genesis mirrors and others) is
  never fetched, because a paid study uploaded somewhere else is still a paid study.
- **Filed only on evidence that it is free.** A report is filed only when a page of the
  publisher's own that sells nothing links that exact file, at the file's own host and
  path (the page may be on any host of the publisher's domain, and the folder pages the
  file sits under are read for one too, though never a web server's automatic directory
  listing), or when the file says that this copy is released under a named open licence
  (Creative Commons, the Open Government Licence or the public domain; "free of charge"
  is not one). Selling wording on a page that sells the report ("buy this report",
  "order now", "members-only", "add to cart", a licence tier, or a price put on sale,
  read in the page's buttons and images' labels too), HTTP 402, or a mark on the
  report's own first pages naming whose copy it is ("Licensed to: Gulf Commercial Bank
  PJSC", "Licensed to: You", "Licensee:", a line saying the copy is free to a
  subscription's members) makes it a paid report, which is never fetched or filed. A
  market figure counted in its units ("prices averaged USD 650/t", "a USD 120 billion
  market", "AED 1,450 per sq ft") is no price; one printed without its unit ("the iron
  ore price averaged USD 105") is a price nothing explains, because no market verb makes
  an amount clean. A
  page whose wording sells is never followed to any file it links. Anything in between
  is **held for a reviewer**, filed into no case: a selling page that lists it among
  other reports, or prints its title; a page in front of it that offers a sample, asks
  to be asked for a copy, wants an email before the download, speaks of members' or
  subscribers' access, asks you to buy or order the report in plain words ("Buy the
  report", "Subscribe today to read the full report"; a print copy alone, or a copy the
  same clause says is free to everyone, holds nothing, while "Purchase a copy, free of
  charge to subscribers" and "Buy a printed copy of the report and the PDF" hold), or
  prints a price nothing explains (in the Gulf's and the IMF list's other forms too, "SR
  18,500", "Dhs 18,500", "Rs. 1,25,000", a Gulf price beside no sale form,
  `<dd>BD 95</dd>` or `<p class="price">SR 18500</p>`, and a code that is also a word
  beside a small number, "RON 95"; a currency word before a small number or a year,
  "Euro 6" or "Euro 2024", is never walled, so "This report examines demand for Euro 6
  trucks" and "Order books for Euro 6 trucks rose 20%" hold the report and never refuse
  it); a mark beside a line calling this copy free, a buyer's stamp worded off its label
  form ("Copy issued to: …", "Prepared for: …", a bulleted "• Downloaded by …", "Licensed
  to Gulf Commercial Bank PJSC" with no colon, "Sold to …" or "Customer: …" at a line's
  start, "The files are for the exclusive use of …"), an insurer's "Premium Report" or
  "Premium Study" title, a page's "available to members and non-members for a fee", or a release line to member
  institutions narrowed in words the tool cannot be sure of ("in good standing", "upon
  payment of the annual fee", "which have purchased a seat"); a reading the tool can
  only match on loose wording holds
  a report and never refuses it or withdraws it; a file that says it is
  a sample of a paid report; a search for its
  own page that could not be made; or simply no page that vouches for it. A
  newsletter box, a cart link in the menu or a table of contents holds nothing. A page's wall covers the report the page names, by any of the titles the report
  is known by, and the one report file it links, so a shop on a publisher's home page
  refuses the one report it links but not the several free reports another home page
  links. The lookup decides every candidate before it files anything, so the order of
  the search results cannot let one through. A report the search linked directly is
  searched for by **its own page**, up to three times, one per distinct title, for a
  wall and for the clean page that vouches for it. A report already in the library
  whose paywall a later lookup meets is **withdrawn**: no new case gets it, and the
  cases that hold it keep their copies. A file a paywall once refused is refused for
  good, however old the paywall's record, and a later download of it under any lookup's
  paywall withdraws every library entry of it. A paywall is not a barrier the site put up, so
  it never keeps a company's own public-document lookup off its site.
- **A report is its bytes, in every industry.** A reviewer's rejection of a report
  holds for every industry, a report withdrawn for one is refused for all, and one
  held for a doubt in one industry is held in all of them. A report held in one
  industry only because nothing vouched for it there is filed by another industry on
  its own evidence.
- **Only a recent, full report about the industry.** It must name the industry itself,
  or carry a distinctive word of its name on its title line, never a series banner or
  a publisher's name above the title (the sector's name is not enough, and "real",
  "retail" or "centre" is no distinctive word), have been **published** recently
  enough for the `industry_report` document validity rule (the shipped 1 year from its
  period's end takes 2025 or later on 30 October 2026; with no rule published, no more
  than two years, `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS`; the year it forecasts does not
  count), and be a report of at least eight pages, not a summary, flyer, press release
  or teaser. A report the rule no longer finds valid turns **stale**, and a newer
  edition or a same-year reissue from the same publisher **supersedes** the older.
  Neither reaches a new case. A stale report a longer rule makes valid again is active
  only on evidence that it is free, and is held for a reviewer otherwise; a paywall or a
  doubt a lookup meets for a stale report withdraws or holds it as it would an active
  one, even when the lookup then refuses that download as too old, so the longer rule
  cannot bring back what the lookup met. A reviewer can retire a
  report, with a note, from Governance → Public documents → Industry library; a
  note the entry already had, such as why it was withdrawn, is kept.
- **Scoped to the markets it covers.** A report is filed into cases in the countries
  its title names (a capital such as Doha counts, a country inside an organisation's
  name such as "Kuwait Financial Centre" does not), the members of a region it names
  (GCC, MENA, ASEAN), or, when its title names none, the one to three countries its
  opening names at least twice (a publisher's address and a buyer's nationality do
  not count), or four or more that all belong to one region. One that calls itself
  global, or whose opening names none, or four or more of no one region, is filed
  into every case of the industry.
- **Licence terms are recorded, never a check.** A clause restricting commercial use
  or redistribution is quoted on the receipt, on the library entry and on the filed
  document, and flagged in the panel. Whether a credit memo is commercial use is the
  bank's question, and the receipt gives compliance the publisher's own words.
- **The country gate comes first.** An uncleared country gets nothing, not even what
  the library already holds. The publisher's own jurisdiction is not known, and is
  not gated.

**The held queue.** A report the lookup could not show to be free, and could not
show to be sold, is held for a reviewer rather than filed or refused. Four rounds of
review each found a sale worded in a way the tool did not recognise, so the tool no
longer files a report because it found no sale; it files only on evidence that the
publisher gives the report away, and asks a person about the rest. A held report is
kept in the library with its reason, its receipt and its bytes, is filed into no case
and cannot be cited. The case's **Industry reports** card shows it as "Held for an
analyst's review", with the reason in plain words and a link to the queue. A reviewer
(`retrieval:review`) clears it from Governance → Public documents → Industry library,
filtered to **Held**: **Approve**, with a note, makes it an active report, and the case
that held it, like every case of the industry, gets it on its next industry lookup;
**Reject**, with a note, retires it, deletes the held copy, and keeps a later search,
for any industry, from filing or holding it again. Before deciding, the reviewer can
**Open the held copy**, a download of the library's own bytes (audited); a report
withdrawn as a paid one, and any file a paywall refused, is never served, and a held
report whose file a paywall refused says "Its file was refused as a paid report, so it
cannot be opened or approved." and offers only Reject, while any other report of such a
file but a withdrawn one says "Its file was refused as a paid report, so the library will
not file it or open it." An approval re-runs supersession, so a held
older edition approved beside a newer one is kept as superseded, and the tab says so, unless
the library will not file that newer edition. An
approval is refused while a paywall the library has met since covers the report, or
whenever a paywall, however long ago, refused the same file (the refusal then names that
paywall and the day it was met), while the report's own first pages read as somebody's
licensed copy, or while the same file is withdrawn for another industry, and while the
document validity master cannot be read (or its rule cannot be parsed, or its answer is
not a list of rules, or holds a row that is no rule); an approval of a report the published rule has expired, or with no
rule published the age setting, leaves it stale, so a published rule that finds it valid
brings it back on that approval, and the dialog says so before you approve, naming
both. **At every start the service reads the library
again**: an entry whose own first pages now read as a paid copy is withdrawn, stale and
superseded ones included, and an entry filed with no evidence of a free release,
including those filed before the held queue existed, is held for a reviewer. **While
documents from the internet are switched off** (above), the queue waits: the Library tab
says so, a held report can be neither opened, approved nor rejected, a report that is not
held can still be retired, and the library files nothing into any case.

**These reports are evidence, by the user's decision.** An industry report is filed
as `industry_report`, which is not an external type. The fact extractor reads it,
and a figure from it can be cited in Business Assessment, Key Risks and Mitigants, or
Financial Analysis. That deliberately amends ADR-0026 for industry reports. The
concern the user overrode is stated in the ADR: open search plus evidence lets a
figure from any freely released PDF be cited, and nothing ranks publishers. Each
copy is labelled with its period, its publisher's host, its title and the start of
its hash, so a citation and the memo's Sources appendix name the publisher. Two
reports of one year, even two editions of one, are two sources. The three sections' prompts treat the report's figures as industry
benchmarks and context, never as the borrower's own
(**[ADR-0040](docs/adr/0040-an-industry-report-is-fetched-once-from-its-publisher-and-filed-as-evidence.md)**).

### What the operator must open

The retrieval service is the platform's only outbound fetcher to the public web.
Give it, **and no other service**, egress to:

| Host | For | Key (the env var's NAME is configured, never its value) |
|---|---|---|
| `api.gleif.org` | identifying the entity (LEI, exact legal name, country) | none |
| `serpapi.com` | the market lookup — finding links only | `SERPAPI_API_KEY`, named by `CAM_CONNECTOR_SERPAPI_KEY_ENV` (the same account as the search connector) |
| `www.sec.gov`, `data.sec.gov` | SEC EDGAR | none — SEC's fair-access policy refuses anonymous clients, and `CAM_RETRIEVAL_CONTACT` (required for every host here) is what names the operator |
| `api.company-information.service.gov.uk`, `document-api.company-information.service.gov.uk`, and the document storage host its content redirects to | Companies House | `COMPANIES_HOUSE_API_KEY`, named by `CAM_RETRIEVAL_COMPANIES_HOUSE_KEY_ENV` |
| `api.edinet-fsa.go.jp` | EDINET | `EDINET_API_KEY`, named by `CAM_RETRIEVAL_EDINET_KEY_ENV` |
| `opendart.fss.or.kr` | OpenDART | `DART_API_KEY`, named by `CAM_RETRIEVAL_DART_KEY_ENV` |
| companies' own websites, and industry publishers' own websites, HTTPS and HTTP | the company-site route, and industry reports | none |

The last row is arbitrary hosts, and industry reports widen it to any publisher an
open search returns, so it cannot be an allow-list of names: route the service
through the bank's egress proxy (`CAM_RETRIEVAL_HTTPS_PROXY` in compose,
with `NO_PROXY` kept for the gateway) and **keep private and internal address
ranges closed to it**. The fetcher refuses internal URLs, IP literals and any port
but the scheme's own, and on the real network it resolves each name just before
sending and refuses one that resolves to a private, loopback, link-local, reserved
or shared address. That narrows DNS rebinding and does not close it: the
connection resolves the name again, and a short-lived answer can change in
between. **The egress policy is the real control.** Brazil's `dados.cvm.gov.br`
needs nothing: the candidate feed sends no request.

Anything left closed fails closed, as a fallback naming why — a feed with no key is
`feed_unavailable`, a search with no key `lookup_unavailable` — never as an error
and never as a silent "nothing found". With the switch on and no country cleared, the one
request a lookup can still make is to GLEIF, and only when the analyst gave no country: the
lookup has to learn the country before it can refuse it. It asks exactly once, for
the strongest identifier given. `CAM_RETRIEVAL_LOOKUP_PROVIDER=`
(empty) switches the market lookup off entirely.

**Verified only against fixtures.** This repository's build environment has no
outbound network: every feed, GLEIF and SerpApi are implemented against their
documented APIs and exercised through recorded or hand-built responses, never
against the live services. The first live run in each market is the first time
they meet the real thing. All settings are in
[docs/contracts.md §9](docs/contracts.md); the reasoning, including what remains
the bank's to decide, is
**[ADR-0039](docs/adr/0039-a-public-document-is-fetched-only-where-its-source-permits-it.md)**,
for industry reports
**[ADR-0040](docs/adr/0040-an-industry-report-is-fetched-once-from-its-publisher-and-filed-as-evidence.md)**,
and for the admin switch over both
**[ADR-0042](docs/adr/0042-fetching-and-storing-documents-from-the-internet-is-behind-one-admin-switch.md)**.

## A revision is checked the way the draft was

A model-drafted section passes two deterministic checks before it reaches the
memo: its declared structure — exact rows, decimal places, and every total
recomputed from the constituents printed beside it — and figure tracing, which
follows each printed figure to a fact extracted from that section's own documents
or to the statements it is computed from.

Accepting a suggestion from the assistant used to run **neither**. So the one path
a person actually uses to change a memo was the one path with no arithmetic check
on it. An analyst asking *"add FY2025 to the table"* could accept a column whose
`Sub-Total` read 180.0 above figures summing to 165.0, with three new figures the
Data Gaps annexure said were unavailable — and nothing anywhere would say so.

Both checks now run on a proposal **when it is made**, so the reader sees what the
revision would break while there is still a decision to make, and **again at
accept** against the contract the section was drafted under, pinned on the run.

Only one finding is refused: a stated total its own figures contradict. That is
false on the page whatever the contract says. A missing mandated row, wrong
decimals or an untraceable figure are recorded on the version and in the audit
trail but never blocked — a contract can legitimately be narrower than what a
section now needs, and a platform that blocks a credit officer's edit because a
deterministic check disagreed with it has overruled the person accountable for the
memo (**[ADR-0024](docs/adr/0024-the-checks-that-bound-the-draft-bind-the-revision.md)**).

If the check cannot run, the version records *accepted unchecked* rather than a
pass, and the edit still goes through.

### A revision is reviewed in the document, not read in the chat

Asking for a change is the one path an analyst actually uses to edit a memo, and
the proposal arrived as a **unified diff inside the assistant's 372px rail**:
raw markdown `+`/`-` lines in monospace, under up to five warning paragraphs,
with Accept below all of it — so the button's position depended on what the
checks had found. The memo renders as markdown everywhere else in the product,
so judging a revision meant reading diff syntax in one column against a rendered
section in another. The format's Group Credit Appetite block is eight rows by
seven columns of AED'M; at 350px that is not a table, it is a table's source,
wrapped.

Side-by-side was measured before it was rejected: the document column is about
770px, two panes make 375px each, and that table needs 740px — so both halves
scroll sideways independently and the whole section is read twice to find the one
row that moved.

So a proposal is now a **review of the document**. It opens where the section
lives, at full width, and the service reports it as **blocks of the memo**:

- a **table is one block**, and its changed **cells** are outlined — "this table
  changed" is not a reviewable statement about a 56-cell grid;
- a changed paragraph is marked, with the **word runs that moved** listed beside
  it (beside, not highlighted inside: a mark that lands one word off puts a false
  strike-through in the text of a credit memo);
- a **removed block stays on screen**, struck through, in the position it
  occupied. A single pane cannot mark content that is not there, so without this
  a deleted paragraph is the change most likely to matter and least likely to be
  seen;
- reflow and re-bolding are **not** changes, and blocks are aligned rather than
  compared index by index — a review that reports everything as changed reports
  nothing.

The five warning paragraphs become a chip strip, ordered by consequence, with the
refusal first. **Accept, Reject and Ask again are pinned below the scrolling
body**, so the decision does not move. *Ask again* hands the instruction back to
the composer without sending it — the same words would produce the same refused
revision — and the proposal stays pending, because a follow-up question is not a
rejection. The conversation keeps a one-line referral: rejecting stays there,
accepting lives only where the change is on screen
(**[ADR-0028](docs/adr/0028-a-revision-is-reviewed-in-the-document.md)**).

**And the whole memo is swept at sign-off.** The accept path checks what the model
proposes; it cannot check what a person types — autosave fires 1.2 seconds after a
keystroke, so a check per save is not on. So every section a person edited by hand
is re-verified once, at the moment the text becomes the record. The Finalise
dialog shows what it found before anything is signed: what will block, what will
merely be on the memo, and which sections could not be checked at all. Model-drafted
sections are skipped — the pipeline already verified those and recorded its verdict
on the run.

**And the memo's own annexure is brought up to date.** The Data Gaps trailer
discloses what the run did not have; it was written at generation and never
recomputed, so a signed memo could assert figures the same memo said were
unavailable — a document arguing with itself, which costs a reader their reason to
trust any of it. At sign-off the trailer gains a short amendment naming the figures
added after drafting and any edited section that could not be re-checked. Appended,
never rewritten: the run's own disclosure stays word for word, and the amendment
says on its face when it was added.

## Two records, not one stream

**Configuration changes** is the maker-checker log: what changed in the bank's
masters and settings, who made it and who approved it. An auditor can switch it to
the whole event stream, because the tamper-evident hash chain covers every event in
sequence and a chain verified over a filtered slice is not a verification.

**Case activity** is a transaction's own record, and it answers four questions the
trail buried: what the memo cost, in wall clock and in tokens, per section and
overall across every generation of the case; who wrote the text a committee will
read, section by section; what was retried or failed, with the error; and in what
order it all happened. Wall clock and section time are shown apart rather than
summed — one measures how long the analyst waited, the other the work done, and
they differ whenever sections drafted in parallel.

### The trail takes what a person actually has

The record was complete — fifty-eight emit sites, hash-chained, scoped per role,
exportable, with a memo's whole lineage reconstructible from the stream alone.
It was also unusable in two specific ways.

**It could not be searched.** Every filter was a free-text box wanting an exact
value out of the platform's own vocabulary, and two of them were UUIDs. So the
one thing somebody arrives at an audit trail holding — a borrower's name, a
filename off a report, a content hash from a finding — could not be typed
anywhere on the page. There was no date range either, which is how auditors
actually scope work.

Now there is one search box. Typing *Acme Steel* answers with the **subjects** it
matched before the events:

> **Matched 4 subjects**
> Transaction · **Acme Steel Ltd** · 47 events · last 14 Jan 09:22
> Generation run · **Acme Steel Ltd** · 31 events
> Credit memo · **Acme Steel Ltd** · 22 events
> Document · **ACME_audited_FY2024.pdf** · 6 events

Pick one for its own history, or *Whole transaction* for everything sharing its
case — including the events that never mentioned the borrower at all. The search
also reaches the **detail text**, so a content hash pasted from a finding lands
on the upload it came from.

Making that work needed names in the trail, and the trail held IDs only. They are
captured **at emit time**, not resolved at query time: a name looked up today
would find a renamed borrower under the name it has *now*, not the name on the
memo that was signed. And they live inside `detail`, which the hash already
covers — a new top-level field would have changed the expected hash of every
event ever written and made *Verify chain* report tampering on a database nobody
had touched.

**It could not be read.** A row expanded to a JSON dump with `prev_hash` and
`hash` — the chain's plumbing — sitting in the same blob as the content. Each
action family now renders as the fact it records: a settings change as a
before → after table over *only the keys that moved*, a restore as `v2 → v7`
saying the earlier text came back as a new version rather than rewinding, a
document event led by its content hash. Anything unrecognised gets a readable
key/value table, because actions are added regularly and a renderer that knows
only what it was written for shows nothing for the newest events. **Show JSON**
is always there — an auditor is entitled to the raw record
(**[ADR-0029](docs/adr/0029-the-trail-is-searchable-by-what-a-person-has.md)**).

Still open: nothing backfills names onto events written before this, because the
guarantee that nothing ever writes to this table is worth more than the
convenience.

## Putting a memo into the bank's own document

Upload the bank's CAM template (.docx) under **Masters → CAM template** and every
export is rendered onto it: each section's content under the matching heading,
and a table already drawn under that heading filled **in place** — keyed on its
row labels and column headers, not on position — so the borders, banding, widths
and fonts stay the bank's.

The hard part is "the matching heading". Matching by text works exactly as well
as the two wordings being similar, which is not the same as their meaning the
same thing: a bank whose template says *"1. Obligor Background & Group
Structure"* shares no substring with a section called *Borrower Profile*, so that
content used to be appended at the end of the document. Disclosed, never silent —
but on a template written in a bank's own voice it happened to many of the
twenty-six sections at once.

So the mapping is now resolved by a ladder — exact text, then containment, then a
model choosing **from that template's own headings** for whatever is left — and
it is resolved **once, when the template is uploaded**, then stored. That timing
is the whole design rather than a convenience: `house.py` guarantees an export is
a pure function of stored content plus the template, so a model matching headings
*during* an export would let two exports of one finalised memo differ with
nothing in the trail saying so. Resolving at upload makes the model's answer
**configuration** — decided once, stamped with the model's identity, visible, and
correctable.

Three things keep that rung in its place. It is a **choice from a closed set**, so
a heading the template does not carry is discarded and a hallucinated anchor is
structurally impossible rather than unlikely. It is **never asked about a section
text matching already placed**, so it cannot overrule certainty. And below a
**0.70 confidence floor** the proposal is dropped and the section appended with a
disclosure — because appending content a committee can see is a visible
imperfection and filing it under the wrong heading is an invisible one.

The **Section mapping** panel on that tab shows every section against the heading
it will land under, badged by source, with the model's rows tinted until somebody
re-points them and a "Why" for each. Re-point any row from a dropdown of the
template's real headings, or choose *append at the end* deliberately — said once,
that is remembered rather than re-proposed
(**[ADR-0032](docs/adr/0032-a-heading-mapping-is-resolved-once-and-stored.md)**).

Still open: one section maps to at most one heading and vice versa, so a bank
template with a single heading for content the platform splits across two
sections needs one of them appended by hand. And with no model configured the
rung proposes by word overlap and caps itself below the floor, so it places
nothing — which is the honest outcome when nothing has read the meaning.

## Which prompt to write next

An administrator asking "which prompt should I work on next" had one number to go
on, and the platform read it wrongly: the share of memos whose signed text a
person had rewritten, reported as *"the strongest available evidence that its
prompt is weak"*, owned by Configuration, action *"open the prompt"*.

It is not evidence of that. The signed text differs from the model's draft when
the section's **evidence was absent from the pack** — no prompt can source a
figure from a document nobody uploaded, and writing `[not provided]` is the
prompt doing as it was told — when no model was configured, when the section is
the analyst's own **judgement** and no prompt can write an opinion they will sign,
when the **committee** asked for a change, and when **one person** rewrites
everything. For a section whose documents were missing on most of those memos,
that finding sent the wrong person to fix the wrong thing, while the real problem
— document collection — belongs to Credit.

So that rule is **gone from the dashboard** — a finding names an owner and an
action, and a number whose cause nobody has established can supply neither. The
prompts workbench instead has a **Suggested revisions** view built on two signals
that contain no inference at all, and one observation that is honest about being
ambiguous.

The signals come from things the platform was already recording and nobody was
reading. Every run writes down the prompt-lookup ladder it walked —
`selected.considered`, the more specific keys it looked for *first* and did not
find — so *seven real transactions wanted a steel variant of this section and
were served the generic one* is a fact, not an inference. Beside it, the
instructions analysts actually gave the assistant, grouped by the terms they
share. Proposals are ranked by **how many of those agree**, not by the largest
number.

The observation is the old number, rebuilt as a subtraction you can check:

> **9** of 12 memos were signed with text that was not the model's draft
> −5 ran without this section's declared evidence in the pack
> −2 were drafted by the offline stand-in, with no model configured
> **2 unexplained · 2 people** — either the prompt's wording, or a section that
> is the analyst's own judgement

It names no owner and offers no button, because that is all the number supports.
It ranks nothing either — letting it would restate the discarded claim as a
position in a list. And where *one* person wrote every unexplained redraft it
says so, because then the number is about their style rather than about what the
bank published (**[ADR-0031](docs/adr/0031-a-redraft-rate-is-an-observation-not-a-finding.md)**).

The de-confounding made the number *more* useful, not less: the same arithmetic
now routes a reader between "fix document collection" and "look at the wording",
which is the decision they actually have.

**Nothing on the page is model-written, and that is the point rather than a
limitation.** A prompt is a versioned master under maker-checker, so text derived
from analyst instructions and fed back into one would be unapproved instruction
on a round trip — which is what the whole architecture exists to prevent. A
cluster's label is the terms its members *share*; every quoted request is
byte-identical to what somebody typed. **Start a draft** copies the base prompt's
own *published* text with the variant's axes set, pre-fills the change note with
the evidence, and lands as draft v1 for a second admin to approve. The person
reading it is the control (**[ADR-0030](docs/adr/0030-evidence-about-a-prompt-is-not-a-prompt.md)**).

One detail worth the words: requests are clustered *after* dropping terms that
appear in most of a section's own corpus. Every request on the financial-analysis
section says "financial", and without that filter three requests asking for three
different things group into a cluster labelled `financial statement` that nobody
asked for — and a false cluster reads as evidence.

Still open: this addresses the administrator who authors masters. Nothing yet
learns a per-user style or curates output, which is a harder governance problem
kept deliberately separate — and the observation above is why one number cannot
serve both, since "this prompt is weak" and "this analyst has a voice" cannot be
the same measurement.

Three causes stay undeducted and land in the unexplained remainder, which is
where an unexplained thing belongs: a committee-driven rewrite is recorded
nowhere, content mandated from systems the platform does not read is invisible,
and a document that was *present but unusable* is a separate signal this does not
yet consult.

## What needs attention

The dashboard opens on a ranked list of **findings**, not a tile row. A finding is a
number *and* the rule that produced it, its threshold, its denominator, who owns it
(Credit, Configuration or Credit analysis), what to do, and the exact transactions
behind it — expandable in place, so a reader never has to go and find out which ones.
A memo signed while a required document was missing is blocking; a section rewritten
by hand on most memos is a weak prompt; a draft standing untouched for a week is
drift.

Two panels sit under it and neither is padding. **Checked and clear** lists the rules
that ran and found nothing, each with its denominator — a screen showing only
problems cannot be told apart from one whose rules are broken. **Could not be
assessed** lists the rules that could not run and states the arithmetic: *n=7, below
this rule's minimum of 20*; *the model provider is the offline stand-in, which never
emits a deviation*; *intake carries no facility amount, so a concentration would be a
count of transactions in which a very large facility weighs exactly as much as a
small overdraft*. None of it is rendered as a pass. The dashboard this replaced
printed "0 policy deviations" in a window where no control could produce one
(**[ADR-0020](docs/adr/0020-a-dashboard-is-a-list-of-findings-not-a-wall-of-numbers.md)**).

The grouped views — by segment, by industry, the cross, and the assessment split —
are preserved whole behind a disclosure, fetched only when opened.

## Moving configuration between environments

The seeded masters are a sample. At deployment, export the governed
configuration from one environment and import it into another — imports land
as **drafts**, so the target environment's maker-checker still controls what
goes live:

```bash
python scripts/masters_bundle.py export bundle.json --user admin1
python scripts/masters_bundle.py import bundle.json --user admin1 --gateway https://target:8080
```

(`GET /api/masters/export-bundle` / `POST /api/masters/import-bundle` for CI-driven promotion.)

## Industries and sub-industries

- **Two levels** (ADR-0052). The screens call the master's sector the **Industry** and its industry
  the **Sub-industry**; the stored codes are unchanged. A Sub-industry is optional at intake: a
  case without one is filed under its Industry. Prompt variants, KPI sets and knowledge-base guides
  may be written for either level, and a Sub-industry with none of its own uses its Industry's.

## Model calls, the run's own record, and the limits on settings

- **A PDF goes to the model as the file itself** (ADR-0053). A PDF a memo call sends whole is sent
  as the PDF file where the call's budget has room for its pages' pictures, so the model sees each
  page as printed. The platform still extracts every file, and the figure checks read that text.
  An endpoint that refuses a file is sent the text. On by default;
  `CAM_DOCUMENT_OBJECTS_ENABLED=false` sends text only. A scanned PDF counts as present and is read
  as the file; the sources name its pages with no text, whose figures are not checked.
- **No ceiling of the platform's on a model call** (ADR-0051). A reply runs to the model's own
  maximum, and one cut at a length limit is refused (`reply_cut_off`), never put in the memo as
  if complete. A call's documents fill the model's own window, less a reserve and the
  knowledge-base block, so a long annual report goes whole to each section that uses it and is
  read in parts only beyond the window. A call may run 30 minutes; a streamed reply silent for
  2 minutes is tried again.
- **A model call is retried in one place, inside one deadline** (ADR-0043). genai retries a
  call on 408, 429, 5xx, 529, a timeout or a lost connection, at most `CAM_GENAI_MAX_ATTEMPTS`
  (4) times in all, and never past `CAM_GENAI_DEADLINE_SECONDS` (1,800 s) or the shorter wait its
  caller sends. A failure reads in codes ("model endpoint returned 529 (overloaded_error) after
  4 attempts"), never in the provider's words, and each live call's attempts, request id and
  model are kept in the section's trace.
- **A long section is not taken away from the worker running it** (ADR-0044). A running section
  renews its lease; a section whose worker has gone is queued again; a worker that lost its
  claim writes nothing.
- **The run page checks the run's own audit record** (ADR-0045). It compares what the run did
  with what the trail holds and says complete, in progress, incomplete (naming what is
  missing, and for which section and party) or not assessable. A run created before this
  release is not assessable.
- **Every number has one range** (ADR-0046). `common/limits.py` holds it: a setting outside it
  is refused when it is saved, a deployment value outside it stops the service at startup, and
  a stored value found outside it is clamped where it is used, with a record saying so.
- **The approver sees what a change affects** (ADR-0047). Approving or retiring a master shows
  what it blocks, what it weakens, what it changes and what could not be assessed, and a version
  scheduled to come into force blocks the retirement of anything it needs.

## The sector knowledge base

- **The bank's guides, in the model's own words** (ADR-0048). Under *Knowledge base*, a business
  admin uploads past proposals, sector studies and notes, or names a finalised memo. The model
  writes generic notes for each section of the memo template, a screen takes out the names,
  identifiers and amounts it can recognise, and the admin reads the guide before and after and
  accepts it. The screen's words cover the bank's markets, and it is a backstop, not a complete
  list: a name that stays once is left to the admin's review (D-17). The file and its text are
  never stored, and every version of a guide is kept.
- **The guides learn from analysts' edits** (D-18). When a memo is finalised, what its analysts
  changed in the model's first draft is read, and the model suggests a change to the sector's
  guide in its own words. An admin accepts or discards it, as for any upload; the edits
  themselves are never kept.
- **Every call of a memo starts with them.** A run reads the general guide and the guides for
  its sectors once and freezes them. Every model call for the memo, the chat included, starts
  with that same block, so the provider can cache it. The memo's trailer names the guides its
  sections were sent, with their versions, says they are screened for borrower names and
  figures and reviewed by an admin, and says nothing in the memo is evidenced by them.

## Layout

```
src/cam/
  common/            settings · SQLAlchemy plumbing · JWT+RBAC (BRD §4 matrix)
                     · audit client · correlation id · placeholders · markdown
                     · document validity (pure: the period arithmetic)
  gateway/           APIM stand-in: routing, authN, throttling, GenAI lockout
  services/
    auth/            dev IdP stub (swap for bank OIDC) · users · preferences
    master_config/   8 versioned master types (prompts, template, doctypes,
                     industries, KPI sets, code lists, policies, validities),
                     maker-checker engine, CSV bulk, resolve
    document/        cases · VAF intake (quarantine) · tags · completeness
                     · the sector knowledge base (knowledge/)
    tagging/         synonym/keyword classifier with confidence + threshold
    orchestration/   runs · version snapshots · DB-backed section queue · workers
                     · the portfolio view over runs (/api/analytics)
    genai/           layered prompt assembly · injection defence · providers ·
                     untraceable-figure check
    output/          CAM working copy · versions/diffs · chat + tracked
                     suggestions · finalise · DOCX/PDF export (draft watermark)
                     · the bank's own .docx template, populated deterministically
    audit/           append-only hash-chained events · lineage · export · MRM sample
    retrieval/       an entity's published documents from official feeds or its own
                     site, only where permitted — the one polite fetcher, the
                     permission gate, the link register, permission receipts — and
                     its industry's reports by open search into a shared library
frontend/            React SPA (login, masters workbench, case/document/tag
                     screens, run progress, CAM workspace with chat, audit)
seed/                the bank's DEFAULT MASTERS, as editable data — document
                     list (with which are critical), code lists, industries,
                     sector metrics, credit policy, document validity rules,
                     house style, agent rules, the template and its 26 section
                     prompts. Edit a file,
                     `make seed-check`, `make seed`. See seed/README.md
scripts/             run_stack.py · seed_cbuae_format.py (publishes seed/ under
                     maker-checker) · check_seed.py · seed_showcase.py ·
                     e2e_demo.py (AC-1…AC-6) · seed_demo.py (the e2e's fixture)
                     demo_cbuae_format.py — reports the generated structure
                     against the bank's 26-section CREDIT APPLICATION - FULL
                     REVIEW
tests/               10451 tests across all services (196 files)
```

