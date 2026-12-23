#!/usr/bin/env python3
"""
Apply a `helix.overlay/1` manifest through governed public APIs only (docs/OVERLAYS.md).

  python3 scripts/apply_overlay.py --validate <manifest>
  python3 scripts/apply_overlay.py <manifest> [--gateway URL] [--inputs FILE] [--receipt FILE]
                                   [--stage uat|production] [--actor NAME] (--plan | --role ROLE | --check)
  python3 scripts/apply_overlay.py --selftest

An overlay is configuration a person would otherwise key in by hand: master records, rule-pack drafts, their
sign-offs and preview acknowledgements, an FX proposal, a default-language switch. The tool makes nobody more
powerful. Every write is the act of the person whose identity the call carries, and the server enforces every
rule it enforces for the screen. The tool only reads ahead, so that a refusal is named before anything is written.

Exit codes: 0 done (WAITING steps included) · 1 refused (server, role check, stale check / read-back, stage rule)
· 2 invalid manifest, unsupported op, --actor where identity is enforced, a NOT_PROVED kind · 3 drift (--check).
"""
import argparse
import copy
import datetime
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

CONTRACT = "helix.overlay/1"
RECEIPT_CONTRACT = "helix.overlay-receipt/1"
STAGES = ("uat", "production")

# kind -> the role(s) that run it. A two-role kind runs its first phase for the first role, its second for the other.
KIND_ROLES = {
    "master": ["maker"],
    "master-patch": ["maker"],
    "master-approve": ["master-checker"],
    "pack": ["maker"],
    "pack-patch": ["maker"],
    "signoff": None,                     # policy-signer or model-risk-signer, by its control
    "preview-ack": ["model-risk-signer"],
    "fx": ["treasury-maker", "treasury-checker"],
    "language-default": ["language-requester", "language-approver"],
    "module-setting": ["module-admin"],
}
# A kind this build has not proved end to end is refused, --validate included (exit 2).
NOT_PROVED = {"module-setting": "no private AI CAM module is booted by e2e_overlay_applier in this build, so the "
                                "settings write, its read-back and the module's own refusal are not proved"}
PREVIEW_TYPES = {"calibration": "RATING_PD_MAP", "staging": "NPA_STAGING", "auto-decision": "AUTO_DECISION_POLICY"}
PREVIEW_PATHS = {"calibration": "/risk/api/risk/calibration/preview",
                 "staging": "/portfolio/api/provisioning/staging/preview",
                 "auto-decision": "/decision/api/auto-decision/preview"}

# role -> (any-of roles required, description). None = a named person, nothing more (maker / checker of an
# ungoverned type). The server is the authority; this table only names a refusal before anything is written.
GOVERNED_TYPES = {"GOVERNANCE_POSTURE", "ACTOR_ROLE", "ACTION_ROLE", "ASSIGNMENT_POOL", "LOGIN_POLICY", "API_CLIENT"}
ROLE_AUTHORITY = {
    "maker": (None, "a named person; ACCESS_ADMIN for a governed type"),
    "master-checker": (None, "a named person other than the maker; ACCESS_ADMIN for a governed type"),
    "policy-signer": ({"POLICY_APPROVER"}, "POLICY_APPROVER (RULEPACK_SIGNOFF_POLICY)"),
    "model-risk-signer": ({"MODEL_RISK"}, "MODEL_RISK (RULEPACK_SIGNOFF_MODEL_RISK)"),
    "treasury-maker": ({"TREASURY_OPS", "MARKET_DATA"}, "TREASURY_OPS or MARKET_DATA"),
    "treasury-checker": ({"TREASURY_OPS", "MARKET_DATA"}, "TREASURY_OPS or MARKET_DATA, and not the FX maker"),
    "language-requester": ({"ACCESS_ADMIN", "COMPLIANCE"}, "ACCESS_ADMIN or COMPLIANCE (LANGUAGE_DEFAULT_SWITCH)"),
    "language-approver": ({"ACCESS_ADMIN", "COMPLIANCE"}, "ACCESS_ADMIN or COMPLIANCE, and not the requester"),
    "module-admin": (None, "the module's own masters:settings permission"),
}
ALL_ROLES = list(ROLE_AUTHORITY)
MASTER_OPS = {"list-add", "list-remove", "merge"}
PACK_OPS = {"insert-stage", "add-block", "set-key"}


class Invalid(Exception):
    """Exit 2."""


class Refused(Exception):
    """Exit 1."""


class PatchConflict(Exception):
    """A patch op that cannot apply to the live payload (exit 1, naming the step)."""


# ------------------------------------------------------------------------------------------------ JSON pointer

def _tokens(path):
    if path in ("", None):
        return []
    if not isinstance(path, str) or not path.startswith("/"):
        raise Invalid(f"path {path!r} is not a JSON pointer (RFC 6901: '' or '/a/b')")
    return [t.replace("~1", "/").replace("~0", "~") for t in path[1:].split("/")]


def pointer_get(doc, path):
    cur = doc
    for t in _tokens(path):
        if isinstance(cur, dict) and t in cur:
            cur = cur[t]
        elif isinstance(cur, list) and t.isdigit() and int(t) < len(cur):
            cur = cur[int(t)]
        else:
            raise KeyError(path)
    return cur


def _parent(doc, path, create=False):
    toks = _tokens(path)
    if not toks:
        raise PatchConflict("the root cannot be replaced")
    cur = doc
    for t in toks[:-1]:
        if isinstance(cur, dict):
            if t not in cur:
                if not create:
                    raise PatchConflict(f"{path}: '{t}' is not in the payload")
                cur[t] = {}
            cur = cur[t]
        elif isinstance(cur, list) and t.isdigit() and int(t) < len(cur):
            cur = cur[int(t)]
        else:
            raise PatchConflict(f"{path}: '{t}' is not in the payload")
    return cur, toks[-1]


# ------------------------------------------------------------------------------------------------ patch ops

def apply_master_ops(payload, ops):
    """list-add / list-remove / merge over a copy of the live payload (a value a bank added since is kept)."""
    out = copy.deepcopy(payload if isinstance(payload, dict) else {})
    for i, op in enumerate(ops):
        kind, path = op.get("op"), op.get("path", "")
        if kind == "merge":
            target = out
            for t in _tokens(path):
                if not isinstance(target, dict):
                    raise PatchConflict(f"ops[{i}] merge: {path} is not an object")
                target = target.setdefault(t, {})
            if not isinstance(target, dict):
                raise PatchConflict(f"ops[{i}] merge: {path} is not an object")
            for k, v in op["value"].items():
                target[k] = copy.deepcopy(v)
            continue
        try:
            lst = pointer_get(out, path)
        except KeyError:
            raise PatchConflict(f"ops[{i}] {kind}: {path} is not in the payload")
        if not isinstance(lst, list):
            raise PatchConflict(f"ops[{i}] {kind}: {path} is not a list")
        match, value = op.get("match"), op.get("value")
        if kind == "list-add":
            if match:
                if not isinstance(value, dict) or match not in value:
                    raise PatchConflict(f"ops[{i}] list-add: the value states no '{match}'")
                same = [e for e in lst if isinstance(e, dict) and e.get(match) == value[match]]
                if same:
                    if any(e == value for e in same):
                        continue
                    raise PatchConflict(f"ops[{i}] list-add: {path} already holds {match}={value[match]!r} with "
                                        "different content; the tool does not overwrite a value it did not add")
                lst.append(copy.deepcopy(value))
            elif value not in lst:
                lst.append(copy.deepcopy(value))
        else:  # list-remove
            if match:
                lst[:] = [e for e in lst if not (isinstance(e, dict) and e.get(match) == value)]
            else:
                lst[:] = [e for e in lst if e != value]
    return out


