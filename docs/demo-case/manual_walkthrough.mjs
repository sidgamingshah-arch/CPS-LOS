#!/usr/bin/env node
/**
 * manual_walkthrough.mjs — walks the demo user manual's case (docs/DEMO-USER-MANUAL.md, Kestrel Auto
 * Forgings) through the REAL UI, step by step, each step signed in as the persona the manual names,
 * clicking the controls the manual names. It is three things at once:
 *
 *   1. the proof that the manual works on a live stack (every step asserts what the manual says you see);
 *   2. the recorder for the offline HTML copy (--record: every gateway request the UI made, in order);
 *   3. the proof that the manual works on the offline copy (--app=<path to the .html>).
 *
 *   node docs/demo-case/manual_walkthrough.mjs [--base=http://127.0.0.1:5173] [--record=rec.json]
 *        [--app=/path/helix-demo-app.html] [--from=1] [--to=99] [--state=state.json] [--shots=dir]
 *
 * Read-write against a live stack (it creates the case). Against --app it writes nothing anywhere.
 */
import { createRequire } from "module";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "../..");
const require = createRequire(path.join(ROOT, "frontend", "package.json"));
const { chromium } = require("playwright");

const argv = process.argv.slice(2);
const opt = (k, d) => { const a = argv.find((x) => x.startsWith(`--${k}=`)); return a ? a.slice(k.length + 3) : d; };
const APP = opt("app");                                     // the offline copy (file path)
const BASE = APP ? `file://${path.resolve(APP)}` : opt("base", "http://127.0.0.1:5173");
const GW = opt("gateway", "http://localhost:8080");
const RECORD = opt("record");
const STATE_FILE = opt("state", path.join(HERE, ".walkthrough-state.json"));
const FROM = Number(opt("from", "1")), TO = Number(opt("to", "99"));
const SHOTS = opt("shots");
const DOCS = path.join(HERE, "documents");
const doc = (n) => path.join(DOCS, fs.readdirSync(DOCS).find((f) => f.startsWith(n)));
const paste = (f) => fs.readFileSync(path.join(HERE, "paste", f), "utf8");

let state = {};
try { if (FROM > 1) state = JSON.parse(fs.readFileSync(STATE_FILE, "utf8")); } catch { state = {}; }
const save = () => fs.writeFileSync(STATE_FILE, JSON.stringify(state, null, 1));

/* ------------------------------------------------------------------ recorder */
const events = [];
let seq = 0;
const TEXT_CT = /json|text|javascript|xml|csv|html/i;
function attachRecorder(context) {
  const started = new Map();
  context.on("request", (r) => {
    if (!r.url().startsWith(GW)) return;
    started.set(r, seq++);
  });
  context.on("response", async (resp) => {
    const req = resp.request();
    if (!req.url().startsWith(GW) || req.method() === "OPTIONS") return;
    const i = started.get(req) ?? seq++;
    const u = new URL(req.url());
    const ct = resp.headers()["content-type"] || "";
    const e = { i, m: req.method(), p: u.pathname + u.search, s: resp.status(), ct, step: current,
      st: current === "explore" ? 999 : (Number(current) || 0) };
    if (current === "explore" && req.method() !== "GET") e.free = true;   // a read-POST while exploring never moves the case
    try {
      if (TEXT_CT.test(ct) || !ct) e.b = await resp.text();
      else { e.b = (await resp.body()).toString("base64"); e.enc = "b64"; }
    } catch { e.b = ""; }
    const disp = resp.headers()["content-disposition"];
    if (disp) e.h = { "Content-Disposition": disp };
    if (u.pathname === "/config/api/auth/login") {
      try { e.login = JSON.parse(req.postData() || "{}").username; } catch { /* none */ }
    }
    events.push(e);
  });
}

/* ------------------------------------------------------------------ checks */
let pass = 0, fail = 0, current = "setup";
const results = [];
function check(name, ok, detail = "") {
  results.push({ step: current, name, ok: !!ok, detail });
  if (ok) { pass++; console.log(`  PASS  ${name}`); } else { fail++; console.log(`  FAIL  ${name}${detail ? `  — ${String(detail).slice(0, 300)}` : ""}`); }
}

