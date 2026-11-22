#!/usr/bin/env node
/**
 * ui_contract_sweep — the browser half of docs/UI-CONTRACT.md §15 (foundation-owned).
 *
 *   E2E_BASE_URL=http://127.0.0.1:5183 node e2e/ui_contract_sweep.mjs [--routes=risklab,cad] \
 *        [--widths=1440,390] [--report=path.json] [--foundation-only] [--report-only]
 *
 * Needs the stack (gateway) and a Vite serving the UI. Per route, at each width, it asserts:
 *
 *   FOUNDATION-owned (the shell; must pass from the foundation commit on)
 *     F1 shell-screen      the topbar breadcrumb names the registry label
 *     F2 url-hash          the URL hash is #/<view>[/<deal>] (the deal for deal- and record-scoped screens)
 *     F3 chrome-height     ≤ 120 px of chrome above .content at 390 px (§1.8 / critic 31 i)
 *     F4 topbar-one-row    the topbar is a single row at ≥ 1280 px
 *     F5 shell-overflow    topbar and governance strip fit the viewport (the strip's own content too:
 *                          scrollWidth ≤ clientWidth, so no promise is clipped behind a hidden scroll)
 *     F6 shell-marks       no .badge.err / .badge.ai in the chrome (the triad is allow-listed), and on
 *                          provider=none no AI-purple Credit Intel launcher / dock header (class-based
 *                          tints a badge check cannot see)
 *     F7 deal-chip         no topbar deal chip while a .deal-bar is on screen (critic 13)
 *     F10 chrome-tap       390: every topbar control has a ≥ 40 × 40 HIT AREA (probed with
 *                          elementFromPoint, so a ::after hit-area extension counts), and every
 *                          sortable DataTable header cell (whose button's ::after fills it) is ≥ 40 × 40
 *     F11 popover-viewport 390 (once per width): the notification bell's panel opens inside the viewport
 *     F8 errors-shell      no console / page error ATTRIBUTED to a foundation file: a React warning
 *                          that names its component ("Check the render method of `X`") by X's
 *                          component-stack frame, else the file that defines X; any other error
 *                          only when all its /src/ frames are foundation files (see
 *                          attribute()). A deliberate "[ui-contract] …" misuse diagnostic is the
 *                          CALLING page's fault → P3.
 *   PAGE-owned (each page unit makes its own routes pass)
 *     P1 page-header       exactly one .page-header whose h1 equals the registry label
 *     P2 overflow          §14 with the overflow clip disabled and the header InfoDot opened
 *     P3 errors            no console / page errors not attributed to a foundation file
 *     P4 marks             no .badge.err / .badge.ai inside .content
 *     P5 deal-bar          deal-scoped: .deal-bar shows the sample deal
 *     P6 tap-targets       390: buttons / links / tabs ≥ 40 px tall ANYWHERE on the page, not only in the
 *                          first viewport (dense tables exempt)
 *     P7 not-covered       390: nothing fixed covers a button once it is scrolled to the middle of the
 *                          viewport (each candidate is scrolled into view before elementFromPoint)
 *     P8 fixed-width       390: no fixed-width input / select wider than 160 px outside a scroll container
 *                          (whole page)
 *     P9 provider-none     provider=none: no .gov-badge.ai inside .content (ActorTypeChip "AI" rows —
 *                          identified by data-chip="actor-type", not by their text — and the Model
 *                          Builder prompt-field badge are allow-listed)
 *     P10 no-raw-json      no raw JSON visible (§8A): every visible text run and title attribute in
 *                          .content, open dialogs and toasts is tested against the serialised-structure
 *                          shapes ({"k": / "k": value / [object Object] / a Java Map toString
 *                          {a=1, b=…} / a Java List or Set toString in prose [A, B], "one of [A]",
 *                          §8A.7); anything inside [data-raw-json-editor] (the explicit raw-JSON
 *                          editor tab) and iframes is skipped. A FAILING check.
 *
 * SAMPLE_REF: env, else $E2E_FIXTURES' sampleRef (contract_fixtures.mjs), else the first sanctioned
 * deal (APPROVED / CONDITIONALLY_APPROVED / DISBURSED) on the gateway. Writes a JSON report and exits
 * 1 when an assertion fails — with --foundation-only, only when a FOUNDATION assertion fails; with
 * --report-only it always exits 0 (a work-list run: read the report, nothing is gated).
 */
