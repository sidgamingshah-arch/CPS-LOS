# ADR-0026 — External grounding is context for prose, never a source for a figure

**Status:** accepted · **Date:** 2026-09-08

**Amended by ADR-0039:** "a document the bank holds arrived through intake:
received from a named party" now also covers a document the retrieval service
FETCHED from the entity's own publication — its website or its regulator's filing
system — under a permission receipt recording where it came from, its hash and
the permission in force that day. Such a document is a case document, typed by its
kind, and its figures can be quoted. Nothing below changes: `is_external` still
keys on the `external_` doctype prefix and no retrieved kind maps to one, and the
market lookup that finds those documents returns links only, so no search result
ever becomes grounding.

**Amended by ADR-0040, by the user's decision:** an INDUSTRY report that the
retrieval service fetched from its publisher's own site, under the same permission
receipt, and filed on positive evidence that its publisher releases it free, is also a
case document (doctype `industry_report`), and its figures can be quoted. One held for
a reviewer is filed into no case until it is approved. Unlike an entity's own report, its publisher was chosen by open search and
nothing ranks publishers. The integrator raised that, and the user kept "evidence,
everything" over it. ADR-0040 records the concern and what does and does not
distinguish such a figure. The guard here is unchanged: `industry_report` is not an
`external_` doctype, and connector material is still withheld from the extractor.

## Context

ADR-0025 gave each section its own web and news queries, and named the thing it
did not fix as *"the single most important thing outstanding here"*:

> **Web text can still become a citable figure.** `genai_extract` receives *all*
> grounding docs, connector docs included, and its facts feed `cite_figures` — so
> a figure lifted from a news snippet becomes a `quoted` fact, indistinguishable
> in the evidence panel from one traced to the audited accounts.

This is the mechanism, in four steps, all of them working exactly as designed:

1. The worker appends connector documents to a section's `grounding_docs`.
2. `/api/genai/extract` hands the whole list to the extraction agent, which
   returns facts with a `source` and a verbatim `quote` — including facts read
   out of the web snippet.
3. Those facts are the summarisation agent's primary grounding, and they are the
   *only* thing `cite_figures` traces a printed figure to.
4. A figure that appears in such a fact comes back `kind: "quoted"`. In the
   evidence panel it draws a green chip and an evidence card showing the source
   label and the sentence.

So a reviewer clicking a figure in a credit memo was shown the same card, in the
same colour, with the same word — *quoted from a source* — whether the sentence
behind it came from the audited accounts or from a paragraph a search vendor's
ranker happened to return. Telling those two apart is the one thing the evidence
panel exists to let them do (ADR-0009).

The distinction is not a matter of degree. A document the bank holds arrived
through intake: received from a named party, virus-scanned, hashed, tagged to a
doctype, attributed to an obligor, and retained. It is *evidence* in the sense a
credit file uses the word. A web snippet is prose a vendor selected, with no
chain of custody, no counterparty, and nothing to re-read it against later.

It is also the highest-consequence version of the problem. A wrong tone is
embarrassing; a wrong figure with a green tick beside it is a credit decision
taken on a number nobody can source.

## Decision

**External material is withheld from the fact extractor, kept for the drafter,
and named wherever a figure rests on it alone.**

Three guards. Each is here because removing it puts a web figure back into the
evidence chain, and each is pinned by a mutation-tested case in
`tests/test_external_grounding_is_not_evidence.py`.

### 1 — Withheld from the extraction agent, at the route

`/api/genai/extract` drops every document whose doctype is external before the
agent is called:

```python
withheld = [d for d in request["grounding_docs"]
            if external_queries.is_external(d.get("doctype_code", ""))]
request["grounding_docs"] = [d for d in request["grounding_docs"]
                             if not external_queries.is_external(d.get("doctype_code", ""))]
```

No fact can then carry an external source, so no printed figure can trace to one.
The filter is **deterministic** and **at the boundary**, and both of those are
the decision rather than an implementation detail:

*Deterministic*, because the alternative — keep the documents, let the agent tag
the facts it drew from them — makes the integrity of the evidence chain rest on a
model reporting its own sources honestly. That is precisely the thing that must
not be load-bearing in a control.

*At the boundary*, because every caller of the route then gets the guarantee.
Filtering in the worker would leave the route safe only for the caller that
remembered, and the assistant, the checkers and any future caller are all callers.

`is_external` is one function in `cam.common.external_queries`, and the fetcher's
doctype table is built from the same prefix constant, so the code that *produces*
external documents and the code that *excludes* them cannot drift apart.

### 2 — Not withheld from the summarisation agent

The same documents still reach `/api/genai/generate` in full. Two reasons, and
the second is the one that bites:

- Prose legitimately uses this material. A sector outlook, a regulatory change, a
  competitor's announcement — that is what the queries were added for.
- The no-fabrication backstop compares the draft against its grounding. Withhold
  the snippet here and every figure genuinely present in it is reported as
  invented, turning a working feature into a page of false findings.

The asymmetry *is* the design: the web can inform what the memo says, and can
never be what a number in it rests on.

### 3 — Named where a figure rests on external material alone