def apply_pack_ops(payload, ops):
    """insert-stage (after a named stage) / add-block (a key that is absent; a different value refuses) / set-key."""
    out = copy.deepcopy(payload if isinstance(payload, dict) else {})
    for i, op in enumerate(ops):
        kind = op.get("op")
        if kind == "insert-stage":
            stages = out.get("stages")
            if not isinstance(stages, list):
                raise PatchConflict(f"ops[{i}] insert-stage: the payload has no stages list")
            stage = op["stage"]
            existing = [s for s in stages if isinstance(s, dict) and s.get("key") == stage.get("key")]
            if existing:
                if existing[0] == stage:
                    continue
                raise PatchConflict(f"ops[{i}] insert-stage: stage {stage.get('key')!r} is already in the line with "
                                    "different content")
            idx = [j for j, s in enumerate(stages) if isinstance(s, dict) and s.get("key") == op["after"]]
            if not idx:
                raise PatchConflict(f"ops[{i}] insert-stage: no stage {op['after']!r} to insert after")
            stages.insert(idx[0] + 1, copy.deepcopy(stage))
        elif kind == "add-block":
            target = out
            if op.get("path"):
                try:
                    target = pointer_get(out, op["path"])
                except KeyError:
                    raise PatchConflict(f"ops[{i}] add-block: {op['path']} is not in the payload")
            if not isinstance(target, dict):
                raise PatchConflict(f"ops[{i}] add-block: the target is not an object")
            if op["key"] in target:
                if target[op["key"]] == op["value"]:
                    continue
                raise PatchConflict(f"ops[{i}] add-block: '{op['key']}' is already in the payload with a different "
                                    "value (add-block never overwrites; use set-key)")
            target[op["key"]] = copy.deepcopy(op["value"])
        else:  # set-key
            parent, last = _parent(out, op["path"])
            if isinstance(parent, dict):
                parent[last] = copy.deepcopy(op["value"])
            elif isinstance(parent, list) and last.isdigit() and int(last) < len(parent):
                parent[int(last)] = copy.deepcopy(op["value"])
            else:
                raise PatchConflict(f"ops[{i}] set-key: {op['path']} cannot be set")
    return out


# ------------------------------------------------------------------------------------------------ manifest

def _is_ref(v, tag):
    return isinstance(v, dict) and tag in v


def _walk_refs(v, fn):
    if _is_ref(v, "$file") or _is_ref(v, "$input"):
        return fn(v)
    if isinstance(v, dict):
        return {k: _walk_refs(x, fn) for k, x in v.items()}
    if isinstance(v, list):
        return [_walk_refs(x, fn) for x in v]
    return v


def _resolve_file(ref, base_dir):
    rel = ref.get("$file")
    if not isinstance(rel, str) or not rel or os.path.isabs(rel):
        raise Invalid(f"$file {rel!r} must be a relative path under the manifest's directory")
    root = os.path.realpath(base_dir)
    full = os.path.realpath(os.path.join(root, rel))
    if not (full == root or full.startswith(root + os.sep)):
        raise Invalid(f"$file {rel!r} is outside the manifest's directory")
    if not os.path.isfile(full):
        raise Invalid(f"$file {rel!r} does not exist")
    try:
        with open(full, encoding="utf-8") as fh:
            doc = json.load(fh)
    except ValueError as e:
        raise Invalid(f"$file {rel!r} is not JSON: {e}")
    ptr = ref.get("pointer", "")
    try:
        return pointer_get(doc, ptr)
    except (KeyError, Invalid):
        raise Invalid(f"$file {rel!r} holds no {ptr!r}")


def _resolve_input(ref, inputs):
    key = ref.get("$input")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_\-]+(\.[A-Za-z0-9_\-]+)*", key):
        raise Invalid(f"$input {key!r} is not a dotted key")
    if inputs is None:
        return ref  # --validate: checked for shape only
    cur = inputs
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise Invalid(f"$input {key!r} is not in --inputs")
        cur = cur[part]
    return cur


def _str(step, field, required=True):
    v = step.get(field)
    if v is None and not required:
        return
    if _is_ref(v, "$input"):
        return
    if not isinstance(v, str) or not v.strip():
        raise Invalid(f"step {step.get('id')!r}: '{field}' must be a non-empty string")


def _target(step, ids_before, by_id, want_kinds):
    has_step, has_pack = "step" in step, "pack" in step
    if has_step == has_pack:
        raise Invalid(f"step {step['id']!r}: name exactly one of 'step' (an earlier pack / pack-patch step) or "
                      "'pack' ({code, version})")
    if has_step:
        t = step["step"]
        if t not in ids_before or by_id[t]["kind"] not in want_kinds:
            raise Invalid(f"step {step['id']!r}: 'step' {t!r} is not an earlier pack / pack-patch step")
    else:
        p = step["pack"]
        if not isinstance(p, dict) or not isinstance(p.get("code"), str) or not isinstance(p.get("version"), int) \
                or set(p) - {"code", "version"}:
            raise Invalid(f"step {step['id']!r}: 'pack' must be exactly {{code, version}}")


def step_roles(step):
    if step["kind"] == "signoff":
        return ["policy-signer" if step.get("control") == "policy" else "model-risk-signer"]
    return list(KIND_ROLES[step["kind"]])


def validate_manifest(m, base_dir, inputs=None):
    """The whole offline check. Returns the manifest with $file resolved (and $input when inputs are given)."""
    if not isinstance(m, dict):
        raise Invalid("the manifest is not a JSON object")
    if m.get("contract") != CONTRACT:
        raise Invalid(f"contract must be {CONTRACT!r}, not {m.get('contract')!r}")
    for f in ("name", "description"):
        if not isinstance(m.get(f), str) or not m[f].strip():
            raise Invalid(f"'{f}' must be a non-empty string")
    if not isinstance(m.get("illustrative"), bool):
        raise Invalid("'illustrative' must be true or false")
    extra = set(m) - {"contract", "name", "description", "illustrative", "steps"}
    if extra:
        raise Invalid(f"unknown top-level field(s): {', '.join(sorted(extra))}")
    steps = m.get("steps")
    if not isinstance(steps, list) or not steps:
        raise Invalid("'steps' must be a non-empty list")
    m = copy.deepcopy(m)
    m["steps"] = [_walk_refs(s, lambda r: _resolve_file(r, base_dir) if "$file" in r else _resolve_input(r, inputs))
                  for s in steps]
    seen, by_id = [], {}
    for s in m["steps"]:
        if not isinstance(s, dict):
            raise Invalid("every step is a JSON object")
        sid = s.get("id")
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]+", sid or ""):
            raise Invalid(f"step id {sid!r} must be a plain identifier")
        if sid in by_id:
            raise Invalid(f"step id {sid!r} is used twice")
        kind = s.get("kind")
        if kind not in KIND_ROLES:
            raise Invalid(f"step {sid!r}: kind {kind!r} is not a step kind ({', '.join(KIND_ROLES)})")
        if kind in NOT_PROVED:
            raise Invalid(f"step {sid!r}: kind {kind!r} is NOT_PROVED in this build: {NOT_PROVED[kind]}")
        if "after" in s:
            a = s["after"]
            if not isinstance(a, list) or not a or not all(isinstance(x, str) for x in a):
                raise Invalid(f"step {sid!r}: 'after' must be a non-empty list of earlier step ids")
            for x in a:
                if x not in by_id:
                    raise Invalid(f"step {sid!r}: 'after' names {x!r}, which is not an EARLIER step"
                                  + (" (it comes later)" if any(t.get("id") == x for t in m["steps"]) else ""))
        if "stages" in s:
            st = s["stages"]
            if not isinstance(st, list) or not st or len(set(map(str, st))) != len(st) \
                    or any(x not in STAGES for x in st):
                raise Invalid(f"step {sid!r}: 'stages' must be a non-empty list drawn from uat / production, no value "
                              f"twice (got {st!r})")
        _validate_kind(s, seen, by_id)
        roles = step_roles(s)
        if "role" in s and (len(roles) != 1 or s["role"] != roles[0]):
            raise Invalid(f"step {sid!r}: role {s['role']!r} is not the role of a {kind} step ({' then '.join(roles)})")
        seen.append(sid)
        by_id[sid] = s
    return m


