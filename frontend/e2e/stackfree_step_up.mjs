#!/usr/bin/env node
/**
 * Theme R step-up and the portal's check question, in the browser. STACK-FREE: a private Vite dev server on an
 * OS-assigned port (stackfree_common.mjs) serves e2e/stackfree/harness-stepup.html; every gateway request is answered
 * by this suite's Playwright route, so no Helix service is started or reached.
 *
 *   A. Built-in sign-in. An act refused 403 STEP_UP_REQUIRED opens the step-up dialog (Radix, role=dialog) with the
 *      server's reason (no code, no endpoint) and a password field. Cancel: no step-up call, the act is NOT sent again
 *      and the original refusal is the caller's (useAction's refusal + toast). A wrong password: the server's sentence
 *      in the dialog, the field emptied, the token and the act untouched. The right password: ONE step-up POST with
 *      this tab's bearer and the password in the body, this tab's token swapped (sessionStorage, never localStorage,
 *      the password stored nowhere), the act sent again ONCE with the new bearer and the success shown.
 *   B. A bank identity provider (security mode oidc): the dialog states that the act needs a recent strong sign-in at
 *      the bank's identity provider, which the screen cannot request yet (no remedy it cannot deliver); no password
 *      field and no confirm; Cancel leaves the original refusal; nothing is posted to step-up.
 *   C. Two calls refused at once share ONE dialog and ONE step-up; both are sent again once with the new bearer.
 *   D. A retry refused again is shown as refused: no second dialog, no loop (two sends, one step-up).
 *   E. After a confirm dialog (the Unlock's reason, as on User Access & Activity): the confirm closes, the step-up dialog
 *      opens, and the act is sent again with the SAME body (the reason typed once).
 *   P. Portal: a failed check-question read is "Could not load the check question" with Retry, and nothing can be sent
 *      until a read answers; a write refused CAPTCHA_* fetches a new question whatever the page believed (a provider
 *      the page read as not required included). When a Retry settles, focus goes back to Retry / the answer field / the
 *      reply only if it is still dropped: a person typing their reply during a slow read keeps their place.
 *
 *   node e2e/stackfree_step_up.mjs     (npm run e2e:stackfree:stepup)
 */
import { GATEWAY_ORIGIN, startVite, launchBrowser, reporter, until } from "./stackfree_common.mjs";

const R = reporter("stack-free step-up + portal check-question suite");
const vite = await startVite();
let browser;

const STEP_UP_MSG = "STEP_UP_REQUIRED: login-unlock is a sensitive act that needs a re-authentication within the last 300 seconds "
  + "(MASTER LOGIN_POLICY/DEFAULT v2). Re-enter your password (POST /config/api/auth/step-up) or re-authenticate at the identity "
  + "provider, then retry.";
const REASON = "login-unlock is a sensitive act that needs a re-authentication within the last 300 seconds (MASTER LOGIN_POLICY/DEFAULT v2).";
const REFUSAL = "Sign-in refused: check the username and password.";
const RIGHT = "Right-Pass-Word-1", WRONG = "Wrong-Pass-Word-2";
const MODE_NONE = { mode: "none", oidc: false, ldap: false, secured: false };
const MODE_OIDC = { mode: "oidc", oidc: true, ldap: false, secured: true };

const cors = () => ({
  "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
});
/**
 * Answer every gateway request with `handler(req) -> {status, json}` (undefined = 404). Records each request with all
 * its headers: [{method, path, auth, captcha, body}].
 */
async function gateway(context, handler) {
  const log = [];
  await context.route((u) => u.origin === GATEWAY_ORIGIN, async (route) => {
    const r = route.request();
    if (r.method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors() });
    const u = new URL(r.url());
    const h = r.headers();
    const req = { method: r.method(), path: u.pathname, auth: h.authorization ?? null, captcha: h["x-captcha-token"] ?? null, body: r.postData() };
    log.push(req);
    const out = (await handler(req)) ?? { status: 404, json: { status: 404, message: `harness: no answer for ${req.method} ${req.path}` } };
    return route.fulfill({ status: out.status ?? 200, headers: { ...cors(), "content-type": "application/json" }, body: JSON.stringify(out.json ?? null) });
  });
  return log;
}
const refused = (message) => ({ status: 403, json: { status: 403, error: "Forbidden", message } });

