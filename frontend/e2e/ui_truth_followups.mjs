#!/usr/bin/env node
/**
 * UI-truth follow-ups — browser checks (labels section 4k is the static half).
 *
 *   E2E_BASE_URL=http://127.0.0.1:5198 node frontend/e2e/ui_truth_followups.mjs [--widths=1460,390] [--ref=HLX-…]
 *
 * Needs the stack (gateway) and a Vite serving the UI. The deal is TRUTH_REF / --ref, else the first APPROVED
 * deal on the gateway. Its own reads are live; the reads named below are served from fixtures (page.route), so
 * the checks hold on any stack. NOTHING IS WRITTEN: after login every non-GET request to the gateway is aborted
 * and counted as a failure, except the one write the case-header check posts, which is fulfilled in the
 * browser and never reaches the gateway. Every dialog opened is cancelled.
 *
 *  (1) Risk Lab on an UNCONFIRMED override after sanction (rating CCC pending approval, model AA, decision #1
 *      DECIDED CONDITIONAL_APPROVE at AA): the RAG split, the Override stat and the Model stat say
 *      "Proposed (pending approval)", never "Grade of record" / AUTHORITATIVE / OF RECORD · UNCHANGED.
 *  (2) The case header re-reads after a write made off the Deal Workspace (Covenants · Run covenant tests,
 *      fulfilled in the browser): the header's validity read fires again.
 *  (3) Confirm dialogs state "This records … · Next: …" from the page: committee vote below quorum / at
 *      quorum / dissent (Committee Room + Cockpit), first route (Workspace), rating confirm (Workspace +
 *      Risk Lab), CAD complete, CAD limit release built ACTIVE vs SANCTIONED, drawdown authorise / release,
 *      and Spreading's confirm on a live unconfirmed spread when one is open to the signed-in actor.
 *  (4) Covenants: a covenant whose read carries updatedAt after the sanction reads CHANGED AFTER SANCTION with
 *      who and when; with no updatedAt on the read the card says changes are NOT STATED.
 */
import fs from "fs";
import os from "os";
import path from "path";
import { launch, login, GW, BASE } from "./e2e_common.mjs";

const arg = (k, d) => (process.argv.find((a) => a.startsWith(`--${k}=`)) || "").split("=")[1] || d;
const WIDTHS = arg("widths", "1460,390").split(",").map(Number);
const SHOTS = process.env.TRUTH_SHOTS || path.join(os.tmpdir(), "helix-ui-truth-followups");
fs.mkdirSync(SHOTS, { recursive: true });

let pass = 0, fail = 0, skip = 0;
const check = (n, ok, d = "") => {
  ok ? pass++ : fail++;
  console.log(`  ${ok ? "PASS" : "FAIL"}  ${n}${ok ? "" : "  " + String(d).slice(0, 700).replace(/\n/g, " | ")}`);
};
const skipped = (n, why) => { skip++; console.log(`  SKIP  ${n}  (${why})`); };
const getJson = async (p) => { const r = await fetch(GW + p); return r.ok ? r.json() : null; };

// ---- the deal and its fixtures ---------------------------------------------------------------
const apps = (await getJson("/origination/api/applications")) ?? [];
const deal = apps.find((a) => a.reference === (process.env.TRUTH_REF || arg("ref", "HLX-2026-BQS73W")))
  ?? apps.find((a) => a.status === "APPROVED");
if (!deal) { console.log("  ERROR no APPROVED deal on the gateway to base the fixtures on"); process.exit(1); }
const REF = deal.reference;
const live = (await getJson(`/risk/api/risk/${REF}`)) ?? {};
const liveFacs = (await getJson(`/origination/api/applications/${REF}/facilities`)) ?? [];
const FAC = liveFacs[0] ?? { id: 1, reference: "FAC-FIXTURE", facilityType: "TERM_LOAN", amount: 1e8, currency: deal.currency ?? "INR", primary: true };
const ratingId = Number(live?.rating?.id ?? 2) || 2;
const SANCTION_AT = "2026-01-10T09:00:00Z";
const unconfirmed = {
  ...live,
  rating: {
    ...(live.rating ?? { lgd: 0.25, ead: 1e8, scoreBreakdown: {} }), id: ratingId,
    modelGrade: "AA", finalGrade: "CCC", pd: 0.12, overridden: true, overriddenBy: "credit.committee", gradeMovedBy: "credit.committee",
    reasonCode: "MANAGEMENT_QUALITY", overrideNotchMovement: 5, confirmed: false, approvalRequired: true,
    approvalStatus: "PENDING_APPROVAL", requiredAuthority: "CREDIT_OFFICER",
  },
};
// A first route needs a priced deal ("Price the deal first" otherwise): when the live deal this suite borrows from
// carries no pricing of record, the fixture supplies a minimal one, so the check reads the route gate, not the book.
const PRICED = unconfirmed.pricing ?? { id: 1, applicationReference: REF, recommendedRate: 0.105, raroc: 0.18,
  hurdleRate: 0.15, currency: deal.currency ?? "INR", advisory: false };
