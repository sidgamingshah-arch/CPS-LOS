#!/usr/bin/env node
/**
 * U3 lane b — the unit book never shows a previous reader's obligors under a refusal (integration review
 * u3b-memory-book-3). STACK-FREE: a private Vite dev server on an OS-assigned port, Chromium, and a fake gateway
 * answered inside the browser (stackfree_common.mjs).
 *
 *   The first actor's unit book answers 200 with one obligor; the actor is then changed in the same mount (as the
 *   shell's actor selector does) and the second actor's read is refused 403. useAsync keeps the last answer after a
 *   failed re-read, so the screen must not render it: the refusal is shown, the first actor's obligor and the
 *   "Unit book (" card are not. While the first read is in flight, a loading line is shown; while the second
 *   actor's read is in flight, the first actor's book is hidden too (integration review N1).
 *
 *   node e2e/stackfree_unit_book.mjs
 */
import { startVite, launchBrowser, fakeGateway, reporter, until } from "./stackfree_common.mjs";

const R = reporter("stack-free unit book suite");
const vite = await startVite();
const browser = await launchBrowser();
const FIRST = "unit.first", SECOND = "rm.second", OBLIGOR = "Harness Obligor Kestrel Ltd";
const book = {
  scope: { level: "OWN_UNIT", unit: "Z1", unitLevel: "ZONE", unitName: "Zone One",
    statement: "Your unit: the ACTIVE obligors whose home branch is in Zone One (Z1) or a unit under it; an obligor with no home branch, or whose home branch is not active, is in no unit's book." },
  readBy: FIRST, policy: { source: "MASTER", warnings: [] }, bookSize: 1, excludedFromBook: {},
  obligors: [{ counterpartyRef: "CP-HARNESS1", counterpartyName: OBLIGOR, score: 42.5, band: "MEDIUM", rmId: "rm.owner",
    segment: "MID_CORPORATE", sector: "STEEL", latestAction: null, actionCount: 0, factors: [] }],
  basis: "harness basis", statement: "harness statement", advisory: true, contactsAnyone: false,
};

try {
  R.section("A. a refusal after an actor switch hides the previous reader's book");
  const context = await browser.newContext();
  let release; const gate = new Promise((r) => { release = r; });
  let release2; const gate2 = new Promise((r) => { release2 = r; });
  const log = await fakeGateway(context, async (req) => {
    if (req.path !== "/decision/api/opportunities/unit-book") return;
    if (req.actor === FIRST) { await gate; return { status: 200, json: book }; }
    await gate2;
    return { status: 403, json: { status: 403, message: `${SECOND} may not read a unit book: it needs opportunity-own-unit, which a bank grants through the ACTION_ROLE master (no role holds it as shipped)` } };
  });
  const page = await context.newPage();
  const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
  await page.goto(`${vite.base}/e2e/stackfree/harness-unitbook.html?first=${FIRST}&second=${SECOND}`);
  await until(page, () => !!document.querySelector(".loading-state"));
  R.check("while the first read is in flight, a loading line is shown and no card", await page.locator(".loading-state").count() > 0
    && (await page.getByText("Unit book (").count()) === 0);
  release();
  await until(page, (n) => document.body.innerText.includes(n), OBLIGOR);
  R.check("the first actor's unit book is shown (its obligor and the card)", (await page.getByText("Unit book (1 obligor)").count()) === 1);
  await page.click("#as-second");
  await until(page, () => !!document.querySelector(".loading-state"));
  const inFlight = await page.evaluate(() => document.body.innerText);
  R.check("while the second actor's read is in flight, the first actor's book is hidden (N1)",
    !inFlight.includes(OBLIGOR) && !inFlight.includes("Unit book ("), inFlight.slice(0, 500));
  release2();
  await until(page, () => !!document.querySelector("[data-refusal]"));
  await page.waitForTimeout(250);
  const text = await page.evaluate(() => document.body.innerText);
  R.check("the second actor's refusal is shown", /may not read a unit book/.test(text), text.slice(0, 300));
  R.check("...and the first actor's obligor is not on the page", !text.includes(OBLIGOR), text.slice(0, 500));
  R.check("...nor the \"Unit book (\" card", !text.includes("Unit book ("), text.slice(0, 500));
  R.check("the second read went out as the second actor", log.some((r) => r.actor === SECOND && r.path === "/decision/api/opportunities/unit-book"));
  R.check("no page error", errors.length === 0, errors.join(" | "));
  await context.close();
} catch (e) {
  R.check(`unexpected: ${e?.message ?? e}`, false, e?.stack);
} finally {
  await browser?.close().catch(() => {});
  await vite.close();
}
process.exit(R.done(8) ? 0 : 1);
