/**
 * aa_consent_ui.mjs — week U3, lane d: the Account Aggregator consents card in a browser, against the running stack.
 *   0. Fixture (through the gateway, python _aa_consent_fixture): AA_CONSENT_POLICY turned on (maker != checker), a
 *      counterparty and an approved CONSENT_RECORD of it.
 *   1. The RM (holding aa-consent-manage) opens the counterparty's External data tab, with no consent the Account
 *      Aggregator Fetch is disabled with its reason; the RM registers a consent through the dialog on the seeded
 *      STUB_AA provider with a synthetic customer's AA handle: the card lists it ACTIVE, the customer's handle only as
 *      the server's mask, the clear handle nowhere on the page; no AI badge.
 *   2. Pause with a reason: the row reads PAUSED, the PAUSED event names the person and the reason; the Account
 *      Aggregator Fetch beside the card is disabled at once (no reload) and after a real reload, with its reason.
 *   3. Resume: the Fetch opens a dialog whose only choice is the live consent; the request (answered here, never sent)
 *      names it as consentRef and carries no consentHandle.
 *   4. An ANALYST (no aa-consent-manage) sees Register and the row's moves disabled with the reason.
 *   5. The moves follow effectiveStatus: the list answer with this row read {status: ACTIVE, effectiveStatus: EXPIRED}
 *      shows an EXPIRED chip and no Pause / Resume / Revoke.
 * Finally the policy is put back as found: it is read before it is switched on (a marker file in the OS temp dir
 * records that it was found OFF, so a run that died before its restore is put right by the next one), and the restore
 * asserts the shared policy reads active: false. AA_UI_PLANT_FAILURE=after-enable (test-only) fails the run right
 * after the switch-on, to prove that.
 * Usage: node e2e/aa_consent_ui.mjs [screenshot dir]   (Vite on :5173, gateway on :8080)
 */
import { execFileSync } from "node:child_process";
import path from "node:path";
import { FRONTEND, chromePath, loadPlaywright, login } from "./e2e_common.mjs";
const { name: PW_NAME, pw } = loadPlaywright();
const BASE = process.env.E2E_BASE_URL || "http://localhost:5173";
const GW = process.env.E2E_GATEWAY_URL || "http://localhost:8080";
const OUT = process.argv[2] || "/tmp/aa-consent-ui"; (await import("node:fs")).mkdirSync(OUT, { recursive: true });

const results = [];
const ok = (name, cond, detail = "") => { results.push([name, !!cond]); console.log(`  ${cond ? "PASS" : "FAIL"}  ${name}${cond ? "" : "  " + String(detail).slice(0, 500)}`); };
const SCRIPTS = path.resolve(FRONTEND, "..", "scripts");
const py = (code) => JSON.parse(execFileSync("python3", ["-c", code], { encoding: "utf8", timeout: 300000 }).trim().split("\n").pop());
const SUF = Date.now().toString(36).toUpperCase();
const CLEAR = `clear.${SUF.toLowerCase()}@aa-ui`;

// ---------------------------------------------------------------- 0. fixture
// The policy is the SHARED stack's, so it is read (and its state written to a marker file) in its own call BEFORE it
// is switched on: the restore below rests on that reading, never on a later fixture step having succeeded.
const PY_HEAD = `
import sys, json
sys.path.insert(0, ${JSON.stringify(SCRIPTS)})
import _aa_consent_fixture as AAC
cfg = ${JSON.stringify(GW + "/config")}
`;
const fs = await import("node:fs");
const os = await import("node:os");
const MARKER = path.join(os.tmpdir(), "aa_consent_ui.policy-found.json");
const PLANT = process.env.AA_UI_PLANT_FAILURE || "";     // test-only: "after-enable" proves the restore
const policyActive = () => py(PY_HEAD + `
p = AAC.policy(cfg)
print(json.dumps({"held": p is not None, "active": (p or {}).get("active")}))
`);
const putBackOff = () => execFileSync("python3", ["-c", PY_HEAD + `
p = AAC.policy(cfg)
if p and p.get("active") is True: AAC.set_policy(cfg, dict(p, active=False))
`], { encoding: "utf8", timeout: 120000 });
let found = null;   // the policy as this run found it, read before anything is switched on
let fx = null;
let browser = null;
const restore = () => {
  if (!found || found.active !== false) return;   // found ON (or unread): nothing of ours to put back
  try {
    putBackOff();
    fs.rmSync(MARKER, { force: true });
    console.log("  NOTE  AA_CONSENT_POLICY put back OFF");
  } catch (e) { ok("cleanup: the policy is put back as found", false, String(e?.message ?? e)); }
  try {
    const after = policyActive();
    ok("cleanup: the shared policy reads active: false afterwards", after.active === false, JSON.stringify(after));
  } catch (e) { ok("cleanup: the shared policy reads active: false afterwards", false, String(e?.message ?? e)); }
};

