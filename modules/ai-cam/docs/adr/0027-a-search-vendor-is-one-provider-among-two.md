# ADR-0027 — A search vendor is one provider among two, and a failed search says so

**Status:** accepted · **Date:** 2026-09-08

## Context

Two things were outstanding after ADR-0025 and ADR-0026. Sections can declare
their own web and news queries, and what comes back is safely fenced off from
the evidence chain — but nothing answered the questions:

> **No vendor is wired up.** The connector still POSTs to a bank-configured
> endpoint. A first-class SerpAPI provider — `connector_search_provider`, key
> from a named env var, the house pattern already used for the model provider —
> is the next slice.

The endpoint model is right for a bank that already buys intelligence: a
licensed adverse-media service, an internal research desk, a curated feed with
its own entitlements. It is a wall for a bank that does not. The declared
queries were governed, validated, de-duplicated, snapshotted and routed — to
nowhere, until somebody wrote an adapter.

There was also a second problem, which building the vendor path made
unignorable. Every connector failure returned `[]`:

```python
except Exception:
    log.warning("connector %s unreachable; proceeding without it", kind)
    return []
```

`[]` is also what a screen that RAN and found nothing adverse returns. So an
outage, a refused request, a malformed body and an exhausted search plan were
all indistinguishable from a clean screen: no findings, no gap, and nothing in
the memo's Data Gaps trailer saying the screen was outstanding. With a
bank-built endpoint that is a latent defect. With a metered search vendor it is
a routine one — a rate limit is a Tuesday — and the result is a credit memo
quietly asserting a clearance nobody obtained.

## Decision

**Which backend answers a connector query is a per-kind provider selection, and
a search that did not happen is disclosed rather than dropped.**

### 1 — `connector_<kind>_provider`: `endpoint` | `serpapi`

`endpoint` is the default, so an existing deployment is byte-for-byte unchanged:
same POST, same body, same headers. `serpapi` calls the vendor directly.

**Per kind, not per platform.** Buying general web search from a search vendor
and adverse media from a specialist is the normal arrangement, not an exotic
one, so `connector_news_provider` and `connector_search_provider` are set
independently — and the existing `connector_news_url` / `connector_search_url`
were already per kind, so this adds no new shape.

**Deployment config, not a master setting.** It sits on `Settings` beside the
URLs it selects between, and the business-admin toggle
(`connectors_search_enabled`) stays where it is. Two layers, unchanged: an
admin decides *whether* a section may consult the outside world, an operator
decides *what it talks to*.

**There is no `off`.** The toggle already owns off. A second kill switch in a
different layer is how a screen gets skipped silently, and a provider with
nothing configured behaves exactly like an endpoint with no URL — the stand-in
that says no search was run.

### 2 — The vendor request carries the section's own question

```
GET https://serpapi.com/search
    ?api_key=…&q=<the section's resolved query>&num=<cap>
    &engine=google[&tbm=nws][&tbs=cdr:1,cd_min:M/D/YYYY][&gl=…][&hl=…]
```

- **The query is the section's, verbatim.** The borrower's name is not appended:
  the query is a governed value on an approved prompt master, and a platform
  that edits it is searching for something nobody approved. A section that
  declared nothing gets the borrower-and-industry screen the run-level default
  has always been, because a vendor needs some string where an endpoint adapter
  was handed the fields separately and could decide for itself.
- **The item cap goes to the vendor**, not only to the loop reading the answer —
  a cap applied afterwards pays for results it discards.
- **`recency_days` becomes an EXACT window** (`tbs=cdr:1,cd_min:…`), never one
  of Google's `qdr:d|w|m|y` buckets. The buckets are wrong in both directions,
  and the 730-day case is the one that matters: it falls off the end of `qdr:y`
  and gets no filter at all, silently widening a two-year question to all of
  recorded time — on a memo whose annexure discloses the window as two years.
- **`gl`/`hl` are sent only when configured.** A UAE exposure screened on
  google.com and one screened on google.ae do not return the same page, and an
  empty string is a filter to some engines rather than an absence.

