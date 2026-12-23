#!/usr/bin/env node
/**
 * Automated Decision Monitoring on screen (BDB H.5), against a running Vite (:5173) and stack (:8080).
 *
 *  1. cro opens the screen: one page header carrying the det lane, the DETERMINISTIC · POLICY badge, NO AI badge, no
 *     raw JSON, and the Kill switch / QA queue / Monitoring / Drift cards; every rate cell reads "… of …" or Not stated;
 *     the override / appeal rates render the server's statement, and the deals a control referred are stated apart.
 *  2. credit.officer opens it (an item of the CREDIT_OFFICER scope): the suspend gates are disabled with their reason.
 *  3. cro suspends every lane through the dialog (a reason is required); the server records ALL suspended by cro and the
 *     screen says Suspended. cro requests the resumption; cro's own Approve… is disabled naming the rule.
 *  4. credit.head approves it through the dialog: the server records ALL lifted, maker cro, checker credit.head.
 *  5. The QA queue: each row's deal is a link to the Deal Workspace (needs a sampled decision on the stack — run
 *     scripts/e2e_auto_decision_monitoring.py first; with none the check says so and is not counted).
 * Whatever happens, the suite leaves no ALL suspension it pulled.
 */
import { BASE, launch, login, gotoView, gw } from "./e2e_common.mjs";

