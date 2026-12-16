# ADR-0025 — A section asks its own question, and the bank decides what it asks

**Status:** accepted · **Date:** 2026-09-03

## Context

The platform has had external grounding since the connector framework went in:
two kinds (`news`, `search`), a bank-admin toggle per kind, a per-section opt-in
(`uses_external_context`), a fail-open fetch with a timeout and an item cap, and
an honest stand-in that discloses *"no search was performed"* when a connector is
enabled with no endpoint.

What it did not have was a **question**.

The fetch was one call per run per kind, keyed on the borrower's name and its
industry. Every opted-in section then received the whole pool:

```python
if prompt_payload.get("uses_external_context"):
    for docs in (resolution.get("connector_context") or {}).values():
        grounding += docs
```

So the section on industry outlook and the section on management reputation were
handed identical snippets, and neither got what it needed. A borrower-and-industry
screen is a reasonable first approximation of what *a memo* needs and a poor
approximation of what *any section* needs.

And it had a sharper edge. `uses_external_context` is a single boolean, so the
only choice available was all-or-nothing per section — which meant the sections
that most wanted a sector outlook were pushed to opt in alongside the one section
that should never read web text at all. Financial Analysis's figures must come
from the statements; the last thing it should be grounded on is a press summary
with numbers in it.

## Decision

**A section declares its own queries, on its own prompt master, and the platform
fetches each distinct question once per run.**

### 1. The query is governed configuration

`external_queries` on the prompt master, under maker-checker with the section's
wording, its source doc types and its structural contract:

```json
"external_queries": [
  {"kind": "search", "query": "{{industry_name}} demand outlook {{exposure_countries}}",
   "recency_days": 730},
  {"kind": "news", "query": "{{subject_name}} litigation OR adverse", "recency_days": 365}
]
```

What a bank's platform types into a search box about its own borrowers is the
bank's decision. It is not something to leave to whatever the code happened to
hard-code — the same argument ADR-0022 made for the assistant's rules, and it
applies with more force here, because this one leaves the building.

### 2. Resolved, de-duplicated and fetched at RUN CREATION

Every declared query across the resolved sections is collected, its placeholders
filled, de-duplicated by key, and each distinct one fetched once and snapshotted
into `resolution["connector_context"]` keyed by the question.

That preserves four properties the run-level fetch already had, every one of
which a per-section vendor call in the worker would have broken:

- **one call per distinct need** — two sections asking the same thing pay once;
- **an immutable snapshot** — the memo records what the web said when it was
  drafted, so disclosure is deterministic and a retry re-reads the snapshot
  rather than a changed web;
- **a bounded bill** — cost scales with distinct questions, not with sections, so
  a 26-section format does not mean 26 vendor calls;
- **no vendor call on the drafting path** — a section retried at 2am does not
  depend on a search vendor being up.

The snapshot stores the question beside its results, not just a hash, because
*"what did this memo search for"* gets asked of a signed memo a year later and an
opaque key cannot answer it.

### 3. A query naming the subject is fanned out per assessed party

A per-entity section (FR-D12) drafts one block per party. A query naming
`{{subject_name}}` is about *that block's* party, so it is resolved per party at
run creation — where the parties are known — and each block then looks up its
own key. The guarantor's adverse media goes in the guarantor's block, not in the
obligor's.

A query that does not name the subject is collected once. That saves no vendor
call (the same words key the same for every party, so de-duplication would
collapse them regardless); it is there to say what the query *is* — a question
about the sector, asked once.

### 4. The tokens a query may use are a subset of the prompt's

`QUERY_TOKENS` is eight placeholders: `borrower_name`, `subject_name`,
`industry_name`, `exposure_countries`, `case_type`, `relationship`,
`presentation_currency`, `today`.

Deliberately smaller than what a prompt may interpolate. `{{industry_kpis}}` and
`{{exchange_rates}}` render as multi-line blocks, and a block pasted into a
search box is not a search — it spends a vendor credit to retrieve nonsense that
the model then has to be trusted to ignore. Refusing it at publish, with the
reason, is cheaper than explaining it afterwards.

A query left with an unresolved token is **dropped rather than sent**, as a
backstop: `resolve_placeholders` substitutes `[not available]`, and searching for
*"Acme Steel [not available] outlook"* buys noise.

### 5. Declaring queries without opting in is refused

The `checks`-without-`structure` trap, exactly. A section that declares what to
search for while `uses_external_context` is false would have its queries stored,
approved under maker-checker, and silently never run — with nothing on any screen
saying so. The validator names it and says which of the two to change.

