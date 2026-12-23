#!/usr/bin/env node
/**
 * Theme O week 4: the CSS conversion to logical properties computes EXACTLY as before under left to right, and mirrors
 * under right to left (docs/ARABIC-RTL.md, UI-CONTRACT §10A).
 *
 * Needs the live stack (:8080) and Vite (:5173).
 *
 *   node frontend/e2e/rtl_ltr_parity.mjs --capture   writes frontend/e2e/fixtures/rtl-ltr-parity.json (run at the cut's
 *                                                    CSS, BEFORE the first sheet edit)
 *   node frontend/e2e/rtl_ltr_parity.mjs             compares against it
 *
 * The converted selectors are the ones the cut's sheets declared physically (the styles.css baseline plus the physical
 * sides of config-value-editor.css and pages/hub-*.css), pinned in the fixture. On a fixed list of screens (not the Deal
 * Workspace, Pricing Lab, Counterparties, Structuring or Master Data) under LTR, the set of distinct computed physical
 * property tuples of every element each selector matches must equal the fixture's. A selector matching nothing is
 * REPORTED by name (not a failure). Under RTL (the person's preference set to ar, restored in the finally) each matched
 * selector's LTR tuples must reappear mirrored (left ↔ right).
 *
 * `text-align` / `float` compute `start` / `end` / `inline-start` once written logically: they are read as the side they
 * resolve to under the page's direction, so the LTR comparison is of the side, not of the keyword.
 */
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { BASE, gw, launch, login } from "./e2e_common.mjs";
import { reporter } from "./stackfree_common.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FIXTURE = path.join(HERE, "fixtures", "rtl-ltr-parity.json");
const R = reporter("rtl_ltr_parity");
const ACTOR = "demo.user";
const CAPTURE = process.argv.includes("--capture");

const PROPS = ["margin-left", "margin-right", "padding-left", "padding-right", "border-left-width", "border-left-style",
  "border-left-color", "border-right-width", "border-right-style", "border-right-color", "left", "right", "text-align",
  "float", "border-top-left-radius", "border-top-right-radius", "border-bottom-left-radius", "border-bottom-right-radius",
  "mask-image", "-webkit-mask-image", "background-image", "background-position"];
const MIRROR = { "margin-left": "margin-right", "padding-left": "padding-right", "border-left-width": "border-right-width",
  "border-left-style": "border-right-style", "border-left-color": "border-right-color", left: "right",
  "border-top-left-radius": "border-top-right-radius", "border-bottom-left-radius": "border-bottom-right-radius" };
for (const [a, b] of Object.entries({ ...MIRROR })) MIRROR[b] = a;

/** The deal-free and deal screens read here (none of the five a parallel lane restyles). */
const SCREENS = ["home", "copilot", "notings", "ipnotes", "scf", "srm", "coi", "tatreports", "exceptions", "doccompare",
  "docgen", "monitoringartifacts", "globalcashflow", "companyrating", "reportbuilder", "workflowtracker", "decisionmemory",
  "approvalrules", "llmconfig", "customer360", "monitoring", "rulepacks", "casework", "exposures", "mis", "governance",
  "audit", "notifications", "dataprotection", "covenants", "disbursement", "docversions", "creditproposal", "commentary",
  "committee", "cockpit", "assessment", "risklab", "spreading", "portal"];

/** The cut's physically-declared selectors (read once from the sheets at capture time, then pinned in the fixture). */
async function cutSelectors() {
  const src = fs.readFileSync(path.join(HERE, "..", "scripts", "rtl-css-check.mjs"), "utf8")
    .replace(/^const args = process\.argv\.slice\(2\);[\s\S]*$/m, "");
  const tmp = path.join(HERE, ".rtl-css-check.module.mjs");
  fs.writeFileSync(tmp, src);
  try {
    const { physical } = await import(tmp);
    const out = new Set();
    for (const f of ["styles.css", "config-value-editor.css", "pages/hub-layout.css", "pages/hub-post.css", "pages/hub-pre.css"]) {
      for (const d of physical(fs.readFileSync(path.join(HERE, "..", "src", f), "utf8"))) {
        if (/rtl-ok:/.test(d.comment ?? "")) continue;
        for (const s of d.selector.split(",")) out.add(s.trim());
      }
    }
    return [...out].sort();
  } finally { fs.rmSync(tmp, { force: true }); }
}

/** The page-side measurement, one source for both sweeps (section B runs it twice inside one evaluate). */
const MEASURE_SRC = `
    const dir = getComputedStyle(document.documentElement).direction;
    const side = (v) => (v === "start" || v === "inline-start" ? (dir === "rtl" ? "right" : "left")
      : v === "end" || v === "inline-end" ? (dir === "rtl" ? "left" : "right") : v);
    const out = {};
    for (const sel of selectors) {
      const m = sel.match(/^(.*?)(::?(before|after))$/);
      const base = m ? m[1] : sel, pseudo = m ? \`::\${m[3]}\` : null;
      let els = [];
      try { els = [...document.querySelectorAll(base)]; } catch { continue; }
      const set = asList ? [] : new Set();
      for (const el of els) {
        const cs = getComputedStyle(el, pseudo);
        const t = {};
        for (const p of PROPS) t[p] = p === "text-align" || p === "float" ? side(cs.getPropertyValue(p)) : cs.getPropertyValue(p);
        // ui-contract-allow no-raw-json: a comparison key held in memory
        if (asList) set.push(JSON.stringify(t)); else set.add(JSON.stringify(t));
      }
      if (asList ? set.length : set.size) out[sel] = asList ? set : [...set].sort();
    }
    return out;
`;

