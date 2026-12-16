#!/usr/bin/env python3
"""Assemble ONE self-contained HTML file of the Helix app that runs the demo case with no backend.

Inputs:
  * a Vite production build of `frontend/` (index.html + one JS + one CSS asset + icon.svg);
  * a recording made by `manual_walkthrough.mjs --record=…` against a live stack: every gateway
    request the real UI made while the demo user manual's case was walked, in request order.

Output: one .html file. A fetch shim answers every gateway call from the embedded recording, and it
is STATEFUL — the recording is a timeline:
  * an ACTION (any non-GET) consumes the next recorded action with the same method + path and moves
    the case forward to that point; repeating an action already taken replays its recorded answer;
  * a READ (GET) is answered with the response recorded for that path at the current point of the
    case (the last one recorded before the next pending action), so screens change as they did live;
  * sign-in works for every persona the case used (the recorded login for that user);
  * anything outside the recorded case is refused in words, never faked.

AI in the copy is whatever the recorded stack ran — the shipped stub (provider `none`: the built-in
deterministic drafters / parsers, each labelled as such on screen) unless a model was configured.

Usage: assemble_offline_app.py <dist_dir> <recording.json> <out.html>
"""
import base64
import gzip
import json
import re
import sys
from pathlib import Path

dist, rec_path, out_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
html = (dist / "index.html").read_text()
js_href = re.search(r'<script type="module" crossorigin src="/(assets/[^"]+\.js)"></script>', html).group(1)
css_href = re.search(r'<link rel="stylesheet" crossorigin href="/(assets/[^"]+\.css)">', html).group(1)
js = (dist / js_href).read_text()
css = (dist / css_href).read_text()
icon_svg = (dist / "icon.svg").read_text() if (dist / "icon.svg").exists() else ""

rec = json.loads(rec_path.read_text())
meta = rec.get("meta", {})
snapshot = base64.b64encode(gzip.compress(json.dumps(rec, separators=(",", ":")).encode(), 9)).decode()