### 6. Nothing changes for a bank that has authored none

A section that declares no queries still receives the run-level default under a
reserved `default:` key. The default itself is only fetched when some opted-in
section needs it — it exists for backward compatibility, not as a fifth search
nobody asked for.

A run created before any of this has a snapshot keyed by connector *kind* whose
values are plain lists. Its sections keep behaving exactly as they did: a memo
half-drafted before an upgrade must not change what its remaining sections are
grounded on.

The connector request body gains `query` and `recency_days` **only when the
caller has one**, so the default sends the byte-identical body it always did and
a bank's existing adapter is untouched. An adapter that ignores the new fields
degrades to what it does today — a borrower-and-industry screen rather than the
section's own question.

## Consequences

**Sections get different input, which was the point.** Verified on a three-section
probe: the business section received only its sector outlook, the per-entity risk
section only its guarantor's adverse-media screen, and the section that declared
nothing only the run-level default.

**One key, computed in one place.** `external_queries.query_key` is called by run
creation to key the snapshot and by the worker to look results up. A second
implementation would mean a section silently receiving nothing whenever the two
drifted, and the failure would look exactly like a connector returning no
results.

**The stand-in names the question it did not ask.** It still refuses to clear the
obligor — a screen that ran no search has one honest result — and it now says
which question went unanswered, which is also what makes per-section routing
provable offline without a vendor key.

**A section prompt now has two ways to be wrong about the web** — the opt-in and
the queries — where before it had one. That is the cost of the flag remaining
meaningful as a governance statement ("this section may consult external sources
at all"), and the validator refusing the inconsistent combination is what keeps
it from being a trap.

## What this does not do

**No vendor is wired up.** The connector still POSTs to a bank-configured
endpoint. A first-class SerpAPI provider — `connector_search_provider`, key from
a named env var, the house pattern already used for the model provider — is the
next slice, and it needs nothing from the platform that this change has not
already put in place.

> **Closed by [ADR-0027](0027-a-search-vendor-is-one-provider-among-two.md).**
> `connector_<kind>_provider` selects `endpoint` or `serpapi` per kind,
> `endpoint` stays the default, and the key is read from a named env var.
> Building it also turned up that every connector failure returned `[]` — the
> same thing a clean screen returns — so a failed search now discloses itself.

**Web text can still become a citable figure.** `genai_extract` receives *all*
grounding docs, connector docs included, and its facts feed `cite_figures` — so a
figure lifted from a news snippet becomes a `quoted` fact, indistinguishable in
the evidence panel from one traced to the audited accounts. That is not made
worse by this change, and it **must** be closed before a real vendor goes live:
`external_*` doctypes are grounding for prose, never a source for figures. It is
the single most important thing outstanding here.

> **Closed by [ADR-0026](0026-external-grounding-is-not-evidence.md).** External
> documents are withheld from the extraction agent at the route, kept for the
> drafter, and a figure resting on external material alone is flagged
> `in_external` in the panel, counted apart on the run view, and disclosed in the
> memo's own Data Gaps trailer.

**Disclosure is partial.** The queries and their results are on the run's
immutable `resolution`, which is the record. The Data Gaps annexure does not yet
say which searches ran and what came back, and a memo drafted partly from the web
should say so on its face.

**No cost budget.** De-duplication and the per-query item cap bound the bill, and
nothing yet caps total queries per run or records what a run spent. Still open,
and ADR-0027 attaches a real bill to it.

**Confidentiality is unaddressed.** Sending a borrower's name to a search vendor
discloses to that vendor that the bank is looking at that borrower. The connector
toggles are off by default, which is the right starting point and not a
sufficient answer — some jurisdictions will refuse outright, and that probably
wants a per-country switch.

## Alternatives rejected

**Fetch per section in the worker.** The obvious shape, and it breaks all four
properties in §2: up to 26 sections × N queries of vendor calls per run, two
sections paying twice for the same question, non-deterministic results across
retries, and a drafting path that depends on a search vendor being reachable.

**Free-text queries outside the masters.** A settings field, or a query built in
code from the section code. Then what the bank's platform searches for on its
borrowers is not the bank's decision and not versioned, and nobody can answer
what a given memo searched for.

**One shared query list for the whole run, richer than borrower+industry.** Cheaper
to build and it does not solve the problem: the pool is still a pool, and
Financial Analysis still receives the sector outlook it should not be reading.

**Let a query use every placeholder a prompt can.** Fewer concepts, and it puts
multi-line blocks into search boxes. The subset is the smaller surprise.
