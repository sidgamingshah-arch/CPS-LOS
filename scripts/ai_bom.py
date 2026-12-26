#!/usr/bin/env python3
"""
The AI bill of materials (G2), generated from the repository's own configuration — no stack, no network:

  * models        by LABEL only (config/llm.yml `model-label`, the cassette sets' model labels, the governed LLM_PRICE
                  keys a deployment prices by) — never a provider's model identifier;
  * capabilities  every governed AI capability (helix-common AiCapability: key + what it does) and the human gate, if
                  any, that decides its output (AiHumanGates);
  * prompts       every source file that builds a model prompt, with the capabilities it names and a content hash —
                  a prompt changes only when its file's hash changes (the version of the prompt), plus the
                  PromptNormaliser version and the standing-rules fence;
  * templates     the AI CAM module's shipped memo templates / prompt files (path + hash) when the module is present;
  * cassettes     each committed recorded-provider set: origin, provider kind, recorded-at, normaliser and note, and
                  how many entries it holds (the model identifier a header carries is NOT copied);
  * boundary      the one LLM boundary (GovernedLlmClient) and its egress allow-list default.

  python3 scripts/ai_bom.py                    # JSON to stdout
  python3 scripts/ai_bom.py --out sbom/helix-ai-bom.json
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAP_RX = re.compile(r'^\s*([A-Z_]+)\("([a-z0-9-]+)",\s*\n?\s*"((?:[^"\\]|\\.)*)"', re.M)
GATE_RX = re.compile(r'new Gate\("([a-z0-9-]+)",\s*"([A-Za-z]+)"', re.M)
REQ_RX = re.compile(r'LlmRequest\.of\(\s*(?:"([a-z0-9-]+)"|([A-Z_]+))')
CAPKEY_RX = re.compile(r'capability=([a-z0-9-]+)')
CONST_RX = re.compile(r'static\s+final\s+String\s+([A-Z_]+)\s*=\s*"([a-z0-9-]+)"')


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def read(rel):
    p = os.path.join(ROOT, rel)
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def capabilities():
    src = read("helix-common/src/main/java/com/helix/common/governance/AiCapability.java")
    full = re.sub(r'"\s*\+\s*"', "", src)   # join the "..." + "..." description continuations
    out = []
    for m in CAP_RX.finditer(full):
        out.append({"enum": m.group(1), "key": m.group(2), "description": m.group(3).replace('\\"', '"')})
    gates = {}
    for m in GATE_RX.finditer(read("helix-common/src/main/java/com/helix/common/llm/AiHumanGates.java")):
        gates[m.group(1)] = m.group(2)
    return out, gates


def prompt_sites():
    sites = []
    for svc in sorted(os.listdir(ROOT)):
        base = os.path.join(ROOT, svc, "src", "main", "java")
        if not os.path.isdir(base):
            continue
        for d, _, files in os.walk(base):
            for f in sorted(files):
                if not f.endswith(".java"):
                    continue
                p = os.path.join(d, f)
                txt = open(p, encoding="utf-8", errors="ignore").read()
                if "LlmRequest.of(" not in txt and "new LlmRequest(" not in txt:
                    continue
                consts = dict(CONST_RX.findall(txt))
                named = {a or consts.get(b, "") for a, b in REQ_RX.findall(txt)}
                caps = sorted({c for c in named if re.fullmatch(r"[a-z0-9-]+", c or "")} | set(CAPKEY_RX.findall(txt)))
                sites.append({"file": os.path.relpath(p, ROOT), "capabilities": [c for c in caps if c],
                              "sha256": sha256(p), "fencesDocuments": "PromptFence.document(" in txt})
    return sites


def model_labels():
    labels = []
    llm = read("config/llm.yml")
    m = re.search(r"model-label:\s*\$\{HELIX_LLM_MODEL_LABEL:([^}]*)\}", llm)
    labels.append({"source": "config/llm.yml helix.llm.model-label", "label": (m.group(1).strip() if m else "") or None,
                   "boundBy": "HELIX_LLM_MODEL_LABEL", "note": "the deployment's label for the model it serves; empty = unlabelled"})
    labels.append({"source": "modules/autoscoring (AUTOSCORING_LLM=openai-compatible)", "label": None,
                   "boundBy": "AUTOSCORING_LLM_MODEL_LABEL",
                   "note": "the deployment's label for the internal model the Auto-scoring module's adapter calls; "
                           "OFF as shipped (fixture), so no label is shipped"})
    return labels


def cassettes():
    out = []
    base = os.path.join(ROOT, "cassettes")
    if not os.path.isdir(base):
        return out
    for d, _, files in sorted(os.walk(base)):
        for f in sorted(files):
            if not f.endswith(".json"):
                continue
            p = os.path.join(d, f)
            try:
                c = json.load(open(p, encoding="utf-8"))
            except ValueError:
                continue
            src = c.get("source") or {}
            out.append({"file": os.path.relpath(p, ROOT), "capability": c.get("capability"),
                        "origin": src.get("origin"), "providerKind": src.get("provider"),
                        "modelLabel": src.get("modelLabel") or src.get("model-label"),
                        "recordedAt": src.get("recordedAt"), "normaliser": src.get("normaliser"),
                        "note": src.get("note"), "entries": len(c.get("entries") or []), "sha256": sha256(p)})
    return out


def embedders():
    """Week U5 (lane d): the LOCAL retrieval embedders, by label, with the bundled resource's sha256 and its pin."""
    out = []
    res = "decision-service/src/main/resources/retrieval/concept-lexicon-v1.json"
    path = os.path.join(ROOT, res)
    if os.path.isfile(path):
        try:
            lex = json.load(open(path, encoding="utf-8"))
        except ValueError:
            lex = {}
        out.append({"provider": "bundled", "algorithm": lex.get("algorithm"), "label": lex.get("label"),
                    "dimensions": lex.get("dimensions"), "resource": res, "sha256": sha256(path),
                    "pinnedIn": "ConceptHashEmbedder.LEXICON_SHA256",
                    "learning": "none: deterministic, no weights trained"})
    out.append({"provider": "none", "default": True})
    return out


