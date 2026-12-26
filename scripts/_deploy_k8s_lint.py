#!/usr/bin/env python3
"""
Offline lint of the Kubernetes reference (U5 lane b; docs/DEPLOYMENT-K8S.md). Standard library only: no helm, kubectl
or kubeconform binary, no YAML library, and no Go template is ever evaluated.

Run through the AWS lint's entry point, never on its own:

  python3 scripts/check_deploy_templates.py --k8s              # exit 0 clean, 1 with one `file:line: <id> <reason>` each
  python3 scripts/check_deploy_templates.py --k8s --selftest   # plants one failure per K id in a temporary copy
  python3 scripts/check_deploy_templates.py --k8s --json

How a render-free lint can be sound (docs/DEPLOYMENT-K8S.md section 2):
  1. values.yaml and files/services.json are strict JSON (JSON is YAML 1.2), read here with `json`.
  2. Every template is a pinned header and footer around a literal YAML skeleton. The header reads the catalogue with
     .Files.Get, ranges over its entries and applies at most one kind filter; the skeleton's only actions are a closed,
     per-file set of value actions and `include` lines.
  3. Every define in _helpers.tpl is pinned whole (whitespace-normalised) under the criterion it serves.
  4. A narrow block-YAML reader reads each skeleton, every action replaced by a sentinel. It refuses anchors, aliases,
     tags, merge keys, block scalars and flow collections other than {} / [].
So what the checks reason on (env, ports, replicas, probes, policies) is the catalogue's, and what binds the catalogue
to the rendered manifest is the pinned skeletons and defines, read here with a Python model of each define. It is a
CI guard against accidental drift, not a security boundary.

The catalogue checks KC1-KC8 are the AWS lint's own C1-C8 (check_catalogue), run on this chart's catalogue through a
duck-typed tree and relabelled: one rule, one owner. Nothing in check_deploy_templates.py is copied or changed.
"""
import json
import os
import re
import shutil
import sys
import tempfile

import check_deploy_templates as aws
from check_deploy_templates import (GUARD_COPY, MODULE_DOCKERFILES, REFUSED_CHARS, SECRET_SHAPE, SECRET_SHAPE_ALLOWED,
                                    _module_cmd, check_catalogue, guard_problems, guard_waits)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

K_CHECK_IDS = (["KC%d" % i for i in range(1, 10)] + ["KN%d" % i for i in range(1, 4)]
               + ["KE%d" % i for i in range(1, 5)] + ["KD%d" % i for i in range(1, 6)]
               + ["KS%d" % i for i in range(1, 10)] + ["KP1", "KL1", "KL2"])

CHART = "deploy/k8s/helix"
CAT_FILE = CHART + "/files/services.json"
AWS_CAT_FILE = "deploy/aws/services.json"
DOC = "docs/DEPLOYMENT-K8S.md"
CONTRACT = "helix.deploy.k8s-services/1"
TEMPLATE_FILES = ["_helpers.tpl", "serviceaccount.yaml", "service.yaml", "deployment.yaml", "deployment-module.yaml",
                  "pvc.yaml", "pdb.yaml", "networkpolicy.yaml", "ingress.yaml"]
CHART_FILES = (["Chart.yaml", "values.yaml", "values.schema.json", "files/services.json"]
               + ["templates/" + f for f in TEMPLATE_FILES])
KP1_NAMES = {"charts", "Chart.lock", "crds", "requirements.yaml", "requirements.lock"}

K_PLACEHOLDERS = {"{db_host}", "{object_store_endpoint}", "{object_store_bucket}", "{object_store_region}",
                  "{object_store_path_style}", "{ui_hostname}", "{api_hostname}", "{ingress_proxy_cidrs}", "{pod_cidrs}"}
DB_URL = "jdbc:postgresql://{db_host}:5432/helix?sslmode=require"
S3_KEY_SECRETS = ["HELIX_DMS_S3_ACCESS_KEY", "HELIX_DMS_S3_SECRET_KEY"]
DIGEST_PATTERN = "^[^@\\s]+@sha256:[0-9a-f]{64}$"
# KC9: the closed table of platform differences from deploy/aws/services.json, (AWS value, k8s value, reason). Every
# other environment pair is the AWS catalogue's, value for value.
DIFF_TABLE = {
    "HELIX_DMS_S3_CREDENTIALS": ("task-role", "static", "the task role is ECS-only; the store's other source is static"),
    "HELIX_DMS_S3_ENDPOINT": ("https://s3.{region}.amazonaws.com", "{object_store_endpoint}",
                              "the object store is the bank's, possibly on its premises"),
    "HELIX_DMS_S3_BUCKET": ("{dms_bucket}", "{object_store_bucket}", "the bank's bucket"),
    "HELIX_DMS_S3_REGION": ("{region}", "{object_store_region}", "the bank's store region"),
    "HELIX_DMS_S3_PATH_STYLE": ("false", "{object_store_path_style}", "an on-premises store often needs path style"),
    "HELIX_DB_URL": ("jdbc:postgresql://{db_endpoint}:5432/helix?sslmode=require", DB_URL, "the bank's database host"),
    "HELIX_GATEWAY_TRUSTED_PROXIES": ("{alb_subnet_cidrs}", "{ingress_proxy_cidrs}",
                                      "the ingress controller's addresses, not the ALB's subnets"),
    "HELIX_ALLOWED_ORIGINS": ("https://{ui_hostname}", "https://{ui_hostname}", "unchanged (a shared placeholder)"),
    "CAM_CPS_TRUSTED_CLIENTS": ("127.0.0.1/32,::1/128,{private_subnet_cidrs}", "127.0.0.1/32,::1/128,{pod_cidrs}",
                                "the pod CIDRs are the twin of the private subnets (NetworkPolicy is the boundary)"),
}

HEADER = ['{{- $cat := .Files.Get "files/services.json" | fromJson }}', '{{- range $name, $svc := $cat.services }}']
FILTERS = {"ne": '{{- if ne $svc.kind "MODULE" }}', "eq": '{{- if eq $svc.kind "MODULE" }}'}
FOOTER = "{{- end }}"
# Per template: a static document before the range, a range, its kind filter, the kinds of each part, and the id that
# owns a wrong filter (a filter decides which entries get the object).
TEMPLATES = {
    "serviceaccount.yaml": {"static": [], "ranged": ["ServiceAccount"], "filter": None, "fid": "KS8"},
    "service.yaml": {"static": [], "ranged": ["Service"], "filter": None, "fid": "KN2"},
    "deployment.yaml": {"static": [], "ranged": ["Deployment"], "filter": "ne", "fid": "KS1"},
    "deployment-module.yaml": {"static": [], "ranged": ["Deployment"], "filter": "eq", "fid": "KD4"},
    "pvc.yaml": {"static": [], "ranged": ["PersistentVolumeClaim"], "filter": "eq", "fid": "KD4"},
    "pdb.yaml": {"static": [], "ranged": ["PodDisruptionBudget"], "filter": "ne", "fid": "KD4"},
    "networkpolicy.yaml": {"static": ["NetworkPolicy"], "ranged": ["NetworkPolicy"], "filter": None, "fid": "KN1"},
    "ingress.yaml": {"static": ["Ingress"], "ranged": None, "filter": None, "fid": "KE1"},
}
_LBL = '"helix.labels" (dict "name" $name "kind" $svc.kind)'
_SEL = '"helix.selectorLabels" (dict "name" $name)'
_POD = ['"helix.podSecurity" $svc', '"helix.env" (dict "svc" $svc "Values" $.Values)', '"helix.resources" $svc',
        '"helix.containerSecurity" $svc', '"helix.probes" $svc']
INCLUDES = {
    "serviceaccount.yaml": {_LBL},
    "service.yaml": {_LBL, _SEL},
    "deployment.yaml": {_LBL, _SEL, *_POD},
    "deployment-module.yaml": {_LBL, _SEL, *_POD},
    "pvc.yaml": {_LBL},
    "pdb.yaml": {_LBL, _SEL},
    "networkpolicy.yaml": {_LBL, _SEL, '"helix.ingressRules" (dict "cat" $cat "name" $name "svc" $svc "Values" $.Values)',
                           '"helix.egressRules" (dict "svc" $svc "Values" $.Values)'},
    "ingress.yaml": {'"helix.ingressAnnotations" .'},
}
_IMG = 'include "helix.image" (dict "name" $name "Values" $.Values) | quote'
INLINE = {
    "serviceaccount.yaml": {"$name"},
    "service.yaml": {"$name", "$svc.port"},
    "deployment.yaml": {"$name", "$svc.port", "$svc.desiredCount", _IMG},
    "deployment-module.yaml": {"$name", "$svc.port", "$svc.store", _IMG},
    "pvc.yaml": {"$name", "$svc.storeSize | quote", "$.Values.storage.className | quote"},
    "pdb.yaml": {"$name"},
    "networkpolicy.yaml": {"$name"},
    "ingress.yaml": {".Values.hosts.ui | quote", ".Values.hosts.api | quote", ".Values.ingress.className | quote",
                     ".Values.ingress.tlsSecretName | quote"},
}
BANNED = [(r"\btpl\b", "tpl"), (r"\blookup\b", "lookup"), (r"\.Files\b", ".Files (only the header's catalogue read)"),
          (r"\.Capabilities\b", ".Capabilities"), (r"\.Release\b", ".Release"), (r"\.Chart\b", ".Chart")]
KINDS = {"ServiceAccount": "v1", "Service": "v1", "Deployment": "apps/v1", "PersistentVolumeClaim": "v1",
         "PodDisruptionBudget": "policy/v1", "NetworkPolicy": "networking.k8s.io/v1", "Ingress": "networking.k8s.io/v1"}
# Kinds a criterion refuses by name (reported once, under that criterion, never also as an unknown kind).
OWNED_KINDS = {"Secret": "KS3", "Role": "KS8", "ClusterRole": "KS8", "RoleBinding": "KS8", "ClusterRoleBinding": "KS8",
               "HorizontalPodAutoscaler": "KD4", "ServiceMonitor": "KS5", "PodMonitor": "KS5",
               "CustomResourceDefinition": "KP1"}
CHART_KEYS = {"apiVersion", "name", "description", "type", "version", "appVersion", "kubeVersion"}
KUBE_VERSION = ">=1.27.0-0"
MAX_SURGE = 1
INGRESS_RULES = [("ui", "frontend", 8080), ("api", "gateway-service", 8080)]
SPREADS = [
    {"maxSkew": 1, "topologyKey": "kubernetes.io/hostname", "whenUnsatisfiable": "DoNotSchedule",
     "labelSelector": {"matchLabels": "⟨include %s⟩" % _SEL}},
    {"maxSkew": 1, "topologyKey": "topology.kubernetes.io/zone", "whenUnsatisfiable": "ScheduleAnyway",
     "labelSelector": {"matchLabels": "⟨include %s⟩" % _SEL}},
]
LINK_SUFFIXES = ["_SERVICE_HOST", "_SERVICE_PORT", "_SERVICE_PORT_HTTP", "_PORT", "_PORT_{p}_TCP",
                 "_PORT_{p}_TCP_PROTO", "_PORT_{p}_TCP_PORT", "_PORT_{p}_TCP_ADDR"]
ENV_IMAGES = ["docker/Dockerfile.finextract", "docker/Dockerfile.aicam", "docker/Dockerfile.autoscoring",
              "docker/Dockerfile.service", "frontend/Dockerfile"]

