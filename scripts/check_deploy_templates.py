#!/usr/bin/env python3
"""
Offline lint of the AWS reference (Theme S, F2; docs/DEPLOYMENT-AWS.md). Standard library only, no terraform binary.

It reads deploy/aws/services.json (contract helix.deploy.services/1) and every deploy/aws/*.tf with a brace-matching
HCL reader (strings with ${}, heredocs, # // /* */ comments, jsonencode({...})), checks the catalogue against the
stack it describes (scripts/run-all.sh, docker-compose.yml, the gateway's routes, the module Dockerfiles), and checks
every acceptance criterion of docs/DEPLOYMENT-AWS.md against the template:

  C1-C8  the catalogue agrees with the stack, states no secret in its environment and no test-only switch
  N1-N5  network          E1-E6  entry point          D1-D7  data
  S1-S8  services         P1     pins                 R1     residency (no cross-region copy)
  L1     every resource / data type in the tree is one this lint knows
  L2     every criterion id in the document's tables has a check here, and every check id is in the document

A criterion attribute must be a LITERAL in the template: `multi_az = var.x` fails, so an invariant can never be
weakened through a variable.

  python3 scripts/check_deploy_templates.py              # exit 0 clean, 1 with one `file:line: <id> <reason>` each
  python3 scripts/check_deploy_templates.py --selftest   # plants one failure per check id in a temporary copy
  python3 scripts/check_deploy_templates.py --json
"""
import argparse
import json
import math
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHECK_IDS = (["C%d" % i for i in range(1, 9)] + ["N%d" % i for i in range(1, 6)] + ["E%d" % i for i in range(1, 7)]
             + ["D%d" % i for i in range(1, 8)] + ["S%d" % i for i in range(1, 9)] + ["P1", "R1", "L1", "L2"])

PLACEHOLDERS = {"{region}", "{dms_bucket}", "{db_endpoint}", "{ui_hostname}", "{api_hostname}", "{alb_subnet_cidrs}",
                "{private_subnet_cidrs}"}
SAMPLE = {"{region}": "lint-region-1", "{dms_bucket}": "helix-dms-lint", "{db_endpoint}": "helix-db.lint.rds.internal",
          "{ui_hostname}": "helix.bank.internal", "{api_hostname}": "api.helix.bank.internal",
          "{alb_subnet_cidrs}": "10.40.240.0/24,10.40.241.0/24",
          "{private_subnet_cidrs}": "10.40.0.0/20,10.40.16.0/20"}
SECRET_SHAPE = re.compile(r"PASSWORD|SECRET|TOKEN|KEY|CREDENTIAL")
SECRET_SHAPE_ALLOWED = {"HELIX_DMS_S3_KEY_PREFIX": "a path prefix, not a key",
                        "HELIX_DMS_S3_CREDENTIALS": "the credential SOURCE (static | task-role), not a credential"}
S5_TEST_SWITCHES = ["HELIX_LLM_CASSETTE_ENABLED", "HELIX_ORIGINATION_STATUS_PATCH_MODE",
                    "HELIX_AUTO_DECISION_CONTROL_TEST_FAULT_ENABLED", "HELIX_SHARIA_OPINION_TEST_PAUSE_ENABLED",
                    "HELIX_AUTH_ALLOW_DEV_SECRET", "HELIX_ALLOW_DEV_KEY"]
TLS_POLICIES = {"ELBSecurityPolicy-TLS13-1-2-2021-06", "ELBSecurityPolicy-TLS13-1-2-Res-2021-06",
                "ELBSecurityPolicy-TLS13-1-3-2021-06", "ELBSecurityPolicy-TLS-1-2-2017-01",
                "ELBSecurityPolicy-TLS-1-2-Ext-2018-06", "ELBSecurityPolicy-FS-1-2-Res-2020-10"}
REQUIRED_INTERFACE_ENDPOINTS = {"ecr.api", "ecr.dkr", "logs", "secretsmanager", "kms", "ecs", "ecs-agent",
                                "ecs-telemetry"}
ECS_START_PERIOD_CAP = 300
MODULE_GUARD_WAIT = 180
KNOWN_RESOURCES = {
    "aws_vpc", "aws_subnet", "aws_route_table", "aws_route_table_association", "aws_vpc_endpoint",
    "aws_security_group", "aws_vpc_security_group_ingress_rule", "aws_vpc_security_group_egress_rule",
    "aws_kms_key", "aws_kms_alias", "aws_cloudwatch_log_group", "aws_ecr_repository", "aws_db_subnet_group",
    "aws_db_parameter_group", "aws_db_instance", "aws_s3_bucket", "aws_s3_bucket_ownership_controls",
    "aws_s3_bucket_versioning", "aws_s3_bucket_server_side_encryption_configuration",
    "aws_s3_bucket_public_access_block", "aws_s3_bucket_policy", "aws_efs_file_system", "aws_efs_backup_policy",
    "aws_efs_mount_target", "aws_efs_access_point", "aws_efs_file_system_policy", "aws_lb", "aws_lb_target_group",
    "aws_lb_listener", "aws_lb_listener_rule", "aws_wafv2_web_acl", "aws_wafv2_web_acl_association",
    "aws_wafv2_web_acl_logging_configuration", "aws_iam_role", "aws_iam_role_policy",
    "aws_service_discovery_http_namespace", "aws_ecs_cluster", "aws_ecs_task_definition", "aws_ecs_service"}
KNOWN_DATA = {"aws_caller_identity", "aws_partition", "aws_iam_policy_document"}
# Types the lint knows only to REFUSE (D4, S3, S8, N2, R1 report them; L1 does not report them a second time).
REFUSED_TYPES = {"aws_s3_bucket_lifecycle_configuration", "aws_secretsmanager_secret_version", "aws_ssm_parameter",
                 "aws_iam_policy", "aws_iam_role_policy_attachment", "aws_iam_policy_attachment", "aws_iam_user"}
R1_TYPES = {"aws_s3_bucket_replication_configuration", "aws_db_instance_automated_backups_replication",
            "aws_efs_replication_configuration", "aws_ecr_replication_configuration", "aws_rds_global_cluster",
            "aws_dynamodb_global_table", "aws_kms_replica_key"}
N2_TYPES = {"aws_internet_gateway", "aws_nat_gateway", "aws_eip", "aws_egress_only_internet_gateway", "aws_route"}


# ============================================================ the HCL reader

class HclError(Exception):
    pass


class Attr:
    def __init__(self, name, expr, line, file):
        self.name, self.expr, self.line, self.file = name, expr, line, file


class Block:
    def __init__(self, btype, labels, line, file):
        self.type, self.labels, self.line, self.file = btype, labels, line, file
        self.attrs = {}
        self.blocks = []

    def children(self, btype):
        return [b for b in self.blocks if b.type == btype]

    def walk(self):
        yield self
        for b in self.blocks:
            yield from b.walk()


class Scanner:
    def __init__(self, text, file):
        self.t, self.i, self.file = text, 0, file

    def line(self, i=None):
        return self.t.count("\n", 0, self.i if i is None else i) + 1

    def err(self, msg):
        raise HclError(f"{self.file}:{self.line()}: unreadable HCL: {msg}")

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else ""

    def skip(self, newlines=True):
        while self.i < len(self.t):
            c = self.t[self.i]
            if c in " \t\r" or (newlines and c == "\n"):
                self.i += 1
            elif c == "#" or (c == "/" and self.peek(1) == "/"):
                while self.i < len(self.t) and self.t[self.i] != "\n":
                    self.i += 1
            elif c == "/" and self.peek(1) == "*":
                j = self.t.find("*/", self.i + 2)
                if j < 0:
                    self.err("unterminated /* comment")
                self.i = j + 2
            else:
                break

    def string(self):
        """A quoted template string from the opening quote; ${ } and %{ } may nest strings and braces."""
        assert self.t[self.i] == '"'
        start = self.i
        self.i += 1
        while self.i < len(self.t):
            c = self.t[self.i]
            if c == "\\":
                self.i += 2
                continue
            if c == '"':
                self.i += 1
                return self.t[start:self.i]
            if c in "$%" and self.peek(1) == "{":
                self.i += 2
                self.expr_until("}")
                self.i += 1
                continue
            if c == "\n":
                self.err("newline in a quoted string")
            self.i += 1
        self.err("unterminated string")

    def heredoc(self):
        m = re.compile(r"<<-?([A-Za-z_][A-Za-z0-9_]*)[ \t]*\n").match(self.t, self.i)
        if not m:
            self.err("malformed heredoc")
        marker = m.group(1)
        end = re.compile(r"^[ \t]*" + re.escape(marker) + r"[ \t]*$", re.M).search(self.t, m.end())
        if not end:
            self.err(f"unterminated heredoc {marker}")
        self.i = end.end()

    def expr_until(self, closer):
        """Consume an expression up to `closer` at depth 0 (not consumed). closer '\n' ends at a newline."""
        depth = 0
        pairs = {"(": ")", "[": "]", "{": "}"}
        stack = []
        while self.i < len(self.t):
            c = self.t[self.i]
            if c == '"':
                self.string()
                continue
            if c == "<" and self.peek(1) == "<" and re.match(r"<<-?[A-Za-z_]", self.t[self.i:self.i + 4]):
                self.heredoc()
                continue
            if c == "#" or (c == "/" and self.peek(1) in "/*"):
                if closer == "\n" and depth == 0 and c != "/" or (c == "/" and self.peek(1) == "/" and depth == 0
                                                                  and closer == "\n"):
                    self.skip(newlines=False)
                    return
                self.skip(newlines=False)
                continue
            if depth == 0 and (c == closer or (closer == "\n" and c == "}")):
                return
            if c in pairs:
                stack.append(pairs[c])
                depth += 1
            elif c in ")]}":
                if not stack or stack[-1] != c:
                    self.err(f"unbalanced '{c}'")
                stack.pop()
                depth -= 1
            self.i += 1
        if closer != "\n":
            self.err(f"missing '{closer}'")

    def body(self, owner, end_brace):
        while True:
            self.skip()
            if self.i >= len(self.t):
                if end_brace:
                    self.err("missing '}'")
                return
            if self.t[self.i] == "}":
                if not end_brace:
                    self.err("unexpected '}'")
                self.i += 1
                return
            m = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*").match(self.t, self.i)
            if not m:
                self.err(f"unexpected {self.t[self.i]!r}")
            name, line = m.group(0), self.line()
            self.i = m.end()
            self.skip(newlines=False)
            if self.peek() == "=" and self.peek(1) != "=":
                self.i += 1
                self.skip(newlines=False)
                start = self.i
                self.expr_until("\n")
                expr = self.t[start:self.i].strip()
                if not expr:
                    self.err(f"attribute {name} has no value")
                owner.attrs[name] = Attr(name, expr, line, self.file)
                continue
            labels = []
            while True:
                self.skip(newlines=False)
                c = self.peek()
                if c == '"':
                    labels.append(self.string()[1:-1])
                elif c == "{":
                    self.i += 1
                    blk = Block(name, labels, line, self.file)
                    self.body(blk, True)
                    owner.blocks.append(blk)
                    break
                else:
                    m2 = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*").match(self.t, self.i)
                    if not m2:
                        self.err(f"block {name}: expected a label or '{{'")
                    labels.append(m2.group(0))
                    self.i = m2.end()


