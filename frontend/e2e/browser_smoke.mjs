/**
 * Helix UI browser smoke test (Playwright / Chromium) — a reproducible END-TO-END check that the
 * app runs in a real browser, not just that it builds. It logs in, visits the core screens catching
 * uncaught page errors + non-benign console errors (the real risk from broad frontend refactors like
 * the R4-F dropdown sweep), and exercises the governed dropdown conveniences:
 *   • auto-single — a dropdown with exactly one option auto-fills (RBI-only jurisdiction);
 *   • master default — an admin-marked CODE_VALUE default is surfaced by the resolver (authored
 *     through the live gateway, maker-checker), which is what CodeSelect pre-selects on empty fields.
 *
 * Navigation is by URL HASH (#/<view>), and every step waits until the shell shows THAT screen
 * (breadcrumb = registry label, .content[data-view] = key; and, once a page unit has migrated the
 * screen, its .page-header h1 = the label). The previous localStorage('helix.view') + reload method
 * is a false pass now that the hash is the source of truth on load (critic correction 1): a reload
 * keeps the hash, so every iteration would have re-rendered the first screen and still counted.
 *
 * PREREQUISITES (run on demand — not a CI unit test): the full stack must be up (gateway :8080) and
 * the Vite UI served. Typical:
 *     HELIX_DATA_DIR=./data bash scripts/run-all.sh
 *     (cd frontend && npm run dev)            # or `npm run preview` against a build
 *     (cd frontend && npm run e2e:browser)
 *
 * Config via env: E2E_BASE_URL (default http://localhost:5173), E2E_GATEWAY_URL
 * (default http://localhost:8080), E2E_ACTOR (default demo.user), E2E_SHOTS (screenshot dir).
 * Chromium is located from PLAYWRIGHT_BROWSERS_PATH (pre-installed) or Playwright's default.
 *
 * BOTH NAVIGATION MODES (case navigator, contract §15): the screen sweep runs in module navigation
 * (today's shell, every pre-existing check) and then in case navigation (`--nav=modules` / `--nav=case`
 * narrow it; default both). In case mode each screenshot must still show its OWN screen (breadcrumb
 * screen = label, one h1 = label) with the case frame above it on a stage-mapped route — the frame never
 * replaces the page. `--read-only` (or E2E_READ_ONLY=1) skips the one write the smoke makes (authoring a
 * CODE_VALUE default through the gateway), for runs against a shared stack.
 */
import fs from "fs";
import os from "os";
import path from "path";
import { GW, BASE, ACTOR, registry, launch, login, gotoView, stageMap, gw } from "./e2e_common.mjs";

const ARGV = process.argv.slice(2);
const NAV_ARG = (ARGV.find((a) => a.startsWith("--nav=")) || "--nav=modules,case").slice(6).split(",").filter((x) => x === "case" || x === "modules");
const READ_ONLY = ARGV.includes("--read-only") || process.env.E2E_READ_ONLY === "1";

const SHOTS = process.env.E2E_SHOTS || path.join(os.tmpdir(), "helix-e2e-shots");
fs.mkdirSync(SHOTS, { recursive: true });

// Core screens (view keys) — dropdown-heavy + every R4 surface. Labels come from the screen
// registry (src/screens.ts), so a rename is asserted rather than silently drifting.
const KEYS = [
  "dashboard", "home", "counterparties", "groups", "cpt", "deals", "structuring", "scf", "spreading",
  "docintel", "risklab", "risknotes", "projections", "pricinglab", "cad", "docgen", "creditproposal",
  "covenants", "committee", "disbursement", "drawingpower", "monitoring", "escrow", "customer360", "mis",
  "reportbuilder", "masters", "borrowerprofilepolicy", "modelbuilder", "governance", "audit",
];
const LABEL = Object.fromEntries(registry().map((s) => [s.key, s.label]));
const VIEWS = KEYS.map((k) => {
  if (!LABEL[k]) throw new Error(`browser_smoke: ${k} is not in the screen registry`);
  return [k, LABEL[k]];
});