def _validate_kind(s, ids_before, by_id):
    sid, kind = s["id"], s["kind"]
    if kind in ("master", "master-patch"):
        _str(s, "type")
        _str(s, "recordKey")
        if s.get("jurisdiction") is not None:
            _str(s, "jurisdiction")
    if kind == "master" and not isinstance(s.get("payload"), dict):
        raise Invalid(f"step {sid!r}: 'payload' must be an object")
    if kind in ("master-patch", "pack-patch"):
        ops = s.get("ops")
        if not isinstance(ops, list) or not ops:
            raise Invalid(f"step {sid!r}: 'ops' must be a non-empty list")
        allowed = MASTER_OPS if kind == "master-patch" else PACK_OPS
        for i, op in enumerate(ops):
            o = op.get("op") if isinstance(op, dict) else None
            if o not in allowed:
                raise Invalid(f"step {sid!r}: ops[{i}] {o!r} is not a supported {kind} op ({', '.join(sorted(allowed))})")
            if o in MASTER_OPS:
                _tokens(op.get("path", ""))
                if "value" not in op:
                    raise Invalid(f"step {sid!r}: ops[{i}] {o} needs a value")
                if o == "merge" and not isinstance(op["value"], dict):
                    raise Invalid(f"step {sid!r}: ops[{i}] merge needs an object value")
                if op.get("match") is not None and not isinstance(op["match"], str):
                    raise Invalid(f"step {sid!r}: ops[{i}] match must be a key name")
            elif o == "insert-stage":
                if not isinstance(op.get("after"), str) or not isinstance(op.get("stage"), dict) \
                        or not op["stage"].get("key"):
                    raise Invalid(f"step {sid!r}: ops[{i}] insert-stage needs 'after' (a stage key) and a 'stage' "
                                  "with a key")
            elif o == "add-block":
                if not isinstance(op.get("key"), str) or "value" not in op:
                    raise Invalid(f"step {sid!r}: ops[{i}] add-block needs 'key' and 'value'")
                if op.get("path"):
                    _tokens(op["path"])
            else:
                if not _tokens(op.get("path", "")) or "value" not in op:
                    raise Invalid(f"step {sid!r}: ops[{i}] set-key needs a non-root 'path' and a 'value'")
    if kind == "master-approve" and "steps" in s:
        t = s["steps"]
        if not isinstance(t, list) or not t or any(x not in ids_before or by_id[x]["kind"] not in
                                                   ("master", "master-patch") for x in t):
            raise Invalid(f"step {sid!r}: 'steps' must list earlier master / master-patch steps")
    if kind in ("pack", "pack-patch"):
        _str(s, "jurisdiction")
        _str(s, "type")
        _str(s, "code", required=(kind == "pack"))
        if kind == "pack" and not isinstance(s.get("payload"), dict):
            raise Invalid(f"step {sid!r}: 'payload' must be an object")
        if s.get("effectiveFrom") is not None:
            try:
                datetime.date.fromisoformat(str(s["effectiveFrom"]))
            except ValueError:
                raise Invalid(f"step {sid!r}: effectiveFrom must be YYYY-MM-DD")
        if kind == "pack-patch" and "base" in s:
            b = s["base"]
            if not isinstance(b, dict) or not isinstance(b.get("code"), str) or not isinstance(b.get("version"), int):
                raise Invalid(f"step {sid!r}: 'base' must be {{code, version}}")
    if kind == "signoff":
        if s.get("control") not in ("policy", "model-risk"):
            raise Invalid(f"step {sid!r}: control must be policy or model-risk")
        _target(s, ids_before, by_id, ("pack", "pack-patch"))
    if kind == "preview-ack":
        if s.get("preview") not in PREVIEW_TYPES:
            raise Invalid(f"step {sid!r}: preview must be one of {', '.join(PREVIEW_TYPES)}")
        _target(s, ids_before, by_id, ("pack", "pack-patch"))
        if "step" in s and str(by_id[s["step"]].get("type", "")).upper() != PREVIEW_TYPES[s["preview"]] \
                and not _is_ref(by_id[s["step"]].get("type"), "$input"):
            raise Invalid(f"step {sid!r}: a {s['preview']} preview is for a {PREVIEW_TYPES[s['preview']]} pack")
    if kind == "fx":
        c = s.get("currency")
        if not _is_ref(c, "$input") and not (isinstance(c, str) and re.fullmatch(r"[A-Z]{3}", c)):
            raise Invalid(f"step {sid!r}: currency must be an ISO 4217 code")
        r = s.get("rate")
        if not _is_ref(r, "$input") and not (isinstance(r, (int, float)) and not isinstance(r, bool) and r > 0):
            raise Invalid(f"step {sid!r}: rate must be a positive number")
        _str(s, "reason")
    if kind == "language-default":
        _str(s, "to")
        _str(s, "reason")


def in_stage(step, stage):
    return stage in step.get("stages", STAGES)


# ------------------------------------------------------------------------------------------------ HTTP

class Api:
    def __init__(self, gateway, token=None, actor=None):
        self.gw, self.token, self.actor = gateway.rstrip("/"), token, actor
        self.writes = 0

    def call(self, method, path, body=None, timeout=120):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.gw + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        elif self.actor:
            req.add_header("X-Actor", self.actor)
        if method != "GET":
            self.writes += 1
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode() or "null"
                return r.status, json.loads(raw)
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode() or "null")
            except ValueError:
                return e.code, None
        except (urllib.error.URLError, OSError) as e:
            return 0, {"message": f"the gateway could not be reached ({e})"}

    def get(self, path, timeout=120):
        return self.call("GET", path, timeout=timeout)


def reason(status, body):
    """The server's own message, never its body."""
    msg = body.get("message") if isinstance(body, dict) else None
    return f"HTTP {status}: {msg}" if msg else f"HTTP {status} (the server stated no message)"


def q(s):
    return urllib.parse.quote(str(s), safe="")


def same_person(a, b):
    return a is not None and b is not None and str(a).strip().lower() == str(b).strip().lower()


def num_eq(a, b):
    try:
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b)))
    except (TypeError, ValueError):
        return False


def diff(old, new, prefix=""):
    """Top-level (and one level down) differences, for a person to read before they approve."""
    out = []
    old, new = old if isinstance(old, dict) else {}, new if isinstance(new, dict) else {}
    for k in sorted(set(old) | set(new)):
        if k not in old:
            out.append(f"+ {prefix}{k}: {json.dumps(new[k], sort_keys=True)[:120]}")
        elif k not in new:
            out.append(f"- {prefix}{k}")
        elif old[k] != new[k]:
            if isinstance(old[k], dict) and isinstance(new[k], dict) and not prefix:
                out.extend(diff(old[k], new[k], prefix=f"{k}."))
            elif isinstance(old[k], list) and isinstance(new[k], list):
                out.extend(f"+ {prefix}{k}[]: {json.dumps(e, sort_keys=True)[:120]}" for e in new[k] if e not in old[k])
                out.extend(f"- {prefix}{k}[]: {json.dumps(e, sort_keys=True)[:120]}" for e in old[k] if e not in new[k])
                if all(e in old[k] for e in new[k]) and all(e in new[k] for e in old[k]):
                    out.append(f"~ {prefix}{k}: reordered")
            else:
                out.append(f"~ {prefix}{k}: {json.dumps(old[k], sort_keys=True)[:60]} -> "
                           f"{json.dumps(new[k], sort_keys=True)[:60]}")
    return out


# ------------------------------------------------------------------------------------------------ the stack

