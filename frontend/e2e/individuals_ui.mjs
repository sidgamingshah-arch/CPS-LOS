#!/usr/bin/env node
/**
 * Theme P — the People tab on Counterparties, against a running Vite (:5173) and stack (:8080).
 *
 * Fixtures through the gateway: a BH-CBB counterparty with two linked people (a CPR holder and a PAN holder). Then:
 *   1. the RM (no unmasked role) sees the People table with the nationality MASKED, the national ID only as the
 *      server's mask, never in clear, and no date of birth anywhere on the page;
 *   2. a COMPLIANCE reader (an unmasked role) sees the nationality in full;
 *   3. the ID&V card: "Run online check" is offered only for the ID type the policy maps (CPR), not for the PAN;
 *      the card's provenance is DETERMINISTIC + a human gate, never an AI badge; its state chip is the history read's;
 *      a manual check recorded while the integrity read fails says the integrity is unread (never NOT CHECKED) and
 *      clears the recorded file, its picker mounted afresh (the native input holds nothing, so the same file chosen
 *      again is a change the browser reports); a document chosen on one person's card is not carried to the next
 *      person's card;
 *   4. registering an identity that is already held offers to link that person instead;
 *   5. an RM head: "Run online check" follows the server's two gates (individual-maintain AND external-data-fetch, read
 *      from counterparty-service's effective RBAC catalogue), so the missing action is named before the click;
 *   6. Data protection → Data-subject requests (as COMPLIANCE, which holds data-protection-manage): an ACCESS and an
 *      ERASURE registered on the screen with only the person's "Individual reference" are saved under INDIVIDUAL_REF;
 *      the ACCESS export carries that person's register rows and the erasure assessment covers them.
 * The masking runs under a PII_MASKING_POLICY naming the NATIONALITY kind: when the active version lacks it the suite
 * proposes one (maker-checker) and restores the previous payload on exit.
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
  const sub = must(await gw("POST", `/config/api/masters/${type}`, { recordKey: key, payload, comment: "individuals_ui" }, MAKER), `submit ${type}`);
  must(await gw("POST", `/config/api/masters/records/${sub.id}/approve`, undefined, CHECKER), `approve ${type}`);
}
const rand = (lo, hi) => Math.floor(lo + Math.random() * (hi - lo));
const NEEDED = [
  { kind: "CPR", fields: ["cpr", "cprNumber"], pattern: "^[0-9]{9}$", keepLast: 3 },
  { kind: "DATE_OF_BIRTH", fields: ["dateOfBirth"], keepLast: 0 },
  { kind: "NATIONALITY", fields: ["nationality"], pattern: "^[A-Z]{2}$", keepLast: 0 },
];

// the shipped built-in policy (frontend/src/pii.ts BUILT_IN_PII_POLICY, helix-common PiiMaskingPolicy.defaults): with
// no record on the stack the suite proposes exactly this and restores to it, so the record left behind masks what a
// stack with no record already masks
const BUILT_IN = {
  identifiers: [
    { kind: "PAN", label: "Permanent Account Number", fields: ["pan", "panNumber", "pan_no", "panNo"], pattern: "^[A-Z]{5}[0-9]{4}[A-Z]$", keepLast: 4 },
    { kind: "AADHAAR", label: "Aadhaar number", fields: ["aadhaar", "aadhaarNumber", "aadhaarNo", "uid"], pattern: "^[0-9]{4}\\s?[0-9]{4}\\s?[0-9]{4}$", keepLast: 4 },
    { kind: "PASSPORT", label: "Passport number", fields: ["passport", "passportNumber", "passportNo"], pattern: "^[A-Z][0-9]{7}$", keepLast: 3 },
    { kind: "EMIRATES_ID", label: "Emirates ID", fields: ["emiratesId", "emiratesIdNumber"], pattern: "^784-?[0-9]{4}-?[0-9]{7}-?[0-9]$", keepLast: 4 },
    { kind: "DIN", label: "Director Identification Number", fields: ["din"], pattern: "^[0-9]{8}$", keepLast: 4 },
    { kind: "CPR", label: "Bahrain CPR (personal number)", fields: ["cpr", "cprNumber"], pattern: "^[0-9]{9}$", keepLast: 3 },
    { kind: "DATE_OF_BIRTH", label: "Date of birth", fields: ["dateOfBirth"], keepLast: 0 },
    { kind: "NATIONALITY", label: "Nationality", fields: ["nationality"], pattern: "^[A-Z]{2}$", keepLast: 0 },
  ],
  unmaskedRoles: ["COMPLIANCE", "DATA_PROTECTION_OFFICER", "CAD_OPS", "CREDIT_OPS"],
  maskChar: "•",
};
const before = await gw("GET", "/config/api/masters/PII_MASKING_POLICY/DEFAULT");
const prior = before.status === 200 ? before.data?.payload : null;
let proposed = false;
const { browser } = await launch();
try {
  if (!prior || !(prior.identifiers ?? []).some((r) => r.kind === "NATIONALITY")) {
    const next = structuredClone(prior ?? BUILT_IN);
    for (const n of NEEDED) if (!next.identifiers.some((r) => r.kind === n.kind)) next.identifiers.push(n);
    await approve("PII_MASKING_POLICY", "DEFAULT", next);
    proposed = true;
    console.log("  (proposed a PII_MASKING_POLICY version naming CPR / DATE_OF_BIRTH / NATIONALITY; restored on exit)");
  }
  const cp = must(await gw("POST", "/counterparty/api/counterparties", {
    legalName: `People UI ${SUF} W.L.L.`, legalForm: "PRIVATE_LTD", registrationNo: `${rand(10000, 99999)}-${rand(1, 9)}`,
    jurisdiction: "BH-CBB", segment: "SME", sector: "STEEL", country: "BH", presentationCurrency: "BHD", listedEntity: false,
    regulatedFi: false, pep: false, adverseMedia: false, highRiskJurisdiction: false, complexOwnership: false, rmId: "rm.user",
  }, "rm.user"), "counterparty");
  const cprValue = String(rand(100000000, 999999999));
  const panValue = `ABCP${"ABCDEFGHJK"[rand(0, 10)]}${rand(1000, 9999)}F`;
  const a = must(await gw("POST", "/counterparty/api/individuals", {
    fullName: `Noor Ahmed ${SUF}`, idType: "CPR", issuingCountry: "BH", nationalId: cprValue, nationality: "BH",
    dateOfBirth: "1976-09-21", idExpiry: "2031-01-31" }, "rm.user"), "register CPR holder");
  const b = must(await gw("POST", "/counterparty/api/individuals", {
    fullName: `Ravi Kumar ${SUF}`, idType: "PAN", issuingCountry: "IN", nationalId: panValue, nationality: "IN",
    dateOfBirth: "1981-02-11", idExpiry: "2035-01-31" }, "rm.user"), "register PAN holder");
  must(await gw("POST", `/counterparty/api/counterparties/${cp.id}/individuals`, { individualRef: a.reference, role: "GUARANTOR" }, "rm.user"), "link A");
  must(await gw("POST", `/counterparty/api/counterparties/${cp.id}/individuals`, { individualRef: b.reference, role: "KEY_PERSON", designation: "DIRECTOR" }, "rm.user"), "link B");
  await new Promise((r) => setTimeout(r, 1500));

  const openPeople = async (actor) => {
    const page = await browser.newPage({ viewport: { width: 1500, height: 950 } });
    await login(page, actor);
    await page.goto(`${BASE}/#/counterparties?cp=${encodeURIComponent(cp.reference)}`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector('[role="tab"]:has-text("People"), button:has-text("People")', { timeout: 25000 });
    await page.locator('[role="tab"]:has-text("People"), .tabs button:has-text("People")').first().click();
    await page.waitForSelector(`tr:has-text("${a.reference}")`, { timeout: 20000 });
    return page;
  };
  const cells = (page, ref) => page.$$eval(`tr:has-text("${ref}") td`, (tds) => tds.map((t) => (t.textContent || "").trim()));

  console.log("== 1. the RM: nationality masked, the ID only as the server's mask, no date of birth ==");
  const rmPage = await openPeople("rm.user");
  const rowA = await cells(rmPage, a.reference);
  const body = await rmPage.locator(".content").innerText();
  check("the People table lists both people with their roles", body.includes(a.reference) && body.includes(b.reference)
    && /GUARANTOR/.test(body) && /KEY PERSON/.test(body), body.slice(0, 300));
  check("an RM sees the nationality masked (not 'BH')", !rowA.includes("BH") && rowA.some((t) => /^\*+$/.test(t) || /^•+$/.test(t)), rowA);
  check("the national ID shows only as the server's mask (last three digits)", rowA.some((t) => t.endsWith(cprValue.slice(-3)) && t.includes("*"))
    && !body.includes(cprValue) && !body.includes(panValue), rowA);
  check("no date of birth on the page", !body.includes("1976-09-21") && !body.includes("21 Sep 1976"), "");
  check("no AI badge on the People tab", (await rmPage.locator(".content .badge-ai, .content [data-lane='ai']").count()) === 0, "");

  console.log("== 2. a COMPLIANCE reader sees the nationality in full ==");
  const coPage = await openPeople("compliance.officer");
  const rowC = await cells(coPage, a.reference);
  check("COMPLIANCE (an unmasked role) sees 'BH'", rowC.includes("BH"), rowC);
  check("...and still never the clear national ID", !(await coPage.locator(".content").innerText()).includes(cprValue), "");

  console.log("== 3. the ID&V card ==");
  // the card itself: the nearest .card around its title (the People card is its sibling, never its ancestor)
  const idvCard = (page, ref) => page.locator(`h3:text-is("ID&V · ${ref}")`)
    .locator("xpath=ancestor::div[contains(concat(' ', normalize-space(@class), ' '), ' card ')][1]");
  const stateChip = (card) => card.locator(".kv").first().locator(".v").first().locator("[data-status]").first().getAttribute("data-status");
  const fileCount = async (card) => ((await card.locator(".multifile-count").first().textContent()) ?? "").trim();
  const recordBtn = (card) => card.locator('button:has-text("Record manual check")');
  const chooseDocument = async (card, name) => {
    await card.locator('input[type="file"]').setInputFiles({ name, mimeType: "text/plain", buffer: Buffer.from(`Identity card scan placeholder ${name}`) });
    const sel = card.locator("details.fold select").first();
    const code = await sel.evaluate((el) => [...el.options].map((o) => o.value).find((v) => v) ?? "");
    if (code) await sel.selectOption(code);
    return code;
  };
  const idvRead = async (ref) => gw("GET", `/counterparty/api/individuals/${encodeURIComponent(ref)}/idv`, undefined, "compliance.officer");

  await coPage.locator(`tr:has-text("${a.reference}") button:has-text("ID&V")`).first().click();
  await coPage.waitForSelector(`text=ID&V · ${a.reference}`, { timeout: 15000 });
  const cardA = idvCard(coPage, a.reference);
  check("for the CPR holder 'Run online check' is offered (the policy maps CPR)",
    (await coPage.locator('button:has-text("Run online check")').count()) === 1, "");
  const lanes = { det: await cardA.locator('[data-lane="det"]').count(), human: await cardA.locator('[data-lane="human"]').count(),
    ai: await cardA.locator('[data-lane="ai"], .badge-ai').count() };
  check("...the card's provenance is DETERMINISTIC with a human gate, and the card carries no AI badge",
    lanes.det > 0 && lanes.human > 0 && lanes.ai === 0, JSON.stringify(lanes));
  const h0 = await idvRead(a.reference);
  const chip0 = await stateChip(cardA);
  check("...its state chip is the history read's state", h0.status === 200 && !!h0.data?.idv?.state && chip0 === h0.data.idv.state,
    `${h0.status} ${h0.data?.idv?.state} chip=${chip0}`);

  // a manual check while the integrity read fails: the card says the integrity is unread, never NOT CHECKED
  await cardA.locator('summary:has-text("Record a manual check")').click();
  const kindA = await chooseDocument(cardA, `id_card_${SUF}.txt`);
  check("...with a document and a kind chosen, 'Record manual check' is enabled (COMPLIANCE holds individual-maintain)",
    !!kindA && (await fileCount(cardA)) === "1 file selected" && await recordBtn(cardA).isEnabled(), `${kindA} ${await fileCount(cardA)}`);
  const cors = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "GET,OPTIONS" };
  const isIntegrity = (u) => /\/counterparty\/api\/documents\/\d+\/integrity$/.test(u.pathname);
  const failIntegrity = (route) => route.request().method() === "OPTIONS"
    ? route.fulfill({ status: 204, headers: cors })
    : route.fulfill({ status: 502, headers: { ...cors, "content-type": "application/json" },
      body: JSON.stringify({ status: 502, message: "integrity read unavailable (individuals_ui)" }) });
  await coPage.route(isIntegrity, failIntegrity);
  try {
    await recordBtn(cardA).click();
    await cardA.locator('.kv [data-status="PENDING"]').first().waitFor({ timeout: 20000 }).catch(() => null);
  } finally {
    await coPage.unroute(isIntegrity, failIntegrity);
  }
  const h1 = await idvRead(a.reference);
  const chip1 = await stateChip(cardA);
  check("...recorded: the history read says PENDING and so does the card's state chip",
    h1.status === 200 && h1.data?.idv?.state === "PENDING" && chip1 === "PENDING", `${h1.status} ${h1.data?.idv?.state} chip=${chip1}`);
  const cardText = (await cardA.textContent()) ?? "";
  check("...the unread integrity report is said as unread, never as NOT CHECKED",
    cardText.includes("Integrity report unavailable") && (await cardA.locator('[data-status="NOT_CHECKED"]').count()) === 0,
    cardText.slice(cardText.indexOf("Stored document"), cardText.indexOf("Stored document") + 300));
  check("...and the recorded file is cleared, so the same document is not recorded twice",
    (await fileCount(cardA)) === "No files selected" && await recordBtn(cardA).isDisabled(), await fileCount(cardA));
  const heldA = await cardA.locator('input[type="file"]').evaluate((el) => ({ files: el.files?.length ?? -1, value: el.value }));
  check("...its picker is mounted afresh: the native input holds no file, so choosing that same document again is a change",
    heldA.files === 0 && heldA.value === "", JSON.stringify(heldA));

  // a document chosen on A's card, then B's card opened: B's card starts empty
  const kindA2 = await chooseDocument(cardA, `passport_${SUF}.txt`);
  check("...a second document chosen on A's card enables 'Record manual check' again",
    !!kindA2 && (await fileCount(cardA)) === "1 file selected" && await recordBtn(cardA).isEnabled(), await fileCount(cardA));
  await coPage.locator(`tr:has-text("${b.reference}") button:has-text("ID&V")`).first().click();
  await coPage.waitForSelector(`text=ID&V · ${b.reference}`, { timeout: 15000 });
  const cardB = idvCard(coPage, b.reference);
  // textContent, not innerText: B's fold may be closed, and a carried-over document would sit inside it
  const cardBText = (await cardB.textContent()) ?? "";
  check("another person's card carries nothing over: no document chosen, 'Record manual check' disabled, no stored document",
    (await fileCount(cardB)) === "No files selected" && await recordBtn(cardB).isDisabled()
    && !cardBText.includes("Stored document") && !cardBText.includes("Integrity report unavailable"),
    `${await fileCount(cardB)} ${cardBText.slice(0, 300)}`);
  check("for the PAN holder no online check is offered (no mapping)",
    (await coPage.locator('button:has-text("Run online check")').count()) === 0, "");

  console.log("== 4. a duplicate registration offers Link ==");
  await rmPage.locator('button:has-text("Register person")').first().click();
  const form = rmPage.locator(".content .form-grid").first();
  await form.locator("input").nth(0).fill(`Noor A. ${SUF}`);
  await form.locator("select").first().selectOption("CPR");
  await form.locator("input").nth(2).fill(cprValue);
  await rmPage.locator('.content button:has-text("Register person")').last().click();
  await rmPage.waitForSelector(`button:has-text("Link ${a.reference}")`, { timeout: 15000 }).catch(() => null);
  const offered = await rmPage.locator(`button:has-text("Link ${a.reference}")`).count();
  check("registering a held identity says so and offers 'Link <reference>'", offered === 1, "");
  if (offered) {
    await rmPage.locator(`button:has-text("Link ${a.reference}")`).click();
    const val = await rmPage.locator(".content .form-grid input").first().inputValue().catch(() => "");
    check("...which opens the Link form with the reference filled", val === a.reference, val);
  }

  console.log("== 5. an RM head: the online check's gate names the missing action before the click ==");
  const cat = await gw("GET", "/counterparty/api/governance/rbac/actions", undefined, "compliance.officer");
  const head = await gw("GET", "/counterparty/api/governance/rbac/principal?actor=rm.head", undefined, "compliance.officer");
  const held = Array.isArray(head.data?.roles) ? head.data.roles : [];
  const holds = (action) => (cat.data?.[action]?.roles ?? []).some((r) => held.includes(r));
  const maintain = holds("INDIVIDUAL_MAINTAIN"), fetchable = holds("EXTERNAL_DATA_FETCH");
  if (cat.status !== 200 || head.status !== 200 || !maintain) {
    check("rm.head's roles and the effective RBAC catalogue are read, and rm.head holds individual-maintain", false,
      `${cat.status} ${head.status} roles=${JSON.stringify(held)}`);
  } else {
    try {
      const headPage = await openPeople("rm.head");
      await headPage.locator(`tr:has-text("${a.reference}") button:has-text("ID&V")`).first().click();
      await headPage.waitForSelector(`text=ID&V · ${a.reference}`, { timeout: 15000 });
      const headCard = idvCard(headPage, a.reference);
      const disabled = await headCard.locator('button:has-text("Run online check")').isDisabled();
      const reasons = await headCard.locator('.gate-reason[data-action="Run online check"]').allTextContents();
      if (fetchable) {
        check("rm.head also holds external-data-fetch on this stack, so 'Run online check' is enabled (the missing-action case"
          + " is NOT exercised on this run)", !disabled && reasons.length === 0, `${disabled} ${reasons}`);
      } else {
        check("an RM head (individual-maintain, no external-data-fetch) sees 'Run online check' disabled, the reason naming"
          + " external-data-fetch before the click", disabled && reasons.length === 1 && reasons[0].includes("external-data-fetch")
          && !reasons[0].includes("individual-maintain"), `disabled=${disabled} roles=${JSON.stringify(held)} ${reasons}`);
      }
    } catch (e) {
      check("rm.head opens the People tab and the ID&V card", false, e?.message ?? e);
    }
  }

  console.log("== 6. Data protection: a data-subject request names the person by their individual reference ==");
  await coPage.goto(`${BASE}/#/dataprotection`, { waitUntil: "domcontentloaded" });
  await coPage.locator('[role="tab"]:has-text("Data-subject requests"), .tabs button:has-text("Data-subject requests")').first()
    .click({ timeout: 25000 });
  const dsrCard = coPage.locator(".card", { has: coPage.locator('button:has-text("Register request")') }).first();
  await dsrCard.waitFor({ timeout: 20000 });
  const dlg = coPage.locator(".qc-modal");
  // a Field is a <label class="field"> whose .lbl is the label (plus " *" when required) around its control
  const fld = (label) => dlg.locator("label.field")
    .filter({ has: coPage.locator(".lbl", { hasText: new RegExp(`^${label}( \\*)?$`) }) }).locator("input, textarea");
  const registerOnScreen = async (type, subject, individualRef) => {
    await dsrCard.locator("select").first().selectOption(type);
    await dsrCard.locator('button:has-text("Register request")').click();
    await dlg.waitFor({ timeout: 10000 });
    if ((await fld("Individual reference").count()) !== 1) {
      await dlg.locator('.qc-foot button:has-text("Cancel")').click();
      return { field: false };
    }
    await fld("Data principal").fill(subject);
    await fld("Individual reference").fill(individualRef);
    const enabled = await dlg.locator('.qc-foot button:has-text("Register")').isEnabled();
    if (!enabled) {
      await dlg.locator('.qc-foot button:has-text("Cancel")').click();
      return { field: true, enabled: false };
    }
    await dlg.locator('.qc-foot button:has-text("Register")').click();
    await dlg.waitFor({ state: "detached", timeout: 15000 }).catch(() => null);
    const reqs = await gw("GET", "/counterparty/api/privacy/requests", undefined, "compliance.officer");
    return { field: true, enabled: true, row: (Array.isArray(reqs.data) ? reqs.data : []).find((r) => r.subjectName === subject) };
  };
  const cpRows = (body, cat, subjectRef) => ((body?.services ?? []).find((s) => s.service === "counterparty-service")?.categories ?? [])
    .filter((c) => c.dataCategory === cat && (!subjectRef || String(c.subjectRef ?? "").toLowerCase() === subjectRef.toLowerCase()))
    .flatMap((c) => c.rows ?? []);
  const registered = [];

  const acc = await registerOnScreen("ACCESS", `Ravi Kumar ${SUF} (individuals_ui access)`, b.reference);
  check("the register dialog offers an 'Individual reference' field", acc.field, "");
  if (acc.row) registered.push(acc.row);
  check("...an ACCESS registered on the screen with only it is saved under INDIVIDUAL_REF (no counterparty reference)",
    acc.row?.identifiers?.INDIVIDUAL_REF === b.reference && !acc.row?.identifiers?.COUNTERPARTY_REF, JSON.stringify(acc.row ?? acc));
  if (acc.row) {
    const ex = await gw("GET", `/counterparty/api/privacy/requests/${acc.row.id}/export`, undefined, "compliance.officer");
    const people = cpRows(ex.data, "INDIVIDUALS"), roles = cpRows(ex.data, "INDIVIDUAL_ROLES");
    check("...its export carries that person's register row and roles, and no other person's",
      ex.status === 200 && people.length === 1 && people[0].reference === b.reference && roles.length > 0
      && roles.every((r) => r.individual_ref === b.reference) && !JSON.stringify(ex.data).includes(a.reference),
      `${ex.status} ${JSON.stringify(people).slice(0, 200)}`);
  }
  const era = await registerOnScreen("ERASURE", `Ravi Kumar ${SUF} (individuals_ui erasure)`, b.reference);
  if (era.row) registered.push(era.row);
  check("an ERASURE registered on the screen with only the individual reference is accepted by the hub (INDIVIDUAL_REF)",
    era.enabled === true && era.row?.requestType === "ERASURE" && era.row?.identifiers?.INDIVIDUAL_REF === b.reference
    && !era.row?.identifiers?.COUNTERPARTY_REF, JSON.stringify(era.row ?? era));
  if (era.row) {
    const asm = await gw("GET", `/counterparty/api/privacy/requests/${era.row.id}/erasure-assessment`, undefined, "compliance.officer");
    check("...and its erasure assessment covers that person's register row",
      asm.status === 200 && cpRows(asm.data, "INDIVIDUALS", b.reference).some((r) => String(r.id ?? "") !== ""),
      `${asm.status} ${JSON.stringify(asm.data).slice(0, 300)}`);
  }
  // close what the suite registered: nothing was erased, and the export was a test read
  for (const r of registered) {
    const done = await gw("POST", `/counterparty/api/privacy/requests/${r.id}/complete`,
      { outcome: "REFUSED", note: "individuals_ui: a screen test; nothing was provided or erased" }, "compliance.officer");
    if (done.status !== 200) console.log(`  WARN complete ${r.reference}: ${done.status}`);
  }
} catch (e) {
  check("the suite ran to completion", false, e?.message ?? e);
} finally {
  if (proposed) {
    // with no prior record the restore is the built-in policy (an empty identifiers list is refused), so nothing of
    // this suite's stays in force beyond what a stack with no record already masks
    await approve("PII_MASKING_POLICY", "DEFAULT", prior ?? BUILT_IN)
      .then(() => console.log("  restored the previous PII_MASKING_POLICY payload"))
      .catch((e) => console.log(`  WARN restore: ${e.message}`));
  }
  await browser.close();
}
console.log(`\nindividuals_ui: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