Both result shapes are read — `news_results` for a news screen, `organic_results`
for a web one — because reading only one of them produces an empty screen
indistinguishable from a screen with no hits. Each hit becomes one grounding
document whose text is **title and snippet**: a snippet alone is a fragment
mid-sentence. Its label names the **publisher** (`SEARCH:gulfnews.com 2026-01-14`),
taken from the result's `source` where it states one and from the host
otherwise. The full URL is deliberately not in the label — the label reaches the
memo's disclosure trailer, and an annexure of raw URLs is worse to read and no
more verifiable than a publisher's name.

### 3 — The key never leaves the environment

`connector_serpapi_key_env` holds the NAME of the variable, exactly like
`genai_api_key_env`, `azure_openai_api_key_env` and `ocr_api_key_env` before it
(NFR-06). Nothing stores, returns or echoes the value.

The vendor's only auth mechanism is a query parameter, so **the request URL is
itself a secret**. Every log line on this path therefore names the connector kind
and the HTTP status and never the URL — which is why the failure branches log
what they log, and why a test asserts the secret appears in no captured log
output. The vendor is also called with a plain client carrying **no platform
credential and no correlation id**: an internal service token in a vendor's logs
is a valid platform credential in someone else's hands, and a correlation id
there discloses the bank's own run identifiers for no benefit to the bank.

### 4 — Fail-open, and never fail-silent

The connector still never raises and never blocks a run. What changes is what a
failure produces. There are now two outcomes, and they are different outcomes:

| | |
|---|---|
| **The search ran** | its documents, possibly none. Zero hits is a real result, and a screen that found nothing adverse is a finding. |
| **The search did not run** | a deterministic stand-in document that says so and NAMES THE REASON, so the trailer can disclose the screen as outstanding. |

"Did not run" covers: nothing configured (no endpoint URL, no vendor key, a
blanked vendor URL), a refused request, an outage, a timeout, a body that is not
a result set, and a vendor-reported error — SerpAPI reports a bad query or a
spent plan as `200` with an `error` key and no results, which read as a result
set is precisely a clean screen inferred from a billing failure.

The reason is stated because the reasons need different fixes:
`NO_ENDPOINT`, `NO_VENDOR_KEY` and `SEARCH_FAILED` reach the memo's own text, and
the log distinguishes a refusal (`returned 401`) from an outage (`unreachable`)
from an unreadable body (`not a result set`) — an HTML page from a corporate
proxy is not a network problem, and logging it as one sends an operator to the
wrong file.

Two things the memo itself said had to change with this.

The trailer named a cause. It said the connectors *"have no endpoint
configured"*, which is false of a run whose vendor key expired or whose plan ran
out. One line speaks for every reason at once, so it now names **no** cause —
*"these connectors are enabled but no source was consulted"* — and the reason is
stated per connector, in the stand-in document's own text, where it is both
accurate and in front of the drafter.

And the stand-in's label was `MOCK-NEWS` / `MOCK-WEB`. Accurate in a dev stack,
where it was written; in a production memo whose search plan expired it reads as
demo scaffolding leaking into a credit file, and nothing was mocked there — a
search failed. It is now `NOT-PERFORMED`, which says what happened rather than
how the item was built, and it is the constant the trailer keys on so the label
a committee reads and the marker the code matches cannot drift apart.

## Consequences

**A bank with no intelligence feed can now run the declared queries.** That is
the point, and it is the first configuration in this platform that sends a
borrower's name to a third party as a matter of course. The toggles are off by
default, which is the right starting point and not a sufficient answer — see
below.

**A memo can now say "the screen is outstanding" where it used to say nothing,
and it no longer says why in a place that cannot always be right.**
Expect more trailer lines from deployments whose connectors were enabled and
never configured, and from any run that hit a rate limit. Each one is a true
statement replacing a silent omission.

**Zero hits and no search stay distinguishable, in both directions.** The
stand-in must not fire on a clean screen either, or the trailer cries wolf on
every well-behaved obligor and stops being read. Both directions are pinned.