async function measure(page, selectors) {
  return page.evaluate(({ selectors, PROPS, src }) => new Function("selectors", "PROPS", "asList", src)(selectors, PROPS, false),
    { selectors, PROPS, src: MEASURE_SRC });
}

async function sweep(page, selectors, ref) {
  const all = {};
  for (const key of SCREENS) {
    await page.goto(`${BASE}/#/${key}${ref ? `/${ref}` : ""}`, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(2200);
    const got = await measure(page, selectors);
    for (const [s, ts] of Object.entries(got)) all[s] = [...new Set([...(all[s] ?? []), ...ts])].sort();
  }
  return all;
}

/** A horizontal gradient / position list flipped left ↔ right (to right ↔ to left, at 0 ↔ at 100%, 0% ↔ 100%). */
function flipImage(v) {
  return String(v).replace(/to (right|left)/g, (_, d) => `to ${d === "right" ? "left" : "right"}`)
    .replace(/at (0px|100%) /g, (_, x) => `at ${x === "0px" ? "100%" : "0px"} `);
}
function flipPosition(v) {
  return String(v).split(",").map((p) => p.trim().replace(/^(0%|100%)/, (x) => (x === "0%" ? "100%" : "0%"))).join(", ");
}
function mirrored(json) {
  const t = JSON.parse(json);
  const m = {};
  for (const [k, v] of Object.entries(t)) {
    m[MIRROR[k] ?? k] = k === "text-align" || k === "float" ? (v === "left" ? "right" : v === "right" ? "left" : v)
      : k === "background-image" || k === "mask-image" || k === "-webkit-mask-image" ? flipImage(v)
      : k === "background-position" && /to (left|right)|at (0px|100%) /.test(t["background-image"] ?? "") ? flipPosition(v) : v;
  }
  // ui-contract-allow no-raw-json: a comparison key held in memory
  return JSON.stringify(Object.fromEntries(PROPS.map((p) => [p, m[p]])));
}

/** Section B: per screen, the app's own right-to-left page measured as it is, then the SAME DOM with dir flipped to
 *  ltr (same elements, same translated text widths), so the mirror is compared exactly, element set for element set. */
async function sweepPairs(page, selectors, ref) {
  const pairs = [];
  for (const key of SCREENS) {
    await page.goto(`${BASE}/#/${key}${ref ? `/${ref}` : ""}`, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(2200);
    // Both directions inside ONE synchronous evaluate: getComputedStyle forces style and layout at once, so no data
    // can render between the two readings (a list still loading would otherwise differ, not the CSS).
    const { rtl, ltr } = await page.evaluate(({ selectors, PROPS, src }) => {
      // asList: one entry per element in document order, so element i under rtl is paired with element i under ltr.
      const measureIn = new Function("selectors", "PROPS", "asList", src);
      const r = measureIn(selectors, PROPS, true);
      document.documentElement.setAttribute("dir", "ltr");
      const l = measureIn(selectors, PROPS, true);
      document.documentElement.setAttribute("dir", "rtl");
      return { rtl: r, ltr: l };
    }, { selectors, PROPS, src: MEASURE_SRC });
    pairs.push({ key, rtl, ltr });
  }
  return pairs;
}

const { browser, page } = await launch({ width: 1440, height: 900 });
try {
  await login(page, ACTOR);
  if (CAPTURE) {
    const selectors = await cutSelectors();
    const deals = await gw("GET", "/origination/api/applications", undefined, ACTOR);
    const ref = (Array.isArray(deals.data) ? deals.data : []).map((d) => d.reference).filter(Boolean).sort()[0] ?? null;
    const ltr = await sweep(page, selectors, ref);
    fs.mkdirSync(path.dirname(FIXTURE), { recursive: true });
    fs.writeFileSync(FIXTURE, JSON.stringify({
      _about: "Captured at the week-4 cut's CSS, before the logical-property conversion (frontend/e2e/rtl_ltr_parity.mjs"
        + " --capture): per converted selector, the distinct computed physical-property tuples of the elements it matches on"
        + " the listed screens under left to right. text-align / float are recorded as the side they resolve to.",
      deal: ref, screens: SCREENS, selectors, ltr,
    }, null, 1) + "\n");
    console.log(`captured ${Object.keys(ltr).length} of ${selectors.length} selectors on ${SCREENS.length} screens → ${FIXTURE}`);
    process.exit(0);
  }
  const fx = JSON.parse(fs.readFileSync(FIXTURE, "utf8"));
  // The fixture was captured on the cut's database: its deal screens read THAT deal. On a stack that does not hold it
  // the comparison would fail for the data, not the CSS, so the suite says it did not run (exit 2) instead.
  let dealHeld = false;
  try { const g = await gw("GET", `/origination/api/applications/${fx.deal}`, undefined, ACTOR); dealHeld = g?.status === 200 && g?.data?.reference === fx.deal; } catch { dealHeld = false; }
  if (!dealHeld) {
    console.log(`NOT RUN: the fixture's deal ${fx.deal} is not on this stack; rtl_ltr_parity is a proof against the`
      + " database it was captured on (re-capture with --capture at a cut to use another).");
    await browser.close();
    process.exit(2);
  }
  // The mirror check must be able to fail: an asymmetric reading from the fixture is not its own mirror.
  const asym = Object.values(fx.ltr).flat().find((t) => { const o = JSON.parse(t); return o["margin-left"] !== o["margin-right"]
    || o["border-left-width"] !== o["border-right-width"] || o["padding-left"] !== o["padding-right"]; });
  R.check("the mirror check can fail: an asymmetric left-to-right reading is not its own mirror",
    !!asym && mirrored(asym) !== mirrored(mirrored(asym)), asym ? "" : "no asymmetric reading in the fixture");
  R.section("A. left to right: every converted selector computes as at the cut");
  const ltr = await sweep(page, fx.selectors, fx.deal);
  const unmatched = fx.selectors.filter((s) => !fx.ltr[s]);
  console.log(`  REPORT  ${unmatched.length} converted selector(s) match nothing on these screens: ${unmatched.join(" | ")}`);
  let same = 0;
  for (const s of Object.keys(fx.ltr)) {
    const want = fx.ltr[s], got = ltr[s] ?? [];
    // ui-contract-allow no-raw-json: a comparison held in memory
    const ok = JSON.stringify(want) === JSON.stringify(got);
    if (ok) same++;
    else R.check(`LTR ${s} computes as at the cut`, false, `cut ${want.length} tuple(s) ${want[0] ?? ""} / now ${got.length} ${got[0] ?? ""}`);
  }
  R.check(`${same} of ${Object.keys(fx.ltr).length} matched selectors compute byte-identically under LTR`, same === Object.keys(fx.ltr).length);

  R.section("B. right to left: the same selectors mirror");
  await gw("PUT", "/config/api/preferences/me", { language: "ar" }, ACTOR);
  try {
    // A fresh context: the first one is signed in already (its session would skip the sign-in page).
    const ctxR = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const pageR = await ctxR.newPage();
    await login(pageR, ACTOR);
    await pageR.waitForFunction(() => document.documentElement.getAttribute("dir") === "rtl", null, { timeout: 20000 });
    const pairs = await sweepPairs(pageR, Object.keys(fx.ltr), fx.deal);
    await ctxR.close();
    const bad = new Map(), seen = new Set();
    for (const { key, rtl, ltr: l } of pairs) for (const s of Object.keys(fx.ltr)) {
      if (!l[s] || !rtl[s]) continue;
      seen.add(s);
      // Layout rounds to 1/64 px and the rounding follows the inline direction (an auto margin of 11.7812px under ltr
      // is 11.7656px under rtl), so a length matches within half a pixel; every other value must be equal. The pairing
      // is ONE-TO-ONE: element i's ltr reading, mirrored, against the same element's rtl reading.
      const near = (w, g) => PROPS.every((p) => w[p] === g[p] || (/^-?[0-9.]+px$/.test(w[p] ?? "")
        && /^-?[0-9.]+px$/.test(g[p] ?? "") && Math.abs(parseFloat(w[p]) - parseFloat(g[p])) < 0.5));
      if (l[s].length !== rtl[s].length) { if (!bad.has(s)) bad.set(s, `${key}: ${l[s].length} element(s) under ltr, ${rtl[s].length} under rtl`); continue; }
      const missing = [];
      l[s].forEach((lt, i) => { if (!near(JSON.parse(mirrored(lt)), JSON.parse(rtl[s][i]))) missing.push([mirrored(lt), rtl[s][i]]); });
      if (missing.length && !bad.has(s)) {
        const w = JSON.parse(missing[0][0]), g = JSON.parse(missing[0][1]);
        bad.set(s, `${key}: ${PROPS.filter((p) => w[p] !== g[p]).map((p) => `${p} want ${w[p]} got ${g[p]}`).join("; ")}`);
      }
    }
    for (const [s, why] of bad) R.check(`RTL ${s} is the LTR mirrored`, false, why);
    R.check(`${seen.size - bad.size} of ${seen.size} sampled selectors mirror left ↔ right under RTL (same page, dir flipped)`,
      seen.size > 0 && bad.size === 0);
  } finally {
    await gw("PUT", "/config/api/preferences/me", { language: "en" }, ACTOR);
  }
} finally {
  await browser.close();
}
process.exit(R.done(2) ? 0 : 1);
