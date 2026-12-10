#!/usr/bin/env node
/**
 * Portfolio MIS correlation-stressed concentration (POST, a scenario) in the new shape, plus element shots of the
 * main book cards at 390 px for review (needs $BOOK_FIXTURES from build_fixtures.py).
 *   E2E_BASE_URL=http://127.0.0.1:5194 node frontend/e2e/book_currency/mis_stress.mjs
 */
import fs from "fs";
import os from "os";
import path from "path";
import { launch, login, gotoView, GW, openFolds } from "../e2e_common.mjs";
const FIX = process.env.BOOK_FIXTURES || path.join(os.tmpdir(), "helix-book-fixtures");
const SHOTS = process.env.BOOK_SHOTS || path.join(os.tmpdir(), "helix-book-screens");
fs.mkdirSync(SHOTS, { recursive: true });
let pass = 0, fail = 0;
const check = (n, ok, d = "") => { ok ? pass++ : fail++; console.log(`  ${ok ? "PASS" : "FAIL"}  ${n}${ok ? "" : "  " + String(d).slice(0, 1200).replace(/\n/g, " | ")}`); };
const norm = (x) => String(x ?? "").replace(/ | /g, " ");

function stressFixture(fx) {
  const c = fx["/portfolio/api/portfolio/concentration?jurisdiction=IN-RBI"];
  const sectors = c.sector.slice(0, 8).map((l, i) => {
    const rho = i === 0 ? 1 : 0.35;
    const base = l.exposure * 0.02 * 0.45, stressed = l.exposure * Math.min(1, 0.02 * (1 + 2 * rho)) * 0.45;
    return { sector: l.key, exposure: l.exposure, share: l.share, correlationToShock: rho, avgBasePd: 0.02,
      avgStressedPd: 0.02 * (1 + 2 * rho), baseExpectedLoss: base, stressedExpectedLoss: stressed, incrementalLoss: stressed - base };
  });
  const sum = (k) => sectors.reduce((a, s) => a + s[k], 0);
  const out = {
    jurisdiction: "IN-RBI", shockedSector: sectors[0].sector, pdMultiplier: 3, capitalBase: c.capitalBase, totalExposure: c.totalExposure,
    baseExpectedLoss: sum("baseExpectedLoss"), stressedExpectedLoss: sum("stressedExpectedLoss"), incrementalLoss: sum("incrementalLoss"),
    stressedLossPctOfCapital: sum("stressedExpectedLoss") / c.capitalBase, capitalBreach: false, sectors, alerts: [],
  };
  for (const k of ["currency", "currencySource", "basis", "exposureByCurrency", "coveredExposureCount", "excludedExposureCount", "excludedExposures", "fxSnapshot", "warnings"]) {
    if (k in c) out[k] = c[k];
  }
  return out;
}

for (const set of ["mixed", "unavail", "legacy"]) {
  const fx = JSON.parse(fs.readFileSync(path.join(FIX, `${set}.json`), "utf8"));
  const stress = stressFixture(fx);
  for (const w of [1460, 390]) {
    console.log(`\n== ${set} @ ${w}px ==`);
    const { browser, context, page } = await launch({ width: w, height: 900 });
    const errs = [];
    page.on("pageerror", (e) => errs.push(e.message));
    await context.route(`${GW}/portfolio/api/**`, (r) => {
      const u = new URL(r.request().url());
      const body = r.request().method() === "POST" && u.pathname.endsWith("/concentration/stress") ? stress
        : r.request().method() === "GET" ? (fx[u.pathname + u.search] ?? fx[u.pathname]) : undefined;
      return body ? r.fulfill({ status: 200, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: JSON.stringify(body) }) : r.continue();
    });
    await login(page);
    await gotoView(page, "mis", "Portfolio MIS");
    const card = page.locator(".content .card", { has: page.locator("h3", { hasText: "Correlation-stressed concentration" }) });
    await card.waitFor({ timeout: 15000 });
    const sel = card.locator("select").first();
    await page.waitForFunction((el) => el && el.options.length > 1, await sel.elementHandle(), { timeout: 15000 }).catch(() => null);
    const opt = await sel.evaluate((el) => el.options[1]?.value);
    await sel.selectOption(opt);
    await card.locator("input[type=number]").fill("3");
    await card.locator("button", { hasText: "Run stress" }).click();
    // The stress scenario sits in a fold inside its card: open the card's folds as a reader would.
    await page.waitForFunction(() => Array.from(document.querySelectorAll(".content .card")).some((c) => c.querySelector("h3")?.textContent === "Correlation-stressed concentration"), null, { timeout: 15000 }).catch(() => null);
    await openFolds(page, ".content .card");
    await page.waitForFunction(() => /BASE EXPECTED LOSS/i.test(Array.from(document.querySelectorAll(".content .card")).find((c) => c.querySelector("h3")?.textContent === "Correlation-stressed concentration")?.innerText ?? ""), null, { timeout: 15000 }).catch(() => null);
    const t = norm(await card.innerText());
    await card.screenshot({ path: path.join(SHOTS, `mis-concstress-${set}-${w}.png`) });
    if (set === "mixed") check(`${set}@${w} correlation stress: EAD (INR) + converted basis`, t.includes("EAD (INR)") && /Converted to INR at governed FX/i.test(t) && t.includes("₹"), t.slice(0, 900));
    if (set === "unavail") check(`${set}@${w} correlation stress: USD exposures excluded and listed`, /2 exposures excluded/i.test(t) && t.includes("HLX-2026-"), t.slice(0, 900));
    if (set === "legacy") check(`${set}@${w} correlation stress: legacy renders without a currency`, /Currency basis not stated by the service/i.test(t) && !t.includes("₹"), t.slice(0, 900));
    check(`${set}@${w} no horizontal overflow`, (await page.evaluate(() => document.body.scrollWidth - innerWidth)) <= 1);
    if (w === 390) {
      await gotoView(page, "dashboard", "Portfolio Dashboard");
      for (const [title, file] of [["Book of record", "book"], ["IFRS 9 / Ind AS 109 staging", "staging"], ["Stress testing", "stress"], ["Concentration vs limits", "conc"]]) {
        const c = page.locator(".content .card", { has: page.locator(":scope > .flexbetween h3", { hasText: title }) }).first();
        await c.waitFor({ timeout: 15000 }).catch(() => null);
        await page.waitForTimeout(500);
        await c.screenshot({ path: path.join(SHOTS, `card-${file}-${set}-390.png`) }).catch(() => null);
      }
    }
    check(`${set}@${w} no page errors`, errs.length === 0, errs.join(" | "));
    await browser.close();
  }
}
console.log(`\n  mis stress + cards: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
