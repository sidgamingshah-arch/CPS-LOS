# ADR-0032 — A heading mapping is resolved once, at upload, and stored

**Status:** accepted · **Date:** 2026-09-18

## Context

`house.py` puts a finalised memo into the bank's own CAM document by matching
each section to the heading that anchors it. Until now that match was **reduced
text**: strip the numbering and punctuation, lower-case, look for an exact hit,
then fall back to containment in either direction.

That works exactly as well as the two wordings being similar, which is not the
same thing as their meaning the same thing. A bank whose template says

> 1. Obligor Background & Group Structure

shares **no substring** with a section named *Borrower Profile*. Reduced-text
matching finds nothing, the section falls to `sections_without_heading`, and its
content is **appended at the end of the document**. Nothing is silent — the
export report says so and `clean` is false — but on a template written in a
bank's own voice this happens to a great many of the twenty-six sections at
once, and the answer cannot be "ask the bank to rename its headings".

So the ladder needs a rung that reads meaning. The question is where such a rung
may live, because `house.py` opens by ruling one out:

> **This is a formatter, not an agent, and the reason is governance rather than
> cost.** The exported document has to be the same artefact that was reviewed,
> finalised and audited... So export is a PURE FUNCTION of stored content plus
> the template.

A model matching headings *during* an export would break that outright: two
exports of one finalised memo could place content differently, with nothing in
the trail saying so, and "why does the January pack look different" would have
no answer.

## Decision

**The mapping is resolved once, when the template is uploaded, and stored on the
template row. Exports consult it. No model is ever called during an export.**

That single move is what makes the feature admissible. What the model produces
is not a placement decision taken at export time; it is **configuration** —
decided once, recorded with the identity of the model that proposed it, visible
to an administrator, and correctable. The same reasoning that lets a bank tune a
prompt lets it correct a mapping.

### 1 — A ladder, and the order is the design

| rung | how | who decides |
|---|---|---|
| `exact` | the reduced keys are equal | text |
| `contains` | one reduced key contains the other | text |
| `ai` | a model chose from the headings still unclaimed | model |
| `unmapped` | nothing did — content is appended and disclosed | nobody |

A rung only ever sees what the rungs above could not place. The model is handed
the leftover sections and the leftover headings, so **adding it changed no
outcome that was already decided**, and there is no configuration in which it
overrules a deterministic match — because it is never asked about one.

`manual` is not a rung. An administrator's answer pre-empts the ladder entirely.

### 2 — Three constraints, and the first is the one that matters

**IT IS A CHOICE FROM A CLOSED SET.** The model receives the headings the
template actually carries and returns one of them or nothing. A heading it
invented is not in the set and is discarded. A hallucinated anchor is
**structurally impossible** rather than merely unlikely. Validated twice, at the
genai endpoint and again in the resolver, because they fail differently: the
endpoint sees the raw reply and can say *why* something was discarded, which is
the most useful thing an administrator can be told about a mapping that came back
thin.

Four classes of bad answer cannot take effect: an invented heading, a heading a
deterministic rung already claimed, a second proposal for a heading another
proposal just took, and an answer about a section nobody asked about.

**A WEAK GUESS IS NOT APPLIED.** Below `MIN_AI_CONFIDENCE` (0.70) the proposal is
dropped and the section is appended with a disclosure. Appending content a
committee can **see** is a visible imperfection; filing it under a heading it
does not belong to is an invisible one, and between the two this prefers the
visible every time. The reason names the floor it missed, so the decision is
legible rather than mysterious.

**THE REQUEST CARRIES NO TRANSACTION.** The model sees the template's headings,
the section codes and names, and a bounded excerpt of each section's **governed
prompt** as its statement of purpose. All of it is the bank's own configuration.
No borrower data, no memo content, no figure. The purpose text is what actually
separates *Obligor Background* from *Borrower Profile*, and it is the smallest
input that reliably does.

### 3 — Mapped against the format, not against a memo

The upload endpoint cannot see a memo's sections — which sections a run produces
depends on the variants it resolved and the conditional sections it skipped. But
the **published CAM template master** declares the whole format, which is the
stable superset and the thing the bank actually published. Resolved with no
industry or products, so every section lands on its base prompt: a mapping is a
property of the template, not of one transaction.

### 4 — Applied immediately, and therefore said loudly

The mapping is in force the moment the upload finishes, including the rows a
model proposed. That was a product decision taken with the alternative on the
table (propose, then require confirmation), and it buys fewer clicks at the cost
of the first export possibly placing content under a heading no human has read.

Four things carry that cost rather than hiding it:

- rows sourced `ai` are **badged with their confidence and tinted** on the CAM
  template tab until an administrator re-points them, which marks them `manual`;
- the export report gains **`sections_placed_by_model`**, so the audit event for
  every export names the sections a model anchored — the trail records the
  model's involvement in a document a committee acts on;
- the upload's own audit event records the source breakdown, the model identity
  and the sections left unmapped;
- the existing **dry run** (`/api/cams/{cam_id}/house-template/check`) reads the
  same stored mapping, so "would exporting this be clean?" is answerable against
  a real memo before anything is sent.

