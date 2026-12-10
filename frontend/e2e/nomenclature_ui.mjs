#!/usr/bin/env node
/**
 * NOMENCLATURE + FIELD_POLICY on screen, against a running Vite (:5173) and stack (:8080) holding at least one deal.
 *
 * Renames, authored by maker-checker before sign-in: "Counterparty" / "Counterparties" → "Customer" / "Customers",
 * "Tenor (months)" → "Term (months)", "Facility amount" → "Limit amount". Field rules: COLLATERAL hides `owner`,
 * FACILITY makes `purpose` required. Then, as demo.user, each rename must show everywhere the term is shown —
 * the navigation (rail + screens panel), the browser tab, a page title, a table header, form labels in two forms, a confirm dialog's own
 * field — with the shipped name gone from each of those places; and each field rule must show on its form.
 * Everything is retired / restored at the end (active: false; the seeded field lists).
 */
import { BASE, launch, login, gw, shellScreen } from "./e2e_common.mjs";

const MAKER = "master.maker", CHECKER = "master.checker";
const SUF = String(Date.now()).slice(-6);
let pass = 0, fail = 0;
const check = (name, ok, detail = "") => {
  if (ok) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}  ${String(detail).slice(0, 400)}`); }
};

async function approve(type, key, payload) {
  const sub = await gw("POST", `/config/api/masters/${type}`, { recordKey: key, payload, comment: "nomenclature_ui" }, MAKER);
  if (sub.status !== 200) throw new Error(`submit ${type}/${key}: ${sub.status} ${JSON.stringify(sub.data)}`);
  const ap = await gw("POST", `/config/api/masters/records/${sub.data.id}/approve`, undefined, CHECKER);
  if (ap.status !== 200) throw new Error(`approve ${type}/${key}: ${ap.status} ${JSON.stringify(ap.data)}`);
}
const activePayload = async (type, key) => {
  const r = await gw("GET", `/config/api/masters/${type}/${key}`);
  return r.status === 200 ? r.data?.payload : null;
};
const texts = (page, sel) => page.$$eval(sel, (els) => els.map((e) => (e.textContent || "").replace(/\s*\*$/, "").trim()));
/** Wait (bounded) until the labels under `sel` satisfy `pred` — the dictionary and the form rules load async. */
async function settle(page, sel, pred, timeout = 10000) {
  const t0 = Date.now();
  let got = [];
  while (Date.now() - t0 < timeout) {
    got = await texts(page, sel).catch(() => []);
    if (pred(got)) return got;
    await page.waitForTimeout(250);
  }
  return got;
}

const RENAMES = [
  { key: `ui-cp-${SUF}`, payload: { term: "Counterparty", label: "Customer", termPlural: "Counterparties", labelPlural: "Customers" } },
  { key: `ui-tenor-${SUF}`, payload: { term: "Tenor (months)", label: "Term (months)" } },
  { key: `ui-amount-${SUF}`, payload: { term: "Facility amount", label: "Limit amount" } },
];

const seeded = { COLLATERAL: await activePayload("FIELD_POLICY", "COLLATERAL"), FACILITY: await activePayload("FIELD_POLICY", "FACILITY") };
// A deal whose structure is still editable, by origination's own lock verdict (never re-derived here).
const deals = await gw("GET", "/origination/api/applications", undefined, "demo.user");
let deal = null;
for (const d of (Array.isArray(deals.data) ? deals.data : []).slice().reverse()) {
  const lk = await gw("GET", `/origination/api/applications/${d.reference}/locks`, undefined, "demo.user");
  if (lk.status === 200 && lk.data && lk.data.structureLocked === false) { deal = d; break; }
}
if (!deal || !seeded.COLLATERAL || !seeded.FACILITY) {
  console.log(`  ERROR precondition: a deal on the book and the seeded COLLATERAL / FACILITY policies (deal=${deal?.reference})`);
  process.exit(1);
}

const { browser } = await launch();
const openPage = async () => browser.newPage({ viewport: { width: 1460, height: 950 } });
try {
  for (const r of RENAMES) await approve("NOMENCLATURE", r.key, r.payload);
  const col = structuredClone(seeded.COLLATERAL);
  for (const f of col.fields) if (f.field === "owner") f.hidden = true;
  await approve("FIELD_POLICY", "COLLATERAL", col);
  const fac = structuredClone(seeded.FACILITY);
  for (const f of fac.fields) if (f.field === "purpose") Object.assign(f, { required: true, help: "What this facility funds (field rule)" });
  await approve("FIELD_POLICY", "FACILITY", fac);
  await new Promise((r) => setTimeout(r, 6500));   // the services' 5 s caches

  const page = await openPage();
  await login(page, "demo.user", { nav: "modules" });

  console.log("== 1. Navigation, the browser tab and page title ==");
  // The screens panel lists workbenches: "Counterparty & Group 360" reads "Customer & Group 360".
  const nav = await settle(page, ".nav-label, .nav-group-title span, .nav-group > button span", (t) => t.includes("Customer & Group 360"));
  check("the navigation says 'Customer & Group 360' and no longer 'Counterpart…'",
    nav.includes("Customer & Group 360") && !nav.some((t) => /Counterpart/.test(t)), nav.filter((t) => /Counterpart|Customer/.test(t)));
  await page.goto(`${BASE}/#/counterparties`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".content .page-header h1", { timeout: 15000 });
  const h1 = (await settle(page, ".content .page-header h1", (t) => t[0] === "Customers"))[0];
  let tab = await shellScreen(page);
  for (let i = 0; i < 20 && tab !== "Customers"; i++) { await page.waitForTimeout(250); tab = await shellScreen(page); }
  check("the page title and the browser tab say 'Customers'", h1 === "Customers" && tab === "Customers", `${h1} / ${tab}`);
  // The workbench tab strip above the page names the workbench and its tabs through the same rule.
  const strip = await settle(page, ".content .wb-tabs .wb-tabs-title, .content .wb-tabs .wb-tab", (t) => t.includes("Customers"));
  check("the workbench strip says 'Customer & Group 360' › 'Customers' and no longer 'Counterpart…'",
    strip.includes("Customer & Group 360") && strip.includes("Customers") && !strip.some((t) => /Counterpart/.test(t)), strip);

  console.log("== 2. A table header and the new-deal form ==");
  await page.goto(`${BASE}/#/deals`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".dt th, table th", { timeout: 20000 });
  const heads = await settle(page, ".dt th, table th", (t) => t.includes("Customer"));
  check("the Deal Pipeline header says 'Customer', not 'Counterparty'",
    heads.includes("Customer") && !heads.includes("Counterparty"), heads);
  await page.click('button:has-text("New deal")');
  await page.waitForSelector('[role="dialog"] .lbl', { timeout: 15000 });
  const dealLabels = await settle(page, '[role="dialog"] .lbl', (t) => t.includes("Limit amount"));
  check("the new-deal form says 'Customer', 'Limit amount' and 'Term (months)'",
    ["Customer", "Limit amount", "Term (months)"].every((l) => dealLabels.includes(l)), dealLabels);
  check("...and none of the shipped names", !dealLabels.some((l) => ["Counterparty", "Facility amount", "Tenor (months)"].includes(l)),
    dealLabels);
  await page.keyboard.press("Escape");

  console.log("== 3. The facility and collateral forms (field rules + the same renames) ==");
  await page.goto(`${BASE}/#/workspace/${deal.reference}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector('button:has-text("+ New facility"), button:has-text("+ New collateral")', { timeout: 25000 });
  const newFac = page.locator('button:has-text("+ New facility")');
  if (await newFac.count()) {
    await newFac.first().click();
    await page.waitForSelector('[role="dialog"] .lbl', { timeout: 15000 });
    const facLabels = await settle(page, '[role="dialog"] .lbl', (t) => t.includes("Term (months)"));
    await settle(page, '[role="dialog"] .field-hint', (t) => t.includes("What this facility funds (field rule)"));
    const purposeReq = await page.$$eval('[role="dialog"] .field', (els) => els.some((e) => /Purpose/.test(e.querySelector(".lbl")?.textContent || "")
      && !!e.querySelector(".req")));
    const hint = await texts(page, '[role="dialog"] .field-hint');
    check("the facility form says 'Term (months)', not 'Tenor (months)'", facLabels.includes("Term (months)") && !facLabels.includes("Tenor (months)"), facLabels);
    check("FIELD_POLICY FACILITY: Purpose is marked required, with the rule's help text", purposeReq && hint.includes("What this facility funds (field rule)"),
      `${purposeReq} ${hint}`);
    await page.keyboard.press("Escape");
  } else {
    check("the deal's structure is editable (a + New facility button)", false, `deal ${deal.reference} ${deal.status}`);
  }
  const newCol = page.locator('button:has-text("+ New collateral")');
  if (await newCol.count()) {
    await newCol.first().click();
    await page.waitForSelector('[role="dialog"] .lbl', { timeout: 15000 });
    const colLabels = await settle(page, '[role="dialog"] .lbl', (t) => !t.includes("Owner") && t.includes("Location"));
    check("FIELD_POLICY COLLATERAL: the Owner field is hidden (the rest stay)", !colLabels.includes("Owner") && colLabels.includes("Location"), colLabels);
    await page.keyboard.press("Escape");
  } else {
    check("the deal's collateral is editable (a + New collateral button)", false, `deal ${deal.reference}`);
  }

  console.log("== 4. Both are authored on Master Data through plain forms ==");
  await page.goto(`${BASE}/#/masters?focus=type:NOMENCLATURE`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector('button:has-text("+ New record")', { timeout: 20000 });
  await page.click('button:has-text("+ New record")');
  const nomForm = await settle(page, ".content .lbl, [role='dialog'] .lbl", (t) => t.includes("Your name for it"));
  check("Master Data → Nomenclature: a plain form (Term as shipped / Your name for it / plurals / Active)",
    ["Term (as shipped)", "Your name for it", "Plural term (optional)", "Active"].every((l) => nomForm.includes(l)), nomForm);
  await page.goto(`${BASE}/#/masters?focus=type:FIELD_POLICY`, { waitUntil: "domcontentloaded" });
  // a record-key cell also holds its "Clone / edit" control, so match the cell's start
  const FORMS = ["COUNTERPARTY_ONBOARDING", "FACILITY", "COLLATERAL", "DRAWDOWN_REQUEST", "ORIGINATION_APPLICATION"];
  const hasForm = (cells, k) => cells.some((c) => c === k || c.startsWith(k + "Clone"));
  const keys = await settle(page, ".content .dt td, .content table td", (t) => FORMS.every((k) => hasForm(t, k)), 15000);
  check("Master Data → Field rules lists all five governed forms", FORMS.every((k) => hasForm(keys, k)),
    keys.filter((k) => /^[A-Z_]{4,}/.test(k)).slice(0, 12));
} finally {
  console.log("== 5. Retire the renames, restore the field rules ==");
  for (const r of RENAMES) await approve("NOMENCLATURE", r.key, { ...r.payload, active: false }).catch((e) => console.log(`  WARN ${e.message}`));
  for (const [k, v] of Object.entries(seeded)) if (v) await approve("FIELD_POLICY", k, v).catch((e) => console.log(`  WARN ${e.message}`));
  await browser.close();
}
console.log(`\nnomenclature_ui: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
