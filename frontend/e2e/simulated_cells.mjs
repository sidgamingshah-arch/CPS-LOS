#!/usr/bin/env node
/**
 * SIMULATED cells — browser check against an injected spread (known-defects follow-up: the cell-level marker;
 * scripts/case_nav_needles/minors.json is the static half).
 *
 *   E2E_BASE_URL=http://127.0.0.1:5198 node frontend/e2e/simulated_cells.mjs [--widths=1460,390] [--ref=HLX-…]
 *
 * Needs the stack (gateway) and a Vite serving the UI. The deal is SIM_REF / --ref, else the first deal on the
 * gateway whose spread has periods. ONE read is served from a fixture (page.route): GET
 * /origination/api/applications/{ref}/analysis — the live spread with four non-derived cells of its latest period
 * rewritten:
 *
 *   A  sourceDocument "SIMULATED " (a trailing space)
 *   B  sourceDocument "SIMULATED" + U+200B (a zero-width space — a Cf format character)
 *   C  sourceDocument "simulated" + U+00A0 (lower case, a trailing no-break space)
 *   D  sourceDocument "fixture-statement.pdf" (a real source — the control)
 *
 * Origination's SourceMarkers.isSimulated reads A, B and C as the SIMULATED marker (Cf removed, edge whitespace
 * incl. U+00A0 stripped, case-insensitive) and D as a source. The cell markers must agree with it:
 *   - Financial Spreading marks A, B, C with the simulated confidence dot ("Simulated demo data — nothing was
 *     measured") and D with a real one (the old exact match left A, B and C looking measured);
 *   - the Deal Workspace spread card chips A, B, C "SIMULATED" in the Source column and shows D's document
 *     (the old exact match printed "SIMULATED " / "SIMULATED<ZWSP>" as if it were a document).
 * NOTHING IS WRITTEN: after login every non-GET request to the gateway is aborted and counted as a failure.
 */
import fs from "fs";
import os from "os";
import path from "path";
import { launch, login, GW, BASE } from "./e2e_common.mjs";

const arg = (k, d) => (process.argv.find((a) => a.startsWith(`--${k}=`)) || "").split("=")[1] || d;
const WIDTHS = arg("widths", "1460,390").split(",").map(Number);
const SHOTS = process.env.SIM_SHOTS || path.join(os.tmpdir(), "helix-simulated-cells");
fs.mkdirSync(SHOTS, { recursive: true });

let pass = 0, fail = 0;
const check = (n, ok, d = "") => {
  ok ? pass++ : fail++;
  console.log(`  ${ok ? "PASS" : "FAIL"}  ${n}${ok ? "" : "  " + String(d).slice(0, 700).replace(/\n/g, " | ")}`);
};
const getJson = async (p) => { const r = await fetch(GW + p); return r.ok ? r.json() : null; };

// ---- the deal and its spread --------------------------------------------------------------------------------
const apps = (await getJson("/origination/api/applications")) ?? [];
const wanted = process.env.SIM_REF || arg("ref", "");
const usable = (an) => (an?.periods ?? []).length && (an.periods[0].lines ?? []).filter((l) => !l.derived).length >= 4;
let deal = apps.find((a) => a.reference === wanted) ?? null;
let live = deal ? await getJson(`/origination/api/applications/${deal.reference}/analysis`) : null;
for (const a of apps) {
  if (deal && usable(live)) break;
  const an = await getJson(`/origination/api/applications/${a.reference}/analysis`);
  if (usable(an)) { deal = a; live = an; }
}
if (!deal || !usable(live)) { console.log("  ERROR no deal on the gateway with a spread of >= 4 non-derived lines"); process.exit(1); }
const REF = deal.reference;

const NBSP = String.fromCharCode(0x00a0);
const ZWSP = String.fromCharCode(0x200b);
const CASES = [
  { tag: "A", doc: "SIMULATED ", sim: true, what: "'SIMULATED ' (trailing space)" },
  { tag: "B", doc: "SIMULATED" + ZWSP, sim: true, what: "'SIMULATED' + U+200B" },
  { tag: "C", doc: "simulated" + NBSP, sim: true, what: "'simulated' + U+00A0" },
  { tag: "D", doc: "fixture-statement.pdf", sim: false, what: "a real source document (control)" },
];
const fixture = JSON.parse(JSON.stringify(live));
fixture.spreadConfirmed = false;
const targets = fixture.periods[0].lines.filter((l) => !l.derived).slice(0, CASES.length);
CASES.forEach((c, i) => {
  const l = targets[i];
  l.sourceDocument = c.doc;
  l.sourcePage = `P-MINORS-${c.tag}`;
  l.overridden = false;
  l.materialOverride = false;
  c.key = l.taxonomyKey;
  c.periodLabel = fixture.periods[0].label;
});

