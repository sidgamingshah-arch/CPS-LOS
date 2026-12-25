#!/usr/bin/env python3
"""
AI safety at the one model boundary (Theme C1-C3), stack-free.

Four parts; none starts a service, and the only ports touched are the OS-assigned ones the Java check binds
for its in-process providers (on 127.0.0.1 and on a second loopback address that is NOT on the allow-list):

  1. DEPLOYED, not just built. Every service jar embeds a helix-common carrying the safety classes
     (PromptFence, PromptSafety, LlmSafety, LlmEgressPolicy, Abstention) — the `clean` footgun.
  2. ONE BOUNDARY. No service builds its own model client (HttpLlmClient / GovernedLlmClient are constructed
     only inside helix-common llm/), so every model call passes the fence, the egress check and the answer
     screen; every LLM call site is listed in the inventory below with what it fences, and the sites that put
     a DOCUMENT's text into a prompt fence it with PromptFence.document (the rest are covered by the outer
     <case_data> fence GovernedLlmClient applies to every user prompt).
  3. THE BOUNDARY ITSELF. scripts/llm_cassette/AiSafetySelfCheck.java against the helix-common EMBEDDED in
     origination-service.jar: the fence tag rule, the governed request, the signal scan (and no false hit on
     ordinary credit text), withheld / flagged / abstained answers, number grounding, the egress allow-list
     (boot, master, pending, outage, channel, redirect) and the ledger outcome of each path.
  4. THE OCR BOUNDARY is the same policy: origination's TextExtractionService checks the OCR channel before it
     posts a document's bytes (static check).

Run:  python3 scripts/e2e_ai_safety_boundary.py      (needs the jars: mvn -DskipTests clean package)
Env:  none. It never touches the shared stack.
"""
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PASS, FAIL = 0, 0
SERVICES = ["config-service", "counterparty-service", "origination-service", "risk-service", "decision-service",
            "portfolio-service", "copilot-service", "limit-service", "workflow-service"]
CLASSES = ["PromptFence", "PromptSafety", "LlmSafety", "LlmEgressPolicy", "Abstention", "PromptSafetyViews", "InjectionLexicon"]

# Every request capability built in a service, by file, and how its untrusted text reaches the model.
# "document": the call site fences a document's / a person's free text with PromptFence.document (and plain
# lines with PromptFence.plain); "facts": the prompt is Helix's own assembled facts plus short entered values,
# covered by the outer <case_data> fence (and plain() where a name is entered by a person or a feed).
INVENTORY = {
    "origination-service/src/main/java/com/helix/origination/service/DocIntelligenceService.java":
        ("document", ["doc-extract", "language-normalise", "translation", "doc-checks"]),
    "origination-service/src/main/java/com/helix/origination/service/CollateralIntelligenceService.java":
        ("document", ["collateral-extract", "collateral-monitor"]),
    "origination-service/src/main/java/com/helix/origination/reports/ReportIntelligenceService.java":
        ("document", ["report-extract"]),
    "origination-service/src/main/java/com/helix/origination/service/CrossLingualService.java":
        ("document", ["doc-translation"]),
    "decision-service/src/main/java/com/helix/decision/service/DealDocumentQaService.java": ("document", ["document-qa"]),
    "origination-service/src/main/java/com/helix/origination/service/OriginationService.java":
        ("plain", ["doc-classify", "spreading-extract"]),
    "origination-service/src/main/java/com/helix/origination/service/BankingAsrService.java":
        ("facts", ["banking-asr-summary"]),
    "decision-service/src/main/java/com/helix/decision/service/CovenantIntelligenceService.java":
        ("document", ["covenant-extract", "covenant-certificate"]),
    "decision-service/src/main/java/com/helix/decision/service/CadDocAiService.java":
        ("document", ["CAP"]),
    "decision-service/src/main/java/com/helix/decision/service/DocGenService.java":
        ("document", ["docgen-clause"]),
    "decision-service/src/main/java/com/helix/decision/service/CommentaryService.java":
        ("plain", ["commentary"]),
    "decision-service/src/main/java/com/helix/decision/service/CreditProposalService.java": ("facts", ["proposal-draft"]),
    "decision-service/src/main/java/com/helix/decision/service/AnnexureService.java": ("facts", ["annexure"]),
    "decision-service/src/main/java/com/helix/decision/service/ClientPlanningTemplateService.java": ("facts", ["cpt-draft"]),
    "decision-service/src/main/java/com/helix/decision/service/GroupInsightsService.java": ("facts", ["group-insights"]),
    "decision-service/src/main/java/com/helix/decision/service/RationaleSynthesisService.java": ("facts", ["COMMENTARY"]),
    "decision-service/src/main/java/com/helix/decision/service/PolicyAnswerService.java": ("document", ["policy-answer"]),
    "decision-service/src/main/java/com/helix/decision/service/DecisionMemoryAnswerService.java":
        ("document", ["decision-memory-answer"]),
    "decision-service/src/main/java/com/helix/decision/service/CompanyIntelService.java": ("document", ["company-intel"]),
    "counterparty-service/src/main/java/com/helix/counterparty/service/ScreeningService.java":
        ("plain", ["screening-rationale"]),
    "counterparty-service/src/main/java/com/helix/counterparty/service/GroupIdentificationService.java":
        ("plain", ["group-identification"]),
    "counterparty-service/src/main/java/com/helix/counterparty/service/UboService.java": ("facts", ["ubo-narrative"]),
    "risk-service/src/main/java/com/helix/risk/service/AdvisoryRiskService.java": ("facts", ["rag-narrative", "macro-narrative"]),
    "risk-service/src/main/java/com/helix/risk/service/PricingOptimiser.java": ("facts", ["pricing-narrative"]),
    "risk-service/src/main/java/com/helix/risk/service/RatingExplainService.java": ("facts", ["rating-explain"]),
    "risk-service/src/main/java/com/helix/risk/service/RiskNoteService.java": ("facts", ["risk-note"]),
    "portfolio-service/src/main/java/com/helix/portfolio/service/EwsService.java": ("facts", ["ews-narrative"]),
    "copilot-service/src/main/java/com/helix/copilot/service/CopilotService.java": ("facts", ["copilot"]),
}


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
        return z.read(names[0]) if names else None