try {
  // A previous run that died before its restore left the marker: put the policy it switched on back OFF first.
  if (fs.existsSync(MARKER)) {
    const left = JSON.parse(fs.readFileSync(MARKER, "utf8"));
    if (left.foundActive === false && policyActive().active === true) {
      putBackOff();
      console.log("  NOTE  a previous run left AA_CONSENT_POLICY on: put back OFF before starting");
    }
    fs.rmSync(MARKER, { force: true });
  }
  found = policyActive();
  if (found.active === false) fs.writeFileSync(MARKER, JSON.stringify({ foundActive: false, at: new Date().toISOString() }));
  fx = py(PY_HEAD + `
import _knowledge_harness as K
cpu = ${JSON.stringify(GW + "/counterparty")}
AAC.enable_policy(cfg)
if ${JSON.stringify(PLANT)} == "after-enable":
    raise SystemExit("PLANTED FAILURE after enable_policy (AA_UI_PLANT_FAILURE=after-enable)")
cp = K.make_cp("AaUi", "rm.user")
key = "CNS-AAUI-" + ${JSON.stringify(SUF)}
AAC.consent_record(cfg, key, cp["reference"])
print(json.dumps({"cpId": cp["id"], "cpRef": cp["reference"], "recordKey": key}))
`);
  ok("fixture: the policy on, a counterparty and its approved CONSENT_RECORD", !!fx.cpRef && !!fx.recordKey, JSON.stringify(fx));
} catch (e) {
  fx = null;
  ok("fixture: the policy on, a counterparty and its approved CONSENT_RECORD", false, String(e?.stderr || e?.stdout || e?.message || e));
}

