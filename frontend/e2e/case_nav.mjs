#!/usr/bin/env node
/**
 * case_nav.mjs — the case navigator's browser suite (docs/CASE-NAV-PLAN.md §11 "Case navigator"; UI contract §12.1,
 * §15, §17). READ-ONLY: it reads the gateway with GETs, drives a Vite serving the UI, clicks only links, tabs,
 * the navigation-mode toggle, Switch deal and Logout, and asserts at the end that NO write left the browser.
 *
 *   E2E_BASE_URL=http://127.0.0.1:5195 node e2e/case_nav.mjs [--widths=1460,390] [--only=shapes,personas,…]
 *        [--report=path.json] [--case-view=auto|fixture|live]
 *
 * Sections (each line below is one or more PASS / FAIL / SKIP assertions):
 *   shapes    each deal SHAPE the book holds (14 core shapes + extras; a missing one is a SKIP with its reason),
 *             on BOTH read paths: the per-endpoint FALLBACK (the case view answered 404, as on a stack older than
 *             GET /decision/api/case) and the CASE VIEW (the live one when the stack serves it, else a fixture built
 *             from the same live reads — e2e/case_view_fixture.mjs). On the LANDING of the case's active stage (the
 *             stage hubs are retired, docs/WORKBENCH-IA-PLAN.md W2: the hub's content is the case frame's stage
 *             summary strip) the five .stage-seg[data-status], [data-pill], the four .readiness-row[data-state] (in
 *             the strip), the strip's [data-nba-step] and the "also open" steps equal this suite's OWN re-derivation
 *             (e2e/case_oracle.mjs — it imports nothing from src/), the expanded strip's "Derived from" line names
 *             the read path, and the case-view path issues ONE case read and none of the fallback's reads. Synthetic
 *             case views cover the shapes the book does not hold (labelled FIXTURE · SYNTHETIC). A failed decision
 *             read on the fallback path reads NOT STATED everywhere, never "not routed".
 *   personas  rm · analyst · credit.officer · credit.committee · cad.maker · credit.ops · treasury.ops · demo.user:
 *             the All-screens tree equals the persona's module sidebar; on each stage the persona can open (at its
 *             entry: the landing, else the stage's first tab it can open) the stage tabs are exactly the stage's
 *             tabs the persona can open (per its module sidebar), grouped by workbench (a name per group when two
 *             show), conditional tabs per the records; the case-wide links are the persona's; out-of-scope stages
 *             are status-only (data-withheld, no record id, a stepper segment that is no link); the next action's
 *             data-nba-stance equals the oracle's stance (YOU · YOU_SCOPE · WAITING · CLOSED · NONE).
 *   defaults  per-persona default mode and landing with no ?nav= (case → My Workspace; portfolio / compliance →
 *             modules); a deep link opened before sign-in is honoured in both modes.
 *   storage   the mode is per actor (A's toggle never applies to B), survives A's logout, Reset restores the role
 *             default, ?nav= applies, is saved for the signed-in actor (or the next one on the Login screen) and is
 *             stripped from the URL.
 *   links     every registry key as #/<key>/<ref> opens the same h1 in both modes; framing follows the rule (stage
 *             screens in case mode when the counterparty matches; never in module mode, notfound or the portal);
 *             each retired #/stage-<x>/<ref> REDIRECTS (replaceState) to that stage's landing in both modes; legacy
 *             URLs keep their meaning (#/limits?cp=<other> unframed with the picker + mismatch Notice, a retired
 *             hub's ?focus=row:<key> opens that readiness row in the strip, a tab is current on its own screen);
 *             the strip is collapsed by default (one line) and expands to the tiles and the record.
 *   history   Back / Forward walk tabs and stages; Switch deal replaces the URL (no new history entry).
 *   opencase  a Deal Pipeline row opens the case at its ACTIVE stage (the oracle's) — on the tab its next action
 *             targets when the reader can open it there, else the stage's landing — the jump replacing the history
 *             entry so Back returns to the pipeline; closing the case (×) lands on My Workspace with no case open and
 *             the Recent list opens the case at its stage again; module mode keeps the Deal Workspace.
 *   remount   framing on / off never remounts the page: a probe on the page root survives the mode toggle and
 *             picking a deal on #/cad with no deal open.
 *   getcount  across ≥ 4 tab changes, (case GETs − module-mode GETs) ≤ 1 per case-state endpoint on the fallback
 *             path, ONE case-view read on the case-view path, and a focus re-read is one burst (then throttled).
 *   writes    zero non-GET requests from the browser across the whole run (the sign-in POST and named page
 *             read-POSTs excepted).
 *
 * Widths: the shape, persona, defaults, storage, history, remount and GET-count sections and the every-key deep-link
 * pass run at the FIRST width; at EVERY width the legacy URLs (?focus=row:, #/limits?cp=<other>) and the frame's fit
 * (framed, no horizontal page overflow) are asserted.
 *
 * Personas sign in through the real Login screen; one outside its list (collections.ops) is added to the persona
 * select as an option, and the sign-in itself is the real one.
 *
 * SAMPLE_REF: env, else $E2E_FIXTURES' sampleRef, else HLX-2026-3BMCCB when the book holds it, else the first
 * sanctioned deal. Exit 1 on any FAIL; a SKIP never fails the run, but fewer than 8 core shapes present does.
 */
import fs from "fs";
import os from "os";
import path from "path";
import { BASE, GW, FRONTEND, registry, stageMap, loadPlaywright, chromePath, openUserMenu, openScreensPanel } from "./e2e_common.mjs";

/** The navigation-mode buttons, Reset and Logout live in the account menu (avatar): open it, then click. */
async function menuClick(page, sel) {
  await openUserMenu(page);
  await page.click(sel);
}
import { liveReads, caseViewFrom, synth } from "./case_view_fixture.mjs";
import { fromReads, fromView, expectCase, stanceFor, viewerOf, stepStage } from "./case_oracle.mjs";
import { standingOf, openTargetOf } from "./case_oracle.mjs";

const argv = process.argv.slice(2);
const opt = (k) => { const a = argv.find((x) => x.startsWith(`--${k}=`)); return a ? a.slice(k.length + 3) : undefined; };
const WIDTHS = (opt("widths") || "1460,390").split(",").map(Number).filter(Boolean);
const ONLY = new Set((opt("only") || "").split(",").filter(Boolean));
const on = (s) => !ONLY.size || ONLY.has(s);
const REPORT = opt("report") || path.join(os.tmpdir(), "helix-case-nav.json");
const FIXTURES = process.env.E2E_FIXTURES || path.join(os.tmpdir(), "helix-contract-fixtures.json");
const CASE_VIEW_MODE = opt("case-view") || "auto";
const W0 = WIDTHS[0] ?? 1460;

const REG = registry();
const SCREEN = Object.fromEntries(REG.map((s) => [s.key, s]));
const ST = await stageMap();
const ALL = () => true;
/**
 * Where a stage opens for a reader (the stage hubs are retired): its landing, else the stage's first tab they can open
 * (case-stages.ts stageEntry); a stage with none in their scope opens nowhere, so the suite opens the case-wide Deal
 * file instead — which, on a fresh load, frames the case's ACTIVE stage.
 */
const entryOf = (stage, canOpen = ALL, flags = ST.UNKNOWN_TAB_FLAGS) => ST.stageEntry(stage, canOpen, flags) ?? "workspace";

/* ================================================================== reporting */

const results = [];
let section = "setup";
/** Run state finish() reports (declared up-front: finish() may run before discovery completes). */
const FOUND = {};
/** Run-level disclosures the summary carries (a coverage gap that is not a FAIL, said out loud). */
const NOTES = [];
let corePresent = 0;
let USE_LIVE_VIEW = false;
function check(name, ok, detail = "") {
  results.push({ section, name, status: ok ? "PASS" : "FAIL", detail: ok ? "" : String(detail).slice(0, 900) });
  console.log(`${ok ? "PASS" : "FAIL"}  [${section}] ${name}${ok || !detail ? "" : `  — ${String(detail).slice(0, 400)}`}`);
  return !!ok;
}
function skip(name, why) {
  results.push({ section, name, status: "SKIP", detail: why });
  console.log(`SKIP  [${section}] ${name}  — ${why}`);
}
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
/** Run one section; an error it throws (a screen that never renders, a selector that never appears) is a FAIL, and the run goes on. */
async function guarded(name, fn) {
  section = name;
  try { await fn(); } catch (e) { check(`${name}: the section ran to completion`, false, String(e?.message ?? e).split("\n")[0]); }
  for (const c of browser.contexts()) await c.close().catch(() => {});
}

/* ================================================================== the gateway (GETs only) */

async function get(p) {
  try {
    const r = await fetch(GW + p);
    const t = await r.text();
    let b = null;
    try { b = t ? JSON.parse(t) : null; } catch { b = t; }
    return { ok: r.ok, status: r.status, body: b, reason: r.ok ? null : `HTTP ${r.status}${b?.message ? `: ${b.message}` : ""}` };
  } catch (e) { return { ok: false, status: 0, body: null, reason: String(e?.message ?? e) }; }
}
const body = async (p) => { const r = await get(p); return r.ok ? r.body : null; };
const list = (b) => (Array.isArray(b) ? b : []);
const up = (v) => String(v ?? "").trim().toUpperCase();

/* ================================================================== the browser */

const { name: PW_NAME, pw } = loadPlaywright();
const EXE = PW_NAME === "playwright-core" ? chromePath() : undefined;
const browser = await pw.chromium.launch(EXE ? { executablePath: EXE, headless: true, args: ["--no-sandbox"] } : {});
/** Every request any page of the run sent to the gateway: [{method, url, ctx}]. */
const ALL_REQUESTS = [];
/** Page read-POSTs a page issues on load in both modes (they persist nothing) — named, never hidden. */
const READ_POSTS = [{ re: /\/config\/api\/models\/validate(\?|$)/, why: "Model Builder's live validation of the draft model (persists nothing)" }];
const SIGN_IN = /\/config\/api\/auth\/login(\?|$)/;
/** The Logout's POST /auth/logout (SEC-05: the gateway records the tab's sign-out) — a session act, not a domain write. */
const SIGN_OUT = /^\/auth\/logout(\?|$)/;

/**
 * `strip`: the stage summary strip's per-viewer preference (localStorage helix.case.strip). "open" (the default here)
 * expands it on every load, so the readiness rows, the record and the "Derived from" line the hub once showed are on
 * screen; null leaves the shipped default (collapsed: one line, status + readiness).
 */
async function newContext(tag, { width = W0, caseView = "fallback", fixtures = {}, extraRoutes = [], strip = "open" } = {}) {
  const context = await browser.newContext({ viewport: { width, height: width <= 640 ? 844 : 900 } });
  if (strip) await context.addInitScript((v) => { try { localStorage.setItem("helix.case.strip", v); } catch { /* blocked */ } }, strip);
  const log = [];
  context.on("request", (r) => {
    const u = r.url();
    if (!u.startsWith(GW)) return;
    const e = { method: r.method(), url: u.slice(GW.length), at: Date.now(), ctx: tag };
    log.push(e);
    ALL_REQUESTS.push(e);
  });
  // The case view: "fallback" answers 404 (a decision-service without it, as the older shared stack does), so the
  // case state reads per endpoint; "view" answers the fixture for that deal (404 for any other deal); "live" passes
  // the request to the stack.
  if (caseView !== "live") {
    await context.route(/\/decision\/api\/case\/[^/?#]+(\?|$)/, (route) => {
      const ref = decodeURIComponent(new URL(route.request().url()).pathname.split("/").pop());
      const fx = caseView === "view" ? fixtures[ref] : null;
      return fx ? route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fx) })
        : route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ status: 404, error: "Not Found", message: `No static resource api/case/${ref}.` }) });
    });
  }
  for (const r of extraRoutes) await context.route(r.re, r.handler);
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
  return { context, page, log, errors };
}

/** Sign in through the Login screen. nav = "case" | "modules" boots with ?nav=; null = the role default. */
async function signIn(page, actor, nav = null, { hash = "" } = {}) {
  await page.goto(`${BASE}/${nav ? `?nav=${nav}` : ""}${hash}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector('button:has-text("Sign in")', { timeout: 25000 });
  // A persona outside the Login list (e.g. collections.ops) is added as an option: the login itself is the real one.
  await page.evaluate((a) => {
    const s = document.querySelector("select");
    if (s && ![...s.options].some((o) => o.value === a)) { const o = document.createElement("option"); o.value = a; o.textContent = a; s.appendChild(o); }
  }, actor);
  await page.selectOption("select", actor).catch(() => {});
  await page.click('button:has-text("Sign in")');
  await page.waitForSelector(".topbar", { timeout: 25000 });
  await page.waitForFunction(() => !!document.querySelector(".content")?.getAttribute("data-view"), null, { timeout: 15000 });
}
const navModeOf = (page) => page.evaluate(() => document.querySelector(".nav")?.getAttribute("data-nav-mode") ?? null);

async function goHash(page, hash, view) {
  await page.goto(`${BASE}/${hash}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v
    && !!document.querySelector(".content .page-header h1"), view, { timeout: 20000 });
}

