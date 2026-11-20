#!/usr/bin/env node
/**
 * contract_fixtures — the subjects the UI-contract sweep and the page-unit acceptance items need
 * (critic correction 32). Most seeded data is INR and fully decided, so "UTILISE on a USD node
 * posts USD", "a write-off proposed by A", "a pending CP_MASTER", "a confirmed projection" … had no
 * subject. This script creates them THROUGH THE GATEWAY as named actors (X-Actor, exactly like the
 * python e2e suites), and writes their references to a JSON file every sweep / unit reads:
 *
 *     E2E_GATEWAY_URL=http://localhost:8080 node e2e/contract_fixtures.mjs
 *     → $E2E_FIXTURES (default <os tmp>/helix-contract-fixtures.json)
 *
 * What it creates (all named "UI Contract Fixture …", so they are recognisable on a shared stack):
 *   usd          a USD counterparty + USD deal (spread confirmed, rated + confirmed), its facility
 *                and its limit tree (a USD limit node)
 *   projection   that deal's projection, CONFIRMED by a second human
 *   collections  a released drawdown on it, an OPEN collections case and a PROPOSED write-off
 *                (proposer collections.head — a different human must decide)
 *   reclass      a PENDING segment reclassification on the fixture counterparty (proposer rm.user)
 *   masters      a PENDING CP_MASTER (recordKey UICONTRACTFX, its own facility type) and a PENDING
 *                AI_GOVERNANCE record that proposes enabled:true — approving it changes nothing
 *   ratingReview the counts of one rating-review sweep (SYSTEM, idempotent)
 *   sampleRef    the first sanctioned deal (APPROVED / CONDITIONALLY_APPROVED / DISBURSED)
 *
 * Idempotent: if the JSON file already names a fixture deal that still exists, it is reused
 * (pass --force to build a fresh set). Each step is independent and reports its own failure; the
 * file records what succeeded so a unit can see exactly which subject is missing.
 */
import fs from "fs";
import os from "os";
import path from "path";
import { GW, gw } from "./e2e_common.mjs";

const OUT = process.env.E2E_FIXTURES || path.join(os.tmpdir(), "helix-contract-fixtures.json");
const FORCE = process.argv.includes("--force");
const SANCTIONED = new Set(["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"]);
const stamp = Date.now().toString(36).toUpperCase();

const log = (...a) => console.log(...a);
const fail = (step, r) => { const m = `${step}: HTTP ${r.status} ${typeof r.data === "string" ? r.data : JSON.stringify(r.data)}`.slice(0, 300); log(`  FAIL  ${m}`); return m; };
async function must(step, p) { const r = await p; if (r.status < 200 || r.status >= 300) throw new Error(fail(step, r)); return r.data; }

const prev = (() => { try { return JSON.parse(fs.readFileSync(OUT, "utf8")); } catch { return null; } })();
const out = { gateway: GW, createdAt: new Date().toISOString(), errors: [] };

const line = (v) => ({ value: v, sourceDocument: "UI contract fixture", confidence: 1.0 });
const SPREAD = (ccy) => ({ periods: [{ label: "FY2025", gaap: "IFRS", currency: ccy, lines: {
  REVENUE: line(4.0e8), COGS: line(2.6e8), OPERATING_EXPENSES: line(0.6e8), DEPRECIATION: line(0.15e8),
  INTEREST_EXPENSE: line(0.12e8), TAX: line(0.1e8), TOTAL_ASSETS: line(5.0e8), CURRENT_ASSETS: line(2.0e8),
  CASH: line(0.5e8), CURRENT_LIABILITIES: line(1.3e8), SHORT_TERM_DEBT: line(0.4e8), LONG_TERM_DEBT: line(1.0e8),
  CURRENT_PORTION_LTD: line(0.15e8), NET_WORTH: line(2.3e8), CFO: line(0.55e8) } }] });

async function step(name, fn) {
  try { const v = await fn(); log(`  ok    ${name}`); return v; }
  catch (e) { const m = `${name}: ${e.message}`; out.errors.push(m); log(`  FAIL  ${m}`); return null; }
}

log(`== UI contract fixtures via ${GW} → ${OUT}`);

