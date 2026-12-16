#!/usr/bin/env node
/**
 * Global Cash-flow (a run combined in INR at governed FX, INR + AED members, one AED member excluded for
 * want of a rate) and Exposures (one row that states no currency), against fixtures in the new shape.
 *   E2E_BASE_URL=http://127.0.0.1:5194 node frontend/e2e/book_currency/gcf_exposures.mjs
 * (BOOK_SHOTS = screenshot folder, default <tmp>/helix-book-screens; BOOK_GCF_GROUP = a group with a run.)
 */
import fs from "fs";
import os from "os";
import path from "path";
import { launch, login, gotoView, GW } from "../e2e_common.mjs";
const SHOTS = process.env.BOOK_SHOTS || path.join(os.tmpdir(), "helix-book-screens");
fs.mkdirSync(SHOTS, { recursive: true });
let pass = 0, fail = 0;
const check = (n, ok, d = "") => { ok ? pass++ : fail++; console.log(`  ${ok ? "PASS" : "FAIL"}  ${n}${ok ? "" : "  " + String(d).slice(0, 1200).replace(/\n/g, " | ")}`); };
const norm = (x) => String(x ?? "").replace(/ | /g, " ");

// Any group with a live consolidation run serves as the base (its first member is kept verbatim).
const allRuns = await (await fetch(`${GW}/portfolio/api/portfolio/global-cashflow`)).json();
const base = (allRuns || []).find((r) => !process.env.BOOK_GCF_GROUP || r.groupReference === process.env.BOOK_GCF_GROUP);
if (!base) { console.log("  ERROR no global cash-flow run on the gateway to base the fixture on"); process.exit(1); }
const GROUP = base.groupReference;
const run = {
  ...base, gcfRef: "GCF-FX0001", currency: "INR", membersConsidered: 3, membersIncluded: 2,
  combinedRevenue: base.members[0].revenue + 150000000 * 22.8, combinedEbitda: base.members[0].ebitda + 30000000 * 22.8,
  combinedCfo: base.members[0].cfo + 25000000 * 22.8, combinedDebtService: base.members[0].debtService + 10000000 * 22.8,
  members: [
    base.members[0],
    { ref: "CP-AE1", name: "Gulf Star Trading FZE", applicationRef: "HLX-2026-ZXZ5T2", currency: "AED", revenue: 150000000, ebitda: 30000000,
      cfo: 25000000, debtService: 10000000, dscr: 2.5, combinedCurrency: "INR", fxRate: 22.8,
      revenueCombined: 150000000 * 22.8, ebitdaCombined: 30000000 * 22.8, cfoCombined: 25000000 * 22.8, debtServiceCombined: 10000000 * 22.8 },
  ],
  warnings: [
    "Desert Rose LLC (CP-AE2): limit-service's governed FX has no rate converting OMR into INR — excluded from the combined figures (not added at an assumed rate)",
    "Combined in INR at limit-service's governed FX (snapshot v1, as of 2026-11-22T03:39:39Z): 1 AED = 22.8 INR",
  ],
};
run.combinedDscr = run.combinedCfo / run.combinedDebtService;
const legacyRun = { ...base, gcfRef: "GCF-OLD001", currency: "MIXED", createdAt: "2026-01-01T00:00:00Z", warnings: [] };

const expo = await (await fetch(`${GW}/portfolio/api/portfolio/exposures`)).json();
const usdIdx = expo.findIndex((e) => e.currency === "USD");
const expoFx = expo.map((e, i) => (i === usdIdx ? { ...e, currency: null } : e));
const nullRef = expoFx[usdIdx].applicationReference;

for (const w of [1460, 390]) {
  console.log(`\n== @ ${w}px ==`);
  const { browser, context, page } = await launch({ width: w, height: 900 });
  const errs = [];
  page.on("pageerror", (e) => errs.push(e.message));
  await context.route(`${GW}/portfolio/api/portfolio/global-cashflow**`, (r) => {
    const u = new URL(r.request().url());
    if (r.request().method() === "GET" && u.searchParams.get("groupReference") === GROUP) {
      return r.fulfill({ status: 200, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: JSON.stringify([run, legacyRun]) });
    }
    return r.continue();
  });
  await context.route(`${GW}/portfolio/api/portfolio/exposures`, (r) => (r.request().method() === "GET"
    ? r.fulfill({ status: 200, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: JSON.stringify(expoFx) })
    : r.continue()));
  await login(page);

  await page.goto(`${process.env.E2E_BASE_URL}/#/globalcashflow?focus=group:${GROUP}`, { waitUntil: "domcontentloaded" });
  const txt = await page.waitForFunction(() => {
    const t = document.querySelector(".content")?.innerText ?? "";
    return t.includes("GCF-FX0001") && /members skipped or excluded/i.test(t) ? t : null;
  }, null, { timeout: 20000 }).then((h) => h.jsonValue()).catch(async () => page.evaluate(() => document.querySelector(".content")?.innerText ?? ""));
  await page.screenshot({ path: path.join(SHOTS, `globalcashflow-fx-${w}.png`), fullPage: true });
  const t = norm(txt);
  check(`${w} gcf: the governed-FX note is its own Notice, not a skipped member`, /Combined in INR at governed FX/i.test(t) && /1 AED = 22\.8 INR/.test(t), t.slice(0, 900));
  check(`${w} gcf: the excluded member is listed under skipped or excluded`, /members skipped or excluded/i.test(t) && t.includes("no rate converting OMR into INR"), t.slice(0, 900));
  check(`${w} gcf: the AED member shows its converted CFO and debt service at its rate`, t.includes("at 22.8") && /CFO · debt service in INR/i.test(t), t.slice(0, 1200));
  check(`${w} gcf: no 'Members skipped (no confirmed spread)' over the FX note`, !t.includes("Members skipped (no confirmed spread)"), "");
  check(`${w} gcf: no horizontal overflow`, (await page.evaluate(() => document.body.scrollWidth - innerWidth)) <= 1);

  await gotoView(page, "exposures", "Exposures");
  const et = await page.waitForFunction(() => {
    const t = document.querySelector(".content")?.innerText ?? "";
    return /own currency/i.test(t) ? t : null;
  }, null, { timeout: 20000 }).then((h) => h.jsonValue()).catch(() => "");
  await page.screenshot({ path: path.join(SHOTS, `exposures-${w}.png`), fullPage: false });
  check(`${w} exposures: EAD / RWA headers say 'own currency'`, /EAD · OWN CURRENCY/i.test(norm(et)), norm(et).slice(0, 400));
  // filter the list to the row with no currency
  const box = await page.$(".content input[type=search], .content input[placeholder*='Search' i], .content input[placeholder*='Filter' i]");
  if (box) { await box.fill(nullRef); await page.waitForTimeout(500); }
  const row = norm(await page.evaluate((ref) => Array.from(document.querySelectorAll(".content tr")).find((r) => r.innerText.includes(ref))?.innerText ?? "", nullRef));
  check(`${w} exposures: a row with no currency prints no ₹ and says 'not stated'`, !!row && !row.includes("₹") && /not stated/i.test(row), row || "(row not found)");
  check(`${w} no page errors`, errs.length === 0, errs.join(" | "));
  await browser.close();
}
console.log(`\n  gcf + exposures: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
