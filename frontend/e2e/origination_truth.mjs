#!/usr/bin/env node
/**
 * Origination / CAD truth — browser checks against injected reads (refute minors 6, 10 and 13; labels
 * section 4l is the static half).
 *
 *   E2E_BASE_URL=http://127.0.0.1:5199 node frontend/e2e/origination_truth.mjs [--widths=1460,390] [--ref=HLX-…]
 *
 * Needs the stack (gateway) and a Vite serving the UI. The deal is TRUTH_REF / --ref, else the first deal on the
 * gateway whose spread has periods; its counterparty is the one the UBO check opens. Every other read is live;
 * the reads below are served from fixtures (page.route), so the checks hold on any stack. NOTHING IS WRITTEN:
 * after login every non-GET request to the gateway is aborted and counted as a failure.
 *
 *  (13) GET /counterparty/api/counterparties/{id}/ubo/graph — flags classified at the BUILT_IN 10% of a resolve,
 *       the CDD_TIERS 25% in force now (thresholdChangedSinceResolve true): the UBO graph tab says "Flags classified
 *       at 10%", chips THRESHOLD CHANGED SINCE RESOLVE and states the 25% as the threshold in force now. A second
 *       fixture whose resolve recorded no threshold says the flags may predate a threshold change.
 *  (10) GET /origination/api/applications/{ref}/documents + /origination/api/doc-intel/documents/{id}/extractions —
 *       one legacy doc-intel-v1 extraction with invented values at 0.93 confidence: Document Intelligence chips it
 *       LEGACY TEMPLATE OUTPUT, keeps its values collapsed under "Legacy extractor output — not evidence", and never
 *       renders the 93% confidence (overall or per field).
 *   (6) GET /origination/api/applications/{ref}/analysis — the live spread with one cell's sourceDocument set to
 *       "SIMULATED" + U+00A0 and spreadConfirmed false: Financial Spreading shows DEMO DATA and the Confirm gate says
 *       "Demo data cannot become a spread of record" (the old exact match offered Confirm).
 */
import fs from "fs";
import os from "os";
import path from "path";
import { launch, login, GW, BASE } from "./e2e_common.mjs";

const arg = (k, d) => (process.argv.find((a) => a.startsWith(`--${k}=`)) || "").split("=")[1] || d;
const WIDTHS = arg("widths", "1460,390").split(",").map(Number);
const SHOTS = process.env.TRUTH_SHOTS || path.join(os.tmpdir(), "helix-origination-truth");
fs.mkdirSync(SHOTS, { recursive: true });

let pass = 0, fail = 0;
const check = (n, ok, d = "") => {
  ok ? pass++ : fail++;
  console.log(`  ${ok ? "PASS" : "FAIL"}  ${n}${ok ? "" : "  " + String(d).slice(0, 700).replace(/\n/g, " | ")}`);
};
const getJson = async (p) => { const r = await fetch(GW + p); return r.ok ? r.json() : null; };

// ---- the deal, its spread and its counterparty -----------------------------------------------------------
const apps = (await getJson("/origination/api/applications")) ?? [];
const wanted = process.env.TRUTH_REF || arg("ref", "");
let deal = apps.find((a) => a.reference === wanted) ?? null;
let liveAnalysis = deal ? await getJson(`/origination/api/applications/${deal.reference}/analysis`) : null;
for (const a of apps) {
  if (deal && (liveAnalysis?.periods ?? []).length) break;
  const an = await getJson(`/origination/api/applications/${a.reference}/analysis`);
  if ((an?.periods ?? []).length && (an.periods[0].lines ?? []).length) { deal = a; liveAnalysis = an; }
}
if (!deal || !(liveAnalysis?.periods ?? []).length) { console.log("  ERROR no deal on the gateway with a spread to base the fixtures on"); process.exit(1); }
const REF = deal.reference;
const CPREF = deal.counterpartyRef;
const cps = (await getJson("/counterparty/api/counterparties")) ?? [];
const CP = cps.find((c) => c.reference === CPREF);
if (!CP) { console.log(`  ERROR the deal's counterparty ${CPREF} is not on the gateway`); process.exit(1); }

// (6) the live spread, one cell marked SIMULATED with a trailing no-break space, not confirmed
const simAnalysis = JSON.parse(JSON.stringify(liveAnalysis));
simAnalysis.spreadConfirmed = false;
const simCell = simAnalysis.periods[0].lines.find((l) => !l.derived) ?? simAnalysis.periods[0].lines[0];
simCell.sourceDocument = "SIMULATED" + String.fromCharCode(0x00a0);