const BENIGN = [/DevTools/i, /favicon/i, /ResizeObserver/i, /Download the React/i, /\[vite\]/i, /net::ERR_/i, /Failed to load resource/i, /manifest/i];
const results = [];
const ok = (n, c, d = "") => { results.push({ n, pass: !!c, d }); console.log(`${c ? "PASS" : "FAIL"}  ${n}${d ? "  — " + d : ""}`); };
/** A page-unit label expectation: reported, never failing the smoke (the unit's own sweep fails it). */
const warns = [];
const warn = (n, c, d = "") => { if (!c) warns.push(n); console.log(`${c ? "PASS" : "WARN"}  ${n}${d ? "  — " + d : ""}`); };
const errors = [];
let screen = "boot";

const { browser, page } = await launch({ width: 1460, height: 940 });
page.on("pageerror", (e) => errors.push({ screen, hard: true, msg: String(e && e.message || e) }));
page.on("console", (m) => { if (m.type() !== "error") return; const t = m.text(); if (BENIGN.some((re) => re.test(t))) return; errors.push({ screen, hard: false, msg: t.slice(0, 200) }); });
const shot = async (n) => { try { await page.screenshot({ path: path.join(SHOTS, `${n}.png`) }); } catch {} };

/** The screen identity check every step uses: breadcrumb = label, and h1 = label once migrated. */
const ownScreen = (info, label) => info.crumb === label && (info.h1.length === 0 || (info.h1.length === 1 && info.h1[0] === label));

/**
 * The case-navigation pass: sign in with ?nav=case in a fresh context, open the sample deal, then every
 * core screen — each must show its OWN screen (breadcrumb screen and h1 = its label), framed exactly when
 * its journey place is a stage (case-stages.ts). The five stage hubs are retired (docs/WORKBENCH-IA-PLAN.md W2):
 * each #/stage-<x>/<ref> must REDIRECT to its stage's landing, framed in that stage with the stage summary strip.
 */
async function caseModePass() {
  const ST = await stageMap();
  const deals = (await gw("GET", "/origination/api/applications")).data || [];
  const sample = process.env.SAMPLE_REF || (deals.find((d) => ["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"].includes(String(d.status))) || {}).reference;
  if (!sample) { warn("case mode: no sanctioned deal on the stack to frame", false); return; }
  const c = await launch({ width: 1460, height: 940 });
  const p = c.page;
  const before = errors.length;
  p.on("pageerror", (e) => errors.push({ screen: `case:${screen}`, hard: true, msg: String(e && e.message || e) }));
  try {
    await login(p, ACTOR, { nav: "case" });
    await p.goto(`${BASE}/#/workspace/${sample}`, { waitUntil: "domcontentloaded" });
    await p.waitForTimeout(800);
    const keys = KEYS;
    const labels = Object.fromEntries(registry().map((s) => [s.key, s.label]));
    let loaded = 0;
    for (const key of keys) {
      screen = key;
      try {
        const info = await gotoView(p, key, labels[key]);
        await p.waitForTimeout(500);
        const framed = await p.evaluate(() => document.querySelector(".content .case-frame")?.getAttribute("data-stage") ?? null);
        const wantFramed = ST.isStageKey(ST.journeyOf(key));
        await p.screenshot({ path: path.join(SHOTS, `case-${key}.png`) }).catch(() => {});
        const own = ownScreen(info, labels[key]);
        ok(`case mode: ${labels[key]}`, own && (wantFramed ? !!framed : !framed),
          [own ? "" : `shows crumb=${info.crumb} h1=${JSON.stringify(info.h1)}`, `frame=${framed ?? "none"} (expected ${wantFramed ? "framed" : "unframed"})`].filter(Boolean).join(" · "));
        if (own) loaded++;
      } catch (e) { ok(`case mode: ${labels[key]}`, false, "render failed: " + (e.message || e).slice(0, 160)); }
    }
    ok("case mode: every core screen showed its own screen", loaded === keys.length, `${loaded}/${keys.length}`);
    // the retired stage hubs: #/stage-<x>/<ref> lands on the stage's landing (its own screen), framed in the stage, with
    // the stage summary strip above the page's single h1
    let redirected = 0;
    for (const st of ST.STAGES) {
      const landing = ST.stageLanding(st.key);
      screen = `stage-${st.key}`;
      try {
        await p.goto(`${BASE}/#/stage-${st.key}/${sample}`, { waitUntil: "domcontentloaded" });
        await p.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v, landing, { timeout: 15000 });
        await p.waitForTimeout(800);
        const got = await p.evaluate(() => ({
          hash: location.hash, stage: document.querySelector(".content .case-frame")?.getAttribute("data-stage") ?? null,
          strip: document.querySelector(".content .case-frame [data-stage-strip]")?.getAttribute("data-stage-strip") ?? null,
          h1: Array.from(document.querySelectorAll(".content .page-header h1")).map((h) => h.textContent?.trim() ?? ""),
        }));
        await p.screenshot({ path: path.join(SHOTS, `case-stage-${st.key}.png`) }).catch(() => {});
        const good = got.hash.startsWith(`#/${landing}/`) && got.stage === st.key && got.strip === st.key && got.h1.length === 1 && got.h1[0] === labels[landing];
        ok(`case mode: #/stage-${st.key} (retired hub) → ${labels[landing]}, framed in ${st.label} with its stage summary strip`, good, JSON.stringify(got));
        if (good) redirected++;
      } catch (e) { ok(`case mode: #/stage-${st.key} redirects`, false, "render failed: " + (e.message || e).slice(0, 160)); }
    }
    ok("case mode: every retired stage hub URL redirected to its stage's landing", redirected === ST.STAGES.length, `${redirected}/${ST.STAGES.length}`);
    ok("case mode: no uncaught page error", errors.slice(before).filter((e) => e.hard).length === 0);
  } finally { await c.browser.close(); }
}