const EXE = PW_NAME === "playwright-core" ? chromePath() : undefined;
const shot = async (page, name, sel) => {
  try { const el = sel ? page.locator(sel).first() : page; await el.screenshot({ path: `${OUT}/${name}.png`, timeout: 10000 }); }
  catch (e) { console.log(`  NOTE  screenshot ${name} not taken (${String(e?.message ?? e).split("\n")[0]})`); }
};
const dialog = (page) => page.locator('[role="dialog"]:not(.dp-pop)').last();
const card = (page) => page.locator("[data-aa-consents]").first();
const row = (page) => card(page).locator(`tr:has-text("${fx.ref}")`).first();
const aaRow = (page) => page.locator('tr:has-text("Account Aggregator bank statement")').first();
const until = async (cond, ms = 15000) => {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await cond()) return true; await new Promise((r) => setTimeout(r, 200)); }
  return !!(await cond());
};
const openTabOn = async (page, who) => {
  await login(page, who);
  await page.goto(`${BASE}/#/counterparties?cp=${encodeURIComponent(fx.cpRef)}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector('[role="tab"]:has-text("External data"), .tabs button:has-text("External data")', { timeout: 25000 });
  await page.locator('[role="tab"]:has-text("External data"), .tabs button:has-text("External data")').first().click();
  await card(page).waitFor({ state: "visible", timeout: 25000 });
  await row(page).waitFor({ state: "visible", timeout: 25000 });
  await page.waitForTimeout(800);
  return page;
};
const openTab = async (who, page0) => {
  const page = page0 ?? await (await browser.newContext({ viewport: { width: 1500, height: 1000 } })).newPage();
  if (!page0) {
    await login(page, who);
    await page.goto(`${BASE}/#/counterparties?cp=${encodeURIComponent(fx.cpRef)}`, { waitUntil: "domcontentloaded" });
  } else {
    await page.reload({ waitUntil: "domcontentloaded" });   // a real reload: every read is made afresh
  }
  await page.waitForSelector('[role="tab"]:has-text("External data"), .tabs button:has-text("External data")', { timeout: 25000 });
  await page.locator('[role="tab"]:has-text("External data"), .tabs button:has-text("External data")').first().click();
  await card(page).waitFor({ state: "visible", timeout: 25000 });
  if (fx.ref) await row(page).waitFor({ state: "visible", timeout: 25000 });
  await page.waitForTimeout(800);
  return page;
};
const statusOf = async (page) => row(page).locator("[data-status]").first().getAttribute("data-status");
const move = async (page, verb, reason) => {
  await row(page).locator(`button:has-text("${verb}")`).first().click();
  await dialog(page).locator("textarea").first().fill(reason);
  const answered = page.waitForResponse((r) => r.request().method() === "POST"
    && r.url().split("?")[0].endsWith(`/${verb.toLowerCase()}`), { timeout: 30000 });
  await dialog(page).locator(`button:has-text("${verb}")`).last().click();
  const r = await answered;
  if (r.status() !== 200) console.log(`  NOTE  ${verb} answered ${r.status()}`);
  await dialog(page).waitFor({ state: "hidden", timeout: 20000 }).catch(() => undefined);
};

