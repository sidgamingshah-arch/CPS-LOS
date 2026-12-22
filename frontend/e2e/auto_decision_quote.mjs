/**
 * auto_decision_quote.mjs — BDB H.7 Quick decision in a browser, against the running stack (API proof in
 * scripts/e2e_auto_decision_quote.py).
 *   1. As rm.user, Pipeline & RM Book → Quick decision: one PageHeader, the "Indicative — not a decision" notice, the
 *      DETERMINISTIC · POLICY badge and no AI badge; the button is blocked until the required facts are entered.
 *   2. Enter jurisdiction, scheme, segment, currency and amount → an indicative quote ADQ-<id> whose outcome chip sits
 *      beside "Indicative — not a decision", with its rule table; the quote is listed under My recent quotes and the API
 *      holds it for rm.user only.
 *   3. Print / PDF opens the server's print page (headed INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER).
 *   4. As analyst.user (no auto-decision-quote) the same quote is refused, in words, and nothing is recorded.
 * It writes only quotes (append-only, not decisions); it changes no policy.
 * Usage: node e2e/auto_decision_quote.mjs [screenshot dir]   (Vite on :5173, gateway on :8080)
 */
import { chromePath, loadPlaywright, login } from "./e2e_common.mjs";
const { name: PW_NAME, pw } = loadPlaywright();
const GW = "http://localhost:8080", BASE = "http://localhost:5173";
const OUT = process.argv[2] || "/tmp/auto-decision-quote"; (await import("node:fs")).mkdirSync(OUT, { recursive: true });
async function api(method, path, body, actor = "rm.user") {
  const r = await fetch(GW + path, { method, headers: { "Content-Type": "application/json", "X-Actor": actor }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); let j = null; try { j = t ? JSON.parse(t) : null; } catch { j = t; }
  if (!r.ok) throw new Error(`${method} ${path} ${r.status} ${t.slice(0, 300)}`);
  return j;
}
const results = [];
const ok = (name, cond, detail = "") => { results.push([name, !!cond]); console.log(`  ${cond ? "PASS" : "FAIL"}  ${name}${cond ? "" : "  " + String(detail).slice(0, 400)}`); };

const ctx = await api("GET", "/decision/api/auto-decision/quote/context?jurisdiction=IN-RBI");
const scheme = (ctx.schemes ?? [])[0]?.code;
ok("fixture: the jurisdiction's policy names a scheme to quote under", !!scheme, JSON.stringify(ctx).slice(0, 300));

const EXE = PW_NAME === "playwright-core" ? chromePath() : undefined;
const browser = await pw.chromium.launch(EXE ? { executablePath: EXE, headless: true, args: ["--no-sandbox"] } : {});
const shot = async (page, name, sel) => {
  try { const el = sel ? page.locator(sel).first() : page; await el.screenshot({ path: `${OUT}/${name}.png`, timeout: 10000 }); }
  catch (e) { console.log(`  NOTE  screenshot ${name} not taken (${String(e?.message ?? e).split("\n")[0]})`); }
};
const field = (page, label) => page.locator(`label.field:has-text("${label}")`).first();
const fill = async (page) => {
  await field(page, "Jurisdiction").locator("select").selectOption("IN-RBI");
  await page.waitForTimeout(800);
  await field(page, "Scheme").locator("select").selectOption(scheme);
  await field(page, "Segment").locator("select").selectOption("SME");
  await field(page, "Currency").locator("select").selectOption("INR");
  await field(page, "Amount").locator("input").fill("20000000");
  await field(page, "Assumed PD").locator("input").fill("0.01");
};
const open = async (who) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 } });
  const page = await context.newPage();
  await login(page, who);
  await page.goto(`${BASE}/#/autodecisionquote`);
  await page.waitForSelector("text=Indicative — not a decision", { timeout: 30000 });
  await page.waitForTimeout(800);
  return { context, page };
};

