/**
 * ownership_ui.mjs — the RM reassignment and owner-only withdrawal screens, in a browser, against the running stack
 * (owner decision 2026-12-02; API proof in scripts/e2e_rm_reassignment.py). It seeds two RMs of its own, so it never
 * moves another suite's counterparties.
 *   1. rm.head on a borrower's profile: Reassign… (no Hand over…), the reason dialog, Reassign an RM's book… listing the
 *      RM's book with its count
 *   2. the receiving RM's "Ownership transfers awaiting you" shows the book batch; Accept all moves the RM of record
 *   2b. Workflow Tracker: Withdraw case is blocked for rm.head (the gate names the new owner) and open for the new owner
 *       (owner decision 2026-12-03; API proof in scripts/e2e_workflow.py §13b)
 *   3. Deal Workspace: Withdraw deal… is blocked for rm.head and credit.ops (both hold application-withdraw; the gate
 *      names the new owner) and open for the new owner, who withdraws through it
 * The departing RM is an identity this suite seeds; the receiving RM is rm.user (a sign-in persona), who receives only
 * that RM's two borrowers.
 * Usage: node e2e/ownership_ui.mjs [screenshot dir]   (Vite on :5173, gateway on :8080)
 */
import { chromePath, loadPlaywright, login } from "./e2e_common.mjs";
const { name: PW_NAME, pw } = loadPlaywright();
const chromium = pw.chromium;
const GW = "http://localhost:8080", BASE = "http://localhost:5173";
const OUT = process.argv[2] || "/tmp/ownership-ui"; import("node:fs").then((fs) => fs.mkdirSync(OUT, { recursive: true }));
const SUF = String(Date.now()).slice(-7);
async function api(method, path, body, actor = "rm.user") {
  const r = await fetch(GW + path, { method, headers: { "Content-Type": "application/json", "X-Actor": actor }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); let j = null; try { j = t ? JSON.parse(t) : null; } catch { j = t; }
  if (!r.ok) throw new Error(`${method} ${path} ${r.status} ${t.slice(0, 300)}`);
  return j;
}
async function seed(key, roles) {
  const rec = await api("POST", "/config/api/masters/ACTOR_ROLE", { recordKey: key, jurisdiction: null, payload: { displayName: key, roles } }, "config.admin");
  await api("POST", `/config/api/masters/records/${rec.id}/approve`, undefined, "config.checker");
}
const A = `rm.uia${SUF}`, B = "rm.user";
await seed(A, ["RM"]);
for (const s of ["counterparty", "origination", "config"]) await fetch(`${GW}/${s}/api/governance/rbac/cache/invalidate`, { method: "POST", headers: { "X-Actor": "config.admin" } }).catch(() => {});
const mk = async (tag) => api("POST", "/counterparty/api/counterparties", { legalName: `Ownership UI ${tag} ${SUF} Ltd`, legalForm: "PRIVATE_LTD", registrationNo: `OUI${tag}${SUF}`, jurisdiction: "IN-RBI", segment: "MID_CORPORATE", sector: "MANUFACTURING", country: "IN", listedEntity: false, regulatedFi: false, pep: false, adverseMedia: false, highRiskJurisdiction: false, complexOwnership: false, rmId: A });
const cp1 = await mk("One"), cp2 = await mk("Two");
const app = await api("POST", "/origination/api/applications", { counterpartyId: cp1.id, counterpartyRef: cp1.reference, counterpartyName: cp1.legalName, jurisdiction: "IN-RBI", segment: cp1.segment, facilityType: "TERM_LOAN", requestedAmount: 40000000, currency: "INR", tenorMonths: 48, purpose: "Capex", collateralType: "PROPERTY", collateralValue: 40000000, secured: true });
const EXE = PW_NAME === "playwright-core" ? chromePath() : undefined;
const browser = await chromium.launch(EXE ? { executablePath: EXE, headless: true, args: ["--no-sandbox"] } : {});
// Screenshots are evidence, not assertions: an element that re-renders mid-capture is reported, never fatal.
const shot = async (page, name, sel) => {
  try { const el = sel ? page.locator(sel).first() : page; await el.screenshot({ path: `${OUT}/${name}.png`, timeout: 10000 }); }
  catch (e) { console.log(`  NOTE  screenshot ${name} not taken (${String(e?.message ?? e).split("\n")[0]})`); }
};
const results = [];
const signedIn = async (page, who) => { const a = await page.evaluate(() => sessionStorage.getItem("helix.actor")); if (a !== who) throw new Error(`signed in as ${a}, not ${who}`); };
const ok = (name, cond, detail = "") => { results.push([name, !!cond, detail]); console.log(`  ${cond ? "PASS" : "FAIL"}  ${name}${cond ? "" : "  " + detail}`); };
// 1. rm.head on the counterparty: Reassign… and Reassign an RM's book…
{
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  await login(page, "rm.head"); await signedIn(page, "rm.head");
  await page.goto(`${BASE}/#/counterparties?cp=${encodeURIComponent(cp1.reference)}`);
  await page.waitForSelector("[data-ownership]", { timeout: 20000 });
  await page.waitForTimeout(800);
  const row = await page.locator("[data-ownership]").innerText();
  ok("rm.head sees the owner and Reassign… (not Hand over… nor Claim ownership…)", row.includes(A) && row.includes("Reassign") && !row.includes("Hand over") && !row.includes("Claim"), row);
  ok("rm.head sees Reassign an RM's book… in the header", await page.locator('button:has-text("Reassign an RM\'s book")').count() === 1);
  await shot(page, "01-head-profile", ".card:has([data-ownership])");
  await page.click('[data-ownership] button:has-text("Reassign")');
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
  const dlg = await page.locator('[role="dialog"]').innerText();
  ok("the Reassign dialog asks for a receiving RM and a reason", /Receiving RM/.test(dlg) && /Reason/.test(dlg), dlg.slice(0, 300));
  await shot(page, "02-head-reassign-dialog", '[role="dialog"]');
  await page.keyboard.press("Escape");
  await page.click('button:has-text("Reassign an RM\'s book")');
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
  const bd = await page.locator('[role="dialog"]').innerText();
  ok("the book dialog lists the RM's book with its count", bd.includes(A) && /counterpart/.test(bd), bd.slice(0, 300));
  await shot(page, "03-head-book-dialog", '[role="dialog"]');
  await page.close();
}
// 2. the head reassigns the book through the API; the receiving RM sees the batch in the inbox
const res = await api("POST", "/counterparty/api/initiation/ownership/reassign-book", { fromRm: A, toRm: B, reason: "RM_LEFT_ORGANISATION", note: "left the bank" }, "rm.head");
{
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  await login(page, B); await signedIn(page, B);
  await page.goto(`${BASE}/#/counterparties?cp=${encodeURIComponent(cp1.reference)}`);
  await page.waitForSelector("#ownership-inbox, .card:has-text('Ownership transfers awaiting you')", { timeout: 20000 });
  await page.waitForTimeout(600);
  const inbox = await page.locator(".card:has-text('Ownership transfers awaiting you')").first().innerText();
  ok("the receiving RM's inbox shows the book reassignment with Accept all 2", inbox.includes(res.batchRef) && /Accept all 2/.test(inbox), inbox.slice(0, 400));
  await shot(page, "04-receiver-inbox", ".card:has-text('Ownership transfers awaiting you')");
  await page.click('button:has-text("Accept all 2")');
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
  await page.click('[role="dialog"] button:has-text("Accept all")');
  await page.waitForTimeout(2000);
  const own = await api("GET", `/counterparty/api/counterparties/${cp1.id}`);
  ok("accepting in the UI moves the RM of record", own.rmId === B, own.rmId);
  await page.close();
}
// 2b. Workflow Tracker: Withdraw case follows the same owner rule (owner decision 2026-12-03). The gate is read only
// (no click): section 3 withdraws the deal itself, which ends this workflow through origination's evidence.
for (const [who, want] of [["rm.head", "blocked"], [B, "open"]]) {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  await login(page, who); await signedIn(page, who);
  await page.goto(`${BASE}/#/workflowtracker/${encodeURIComponent(app.reference)}`);
  await page.waitForSelector('button:has-text("Withdraw case")', { timeout: 20000 });
  await page.waitForTimeout(1200);
  const btn = page.locator('button:has-text("Withdraw case")').first();
  const disabled = await btn.isDisabled();
  const reason = await page.locator(".gate-btn:has(button:has-text('Withdraw case')) .gate-reason").first().innerText().catch(() => "");
  ok(`${who}: Workflow Tracker's Withdraw case is ${want}${reason ? ` (“${reason}”)` : ""}`,
    want === "open" ? !disabled : disabled && reason.includes(B), reason);
  await shot(page, `04b-tracker-withdraw-${who === B ? "owner" : who.replace(".", "-")}`, ".gate-btn:has(button:has-text('Withdraw case'))");
  await page.close();
}
// 3. Deal Workspace: the old owner is refused in words; the new owner sees Withdraw deal… enabled
for (const [who, want] of [["rm.head", "blocked"], ["credit.ops", "blocked"], [B, "open"]]) {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  await login(page, who); await signedIn(page, who);
  await page.goto(`${BASE}/#/workspace/${encodeURIComponent(app.reference)}`);
  await page.waitForSelector('button:has-text("Withdraw deal")', { timeout: 20000 });
  await page.waitForTimeout(1200);
  const btn = page.locator('button:has-text("Withdraw deal")').first();
  const disabled = await btn.isDisabled();
  const reason = await page.locator(".gate-btn:has(button:has-text('Withdraw deal')) .gate-reason").first().innerText().catch(() => "");
  ok(`${who}: Withdraw deal… is ${want}${reason ? ` (“${reason}”)` : ""}`, want === "open" ? !disabled : disabled && reason.includes(B), reason);
  await shot(page, `05-withdraw-${who === B ? "new-owner" : who.replace(".", "-")}`, ".page-header");
  if (want === "open") {
    await btn.click();
    await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
    await shot(page, "06-withdraw-confirm", '[role="dialog"]');
    await page.click('[role="dialog"] button:has-text("Withdraw deal")');
    await page.waitForTimeout(2000);
    const a2 = await api("GET", `/origination/api/applications/${app.reference}`);
    ok("the new owner withdraws through the UI (WITHDRAWN)", a2.status === "WITHDRAWN", a2.status);
  }
  await page.close();
}
await browser.close();
const failed = results.filter((r) => !r[1]).length;
console.log(`== ui reassignment: ${results.length - failed} passed, ${failed} failed ==`);
process.exit(failed ? 1 : 0);