# Every define of _helpers.tpl, pinned whole (compared with whitespace runs collapsed), under the criterion it serves.
DEFINE_PINS = {
    "helix.selectorLabels": ("KN1", r"""
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/part-of: helix
"""),
    "helix.labels": ("KN1", r"""
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/part-of: helix
app.kubernetes.io/component: {{ .kind | lower }}
"""),
    "helix.image": ("KS2", r"""
{{- $image := required (printf "images.%s is required: the image by digest" .name) (index .Values.images .name) -}}
{{- if not (regexMatch "^[^@\\s]+@sha256:[0-9a-f]{64}$" $image) -}}
{{- fail (printf "images.%s must be pinned by @sha256:<64 hex>" .name) -}}
{{- end -}}
{{- $image -}}
"""),
    "helix.env": ("KS3", r"""
{{- $v := .Values -}}
{{- range $name, $value := .svc.environment }}
- name: {{ $name }}
  value: {{ $value | replace "{db_host}" $v.database.host | replace "{object_store_endpoint}" $v.objectStore.endpoint | replace "{object_store_bucket}" $v.objectStore.bucket | replace "{object_store_region}" $v.objectStore.region | replace "{object_store_path_style}" $v.objectStore.pathStyle | replace "{ui_hostname}" $v.hosts.ui | replace "{api_hostname}" $v.hosts.api | replace "{ingress_proxy_cidrs}" (join "," $v.network.ingressProxyCidrs) | replace "{pod_cidrs}" (join "," $v.network.podCidrs) | quote }}
{{- end }}
{{- range $name, $url := .svc.calls }}
- name: {{ $name }}
  value: {{ $url | quote }}
{{- end }}
{{- range $secret := .svc.secrets }}
{{- $ref := required (printf "secrets.%s is required: a Secret name and key" $secret) (index $v.secrets $secret) }}
- name: {{ $secret }}
  valueFrom:
    secretKeyRef:
      name: {{ $ref.secretName | quote }}
      key: {{ $ref.key | quote }}
{{- end }}
"""),
    "helix.resources": ("KC9", r"""
requests:
  cpu: {{ printf "%dm" (div (mul (int64 .cpu) 1000) 1024) | quote }}
  memory: {{ printf "%dMi" (int64 .memory) | quote }}
limits:
  memory: {{ printf "%dMi" (int64 .memory) | quote }}
"""),
    "helix.podSecurity": ("KS5", r"""
seccompProfile:
  type: RuntimeDefault
{{- if eq .kind "UI" }}
runAsNonRoot: true
runAsUser: 101
{{- else if ne .kind "MODULE" }}
runAsNonRoot: true
runAsUser: 10001
{{- end }}
"""),
    "helix.containerSecurity": ("KS5", r"""
privileged: false
allowPrivilegeEscalation: false
readOnlyRootFilesystem: false
capabilities:
  drop:
    - ALL
"""),
    "helix.probes": ("KS6", r"""
startupProbe:
  httpGet:
    path: {{ .health }}
    port: http
    httpHeaders:
      - name: Host
        value: localhost
  periodSeconds: 10
  timeoutSeconds: 10
  failureThreshold: {{ if eq .kind "MODULE" }}60{{ else }}30{{ end }}
readinessProbe:
  httpGet:
    path: {{ .health }}
    port: http
    httpHeaders:
      - name: Host
        value: localhost
  periodSeconds: 30
  timeoutSeconds: 10
  failureThreshold: 10
livenessProbe:
  httpGet:
    path: {{ .health }}
    port: http
    httpHeaders:
      - name: Host
        value: localhost
  periodSeconds: 30
  timeoutSeconds: 10
  failureThreshold: 10
"""),
    "helix.edges": ("KN1", r"""
{{- $callee := .name -}}
{{- $callers := list -}}
{{- range $caller, $c := .cat.services -}}
{{- range $env, $url := $c.calls -}}
{{- if hasPrefix (printf "http://%s:" $callee) $url -}}
{{- $callers = append $callers $caller -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $callers | uniq | sortAlpha | join "," -}}
"""),
    "helix.peers": ("KN1", r"""
{{- range $peer := . }}
{{- if $peer }}
- podSelector:
    matchLabels:
      app.kubernetes.io/name: {{ $peer }}
      app.kubernetes.io/part-of: helix
{{- end }}
{{- end }}
"""),
    "helix.ingressRules": ("KN1", r"""
- from:
    {{- include "helix.peers" (splitList "," (include "helix.edges" (dict "cat" .cat "name" .name))) | nindent 4 }}
    {{- if or (eq .svc.kind "GATEWAY") (eq .svc.kind "UI") }}
    - namespaceSelector:
        matchLabels:
          {{- range $k, $val := .Values.network.ingressController.namespaceSelector }}
          {{ $k }}: {{ $val | quote }}
          {{- end }}
      podSelector:
        matchLabels:
          {{- range $k, $val := .Values.network.ingressController.podSelector }}
          {{ $k }}: {{ $val | quote }}
          {{- end }}
    {{- end }}
  ports:
    - protocol: TCP
      port: {{ .svc.port }}
"""),
    "helix.egressRules": ("KN1", r"""
{{- range $env, $url := .svc.calls }}
{{- $hostPort := splitList ":" (trimPrefix "http://" $url) }}
- to:
    {{- include "helix.peers" (list (index $hostPort 0)) | nindent 4 }}
  ports:
    - protocol: TCP
      port: {{ index $hostPort 1 }}
{{- end }}
- to:
    - namespaceSelector:
        matchLabels:
          {{- range $k, $val := .Values.network.dns.namespaceSelector }}
          {{ $k }}: {{ $val | quote }}
          {{- end }}
      podSelector:
        matchLabels:
          {{- range $k, $val := .Values.network.dns.podSelector }}
          {{ $k }}: {{ $val | quote }}
          {{- end }}
  ports:
    - protocol: UDP
      port: 53
    - protocol: TCP
      port: 53
{{- if eq .svc.kind "JAVA" }}
- to:
    {{- range $cidr := .Values.network.databaseCidrs }}
    - ipBlock:
        cidr: {{ $cidr | quote }}
    {{- end }}
  ports:
    - protocol: TCP
      port: 5432
- to:
    {{- range $cidr := .Values.network.objectStoreCidrs }}
    - ipBlock:
        cidr: {{ $cidr | quote }}
    {{- end }}
  ports:
    - protocol: TCP
      port: 443
{{- end }}
"""),
    "helix.ingressAnnotations": ("KE2", r"""
{{- toYaml .Values.ingress.annotations -}}
"""),
}
HELPERS_COMMENT = re.compile(r"\{\{-\s*/\*.*?\*/\s*-\}\}", re.S)


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def show(v):
    return json.dumps(v, sort_keys=True, ensure_ascii=False) if not isinstance(v, str) else repr(v)


# ============================================================ the narrow block-YAML reader

class YamlError(Exception):
    def __init__(self, line, msg):
        super().__init__(msg)
        self.line = line


_KEY = re.compile(r"^([A-Za-z0-9_.\-/⟨⟩«»$ ]+?|⟨include [^⟩]*⟩):(?:\s+(.*))?$")


def _scalar(s, n):
    s = s.strip()
    if s in ("{}",):
        return {}
    if s in ("[]",):
        return []
    if not s:
        return None
    if s[0] in "{[":
        raise YamlError(n, f"flow collection {s!r}: only {{}} and [] are read")
    if s[0] in "&*!|>%@`":
        raise YamlError(n, f"{s[0]!r} (an anchor, alias, tag, block scalar or reserved indicator) is refused")
    if s[0] == "'":
        if len(s) < 2 or not s.endswith("'"):
            raise YamlError(n, "unterminated single-quoted scalar")
        body = s[1:-1]
        if re.search(r"(?<!')'(?!')", body.replace("''", "")):
            raise YamlError(n, "unreadable single-quoted scalar")
        return body.replace("''", "'")
    if s[0] == '"':
        if len(s) < 2 or not s.endswith('"') or s.endswith('\\"'):
            raise YamlError(n, "unterminated double-quoted scalar")
        body = s[1:-1]
        if re.search(r'\\[^"\\]', body) or re.search(r'(?<!\\)"', body):
            raise YamlError(n, "a double-quoted scalar may escape only \\\" and \\\\")
        return body.replace('\\"', '"').replace("\\\\", "\\")
    if " #" in s:
        s = s.split(" #", 1)[0].rstrip()
    if ": " in s or s.endswith(":"):
        raise YamlError(n, f"a plain scalar holding ': ' is unreadable ({s!r})")
    if s in ("true", "false"):
        return s == "true"
    if s in ("null", "~"):
        return None
    if re.fullmatch(r"-?(0|[1-9][0-9]*)", s):
        return int(s)
    if re.fullmatch(r"(True|False|TRUE|FALSE|yes|no|Yes|No|YES|NO|on|off|On|Off|ON|OFF|y|n|Y|N)", s):
        raise YamlError(n, f"{s!r} is a YAML 1.1 boolean spelling: quote it or write true / false")
    return s


def parse_yaml(lines):
    """lines: [(lineno, raw)] of one document. Returns the tree (dict / list / scalar). A block sentinel line
    `⟨include NAME ARGS⟩` is a mapping value when it is a key's only child, else a mapping member (key, value None)."""
    rows = []
    for n, raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if "\t" in raw[:len(raw) - len(raw.lstrip())]:
            raise YamlError(n, "a tab in indentation")
        ind = len(raw) - len(raw.lstrip(" "))
        rows.append([n, ind, raw.strip()])
    if not rows:
        return None
    pos = [0]

    def node(indent):
        n, ind, text = rows[pos[0]]
        if text == "-" or text.startswith("- "):
            return seq(indent)
        if text.startswith("⟨include ") and text.endswith("⟩") and (pos[0] + 1 == len(rows)
                                                                    or rows[pos[0] + 1][1] < indent):
            pos[0] += 1
            return text
        return mapping(indent)

    def mapping(indent):
        out = {}
        while pos[0] < len(rows):
            n, ind, text = rows[pos[0]]
            if ind < indent:
                break
            if ind > indent:
                raise YamlError(n, "unexpected indentation")
            if text == "-" or text.startswith("- "):
                raise YamlError(n, "a sequence item where a mapping key was expected")
            if text.startswith("? ") or text.startswith("<<"):
                raise YamlError(n, "complex keys and merge keys are refused")
            if text.startswith("⟨include "):
                if text in out:
                    raise YamlError(n, f"{text} twice")
                out[text] = None
                pos[0] += 1
                continue
            m = _KEY.match(text)
            if not m:
                raise YamlError(n, f"unreadable line {text!r}")
            key, rest = m.group(1).strip(), m.group(2)
            if key in out:
                raise YamlError(n, f"key {key!r} twice in one mapping")
            pos[0] += 1
            if rest is None or rest.strip() == "" or rest.strip().startswith("#"):
                if pos[0] < len(rows) and rows[pos[0]][1] > indent:
                    out[key] = node(rows[pos[0]][1])
                elif pos[0] < len(rows) and rows[pos[0]][1] == indent and (
                        rows[pos[0]][2] == "-" or rows[pos[0]][2].startswith("- ")):
                    raise YamlError(rows[pos[0]][0], "a sequence must be indented under its key")
                else:
                    out[key] = None
            else:
                out[key] = _scalar(rest, n)
        return out

    def seq(indent):
        out = []
        while pos[0] < len(rows):
            n, ind, text = rows[pos[0]]
            if ind < indent:
                break
            if ind > indent:
                raise YamlError(n, "unexpected indentation")
            if not (text == "-" or text.startswith("- ")):
                break
            rest = text[1:].strip()
            if not rest:
                pos[0] += 1
                if pos[0] < len(rows) and rows[pos[0]][1] > indent:
                    out.append(node(rows[pos[0]][1]))
                else:
                    out.append(None)
            elif _KEY.match(rest) and not rest.startswith(("'", '"')):
                rows[pos[0]] = [n, indent + 2, rest]
                out.append(mapping(indent + 2))
            else:
                pos[0] += 1
                out.append(_scalar(rest, n))
        return out

    tree = node(rows[0][1])
    if pos[0] != len(rows):
        raise YamlError(rows[pos[0]][0], "unexpected content after the document's root")
    return tree


# ============================================================ a minimal JSON Schema reader (draft-07 subset)

def _resolve(schema, root):
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            raise ValueError(f"$ref {ref} is not local")
        node = root
        for part in ref[2:].split("/"):
            node = node[part]
        schema = node
        seen += 1
        if seen > 20:
            raise ValueError("$ref loop")
    return schema


def validate(inst, schema, root, path=""):
    """Errors [(path, reason)]: type, required, properties, additionalProperties, propertyNames, pattern, minLength,
    maxLength, minItems, uniqueItems, items, enum, anyOf, not, minProperties, $ref. Enough for this chart's schema."""
    s = _resolve(schema, root)
    errs = []
    if not isinstance(s, dict):
        return errs
    ty = s.get("type")
    types = {"object": dict, "array": list, "string": str, "boolean": bool}
    if ty in types and (not isinstance(inst, types[ty]) or (ty != "boolean" and isinstance(inst, bool))):
        return [(path, f"is not a{'n' if ty[0] in 'aeiou' else ''} {ty}")]
    if "enum" in s and inst not in s["enum"]:
        errs.append((path, f"{inst!r} is not one of {s['enum']}"))
    if "anyOf" in s and not any(not validate(inst, sub, root, path) for sub in s["anyOf"]):
        errs.append((path, f"{inst!r} matches none of the allowed shapes"))
    if "not" in s and not validate(inst, s["not"], root, path):
        errs.append((path, f"{inst!r} matches a refused shape"))
    if isinstance(inst, str):
        if "pattern" in s and not re.search(s["pattern"], inst):
            errs.append((path, f"{inst!r} does not match {s['pattern']}"))
        if len(inst) < s.get("minLength", 0):
            errs.append((path, "is shorter than %d" % s["minLength"]))
        if "maxLength" in s and len(inst) > s["maxLength"]:
            errs.append((path, "is longer than %d" % s["maxLength"]))
    if isinstance(inst, list):
        if len(inst) < s.get("minItems", 0):
            errs.append((path, "has fewer than %d items" % s["minItems"]))
        if s.get("uniqueItems") and len(set(map(json.dumps, inst))) != len(inst):
            errs.append((path, "repeats an item"))
        if "items" in s:
            for i, x in enumerate(inst):
                errs += validate(x, s["items"], root, f"{path}[{i}]")
    if isinstance(inst, dict):
        for r in s.get("required", []):
            if r not in inst:
                errs.append((f"{path}.{r}".lstrip("."), "is required"))
        if len(inst) < s.get("minProperties", 0):
            errs.append((path, "has fewer than %d properties" % s["minProperties"]))
        props = s.get("properties", {})
        for k, v in inst.items():
            p = f"{path}.{k}".lstrip(".")
            if "propertyNames" in s:
                for _, why in validate(k, s["propertyNames"], root, p):
                    errs.append((p, f"the key {why}"))
            if k in props:
                errs += validate(v, props[k], root, p)
            elif s.get("additionalProperties") is False:
                errs.append((p, "is not an allowed key"))
            elif isinstance(s.get("additionalProperties"), dict):
                errs += validate(v, s["additionalProperties"], root, p)
    return errs


def sub_schema(schema, *path):
    """The schema node of a property path (each step through properties, $refs resolved)."""
    node = _resolve(schema, schema)
    for p in path:
        node = _resolve(node.get("properties", {}).get(p, {}), schema)
    return node


OPEN_MAPS = {("properties", "ingress", "properties", "annotations"), ("definitions", "labelMap")}


def _schema_objects(node, path=()):
    """Every object node of a schema, with its path of keys (properties / definitions included)."""
    if isinstance(node, dict):
        if node.get("type") == "object" or "properties" in node:
            yield path, node
        for k, v in node.items():
            if k not in ("enum", "required"):
                yield from _schema_objects(v, path + (k,))
    elif isinstance(node, list):
        for i, x in enumerate(node):
            yield from _schema_objects(x, path + (str(i),))


def deep_merge(base, over):
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = deep_merge(base[k], v) if k in base else v
        return out
    return over


def sample_values(services, dns):
    """A bank's values file, as the self-test and the schema probes use it: every input given, sample hosts."""
    return {
        "images": {k: f"registry.bank.internal/helix/{k}@sha256:{'0' * 64}" for k in services},
        "hosts": {"ui": "helix.bank.internal", "api": "api.helix.bank.internal"},
        "ingress": {"className": "bank-ingress", "tlsSecretName": "helix-tls", "annotations": {}},
        "network": {"ingressController": {"namespaceSelector": {"kubernetes.io/metadata.name": "ingress"},
                                          "podSelector": {"app.kubernetes.io/name": "ingress-controller"}},
                    "ingressProxyCidrs": ["10.60.240.0/24"], "podCidrs": ["10.244.0.0/16"],
                    "databaseCidrs": ["10.60.10.0/24"], "objectStoreCidrs": ["10.60.20.0/24"], "dns": dns},
        "database": {"host": "helix-db.lint.bank.internal"},
        "objectStore": {"endpoint": "https://objects.lint.bank.internal", "bucket": "helix-dms-lint",
                        "region": "lint-region-1", "pathStyle": "true"},
        "secrets": {s: {"secretName": "helix-" + s.lower().replace("_", "-"), "key": "value"}
                    for s in sorted({x for v in services.values() for x in (v.get("secrets") or [])})},
        "storage": {"className": "bank-rwo"},
    }


DNS_DEFAULT = {"namespaceSelector": {"kubernetes.io/metadata.name": "kube-system"},
               "podSelector": {"k8s-app": "kube-dns"}}

