#!/usr/bin/env python3
"""
The masters catalogue check (U1e): every master type a config-service seeder writes, and every type a bank authors
with no seed, has an entry in the Master Data screen's catalogue (frontend/src/pages/Masters.tsx). A type missing from
the catalogue is reachable only by a deep link, so an administrator cannot find it.

STATIC, no stack, seconds. What it reads:
  - every `seedShipped(` / `seedIfAbsent(` / `seedActive(` call under config-service/src/main/java (MasterDataService,
    the engine that declares them, excepted). The master type is the call's first argument, resolved as:
      * a string literal;
      * a constant (`TYPE`, `Cls.NAME`, `a.b.Cls.NAME`): a `static final String NAME = "..."` in the same file or in
        Cls.java anywhere under the repository's Java sources;
      * a parameter of the enclosing method (a seeding helper such as `seed(String type, ...)`): every call of that
        helper in the same file, resolved the same way (recursively).
    An argument that cannot be resolved is a FAILURE naming the file and line: the check never guesses.
  - AUTHORED_ONLY: types a bank authors with no seed (each with its reason).
  - the keys of the `TYPES` catalogue in Masters.tsx (`{ key: "X"` or `{ key: CONST` resolved in the page or the module
    it imports from).
  - EXCLUDED: types deliberately kept out of the catalogue, each with its reason.

Exit 0 when every required type is in the catalogue; 1 when one is missing or a seed call is unresolved (each named);
2 when an input file is missing.

Run:  python3 scripts/check_masters_catalogue.py [--root <repo>] [--list]
      python3 scripts/check_masters_catalogue.py --selftest
"""
import argparse
import os
import re
import shutil
import sys
import tempfile

# Types a bank authors with no shipped seed: they must still be in the catalogue so they can be found.
AUTHORED_ONLY = {
    "INDUSTRY_OUTLOOK": "sector notes a bank authors with their source and date (IndustryOutlookNotes, U3 c): none ships, so "
                        "with none in force the industry view reads NOT_STATED",
    "FILING_ENDPOINT": "the charge filing endpoint (FilingEndpointPolicy, U4 a): no filing endpoint ships; a bank authors and "
                       "approves each registry's endpoint",
    "CHARGE_FILING_RULE": "the charge filing deadline rule (ChargeFilingRulePolicy, U4 a): no filing rule ships; a bank "
                          "authors each registry's deadline rule",
    "DASHBOARD_DEFINITION": "the shared dashboards (DashboardDefinitionPolicy, U5 e): none ships; a bank authors every one",
    "AICAM_SECTION_MAP": "the AI CAM section-map override (AiCamSectionMap): code defaults ship; a bank authors the override",
    "ESIGN_PROVIDER": "the e-sign provider registry (U4 lane b): none ships; a bank approves its own provider, maker-checker",
    "CHARGE_SCHEDULE": "the per-facility charges schedule (ChargeSchedulePolicy, U2 e): no schedule ships, so with none in "
                       "force the charges read lists no line; a bank authors every schedule",
}

# Types kept out of the catalogue on purpose.
EXCLUDED = {
    "AUTO_DECISION_CONTROL": "written only through decision-service /api/auto-decision/control (the generic master "
                             "submit / approve of it is 400); the catalogue would offer an editor that is always refused",
    "AUTO_DECISION_SUSPENSION": "absorbed by AUTO_DECISION_CONTROL and refused by the master engine",
}

# The engine's seed methods, and DecisioningSeeder.Sink (EligibilitySeeds writes through `sink.seed(...)`).
SEED_CALL = re.compile(r"\b(seedShipped|seedIfAbsent|seedActive|(?<=\bsink\.)seed)\s*\(")
ENGINE_FILES = {"MasterDataService.java"}  # declares the seed methods; its overloads delegate to each other
CONST = re.compile(r"\bstatic\s+final\s+String\s+(\w+)\s*=\s*\"([^\"]*)\"\s*;")
# A constant defined as another constant: `static final String A = Other.B;`
CONST_ALIAS = re.compile(r"\bstatic\s+final\s+String\s+(\w+)\s*=\s*((?:\w+\.)*[A-Z]\w*\.[A-Z_][A-Z0-9_]*)\s*;")
NOT_A_TYPE = {"return", "new", "else", "throw", "case", "yield"}
METHOD = re.compile(r"(?m)^[ \t]*(?:(?:public|private|protected|static|final|synchronized|abstract)\s+)*"
                    r"(?:<[^>\n]*>\s+)?[\w.?]+(?:<[^>\n]*>)?(?:\[\])*\s+(\w+)\s*\(")
KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "new", "else", "try", "synchronized"}


_TOKENS = re.compile(r'//[^\n]*|/\*.*?\*/|"""(?:.|\n)*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)


def strip_comments(src):
    """Blank out comments and keep string literals and offsets (so line numbers stay true)."""
    def blank(m):
        t = m.group(0)
        if t.startswith("//") or t.startswith("/*"):
            return "".join(ch if ch == "\n" else " " for ch in t)
        return t
    return _TOKENS.sub(blank, src)


def args_at(src, open_paren):
    """The top-level argument texts of the call whose '(' is at open_paren."""
    depth, cur, args, i = 0, [], [], open_paren + 1
    while i < len(src):
        c = src[i]
        if c == '"':
            j = i + 1
            while j < len(src) and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            cur.append(src[i:j + 1])
            i = j + 1
            continue
        if c in "([{<" and not (c == "<" and depth == 0 and False):
            if c != "<":
                depth += 1
        elif c in ")]}":
            if depth == 0:
                args.append("".join(cur).strip())
                return args
            depth -= 1
        elif c == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    return args


def split_top(txt):
    """Split a parameter list on its top-level commas (generic arguments keep theirs)."""
    out, cur, depth = [], [], 0
    for c in txt:
        if c in "<([":
            depth += 1
        elif c in ">)]":
            depth -= 1
        if c == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    if "".join(cur).strip():
        out.append("".join(cur))
    return out


class JavaIndex:
    """Constants by class name, over every Java source under the repository."""

    def __init__(self, root):
        self.by_class, self.aliases = {}, {}
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in ("node_modules", "target", ".git", "frontend", "data", "modules")]
            for f in files:
                if f.endswith(".java"):
                    p = os.path.join(base, f)
                    try:
                        raw = open(p, encoding="utf-8").read()
                    except OSError:
                        continue
                    if "static final String" not in raw:
                        continue
                    src = strip_comments(raw)
                    consts = dict(CONST.findall(src))
                    if consts:
                        self.by_class.setdefault(f[:-5], {}).update(consts)
                    aliases = dict(CONST_ALIAS.findall(src))
                    if aliases:
                        self.aliases.setdefault(f[:-5], {}).update(aliases)

    def const(self, cls, name, depth=0):
        v = self.by_class.get(cls, {}).get(name)
        if v is not None or depth > 4:
            return v
        target = self.aliases.get(cls, {}).get(name)
        if not target:
            return None
        parts = target.split(".")
        return self.const(parts[-2], parts[-1], depth + 1)


