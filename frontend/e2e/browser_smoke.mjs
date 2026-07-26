/**
 * Helix UI browser smoke test (Playwright / Chromium) — a reproducible END-TO-END check that the
 * app runs in a real browser, not just that it builds. It logs in, visits the core screens catching
 * uncaught page errors + non-benign console errors (the real risk from broad frontend refactors like
 * the R4-F dropdown sweep), and exercises the governed dropdown conveniences:
 *   • auto-single — a dropdown with exactly one option auto-fills (RBI-only jurisdiction);
 *   • master default — an admin-marked CODE_VALUE default is surfaced by the resolver (authored
 *     through the live gateway, maker-checker), which is what CodeSelect pre-selects on empty fields.
 *
 * PREREQUISITES (run on demand — not a CI unit test): the full stack must be up (gateway :8080) and
 * the Vite UI served (:5173). Typical:
 *     HELIX_DATA_DIR=./data bash scripts/run-all.sh
 *     (cd frontend && npm run dev)            # or `npm run preview` against a build
 *     (cd frontend && npm run e2e:browser)
 *
 * Config via env: E2E_BASE_URL (default http://localhost:5173), E2E_GATEWAY_URL
 * (default http://localhost:8080), E2E_ACTOR (default demo.user), E2E_SHOTS (screenshot dir).
 * Chromium is located from PLAYWRIGHT_BROWSERS_PATH (pre-installed) or Playwright's default.
 */
import pw from "playwright-core";
import fs from "fs";
import os from "os";
import path from "path";
const { chromium } = pw;

const BASE = process.env.E2E_BASE_URL || "http://localhost:5173";
const GW = process.env.E2E_GATEWAY_URL || "http://localhost:8080";
const ACTOR = process.env.E2E_ACTOR || "demo.user";
const SHOTS = process.env.E2E_SHOTS || path.join(os.tmpdir(), "helix-e2e-shots");
fs.mkdirSync(SHOTS, { recursive: true });

// Locate the pre-installed Chromium (PLAYWRIGHT_BROWSERS_PATH) or let Playwright resolve its own.
function chromePath() {
  const root = process.env.PLAYWRIGHT_BROWSERS_PATH;
  if (root && fs.existsSync(root)) {
    for (const d of fs.readdirSync(root)) {
      if (!d.startsWith("chromium")) continue;
      for (const bin of [["chrome-linux", "chrome"], ["chrome-mac", "Chromium.app/Contents/MacOS/Chromium"], ["chrome-win", "chrome.exe"]]) {
        const p = path.join(root, d, ...bin);
        if (fs.existsSync(p)) return p;
      }
    }
  }
  return undefined; // fall back to Playwright's bundled resolution
}

// Core screens (helix.view keys) — dropdown-heavy + every R4 surface. Extend as needed.
const VIEWS = [
  ["dashboard", "Portfolio Dashboard"], ["home", "My Workspace"], ["counterparties", "Counterparties"],
  ["groups", "Borrower Groups"], ["cpt", "Client Planning"], ["deals", "Deals"], ["structuring", "Deal Structuring"],
  ["scf", "Supply-Chain Finance"], ["spreading", "Financial Spreading"], ["docintel", "Doc Intelligence"],
  ["risklab", "Risk Lab"], ["risknotes", "Risk Notes"], ["projections", "Projections"], ["pricinglab", "Pricing Lab"],
  ["cad", "CAD"], ["docgen", "Doc Generation"], ["creditproposal", "Credit Proposal"], ["covenants", "Covenants"],
  ["committee", "Committee Room"], ["disbursement", "Disbursement"], ["drawingpower", "Drawing Power"],
  ["monitoring", "Monitoring"], ["escrow", "Escrow"], ["customer360", "Customer-360"], ["mis", "MIS"],
  ["reportbuilder", "Ad-hoc Reports"], ["masters", "Master Data"], ["borrowerprofilepolicy", "Borrower Profile Policy"],
  ["modelbuilder", "Model Builder"], ["governance", "AI Governance"], ["audit", "Audit Trail"],
];

const BENIGN = [/DevTools/i, /favicon/i, /ResizeObserver/i, /Download the React/i, /\[vite\]/i, /net::ERR_/i, /Failed to load resource/i, /manifest/i];
const results = [];
const ok = (n, c, d = "") => { results.push({ n, pass: !!c, d }); console.log(`${c ? "PASS" : "FAIL"}  ${n}${d ? "  — " + d : ""}`); };
const errors = [];
let screen = "boot";

const browser = await chromium.launch({ executablePath: chromePath(), headless: true, args: ["--no-sandbox"] });
const page = await (await browser.newContext({ viewport: { width: 1460, height: 940 } })).newPage();
page.on("pageerror", (e) => errors.push({ screen, hard: true, msg: String(e && e.message || e) }));
page.on("console", (m) => { if (m.type() !== "error") return; const t = m.text(); if (BENIGN.some((re) => re.test(t))) return; errors.push({ screen, hard: false, msg: t.slice(0, 200) }); });
const shot = async (n) => { try { await page.screenshot({ path: path.join(SHOTS, `${n}.png`) }); } catch {} };