try {
  if (fx) {
    browser = await pw.chromium.launch(EXE ? { executablePath: EXE, headless: true, args: ["--no-sandbox"] } : {});
    console.log("== 1. the RM registers a consent through the dialog; the customer's handle masked ==");
    const page = await openTab("rm.user");
    const fetch0 = aaRow(page).locator('button:has-text("Fetch"), button:has-text("Refresh")').first();
    ok("with no consent the Account Aggregator Fetch is disabled", await fetch0.isDisabled(), "");
    const day = (n) => { const d = new Date(); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
    const handle = `AAH-UI-${SUF}`;
    await card(page).locator('button:has-text("Register a consent")').first().click();
    const f = (label) => dialog(page).locator(`.field:has-text("${label}")`).locator("input, select, textarea").first();
    await f("Account Aggregator (provider)").selectOption("STUB_AA");
    await f("Consent handle (issued by the AA)").fill(handle);
    await f("Customer's AA handle").fill(CLEAR);
    await f("Purpose code").fill("AA_CREDIT_APPRAISAL");
    await f("FI types").fill("DEPOSIT");
    // The dialog's date fields are the app's own calendar (a trigger button and a popup grid, no text input):
    // open it, walk the roving day from today by weeks then days, and commit with Enter.
    const pickDate = async (label, offset) => {
      await dialog(page).locator(`.field:has-text("${label}")`).locator("button.dp-trigger").first().click();
      const pop = page.locator(".dp-pop").last();
      await pop.waitFor({ state: "visible", timeout: 10000 });
      const back = offset < 0, n = Math.abs(offset);
      for (let i = 0; i < Math.floor(n / 7); i++) await page.keyboard.press(back ? "ArrowUp" : "ArrowDown");
      for (let i = 0; i < n % 7; i++) await page.keyboard.press(back ? "ArrowLeft" : "ArrowRight");
      await page.keyboard.press("Enter");
      await pop.waitFor({ state: "hidden", timeout: 10000 });
    };
    await pickDate("Data from", -390);
    await pickDate("Data to", 0);
    await pickDate("Consent valid from", 0);
    await pickDate("Consent valid until", 330);
    await f("Fetch type").selectOption("PERIODIC");
    await f("Frequency unit (periodic)").selectOption("MONTH");
    await f("Requests per unit (periodic)").fill("4");
    await f("CONSENT_RECORD key").fill(fx.recordKey);
    await shot(page, "00-register-dialog", '[role="dialog"]');
    // The dialog closes on the click; the register POST is still in flight. Wait for its answer.
    const posted = page.waitForResponse((r) => r.request().method() === "POST"
      && /\/counterparty\/api\/aa-consents$/.test(r.url().split("?")[0]), { timeout: 30000 });
    await dialog(page).locator('button:has-text("Register")').last().click();
    const pr = await posted;
    ok("the register POST is answered 200", pr.status() === 200, `${pr.status()}`);
    await dialog(page).waitFor({ state: "hidden", timeout: 20000 }).catch(() => undefined);
    const listed = await (await fetch(`${GW}/counterparty/api/aa-consents?counterpartyRef=${encodeURIComponent(fx.cpRef)}`,
      { headers: { "X-Actor": "rm.user" } })).json().catch(() => null);
    const mine = (Array.isArray(listed) ? listed : []).find((c) => c.consentHandle === handle);
    fx.ref = mine?.reference; fx.masked = mine?.customerHandleMasked;
    ok("the dialog registered the consent (the server lists it, masked)", !!fx.ref && !!fx.masked && !String(fx.masked).includes(CLEAR),
      JSON.stringify(listed).slice(0, 400));
    await row(page).waitFor({ state: "visible", timeout: 20000 });
    const text = await page.locator(".content").innerText();
    ok("the card lists the consent ACTIVE", (await statusOf(page)) === "ACTIVE", await row(page).innerText());
    ok("the customer's AA handle shows only as the server's mask", fx.masked !== CLEAR && /[*•]/.test(fx.masked)
      && (await row(page).innerText()).includes(fx.masked), fx.masked);
    ok("the clear customer handle is nowhere on the page", !text.includes(CLEAR) && !(await page.content()).includes(CLEAR), "");
    ok("no AI badge on the consents card", (await card(page).locator(".badge-ai, [data-lane='ai']").count()) === 0, "");
    await shot(page, "01-consents-card", "[data-aa-consents]");

    console.log("== 2. pause with a reason ==");
    const reason = `Customer asked to hold the fetch (${SUF})`;
    await move(page, "Pause", reason);
    ok("the row reads PAUSED", await until(async () => (await statusOf(page)) === "PAUSED"), await row(page).innerText());
    const fold = card(page).locator(`text=${fx.ref} · events`).first();
    if (await fold.count()) await fold.click();
    const paused = card(page).locator(`table:has(th:has-text("Reason")) tr:has([data-status="PAUSED"])`).first();
    const pausedText = (await paused.count()) ? await paused.innerText() : "";
    ok("the PAUSED event names the person and the reason", pausedText.includes("rm.user") && pausedText.includes(reason)
      && pausedText.includes("HUMAN"), pausedText.slice(0, 400));
    const fetchBtn = aaRow(page).locator('button:has-text("Fetch"), button:has-text("Refresh")').first();
    ok("with no reload, the Account Aggregator Fetch is disabled at once (no live consent)",
      await until(async () => await fetchBtn.isDisabled()), "");
    await openTab("rm.user", page);
    ok("after a reload, the Account Aggregator Fetch is still disabled", await fetchBtn.isDisabled(), "");
    ok("...with its reason in words", (await aaRow(page).innerText()).includes("No live Account Aggregator consent is registered"),
      await aaRow(page).innerText());

    console.log("== 3. resume; the fetch names the live consent ==");
    await move(page, "Resume", `Customer released the hold (${SUF})`);
    ok("the row reads ACTIVE again", await until(async () => (await statusOf(page)) === "ACTIVE"), await row(page).innerText());
    ok("with no reload, the Account Aggregator Fetch is enabled again",
      await until(async () => !(await aaRow(page).locator('button:has-text("Fetch"), button:has-text("Refresh")').first().isDisabled())), "");
    await openTab("rm.user", page);
    let sent = null;
    await page.route(/\/origination\/api\/external-data\/counterparties\/[^/]+\/AA\/fetch/, async (route) => {
      sent = route.request().postDataJSON();
      await route.fulfill({ status: 409, contentType: "application/json", body: JSON.stringify({ message: "answered by the browser probe; nothing sent" }) });
    });
    await aaRow(page).locator('button:has-text("Fetch"), button:has-text("Refresh")').first().click();
    const sel = dialog(page).locator("select").first();
    await sel.waitFor({ state: "visible", timeout: 15000 });
    const opts = (await sel.locator("option").evaluateAll((os) => os.map((o) => o.value))).filter(Boolean);
    ok("the fetch dialog offers exactly the live consent", opts.length === 1 && opts[0] === fx.ref, JSON.stringify(opts));
    await sel.selectOption(fx.ref);
    await shot(page, "02-fetch-dialog", '[role="dialog"]');
    await dialog(page).locator('button:has-text("Fetch"), button:has-text("Refresh")').last().click();
    ok("the request names the consent as consentRef and carries no consentHandle",
      await until(async () => sent !== null) && sent.consentRef === fx.ref && !("consentHandle" in sent), JSON.stringify(sent));
    await page.context().close();

    console.log("== 4. an ANALYST cannot register or move a consent ==");
    const ap = await openTab("analyst.user");
    const reg = card(ap).locator('button:has-text("Register a consent")').first();
    ok("Register is disabled for an ANALYST", await reg.isDisabled(), "");
    ok("...with the reason in words", (await card(ap).innerText()).includes("aa-consent-manage"), "");
    ok("the row's Pause is disabled too", await row(ap).locator('button:has-text("Pause")').first().isDisabled(), "");
    await ap.context().close();

    console.log("== 5. the moves follow effectiveStatus: a row stored ACTIVE but derived EXPIRED offers none ==");
    // The server derives EXPIRED at read time (validUntil before today, UTC) before any write records it, so a row can
    // read {status: ACTIVE, effectiveStatus: EXPIRED}. The answers are the server's own, with only that field of this
    // consent changed (status pinned ACTIVE).
    const ep = await (await browser.newContext({ viewport: { width: 1500, height: 1000 } })).newPage();
    let rewritten = 0;
    // the card reads the list, then each consent's detail (its rows are the details): both answers are rewritten
    const derive = (c) => c && c.reference === fx.ref ? (rewritten++, { ...c, status: "ACTIVE", effectiveStatus: "EXPIRED" }) : c;
    await ep.route(/\/counterparty\/api\/aa-consents(\?|\/AAC-[0-9]+$)/, async (route) => {
      try {
        const resp = await route.fetch();
        const body = await resp.json().catch(() => null);
        const out = Array.isArray(body) ? body.map(derive) : derive(body);
        await route.fulfill({ response: resp, body: JSON.stringify(out), contentType: "application/json" });
      } catch (e) { console.log(`  NOTE  route error ${String(e?.message ?? e)}`); await route.continue().catch(() => undefined); }
    });
    await openTabOn(ep, "rm.user");
    const er = row(ep);
    await shot(ep, "03-derived-expired", "[data-aa-consents]");
    ok("the derived-expired row shows an EXPIRED chip", (await statusOf(ep)) === "EXPIRED",
      `${await statusOf(ep)} | ${(await card(ep).innerText()).slice(0, 600)}`);
    ok("...and offers no Pause", (await er.locator('button:has-text("Pause")').count()) === 0, await er.innerText());
    ok("...and no Revoke", (await er.locator('button:has-text("Revoke")').count()) === 0, await er.innerText());
    ok("...and no Resume", (await er.locator('button:has-text("Resume")').count()) === 0, await er.innerText());
    ok("...(the server's answers, with that one consent rewritten)", rewritten > 0, `${rewritten}`);
    await ep.context().close();
  }
} catch (e) {
  ok("the browser run completed", false, String(e?.stack ?? e));
} finally {
  if (browser) await browser.close().catch(() => undefined);
  restore();
}
const failed = results.filter(([, c]) => !c).length;
console.log(`\n== aa_consent_ui: ${results.length - failed} passed, ${failed} failed ==`);
process.exit(failed ? 1 : 0);
