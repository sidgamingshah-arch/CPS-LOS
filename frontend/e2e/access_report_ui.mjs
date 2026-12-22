#!/usr/bin/env node
/**
 * User Access & Activity on screen (Theme R), against a running Vite (:5173) and stack (:8080).
 *
 *  1. An access administrator opens the screen: one page header titled "User Access & Activity", the people table
 *     lists the administrator with their roles, a last sign-in and an account status chip; no raw JSON on screen.
 *  2. A locked account (the probe, locked here by five wrong passwords through the gateway) shows LOCKED on the
 *     lockouts tab with an Unlock gate; the gate asks for a reason in the confirm dialog, the unlock lands, and the
 *     API agrees the account is no longer locked.
 *  3. Sign-in events show the lock and the unlock with a source address; no password anywhere on the page.
 *  4. API clients: the tab renders (an empty registry or a table).
 *  5. A service whose trail could not be read (the report's answer stubbed in the browser, so no service has to be
 *     stopped): the activity line counts it ("Not complete — 1 service could not be read"), the "Some activity is not
 *     stated" notice names it with its reason and names no service that WAS read, and the acts read "(incomplete)".
 */
import { BASE, GW, launch, login, gotoView, gw } from "./e2e_common.mjs";

const ADMIN = "config.admin", PROBE = "security.probe", WRONG = "Wrong-Password-ui-9Z";
let pass = 0, fail = 0;
const check = (name, ok, detail = "") => {
  if (ok) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}  ${String(detail).slice(0, 400)}`); }
};
const loginApi = (username, password) => fetch(GW + "/config/api/auth/login", {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username, password }),
}).then((r) => r.status);
const isLocked = async () => {
  const r = await gw("GET", "/config/api/auth/lockouts", undefined, ADMIN);
  return (r.data?.lockouts ?? []).some((l) => l.username === PROBE && l.locked);
};

const { browser, page } = await launch();
try {
  if (await isLocked()) await gw("POST", `/config/api/auth/lockouts/${PROBE}/unlock`, { reason: "ui suite: clean slate" }, ADMIN);
  await loginApi(PROBE, "Helix@2026");   // reset the probe's failure count

  console.log("== 1. the screen ==");
  await login(page, ADMIN);
  let v = await gotoView(page, "accessreport", "User Access & Activity");
  if (!v.h1.length) {   // a cold Vite compiles the screen on first request: give it one more load
    await page.waitForSelector("[data-access-report]", { timeout: 60000 }).catch(() => {});
    v = await gotoView(page, "accessreport", "User Access & Activity");
  }
  check("one page header titled User Access & Activity", v.h1.length === 1 && v.h1[0] === "User Access & Activity", JSON.stringify(v.h1));
  await page.waitForSelector('[data-access-report] table tbody tr', { timeout: 20000 });
  // On a stack that has run the regression the directory holds hundreds of principals, so the administrator can be
  // past the table's first page: narrow the table to them through its own search box.
  const search = page.locator("[data-access-report] .dt-search-input").first();
  if (await search.count()) { await search.fill(ADMIN); await page.waitForTimeout(400); }
  const people = await page.locator("[data-access-report]").innerText();
  check("the administrator is listed with their role", people.includes(ADMIN) && /Access Admin/i.test(people), people.slice(0, 300));
  check("account status chips render", (await page.locator("[data-access-report] .chip, [data-access-report] [class*=status]").count()) > 0);
  check("no raw JSON on screen", !/[{[]\s*"[a-zA-Z]+"\s*:/.test(people));

  console.log("== 2. lock, then unlock through the gate ==");
  for (let i = 0; i < 5; i++) await loginApi(PROBE, WRONG + i);
  check("the probe is locked (API)", await isLocked());
  await page.click('[role="tab"]:has-text("Sign-in lockouts"), button:has-text("Sign-in lockouts")');
  await page.waitForSelector(`[data-access-report] tr:has-text("${PROBE}")`, { timeout: 15000 });
  const row = page.locator(`[data-access-report] tr:has-text("${PROBE}")`);
  check("the lockouts tab shows the probe LOCKED", /LOCKED/i.test(await row.innerText()), await row.innerText());
  await row.locator('button:has-text("Unlock")').click();
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
  const dlg = await page.locator('[role="dialog"]').innerText();
  check("the confirm dialog asks for a reason", /Reason/.test(dlg), dlg.slice(0, 300));
  await page.fill('[role="dialog"] textarea', "ui suite: the probe confirmed the attempts were theirs");
  await page.click('[role="dialog"] button:has-text("Unlock")');
  let unlocked = false;
  for (let i = 0; i < 40 && !unlocked; i++) { unlocked = !(await isLocked()); if (!unlocked) await page.waitForTimeout(250); }
  check("the unlock landed (API)", unlocked);

  console.log("== 3. sign-in events ==");
  await page.click('[role="tab"]:has-text("Sign-in events"), button:has-text("Sign-in events")');
  await page.waitForSelector('[data-access-report] table tbody tr', { timeout: 15000 });
  const ev = await page.locator("[data-access-report]").innerText();
  check("the lock and the unlock are listed", /Account locked/i.test(ev) && /Account unlocked/i.test(ev), ev.slice(0, 400));
  check("no password on the page", !ev.includes(WRONG) && !ev.includes("Helix@2026"));

  console.log("== 4. API clients ==");
  await page.click('[role="tab"]:has-text("API clients"), button:has-text("API clients")');
  await page.waitForTimeout(1200);
  const cl = await page.locator("[data-access-report]").innerText();
  check("the API clients tab renders", /API clients/.test(cl) && !/Couldn't read/.test(cl), cl.slice(0, 300));

  console.log("== 5. a service whose trail could not be read (stubbed answer) ==");
  // The report as config-service answers it when one service's /api/audit/actors cannot be read: every source carries
  // `read` (what was read), and only `state` says whether it was (AccessReportService.source).
  const UNREAD_REASON = "could not be read (ResourceAccessException); its acts are not counted";
  const stub = {
    asOf: "2026-12-22T10:00:00Z", since: "2026-11-22T10:00:00Z", windowDays: 30, principals: 1, lockedAccounts: 0,
    activityComplete: false,
    sources: [
      { service: "config-service", state: "READ", read: "in-process" },
      { service: "decision-service", state: "READ", read: "/api/audit/actors" },
      { service: "limit-service", state: "NOT_STATED", read: "/api/audit/actors", reason: UNREAD_REASON },
    ],
    rows: [{ actor: ADMIN, displayName: "Config Admin", roles: ["ACCESS_ADMIN"], principalKind: "HUMAN", inDirectory: true,
      apiClient: false, canSignIn: true, username: ADMIN, lastLoginAt: "2026-12-22T09:00:00Z", failedSignInsInWindow: 0,
      locked: false, acts: 4, actsComplete: false, actsByService: { "config-service": 4 }, lastActAt: "2026-12-22T09:30:00Z" }],
  };
  const cors = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "GET,OPTIONS" };
  const isReport = (u) => u.pathname === "/config/api/access-report";
  const answer = (route) => route.request().method() === "OPTIONS"
    ? route.fulfill({ status: 204, headers: cors })
    : route.fulfill({ status: 200, headers: { ...cors, "content-type": "application/json" }, body: JSON.stringify(stub) });
  await page.route(isReport, answer);
  try {
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("[data-access-report]", { timeout: 30000 });
    await page.click('[role="tab"]:has-text("People & roles"), button:has-text("People & roles")').catch(() => {});
    await page.waitForFunction(() => /Some activity is not stated/.test(document.querySelector("[data-access-report]")?.textContent ?? ""),
      undefined, { timeout: 20000 }).catch(() => {});
    const ns = await page.locator("[data-access-report]").innerText();
    check("the activity line counts the unread service: Not complete — 1 service could not be read",
      /Not complete — 1 service could not be read/.test(ns), ns.slice(0, 500));
    check("the 'Some activity is not stated' notice renders", /Some activity is not stated/.test(ns), ns.slice(0, 500));
    const notice = await page.locator("[data-access-report] .notice", { hasText: "Some activity is not stated" }).first()
      .innerText().catch(() => "");
    check("the notice names the unread service with its reason", notice.includes("limit-service") && notice.includes(UNREAD_REASON), notice.slice(0, 400));
    check("the notice names no service that was read", !/config-service|decision-service/.test(notice), notice.slice(0, 400));
    check("the acts read as incomplete", /4 \(incomplete\)/.test(ns), ns.slice(0, 600));
  } finally {
    await page.unroute(isReport, answer);
  }
} catch (e) {
  fail++;
  console.log(`  FAIL  unexpected: ${e?.stack || e}`);
} finally {
  if (await isLocked().catch(() => false)) await gw("POST", `/config/api/auth/lockouts/${PROBE}/unlock`, { reason: "ui suite: tidy" }, ADMIN);
  await browser.close();
}
console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