import fs from "fs";
import os from "os";
import path from "path";
import { BASE, GW, FRONTEND, registry, launch, login, gw } from "./e2e_common.mjs";

const argv = process.argv.slice(2);
const opt = (n) => { const a = argv.find((x) => x.startsWith(`--${n}=`)); return a ? a.slice(n.length + 3) : undefined; };
const FOUNDATION_ONLY = argv.includes("--foundation-only");
const REPORT_ONLY = argv.includes("--report-only");
const WIDTHS = (opt("widths") || "1440,390").split(",").map(Number).filter(Boolean);
const REPORT = opt("report") || path.join(os.tmpdir(), "helix-ui-contract-sweep.json");
const FIXTURES = process.env.E2E_FIXTURES || path.join(os.tmpdir(), "helix-contract-fixtures.json");
const FOUNDATION_FILES = new Set(["src/ui.tsx", "src/App.tsx", "src/app-context.tsx", "src/screens.ts", "src/governed.tsx",
  "src/api.ts", "src/xai.tsx", "src/PeerBenchmark.tsx", "src/CommandPalette.tsx", "src/CopilotDock.tsx", "src/CopilotPanel.tsx",
  "src/notification-center.tsx", "src/pages/PostureChip.tsx", "src/role-scope.ts", "src/authz.ts", "src/main.tsx"]);

/* ---- error attribution (F8 vs P3) ------------------------------------------------------------
   A console error's Playwright location is wherever console.error was CALLED — for every React
   warning that is react-dom's dev bundle under node_modules/.vite, never a /src/ file — so the
   location alone can never pin a React warning on the foundation. Attribute it instead by the
   component the warning names, mapped to the file that defines that component. */
const SRC_DIR = path.join(FRONTEND, "src");
function walkSrc(dir) {
  const out = [];
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) out.push(...walkSrc(p));
    else if (/\.(tsx|ts)$/.test(e.name) && !/\.d\.ts$/.test(e.name)) out.push(p);
  }
  return out;
}
/** Component name → the src files that define it (function X / const X = …). */
const DEFINED_IN = (() => {
  const m = new Map();
  for (const abs of walkSrc(SRC_DIR)) {
    const rel = path.relative(FRONTEND, abs).split(path.sep).join("/");
    const src = fs.readFileSync(abs, "utf8");
    for (const x of src.matchAll(/(?:^|\n)\s*(?:export\s+)?(?:default\s+)?(?:function\s+([A-Z]\w*)|(?:const|let)\s+([A-Z]\w*)\s*(?::[^=\n]+)?=)/g)) {
      const name = x[1] ?? x[2];
      if (!m.has(name)) m.set(name, new Set());
      m.get(name).add(rel);
    }
  }
  return m;
})();
/** "http://host/src/pages/X.tsx?t=1:2:3" → "src/pages/X.tsx" (null outside /src/). */
function srcFileOf(url) {
  const m = /\/(src\/[^?:#)\s]+\.(?:tsx|ts))/.exec(String(url || ""));
  return m ? m[1] : null;
}
const isFoundation = (file) => !!file && FOUNDATION_FILES.has(file);
/**
 * → {owner: "foundation" | "page" | "unknown", file?, why}. Order:
 *  1. "[ui-contract] …" — a primitive reporting its own MISUSE (e.g. PageHeader variant="banner" off
 *     the allow-list): the calling page is at fault, even though ui.tsx logged it.
 *  2. a React warning naming its component ("Check the render method of `X`" / "… using <X>"):
 *     X's frame in the component stack, else the file that defines X (ambiguous names → unknown).
 *  3. otherwise the /src/ frames of the stack (and the console location): only foundation frames →
 *     foundation; innermost frame in a page → page; innermost in a foundation primitive that a page
 *     composed → unknown (booked under P3 with both files named — a component stack follows the
 *     parent chain, so a page's children inside a Card look like the Card's).
 */
function attribute(e) {
  const text = e.full || e.msg || "";
  if (/^\s*(Warning:\s*)?\[ui-contract\]/.test(text)) return { owner: "page", why: "ui-contract misuse diagnostic" };
  const named = /Check the render method of `([A-Za-z_$][\w$]*)`/.exec(text)
    || /Check the top-level render call using <([A-Za-z_$][\w$]*)>/.exec(text)
    || /while rendering a different component \(`([A-Za-z_$][\w$]*)`\)/.exec(text);
  if (named) {
    const comp = named[1];
    const frame = new RegExp(`\\bat ${comp.replace(/\$/g, "\\$")} \\(([^)]+)\\)`).exec(text);
    const fromFrame = frame ? srcFileOf(frame[1]) : null;
    if (fromFrame) return { owner: isFoundation(fromFrame) ? "foundation" : "page", file: fromFrame, why: `render method of ${comp}` };
    const defs = [...(DEFINED_IN.get(comp) ?? [])];
    if (defs.length === 1) return { owner: isFoundation(defs[0]) ? "foundation" : "page", file: defs[0], why: `render method of ${comp}` };
    return { owner: "unknown", why: `render method of ${comp} (${defs.length ? "defined in " + defs.join(", ") : "not found in src/"})` };
  }
  // No named component: use the /src/ frames (JS stack for an uncaught error, component stack for a
  // React warning), innermost first, then the console location.
  const frames = [...String(e.stack || "").matchAll(/https?:\/\/[^\s)]+/g), ...text.matchAll(/https?:\/\/[^\s)]+/g)]
    .map((x) => srcFileOf(x[0])).filter(Boolean);
  const loc = srcFileOf(e.loc);
  if (loc && !frames.includes(loc)) frames.unshift(loc);
  if (!frames.length) return { owner: "unknown", why: "no /src/ frame" };
  const pages = frames.filter((f) => !isFoundation(f) && f !== "src/App.tsx");
  if (!pages.length) return { owner: "foundation", file: frames[0], why: "only foundation frames" };
  if (!isFoundation(frames[0])) return { owner: "page", file: frames[0], why: "innermost frame" };
  // Innermost in a foundation primitive (Card, Field, Modal …) but composed by a page: a component
  // stack follows the PARENT chain, so a page's own children rendered inside a primitive look like
  // the primitive's. Not provably either side's → reported under P3 with both files named.
  return { owner: "unknown", file: frames[0], why: `innermost ${frames[0]} inside ${pages[0]}` };
}
const BENIGN = [/DevTools/i, /favicon/i, /ResizeObserver/i, /Download the React/i, /\[vite\]/i, /net::ERR_/i,
  /Failed to load resource/i, /manifest/i, /\[ui-contract\] status ".*" is not in the statusTone vocabulary/];