/** The step-up fake: `accept` is the bearer the guarded endpoints accept; a step-up with RIGHT under `from` mints `mint`. */
function stepUpGateway({ mode = MODE_NONE, from, mint, accept, alwaysRefuse = false }) {
  return (req) => {
    if (req.path === "/config/api/security/mode") return { json: mode };
    if (req.path === "/config/api/auth/step-up" && req.method === "POST") {
      let pw = null;
      try { pw = JSON.parse(req.body ?? "{}").password; } catch { pw = null; }
      if (req.auth === `Bearer ${from}` && pw === RIGHT) {
        return { json: { token: mint, actor: "a.user", displayName: "A User", expiresInSeconds: 600, roles: ["ACCESS_ADMIN"] } };
      }
      return { status: 401, json: { status: 401, error: "Unauthorized", message: REFUSAL } };
    }
    const guarded = (req.path === "/config/api/auth/lockouts/locked.user/unlock" && req.method === "POST")
      || (req.path === "/config/api/auth/lockouts" && req.method === "GET");
    if (guarded) {
      if (!alwaysRefuse && req.auth === `Bearer ${accept}`) {
        return { json: req.method === "POST" ? { username: "locked.user", locked: false } : { lockouts: [] } };
      }
      return refused(STEP_UP_MSG);
    }
    return undefined;
  };
}

async function openStepUp(token, handlerOpts) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const log = await gateway(context, stepUpGateway({ from: token, ...handlerOpts }));
  const page = await context.newPage();
  const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
  await page.goto(`${vite.base}/e2e/stackfree/harness-stepup.html?s=stepup&token=${encodeURIComponent(token)}&actor=a.user`);
  await page.waitForSelector("#unlock");
  return { context, page, log, errors };
}
const dialogs = (page) => page.locator('[role="dialog"]').count();
const storage = (page) => page.evaluate(() => {
  const dump = (s) => { const o = {}; for (let i = 0; i < s.length; i++) { const k = s.key(i); o[k] = s.getItem(k); } return o; };
  return { session: dump(sessionStorage), local: dump(localStorage) };
});
const sends = (log, path = "/config/api/auth/lockouts/locked.user/unlock") => log.filter((r) => r.path === path && r.method !== "GET");

