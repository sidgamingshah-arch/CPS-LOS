#!/usr/bin/env python3
"""Render docs/DEMO-USER-MANUAL.md as one self-contained, printable HTML page (needs the `markdown` package).

Usage: render_manual.py <manual.md> <out.html>
"""
import sys
from pathlib import Path

import markdown

src, out = Path(sys.argv[1]), Path(sys.argv[2])
body = markdown.markdown(src.read_text(encoding="utf-8"), extensions=["tables", "fenced_code", "sane_lists", "toc"])
title = "Helix — demo user manual"
CSS = """
:root{--ink:#0d2633;--body:#28404c;--muted:#5d7380;--line:#d9e2e7;--soft:#f3f7f9;--accent:#006d89}
@media (prefers-color-scheme: dark){:root{--ink:#e8f0f3;--body:#c9d6dc;--muted:#93a7b1;--line:#2a3d47;--soft:#14232b;--accent:#5cc3db}
body{background:#0b171d}}
body{margin:0;background:#fff;color:var(--body);font:15px/1.6 Inter,system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:900px;margin:0 auto;padding:32px 20px 64px}
h1{color:var(--ink);font-size:28px;margin:0 0 8px}h2{color:var(--ink);font-size:21px;margin:36px 0 10px;padding-top:12px;border-top:1px solid var(--line)}
h3{color:var(--ink);font-size:16.5px;margin:24px 0 6px}
code{font:13px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--soft);padding:1px 5px;border-radius:4px}
pre{background:var(--soft);padding:12px 14px;border-radius:8px;overflow-x:auto}pre code{background:none;padding:0}
table{border-collapse:collapse;width:100%;margin:12px 0;font-size:14px;display:block;overflow-x:auto}
th,td{border:1px solid var(--line);padding:7px 10px;text-align:left;vertical-align:top}th{background:var(--soft);color:var(--ink)}
a{color:var(--accent)}li{margin:3px 0}hr{border:0;border-top:1px solid var(--line);margin:28px 0}
@media print{body{background:#fff;color:#000}main{max-width:none;padding:0}h2{break-before:auto}pre,table{break-inside:avoid}}
"""
html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>{CSS}</style></head>
<body><main>{body}</main></body></html>
"""
out.write_text(html, encoding="utf-8")
print(f"wrote {out} ({out.stat().st_size / 1e3:.0f} kB)")
