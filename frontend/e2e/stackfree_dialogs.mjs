#!/usr/bin/env node
/**
 * ENG-07 — Modal / QuickCreate / the confirm dialog / the command palette on Radix Dialog, and DataTable's sort /
 * filter / pagination on TanStack Table, UNDER the ui.tsx primitives. STACK-FREE: a private Vite dev server on an
 * OS-assigned port (stackfree_common.mjs); nothing reaches a Helix service.
 *
 *   M. Markup (react-dom/server over the real modules, loaded through Vite's SSR loader): the dialog's role,
 *      aria-modal, its name from the visible title, × named Close (absent when not dismissable, disabled when busy);
 *      DataTable headers through term() with aria-sort and a sort button, a PII column masked, provenance badges in
 *      cells, the "PROVENANCE NOT STATED" third state; GateButton's SoD reason printed under a disabled button.
 *   K. Keyboard (Chromium, docs/UI-CONTRACT.md §7.7): focus moves in to the first field (never ×); Tab / Shift-Tab
 *      stay inside; Escape closes when idle and focus returns to the opener; Escape, the scrim and × are ignored while
 *      a confirm is in flight; a popup inside that claims Escape (the DatePicker) closes alone; a nested confirm
 *      closes alone; a non-dismissable dialog ignores Escape and the scrim; QuickCreate keeps its dialog open while
 *      it submits and returns focus to its trigger; the palette focuses its input, Escape closes it.
 *   T. DataTable by keyboard: Enter / Space on a header cycles asc → desc → none (aria-sort, row order, numbers
 *      numerically); the keyword and column filters; paging; CSV in the bank's names and masked;
 *      GateButton blocked = disabled with its reason, allowed = clickable.
 *
 *   node e2e/stackfree_dialogs.mjs     (npm run e2e:stackfree:dialogs)
 */
import { startVite, launchBrowser, fakeGateway, reporter, until } from "./stackfree_common.mjs";

const R = reporter("stack-free dialogs + table suite");
const vite = await startVite();
let browser;

