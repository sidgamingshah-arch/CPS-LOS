#!/usr/bin/env node
/**
 * work-items-selftest — My Workspace's queue rules, table-driven (docs/CASE-NAV-PLAN.md §9, U2).
 *
 *   node frontend/scripts/work-items-selftest.mjs        (plain node 22, no flags; read-only, no HTTP)
 *
 * It imports the dependency-free sources directly (node strips their types): pages/work-items.ts,
 * case-rules.ts, case-stages.ts, role-scope.ts and authz.ts, and builds a REAL Viewer from authz +
 * role-scope, so a stance asserted here is the stance My Workspace computes. It also reads the Java code
 * that WRITES each WorkItem payload and asserts the keys work-items.ts reads are the keys written there
 * (pricingExceptionId / authority, cadCaseId, deviationId, notingRef / approverRole, requiredAuthority /
 * committeeMode, stageKey), that ENGINE_STAGE_TO_CASE covers every seeded WORKFLOW_DEFINITION stage key, and
 * that DEAL_STATUS_TO_CASE names only real ApplicationStatus values.
 *
 * Exit 0 when every case passes and at least MIN_CASES ran; 1 otherwise.
 */
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(HERE, "..", "src");
const ROOT = path.resolve(HERE, "..", "..");
const MIN_CASES = 60;

process.removeAllListeners("warning"); // node's ExperimentalWarning for type stripping is not a failure
const W = await import(path.join(SRC, "pages", "work-items.ts"));
const R = await import(path.join(SRC, "case-rules.ts"));
const S = await import(path.join(SRC, "case-stages.ts"));
const RS = await import(path.join(SRC, "role-scope.ts"));
const AZ = await import(path.join(SRC, "authz.ts"));