def parse_hcl(text, file):
    top = Block("<file>", [], 1, file)
    Scanner(text, file).body(top, False)
    return top


def literal(expr):
    """The Python value of a literal expression, else None (a reference, a function, an interpolation)."""
    if expr is None:
        return None
    e = expr.strip()
    if e in ("true", "false"):
        return e == "true"
    if re.fullmatch(r"-?\d+", e):
        return int(e)
    if re.fullmatch(r"-?\d+\.\d+", e):
        return float(e)
    if re.fullmatch(r'"(?:[^"\\$%]|\\.)*"', e):
        return e[1:-1]
    if re.fullmatch(r'\[\s*(?:"[^"$]*"\s*,?\s*)*\]', e):
        return re.findall(r'"([^"]*)"', e)
    return None


# ============================================================ the narrow YAML reader (compose)

def read_compose(text, path):
    """services -> {environment: {k: v}, networks: [..], health: url-or-None}; plus the x-java-health start_period.
    Anchors / merge keys are tolerated; an unreadable construct in a key this lint reads fails closed."""
    services, problems = {}, []
    lines = text.split("\n")
    section, svc, key, start_period = None, None, None, None
    in_java_health = False
    for n, raw in enumerate(lines, 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        s = raw.strip()
        if indent == 0:
            section = s.split(":")[0]
            in_java_health = s.startswith("x-java-health:")
            svc = key = None
            continue
        if in_java_health and indent == 2 and s.startswith("start_period:"):
            v = s.split(":", 1)[1].strip()
            m = re.fullmatch(r"(\d+)s", v)
            if not m:
                problems.append((path, n, f"x-java-health start_period {v!r} is not <n>s"))
            else:
                start_period = int(m.group(1))
        if section != "services":
            continue
        if indent == 2 and s.endswith(":"):
            svc = s[:-1]
            services[svc] = {"environment": {}, "networks": None, "health": None, "line": n}
            key = None
            continue
        if svc is None:
            continue
        if indent == 4:
            key = s.split(":", 1)[0]
            rest = s.split(":", 1)[1].strip() if ":" in s else ""
            if key == "networks":
                if rest.startswith("["):
                    if not rest.endswith("]"):
                        problems.append((path, n, f"{svc}: networks flow list is unreadable"))
                    services[svc]["networks"] = [x.strip() for x in rest[1:-1].split(",") if x.strip()]
                elif rest:
                    problems.append((path, n, f"{svc}: networks {rest!r} is unreadable"))
                else:
                    services[svc]["networks"] = []
            elif key == "environment" and rest:
                problems.append((path, n, f"{svc}: environment must be a block mapping"))
            continue
        if indent >= 6 and key == "environment":
            if s.startswith("- "):
                problems.append((path, n, f"{svc}: environment list form is unreadable (use KEY: value)"))
                continue
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*):\s*(.*)", s)
            if not m:
                problems.append((path, n, f"{svc}: environment line unreadable"))
                continue
            v = m.group(2).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            services[svc]["environment"][m.group(1)] = v
        elif indent >= 6 and key == "networks":
            if s.startswith("- "):
                services[svc]["networks"].append(s[2:].strip())
        elif indent >= 6 and key == "healthcheck" and s.startswith("test:"):
            m = re.search(r"http://127\.0\.0\.1:(\d+)(/[^\"\s]*)", s)
            services[svc]["health"] = (int(m.group(1)), m.group(2)) if m else None
    return services, start_period, problems


# ============================================================ the tree under check

class Tree:
    def __init__(self, root):
        self.root = root
        self.deploy = os.path.join(root, "deploy", "aws")
        self.findings = []
        self.cat = None
        self.tf = {}          # file -> Block
        self.res = {}         # type -> [(name, Block)]
        self.data = {}
        self.vars = {}
        self.locals = {}
        self.top = []

    def rel(self, p):
        return os.path.relpath(p, self.root)

    def f(self, cid, file, line, reason):
        self.findings.append((self.rel(file) if os.path.isabs(file) else file, line or 0, cid, reason))

    def read(self, *parts):
        with open(os.path.join(self.root, *parts), encoding="utf-8") as fh:
            return fh.read()

    def load(self):
        cat_path = os.path.join(self.deploy, "services.json")
        try:
            self.cat = json.load(open(cat_path, encoding="utf-8"))
        except Exception as e:
            self.f("C2", cat_path, 1, f"the catalogue does not parse: {e}")
            self.cat = {"services": {}}
        if self.cat.get("contract") != "helix.deploy.services/1":
            self.f("C2", cat_path, 1, "the catalogue's contract is not helix.deploy.services/1")
        for name in sorted(os.listdir(self.deploy)):
            p = os.path.join(self.deploy, name)
            if name.endswith(".tf"):
                try:
                    top = parse_hcl(open(p, encoding="utf-8").read(), self.rel(p))
                except HclError as e:
                    self.f("L1", p, 1, str(e))
                    continue
                self.tf[name] = top
                for b in top.blocks:
                    self.top.append(b)
                    if b.type == "resource" and len(b.labels) == 2:
                        self.res.setdefault(b.labels[0], []).append((b.labels[1], b))
                    elif b.type == "data" and len(b.labels) == 2:
                        self.data.setdefault(b.labels[0], []).append((b.labels[1], b))
                    elif b.type == "variable" and b.labels:
                        self.vars[b.labels[0]] = b
                    elif b.type == "locals":
                        self.locals.update(b.attrs)
            elif os.path.isdir(p) or not (name.endswith(".json") or name.endswith(".md")
                                          or name == ".terraform.lock.hcl"):
                self.f("L1", p, 1, f"{name}: only *.tf and services.json belong in deploy/aws (a file the lint "
                                   "does not read cannot be checked)")
        return self

    @property
    def services(self):
        return self.cat.get("services", {}) or {}

    def one(self, rtype, cid, name=None):
        lst = self.res.get(rtype, [])
        if name is not None:
            lst = [x for x in lst if x[0] == name]
        if not lst:
            self.f(cid, "deploy/aws", 0, f"no {rtype}{'.' + name if name else ''} resource")
            return None
        return lst[0][1]

    def need(self, cid, blk, attr, want, how="=="):
        """A criterion attribute: present, a LITERAL, and equal (or >=) to the wanted value."""
        if blk is None:
            return
        a = blk.attrs.get(attr)
        where = f"{blk.labels[0] if blk.labels else blk.type}.{blk.labels[1] if len(blk.labels) > 1 else ''}"
        if a is None:
            self.f(cid, blk.file, blk.line, f"{where}: {attr} is not set (want {want})")
            return
        v = literal(a.expr)
        if v is None:
            self.f(cid, a.file, a.line, f"{where}: {attr} = {a.expr} is not a literal (a criterion attribute can "
                                        "never be weakened through a variable)")
            return
        ok = (v == want) if how == "==" else (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= want)
        if not ok:
            self.f(cid, a.file, a.line, f"{where}: {attr} = {a.expr}, want {'' if how == '==' else '>= '}{want!r}")

    def ref(self, cid, blk, attr, pattern, what):
        if blk is None:
            return
        a = blk.attrs.get(attr)
        if a is None or not re.fullmatch(pattern, a.expr.strip()):
            self.f(cid, blk.file if a is None else a.file, blk.line if a is None else a.line,
                   f"{'.'.join(blk.labels)}: {attr} must be {what} (is {a.expr if a else 'unset'})")


def all_text(tree):
    out = {}
    for name in tree.tf:
        out[name] = open(os.path.join(tree.deploy, name), encoding="utf-8").read()
    return out


# ============================================================ catalogue checks

