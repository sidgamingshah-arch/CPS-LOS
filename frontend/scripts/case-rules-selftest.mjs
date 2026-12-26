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
 * UNKNOWN / CLOSED / NONE, router self-vote (a committee round only — a single-signatory decide has no router
 * exclusion, DecisionService.decide), maker complete / release (CadService.requireNotAMaker: whoever complied an
 * item or raised an approved waiver, never the case opener), requester authorise, see-all without the
 * role), codeLead (a quoted code is never doubled), resolveNavMode (collections → case, per-actor precedence), the stage partition (84 registry
 * keys, each exactly once; the retired hubs only redirect), the stages made of workbenches (groups, embeds, landings,
 * stageEntry / hubRedirect / stageGroups) and the "no runtime import" rule on the two pure files.
 *
 * Section 4 covers the ONE-read path: case-view-facts.ts maps the server case view (GET /decision/api/case/{ref},
 * built here exactly as decision CaseViewService answers it) into CaseFacts — NOT_STATED sections, NONE sections,
 * fields the view does not carry, the origination lock verdict, counts instead of rows — and the fallback path
 * (the per-endpoint facts, named as such).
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
/** An export a case pins: absent (an older base), every case that uses it FAILS by name instead of crashing the run. */
const fn = (name) => (typeof R[name] === "function" ? R[name] : () => `${name} is not exported`);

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
// The five stage hubs are retired (docs/WORKBENCH-IA-PLAN.md W2): the registry holds the 94 screens alone (U5 lane e added the Dashboard Designer, U4 lane d User Administration; Theme M added the Asset Quality Dashboard, H.5 the Automated Decision Monitoring, Theme R the User Access & Activity report, H.7 Quick Decision, Theme I the Channel Intake register), and a hub key
// survives only as a redirect.
t("the registry parses 94 screens and no stage hub", regKeys.length === 94 && !regKeys.some((k) => S.isHubKey(k) || k.startsWith("stage-")),
  `${regKeys.length} · hubs ${regKeys.filter((k) => k.startsWith("stage-")).join(", ")}`);
t("every registry key appears in the registry exactly once", new Set(regKeys).size === regKeys.length);
t("JOURNEY names exactly the registry keys (each once)", JSON.stringify([...regKeys].sort()) === JSON.stringify(Object.keys(S.JOURNEY).sort()),
  `missing ${regKeys.filter((k) => !(k in S.JOURNEY))} · extra ${Object.keys(S.JOURNEY).filter((k) => !regKeys.includes(k))}`);
const count = (p) => regKeys.filter((k) => S.JOURNEY[k] === p).length;
t("places: request 7 · evidence 13 · review 8 · release 8 · monitoring 7 · mywork 3 · modules 46 · shell 2",
  [count("request"), count("evidence"), count("review"), count("release"), count("monitoring"), count("mywork"), count("modules"), count("shell")].join(",") === "7,13,8,8,7,3,46,2",
  ["request", "evidence", "review", "release", "monitoring", "mywork", "modules", "shell"].map(count).join(","));
t("43 stage-mapped keys (every stage tab and embed, and the case-wide keys)", S.stageMappedKeys().length === 43, String(S.stageMappedKeys().length));
t("the five retired hubs map to their stages and are no registry key", JSON.stringify(Object.entries(S.RETIRED_HUBS)) === JSON.stringify(S.STAGES.map((x) => [`stage-${x.key}`, x.key]))
  && Object.keys(S.RETIRED_HUBS).every((k) => S.isHubKey(k) && !META[k] && !(k in S.JOURNEY)) && !S.isHubKey("risklab") && !S.isHubKey(null));
t("every stage tab's place is its stage; every stage-placed key is a tab of its stage or case-wide",
  S.STAGES.every((x) => x.tabs.every((tb) => S.JOURNEY[tb.key] === x.key))
  && S.stageMappedKeys().every((k) => S.CASE_WIDE.has(k) || S.STAGES.find((x) => x.key === S.JOURNEY[k]).tabs.some((tb) => tb.key === k)));
t("case-wide: Deal file, Workflow & SLA, Notings — band links, never stage tabs but Notings' own Decision & Committee tab",
  JSON.stringify(S.CASE_WIDE_LINKS) === JSON.stringify([{ key: "workspace", label: "Deal file" }, { key: "workflowtracker", label: "Workflow & SLA" }, { key: "notings", label: "Notings" }])
  && S.STAGES.every((x) => !x.tabs.some((tb) => tb.key === "workspace" || tb.key === "workflowtracker"))
  && S.stageDef("review").tabs.some((tb) => tb.key === "notings" && tb.workbench === "wb-decision" && !tb.embed));
const groupsOf = (st) => S.stageDef(st).groups.map((g) => [g.workbench, g.tabs.map((tb) => `${tb.embed ? "+" : ""}${tb.key}${tb.label ? `=${tb.label}` : ""}`).join(" ")]);
t("Request & structure: Request & Structuring + Borrower (counterparties) and Collateral (collateraljourney) embedded; lands on structuring",
  JSON.stringify(groupsOf("request")) === JSON.stringify([["wb-request", "structuring syndication syndicationim +counterparties=Borrower +collateraljourney=Collateral"]]) && S.stageLanding("request") === "structuring",
  JSON.stringify(groupsOf("request")));
t("Evidence & appraisal: Evidence & Financials (+ Source feeds), then Risk, Rating & Pricing (Company Rating now there); lands on docintel",
  JSON.stringify(groupsOf("evidence")) === JSON.stringify([
    ["wb-evidence", "docintel thirdpartyreports bankingasr spreading projections assessment +sourcefeeds=Source feeds"],
    ["wb-risk", "risklab ratingquestionnaire ratingmodifiers risknotes companyrating pricinglab"],
  ]) && S.stageLanding("evidence") === "docintel", JSON.stringify(groupsOf("evidence")));
t("Review & sanction: CAM Authoring Studio, then Decision & Committee; the case opens on the decision surface (landing cockpit)",
  JSON.stringify(groupsOf("review")) === JSON.stringify([["wb-cam", "creditproposal commentary annexures doccompare"], ["wb-decision", "cockpit committee coi notings"]])
  && S.stageLanding("review") === "cockpit", JSON.stringify(groupsOf("review")));
t("Documentation & release: Docs, CAD & Release + the Limits tree embedded; lands on cad",
  JSON.stringify(groupsOf("release")) === JSON.stringify([["wb-release", "docgen docversions execution cad perfection disbursement drawingpower +limits=Limits tree"]]) && S.stageLanding("release") === "cad",
  JSON.stringify(groupsOf("release")));
t("Monitoring: Covenants & Monitoring + Customer-360 embedded; lands on covenants",
  JSON.stringify(groupsOf("monitoring")) === JSON.stringify([["wb-monitoring", "covenants monitoring exceptions srm monitoringartifacts escrow +customer360=Customer-360"]]) && S.stageLanding("monitoring") === "covenants",
  JSON.stringify(groupsOf("monitoring")));
t("a stage's tabs are its groups' tabs in order; embeds close their group; every tab names its group's workbench",
  S.STAGES.every((x) => JSON.stringify(x.tabs.map((tb) => tb.key)) === JSON.stringify(x.groups.flatMap((g) => g.tabs.map((tb) => tb.key)))
    && x.groups.every((g) => g.tabs.every((tb) => tb.workbench === g.workbench))
    && x.groups.every((g) => { const i = g.tabs.findIndex((tb) => tb.embed); return i < 0 || g.tabs.slice(i).every((tb) => tb.embed); })));
t("the conditional, carry and primary flags are kept: syndication × 2 syndicated, committee, coi; the borrower, collateral, source feeds and limits carry the counterparty",
  JSON.stringify(S.STAGES.flatMap((x) => x.tabs.filter((tb) => tb.appliesTo).map((tb) => `${tb.key}:${tb.appliesTo}`))) === JSON.stringify(["syndication:syndicated", "syndicationim:syndicated", "committee:committee", "coi:coi"])
  && JSON.stringify(S.STAGES.flatMap((x) => x.tabs.filter((tb) => tb.carry === "cp").map((tb) => tb.key))) === JSON.stringify(["counterparties", "collateraljourney", "sourcefeeds", "limits"])
  && JSON.stringify(S.STAGES.map((x) => x.tabs.filter((tb) => tb.primary).map((tb) => tb.key).join(" "))) === JSON.stringify([
    "structuring counterparties collateraljourney", "docintel spreading risklab pricinglab", "creditproposal commentary cockpit committee",
    "docgen cad disbursement limits", "covenants monitoring exceptions customer360"]));
const allOpen = () => true;
t("stageEntry: the landing; else the first tab the reader can open (group order); none → undefined",
  S.stageEntry("review", allOpen) === "cockpit" && S.stageEntry("review", (k) => k !== "cockpit") === "creditproposal"
  && S.stageEntry("release", (k) => k === "limits") === "limits" && S.stageEntry("evidence", () => false) === undefined);
t("stageEntry skips a conditional tab whose flag says it does not apply",
  S.stageEntry("request", (k) => k === "syndication" || k === "counterparties", { syndicated: false, committeeMode: null, coiRequired: null }) === "counterparties"
  && S.stageEntry("request", (k) => k === "syndication", S.UNKNOWN_TAB_FLAGS) === "syndication");
t("hubRedirect: #/stage-<x> → the stage's entry for the reader, else its landing (for the scope guard); a non-hub → undefined",
  S.hubRedirect("stage-review", allOpen) === "cockpit" && S.hubRedirect("stage-review", (k) => k === "annexures") === "annexures"
  && S.hubRedirect("stage-monitoring", () => false) === "covenants" && S.hubRedirect("risklab", allOpen) === undefined && S.hubRedirect(undefined, allOpen) === undefined);
t("stageGroups: filtered by the flags and the reader's scope; an empty group is dropped",
  JSON.stringify(S.stageGroups("evidence", S.UNKNOWN_TAB_FLAGS, (k) => k === "risklab").map((g) => [g.workbench, g.tabs.map((tb) => tb.key)])) === JSON.stringify([["wb-risk", ["risklab"]]])
  && S.stageGroups("review", { syndicated: null, committeeMode: false, coiRequired: false }).find((g) => g.workbench === "wb-decision").tabs.map((tb) => tb.key).join(",") === "cockpit,notings");
