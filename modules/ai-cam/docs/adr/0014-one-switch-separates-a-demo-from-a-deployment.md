# ADR-0014 — One switch separates a development stack from a deployment

**Status:** accepted · **Date:** 2026-08-24

**Extended by ADR-0046:** a value outside its limit in `common/limits.py` stops a service at
startup, straight after the insecure-configuration check and in dev mode too: a range is not
demonstration scaffolding. The insecure-configuration refusal still comes first.

## Context
The question "is this deployment carrying demonstration scaffolding?" had no
answer, because the scaffolding was the DEFAULT. Four findings, each shipped:

- **`CAM_JWT_SECRET` defaulted to a key published in `common/config.py`**, with no
  guard anywhere. It signs every user and service token, so a deployment that
  simply never set it came up looking healthy and let anyone with the source mint
  a token for any user and any role.
- **Seven accounts were seeded into any empty user table** — `@bank.example`
  addresses, one shared password, not behind a flag and not in `scripts/`. A
  production first boot created them.
- **The sign-in page listed six of those usernames and the password** to
  unauthenticated visitors, gated on `password_enabled`, which is `True` by
  default.
- **The one-click launcher seeded the wrong document.** `launch.py` ran
  `seed_demo.py`, which publishes an 8-section demonstrator template sharing not
  one section code with the bank's 26-section CREDIT APPLICATION – FULL REVIEW. A
  first launch showed a document the product does not produce, under a message
  claiming to seed "a sample case" when that seed creates no case.

Underneath those sat a subtler class: **offline output presented as an assessed
result.** The platform ships with an offline composer so it runs with no model
configured. That is a capability, not scaffolding — but it means a deployment that
forgot to configure egress produces memos rather than failing, so every offline
verdict has to be legible as one. Most were tagged. The exceptions were the ones
that reach a credit officer as a finding.

## Decision

### One switch, off by default
`dev_mode` (`CAM_DEV_MODE`). Everything that makes the platform pleasant to run
locally and unacceptable to deploy sits behind it:

- **A service refuses to start on the built-in signing key** unless dev mode is on.
  Not a warning — a warning in a log nobody reads is not a control. The message
  names the variable to set and the switch to set instead, or it is a riddle. The
  guard is about that ONE known-published value, so a deployment with its own
  secret needs no dev switch.
- **The auth adapter seeds the walkthrough accounts only in dev mode.** A
  deployment's first user comes from SSO (JIT-provisioned on first sign-in) or from
  `CAM_BOOTSTRAP_USERNAME` + `CAM_BOOTSTRAP_PASSWORD` — one account, one role,
  credentials the operator chose, nothing shipped. Half-configured seeds nothing
  rather than falling back to the shared password. With neither, the table stays
  empty and nobody can sign in, which is correct, and the startup log says so
  rather than leaving it to be discovered at the login screen.
- **The sign-in page asks the server.** `/api/auth/config` reports `dev_mode`; the
  SPA defaults it to false so a slow fetch cannot publish credentials for the
  moment before the answer arrives. The password FORM still defaults visible —
  stranding a user with no way to sign in is a different failure from listing
  accounts.

`run_stack.py` sets it, so the local stack and the acceptance harness are
unaffected; `tests/conftest.py` sets it explicitly, because tests are a
development context and the default being off is what protects a deployment.

### The launcher loads the bank's format, and leaves something to look at
`launch.py` now seeds `seed_cbuae_format.py` and then `seed_showcase.py`.
`seed_demo.py` stays as the fixture `e2e_demo.py` needs — a fixture in `scripts/`
is not leakage; being what a user is handed on first run was.

**The showcase is a real run, not fixture rows.** It creates a transaction, uploads
the illustrative documents and runs the ordinary pipeline, so the CAM has a real
`resolution` snapshot, real extracted facts, real citations, a real policy
assessment and a contiguous audit chain. Hand-writing those rows would put a memo
on screen whose evidence panel, lineage view and gap trailer were assertions nobody
could stand behind, and whose "Regenerate section" button would 404. The couplings
are the argument: there is no writer for `runs.resolution` except `create_run`, the
CAM creation endpoint is service-token-only, and the audit chain is hashed over a
server-set timestamp that cannot be back-dated.