### 5 — The document's own title is not an anchor

`_is_heading` counts `Title` and `Subtitle`, which is right for reading
structure and wrong as the set a mapping chooses from: a section placed under
*CREDIT APPLICATION — FULL REVIEW* would be written above the first real
heading. `section_headings` excludes them; `headings` still reports everything,
because showing an administrator what the formatter can see is a different job.

Found by offering the title to the model and watching it taken. The word overlap
between a document title and a section about the credit application is high, and
nothing in the candidate set said the title differed in kind. **A closed set is
only as safe as what is put in it.**

### 6 — Offline, the rung proposes and never places

With no model configured the stand-in answers by significant-word overlap and
caps its own confidence **below** the floor, so it places nothing. The
deterministic rungs still work; everything else is appended and disclosed.

The first version let a total overlap through at 0.75 and a four-word heading
whose every word appeared in a section's purpose reached it by accident — it
placed a section under the document's title. An offline word count is not
evidence a credit officer would agree, and an export stamped
`sections_placed_by_model` naming a model that never ran would be a lie in the
audit trail.

### 7 — Every failure is open

A template must still upload when master-config is unreachable, when no model is
configured, when genai is down, and when the reply is prose rather than JSON.
Each degrades to a smaller mapping and **says which** in `ai_skipped` — because
deterministic-only because nothing needed the model looks identical to
deterministic-only because no model exists, and those are very different
situations to be in.

## Consequences

**A bank's own wording stops costing it placements.** The case that motivated
this — *Obligor Background & Group Structure* for *Borrower Profile* — is now a
mapping an administrator can see and correct, instead of content appended at the
end of a committee pack.

**`house.py`'s central claim survives unchanged.** An export is still a pure
function of stored content, the template, and a decision already made. Verified
by test: the formatter consults the stored mapping and calls nothing.

**A template uploaded before this behaves exactly as it did.** No mapping means
the deterministic ladder, pinned by test so the compatibility cannot rot.

**An unusable stored heading falls back to the ladder rather than losing the
anchor.** Found by test: the first version marked such a section "covered",
conflating *the mapping has an opinion* with *that opinion is usable*, and the
section lost its anchor entirely. An empty string is different — that is an
administrator saying "append this", and it is honoured rather than re-guessed.

> **Corrected after review.** This was true of the formatter and false of the
> platform. `house.match` read an empty stored heading as the answer, and
> `apply_manual` recorded the decision — but on `entries` only: it popped the
> code out of `mapping`, which is the dict that is persisted as `row.mapping`
> and handed to the formatter. So `match` saw a section it had no record of,
> sent it back down the ladder, and re-anchored it under the heading the
> administrator had just rejected — reporting `used_stored_mapping: true` and
> `clean: true` while doing it. `apply_manual` now writes the empty string into
> `mapping`. Both halves had a test and both passed; nothing tested that one's
> output was the other's input, and the mutation run below exercised the reading
> half only, which is why "a manual append re-guessed" is listed as caught.
> `test_the_administrator_s_append_survives_the_round_trip_to_the_export` covers
> the join.

**Two validation layers for one rule.** Deliberate duplication; see Decision 2.

**Mutation testing: 15 mutations, none escaped.** Including the model overruling
a text match, the floor removed, the floor made exclusive, the title readmitted,
a manual append re-guessed, and the offline cap raised.

## What this does not do

**It does not confirm before applying.** See Decision 4. Switching to
propose-then-confirm is a flag and a button, not a redesign.

**It does not map one section across several headings, or several sections to
one.** A section has at most one anchor and a heading at most one section. A
bank template with one heading for content the platform splits across two
sections is a real case this does not serve; the workaround is to append one of
them deliberately.

**It does not look inside the template's tables.** The mapping is heading to
section; the pre-drawn table matching underneath is unchanged and still keys on
row labels and column headers.

**It does not re-resolve on its own.** A format that gains a section, or a
platform that gains a model after the upload, needs `Re-resolve` pressed. A
mapping that silently changed under an administrator would be worse than one
that waits.

**It sends the bank's prompt text to the model provider.** Configuration, not
transaction data — but it is the bank's own IP leaving the platform on a
mapping call, and a deployment that objects should map by text alone and correct
by hand.

## Alternatives rejected

**Match by meaning at export time.** The obvious implementation and it breaks
the one guarantee the formatter exists to keep: two exports of one finalised memo
could differ. Everything else here follows from refusing this.

**A bank-authored alias list, no model.** Fully deterministic and auditable —
and somebody must author aliases for every template, which is the manual work
the feature removes. Still available as a fallback: correct the rows by hand and
the mapping is exactly that list.

**Embeddings over headings instead of a model call.** Cheaper and offline-capable
(the platform already has an embedder). Rejected for now because a similarity
score gives no *reason*, and the panel's "Why" column is what makes an
administrator able to disagree. Worth revisiting as a rung between `contains`
and `ai`.

**Store only the AI rows and recompute the rest per export.** Half the
recomputation, and the stored mapping stops being the whole answer — so what an
administrator reviewed is no longer what an export does.