class SeedFile:
    def __init__(self, path, rel):
        self.path, self.rel = path, rel
        self.src = strip_comments(open(path, encoding="utf-8").read())
        self.cls = os.path.basename(path)[:-5]
        self.consts = dict(CONST.findall(self.src))
        self.methods = []  # (start offset, name, [param names])
        for m in METHOD.finditer(self.src):
            name = m.group(1)
            if name in KEYWORDS:
                continue
            params_txt, close = self._balanced(m.end() - 1)
            if close is None:
                continue
            rest = self.src[close + 1:close + 200]
            if not re.match(r"\s*(?:throws\s+[\w.,\s]+?)?\{", rest):
                continue  # a call or a declaration without a body, not a method definition
            params = [p.split()[-1] for p in (x.strip() for x in split_top(params_txt)) if p]
            self.methods.append((m.start(), name, params))

    def _balanced(self, open_paren):
        depth = 0
        for i in range(open_paren, min(len(self.src), open_paren + 2000)):
            c = self.src[i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    return self.src[open_paren + 1:i], i
        return None, None

    def line(self, offset):
        return self.src.count("\n", 0, offset) + 1

    def enclosing(self, offset):
        best = None
        for start, name, params in self.methods:
            if start <= offset:
                best = (start, name, params)
        return best

    def is_declaration(self, name_start):
        """True when the identifier at name_start is preceded by a type, as in `void seed(`."""
        before = self.src[self.src.rfind("\n", 0, name_start) + 1:name_start]
        m = re.search(r"([\w>\]?]+)\s+$", before)
        return bool(m) and m.group(1) not in NOT_A_TYPE

    def local_assignment(self, name, offset):
        """The expression last assigned to local `name` inside the method enclosing offset, or None."""
        enc = self.enclosing(offset)
        start = enc[0] if enc else 0
        body = self.src[start:offset]
        found = None
        for m in re.finditer(r"\b(?:final\s+)?(?:String|var)\s+" + re.escape(name) + r"\s*=\s*([^;]+);", body):
            found = m.group(1)
        return found

    def calls_of(self, method):
        """Offsets of '(' of every call of `method` in this file that is not its declaration."""
        decl = {start for start, name, _ in self.methods if name == method}
        out = []
        for m in re.finditer(r"\b" + re.escape(method) + r"\s*\(", self.src):
            line_start = self.src.rfind("\n", 0, m.start()) + 1
            if any(line_start <= d <= m.start() for d in decl):
                continue
            prev = self.src[max(0, m.start() - 1)]
            if prev == ".":
                continue  # another object's method of the same name
            if self.is_declaration(m.start()):
                continue  # an abstract / interface declaration (no body), not a call
            out.append(m.end() - 1)
        return out


def resolve(expr, sf, offset, index, depth=0):
    """[(type, None)] or [(None, reason)] for one first-argument expression."""
    if depth > 6:
        return [(None, "helper chain too deep")]
    e = expr.strip()
    e = re.sub(r"\.toUpperCase\([^)]*\)$", "", e).strip()
    m = re.fullmatch(r'"([A-Za-z0-9_]+)"', e)
    if m:
        return [(m.group(1).upper(), None)]
    m = re.fullmatch(r"(?:[\w]+\.)*([A-Z]\w*)\.([A-Z_][A-Z0-9_]*)", e)
    if m:
        v = index.const(m.group(1), m.group(2))
        return [(v.upper(), None)] if v else [(None, f"constant {e} not found")]
    m = re.fullmatch(r"[A-Za-z_]\w*", e)
    if m:
        if e in sf.consts:
            return [(sf.consts[e].upper(), None)]
        enc = sf.enclosing(offset)
        if enc and e in enc[2]:
            idx = enc[2].index(e)
            out = []
            calls = sf.calls_of(enc[1])
            if not calls:
                return [(None, f"{e} is a parameter of {enc[1]}(), which is never called in this file")]
            for p in calls:
                a = args_at(sf.src, p)
                if len(a) <= idx:
                    out.append((None, f"a call of {enc[1]}() has no argument {idx + 1}"))
                    continue
                out.extend(resolve(a[idx], sf, p, index, depth + 1))
            return out
        local = sf.local_assignment(e, offset)
        if local is not None:
            return resolve(local, sf, offset, index, depth + 1)
        return [(None, f"{e} is neither a constant, a parameter nor a local of the enclosing method")]
    return [(None, f"expression {e!r} is not a literal, a constant or a helper parameter")]


def seeded_types(root):
    base = os.path.join(root, "config-service", "src", "main", "java")
    if not os.path.isdir(base):
        raise FileNotFoundError(base)
    index = JavaIndex(root)
    types, unresolved = {}, []
    for d, _dirs, files in os.walk(base):
        for f in sorted(files):
            if not f.endswith(".java") or f in ENGINE_FILES:
                continue
            path = os.path.join(d, f)
            sf = SeedFile(path, os.path.relpath(path, root))
            for m in SEED_CALL.finditer(sf.src):
                line_start = sf.src.rfind("\n", 0, m.start()) + 1
                if any(line_start <= s <= m.start() for s, n, _ in sf.methods if n == m.group(1)):
                    continue  # a declaration
                if sf.src[max(0, m.start() - 1)] != "." and any(n == m.group(1) for _s, n, _p in sf.methods):
                    continue  # this file's own helper of that name: its body's engine call is the one resolved
                a = args_at(sf.src, m.end() - 1)
                if not a:
                    continue
                for t, why in resolve(a[0], sf, m.start(), index):
                    where = f"{sf.rel}:{sf.line(m.start())}"
                    if t:
                        types.setdefault(t, where)
                    else:
                        unresolved.append(f"{where}: {why}")
    return types, unresolved


def catalogue_keys(root):
    page = os.path.join(root, "frontend", "src", "pages", "Masters.tsx")
    src = open(page, encoding="utf-8").read()
    start = src.find("const TYPES")
    if start < 0:
        raise ValueError("Masters.tsx has no `const TYPES` catalogue")
    end = src.find("\n];", start)
    # A commented-out entry is not on the screen: strip // and /* */ comments (string literals kept) before reading keys.
    body = strip_comments(src[start:end if end > 0 else len(src)])
    keys = set(re.findall(r'\{\s*key:\s*"([A-Z0-9_]+)"', body))
    for ident in re.findall(r"\{\s*key:\s*([A-Z_][A-Z0-9_]*)\s*,", body):
        val = None
        for f in [page] + [os.path.join(os.path.dirname(page), m + ".tsx")
                           for m in re.findall(r'from\s+"\./([\w-]+)"', src)]:
            if os.path.exists(f):
                mm = re.search(r"\bconst\s+" + ident + r'\s*=\s*"([A-Z0-9_]+)"', open(f, encoding="utf-8").read())
                if mm:
                    val = mm.group(1)
                    break
        if val is None:
            raise ValueError(f"catalogue key {ident} does not resolve to a string constant")
        keys.add(val)
    return keys


def check(root, list_only=False, out=print):
    try:
        seeded, unresolved = seeded_types(root)
        keys = catalogue_keys(root)
    except (FileNotFoundError, OSError, ValueError) as e:
        out(f"check_masters_catalogue: cannot read an input: {e}")
        return 2
    required = dict(seeded)
    for t, why in AUTHORED_ONLY.items():
        required.setdefault(t, f"authored only: {why}")
    if list_only:
        for t in sorted(required):
            out(f"{t:34} {'catalogue' if t in keys else 'MISSING' if t not in EXCLUDED else 'excluded'}  {required[t]}")
    missing = sorted(t for t in required if t not in keys and t not in EXCLUDED)
    stale_exclusions = sorted(t for t in EXCLUDED if t in keys)
    ok = True
    for u in unresolved:
        out(f"  UNRESOLVED seed call {u}")
        ok = False
    for t in missing:
        out(f"  MISSING   {t} (seeded at {required[t]}) has no entry in frontend/src/pages/Masters.tsx's catalogue")
        ok = False
    for t in stale_exclusions:
        out(f"  EXCLUDED  {t} is in the catalogue although it is excluded ({EXCLUDED[t]})")
        ok = False
    out(f"check_masters_catalogue: {len(seeded)} seeded type(s), {len(AUTHORED_ONLY)} authored-only, "
        f"{len(EXCLUDED)} excluded, {len(keys)} catalogue entries; "
        + ("OK" if ok else f"{len(missing)} missing, {len(unresolved)} unresolved, {len(stale_exclusions)} wrongly listed"))
    return 0 if ok else 1


# ---------------------------------------------------------------- selftest

FIX_SEEDER = '''package x;
public class FixSeeder {
    static final String OWN = "OWN_CONSTANT_TYPE";
    void run() {
        masters.seedShipped("LITERAL_TYPE", "K", null, p);
        masters.seedIfAbsent(OWN, "K", null, p);
        masters.seedIfAbsent(Policy.TYPE, "K", null, p);
        masters.seedIfAbsent(com.x.Policy.OTHER, "K", null, p);
        seed("HELPER_TYPE", "K", p);
        reason("R1");
        // masters.seedShipped("COMMENTED_OUT", "K", null, p);
        masters.seedShipped("EXCLUDED_ONE", "K", null, p);
    }
    private void seed(String type, String key, Object p) {
        masters.seedIfAbsent(type, key, null, p);
    }
    private void reason(String code) {
        seed(Policy.REASON, code, p);
    }
    void locals() {
        String dm = Policy.ALIAS;
        masters.seedShipped(dm, "K", null, p);
        sink.seed("SINK_TYPE", "K", null, p);
    }
    interface Sink {
        void seed(String type, String key, String j, Object p);
    }
}
'''
FIX_POLICY = '''package x;
public final class Policy {
    public static final String TYPE = "CLASS_CONSTANT_TYPE";
    public static final String OTHER = "QUALIFIED_CONSTANT_TYPE";
    public static final String REASON = "NESTED_HELPER_TYPE";
    public static final String ALIAS = Other.ALIASED;
}
'''
FIX_OTHER = '''package x;
public final class Other {
    public static final String ALIASED = "ALIASED_LOCAL_TYPE";
}
'''
FIX_KEYED = '''package x;
public class KeyedSeeder {
    private static final String TYPE = "KEYED_HELPER_TYPE";
    void run() {
        seedShipped("default", null, p);
    }
    private void seedShipped(String recordKey, String jurisdiction, Object p) {
        masters.seedShipped(TYPE, recordKey, jurisdiction, p);
    }
}
'''
FIX_ENGINE = '''package x;
public class MasterDataService {
    public Object seedIfAbsent(String masterType, String recordKey, String j, Object p) { return seedIfAbsent(masterType, recordKey, j, p, false); }
}
'''
FIX_EDITOR = 'export const CONST_KEY = "CONST_KEY_TYPE";\n'
ALL_FIXTURE = ["LITERAL_TYPE", "OWN_CONSTANT_TYPE", "CLASS_CONSTANT_TYPE", "QUALIFIED_CONSTANT_TYPE", "HELPER_TYPE",
               "NESTED_HELPER_TYPE", "ALIASED_LOCAL_TYPE", "SINK_TYPE", "KEYED_HELPER_TYPE"]


def _write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def _fixture(keys, extra_seeder="", tsx_extra=""):
    root = tempfile.mkdtemp(prefix="masters-catalogue-selftest-")
    j = "config-service/src/main/java/x/"
    _write(root, j + "FixSeeder.java", FIX_SEEDER.replace("    void run() {", "    void run() {\n" + extra_seeder))
    _write(root, "helix-common/src/main/java/x/Policy.java", FIX_POLICY)
    _write(root, "helix-common/src/main/java/x/Other.java", FIX_OTHER)
    _write(root, j + "KeyedSeeder.java", FIX_KEYED)
    _write(root, j + "MasterDataService.java", FIX_ENGINE)
    _write(root, "frontend/src/pages/Editor.tsx", FIX_EDITOR)
    entries = "\n".join(f'  {{ key: "{k}", label: "x", family: "f" }},' for k in keys)
    _write(root, "frontend/src/pages/Masters.tsx",
           'import { CONST_KEY } from "./Editor";\nconst TYPES: MasterType[] = [\n'
           + entries + '\n  { key: CONST_KEY, label: "c", family: "f" },\n' + tsx_extra + '];\n')
    return root


def selftest():
    global AUTHORED_ONLY, EXCLUDED
    saved = (AUTHORED_ONLY, EXCLUDED)
    AUTHORED_ONLY = {"AUTHORED_TYPE": "fixture"}
    EXCLUDED = {"EXCLUDED_ONE": "fixture"}
    results = []

    def run(name, keys, want_code, want_text=None, extra="", tsx_extra=""):
        root = _fixture(keys, extra, tsx_extra)
        lines = []
        try:
            code = check(root, out=lines.append)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        text = "\n".join(lines)
        ok = code == want_code and (want_text is None or all(w in text for w in want_text))
        results.append(ok)
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"  (exit {code})\n{text}"))

    try:
        full = ALL_FIXTURE + ["AUTHORED_TYPE"]
        run("every seeded, constant, helper and authored-only type catalogued: exit 0", full, 0)
        run("a literal seed missing from the catalogue fails, naming it", [k for k in full if k != "LITERAL_TYPE"], 1,
            ["MISSING   LITERAL_TYPE"])
        run("a constant in the same file is resolved", [k for k in full if k != "OWN_CONSTANT_TYPE"], 1,
            ["MISSING   OWN_CONSTANT_TYPE"])
        run("a constant of another class (Cls.NAME) is resolved", [k for k in full if k != "CLASS_CONSTANT_TYPE"], 1,
            ["MISSING   CLASS_CONSTANT_TYPE"])
        run("a fully qualified constant is resolved", [k for k in full if k != "QUALIFIED_CONSTANT_TYPE"], 1,
            ["MISSING   QUALIFIED_CONSTANT_TYPE"])
        run("a helper's parameter resolves to its callers' literal", [k for k in full if k != "HELPER_TYPE"], 1,
            ["MISSING   HELPER_TYPE"])
        run("a helper called by another helper resolves through both", [k for k in full if k != "NESTED_HELPER_TYPE"], 1,
            ["MISSING   NESTED_HELPER_TYPE"])
        run("a local variable holding a constant aliased to another class's constant is resolved",
            [k for k in full if k != "ALIASED_LOCAL_TYPE"], 1, ["MISSING   ALIASED_LOCAL_TYPE"])
        run("a seed through DecisioningSeeder.Sink is read; the Sink declaration is not a call",
            [k for k in full if k != "SINK_TYPE"], 1, ["MISSING   SINK_TYPE"])
        run("a file's own seed helper taking the record key is not read as a type (no DEFAULT)",
            [k for k in full if k != "KEYED_HELPER_TYPE"], 1, ["MISSING   KEYED_HELPER_TYPE"])
        run("an authored-only type missing from the catalogue fails", ALL_FIXTURE, 1, ["MISSING   AUTHORED_TYPE"])
        run("a commented-out seed call is not a seed", full, 0)
        run("a commented-out catalogue entry is not in the catalogue", [k for k in full if k != "LITERAL_TYPE"], 1,
            ["MISSING   LITERAL_TYPE"], tsx_extra='  // { key: "LITERAL_TYPE", label: "x", family: "f" },\n'
                                                  '  /* { key: "LITERAL_TYPE", label: "y", family: "f" }, */\n')
        run("an excluded type listed in the catalogue fails", full + ["EXCLUDED_ONE"], 1, ["EXCLUDED  EXCLUDED_ONE"])
        run("an unresolvable first argument fails, naming the file and line", full, 1,
            ["UNRESOLVED seed call config-service/src/main/java/x/FixSeeder.java"],
            extra='        masters.seedIfAbsent(computeType(), "K", null, p);\n')
        run("a constant that exists nowhere fails", full, 1, ["constant Missing.NOPE not found"],
            extra='        masters.seedIfAbsent(Missing.NOPE, "K", null, p);\n')
        root = _fixture(full)
        os.remove(os.path.join(root, "frontend/src/pages/Masters.tsx"))
        lines = []
        code = check(root, out=lines.append)
        shutil.rmtree(root, ignore_errors=True)
        ok = code == 2
        results.append(ok)
        print(f"  {'PASS' if ok else 'FAIL'}  a missing catalogue file exits 2")
    finally:
        AUTHORED_ONLY, EXCLUDED = saved
    passed = sum(results)
    print(f"check_masters_catalogue selftest: {passed} / {len(results)} passed")
    return 0 if passed == len(results) else 1


def main():
    ap = argparse.ArgumentParser(description="Every seeded and authored-only master type is in the Masters catalogue.")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--list", action="store_true", help="list every required type and where it is")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    return check(a.root, list_only=a.list)


if __name__ == "__main__":
    sys.exit(main())
