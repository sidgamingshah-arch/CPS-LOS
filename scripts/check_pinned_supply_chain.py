#!/usr/bin/env python3
"""Supply-chain pinning guard (review SEC-06). Standard library only.

Fails (exit 1, one `file:line: reason` per offence) when:

  * a `uses:` in .github/workflows/*.yml|yaml is not `owner/repo[/path]@<40 hex>` (a full commit
    SHA). A local action (`./...`) is allowed. A `docker://` action must carry `@sha256:<64 hex>`;
  * a Dockerfile `FROM` has no `@sha256:<64 hex>` digest. `FROM scratch` and `FROM <stage>` naming
    an earlier `AS <stage>` of the same file are allowed;
  * a compose file's `image:` has no `@sha256:<64 hex>` digest;
  * a workflow job's `container:` / `services:` `image:` has no digest (same rule as compose);
  * a Dockerfile `COPY --from=<image>` or `RUN --mount=...,from=<image>` names an external image (not an
    earlier stage, not a stage index) without a digest;
  * a composite action under .github/actions/**/action.y*ml has an unpinned `uses:`.
  * a file of the Kubernetes chart (deploy/k8s/) names an image other than through the `helix.image` include in a
    template, has a values `images` entry that is not a digest, or holds a `<name>@sha256:` that is not a full digest.

Files scanned: every `Dockerfile`, `Dockerfile.*` and `*.Dockerfile`, and every
`docker-compose*.y*ml` / `compose*.y*ml`, anywhere under the repository root (node_modules, .git,
virtualenvs and build output skipped). The tag stays readable beside the pin: `uses: a/b@<sha> # v4.4.0`,
`FROM python:3.11-slim@sha256:...`.

Bumps: Dependabot (.github/dependabot.yml) proposes them as pull requests, already pinned.

    python3 scripts/check_pinned_supply_chain.py            # check the tree
    python3 scripts/check_pinned_supply_chain.py --selftest # prove the rules on inline fixtures
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "target", "__pycache__", ".claude",
             ".mypy_cache", ".pytest_cache", ".ruff_cache"}

SHA40 = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
ACTION_REF = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@(?P<ref>[^@\s]+)$")
USES_LINE = re.compile(r"""^\s*(?:-\s+)?["']?uses["']?:\s*(?P<v>.*?)\s*$""")
IMAGE_LINE = re.compile(r"""^\s*(?:-\s+)?["']?image["']?:\s*(?P<v>.*?)\s*$""")
FROM_FLAG = re.compile(r"--from=(?P<v>[^\s]+)", re.IGNORECASE)
MOUNT_FROM = re.compile(r"--mount=\S*?\bfrom=(?P<v>[^,\s]+)", re.IGNORECASE)
FROM_LINE = re.compile(r"^\s*FROM\s+(?P<rest>.+?)\s*$", re.IGNORECASE)


def _strip_comment(v: str) -> str:
    """A YAML scalar without its trailing ` # comment` and surrounding quotes."""
    if v.startswith(("'", '"')):
        q = v[0]
        end = v.find(q, 1)
        return v[1:end] if end > 0 else v
    return re.split(r"\s+#", v, maxsplit=1)[0].strip()


def check_workflow(path: Path, text: str) -> list[str]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        m = USES_LINE.match(line)
        if not m:
            continue
        v = _strip_comment(m.group("v"))
        if not v:
            out.append(f"{path}:{n}: `uses:` with no value")
        elif v.startswith("./"):
            continue
        elif v.startswith("docker://"):
            if not DIGEST.search(v):
                out.append(f"{path}:{n}: docker action {v!r} is not pinned by @sha256:<64 hex>")
        else:
            a = ACTION_REF.match(v)
            if not a:
                out.append(f"{path}:{n}: action {v!r} is not owner/repo[/path]@<ref>")
            elif not SHA40.match(a.group("ref")):
                out.append(f"{path}:{n}: action {v!r} is pinned to {a.group('ref')!r}, not a 40-hex commit SHA")
    # A job's `container:` / `services:` image is pulled like a compose image: same rule.
    out += check_compose(path, text)
    return out


def _logical_lines(text: str):
    """(first line number, joined text) per Dockerfile instruction, continuations folded."""
    buf, start = [], None
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not buf and (not s or s.startswith("#")):
            continue
        if start is None:
            start = n
        if s.endswith("\\"):
            buf.append(s[:-1])
            continue
        buf.append(s)
        yield start, " ".join(buf)
        buf, start = [], None
    if buf:
        yield start, " ".join(buf)


def check_dockerfile(path: Path, text: str) -> list[str]:
    out, stages = [], set()
    for n, line in _logical_lines(text):
        m = FROM_LINE.match(line)
        if not m:
            for rx, what in ((FROM_FLAG, "COPY --from"), (MOUNT_FROM, "RUN --mount from")):
                for f in rx.finditer(line):
                    ref = f.group("v").strip("'\"")
                    if ref.isdigit() or ref.lower() in stages or DIGEST.search(ref):
                        continue
                    out.append(f"{path}:{n}: {what}={ref} names an image that is not pinned by @sha256:<64 hex>")
            continue
        tokens = [t for t in m.group("rest").split() if not t.startswith("--")]
        if not tokens:
            out.append(f"{path}:{n}: FROM with no image")
            continue
        image = tokens[0]
        if len(tokens) >= 3 and tokens[1].lower() == "as":
            stages.add(tokens[2].lower())
        if image.lower() == "scratch" or image.lower() in stages:
            continue
        if not DIGEST.search(image):
            out.append(f"{path}:{n}: FROM {image} is not pinned by @sha256:<64 hex>")
    return out


def check_compose(path: Path, text: str) -> list[str]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        m = IMAGE_LINE.match(line)
        if not m:
            continue
        v = _strip_comment(m.group("v"))
        if not DIGEST.search(v):
            out.append(f"{path}:{n}: image {v!r} is not pinned by @sha256:<64 hex>")
    return out


def is_dockerfile(name: str) -> bool:
    return name == "Dockerfile" or name.startswith("Dockerfile.") or name.endswith(".Dockerfile")


def is_compose(name: str) -> bool:
    return re.fullmatch(r"(docker-)?compose[\w.-]*\.ya?ml", name) is not None


def is_chart_file(path: Path, root: Path) -> bool:
    """Any file of the Kubernetes reference chart (deploy/k8s/, U5 lane b)."""
    try:
        return path.relative_to(root).parts[:2] == ("deploy", "k8s")
    except ValueError:
        return False


CHART_IMAGE = '{{ include "helix.image" (dict "name" $name "Values" $.Values) | quote }}'
SHA_REF = re.compile(r"(?<=[A-Za-z0-9_./:-])@sha256:[0-9A-Za-z]*")  # a reference: a name directly before it


def check_chart(rel: Path, text: str) -> list[str]:
    """A chart template names an image only through the digest-enforcing `helix.image` include; a values file's
    `images` are digests; any literal `@sha256:` reference is a full digest."""
    import json
    out = []
    lines = text.splitlines()
    if rel.parts[-2:-1] == ("templates",):
        for n, line in enumerate(lines, 1):
            if line.lstrip().startswith("#"):
                continue
            m = IMAGE_LINE.match(line)
            if m and m.group("v") != CHART_IMAGE:
                out.append(f"{rel}:{n}: chart image {m.group('v')!r} is not exactly {CHART_IMAGE}")
    if re.fullmatch(r"values.*\.(json|yaml)", rel.name):
        try:
            images = (json.loads(text) or {}).get("images") or {}
        except (ValueError, AttributeError):
            images = None
            out.append(f"{rel}:1: chart values are not strict JSON, so their images cannot be checked")
        if isinstance(images, dict):
            for k, v in images.items():
                if not (isinstance(v, str) and DIGEST.search(v)):
                    n = next((i for i, ln in enumerate(lines, 1) if f'"{k}"' in ln), 1)
                    out.append(f"{rel}:{n}: chart values image {k} {v!r} is not pinned by @sha256:<64 hex>")
    for n, line in enumerate(lines, 1):
        for m in SHA_REF.finditer(line):
            if not re.fullmatch(r"@sha256:[0-9a-f]{64}", m.group(0)):
                out.append(f"{rel}:{n}: {m.group(0)!r} is not a full @sha256:<64 hex> digest")
    return out


def scan(root: Path) -> tuple[list[str], int]:
    problems, files = [], 0
    wf = root / ".github" / "workflows"
    if wf.is_dir():
        for p in sorted(wf.iterdir()):
            if p.suffix in (".yml", ".yaml") and p.is_file():
                files += 1
                problems += check_workflow(p.relative_to(root), p.read_text(encoding="utf-8"))
    acts = root / ".github" / "actions"
    if acts.is_dir():
        for p in sorted(acts.rglob("action.y*ml")):
            files += 1
            problems += check_workflow(p.relative_to(root), p.read_text(encoding="utf-8"))
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if is_dockerfile(name):
                files += 1
                problems += check_dockerfile(p.relative_to(root), p.read_text(encoding="utf-8"))
            elif is_compose(name):
                files += 1
                problems += check_compose(p.relative_to(root), p.read_text(encoding="utf-8"))
            elif is_chart_file(p, root):
                files += 1
                problems += check_chart(p.relative_to(root), p.read_text(encoding="utf-8"))
    return problems, files


# ---- selftest -------------------------------------------------------------------------------------

SHA = "11d5960a326750d5838078e36cf38b85af677262"
DG = "sha256:" + "a" * 64

GOOD_WORKFLOW = f"""
jobs:
  b:
    steps:
      - uses: actions/checkout@{SHA} # v4.4.0
      - uses: github/codeql-action/init@{SHA}
      - uses: ./.github/actions/local
      - name: x
        uses: "actions/setup-node@{SHA}"
      - uses: docker://alpine:3.20@{DG}
      # - uses: actions/checkout@v4   (a comment, ignored)
"""
BAD_WORKFLOWS = {
    "tag": "      - uses: actions/checkout@v4\n",
    "short sha": "      - uses: actions/checkout@11d5960\n",
    "branch": "      - uses: actions/checkout@main\n",
    "no ref": "      - uses: actions/checkout\n",
    "uppercase sha": f"      - uses: actions/checkout@{SHA.upper()}\n",
    "docker no digest": "      - uses: docker://alpine:3.20\n",
    "job container image": "jobs:\n  b:\n    container:\n      image: node:22\n",
    "job service image": "jobs:\n  b:\n    services:\n      pg:\n        image: postgres:16\n",
    "quoted uses key": '      - "uses": actions/checkout@v4\n',
    "tag in comment only": "      - uses: actions/checkout@v4 # " + SHA + "\n",
}
GOOD_DOCKERFILE = f"""
FROM node:22-alpine@{DG} AS build
RUN true
FROM --platform=linux/amd64 eclipse-temurin:25-jre@{DG}
COPY --from=build /a /b
COPY --from=0 /a /c
COPY --from=busybox:1.36@{DG} /bin/busybox /b
RUN --mount=type=bind,from=build,target=/x true
FROM build AS again
FROM scratch
FROM \\
  python:3.11-slim@{DG}
"""
BAD_DOCKERFILES = {
    "tag only": "FROM python:3.11-slim\n",
    "latest": "FROM python\n",
    "short digest": "FROM python:3.11-slim@sha256:abc\n",
    "stage used before defined": f"FROM later\nFROM python@{DG} AS later\n",
    "continued, unpinned": "FROM \\\n  python:3.11-slim\n",
    "platform flag, unpinned": "FROM --platform=linux/amd64 node:22\n",
    "COPY --from an external image": f"FROM python@{DG}\nCOPY --from=busybox:latest /bin/busybox /b\n",
    "RUN --mount from an external image": f"FROM python@{DG}\nRUN --mount=type=bind,from=node:22,target=/n true\n",
}
GOOD_COMPOSE = f"""
services:
  a:
    image: postgres:16@{DG}
  b:
    image: "nginx:1.28@{DG}" # stable
  c:
    build: .
"""
BAD_COMPOSES = {
    "tag": "services:\n  a:\n    image: postgres:16\n",
    "quoted tag": "services:\n  a:\n    image: 'postgres:16-alpine'\n",
    "no tag": "services:\n  a:\n    image: postgres\n",
    "quoted key": 'services:\n  a:\n    "image": postgres:16\n',
}

GOOD_CHART_TEMPLATE = """
      containers:
        - name: {{ $name }}
          image: {{ include "helix.image" (dict "name" $name "Values" $.Values) | quote }}
          # image: nginx:latest   (a comment, ignored)
"""
BAD_CHART = {
    "tag image": ("templates/deployment.yaml", "          image: nginx:1.28\n"),
    "latest image": ("templates/deployment.yaml", "          image: nginx:latest\n"),
    "values tag": ("values.yaml", '{"images": {"frontend": "nginx:1.28-alpine"}}\n'),
    "short digest": ("values.yaml", '{"images": {"frontend": "nginx@sha256:abc"}}\n'),
}


def selftest() -> int:
    fails = 0

    def expect(label, problems, bad):
        nonlocal fails
        ok = bool(problems) == bad
        print(f"  {'PASS' if ok else 'FAIL'}  {label}: {'caught' if problems else 'clean'}"
              + (f" ({problems[0]})" if problems and not ok else ""))
        fails += 0 if ok else 1

    p = Path("fixture")
    expect("good workflow passes", check_workflow(p, GOOD_WORKFLOW), False)
    for k, v in BAD_WORKFLOWS.items():
        expect(f"workflow, {k}", check_workflow(p, v), True)
    expect("good Dockerfile passes", check_dockerfile(p, GOOD_DOCKERFILE), False)
    for k, v in BAD_DOCKERFILES.items():
        expect(f"Dockerfile, {k}", check_dockerfile(p, v), True)
    expect("good compose passes", check_compose(p, GOOD_COMPOSE), False)
    for k, v in BAD_COMPOSES.items():
        expect(f"compose, {k}", check_compose(p, v), True)
    expect("good chart template passes", check_chart(Path("deploy/k8s/helix/templates/deployment.yaml"),
                                                      GOOD_CHART_TEMPLATE), False)
    expect("good chart values pass", check_chart(Path("deploy/k8s/helix/values.yaml"),
                                                 '{"images": {"frontend": "nginx@' + DG + '"}}\n'), False)
    for k, (f, v) in BAD_CHART.items():
        expect(f"chart, {k}", check_chart(Path("deploy/k8s/helix") / f, v), True)

    # The tree walk itself: file discovery, file:line in the report, a clean tree exiting clean.
    with tempfile.TemporaryDirectory() as d:
        r = Path(d)
        (r / ".github" / "workflows").mkdir(parents=True)
        (r / ".github" / "workflows" / "ci.yml").write_text(GOOD_WORKFLOW)
        (r / "svc").mkdir()
        (r / "svc" / "Dockerfile").write_text(GOOD_DOCKERFILE)
        (r / "docker-compose.yml").write_text(GOOD_COMPOSE)
        (r / "node_modules" / "x").mkdir(parents=True)
        (r / "node_modules" / "x" / "Dockerfile").write_text("FROM python\n")  # skipped
        probs, n = scan(r)
        expect("clean tree passes (node_modules skipped)", probs, False)
        (r / "docker" ).mkdir()
        (r / "docker" / "Dockerfile.api").write_text("# header\nFROM python:3.11-slim\n")
        (r / "compose.override.yaml").write_text(BAD_COMPOSES["tag"])
        (r / ".github" / "actions" / "setup").mkdir(parents=True)
        (r / ".github" / "actions" / "setup" / "action.yml").write_text(
            "runs:\n  using: composite\n  steps:\n    - uses: actions/checkout@v4\n")
        probs, n = scan(r)
        expect("dirty tree fails", probs, True)
        want = {f"{Path('docker/Dockerfile.api')}:2", "compose.override.yaml:3",
                f"{Path('.github/actions/setup/action.yml')}:4"}
        got = {pr.split(": ", 1)[0] for pr in probs}
        ok = got == want
        print(f"  {'PASS' if ok else 'FAIL'}  report names file:line ({sorted(got)})")
        fails += 0 if ok else 1
        (r / "deploy" / "k8s" / "helix").mkdir(parents=True)
        (r / "deploy" / "k8s" / "helix" / "values.yaml").write_text(BAD_CHART["values tag"][1])
        probs, n = scan(r)
        got = {pr.split(": ", 1)[0] for pr in probs} - want
        ok = got == {f"{Path('deploy/k8s/helix/values.yaml')}:1"}
        print(f"  {'PASS' if ok else 'FAIL'}  chart, the tree walk reads deploy/k8s ({sorted(got)})")
        fails += 0 if ok else 1

    print(f"selftest: {'OK' if not fails else f'{fails} FAILED'}")
    return 1 if fails else 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    root = Path(argv[argv.index("--root") + 1]).resolve() if "--root" in argv else ROOT
    problems, files = scan(root)
    for pr in problems:
        print(pr)
    if problems:
        print(f"check_pinned_supply_chain: {len(problems)} unpinned reference(s) in {files} file(s) scanned",
              file=sys.stderr)
        return 1
    print(f"check_pinned_supply_chain: OK — every action, FROM and image pinned ({files} files scanned)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
