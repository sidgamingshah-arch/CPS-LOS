"""
The recorded-provider lane, shared by scripts/run_regression.py and any suite that must know which
branch to expect (KNOWN-DEFECTS D5, docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md §5.2, §5.6, §6, §7).

The lane exists because every advisory-invariant assertion in the gate has only ever run with
`provider: none`, which proves the deterministic FALLBACK leaves figures of record alone, not that a
MODEL's output cannot reach one. Under `provider=recorded` each advisory path takes its model branch,
answered offline from cassettes, and the same assertions run again.

Three rules keep the lane from certifying nothing (scope §11):
  * PROBE AND REFUSE. Before any suite runs, every LLM-hosting service must report the lane's mode at
    GET /<svc>/api/governance/llm/effective. A lane that only sets an env var goes green on `none`.
  * LIVENESS FROM THE LEDGER, against a DECLARED manifest. After the run, per service, the new usage
    rows must all be cassette hits (calls delta == configuredCalls delta, > 0), every new row must read
    provider=recorded, and every capability the harness declares must have a hit. The manifest is
    written here, never derived from the ledger: all() over a set read from the ledger is True on an
    empty ledger.
  * MISSES FAIL LOUDLY. Any line the run appended to <dir>/_misses.jsonl fails the lane and is printed
    with its capability and key; the service itself stayed fail-soft (SYSTEM fallback).

Suites read the lane through HELIX_E2E_LANE (none | recorded; run_regression sets it):
    import _llm_lane as lane
    lane.expect_actor_type()   # "AI" on recorded, "SYSTEM" on none
    lane.expect_model_call()   # True / False
Helpers stay strict per lane: never `in (True, False)`.
"""
import hashlib
import json
import os
import urllib.parse
import urllib.request

LANES = ("none", "recorded")
# Every service that hosts a request capability (one owner per capability, scope §5.3).
LLM_SERVICES = ("counterparty", "origination", "risk", "decision", "portfolio", "copilot")
MODEL_PREFIX = "recorded:"


def lane():
    v = (os.environ.get("HELIX_E2E_LANE") or "none").strip().lower()
    if v not in LANES:
        raise SystemExit(f"HELIX_E2E_LANE={v!r}: expected one of {LANES}")
    return v


def recorded():
    return lane() == "recorded"


def expect_model_call():
    """True when the model branch must have run (a cassette hit), False on the none lane."""
    return recorded()


def expect_actor_type():
    return "AI" if recorded() else "SYSTEM"


def expect_llm_drafted():
    return recorded()


# ------------------------------------------------------------------ HTTP

