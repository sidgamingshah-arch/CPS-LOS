#!/usr/bin/env node
/**
 * Theme Q servicing — the screens, against a running Vite (:5173) and stack (:8080).
 *
 * Fixture through the gateway: a released, drawn deal with its price of record accepted and a DRAFT schedule of record
 * proposed by loan.ops. Then:
 *   1. Deal Workspace → Servicing (as loan.ops): the facility row with its outstanding, the DRAFT schedule's rows under
 *      a DETERMINISTIC badge, and the Confirm gate DISABLED with its SoD reason shown before any click;
 *   2. the same section as loan.checker: Confirm is offered; confirming makes it the schedule of record;
 *   3. the closure and limit-cancellation folds: the readiness checks with their values, Request closure disabled while
 *      the facility is drawn, naming the blocker;
 *   3b. the settlement fold: a quote's row stating its total and its VALID chip; on the shipped policy the concession
 *      and both re-cut proposals disabled naming the policy, offered once the policy enables them (restored after);
 *      the quote's print headed NOT A CLOSURE with the nonce CSP first;
 *   4. Pricing Lab: the repayment simulator, its rows, its source labels, and Print / PDF opening the server's page
 *      (window.open intercepted) headed NOT A SCHEDULE OF RECORD with the nonce CSP first;
 *   5. Master Data lists "Servicing policy";
 *   no raw JSON on any of these screens.
 */
import { BASE, launch, login, gw, openFolds } from "./e2e_common.mjs";

