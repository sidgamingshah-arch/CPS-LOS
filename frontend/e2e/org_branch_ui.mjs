/**
 * org_branch_ui.mjs — the branch pickers of the new-deal and onboarding forms (org hierarchy I, U1 lane f), in a
 * browser, against the running stack. API proof: scripts/e2e_org_hierarchy.py.
 *   1. It seeds its own little tree under the head office: a ZONE, a REGION, an ACTIVE branch and a RETIRED branch.
 *   2. New counterparty: the "Home branch" field lists the active branch (with its region beside it) and "None
 *      stated"; it never offers the region, the zone, the head office (searched by name) or the retired branch. Onboarding through the
 *      form SENDS the chosen code as homeBranchCode (the request body is read) and records it. A second onboarding left
 *      at "None stated" sends a body with no homeBranchCode key, and the record carries none.
 *   3. New deal for that counterparty: the field is labelled with ORG_STRUCTURE's BRANCH label. The label is proved to
 *      come from the structure by serving the structure read (page.route, nothing written) with a BRANCH label that is
 *      not the "Branch" fallback: the field then shows that label and no "Branch" field is on the form. The field
 *      offers the same units, and creating the deal sends and records the chosen code as branchCode.
 *   4. A deal created with "None stated" sends a body with no branchCode key, and the record carries none.
 * Usage: node e2e/org_branch_ui.mjs [screenshot dir]   (Vite on :5173, gateway on :8080)
 */
import { BASE, GW, launch, login } from "./e2e_common.mjs";
import fs from "node:fs";

const OUT = process.argv[2] || "/tmp/org-branch-ui"; fs.mkdirSync(OUT, { recursive: true });
const SUF = String(Date.now()).slice(-7);
const results = [];
const ok = (name, cond, detail = "") => { results.push([name, !!cond]); console.log(`  ${cond ? "PASS" : "FAIL"}  ${name}${cond ? "" : "  " + String(detail).slice(0, 400)}`); };

