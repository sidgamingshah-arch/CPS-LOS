#!/usr/bin/env node
/**
 * Rating / release / covenant truth — browser checks against injected reads (prototype-alignment audit).
 *
 *   E2E_BASE_URL=http://127.0.0.1:5196 node frontend/e2e/truth_screens.mjs [--widths=1460,390] [--ref=HLX-…]
 *
 * Needs the stack (gateway) and a Vite serving the UI. The deal is TRUTH_REF / --ref, else the first
 * APPROVED deal on the gateway; its own reads are live, and only the reads below are served from
 * fixtures (page.route), so the checks hold on any stack. Nothing is written: every dialog opened is
 * cancelled. Screenshots go to $TRUTH_SHOTS (default <tmp>/helix-truth-screens). Exit 1 on a failure.
 *
 *  (1) GET /risk/api/risk/{ref}               the live summary with its rating turned into an UNCONFIRMED
 *      override to CCC (approvalStatus PENDING_APPROVAL), model grade AA;
 *      GET /decision/api/decisions/{ref}[/history]  one DECIDED CONDITIONAL_APPROVE decision at AA;
 *      GET /risk/api/rating-review/validity   a confirmed EARLIER rating (id − 1) at A.
 *      → Cockpit + Risk Lab show Model result AA · Proposed (pending approval) CCC · Approved at
 *        sanction AA, never "Grade of record" for the CCC; the validity names rating #id−1 and flags it.
 *  (2) GET /limits/api/limits/by-application/{ref}/release-status   built ACTIVE, then built SANCTIONED;
 *      GET /decision/api/cad/cases[/{id}]     one COMPLETED CAD case on the deal.
 *      → CAD's dialog text follows the posture; Limits and Disbursement state it.
 *  (3) GET /decision/api/decisions/{ref}/covenants   one covenant before the sanction, two after it.
 *      → Covenants: two ADDED AFTER SANCTION chips naming the adder; the cockpit too.
 */
import fs from "fs";
import os from "os";
import path from "path";
import { launch, login, GW, BASE } from "./e2e_common.mjs";

const arg = (k, d) => (process.argv.find((a) => a.startsWith(`--${k}=`)) || "").split("=")[1] || d;
const WIDTHS = arg("widths", "1460,390").split(",").map(Number);
const SHOTS = process.env.TRUTH_SHOTS || path.join(os.tmpdir(), "helix-truth-screens");
fs.mkdirSync(SHOTS, { recursive: true });

let pass = 0, fail = 0;
const check = (n, ok, d = "") => {
  ok ? pass++ : fail++;
  console.log(`  ${ok ? "PASS" : "FAIL"}  ${n}${ok ? "" : "  " + String(d).slice(0, 600).replace(/\n/g, " | ")}`);
};
const getJson = async (p) => { const r = await fetch(GW + p); return r.ok ? r.json() : null; };