def check_catalogue(t):
    svcs = t.services
    cat_file = "deploy/aws/services.json"
    # C1: run-all.sh names and ports (the ten JVMs)
    ra = t.read("scripts", "run-all.sh")
    m = re.search(r"declare -A SERVICES=\((.*?)\n\)", ra, re.S)
    run_all = dict((k, int(v)) for k, v in re.findall(r"\[([a-z-]+)\]=(\d+)", m.group(1))) if m else {}
    if not run_all:
        t.f("C1", "scripts/run-all.sh", 0, "declare -A SERVICES=(...) is unreadable")
    jvms = {k: v.get("port") for k, v in svcs.items() if v.get("kind") in ("JAVA", "GATEWAY")}
    if run_all and jvms != run_all:
        t.f("C1", cat_file, 0, f"the JAVA / GATEWAY entries {sorted(jvms.items())} differ from run-all.sh's SERVICES "
                               f"{sorted(run_all.items())}")
    # C2: compose service set
    compose, start_period, problems = read_compose(t.read("docker-compose.yml"), "docker-compose.yml")
    for p, n, why in problems:
        t.f("C2", p, n, why)
    if set(compose) != set(svcs):
        t.f("C2", cat_file, 0, f"the catalogue's entries differ from docker-compose.yml's services: only in the "
                               f"catalogue {sorted(set(svcs) - set(compose))}, only in compose "
                               f"{sorted(set(compose) - set(svcs))}")
    for k, v in svcs.items():
        if v.get("kind") not in ("JAVA", "GATEWAY", "UI", "MODULE"):
            t.f("C2", cat_file, 0, f"{k}: kind {v.get('kind')!r} is not JAVA / GATEWAY / UI / MODULE")
        for fld in ("port", "health", "desiredCount", "cpu", "memory", "calls", "environment", "secrets"):
            if fld not in v:
                t.f("C2", cat_file, 0, f"{k}: field {fld} is missing")
        if v.get("kind") == "JAVA" and not isinstance(v.get("poolSize"), int):
            t.f("C2", cat_file, 0, f"{k}: a JAVA entry states its poolSize")
    # C3: calls == compose *_SERVICE_URLs, identical URLs
    for k, v in svcs.items():
        if k not in compose:
            continue
        want = {e: u for e, u in compose[k]["environment"].items() if e.endswith("_SERVICE_URL")}
        if (v.get("calls") or {}) != want:
            t.f("C3", cat_file, 0, f"{k}: calls {sorted((v.get('calls') or {}).items())} differ from compose's "
                                   f"*_SERVICE_URLs {sorted(want.items())}")
    # C4: module callers == the module network's other members
    for k, v in svcs.items():
        if v.get("kind") != "MODULE" or k not in compose:
            continue
        nets = compose[k]["networks"] or []
        members = {s for s, c in compose.items() if s != k and any(n in (c["networks"] or []) for n in nets)}
        if not nets:
            t.f("C4", cat_file, 0, f"{k}: the module is on no network of its own in compose")
        if set(v.get("callers") or []) != members:
            t.f("C4", cat_file, 0, f"{k}: callers {sorted(v.get('callers') or [])} differ from its compose network "
                                   f"members {sorted(members)}")
    # C5: the gateway's calls == the URLs its routes use
    gy = t.read("gateway-service", "src", "main", "resources", "application.yml")
    route_envs = {}
    for env, port in re.findall(r"uri:\s*\$\{([A-Z_]+_SERVICE_URL):http://[^:}]+:(\d+)\}", gy):
        route_envs[env] = int(port)
    gw = [k for k, v in svcs.items() if v.get("kind") == "GATEWAY"]
    if len(gw) != 1:
        t.f("C5", cat_file, 0, "exactly one GATEWAY entry is required")
    else:
        calls = svcs[gw[0]].get("calls") or {}
        if set(calls) != set(route_envs):
            t.f("C5", cat_file, 0, f"the gateway's calls {sorted(calls)} differ from the URLs its routes use "
                                   f"{sorted(route_envs)}")
        for env, url in calls.items():
            m = re.fullmatch(r"http://([a-z-]+):(\d+)", url)
            if m and env in route_envs and int(m.group(2)) != route_envs[env]:
                t.f("C5", cat_file, 0, f"the gateway calls {env} on port {m.group(2)}, its route defaults to "
                                       f"{route_envs[env]}")
    # C6: health paths
    for k, v in svcs.items():
        kind = v.get("kind")
        if kind == "MODULE":
            dfile = {"finextract": "Dockerfile.finextract", "aicam": "Dockerfile.aicam",
                     "autoscoring": "Dockerfile.autoscoring"}.get(k)
            if not dfile:
                t.f("C6", cat_file, 0, f"{k}: no module Dockerfile is known for it")
                continue
            d = t.read("docker", dfile)
            hc = re.search(r"^HEALTHCHECK .*?(?=^\S)", d + "\nX", re.M | re.S)
            m = re.search(r"http://127\.0\.0\.1:%s(/[A-Za-z0-9_/-]*)", hc.group(0) if hc else "")
            if not m:
                t.f("C6", f"docker/{dfile}", 0, f"{k}: the Dockerfile HEALTHCHECK path is unreadable")
            elif v.get("health") != m.group(1):
                t.f("C6", cat_file, 0, f"{k}: health {v.get('health')!r}, its Dockerfile HEALTHCHECK probes "
                                       f"{m.group(1)!r}")
        else:
            if kind in ("JAVA", "GATEWAY") and v.get("health") != "/actuator/health":
                t.f("C6", cat_file, 0, f"{k}: a Java service's health is /actuator/health, the only open actuator "
                                       f"path (is {v.get('health')!r})")
            h = compose.get(k, {}).get("health")
            if h is None:
                t.f("C6", "docker-compose.yml", 0, f"{k}: its compose healthcheck URL is unreadable")
            elif h != (v.get("port"), v.get("health")):
                t.f("C6", cat_file, 0, f"{k}: port / health {(v.get('port'), v.get('health'))} differ from its "
                                       f"compose healthcheck {h}")
    # C7: no secret-shaped name under environment; HELIX_FIELD_KEY a secret of every JAVA entry
    for k, v in svcs.items():
        for name in (v.get("environment") or {}):
            if SECRET_SHAPE.search(name) and name not in SECRET_SHAPE_ALLOWED:
                t.f("C7", cat_file, 0, f"{k}: {name} looks like a secret and must be under secrets, not environment")
        if v.get("kind") == "JAVA":
            for s in ("HELIX_FIELD_KEY", "HELIX_DB_PASSWORD"):
                if s not in (v.get("secrets") or []):
                    t.f("C7", cat_file, 0, f"{k}: {s} must be in secrets")
        for s in v.get("secrets") or []:
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", s):
                t.f("C7", cat_file, 0, f"{k}: secret {s!r} is not a variable name (names only, never a value)")
    # C8: no test-only switch (derived from run-all.sh's exports, plus the fixed S5 list)
    exported = set()
    for line in ra.split("\n"):
        mm = re.match(r"\s*export\s+(.*)", line)
        if mm:
            for tok in mm.group(1).split():
                n = tok.split("=", 1)[0]
                if re.fullmatch(r"HELIX_[A-Z0-9_]+", n):
                    exported.add(n)
                if "=" in tok:
                    break
    derived = {n for n in exported if n not in ("HELIX_DATA_DIR", "HELIX_LLM_CONFIG") and not n.startswith("HELIX_DB")}
    switches = derived | set(S5_TEST_SWITCHES)
    for k, v in svcs.items():
        for name in (v.get("environment") or {}):
            if name in switches:
                t.f("C8", cat_file, 0, f"{k}: {name} is a test-only switch (run-all.sh / S5) and must never be set")
    return compose, start_period


# ============================================================ the module guard (S7)

MODULE_DOCKERFILES = {"finextract": "Dockerfile.finextract", "aicam": "Dockerfile.aicam",
                      "autoscoring": "Dockerfile.autoscoring"}
GUARD_COPY = "COPY docker/module_single_writer.py /opt/helix/module_single_writer.py"


def _module_cmd(t, dfile):
    lines = t.read("docker", dfile).split("\n")
    idx = [i for i, ln in enumerate(lines) if ln.startswith("CMD ")]
    if len(idx) != 1:
        return lines, None, None
    try:
        cmd = json.loads(lines[idx[0]][4:])
    except ValueError:
        cmd = None
    return lines, idx[0], cmd


def guard_waits(t):
    out = {}
    for k, dfile in MODULE_DOCKERFILES.items():
        try:
            _, _, cmd = _module_cmd(t, dfile)
            out[k] = float(cmd[cmd.index("--wait-seconds") + 1]) if cmd and "--wait-seconds" in cmd else None
        except (OSError, ValueError, IndexError):
            out[k] = None
    return out


def guard_problems(t, dfile):
    lines, i, cmd = _module_cmd(t, dfile)
    if i is None:
        return ["exactly one top-level CMD is required"]
    if cmd is None or not isinstance(cmd, list):
        return ["the CMD must be the JSON exec form"]
    out = []
    volumes = re.findall(r"^VOLUME\s+(\S+)", "\n".join(lines), re.M)
    store = volumes[0] if len(volumes) == 1 else None
    if store is None:
        out.append("exactly one VOLUME (the module store) is required")
    head = cmd[:7]
    if len(head) < 7 or head[:2] != ["python", "/opt/helix/module_single_writer.py"] or head[2] != "--store" \
            or head[4] != "--wait-seconds" or head[6] != "--":
        out.append("the CMD must start with the guard: python /opt/helix/module_single_writer.py --store <VOLUME> "
                   "--wait-seconds <n> --")
    else:
        if store is not None and head[3] != store:
            out.append(f"the guard's store {head[3]} is not the image's VOLUME {store}")
        try:
            if float(head[5]) <= 0:
                out.append("the guard's wait must be positive")
        except ValueError:
            out.append(f"the guard's wait {head[5]!r} is not a number")
        if len(cmd) < 8:
            out.append("the guard has no command to run")
    if lines.count(GUARD_COPY) != 1 or lines[i - 1] != GUARD_COPY:
        out.append(f"the line directly before CMD must be the one `{GUARD_COPY}`")
    return out


# ============================================================ template checks

def is_validation_text(tree):
    """(file, start, end) spans of validation blocks: the only place 0.0.0.0/0 may be named (to refuse it)."""
    spans = {}
    for name, text in all_text(tree).items():
        lst = []
        for m in re.finditer(r"validation\s*\{", text):
            depth, i = 1, m.end()
            while i < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[i], 0)
                i += 1
            lst.append((m.start(), i))
        spans[name] = lst
    return spans


def line_of(text, idx):
    return text.count("\n", 0, idx) + 1