def aicam_templates():
    out = []
    for rel in ("modules/ai-cam/seed", "modules/ai-cam/src/cam/services/genai/prompts"):
        base = os.path.join(ROOT, rel)
        if not os.path.isdir(base):
            continue
        for d, _, files in os.walk(base):
            for f in sorted(files):
                if f.endswith((".json", ".yaml", ".yml", ".md", ".txt", ".j2", ".jinja")):
                    p = os.path.join(d, f)
                    out.append({"file": os.path.relpath(p, ROOT), "sha256": sha256(p)})
    return sorted(out, key=lambda x: x["file"])


# The Auto-scoring module's prompt files: every prompt its OpenAI-compatible adapter (U5c) is sent, Call B, the page
# index, the extraction calls and the coherence call, each with the version constant the file declares, if any.
AUTOSCORING_PROMPT_FILES = (
    ("modules/autoscoring/assessment/prompts.py", "PROMPT_TEMPLATE_VERSION"),
    ("modules/autoscoring/assessment/page_index.py", "PROMPT_VERSION"),
    ("modules/autoscoring/api/extraction_service.py", None),
    ("modules/autoscoring/adjudication/prompts.py", "PROMPT_TEMPLATE_VERSION"),
    ("modules/autoscoring/financials/extraction.py", "EXTRACTION_PROMPT_VERSION"),
)


def autoscoring_prompts():
    out = []
    for rel, const in AUTOSCORING_PROMPT_FILES:
        p = os.path.join(ROOT, rel)
        if not os.path.isfile(p):
            continue
        version = None
        if const:
            m = re.search(r'^%s\s*=\s*["\']([^"\']+)["\']' % const, read(rel), re.M)
            version = m.group(1) if m else None
        out.append({"file": rel, "sha256": sha256(p), "version": version})
    return out


def build():
    caps, gates = capabilities()
    norm = read("helix-common/src/main/java/com/helix/common/llm/PromptNormaliser.java")
    ver = re.search(r'VERSION\s*=\s*"([^"]+)"', norm)
    egress = read("helix-common/src/main/java/com/helix/common/llm/LlmEgressPolicy.java")
    lb = re.search(r'LOOPBACK_DEFAULT\s*=\s*"([^"]+)"', egress)
    bom = {
        "bomFormat": "Helix-AI-BOM",
        "specVersion": "1",
        "generatedAt": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
        "generatedFrom": "the repository's own configuration (scripts/ai_bom.py); no model identifier is recorded",
        "boundary": {
            "client": "helix-common GovernedLlmClient (the one LLM boundary: fence, egress allow-list, answer screen, ledger)",
            "defaultProvider": "none",
            "egressDefault": lb.group(1) if lb else None,
            "providersSupported": ["none", "openai (OpenAI-compatible base-url, e.g. a local open-weight model server)",
                                   "anthropic", "azure-openai", "recorded (test-only cassette replay)"],
        },
        "models": model_labels(),
        "capabilities": [dict(c, humanGate=gates.get(c["key"])) for c in caps],
        "humanGates": [{"capability": k, "subjectType": v} for k, v in sorted(gates.items())],
        "prompts": {"normaliserVersion": ver.group(1) if ver else None,
                    "standingRules": "helix-common PromptFence.govern (appended to every system prompt)",
                    "sites": prompt_sites()},
        "modulePrompts": autoscoring_prompts(),
        "templates": aicam_templates(),
        "cassettes": cassettes(),
        "embedders": embedders(),
        "learning": "No autonomous learning: no model is trained or fine-tuned by the platform; glossaries, templates "
                    "and thresholds change only through maker-checker masters.",
    }
    return bom


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    bom = build()
    text = json.dumps(bom, indent=1, ensure_ascii=False) + "\n"
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        open(a.out, "w", encoding="utf-8").write(text)
        print(f"AI-BOM: {len(bom['capabilities'])} capabilities, {len(bom['prompts']['sites'])} prompt sites, "
              f"{len(bom['cassettes'])} cassettes -> {a.out}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
