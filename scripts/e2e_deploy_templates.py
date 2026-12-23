#!/usr/bin/env python3
"""
Theme S F2: the AWS reference passes its own lint, and the lint catches every criterion it claims to.

Stack-free (nothing is booted, nothing touches AWS). It runs `scripts/check_deploy_templates.py` on the shipped tree
(0 findings, every check id listed), then `--selftest` (one planted failure per criterion in a temporary copy, each
reported as exactly that criterion, the reviews' extra plants, and the shapes the lint must accept with no finding),
and checks the catalogue and the documented criteria agree on the ids.
"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LINT = os.path.join(ROOT, "scripts", "check_deploy_templates.py")
passed = failed = 0


def check(cond, what):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {what}")
    else:
        failed += 1
        print(f"  FAIL  {what}")


def run(*args):
    p = subprocess.run([sys.executable, LINT, *args], cwd=ROOT, capture_output=True, text=True, timeout=600)
    return p.returncode, p.stdout + p.stderr


print("== 1. The shipped tree")
code, out = run("--json")
check(code == 0, f"the lint exits 0 on the shipped tree (exit {code})")
doc = json.loads(out)
check(doc["findings"] == [], f"no findings ({len(doc['findings'])})")
for f in doc["findings"][:10]:
    print(f"        {f}")
ids = doc["checks"]
for fam in ("C", "N", "E", "D", "S", "P", "R", "L"):
    check(any(i.startswith(fam) for i in ids), f"the lint has {fam} checks")
code, out = run()
check(code == 0 and re.search(r"check_deploy_templates: %d checks, 0 findings" % len(ids), out) is not None,
      "the plain report states the count and zero findings")

print("== 2. The documented criteria are the checks")
page = open(os.path.join(ROOT, "docs", "DEPLOYMENT-AWS.md"), encoding="utf-8").read()
rows = set(re.findall(r"^\|\s*([A-Z]\d+)\s*\|", page, re.M))
check(rows == set(ids), f"every row of docs/DEPLOYMENT-AWS.md is a check and back ({sorted(rows ^ set(ids))})")

print("== 3. The catalogue")
cat = json.load(open(os.path.join(ROOT, "deploy", "aws", "services.json"), encoding="utf-8"))
check(cat.get("contract") == "helix.deploy.services/1", "contract helix.deploy.services/1")
svcs = cat["services"]
check(len(svcs) == 14, f"fourteen entries ({len(svcs)})")
check(all(v["desiredCount"] == 1 for v in svcs.values() if v["kind"] == "MODULE"), "every module runs one task")
check(all(v["desiredCount"] >= 2 for v in svcs.values() if v["kind"] != "MODULE"), "every other entry runs two or more")
check(all(v["environment"].get("HELIX_DMS_S3_CREDENTIALS") == "task-role" for v in svcs.values() if v["kind"] == "JAVA"),
      "every Java service reads S3 with the task role")
check(svcs["gateway-service"]["environment"].get("HELIX_AUTH_MODE") == "ENFORCED", "the gateway is ENFORCED")

print("== 4. The self-test: one planted failure per criterion")
code, out = run("--selftest")
m = re.search(r"selftest: (\d+) passed, (\d+) failed", out)
check(code == 0 and m is not None and m.group(2) == "0", f"the self-test exits 0 ({m.group(0) if m else out[-400:]})")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import check_deploy_templates as L  # noqa: E402
check(m is not None and int(m.group(1)) == len(ids) + 1 + len(L.EXTRA_PLANTS) + len(L.ACCEPTED_PLANTS),
      f"it planted every check id, the reviews' extra plants ({len(L.EXTRA_PLANTS)}), the accepted shapes "
      f"({len(L.ACCEPTED_PLANTS)}) and the clean copy")
for cid, what, _ in L.EXTRA_PLANTS:
    check(f"PASS  plant {cid} ({what}) fails exactly {cid}" in out, f"extra plant: {what} -> exactly {cid}")
for what, _ in L.ACCEPTED_PLANTS:
    check(f"PASS  accepted ({what}): no finding" in out, f"accepted shape: {what} -> no finding")
for cid in ids:
    check(re.search(r"PASS  plant %s fails exactly %s\b" % (cid, cid), out) is not None, f"plant {cid} -> exactly {cid}")

print(f"e2e_deploy_templates: {passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