const confirmed = { ...unconfirmed, pricing: PRICED, rating: { ...unconfirmed.rating, finalGrade: "AA", modelGrade: "AA", overridden: false, overriddenBy: null, gradeMovedBy: null, confirmed: true, approvalStatus: "APPROVED", confirmedBy: "credit.officer" } };
const liveDec = (await getJson(`/decision/api/decisions/${REF}`)) ?? {};
const sanction = {
  ...liveDec, id: 1, applicationReference: REF, finalGrade: "AA", status: "DECIDED", outcome: "CONDITIONAL_APPROVE",
  decidedBy: "COMMITTEE", decidedAt: SANCTION_AT, createdAt: "2026-01-10T08:00:00Z", conditions: [],
};
const pendingCommittee = {
  ...liveDec, id: 7, applicationReference: REF, finalGrade: "AA", status: "PENDING_APPROVAL", outcome: null, decidedBy: null,
  decidedAt: null, createdAt: "2026-02-01T08:00:00Z", committeeMode: true, decisionMode: "COMMITTEE", quorumRequired: 2,
  requiredAuthority: "CREDIT_COMMITTEE", routedBy: "credit.ops", approvalGateStageKey: "APPROVAL", conditions: [], deviations: [],
};
const gate = (approvals) => ({
  applicationReference: REF, stageKey: "APPROVAL", stageStatus: "PENDING", instanceStatus: "ACTIVE", armed: true, quorum: 2,
  approvals, dissents: 0, satisfied: false, excludedActor: "credit.ops", entryStamp: 1, slaDueAt: null, slaBreached: false,
  blockedReason: null,
  recordedApprovals: approvals ? [{ id: 11, instanceId: 1, stageKey: "APPROVAL", entryStamp: 1, approver: "cro", approverType: "HUMAN",
    approverRole: "BOARD_COMMITTEE", outcome: "APPROVE", approving: true, rationale: "fixture", conditions: [], superseded: false,
    decidedAt: "2026-02-02T09:00:00Z" }] : [],
});
const validity = {
  reference: REF, ratingId: ratingId - 1, confirmed: true, grade: "AA", pd: 0.001, anchorAt: "2026-01-09T09:00:00Z",
  validityMonths: 12, dueDate: "2027-01-09", graceDays: 14, escalationDays: 30, daysToExpiry: 48, expired: false, rung: null,
  masterType: "RATING_VALIDITY_POLICY", policyVersion: 1, policyRuleId: "corporate-annual", configured: true, note: "fixture",
  reviewItemId: null, reviewStatus: null,
};
const cov = (id, metric, createdAt, createdBy, extra = {}) => ({
  id, applicationReference: REF, covenantType: "FINANCIAL_MAINTENANCE", metric, operator: ">=", threshold: 1.25,
  testFrequency: "QUARTERLY", curePeriodDays: 30, breachSeverity: "MAJOR", onBreach: [], active: true, createdBy, createdAt, ...extra,
});
const covsPlain = [cov(901, "DSCR", "2026-01-10T08:30:00Z", "analyst.user"), cov(902, "NET_LEVERAGE", "2026-02-01T10:00:00Z", "analyst.user")];
const covsDated = [
  cov(901, "DSCR", "2026-01-10T08:30:00Z", "analyst.user", { updatedAt: "2026-03-01T12:00:00Z", updatedBy: "rm.user" }),
  cov(902, "NET_LEVERAGE", "2026-02-01T10:00:00Z", "analyst.user", { updatedAt: null, updatedBy: null }),
  cov(903, "CURRENT_RATIO", "2026-01-09T08:00:00Z", "analyst.user", { updatedAt: "2026-01-09T08:00:00Z", updatedBy: "analyst.user" }),
];
const cadCase = (status) => ({ id: 999901, applicationRef: REF, counterpartyName: deal.counterpartyName, cpType: "NEW", status,
  checklistKey: "FIXTURE", createdBy: "cad.officer", createdAt: "2026-01-11T09:00:00Z" });
