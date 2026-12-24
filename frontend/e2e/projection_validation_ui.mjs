/**
 * projection_validation_ui.mjs — week U1 lane c: the read-only Projection validation card on the Projections screen,
 * against the running stack (API proof in scripts/e2e_projection_validation.py).
 *   1. Fixture through the gateway: a prior deal P (confirmed spread FY2025, a structure, a confirmed projection) and a
 *      renewal N copied from P with a confirmed spread FY2026.
 *   2. With the policy as shipped (not in force): the card shows NOT EVALUATED, and its notice is the read's own
 *      reason (which names PROJECTION_VALIDATION_POLICY), the DETERMINISTIC · READ-ONLY badge, no AI badge and no
 *      line table.
 *   3. With a probe policy version in force (maker-checker, restored in finally): EVALUATED, one row per line and
 *      year with its status chip, "Not stated" where the read states no figure, the policy record and the basis
 *      (the prior projection's and the spread of record's version numbers as the read states them), and the sub
 *      naming which columns are amounts and which are fractions.
 *   4. No raw JSON on the card; the screen keeps one PageHeader; the card reads with a GET, and the page sends no
 *      non-GET request at all while it reloads (sign-in, session and preference calls are named and excepted).
 * Usage: node e2e/projection_validation_ui.mjs [screenshot dir]   (Vite on :5173, gateway on :8080)
 */
import { chromePath, loadPlaywright, login } from "./e2e_common.mjs";
const { name: PW_NAME, pw } = loadPlaywright();
const GW = "http://localhost:8080", BASE = "http://localhost:5173";
const OUT = process.argv[2] || "/tmp/projection-validation-ui"; (await import("node:fs")).mkdirSync(OUT, { recursive: true });
const SUF = String(Date.now()).slice(-9);
const TYPE = "PROJECTION_VALIDATION_POLICY";