const REG = registry();
const SCREEN = Object.fromEntries(REG.map((s) => [s.key, s]));
const wanted = (opt("routes") || "").split(",").filter(Boolean);
const ROUTES = (wanted.length ? wanted : REG.filter((s) => s.nav).map((s) => s.key)).filter((k) => {
  if (!SCREEN[k]) { console.error(`unknown route ${k}`); process.exit(2); }
  return true;
});
const DEAL_CTX = new Set(["deal", "record-deal"]);
const REF_IN_URL = new Set(["deal", "record-deal", "record"]);

async function sampleRef() {
  if (process.env.SAMPLE_REF) return process.env.SAMPLE_REF;
  try { const f = JSON.parse(fs.readFileSync(FIXTURES, "utf8")); if (f.sampleRef) return f.sampleRef; } catch { /* none */ }
  const r = await gw("GET", "/origination/api/applications");
  const d = (r.data || []).find((x) => ["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"].includes(String(x.status).toUpperCase()));
  if (!d) throw new Error("no sanctioned deal for SAMPLE_REF — run e2e/contract_fixtures.mjs or set SAMPLE_REF");
  return d.reference;
}
async function providerIsNone() {
  const r = await gw("GET", "/config/api/governance/llm/config");
  return r.status === 200 && String(r.data?.provider || "").toLowerCase() === "none";
}

const SAMPLE = await sampleRef();
const PROVIDER_NONE = await providerIsNone();
console.log(`ui_contract_sweep: ${ROUTES.length} route(s) × [${WIDTHS.join(", ")}] · sample ${SAMPLE} · provider ${PROVIDER_NONE ? "none" : "live / unknown"} · ${BASE} → ${GW}`);