/**
 * Open a stage of a deal for a reader at its entry (entryOf), the way the stepper does: a counterparty-carrying tab
 * carries the deal's counterparty. Returns the screen key it opened.
 */
async function goStage(page, stage, ref, canOpen = ALL, flags = ST.UNKNOWN_TAB_FLAGS) {
  const key = entryOf(stage, canOpen, flags);
  const tab = ST.stageDef(stage).tabs.find((t) => t.key === key);
  const cp = tab?.carry === "cp" ? BY_REF.get(ref)?.counterpartyRef : null;
  // The Deal file keeps the stage it was opened from; a FRESH load (not a same-document hash change) frames the case's
  // active stage, which is what the fallback is for.
  if (key === "workspace") await page.goto("about:blank");
  await goHash(page, `#/${key}/${ref}${cp ? `?cp=${encodeURIComponent(cp)}` : ""}`, key);
  return key;
}

/**
 * #101 (verifier): in the Documentation & release stage summary (the strip, expanded), the Sanction-to-draw
 * "Sanctioned" line of a laterRound deal reads the standing sanction — data-state MET, its text quoting #<standing> —
 * never the later round's REFER (BLOCKED) or pending row (NOT_MET) under a frame that says the sanction of record
 * stands. Opens the release stage when it is not the one framed.
 */
async function checkStandingS2d(page, tag, ref, active, standing) {
  if (active !== "release") { await goStage(page, "release", ref); await settleCase(page, { strip: true }); }
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-s2d="sanctioned"]');
    return !!el && el.getAttribute("data-state") !== "LOADING";
  }, null, { timeout: 20000 }).catch(() => {});
  const got = await page.evaluate(() => {
    const el = document.querySelector('[data-s2d="sanctioned"]');
    return el ? { state: el.getAttribute("data-state"), text: (el.querySelector(".s2d-text")?.textContent ?? "").trim() } : null;
  });
  check(`laterRound ${tag}: the release stage summary's Sanctioned line [data-s2d=sanctioned] reads MET quoting the sanction of record #${standing} (#101)`,
    standing != null && !!got && got.state === "MET" && got.text.includes(`#${standing}`), JSON.stringify(got)?.slice(0, 400));
}

/**
 * Wait until the frame's case state settled (no LOADING segment / readiness row / pill) and is stable. `strip`: also
 * wait for the stage summary strip (the retired hub's content) — its readiness rows and, expanded, its "Derived from".
 */
async function settleCase(page, { strip = false } = {}) {
  await page.waitForFunction((strip) => {
    const segs = [...document.querySelectorAll(".case-frame .stage-seg")];
    if (segs.length !== 5 || segs.some((s) => s.dataset.status === "LOADING")) return false;
    const pill = document.querySelector(".case-frame [data-pill]")?.getAttribute("data-pill");
    if (!pill || pill === "LOADING") return false;
    if (strip) {
      const st = document.querySelector(".case-frame [data-stage-strip]");
      if (!document.querySelector(".nba-strip") || !st || st.getAttribute("aria-busy") === "true") return false;
      if (st.getAttribute("data-withheld") !== "true" && st.getAttribute("data-expanded") === "true" && !st.querySelector("[data-derived-from]")) return false;
      if (!document.querySelector(".readiness-row") || document.querySelector('.readiness-row[data-state="LOADING"]')) return false;
    }
    return true;
  }, strip, { timeout: 25000 }).catch(() => {});
  let prev = null;
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(500);
    const now = JSON.stringify(await readCase(page));
    if (now === prev) return;
    prev = now;
  }
}

/** Everything the frame and its stage summary strip state about the case (data-* only). */
function readCase(page) {
  return page.evaluate(() => {
    const q = (s, r = document) => [...r.querySelectorAll(s)];
    const frame = document.querySelector(".content > .case-frame");
    const strip = frame?.querySelector(".nba-strip");
    // The hub's own next-action card is retired (docs/NAV-REDESIGN.md §2.6), and so are the hubs: the frame's callout IS
    // the next action on every framed screen — it is read as both the strip and the card.
    const card = document.querySelector("[data-nba-card]") ?? strip;
    const sum = frame?.querySelector("[data-stage-strip]");
    return {
      framed: !!frame, stage: frame?.getAttribute("data-stage") ?? null, ref: frame?.getAttribute("data-ref") ?? null,
      segs: Object.fromEntries(q(".stage-seg", frame ?? document.createElement("i")).map((s) => [s.dataset.stage, s.dataset.status])),
      segWithheld: q(".stage-seg[data-withheld]", frame ?? document.createElement("i")).map((s) => s.dataset.stage),
      segTitles: Object.fromEntries(q(".stage-seg", frame ?? document.createElement("i")).map((s) => [s.dataset.stage, s.getAttribute("title") ?? ""])),
      // where each stepper segment opens: its stage's entry for this reader, or null for a status-only segment (no link)
      segTo: Object.fromEntries(q(".stage-seg", frame ?? document.createElement("i")).map((s) => [s.dataset.stage, s.tagName === "A" ? s.getAttribute("data-to") : null])),
      // the stage summary strip (the retired hub's content)
      stripSummary: sum ? { stage: sum.getAttribute("data-stage-strip"), expanded: sum.getAttribute("data-expanded"), withheld: sum.getAttribute("data-withheld") === "true",
        toggle: !!sum.querySelector(".stage-strip-toggle"), tiles: q(".stat", sum).length, text: (sum.textContent ?? "").trim().slice(0, 400) } : null,
      // the stage's tabs, grouped by workbench (case-stages.ts), and the case-wide links in the band
      groups: q(".content [data-case-nav] .stage-tab-group").map((g) => ({ wb: g.dataset.workbench, label: !!g.querySelector(".stage-tab-group-label"),
        tabs: q("[data-tab]", g).map((t) => t.dataset.tab) })),
      caseWide: q("[data-case-wide]", frame ?? document.createElement("i")).map((a) => a.dataset.caseWide),
      caseWideCurrent: frame?.querySelector('[data-case-wide][aria-current="page"]')?.getAttribute("data-case-wide") ?? null,
      pill: frame?.querySelector("[data-pill]")?.getAttribute("data-pill") ?? null,
      rows: Object.fromEntries(q(".readiness-row").map((r) => [r.dataset.row, r.dataset.state])),
      rowWithheld: q(".readiness-row[data-withheld]").map((r) => r.dataset.row),
      rowText: Object.fromEntries(q(".readiness-row").map((r) => [r.dataset.row, (r.textContent ?? "").trim()])),
      strip: strip ? { step: strip.dataset.nbaStep, stance: strip.dataset.nbaStance, owner: strip.dataset.nbaOwner, withheld: strip.dataset.withheld === "true",
        text: (strip.textContent ?? "").trim(), control: strip.querySelector(".nba-control > a")?.getAttribute("href") ?? null, controlCls: strip.querySelector(".nba-control > a")?.className ?? null } : null,
      card: card ? { step: card.dataset.nbaStep, stance: card.dataset.nbaStance, withheld: card.dataset.withheld === "true", text: (card.textContent ?? "").trim() } : null,
      also: q("[data-nba-also]").map((x) => x.dataset.nbaAlso).filter((k) => k !== "own-item"),
      derived: document.querySelector("[data-derived-from]")?.textContent?.trim() ?? null,
      // the stage's tabs ride on the framed page's own title row (PageHeader .ph-tabs), not inside .case-frame
      tabs: q(".content [data-case-nav] [data-tab]").map((t) => t.dataset.tab),
      currentTab: document.querySelector('.content [data-case-nav] [aria-current="page"]')?.getAttribute("data-tab") ?? null,
      summary: q("[data-stage-summary]").map((s) => ({ stage: s.dataset.stageSummary, withheld: s.dataset.withheld === "true", text: (s.textContent ?? "").trim().slice(0, 400) })),
      h1: q(".content .page-header h1").map((h) => (h.textContent ?? "").trim()),
      view: document.querySelector(".content")?.getAttribute("data-view") ?? null,
      hash: location.hash,
      degraded: (frame?.querySelector(".degraded, [data-degraded], .notice")?.textContent ?? "").trim().slice(0, 300),
    };
  });
}

/**
 * Sidebar keys: module mode = the whole tree; case mode = the All-screens tree. The tree lists workbenches
 * (workbenches.ts); each item states the screens it reaches for this viewer in `data-tabs`, so the keys are those
 * screens — the viewer's module scope, screen by screen, exactly as before the tree was grouped.
 */
const sidebarKeys = (page, scope) => page.evaluate((scope) =>
  [...document.querySelectorAll(`${scope} .nav-group a.nav-item[data-view]`)]
    .flatMap((a) => (a.hasAttribute("data-tabs") ? (a.getAttribute("data-tabs") || "").split(/\s+/).filter(Boolean) : [a.getAttribute("data-view")])), scope);

/* ================================================================== discovery */

section = "discover";
const APPS = list(await body("/origination/api/applications"));
const BY_REF = new Map(APPS.map((a) => [a.reference, a]));
const SAMPLE = (() => {
  if (process.env.SAMPLE_REF && BY_REF.has(process.env.SAMPLE_REF)) return process.env.SAMPLE_REF;
  try { const f = JSON.parse(fs.readFileSync(FIXTURES, "utf8")); if (f.sampleRef && BY_REF.has(f.sampleRef)) return f.sampleRef; } catch { /* none */ }
  if (BY_REF.has("HLX-2026-3BMCCB")) return "HLX-2026-3BMCCB";
  return APPS.find((a) => ["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"].includes(up(a.status)))?.reference ?? null;
})();
console.log(`case_nav: UI ${BASE} · gateway ${GW} · ${APPS.length} deals · sample ${SAMPLE ?? "—"} · widths ${WIDTHS.join(",")}`);
if (!check("the gateway lists deals and a sanctioned sample deal exists", APPS.length > 0 && !!SAMPLE, `${APPS.length} deals, sample ${SAMPLE}`)) {
  await finish();
}

/** Bounded-concurrency map. */
async function pmap(items, fn, conc = 10) {
  const out = new Array(items.length);
  let i = 0;
  await Promise.all(Array.from({ length: conc }, async () => { while (i < items.length) { const k = i++; out[k] = await fn(items[k], k); } }));
  return out;
}

// Pass 1: every deal's latest decision (one GET each).
const DEC = new Map();
await pmap(APPS, async (a) => { const r = await get(`/decision/api/decisions/${encodeURIComponent(a.reference)}`); DEC.set(a.reference, r.ok ? r.body : r.status === 404 ? null : undefined); });
const sanctionedDec = (d) => !!d && up(d.status) === "DECIDED" && ["APPROVE", "CONDITIONAL_APPROVE"].includes(up(d.outcome));
const SANCTIONED_ST = ["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"];
// Pass 1b (#301): origination's lifecycle verdict for every deal whose stored status reads sanctioned while its latest
// decision is not a sanction (CR-01's question) — the verdict decides whether it is a contradiction or a later round
// on top of a standing sanction of record. One GET each, only for those deals.
const LIFE = new Map();
await pmap(APPS.filter((a) => SANCTIONED_ST.includes(up(a.status)) && DEC.get(a.reference) !== undefined && !sanctionedDec(DEC.get(a.reference))), async (a) => {
  const r = await get(`/origination/api/applications/${encodeURIComponent(a.reference)}/lifecycle`);
  LIFE.set(a.reference, r.ok ? r.body : null);
});
const standingFor = (ref) => standingOf(LIFE.get(ref) ?? null);

/**
 * The deal shapes. `core` marks the 14 the plan's floor counts (≥ 8 must be present on the fixture stack);
 * `pre` shapes are found among undecided deals by their evidence, `post` shapes among sanctioned ones.
 */
