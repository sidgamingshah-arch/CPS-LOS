"""Tier-3 config revisions: seed, draft from a workbook, diff, publish.

WHAT THIS ADDS. The model config was a file. Everything about a parameter that
a person iterates on -- what it means, how to grade it, what each option
describes, what evidence counts -- was therefore behind a deploy. This makes
those revisions rows, authored by uploading a workbook, exactly as
policy_service made the tier-2 policy editable.

WHERE THE LINE IS, AND WHY IT IS HERE. A revision cannot change the scoring
ARITHMETIC. Weights, option scores, numeric bands, formulas, the silo
structure, the rule pipeline and the caps stay in the file under code review.
configio.workbook rejects such an edit at import; `structural_delta` re-checks
it here against the config that would actually be published, because the
import-time check trusts the importer and this one does not.

That is not squeamishness about spreadsheets. A shadow run scores a candidate
against labels recorded per parameter and per OPTION CODE. If a revision could
add, remove or renumber options, the comparison the publish gate depends on
would be against a moved target -- the gate would still print a number, and the
number would mean nothing.

WHY PUBLISHING NEEDS A SHADOW RUN. Same reason as a prompt policy: the text a
revision changes is the text every future assessment of this model reasons
from. The eval harness exists to say whether a change made the recommendations
worse, and publishing without asking it would make the harness decorative at
the one moment it matters.

WHY EXISTING CASES ARE SAFE. A case freezes its whole config into
rating_case.config_json at creation. A published revision is what a NEW case
freezes; it cannot reach back into a rating already produced.
"""
import hashlib
import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from config.loader import config_hash, validate
from configio import workbook

from . import db, repo, service
from .service import NotFound, ServiceError, new_id

SOURCE_FILE = "file"
SOURCE_WORKBOOK = "workbook"


# ── reading ──────────────────────────────────────────────────────────────────
def _public(row: Mapping[str, Any], with_config: bool = True) -> dict:
    out = {
        "id": row["id"], "model_code": row["model_code"],
        "revision": row["revision"], "status": row["status"],
        "config_hash": row["config_hash"], "source": row["source"],
        "notes": row["notes"], "shadow_run_id": row["shadow_run_id"],
        "created_by": row["created_by"], "created_at": row["created_at"],
        "published_by": row["published_by"],
        "published_at": row["published_at"],
        "supersedes_id": row["supersedes_id"],
        "workbook_name": row["workbook_name"],
        "has_workbook": row["workbook_blob"] is not None,
    }
    if with_config:
        out["config"] = json.loads(row["config_json"])
    return out


def published(conn, model_code: str) -> Optional[dict]:
    row = db.one(conn, """
        SELECT * FROM model_config
        WHERE model_code = ? AND status = 'published'
        ORDER BY revision DESC LIMIT 1
    """, (model_code,))
    return None if row is None else _public(row)


def get(conn, config_id: str) -> dict:
    row = db.one(conn, "SELECT * FROM model_config WHERE id = ?", (config_id,))
    if row is None:
        raise NotFound("model config %s" % config_id)
    return _public(row)


def history(conn, model_code: str) -> List[dict]:
    return [_public(r, with_config=False) for r in db.rows(conn, """
        SELECT * FROM model_config WHERE model_code = ?
        ORDER BY created_at DESC, rowid DESC
    """, (model_code,))]


def next_revision(conn, model_code: str) -> int:
    row = db.one(conn, """
        SELECT MAX(revision) AS r FROM model_config WHERE model_code = ?
    """, (model_code,))
    return int((row and row["r"]) or 0) + 1


def effective_config(conn, model_code: str,
                     file_config: Optional[Mapping[str, Any]] = None) -> dict:
    """The raw config a NEW case would be created under.

    The published revision wins over the file, for the same reason the policy
    does: the file is a seed, and a deploy that edited it after revision 2 was
    published would otherwise roll the parameter text back without anyone
    asking.
    """
    row = published(conn, model_code)
    if row is not None:
        return row["config"]
    return dict(file_config or {})


