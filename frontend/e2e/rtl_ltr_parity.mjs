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

async function measure(page, selectors) {
  return page.evaluate(({ selectors, PROPS }) => {
    const dir = getComputedStyle(document.documentElement).direction;
    const side = (v) => (v === "start" || v === "inline-start" ? (dir === "rtl" ? "right" : "left")
      : v === "end" || v === "inline-end" ? (dir === "rtl" ? "left" : "right") : v);
    const out = {};
    for (const sel of selectors) {
      const m = sel.match(/^(.*?)(::?(before|after))$/);
      const base = m ? m[1] : sel, pseudo = m ? `::${m[3]}` : null;
      let els = [];
      try { els = [...document.querySelectorAll(base)]; } catch { continue; }
      const set = new Set();
      for (const el of els) {
        const cs = getComputedStyle(el, pseudo);
        const t = {};
        for (const p of PROPS) t[p] = p === "text-align" || p === "float" ? side(cs.getPropertyValue(p)) : cs.getPropertyValue(p);
        // ui-contract-allow no-raw-json: a comparison key held in memory
        set.add(JSON.stringify(t));
      }
      if (set.size) out[sel] = [...set].sort();
    }
    return out;
  }, { selectors, PROPS });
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

function mirrored(json) {
  const t = JSON.parse(json);
  const m = {};
  for (const [k, v] of Object.entries(t)) m[MIRROR[k] ?? k] = k === "text-align" || k === "float"
    ? (v === "left" ? "right" : v === "right" ? "left" : v) : v;
  // ui-contract-allow no-raw-json: a comparison key held in memory
  return JSON.stringify(Object.fromEntries(PROPS.map((p) => [p, m[p]])));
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
    await login(page, ACTOR);
    await page.waitForFunction(() => document.documentElement.getAttribute("dir") === "rtl", null, { timeout: 20000 });
    const rtl = await sweep(page, Object.keys(fx.ltr), fx.deal);
    let mirroredOk = 0, sampled = 0;
    for (const s of Object.keys(fx.ltr)) {
      if (!ltr[s] || !rtl[s]) continue;
      sampled++;
      const want = ltr[s].map(mirrored).sort();
      const got = new Set(rtl[s]);
      const missing = want.filter((w) => !got.has(w));
      if (!missing.length) mirroredOk++;
      else R.check(`RTL ${s} is the LTR mirrored`, false, `missing ${missing[0]}`);
    }
    R.check(`${mirroredOk} of ${sampled} sampled selectors mirror left ↔ right under RTL`, sampled > 0 && mirroredOk === sampled);
  } finally {
    await gw("PUT", "/config/api/preferences/me", { language: "en" }, ACTOR);
  }
} finally {
  await browser.close();
}
process.exit(R.done(2) ? 0 : 1);
