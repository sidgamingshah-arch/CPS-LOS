#!/usr/bin/env node
/**
 * Theme P — the People tab on Counterparties, against a running Vite (:5173) and stack (:8080).
 *
 * Fixtures through the gateway: a BH-CBB counterparty with two linked people (a CPR holder and a PAN holder). Then:
 *   1. the RM (no unmasked role) sees the People table with the nationality MASKED, the national ID only as the
 *      server's mask, never in clear, and no date of birth anywhere on the page;
 *   2. a COMPLIANCE reader (an unmasked role) sees the nationality in full;
 *   3. the ID&V card: "Run online check" is offered only for the ID type the policy maps (CPR), not for the PAN;
 *      the provenance is DETERMINISTIC + a human gate, never an AI badge;
 *   4. registering an identity that is already held offers to link that person instead.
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
  await coPage.locator(`tr:has-text("${a.reference}") button:has-text("ID&V")`).first().click();
  await coPage.waitForSelector(`text=ID&V · ${a.reference}`, { timeout: 15000 });
  check("for the CPR holder 'Run online check' is offered (the policy maps CPR)",
    (await coPage.locator('button:has-text("Run online check")').count()) === 1, "");
  check("...the card is DETERMINISTIC with a human gate", (await coPage.locator(".content").innerText()).includes("DETERMINISTIC")
    && (await coPage.locator(".content").innerText()).includes("A SECOND PERSON DECIDES"), "");
  await coPage.locator(`tr:has-text("${b.reference}") button:has-text("ID&V")`).first().click();
  await coPage.waitForSelector(`text=ID&V · ${b.reference}`, { timeout: 15000 });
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
