# ADR-0010 — One template; the bank's document list; RAC as an entity-specific upload

**Status:** accepted · **Date:** 2026-08-23

## Context
The master configuration had drifted from the bank it is meant to describe in five
ways at once, and four of them shared a cause: a dimension had been added because
the platform *could* dimension on it, not because the bank varies on it.

- **Three templates** (`ca-full-review-wb-etb`, `-wb-ntb`, `-ib-etb`) carried the
  same 26 sections, differing only in a name and a required-documents list. A
  template must name a segment, so a segment added through the code-list master
  had no template and could not be generated — the dimension was a liability, not
  a feature.
- **Nine industries and twelve products** across five invented segments
  (`wb`/`ib`/`fig`/`swf`/`ps`), none of which is what the bank's coverage model
  actually is.
- **Twenty-nine document types** chosen by us from the format's prose rather than
  taken from the bank's own list.
- **Risk-acceptance criteria as masters**, keyed by product and industry — a
  governance shape that assumes the criteria are bank-wide and stable, when they
  are negotiated per obligor.

## Decision

### One template, `any` on both dimensions
`ca-full-review` sets `segment: "any"` and `relationship: "any"` — the same
sentinel `variants.ANY` the prompt-variant ladder uses, and the same meaning an
empty `products` list already carried. It is honoured in three places that all
had to agree: payload validation, `published/templates?segment=`, and
orchestration's `_assert_template_covers`. Missing any one of them turns "serves
every segment" into "serves none".

**`required_doc_types` is consequently narrower.** It is now what a full review
cannot be written without regardless of dimension — the accounts, the spreads and
the two bureau reports. The relationship-specific entries the three templates
carried (the CAD record for an existing relationship; the offer letter and licence
for a new one) cannot be expressed by one template, so they are dropped rather
than demanded of every transaction. That is a real loss and the honest one: the
alternative is a completeness check that cries wolf on two thirds of the book.

### Segments are the bank's three, and adding a fourth needs no code
Corporate Banking, Institutional Banking, Priority Client Group (since renamed
**Privileged Client Group** in BOTH halves — the label a person reads and the
`priority` code itself, which became `privileged` along with the parent_code of
its ten products), with all 50 products re-parented onto them. Nothing in the pipeline is keyed on a segment
code — the single template serves them all and the deviation checklist keys on
exposure country — so a fourth segment is a code-list entry under maker-checker.

### The taxonomy grows because growth is nearly free
73 industries across 17 sectors. Since the KPI framework was delinked (ADR-0008),
an industry with no published prompt variant resolves to the section's **generic
prompt**, so the cost of an industry the bank has written no sector wording for is
zero. Only industries with metrics get a KPI set: an empty set is not a neutral
placeholder (a set must carry a metric), and 73 masters to say nothing is not
configuration.

The sector-metric tests were asking the coverage question the wrong way round —
"does every industry have metrics?" fails on the first industry added and proves
nothing. They now assert the answerable inverse: no metric set names an industry
the taxonomy lacks, and the widest key the two lists can compose
(`section__industry__product`) still fits `MasterItem.key`. The widest today is 77
of 80 characters, so the guard is not theoretical.

### The document list is the bank's, and nothing dangles
The 24 types the bank supplied, plus `rac_criteria` (below). Replacing the list
would have left 73 references from the section prompts pointing at codes that no
longer exist, so every retired code is re-pointed through a recorded
`SUPERSEDED` map:

- **11 fold into a direct counterpart** — `facility_letter`→`offer_letter`,
  `audited_financials`→`annual_report`, `customer_projections`→
  `financial_projections`, and so on.