def check_template(t, compose, start_period):
    svcs = t.services
    texts = all_text(t)
    vspans = is_validation_text(t)

    def var(name, cid, need_validation=None, no_default=False):
        v = t.vars.get(name)
        if v is None:
            t.f(cid, "deploy/aws/variables.tf", 0, f"variable {name} is missing")
            return None
        if no_default and "default" in v.attrs:
            t.f(cid, v.file, v.attrs["default"].line, f"variable {name} must have no default")
        if need_validation:
            conds = " ".join(vb.attrs.get("condition").expr for vb in v.children("validation") if vb.attrs.get("condition"))
            for needle in need_validation:
                if needle not in conds:
                    t.f(cid, v.file, v.line, f"variable {name}: its validation must test {needle}")
        return v

    # ---------------- N1
    vpcs = t.res.get("aws_vpc", [])
    if len(vpcs) != 1:
        t.f("N1", "deploy/aws", 0, f"exactly one aws_vpc is required ({len(vpcs)})")
    subnets = t.res.get("aws_subnet", [])
    if len(subnets) < 2:
        t.f("N1", "deploy/aws", 0, "task subnets and dedicated load balancer subnets are required")
    for name, b in subnets:
        fe = b.attrs.get("for_each")
        if fe is None or "var.availability_zones" not in fe.expr:
            t.f("N1", b.file, b.line, f"aws_subnet.{name}: one subnet per var.availability_zones entry (for_each)")
        t.need("N1", b, "map_public_ip_on_launch", False)
    var("availability_zones", "N1", ["length(var.availability_zones) >= 2"], no_default=True)

    # ---------------- N2
    for rt in N2_TYPES:
        for name, b in t.res.get(rt, []):
            t.f("N2", b.file, b.line, f"{rt}.{name}: no internet / NAT gateway, EIP or extra route (air-gapped)")
    for name, b in t.res.get("aws_route_table", []):
        if b.children("route") or "route" in b.attrs:
            t.f("N2", b.file, b.line, f"aws_route_table.{name}: the local route only")
    for name, b in t.res.get("aws_ecs_service", []):
        for nc in b.children("network_configuration"):
            t.need("N2", nc, "assign_public_ip", False)

    # ---------------- N3
    eps = t.res.get("aws_vpc_endpoint", [])
    gw_eps = [b for _, b in eps if literal((b.attrs.get("vpc_endpoint_type") or Attr("", '""', 0, "")).expr) == "Gateway"]
    if not any(".s3" in (b.attrs.get("service_name").expr if b.attrs.get("service_name") else "") for b in gw_eps):
        t.f("N3", "deploy/aws/network.tf", 0, "an S3 gateway endpoint is required")
    if_eps = [b for _, b in eps if b not in gw_eps]
    if not if_eps:
        t.f("N3", "deploy/aws/network.tf", 0, "the interface endpoints are missing")
    for b in if_eps:
        t.need("N3", b, "vpc_endpoint_type", "Interface")
        t.need("N3", b, "private_dns_enabled", True)
        fe = b.attrs.get("for_each")
        names = set()
        if fe and fe.expr.strip() == "local.interface_endpoints" and "interface_endpoints" in t.locals:
            names = set(re.findall(r'"([^"]+)"', t.locals["interface_endpoints"].expr))
        elif fe:
            names = set(re.findall(r'"([^"]+)"', fe.expr))
        missing = REQUIRED_INTERFACE_ENDPOINTS - names
        if missing:
            t.f("N3", b.file, b.line, f"interface endpoints missing {sorted(missing)}")

    # ---------------- N4
    for name, text in texts.items():
        for m in re.finditer(r"0\.0\.0\.0/0|::/0", text):
            if not any(a <= m.start() < z for a, z in vspans.get(name, [])):
                t.f("N4", f"deploy/aws/{name}", line_of(text, m.start()),
                    f"{m.group(0)} appears outside a validation block (no rule may name the internet)")
        for m in re.finditer(r"\bcidr_blocks\b|\bipv6_cidr_blocks\b|\bcidr_ipv6\b", text):
            t.f("N4", f"deploy/aws/{name}", line_of(text, m.start()), f"{m.group(0)}: CIDR rules are refused")
    for name, b in t.res.get("aws_security_group", []):
        if b.children("ingress") or b.children("egress") or "ingress" in b.attrs or "egress" in b.attrs:
            t.f("N4", b.file, b.line, f"aws_security_group.{name}: rules are separate rule resources, never inline")
    for rt in ("aws_vpc_security_group_ingress_rule", "aws_vpc_security_group_egress_rule"):
        for name, b in t.res.get(rt, []):
            kinds = [k for k in ("referenced_security_group_id", "cidr_ipv4", "prefix_list_id") if k in b.attrs]
            if len(kinds) != 1:
                t.f("N4", b.file, b.line, f"{rt}.{name}: exactly one source / destination")
                continue
            if kinds[0] == "cidr_ipv4":
                fe = b.attrs.get("for_each")
                if not (rt.endswith("ingress_rule") and fe and fe.expr.strip() == "toset(var.client_cidrs)"
                        and b.attrs["cidr_ipv4"].expr.strip() == "each.value"
                        and b.attrs.get("security_group_id", Attr("", "", 0, "")).expr.strip() == "aws_security_group.alb.id"):
                    t.f("N4", b.file, b.line, f"{rt}.{name}: a CIDR source only on the load balancer's 443 from "
                                              "var.client_cidrs")
            if kinds[0] == "prefix_list_id" and b.attrs["prefix_list_id"].expr.strip() != "aws_vpc_endpoint.s3.prefix_list_id":
                t.f("N4", b.file, b.line, f"{rt}.{name}: the only prefix list is the S3 endpoint's")
    edge_rules = [b for n, b in t.res.get("aws_vpc_security_group_ingress_rule", [])
                  if (b.attrs.get("for_each") and b.attrs["for_each"].expr.strip() == "local.edges")]
    if not edge_rules:
        t.f("N4", "deploy/aws/security.tf", 0, "the service-to-service ingress must be generated from local.edges")
    if "edges" not in t.locals or ".calls" not in t.locals["edges"].expr:
        t.f("N4", "deploy/aws/locals.tf", 0, "local.edges must be derived from each entry's calls")
    var("client_cidrs", "N4", ['"0.0.0.0/0"', '"::/0"'], no_default=True)
    for k, v in svcs.items():
        if v.get("kind") != "MODULE":
            continue
        callers = {c for c, s in svcs.items() if any(u.startswith(f"http://{k}:") for u in (s.get("calls") or {}).values())}
        if callers != set(v.get("callers") or []):
            t.f("N4", "deploy/aws/services.json", 0, f"{k}: the entries that call it {sorted(callers)} are not exactly "
                                                     f"its callers {sorted(v.get('callers') or [])}")

    # ---------------- N5
    for k, v in svcs.items():
        for env, url in (v.get("calls") or {}).items():
            m = re.fullmatch(r"http://([a-z][a-z0-9-]*):(\d+)", url or "")
            if not m or m.group(1) not in svcs or svcs[m.group(1)].get("port") != int(m.group(2)):
                t.f("N5", "deploy/aws/services.json", 0, f"{k}: {env}={url} is not a catalogue entry's Service "
                                                         "Connect name and port")
            elif svcs[m.group(1)].get("kind") in ("GATEWAY", "UI"):
                t.f("N5", "deploy/aws/services.json", 0, f"{k}: {env} reaches {m.group(1)} (through the load balancer)")
        for env, val in (v.get("environment") or {}).items():
            if ("{api_hostname}" in str(val) or "{ui_hostname}" in str(val)) and not (
                    v.get("kind") == "GATEWAY" and env == "HELIX_ALLOWED_ORIGINS"):
                t.f("N5", "deploy/aws/services.json", 0, f"{k}: {env} names the load balancer's host")
    aliases = [b for _, s in t.res.get("aws_ecs_service", []) for b in s.walk() if b.type == "client_alias"]
    if not aliases:
        t.f("N5", "deploy/aws/ecs.tf", 0, "no Service Connect client_alias")
    for a in aliases:
        if a.attrs.get("dns_name", Attr("", "", 0, "")).expr.strip() != "each.key" or \
                a.attrs.get("port", Attr("", "", 0, "")).expr.strip() != "each.value.port":
            t.f("N5", a.file, a.line, "client_alias must answer the catalogue name and port (each.key, each.value.port)")

    # ---------------- E1-E4
    lbs = t.res.get("aws_lb", [])
    if len(lbs) != 1:
        t.f("E1", "deploy/aws/alb.tf", 0, f"exactly one load balancer ({len(lbs)})")
    lb = lbs[0][1] if lbs else None
    t.need("E1", lb, "internal", True)
    t.need("E1", lb, "load_balancer_type", "application")
    listeners = t.res.get("aws_lb_listener", [])
    if not listeners:
        t.f("E2", "deploy/aws/alb.tf", 0, "no listener")
    for name, b in listeners:
        t.need("E2", b, "protocol", "HTTPS")
        t.need("E2", b, "port", 443)
        sp = literal(b.attrs["ssl_policy"].expr) if "ssl_policy" in b.attrs else None
        if sp not in TLS_POLICIES:
            t.f("E2", b.file, b.line, f"aws_lb_listener.{name}: ssl_policy must be a literal TLS 1.2+ policy from the "
                                      f"allowlist (is {b.attrs['ssl_policy'].expr if 'ssl_policy' in b.attrs else 'unset'})")
        t.ref("E2", b, "certificate_arn", r"var\.certificate_arn", "var.certificate_arn")
        for blk in b.walk():
            if blk.type == "redirect" or literal(blk.attrs.get("type", Attr("", '""', 0, "")).expr) == "redirect":
                t.f("E2", blk.file, blk.line, "no redirect: plain HTTP is not served at all")
    t.need("E3", lb, "drop_invalid_header_fields", True)
    gy = t.read("gateway-service", "src", "main", "resources", "application.yml")
    route_ms = [int(x) for x in re.findall(r"response-timeout:\s*(\d+)\s*$", gy, re.M)]
    dflt = re.search(r"response-timeout:\s*\$\{HELIX_GATEWAY_RESPONSE_TIMEOUT:(\d+)s\}", gy)
    longest = max(route_ms + ([int(dflt.group(1)) * 1000] if dflt else []) or [0])
    if longest == 0:
        t.f("E4", "gateway-service/src/main/resources/application.yml", 0, "no route response-timeout is readable")
    t.need("E4", lb, "idle_timeout", math.ceil(longest / 1000), how=">=")
    t.need("E4", lb, "xff_header_processing_mode", "append")

    # ---------------- E5
    acl = t.one("aws_wafv2_web_acl", "E5")
    if acl is not None:
        t.need("E5", acl, "scope", "REGIONAL")
        groups = {}
        for b in acl.walk():
            if b.type == "managed_rule_group_statement":
                groups[literal(b.attrs.get("name", Attr("", '""', 0, "")).expr)] = b
        common = groups.get("AWSManagedRulesCommonRuleSet")
        if common is None:
            t.f("E5", acl.file, acl.line, "AWSManagedRulesCommonRuleSet is required")
        else:
            ok = any(literal(o.attrs.get("name", Attr("", '""', 0, "")).expr) == "SizeRestrictions_BODY"
                     and any(x.type == "count" for x in o.walk()) for o in common.children("rule_action_override"))
            if not ok:
                t.f("E5", common.file, common.line, "SizeRestrictions_BODY must be overridden to count (the gateway's "
                                                    "413 is the limit of record)")
        if "AWSManagedRulesKnownBadInputsRuleSet" not in groups:
            t.f("E5", acl.file, acl.line, "AWSManagedRulesKnownBadInputsRuleSet is required")
        rate_ok = False
        for rule in acl.children("rule"):
            for b in rule.walk():
                if b.type == "rate_based_statement" and b.attrs.get("limit") and \
                        b.attrs["limit"].expr.strip() == "var.waf_rate_limit" and \
                        any(x.type == "block" for a in rule.children("action") for x in a.walk()):
                    rate_ok = True
        if not rate_ok:
            t.f("E5", acl.file, acl.line, "a rate-based rule limited by var.waf_rate_limit must BLOCK")
    assoc = t.one("aws_wafv2_web_acl_association", "E5")
    if assoc is not None and not re.fullmatch(r"aws_lb\.\w+\.arn", assoc.attrs.get("resource_arn", Attr("", "", 0, "")).expr.strip()):
        t.f("E5", assoc.file, assoc.line, "the web ACL must be associated with the load balancer")
    logcfg = t.one("aws_wafv2_web_acl_logging_configuration", "E5")
    if logcfg is not None:
        red = {literal(h.attrs.get("name", Attr("", '""', 0, "")).expr) for r in logcfg.children("redacted_fields")
               for h in r.children("single_header")}
        for h in ("authorization", "cookie"):
            if h not in red:
                t.f("E5", logcfg.file, logcfg.line, f"the WAF log must redact the {h} header")
        dest = logcfg.attrs.get("log_destination_configs")
        m = re.search(r"aws_cloudwatch_log_group\.(\w+)\.arn", dest.expr if dest else "")
        grp = [b for n, b in t.res.get("aws_cloudwatch_log_group", []) if m and n == m.group(1)]
        if not grp or not re.match(r'"aws-waf-logs-', grp[0].attrs.get("name", Attr("", "", 0, "")).expr.strip()):
            t.f("E5", logcfg.file, logcfg.line, "WAF logs go to a log group named aws-waf-logs-*")

    # ---------------- E6
    gw = {k: v for k, v in svcs.items() if v.get("kind") == "GATEWAY"}
    for k, v in gw.items():
        env = v.get("environment") or {}
        if env.get("HELIX_AUTH_MODE") != "ENFORCED":
            t.f("E6", "deploy/aws/services.json", 0, f"{k}: HELIX_AUTH_MODE must be ENFORCED")
        if "HELIX_AUTH_SECRET" not in (v.get("secrets") or []):
            t.f("E6", "deploy/aws/services.json", 0, f"{k}: HELIX_AUTH_SECRET must be a secret")
        if env.get("HELIX_GATEWAY_TRUSTED_PROXIES") != "{alb_subnet_cidrs}":
            t.f("E6", "deploy/aws/services.json", 0, f"{k}: HELIX_GATEWAY_TRUSTED_PROXIES must be the load balancer "
                                                     "subnets ({alb_subnet_cidrs})")
        if env.get("HELIX_ALLOWED_ORIGINS") != "https://{ui_hostname}":
            t.f("E6", "deploy/aws/services.json", 0, f"{k}: HELIX_ALLOWED_ORIGINS must be https://{{ui_hostname}}")
    if "HELIX_AUTH_SECRET" not in (svcs.get("config-service", {}).get("secrets") or []):
        t.f("E6", "deploy/aws/services.json", 0, "config-service signs the tokens: HELIX_AUTH_SECRET must be its secret")

    # ---------------- D1
    db = t.one("aws_db_instance", "D1")
    for attr, want in (("engine", "postgres"), ("multi_az", True), ("storage_encrypted", True),
                       ("deletion_protection", True), ("backup_retention_period", 35), ("publicly_accessible", False),
                       ("skip_final_snapshot", False), ("manage_master_user_password", True)):
        t.need("D1", db, attr, want)
    t.ref("D1", db, "kms_key_id", r"aws_kms_key\.\w+\.arn", "the CMK")
    t.ref("D1", db, "engine_version", r"var\.db_engine_version", "var.db_engine_version")
    var("db_engine_version", "D1", ['"^16\\\\."'])
    for name, text in texts.items():
        for m in re.finditer(r"^\s*(password|master_password)\s*=", text, re.M):
            t.f("D1", f"deploy/aws/{name}", line_of(text, m.start()), "no password in Terraform (RDS manages it)")

    # ---------------- D2
    pg = t.one("aws_db_parameter_group", "D2")
    params = {}
    if pg is not None:
        t.need("D2", pg, "family", "postgres16")
        for p in pg.children("parameter"):
            params[literal(p.attrs.get("name", Attr("", '""', 0, "")).expr)] = p
        fs = params.get("rds.force_ssl")
        if fs is None or literal(fs.attrs.get("value", Attr("", "", 0, "")).expr) != "1":
            t.f("D2", pg.file, pg.line, 'rds.force_ssl must be the literal "1"')
        ml = params.get("max_locks_per_transaction")
        mlv = literal(ml.attrs["value"].expr) if ml and "value" in ml.attrs else None
        if not (isinstance(mlv, str) and mlv.isdigit() and int(mlv) >= 256):
            t.f("D2", pg.file, pg.line, "max_locks_per_transaction must be a literal >= 256 (the EOD batch)")
        if "max_connections" not in params:
            t.f("D2", pg.file, pg.line, "max_connections must be stated (D6)")

    # ---------------- D3
    java = {k: v for k, v in svcs.items() if v.get("kind") == "JAVA"}
    for k, v in java.items():
        env = v.get("environment") or {}
        if env.get("HELIX_DB") != "postgres":
            t.f("D3", "deploy/aws/services.json", 0, f"{k}: HELIX_DB must be postgres")
        if not re.fullmatch(r"jdbc:postgresql://\{db_endpoint\}:5432/helix\?sslmode=require", env.get("HELIX_DB_URL", "")):
            t.f("D3", "deploy/aws/services.json", 0, f"{k}: HELIX_DB_URL must be jdbc:postgresql://{{db_endpoint}}:5432/"
                                                     "helix?sslmode=require")
    doc = t.read("docs", "DEPLOYMENT-AWS.md")
    if "LC_COLLATE 'C'" not in doc or "CREATE DATABASE helix" not in doc:
        t.f("D3", "docs/DEPLOYMENT-AWS.md", 0, "the documented setup step must create the C-collation helix database")

    # ---------------- D4
    bucket = t.one("aws_s3_bucket", "D4")
    t.need("D4", bucket, "force_destroy", False)
    ver = t.one("aws_s3_bucket_versioning", "D4")
    if ver is not None:
        vc = ver.children("versioning_configuration")
        t.need("D4", vc[0] if vc else ver, "status", "Enabled")
    sse = t.one("aws_s3_bucket_server_side_encryption_configuration", "D4")
    if sse is not None:
        rules = sse.children("rule")
        dflt_blk = [b for r in rules for b in r.children("apply_server_side_encryption_by_default")]
        t.need("D4", dflt_blk[0] if dflt_blk else sse, "sse_algorithm", "aws:kms")
        if dflt_blk:
            t.ref("D4", dflt_blk[0], "kms_master_key_id", r"aws_kms_key\.\w+\.arn", "the CMK")
        t.need("D4", rules[0] if rules else sse, "bucket_key_enabled", True)
    pab = t.one("aws_s3_bucket_public_access_block", "D4")
    for a in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"):
        t.need("D4", pab, a, True)
    for rt in ("aws_s3_bucket_lifecycle_configuration",):
        for n, b in t.res.get(rt, []):
            t.f("D4", b.file, b.line, "no lifecycle configuration: retention is G3's governed sweep, never a bucket rule")
    if bucket is not None and (bucket.children("lifecycle_rule") or "lifecycle_rule" in bucket.attrs):
        t.f("D4", bucket.file, bucket.line, "no lifecycle rule on the bucket")
    pol = t.one("aws_s3_bucket_policy", "D4")
    if pol is not None:
        ptxt = pol.attrs.get("policy", Attr("", "", 0, "")).expr
        if not re.search(r'"aws:SecureTransport"\s*=\s*"false"', ptxt) or "Deny" not in ptxt:
            t.f("D4", pol.file, pol.line, "the bucket policy must deny aws:SecureTransport = false")
        if not re.search(r'StringNotEquals\s*=\s*\{\s*"aws:SourceVpce"\s*=\s*aws_vpc_endpoint\.s3\.id', ptxt):
            t.f("D4", pol.file, pol.line, "the bucket policy must deny any request whose aws:SourceVpce is not the endpoint")
    for k, v in java.items():
        env = v.get("environment") or {}
        want = {"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "task-role", "HELIX_DMS_S3_KEY_PREFIX": f"{k}/",
                "HELIX_DMS_S3_ENDPOINT": "https://s3.{region}.amazonaws.com", "HELIX_DMS_S3_BUCKET": "{dms_bucket}",
                "HELIX_DMS_S3_REGION": "{region}", "HELIX_DMS_S3_PATH_STYLE": "false"}
        for name, w in want.items():
            if env.get(name) != w:
                t.f("D4", "deploy/aws/services.json", 0, f"{k}: {name} must be {w!r} (is {env.get(name)!r})")

    # ---------------- D5
    mods = {k: v for k, v in svcs.items() if v.get("kind") == "MODULE"}
    for k, v in mods.items():
        if v.get("desiredCount") != 1:
            t.f("D5", "deploy/aws/services.json", 0, f"{k}: a module runs exactly one task")
    msvc = [b for n, b in t.res.get("aws_ecs_service", []) if b.attrs.get("for_each")
            and b.attrs["for_each"].expr.strip() == "local.modules"]
    if not msvc:
        t.f("D5", "deploy/aws/ecs.tf", 0, "the modules need their own aws_ecs_service over local.modules")
    boot = 0
    wait = max([w for w in guard_waits(t).values() if w is not None] or [MODULE_GUARD_WAIT])
    for dfile in ("Dockerfile.finextract", "Dockerfile.aicam", "Dockerfile.autoscoring"):
        m = re.search(r"HEALTHCHECK[^\n]*--start-period=(\d+)s", t.read("docker", dfile))
        boot = max(boot, int(m.group(1)) if m else 0)
    for b in msvc:
        t.need("D5", b, "desired_count", 1)
        t.need("D5", b, "deployment_maximum_percent", 100)
        t.need("D5", b, "deployment_minimum_healthy_percent", 0)
        t.need("D5", b, "health_check_grace_period_seconds", int(math.ceil(wait)) + boot, how=">=")
    efs = t.one("aws_efs_file_system", "D5")
    t.need("D5", efs, "encrypted", True)
    bp = t.one("aws_efs_backup_policy", "D5")
    if bp is not None:
        bpp = bp.children("backup_policy")
        t.need("D5", bpp[0] if bpp else bp, "status", "ENABLED")
    t.one("aws_efs_access_point", "D5")
    mt = t.one("aws_efs_mount_target", "D5")
    if mt is not None and "var.availability_zones" not in (mt.attrs.get("for_each") or Attr("", "", 0, "")).expr:
        t.f("D5", mt.file, mt.line, "a mount target in every Availability Zone")
    vols = [b for _, td in t.res.get("aws_ecs_task_definition", []) for b in td.walk()
            if b.type == "efs_volume_configuration"]
    if not vols:
        t.f("D5", "deploy/aws/ecs.tf", 0, "the module task definition mounts its EFS store")
    for b in vols:
        t.need("D5", b, "transit_encryption", "ENABLED")

    # ---------------- D6
    rsvc = [b for n, b in t.res.get("aws_ecs_service", []) if b.attrs.get("for_each")
            and b.attrs["for_each"].expr.strip() == "local.replicated"]
    maxpct = literal(rsvc[0].attrs["deployment_maximum_percent"].expr) if rsvc and "deployment_maximum_percent" in rsvc[0].attrs else None
    mc = params.get("max_connections")
    mcv = literal(mc.attrs["value"].expr) if mc and "value" in mc.attrs else None
    if not isinstance(maxpct, int) or not (isinstance(mcv, str) and mcv.isdigit()):
        t.f("D6", "deploy/aws/rds.tf", 0, "max_connections and the deployment maximum percent must be literals")
    else:
        need_conn = sum(v.get("desiredCount", 0) * (v.get("poolSize", 0) + 1) for v in java.values()) * maxpct / 100
        if need_conn > int(mcv):
            t.f("D6", mc.file, mc.line, f"max_connections {mcv} < sum(desiredCount x (poolSize + 1)) x {maxpct} % = "
                                        f"{int(need_conn)}")
    for k, v in java.items():
        if str(v.get("poolSize")) != (v.get("environment") or {}).get("HELIX_DB_POOL_SIZE"):
            t.f("D6", "deploy/aws/services.json", 0, f"{k}: HELIX_DB_POOL_SIZE must equal its poolSize")

    # ---------------- D7
    keys = t.res.get("aws_kms_key", [])
    if not keys:
        t.f("D7", "deploy/aws/kms.tf", 0, "a customer-managed key is required")
    for n, b in keys:
        t.need("D7", b, "enable_key_rotation", True)
    for n, b in t.res.get("aws_cloudwatch_log_group", []):
        t.ref("D7", b, "kms_key_id", r"aws_kms_key\.\w+\.arn", "the CMK")
        t.ref("D7", b, "retention_in_days", r"var\.log_retention_days", "var.log_retention_days")
    var("log_retention_days", "D7", ["var.log_retention_days"], no_default=True)
    if efs is not None:
        t.ref("D7", efs, "kms_key_id", r"aws_kms_key\.\w+\.arn", "the CMK")

    # ---------------- S1-S6 (the services)
    for k, v in svcs.items():
        if v.get("kind") != "MODULE" and not (isinstance(v.get("desiredCount"), int) and v["desiredCount"] >= 2):
            t.f("S1", "deploy/aws/services.json", 0, f"{k}: two or more tasks (desiredCount {v.get('desiredCount')})")
    if not rsvc:
        t.f("S1", "deploy/aws/ecs.tf", 0, "the replicated services need an aws_ecs_service over local.replicated")
    for b in rsvc:
        t.ref("S1", b, "desired_count", r"each\.value\.desiredCount", "each.value.desiredCount")
        conds = " ".join(p.attrs["condition"].expr for lc in b.children("lifecycle") for p in lc.children("precondition")
                         if "condition" in p.attrs)
        if "each.value.desiredCount >= 2" not in conds:
            t.f("S1", b.file, b.line, "a precondition must refuse fewer than two tasks")
        t.need("S1", b, "health_check_grace_period_seconds", start_period or 300, how=">=")
    for n, b in t.res.get("aws_ecs_service", []):
        for cb in b.children("deployment_circuit_breaker") or [None]:
            if cb is None:
                t.f("S1", b.file, b.line, f"aws_ecs_service.{n}: the deployment circuit breaker is required")
                continue
            t.need("S1", cb, "enable", True)
            t.need("S1", cb, "rollback", True)
        t.need("S5", b, "enable_execute_command", False)
    tds = t.res.get("aws_ecs_task_definition", [])
    if not tds:
        t.f("S1", "deploy/aws/ecs.tf", 0, "no task definition")
    for n, td in tds:
        cd = td.attrs.get("container_definitions", Attr("", "", 0, td.file))
        txt = cd.expr
        m = re.search(r"startPeriod\s*=\s*(\d+)", txt)
        sp = int(m.group(1)) if m else None
        want_sp = min(ECS_START_PERIOD_CAP, start_period or ECS_START_PERIOD_CAP)
        if sp is None or sp < want_sp or sp > ECS_START_PERIOD_CAP:
            t.f("S1", cd.file, cd.line, f"the container healthCheck startPeriod must be a literal in [{want_sp}, "
                                        f"{ECS_START_PERIOD_CAP}] (is {sp})")
        # S2
        if not re.search(r"\bimage\s*=\s*var\.image_digests\[each\.key\]", txt):
            t.f("S2", cd.file, cd.line, "the image must be var.image_digests[each.key] (by digest)")
        # S3
        if not re.search(r"secrets\s*=\s*\[for name in each\.value\.secrets : \{ name = name, valueFrom = "
                         r"var\.secret_arns\[name\] \}\]", txt):
            t.f("S3", cd.file, cd.line, "secrets must be valueFrom var.secret_arns for each catalogue secret name")
        if not re.search(r"environment\s*=\s*\[for name, value in local\.rendered_env\[each\.key\]", txt):
            t.f("S3", cd.file, cd.line, "the environment must be the catalogue's rendered environment only")
        # S5
        if re.search(r"privileged\s*=\s*true", txt) or not re.search(r"privileged\s*=\s*false", txt):
            t.f("S5", cd.file, cd.line, "privileged must be the literal false")
        if not re.search(r'drop\s*=\s*\["ALL"\]', txt) or re.search(r"\badd\s*=", txt):
            t.f("S5", cd.file, cd.line, 'capabilities drop ["ALL"] and add none')
        pm = re.search(r"portMappings\s*=\s*\[(.*?)\]\s*\n", txt, re.S)
        if not pm or len(re.findall(r"containerPort", pm.group(1))) != 1 or \
                not re.search(r"containerPort\s*=\s*each\.value\.port", pm.group(1)):
            t.f("S5", cd.file, cd.line, "exactly one port mapping, the catalogue port")
        # S6
        if not re.search(r"command\s*=\s*local\.health_command\[each\.key\]", txt):
            t.f("S6", cd.file, cd.line, "the container health check must be local.health_command[each.key]")
    hc = t.locals.get("health_command")
    if hc is None or hc.expr.count("${v.health}") < 3:
        t.f("S6", "deploy/aws/locals.tf", 0, "every health command must probe the catalogue's health path")
    for n, b in t.res.get("aws_lb_target_group", []):
        for h in b.children("health_check") or [None]:
            if h is None or h.attrs.get("path", Attr("", "", 0, "")).expr.strip() != "each.value.health":
                t.f("S6", b.file, b.line, "the target group health check path must be the catalogue's health")
    # S2 (repositories, variable)
    var("image_digests", "S2", ["@sha256:[0-9a-f]{64}"], no_default=True)
    for n, b in t.res.get("aws_ecr_repository", []):
        t.need("S2", b, "image_tag_mutability", "IMMUTABLE")
        for sc in b.children("image_scanning_configuration") or [b]:
            t.need("S2", sc, "scan_on_push", True)
        for ec in b.children("encryption_configuration") or [b]:
            t.need("S2", ec, "encryption_type", "KMS")
    # S3 (variable, no stored secret)
    var("secret_arns", "S3", ["secretsmanager"], no_default=True)
    for rt in ("aws_secretsmanager_secret_version", "aws_ssm_parameter"):
        for n, b in t.res.get(rt, []):
            t.f("S3", b.file, b.line, f"{rt}: Terraform never holds a secret value")
    # S4: the rendered environment passes the air-gap self-check
    sys.path.insert(0, os.path.join(t.root, "scripts"))
    try:
        import importlib
        ac = importlib.import_module("airgap_check")
        importlib.reload(ac)
    except Exception as e:
        t.f("S4", "scripts/airgap_check.py", 0, f"airgap_check could not be imported: {e}")
        ac = None
    internal = {"s3.%s.amazonaws.com" % SAMPLE["{region}"], SAMPLE["{db_endpoint}"]} | set(svcs)
    if ac is not None:
        for k, v in svcs.items():
            env = dict(v.get("calls") or {})
            for name, val in (v.get("environment") or {}).items():
                for ph, s in SAMPLE.items():
                    val = str(val).replace(ph, s)
                env[name] = val
            unknown = set(re.findall(r"\{[a-z_]+\}", " ".join(map(str, (v.get("environment") or {}).values())))) - PLACEHOLDERS
            if unknown:
                t.f("S4", "deploy/aws/services.json", 0, f"{k}: unknown placeholder(s) {sorted(unknown)}")
            rep = ac.run(env, internal)
            for row in rep.failed():
                t.f("S4", "deploy/aws/services.json", 0, f"{k}: airgap_check {row['check']} fails: {row['title']}"
                                                         f" ({row.get('detail', '')})")
    # S5: no Prometheus / scrape listener, no actuator widening
    for k, v in svcs.items():
        for name in (v.get("environment") or {}):
            if name in ("HELIX_METRICS_SCRAPE_PORT",) or name.startswith("MANAGEMENT_ENDPOINTS_WEB_EXPOSURE"):
                t.f("S5", "deploy/aws/services.json", 0, f"{k}: {name} would expose metrics")
    # S7: each module runs under the single-writer guard on its store
    guard = os.path.join(t.root, "docker", "module_single_writer.py")
    if not os.path.isfile(guard):
        t.f("S7", "docker/module_single_writer.py", 0, "the module single-writer guard is missing")
    for k, v in mods.items():
        dfile = MODULE_DOCKERFILES.get(k)
        if dfile is None:
            t.f("S7", "deploy/aws/services.json", 0, f"{k}: no module Dockerfile is known for it")
            continue
        for problem in guard_problems(t, dfile):
            t.f("S7", f"docker/{dfile}", 0, f"{k}: {problem}")
    stores = {k: (_module_cmd(t, d)[2] or [None] * 4)[3] for k, d in MODULE_DOCKERFILES.items()}
    for n, td in tds:
        txt = td.attrs.get("container_definitions", Attr("", "", 0, td.file)).expr
        mounts = re.findall(r'containerPath\s*=\s*"([^"]*)"', txt)
        if len(set(stores.values())) != 1 or mounts != [next(iter(stores.values()))]:
            t.f("S7", td.file, td.line, f"the module task mounts its store at {mounts}, the guard locks "
                                        f"{sorted(set(map(str, stores.values())))}: they must be the one path")
    for k, v in mods.items():
        st = stores.get(k)
        for name, val in (v.get("environment") or {}).items():
            if re.search(r"(_DIR|_DB|_ROOT|_PATH|_DATABASE_URL|_LOG|_STORE)$", name):
                path = re.sub(r"^sqlite:///", "", str(val))
                if not st or not (path == st or path.startswith(st.rstrip("/") + "/")):
                    t.f("S7", "deploy/aws/services.json", 0, f"{k}: {name}={val} is outside the guarded store {st}")
    for n, td in tds:
        txt = td.attrs.get("container_definitions", Attr("", "", 0, td.file)).expr
        if re.search(r"\b(entryPoint|command)\s*=", re.sub(r"healthCheck\s*=\s*\{[^}]*\}", "", txt)):
            t.f("S7", td.file, td.line, "a task definition must not override the image's command (the guard runs "
                                        "first)")

    # S8: IAM least privilege
    for n, d in t.data.get("aws_iam_policy_document", []):
        for st in d.children("statement"):
            acts = literal(st.attrs["actions"].expr) if "actions" in st.attrs else None
            res = st.attrs.get("resources")
            if not isinstance(acts, list):
                t.f("S8", st.file, st.line, f"aws_iam_policy_document.{n}: actions must be a literal list")
                continue
            for a in acts:
                if "*" in a or "?" in a:
                    t.f("S8", st.file, st.line, f"aws_iam_policy_document.{n}: action {a!r} (no wildcard action, "
                                                "partial ones included)")
            if res is not None and '"*"' in res.expr:
                if acts != ["ecr:GetAuthorizationToken"] and acts != ["sts:AssumeRole"]:
                    t.f("S8", st.file, st.line, f"aws_iam_policy_document.{n}: a \"*\" resource is allowed only for "
                                                "ecr:GetAuthorizationToken (the API requires it)")
            if any(a.startswith("s3:") for a in acts) and (
                    res is None or not re.fullmatch(r'\[\s*"\$\{aws_s3_bucket\.\w+\.arn\}/\$\{each\.key\}/\*"\s*\]',
                                                    res.expr.strip())
                    or not set(acts) <= {"s3:GetObject", "s3:PutObject"}):
                t.f("S8", st.file, st.line, f"aws_iam_policy_document.{n}: S3 only GetObject / PutObject, and only the "
                                            "one resource <bucket>/<service>/*")
            if any(a.startswith("kms:") for a in acts) and not any(
                    literal(c.attrs.get("variable", Attr("", '""', 0, "")).expr) == "kms:ViaService"
                    for c in st.children("condition")):
                t.f("S8", st.file, st.line, f"aws_iam_policy_document.{n}: KMS only through a service (kms:ViaService)")
    for n, b in t.res.get("aws_iam_role_policy", []) + t.res.get("aws_kms_key", []) + t.res.get("aws_s3_bucket_policy", []) \
            + t.res.get("aws_efs_file_system_policy", []):
        ptxt = (b.attrs.get("policy") or Attr("", "", 0, "")).expr
        if not ptxt.strip().startswith("jsonencode("):
            continue
        stmts = list(re.finditer(r"\{\s*Sid\s*=\s*\"([^\"]+)\"(.*?)\n\s*\}", ptxt, re.S))
        if not stmts or len(stmts) != len(re.findall(r"\bEffect\s*=", ptxt)):
            t.f("S8", b.file, b.line, f"{b.labels[0]}.{b.labels[1]}: every policy statement must carry a Sid (so the "
                                      "lint can read each one)")
        for sm in stmts:
            body = sm.group(2)
            if not re.search(r'Effect\s*=\s*"Allow"', body):
                continue
            am = re.search(r'Action\s*=\s*(\[[^\]]*\]|"[^"]*")', body)
            actions = re.findall(r'"([^"]*)"', am.group(1)) if am else []
            if not am or re.search(r'\bNotAction\b|\bNotResource\b|\bNotPrincipal\b', body):
                t.f("S8", b.file, b.line, f"statement {sm.group(1)}: an Allow names its Action literally (no NotAction / "
                                          "NotResource / NotPrincipal)")
                continue
            wild = [a for a in actions if "*" in a or "?" in a]
            if wild and not (sm.group(1) == "AccountAdministers" and actions == ["kms:*"]
                             and b.labels[0] == "aws_kms_key"):
                t.f("S8", b.file, b.line, f"statement {sm.group(1)}: a wildcard Allow action {wild} (only the key "
                                          "policy's AccountAdministers kms:*, AWS's default key policy, may)")
    for n, b in t.res.get("aws_iam_role", []):
        if "managed_policy_arns" in b.attrs or b.children("inline_policy") or "inline_policy" in b.attrs:
            t.f("S8", b.file, b.line, f"aws_iam_role.{n}: no managed_policy_arns or inline_policy on the role (only "
                                      "aws_iam_role_policy from a checked policy document)")
    for n, b in t.res.get("aws_iam_role_policy", []):
        pol = (b.attrs.get("policy") or Attr("", "", 0, "")).expr.strip()
        if not (re.fullmatch(r"data\.aws_iam_policy_document\.\w+(\[each\.key\])?\.json", pol)
                or pol.startswith("jsonencode(")):
            t.f("S8", b.file, b.line, f"aws_iam_role_policy.{n}: the policy must be a checked policy document")
    for rt in ("aws_iam_policy", "aws_iam_role_policy_attachment", "aws_iam_policy_attachment", "aws_iam_user"):
        for n, b in t.res.get(rt, []):
            t.f("S8", b.file, b.line, f"{rt}: only inline least-privilege role policies")

    # ---------------- P1
    tf_blocks = [b for b in t.top if b.type == "terraform"]
    if len(tf_blocks) != 1:
        t.f("P1", "deploy/aws", 0, "exactly one terraform block")
    for b in tf_blocks:
        rv = literal(b.attrs["required_version"].expr) if "required_version" in b.attrs else None
        if not (isinstance(rv, str) and re.fullmatch(r"= \d+\.\d+\.\d+", rv)):
            t.f("P1", b.file, b.line, f"required_version must be pinned exactly (= x.y.z), is {rv!r}")
        for rp in b.children("required_providers"):
            for name, a in rp.attrs.items():
                m = re.search(r'version\s*=\s*"([^"]*)"', a.expr)
                if not m or not re.fullmatch(r"= \d+\.\d+\.\d+", m.group(1)):
                    t.f("P1", a.file, a.line, f"provider {name} must be pinned exactly (= x.y.z)")
        if b.children("backend") or b.children("cloud"):
            t.f("P1", b.file, b.line, "no backend block: the bank names its state backend")
    for b in t.top:
        if b.type == "module":
            t.f("P1", b.file, b.line, "one root module: no sub-module")
        if b.type == "provider":
            rg = b.attrs.get("region")
            if rg is None or rg.expr.strip() != "var.region":
                t.f("R1", b.file, b.line, "the provider's region must be var.region (never a literal)")
    var("region", "R1", None, no_default=True)

    # ---------------- R1
    for rt in R1_TYPES:
        for n, b in t.res.get(rt, []):
            t.f("R1", b.file, b.line, f"{rt}: no cross-region copy (data residency)")
    for name, text in texts.items():
        for m in re.finditer(r"\b(replicate_source_db|copy_action|replica_regions|replication_configuration)\b", text):
            t.f("R1", f"deploy/aws/{name}", line_of(text, m.start()), f"{m.group(1)}: no cross-region copy")

    # ---------------- L1
    for rt, lst in t.res.items():
        if rt not in KNOWN_RESOURCES | R1_TYPES | N2_TYPES | REFUSED_TYPES:
            for n, b in lst:
                t.f("L1", b.file, b.line, f"resource type {rt} is not one this lint knows: add its checks or remove it")
    for dt, lst in t.data.items():
        if dt not in KNOWN_DATA:
            for n, b in lst:
                t.f("L1", b.file, b.line, f"data type {dt} is not one this lint knows: add its checks or remove it")

    # ---------------- L2
    ids = set(re.findall(r"^\|\s*([A-Z]\d+)\s*\|", doc, re.M))
    for cid in CHECK_IDS:
        if cid not in ids:
            t.f("L2", "docs/DEPLOYMENT-AWS.md", 0, f"check {cid} has no row in the document")
    for cid in sorted(ids - set(CHECK_IDS)):
        t.f("L2", "docs/DEPLOYMENT-AWS.md", 0, f"criterion {cid} has no check in this lint")


