#!/usr/bin/env node
/**
 * Theme M exports in the browser (BDB w2 lane c).
 *
 *   A. STACK-FREE (a private Vite on an OS-assigned port, a fake gateway; stackfree_common.mjs): the DataTable harness
 *      (term() header "Customer", a PAN column under PII_MASKING_POLICY). "Export Excel" downloads a real .xlsx — a
 *      valid ZIP, the visible exportable columns under the bank's names, every row, the PAN masked exactly as on screen,
 *      a number a numeric cell, no formula, no macro part — and "Print / PDF" opens a page whose FIRST head element is
 *      the nonce Content-Security-Policy, with one nonce'd script, the values escaped and masked. The print tab is
 *      opened with NO opener: it holds no window.opener and no copy of the opener tab's sessionStorage (the bearer,
 *      session.ts TOKEN_KEY — SEC-05: a new tab signs in by itself).
 *   B. STACK (only with --stack: Vite at E2E_BASE_URL, default :5173, and the gateway at :8080): the Asset Quality
 *      Dashboard (portfoliodashboard) as portfolio.manager — the screen is named apart from the Overview's Portfolio
 *      Dashboard, renders its basis, the Excel workbook carries one sheet per section plus notes stating the currency
 *      basis, its DPD sheet matches the dashboard API, and Print / PDF carries the CSP and no copy of the signed-in
 *      session; a DataTable on the dashboard exports too.
 *
 *   node e2e/reporting_exports.mjs [--stack]
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { startVite, launchBrowser, fakeGateway, reporter, until } from "./stackfree_common.mjs";

/** session.ts TOKEN_KEY: the tab's bearer, which a print tab must never start with. */
const TOKEN_KEY = "helix.token";

const R = reporter("reporting exports (Theme M)");
const STACK = process.argv.includes("--stack");
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "helix-xlsx-"));

/** The parts of a downloaded .xlsx, read by Python's zipfile (a second, independent ZIP reader). */
function readXlsx(file) {
  const out = execFileSync("python3", ["-I", "-c", `
import json, sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
bad = z.testzip()
print(json.dumps({"bad": bad, "parts": {n: z.read(n).decode("utf-8") for n in z.namelist()}}))`, file], { encoding: "utf8" });
  return JSON.parse(out);
}
/** Every cell of a sheet in row order: [{ref, type, text}]. */
function cells(xml) {
  const out = [];
  const re = /<c r="([A-Z]+)(\d+)"([^>]*?)(?:\/>|>(.*?)<\/c>)/g;
  let m;
  while ((m = re.exec(xml))) {
    const attrs = m[3] ?? "", inner = m[4] ?? "";
    const t = /t="([^"]+)"/.exec(attrs)?.[1] ?? (inner.includes("<v>") ? "n" : "empty");
    const text = (/<t[^>]*>([\s\S]*?)<\/t>/.exec(inner)?.[1] ?? /<v>([\s\S]*?)<\/v>/.exec(inner)?.[1] ?? "")
      .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&amp;/g, "&");
    out.push({ col: m[1], row: Number(m[2]), type: t, text, formula: /<f[ >]/.test(inner) });
  }
  return out;
}
const rowsOf = (xml) => {
  const by = new Map();
  for (const c of cells(xml)) by.set(c.row, [...(by.get(c.row) ?? []), c]);
  return [...by.keys()].sort((a, b) => a - b).map((k) => by.get(k));
};
const cspFirst = (html) => {
  const head = html.slice(html.indexOf("<head>") + 6).trimStart();
  return /^<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'nonce-[0-9a-f]{32}'; base-uri 'none'; form-action 'none'"\/?>/.test(head);
};

async function download(page, selector, name) {
  const [dl] = await Promise.all([page.waitForEvent("download"), page.click(selector)]);
  const file = path.join(TMP, name);
  await dl.saveAs(file);
  return { file, suggested: dl.suggestedFilename() };
}
/**
 * The print page's HTML: the new tab the blob URL opens (read before the opener revokes it), and what that tab
 * inherited from the app's tab — its opener handle and the bearer in its sessionStorage (both must be absent).
 */
async function printPage(context, page, selector) {
  const [tab] = await Promise.all([context.waitForEvent("page"), page.click(selector)]);
  await tab.waitForLoadState("domcontentloaded");
  const html = await tab.content();
  const url = tab.url();
  const inherited = await tab.evaluate((k) => ({ opener: window.opener != null, token: sessionStorage.getItem(k) }), TOKEN_KEY);
  await tab.close();
  return { html, url, inherited };
}