let pass = 0, fail = 0;
const t = (name, cond, detail = "") => {
  if (cond) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}${detail ? `  — ${detail}` : ""}`); }
};
const java = (rel) => { try { return fs.readFileSync(path.join(ROOT, rel), "utf8"); } catch { return null; } };

/* ------------------------------------------------------------------ a real Viewer */
const OPENABLE = new Set(["cockpit", "committee", "risklab", "pricinglab", "cad", "notings", "ipnotes", "workflowtracker", "casework"]);
function viewer(actor, roles, { cannotOpen = [] } = {}) {
  return {
    actor, roles, lanes: RS.personasFor(actor, roles),
    canOpen: (k) => OPENABLE.has(k) && !cannotOpen.includes(k), labelOf: (k) => `<${k}>`,
    holdsAny: (set) => roles.some((r) => set.includes(String(r).toUpperCase())),
    meets: (a) => AZ.meetsAuthority(roles, a),
    atLeast: (min) => AZ.canRole(min, roles),
    same: (a, b) => AZ.sameActor(a, b),
  };
}
const CO = viewer("credit.officer", ["CREDIT_OFFICER"]);
const CC = viewer("credit.committee", ["CREDIT_COMMITTEE"]);
const CAD = viewer("cad.maker", ["CAD_OPS"]);
const OPS = viewer("credit.ops", ["CREDIT_OPS"]);
const RM = viewer("rm.user", ["RM"]);
const NOROLES = viewer("someone", []);

/* ------------------------------------------------------------------ builders */
let seq = 0;
const item = (o = {}) => W.narrowWorkItem({
  taskRef: `TSK-${String(++seq).padStart(6, "0")}`, subjectType: "CreditDecision", subjectRef: "HLX-2026-AAAAAA",
  taskType: "CREDIT_DECISION_APPROVAL", queueKey: "approval.queue", assignee: null, status: "ASSIGNED",
  createdBy: "router.x", reworkCycle: 0, dueAt: null, slaBreached: false, createdAt: "2026-11-20T00:00:00Z",
  payload: {}, ...o,
});
const dec = (payload, o = {}) => item({ payload: { decisionId: 1, ...payload }, ...o });
const cadView = (o = {}) => ({
  cadCase: { id: 4, applicationRef: "HLX-2026-CADCAD", status: "CHECKLIST", createdBy: "cad.officer", ...(o.cadCase ?? {}) },
  items: o.items ?? [
    { id: 1, mandatory: true, status: "PENDING", description: "Sanction letter", updatedBy: null },
    { id: 2, mandatory: true, status: "COMPLIED", description: "Board resolution", updatedBy: "cad.other" },
    { id: 3, mandatory: false, status: "PENDING", description: "Optional", updatedBy: null },
  ],
  deviations: o.deviations ?? [],
});
const cadItem = (o = {}) => item({ subjectType: "CadCase", subjectRef: "HLX-2026-CADCAD", taskType: "CAD_DOCUMENTATION", queueKey: "cad.queue", payload: { cadCaseId: 4 }, ...o });
const ok = (raw) => ({ s: "ok", v: W.narrowCadView(raw) });

/* ================================================================== 1. vocabulary */
console.log("\n== 1. vocabulary and the payload keys the writers use ==");
t("STAGE_SEQUENCE equals case-stages STAGE_KEYS", JSON.stringify(W.STAGE_SEQUENCE) === JSON.stringify(S.STAGE_KEYS));
t("TILE_KEYS is the five stages then other", JSON.stringify(W.TILE_KEYS) === JSON.stringify([...S.STAGE_KEYS, "other"]));
for (const k of ["COMMITTEE_VOTE", "CAD_ITEM_UPDATE", "CAD_CHECKER"]) {
  t(`WORK_ROLE_SETS.${k} equals case-rules ROLE_SETS.${k}`, JSON.stringify([...W.WORK_ROLE_SETS[k]].sort()) === JSON.stringify([...R.ROLE_SETS[k]].sort()));
}
const seeder = java("config-service/src/main/java/com/helix/config/seed/RulePackSeeder.java");
const seededKeys = seeder ? [...new Set([...seeder.matchAll(/stageQ?\("([A-Z][A-Z_]+)"/g)].map((m) => m[1]))] : [];
t("the seeded WORKFLOW_DEFINITION stage keys were read", seededKeys.length >= 10, String(seededKeys.length));
t("ENGINE_STAGE_TO_CASE maps every seeded stage key", seededKeys.every((k) => k in W.ENGINE_STAGE_TO_CASE), seededKeys.filter((k) => !(k in W.ENGINE_STAGE_TO_CASE)).join(","));
t("ENGINE_STAGE_TO_CASE maps INTAKE → request, CAPITAL_PROJECTION → evidence, APPROVAL → review, DOCUMENTATION → release, RAROC_TRACKING → monitoring",
  W.ENGINE_STAGE_TO_CASE.INTAKE === "request" && W.ENGINE_STAGE_TO_CASE.CAPITAL_PROJECTION === "evidence" && W.ENGINE_STAGE_TO_CASE.APPROVAL === "review"
  && W.ENGINE_STAGE_TO_CASE.DOCUMENTATION === "release" && W.ENGINE_STAGE_TO_CASE.RAROC_TRACKING === "monitoring");
const enums = java("helix-common/src/main/java/com/helix/common/model/Enums.java");
const appStatuses = enums ? (enums.match(/enum ApplicationStatus\s*\{([^}]*)\}/)?.[1] ?? "").replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "").split(/[\s,]+/).filter((x) => /^[A-Z_]+$/.test(x)) : [];
t("ApplicationStatus was read (13 values, no CANCELLED)", appStatuses.length === 13 && !appStatuses.includes("CANCELLED"), appStatuses.join(","));
t("DEAL_STATUS_TO_CASE names only real ApplicationStatus values", Object.keys(W.DEAL_STATUS_TO_CASE).every((k) => appStatuses.includes(k)));
t("DEAL_STATUS_TO_CASE maps every status but WITHDRAWN", appStatuses.filter((s) => s !== "WITHDRAWN").every((s) => s in W.DEAL_STATUS_TO_CASE) && !("WITHDRAWN" in W.DEAL_STATUS_TO_CASE));
const pex = java("risk-service/src/main/java/com/helix/risk/service/PricingExceptionService.java") ?? "";
t("PricingExceptionService writes pricingExceptionId and `authority` (not requiredAuthority) on the queue item",
  /"pricingExceptionId", saved\.getId\(\)/.test(pex) && /"authority", saved\.getRequiredAuthority\(\),\s*\n\s*"requiredLevels"/.test(pex));
const dqm = java("decision-service/src/main/java/com/helix/decision/service/DecisionQueueMirror.java") ?? "";
t("DecisionQueueMirror writes requiredAuthority / committeeMode / cadCaseId", /payload\.put\("requiredAuthority"/.test(dqm) && /payload\.put\("committeeMode"/.test(dqm) && /payload\.put\("cadCaseId"/.test(dqm));
const cadSvc = java("decision-service/src/main/java/com/helix/decision/service/CadService.java") ?? "";
t("CadService writes deviationId + cadCaseId on CAD_DEVIATION_APPROVAL", /"CAD_DEVIATION_APPROVAL"[\s\S]{0,300}"deviationId", saved\.getId\(\), "cadCaseId"/.test(cadSvc));
t("CadService CAD_CHECKER_ROLES matches WORK_ROLE_SETS.CAD_CHECKER", /CAD_CHECKER_ROLES = java\.util\.Set\.of\("CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN"\)/.test(cadSvc));
const nsvc = java("decision-service/src/main/java/com/helix/decision/service/NotingService.java") ?? "";
t("NotingService writes notingRef + approverRole", /"notingRef", saved\.getNotingRef\(\)/.test(nsvc) && /"approverRole", approverRole/.test(nsvc));
const risk = java("risk-service/src/main/java/com/helix/risk/service/RiskService.java") ?? "";
t("RiskService writes requiredAuthority on RATING_APPROVAL", /"RATING_APPROVAL"[\s\S]{0,300}"requiredAuthority", authority/.test(risk));
const eng = java("workflow-service/src/main/java/com/helix/workflow/service/WorkflowEngine.java") ?? "";
t("WorkflowEngine writes stageKey on the STAGE_<KEY> entry item", /payload\.put\("stageKey", stage\.getStageKey\(\)\)/.test(eng) && /"STAGE_" \+ stage\.getStageKey\(\)/.test(eng));
const ipn = java("origination-service/src/main/java/com/helix/origination/service/IpNoteService.java") ?? "";
t("IpNoteService APPROVAL_AUTHORITY matches WORK_ROLE_SETS.IP_NOTE_APPROVAL",
  /APPROVAL_AUTHORITY = Set\.of\(\s*"CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO", "BOARD_COMMITTEE"\)/.test(ipn));
const wsrc = fs.readFileSync(path.join(SRC, "pages", "work-items.ts"), "utf8");
t("work-items.ts has no runtime import (import type only)", !/^import (?!type )/m.test(wsrc));

/* ================================================================== 2. taskPlace */
console.log("\n== 2. where an item sits (taskPlace) ==");
{
  const p = W.taskPlace(dec({ requiredAuthority: "CREDIT_OFFICER", committeeMode: false }));
  t("decision (single signatory) → review · Record the credit decision · cockpit · its own deal", p.stage === "review" && p.screen === "cockpit" && p.deal === "HLX-2026-AAAAAA" && p.headline === "Record the credit decision");
  const c = W.taskPlace(dec({ requiredAuthority: "CREDIT_COMMITTEE", committeeMode: true }));
  t("decision (committee) → Vote in the committee · committee", c.screen === "committee" && c.headline === "Vote in the committee");
  const r = W.taskPlace(item({ subjectType: "Rating", taskType: "RATING_APPROVAL", payload: { requiredAuthority: "CREDIT_OFFICER" } }));
  t("rating approval → evidence · risklab tab:rating", r.stage === "evidence" && r.screen === "risklab" && r.focus === "tab:rating");
  const x = W.taskPlace(item({ subjectType: "PricingException", taskType: "PRICING_EXCEPTION_APPROVAL", payload: { pricingExceptionId: 42, authority: "CREDIT_OFFICER" } }));
  t("pricing exception → evidence · pricinglab exception:<pricingExceptionId>", x.stage === "evidence" && x.screen === "pricinglab" && x.focus === "exception:42");
  const d = W.taskPlace(cadItem());
  t("CAD documentation → release · cad case:<cadCaseId> · the item's deal", d.stage === "release" && d.screen === "cad" && d.focus === "case:4" && d.deal === "HLX-2026-CADCAD");
  const v = W.taskPlace(item({ subjectType: "CadCase", subjectRef: "HLX-2026-CADCAD", taskType: "CAD_DEVIATION_APPROVAL", payload: { deviationId: 2, cadCaseId: 9 } }));
  t("CAD deviation → release · cad case:<cadCaseId>", v.stage === "release" && v.focus === "case:9" && v.headline === "Decide the waiver / deviation");
  const n = W.taskPlace(item({ subjectType: "Noting", subjectRef: "NTG-1", taskType: "NOTING_APPROVAL", payload: { notingRef: "NTG-1", approverRole: "CREDIT_OFFICER" } }));
  t("noting → Other · notings noting:<notingRef> · no deal (the item names none)", n.stage === "other" && n.focus === "noting:NTG-1" && n.deal === null);
  const ip = W.taskPlace(item({ subjectType: "IpNote", subjectRef: "IPN-9", taskType: "IP_NOTE_APPROVAL", payload: { ipNoteRef: "IPN-9" } }));
  t("IP note → Other · ipnotes note:<ref> · no deal", ip.stage === "other" && ip.screen === "ipnotes" && ip.focus === "note:IPN-9" && ip.deal === null);
  const e = W.taskPlace(item({ subjectType: "WorkflowInstance", taskType: "STAGE_CAPITAL_PROJECTION", payload: { stageKey: "CAPITAL_PROJECTION" } }));
  t("engine stage item → ENGINE · ENGINE_STAGE_TO_CASE stage · workflowtracker stage:<key>", e.kind === "ENGINE" && e.stage === "evidence" && e.focus === "stage:CAPITAL_PROJECTION");
  const eu = W.taskPlace(item({ subjectType: "WorkflowInstance", taskType: "STAGE_NEW_THING", payload: { stageKey: "NEW_THING" } }));
  t("an unmapped engine key reads Other (never guessed)", eu.stage === "other");
  const o = W.taskPlace(item({ subjectType: "Deal", subjectRef: "SB-1", taskType: "SB_REVIEW" }));
  t("an unknown task type → Other · no screen (its subject's own route)", o.stage === "other" && o.screen === null && o.kind === "OTHER");
  t("a pricing item with no pricingExceptionId has no focus", W.taskPlace(item({ taskType: "PRICING_EXCEPTION_APPROVAL", subjectType: "PricingException", payload: {} })).focus === undefined);
}

/* ================================================================== 3. classifyTask */
console.log("\n== 3. the viewer's stance (classifyTask) ==");
{
  const c = (it, v, cv, more) => W.classifyTask(it, v, cv, more);
  const a = c(dec({ requiredAuthority: "CREDIT_OFFICER", committeeMode: false }, { assignee: "credit.officer" }), CO);
  t("credit officer holds CREDIT_OFFICER → Needs my action", a.bucket === "mine" && /CREDIT OFFICER/.test(a.stance));
  const b = c(dec({ requiredAuthority: "BOARD_COMMITTEE", committeeMode: true }, { assignee: "credit.officer" }), CO);
  t("credit officer on a BOARD_COMMITTEE committee item → Waiting on BOARD COMMITTEE", b.bucket === "waiting" && /Waiting on BOARD COMMITTEE/.test(b.stance));
  const s = c(dec({ requiredAuthority: "CREDIT_COMMITTEE", committeeMode: true }, { assignee: "credit.committee", createdBy: "credit.committee" }), CC);
  t("a committee item the viewer routed → Waiting on others with the SoD reason", s.bucket === "waiting" && s.sod === "You routed this decision; the router may not vote (SoD)");
  const s2 = c(dec({ requiredAuthority: "CREDIT_COMMITTEE", committeeMode: true }, { assignee: "credit.committee", createdBy: "credit.committee", reworkCycle: 1 }), CC);
  t("on a rework item createdBy is the SENDER: no router SoD is claimed", s2.bucket === "mine" && !s2.sod);
  const s3 = c(dec({ requiredAuthority: "CREDIT_OFFICER", committeeMode: false }, { assignee: "credit.officer", createdBy: "credit.officer" }), CO);
  t("single-signatory: no router exclusion is claimed (the server holds none outside committee)", s3.bucket === "mine" && !s3.sod);
  const na = c(dec({ committeeMode: false }, { assignee: "credit.officer" }), CO);
  t("a decision item with no requiredAuthority → waiting, said, never guessed", na.bucket === "waiting" && /states no required authority/.test(na.stance));
  const scope = c(dec({ requiredAuthority: "CREDIT_OFFICER" }, { assignee: "credit.officer" }), viewer("credit.officer", ["CREDIT_OFFICER"], { cannotOpen: ["cockpit"] }));
  t("holds the authority but the scope lacks the screen → still mine, the scope gap stated", scope.bucket === "mine" && scope.scopeGap && /your workspace scope does not include <cockpit>/.test(scope.stance));

  const rt = (auth, assignee = "credit.officer") => item({ subjectType: "Rating", taskType: "RATING_APPROVAL", assignee, payload: { requiredAuthority: auth } });
  t("rating approval at CREDIT_OFFICER → mine for credit officer", c(rt("CREDIT_OFFICER"), CO).bucket === "mine");
  t("rating approval at CREDIT_COMMITTEE → waiting for credit officer", c(rt("CREDIT_COMMITTEE"), CO).bucket === "waiting");
  t("rating approval at CREDIT_OFFICER → mine for a CREDIT_COMMITTEE holder (out-ranks it)", c(rt("CREDIT_OFFICER", "credit.committee"), CC).bucket === "mine");

  const px = (payload, o = {}) => item({ subjectType: "PricingException", taskType: "PRICING_EXCEPTION_APPROVAL", assignee: "credit.officer", payload: { pricingExceptionId: 42, ...payload }, ...o });
  t("pricing: payload.authority is the authority read", c(px({ authority: "CREDIT_OFFICER" }), CO).bucket === "mine");
  const wrongKey = c(px({ requiredAuthority: "CREDIT_OFFICER" }), CO);
  t("pricing: requiredAuthority alone is NOT read (the writer names it `authority`)", wrongKey.bucket === "waiting" && /no required authority/.test(wrongKey.stance));
  t("pricing: the proposer may not approve (SoD)", c(px({ authority: "CREDIT_OFFICER" }, { createdBy: "credit.officer" }), CO).sod === "You proposed this concession; the proposer may not approve it (SoD)");
  t("pricing: L2 after my L1 (from the domain read) → SoD", c(px({ authority: "CREDIT_OFFICER" }), CO, undefined, { pricing: { status: "PENDING_L2", approverL1: "credit.officer" } }).sod === "You approved level 1; level 2 must be a different person (SoD)");
  t("pricing: L1 by someone else → mine", c(px({ authority: "CREDIT_OFFICER" }), CO, undefined, { pricing: { status: "PENDING_L2", approverL1: "other.officer" } }).bucket === "mine");

  // CAD documentation
  const mineCad = cadItem({ assignee: "cad.maker" });
  t("CAD row, view not read: the CAD maker lane → mine", c(mineCad, CAD).bucket === "mine");
  t("CAD row, view not read: a credit officer → waiting on CAD operations", c(cadItem({ assignee: "credit.officer" }), CO).bucket === "waiting");
  t("CAD row, view loading → the note says so", c(mineCad, CAD, { s: "loading" }).note === "Reading the CAD case…");
  const failed = c(mineCad, CAD, { s: "failed", error: "HTTP 502" });
  t("CAD row, view failed → stated with the error, the bucket from the role", failed.bucket === "mine" && /could not be read — HTTP 502/.test(failed.note ?? ""));
  const work = c(mineCad, CAD, ok(cadView()));
  t("CAD view: a workable mandatory item → mine, Blocked by quotes n of m and the complete refusal", work.bucket === "mine" && /1 mandatory item unresolved \(1 of 2 mandatory resolved\)/.test(work.blockedBy?.text ?? "") && /CAD complete refuses/.test(work.blockedBy?.text ?? ""));
  const onlyWaiver = c(mineCad, CAD, ok(cadView({
    cadCase: { status: "DEVIATION" },
    items: [{ id: 1, mandatory: true, status: "DEVIATION", description: "Sanction letter" }, { id: 2, mandatory: true, status: "COMPLIED", updatedBy: "cad.other" }],
    deviations: [{ id: 7, checklistItemId: 1, status: "PENDING_L1", raisedBy: "cad.officer" }],
  })));
  t("CAD view: only a waiver awaiting level 1 remains → BLOCKED, quoting the 409", onlyWaiver.bucket === "blocked" && onlyWaiver.blockedBy?.code === "409" && /Waiver #7 awaiting level 1/.test(onlyWaiver.blockedBy?.text ?? ""));
  const l2 = c(mineCad, CAD, ok(cadView({
    items: [{ id: 1, mandatory: true, status: "DEVIATION" }], deviations: [{ id: 8, checklistItemId: 1, status: "PENDING_L2", raisedBy: "x", approverL1: "y" }],
  })));
  t("CAD view: a waiver awaiting level 2 → BLOCKED naming level 2", l2.bucket === "blocked" && /level 2/.test(l2.blockedBy?.text ?? ""));
  const mixed = c(mineCad, CAD, ok(cadView({
    items: [{ id: 1, mandatory: true, status: "DEVIATION" }, { id: 2, mandatory: true, status: "PENDING" }], deviations: [{ id: 9, checklistItemId: 1, status: "PENDING_L1" }],
  })));
  t("CAD view: a waiver pending AND a workable item → mine, the waiver named in Blocked by", mixed.bucket === "mine" && /waiver #9 awaits its level-1 decision/.test(mixed.blockedBy?.text ?? ""));
  const resolved = (o = {}) => cadView({ items: [{ id: 1, mandatory: true, status: "COMPLIED", updatedBy: "cad.other", description: "Sanction letter" }, { id: 2, mandatory: true, status: "WAIVED" }], ...o });
  const done = c(mineCad, CAD, ok(resolved()));
  t("CAD view: every mandatory item resolved → Complete the CAD checklist, mine for a CAD checker", done.bucket === "mine" && done.place.headline === "Complete the CAD checklist");
  const maker = c(cadItem({ assignee: "cad.other" }), viewer("cad.other", ["CAD_OPS"]), ok(resolved()));
  t("CAD view: the viewer complied an item → waiting, maker may not complete (SoD)", maker.bucket === "waiting" && /You complied checklist item 'Sanction letter'/.test(maker.sod ?? ""));
  const waiverMaker = c(cadItem({ assignee: "w.raiser" }), viewer("w.raiser", ["CAD_OPS"]), ok(resolved({ deviations: [{ id: 3, checklistItemId: 2, status: "APPROVED", raisedBy: "w.raiser" }] })));
  t("CAD view: the viewer raised an APPROVED waiver → waiting (SoD)", waiverMaker.bucket === "waiting" && /You raised waiver #3/.test(waiverMaker.sod ?? ""));
  const opsComplete = c(cadItem({ assignee: "credit.ops" }), OPS, ok(resolved()));
  t("CAD view: CREDIT_OPS holds the maker lane but not CAD_CHECKER → waiting on a CAD checker", opsComplete.bucket === "waiting" && /CAD checker/.test(opsComplete.stance));
  t("CAD view: CREDIT_OPS may work the checklist (CAD_ITEM_UPDATE)", c(cadItem({ assignee: "credit.ops" }), OPS, ok(cadView())).bucket === "mine");
  const stale = c(mineCad, CAD, ok(cadView({ cadCase: { status: "LIMIT_RELEASED" } })));
  t("CAD view: the case reads LIMIT_RELEASED → STALE, nothing to act on", stale.bucket === "waiting" && /not closed with it/.test(stale.stale ?? ""));
  t("narrowCadView: no case → null (stated as a failed read by the page)", W.narrowCadView({}) === null && W.narrowCadView(null) === null);

  // CAD deviation
  const dvItem = (o = {}) => item({ subjectType: "CadCase", subjectRef: "HLX-2026-CADCAD", taskType: "CAD_DEVIATION_APPROVAL", assignee: o.assignee ?? null, createdBy: "w.raiser", payload: { deviationId: 7, cadCaseId: 4 }, ...o });
  const dvView = (status, approverL1 = null) => ok(cadView({ items: [{ id: 1, mandatory: true, status: "DEVIATION" }], deviations: [{ id: 7, checklistItemId: 1, status, raisedBy: "w.raiser", approverL1 }] }));
  t("deviation: a credit officer decides it by convention (stated)", (() => { const x = c(dvItem(), CO, dvView("PENDING_L1")); return x.bucket === "mine" && x.convention && /by convention; the server does not gate this role/.test(x.stance) && /level 1/.test(x.place.headline); })());
  t("deviation: the raiser may not approve (SoD)", c(dvItem(), viewer("w.raiser", ["CAD_OPS"]), dvView("PENDING_L1")).sod === "You raised this waiver; the raiser may not approve it (SoD)");
  t("deviation: without the view, createdBy (cycle 0) is the raiser", c(dvItem(), viewer("w.raiser", ["CAD_OPS"])).bucket === "waiting");
  t("deviation: L2 after my L1 → SoD", c(dvItem(), CO, dvView("PENDING_L2", "credit.officer")).sod === "You approved level 1; level 2 must be a different person (SoD)");
  t("deviation: decided → STALE", !!c(dvItem(), CO, dvView("APPROVED")).stale);
  t("deviation: an RM (no credit / CAD lane) waits, by convention", c(dvItem(), RM, dvView("PENDING_L1")).bucket === "waiting");

  // notings, IP notes, other
  const nt = (o = {}) => item({ subjectType: "Noting", subjectRef: "NTG-1", taskType: "NOTING_APPROVAL", payload: { notingRef: "NTG-1", approverRole: "CREDIT_OFFICER" }, ...o });
  t("noting routed to CREDIT_OFFICER → mine for credit officer", c(nt(), CO).bucket === "mine");
  t("noting: the raiser may not approve (SoD)", c(nt({ createdBy: "credit.officer" }), CO).sod === "You raised this noting; the raiser may not approve it (SoD)");
  t("noting routed to CREDIT_COMMITTEE → waiting for credit officer", c(nt({ payload: { notingRef: "NTG-1", approverRole: "CREDIT_COMMITTEE" } }), CO).bucket === "waiting");
  const ipi = (o = {}) => item({ subjectType: "IpNote", subjectRef: "IPN-9", taskType: "IP_NOTE_APPROVAL", payload: { ipNoteRef: "IPN-9" }, ...o });
  t("IP note → mine for a credit approval authority", c(ipi(), CO).bucket === "mine");
  t("IP note → waiting for an RM", c(ipi(), RM).bucket === "waiting");
  t("IP note: the raiser may not approve (SoD)", !!c(ipi({ createdBy: "credit.officer" }), CO).sod);
  t("unknown type assigned to me → mine (the resolving screen decides)", c(item({ subjectType: "Deal", subjectRef: "SB-1", taskType: "SB_REVIEW", assignee: "rm.user" }), RM).bucket === "mine");
  t("unknown type unclaimed → waiting, Unclaimed in <queue>", /Unclaimed in q\.x/.test(c(item({ subjectType: "Deal", subjectRef: "SB-1", taskType: "SB_REVIEW", queueKey: "q.x" }), RM).stance));
  const team = c(dec({ requiredAuthority: "CREDIT_OFFICER" }, { assignee: "credit.officer.2" }), CO);
  t("a team row assigned to someone else → Waiting on others · Assigned to <them>", team.bucket === "waiting" && team.stance === "Assigned to credit.officer.2");
  t("no roles known → waiting, the server decides", /roles are not known/.test(c(dec({ requiredAuthority: "CREDIT_OFFICER" }), NOROLES).stance));
}

/* ================================================================== 4. engine STALE */
console.log("\n== 4. engine stage items: STALE against the deal's recorded status ==");
{
  const e = (key) => item({ subjectType: "WorkflowInstance", taskType: `STAGE_${key}`, payload: { stageKey: key } });
  t("isEngineItem: STAGE_* on a WorkflowInstance", W.isEngineItem(e("APPROVAL")) && !W.isEngineItem(dec({})));
  t("APPROVAL item on an APPROVED deal → STALE (release sorts after review)", W.engineStale(e("APPROVAL"), "APPROVED")?.dealStage === "release");
  t("APPROVAL item on a PENDING_APPROVAL deal → not stale", W.engineStale(e("APPROVAL"), "PENDING_APPROVAL") === null);
  t("INTAKE item on a SPREADING deal → STALE", !!W.engineStale(e("INTAKE"), "SPREADING"));
  t("DOCUMENTATION item on an INTAKE deal → not stale (the engine is ahead, not behind)", W.engineStale(e("DOCUMENTATION"), "INTAKE") === null);
  t("any engine item on a WITHDRAWN deal → STALE", W.engineStale(e("RATING"), "WITHDRAWN")?.dealStatus === "WITHDRAWN");
  t("an unknown deal status → not judged", W.engineStale(e("APPROVAL"), null) === null && W.engineStale(e("APPROVAL"), "NONSENSE") === null);
  t("an unmapped engine key → not judged", W.engineStale(e("NEW_THING"), "APPROVED") === null);
  t("engineStageKey falls back to the taskType when the payload names none", W.engineStageKey(item({ subjectType: "WorkflowInstance", taskType: "STAGE_PRICING", payload: {} })) === "PRICING");
}

/* ================================================================== 5. tabs, tiles, sort, ageing */
console.log("\n== 5. tabs, tiles, sort and ageing ==");
{
  const rows = [
    dec({ requiredAuthority: "CREDIT_OFFICER" }, { assignee: "credit.officer", dueAt: "2026-11-25T00:00:00Z" }),
    dec({ requiredAuthority: "BOARD_COMMITTEE", committeeMode: true }, { assignee: "credit.officer", dueAt: "2026-11-21T00:00:00Z" }),
    item({ subjectType: "Rating", taskType: "RATING_APPROVAL", assignee: "credit.officer", payload: { requiredAuthority: "CREDIT_OFFICER" }, slaBreached: true, dueAt: "2026-11-30T00:00:00Z" }),
    cadItem({ assignee: "credit.officer" }),
    item({ subjectType: "Noting", subjectRef: "NTG-1", taskType: "NOTING_APPROVAL", assignee: "credit.officer", payload: { notingRef: "NTG-1", approverRole: "CREDIT_OFFICER" } }),
  ].map((it) => ({ item: it, cls: W.classifyTask(it, CO) }));
  const n = W.bucketCounts(rows);
  t("the tab counts sum to All open", n.mine + n.waiting + n.blocked === n.all && n.all === 5, JSON.stringify(n));
  const tc = W.tileCounts(rows);
  t("tile counts: evidence 1 · review 2 · release 1 · other 1", tc.evidence === 1 && tc.review === 2 && tc.release === 1 && tc.other === 1 && tc.request === 0, JSON.stringify(tc));
  const sorted = W.sortQueue(rows).map((r) => r.item.taskType);
  t("sort: server SLA breached first", sorted[0] === "RATING_APPROVAL", sorted.join(","));
  t("sort: then stage order (review before release before Other)", sorted.indexOf("CAD_DOCUMENTATION") > sorted.lastIndexOf("CREDIT_DECISION_APPROVAL") && sorted[4] === "NOTING_APPROVAL", sorted.join(","));
  const revs = W.sortQueue(rows).filter((r) => r.item.taskType === "CREDIT_DECISION_APPROVAL").map((r) => r.item.dueAt);
  t("sort: then due date (earliest first)", revs[0] === "2026-11-21T00:00:00Z", revs.join(","));
  const now = Date.parse("2026-11-23T12:00:00Z");
  t("ageDays: calendar days since createdAt (3)", W.ageDays("2026-11-20T00:00:00Z", now) === 3);
  t("ageDays: not stated → null", W.ageDays(null, now) === null && W.ageDays("garbage", now) === null);
  t("pastDueInBrowser: dueAt before now", W.pastDueInBrowser(rows[1].item, now) && !W.pastDueInBrowser(rows[0].item, now));
  const ag = W.ageing(rows, now);
  t("ageing: SLA breached (server) 1 · past due (browser) 1 · oldest 3 days", ag.slaBreached === 1 && ag.pastDueBrowser === 1 && ag.oldestDays === 3, JSON.stringify(ag));
  t("isReturn: reworkCycle ≥ 1", W.isReturn(item({ reworkCycle: 1 })) && !W.isReturn(item({ reworkCycle: 0 })));
  const raw = W.narrowWorkItem({ taskRef: "TSK-1", payload: "not-an-object" });
  t("narrowWorkItem: a bad payload reads {} and reworkCycle defaults to 0", raw && Object.keys(raw.payload).length === 0 && raw.reworkCycle === 0 && raw.slaBreached === false);
  t("narrowWorkItem: nothing to key on → null", W.narrowWorkItem({}) === null && W.narrowWorkItem(null) === null);
  t("isOpenItem: OPEN / ASSIGNED only", W.isOpenItem(item({ status: "OPEN" })) && !W.isOpenItem(item({ status: "SENT_BACK" })) && !W.isOpenItem(item({ status: "COMPLETED" })));
}

/* ================================================================== 6. Cases I am working; mismatches */
console.log("\n== 6. Cases I am working · queue vs domain ==");
{
  const deals = [
    { reference: "HLX-A", counterpartyRef: "CP-1", counterpartyName: "A Co", status: "PENDING_APPROVAL", updatedAt: "2026-11-20" },
    { reference: "HLX-B", counterpartyRef: "CP-2", counterpartyName: "B Co", status: "SPREADING", updatedAt: "2026-11-21" },
    { reference: "HLX-C", counterpartyRef: "CP-2", counterpartyName: "C Co", status: "WITHDRAWN", updatedAt: "2026-11-22" },
    { reference: "HLX-D", counterpartyRef: "CP-2", counterpartyName: "D Co", status: "APPROVED", updatedAt: "2026-11-23" },
  ];
  const items = [
    dec({}, { subjectRef: "HLX-A" }), dec({}, { subjectRef: "HLX-A" }),
    item({ subjectType: "WorkflowInstance", subjectRef: "HLX-B", taskType: "STAGE_INTAKE", payload: { stageKey: "INTAKE" } }),
    item({ subjectType: "Deal", subjectRef: "SB-NOT-A-DEAL", taskType: "SB_REVIEW" }),
  ];
  const cw = W.casesIWork(items, deals, new Set(["CP-2"]));
  t("cases: my items' deals first (distinct, counted)", cw[0]?.ref === "HLX-A" && cw[0]?.items === 2, JSON.stringify(cw[0]));
  t("cases: engine stage items do not make a case", !cw.some((c) => c.ref === "HLX-B" && c.items > 0));
  t("cases: then my RM counterparties' live deals, newest first; WITHDRAWN left out", cw.slice(1).map((c) => c.ref).join(",") === "HLX-D,HLX-B", cw.map((c) => c.ref).join(","));
  t("cases: a subject not on the deal list is not a case (list read)", !cw.some((c) => c.ref === "SB-NOT-A-DEAL"));
  t("cases: with the deal list unread, a named deal is kept", W.casesIWork(items, [], new Set(), 12, false).some((c) => c.ref === "SB-NOT-A-DEAL"));
  t("cases: the stage is DEAL_STATUS_TO_CASE of the recorded status", cw[0]?.stage === "review" && cw.find((c) => c.ref === "HLX-D")?.stage === "release");
  t("cases: at most `limit`", W.casesIWork(items, deals, new Set(["CP-2"]), 2).length === 2);
  t("dealStageOf: WITHDRAWN → null (closed), DECLINED → review", W.dealStageOf("WITHDRAWN") === null && W.dealStageOf("DECLINED") === "review");
  const mm = W.queueMismatches([
    { what: "decisions", taskType: "CREDIT_DECISION_APPROVAL", domainLabel: "Deals awaiting my decision", domain: 1 },
    { what: "notings", taskType: "NOTING_APPROVAL", domainLabel: "Notings", domain: 0 },
    { what: "pricing", taskType: "PRICING_EXCEPTION_APPROVAL", domainLabel: "Pricing", domain: null },
  ], items);
  t("mismatch: 2 decision rows vs 1 domain record is said", mm.length === 1 && mm[0].queueRows === 2 && mm[0].domain === 1, JSON.stringify(mm));
  t("mismatch: equal counts and unread domain cards are not reported", !mm.some((m) => m.what !== "decisions"));
}

console.log(`\nwork-items-selftest: ${pass} passed, ${fail} failed (${pass + fail} cases; minimum ${MIN_CASES})`);
process.exit(fail === 0 && pass + fail >= MIN_CASES ? 0 : 1);