def lint(root):
    t = Tree(root).load()
    compose, start_period = check_catalogue(t)
    check_template(t, compose, start_period)
    return t.findings


# ============================================================ selftest

def _sub(path, old, new, count=1):
    def f(root):
        p = os.path.join(root, path)
        s = open(p, encoding="utf-8").read()
        if old not in s:
            raise AssertionError(f"selftest plant: {old!r} not in {path}")
        open(p, "w", encoding="utf-8").write(s.replace(old, new, count))
    return f


def _cat(mut):
    def f(root):
        p = os.path.join(root, "deploy", "aws", "services.json")
        d = json.load(open(p, encoding="utf-8"))
        mut(d["services"])
        json.dump(d, open(p, "w", encoding="utf-8"), indent=2)
    return f


def _add(path, text):
    def f(root):
        with open(os.path.join(root, path), "a", encoding="utf-8") as fh:
            fh.write(text)
    return f


PLANTS = {
    "C1": _sub("scripts/run-all.sh", "[limit-service]=8088", "[limit-service]=8098"),
    "C2": _cat(lambda s: s["copilot-service"].pop("memory")),
    "C3": _cat(lambda s: s["copilot-service"]["calls"].pop("RISK_SERVICE_URL")),
    "C4": _sub("docker-compose.yml", "    networks: [default, autoscoring-net]\n    depends_on: [config-service, origination-service]",
               "    networks: [default, autoscoring-net, aicam-net]\n    depends_on: [config-service, origination-service]"),
    "C5": _sub("gateway-service/src/main/resources/application.yml", "uri: ${COPILOT_SERVICE_URL:http://localhost:8087}",
               "uri: ${COPILOT2_SERVICE_URL:http://localhost:8087}"),
    "C6": _sub("docker/Dockerfile.autoscoring", "%s/api/health'", "%s/api/healthz'"),
    "C7": _cat(lambda s: s["copilot-service"]["environment"].update({"HELIX_FIELD_KEY": "x"})
               or s["copilot-service"]["secrets"].remove("HELIX_FIELD_KEY")),
    "C8": _cat(lambda s: s["copilot-service"]["environment"].update({"HELIX_NOTIFY_TEST_ENQUEUE_ENABLED": "true"})),
    "N1": _sub("deploy/aws/network.tf", "map_public_ip_on_launch = false", "map_public_ip_on_launch = true"),
    "N2": _add("deploy/aws/network.tf", '\nresource "aws_internet_gateway" "igw" {\n  vpc_id = aws_vpc.main.id\n}\n'),
    "N3": _sub("deploy/aws/locals.tf", '"secretsmanager", ', ""),
    "N4": _sub("deploy/aws/security.tf", "  referenced_security_group_id = aws_security_group.alb.id\n",
               '  cidr_ipv4                    = "10.0.0.0/8"\n'),
    "N5": _sub("deploy/aws/ecs.tf", "dns_name = each.key", 'dns_name = "${each.key}.svc"'),
    "E1": _sub("deploy/aws/alb.tf", "internal                   = true", "internal                   = var.alb_internal"),
    "E2": _sub("deploy/aws/alb.tf", 'protocol          = "HTTPS"', 'protocol          = "HTTP"'),
    "E3": _sub("deploy/aws/alb.tf", "drop_invalid_header_fields = true", "drop_invalid_header_fields = false"),
    "E4": _sub("deploy/aws/alb.tf", "idle_timeout               = 900", "idle_timeout               = 600"),
    "E5": _sub("deploy/aws/waf.tf", '          name = "SizeRestrictions_BODY"', '          name = "NoUserAgent_HEADER"'),
    "E6": _cat(lambda s: s["gateway-service"]["environment"].update({"HELIX_AUTH_MODE": "PERMISSIVE"})),
    "D1": _sub("deploy/aws/rds.tf", "multi_az                   = true", "multi_az                   = var.multi_az"),
    "D2": _sub("deploy/aws/rds.tf", 'value = "1"', 'value = "0"'),
    "D3": _cat(lambda s: s["copilot-service"]["environment"].update(
        {"HELIX_DB_URL": "jdbc:postgresql://{db_endpoint}:5432/helix"})),
    "D4": _add("deploy/aws/s3.tf", '\nresource "aws_s3_bucket_lifecycle_configuration" "dms" {\n  bucket = aws_s3_bucket.dms.id\n}\n'),
    "D5": _sub("deploy/aws/ecs.tf", "deployment_minimum_healthy_percent = 0", "deployment_minimum_healthy_percent = 50"),
    "D6": _sub("deploy/aws/rds.tf", 'value        = "500"', 'value        = "300"'),
    "D7": _sub("deploy/aws/kms.tf", "enable_key_rotation     = true", "enable_key_rotation     = false"),
    "S1": _cat(lambda s: s["copilot-service"].update({"desiredCount": 1})),
    "S2": _sub("deploy/aws/ecr.tf", '"IMMUTABLE"', '"MUTABLE"'),
    "S3": _add("deploy/aws/rds.tf", '\nresource "aws_secretsmanager_secret_version" "x" {\n  secret_id     = "x"\n'
                                   '  secret_string = "x"\n}\n'),
    "S4": _cat(lambda s: s["copilot-service"]["environment"].update({"HELIX_BUREAU_BASE_URL": "https://bureau.example.com"})),
    "S5": _sub("deploy/aws/ecs.tf", "enable_execute_command             = false\n  propagate_tags                     = \"SERVICE\"\n\n  deployment_circuit_breaker {\n    enable   = true\n    rollback = true\n  }\n\n  network_configuration {\n    subnets          = [for s in aws_subnet.private : s.id]\n    security_groups  = [aws_security_group.service[each.key].id]\n    assign_public_ip = false\n  }\n\n  # Service",
               "enable_execute_command             = true\n  propagate_tags                     = \"SERVICE\"\n\n  deployment_circuit_breaker {\n    enable   = true\n    rollback = true\n  }\n\n  network_configuration {\n    subnets          = [for s in aws_subnet.private : s.id]\n    security_groups  = [aws_security_group.service[each.key].id]\n    assign_public_ip = false\n  }\n\n  # Service"),
    "S6": _sub("deploy/aws/alb.tf", "path                = each.value.health", 'path                = "/"'),
    "S7": _sub("docker/Dockerfile.aicam", GUARD_COPY + "\n", ""),
    "S8": _sub("deploy/aws/iam.tf", 'actions   = ["s3:GetObject", "s3:PutObject"]', 'actions   = ["s3:*"]'),
    "P1": _sub("deploy/aws/versions.tf", 'version = "= 5.82.2"', 'version = "~> 5.82"'),
    "R1": _add("deploy/aws/s3.tf", '\nresource "aws_s3_bucket_replication_configuration" "dms" {\n  bucket = aws_s3_bucket.dms.id\n'
                                  '  role   = aws_iam_role.execution.arn\n}\n'),
    "L1": _add("deploy/aws/network.tf", '\nresource "aws_flow_log" "vpc" {\n  vpc_id = aws_vpc.main.id\n}\n'),
    "L2": _sub("docs/DEPLOYMENT-AWS.md", "| R1 |", "| R9 |"),
}


