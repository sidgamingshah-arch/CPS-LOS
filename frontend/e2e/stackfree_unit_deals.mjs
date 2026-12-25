#!/usr/bin/env node
/**
 * U3 lane b — the Deals screen's opt-in "My unit's deals" view never lists a previous reader's unit deals while the
 * next reader's read is in flight (integration review round 3, item 2). STACK-FREE: a private Vite dev server on an
 * OS-assigned port, Chromium, and a fake gateway answered inside the browser (stackfree_common.mjs).
 *
 *   The first actor's in-unit list answers 200 with one deal; the actor is then changed in the same mount (as the
 *   shell's actor selector does) and the second actor's answer is held back. useAsync keeps the last answer while a
 *   re-read is in flight, so meanwhile the screen must show neither the first actor's deal nor the "Showing the N
 *   deals booked in your unit" notice. Then the second actor's answer (an empty unit) is released and its empty state
 *   shows.
 *
 *   node e2e/stackfree_unit_deals.mjs
 */
import { startVite, launchBrowser, fakeGateway, reporter, until } from "./stackfree_common.mjs";

const R = reporter("stack-free unit deal list suite");
const vite = await startVite();
const browser = await launchBrowser();
const FIRST = "unit.first", SECOND = "rm.second", DEAL = "HLX-HARNESS-KESTREL";
const scope = (who) => ({ level: "OWN_UNIT", unit: "Z1", unitName: "Zone One", reader: who,
  statement: "Your unit: the deals booked at a branch in Zone One (Z1) or a unit under it." });
const firstAnswer = { scope: scope(FIRST), count: 1, applications: [{ reference: DEAL, counterpartyRef: "CP-HARNESS1",
  status: "INTAKE", requestedAmount: 1000000, currency: "INR", createdAt: "2026-12-01T10:00:00Z", branchCode: "B1" }] };
const secondAnswer = { scope: scope(SECOND), count: 0, applications: [] };

try {
  R.section("A. an actor switch hides the previous reader's unit deals while the next read is in flight");
  const context = await browser.newContext();
  let release; const gate = new Promise((r) => { release = r; });
  const log = await fakeGateway(context, async (req) => {
    if (req.path === "/origination/api/applications/in-unit") {
      if (req.actor === FIRST) return { status: 200, json: firstAnswer };
      await gate;
      return { status: 200, json: secondAnswer };
    }
    if (req.path.startsWith("/config/api/code-values/")) return { status: 200, json: { domain: req.path.split("/").pop(), values: [] } };
    if (req.method === "GET") return { status: 200, json: [] };
    return undefined;
  });
  const page = await context.newPage();
  const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
  await page.goto(`${vite.base}/e2e/stackfree/harness-unitdeals.html?first=${FIRST}&second=${SECOND}`);
  await until(page, (n) => document.body.innerText.includes(n), DEAL);
  const t1 = await page.evaluate(() => document.body.innerText);
  R.check("the first actor's unit deal and its notice are shown", t1.includes(DEAL) && /Showing the 1 deal booked in your unit/.test(t1),
    t1.slice(0, 400));
  await page.click("#as-second");
  for (let i = 0; i < 100 && !log.some((r) => r.actor === SECOND && r.path === "/origination/api/applications/in-unit"); i++) {
    await new Promise((r) => setTimeout(r, 100));
  }
  await page.waitForTimeout(400);   // let the screen render with the second read still held
  const inFlight = await page.evaluate(() => document.body.innerText);
  R.check("the second read is out as the second actor", log.some((r) => r.actor === SECOND && r.path === "/origination/api/applications/in-unit"));
  R.check("while it is in flight, the first actor's deal is not on the page", !inFlight.includes(DEAL), inFlight.slice(0, 500));
  R.check("...nor the \"Showing the N deals booked in your unit\" notice", !/booked in your unit/.test(inFlight.replace("No deals booked in your unit", "")),
    inFlight.slice(0, 500));
  release();
  await until(page, () => document.body.innerText.includes("No deals booked in your unit"));
  const t2 = await page.evaluate(() => document.body.innerText);
  R.check("the second actor's answer then shows its own empty unit", t2.includes("No deals booked in your unit") && !t2.includes(DEAL), t2.slice(0, 400));
  R.check("no page error", errors.length === 0, errors.join(" | "));
  await context.close();
} catch (e) {
  R.check(`unexpected: ${e?.message ?? e}`, false, e?.stack);
} finally {
  await browser?.close().catch(() => {});
  await vite.close();
}
process.exit(R.done(6) ? 0 : 1);