t("stageOfTab: a workbench tab or an embed → its stage; a case-wide band key or an unframed key → undefined",
  S.stageOfTab("companyrating") === "evidence" && S.stageOfTab("customer360") === "monitoring" && S.stageOfTab("notings") === "review"
  && S.stageOfTab("workspace") === undefined && S.stageOfTab("raroccase") === undefined);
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
  // DecisionService.decide (:501-544): a single-signatory decision has NO router exclusion — only a committee
  // round excludes the router (the engine gate's excludedActor; DecisionService :700 on the convergence path).
  const routerSt = R.viewerStance(r.first, viewer("credit.ops", ["CREDIT_OFFICER"]));
  t("single signatory: the router who holds the authority may record it (YOU, no SoD)", routerSt.stance === "YOU" && !routerSt.sod, JSON.stringify(routerSt));
  t("single signatory: decide claims no router exclusion (no excludes; the basis says the router is excluded only from a committee round)",
    !(r.first.owner.excludes ?? []).length && /no router exclusion/.test(r.first.owner.basis) && /only from a committee round/.test(r.first.owner.basis), r.first.owner.basis);
  t("single signatory: no blockedBy on a non-committee authority", !r.first.blockedBy);
  t("readiness sanction NOT_MET: pending approval, waiting on the authority", r.rd.sanction.state === "NOT_MET" && /waiting on CREDIT OFFICER/.test(r.rd.sanction.reason));
}
{
  const f = base({ decision: dec({ committeeMode: true, quorumRequired: 2, requiredAuthority: "CREDIT_COMMITTEE", routedBy: "gate.convener" }), round: okf({ approvals: 1, quorum: 2, satisfied: false }) });
  const r = run(f);
  t("committee pending with the round read: '1 of 2 approving'", /1 of 2 approving/.test(r.s.review.detail));
  t("next action committeeVote in the Committee Room", r.first.key === "committeeVote" && r.first.screen === "committee");
  t("committee member votes (YOU); the router may not (SoD)", R.viewerStance(r.first, viewer("credit.committee", ["CREDIT_COMMITTEE"])).stance === "YOU"
    && R.viewerStance(r.first, viewer("gate.convener", ["CREDIT_COMMITTEE"])).sod);
  t("committee: the router's SoD text names the committee round", /committee round/.test(R.viewerStance(r.first, viewer("gate.convener", ["CREDIT_COMMITTEE"])).text));
}
{
  // decide() refuses a committee-class authority routed as a single signatory (LEGACY_SINGLE_SIGNATORY_COMMITTEE, 409).
  const r = run(base({ decision: dec({ requiredAuthority: "CREDIT_COMMITTEE", committeeMode: false, decisionMode: null }) }));
  t("legacy committee-class single signatory: decide is blockedBy LEGACY_SINGLE_SIGNATORY_COMMITTEE", r.first.key === "decide" && r.first.blockedBy?.code === "LEGACY_SINGLE_SIGNATORY_COMMITTEE", JSON.stringify(r.first.blockedBy));
  const r2 = run(base({ decision: dec({ requiredAuthority: "CREDIT_COMMITTEE", committeeMode: null }) }));
  t("committee-class with committeeMode not stated: no refusal is claimed", !r2.first.blockedBy);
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
/* ---- CR-01 vs the decision of record (#301): origination's lifecycle verdict, quoted. route → APPROVE (#7) → re-route →
 * REFER (#9): the latest row is the REFER, the stored status APPROVED, and the verdict states the APPROVE of record. */
const life = (o = {}) => okf({ status: "APPROVED", statusBasis: "LIFECYCLE", derivedStatus: "APPROVED", derivedBasisDecisionId: 7, derivation: "DERIVED",
  derivationReason: null, inSync: true, ...o });
const referOnTop = (o = {}) => dec({ id: 9, status: "DECIDED", outcome: "REFER", decidedBy: "credit.officer", decidedAt: "2026-11-04T00:00:00Z", ...o });
{
  const r = run(post({ decision: referOnTop(), lifecycle: life() }));
  t("#301 REFER over a standing APPROVE (verdict DERIVED · inSync · APPROVED #7): no contradiction; review DONE quoting decision #7 and the later round #9",
    !r.cs.contradiction && r.s.review.status === "DONE" && /^SANCTIONED · LATER ROUND REFERRED BACK$/.test(r.s.review.label)
    && /credit decision #7/.test(r.s.review.detail) && /decision #9, was referred back on 2026-11-04/.test(r.s.review.detail) && /does not lift the sanction of record/.test(r.s.review.detail),
    JSON.stringify(r.s.review));
  t("#301 …the sanction stands downstream: release NOT_STARTED 'Sanctioned; no CAD case', monitoring NOT_STARTED (never NOT_STATED); readiness sanction MET",
    r.s.release.status === "NOT_STARTED" && /no CAD case/.test(r.s.release.detail) && r.s.monitoring.status !== "NOT_STATED" && r.rd.sanction.state === "MET"
    && r.rd.release.facts.find((x) => x.k === "Sanctioned")?.v.startsWith("decision #7"), JSON.stringify([r.s.release, r.rd.sanction.state]));
  t("#301 …pill REFERRED_BACK reads 'Later round referred back · sanction #7 stands'; derived-from names the sanction of record and the later round",
    r.cs.pill.state === "REFERRED_BACK" && /^Later round referred back · sanction #7 stands$/.test(r.cs.pill.label)
    && r.cs.derivedFrom.some((x) => /sanction of record: credit decision #7 APPROVED/.test(x.text)) && r.cs.derivedFrom.some((x) => /later round: credit decision #9 DECIDED REFER/.test(x.text)),
    JSON.stringify([r.cs.pill, r.cs.derivedFrom]));
  t("#301 …the next action is the later round's (re-route — limit release still needs the LATEST decision approving), not 'not stated'",
    r.first.key === "route" && /Re-route/.test(r.first.headline) && r.cs.standing?.decisionId === 7, JSON.stringify(r.first));
  // #101 (verifier): the release hub's Sanction-to-draw "Sanctioned" line reads the standing sanction — MET quoting #7 —
  // never the later round's REFER as BLOCKED under a frame that says the sanction of record stands.
  const sl = fn("standingSanctionLine")(r.cs.standing, r.cs.standing ? referOnTop().v : null);
  t("#101 the Sanctioned line over a standing APPROVE + later REFER: MET, chip names #7, text quotes #7, the later round #9 referred back, and NO_APPROVED_DECISION",
    sl?.state === "MET" && /SANCTIONED · APPROVED · #7/.test(sl.chipLabel) && /credit decision #7/.test(sl.text)
    && /decision #9, was referred back on 2026-11-04/.test(sl.text) && /NO_APPROVED_DECISION/.test(sl.text) && /latest decision approving/.test(sl.text),
    JSON.stringify(sl));
  t("#101 …no standing sanction → no Sanctioned-line override (null): the latest row's own line applies",
    fn("standingSanctionLine")(null, referOnTop().v) === null && fn("standingSanctionLine")(run(base({ decision: referOnTop() })).cs.standing, referOnTop().v) === null);
}
{
  const r = run(post({ decision: dec({ id: 9 }), lifecycle: life() }));
  t("#301 a re-route PENDING over a standing APPROVE: review DONE 'SANCTIONED · LATER ROUND PENDING'; pill AWAITING_DECISION naming sanction #7; next action decide #9",
    !r.cs.contradiction && r.s.review.status === "DONE" && r.s.review.label === "SANCTIONED · LATER ROUND PENDING" && /decision #9, is pending approval at CREDIT OFFICER/.test(r.s.review.detail)
    && r.cs.pill.state === "AWAITING_DECISION" && /sanction #7 stands/.test(r.cs.pill.label) && r.first.key === "decide" && r.first.ref?.decisionId === 9,
    JSON.stringify([r.s.review, r.cs.pill, r.first]));
  const sl = fn("standingSanctionLine")(r.cs.standing, dec({ id: 9 }).v);
  t("#101 the Sanctioned line over a standing APPROVE + later round PENDING: MET quoting #7 (never NOT_MET 'pending approval'), naming the pending round #9",
    sl?.state === "MET" && /#7/.test(sl.chipLabel) && /credit decision #7/.test(sl.text) && /decision #9, is pending approval at CREDIT OFFICER/.test(sl.text)
    && /NO_APPROVED_DECISION/.test(sl.text), JSON.stringify(sl));
}
for (const [why, lf, re] of [
  ["no lifecycle verdict (not read)", undefined, /was not read/],
  ["the verdict read failed", FAILED("HTTP 502 — origination unreachable"), /could not be read \(HTTP 502/],
  ["inSync false", life({ inSync: false }), /out of sync/],
  ["no approving decision derived (RETURNED from the REFER)", life({ derivedStatus: "RETURNED", derivedBasisDecisionId: 9, inSync: false }), /derives RETURNED from decision #9 — no approving decision of record/],
  ["a derivation refusal", life({ derivation: "DECIDER_NOT_HUMAN", derivedStatus: null, derivedBasisDecisionId: null, inSync: false, derivationReason: "DECIDER_NOT_HUMAN: system.bot" }), /DECIDER NOT HUMAN: DECIDER_NOT_HUMAN: system\.bot/],
]) {
  const r = run(post({ decision: referOnTop(), lifecycle: lf }));
  t(`#301 CR-01 stays — ${why}: review / release / monitoring NOT_STATED, pill NOT_STATED, next action notStated, the reason named`,
    !!r.cs.contradiction && /CR-01/.test(r.cs.contradiction) && re.test(r.cs.contradiction) && ["review", "release", "monitoring"].every((k) => r.s[k].status === "NOT_STATED")
    && r.cs.pill.state === "NOT_STATED" && r.first.key === "notStated" && !r.cs.standing, JSON.stringify([r.cs.contradiction, r.first.key]));
}
{
  const r = run(post({ decision: referOnTop(), lifecycle: { s: "loading" } }));
  t("#301 the verdict still in flight: the case reads 'Reading the case' (LOADING), never a guessed contradiction",
    !r.cs.contradiction && r.s.review.status === "LOADING" && r.cs.pill.state === "LOADING", JSON.stringify([r.s.review.status, r.cs.pill.state]));
  t("#301 lifecycleNeeded: only a sanctioned stored status over a non-sanction latest row asks for the verdict",
    R.lifecycleNeeded({ status: "DECIDED", outcome: "REFER" }, "APPROVED") === true && R.lifecycleNeeded({ status: "DECIDED", outcome: "APPROVE" }, "APPROVED") === false
    && R.lifecycleNeeded({ status: "DECIDED", outcome: "REFER" }, "RETURNED") === false && R.lifecycleNeeded(null, "DISBURSED") === true);
  const plain = run(base({ decision: referOnTop() }));
  t("#301 a plain REFER (status not sanctioned) is unchanged: review BLOCKED REFER, pill 'Referred back · rework'",
    plain.s.review.status === "BLOCKED" && plain.cs.pill.label === "Referred back · rework" && !plain.cs.standing);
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
  // CadService.requireNotAMaker (:549-561) never reads createdBy: the case OPENER is not a maker by that alone.
  t("makers not listed: no SoD hint for anyone, and the owner text says the server checks", !(r.first.owner.excludes ?? []).length
    && !R.viewerStance(r.first, viewer("cad.maker", ["CAD_OPS"])).sod && /the server checks/.test(r.first.owner.label), r.first.owner.label);
  t("another CAD checker may (YOU); a credit officer waits", R.viewerStance(r.first, viewer("cad.ops", ["CAD_OPS"])).stance === "YOU" && R.viewerStance(r.first, viewer("credit.officer", ["CREDIT_OFFICER"])).stance === "WAITING");
}
{
  // The server's maker rule: whoever COMPLIED an item (updatedBy) or RAISED an APPROVED waiver — not the opener.
  const makers = [{ actor: "cad.doc", act: "COMPLIED", item: "Board resolution" }, { actor: "cad.waiver", act: "RAISED_APPROVED_WAIVER", item: "#41" }];
  const r = run(post({ cad: cad("IN_PROGRESS", { createdBy: "cad.maker", makers }) }));
  const opener = R.viewerStance(r.first, viewer("cad.maker", ["CAD_OPS"]));
  t("completeCad: the case opener who complied nothing may complete (YOU, no SoD)", r.first.key === "completeCad" && opener.stance === "YOU" && !opener.sod, JSON.stringify(opener));
  const complier = R.viewerStance(r.first, viewer("cad.doc", ["CAD_OPS"]));
  t("completeCad: an actor who complied an item waits (SoD naming the item)", complier.stance === "WAITING" && /complied checklist item 'Board resolution'/.test(complier.sod ?? ""), JSON.stringify(complier));
  const raiser = R.viewerStance(r.first, viewer("cad.waiver", ["CAD_HEAD"]));
  t("completeCad: the raiser of an approved waiver waits (SoD naming the item)", raiser.stance === "WAITING" && /approved waiver \/ deviation on checklist item #41/.test(raiser.sod ?? ""), JSON.stringify(raiser));
  t("completeCad: makers listed → the owner label claims no server check gap", !/the server checks/.test(r.first.owner.label) && /complied no item, raised no approved waiver/.test(r.first.owner.label));
  t("completeCad: no exclusion names the opener (createdBy)", !(r.first.owner.excludes ?? []).some((x) => x.actor === "cad.maker"));
  t("cadMakerExcludes: one exclusion per listed maker, never the opener", [].concat(fn("cadMakerExcludes")({ id: 4, status: "COMPLETED", createdBy: "cad.maker", mandatoryTotal: 1, mandatoryResolved: 1, pendingDeviations: [], viewError: null, makers }, "release its limits")).map((x) => x.actor).join(",") === "cad.doc,cad.waiver");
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
  t("CAD COMPLETED with a tree: next action limitRelease (CAD checker); the opener is not excluded", r2.first.key === "limitRelease" && r2.first.owner.kind === "CAD_CHECKER"
    && !(r2.first.owner.excludes ?? []).some((x) => x.actor === "cad.maker") && R.viewerStance(r2.first, viewer("cad.maker", ["CAD_OPS"])).stance === "YOU");
  const r3 = run(post({ cad: cad("COMPLETED", { makers: [{ actor: "cad.doc", act: "COMPLIED", item: "Facility agreement" }] }), release: rel("NOT_REQUIRED") }));
  const rs = R.viewerStance(r3.first, viewer("cad.doc", ["CAD_OPS"]));
  t("limitRelease: an actor who complied an item waits (SoD 'may not release its limits')", r3.first.key === "limitRelease" && rs.stance === "WAITING" && /may not release its limits/.test(rs.sod ?? ""), JSON.stringify(rs));
  t("limitRelease: the basis names requireNotAMaker and NO_APPROVED_DECISION", /requireNotAMaker/.test(r3.first.owner.basis) && /NO_APPROVED_DECISION/.test(r3.first.owner.basis));
}
{
  // CadService.initiate (:146-157) checks a named actor only; the sanction is checked at limit release (:813-823).
  const r = run(post());
  t("openCad: the convention says the sanction is checked at limit release, not 'an approved decision' at open",
    r.first.key === "openCad" && /checked at limit release/.test(r.first.owner.basis) && !/approved decision/.test(r.first.owner.basis), r.first.owner.basis);
}
{
  // codeLead: a renderer never doubles a code the text already quotes.
  t("codeLead: a detail that already quotes its code gets no lead", fn("codeLead")("STRUCTURE_LOCKED", "Structure locked after routing — STRUCTURE_LOCKED: Structure locked after routing") === null);
  t("codeLead: a detail that does not quote its code is led by it", fn("codeLead")("REQUIRED_AWAITING", "Release recorded, yet 3 of 4 nodes are still SANCTIONED") === "REQUIRED_AWAITING");
  t("codeLead: no code → no lead", fn("codeLead")(undefined, "x") === null && fn("codeLead")("", "x") === null);
  const r = run(base({ decision: dec(), envelope: { s: "skipped", why: "PRE_SANCTION" },
    structureLock: okf({ locked: true, reasons: ["STRUCTURE_LOCKED: deal HLX-T has credit decision #7 (PENDING_APPROVAL, routed exposure 100) — the facility / collateral / sublimit structure is locked once a deal is routed for approval"], basis: "DECISION" }) }));
  t("the routed structure lock detail quotes the code once and codeLead does not add it again",
    r.s.request.code === "STRUCTURE_LOCKED" && fn("codeLead")(r.s.request.code, r.s.request.detail) === null
    && (r.s.request.detail.match(/STRUCTURE_LOCKED/g) ?? []).length === 1, r.s.request.detail);
  const r2 = run(base({ analysis: ana(2, false, 3) }));
  t("readiness BLOCKED SIMULATED_SPREAD: its reason already quotes the code (no lead)", r2.rd.evidence.code === "SIMULATED_SPREAD" && fn("codeLead")(r2.rd.evidence.code, r2.rd.evidence.reason) === null);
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
  t("YOU_SCOPE names the screen label, not the key", /does not include Disbursement & CPs/.test(R.viewerStance(r.first, viewer("credit.officer", ["CREDIT_OFFICER"], { scopeDrop: ["disbursement"] })).text));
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
t("credit.officer: Disbursement & CPs now in scope (owner default)", viewer("credit.officer", ["CREDIT_OFFICER"]).canOpen("disbursement"));
t("credit.ops: Disbursement & CPs now in scope (owner default)", viewer("credit.ops", ["CREDIT_OPS"]).canOpen("disbursement"));
// The hubs (always openable) are retired: a stage opens at its landing, else at the first tab the reader can open, and
// a stage with none in their scope opens nowhere (the stepper shows its status only).
t("rm.user: Request opens on structuring, Evidence on docintel, Review on Proposal Commentary; Release and Monitoring open nowhere (status only)",
  JSON.stringify(S.STAGES.map((x) => S.stageEntry(x.key, rmV.canOpen) ?? null)) === JSON.stringify(["structuring", "docintel", "commentary", null, null]),
  JSON.stringify(S.STAGES.map((x) => S.stageEntry(x.key, rmV.canOpen) ?? null)));
t("rm.user: a stage that opens somewhere is exactly a stage in scope", S.STAGES.every((x) => !!S.stageEntry(x.key, rmV.canOpen) === stageScope(x.key, rmV)));
const nm = (a, r, o, e) => RS.resolveNavMode(a, r, o, e).mode;
t("deal lanes default to case: RM, ANALYST, CREDIT_OFFICER, CREDIT_COMMITTEE, CAD_OPS, LOAN_OPS, LIE",
  ["RM", "ANALYST", "CREDIT_OFFICER", "CREDIT_COMMITTEE", "CAD_OPS", "LOAN_OPS", "LIE"].every((r) => nm("x", [r]) === "case"));
t("collections roles default to case (correction)", nm("c", ["COLLECTIONS_OPS"]) === "case" && nm("c", ["COLLECTIONS_HEAD"]) === "case");
t("CREDIT_HEAD holds the CREDIT lane (concessions / notings / re-rates route to it) and so defaults to case (refute minor 9)",
  JSON.stringify(RS.personasFor("credit.head", ["CREDIT_HEAD"])) === JSON.stringify(["CREDIT"])
  && nm("credit.head", ["CREDIT_HEAD"]) === "case" && RS.resolveNavMode("credit.head", ["CREDIT_HEAD"]).source === "default"
  && JSON.stringify(RS.personasFor("x", ["credit_head"])) === JSON.stringify(["CREDIT"]),
  JSON.stringify(RS.personasFor("credit.head", ["CREDIT_HEAD"])));
t("PORTFOLIO, COMPLIANCE, POLICY_APPROVER, ADMIN and no roles default to modules",
  ["PORTFOLIO", "COMPLIANCE", "POLICY_APPROVER", "ADMIN"].every((r) => nm("x", [r]) === "modules") && nm("x", []) === "modules");
t("demo.user (its held roles) and CRO default to case", nm("demo.user", ["CREDIT_OPS", "TREASURY_OPS", "RM"]) === "case" && nm("cro", ["CRO", "CREDIT_COMMITTEE"]) === "case");
t("an explicit choice wins over the role default", nm("rm.user", ["RM"], {}, "modules") === "modules" && RS.resolveNavMode("rm.user", ["RM"], {}, "modules").source === "explicit");
// ---- Quick access + "+ New deal" (docs/NAV-REDESIGN.md §2.1): pure, before the shell's canOpen filter and cap
{
  const q = (roles) => RS.quickAccessKeys("x", roles);
  const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  t("quick access · RM: Deal Pipeline, Counterparties, My Book Opportunities", eq(q(["RM"]), ["deals", "counterparties", "opportunities"]));
  t("quick access · credit officer: Deal Pipeline, Notings", eq(q(["CREDIT_OFFICER"]), ["deals", "notings"]));
  t("quick access · CAD ops: Deal Pipeline, CAD Checklist, Limits", eq(q(["CAD_OPS"]), ["deals", "cad", "limits"]));
  t("quick access · compliance: its own desk (Counterparties for KYC / screening, Audit Trail, AI Governance) ahead of the portfolio lane's",
    eq(q(["COMPLIANCE"]).slice(0, 4), ["counterparties", "audit", "governance", "dashboard"]));
  t("compliance holds Counterparties in scope (screening dispositions and the KYC sign-off are its acts)",
    (RS.FALLBACK.COMPLIANCE.items ?? []).includes("counterparties"));
  t("quick access · rule-pack sign-off roles (no lane) get Rule Packs", eq(q(["POLICY_APPROVER"]), ["rulepacks", "memotemplates", "policylibrary"]) && eq(q(["CREDIT_ADMIN"]), ["memotemplates", "policylibrary"]) && eq(q(["MODEL_RISK"]), ["rulepacks", "calibrationpreview"]));
  t("quick access · a multi-role identity leads with its most senior role's work, not a minor desk it also holds",
    eq(q(["LIE", "TREASURY_OPS", "RM", "CREDIT_OFFICER"]).slice(0, 3), ["deals", "notings", "counterparties"]));
  t("quick access · the CRO: credit decisions first, then book oversight", eq(q(["CRO"]).slice(0, 4), ["deals", "notings", "dashboard", "exposures"]));
  t("quick access · no roles → none (the shell shows no block)", eq(q([]), []));
  t("+ New deal mirrors ProtectedAction.ORIGINATE (RM, RM_HEAD, ANALYST, CREDIT_OPS)",
    ["RM", "RM_HEAD", "ANALYST", "CREDIT_OPS"].every((r) => RS.mayOriginate([r])) && !RS.mayOriginate(["CREDIT_OFFICER"])
      && !RS.mayOriginate(["COMPLIANCE"]) && !RS.mayOriginate([]) && RS.mayOriginate(["compliance", "rm"]));
  t("the Deal Pipeline is in the case-working credit / CAD / legal scopes (owner default)",
    ["CREDIT_OFFICER", "CREDIT_COMMITTEE", "CAD_OPS", "LEGAL"].every((r) => (RS.FALLBACK[r].items ?? []).includes("deals")));
  t("Proposal Commentary: an RM / RM head item, no longer in the always-in-scope set",
    (RS.FALLBACK.RM.items ?? []).includes("commentary") && (RS.FALLBACK.RM_HEAD.items ?? []).includes("commentary")
      && !(RS.FALLBACK.PORTFOLIO.items ?? []).includes("commentary"));
}
const ov = RS.parseRoleWorkspaceMaster([{ recordKey: "RM", payload: { groups: ["Originate"], navMode: "modules", caseLanding: "stage-request" } },
  { recordKey: "PORTFOLIO", payload: { navMode: "sideways", caseLanding: "../x" } }]);
t("ROLE_WORKSPACE navMode overrides the default; source role", nm("rm.user", ["RM"], ov) === "modules" && RS.resolveNavMode("rm.user", ["RM"], ov).source === "role");
t("a bad navMode / caseLanding is skipped, never thrown", ov.PORTFOLIO && ov.PORTFOLIO.navMode === undefined && ov.PORTFOLIO.caseLanding === undefined);
t("explicit beats role beats default", nm("rm.user", ["RM"], ov, "case") === "case");
t("case landing: home by default, the master's caseLanding when stated, home for see-all too",
  RS.resolveWorkspace("rm.user", ["RM"], {}).caseLanding === "home" && RS.resolveWorkspace("rm.user", ["RM"], ov).caseLanding === "stage-request"
  && RS.resolveWorkspace("demo.user", ["RM"], {}).caseLanding === "home" && RS.resolveWorkspace("demo.user", ["RM"], {}).landing === "dashboard");
t("a caseLanding naming a retired hub (stage-request) is redirected by the shell to that stage's landing for the reader",
  S.isHubKey(RS.resolveWorkspace("rm.user", ["RM"], ov).caseLanding) && S.hubRedirect(RS.resolveWorkspace("rm.user", ["RM"], ov).caseLanding, rmV.canOpen) === "structuring");
t("module landing unchanged: portfolio.manager → dashboard, rm.user → home", RS.resolveWorkspace("p", ["PORTFOLIO"], {}).landing === "dashboard" && RS.resolveWorkspace("r", ["RM"], {}).landing === "home");

/* ================================================================== 4. the case view → CaseFacts, and the fallback */
console.log("\n== 4. the case view (GET /decision/api/case/{ref}) → CaseFacts (case-view-facts.ts), locks, counts, the fallback ==");
const CV = await import(path.join(SRC, "case-view-facts.ts"));
{
  const src = fs.readFileSync(path.join(SRC, "case-view-facts.ts"), "utf8");
  const runtime = [...src.matchAll(/^import (?!type )[\s\S]*?from "([^"]+)";/gm)].map((m) => m[1]);
  t("case-view-facts.ts: its one runtime import is the dependency-free case-rules.ts (API shapes are import type)",
    JSON.stringify(runtime) === JSON.stringify(["./case-rules.ts"]), JSON.stringify(runtime));
}
// The injected React-module helpers (LimitReleaseStatus.tsx releasePosture / releaseMeaning), mirrored for node.
const posture = (rs) => (!rs ? "UNKNOWN" : !rs.totalNodes ? "NO_TREE" : rs.releaseRequiredNodes > 0 ? (rs.awaitingRelease > 0 ? "REQUIRED_AWAITING" : "REQUIRED_RELEASED") : "NOT_REQUIRED");
const DEPS = { releasePosture: posture, releaseMeaning: (rs) => `meaning of ${posture(rs)}` };
// CaseViewDtos.CaseSection, as CaseViewService builds each one.
const sOK = (facts, notStated = []) => ({ state: "OK", sources: ["GET /x/api/y"], reason: null, facts, notStated });
const sNONE = (reason) => ({ state: "NONE", sources: ["GET /x/api/y"], reason, facts: null, notStated: [] });
const sNS = (reason) => ({ state: "NOT_STATED", sources: ["GET /x/api/y"], reason, facts: null, notStated: [] });
const STRUCT_STATUS = "Deal HLX-T is APPROVED — the facility / collateral / sublimit structure is frozen after the structuring phase";
const FIN_STATUS = "FINANCIALS_LOCKED: deal HLX-T is APPROVED — financials are locked past PRICING.";
const STRUCT_DEC = "STRUCTURE_LOCKED: deal HLX-T has credit decision #7 (DECIDED APPROVE, routed exposure 950) — the structure is locked once a deal is routed for approval.";
const FIN_DEC = "FINANCIALS_LOCKED: deal HLX-T has credit decision #7 (DECIDED APPROVE) — financials are locked once a deal is routed for approval.";
const dealSec = (o = {}) => sOK({ reference: "HLX-T", status: "APPROVED", requestedAmount: 950, currency: "INR", counterpartyRef: "CP-T", counterpartyName: "Test Co",
  spreadConfirmed: true, structureLock: true, financialsLock: true, lockReasons: [STRUCT_STATUS, FIN_STATUS, STRUCT_DEC, FIN_DEC], lockBasis: "STATUS_AND_DECISION", ...o });
const latestDec = (o = {}) => ({ id: 7, status: "DECIDED", outcome: "APPROVE", requiredAuthority: "CREDIT_OFFICER", decisionMode: "SINGLE_SIGNATORY", committeeMode: false,
  quorumRequired: null, committeeLabel: null, approvalGateStageKey: null, routedBy: "credit.ops", routedExposure: 950, amount: 950, currency: "INR", finalGrade: "A",
  decidedBy: "credit.officer", deciderRole: "CREDIT_OFFICER", decidedAt: "2026-11-02T00:00:00Z", doaPackCode: "p", doaPackVersion: 1, ruleApplied: "r",
  createdAt: "2026-11-01T00:00:00Z", routingBasis: { basis: "SUM_OF_MAIN_LINE_FACILITIES", facilityCount: 2, dealExposure: 950, currency: "INR" }, ...o });
const decSec = (o = {}) => sOK({ latest: latestDec(o), historyCount: 1, approvingOfRecord: null, approvingOfRecordBasis: "b" });
const cadLatest = (o = {}) => sOK({ total: 1, cases: [], latest: { id: 4, status: "LIMIT_RELEASED", checklistKey: "k", createdBy: "cad.maker", createdAt: "t", updatedAt: "t",
  completed: true, limitReleased: true, itemCount: 5, mandatoryTotal: 5, mandatoryResolved: 5, pendingDeviations: 0, ...o } });
const ddSec = (latest, byStatus) => sOK({ total: Object.values(byStatus).reduce((a, n) => a + n, 0), byStatus,
  latest: latest && { id: 11, facilityRef: "FAC-0", drawdownNo: 1, amount: 100, currency: "INR", requestedBy: "credit.ops", requestedAt: "t", releasedAt: null, ...latest } });
/** A sanctioned, released (NOT_REQUIRED), drawn deal — every section OK, as CaseViewService answers it. */
function caseViewOf(o = {}) {
  return {
    applicationRef: "HLX-T", asOf: "2026-11-22T10:00:00Z", readOnly: true, basis: "a pure aggregation", notStatedSections: [],
    deal: dealSec(),
    proposal: sOK({ totalProposedAmount: 950, totalProposedBasis: "SINGLE_CURRENCY", totalProposedReason: null, currency: "INR", proposedByCurrency: { INR: 950 }, tenorMonths: 12,
      mainLineFacilityCount: 2, mainLineFacilityCountBasis: "b", facilities: [{ reference: "FAC-0", amount: 500, currency: "INR" }, { reference: "FAC-1", amount: 450, currency: "INR" }] }),
    spread: sOK({ versionNo: 2, confirmed: true, versionCount: 2 }),
    rating: sOK({ id: 3, finalGrade: "A", modelGrade: "A", pd: 0.01, lgd: 0.4, overridden: false, escalated: false, confirmed: true, confirmedBy: "credit.officer",
      confirmedAt: "t", approvalRequired: false, requiredAuthority: null, approvalStatus: null, createdAt: "t", pins: {} }),
    pricing: sOK({ id: 5, recommendedRate: 0.1, raroc: 0.2, hurdleRaroc: 0.15, belowHurdle: false, createdAt: "t" }),
    decision: decSec(),
    cad: cadLatest(),
    limits: sOK({ totalNodes: 4, releaseRequiredNodes: 0, awaitingRelease: 0, released: false, byStatus: { ACTIVE: 4 }, releasedBy: ["cad.checker"], releasedAt: null }),
    disbursement: ddSec({ status: "RELEASED" }, { RELEASED: 1 }),
    covenants: sOK({ total: 2, active: 2, sanctionDecisionId: 7, sanctionDecidedAt: "2026-11-02T00:00:00Z", addedAfterSanction: [], changedAfterSanction: [], afterSanctionBasis: "b" }),
    mer: sOK({ summary: { total: 0, byStatus: { OPEN: 0, CLEARED: 0 }, overdue: 0, dueSoon: 0 }, openCount: 0, openItems: [], openBasis: "b" }),
    workItems: sOK({ total: 0, openCount: 0, openItems: [], openBasis: "b" }, ["openItems[].businessDaySla / escalationOwner: no server field carries them"]),
    documents: sOK({ total: 2, verified: 2, needsReview: 0, byClassifiedType: {} }),
    analysis: sOK({ spreadConfirmed: true, periodCount: 2, lineCount: 40, simulatedLineCount: 0, simulatedBasis: "b" }),
    proposals: sOK({ versionCount: 1, latest: { id: 1, version: 1 } }),
    commentary: sOK({ total: 1, byStatus: { CONFIRMED: 1 } }),
    pricingExceptions: sOK({ total: 0, byStatus: {}, pendingCount: 0, pending: [], pendingBasis: "b" }),
    schedules: sOK({ total: 0, byStatus: {} }),
    collections: sOK({ total: 0, byStatus: {}, openCount: 0, openBasis: "b" }),
    ratingReviews: sOK({ total: 0, byStatus: {} }),
    structure: sNONE("origination-service answered the structure read with HTTP 404 — no specialised structure is set (a standard deal)"),
    validity: sOK({ configured: true, ratingId: 3, confirmed: true, grade: "A", dueDate: "2027-11-01", daysToExpiry: 300, expired: false }),
    scoringApproval: sOK({ finalGrade: "A", approvalRequired: false, requiredAuthority: null, approvalStatus: null, confirmed: true }),
    perfection: sOK({ total: 0, byStatus: {} }),
    cpGates: sOK({ facilityCount: 2, gates: [{ facilityRef: "FAC-0", canDrawdown: true, mandatoryOpen: 0, mandatoryTotal: 3, blockerCount: 0 },
      { facilityRef: "FAC-1", canDrawdown: true, mandatoryOpen: 0, mandatoryTotal: 3, blockerCount: 0 }] }),
    round: sNONE("Not read: decision #7 names no approval gate (not committee-class)"),
    counterparty: sOK({ reference: "CP-T", legalName: "Test Co", kycStatus: "VERIFIED", cddTier: "STANDARD", groupId: null, verifiedAt: null }),
    ...o,
  };
}
/** An unrouted, ready-to-route deal (spread and rating confirmed, priced; no decision; the structure open). */
const preView = (o = {}) => caseViewOf({ deal: dealSec({ status: "PRICING", structureLock: false, financialsLock: false, lockReasons: [], lockBasis: "OPEN" }),
  decision: sNONE("No credit decision for HLX-T"), round: sNONE("No decision routed — there is no committee round to read"), ...o });
const mapV = (v) => CV.factsFromCaseView("HLX-T", v, DEPS);
const runV = (v) => { const m = mapV(v); return { m, ...run(m.facts) }; };

{
  // #301 on the ONE-read path: the case view's `lifecycle` section (origination's verdict, quoted) is mapped and read
  // only where it can change the case; the same rules then quote the sanction of record.
  const lifeSec = (o = {}) => sOK({ status: "APPROVED", statusBasis: "LIFECYCLE", statusDecisionId: 7, statusChangedAt: "t", statusAttributedTo: "credit.officer",
    derivedStatus: "APPROVED", derivedBasisDecisionId: 7, expectedEvent: "DECIDED", derivation: "DERIVED", derivationReason: null, inSync: true, rule: "r", ...o });
  const referView = (o = {}) => caseViewOf({ decision: sOK({ latest: latestDec({ id: 9, outcome: "REFER", decidedAt: "2026-11-04T00:00:00Z" }), historyCount: 3,
    approvingOfRecord: { id: 7, status: "DECIDED", outcome: "APPROVE" }, approvingOfRecordBasis: "b" }), lifecycle: lifeSec(), ...o });
  const a = runV(referView());
  t("#301 case view: REFER over the APPROVE of record — the lifecycle section maps to the fact; review DONE quoting #7; pill names sanction #7",
    a.m.facts.lifecycle?.s === "ok" && a.m.facts.lifecycle.v.derivedBasisDecisionId === 7 && a.m.facts.lifecycle.v.inSync === true
    && !a.cs.contradiction && a.s.review.status === "DONE" && /credit decision #7/.test(a.s.review.detail) && /sanction #7 stands/.test(a.cs.pill.label),
    JSON.stringify([a.m.facts.lifecycle, a.s.review, a.cs.pill]));
  const b = runV(referView({ lifecycle: lifeSec({ inSync: false }) }));
  t("#301 case view: inSync false → CR-01 stays (NOT STATED naming the verdict)", !!b.cs.contradiction && /out of sync/.test(b.cs.contradiction) && b.s.review.status === "NOT_STATED");
  const c = runV(referView({ lifecycle: sNS("origination-service answered the lifecycle read with HTTP 502") }));
  t("#301 case view: the lifecycle section NOT_STATED → CR-01 stays, quoting the server's reason",
    !!c.cs.contradiction && /could not be read \(origination-service answered the lifecycle read with HTTP 502\)/.test(c.cs.contradiction), c.cs.contradiction);
  const dd2 = runV(referView({ lifecycle: undefined }));
  t("#301 case view without a lifecycle section (an older decision-service): CR-01 stays, saying the view carries none",
    !!dd2.cs.contradiction && /carries no lifecycle section/.test(dd2.cs.contradiction), dd2.cs.contradiction);
  const e = runV(caseViewOf({ lifecycle: lifeSec() }));
  t("#301 case view: an APPROVE latest row needs no verdict — lifecycle skipped NOT_CONTESTED, review SANCTIONED as before",
    e.m.facts.lifecycle?.s === "skipped" && e.m.facts.lifecycle.why === "NOT_CONTESTED" && e.s.review.label === "SANCTIONED");
}
{
  const r = runV(caseViewOf());
  t("case view, every section OK: deal / decision / summary / envelope / CAD / release map field for field",
    r.m.facts.deal.v.status === "APPROVED" && r.m.facts.decision.v.id === 7 && r.m.facts.decision.v.facilityCount === 2 && r.m.facts.summary.v.rating.finalGrade === "A"
    && r.m.facts.summary.v.pricing.raroc === 0.2 && r.m.facts.envelope.v.mainLine === 2 && r.m.facts.cad.v.status === "LIMIT_RELEASED" && r.m.facts.release.v.posture === "NOT_REQUIRED"
    && r.m.facts.release.v.active === 4 && r.m.facts.counterparty.v.kycStatus === "VERIFIED", JSON.stringify(r.m.facts.decision));
  const fan = run(post({ cad: cad("LIMIT_RELEASED"), release: rel("NOT_REQUIRED"), drawdowns: okf([dd("RELEASED")]) }));
  t("the same deal read either way gives the same stage statuses and pill (case view ≡ per-endpoint)",
    JSON.stringify(r.cs.stages.map((x) => x.status)) === JSON.stringify(fan.cs.stages.map((x) => x.status)) && r.cs.pill.state === fan.cs.pill.state && r.cs.pill.state === "DRAWN",
    `${r.cs.stages.map((x) => x.status)} ${r.cs.pill.state} vs ${fan.cs.stages.map((x) => x.status)} ${fan.cs.pill.state}`);
  t("the read path is named: one case-view read (GET /decision/api/case/HLX-T, as of …) on 'Derived from'",
    r.m.source.via === "CASE_VIEW" && r.cs.derivedFrom.some((x) => /^one case-view read \(GET \/decision\/api\/case\/HLX-T, as of 2026-11-22T10:00:00Z\)/.test(x.text)));
  t("raw rows from the quoted facts only: the latest decision, the release status (LimitReleaseStatus shape), the rating",
    r.m.decisionRow.requiredAuthority === "CREDIT_OFFICER" && r.m.raw.release.releaseRequiredNodes === 0 && r.m.raw.summary.rating.finalGrade === "A" && !("capital" in r.m.raw.summary));
}
t("caseViewProblem: a case view of this deal is usable; another deal's, a non-object or one without a deal section is not",
  CV.caseViewProblem(caseViewOf(), "HLX-T") === null && /HLX-OTHER/.test(CV.caseViewProblem({ ...caseViewOf(), applicationRef: "HLX-OTHER" }, "HLX-T"))
  && !!CV.caseViewProblem("<html>", "HLX-T") && !!CV.caseViewProblem({ applicationRef: "HLX-T" }, "HLX-T"));
{
  const r404 = CV.caseViewFallbackReason("HLX-T", "HTTP 404 — No static resource api/case/HLX-T.");
  const r503 = CV.caseViewFallbackReason("HLX-T", "HTTP 503 — decision-service unavailable");
  t("fallback reason: a 404 is a decision-service without the case view; any other failure is quoted as failed",
    /GET \/decision\/api\/case\/HLX-T\) answered HTTP 404/.test(r404) && /without the case view/.test(r404) && /failed — HTTP 503/.test(r503) && /each source on its own/.test(r503));
  const src = CV.fanOutSource("HLX-T", "HTTP 404 — No static resource");
  const f = { ...post({ cad: cad("CHECKLIST") }), via: { kind: "FAN_OUT", text: src.text } };
  const r = run(f);
  t("fallback path: the per-endpoint facts run the same rules, and the state's source says fallback and why",
    src.via === "FAN_OUT" && r.s.release.status === "IN_PROGRESS" && r.cs.derivedFrom.some((x) => /^per-endpoint reads \(fallback\): the case view read/.test(x.text)));
  const L = run(CV.loadingFacts("HLX-T"));
  t("while the case view is in flight every stage reads LOADING and the next action 'Reading the case'",
    L.cs.stages.every((x) => x.status === "LOADING") && L.first.headline === "Reading the case" && L.cs.pill.state === "LOADING");
}
{
  const reason = "the spread analysis read failed — origination-service: HTTP 503 Service Unavailable";
  const r = runV(preView({ analysis: sNS(reason) }));
  t("a NOT_STATED section is the fact's failed form with the server's reason, verbatim", r.m.facts.analysis.s === "failed" && r.m.facts.analysis.error === reason);
  t("…and the stage that needs it reads NOT STATED naming its source; state.failed lists it",
    r.s.evidence.status === "NOT_STATED" && /spread/.test(r.s.evidence.detail) && r.cs.failed.some((x) => x.source === "analysis" && x.error === reason));
}
{
  const r = runV(preView());
  t("NONE decision → the fact's none form with the server's reason; review NOT_STARTED-free (proposal drafted → IN_PROGRESS), never 'failed'",
    r.m.facts.decision.s === "none" && r.m.facts.decision.reason === "No credit decision for HLX-T" && r.s.review.status === "IN_PROGRESS" && r.first.key === "route");
  t("NONE structure → none (a standard deal): readiness Structure STANDARD", r.m.facts.structure.s === "none" && r.rd.request.facts.some((x) => x.k === "Structure" && x.v === "STANDARD"));
  t("pre-sanction gating kept: CAD / release / drawdowns / schedules … are skipped PRE_SANCTION though the view carries them",
    ["cad", "release", "drawdowns", "perfection", "cpGates", "covenants", "schedules", "mer", "collections", "ratingReviews"].every((k) => r.m.facts[k].s === "skipped" && r.m.facts[k].why === "PRE_SANCTION")
    && !r.m.facts.counted);
  t("an unrouted deal's envelope is read from the proposal section (main-line count, facility refs, basis)",
    r.m.facts.envelope.s === "ok" && r.m.facts.envelope.v.mainLine === 2 && r.m.facts.envelope.v.facilityRefs.join() === "FAC-0,FAC-1" && r.s.request.status === "DONE");
}
{
  const v = caseViewOf({ deal: dealSec({ status: "PENDING_APPROVAL" }), decision: decSec({ status: "PENDING_APPROVAL", outcome: null, decidedAt: null, decidedBy: null }) });
  const r = runV(v);
  t("a routed deal's envelope stays gated off pre-sanction (as the per-endpoint path reads it)", r.m.facts.envelope.s === "skipped");
  t("locks: the guards' reasons split by code — FINANCIALS_LOCKED to the financials lock, every other to the structure lock",
    JSON.stringify(r.m.facts.structureLock.v.reasons) === JSON.stringify([STRUCT_STATUS, STRUCT_DEC]) && JSON.stringify(r.m.facts.financialsLock.v.reasons) === JSON.stringify([FIN_STATUS, FIN_DEC])
    && r.m.facts.structureLock.v.basis === "STATUS_AND_DECISION");
  t("Request & structure: 'Structure locked after routing — <origination's reason>', code STRUCTURE_LOCKED",
    r.s.request.label === "DONE · LOCKED" && r.s.request.detail.startsWith(`Structure locked after routing — ${STRUCT_DEC}`) && r.s.request.code === "STRUCTURE_LOCKED" && r.s.request.sources.includes("structureLock"));
  t("Evidence & appraisal: 'Financials locked — <origination's reason>', code FINANCIALS_LOCKED",
    r.s.evidence.label === "DONE · LOCKED" && r.s.evidence.detail.startsWith(`Financials locked — ${FIN_DEC}`) && r.s.evidence.code === "FINANCIALS_LOCKED");
  t("readiness: Locked quotes the verdict's basis and reasons; Financial verification gains the financials lock",
    r.rd.request.facts.some((x) => x.k === "Locked" && /STATUS AND DECISION/.test(x.v) && x.source === "structureLock" && x.note.includes(STRUCT_DEC))
    && r.rd.evidence.facts.some((x) => x.k === "Financials lock" && /^locked/.test(x.v)));
}
{
  const open = dealSec({ status: "PRICING", structureLock: false, financialsLock: false, lockReasons: [], lockBasis: "OPEN" });
  const r = runV(caseViewOf({ deal: open, decision: decSec({ outcome: "REFER", decidedAt: "2026-11-03T00:00:00Z" }), analysis: sOK({ spreadConfirmed: false, periodCount: 2, lineCount: 40, simulatedLineCount: 0 }) }));
  t("REFER with origination stating the structure OPEN: Request reads DONE (not LOCKED) — 'Structure open again … rework, then re-route'",
    r.s.request.label === "DONE" && /Structure open again/.test(r.s.request.detail) && /re-route/.test(r.s.request.detail));
  t("…and Evidence follows the record (an unconfirmed spread is IN PROGRESS, not DONE · LOCKED); readiness is NOT MET, not 'routed'",
    r.s.evidence.status === "IN_PROGRESS" && /SPREAD_NOT_CONFIRMED/.test(r.s.evidence.detail) && r.rd.evidence.state === "NOT_MET" && r.rd.evidence.code === "SPREAD_NOT_CONFIRMED");
}
{
  const why = "structureLock: the lock read failed — origination-service: HTTP 404 Not Found (GET /origination/api/applications/HLX-T/locks)";
  const deal = dealSec({ structureLock: null, financialsLock: null, lockReasons: null, lockBasis: null });
  deal.notStated = [why, why.replace(/^structureLock/, "financialsLock"), why.replace(/^structureLock/, "lockReasons"), why.replace(/^structureLock/, "lockBasis")];
  const r = runV(caseViewOf({ deal }));
  t("lock read failed: the lock facts are failed with the server's own words; state.failed names them",
    r.m.facts.structureLock.s === "failed" && r.m.facts.structureLock.error === why.replace(/^structureLock: /, "")
    && r.cs.failed.some((x) => x.source === "structureLock") && r.cs.failed.some((x) => x.source === "financialsLock"));
  t("…routing still locks the structure (decision-derived), the detail names the missing verdict; readiness Locked NOT STATED",
    r.s.request.label === "DONE · LOCKED" && /lock verdict is not stated/.test(r.s.request.detail) && r.rd.request.facts.some((x) => x.k === "Locked" && x.v === "NOT STATED"));
}
{
  const r = runV(preView({ deal: dealSec({ status: "PENDING_APPROVAL", structureLock: true, financialsLock: true,
    lockReasons: ["Deal HLX-T is PENDING_APPROVAL — the facility / collateral / sublimit structure is frozen after the structuring phase", "FINANCIALS_LOCKED: deal HLX-T is PENDING_APPROVAL — financials are locked past PRICING."], lockBasis: "STATUS" }),
    proposal: sOK({ totalProposedAmount: null, totalProposedBasis: "SINGLE_CURRENCY", currency: "INR", mainLineFacilityCount: 0, facilities: [] }) }));
  t("not routed but status-locked with no facility: Request BLOCKED (a structure write is refused now), quoting origination",
    r.s.request.status === "BLOCKED" && r.s.request.code === "STRUCTURE_LOCKED" && /structure write is refused now — Deal HLX-T is PENDING_APPROVAL/.test(r.s.request.detail) && r.rd.request.state === "BLOCKED");
}
{
  const r = runV(caseViewOf({ cad: cadLatest({ status: "COMPLETED" }) }));
  const r2 = runV(preView({ summary: undefined, pricing: sNONE("No pricing of record (the risk summary's pricing is null)") }));
  t("capital is NOT STATED (the case view carries no capital section): null with its reason, readiness Capital NOT STATED",
    r.m.facts.summary.v.capital === null && /no capital section/.test(r.m.facts.summary.v.capitalNotStated) && r.rd.evidence.facts.some((x) => x.k === "Capital" && x.v === "NOT STATED"));
  t("…a confirmed, unpriced deal: the capital step says the projection is not stated (no guessed 'no capital'); evidence detail too",
    r2.first.key !== "price" && r2.steps.some((x) => x.key === "capital" && /does not state the capital projection/.test(x.headline)) && /Whether capital is projected is not stated/.test(r2.s.evidence.detail));
  t("…priced of record (which needs capital): no capital step; evidence DONE", !run(mapV(preView()).facts).steps.some((x) => x.key === "capital") && runV(preView()).s.evidence.status === "DONE");
}
{
  const r = runV(caseViewOf({ cpGates: undefined }));
  t("a section the view does not carry (an older decision-service) is failed 'the case view carries no cpGates section'",
    r.m.facts.cpGates.s === "failed" && /carries no cpGates section/.test(r.m.facts.cpGates.error));
  const r2 = runV(caseViewOf({ documents: { ...sOK({ total: 2 }), state: "MAYBE" } }));
  t("an unknown section state is never trusted: failed, naming the state", r2.m.facts.documents.s === "failed" && /MAYBE/.test(r2.m.facts.documents.error));
}
{
  const r = runV(caseViewOf({ schedules: sOK({ total: 3, byStatus: { BREACHED: 1, OVERDUE: 1, COMPLIANT: 1 } }) }));
  t("schedules COUNTED, not listed: monitoring ATTENTION · 2 from the counts; no schedule row invented",
    r.s.monitoring.status === "BLOCKED" && /^ATTENTION · 2 COVENANT TESTS/.test(r.s.monitoring.label) && r.m.facts.schedules.v.length === 0 && r.m.facts.counted.schedules.total === 3);
  t("…the next action is ONE covenantBreach step for the counted rows, on Covenants, with no invented schedule focus",
    r.first.key === "covenantBreach" && r.first.focus === undefined && /2 covenant tests are BREACHED \/ OVERDUE \(counted by the case view\)/.test(r.first.headline));
}
{
  const r = runV(caseViewOf({ collections: sOK({ total: 2, byStatus: { OPEN: 1, CLOSED: 1 }, openCount: 1 }), ratingReviews: sOK({ total: 1, byStatus: { DUE: 1 } }) }));
  const coll = r.steps.find((x) => x.key === "collectionsCase"), rrev = r.steps.find((x) => x.key === "ratingReview");
  t("collections COUNTED: one step on the Deal Workspace collections section, COLLECTIONS_UPDATE roles (no assignee is named)",
    !!coll && coll.focus === "section:collections" && coll.owner.kind === "PROTECTED_ACTION" && coll.owner.roles.includes("COLLECTIONS_OPS") && /OPEN COLLECTIONS CASE/.test(r.s.monitoring.label));
  t("rating reviews COUNTED: one ratingReview step on Risk Lab (tab:rating)", !!rrev && rrev.focus === "tab:rating" && /1 rating review is DUE/.test(rrev.headline));
}
{
  const r = runV(caseViewOf({ disbursement: ddSec({ status: "RELEASED" }, { RELEASED: 2 }) }));
  t("drawdowns COUNTED (2 released, only the latest quoted): pill DRAWN; Drawn never shows a partial sum as the total",
    r.cs.pill.state === "DRAWN" && r.rd.release.facts.some((x) => x.k === "Drawn" && /^2 released · amounts not stated/.test(x.v)));
  const one = runV(caseViewOf());
  t("…one released drawdown, the latest: Drawn quotes its amount per currency", one.rd.release.facts.some((x) => x.k === "Drawn" && /INR 100/.test(x.v)));
}
{
  const r = runV(caseViewOf({ disbursement: ddSec({ status: "DRAFT" }, { DRAFT: 2 }), cpGates: sOK({ facilityCount: 1, gates: [{ facilityRef: "FAC-0", canDrawdown: false, mandatoryOpen: 2, mandatoryTotal: 3, blockerCount: 2 }] }) }));
  const auth = r.steps.filter((x) => x.key === "authorizeDrawdown");
  const other = runV(caseViewOf({ disbursement: ddSec({ status: "RELEASED" }, { RELEASED: 1, DRAFT: 1 }) }));
  t("latest DRAFT drawdown: authorise it (requester excluded); a DRAFT counted beyond the latest gets ONE step of its own, no invented drawdown",
    auth[0]?.ref?.drawdownId === 11 && auth[0].owner.excludes[0].actor === "credit.ops"
    && other.first.key === "authorizeDrawdown" && other.first.ref === undefined && /1 other DRAFT drawdown \(counted by the case view\)/.test(other.first.headline));
  t("the server's CP gate shut with counted blockers: blockedBy CP_GATE names the count, not an invented code",
    auth[0].blockedBy?.code === "CP_GATE" && /2 of 3 mandatory open; 2 blockers, codes not listed by the case view/.test(auth[0].blockedBy.text));
  const a = runV(caseViewOf({ disbursement: ddSec({ status: "AUTHORIZED" }, { AUTHORIZED: 1 }) }));
  t("latest AUTHORIZED drawdown, no authoriser quoted: the release step says the case view does not name the authoriser",
    a.first.key === "releaseDrawdown" && /does not name the authoriser/.test(a.first.owner.label) && a.m.facts.drawdowns.v[0].authorizedBy === null);
}
{
  const r = runV(caseViewOf({ cad: cadLatest({ status: "IN_PROGRESS", pendingDeviations: 2 }), limits: sOK({ totalNodes: 0, releaseRequiredNodes: 0, awaitingRelease: 0, released: false, byStatus: {}, releasedBy: [] }),
    disbursement: ddSec(null, {}) }));
  t("CAD deviations COUNTED: '2 waivers / deviations awaiting approval', no completeCad, one deviationApproval step (no invented id)",
    /2 waivers \/ deviations awaiting approval/.test(r.s.release.detail) && !r.steps.some((x) => x.key === "completeCad")
    && r.steps.some((x) => x.key === "deviationApproval" && /2 pending waivers \/ deviations on CAD case #4/.test(x.headline)) && r.m.facts.cad.v.pendingDeviations === null);
}
{
  const item = { taskRef: "T1", subjectType: "Rating", taskType: "RATING_APPROVAL", queueKey: "q", assignee: null, status: "OPEN", priority: 1, dueAt: null, slaHours: null,
    slaBreached: false, reworkCycle: 0, createdBy: "analyst.user", createdAt: "t", ownerRole: "CREDIT_COMMITTEE", ownerRoleKey: "payload.requiredAuthority" };
  const r = runV(preView({ rating: sOK({ id: 3, finalGrade: "BBB", modelGrade: "A", confirmed: false, approvalStatus: "PENDING_APPROVAL", requiredAuthority: "CRO", overridden: true }),
    workItems: sOK({ total: 1, openCount: 1, openItems: [item] }) }));
  t("work items: the payload key the view quotes as ownerRole is put back under its own name → approveOverride authority",
    r.m.facts.tasks.v[0].payload.requiredAuthority === "CREDIT_COMMITTEE" && r.first.key === "approveOverride" && r.first.owner.authority === "CREDIT_COMMITTEE");
}
{
  const r = runV(caseViewOf());
  t("fields the case view does not carry read NOT STATED, never 0 / false: decision conditions, deviations, COI flag",
    r.m.facts.decision.v.conditions === null && r.m.facts.decision.v.requireCoiAttestation === null && R.gapOf(r.m.facts.decision, "conditions")
    && r.rd.sanction.facts.some((x) => x.k === "Conditions" && x.v === "NOT STATED"));
  t("…an unknown COI flag shows the COI tab (the conditional-tab rule)", S.stageTabs("review", { syndicated: null, committeeMode: r.m.facts.decision.v.committeeMode, coiRequired: r.m.facts.decision.v.requireCoiAttestation }).some((x) => x.key === "coi"));
  const c = runV(caseViewOf({ covenants: sOK({ total: 3, active: 3, addedAfterSanction: [21], changedAfterSanction: [22], afterSanctionBasis: "b" }) }));
  const n = runV(caseViewOf({ covenants: { ...sOK({ total: 1, active: 1, addedAfterSanction: null, changedAfterSanction: null }), notStated: ["addedAfterSanction / changedAfterSanction: no approving decision of record"] } }));
  t("covenants: added / changed after sanction as the server compared them (ids kept); without a sanction the comparison is NOT STATED",
    c.m.facts.covenants.v.addedAfterSanction === 1 && c.m.facts.covenants.v.addedIds[0] === 21 && c.m.facts.covenants.v.changedIds[0] === 22
    && /no approving decision of record/.test(n.m.facts.covenants.v.afterSanctionNotStated));
}
{
  const r = runV(caseViewOf({ cad: cadLatest({ status: "COMPLETED" }), disbursement: ddSec(null, {}), limits: sOK({ totalNodes: 0, releaseRequiredNodes: 0, awaitingRelease: 0, released: false, byStatus: {}, releasedBy: [] }),
    mer: sOK({ summary: { total: 1, byStatus: { CLEARED: 1 }, overdue: 0, dueSoon: 0 }, openCount: 0, openItems: [] }) }));
  t("MER counted from its summary: one CLEARED item is an obligation (monitoring IN PROGRESS) though no open item is listed",
    r.s.monitoring.status === "IN_PROGRESS" && r.m.facts.counted.mer.total === 1 && r.m.facts.mer.v.length === 0);
}
{
  const reason = "origination-service answered the application read with HTTP 404 Not Found";
  const r = runV({ ...caseViewOf({ deal: sNS(reason) }), notStatedSections: ["deal"] });
  t("deal NOT_STATED: the deal fact is failed with the server's reason; both lock facts are unknown (never 'open')",
    r.m.facts.deal.error === reason && r.m.facts.structureLock.s === "failed" && /deal section is not stated/.test(r.m.facts.financialsLock.error));
  t("…the next action is not stated naming the deal record; the read path lists the not-stated sections",
    r.first.key === "notStated" && /deal record/.test(r.first.headline) && /not stated there: deal/.test(r.m.source.text));
}

/* ================================================================== 5. the workflow tracker (LIFECYCLE-PLAN §6) */
console.log("\n== 5. the workflow tracker: owner verdict, stage SLA and strip, only while the tracker follows evidence ==");
{
  const trk = (tracking, stages = []) => sOK({ instance: { status: "ACTIVE", currentStageKey: "APPROVAL", definitionCode: "d", definitionVersion: 1 }, tracking, stages });
  const follows = { followsEvidence: true, gapStageKey: null, gapReason: null, lastEvidenceAct: "CREDIT_DECISION_ROUTED", catchUpMode: "OFF",
    stageSla: { stageKey: "APPROVAL", slaBasis: "DECLARED", slaHours: 48, slaDueAt: "2026-11-25T10:00:00Z", slaBreached: false },
    owner: { basis: "DOMAIN_ROW", assignee: "credit.officer", dedupeKey: "DEC:41", taskRef: "WI-9", queueKey: "approval.queue", reason: "the open approval item" } };
  const ok = CV.trackerFromCaseView({ ...caseViewOf(), tracker: trk(follows) }, "HLX-T");
  const own = CV.trackedOwner(ok);
  t("tracker follows evidence: the owner is the verdict's assignee with its basis (from the open queue item DEC:41)",
    ok.state === "OK" && own && own.who === "credit.officer" && own.basis === "DOMAIN_ROW" && /DEC:41/.test(own.text), JSON.stringify(own));
  const sla = CV.stageSlaView(ok);
  t("…the stage SLA is tracking.stageSla (DECLARED: due date, not breached)", sla.dueAt === "2026-11-25T10:00:00Z" && sla.tone === "ok", JSON.stringify(sla));
  const gap = CV.trackerFromCaseView({ ...caseViewOf(), tracker: trk({ ...follows, followsEvidence: false, gapStageKey: "RATING", gapReason: "no evidence for RATING" }) }, "HLX-T");
  t("tracker does NOT follow evidence: no verdict owner (the queue-item display stays), the reason is the tracker's own gap",
    CV.trackedOwner(gap) === null && /does not follow this deal's evidence at stage RATING — no evidence for RATING/.test(CV.ownerNotTrackedText(gap)));
  t("…and the stage SLA is NOT STATED with that reason; the strip is hidden",
    CV.stageSlaView(gap).value === "NOT_STATED" && /gap at RATING/.test(CV.stageSlaView(gap).title) && !CV.trackerFollows(gap));
  const nt = CV.trackerFromCaseView({ ...caseViewOf(), tracker: trk({ ...follows, owner: { basis: "NOT_TRACKED", reason: "r" } }) }, "HLX-T");
  t("a NOT_TRACKED verdict is never used as the owner", CV.trackedOwner(nt) === null);
  t("NO_SLA reads 'No SLA declared'", CV.stageSlaView(CV.trackerFromCaseView({ ...caseViewOf(), tracker: trk({ ...follows, stageSla: { slaBasis: "NO_SLA" } }) }, "HLX-T")).label === "No SLA declared");
  const none = CV.trackerFromCaseView({ ...caseViewOf(), tracker: sNONE("No workflow instance for HLX-T") }, "HLX-T");
  const ns = CV.trackerFromCaseView({ ...caseViewOf(), tracker: sNS("the workflow instance read failed — workflow-service: HTTP 503") }, "HLX-T");
  const older = CV.trackerFromCaseView(caseViewOf(), "HLX-T");
  t("NONE / NOT_STATED / a view without the section: no verdict owner, the SLA NOT STATED with the reason",
    none.state === "NONE" && CV.trackedOwner(none) === null && ns.state === "NOT_STATED" && /HTTP 503/.test(CV.stageSlaView(ns).title)
    && older.state === "NOT_STATED" && /carries no tracker section/.test(older.reason));
  t("factsFromCaseView carries the tracker on raw.tracker", CV.factsFromCaseView("HLX-T", { ...caseViewOf(), tracker: trk(follows) }, DEPS).raw.tracker.state === "OK");
  const L = CV.trackerStageLabel;
  t("strip labels: EVIDENCED · attributed to X (ok, ticked) / NOT RECORDED (warn) / GATE / DECLINED is bad and never a tick",
    L({ stageKey: "APPROVAL", status: "COMPLETE", completionBasis: "EVIDENCED", attributedTo: "credit.officer" }).label === "EVIDENCED · attributed to credit.officer"
    && /^GATE/.test(L({ stageKey: "APPROVAL", status: "COMPLETE", completionBasis: "GATE" }).label)
    && L({ stageKey: "APPROVAL", status: "DECLINED" }).tone === "bad" && L({ stageKey: "APPROVAL", status: "DECLINED" }).done === false);
  // #20: the server retires a stage behind a later act as SKIPPED + completionBasis NOT_RECORDED (EvidenceService.retireNotRecorded).
  const nr = L({ stageKey: "PRICING", status: "SKIPPED", completionBasis: "NOT_RECORDED", evidenceKind: "CREDIT_DECISION", evidenceRef: "DEC:41" });
  t("a SKIPPED / NOT_RECORDED stage (the server's shape) reads NOT RECORDED in warn, naming the act it passed behind — never a neutral SKIPPED",
    nr.label === "NOT RECORDED" && nr.tone === "warn" && nr.done === false && nr.title === "PRICING passed without a recorded act behind CREDIT_DECISION DEC:41", JSON.stringify(nr));
  t("…a deliberate SKIPPED (no NOT_RECORDED basis) stays a neutral SKIPPED", L({ stageKey: "KYC_CDD", status: "SKIPPED" }).label === "SKIPPED");
  // #19: a declined deal — the server closes APPROVAL COMPLETE / EVIDENCED and sets the INSTANCE DECLINED.
  const decl = CV.trackerFromWorkflowView({ instance: { status: "DECLINED", currentStageKey: "APPROVAL" }, tracking: { ...follows, owner: { basis: "CLOSED" } },
    stages: [{ stageKey: "RATING", status: "COMPLETE", completionBasis: "EVIDENCED", attributedTo: "risk.analyst" },
      { stageKey: "APPROVAL", status: "COMPLETE", completionBasis: "EVIDENCED", attributedTo: "cro", evidenceRef: "DEC:7" }] }, null, "HLX-T");
  const dl = CV.trackerStageLabels(decl);
  const ap = dl.find((x) => x.stageKey === "APPROVAL");
  t("a DECLINED instance labels its cursor stage DECLINED (bad, never ticked), though the stage row is COMPLETE / EVIDENCED",
    ap && ap.label === "DECLINED" && ap.tone === "bad" && ap.done === false && dl.find((x) => x.stageKey === "RATING").done === true, JSON.stringify(dl));
  const wd = CV.trackerStageLabels(CV.trackerFromWorkflowView({ instance: { status: "WITHDRAWN", currentStageKey: "INTAKE" }, tracking: follows,
    stages: [{ stageKey: "INTAKE", status: "IN_PROGRESS" }, { stageKey: "RATING", status: "PENDING" }] }, null, "HLX-T"));
  t("a WITHDRAWN instance: the cursor stage reads WITHDRAWN (neutral) and no stage reads CURRENT",
    wd[0].label === "WITHDRAWN" && wd[0].tone === "neutral" && wd.every((x) => x.label !== "CURRENT"), JSON.stringify(wd));
  // #21: a closed instance runs no stage SLA, whatever the stageSla block (an older server still states DECLARED / breached).
  const wdT = CV.trackerFromWorkflowView({ instance: { status: "WITHDRAWN", currentStageKey: "INTAKE" },
    tracking: { ...follows, stageSla: { stageKey: "INTAKE", slaBasis: "DECLARED", slaDueAt: "2026-11-20T10:00:00Z", slaBreached: true } }, stages: [] }, null, "HLX-T");
  const wsla = CV.stageSlaView(wdT);
  t("a WITHDRAWN instance's stage SLA reads 'Closed · WITHDRAWN' (no due date, no tone) — never BREACHED",
    wsla.value === "CLOSED" && wsla.label === "Closed · WITHDRAWN" && wsla.dueAt === null && wsla.tone === null, JSON.stringify(wsla));
  const csla = CV.stageSlaView(CV.trackerFromWorkflowView({ instance: { status: "DECLINED", currentStageKey: "APPROVAL" },
    tracking: { ...follows, stageSla: { stageKey: "APPROVAL", slaBasis: "CLOSED", reason: "the lifecycle is DECLINED" } }, stages: [] }, null, "HLX-T"));
  t("…the server's slaBasis CLOSED reads 'Closed · DECLINED' quoting its reason",
    csla.value === "CLOSED" && csla.label === "Closed · DECLINED" && /the lifecycle is DECLINED/.test(csla.title), JSON.stringify(csla));
  // #22: votesCast counts dissents too — never shown as "N of Q votes".
  const gateOwner = (gate) => CV.trackedOwner(CV.trackerFromCaseView({ ...caseViewOf(), tracker: trk({ ...follows, owner: { basis: "LIVE_GATE", assignee: "credit.officer", gate } }) }, "HLX-T"));
  const g1 = gateOwner({ mode: "COMMITTEE", quorum: 2, votesCast: 2, approvals: 0, dissents: 2 });
  t("a live gate with approvals stated reads '0 of 2 approving · 2 dissents', never '2 of 2 votes'",
    /\(COMMITTEE, 0 of 2 approving · 2 dissents\)/.test(g1.text) && !/2 of 2/.test(g1.text), g1.text);
  const g2 = gateOwner({ mode: "COMMITTEE", quorum: 2, votesCast: 2 });
  t("…a gate with only votesCast reads '2 votes cast · quorum 2'", /\(COMMITTEE, 2 votes cast · quorum 2\)/.test(g2.text) && !/2 of 2/.test(g2.text), g2.text);
  const direct = CV.trackerFromWorkflowView(null, null, "HLX-T");
  t("the workflow view read directly: a 404 (null) is NONE, an error is NOT_STATED, a view without tracking is NOT_STATED",
    direct.state === "NONE" && CV.trackerFromWorkflowView(null, "HTTP 502", "HLX-T").state === "NOT_STATED"
    && CV.trackerFromWorkflowView({ instance: {}, stages: [] }, null, "HLX-T").state === "NOT_STATED");
}

/* ================================================================== summary */
const total = pass + fail;
console.log(`\ncase-rules selftest: ${pass} passed, ${fail} failed (${total} cases; minimum ${MIN_CASES})`);
if (total < MIN_CASES) console.log(`  FAIL  fewer than ${MIN_CASES} cases ran`);
process.exit(fail || total < MIN_CASES ? 1 : 0);