K_SAMPLE = {"{db_host}": "helix-db.lint.bank.internal", "{object_store_endpoint}": "https://objects.lint.bank.internal",
            "{object_store_bucket}": "helix-dms-lint", "{object_store_region}": "lint-region-1",
            "{object_store_path_style}": "true", "{ui_hostname}": "helix.bank.internal",
            "{api_hostname}": "api.helix.bank.internal", "{ingress_proxy_cidrs}": "10.60.240.0/24",
            "{pod_cidrs}": "10.244.0.0/16"}


# ============================================================ the tree under check

def _no_dups(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"key {k!r} twice")
        out[k] = v
    return out


class K8sTree:
    """A duck-typed twin of check_deploy_templates.Tree: check_catalogue and guard_problems use only f / read /
    services."""

    def __init__(self, root):
        self.root = root
        self.findings = []
        self.cat = {"services": {}}
        self.values = None
        self.schema = None
        self.raw = {}         # chart-relative path -> text read with newline=''
        self.docs = {}        # template -> [(line, tree, part)] part "static" | "ranged"
        self.filters = {}     # template -> the filter it carries ("ne" / "eq" / None)
        self.defines = {}     # name -> body text

    def f(self, cid, file, line, reason):
        file = os.path.relpath(file, self.root) if os.path.isabs(file) else file
        self.findings.append((file, line or 0, cid, reason))

    def read(self, *parts):
        with open(os.path.join(self.root, *parts), encoding="utf-8") as fh:
            return fh.read()

    @property
    def services(self):
        return self.cat.get("services", {}) or {}


class _Relabel:
    """check_catalogue's C<n> findings as KC<n>, its catalogue file as this chart's."""

    def __init__(self, t):
        self.t = t
        self.services = t.services
        self.read = t.read

    def f(self, cid, file, line, reason):
        self.t.f("K" + cid, CAT_FILE if file == AWS_CAT_FILE else file, line, reason)


# ============================================================ loading

def load(t):
    base = os.path.join(t.root, "deploy", "k8s")
    if not os.path.isdir(base):
        t.f("KL1", "deploy/k8s", 0, "deploy/k8s is missing")
        return t
    found = set()
    for dirpath, dirnames, filenames in os.walk(base):
        rel_dir = os.path.relpath(dirpath, base)
        for d in sorted(dirnames):
            rel = os.path.normpath(os.path.join(rel_dir, d))
            if d in KP1_NAMES and rel_dir == "helix":
                t.f("KP1", f"deploy/k8s/{rel}", 0, f"{d}/: the chart has no subcharts or CRDs")
            elif d.startswith("."):
                t.f("KL1", f"deploy/k8s/{rel}", 0, f"{d}: no name starting with '.' under deploy/k8s")
            elif rel not in ("helix", "helix/files", "helix/templates"):
                t.f("KL1", f"deploy/k8s/{rel}", 0, f"{rel}/: deploy/k8s holds only the chart's files and templates "
                                                    "(a directory the lint does not read cannot be checked)")
        dirnames[:] = [d for d in dirnames if os.path.normpath(os.path.join(rel_dir, d)) in
                       ("helix", "helix/files", "helix/templates")]
        for name in sorted(filenames):
            rel = os.path.normpath(os.path.join(rel_dir, name))
            if rel.startswith("helix/") and rel[len("helix/"):] in CHART_FILES:
                found.add(rel[len("helix/"):])
            elif name in KP1_NAMES and rel_dir == "helix":
                t.f("KP1", f"deploy/k8s/{rel}", 0, f"{name}: the chart has no dependencies")
            elif name.startswith("."):
                t.f("KL1", f"deploy/k8s/{rel}", 0, f"{name}: no name starting with '.' under deploy/k8s (a "
                                                   ".helmignore decides which files Helm packages)")
            else:
                t.f("KL1", f"deploy/k8s/{rel}", 0, f"{rel}: not one of the chart's files (a file the lint does not "
                                                   "read cannot be checked)")
    for rel in CHART_FILES:
        p = os.path.join(base, "helix", rel)
        if rel not in found:
            t.f("KL1", f"{CHART}/{rel}", 0, f"{rel} is missing")
            continue
        try:
            raw = open(p, encoding="utf-8", newline="").read()
        except UnicodeDecodeError as e:
            t.f("KL1", f"{CHART}/{rel}", 1, f"{rel}: not UTF-8 ({e.reason} at byte {e.start})")
            continue
        bad = [m for m in REFUSED_CHARS.finditer(raw)]
        crlf = raw.find("\r\n")
        if bad or crlf >= 0:
            i = min([m.start() for m in bad] + ([crlf] if crlf >= 0 else []))
            t.f("KL1", f"{CHART}/{rel}", raw.count("\n", 0, i) + 1,
                f"{rel}: LF line ends only, no CR and no other control character or non-ASCII whitespace")
        if raw and not raw.endswith("\n"):
            t.f("KL1", f"{CHART}/{rel}", raw.count("\n") + 1, f"{rel}: the file must end with a newline")
        t.raw[rel] = raw
    for rel, attr in (("values.yaml", "values"), ("values.schema.json", "schema"), ("files/services.json", "cat")):
        if rel not in t.raw:
            continue
        try:
            setattr(t, attr, json.loads(t.raw[rel], object_pairs_hook=_no_dups))
        except ValueError as e:
            t.f("KL1", f"{CHART}/{rel}", 1, f"{rel} must be strict JSON (no comment, no YAML-only syntax, no repeated "
                                            f"key): {e}")
    if not isinstance(t.cat, dict) or not isinstance(t.cat.get("services"), dict):
        t.cat = {"services": {}}
    for rel in TEMPLATE_FILES:
        if "templates/" + rel in t.raw:
            if rel == "_helpers.tpl":
                read_helpers(t, t.raw["templates/" + rel])
            else:
                read_template(t, rel, t.raw["templates/" + rel])
    return t


_ACTION = re.compile(r"\{\{(.*?)\}\}")
_INCLUDE_LINE = re.compile(r'^\{\{-\s*include\s+("helix\.[A-Za-z]+"\s+.*?)\s*\|\s*nindent\s+(\d+)\s*\}\}$')


def _act(inner):
    return norm(inner.strip().lstrip("-").rstrip("-"))


def _banned(t, file, n, action):
    for rx, what in BANNED:
        if re.search(rx, action):
            t.f("KL1", file, n, f"{what} in an action ({{{{ {action} }}}}): never read the cluster, the release, "
                                "the chart's metadata, another file or a template string")


def _gateway_size_limits(gy):
    """The byte limits under helix.gateway.limits.size: max-bytes and every entry under routes (a literal
    integer or a ${VAR:<digits>} placeholder's default; the routes map binds to Map<String, Long>, so a literal
    is legal). Returns (sizes, unreadable keys)."""
    want, stack, sizes, unread = ("helix", "gateway", "limits", "size"), [], [], []
    for ln in gy.split("\n"):
        body = ln.split(" #", 1)[0].rstrip() if not ln.lstrip().startswith("#") else ""
        if not body.strip():
            continue
        m = re.match(r"^( *)([A-Za-z0-9_.-]+):(?:\s+(.*))?$", body)
        if not m:
            continue
        ind, key, val = len(m.group(1)), m.group(2), (m.group(3) or "").strip()
        while stack and stack[-1][0] >= ind:
            stack.pop()
        path = tuple(k for _, k in stack)
        if path == want and key == "max-bytes" or path == want + ("routes",):
            name = key if path == want else "routes." + key
            v = re.fullmatch(r"\$\{[A-Z0-9_]+:(\d+)\}|(\d+)", val.strip("'\""))
            if v:
                sizes.append(int(v.group(1) or v.group(2)))
            else:
                unread.append(name)
        if not val:
            stack.append((ind, key))
    return sizes, unread


def read_template(t, rel, raw):
    file = f"{CHART}/templates/{rel}"
    spec = TEMPLATES[rel]
    lines = raw.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    numbered = list(enumerate(lines, 1))
    for n, ln in numbered:
        if "{{" in ln and ln.count("{{") != ln.count("}}"):
            t.f("KL1", file, n, "an action spans lines: every action is on one line")
    static, ranged, filt = numbered, None, None
    if spec["ranged"] is not None:
        h = next((i for i in range(len(lines) - 1) if lines[i] == HEADER[0] and lines[i + 1] == HEADER[1]), None)
        if h is None:
            t.f("KL1", file, 0, "the pinned header (the catalogue read and the range over its entries) is missing")
            return
        static = numbered[:h]
        j = h + 2
        if j < len(lines) and lines[j] in FILTERS.values():
            filt = next(k for k, v in FILTERS.items() if v == lines[j])
            j += 1
        need = 2 if filt else 1
        tail = 0
        while tail < len(lines) - j and lines[len(lines) - 1 - tail] == FOOTER:
            tail += 1
        if tail != need:
            t.f("KL1", file, len(lines), f"the pinned footer is {need} `{FOOTER}` line(s) at the end of the file")
        ranged = numbered[j:len(lines) - min(tail, need)]
        if filt != spec["filter"]:
            t.f(spec["fid"], file, h + 3, f"the kind filter is {FILTERS.get(filt, 'none')!r}, want "
                                          f"{FILTERS.get(spec['filter'], 'none')!r} (which entries get this object)")
    t.filters[rel] = filt
    for n, ln in numbered:
        for m in _ACTION.finditer(ln):
            if ln == HEADER[0]:
                continue
            _banned(t, file, n, _act(m.group(1)))
    t.docs[rel] = []
    for part, rows in (("static", static), ("ranged", ranged)):
        if rows is None:
            continue
        if part == "static" and not spec["static"] and any(r.strip() for _, r in rows):
            t.f("KL1", file, rows[0][0], "nothing may precede the pinned header in this template")
            continue
        first = next(((n, ln) for n, ln in rows if ln.strip()), None)
        if first is not None and first[1] != "---" and (part == "ranged" or spec["static"]):
            # a part boundary is never a document boundary: without its own `---` a ranged part renders its
            # iterations (and the static document before it) as ONE document of repeated keys
            t.f("KL1", file, first[0], f"the {part} part must begin with a `---` line of its own (every document, "
                                       "and every iteration of the range, is separated by it)")
        out = []
        for n, ln in rows:
            s = ln.strip()
            if s.startswith("#") and "{{" in s:
                # a comment's action can trim the newline after it (`-}}`) and swallow the next skeleton line
                t.f("KL1", file, n, "an action on a comment line (a trim marker there hides the next line from the "
                                    "render while this reader still sees it)")
                continue
            m = _INCLUDE_LINE.match(s)
            if m:
                inc = norm(m.group(1))
                if inc not in INCLUDES[rel]:
                    t.f("KL1", file, n, f"include {inc} is not one of this template's includes")
                ind = len(ln) - len(ln.lstrip(" "))
                if int(m.group(2)) != ind:
                    t.f("KL1", file, n, f"nindent {m.group(2)} differs from the line's indentation {ind}")
                out.append((n, " " * ind + f"⟨include {inc}⟩"))
                continue
            if re.fullmatch(r"\{\{.*\}\}", s):
                t.f("KL1", file, n, f"a control action in the skeleton ({s}): only the pinned header, filter and "
                                    "footer, value actions and include lines")
                continue
            if "⟨" in ln or "«" in ln:
                t.f("KL1", file, n, "the characters ⟨ « are reserved for the reader")
            for a in _ACTION.findall(ln):
                if a[:1] == "-" or a[-1:] == "-":
                    t.f("KL1", file, n, f"{{{{{a}}}}}: a value action never trims (`{{{{-` / `-}}}}` join this line to "
                                        "its neighbour at render time); only the pinned header, filter, footer and "
                                        "include lines trim")
                if _act(a) not in INLINE[rel]:
                    t.f("KL1", file, n, f"{{{{ {_act(a)} }}}} is not one of this template's value actions")
            out.append((n, _ACTION.sub(lambda mm: "«" + _act(mm.group(1)) + "»", ln)))
        docs, cur, start = [], [], None
        for n, ln in out + [(None, "---")]:
            if ln == "---":
                if any(x.strip() for _, x in cur):
                    docs.append((start, cur))
                cur, start = [], None
                continue
            if ln.startswith("---") or ln.startswith("..."):
                t.f("KL1", file, n, "a document marker must be `---` alone")
                continue
            if start is None:
                start = n
            cur.append((n, ln))
        for start, dl in docs:
            try:
                tree = parse_yaml(dl)
            except YamlError as e:
                t.f("KL1", file, e.line, f"outside the YAML subset this lint reads: {e}")
                continue
            if not isinstance(tree, dict):
                t.f("KL1", file, start, "a document is a mapping")
                continue
            t.docs[rel].append((start, tree, part))
    # kinds
    for part in ("static", "ranged"):
        want = spec[part]
        if want is None:
            continue
        got = []
        for line, tree, p in t.docs[rel]:
            if p != part:
                continue
            kind, api = tree.get("kind"), tree.get("apiVersion")
            if kind in OWNED_KINDS:
                t.f(OWNED_KINDS[kind], file, line, f"kind {kind} is refused in the chart")
                continue
            if kind not in KINDS or api != KINDS[kind]:
                t.f("KL1", file, line, f"kind {kind} / apiVersion {api} is not one of the chart's closed kinds "
                                       f"({', '.join(f'{k} {v}' for k, v in KINDS.items())})")
                continue
            got.append(kind)
        if got != want:
            t.f("KL1", file, 0, f"the {part} part holds {got}, want {want}")


def read_helpers(t, raw):
    file = f"{CHART}/templates/_helpers.tpl"
    pos, depth, name, start = 0, 0, None, None
    for m in re.finditer(r"\{\{.*?\}\}", raw, re.S):
        inner = _act(m.group(0)[2:-2])
        word = inner.split()[0] if inner else ""
        n = raw.count("\n", 0, m.start()) + 1
        if depth == 0:
            gap = raw[pos:m.start()]
            if gap.strip():
                t.f("KL1", file, n, "text outside a define in _helpers.tpl")
            if HELPERS_COMMENT.fullmatch(m.group(0)):
                pos = m.end()
                continue
            if word != "define":
                t.f("KL1", file, n, f"only defines (and a comment) at the top of _helpers.tpl, not {{{{ {inner} }}}}")
                pos = m.end()
                continue
            mm = re.fullmatch(r'define "([^"]+)"', inner)
            name = mm.group(1) if mm else inner
            start, depth = m.end(), 1
            continue
        if "\n" in m.group(0):
            t.f("KL1", file, n, "an action spans lines inside a define")
        for rx, what in BANNED:
            if re.search(rx, inner):
                t.f("KL1", file, n, f"{what} in a define's action: never read the cluster, the release, the chart's "
                                    "metadata, another file or a template string")
        if word in ("if", "range", "with", "define", "block"):
            depth += 1
        elif word == "end":
            depth -= 1
            if depth == 0:
                if name in t.defines:
                    t.f("KL1", file, n, f"define {name} twice")
                t.defines[name] = raw[start:m.start()]
                pos = m.end()
    if depth != 0:
        t.f("KL1", file, 0, "a define is not closed")
    if raw[pos:].strip():
        t.f("KL1", file, 0, "text after the last define in _helpers.tpl")
    for name in t.defines:
        if name not in DEFINE_PINS:
            t.f("KL1", file, 0, f"define {name} is not one this lint pins: add its pin and criterion, or remove it")
    for name, (cid, body) in DEFINE_PINS.items():
        if name not in t.defines:
            t.f(cid, file, 0, f"define {name} is missing")
        elif norm(t.defines[name]) != norm(body):
            t.f(cid, file, 0, f"define {name} differs from its pin (docs/DEPLOYMENT-K8S.md {cid}): change the pin, "
                              "its criterion and its self-test plant together")


