#!/usr/bin/env node
/**
 * ENG-09 — lazy-chunk waterfalls, measured STACK-FREE on a production build: `vite preview` of a dist directory on an
 * OS-assigned port, the gateway answered inside the browser (stackfree_common.mjs fakeGateway), the network
 * throttled through CDP so a waterfall shows. Nothing reaches a Helix service.
 *
 * For each build it reports:
 *   - the entry's modulepreload links and chunk sizes (index.html, dist/assets);
 *   - shell ready (the top bar) and first page ready (#/deals: its page header, no placeholder) from navigation start;
 *   - opening a SIBLING tab of the same workbench after a short idle: how many page chunks were still fetched at the
 *     click, and the time from the click to that page's header.
 *
 * Asserted on the build under test (the last --dist, default ./dist): the shell's vendor chunks are modulepreloaded,
 * the entry's static imports are all preloaded, and the sibling tab opens with NO chunk request of its own (prefetched
 * while idle). An earlier build passed with --dist BEFORE --dist AFTER is reported only, for the comparison.
 *
 *   npm run build && node e2e/stackfree_chunks.mjs [--dist <before-dir>] [--dist <after-dir>] [--latency 150]
 *   (npm run e2e:stackfree:chunks)
 */
import fs from "fs";
import path from "path";
import { preview } from "vite";
import { FRONTEND } from "./e2e_common.mjs";
import { freePort, launchBrowser, fakeGateway, reporter } from "./stackfree_common.mjs";

const args = process.argv.slice(2);
const dists = [];
let latency = 150;
for (let i = 0; i < args.length; i++) {
  if (args[i] === "--dist") dists.push(path.resolve(args[++i]));
  else if (args[i] === "--latency") latency = Number(args[++i]);
}
if (dists.length === 0) dists.push(path.join(FRONTEND, "dist"));
const R = reporter("stack-free chunk timing suite");

function chunkFacts(dir) {
  const html = fs.readFileSync(path.join(dir, "index.html"), "utf8");
  const entry = /<script type="module"[^>]*src="\/assets\/([^"]+)"/.exec(html)?.[1];
  const preloads = [...html.matchAll(/<link rel="modulepreload"[^>]*href="\/assets\/([^"]+)"/g)].map((m) => m[1]);
  const assets = fs.readdirSync(path.join(dir, "assets"));
  const js = assets.filter((f) => f.endsWith(".js"));
  const size = (f) => fs.statSync(path.join(dir, "assets", f)).size;
  const entrySrc = entry ? fs.readFileSync(path.join(dir, "assets", entry), "utf8") : "";
  const staticImports = [...entrySrc.matchAll(/(?:^|[;\n}])\s*import\s*(?:[^"'()]*?from\s*)?["']\.\/([^"']+\.js)["']/g)].map((m) => m[1]);
  return {
    entry, entryBytes: entry ? size(entry) : 0, preloads, preloadBytes: preloads.reduce((s, f) => s + size(f), 0),
    staticImports: [...new Set(staticImports)], jsChunks: js.length, jsBytes: js.reduce((s, f) => s + size(f), 0),
  };
}

function handler(req) {
  if (req.path === "/config/api/security/mode") return { json: { mode: "none", oidc: false, ldap: false, secured: false } };
  if (req.path === "/auth/mode") return { json: { mode: "PERMISSIVE", enforced: false, securityMode: "none" } };
  if (req.path === "/config/api/auth/me") return { json: { actor: "rm.user", roles: ["RM"], expiresAtMillis: Date.now() + 3600e3 } };
  if (req.path === "/config/api/code-values") return { json: [] };
  if (req.path.startsWith("/config/api/code-values/")) return { json: { domain: req.path.split("/").pop(), values: [] } };
  if (req.path === "/origination/api/applications") {
    return { json: [{ reference: "HLX-STACKFREE-1", counterpartyRef: "CP-1", counterpartyName: "Harness Ltd", status: "DRAFT", requestedAmount: 1000000, currency: "INR", createdAt: "2026-12-01T00:00:00Z" }] };
  }
  if (req.method !== "GET") return { json: {} };
  return { json: [] };
}

async function measure(browser, dir, idleMs) {
  const port = await freePort();
  const server = await preview({
    root: FRONTEND, configFile: path.join(FRONTEND, "vite.config.ts"), logLevel: "error",
    build: { outDir: dir }, preview: { host: "127.0.0.1", port, strictPort: true },
  });
  const base = `http://127.0.0.1:${port}`;
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    await fakeGateway(context, handler);
    await context.addInitScript(() => {
      try {
        sessionStorage.setItem("helix.token", "tok-stackfree");
        sessionStorage.setItem("helix.actor", "rm.user");
        sessionStorage.setItem("helix.roles", "[\"RM\"]");
      } catch { /* blocked */ }
    });
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    await cdp.send("Network.enable");
    await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
    await cdp.send("Network.emulateNetworkConditions", { offline: false, latency, downloadThroughput: 1.25e6, uploadThroughput: 1.25e6 });
    const chunks = [];
    page.on("request", (r) => { const u = new URL(r.url()); if (u.origin === base && u.pathname.startsWith("/assets/") && u.pathname.endsWith(".js")) chunks.push({ at: Date.now(), file: u.pathname.slice(8) }); });
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    const t0 = Date.now();
    await page.goto(`${base}/?nav=modules#/deals`);
    await page.waitForSelector(".topbar", { timeout: 60000 });
    const shellMs = Date.now() - t0;
    await page.waitForFunction(() => !!document.querySelector(".content .page-header") && !document.querySelector(".page-loading"), null, { timeout: 60000 });
    const pageMs = Date.now() - t0;
    const sibling = await page.evaluate(() => document.querySelector(".wb-tabs .wb-tab:not(.current)")?.getAttribute("data-tab") ?? null);
    const readyAt = Date.now();
    await page.waitForTimeout(idleMs);  // the reader looks at the first page, then moves along the tab strip
    const at = Date.now();
    const before = chunks.length;
    let clickMs = null, newChunks = [];
    if (sibling) {
      await page.click(`.wb-tabs .wb-tab[data-tab="${sibling}"]`);
      await page.waitForFunction((k) => document.querySelector(`.wb-tabs .wb-tab.current`)?.getAttribute("data-tab") === k
        && !!document.querySelector(".content .page-header") && !document.querySelector(".page-loading"), sibling, { timeout: 60000 });
      clickMs = Date.now() - at;
      newChunks = chunks.slice(before).filter((c) => c.at - at < clickMs + 1).map((c) => c.file);
    }
    // When the sibling's own page chunk was first asked for, from the moment the first page was ready.
    const sibFile = sibling ? chunks.find((c) => c.file.toLowerCase().startsWith(sibling.toLowerCase()))
      ?? chunks.find((c) => newChunks.includes(c.file)) : null;
    const sibRequestedMs = sibFile ? sibFile.at - readyAt : null;
    await context.close();
    const ownAtClick = !!sibling && newChunks.some((f) => f.toLowerCase().startsWith(`${sibling.toLowerCase()}-`));
    return { shellMs, pageMs, sibling, clickMs, chunksAtClick: newChunks, chunksBeforeClick: before, sibRequestedMs, ownAtClick, errors };
  } finally {
    await new Promise((r) => server.httpServer.close(r));
  }
}