async function api(method, path, body, actor = "rm.user") {
  const r = await fetch(GW + path, { method, headers: { "Content-Type": "application/json", "X-Actor": actor }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); let j = null; try { j = t ? JSON.parse(t) : null; } catch { j = t; }
  if (!r.ok) throw new Error(`${method} ${path} ${r.status} ${t.slice(0, 300)}`);
  return j;
}
const results = [];
const ok = (name, cond, detail = "") => { results.push([name, !!cond]); console.log(`  ${cond ? "PASS" : "FAIL"}  ${name}${cond ? "" : "  " + String(detail).slice(0, 400)}`); };

const fin = (rev) => {
  const s = rev / 800e6;
  return { REVENUE: rev, COGS: 560e6 * s, OPERATING_EXPENSES: 120e6 * s, DEPRECIATION: 20e6 * s, INTEREST_EXPENSE: 30e6 * s,
    TAX: 17.5e6 * s, TOTAL_ASSETS: 900e6 * s, CURRENT_ASSETS: 400e6 * s, CASH: 40e6 * s, CURRENT_LIABILITIES: 350e6 * s,
    SHORT_TERM_DEBT: 200e6 * s, LONG_TERM_DEBT: 150e6 * s, CURRENT_PORTION_LTD: 25e6 * s, NET_WORTH: 300e6 * s, CFO: 70e6 * s };
};
const period = (label, vals, end) => ({ label, gaap: "IND_AS", currency: "INR", periodEnd: end,
  lines: Object.fromEntries(Object.entries(vals).map(([k, v]) => [k, { value: v, sourceDocument: `pvui_${SUF}.pdf`, sourcePage: "P1", coordinates: "t1", confidence: 0.97 }])) });

// A renewal is the same obligor's next deal: N is opened on P's counterparty (the read compares nothing else).
async function newDeal(tag, sameCp) {
  const cp = sameCp ?? await api("POST", "/counterparty/api/counterparties", {
    legalName: `ProjVal UI ${tag} ${SUF} Ltd`, legalForm: "PUBLIC_LTD", registrationNo: `PVU${tag}${SUF}`, jurisdiction: "IN-RBI",
    segment: "MID_CORPORATE", sector: "MANUFACTURING", country: "IN", listedEntity: true, regulatedFi: false, pep: false,
    adverseMedia: false, highRiskJurisdiction: false, complexOwnership: false });
  const a = await api("POST", "/origination/api/applications", {
    counterpartyId: cp.id, counterpartyRef: cp.reference, counterpartyName: cp.legalName, jurisdiction: "IN-RBI",
    segment: "MID_CORPORATE", facilityType: "TERM_LOAN", requestedAmount: 72000000, currency: "INR", tenorMonths: 48,
    purpose: `Projection validation UI ${tag}`, collateralType: "PROPERTY", collateralValue: 108000000, secured: true });
  CPS[a.reference] = cp;
  return a.reference;
}
const CPS = {};

// ---- 1. fixture
const P = await newDeal("P");
await api("POST", `/origination/api/applications/${P}/spread`, { periods: [period("FY2025", fin(800e6), "2025-03-31")] }, "analyst.user");
await api("POST", `/origination/api/applications/${P}/spread/confirm`, undefined, "credit.officer");
await api("POST", `/origination/api/applications/${P}/structure`, { structureType: "SINGLE" });
await api("GET", `/risk/api/risk/${P}/projection`, undefined, "analyst.user");
await api("POST", `/risk/api/risk/${P}/projection/confirm`, undefined, "credit.officer");
const N = await newDeal("N", CPS[P]);
await api("POST", `/origination/api/applications/${N}/structure/copy-from/${P}`, {});
await api("POST", `/origination/api/applications/${N}/spread`, { periods: [period("FY2026", fin(924e6), "2026-03-31")] }, "analyst.user");
await api("POST", `/origination/api/applications/${N}/spread/confirm`, undefined, "credit.officer");
console.log(`  prior ${P}, renewal ${N}`);

const original = await api("GET", `/config/api/masters/${TYPE}/DEFAULT?jurisdiction=IN-RBI`);
const inForce = (r) => r && r.status === "ACTIVE" && (r.payload || {}).active !== false;
const putInForce = async (payload) => {
  const rec = await api("POST", `/config/api/masters/${TYPE}`, { recordKey: "DEFAULT", jurisdiction: null, payload }, "config.admin");
  return api("POST", `/config/api/masters/records/${rec.id}/approve`, undefined, "config.checker");
};

const EXE = PW_NAME === "playwright-core" ? chromePath() : undefined;
const browser = await pw.chromium.launch(EXE ? { executablePath: EXE, headless: true, args: ["--no-sandbox"] } : {});
const shot = async (page, name, sel) => {
  try { const el = sel ? page.locator(sel).first() : page; await el.screenshot({ path: `${OUT}/${name}.png`, timeout: 10000 }); }
  catch (e) { console.log(`  NOTE  screenshot ${name} not taken (${String(e?.message ?? e).split("\n")[0]})`); }
};
const CARD = ".card:has-text('Projection validation (renewals)')";
const norm = (t) => String(t ?? "").replace(/\s+/g, " ").trim();
/** The card's KeyValue rows as {label: value text}: a label's own value, never the label standing in for it. */
const kvOf = (page) => page.locator(CARD).first().locator(".kv").first().evaluate((kv) => Object.fromEntries(
  [...kv.querySelectorAll(":scope > .k")].map((k) => [k.textContent.replace(/\s+/g, " ").trim(),
    (k.nextElementSibling?.textContent ?? "").replace(/\s+/g, " ").trim()])));
/** "version <n>" as a whole number (version 1 is not version 10). */
const versionRe = (n) => new RegExp(`version ${n}(?!\\d)`);
/** Requests that are not the page writing anything: the sign-in / session acts and the person's own preference. */
const NOT_A_WRITE = [
  { re: /\/auth\/(login|token|logout|step-up)$/, why: "sign-in / session" },
  { re: /\/config\/api\/preferences\/me$/, why: "the person's own preference" },
];
const openCard = async () => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 } });
  const page = await context.newPage();
  await login(page, "analyst.user");
  await page.goto(`${BASE}/#/projections/${N}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(CARD, { timeout: 30000 });
  await page.waitForFunction((sel) => {
    const el = document.querySelector(".content") && [...document.querySelectorAll(".card")].find((c) => c.textContent.includes("Projection validation (renewals)"));
    return el && !/Reading the projection validation/.test(el.textContent);
  }, CARD, { timeout: 30000 });
  return { context, page };
};

try {
  // ---- 2. as shipped (or whatever the line is at start): ensure NOT in force first
  if (inForce(await api("GET", `/config/api/masters/${TYPE}/DEFAULT?jurisdiction=IN-RBI`))) {
    const hist = await api("GET", `/config/api/masters/${TYPE}/DEFAULT/history`);
    await putInForce(hist.reduce((a, b) => (a.version < b.version ? a : b)).payload);
  }
  {
    const { context, page } = await openCard();
    const card = await page.locator(CARD).first().innerText();
    const api0 = await api("GET", `/risk/api/risk/${N}/projection-validation`);
    ok("not in force: the read is NOT_EVALUATED and its reason names the master",
      api0.status === "NOT_EVALUATED" && String(api0.reason ?? "").includes(TYPE), `${api0.status} ${api0.reason}`);
    const noticeLoc = page.locator(`${CARD} .notice .notice-body`);
    const notice = (await noticeLoc.count()) ? norm(await noticeLoc.first().textContent()) : null;
    ok("the card shows NOT EVALUATED, and its notice is the read's own reason (naming the master)",
      /NOT EVALUATED/.test(card) && notice !== null && notice === norm(api0.reason) && notice.includes(TYPE),
      `notice: ${notice} | read: ${api0.reason}`);
    ok("the DETERMINISTIC · READ-ONLY badge, and no AI badge on the card", /DETERMINISTIC · READ-ONLY/.test(card)
      && !/AI · |AI-DRAFTED|AI ADVISORY/.test(card), card.slice(0, 300));
    ok("no line table while nothing is evaluated", (await page.locator(`${CARD} table`).count()) === 0);
    ok("one PageHeader on the screen", (await page.locator(".page-header").count()) === 1);
    await shot(page, "01-not-in-force", CARD);
    await context.close();
  }

  // ---- 3. a probe version in force
  await putInForce({
    lines: [{ line: "REVENUE", projectionKey: "REVENUE", spreadLine: "REVENUE", lineClass: "REV" },
            { line: "CFO", projectionKey: "CFO", spreadLine: "NO_SUCH_LINE", lineClass: "REV" }],
    tolerancePct: { REV: 0.1 }, minimumPeriods: 1, scale: 4,
    basis: "PRIOR_CONFIRMED_PROJECTION_VS_SPREAD_OF_RECORD", illustrative: false, active: true });
  {
    const { context, page } = await openCard();
    // Every request the page sends from here on (sign-in is already done): the card's read, and any write at all.
    const reads = [], writes = [], excepted = [];
    context.on("request", (r) => {
      const m = r.method(), u = r.url();
      let path; try { path = new URL(u).pathname; } catch { path = u; }
      if (path.endsWith(`/risk/api/risk/${N}/projection-validation`)) reads.push(m);
      if (m === "GET" || m === "HEAD" || m === "OPTIONS") return;
      const named = NOT_A_WRITE.find((x) => x.re.test(path));
      (named ? excepted : writes).push(`${m} ${path}${named ? ` (${named.why})` : ""}`);
    });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector(`${CARD} tbody tr`, { timeout: 30000 });
    // Let anything the card or the screen sends on mount reach the recorder before it is read.
    await page.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {});
    const card = await page.locator(CARD).first().innerText();
    const api_ = await api("GET", `/risk/api/risk/${N}/projection-validation`);
    ok("in force: the card shows EVALUATED (as the read says)", api_.status === "EVALUATED" && /\bEVALUATED\b/.test(card)
      && !/NOT EVALUATED/.test(card), `${api_.status} ${card.slice(0, 300)}`);
    const rows = await page.locator(`${CARD} tbody tr`).count();
    ok("one table row per line and year the read states", rows === api_.lines.length, `${rows} vs ${api_.lines.length}`);
    ok("REVENUE 2026 is WITHIN TOLERANCE on screen", /REVENUE[\s\S]*2026[\s\S]*WITHIN TOLERANCE/.test(card), card.slice(0, 800));
    ok("a figure the read does not state reads Not stated (CFO's spread line is not on the spread)",
      api_.lines.some((l) => l.line === "CFO" && l.actual === null) && /Not stated/.test(card), card.slice(0, 800));
    const kv = await kvOf(page);
    const pb = api_.basis?.projection ?? {}, ab = api_.basis?.actual ?? {};
    ok("the policy row is the record the read ran under (DEFAULT v<n>)",
      api_.policy?.version != null && new RegExp(`DEFAULT v${api_.policy.version}(?!\\d)`).test(kv["Policy"] ?? ""),
      `${kv["Policy"]} | read v${api_.policy?.version}`);
    ok("the prior projection row is the read's projection reference and version number",
      pb.versionNo != null && pb.reference === P && (kv["Prior projection"] ?? "").includes(pb.reference)
      && versionRe(pb.versionNo).test(kv["Prior projection"] ?? ""),
      `${kv["Prior projection"]} | read ${pb.reference} v${pb.versionNo}`);
    ok("the spread of record row is the read's spread reference and version number (not Not stated)",
      ab.spreadVersionNo != null && ab.reference === N && (kv["Spread of record"] ?? "").includes(ab.reference)
      && versionRe(ab.spreadVersionNo).test(kv["Spread of record"] ?? ""),
      `${kv["Spread of record"]} | read ${ab.reference} v${ab.spreadVersionNo}`);
    ok("the currency row is the read's currency", api_.currency != null && kv["Currency"] === api_.currency,
      `${kv["Currency"]} | read ${api_.currency}`);
    const sub = norm(await page.locator(`${CARD} .sub`).first().textContent());
    ok("the sub calls Projected, Actual and Variance amounts in the currency shown, and only Variance ÷ |projected| and Tolerance fractions",
      sub.includes("Projected, Actual and Variance are amounts in the currency shown")
      && sub.includes("Variance ÷ |projected| and Tolerance are fractions of the projected figure")
      && !/Variance and tolerance are fractions/i.test(sub), sub);
    ok("no raw JSON on the card", !/[{[]\s*"[\w]+"\s*:/.test(card), card.slice(0, 300));
    ok("the card reads the projection validation with a GET, and only a GET",
      reads.length >= 1 && reads.every((m) => m === "GET"), reads.join(","));
    ok(`the page sends no non-GET request while the card loads (it writes nothing; the API suite counts the audit trail)${excepted.length ? `; excepted: ${excepted.join(", ")}` : ""}`,
      writes.length === 0, writes.join(", "));
    await shot(page, "02-evaluated", CARD);
    await context.close();
  }
} finally {
  const cur = await api("GET", `/config/api/masters/${TYPE}/DEFAULT?jurisdiction=IN-RBI`).catch(() => null);
  if (cur && JSON.stringify(cur.payload) !== JSON.stringify(original.payload)) await putInForce(original.payload);
  console.log("  (policy line restored to its payload at start)");
  await browser.close();
}
const failed = results.filter(([, c]) => !c).length;
console.log(`\n== projection_validation_ui: ${results.length - failed} passed, ${failed} failed ==`);
process.exit(failed ? 1 : 0);
