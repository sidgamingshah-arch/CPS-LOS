"""The tier-2 methodology prompt policy: versioning, drafting, shadow, publish.

The policy is the layer a methodology owner owns -- the source hierarchy, the
recency posture, how readily to decline -- as distinct from tier 1, which is
controls in code, and tier 3, which is per-parameter definition and guidance.

WHY IT LIVES IN THE DATABASE RATHER THAN ONLY IN THE FILE. Making it config was
the point: it should change without a code deploy. A file cannot be edited from
a UI, so the config file seeds version 1 and later versions are rows here.

WHY THAT IS SAFE. A case freezes the effective policy into
`rating_case.config_json` at creation. Publishing a new version therefore cannot
retroactively change a rating that has already been produced -- which is the
property that makes editing this from a screen defensible at all. The frozen
snapshot was already load-bearing; this leans on it.

WHAT PUBLISHING STILL REQUIRES. Not a second person -- maker-checker is out of
scope by decision -- but two things that are not about who you are:

* the policy must VALIDATE, including the check that it does not try to
  countermand a tier-1 rule;
* it must have a SHADOW RUN behind it. A policy change alters every future
  rating this model produces, which is more reach than any single case decision
  in the system. The eval harness exists to say whether a change made the
  recommendations worse, and publishing without asking it would make the
  harness decorative at the one moment it matters.
"""
import json
from typing import Any, Dict, List, Mapping, Optional

from assessment.prompts import (
    PROMPT_TEMPLATE_VERSION, compose_system_prompt, invariants_intact,
    policy_fingerprint, validate_policy,
)

from . import db, repo, service
from .service import NotFound, ServiceError, new_id


# ── the effective policy ─────────────────────────────────────────────────────
def published(conn, model_code: str) -> Optional[dict]:
    row = db.one(conn, """
        SELECT * FROM prompt_policy
        WHERE model_code = ? AND status = 'published'
        ORDER BY version DESC LIMIT 1
    """, (model_code,))
    return None if row is None else _public(row)


def effective_policy(conn, model_code: str,
                     file_policy: Optional[Mapping[str, Any]] = None) -> dict:
    """The policy a NEW case would be created under.

    The published row wins over the file, because the file is only a seed. A
    deploy that edits the file after version 2 was published would otherwise
    silently roll the policy back.
    """
    row = published(conn, model_code)
    if row is not None:
        return row["policy"]
    return dict(file_policy or {})


def seed_from_file(conn, model_code: str, file_policy: Mapping[str, Any],
                   now: str) -> Optional[dict]:
    """Register the config file's policy as published version 1, once.

    Idempotent. Without this the first published version would have to be
    authored through the UI before any case could be created, which would make
    a fresh install unusable.
    """
    if not file_policy:
        return None
    if published(conn, model_code) is not None:
        return None
    return _insert(conn, model_code, dict(file_policy),
                   status="published",
                   version=int(file_policy.get("version") or 1),
                   notes="seeded from config/models/%s.json" % model_code.lower(),
                   actor="config", now=now, published=True)


def _insert(conn, model_code, policy, status, version, notes, actor, now,
            published=False, supersedes_id=None, shadow_run_id=None) -> dict:
    policy = dict(policy)
    policy["version"] = version
    policy_id = new_id("PPOL")
    db.insert(conn, "prompt_policy", {
        "id": policy_id, "model_code": model_code, "version": version,
        "policy_json": db.as_json(policy),
        "fingerprint": policy_fingerprint(policy),
        "status": status, "notes": notes or "",
        "shadow_run_id": shadow_run_id,
        "created_by": service.canonical_actor(actor), "created_at": now,
        "published_by": service.canonical_actor(actor) if published else None,
        "published_at": now if published else None,
        "supersedes_id": supersedes_id,
    })
    return get(conn, policy_id)


def get(conn, policy_id: str) -> dict:
    row = db.one(conn, "SELECT * FROM prompt_policy WHERE id = ?", (policy_id,))
    if row is None:
        raise NotFound("prompt policy %s" % policy_id)
    return _public(row)