if (scheme) {
  // 1 + 2 + 3. rm.user
  const { context, page } = await open("rm.user");
  const body = await page.locator(".content").innerText();
  ok("one PageHeader on the screen", (await page.locator(".page-header").count()) === 1);
  ok("DETERMINISTIC · POLICY, and no AI badge", /DETERMINISTIC · POLICY/.test(body) && !/AI · |AI-DRAFTED|AI ADVISORY/.test(body), body.slice(0, 400));
  ok("the quote button is blocked until the facts are entered",
    await page.locator('button:has-text("Get indicative quote")').isDisabled());
  const before = (await api("GET", "/decision/api/auto-decision/quotes")).length;
  await fill(page);
  ok("with the required facts the button is open", !(await page.locator('button:has-text("Get indicative quote")').isDisabled()));
  await shot(page, "01-facts", ".content");
  await page.click('button:has-text("Get indicative quote")');
  await page.waitForSelector(".card:has-text('Indicative quote ADQ-')", { timeout: 20000 });
  const card = await page.locator(".card:has-text('Indicative quote ADQ-')").first().innerText();
  ok("the outcome is shown with Indicative — not a decision", /Indicative outcome/.test(card) && /Indicative — not a decision/.test(card)
    && /(INDICATIVE_APPROVE|INDICATIVE_DECLINE|\bREFER\b|Indicative approve|Indicative decline|Refer to people)/.test(card), card.slice(0, 500));
  ok("the rule table and the evidence table are shown (evidence To be evidenced, never a tick)",
    /\bRULE\b/i.test(card) && /\bRESULT\b/i.test(card) && /EVIDENCE ITEM/i.test(card) && /To be evidenced/i.test(card), card.slice(0, 600));
  await shot(page, "02-quote", ".card:has-text('Indicative quote ADQ-')");
  const mine = await api("GET", "/decision/api/auto-decision/quotes");
  const ref = card.match(/ADQ-\d+/)?.[0];
  ok("the API holds the quote for rm.user", mine.length === before + 1 && mine[0].reference === ref, `${mine.length} vs ${before}; ${ref}`);
  await page.waitForTimeout(800);
  const recent = await page.locator(".card:has-text('My recent quotes')").innerText();
  ok("My recent quotes lists it", recent.includes(ref ?? "∅"), recent.slice(0, 400));
  const other = await api("GET", "/decision/api/auto-decision/quotes", undefined, "credit.officer");
  ok("another person's list does not hold it", !other.some((x) => x.reference === ref));
  // Print / PDF: the blob page in a new tab.
  const [popup] = await Promise.all([
    context.waitForEvent("page", { timeout: 15000 }).catch(() => null),
    page.locator(".card:has-text('Indicative quote ADQ-') button:has-text('Print / PDF')").first().click(),
  ]);
  let printed = "";
  if (popup) {
    await popup.waitForLoadState("domcontentloaded").catch(() => {});
    printed = await popup.content().catch(() => "");
  }
  ok("Print / PDF opens the server's page headed INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER",
    /INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER/.test(printed), printed.slice(0, 300));
  await context.close();

  // 4. analyst.user — no auto-decision-quote
  const a = await open("analyst.user");
  const n = (await api("GET", "/decision/api/auto-decision/quotes", undefined, "analyst.user")).length;
  await fill(a.page);
  await a.page.click('button:has-text("Get indicative quote")');
  await a.page.waitForTimeout(2500);
  const atxt = await a.page.locator(".content").innerText();
  ok("analyst.user is refused in words (auto-decision-quote)", /auto-decision-quote|not allowed|may not|refused/i.test(atxt)
    && !/Indicative quote ADQ-/.test(atxt), atxt.slice(0, 600));
  ok("...and nothing is recorded", (await api("GET", "/decision/api/auto-decision/quotes", undefined, "analyst.user")).length === n);
  await shot(a.page, "03-analyst-refused", ".content");
  await a.context.close();
}
await browser.close();
const failed = results.filter(([, c]) => !c).length;
console.log(`\n== auto_decision_quote: ${results.length - failed} passed, ${failed} failed ==`);
process.exit(failed ? 1 : 0);