// ---- the deal and its fixtures ---------------------------------------------------------------
const apps = (await getJson("/origination/api/applications")) ?? [];
const deal = apps.find((a) => a.reference === (process.env.TRUTH_REF || arg("ref", ""))) ?? apps.find((a) => a.status === "APPROVED");
if (!deal) { console.log("  ERROR no APPROVED deal on the gateway to base the fixtures on"); process.exit(1); }
const REF = deal.reference;
const CP = deal.counterpartyRef;
const live = (await getJson(`/risk/api/risk/${REF}`)) ?? {};
const ratingId = Number(live?.rating?.id ?? 2) || 2;
const SANCTION_AT = "2026-01-10T09:00:00Z";
const summary = {
  ...live,
  rating: {
    ...(live.rating ?? { lgd: 0.25, ead: 1e8, scoreBreakdown: {} }), id: ratingId,
    modelGrade: "AA", finalGrade: "CCC", pd: 0.12, overridden: true, overriddenBy: "credit.committee",
    reasonCode: "MANAGEMENT_QUALITY", overrideNotchMovement: 5, confirmed: false, approvalRequired: true,
    approvalStatus: "PENDING_APPROVAL", requiredAuthority: "CRO",
  },
};
const sanction = {
  ...((await getJson(`/decision/api/decisions/${REF}`)) ?? {}), id: 1, applicationReference: REF, finalGrade: "AA",
  status: "DECIDED", outcome: "CONDITIONAL_APPROVE", decidedBy: "credit.head", decidedAt: SANCTION_AT,
  createdAt: "2026-01-10T08:00:00Z", committeeMode: false, conditions: [],
};
const validity = {
  reference: REF, ratingId: ratingId - 1, confirmed: true, grade: "A", pd: 0.001, anchorAt: "2026-01-09T09:00:00Z",
  validityMonths: 12, dueDate: "2027-01-09", graceDays: 14, escalationDays: 30, daysToExpiry: 48, expired: false,
  rung: null, masterType: "RATING_VALIDITY_POLICY", policyVersion: 1, policyRuleId: "corporate-annual", configured: true,
  note: "fixture", reviewItemId: null, reviewStatus: null,
};
const cov = (id, metric, createdAt, createdBy) => ({
  id, applicationReference: REF, covenantType: "FINANCIAL_MAINTENANCE", metric, operator: ">=", threshold: 1.25,
  testFrequency: "QUARTERLY", curePeriodDays: 30, breachSeverity: "MAJOR", onBreach: [], active: true, createdBy, createdAt,
});
const covenants = [
  cov(901, "DSCR", "2026-01-10T08:30:00Z", "analyst.user"),
  cov(902, "NET_LEVERAGE", "2026-02-01T10:00:00Z", "analyst.user"),
  cov(903, "CURRENT_RATIO", "2026-03-05T11:00:00Z", "rm.user"),
];
const CASE_ID = 999901;
const cadCase = { id: CASE_ID, applicationRef: REF, counterpartyName: deal.counterpartyName, cpType: "NEW", status: "COMPLETED",
  checklistKey: "FIXTURE", createdBy: "cad.officer", createdAt: "2026-01-11T09:00:00Z" };
const releaseStatus = {
  active: { applicationRef: REF, totalNodes: 3, releaseRequiredNodes: 0, awaitingRelease: 0, released: false, byStatus: { ACTIVE: 3 }, releasedBy: [] },
  sanctioned: { applicationRef: REF, totalNodes: 3, releaseRequiredNodes: 3, awaitingRelease: 2, released: false, byStatus: { ACTIVE: 1, SANCTIONED: 2 }, releasedBy: ["cad.maker"] },
};

function routes(posture) {
  const fx = {
    [`/risk/api/risk/${REF}`]: summary,
    [`/decision/api/decisions/${REF}`]: sanction,
    [`/decision/api/decisions/${REF}/history`]: [sanction],
    [`/decision/api/decisions/${REF}/covenants`]: covenants,
    [`/decision/api/decisions/${REF}/covenants/tests`]: [],
    "/risk/api/rating-review/validity": validity,
    [`/limits/api/limits/by-application/${REF}/release-status`]: releaseStatus[posture],
    "/decision/api/cad/cases": [cadCase],
    [`/decision/api/cad/cases/${CASE_ID}`]: { cadCase, items: [], deviations: [] },
    [`/decision/api/cad/cases/${CASE_ID}/doc-verifications`]: [],
    [`/decision/api/covenants/tracking/${REF}`]: [],
  };
  return async (route) => {
    const u = new URL(route.request().url());
    if (route.request().method() === "GET" && Object.prototype.hasOwnProperty.call(fx, u.pathname)) {
      return route.fulfill({ status: 200, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: JSON.stringify(fx[u.pathname]) });
    }
    return route.continue();
  };
}