`cite_figures` gains a third state for an unattributed figure. It already
separated *"in a source document but not extracted"* (amber — a retrieval
shortfall) from *"in no source at all"* (red — the fabrication signal). Neither
is true of a web figure, and both are the wrong instruction: the first sends a
reviewer to look for a file that does not exist.

So the genai route partitions the grounding numbers by doctype and subtracts:

```python
external_numbers -= internal_numbers | extract_numbers(context)
```

A figure the bank's own file also states is *evidenced*, and a placeholder value
a search result happens to repeat is the memo's own input. Flagging either would
be a false finding, and false findings are how a disclosure surface stops being
read.

What is left is carried as `in_external` on the citation and surfaced three times:

- **the evidence panel** — a purple chip, tested *before* `in_sources` because
  the flags narrow rather than partition, with the plain reading: *"Its only
  source is external material — a news or web result. No fact can come from
  there, so this figure is context, not evidence. Verify it against the file
  before it carries weight."*
- **`citation_summary.external_only`** — counted apart from `unattributed`,
  because *"we have no evidence for this"* and *"our evidence for this is a press
  summary"* are different things to tell a credit committee.
- **the memo itself** — its Data Gaps trailer lists them per section under
  *"Figures taken from external material only (context, not evidence — no credit
  figure may rest on these)"*. This is the one that matters most: the person who
  signs the memo and the committee who read it never open the evidence panel.

The route also returns `external_docs_withheld`, so a caller can record that a
section *had* external grounding its extractor was not shown, rather than
inferring it from silence.

## Consequences

**A figure that only a news result asserts is now unusable as evidence, visibly.**
That is the point, and it will occasionally be inconvenient: a genuinely useful
market datapoint — a peer's published margin, a benchmark tariff — is disclosed
as external rather than quoted. The remedy is the correct one: obtain it as a
document, and it becomes evidence like anything else in the file.

**Qualitative external material is unaffected.** Nothing about a sector outlook
or a reputational screen depends on the extraction agent having seen it. The
guard costs the queries nothing they were added for.

**`unattributed` is now three findings under one word.** Amber, red and purple
mean different things and imply different next actions, so the panel says which
in the tooltip rather than relying on colour. A reviewer who reads only the
colours still gets the ordering right, because purple is tested first.

**The trailer can grow.** A section drafted heavily from web results discloses
several figures. That is honest, and it is also a signal about the section's
prompt: if a section's figures keep landing in this list, it is grounded on the
wrong thing.

**One definition of "external", enforced by a test.** Adding a third connector
kind needs nothing restated at the genai boundary — the test asserts the property
over the fetcher's whole doctype table, not over the two codes it holds today.

**And one reader for the run's snapshot**, for the same reason, found the same
way. Building this turned up a live crash from ADR-0025: the run's
`connector_context` had become keyed by query, with each entry a dict holding its
`docs`, and the gap trailer still read every entry as the older `kind -> [docs]`
list. Iterating a dict yields its keys, so the disclosure raised
`AttributeError: 'str' object has no attribute 'get'` inside `_maybe_finalize` —
**the memo was never written, on precisely the runs that had used the web**. Every
test passed, because none of them finalised a run that had fetched anything. The
shape handling now lives in one function in `cam.common.external_queries` that
both the router and the disclosure call, and the test that pins it drafts and
finalises a real run with a connector on.

## What this does not do

**It records the count, not the documents.** `external_docs_withheld` is on the
section's agent trace — so the run view says *"(2 external doc(s) withheld)"* on
its extraction row and an auditor's question is answered from the record rather
than by inference — but the trace does not name *which* documents. The queries
and their results are on the run's immutable `resolution`, so it is
reconstructible; it is not directly readable.

**It does not stop an analyst typing a web figure in by hand.** A hand-typed
figure has no citation entry at all, which is the truth about it, and the
sign-off sweep re-verifies every hand-edited section's arithmetic (ADR-0024). But
nothing knows the number came from a browser tab.

**It does not disclose which searches ran.** Still open from ADR-0025: the
annexure names the figures that rest on external material and the connector
labels consulted, not the questions asked.

## Alternatives rejected

**Tag the facts instead of withholding the documents.** Let the extractor read
everything and mark each fact's provenance, then treat externally-sourced facts
differently downstream. Richer — a web fact could still support prose while being
barred from a citation — and it makes the model's self-report the control. A model
that mis-attributes one fact puts a web number back behind a green chip, and
nothing downstream can tell.

**Withhold external material from the drafter too.** Simple, symmetrical, and it
breaks both the feature and the backstop: the queries exist to inform prose, and
a figure present in a withheld snippet is reported as fabricated.

**A fourth citation kind, `external`, beside quoted/derived/unattributed.** It
reads well until you ask what it claims. `quoted` and `derived` are claims about
*support*; an external figure has none, so it belongs under `unattributed` with a
flag saying where it came from. A separate kind would sit in the panel looking
like a fourth grade of evidence.

**Strip figures out of connector text before grounding.** Attractive — no numbers,
no problem — and it lies to the backstop, which would then flag any figure the
draft took from the snippet as invented. It also mangles the prose the material
was fetched for.

**Refuse `external_*` doctypes on the extract route.** A hard error rather than a
filter. It makes every caller responsible for pre-filtering, and turns a
governance rule into an integration failure at the worst moment — mid-run, on a
section that was drafting fine.