# ============================================================ models of the pinned defines

def edges(services, name):
    """helix.edges: the entries whose calls name `name` (sorted)."""
    return sorted({c for c, v in services.items() for u in (v.get("calls") or {}).values()
                   if str(u).startswith(f"http://{name}:")})


def callees(svc):
    out = []
    for u in (svc.get("calls") or {}).values():
        m = re.fullmatch(r"http://([a-z0-9-]+):(\d+)", str(u))
        out.append((m.group(1), int(m.group(2))) if m else (None, None))
    return out


def rendered_env(svc, sample=K_SAMPLE):
    """helix.env with sample values: environment (placeholders filled), then calls."""
    env = {}
    for k, v in (svc.get("environment") or {}).items():
        v = str(v)
        for ph, s in sample.items():
            v = v.replace(ph, s)
        env[k] = v
    env.update(svc.get("calls") or {})
    return env


def probe_budgets(t):
    """(startup budget for a module, for every other entry), read from the probes define as it stands."""
    body = t.defines.get("helix.probes", "")
    m = re.search(r"startupProbe:.*?periodSeconds:\s*(\d+).*?failureThreshold:\s*\{\{ if eq \.kind \"MODULE\" \}\}"
                  r"(\d+)\{\{ else \}\}(\d+)\{\{ end \}\}", body, re.S)
    if not m:
        return None, None
    return int(m.group(1)) * int(m.group(2)), int(m.group(1)) * int(m.group(3))


def doc_rows(t):
    try:
        text = t.read(*DOC.split("/"))
    except OSError:
        t.f("KL2", DOC, 0, "docs/DEPLOYMENT-K8S.md is missing")
        return "", {}
    return text, {m.group(1): m.group(2) for m in re.finditer(r"^\|\s*(K[A-Z]\d+)\s*\|(.*)$", text, re.M)}


def dockerfile_env(text):
    """The names every ENV instruction of a Dockerfile sets (continuations folded; KEY=VALUE or KEY VALUE)."""
    names, buf = set(), ""
    for ln in text.split("\n"):
        s = ln.rstrip()
        if buf or re.match(r"\s*ENV\s", s, re.I):
            buf += " " + s.rstrip("\\")
            if s.endswith("\\"):
                continue
            body = re.sub(r"^\s*ENV\s+", "", buf.strip(), flags=re.I)
            buf = ""
            toks = re.findall(r'(?:[^\s"\']+|"[^"]*"|\'[^\']*\')+', body)
            if toks and "=" not in toks[0]:
                names.add(toks[0])
            else:
                names.update(tk.split("=", 1)[0] for tk in toks if "=" in tk)
    return names


def _get(d, *path):
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    return d


def _ranged(t, rel, kind=None):
    return [(ln, tr) for ln, tr, p in t.docs.get(rel, []) if p == "ranged" and (kind is None or tr.get("kind") == kind)]


def _static(t, rel):
    return [(ln, tr) for ln, tr, p in t.docs.get(rel, []) if p == "static"]


# ============================================================ the K criteria