const text = (page, sel) => page.$$eval(sel, (els) => els.map((e) => e.textContent?.replace(/\s+/g, " ").trim() ?? ""));
const noOverflow = async (page) => page.evaluate(() => document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth + 1);
async function open(page, hash, waitFor) {
  await page.goto(`${BASE}/#/${hash}`, { waitUntil: "domcontentloaded" });
  await page.reload({ waitUntil: "domcontentloaded" }); // a same-hash goto would keep the previous reads
  await page.waitForSelector(waitFor, { timeout: 25000 });
  await page.waitForTimeout(800);
}

console.log(`truth_screens: deal ${REF} (${CP}) · rating #${ratingId} · ${BASE} → ${GW}`);
for (const width of WIDTHS) {
  const { browser, page } = await launch({ width, height: 900 });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  const t = `@${width}`;
  try {
    await login(page);
    await page.route("**/*", routes("active"));

    // (1) Decision Cockpit
    await open(page, `cockpit/${REF}`, "[data-grade-triad]");
    const labels = await text(page, "[data-grade-triad] [data-grade-label]");
    const cur = (await text(page, '[data-grade-triad] [data-grade="current"]'))[0] ?? "";
    const sanc = (await text(page, '[data-grade-triad] [data-grade="sanction"]'))[0] ?? "";
    check(`${t} cockpit: Model result · Proposed (pending approval) · Approved at sanction`,
      labels.join("|") === "Model result (scorecard)|Proposed (pending approval)|Approved at sanction", labels.join("|"));
    check(`${t} cockpit: CCC carries PENDING APPROVAL; AA is the sanction's (decision #1)`,
      /CCC/.test(cur) && /PENDING APPROVAL/.test(cur) && /AA/.test(sanc) && /decision #1/.test(sanc), `${cur} / ${sanc}`);
    const split = (await text(page, ".gov-pane.auth"))[0] ?? "";
    check(`${t} cockpit: the governance split does not call the CCC of record`,
      /Proposed grade \(pending approval\)/.test(split) && !/OF RECORD · UNCHANGED/.test(split), split);
    const vchip = (await text(page, '[data-chip="rating-validity"]'))[0] ?? "";
    check(`${t} cockpit: validity names rating #${ratingId - 1} and flags it is not the rating on screen`,
      vchip.includes(`RATING #${ratingId - 1} · A`) && /NOT THE RATING ON SCREEN/.test(vchip), vchip);
    const cchips = await text(page, '[data-chip="added-after-sanction"]');
    check(`${t} cockpit: 2 covenants ADDED AFTER SANCTION`, cchips.length === 2, cchips.join(" | "));
    check(`${t} cockpit: no page overflow`, await noOverflow(page));
    await page.screenshot({ path: path.join(SHOTS, `cockpit-${width}.png`), fullPage: true });

    // (1) Risk Lab rating card
    await open(page, `risklab/${REF}`, '#tabpanel-rating [data-grade="current"]');
    const stats = await text(page, "#tabpanel-rating .stat");
    check(`${t} risklab: tiles are model result / proposed / approved at sanction, no 'Grade of record'`,
      stats.some((s) => s.startsWith("Proposed (pending approval)") && /CCC/.test(s))
      && stats.some((s) => s.startsWith("Approved at sanction") && /AA/.test(s)) && !stats.some((s) => s.startsWith("Grade of record")),
      stats.join(" | "));
    const mism = (await text(page, "#tabpanel-rating [data-validity-mismatch]"))[0] ?? "";
    check(`${t} risklab: the validity panel says rating #${ratingId - 1}, not #${ratingId}`,
      mism.includes(`rating #${ratingId - 1}`) && mism.includes(`rating #${ratingId}`), mism);
    check(`${t} risklab: no page overflow`, await noOverflow(page));

    // (3) Covenants
    await open(page, `covenants/${REF}`, '[data-chip="added-after-sanction"]');
    const chips = await text(page, '[data-chip="added-after-sanction"]');
    check(`${t} covenants: NET_LEVERAGE (analyst.user) and CURRENT_RATIO (rm.user) are ADDED AFTER SANCTION, DSCR is not`,
      chips.length === 2 && /by analyst\.user/.test(chips[0]) && /by rm\.user/.test(chips[1]), chips.join(" | "));
    check(`${t} covenants: no page overflow`, await noOverflow(page));
    await page.screenshot({ path: path.join(SHOTS, `covenants-${width}.png`), fullPage: true });

    // (2) CAD — built ACTIVE: the dialog says audit trail only
    await open(page, `cad/${REF}`, '[data-release-posture="NOT_REQUIRED"]');
    await page.click('button:has-text("Trigger limit release")');
    await page.waitForSelector('[role="dialog"]');
    const d1 = (await text(page, '[role="dialog"]'))[0] ?? "";
    check(`${t} cad (built ACTIVE): audit trail only, not gated under the current limit pack`,
      d1.includes("Release is recorded for the audit trail. Utilisation is not gated by it under the current limit pack")
      && !d1.includes("so the line becomes utilisable"), d1.slice(0, 300));
    await page.screenshot({ path: path.join(SHOTS, `cad-active-${width}.png`) });
    await page.click('[role="dialog"] button:has-text("Cancel")');

    // (2) Limits + Disbursement — built ACTIVE
    await open(page, `limits/${REF}?cp=${CP}`, "[data-release-posture]");
    const l1 = (await text(page, "[data-release-posture]"))[0] ?? "";
    check(`${t} limits (built ACTIVE): RELEASE NOT REQUIRED, ACTIVE · 3, release time not stated`,
      /RELEASE NOT REQUIRED/.test(l1) && /ACTIVE · 3/.test(l1) && /not stated by the release-status read/.test(l1), l1.slice(0, 300));
    await open(page, `disbursement/${REF}`, "[data-release-posture]");
    const s1 = (await text(page, "[data-release-posture]"))[0] ?? "";
    check(`${t} disbursement (built ACTIVE): states utilisation is not gated by a release`, /Utilisation is not gated by it/.test(s1), s1.slice(0, 300));
    check(`${t} disbursement: no page overflow`, await noOverflow(page));

    // (2) built SANCTIONED: the claim is kept; Limits shows SANCTIONED / releasedBy
    await page.unroute("**/*");
    await page.route("**/*", routes("sanctioned"));
    await open(page, `cad/${REF}`, '[data-release-posture="REQUIRED_AWAITING"]');
    await page.click('button:has-text("Trigger limit release")');
    await page.waitForSelector('[role="dialog"]');
    const d2 = (await text(page, '[role="dialog"]'))[0] ?? "";
    check(`${t} cad (built SANCTIONED): 2 of 3 cannot be utilised until released — the release makes the line usable`,
      d2.includes("2 of 3 nodes cannot be utilised until they are released. The release is what makes the line usable."), d2.slice(0, 300));
    await page.screenshot({ path: path.join(SHOTS, `cad-sanctioned-${width}.png`) });
    await page.click('[role="dialog"] button:has-text("Cancel")');
    await open(page, `limits/${REF}?cp=${CP}`, '[data-release-posture="REQUIRED_AWAITING"]');
    const l2 = (await text(page, "[data-release-posture]"))[0] ?? "";
    check(`${t} limits (built SANCTIONED): AWAITING RELEASE · 2 OF 3, SANCTIONED · 2, released by cad.maker`,
      /AWAITING RELEASE · 2 OF 3 SANCTIONED/.test(l2) && /SANCTIONED · 2/.test(l2) && /cad\.maker/.test(l2), l2.slice(0, 300));
    check(`${t} limits: no page overflow`, await noOverflow(page));
    await page.screenshot({ path: path.join(SHOTS, `limits-sanctioned-${width}.png`), fullPage: true });

    check(`${t} no page / console errors`, errors.length === 0, errors.slice(0, 4).join(" || "));
  } catch (e) {
    check(`${t} run completed`, false, String(e?.stack ?? e));
  } finally {
    await browser.close();
  }
}
console.log(`\ntruth_screens: ${pass} passed, ${fail} failed · screenshots in ${SHOTS}`);
process.exit(fail ? 1 : 0);
