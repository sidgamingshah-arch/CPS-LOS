#!/usr/bin/env python3
"""
U5 lane b: the Kubernetes reference chart passes its own lint, the lint catches every criterion it claims to, and the
AWS lint is unchanged by it.

Stack-free (nothing is booted, nothing is rendered, no cluster is touched). Sections:
  1. the shipped chart passes `check_deploy_templates.py --k8s` (0 findings, the count stated);
  2. the --json ids, docs/DEPLOYMENT-K8S.md's rows and the module's K_CHECK_IDS agree;
  3. `--k8s --selftest` passes, with every plant, extra plant and accepted shape counted;
  4. catalogue facts, recomputed here from the files (not by calling the lint);
  5. independent text reads of the chart's templates;
  6. the AWS lint unchanged, and never importing the k8s module;
  7. the supply-chain guard passes and its self-test carries the chart cases;
  8. the ISO control map and its checker.
An exception anywhere is a failure (aborted = FAIL).
"""
import json
import os
import re
import subprocess
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
LINT = os.path.join(SCRIPTS, "check_deploy_templates.py")
CHART = os.path.join(ROOT, "deploy", "k8s", "helix")
passed = failed = 0


def check(cond, what):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {what}")
    else:
        failed += 1
        print(f"  FAIL  {what}")


def run(script, *args):
    p = subprocess.run([sys.executable, script, *args], cwd=ROOT, capture_output=True, text=True, timeout=900)
    return p.returncode, p.stdout + p.stderr


def text(*parts):
    return open(os.path.join(*parts), encoding="utf-8").read()