const browser = await launchBrowser();
const results = [];
try {
  for (const dir of dists) {
    const facts = chunkFacts(dir);
    const quick = await measure(browser, dir, 300);
    const timing = await measure(browser, dir, 2500);
    results.push({ dir, facts, timing, quick });
    R.section(`${path.basename(path.dirname(dir))}/${path.basename(dir)}`);
    console.log(`  entry ${facts.entry} ${facts.entryBytes} B; modulepreload ${facts.preloads.length} (${facts.preloadBytes} B): ${facts.preloads.join(", ") || "none"}`);
    console.log(`  ${facts.jsChunks} JS chunks, ${facts.jsBytes} B in all`);
    for (const [label, m] of [["idle 2.5 s", timing], ["idle 0.3 s", quick]]) {
      console.log(`  [${label}] latency ${latency} ms, 10 Mbit/s: shell ready ${m.shellMs} ms, #/deals ready ${m.pageMs} ms; ${m.chunksBeforeClick} chunks fetched by the click`);
      console.log(`  [${label}] sibling tab ${m.sibling}: its chunk asked for ${m.sibRequestedMs} ms after #/deals was ready; ready ${m.clickMs} ms after the click; its own chunk fetched AT the click: ${m.ownAtClick ? "YES (waterfall)" : "no"}; ${m.chunksAtClick.length} request(s) in flight then${m.chunksAtClick.length ? `: ${m.chunksAtClick.join(", ")}` : ""}`);
    }
  }
  const last = results[results.length - 1];
  R.section("asserted on the build under test");
  R.check("the shell's vendor chunks are modulepreloaded from index.html", last.facts.preloads.some((f) => f.startsWith("vendor-react")) && last.facts.preloads.length >= 3, last.facts.preloads.join(", "));
  R.check("every static import of the entry is preloaded (no second round trip for the shell)",
    last.facts.staticImports.every((f) => last.facts.preloads.includes(f)), JSON.stringify(last.facts.staticImports));
  R.check("the first page renders (signed in, #/deals) with no page error", last.timing.pageMs > 0 && last.timing.errors.length === 0, last.timing.errors.join(" | "));
  R.check("a sibling tab of the open workbench exists to open", !!last.timing.sibling);
  R.check("after 2.5 s idle the sibling tab opens with NO chunk request at all", last.timing.chunksAtClick.length === 0, last.timing.chunksAtClick.join(", "));
  R.check("after 0.3 s idle the sibling's own chunk was already fetched (asked for before the click; siblings go first)",
    !last.quick.ownAtClick && last.quick.sibRequestedMs !== null && last.quick.sibRequestedMs < 300, JSON.stringify({ own: last.quick.ownAtClick, at: last.quick.sibRequestedMs }));
} catch (e) {
  R.check("suite ran to the end", false, e?.stack ?? String(e));
} finally {
  await browser.close().catch(() => {});
}
process.exit(R.done(5) ? 0 : 1);