// ---- reuse a previous set when it is still there
let reuse = false;
if (!FORCE && prev?.usd?.dealRef) {
  const r = await gw("GET", `/origination/api/applications/${prev.usd.dealRef}`);
  if (r.status === 200) { reuse = true; Object.assign(out, prev, { reusedAt: new Date().toISOString(), errors: [] }); log(`  reuse fixture deal ${prev.usd.dealRef}`); }
}

if (!reuse) {
  // ---- 1. USD counterparty + deal + spread + rating + limit tree
  out.usd = await step("USD counterparty + deal + limit node", async () => {
    const cp = await must("counterparty", gw("POST", "/counterparty/api/counterparties", {
      legalName: `UI Contract Fixture USD ${stamp} Ltd`, legalForm: "PUBLIC_LTD", registrationNo: `UICFX${stamp}`,
      jurisdiction: "IN-RBI", segment: "MID_CORPORATE", sector: "MANUFACTURING", country: "IN",
      listedEntity: true, regulatedFi: false, pep: false, adverseMedia: false, highRiskJurisdiction: false,
      complexOwnership: false }, "rm.user"));
    const app = await must("deal", gw("POST", "/origination/api/applications", {
      counterpartyId: cp.id, counterpartyRef: cp.reference, counterpartyName: cp.legalName,
      jurisdiction: "IN-RBI", segment: "MID_CORPORATE", facilityType: "TERM_LOAN",
      requestedAmount: 40_000_000, currency: "USD", tenorMonths: 60, purpose: "UI contract fixture (USD)",
      collateralType: "PROPERTY", collateralValue: 40_000_000, secured: true }, "rm.user"));
    const ref = app.reference;
    await must("spread", gw("POST", `/origination/api/applications/${ref}/spread`, SPREAD("USD"), "analyst.user"));
    await must("spread confirm", gw("POST", `/origination/api/applications/${ref}/spread/confirm`, undefined, "credit.officer"));
    await must("rate", gw("POST", `/risk/api/risk/${ref}/rate`, undefined, "analyst.user"));
    await gw("POST", `/risk/api/risk/${ref}/rating/confirm`, undefined, "credit.officer");
    const facs = await must("facilities", gw("GET", `/origination/api/applications/${ref}/facilities`));
    const tree = await must("limit tree", gw("POST", `/limits/api/limits/build/${ref}`, undefined, "credit.ops"));
    const usdNode = (tree.nodes || []).find((n) => String(n.currency || "").toUpperCase() === "USD") || (tree.nodes || [])[0];
    return {
      counterpartyId: cp.id, counterpartyRef: cp.reference, dealRef: ref,
      facilityRef: facs?.[0]?.reference ?? null, facilityCurrency: facs?.[0]?.currency ?? null,
      cif: tree.cif ?? null, limitNodeId: usdNode?.id ?? null, limitNodeRef: usdNode?.reference ?? usdNode?.nodeRef ?? null,
      limitNodeCurrency: usdNode?.currency ?? null,
    };
  });

  // ---- 2. confirmed projection on that deal (the analyst set it up; a different human confirms)
  if (out.usd) out.projection = await step("confirmed projection", async () => {
    const ref = out.usd.dealRef;
    await must("projection", gw("GET", `/risk/api/risk/${ref}/projection`, undefined, "analyst.user"));
    const c = await must("projection confirm", gw("POST", `/risk/api/risk/${ref}/projection/confirm`, undefined, "credit.officer"));
    return { dealRef: ref, status: c?.status ?? "CONFIRMED", confirmedBy: c?.confirmedBy ?? "credit.officer" };
  });

  // ---- 3. drawdown → collections case → proposed write-off
  if (out.usd?.facilityRef) out.collections = await step("collections case + proposed write-off", async () => {
    const { dealRef: ref, facilityRef: fref } = out.usd;
    await gw("POST", `/decision/api/cps/${ref}/seed`, undefined, "credit.ops");
    const reg = await must("cp register", gw("GET", `/decision/api/cps/${ref}`));
    for (const c of reg || []) {
      if (c.mandatory && c.status === "OPEN") {
        await gw("POST", `/decision/api/cps/${c.id}/clear`, { evidenceRef: `UICFX-EVIDENCE-${c.code}` }, "cad.maker");
      }
    }
    const d = await must("drawdown", gw("POST", `/decision/api/disbursement/${ref}/request`,
      { facilityRef: fref, amount: 20_000_000, currency: "USD", purpose: "UI contract fixture tranche" }, "credit.ops"));
    await must("authorize", gw("POST", `/decision/api/disbursement/${d.id}/authorize`, {}, "credit.officer"));
    await must("release", gw("POST", `/decision/api/disbursement/${d.id}/release`, undefined, "treasury.ops"));
    const cs = await must("open case", gw("POST", `/decision/api/collections/${ref}/open`,
      { facilityRef: fref, daysPastDue: 200, overdueAmount: 2_500_000 }, "collections.ops"));
    const wo = await must("propose write-off", gw("POST", `/decision/api/collections/${cs.id}/write-off/propose`,
      { amount: 1_000_000, reason: "UI contract fixture — proposed write-off awaiting a different human" }, "collections.head"));
    return { dealRef: ref, caseId: cs.id, proposedBy: "collections.head", requiredAuthority: wo?.requiredAuthority ?? null };
  });

  // ---- 4. pending segment reclassification (maker rm.user)
  if (out.usd) out.reclass = await step("pending segment reclassification", async () => {
    const r = await must("reclassify", gw("POST",
      `/counterparty/api/counterparties/${out.usd.counterpartyId}/lifecycle/segment/reclassify`,
      { toSegment: "LARGE_CORPORATE", reason: "UI contract fixture — pending maker-checker reclassification" }, "rm.user"));
    return { counterpartyId: out.usd.counterpartyId, reclassId: r.id, status: r.status, proposedBy: "rm.user" };
  });
}