EXTRA_PLANTS = [
    ("S8", "managed policy on a role", _sub("deploy/aws/iam.tf", 'resource "aws_iam_role" "task" {\n',
                                            'resource "aws_iam_role" "task" {\n  managed_policy_arns = ["arn:aws:iam::aws:policy/AdministratorAccess"]\n')),
    ("S8", "partial wildcard action", _sub("deploy/aws/iam.tf", '["s3:GetObject", "s3:PutObject"]', '["s3:Get*", "s3:PutObject"]')),
    ("S8", "wider S3 resource beside the prefix", _sub("deploy/aws/iam.tf", 'resources = ["${aws_s3_bucket.dms.arn}/${each.key}/*"]',
                                                       'resources = ["${aws_s3_bucket.dms.arn}/${each.key}/*", "${aws_s3_bucket.dms.arn}/*"]')),
    ("S8", "list-form wildcard in a jsonencode Allow", _sub("deploy/aws/efs.tf", '["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]',
                                                            '["elasticfilesystem:*"]')),
    ("S7", "EFS mounted away from the guarded store", _sub("deploy/aws/ecs.tf", 'containerPath = "/data"', 'containerPath = "/srv"')),
    ("S7", "a module data directory outside the store", _cat(lambda s: s["aicam"]["environment"].update({"CAM_DATA_DIR": "/var/cam"}))),
]


