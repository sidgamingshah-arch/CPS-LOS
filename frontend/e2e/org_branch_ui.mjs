/**
 * org_branch_ui.mjs — the branch pickers of the new-deal and onboarding forms (org hierarchy I, U1 lane f), in a
 * browser, against the running stack. API proof: scripts/e2e_org_hierarchy.py.
 *   1. It seeds its own little tree under the head office: a ZONE, a REGION, an ACTIVE branch and a RETIRED branch.
 *   2. New counterparty: the "Home branch" field lists the active branch (with its region beside it) and "None
 *      stated"; it never offers the region, the zone, the head office (searched by name) or the retired branch. Onboarding through the
 *      form records the chosen code as homeBranchCode.
 *   3. New deal for that counterparty: the field is labelled with ORG_STRUCTURE's BRANCH label, offers the same units,
 *      and creating the deal records the chosen code as branchCode.
 *   4. A deal created with "None stated" carries no branchCode at all.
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
  await page.waitForFunction((el) => el && el.options.length > 1, await sel.elementHandle(), { timeout: 15000 });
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

// 2. New counterparty, with a home branch
let cp;
{
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  await login(page, "rm.user");
  await page.goto(`${BASE}/#/counterparties`);
  await page.click('button:has-text("+ New counterparty")', { timeout: 20000 });
  await page.waitForSelector(`${DLG} .lbl`, { timeout: 15000 });
  ok("onboarding: a Home branch field is on the form", await page.locator(field("Home branch")).count() === 1);
  const legal = `Org UI ${SUF} Ltd`;
  await page.locator(`${field("Legal name")} input`).fill(legal);
  await page.locator(`${field("Registration / trade-licence no")} input`).fill(`ORGUI${SUF}`);
  await choose(page, "Jurisdiction", "IN-RBI");
  await choose(page, "Segment", "MID_CORPORATE");
  await noHeadOffice(page, "onboarding", "Home branch");
  const opts = await pick(page, "Home branch", NAMES[B]);
  ok("onboarding: the picker's first choice is \"None stated\" (the field is optional)", opts.first === "None stated", opts.first);
  checkOffer("onboarding", opts);
  const trig = await page.locator(`${field("Home branch")} .entity-picker-trigger`).innerText();
  ok("onboarding: the trigger shows the chosen branch", trig.includes(NAMES[B]), trig);
  await shot(page, "01-onboarding-home-branch", DLG);
  // RM: required whenever the RM directory lists any; rm.user when offered.
  if (await page.locator(`${field("Relationship Manager (RM)")} select`).count()) await choose(page, "Relationship Manager (RM)", "rm.user");
  const still = await page.locator(`${DLG} span.small.muted:has-text("Required:")`).allInnerTexts();
  ok("onboarding: every required field is filled (Onboard enabled)", still.length === 0, still.join(" "));
  await page.click(`${DLG} button:has-text("Onboard")`, { timeout: 10000 });
  await page.waitForSelector(DLG, { state: "detached", timeout: 20000 }).catch(() => {});
  const list = await api("GET", "/counterparty/api/counterparties");
  cp = (Array.isArray(list) ? list : list?.content ?? []).find((c) => c.legalName === legal);
  ok("onboarding through the form records homeBranchCode = the chosen code", cp?.homeBranchCode === B, JSON.stringify(cp ?? null).slice(0, 300));
  await page.close();
}

// 3 + 4. New deal for that counterparty: with the branch, then with "None stated"
async function newDeal(withBranch) {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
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
  const made = (await api("GET", "/origination/api/applications")).filter((a) => !before.has(a.reference) && a.counterpartyRef === cp.reference);
  ok(`deal: exactly one deal was created (${withBranch ? "with a branch" : "none stated"})`, made.length === 1, made.map((a) => a.reference).join(","));
  const app = made[0] ? await api("GET", `/origination/api/applications/${made[0].reference}`) : null;
  if (withBranch) ok("deal: creating through the form records branchCode = the chosen code", app?.branchCode === B, JSON.stringify(app ?? null).slice(0, 300));
  else ok("deal: a deal created with None stated carries no branchCode key", app && !("branchCode" in app), JSON.stringify(app ?? null).slice(0, 300));
  await page.close();
}
if (cp) { await newDeal(true); await newDeal(false); }

await browser.close();
const failed = results.filter(([, p]) => !p).length;
console.log(`\n== org_branch_ui: ${results.length - failed} passed, ${failed} failed ==`);
process.exit(failed ? 1 : 0);
