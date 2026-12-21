#!/usr/bin/env node
/**
 * ENG-06 — the one QueryClient, keyed shared reads and the sign-in-again dialog. STACK-FREE: a private Vite dev server
 * on an OS-assigned port, Chromium, and a fake gateway answered inside the browser (stackfree_common.mjs).
 *
 *   A. useAsync on the QueryClient keeps its contract: null until the first answer; a deps change reads again and
 *      keeps the previous answer meanwhile; reload() reads again; a failed re-read keeps the data and states the error
 *      and HTTP status; a re-render with the same deps reads nothing; an `undefined` answer is allowed.
 *   B. Shared keyed reads: two forms on screen read ONE field policy, two lists ONE PII policy; a remount within the
 *      fresh window reads nothing again; the PII policy is keyed by the identity — actor B reads its own, never A's.
 *   C. A 401 on a normal call: SESSION_REFUSED_EVENT with the path, no reload, the refused token is not sent again,
 *      unsent input is kept; signing in again refetches the query with the new token.
 *   D. The real app: signed in, text typed in a page field; the gateway then refuses the token → the sign-in-again
 *      dialog opens OVER the page (no reload, the text still there); signing in again closes it and the reads resume
 *      with the new bearer; signing in as someone else instead reloads the tab clean as that person.
 *
 *   node e2e/stackfree_query.mjs      (npm run e2e:stackfree:query)
 */
import { startVite, launchBrowser, fakeGateway, reporter, until } from "./stackfree_common.mjs";

const R = reporter("stack-free query + session suite");
const vite = await startVite();
const browser = await launchBrowser();
const harness = (s, extra = "") => `${vite.base}/e2e/stackfree/harness.html?s=${s}${extra}`;

