#!/usr/bin/env node
/**
 * case-rules-selftest — the case navigator's pure rules, table-driven (docs/CASE-NAV-PLAN.md §11).
 *
 *   node frontend/scripts/case-rules-selftest.mjs        (npm run case:selftest; plain node 22, no flags)
 *
 * It imports the dependency-free sources directly (node strips their types): case-rules.ts,
 * case-stages.ts, role-scope.ts and authz.ts, and builds a REAL Viewer from authz + role-scope, so a
 * stance asserted here is the stance the UI computes. It covers every §5.4 cell it can state, the pill,
 * the readiness rows, every §7.1 step it can reach, the viewer stances (YOU / YOU_SCOPE / WAITING /
 * UNKNOWN / CLOSED / NONE, router self-vote, maker complete, requester authorise, see-all without the
 * role), resolveNavMode (collections → case, per-actor precedence), the stage partition (75 registry keys
 * + 5 hubs, each exactly once) and the "no runtime import" rule on the two pure files.
 *
 * Exit 0 when every case passes and at least MIN_CASES ran; 1 otherwise.
 */
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(HERE, "..", "src");
const MIN_CASES = 60;

process.removeAllListeners("warning"); // node's ExperimentalWarning for type stripping is not a failure
const R = await import(path.join(SRC, "case-rules.ts"));
const S = await import(path.join(SRC, "case-stages.ts"));
const RS = await import(path.join(SRC, "role-scope.ts"));
const AZ = await import(path.join(SRC, "authz.ts"));