What is dummy is the DATA. Everything the platform says about it is genuine,
including the disclosures — and a showcase that hid those would misrepresent the
product.

### An offline result is never readable as an assessed one
- **The materiality and consistency stand-ins now tag themselves.** They are the
  two the run page renders as a green tick: "all material items covered" from a
  keyword scan was indistinguishable on screen from a model having read the draft
  and agreed. The adverse verdicts are tagged too, so a reader does not learn to
  read the tag as "only a stand-in when it passes".
- **The offline `compliant` verdict says what it actually checked** — a keyword
  match, not a tested control. This was the favourable answer on the weakest
  evidence in the system.
- **A connector enabled with no endpoint discloses instead of clearing the
  obligor.** It used to state that "no adverse regulatory action or default events"
  were identified and that "no contradicting public disclosures" were found — the
  two findings a negative-news screen exists to produce, having searched nothing.
  The `MOCK-NEWS` label travelled in the source field, where the analyst never sees
  it and the model can restate the clearance in prose without it. It now says, in
  the body the model reads, that no search was performed and must not be reported
  as a clean screen. It discloses rather than no-ops, because contributing nothing
  would leave the memo unable to say the screen is outstanding.
- **Every export names the model that wrote it.** A memo leaves as a DOCX or PDF
  and is read, circulated and signed there; the meta line named the template, the
  status, the export time and the run, and not what drafted it. `model_identity` is
  carried onto the CAM at hand-off rather than looked up, because an export must
  work when orchestration is unreachable — a memo is signed long after its run.
  A missing value prints `[model not recorded]`, since a blank reads as "no model
  was involved".

### Two smaller honesty fixes
**Document-scope chat was asking for the wrong thing.** Both scopes were asked for
a revision, but a document-scoped message creates no suggestion, so nothing could
ever apply one — and the reply is printed to the analyst, so "what are the key
risks?" came back as a rewritten memo dressed as an answer. Document scope now asks
for an ANSWER citing the sections it draws on.

**"Pull from repository" says what it is.** A real capability against a local drop
directory, not a live integration — and the UI advertised a `repo://` URI scheme
the endpoint has never implemented, so the one hint an analyst had about what to
type was wrong.

## Consequences
- Verified on a clean database: the format seeds, the showcase drafts 28 sections
  in ~20s, section and document chat both work, 11 figures trace with 0 untraceable
  on Financial Analysis, DOCX and PDF export, lineage resolves and the audit chain
  is intact over 604 events. 650 tests pass.
- **A product bug surfaced by reading the showcase.** "Regenerate section" 404s on
  `p2_policy_exceptions` — section 23 of 28 — because `regenerate_section` filters
  sources on `kind == "initial"` and that section's job is `kind == "policy"`. It is
  now refused with a 409 that gives the real reason, and the button is not offered:
  cloning it as a drafting job would be worse than the 404, since the table's rows
  and labels come from the format, which is the whole argument for rendering rather
  than prompting a mandated structure.
- `SectionJob.kind`'s own comment listed three of the five kinds in live use, which
  is how a query filtering on `initial` looked exhaustive and was not.
- **Not addressed:** re-running the policy assessment after an analyst edits Part II.
  The assessment reads `SectionJob.content`, not the CAM's edited versions, so a
  re-run would re-assess the original drafts and return the same answer — which is
  why regeneration is refused rather than wired up. Closing it means assessing from
  the CAM rather than from the run.
- **Not addressed:** the offline composer remains the shipped default provider. A
  deployment that forgets egress still produces memos rather than failing. Every
  verdict and every export now says which model wrote it, so the condition is
  visible; making it fatal would break the offline mode the demonstrator depends on,
  and that is a deliberate trade rather than an oversight.