const SHAPES = [
  { id: "fxUnavailable", core: true, what: "unrouted, a facility currency has no FX rate (Request BLOCKED FX_UNAVAILABLE)", kind: "pre", t: (x) => x.env?.basis === "FX_UNAVAILABLE" },
  { id: "noEvidence", core: true, what: "facilities, no document / spread / rating (Evidence NOT STARTED)", kind: "pre", t: (x) => ["SINGLE_CURRENCY", "FX_CONVERTED"].includes(x.env?.basis) && x.docs === 0 && x.periods === 0 && !x.rating },
  { id: "spreadDraft", core: true, what: "a draft spread, not confirmed (confirmSpread)", kind: "pre", t: (x) => x.periods > 0 && !x.conf && x.sim === 0 && x.env?.basis !== "FX_UNAVAILABLE" },
  { id: "simulatedSpread", core: true, what: "an unconfirmed spread holding SIMULATED cells (Evidence BLOCKED SIMULATED_SPREAD)", kind: "pre", t: (x) => x.sim > 0 && !x.conf },
  { id: "ratingPending", core: true, what: "a rating pending approval (approveOverride)", kind: "pre", t: (x) => x.rating?.ap === "PENDING_APPROVAL" && x.env?.basis !== "FX_UNAVAILABLE" },
  { id: "pendingSingle", core: true, what: "routed, PENDING_APPROVAL, single signatory (decide)", kind: "dec", t: (d, a) => up(d?.status) === "PENDING_APPROVAL" && d.committeeMode === false && !!d.routingBasis && !["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"].includes(up(a.status)) },
  { id: "pendingCommittee", core: true, what: "routed, PENDING_APPROVAL, committee (committeeVote)", kind: "dec", t: (d, a) => up(d?.status) === "PENDING_APPROVAL" && d.committeeMode === true && !["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"].includes(up(a.status)) },
  { id: "referred", core: true, what: "DECIDED REFER (Review BLOCKED · referred back)", kind: "dec", t: (d, a) => up(d?.status) === "DECIDED" && up(d.outcome) === "REFER" && standingFor(a.reference) == null && !SANCTIONED_ST.includes(up(a.status)) },
  { id: "declined", core: true, what: "DECIDED DECLINE (Review CLOSED; Release / Monitoring NOT APPLICABLE)", kind: "dec", t: (d) => up(d?.status) === "DECIDED" && up(d.outcome) === "DECLINE" },
  { id: "withdrawn", core: true, what: "deal WITHDRAWN (CLOSED · WITHDRAWN)", kind: "app", t: (a) => up(a.status) === "WITHDRAWN" },
  { id: "contradiction", core: true, what: "deal status reads sanctioned, no approving decision, and the lifecycle verdict states no sanction of record (CR-01 NOT STATED)", kind: "app", t: (a, d) => SANCTIONED_ST.includes(up(a.status)) && d !== undefined && !sanctionedDec(d) && standingFor(a.reference) == null },
  // #301: a later round (re-route / REFER) on top of a sanction of record origination's lifecycle verdict states — Review DONE quoting it
  { id: "laterRound", what: "a re-route / REFER on top of the sanction of record the lifecycle verdict states (#301: Review SANCTIONED · LATER ROUND)", kind: "app", t: (a, d) => SANCTIONED_ST.includes(up(a.status)) && !!d && !sanctionedDec(d) && standingFor(a.reference) != null },
  { id: "sanctionedNoCad", core: true, what: "sanctioned, no CAD case, nothing drawn (openCad)", kind: "post", t: (p) => !p.cad && p.released === 0 },
  { id: "cadOpen", core: true, what: "a CAD case CHECKLIST / IN_PROGRESS / DEVIATION (workChecklist / completeCad)", kind: "post", t: (p) => ["CHECKLIST", "IN_PROGRESS", "DEVIATION"].includes(p.cad?.status) },
  { id: "released", core: true, what: "LIMIT_RELEASED, utilisation open (Facility released)", kind: "post", t: (p) => p.cad?.status === "LIMIT_RELEASED" && ["NOT_REQUIRED", "REQUIRED_RELEASED"].includes(p.posture) },
  // extras (not counted toward the 14)
  { id: "docsNoSpread", what: "documents attached, no spread period (spread)", kind: "pre", t: (x) => x.docs > 0 && x.periods === 0 && !x.rating },
  { id: "capitalStep", what: "rating confirmed, no capital projection (capital)", kind: "pre", t: (x) => x.rating?.conf && !x.cap && x.conf && x.env?.basis !== "FX_UNAVAILABLE" },
  { id: "priceStep", what: "capital projected, not priced (price)", kind: "pre", t: (x) => x.rating?.conf && x.cap && !x.price && x.conf && x.env?.basis !== "FX_UNAVAILABLE" },
  { id: "routable", what: "confirmed spread and rating, priced, not routed (proposal / route)", kind: "pre", t: (x) => x.rating?.conf && x.cap && x.price && x.conf && x.env?.basis !== "FX_UNAVAILABLE" },
  { id: "legacyPending", what: "a PENDING_APPROVAL decision with no routing basis (legacy row)", kind: "dec", t: (d, a) => up(d?.status) === "PENDING_APPROVAL" && !d.routingBasis && !["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"].includes(up(a.status)) },
  { id: "cadCompleted", what: "CAD COMPLETED, release not triggered (limitRelease)", kind: "post", t: (p) => p.cad?.status === "COMPLETED" },
  { id: "releasedRequired", what: "LIMIT_RELEASED, every SANCTIONED node released (REQUIRED_RELEASED)", kind: "post", t: (p) => p.cad?.status === "LIMIT_RELEASED" && p.posture === "REQUIRED_RELEASED" },
  { id: "releasedNoTree", what: "LIMIT_RELEASED with no limit tree (buildLimitTree)", kind: "post", t: (p) => p.cad?.status === "LIMIT_RELEASED" && p.posture === "NO_TREE" },
  { id: "requiredAwaiting", what: "LIMIT_RELEASED with nodes still SANCTIONED (Release BLOCKED)", kind: "post", t: (p) => p.cad?.status === "LIMIT_RELEASED" && p.posture === "REQUIRED_AWAITING" },
  { id: "drawn", what: "a RELEASED drawdown (Drawn · monitoring)", kind: "post", t: (p) => p.released > 0 },
  { id: "draftDrawdown", what: "a DRAFT drawdown (authorizeDrawdown)", kind: "post", t: (p) => p.draft > 0 },
  { id: "monitoringAttention", what: "a breached covenant test / overdue MER item / open collections case (Monitoring ATTENTION)", kind: "post", t: (p) => p.attn > 0 && p.cad?.status === "LIMIT_RELEASED" },
];
const shapeOf = (id) => SHAPES.find((s) => s.id === id);
for (const a of APPS) {
  const d = DEC.get(a.reference);
  for (const s of SHAPES) {
    if (FOUND[s.id]) continue;
    if (s.kind === "app" && s.t(a, d)) FOUND[s.id] = a.reference;
    if (s.kind === "dec" && d && s.t(d, a)) FOUND[s.id] = a.reference;
  }
}
// Pass 2: undecided deals' evidence (envelope, documents, analysis, risk summary) until every pre shape is found.
const undecided = APPS.filter((a) => DEC.get(a.reference) === null && !["WITHDRAWN", "APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED", "PENDING_APPROVAL"].includes(up(a.status)));
const preShapes = SHAPES.filter((s) => s.kind === "pre");
for (let i = 0; i < undecided.length && preShapes.some((s) => !FOUND[s.id]); i += 20) {
  const batch = await pmap(undecided.slice(i, i + 20), async (a) => {
    const r = encodeURIComponent(a.reference);
    const [env, docs, ana, risk] = await Promise.all([body(`/origination/api/applications/${r}/envelope`), body(`/origination/api/applications/${r}/documents`),
      body(`/origination/api/applications/${r}/analysis`), body(`/risk/api/risk/${r}`)]);
    const periods = list(ana?.periods);
    return { ref: a.reference, env: env ? { n: list(env.facilities).length, basis: up(env.totalProposedBasis) } : null, docs: list(docs).length,
      periods: periods.length, sim: periods.reduce((s, p) => s + list(p.lines).filter((l) => l.sourceDocument === "SIMULATED").length, 0),
      conf: ana?.spreadConfirmed === true, rating: risk?.rating ? { conf: risk.rating.confirmed === true, ap: up(risk.rating.approvalStatus) } : null,
      cap: !!risk?.capital, price: !!risk?.pricing };
  });
  for (const x of batch) for (const s of preShapes) if (!FOUND[s.id] && x.env && s.t(x)) FOUND[s.id] = x.ref;
}
// Pass 3: sanctioned deals' post-sanction facts (CAD, release posture, drawdowns, monitoring) until every post shape is found.
const CAD_INBOX = list(await body("/decision/api/cad/cases"));
const sanctionedRefs = APPS.filter((a) => sanctionedDec(DEC.get(a.reference))).map((a) => a.reference);
const postShapes = SHAPES.filter((s) => s.kind === "post");
for (let i = 0; i < sanctionedRefs.length && postShapes.some((s) => !FOUND[s.id]); i += 16) {
  const batch = await pmap(sanctionedRefs.slice(i, i + 16), async (ref) => {
    const r = encodeURIComponent(ref);
    const cases = CAD_INBOX.filter((c) => (c.applicationRef ?? c.applicationReference) === ref).sort((a, b) => b.id - a.id);
    const [rel, dd, sched, mer, coll] = await Promise.all([body(`/limits/api/limits/by-application/${r}/release-status`), body(`/decision/api/disbursement/${r}`),
      body(`/decision/api/covenants/tracking/${r}`), body(`/decision/api/mer/${r}`), body(`/decision/api/collections?reference=${r}`)]);
    const posture = !rel ? "UNKNOWN" : !rel.totalNodes ? "NO_TREE" : rel.releaseRequiredNodes > 0 ? (rel.awaitingRelease > 0 ? "REQUIRED_AWAITING" : "REQUIRED_RELEASED") : "NOT_REQUIRED";
    const cadStatus = cases[0] ? up((await body(`/decision/api/cad/cases/${cases[0].id}`))?.cadCase?.status ?? cases[0].status) : null;
    return { ref, cad: cases[0] ? { status: cadStatus } : null, posture, released: list(dd).filter((x) => up(x.status) === "RELEASED").length,
      draft: list(dd).filter((x) => up(x.status) === "DRAFT").length,
      attn: list(sched).filter((x) => ["BREACHED", "OVERDUE"].includes(up(x.status))).length + list(mer).filter((x) => ["OVERDUE", "ESCALATED"].includes(up(x.status))).length
        + list(coll).filter((x) => ["OPEN", "RESTRUCTURED", "LEGAL"].includes(up(x.status))).length };
  }, 8);
  for (const p of batch) for (const s of postShapes) if (!FOUND[s.id] && s.t(p)) FOUND[s.id] = p.ref;
}
corePresent = SHAPES.filter((s) => s.core && FOUND[s.id]).length;
for (const s of SHAPES) console.log(`  ${s.core ? "core " : "extra"} ${s.id.padEnd(20)} ${FOUND[s.id] ?? "— not in this book"}`);
// The CR-01 'contradiction' shape (a sanctioned stored status with no sanctioning decision of record) has NO producer
// under the derived lifecycle: the shipped WITHDRAW_ONLY status PATCH types nothing but WITHDRAWN, and a derived status
// always has its decision. Only legacy ADMIN_PATCH rows (the retired typed fixtures) still hold it. When it is missing,
// say so — the floor below must not absorb it silently. The pure rule stays covered by `npm run case:selftest` (CR-01).
if (!FOUND.contradiction) {
  const n = "core shape 'contradiction' (CR-01 NOT STATED) is not in this book and has no producer on a WITHDRAW_ONLY stack "
    + "(no fixture can type a sanctioned status without a sanctioning decision of record; only legacy ADMIN_PATCH rows did): "
    + "the live-browser rendering of CR-01's contradiction is NOT exercised on this run; the pure rule is covered by "
    + "`npm run case:selftest` (CR-01)";
  NOTES.push(n);
  console.log(`NOTE  [shapes] ${n}`);
}
check(`the book holds at least 8 of the 14 core deal shapes (${corePresent} present${FOUND.contradiction ? "" : "; 'contradiction' unproducible under WITHDRAW_ONLY — see the NOTE"})`, corePresent >= 8,
  SHAPES.filter((s) => s.core && !FOUND[s.id]).map((s) => s.id).join(", "));

// The live case view: served by the stack (a merged decision-service) or not (the older jars → fixtures).
const liveView = await get(`/decision/api/case/${encodeURIComponent(SAMPLE)}`);
const LIVE_VIEW = liveView.ok && liveView.body?.applicationRef === SAMPLE;
USE_LIVE_VIEW = CASE_VIEW_MODE === "live" || (CASE_VIEW_MODE === "auto" && LIVE_VIEW);
console.log(`  case view on the stack: ${LIVE_VIEW ? "served (GET /decision/api/case answers)" : `not served (${liveView.reason})`} → the case-view path uses ${USE_LIVE_VIEW ? "the LIVE case view" : "FIXTURES built from the live reads"}`);

/** Reads + oracle per deal (cached). */
const CASES = new Map();
async function caseOf(ref) {
  if (CASES.has(ref)) return CASES.get(ref);
  const R = await liveReads(get, ref);
  const view = USE_LIVE_VIEW ? (await get(`/decision/api/case/${encodeURIComponent(ref)}`)).body : caseViewFrom(R, ref);
  const c = { ref, R, view, fan: expectCase(fromReads(R)), cv: expectCase(fromView(view)) };
  CASES.set(ref, c);
  return c;
}

/* ================================================================== shapes × both read paths */

/**
 * Reads only the per-endpoint fallback makes (no hub summary reads them itself: the Monitoring hub's own covenant /
 * schedule / history / EWS reads and the Review hub's votes / history are hub-only reads, plan §6.3, so they are
 * not in this list).
 */