// (13) the UBO graph: flags classified at a resolve under the BUILT_IN 10%, the CDD_TIERS 25% in force now
const RESOLVED_AT = "2026-02-03T10:15:00Z";
const uboBase = {
  nodes: [
    { id: 1, counterpartyId: CP.id, nodeKey: "ROOT", name: CP.legalName, nodeType: "ROOT", country: "IN", confidence: 1, effectiveOwnership: 0, ubo: false, needsReview: false },
    { id: 2, counterpartyId: CP.id, nodeKey: "P1", name: "Fixture Person", nodeType: "PERSON", country: "IN", confidence: 1, effectiveOwnership: 0.15, ubo: true, needsReview: false },
  ],
  edges: [{ parentKey: "P1", childKey: "ROOT", ownershipPct: 0.15 }],
  uboThreshold: 0.25, uboThresholdPct: 25.0, uboThresholdSource: "CDD_TIERS", jurisdiction: CP.jurisdiction ?? "IN-RBI",
  narrative: "Resolved 2 nodes; 1 UBO(s) >= 10%", narrativeLlmDrafted: false, narrativeAt: RESOLVED_AT,
};
const uboChanged = {
  ...uboBase, classifiedThreshold: 0.10, classifiedThresholdPct: 10.0, classifiedThresholdSource: "BUILT_IN",
  classifiedJurisdiction: CP.jurisdiction ?? "IN-RBI", classifiedAt: RESOLVED_AT, classificationBasis: "RESOLVE_EVENT",
  thresholdChangedSinceResolve: true,
  classificationNote: "The stored UBO flags were classified at 10% (BUILT_IN) at the resolve of 2026-02-03; the threshold in force now is 25% (CDD_TIERS)",
};
const uboNoThreshold = {
  ...uboBase, classifiedThreshold: null, classifiedThresholdPct: null, classifiedThresholdSource: null,
  classifiedJurisdiction: null, classifiedAt: RESOLVED_AT, classificationBasis: "RESOLVE_EVENT_NO_THRESHOLD",
  thresholdChangedSinceResolve: null, classificationNote: "fixture",
};

// (10) a legacy doc-intel-v1 extraction on a fixture document
const DOC_ID = 990771;
const doc = { id: DOC_ID, applicationId: deal.id, fileName: "legacy_kyc_scan.pdf", classifiedType: "KYC_ID", declaredType: "KYC_ID",
  extractionMethod: "OCR_NONE", pageCount: 1, extractedText: null, uploadedBy: "analyst.user", createdAt: "2025-11-01T09:00:00Z" };
const legacy = {
  id: 990772, documentId: DOC_ID, applicationReference: REF, classifiedType: "KYC_ID", detectedLanguage: "en",
  model: "doc-intel-v1", overallConfidence: 0.93, synthetic: true, sourceStatus: "NO_SOURCE_TEXT", status: "CONFIRMED",
  fields: {
    cin: { value: "U99999MH2015PLC999999", confidence: 0.93, sourcePage: 1 },
    incorporation_date: { value: "2015-06-01", confidence: 0.91, sourcePage: 1 },
  },
  reviewedBy: "analyst.user", reviewedAt: "2025-11-01T10:00:00Z", routedTarget: "NONE", routedRef: "skipped:SYNTHETIC",
};

let FX = {};
const writes = [];
const JSON_H = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*" };
async function handler(route) {
  const req = route.request();
  const u = new URL(req.url());
  const toGateway = u.host === new URL(GW).host;
  if (req.method() === "OPTIONS" && toGateway) return route.fulfill({ status: 204, headers: JSON_H });
  if (toGateway && req.method() !== "GET") { writes.push(`${req.method()} ${u.pathname}`); return route.abort(); }
  if (toGateway && Object.prototype.hasOwnProperty.call(FX, u.pathname)) {
    return route.fulfill({ status: 200, contentType: "application/json", headers: JSON_H, body: JSON.stringify(FX[u.pathname]) });
  }
  return route.continue();
}

const text = (page, sel) => page.$$eval(sel, (els) => els.map((e) => e.textContent?.replace(/\s+/g, " ").trim() ?? ""));
const visibleText = (page) => page.evaluate(() => document.querySelector(".content")?.innerText ?? document.body.innerText);
const noOverflow = async (page) => page.evaluate(() => document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth + 1);
async function open(page, hash, waitFor) {
  await page.goto(`${BASE}/#/${hash}`, { waitUntil: "domcontentloaded" });
  await page.reload({ waitUntil: "domcontentloaded" }); // a same-hash goto would keep the previous reads
  await page.waitForSelector(waitFor, { timeout: 25000 });
  await page.waitForTimeout(800);
}