let pass = 0, fail = 0;
const check = (name, ok, detail = "") => {
  if (ok) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}  ${String(detail).slice(0, 400)}`); }
};
const must = (r, label) => {
  if (r.status !== 200) throw new Error(`${label}: ${r.status} ${JSON.stringify(r.data).slice(0, 300)}`);
  return r.data;
};
const SUF = String(Date.now()).slice(-7);
const LINES = { REVENUE: 4e9, COGS: 2.6e9, OPERATING_EXPENSES: 0.6e9, DEPRECIATION: 0.15e9, INTEREST_EXPENSE: 0.12e9,
  TAX: 0.1e9, TOTAL_ASSETS: 5e9, CURRENT_ASSETS: 2e9, CASH: 0.5e9, CURRENT_LIABILITIES: 1.3e9, SHORT_TERM_DEBT: 0.4e9,
  LONG_TERM_DEBT: 1.0e9, CURRENT_PORTION_LTD: 0.15e9, NET_WORTH: 2.3e9, CFO: 0.55e9 };
const SPREAD = { periods: [{ label: "FY2024", gaap: "IND_AS", currency: "INR",
  lines: Object.fromEntries(Object.entries(LINES).map(([k, v]) => [k, { value: v, sourceDocument: "m", confidence: 1.0 }])) }] };

async function deal() {
  const cp = must(await gw("POST", "/counterparty/api/counterparties", {
    legalName: `Servicing UI ${SUF} Ltd`, legalForm: "PUBLIC_LTD", registrationNo: `SVUI-${SUF}`, jurisdiction: "IN-RBI",
    segment: "MID_CORPORATE", sector: "MANUFACTURING", country: "IN", listedEntity: true, regulatedFi: false, pep: false,
    adverseMedia: false, highRiskJurisdiction: false, complexOwnership: false }), "counterparty");
  const app = must(await gw("POST", "/origination/api/applications", {
    counterpartyId: cp.id, counterpartyRef: cp.reference, counterpartyName: cp.legalName, jurisdiction: "IN-RBI",
    segment: "MID_CORPORATE", facilityType: "TERM_LOAN", requestedAmount: 600_000_000, currency: "INR", tenorMonths: 60,
    purpose: "Capex", collateralType: "PROPERTY", collateralValue: 540_000_000, secured: true }), "application");
  const ref = app.reference;
  const fref = must(await gw("GET", `/origination/api/applications/${ref}/facilities`), "facilities")[0].reference;
  await gw("POST", `/origination/api/applications/${ref}/spread`, SPREAD, "analyst.user");
  await gw("POST", `/origination/api/applications/${ref}/spread/confirm`, undefined, "credit.officer");
  must(await gw("POST", `/risk/api/risk/${ref}/rate`, undefined, "analyst.user"), "rate");
  must(await gw("POST", `/risk/api/risk/${ref}/capital`, undefined, "analyst.user"), "capital");
  const pr = must(await gw("POST", `/risk/api/risk/${ref}/pricing`, undefined, "analyst.user"), "pricing");
  must(await gw("POST", `/risk/api/risk/${ref}/pricing/accept`, { pricingId: pr.id }, "rm.user"), "accept pricing");
  must(await gw("POST", `/limits/api/limits/build/${ref}`, undefined, "credit.ops"), "limit tree");
  await gw("POST", `/decision/api/cps/${ref}/seed`, undefined, "credit.ops");
  for (const c of must(await gw("GET", `/decision/api/cps/${ref}`), "cps")) {
    if (c.mandatory && c.status === "OPEN") await gw("POST", `/decision/api/cps/${c.id}/clear`, { evidenceRef: `DOC-${c.code}` }, "cad.maker");
  }
  const d = must(await gw("POST", `/decision/api/disbursement/${ref}/request`,
    { facilityRef: fref, amount: 300_000_000, currency: "INR", purpose: "tranche" }, "credit.ops"), "drawdown");
  must(await gw("POST", `/decision/api/disbursement/${d.id}/authorize`, {}, "credit.officer"), "authorize");
  must(await gw("POST", `/decision/api/disbursement/${d.id}/release`, undefined, "treasury.ops"), "release");
  const first = new Date(Date.now() + 31 * 86400000).toISOString().slice(0, 10);
  const v1 = must(await gw("POST", `/decision/api/servicing/${ref}/facilities/${fref}/schedules`,
    { method: "EMI", frequency: "MONTHLY", firstDueDate: first }, "loan.ops"), "propose schedule");
  return { ref, fref, v1 };
}

/** A fresh signed-in browser context per person (window.open captured for the print check). */
let originalPolicy = null;
async function setPolicy(payload, label) {
  const rec = must(await gw("POST", "/config/api/masters/SERVICING_POLICY", { recordKey: "DEFAULT", payload, comment: label },
    "credit.ops"), label + " submit");
  let r;
  for (const checker of ["credit.head", "policy.officer", "cro"]) {
    r = await gw("POST", `/config/api/masters/records/${rec.id}/approve`, {}, checker);
    if (r.status === 200) return r.data;
  }
  must(r, label + " approve");
}

async function asPerson(actor) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await ctx.addInitScript(() => { window.open = (u) => { window.__opened = String(u); return null; }; });
  const p = await ctx.newPage();
  await login(p, actor);
  return p;
}

const noRawJson = (txt) => !/\{"[A-Za-z]+":/.test(txt);

const { browser, context, page: page1 } = await launch();
let page = page1;
try {
  const D = await deal();
  console.log(`  deal ${D.ref}, facility ${D.fref}, draft schedule v${D.v1.versionNo}`);
  await context.addInitScript(() => {
    window.open = (u) => { window.__opened = String(u); return null; };
  });

  console.log("== 1. Deal Workspace → Servicing, as the proposer (loan.ops)");
  await login(page, "loan.ops");
  await page.goto(`${BASE}/#/workspace/${D.ref}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("#ws-servicing [data-servicing-facility]", { timeout: 30000 });
  const sec = page.locator("#ws-servicing");
  let txt = await sec.innerText();
  check("the servicing section lists the facility", txt.includes(D.fref), txt.slice(0, 300));
  check("its outstanding is stated in the facility's currency", /INR 300,000,000/.test(txt), txt.slice(0, 400));
  check("the draft schedule is shown under a deterministic badge", txt.includes(`Draft v${D.v1.versionNo}`)
    && txt.includes("DETERMINISTIC"), txt.slice(0, 400));
  const rows = await page.locator(`#ws-servicing [data-servicing-facility] table tbody tr`).count();
  check("the schedule's rows are a table", rows >= 60, rows);
  const confirmBtn = sec.locator(`button:has-text("Confirm v${D.v1.versionNo}")`);
  check("Confirm is disabled for the proposer", await confirmBtn.isDisabled());
  check("... and its SoD reason is shown before the click", txt.includes("another person confirms it"), txt.slice(0, 600));
  const rejectBtn = sec.locator(`button:has-text("Reject v${D.v1.versionNo}")`);
  check("Reject is disabled for the proposer too", await rejectBtn.isDisabled());
  check("... with its SoD reason shown", txt.includes("another person decides it"), txt.slice(0, 600));
  check("no raw JSON in the section", noRawJson(txt));

  console.log("\n== 2. As the checker (loan.checker): confirm");
  page = await asPerson("loan.checker");
  await page.goto(`${BASE}/#/workspace/${D.ref}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("#ws-servicing [data-servicing-facility]", { timeout: 30000 });
  const c2 = page.locator(`#ws-servicing button:has-text("Confirm v${D.v1.versionNo}")`);
  check("Confirm is offered to another person", !(await c2.isDisabled()));
  await c2.click();
  await page.locator('[role="dialog"] button:has-text("Confirm schedule")').click();
  await page.waitForFunction((v) => document.querySelector("#ws-servicing")?.innerText.includes(`Schedule of record v${v}`),
    D.v1.versionNo, { timeout: 20000 });
  const sor = await gw("GET", `/decision/api/servicing/${D.ref}/facilities/${D.fref}/schedule-of-record`);
  check("the server holds it ACTIVE, decided by loan.checker", sor.status === 200 && sor.data.status === "ACTIVE"
    && sor.data.decidedBy === "loan.checker", JSON.stringify(sor.data).slice(0, 200));

  console.log("\n== 3. Closure and limit cancellation");
  await openFolds(page, "#ws-servicing");
  txt = await page.locator("#ws-servicing").innerText();
  check("the readiness checks are listed with their values", txt.includes("Outstanding principal")
    && txt.includes("Limit utilisation"), txt.slice(0, 400));
  check("interest receivable reads Not stated", txt.includes("Interest receivable: Not stated"));
  const reqBtn = page.locator('#ws-servicing button:has-text("Request closure (repaid)")');
  check("Request closure is disabled while drawn", await reqBtn.isDisabled());
  check("... naming the blocker", txt.includes("FACILITY_OUTSTANDING"), txt.slice(0, 600));
  check("the limit-cancellation fold is there", txt.includes(`Limit cancellation · ${D.fref}`));
  check("no raw JSON with the folds open", noRawJson(txt));

  console.log("\n== 3b. Settlement: the quote, its Valid chip and its print");
  const sq = must(await gw("POST", `/decision/api/servicing/${D.ref}/facilities/${D.fref}/settlement-quotes`, {}, "loan.ops"), "quote");
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForSelector("#ws-servicing [data-servicing-facility]", { timeout: 30000 });
  await openFolds(page, "#ws-servicing");
  await page.waitForFunction((r) => document.querySelector("#ws-servicing")?.innerText.includes(r), sq.quoteRef, { timeout: 20000 }).catch(() => {});
  txt = await page.locator("#ws-servicing").innerText();
  check("the settlement fold lists the quote", txt.includes(`Settlement · ${D.fref}`) && txt.includes(sq.quoteRef), txt.slice(0, 600));
  // Scoped to the quote's own row: other folds carry INR, and the column header reads "Valid".
  const qrow = page.locator(`#ws-servicing [data-servicing-settlement="${D.fref}"] tbody tr`, { hasText: sq.quoteRef }).first();
  const qrowText = await qrow.innerText().catch(() => "");
  const totalText = `${sq.currency} ${Number(sq.total).toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 8 })}`;
  check("... the quote's row states its total in the facility's currency", sq.currency === "INR" && qrowText.includes(totalText),
    `${totalText} | ${qrowText}`);
  check("... and carries the VALID chip", await qrow.locator('.status-chip[data-status="VALID"]').count() === 1, qrowText);
  check("no raw JSON with the settlement fold open", noRawJson(txt));
  // The shipped SERVICING_POLICY has every amendment type disabled: the proposals are shown, disabled, naming why.
  const btn = (label) => page.locator(`#ws-servicing button:has-text("${label}")`).first();
  check("on the shipped policy the concession is disabled", await btn(`Propose concession on ${sq.quoteRef}`).isDisabled());
  check("... naming the policy", txt.includes("Settlement is not enabled in the servicing policy"), txt.slice(0, 900));
  check("the deferral / postponement fold shows both proposals", txt.includes(`Deferral / postponement · ${D.fref}`)
    && txt.includes("Propose deferral") && txt.includes("Propose postponement"), txt.slice(0, 600));
  check("... both disabled on the shipped policy", await btn("Propose deferral").isDisabled()
    && await btn("Propose postponement").isDisabled());
  check("... naming the policy", txt.includes("Deferral is not enabled in the servicing policy")
    && txt.includes("Postponement is not enabled in the servicing policy"));
  // Enable the three types (restored in finally), then the same fold offers them.
  const pol = must(await gw("GET", "/config/api/masters/SERVICING_POLICY/DEFAULT"), "servicing policy");
  originalPolicy = pol.payload;
  const enabledPayload = JSON.parse(JSON.stringify(pol.payload));
  for (const k of ["settlement", "deferral", "postponement"]) enabledPayload[k].enabled = true;
  await setPolicy(enabledPayload, "servicing_ui: enable the servicing amendments");
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForSelector("#ws-servicing [data-servicing-facility]", { timeout: 30000 });
  await openFolds(page, "#ws-servicing");
  await page.waitForFunction((r) => document.querySelector("#ws-servicing")?.innerText.includes(r), sq.quoteRef, { timeout: 20000 }).catch(() => {});
  await page.waitForFunction(() => !document.querySelector("#ws-servicing")?.innerText.includes("Reading the servicing policy"),
    null, { timeout: 20000 }).catch(() => {});
  txt = await page.locator("#ws-servicing").innerText();
  check("with the types enabled the concession is offered on the quote", !(await btn(`Propose concession on ${sq.quoteRef}`).isDisabled()),
    txt.slice(0, 900));
  check("... and so are both re-cut proposals", !(await btn("Propose deferral").isDisabled())
    && !(await btn("Propose postponement").isDisabled()));
  await page.evaluate(() => { window.__opened = undefined; });
  await page.locator(`#ws-servicing [data-servicing-settlement="${D.fref}"] button:has-text("Print / PDF")`).first().click();
  await page.waitForFunction(() => !!window.__opened, null, { timeout: 15000 }).catch(() => {});
  const qhtml = await page.evaluate(async () => window.__opened ? (await fetch(window.__opened)).text() : "");
  check("the quote's print is headed NOT A CLOSURE", qhtml.includes("NOT A CLOSURE"), qhtml.slice(0, 300));
  check("... its first head element is the Content-Security-Policy",
    /<head>\s*<meta http-equiv="Content-Security-Policy"/i.test(qhtml), qhtml.slice(0, 300));

  console.log("\n== 4. Pricing Lab (as an analyst): the repayment simulator and its print");
  page = await asPerson("analyst.user");
  await page.goto(`${BASE}/#/pricinglab/${D.ref}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("#pricing-repayment-simulator", { timeout: 30000 });
  await openFolds(page, ".content", "[data-servicing-simulator]");
  const sim = page.locator("#pricing-repayment-simulator [data-servicing-simulator]");
  const facSel = sim.locator('label.field:has(span.lbl:text-is("Facility"))');
  // The deal's facilities arrive by their own read after the fold opens.
  await facSel.first().waitFor({ timeout: 20000 }).catch(() => {});
  check("Pricing Lab offers the deal's facilities to fill blank inputs from", await facSel.count() === 1
    && (await facSel.innerText()).includes("None"), await sim.innerText().then((t) => t.slice(0, 300)));
  const field = (label) => sim.locator(`label.field:has(span.lbl:text-is("${label}")) input`).first();
  await field("Principal").fill("1200000");
  await field("Currency").fill("INR");
  await field("Annual rate").fill("0.12");
  await field("Tenor (months)").fill("12");
  await sim.locator('button:has-text("Simulate")').click();
  await page.waitForSelector("#pricing-repayment-simulator table tbody tr", { timeout: 20000 }).catch(async () => console.log("  sim text:", (await sim.innerText()).slice(0, 800)));
  txt = await sim.innerText();
  check("the simulated schedule has 12 rows", await sim.locator("table tbody tr").count() === 12);
  check("it is labelled a simulation, not a schedule of record", txt.includes("not a schedule of record"));
  check("each input states its source", txt.includes("Entered") && txt.includes("Default"), txt.slice(0, 400));
  check("no raw JSON in the simulator", noRawJson(txt));
  await field("Tenor (months)").fill("24");
  await sim.locator('button:has-text("Print / PDF")').click();
  await page.waitForFunction(() => !!window.__opened, null, { timeout: 15000 });
  const html = await page.evaluate(async () => (await fetch(window.__opened)).text());
  check("Print / PDF opens the server's page headed NOT A SCHEDULE OF RECORD",
    html.includes("NOT A SCHEDULE OF RECORD"), html.slice(0, 300));
  const printRows = (html.match(/<tr><td>\d+<\/td><td>\d{4}-\d\d-\d\d/g) || []).length;
  check("... and prints the 12-row simulation on screen, not the form as edited since", printRows === 12, printRows);
  const headFirst = /<head>\s*<meta http-equiv="Content-Security-Policy"/i.test(html);
  check("... its first head element is the Content-Security-Policy", headFirst, html.slice(0, 300));

  console.log("\n== 5. Master Data lists the servicing policy");
  page = await asPerson("config.admin");
  await page.goto(`${BASE}/#/masters?focus=type:SERVICING_POLICY`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => {
    const t = document.querySelector(".content")?.innerText ?? "";
    return t.includes("Servicing policy") && [...document.querySelectorAll(".content td")].some((c) => (c.textContent ?? "").startsWith("DEFAULT"));
  }, null, { timeout: 20000 }).catch(() => {});
  txt = await page.locator(".content").innerText();
  check("Master Data → Servicing policy opens", txt.includes("Servicing policy"), txt.slice(0, 300));
  const cells = await page.locator(".content td").allInnerTexts();
  check("... and lists the seeded DEFAULT record", cells.some((c) => c.startsWith("DEFAULT")), cells.slice(0, 10));
  check("no raw JSON on the servicing policy list", noRawJson(txt));
} catch (e) {
  fail++;
  console.log(`  ERROR ${e?.stack ?? e}`);
} finally {
  if (originalPolicy) {
    try { await setPolicy(originalPolicy, "servicing_ui: restore the servicing policy"); }
    catch (e) { fail++; console.log(`  FAIL  restoring the servicing policy  ${e}`); }
  }
  await browser.close();
}
console.log(`\nservicing_ui: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