def deployed():
    print("\n-- 1. every service jar embeds a helix-common that carries the AI-safety classes --")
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


def one_boundary():
    print("\n-- 2. one boundary: no service builds its own model client; every call site is inventoried --")
    builders = []
    sites = {}
    for svc_dir in sorted(ROOT.glob("*-service/src/main/java")):
        for f in svc_dir.rglob("*.java"):
            src = f.read_text(errors="ignore")
            rel = str(f.relative_to(ROOT))
            if re.search(r"new\s+(HttpLlmClient|GovernedLlmClient|CassetteLlmClient)\s*\(", src):
                builders.append(rel)
            n = len(re.findall(r"LlmRequest\.of\(|new\s+LlmRequest\(", src))
            if n:
                sites[rel] = n
    check("no service constructs HttpLlmClient / GovernedLlmClient / CassetteLlmClient (the bean is the only client)",
          not builders, str(builders))
    unlisted = sorted(set(sites) - set(INVENTORY))
    check(f"every file that builds an LlmRequest ({len(sites)} files, {sum(sites.values())} sites) is in the inventory",
          not unlisted, "add to INVENTORY with how it fences its untrusted text: " + ", ".join(unlisted))
    stale = sorted(set(INVENTORY) - set(sites))
    check("the inventory names no file that no longer builds an LlmRequest", not stale, str(stale))
    for rel, (how, caps) in sorted(INVENTORY.items()):
        p = ROOT / rel
        if not p.exists():
            continue
        src = p.read_text(errors="ignore")
        missing_caps = [c for c in caps if c not in src]
        check(f"{Path(rel).name}: names its capabilities {caps}", not missing_caps, str(missing_caps))
        if how == "document":
            check(f"{Path(rel).name}: fences document text with PromptFence.document", "PromptFence.document(" in src)
        elif how == "plain":
            check(f"{Path(rel).name}: entered values pass through PromptFence.plain", "PromptFence.plain(" in src)
    gov = (ROOT / "helix-common/src/main/java/com/helix/common/llm/GovernedLlmClient.java").read_text()
    check("GovernedLlmClient sends PromptFence.govern(request) — the outer fence + standing rules on EVERY call",
          "complete(PromptFence.govern(request))" in gov)
    check("GovernedLlmClient checks the egress allow-list before it dispatches", "egress.check(LlmEgressPolicy.Channel.LLM" in gov)
    check("GovernedLlmClient screens every answer (PromptSafety.assess) and withholds an unsafe one",
          "PromptSafety.assess(" in gov and "LlmResult.withheld(" in gov)
    # U1 lane d: AI CAM's narrative is drafted by the module, not through a request built here, so it is not in INVENTORY
    # (its rule is about request sites); its import is screened with the same PromptSafety.assess instead.
    dsvc = ROOT / "decision-service/src/main/java/com/helix/decision/service"
    guard = (dsvc / "NarrativeGuardrails.java").read_text()
    memo = (dsvc / "AiCamMemoService.java").read_text()
    check("AI CAM import: every imported section and every held-section rewrite is screened with PromptSafety.assess",
          "PromptSafety.assess(" in guard and memo.count("NarrativeGuardrails.screen(") >= 2
          and memo.count("NarrativeGuardrails.holds(") >= 2, str(memo.count("NarrativeGuardrails.screen(")))
    check("AI CAM import: the documents it screens against are fenced with PromptFence.document",
          "PromptFence.document(" in guard)