def _get(base, path, timeout=20):
    try:
        with urllib.request.urlopen(base + path, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:
        return 0, {"_error": str(e)}


def _svc(gw, svc):
    return f"{gw}/{svc}"


# ------------------------------------------------------------------ probe and refuse (§5.6, §11)

def probe(gw, services=LLM_SERVICES):
    """{svc: the service's own GET /api/governance/llm/effective, or {'_error': ...}}."""
    out = {}
    for s in services:
        st, body = _get(_svc(gw, s), "/api/governance/llm/effective")
        out[s] = body if st == 200 and isinstance(body, dict) else {"_error": f"HTTP {st} {body}"}
    return out


def refusals(effective, want, cassette_dir=None):
    """Why the lane must not run, as a list of sentences ([] = go). `want` is REPLAY (the lane) or
    LIVE_RECORDING (the record step)."""
    out = []
    dirs = set()
    for s, e in effective.items():
        if "_error" in e:
            out.append(f"{s}: effective LLM config unreadable ({e['_error']}) — is it running a build with "
                       "GET /api/governance/llm/effective?")
            continue
        if e.get("lane") != want:
            out.append(f"{s}: lane {e.get('lane')} (provider {e.get('provider')}, fence {e.get('fence')}), "
                       f"expected {want}")
        d = (e.get("cassette") or {}).get("dir")
        dirs.add(d)
        if cassette_dir and d and os.path.realpath(d) != os.path.realpath(cassette_dir):
            out.append(f"{s}: cassette dir {d}, expected {cassette_dir}")
    if len(dirs) > 1:
        out.append(f"services disagree on the cassette directory: {sorted(str(d) for d in dirs)}")
    return out


# ------------------------------------------------------------------ the ledger (§2.3, §5.6)

def ledger_snapshot(gw, capabilities_by_service):
    """Per service: (calls, configuredCalls) from /summary, and per capability the highest ledger row id
    so far (rows are read per capability: the unfiltered list is capped at 500)."""
    snap = {}
    for s, caps in capabilities_by_service.items():
        _, summ = _get(_svc(gw, s), "/api/llm/usage/summary")
        summ = summ or {}
        high = {}
        for c in caps:
            _, rows = _get(_svc(gw, s), "/api/llm/usage?capability=" + urllib.parse.quote(c, safe=""))
            rows = rows if isinstance(rows, list) else []
            high[c] = max([r.get("id") or 0 for r in rows] or [0])
        snap[s] = {"calls": int(summ.get("calls") or 0), "configured": int(summ.get("configuredCalls") or 0),
                   "high": high}
    return snap


def ledger_verdict(gw, before, capabilities_by_service):
    """[(name, ok, detail)] — the lane's liveness and coverage checks over the rows written since `before`."""
    out = []
    for s, caps in capabilities_by_service.items():
        _, summ = _get(_svc(gw, s), "/api/llm/usage/summary")
        summ = summ or {}
        dc = int(summ.get("calls") or 0) - before[s]["calls"]
        dk = int(summ.get("configuredCalls") or 0) - before[s]["configured"]
        out.append((f"{s}: made model calls in the lane and every one was a cassette hit "
                    f"(calls +{dc} == configured +{dk} > 0)", dc > 0 and dc == dk, f"calls +{dc}, configured +{dk}"))
        for c in caps:
            _, rows = _get(_svc(gw, s), "/api/llm/usage?capability=" + urllib.parse.quote(c, safe=""))
            new = [r for r in (rows if isinstance(rows, list) else []) if (r.get("id") or 0) > before[s]["high"].get(c, 0)]
            hits = [r for r in new if r.get("success") and str(r.get("model") or "").startswith(MODEL_PREFIX)]
            wrong = [r for r in new if r.get("provider") != "recorded"]
            out.append((f"{s}/{c}: replayed at least once, every new row provider=recorded",
                        bool(hits) and not wrong,
                        f"{len(new)} new row(s), {len(hits)} hit(s), non-recorded rows: "
                        f"{[(r.get('provider'), r.get('error')) for r in wrong[:3]]}"))
    return out


# ------------------------------------------------------------------ cassettes (§5.3, §7)

def _jsonl_from(path, offset):
    if not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        f.seek(offset)
        return [json.loads(l) for l in f.read().decode(errors="ignore").splitlines() if l.strip()]


def side_log_offsets(cassette_dir):
    return {n: (os.path.getsize(os.path.join(cassette_dir, n)) if os.path.exists(os.path.join(cassette_dir, n)) else 0)
            for n in ("_misses.jsonl", "_shape_hits.jsonl")}


def new_misses(cassette_dir, offsets):
    return _jsonl_from(os.path.join(cassette_dir, "_misses.jsonl"), offsets.get("_misses.jsonl", 0))


def new_shape_hits(cassette_dir, offsets):
    return _jsonl_from(os.path.join(cassette_dir, "_shape_hits.jsonl"), offsets.get("_shape_hits.jsonl", 0))


def provenance(cassette_dir):
    """The cassette set's provenance header for a lane report (§7): what each file says it came from,
    and a sha over the set so a report names exactly which cassettes it ran."""
    files = sorted(f for f in os.listdir(cassette_dir) if f.endswith(".json")) if os.path.isdir(cassette_dir) else []
    h = hashlib.sha256()
    sources = {}
    entries = 0
    for f in files:
        raw = open(os.path.join(cassette_dir, f), "rb").read()
        h.update(f.encode() + b"\0" + raw)
        try:
            cas = json.loads(raw)
        except Exception:
            sources[f] = {"_error": "unreadable"}
            continue
        src = cas.get("source") or {}
        entries += len(cas.get("entries") or [])
        sources[f] = {k: src.get(k) for k in ("origin", "provider", "model", "recordedAt", "note", "normaliser")}
    origins = sorted({str(s.get("origin")) for s in sources.values()})
    real = bool(files) and origins == ["REAL_PROVIDER"]
    return {"dir": cassette_dir, "files": len(files), "entries": entries, "sha256": h.hexdigest()[:16],
            "origins": origins, "sources": sources, "closesD5a": real,
            "label": ("REAL-PROVIDER SOURCED (as declared in the headers)" if real
                      else "MECHANISM ONLY — not a real-provider recording; does not close KNOWN-DEFECTS D5")}


def provenance_lines(p):
    lines = [f"cassettes: {p['dir']} — {p['files']} file(s), {p['entries']} entr(y/ies), set sha256 {p['sha256']}",
             f"origin(s): {', '.join(p['origins']) or 'none'} — {p['label']}"]
    seen = set()
    for s in p["sources"].values():
        key = (s.get("origin"), s.get("provider"), s.get("model"), s.get("note"))
        if key not in seen:
            seen.add(key)
            lines.append(f"  source: origin={s.get('origin')} provider={s.get('provider')} label={s.get('model')} "
                         f"note={s.get('note')!r} normaliser={s.get('normaliser')}")
    return lines
