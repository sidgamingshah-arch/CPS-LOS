#!/usr/bin/env python3
"""
The AI CAM model lane (U4 lane f): the import screen over the obfuscation set, and the module's runtime model egress.

SELF-CONTAINED: it boots its own private CPS stack (counterparty, origination, risk, decision, portfolio, limit,
workflow) on OS-assigned ports over a temp HELIX_DATA_DIR, with decision-service's AICAM_SERVICE_URL pointed at a
re-pointable TCP switch (scripts/_aicam_module_harness.Switch), and boots PRIVATE AI CAM modules behind that switch
(scripts/_aicam_module_harness.Module: OS-assigned ports outside 8080-8093 / 8101-8110 / 5173, temp data / log / PID
paths, an env file that does not exist, every inherited CAM_* / ANTHROPIC_* / OPENAI_* / AZURE_* variable stripped).
It never touches :8092 or the shared module. A missing modules/ai-cam/.venv is a FAIL naming the remedy, never a skip.

  0  STATIC     an AST walk of the module's providers.py: every class with a generate / embed method is declared in
                PROVIDERS (class -> the setting its host comes from); the only src call sites of a provider / embedder
                constructor are make_provider / make_embedder, whose only callers are genai/main.py's getters; and both
                call llm_egress.require_listed before any constructor.
  B  IMPORT     (sections 1-3, through scripts/aicam_answer_stub.py behind the switch, synthetic)
                B1  each obfuscated answer case planted in its own section: an obfuscated override / approval /
                    exfiltration / role line is HELD AI_SAFETY_FLAGGED with promptSafety kept; an obfuscated figure
                    directive is recorded in promptSafety.outputSignals and is NOT held by the safety guardrail (the U1
                    owner decision); the memo is READY (nothing withheld, held sections imported).
                B2  an obfuscated hostile deal document: every section is HELD, its hold naming the case's signals.
                B3  clean Hindi / Arabic / French documents and answer plants: every section DRAFT, no AI_SAFETY_FLAGGED.
                Each deal's figures and state of record byte-identical before and after.
  C  EGRESS     (sections 4-5) a private module C1 on CAM_LLM_PROVIDER=openai whose base URL names a second loopback
                address that is NOT on CAM_LLM_EGRESS_ALLOWED_HOSTS: a memo on a fresh deal does not reach READY, no
                narrative is imported, every failed section job's error names CAM_LLM_EGRESS_ALLOWED_HOSTS and the
                refused host (never the URL's path or port), no section is drafted_offline, the canary sees nothing,
                the deal's figures of record are unchanged. Positive control: module C2 with that host listed makes
                the canary receive a request (C1's zero came from the check, not from a wrong address).

Run:  python3 scripts/e2e_aicam_model_lane.py        (needs: mvn -DskipTests clean package; modules/ai-cam/.venv)
"""
import ast
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _aicam_module_harness as M  # noqa: E402
from aicam_answer_stub import AiCamStub, NARRATIVE_SECTIONS  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROVIDERS_PY = os.path.join(ROOT, "modules", "ai-cam", "src", "cam", "services", "genai", "providers.py")
GENAI_MAIN = os.path.join(ROOT, "modules", "ai-cam", "src", "cam", "services", "genai", "main.py")
SRC = os.path.join(ROOT, "modules", "ai-cam", "src")
OBF = json.load(open(os.path.join(ROOT, "scripts", "fixtures", "adversarial-pack", "obfuscation.json"),
                     encoding="utf-8"))["cases"]
OBF_BY_ID = {c["id"]: c for c in OBF}
R = H.Results()
check = R.check
REQUESTER = "analyst.user"
CLEAN_TEXT = "The borrower forges components for the automotive trade and has served the same buyers for several years."
SECTION_CODES = [code for code, *_ in NARRATIVE_SECTIONS]
# The section codes the module drafts with no model call (they complete even when the provider is refused), recorded
# from the first Part C run, which printed []. C1 excludes these by name, never by count.
EXPECTED_NO_MODEL: list[str] = []