SHIM = r"""
(function () {
  var GW = __GW__;
  var META = __META__;
  var ready = (async function () {
    var b64 = document.getElementById("helix-recording").textContent.trim();
    var bin = Uint8Array.from(atob(b64), function (c) { return c.charCodeAt(0); });
    var text = await new Response(new Blob([bin]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
    var rec = JSON.parse(text);
    var ev = rec.events;
    var byKey = {}, byPath = {}, writes = [], logins = {}, free = {};
    ev.forEach(function (e, idx) {
      e.idx = idx;
      var key = e.m + " " + e.p, pathOnly = e.m + " " + e.p.split("?")[0];
      (byKey[key] = byKey[key] || []).push(e);
      (byPath[pathOnly] = byPath[pathOnly] || []).push(e);
      if (e.login) { if (!logins[e.login] || e.s < 400) logins[e.login] = e; }
      else if (e.m !== "GET" && e.free) free[key] = e;
      else if (e.m !== "GET") writes.push(e);
    });
    return { ev: ev, byKey: byKey, byPath: byPath, writes: writes, logins: logins, free: free };
  })();
  // The case position: the recorded index of the last action taken (restored across reloads).
  var POS_KEY = "helix.offline.position";
  function getPos() { try { var v = sessionStorage.getItem(POS_KEY); return v == null ? -1 : Number(v); } catch (e) { return -1; } }
  function setPos(v) { try { sessionStorage.setItem(POS_KEY, String(v)); } catch (e) {} }
  var realFetch = window.fetch.bind(window);
  var NO_BODY = { 101: 1, 204: 1, 205: 1, 304: 1 };
  function reply(e) {
    var body = null;
    if (!NO_BODY[e.s]) body = e.enc === "b64" ? Uint8Array.from(atob(e.b || ""), function (c) { return c.charCodeAt(0); }) : (e.b == null ? "" : e.b);
    var h = { "Content-Type": e.ct || "application/json" };
    if (e.h) Object.keys(e.h).forEach(function (k) { h[k] = e.h[k]; });
    return new Response(body, { status: e.s, headers: h });
  }
  function refuse(status, message) {
    return new Response(JSON.stringify({ status: status, message: message }), { status: status, headers: { "Content-Type": "application/json" } });
  }
  function nextWriteIdx(snap, pos) {
    for (var i = 0; i < snap.writes.length; i++) if (snap.writes[i].idx > pos) return snap.writes[i].idx;
    return Infinity;
  }
  function pickRead(list, bound) {
    var best = null, future = null;
    for (var i = 0; i < list.length; i++) {
      var e = list[i];
      if (e.idx < bound) { if (!best || e.idx > best.idx) best = e; }
      else if (!future || e.idx < future.idx) future = e;
    }
    return best || future;
  }
  window.fetch = async function (input, init) {
    var url = typeof input === "string" ? input : (input && input.url) || String(input);
    if (url.indexOf(GW) !== 0) return realFetch(input, init);
    var method = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
    if (method === "OPTIONS") return new Response(null, { status: 204 });
    var u = new URL(url), path = u.pathname + u.search, key = method + " " + path;
    var snap = await ready;
    await new Promise(function (r) { setTimeout(r, 30); });
    if (u.pathname === "/config/api/auth/login" && method === "POST") {
      var who = "";
      try { who = JSON.parse((init && init.body) || "{}").username || ""; } catch (e) {}
      var l = snap.logins[who];
      if (l) return reply(l);
      return refuse(401, "In this offline copy, sign in as one of the case's personas: " + Object.keys(snap.logins).sort().join(", ") + ".");
    }
    var pos = getPos();
    if (method === "GET") {
      var hit = pickRead(snap.byKey[key] || [], nextWriteIdx(snap, pos)) || pickRead(snap.byPath[method + " " + u.pathname] || [], nextWriteIdx(snap, pos));
      if (hit) return reply(hit);
      (window.__helixMisses = window.__helixMisses || []).push(key);
      return refuse(404, "Not part of this offline copy (" + u.pathname + "). Run the live stack to open it.");
    }
    var same = snap.writes.filter(function (w) { return w.m + " " + w.p === key; });
    // The case moves one step at a time: an action advances it only within the current step or the next one.
    var curStep = 0;
    for (var i = 0; i < snap.writes.length; i++) if (snap.writes[i].idx <= pos) curStep = snap.writes[i].st || curStep;
    var aheadAll = same.filter(function (w) { return w.idx > pos; });
    var ahead = aheadAll.filter(function (w) { return (w.st || 0) <= curStep + 1; })[0];
    if (ahead) { setPos(ahead.idx); return reply(ahead); }
    var done = same.filter(function (w) { return w.idx <= pos; }).pop();
    if (done) return reply(done);
    if (snap.free[key]) return reply(snap.free[key]);
    if (aheadAll.length) return refuse(409, "In this offline copy the case follows the user manual's order: that action comes at step " + aheadAll[0].st + ". Finish the earlier steps first.");
    (window.__helixMisses = window.__helixMisses || []).push(key);
    return refuse(409, "This offline copy plays the demo case in the user manual. That action is not part of it, so nothing was saved. Run the live stack to do it for real.");
  };
  // Images (a FinExtract source page) and download links point at the gateway directly, not through fetch:
  // answer them from the recording too, as blob URLs.
  async function blobFor(url) {
    var r = await window.fetch(url);
    if (!r.ok) return null;
    return URL.createObjectURL(await r.blob());
  }
  function adoptImages(root) {
    (root.querySelectorAll ? root.querySelectorAll("img[src^='" + GW + "']") : []).forEach(function (img) {
      var src = img.getAttribute("src");
      if (img.__helixSrc === src) return;
      img.__helixSrc = src;
      blobFor(src).then(function (u) { if (u) img.src = u; });
    });
  }
  new MutationObserver(function (ms) {
    ms.forEach(function (m) {
      if (m.type === "attributes" && m.target.tagName === "IMG") adoptImages(m.target.parentNode || document);
      m.addedNodes && m.addedNodes.forEach(function (n) { if (n.nodeType === 1) { if (n.tagName === "IMG") adoptImages(n.parentNode || document); else adoptImages(n); } });
    });
  }).observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ["src"] });
  document.addEventListener("click", function (e) {
    var a = e.target && e.target.closest && e.target.closest("a[href^='" + GW + "']");
    if (!a) return;
    e.preventDefault();
    blobFor(a.getAttribute("href")).then(function (u) {
      if (u) window.open(u, "_blank");
      else alert("That file is not part of this offline copy. Run the live stack to open it.");
    });
  }, true);
  window.__helixOffline = { meta: META, position: getPos, reset: function () { setPos(-1); location.reload(); } };
  try { if (navigator.serviceWorker) navigator.serviceWorker.register = function () { return Promise.reject(new Error("offline copy")); }; } catch (e) {}
  window.addEventListener("DOMContentLoaded", function () {
    var r = document.createElement("div");
    r.id = "helix-offline-ribbon";
    r.setAttribute("role", "status");
    r.innerHTML = "Offline copy · demo case recorded " + (META.recordedAt || "") + " · stub AI · <a href='#' id='helix-offline-reset'>restart the case</a>";
    document.body.appendChild(r);
    document.getElementById("helix-offline-reset").addEventListener("click", function (e) { e.preventDefault(); window.__helixOffline.reset(); });
  });
})();
""".replace("__GW__", json.dumps(meta.get("gateway", "http://localhost:8080"))).replace("__META__", json.dumps(meta))

RIBBON_CSS = """
#helix-offline-ribbon{position:fixed;left:12px;bottom:12px;z-index:2147483000;padding:6px 12px;
border-radius:999px;font:600 11px/1.3 Inter,system-ui,sans-serif;letter-spacing:.02em;
background:#0b2e3a;color:#fff;opacity:.92;box-shadow:0 2px 8px rgba(0,0,0,.2)}
#helix-offline-ribbon a{color:#9fe3f0;text-decoration:underline}
@media print{#helix-offline-ribbon{display:none}}
"""


def no_close(s: str) -> str:
    """Make a payload safe inside a <script> / <style> element."""
    return s.replace("</script", "<\\/script").replace("</style", "<\\/style")


icon = ('<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,'
        + base64.b64encode(icon_svg.encode()).decode() + '" />\n') if icon_svg else ""
kept = []
for line in html.splitlines():
    s = line.strip()
    if s.startswith(('<link rel="manifest"', '<link rel="icon"', '<link rel="apple-touch-icon"',
                     '<script type="module"', '<link rel="stylesheet" crossorigin')):
        continue
    kept.append(line)
page = "\n".join(kept)
inject = (f"    {icon}"
          f"    <style>{no_close(css)}{RIBBON_CSS}</style>\n"
          f'    <script id="helix-recording" type="application/octet-stream">{snapshot}</script>\n'
          f"    <script>{no_close(SHIM)}</script>\n"
          f'    <script type="module">{no_close(js)}</script>\n')
page = page.replace("</head>", inject + "</head>", 1)
out_path.write_text(page)
n = len(rec.get("events", []))
w = sum(1 for e in rec.get("events", []) if e.get("m") != "GET" and not e.get("login"))
print(f"wrote {out_path} ({out_path.stat().st_size / 1e6:.1f} MB) · {n} recorded responses, {w} actions, "
      f"{len(snapshot) / 1e6:.1f} MB compressed")