try {
  browser = await launchBrowser();

  /* ================================================================== A. built-in sign-in */
  R.section("A. built-in sign-in: cancel, a wrong password, the right one");
  {
    const { context, page, log, errors } = await openStepUp("tok-a", { mint: "tok-a-stepped", accept: "tok-a-stepped" });
    // A1 the dialog
    await page.click("#unlock");
    await page.waitForSelector("[data-step-up]", { timeout: 8000 });
    await until(page, () => document.querySelector("[data-step-up]")?.getAttribute("data-step-up") !== "checking");
    const d1 = await page.evaluate(() => {
      const d = document.querySelector('[role="dialog"]');
      const l = d?.getAttribute("aria-labelledby");
      return { name: l ? document.getElementById(l)?.textContent : null, mode: document.querySelector("[data-step-up]")?.getAttribute("data-step-up"),
        reason: document.querySelector("[data-step-up-reason]")?.textContent ?? null, pw: !!document.querySelector('[role="dialog"] input[type="password"]'),
        active: document.activeElement?.getAttribute("type") ?? null, text: d?.textContent ?? "" };
    });
    R.check("a STEP_UP_REQUIRED refusal opens ONE dialog, named \"Confirm it is you\"", (await dialogs(page)) === 1 && d1.name === "Confirm it is you", JSON.stringify(d1));
    R.check("built-in sign-in: a password field, focused", d1.mode === "builtin" && d1.pw && d1.active === "password", JSON.stringify(d1));
    R.check("the reason is the server's sentence, without its code or the endpoint", d1.reason === REASON && !/STEP_UP_REQUIRED|\/config\/api/.test(d1.text), JSON.stringify(d1));
    R.check("nothing is posted to step-up before the person confirms", sends(log, "/config/api/auth/step-up").length === 0);
    R.check("the confirm is disabled while the field is empty",
      await page.locator('[role="dialog"] button:has-text("Confirm and retry")').isDisabled());
    // A2 cancel
    await page.click('[role="dialog"] button:has-text("Cancel")');
    await page.waitForSelector('[role="dialog"]', { state: "detached", timeout: 3000 });
    await until(page, () => document.querySelector("#busy")?.textContent === "false");
    const r2 = await page.evaluate(() => ({ refusal: document.querySelector("#refusal")?.textContent ?? "", toasts: window.__toasts ?? [] }));
    R.check("Cancel: the original refusal is the caller's (useAction's refusal)", r2.refusal === STEP_UP_MSG, JSON.stringify(r2));
    R.check("Cancel: ...and its refusal toast", r2.toasts.some((x) => x.t === STEP_UP_MSG), JSON.stringify(r2.toasts));
    R.check("Cancel: the act is NOT sent again, and nothing is posted to step-up",
      sends(log).length === 1 && sends(log, "/config/api/auth/step-up").length === 0, JSON.stringify(log.map((r) => `${r.method} ${r.path}`)));
    // A3 a wrong password
    await page.click("#unlock");
    await page.waitForSelector('[role="dialog"] input[type="password"]', { timeout: 8000 });
    await page.fill('[role="dialog"] input[type="password"]', WRONG);
    await page.click('[role="dialog"] button:has-text("Confirm and retry")');
    await page.waitForSelector("[data-step-up-error]", { timeout: 8000 });
    const r3 = await page.evaluate(() => ({ err: document.querySelector("[data-step-up-error]")?.textContent ?? "",
      field: document.querySelector('[role="dialog"] input[type="password"]')?.value ?? null, n: document.querySelectorAll('[role="dialog"]').length }));
    const st3 = await storage(page);
    R.check("a wrong password: the server's sentence in the dialog, which stays open", r3.err === REFUSAL && r3.n === 1, JSON.stringify(r3));
    R.check("a wrong password: the field is emptied (the password is not kept)", r3.field === "", JSON.stringify(r3));
    R.check("a wrong password: this tab's token is unchanged and the act is not sent again",
      st3.session["helix.token"] === "tok-a" && sends(log).length === 2, JSON.stringify({ st3, n: sends(log).length }));
    // A4 the right password (Enter submits)
    await page.fill('[role="dialog"] input[type="password"]', RIGHT);
    await page.press('[role="dialog"] input[type="password"]', "Enter");
    await page.waitForSelector('[role="dialog"]', { state: "detached", timeout: 8000 });
    await until(page, () => (window.__toasts ?? []).some((x) => x.t === "locked.user unlocked"));
    const ups = sends(log, "/config/api/auth/step-up");
    const okPw = ups.filter((r) => { try { return JSON.parse(r.body).password === RIGHT; } catch { return false; } });
    R.check("the right password: ONE step-up POST with it, under this tab's bearer",
      ups.length === 2 && okPw.length === 1 && okPw[0].auth === "Bearer tok-a", JSON.stringify(ups.map((r) => r.auth)));
    const unl = sends(log);
    R.check("the act is sent again ONCE, with the re-authenticated bearer",
      unl.length === 3 && unl[2].auth === "Bearer tok-a-stepped" && unl.slice(0, 2).every((r) => r.auth === "Bearer tok-a"), JSON.stringify(unl.map((r) => r.auth)));
    const r4 = await page.evaluate(() => ({ refusal: document.querySelector("#refusal")?.textContent ?? "", unlocked: window.__unlocked ?? null }));
    R.check("the act succeeds: the success is shown and no refusal stays", r4.refusal === "" && r4.unlocked?.locked === false, JSON.stringify(r4));
    const st4 = await storage(page);
    R.check("the token is swapped in THIS tab's sessionStorage", st4.session["helix.token"] === "tok-a-stepped", JSON.stringify(st4.session));
    R.check("localStorage holds no token", !("helix.token" in st4.local) && !Object.values(st4.local).some((v) => /tok-a/.test(String(v))), JSON.stringify(st4.local));
    R.check("the password is stored nowhere (sessionStorage, localStorage)",
      !JSON.stringify(st4).includes(RIGHT) && !JSON.stringify(st4).includes(WRONG));
    R.check("the identity is unchanged (the same person)", st4.session["helix.actor"] === "a.user", JSON.stringify(st4.session));
    R.check("no page error", errors.length === 0, errors.join(" | "));
    await context.close();
  }

  /* ================================================================== B. identity provider */
  R.section("B. a bank identity provider");
  {
    const { context, page, log } = await openStepUp("tok-b", { mode: MODE_OIDC, mint: "never", accept: "never" });
    await page.click("#unlock");
    await page.waitForSelector('[data-step-up="idp"]', { timeout: 8000 });
    const b = await page.evaluate(() => ({ pw: !!document.querySelector('[role="dialog"] input[type="password"]'),
      idp: document.querySelector("[data-step-up-idp]")?.textContent ?? "", confirm: [...document.querySelectorAll('[role="dialog"] button')].map((x) => x.textContent) }));
    R.check("oidc: no password field, and a sentence stating the limit (a strong sign-in this screen cannot request yet)",
      !b.pw && /needs a recent strong sign-in from your bank.s identity provider, which this screen cannot\s+request yet/.test(b.idp)
      && /ask your access administrator/.test(b.idp) && !/Sign in again|then retry/i.test(b.idp), JSON.stringify(b));
    R.check("oidc: no confirm, only Cancel", !b.confirm.some((t) => /Confirm/.test(t ?? "")) && b.confirm.some((t) => t === "Cancel"), JSON.stringify(b.confirm));
    await page.keyboard.press("Escape");
    await page.waitForSelector('[role="dialog"]', { state: "detached", timeout: 3000 });
    await until(page, () => document.querySelector("#busy")?.textContent === "false");
    R.check("oidc: Escape closes it; the original refusal stands; nothing posted to step-up; the act not sent again",
      (await page.locator("#refusal").textContent()) === STEP_UP_MSG && sends(log, "/config/api/auth/step-up").length === 0 && sends(log).length === 1);
    await context.close();
  }

  /* ================================================================== C. two refusals at once */
  R.section("C. two calls refused at once share one dialog");
  {
    const { context, page, log } = await openStepUp("tok-c", { mint: "tok-c-stepped", accept: "tok-c-stepped" });
    await page.click("#both");
    await page.waitForSelector('[role="dialog"] input[type="password"]', { timeout: 8000 });
    await until(page, () => (document.querySelectorAll('[role="dialog"]').length >= 1));
    await page.waitForTimeout(300);
    R.check("both refused, ONE dialog", (await dialogs(page)) === 1 && log.filter((r) => r.path.startsWith("/config/api/auth/lockouts")).length === 2,
      JSON.stringify(log.map((r) => `${r.method} ${r.path}`)));
    await page.fill('[role="dialog"] input[type="password"]', RIGHT);
    await page.click('[role="dialog"] button:has-text("Confirm and retry")');
    await until(page, () => Array.isArray(window.__both));
    const both = await page.evaluate(() => window.__both);
    const lock = log.filter((r) => r.path.startsWith("/config/api/auth/lockouts"));
    R.check("one step-up; both calls sent again once with the new bearer, and both succeed",
      sends(log, "/config/api/auth/step-up").length === 1 && lock.length === 4 && lock.slice(2).every((r) => r.auth === "Bearer tok-c-stepped")
      && JSON.stringify(both) === JSON.stringify(["ok", "ok"]), JSON.stringify({ both, lock: lock.map((r) => `${r.method} ${r.auth}`) }));
    await context.close();
  }

  /* ================================================================== D. refused again: no loop */
  R.section("D. a retry refused again is shown, never a loop");
  {
    const { context, page, log } = await openStepUp("tok-d", { mint: "tok-d-stepped", accept: "never", alwaysRefuse: true });
    await page.click("#unlock");
    await page.waitForSelector('[role="dialog"] input[type="password"]', { timeout: 8000 });
    await page.fill('[role="dialog"] input[type="password"]', RIGHT);
    await page.click('[role="dialog"] button:has-text("Confirm and retry")');
    await page.waitForSelector('[role="dialog"]', { state: "detached", timeout: 8000 });
    await until(page, () => document.querySelector("#busy")?.textContent === "false");
    await page.waitForTimeout(400);
    R.check("the second refusal is the caller's: shown, no second dialog",
      (await dialogs(page)) === 0 && (await page.locator("#refusal").textContent()) === STEP_UP_MSG);
    R.check("exactly two sends of the act (the second with the new bearer) and one step-up",
      sends(log).length === 2 && sends(log)[1].auth === "Bearer tok-d-stepped" && sends(log, "/config/api/auth/step-up").length === 1,
      JSON.stringify(log.map((r) => `${r.method} ${r.path} ${r.auth}`)));
    await context.close();
  }

  /* ================================================================== E. after a confirm dialog */
  R.section("E. a confirm first, then the step-up, then the same body");
  {
    const { context, page, log } = await openStepUp("tok-e", { mint: "tok-e-stepped", accept: "tok-e-stepped" });
    const REASON_TYPED = "harness: the person confirmed by phone that the attempts were theirs";
    await page.click("#unlock-confirm");
    await page.waitForSelector('[role="dialog"] textarea', { timeout: 8000 });
    await page.fill('[role="dialog"] textarea', REASON_TYPED);
    await page.click('[role="dialog"] button:has-text("Unlock")');
    await page.waitForSelector('[role="dialog"] input[type="password"]', { timeout: 8000 });
    await page.waitForTimeout(150);
    const e1 = await page.evaluate(() => ({ n: document.querySelectorAll('[role="dialog"]').length, textarea: !!document.querySelector('[role="dialog"] textarea'),
      active: document.activeElement?.getAttribute("type") ?? null }));
    R.check("the confirm has closed and the step-up dialog is the one open, its field focused",
      e1.n === 1 && !e1.textarea && e1.active === "password", JSON.stringify(e1));
    await page.fill('[role="dialog"] input[type="password"]', RIGHT);
    await page.click('[role="dialog"] button:has-text("Confirm and retry")');
    await until(page, () => (window.__toasts ?? []).some((x) => x.t === "locked.user unlocked"));
    const bodies = sends(log).map((r) => { try { return JSON.parse(r.body).reason; } catch { return null; } });
    R.check("the act is sent again once with the same body (the reason typed once) and the new bearer",
      bodies.length === 2 && bodies.every((b) => b === REASON_TYPED) && sends(log)[1].auth === "Bearer tok-e-stepped",
      JSON.stringify({ bodies, auth: sends(log).map((r) => r.auth) }));
    await context.close();
  }

  /* ================================================================== P. the portal's check question */
  R.section("P. portal: the check question's states");
  {
    // P1-P2: the reads fail until Retry; Retry reads it; a wrong answer is refused and a new question is fetched.
    // (The harness runs under React.StrictMode, so the page's first load may read twice: counts are deltas.)
    const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    let captchaReads = 0, issued = 0, captchaDown = true, captchaDelayMs = 0;
    const ctxBody = (msgs = []) => ({ topic: "Stock statement", question: "Send the March stock statement", status: "OPEN", messages: msgs });
    const log = await gateway(context, async (req) => {
      if (req.path === "/counterparty/api/portal/tok-p" && req.method === "GET") return { json: ctxBody() };
      if (req.path === "/counterparty/api/portal/tok-p/captcha") {
        captchaReads++;
        if (captchaDelayMs) await new Promise((r) => setTimeout(r, captchaDelayMs));
        if (captchaDown) return { status: 503, json: { status: 503, error: "Service Unavailable", message: "The portal is busy: try again in a moment." } };
        issued++;
        return { json: { provider: "builtin", required: true, challengeId: `ch${issued}`, question: "What is 2 + 3?" } };
      }
      if (req.path === "/counterparty/api/portal/tok-p/respond" && req.method === "POST") {
        if (req.captcha === `ch${issued}:5`) return { json: ctxBody([{ from: "YOU", body: "Attached", at: "2026-12-22T10:00:00Z" }]) };
        return { status: 400, json: { status: 400, error: "Bad Request", message: "CAPTCHA_WRONG_ANSWER: please answer the check question again (GET the portal link's /captcha for a new one) and resend." } };
      }
      return undefined;
    });
    const page = await context.newPage();
    await page.goto(`${vite.base}/e2e/stackfree/harness-stepup.html?s=portal&token=tok-p`);
    await page.waitForSelector('[data-portal-captcha="error"]', { timeout: 10000 });
    await page.fill('textarea[aria-label="Your response"]', "Attached");
    const p1 = await page.evaluate(() => ({ text: document.querySelector('[data-portal-captcha="error"]')?.textContent ?? "",
      submit: [...document.querySelectorAll("button")].find((b) => b.textContent === "Submit response")?.disabled ?? null }));
    R.check("a failed read: \"Could not load the check question\" with the reason and a Retry",
      /Could not load the check question/.test(p1.text) && /The portal is busy/.test(p1.text) && /Retry/.test(p1.text), JSON.stringify(p1));
    R.check("a failed read: Submit stays disabled (a check may be required; nothing is sent)", p1.submit === true, JSON.stringify(p1));
    R.check("...and nothing was sent", log.filter((r) => r.path.endsWith("/respond")).length === 0);
    // A retry that fails again: the card stays in place while it runs (Retry shown busy, the reason kept), and after it
    // fails focus is back on Retry — the card never vanishes under the person's click.
    captchaDelayMs = 700;
    const readsBeforeSlow = captchaReads;
    await page.click('[data-portal-captcha="error"] button:has-text("Retry")');
    await until(page, () => document.querySelector('[data-portal-captcha="error"] button')?.getAttribute("aria-busy") === "true");
    const inFlight = await page.evaluate(() => ({ card: !!document.querySelector('[data-portal-captcha="error"]'),
      text: document.querySelector('[data-portal-captcha="error"]')?.textContent ?? "" }));
    R.check("a retry in flight: the card stays, Retry shows busy, the last reason stays",
      inFlight.card && /Working/.test(inFlight.text) && /The portal is busy/.test(inFlight.text), JSON.stringify(inFlight));
    await until(page, () => document.querySelector('[data-portal-captcha="error"] button')?.getAttribute("aria-busy") !== "true"
      && /Retry/.test(document.querySelector('[data-portal-captcha="error"] button')?.textContent ?? ""));
    const failedAgain = await page.evaluate(() => ({ card: !!document.querySelector('[data-portal-captcha="error"]'),
      focus: document.activeElement?.textContent ?? "", inCard: !!document.activeElement?.closest('[data-portal-captcha="error"]'),
      submit: [...document.querySelectorAll("button")].find((b) => b.textContent === "Submit response")?.disabled ?? null }));
    R.check("a retry that fails again: one more read, the card still shown, focus back on Retry, Submit still disabled",
      captchaReads === readsBeforeSlow + 1 && failedAgain.card && failedAgain.inCard && failedAgain.focus === "Retry" && failedAgain.submit === true,
      JSON.stringify({ failedAgain, captchaReads, readsBeforeSlow }));
    captchaDelayMs = 0;
    captchaDown = false;
    const readsBeforeRetry = captchaReads;
    await page.click('[data-portal-captcha="error"] button:has-text("Retry")');
    await page.waitForSelector('input[aria-label="Answer to the check question"]', { timeout: 8000 });
    await page.waitForTimeout(150);   // let the settle's effect run
    const p2 = await page.evaluate(() => ({ q: document.querySelector("[data-portal-captcha]")?.textContent ?? "",
      focus: document.activeElement?.getAttribute("aria-label") ?? null,
      submit: [...document.querySelectorAll("button")].find((b) => b.textContent === "Submit response")?.disabled ?? null }));
    R.check("Retry reads the question (one read); focus on its answer field; Submit waits for an answer",
      captchaReads === readsBeforeRetry + 1 && /What is 2 \+ 3\?/.test(p2.q) && p2.focus === "Answer to the check question" && p2.submit === true,
      JSON.stringify({ p2, captchaReads, readsBeforeRetry }));
    const readsBeforeSend = captchaReads, issuedBeforeSend = issued;
    await page.fill('input[aria-label="Answer to the check question"]', "4");
    await page.click('button:has-text("Submit response")');
    await until(page, () => (window.__toasts ?? []).some((x) => /^CAPTCHA_WRONG_ANSWER/.test(x.t)));
    await page.waitForSelector('input[aria-label="Answer to the check question"]', { timeout: 8000 });
    R.check("a write refused CAPTCHA_*: a NEW question is fetched, the old answer cleared",
      captchaReads === readsBeforeSend + 1 && issued === issuedBeforeSend + 1
      && (await page.inputValue('input[aria-label="Answer to the check question"]')) === "", JSON.stringify({ captchaReads, issued }));
    const latest = `ch${issued}:5`;
    await page.fill('input[aria-label="Answer to the check question"]', "5");
    await page.click('button:has-text("Submit response")');
    await until(page, () => (window.__toasts ?? []).some((x) => x.t === "Response submitted"));
    const sent = log.filter((r) => r.path.endsWith("/respond"));
    R.check("the right answer to the new question is sent with it and lands", sent.length === 2 && sent[1].captcha === latest,
      JSON.stringify({ sent: sent.map((r) => r.captcha), latest }));
    await context.close();
  }
  {
    // P3: the page read "not required", but the server asks for a check anyway (CAPTCHA_REQUIRED): read it again.
    const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    let captchaReads = 0, asked = false;
    const log = await gateway(context, (req) => {
      if (req.path === "/counterparty/api/portal/tok-q" && req.method === "GET") return { json: { topic: "KYC", question: "Send the KYC pack", status: "OPEN", messages: [] } };
      if (req.path === "/counterparty/api/portal/tok-q/captcha") {
        captchaReads++;
        return { json: !asked ? { provider: "none", required: false } : { provider: "builtin", required: true, challengeId: "q2", question: "What is 1 + 1?" } };
      }
      if (req.path === "/counterparty/api/portal/tok-q/respond") {
        asked = true;
        return { status: 400, json: { status: 400, error: "Bad Request", message: "CAPTCHA_REQUIRED: please answer the check question again (GET the portal link's /captcha for a new one) and resend." } };
      }
      return undefined;
    });
    const page = await context.newPage();
    await page.goto(`${vite.base}/e2e/stackfree/harness-stepup.html?s=portal&token=tok-q`);
    await page.waitForSelector('textarea[aria-label="Your response"]', { timeout: 10000 });
    await page.fill('textarea[aria-label="Your response"]', "Here it is");
    // Submit enables once the check-question read answered (not required): no question card is shown.
    await until(page, () => [...document.querySelectorAll("button")].some((b) => b.textContent === "Submit response" && !b.disabled));
    R.check("read as not required: no check-question card, Submit enabled", (await page.locator("[data-portal-captcha]").count()) === 0);
    const readsBefore = captchaReads;
    await page.click('button:has-text("Submit response")');
    await page.waitForSelector('input[aria-label="Answer to the check question"]', { timeout: 8000 });
    R.check("read as not required, refused CAPTCHA_REQUIRED: the question is read again and shown",
      captchaReads === readsBefore + 1 && log.filter((r) => r.path.endsWith("/respond")).length === 1
      && /What is 1 \+ 1\?/.test(await page.locator("[data-portal-captcha]").innerText()), JSON.stringify({ captchaReads }));
    await context.close();
  }
  {
    // P4: where focus goes when a Retry settles. Retry is disabled while it runs, so focus drops at the click: it is
    // handed back only while it is still dropped. A person who moved on (typing the reply during a slow read) keeps
    // their place whatever the read answers; one who did not lands on the reply when no check is required.
    const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    let captchaMode = "down", captchaDelayMs = 0, issued = 0;
    await gateway(context, async (req) => {
      if (req.path === "/counterparty/api/portal/tok-r" && req.method === "GET") return { json: { topic: "Insurance", question: "Send the renewed policy", status: "OPEN", messages: [] } };
      if (req.path === "/counterparty/api/portal/tok-r/captcha") {
        if (captchaDelayMs) await new Promise((r) => setTimeout(r, captchaDelayMs));
        if (captchaMode === "down") return { status: 503, json: { status: 503, error: "Service Unavailable", message: "The portal is busy: try again in a moment." } };
        if (captchaMode === "none") return { json: { provider: "none", required: false } };
        issued++;
        return { json: { provider: "builtin", required: true, challengeId: `r${issued}`, question: "What is 3 + 4?" } };
      }
      return undefined;
    });
    const page = await context.newPage();
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    const REPLY = 'textarea[aria-label="Your response"]';
    const RETRY = '[data-portal-captcha="error"] button';
    const focusNow = () => page.evaluate(() => ({ tag: document.activeElement?.tagName ?? null,
      label: document.activeElement?.getAttribute("aria-label") ?? null, text: document.activeElement?.textContent ?? "" }));
    const retrySettled = () => until(page, () => !document.querySelector('[data-portal-captcha="error"] button[aria-busy="true"]'));
    await page.goto(`${vite.base}/e2e/stackfree/harness-stepup.html?s=portal&token=tok-r`);
    await page.waitForSelector('[data-portal-captcha="error"]', { timeout: 10000 });

    // P4a: a slow Retry that fails again while the person types their reply.
    captchaDelayMs = 700;
    await page.click(`${RETRY}:has-text("Retry")`);
    await until(page, () => document.querySelector('[data-portal-captcha="error"] button')?.getAttribute("aria-busy") === "true");
    await page.click(REPLY);
    await page.keyboard.type("Policy renewed");
    await retrySettled();
    await page.waitForTimeout(150);   // let the settle's effect run before the next keystrokes
    await page.keyboard.type(" in March");
    const a = await focusNow();
    R.check("typing the reply during a slow Retry that fails again: focus stays on the reply, every keystroke lands there",
      a.label === "Your response" && (await page.inputValue(REPLY)) === "Policy renewed in March"
      && (await page.locator('[data-portal-captcha="error"]').count()) === 1, JSON.stringify({ a, value: await page.inputValue(REPLY) }));

    // P4b: a slow Retry that reads a question while the person types: focus is not taken to the answer field.
    captchaMode = "builtin";
    await page.click(`${RETRY}:has-text("Retry")`);
    await until(page, () => document.querySelector('[data-portal-captcha="error"] button')?.getAttribute("aria-busy") === "true");
    await page.click(REPLY);
    await page.keyboard.type(" (copy attached)");
    await page.waitForSelector('input[aria-label="Answer to the check question"]', { timeout: 8000 });
    await page.waitForTimeout(150);
    await page.keyboard.type(".");
    const b = await focusNow();
    R.check("typing the reply during a slow Retry that reads a question: focus stays on the reply, the answer field stays empty",
      b.label === "Your response" && (await page.inputValue(REPLY)) === "Policy renewed in March (copy attached)."
      && (await page.inputValue('input[aria-label="Answer to the check question"]')) === "", JSON.stringify({ b, value: await page.inputValue(REPLY) }));

    // P4c: a Retry that reads "not required", the person not having moved: focus lands on the reply, not on <body>.
    captchaMode = "down"; captchaDelayMs = 0;
    await page.reload();
    await page.waitForSelector('[data-portal-captcha="error"]', { timeout: 10000 });
    captchaMode = "none";
    await page.click(`${RETRY}:has-text("Retry")`);
    await until(page, () => !document.querySelector("[data-portal-captcha]"));
    await page.waitForTimeout(150);
    const c = await focusNow();
    R.check("a Retry that reads no check required: the card goes and focus is on the reply (never left on the page body)",
      c.tag === "TEXTAREA" && c.label === "Your response", JSON.stringify(c));
    await page.keyboard.type("Sent today");
    R.check("...and the person types straight into the reply", (await page.inputValue(REPLY)) === "Sent today",
      JSON.stringify({ value: await page.inputValue(REPLY) }));
    R.check("no page error (P4)", errors.length === 0, errors.join(" | "));
    await context.close();
  }
} catch (e) {
  R.check(`unexpected: ${e?.message ?? e}`, false, e?.stack);
} finally {
  await browser?.close().catch(() => {});
  await vite.close();
}
process.exit(R.done(35) ? 0 : 1);