def main():
    sys.path.insert(0, SCRIPTS)
    import _deploy_k8s_lint as k8s

    print("== 1. The shipped chart passes")
    code, out = run(LINT, "--k8s")
    ids = list(k8s.K_CHECK_IDS)
    check(code == 0, f"--k8s exits 0 on the shipped chart (exit {code})")
    check(f"check_deploy_templates --k8s: {len(ids)} checks, 0 findings" in out,
          f"the report states {len(ids)} checks and 0 findings")
    for ln in out.splitlines()[:10]:
        if not ln.startswith("check_deploy_templates"):
            print(f"        {ln}")

    print("== 2. The ids, both ways")
    code, out = run(LINT, "--k8s", "--json")
    doc = json.loads(out)
    check(doc["checks"] == ids, "the --json ids are the module's K_CHECK_IDS, in order")
    check(doc["findings"] == [], f"--json reports no finding ({len(doc['findings'])})")
    page = text(ROOT, "docs", "DEPLOYMENT-K8S.md")
    rows = re.findall(r"^\|\s*(K[A-Z]\d+)\s*\|", page, re.M)
    check(set(rows) == set(ids), f"every row of docs/DEPLOYMENT-K8S.md is a check and back ({sorted(set(rows) ^ set(ids))})")
    check(len(rows) == len(set(rows)), "no id has two rows")
    check(len(ids) == 33, f"33 criteria ({len(ids)})")

    print("== 3. The self-test")
    code, out = run(LINT, "--k8s", "--selftest")
    want = len(ids) + 1 + len(k8s.EXTRA_PLANTS) + len(k8s.ACCEPTED_PLANTS)
    check(code == 0, f"--k8s --selftest exits 0 (exit {code})")
    check(f"check_deploy_templates --k8s selftest: {want} passed, 0 failed" in out,
          f"{want} self-test cases passed (ids + the clean copy + extras + accepted shapes)")
    for cid in ids:
        check(f"PASS  plant {cid} fails exactly {cid}" in out, f"the plant for {cid} reports exactly {cid}")
    if code:
        print("\n".join("        " + ln for ln in out.splitlines() if "FAIL" in ln))

    print("== 4. Catalogue facts, recomputed")
    cat = json.loads(text(CHART, "files", "services.json"))
    aws = json.loads(text(ROOT, "deploy", "aws", "services.json"))
    svcs, asv = cat["services"], aws["services"]
    check(cat.get("contract") == "helix.deploy.k8s-services/1", "contract helix.deploy.k8s-services/1")
    check(len(svcs) == 14, f"fourteen entries ({len(svcs)})")
    check(all(v["desiredCount"] == 1 for v in svcs.values() if v["kind"] == "MODULE"), "every module: one replica")
    check(all(v["desiredCount"] >= 2 for v in svcs.values() if v["kind"] != "MODULE"), "every other entry: two or more")
    check(all((v.get("environment") or {}).get("SERVER_FORWARD_HEADERS_STRATEGY") == "NONE"
              for v in svcs.values() if v["kind"] in ("JAVA", "GATEWAY")),
          "every JAVA / GATEWAY entry sets SERVER_FORWARD_HEADERS_STRATEGY=NONE")
    gw = [v for v in svcs.values() if v["kind"] == "GATEWAY"]
    check(len(gw) == 1 and gw[0]["environment"].get("HELIX_AUTH_MODE") == "ENFORCED", "one gateway, ENFORCED")
    java = [v for v in svcs.values() if v["kind"] == "JAVA"]
    check(len(java) == 9 and all(v["environment"].get("HELIX_DMS_S3_CREDENTIALS") == "static"
                                 and {"HELIX_DMS_S3_ACCESS_KEY", "HELIX_DMS_S3_SECRET_KEY"} <= set(v["secrets"])
                                 for v in java), "nine JAVA entries, S3 static with both key secrets")
    # the brief's closed table of platform differences, pinned here (not read from the lint)
    pinned = {"HELIX_DMS_S3_CREDENTIALS": "static", "HELIX_DMS_S3_ENDPOINT": "{object_store_endpoint}",
              "HELIX_DMS_S3_BUCKET": "{object_store_bucket}", "HELIX_DMS_S3_REGION": "{object_store_region}",
              "HELIX_DMS_S3_PATH_STYLE": "{object_store_path_style}",
              "HELIX_DB_URL": "jdbc:postgresql://{db_host}:5432/helix?sslmode=require",
              "HELIX_GATEWAY_TRUSTED_PROXIES": "{ingress_proxy_cidrs}",
              "HELIX_ALLOWED_ORIGINS": "https://{ui_hostname}",
              "CAM_CPS_TRUSTED_CLIENTS": "127.0.0.1/32,::1/128,{pod_cidrs}"}
    check(set(k8s.DIFF_TABLE) == set(pinned), f"the lint's difference table is exactly the brief's nine names "
                                              f"({sorted(set(k8s.DIFF_TABLE) ^ set(pinned))})")
    bad = sorted(f"{k}.{n}" for k, v in svcs.items() for n, x in (v.get("environment") or {}).items()
                 if n in pinned and x != pinned[n])
    check(not bad, f"every entry carrying a difference-table name has the pinned Kubernetes value ({bad})")
    s3 = {"HELIX_DMS_S3_ACCESS_KEY", "HELIX_DMS_S3_SECRET_KEY"}
    bad = sorted(k for k in svcs if k in asv and (
        sorted(svcs[k].get("secrets") or []) != sorted((asv[k].get("secrets") or [])
                                                       + (sorted(s3) if svcs[k]["kind"] == "JAVA" else []))))
    check(not bad, f"each entry's secrets are the AWS entry's, plus the two S3 keys on JAVA ({bad})")
    diff = set(pinned)
    same = all(set(svcs[k]["environment"]) == set(asv[k]["environment"])
               and all(svcs[k]["environment"][n] == asv[k]["environment"][n]
                       for n in svcs[k]["environment"] if n not in diff)
               and all(svcs[k].get(f) == asv[k].get(f) for f in ("kind", "port", "health", "desiredCount", "cpu",
                                                                 "memory", "poolSize", "calls", "callers"))
               for k in svcs) and set(svcs) == set(asv)
    check(same, "parity with deploy/aws/services.json outside the difference table")
    floor = sum((v["desiredCount"] + 1) * (v["poolSize"] + 1) for v in java)
    check(f"**{floor}** connections" in page, f"the doc states the connection floor {floor}")

    print("== 5. Independent text reads of the chart")
    tdir = os.path.join(CHART, "templates")
    dep, mod = text(tdir, "deployment.yaml"), text(tdir, "deployment-module.yaml")
    for name, t in (("deployment.yaml", dep), ("deployment-module.yaml", mod)):
        check("      enableServiceLinks: false\n" in t, f"{name}: enableServiceLinks: false")
        check("      automountServiceAccountToken: false\n" in t, f"{name}: automountServiceAccountToken: false")
    helpers = text(tdir, "_helpers.tpl")
    probes = re.search(r'define "helix\.probes".*?\{\{- end -\}\}', helpers, re.S)
    check(probes is not None and probes.group(0).count("- name: Host\n        value: localhost") == 3,
          "helix.probes carries Host: localhost on each of its three probes")
    allowed = svcs["autoscoring"]["environment"]["CPS_AUTOSCORING_ALLOWED_HOSTS"].split(",")
    check("localhost" in allowed, "localhost is in the catalogue's CPS_AUTOSCORING_ALLOWED_HOSTS")
    every = "".join(text(tdir, f) for f in sorted(os.listdir(tdir)))
    whole = "".join(text(d, f) for d, _, fs in sorted(os.walk(CHART)) for f in sorted(fs))
    for bad in ("kind: Secret", "hostNetwork", "NodePort", "LoadBalancer", "0.0.0.0/0", "::/0"):
        check(bad not in whole, f"no {bad!r} anywhere in the chart (templates, values, schema, catalogue, Chart.yaml)")
    schema = json.loads(text(CHART, "values.schema.json"))
    ann = schema["properties"]["ingress"]["properties"]["annotations"]
    check(ann.get("propertyNames") == {"not": {"pattern": "[Ss][Nn][Ii][Pp][Pp][Ee][Tt]"}},
          "the schema refuses every annotation key containing 'snippet' (any case)")
    check(schema["definitions"]["labelMap"].get("minProperties") == 1, "the schema refuses an empty selector")
    images = re.findall(r"^\s*image:\s*(.*)$", every, re.M)
    check(len(images) == 2 and all(i == '{{ include "helix.image" (dict "name" $name "Values" $.Values) | quote }}'
                                   for i in images), f"every image: is the helix.image include ({len(images)})")
    check("  replicas: 1\n" in mod and "    type: Recreate\n" in mod, "the module template: replicas: 1 and Recreate")
    check(json.loads(text(CHART, "values.yaml"))["images"] == {}, "values.yaml ships no image")

    print("== 6. AWS unchanged")
    aws_ids = json.loads(run(LINT, "--json")[1])["checks"]
    code, out = run(LINT)
    check(code == 0 and f"check_deploy_templates: {len(aws_ids)} checks, 0 findings" in out,
          f"the AWS lint exits 0 and states {len(aws_ids)} checks, 0 findings")
    aws_rows = set(re.findall(r"^\|\s*([A-Z]\d+)\s*\|", text(ROOT, "docs", "DEPLOYMENT-AWS.md"), re.M))
    check(set(aws_ids) == aws_rows, "the AWS --json checks are DEPLOYMENT-AWS.md's rows")
    check(not any(i.startswith("K") for i in aws_ids), "no K id in the AWS run")
    probe = ("import io, contextlib, sys; sys.path.insert(0, %r); import check_deploy_templates as c\n"
             "for argv in ([], ['--json']):\n"
             "    with contextlib.redirect_stdout(io.StringIO()): r = c.main(argv)\n"
             "    assert r == 0, argv\n"
             "print('K8S_IMPORTED' if '_deploy_k8s_lint' in sys.modules else 'K8S_NOT_IMPORTED')\n") % SCRIPTS
    p = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True, timeout=600)
    check(p.returncode == 0 and "K8S_NOT_IMPORTED" in p.stdout,
          f"main([]) and main(['--json']) never import _deploy_k8s_lint ({p.stdout.strip() or p.stderr[-200:]})")

    print("== 7. The supply chain")
    code, out = run(os.path.join(SCRIPTS, "check_pinned_supply_chain.py"))
    check(code == 0, f"check_pinned_supply_chain passes (exit {code})")
    code, out = run(os.path.join(SCRIPTS, "check_pinned_supply_chain.py"), "--selftest")
    check(code == 0 and "selftest: OK" in out, "its self-test passes")
    check(len(re.findall(r"PASS  chart, ", out)) >= 4, "its self-test carries the chart cases")

    print("== 8. The ISO control map")
    iso = os.path.join(SCRIPTS, "check_iso_controls.py")
    if not os.path.isfile(iso):
        print("  NOTE  scripts/check_iso_controls.py is not shipped: section not counted")
        return
    code, out = run(iso)
    check(code == 0, f"check_iso_controls passes (exit {code})")
    code, out = run(iso, "--selftest")
    check(code == 0, f"its self-test passes (exit {code})")
    m = text(ROOT, "docs", "ISO-CONTROLS.md")
    a = re.findall(r"^\|\s*(?:5|6|7|8)\.\d+\s*\|", m, re.M)
    b = re.findall(r"^\|\s*A\.\d+(?:\.\d+)+\s*\|", m, re.M)
    check(len(a) == 93, f"93 ISO/IEC 27001 Annex A rows ({len(a)})")
    check(len(b) == 38, f"38 ISO/IEC 42001 Annex A rows ({len(b)})")


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        failed += 1
        print("  FAIL  the suite aborted")
    print(f"\ne2e_deploy_k8s: {passed} passed, {failed} failed")
    sys.exit(0 if failed == 0 else 1)