const results = [];
const popoverChecked = new Set();   // F11 runs once per width
for (const width of WIDTHS) {
  const height = width <= 640 ? 844 : 900;
  const { browser, page } = await launch({ width, height });
  let current = "login";
  const errors = [];
  page.on("pageerror", (e) => errors.push({ route: current, hard: true, msg: String(e?.message || e), full: String(e?.message || e), stack: String(e?.stack || ""), loc: "" }));
  page.on("console", (m) => {
    if (m.type() !== "error") return;
    const t = m.text();
    if (BENIGN.some((re) => re.test(t))) return;
    const loc = m.location()?.url || "";
    errors.push({ route: current, hard: false, msg: t.slice(0, 300), full: t, stack: "", loc });
  });
  try {
    await login(page);
    // Seed the active deal once through a deep link; every later deal-scoped route is opened WITHOUT
    // the ref, so the sweep proves the shell carries the deal across modules (contract §2.8).
    await page.goto(`${BASE}/#/risklab/${SAMPLE}`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => document.querySelector(".crumb-screen")?.textContent?.trim() === "Risk Lab", null, { timeout: 15000 });

    for (const key of ROUTES) {
      const s = SCREEN[key];
      current = key;
      const before = errors.length;
      const checks = [];
      const add = (id, owner, pass, detail = "") => checks.push({ id, owner, pass: !!pass, detail });
      try {
        await page.goto(`${BASE}/#/${key}`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(({ key, label }) =>
          document.querySelector(".content")?.getAttribute("data-view") === key
          && document.querySelector(".crumb-screen")?.textContent?.trim() === label,
          { key, label: s.label }, { timeout: 15000 });
        await page.waitForTimeout(1400);
        const m = await page.evaluate(({ width, providerNone }) => {
          const q = (sel, root = document) => Array.from(root.querySelectorAll(sel));
          const content = document.querySelector(".content");
          const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && cs.display !== "none"; };
          const headers = content ? q(".page-header", content) : [];
          const chrome = (sel) => q(sel).filter((el) => !content?.contains(el));
          const topbar = document.querySelector(".topbar");
          const strip = document.querySelector(".gov-strip");
          const tb = topbar?.getBoundingClientRect();
          const rowItems = topbar ? q(".hamburger, .crumbs, .deal-chip, .topsearch, .topbar-triad, .notif-bell, .topbar-actor", topbar).filter(vis) : [];
          // One row = every visible topbar item crosses a common horizontal line.
          const rects = rowItems.map((e) => e.getBoundingClientRect());
          const oneRow = rects.length === 0 || Math.max(...rects.map((r) => r.top)) < Math.min(...rects.map((r) => r.bottom));
          return {
            hash: location.hash,
            crumb: document.querySelector(".crumb-screen")?.textContent?.trim() ?? null,
            headers: headers.length,
            h1: headers.map((h) => h.querySelector("h1")?.textContent?.trim() ?? null),
            contentTop: content ? Math.round(content.getBoundingClientRect().top + window.scrollY) : null,
            topbarH: tb ? Math.round(tb.height) : null,
            topbarRows: oneRow ? 1 : 2,
            shellOverflow: [topbar, strip].filter(Boolean).map((el) => ({ cls: el.className, sw: el.scrollWidth, cw: el.clientWidth, right: Math.round(el.getBoundingClientRect().right) }))
              .filter((x) => x.right > innerWidth + 1 || x.sw > x.cw + 1),
            chromeMarks: chrome(".badge.err, .badge.ai").length + chrome(".gov-badge.ai").filter((e) => !e.closest(".topbar-triad")).length,
            // The AI colour as the browser resolves it, compared with the launcher / dock header.
            aiTintedShell: (() => {
              if (!providerNone) return [];
              const probe = document.createElement("span");
              probe.style.background = "var(--ai)";
              document.body.appendChild(probe);
              const ai = getComputedStyle(probe).backgroundColor;
              probe.remove();
              return [".copilot-fab", ".copilot-dock-head"].filter((sel) => {
                const el = document.querySelector(sel);
                if (!el) return false;
                const cs = getComputedStyle(el);
                return cs.backgroundColor === ai || /120,\s*32,\s*128|250,\s*246,\s*251/.test(cs.backgroundImage);
              });
            })(),
            contentMarks: content ? q(".badge.err, .badge.ai", content).length : 0,
            // ActorTypeChip's AI row chip is the audit record's own actorType — allow-listed by its
            // data-chip marker (and its exact text), never by text alone.
            aiInContent: content ? q(".gov-badge.ai", content)
              .filter((e) => !(e.getAttribute("data-chip") === "actor-type" && e.textContent?.trim() === "AI")).length : 0,
            dealBar: (() => { const b = content?.querySelector(".deal-bar"); return b ? b.getAttribute("data-deal") : null; })(),
            dealChip: !!document.querySelector(".topbar .deal-chip"),
            width,
          };
        }, { width, providerNone: PROVIDER_NONE });

        // F1 / F2
        add("F1 shell-screen", "foundation", m.crumb === s.label, `crumb=${m.crumb}`);
        const expectHash = `#/${key}${REF_IN_URL.has(s.context) ? `/${SAMPLE}` : ""}`;
        add("F2 url-hash", "foundation", m.hash === expectHash || m.hash.startsWith(expectHash + "?"), `hash=${m.hash} expected=${expectHash}`);
        if (width <= 640) add("F3 chrome-height", "foundation", m.contentTop != null && m.contentTop <= 120, `content top ${m.contentTop}px`);
        if (width >= 1280) add("F4 topbar-one-row", "foundation", m.topbarRows <= 1 && (m.topbarH ?? 99) <= 72, `rows=${m.topbarRows} h=${m.topbarH}`);
        add("F5 shell-overflow", "foundation", m.shellOverflow.length === 0, JSON.stringify(m.shellOverflow));
        add("F6 shell-marks", "foundation", m.chromeMarks === 0 && m.aiTintedShell.length === 0,
          `${m.chromeMarks} err/ai badge(s) in the chrome${m.aiTintedShell.length ? ` · AI-tinted on provider=none: ${m.aiTintedShell.join(", ")}` : ""}`);
        if (m.dealBar !== null) add("F7 deal-chip", "foundation", !m.dealChip, "topbar deal chip shown beside a .deal-bar");

        // P1
        add("P1 page-header", "page", m.headers === 1 && m.h1[0] === s.label, `headers=${m.headers} h1=${JSON.stringify(m.h1)}`);

        // P2 — overflow with the clip disabled and the header InfoDot opened
        let unclip = null;
        try { unclip = await page.addStyleTag({ content: "html,body{overflow-x:visible !important}" }); } catch { /* measured clipped */ }
        const dot = await page.$(".content .page-header .info-dot");
        if (dot) { await dot.click().catch(() => {}); await page.waitForTimeout(150); }
        const ov = await page.evaluate(() => {
          const content = document.querySelector(".content");
          const iw = innerWidth;
          const bad = [];
          if (content) {
            for (const el of content.querySelectorAll("*")) {
              const r = el.getBoundingClientRect();
              if (r.width === 0 || r.right <= iw + 1) continue;
              let p = el.parentElement, scrolled = false;
              while (p && p !== content.parentElement) {
                const ox = getComputedStyle(p).overflowX;
                if (ox === "auto" || ox === "scroll" || ox === "hidden" || ox === "clip") { scrolled = true; break; }
                p = p.parentElement;
              }
              if (!scrolled && getComputedStyle(el).position !== "fixed") {
                bad.push(`${el.tagName.toLowerCase()}${el.className && typeof el.className === "string" ? "." + el.className.trim().split(/\s+/).slice(0, 2).join(".") : ""} right=${Math.round(r.right)}`);
                if (bad.length >= 4) break;
              }
            }
          }
          return { sw: Math.max(document.body.scrollWidth, document.documentElement.scrollWidth), iw, bad };
        });
        add("P2 overflow", "page", ov.sw <= ov.iw + 1 && ov.bad.length === 0, `scrollWidth ${ov.sw} vs ${ov.iw}${ov.bad.length ? " · " + ov.bad.join(" | ") : ""}`);
        await page.keyboard.press("Escape").catch(() => {});
        // The later checks measure the page as users get it: the shell's overflow clip restored.
        if (unclip) { try { await unclip.evaluate((el) => el.remove()); } catch { /* page navigated */ } }

        // P4 / P5 / P9
        add("P4 marks", "page", m.contentMarks === 0, `${m.contentMarks} .badge.err/.badge.ai in .content`);
        if (DEAL_CTX.has(s.context)) add("P5 deal-bar", "page", m.dealBar === SAMPLE, `deal-bar=${m.dealBar ?? "absent"}`);
        if (PROVIDER_NONE) {
          const allowed = key === "modelbuilder" ? 1 : 0;
          add("P9 provider-none", "page", m.aiInContent <= allowed, `${m.aiInContent} AI chip(s) in .content on provider=none`);
        }

        // P10 — no raw JSON visible (§8A). Text runs (each element's own text nodes, plus the whole
        // text of a <pre> / <code>) and title attributes inside .content, open dialogs and toasts.
        const rawJson = await page.evaluate(() => {
          // The four serialised shapes, plus two the audit found on screen: a JSON string array
          // (["b1225e…"]) and a raw key dump — two camelCase / SCREAMING_SNAKE "key: value" pairs in
          // a row ("facilityReference: FAC-1 · facilityType: TERM_LOAN", "EBITDA_MARGIN: 0.18 · NET_MARGIN: …").
          // And a Java List / Set toString inside prose: two or more bare tokens in brackets ("[CCC, D]",
          // "[BOARD_COMMITTEE, CAD_OPS]"; a markdown link "[a, b](url)" excepted), or a ONE-element one
          // after the phrases a server sentence puts it behind ("needs one of [POLICY_APPROVER]").
          const KEY = "(?:[a-z]+(?:[A-Z][a-z0-9]*)+|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)";
          const SHAPES = [/[{[]\s*"[^"\n]{1,60}"\s*:/, /"\w+"\s*:\s*("|\d|\{|\[|true|false|null)/, /\[object Object\]/, /\{\w+=[^}]+,\s*\w+=/,
            /\[\s*"[^"\n]*"\s*(,\s*"[^"\n]*"\s*)*\]/,
            new RegExp(`(?:^|[^\\w])${KEY}:\\s*[^·;\\n]{1,60}?\\s*[·;,]\\s*${KEY}:`),
            /\[[A-Za-z][\w.\-]*(?:,\s*[A-Za-z][\w.\-]*)+\](?!\()/,
            /\b(?:one of|has|of|to)\s\[[A-Z][A-Z0-9_\-]*\]/];
          const roots = [document.querySelector(".content"), ...document.querySelectorAll('[role="dialog"], .toast')]
            .filter((r, i, all) => r && !all.some((o, j) => j !== i && o && o !== r && o.contains(r)));
          const skip = (el) => !!el.closest("[data-raw-json-editor], iframe, script, style, noscript, textarea");
          const shown = (el) => typeof el.checkVisibility !== "function" || el.checkVisibility({ visibilityProperty: true });
          const where = (el) => {
            const card = el.closest(".card, [role=dialog], .toast");
            const h = card?.querySelector("h3, h2, .qc-head h3")?.textContent?.trim();
            const cls = typeof el.className === "string" && el.className.trim() ? "." + el.className.trim().split(/\s+/).slice(0, 2).join(".") : "";
            return `${el.tagName.toLowerCase()}${cls}${h ? ` in "${h.slice(0, 40)}"` : ""}`;
          };
          const hits = [];
          const seen = new Set();
          const test = (text, el, how) => {
            for (const re of SHAPES) {
              const m = re.exec(text);
              if (!m) continue;
              const key = `${how}|${text.slice(0, 80)}`;
              if (seen.has(key)) return;
              seen.add(key);
              const at = Math.max(0, m.index - 20);
              hits.push(`${where(el)}${how === "title" ? " [title]" : ""}: "${text.slice(at, at + 70).replace(/\s+/g, " ").trim()}"`);
              return;
            }
          };
          for (const root of roots) {
            for (const el of [root, ...root.querySelectorAll("*")]) {
              if (hits.length >= 6) break;
              if (skip(el) || !shown(el)) continue;
              let own = "";
              for (const n of el.childNodes) if (n.nodeType === 3) own += n.textContent;
              if (own.trim()) test(own, el, "text");
              if (el.matches("pre, code")) test(el.innerText || "", el, "text");
              const t = el.getAttribute("title");
              if (t) test(t, el, "title");
            }
          }
          return hits;
        });
        add("P10 no-raw-json", "page", rawJson.length === 0, rawJson.join(" | ").slice(0, 600));

        // P6 / P7 / P8 — phone only
        if (width <= 640) {
          const ph = await page.evaluate(() => {
            const content = document.querySelector(".content");
            const out = { small: [], covered: [], coveredByShell: [], fixedWide: [] };
            if (!content) return out;
            // Whole page, not only the first viewport: getBoundingClientRect works below the fold.
            // A control inside a CLOSED <details> keeps a layout box but is neither painted nor hit-testable
            // (content-visibility) — it is not on screen, so it is not measured.
            const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && cs.display !== "none" && (typeof el.checkVisibility !== "function" || el.checkVisibility({ visibilityProperty: true })) && !el.closest("details:not([open]) > :not(summary)"); };
            const label = (el) => (el.textContent || el.getAttribute("aria-label") || el.tagName).trim().slice(0, 30);
            // WCAG 2.5.8 "inline" exception: a link that sits INSIDE A SENTENCE (display:inline with
            // real words beside it in the same parent) is sized by the line it is in. A standalone
            // link is not exempt — it uses NavLink kind="chip" | "button" or a foundation chrome slot.
            const inSentence = (el) => {
              if (el.tagName !== "A" || getComputedStyle(el).display !== "inline") return false;
              const p = el.parentElement;
              if (!p) return false;
              const words = Array.from(p.childNodes).filter((n) => n !== el)
                .map((n) => (n.nodeType === 3 ? n.textContent : n.nodeType === 1 && getComputedStyle(n).display === "inline" && !n.matches("a, button") ? n.textContent : ""))
                .join(" ");
              return /[A-Za-z]{2,}/.test(words);
            };
            const buttons = [];
            for (const el of content.querySelectorAll("button, a[href], [role=tab]")) {
              if (!vis(el)) continue;
              const r = el.getBoundingClientRect();
              if (r.height < 40 && !inSentence(el) && !el.closest(".dt-table, .table-scroll table, .xai-table, td, th, .entity-picker-menu, .dp-pop")) out.small.push(`${label(el)} (${Math.round(r.height)}px)`);
              if (el.tagName === "BUTTON") buttons.push(el);
            }
            // P7: scroll each button to the middle of the viewport, then ask what is on top of it.
            const sx = window.scrollX, sy = window.scrollY;
            for (const el of buttons) {
              el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
              // The PAGE never scrolls sideways (P2 owns that); undo any horizontal window scroll
              // scrollIntoView made, so later buttons are tested where users see them.
              if (window.scrollX) window.scrollTo({ left: 0, top: window.scrollY, behavior: "instant" });
              const r = el.getBoundingClientRect();
              const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
              if (cx < 0 || cy < 0 || cx > innerWidth || cy > innerHeight) continue;
              const hit = document.elementFromPoint(cx, cy);
              if (hit && hit !== el && !el.contains(hit)) {
                const shell = hit.closest(".copilot-fab, .copilot-dock, .topbar, .gov-strip, .toast");
                (shell ? out.coveredByShell : out.covered).push(`${label(el)} under ${hit.className || hit.tagName}`);
              }
            }
            window.scrollTo({ left: sx, top: sy, behavior: "instant" });
            // F10: the chrome's hit areas (elementFromPoint, so a ::after extension counts) and the
            // sortable header cells (the .dt-sort ::after fills its th).
            // The contiguous run of pixels through the centre that still hits the control (an
            // asymmetric ::after extension counts as long as the run is ≥ 40 px).
            const hits = (el, x, y) => { const h = document.elementFromPoint(x, y); return !!h && (h === el || el.contains(h)); };
            const span = (el, cx, cy, dx, dy) => {
              let n = hits(el, cx, cy) ? 1 : 0;
              if (!n) return 0;
              for (const s of [1, -1]) for (let i = 1; i < 40; i++) { if (!hits(el, cx + s * i * dx, cy + s * i * dy)) break; n++; }
              return n;
            };
            const hitOk = (el) => {
              const r = el.getBoundingClientRect();
              const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
              return (r.height >= 40 || span(el, cx, cy, 0, 1) >= 40) && (r.width >= 40 || span(el, cx, cy, 1, 0) >= 40);
            };
            out.chromeSmall = [];
            const topbar = document.querySelector(".topbar");
            for (const el of topbar ? topbar.querySelectorAll("button, a[href]") : []) {
              if (!vis(el) || hitOk(el)) continue;
              const r = el.getBoundingClientRect();
              out.chromeSmall.push(`${label(el)} (${Math.round(r.width)}×${Math.round(r.height)})`);
            }
            for (const el of content.querySelectorAll(".dt-table thead th > .dt-sort")) {
              if (!vis(el)) continue;
              const th = el.parentElement.getBoundingClientRect();
              if (th.height < 39.5 || th.width < 39.5) out.chromeSmall.push(`sort header ${label(el)} (${Math.round(th.width)}×${Math.round(th.height)})`);
            }
            for (const el of content.querySelectorAll("input, select")) {
              if (!vis(el) || el.closest(".table-scroll, .dt, .data-table, .dt-table-wrap")) continue;
              const cs = getComputedStyle(el);
              const inlineW = parseFloat(el.style.width) || parseFloat(el.style.minWidth) || 0;
              const minW = parseFloat(cs.minWidth) || 0;
              if ((el.style.width.endsWith("px") && inlineW > 160) || minW > 160) out.fixedWide.push(`${el.tagName.toLowerCase()} ${Math.max(inlineW, minW)}px`);
            }
            for (const k of Object.keys(out)) out[k] = out[k].slice(0, 5);
            return out;
          });
          add("P6 tap-targets", "page", ph.small.length === 0, ph.small.join(" | "));
          add("P7 not-covered", "page", ph.covered.length === 0, ph.covered.join(" | "));
          add("F9 shell-covers", "foundation", ph.coveredByShell.length === 0, ph.coveredByShell.join(" | "));
          add("P8 fixed-width", "page", ph.fixedWide.length === 0, ph.fixedWide.join(" | "));
          add("F10 chrome-tap", "foundation", ph.chromeSmall.length === 0, ph.chromeSmall.join(" | "));
          // F11 — once per width: the bell's popover stays inside the viewport (§14).
          if (!popoverChecked.has(width)) {
            popoverChecked.add(width);
            const bell = await page.$(".topbar .notif-bell-btn");
            if (bell) {
              try { await bell.click(); await page.waitForSelector(".notif-panel", { timeout: 4000 }); } catch { /* reported below */ }
              const pr = await page.evaluate(() => {
                const r = document.querySelector(".notif-panel")?.getBoundingClientRect();
                return r ? { l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top), b: Math.round(r.bottom), iw: innerWidth, ih: innerHeight } : null;
              });
              add("F11 popover-viewport", "foundation", !!pr && pr.l >= 0 && pr.r <= pr.iw && pr.t >= 0 && pr.b <= pr.ih,
                pr ? `notif-panel ${pr.l}..${pr.r} × ${pr.t}..${pr.b} in ${pr.iw}×${pr.ih}` : "bell panel did not open");
              await page.keyboard.press("Escape");
            }
          }
        }
      } catch (e) {
        add("F0 render", "foundation", false, `route did not render: ${String(e?.message || e).slice(0, 200)}`);
      }
      const mine = errors.slice(before).map((e) => ({ ...e, at: attribute(e) }));
      const shellErr = mine.filter((e) => e.at.owner === "foundation");
      const pageErr = mine.filter((e) => e.at.owner !== "foundation");
      const show = (list) => list.map((e) => `${e.hard ? "[uncaught] " : ""}${e.msg.split("\n")[0].slice(0, 140)} {${e.at.owner}: ${e.at.file ?? e.at.why}}`).join(" | ").slice(0, 400);
      add("F8 errors-shell", "foundation", shellErr.length === 0, show(shellErr));
      add("P3 errors", "page", pageErr.length === 0, show(pageErr));
      results.push({ route: key, width, checks });
      const failed = checks.filter((c) => !c.pass);
      const fF = failed.filter((c) => c.owner === "foundation").length, pF = failed.length - fF;
      console.log(`${failed.length ? "FAIL" : "PASS"}  ${String(width).padStart(4)}  ${key.padEnd(22)} ${fF ? `foundation:${fF} ` : ""}${pF ? `page:${pF} ` : ""}${failed.map((c) => c.id.split(" ")[0]).join(",")}`);
    }
  } finally {
    await browser.close();
  }
}

const all = results.flatMap((r) => r.checks.map((c) => ({ ...c, route: r.route, width: r.width })));
const fail = all.filter((c) => !c.pass);
const byId = {};
for (const c of fail) byId[c.id] = (byId[c.id] || 0) + 1;
const foundationFails = fail.filter((c) => c.owner === "foundation");
const summary = {
  base: BASE, gateway: GW, sample: SAMPLE, providerNone: PROVIDER_NONE, widths: WIDTHS, routes: ROUTES.length,
  assertions: all.length, failed: fail.length, foundationFailed: foundationFails.length,
  pageFailed: fail.length - foundationFails.length, failuresById: byId,
};
fs.writeFileSync(REPORT, JSON.stringify({ summary, results }, null, 2) + "\n");
console.log(`\n================ UI CONTRACT SWEEP ================`);
console.log(JSON.stringify(summary, null, 2));
for (const c of foundationFails) console.log(`  [foundation] ${c.width} ${c.route} ${c.id}: ${c.detail}`);
console.log(`report: ${REPORT}`);
process.exit(REPORT_ONLY ? 0 : FOUNDATION_ONLY ? (foundationFails.length ? 1 : 0) : (fail.length ? 1 : 0));
