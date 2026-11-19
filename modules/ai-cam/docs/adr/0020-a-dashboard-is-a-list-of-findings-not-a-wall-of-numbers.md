# ADR-0020 — A dashboard is a ranked list of findings, not a wall of true numbers

**Status:** accepted · **Date:** 2026-09-01

**Amended by ADR-0031:** the `rewritten by hand` rule described below is
REMOVED. A redraft rate cannot name an owner or an action — the signed text
differing from the model's draft has at least six causes and this dashboard can
distinguish none of them — so by this ADR's own definition it was never a
finding. It is now an observation on the prompts workbench, with the two causes
the platform *can* establish deducted per run.

## Context

The portfolio dashboard was six tiles above three tables. The tiles: runs, memos
drafted, median draft time, tokens, incomplete packs, untraced figures. Below
them, the same seven columns rendered three times — by segment, by industry, and
the segment × industry cross.

Every number on it was correct. Almost none of them was actionable.

The headline figure was a **median draft time of eighteen seconds**. That is a
fact about the machine, and generation was never the bottleneck: a memo is drafted
in seconds and then sits on a reviewer's desk for weeks. Worse, the number points
the wrong way — a memo drafted in eighteen seconds that nobody then edited is a
*worse* memo, not a better one, and the dashboard offered no way to tell the two
apart. Three near-identical tables are one idea repeated, not three insights: the
cross is derivable from the two above it, and a reader who wants "by industry
within segment" is reading the same seven columns for the third time.

The failure that decided this, though, was not dullness. The screen printed
**"0 policy deviations"** in windows where no control in the platform could
possibly have produced one — the offline model stand-in returns `compliant`,
`not_assessable` or `not_positioned`, and never `deviation`. A reader has exactly
two readings of a zero: the control held, or the control was not tested. The
dashboard offered no way to distinguish them, and defaulted to the reassuring one.

## Decision

**The first screen is a ranked list of findings.** A finding is a different unit
of information from a metric:

| a metric is | a finding is |
|---|---|
| a number | a number **and** the rule that produced it |
| implicitly thresholded | thresholded **in the text**, with the constant named |
| without a denominator | always with its denominator |
| owned by nobody | owned by Credit, Configuration or Credit analysis |
| a thing to go and investigate | the exact transactions, inline, one click away |

`GET /api/analytics/findings` (contracts §5b) returns three panels, and the second
two are not padding:

- **findings** — ranked `blocking` → `material` → `watch`. Blocking means a memo
  the bank has already signed is affected.
- **cleared** — rules that RAN and found nothing, each with its denominator.
- **not assessed** — rules that could **not** run, with the arithmetic stated.

### The second two panels are the point

A screen that shows only problems is indistinguishable from a screen whose rules
are broken. "Checked and clear" with denominators is what makes an empty findings
list mean something, and it is why re-performed controls the platform already
enforces (`finalise` refuses over a pending suggestion) belong there rather than
in findings: a rule that cannot fire is not a finding, it is evidence that a
control held.

"Could not be assessed" is the direct answer to the "0 deviations" failure. It is
never rendered as a pass, and it states arithmetic rather than hedging — *n=7,
below this rule's minimum of 20*; *the model provider is the offline stand-in,
which never emits a deviation*. Every rule declares its own dependencies and
degrades on its own: the memo-level rules need the output service's lifecycle
aggregate, which is a cross-service call and therefore fallible, and when it fails
those rules move here rather than vanishing. **A dashboard that quietly drops a
rule when a service blinks reads exactly like a clean bill of health**, which is
why that path is asserted over HTTP with the outbound call cut, rather than left
to the network's good behaviour. (The first version of the fetch raised
`NameError` on a missing import; the payload reported, quite calmly, that the
output service had not answered. A live probe caught it. Nothing else did. That
path now logs as well as degrades.)

### What is not on it, and why that is stated on the screen

A credit-portfolio dashboard would show exposure concentration by obligor,
country and sector. **This platform cannot produce one.** `Case` carries no
facility amount, currency, limit or tenor anywhere — intake captures borrower,
segment, relationship, industry, exposure countries, products and four
transaction flags. Any concentration chart drawn from that is a *count of
transactions*, in which a very large facility weighs exactly as much as a small
overdraft, presented to the one audience certain to read it as exposure.

So the shape of the book is reported as counts, labelled as counts, deliberately
not scored — and the concentration panel is a **permanent "could not be assessed"
row** naming the missing field. Not a backlog item hidden in a tracker: the
absence is on the screen, where the person who could authorise capturing an amount
at intake will see it.

### Rejected alternatives

- **Fix the tiles.** Re-ordering true-but-inert numbers does not make any of them
  a decision. Median draft time cannot be made actionable, because nobody acts on
  it.
- **A separate "exceptions" screen beside the dashboard.** Two screens, one of
  which is read. The findings ARE the dashboard.
- **Per-role dashboards** (credit / configuration / analysis). Three screens to
  keep honest, three sets of thresholds to drift apart. Instead every finding
  declares an `owner` and one list is filtered client-side — which is the only
  reason a single screen can serve three readers without lying to any of them.
- **Deleting the grouped views.** They answer a real question and somebody relies
  on them. They are preserved whole — both tables, the cross, the assessment split
  and the tile figures as one line — behind a collapsed disclosure, fetched only
  when opened.

## Consequences

- Thresholds are module constants in `findings.py`, named, and printed in each
  finding's own rule line. Adding a rule means adding its threshold, its
  denominator, its owner and its evidence columns — or it does not compile into a
  finding at all.
- `findings.summarise` is pure: run facts and the lifecycle aggregate in, payload
  out, `now` supplied by the caller. Every rule is tested three ways — it fires,
  it stays silent on data that is fine, and it degrades rather than clears.
- Three couplings to the page fail silently in both languages and are pinned by
  test: the owner strings the filter chips compare against, the severity strings
  the stylesheet colours a rail by, and the payload keys the TypeScript interface
  claims.
- Every code is rendered as the name the bank's masters gave it, and section names
  come from the prompt version the run was drafted against, so a section renamed
  since still reads as it read when it was written. Each label map fails open to
  the code.
- The endpoint names borrowers, unlike its aggregate sibling — a finding whose
  records cannot be opened is a rumour — while still never loading a line of memo
  text. The same `analytics:read` gate already exposes the actor on every audit
  event, and an analyst sees only their own transactions.