const releaseStatus = {
  active: { applicationRef: REF, totalNodes: 3, releaseRequiredNodes: 0, awaitingRelease: 0, released: false, byStatus: { ACTIVE: 3 }, releasedBy: [] },
  sanctioned: { applicationRef: REF, totalNodes: 3, releaseRequiredNodes: 3, awaitingRelease: 2, released: false, byStatus: { ACTIVE: 1, SANCTIONED: 2 }, releasedBy: ["cad.maker"] },
};
const drawdowns = [
  { id: 990001, applicationReference: REF, facilityRef: FAC.reference, drawdownNo: 1, amount: 1000000, currency: FAC.currency, status: "DRAFT",
    purpose: "fixture", requestedBy: "rm.user", requestedAt: "2026-03-01T09:00:00Z" },
  { id: 990002, applicationReference: REF, facilityRef: FAC.reference, drawdownNo: 2, amount: 2000000, currency: FAC.currency, status: "AUTHORIZED",
    purpose: "fixture", requestedBy: "rm.user", requestedAt: "2026-03-01T09:00:00Z", authorizedBy: "ops.user", authorizedAt: "2026-03-02T09:00:00Z" },
];

// The scenario a page is opened under; the route handler reads it on every request.
let S = {};
const writes = [];
let fakeWrites = 0;
const JSON_H = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*" };
async function handler(route) {
  const req = route.request();
  const u = new URL(req.url());
  const gwHost = new URL(GW).host;
  const toGateway = u.host === gwHost;
  if (req.method() === "OPTIONS" && toGateway) return route.fulfill({ status: 204, headers: JSON_H });
  if (toGateway && req.method() !== "GET") {
    if (S.fakeWrite && S.fakeWrite.test(u.pathname)) {
      fakeWrites++;
      return route.fulfill({ status: 200, contentType: "application/json", headers: JSON_H, body: "[]" });
    }
    writes.push(`${req.method()} ${u.pathname}`);
    return route.abort();
  }
  if (toGateway && req.method() === "GET") {
    const fx = S.fixtures ?? {};
    if (Object.prototype.hasOwnProperty.call(fx, u.pathname)) {
      const v = fx[u.pathname];
      if (v && v.__status) return route.fulfill({ status: v.__status, contentType: "application/json", headers: JSON_H, body: JSON.stringify({ message: "fixture: none" }) });
      return route.fulfill({ status: 200, contentType: "application/json", headers: JSON_H, body: JSON.stringify(v) });
    }
  }
  return route.continue();
}
const base = (over = {}) => ({
  [`/risk/api/risk/${REF}`]: unconfirmed,
  [`/decision/api/decisions/${REF}`]: sanction,
  [`/decision/api/decisions/${REF}/history`]: [sanction],
  "/risk/api/rating-review/validity": validity,
  [`/decision/api/decisions/${REF}/covenants`]: covsPlain,
  [`/decision/api/decisions/${REF}/covenants/tests`]: [],
  [`/decision/api/covenants/tracking/${REF}`]: [],
  [`/limits/api/limits/by-application/${REF}/release-status`]: releaseStatus.active,
  ...over,
});

