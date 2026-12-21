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
 *     F1 shell-screen      the browser tab (document.title, the shell's screen name) names the registry label
 *     F2 url-hash          the URL hash is #/<view>[/<deal>] (the deal for deal- and record-scoped screens)
 *     F3 chrome-height     ≤ 120 px of chrome above .content at 390 px (§1.8 / critic 31 i)
 *     F4 topbar-one-row    the topbar is a single row at ≥ 1280 px
 *     F5 shell-overflow    the topbar and the DEMO banner fit the viewport (scrollWidth ≤ clientWidth)
 *     F6 shell-marks       no .badge.err / .badge.ai / .gov-badge.ai in the chrome (the shell carries no
 *                          product slogans — docs/NAV-REDESIGN.md §2.4), and on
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
 *   NAVIGATION MODES (--nav=modules [default] | case | case,modules) — case navigator, contract §15:
 *     modules  today's shell: every check above, plus
 *       M1 sidebar-baseline  (once) each persona's sidebar [data-view] list and landing equal
 *                            e2e/fixtures/nav-baseline.json (captured on 3b086af) + its stated deltas (add / remove)
 *       M2 no-case-reads     no route mounts the case state in module mode (.content has no data-case-state; the
 *                            stage hubs that once did are retired) and, on a book / config / record screen, the
 *                            network shows no case-only read
 *     case     the same F / P checks with the case frame on, plus (FOUNDATION-owned)
 *       C1 frame             stage routes render .case-frame[data-stage=stageOf(key)] with the stage summary strip
 *                            ([data-stage-strip] = that stage) and the stage's tabs grouped by workbench; others none;
 *                            each retired #/stage-<x> redirects to its stage's landing
 *       C2 one-deal-bar      framed: exactly one .deal-bar in .content (the case head, data-deal = sample) and no
 *                            visible .deal-bar-picker outside .case-head (an in-body "Deal" picker is a WARN)
 *       C3 stage-bar         framed: 5 .stage-seg[data-status] in the case-rules vocabulary
 *       C4 next-action       framed: a .nba-strip or [data-nba-card]; its control, if any, is a.navlink-btn to a key
 *       C5 case-sidebar      the sidebar has home + .nav-all-modules (All screens) + the Case section: with a case
 *                            open, headed by it (.nav-case-head names the ref) with its 5 .nav-stage; with none, the
 *                            .nav-case-none state with Find a deal (→ deals; → the Deal file's picker, workspace, when
 *                            the viewer's scope lacks the pipeline) and NO .nav-stage (docs/NAV-REDESIGN.md)
 *       C6 h1-top            ≥ 1280: with the cards closed and the stage summary strip collapsed (its default) the
 *                            page h1 starts ≤ 460 px — 380 before the strip took the hub's place, plus its one line
 *                            (390: P2 covers overflow)
 *       C7 no-writes         zero non-GET requests from the browser during the case pass
 *       C8 cp-unframed       (once per width) #/<cp screen>?cp=<another counterparty> is unframed and shows the
 *                            picker plus the mismatch Notice. The screen FOLLOWS THE VIEWER'S SCOPE: Limits when
 *                            the viewer can open it, else the first other stage-mapped counterparty screen they can
 *                            (Counterparties, Collateral Journey, Source Feeds); none in scope → SKIP with the reason
 *
 *   SCOPE (every mode; the sweep follows the signed-in viewer, E2E_ACTOR):
 *     S0 scope-bounce      a route the viewer's workspace scope excludes (a nav screen their sidebar does not list)
 *                          is not swept as a page: it must BOUNCE (the shell's scope
 *                          guard replaces it with the landing) and is reported SKIP with the reason. The deal is
 *                          seeded through Risk Lab when in scope, else through Deal Workspace (always openable).
 *
 * SAMPLE_REF: env, else $E2E_FIXTURES' sampleRef (contract_fixtures.mjs), else the first sanctioned
 * deal (APPROVED / CONDITIONALLY_APPROVED / DISBURSED) on the gateway. Writes a JSON report and exits
 * 1 when an assertion fails — with --foundation-only, only when a FOUNDATION assertion fails; with
 * --report-only it always exits 0 (a work-list run: read the report, nothing is gated).
 */
import fs from "fs";
import os from "os";
import path from "path";
import { BASE, GW, FRONTEND, ACTOR, registry, launch, login, gw, stageMap, loadPlaywright, chromePath } from "./e2e_common.mjs";

const argv = process.argv.slice(2);
const opt = (n) => { const a = argv.find((x) => x.startsWith(`--${n}=`)); return a ? a.slice(n.length + 3) : undefined; };
const FOUNDATION_ONLY = argv.includes("--foundation-only");
const REPORT_ONLY = argv.includes("--report-only");
const WIDTHS = (opt("widths") || "1440,390").split(",").map(Number).filter(Boolean);
const REPORT = opt("report") || path.join(os.tmpdir(), "helix-ui-contract-sweep.json");
const FIXTURES = process.env.E2E_FIXTURES || path.join(os.tmpdir(), "helix-contract-fixtures.json");
const NAVS = (opt("nav") || "modules").split(",").filter((x) => x === "case" || x === "modules");
const FOUNDATION_FILES = new Set(["src/ui.tsx", "src/App.tsx", "src/app-context.tsx", "src/screens.ts", "src/governed.tsx",
  "src/api.ts", "src/xai.tsx", "src/PeerBenchmark.tsx", "src/CommandPalette.tsx", "src/CopilotDock.tsx", "src/CopilotPanel.tsx",
  "src/notification-center.tsx", "src/pages/PostureChip.tsx", "src/role-scope.ts", "src/authz.ts", "src/main.tsx",
  // the workbenches (the screens panel's index, the alias routes and the module-mode tab strip)
  "src/workbenches.ts", "src/workbench-tabs.tsx",
  // the case navigator (foundation-owned)
  "src/case-stages.ts", "src/case-rules.ts", "src/case-state.ts", "src/case-next-action.tsx", "src/case-frame.tsx",
  "src/case-frame-context.ts", "src/case-header.ts", "src/pages/hub-strip.tsx", "src/pages/hub-layout.tsx"]);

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
 *  1. "[ui-contract] …" — a primitive reporting its own MISUSE: the calling page is at fault, even though
 *     ui.tsx logged it.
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
const ST = await stageMap();
const wanted = (opt("routes") || "").split(",").filter(Boolean);
for (const k of wanted) if (!SCREEN[k]) { console.error(`unknown route ${k}`); process.exit(2); }
/** Every nav route, in both modes (the five stage hubs that case mode once added are retired: C1 follows their redirect). */
const routesFor = (navMode) => (wanted.length ? wanted : REG.filter((s) => s.nav).map((s) => s.key));
const ROUTES = routesFor(NAVS.includes("case") ? "case" : "modules");
/**
 * C7's only exemptions: stateless read POSTs a PAGE issues on load in BOTH navigation modes (they persist
 * nothing and exist before the case navigator) — each named with the page that sends it. The frame, its stage
 * summary strip and the next action send none (lint nba-no-write).
 */
const PAGE_READ_POSTS = [
  { re: /\/config\/api\/models\/validate(\?|$)/, page: "Model Builder's live validation of the draft model (persists nothing)" },
];
const STAGE_STATUSES = new Set(["DONE", "IN_PROGRESS", "BLOCKED", "NOT_STARTED", "CLOSED", "NOT_APPLICABLE", "NOT_STATED", "LOADING"]);
/**
 * C6's limit for the page h1's top at ≥ 1280 px (cards closed, strip collapsed). 380 px before the hubs were retired;
 * the collapsed stage summary strip (one line: status + readiness) now sits between the next action and the title row
 * on every framed screen, so the limit carries its height (docs/WORKBENCH-IA-PLAN.md W2). Measured on a production build
 * at 1440 and 1280 px (the same fixture deal, base b28d252 vs unit B): the collapsed strip is 60 px with the frame's
 * 16 px gap — +76 px — so the limit is 380 + 80.
 */
const C6_H1_TOP = 460;
/** Endpoints only the case state reads (not the DealContextBar's case header), for M2 on book / config / record screens. */
const CASE_ONLY = (ref) => [`/api/case/${ref}`, `/applications/${ref}/structure`, `/decisions/${ref}/credit-proposal/versions`, `/commentary/applications/${ref}`,
  `/risk/${ref}/pricing/exception`, `/by-application/${ref}/release-status`, `/disbursement/${ref}`, `/covenants/tracking/${ref}`,
  `/mer/${ref}`, `/approval-gates/`, `/cps/gate/${ref}`];
const DEAL_CTX = new Set(["deal", "record-deal"]);
const REF_IN_URL = new Set(["deal", "record-deal", "record"]);

async function sampleRef(deals) {
  if (process.env.SAMPLE_REF) return process.env.SAMPLE_REF;
  try {
    const f = JSON.parse(fs.readFileSync(FIXTURES, "utf8"));
    // A fixtures file from an earlier stack can name a deal this stack does not hold: the frame would read
    // "Deal … not found" and every deal-dependent check (C2, C8's mismatch Notice) would test nothing.
    if (f.sampleRef && deals.some((d) => d.reference === f.sampleRef)) return f.sampleRef;
    if (f.sampleRef) console.log(`WARN  ${FIXTURES} names ${f.sampleRef}, which this stack does not hold — using the first sanctioned deal`);
  } catch { /* none */ }
  const d = deals.find((x) => ["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"].includes(String(x.status).toUpperCase()));
  if (!d) throw new Error("no sanctioned deal for SAMPLE_REF — run e2e/contract_fixtures.mjs or set SAMPLE_REF");
  return d.reference;
}
async function providerIsNone() {
  const r = await gw("GET", "/config/api/governance/llm/config");
  return r.status === 200 && String(r.data?.provider || "").toLowerCase() === "none";
}

const DEALS = (await gw("GET", "/origination/api/applications")).data || [];
const SAMPLE = await sampleRef(DEALS);
const PROVIDER_NONE = await providerIsNone();
console.log(`ui_contract_sweep: ${NAVS.map((n) => `${n} ${routesFor(n).length}`).join(" + ")} route(s) × [${WIDTHS.join(", ")}] · sample ${SAMPLE} · actor ${ACTOR} · provider ${PROVIDER_NONE ? "none" : "live / unknown"} · ${BASE} → ${GW}`);

/** The sample deal's counterparty and another counterparty (C8). */
const SAMPLE_CP = (DEALS.find((d) => d.reference === SAMPLE) || {}).counterpartyRef || null;
const OTHER_CP = ((await gw("GET", "/counterparty/api/counterparties")).data || []).map((c) => c.reference).find((r) => r && r !== SAMPLE_CP) || null;
const BASELINE = (() => { try { return JSON.parse(fs.readFileSync(path.join(FRONTEND, "e2e", "fixtures", "nav-baseline.json"), "utf8")); } catch { return null; } })();

const results = [];
const warnings = [];
const popoverChecked = new Set();   // F11 runs once per width (per navigation mode)

/* ---- M1: each baseline persona's module-mode sidebar and landing (fresh browser context each) ---- */
async function sidebarBaseline() {
  const checks = [];
  if (!BASELINE) { checks.push({ id: "M1 sidebar-baseline", owner: "foundation", pass: false, detail: "e2e/fixtures/nav-baseline.json is missing" }); return checks; }
  const { name, pw } = loadPlaywright();
  const exe = name === "playwright-core" ? chromePath() : undefined;
  const browser = await pw.chromium.launch(exe ? { executablePath: exe, headless: true, args: ["--no-sandbox"] } : {});
  try {
    for (const [persona, b] of Object.entries(BASELINE.personas)) {
      const context = await browser.newContext({ viewport: BASELINE.viewport || { width: 1460, height: 900 } });
      const page = await context.newPage();
      try {
        await login(page, persona, { nav: "modules" });
        await page.waitForTimeout(1200);
        // The tree lists workbenches; each states the screens it reaches for this persona in data-tabs, so the
        // persona's sidebar is compared screen by screen against the baseline, as before the tree was grouped.
        const got = await page.evaluate(() => ({
          items: Array.from(document.querySelectorAll(".sidebar .nav-group a.nav-item[data-view]"))
            .flatMap((a) => (a.hasAttribute("data-tabs") ? (a.getAttribute("data-tabs") || "").split(/\s+/).filter(Boolean) : [a.getAttribute("data-view")])),
          landing: document.querySelector(".content")?.getAttribute("data-view"),
          roles: sessionStorage.getItem("helix.roles"),
        }));
        const add = BASELINE.deltas?.[persona]?.add ?? [];
        const remove = new Set(BASELINE.deltas?.[persona]?.remove ?? []);
        const want = [...new Set([...b.items, ...add])].filter((k) => !remove.has(k)).sort();
        const have = [...got.items].sort();
        const missing = want.filter((k) => !have.includes(k)), extra = have.filter((k) => !want.includes(k));
        checks.push({ id: "M1 sidebar-baseline", owner: "foundation", pass: !missing.length && !extra.length && got.landing === b.landing,
          detail: `${persona}: ${have.length} items (want ${want.length})${missing.length ? ` missing ${missing}` : ""}${extra.length ? ` extra ${extra}` : ""} · landing ${got.landing} (want ${b.landing})`, route: `sidebar:${persona}` });
      } catch (e) {
        checks.push({ id: "M1 sidebar-baseline", owner: "foundation", pass: false, detail: `${persona}: ${String(e?.message || e).slice(0, 160)}`, route: `sidebar:${persona}` });
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
  return checks;
}
if (NAVS.includes("modules") && !argv.includes("--no-baseline")) {
  const m1 = await sidebarBaseline();
  for (const c of m1) {
    results.push({ route: c.route, width: 1460, nav: "modules", checks: [c] });
    console.log(`${c.pass ? "PASS" : "FAIL"}  1460  ${c.route.padEnd(22)} M1 ${c.detail}`);
  }
}

for (const navMode of NAVS) {
const NAV_ROUTES = routesFor(navMode);
for (const width of WIDTHS) {
  const height = width <= 640 ? 844 : 900;
  const { browser, page } = await launch({ width, height });
  let current = "login";
  const errors = [];
  /** Non-GET requests the browser sends to the gateway (C7), per route. */
  const writes = [];
  const gets = [];
  /** Gateway requests in flight, and a wait until none has been for `quiet` ms (bounded by `max`). */
  let inflight = 0;
  let lastActivity = Date.now();
  page.on("requestfinished", (r) => { if (r.url().startsWith(GW)) { inflight = Math.max(0, inflight - 1); lastActivity = Date.now(); } });
  page.on("requestfailed", (r) => { if (r.url().startsWith(GW)) { inflight = Math.max(0, inflight - 1); lastActivity = Date.now(); } });
  const settle = async (quiet = 800, max = 10000) => {
    const end = Date.now() + max;
    while (Date.now() < end && (inflight > 0 || Date.now() - lastActivity < quiet)) await page.waitForTimeout(100);
  };
  page.on("request", (r) => {
    const u = r.url();
    if (!u.startsWith(GW)) return;
    inflight++;
    lastActivity = Date.now();
    if (r.method() !== "GET" && r.method() !== "OPTIONS") writes.push({ route: current, m: r.method(), u: u.slice(GW.length) });
    else if (r.method() === "GET") gets.push({ route: current, u: u.slice(GW.length) });
  });
  page.on("pageerror", (e) => errors.push({ route: current, hard: true, msg: String(e?.message || e), full: String(e?.message || e), stack: String(e?.stack || ""), loc: "" }));
  page.on("console", (m) => {
    if (m.type() !== "error") return;
    const t = m.text();
    if (BENIGN.some((re) => re.test(t))) return;
    const loc = m.location()?.url || "";
    errors.push({ route: current, hard: false, msg: t.slice(0, 300), full: t, stack: "", loc });
  });
  try {
    await login(page, ACTOR, { nav: navMode });
    // The case pass measures the frame as a phone user first gets it and C6 needs the cards closed and the stage summary
    // strip collapsed (both are their defaults; stated, so a stored preference cannot move the measurement).
    if (navMode === "case") await page.evaluate(() => { try { localStorage.setItem("helix.case.cards", "closed"); localStorage.setItem("helix.case.strip", "closed"); } catch { /* none */ } });
    // The viewer's workspace scope, as the shell itself states it: every nav screen the sidebar lists passes
    // canOpen (the module tree is rendered — collapsed — in case mode too).
    // A workbench item (the tree, quick access) states the screens it reaches in data-tabs; Credit Intel is in no
    // workbench, and the shell shows its launcher exactly when the viewer can open it (App.tsx, canOpen("copilot")).
    await page.waitForSelector(".sidebar a.nav-item[data-view]", { timeout: 15000 }).catch(() => {});
    const scopeViews = new Set(await page.evaluate(() => [
      ...Array.from(document.querySelectorAll(".sidebar a.nav-item[data-view]"))
        .flatMap((a) => (a.hasAttribute("data-tabs") ? (a.getAttribute("data-tabs") || "").split(/\s+/).filter(Boolean) : [a.getAttribute("data-view")])),
      ...(document.querySelector(".copilot-fab") ? ["copilot"] : []),
    ]));
    if (!scopeViews.size) console.log(`WARN  ${width}  ${navMode}: the sidebar lists no screen — scope not read, every route is swept`);
    const inScope = (key) => !scopeViews.size || !SCREEN[key]?.nav || scopeViews.has(key);
    // Seed the active deal once through a deep link; every later deal-scoped route is opened WITHOUT
    // the ref, so the sweep proves the shell carries the deal across modules (contract §2.8). Risk Lab when
    // the viewer can open it, else Deal Workspace (scope Overview: every viewer can).
    const seed = inScope("risklab") ? "risklab" : "workspace";
    await page.goto(`${BASE}/#/${seed}/${SAMPLE}`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction((label) => (document.title || "").replace(/ · Helix$/, "").trim() === label, SCREEN[seed].label, { timeout: 15000 });
    // Let the seed screen's own reads finish (Deal Workspace issues deal reads of its own), so none lands in
    // the first route's window and reads as that route's (M2).
    await settle();
    writes.length = 0;   // the sign-in POST is not part of the pass
    gets.length = 0;

    for (const key of NAV_ROUTES) {
      const s = SCREEN[key];
      current = key;
      const before = errors.length;
      const writesBefore = writes.length;
      const getsBefore = gets.length;
      const checks = [];
      const add = (id, owner, pass, detail = "") => checks.push({ id, owner, pass: !!pass, detail });
      if (!inScope(key)) {
        // S0: outside the viewer's workspace scope. Not swept as a page (it never renders for them) — it must
        // bounce: the shell's scope guard replaces it with the landing (App.tsx, the bounce guard).
        let landed = null;
        try {
          await page.goto(`${BASE}/#/${key}`, { waitUntil: "domcontentloaded" });
          await page.waitForTimeout(1500);
          landed = await page.evaluate(() => document.querySelector(".content")?.getAttribute("data-view") ?? null);
        } catch (e) { landed = `error: ${String(e?.message || e).slice(0, 120)}`; }
        const why = `outside ${ACTOR}'s workspace scope (the sidebar does not list it)`;
        add("S0 scope-bounce", "foundation", !!landed && landed !== key && !String(landed).startsWith("error"), `${why}: landed on ${landed}`);
        results.push({ route: key, width, nav: navMode, skipped: why, checks });
        console.log(`${checks[0].pass ? "SKIP" : "FAIL"}  ${String(width).padStart(4)}  ${navMode.padEnd(7)} ${key.padEnd(22)} ${why}${checks[0].pass ? ` — bounced to ${landed}` : ` — S0 did not bounce: ${landed}`}`);
        continue;
      }
      try {
        await page.goto(`${BASE}/#/${key}`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(({ key, label }) =>
          document.querySelector(".content")?.getAttribute("data-view") === key
          && (document.title || "").replace(/ · Helix$/, "").trim() === label,
          { key, label: s.label }, { timeout: 15000 });
        await page.waitForTimeout(1400);
        const m = await page.evaluate(({ width, providerNone }) => {
          const q = (sel, root = document) => Array.from(root.querySelectorAll(sel));
          const content = document.querySelector(".content");
          const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && cs.display !== "none"; };
          const headers = content ? q(".page-header", content) : [];
          const chrome = (sel) => q(sel).filter((el) => !content?.contains(el));
          const topbar = document.querySelector(".topbar");
          const strip = document.querySelector(".demo-banner");
          const tb = topbar?.getBoundingClientRect();
          const rowItems = topbar ? q(".hamburger, .topsearch, .deal-chip, .demo-pill, .copilot-fab, .notif-bell, .topbar-actor", topbar).filter(vis) : [];
          // One row = every visible topbar item crosses a common horizontal line.
          const rects = rowItems.map((e) => e.getBoundingClientRect());
          const oneRow = rects.length === 0 || Math.max(...rects.map((r) => r.top)) < Math.min(...rects.map((r) => r.bottom));
          return {
            hash: location.hash,
            crumb: (document.title || "").replace(/ · Helix$/, "").trim() ?? null,
            headers: headers.length,
            h1: headers.map((h) => h.querySelector("h1")?.textContent?.trim() ?? null),
            contentTop: content ? Math.round(content.getBoundingClientRect().top + window.scrollY) : null,
            topbarH: tb ? Math.round(tb.height) : null,
            topbarRows: oneRow ? 1 : 2,
            shellOverflow: [topbar, strip].filter(Boolean).map((el) => ({ cls: el.className, sw: el.scrollWidth, cw: el.clientWidth, right: Math.round(el.getBoundingClientRect().right) }))
              .filter((x) => x.right > innerWidth + 1 || x.sw > x.cw + 1),
            chromeMarks: chrome(".badge.err, .badge.ai").length + chrome(".gov-badge.ai").length,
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

        // ---- the case navigator (contract §15): C1–C6 per route in the case pass, M2 in the module pass
        const journey = ST.journeyOf(key);
        if (navMode === "case") {
          const expectFramed = ST.isStageKey(journey);
          if (expectFramed) {
            // the stage statuses settle once the case state's reads answer (never asserted while READING)
            await page.waitForFunction(() => document.querySelectorAll(".stage-seg").length === 5
              && !document.querySelector('.stage-seg[data-status="LOADING"]'), null, { timeout: 10000 }).catch(() => {});
          }
          const c = await page.evaluate(() => {
            const content = document.querySelector(".content");
            const frame = content?.querySelector(".case-frame");
            const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && cs.display !== "none"; };
            const bars = content ? Array.from(content.querySelectorAll(".deal-bar")) : [];
            const strayPickers = content ? Array.from(content.querySelectorAll(".deal-bar-picker")).filter((p) => vis(p) && !p.closest(".case-head")) : [];
            const dealPickers = content ? Array.from(content.querySelectorAll(".entity-picker")).filter((p) => vis(p) && !p.closest(".case-head")
              && /^Deal$/i.test(p.querySelector(".entity-picker-label")?.textContent?.trim() ?? "")) : [];
            const segs = frame ? Array.from(frame.querySelectorAll(".stage-seg")).map((s) => s.getAttribute("data-status")) : [];
            const nba = content?.querySelector(".nba-strip, [data-nba-card]");
            const controls = content ? Array.from(content.querySelectorAll(".nba-strip .nba-control > a, [data-nba-card] .btnrow a")).map((a) => ({
              cls: a.className, view: (/^#\/([\w-]+)/.exec(a.getAttribute("href") || "") || [])[1] || null })) : [];
            const side = document.querySelector(".sidebar");
            const h1 = content?.querySelector(".page-header h1");
            return {
              framed: !!frame, stage: frame?.getAttribute("data-stage") ?? null, bars: bars.length, barDeal: bars[0]?.getAttribute("data-deal") ?? null,
              barIsHead: !!bars[0]?.classList.contains("case-head"), strayPickers: strayPickers.length, dealPickers: dealPickers.length,
              segs, nba: !!nba, controls,
              sideHome: !!side?.querySelector('a.nav-item[data-view="home"]'), sideStages: side?.querySelectorAll(".nav-stage").length ?? 0,
              sideAll: !!side?.querySelector(".nav-all-modules"),
              sideNone: !!side?.querySelector(".nav-case-none"),
              sideFind: side?.querySelector(".nav-case-none .nav-case-find")?.getAttribute("data-view-link") ?? null,
              sideHead: side?.querySelector(".nav-case:not(.nav-case-none) .nav-case-head")?.getAttribute("title") ?? null,
              h1Top: h1 ? Math.round(h1.getBoundingClientRect().top + window.scrollY) : null,
              cardsOpen: !!frame?.querySelector("details.case-cards[open]"),
              // the stage summary strip (the retired hub's content) and the stage's tab groups
              strip: frame?.querySelector("[data-stage-strip]")?.getAttribute("data-stage-strip") ?? null,
              stripExpanded: frame?.querySelector("[data-stage-strip]")?.getAttribute("data-expanded") ?? null,
              groups: content ? Array.from(content.querySelectorAll("[data-case-nav] .stage-tab-group")).map((g) => g.getAttribute("data-workbench")) : [],
              groupLabels: content ? content.querySelectorAll("[data-case-nav] .stage-tab-group-label").length : 0,
            };
          });
          const wantStage = ST.CASE_WIDE.has(key) ? null : ST.stageOf(key);
          const wantGroups = c.stage ? ST.stageDef(c.stage).groups.map((g) => g.workbench) : [];
          add("C1 frame", "foundation", expectFramed
            ? (c.framed && (wantStage == null || c.stage === wantStage) && c.strip === c.stage
              && c.groups.every((g) => wantGroups.includes(g)) && c.groupLabels === (c.groups.length > 1 ? c.groups.length : 0))
            : !c.framed,
            `framed=${c.framed} stage=${c.stage} strip=${c.strip} groups=${c.groups.join(",")} labels=${c.groupLabels} expected ${expectFramed ? wantStage ?? "any stage" : "no frame"}`);
          if (expectFramed) {
            add("C2 one-deal-bar", "foundation", c.bars === 1 && c.barIsHead && c.barDeal === SAMPLE && c.strayPickers === 0,
              `${c.bars} .deal-bar (case head ${c.barIsHead}, data-deal ${c.barDeal}) · ${c.strayPickers} stray deal picker(s)`);
            if (c.dealPickers) warnings.push({ id: "C2 in-body Deal picker", route: key, width, nav: navMode, detail: `${c.dealPickers} in-body "Deal" picker(s) (the WARN list, plan §13)` });
            add("C3 stage-bar", "foundation", c.segs.length === 5 && c.segs.every((x) => STAGE_STATUSES.has(x)), `segs=${c.segs.join(",")}`);
            add("C4 next-action", "foundation", c.nba && c.controls.every((x) => /\bnavlink-btn\b/.test(x.cls) && !!x.view && !!SCREEN[x.view]),
              `nba=${c.nba} controls=${JSON.stringify(c.controls).slice(0, 200)}`);
            if (width >= 1280) add("C6 h1-top", "foundation", !c.cardsOpen && c.stripExpanded !== "true" && c.h1Top != null && c.h1Top <= C6_H1_TOP,
              `h1 top ${c.h1Top}px (cards ${c.cardsOpen ? "open" : "closed"}, strip ${c.stripExpanded === "true" ? "expanded" : "collapsed"}; limit ${C6_H1_TOP}px)`);
          }
          // with no case open, the way to one follows the viewer's scope: the pipeline, else the Deal file's picker
          const wantFind = inScope("deals") ? "deals" : "workspace";
          const caseOk = c.sideNone ? c.sideStages === 0 && c.sideFind === wantFind : c.sideStages === 5 && !!c.sideHead;
          add("C5 case-sidebar", "foundation", c.sideHome && c.sideAll && caseOk,
            `home=${c.sideHome} allScreens=${c.sideAll} ${c.sideNone ? `no case open (find → ${c.sideFind})` : `case ${c.sideHead ?? "(no head)"}`} stages=${c.sideStages}`);
        } else {
          const m2 = await page.evaluate(() => document.querySelector(".content")?.getAttribute("data-case-state") ?? null);
          const caseOnly = ["config", "book", "record", "none"].includes(s.context)
            ? gets.slice(getsBefore).filter((g) => CASE_ONLY(SAMPLE).some((p) => g.u.includes(p))).map((g) => g.u) : [];
          add("M2 no-case-reads", "foundation", m2 == null && caseOnly.length === 0, `data-case-state=${m2} · case-only reads ${caseOnly.join(" | ").slice(0, 200)}`);
        }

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
                const shell = hit.closest(".copilot-fab, .copilot-dock, .topbar, .demo-banner, .toast");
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
      if (navMode === "case") {
        const all7 = writes.slice(writesBefore);
        const w = all7.filter((x) => !PAGE_READ_POSTS.some((p) => p.re.test(x.u)));
        const exempt = all7.length - w.length;
        add("C7 no-writes", "foundation", w.length === 0,
          (w.map((x) => `${x.m} ${x.u}`).join(" | ") + (exempt ? ` (${exempt} page read-POST(s) exempt: ${[...new Set(all7.filter((x) => !w.includes(x)).map((x) => x.u.split("?")[0]))].join(", ")})` : "")).slice(0, 300));
      }
      results.push({ route: key, width, nav: navMode, checks });
      const failed = checks.filter((c) => !c.pass);
      const fF = failed.filter((c) => c.owner === "foundation").length, pF = failed.length - fF;
      console.log(`${failed.length ? "FAIL" : "PASS"}  ${String(width).padStart(4)}  ${navMode.padEnd(7)} ${key.padEnd(22)} ${fF ? `foundation:${fF} ` : ""}${pF ? `page:${pF} ` : ""}${failed.map((c) => c.id.split(" ")[0]).join(",")}`);
    }

    // C1 (the retired hubs) — case mode, once per width, when no --routes narrowed the pass: each #/stage-<x> (an old
    // bookmark, carrying the active deal) REDIRECTS to that stage's entry for this viewer (its landing, else the stage's
    // first screen they can open), framed in that stage; a stage with no screen in their scope lands where the shell's
    // scope guard sends its landing.
    if (navMode === "case" && !wanted.length) {
      for (const st of ST.STAGES) {
        const label = `stage-${st.key} (retired)`;
        current = `stage-${st.key}`;
        const entry = ST.stageEntry(st.key, (k) => inScope(k));
        const checks = [];
        try {
          await page.goto(`${BASE}/#/stage-${st.key}/${SAMPLE}`, { waitUntil: "domcontentloaded" });
          await page.waitForTimeout(1500);
          const r = await page.evaluate(() => ({ view: document.querySelector(".content")?.getAttribute("data-view") ?? null, hash: location.hash,
            stage: document.querySelector(".content .case-frame")?.getAttribute("data-stage") ?? null }));
          const pass = entry ? r.view === entry && r.stage === st.key && !/stage-/.test(r.hash) : r.view !== `stage-${st.key}` && r.view !== "notfound";
          checks.push({ id: "C1 frame", owner: "foundation", pass, detail: `${label} → ${JSON.stringify(r)} (expected ${entry ?? "a bounce: no screen of the stage is in scope"})` });
        } catch (e) {
          checks.push({ id: "C1 frame", owner: "foundation", pass: false, detail: `${label}: ${String(e?.message || e).slice(0, 200)}` });
        }
        results.push({ route: label, width, nav: navMode, checks });
        console.log(`${checks[0].pass ? "PASS" : "FAIL"}  ${String(width).padStart(4)}  ${navMode.padEnd(7)} ${label.padEnd(22)} ${checks[0].pass ? "" : checks[0].detail}`);
      }
    }

    // C8 — once per width, LAST (it leaves an explicit counterparty behind): another counterparty on a
    // counterparty screen renders unframed with today's picker and the mismatch Notice (contract §2.3). The
    // screen follows the viewer's scope: Limits when they can open it (the plan's route), else the first other
    // stage-mapped counterparty screen they can; none → SKIP with the reason (never a timeout on a bounce).
    if (navMode === "case" && OTHER_CP) {
      const checks = [];
      const cpScreens = REG.filter((s) => s.context === "counterparty" && ST.isStageKey(ST.journeyOf(s.key))).map((s) => s.key)
        .sort((a, b) => (a === "limits" ? -1 : b === "limits" ? 1 : 0));
      const c8key = cpScreens.find((k) => inScope(k)) ?? null;
      const label = `${c8key ?? "limits"}?cp=<other>`;
      current = `${c8key ?? "limits"}?cp`;
      if (!c8key) {
        const why = `SKIP: no counterparty screen (${cpScreens.join(", ")}) is in ${ACTOR}'s workspace scope`;
        checks.push({ id: "C8 cp-unframed", owner: "foundation", pass: true, skip: true, detail: why });
        results.push({ route: label, width, nav: navMode, skipped: why, checks });
        console.log(`SKIP  ${String(width).padStart(4)}  ${navMode.padEnd(7)} ${label.padEnd(22)} ${why}`);
      } else {
        try {
          await page.goto(`${BASE}/#/${c8key}?cp=${encodeURIComponent(OTHER_CP)}`, { waitUntil: "domcontentloaded" });
          await page.waitForFunction((k) => document.querySelector(".content")?.getAttribute("data-view") === k, c8key, { timeout: 15000 });
          // the bar and its Notice settle once the counterparty list and the deal row answer
          await page.waitForFunction(() => !!document.querySelector(".content .cp-bar"), null, { timeout: 8000 }).catch(() => {});
          await page.waitForTimeout(1800);
          const c8 = await page.evaluate((k) => {
            const content = document.querySelector(".content");
            return {
              screen: k, view: content?.getAttribute("data-view") ?? null,
              framed: !!content?.querySelector(".case-frame"),
              picker: !!content?.querySelector(".cp-bar .deal-bar-picker"),
              mismatch: Array.from(content?.querySelectorAll(".cp-bar .notice") ?? []).some((n) => /Active deal/.test(n.textContent || "")),
            };
          }, c8key);
          checks.push({ id: "C8 cp-unframed", owner: "foundation", pass: c8.view === c8key && !c8.framed && c8.picker && c8.mismatch, detail: JSON.stringify(c8) });
        } catch (e) {
          checks.push({ id: "C8 cp-unframed", owner: "foundation", pass: false, detail: `${c8key}: ${String(e?.message || e).slice(0, 200)}` });
        }
        results.push({ route: label, width, nav: navMode, checks });
        console.log(`${checks[0].pass ? "PASS" : "FAIL"}  ${String(width).padStart(4)}  ${navMode.padEnd(7)} ${label.padEnd(22)} ${checks[0].pass ? "" : checks[0].detail}`);
      }
    }
  } finally {
    await browser.close();
  }
}
}

const all = results.flatMap((r) => r.checks.map((c) => ({ ...c, route: r.route, width: r.width, nav: r.nav ?? "modules" })));
const fail = all.filter((c) => !c.pass);
const byId = {};
for (const c of fail) byId[c.id] = (byId[c.id] || 0) + 1;
const foundationFails = fail.filter((c) => c.owner === "foundation");
const summary = {
  base: BASE, gateway: GW, sample: SAMPLE, actor: ACTOR, providerNone: PROVIDER_NONE, widths: WIDTHS, routes: ROUTES.length, navs: NAVS,
  // routes outside the viewer's scope (S0 asserted the bounce) and checks with nothing to assert (C8 with no cp screen in scope)
  skipped: results.filter((r) => r.skipped).map((r) => `${r.nav} ${r.width} ${r.route}`),
  assertions: all.length, failed: fail.length, foundationFailed: foundationFails.length,
  pageFailed: fail.length - foundationFails.length, failuresById: byId,
};
fs.writeFileSync(REPORT, JSON.stringify({ summary, results, warnings }, null, 2) + "\n");
console.log(`\n================ UI CONTRACT SWEEP ================`);
console.log(JSON.stringify(summary, null, 2));
for (const c of foundationFails) console.log(`  [foundation] ${c.nav} ${c.width} ${c.route} ${c.id}: ${c.detail}`);
for (const w of warnings) console.log(`  [warn] ${w.nav} ${w.width} ${w.route} ${w.id}: ${w.detail}`);
console.log(`report: ${REPORT}`);
process.exit(REPORT_ONLY ? 0 : FOUNDATION_ONLY ? (foundationFails.length ? 1 : 0) : (fail.length ? 1 : 0));