const FALLBACK_ONLY_READS = [/\/applications\/[^/]+\/structure(\?|$)/, /\/credit-proposal\/versions(\?|$)/, /\/commentary\/applications\//,
  /\/pricing\/exception(\?|$)/, /\/release-status(\?|$)/, /\/cps\/gate\//, /\/perfection\/cases\?/, /\/rating-review\?reference=/];

function compareCase(tag, got, exp, path) {
  check(`${tag}: stage statuses ${Object.values(exp.stages).join(" · ")}`, eq(got.segs, exp.stages), JSON.stringify(got.segs));
  check(`${tag}: pill ${exp.pill}`, got.pill === exp.pill, got.pill);
  check(`${tag}: readiness ${Object.entries(exp.readiness).map(([k, v]) => `${k}=${v}`).join(" ")}`, eq(got.rows, exp.readiness), JSON.stringify(got.rows));
  check(`${tag}: next action ${exp.nba.key} on the strip and the card`, got.strip?.step === exp.nba.key && got.card?.step === exp.nba.key,
    `strip ${got.strip?.step} card ${got.card?.step}`);
  check(`${tag}: also open ${exp.nba.alsoKeys.join(",") || "(none)"}`, eq(got.also, exp.nba.alsoKeys), got.also.join(","));
  const wantPath = path === "view" ? /one case-view read \(GET \/decision\/api\/case\// : /per-endpoint reads \(fallback\): the case view read \(GET \/decision\/api\/case\/[^)]+\) answered HTTP 404/;
  check(`${tag}: the expanded strip's "Derived from" names the ${path === "view" ? "case-view read" : "fallback and why"}`, wantPath.test(got.derived ?? ""), (got.derived ?? "").slice(0, 240));
  check(`${tag}: framed in its active stage (data-stage ${exp.active}) on its landing, the stage summary strip there`,
    got.framed && got.stage === exp.active && got.view === entryOf(exp.active) && got.stripSummary?.stage === exp.active, `${got.framed} ${got.stage} ${got.view} ${got.stripSummary?.stage}`);
}

if (on("shapes")) await guarded("shapes", async () => {
  section = "shapes";
  const demo = await newContext("shapes-fallback", { caseView: "fallback" });
  await signIn(demo.page, "demo.user", "case");
  const views = {};
  for (const s of SHAPES) {
    const ref = FOUND[s.id];
    if (!ref) { skip(`${s.core ? "core" : "extra"} shape ${s.id}`, `no deal in this book is ${s.what}`); continue; }
    const c = await caseOf(ref);
    views[ref] = c.view;
    if (s.id === "laterRound") {
      check(`laterRound ${ref}: the oracle reads Review DONE on both read paths, quoting the sanction of record the lifecycle verdict states (#${c.fan.standing}) (#301)`,
        c.fan.stages.review === "DONE" && c.cv.stages.review === "DONE" && c.fan.standing != null && c.fan.standing === c.cv.standing,
        JSON.stringify({ fan: c.fan.stages, cv: c.cv.stages, standing: [c.fan.standing, c.cv.standing] }));
    }
    // ---- the fallback path (the per-endpoint reads; the case view answers 404)
    await goStage(demo.page, c.fan.active, ref);
    await settleCase(demo.page, { strip: true });
    compareCase(`${s.id} ${ref} [fallback]`, await readCase(demo.page), c.fan, "fallback");
    if (s.id === "laterRound") await checkStandingS2d(demo.page, `${ref} [fallback]`, ref, c.fan.active, c.fan.standing);
  }
  await demo.context.close();

  // ---- the case-view path: one read per deal open, none of the fallback's reads
  const cv = await newContext("shapes-caseview", { caseView: USE_LIVE_VIEW ? "live" : "view", fixtures: views });
  await signIn(cv.page, "demo.user", "case");
  const opened = new Set(); // one deal can fill two shapes; a re-open in the same session is served from case-state's cache
  for (const s of SHAPES) {
    const ref = FOUND[s.id];
    if (!ref) continue;
    const c = await caseOf(ref);
    const reopen = opened.has(ref);
    opened.add(ref);
    // The stage's landing is a working screen now (the hubs are retired), and a landing page reads some of the same
    // endpoints for its OWN content (Deal Structuring the structure, the Decision Cockpit the commentary, the CAD
    // Checklist the release status). Read what the page itself issues in MODULE mode (no frame, no case state) first,
    // so only the frame's reads count against the case-view path: per URL, case-mode GETs beyond the page's own.
    const landing = entryOf(c.cv.active);
    const mMark = cv.log.length;
    await cv.page.goto(`${BASE}/?nav=modules`, { waitUntil: "domcontentloaded" });
    await goHash(cv.page, `#/${landing}/${ref}`, landing);
    await cv.page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {});
    const own = new Map();
    for (const u of cv.log.slice(mMark).filter((e) => e.method === "GET").map((e) => e.url)) own.set(u, (own.get(u) ?? 0) + 1);
    await cv.page.goto(`${BASE}/?nav=case`, { waitUntil: "domcontentloaded" });
    const mark = cv.log.length;
    await goStage(cv.page, c.cv.active, ref);
    await settleCase(cv.page, { strip: true });
    compareCase(`${s.id} ${ref} [case view${USE_LIVE_VIEW ? "" : " · fixture"}]`, await readCase(cv.page), c.cv, "view");
    const reqs = cv.log.slice(mark).filter((e) => e.method === "GET").map((e) => e.url);
    const caseReads = reqs.filter((u) => u.startsWith(`/decision/api/case/${encodeURIComponent(ref)}`) || u.startsWith(`/decision/api/case/${ref}`));
    const seen = new Map();
    const fallbackReads = reqs.filter((u) => {
      if (!(u.includes(ref) && FALLBACK_ONLY_READS.some((re) => re.test(u)))) return false;
      seen.set(u, (seen.get(u) ?? 0) + 1);
      return seen.get(u) > (own.get(u) ?? 0);   // beyond what the landing page reads for itself
    });
    check(reopen
      ? `${s.id} ${ref} [case view]: re-opened deal — at most one case-view read (cached), none of the fallback's per-endpoint reads`
      : `${s.id} ${ref} [case view]: ONE case-view read, none of the fallback's per-endpoint reads`,
      (reopen ? caseReads.length <= 1 : caseReads.length === 1) && fallbackReads.length === 0,
      `${caseReads.length} case read(s); fallback reads: ${fallbackReads.join(" | ").slice(0, 300)}`);
    if (s.id === "laterRound") await checkStandingS2d(cv.page, `${ref} [case view]`, ref, c.cv.active, c.cv.standing);
  }
  await cv.context.close();

  // ---- synthetic case views (shapes the book may not hold), on the case-view path
  const bases = { pre: FOUND.spreadDraft ?? FOUND.noEvidence, unrouted: FOUND.noEvidence ?? FOUND.spreadDraft, sanctioned: FOUND.sanctionedNoCad, released: FOUND.released ?? FOUND.monitoringAttention };
  const SYN = [];
  if (bases.unrouted) SYN.push({ id: "noFacility", base: bases.unrouted, make: (v) => synth.noFacility(v) });
  if (bases.pre) SYN.push({ id: "simulatedSpread", base: bases.pre, make: (v) => synth.simulated(v, 2) });
  if (bases.sanctioned) {
    SYN.push({ id: "cadChecklist", base: bases.sanctioned, make: (v) => synth.cad(v, { status: "IN_PROGRESS", resolved: 3, total: 8 }) });
    SYN.push({ id: "cadReadyToComplete", base: bases.sanctioned, make: (v) => synth.cad(v, { status: "CHECKLIST", resolved: 8, total: 8 }) });
    SYN.push({ id: "cadDeviationPending", base: bases.sanctioned, make: (v) => synth.cad(v, { status: "DEVIATION", resolved: 8, total: 8, deviations: 1 }) });
  }
  if (bases.released) {
    SYN.push({ id: "requiredAwaiting", base: bases.released, make: (v) => synth.release(v, { totalNodes: 3, releaseRequiredNodes: 3, awaitingRelease: 3, byStatus: { SANCTIONED: 3 } }) });
    SYN.push({ id: "draftDrawdown", base: bases.released, make: (v) => synth.drawdown(v, { status: "DRAFT", requestedBy: "credit.ops" }) });
    SYN.push({ id: "authorizedDrawdown", base: bases.released, make: (v) => synth.drawdown(v, { status: "AUTHORIZED", requestedBy: "credit.ops" }) });
  }
  if (SAMPLE) SYN.push({ id: "decisionNotStated", base: SAMPLE, make: (v) => synth.notStated(v, "decision", "decision read failed: HTTP 503 Service Unavailable (fixture)") });
  const synViews = {}, synExp = {};
  for (const x of SYN) {
    const c = await caseOf(x.base);
    // a synthetic shape is served under its base deal's ref, one context per shape
    synViews[x.id] = x.make(USE_LIVE_VIEW ? c.view : caseViewFrom(c.R, x.base));
    synExp[x.id] = expectCase(fromView(synViews[x.id]));
  }
  for (const x of SYN) {
    const sc = await newContext(`synth-${x.id}`, { caseView: "view", fixtures: { [x.base]: synViews[x.id] } });
    await signIn(sc.page, "demo.user", "case");
    const exp = synExp[x.id];
    await goStage(sc.page, exp.active, x.base);
    await settleCase(sc.page, { strip: true });
    compareCase(`synthetic ${x.id} (on ${x.base}) [case view · FIXTURE SYNTHETIC]`, await readCase(sc.page), exp, "view");
    await sc.context.close();
  }

  // ---- a failed read on the fallback path is NOT STATED, never "not routed"
  const failRef = FOUND.pendingSingle ?? FOUND.spreadDraft ?? SAMPLE;
  const fc = await newContext("decision-503", { caseView: "fallback", extraRoutes: [{
    re: new RegExp(`/decision/api/decisions/${failRef}(\\?|$)`),
    handler: (route) => route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ status: 503, message: "decision-service unavailable (fixture)" }) }),
  }] });
  await signIn(fc.page, "demo.user", "case");
  await goStage(fc.page, "review", failRef);
  await settleCase(fc.page, { strip: true });
  const f = await readCase(fc.page);
  check(`a failed decision read (${failRef}, 503) reads NOT STATED on every stage, the pill and the next action`,
    Object.values(f.segs).every((v) => v === "NOT_STATED") && f.pill === "NOT_STATED" && f.strip?.step === "notStated", JSON.stringify({ segs: f.segs, pill: f.pill, step: f.strip?.step }));
  check(`a failed decision read names its source in the frame (never "not routed")`,
    /the credit decision/.test(await fc.page.evaluate(() => document.querySelector(".case-frame")?.textContent ?? "")) && !/not routed yet/i.test(f.rowText.sanction ?? ""),
    (f.rowText.sanction ?? "").slice(0, 200));
  await fc.context.close();
});

/* ================================================================== persona × stage × stance */

const PERSONAS = ["rm.user", "analyst.user", "credit.officer", "credit.committee", "cad.maker", "credit.ops", "treasury.ops", "demo.user"];
const STANCE_SHAPES = ["spreadDraft", "ratingPending", "pendingSingle", "pendingCommittee", "referred", "declined", "sanctionedNoCad", "cadCompleted", "released", "monitoringAttention", "drawn"];
/**
 * Expected tab groups on a stage's screens (the hub's Overview tab is retired with the hub): one group per workbench
 * with a tab the viewer can open, in the stage's order; in each, the primary tabs then the rest (its "More"), the
 * stage's embeds closing their group; a group label only when two groups show.
 */
function expectedGroups(stage, flags, canOpen) {
  const groups = ST.stageGroups(stage, flags, canOpen);
  return groups.map((g) => ({ wb: g.workbench, label: groups.length > 1,
    tabs: [...g.tabs.filter((t) => t.primary), ...g.tabs.filter((t) => !t.primary)].map((t) => t.key) }));
}
const expectedTabs = (stage, flags, canOpen) => expectedGroups(stage, flags, canOpen).flatMap((g) => g.tabs);
function flagsOf(c) {
  const st = c.R.struct;
  const d = c.R.dec.ok ? c.R.dec.body : null;
  return {
    syndicated: st.ok ? up(st.body?.structure?.structureType ?? st.body?.structureType) === "SYNDICATION" : st.status === 404 ? false : null,
    committeeMode: d && typeof d.committeeMode === "boolean" ? d.committeeMode : null,
    coiRequired: d && typeof d.requireCoiAttestation === "boolean" ? d.requireCoiAttestation : null,
  };
}
const RECORD_ID = /#\d+/;

