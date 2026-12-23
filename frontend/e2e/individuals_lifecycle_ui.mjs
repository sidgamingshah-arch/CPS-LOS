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
 *   3b. "Register this person" on a candidate row opens the register form with the candidate's name prefilled (no ID);
 *      registering it opens the absorb form on the new reference ("Absorb into IND-…"), and absorbing turns the row
 *      LINKED to that person, as the server says — review d-conformance-1;
 *   3c. registering an identity the register already holds is the server's 409: the notice names the held reference
 *      (never the clear ID) and offers "Absorb into IND-…"; that opens the absorb form on the HELD reference, and
 *      absorbing turns the row LINKED to it, as the server says — review round 2 (the 409 branch of d-conformance-1);
 *   4. dismissing a candidate asks for a reason and keeps it listed as DISMISSED;
 *   4b. with the policy's screening block approved and STUB_SCREENING_RT_PERSON pointed at the contract stub
 *      (scripts/external_data_stub.py on an OS-assigned loopback port, approved by maker-checker; both restored on exit
 *      and read back), "Screen person" on a key person's card asks for confirmation, the screening lands, and the
 *      card's chip shows the server's state with its label and tone (CLEAR · "Clear" · ok) — review d-conformance-3;
 *   5. with FIELD_POLICY INDIVIDUAL authored to require nationality (restored on exit), the register form names the
 *      bank's label and keeps "Register person" disabled until it is given;
 *   6. no clear national ID or date of birth on the page.
 */
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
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
const PROVIDER = "STUB_SCREENING_RT_PERSON";
const prov0 = must(await gw("GET", `/config/api/masters/EXTERNAL_DATA_PROVIDER/${PROVIDER}`), "person-screening provider").payload;
let gateOn = false, fpChanged = false, provChanged = false, stubProc = null;

/** The contract stub on an OS-assigned port, answering the person domain with a clean result (the screening suite's
 *  canned answer); resolves to its base URL. */