def selftest():
    copy_paths = ["deploy/aws", "scripts/run-all.sh", "docker-compose.yml",
                  "gateway-service/src/main/resources/application.yml", "docker/Dockerfile.finextract",
                  "docker/Dockerfile.aicam", "docker/Dockerfile.autoscoring", "docker/module_single_writer.py",
                  "docs/DEPLOYMENT-AWS.md",
                  "scripts/airgap_check.py", "frontend/src", "frontend/index.html", "frontend/package.json",
                  "frontend/package-lock.json", "pom.xml"]
    fails = 0

    def fresh():
        tmp = tempfile.mkdtemp(prefix="helix-deploy-lint-")
        for p in copy_paths:
            src, dst = os.path.join(ROOT, p), os.path.join(tmp, p)
            if not os.path.exists(src):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.isdir(src):
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".terraform", "node_modules"))
            else:
                shutil.copy2(src, dst)
        for pom in [os.path.join(d, "pom.xml") for d in os.listdir(ROOT) if os.path.isfile(os.path.join(ROOT, d, "pom.xml"))]:
            os.makedirs(os.path.join(tmp, os.path.dirname(pom)), exist_ok=True)
            shutil.copy2(os.path.join(ROOT, pom), os.path.join(tmp, pom))
        return tmp

    tmp = fresh()
    base = lint(tmp)
    ok = not base
    fails += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  the shipped tree passes in a copy ({len(base)} findings)")
    for f in base[:10]:
        print(f"        {f[0]}:{f[1]}: {f[2]} {f[3]}")
    shutil.rmtree(tmp, ignore_errors=True)
    for cid in CHECK_IDS:
        plant = PLANTS.get(cid)
        if plant is None:
            print(f"  FAIL  {cid}: no plant")
            fails += 1
            continue
        tmp = fresh()
        try:
            plant(tmp)
            got = {f[2] for f in lint(tmp)}
        except Exception as e:
            got = {f"error: {e}"}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        ok = got == {cid}
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  plant {cid} fails exactly {cid}" + ("" if ok else f" (got {sorted(got)})"))
    for cid, what, plant in EXTRA_PLANTS:
        tmp = fresh()
        try:
            plant(tmp)
            got = {f[2] for f in lint(tmp)}
        except Exception as e:
            got = {f"error: {e}"}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        ok = got == {cid}
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  plant {cid} ({what}) fails exactly {cid}" + ("" if ok else f" (got {sorted(got)})"))
    total = len(CHECK_IDS) + 1 + len(EXTRA_PLANTS)
    print(f"check_deploy_templates selftest: {total - fails} passed, {fails} failed")
    return 0 if fails == 0 else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Offline lint of the AWS reference (deploy/aws) against "
                                             "docs/DEPLOYMENT-AWS.md")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--root", default=ROOT, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    findings = lint(a.root)
    if a.json:
        print(json.dumps({"checks": CHECK_IDS, "findings": [
            {"file": f, "line": n, "check": c, "reason": r} for f, n, c, r in findings]}, indent=1))
    else:
        for f, n, c, r in findings:
            print(f"{f}:{n}: {c} {r}")
        print(f"check_deploy_templates: {len(CHECK_IDS)} checks, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