if (on("personas")) await guarded("personas", async () => {
  section = "personas";
  const draftBase = FOUND.released ?? FOUND.monitoringAttention;
  for (const actor of PERSONAS) {
    const pc = await newContext(`persona-${actor}`, { caseView: "fallback" });
    const page = pc.page;
    await signIn(page, actor, "modules");
    const modKeys = await sidebarKeys(page, ".sidebar");
    const roles = await page.evaluate(() => { try { return JSON.parse(sessionStorage.getItem("helix.roles") ?? "[]"); } catch { return []; } });
    const viewer = viewerOf(actor, roles, modKeys);
    // By case: the All-screens tree IS today's module tree
    await menuClick(page, '.nav-mode button:has-text("By case")');
    await page.waitForFunction(() => document.querySelector(".nav")?.getAttribute("data-nav-mode") === "case", null, { timeout: 10000 });
    const caseKeys = await sidebarKeys(page, "#nav-all-modules-tree");
    check(`${actor}: the All-screens tree equals the module sidebar (${modKeys.length} items)`, eq([...caseKeys].sort(), [...modKeys].sort()),
      `missing ${modKeys.filter((k) => !caseKeys.includes(k))} extra ${caseKeys.filter((k) => !modKeys.includes(k))}`);
    // docs/NAV-REDESIGN.md §2.1: with no case open the Case section offers the way to one (recent cases, Find a deal
    // → the pipeline) and NO stage links, which would each open a hub that only says "pick a deal".
    const sidebar = await page.evaluate(() => ({
      home: !!document.querySelector('.sidebar a.nav-item[data-view="home"]'), stages: [...document.querySelectorAll(".sidebar .nav-stage")].map((a) => a.getAttribute("data-view")),
      none: !!document.querySelector(".sidebar .nav-case-none"),
      find: document.querySelector(".sidebar .nav-case-none .nav-case-find")?.getAttribute("data-view-link") ?? null,
      all: !!document.querySelector(".sidebar .nav-all-modules"),
      view: document.querySelector(".content")?.getAttribute("data-view") ?? null,
      allOpen: document.querySelector(".sidebar .nav-all-modules")?.getAttribute("aria-expanded") ?? null,
      quickInGroup: !!document.querySelector(".sidebar .nav-group .nav-quick, .sidebar .nav-quick .nav-group"),
    }));
    // the way to a case follows the viewer's scope: the pipeline when the module sidebar holds it, else the case-wide
    // Deal file (its header carries the deal picker; the Request hub that once did is retired) — never a bounced link
    const wantFind = modKeys.includes("deals") ? "deals" : "workspace";
    check(`${actor}: with no case open the case sidebar is My Workspace + "No case open" (${wantFind === "deals" ? "Find a deal → the pipeline" : "Pick a deal → the Deal file's picker; the pipeline is outside its scope"}) + All screens, with no dead stage links`,
      sidebar.home && sidebar.none && sidebar.find === wantFind && sidebar.stages.length === 0 && sidebar.all && !sidebar.quickInGroup, JSON.stringify(sidebar));
    if (sidebar.view === "home") {
      check(`${actor}: on My Workspace, All screens starts collapsed (it is not the module tree with a case menu on top)`, sidebar.allOpen === "false", JSON.stringify(sidebar));
    }
    const inScope = (stage) => ST.stageDef(stage).tabs.some((t) => viewer.canOpen(t.key));

    // ---- each stage of the sample deal the persona can open, at its entry: the stage's tabs the persona can open,
    // grouped by workbench, in order (the stages it can open nothing in are checked on the stepper and below)
    const sc = await caseOf(SAMPLE);
    const flags = flagsOf(sc);
    let firstOpened = null;
    for (const st of ST.STAGES) {
      const entry = ST.stageEntry(st.key, viewer.canOpen, flags);
      if (!entry) continue;   // out of scope: no screen of the stage opens for this persona
      await goStage(page, st.key, SAMPLE, viewer.canOpen, flags);
      await settleCase(page, { strip: true });
      const got = await readCase(page);
      if (!firstOpened) {
        firstOpened = st.key;
        // ...and with a case open, the section is headed by that case and lists its five stages, each with a status,
        // each opening its entry for this persona (a stage with none is listed status-only, not as a link)
        const side = await page.evaluate(() => ({
          stages: [...document.querySelectorAll(".sidebar .nav-stage")].map((a) => a.getAttribute("data-stage")),
          to: [...document.querySelectorAll(".sidebar .nav-stage")].map((a) => (a.tagName === "A" ? a.getAttribute("data-view") : null)),
          head: document.querySelector(".sidebar .nav-case-head")?.getAttribute("title") ?? "",
          none: !!document.querySelector(".sidebar .nav-case-none"),
          close: !!document.querySelector(".sidebar .nav-case-close"),
        }));
        const wantTo = ST.STAGES.map((s) => ST.stageEntry(s.key, viewer.canOpen, flags) ?? null);
        check(`${actor}: with ${SAMPLE} open the case section is headed by it, can close it, and lists its 5 stages, each opening its landing for this persona (${wantTo.map((x) => x ?? "status only").join(", ")})`,
          eq(side.stages, ST.STAGE_KEYS) && eq(side.to, wantTo) && side.head.includes(SAMPLE) && !side.none && side.close, JSON.stringify(side));
        // the case-wide screens ride in the band, never as stage tabs
        const wantWide = ST.CASE_WIDE_LINKS.map((l) => l.key).filter((k) => viewer.canOpen(k));
        check(`${actor}: the case band carries the case-wide links ${wantWide.join(", ") || "(none)"} — Deal file, Workflow & SLA, Notings as this persona can open them`,
          eq(got.caseWide, wantWide), got.caseWide.join(", "));
      }
      check(`${actor} ${st.key}: opens at ${entry} (${entry === ST.stageLanding(st.key) ? "its landing" : "its first tab this persona can open"})`, got.view === entry && got.stage === st.key, `${got.view} [${got.stage}]`);
      const want = expectedGroups(st.key, flags, viewer.canOpen);
      check(`${actor} ${st.key}: tabs ${want.map((g) => `${g.wb}[${g.tabs.join(", ")}]`).join(" ")}${want.length > 1 ? " (each group named)" : ""}`,
        eq(got.groups, want) && eq(got.tabs, expectedTabs(st.key, flags, viewer.canOpen)), JSON.stringify(got.groups));
      check(`${actor} ${st.key}: in scope — the stage summary strip is shown`, !!got.stripSummary && got.stripSummary.stage === st.key && !got.stripSummary.withheld,
        JSON.stringify(got.stripSummary).slice(0, 300));
    }
    // the stage bar and the readiness rows are status-only for every out-of-scope stage; its segment is no link
    {
      const got = firstOpened ? await readCase(page) : null;
      const wantWithheld = ST.STAGES.filter((s) => !inScope(s.key)).map((s) => s.key);
      if (!got) skip(`${actor}: out-of-scope stages on the stage bar`, `no stage of ${SAMPLE} opens for ${actor}`);
      else {
        const segLeak = got.segWithheld.filter((k) => RECORD_ID.test(got.segTitles[k] ?? ""));
        const rowsWant = Object.keys(got.rows).filter((r) => !inScope({ request: "request", evidence: "evidence", sanction: "review", release: "release" }[r]));
        const rowLeak = got.rowWithheld.filter((r) => RECORD_ID.test(got.rowText[r] ?? ""));
        const linked = wantWithheld.filter((k) => got.segTo[k] != null);
        check(`${actor}: out-of-scope stages ${wantWithheld.join(", ") || "(none)"} are status-only on the stage bar (no link) and in readiness`,
          eq(got.segWithheld, wantWithheld) && eq(got.rowWithheld.sort(), rowsWant.sort()) && !segLeak.length && !rowLeak.length && !linked.length,
          JSON.stringify({ segs: got.segWithheld, rows: got.rowWithheld, segLeak, rowLeak, linked }));
      }
      // an out-of-scope ACTIVE stage: the case-wide Deal file frames it (a fresh load frames the active stage), and its
      // strip is the status only
      if (!inScope(sc.fan.active)) {
        await page.goto("about:blank");   // a fresh load: the Deal file frames the active stage
        await goHash(page, `#/workspace/${SAMPLE}`, "workspace");
        await settleCase(page, { strip: true });
        const w = await readCase(page);
        const sum = w.summary.filter((x) => x.stage === sc.fan.active);
        check(`${actor} ${sc.fan.active}: out of scope — status only (data-withheld, no record id) in the stage summary strip the Deal file frames`,
          w.stage === sc.fan.active && !!w.stripSummary?.withheld && !w.stripSummary.toggle && sum.length === 1 && sum[0].withheld && !RECORD_ID.test(sum[0].text),
          JSON.stringify({ stage: w.stage, strip: w.stripSummary, sum }).slice(0, 400));
      }
    }

    // ---- the stance matrix: the next action's stance for this persona on each shape (the active stage, at its entry
    // for this persona — or, when it opens nothing there, the Deal file, which frames the active stage)
    for (const id of STANCE_SHAPES) {
      const ref = FOUND[id];
      if (!ref) { skip(`${actor} stance on ${id}`, `no deal in this book is ${shapeOf(id).what}`); continue; }
      const c = await caseOf(ref);
      const want = stanceFor(c.fan.nba, viewer);
      const stage = stepStage(c.fan.nba.key, c.fan.active);
      await goStage(page, c.fan.active, ref, viewer.canOpen, flagsOf(c));
      await settleCase(page, { strip: true });
      const got = await readCase(page);
      check(`${actor} on ${id} ${ref}: ${c.fan.nba.key} → ${want}${inScope(stage) ? "" : " (stage out of scope: withheld)"}`,
        got.strip?.step === c.fan.nba.key && got.strip?.stance === want && got.card?.stance === want && got.strip.withheld === !inScope(stage) && got.card.withheld === !inScope(stage),
        JSON.stringify({ strip: got.strip && { step: got.strip.step, stance: got.strip.stance, withheld: got.strip.withheld }, card: got.card && { stance: got.card.stance, withheld: got.card.withheld } }));
      // the one control: an action link only for YOU, a view link for WAITING / UNKNOWN when the screen opens, none otherwise
      if (got.strip && !got.strip.withheld) {
        const ctl = got.strip.controlCls ?? "";
        // A case now opens ON the tab its next action targets (openCase / the stage entry), and the callout never
        // links to the screen it sits on: there, YOU reads "You are on the screen for this action" with no link.
        const onIt = /You are on the screen for this action/.test(got.strip.text ?? "");
        const okCtl = want === "YOU" ? (/navlink-action/.test(ctl) || (onIt && !got.strip.control)) : want === "WAITING" || want === "UNKNOWN" ? (!ctl || !/navlink-action/.test(ctl)) : !got.strip.control;
        check(`${actor} on ${id}: the strip's control matches the stance (${want})`, okCtl, `${got.strip.control} ${ctl}`);
      }
    }

    // ---- named stance cases
    if (actor === "treasury.ops") {
      const ref = FOUND.sanctionedNoCad;
      if (!ref) skip("YOU_SCOPE: treasury.ops on openCad", "no sanctioned deal without a CAD case in this book");
      else {
        await goStage(page, "release", ref, viewer.canOpen, flagsOf(await caseOf(ref)));
        await settleCase(page, { strip: true });
        const got = await readCase(page);
        check(`YOU_SCOPE: treasury.ops (CAD lane, by convention) on ${ref}: "Open the CAD case" — CAD · Documentation is outside its workspace scope`,
          got.strip?.step === "openCad" && got.strip?.stance === "YOU_SCOPE" && /your workspace scope does not include/.test(got.card?.text ?? "") && !got.strip.control,
          JSON.stringify(got.strip));
      }
    }
    if (actor === "credit.officer" && draftBase) {
      // A DRAFT drawdown (synthetic case view): credit.officer holds DISBURSEMENT_AUTHORIZE, and the owner default
      // (role-scope FALLBACK, nav-baseline deltas) put Disbursement · CPs in its scope — so the stance is YOU, not
      // YOU_SCOPE. The requester may not authorise it (SoD → WAITING) whatever their scope.
      const base = await caseOf(draftBase);
      for (const [who, wantStance] of [["credit.ops", modKeys.includes("disbursement") ? "YOU" : "YOU_SCOPE"], ["credit.officer", "WAITING"]]) {
        const v = synth.drawdown(USE_LIVE_VIEW ? base.view : caseViewFrom(base.R, draftBase), { status: "DRAFT", requestedBy: who });
        const exp = expectCase(fromView(v));
        const dc = await newContext(`draft-${who}`, { caseView: "view", fixtures: { [draftBase]: v } });
        await signIn(dc.page, "credit.officer", "case");
        await goStage(dc.page, "release", draftBase, viewer.canOpen, flagsOf(base));
        await settleCase(dc.page, { strip: true });
        const got = await readCase(dc.page);
        check(`credit.officer on a DRAFT drawdown requested by ${who} [synthetic case view]: authorizeDrawdown → ${wantStance}${wantStance === "YOU" ? " (Disbursement · CPs is in its scope by the owner default)" : wantStance === "WAITING" ? " (the requester may not authorise: SoD)" : ""}`,
          exp.nba.key === "authorizeDrawdown" && got.strip?.step === "authorizeDrawdown" && got.strip?.stance === wantStance && stanceFor(exp.nba, viewer) === wantStance,
          JSON.stringify({ oracle: stanceFor(exp.nba, viewer), strip: got.strip?.stance, step: got.strip?.step }));
        await dc.context.close();
      }
    }
    await pc.context.close();
  }
});

/* ================================================================== defaults, landing, deep link before sign-in */

const BASELINE = (() => { try { return JSON.parse(fs.readFileSync(path.join(FRONTEND, "e2e", "fixtures", "nav-baseline.json"), "utf8")); } catch { return null; } })();
const DEAL_LANE_ROLES = new Set(["RM", "RM_HEAD", "CREDIT_OFFICER", "CREDIT_COMMITTEE", "BOARD_COMMITTEE", "CRO", "CREDIT_OPS", "LEGAL", "ANALYST", "CAD_OPS", "LOAN_OPS", "TREASURY_OPS", "LIE", "COLLECTIONS_OPS", "COLLECTIONS_HEAD"]);

