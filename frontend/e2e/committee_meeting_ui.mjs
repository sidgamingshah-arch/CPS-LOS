#!/usr/bin/env node
/**
 * U2 f committee meetings — the screen, against a running Vite (:5173) and stack (:8080).
 *
 * Fixture through the gateway: a rated, priced deal routed by credit.ops to a committee (its committeeLabel read back
 * from the decision). Then, on the Committee Meetings screen:
 *   1. as the secretary (credit.officer): naming themself chair, Open meeting is DISABLED with its SoD reason shown
 *      before any click; naming cro, the meeting opens through the confirm dialog (a date unique to the run);
 *   2. the agenda is built through the API naming only this suite's reference (other suites' pending decisions of the
 *      same label share the stack), and the screen shows that item BELOW QUORUM;
 *   3. attendance recorded on the screen (cro, credit.committee PRESENT) turns it to QUORUM PRESENT;
 *   4. start, a vote through the API during the session (a rationale holding markup), end and draft on the screen;
 *      the draft wears the DETERMINISTIC badge;
 *   5. Confirm is DISABLED for the secretary and for a non-chair member, each with its reason shown, and offered to the
 *      chair, whose confirm makes the minutes CONFIRMED with a document;
 *   6. Print / PDF opens the server's page (window.open intercepted): the CSP is the head's first element, the markup
 *      in the rationale is escaped;
 *   no raw JSON on the screen. The meeting is cancelled or ended in finally if the run stops part-way.
 */
import os from "node:os";
import path from "node:path";
import { BASE, launch, login, gw } from "./e2e_common.mjs";

const OUT = process.argv[2] || os.tmpdir();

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
const SEC = "credit.officer", CHAIR = "cro", MEMBER = "credit.committee";
const MT = "/decision/api/committee-meetings";
const LINES = { REVENUE: 4e9, COGS: 2.6e9, OPERATING_EXPENSES: 0.6e9, DEPRECIATION: 0.15e9, INTEREST_EXPENSE: 0.12e9,
  TAX: 0.1e9, TOTAL_ASSETS: 5e9, CURRENT_ASSETS: 2e9, CASH: 0.5e9, CURRENT_LIABILITIES: 1.3e9, SHORT_TERM_DEBT: 0.4e9,
  LONG_TERM_DEBT: 1.0e9, CURRENT_PORTION_LTD: 0.15e9, NET_WORTH: 2.3e9, CFO: 0.55e9 };
const SPREAD = { periods: [{ label: "FY2024", gaap: "IND_AS", currency: "INR",
  lines: Object.fromEntries(Object.entries(LINES).map(([k, v]) => [k, { value: v, sourceDocument: "m", confidence: 1.0 }])) }] };
