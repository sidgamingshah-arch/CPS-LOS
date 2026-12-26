#!/usr/bin/env node
/**
 * The Dashboard Designer in the browser (U5 lane e).
 *
 *   A. STACK-FREE (a private Vite on an OS-assigned port, a fake gateway; stackfree_common.mjs, harness-dashboard):
 *      a shared dashboard of a KPI, a BAR holding a null bar, a PER_ROW TABLE and a NOT_STATED widget, read in scope
 *      OWN_BOOK, and a HELD dashboard. One page header; no raw JSON; the null bar reads "Not stated" with no bar and
 *      never a 0; each bar's width is value / max of the stated values; the currency is stated with every money
 *      figure; the NOT_STATED card shows its reason; the HELD dashboard is one refusal and no widget card; the TABLE
 *      offers CSV / Excel / Print; widgets of one stored row share one .grid in column order; the page source has no
 *      inline style. A second dashboard: a COUNT filtered on the currency states no currency, a PER_ROW table bound
 *      to a field named "ccy" (its declared currencyField) states each row's currency, a STATED null KPI is Not
 *      stated with no digit (the currency comes only from a declared field, never a key name).
 *   B. STACK (only with --stack: Vite at E2E_BASE_URL, default :5173, and the gateway at :8080): as credit.ops, the
 *      browser tab names the screen; build a KPI and a BAR on PIPELINE, preview them, save to my dashboards, reload:
 *      the dashboard is still there; Propose as shared lands a PENDING record; once a different person approves it,
 *      rm.user opens it: the scope reads "your own book" (OWN_BOOK) and the other RM's deal is in no widget.
 *      Finally the personal dashboard is deleted and the shared record retired (both checked), so a long-lived stack
 *      never fills the owner's cap of 20 or every reader's list.
 *
 *   node e2e/dashboard_designer_ui.mjs [--stack]
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { startVite, launchBrowser, fakeGateway, reporter, until } from "./stackfree_common.mjs";
import { inlineStyleCount } from "../scripts/ui-contract-lint.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const R = reporter("dashboard designer (U5 lane e)");
const STACK = process.argv.includes("--stack");

const col = (key, label, role) => ({ key, label, role });
const result = (columns, rows, currencies = {}, extra = {}) => ({
  datasetKey: "PIPELINE", columns, rows, totals: {}, scannedRows: rows.length, returnedRows: rows.length,
  currencies, warnings: [], scope: "OWN_BOOK", sources: ["origination-service GET /api/applications"], ...extra,
});
const pos = (row, c) => ({ row, col: c, width: 4, height: 1 });
const W = {
  kpi: { id: "kpi", kind: "KPI", title: "Pipeline INR", dataset: "PIPELINE", measures: [{ field: "requestedAmount", agg: "SUM", as: "amount" }],
    filters: [{ field: "currency", op: "EQ", value: "INR" }], position: pos(0, 0) },
  bar: { id: "bar", kind: "BAR", title: "By status", dataset: "PIPELINE", dimensions: ["status"],
    measures: [{ field: "requestedAmount", agg: "SUM", as: "amount" }], filters: [{ field: "currency", op: "EQ", value: "INR" }], position: pos(0, 4) },
  tab: { id: "tab", kind: "TABLE", title: "By currency", dataset: "PIPELINE", dimensions: ["currency"],
    measures: [{ field: "requestedAmount", agg: "SUM", as: "amount" }], filters: [], position: pos(1, 6) },
  ns: { id: "ns", kind: "KPI", title: "Tasks", dataset: "TASKS_SLA", measures: [{ field: "*", agg: "COUNT", as: "n" }], filters: [], position: pos(1, 0) },
};
// A second fixture dashboard (so sf-dash's grid and wait counts stay as they are): the currency comes only from a
// field's DECLARED currencyField, never from a key name.
const W2 = {
  cnt: { id: "cnt", kind: "KPI", title: "Deals in INR", dataset: "PIPELINE", measures: [{ field: "*", agg: "COUNT", as: "n" }],
    filters: [{ field: "currency", op: "EQ", value: "INR" }], position: pos(0, 0) },
  ccy: { id: "ccy", kind: "TABLE", title: "Ledger by ccy", dataset: "LEDGER", dimensions: ["ccy"],
    measures: [{ field: "amount", agg: "SUM", as: "total" }], filters: [], position: pos(0, 4) },
  kpinull: { id: "kpinull", kind: "KPI", title: "Nothing stated", dataset: "PIPELINE", measures: [{ field: "requestedAmount", agg: "SUM", as: "amount" }],
    filters: [{ field: "currency", op: "EQ", value: "INR" }], position: pos(0, 8) },
};
const RUNS2 = {
  // Batch 3: an OWN_UNIT answer carrying its unit (with a name, and with only a code) reads "your unit (...)".
  cnt: { widgetId: "cnt", kind: "KPI", state: "STATED", readAs: "a.user", scope: "OWN_UNIT", scopeUnit: "DR1",
    scopeUnitName: "North region", result: result([col("n", "n", "MEASURE")], [[3]], {}, { scope: "OWN_UNIT" }) },
  ccy: { widgetId: "ccy", kind: "TABLE", state: "STATED", readAs: "a.user", scope: "OWN_UNIT", scopeUnit: "DR1",
    result: result([col("ccy", "Ccy", "DIMENSION"), col("total", "Total", "MEASURE")],
      [["AED", 1500000], ["INR", 2500000]], { total: "PER_ROW" }, { datasetKey: "LEDGER", scope: "OWN_UNIT" }) },
  kpinull: { widgetId: "kpinull", kind: "KPI", state: "STATED", readAs: "a.user", scope: "OWN_BOOK",
    result: result([col("amount", "Amount", "MEASURE")], [[null]], { amount: "INR" }) },
};
const NS_REASON = "PIPELINE could not be read: origination-service unreachable";
const HELD_REASON = "DASHBOARD_DEFINITION_INVALID: the shared dashboard 'held-dash' is held, so nothing on it is read: widgets[0].kind must be one of KPI, TABLE, BAR";
const HELD_MINE = "DASHBOARD_DEFINITION_INVALID: your dashboard 'held-mine' no longer runs: widgets[0]: 'requestedAmt' is not a field of PIPELINE";
let widgetCallsOnHeld = 0;
const RUNS = {
  kpi: { widgetId: "kpi", kind: "KPI", state: "STATED", readAs: "a.user", scope: "OWN_BOOK",
    result: result([col("amount", "Amount", "MEASURE")], [[25000000]], { amount: "INR" }) },
  bar: { widgetId: "bar", kind: "BAR", state: "STATED", readAs: "a.user", scope: "OWN_BOOK",
    result: result([col("status", "Status", "DIMENSION"), col("amount", "Amount", "MEASURE")],
      [["APPROVED", 10000000], ["DRAFT", null], ["PRICING", 4000000]], { amount: "INR" }) },
  tab: { widgetId: "tab", kind: "TABLE", state: "STATED", readAs: "a.user", scope: "OWN_BOOK",
    result: result([col("currency", "Currency", "DIMENSION"), col("amount", "Amount", "MEASURE")],
      [["AED", null], ["INR", 25000000]], { amount: "PER_ROW" }) },
  ns: { widgetId: "ns", kind: "KPI", state: "NOT_STATED", readAs: "a.user", scope: "OWN_BOOK", reason: NS_REASON },
};

async function pick(page, label) {
  await page.click(".entity-picker-trigger");
  await page.click(`[role=option]:has-text("${label}")`);
  await until(page, () => !document.querySelector("[role=option]"), undefined, 5000);
}

const vite = STACK ? null : await startVite();
let browser;
try {
  browser = await launchBrowser();

  if (vite) {
    R.section("A. a dashboard read in the reader's scope (stack-free)");
    const context = await browser.newContext({ viewport: { width: 1400, height: 1000 } });
    await fakeGateway(context, (req) => {
      const p = req.path;
      if (p === "/portfolio/api/dashboards") {
        return { json: { readAs: "a.user", scope: "OWN_BOOK",
          personal: [{ key: "held-mine", title: "My stale board", version: 2, state: "HELD", reason: HELD_MINE }], shared: { state: "READ", items: [
          { key: "sf-dash", title: "Book overview", version: 3, state: "ACTIVE" },
          { key: "sf-two", title: "Edge cases", version: 1, state: "ACTIVE" },
          { key: "held-dash", title: "Broken board", version: 1, state: "HELD", reason: HELD_REASON }] } } };
      }
      if (p === "/portfolio/api/reports/datasets") {
        return { json: [{ key: "PIPELINE", label: "Pipeline", scoped: true, aggregations: ["COUNT", "SUM", "AVG", "MIN", "MAX"],
          stringOps: ["EQ", "NE", "IN", "NOT_IN"], numberOps: ["EQ", "NE", "GT", "GTE", "LT", "LTE", "BETWEEN", "IN"],
          fields: [{ name: "status", type: "STRING", dimension: true, measure: false },
            { name: "currency", type: "STRING", dimension: true, measure: false },
            { name: "requestedAmount", type: "NUMBER", dimension: false, measure: true, currencyField: "currency" }] },
          { key: "LEDGER", label: "Ledger", scoped: true, aggregations: ["COUNT", "SUM"], stringOps: ["EQ"], numberOps: ["EQ", "GT"],
            fields: [{ name: "ccy", type: "STRING", dimension: true, measure: false },
              { name: "amount", type: "NUMBER", dimension: false, measure: true, currencyField: "ccy" }] }] };
      }
      if (p === "/portfolio/api/dashboards/personal/held-mine") {
        return { json: { key: "held-mine", version: 2, title: "My stale board", widgets: [W.kpi, W.bar], source: "PERSONAL",
          readAs: "a.user", scope: "OWN_BOOK", state: "HELD", reason: HELD_MINE } };
      }
      if (p.startsWith("/portfolio/api/dashboards/personal/held-mine/widgets/")) widgetCallsOnHeld++;
      if (p === "/portfolio/api/dashboards/shared/sf-dash") {
        return { json: { key: "sf-dash", version: 3, title: "Book overview", widgets: [W.ns, W.tab, W.bar, W.kpi], source: "SHARED", readAs: "a.user", scope: "OWN_BOOK" } };
      }
      if (p === "/portfolio/api/dashboards/shared/sf-two") {
        return { json: { key: "sf-two", version: 1, title: "Edge cases", widgets: [W2.cnt, W2.ccy, W2.kpinull], source: "SHARED", readAs: "a.user", scope: "OWN_BOOK" } };
      }
      const m2 = /^\/portfolio\/api\/dashboards\/shared\/sf-two\/widgets\/([a-z]+)$/.exec(p);
      if (m2 && RUNS2[m2[1]]) return { json: { dashboardKey: "sf-two", dashboardVersion: 1, ...RUNS2[m2[1]] } };
      if (p === "/portfolio/api/dashboards/shared/held-dash") return { status: 409, json: { status: 409, message: HELD_REASON } };
      const m = /^\/portfolio\/api\/dashboards\/shared\/sf-dash\/widgets\/([a-z]+)$/.exec(p);
      if (m && RUNS[m[1]]) {
        return req.query === "?version=3" ? { json: { dashboardKey: "sf-dash", dashboardVersion: 3, ...RUNS[m[1]] } }
          : { status: 409, json: { message: "DASHBOARD_DEFINITION_MOVED" } };
      }
      return undefined;
    });
    const page = await context.newPage();
    await page.goto(`${vite.base}/e2e/stackfree/harness-dashboard.html?actor=a.user&roles=RM`);
    await page.waitForSelector(".entity-picker-trigger");
    await pick(page, "Book overview · shared · v3");
    await until(page, () => document.querySelectorAll("[data-widget] [data-read-as]").length === 4
      && !!document.querySelector("[data-widget=tab] .dt-table"), undefined, 15000);

    R.check("one page header", (await page.locator(".page-header").count()) === 1);
    const text = await page.locator("#root").innerText();
    R.check("no raw JSON on screen", !/[{[]\s*"[A-Za-z]+"\s*:/.test(text) && (await page.locator("pre").count()) === 0);
    // Batch 5: an empty list makes .every() true, so the count is asserted with it (the four widgets of v3).
    const readAs1 = await page.$$eval("[data-read-as]", (els) => els.map((e) => e.textContent ?? ""));
    R.check("the scope is stated in words (OWN_BOOK as \"your own book\") on every widget, all four of them",
      readAs1.length === 4 && readAs1.every((t) => /Read as a\.user · scope your own book$/.test(t)), JSON.stringify(readAs1));
    const listLine = await page.$eval("[data-list-read-as]", (e) => e.textContent ?? "");
    R.check("the list's own line states the scope in words too, never the code", listLine === "Read as a.user · scope your own book", listLine);

    const bars = await page.$$eval("[data-bar-widget=bar] [data-bar-row]", (els) => els.map((e) => ({
      label: e.getAttribute("data-bar-row"), value: e.querySelector("[data-bar-value]")?.textContent?.trim(),
      fill: e.querySelector(".progress-fill")?.style.width ?? null })));
    const draft = bars.find((b) => b.label === "DRAFT");
    R.check("the null bar reads Not stated, draws no bar, and is never a 0",
      draft?.value === "Not stated" && draft?.fill === null && !/^₹?0\b/.test(draft?.value ?? ""), JSON.stringify(bars));
    R.check("each bar's width is value / max of the stated values (100.0 %, 40.0 %)",
      bars.find((b) => b.label === "APPROVED")?.fill === "100%" && bars.find((b) => b.label === "PRICING")?.fill === "40%", JSON.stringify(bars));
    R.check("the bars stay in the result's order", bars.map((b) => b.label).join(",") === "APPROVED,DRAFT,PRICING");
    const bound = await page.$$eval("[data-widget=bar] > .card > .flexbetween .sub, [data-widget=kpi] > .card > .flexbetween .sub", (els) => els.map((e) => e.textContent ?? ""));
    R.check("the bound currency is stated in the head of each bound card", bound.length === 2 && bound.every((t) => t === "PIPELINE · INR"), bound.map((t) => t.slice(0, 60)));
    const kpiText = await page.locator("[data-widget=kpi]").innerText();
    R.check("the KPI's money figure carries its currency (₹2.5 Cr for 25,000,000 INR)", /₹\s?2\.5\s+Cr/.test(kpiText), kpiText);
    const tabText = await page.locator("[data-widget=tab] .dt-table").innerText();
    R.check("the PER_ROW table states INR's figure in INR and AED's null as Not stated", /INR\s+₹\s?2\.5\s+Cr/.test(tabText) && /AED\s+Not stated/.test(tabText), tabText);
    R.check("money is shown only with a currency mark: no bare 25,000,000 or 10,000,000 anywhere", !/\b(25|10),000,000\b/.test(text));
    const nsText = await page.locator("[data-widget=ns]").innerText();
    R.check("the NOT_STATED card shows its reason and no figure", nsText.includes(NS_REASON) && !/\d/.test(nsText.replace(NS_REASON, "").replace(/Read as[^\n]*/, "")), nsText);
    R.check("the TABLE widget offers CSV, Excel and Print / PDF (never minimal)",
      (await page.locator("[data-widget=tab] button:has-text('Export CSV')").count()) === 1
      && (await page.locator("[data-widget=tab] button[data-export=xlsx]").count()) === 1
      && (await page.locator("[data-widget=tab] button[data-export=print]").count()) === 1);
    const grid = await page.$$eval("[data-dashboard-row]", (rows) => rows.map((r) => ({
      cls: r.className, ids: Array.from(r.querySelectorAll(":scope > [data-widget]")).map((w) => w.getAttribute("data-widget")) })));
    R.check("widgets of one stored row share one .grid row, in column order (row 0: kpi, bar; row 1: ns, tab)",
      grid.length === 2 && grid[0].ids.join(",") === "kpi,bar" && grid[1].ids.join(",") === "ns,tab"
      && grid.every((g) => /\bgrid\b/.test(g.cls) && /\bcols-2\b/.test(g.cls)), JSON.stringify(grid));
    const src = fs.readFileSync(path.join(HERE, "..", "src", "pages", "DashboardDesigner.tsx"), "utf8");
    R.check("DashboardDesigner.tsx carries no inline style", inlineStyleCount(src, true) === 0, inlineStyleCount(src, true));

    await pick(page, "Broken board · shared · v1");
    await until(page, () => document.querySelectorAll("[data-widget]").length === 0 && document.body.innerText.includes("DASHBOARD_DEFINITION_INVALID"), undefined, 10000);
    const refusals = await page.locator("#root").getByText("DASHBOARD_DEFINITION_INVALID", { exact: false }).count();
    R.check("the HELD dashboard is exactly one refusal and no widget card",
      refusals === 1 && (await page.locator("[data-widget]").count()) === 0, refusals);

    await pick(page, "My stale board · mine · v2");
    await until(page, (r) => document.body.innerText.includes(r), HELD_MINE, 10000);
    R.check("a HELD personal dashboard is exactly one refusal with the server's reason, no widget card, no widget run",
      (await page.locator("#root").getByText(HELD_MINE, { exact: false }).count()) === 1
      && (await page.locator("[data-widget]").count()) === 0 && widgetCallsOnHeld === 0, widgetCallsOnHeld);

    R.section("A1b. a currency only where a field declares it");
    await pick(page, "Edge cases · shared · v1");
    await until(page, () => document.querySelectorAll("[data-widget] [data-read-as]").length === 3
      && !!document.querySelector("[data-widget=ccy] .dt-table"), undefined, 15000);
    const cntSub = await page.$eval("[data-widget=cnt] > .card > .flexbetween .sub", (e) => e.textContent ?? "");
    R.check("a COUNT widget filtered currency EQ INR states no currency: its head reads PIPELINE, never PIPELINE · INR", cntSub === "PIPELINE", cntSub);
    const ccyText = await page.locator("[data-widget=ccy] .dt-table").innerText();
    R.check("a PER_ROW table bound to a field named ccy (declared currencyField) states each row in its currency, no bare figure",
      /INR\s+₹\s?25\s+L/.test(ccyText) && /AED/.test(ccyText.split("\n").find((l) => l.startsWith("AED"))?.slice(3) ?? "")
      && !/\b(1,500,000|2,500,000)\b/.test(ccyText), ccyText);
    const readAs2 = Object.fromEntries(await page.$$eval("[data-widget]", (els) => els.map((e) =>
      [e.getAttribute("data-widget"), e.querySelector("[data-read-as]")?.textContent ?? ""])));
    R.check("an OWN_UNIT answer names its unit: the name when it states one, else the code; OWN_BOOK stays your own book",
      readAs2.cnt === "Read as a.user · scope your unit (North region)" && readAs2.ccy === "Read as a.user · scope your unit (DR1)"
      && readAs2.kpinull === "Read as a.user · scope your own book", JSON.stringify(readAs2));
    const nullText = await page.locator("[data-widget=kpinull]").innerText();
    R.check("a STATED KPI with a null measure reads Not stated and holds no digit (never ₹0)",
      /Not stated/.test(nullText) && !/\d/.test(nullText.replace(/Read as[^\n]*/, "")), nullText);

    R.section("A2. the Design tab sends only what was typed");
    await page.click("[role=tab]:has-text('Design')");
    await until(page, () => document.querySelectorAll("select[aria-label=Dataset] option[value=PIPELINE]").length === 1, undefined, 10000);
    await page.selectOption("select[aria-label=Dataset]", "PIPELINE");
    await page.click("button:has-text('Add filter')");
    await page.selectOption("select[aria-label='Filter 1 field']", "requestedAmount");
    await page.selectOption("select[aria-label='Filter 1 operator']", "GT");
    R.check("a number filter with no value blocks Preview, naming it (never sent as GT 0)",
      await page.locator("button:has-text('Preview')").isDisabled()
      && (await page.locator("text=filter 1 has no value").count()) >= 1);
    await page.fill("input[aria-label='Filter 1 value']", "abc");
    R.check("a text value on a number field blocks Preview, naming it (never sent as null)",
      await page.locator("button:has-text('Preview')").isDisabled()
      && (await page.locator("text=on requestedAmount needs a number").count()) >= 1);
    await page.fill("input[aria-label='Filter 1 value']", "1000");
    R.check("a number value unblocks Preview", !(await page.locator("button:has-text('Preview')").isDisabled()));
    await context.close();
  }

  if (STACK) {
    R.section("B. design, save, propose, read as an RM (live stack)");
    const { BASE, login, gw, shellScreen } = await import("./e2e_common.mjs");
    const suf = String(Date.now()).slice(-8);
    const must = (r, what) => { if (r.status !== 200) throw new Error(`${what}: ${r.status} ${JSON.stringify(r.data).slice(0, 300)}`); return r.data; };
    const other = `dash.ui.rm.${suf}`;
    const role = must(await gw("POST", "/config/api/masters/ACTOR_ROLE", { recordKey: other, jurisdiction: null,
      payload: { displayName: "Another RM", roles: ["RM"] } }, "config.admin"), "seed RM");
    must(await gw("POST", `/config/api/masters/records/${role.id}/approve`, undefined, "config.checker"), "approve RM");
    for (const s of ["counterparty", "origination", "portfolio", "decision"]) await gw("POST", `/${s}/api/governance/rbac/cache/invalidate`, undefined, "config.admin");
    const mkCp = async (tag, rm) => must(await gw("POST", "/counterparty/api/counterparties", {
      legalName: `DashUi${tag} ${suf} Ltd`, legalForm: "PRIVATE_LTD", registrationNo: `DU${tag}${suf}`, jurisdiction: "IN-RBI",
      segment: "MID_CORPORATE", sector: "STEEL", country: "IN", listedEntity: false, regulatedFi: false, pep: false, adverseMedia: false,
      highRiskJurisdiction: false, complexOwnership: false, rmId: rm }, "rm.user"), `cp ${tag}`);
    const mkApp = async (cp, amount, rm) => must(await gw("POST", "/origination/api/applications", {
      counterpartyId: cp.id, counterpartyRef: cp.reference, counterpartyName: cp.legalName, jurisdiction: "IN-RBI", segment: "MID_CORPORATE",
      facilityType: "TERM_LOAN", requestedAmount: amount, currency: "INR", tenorMonths: 36, purpose: "Capex", collateralType: "PROPERTY",
      collateralValue: amount * 0.8, secured: true }, rm), "application").reference;
    const mine = await mkApp(await mkCp("A", "rm.user"), 6000000, "rm.user");
    const theirs = await mkApp(await mkCp("B", other), 9000000, other);

    const context = await browser.newContext({ viewport: { width: 1460, height: 1000 } });
    const page = await context.newPage();
    await login(page, "credit.ops", { nav: "modules" });
    await page.goto(`${BASE}/?nav=modules#/dashboarddesigner`);
    await page.waitForSelector(".page-header", { timeout: 30000 });
    await until(page, () => document.title === "Dashboard Designer · Helix", undefined, 15000).catch(() => {});
    R.check("the browser tab names the screen", (await page.evaluate(() => document.title)) === "Dashboard Designer · Helix" && (await shellScreen(page)) === "Dashboard Designer");
    R.check("one page header", (await page.locator(".content .page-header").count()) === 1);

    const key = `ui-dash-${suf}`;
    let proposed = null;
    try {
    await page.click("[role=tab]:has-text('Design')");
    await page.fill("input[aria-label='Dashboard key']", key);
    await page.fill("input[aria-label='Dashboard title']", `UI dashboard ${suf}`);
    await until(page, () => document.querySelectorAll("select[aria-label=Dataset] option").length > 2, undefined, 15000);
    const build = async (kind, title, dim) => {
      await page.fill("input[aria-label='Widget title']", title);
      await page.selectOption("select[aria-label='Widget kind']", kind);
      await page.selectOption("select[aria-label=Dataset]", "PIPELINE");
      if (dim) await page.selectOption("select[aria-label='Add a dimension']", dim);
      await page.selectOption("select[aria-label='Measure 1 field']", "requestedAmount");
      await page.selectOption("select[aria-label='Measure 1 aggregation']", "SUM");
      await page.fill("input[aria-label='Measure 1 column name']", "amount");
      await page.fill("input[aria-label=Currency]", "INR");
      await page.click("button:has-text('Add filter')");
      await page.selectOption("select[aria-label='Filter 1 field']", "applicationReference");
      await page.selectOption("select[aria-label='Filter 1 operator']", "IN");
      await page.fill("input[aria-label='Filter 1 value']", `${mine}, ${theirs}`);
      await page.click("button:has-text('Preview')");
      await page.waitForSelector(`[data-widget] [data-read-as]`, { timeout: 20000 });
    };
    await build("KPI", "Pipeline INR");
    const kpiPrev = await page.locator("[data-widget]").last().innerText();
    R.check("the KPI preview is read as credit.ops, bank-wide, ₹1.5 Cr (6,000,000 + 9,000,000)",
      /Read as credit\.ops · scope bank-wide/.test(kpiPrev) && /₹\s?1\.5\s+Cr/.test(kpiPrev), kpiPrev);
    await page.click("button:has-text('Add widget')");
    await page.fill("input[aria-label='Widget id']", "by-status");
    await page.fill("input[aria-label='Grid row']", "0");
    await page.fill("input[aria-label='Grid column']", "4");
    await build("BAR", "By status", "status");
    R.check("the BAR preview draws bars", (await page.locator("[data-bar-widget] .progress-fill").count()) >= 1);

    await page.click("button:has-text('Save to my dashboards')");
    // The save answered: the Design tab now edits YOUR dashboard at version 1 (and offers Delete).
    await page.waitForSelector("text=Editing your dashboard at version 1", { timeout: 20000 });
    R.check("Save to my dashboards stored version 1 (the page now edits it)", (await page.locator("button:has-text('Delete')").count()) === 1);
    await page.reload();
    await page.waitForSelector(".entity-picker-trigger", { timeout: 30000 });
    await page.click(".entity-picker-trigger");
    R.check("after a reload the saved dashboard is still listed under mine",
      (await page.locator(`[role=option]:has-text("UI dashboard ${suf} · mine · v1")`).count()) === 1);
    await page.click(`[role=option]:has-text("UI dashboard ${suf} · mine · v1")`);
    await page.waitForSelector("[data-widget] [data-read-as]", { timeout: 20000 });
    R.check("it renders two widgets read as credit.ops", (await page.locator("[data-widget] [data-read-as]").count()) === 2);

    await page.click("button:has-text('Edit in Design')");
    await page.click("button:has-text('Check for sharing')");
    await page.waitForSelector("button:has-text('Propose as shared'):not([disabled])", { timeout: 20000 });
    await page.click("button:has-text('Propose as shared')");
    const ok = page.locator(".dialog button:has-text('Confirm'), [role=dialog] button:has-text('Propose as shared'), [role=dialog] button:has-text('Confirm')");
    if (await ok.count()) await ok.first().click();
    await page.waitForSelector(`text=Submitted ${key} for approval`, { timeout: 20000 });
    const pend = await gw("GET", "/config/api/masters/queue/pending", undefined, "config.admin");
    const rec = (pend.data ?? []).find((r) => r.masterType === "DASHBOARD_DEFINITION" && r.recordKey === key);
    R.check("Propose as shared lands a PENDING DASHBOARD_DEFINITION record, made by credit.ops", !!rec && rec.maker === "credit.ops", JSON.stringify(rec ?? null).slice(0, 200));
    if (rec) must(await gw("POST", `/config/api/masters/records/${rec.id}/approve`, undefined, "portfolio.manager"), "approve the dashboard");
    proposed = rec;

    const rmCtx = await browser.newContext({ viewport: { width: 1460, height: 1000 } });
    const rp = await rmCtx.newPage();
    await login(rp, "rm.user", { nav: "modules" });
    await rp.goto(`${BASE}/?nav=modules#/dashboarddesigner`);
    await rp.waitForSelector(".entity-picker-trigger", { timeout: 30000 });
    await rp.click(".entity-picker-trigger");
    await rp.click(`[role=option]:has-text("UI dashboard ${suf} · shared")`);
    await rp.waitForSelector("[data-widget] [data-read-as]", { timeout: 20000 });
    await until(rp, () => document.querySelectorAll("[data-widget] [data-read-as]").length === 2, undefined, 20000);
    const rmText = await rp.locator(".content").innerText();
    const rmReadAs = await rp.$$eval("[data-read-as]", (els) => els.map((e) => e.textContent ?? ""));
    R.check("as rm.user the scope reads your own book (OWN_BOOK) on every widget, both of them",
      rmReadAs.length === 2 && rmReadAs.every((t) => /scope your own book$/.test(t)), JSON.stringify(rmReadAs));
    R.check("rm.user's KPI is ₹60 L (their 6,000,000 alone): the other RM's 9,000,000 is in no widget",
      /₹\s?60\s+L/.test(rmText) && !/₹\s?1\.5\s+Cr/.test(rmText) && !/₹\s?90\s+L/.test(rmText), rmText.slice(-600));
    await rmCtx.close();
    } finally {
      // Leave the stack as it was found (the per-owner cap is 20, and shared ACTIVE records reach every reader's list):
      // delete the personal dashboard and retire the shared record, checking every answer.
      const del = await gw("DELETE", `/portfolio/api/dashboards/personal/${key}?version=1`, undefined, "credit.ops");
      R.check("cleanup: the personal dashboard is deleted (200)", del.status === 200, `${del.status} ${JSON.stringify(del.data).slice(0, 200)}`);
      if (proposed) {
        const ret = must(await gw("POST", "/config/api/masters/DASHBOARD_DEFINITION", { recordKey: key, jurisdiction: null,
          payload: { ...proposed.payload, active: false } }, "credit.ops"), "retire the shared dashboard");
        must(await gw("POST", `/config/api/masters/records/${ret.id}/approve`, undefined, "portfolio.manager"), "approve the retirement");
      }
      const mineL = must(await gw("GET", "/portfolio/api/dashboards/personal", undefined, "credit.ops"), "list mine");
      const all = must(await gw("GET", "/portfolio/api/dashboards", undefined, "credit.ops"), "list all");
      R.check("cleanup: neither the personal nor the shared list shows the suite's dashboard any more",
        !(mineL ?? []).some((i) => i.key === key) && !(all?.shared?.items ?? []).some((i) => i.key === key),
        JSON.stringify({ mine: (mineL ?? []).map((i) => i.key), shared: (all?.shared?.items ?? []).filter((i) => i.key === key) }));
    }
    await context.close();
  }
} catch (e) {
  R.check("the suite ran to completion", false, e?.stack ?? String(e));
} finally {
  await browser?.close();
  await vite?.close();
}
process.exit(R.done(STACK ? 11 : 22) ? 0 : 1);