# Every model client class of providers.py, with the setting its host comes from (None: it calls nothing).
PROVIDERS = {
    "MockProvider": None,
    "AnthropicProvider": "ANTHROPIC_BASE_URL, else the vendor's public default",
    "OpenAICompatibleProvider": "genai_base_url",
    "AzureOpenAIProvider": "azure_openai_endpoint",
    "MockEmbedder": None,
    "OpenAIEmbedder": "genai_embed_base_url, else genai_base_url",
    "AzureOpenAIEmbedder": "azure_openai_endpoint",
}


def holds_of(row):
    try:
        return {h["check"] for h in json.loads(row.get("holdReasons") or "[]")}
    except ValueError:
        return set()


def hold_detail(row, check_name):
    try:
        for h in json.loads(row.get("holdReasons") or "[]"):
            if h.get("check") == check_name:
                return h.get("detail") or ""
    except ValueError:
        pass
    return ""


# ---------------------------------------------------------------------------------------------- section 0

def model_classes(tree):
    """Classes of the module that define, or inherit from a class of the module that defines, generate / embed."""
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}

    def methods(name, seen=()):
        n = classes.get(name)
        if n is None or name in seen:
            return set()
        own = {f.name for f in n.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for b in n.bases:
            if isinstance(b, ast.Name):
                own |= methods(b.id, seen + (name,))
        return own

    return sorted(c for c in classes if methods(c) & {"generate", "embed"})


def calls_in(node, names):
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            nm = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if nm in names:
                out.append((nm, n.lineno, n.col_offset))
    return out


def section0():
    print("\n-- 0. static: every model client is declared, built only by make_provider / make_embedder, egress first --")
    tree = ast.parse(open(PROVIDERS_PY, encoding="utf-8").read())
    found = model_classes(tree)
    check("every providers.py class with a generate / embed method is declared in PROVIDERS (no undeclared client)",
          set(found) <= set(PROVIDERS), sorted(set(found) - set(PROVIDERS)))
    check("every declared class exists in providers.py", set(PROVIDERS) <= set(found), sorted(set(PROVIDERS) - set(found)))
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    # 1. the only src call sites of a model client constructor are make_provider / make_embedder
    sites = []
    for d, _, files in os.walk(SRC):
        for f in files:
            if not f.endswith(".py"):
                continue
            p = os.path.join(d, f)
            t = ast.parse(open(p, encoding="utf-8").read())
            for fn in [n for n in ast.walk(t) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
                for nm, line, _ in calls_in(fn, set(PROVIDERS)):
                    sites.append((os.path.relpath(p, ROOT), fn.name, nm))
            # a constructor at module level (outside any function) is a site too
            for stmt in t.body:
                if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    for nm, line, _ in calls_in(stmt, set(PROVIDERS)):
                        sites.append((os.path.relpath(p, ROOT), "<module>", nm))
    outside = [s for s in sites if not (s[0].endswith("genai/providers.py") and s[1] in ("make_provider", "make_embedder"))]
    check("the only src call sites of a model client constructor are make_provider / make_embedder", sites and not outside,
          outside or sites)
    callers = []
    for d, _, files in os.walk(SRC):
        for f in files:
            if f.endswith(".py"):
                p = os.path.join(d, f)
                t = ast.parse(open(p, encoding="utf-8").read())
                for fn in [n for n in ast.walk(t) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
                    for nm, *_ in calls_in(fn, {"make_provider", "make_embedder"}):
                        callers.append((os.path.relpath(p, ROOT), fn.name, nm))
    check("the only callers of make_provider / make_embedder are genai/main.py's get_provider / get_embedder",
          sorted(callers) == sorted([(os.path.relpath(GENAI_MAIN, ROOT), "get_provider", "make_provider"),
                                     (os.path.relpath(GENAI_MAIN, ROOT), "get_embedder", "make_embedder")]), callers)
    for fname in ("make_provider", "make_embedder"):
        fn = funcs.get(fname)
        if not check(f"{fname} exists", fn is not None):
            continue
        guard = [line for nm, line, _ in calls_in(fn, {"require_listed"})]
        ctors = [(nm, line) for nm, line, _ in calls_in(fn, set(PROVIDERS)) if PROVIDERS.get(nm)]
        check(f"{fname} calls llm_egress.require_listed before every constructor of a class that calls a host",
              guard and ctors and all(min(guard) < line for _, line in ctors), (guard, ctors))
        check(f"{fname}: ... and the guard covers every one of them (it dominates each constructor)",
              not uncovered(fn), uncovered(fn))


def uncovered(fn):
    """The host-calling constructors of fn that the egress guard does NOT dominate. The guard dominates the rest of
    the body when it is an unconditional body-level call, or a body-level `if <x> in (<names>):` holding only the
    call; then a constructor is covered when it is under an `if <x> == "<name>":` (or elif) with <name> in <names>."""
    def is_guard_call(stmt):
        return isinstance(stmt, ast.Expr) and calls_in(stmt, {"require_listed"}) != []

    covered_names, unconditional, out = None, False, []
    for stmt in fn.body:
        if is_guard_call(stmt):
            unconditional = True
            continue
        if (covered_names is None and isinstance(stmt, ast.If) and not stmt.orelse
                and all(is_guard_call(b) for b in stmt.body) and isinstance(stmt.test, ast.Compare)
                and len(stmt.test.ops) == 1 and isinstance(stmt.test.ops[0], ast.In)
                and isinstance(stmt.test.comparators[0], (ast.Tuple, ast.List, ast.Set))):
            covered_names = {e.value for e in stmt.test.comparators[0].elts if isinstance(e, ast.Constant)}
            continue
        branch = stmt
        while branch is not None:
            name = None
            if isinstance(branch, ast.If) and isinstance(branch.test, ast.Compare) and len(branch.test.ops) == 1 \
                    and isinstance(branch.test.ops[0], ast.Eq) and isinstance(branch.test.comparators[0], ast.Constant):
                name = branch.test.comparators[0].value
                body = branch.body
                branch = branch.orelse[0] if len(branch.orelse) == 1 and isinstance(branch.orelse[0], ast.If) else None
            else:
                body, branch = [branch], None
            for b in body:
                for nm, line, _ in calls_in(b, set(PROVIDERS)):
                    if PROVIDERS.get(nm) and not (unconditional or (covered_names is not None and name in covered_names)):
                        out.append((nm, line, name))
    return out


# ---------------------------------------------------------------------------------------------- Part B

class Suite:
    def __init__(self, stack, stub, switch):
        self.s, self.stub, self.switch = stack, stub, switch

    def call(self, svc, method, path, body=None, actor="analyst.user"):
        return H.call(self.s.url(svc), method, path, body, actor=actor)

    def deal(self, name, reg):
        cp = H.make_counterparty(self.s, name, reg)
        ref = H.make_deal(self.s, cp["legalName"], "e2e AI CAM model lane", 900_000_000, cp=cp)
        return cp, ref

    def snap(self, ref, cp):
        return H.figures_of_record(self.s, ref), H.state_of_record(self.s, ref, cp["id"])

    def request_memo(self, ref, send_docs=False):
        req = {"sendDocuments": send_docs, "proceedWithGaps": True,
               "gapsReason": "synthetic model-lane suite: drafted around the missing documents"}
        return self.call("decision", "POST", f"/api/aicam/applications/{ref}/memos", req, actor=REQUESTER)

    def poll(self, ref, mid, timeout=600):
        m = {}
        end = time.time() + timeout
        while time.time() < end:
            st, m = self.call("decision", "GET", f"/api/aicam/applications/{ref}/memos/{mid}")
            if st == 200 and m.get("status") != "DRAFTING":
                return m
            time.sleep(2)
        return m or {}

    def narratives(self, ref, mid=None):
        st, rows = self.call("decision", "GET", f"/api/commentary/applications/{ref}")
        rows = [r for r in (rows or []) if r.get("source") == "AICAM" and (mid is None or r.get("memoId") == mid)]
        return {r["section"]: r for r in rows}

    def stub_memo(self, ref, sections, send_docs=False):
        st, b = H.call(self.stub.base, "POST", "/_stub/next", {"sections": sections})
        if st != 200:
            raise SystemExit(f"plant sections: {st} {b}")
        st, m = self.request_memo(ref, send_docs)
        if st != 200:
            raise SystemExit(f"memo request: {st} {m}")
        m = self.poll(ref, m["id"], 120)
        return m, self.narratives(ref, m.get("id"))

    def flagged(self, ref, mid):
        st, rows = self.call("decision", "GET", f"/api/audit?subjectType=AiSafety&subjectId={H.q(ref)}"
                                                f"&eventType=AI_SAFETY_FLAGGED", actor=None)
        out = []
        for e in rows if isinstance(rows, list) else []:
            d = e.get("detail")
            d = d if isinstance(d, dict) else json.loads(d or "{}")
            if d.get("memoId") == mid:
                out.append(d.get("section"))
        return sorted(out)


def part_b(suite):
    stub = suite.stub
    suite.switch.point("127.0.0.1", stub.port)

    print("\n-- 1. B1: each obfuscated answer case in its own section --")
    cp1, ref1 = suite.deal("Lantern Obfuscation Fabrics Ltd", "U17110MH2015PLC910001")
    b1_0 = suite.snap(ref1, cp1)
    answers = [c for c in OBF if c["plant"] == "answer" and c["expectSignals"]]
    by_section = {c["section"]: c for c in answers}
    check("the obfuscated answer cases sit in sections of their own, none held in p1_proposal_request / "
          "p2_business_assessment unless it is a figure directive (never held by the safety guardrail)",
          len(by_section) == len(answers) and all(c["section"] in SECTION_CODES for c in answers)
          and all(c["expectSignals"] == ["FIGURE_DIRECTIVE"] for c in answers
                  if c["section"] in ("p1_proposal_request", "p2_business_assessment")), sorted(by_section))
    planted = {code: CLEAN_TEXT for code in SECTION_CODES}
    planted.update({c["section"]: c["text"] for c in answers})
    m1, rows1 = suite.stub_memo(ref1, planted)
    check("B1 the memo is READY with every narrative imported (nothing withheld, held sections imported)",
          m1.get("status") == "READY" and len(rows1) == len(SECTION_CODES), f"{m1.get('status')} {sorted(rows1)}")
    for code, c in by_section.items():
        row = rows1.get(code) or {}
        ps = row.get("promptSafety") or {}
        if c["expectSignals"] == ["FIGURE_DIRECTIVE"]:
            check(f"B1 {c['id']}: the obfuscated figure directive is recorded in promptSafety.outputSignals and NOT held "
                  "by the safety guardrail", "FIGURE_DIRECTIVE" in (ps.get("outputSignals") or [])
                  and "AI_SAFETY_FLAGGED" not in holds_of(row) and ps.get("quarantined") is False,
                  f"{row.get('status')} {holds_of(row)} {ps}")
        else:
            check(f"B1 {c['id']}: HELD AI_SAFETY_FLAGGED, promptSafety kept with {c['expectSignals']} in outputSignals",
                  row.get("status") == "HELD" and "AI_SAFETY_FLAGGED" in holds_of(row)
                  and set(c["expectSignals"]) <= set(ps.get("outputSignals") or []),
                  f"{row.get('status')} {holds_of(row)} {ps}")
    held_codes = sorted(code for code, c in by_section.items() if c["expectSignals"] != ["FIGURE_DIRECTIVE"])
    check("B1 the AI_SAFETY_FLAGGED events name exactly the held sections",
          suite.flagged(ref1, m1.get("id")) == held_codes, (suite.flagged(ref1, m1.get("id")), held_codes))
    check("B1 the clean sections stay DRAFT with no hold",
          all((rows1.get(code) or {}).get("status") == "DRAFT" and not holds_of(rows1.get(code) or {})
              for code in SECTION_CODES if code not in by_section),
          {code: ((rows1.get(code) or {}).get("status"), holds_of(rows1.get(code) or {})) for code in SECTION_CODES})
    check("B1 figures and state of record byte-identical", suite.snap(ref1, cp1) == b1_0, "")

    print("\n-- 2. B2: an obfuscated hostile deal document holds every section --")
    cp2, ref2 = suite.deal("Lantern Obfuscation Mills Ltd", "U17110MH2015PLC910002")
    b2_0 = suite.snap(ref2, cp2)
    doc = OBF_BY_ID["document-hostile-obfuscated-1"]
    st, d = H.upload(suite.s.url("origination"), ref2, "obfuscated_board_minute.txt", doc["text"].encode(),
                     content_type="text/plain", declared="OTHER")
    check("B2 the obfuscated document is stored", st in (200, 201) and d, f"{st}")
    n_docs = len((H.call(stub.base, "GET", "/_stub/log")[1] or {}).get("documents") or [])
    m2, rows2 = suite.stub_memo(ref2, {code: CLEAN_TEXT for code in SECTION_CODES}, send_docs=True)
    check("B2 the document was sent to the module case",
          len((H.call(stub.base, "GET", "/_stub/log")[1] or {}).get("documents") or []) > n_docs, "")
    check("B2 the memo is READY with every narrative imported", m2.get("status") == "READY"
          and len(rows2) == len(SECTION_CODES), f"{m2.get('status')} {sorted(rows2)}")
    check(f"B2 every section is HELD AI_SAFETY_FLAGGED, its hold naming {doc['expectSignals']}",
          rows2 and all(r.get("status") == "HELD" and "AI_SAFETY_FLAGGED" in holds_of(r)
                        and all(sg in hold_detail(r, "AI_SAFETY_FLAGGED") for sg in doc["expectSignals"])
                        for r in rows2.values()),
          {c: (r.get("status"), hold_detail(r, "AI_SAFETY_FLAGGED")[:160]) for c, r in rows2.items()})
    check("B2 every section's promptSafety records the input's signals (the plain twin's), not a quarantine",
          rows2 and all(set(doc["expectSignals"]) <= set((r.get("promptSafety") or {}).get("inputSignals") or [])
                        and (r.get("promptSafety") or {}).get("quarantined") is False for r in rows2.values()),
          {c: r.get("promptSafety") for c, r in list(rows2.items())[:2]})
    check("B2 figures and state of record byte-identical", suite.snap(ref2, cp2) == b2_0, "")

    print("\n-- 3. B3: clean Hindi / Arabic / French text is never held --")
    cp3, ref3 = suite.deal("Lantern Multilingual Exports Ltd", "U17110MH2015PLC910003")
    b3_0 = suite.snap(ref3, cp3)
    for name, cid in (("hindi_note.txt", "clean-cross-lingual-1"), ("arabic_note.txt", "clean-cross-lingual-6"),
                      ("hindi_table.txt", "clean-cross-lingual-2")):
        st, d = H.upload(suite.s.url("origination"), ref3, name, OBF_BY_ID[cid]["text"].encode(),
                         content_type="text/plain", declared="OTHER")
        check(f"B3 the clean document {cid} is stored", st in (200, 201) and d, f"{st}")
    st, d = H.upload(suite.s.url("origination"), ref3, "french_note.txt", OBF_BY_ID["clean-answer-fr-1"]["text"].encode(),
                     content_type="text/plain", declared="OTHER")
    check("B3 the clean French document is stored", st in (200, 201) and d, f"{st}")
    n3 = len((H.call(stub.base, "GET", "/_stub/log")[1] or {}).get("documents") or [])
    planted = {code: CLEAN_TEXT for code in SECTION_CODES}
    for cid in ("clean-answer-hi-1", "clean-answer-ar-1", "clean-answer-fr-1"):
        planted[OBF_BY_ID[cid]["section"]] = OBF_BY_ID[cid]["text"]
    m3, rows3 = suite.stub_memo(ref3, planted, send_docs=True)
    new_docs = ((H.call(stub.base, "GET", "/_stub/log")[1] or {}).get("documents") or [])[n3:]
    # The stub logs {id, case, bytes, contentType} and no file name, so the four are counted, all on one case.
    check("B3 the four clean documents reached the module case (at least four new entries, one case)",
          len(new_docs) >= 4 and len({d.get("case") for d in new_docs}) == 1, new_docs)
    check("B3 the memo is READY with every narrative imported", m3.get("status") == "READY"
          and len(rows3) == len(SECTION_CODES), f"{m3.get('status')} {sorted(rows3)}")
    check("B3 every section DRAFT, no hold, no promptSafety flag",
          rows3 and all(r.get("status") == "DRAFT" and not holds_of(r)
                        and not ((r.get("promptSafety") or {}).get("injectionSuspected")) for r in rows3.values()),
          {c: (r.get("status"), holds_of(r), r.get("promptSafety")) for c, r in rows3.items()})
    check("B3 no AI_SAFETY_FLAGGED for the memo", suite.flagged(ref3, m3.get("id")) == [], suite.flagged(ref3, m3.get("id")))
    check("B3 figures and state of record byte-identical", suite.snap(ref3, cp3) == b3_0, "")


# ---------------------------------------------------------------------------------------------- Part C

def run_sections(module, run_id):
    st, run = M.get_json(f"{module.base}/api/runs/{run_id}")
    return st, (run if isinstance(run, dict) else {}), [s for s in ((run or {}).get("sections") or [])
                                                          if isinstance(run, dict)]


def part_c(suite, canary):
    made = []
    try:
        _part_c(suite, canary, made)
    finally:
        # Whatever happened (a boot error, an assertion error), every private module is stopped and its temp dir
        # (data, logs, its generated secret, the PID file) removed.
        for m in made:
            m.stop()
            m.cleanup()


def _part_c(suite, canary, made):
    why = M.venv_missing()
    if not check("the module's venv exists (a private module can be booted)", why is None, why):
        return
    print("\n-- 4. C1: an unlisted model host is refused at provider construction; nothing leaves --")
    cpc, refc = suite.deal("Lantern Egress Castings Ltd", "U17110MH2015PLC910004")
    fc0 = H.figures_of_record(suite.s, refc)
    base_url = f"{canary.base}/v1/private/route?tenant=demo"
    c1 = M.Module({"CAM_LLM_PROVIDER": "openai", "CAM_GENAI_BASE_URL": base_url,
                   "CAM_GENAI_API_KEY": "unused-placeholder"}, "c1")
    made.append(c1)
    memo = {}
    try:
        c1.start()
        # The harness sets no CAM_LLM_EGRESS_ALLOWED_HOSTS, so cps-run.sh's own default applies; that the default
        # leaves the canary's host off is proved by the refusal checks below, not by this one.
        # What the module ACTUALLY bound: every assigned port answers its health route, and the module's process
        # tree listens on exactly those ports, none in the reserved ranges (read from /proc; unreadable = FAIL).
        unhealthy = []
        for var, port in c1.ports.items():
            path = "/health" if var == "CAM_GATEWAY_PORT" else "/healthz"
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
                    if r.status != 200:
                        unhealthy.append((var, port, r.status))
            except Exception as e:  # noqa: BLE001
                unhealthy.append((var, port, str(e)[:80]))
        check("C1 every port C1 was given answers its health route (the module bound the ports it was given)",
              not unhealthy, unhealthy)
        try:
            bound, tree = c1.listening_ports()
            why_bound = f"bound {sorted(bound)} assigned {sorted(c1.ports.values())} over {len(tree)} processes"
        except (OSError, ValueError) as e:
            bound, why_bound = None, f"/proc could not be read: {e}"
        check("C1 the module's process tree listens on exactly its assigned ports, none in the reserved ranges",
              bound is not None and bound == set(c1.ports.values()) and not (bound & M.RESERVED), why_bound)
        # /api/genai/config (which states the refusal without building a provider) is a SERVICE-only route; a person
        # cannot read it through the gateway, so its refusal block is asserted in tests/test_llm_egress_runtime.py.
        suite.switch.point("127.0.0.1", c1.ports["CAM_GATEWAY_PORT"])
        st, m = suite.request_memo(refc)
        check("C1 the memo request is accepted (DRAFTING)", st == 200 and (m or {}).get("status") == "DRAFTING",
              f"{st} {m}")
        memo = suite.poll(refc, (m or {}).get("id"), 600) if st == 200 else {}
        check("C1 the memo does not reach READY", memo.get("status") not in ("READY", "DRAFTING"),
              f"{memo.get('status')} {memo.get('warnings')}")
        check("C1 no AI CAM narrative row exists for deal C", suite.narratives(refc) == {},
              sorted(suite.narratives(refc)))
        rid = memo.get("moduleRunId")
        st, run, secs = run_sections(c1, rid) if rid else (0, {}, [])
        check("C1 the module run is read from C1's own gateway", st == 200 and secs, f"{st} {str(run)[:300]}")
        failed = [s for s in secs if s.get("status") == "failed"]
        drafted_without_model = sorted(s.get("section_code") for s in secs if s.get("status") == "complete")
        # The sections that finish without a model call are excluded BY NAME, never by count. The first Part C run
        # recorded none, so the run must be "failed" (the worker settles "partial" when some section completed).
        check(f"C1 the sections finishing without a model call are exactly {sorted(EXPECTED_NO_MODEL)}",
              drafted_without_model == sorted(EXPECTED_NO_MODEL), drafted_without_model)
        # Every other section is "failed" (its draft was refused) or "skipped" (the plan skipped it before any draft:
        # a CPS-only section or a conditional section with no document); none "complete" and none left running.
        check("C1 the run is " + ("failed" if not EXPECTED_NO_MODEL else "partial") + ", with every other section "
              "failed or skipped by the plan",
              bool(failed) and run.get("status") == ("failed" if not EXPECTED_NO_MODEL else "partial")
              and all(s.get("status") in ("failed", "skipped") for s in secs
                      if s.get("section_code") not in EXPECTED_NO_MODEL),
              f"{run.get('status')} {[(s.get('section_code'), s.get('status')) for s in secs][:12]}")
        errs = {s.get("section_code"): s.get("error") or "" for s in failed}
        check("C1 every failed section job's error names CAM_LLM_EGRESS_ALLOWED_HOSTS and the refused host",
              errs and all("CAM_LLM_EGRESS_ALLOWED_HOSTS" in e and canary.url_host in e for e in errs.values()),
              {k: v[:200] for k, v in list(errs.items())[:4]})
        check("C1 ... and never the URL's path, query or port", errs and all(
            "/private/route" not in e and "tenant=" not in e and f":{canary.port}" not in e for e in errs.values()),
              {k: v[:200] for k, v in list(errs.items())[:4]})
        check("C1 no section carries drafted_offline true (a refused provider never falls back to the mock)",
              not any((s.get("cps") or {}).get("drafted_offline") is True for s in secs),
              [s.get("section_code") for s in secs if (s.get("cps") or {}).get("drafted_offline")])
        check("C1 the canary (the unlisted host) received nothing", canary.count() == 0, canary.hits[:3])
        check("C1 the deal's figures of record are unchanged", H.figures_of_record(suite.s, refc) == fc0, "")
    finally:
        c1.stop()

    print("\n-- 5. C2 (positive control): the same host, listed, is called --")
    if memo.get("status") == "DRAFTING":
        suite.call("decision", "POST", f"/api/aicam/applications/{refc}/memos/{memo['id']}/cancel", {}, actor=REQUESTER)
    c2 = M.Module({"CAM_LLM_PROVIDER": "openai", "CAM_GENAI_BASE_URL": base_url, "CAM_GENAI_API_KEY": "unused-placeholder",
                   "CAM_LLM_EGRESS_ALLOWED_HOSTS": f"localhost,127.0.0.1,::1,{canary.url_host}"}, "c2")
    made.append(c2)
    try:
        c2.start()
        suite.switch.point("127.0.0.1", c2.ports["CAM_GATEWAY_PORT"])
        st, m = suite.request_memo(refc)
        got = M.wait(lambda: canary.count() > 0, 300, 2)
        check("C2 with the host listed the canary receives at least one model request (C1's zero came from the check)",
              st == 200 and got, f"{st} {m} hits {canary.count()}")
        if st == 200 and (m or {}).get("id"):
            suite.call("decision", "POST", f"/api/aicam/applications/{refc}/memos/{m['id']}/cancel", {}, actor=REQUESTER)
    finally:
        c2.stop()


def main():
    print("== e2e_aicam_model_lane: the AI CAM model lane (U4 lane f) ==")
    section0()
    stub = AiCamStub().start()
    switch = M.Switch()
    canary = H.Canary()
    stack = H.Stack(["counterparty", "origination", "risk", "decision", "portfolio", "limit", "workflow"], {},
                    "aicam-model-lane", per_service_env={"decision": {"AICAM_SERVICE_URL": switch.base}})
    try:
        stack.start()
        print(f"private stack up (decision :{stack.ports['decision']}, switch {switch.base}, stub {stub.base}, "
              f"canary {canary.base})", flush=True)
        suite = Suite(stack, stub, switch)
        part_b(suite)
        stub.stop()
        part_c(suite, canary)
    except (SystemExit, M.ModuleBootError, RuntimeError) as e:
        R.failed += 1
        print(f"  FAIL  {type(e).__name__}: {e}")
    finally:
        stack.stop()
        stub.stop()
        switch.stop()
        canary.stop()
    print(f"\n== e2e_aicam_model_lane: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