const noRawJson = (txt) => !/\{"[A-Za-z]+":/.test(txt);
const RATIONALE = `Approve <script>alert(1)</script> "quoted" ${SUF}`;

async function committeeDeal() {
  const cp = must(await gw("POST", "/counterparty/api/counterparties", {
    legalName: `Committee UI ${SUF} Ltd`, legalForm: "PUBLIC_LTD", registrationNo: `CMUI-${SUF}`, jurisdiction: "IN-RBI",
    segment: "MID_CORPORATE", sector: "MANUFACTURING", country: "IN", listedEntity: true, regulatedFi: false, pep: false,
    adverseMedia: false, highRiskJurisdiction: false, complexOwnership: false, rmId: "rm.user" }), "counterparty");
  await gw("POST", `/counterparty/api/counterparties/${cp.id}/kyc/verify`, undefined, "compliance.officer");
  const app = must(await gw("POST", "/origination/api/applications", {
    counterpartyId: cp.id, counterpartyRef: cp.reference, counterpartyName: cp.legalName, jurisdiction: "IN-RBI",
    segment: "MID_CORPORATE", facilityType: "TERM_LOAN", requestedAmount: 300_000_000, currency: "INR", tenorMonths: 60,
    purpose: "Capex", collateralType: "PROPERTY", collateralValue: 240_000_000, secured: true }), "application");
  const ref = app.reference;
  must(await gw("POST", `/origination/api/applications/${ref}/spread`, SPREAD, "analyst.user"), "spread");
  must(await gw("POST", `/origination/api/applications/${ref}/spread/confirm`, undefined, "credit.officer"), "confirm spread");
  must(await gw("POST", `/risk/api/risk/${ref}/rate`, undefined, "analyst.user"), "rate");
  must(await gw("POST", `/risk/api/risk/${ref}/rating/confirm`, undefined, "credit.officer"), "confirm rating");
  must(await gw("POST", `/risk/api/risk/${ref}/capital`, undefined, "credit.ops"), "capital");
  must(await gw("POST", `/risk/api/risk/${ref}/pricing`, undefined, "rm.user"), "pricing");
  const d = must(await gw("POST", `/decision/api/decisions/${ref}/route`, undefined, "credit.ops"), "route");
  if (!d.committeeMode || !d.committeeLabel) throw new Error(`the fixture did not route to a committee: ${JSON.stringify(d).slice(0, 300)}`);
  return { ref, label: d.committeeLabel, decisionId: d.id };
}

const { browser, context, page: page1 } = await launch();
let page = page1;
let personCtx = null;
async function asPerson(actor) {
  if (personCtx) await personCtx.close().catch(() => {});
  personCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await personCtx.addInitScript(() => { window.open = (u) => { window.__opened = String(u); return null; }; });
  const p = await personCtx.newPage();
  await login(p, actor);
  return p;
}
async function openScreen(p, meetingId) {
  await p.goto(`${BASE}/#/committeemeetings`, { waitUntil: "domcontentloaded" });
  await p.reload({ waitUntil: "domcontentloaded" });
  await p.waitForSelector("text=Open a meeting", { timeout: 30000 });
  if (meetingId != null) {
    const r = p.locator("#cm-list tbody tr")
      .filter({ has: p.locator("span.ref", { hasText: new RegExp(`^#${meetingId}$`) }) }).first();
    await r.waitFor({ timeout: 30000 });
    await r.click();
    await p.waitForSelector(`text=Meeting #${meetingId}`, { timeout: 30000 });
  }
}
const CARD = { "Open a meeting": "cm-open", Agenda: "cm-agenda", Attendance: "cm-attendance", Minutes: "cm-minutes" };
const card = (p, title) => p.locator(`#${CARD[title] ?? "cm-meeting"}`);
async function confirmDialog(p, label) {
  const btn = p.locator(`[role="dialog"] button:has-text("${label}")`).last();
  await btn.waitFor({ timeout: 15000 });
  await btn.click();
  await p.locator('[role="dialog"]').first().waitFor({ state: "detached", timeout: 30000 }).catch(() => {});
}
async function meeting(id) { return must(await gw("GET", `${MT}/${id}`, undefined, SEC), "meeting"); }

let meetingId = null;
try {
  const D = await committeeDeal();
  console.log(`  deal ${D.ref}, decision #${D.decisionId}, committee "${D.label}"`);

  console.log("== 1. Open a meeting, as the secretary (credit.officer)");
  await login(page, SEC);
  await context.addInitScript(() => { window.open = (u) => { window.__opened = String(u); return null; }; });
  await openScreen(page);
  const open = card(page, "Open a meeting");
  await open.locator('input[placeholder="Committee label"]').fill(D.label);
  await open.locator('input[placeholder="Optional"]').fill(`UI suite ${SUF}`);
  // A date unique to the run: months ahead, by the run's suffix, on the 15th.
  await open.locator("button.dp-trigger").click();
  const ahead = 13 + (Number(SUF) % 200);
  for (let i = 0; i < ahead; i++) await page.locator('.dp-pop button[aria-label="Next month"]').click();
  const day = page.locator(".dp-pop button.dp-day[data-iso$='-15']").first();
  const meetingDate = await day.getAttribute("data-iso");
  await day.click();
  await open.locator('input[placeholder="Chair\'s user id"]').fill(SEC);
  const openBtn = open.locator('button:has-text("Open meeting")');
  let txt = await open.innerText();
  check("naming yourself chair, Open meeting is disabled", await openBtn.isDisabled());
  check("... with its SoD reason shown before any click", txt.includes("SECRETARY ≠ CHAIR"), txt.slice(0, 500));
  await open.locator('input[placeholder="Chair\'s user id"]').fill(CHAIR);
  check("naming cro, Open meeting is offered", !(await openBtn.isDisabled()));
  await openBtn.click();
  await confirmDialog(page, "Open meeting");
  await page.waitForSelector("text=/Meeting #\\d+ · /", { timeout: 30000 });
  const head = await page.locator("text=/Meeting #\\d+ · /").first().innerText();
  meetingId = Number(/#(\d+)/.exec(head)[1]);
  const m0 = await meeting(meetingId);
  check("the meeting is SCHEDULED with the signed-in secretary and the named chair",
    m0.status === "SCHEDULED" && m0.secretary === SEC && m0.chair === CHAIR && m0.meetingDate === meetingDate
      && m0.committeeLabel === D.label, JSON.stringify(m0).slice(0, 300));

  console.log("\n== 2. The agenda (built through the API naming only this suite's reference)");
  const built = must(await gw("POST", `${MT}/${meetingId}/agenda/build`, { references: [D.ref] }, SEC), "build");
  const mine = (built.answers || []).filter((a) => a.applicationReference === D.ref);
  check("the build adds this suite's decision", mine.length === 1 && mine[0].outcome === "ADDED"
    && mine[0].decisionId === D.decisionId, JSON.stringify(built).slice(0, 300));
  await openScreen(page, meetingId);
  let agenda = card(page, "Agenda");
  let row = agenda.locator("tr", { hasText: D.ref }).first();
  await row.waitFor({ timeout: 20000 });
  txt = await row.innerText();
  check("the screen lists the item ON AGENDA", txt.includes("ON AGENDA"), txt);
  check("... BELOW QUORUM before anyone is recorded present", txt.includes("BELOW QUORUM"), txt);

  console.log("\n== 3. Attendance on the screen");
  const att = card(page, "Attendance");
  for (const who of [CHAIR, MEMBER]) {
    await att.locator('input[placeholder="User id"]').fill(who);
    await att.locator(".select, select, [role='combobox']").first().click().catch(() => {});
    const sel = att.locator("select").first();
    if (await sel.count()) await sel.selectOption("PRESENT");
    else await page.locator('[role="option"]:has-text("Present")').first().click();
    await att.locator('button:has-text("Record attendance")').click();
    await att.locator("tr", { hasText: who }).first().waitFor({ timeout: 20000 });
  }
  txt = await att.innerText();
  check("both attendees are listed PRESENT with their roles when recorded",
    txt.includes(CHAIR) && txt.includes(MEMBER) && (txt.match(/PRESENT/g) || []).length >= 2, txt.slice(0, 500));
  agenda = card(page, "Agenda");
  row = agenda.locator("tr", { hasText: D.ref }).first();
  await page.waitForFunction((ref) => [...document.querySelectorAll("tr")].some((t) => t.innerText.includes(ref)
    && t.innerText.includes("QUORUM PRESENT")), D.ref, { timeout: 20000 }).catch(() => {});
  txt = await row.innerText();
  check("... and the item reads QUORUM PRESENT", txt.includes("QUORUM PRESENT"), txt);

  console.log("\n== 4. Session, vote, end and draft");
  const meetCard = card(page, `Meeting #${meetingId}`);
  await meetCard.locator('button:has-text("Start session")').click();
  await confirmDialog(page, "Start session");
  for (let i = 0; i < 20 && (await meeting(meetingId)).status !== "IN_SESSION"; i++) await page.waitForTimeout(250);
  check("the session started", (await meeting(meetingId)).status === "IN_SESSION");
  must(await gw("POST", `/decision/api/decisions/${D.ref}/decide`,
    { outcome: "APPROVE", role: "CREDIT_COMMITTEE", rationale: RATIONALE, conditions: [] }, MEMBER), "vote during the session");
  await meetCard.locator('button:has-text("End session")').click();
  await confirmDialog(page, "End session");
  for (let i = 0; i < 20 && (await meeting(meetingId)).status !== "ADJOURNED"; i++) await page.waitForTimeout(250);
  check("the meeting adjourned", (await meeting(meetingId)).status === "ADJOURNED");
  await openScreen(page, meetingId);
  await card(page, `Meeting #${meetingId}`).locator('button:has-text("Draft minutes")').click();
  await confirmDialog(page, "Draft minutes");
  const mins = card(page, "Minutes");
  await mins.locator("tr", { hasText: "v1" }).first().waitFor({ timeout: 20000 });
  txt = await mins.innerText();
  check("minutes v1 is a DRAFT", txt.includes("DRAFT"), txt.slice(0, 400));
  check("... under the DETERMINISTIC badge, never an AI one", txt.includes("DETERMINISTIC") && !/AI · advisory/.test(txt), txt.slice(0, 400));
  let btn = mins.locator('tbody button:has-text("Confirm")').first();
  check("Confirm is disabled for the secretary", await btn.isDisabled());
  check("... with its SoD reason shown", txt.includes("SECRETARY ≠ CHAIR"), txt.slice(0, 600));
  check("no raw JSON on the screen", noRawJson(await page.locator(".content, main, body").first().innerText()));

  console.log("\n== 5. Confirm: a member, then the chair");
  page = await asPerson(MEMBER);
  await openScreen(page, meetingId);
  btn = card(page, "Minutes").locator('tbody button:has-text("Confirm")').first();
  txt = await card(page, "Minutes").innerText();
  check("Confirm is disabled for a member who is not the chair", await btn.isDisabled());
  check("... with its reason shown", txt.includes(`Only the chair (${CHAIR}) confirms the minutes`), txt.slice(0, 600));
  page = await asPerson(CHAIR);
  await openScreen(page, meetingId);
  btn = card(page, "Minutes").locator('tbody button:has-text("Confirm")').first();
  check("Confirm is offered to the chair", !(await btn.isDisabled()));
  await btn.click();
  await confirmDialog(page, "Confirm minutes");
  let m = null;
  for (let i = 0; i < 40; i++) { m = await meeting(meetingId); if (m.status === "MINUTES_CONFIRMED") break; await page.waitForTimeout(250); }
  const v1 = (m.minutes || [])[0] || {};
  check("the minutes are CONFIRMED by the chair, stored as a document", m.status === "MINUTES_CONFIRMED"
    && v1.status === "CONFIRMED" && v1.confirmedBy === CHAIR && v1.documentId != null, JSON.stringify(m.minutes).slice(0, 300));

  console.log("\n== 6. Print / PDF");
  await openScreen(page, meetingId);
  await page.evaluate(() => { window.__opened = null; });
  await card(page, "Minutes").locator('tbody button:has-text("Print / PDF")').first().click();
  await page.waitForFunction(() => !!window.__opened, null, { timeout: 20000 });
  const html = await page.evaluate(async () => (await fetch(window.__opened)).text());
  const headFirst = /<head>\s*<meta http-equiv="Content-Security-Policy"/i.test(html);
  check("the print page's first head element is its CSP", headFirst, html.slice(0, 300));
  check("... it is the committee's minutes for this meeting", html.includes("Committee minutes") && html.includes(D.ref), html.slice(0, 300));
  check("... the rationale's markup is escaped", !html.includes("<script>alert(1)</script>")
    && html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"), "");
  check("no raw JSON on the screen after confirm", noRawJson(await page.locator(".content, main, body").first().innerText()));
} catch (e) {
  fail++;
  console.log(`  FAIL  the run stopped: ${e?.stack || e}`);
  const shot = path.join(OUT, "committee_meeting_ui_failure.png");
  await page.screenshot({ path: shot, fullPage: true })
    .then(() => console.log(`  NOTE  failure screenshot: ${shot}`), (err) => console.log(`  NOTE  no failure screenshot: ${err}`));
} finally {
  if (meetingId != null) {
    try {
      const m = await meeting(meetingId);
      if (m.status === "SCHEDULED") await gw("POST", `${MT}/${meetingId}/cancel`, { reason: "UI suite cleanup" }, SEC);
      if (m.status === "IN_SESSION") await gw("POST", `${MT}/${meetingId}/end`, {}, SEC);
    } catch (e) { console.log(`  NOTE  cleanup: ${e}`); }
  }
  if (personCtx) await personCtx.close().catch(() => {});
  await browser.close();
}
console.log(`\ncommittee_meeting_ui: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
