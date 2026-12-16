"""SQLite persistence.

Three decisions worth stating, because each closes a hole the in-memory version had:

1. APPEND-ONLY IS ENFORCED BY THE DATABASE, not by discipline. Triggers RAISE on any
   UPDATE or DELETE of evidence, decisions, financial lines, LLM calls and audit
   events. The design plan says the ledger is append-only; application discipline
   alone would have made that a comment rather than a guarantee.

2. SUPERSESSION IS PURELY FORWARD. A correcting row carries `supersedes_id`
   pointing back; nothing ever writes to the superseded row. The in-memory ledger
   mutated `superseded_by` on the old item, which is an update -- so a real
   append-only table could not have expressed it. "Current" becomes a NOT EXISTS
   query, which is also what makes the history reconstructible.

3. THE CONFIG SNAPSHOT LIVES IN THE ROW. `rating_case.config_json` is the frozen
   model version, copied in at case creation. Editing config/models/*.json on disk
   therefore cannot change what an existing case computes -- which is what
   "model version is frozen at case creation" has to mean once there is a database.
"""
import json
import os
import sqlite3
from typing import Any, Iterable, Mapping, Optional

SCHEMA_VERSION = 17

DEFAULT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "var", "workbench.db")

# Tables the design requires to be immutable once written.
APPEND_ONLY = (
    "evidence_item", "analyst_decision", "audit_event", "financial_line",
    "financial_submission", "parameter_assessment", "assessment_citation",
    "llm_call", "rating_result", "override_request", "source_ref", "doc_page",
    "rating_derivation", "search_query", "web_snapshot", "web_candidate",
    "adjudication_run", "adjudication_finding", "adjudication_ack",
    "rating_explanation", "eval_run", "prompt_template",
    "page_index_run", "page_note", "page_tag",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY NOT NULL
);