try {
  /* ================================================================== M. markup */
  R.section("M. markup (react-dom/server)");
  {
    // react / react-dom / @tanstack are imported by Node (Vite's SSR loader externalises them for /src too, so the
    // context objects are the same instances on both sides); only the app's own modules go through Vite.
    const { renderToStaticMarkup } = await import("react-dom/server");
    const React = (await import("react")).default;
    const ui = await vite.server.ssrLoadModule("/src/ui.tsx");
    const nom = await vite.server.ssrLoadModule("/src/nomenclature.ts");
    const { QueryClientProvider } = await import("@tanstack/react-query");
    const { queryClient } = await vite.server.ssrLoadModule("/src/query.ts");
    const { AppContext } = await vite.server.ssrLoadModule("/src/app-context.tsx");
    const h = React.createElement;
    const ctx = { actor: "a.user", roles: ["RM"], notify() {}, nav() {}, aiEnabled: {}, view: "x", focusSeq: 0, setDeal() {}, setCounterparty() {},
      setFilter() {}, consumeFocus() {}, refreshAi: async () => {}, recentDeals: [], registerDealBar: () => () => {}, dealBarMounted: false };
    const render = (el) => renderToStaticMarkup(h(QueryClientProvider, { client: queryClient }, h(AppContext.Provider, { value: ctx }, el)));
    nom.setNomenclature([{ payload: { term: "Counterparty", label: "Customer" } }]);

    const m = render(h(ui.Modal, { title: "Record the decision", sub: "Names the authority.", onClose() {}, footer: h(ui.Button, {}, "Confirm") }, h("p", null, "Body")));
    const labelled = /aria-labelledby="([^"]+)"/.exec(m)?.[1];
    const described = /aria-describedby="([^"]+)"/.exec(m)?.[1];
    const idOf = (tag) => new RegExp(`<${tag}[^>]*id="([^"]+)"`).exec(m)?.[1];
    R.check("Modal: a qc-scrim around a qc-modal with role=dialog and aria-modal=true",
      /class="qc-scrim"/.test(m) && /role="dialog"/.test(m) && /aria-modal="true"/.test(m) && /class="qc-modal"/.test(m), m.slice(0, 400));
    // (aria-labelledby / -describedby are wired by Radix on the client only; section K reads them in the browser)
    R.check("Modal: the title is an h3 with an id, the sub a description with an id (Radix Title / Description asChild)",
      !!idOf("h3") && /<div class="sub" id="[^"]+">Names the authority\.<\/div>/.test(m), JSON.stringify({ labelled, described, h3: idOf("h3") }));
    R.check("Modal: × is a button named Close; body and footer slots unchanged",
      /<button class="qc-close" type="button" aria-label="Close">×<\/button>/.test(m) && /class="qc-body"><p>Body<\/p>/.test(m) && /class="qc-foot"/.test(m));
    const mb = render(h(ui.Modal, { title: "Busy", onClose() {}, busy: true }, "x"));
    R.check("Modal busy: data-busy=true and × disabled", /data-busy="true"/.test(mb) && /class="qc-close"[^>]*disabled=""/.test(mb), mb.slice(0, 500));
    const ml = render(h(ui.Modal, { title: "Locked", onClose() {}, dismissable: false }, "x"));
    R.check("Modal not dismissable: no × at all; no aria-describedby without a sub", !/qc-close/.test(ml) && !/aria-describedby/.test(ml));

    const cols = [
      { key: "name", header: "Counterparty" },
      { key: "amount", header: "Amount", align: "right" },
      { key: "pan", header: "PAN" },
      { key: "drafted", header: "Provenance", sortable: false, render: (r) => (r.drafted == null ? h("span", null, "PROVENANCE NOT STATED") : h(ui.ProvenanceBadge, { modelDrafted: r.drafted })) },
    ];
    const rows = [
      { id: 1, name: "Acme Ltd", amount: 1200, pan: "ABCDE1234F", drafted: true },
      { id: 2, name: "Beta Corp", amount: 900, pan: "PQRSX9876Z", drafted: false },
      { id: 3, name: "Gamma", amount: 50, pan: "LMNOP4321Q", drafted: null },
    ];
    const t = render(h(ui.DataTable, { id: "ssr", columns: cols, rows, rowKey: (r) => String(r.id) }));
    R.check("DataTable: headers in the bank's names (term()): \"Customer\", sort button \"Sort by Customer\", aria-sort=none",
      /<th scope="col" aria-sort="none"[^>]*><button class="dt-sort" aria-label="Sort by Customer"><span>Customer<\/span>/.test(t), t.slice(0, 900));
    R.check("DataTable: a column marked not sortable has no sort button and no aria-sort",
      /<th scope="col"[^>]*><span>Provenance<\/span><\/th>/.test(t) && !/Sort by Provenance/.test(t));
    R.check("DataTable: the PAN column is masked (built-in policy until the governed one is read), last four kept",
      /data-pii-masked="PAN">••••••234F</.test(t) && !/ABCDE1234F/.test(t), (/data-pii-masked[^<]*</.exec(t) || [""])[0]);
    R.check("DataTable: provenance badges in cells come from the row's own flag; no flag = PROVENANCE NOT STATED",
      /class="gov-badge ai" data-lane="ai"[^>]*>.*?AI · advisory/.test(t) && /data-lane="det"[^>]*>.*?DETERMINISTIC · advisory/.test(t) && /PROVENANCE NOT STATED/.test(t) && /AI/.test(t), t.slice(t.indexOf("<tbody"), t.indexOf("<tbody") + 900));
    R.check("DataTable: rows in source order before any sort (3 rows, toolbar + footer present)",
      t.indexOf("Acme Ltd") < t.indexOf("Beta Corp") && t.indexOf("Beta Corp") < t.indexOf("Gamma") && /dt-toolbar/.test(t) && /dt-footer/.test(t));
    const ts = render(h(ui.DataTable, { id: "ssr2", columns: cols, rows, rowKey: (r) => String(r.id), initialSort: { key: "amount", dir: "asc" } }));
    R.check("DataTable: initialSort sorts numerically (50 < 900 < 1200) and marks aria-sort=ascending",
      ts.indexOf("Gamma") < ts.indexOf("Beta Corp") && ts.indexOf("Beta Corp") < ts.indexOf("Acme Ltd") && /aria-sort="ascending"[^>]*><button class="dt-sort active" aria-label="Sort by Amount"/.test(ts));
    const ti = render(h(ui.DataTable, { id: "ssr3", columns: cols.slice(0, 2), rows, rowKey: (r) => String(r.id), initialSort: { key: "id", dir: "desc" } }));
    R.check("DataTable: an initialSort key with no column sorts on the raw row field (id desc)",
      ti.indexOf("Gamma") < ti.indexOf("Beta Corp") && ti.indexOf("Beta Corp") < ti.indexOf("Acme Ltd"));
    const g = render(h("div", { className: "row" },
      h(ui.GateButton, { allowed: false, reason: "Segregation of duties: you prepared it." }, "Approve"),
      h(ui.GateButton, { allowed: true }, "Record")));
    R.check("GateButton blocked: disabled, the reason as its title AND printed under it with the action it blocks",
      /<span class="gate-btn blocked"><button type="button" class="btn" disabled="" title="Segregation of duties: you prepared it\.">Approve<\/button><span class="gate-reason" data-action="Approve">Segregation of duties: you prepared it\.<\/span><\/span>/.test(g), g);
    R.check("GateButton allowed: an enabled button, no reason", /<span class="gate-btn"><button type="button" class="btn">Record<\/button><\/span>/.test(g));
  }

  /* ================================================================== K. dialogs by keyboard */
  browser = await launchBrowser();
  R.section("K. dialogs by keyboard");
  {
    const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
    await fakeGateway(context, () => ({ json: [] }));
    const page = await context.newPage();
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    const consoleErr = []; page.on("console", (m) => { if (m.type() === "error") consoleErr.push(m.text()); });
    await page.goto(`${vite.base}/e2e/stackfree/harness.html?s=dialogs`);
    await page.waitForSelector(".open-modal");
    const active = () => page.evaluate(() => {
      const a = document.activeElement;
      return { cls: a?.className ?? "", tag: a?.tagName ?? "", inModal: !!a?.closest(".qc-modal"), inCmdk: !!a?.closest(".cmdk"), text: (a?.textContent ?? "").trim().slice(0, 30) };
    });
    const modals = () => page.locator(".qc-modal").count();
    // A scrim click or an Escape right after a dialog (or a popup in it) mounts can reach the page before Radix has
    // registered the new layer: its outside-pointer listener is added in a setTimeout(0) after mount, and the layer
    // joins the stack in an effect after the ref is set. A click then reads as "the scrim was ignored" and an Escape
    // goes to the layer underneath, whatever the dialog's rule is. settled() lets two frames and a macrotask pass;
    // armed() first waits until focus is inside a dialog (its mount effects ran).
    const settled = () => page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 0)))));
    const armed = async () => {
      await until(page, () => !!document.activeElement?.closest(".qc-modal"));
      await settled();
    };

    // open by keyboard
    await page.focus(".open-modal");
    await page.keyboard.press("Enter");
    await page.waitForSelector(".qc-modal");
    const naming = await page.evaluate(() => {
      const d = document.querySelector(".qc-modal");
      const l = d?.getAttribute("aria-labelledby"), ds = d?.getAttribute("aria-describedby");
      return { role: d?.getAttribute("role"), modal: d?.getAttribute("aria-modal"), name: l ? document.getElementById(l)?.textContent : null,
        desc: ds ? document.getElementById(ds)?.textContent : null };
    });
    R.check("in the browser: role=dialog, aria-modal, named by its visible title and described by its sub",
      naming.role === "dialog" && naming.modal === "true" && naming.name === "Harness modal" && naming.desc === "A dialog with fields and a busy confirm.", JSON.stringify(naming));
    let a = await active();
    R.check("opened by keyboard: focus moves to the first field in the body, never the × button", a.cls === "m-first" && a.inModal, JSON.stringify(a));
    let outside = 0;
    for (let i = 0; i < 12; i++) { await page.keyboard.press("Tab"); if (!(await active()).inModal) outside++; }
    R.check("Tab ×12 never leaves the dialog (focus trap)", outside === 0, outside);
    await page.focus(".m-first");
    await page.keyboard.press("Shift+Tab");
    a = await active();
    R.check("Shift-Tab from the first field wraps inside the dialog", a.inModal && a.cls !== "m-first", JSON.stringify(a));
    R.check("the rest of the page is hidden from assistive tech while open (aria-hidden on the openers)",
      await page.evaluate(() => !!document.querySelector(".open-modal")?.closest("[aria-hidden=true]")));
    await page.keyboard.press("Escape");
    await page.waitForSelector(".qc-modal", { state: "detached", timeout: 3000 });
    await page.waitForTimeout(60);
    a = await active();
    R.check("Escape (idle) closes it and focus returns to the opener", a.text === "Open modal", JSON.stringify(a));

    // busy: Escape / scrim / × ignored
    await page.click(".open-modal");
    await page.waitForSelector(".qc-modal");
    await page.click(".m-confirm");
    await until(page, () => window.__dialogState?.modalBusy === true);
    await page.keyboard.press("Escape");
    await page.waitForTimeout(150);
    R.check("busy (the confirm in flight): Escape does NOT close the dialog", (await modals()) === 1);
    await page.mouse.click(8, 8);
    await page.waitForTimeout(150);
    R.check("busy: a click on the scrim does NOT close it", (await modals()) === 1);
    R.check("busy: × is disabled and the confirm reads Working…",
      await page.evaluate(() => document.querySelector(".qc-modal .qc-close")?.hasAttribute("disabled") === true
        && document.querySelector(".qc-modal .m-confirm")?.getAttribute("aria-busy") === "true"));
    const rel = await page.evaluate(() => { const f = window.__release?.modal; if (!f) return false; f(); return true; });
    await page.waitForSelector(".qc-modal", { state: "detached", timeout: 3000 }).catch(async (e) => {
      throw new Error(`${e.message} ${JSON.stringify({ rel, st: await page.evaluate(() => window.__dialogState) })}`);
    });
    R.check("when the action settles, the action itself closes the dialog", (await modals()) === 0);

    // a scrim click when idle closes
    await page.click(".open-modal");
    await page.waitForSelector(".qc-modal");
    await armed();
    await page.mouse.click(8, 8);
    await page.waitForSelector(".qc-modal", { state: "detached", timeout: 3000 });
    R.check("idle: a click on the scrim closes it", (await modals()) === 0);

    // nested confirm: Escape closes only the topmost
    await page.click(".open-modal");
    await page.waitForSelector(".qc-modal");
    await page.click(".m-ask");
    await until(page, () => document.querySelectorAll(".qc-modal").length === 2);
    await armed();
    a = await active();
    await page.keyboard.press("Escape");
    await until(page, () => document.querySelectorAll(".qc-modal").length === 1);
    const nested = await page.evaluate(() => ({ n: document.querySelectorAll(".qc-modal").length, r: window.__nested, title: document.querySelector(".qc-modal h3")?.textContent }));
    R.check("a nested confirm: focus moved into it, and Escape closes ONLY it (cancelled = null), the host stays",
      a.inModal && nested.n === 1 && nested.r === null && nested.title === "Harness modal", JSON.stringify({ a, nested }));
    await page.waitForTimeout(60);
    a = await active();
    R.check("...focus returns to the control that asked (inside the host dialog)", a.cls.includes("m-ask") && a.inModal, JSON.stringify(a));
    await page.keyboard.press("Escape");
    await page.waitForSelector(".qc-modal", { state: "detached", timeout: 3000 });

    // a popup inside claims Escape
    await page.click(".open-date-modal");
    await page.waitForSelector(".qc-modal .dp-trigger");
    await page.click(".qc-modal .dp-trigger");
    await page.waitForSelector(".qc-modal .dp-pop");
    await settled();
    await page.keyboard.press("Escape");
    await page.waitForTimeout(150);
    const dp = await page.evaluate(() => ({ pop: !!document.querySelector(".dp-pop"), modal: !!document.querySelector(".qc-modal") }));
    R.check("Escape inside the DatePicker popup closes the popup ONLY (it claims the key); the dialog stays", !dp.pop && dp.modal, JSON.stringify(dp));
    await page.keyboard.press("Escape");
    await page.waitForSelector(".qc-modal", { state: "detached", timeout: 3000 });
    R.check("...a second Escape closes the dialog", (await modals()) === 0);

    // not dismissable
    await page.click(".open-locked");
    await page.waitForSelector(".qc-modal");
    await armed();   // else the scrim click below could be ignored only because nothing was listening yet
    await page.keyboard.press("Escape");
    await page.mouse.click(8, 8);
    await page.waitForTimeout(150);
    R.check("a dialog declared not dismissable ignores Escape and the scrim and shows no ×",
      (await modals()) === 1 && (await page.locator(".qc-modal .qc-close").count()) === 0);
    await page.click(".l-done");
    await page.waitForSelector(".qc-modal", { state: "detached", timeout: 3000 });

    // QuickCreate
    await page.click("button:has-text('＋ Quick create')");
    await page.waitForSelector(".qc-modal");
    a = await active();
    R.check("QuickCreate: focus on its first field", a.tag === "INPUT" && a.inModal, JSON.stringify(a));
    await page.keyboard.type("Harness Ltd");
    await page.keyboard.press("Escape");
    await page.waitForSelector(".qc-modal", { state: "detached", timeout: 3000 });
    await page.waitForTimeout(60);
    a = await active();
    R.check("QuickCreate: Escape (idle) closes and focus returns to its trigger", /Quick create/.test(a.text), JSON.stringify(a));
    await page.click("button:has-text('＋ Quick create')");
    await page.waitForSelector(".qc-modal");
    await page.keyboard.type("Harness Ltd");
    await page.click(".qc-modal .qc-foot button:has-text('Create')");
    await until(page, () => !!window.__qcSubmitted);
    await page.keyboard.press("Escape");
    await page.mouse.click(8, 8);
    await page.waitForTimeout(150);
    R.check("QuickCreate submitting: Escape and the scrim leave it open, Cancel and × are disabled",
      (await modals()) === 1 && await page.evaluate(() => document.querySelector(".qc-modal .qc-close")?.hasAttribute("disabled")
        && [...document.querySelectorAll(".qc-modal .qc-foot button")].find((b) => b.textContent === "Cancel")?.hasAttribute("disabled")));
    await page.evaluate(() => window.__release.qc());
    await page.waitForSelector(".qc-modal", { state: "detached", timeout: 3000 });
    await page.waitForTimeout(60);
    a = await active();
    R.check("QuickCreate: the settled submit closes it, focus back on the trigger", /Quick create/.test(a.text), JSON.stringify(a));

    // palette
    await page.focus(".open-palette");
    await page.keyboard.press("Enter");
    await page.waitForSelector(".cmdk");
    a = await active();
    R.check("palette: focus in its search input", a.tag === "INPUT" && a.inCmdk, JSON.stringify(a));
    await page.keyboard.type("dea");
    await page.waitForTimeout(100);
    let outsideP = 0;
    for (let i = 0; i < 6; i++) { await page.keyboard.press("Tab"); if (!(await active()).inCmdk) outsideP++; }
    R.check("palette: Tab stays inside", outsideP === 0, outsideP);
    await page.focus(".cmdk input");
    await page.keyboard.press("Enter");
    await page.waitForSelector(".cmdk", { state: "detached", timeout: 3000 });
    R.check("palette: Enter opens the active row (Deals)", (await page.evaluate(() => window.__picked)) === "deals");
    await page.focus(".open-palette");
    await page.keyboard.press("Enter");
    await page.waitForSelector(".cmdk");
    await page.keyboard.press("Escape");
    await page.waitForSelector(".cmdk", { state: "detached", timeout: 3000 });
    await page.waitForTimeout(60);
    a = await active();
    R.check("palette: Escape closes it, focus back on the opener", a.text === "Open palette", JSON.stringify(a));
    R.check("no page error, no missing-title / description warning from the dialog layer",
      errors.length === 0 && !consoleErr.some((t) => /DialogTitle|Description|aria-describedby/i.test(t)), [...errors, ...consoleErr].join(" | "));
    await context.close();
  }

  /* ================================================================== T. the table by keyboard */
  R.section("T. DataTable by keyboard");
  {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, acceptDownloads: true });
    await fakeGateway(context, (req) => {
      if (req.path === "/config/api/masters/PII_MASKING_POLICY/DEFAULT") {
        return { json: { payload: { identifiers: [{ kind: "PAN", label: "Permanent Account Number", fields: ["pan"], keepLast: 2 }], unmaskedRoles: ["COMPLIANCE"] } } };
      }
      return { json: [] };
    });
    const page = await context.newPage();
    await page.goto(`${vite.base}/e2e/stackfree/harness.html?s=table&actor=a.user&roles=RM`);
    await page.waitForSelector(".dt-table");
    const names = () => page.$$eval(".dt-table tbody tr", (trs) => trs.map((tr) => tr.querySelector("td")?.textContent ?? ""));
    const amounts = () => page.$$eval(".dt-table tbody tr", (trs) => trs.map((tr) => Number((tr.querySelectorAll("td")[1]?.textContent ?? "").replace(/[^\d.-]/g, ""))));
    const ariaSort = (label) => page.evaluate((l) => [...document.querySelectorAll(".dt-table th")].find((th) => th.textContent?.includes(l))?.getAttribute("aria-sort"), label);
    await until(page, () => document.querySelector("[data-pii-masked]")?.textContent?.endsWith("F") && document.querySelector("[data-pii-masked]")?.textContent?.length === 10);
    const first = await names();
    R.check("10 rows on the first page (initialPageSize), headers in the bank's names (Customer)",
      first.length === 10 && (await page.locator('.dt-table th:has-text("Customer")').count()) === 1);
    R.check("the governed PII policy (read once) masks the PAN column for a reader without an unmasked role",
      await page.evaluate(() => [...document.querySelectorAll("[data-pii-masked=PAN]")].every((e) => /^•{8}\dF$/.test(e.textContent ?? ""))));
    await page.focus('button[aria-label="Sort by Amount"]');
    await page.keyboard.press("Enter");
    let am = await amounts();
    R.check("Enter on a header sorts ascending (aria-sort=ascending; numbers numerically)",
      (await ariaSort("Amount")) === "ascending" && am.every((v, i) => i === 0 || am[i - 1] <= v), JSON.stringify(am));
    await page.keyboard.press(" ");
    am = await amounts();
    R.check("Space sorts descending", (await ariaSort("Amount")) === "descending" && am.every((v, i) => i === 0 || am[i - 1] >= v), JSON.stringify(am));
    await page.keyboard.press("Enter");
    R.check("a third press clears the sort (aria-sort=none, source order back)", (await ariaSort("Amount")) === "none" && JSON.stringify(await names()) === JSON.stringify(first));
    R.check("focus stays on the header button through the cycle", await page.evaluate(() => document.activeElement?.getAttribute("aria-label") === "Sort by Amount"));
    await page.focus('button[aria-label="Sort by Customer"]');
    await page.keyboard.press("Enter");
    const byName = await names();
    R.check("text sorts case-blind with numbers in order", byName.every((v, i) => i === 0 || byName[i - 1].localeCompare(v, undefined, { numeric: true, sensitivity: "base" }) <= 0), JSON.stringify(byName));
    // keyword + paging
    await page.focus(".dt-search-input");
    await page.keyboard.type("Borrower A");
    await page.waitForTimeout(100);
    const kw = await names();
    R.check("the keyword filters across columns (only rows containing it)", kw.length >= 1 && kw.every((n) => n.includes("Borrower A")), JSON.stringify(kw));
    await page.fill(".dt-search-input", "");
    await page.waitForTimeout(80);
    const range0 = await page.textContent(".dt-range");
    await page.focus('button[aria-label="Next page"]');
    await page.keyboard.press("Enter");
    const range1 = await page.textContent(".dt-range");
    R.check("paging by keyboard: Next shows rows 11–20 of 23", /^1–10 of 23$/.test(range0 ?? "") && /^11–20 of 23$/.test(range1 ?? ""), `${range0} → ${range1}`);
    await page.keyboard.press("Enter");
    R.check("...and 21–23, then Next is disabled", /^21–23 of 23$/.test((await page.textContent(".dt-range")) ?? "") && await page.evaluate(() => document.querySelector('button[aria-label="Next page"]')?.hasAttribute("disabled")));
    // column filter on a masked column filters the MASKED text
    await page.click("button:has-text('Filters')");
    await page.fill('input[aria-label="Filter PAN"]', "1003");
    await page.waitForTimeout(80);
    R.check("a column filter on a masked column matches the masked text only (the hidden digits are not searchable)", (await page.locator(".dt-table tbody tr td.dt-no-match").count()) === 1);
    await page.fill('input[aria-label="Filter PAN"]', "3F");
    await page.waitForTimeout(80);
    const pf = await page.$$eval("[data-pii-masked=PAN]", (els) => els.map((e) => e.textContent));
    R.check("...and the visible last characters are", pf.length >= 1 && pf.every((t) => t.endsWith("3F")), JSON.stringify(pf));
    await page.fill('input[aria-label="Filter PAN"]', "");
    // CSV
    const [dl] = await Promise.all([page.waitForEvent("download"), page.click("button:has-text('Export CSV')")]);
    const csv = await (await import("fs")).promises.readFile(await dl.path(), "utf8");
    const lines = csv.split("\n");
    R.check("CSV: the header row in the bank's names, the csv:false column left out", lines[0] === "Customer,Amount,PAN", lines[0]);
    R.check("CSV: every row exported (23, sorted as on screen) with the PAN masked", lines.length === 24 && lines.slice(1).every((l) => /,•{8}\dF$/.test(l)) && !csv.includes("ABCDE"), lines.slice(0, 3).join(" / "));
    // GateButton
    const gate = await page.evaluate(() => {
      const b = [...document.querySelectorAll(".gates button")].find((x) => x.textContent === "Approve");
      return { disabled: b?.hasAttribute("disabled"), title: b?.getAttribute("title"), reason: b?.parentElement?.querySelector(".gate-reason")?.textContent };
    });
    R.check("GateButton blocked: disabled, with its SoD reason stated before any click",
      gate.disabled && /Segregation of duties/.test(gate.title ?? "") && /Segregation of duties/.test(gate.reason ?? ""), JSON.stringify(gate));
    await page.focus(".gates button:has-text('Record')");
    await page.keyboard.press("Enter");
    R.check("GateButton allowed: Enter activates it", (await page.evaluate(() => window.__gateOk)) === 1 && !(await page.evaluate(() => window.__gateClicked)));
    await context.close();
  }
} catch (e) {
  R.check("suite ran to the end", false, e?.stack ?? String(e));
} finally {
  await browser?.close().catch(() => {});
  await vite.close().catch(() => {});
}
process.exit(R.done(40) ? 0 : 1);
