#!/usr/bin/env node
/**
 * Theme P week 4 (P1) — the People tab's lifecycle additions, against a running Vite (:5173) and stack (:8080).
 *
 * Fixtures through the gateway: a BH-CBB counterparty with a PERSON UBO node linked to an UNVERIFIED person, a profile
 * key person not yet in the register, and the individuals policy's KYC sign-off gate ON for BH-CBB (maker-checker,
 * restored on exit). Then, as COMPLIANCE:
 *   1. the KYC people readiness card says the gate is in force and holds the sign-off back, naming the person; it is
 *      DETERMINISTIC and carries no AI badge;
 *   2. on KYC & CDD, "Sign off CDD / Verify KYC" is blocked and names the same reason before the click;
 *   3. "People named elsewhere" lists the key person OPEN; linking a registered person through it turns the row LINKED
 *      (the server's own answer) and adds the role to the People table;
 *   4. dismissing a candidate asks for a reason and keeps it listed as DISMISSED;
 *   5. with FIELD_POLICY INDIVIDUAL authored to require nationality (restored on exit), the register form names the
 *      bank's label and keeps "Register person" disabled until it is given;
 *   6. no clear national ID or date of birth on the page.
 */
import { BASE, launch, login, gw } from "./e2e_common.mjs";

const MAKER = "master.maker", CHECKER = "master.checker";
const SUF = String(Date.now()).slice(-7);
let pass = 0, fail = 0;
const check = (name, ok, detail = "") => {
  if (ok) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}  ${String(detail).slice(0, 400)}`); }
};
const must = (r, label) => {
  if (r.status !== 200) throw new Error(`${label}: ${r.status} ${JSON.stringify(r.data).slice(0, 300)}`);
  return r.data;
};
async function approve(type, key, payload) {
  const sub = must(await gw("POST", `/config/api/masters/${type}`, { recordKey: key, payload, comment: "individuals_lifecycle_ui" }, MAKER), `submit ${type}`);
  must(await gw("POST", `/config/api/masters/records/${sub.id}/approve`, undefined, CHECKER), `approve ${type}`);
}
const canon = (o) => JSON.stringify(o, (k, v) => (v && typeof v === "object" && !Array.isArray(v)
  ? Object.fromEntries(Object.keys(v).sort().map((x) => [x, v[x]])) : v));
const rand = (lo, hi) => Math.floor(lo + Math.random() * (hi - lo));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const today = new Date().toISOString().slice(0, 10);

const pol0 = must(await gw("GET", "/config/api/masters/INDIVIDUAL_IDENTITY_POLICY/DEFAULT"), "identity policy").payload;
const fp0 = must(await gw("GET", "/config/api/masters/FIELD_POLICY/INDIVIDUAL"), "field policy").payload;
let gateOn = false, fpChanged = false;
const { browser } = await launch();
try {
  await approve("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT", { ...structuredClone(pol0), kycSignOffGate: [{
    jurisdictions: ["BH-CBB"], appliesTo: "NEW_COUNTERPARTIES", effectiveFrom: today, roles: ["UBO", "GUARANTOR"],
    requireUboCoverage: true }] });
  gateOn = true;
  const cp = must(await gw("POST", "/counterparty/api/counterparties", {
    legalName: `Lifecycle UI ${SUF} W.L.L.`, legalForm: "PRIVATE_LTD", registrationNo: `${rand(10000, 99999)}-${rand(1, 9)}`,
    jurisdiction: "BH-CBB", segment: "MID_CORPORATE", sector: "STEEL", country: "BH", presentationCurrency: "BHD",
    listedEntity: false, regulatedFi: false, pep: false, adverseMedia: false, highRiskJurisdiction: false,
    complexOwnership: false, rmId: "rm.user",
  }, "rm.user"), "counterparty");
  must(await gw("PUT", `/counterparty/api/counterparties/${cp.id}/profile`, {
    incorporationDate: "2012-04-01", ownershipType: "PRIVATE", customerRiskCategory: "MEDIUM",
    keyPersons: [{ personType: "DIRECTOR", name: `Salman Faraj ${SUF}`, designation: "DIRECTOR" },
      { personType: "DIRECTOR", name: `Huda Isa ${SUF}`, designation: "DIRECTOR" }],
  }, "rm.user"), "profile");
  must(await gw("POST", `/counterparty/api/counterparties/${cp.id}/ubo`, {
    nodes: [{ key: "ROOT", name: cp.legalName, type: "ROOT", country: "BH", confidence: 1 },
      { key: "P1", name: `Maryam Saleh ${SUF}`, type: "PERSON", country: "BH", confidence: 0.95 }],
    edges: [{ parent: "P1", child: "ROOT", ownershipPct: 0.6 }] }, "compliance.officer"), "UBO graph");
  const clear = [String(rand(100000000, 999999999)), String(rand(100000000, 999999999))];
  const dobs = [`19${rand(50, 79)}-0${rand(1, 9)}-1${rand(0, 9)}`, `19${rand(50, 79)}-0${rand(1, 9)}-2${rand(0, 8)}`];
  const ubo = must(await gw("POST", "/counterparty/api/individuals", { fullName: `Maryam Saleh ${SUF}`, idType: "CPR",
    issuingCountry: "BH", nationalId: clear[0], nationality: "BH", dateOfBirth: dobs[0], idExpiry: "2032-03-31" }, "rm.user"), "register UBO");
  const kp = must(await gw("POST", "/counterparty/api/individuals", { fullName: `Salman Faraj ${SUF}`, idType: "CPR",
    issuingCountry: "BH", nationalId: clear[1], nationality: "BH", dateOfBirth: dobs[1], idExpiry: "2033-03-31" }, "rm.user"), "register key person");
  must(await gw("POST", `/counterparty/api/counterparties/${cp.id}/individuals`, { individualRef: ubo.reference, role: "UBO", uboNodeKey: "P1" }, "rm.user"), "link UBO");

  const page = await browser.newPage({ viewport: { width: 1500, height: 950 } });
  await login(page, "compliance.officer");
  await page.goto(`${BASE}/#/counterparties?cp=${encodeURIComponent(cp.reference)}`, { waitUntil: "domcontentloaded" });
  const tab = async (label) => {
    await page.waitForSelector(`[role="tab"]:has-text("${label}"), .tabs button:has-text("${label}")`, { timeout: 25000 });
    await page.locator(`[role="tab"]:has-text("${label}"), .tabs button:has-text("${label}")`).first().click();
  };
  const cardOf = (title) => page.locator(`h3:text-is("${title}")`)
    .locator("xpath=ancestor::div[contains(concat(' ', normalize-space(@class), ' '), ' card ')][1]");

  console.log("== 1. the readiness card ==");
  await tab("People");
  await page.waitForSelector('h3:text-is("KYC sign-off: people")', { timeout: 20000 });
  const rc = cardOf("KYC sign-off: people");
  const rtext = await rc.innerText();
  check("the card says the gate is in force and the sign-off is held back, naming the person",
    /in force/i.test(rtext) && /held back/i.test(rtext) && rtext.includes(ubo.reference), rtext.slice(0, 400));
  check("...DETERMINISTIC, no AI badge", (await rc.locator('[data-lane="det"]').count()) > 0
    && (await rc.locator('[data-lane="ai"], .badge-ai').count()) === 0, "");

  console.log("== 2. the sign-off button says why before the click ==");
  await tab("KYC & CDD");
  const gate = page.locator('.gate-btn:has(button:has-text("Verify KYC"))').first();
  await gate.waitFor({ timeout: 20000 });
  const gtext = await gate.innerText();
  check("'Sign off CDD / Verify KYC' is blocked naming the people reason",
    (await gate.locator("button").isDisabled()) && /Verify the counterparty's people before sign-off/.test(gtext)
    && gtext.includes(ubo.reference), gtext.slice(0, 300));

  console.log("== 3. absorbing a candidate ==");
  await tab("People");
  await page.waitForSelector('h3:text-is("People named elsewhere")', { timeout: 20000 });
  const cc = cardOf("People named elsewhere");
  const row = cc.locator(`tr:has-text("Salman Faraj ${SUF}")`);
  await row.waitFor({ timeout: 20000 });
  check("the profile key person is listed OPEN", (await row.locator('[data-status="OPEN"]').count()) === 1, await row.innerText());
  await row.locator('button:has-text("Link a person")').click();
  const form = cc.locator(".individual-absorb");
  await form.waitFor({ timeout: 10000 });
  await form.locator("input").first().fill(kp.reference);
  const desig = form.locator("select").nth(1);
  if (await desig.count()) {
    const v = await desig.inputValue();
    if (!v) await desig.selectOption("DIRECTOR");
  }
  await form.locator('button:has-text("Link person")').click();
  await cc.locator(`tr:has-text("Salman Faraj ${SUF}") [data-status="LINKED"]`).waitFor({ timeout: 20000 }).catch(() => null);
  const after = await gw("GET", `/counterparty/api/individuals/candidates?counterpartyId=${cp.id}`, undefined, "compliance.officer");
  const srv = (after.data?.candidates ?? []).find((c) => String(c.name).includes("Salman Faraj"));
  check("the row turns LINKED, as the server says", srv?.state === "LINKED" && srv?.individualRef === kp.reference
    && (await cc.locator(`tr:has-text("Salman Faraj ${SUF}") [data-status="LINKED"]`).count()) === 1, JSON.stringify(srv));
  const people = page.locator(`tr:has-text("${kp.reference}")`);
  await people.first().waitFor({ timeout: 15000 }).catch(() => null);
  check("...and the People table shows the person's key-person role", (await people.count()) > 0
    && /KEY PERSON/.test(await people.first().innerText()), "");
  // P2a: the person's card offers screening only when the individuals policy names a screening domain (not as shipped)
  await people.first().locator('button:has-text("ID&V")').click();
  await page.waitForSelector(`h3:text-is("ID&V · ${kp.reference}")`, { timeout: 15000 }).catch(() => null);
  const notCfg = page.locator('text=Per-person screening is not configured');
  await notCfg.first().waitFor({ timeout: 15000 }).catch(() => null);
  check("the person's card says per-person screening is not configured (shipped), with no 'Screen person' button",
    (await notCfg.count()) > 0 && (await page.locator('button:has-text("Screen person")').count()) === 0, "");
  // P2c: the connected-exposure card quotes counterparty-service's groups and each group's basis verbatim
  const srvExp = await gw("GET", `/counterparty/api/individuals/${encodeURIComponent(kp.reference)}/exposure`, undefined, "compliance.officer");
  const expCard = page.locator(".card", { has: page.locator(`h3:text-is("Connected exposure · ${kp.reference}")`) }).first();
  await expCard.waitFor({ timeout: 15000 }).catch(() => null);
  const expText = await expCard.innerText().catch(() => "");
  const conn = (srvExp.data?.groups ?? []).find((g) => g.key === "CONNECTED");
  check("the exposure card shows the key person's CONNECTED group with the server's basis",
    srvExp.status === 200 && !!conn && /As owner or key person/.test(expText)
    && expText.includes(String(conn.basis ?? "").replace(/_/g, " ").toLowerCase()), `${srvExp.status} ${JSON.stringify(conn)} | ${expText.slice(0, 300)}`);

  console.log("== 4. dismissing a candidate ==");
  const row2 = cc.locator(`tr:has-text("Huda Isa ${SUF}")`);
  await row2.locator('button:has-text("Dismiss")').click();
  const dlg = page.locator('[role="dialog"]');
  await dlg.waitFor({ timeout: 10000 });
  const confirmBtn = dlg.locator('button:has-text("Dismiss")').last();
  check("the dialog asks for a reason before it dismisses", await confirmBtn.isDisabled(), "");
  await dlg.locator("textarea").fill("Not a person the bank must register (individuals_lifecycle_ui)");
  await confirmBtn.click();
  await cc.locator(`tr:has-text("Huda Isa ${SUF}") [data-status="DISMISSED"]`).waitFor({ timeout: 15000 }).catch(() => null);
  check("the candidate is kept as DISMISSED with its reason",
    (await cc.locator(`tr:has-text("Huda Isa ${SUF}") [data-status="DISMISSED"]`).count()) === 1
    && (await cc.locator(`tr:has-text("Huda Isa ${SUF}")`).innerText()).includes("Not a person the bank must register"), "");

  console.log("== 5. FIELD_POLICY INDIVIDUAL on the register form ==");
  const fp = structuredClone(fp0);
  for (const f of fp.fields) if (f.field === "nationality") Object.assign(f, { label: "Nationality of record", required: true });
  await approve("FIELD_POLICY", "INDIVIDUAL", fp);
  fpChanged = true;
  await sleep(6500);
  const p2 = await browser.newPage({ viewport: { width: 1500, height: 950 } });
  await login(p2, "rm.user");
  await p2.goto(`${BASE}/#/counterparties?cp=${encodeURIComponent(cp.reference)}`, { waitUntil: "domcontentloaded" });
  await p2.waitForSelector('[role="tab"]:has-text("People"), .tabs button:has-text("People")', { timeout: 25000 });
  await p2.locator('[role="tab"]:has-text("People"), .tabs button:has-text("People")').first().click();
  await p2.locator('button:has-text("Register person")').first().click();
  const reg = p2.locator(".form-grid").first();
  await reg.waitFor({ timeout: 10000 });
  await p2.waitForSelector('text=Nationality of record', { timeout: 15000 }).catch(() => null);
  const inputs = reg.locator("input");
  await inputs.nth(0).fill(`Policy Person ${SUF}`);
  const idSel = reg.locator("select").first();
  const idCode = await idSel.evaluate((el) => [...el.options].map((o) => o.value).find((v) => v === "CPR") ?? "");
  if (idCode) await idSel.selectOption(idCode);
  await reg.locator('input[autocomplete="off"]').fill(String(rand(100000000, 999999999)));
  const regBtn = p2.locator('button:has-text("Register person")').last();
  const regText = await p2.locator(".content").innerText();
  check("the form uses the bank's label and keeps 'Register person' disabled, naming the gap",
    regText.includes("Nationality of record") && await regBtn.isDisabled()
    && /Required by the field rules: Nationality of record/.test(regText), regText.slice(0, 200));
  await reg.locator('input[maxlength="2"]').nth(1).fill("BH");
  check("...given, it is enabled", await regBtn.isEnabled(), "");
  await p2.close();

  console.log("== 6. no clear ID or date of birth; no raw JSON ==");
  // the whole document, dialogs and portals included (review T8), not only the content pane
  const body = await page.locator("body").innerText();
  check("no clear national ID or date of birth on the page", !clear.some((c) => body.includes(c)) && !dobs.some((d) => body.includes(d)), "");
  const rawJson = await page.evaluate(() => {
    const out = [];
    const walk = (n) => {
      if (n.nodeType === 1 && (n.closest?.("[data-raw-json-editor]") || ["SCRIPT", "STYLE"].includes(n.tagName))) return;
      if (n.nodeType === 3 && /\{\s*"[^"]+"\s*:|"[A-Za-z_]+"\s*:\s*["{\[\d]/.test(n.textContent ?? "")) out.push(n.textContent.slice(0, 120));
      for (const c of n.childNodes ?? []) walk(c);
    };
    walk(document.body);
    return out;
  });
  check("no raw JSON anywhere on the People tab (outside an Advanced · raw JSON editor)", rawJson.length === 0, rawJson.join(" | "));
} catch (e) {
  check("the suite ran to completion", false, e?.stack ?? e);
} finally {
  // a failed restore leaves the shared stack changed: it is a FAIL, read back, never a warning (review T6)
  const restore = async (type, key, payload, label) => {
    const err = await approve(type, key, payload).then(() => null, (e) => e.message);
    const now = await gw("GET", `/config/api/masters/${type}/${key}`);
    check(`cleanup: ${label} restored as found (read back)`, !err && now.status === 200
      && canon(now.data?.payload) === canon(payload), err ?? `${now.status}`);
  };
  if (fpChanged) await restore("FIELD_POLICY", "INDIVIDUAL", fp0, "FIELD_POLICY INDIVIDUAL");
  // the screens cache a form's field policy for a few seconds: wait it out, so the next browser suite does not open
  // the register form under this suite's rule (individuals_ui did, once, right after this suite)
  if (fpChanged) await sleep(6500);
  if (gateOn) await restore("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT", pol0, "the individuals policy");
  await browser.close();
}
console.log(`\nindividuals_lifecycle_ui: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