def _public(row: Mapping[str, Any]) -> dict:
    return {
        "id": row["id"], "model_code": row["model_code"],
        "version": row["version"], "status": row["status"],
        "fingerprint": row["fingerprint"], "notes": row["notes"],
        "shadow_run_id": row["shadow_run_id"],
        "created_by": row["created_by"], "created_at": row["created_at"],
        "published_by": row["published_by"],
        "published_at": row["published_at"],
        "supersedes_id": row["supersedes_id"],
        "policy": json.loads(row["policy_json"]),
    }


def history(conn, model_code: str) -> List[dict]:
    return [_public(r) for r in db.rows(conn, """
        SELECT * FROM prompt_policy WHERE model_code = ?
        ORDER BY created_at DESC, rowid DESC
    """, (model_code,))]


def next_version(conn, model_code: str) -> int:
    row = db.one(conn, """
        SELECT MAX(version) AS v FROM prompt_policy WHERE model_code = ?
    """, (model_code,))
    return int((row and row["v"]) or 0) + 1


# ── drafting ─────────────────────────────────────────────────────────────────
def create_draft(conn, model_code: str, policy: Mapping[str, Any], notes: str,
                 actor: str, now: str, silo_codes=(),
                 start_from_published: bool = True) -> dict:
    """A draft is inert. Nothing composes a production prompt from it.

    A DRAFT IS A COMPLETE POLICY, NOT A PATCH. An omitted field falls back to
    the built-in default, not to the currently published value -- patch
    semantics would make "clear this field" and "leave it alone" the same
    request. `start_from_published` fills the gaps from the published version
    first, which is what an author editing an existing policy means, and the
    diff then shows exactly what changes.
    """
    if start_from_published:
        current = published(conn, model_code)
        if current:
            merged = dict(current["policy"])
            merged.update({k: v for k, v in policy.items() if v is not None})
            policy = merged
    problems = validate_policy(dict(policy, version=1), silo_codes)
    if problems:
        raise ServiceError(400, "invalid_policy",
                           "This policy cannot be saved as a draft: %d "
                           "problem(s)." % len(problems), detail=problems)
    current = published(conn, model_code)
    with db.tx(conn):
        draft = _insert(conn, model_code, policy, status="draft",
                        version=next_version(conn, model_code), notes=notes,
                        actor=actor, now=now,
                        supersedes_id=current["id"] if current else None)
        repo.record_audit(conn, None, actor, "policy.drafted", "prompt_policy",
                          draft["id"], after={"model_code": model_code,
                                              "version": draft["version"]},
                          at=now)
    return draft


def diff(conn, model_code: str, draft_id: str) -> dict:
    """What publishing this draft would change, field by field."""
    draft = get(conn, draft_id)
    current = published(conn, model_code)
    before = (current or {}).get("policy") or {}
    after = draft["policy"]
    keys = sorted(set(before) | set(after))
    changes = []
    for key in keys:
        if key == "version":
            continue
        old, new = before.get(key), after.get(key)
        if old != new:
            changes.append({"field": key, "before": old, "after": new})
    return {"draft": draft, "current_version": (current or {}).get("version"),
            "changes": changes}


# ── publishing ───────────────────────────────────────────────────────────────
def publish(conn, model_code: str, draft_id: str, actor: str, now: str,
            silo_codes=(), require_shadow: bool = True) -> dict:
    draft = get(conn, draft_id)
    if draft["model_code"] != model_code:
        raise ServiceError(400, "wrong_model",
                           "That draft belongs to a different model.")
    if draft["status"] != "draft":
        raise ServiceError(409, "not_a_draft",
                           "That policy version is already published.")

    problems = validate_policy(draft["policy"], silo_codes)
    if problems:
        raise ServiceError(400, "invalid_policy",
                           "This policy cannot be published: %d problem(s)."
                           % len(problems), detail=problems)

    # The structural control, re-checked on the text that would actually be
    # sent. A policy cannot remove a tier-1 rule by construction, and this
    # asserts that on the composed output rather than trusting the composer.
    missing = invariants_intact(compose_system_prompt(draft["policy"]))
    if missing:
        raise ServiceError(
            500, "invariants_missing",
            "Composing a prompt from this policy dropped %d tier-1 rule(s). "
            "Publishing is refused: those rules are the controls the rest of "
            "the pipeline assumes." % len(missing), detail=missing)

    if require_shadow and not draft["shadow_run_id"]:
        raise ServiceError(
            409, "shadow_run_required",
            "This policy has no shadow run behind it. A policy change alters "
            "every future rating this model produces, so it has to be measured "
            "against a labelled set before it can be published. Run a shadow "
            "assessment for this draft first.")

    with db.tx(conn):
        conn.execute("""
            UPDATE prompt_policy SET status = 'published', published_by = ?,
                                     published_at = ? WHERE id = ?
        """, (service.canonical_actor(actor), now, draft_id))
        repo.record_audit(conn, None, actor, "policy.published",
                          "prompt_policy", draft_id,
                          after={"model_code": model_code,
                                 "version": draft["version"],
                                 "shadow_run_id": draft["shadow_run_id"]},
                          at=now)
    return get(conn, draft_id)