const VIEW = "autodecisionmonitor", LABEL = "Automated Decision Monitoring";
let pass = 0, fail = 0;
const check = (name, ok, detail = "") => {
  if (ok) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}  ${String(detail).slice(0, 400)}`); }
};
const control = async () => (await gw("GET", "/decision/api/auto-decision/control")).data ?? {};
const allRow = async () => ((await control()).active ?? []).find((r) => r.recordKey === "ALL");

async function open(browser, actor) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await ctx.newPage();
  await login(page, actor);
  await gotoView(page, VIEW, LABEL);
  await page.waitForSelector("#kill-switch", { timeout: 20000 });
  await page.waitForTimeout(800);
  return { ctx, page };
}
async function gateState(page, text, scope = "#kill-switch") {
  const btn = page.locator(`${scope} button:has-text("${text}")`).first();
  const disabled = await btn.isDisabled();
  const reason = await page.locator(`${scope} .gate-btn:has(button:has-text("${text}")) .gate-reason`).first().innerText().catch(() => "");
  return { disabled, reason };
}
async function confirmDialog(page, button, reason) {
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
  await page.locator('[role="dialog"] textarea').first().fill(reason);
  await page.click(`[role="dialog"] button:has-text("${button}")`);
  await page.waitForSelector('[role="dialog"]', { state: "detached", timeout: 15000 });
  await page.waitForTimeout(1200);
}

const { browser } = await launch();
let pulledAll = false;
try {
  if ((await allRow())?.suspended) throw new Error("ALL is already suspended on this stack; lift it before running this suite");

  console.log("== 1. cro: the screen's contract ==");
  const { ctx: c1, page } = await open(browser, "cro");
  const facts = await page.evaluate(() => ({
    headers: document.querySelectorAll(".content .page-header").length,
    lanes: document.querySelector(".content .page-header")?.getAttribute("data-lanes") ?? "",
    det: Array.from(document.querySelectorAll('.content [data-lane="det"]')).map((e) => e.textContent?.trim()),
    ai: document.querySelectorAll('.content [data-lane="ai"]').length,
    pre: document.querySelectorAll(".content pre").length,
    cards: ["kill-switch", "qa-queue", "monitoring", "drift"].filter((id) => document.getElementById(id)),
    text: document.querySelector(".content")?.innerText ?? "",
  }));
  check("one page header, carrying the det lane", facts.headers === 1 && facts.lanes.includes("det"), facts);
  check("the DETERMINISTIC · POLICY badge is shown", facts.det.some((t) => t === "DETERMINISTIC · POLICY"), facts.det);
  check("no AI badge anywhere on the screen", facts.ai === 0, facts.ai);
  check("no raw JSON (no <pre>, no braces dump)", facts.pre === 0 && !/\{"|":\s*\{/.test(facts.text), facts.text.slice(0, 200));
  check("the four cards render", facts.cards.length === 4, facts.cards);
  const rates = await page.locator("#monitoring td").allInnerTexts();
  const pct = rates.filter((t) => /%/.test(t));
  check("every percentage states its numerator and denominator", pct.every((t) => / of \d+/.test(t)), pct.slice(0, 5));
  // The override / appeal rates (BDB H.4 reversals over the period's automated declines) render the server's own
  // statement: "n of d" when stated, "Not stated — <reason>" only with no automated decline to reverse.
  const read = (await gw("GET", "/decision/api/auto-decision/monitoring")).data ?? {};
  const kv = await page.evaluate(() => Object.fromEntries(Array.from(document.querySelectorAll("#monitoring .kv .k"))
    .map((k) => [k.textContent?.trim() ?? "", k.nextElementSibling?.textContent?.trim() ?? ""])));
  // The screen names the two override rates apart (W3 lane b: automated approvals can be overridden too); each cell
  // must render ITS server rate, so a swapped or missing cell fails.
  for (const [label, key] of [["Override rate (declines)", "overrides"], ["Override rate (approvals)", "approvalOverrides"],
    ["Appeal rate", "appeals"]]) {
    const x = read[key] ?? {}, cell = String(kv[label] ?? "");
    const ok = x.status === "NOT_STATED" ? cell.startsWith("Not stated") && !!x.reason && cell.includes(x.reason)
      : x.status === "STATED" && cell.includes(`${x.numerator} of ${x.denominator}`);
    check(`${label} renders the server's rate (${x.status} ${x.numerator ?? ""} of ${x.denominator ?? ""})`, ok && !!cell,
      JSON.stringify({ cell, status: x.status, numerator: x.numerator, denominator: x.denominator }));
  }
  check("no claim that the override / appeal records are not integrated", !/not integrated/i.test(facts.text), facts.text.slice(0, 400));
  const reg = read.referredByRegister ?? {}, regCell = String(kv["Referred by a control (not counted in the rates)"] ?? "");
  check("the deals a control referred are stated apart, in words",
    reg.count === 0 ? regCell === "None" : regCell.startsWith(String(reg.count)) && !/SUSPENDED|REASON_CODE/.test(regCell),
    { regCell, reg });
  await c1.close();

  console.log("== 2. credit.officer: reaches the screen, cannot pull the switch ==");
  const { ctx: c2, page: p2 } = await open(browser, "credit.officer");
  const g = await gateState(p2, "Suspend every lane");
  check("Suspend every lane… is disabled for a credit officer, with the reason", g.disabled && /CRO|CREDIT_HEAD/.test(g.reason), g);
  await c2.close();

  console.log("== 3. cro suspends every lane, requests the resumption ==");
  const { ctx: c3, page: p3 } = await open(browser, "cro");
  const g3 = await gateState(p3, "Suspend every lane");
  check("Suspend every lane… is open to cro", !g3.disabled, g3);
  await p3.click('button:has-text("Suspend every lane")');
  await p3.waitForSelector('[role="dialog"]', { timeout: 10000 });
  check("the dialog's Suspend now is disabled until a reason is given",
    await p3.locator('[role="dialog"] button:has-text("Suspend now")').isDisabled());
  await p3.locator('[role="dialog"] textarea').first().fill("browser e2e: suspend every automated lane");
  await p3.click('[role="dialog"] button:has-text("Suspend now")');
  await p3.waitForSelector('[role="dialog"]', { state: "detached", timeout: 15000 });
  await p3.waitForTimeout(1500);
  const a = await allRow();
  pulledAll = !!a?.suspended;
  check("the server records ALL suspended by cro", a?.suspended === true && a?.maker === "cro", a);
  check("the screen says Suspended", /Suspended/.test(await p3.locator("#kill-switch").innerText()));
  await p3.click('#kill-switch button:has-text("Request resumption")');
  await confirmDialog(p3, "Request resumption", "browser e2e: resume every lane");
  const pend = ((await control()).pendingResumptions ?? []).find((r) => r.recordKey === "ALL");
  check("a resumption by cro is pending", pend?.maker === "cro", pend);
  await p3.reload(); await p3.waitForSelector("#kill-switch"); await p3.waitForTimeout(1200);
  const own = await gateState(p3, "Approve");
  check("cro's own Approve… is disabled naming the rule", own.disabled && /different person/.test(own.reason), own);
  await c3.close();

  console.log("== 4. credit.head approves the resumption ==");
  const { ctx: c4, page: p4 } = await open(browser, "credit.head");
  const ap = await gateState(p4, "Approve");
  check("Approve… is open to credit.head", !ap.disabled, ap);
  await p4.click('#kill-switch button:has-text("Approve")');
  await confirmDialog(p4, "Approve resumption", "browser e2e: approved");
  const b = await allRow();
  pulledAll = !!b?.suspended;
  check("the server records ALL lifted, maker cro, checker credit.head",
    b?.suspended === false && b?.maker === "cro" && b?.checker === "credit.head", b);
  await c4.close();

  console.log("== 5. the QA queue links each deal to the Deal Workspace ==");
  const queue = (await gw("GET", "/decision/api/auto-decision/qa?status=OPEN")).data ?? [];
  if (!queue.length) {
    console.log("  NOTE  no sampled decision is OPEN on this stack — run scripts/e2e_auto_decision_monitoring.py first (not counted)");
  } else {
    const { ctx: c5, page: p5 } = await open(browser, "credit.officer");
    await p5.waitForSelector("#qa-queue a", { timeout: 15000 });
    const href = await p5.locator("#qa-queue a").first().getAttribute("href");
    check("the QA row's deal opens the Deal Workspace", /#\/workspace\/HLX-/.test(String(href)), href);
    const rowText = await p5.locator("#qa-queue tbody tr").first().innerText();
    const q0 = queue.find((r) => rowText.includes(r.applicationReference)) ?? queue[0];
    check("the QA row shows its decision number, policy and why it was sampled (computed cells are not blank)",
      rowText.includes(`#${q0.decisionId}`) && rowText.includes(String(q0.packCode)) && /sampled: score/.test(rowText), rowText);
    const conf = await gateState(p5, "Confirm", "#qa-queue");
    check("Confirm… is open to a credit officer", !conf.disabled, conf);
    await c5.close();
  }
} catch (e) {
  check("the suite ran to completion", false, e?.stack ?? e);
} finally {
  if (pulledAll) {
    const st = await control();
    let p = (st.pendingResumptions ?? []).find((r) => r.recordKey === "ALL");
    if (!p) p = (await gw("POST", "/decision/api/auto-decision/control/resume-requests", { recordKey: "ALL", reason: "browser e2e cleanup" }, "cro")).data;
    await gw("POST", `/decision/api/auto-decision/control/resume-requests/${p?.id}/approve`, { comment: "browser e2e cleanup" },
      p?.maker === "credit.head" ? "cro" : "credit.head");
  }
  await browser.close();
}
console.log(`\n== auto_decision_monitoring: ${pass} passed, ${fail} failed ==`);
process.exit(fail ? 1 : 0);