try {
  // Login (persona select defaults; pick E2E_ACTOR when security.mode === none).
  screen = "login";
  await login(page, ACTOR, { nav: "modules" });
  await page.waitForTimeout(900);
  ok("login → app shell renders", await page.locator(".topbar").count() > 0);

  // Screen sweep — hash navigation; each screenshot must show its OWN screen.
  let loaded = 0;
  for (const [key, label] of VIEWS) {
    screen = label;
    const before = errors.length;
    try {
      const info = await gotoView(page, key, label);
      await page.waitForTimeout(600);
      await shot(`v-${key}`);
      const hard = errors.slice(before).filter((e) => e.hard);
      const own = ownScreen(info, label);
      ok(`screen: ${label}`, hard.length === 0 && own,
        [own ? "" : `shows crumb=${info.crumb} h1=${JSON.stringify(info.h1)}`, hard.map((e) => e.msg).join(" | ")].filter(Boolean).join(" · ").slice(0, 200));
      if (own) loaded++;
    } catch (e) { ok(`screen: ${label}`, false, "render failed: " + (e.message || e).slice(0, 160)); }
  }
  ok("sweep loaded every core screen (each showing its own screen)", loaded === VIEWS.length, `${loaded}/${VIEWS.length}`);

  // Feature — RBI-only + auto-single on the New-counterparty jurisdiction dropdown.
  screen = "create-modal";
  try {
    const info = await gotoView(page, "counterparties", LABEL.counterparties);
    await page.waitForTimeout(700);
    ok("create-modal: on the Counterparties screen before clicking", ownScreen(info, LABEL.counterparties),
      `crumb=${info.crumb} h1=${JSON.stringify(info.h1)}`);
    // Contract §0.4 / §11: the full-create button reads "+ New counterparty" (ASCII +). Until the
    // counterparty-onboarding unit renames it, the legacy "New counterparty" still opens the modal —
    // reported as a page-unit WARN, so the modal flow itself is still exercised.
    const plusNew = await page.locator('button:has-text("+ New counterparty")').count();
    warn("create-modal: full-create button reads '+ New counterparty' (counterparty-onboarding)", plusNew > 0);
    await page.click(plusNew > 0 ? 'button:has-text("+ New counterparty")' : 'button:has-text("New counterparty")', { timeout: 10000 });
    await page.waitForSelector("text=New counterparty", { timeout: 8000 });
    await page.waitForTimeout(500);
    await shot("feat-create-modal");
    const jur = await page.evaluate(() => {
      const s = Array.from(document.querySelectorAll("select")).find((x) => Array.from(x.options).some((o) => /IN-RBI/i.test(o.value || o.text)));
      return s ? { value: s.value, options: Array.from(s.options).map((o) => o.value || o.text), codes: Array.from(s.options).map((o) => o.value).filter(Boolean) } : null;
    });
    ok("create modal: jurisdiction dropdown present", !!jur, jur ? JSON.stringify(jur) : "not found");
    if (jur) {
      ok("RBI-only: CBUAE hidden from onboarding", !jur.options.some((o) => /CBUAE/i.test(o)));
      // The onboarding list is every ACTIVE jurisdiction profile less those whose JURISDICTION_AVAILABILITY
      // record says onboarding:false (onboarding-shared.tsx, U1a), both read from config — as shipped AE-CBUAE and
      // BH-CBB are hidden, so IN-RBI alone is offered. Auto-single holds only when config leaves exactly one; with
      // several, nothing is chosen for the user.
      const want = await page.evaluate(async (GW) => {
        const js = await fetch(`${GW}/config/api/jurisdictions`).then((x) => x.json());
        const av = await fetch(`${GW}/config/api/masters/JURISDICTION_AVAILABILITY`).then((x) => x.json());
        const hidden = new Set((Array.isArray(av) ? av : []).filter((r) => r && r.payload && r.payload.onboarding === false).map((r) => r.recordKey));
        return (Array.isArray(js) ? js : []).filter((j) => j && j.code && j.active !== false && !hidden.has(j.code)).map((j) => j.code).sort();
      }, GW);
      ok("shipped posture: neither BH-CBB nor AE-CBUAE is offered at onboarding",
        !jur.codes.includes("BH-CBB") && !jur.codes.includes("AE-CBUAE"), `shown=${JSON.stringify(jur.codes)}`);
      const shown = jur.codes.slice().sort();   // option values; the "— choose —" placeholder has none
      ok("onboarding jurisdictions: exactly the active profiles less those JURISDICTION_AVAILABILITY hides", JSON.stringify(shown) === JSON.stringify(want),
        `shown=${JSON.stringify(shown)} config=${JSON.stringify(want)}`);
      if (want.length === 1) {
        ok(`auto-single: lone option auto-selected (${want[0]})`, jur.value === want[0], `value=${jur.value} n=${jur.options.length}`);
      } else {
        ok(`auto-single: ${want.length} options, none pre-selected`, !jur.value, `value=${jur.value} n=${jur.options.length}`);
      }
    }
    await page.keyboard.press("Escape").catch(() => {});
  } catch (e) { ok("create-modal flow", false, (e.message || String(e)).slice(0, 160)); }

  // Foundation — keyboard contract of the shared dialogs / tabs / palette (the dialog effect used to
  // re-run per keystroke and steal focus to ×; Escape inside a popup closed the whole dialog).
  screen = "keyboard";
  try {
    await gotoView(page, "governance", LABEL.governance);
    await page.waitForTimeout(900);
    const dis = page.locator(".content button", { hasText: /^Disable/ }).first();
    if (await dis.count()) {
      await dis.click();
      await page.waitForSelector(".qc-modal", { timeout: 6000 });
      const first = await page.evaluate(() => ({ close: !!document.activeElement?.closest(".qc-close"), inBody: !!document.activeElement?.closest(".qc-body") }));
      ok("dialog: initial focus is the first field, not the × button", first.inBody && !first.close, JSON.stringify(first));
      const field = page.locator(".qc-modal textarea, .qc-modal input[type=text]").first();
      if (await field.count()) {
        await field.click();
        await page.keyboard.type("abcdef");
        const v = await field.inputValue();
        const still = await field.evaluate((el) => el === document.activeElement);
        ok("dialog: six typed characters stay in the field (focus not stolen)", v === "abcdef" && still, `value=${JSON.stringify(v)} focused=${still}`);
      }
      await page.keyboard.press("Escape");
      await page.waitForTimeout(250);
      const after = await page.evaluate(() => ({ open: !!document.querySelector(".qc-modal"), focus: (document.activeElement?.textContent || "").trim().slice(0, 20) }));
      ok("dialog: Escape closes it and focus returns to the opener", !after.open && /^Disable/.test(after.focus), JSON.stringify(after));
    } else warn("dialog keyboard: no 'Disable…' confirm on AI Governance", false);

    await gotoView(page, "exceptions", LABEL.exceptions ?? "Exceptions");
    await page.waitForTimeout(900);
    const sel = page.locator(".content [role=tablist] [role=tab][aria-selected=true]").first();
    if (await sel.count()) {
      const before = (await sel.textContent())?.trim();
      await sel.focus();
      await page.keyboard.press("ArrowRight");
      await page.waitForTimeout(250);
      const st = await page.evaluate(() => ({ focus: document.activeElement?.getAttribute("role"), text: document.activeElement?.textContent?.trim(), sel: document.querySelector(".content [role=tab][aria-selected=true]")?.textContent?.trim() }));
      ok("tabs: ArrowRight moves focus and selection to the next tab", st.focus === "tab" && st.text === st.sel && st.sel !== before, JSON.stringify({ before, ...st }));
      await page.keyboard.press("Home");
    } else warn("tabs keyboard: no tab strip on Exceptions", false);

    await page.click(".topsearch");
    await page.waitForSelector(".cmdk", { timeout: 4000 });
    for (let i = 0; i < 4; i++) await page.keyboard.press("Tab");
    const pal = await page.evaluate(() => ({ role: document.querySelector(".cmdk")?.getAttribute("role"), inside: !!document.activeElement?.closest(".cmdk") }));
    await page.keyboard.press("Escape");
    await page.waitForTimeout(200);
    const palAfter = await page.evaluate(() => ({ open: !!document.querySelector(".cmdk"), focus: document.activeElement?.className || "" }));
    ok("palette: a modal dialog — Tab stays inside, Escape closes, focus returns to the search button",
      pal.role === "dialog" && pal.inside && !palAfter.open && /topsearch/.test(palAfter.focus), JSON.stringify({ ...pal, ...palAfter }));
  } catch (e) { ok("keyboard flow", false, (e.message || String(e)).slice(0, 160)); }

  // Feature — Borrower Profile Policy editor renders its field grid.
  screen = "policy-editor";
  try {
    const info = await gotoView(page, "borrowerprofilepolicy", LABEL.borrowerprofilepolicy);
    await page.waitForTimeout(800);
    await shot("feat-policy-editor");
    const t = await page.evaluate(() => document.querySelector(".content")?.innerText || "");
    ok("policy editor: on its own screen", ownScreen(info, LABEL.borrowerprofilepolicy), `crumb=${info.crumb}`);
    ok("policy editor: Mandatory/Hidden field grid renders", /Mandatory/i.test(t) && /Hidden/i.test(t));
  } catch (e) { ok("policy-editor flow", false, (e.message || String(e)).slice(0, 160)); }

  // Case navigation pass (contract §15): its own browser context, so module mode above is untouched.
  if (NAV_ARG.includes("case")) await caseModePass();

  // Feature — master default: author one (maker-checker) via the live gateway from the browser
  // context, then confirm the resolver surfaces it as isDefault (what CodeSelect pre-selects).
  screen = "master-default";
  if (READ_ONLY) warn("master default: skipped (--read-only: the smoke makes no write)", true);
  else try {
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
  console.log(`checks: ${passed} passed, ${failed} failed, ${warns.length} page-unit warning(s)`);
  warns.forEach((w) => console.log(`  [WARN] ${w}`));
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
