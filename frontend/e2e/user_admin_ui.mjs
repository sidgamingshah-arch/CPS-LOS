/**
 * user_admin_ui.mjs — User Administration (U4 lane d) in a browser, against the running stack and Vite. API proof:
 * scripts/e2e_user_admin.py. Not registered (run like access_report_ui.mjs).
 *   1. An access administrator opens User Administration: one page header, the tabs, the people table, no raw JSON.
 *   2. Proposes a joiner through the dialog (the reason is asked). The Changes row is PENDING, and the proposer's
 *      Approve gate states the segregation-of-duties reason before any click.
 *   3. The second administrator approves: the one-time credential dialog shows it once; Escape and the scrim do not
 *      close it; after closing it and opening the change again, the credential is nowhere on the page.
 *   4. The joiner signs in with it (typing a user name that is no demo persona): the set-password dialog is mandatory
 *      (a weak password, and one containing the user name, are refused in it), and the app opens after it.
 *   5. A leaver of a person who is still an RM of record: the readiness panel names the section and its source, and
 *      Approve shows the server's LEAVER_BLOCKED sentence in the Refused notice.
 *   6. COMPLIANCE sees People and no usable proposal gate.
 * Every person it creates (ua-ui<run>.*) ends as a leaver.
 * Usage: node e2e/user_admin_ui.mjs [screenshot dir]   (Vite on :5173, gateway on :8080)
 */
import { BASE, GW, launch, login } from "./e2e_common.mjs";
import fs from "node:fs";

const OUT = process.argv[2] || "/tmp/user-admin-ui"; fs.mkdirSync(OUT, { recursive: true });
const RUN = String(Date.now()).slice(-6);
const J = `uaui${RUN}.joiner`, BR = `uaui${RUN}.rm`;
const results = [];
const ok = (name, cond, detail = "") => { results.push([name, !!cond]); console.log(`  ${cond ? "PASS" : "FAIL"}  ${name}${cond ? "" : "  " + String(detail).slice(0, 400)}`); };

