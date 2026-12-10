#!/usr/bin/env python3
"""
Recorded-provider lane — the client's own check, with no stack (KNOWN-DEFECTS D5,
docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md §5).

Three parts, none of which starts a service or touches a port outside the OS-assigned one the Java
check binds for its in-process provider:

  1. DEPLOYED, not just built. Every service jar under <svc>/target must embed a helix-common that
     carries the cassette classes. CLAUDE.md's footgun: a helix-common-only change built without
     `clean` leaves every service on the OLD library while the build reports success.
  2. THE PREFIX LIST IS GOVERNED. Every `"<PFX>-" +` reference generator in the services must be in
     PromptNormaliser.PREFIXES, or a replay misses on a reference the normaliser does not know (§5.4).
  3. THE CLIENT ITSELF. scripts/llm_cassette/LlmCassetteSelfCheck.java runs against the helix-common
     EMBEDDED in origination-service.jar (so it tests what is deployed): the normaliser and its keys,
     record through a real HttpLlmClient into a cassette that never holds the key, replay with no
     provider (AI-shaped result, `recorded:` model, provider=recorded ledger row), a miss (fail-soft,
     _misses.jsonl), an ambiguous key refused, the SHAPE tier, the fence, and the LLM_CONFIG overlay pin.

  4. THE LANE RUNNER. scripts/llm_cassette/lane_runner_check.py drives _llm_lane.py and
     run_regression.py --lane against an in-process fake gateway: refusals, ledger verdict, misses.

Run:  python3 scripts/e2e_llm_cassette.py      (needs the jars: mvn -DskipTests clean package)
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PASS, FAIL = 0, 0
SERVICES = ["config-service", "counterparty-service", "origination-service", "risk-service", "decision-service",
            "portfolio-service", "copilot-service", "limit-service", "workflow-service"]
CLASSES = ["CassetteLlmClient", "RecordingLlmClient", "CassetteStore", "PromptNormaliser", "LlmEffectiveController"]


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def embedded_common(jar):
    with zipfile.ZipFile(jar) as z:
        names = [n for n in z.namelist() if re.match(r"BOOT-INF/lib/helix-common-[^/]*\.jar$", n)]
        if not names:
            return None
        return z.read(names[0])


def deployed():
    print("\n-- 1. every service jar embeds a helix-common that carries the cassette classes --")
    for svc in SERVICES:
        jar = ROOT / svc / "target" / f"{svc}.jar"
        if not jar.exists():
            check(f"{svc}: jar built", False, f"missing {jar} (mvn -DskipTests clean package)")
            continue
        blob = embedded_common(jar)
        if blob is None:
            check(f"{svc}: embeds helix-common", False, "no BOOT-INF/lib/helix-common-*.jar")
            continue
        tmp = tempfile.NamedTemporaryFile(suffix=".jar", delete=False)
        tmp.write(blob)
        tmp.close()
        try:
            with zipfile.ZipFile(tmp.name) as hc:
                have = set(hc.namelist())
            missing = [c for c in CLASSES if f"com/helix/common/llm/{c}.class" not in have]
            check(f"{svc}: embedded helix-common carries {', '.join(CLASSES)}", not missing,
                  f"missing {missing}: rebuild with `mvn -DskipTests clean package`")
        finally:
            os.unlink(tmp.name)


def prefixes():
    print("\n-- 2. PromptNormaliser.PREFIXES covers every \"<PFX>-\" + reference generator --")
    src = (ROOT / "helix-common/src/main/java/com/helix/common/llm/PromptNormaliser.java").read_text()
    m = re.search(r"PREFIXES\s*=\s*List\.of\((.*?)\);", src, re.S)
    governed = set(re.findall(r'"([A-Z0-9]+)"', m.group(1))) if m else set()
    check("the governed list parses", len(governed) >= 25, f"{len(governed)} prefixes")
    found = {}
    gen = re.compile(r'"([A-Z][A-Z0-9]{1,6})-"\s*\+')
    for svc_dir in sorted(ROOT.glob("*/src/main/java")):
        if svc_dir.parts[len(ROOT.parts)] == "modules":
            continue
        for f in svc_dir.rglob("*.java"):
            for pfx in gen.findall(f.read_text(errors="ignore")):
                found.setdefault(pfx, f.name)
    check("the generator scan found the known generators (HLX, CP, FAC, GRP)",
          {"HLX", "CP", "FAC", "GRP"} <= set(found), sorted(found))
    missing = sorted(p for p in found if p not in governed)
    check(f"every one of the {len(found)} generator prefixes is governed by the normaliser", not missing,
          "add to PromptNormaliser.PREFIXES (and bump VERSION): " + ", ".join(f"{p} ({found[p]})" for p in missing))


SECRET_RX = re.compile(r"(Authorization|Bearer\s+\S{8,}|x-api-key|api-key\s*[:=]|sk-[A-Za-z0-9_-]{16,}|"
                       r"test-key-never-logged|https?://[^\s\"]*(openai|anthropic|azure)[^\s\"]*)", re.I)


def committed_sets():
    print("\n-- 2b. committed cassette sets hold prompts and answers only --")
    files = sorted((ROOT / "cassettes").rglob("*.json")) if (ROOT / "cassettes").exists() else []
    if not files:
        print("   (no committed cassette set)")
        return
    leaks = [(str(f.relative_to(ROOT)), m.group(0)[:24]) for f in files
             for m in [SECRET_RX.search(f.read_text(errors="ignore"))] if m]
    check(f"no committed cassette ({len(files)} file(s)) holds a key, an auth header or a provider endpoint",
          not leaks, str(leaks[:5]))


def selfcheck():
    print("\n-- 3. the client: LlmCassetteSelfCheck against the helix-common embedded in origination-service.jar --")
    jar = ROOT / "origination-service" / "target" / "origination-service.jar"
    if not jar.exists():
        check("origination-service.jar built", False, "mvn -DskipTests clean package")
        return
    libs = Path(tempfile.mkdtemp(prefix="helix-cassette-libs-"))
    try:
        with zipfile.ZipFile(jar) as z:
            for n in z.namelist():
                if n.startswith("BOOT-INF/lib/") and n.endswith(".jar"):
                    (libs / Path(n).name).write_bytes(z.read(n))
        src = ROOT / "scripts" / "llm_cassette" / "LlmCassetteSelfCheck.java"
        committed = [str(p) for p in sorted((ROOT / "cassettes").glob("*/*")) if p.is_dir() and any(p.glob("*.json"))]
        print(f"   committed cassette sets verified too: {[os.path.relpath(c, ROOT) for c in committed] or 'none'}")
        proc = subprocess.run(["java", "-cp", str(libs / "*"), str(src), *committed], capture_output=True, text=True,
                              timeout=300, cwd=str(ROOT))
        out = proc.stdout
        for line in out.splitlines():
            if line.startswith("  PASS  ") or line.startswith("  FAIL  ") or line.startswith("--"):
                print("  " + line if line.startswith("  ") else line)
        passed = len(re.findall(r"^  PASS  ", out, re.M))
        failed = len(re.findall(r"^  FAIL  ", out, re.M))
        check(f"LlmCassetteSelfCheck ran to completion ({passed} passed, {failed} failed)",
              proc.returncode == 0 and failed == 0 and passed >= 40,
              f"exit {proc.returncode}\n{proc.stderr[-2000:]}")
    finally:
        shutil.rmtree(libs, ignore_errors=True)


def lane_runner():
    print("\n-- 4. the lane RUNNER's guards (probe-and-refuse, ledger verdict) against a fake gateway --")
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "llm_cassette" / "lane_runner_check.py"), str(ROOT)],
                          capture_output=True, text=True, timeout=120, cwd=str(ROOT))
    for line in proc.stdout.splitlines():
        if line.startswith("  PASS  ") or line.startswith("  FAIL  "):
            print("  " + line)
    passed = len(re.findall(r"^  PASS  ", proc.stdout, re.M))
    failed = len(re.findall(r"^  FAIL  ", proc.stdout, re.M))
    check(f"lane_runner_check ran to completion ({passed} passed, {failed} failed)",
          proc.returncode == 0 and failed == 0 and passed >= 12, f"exit {proc.returncode}\n{proc.stderr[-1500:]}")


def main():
    print("== e2e_llm_cassette: the recorded-provider lane's client, stack-free ==")
    deployed()
    prefixes()
    committed_sets()
    selfcheck()
    lane_runner()
    print(f"\n== e2e_llm_cassette: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