class Stack:
    """Every read the tool makes. No method here writes."""

    def __init__(self, api):
        self.api = api

    def must(self, path, what, timeout=120):
        st, b = self.api.get(path, timeout=timeout)
        if st != 200:
            raise Refused(f"{what} could not be read: {reason(st, b)}")
        return b

    def history(self, typ, key):
        st, b = self.api.get(f"/config/api/masters/{q(typ)}/{q(key)}/history")
        if st == 404:
            return []
        if st != 200:
            raise Refused(f"the {typ}/{key} history could not be read: {reason(st, b)}")
        return b or []

    def active_record(self, typ, key, jurisdiction):
        live = [r for r in self.history(typ, key) if r.get("status") == "ACTIVE"
                and (r.get("jurisdiction") or None) == (jurisdiction or None)]
        return max(live, key=lambda r: r.get("version", 0)) if live else None

    def pending(self):
        return self.must("/config/api/masters/queue/pending", "the master approval queue") or []

    def line(self, jur, typ):
        return self.must(f"/config/api/rulepacks/history?jurisdiction={q(jur)}&type={q(typ)}",
                         f"the {jur} {typ} line") or []

    def pack(self, pid):
        return self.must(f"/config/api/rulepacks/{pid}", f"rule pack {pid}")

    def lookup(self, code, version):
        st, b = self.api.get(f"/config/api/rulepacks/lookup?code={q(code)}&version={int(version)}")
        if st != 200:
            raise Refused(f"rule pack {code} v{version} could not be read: {reason(st, b)}")
        return b

    def fx(self):
        return self.must("/limits/api/limits/eod/fx", "limit-service's FX table")

    def fx_proposals(self):
        return self.must("/limits/api/limits/eod/fx/proposals", "the FX proposals") or []

    def language(self):
        return self.must("/config/api/languages/default-switch", "the default-language switch")

    def principal(self, actor):
        last = None
        for svc in ("config", "limits", "risk", "decision"):
            st, b = self.api.get(f"/{svc}/api/governance/rbac/principal?actor={q(actor)}")
            if st == 200 and isinstance(b, dict):
                return b
            last = (st, b)
        raise Refused(f"the principal of '{actor}' could not be read: {reason(*last)}")


def line_numbers(line):
    latest = max((p.get("version", 0) for p in line), default=0)
    head = max((p.get("version", 0) for p in line if p.get("active")), default=0)
    return latest, head


def head_pack(line):
    act = [p for p in line if p.get("active")]
    return max(act, key=lambda p: p.get("version", 0)) if act else None


def seeded_illustrative(pack):
    return pack is not None and pack.get("createdBy") == "seed" and "illustrative" in str(pack.get("code", ""))


# ------------------------------------------------------------------------------------------------ the runner