try {
  /* ================================================================== A. useAsync */
  R.section("A. useAsync on the QueryClient");
  {
    const context = await browser.newContext();
    let n = 0, failNext = false, delay = 0;
    const log = await fakeGateway(context, async (req) => {
      if (req.path !== "/t/echo") return;
      if (delay) await new Promise((r) => setTimeout(r, delay));
      const d = new URLSearchParams(req.query).get("d");
      if (failNext) { failNext = false; return { status: 409, json: { status: 409, message: "harness refusal" } }; }
      return { status: 200, json: { d, n: ++n } };
    });
    const page = await context.newPage();
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    await page.goto(harness("query"));
    await until(page, () => document.querySelector("#q-state")?.textContent === "a#1");
    const st = () => page.evaluate(() => ({ ...window.__q }));
    R.check("the first answer lands (data a#1, loading false, no error)", (await st()).loading === false && (await st()).error === null, JSON.stringify(await st()));
    R.check("StrictMode's double mount reads once (one request)", log.filter((r) => r.path === "/t/echo").length === 1, log.length);
    await page.click("#rerender"); await page.waitForTimeout(250);
    R.check("a re-render with the same deps reads nothing", log.filter((r) => r.path === "/t/echo").length === 1);
    delay = 400;
    await page.click("#dep-b");
    await page.waitForTimeout(120);
    const mid = await st();
    R.check("a deps change reads again, keeping the previous answer while it is in flight (loading true, data a#1)",
      mid.loading === true && mid.data?.d === "a", JSON.stringify(mid));
    await until(page, () => document.querySelector("#q-state")?.textContent === "b#2");
    delay = 0;
    await page.click("#reload");
    await until(page, () => document.querySelector("#q-state")?.textContent === "b#3");
    R.check("reload() reads again with the same deps", log.filter((r) => r.path === "/t/echo").length === 3);
    failNext = true;
    await page.click("#reload");
    await until(page, () => document.querySelector("#q-state")?.getAttribute("data-status") === "409");
    const afterErr = await st();
    R.check("a failed re-read keeps the data and states the error + HTTP status", afterErr.data?.n === 3 && /echo failed/.test(afterErr.error ?? "") && afterErr.errorStatus === 409 && afterErr.loading === false,
      JSON.stringify(afterErr));
    await page.click("#reload");
    await until(page, () => document.querySelector("#q-state")?.textContent === "b#4");
    R.check("a success clears the error", (await st()).error === null && (await st()).errorStatus === null);
    R.check("an undefined answer is allowed (data null, settled)", (await st()).undefinedData == null && (await st()).undefinedLoading === false);
    R.check("no page error", errors.length === 0, errors.join(" | "));
    await context.close();
  }

  /* ================================================================== B. shared keyed reads */
  R.section("B. shared keyed reads");
  {
    const context = await browser.newContext();
    const log = await fakeGateway(context, (req) => {
      if (req.path === "/origination/api/field-policy/FACILITY") return { json: { formKey: "FACILITY", fields: [{ field: "amount" }, { field: "currency" }] } };
      if (req.path === "/config/api/masters/PII_MASKING_POLICY/DEFAULT") {
        const keep = req.auth === "Bearer tok-b" ? 2 : 4;
        return { json: { payload: { identifiers: [{ kind: "PAN", fields: ["pan"], keepLast: keep }], unmaskedRoles: [] } } };
      }
    });
    const page = await context.newPage();
    await page.goto(harness("shared", "&token=tok-a"));
    await until(page, () => document.querySelector("#fp-1")?.textContent === "amount,currency" && document.querySelector("#pii-1")?.textContent === "4");
    const count = (p) => log.filter((r) => r.path === p).length;
    R.check("two forms on screen read the FACILITY field policy ONCE", count("/origination/api/field-policy/FACILITY") === 1 && (await page.textContent("#fp-2")) === "amount,currency",
      count("/origination/api/field-policy/FACILITY"));
    R.check("two lists read the PII masking policy ONCE (governed, MASTER)", count("/config/api/masters/PII_MASKING_POLICY/DEFAULT") === 1
      && (await page.getAttribute("#pii-2", "data-source")) === "MASTER");
    await page.click("#remount"); await page.waitForTimeout(300);
    R.check("a remount reads neither again (the keyed answers are shared, not per screen)",
      count("/origination/api/field-policy/FACILITY") === 1 && count("/config/api/masters/PII_MASKING_POLICY/DEFAULT") === 1);
    await page.click("#as-b");
    await until(page, () => document.querySelector("#pii-1")?.textContent === "2");
    const piiReqs = log.filter((r) => r.path === "/config/api/masters/PII_MASKING_POLICY/DEFAULT");
    R.check("identity B reads its OWN PII policy (a new keyed read with B's token), never A's cached answer",
      piiReqs.length === 2 && piiReqs[1].auth === "Bearer tok-b" && (await page.textContent("#pii-2")) === "2", JSON.stringify(piiReqs.map((r) => r.auth)));
    R.check("...while the identity-free field policy is not re-read", count("/origination/api/field-policy/FACILITY") === 1);
    await context.close();
  }

  /* ================================================================== C. a refused session at the api layer */
  R.section("C. a 401 on a normal call");
  {
    const context = await browser.newContext();
    const log = await fakeGateway(context, (req) => {
      if (req.path === "/config/api/masters/HARNESS_TYPE") {
        return req.auth === "Bearer tok-fresh" ? { json: [{ id: 1 }, { id: 2 }] } : { status: 401, json: { status: 401, message: "token refused" } };
      }
    });
    const page = await context.newPage();
    await page.goto(harness("refused", "&token=tok-old"));
    await until(page, () => document.querySelector("#r-state")?.getAttribute("data-status") === "401");
    const marker = await page.evaluate(() => window.__marker);
    await page.fill("#draft", "unsent words");
    const refused = await page.evaluate(() => window.__refused ?? []);
    R.check("the 401 fires SESSION_REFUSED_EVENT naming the path", refused.length >= 1 && refused[0] === "/config/api/masters/HARNESS_TYPE", JSON.stringify(refused));
    const ss = await page.evaluate(() => ({ token: sessionStorage.getItem("helix.token"), local: localStorage.getItem("helix.token") }));
    R.check("the refused token is forgotten (not in sessionStorage, never in localStorage)", ss.token === null && ss.local === null, JSON.stringify(ss));
    await page.waitForTimeout(400);
    R.check("no reload: the page, its state and the unsent input are the same",
      (await page.evaluate(() => window.__marker)) === marker && (await page.inputValue("#draft")) === "unsent words");
    const before = log.length;
    await page.evaluate(() => window.__signInAgain("tok-fresh"));
    await until(page, () => document.querySelector("#r-state")?.textContent === "rows:2");
    const again = log.slice(before).filter((r) => r.path === "/config/api/masters/HARNESS_TYPE");
    R.check("signing in again refetches the refused query with the new bearer", again.length === 1 && again[0].auth === "Bearer tok-fresh", JSON.stringify(again));
    R.check("...and the input is still there", (await page.inputValue("#draft")) === "unsent words");
    await context.close();
  }

  /* ================================================================== D. the real app: the sign-in-again dialog */
  R.section("D. the app: sign in again over the page");
  {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    let refuse = null;     // a bearer the gateway refuses
    let seq = 0;
    const log = await fakeGateway(context, (req) => {
      if (req.method === "POST" && req.path === "/config/api/auth/login") {
        const u = (() => { try { return JSON.parse(req.body || "{}").username; } catch { return null; } })();
        return { json: { token: `tok-${u}-${++seq}`, actor: u, displayName: u, expiresInSeconds: 3600, roles: u === "credit.officer" ? ["CREDIT_OFFICER"] : ["RM"] } };
      }
      if (req.path === "/config/api/security/mode") return { json: { mode: "none", oidc: false, ldap: false, secured: false } };
      if (req.path === "/auth/mode") return { json: { mode: "PERMISSIVE", enforced: false, securityMode: "none" } };
      if (req.method === "POST" && req.path === "/auth/logout") return { status: 204 };
      if (refuse && req.auth === `Bearer ${refuse}`) return { status: 401, json: { status: 401, message: "Session expired" } };
      if (req.path === "/config/api/auth/me") return { json: { actor: "rm.user", roles: ["RM"], expiresAtMillis: Date.now() + 3600e3 } };
      if (req.path === "/config/api/code-values") return { json: [] };
      if (req.path.startsWith("/config/api/code-values/")) return { json: { domain: req.path.split("/").pop(), values: [] } };
      if (req.path === "/origination/api/applications") {
        return { json: [{ reference: "HLX-STACKFREE-1", counterpartyRef: "CP-1", counterpartyName: "Harness Ltd", status: "DRAFT", requestedAmount: 1000000, currency: "INR", createdAt: "2026-12-01T00:00:00Z" }] };
      }
      if (req.method !== "GET") return { json: {} };
      return { json: [] };
    });
    const page = await context.newPage();
    await page.clock.install();
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    await page.goto(`${vite.base}/?nav=modules#/deals`);
    await page.waitForSelector('button:has-text("Sign in")', { timeout: 30000 });
    await page.selectOption("select", "rm.user").catch(() => {});
    await page.click('button:has-text("Sign in")');
    await page.waitForSelector(".topbar", { timeout: 30000 });
    const tok1 = await page.evaluate(() => sessionStorage.getItem("helix.token"));
    R.check("signed in: the bearer is in this tab's sessionStorage, not localStorage",
      !!tok1 && (await page.evaluate(() => localStorage.getItem("helix.token"))) === null, tok1);
    // an input on the page (any text field in the content area), typed into and left unsent
    await page.waitForTimeout(800);
    await page.waitForSelector(".content input[type=search], .content input[type=text], .content textarea", { timeout: 15000 }).catch(() => {});
    const field = page.locator(".content input[type=search], .content input[type=text], .content input:not([type]), .content textarea").first();
    const hasField = (await field.count()) > 0;
    if (hasField) await field.fill("half-typed note");
    await page.evaluate(() => { window.__marker = "before-refusal"; });
    refuse = tok1;
    // A read the shell makes on its own: the focus re-read (throttled 15 s — the clock moves past it).
    await page.clock.fastForward(20000);
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await page.waitForSelector("[data-session-refused]", { timeout: 10000 });
    R.check("the gateway's 401 opens the sign-in-again dialog OVER the page (no reload)",
      (await page.evaluate(() => window.__marker)) === "before-refusal" && (await page.locator(".content").count()) === 1);
    R.check("the dialog is modal and offers no dismissal but sign in / sign out",
      (await page.locator('[role="dialog"] .qc-close').count()) === 0 && (await page.locator('[role="dialog"] button:has-text("Sign out instead")').count()) === 1);
    if (hasField) R.check("...the page's unsent input is still there behind it", (await field.inputValue()) === "half-typed note");
    else R.check("...(the page offered no text field to type into; checked the page is still mounted)", (await page.locator(".content").count()) === 1);
    await page.keyboard.press("Escape");
    R.check("Escape does not dismiss it", (await page.locator("[data-session-refused]").count()) === 1);
    const before = log.length;
    await page.click('[data-session-refused] button:has-text("Sign in")');
    await page.waitForSelector("[data-session-refused]", { state: "detached", timeout: 10000 });
    const tok2 = await page.evaluate(() => sessionStorage.getItem("helix.token"));
    await page.waitForTimeout(600);
    const after = log.slice(before).filter((r) => r.path !== "/config/api/auth/login");
    R.check("signing in again (the same person) closes the dialog, keeps the page and the reads resume with the new bearer",
      tok2 && tok2 !== tok1 && (await page.evaluate(() => window.__marker)) === "before-refusal"
      && after.length > 0 && after.every((r) => r.auth === `Bearer ${tok2}` || r.path === "/config/api/security/mode"),
      JSON.stringify({ tok1, tok2, after: after.slice(0, 6) }));
    if (hasField) R.check("...and the unsent input survived the whole round trip", (await field.inputValue()) === "half-typed note");
    // a second refusal, and someone else signs in: the tab reloads clean as that person
    refuse = tok2;
    await page.clock.fastForward(20000);
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await page.waitForSelector("[data-session-refused]", { timeout: 10000 });
    await page.selectOption("[data-session-refused] select", "credit.officer");
    await Promise.all([
      page.waitForEvent("load", { timeout: 15000 }),
      page.click('[data-session-refused] button:has-text("Sign in")'),
    ]);
    await page.waitForSelector(".topbar", { timeout: 30000 });
    const now = await page.evaluate(() => ({ marker: window.__marker ?? null, actor: sessionStorage.getItem("helix.actor"), dialog: !!document.querySelector("[data-session-refused]") }));
    R.check("signing in again as SOMEONE ELSE reloads the tab clean as that person (the page was the previous person's)",
      now.marker === null && now.actor === "credit.officer" && !now.dialog, JSON.stringify(now));
    R.check("no page error in the app run", errors.length === 0, errors.join(" | "));
    await context.close();
  }
} catch (e) {
  R.check(`suite ran to the end`, false, e?.stack ?? String(e));
} finally {
  await browser.close().catch(() => {});
  await vite.close().catch(() => {});
}
process.exit(R.done(20) ? 0 : 1);