function startStub() {
  const scripts = fileURLToPath(new URL("../../scripts", import.meta.url));
  const code = [
    "import sys, time", `sys.path.insert(0, ${JSON.stringify(scripts)})`, "import external_data_stub as XS",
    "XS.EXTRA['screening_rt_person'] = lambda subject, mode: {'screenedName': subject.get('personName') or 'Unknown',"
      + " 'lists': ['UN', 'OFAC', 'EU', 'LOCAL'], 'matches': []}",
    "s = XS.Stub()", "print(s.base, flush=True)", "while True: time.sleep(3600)",
  ].join("\n");
  stubProc = spawn("python3", ["-I", "-c", code], { stdio: ["ignore", "pipe", "inherit"] });
  return new Promise((resolve, reject) => {
    const t = setTimeout(() => reject(new Error("the contract stub did not start")), 15000);
    createInterface({ input: stubProc.stdout }).once("line", (l) => { clearTimeout(t); resolve(l.trim()); });
    stubProc.once("exit", (c) => { clearTimeout(t); reject(new Error(`the contract stub exited (${c})`)); });
  });
}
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
      { personType: "DIRECTOR", name: `Huda Isa ${SUF}`, designation: "DIRECTOR" },
      { personType: "DIRECTOR", name: `Rashid Kamal ${SUF}`, designation: "DIRECTOR" },
      { personType: "DIRECTOR", name: `Noura Hamad ${SUF}`, designation: "DIRECTOR" }],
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

  console.log("== 3b. registering a person from a candidate row, then absorbing it ==");
  const row3 = cc.locator(`tr:has-text("Rashid Kamal ${SUF}")`);
  await row3.waitFor({ timeout: 20000 });
  await row3.locator('button:has-text("Register this person")').click();
  const rstack = cc.locator(".individual-candidate-register");
  await rstack.waitFor({ timeout: 10000 });
  check("'Register this person' opens the register form, the candidate's name prefilled and no ID",
    (await rstack.locator("input").first().inputValue()) === `Rashid Kamal ${SUF}`
    && (await rstack.locator('input[autocomplete="off"]').inputValue()) === "", "");
  await rstack.locator("select").first().selectOption("CPR");
  clear.push(String(rand(100000000, 999999999)));
  await rstack.locator('input[autocomplete="off"]').fill(clear[clear.length - 1]);
  await rstack.locator('input[maxlength="2"]').nth(1).fill("BH");
  await rstack.locator('button:has-text("Register person")').click();
  const absorbBtn = cc.locator('.individual-absorb button:has-text("Absorb into")');
  await absorbBtn.waitFor({ timeout: 15000 }).catch(() => null);
  const newRef = /Absorb into (\S+)/.exec((await absorbBtn.innerText().catch(() => "")) || "")?.[1] ?? null;
  const form3 = cc.locator(".individual-absorb");
  const desig3 = form3.locator("select").nth(1);
  if (await desig3.count()) {
    if (!(await desig3.inputValue())) await desig3.selectOption("DIRECTOR");
  }
  if (newRef) await absorbBtn.click();
  await cc.locator(`tr:has-text("Rashid Kamal ${SUF}") [data-status="LINKED"]`).waitFor({ timeout: 20000 }).catch(() => null);
  const after3 = await gw("GET", `/counterparty/api/individuals/candidates?counterpartyId=${cp.id}`, undefined, "compliance.officer");
  const srv3 = (after3.data?.candidates ?? []).find((c) => String(c.name).includes("Rashid Kamal"));
  const reg3 = newRef ? await gw("GET", `/counterparty/api/individuals/${encodeURIComponent(newRef)}`, undefined, "compliance.officer") : null;
  check("...registered, the absorb form opens on the new reference, and absorbing turns the row LINKED to it (server)",
    !!newRef && srv3?.state === "LINKED" && srv3?.individualRef === newRef && reg3?.status === 200
    && reg3.data?.fullName === `Rashid Kamal ${SUF}`
    && (await cc.locator(`tr:has-text("Rashid Kamal ${SUF}") [data-status="LINKED"]`).count()) === 1,
    `${newRef} ${JSON.stringify(srv3)}`);

  console.log("== 3c. registering an identity already held: the 409 leads to absorbing the HELD reference ==");
  clear.push(String(rand(100000000, 999999999)));
  dobs.push(`19${rand(50, 79)}-0${rand(1, 9)}-1${rand(0, 9)}`);
  const held = must(await gw("POST", "/counterparty/api/individuals", { fullName: `Noura Hamad ${SUF}`, idType: "CPR",
    issuingCountry: "BH", nationalId: clear.at(-1), nationality: "BH", dateOfBirth: dobs.at(-1), idExpiry: "2035-03-31" }, "rm.user"),
  "register the person already held");
  const row4 = cc.locator(`tr:has-text("Noura Hamad ${SUF}")`);
  await row4.waitFor({ timeout: 20000 });
  await row4.locator('button:has-text("Register this person")').click();
  const rstack4 = cc.locator(".individual-candidate-register");
  await rstack4.waitFor({ timeout: 10000 });
  await rstack4.locator("select").first().selectOption("CPR");
  await rstack4.locator('input[autocomplete="off"]').fill(clear.at(-1));
  await rstack4.locator('input[maxlength="2"]').nth(1).fill("BH");
  await rstack4.locator('button:has-text("Register person")').click();
  const dupBtn = rstack4.locator(`button:has-text("Absorb into ${held.reference}")`);
  await dupBtn.waitFor({ timeout: 15000 }).catch(() => null);
  const dupText = await rstack4.innerText().catch(() => "");
  check("the same identity again: the server's 409, a notice naming the HELD reference and offering 'Absorb into' it (no clear ID)",
    (await dupBtn.count()) === 1 && /already registered/i.test(dupText) && dupText.includes(held.reference)
    && !dupText.includes(clear.at(-1)), dupText.slice(0, 400));
  if (await dupBtn.count()) await dupBtn.click();
  const absorb4 = cc.locator(`.individual-absorb button:has-text("Absorb into ${held.reference}")`);
  await absorb4.waitFor({ timeout: 15000 }).catch(() => null);
  const form4 = cc.locator(".individual-absorb");
  check("...the absorb form opens on the held reference", (await absorb4.count()) === 1
    && (await form4.locator("input").first().inputValue().catch(() => "")) === held.reference, "");
  const desig4 = form4.locator("select").nth(1);
  if (await desig4.count()) {
    if (!(await desig4.inputValue())) await desig4.selectOption("DIRECTOR");
  }
  if (await absorb4.count()) await absorb4.click();
  await cc.locator(`tr:has-text("Noura Hamad ${SUF}") [data-status="LINKED"]`).waitFor({ timeout: 20000 }).catch(() => null);
  const after4 = await gw("GET", `/counterparty/api/individuals/candidates?counterpartyId=${cp.id}`, undefined, "compliance.officer");
  const srv4 = (after4.data?.candidates ?? []).find((c) => String(c.name).includes("Noura Hamad"));
  check("...absorbing turns the row LINKED to the held person (server)", srv4?.state === "LINKED"
    && srv4?.individualRef === held.reference
    && (await cc.locator(`tr:has-text("Noura Hamad ${SUF}") [data-status="LINKED"]`).count()) === 1, JSON.stringify(srv4));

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

  console.log("== 4b. screening a person: the chip is the server's state ==");
  const stubBase = await startStub();
  await approve("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT", { ...structuredClone(pol0), kycSignOffGate: [{
    jurisdictions: ["BH-CBB"], appliesTo: "NEW_COUNTERPARTIES", effectiveFrom: today, roles: ["UBO", "GUARANTOR"],
    requireUboCoverage: true }], screening: { domain: "SCREENING_RT_PERSON", nameKey: "personName",
    nationalityKey: "nationality", validForDays: 365 } });
  await approve("EXTERNAL_DATA_PROVIDER", PROVIDER, { ...structuredClone(prov0), baseUrl: `${stubBase}/pscrui`,
    host: "127.0.0.1", licenceReference: "SUITE-LIC-PSCRUI", coverage: "Global lists (suite)", approved: true });
  provChanged = true;
  // the domain's personName pattern takes letters only: a person whose name carries no run digits
  const TAG = SUF.replace(/\d/g, (d) => "abcdefghij"[Number(d)]);
  clear.push(String(rand(100000000, 999999999)));
  dobs.push(`19${rand(50, 79)}-0${rand(1, 9)}-1${rand(0, 9)}`);
  const sp = must(await gw("POST", "/counterparty/api/individuals", { fullName: `Yusuf Hamdan${TAG}`, idType: "CPR",
    issuingCountry: "BH", nationalId: clear.at(-1), nationality: "BH", dateOfBirth: dobs.at(-1), idExpiry: "2034-03-31" }, "rm.user"),
  "register the person to screen");
  must(await gw("POST", `/counterparty/api/counterparties/${cp.id}/individuals`, { individualRef: sp.reference,
    role: "KEY_PERSON", designation: "DIRECTOR" }, "rm.user"), "link the person to screen");
  await sleep(1000);
  await page.reload({ waitUntil: "domcontentloaded" });
  await tab("People");
  const kpRow = page.locator(`tr:has-text("${sp.reference}")`).first();
  await kpRow.waitFor({ timeout: 20000 });
  await kpRow.locator('button:has-text("ID&V")').click();
  const scard = page.locator(".card", { has: page.locator(`h3:text-is("Screening · ${sp.reference}")`) }).first();
  await scard.waitFor({ timeout: 20000 });
  // the card renders before its screening read answers ("Loading"): wait for the chip, then read it
  await scard.locator('.status-chip[data-status]').first().waitFor({ timeout: 20000 }).catch(() => null);
  check("before: the chip says not screened (NONE)", (await scard.locator('.status-chip[data-status="NONE"]').count()) === 1,
    await scard.innerText());
  await scard.locator('button:has-text("Screen person")').click();
  const sdlg = page.locator('[role="dialog"]');
  await sdlg.waitFor({ timeout: 10000 });
  check("'Screen person' asks for confirmation, saying the date of birth is never sent",
    /date of birth is never sent/i.test(await sdlg.innerText()), "");
  await sdlg.locator('button:has-text("Screen")').last().click();
  await scard.locator('.status-chip[data-status="CLEAR"]').waitFor({ timeout: 30000 }).catch(() => null);
  const srvScr = await gw("GET", `/counterparty/api/individuals/${encodeURIComponent(sp.reference)}/screening?counterpartyId=${cp.id}`,
    undefined, "compliance.officer");
  const chip = scard.locator('.status-chip[data-status]').first();
  const chipState = await chip.getAttribute("data-status").catch(() => null);
  const chipClass = (await chip.getAttribute("class").catch(() => "")) ?? "";
  const chipText = (await chip.innerText().catch(() => "")).trim();
  check("the screening landed: the chip is the server's state with its label and tone (CLEAR · Clear · ok)",
    srvScr.status === 200 && srvScr.data?.screening?.state === "CLEAR" && chipState === "CLEAR"
    && /\bok\b/.test(chipClass) && chipText === "Clear",
    `${srvScr.status} ${srvScr.data?.screening?.state} | ${chipState} | ${chipClass} | ${chipText}`);
  check("...the card lists the recorded screening, asked on a masked subject",
    srvScr.data?.screenings?.length === 1 && (await scard.innerText()).includes(String(srvScr.data.screenings[0].subjectMasked ?? "\u0000")),
    JSON.stringify(srvScr.data?.screenings?.[0] ?? null).slice(0, 200));
  const sbody = await page.locator("body").innerText();
  check("...no clear national ID or date of birth on the page", !clear.some((c) => sbody.includes(c))
    && !dobs.some((d) => sbody.includes(d)), "");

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
  if (provChanged) await restore("EXTERNAL_DATA_PROVIDER", PROVIDER, prov0, "the person-screening stub provider");
  if (stubProc) stubProc.kill();
  await browser.close();
}
console.log(`\nindividuals_lifecycle_ui: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