const vite = STACK ? null : await startVite();
let browser;
try {
  browser = await launchBrowser();

  if (vite) {
    R.section("A. DataTable exports (stack-free harness)");
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, acceptDownloads: true });
    await context.addInitScript(() => { window.print = () => { window.__printed = (window.__printed ?? 0) + 1; }; });
    await fakeGateway(context, (req) => {
      if (req.path === "/config/api/masters/PII_MASKING_POLICY/DEFAULT") {
        return { json: { payload: { identifiers: [{ kind: "PAN", label: "Permanent Account Number", fields: ["pan"], keepLast: 2 }], unmaskedRoles: ["COMPLIANCE"] } } };
      }
      return { json: [] };
    });
    const page = await context.newPage();
    await page.goto(`${vite.base}/e2e/stackfree/harness.html?s=table&actor=a.user&roles=RM`);
    await page.waitForSelector(".dt-table");
    await until(page, () => document.querySelector("[data-pii-masked]")?.textContent?.length === 10);
    const screenPans = await page.$$eval("[data-pii-masked=PAN]", (els) => els.map((e) => e.textContent));
    R.check("the toolbar offers Export CSV, Export Excel and Print / PDF",
      (await page.locator("button:has-text('Export CSV')").count()) === 1 && (await page.locator("button[data-export=xlsx]").count()) === 1
      && (await page.locator("button[data-export=print]").count()) === 1);

    const x = await download(page, "button[data-export=xlsx]", "table.xlsx");
    R.check("Excel: the file is named after the table, .xlsx", /^harness-table-\d{8}\.xlsx$/.test(x.suggested), x.suggested);
    const wb = readXlsx(x.file);
    R.check("Excel: a valid ZIP (every CRC checks)", wb.bad === null, wb.bad);
    const parts = Object.keys(wb.parts);
    R.check("Excel: no macro part, no external link, no formula", !parts.some((p) => /vba|macro|externalLink|\.bin$/i.test(p))
      && !Object.values(wb.parts).some((t) => /<f[ >]/.test(t)), parts.join(", "));
    const sheet = rowsOf(wb.parts["xl/worksheets/sheet1.xml"]);
    R.check("Excel: the header row in the bank's names, the csv:false column left out",
      sheet[0].map((c) => c.text).join("|") === "Customer|Amount|PAN", sheet[0].map((c) => c.text).join("|"));
    R.check("Excel: every row (23) exported", sheet.length === 24, sheet.length);
    R.check("Excel: the PAN masked exactly as on screen, never the raw value",
      sheet.slice(1).every((r) => /^•{8}\dF$/.test(r[2]?.text ?? "")) && !JSON.stringify(wb.parts).includes("ABCDE")
      && screenPans.every((p) => sheet.some((r) => r[2]?.text === p)), sheet.slice(1, 3).map((r) => r.map((c) => c.text).join("|")).join(" / "));
    R.check("Excel: an amount is a numeric cell, a name an inline string",
      sheet.slice(1).every((r) => r[1]?.type === "n" && r[0]?.type === "inlineStr"), JSON.stringify(sheet[1]));
    R.check("Excel: the notes sheet says masking was applied and who exported",
      /masked as on screen/.test(wb.parts["xl/worksheets/sheet2.xml"] ?? "") && /Exported by a\.user/.test(wb.parts["xl/worksheets/sheet2.xml"] ?? ""));

    // The app tab's bearer: a print tab opened WITH an opener would start with a copy of this sessionStorage.
    await page.evaluate((k) => sessionStorage.setItem(k, "harness-bearer-probe"), TOKEN_KEY);
    const p = await printPage(context, page, "button[data-export=print]");
    R.check("Print: the page opens from a blob URL in the app's origin", p.url.startsWith(`blob:${vite.base}`), p.url);
    R.check("Print: the tab opens with no opener and no copy of the app tab's session (no bearer in its sessionStorage)",
      !p.inherited.opener && p.inherited.token === null, JSON.stringify(p.inherited));
    R.check("Print: the FIRST head element is the nonce Content-Security-Policy", cspFirst(p.html), p.html.slice(0, 300));
    R.check("Print: one script only, carrying the nonce; no inline handler",
      (p.html.match(/<script/g) || []).length === 1 && /<script nonce="[0-9a-f]{32}">/.test(p.html) && !/\son(click|load|error)=/i.test(p.html));
    R.check("Print: the headers in the bank's names and the PAN masked", p.html.includes("<th>Customer</th>")
      && screenPans.every((s) => p.html.includes(s)) && !p.html.includes("ABCDE"));
    const toasts = await page.evaluate(() => window.__toasts ?? []);
    R.check("Print: no 'enable pop-ups' refusal when the page did open", !toasts.some((t) => /pop-ups/i.test(t)), toasts.join(" | "));
    await context.close();
  }

  if (STACK) {
    R.section("B. Asset Quality Dashboard (live stack)");
    const { BASE, login, gw, shellScreen } = await import("./e2e_common.mjs");
    const api = await gw("GET", "/portfolio/api/portfolio/dashboard?topN=10", undefined, "portfolio.manager");
    if (api.status !== 200) throw new Error(`dashboard API: ${api.status} ${JSON.stringify(api.data).slice(0, 300)}`);
    const d = api.data;
    const context = await browser.newContext({ viewport: { width: 1460, height: 950 }, acceptDownloads: true });
    await context.addInitScript(() => { window.print = () => {}; });
    const page = await context.newPage();
    await login(page, "portfolio.manager", { nav: "modules" });
    await page.goto(`${BASE}/?nav=modules#/portfoliodashboard`);
    await page.waitForSelector("[data-dashboard=portfolio]", { timeout: 30000 });
    const title = (await page.locator(".content .page-header .page-title").first().innerText()).trim();
    R.check("the screen is named Asset Quality Dashboard (page header and browser tab), apart from the Overview's Portfolio Dashboard",
      title === "Asset Quality Dashboard" && (await shellScreen(page)) === "Asset Quality Dashboard", `${title} · ${await shellScreen(page)}`);
    R.check("the dashboard renders one page header and its currency basis",
      (await page.locator(".content .page-header").count()) === 1
      && (await page.getAttribute("[data-dashboard=portfolio]", "data-basis")) === (d.currencyBasis ?? "LEGACY"));
    R.check("no 0 stands in for a figure the service could not state",
      d.currencyBasis !== "FX_UNAVAILABLE" || !(await page.locator("[data-dashboard=portfolio]").innerText()).includes("₹0"));

    const x = await download(page, ".page-header button[data-export=xlsx]", "dashboard.xlsx");
    const wb = readXlsx(x.file);
    const names = [...(wb.parts["xl/workbook.xml"] ?? "").matchAll(/<sheet name="([^"]+)"/g)].map((m) => m[1]);
    R.check("dashboard Excel: Summary, DPD buckets, Top ECL, Top defaulters and Notes sheets",
      wb.bad === null && names.length === 5 && names[0] === "Summary" && names[1] === "DPD buckets" && names[4] === "Notes", names.join(", "));
    const notes = wb.parts[`xl/worksheets/sheet5.xml`] ?? "";
    R.check("dashboard Excel: the notes state the currency basis", notes.includes(`(${d.currencyBasis})`) || notes.includes("Not stated in one currency"), notes.slice(0, 300));
    const dpd = rowsOf(wb.parts["xl/worksheets/sheet2.xml"]);
    const exported = Object.fromEntries(dpd.slice(1).map((r) => [r[0]?.text, Number(r[2]?.text)]));
    const BUCKET = { CURRENT: "Current (0 DPD)", OVERDUE_STANDARD: "Overdue, standard", SMA_0: "SMA-0", SMA_1: "SMA-1", SMA_2: "SMA-2", SUB_STANDARD: "Sub-standard", DOUBTFUL: "Doubtful", LOSS: "Loss" };
    R.check("dashboard Excel: each DPD bucket's exposure count is the dashboard API's",
      d.dpdBuckets.every((b) => exported[BUCKET[b.bucket]] === b.exposures), JSON.stringify(exported));
    R.check("dashboard Excel: no formula anywhere", !Object.values(wb.parts).some((t) => /<f[ >]/.test(t)));

    const p = await printPage(context, page, ".page-header button[data-export=print]");
    R.check("dashboard Print: the nonce CSP is the first head element, one nonce'd script", cspFirst(p.html)
      && (p.html.match(/<script/g) || []).length === 1, p.html.slice(0, 300));
    R.check("dashboard Print: every section heading present", ["Summary", "DPD buckets", "Top defaulters"].every((h) => p.html.includes(`<h2>${h}</h2>`)));
    R.check("dashboard Print: titled Asset Quality Dashboard; the tab holds no opener and none of the signed-in session",
      p.html.includes("<h1>Asset Quality Dashboard</h1>") && !p.inherited.opener && p.inherited.token === null
      && (await page.evaluate((k) => sessionStorage.getItem(k), TOKEN_KEY)) !== null, JSON.stringify(p.inherited));

    const t = await download(page, "[data-dashboard=portfolio] .card:has-text('DPD buckets') button[data-export=xlsx]", "dpd.xlsx");
    const tw = readXlsx(t.file);
    R.check("a DataTable on the dashboard exports its own rows, the basis in its notes",
      tw.bad === null && rowsOf(tw.parts["xl/worksheets/sheet1.xml"]).length === d.dpdBuckets.length + 1
      && /Money:/.test(tw.parts["xl/worksheets/sheet2.xml"] ?? ""));
    await context.close();
  }
} catch (e) {
  R.check("the suite ran to completion", false, e?.stack ?? String(e));
} finally {
  await browser?.close();
  await vite?.close();
  fs.rmSync(TMP, { recursive: true, force: true });
}
process.exit(R.done(STACK ? 11 : 15) ? 0 : 1);