async function api(method, path, body, actor = "config.admin") {
  const r = await fetch(GW + path, { method, headers: { "Content-Type": "application/json", "X-Actor": actor }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); let j = null; try { j = t ? JSON.parse(t) : null; } catch { j = t; }
  if (!r.ok) throw new Error(`${method} ${path} ${r.status} ${t.slice(0, 300)}`);
  return j;
}
const reason = (k) => `browser suite ${k} for user administration`;
async function applyChange(body, proposer = "config.admin", approver = "config.checker") {
  const ch = await api("POST", "/config/api/users/changes", { ...body, reason: reason(body.kind) }, proposer);
  return api("POST", `/config/api/users/changes/${ch.changeRef}/approve`, {}, approver);
}

const DLG = '[role="dialog"]';
const lit = (t) => t.replace(/[()*.?+[\]{}|^$]/g, (c) => `[${c}]`);
const field = (label) => `${DLG} label.field:has(> span.lbl:text-matches("^${lit(label)}( [*])?$"))`;
const shot = async (page, name) => {
  try { await page.screenshot({ path: `${OUT}/${name}.png`, timeout: 10000 }); }
  catch (e) { console.log(`  NOTE  screenshot ${name} not taken (${String(e?.message ?? e).split("\n")[0]})`); }
};
const noRawJson = async (page) => !(await page.locator(".content").innerText()).match(/[{[]\s*"[A-Za-z]+"\s*:/);

/** Sign in by typing a user name (config.checker and a joiner are no demo persona). */
async function loginTyped(page, user, password = "Helix@2026") {
  await page.goto(`${BASE}/?nav=modules`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector('button:has-text("Sign in")', { timeout: 20000 });
  await page.getByRole("button", { name: "Use another user name" }).click();
  await page.locator("[data-typed-user]").fill(user);
  await page.locator('input[type="password"]').first().fill(password);
  await page.locator('button:has-text("Sign in")').first().click();
}

const { browser } = await launch();
let initialPassword = null;
try {
  // ---- 1. the screen
  const adminCtx = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const admin = await adminCtx.newPage();
  await login(admin, "config.admin");
  await admin.goto(`${BASE}/#/useradmin`);
  await admin.waitForSelector("[data-user-admin]", { timeout: 25000 });
  await admin.waitForSelector("#user-admin-people, [data-table-id='user-admin-people'], table", { timeout: 25000 });
  ok("1 one page header on the screen", await admin.locator(".content .page-header").count() === 1);
  ok("1 the People and Changes tabs", (await admin.getByRole("tab").allInnerTexts()).join("|").includes("People")
    && (await admin.getByRole("tab").allInnerTexts()).join("|").includes("Changes"));
  // Round 2 (docs-17): the rows themselves, the reader's own included — not a name anywhere on the page.
  const cellOf = (k) => admin.locator(`tr:has(td:text-is("${k}"))`);
  ok("1 the people table's rows include config.admin (the reader) and config.checker",
    (await cellOf("config.admin").count()) >= 1 && (await cellOf("config.checker").count()) >= 1);
  ok("1 no raw JSON on the screen", await noRawJson(admin));
  await shot(admin, "01-people");

  // ---- 2. propose a joiner through the dialog
  await admin.getByRole("button", { name: "New joiner" }).click();
  await admin.waitForSelector(`${DLG} .lbl`, { timeout: 15000 });
  ok("2 the joiner dialog asks for a reason", await admin.locator(field("Reason")).count() === 1);
  await admin.locator(`${field("User key")} input`).fill(J);
  await admin.locator(`${field("Display name")} input`).fill(`UI Joiner ${RUN}`);
  await admin.locator(`${field("Roles")} input`).fill("ANALYST");
  await admin.locator(`${field("Reason")} textarea`).fill(reason("joiner"));
  await admin.locator(`${DLG} button:has-text("Propose")`).click();
  await admin.waitForTimeout(1500);
  await admin.getByRole("tab", { name: "Changes" }).click();
  const row = admin.locator("tr", { hasText: J }).first();
  await row.waitFor({ timeout: 15000 });
  ok("2 the Changes row is PENDING", (await row.innerText()).includes("PENDING") || /pending/i.test(await row.innerText()),
    await row.innerText());
  await row.click();
  await admin.waitForSelector('button:has-text("Approve")', { timeout: 15000 });
  const gate = admin.locator(".gate-btn", { has: admin.locator('button:has-text("Approve")') }).first();
  const gateText = await gate.innerText();
  ok("2 the proposer's Approve is blocked and states the SoD reason before any click",
    await admin.locator('button:has-text("Approve")').first().isDisabled() && /You proposed this change/.test(gateText), gateText);
  await shot(admin, "02-pending-change");

  // ---- 3. the second administrator approves: the credential once
  const chkCtx = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const chk = await chkCtx.newPage();
  await loginTyped(chk, "config.checker");
  await chk.waitForSelector(".topbar", { timeout: 25000 });
  await chk.goto(`${BASE}/#/useradmin`);
  await chk.waitForSelector("[data-user-admin]", { timeout: 25000 });
  await chk.getByRole("tab", { name: "Changes" }).click();
  await chk.locator("tr", { hasText: J }).first().click();
  await chk.locator('button:has-text("Approve")').first().click();
  await chk.locator(`${DLG} button:has-text("Approve")`).last().click();
  await chk.waitForSelector("[data-one-time-credential]", { timeout: 20000 });
  initialPassword = (await chk.locator("[data-initial-password]").innerText()).trim();
  ok("3 the one-time credential dialog shows the initial password", initialPassword.length >= 16, initialPassword.length);
  await shot(chk, "03-credential");
  // Round 2 (docs-7): the dialog is not dismissable — Escape and the scrim do nothing; only the button closes it.
  await chk.keyboard.press("Escape");
  await chk.waitForTimeout(400);
  const scrim = chk.locator(".qc-scrim").first();
  if (await scrim.count()) await scrim.click({ position: { x: 5, y: 5 }, force: true });
  await chk.waitForTimeout(400);
  ok("3 Escape and a click on the scrim leave the credential dialog open",
    (await chk.locator("[data-one-time-credential]").count()) === 1 && (await chk.locator(".qc-close").count()) === 0);
  await chk.getByRole("button", { name: "I have handed it over" }).click();
  await chk.waitForSelector("[data-one-time-credential]", { state: "detached", timeout: 10000 });
  await chk.locator("tr", { hasText: J }).first().click();
  await chk.waitForTimeout(1500);
  const html = await chk.content();
  ok("3 after closing and reopening the change the credential is nowhere on the page", !html.includes(initialPassword));
  const ss = await chk.evaluate(() => JSON.stringify({ ...sessionStorage }) + JSON.stringify({ ...localStorage }));
  ok("3 the credential is in neither sessionStorage nor localStorage", !ss.includes(initialPassword));

  // ---- 4. the joiner signs in: the set-password dialog first
  const jCtx = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const jp = await jCtx.newPage();
  await loginTyped(jp, J, initialPassword);
  await jp.waitForSelector("[data-set-password]", { timeout: 20000 });
  ok("4 the set-password dialog opens before the app", await jp.locator(".topbar").count() === 0);
  const NEW = `Ui-${RUN}-Chosen-Passphrase`;
  const pw = jp.locator('[data-set-password] input[type="password"]');
  await pw.nth(1).fill("short");
  await pw.nth(2).fill("short");
  await jp.locator('[data-set-password] button:has-text("Set password")').click();
  await shot(jp, "04a-weak");
  ok("4 a weak password is refused in the dialog", (await jp.locator("[data-set-password] [role=alert]").count()) > 0,
    (await jp.locator("body").innerText()).slice(0, 600));
  // Round 2 (docs-8): a strong password containing the user name is refused by the SERVER; the dialog stays.
  const withKey = `Xy-${J}-2026!`;
  await pw.nth(1).fill(withKey);
  await pw.nth(2).fill(withKey);
  await jp.locator('[data-set-password] button:has-text("Set password")').click();
  await jp.waitForTimeout(1500);
  const alert4b = (await jp.locator("[data-set-password] [role=alert]").allInnerTexts()).join(" ");
  ok("4b a password containing the user name is refused in the dialog, which stays open over no app",
    alert4b.includes("must not contain your username") && (await jp.locator("[data-set-password]").count()) === 1
      && (await jp.locator(".topbar").count()) === 0, alert4b);
  await pw.nth(1).fill(NEW);
  await pw.nth(2).fill(NEW);
  await jp.locator('[data-set-password] button:has-text("Set password")').click();
  await jp.waitForSelector(".topbar", { timeout: 25000 });
  ok("4 the app opens after the password is set", await jp.locator(".topbar").count() >= 1);
  const ss2 = await jp.evaluate(() => JSON.stringify({ ...sessionStorage }) + JSON.stringify({ ...localStorage }));
  ok("4 neither password is kept in the browser's storage", !ss2.includes(initialPassword) && !ss2.includes(NEW));
  await shot(jp, "04-joiner-signed-in");

  // ---- 5. a leaver with a blocker
  await applyChange({ kind: "JOINER", actorKey: BR, displayName: `UI RM ${RUN}`, roles: ["RM"], login: false });
  const cp = await api("POST", "/counterparty/api/counterparties", {
    legalName: `UA UI ${RUN} Ltd`, legalForm: "PRIVATE_LTD", registrationNo: `UAUI${RUN}`, jurisdiction: "IN-RBI",
    segment: "MID_CORPORATE", sector: "MANUFACTURING", country: "IN", listedEntity: false, regulatedFi: false, pep: false,
    adverseMedia: false, highRiskJurisdiction: false, complexOwnership: false, rmId: BR }, "rm.user");
  const lv = await api("POST", "/config/api/users/changes", { kind: "LEAVER", actorKey: BR, reason: reason("leaver") });
  await chk.reload();
  await chk.waitForSelector("[data-user-admin]", { timeout: 25000 });
  await chk.getByRole("tab", { name: "Changes" }).click();
  await chk.locator("tr", { hasText: BR }).first().click();
  await chk.waitForSelector("[data-leaver-readiness]", { timeout: 20000 });
  const rtxt = await chk.locator("[data-leaver-readiness]").innerText();
  ok("5 the readiness panel names the RM-of-record section, its source and the counterparty",
    /Rm of record|RM of record/i.test(rtxt) && rtxt.includes("counterparty-service") && rtxt.includes(cp.reference), rtxt.slice(0, 400));
  await chk.locator('button:has-text("Approve")').first().click();
  await chk.locator(`${DLG} button:has-text("Approve")`).last().click();
  await chk.waitForTimeout(2500);
  const body5 = await chk.locator("body").innerText();
  // Round 2 (docs-6): the server's own sentence in the Refused notice, never the generic "Already decided" copy.
  const refused5 = (await chk.locator("[data-refused]").allInnerTexts()).join(" ").trim();
  ok("5 Approve shows the server's LEAVER_BLOCKED sentence in the Refused notice, no 'Already decided'",
    refused5.startsWith("LEAVER_BLOCKED") && !body5.includes("Already decided"), refused5.slice(0, 300) || body5.slice(0, 300));
  await shot(chk, "05-leaver-blocked");
  // clear the blocker with its own act and let the leaver through
  const res = await api("POST", "/counterparty/api/initiation/ownership/reassign-book",
    { fromRm: BR, toRm: "rm.user", reason: "RM_LEFT_ORGANISATION", note: "browser suite" }, "rm.head");
  await api("POST", `/counterparty/api/initiation/ownership/batch/${res.batchRef}/decision?accept=true`, undefined, "rm.user");
  await api("POST", `/config/api/users/changes/${lv.changeRef}/approve`, {}, "config.checker");

  // ---- 6. compliance reads, cannot propose
  const cCtx = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const cpg = await cCtx.newPage();
  await login(cpg, "compliance.officer");
  await cpg.goto(`${BASE}/#/useradmin`);
  await cpg.waitForSelector("[data-user-admin]", { timeout: 25000 });
  await cpg.waitForTimeout(1500);
  ok("6 compliance sees the people", (await cpg.locator(".content").innerText()).includes("config.checker"));
  const ng = cpg.getByRole("button", { name: "New joiner" });
  ok("6 compliance's New joiner gate is blocked with its reason", await ng.isDisabled()
    && (await cpg.locator(".content").innerText()).includes("Only an access administrator"));
  await shot(cpg, "06-compliance");
} catch (e) {
  ok("the run completed", false, e?.stack ?? e);
} finally {
  // every ua-ui person ends as a leaver, checked (round 4, ND8). config.checker approved J's joiner, which has a
  // login, so it holds J's credential custody: it proposes J's leaver and config.admin approves it (as e2e_user_admin
  // D19). BR was joined without a login: no custody, today's pair.
  const history = async (k) => { const h = await api("GET", `/config/api/masters/ACTOR_ROLE/${k}/history`); return Array.isArray(h) ? h : []; };
  for (const [k, pair] of [[J, ["config.checker", "config.admin"]], [BR, ["config.admin", "config.checker"]]]) {
    try {
      let h = await history(k);
      let answer = null;
      if (h.length && (h[0].payload?.roles ?? []).length) {
        answer = await applyChange({ kind: "LEAVER", actorKey: k }, ...pair);
        h = await history(k);
      }
      ok(`cleanup: ${k} ends as a leaver`, !h.length || !(h[0].payload?.roles ?? []).length, JSON.stringify(h[0]?.payload ?? null));
      if (k === J && answer) ok(`cleanup: ${k}'s login is DISABLED`, answer?.outcome?.login === "DISABLED", JSON.stringify(answer?.outcome ?? null));
    } catch (e) { ok(`cleanup: ${k} ends as a leaver`, false, String(e?.message ?? e).split("\n")[0]); }
  }
  await browser.close();
}
const failed = results.filter((r) => !r[1]).length;
console.log(`\n== user_admin_ui: ${results.length - failed} passed, ${failed} failed ==`);
process.exit(failed ? 1 : 0);