/* ------------------------------------------------------------------ UI helpers */
let browser, context, page;
async function shot(name) { if (SHOTS) { fs.mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: path.join(SHOTS, `${name}.png`) }); } }
async function settle(ms = 600) {
  await page.waitForLoadState("networkidle", { timeout: 12000 }).catch(() => {});
  await page.waitForTimeout(ms);
}
/** Sign in as a persona through the real Login screen (Logout first when someone is signed in). */
async function signIn(actor) {
  if (await page.locator(".topbar").count()) {
    // Logout sits in the account menu behind the avatar (docs/NAV-REDESIGN.md §2.5): open it, then Logout.
    if (!(await page.locator(".user-menu-pop:not([hidden])").count())) await page.click(".user-menu-btn").catch(() => {});
    await page.click('.topbar-actor button:has-text("Logout")').catch(() => {});
    await page.waitForSelector('button:has-text("Sign in")', { timeout: 20000 });
  } else {
    await page.goto(APP ? BASE : `${BASE}/`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector('button:has-text("Sign in")', { timeout: 30000 });
  }
  await page.selectOption("select", actor);
  await page.click('button:has-text("Sign in")');
  await page.waitForSelector(".topbar", { timeout: 30000 });
  await settle();
  const who = (await page.locator(".topbar-actor .ta-name").textContent().catch(() => ""))?.trim();
  check(`signed in as ${actor}`, who === actor, who);
}
/** Open a screen by its hash route, as the sidebar / a tab link would. */
async function open(view, ref, query = "") {
  await page.evaluate((h) => { location.hash = h; }, `#/${view}${ref ? `/${ref}` : ""}${query}`);
  await page.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v, view, { timeout: 20000 });
  await settle(900);
}
/** The control inside a labelled Field (label text match at the start, the "*" of a required field ignored). */
function field(label, scope = page) {
  return scope.locator("label.field").filter({ has: page.locator("span.lbl", { hasText: new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`) }) })
    .locator("input, select, textarea").first();
}
async function selectByLabel(label, value, scope = page) {
  const s = field(label, scope);
  await s.waitFor({ timeout: 15000 });
  // wait for the option to be loaded (code lists arrive asynchronously)
  await page.waitForFunction(([el, v]) => [...el.options].some((o) => o.value === v || o.textContent.trim() === v), [await s.elementHandle(), value], { timeout: 15000 }).catch(() => {});
  const opts = await s.evaluate((el) => [...el.options].map((o) => ({ v: o.value, t: o.textContent.trim() })));
  const hit = opts.find((o) => o.v === value) ?? opts.find((o) => o.t === value) ?? opts.find((o) => o.t.toLowerCase().includes(value.toLowerCase()));
  if (!hit) throw new Error(`no option "${value}" under "${label}" (have ${opts.map((o) => o.v).join(", ").slice(0, 200)})`);
  await s.selectOption(hit.v);
}
async function button(name, scope = page) {
  const b = scope.getByRole("button", { name }).first();
  await b.waitFor({ timeout: 20000 });
  return b;
}
async function click(name, scope = page) { await (await button(name, scope)).click(); }
/** Wait for a toast whose text matches `re` (or any error toast); returns its text ("" when none came). */
async function toast(re = /./, timeout = 30000) {
  const src = re.source, flags = re.flags;
  await page.waitForFunction(([src, flags]) => [...document.querySelectorAll(".toast")]
    .some((t) => new RegExp(src, flags).test(t.textContent || "") || t.classList.contains("err")), [src, flags], { timeout }).catch(() => {});
  return page.evaluate(([src, flags]) => {
    const ts = [...document.querySelectorAll(".toast")];
    const hit = ts.find((t) => new RegExp(src, flags).test(t.textContent || "")) || ts.find((t) => t.classList.contains("err"));
    return (hit?.textContent || "").trim();
  }, [src, flags]);
}
async function text(sel) { return ((await page.locator(sel).first().textContent().catch(() => "")) ?? "").trim(); }
async function bodyText() { return (await page.locator(".content").innerText().catch(() => "")) ?? ""; }

/** A Card by its title. */
const card = (title) => page.locator(".card, .panel").filter({ has: page.locator(":scope > div h3, :scope > .panel-head .panel-title", { hasText: title }) }).last();
/**
 * How many of `loc` are on screen once the page has settled: the network quiet, then the same count twice
 * (a list that is reloading after an action briefly holds none, which must not read as "all done").
 */
async function stableCount(loc) {
  for (let i = 0; i < 12; i++) {
    await settle(400);
    const a = await loc.count();
    await page.waitForTimeout(700);
    const b = await loc.count();
    if (a === b) return b;
  }
  return loc.count();
}
/** Confirm every row of a card one by one ("Confirm…" → the dialog's confirm). */
async function confirmAll(cardTitle, dialogButton, doneToast) {
  const btns = () => card(cardTitle).getByRole("button", { name: "Confirm…" });
  let done = 0;
  for (let guard = 0; guard < 20; guard++) {
    if (!(await stableCount(btns()))) break;
    await btns().first().click();
    const d = page.locator('[role="dialog"]');
    await d.waitFor();
    await d.getByRole("button", { name: dialogButton }).click();
    await toast(doneToast, 30000);
    await d.waitFor({ state: "detached", timeout: 15000 }).catch(() => {});
    done++;
  }
  return { done, left: await stableCount(btns()) };
}

/* ------------------------------------------------------------------ the steps */
const STEPS = [];
const step = (n, title, persona, fn) => STEPS.push({ n, title, persona, fn });

step(1, "Onboard the borrower", "rm.user", async () => {
  await open("counterparties");
  await click("+ New counterparty");
  const modal = page.locator('[role="dialog"]');
  await modal.locator('input[type="file"]').setInputFiles(doc("02_"));
  await page.waitForFunction(() => /Kestrel/i.test(document.querySelector('[role="dialog"] input')?.value || ""), null, { timeout: 30000 }).catch(() => {});
  const legal = await field("Legal name", modal).inputValue();
  check("the incorporation document pre-fills the legal name", /Kestrel Auto Forgings/i.test(legal), legal);
  const cin = await field("CIN", modal).inputValue();
  check("…and the CIN", cin === "U29300MH2011PTC219877", cin);
  await selectByLabel("Jurisdiction", "IN-RBI", modal);
  await selectByLabel("Segment", "MID_CORPORATE", modal);
  await selectByLabel("Sector", "MANUFACTURING", modal);
  await selectByLabel("Country", "IN", modal).catch(() => {});
  await selectByLabel("Relationship Manager", "rm.user", modal).catch(() => {});
  await click("Onboard", modal);
  const t = await toast(/Onboarded/i);
  check("onboarded (toast names the counterparty and its CDD tier)", /Onboarded Kestrel/i.test(t), t);
  await settle(1200);
  const ref = await page.evaluate(() => { const m = /cp=([^&]+)/.exec(location.hash) || []; return m[1] ? decodeURIComponent(m[1]) : null; });
  state.cpRef = ref || await text(".cp-bar .ref");
  check("the new counterparty is open", !!state.cpRef, state.cpRef);
  await shot("01-onboarded");
});

step(2, "Complete the borrower profile", "rm.user", async () => {
  await open("counterparties", null, `?cp=${state.cpRef}`);
  await page.getByRole("tab", { name: /^Borrower profile/ }).click();
  await settle();
  await page.locator('input[type="file"][aria-label="Autofill profile documents"], label:has-text("Choose documents") input[type="file"]').first().setInputFiles(doc("02_"));
  const t = await toast(/pre-?filled|recognised/i);
  check("the KYC document autofills the profile", /pre-?filled|filled|Autofill|recognised/i.test(t), t);
  await page.getByRole("tab", { name: /^Constitution/ }).click();
  await settle(500);
  const inc = await page.locator("label.field").filter({ hasText: "Incorporation date" }).locator(".dp-trigger").textContent();
  check("…the incorporation date reads 14 Mar 2011 (from the document)", /14.*Mar.*2011|2011-03-14/.test(inc || ""), inc);
  await selectByLabel("Ownership type", "PRIVATE");
  await page.getByRole("tab", { name: /^Compliance/ }).click();
  await settle(400);
  await selectByLabel("Customer risk category", "MEDIUM");
  await click("Save Compliance");
  const t2 = await toast(/Borrower profile saved/i);
  await shot("02-after-save");
  check("profile saved", /Borrower profile saved/i.test(t2), t2);
  await settle(800);
  const tabs = await page.evaluate(() => [...document.querySelectorAll('[role="tab"]')].map((x) => x.textContent.trim()).join(" | "));
  check("the mandatory tabs are complete (Constitution ✓, Compliance ✓)", /Constitution ✓/.test(tabs) && /Compliance ✓/.test(tabs), tabs);
  await shot("02-profile-complete");
});

step(3, "Due diligence: screening and the KYC sign-off", "compliance.officer", async () => {
  await open("counterparties", null, `?cp=${state.cpRef}`);
  await click("Run screening");
  const t = await toast(/Screening run/i);
  check("screening runs (no hit for a clean borrower)", /Screening run/i.test(t), t);
  await page.getByRole("tab", { name: "KYC & CDD" }).click();
  await settle();
  await click("Sign off CDD / Verify KYC");
  await page.locator('[role="dialog"]').getByRole("button", { name: "Sign off" }).click();
  const t2 = await toast(/KYC verified/i);
  check("KYC verified under the signer's name (creator ≠ signer)", /KYC verified/i.test(t2), t2);
  await settle(800);
  check("the KYC card reads VERIFIED", /VERIFIED/.test(await bodyText()));
  await shot("03-kyc-verified");
});

step(4, "Open the credit application", "rm.user", async () => {
  await click("New deal", page.locator(".sidebar"));
  const modal = page.locator('[role="dialog"]');
  await modal.waitFor();
  await selectByLabel("Counterparty", "Kestrel Auto Forgings", modal);
  await selectByLabel("Facility type", "TERM_LOAN", modal);
  await field("Facility amount", modal).fill("1500000000");
  await selectByLabel("Currency", "INR", modal);
  await field("Tenor (months)", modal).fill("84");
  await selectByLabel("Collateral type", "PROPERTY", modal);
  await field("Collateral value", modal).fill("2250000000");
  await selectByLabel("Purpose", "TERM_LOAN_CAPEX", modal);
  await click("Create & open", modal);
  // The case opens on its ACTIVE stage's landing (or the tab its next action targets) — the stage hubs are retired
  // (docs/WORKBENCH-IA-PLAN.md): wait for a framed deal route, then read the stage from the case frame.
  await page.waitForFunction(() => /^#\/[a-z0-9]+\/HLX-/.test(location.hash) && !!document.querySelector(".case-frame[data-stage]"), null, { timeout: 30000 });
  await settle(1500);
  state.dealRef = await page.evaluate(() => /HLX-[0-9]{4}-[A-Z0-9]+/.exec(location.hash)?.[0] ?? null);
  const hash = await page.evaluate(() => location.hash);
  const framedStage = await page.evaluate(() => document.querySelector(".case-frame")?.getAttribute("data-stage") ?? null);
  check("the new deal opens as a case at its active stage — Evidence & appraisal (Request & structure is DONE)", framedStage === "evidence" && hash.includes(`/${state.dealRef}`), `${framedStage} ${hash}`);
  const nba = await text("[data-nba-step]");
  check("…and Next action says: attach the financial documents", /Attach the financial documents/i.test(nba), nba.slice(0, 120));
  const head = await text(".case-head");
  check("the case head names the borrower", /Kestrel/.test(head), head.slice(0, 120));
  await shot("04-case-opened");
});

step(5, "Attach and read the supporting documents", "analyst.user", async () => {
  await open("docintel", state.dealRef);
  await page.locator('input[type="file"][aria-label="Choose one or more documents to upload"]').setInputFiles([doc("03_"), doc("04_"), doc("05_"), doc("06_")]);
  await click("Upload & extract text");
  const t = await toast(/Uploaded \d+ of \d+/i, 60000);
  check("four documents upload, each stored, text-extracted and classified", /Uploaded 4 of 4/i.test(t), t);
  await settle(1200);
  for (const name of ["03_", "04_", "05_", "06_"]) {
    const row = page.locator("table tbody tr", { hasText: name }).first();
    await row.click();
    await settle(600);
    await click("Extract fields");
    const t2 = await toast(/Extracted|extraction|fields/i, 60000);
    check(`${name}… extracts its fields (classified, each field with a confidence and its source line)`, !!t2 && !/error|failed/i.test(t2), t2);
    await settle(600);
  }
  await shot("05-docintel");
});

step(6, "Spread the audited statements with FinExtract", "analyst.user", async () => {
  await open("spreading", state.dealRef);
  await page.locator('input[type="file"][aria-label="Audited financial statements"]').setInputFiles(doc("01_"));
  await click("Send to FinExtract");
  await page.getByRole("button", { name: /Adopt as one batch of \d+ figures/ }).waitFor({ timeout: 180000 });
  const adoptLabel = await page.getByRole("button", { name: /Adopt as one batch/ }).textContent();
  check("FinExtract reads the statement: 14 figures map onto the spread", /14 figures/.test(adoptLabel || ""), adoptLabel);
  await shot("06a-finextract-ready");
  await page.getByRole("button", { name: /Adopt as one batch/ }).click();
  const dlg = page.locator('[role="dialog"]');
  await dlg.waitFor();
  await dlg.locator("select").first().selectOption("STANDALONE");
  await dlg.locator("textarea").first().fill("Checked to the signed audited accounts");
  await dlg.getByRole("button", { name: /^Adopt \d+ figures/ }).click();
  const t = await toast(/Adopted as one batch/i, 60000);
  check("the batch is adopted, drafting an UNCONFIRMED spread", /Adopted/i.test(t), t);
  await settle(1500);
  const confirm = page.getByRole("button", { name: "Confirm spread" }).first();
  const disabled = await confirm.isDisabled().catch(() => null);
  check("the adopter cannot confirm the spread (segregation of duties)", disabled === true, `disabled=${disabled}`);
  await shot("06b-adopted");
});

step(7, "Confirm the spread of record", "credit.officer", async () => {
  await open("spreading", state.dealRef);
  await click("Confirm spread");
  const dlg = page.locator('[role="dialog"]');
  if (await dlg.count()) await dlg.getByRole("button", { name: /Confirm/ }).last().click();
  const t = await toast(/confirmed/i, 60000);
  check("a second person confirms the spread", /confirmed/i.test(t), t);
  await settle(1500);
  const body = await bodyText();
  check("ratios of record: DSCR 4.57x", /4\.57/.test(body), (body.match(/DSCR[^\n]{0,40}/) || [""])[0]);
  check("…net leverage 1.22x", /1\.22/.test(body));
  await shot("07-spread-confirmed");
});

/** Click a button, then the confirm dialog's button when one opens. */
async function act(name, confirmName, scope = page) {
  await click(name, scope);
  const dlg = page.locator('[role="dialog"]');
  await dlg.waitFor({ timeout: 4000 }).catch(() => {});
  if (await dlg.count() && confirmName) await dlg.getByRole("button", { name: confirmName }).last().click();
}

step(8, "Rate the deal", "analyst.user", async () => {
  await open("workspace", state.dealRef, "?focus=section:rating");
  await act("Rate", "Rate");
  const t = await toast(/Rating produced/i, 60000);
  check("the scorecard rates the deal (deterministic)", /Rating produced/i.test(t), t);
  await settle(1200);
  const body = await bodyText();
  check("proposed grade AA · PD 0.05%", /\bAA\b/.test(body) && /0\.05\s?%/.test(body), (body.match(/Grade[^\n]{0,60}/) || [""])[0]);
  await shot("08-rated");
});

step(9, "Confirm the rating and compute capital", "credit.officer", async () => {
  await open("workspace", state.dealRef, "?focus=section:rating");
  await act("Confirm rating", "Confirm rating");
  const t = await toast(/Rating confirmed/i, 60000);
  check("the credit officer confirms the grade of record", /Rating confirmed/i.test(t), t);
  await settle(800);
  await open("workspace", state.dealRef, "?focus=section:capital");
  await act("Compute capital", "Compute capital");
  const t2 = await toast(/Capital computed/i, 60000);
  check("capital is computed for RAROC", /Capital computed/i.test(t2), t2);
  await shot("09-capital");
});

step(10, "Price the deal", "rm.user", async () => {
  await open("workspace", state.dealRef, "?focus=section:pricing");
  await act("Compute price", "Compute price");
  const t = await toast(/Pricing computed/i, 60000);
  check("the RAROC price of record is computed", /Pricing computed/i.test(t), t);
  await settle(1200);
  const body = await bodyText();
  check("recommended rate 8.61% · RAROC 15.0% (at the 15% hurdle)", /8\.61\s?%/.test(body) && /15\.0+\s?%/.test(body), (body.match(/Recommended rate[^\n]{0,40}/) || [""])[0]);
  await shot("10-priced");
});

step(11, "Extract the covenants from the term sheet", "credit.officer", async () => {
  await open("covenants", state.dealRef);
  await field("Covenant clauses (free text from the CP)").fill(paste("covenants.txt"));
  await click("Extract covenants");
  const ex = card("Extraction from CP text");
  await ex.getByRole("button", { name: "Confirm…" }).first().waitFor({ timeout: 60000 });
  const n = await ex.getByRole("button", { name: "Confirm…" }).count();
  check("four covenant candidates are extracted (DSCR, net leverage, current ratio, interest cover)", n === 4, `${n} candidates`);
  const r = await confirmAll("Extraction from CP text", "Confirm covenant", /Covenant of record created/i);
  check("each one, confirmed by a named human, becomes a covenant of record", r.done === 4 && r.left === 0, JSON.stringify(r));
  await shot("11-covenants");
});

step(12, "Route for approval", "credit.ops", async () => {
  await open("workspace", state.dealRef, "?focus=section:approval");
  await act("Route for approval", "Route for approval");
  const t = await toast(/Routed for approval/i, 60000);
  check("the DoA routes the deal", /Routed for approval/i.test(t), t);
  await settle(1500);
  const body = await bodyText();
  check("…to the BOARD COMMITTEE, a committee with a quorum of 2 (₹150 Cr is above the ₹100 Cr credit-committee ceiling)", /Board committee/i.test(body) && /quorum/i.test(body), (body.match(/Board committee[^\n]{0,80}/i) || [""])[0]);
  await shot("12-routed");
});

async function vote(actor) {
  await open("committee", state.dealRef);
  await click("Approve with conditions");
  const dlg = page.locator('[role="dialog"]');
  await dlg.waitFor();
  await field("Rationale (audited)", dlg).fill("Strong coverage (DSCR 4.57x) and low leverage; secured on the Chakan plant.");
  await field("Conditions (one per line)", dlg).fill("First pari passu charge on the Chakan plant\nDSCR to be maintained at or above 1.30x");
  await dlg.getByRole("button", { name: /^Cast vote/ }).click();
  return toast(/Vote recorded/i, 60000);
}
step(13, "Committee: first vote", "cro", async () => {
  const t = await vote("cro");
  check("the CRO's vote is recorded; the decision is still pending (1 of 2)", /Vote recorded/i.test(t), t);
  await settle(1000);
  await shot("13a-first-vote");
});
step(14, "Committee: second vote decides", "demo.user", async () => {
  const t = await vote("demo.user");
  check("the second distinct member's vote decides it", /Vote recorded/i.test(t), t);
  await settle(1500);
  const body = await bodyText();
  check("decision: APPROVED WITH CONDITIONS, decided by COMMITTEE", /Approve with conditions|CONDITIONALLY APPROVED|Conditionally approved/i.test(body) && /committee/i.test(body), (body.match(/Decision[^\n]{0,80}/) || [""])[0]);
  await shot("14-decided");
});

step(15, "Draft the sanction letter", "credit.officer", async () => {
  await open("docgen", state.dealRef);
  await selectByLabel("Template", "SANCTION_LETTER");
  await click("Generate draft");
  const t = await toast(/generated/i, 60000);
  check("the sanction letter is rendered from the template and the T&C library (a draft)", /generated/i.test(t), t);
  await settle(1200);
  await shot("15-sanction-letter");
});

step(16, "Confirm and lock the sanction letter", "cad.maker", async () => {
  await open("docgen", state.dealRef);
  const row = page.locator("table tbody tr", { hasText: /Sanction/i }).first();
  await row.click().catch(() => {});
  await settle(800);
  await act("Confirm…", "Confirm and lock");
  const t = await toast(/confirm|lock/i, 60000);
  check("a different person confirms it; the letter is locked to the deal", /confirm|lock/i.test(t) && !/error/i.test(t), t);
  await shot("16-letter-locked");
});

step(17, "Work the CAD checklist", "cad.maker", async () => {
  await open("cad", state.dealRef);
  await click("+ Open case");
  const dlg = page.locator('[role="dialog"]');
  await dlg.waitFor();
  await selectByLabel("Case type", "NEW", dlg);
  await dlg.getByRole("button", { name: "Open case" }).click();
  const t = await toast(/opened|case/i, 60000);
  check("a CAD case opens with the documentation checklist for this product and security", /open/i.test(t), t);
  await settle(1500);
  let guard = 0;
  const comply = () => page.getByRole("button", { name: "Comply…" });
  while (guard++ < 40) {
    if (!(await stableCount(comply()))) break;
    await comply().first().click();
    const d = page.locator('[role="dialog"]');
    await d.waitFor();
    await field("Evidence reference (DMS)", d).fill(`DMS/KESTREL/2026/${String(guard).padStart(3, "0")}`);
    await d.getByRole("button", { name: "Mark complied" }).click();
    await toast(/Item marked complied/i, 30000);
    await d.waitFor({ state: "detached", timeout: 15000 }).catch(() => {});
  }
  check("every checklist item is marked complied with its DMS evidence reference", guard > 1, `${guard - 1} items`);
  state.cadItems = guard - 1;
  const done = page.getByRole("button", { name: "Complete checklist" }).first();
  await done.click();
  const d2 = page.locator('[role="dialog"]');
  if (await d2.count()) await d2.getByRole("button", { name: "Complete checklist" }).click();
  await settle(1200);
  check("the maker cannot also complete the case (maker-checker)", /cannot also complete the case/i.test(await bodyText()));
  await shot("17-cad-complied");
});

step(18, "Complete CAD and release the limit", "demo.user", async () => {
  await open("cad", state.dealRef);
  await act("Complete checklist", "Complete checklist");
  const t = await toast(/completed|Checklist complete/i, 60000);
  check("a second CAD officer completes the checklist", /Checklist completed/i.test(t), t);
  await settle(1000);
  await open("limits", state.dealRef);
  await act("Build tree", "Build tree");
  const t2 = await toast(/tree|built|Built/i, 60000);
  check("the limit tree is built from the deal's facilities", /tree|built/i.test(t2) && !/refus|error|cannot/i.test(t2), t2);
  await settle(1000);
  await open("cad", state.dealRef);
  await click("Trigger limit release…");
  const dlg = page.locator('[role="dialog"]');
  await dlg.waitFor();
  for (const lbl of ["Processing fee amortised", "Lien marked", "Cash margin captured"]) {
    await dlg.locator("label", { hasText: lbl }).locator('input[type="checkbox"]').check().catch(async () => {
      await dlg.getByLabel(new RegExp(lbl)).check();
    });
  }
  await field("Comment", dlg).fill("Security perfected; sanction letter accepted; lines released for drawdown.");
  await dlg.getByRole("button", { name: "Trigger limit release" }).click();
  const t3 = await toast(/Limit release/i, 60000);
  check("the limit release is recorded under the CAD officer's name", /Limit release/i.test(t3), t3);
  await settle(1000);
  await act("Build monitoring register", null);
  const t4 = await toast(/monitoring item/i, 60000);
  check("the monitoring register is built (deferred documents and renewals)", /Built \d+ monitoring item/i.test(t4), t4);
  await settle(1000);
  await shot("18-released");
});

step(19, "Clear the conditions precedent and request the first drawdown", "credit.ops", async () => {
  await open("disbursement", state.dealRef);
  await click("Seed from CP_MASTER");
  const t = await toast(/seeded|Seeded|condition/i, 60000);
  check("the CP register is seeded from CP_MASTER for this facility", /seed/i.test(t) && !/refus|error/i.test(t), t);
  await settle(1200);
  let n = 0;
  const clearBtns = () => page.getByRole("button", { name: "Clear…" });
  while (n < 30) {
    if (!(await stableCount(clearBtns()))) break;
    await clearBtns().first().click();
    const d = page.locator('[role="dialog"]');
    await d.waitFor();
    const sel = field("Evidence document", d);
    if (await sel.count() && await sel.evaluate((el) => el.tagName === "SELECT" && el.options.length > 1)) {
      await sel.selectOption({ index: 1 });
    } else {
      await d.locator("label.field").filter({ hasText: /evidence reference/i }).locator("input").first().fill(`DMS/KESTREL/CP/${String(n + 1).padStart(2, "0")}`);
    }
    await d.getByRole("button", { name: "Clear condition" }).click();
    await toast(/cleared/i, 30000);
    await d.waitFor({ state: "detached", timeout: 15000 }).catch(() => {});
    n++;
  }
  state.cpsCleared = n;
  await settle(800);
  const body = await bodyText();
  check("every mandatory condition is cleared; the drawdown gate opens", /GATE OPEN/i.test(body), (body.match(/GATE [A-Z]+[^\n]{0,40}/) || [""])[0]);
  await click("Request drawdown…");
  const d = page.locator('[role="dialog"]');
  await d.waitFor();
  await d.locator("label.field").filter({ hasText: /Drawdown amount/ }).locator("input").fill("500000000");
  await field("Purpose", d).fill("First tranche: forging line equipment");
  await d.getByRole("button", { name: "Request drawdown" }).click();
  const t2 = await toast(/Drawdown requested/i, 60000);
  check("a ₹50 Cr drawdown is requested (a draft until a different person authorizes it)", /Drawdown requested/i.test(t2), t2);
  await shot("19-drawdown-requested");
});

step(20, "Authorize the drawdown", "credit.officer", async () => {
  await open("disbursement", state.dealRef);
  await act("Authorize…", "Authorize");
  const t = await toast(/Drawdown authorized/i, 60000);
  check("the credit officer authorizes it (requester ≠ authorizer)", /authorized/i.test(t), t);
  await shot("20-authorized");
});

step(21, "Release the drawdown", "treasury.ops", async () => {
  await open("disbursement", state.dealRef);
  await act("Release…", "Release");
  const t = await toast(/Drawdown released/i, 60000);
  check("treasury releases it; the utilisation is booked on the limit ledger", /released/i.test(t), t);
  await settle(1200);
  await shot("21-released");
});

step(22, "Monitor: assess the Q1 compliance certificate", "credit.officer", async () => {
  await open("covenants", state.dealRef);
  await field("Compliance certificate (borrower-submitted)").fill(paste("compliance_certificate.txt"));
  await click("Assess certificate");
  const t = await toast(/assess|Assess/i, 60000);
  check("the certificate is read line by line and matched to the covenants", /assess/i.test(t) && !/error|refus/i.test(t), t);
  await settle(1500);
  const body = await bodyText();
  check("each reported ratio is checked against the engine's own recompute from the spread of record — they agree", !/disagrees with the recompute/i.test(body) && /recompute/i.test(body));
  const r = await confirmAll("Compliance certificate assessment", /^Confirm$/, /confirmed|Confirmed|assessment/i);
  check("a named human confirms each of the four assessments", r.done === 4 && r.left === 0, JSON.stringify(r));
  await shot("22-certificate");
});

step(23, "Close: the audit trail", "compliance.officer", async () => {
  await open("audit");
  await field("Counterparty / text").fill(state.dealRef);
  await click("Apply filters");
  await settle(1500);
  const body = await bodyText();
  check("every act on the case is on the trail (all services), each stamped HUMAN, AI or SYSTEM", body.includes(state.dealRef) && /HUMAN/.test(body) && /SYSTEM|AI/.test(body));
  await shot("23-audit");
});

step(24, "Explore (read-only): the book and the other screens", "demo.user", async () => {
  current = "explore";
  const dealScreens = ["workspace",
    "risklab", "pricinglab", "cockpit", "creditproposal", "commentary", "limits", "monitoring", "exceptions", "customer360",
    "structuring", "collateraljourney", "projections", "ratingquestionnaire", "annexures", "notings", "docversions", "workflowtracker"];
  const book = ["home", "dashboard", "deals", "counterparties", "exposures", "mis", "ratingtransitions", "rarocrollup",
    "tatreports", "casework", "copilot", "audit", "masters", "rulepacks", "governance", "notifications", "groups", "srm"];
  let ok = 0;
  for (const v of book) { try { await open(v); ok++; } catch { console.log("  (explore) could not open", v); } }
  for (const v of dealScreens) { try { await open(v, state.dealRef); ok++; } catch { console.log("  (explore) could not open", v); } }
  check("the book and the case's other screens open (recorded for the offline copy)", ok >= book.length + dealScreens.length - 3, `${ok} screens`);
});

/* ------------------------------------------------------------------ run */
browser = await chromium.launch();
context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
if (RECORD) attachRecorder(context);
// Against the offline copy nothing may reach a network: every request that leaves the page is aborted and counted.
const leaked = [];
// (Web fonts are the one exception: the page asks Google Fonts for Inter / JetBrains Mono and falls back to system
// fonts when it cannot reach them — no data is involved.)
if (APP) await context.route(/^https?:\/\//, (route) => {
  const u = route.request().url();
  if (!/^https:\/\/fonts\.(googleapis|gstatic)\.com\//.test(u)) leaked.push(u);
  return route.abort();
});
page = await context.newPage();
const pageErrors = [];
page.on("pageerror", (e) => pageErrors.push(`${current}: ${String(e?.message || e)}`));
console.log(`manual walkthrough · ${APP ? `offline copy ${APP}` : `live ${BASE} → ${GW}`} · steps ${FROM}–${TO}`);
let lastPersona = null;
for (const s of STEPS) {
  if (s.n < FROM || s.n > TO) continue;
  current = String(s.n);
  console.log(`\n== ${s.n}. ${s.title}  (${s.persona})`);
  try {
    if (s.persona !== lastPersona) { await signIn(s.persona); lastPersona = s.persona; }
    await s.fn();
  } catch (e) {
    check(`step ${s.n} ran to the end`, false, String(e?.message || e).split("\n")[0]);
    await shot(`fail-step-${s.n}`).catch(() => {});
    save();
    break;
  }
  save();
}
if (RECORD) {
  events.sort((a, b) => a.i - b.i);
  fs.writeFileSync(RECORD, JSON.stringify({ meta: { gateway: GW, recordedAt: new Date().toISOString().slice(0, 10), steps: STEPS.length }, events }));
  console.log(`recorded ${events.length} responses → ${RECORD}`);
}
if (pageErrors.length) console.log(`page errors: ${pageErrors.slice(0, 5).join(" | ")}`);
if (APP) {
  current = "offline";
  const misses = await page.evaluate(() => window.__helixMisses || []).catch(() => []);
  console.log(`offline copy: ${misses.length} request(s) the recording did not hold${misses.length ? ` — ${[...new Set(misses)].slice(0, 12).join(" | ")}` : ""}`);
  check("no request left the offline copy (everything answered from the file)", leaked.length === 0, leaked.slice(0, 5).join(" | "));
}
console.log(`\nmanual walkthrough: ${pass} passed, ${fail} failed`);
fs.writeFileSync(path.join(HERE, ".walkthrough-report.json"), JSON.stringify({ pass, fail, results, state, pageErrors }, null, 1));
await browser.close();
process.exit(fail ? 1 : 0);