async function api(method, path, body, actor = "rm.user") {
  const r = await fetch(GW + path, { method, headers: { "Content-Type": "application/json", "X-Actor": actor }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); let j = null; try { j = t ? JSON.parse(t) : null; } catch { j = t; }
  if (!r.ok) throw new Error(`${method} ${path} ${r.status} ${t.slice(0, 300)}`);
  return j;
}
async function unit(code, level, parent, name, active = true) {
  const rec = await api("POST", "/config/api/masters/ORG_UNIT", { recordKey: code, jurisdiction: null, payload: { code, level, parent, name, active } }, "config.admin");
  await api("POST", `/config/api/masters/records/${rec.id}/approve`, undefined, "config.checker");
}

// 1. the tree
const Z = `UIZ${SUF}`, R = `UIR${SUF}`, B = `UIB${SUF}`, BX = `UIX${SUF}`;
const NAMES = { [Z]: `UI Zone ${SUF}`, [R]: `UI Region ${SUF}`, [B]: `UI Branch ${SUF}`, [BX]: `UI Retired ${SUF}` };
await unit(Z, "ZONE", "HO", NAMES[Z]);
await unit(R, "REGION", Z, NAMES[R]);
await unit(B, "BRANCH", R, NAMES[B]);
await unit(BX, "BRANCH", R, NAMES[BX]);
await unit(BX, "BRANCH", R, NAMES[BX], false);   // retired: a new version with active false
const structure = await api("GET", "/config/api/masters/ORG_STRUCTURE/DEFAULT");
const branchLabel = (structure?.payload?.levels ?? []).find((l) => l.code === "BRANCH")?.label ?? "Branch";
// A BRANCH label the fallback can never produce: the structure read is served with it in section 3a.
const RELABEL = `Sales office ${SUF}`;

/** Capture the JSON bodies of the POSTs a page sends to one gateway path (exact path, preflights excluded). */
function captureBodies(page, pathname) {
  const bodies = [];
  page.on("request", (r) => {
    if (r.method() !== "POST") return;
    try { if (new URL(r.url()).pathname !== pathname) return; } catch { return; }
    let b; try { b = r.postDataJSON(); } catch { b = r.postData(); }
    bodies.push(b);
  });
  return bodies;
}
const isObj = (b) => b !== null && typeof b === "object" && !Array.isArray(b);

const { browser } = await launch();
const shot = async (page, name, sel) => {
  try { await (sel ? page.locator(sel).first() : page).screenshot({ path: `${OUT}/${name}.png`, timeout: 10000 }); }
  catch (e) { console.log(`  NOTE  screenshot ${name} not taken (${String(e?.message ?? e).split("\n")[0]})`); }
};
const DLG = '[role="dialog"]';
// The label text is matched literally (regex metacharacters bracketed: a CSS string would eat a backslash escape),
// with the required marker " *" optional.
const lit = (t) => t.replace(/[()*.?+[\]{}|^$]/g, (c) => `[${c}]`);
const field = (label) => `${DLG} label.field:has(> span.lbl:text-matches("^${lit(label.replace(/\\/g, ""))}( [*])?$"))`;
/** Choose a value in a native <select> field: the wanted code when offered, else the first real option. */
async function choose(page, label, want) {
  const sel = page.locator(`${field(label)} select`).first();
  await sel.waitFor({ timeout: 15000 });
  // At least one real option (a value): a field with a lone option (e.g. U1a's shipped onboarding jurisdictions, IN-RBI
  // only) renders it auto-selected with no "— choose —" placeholder, so "more than one option" would never hold.
  await page.waitForFunction((el) => el && [...el.options].some((o) => o.value), await sel.elementHandle(), { timeout: 15000 });
  const vals = await sel.evaluate((el) => [...el.options].map((o) => o.value).filter(Boolean));
  await sel.selectOption(vals.includes(want) ? want : vals[0]);
}
/** Open the branch picker of a field, type the suite's suffix, and return the offered options' text. */
async function offered(page, label) {
  await page.locator(`${field(label)} .entity-picker-trigger`).first().click();
  await page.waitForSelector(".entity-picker-list", { timeout: 10000 });
  const first = (await page.locator('.entity-picker-list [role="option"]').first().innerText()).trim();
  await page.locator('.entity-picker-menu [role="combobox"]').fill(SUF);
  await page.waitForTimeout(400);
  const opts = await page.locator('.entity-picker-list [role="option"]').allInnerTexts();
  opts.first = first;
  return opts;
}
/** The options offered for a search text (the picker then closed again). */
async function search(page, label, text) {
  await page.locator(`${field(label)} .entity-picker-trigger`).first().click();
  await page.waitForSelector(".entity-picker-list", { timeout: 10000 });
  await page.locator('.entity-picker-menu [role="combobox"]').fill(text);
  await page.waitForTimeout(400);
  const opts = await page.locator('.entity-picker-list [role="option"]').allInnerTexts();
  await page.keyboard.press("Escape");
  return opts;
}
async function noHeadOffice(page, where, label) {
  const opts = await search(page, label, "Head office");
  ok(`${where}: the head office is not offered`, !opts.some((o) => /Head office/.test(o)), opts.join(" | "));
}
async function pick(page, label, text) {
  const opts = await offered(page, label);
  await page.locator('.entity-picker-list [role="option"]', { hasText: text }).first().click();
  return opts;
}
function checkOffer(where, opts) {
  const all = opts.join(" | ");
  ok(`${where}: the active branch is offered, with its region beside it`, opts.some((o) => o.includes(NAMES[B]) && o.includes(NAMES[R])), all);
  ok(`${where}: the region, the zone and the retired branch are not offered`,
    !opts.some((o) => o.includes(NAMES[Z]) || o.startsWith(NAMES[R]) || o.includes(NAMES[BX])), all);
}

// 2. New counterparty: with a home branch (its record is the deals' counterparty), then left at "None stated"
async function onboard(withBranch) {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  const sent = captureBodies(page, "/counterparty/api/counterparties");
  const where = withBranch ? "onboarding" : "onboarding (None stated)";
  await login(page, "rm.user");
  await page.goto(`${BASE}/#/counterparties`);
  await page.click('button:has-text("+ New counterparty")', { timeout: 20000 });
  await page.waitForSelector(`${DLG} .lbl`, { timeout: 15000 });
  ok(`${where}: a Home branch field is on the form`, await page.locator(field("Home branch")).count() === 1);
  const legal = withBranch ? `Org UI ${SUF} Ltd` : `Org UI ${SUF} Unbranched Ltd`;
  await page.locator(`${field("Legal name")} input`).fill(legal);
  await page.locator(`${field("Registration / trade-licence no")} input`).fill(withBranch ? `ORGUI${SUF}` : `ORGUN${SUF}`);
  await choose(page, "Jurisdiction", "IN-RBI");
  await choose(page, "Segment", "MID_CORPORATE");
  if (withBranch) {
    await noHeadOffice(page, "onboarding", "Home branch");
    const opts = await pick(page, "Home branch", NAMES[B]);
    ok("onboarding: the picker's first choice is \"None stated\" (the field is optional)", opts.first === "None stated", opts.first);
    checkOffer("onboarding", opts);
    const trig = await page.locator(`${field("Home branch")} .entity-picker-trigger`).innerText();
    ok("onboarding: the trigger shows the chosen branch", trig.includes(NAMES[B]), trig);
    await shot(page, "01-onboarding-home-branch", DLG);
  } else {
    const trig = await page.locator(`${field("Home branch")} .entity-picker-trigger`).innerText();
    ok(`${where}: the field starts at None stated`, /None stated/.test(trig), trig);
  }
  // RM: required whenever the RM directory lists any; rm.user when offered.
  if (await page.locator(`${field("Relationship Manager (RM)")} select`).count()) await choose(page, "Relationship Manager (RM)", "rm.user");
  const still = await page.locator(`${DLG} span.small.muted:has-text("Required:")`).allInnerTexts();
  ok(`${where}: every required field is filled (Onboard enabled)`, still.length === 0, still.join(" "));
  await page.click(`${DLG} button:has-text("Onboard")`, { timeout: 10000 });
  await page.waitForSelector(DLG, { state: "detached", timeout: 20000 }).catch(() => {});
  await page.waitForTimeout(500);
  // The request the form sent (the server would store "" and null alike as no key, so only the body shows the form's own act).
  ok(`${where}: the form sent exactly one create request`, sent.length === 1 && isObj(sent[0]), JSON.stringify(sent).slice(0, 300));
  const body = isObj(sent[0]) ? sent[0] : null;
  ok(`${where}: the create body carries the onboarded legal name (the captured body is this form's)`, body?.legalName === legal, JSON.stringify(body).slice(0, 300));
  if (withBranch) ok("onboarding: the create body carries homeBranchCode = the chosen code", body?.homeBranchCode === B, JSON.stringify(body).slice(0, 300));
  else ok(`${where}: the create body has no homeBranchCode key`, body !== null && !("homeBranchCode" in body), JSON.stringify(body).slice(0, 300));
  const list = await api("GET", "/counterparty/api/counterparties");
  const made = (Array.isArray(list) ? list : list?.content ?? []).find((c) => c.legalName === legal);
  if (withBranch) ok("onboarding through the form records homeBranchCode = the chosen code", made?.homeBranchCode === B, JSON.stringify(made ?? null).slice(0, 300));
  else ok(`${where}: the record carries no homeBranchCode key`, !!made && !("homeBranchCode" in made), JSON.stringify(made ?? null).slice(0, 300));
  await page.close();
  return made;
}
const cp = await onboard(true);
await onboard(false);

// 3a. The deal field's label comes from ORG_STRUCTURE: the structure read is served with a BRANCH label the fallback
//     ("Branch") can never produce. Nothing is written: the form is opened and the page closed.
if (cp) {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  const levels = Array.isArray(structure?.payload?.levels) ? structure.payload.levels : [];
  ok("the shared stack's ORG_STRUCTURE/DEFAULT has a BRANCH level to relabel", levels.some((l) => l?.code === "BRANCH"), JSON.stringify(structure).slice(0, 300));
  const served = JSON.parse(JSON.stringify(structure ?? {}));
  if (served.payload) served.payload.levels = levels.map((l) => (l?.code === "BRANCH" ? { ...l, label: RELABEL } : l));
  let hits = 0;
  const isStructure = (u) => u.pathname === "/config/api/masters/ORG_STRUCTURE/DEFAULT";
  const answer = (route) => {
    const req = route.request();
    const h = req.headers();
    const cors = { "access-control-allow-origin": h["origin"] || "*", "vary": "Origin",
      "access-control-allow-methods": "GET,OPTIONS", "access-control-allow-headers": h["access-control-request-headers"] || "*" };
    if (req.method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    hits++;
    return route.fulfill({ status: 200, headers: { ...cors, "content-type": "application/json" }, body: JSON.stringify(served) });
  };
  await page.route(isStructure, answer);
  try {
    await login(page, "rm.user");
    await page.goto(`${BASE}/#/deals?filter=counterparty:${encodeURIComponent(cp.reference)}&focus=create`);
    await page.waitForSelector(`${DLG} .lbl`, { timeout: 20000 });
    await page.waitForFunction((sel) => document.querySelectorAll(sel).length > 0, `${DLG} label.field span.lbl`, { timeout: 10000 });
    await page.locator(field(RELABEL)).first().waitFor({ timeout: 10000 }).catch(() => {});
    ok("deal: the form read ORG_STRUCTURE (the served structure was requested)", hits > 0, `hits ${hits}`);
    ok(`deal: with the structure's BRANCH label set to "${RELABEL}", the field shows that label`, await page.locator(field(RELABEL)).count() === 1,
      (await page.locator(`${DLG} span.lbl`).allInnerTexts()).join(" | "));
    ok("deal: and no field on the form is labelled with the \"Branch\" fallback", await page.locator(field("Branch")).count() === 0,
      (await page.locator(`${DLG} span.lbl`).allInnerTexts()).join(" | "));
    await shot(page, "02a-new-deal-relabelled", DLG);
  } finally {
    await page.unroute(isStructure, answer).catch(() => {});
    await page.close();
  }
}

// 3 + 4. New deal for that counterparty: with the branch, then with "None stated"
async function newDeal(withBranch) {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  const sent = captureBodies(page, "/origination/api/applications");
  await login(page, "rm.user");
  const before = new Set((await api("GET", "/origination/api/applications")).map((a) => a.reference));
  await page.goto(`${BASE}/#/deals?filter=counterparty:${encodeURIComponent(cp.reference)}&focus=create`);
  await page.waitForSelector(`${DLG} .lbl`, { timeout: 20000 });
  ok(`deal: the field is labelled with the org structure's level label ("${branchLabel}")`, await page.locator(field(branchLabel)).count() === 1);
  await choose(page, "Facility type", "TERM_LOAN");
  // "Requested amount" may stand renamed by NOMENCLATURE on a shared stack (e.g. "Facility amount").
  await page.locator(`${DLG} label.field:has(> span.lbl:text-matches("amount( [*])?$", "i")) input`).first().fill("25000000");
  await choose(page, "Currency", "INR");
  await page.locator(`${field("Tenor \\(months\\)")} input`).fill("36");
  if (withBranch) {
    await noHeadOffice(page, "deal", branchLabel);
    const opts = await pick(page, branchLabel, NAMES[B]);
    checkOffer("deal", opts);
    ok("deal: the picker's first choice is \"None stated\"", opts.first === "None stated", opts.first);
    await shot(page, "02-new-deal-branch", DLG);
  } else {
    const t = await page.locator(`${field(branchLabel)} .entity-picker-trigger`).innerText();
    ok("deal: the field starts at None stated", /None stated/.test(t), t);
  }
  await page.click(`${DLG} button:has-text("Create")`);
  await page.waitForSelector(DLG, { state: "detached", timeout: 30000 }).catch(() => {});
  await page.waitForTimeout(800);
  const where = withBranch ? "with a branch" : "none stated";
  // The request the form sent: the server stores "" and null alike as no key, so the stored read alone cannot show
  // that a branch-less body is the pre-U1 body.
  ok(`deal: the form sent exactly one create request (${where})`, sent.length === 1 && isObj(sent[0]), JSON.stringify(sent).slice(0, 300));
  const body = isObj(sent[0]) ? sent[0] : null;
  ok(`deal: the create body names the counterparty (the captured body is this form's, ${where})`, body?.counterpartyRef === cp.reference, JSON.stringify(body).slice(0, 300));
  if (withBranch) ok("deal: the create body carries branchCode = the chosen code", body?.branchCode === B, JSON.stringify(body).slice(0, 300));
  else ok("deal: a deal created with None stated sends a body with no branchCode key", body !== null && !("branchCode" in body), JSON.stringify(body).slice(0, 300));
  const made = (await api("GET", "/origination/api/applications")).filter((a) => !before.has(a.reference) && a.counterpartyRef === cp.reference);
  ok(`deal: exactly one deal was created (${where})`, made.length === 1, made.map((a) => a.reference).join(","));
  const app = made[0] ? await api("GET", `/origination/api/applications/${made[0].reference}`) : null;
  if (withBranch) ok("deal: creating through the form records branchCode = the chosen code", app?.branchCode === B, JSON.stringify(app ?? null).slice(0, 300));
  else ok("deal: a deal created with None stated carries no branchCode key", app && !("branchCode" in app), JSON.stringify(app ?? null).slice(0, 300));
  await page.close();
}
if (cp) { await newDeal(true); await newDeal(false); }
else ok("the deals' counterparty was onboarded (sections 3 and 4 need it)", false);

await browser.close();
const failed = results.filter(([, p]) => !p).length;
console.log(`\n== org_branch_ui: ${results.length - failed} passed, ${failed} failed ==`);
process.exit(failed ? 1 : 0);