def ocr_boundary():
    print("\n-- 4. the OCR boundary is the same allow-list --")
    src = (ROOT / "origination-service/src/main/java/com/helix/origination/service/TextExtractionService.java").read_text()
    i_check = src.find("LlmEgressPolicy.Channel.OCR")
    # The OCR client (ENG-03: built through HelixRestClients, per-read transport, no redirects, no proxy).
    i_post = src.find('HelixRestClients.named("origination.ocr-http")')
    if i_post >= 0 and ".post()" not in src[i_post:i_post + 400]:
        i_post = -1
    check("TextExtractionService checks the OCR channel BEFORE it posts the bytes",
          0 < i_check < i_post, f"check at {i_check}, post at {i_post}")
    check("a refused OCR call is audited OCR_EGRESS_REFUSED", "OCR_EGRESS_REFUSED" in src)


def alt_loopback():
    """A second loopback address to bind the 'unlisted host' provider on (127.0.0.2 on Linux)."""
    try:
        s = socket.socket()
        s.bind(("127.0.0.2", 0))
        s.close()
        return "127.0.0.2"
    except OSError:
        return None


def selfcheck():
    print("\n-- 3. the boundary: AiSafetySelfCheck against the helix-common embedded in origination-service.jar --")
    jar = ROOT / "origination-service" / "target" / "origination-service.jar"
    if not jar.exists():
        check("origination-service.jar built", False, "mvn -DskipTests clean package")
        return
    alt = alt_loopback()
    if alt is None:
        check("a second loopback address (127.0.0.2) is bindable for the unlisted-host provider", False,
              "this host has only 127.0.0.1 on loopback")
        return
    libs = Path(tempfile.mkdtemp(prefix="helix-ai-safety-libs-"))
    try:
        with zipfile.ZipFile(jar) as z:
            for n in z.namelist():
                if n.startswith("BOOT-INF/lib/") and n.endswith(".jar"):
                    (libs / Path(n).name).write_bytes(z.read(n))
        src = ROOT / "scripts" / "llm_cassette" / "AiSafetySelfCheck.java"
        fixture = ROOT / "scripts" / "fixtures" / "adversarial-pack" / "obfuscation.json"
        i18n = ROOT / "config-service" / "src" / "main" / "resources" / "i18n"
        proc = subprocess.run(["java", "-cp", str(libs / "*"), str(src), alt, str(fixture), str(i18n)], capture_output=True, text=True,
                              timeout=300, cwd=str(ROOT))
        out = proc.stdout
        for line in out.splitlines():
            if line.startswith("  PASS  ") or line.startswith("  FAIL  ") or line.startswith("--"):
                print("  " + line if line.startswith("  ") else line)
        passed = len(re.findall(r"^  PASS  ", out, re.M))
        failed = len(re.findall(r"^  FAIL  ", out, re.M))
        check(f"AiSafetySelfCheck ran to completion ({passed} passed, {failed} failed)",
              proc.returncode == 0 and failed == 0 and passed >= 556, f"exit {proc.returncode}\n{proc.stderr[-2000:]}")
    finally:
        shutil.rmtree(libs, ignore_errors=True)


def main():
    print("== e2e_ai_safety_boundary: the one model boundary's fence, egress allow-list and answer screen ==")
    deployed()
    one_boundary()
    selfcheck()
    ocr_boundary()
    print(f"\n== e2e_ai_safety_boundary: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