const writes = [];
const CORS = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*" };
const FX = { [`/origination/api/applications/${REF}/analysis`]: fixture };
async function handler(route) {
  const req = route.request();
  const u = new URL(req.url());
  const toGateway = u.host === new URL(GW).host;
  if (req.method() === "OPTIONS" && toGateway) return route.fulfill({ status: 204, headers: CORS });
  if (toGateway && req.method() !== "GET") { writes.push(`${req.method()} ${u.pathname}`); return route.abort(); }
  if (toGateway && Object.prototype.hasOwnProperty.call(FX, u.pathname)) {
    return route.fulfill({ status: 200, contentType: "application/json", headers: CORS, body: JSON.stringify(FX[u.pathname]) });
  }
  return route.continue();
}

const noOverflow = async (page) => page.evaluate(() => document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth + 1);
async function open(page, hash, waitFor) {
  await page.goto(`${BASE}/#/${hash}`, { waitUntil: "domcontentloaded" });
  await page.reload({ waitUntil: "domcontentloaded" }); // a same-hash goto would keep the previous reads
  await page.waitForSelector(waitFor, { timeout: 25000 });
  await page.waitForTimeout(800);
}

console.log(`simulated_cells: deal ${REF} · period ${CASES[0].periodLabel} · lines ${CASES.map((c) => `${c.tag}=${c.key}`).join(" ")} · ${BASE} → ${GW}`);
for (const width of WIDTHS) {
  const { browser, page } = await launch({ width, height: 900 });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource|net::ERR_FAILED/.test(m.text())) errors.push(m.text()); });
  const t = `@${width}`;
  try {
    await login(page);
    await page.route("**/*", handler);

    // ---- Financial Spreading: the confidence dot of each fixture cell ----
    await open(page, `spreading/${REF}`, "input.dt-edit-input");
    const cells = await page.$$eval("input.dt-edit-input", (els) => els.map((el) => {
      const td = el.closest("td");
      return {
        title: el.getAttribute("title") ?? "",
        simDot: !!td?.querySelector('span[title="Simulated demo data — nothing was measured"]'),
      };
    }));
    for (const c of CASES) {
      const hit = cells.filter((x) => x.title.includes(` · P-MINORS-${c.tag}`));
      check(`${t} spreading: the ${c.tag} cell (${c.what}) ${c.sim ? "carries" : "does NOT carry"} the simulated marker`,
        hit.length === 1 && hit[0].simDot === c.sim, JSON.stringify(hit));
    }
    check(`${t} spreading: no page overflow`, await noOverflow(page));
    await page.screenshot({ path: path.join(SHOTS, `spreading-cells-${width}.png`), fullPage: true });

    // ---- Deal Workspace spread card: the Source column of each fixture line ----
    await open(page, `workspace/${REF}`, "#ws-spreading table tbody tr");
    const rows = await page.$$eval("#ws-spreading table tbody tr", (trs) => trs.map((tr) => {
      const tds = tr.querySelectorAll("td");
      return {
        key: tds[0]?.getAttribute("title") ?? "",
        chip: !!tds[2]?.querySelector(".sim-chip"),
        source: tds[2]?.textContent ?? "",
      };
    }));
    for (const c of CASES) {
      const row = rows.find((r) => r.key === c.key);
      const ok = !!row && (c.sim
        ? row.chip && /SIMULATED/.test(row.source) && !row.source.includes(`P-MINORS-${c.tag}`)
        : !row.chip && row.source.includes("fixture-statement.pdf") && row.source.includes(`P-MINORS-${c.tag}`));
      check(`${t} workspace: the ${c.tag} line (${c.what}) ${c.sim ? "is chipped SIMULATED" : "shows its document, no SIMULATED chip"}`,
        ok, JSON.stringify(row));
    }
    check(`${t} workspace: the DEMO DATA chip is shown for the spread (the page-level rule agrees with the cells)`,
      (await page.locator("#ws-spreading .sim-chip", { hasText: "DEMO DATA" }).count()) >= 1, "no DEMO DATA chip");
    check(`${t} workspace: no page overflow`, await noOverflow(page));
    await page.screenshot({ path: path.join(SHOTS, `workspace-cells-${width}.png`), fullPage: true });

    check(`${t} no write left the browser`, writes.length === 0, writes.join(" | "));
    check(`${t} no page / console errors`, errors.length === 0, errors.slice(0, 4).join(" || "));
  } catch (e) {
    check(`${t} run completed`, false, String(e?.stack ?? e));
  } finally {
    await browser.close();
  }
}
console.log(`\nsimulated_cells: ${pass} passed, ${fail} failed · screenshots in ${SHOTS}`);
process.exit(fail ? 1 : 0);