---

## What adversarial verification found

The four claims above were checked by review passes told to refute them. Three did
not survive as written, and the corrections are in the same commit series.

**The switch was defeated twice over.**

- **The gateway was not behind the guard at all.** `create_app` applies it and nine
  services use `create_app`; the gateway builds its own app because its `/healthz`
  carries the route table. It is the ONLY process exposed to the network, it
  performs edge authN, and with `CAM_JWT_SECRET` unset it decoded a token forged
  with the published key as `it_admin`. It now calls
  `refuse_insecure_configuration` itself, and the test no longer asserts the guard
  function in isolation: it imports every one of the ten app modules in a
  subprocess under an insecure configuration and requires each to refuse. Asserting
  a helper proves nothing about who calls it.
- **The shipped production launchers turned dev mode ON.** `run_stack.py` defaulted
  `CAM_DEV_MODE=1`, and both the systemd unit and the Windows scheduled task run
  that script — so installing per the documented instructions seeded the seven
  walkthrough accounts, `it_admin` included, and listed them at sign-in.
  `CAM_DEV_MODE` appeared in no deployment artifact, and `docker-compose.yml`
  defaulted the published signing key. Dev mode is now something a CALLER asks for
  (`--dev`, passed by `launch.py`, `make stack` and the acceptance harness), every
  deployment artifact states it off, and compose fails fast with no `.env` rather
  than coming up on a key anyone can read.

Two further leaks the switch never covered: the accounts stayed **alive** when it
flipped (gating the seeding is not gating the account), so the published password is
now refused at login outside dev mode with a message telling the operator to reset
it; and the account list plus the password were **module constants in the SPA**,
downloadable from an unauthenticated `/assets` URL whatever the page rendered — the
server now supplies both, and the bundle contains neither.

**The tagging change was inert.** `MOCK_TAG` went into `check.notes`, and `notes`
was declared in the SPA's types and rendered nowhere — the run page built its
tooltip from `passed`/`omissions`/`inconsistencies`, so on a pass the analyst's
entire signal was a green tick. Worse, the tagged `mock_consistency` is not even
called on the shipped default (`consistency_scope=post_generation` runs
`mock_reconcile`), and the worker overwrote the note on every unflagged section.

Offline is now a **field**, not a phrase: each provider declares `offline`, every
genai endpoint reports it beside `model`, all five places a check is stored carry
it, and the run page prints an `offline` marker on the chip without a hover. Two
affirmative statements in EXPORTED prose are marked too — the mandated Policy
Exception table's aggregate rows (which discarded the per-finding rationale, so a
keyword match reached the bank's table as an assessed pass) and the gap trailer's
"all sections passed" sentence.

**The showcase demonstrated the opposite of what it claimed.** `format_run` sent
the database column's historical field name where the endpoint declares `party_id`;
FastAPI drops an unknown form field, so every attribution fell through to the
classifier's name match — 13 of 15 inferred, 2 attributed to nobody, and an
unattributed document is pooled into every party's block. Fixing it exposed a
second, quieter error underneath: the sample corpus is all group-level, so filing
it against the lead obligor starved the subsidiary (five sections with no facts, as
the trailer truthfully reported). Document scope is now modelled —
consolidated and market documents at transaction level, a trade licence per legal
entity — and the subsidiary has a document of its own. Measured on a clean
database: nothing unattributed, and the subsidiary's empty sections down from five
to one.

The seeder also could not tell a drafted showcase from a bare same-named case: it
printed "ready" and exited 0 after a failed generation, adopted the newest such
case so the drafted one was never found again, and `launch.py` wrote its `.seeded`
marker regardless. `SystemExit` raised from `format_run` walked straight through the
caller's `except`. Nothing under `tests/` referenced these scripts at all, which is
why all of it shipped unnoticed; `tests/test_showcase_seed.py` now covers them.