def uploaded_workbook(conn, config_id: str) -> Tuple[bytes, str]:
    """The file a person actually uploaded for this revision.

    Kept because the diff and the resulting config are both DERIVED. An audit
    that can only show the derivation cannot show what was authored, and "the
    importer read your spreadsheet correctly" is precisely the claim an auditor
    would want to check for themselves.
    """
    row = db.one(conn, """
        SELECT workbook_blob, workbook_name FROM model_config WHERE id = ?
    """, (config_id,))
    if row is None:
        raise NotFound("model config %s" % config_id)
    if row["workbook_blob"] is None:
        raise ServiceError(404, "no_workbook",
                           "That revision was not authored from a workbook, so "
                           "there is no uploaded file to show.")
    return bytes(row["workbook_blob"]), row["workbook_name"] or "workbook.xlsx"


# ── the CPS calibration package (read-only) ─────────────────────────────────
CPS_CALIBRATION_VERSION = 1


def _calibration_grades(raw: Mapping[str, Any]) -> List[dict]:
    """The grade scale as CPS reads it: grade, pd (None when absent), min_score.

    A boolean is not a PD, even though bool is an int in Python.
    """
    out = []
    for g in ((raw.get("rating_scale") or {}).get("grades") or []):
        pd = g.get("pd")
        ok = isinstance(pd, (int, float)) and not isinstance(pd, bool)
        out.append({"grade": str(g.get("grade")),
                    "pd": float(pd) if ok else None,
                    "min_score": g.get("min_score")})
    return out