// ---- 5. pending masters (reused when one is already pending)
out.masters = await step("pending CP_MASTER + AI_GOVERNANCE", async () => {
  const pending = (await gw("GET", "/config/api/masters/queue/pending")).data || [];
  const find = (t, k) => pending.find((p) => (p.masterType ?? p.type) === t && p.recordKey === k);
  let cpm = find("CP_MASTER", "UICONTRACTFX");
  if (!cpm) {
    cpm = await must("CP_MASTER", gw("POST", "/config/api/masters/CP_MASTER", {
      recordKey: "UICONTRACTFX", comment: "UI contract fixture — pending CP template",
      payload: { screens: [{ key: "COMMON", title: "UI contract fixture", sections: [{ key: "LEGAL", title: "Legal", items: [
        { code: "UICFX-1", title: "Executed facility agreement", mandatory: true, editable: false, targetDays: 7 },
        { code: "UICFX-2", title: "Board resolution", mandatory: true, editable: true, targetDays: 14 },
      ] }] }] },
    }, "master.maker"));
  }
  let gov = find("AI_GOVERNANCE", "copilot");
  if (!gov) {
    gov = await must("AI_GOVERNANCE", gw("POST", "/config/api/masters/AI_GOVERNANCE", {
      recordKey: "copilot", jurisdiction: null,
      payload: { enabled: true, description: "UI contract fixture — proposes ENABLED; approving it changes nothing" },
    }, "config.admin"));
  }
  return { cpMasterId: cpm.id, cpMasterMaker: cpm.maker ?? "master.maker",
           aiGovernanceId: gov.id, aiGovernanceMaker: gov.maker ?? "config.admin" };
});

// ---- 6. rating-review sweep (SYSTEM, idempotent; book-wide — pass --no-sweep to skip it)
if (!process.argv.includes("--no-sweep")) out.ratingReview = await step("rating-review sweep", async () => {
  const s = await must("sweep", gw("POST", "/risk/api/rating-review/sweep", undefined, "credit.ops"));
  const items = (await gw("GET", "/risk/api/rating-review")).data || [];
  return { sweep: s, items: Array.isArray(items) ? items.length : null, sampleItemId: Array.isArray(items) && items[0] ? items[0].id : null };
});

// ---- 7. the sweep's sample deal: the first sanctioned deal
out.sampleRef = await step("sample sanctioned deal", async () => {
  const deals = await must("deals", gw("GET", "/origination/api/applications"));
  const d = (deals || []).find((x) => SANCTIONED.has(String(x.status || "").toUpperCase()));
  if (!d) throw new Error("no APPROVED / CONDITIONALLY_APPROVED / DISBURSED deal on this stack");
  return d.reference;
});

fs.writeFileSync(OUT, JSON.stringify(out, null, 2) + "\n");
log(`\nwrote ${OUT}${out.errors.length ? ` — ${out.errors.length} step(s) failed` : ""}`);
process.exit(out.errors.length ? 1 : 0);