**One place decides whether a search can happen.** The configuration check was
briefly asked twice — in the caller and inside the vendor adapter — which left
one of the two answers unreachable and free to drift. The caller owns it,
because the caller is where the reason has to be named.

**Everything ADR-0026 says still holds, unchanged.** A vendor result arrives
under an `external_*` doctype like any other connector document: withheld from
the fact extractor, kept for the drafter, and flagged `in_external` if a figure
rests on it alone. Wiring up a real search vendor changes the volume of external
material, not its standing.

## What this does not do

**No cost budget is imposed** — but the knob to impose one exists.
`connector_max_queries_per_run` caps the DISTINCT queries a run may perform, and
**ships at 0, meaning no cap**: the exposure is real (a 26-section format
declaring four queries each is 104 searches per memo in the worst case, and
de-duplication plus the item cap bound the size of each answer, not the number of
questions), and whether to cap it is a commercial decision rather than a platform
one.

Where a cap is set, two things follow from the rest of this ADR. The questions
taken are the first N **in template order** — deterministic, so a retry re-reads
the same snapshot rather than a different subset, and worth an operator knowing
because "the earlier sections get their screens" is the consequence. And a
question the cap refuses is **disclosed, not dropped**: it stays on the run's
snapshot with the same stand-in a refused request gets, naming the budget and the
setting to change. A section that asked a question and received silence would
draft as though it had screened and found nothing — the same defect as a silently
failed search, wearing different clothes.

A misconfigured cap (negative, or non-numeric) reads as NO cap. Failing open on
the spend is the right way round: an unexpected bill is visible and recoverable,
a memo missing every screen is neither.

What is still missing is the other half — nothing **records what a run spent**.
It is derivable (the run's `connector_context` holds one entry per distinct
query, and `over_budget` marks the refused ones), but no surface reports it.

**Confidentiality is still unaddressed.** Sending a borrower's name to a search
vendor tells that vendor the bank is looking at that borrower. This slice makes
that concrete rather than hypothetical. Some jurisdictions will refuse outright,
and that wants a per-country switch rather than a global toggle.

**No admin view of what is configured.** An operator cannot ask the platform
which vendor it is pointed at, the way `/api/masters/settings` returns `_llm`
for the model. Deliberate for now: the surface that matters most already answers
it — a connector with nothing behind it says so in the memo, by name, in the
words a reviewer needs. A read-only `_connectors` block belongs with the rest of
the deployment-config surface, not bolted on here.

**Only SerpAPI.** One vendor, chosen because it fronts several engines behind
one contract. A second would want the response-shape reading generalised, which
is why `_serpapi_items_from` is already separate from the call: shapes and auth
are different things to get wrong.

## Alternatives rejected

**Replace the endpoint with the vendor.** Simpler, and it moves a bank with a
licensed adverse-media service onto a general web search by upgrading. The
endpoint is not legacy — for some banks it is the only lawful source.

**One provider setting for the whole platform.** Fewer knobs, and it forces the
adverse-media screen and the sector-outlook search onto one vendor. That is not
how intelligence is bought.

**Make it a runtime-editable master setting, like `llm-config`.** Attractive by
symmetry, and inconsistent in practice: the URLs it selects between are
deployment config, so an admin would edit the provider in the UI and then go
find an environment variable to make it work. Either both move or neither does,
and moving egress endpoints into a database is a bigger decision than this
slice.

**Add `off` to the provider vocabulary.** Two kill switches in two layers, and
the second one silent. The business-admin toggle is the switch; a provider with
nothing configured discloses rather than disabling.

**Use `qdr` recency buckets.** One less thing to compute, and it silently
discards the declared window on the most common long-lookback case while the
memo continues to disclose that window as honoured.

**Keep returning `[]` on failure and log it.** What was there. A log line is not
a disclosure: it is read by an operator, if anyone, and never by the credit
committee holding the memo that asserts the screen came back clean.

**Strip the vendor's `error` payload into an empty result set.** The path of
least code, and it is the exact mechanism by which an exhausted search plan
prints a clean adverse-media screen.