let pass = 0, fail = 0;
const t = (name, cond, detail = "") => {
  if (cond) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}${detail ? `  — ${detail}` : ""}`); }
};

/* ------------------------------------------------------------------ the registry (parsed, like e2e_common) */
const screensSrc = fs.readFileSync(path.join(SRC, "screens.ts"), "utf8");
const REG = [];
const re = /\bS\(\s*"([\w-]+)",\s*"([^"]+)",\s*"([^"]+)",\s*(\w+),\s*"([\w-]+)",[\s\S]*?\)(?=,\s*\n)/g;
for (let m; (m = re.exec(screensSrc));) REG.push({ key: m[1], label: m[2], group: m[3], scopeIdent: m[4], context: m[5], nav: !/nav:\s*false/.test(m[0]) });
const META = Object.fromEntries(REG.map((s) => [s.key, { ...s, scopeGroup: RS[s.scopeIdent] }]));

/* ------------------------------------------------------------------ a real Viewer */
function viewer(actor, roles, { scopeAdd = [], scopeDrop = [] } = {}) {
  const ws = RS.resolveWorkspace(actor, roles, {});
  const canOpen = (key) => {
    if (scopeAdd.includes(key)) return true;
    if (scopeDrop.includes(key)) return false;
    const m = META[key];
    if (!m) return false;
    if (!m.nav) return true;
    return RS.isNavItemInScope(ws, m.scopeGroup, key);
  };
  return {
    actor, roles, lanes: RS.personasFor(actor, roles), canOpen, labelOf: (k) => META[k]?.label ?? k,
    holdsAny: (set) => roles.some((r) => set.includes(String(r).toUpperCase())),
    meets: (a) => AZ.meetsAuthority(roles, a),
    atLeast: (min) => AZ.canRole(min, roles),
    same: (a, b) => AZ.sameActor(a, b),
  };
}

/* ------------------------------------------------------------------ fact builders */
const okf = (v) => ({ s: "ok", v });
const FAILED = (e = "HTTP 500") => ({ s: "failed", error: e });
const deal = (status = "SPREADING", extra = {}) => okf({ reference: "HLX-T", status, counterpartyRef: "CP-T", counterpartyName: "Test Co", ...extra });
const dec = (o = {}) => okf({
  id: 7, status: "PENDING_APPROVAL", outcome: null, requiredAuthority: "CREDIT_OFFICER", committeeMode: false, quorumRequired: null,
  requireCoiAttestation: false, routedBy: "credit.ops", decidedBy: null, deciderRole: null, decidedAt: null, createdAt: "2026-11-01T00:00:00Z",
  finalGrade: "A", decisionMode: "SINGLE_SIGNATORY", committeeLabel: null, ruleApplied: "r", doaPackCode: "p", doaPackVersion: 1,
  approvalGateStageKey: "APPROVAL", deviations: 0, conditions: 0, hasRoutingBasis: true, facilityCount: 2, ...o,
});
const sanctionDec = (o = {}) => dec({ status: "DECIDED", outcome: "APPROVE", decidedBy: "credit.officer", decidedAt: "2026-11-02T00:00:00Z", ...o });
const env = (mainLine = 2, basis = "SINGLE_CURRENCY", reason = null) => okf({ mainLine, facilityRefs: Array.from({ length: mainLine }, (_, i) => `FAC-${i}`), totalProposedBasis: basis, totalProposedReason: reason, currency: "INR" });
const ana = (periods, confirmed, simulated = 0) => okf({ periods, simulatedCells: simulated, spreadConfirmed: confirmed });
const rating = (o = {}) => ({ id: 3, finalGrade: "A", modelGrade: "A", confirmed: true, approvalStatus: null, requiredAuthority: null, overridden: false, ...o });
const summary = (r, capital = true, pricing = true) => okf({ rating: r, capital: capital ? { rwa: 1, capitalRequired: 1 } : null, pricing: pricing ? { raroc: 0.2, hurdleRaroc: 0.15, belowHurdle: false } : null });
const cad = (status, o = {}) => okf({ id: 4, status, createdBy: "cad.maker", mandatoryTotal: 5, mandatoryResolved: 5, pendingDeviations: [], viewError: null, ...o });
const rel = (posture, o = {}) => okf({ posture, totalNodes: 4, active: posture === "REQUIRED_AWAITING" ? 1 : 4, awaitingRelease: posture === "REQUIRED_AWAITING" ? 3 : 0, releasedBy: [], meaning: `meaning of ${posture}`, ...o });
const dd = (status, o = {}) => ({ id: 11, drawdownNo: 1, status, facilityRef: "FAC-0", amount: 100, currency: "INR", requestedBy: "credit.ops", authorizedBy: status === "DRAFT" ? null : "credit.officer", milestoneSequence: null, ...o });

/** A ready-to-route case (stages 1–2 done, nothing routed). */
function base(o = {}) {
  return { ...R.emptyFacts("HLX-T"), deal: deal(), envelope: env(), documents: okf({ count: 2 }), analysis: ana(2, true), summary: summary(rating()),
    structure: { s: "none" }, counterparty: okf({ reference: "CP-T", kycStatus: "VERIFIED", groupId: null, verifiedAt: null }), ...o };
}
/** A sanctioned case with the post-sanction reads present. */
function post(o = {}) {
  return base({ deal: deal("APPROVED"), decision: sanctionDec(), cad: { s: "none" }, release: rel("NO_TREE", { totalNodes: 0, active: 0 }),
    drawdowns: okf([]), perfection: okf({ total: 0, byStatus: {} }), cpGates: okf({ gates: [], notRead: 0, failed: [] }),
    covenants: okf({ count: 0, addedAfterSanction: 0, changedAfterSanction: 0 }), schedules: okf([]), mer: okf([]), collections: okf([]), ratingReviews: okf([]), ...o });
}
const run = (f) => { const cs = R.deriveCase(f); const steps = R.nextSteps(f, cs); return { cs, steps, s: Object.fromEntries(cs.stages.map((x) => [x.key, x])), rd: Object.fromEntries(cs.readiness.map((x) => [x.key, x])), first: steps[0] }; };

/* ================================================================== 1. the stage map and the registry */
console.log("\n== 1. stage map and registry partition ==");
t("STAGE_ORDER equals case-stages STAGES order", JSON.stringify(R.STAGE_ORDER) === JSON.stringify(S.STAGES.map((x) => x.key)));
t("stage labels agree between the two pure files", S.STAGES.every((x) => R.STAGE_LABELS[x.key] === x.label));
const regKeys = REG.map((s) => s.key);
const nonHub = regKeys.filter((k) => !S.isHubKey(k));
t("the registry parses 75 screens + 5 hubs", nonHub.length === 75 && regKeys.length === 80, `${nonHub.length} + ${regKeys.length - nonHub.length}`);
t("every registry key appears in the registry exactly once", new Set(regKeys).size === regKeys.length);
t("JOURNEY names exactly the registry keys (each once)", JSON.stringify([...regKeys].sort()) === JSON.stringify(Object.keys(S.JOURNEY).sort()),
  `missing ${regKeys.filter((k) => !(k in S.JOURNEY))} · extra ${Object.keys(S.JOURNEY).filter((k) => !regKeys.includes(k))}`);
const count = (p) => nonHub.filter((k) => S.JOURNEY[k] === p).length;
t("places: request 6 · evidence 10 · review 8 · release 8 · monitoring 7 · mywork 3 · modules 31 · shell 2",
  [count("request"), count("evidence"), count("review"), count("release"), count("monitoring"), count("mywork"), count("modules"), count("shell")].join(",") === "6,10,8,8,7,3,31,2",
  ["request", "evidence", "review", "release", "monitoring", "mywork", "modules", "shell"].map(count).join(","));
t("39 stage-mapped keys", S.stageMappedKeys().length === 39, String(S.stageMappedKeys().length));
t("CASE_GROUP is the literal \"Case\" and every hub sits in it", S.CASE_GROUP === "Case" && S.STAGES.every((x) => META[x.hubKey]?.group === "Case"));
t("every hub maps to its own stage, context deal, scope Overview", S.STAGES.every((x) => S.JOURNEY[x.hubKey] === x.key && META[x.hubKey].context === "deal" && META[x.hubKey].scopeGroup === RS.GROUP_OVERVIEW));
t("every stage tab's place is its stage (Deal Workspace case-wide, last)", S.STAGES.every((x) => x.tabs.every((tb) => (S.CASE_WIDE.has(tb.key) ? true : S.JOURNEY[tb.key] === x.key)) && x.tabs[x.tabs.length - 1].key === "workspace"));
t("every stage-mapped key is a tab of its stage", S.stageMappedKeys().every((k) => S.STAGES.find((x) => x.key === S.JOURNEY[k]).tabs.some((tb) => tb.key === k)));
t("decision surface first: Review opens with cockpit; Release with cad; Monitoring with covenants",
  S.stageDef("review").tabs[0].key === "cockpit" && S.stageDef("release").tabs[0].key === "cad" && S.stageDef("monitoring").tabs[0].key === "covenants");
const tabs = (st, fl) => S.stageTabs(st, fl).map((x) => x.key);
t("syndication tabs hidden only on a stated non-syndicated structure", !tabs("request", { syndicated: false, committeeMode: null, coiRequired: null }).includes("syndication")
  && tabs("request", S.UNKNOWN_TAB_FLAGS).includes("syndicationim"));
t("committee tab hidden only when committeeMode === false", !tabs("review", { syndicated: null, committeeMode: false, coiRequired: null }).includes("committee")
  && tabs("review", { syndicated: null, committeeMode: null, coiRequired: null }).includes("committee"));
t("coi hidden only when BOTH requireCoiAttestation and committeeMode are false", !tabs("review", { syndicated: null, committeeMode: false, coiRequired: false }).includes("coi")
  && tabs("review", { syndicated: null, committeeMode: true, coiRequired: false }).includes("coi") && tabs("review", { syndicated: null, committeeMode: false, coiRequired: null }).includes("coi"));
for (const f of ["case-rules.ts", "case-stages.ts"]) {
  const src = fs.readFileSync(path.join(SRC, f), "utf8");
  t(`${f} has no runtime import (import type only)`, !/^import (?!type )/m.test(src));
}

/* ================================================================== 2. stage rules, pill, readiness */
console.log("\n== 2. stage rules (§5.4), pill (§5.5), readiness (§8) ==");
{
  const r = run(base({ envelope: env(0), documents: okf({ count: 0 }), analysis: ana(0, false), summary: summary(null, false, false) }));
  t("fresh deal: request IN_PROGRESS (no facility), evidence NOT_STARTED", r.s.request.status === "IN_PROGRESS" && r.s.evidence.status === "NOT_STARTED", `${r.s.request.status} ${r.s.evidence.status}`);
  t("fresh deal: review NOT_STARTED, release/monitoring OPENS AFTER SANCTION", r.s.review.status === "NOT_STARTED" && r.s.release.label === "OPENS AFTER SANCTION" && r.s.monitoring.status === "NOT_STARTED");
  t("fresh deal: active request, pill PREPARATION", r.cs.active === "request" && r.cs.pill.state === "PREPARATION", `${r.cs.active} ${r.cs.pill.state}`);
  t("fresh deal: readiness request NOT_MET with the routing sentence", r.rd.request.state === "NOT_MET" && /routing counts the requested amount/.test(r.rd.request.reason));
  t("fresh deal: next action addFacility, by convention", r.first.key === "addFacility" && r.first.owner.kind === "CONVENTION");
}
{
  const r = run(base({ envelope: env(2, "FX_UNAVAILABLE", "no INR rate for USD") }));
  t("FX_UNAVAILABLE: request BLOCKED quoting the code and reason", r.s.request.status === "BLOCKED" && r.s.request.code === "FX_UNAVAILABLE" && /no INR rate/.test(r.s.request.detail));
  t("FX_UNAVAILABLE: readiness request BLOCKED", r.rd.request.state === "BLOCKED");
  t("FX_UNAVAILABLE: next action fxUnknown blockedBy FX_UNAVAILABLE", r.first.key === "fxUnknown" && r.first.blockedBy?.code === "FX_UNAVAILABLE");
}
{
  const r = run(base({ envelope: FAILED() }));
  t("envelope failed on an unrouted deal: request NOT_STATED naming the envelope", r.s.request.status === "NOT_STATED" && /deal envelope/.test(r.s.request.detail));
  t("envelope failed: the next action is not stated (never guessed)", r.first.key === "notStated" && /deal envelope/.test(r.first.headline));
}
{
  const r = run(base({ analysis: ana(2, false), summary: summary(null, false, false) }));
  t("unconfirmed spread: evidence IN_PROGRESS naming SPREAD_NOT_CONFIRMED", r.s.evidence.status === "IN_PROGRESS" && /SPREAD_NOT_CONFIRMED/.test(r.s.evidence.detail));
  t("unconfirmed spread: readiness evidence NOT_MET code SPREAD_NOT_CONFIRMED", r.rd.evidence.state === "NOT_MET" && r.rd.evidence.code === "SPREAD_NOT_CONFIRMED");
  t("unconfirmed spread: next action confirmSpread (credit, by convention)", r.first.key === "confirmSpread" && r.first.owner.lanes.includes("CREDIT"));
  t("pill APPRAISAL while evidence is open", r.cs.pill.state === "APPRAISAL");
}
{
  const r = run(base({ analysis: ana(2, false, 3), summary: summary(null, false, false) }));
  t("SIMULATED cells: evidence BLOCKED SIMULATED_SPREAD", r.s.evidence.status === "BLOCKED" && r.s.evidence.code === "SIMULATED_SPREAD");
  t("SIMULATED cells: readiness evidence BLOCKED", r.rd.evidence.state === "BLOCKED");
  t("SIMULATED cells: next action simulatedSpread blockedBy SIMULATED_SPREAD", r.first.key === "simulatedSpread" && r.first.blockedBy?.code === "SIMULATED_SPREAD");
}
{
  const r = run(base({ analysis: FAILED() }));
  t("analysis failed: evidence NOT_STATED naming the spread", r.s.evidence.status === "NOT_STATED" && /spread/.test(r.s.evidence.detail));
}
{
  const r = run(base());
  t("ready to route: evidence DONE, review NOT_STARTED", r.s.evidence.status === "DONE" && r.s.review.status === "NOT_STARTED");
  t("ready to route: pill READY_FOR_REVIEW, active review", r.cs.pill.state === "READY_FOR_REVIEW" && r.cs.active === "review", `${r.cs.pill.state} ${r.cs.active}`);
  t("ready to route: readiness evidence MET, RATING_STALE note present", r.rd.evidence.state === "MET" && r.rd.evidence.facts.some((x) => /RATING_STALE/.test(x.note ?? "")));
  t("ready to route, no proposal: next action proposal, then route", r.steps[0].key === "proposal" && R.nextSteps(base({ proposals: okf({ count: 1, latestVersion: 1 }) }), R.deriveCase(base()))[0].key === "route");
}
{
  const r = run(base({ summary: summary(rating({ confirmed: false, approvalStatus: "PENDING_APPROVAL", requiredAuthority: "CRO" })),
    tasks: okf([{ taskRef: "T1", taskType: "RATING_APPROVAL", status: "OPEN", assignee: null, createdBy: "analyst.user", subjectType: "Rating", queueKey: null, payload: { requiredAuthority: "CREDIT_COMMITTEE" }, reworkCycle: 0, dueAt: null, slaBreached: false }]) }));
  t("rating pending approval: evidence waits on the rating's authority", r.s.evidence.waitingOn === "CRO");
  t("approveOverride authority comes from the RATING_APPROVAL item payload first", r.first.key === "approveOverride" && r.first.owner.authority === "CREDIT_COMMITTEE");
}
{
  const r = run(base({ summary: summary(rating({ confirmed: false })) }));
  t("unconfirmed rating: confirmRating MIN_RANK CREDIT_OFFICER", r.first.key === "confirmRating" && r.first.owner.minRole === "CREDIT_OFFICER");
  t("an analyst cannot confirm (WAITING); a credit officer can (YOU)",
    R.viewerStance(r.first, viewer("analyst.user", ["ANALYST"])).stance === "WAITING" && R.viewerStance(r.first, viewer("credit.officer", ["CREDIT_OFFICER"])).stance === "YOU");
  t("readiness evidence NOT_MET: routing refuses an unconfirmed rating", r.rd.evidence.state === "NOT_MET" && /unconfirmed rating/.test(r.rd.evidence.reason));
}
{
  const r = run(base({ proposals: okf({ count: 2, latestVersion: 2 }), summary: summary(rating(), true, false) }));
  t("proposal drafted, not routed: review IN_PROGRESS, pill REVIEW", r.s.review.status === "IN_PROGRESS" && r.cs.pill.state === "REVIEW");
  t("capital but no pricing: next action price", r.first.key === "price");
}
{
  const r = run(base({ decision: dec(), envelope: { s: "skipped", why: "PRE_SANCTION" } }));
  t("routed: request DONE · LOCKED with the routed facility count", r.s.request.label === "DONE · LOCKED" && /2 main-line facilities as routed/.test(r.s.request.detail));
  t("routed: evidence DONE · LOCKED (FINANCIALS_LOCKED)", r.s.evidence.label === "DONE · LOCKED" && r.s.evidence.code === "FINANCIALS_LOCKED");
  t("pending single signatory: review IN_PROGRESS waiting on the authority", r.s.review.status === "IN_PROGRESS" && r.s.review.waitingOn === "CREDIT OFFICER");
  t("pill AWAITING_DECISION names the authority", r.cs.pill.state === "AWAITING_DECISION" && /CREDIT OFFICER/.test(r.cs.pill.label));
  t("next action decide on the cockpit", r.first.key === "decide" && r.first.screen === "cockpit");
  t("a credit officer meets the authority (YOU); an RM waits", R.viewerStance(r.first, viewer("credit.officer", ["CREDIT_OFFICER"])).stance === "YOU"
    && R.viewerStance(r.first, viewer("rm.user", ["RM"])).stance === "WAITING");
  t("router excluded from deciding (SoD, unconditional)", R.viewerStance(r.first, viewer("credit.ops", ["CREDIT_OFFICER"])).stance === "WAITING"
    && /router may not vote/.test(R.viewerStance(r.first, viewer("credit.ops", ["CREDIT_OFFICER"])).text));
  t("readiness sanction NOT_MET: pending approval, waiting on the authority", r.rd.sanction.state === "NOT_MET" && /waiting on CREDIT OFFICER/.test(r.rd.sanction.reason));
}
{
  const f = base({ decision: dec({ committeeMode: true, quorumRequired: 2, requiredAuthority: "CREDIT_COMMITTEE", routedBy: "gate.convener" }), round: okf({ approvals: 1, quorum: 2, satisfied: false }) });
  const r = run(f);
  t("committee pending with the round read: '1 of 2 approving'", /1 of 2 approving/.test(r.s.review.detail));
  t("next action committeeVote in the Committee Room", r.first.key === "committeeVote" && r.first.screen === "committee");
  t("committee member votes (YOU); the router may not (SoD)", R.viewerStance(r.first, viewer("credit.committee", ["CREDIT_COMMITTEE"])).stance === "YOU"
    && R.viewerStance(r.first, viewer("gate.convener", ["CREDIT_COMMITTEE"])).sod);
}
{
  const r = run(base({ decision: dec({ legacy: true, hasRoutingBasis: false, facilityCount: null }) }));
  t("legacy decision: request detail says the facility count is not stated (legacy row)", /legacy row/.test(r.s.request.detail));
}
{
  const r = run(base({ decision: FAILED("HTTP 503") }));
  t("decision failed: every stage NOT_STATED, never 'not routed'", r.cs.stages.every((x) => x.status === "NOT_STATED") && !/not routed/i.test(r.s.review.detail));
  t("decision failed: pill NOT_STATED naming the source", r.cs.pill.state === "NOT_STATED" && /credit decision/.test(r.cs.pill.title));
  t("decision failed: readiness sanction NOT_STATED", r.rd.sanction.state === "NOT_STATED");
}
{
  const r = run(base({ decision: dec({ status: "DECIDED", outcome: "REFER", decidedAt: "2026-11-03T00:00:00Z" }) }));
  t("REFER: review BLOCKED quoting REFER and the date", r.s.review.status === "BLOCKED" && r.s.review.code === "REFER" && /2026-11-03/.test(r.s.review.detail));
  t("REFER: pill REFERRED_BACK; readiness sanction BLOCKED", r.cs.pill.state === "REFERRED_BACK" && r.rd.sanction.state === "BLOCKED");
  t("REFER: next action re-route", r.first.key === "route" && /Re-route/.test(r.first.headline));
}
{
  const r = run(base({ decision: dec({ status: "DECIDED", outcome: "DECLINE" }) }));
  t("DECLINE: review CLOSED, release / monitoring NOT_APPLICABLE", r.s.review.status === "CLOSED" && r.s.release.status === "NOT_APPLICABLE" && r.s.monitoring.status === "NOT_APPLICABLE");
  t("DECLINE: active review, pill DECLINED", r.cs.active === "review" && r.cs.pill.state === "DECLINED");
  t("DECLINE: next action declined is terminal → CLOSED stance", r.first.key === "declined" && R.viewerStance(r.first, viewer("rm.user", ["RM"])).stance === "CLOSED");
}
{
  const r = run(base({ deal: deal("WITHDRAWN"), analysis: ana(2, false) }));
  t("WITHDRAWN: every stage not DONE reads CLOSED · WITHDRAWN", r.cs.stages.filter((x) => x.status !== "DONE").every((x) => x.label === "CLOSED · WITHDRAWN"));
  t("WITHDRAWN: pill WITHDRAWN; next action withdrawn (CLOSED)", r.cs.pill.state === "WITHDRAWN" && r.first.key === "withdrawn" && R.viewerStance(r.first, viewer("rm.user", ["RM"])).stance === "CLOSED");
}
{
  const r = run(base({ deal: deal("APPROVED"), decision: dec() }));
  t("CR-01: stored status APPROVED, decision pending → review/release/monitoring NOT_STATED", ["review", "release", "monitoring"].every((k) => r.s[k].status === "NOT_STATED") && /CR-01/.test(r.s.review.detail));
  t("CR-01: pill NOT_STATED; readiness sanction NOT_STATED", r.cs.pill.state === "NOT_STATED" && r.rd.sanction.state === "NOT_STATED" && r.cs.contradiction);
}
{
  const r = run(post());
  t("sanctioned, no CAD: review SANCTIONED with authority · mode · date · grade", r.s.review.label === "SANCTIONED" && /SINGLE SIGNATORY · 2026-11-02 · grade A/.test(r.s.review.detail));
  t("sanctioned, no CAD: release NOT_STARTED, pill SANCTIONED_DOCS_PENDING", r.s.release.status === "NOT_STARTED" && r.cs.pill.state === "SANCTIONED_DOCS_PENDING");
  t("sanctioned, no CAD: next action openCad; readiness release NOT_MET 'No CAD case opened'", r.first.key === "openCad" && /No CAD case opened/.test(r.rd.release.reason));
  t("readiness sanction MET", r.rd.sanction.state === "MET");
}
{
  const r = run(post({ decision: sanctionDec({ decisionMode: null }) }));
  t("legacy sanction (decisionMode null) reads LEGACY · SINGLE SIGNATORY", /LEGACY · SINGLE SIGNATORY/.test(r.s.review.detail));
}
{
  const r = run(post({ cad: cad("CHECKLIST", { mandatoryResolved: 3 }) }));
  t("CAD CHECKLIST: release IN_PROGRESS '3 of 5 mandatory resolved'", r.s.release.status === "IN_PROGRESS" && /3 of 5 mandatory resolved/.test(r.s.release.detail));
  t("CAD CHECKLIST: next action workChecklist (CAD_ITEM_UPDATE soft gate)", r.first.key === "workChecklist" && r.first.owner.roles.includes("CREDIT_OPS"));
  t("CAD CHECKLIST: readiness release NOT_MET '2 mandatory items not complied or waived'", /2 mandatory items not complied or waived/.test(r.rd.release.reason));
}
{
  const r = run(post({ cad: cad("IN_PROGRESS") }));
  t("CAD IN_PROGRESS, all resolved: next action completeCad (CAD checker)", r.first.key === "completeCad" && r.first.owner.kind === "CAD_CHECKER");
  t("the CAD maker may not complete (SoD)", R.viewerStance(r.first, viewer("cad.maker", ["CAD_OPS"])).sod);
  t("another CAD checker may (YOU); a credit officer waits", R.viewerStance(r.first, viewer("cad.ops", ["CAD_OPS"])).stance === "YOU" && R.viewerStance(r.first, viewer("credit.officer", ["CREDIT_OFFICER"])).stance === "WAITING");
}
{
  const r = run(post({ cad: cad("DEVIATION", { mandatoryResolved: 4, pendingDeviations: [{ id: 9, status: "PENDING_L2" }] }) }));
  t("CAD DEVIATION: detail names 'waiver #9 awaiting level 2'", /waiver #9 awaiting level 2/.test(r.s.release.detail));
  t("CAD DEVIATION: deviationApproval is listed under 'also'", r.steps.slice(1).some((x) => x.key === "deviationApproval"));
}
{
  const r = run(post({ cad: cad("COMPLETED") }));
  t("CAD COMPLETED: pill DOCS_COMPLETE; readiness 'limit release not yet triggered'", r.cs.pill.state === "DOCS_COMPLETE" && /limit release not yet triggered/.test(r.rd.release.reason));
  t("CAD COMPLETED + no tree: buildLimitTree comes before limitRelease", r.first.key === "buildLimitTree" && r.steps.length >= 1);
  const r2 = run(post({ cad: cad("COMPLETED"), release: rel("NOT_REQUIRED") }));
  t("CAD COMPLETED with a tree: next action limitRelease (CAD checker, maker excluded)", r2.first.key === "limitRelease" && r2.first.owner.excludes[0].actor === "cad.maker");
}
{
  const r = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("NOT_REQUIRED") }));
  t("released NOT_REQUIRED: release DONE 'utilisation was not gated'", r.s.release.status === "DONE" && /not gated/.test(r.s.release.detail));
  t("released NOT_REQUIRED: pill RELEASED_NOT_DRAWN; readiness release MET", r.cs.pill.state === "RELEASED_NOT_DRAWN" && r.rd.release.state === "MET");
  t("released NOT_REQUIRED: 'Available to draw' and 'Release recorded' are separate facts",
    r.rd.release.facts.some((x) => x.k === "Available to draw" && /ACTIVE 4 of 4/.test(x.v)) && r.rd.release.facts.some((x) => x.k === "Release recorded"));
  t("released, no drawdown: next action requestDrawdown (DISBURSEMENT_REQUEST)", r.first.key === "requestDrawdown" && r.first.owner.roles.includes("CREDIT_OPS"));
  t("released: monitoring IN_PROGRESS (continues while live, never DONE)", r.s.monitoring.status === "IN_PROGRESS");
}
{
  const r = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("REQUIRED_AWAITING") }));
  t("REQUIRED_AWAITING: release BLOCKED '3 of 4 nodes are still SANCTIONED'", r.s.release.status === "BLOCKED" && /3 of 4 nodes are still SANCTIONED/.test(r.s.release.detail));
  t("REQUIRED_AWAITING: pill RELEASE_AWAITING; requestDrawdown blockedBy REQUIRED_AWAITING", r.cs.pill.state === "RELEASE_AWAITING" && r.first.blockedBy?.code === "REQUIRED_AWAITING");
}
{
  const r = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("REQUIRED_RELEASED") }));
  t("REQUIRED_RELEASED: release DONE", r.s.release.status === "DONE");
  const r2 = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("NO_TREE", { totalNodes: 0 }) }));
  t("LIMIT_RELEASED + NO_TREE: IN_PROGRESS, pill RELEASE_NO_TREE", r2.s.release.status === "IN_PROGRESS" && r2.cs.pill.state === "RELEASE_NO_TREE");
  const r3 = run(post({ cad: cad("LIMIT_RELEASED"), release: FAILED("limit-service down") }));
  t("release read failed: release NOT_STATED, pill NOT_STATED", r3.s.release.status === "NOT_STATED" && r3.cs.pill.state === "NOT_STATED");
}
{
  const f = post({ cad: cad("LIMIT_RELEASED"), release: rel("NOT_REQUIRED"), drawdowns: okf([dd("DRAFT")]) });
  const r = run(f);
  t("DRAFT drawdown: next action authorizeDrawdown (DISBURSEMENT_AUTHORIZE)", r.first.key === "authorizeDrawdown" && r.first.owner.roles.includes("CREDIT_OFFICER"));
  t("credit.officer without Disbursement in scope → YOU_SCOPE", R.viewerStance(r.first, viewer("credit.officer", ["CREDIT_OFFICER"], { scopeDrop: ["disbursement"] })).stance === "YOU_SCOPE");
  t("YOU_SCOPE names the screen label, not the key", /does not include Disbursement · CPs/.test(R.viewerStance(r.first, viewer("credit.officer", ["CREDIT_OFFICER"], { scopeDrop: ["disbursement"] })).text));
  t("credit.officer with Disbursement in scope (owner default) → YOU", R.viewerStance(r.first, viewer("credit.officer", ["CREDIT_OFFICER"])).stance === "YOU");
  t("the requester may not authorise (SoD)", R.viewerStance(r.first, viewer("credit.ops", ["CREDIT_OFFICER"])).sod);
  const g = run({ ...f, cpGates: okf({ gates: [{ facilityRef: "FAC-0", canDrawdown: false, mandatoryOpen: 2, mandatoryTotal: 3, blockers: [{ code: "CP_OPEN", title: "x" }] }], notRead: 0, failed: [] }) });
  t("the server's CP gate shut → blockedBy CP_GATE (quoted, not predicted)", g.first.blockedBy?.code === "CP_GATE" && /2 of 3/.test(g.first.blockedBy.text));
}
{
  const r = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("NOT_REQUIRED"), drawdowns: okf([dd("AUTHORIZED")]) }));
  t("AUTHORIZED drawdown: releaseDrawdown; treasury.ops → YOU", r.first.key === "releaseDrawdown" && R.viewerStance(r.first, viewer("treasury.ops", ["TREASURY_OPS"])).stance === "YOU");
  t("requester and authoriser may not release (SoD)", R.viewerStance(r.first, viewer("credit.ops", ["TREASURY_OPS"])).sod && R.viewerStance(r.first, viewer("credit.officer", ["TREASURY_OPS"])).sod);
  t("see-all is not a role: demo.user without TREASURY_OPS waits", R.viewerStance(r.first, viewer("demo.user", ["CREDIT_OFFICER"])).stance === "WAITING");
}
{
  const r = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("NOT_REQUIRED"), drawdowns: okf([dd("RELEASED")]) }));
  t("a RELEASED drawdown: pill DRAWN", r.cs.pill.state === "DRAWN");
  t("Drawn is quoted per currency, never summed across currencies", r.rd.release.facts.some((x) => x.k === "Drawn" && /INR 100/.test(x.v)));
  t("nothing open: next action none (NONE stance)", r.first.key === "none" && R.viewerStance(r.first, viewer("rm.user", ["RM"])).stance === "NONE");
}
{
  const r = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("NOT_REQUIRED"), drawdowns: okf([dd("RELEASED")]), schedules: okf([{ id: 31, status: "BREACHED", dueDate: null }]) }));
  t("a BREACHED schedule: monitoring BLOCKED 'ATTENTION · 1 …'", r.s.monitoring.status === "BLOCKED" && /^ATTENTION · 1 /.test(r.s.monitoring.label));
  t("covenantBreach becomes the next action when nothing earlier is open", r.first.key === "covenantBreach" && r.first.focus === "schedule:31");
}
{
  const r = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("NOT_REQUIRED"), drawdowns: okf([dd("RELEASED")]), mer: okf([{ id: 41, status: "OVERDUE", owner: "cad.maker", itemType: "DEFERRED_DOC", dueDate: null }]) }));
  t("an OVERDUE MER item: NAMED owner — the owner YOU, anyone else WAITING", r.first.key === "merItem" && R.viewerStance(r.first, viewer("cad.maker", ["CAD_OPS"])).stance === "YOU"
    && R.viewerStance(r.first, viewer("analyst.user", ["ANALYST"])).stance === "WAITING");
}
{
  const r = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("NOT_REQUIRED"), drawdowns: okf([dd("RELEASED")]), collections: okf([{ id: 51, status: "OPEN", assignedTo: null }]) }));
  t("an open collections case (unassigned): COLLECTIONS_UPDATE roles, focus section:collections:<id>", r.first.key === "collectionsCase" && r.first.owner.roles.includes("COLLECTIONS_OPS") && r.first.focus === "section:collections:51");
  t("pill stays DRAWN; monitoring ATTENTION names the open case", r.cs.pill.state === "DRAWN" && /OPEN COLLECTIONS CASE/.test(r.s.monitoring.label));
}
{
  const f = base({ pricingExceptions: okf([{ id: 61, status: "PENDING_L1", requiredAuthority: "CREDIT_OFFICER", proposedBy: "rm.user", approverL1: null }]) , proposals: okf({ count: 1, latestVersion: 1 }) });
  const r = run(f);
  const pex = r.steps.find((x) => x.key === "pricingException");
  t("a pending concession is listed under 'also' with exception:<id>", !!pex && pex.focus === "exception:61" && r.steps[0] !== pex);
  t("the concession's proposer may not approve it (SoD)", !!pex && R.viewerStance(pex, viewer("rm.user", ["CREDIT_OFFICER"])).sod);
}
{
  const r = run(base());
  t("no roles known → UNKNOWN 'the server decides'", R.viewerStance(r.first, viewer("someone", [])).stance === "UNKNOWN");
  t("CONVENTION waiting text says 'by convention; the server does not gate this role'",
    /by convention; the server does not gate this role/.test(R.viewerStance(r.first, viewer("cad.maker", ["CAD_OPS"])).text));
}
{
  const f = base({ analysis: { s: "loading" } });
  const r = run(f);
  t("a loading read: the stage reads LOADING, the next action 'Reading the case'", r.s.evidence.status === "LOADING" && r.first.headline === "Reading the case");
  const r2 = run(base({ decision: { s: "loading" } }));
  t("decision loading: pill LOADING (no guessed state)", r2.cs.pill.state === "LOADING");
}
{
  const r = run(post({ cad: FAILED("HTTP 500") }));
  t("CAD read failed post-sanction: release NOT_STATED, next action not stated naming the CAD case", r.s.release.status === "NOT_STATED" && /CAD case/.test(r.first.headline));
}
t("every stage status is in the sweep's vocabulary", [run(base()), run(post()), run(post({ cad: cad("LIMIT_RELEASED"), release: rel("REQUIRED_AWAITING") }))]
  .every((x) => x.cs.stages.every((y) => R.STAGE_STATUSES.includes(y.status))));
t("the four readiness rows in order", JSON.stringify(run(base()).cs.readiness.map((x) => x.label)) === JSON.stringify(["Request definition", "Financial verification", "Sanction", "Facility release"]));

/* ================================================================== 3. scope and navigation mode */
console.log("\n== 3. scope (§4) and navigation mode (§2.1) ==");
const rmV = viewer("rm.user", ["RM"]);
const stageScope = (st, v) => R.stageInScope(S.stageDef(st).tabs.map((x) => x.key), v.canOpen);
t("RM: Release and Monitoring are out of scope (status only)", !stageScope("release", rmV) && !stageScope("monitoring", rmV));
t("RM: Request in scope; Review in scope through Proposal Commentary", stageScope("request", rmV) && stageScope("review", rmV));
t("credit.officer: Disbursement · CPs now in scope (owner default)", viewer("credit.officer", ["CREDIT_OFFICER"]).canOpen("disbursement"));
t("credit.ops: Disbursement · CPs now in scope (owner default)", viewer("credit.ops", ["CREDIT_OPS"]).canOpen("disbursement"));
t("rm.user: the hubs are always openable (scope Overview)", S.STAGES.every((x) => rmV.canOpen(x.hubKey)));
const nm = (a, r, o, e) => RS.resolveNavMode(a, r, o, e).mode;
t("deal lanes default to case: RM, ANALYST, CREDIT_OFFICER, CREDIT_COMMITTEE, CAD_OPS, LOAN_OPS, LIE",
  ["RM", "ANALYST", "CREDIT_OFFICER", "CREDIT_COMMITTEE", "CAD_OPS", "LOAN_OPS", "LIE"].every((r) => nm("x", [r]) === "case"));
t("collections roles default to case (correction)", nm("c", ["COLLECTIONS_OPS"]) === "case" && nm("c", ["COLLECTIONS_HEAD"]) === "case");
t("PORTFOLIO, COMPLIANCE, POLICY_APPROVER, ADMIN and no roles default to modules",
  ["PORTFOLIO", "COMPLIANCE", "POLICY_APPROVER", "ADMIN"].every((r) => nm("x", [r]) === "modules") && nm("x", []) === "modules");
t("demo.user (its held roles) and CRO default to case", nm("demo.user", ["CREDIT_OPS", "TREASURY_OPS", "RM"]) === "case" && nm("cro", ["CRO", "CREDIT_COMMITTEE"]) === "case");
t("an explicit choice wins over the role default", nm("rm.user", ["RM"], {}, "modules") === "modules" && RS.resolveNavMode("rm.user", ["RM"], {}, "modules").source === "explicit");
const ov = RS.parseRoleWorkspaceMaster([{ recordKey: "RM", payload: { groups: ["Originate"], navMode: "modules", caseLanding: "stage-request" } },
  { recordKey: "PORTFOLIO", payload: { navMode: "sideways", caseLanding: "../x" } }]);
t("ROLE_WORKSPACE navMode overrides the default; source role", nm("rm.user", ["RM"], ov) === "modules" && RS.resolveNavMode("rm.user", ["RM"], ov).source === "role");
t("a bad navMode / caseLanding is skipped, never thrown", ov.PORTFOLIO && ov.PORTFOLIO.navMode === undefined && ov.PORTFOLIO.caseLanding === undefined);
t("explicit beats role beats default", nm("rm.user", ["RM"], ov, "case") === "case");
t("case landing: home by default, the master's caseLanding when stated, home for see-all too",
  RS.resolveWorkspace("rm.user", ["RM"], {}).caseLanding === "home" && RS.resolveWorkspace("rm.user", ["RM"], ov).caseLanding === "stage-request"
  && RS.resolveWorkspace("demo.user", ["RM"], {}).caseLanding === "home" && RS.resolveWorkspace("demo.user", ["RM"], {}).landing === "dashboard");
t("module landing unchanged: portfolio.manager → dashboard, rm.user → home", RS.resolveWorkspace("p", ["PORTFOLIO"], {}).landing === "dashboard" && RS.resolveWorkspace("r", ["RM"], {}).landing === "home");

/* ================================================================== summary */
const total = pass + fail;
console.log(`\ncase-rules selftest: ${pass} passed, ${fail} failed (${total} cases; minimum ${MIN_CASES})`);
if (total < MIN_CASES) console.log(`  FAIL  fewer than ${MIN_CASES} cases ran`);
process.exit(fail || total < MIN_CASES ? 1 : 0);