**Smaller confirmed defects, all fixed:** the exposure cap was defeated by a comma
inside one code (`["in,sg,ae,gb"]` was one entry, and the checklist resolver splits
on commas); the policy lookup was case-sensitive, so `country=IN` silently dropped
India's policy; passing `generic` as a country assessed the bank-wide policy twice;
`render_country_codes` lacked the legacy fallback its checklist counterpart has, so
a pre-migration case had its country policy applied while every prompt was told
"none stated"; the agent-rules prompt layer never substituted the placeholders
master-config validates in it; `launch.py`'s health gate missed the rules port;
`Drafted by: pending` named a state as a model; the offline chat quote was uncapped
and could return raw table markup; and the offline classifier's verdict was recorded
in the audit trail as `method: "llm"`.

**What the passes got wrong.** Several refutations were dismissed on inspection: the
single-country shorthand is documented behaviour rather than a second field; the
absence of server-side code-list validation on countries predates this work and is
unchanged; a zero-width-space dedup bypass no caller can produce; and "(mock)" in
memo body prose is the claimed behaviour, not a violation of it.

---

## Correction: the offline signal belongs in the application, not in the memo

The section above put the offline qualifier into **exported prose** — a line in the
Comments column of the format's mandated Policy Exception table, a sentence in the
gap trailer, `(mock)` on every assessment rationale in the deviations annexure. The
reasoning was that a memo leaves this system and is read elsewhere, so the
disclosure has to travel with it.

That was the wrong place. A credit application is read by a committee, and it does
not describe the software that produced it. The same objection applies to source
attribution, which was worse: the offline composer opened **every** section with
"grounded on the following sources: cad_report:GASG_CAD_report_2024.txt, Section
output · ESG Assessment, …" — sixteen labels ahead of the first sentence of
analysis — and the annexure printed `(policy:ae:security_perfection)` beside each
entry.

**The rule now: provenance is recorded, surfaced by the application, and absent
from the document.**

| Removed from the memo | Where it lives |
|---|---|
| the composer's source-list preamble; per-fact `*(source: …)*` | `SectionJob.input_docs`, read by the evidence panel |
| checklist refs in the annexure (`policy:ae:security_perfection`) | the stored findings, read by the lineage view and the audit export |
| `(mock)` / `(offline check…)` on rationales and notes printed into the memo | `offline` on each check, rendered as a marker in the run view |
| the offline qualifier in the exception table's Comments column | the assessment's own `offline`, and the run view |
| `**Materiality-check agent —**` / `**Consistency-check agent —**` headings | the findings stay under what they mean for the credit; the check is on the section |
| `**Industry KPI framework applied:**`, "Prepared in the bank's prescribed fixed format", "Figures realigned … per the consistency check" | template and prompt configuration, already on the run's resolution |

What is KEPT in the memo is credit information that happens to concern sources: the
gap trailer still names missing required documents and untraceable figures, and the
annexure still says which policy or negotiated sheet an exception is **under** — by
its business name ("UAE country credit policy"), never its key. A committee needs
to know which appetite it is being asked to except; it does not need the platform's
identifiers.

**Both routes into the text were closed, not one.** The platform writes some of
this and the PROMPTS ask a model for the rest — four masters requested it
explicitly (`Sources not provided: <list>` beneath two tables, "cite the source
document", "with the evidencing source"), so cleaning only the offline composer
would have put it all back the moment a real provider was configured.
`tests/test_no_provenance_in_output.py` guards both: it scans generated section
content, the rendered exception table, the annexure and the gap trailer for
provenance vocabulary and internal identifiers, and it scans all 37 shipped prompts
for instructions that ask for them. Its patterns are themselves tested against the
strings they were written for, because a guard made of patterns that match nothing
passes forever.

Verified on a clean database: 28 sections, **no** provenance in any of them, while
the evidence panel still reports 1 input document, 12 facts and 11 traced figures on
Financial Analysis, every check still carries `offline`, and all 28 policy findings
still carry their refs.

