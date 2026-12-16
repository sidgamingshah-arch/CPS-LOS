"""Download the two IBM Plex families into the repo, once.

WHY THIS EXISTS. `theme.css` used to `@import` the families from
fonts.googleapis.com at runtime. That works on a laptop and fails silently
exactly where this product is meant to run: inside a bank, behind a proxy that
does not trust an external CA or does not allow the host at all. The failure is
not an error -- the browser falls back to the system stack, every number stops
being tabular, and the whole type system of the design quietly degrades with
nothing in the console a user would act on. It also sends a request to a third
party on every page load, which is not a thing a credit file should do.

So the files are committed and served from the same origin as the app.

SUBSETS. Latin and latin-ext only. The Google CSS ships cyrillic, cyrillic-ext,
greek, greek-ext and vietnamese for these families; this is an English-language
Indian credit product and those subsets are weight nobody loads.

DEDUPLICATION. IBM Plex Sans comes back as a VARIABLE font: css2 emits a
separate @font-face per requested weight, but all four point at the same
bytes. Written out naively that is the same 45KB file four times and four
downloads of it. Files are therefore keyed by the SHA-256 of their content, and
a file that serves several weights gets one @font-face with a weight RANGE
(`font-weight: 400 700`) -- which is also how a variable font is supposed to be
declared. IBM Plex Mono is not variable, so its six faces stay six files. The
two families land as 8 files rather than the 26 upstream offers or the 14 a
naive fetch would write.

Run it again only to refresh the files -- the output is deterministic for a
given upstream version, and `tests/test_fonts.py` checks the committed files
match what `theme.css` asks for.
"""
import hashlib
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "frontend", "src", "fonts")

CSS_URL = ("https://fonts.googleapis.com/css2"
           "?family=IBM+Plex+Sans:wght@400;500;600;700"
           "&family=IBM+Plex+Mono:wght@400;500;600&display=swap")

# css2 varies its response by User-Agent: a modern one gets woff2, an old one
# gets ttf. Asking as a current browser is the only way to be handed woff2.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")

KEEP = ("latin", "latin-ext")
BLOCK = re.compile(
    r"/\*\s*(?P<subset>[a-z-]+)\s*\*/\s*@font-face\s*\{(?P<body>[^}]*)\}",
    re.S)


def get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def field(body: str, name: str) -> str:
    found = re.search(name + r"\s*:\s*([^;]+);", body)
    return found.group(1).strip().strip("'\"") if found else ""


def main() -> int:
    if os.path.isdir(OUT):
        for stale in os.listdir(OUT):
            if stale.endswith(".woff2"):
                os.remove(os.path.join(OUT, stale))
    os.makedirs(OUT, exist_ok=True)
    css = get(CSS_URL).decode("utf-8")

    # (family, subset, content) -> the weights that file serves.
    grouped: "dict" = {}
    order = []
    by_digest = {}
    for block in BLOCK.finditer(css):
        subset = block.group("subset")
        if subset not in KEEP:
            continue
        body = block.group("body")
        family = field(body, "font-family")
        weight = field(body, "font-weight")
        src = re.search(r"url\((https://[^)]+\.woff2)\)", body)
        if not (family and weight and src):
            print("  skipped a block with no family/weight/url", file=sys.stderr)
            continue
        url = src.group(1)
        if url not in by_digest:
            data = get(url)
            by_digest[url] = data
        data = by_digest[url]
        key = (family, subset, hashlib.sha256(data).hexdigest())
        if key not in grouped:
            grouped[key] = {"weights": [], "data": data,
                            "range": field(body, "unicode-range")}
            order.append(key)
        grouped[key]["weights"].append(int(weight))

    faces = []
    for family, subset, digest in order:
        entry = grouped[(family, subset, digest)]
        weights = sorted(entry["weights"])
        slug = "%s-%s.woff2" % (family.lower().replace(" ", "-"), subset)
        if len(grouped) and any(
                k[0] == family and k[1] == subset and k[2] != digest
                for k in order):
            # More than one distinct file for this family and subset: it is not
            # a variable font, so the weight has to be in the name.
            slug = "%s-%d-%s.woff2" % (
                family.lower().replace(" ", "-"), weights[0], subset)
        with open(os.path.join(OUT, slug), "wb") as handle:
            handle.write(entry["data"])
        span = ("%d" % weights[0] if len(weights) == 1
                else "%d %d" % (weights[0], weights[-1]))
        print("  %-34s %6d bytes  %-9s weight %s"
              % (slug, len(entry["data"]), subset, span))
        faces.append({"family": family, "weight": span, "file": slug,
                      "range": entry["range"]})

    if not faces:
        print("no faces found -- did the upstream CSS format change?",
              file=sys.stderr)
        return 1

    lines = [
        "/* IBM Plex Sans and Mono, self-hosted.",
        " *",
        " * GENERATED by scripts/fetch_fonts.py -- do not hand-edit. The woff2",
        " * files next to this one are committed, so the app never reaches a",
        " * third party for its type and never silently falls back to the system",
        " * stack behind a corporate proxy. Latin subsets only: see the script.",
        " */",
    ]
    for face in faces:
        lines += [
            "@font-face {",
            "  font-family: '%s';" % face["family"],
            "  font-style: normal;",
            "  font-weight: %s;" % face["weight"],
            # `swap` would flash the fallback and reflow every table; the files
            # are same-origin and small, so `block` with a short timeout shows
            # the real face or nothing, never two different layouts.
            "  font-display: block;",
            "  src: url('./fonts/%s') format('woff2');" % face["file"],
        ]
        if face["range"]:
            lines.append("  unicode-range: %s;" % face["range"])
        lines.append("}")
    target = os.path.join(ROOT, "frontend", "src", "fonts.css")
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print("\n%d face(s) -> %s" % (len(faces), os.path.relpath(target, ROOT)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