def attach_shadow_run(conn, draft_id: str, run_id: str, actor: str,
                      now: str) -> dict:
    draft = get(conn, draft_id)
    if draft["status"] != "draft":
        raise ServiceError(409, "not_a_draft",
                           "A published policy's shadow run cannot change.")
    with db.tx(conn):
        conn.execute("UPDATE prompt_policy SET shadow_run_id = ? WHERE id = ?",
                     (run_id, draft_id))
        repo.record_audit(conn, None, actor, "policy.shadow_attached",
                          "prompt_policy", draft_id,
                          after={"shadow_run_id": run_id}, at=now)
    return get(conn, draft_id)


# ── composed template rows ───────────────────────────────────────────────────
def register_template(conn, kind: str, model_code: str, system_prompt: str,
                      policy_version: Optional[int],
                      fingerprint: Optional[str], silo_code: Optional[str],
                      now: str) -> str:
    """Register a composed system prompt, keyed by its own hash.

    Idempotent: the same text is one row however many calls use it, which is
    what makes `llm_call.prompt_template_id` a useful thing to group an eval
    report by.
    """
    import hashlib
    template_id = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()[:16]
    if db.one(conn, "SELECT id FROM prompt_template WHERE id = ?",
              (template_id,)) is None:
        db.insert(conn, "prompt_template", {
            "id": template_id, "kind": kind,
            "template_version": PROMPT_TEMPLATE_VERSION,
            "model_code": model_code, "policy_version": policy_version,
            "policy_fingerprint": fingerprint, "silo_code": silo_code,
            "system_prompt": system_prompt, "first_seen_at": now,
        })
    return template_id


def templates(conn, model_code: str) -> List[dict]:
    return db.rows(conn, """
        SELECT id, kind, template_version, policy_version, policy_fingerprint,
               silo_code, first_seen_at, length(system_prompt) AS length
        FROM prompt_template WHERE model_code = ?
        ORDER BY first_seen_at DESC, rowid DESC
    """, (model_code,))


def template(conn, template_id: str) -> dict:
    row = db.one(conn, "SELECT * FROM prompt_template WHERE id = ?",
                 (template_id,))
    if row is None:
        raise NotFound("prompt template %s" % template_id)
    return dict(row)


def for_case(conn, case_id: str) -> dict:
    """The policy a case was rated under, read from its FROZEN snapshot.

    Not from the published row: the whole point of the freeze is that this
    answer does not move when a new version is published.
    """
    case = repo.get_case(conn, case_id)
    if case is None:
        raise NotFound("case %s" % case_id)
    raw = repo.frozen_config(conn, case_id)
    policy = raw.get("prompt_policy") or {}
    used = db.rows(conn, """
        SELECT DISTINCT t.id, t.silo_code, t.policy_version,
               t.policy_fingerprint, t.template_version, t.system_prompt
        FROM llm_call c JOIN prompt_template t ON t.id = c.prompt_template_id
        WHERE c.case_id = ? ORDER BY t.silo_code
    """, (case_id,))
    return {
        "case_id": case_id,
        "frozen_policy": policy,
        "frozen_at_config_hash": case["config_hash"],
        "composed_prompts": [dict(r) for r in used],
        # The policy published NOW, so a reviewer can see whether the case was
        # rated under something since superseded.
        "current_published_version": (
            (published(conn, case["model_code"]) or {}).get("version")),
    }