class Runner:
    def __init__(self, manifest, stack, stage, receipt_path):
        self.m, self.s, self.stage = manifest, stack, stage
        self.steps = [st for st in manifest["steps"]]
        self.by_id = {st["id"]: st for st in self.steps}
        self.receipt_path = receipt_path
        self.receipt = {"contract": RECEIPT_CONTRACT, "manifest": manifest["name"], "stage": stage, "steps": {}}
        if receipt_path and os.path.exists(receipt_path):
            with open(receipt_path, encoding="utf-8") as fh:
                r = json.load(fh)
            if r.get("contract") != RECEIPT_CONTRACT or r.get("manifest") != manifest["name"]:
                raise Invalid(f"{receipt_path} is not a receipt of overlay {manifest['name']!r}")
            self.receipt = r
        self.memo = {}

    # -- receipt --------------------------------------------------------------------------------------------
    def rec(self, sid):
        return self.receipt["steps"].setdefault(sid, {})

    def save(self):
        if not self.receipt_path:
            return
        d = os.path.dirname(os.path.abspath(self.receipt_path))
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".receipt-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self.receipt, fh, indent=2, sort_keys=True)
        os.replace(tmp, self.receipt_path)

    # -- resolution (reads only) ----------------------------------------------------------------------------
    def stage_steps(self):
        return [st for st in self.steps if in_stage(st, self.stage)]

    def patch_base(self, st):
        """(base pack, latest, head) for a pack-patch: from the receipt when it holds them, else read now."""
        r = self.rec(st["id"])
        if "base" in r:
            return self.s.pack(r["base"]["id"]), r["latest"], r["head"]
        line = self.s.line(st["jurisdiction"], st["type"])
        if "base" in st:
            base = self.s.lookup(st["base"]["code"], st["base"]["version"])
        else:
            if not line:
                raise Refused(f"step {st['id']}: the {st['jurisdiction']} {st['type']} line holds no version to patch")
            base = max(line, key=lambda p: p.get("version", 0))
        latest, head = line_numbers(line)
        r.update({"base": {"id": base["id"], "code": base["code"], "version": base["version"]},
                  "latest": latest, "head": head})
        return base, latest, head

    def patch_result(self, st):
        base, _, _ = self.patch_base(st)
        try:
            return base, apply_pack_ops(base.get("payload"), st["ops"])
        except PatchConflict as e:
            raise Refused(f"step {st['id']}: {e}")

    def master_merged(self, st):
        live = self.s.active_record(st["type"], st["recordKey"], st.get("jurisdiction"))
        try:
            return live, apply_master_ops((live or {}).get("payload") or {}, st["ops"])
        except PatchConflict as e:
            raise Refused(f"step {st['id']}: {e}")

    def master_wanted(self, st):
        if st["kind"] == "master":
            return self.s.active_record(st["type"], st["recordKey"], st.get("jurisdiction")), st["payload"]
        return self.master_merged(st)

    def pending_record(self, st, payload):
        rid = self.rec(st["id"]).get("recordId")
        for r in self.s.pending():
            if rid is not None and r.get("id") == rid:
                if r.get("payload") != payload:
                    # The live record moved since this record was submitted (a master-patch re-applied over it now
                    # gives another payload): approving it would supersede, and so drop, what was approved meanwhile.
                    raise Refused(f"step {st['id']}: STALE — pending record {rid} ({st['type']}/{st['recordKey']}) no "
                                  "longer equals the patch applied to the live record, which moved since it was "
                                  "submitted; nothing was approved. Reject record " + str(rid) + " and re-run the maker.")
                return r
            if r.get("masterType") == st["type"] and r.get("recordKey") == st["recordKey"] \
                    and (r.get("jurisdiction") or None) == (st.get("jurisdiction") or None) and r.get("payload") == payload:
                return r
        return None

    def drafted_pack(self, st):
        """The version this pack / pack-patch step produced (receipt, else rediscovered from the line)."""
        pid = self.rec(st["id"]).get("packId")
        if pid is not None:
            return self.s.pack(pid)
        line = self.s.line(st["jurisdiction"], st["type"])
        if st["kind"] == "pack":
            hits = [p for p in line if p.get("code") == st["code"] and p.get("payload") == st["payload"]]
        else:
            # The head, or an inactive version above it, that already holds the patch: this step's draft (a re-run
            # without a receipt re-reads the line, whose latest version is then that very draft).
            _, head = line_numbers(line)
            hits = []
            for p in line:
                if p.get("version", 0) < head or (p.get("version", 0) == head and not p.get("active")):
                    continue
                try:
                    if apply_pack_ops(p.get("payload"), st["ops"]) == p.get("payload"):
                        hits.append(p)
                except PatchConflict:
                    pass
            if st.get("code"):
                hits = [p for p in hits if p.get("code") == st["code"]]
        return max(hits, key=lambda p: p.get("version", 0)) if hits else None

    def target_pack(self, st):
        if "pack" in st:
            return self.s.lookup(st["pack"]["code"], st["pack"]["version"])
        return self.drafted_pack(self.by_id[st["step"]])

    # -- in force (the way --check reads it) ----------------------------------------------------------------
    def in_force(self, st):
        k = st["kind"]
        if k in ("master", "master-patch"):
            live, want = self.master_wanted(st)
            return live is not None and live.get("payload") == want
        if k == "master-approve":
            return all(self.in_force(self.by_id[t]) for t in self.approve_targets(st))
        if k == "pack":
            p = self.drafted_pack(st)
            return bool(p and p.get("active") and p.get("policySignedOffBy") and p.get("modelRiskSignedOffBy"))
        if k == "pack-patch":
            head = head_pack(self.s.line(st["jurisdiction"], st["type"]))
            if not head:
                return False
            try:
                return apply_pack_ops(head.get("payload"), st["ops"]) == head.get("payload")
            except PatchConflict:
                return False
        if k == "signoff":
            p = self.target_pack(st)
            field = "policySignedOffBy" if st["control"] == "policy" else "modelRiskSignedOffBy"
            return bool(p and p.get(field))
        if k == "preview-ack":
            p = self.target_pack(st)
            return bool(p and (p.get("previewAckBy") or p.get("modelRiskSignedOffBy")))
        if k == "fx":
            return num_eq((self.s.fx().get("rates") or {}).get(st["currency"]), st["rate"])
        if k == "language-default":
            return (self.s.language().get("current") or {}).get("language") == st["to"]
        return False

    def approve_targets(self, st):
        ids = st.get("steps") or [x["id"] for x in self.steps
                                  if x["kind"] in ("master", "master-patch") and self.steps.index(x) < self.steps.index(st)]
        return [t for t in ids if in_stage(self.by_id[t], self.stage)]

    def waiting_on(self, st):
        return [a for a in st.get("after", []) if in_stage(self.by_id[a], self.stage) and not self.in_force(self.by_id[a])]

    # -- the stage rule ---------------------------------------------------------------------------------------
    def production_refusals(self):
        out = []
        if self.stage != "production":
            return out
        for st in self.stage_steps():
            k, sid = st["kind"], st["id"]
            if k in ("master", "master-patch"):
                _, want = self.master_wanted(st)
                if isinstance(want, dict) and want.get("illustrative") is True:
                    out.append(f"step {sid}: the {'merged ' if k == 'master-patch' else ''}payload of "
                               f"{st['type']}/{st['recordKey']} is still marked illustrative:true")
            elif k == "pack" and st["payload"].get("illustrative") is True:
                out.append(f"step {sid}: the {st['type']} payload is still marked illustrative:true")
            elif k == "pack-patch":
                base, want = self.patch_result(st)
                if seeded_illustrative(base):
                    out.append(f"step {sid}: its base {base['code']} v{base['version']} is a SEEDED illustrative "
                               "version (draft the bank's own version)")
                elif want.get("illustrative") is True:
                    out.append(f"step {sid}: the patched {st['type']} payload is still marked illustrative:true")
            elif k == "signoff" and "pack" in st:
                p = self.target_pack(st)
                if seeded_illustrative(p):
                    out.append(f"step {sid}: it signs {p['code']} v{p['version']}, a SEEDED illustrative version")
        return out

    # -- plan -------------------------------------------------------------------------------------------------
    def plan(self):
        print(f"overlay {self.m['name']} · stage {self.stage} · {'ILLUSTRATIVE' if self.m['illustrative'] else 'bank'}")
        roles_needed = []
        for st in self.steps:
            sid, k = st["id"], st["kind"]
            head = f"  {sid} [{k}] {'/'.join(step_roles(st))}"
            if not in_stage(st, self.stage):
                print(f"{head}: SKIPPED_BY_STAGE (stages {', '.join(st['stages'])})")
                continue
            if self.in_force(st):
                verdict = "SAME"
            else:
                verdict = "CHANGE" if self._exists(st) else "ADD"
                for r in step_roles(st):
                    if r not in roles_needed:
                        roles_needed.append(r)
            line = f"{head}: {verdict}"
            if st.get("after"):
                w = self.waiting_on(st)
                line += f" · after {', '.join(st['after'])}" + (f" (waits on {', '.join(w)})" if w else "")
            print(line)
            if k == "pack-patch":
                for f in ("base", "latest", "head"):   # a plan reads the line as it is now (a re-plan re-records)
                    self.rec(sid).pop(f, None)
                base, latest, headv = self.patch_base(st)
                print(f"      base {base['code']} v{base['version']} (id {base['id']}) · line latest v{latest} · "
                      f"head v{headv}")
            if verdict != "SAME" and k in ("master", "master-patch"):
                live, want = self.master_wanted(st)
                for d in diff((live or {}).get("payload"), want)[:20]:
                    print(f"      {d}")
        print(f"roles this run needs: {', '.join(roles_needed) if roles_needed else 'none (everything is in force)'}")
        self.save()

    def _exists(self, st):
        k = st["kind"]
        if k in ("master", "master-patch"):
            return self.s.active_record(st["type"], st["recordKey"], st.get("jurisdiction")) is not None
        if k in ("pack", "pack-patch"):
            return bool(self.s.line(st["jurisdiction"], st["type"]))
        return True

    # -- check ------------------------------------------------------------------------------------------------
    def check(self):
        drift = []
        for st in self.stage_steps():
            ok = self.in_force(st)
            print(f"  {st['id']} [{st['kind']}]: {'IN FORCE' if ok else 'DRIFT'}")
            if not ok:
                drift.append(st["id"])
        if drift:
            print(f"drift: {', '.join(drift)}")
            return 3
        print("every step of stage " + self.stage + " is in force")
        return 0

    # -- a role run -------------------------------------------------------------------------------------------
    def run_role(self, role, actor, principal):
        mine = [st for st in self.steps if role in step_roles(st)]
        print(f"overlay {self.m['name']} · stage {self.stage} · role {role} · as {actor}")
        # 1. who: before any write.
        kind = principal.get("principalKind") or ("HUMAN" if principal.get("human") else None)
        if kind != "HUMAN" and role != "module-admin":
            raise Refused(f"role {role}: '{actor}' is a {kind or 'non-person'} principal; every overlay act is a "
                          "named person's")
        held = {str(r).upper() for r in principal.get("roles") or []}
        need, text = ROLE_AUTHORITY[role]
        if role in ("maker", "master-checker"):
            gov = [st for st in mine if in_stage(st, self.stage) and st.get("type") in GOVERNED_TYPES]
            if role == "master-checker":
                gov = [t for st in mine if in_stage(st, self.stage) for t in self.approve_targets(st)
                       if self.by_id[t].get("type") in GOVERNED_TYPES]
            if gov and "ACCESS_ADMIN" not in held:
                first = gov[0] if isinstance(gov[0], dict) else self.by_id[gov[0]]
                raise Refused(f"step {first['id']}: role {role} needs ACCESS_ADMIN for the governed type "
                              f"{first['type']}; '{actor}' holds {', '.join(sorted(held)) or 'no role'}")
        elif need and not (need & held):
            first = next((st for st in mine if in_stage(st, self.stage)), None)
            raise Refused(f"step {first['id'] if first else '-'}: role {role} needs {text}; '{actor}' holds "
                          f"{', '.join(sorted(held)) or 'no role'}")
        # 2. the stage rule, and every pack-patch's recorded values, before any write.
        refusals = self.production_refusals()
        if refusals:
            raise Refused("production refuses: " + "; ".join(refusals))
        for st in mine:
            if in_stage(st, self.stage) and st["kind"] == "pack-patch":
                self.patch_base(st)
        self.save()
        # 3. separation of duties that can be read ahead.
        for st in mine:
            if in_stage(st, self.stage):
                self.sod(st, role, actor, ahead=True)
        # 4. the steps, in order.
        counts = {}
        for st in self.steps:
            if role not in step_roles(st):
                continue
            if not in_stage(st, self.stage):
                out = "SKIPPED_BY_STAGE"
            else:
                w = self.waiting_on(st)
                out = f"WAITING on {', '.join(w)}" if w else self.execute(st, role, actor)
            counts[out.split(" ")[0]] = counts.get(out.split(" ")[0], 0) + 1
            print(f"  {st['id']} [{st['kind']}]: {out}")
            self.save()
        print("done: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or f"the manifest has no {role} step"))
        return 0

    def sod(self, st, role, actor, ahead=False):
        """Refuse a checker / approver / second signer who is the recorded maker / requester / first signer."""
        k, sid = st["kind"], st["id"]
        if k == "master-approve":
            for t in self.approve_targets(st):
                ts = self.by_id[t]
                if self.in_force(ts):
                    continue
                _, want = self.master_wanted(ts)
                r = self.pending_record(ts, want)
                if r and same_person(r.get("maker"), actor):
                    raise Refused(f"step {sid}: '{actor}' made record {r['id']} ({ts['type']}/{ts['recordKey']}) and "
                                  "cannot approve it; the master-checker is a different person")
        elif k in ("signoff", "preview-ack"):
            p = self.target_pack(st)
            if p is None:
                return
            if same_person(p.get("createdBy"), actor):
                raise Refused(f"step {sid}: '{actor}' drafted {p['code']} v{p['version']} and cannot sign it")
            other = "modelRiskSignedOffBy" if (k == "signoff" and st["control"] == "policy") else "policySignedOffBy"
            if same_person(p.get(other), actor):
                raise Refused(f"step {sid}: '{actor}' already signed {p['code']} v{p['version']} for the other control")
        elif k == "fx" and role == "treasury-checker":
            p = self.fx_pending(st)
            if p and same_person(p.get("proposedBy"), actor):
                raise Refused(f"step {sid}: '{actor}' proposed FX {p['id']} and cannot approve it")
        elif k == "language-default" and role == "language-approver":
            p = self.lang_pending(st)
            if p and same_person(p.get("requestedBy"), actor):
                raise Refused(f"step {sid}: '{actor}' requested switch {p['id']} and cannot approve it")

    def fx_pending(self, st):
        pid = self.rec(st["id"]).get("proposalId")
        for p in self.s.fx_proposals():
            if p.get("status") == "PENDING" and (p.get("id") == pid or (
                    p.get("currency") == st["currency"] and num_eq(p.get("proposedRate"), st["rate"]))):
                return p
        return None

    def lang_pending(self, st):
        for p in self.s.language().get("switches") or []:
            if p.get("status") == "PENDING" and p.get("to") == st["to"]:
                return p
        return None

    def write(self, st, method, path, body=None, timeout=180):
        status, b = self.s.api.call(method, path, body, timeout=timeout)
        if status != 200:
            raise Refused(f"step {st['id']}: the server refused: {reason(status, b)}")
        return b

    def execute(self, st, role, actor):
        k, sid = st["kind"], st["id"]
        if k in ("master", "master-patch"):
            live, want = self.master_wanted(st)
            if live is not None and live.get("payload") == want:
                return "SKIPPED (in force)"
            pend = self.pending_record(st, want)
            if pend:
                self.rec(sid)["recordId"] = pend["id"]
                return f"RESUMED (record {pend['id']} awaits the master-checker)"
            body = {"recordKey": st["recordKey"], "jurisdiction": st.get("jurisdiction"), "payload": want,
                    "comment": st.get("comment") or f"overlay {self.m['name']} step {sid}"}
            r = self.write(st, "POST", f"/config/api/masters/{q(st['type'])}", body)
            self.rec(sid)["recordId"] = r.get("id")
            return f"SUBMITTED (record {r.get('id')} v{r.get('version')}, {r.get('status')})"
        if k == "master-approve":
            done = []
            for t in self.approve_targets(st):
                ts = self.by_id[t]
                if self.in_force(ts):
                    continue
                live, want = self.master_wanted(ts)
                r = self.pending_record(ts, want)
                if not r:
                    done.append(f"{t}: nothing pending")
                    continue
                self.sod(st, role, actor)
                print(f"    approving record {r['id']} {ts['type']}/{ts['recordKey']} (made by {r.get('maker')}):")
                for d in diff((live or {}).get("payload"), r.get("payload")) or ["(no difference to the active version)"]:
                    print(f"      {d}")
                comment = st.get("comment") or f"overlay {self.m['name']} step {sid}"
                self.write(st, "POST", f"/config/api/masters/records/{r['id']}/approve?comment={q(comment)}")
                done.append(f"{t}: approved record {r['id']}")
            return ("APPROVED " + "; ".join(done)) if any("approved" in d for d in done) else \
                ("SKIPPED (" + ("; ".join(done) if done else "every target in force") + ")")
        if k == "pack":
            p = self.drafted_pack(st)
            if p:
                self.rec(sid)["packId"] = p["id"]
                return f"SKIPPED (drafted as {p['code']} v{p['version']}, id {p['id']})"
            body = {"jurisdiction": st["jurisdiction"], "type": st["type"], "code": st["code"],
                    "payload": st["payload"], "effectiveFrom": st.get("effectiveFrom"),
                    "rationale": st.get("rationale") or f"overlay {self.m['name']} step {sid}"}
            r = self.write(st, "POST", "/config/api/rulepacks", body)
            self.rec(sid)["packId"] = r.get("id")
            return f"DRAFTED ({r.get('code')} v{r.get('version')}, id {r.get('id')}, unsigned)"
        if k == "pack-patch":
            return self.execute_patch(st)
        if k == "signoff":
            p = self.target_pack(st)
            if p is None:
                return "NOTHING TO SIGN (the target step has drafted nothing yet)"
            field = "policySignedOffBy" if st["control"] == "policy" else "modelRiskSignedOffBy"
            if p.get(field):
                return f"SKIPPED ({p['code']} v{p['version']} already {st['control']}-signed by {p.get(field)})"
            self.sod(st, role, actor)
            r = self.write(st, "POST", f"/config/api/rulepacks/{p['id']}/signoff?control={st['control']}")
            return (f"SIGNED {p['code']} v{p['version']} ({st['control']}); "
                    f"{'ACTIVE' if r.get('active') else 'inactive, awaiting the other signature'}")
        if k == "preview-ack":
            p = self.target_pack(st)
            if p is None:
                return "NOTHING TO ACKNOWLEDGE (the target step has drafted nothing yet)"
            if str(p.get("type", "")).upper() != PREVIEW_TYPES[st["preview"]]:
                raise Invalid(f"step {sid}: a {st['preview']} preview is for a {PREVIEW_TYPES[st['preview']]} pack, "
                              f"not {p.get('type')}")
            if same_person(p.get("previewAckBy"), actor) or p.get("modelRiskSignedOffBy"):
                return f"SKIPPED ({p['code']} v{p['version']} preview recorded by {p.get('previewAckBy')})"
            self.sod(st, role, actor)
            path = f"{PREVIEW_PATHS[st['preview']]}?packCode={q(p['code'])}&version={p['version']}"
            stt, prev = self.s.api.get(path, timeout=300)
            if stt != 200:
                raise Refused(f"step {sid}: the {st['preview']} preview could not be read: {reason(stt, prev)}")
            facts = [f"{kk}={str(vv)[:60]}" for kk, vv in (prev or {}).items()
                     if isinstance(vv, (str, int, float, bool))][:8]
            print(f"    preview {path}: {', '.join(facts) or 'read'}")
            self.write(st, "POST", f"/config/api/rulepacks/{p['id']}/preview-ack", timeout=300)
            return f"ACKNOWLEDGED the {st['preview']} preview of {p['code']} v{p['version']}"
        if k == "fx":
            if role == "treasury-maker":
                if self.in_force(st):
                    return "SKIPPED (the rate is in force)"
                p = self.fx_pending(st)
                if p:
                    self.rec(sid)["proposalId"] = p["id"]
                    return f"RESUMED (proposal {p['id']} awaits the treasury-checker)"
                r = self.write(st, "POST", "/limits/api/limits/eod/fx/proposals",
                               {"currency": st["currency"], "rate": st["rate"], "reason": st["reason"]})
                self.rec(sid)["proposalId"] = r.get("id")
                return f"PROPOSED ({r.get('id')}, {r.get('status')})"
            if self.in_force(st):
                return "SKIPPED (the rate is in force)"
            p = self.fx_pending(st)
            if not p:
                return "NOTHING PENDING (the treasury-maker has not proposed it)"
            self.sod(st, role, actor)
            self.write(st, "POST", f"/limits/api/limits/eod/fx/proposals/{q(p['id'])}/approve",
                       {"note": f"overlay {self.m['name']} step {sid}"})
            return f"APPROVED proposal {p['id']}"
        if k == "language-default":
            if self.in_force(st):
                return f"SKIPPED ({st['to']} is the default)"
            p = self.lang_pending(st)
            if role == "language-requester":
                if p:
                    self.rec(sid)["switchId"] = p["id"]
                    return f"RESUMED (switch {p['id']} awaits the language-approver)"
                r = self.write(st, "POST", "/config/api/languages/default-switch",
                               {"to": st["to"], "reason": st["reason"]})
                self.rec(sid)["switchId"] = r.get("id")
                return f"REQUESTED (switch {r.get('id')} to {st['to']})"
            if not p:
                return "NOTHING PENDING (the language-requester has not requested it)"
            self.sod(st, role, actor)
            self.write(st, "POST", f"/config/api/languages/default-switch/{p['id']}/approve",
                       {"comment": f"overlay {self.m['name']} step {sid}"})
            return f"APPROVED switch {p['id']}"
        raise Invalid(f"step {sid}: kind {k} is not supported")

    def execute_patch(self, st):
        sid = st["id"]
        if self.in_force(st):
            return "SKIPPED (the line's version in force already holds the patch)"
        base, want = self.patch_result(st)
        code = st.get("code") or base["code"]
        existing = self.drafted_pack(st)
        if existing:
            self.rec(sid)["packId"] = existing["id"]
            return f"SKIPPED (drafted as {existing['code']} v{existing['version']}, id {existing['id']})"
        r = self.rec(sid)
        latest, head = line_numbers(self.s.line(st["jurisdiction"], st["type"]))
        if latest != r["latest"] or head != r["head"]:
            raise Refused(f"step {sid}: STALE — the {st['jurisdiction']} {st['type']} line moved since it was recorded "
                          f"(latest v{r['latest']} -> v{latest}, head v{r['head']} -> v{head}); nothing was drafted. "
                          "Re-plan against the line as it is now.")
        body = {"jurisdiction": st["jurisdiction"], "type": st["type"], "code": code, "payload": want,
                "effectiveFrom": st.get("effectiveFrom"),
                "rationale": st.get("rationale") or f"overlay {self.m['name']} step {sid}, patch of "
                                                     f"{base['code']} v{base['version']}"}
        made = self.write(st, "POST", "/config/api/rulepacks", body)
        r["packId"] = made.get("id")
        self.save()
        back = self.s.pack(made["id"])
        if back.get("basedOnVersion") != r["head"]:
            raise Refused(f"step {sid}: READ-BACK — draft {made['id']} records basedOnVersion "
                          f"{back.get('basedOnVersion')}, not the head v{r['head']} it was planned against")
        return (f"DRAFTED ({code} v{made.get('version')}, id {made.get('id')}, basedOnVersion {r['head']}, "
                f"from base {base['code']} v{base['version']}, unsigned)")


# ------------------------------------------------------------------------------------------------ identity

def identity(api, actor_flag, need_person):
    """(actor or None). Exit 2 for --actor where identity is enforced; the token is the person's own."""
    st, sec = api.get("/config/api/security/mode")
    gst, gw = api.get("/auth/mode")
    permissive = (st == 200 and isinstance(sec, dict) and sec.get("mode") == "none"
                  and gst == 200 and isinstance(gw, dict) and gw.get("mode") == "PERMISSIVE")
    if actor_flag and not permissive:
        raise Invalid("--actor is accepted only on a PERMISSIVE gateway with security mode none; here identity is "
                      "the person's own sign-in (set HELIX_TOKEN to their bearer)")
    if actor_flag and api.token:
        raise Invalid("give either --actor or HELIX_TOKEN, not both")
    if actor_flag:
        api.actor = actor_flag
    if not need_person:
        return None
    if not api.token and not api.actor:
        raise Invalid("a role run needs the person's identity: HELIX_TOKEN (their bearer)"
                      + (", or --actor on this PERMISSIVE stack" if permissive else ""))
    wst, who = api.get("/config/api/auth/whoami")
    actor = (who or {}).get("actor") if wst == 200 and isinstance(who, dict) else None
    if not actor:
        raise Refused(f"the caller's identity could not be read: {reason(wst, who)}")
    return actor


# ------------------------------------------------------------------------------------------------ selftest

def selftest():
    ok = True

    def expect(name, cond):
        nonlocal ok
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")
        ok = ok and bool(cond)

    def invalid(m, base, needle=""):
        try:
            validate_manifest(m, base)
            return False
        except Invalid as e:
            return needle in str(e)

    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "content.json"), "w") as fh:
            json.dump({"terms": {"probe": {"term": "probe", "label": "Probe"}}}, fh)
        nom = {"id": "n1", "kind": "master", "type": "NOMENCLATURE", "recordKey": "probe",
               "payload": {"term": "probe", "label": "Probe"}}
        good = {"contract": CONTRACT, "name": "t", "description": "d", "illustrative": True, "steps": [nom]}
        expect("a minimal manifest validates", validate_manifest(good, d))
        expect("a wrong contract is refused", invalid(dict(good, contract="helix.overlay/0"), d, "contract"))
        expect("an unknown kind is refused", invalid(dict(good, steps=[dict(nom, kind="frobnicate")]), d, "kind"))
        expect("a duplicate id is refused", invalid(dict(good, steps=[nom, nom]), d, "twice"))
        expect("module-setting is NOT_PROVED", invalid(dict(good, steps=[{"id": "m", "kind": "module-setting"}]), d,
                                                       "NOT_PROVED"))
        n2 = dict(nom, id="n2", recordKey="probe2")
        expect("an after naming an earlier step validates",
               validate_manifest(dict(good, steps=[nom, dict(n2, after=["n1"])]), d))
        expect("an after naming a later step is refused",
               invalid(dict(good, steps=[dict(nom, after=["n2"]), n2]), d, "later"))
        expect("an after naming an unknown step is refused",
               invalid(dict(good, steps=[dict(nom, after=["zz"])]), d, "EARLIER"))
        expect("an after naming itself is refused", invalid(dict(good, steps=[dict(nom, after=["n1"])]), d, ""))
        for bad in (["prod"], [], ["uat", "uat"], "uat"):
            expect(f"stages {bad!r} is refused", invalid(dict(good, steps=[dict(nom, stages=bad)]), d, "stages"))
        expect("stages [production] validates", validate_manifest(dict(good, steps=[dict(nom, stages=["production"])]), d))
        ref = dict(nom, payload={"$file": "content.json", "pointer": "/terms/probe"})
        res = validate_manifest(dict(good, steps=[ref]), d)
        expect("$file with a pointer resolves", res["steps"][0]["payload"] == {"term": "probe", "label": "Probe"})
        expect("$file that is missing is refused", invalid(dict(good, steps=[dict(nom, payload={"$file": "no.json"})]),
                                                           d, "does not exist"))
        expect("$file outside the directory is refused",
               invalid(dict(good, steps=[dict(nom, payload={"$file": "../x.json"})]), d, "outside"))
        expect("$file with a missing pointer is refused",
               invalid(dict(good, steps=[dict(nom, payload={"$file": "content.json", "pointer": "/nope"})]), d, "holds no"))
        fx = {"id": "f", "kind": "fx", "currency": "KWD", "rate": {"$input": "fx.kwd"}, "reason": "first rate"}
        expect("$input validates by shape", validate_manifest(dict(good, steps=[fx]), d))
        r = validate_manifest(dict(good, steps=[fx]), d, inputs={"fx": {"kwd": 270.125}})
        expect("$input resolves from --inputs", r["steps"][0]["rate"] == 270.125)
        expect("a missing $input is refused", invalid_inputs(dict(good, steps=[fx]), d))
        expect("an unsupported op is refused",
               invalid(dict(good, steps=[{"id": "p", "kind": "master-patch", "type": "X", "recordKey": "k",
                                          "ops": [{"op": "replace", "path": "/a", "value": 1}]}]), d, "supported"))
        expect("a role that is not the kind's is refused", invalid(dict(good, steps=[dict(nom, role="policy-signer")]), d,
                                                                   "role"))
        so = {"id": "s", "kind": "signoff", "control": "policy", "pack": {"code": "c", "version": 1}}
        expect("a signoff of a named pack validates", validate_manifest(dict(good, steps=[so]), d))
        expect("a signoff naming both targets is refused",
               invalid(dict(good, steps=[dict(so, step="x")]), d, "exactly one"))
        pk = {"id": "pk", "kind": "pack", "jurisdiction": "XX", "type": "RATING_PD_MAP", "code": "c", "payload": {}}
        expect("a staging preview of a PD map step is refused",
               invalid(dict(good, steps=[pk, {"id": "pa", "kind": "preview-ack", "preview": "staging", "step": "pk"}]),
                       d, "NPA_STAGING"))
    # stage filter
    steps = [{"id": "a"}, {"id": "b", "stages": ["uat"]}, {"id": "c", "stages": ["production"]}]
    expect("the stage filter keeps a stage-less step in both stages",
           [s["id"] for s in steps if in_stage(s, "uat")] == ["a", "b"]
           and [s["id"] for s in steps if in_stage(s, "production")] == ["a", "c"])
    # patch ops
    live = {"domain": "FACILITY_TYPE", "values": [{"code": "TL", "label": "Term"}, {"code": "BANK", "label": "Bank"}]}
    out = apply_master_ops(live, [{"op": "list-add", "path": "/values", "match": "code",
                                   "value": {"code": "PROBE", "label": "Probe"}}])
    expect("list-add keeps the values a bank added", [v["code"] for v in out["values"]] == ["TL", "BANK", "PROBE"]
           and live["values"][-1]["code"] == "BANK")
    expect("list-add is idempotent", apply_master_ops(out, [{"op": "list-add", "path": "/values", "match": "code",
                                                             "value": {"code": "PROBE", "label": "Probe"}}]) == out)
    try:
        apply_master_ops(out, [{"op": "list-add", "path": "/values", "match": "code", "value": {"code": "BANK", "label": "X"}}])
        expect("list-add never overwrites a different value", False)
    except PatchConflict:
        expect("list-add never overwrites a different value", True)
    expect("list-remove by match", [v["code"] for v in apply_master_ops(out, [
        {"op": "list-remove", "path": "/values", "match": "code", "value": "TL"}])["values"]] == ["BANK", "PROBE"])
    expect("merge sets keys and keeps the rest", apply_master_ops({"a": 1, "b": {"x": 1}}, [
        {"op": "merge", "path": "", "value": {"active": True}}]) == {"a": 1, "b": {"x": 1}, "active": True})
    wf = {"stages": [{"key": "INTAKE"}, {"key": "KYC"}]}
    p = apply_pack_ops(wf, [{"op": "insert-stage", "after": "INTAKE", "stage": {"key": "PROBE"}}])
    expect("insert-stage inserts after the named stage", [s["key"] for s in p["stages"]] == ["INTAKE", "PROBE", "KYC"])
    expect("insert-stage is idempotent", apply_pack_ops(p, [{"op": "insert-stage", "after": "INTAKE",
                                                             "stage": {"key": "PROBE"}}]) == p)
    try:
        apply_pack_ops(wf, [{"op": "insert-stage", "after": "NOPE", "stage": {"key": "P"}}])
        expect("insert-stage after an unknown stage refuses", False)
    except PatchConflict:
        expect("insert-stage after an unknown stage refuses", True)
    try:
        apply_pack_ops({"islamic": {"a": 1}}, [{"op": "add-block", "key": "islamic", "value": {"a": 2}}])
        expect("add-block over a different block refuses", False)
    except PatchConflict:
        expect("add-block over a different block refuses", True)
    expect("set-key sets a key", apply_pack_ops({"mode": "OFF"}, [{"op": "set-key", "path": "/mode",
                                                                   "value": "DECLINE_ONLY"}]) == {"mode": "DECLINE_ONLY"})
    # roles
    expect("every kind names its roles", all(step_roles({"kind": k, "control": "policy"}) for k in KIND_ROLES))
    expect("a signoff's role follows its control", step_roles({"kind": "signoff", "control": "model-risk"})
           == ["model-risk-signer"])
    expect("the role table covers every role a kind names",
           all(r in ROLE_AUTHORITY for k in KIND_ROLES for r in step_roles({"kind": k, "control": "policy"})))
    expect("signers need their control's role", ROLE_AUTHORITY["policy-signer"][0] == {"POLICY_APPROVER"}
           and ROLE_AUTHORITY["model-risk-signer"][0] == {"MODEL_RISK"})
    expect("seeded illustrative is code + createdBy seed",
           seeded_illustrative({"createdBy": "seed", "code": "cbb_x_illustrative"})
           and not seeded_illustrative({"createdBy": "a.person", "code": "cbb_x_illustrative"})
           and not seeded_illustrative({"createdBy": "seed", "code": "rbi_x_v1"}))
    print("selftest " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def invalid_inputs(m, d):
    try:
        validate_manifest(m, d, inputs={"fx": {}})
        return False
    except Invalid:
        return True


# ------------------------------------------------------------------------------------------------ main

def load(path, inputs=None):
    try:
        with open(path, encoding="utf-8") as fh:
            m = json.load(fh)
    except (OSError, ValueError) as e:
        raise Invalid(f"{path} could not be read as JSON: {e}")
    return validate_manifest(m, os.path.dirname(os.path.abspath(path)), inputs)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Apply a helix.overlay/1 manifest through governed public APIs.")
    ap.add_argument("manifest", nargs="?")
    ap.add_argument("--validate", metavar="MANIFEST")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--gateway", default=os.environ.get("HELIX_GATEWAY", "http://localhost:8080"))
    ap.add_argument("--inputs")
    ap.add_argument("--receipt")
    ap.add_argument("--stage", default="uat", choices=STAGES)
    ap.add_argument("--actor")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--plan", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--role", choices=ALL_ROLES)
    a = ap.parse_args(argv)
    try:
        if a.selftest:
            return selftest()
        if a.validate:
            m = load(a.validate)
            print(f"{a.validate}: valid ({len(m['steps'])} steps)")
            return 0
        if not a.manifest or not (a.plan or a.check or a.role):
            raise Invalid("give a manifest and one of --plan, --role ROLE or --check (or --validate / --selftest)")
        inputs = None
        if a.inputs:
            with open(a.inputs, encoding="utf-8") as fh:
                inputs = json.load(fh)
        m = load(a.manifest, inputs if inputs is not None else {})
        api = Api(a.gateway, token=os.environ.get("HELIX_TOKEN") or None)
        actor = identity(api, a.actor, need_person=bool(a.role))
        runner = Runner(m, Stack(api), a.stage, a.receipt)
        if a.check:
            return runner.check()
        if a.plan:
            runner.plan()
            refusals = runner.production_refusals()
            if refusals:
                raise Refused("production refuses: " + "; ".join(refusals))
            return 0
        principal = runner.s.principal(actor)
        return runner.run_role(a.role, actor, principal)
    except Invalid as e:
        print(f"INVALID: {e}", file=sys.stderr)
        return 2
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
