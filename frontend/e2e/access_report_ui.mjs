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
} catch (e) {
  fail++;
  console.log(`  FAIL  unexpected: ${e?.stack || e}`);
} finally {
  if (await isLocked().catch(() => false)) await gw("POST", `/config/api/auth/lockouts/${PROBE}/unlock`, { reason: "ui suite: tidy" }, ADMIN);
  await browser.close();
}
console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