try {
  // Login (persona select defaults; pick E2E_ACTOR when security.mode === none).
  screen = "login";
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.waitForSelector('button:has-text("Sign in")', { timeout: 20000 });
  try { await page.selectOption("select", ACTOR); } catch {}
  await page.click('button:has-text("Sign in")');
  await page.waitForSelector(".topbar", { timeout: 25000 });
  await page.waitForTimeout(900);
  ok("login → app shell renders", await page.locator(".topbar").count() > 0);

  // Screen sweep — deterministic via localStorage view + reload (session survives reload).
  let loaded = 0;
  for (const [key, label] of VIEWS) {
    screen = label;
    const before = errors.length;
    try {
      await page.evaluate((v) => localStorage.setItem("helix.view", v), key);
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForSelector(".topbar", { timeout: 15000 });
      await page.waitForTimeout(600);
      await shot(`v-${key}`);
      const hard = errors.slice(before).filter((e) => e.hard);
      ok(`screen: ${label}`, hard.length === 0, hard.map((e) => e.msg).join(" | ").slice(0, 200));
      loaded++;
    } catch (e) { ok(`screen: ${label}`, false, "render failed: " + (e.message || e).slice(0, 160)); }
  }
  ok("sweep loaded every core screen", loaded === VIEWS.length, `${loaded}/${VIEWS.length}`);

  // Feature — RBI-only + auto-single on the New-counterparty jurisdiction dropdown.
  screen = "create-modal";
  try {
    await page.evaluate(() => localStorage.setItem("helix.view", "counterparties"));
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector(".topbar", { timeout: 15000 });
    await page.waitForTimeout(700);
    await page.click('button:has-text("+ New")', { timeout: 10000 });
    await page.waitForSelector("text=New counterparty", { timeout: 8000 });
    await page.waitForTimeout(500);
    await shot("feat-create-modal");
    const jur = await page.evaluate(() => {
      const s = Array.from(document.querySelectorAll("select")).find((x) => Array.from(x.options).some((o) => /IN-RBI/i.test(o.value || o.text)));
      return s ? { value: s.value, options: Array.from(s.options).map((o) => o.value || o.text) } : null;
    });
    ok("create modal: jurisdiction dropdown present", !!jur, jur ? JSON.stringify(jur) : "not found");
    if (jur) {
      ok("RBI-only: CBUAE hidden from onboarding", !jur.options.some((o) => /CBUAE/i.test(o)));
      ok("auto-single: lone option auto-selected (IN-RBI)", /IN-RBI/i.test(jur.value) && jur.options.length === 1, `value=${jur.value} n=${jur.options.length}`);
    }
  } catch (e) { ok("create-modal flow", false, (e.message || String(e)).slice(0, 160)); }

  // Feature — Borrower Profile Policy editor renders its field grid.
  screen = "policy-editor";
  try {
    await page.evaluate(() => localStorage.setItem("helix.view", "borrowerprofilepolicy"));
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector(".topbar", { timeout: 15000 });
    await page.waitForTimeout(800);
    await shot("feat-policy-editor");
    const t = await page.evaluate(() => document.body.innerText);
    ok("policy editor: Mandatory/Hidden field grid renders", /Mandatory/i.test(t) && /Hidden/i.test(t));
  } catch (e) { ok("policy-editor flow", false, (e.message || String(e)).slice(0, 160)); }

  // Feature — master default: author one (maker-checker) via the live gateway from the browser
  // context, then confirm the resolver surfaces it as isDefault (what CodeSelect pre-selects).
  screen = "master-default";
  try {
    const r = await page.evaluate(async (GW) => {
      const dom = "E2E_SMOKE_DEFAULT";
      const values = [{ code: "A", label: "A", sortOrder: 1 }, { code: "B", label: "B", sortOrder: 2, default: true }];
      const rec = await fetch(`${GW}/config/api/masters/CODE_VALUE`, { method: "POST", headers: { "Content-Type": "application/json", "X-Actor": "config.admin" }, body: JSON.stringify({ recordKey: dom, payload: { label: dom, values } }) });
      if (!rec.ok) return { err: `propose ${rec.status}` };
      await fetch(`${GW}/config/api/masters/records/${(await rec.json()).id}/approve`, { method: "POST", headers: { "X-Actor": "config.checker" } });
      const cs = await fetch(`${GW}/config/api/code-values/${dom}`).then((x) => x.json());
      const b = (cs.values || []).find((v) => v.code === "B");
      return { isDefault: !!(b && b.isDefault) };
    }, GW);
    ok("master default: resolver surfaces isDefault for the flagged value", r.isDefault === true, JSON.stringify(r));
  } catch (e) { ok("master-default flow", false, (e.message || String(e)).slice(0, 160)); }

  const hard = errors.filter((e) => e.hard), soft = errors.filter((e) => !e.hard);
  const passed = results.filter((r) => r.pass).length, failed = results.filter((r) => !r.pass).length;
  console.log(`\n================ SUMMARY ================`);
  console.log(`checks: ${passed} passed, ${failed} failed`);
  console.log(`uncaught page errors: ${hard.length}`);
  hard.forEach((e) => console.log(`  [UNCAUGHT] ${e.screen}: ${e.msg}`));
  console.log(`non-benign console errors: ${soft.length}`);
  soft.slice(0, 20).forEach((e) => console.log(`  [console] ${e.screen}: ${e.msg}`));
  console.log(`screenshots: ${SHOTS}`);
  if (failed) { console.log("FAILED:"); results.filter((r) => !r.pass).forEach((r) => console.log(`  - ${r.n}: ${r.d}`)); }
  await browser.close();
  process.exit(failed || hard.length ? 1 : 0);
} catch (e) {
  console.error("smoke crashed:", e);
  await browser.close();
  process.exit(2);
}