def check(t):
    svcs = t.services
    tf = lambda rel: f"{CHART}/templates/{rel}"  # noqa: E731
    try:
        aws_cat = json.loads(t.read("deploy", "aws", "services.json"))
    except (OSError, ValueError) as e:
        t.f("KC9", AWS_CAT_FILE, 0, f"the AWS catalogue is unreadable: {e}")
        aws_cat = {"services": {}}
    asv = aws_cat.get("services") or {}
    vok = isinstance(t.values, dict)  # an unreadable values.yaml is KL1's alone
    values = t.values if vok else {}
    schema = t.schema if isinstance(t.schema, dict) else {}
    doc, rows = doc_rows(t)
    mod_budget, other_budget = probe_budgets(t)

    # ---------------- KC1-KC8: the AWS lint's own catalogue rules on this catalogue
    compose, start_period = check_catalogue(_Relabel(t))

    # ---------------- KC9: parity with the AWS catalogue
    if t.cat.get("contract") != CONTRACT:
        t.f("KC9", CAT_FILE, 1, f"the catalogue's contract is not {CONTRACT}")
    if set(svcs) != set(asv):
        t.f("KC9", CAT_FILE, 0, f"the entries differ from {AWS_CAT_FILE}: only here {sorted(set(svcs) - set(asv))}, "
                                f"only there {sorted(set(asv) - set(svcs))}")
    for k in sorted(set(svcs) & set(asv)):
        v, a = svcs[k], asv[k]
        extra = {"store", "storeSize"} if v.get("kind") == "MODULE" else set()
        if set(v) != set(a) | extra:
            t.f("KC9", CAT_FILE, 0, f"{k}: fields {sorted(v)} differ from the AWS entry's {sorted(set(a) | extra)}")
        for fld in ("kind", "port", "health", "cpu", "memory", "poolSize", "calls", "callers"):
            if v.get(fld) != a.get(fld):
                t.f("KC9", CAT_FILE, 0, f"{k}: {fld} {show(v.get(fld))} differs from the AWS catalogue's "
                                        f"{show(a.get(fld))}")
        if v.get("kind") != "MODULE" and v.get("desiredCount") != a.get("desiredCount"):
            t.f("KC9", CAT_FILE, 0, f"{k}: desiredCount {v.get('desiredCount')} differs from the AWS catalogue's "
                                    f"{a.get('desiredCount')}")
        ve, ae = v.get("environment") or {}, a.get("environment") or {}
        if set(ve) != set(ae):
            t.f("KC9", CAT_FILE, 0, f"{k}: environment names differ from the AWS entry's: only here "
                                    f"{sorted(set(ve) - set(ae))}, only there {sorted(set(ae) - set(ve))}")
        for name in sorted(set(ve) & set(ae)):
            if name in DIFF_TABLE:
                aw, kw, _ = DIFF_TABLE[name]
                if ae[name] != aw or ve[name] != kw:
                    t.f("KC9", CAT_FILE, 0, f"{k}: {name} is {ve[name]!r} here and {ae[name]!r} on AWS; the closed "
                                            f"difference table says {kw!r} for {aw!r}")
            elif ve[name] != ae[name]:
                t.f("KC9", CAT_FILE, 0, f"{k}: {name} {ve[name]!r} differs from the AWS catalogue's {ae[name]!r} "
                                        "(not in the closed difference table)")
        want = list(a.get("secrets") or []) + (S3_KEY_SECRETS if v.get("kind") == "JAVA" else [])
        if list(v.get("secrets") or []) != want:
            t.f("KC9", CAT_FILE, 0, f"{k}: secrets {v.get('secrets')} differ from the AWS entry's plus the S3 keys "
                                    f"{want}")
    for k, v in svcs.items():
        if v.get("kind") == "MODULE":
            if not re.fullmatch(r"[1-9][0-9]*(Mi|Gi|Ti)", str(v.get("storeSize"))):
                t.f("KC9", CAT_FILE, 0, f"{k}: storeSize {v.get('storeSize')!r} is not a quantity (<n>Mi|Gi|Ti)")
            dfile = MODULE_DOCKERFILES.get(k)
            try:
                vols = re.findall(r"^VOLUME\s+(\S+)", t.read("docker", dfile), re.M) if dfile else []
            except OSError:
                vols = []
            if vols != [v.get("store")]:
                t.f("KC9", CAT_FILE, 0, f"{k}: store {v.get('store')!r} is not its Dockerfile's VOLUME {vols}")

    # ---------------- KN1: NetworkPolicies mirror the compose trust
    deny = _static(t, "networkpolicy.yaml")
    want_deny = {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
                 "spec": {"podSelector": {"matchLabels": {"app.kubernetes.io/part-of": "helix"}},
                          "policyTypes": ["Ingress", "Egress"]}}
    for ln, tr in deny:
        got = {k: tr.get(k) for k in tr if k != "metadata"}
        if got != want_deny or set(_get(tr, "metadata") or {}) - {"name", "labels"}:
            t.f("KN1", tf("networkpolicy.yaml"), ln, f"the default deny must be exactly {show(want_deny['spec'])} "
                                                     f"(both policy types, no rule), is {show(tr.get('spec'))}")
    for ln, tr in _ranged(t, "networkpolicy.yaml"):
        want = {"podSelector": {"matchLabels": "⟨include %s⟩" % _SEL}, "policyTypes": ["Ingress", "Egress"],
                "ingress": '⟨include "helix.ingressRules" (dict "cat" $cat "name" $name "svc" $svc "Values" '
                           '$.Values)⟩',
                "egress": '⟨include "helix.egressRules" (dict "svc" $svc "Values" $.Values)⟩'}
        if tr.get("spec") != want:
            t.f("KN1", tf("networkpolicy.yaml"), ln, f"each entry's policy spec must be exactly {show(want)}, is "
                                                     f"{show(tr.get('spec'))}")
        if _get(tr, "metadata", "name") != "«$name»":
            t.f("KN1", tf("networkpolicy.yaml"), ln, "each entry's policy is named by its entry")
    for k, v in svcs.items():
        peers = edges(svcs, k)
        if not peers and v.get("kind") not in ("GATEWAY", "UI"):
            t.f("KN1", CAT_FILE, 0, f"{k}: no entry calls it, so its policy would have an empty `from` (every "
                                    "source): remove the entry or give it a caller")
        if v.get("kind") == "MODULE" and peers != sorted(v.get("callers") or []):
            t.f("KN1", CAT_FILE, 0, f"{k}: the callers its policy admits {peers} differ from its catalogue callers "
                                    f"{sorted(v.get('callers') or [])}")
        for host, port in callees(v):
            if host is None or host not in svcs or svcs[host].get("port") != port:
                t.f("KN1", CAT_FILE, 0, f"{k}: a call that is not <entry>:<its port> cannot get an egress rule")
    for rel, raw in t.raw.items():
        for bad in ("0.0.0.0/0", "::/0"):
            if bad in raw:
                t.f("KN1", f"{CHART}/{rel}", raw.count("\n", 0, raw.index(bad)) + 1,
                    f"{bad} appears in the chart (no peer, schema default or example may name every address)")
        if rel.startswith("templates/") and rel != "templates/_helpers.tpl" and "ipBlock" in raw:
            t.f("KN1", f"{CHART}/{rel}", raw.count("\n", 0, raw.index("ipBlock")) + 1,
                "an ipBlock outside helix.egressRules: the only CIDR peers are the values' database and object store "
                "lists")
    if schema:
        for lst in ("ingressProxyCidrs", "podCidrs", "databaseCidrs", "objectStoreCidrs"):
            node = sub_schema(schema, "network", lst)
            for probe, ok in ((["0.0.0.0/0"], False), (["::/0"], False), (["10.0.0.0/00"], False),
                              (["10.0.0.0/0"], False), (["::/00"], False), ([], False), (["10.0.0.0/8"], True),
                              (["fd00:10::/64"], True)):
                if (not validate(probe, node, schema)) != ok:
                    t.f("KN1", f"{CHART}/values.schema.json", 0, f"network.{lst}: the schema "
                                                                 f"{'refuses' if ok else 'accepts'} {probe}")
        lm = _resolve({"$ref": "#/definitions/labelMap"}, schema)
        for probe, ok in (({"app": "x"}, True), ({"a b": "x"}, False), ({"a\nb": "x"}, False),
                          ({"app": "x" * 64}, False)):
            if (not validate(probe, lm, schema)) != ok:
                t.f("KN1", f"{CHART}/values.schema.json", 0, f"definitions.labelMap: the schema "
                                                             f"{'refuses' if ok else 'accepts'} {probe!r} (a selector "
                                                             "key or value renders unquoted into a policy)")
        for sel in ("ingressController", "dns"):
            for side in ("namespaceSelector", "podSelector"):
                if not validate({}, sub_schema(schema, "network", sel, side), schema):
                    t.f("KN1", f"{CHART}/values.schema.json", 0, f"network.{sel}.{side}: an empty selector (every "
                                                                 "namespace / pod) must be refused")
    for lst in ("ingressProxyCidrs", "podCidrs", "databaseCidrs", "objectStoreCidrs"):
        if vok and _get(values, "network", lst) != []:
            t.f("KN1", f"{CHART}/values.yaml", 0, f"network.{lst} has a default: the bank states it")
    if vok and _get(values, "network", "dns") != DNS_DEFAULT:
        t.f("KN1", f"{CHART}/values.yaml", 0, f"network.dns must default to exactly {show(DNS_DEFAULT)} (the one "
                                              "default the chart ships; the bank checks it against its cluster)")
    for sel in ("namespaceSelector", "podSelector"):
        if vok and _get(values, "network", "ingressController", sel) != {}:
            t.f("KN1", f"{CHART}/values.yaml", 0, f"network.ingressController.{sel} has a default: the bank states it")

    # ---------------- KN2: no host networking; every Service ClusterIP
    host_keys = ("hostNetwork", "hostPID", "hostIPC", "hostPort")

    def walk(node, path=""):
        if isinstance(node, dict):
            for k2, v2 in node.items():
                yield path + "." + k2, k2, v2
                yield from walk(v2, path + "." + k2)
        elif isinstance(node, list):
            for i, x in enumerate(node):
                yield from walk(x, f"{path}[{i}]")
    for rel, docs in t.docs.items():
        for ln, tr, _ in docs:
            for path, key, val in walk(tr):
                if key in host_keys:
                    t.f("KN2", tf(rel), ln, f"{path.lstrip('.')}: no {key}")
                if key == "type" and val in ("NodePort", "LoadBalancer", "ExternalName"):
                    t.f("KN2", tf(rel), ln, f"{path.lstrip('.')}: {val} is refused (ClusterIP only)")
                if key in ("externalIPs", "externalName", "nodePort", "loadBalancerIP"):
                    t.f("KN2", tf(rel), ln, f"{path.lstrip('.')}: no {key}")
    for ln, tr in _ranged(t, "service.yaml", "Service"):
        want = {"type": "ClusterIP", "selector": "⟨include %s⟩" % _SEL,
                "ports": [{"name": "http", "port": "«$svc.port»", "targetPort": "http", "protocol": "TCP"}]}
        if tr.get("spec") != want:
            t.f("KN2", tf("service.yaml"), ln, f"the Service spec must be exactly {show(want)}, is "
                                               f"{show(tr.get('spec'))}")
        if _get(tr, "metadata", "name") != "«$name»":
            t.f("KN2", tf("service.yaml"), ln, "each Service is named by its catalogue key (the callers' URLs)")

    # ---------------- KN3: URLs name entries, never the gateway or the UI
    for k, v in svcs.items():
        for env, url in (v.get("calls") or {}).items():
            m = re.fullmatch(r"http://([a-z0-9-]+):(\d+)", str(url))
            if not env.endswith("_SERVICE_URL") or not m or m.group(1) not in svcs \
                    or svcs[m.group(1)].get("port") != int(m.group(2)):
                t.f("KN3", CAT_FILE, 0, f"{k}: {env}={url} is not http://<catalogue key>:<its port>")
            elif svcs[m.group(1)].get("kind") in ("GATEWAY", "UI"):
                t.f("KN3", CAT_FILE, 0, f"{k}: {env} reaches {m.group(1)} (no entry calls the gateway or the UI)")
        for name, val in (v.get("environment") or {}).items():
            val = str(val)
            for h, hv in svcs.items():
                if hv.get("kind") in ("GATEWAY", "UI") and re.search(r"//%s(:|/|$)" % re.escape(h), val):
                    t.f("KN3", CAT_FILE, 0, f"{k}: {name} names {h} (no entry calls the gateway or the UI)")
            if ("{ui_hostname}" in val or "{api_hostname}" in val) and not (
                    v.get("kind") == "GATEWAY" and name == "HELIX_ALLOWED_ORIGINS"):
                t.f("KN3", CAT_FILE, 0, f"{k}: {name} names the ingress hosts (only the gateway's CORS origin may)")

    # ---------------- KE1 / KE2: the one Ingress
    ing = _static(t, "ingress.yaml")
    if len(ing) != 1:
        t.f("KE1", tf("ingress.yaml"), 0, f"exactly one Ingress, found {len(ing)}")
    for ln, tr in ing:
        spec = tr.get("spec") or {}
        if _get(tr, "metadata", "name") != "helix":
            t.f("KE1", tf("ingress.yaml"), ln, "the Ingress is named helix")
        if set(spec) - {"ingressClassName", "tls", "rules"}:
            t.f("KE1", tf("ingress.yaml"), ln, f"Ingress spec keys {sorted(set(spec) - {'ingressClassName', 'tls', 'rules'})}"
                                               " are refused (no defaultBackend)")
        want_rules = [{"host": f"«.Values.hosts.{h} | quote»", "http": {"paths": [
            {"path": "/", "pathType": "Prefix", "backend": {"service": {"name": svc, "port": {"number": port}}}}]}}
            for h, svc, port in INGRESS_RULES]
        if spec.get("rules") != want_rules:
            t.f("KE1", tf("ingress.yaml"), ln, f"the rules must be exactly the UI host to frontend:8080 and the API "
                                               f"host to gateway-service:8080, are {show(spec.get('rules'))}")
        want_tls = [{"hosts": ["«.Values.hosts.ui | quote»", "«.Values.hosts.api | quote»"],
                     "secretName": "«.Values.ingress.tlsSecretName | quote»"}]
        if spec.get("tls") != want_tls:
            t.f("KE2", tf("ingress.yaml"), ln, f"tls must cover both hosts with the values' secret, is "
                                               f"{show(spec.get('tls'))}")
        if spec.get("ingressClassName") != "«.Values.ingress.className | quote»":
            t.f("KE2", tf("ingress.yaml"), ln, "ingressClassName comes from values")
        if _get(tr, "metadata", "annotations") != '⟨include "helix.ingressAnnotations" .⟩':
            t.f("KE2", tf("ingress.yaml"), ln, "the annotations are exactly the helix.ingressAnnotations include")
    if schema:
        for path in (("hosts", "ui"), ("hosts", "api"), ("ingress", "className"), ("ingress", "tlsSecretName")):
            if not validate({"x": ""}, {"type": "object", "properties": {"x": sub_schema(schema, *path)}}, schema) \
                    or path[-1] not in sub_schema(schema, *path[:-1]).get("required", []):
                t.f("KE2", f"{CHART}/values.schema.json", 0, f"{'.'.join(path)} must be required and non-empty")
        ann = sub_schema(schema, "ingress", "annotations")
        if not validate({"nginx.ingress.kubernetes.io/configuration-snippet": "x"}, ann, schema) \
                or not validate({"a.example/server-Snippet": "x"}, ann, schema) \
                or validate({"nginx.ingress.kubernetes.io/proxy-read-timeout": "900"}, ann, schema):
            t.f("KE2", f"{CHART}/values.schema.json", 0, "ingress.annotations must refuse every key containing "
                                                         "'snippet' (any case) and accept the others")
    for h in ("ui", "api"):
        if vok and _get(values, "hosts", h) != "":
            t.f("KE2", f"{CHART}/values.yaml", 0, f"hosts.{h} has a default: the bank states it")
    for e in ("className", "tlsSecretName"):
        if vok and _get(values, "ingress", e) != "":
            t.f("KE2", f"{CHART}/values.yaml", 0, f"ingress.{e} has a default: the bank states it")
    if vok and _get(values, "ingress", "annotations") != {}:
        t.f("KE2", f"{CHART}/values.yaml", 0, "ingress.annotations has a default: the bank states it (a shipped "
                                              "annotation is merged into every install's Ingress)")

    # ---------------- KE3: the controller's duties, the read timeout pinned to the gateway's longest route
    gy = t.read("gateway-service", "src", "main", "resources", "application.yml")
    route_ms = [int(x) for x in re.findall(r"response-timeout:\s*(\d+)\s*$", gy, re.M)]
    dflt = re.search(r"response-timeout:\s*\$\{HELIX_GATEWAY_RESPONSE_TIMEOUT:(\d+)s\}", gy)
    longest = -(-max(route_ms + ([int(dflt.group(1)) * 1000] if dflt else []) or [0]) // 1000)
    row = rows.get("KE3", "")
    m = re.search(r"at least \*\*(\d+) s\*\*", row)
    if not m or int(m.group(1)) != longest:
        t.f("KE3", DOC, 0, f"the KE3 row must state the controller's read timeout as at least **{longest} s** (the "
                           f"gateway's longest route), states {m.group(1) + ' s' if m else 'none'}")
    for duty in ("plain HTTP", "TLS 1.2 or higher", "invalid header", "WAF", "X-Forwarded-For"):
        if duty not in row:
            t.f("KE3", DOC, 0, f"the KE3 row must state the controller's duty on {duty}")
    # the body size: nothing in front of the gateway may refuse a body the gateway accepts on any route
    sizes, unread = _gateway_size_limits(gy)
    for u in unread:
        t.f("KE3", "gateway-service/src/main/resources/application.yml", 0,
            f"helix.gateway.limits.size.{u} is not a whole number of bytes or a placeholder with one as its "
            f"default: the controller's body limit cannot be pinned to it")
    largest = -(-max(sizes or [0]) // (1024 * 1024))
    m = re.search(r"bodies up to [^*]*\*\*(\d+) MiB\*\*", row)
    if not sizes or not m or int(m.group(1)) != largest:
        t.f("KE3", DOC, 0, f"the KE3 row must state that the controller and the WAF admit request bodies up to "
                           f"**{largest} MiB** (the gateway's largest size limit), states "
                           f"{m.group(1) + ' MiB' if m else 'none'}")

    # ---------------- KE4: ENFORCED gateway, its trust, forwarded headers off on every JVM
    gws = [k for k, v in svcs.items() if v.get("kind") == "GATEWAY"]
    for g in gws:
        env = svcs[g].get("environment") or {}
        if env.get("HELIX_AUTH_MODE") != "ENFORCED":
            t.f("KE4", CAT_FILE, 0, f"{g}: HELIX_AUTH_MODE must be ENFORCED")
        if "HELIX_AUTH_SECRET" not in (svcs[g].get("secrets") or []) or "HELIX_AUTH_SECRET" not in (
                (svcs.get("config-service") or {}).get("secrets") or []):
            t.f("KE4", CAT_FILE, 0, f"{g}: HELIX_AUTH_SECRET must be a secret of the gateway and of config-service")
        if env.get("HELIX_GATEWAY_TRUSTED_PROXIES") != "{ingress_proxy_cidrs}":
            t.f("KE4", CAT_FILE, 0, f"{g}: HELIX_GATEWAY_TRUSTED_PROXIES must be {{ingress_proxy_cidrs}}")
        if env.get("HELIX_ALLOWED_ORIGINS") != "https://{ui_hostname}":
            t.f("KE4", CAT_FILE, 0, f"{g}: HELIX_ALLOWED_ORIGINS must be https://{{ui_hostname}}")
    for k, v in svcs.items():
        if v.get("kind") in ("JAVA", "GATEWAY") and (v.get("environment") or {}).get(
                "SERVER_FORWARD_HEADERS_STRATEGY") != "NONE":
            t.f("KE4", CAT_FILE, 0, f"{k}: SERVER_FORWARD_HEADERS_STRATEGY must be NONE (Spring Boot detects Kubernetes "
                                    "and would otherwise trust forwarded headers, bypassing the gateway's trusted "
                                    "proxies)")

    # ---------------- KD1: the database is the bank's, with no default
    if vok and _get(values, "database", "host") != "":
        t.f("KD1", f"{CHART}/values.yaml", 0, "database.host has a default: the bank states it")
    if schema:
        node = sub_schema(schema, "database", "host")
        if "host" not in sub_schema(schema, "database").get("required", []) or "default" in node \
                or "default" in (sub_schema(schema, "database").get("properties", {}).get("host") or {}) \
                or not validate("", node, schema):
            t.f("KD1", f"{CHART}/values.schema.json", 0, "database.host must be required, non-empty, with no default")
        if not validate("db?sslmode=disable", node, schema) or not validate("db:5432", node, schema) \
                or validate("helix-db.bank.internal", node, schema):
            t.f("KD1", f"{CHART}/values.schema.json", 0, "database.host must be a bare hostname (it is woven into "
                                                         "the JDBC URL)")
        if "databaseCidrs" not in sub_schema(schema, "network").get("required", []):
            t.f("KD1", f"{CHART}/values.schema.json", 0, "network.databaseCidrs must be required")
        if vok and not any(p == "database.host" for p, _ in validate(values, schema, schema)):
            t.f("KD1", f"{CHART}/values.yaml", 0, "an install without the bank's values must fail on database.host")

    # ---------------- KD2 / KD3: the store
    for k, v in svcs.items():
        if v.get("kind") != "JAVA":
            continue
        env = v.get("environment") or {}
        if env.get("HELIX_DB") != "postgres" or env.get("HELIX_DB_URL") != DB_URL or not env.get("HELIX_DB_USER") \
                or env.get("HELIX_DB_POOL_SIZE") != str(v.get("poolSize")):
            t.f("KD2", CAT_FILE, 0, f"{k}: HELIX_DB postgres, HELIX_DB_URL {DB_URL}, HELIX_DB_USER and "
                                    f"HELIX_DB_POOL_SIZE = poolSize ({v.get('poolSize')}) are required")
        if env.get("HELIX_DMS_STORE") != "s3" or env.get("HELIX_DMS_S3_CREDENTIALS") != "static" \
                or env.get("HELIX_DMS_S3_KEY_PREFIX") != f"{k}/" \
                or env.get("HELIX_DMS_S3_ENDPOINT") != "{object_store_endpoint}" \
                or not set(S3_KEY_SECRETS) <= set(v.get("secrets") or []):
            t.f("KD3", CAT_FILE, 0, f"{k}: the S3 store with static keys from secrets, key prefix {k}/ and the "
                                    "values' endpoint is required")
    if schema:
        ep = sub_schema(schema, "objectStore", "endpoint")
        if not validate("http://objects.bank.internal", ep, schema) or validate("https://objects.bank.internal", ep,
                                                                               schema):
            t.f("KD3", f"{CHART}/values.schema.json", 0, "objectStore.endpoint must be https://")
        if not validate("https://objects.bank.internal:9000", ep, schema):
            t.f("KD3", f"{CHART}/values.schema.json", 0, "objectStore.endpoint must name no port (the JAVA egress rule "
                                                         "allows the object store on 443 only)")
    for e in ("endpoint", "bucket", "region", "pathStyle"):
        if vok and _get(values, "objectStore", e) != "":
            t.f("KD3", f"{CHART}/values.yaml", 0, f"objectStore.{e} has a default: the bank states it")

    # ---------------- KD4: one replica, Recreate, a kept RWO claim per module
    for ln, tr in _ranged(t, "deployment-module.yaml", "Deployment"):
        spec = tr.get("spec") or {}
        if spec.get("replicas") != 1 or spec.get("strategy") != {"type": "Recreate"}:
            t.f("KD4", tf("deployment-module.yaml"), ln, f"a module runs replicas: 1 (a literal) with strategy "
                                                         f"Recreate, is replicas {show(spec.get('replicas'))}, "
                                                         f"strategy {show(spec.get('strategy'))}")
        if set(spec) != {"replicas", "strategy", "selector", "template"}:
            t.f("KD4", tf("deployment-module.yaml"), ln, f"a module Deployment's spec keys {sorted(spec)}")
        pod = _get(spec, "template", "spec") or {}
        if pod.get("volumes") != [{"name": "store", "persistentVolumeClaim": {"claimName": "«$name»-store"}}]:
            t.f("KD4", tf("deployment-module.yaml"), ln, "the pod's one volume is the claim <entry>-store")
        c = (pod.get("containers") or [{}])[0] if isinstance(pod.get("containers"), list) else {}
        if c.get("volumeMounts") != [{"name": "store", "mountPath": "«$svc.store»"}]:
            t.f("KD4", tf("deployment-module.yaml"), ln, "the container mounts the store at the catalogue's store")
    for ln, tr in _ranged(t, "pvc.yaml", "PersistentVolumeClaim"):
        want = {"accessModes": ["ReadWriteOnce"], "storageClassName": "«$.Values.storage.className | quote»",
                "resources": {"requests": {"storage": "«$svc.storeSize | quote»"}}}
        if tr.get("spec") != want:
            t.f("KD4", tf("pvc.yaml"), ln, f"the module claim spec must be exactly {show(want)}, is "
                                           f"{show(tr.get('spec'))}")
        md = tr.get("metadata") or {}
        if md.get("name") != "«$name»-store" or md.get("annotations") != {"helm.sh/resource-policy": "keep"}:
            t.f("KD4", tf("pvc.yaml"), ln, "the claim is <entry>-store with exactly the annotation "
                                           "helm.sh/resource-policy: keep (helm uninstall never deletes a store)")
    if mod_budget is not None and mod_budget < 600:
        t.f("KD4", tf("_helpers.tpl"), 0, f"a module's start-up budget {mod_budget} s is under 600 s")
    for k, a in asv.items():
        if a.get("kind") == "MODULE" and a.get("desiredCount") != 1:
            t.f("KD4", AWS_CAT_FILE, 0, f"{k}: the AWS catalogue runs {a.get('desiredCount')} tasks; the k8s chart "
                                        "models one replica; active/passive is not modelled here")
    for k, v in svcs.items():
        if v.get("kind") == "MODULE" and v.get("desiredCount") != 1:
            t.f("KD4", CAT_FILE, 0, f"{k}: a module's desiredCount is 1")
    if schema and (not validate("", sub_schema(schema, "storage", "className"), schema)
                   or not validate("Bank RWO", sub_schema(schema, "storage", "className"), schema)):
        t.f("KD4", f"{CHART}/values.schema.json", 0, "storage.className must refuse an empty or non-Kubernetes name")
    if vok and _get(values, "storage", "className") != "":
        t.f("KD4", f"{CHART}/values.yaml", 0, "storage.className has a default: the bank states it")

    # ---------------- KD5: the database connection floor, doc-pinned
    floor = sum((v.get("desiredCount", 0) + MAX_SURGE) * ((v.get("poolSize") or 0) + 1)
                for v in svcs.values() if v.get("kind") == "JAVA")
    m = re.search(r"\*\*(\d+)\*\* connections", rows.get("KD5", ""))
    if not m or int(m.group(1)) != floor:
        t.f("KD5", DOC, 0, f"the KD5 row must state the floor as **{floor}** connections (Σ over JAVA of "
                           f"(desiredCount + maxSurge) × (poolSize + 1)), states {m.group(1) if m else 'none'}")

    # ---------------- KS1: replicated, rolling, budgeted, spread
    for ln, tr in _ranged(t, "deployment.yaml", "Deployment"):
        spec = tr.get("spec") or {}
        if spec.get("replicas") != "«$svc.desiredCount»":
            t.f("KS1", tf("deployment.yaml"), ln, "replicas is the catalogue's desiredCount")
        if spec.get("strategy") != {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": MAX_SURGE,
                                                                               "maxUnavailable": 0}}:
            t.f("KS1", tf("deployment.yaml"), ln, f"strategy must be RollingUpdate, maxSurge {MAX_SURGE}, "
                                                  f"maxUnavailable 0, is {show(spec.get('strategy'))}")
        if set(spec) != {"replicas", "strategy", "selector", "template"}:
            t.f("KS1", tf("deployment.yaml"), ln, f"a Deployment's spec keys {sorted(spec)}")
        pod = _get(spec, "template", "spec") or {}
        if pod.get("topologySpreadConstraints") != SPREADS:
            t.f("KS1", tf("deployment.yaml"), ln, "the two topology spreads (hostname DoNotSchedule, zone "
                                                  "ScheduleAnyway) are required as pinned")
    for k, v in svcs.items():
        if v.get("kind") != "MODULE" and not (isinstance(v.get("desiredCount"), int) and v["desiredCount"] >= 2):
            t.f("KS1", CAT_FILE, 0, f"{k}: desiredCount {v.get('desiredCount')} (two or more)")
    for ln, tr in _ranged(t, "pdb.yaml", "PodDisruptionBudget"):
        if tr.get("spec") != {"maxUnavailable": 1, "selector": {"matchLabels": "⟨include %s⟩" % _SEL}}:
            t.f("KS1", tf("pdb.yaml"), ln, f"the PodDisruptionBudget is maxUnavailable 1 over the entry, is "
                                           f"{show(tr.get('spec'))}")
    if other_budget is not None and start_period is not None and other_budget < start_period:
        t.f("KS1", tf("_helpers.tpl"), 0, f"the start-up budget {other_budget} s is under compose's Java "
                                          f"start_period {start_period} s")

    # ---------------- the pod and container (KS2 / KS3 / KS5 / KS6 / KS7 / KS8 / KS9, and KN1 labels)
    pod_keys = {"serviceAccountName", "automountServiceAccountToken", "enableServiceLinks",
                "terminationGracePeriodSeconds", "securityContext", "containers"}
    owned_pod = {"hostNetwork", "hostPID", "hostIPC", "topologySpreadConstraints", "volumes"}
    cont_keys = {"name", "image", "imagePullPolicy", "ports", "env", "resources", "securityContext",
                 '⟨include "helix.probes" $svc⟩'}
    owned_cont = {"command", "args", "envFrom", "volumeMounts"}
    for rel in ("deployment.yaml", "deployment-module.yaml"):
        for ln, tr in _ranged(t, rel, "Deployment"):
            spec = tr.get("spec") or {}
            if _get(tr, "metadata") != {"name": "«$name»", "labels": "⟨include %s⟩" % _LBL} \
                    or spec.get("selector") != {"matchLabels": "⟨include %s⟩" % _SEL} \
                    or _get(spec, "template", "metadata") != {"labels": "⟨include %s⟩" % _LBL}:
                t.f("KN1", tf(rel), ln, "the Deployment's name, labels, selector and pod labels are the pinned "
                                        "includes (the policies select on them)")
            pod = _get(spec, "template", "spec") or {}
            if pod.get("serviceAccountName") != "«$name»" or pod.get("automountServiceAccountToken") is not False:
                t.f("KS8", tf(rel), ln, "the pod runs as its entry's own ServiceAccount with "
                                        "automountServiceAccountToken: false")
            if pod.get("enableServiceLinks") is not False:
                t.f("KS9", tf(rel), ln, "the pod must set enableServiceLinks: false (a Service named autoscoring "
                                        "injects AUTOSCORING_PORT=tcp://..., which overrides the image's ENV)")
            if pod.get("securityContext") != '⟨include "helix.podSecurity" $svc⟩':
                t.f("KS5", tf(rel), ln, "the pod securityContext is the helix.podSecurity include")
            if pod.get("terminationGracePeriodSeconds") != 60:
                t.f("KS5", tf(rel), ln, "terminationGracePeriodSeconds is 60")
            extra = set(pod) - pod_keys - owned_pod
            if extra or (pod_keys - set(pod)) - {"enableServiceLinks", "serviceAccountName",
                                                  "automountServiceAccountToken"}:
                t.f("KS5", tf(rel), ln, f"pod spec keys: refused {sorted(extra)}, missing "
                                        f"{sorted((pod_keys - set(pod)) - {'enableServiceLinks', 'serviceAccountName', 'automountServiceAccountToken'})}")
            if rel == "deployment.yaml" and "volumes" in pod:
                t.f("KS5", tf(rel), ln, "a replicated pod mounts no volume")
            if rel == "deployment-module.yaml" and "topologySpreadConstraints" in pod:
                t.f("KD4", tf(rel), ln, "a module pod (one replica) states no spread")
            cs = pod.get("containers")
            if not isinstance(cs, list) or len(cs) != 1 or not isinstance(cs[0], dict):
                t.f("KS5", tf(rel), ln, "exactly one container")
                continue
            c = cs[0]
            ck = set(c) - owned_cont
            want_ck = cont_keys
            if ck != want_ck:
                t.f("KS5", tf(rel), ln, f"container keys: refused {sorted(ck - want_ck)}, missing "
                                        f"{sorted(want_ck - ck)}")
            if rel == "deployment.yaml" and "volumeMounts" in c:
                t.f("KS5", tf(rel), ln, "a replicated container mounts no volume")
            if c.get("name") != "«$name»":
                t.f("KS5", tf(rel), ln, "the container is named by its entry")
            if c.get("ports") != [{"name": "http", "containerPort": "«$svc.port»", "protocol": "TCP"}]:
                t.f("KS5", tf(rel), ln, f"exactly one container port, named http, on the entry's port, is "
                                        f"{show(c.get('ports'))}")
            if c.get("securityContext") != '⟨include "helix.containerSecurity" $svc⟩':
                t.f("KS5", tf(rel), ln, "the container securityContext is the helix.containerSecurity include")
            if c.get("image") != "«%s»" % _IMG or c.get("imagePullPolicy") != "IfNotPresent":
                t.f("KS2", tf(rel), ln, "image is exactly the helix.image include, imagePullPolicy IfNotPresent")
            if "envFrom" in c:
                t.f("KS3", tf(rel), ln, "no envFrom: every variable is the catalogue's, through helix.env")
            if c.get("env") != '⟨include "helix.env" (dict "svc" $svc "Values" $.Values)⟩':
                t.f("KS3", tf(rel), ln, "env is exactly the helix.env include over the catalogue")
            if c.get("resources") != '⟨include "helix.resources" $svc⟩':
                t.f("KC9", tf(rel), ln, "resources are exactly the helix.resources include (the ECS units)")
            if '⟨include "helix.probes" $svc⟩' not in c:
                t.f("KS6", tf(rel), ln, "the three probes are the helix.probes include")
            if "command" in c or "args" in c:
                t.f("KS7" if rel == "deployment-module.yaml" else "KS5", tf(rel), ln,
                    "no command or args: the image's CMD runs (for a module, its single-writer guard)")
            if rel == "deployment.yaml" and "volumeMounts" not in c and "volumes" in pod:
                pass

    # ---------------- KS2: images by digest only
    if vok and values.get("images") != {}:
        t.f("KS2", f"{CHART}/values.yaml", 0, f"images must be {{}} (the bank states every digest), is "
                                              f"{show(values.get('images'))}")
    if schema:
        node = sub_schema(schema, "images")
        if sorted(node.get("required", [])) != sorted(svcs) or node.get("additionalProperties") is not False:
            t.f("KS2", f"{CHART}/values.schema.json", 0, "images must require exactly the fourteen entries")
        for k in svcs:
            p = _resolve(node.get("properties", {}).get(k, {}), schema)
            if p.get("pattern") != DIGEST_PATTERN or p.get("type") != "string":
                t.f("KS2", f"{CHART}/values.schema.json", 0, f"images.{k} must match {DIGEST_PATTERN}")

    # ---------------- KS3: secrets by reference only
    union = sorted({s for v in svcs.values() for s in (v.get("secrets") or [])})
    if schema:
        node = sub_schema(schema, "secrets")
        if sorted(node.get("required", [])) != union or node.get("additionalProperties") is not False \
                or sorted(node.get("properties", {})) != union:
            t.f("KS3", f"{CHART}/values.schema.json", 0, f"secrets must require exactly the catalogue's secret names "
                                                         f"{union}")
    if schema:
        sn = _resolve(_resolve({"$ref": "#/definitions/secretRef"}, schema).get("properties", {}).get("secretName", {}),
                      schema)
        if not validate("Helix_Secret", sn, schema) or not validate("", sn, schema) \
                or validate("helix-auth-secret", sn, schema):
            t.f("KS3", f"{CHART}/values.schema.json", 0, "a secret reference's secretName must be a Kubernetes name")
    if vok and values.get("secrets") != {}:
        t.f("KS3", f"{CHART}/values.yaml", 0, "secrets must be {} (the bank names each Secret and key)")
    for k, v in svcs.items():
        # the helix.env define renders each name unquoted: a name that is not an env name renders further entries
        if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", k):
            t.f("KS3", CAT_FILE, 0, f"{k!r}: a catalogue key is a Kubernetes name")
        for name in list(v.get("environment") or {}) + list(v.get("calls") or {}) + list(v.get("secrets") or []):
            if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", str(name)):
                t.f("KS3", CAT_FILE, 0, f"{k}: {name!r} is not an environment variable name ([A-Z_][A-Z0-9_]*)")
        both = set(v.get("calls") or {}) & set(v.get("environment") or {})
        if both:
            t.f("KS3", CAT_FILE, 0, f"{k}: {sorted(both)} in both calls and environment (one env name twice)")
        for s in v.get("secrets") or []:
            if s in (v.get("environment") or {}) or s in (v.get("calls") or {}):
                t.f("KS3", CAT_FILE, 0, f"{k}: {s} is a secret and a literal value")
    for rel, raw in t.raw.items():
        if rel.startswith("templates/"):
            for n, ln in enumerate(raw.split("\n"), 1):
                m = re.match(r"\s*-?\s*name:\s*([A-Z][A-Z0-9_]*)\s*$", ln)
                if m and SECRET_SHAPE.search(m.group(1)) and m.group(1) not in SECRET_SHAPE_ALLOWED:
                    t.f("KS3", f"{CHART}/{rel}", n, f"{m.group(1)}: a secret-shaped variable is never written in a "
                                                    "template")

    # ---------------- KS4: the rendered environment passes the air-gap self-check
    sys.path.insert(0, os.path.join(t.root, "scripts"))
    try:
        import importlib
        ac = importlib.import_module("airgap_check")
        importlib.reload(ac)
    except Exception as e:  # noqa: BLE001
        t.f("KS4", "scripts/airgap_check.py", 0, f"airgap_check could not be imported: {e}")
        ac = None
    finally:
        sys.path.pop(0)
    internal = {re.sub(r"^https://", "", K_SAMPLE["{object_store_endpoint}"]), K_SAMPLE["{db_host}"]} | set(svcs)
    for k, v in svcs.items():
        unknown = set(re.findall(r"\{[a-z_]+\}", " ".join(map(str, (v.get("environment") or {}).values())))) \
            - K_PLACEHOLDERS
        if unknown:
            t.f("KS4", CAT_FILE, 0, f"{k}: unknown placeholder(s) {sorted(unknown)}")
        if ac is not None:
            for row in ac.run(rendered_env(v), internal).failed():
                t.f("KS4", CAT_FILE, 0, f"{k}: airgap_check {row['check']} fails: {row['title']} "
                                        f"({row.get('detail', '')})")

    # ---------------- KS5: no metrics
    for k, v in svcs.items():
        for name in (v.get("environment") or {}):
            if name == "HELIX_METRICS_SCRAPE_PORT" or name.startswith("MANAGEMENT_ENDPOINTS_WEB_EXPOSURE"):
                t.f("KS5", CAT_FILE, 0, f"{k}: {name} would expose metrics")

    # ---------------- KS6: probes on the health path, port http, Host: localhost in every allowed list
    hosts = re.findall(r"- name: Host\s+value: (\S+)", t.defines.get("helix.probes", ""))
    if len(hosts) != 3:
        t.f("KS6", tf("_helpers.tpl"), 0, f"each of the three probes carries httpHeaders Host (found {len(hosts)})")
    for k, v in svcs.items():
        allowed = (v.get("environment") or {}).get("CPS_AUTOSCORING_ALLOWED_HOSTS")
        if allowed is not None:
            for h in set(hosts):
                if h not in [x.strip() for x in allowed.split(",")]:
                    t.f("KS6", CAT_FILE, 0, f"{k}: the probes' Host {h} is not in CPS_AUTOSCORING_ALLOWED_HOSTS "
                                            f"({allowed}): the pod would never be ready (421 bad_host)")
    if mod_budget is None:
        t.f("KS6", tf("_helpers.tpl"), 0, "the start-up budget is unreadable from helix.probes")

    # ---------------- KS7: each module runs under the single-writer guard on its store
    if not os.path.isfile(os.path.join(t.root, "docker", "module_single_writer.py")):
        t.f("KS7", "docker/module_single_writer.py", 0, "the module single-writer guard is missing")
    waits = guard_waits(t)
    for k, v in svcs.items():
        if v.get("kind") != "MODULE":
            continue
        dfile = MODULE_DOCKERFILES.get(k)
        if dfile is None:
            t.f("KS7", CAT_FILE, 0, f"{k}: no module Dockerfile is known for it")
            continue
        for problem in guard_problems(t, dfile):
            t.f("KS7", f"docker/{dfile}", 0, f"{k}: {problem}")
        cmd = _module_cmd(t, dfile)[2] or []
        st = cmd[3] if len(cmd) > 3 else None
        if v.get("store") != st:
            t.f("KS7", CAT_FILE, 0, f"{k}: the pod mounts the store at {v.get('store')}, the guard locks {st}")
        for name, val in (v.get("environment") or {}).items():
            if re.search(r"(_DIR|_DB|_ROOT|_PATH|_DATABASE_URL|_LOG|_STORE)$", name):
                path = re.sub(r"^sqlite:///", "", str(val))
                if not st or not (path == st or path.startswith(st.rstrip("/") + "/")):
                    t.f("KS7", CAT_FILE, 0, f"{k}: {name}={val} is outside the guarded store {st}")
        w = waits.get(k)
        if w is None or mod_budget is None or w > mod_budget:
            t.f("KS7", f"docker/{dfile}", 0, f"{k}: the guard's wait {w} s must be at most the module start-up "
                                             f"budget {mod_budget} s")
    if GUARD_COPY not in t.read("docker", "Dockerfile.autoscoring"):
        pass  # guard_problems reports a missing COPY line

    # ---------------- KS8: one ServiceAccount per entry, no API token, no role
    for ln, tr in _ranged(t, "serviceaccount.yaml", "ServiceAccount"):
        if tr.get("automountServiceAccountToken") is not False or _get(tr, "metadata", "name") != "«$name»" \
                or set(tr) != {"apiVersion", "kind", "metadata", "automountServiceAccountToken"}:
            t.f("KS8", tf("serviceaccount.yaml"), ln, "one ServiceAccount per entry, named by it, with "
                                                      "automountServiceAccountToken: false and nothing else")

    # ---------------- KS9: the service-link hazard, computed
    names = set()
    for k, v in svcs.items():
        key = re.sub(r"[^A-Z0-9]", "_", k.upper())
        for sfx in LINK_SUFFIXES:
            names.add(key + sfx.format(p=v.get("port")))
    image_env = set()
    for p in ENV_IMAGES:
        try:
            image_env |= dockerfile_env(t.read(*p.split("/")))
        except OSError:
            t.f("KS9", p, 0, "unreadable")
    cat_names = {n for v in svcs.values() for n in list(v.get("environment") or {}) + list(v.get("secrets") or [])
                 + list(v.get("calls") or {})}
    collisions = names & (image_env | cat_names)
    row = rows.get("KS9", "")
    m = re.search(r"Listed collisions: (.*?)\.(?:\s|$)", row)
    listed = set(re.findall(r"`([A-Z0-9_]+)`", m.group(1))) if m and m.group(1).strip() != "none" else set()
    if not m:
        t.f("KS9", DOC, 0, "the KS9 row must end with `Listed collisions: ...` (or `none`)")
    elif listed != collisions:
        t.f("KS9", DOC, 0, f"the Service-link collisions are {sorted(collisions)}; the KS9 row lists {sorted(listed)}"
                           " (an unlisted collision, or a listed one that no longer exists)")
    for k in svcs:
        if k.startswith("helix-deployment-"):
            t.f("KS9", CAT_FILE, 0, f"{k}: no catalogue key begins helix-deployment- (its Service, named by the key, "
                                    "would inject HELIX_DEPLOYMENT_*, a deployment default's property name)")
    for rel, docs in t.docs.items():
        for ln, tr, _ in docs:
            nm = str(_get(tr, "metadata", "name") or "")
            if nm.startswith("helix-deployment-"):
                t.f("KS9", tf(rel), ln, f"{nm}: no object name begins helix-deployment- (a Service of that name "
                                        "injects HELIX_DEPLOYMENT_*, a deployment default's property name)")

    # ---------------- KP1: the chart pins
    try:
        chart = parse_yaml(list(enumerate(t.raw.get("Chart.yaml", "").split("\n"), 1)))
    except YamlError as e:
        t.f("KP1", f"{CHART}/Chart.yaml", e.line, f"Chart.yaml is outside the YAML subset: {e}")
        chart = {}
    if "{{" in t.raw.get("Chart.yaml", ""):
        t.f("KP1", f"{CHART}/Chart.yaml", 0, "Chart.yaml holds no action")
    if not isinstance(chart, dict) or set(chart) != CHART_KEYS:
        t.f("KP1", f"{CHART}/Chart.yaml", 0, f"Chart.yaml keys must be exactly {sorted(CHART_KEYS)} (no "
                                             f"dependencies), are {sorted(chart) if isinstance(chart, dict) else chart}")
    else:
        if chart.get("apiVersion") != "v2" or chart.get("name") != "helix" or chart.get("type") != "application" \
                or chart.get("kubeVersion") != KUBE_VERSION or not isinstance(chart.get("appVersion"), str) \
                or not re.fullmatch(r"\d+\.\d+\.\d+", str(chart.get("version"))) or not chart.get("description"):
            t.f("KP1", f"{CHART}/Chart.yaml", 0, f"Chart.yaml: apiVersion v2, name helix, type application, a semver "
                                                 f"version, a quoted appVersion, kubeVersion {KUBE_VERSION!r}")
    for rel, raw in t.raw.items():
        if "helm.sh/hook" in raw:
            t.f("KP1", f"{CHART}/{rel}", raw.count("\n", 0, raw.index("helm.sh/hook")) + 1,
                "no helm.sh/hook annotation (a hook runs outside the release's checked objects)")

    # ---------------- KL1: additionalProperties false on every object node but the two open maps
    if schema:
        for path, node in _schema_objects(schema):
            if path not in OPEN_MAPS and node.get("additionalProperties") is not False:
                t.f("KL1", f"{CHART}/values.schema.json", 0, f"{'/'.join(path) or '<root>'}: an object node must set "
                                                             "additionalProperties: false (only ingress.annotations "
                                                             "and definitions.labelMap are open maps)")

    # ---------------- KL1: the sample bank values pass the schema (the schema is usable)
    if schema and isinstance(t.values, dict):
        eff = deep_merge(t.values, sample_values(svcs, _get(t.values, "network", "dns")))
        for p, why in validate(eff, schema, schema):
            t.f("KE2" if p.startswith("ingress.annotations") else "KL1", f"{CHART}/values.schema.json", 0,
                f"a complete bank values file fails the schema at {p or '<root>'}: {why}")
    # metadata of every object: closed keys
    for rel, docs in t.docs.items():
        for ln, tr, _ in docs:
            md = tr.get("metadata")
            if not isinstance(md, dict) or set(md) - {"name", "labels", "annotations"} or "name" not in md:
                t.f("KL1", tf(rel), ln, "metadata holds name, labels and (Ingress, claims) annotations only")
            elif "annotations" in md and tr.get("kind") not in ("Ingress", "PersistentVolumeClaim"):
                t.f("KL1", tf(rel), ln, f"a {tr.get('kind')} carries no annotation")

    # ---------------- KL2: every row is a check and every check a row
    for cid in K_CHECK_IDS:
        if cid not in rows:
            t.f("KL2", DOC, 0, f"check {cid} has no row in the document")
    for cid in sorted(set(rows) - set(K_CHECK_IDS)):
        t.f("KL2", DOC, 0, f"criterion {cid} has no check in this lint")


def lint(root):
    t = load(K8sTree(root))
    check(t)
    return t.findings


# ============================================================ selftest

def _path(root, rel):
    return os.path.join(root, *rel.split("/"))


def _sub(rel, old, new, count=1):
    def f(root):
        p = _path(root, rel)
        s = open(p, encoding="utf-8", newline="").read()
        if old not in s:
            raise AssertionError(f"selftest plant: {old!r} not in {rel}")
        open(p, "w", encoding="utf-8", newline="").write(s.replace(old, new, count))
    return f


def _resub(rel, pattern, repl, all_=False):
    def f(root):
        p = _path(root, rel)
        s = open(p, encoding="utf-8", newline="").read()
        s2, n = re.subn(pattern, repl, s, count=0 if all_ else 1, flags=re.S)
        if n < 1 or (n != 1 and not all_):
            raise AssertionError(f"selftest plant: {pattern!r} not in {rel}")
        open(p, "w", encoding="utf-8", newline="").write(s2)
    return f


def _json(rel, mut):
    def f(root):
        p = _path(root, rel)
        d = json.load(open(p, encoding="utf-8"))
        mut(d)
        open(p, "w", encoding="utf-8", newline="").write(json.dumps(d, indent=2) + "\n")
    return f


def _cats(mut):
    """The same edit to BOTH catalogues (so KC9's parity holds and only the plant's own criterion fires)."""
    return _all(_json(CAT_FILE, lambda d: mut(d["services"])), _json(AWS_CAT_FILE, lambda d: mut(d["services"])))


def _write(rel, text):
    def f(root):
        os.makedirs(os.path.dirname(_path(root, rel)), exist_ok=True)
        open(_path(root, rel), "w", encoding="utf-8", newline="").write(text)
    return f


def _all(*fs):
    def f(root):
        for g in fs:
            g(root)
    return f


def _rename_entry(old, new):
    """One entry renamed consistently in every source the catalogue checks read (both catalogues, compose,
    run-all.sh, the schema's images), so only the rule on the name itself can fire."""
    return _all(*[_resub(rel, re.escape(old), new, all_=True)
                  for rel in (CAT_FILE, AWS_CAT_FILE, "docker-compose.yml", "scripts/run-all.sh",
                              CHART + "/values.schema.json")])


_XFF_CLAUSE = (" It passes the client address it accepted as the LAST `X-Forwarded-For` entry: it appends the client "
               "address it accepted (its peer, or the address a trusted load balancer passed it) and never forwards a client-supplied entry as the last (the gateway trusts the last entry from "
               "`{ingress_proxy_cidrs}`).")
T = CHART + "/templates/"
_SECRET_DOC = ("automountServiceAccountToken: false\n---\napiVersion: v1\nkind: Secret\nmetadata:\n"
               "  name: {{ $name }}\ntype: Opaque\n")
_ROLE_DOC = ("automountServiceAccountToken: false\n---\napiVersion: rbac.authorization.k8s.io/v1\nkind: Role\n"
             "metadata:\n  name: {{ $name }}\nrules: []\n")
_SVC_ENV = '"SERVER_FORWARD_HEADERS_STRATEGY": "NONE",'

PLANTS = {
    "KC1": _sub("scripts/run-all.sh", "[limit-service]=8088", "[limit-service]=8098"),
    "KC2": _cats(lambda s: s["copilot-service"].pop("memory")),
    "KC3": _cats(lambda s: s["copilot-service"]["calls"].pop("RISK_SERVICE_URL")),
    "KC4": _sub("docker-compose.yml", "    networks: [default, autoscoring-net]\n    depends_on: [config-service, "
                "origination-service]", "    networks: [default, autoscoring-net, aicam-net]\n    depends_on: "
                "[config-service, origination-service]"),
    "KC5": _sub("gateway-service/src/main/resources/application.yml",
                "uri: ${COPILOT_SERVICE_URL:http://localhost:8087}", "uri: ${COPILOT2_SERVICE_URL:http://localhost:8087}"),
    "KC6": _sub("docker/Dockerfile.autoscoring", "%s/api/health'", "%s/api/healthz'"),
    "KC7": _cats(lambda s: s["copilot-service"]["environment"].update({"HELIX_FIELD_KEY": "x"})
                 or s["copilot-service"]["secrets"].remove("HELIX_FIELD_KEY")),
    "KC8": _cats(lambda s: s["copilot-service"]["environment"].update({"HELIX_NOTIFY_TEST_ENQUEUE_ENABLED": "true"})),
    "KC9": _json(CAT_FILE, lambda d: d["services"]["frontend"].update({"memory": 1024})),
    "KN1": _sub(T + "networkpolicy.yaml", "    - Egress\n{{- $cat", "    - Egress\n  ingress:\n    - from:\n"
                "        - ipBlock:\n            cidr: 10.0.0.0/8\n{{- $cat"),
    "KN2": _sub(T + "deployment.yaml", "      enableServiceLinks: false\n",
                "      enableServiceLinks: false\n      hostNetwork: true\n"),
    "KN3": _cats(lambda s: s["risk-service"]["environment"].update({"HELIX_CALLBACK_BASE": "http://gateway-service:8080"})),
    "KE1": _sub(T + "ingress.yaml", "  rules:\n", "  defaultBackend:\n    service:\n      name: frontend\n      port:\n"
                "        number: 8080\n  rules:\n"),
    "KE2": _resub(T + "ingress.yaml", r"  tls:\n.*?\n  rules:", "  rules:"),
    "KE3": _sub(DOC, "at least **900 s**", "at least **600 s**"),
    "KE4": _cats(lambda s: s["copilot-service"]["environment"].pop("SERVER_FORWARD_HEADERS_STRATEGY")),
    "KD1": _json(CHART + "/values.yaml", lambda d: d["database"].update({"host": "db.example.internal"})),
    "KD2": _cats(lambda s: s["copilot-service"]["environment"].update({"HELIX_DB_POOL_SIZE": "12"})),
    "KD3": _cats(lambda s: s["copilot-service"]["environment"].update({"HELIX_DMS_S3_KEY_PREFIX": "shared/"})),
    "KD4": _sub(T + "deployment-module.yaml", "    type: Recreate\n", "    type: RollingUpdate\n"),
    "KD5": _sub(DOC, "**297** connections", "**290** connections"),
    "KS1": _sub(T + "deployment.yaml", "      maxUnavailable: 0\n", "      maxUnavailable: 1\n"),
    "KS2": _resub(T + "_helpers.tpl", r'\{\{- if not \(regexMatch .*?\{\{- end -\}\}\n', ""),
    "KS3": _sub(T + "serviceaccount.yaml", "automountServiceAccountToken: false\n", _SECRET_DOC),
    "KS4": _cats(lambda s: s["copilot-service"]["environment"].update(
        {"HELIX_LLM_EGRESS_ALLOWED_HOSTS": "llm.example.com"})),
    "KS5": _sub(T + "_helpers.tpl", "allowPrivilegeEscalation: false", "allowPrivilegeEscalation: true"),
    "KS6": _sub(T + "_helpers.tpl", "    port: http\n", "    port: 8081\n"),
    "KS7": _sub(T + "deployment-module.yaml", "          imagePullPolicy: IfNotPresent\n",
                "          imagePullPolicy: IfNotPresent\n          command:\n            - /bin/sh\n"),
    "KS8": _sub(T + "serviceaccount.yaml", "automountServiceAccountToken: false\n", _ROLE_DOC),
    "KS9": _sub(T + "deployment.yaml", "      enableServiceLinks: false\n", ""),
    "KP1": _sub(CHART + "/Chart.yaml", 'kubeVersion: ">=1.27.0-0"\n', 'kubeVersion: ">=1.27.0-0"\ndependencies: []\n'),
    "KL1": _sub(T + "service.yaml", "spec:\n", '{{- $ns := lookup "v1" "Namespace" "" "default" }}\nspec:\n'),
    "KL2": _sub(DOC, "| KP1 |", "| KP9 |"),
}

EXTRA_PLANTS = [
    ("KS9", "a Service-link name on an object", _sub(T + "networkpolicy.yaml", "name: helix-default-deny",
                                                    "name: helix-deployment-deny")),
    ("KS9", "an unlisted collision", _sub(DOC, "Listed collisions: `AUTOSCORING_PORT`.", "Listed collisions: none.")),
    ("KS9", "a stale collision", _sub(DOC, "Listed collisions: `AUTOSCORING_PORT`.",
                                      "Listed collisions: `AUTOSCORING_PORT`, `FINEXTRACT_PORT`.")),
    ("KS6", "the probe Host header dropped", _resub(T + "_helpers.tpl", r"    httpHeaders:\n      - name: Host\n"
                                                                        r"        value: localhost\n", "")),
    ("KS6", "a probe Host not in the allowed list", _sub(T + "_helpers.tpl", "value: localhost", "value: autoscoring-0",
                                                         3)),
    ("KS6", "localhost dropped from the allowed hosts", _cats(lambda s: s["autoscoring"]["environment"].update(
        {"CPS_AUTOSCORING_ALLOWED_HOSTS": "autoscoring,127.0.0.1"}))),
    ("KN1", "0.0.0.0/0 in a schema default", _json(CHART + "/values.schema.json", lambda d: d["definitions"]["cidrs"]
                                                   .update({"default": ["0.0.0.0/0"]}))),
    ("KN1", "/00 as a prefix", _sub(CHART + "/values.schema.json", "/([1-9]|[12][0-9]|3[0-2])$",
                                    "/([0-9]{1,2})$")),
    ("KS2", "a tag-only default image", _json(CHART + "/values.yaml", lambda d: d["images"].update(
        {"frontend": "nginxinc/nginx-unprivileged:1.28-alpine"}))),
    ("KL1", "a YAML comment in values.yaml", _sub(CHART + "/values.yaml", '  "images": {},\n',
                                                  '  # the bank\'s digests\n  "images": {},\n')),
    ("KL1", "a lone CR", _sub(T + "pdb.yaml", "  maxUnavailable: 1\n", "  maxUnavailable: 1\r")),
    ("KL1", "a .helmignore", _write(CHART + "/.helmignore", "*.md\n")),
    ("KL1", "a templates/NOTES.txt", _write(T + "NOTES.txt", "Helix is installed.\n")),
    ("KL1", "an anchor", _sub(T + "service.yaml", "  type: ClusterIP\n", "  type: &t ClusterIP\n")),
    ("KD4", "ReadWriteMany", _sub(T + "pvc.yaml", "ReadWriteOnce", "ReadWriteMany")),
    ("KD4", "the keep annotation dropped", _sub(T + "pvc.yaml", "    helm.sh/resource-policy: keep\n",
                                                "    helix.bank/owner: ops\n")),
    ("KS3", "envFrom", _sub(T + "deployment.yaml", "          resources:\n",
                            "          envFrom:\n            - secretRef:\n                name: helix\n"
                            "          resources:\n")),
    ("KE4", "PERMISSIVE", _cats(lambda s: s["gateway-service"]["environment"].update({"HELIX_AUTH_MODE": "PERMISSIVE"}))),
    ("KL1", "the ranged document marker deleted (networkpolicy)", _sub(
        T + "networkpolicy.yaml", "{{- range $name, $svc := $cat.services }}\n---\n",
        "{{- range $name, $svc := $cat.services }}\n")),
    ("KL1", "the ranged document marker deleted (service)", _sub(
        T + "service.yaml", "{{- range $name, $svc := $cat.services }}\n---\n",
        "{{- range $name, $svc := $cat.services }}\n")),
    ("KL1", "the ranged document marker moved to the end of the range", _all(
        _sub(T + "networkpolicy.yaml", "{{- range $name, $svc := $cat.services }}\n---\n",
             "{{- range $name, $svc := $cat.services }}\n"),
        _sub(T + "networkpolicy.yaml", "nindent 4 }}\n{{- end }}\n", "nindent 4 }}\n---\n{{- end }}\n"))),
    ("KL1", "the static document marker deleted", _sub(T + "ingress.yaml", "---\napiVersion", "apiVersion")),
    ("KL1", "a trimming action on a comment hides the next line", _sub(
        T + "deployment.yaml", "      enableServiceLinks: false\n",
        "      # owner {{ $name -}}\n      enableServiceLinks: false\n")),
    ("KL1", "a trim marker on a value action", _sub(T + "service.yaml", "  name: {{ $name }}\n",
                                                    "  name: {{- $name }}\n")),
    ("KL1", "an action on a comment line", _sub(T + "deployment.yaml", "      enableServiceLinks: false\n",
                                                "      # owner {{ $name }}\n      enableServiceLinks: false\n")),
    ("KE2", "a shipped default annotation", _json(CHART + "/values.yaml", lambda d: d["ingress"]["annotations"].update(
        {"nginx.ingress.kubernetes.io/ssl-redirect": "false"}))),
    ("KN1", "a moved DNS default", _json(CHART + "/values.yaml", lambda d: d["network"].update({"dns": {
        "namespaceSelector": {"kubernetes.io/metadata.name": "default"}, "podSelector": {"app": "anything"}}}))),
    ("KL1", "the root additionalProperties dropped", _json(CHART + "/values.schema.json",
                                                           lambda d: d.pop("additionalProperties"))),
    ("KN1", "labelMap propertyNames dropped", _json(CHART + "/values.schema.json",
                                                    lambda d: d["definitions"]["labelMap"].pop("propertyNames"))),
    ("KD1", "the hostname pattern loosened", _json(CHART + "/values.schema.json",
                                                   lambda d: d["definitions"]["hostname"].update({"pattern": ".*"}))),
    ("KS3", "a secret reference's name pattern dropped", _json(
        CHART + "/values.schema.json",
        lambda d: d["definitions"]["secretRef"]["properties"].update({"secretName": {"type": "string"}}))),
    ("KD4", "storage.className accepts an empty name", _json(
        CHART + "/values.schema.json",
        lambda d: d["properties"]["storage"]["properties"].update({"className": {"type": "string"}}))),
    ("KE2", "the schema accepts a snippet annotation", _json(
        CHART + "/values.schema.json",
        lambda d: d["properties"]["ingress"]["properties"]["annotations"].pop("propertyNames"))),
    ("KN1", "an empty selector accepted", _json(CHART + "/values.schema.json",
                                                lambda d: d["definitions"]["labelMap"].pop("minProperties"))),
    ("KD3", "an object-store port accepted", _sub(CHART + "/values.schema.json", r'"^https://[^\\s/@:]+(/[^\\s]*)?$"',
                                                  r'"^https://[^\\s/@]+(/[^\\s]*)?$"')),
    ("KS3", "a newline in an env name", _cats(lambda s: s["gateway-service"]["environment"].update(
        {"HELIX_X\n- name: HELIX_AUTH_MODE": "PERMISSIVE"}))),
    ("KS9", "a catalogue entry renamed helix-deployment-* everywhere the catalogue checks read",
     _rename_entry("copilot-service", "helix-deployment-copilot")),
    ("KE3", "the X-Forwarded-For duty dropped", _sub(DOC, _XFF_CLAUSE, "")),
    ("KE3", "the body-size duty at the default limit", _sub(DOC, "**72 MiB**", "**50 MiB**")),
    ("KE3", "a literal route body limit above the row's figure", _sub(
        "gateway-service/src/main/resources/application.yml",
        "          autoscoring-module: ${HELIX_GATEWAY_LIMITS_SIZE_AUTOSCORING_BYTES:75497472}\n",
        "          autoscoring-module: ${HELIX_GATEWAY_LIMITS_SIZE_AUTOSCORING_BYTES:75497472}\n"
        "          finextract-module: 104857600\n")),
    ("KE3", "the TLS 1.2 duty dropped", _sub(DOC, " (TLS 1.2 or higher only, no redirect)", " (no redirect)")),
    ("KD4", "an active / passive AWS catalogue", _json(AWS_CAT_FILE, lambda d: d["services"]["aicam"].update(
        {"desiredCount": 2}))),
]

def _bank_annotation_accepted(root):
    """A bank's values file naming a non-snippet annotation passes the copy's schema (nothing is written)."""
    values = json.load(open(_path(root, CHART + "/values.yaml"), encoding="utf-8"))
    schema = json.load(open(_path(root, CHART + "/values.schema.json"), encoding="utf-8"))
    svcs = json.load(open(_path(root, CAT_FILE), encoding="utf-8"))["services"]
    eff = deep_merge(values, sample_values(svcs, _get(values, "network", "dns")))
    eff["ingress"]["annotations"] = {"nginx.ingress.kubernetes.io/proxy-read-timeout": "900"}
    bad = validate(eff, schema, schema)
    if bad:
        raise AssertionError(f"the schema refuses a bank's non-snippet annotation: {bad}")


ACCEPTED_PLANTS = [
    ("a # comment line in a template", _sub(T + "service.yaml", "spec:\n", "spec:\n  # one port, named http\n")),
    ("key order swapped inside a mapping", _sub(T + "service.yaml", "      targetPort: http\n      protocol: TCP\n",
                                                "      protocol: TCP\n      targetPort: http\n")),
    ("a bumped chart version", _sub(CHART + "/Chart.yaml", "version: 0.1.0\n", "version: 0.2.0\n")),
    ("a bank's non-snippet ingress annotation (schema-level: a bank's values, the shipped values untouched)",
     lambda root: _bank_annotation_accepted(root)),
]

COPY_PATHS = ["deploy/k8s", "deploy/aws/services.json", "scripts/run-all.sh", "docker-compose.yml",
              "gateway-service/src/main/resources/application.yml", "docker/Dockerfile.finextract",
              "docker/Dockerfile.aicam", "docker/Dockerfile.autoscoring", "docker/Dockerfile.service",
              "frontend/Dockerfile", "docker/module_single_writer.py", DOC, "scripts/airgap_check.py",
              "frontend/src", "frontend/index.html", "frontend/package.json", "frontend/package-lock.json", "pom.xml"]


def selftest(src=ROOT):
    fails = 0

    def fresh():
        tmp = tempfile.mkdtemp(prefix="helix-k8s-lint-")
        for p in COPY_PATHS:
            s, d = os.path.join(src, p), os.path.join(tmp, p)
            if not os.path.exists(s):
                continue
            os.makedirs(os.path.dirname(d), exist_ok=True)
            if os.path.isdir(s):
                shutil.copytree(s, d, ignore=shutil.ignore_patterns("node_modules"))
            else:
                shutil.copy2(s, d)
        return tmp

    def run(plant):
        tmp = fresh()
        try:
            if plant:
                plant(tmp)
            return lint(tmp)
        except Exception as e:  # noqa: BLE001
            return [("?", 0, f"error: {e}", "")]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    base = run(None)
    fails += 1 if base else 0
    print(f"  {'FAIL' if base else 'PASS'}  the shipped chart passes in a copy ({len(base)} findings)")
    for f in base[:10]:
        print(f"        {f[0]}:{f[1]}: {f[2]} {f[3]}")
    for cid in K_CHECK_IDS:
        plant = PLANTS.get(cid)
        if plant is None:
            print(f"  FAIL  {cid}: no plant")
            fails += 1
            continue
        got = {f[2] for f in run(plant)}
        ok = got == {cid}
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  plant {cid} fails exactly {cid}" + ("" if ok else f" (got {sorted(got)})"))
    for cid, what, plant in EXTRA_PLANTS:
        got = {f[2] for f in run(plant)}
        ok = got == {cid}
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  plant {cid} ({what}) fails exactly {cid}"
              + ("" if ok else f" (got {sorted(got)})"))
    for what, plant in ACCEPTED_PLANTS:
        got = {f[2] for f in run(plant)}
        ok = not got
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  accepted ({what}): no finding" + ("" if ok else f" (got {sorted(got)})"))
    total = len(K_CHECK_IDS) + 1 + len(EXTRA_PLANTS) + len(ACCEPTED_PLANTS)
    print(f"check_deploy_templates --k8s selftest: {total - fails} passed, {fails} failed")
    return 0 if fails == 0 else 1


def main(a):
    if a.selftest:
        return selftest(a.root)
    findings = lint(a.root)
    if a.json:
        print(json.dumps({"checks": K_CHECK_IDS, "findings": [
            {"file": f, "line": n, "check": c, "reason": r} for f, n, c, r in findings]}, indent=1))
    else:
        for f, n, c, r in findings:
            print(f"{f}:{n}: {c} {r}")
        print(f"check_deploy_templates --k8s: {len(K_CHECK_IDS)} checks, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit("run it as: python3 scripts/check_deploy_templates.py --k8s [--selftest | --json]")