if (on("defaults")) await guarded("defaults", async () => {
  section = "defaults";
  const roleRows = list(await body("/config/api/masters/ACTOR_ROLE"));
  const rolesOf = (a) => (roleRows.find((r) => r.recordKey === a)?.payload?.roles ?? []).map(up);
  for (const actor of ["rm.user", "credit.officer", "cad.maker", "collections.ops", "demo.user", "portfolio.manager", "compliance.officer"]) {
    const roles = rolesOf(actor);
    const want = roles.some((r) => DEAL_LANE_ROLES.has(r)) ? "case" : "modules";
    const wantLanding = want === "case" ? "home" : BASELINE?.personas?.[actor]?.landing ?? null;
    const dc = await newContext(`default-${actor}`);
    await signIn(dc.page, actor, null);
    const got = { mode: await navModeOf(dc.page), landing: await dc.page.evaluate(() => document.querySelector(".content")?.getAttribute("data-view")),
      reset: await dc.page.locator('.nav-mode button:has-text("Reset to my role")').count() };
    check(`${actor} (${roles.join(", ") || "no roles"}) signs in ${want}${wantLanding ? `, landing ${wantLanding}` : ""}, no Reset (no explicit choice)`,
      got.mode === want && (!wantLanding || got.landing === wantLanding) && got.reset === 0, JSON.stringify(got));
    await dc.context.close();
  }
  // a deep link opened before sign-in is honoured in both modes
  for (const nav of ["case", "modules"]) {
    const dc = await newContext(`deeplink-${nav}`);
    await signIn(dc.page, "cad.maker", nav, { hash: `#/cad/${SAMPLE}` });
    await dc.page.waitForTimeout(1200);
    const got = await readCase(dc.page);
    check(`a deep link #/cad/${SAMPLE} opened before sign-in lands there in ${nav} mode (${nav === "case" ? "framed in Documentation & release" : "unframed"})`,
      got.view === "cad" && (nav === "case" ? got.framed && got.stage === "release" : !got.framed), JSON.stringify({ view: got.view, framed: got.framed, stage: got.stage }));
    await dc.context.close();
  }
});

/* ================================================================== per-actor storage, Reset, ?nav= */

const modesStored = (page) => page.evaluate(() => { try { return JSON.parse(localStorage.getItem("helix.nav.mode") ?? "{}"); } catch { return null; } });
async function logout(page) {
  await menuClick(page, ".topbar-actor button:has-text(\"Logout\")");
  await page.waitForSelector('button:has-text("Sign in")', { timeout: 20000 });
}

if (on("storage")) await guarded("storage", async () => {
  section = "storage";
  const sc = await newContext("storage");
  const page = sc.page;
  await signIn(page, "rm.user", null);
  check("rm.user starts in its role default (case)", (await navModeOf(page)) === "case", await navModeOf(page));
  await menuClick(page, '.nav-mode button:has-text("By module")');
  await page.waitForFunction(() => document.querySelector(".nav")?.getAttribute("data-nav-mode") === "modules", null, { timeout: 10000 });
  let st = await modesStored(page);
  check("rm.user's toggle is stored per actor (helix.nav.mode = {rm.user: modules}) and Reset appears",
    st?.["rm.user"] === "modules" && (await page.locator('.nav-mode button:has-text("Reset to my role")').count()) === 1, JSON.stringify(st));
  await logout(page);
  check("the choice survives rm.user's logout (not a session key)", (await modesStored(page))?.["rm.user"] === "modules", JSON.stringify(await modesStored(page)));
  await signIn(page, "credit.officer", null);
  check("rm.user's toggle does not apply to credit.officer (its role default: case)", (await navModeOf(page)) === "case", await navModeOf(page));
  await logout(page);
  await signIn(page, "rm.user", null);
  check("rm.user signs back in with its own stored choice (modules)", (await navModeOf(page)) === "modules", await navModeOf(page));
  await menuClick(page, '.nav-mode button:has-text("Reset to my role")');
  await page.waitForFunction(() => document.querySelector(".nav")?.getAttribute("data-nav-mode") === "case", null, { timeout: 10000 }).catch(() => {});
  st = await modesStored(page);
  check("Reset restores rm.user's role default (case), drops its stored choice and hides Reset",
    (await navModeOf(page)) === "case" && !("rm.user" in (st ?? {})) && (await page.locator('.nav-mode button:has-text("Reset to my role")').count()) === 0, JSON.stringify(st));
  // ?nav= while signed in: applies, is saved for the signed-in actor and is stripped
  await page.goto(`${BASE}/?nav=modules#/home`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => !!document.querySelector(".nav"), null, { timeout: 15000 });
  await page.waitForTimeout(600);
  st = await modesStored(page);
  const search = await page.evaluate(() => location.search);
  check("?nav=modules applies at once, is saved as rm.user's choice and is stripped from the URL",
    (await navModeOf(page)) === "modules" && st?.["rm.user"] === "modules" && !/nav=/.test(search), JSON.stringify({ mode: await navModeOf(page), st, search }));
  // ?nav= on the Login screen: held for the next actor who signs in (and only them)
  await logout(page);
  await page.goto(`${BASE}/?nav=modules`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector('button:has-text("Sign in")', { timeout: 20000 });
  const search2 = await page.evaluate(() => location.search);
  await page.selectOption("select", "credit.officer");
  await page.click('button:has-text("Sign in")');
  await page.waitForSelector(".topbar", { timeout: 25000 });
  st = await modesStored(page);
  check("?nav= opened on the Login screen is stripped and saved for the next actor who signs in (credit.officer)",
    !/nav=/.test(search2) && (await navModeOf(page)) === "modules" && st?.["credit.officer"] === "modules" && st?.["rm.user"] === "modules", JSON.stringify({ search2, st }));
  await sc.context.close();
});

/* ================================================================== every key as a deep link, in both modes */

if (on("links")) await guarded("links", async () => {
  section = "links";
  const dealCp = BY_REF.get(SAMPLE)?.counterpartyRef ?? null;
  const OTHER_CP = list(await body("/counterparty/api/counterparties")).map((c) => c.reference).find((r) => r && r !== dealCp) ?? null;
  const keys = REG.map((s) => s.key);
  const h1s = { modules: {}, case: {} };
  const sampleFlags = flagsOf(await caseOf(SAMPLE));
  /** A stage tab is current on its own screen — unless a stated flag hides it (a conditional tab, plan §3). */
  const tabShown = (key) => { const st = ST.stageOf(key); return !!st && ST.stageTabs(st, sampleFlags).some((t) => t.key === key); };
  for (const mode of ["modules", "case"]) {
    const lc = await newContext(`links-${mode}`);
    await signIn(lc.page, "demo.user", mode);
    for (const key of keys) {
      const hash = key === "notfound" ? `#/no-such-screen/${SAMPLE}` : `#/${key}/${SAMPLE}`;
      const view = key === "notfound" ? "notfound" : key;
      try {
        await lc.page.goto(`${BASE}/${hash}`, { waitUntil: "domcontentloaded" });
        await lc.page.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v, view, { timeout: 20000 });
        await lc.page.waitForFunction(() => !!document.querySelector(".content .page-header h1") || !!document.querySelector(".content .portal, .content h1"), null, { timeout: 15000 }).catch(() => {});
        await lc.page.waitForTimeout(350);
        const got = await readCase(lc.page);
        const cp = await lc.page.evaluate(() => { try { return sessionStorage.getItem("helix.cp") || null; } catch { return null; } });
        h1s[mode][key] = got.h1.join(" | ");
        const place = ST.journeyOf(key);
        const cpMatches = SCREEN[key]?.context !== "counterparty" || !cp || cp === dealCp;
        const wantFramed = key !== "notfound" && key !== "portal" && mode === "case" && ST.isStageKey(place) && cpMatches;
        const wantStage = ST.CASE_WIDE.has(key) ? null : ST.stageOf(key);
        const okFrame = wantFramed ? got.framed && (wantStage == null || got.stage === wantStage) && got.ref === SAMPLE : !got.framed;
        if (!okFrame || mode === "case") {
          check(`${mode} ${hash}: ${wantFramed ? `framed in ${wantStage ?? "a stage"}` : "unframed"}${wantFramed && SCREEN[key]?.nav !== false && !ST.CASE_WIDE.has(key) ? `, its tab current` : wantFramed && ST.CASE_WIDE.has(key) ? ", its case-wide link current" : ""}`,
            okFrame && (!wantFramed || (ST.CASE_WIDE.has(key) ? got.caseWideCurrent === key : !tabShown(key) || got.currentTab === key)),
            JSON.stringify({ framed: got.framed, stage: got.stage, ref: got.ref, current: got.currentTab, wide: got.caseWideCurrent, cp }));
        }
      } catch (e) {
        check(`${mode} ${hash}: opens`, false, String(e?.message ?? e).slice(0, 200));
      }
    }
    // the five retired stage hubs: #/stage-<x>/<ref> REDIRECTS to the stage's landing (replaceState: the redirect adds
    // no history entry), in both modes — framed in that stage in case mode only
    for (const st of ST.STAGES) {
      const landing = ST.stageLanding(st.key);
      const tab = st.tabs.find((t) => t.key === landing);
      try {
        const len0 = await lc.page.evaluate(() => history.length);
        await lc.page.goto(`${BASE}/#/stage-${st.key}/${SAMPLE}`, { waitUntil: "domcontentloaded" });
        await lc.page.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v, landing, { timeout: 20000 });
        await lc.page.waitForTimeout(350);
        const got = await readCase(lc.page);
        const len1 = await lc.page.evaluate(() => history.length);
        const hashOk = got.hash.startsWith(`#/${landing}${SCREEN[landing]?.context === "counterparty" ? "" : `/${SAMPLE}`}`) && !/stage-/.test(got.hash);
        check(`${mode} #/stage-${st.key}/<ref> (a retired hub) redirects to its landing ${landing}${mode === "case" ? `, framed in ${st.key}` : ", unframed"}, replacing the URL`,
          hashOk && len1 - len0 <= 1 && (mode === "case" ? got.framed && got.stage === st.key && got.ref === SAMPLE && (tab?.carry === "cp" || got.currentTab === landing) : !got.framed),
          JSON.stringify({ hash: got.hash, view: got.view, framed: got.framed, stage: got.stage, len0, len1 }));
      } catch (e) {
        check(`${mode} #/stage-${st.key}/<ref>: redirects`, false, String(e?.message ?? e).slice(0, 200));
      }
    }
    await lc.context.close();
  }
  const diff = keys.filter((k) => h1s.modules[k] !== h1s.case[k] || !h1s.case[k] && k !== "portal");
  check(`every key (${keys.length}; the retired hubs only redirect) as #/<key>/<ref> opens the same h1 in both modes`, diff.length === 0,
    diff.map((k) => `${k}: "${h1s.modules[k]}" vs "${h1s.case[k]}"`).join("; "));
  // the stage summary strip: collapsed by default (one line — the status and the readiness ticks, no tiles), expanded on
  // the toggle (the tiles, the record and "Derived from"); the choice is remembered for this viewer
  {
    const dc = await newContext("strip-default", { strip: null });
    await signIn(dc.page, "demo.user", "case");
    await goStage(dc.page, "release", SAMPLE);
    await settleCase(dc.page, { strip: true });
    const c0 = await readCase(dc.page);
    const rows0 = await dc.page.locator(".case-frame [data-stage-strip] .readiness-row").count();
    check("the stage summary strip is collapsed by default: one line with the status and the readiness ticks, a toggle, no tiles, no record",
      c0.stripSummary?.expanded === "false" && c0.stripSummary.toggle && c0.stripSummary.tiles === 0 && rows0 === 4 && !c0.derived, JSON.stringify({ strip: c0.stripSummary, rows0, derived: c0.derived }));
    await dc.page.click(".case-frame .stage-strip-toggle");
    await dc.page.waitForFunction(() => document.querySelector(".case-frame [data-stage-strip]")?.getAttribute("data-expanded") === "true", null, { timeout: 10000 }).catch(() => {});
    const c1 = await readCase(dc.page);
    const pref = await dc.page.evaluate(() => { try { return localStorage.getItem("helix.case.strip"); } catch { return null; } });
    check("...the toggle expands it to the stage's tiles, its full record and the \"Derived from\" line, and remembers the choice (helix.case.strip = open)",
      c1.stripSummary?.expanded === "true" && c1.stripSummary.tiles > 0 && !!c1.derived && pref === "open", JSON.stringify({ strip: c1.stripSummary, derived: !!c1.derived, pref }));
    await dc.page.click('.content [data-case-nav] [data-tab="docgen"]');
    // the screen key changes before a lazily loaded screen has rendered its header (a fresh Vite transforms the chunk
    // on first load), so wait for the header too, as goHash does
    await dc.page.waitForFunction(() => document.querySelector(".content")?.getAttribute("data-view") === "docgen"
      && !!document.querySelector(".content .page-header h1"), null, { timeout: 20000 }).catch(() => {});
    const c2 = await readCase(dc.page);
    check("...and it stays expanded on the stage's other screens (it is the frame's, not the page's), with the page's single h1",
      c2.view === "docgen" && c2.stripSummary?.expanded === "true" && c2.h1.length === 1, JSON.stringify({ view: c2.view, strip: c2.stripSummary, h1: c2.h1 }));
    await dc.context.close();
  }
  // legacy URLs keep their meaning
  for (const width of WIDTHS) {
    const lc = await newContext(`legacy-${width}`, { width });
    await signIn(lc.page, "demo.user", "case");
    // a retired hub URL (an old bookmark) still opens its stage — now at the landing, the readiness ticks in the strip —
    // and keeps its ?focus=row:<key>, which opens that one row
    const rowsOpen = () => lc.page.evaluate(() => Object.fromEntries([...document.querySelectorAll(".readiness-row")].map((r) => [r.dataset.row, !!r.querySelector("details[open]")])));
    const relLanding = ST.stageLanding("release"), reqLanding = ST.stageLanding("request");
    await goHash(lc.page, `#/stage-release/${SAMPLE}`, relLanding);
    await settleCase(lc.page, { strip: true });
    const open0 = await rowsOpen();
    await goHash(lc.page, `#/stage-release/${SAMPLE}?focus=row:sanction`, relLanding);
    await settleCase(lc.page, { strip: true });
    await lc.page.waitForTimeout(600);
    const open = await rowsOpen();
    // The readiness rows are ticks whose reasons open as a popover (docs/NAV-REDESIGN.md §2.6): none opens by itself;
    // ?focus=row:<key> opens exactly that one.
    check(`${width}px #/stage-release/<ref> (retired) opens ${relLanding} with no readiness popover open by itself; ?focus=row:sanction opens the Sanction row only`,
      Object.values(open0).length === 4 && Object.values(open0).every((v) => v === false) && open.sanction === true && open.release === false, JSON.stringify({ open0, open }));
    await goHash(lc.page, `#/stage-request/${SAMPLE}?focus=row:evidence`, reqLanding);
    await settleCase(lc.page, { strip: true });
    await lc.page.waitForTimeout(600);
    const open2 = await rowsOpen();
    check(`${width}px #/stage-request/<ref>?focus=row:evidence (retired) opens ${reqLanding} with the Financial verification row open`, open2.evidence === true && open2.request === false, JSON.stringify(open2));
    if (OTHER_CP) {
      await lc.page.goto(`${BASE}/#/limits?cp=${encodeURIComponent(OTHER_CP)}`, { waitUntil: "domcontentloaded" });
      await lc.page.waitForFunction(() => document.querySelector(".content")?.getAttribute("data-view") === "limits", null, { timeout: 20000 });
      await lc.page.waitForTimeout(1800);
      const c8 = await lc.page.evaluate(() => ({
        framed: !!document.querySelector(".content > .case-frame"),
        picker: !!document.querySelector(".content .cp-bar .deal-bar-picker"),
        mismatch: [...document.querySelectorAll(".content .cp-bar .notice")].some((n) => /Active deal/.test(n.textContent ?? "")),
      }));
      check(`${width}px #/limits?cp=<another counterparty> stays unframed with today's picker and the mismatch Notice`, !c8.framed && c8.picker && c8.mismatch, JSON.stringify(c8));
    } else skip(`${width}px #/limits?cp=<other>`, "the book has a single counterparty");
    // the frame fits the width (no horizontal page scroll) on a stage's landing (the strip expanded) and framed screens
    // of a one-workbench and a two-workbench stage
    for (const [key, view] of [[`${reqLanding}/${SAMPLE}`, reqLanding], [`cad/${SAMPLE}`, "cad"], [`risklab/${SAMPLE}`, "risklab"]]) {
      await goHash(lc.page, `#/${key}`, view);
      await settleCase(lc.page, { strip: true });
      const o = await lc.page.evaluate(() => { document.documentElement.style.overflowX = "visible"; document.body.style.overflowX = "visible";
        return { sw: document.documentElement.scrollWidth, iw: window.innerWidth, framed: !!document.querySelector(".content > .case-frame") }; });
      check(`${width}px #/${key}: framed and no horizontal page overflow`, o.framed && o.sw <= o.iw + 1, JSON.stringify(o));
    }
    await lc.context.close();
  }
});