const text = (page, sel) => page.$$eval(sel, (els) => els.map((e) => e.textContent?.replace(/\s+/g, " ").trim() ?? ""));
const noOverflow = async (page) => page.evaluate(() => document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth + 1);
async function open(page, hash, waitFor) {
  await page.goto(`${BASE}/#/${hash}`, { waitUntil: "domcontentloaded" });
  await page.reload({ waitUntil: "domcontentloaded" }); // a same-hash goto would keep the previous reads
  if (waitFor) await page.waitForSelector(waitFor, { timeout: 25000 });
  await page.waitForTimeout(900);
}
async function tab(page, label) {
  await page.click(`[role="tab"]:has-text("${label}")`);
  await page.waitForTimeout(700);
}
/** Click `btn`, read the dialog's consequence line, cancel. Returns { dialog, consequence } or null. */
async function dialogOf(page, btn, t, name) {
  const b = typeof btn === "string" ? page.locator(btn).first() : btn;
  if (!(await b.count())) { check(`${t} ${name}: the button is on screen`, false, "not found"); return null; }
  if (await b.isDisabled()) { check(`${t} ${name}: the button is enabled`, false, "disabled"); return null; }
  await b.scrollIntoViewIfNeeded();
  await b.click();
  await page.waitForSelector('[role="dialog"]', { timeout: 8000 });
  const dialog = (await text(page, '[role="dialog"]'))[0] ?? "";
  const consequence = (await text(page, '[role="dialog"] [data-consequence]'))[0] ?? "";
  await page.screenshot({ path: path.join(SHOTS, `${name.replace(/[^\w]+/g, "-")}-${t.slice(1)}.png`) });
  await page.click('[role="dialog"] button:has-text("Cancel"), [role="dialog"] button:has-text("Keep it")');
  await page.waitForSelector('[role="dialog"]', { state: "detached", timeout: 8000 });
  return { dialog, consequence };
}
const states = (c, ...needles) => c && /This records/.test(c) && /Next:/.test(c) && needles.every((n) => c.includes(n));