- **7 onto the nearest surviving source** — `previous_ca`→`cad_report` (the
  bank's own record of prior limits), `term_sheet`→`offer_letter`,
  `crms_report`→`cbrb_report`, `interim_financials`→`financial_spreads` (the
  spreads carry the interim columns), `kyc_pack`→`trade_license`,
  `org_chart`→`information_memorandum`, `rating_agency_report`→`web_search`.
- **3 lose their named source** — `isda_agreement`,
  `parental_support_statement`, `guarantee_deed`. No counterpart is defensible,
  and inventing one would be worse than the gap.

The map is in code, not in a commit message, because reversing any of it must be
one line. A section that loses its primary source stops being evidenced without
saying so, which is why none of this is silent.

**The re-pointing was only half applied when this was written.** `source_doc_types`
— what a section is *allowed* to read — was re-pointed; the `{{doc:...}}` tokens in
the prompt BODIES, which is where most of the references live and which tell the
model what to read each fact from, were not. It seeded on the demonstrator database
because the retired doctypes were still published there; on a clean install the
very first section prompt was rejected with `unknown document type in placeholder
'{{doc:previous_ca}}'` and the format could not load at all. Both are now
re-pointed and both are guarded by tests over the shipped masters alone, which is
the only question a seed against an existing database cannot ask.

Folding also needed judgement the map alone could not carry. Two retired codes
landing on one live code turns "A and B" into "X and X", so the source lists are
de-duplicated; and four sentences named the wrong survivor — a bank-limit
schedule, a past-due record and a prior GCA position belong to the
credit-administration report, not the spreads pack. `crms_report` re-points to
`financial_spreads` rather than `cbrb_report` for the same reason: it is the
bank's internal rating system, and the live source carrying ORR and IFRS 9 stage
is the spreads pack, not a credit bureau.

Seven of the newly listed documents were named by no section at all — uploadable
and auto-taggable but reaching nothing. Each is wired into the sections that would
actually read it (`valuation_report` into Security/Collateral,
`offtaker_agreement` and `technical_evaluation` into Business Assessment and Cash
Flow, and so on).

### Risk-acceptance criteria are an upload, not a master
**Credit policy stays a master.** It is bank-wide or per exposure country (called
the booking country when this was written), changes
rarely, and binds people other than the memo's author — which is exactly what
maker-checker over a governed master is for.

**Risk-acceptance criteria do not.** They are negotiated per obligor, so they
arrive as a `rac_criteria` document uploaded against a party, and the deviation
phase reads the criteria out of it.

What this buys, beyond matching reality: **party attribution for free.** The
document service already segregates documents by party and already filters a
per-entity section to "this party's own papers plus the transaction's". An FI
guarantor is therefore never judged against the borrower's sector parameters —
previously impossible, because a master keyed by industry applied to the whole
run.

Everything downstream is unchanged, deliberately. The criterion shape
(`RacCriterion`), the flattening in `_checklist_items`, the deviation agent's
prompt and output contract, the rendered section, the audit event: all identical.
Only the source moved. Three things are new:

- **`cam/common/rac.py`** — the deterministic reader. It is the offline
  provider's implementation *and* the live fallback, so the demo exercises the
  path a real run degrades to rather than a happier one. It is written to read a
  sheet composed for a human, not a serialisation of our own payload: a parser
  that only understood the format we emit would prove nothing about the format a
  bank sends. Verified on both — a 78-field round trip of the shipped sheets, and
  a foreign house style with numeric reference codes, `shall not exceed`, and the
  classification printed as a bare trailing word.
- **A governed extraction role** (`agent_rac_extraction_rules`). The criteria the
  memo is judged against are now *extracted* rather than authored, so **how** they
  are read is itself bank-governed.
- **Document identity in the run snapshot.** `master_versions.checklist.rac`
  becomes `rac_documents`: document id, **sha256**, party, and the criterion
  count. A document has no version number, and a doc_id alone dangles once the
  file is deleted or retention-swept. The count is what distinguishes "read" from
  "merely filed", and `unreadable` flags a sheet that was uploaded and yielded
  nothing — a finding, not a blank.

A criterion's `ref` becomes `rac:<document label>:<code>`, taking the code from
the sheet's own reference column so it survives a re-upload of the same sheet.

**The control this costs, stated plainly.** Authoring a RAC master needed
`masters:approve` — a business admin, with maker-checker and an approver who is
not the maker. Uploading a document needs `docs:manage`, which the analyst writing
the memo already has. The criteria the memo is judged against therefore become
editable by its author. That is a real weakening and it is not fixed by provenance
— but provenance is what makes it *auditable*: the sheet is hashed, party-attributed
and quoted, the deviations section names the document behind every criterion, and
the run records which file was read. A bank that wants the authority back should
gate the `rac_criteria` doctype behind a separate upload permission; that is a
follow-on, not something this ADR claims to have solved.

### What "re-cut the document list" actually had to reach
Four places name a doctype, and only three were obvious. The credit-policy
masters' `evidence_doc_types` — how an item declares what would let it be
assessed — still pointed at eleven retired codes after the re-cut, and the
demonstrator database seeded happily because the OLD doctypes were still
published there. It would have failed on a clean install, at the point of
publishing the policy, with `unknown evidence document type 'previous_ca'`.

That is now a test rather than a fact about this commit
(`tests/test_master_references.py`): over the shipped master set alone, every
code named by a prompt's `source_doc_types`, a template's `required_doc_types` or
`include_if_doctype`, and a policy item's `evidence_doc_types` must be a doctype
the shipped list defines; the supersession map's targets must themselves exist;
and no doctype may be unreachable by every section, because a document type
nothing names is one an analyst can upload and the memo will never mention.

## Consequences
- 163 master versions publish under maker-checker on a clean install: 25
  doctypes, 73 industries, 12 code lists, 43 prompts, 9 KPI sets, one template.
- Seeding makes ~540 calls behind a 300/minute rate limit. It now **paces under**
  the budget rather than absorbing 429s and stalling a full window per overrun.
  The limit is not misconfigured; the seed is the one legitimate caller that hits
  it.
- Verified end to end on the bank's format: 26 sections drafted, both prompt
  variants still resolving (`p2_financial_analysis__aviation__any`,
  `p2_credit_structure__any__trade_unfunded`), and four uploaded sheets read into
  13 criteria, each with its hash, party and count on the run.
- Six format-coupled tests wrapped their `scripts/` import in
  `except ImportError: return`, which turns a renamed constant into a green
  no-op — the suite would have reported 570 passed while having stopped checking
  the annualisation basis entirely. Those swallows are gone. The basis tests are
  re-homed onto the uploaded sheets, where the basis must now survive being
  written as prose and read back — a strictly stronger claim than validating a
  payload literal.
- **A master ITEM can now be retired**, not only superseded
  (`POST /api/masters/{mtype}/{key}/retire` + `/retire/approve`), which is what
  makes this change applyable to a database seeded before it. It is a governed
  change — proposer, reason, different approver — and never a delete: every
  version stays readable so a memo generated last year can still be explained.

  The dependency guard is the substance rather than the lifecycle. Retiring
  something a published master points at does not fail loudly; the run fails
  later with `not_published` on a section nobody touched. So the check happens
  before the withdrawal and again at approval, since a template published in
  between would otherwise be broken by an approval that was safe when proposed.
  Only PUBLISHED dependents count, which is what makes an obsolete set retirable
  at all — from the top down: templates, then prompts, then the document types
  they named.

  Exercised on the demonstrator database, which carried the pre-change masters:
  of 28 superseded doctypes, 14 retired and 14 were correctly held back naming
  their live dependent (`sanction_letter` — "prompt 'exec_summary' grounds a
  section on it"). Retiring the three old `ca-full-review-*` templates and the
  demo `corp-etb` then left exactly one published template, and released the two
  doctypes those templates had been holding open.