/* ================================================================== Back / Forward and Switch deal */

if (on("history")) await guarded("history", async () => {
  section = "history";
  const hc = await newContext("history");
  const page = hc.page;
  await signIn(page, "demo.user", "case");
  // the release stage's landing (the CAD Checklist) → two of its tabs (one the Limits tree embed) → the Monitoring stage
  // on the stepper (its landing, Covenants), then back and forward again
  const relLanding = ST.stageLanding("release"), monLanding = ST.stageLanding("monitoring");
  await goStage(page, "release", SAMPLE);
  await settleCase(page, { strip: true });
  const click = async (sel, view) => {
    await page.click(sel);
    await page.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v, view, { timeout: 15000 });
  };
  await click('.content [data-case-nav] [data-tab="docgen"]', "docgen");
  await click('.content [data-case-nav] [data-tab="limits"]', "limits");
  await click('.case-frame .stage-seg[data-stage="monitoring"]', monLanding);
  const walk = [];
  const steps = [["back", "limits"], ["back", "docgen"], ["back", relLanding], ["forward", "docgen"], ["forward", "limits"], ["forward", monLanding]];
  for (const [fn, want] of steps) {
    await (fn === "back" ? page.goBack() : page.goForward());
    await page.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v, want, { timeout: 15000 }).catch(() => {});
    const g = await readCase(page);
    walk.push(`${fn}→${g.view}${g.framed ? `[${g.stage}]` : ""}`);
    if (g.view !== want || !g.framed) break;
  }
  check(`Back / Forward walk the tabs and stages (${relLanding} → docgen → limits → the Monitoring stage's ${monLanding} and back), framed throughout`,
    eq(walk, steps.map(([fn, v]) => `${fn}→${v}[${v === monLanding ? "monitoring" : "release"}]`)), walk.join(" "));
  // Switch deal replaces the URL (no new history entry) and the frame follows
  const other = FOUND.released && FOUND.released !== SAMPLE ? FOUND.released : APPS.find((a) => a.reference !== SAMPLE && sanctionedDec(DEC.get(a.reference)))?.reference;
  await goHash(page, `#/cad/${SAMPLE}`, "cad");
  await settleCase(page);
  const len0 = await page.evaluate(() => history.length);
  await page.click('.case-head button[aria-label="Switch deal"]');
  await page.click(".case-switch .entity-picker-trigger");
  await page.fill(".case-switch .entity-picker-search-input", other);
  await page.waitForTimeout(400);
  await page.keyboard.press("Enter");
  await page.waitForFunction((r) => document.querySelector(".content > .case-frame")?.getAttribute("data-ref") === r, other, { timeout: 15000 }).catch(() => {});
  await page.waitForTimeout(800);
  const after = await page.evaluate(() => ({ len: history.length, hash: location.hash, ref: document.querySelector(".content > .case-frame")?.getAttribute("data-ref"),
    status: document.querySelector(".case-switched")?.textContent ?? null, view: document.querySelector(".content")?.getAttribute("data-view") }));
  check(`Switch deal ${SAMPLE} → ${other} on CAD: the frame follows, the URL is replaced (no new history entry), no "Switched to" line (Switch deal was the cause)`,
    after.ref === other && after.hash.startsWith(`#/cad/${other}`) && after.len === len0 && after.view === "cad" && !after.status, JSON.stringify({ len0, ...after }));
  await hc.context.close();
});

/* ================================================================== open a case where its work is */

/**
 * docs/NAV-REDESIGN.md §2.3: in case mode a Deals row opens the case at its ACTIVE stage — this suite's oracle's, from
 * the same reads (the fallback path) — the jump REPLACING the history entry, so Back returns to the pipeline; with no
 * case open the sidebar's Recent list names the case, and it opens at its active stage too. Module mode keeps the
 * Deal Workspace. Read-only (rows and links only).
 */
if (on("opencase")) await guarded("opencase", async () => {
  section = "opencase";
  // a deal past Request, so the jump from the Request landing (where the shell lands first) to the active stage shows
  let target = null, exp = null, flags = null;
  for (const r of [FOUND.released, FOUND.monitoringAttention, FOUND.sanctionedNoCad, FOUND.pendingSingle, SAMPLE].filter(Boolean)) {
    const c = await caseOf(r);
    if (c.fan.active !== "request") { target = r; exp = c.fan; flags = flagsOf(c); break; }
  }
  if (!target) { skip("open a case at its active stage", "no deal in this book is past Request"); return; }
  const cpRef = APPS.find((a) => a.reference === target)?.counterpartyRef;
  /** Where openCase must land for a reader: the oracle's re-statement of the rule (case_oracle openTargetOf). */
  const landingFor = (canOpen) => openTargetOf(exp, {
    tabsOf: (stage) => ST.stageTabs(stage, flags).map((t) => t.key), landingOf: (stage) => ST.stageLanding(stage), canOpen,
  });
  let hub = landingFor(ALL);   // replaced by the persona's own below, once its scope is read
  const viewOf = (page) => page.evaluate(() => document.querySelector(".content")?.getAttribute("data-view") ?? null);
  const clickTargetRow = async (page) => {
    await goHash(page, `#/deals${cpRef ? `?filter=counterparty:${encodeURIComponent(cpRef)}` : ""}`, "deals");
    const row = page.locator(".content table tbody tr.rowlink", { hasText: target }).first();
    await row.waitFor({ timeout: 15000 }).catch(() => {});
    if (!(await row.count())) return false;
    await row.click();
    return true;
  };
  for (const mode of ["case", "modules"]) {
    const oc = await newContext(`opencase-${mode}`);
    const page = oc.page;
    await signIn(page, "rm.user", mode);
    // rm.user's scope, screen by screen (the All-screens tree states it per workbench item): openCase lands on the active
    // stage's tab the next action targets when rm.user can open it, else its landing / first openable tab, else the Deal file
    const rmKeys = await sidebarKeys(page, mode === "case" ? "#nav-all-modules-tree" : ".sidebar");
    hub = landingFor((k) => rmKeys.includes(k));
    await goHash(page, "#/home", "home");
    const len0 = await page.evaluate(() => history.length);
    if (!(await clickTargetRow(page))) { check(`${mode} mode: the Deal Pipeline lists ${target}`, false, `no row for ${target}`); await oc.context.close(); continue; }
    const want = mode === "case" ? hub : "workspace";
    await page.waitForFunction(({ v, r }) => document.querySelector(".content")?.getAttribute("data-view") === v && location.hash.startsWith(`#/${v}/${r}`),
      { v: want, r: target }, { timeout: 25000 }).catch(() => {});
    const got = await page.evaluate(() => ({ view: document.querySelector(".content")?.getAttribute("data-view"), hash: location.hash, len: history.length }));
    check(`${mode} mode: a Deal Pipeline row opens ${target} ${mode === "case" ? `at its active stage — ${exp.active}, the oracle's — on ${hub} (${hub === ST.stageLanding(exp.active) ? "its landing" : exp.nba.screen === hub ? "the tab its next action targets" : hub === "workspace" ? "the Deal file: no tab of the stage opens for rm.user" : "its first tab rm.user can open"})` : "in the Deal Workspace"}`,
      got.view === want && got.hash.startsWith(`#/${want}/${target}`), JSON.stringify(got));
    if (mode === "case") {
      // home → deals → the case: two entries; the Request landing the shell opened first was REPLACED, never stacked
      check("case mode: the jump to the active stage replaces the history entry (home → pipeline → case, nothing in between)",
        got.len === len0 + 2, JSON.stringify({ before: len0, after: got.len }));
      await page.goBack();
      await page.waitForFunction(() => document.querySelector(".content")?.getAttribute("data-view") === "deals", null, { timeout: 15000 }).catch(() => {});
      const back = await viewOf(page);
      check("case mode: Back from the case returns to the Deal Pipeline", back === "deals", String(back));
      // close the case (×) on a deal screen: My Workspace, no case open; the Recent list names the case and opens it at its stage
      await page.goForward();
      await page.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v, hub, { timeout: 15000 }).catch(() => {});
      await openScreensPanel(page).catch(() => {});
      await page.click(".sidebar .nav-case-close").catch(() => {});
      await page.waitForFunction(() => !!document.querySelector(".sidebar .nav-case-none"), null, { timeout: 15000 }).catch(() => {});
      const closed = await page.evaluate(() => ({
        view: document.querySelector(".content")?.getAttribute("data-view"),
        recent: [...document.querySelectorAll(".sidebar .nav-case-none a.nav-recent")].map((a) => a.getAttribute("data-recent")),
      }));
      check(`case mode: closing the case (×) on its stage returns to My Workspace with no case open, and Recent lists ${target}`,
        closed.view === "home" && closed.recent.includes(target), JSON.stringify(closed));
      if (closed.recent.includes(target)) {
        await openScreensPanel(page);
        await page.click(`.sidebar .nav-case-none a.nav-recent[data-recent="${target}"]`);
        await page.waitForFunction(({ v, r }) => document.querySelector(".content")?.getAttribute("data-view") === v && location.hash.startsWith(`#/${v}/${r}`),
          { v: hub, r: target }, { timeout: 25000 }).catch(() => {});
        const re = await page.evaluate(() => ({ view: document.querySelector(".content")?.getAttribute("data-view"), hash: location.hash }));
        check(`case mode: a Recent case opens ${target} at its active stage (${hub})`, re.view === hub && re.hash.startsWith(`#/${hub}/${target}`), JSON.stringify(re));
      }
    }
    await oc.context.close();
  }
});