def _calibration_digest(grades: Sequence[Mapping[str, Any]]) -> str:
    """sha256 over the canonical [{grade, pd}] list -- the PDs and nothing else."""
    canon = [{"grade": g["grade"], "pd": g["pd"]} for g in grades]
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def cps_calibration(conn, model_code: str, config_id: str) -> dict:
    """A PUBLISHED revision's grade scale and PDs, for CPS's governed import.

    READ-ONLY. It writes no row and records no config.* audit event (CPS
    embedded mode may still log auth.cps_principal the first time it sees a
    principal, as it does on any route).

    WHAT PUBLISHED MEANS HERE. "Candidate ready", never "live": CPS lands the
    package as an inactive, unsigned RATING_PD_MAP draft that a policy approver
    and a model-risk approver must both sign, and CPS's own deterministic engine
    stays the one that computes the PD of record.

    NOTHING IS HIDDEN. A scale with no PDs (an SME model) is served truthfully,
    with publishes_pd false and pd None per grade, and refused by CPS -- refusing
    it here instead would make CPS's refusal unreachable and untested. A
    superseded revision (a higher published revision exists for the model) is
    served with superseded true, the latest revision's id and that revision's
    calibration_hash, so CPS can say whether the PDs actually moved. A draft is
    refused 409: only a published revision is a candidate at all.
    """
    row = db.one(conn, "SELECT * FROM model_config WHERE id = ?", (config_id,))
    if row is None or row["model_code"] != model_code:
        raise NotFound("published revision %s of model %s" % (config_id, model_code))
    if row["status"] != "published":
        raise ServiceError(409, "not_published",
                           "Revision %s of %s is a %s. Only a published revision is "
                           "offered to CPS as a calibration."
                           % (row["revision"], model_code, row["status"]))
    raw = json.loads(row["config_json"])
    latest = published(conn, model_code)
    superseded = latest is not None and latest["id"] != row["id"]
    grades = _calibration_grades(raw)
    latest_digest = None
    if latest is not None:
        latest_digest = _calibration_digest(_calibration_grades(latest["config"]))
    return {
        "kind": "cps-calibration",
        "package_version": CPS_CALIBRATION_VERSION,
        "model_code": model_code,
        "revision_id": row["id"],
        "revision": row["revision"],
        "status": row["status"],
        "superseded": superseded,
        "superseded_by": latest["id"] if superseded else None,
        "latest_published_revision_id": latest["id"] if latest else None,
        "latest_published_calibration_hash": latest_digest,
        "config_hash": row["config_hash"],
        "calibration_hash": _calibration_digest(grades),
        "publishes_pd": bool(grades) and all(g["pd"] is not None for g in grades),
        "grade_scale": grades,
        "entity_types": list(raw.get("entity_types") or []),
        "source": row["source"],
        "notes": row["notes"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "published_by": row["published_by"],
        "published_at": row["published_at"],
    }


# ── seeding ──────────────────────────────────────────────────────────────────
def seed_from_file(conn, model_code: str, file_config: Mapping[str, Any],
                   now: str) -> Optional[dict]:
    """Register the config file as published revision 1, once.

    Idempotent, and it stores the file's JSON verbatim: the seeded revision's
    hash must equal the file's, because that hash is what already-seeded cases
    froze and what the golden snapshot pins.
    """
    if not file_config:
        return None
    if published(conn, model_code) is not None:
        return None
    return _insert(conn, model_code, dict(file_config), status="published",
                   revision=1, source=SOURCE_FILE,
                   notes="seeded from config/models/%s.json" % model_code.lower(),
                   actor="config", now=now, publish_now=True)


def _insert(conn, model_code, raw, status, revision, source, notes, actor, now,
            publish_now=False, supersedes_id=None, shadow_run_id=None,
            blob=None, filename=None) -> dict:
    config_id = new_id("MCFG")
    db.insert(conn, "model_config", {
        "id": config_id, "model_code": model_code, "revision": revision,
        "config_json": json.dumps(raw, sort_keys=True),
        "config_hash": config_hash(raw),
        "status": status, "source": source, "notes": notes or "",
        "workbook_blob": blob, "workbook_name": filename,
        "shadow_run_id": shadow_run_id,
        "created_by": service.canonical_actor(actor), "created_at": now,
        "published_by": service.canonical_actor(actor) if publish_now else None,
        "published_at": now if publish_now else None,
        "supersedes_id": supersedes_id,
    })
    return get(conn, config_id)


# ── the workbook round trip ──────────────────────────────────────────────────
def base_config(conn, model_code: str,
                file_config: Optional[Mapping[str, Any]] = None) -> dict:
    raw = effective_config(conn, model_code, file_config)
    if not raw:
        raise NotFound("config for model %s" % model_code)
    return raw


def export_workbook(conn, model_code: str, now: str, config_id: Optional[str] = None,
                    file_config: Optional[Mapping[str, Any]] = None
                    ) -> Tuple[bytes, dict]:
    """Render a revision's tier-3 content as a workbook to edit.

    Defaults to the published revision, because that is what an edit has to be
    based on -- exporting a draft and uploading it back would apply one
    author's in-progress edits on top of another's.
    """
    if config_id:
        row = get(conn, config_id)
        raw, revision, status = row["config"], row["revision"], row["status"]
        digest = row["config_hash"]
    else:
        current = published(conn, model_code)
        if current:
            raw, revision = current["config"], current["revision"]
            status, digest = "published", current["config_hash"]
        else:
            # No revision published yet: the file is revision 1 in waiting. Say
            # so on the About sheet rather than stamping a revision that does
            # not exist, or the staleness check would compare against nothing.
            raw = base_config(conn, model_code, file_config)
            revision, status, digest = 0, "file (not yet registered)", config_hash(raw)
    data = workbook.export(raw, revision=revision, config_hash=digest,
                           exported_at=now, status=status)
    return data, {"revision": revision, "status": status,
                  "config_hash": digest,
                  "filename": "%s-parameters-r%s.xlsx" % (model_code.lower(),
                                                          revision)}


def preview_workbook(conn, model_code: str, data: bytes,
                     file_config: Optional[Mapping[str, Any]] = None) -> dict:
    """What an upload would change, without writing anything.

    Separate from create_draft on purpose: an author who mis-exported wants to
    see the refusal, not a draft row they then have to clean up.
    """
    base = base_config(conn, model_code, file_config)
    current = published(conn, model_code)
    expect = current["revision"] if current else None
    merged = workbook.merge(base, data, expect_revision=expect)
    problems = list(merged.problems)
    if not problems:
        problems.extend(_config_problems(merged.config))
        problems.extend(structural_delta(base, merged.config))
    return {"model_code": model_code,
            "base_revision": expect,
            "would_be_revision": next_revision(conn, model_code),
            "changes": merged.changes, "notes": merged.notes,
            "problems": problems,
            "config_hash": config_hash(merged.config),
            "unchanged": not merged.changes}


def create_draft_from_workbook(conn, model_code: str, data: bytes,
                               filename: str, notes: str, actor: str, now: str,
                               file_config: Optional[Mapping[str, Any]] = None
                               ) -> dict:
    """Turn an uploaded workbook into a draft revision."""
    outcome = preview_workbook(conn, model_code, data, file_config)
    if outcome["problems"]:
        raise ServiceError(
            400, "workbook_rejected",
            "This workbook cannot be applied: %d problem(s)."
            % len(outcome["problems"]), detail=outcome["problems"])
    if not outcome["changes"]:
        raise ServiceError(
            400, "no_changes",
            "This workbook is identical to the published revision, so there is "
            "nothing to draft. Edit a definition, some guidance, an option "
            "description or an evidence rule first.")

    base = base_config(conn, model_code, file_config)
    current = published(conn, model_code)
    merged = workbook.merge(base, data,
                            expect_revision=current["revision"] if current
                            else None)
    with db.tx(conn):
        draft = _insert(conn, model_code, merged.config, status="draft",
                        revision=next_revision(conn, model_code),
                        source=SOURCE_WORKBOOK, notes=notes, actor=actor,
                        now=now, blob=data, filename=filename,
                        supersedes_id=current["id"] if current else None)
        repo.record_audit(conn, None, actor, "config.drafted", "model_config",
                          draft["id"],
                          after={"model_code": model_code,
                                 "revision": draft["revision"],
                                 "changes": len(merged.changes),
                                 "workbook": filename}, at=now)
    return {"draft": draft, "changes": merged.changes, "notes": merged.notes}


# ── the guards ───────────────────────────────────────────────────────────────
def _config_problems(raw: Mapping[str, Any]) -> List[str]:
    """The loader's own validation, run on the candidate.

    A workbook revision should not be able to break these -- it cannot touch a
    weight -- but the loader is the authority on what a valid config is, and
    asserting that is cheaper than reasoning about whether it could.
    """
    from financials import ACCOUNTS
    from financials.ratios import RATIOS
    return list(validate(raw, set(ACCOUNTS), set(RATIOS)))


# Everything below is the scoring arithmetic and the model's identity. A
# workbook revision may not move any of it.
_STRUCTURAL_TOP = ("model_code", "entity_types", "coa_version", "rating_scale",
                   "aggregation", "rule_pipeline", "override_policy",
                   "coherence_rules")
_STRUCTURAL_SILO = ("code", "name", "group", "weight", "na_treatment",
                    "min_answered_weight_pct")
_STRUCTURAL_PARAM = ("parameter_code", "parameter_name", "parameter_type",
                     "weight", "mandatory", "formula", "formula_version",
                     "required_accounts", "basis", "bands")


def structural_delta(before: Mapping[str, Any],
                     after: Mapping[str, Any]) -> List[str]:
    """Every arithmetic or identity difference between two configs.

    Belt and braces over configio.workbook's own refusals: this reads the
    config that would be PUBLISHED, so it holds even for a draft that reached
    the table some other way.
    """
    problems = []
    for key in _STRUCTURAL_TOP:
        if before.get(key) != after.get(key):
            problems.append(
                "%s differs from the published revision. That is scorecard "
                "structure, which changes through the config file and a "
                "deploy, not through a workbook." % key)

    silos_before = {s.get("code"): s for s in before.get("silos") or ()}
    silos_after = {s.get("code"): s for s in after.get("silos") or ()}
    if set(silos_before) != set(silos_after):
        problems.append(
            "the silos differ (%s vs %s). A workbook cannot add or remove a "
            "silo." % (", ".join(sorted(silos_before)) or "none",
                       ", ".join(sorted(silos_after)) or "none"))
        return problems

    for code in sorted(silos_before):
        one, two = silos_before[code], silos_after[code]
        for key in _STRUCTURAL_SILO:
            if one.get(key) != two.get(key):
                problems.append("silo %s: %s differs from the published "
                                "revision." % (code, key))
        problems.extend(_parameter_delta(code, one, two))
    return problems


def _parameter_delta(silo_code: str, before: Mapping[str, Any],
                     after: Mapping[str, Any]) -> List[str]:
    problems = []
    one = {p.get("parameter_code"): p for p in before.get("parameters") or ()}
    two = {p.get("parameter_code"): p for p in after.get("parameters") or ()}
    if set(one) != set(two):
        problems.append(
            "silo %s: the parameters differ (%s vs %s). A workbook cannot add "
            "or remove a parameter." % (silo_code, ", ".join(sorted(one)),
                                        ", ".join(sorted(two))))
        return problems
    for code in sorted(one):
        a, b = one[code], two[code]
        for key in _STRUCTURAL_PARAM:
            if a.get(key) != b.get(key):
                problems.append("%s: %s differs from the published revision."
                                % (code, key))
        codes_a = [o.get("code") for o in a.get("answer_options") or ()]
        codes_b = [o.get("code") for o in b.get("answer_options") or ()]
        if codes_a != codes_b:
            problems.append(
                "%s: the answer options differ (%s vs %s). Every recorded "
                "decision and every eval label refers to these codes, so a "
                "workbook cannot change them."
                % (code, "/".join(str(c) for c in codes_a),
                   "/".join(str(c) for c in codes_b)))
            continue
        scores_a = [o.get("score") for o in a.get("answer_options") or ()]
        scores_b = [o.get("score") for o in b.get("answer_options") or ()]
        if scores_a != scores_b:
            problems.append("%s: the option scores differ (%s vs %s)."
                            % (code, scores_a, scores_b))
    return problems


# ── diff and publish ─────────────────────────────────────────────────────────
def diff(conn, model_code: str, draft_id: str,
         file_config: Optional[Mapping[str, Any]] = None) -> dict:
    """What publishing this draft would change, field by field.

    Recomputed from the two configs rather than replayed from the stored merge:
    the published revision can have moved since the draft was created, and the
    question a publisher is asking is what changes NOW.
    """
    draft = get(conn, draft_id)
    if draft["model_code"] != model_code:
        raise ServiceError(400, "wrong_model",
                           "That draft belongs to a different model.")
    current = published(conn, model_code)
    before = (current or {}).get("config") or dict(file_config or {})
    changes = text_delta(before, draft["config"])
    return {"draft": {k: v for k, v in draft.items() if k != "config"},
            "current_revision": (current or {}).get("revision"),
            "changes": changes,
            "structural": structural_delta(before, draft["config"]),
            "stale": bool(current and draft["supersedes_id"]
                          and draft["supersedes_id"] != current["id"])}


def text_delta(before: Mapping[str, Any],
               after: Mapping[str, Any]) -> List[dict]:
    """Field-level differences in the tier-3 surface only."""
    one = {p.get("parameter_code"): p
           for _, p in _walk(before)}
    two = {p.get("parameter_code"): p for _, p in _walk(after)}
    changes = []
    for code in sorted(set(one) & set(two)):
        a, b = one[code], two[code]
        for field in ("parameter_definition", "rating_guidance"):
            if (a.get(field) or "") != (b.get(field) or ""):
                changes.append({"parameter_code": code, "field": field,
                                "before": a.get(field), "after": b.get(field)})
        opts_a = {o.get("code"): o for o in a.get("answer_options") or ()}
        opts_b = {o.get("code"): o for o in b.get("answer_options") or ()}
        for option in sorted(set(opts_a) & set(opts_b)):
            if ((opts_a[option].get("description") or "")
                    != (opts_b[option].get("description") or "")):
                changes.append({
                    "parameter_code": code, "option_code": option,
                    "field": "option_description",
                    "before": opts_a[option].get("description"),
                    "after": opts_b[option].get("description")})
        for block in ("evidence", "review"):
            block_a = a.get(block) if isinstance(a.get(block), Mapping) else {}
            block_b = b.get(block) if isinstance(b.get(block), Mapping) else {}
            for field in sorted(set(block_a) | set(block_b)):
                if block_a.get(field) != block_b.get(field):
                    changes.append({
                        "parameter_code": code,
                        "field": "%s.%s" % (block, field),
                        "before": block_a.get(field),
                        "after": block_b.get(field)})
    return changes


def _walk(raw: Mapping[str, Any]):
    for silo in raw.get("silos") or ():
        for param in silo.get("parameters") or ():
            yield silo, param


def attach_shadow_run(conn, draft_id: str, run_id: str, actor: str,
                      now: str) -> dict:
    draft = get(conn, draft_id)
    if draft["status"] != "draft":
        raise ServiceError(409, "not_a_draft",
                           "A published revision's shadow run cannot change.")
    with db.tx(conn):
        conn.execute("UPDATE model_config SET shadow_run_id = ? WHERE id = ?",
                     (run_id, draft_id))
        repo.record_audit(conn, None, actor, "config.shadow_attached",
                          "model_config", draft_id,
                          after={"shadow_run_id": run_id}, at=now)
    return get(conn, draft_id)


def publish(conn, model_code: str, draft_id: str, actor: str, now: str,
            require_shadow: bool = True,
            file_config: Optional[Mapping[str, Any]] = None) -> dict:
    draft = get(conn, draft_id)
    if draft["model_code"] != model_code:
        raise ServiceError(400, "wrong_model",
                           "That draft belongs to a different model.")
    if draft["status"] != "draft":
        raise ServiceError(409, "not_a_draft",
                           "That revision is already published.")

    current = published(conn, model_code)
    before = (current or {}).get("config") or dict(file_config or {})

    problems = _config_problems(draft["config"])
    if problems:
        raise ServiceError(400, "invalid_config",
                           "This revision cannot be published: %d problem(s)."
                           % len(problems), detail=problems)

    problems = workbook.text_problems(draft["config"])
    if problems:
        raise ServiceError(400, "invalid_config",
                           "This revision cannot be published: %d problem(s)."
                           % len(problems), detail=problems)

    problems = structural_delta(before, draft["config"])
    if problems:
        raise ServiceError(
            409, "structural_change",
            "Publishing is refused: this revision moves %d piece(s) of "
            "scoring structure, which a workbook revision may not do."
            % len(problems), detail=problems)

    # Published under this author while the draft was open. Publishing anyway
    # would silently revert their change, because a revision is a whole config
    # and not a patch.
    if current and draft["supersedes_id"] != current["id"]:
        raise ServiceError(
            409, "stale_draft",
            "Revision %s was published after this draft was created, so "
            "publishing this draft would revert it. Download the workbook "
            "again and re-apply your edits."
            % current["revision"])

    if require_shadow and not draft["shadow_run_id"]:
        raise ServiceError(
            409, "shadow_run_required",
            "This revision has no shadow run behind it. The parameter text is "
            "what every future assessment of this model reasons from, so a "
            "change to it has to be measured against a labelled set before it "
            "can be published. Run a shadow assessment for this draft first.")

    with db.tx(conn):
        conn.execute("""
            UPDATE model_config SET status = 'published', published_by = ?,
                                    published_at = ? WHERE id = ?
        """, (service.canonical_actor(actor), now, draft_id))
        repo.record_audit(conn, None, actor, "config.published", "model_config",
                          draft_id,
                          after={"model_code": model_code,
                                 "revision": draft["revision"],
                                 "config_hash": draft["config_hash"],
                                 "shadow_run_id": draft["shadow_run_id"]},
                          at=now)
    return get(conn, draft_id)


# ── overlaying text onto an older frozen config ──────────────────────────────
TEXT_FIELDS = ("parameter_definition", "rating_guidance")


def overlay_text(frozen_raw: Mapping[str, Any],
                 candidate: Mapping[str, Any]) -> Tuple[dict, List[str]]:
    """A case's own frozen config with the candidate's tier-3 TEXT applied.

    WHY NOT JUST USE THE CANDIDATE. A shadow run has to isolate the change it is
    measuring. The candidate is built on the currently published revision, which
    for an older case may differ from what that case froze -- a weight could
    have moved in a deploy since. Swapping the config wholesale would let a
    scorecard difference show up as a text regression, and the report could not
    attribute it to either.

    So the case keeps its own arithmetic and receives only the language: the
    definition, the guidance, the option descriptions, and the evidence and
    review rules. Anything that cannot be carried across safely is skipped and
    reported, never silently half-applied.
    """
    import copy
    out = copy.deepcopy(dict(frozen_raw))
    source = {p.get("parameter_code"): p for _, p in _walk(candidate)}
    notes: List[str] = []

    for _, param in _walk(out):
        code = param.get("parameter_code")
        other = source.get(code)
        if other is None:
            notes.append("%s: not in the draft revision, so this case keeps its "
                         "own text for it" % code)
            continue
        for field in TEXT_FIELDS:
            if other.get(field) is None:
                param.pop(field, None)
            else:
                param[field] = other.get(field)

        mine = [o.get("code") for o in param.get("answer_options") or ()]
        theirs = {o.get("code"): o for o in other.get("answer_options") or ()}
        if mine != [o.get("code") for o in other.get("answer_options") or ()]:
            notes.append(
                "%s: this case's option codes (%s) differ from the draft's "
                "(%s), so its option descriptions are left alone"
                % (code, "/".join(str(c) for c in mine),
                   "/".join(str(c) for c in theirs)))
        else:
            for option in param.get("answer_options") or ():
                option["description"] = theirs[option.get("code")].get(
                    "description")

        for block in ("evidence", "review"):
            mine_block = param.get(block)
            their_block = other.get(block)
            if isinstance(mine_block, Mapping) and isinstance(their_block,
                                                              Mapping):
                param[block] = dict(their_block)
            elif isinstance(their_block, Mapping):
                notes.append("%s: this case has no %s block, so the draft's is "
                             "not applied" % (code, block))
    return out, notes