CREATE TABLE IF NOT EXISTS rating_case (
    id              TEXT PRIMARY KEY,
    borrower_name   TEXT NOT NULL,
    reg_no          TEXT,
    entity_id       TEXT NOT NULL,
    -- Entity attributes the portfolio and peer views are built on. Nullable:
    -- a case can be opened without them and still rate, and a peer set with no
    -- industries says so rather than comparing everything to everything.
    industry        TEXT,
    exposure_cr     REAL,
    assessment_date TEXT NOT NULL,          -- fixed at creation; never "today"
    model_code      TEXT NOT NULL,
    model_version   INTEGER NOT NULL,
    config_hash     TEXT NOT NULL,
    config_json     TEXT NOT NULL,          -- the frozen snapshot, not a file reference
    assessment_mode TEXT NOT NULL DEFAULT 'ai_assisted',
    status          TEXT NOT NULL DEFAULT 'in_assessment',
    created_by      TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    entity_id     TEXT NOT NULL,
    doc_type      TEXT NOT NULL,
    filename      TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    reporting_date TEXT, period_start TEXT, period_end TEXT, consolidation TEXT,
    status        TEXT NOT NULL DEFAULT 'active',
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_document_case ON document(case_id);

CREATE TABLE IF NOT EXISTS doc_page (
    id          TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES document(id),
    page_no     INTEGER NOT NULL,
    text        TEXT NOT NULL,
    -- How this page's text was obtained. 'text_layer' for anything read out
    -- of the file itself; 'ocr' for a page that had none and was read off an
    -- image by a configured provider, with `ocr_provider` naming what read it.
    --
    -- Not decorative. Quote verification re-finds a claimed quote in this
    -- text, and against an OCR'd page that is verification against a
    -- machine's reading of an image: a quote can verify perfectly against
    -- text the OCR invented. So an auditor asking "was this read off the page
    -- or guessed off an image?" answers it from the row, not from somebody's
    -- memory of how the case was configured.
    source       TEXT NOT NULL DEFAULT 'text_layer',
    ocr_provider TEXT
);
CREATE INDEX IF NOT EXISTS ix_docpage_doc ON doc_page(document_id, page_no);

CREATE TABLE IF NOT EXISTS source_ref (
    id          TEXT PRIMARY KEY,
    case_id     TEXT NOT NULL REFERENCES rating_case(id),
    kind        TEXT NOT NULL,
    document_id TEXT, page_no INTEGER, section TEXT,
    url TEXT, publisher TEXT, published_at TEXT, accessed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_sourceref_case ON source_ref(case_id);

CREATE TABLE IF NOT EXISTS evidence_item (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    entity_id     TEXT NOT NULL,
    kind          TEXT NOT NULL,
    claim_text    TEXT NOT NULL,
    verbatim_quote TEXT NOT NULL,
    source_ref_id TEXT NOT NULL REFERENCES source_ref(id),
    source_tier   INTEGER NOT NULL,
    doc_type      TEXT NOT NULL,
    observed_date TEXT, as_of_date TEXT,
    admissible    INTEGER NOT NULL DEFAULT 1,
    admissibility_reason TEXT NOT NULL DEFAULT '',
    extraction_run_id TEXT NOT NULL DEFAULT '',
    supersedes_id TEXT REFERENCES evidence_item(id),
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_evidence_case ON evidence_item(case_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_evidence_supersedes
    ON evidence_item(supersedes_id) WHERE supersedes_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS financial_submission (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    document_id   TEXT NOT NULL,
    extraction_run_id TEXT NOT NULL,
    payload_hash  TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    status        TEXT NOT NULL,
    validation_report_json TEXT NOT NULL,
    confirmed_by  TEXT,
    confirmed_at  TEXT,
    supersedes_id TEXT REFERENCES financial_submission(id),
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_finsub_case ON financial_submission(case_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_finsub_supersedes
    ON financial_submission(supersedes_id) WHERE supersedes_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS financial_line (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id  TEXT NOT NULL REFERENCES financial_submission(id),
    case_id        TEXT NOT NULL REFERENCES rating_case(id),
    account_code   TEXT NOT NULL,
    period_start   TEXT NOT NULL, period_end TEXT NOT NULL,
    period_type    TEXT NOT NULL, basis TEXT NOT NULL, audit_status TEXT NOT NULL,
    canonical_value INTEGER
        CHECK (canonical_value IS NULL OR typeof(canonical_value) = 'integer'),
    canonical_currency TEXT NOT NULL,
    declared_scale REAL NOT NULL,
    declaration_kind TEXT NOT NULL,
    declaration_ref TEXT,
    source_ref_id  TEXT,
    not_reported_reason TEXT,
    proposed_value REAL,
    corrected_by   TEXT
);
CREATE INDEX IF NOT EXISTS ix_finline_sub ON financial_line(submission_id, period_end);

CREATE TABLE IF NOT EXISTS assessment_run (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    config_hash   TEXT NOT NULL,
    mode          TEXT NOT NULL,
    status        TEXT NOT NULL,
    -- NULL for a whole-case run; a parameter code when only one was re-assessed.
    scope         TEXT,
    started_by    TEXT NOT NULL DEFAULT '',
    started_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_run_case ON assessment_run(case_id);

CREATE TABLE IF NOT EXISTS parameter_assessment (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL REFERENCES assessment_run(id),
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    parameter_code TEXT NOT NULL,
    state         TEXT NOT NULL,
    recommended_option TEXT,
    rationale     TEXT NOT NULL DEFAULT '',
    model_confidence REAL,
    materiality_notches INTEGER NOT NULL DEFAULT 0,
    resolution_span_notches INTEGER NOT NULL DEFAULT 0,
    review_required INTEGER NOT NULL DEFAULT 1,
    review_reasons_json TEXT NOT NULL DEFAULT '[]',
    failures_json TEXT NOT NULL DEFAULT '[]',
    signals_json  TEXT NOT NULL DEFAULT '[]',
    offered_ids_json TEXT NOT NULL DEFAULT '[]',
    evidence_offered INTEGER NOT NULL DEFAULT 0,
    -- Admissible under the parameter's own filters and still not shown,
    -- because the prompt's evidence budget was reached. Without it,
    -- evidence_offered on a 300-page annual report is a true number that
    -- reads as the whole ledger.
    evidence_withheld INTEGER NOT NULL DEFAULT 0,
    -- How far the evidence ledger had grown when this answer was produced:
    -- the highest evidence_item rowid then. "Arrived after" means inserted
    -- past this, which is exact where a clock is not (the seed and every test
    -- stamp a whole timeline with one instant) and survives a chain of
    -- carry-forwards untouched. NULL is a row from before it existed, and
    -- those were all produced before the prompt budget, when what was offered
    -- WAS everything available -- so for them "not offered" is still exact.
    evidence_horizon INTEGER,
    llm_call_id   TEXT,
    -- Set when a run did not re-assess this parameter and the previous run's
    -- result was carried forward. A parameter-level re-run would otherwise make
    -- the latest run a one-parameter run, and every reader that resolves "the
    -- current assessment" through the latest run would lose the other eleven.
    -- Carrying them forward keeps a run a complete picture of the case; naming
    -- the run they came from keeps it honest about what was actually re-assessed.
    carried_from_run_id TEXT REFERENCES assessment_run(id),
    -- What chose the context this answer was produced from: 'index' (the page
    -- index tagged pages for this question and they went first), 'index_none'
    -- (the pages were indexed and none bears on it, so word overlap decided),
    -- or 'words' (no index existed). NULL on rows from before the index, which
    -- were all chosen by word overlap, and on factors no model assesses.
    retrieval_basis TEXT
);
CREATE INDEX IF NOT EXISTS ix_pa_run ON parameter_assessment(run_id, parameter_code);

-- The page index: which pages bear on which question, as a model READ them.
-- One run per document per build; the latest run per document is the current
-- index, and older runs stay as the record of what earlier answers were
-- chosen from. Append-only, like every other model output here.
CREATE TABLE IF NOT EXISTS page_index_run (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    document_id   TEXT NOT NULL REFERENCES document(id),
    -- The question list the pages were read against is the case's frozen
    -- config, so its hash says exactly which questions this index answers.
    config_hash   TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model_id      TEXT NOT NULL,
    pages         INTEGER NOT NULL,       -- sent to the model
    pages_read    INTEGER NOT NULL,       -- in a call that answered
    tags          INTEGER NOT NULL,
    discarded_json TEXT NOT NULL DEFAULT '[]',
    errors_json   TEXT NOT NULL DEFAULT '[]',
    created_by    TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pir_case ON page_index_run(case_id, document_id);

CREATE TABLE IF NOT EXISTS page_note (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL REFERENCES page_index_run(id),
    document_id   TEXT NOT NULL REFERENCES document(id),
    page_no       INTEGER NOT NULL,
    section       TEXT NOT NULL DEFAULT '',
    summary       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_pagenote_run ON page_note(run_id);

CREATE TABLE IF NOT EXISTS page_tag (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL REFERENCES page_index_run(id),
    document_id   TEXT NOT NULL REFERENCES document(id),
    page_no       INTEGER NOT NULL,
    parameter_code TEXT NOT NULL,
    grade         TEXT NOT NULL CHECK (grade IN ('direct', 'supporting')),
    -- Copied from the page and verified against it before this row exists.
    phrase        TEXT NOT NULL,
    reason        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_pagetag_run ON page_tag(run_id, parameter_code);

CREATE TABLE IF NOT EXISTS assessment_citation (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    parameter_assessment_id INTEGER NOT NULL REFERENCES parameter_assessment(id),
    evidence_item_id TEXT NOT NULL REFERENCES evidence_item(id),
    polarity      TEXT NOT NULL DEFAULT 'positive',
    quote_verified INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS llm_call (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    provider      TEXT NOT NULL,
    model_id      TEXT NOT NULL,
    prompt_template_version TEXT NOT NULL,
    prompt_hash   TEXT NOT NULL,
    -- The exact composed system prompt this call was made under, as a row
    -- rather than a version string somebody remembered to bump. §7.2 asked for
    -- this; without it a prompt change is invisible to the eval gate that
    -- exists to catch one.
    prompt_template_id TEXT REFERENCES prompt_template(id),
    response_raw  TEXT NOT NULL DEFAULT '',
    error         TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analyst_decision (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    parameter_code TEXT NOT NULL,
    decision      TEXT NOT NULL,           -- accept | modify | not_applicable | request_info
    decided_option TEXT,
    state         TEXT NOT NULL,           -- the resulting ParamState
    rationale     TEXT NOT NULL DEFAULT '',
    decided_by    TEXT NOT NULL,
    decided_at    TEXT NOT NULL,
    supersedes_id INTEGER REFERENCES analyst_decision(id),
    -- ── an analyst-keyed numeric answer ──────────────────────────────────
    -- A numeric parameter is normally engine-answered only: hand-picking an
    -- option would produce a scorecard entry indistinguishable from a computed
    -- band while bypassing the formula and the override policy. The one case
    -- where that argument does not hold is a parameter the formula CANNOT
    -- resolve -- a figure the statements do not report, or a zero denominator.
    -- Blocking publication there means the rest of a perfectly good scorecard
    -- cannot be published because of one unreported line.
    --
    -- So a keyed answer is permitted for exactly those parameters, and is
    -- recorded as a different KIND of answer rather than as a computed one:
    -- keyed_outcome and keyed_detail are the engine's reason it could not
    -- compute, captured at the moment of keying, and keyed_reason is the
    -- analyst's. Without all three the record cannot be read later without
    -- re-deriving why the gap existed.
    keyed_outcome TEXT,                    -- missing_operand | denominator_zero
    keyed_detail  TEXT NOT NULL DEFAULT '',
    keyed_reason  TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_decision_case ON analyst_decision(case_id, parameter_code);
-- UNIQUE, not just indexed: two rows superseding the same decision would leave two
-- rows "current" for one parameter, and the NOT EXISTS query would return both. An
-- in-process lock is not enough -- a second server process on the same file would
-- fork the chain. The database refuses instead.
CREATE UNIQUE INDEX IF NOT EXISTS ux_decision_supersedes
    ON analyst_decision(supersedes_id) WHERE supersedes_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS override_request (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    notches       INTEGER NOT NULL,
    reason_code   TEXT NOT NULL,
    rationale     TEXT NOT NULL DEFAULT '',
    requested_by  TEXT NOT NULL,
    approved_by   TEXT,
    approved_at   TEXT,
    withdrawn     INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    supersedes_id INTEGER REFERENCES override_request(id)
);
CREATE INDEX IF NOT EXISTS ix_override_case ON override_request(case_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_override_supersedes
    ON override_request(supersedes_id) WHERE supersedes_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS rating_result (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    engine_version TEXT NOT NULL,
    config_hash   TEXT NOT NULL,
    inputs_json   TEXT NOT NULL,           -- what the engine was given, for replay
    base_score    REAL, base_grade TEXT, final_grade TEXT, pd REAL,
    publishable   INTEGER NOT NULL,
    result_json   TEXT NOT NULL,           -- silo scores, steps, blockers
    reason        TEXT NOT NULL,           -- publish | decision | override | seed
    created_by    TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rating_case ON rating_result(case_id, id);

-- Numeric derivations, stored WITH the rating they contributed to.
-- rating_result.inputs_json holds numeric answers that are already banded, so
-- replaying from it never re-runs financials/ratios.py -- the replay test would be
-- blind to a change in a formula or a band boundary. These rows close that: replay
-- re-derives from the operands and compares.
CREATE TABLE IF NOT EXISTS rating_derivation (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    rating_id      INTEGER NOT NULL REFERENCES rating_result(id),
    case_id        TEXT NOT NULL REFERENCES rating_case(id),
    parameter_code TEXT NOT NULL,
    formula        TEXT NOT NULL,
    formula_version INTEGER,
    outcome        TEXT NOT NULL,
    value          TEXT,                 -- decimal as text; never a float
    option_code    TEXT,
    operands_json  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_derivation_rating
    ON rating_derivation(rating_id, parameter_code);

-- ── web research ─────────────────────────────────────────────────────────
-- The confirmed borrower identity. Nothing downstream can adjudicate a web
-- candidate without it, so a search is refused until it is confirmed.
CREATE TABLE IF NOT EXISTS entity_identity (
    case_id             TEXT PRIMARY KEY REFERENCES rating_case(id),
    legal_name          TEXT NOT NULL,
    registration_number TEXT,
    lei                 TEXT,
    official_domain     TEXT,
    registered_city     TEXT,
    trading_names_json  TEXT NOT NULL DEFAULT '[]',
    former_names_json   TEXT NOT NULL DEFAULT '[]',
    parent_name         TEXT,
    director_names_json TEXT NOT NULL DEFAULT '[]',
    confirmed_by        TEXT,
    confirmed_at        TEXT,
    created_at          TEXT NOT NULL
);

-- Every query and its raw provider response, so a reviewer can see what was
-- asked and what came back.
CREATE TABLE IF NOT EXISTS search_query (
    id             TEXT PRIMARY KEY,
    case_id        TEXT NOT NULL REFERENCES rating_case(id),
    parameter_code TEXT NOT NULL,
    intent         TEXT NOT NULL,
    query_text     TEXT NOT NULL,
    provider       TEXT NOT NULL,
    raw_response   TEXT NOT NULL DEFAULT '',
    error          TEXT NOT NULL DEFAULT '',
    executed_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_query_case ON search_query(case_id, parameter_code);

-- The page as it read on the assessment date. This is what solves link rot: a
-- rating defended in two years needs the page, not a 404.
CREATE TABLE IF NOT EXISTS web_snapshot (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    url           TEXT NOT NULL,
    final_url     TEXT NOT NULL,
    host          TEXT NOT NULL,
    http_status   INTEGER NOT NULL,
    title         TEXT NOT NULL DEFAULT '',
    text          TEXT NOT NULL,
    html          TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    published_at  TEXT,
    fetched_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_snapshot_case ON web_snapshot(case_id, url);

-- Candidates, admissible or not. An inadmissible one is KEPT, flagged: a human
-- may recognise a genuine hit the rule cannot.
CREATE TABLE IF NOT EXISTS web_candidate (
    id             TEXT PRIMARY KEY,
    case_id        TEXT NOT NULL REFERENCES rating_case(id),
    query_id       TEXT REFERENCES search_query(id),
    snapshot_id    TEXT REFERENCES web_snapshot(id),
    parameter_code TEXT NOT NULL,
    url            TEXT NOT NULL,
    title          TEXT NOT NULL DEFAULT '',
    verdict        TEXT NOT NULL,
    source_tier    INTEGER,
    corroborators_json TEXT NOT NULL DEFAULT '[]',
    reason         TEXT NOT NULL DEFAULT '',
    passage        TEXT NOT NULL DEFAULT '',
    error          TEXT NOT NULL DEFAULT '',
    evidence_item_id TEXT REFERENCES evidence_item(id),
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_candidate_case
    ON web_candidate(case_id, parameter_code);

-- ── adjudication (Call C) ────────────────────────────────────────────────
-- Findings only. There is deliberately no column here through which an
-- adjudication could carry an option code, a score or a rating: Call C flags, and
-- the analyst decides.
CREATE TABLE IF NOT EXISTS adjudication_run (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES rating_case(id),
    config_hash   TEXT NOT NULL,
    model_id      TEXT,
    prompt_hash   TEXT,
    notes_json    TEXT NOT NULL DEFAULT '[]',
    dropped_json  TEXT NOT NULL DEFAULT '[]',
    ran_by        TEXT NOT NULL,
    ran_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_adjrun_case ON adjudication_run(case_id, ran_at);

CREATE TABLE IF NOT EXISTS adjudication_finding (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT NOT NULL REFERENCES adjudication_run(id),
    case_id         TEXT NOT NULL REFERENCES rating_case(id),
    kind            TEXT NOT NULL,
    severity        TEXT NOT NULL CHECK (severity IN ('high','medium','low')),
    summary         TEXT NOT NULL,
    detail          TEXT NOT NULL DEFAULT '',
    parameters_json TEXT NOT NULL DEFAULT '[]',
    evidence_json   TEXT NOT NULL DEFAULT '[]',
    rule_id         TEXT,
    source          TEXT NOT NULL CHECK (source IN ('deterministic','model'))
);
CREATE INDEX IF NOT EXISTS ix_adjfinding_run
    ON adjudication_finding(run_id, severity);

-- A high-severity finding blocks publication until someone answers it. Without
-- this, an analyst could decide every parameter, run adjudication, and publish
-- over a finding that says the scorecard contradicts itself -- which would make
-- Call C decorative exactly where it matters most.
CREATE TABLE IF NOT EXISTS adjudication_ack (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     TEXT NOT NULL REFERENCES rating_case(id),
    finding_id  INTEGER NOT NULL REFERENCES adjudication_finding(id),
    disposition TEXT NOT NULL CHECK (disposition IN ('accepted','disputed')),
    note        TEXT NOT NULL,
    actor       TEXT NOT NULL,
    at          TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ack_finding
    ON adjudication_ack(finding_id);

CREATE TABLE IF NOT EXISTS audit_event (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       TEXT,
    actor         TEXT NOT NULL,
    action        TEXT NOT NULL,
    entity_type   TEXT NOT NULL DEFAULT '',
    entity_id     TEXT NOT NULL DEFAULT '',
    before_json   TEXT,
    after_json    TEXT,
    at            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_audit_case ON audit_event(case_id, id);

-- ── identity ─────────────────────────────────────────────────────────────
-- Not append-only: a password changes, an account is deactivated. Every such
-- change is audited instead, and the two things that must never be rewritten --
-- who did what, and when -- live in audit_event, which is append-only.
CREATE TABLE IF NOT EXISTS app_user (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Canonical (casefolded) form. The four-eyes check is a string comparison,
    -- so storing both `alice` and `Alice` would let one approve the other.
    username     TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL DEFAULT '',
    -- scrypt. The salt is per user and the parameters are stored with the hash,
    -- so raising the cost later does not invalidate existing passwords.
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    kdf          TEXT NOT NULL,
    roles_json   TEXT NOT NULL DEFAULT '[]',
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL,
    created_by   TEXT NOT NULL DEFAULT '',
    password_changed_at TEXT
);

-- Only the SHA-256 of the session token is stored. A stolen database therefore
-- does not yield usable sessions, and nothing in the system can print a live
-- token back out.
CREATE TABLE IF NOT EXISTS user_session (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash  TEXT NOT NULL UNIQUE,
    csrf_hash   TEXT NOT NULL,
    user_id     INTEGER NOT NULL REFERENCES app_user(id),
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    revoked_at  TEXT
);
CREATE INDEX IF NOT EXISTS ix_session_user ON user_session(user_id);

-- ── the eval harness ─────────────────────────────────────────────────────
-- A labelled set has to be FROZEN to be a gate. If membership drifted as cases
-- were added, a fall in agreement could be a worse model or just a harder set,
-- and nobody could tell which.
CREATE TABLE IF NOT EXISTS eval_set (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    -- Once frozen, membership cannot change; a trigger enforces it.
    frozen_at   TEXT
);

CREATE TABLE IF NOT EXISTS eval_set_member (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id         TEXT NOT NULL REFERENCES eval_set(id),
    case_id        TEXT NOT NULL REFERENCES rating_case(id),
    parameter_code TEXT NOT NULL,
    -- False unless somebody recorded that the decision was taken without the
    -- recommendation visible. Never inferred: a label is contaminated by
    -- default, because assuming otherwise would overstate every agreement
    -- figure the harness reports.
    blind_reviewed INTEGER NOT NULL DEFAULT 0,
    reviewed_by    TEXT NOT NULL DEFAULT '',
    added_by       TEXT NOT NULL,
    added_at       TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_eval_member
    ON eval_set_member(set_id, case_id, parameter_code);

CREATE TABLE IF NOT EXISTS eval_run (
    id          TEXT PRIMARY KEY,
    set_id      TEXT NOT NULL REFERENCES eval_set(id),
    label       TEXT NOT NULL DEFAULT '',
    report_json TEXT NOT NULL,
    is_baseline INTEGER NOT NULL DEFAULT 0,
    ran_by      TEXT NOT NULL,
    ran_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_eval_run_set ON eval_run(set_id, ran_at);

-- ── the tier-2 methodology prompt policy ─────────────────────────────────
-- Versioned rows, append-only. The config FILE seeds version 1; later versions
-- are published here, which is what makes the policy editable without a code
-- deploy. A case freezes the effective policy into rating_case.config_json at
-- creation, so publishing a new version can never retroactively change a
-- rating that has already been produced -- the property that makes editing
-- this from a UI safe at all.
CREATE TABLE IF NOT EXISTS prompt_policy (
    id           TEXT PRIMARY KEY,
    model_code   TEXT NOT NULL,
    version      INTEGER NOT NULL,
    policy_json  TEXT NOT NULL,
    fingerprint  TEXT NOT NULL,
    -- draft | published. A draft is inert: nothing composes a prompt from it
    -- except a shadow run, which does not touch stored state.
    status       TEXT NOT NULL CHECK (status IN ('draft', 'published')),
    notes        TEXT NOT NULL DEFAULT '',
    -- The shadow run that measured this version before it was published.
    -- Publishing without one is refused: a policy change alters every future
    -- rating, and the eval harness exists to say whether it made them worse.
    shadow_run_id TEXT,
    created_by   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    published_by TEXT,
    published_at TEXT,
    supersedes_id TEXT REFERENCES prompt_policy(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_policy_version
    ON prompt_policy(model_code, version) WHERE status = 'published';
CREATE INDEX IF NOT EXISTS ix_policy_model ON prompt_policy(model_code, status);

-- ── the tier-3 parameter config, as revisions ────────────────────────────
-- The whole model config, revision by revision, so the parameter TEXT (what a
-- parameter means, how to grade it, what each option describes, what evidence
-- counts) can be authored in a workbook instead of only in the config file.
--
-- The config FILE still seeds revision 1 and still owns the arithmetic:
-- weights, option scores, bands, formulas and the rule pipeline. A workbook
-- upload that touches one of those is rejected, not ignored. What a revision
-- here can change is language, evidence rules and review rules.
--
-- Same safety property as prompt_policy: a case freezes its config into
-- rating_case.config_json at creation, so publishing a revision cannot reach
-- back into a rating that has already been produced.
CREATE TABLE IF NOT EXISTS model_config (
    id            TEXT PRIMARY KEY,
    model_code    TEXT NOT NULL,
    revision      INTEGER NOT NULL,
    config_json   TEXT NOT NULL,
    config_hash   TEXT NOT NULL,
    -- draft | published. A draft is inert: no case is created under it and no
    -- prompt is composed from it, except by a shadow run, which stores nothing.
    status        TEXT NOT NULL CHECK (status IN ('draft', 'published')),
    -- file | workbook. Which authoring path produced this revision, so an
    -- auditor can tell a deploy from a spreadsheet upload.
    source        TEXT NOT NULL,
    notes         TEXT NOT NULL DEFAULT '',
    -- The uploaded workbook, kept verbatim. The diff and the resulting config
    -- are both derived; this is the artefact a person actually authored, and
    -- an audit that cannot produce it can only show the derivation.
    workbook_blob BLOB,
    workbook_name TEXT,
    -- The shadow run that measured this revision before publication. Publishing
    -- without one is refused, for the same reason as a prompt policy: it
    -- changes every future rating this model produces.
    shadow_run_id TEXT,
    created_by    TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    published_by  TEXT,
    published_at  TEXT,
    supersedes_id TEXT REFERENCES model_config(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_model_config_revision
    ON model_config(model_code, revision) WHERE status = 'published';
CREATE INDEX IF NOT EXISTS ix_model_config_model
    ON model_config(model_code, status);

-- The composed tier-1 + tier-2 system prompt, registered on first use and
-- keyed by its own hash so the same text is one row however often it is used.
CREATE TABLE IF NOT EXISTS prompt_template (
    id            TEXT PRIMARY KEY,          -- the composed hash
    kind          TEXT NOT NULL,             -- assess | adjudicate
    template_version TEXT NOT NULL,          -- the composition's own version
    model_code    TEXT NOT NULL,
    policy_version INTEGER,
    policy_fingerprint TEXT,
    silo_code     TEXT,                      -- set when a silo override applies
    system_prompt TEXT NOT NULL,
    first_seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_template_policy
    ON prompt_template(model_code, policy_version);

-- ── the stored explanation ───────────────────────────────────────────────
-- One immutable document per published rating. A snapshot rather than a view:
-- assembling it from live tables at read time would let a change to the
-- assembling code change what an auditor sees for a rating published years ago.
-- Append-only, so it cannot be edited after the fact; a corrected rating is a new
-- rating with a new explanation, not a rewrite of this one.
CREATE TABLE IF NOT EXISTS rating_explanation (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    rating_id        INTEGER NOT NULL REFERENCES rating_result(id),
    case_id          TEXT NOT NULL REFERENCES rating_case(id),
    document_version INTEGER NOT NULL,
    engine_version   TEXT NOT NULL,
    config_hash      TEXT NOT NULL,
    document_json    TEXT NOT NULL,
    created_by       TEXT NOT NULL,
    created_at       TEXT NOT NULL
);
-- One explanation per rating. A second row would make "the" explanation ambiguous.
CREATE UNIQUE INDEX IF NOT EXISTS ux_explanation_rating
    ON rating_explanation(rating_id);
CREATE INDEX IF NOT EXISTS ix_explanation_case
    ON rating_explanation(case_id, id);
"""


PUBLISHED_POLICY_TRIGGERS = """
-- prompt_policy is NOT append-only, because a draft's whole life is mutation:
-- it gains a shadow run, then becomes published. What must be immutable is a
-- PUBLISHED row -- that is the record a rating was produced under, and a
-- published policy that could be edited would make every frozen snapshot
-- pointing at it a lie.
CREATE TRIGGER IF NOT EXISTS trg_policy_published_no_update
BEFORE UPDATE ON prompt_policy
WHEN OLD.status = 'published'
BEGIN
    SELECT RAISE(ABORT, 'a published prompt policy is a record; draft a new version instead');
END;

CREATE TRIGGER IF NOT EXISTS trg_policy_published_no_delete
BEFORE DELETE ON prompt_policy
WHEN OLD.status = 'published'
BEGIN
    SELECT RAISE(ABORT, 'a published prompt policy cannot be deleted');
END;

-- Publishing is one-way. Un-publishing would strand the ratings produced
-- under it.
CREATE TRIGGER IF NOT EXISTS trg_policy_no_unpublish
BEFORE UPDATE ON prompt_policy
WHEN OLD.status = 'published' AND NEW.status = 'draft'
BEGIN
    SELECT RAISE(ABORT, 'a published prompt policy cannot be returned to draft');
END;

-- model_config carries the same rule for the same reason: a draft mutates until
-- it is published, and a published revision is the record a rating was produced
-- under.
CREATE TRIGGER IF NOT EXISTS trg_model_config_published_no_update
BEFORE UPDATE ON model_config
WHEN OLD.status = 'published'
BEGIN
    SELECT RAISE(ABORT, 'a published model config is a record; draft a new revision instead');
END;

CREATE TRIGGER IF NOT EXISTS trg_model_config_published_no_delete
BEFORE DELETE ON model_config
WHEN OLD.status = 'published'
BEGIN
    SELECT RAISE(ABORT, 'a published model config cannot be deleted');
END;

CREATE TRIGGER IF NOT EXISTS trg_model_config_no_unpublish
BEFORE UPDATE ON model_config
WHEN OLD.status = 'published' AND NEW.status = 'draft'
BEGIN
    SELECT RAISE(ABORT, 'a published model config cannot be returned to draft');
END;
"""


FROZEN_EVAL_SET_TRIGGERS = """
-- A frozen set is the whole point of a gate: membership must not move under it.
CREATE TRIGGER IF NOT EXISTS trg_eval_member_frozen
BEFORE INSERT ON eval_set_member
WHEN (SELECT frozen_at FROM eval_set WHERE id = NEW.set_id) IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'this eval set is frozen; membership cannot change');
END;

CREATE TRIGGER IF NOT EXISTS trg_eval_member_frozen_delete
BEFORE DELETE ON eval_set_member
WHEN (SELECT frozen_at FROM eval_set WHERE id = OLD.set_id) IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'this eval set is frozen; membership cannot change');
END;

CREATE TRIGGER IF NOT EXISTS trg_eval_member_frozen_update
BEFORE UPDATE ON eval_set_member
WHEN (SELECT frozen_at FROM eval_set WHERE id = OLD.set_id) IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'this eval set is frozen; membership cannot change');
END;

-- Unfreezing would defeat the freeze.
CREATE TRIGGER IF NOT EXISTS trg_eval_set_no_unfreeze
BEFORE UPDATE ON eval_set
WHEN OLD.frozen_at IS NOT NULL AND NEW.frozen_at IS NOT OLD.frozen_at
BEGIN
    SELECT RAISE(ABORT, 'a frozen eval set cannot be unfrozen or re-frozen');
END;
"""


FROZEN_CASE_TRIGGER = """
-- rating_case is not append-only -- status has to move in_assessment -> published.
-- But the columns that define WHAT the case computes are frozen at creation, so an
-- UPDATE that touches them is refused. Without this, "the model version is frozen at
-- case creation" is a sentence rather than a guarantee.
CREATE TRIGGER IF NOT EXISTS trg_case_frozen BEFORE UPDATE ON rating_case
WHEN OLD.config_json    IS NOT NEW.config_json
  OR OLD.config_hash    IS NOT NEW.config_hash
  OR OLD.model_code     IS NOT NEW.model_code
  OR OLD.model_version  IS NOT NEW.model_version
  OR OLD.assessment_date IS NOT NEW.assessment_date
  OR OLD.id             IS NOT NEW.id
BEGIN
    SELECT RAISE(ABORT, 'frozen: config, model version and assessment date cannot change after case creation');
END;
"""


def _append_only_triggers() -> str:
    out = []
    for table in APPEND_ONLY:
        out.append("""
CREATE TRIGGER IF NOT EXISTS trg_{t}_no_update BEFORE UPDATE ON {t}
BEGIN SELECT RAISE(ABORT, '{t} is append-only: supersede instead of updating'); END;
CREATE TRIGGER IF NOT EXISTS trg_{t}_no_delete BEFORE DELETE ON {t}
BEGIN SELECT RAISE(ABORT, '{t} is append-only: rows cannot be deleted'); END;
""".format(t=table))
    return "\n".join(out)


def connect(path: Optional[str] = None, *, create: bool = True) -> sqlite3.Connection:
    """Open a connection with the pragmas this design depends on.

    foreign_keys is OFF by default in sqlite and is per-connection, so it has to be
    set every time -- forgetting it silently permits an evidence row citing a
    source_ref from another case, which is exactly the contamination the plan
    prevents elsewhere by API shape.
    """
    path = path or DEFAULT_PATH
    if path != ":memory:":
        directory = os.path.dirname(os.path.abspath(path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        if not create and not os.path.exists(path):
            raise FileNotFoundError(path)
    conn = sqlite3.connect(path, timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    if path != ":memory:":
        # WAL lets the read path proceed while a write is in flight. Without it a
        # threaded server hands out "database is locked" under trivial concurrency.
        conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    # So that a REPLACE (which deletes then inserts) still fires the append-only
    # delete triggers instead of walking straight past them.
    conn.execute("PRAGMA recursive_triggers = ON")
    return conn


class _Tx:
    """Explicit transaction. Without one, a multi-row write can commit partially --
    a superseding submission with half its lines is worse than no write at all, and
    append-only means the partial rows can never be cleaned up."""

    def __init__(self, conn):
        self.conn = conn
        self.owned = False

    def __enter__(self):
        if not self.conn.in_transaction:
            self.conn.execute("BEGIN IMMEDIATE")
            self.owned = True
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        if not self.owned:
            return False
        if exc_type is None:
            self.conn.execute("COMMIT")
        else:
            self.conn.execute("ROLLBACK")
        return False


def tx(conn) -> "_Tx":
    return _Tx(conn)


def initialise(conn: sqlite3.Connection, path: Optional[str] = None,
               migrate: bool = True) -> Optional[dict]:
    """Create or upgrade the schema. Returns the migration result, if any.

    Migration runs BEFORE any DDL. Running the new schema first would add the
    new tables to an old database and leave it looking half-upgraded, so the
    order matters: migrate the existing structure, then let the idempotent
    CREATE TABLE IF NOT EXISTS statements add whatever is new.

    `migrate=False` is for a caller that wants to inspect a database before
    changing it -- scripts/migrate.py --dry-run uses it.
    """
    from . import migrate as migrations

    result = None
    version = migrations.current_version(conn)
    if version is not None and version != SCHEMA_VERSION:
        if not migrate:
            raise RuntimeError(
                "database is schema version %s but this build expects %s. "
                "Run python3 scripts/migrate.py --db <path> to upgrade it."
                % (version, SCHEMA_VERSION))
        result = migrations.migrate(conn, path)

    conn.executescript(SCHEMA)
    conn.executescript(_append_only_triggers())
    conn.executescript(FROZEN_CASE_TRIGGER)
    conn.executescript(FROZEN_EVAL_SET_TRIGGERS)
    conn.executescript(PUBLISHED_POLICY_TRIGGERS)
    if conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone() is None:
        conn.execute("INSERT INTO schema_version (version) VALUES (?)",
                     (SCHEMA_VERSION,))
    return result


def open_db(path: Optional[str] = None, migrate: bool = True) -> sqlite3.Connection:
    """Open and bring the schema up to date.

    The migration result is not attached to the connection -- sqlite3.Connection
    takes no attributes and a module global would be shared state nobody asked
    for. A caller that wants the plan asks api.migrate.describe() first;
    scripts/migrate.py and python -m api both do.
    """
    conn = connect(path)
    initialise(conn, path=path, migrate=migrate)
    return conn


def rows(conn, sql: str, params: Iterable = ()) -> list:
    return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]


def one(conn, sql: str, params: Iterable = ()) -> Optional[dict]:
    row = conn.execute(sql, tuple(params)).fetchone()
    return dict(row) if row else None


def insert(conn, table: str, values: Mapping[str, Any]) -> Any:
    """Parameterised insert. Column names come from code, never from request data."""
    cols = list(values)
    if any(not c.replace("_", "").isalnum() for c in cols):
        raise ValueError("illegal column name in insert")
    sql = "INSERT INTO %s (%s) VALUES (%s)" % (
        table, ", ".join(cols), ", ".join("?" for _ in cols))
    cur = conn.execute(sql, tuple(values[c] for c in cols))
    return cur.lastrowid


def as_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, default=str)