/* ================================================================== framing never remounts the page */

if (on("remount")) await guarded("remount", async () => {
  section = "remount";
  const rc = await newContext("remount");
  const page = rc.page;
  await signIn(page, "demo.user", "case");
  const tag = () => page.evaluate(() => {
    const root = document.querySelector(".content .page-header")?.closest(".content > *");
    if (!root) return false;
    window.__caseProbe = root;
    root.setAttribute("data-case-probe", "1");
    return true;
  });
  const probe = () => page.evaluate(() => {
    const root = document.querySelector(".content .page-header")?.closest(".content > *");
    return { connected: !!window.__caseProbe?.isConnected, same: !!root && root === window.__caseProbe, framed: !!document.querySelector(".content > .case-frame") };
  });
  await goHash(page, `#/cad/${SAMPLE}`, "cad");
  await settleCase(page);
  await tag();
  await menuClick(page, '.nav-mode button:has-text("By module")');
  await page.waitForFunction(() => !document.querySelector(".content > .case-frame"), null, { timeout: 10000 }).catch(() => {});
  const p1 = await probe();
  await menuClick(page, '.nav-mode button:has-text("By case")');
  await page.waitForFunction(() => !!document.querySelector(".content > .case-frame"), null, { timeout: 10000 }).catch(() => {});
  const p2 = await probe();
  check("toggling the mode on #/cad/<ref> turns the frame off and on without remounting the page (the root probe survives)",
    !p1.framed && p1.connected && p1.same && p2.framed && p2.connected && p2.same, JSON.stringify({ p1, p2 }));
  await rc.context.close();
  // #/cad with no deal open: picking one in the page's own Deal picker frames it without remounting
  const nc = await newContext("remount-noref");
  await signIn(nc.page, "cad.maker", "case");
  await goHash(nc.page, "#/cad", "cad");
  await nc.page.waitForTimeout(1200);
  const before = await nc.page.evaluate(() => ({ framed: !!document.querySelector(".content > .case-frame"), ref: sessionStorage.getItem("helix.ref") }));
  const picker = nc.page.locator(".content .deal-bar .entity-picker-trigger").first();
  if (before.framed || before.ref || !(await picker.count())) {
    check("#/cad with no deal open renders bare with its own Deal picker", false, JSON.stringify({ ...before, picker: await picker.count() }));
  } else {
    const p = nc.page;
    await p.evaluate(() => { const root = document.querySelector(".content .page-header")?.closest(".content > *"); window.__caseProbe = root; });
    await picker.click();
    await p.fill(".content .deal-bar .entity-picker-search-input", SAMPLE);
    await p.waitForTimeout(400);
    await p.keyboard.press("Enter");
    await p.waitForFunction(() => !!document.querySelector(".content > .case-frame"), null, { timeout: 15000 }).catch(() => {});
    const after = await p.evaluate(() => {
      const root = document.querySelector(".content .page-header")?.closest(".content > *");
      return { framed: !!document.querySelector(".content > .case-frame"), ref: document.querySelector(".content > .case-frame")?.getAttribute("data-ref"),
        connected: !!window.__caseProbe?.isConnected, same: root === window.__caseProbe, pickers: document.querySelectorAll(".content .deal-bar-picker").length };
    });
    check(`#/cad with no deal open: picking ${SAMPLE} frames the page in place (the root probe survives; the only picker left is behind Switch deal)`,
      after.framed && after.ref === SAMPLE && after.connected && after.same && after.pickers === 0, JSON.stringify(after));
  }
  await nc.context.close();
});

/* ================================================================== GET count */

/** "GET /decision/api/decisions/{ref}" with the deal ref, ids and query values normalised. */
function endpoint(u, ref) {
  const [p, q = ""] = u.split("?");
  const norm = p.split(encodeURIComponent(ref)).join("{ref}").split(ref).join("{ref}").replace(/\/\d+(?=\/|$)/g, "/{id}");
  const keys = [...new URLSearchParams(q).keys()].sort().join("&");
  return `${norm}${keys ? `?${keys}` : ""}`;
}
/** The case-state endpoints (plan §5.2) and the case view. */
const CASE_STATE = [/^\/decision\/api\/decisions\/\{ref\}$/, /^\/risk\/api\/risk\/\{ref\}$/, /^\/risk\/api\/rating-review\/validity\?reference$/,
  /^\/workflow\/api\/tasks\/subject\?ref$/, /^\/origination\/api\/applications\/\{ref\}\/(envelope|structure|documents|analysis)$/,
  /^\/decision\/api\/decisions\/\{ref\}\/credit-proposal\/versions$/, /^\/decision\/api\/commentary\/applications\/\{ref\}$/, /^\/risk\/api\/risk\/\{ref\}\/pricing\/exception$/,
  /^\/workflow\/api\/workflow\/instances\/\{ref\}\/approval-gates\//, /^\/risk\/api\/risk\/\{ref\}\/scoring-approval$/, /^\/decision\/api\/cad\/cases$/,
  /^\/decision\/api\/cad\/cases\/\{id\}$/, /^\/limits\/api\/limits\/by-application\/\{ref\}\/release-status$/, /^\/decision\/api\/disbursement\/\{ref\}$/,
  /^\/decision\/api\/perfection\/cases\?subjectRef$/, /^\/decision\/api\/cps\/gate\/\{ref\}\//, /^\/decision\/api\/decisions\/\{ref\}\/covenants$/,
  /^\/decision\/api\/covenants\/tracking\/\{ref\}$/, /^\/decision\/api\/mer\/\{ref\}$/, /^\/decision\/api\/collections\?reference$/, /^\/risk\/api\/rating-review\?reference$/,
  /^\/decision\/api\/case\/\{ref\}$/,
  // #301: origination's lifecycle verdict (the fallback reads it only for a sanctioned status over a non-sanction latest row)
  /^\/origination\/api\/applications\/\{ref\}\/lifecycle$/];
const isCaseState = (e) => CASE_STATE.some((re) => re.test(e));
const tally = (log, from, to, ref) => {
  const m = {};
  for (const e of log.slice(from, to)) if (e.method === "GET") { const k = endpoint(e.url, ref); m[k] = (m[k] ?? 0) + 1; }
  return m;
};

if (on("getcount")) await guarded("getcount", async () => {
  section = "getcount";
  const SEQ = ["cad", "docgen", "limits", "disbursement", "docversions"];   // 4 tab changes inside Documentation & release
  const run = async (mode, caseView) => {
    // the shipped strip default (collapsed): the GET count is what a reader who never expands it causes
    const gc = await newContext(`getcount-${mode}-${caseView}`, { caseView, fixtures: { [SAMPLE]: (await caseOf(SAMPLE)).view }, strip: null });
    const page = gc.page;
    await signIn(page, "demo.user", mode);
    await goHash(page, "#/home", "home");
    await page.waitForLoadState("networkidle", { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(800);
    const from = gc.log.length;
    for (let i = 0; i < SEQ.length; i++) {
      const key = SEQ[i];
      if (mode === "case" && i > 0) {
        // a secondary tab sits under ITS group's More (one per workbench group)
        if (await page.locator(`.content .stage-more [data-tab="${key}"]`).count()) await page.click(`.content .stage-more:has([data-tab="${key}"]) > summary`);
        await page.click(`.content [data-case-nav] [data-tab="${key}"]`);
        await page.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v, key, { timeout: 15000 });
      } else {
        await goHash(page, i === 0 ? `#/${key}/${SAMPLE}` : `#/${key}`, key);
      }
      await page.waitForLoadState("networkidle", { timeout: 8000 }).catch(() => {});
      await page.waitForTimeout(1200);
    }
    const to = gc.log.length;
    return { gc, page, counts: tally(gc.log, from, to, SAMPLE), from, to };
  };
  const mod = await run("modules", "fallback");
  await mod.gc.context.close();
  for (const caseView of ["fallback", USE_LIVE_VIEW ? "live" : "view"]) {
    const cs = await run("case", caseView);
    const caseEps = [...new Set([...Object.keys(cs.counts), ...Object.keys(mod.counts)])].filter(isCaseState).sort();
    const over = caseEps.map((e) => ({ e, c: cs.counts[e] ?? 0, m: mod.counts[e] ?? 0 })).filter((x) => x.c - x.m > 1);
    const pathName = caseView === "fallback" ? "fallback (per-endpoint reads)" : "case view";
    console.log(`  [${pathName}] case-state GETs over the sequence (case / modules): ${caseEps.map((e) => `${e.replace(/^\/\w+\/api\//, "")} ${cs.counts[e] ?? 0}/${mod.counts[e] ?? 0}`).join(" · ")}`);
    check(`[${pathName}] across ${SEQ.length - 1} tab changes, case GETs − module GETs ≤ 1 per case-state endpoint`, over.length === 0,
      over.map((x) => `${x.e}: case ${x.c} vs modules ${x.m}`).join("; "));
    if (caseView === "fallback") {
      const structure = cs.counts["/origination/api/applications/{ref}/structure"] ?? 0;
      check("[fallback] the case state really read (the structure read is case-only: once in case mode, never in module mode)",
        structure === 1 && !(mod.counts["/origination/api/applications/{ref}/structure"]), `case ${structure}, modules ${mod.counts["/origination/api/applications/{ref}/structure"] ?? 0}`);
    } else {
      check("[case view] ONE case-view read over the whole tab sequence", (cs.counts["/decision/api/case/{ref}"] ?? 0) === 1, JSON.stringify(cs.counts["/decision/api/case/{ref}"]));
    }
    // a focus re-read is one burst (after ≥ 15 s), then throttled
    const lastCaseRead = () => Math.max(0, ...cs.gc.log.filter((e) => e.method === "GET" && isCaseState(endpoint(e.url, SAMPLE))).map((e) => e.at));
    const wait = 15600 - (Date.now() - lastCaseRead());
    if (wait > 0) await cs.page.waitForTimeout(wait);
    const b0 = cs.gc.log.length;
    await cs.page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await cs.page.waitForLoadState("networkidle", { timeout: 8000 }).catch(() => {});
    await cs.page.waitForTimeout(2500);
    const burst = tally(cs.gc.log, b0, cs.gc.log.length, SAMPLE);
    const burstCase = Object.entries(burst).filter(([e]) => isCaseState(e));
    check(`[${pathName}] a window-focus re-read after 15 s is ONE burst (≤ 1 GET per case-state endpoint, at least one)`,
      burstCase.length > 0 && burstCase.every(([, n]) => n <= 1), JSON.stringify(Object.fromEntries(burstCase)));
    const t0 = cs.gc.log.length;
    await cs.page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await cs.page.waitForTimeout(2000);
    const again = Object.entries(tally(cs.gc.log, t0, cs.gc.log.length, SAMPLE)).filter(([e]) => isCaseState(e));
    check(`[${pathName}] a second focus within 15 s re-reads nothing (throttled)`, again.length === 0, JSON.stringify(Object.fromEntries(again)));
    await cs.gc.context.close();
  }
});

/* ================================================================== zero writes, then the report */

async function finish() {
  section = "writes";
  const writes = ALL_REQUESTS.filter((e) => !["GET", "HEAD", "OPTIONS"].includes(e.method) && !SIGN_IN.test(e.url) && !SIGN_OUT.test(e.url));
  const named = writes.filter((e) => READ_POSTS.some((r) => r.re.test(e.url)));
  const bad = writes.filter((e) => !named.includes(e));
  check(`zero non-GET requests from the browser across the run (${ALL_REQUESTS.filter((e) => SIGN_IN.test(e.url)).length} sign-in POSTs excepted${named.length ? `; ${named.length} named page read-POST(s): ${[...new Set(named.map((e) => e.url.split("?")[0]))].join(", ")}` : ""})`,
    bad.length === 0, bad.map((e) => `${e.method} ${e.url} (${e.ctx})`).join(" | "));
  await browser.close().catch(() => {});
  const count = (s) => results.filter((r) => r.status === s).length;
  const summary = { base: BASE, gateway: GW, sample: SAMPLE, caseView: USE_LIVE_VIEW ? "live" : "fixture", widths: WIDTHS, shapes: FOUND, corePresent,
    pass: count("PASS"), fail: count("FAIL"), skip: count("SKIP"), notes: NOTES, failed: results.filter((r) => r.status === "FAIL").map((r) => `[${r.section}] ${r.name}`) };
  fs.writeFileSync(REPORT, JSON.stringify({ summary, results }, null, 2) + "\n");
  console.log(`\n${"=".repeat(72)}\n  case_nav: ${summary.pass} passed, ${summary.fail} failed, ${summary.skip} skipped · core shapes ${corePresent}/14 · case view ${summary.caseView}${NOTES.map((n) => `\n  NOTE ${n}`).join("")}\n  report: ${REPORT}\n${"=".repeat(72)}`);
  process.exit(summary.fail ? 1 : 0);
}
await finish();