console.log(`ui_truth_followups: deal ${REF} · facility ${FAC.reference} · ${BASE} → ${GW}`);
for (const width of WIDTHS) {
  const { browser, page } = await launch({ width, height: 900 });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource|net::ERR_FAILED/.test(m.text())) errors.push(m.text()); });
  const t = `@${width}`;
  try {
    await login(page);
    await page.route("**/*", handler);

    // (1) Risk Lab: RAG split, Override stat, Model stat on an unconfirmed override after sanction
    S = { fixtures: base() };
    await open(page, `risklab/${REF}`, '#tabpanel-rating [data-grade="current"]');
    await tab(page, "RAG overlay");
    const split = (await text(page, "#tabpanel-rag .gov-pane.auth"))[0] ?? "";
    check(`${t} risklab RAG: the authoritative pane says Proposed (pending approval), not Grade of record / AUTHORITATIVE`,
      /Proposed \(pending approval\)/.test(split) && /DETERMINISTIC · PENDING APPROVAL/.test(split) && /UNCHANGED BY THE OVERLAY/.test(split)
      && /CCC/.test(split) && /OVERRIDE · PENDING APPROVAL/.test(split)
      && !/Grade of record/.test(split) && !/AUTHORITATIVE/.test(split) && !/OF RECORD · UNCHANGED/.test(split), split);
    await tab(page, "Override");
    const ostats = await text(page, "#tabpanel-override .stat");
    check(`${t} risklab Override: the grade stat is Proposed (pending approval) CCC, no 'Grade of record'`,
      ostats.some((s) => s.startsWith("Proposed (pending approval)") && /CCC/.test(s)) && !ostats.some((s) => s.startsWith("Grade of record")),
      ostats.join(" | "));
    const onote = (await text(page, "#tabpanel-override"))[0] ?? "";
    check(`${t} risklab Override: applying re-opens approval (no 'moves the grade of record')`,
      /Applying re-opens the rating for approval/.test(onote) && !/Applying moves the grade of record/.test(onote), onote.slice(0, 300));
    await tab(page, "Model");
    const mpanel = (await text(page, "#tabpanel-model"))[0] ?? "";
    const mstats = await text(page, "#tabpanel-model .stat");
    if (mstats.length) {
      check(`${t} risklab Model: the grade stat follows the rating's state (Proposed, UNCHANGED BY THE MODEL), no 'Grade of record'`,
        mstats.some((s) => s.startsWith("Proposed (pending approval)") && /UNCHANGED BY THE MODEL/.test(s)) && !mstats.some((s) => s.startsWith("Grade of record")),
        mstats.join(" | "));
    } else {
      skipped(`${t} risklab Model stat`, `no scoring model resolved for ${REF}: ${mpanel.slice(0, 120)}`);
    }
    check(`${t} risklab: no page overflow`, await noOverflow(page));
    await page.screenshot({ path: path.join(SHOTS, `risklab-model-${width}.png`), fullPage: true });

    // (3) Risk Lab Approve score: next owner from the deal's routing (decision #1 already DECIDED on AA)
    await tab(page, "Rating & scorecard");
    const approve = page.locator('#tabpanel-rating button:has-text("Approve score")').first();
    if ((await approve.count()) && !(await approve.isDisabled())) {
      const r = await dialogOf(page, approve, t, "risklab approve score");
      check(`${t} risklab Approve score: records CCC as the rating of record; next says nothing re-decides decision #1 (AA)`,
        states(r?.consequence, "grade CCC as the confirmed rating of record", "Nothing re-decides decision #1", "on grade AA"), r?.consequence);
    } else {
      skipped(`${t} risklab Approve score dialog`, "the gate is blocked for the signed-in actor");
    }

    // (2) the case header re-reads after a write made off the Deal Workspace
    S = { fixtures: base(), fakeWrite: new RegExp(`^/decision/api/decisions/${REF}/covenants/test$`) };
    await open(page, `covenants/${REF}`, "[data-case-facts]");
    let reads = 0;
    const onReq = (req) => { if (req.method() === "GET" && new URL(req.url()).pathname === "/risk/api/rating-review/validity") reads++; };
    page.on("request", onReq);
    await page.waitForTimeout(600);
    reads = 0;
    const fw = fakeWrites;
    await page.click('button:has-text("Run covenant tests")');
    await page.waitForTimeout(2000);
    page.off("request", onReq);
    check(`${t} case header: a covenant-test write on Covenants (fulfilled in the browser) re-reads the header (validity GET after it)`,
      fakeWrites === fw + 1 && reads >= 1, `fake writes ${fakeWrites - fw}, validity reads after the write ${reads}`);

    // (4) Covenants: changes after sanction — NOT STATED without updatedAt, CHANGED AFTER SANCTION with it
    const notStated = (await text(page, '[data-covenant-changes="not-stated"]'))[0] ?? "";
    check(`${t} covenants (no updatedAt on the read): changes after sanction are NOT STATED`, /NOT STATED/.test(notStated), notStated);
    S = { fixtures: base({ [`/decision/api/decisions/${REF}/covenants`]: covsDated }) };
    await open(page, `covenants/${REF}`, '[data-chip="changed-after-sanction"]');
    const changed = await text(page, '[data-chip="changed-after-sanction"]');
    const added = await text(page, '[data-chip="added-after-sanction"]');
    check(`${t} covenants (updatedAt on the read): DSCR CHANGED AFTER SANCTION by rm.user; NET_LEVERAGE stays ADDED; CURRENT_RATIO unmarked`,
      changed.length === 1 && /by rm\.user/.test(changed[0]) && added.length === 1
      && (await page.locator('[data-covenant-changes="not-stated"]').count()) === 0, `${changed.join(" | ")} / ${added.join(" | ")}`);
    check(`${t} covenants: no page overflow`, await noOverflow(page));
    await page.screenshot({ path: path.join(SHOTS, `covenants-changed-${width}.png`), fullPage: true });

    // (3) Committee Room: a vote below quorum, at quorum, and a dissent
    S = { fixtures: base({
      [`/decision/api/decisions/${REF}`]: pendingCommittee, [`/decision/api/decisions/${REF}/history`]: [pendingCommittee, sanction],
      [`/workflow/api/workflow/instances/${REF}/approval-gates/APPROVAL`]: gate(0),
      [`/decision/api/decisions/${REF}/votes`]: [], [`/workflow/api/workflow/instances/${REF}/approval-gates/APPROVAL/history`]: [],
    }) };
    await open(page, `committee/${REF}`, 'text=Cast a committee vote');
    let r = await dialogOf(page, page.locator('.card:has-text("Cast a committee vote") button:has-text("Approve")').first(), t, "committee vote below quorum");
    check(`${t} committee (0 of 2): an approving vote alone records no decision; next = the other members`,
      states(r?.consequence, "The round then reads 1 of 2 approving", "a vote alone records no decision", "1 more approving vote needed"), r?.consequence);
    r = await dialogOf(page, page.locator('.card:has-text("Cast a committee vote") button:has-text("Decline")').first(), t, "committee dissent");
    check(`${t} committee: a Decline is a dissent that does not count toward the quorum and records no decision`,
      states(r?.consequence, "as a dissent on the committee record", "does not count toward the quorum (0 of 2 approving)", "stays pending approval"), r?.consequence);
    S.fixtures[`/workflow/api/workflow/instances/${REF}/approval-gates/APPROVAL`] = gate(1);
    await open(page, `committee/${REF}`, 'text=Cast a committee vote');
    r = await dialogOf(page, page.locator('.card:has-text("Cast a committee vote") button:has-text("Approve")').first(), t, "committee vote at quorum");
    check(`${t} committee (1 of 2): the approving vote that meets the quorum records the committee's decision; next = CAD`,
      states(r?.consequence, "The round reads 1 of 2 approving, so if the engine accepts this vote it meets the quorum", "the deal is sanctioned", "CAD · documentation checklist"), r?.consequence);
    check(`${t} committee: no page overflow`, await noOverflow(page));

    // (3) Decision Cockpit: the same vote from the decision bar reads the round itself
    await open(page, `cockpit/${REF}`, ".dc-actionbar");
    r = await dialogOf(page, page.locator('.dc-actionbar button:has-text("Approve")').first(), t, "cockpit vote at quorum");
    check(`${t} cockpit (committee, 1 of 2): the vote dialog says it meets the quorum and records the decision`,
      states(r?.consequence, "if the engine accepts this vote it meets the quorum"), r?.consequence);

    // (3) Deal Workspace: rating confirm (unconfirmed) and the first route (no decision yet, confirmed rating)
    S = { fixtures: base() };
    await open(page, `workspace/${REF}`, "#ws-rating");
    const confirmBtn = page.locator('#ws-rating button:has-text("Confirm rating")').first();
    if ((await confirmBtn.count()) && !(await confirmBtn.isDisabled())) {
      r = await dialogOf(page, confirmBtn, t, "workspace confirm rating");
      check(`${t} workspace Confirm rating: 'Proposed grade CCC … (pending approval)', records the rating of record, next names decision #1`,
        /Proposed grade CCC/.test(r?.dialog ?? "") && !/Grade of record CCC/.test(r?.dialog ?? "")
        && states(r?.consequence, "grade CCC as the confirmed rating of record", "Nothing re-decides decision #1"), `${r?.dialog?.slice(0, 200)} // ${r?.consequence}`);
    } else {
      skipped(`${t} workspace Confirm rating dialog`, "the gate is blocked for the signed-in actor");
    }
    S = { fixtures: base({
      [`/risk/api/risk/${REF}`]: confirmed,
      [`/decision/api/decisions/${REF}`]: { __status: 404 }, [`/decision/api/decisions/${REF}/history`]: [],
    }) };
    await open(page, `workspace/${REF}`, "#ws-approval");
    r = await dialogOf(page, page.locator('#ws-approval button:has-text("Route for approval")').first(), t, "workspace first route");
    check(`${t} workspace first route: opens a confirm stating a NEW pending decision in the matrix currency, committee quorum ≥ 2`,
      /Route for approval\?/.test(r?.dialog ?? "")
      && states(r?.consequence, "a credit decision, pending approval, routed in your name", "DoA matrix currency", "quorum of at least 2", "The DoA authority the routing resolves"),
      r?.consequence);
    check(`${t} workspace: no page overflow`, await noOverflow(page));

    // (3) CAD: complete; limit release built ACTIVE vs SANCTIONED
    const cadFx = (status, posture) => base({
      "/decision/api/cad/cases": [cadCase(status)],
      [`/decision/api/cad/cases/999901`]: { cadCase: cadCase(status), items: [], deviations: [] },
      [`/decision/api/cad/cases/999901/doc-verifications`]: [],
      [`/limits/api/limits/by-application/${REF}/release-status`]: releaseStatus[posture],
    });
    S = { fixtures: cadFx("IN_PROGRESS", "active") };
    await open(page, `cad/${REF}`, "[data-release-posture]");
    r = await dialogOf(page, page.locator('button:has-text("Complete checklist")').first(), t, "cad complete");
    check(`${t} cad Complete checklist: records COMPLETED, refused unless complied / waived; next a CAD checker not a maker`,
      states(r?.consequence, "the CAD case as COMPLETED", "complied or waived", "not a maker of this case"), r?.consequence);
    S = { fixtures: cadFx("COMPLETED", "active") };
    await open(page, `cad/${REF}`, '[data-release-posture="NOT_REQUIRED"]');
    r = await dialogOf(page, page.locator('button:has-text("Trigger limit release")').first(), t, "cad release active");
    check(`${t} cad release (built ACTIVE): the consequence says release is NOT required — not 'become utilisable'`,
      states(r?.consequence, "release is NOT required for this deal", "built ACTIVE") && !/become utilisable/.test(r?.consequence ?? ""), r?.consequence);
    S = { fixtures: cadFx("COMPLETED", "sanctioned") };
    await open(page, `cad/${REF}`, '[data-release-posture="REQUIRED_AWAITING"]');
    r = await dialogOf(page, page.locator('button:has-text("Trigger limit release")').first(), t, "cad release sanctioned");
    check(`${t} cad release (built SANCTIONED): release is required; 2 of 3 nodes await it`,
      states(r?.consequence, "release is required here", "2 of 3 nodes await release"), r?.consequence);
    check(`${t} cad: no page overflow`, await noOverflow(page));

    // (3) Disbursement: authorise / release
    S = { fixtures: base({
      [`/origination/api/applications/${REF}/facilities`]: [FAC],
      [`/decision/api/disbursement/${REF}`]: drawdowns,
      [`/limits/api/limits/by-application/${REF}/release-status`]: releaseStatus.sanctioned,
    }) };
    await open(page, `disbursement/${REF}`, "[data-release-posture]");
    await page.waitForSelector('button:has-text("Authorize…")', { timeout: 15000 }).catch(() => {});
    r = await dialogOf(page, page.locator('button:has-text("Authorize…")').first(), t, "drawdown authorize");
    check(`${t} disbursement Authorize: CP gate checked, nothing booked yet; next a third person releases`,
      states(r?.consequence, "your authorisation of drawdown #1", "checks the CP gate", "nothing is booked on the limit ledger yet", "a third person"), r?.consequence);
    r = await dialogOf(page, page.locator('button:has-text("Release…")').first(), t, "drawdown release");
    check(`${t} disbursement Release: booked as utilisation; refused while SANCTIONED nodes await release`,
      states(r?.consequence, "the release of drawdown #2", "booked as utilisation", `refuses it if ${FAC.reference}'s node is still SANCTIONED (2 of 3 nodes`), r?.consequence);
    check(`${t} disbursement: no page overflow`, await noOverflow(page));

    // (3) Spreading: a live unconfirmed spread open to the signed-in actor (no fixture; skipped if none)
    S = { fixtures: {} };
    const candidates = apps.filter((a) => a.spreadConfirmed === false && a.status === "SPREADING").slice(0, 6);
    let spreadDone = false;
    for (const a of candidates) {
      await open(page, `spreading/${a.reference}`, null);
      await page.waitForTimeout(1500);
      const b = page.locator('button:has-text("Confirm spread")').first();
      if ((await b.count()) && !(await b.isDisabled())) {
        r = await dialogOf(page, b, t, "spreading confirm");
        check(`${t} spreading Confirm spread (${a.reference}): records the financials of record; next the rating`,
          states(r?.consequence, "the spread as the financials of record", "rate the deal on the confirmed spread"), r?.consequence);
        spreadDone = true;
        break;
      }
    }
    if (!spreadDone) skipped(`${t} spreading Confirm spread dialog`, `no unconfirmed spread open to the actor among ${candidates.map((a) => a.reference).join(", ") || "none"}`);

    check(`${t} no write left the browser`, writes.length === 0, writes.join(" | "));
    check(`${t} no page / console errors`, errors.length === 0, errors.slice(0, 4).join(" || "));
  } catch (e) {
    check(`${t} run completed`, false, String(e?.stack ?? e));
  } finally {
    await browser.close();
  }
}
console.log(`\nui_truth_followups: ${pass} passed, ${fail} failed, ${skip} skipped · screenshots in ${SHOTS}`);
process.exit(fail ? 1 : 0);