console.log(`origination_truth: deal ${REF} · counterparty ${CPREF} (#${CP.id}) · ${BASE} → ${GW}`);
for (const width of WIDTHS) {
  const { browser, page } = await launch({ width, height: 900 });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource|net::ERR_FAILED/.test(m.text())) errors.push(m.text()); });
  const t = `@${width}`;
  try {
    await login(page);
    await page.route("**/*", handler);

    // (13) UBO graph — classified at the BUILT_IN 10%, the CDD_TIERS 25% in force now
    FX = { [`/counterparty/api/counterparties/${CP.id}/ubo/graph`]: uboChanged };
    await open(page, `counterparties?cp=${encodeURIComponent(CPREF)}&focus=tab:ubo`, "[data-ubo-classified]");
    const cls = (await text(page, "[data-ubo-classified]"))[0] ?? "";
    const now = (await text(page, "[data-ubo-threshold]"))[0] ?? "";
    check(`${t} ubo: flags classified at 10% BUILT-IN, in force now 25%, THRESHOLD CHANGED SINCE RESOLVE`,
      /Flags classified at 10% · BUILT-IN default/.test(cls) && /at the resolve of/.test(cls)
      && /THRESHOLD CHANGED SINCE RESOLVE/.test(cls) && /UBO threshold in force now 25% · CDD_TIERS pack/.test(now),
      `${cls} / ${now}`);
    check(`${t} ubo: the flag is the server's — the 15% person is still marked UBO (no re-classification in the browser)`,
      (await page.locator(".ubo-graph .ubo-tag.ubo, .ubo-graph .ubo").count()) >= 1, "no UBO flag rendered");
    await page.screenshot({ path: path.join(SHOTS, `ubo-changed-${width}.png`), fullPage: true });
    FX = { [`/counterparty/api/counterparties/${CP.id}/ubo/graph`]: uboNoThreshold };
    await open(page, `counterparties?cp=${encodeURIComponent(CPREF)}&focus=tab:ubo`, "[data-ubo-classified]");
    const cls2 = (await text(page, "[data-ubo-classified]"))[0] ?? "";
    check(`${t} ubo: a resolve that recorded no threshold says the flags may predate a threshold change`,
      /may predate a threshold change/.test(cls2) && !/THRESHOLD CHANGED SINCE RESOLVE/.test(cls2)
      && (await page.locator('[data-ubo-classified="RESOLVE_EVENT_NO_THRESHOLD"]').count()) === 1, cls2);
    check(`${t} ubo: no page overflow`, await noOverflow(page));

    // (10) Document Intelligence — a legacy doc-intel-v1 row
    FX = {
      [`/origination/api/applications/${REF}/documents`]: [doc],
      [`/origination/api/doc-intel/documents/${DOC_ID}/extractions`]: [legacy],
    };
    await open(page, `docintel/${REF}?focus=doc:${DOC_ID}`, `[data-legacy-extraction="${legacy.id}"]`);
    const body = await visibleText(page);
    check(`${t} docintel: the legacy doc-intel-v1 row is collapsed, labelled not evidence, no invented confidence`,
      /LEGACY TEMPLATE OUTPUT/.test(body) && /Legacy extractor output — not evidence/.test(body)
      && /Legacy extraction \(doc-intel-v1\) — not evidence/.test(body)
      && (await page.locator(`[data-legacy-extraction="${legacy.id}"]`).evaluate((d) => d.open === false))
      && !/93\s?%/.test(body) && !/91\s?%/.test(body), body.slice(0, 600));
    check(`${t} docintel: the template value is not on screen until the reader opens the collapsed block`,
      !body.includes("U99999MH2015PLC999999"), "the invented CIN is visible without expanding");
    await page.click(`[data-legacy-extraction="${legacy.id}"] summary`);
    await page.waitForTimeout(300);
    const opened = (await text(page, `[data-legacy-extraction="${legacy.id}"]`))[0] ?? "";
    check(`${t} docintel: expanded, it reads 'Template value (not evidence)' with no confidence or source column`,
      /Template value \(not evidence\)/.test(opened) && opened.includes("U99999MH2015PLC999999")
      && !/Confidence/.test(opened) && !/93\s?%/.test(opened) && !/page 1/.test(opened), opened.slice(0, 400));
    check(`${t} docintel: no page overflow`, await noOverflow(page));
    await page.screenshot({ path: path.join(SHOTS, `docintel-legacy-${width}.png`), fullPage: true });

    // (6) Financial Spreading — a SIMULATED + U+00A0 cell blocks Confirm
    FX = { [`/origination/api/applications/${REF}/analysis`]: simAnalysis };
    await open(page, `spreading/${REF}`, 'button:has-text("Confirm spread")');
    const gate = (await text(page, ".gate-reason")).join(" | ");
    const disabled = await page.locator('button:has-text("Confirm spread")').first().isDisabled();
    check(`${t} spreading: a SIMULATED\\u00A0 cell blocks Confirm ("Demo data cannot become a spread of record"), DEMO DATA shown`,
      disabled && /Demo data cannot become a spread of record/.test(gate)
      && (await text(page, ".sim-chip")).some((c) => /DEMO DATA/.test(c)), `disabled=${disabled} ${gate}`);
    check(`${t} spreading: no page overflow`, await noOverflow(page));
    await page.screenshot({ path: path.join(SHOTS, `spreading-simulated-${width}.png`), fullPage: true });

    check(`${t} no write left the browser`, writes.length === 0, writes.join(" | "));
    check(`${t} no page / console errors`, errors.length === 0, errors.slice(0, 4).join(" || "));
  } catch (e) {
    check(`${t} run completed`, false, String(e?.stack ?? e));
  } finally {
    await browser.close();
  }
}
console.log(`\norigination_truth: ${pass} passed, ${fail} failed · screenshots in ${SHOTS}`);
process.exit(fail ? 1 : 0);
