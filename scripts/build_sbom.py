#!/usr/bin/env python3
"""
Software and AI bills of materials (G2) into sbom/:

  sbom/helix-maven.cdx.json      CycloneDX 1.5 for the Maven reactor — `mvn org.cyclonedx:cyclonedx-maven-plugin:
                                 makeAggregateBom` (the plugin is managed in the root pom, never bound to a phase).
                                 Offline first (-o); with --online one online attempt resolves the plugin.
  sbom/helix-frontend.cdx.json   CycloneDX 1.5 for the frontend, built here from frontend/package-lock.json (offline,
                                 no npm call): every installed package with its version, purl, integrity hash and
                                 whether it is a dev dependency.
  sbom/helix-ai-bom.json         the AI-BOM (scripts/ai_bom.py): model labels, capabilities, prompt sites, cassettes.

  python3 scripts/build_sbom.py [--online] [--skip-maven]
"""
import argparse
import base64
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_bom  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "sbom")


def frontend_bom(lock_path=None):
    lock_path = lock_path or os.path.join(ROOT, "frontend", "package-lock.json")
    lock = json.load(open(lock_path, encoding="utf-8"))
    pkgs = lock.get("packages") or {}
    root = pkgs.get("") or {}
    comps = []
    for path, p in sorted(pkgs.items()):
        if not path:
            continue
        name = p.get("name") or path.split("node_modules/")[-1]
        ver = p.get("version")
        if not ver:
            continue
        purl_name = name.replace("@", "%40", 1) if name.startswith("@") else name
        c = {"type": "library", "bom-ref": f"pkg:npm/{purl_name}@{ver}", "name": name, "version": ver,
             "purl": f"pkg:npm/{purl_name}@{ver}", "scope": "optional" if p.get("dev") else "required"}
        if p.get("license"):
            c["licenses"] = [{"license": {"id": p["license"]}}] if isinstance(p["license"], str) else []
        integ = p.get("integrity")
        if integ and "-" in integ:
            alg, b64 = integ.split("-", 1)
            try:
                c["hashes"] = [{"alg": {"sha512": "SHA-512", "sha384": "SHA-384", "sha256": "SHA-256", "sha1": "SHA-1"}
                                .get(alg, alg.upper()), "content": base64.b64decode(b64).hex()}]
            except ValueError:
                pass
        if p.get("resolved"):
            c["externalReferences"] = [{"type": "distribution", "url": p["resolved"]}]
        comps.append(c)
    comps.extend(font_components())
    return {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
            "metadata": {"component": {"type": "application", "name": root.get("name") or lock.get("name"),
                                       "version": root.get("version") or lock.get("version")},
                         "tools": [{"name": "scripts/build_sbom.py", "version": "1"}],
                         "properties": [{"name": "source", "value": "frontend/package-lock.json"}]},
            "components": comps}


FONTS_MANIFEST = os.path.join(ROOT, "frontend", "src", "assets", "fonts", "fonts-manifest.json")


def font_components(manifest_path=None):
    """Theme O week 4: every bundled font file is a CycloneDX `file` component, from fonts-manifest.json (the list
    airgap_check FONTS already verifies): its name, its sha256, its licence by name, its source, and a version only
    where the manifest states one (NOT STATED is left out, never guessed). A font is not an npm package, so it has no
    purl."""
    path = manifest_path or FONTS_MANIFEST
    if not os.path.exists(path):
        return []
    m = json.load(open(path, encoding="utf-8"))
    out = []
    for f in sorted(m.get("files") or [], key=lambda x: x.get("file") or ""):
        name = f.get("file")
        if not name:
            continue
        c = {"type": "file", "bom-ref": f"file:frontend/src/assets/fonts/{name}", "name": name}
        ver = f.get("version")
        if ver and ver != "NOT STATED":
            c["version"] = ver
        if f.get("sha256"):
            c["hashes"] = [{"alg": "SHA-256", "content": f["sha256"]}]
        if f.get("licence"):
            c["licenses"] = [{"license": {"name": f["licence"]}}]
        if f.get("source"):
            c["externalReferences"] = [{"type": "website", "url": f["source"]}]
        props = [{"name": k, "value": str(f[k])} for k in ("family", "weight", "style", "subset", "licenceFile")
                 if f.get(k) is not None]
        if props:
            c["properties"] = props
        out.append(c)
    return out


def maven_bom(online):
    mvn = shutil.which("mvn") or os.path.join(ROOT, "mvnw")
    cmd = [mvn, "-q", "-DskipTests", "org.cyclonedx:cyclonedx-maven-plugin:2.9.1:makeAggregateBom"]
    r = subprocess.run(cmd + ["-o"], cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0 and online:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    src = os.path.join(ROOT, "target", "helix-maven.cdx.json")
    if r.returncode != 0 or not os.path.exists(src):
        return False, (r.stdout + r.stderr)[-1500:]
    shutil.copyfile(src, os.path.join(OUT, "helix-maven.cdx.json"))
    return True, None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--online", action="store_true", help="allow one online attempt to resolve the CycloneDX plugin")
    ap.add_argument("--skip-maven", action="store_true")
    a = ap.parse_args(argv)
    os.makedirs(OUT, exist_ok=True)
    fe = frontend_bom()
    json.dump(fe, open(os.path.join(OUT, "helix-frontend.cdx.json"), "w", encoding="utf-8"), indent=1)
    print(f"frontend SBOM: {len(fe['components'])} components -> sbom/helix-frontend.cdx.json")
    ai_bom.main(["--out", os.path.join(OUT, "helix-ai-bom.json")])
    if not a.skip_maven:
        ok, why = maven_bom(a.online)
        if ok:
            n = len(json.load(open(os.path.join(OUT, "helix-maven.cdx.json"))).get("components") or [])
            print(f"Maven SBOM: {n} components -> sbom/helix-maven.cdx.json")
        else:
            print("Maven SBOM NOT generated: the CycloneDX plugin could not run offline (resolve it once with --online, "
                  "or into the offline repository):\n" + (why or ""))
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
