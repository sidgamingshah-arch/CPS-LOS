#!/usr/bin/env node
/**
 * workbench-selftest — the consolidated workbenches, table-driven (docs/WORKBENCH-IA-PLAN.md §4, §5).
 *
 *   node frontend/scripts/workbench-selftest.mjs        (npm run workbench:selftest; plain node 22, no flags)
 *
 * It imports the dependency-free sources directly (node strips their types): workbenches.ts, case-stages.ts and
 * role-scope.ts, parses the registry out of screens.ts exactly as e2e_common / the lint do, and builds the REAL
 * canOpen of a role (resolveWorkspace + isNavItemInScope on each screen's scopeGroup, as app-context canOpen does).
 * It covers:
 *   1. the mapping, workbench by workbench and tab by tab (the plan's corrected one), the tier order and the three
 *      tab labels that differ from their screen's;
 *   2. placement: every nav screen but Credit Intel is a tab of exactly one workbench, every tab is a nav registry
 *      key, no workbench is empty, no retired stage hub is a tab or a registry key;
 *   3. the helpers: workbenchOf / workbenchMeta / isWorkbenchKey / workbenchTabs / defaultTab;
 *   4. canOpen filtering for real roles: a tab the reader cannot open is absent, a workbench with none is not
 *      listed, a workbench never reaches a screen the role's scope excludes;
 *   5. alias resolution (#/wb-<key>): the last-used tab when still openable, else the first openable tab, else the
 *      first tab (the scope guard bounces it), an unknown wb- key resolves to nothing (NotFound); the alias hash;
 *   6. quick access: the role's quick screens mapped to their workbenches, deduplicated, order kept, never wider
 *      than canOpen, and where each opens;
 *   7. the palette entries: every nav screen exactly once ("<Workbench> › <Tab>", Assistant for Credit Intel; no Case
 *      rows now the hubs are retired), the sixteen workbenches, the registry label still matched under a renamed tab,
 *      nomenclature;
 *   8. the last-used store (a session key, best-effort, junk ignored) and the "no runtime import" rule;
 *  10. stages made of workbenches (case-stages.ts, docs/WORKBENCH-IA-PLAN.md W2): each Deal Stages workbench is a group
 *      of exactly one stage; a stage's tabs are exactly its workbenches' tabs plus its EMBEDS; every embed names a key
 *      whose home workbench exists elsewhere, and an embed never counts as a second home; the case-wide keys; the
 *      stage groups a role sees.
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
const W = await import(path.join(SRC, "workbenches.ts"));
const S = await import(path.join(SRC, "case-stages.ts"));
const RS = await import(path.join(SRC, "role-scope.ts"));

let pass = 0, fail = 0;
const t = (name, cond, detail = "") => {
  if (cond) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}${detail ? `  — ${detail}` : ""}`); }
};
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const keys = (tabs) => tabs.map((x) => x.key);

/* ------------------------------------------------------------------ the registry (parsed, like e2e_common) */
const screensSrc = fs.readFileSync(path.join(SRC, "screens.ts"), "utf8");
const REG = [];
const re = /\bS\(\s*"([\w-]+)",\s*"([^"]+)",\s*"([^"]+)",\s*(\w+),\s*"([\w-]+)",[\s\S]*?\)(?=,\s*\n)/g;
for (let m; (m = re.exec(screensSrc));) REG.push({ key: m[1], label: m[2], group: m[3], scopeIdent: m[4], context: m[5], nav: !/nav:\s*false/.test(m[0]) });
const META = Object.fromEntries(REG.map((s) => [s.key, { ...s, scopeGroup: RS[s.scopeIdent] }]));
t(`the registry parses (${REG.length} entries, every scope group resolves)`, REG.length >= 80 && REG.every((s) => typeof RS[s.scopeIdent] === "string"));

/** app-context canOpen for a role (aiOff: wholly-AI capabilities switched off). */
function canOpenFor(actor, roles, { aiOff = [] } = {}) {
  const ws = RS.resolveWorkspace(actor, roles, {});
  return (key) => {
    const m = META[key];
    if (!m) return false;
    if (aiOff.includes(key)) return false;
    if (!m.nav) return true;
    return RS.isNavItemInScope(ws, m.scopeGroup, key);
  };
}
const ALL = () => true;

/* ================================================================== 1. the mapping */
console.log("== 1. the mapping ==");
const WANT = [
  ["wb-workspace", "My Workspace", "Personal & Pipeline", ["home", "casework"]],
  ["wb-pipeline", "Pipeline & RM Book", "Personal & Pipeline", ["deals", "opportunities", "cpt", "ipnotes", "scf", "raroccase", "autodecisionquote", "workspace", "workflowtracker", "committeemeetings"]],
  ["wb-counterparty", "Counterparty & Group 360", "Entity Hub", ["counterparties", "customer360", "groups", "globalcashflow", "companyintel", "sourcefeeds", "limits", "icrcountry", "collateraljourney"]],
  ["wb-request", "Request & Structuring", "Deal Stages", ["structuring", "syndication", "syndicationim"]],
  ["wb-evidence", "Evidence & Financials", "Deal Stages", ["docintel", "thirdpartyreports", "bankingasr", "spreading", "projections", "assessment"]],
  ["wb-risk", "Risk, Rating & Pricing", "Deal Stages", ["risklab", "ratingquestionnaire", "ratingmodifiers", "risknotes", "companyrating", "pricinglab"]],
  ["wb-cam", "CAM Authoring Studio", "Deal Stages", ["creditproposal", "commentary", "annexures", "doccompare"]],
  ["wb-decision", "Decision & Committee", "Deal Stages", ["cockpit", "committee", "coi", "notings"]],
  ["wb-release", "Docs, CAD & Release", "Deal Stages", ["docgen", "docversions", "execution", "cad", "perfection", "disbursement", "drawingpower"]],
  ["wb-monitoring", "Covenants & Monitoring", "Deal Stages", ["covenants", "monitoring", "exceptions", "srm", "monitoringartifacts", "escrow"]],
  ["wb-portfolio", "Portfolio Analytics & MIS", "Book & Research", ["dashboard", "exposures", "mis", "ratingtransitions", "rarocrollup", "tatreports", "reportbuilder", "exports", "portfoliodashboard", "dashboarddesigner"]],
  ["wb-knowledge", "Knowledge & Precedents", "Book & Research", ["policylibrary", "decisionmemory"]],
  ["wb-policy", "Credit Policy & Rules Studio", "Administration", ["rulepacks", "calibrationpreview", "modelbuilder", "formulabuilder", "approvalrules", "memotemplates", "borrowerprofilepolicy", "masters", "branding"]],
  ["wb-ai", "AI Governance & Telemetry", "Administration", ["governance", "llmconfig", "llmusage", "autodecisionmonitor"]],
  ["wb-integrations", "Integrations & Outbox", "Administration", ["integrationhub", "channelintake", "dataconnectors", "notifications", "apiusage"]],
  ["wb-audit", "Audit & Data Protection", "Administration", ["audit", "dataprotection", "accessreport", "useradmin"]],
];
t("sixteen workbenches, in order", eq(W.WORKBENCHES.map((w) => w.key), WANT.map((w) => w[0])), W.WORKBENCHES.map((w) => w.key).join(", "));
for (const [key, label, tier, tabs] of WANT) {
  const w = W.workbenchMeta(key);
  t(`${key} "${label}" (${tier}): ${tabs.join(", ")}`, !!w && w.label === label && w.tier === tier && eq(keys(w.tabs), tabs),
    w ? `${w.label} / ${w.tier} / ${keys(w.tabs).join(", ")}` : "missing");
}
t("tiers in order: Personal & Pipeline, Entity Hub, Deal Stages, Book & Research, Administration",
  eq(W.WORKBENCH_TIERS, ["Personal & Pipeline", "Entity Hub", "Deal Stages", "Book & Research", "Administration"]));
t("every workbench's tier is declared, and the workbenches run tier by tier",
  W.WORKBENCHES.every((w) => W.WORKBENCH_TIERS.includes(w.tier))
  && eq(W.WORKBENCHES.map((w) => W.WORKBENCH_TIERS.indexOf(w.tier)), [...W.WORKBENCHES.map((w) => W.WORKBENCH_TIERS.indexOf(w.tier))].sort((a, b) => a - b)));
const labelled = W.WORKBENCHES.flatMap((w) => w.tabs.filter((x) => x.label).map((x) => [x.key, x.label]));
t("four tabs carry their own label: Quick price, Quick decision, Deal file, Workflow & SLA",
  eq(labelled, [["raroccase", "Quick price"], ["autodecisionquote", "Quick decision"], ["workspace", "Deal file"], ["workflowtracker", "Workflow & SLA"]]), JSON.stringify(labelled));
t("every workbench key starts with wb- and collides with no registry key",
  W.WORKBENCHES.every((w) => w.key.startsWith(W.WORKBENCH_PREFIX) && !META[w.key]));

/* ================================================================== 2. placement */
console.log("== 2. placement ==");
const homes = new Map();
for (const w of W.WORKBENCHES) for (const x of w.tabs) homes.set(x.key, [...(homes.get(x.key) ?? []), w.key]);
const NAV = REG.filter((s) => s.nav);
const placed = NAV.filter((s) => s.key !== "copilot");
t(`${placed.length} nav screens (all but Credit Intel), each a tab of exactly one workbench`,
  placed.length === 90 && placed.every((s) => homes.get(s.key)?.length === 1),
  placed.filter((s) => homes.get(s.key)?.length !== 1).map((s) => `${s.key}:${homes.get(s.key)?.length ?? 0}`).join(", "));
t("90 tabs in all, no key twice", [...homes.values()].reduce((a, h) => a + h.length, 0) === 90 && [...homes.values()].every((h) => h.length === 1));
t("every tab is a nav registry key", [...homes.keys()].every((k) => META[k]?.nav), [...homes.keys()].filter((k) => !META[k]?.nav).join(", "));
t("no retired stage hub is a tab or a registry key (a #/stage-… link only redirects)",
  Object.keys(S.RETIRED_HUBS).length === 5 && Object.keys(S.RETIRED_HUBS).every((k) => !homes.has(k) && !META[k]));
t("Credit Intel, the portal and NotFound are in no workbench (OUTSIDE_WORKBENCHES)",
  ["copilot", "portal", "notfound"].every((k) => !homes.has(k) && W.OUTSIDE_WORKBENCHES.has(k)));
t("no workbench is empty", W.WORKBENCHES.every((w) => w.tabs.length > 0));
{
  // One name, one screen: the label is the page title, the browser tab, the crumb, the palette row and the tab.
  const byLabel = new Map();
  for (const s of REG) byLabel.set(s.label, [...(byLabel.get(s.label) ?? []), s.key]);
  const dup = [...byLabel].filter(([, k]) => k.length > 1).map(([l, k]) => `${l}: ${k.join(" / ")}`);
  t("every registry label names one screen (no two screens share a page title / tab name)", dup.length === 0, dup.join("; "));
  t("Theme M's dashboard is the Asset Quality Dashboard, apart from the Overview's Portfolio Dashboard (both wb-portfolio tabs)",
    META.portfoliodashboard?.label === "Asset Quality Dashboard" && META.dashboard?.label === "Portfolio Dashboard"
    && eq(["dashboard", "portfoliodashboard"].map((k) => W.workbenchOf(k)?.key), ["wb-portfolio", "wb-portfolio"]));
}

/* ================================================================== 3. helpers */
console.log("== 3. helpers ==");
t("workbenchOf(spreading) = wb-evidence; (raroccase) = wb-pipeline; (icrcountry) = wb-counterparty; (notings) = wb-decision",
  W.workbenchOf("spreading")?.key === "wb-evidence" && W.workbenchOf("raroccase")?.key === "wb-pipeline"
  && W.workbenchOf("icrcountry")?.key === "wb-counterparty" && W.workbenchOf("notings")?.key === "wb-decision");
t("workbenchOf: copilot, a hub, notfound, an unknown key, null → undefined",
  [W.workbenchOf("copilot"), W.workbenchOf("stage-request"), W.workbenchOf("notfound"), W.workbenchOf("nope"), W.workbenchOf(null)].every((x) => x === undefined));
t("isWorkbenchKey: wb-risk yes; wb-nope, risklab, '', null no",
  W.isWorkbenchKey("wb-risk") && !W.isWorkbenchKey("wb-nope") && !W.isWorkbenchKey("risklab") && !W.isWorkbenchKey("") && !W.isWorkbenchKey(null));
t("workbenchMeta(wb-nope) / (risklab) → undefined", W.workbenchMeta("wb-nope") === undefined && W.workbenchMeta("risklab") === undefined);
t("workbenchTabs / defaultTab accept a key or the workbench itself",
  eq(keys(W.workbenchTabs("wb-ai", ALL)), ["governance", "llmconfig", "llmusage", "autodecisionmonitor"]) && eq(keys(W.workbenchTabs(W.workbenchMeta("wb-ai"), ALL)), ["governance", "llmconfig", "llmusage", "autodecisionmonitor"])
  && W.defaultTab("wb-ai", ALL) === "governance" && W.defaultTab(W.workbenchMeta("wb-ai"), ALL) === "governance");
t("workbenchTabs / defaultTab of an unknown workbench → [] / undefined", eq(W.workbenchTabs("wb-nope", ALL), []) && W.defaultTab("wb-nope", ALL) === undefined);

/* ================================================================== 4. canOpen filtering (real roles) */
console.log("== 4. canOpen filtering ==");
const rm = canOpenFor("rm.user", ["RM"]);
const portfolio = canOpenFor("portfolio.manager", ["PORTFOLIO"]);
const compliance = canOpenFor("compliance.officer", ["COMPLIANCE"]);
const treasury = canOpenFor("treasury.ops", ["TREASURY_OPS"]);
const demo = canOpenFor("demo.user", []);
t("RM, Counterparty & Group 360: counterparties, groups, companyintel, sourcefeeds, collateraljourney (no 360, cash-flow, limits, country review)",
  eq(keys(W.workbenchTabs("wb-counterparty", rm)), ["counterparties", "groups", "companyintel", "sourcefeeds", "collateraljourney"]), keys(W.workbenchTabs("wb-counterparty", rm)).join(", "));
t("RM, Pipeline & RM Book: everything but Quick price (RAROC Calculator is Assess & Decide); Quick decision, Deal file and Workflow & SLA stay (RM items / Overview)",
  eq(keys(W.workbenchTabs("wb-pipeline", rm)), ["deals", "opportunities", "cpt", "ipnotes", "scf", "autodecisionquote", "workspace", "workflowtracker"]), keys(W.workbenchTabs("wb-pipeline", rm)).join(", "));
t("RM, Evidence & Financials: the assessment item joins the Originate screens",
  eq(keys(W.workbenchTabs("wb-evidence", rm)), ["docintel", "thirdpartyreports", "bankingasr", "spreading", "assessment"]), keys(W.workbenchTabs("wb-evidence", rm)).join(", "));
// Theme I: the Channel Intake register is an item of the RM (channel-intake-review + the Adopt-as-maker gate), so the
// RM's Administration tier holds exactly that one tab of Integrations & Outbox.
t("RM: the only Administration tab is Channel Intake (Integrations & Outbox)",
  eq(W.workbenchesByTier(rm).filter((g) => g.tier === "Administration").flatMap((g) => g.items.flatMap((w) => keys(W.workbenchTabs(w.key, rm)))), ["channelintake"]),
  JSON.stringify(W.workbenchesByTier(rm).filter((g) => g.tier === "Administration")));
t("RM: tiers listed Personal & Pipeline, Entity Hub, Deal Stages, Book & Research, Administration",
  eq(W.workbenchesByTier(rm).map((g) => g.tier), ["Personal & Pipeline", "Entity Hub", "Deal Stages", "Book & Research", "Administration"]));
t("Treasury ops: the country FI review sits in Counterparty & Group 360 (its scope group Limits)",
  keys(W.workbenchTabs("wb-counterparty", treasury)).includes("icrcountry") && !keys(W.workbenchTabs("wb-counterparty", rm)).includes("icrcountry"));
t("Compliance, AI Governance & Telemetry: AI Governance only (an item), the LLM screens are absent",
  eq(keys(W.workbenchTabs("wb-ai", compliance)), ["governance"]));
t("Compliance, Audit & Data Protection: all four (items)", eq(keys(W.workbenchTabs("wb-audit", compliance)), ["audit", "dataprotection", "accessreport", "useradmin"]));
let widens = [];
for (const [who, can] of [["rm", rm], ["portfolio", portfolio], ["compliance", compliance], ["treasury", treasury]]) {
  for (const g of W.workbenchesByTier(can)) for (const w of g.items) {
    const tabs = W.workbenchTabs(w, can);
    if (!tabs.length) widens.push(`${who}:${w.key} listed with no tab`);
    for (const x of tabs) if (!can(x.key)) widens.push(`${who}:${w.key}/${x.key}`);
  }
  for (const w of W.WORKBENCHES) {
    const listed = W.workbenchesByTier(can).some((g) => g.items.includes(w));
    if (listed !== w.tabs.some((x) => can(x.key))) widens.push(`${who}:${w.key} listed=${listed}`);
  }
}
t("four role-scoped readers: a workbench is listed iff one of its tabs opens; every tab shown opens", widens.length === 0, widens.join(", "));
t("see-all (demo.user): all sixteen listed with every tab",
  W.workbenchesByTier(demo).flatMap((g) => g.items).length === 16 && W.WORKBENCHES.every((w) => W.workbenchTabs(w, demo).length === w.tabs.length));
t("without canOpen workbenchesByTier lists all sixteen by tier", W.workbenchesByTier().flatMap((g) => g.items).length === 16 && W.workbenchesByTier().length === 5);
{
  // The Asset Quality Dashboard's only read (portfolio GET /api/portfolio/dashboard) needs
  // ProtectedAction.REPORT_DATASET_BANKWIDE: it opens for exactly the role-scoped roles that hold it as shipped, so no
  // persona meets a tab that can only answer 403. The roles are read from the server's own catalogue.
  let pa = null;
  try { pa = fs.readFileSync(path.resolve(HERE, "..", "..", "helix-common/src/main/java/com/helix/common/rbac/ProtectedAction.java"), "utf8"); } catch { /* absent */ }
  const decl = pa ? /REPORT_DATASET_BANKWIDE\(\s*"report-dataset-bankwide",\s*Set\.of\(([^)]*)\)/.exec(pa)?.[1] ?? "" : "";
  const bankwide = [...decl.matchAll(/"([A-Z_]+)"/g)].map((m) => m[1]);
  t("ProtectedAction.REPORT_DATASET_BANKWIDE's roles were read from the server's catalogue",
    bankwide.length >= 5 && bankwide.includes("PORTFOLIO") && bankwide.includes("COMPLIANCE"), bankwide.join(", "));
  const scoped = Object.keys(RS.FALLBACK).filter((r) => !RS.FALLBACK[r].seeAll && !RS.SEE_ALL_ROLES.has(r)).sort();
  const opens = scoped.filter((r) => canOpenFor(`probe.${r.toLowerCase()}`, [r])("portfoliodashboard"));
  t("Asset Quality Dashboard: opens for exactly the role-scoped roles holding REPORT_DATASET_BANKWIDE",
    bankwide.length > 0 && eq(opens, scoped.filter((r) => bankwide.includes(r))), `opens ${opens.join(", ")} · holders ${scoped.filter((r) => bankwide.includes(r)).join(", ")}`);
  t("...not for CAD / loan / treasury ops, the LIE or collections (none holds the action)",
    ["CAD_OPS", "LOAN_OPS", "TREASURY_OPS", "LIE", "COLLECTIONS_OPS", "COLLECTIONS_HEAD"].every((r) => !bankwide.includes(r) && !canOpenFor("x", [r])("portfoliodashboard"))
    && !treasury("portfoliodashboard"));
  t("...no role-scoped entry's GROUP grants it (an item only), so a group widening cannot reopen it",
    scoped.every((r) => !(RS.FALLBACK[r].groups ?? []).includes(META.portfoliodashboard.scopeGroup)));
  t("...a multi-role identity reaches it through any held role that holds the action (collections head + credit officer)",
    canOpenFor("collections.head", ["COLLECTIONS_HEAD", "COLLECTIONS_OPS", "CREDIT_OFFICER"])("portfoliodashboard"));
  t("...portfolio and compliance keep it; see-all (demo.user, the CRO) sees it as every screen",
    portfolio("portfoliodashboard") && compliance("portfoliodashboard") && demo("portfoliodashboard") && canOpenFor("cro", ["CRO"])("portfoliodashboard"));
  t("...Portfolio Analytics & MIS for treasury ops: every tab but the Asset Quality Dashboard",
    eq(keys(W.workbenchTabs("wb-portfolio", treasury)), W.workbenchMeta("wb-portfolio").tabs.map((x) => x.key).filter((k) => k !== "portfoliodashboard" && k !== "dashboarddesigner")),
    keys(W.workbenchTabs("wb-portfolio", treasury)).join(", "));
}
{
  // U5 lane e: the Dashboard Designer runs every widget as the reader under ProtectedAction.REPORT_RUN, so it opens for
  // exactly the role-scoped roles that hold that action as shipped. The roles are read from the server's own catalogue.
  let pa = null;
  try { pa = fs.readFileSync(path.resolve(HERE, "..", "..", "helix-common/src/main/java/com/helix/common/rbac/ProtectedAction.java"), "utf8"); } catch { /* absent */ }
  const decl = pa ? /REPORT_RUN\(\s*"report-run",\s*Set\.of\(([^)]*)\)/.exec(pa)?.[1] ?? "" : "";
  const runners = [...decl.matchAll(/"([A-Z_]+)"/g)].map((m) => m[1]);
  t("ProtectedAction.REPORT_RUN's roles were read from the server's catalogue",
    runners.length >= 5 && runners.includes("RM") && runners.includes("CREDIT_OFFICER"), runners.join(", "));
  const scoped = Object.keys(RS.FALLBACK).filter((r) => !RS.FALLBACK[r].seeAll && !RS.SEE_ALL_ROLES.has(r)).sort();
  const opens = scoped.filter((r) => canOpenFor(`probe.${r.toLowerCase()}`, [r])("dashboarddesigner"));
  t("Dashboard Designer: opens for exactly the role-scoped roles holding REPORT_RUN",
    runners.length > 0 && eq(opens, scoped.filter((r) => runners.includes(r))), `opens ${opens.join(", ")} · holders ${scoped.filter((r) => runners.includes(r)).join(", ")}`);
  t("...not for treasury ops or portfolio (neither holds report-run)",
    !treasury("dashboarddesigner") && !portfolio("dashboarddesigner") && !runners.includes("TREASURY_OPS") && !runners.includes("PORTFOLIO"));
  t("...no role-scoped entry's GROUP grants it (an item only), so a group widening cannot reopen it",
    scoped.every((r) => !(RS.FALLBACK[r].groups ?? []).includes(META.dashboarddesigner.scopeGroup)));
  t("...see-all (demo.user, the CRO) sees it as every screen", demo("dashboarddesigner") && canOpenFor("cro", ["CRO"])("dashboarddesigner"));
}
const aiOff = canOpenFor("demo.user", [], { aiOff: ["companyintel"] });
t("a tab the reader cannot open is ABSENT (filtered out), never returned disabled",
  !keys(W.workbenchTabs("wb-counterparty", aiOff)).includes("companyintel") && W.workbenchTabs("wb-counterparty", aiOff).every((x) => !("disabled" in x)));

/* ================================================================== 5. alias resolution */
console.log("== 5. alias resolution ==");
t("aliasTarget(wb-risk) → risklab (its first tab)", W.aliasTarget("wb-risk", ALL) === "risklab");
t("...the last-used tab wins while the reader can open it", W.aliasTarget("wb-risk", ALL, "pricinglab") === "pricinglab");
t("...a last-used tab the reader can no longer open falls back to the first openable tab",
  W.aliasTarget("wb-counterparty", rm, "limits") === "counterparties");
t("...a last-used key from another workbench is ignored", W.aliasTarget("wb-risk", ALL, "spreading") === "risklab");
t("...a stale last-used key (not a tab any more) is ignored", W.aliasTarget("wb-risk", ALL, "nosuch") === "risklab");
t("Portfolio on wb-counterparty → customer360 (Counterparties is outside their scope)", W.aliasTarget("wb-counterparty", portfolio) === "customer360");
t("RM on wb-policy (no tab opens) → the first tab, rulepacks, for the shell's scope guard to bounce",
  W.aliasTarget("wb-policy", rm) === "rulepacks" && W.resolveWorkbench("wb-policy", rm) === undefined);
t("an unknown wb- key resolves to nothing (the shell shows NotFound)", W.aliasTarget("wb-nope", ALL) === undefined && W.resolveWorkbench("wb-nope", ALL) === undefined);
t("a screen key is not an alias", W.aliasTarget("risklab", ALL) === undefined);
t("every alias resolves to a tab of its own workbench, for every reader",
  [ALL, rm, portfolio, compliance, treasury].every((can) => W.WORKBENCHES.every((w) => W.workbenchOf(W.aliasTarget(w.key, can))?.key === w.key)));
t("aliasHash: #/wb-risk, #/wb-risk/HLX-1 (the deal carried), the ref encoded",
  W.aliasHash("wb-risk") === "#/wb-risk" && W.aliasHash("wb-risk", "HLX-1") === "#/wb-risk/HLX-1" && W.aliasHash("wb-risk", "A B") === "#/wb-risk/A%20B" && W.aliasHash("wb-risk", "") === "#/wb-risk");

/* ================================================================== 6. quick access */
console.log("== 6. quick access ==");
const quick = (actor, roles) => {
  const can = canOpenFor(actor, roles);
  return W.workbenchShortcuts(RS.quickAccessKeys(actor, roles).filter((k) => k !== "home" && can(k))).slice(0, RS.QUICK_ACCESS_MAX);
};
const qs = (list) => list.map((q) => `${q.wb.key}<${q.via}`);
t("RM: deals, counterparties, opportunities → Pipeline & RM Book (via deals), Counterparty & Group 360 (via counterparties)",
  eq(qs(quick("rm.user", ["RM"])), ["wb-pipeline<deals", "wb-counterparty<counterparties"]), qs(quick("rm.user", ["RM"])).join(", "));
t("CAD ops: deals, cad, limits → Pipeline, Docs, CAD & Release (via cad), Counterparty & Group 360 (via limits)",
  eq(qs(quick("cad.maker", ["CAD_OPS"])), ["wb-pipeline<deals", "wb-release<cad", "wb-counterparty<limits"]), qs(quick("cad.maker", ["CAD_OPS"])).join(", "));
t("Loan ops: disbursement + drawing power collapse into one Docs, CAD & Release (order kept)",
  eq(qs(quick("loan.ops", ["LOAN_OPS"])).slice(0, 1), ["wb-release<disbursement"]) && qs(quick("loan.ops", ["LOAN_OPS"])).filter((x) => x.startsWith("wb-release")).length === 1,
  qs(quick("loan.ops", ["LOAN_OPS"])).join(", "));
t("Model risk: rulepacks, calibrationpreview → one Credit Policy & Rules Studio",
  eq(qs(quick("model.risk.officer", ["MODEL_RISK"])), ["wb-policy<rulepacks"]), qs(quick("model.risk.officer", ["MODEL_RISK"])).join(", "));
t("workbenchShortcuts drops a screen in no workbench and dedupes",
  eq(qs(W.workbenchShortcuts(["copilot", "risklab", "pricinglab", "stage-review", "cad"])), ["wb-risk<risklab", "wb-release<cad"]));
let wider = [];
for (const [actor, roles] of [["rm.user", ["RM"]], ["cad.maker", ["CAD_OPS"]], ["loan.ops", ["LOAN_OPS"]], ["compliance.officer", ["COMPLIANCE"]], ["portfolio.manager", ["PORTFOLIO"]]]) {
  const can = canOpenFor(actor, roles);
  for (const q of quick(actor, roles)) if (!can(q.via) || W.workbenchOf(q.via)?.key !== q.wb.key) wider.push(`${actor}:${q.wb.key}<${q.via}`);
}
t("quick access never widens scope: each shortcut's screen opens for the reader and is a tab of it", wider.length === 0, wider.join(", "));
t("a quick workbench opens at the last-used tab when it still opens, else at the role's own screen",
  W.shortcutTarget("wb-release", "cad", ALL, "docgen") === "docgen" && W.shortcutTarget("wb-release", "cad", ALL) === "cad"
  && W.shortcutTarget("wb-release", "cad", (k) => k !== "docgen", "docgen") === "cad" && W.shortcutTarget("wb-release", "cad", ALL, "risklab") === "cad");

/* ================================================================== 7. the palette */
console.log("== 7. the palette ==");
const P = W.paletteEntries(REG);
const byKind = (k) => P.filter((e) => e.kind === k);
t("Case: no rows — the stage hubs are retired, no registry entry is in the Case group", byKind("case").length === 0 && !REG.some((s) => s.group === "Case"));
t("Workbenches: all sixteen, their keys the alias", eq(byKind("workbench").map((e) => e.key), W.WORKBENCHES.map((w) => w.key)) && byKind("workbench").every((e) => W.isWorkbenchKey(e.key)));
t("Screens: the 90 tabs, workbench by workbench, each at its canonical screen key",
  eq(byKind("screen").map((e) => e.key), W.WORKBENCHES.flatMap((w) => keys(w.tabs))));
t("Assistant: Credit Intel alone", eq(byKind("assistant").map((e) => [e.key, e.label, e.section]), [["copilot", "Credit Intel", "Assistant"]]));
const navKeysListed = P.filter((e) => e.kind !== "workbench").map((e) => e.key);
t("every nav screen is listed exactly once (non-nav routes never)",
  navKeysListed.length === NAV.length && new Set(navKeysListed).size === NAV.length && NAV.every((s) => navKeysListed.includes(s.key))
  && !navKeysListed.includes("portal") && !navKeysListed.includes("notfound"));
const quickPrice = P.find((e) => e.key === "raroccase");
t(`a renamed tab reads "Pipeline & RM Book › Quick price", says its screen's name beside it, and matches "RAROC Calculator"`,
  quickPrice?.label === "Pipeline & RM Book › Quick price" && quickPrice.meta === "RAROC Calculator" && quickPrice.terms.includes("RAROC Calculator"),
  JSON.stringify(quickPrice));
const spread = P.find((e) => e.key === "spreading");
t(`an unrenamed tab reads "Evidence & Financials › Financial Spreading" with its tier beside it`,
  spread?.label === "Evidence & Financials › Financial Spreading" && spread.meta === "Deal Stages" && spread.section === "Screens", JSON.stringify(spread));
t("a workbench row names its tier and matches its own name", (() => { const e = P.find((x) => x.key === "wb-audit"); return e?.label === "Audit & Data Protection" && e.meta === "Administration" && e.section === "Workbenches"; })());
const renamed = W.paletteEntries(REG, { label: (s) => s.replace(/Counterparty/g, "Customer").replace(/Counterparties/g, "Customers") });
t("labels go through the nomenclature function (workbench, tab and screen alike)",
  renamed.find((e) => e.key === "wb-counterparty")?.label === "Customer & Group 360"
  && renamed.find((e) => e.key === "counterparties")?.label === "Customer & Group 360 › Customers");
t("no palette label shows a raw key", P.every((e) => !/^wb-|^[a-z]+$/.test(e.label)));

/* ================================================================== 8. the last-used store; dependency-free */
console.log("== 8. the last-used store ==");
const hadLs = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
const store = new Map();
Object.defineProperty(globalThis, "sessionStorage", {
  configurable: true, writable: true,
  value: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) },
});
W.rememberTab("pricinglab");
W.rememberTab("spreading");
W.rememberTab("copilot");        // in no workbench: ignored
W.rememberTab("stage-review");   // a retired hub: ignored
t("rememberTab records each workbench's last tab; a screen in no workbench is ignored",
  eq(W.loadLastTabs(), { "wb-risk": "pricinglab", "wb-evidence": "spreading" }) && W.lastTab("wb-risk") === "pricinglab", JSON.stringify(W.loadLastTabs()));
W.rememberTab("risklab");
t("...a later tab in the same workbench replaces it", W.lastTab("wb-risk") === "risklab");
store.set(W.LAST_TAB_KEY, JSON.stringify({ "wb-risk": "pricinglab", "wb-nope": "x", "wb-ai": 7 }));
t("junk in the store (an unknown workbench, a non-string) is dropped", eq(W.loadLastTabs(), { "wb-risk": "pricinglab" }));
store.set(W.LAST_TAB_KEY, "{not json");
t("an unreadable store reads as empty, never throws", eq(W.loadLastTabs(), {}) && W.lastTab("wb-risk") === undefined);
Object.defineProperty(globalThis, "sessionStorage", { configurable: true, get() { throw new Error("blocked"); } });
let threw = false;
try { W.rememberTab("risklab"); W.loadLastTabs(); } catch { threw = true; }
t("a blocked store never throws (best-effort)", !threw && eq(W.loadLastTabs(), {}));
if (hadLs) Object.defineProperty(globalThis, "sessionStorage", hadLs); else delete globalThis.sessionStorage;
const sessSrc = fs.readFileSync(path.join(SRC, "session.ts"), "utf8");
t("the last-used store is a per-tab session key (sessionStorage; wiped at this tab's logout with the working set)",
  W.LAST_TAB_KEY === "helix.wb.lastTab" && /LAST_TAB_KEY = "helix\.wb\.lastTab"/.test(sessSrc)
  && /SESSION_KEYS[^=]*= \[[^\]]*\bLAST_TAB_KEY\b[^\]]*\]/.test(sessSrc) && !/localStorage/.test(W.loadLastTabs.toString() + W.rememberTab.toString()));
const wbSrc = fs.readFileSync(path.join(SRC, "workbenches.ts"), "utf8");
t("workbenches.ts has no import statement (dependency-free: the selftest and the lint load it directly)",
  !/^\s*import\s/m.test(wbSrc) && !/\brequire\(/.test(wbSrc));

/* ================================================================== 9. split-pane workbenches */
console.log("== 9. split-pane workbenches ==");
const SPLITS = W.WORKBENCHES.filter((w) => w.split);
t("two split-pane workbenches: Evidence & Financials and CAM Authoring Studio", eq(SPLITS.map((w) => w.key), ["wb-evidence", "wb-cam"]),
  SPLITS.map((w) => w.key).join(", "));
t("Evidence & Financials: source documents left (Document Intelligence, Third-party reports, ASR), figures right (Spreading, Projections, Assessment)",
  eq(W.workbenchMeta("wb-evidence")?.split, { left: ["docintel", "thirdpartyreports", "bankingasr"], right: ["spreading", "projections", "assessment"] }),
  JSON.stringify(W.workbenchMeta("wb-evidence")?.split));
t("CAM Authoring Studio: the memo left (Credit Proposal, Commentary, Annexures), the version diff right (Document Compare)",
  eq(W.workbenchMeta("wb-cam")?.split, { left: ["creditproposal", "commentary", "annexures"], right: ["doccompare"] }),
  JSON.stringify(W.workbenchMeta("wb-cam")?.split));
for (const w of SPLITS) {
  const tabKeys = keys(w.tabs);
  const { left, right } = w.split;
  const both = [...left, ...right];
  t(`${w.key}: every split key is a tab of its own workbench (and of no other)`,
    both.every((k) => tabKeys.includes(k) && W.workbenchOf(k)?.key === w.key), both.filter((k) => !tabKeys.includes(k)).join(", "));
  t(`${w.key}: left and right are disjoint, neither repeats a key, neither is empty`,
    left.length > 0 && right.length > 0 && left.every((k) => !right.includes(k)) && new Set(left).size === left.length && new Set(right).size === right.length);
  t(`${w.key}: the two sides cover only the workbench's tabs — here every one of them`,
    both.every((k) => tabKeys.includes(k)) && eq([...both].sort(), [...tabKeys].sort()), `${both.join(", ")} vs ${tabKeys.join(", ")}`);
}
t("splitOf: docintel → wb-evidence/left, assessment → wb-evidence/right, commentary → wb-cam/left, doccompare → wb-cam/right",
  eq([["docintel"], ["assessment"], ["commentary"], ["doccompare"]].map(([k]) => { const s = W.splitOf(k); return s && [s.wb.key, s.side]; }),
    [["wb-evidence", "left"], ["wb-evidence", "right"], ["wb-cam", "left"], ["wb-cam", "right"]]));
t("splitOf: a tab of an unsplit workbench, Credit Intel, a hub, an unknown key, null → undefined",
  [W.splitOf("risklab"), W.splitOf("copilot"), W.splitOf("stage-evidence"), W.splitOf("nope"), W.splitOf(null)].every((x) => x === undefined));
t("otherSide: left ↔ right", W.otherSide("left") === "right" && W.otherSide("right") === "left");
t("splitSideTabs(wb-evidence, right) for a see-all reader: spreading, projections, assessment (a key or the workbench itself)",
  eq(keys(W.splitSideTabs("wb-evidence", "right", ALL)), ["spreading", "projections", "assessment"])
  && eq(keys(W.splitSideTabs(W.workbenchMeta("wb-evidence"), "right", ALL)), ["spreading", "projections", "assessment"]));
t("splitSideTabs for an RM: Projections (outside their scope) is ABSENT from the figures side, never disabled",
  eq(keys(W.splitSideTabs("wb-evidence", "right", rm)), ["spreading", "assessment"]) && W.splitSideTabs("wb-evidence", "right", rm).every((x) => !("disabled" in x)),
  keys(W.splitSideTabs("wb-evidence", "right", rm)).join(", "));
t("splitSideTabs of an unsplit or unknown workbench → []",
  eq(W.splitSideTabs("wb-risk", "left", ALL), []) && eq(W.splitSideTabs("wb-nope", "right", ALL), []));
let sideWider = [];
for (const [who, can] of [["rm", rm], ["portfolio", portfolio], ["compliance", compliance], ["treasury", treasury], ["demo", demo]]) {
  for (const w of SPLITS) for (const side of ["left", "right"]) {
    for (const x of W.splitSideTabs(w, side, can)) if (!can(x.key) || !w.split[side].includes(x.key)) sideWider.push(`${who}:${w.key}/${side}/${x.key}`);
  }
}
t("five readers: a pane's tabs are only its side's tabs the reader can open", sideWider.length === 0, sideWider.join(", "));
t("splitSecondary(docintel): the figures side's first tab, spreading", W.splitSecondary("docintel", ALL) === "spreading");
t("...the remembered tab of the other side wins while the reader can open it", W.splitSecondary("docintel", ALL, "projections") === "projections");
t("...a remembered tab from the SAME side, a stale key or another workbench's tab is ignored",
  W.splitSecondary("docintel", ALL, "bankingasr") === "spreading" && W.splitSecondary("docintel", ALL, "nosuch") === "spreading"
  && W.splitSecondary("docintel", ALL, "doccompare") === "spreading");
t("...a remembered tab the reader can no longer open falls back to the first one they can (RM: projections → spreading)",
  W.splitSecondary("docintel", rm, "projections") === "spreading");
t("splitSecondary(doccompare) → creditproposal; remembered annexures → annexures; from the memo side → doccompare",
  W.splitSecondary("doccompare", ALL) === "creditproposal" && W.splitSecondary("doccompare", ALL, "annexures") === "annexures"
  && W.splitSecondary("commentary", ALL) === "doccompare" && W.splitSecondary("creditproposal", ALL, "doccompare") === "doccompare");
t("splitSecondary: nothing openable on the other side → undefined (no side by side for that reader)",
  W.splitSecondary("creditproposal", (k) => k !== "doccompare") === undefined && W.splitSecondary("spreading", (k) => k === "spreading") === undefined);
t("splitSecondary of a screen on no split side → undefined", W.splitSecondary("risklab", ALL) === undefined && W.splitSecondary("nope", ALL) === undefined);
t("side by side from 1280 px, panes at least 520 px, a 16 px gap", W.SPLIT_MIN_VIEWPORT === 1280 && W.SPLIT_MIN_PANE === 520 && W.SPLIT_GAP === 16);
t("splitFits: 1056 px holds two panes and the gap, 1055 does not; null / NaN / a string never fit",
  W.splitFits(1056) && W.splitFits(1600) && !W.splitFits(1055) && !W.splitFits(null) && !W.splitFits(NaN) && !W.splitFits("2000"));

const splitStore = new Map();
Object.defineProperty(globalThis, "localStorage", {
  configurable: true, writable: true,
  value: { getItem: (k) => (splitStore.has(k) ? splitStore.get(k) : null), setItem: (k, v) => splitStore.set(k, String(v)), removeItem: (k) => splitStore.delete(k) },
});
t("the preference key is helix.wb.split; nothing stored reads as {} (side by side OFF by default)",
  W.SPLIT_PREFS_KEY === "helix.wb.split" && eq(W.loadSplitPrefs(), {}) && W.loadSplitPrefs()["wb-evidence"] === undefined);
const p0 = {};
const p1 = W.withSplitOn(p0, "wb-evidence", true);
t("withSplitOn turns one workbench on, purely (the input object is untouched)", eq(p1, { "wb-evidence": { on: true } }) && eq(p0, {}));
t("...unchanged input comes back as the same object; an unsplit / unknown workbench is ignored",
  W.withSplitOn(p1, "wb-evidence", true) === p1 && W.withSplitOn(p1, "wb-risk", true) === p1 && W.withSplitOn(p1, "wb-nope", true) === p1);
const p2 = W.withPaneTab(p1, "wb-evidence", "right", "projections");
t("withPaneTab remembers a side's tab and keeps the switch", eq(p2, { "wb-evidence": { on: true, right: "projections" } }));
t("...a key on the other side, outside the workbench, or unknown is ignored (same object)",
  W.withPaneTab(p2, "wb-evidence", "right", "docintel") === p2 && W.withPaneTab(p2, "wb-evidence", "left", "doccompare") === p2
  && W.withPaneTab(p2, "wb-evidence", "left", "nosuch") === p2 && W.withPaneTab(p2, "wb-risk", "left", "risklab") === p2);
t("...the same tab again is a no-op (same object)", W.withPaneTab(p2, "wb-evidence", "right", "projections") === p2);
t("...turning OFF a workbench that was never on is a no-op (off is the default)", W.withSplitOn(p2, "wb-cam", false) === p2);
W.saveSplitPrefs(W.withSplitOn(W.withSplitOn(p2, "wb-cam", true), "wb-evidence", false));
t("saveSplitPrefs → loadSplitPrefs round-trips, per workbench (turning off keeps the remembered tab)",
  eq(W.loadSplitPrefs(), { "wb-evidence": { on: false, right: "projections" }, "wb-cam": { on: true } }), JSON.stringify(W.loadSplitPrefs()));
splitStore.set(W.SPLIT_PREFS_KEY, JSON.stringify({
  "wb-evidence": { on: "yes", left: "spreading", right: "projections" }, "wb-cam": [1], "wb-risk": { on: true }, "wb-nope": { on: true },
}));
t("junk is dropped: a non-boolean switch reads OFF, a tab on the wrong side, an array, an unsplit or unknown workbench",
  eq(W.loadSplitPrefs(), { "wb-evidence": { on: false, right: "projections" } }), JSON.stringify(W.loadSplitPrefs()));
splitStore.set(W.SPLIT_PREFS_KEY, "{not json");
t("an unreadable store reads as {} and never throws", eq(W.loadSplitPrefs(), {}));
Object.defineProperty(globalThis, "localStorage", { configurable: true, get() { throw new Error("blocked"); } });
let splitThrew = false;
try { W.saveSplitPrefs({ "wb-cam": { on: true } }); W.loadSplitPrefs(); } catch { splitThrew = true; }
t("a blocked store never throws (best-effort): the page keeps its own state", !splitThrew && eq(W.loadSplitPrefs(), {}));
if (hadLs) Object.defineProperty(globalThis, "localStorage", hadLs); else delete globalThis.localStorage;

/* ================================================================== 10. stages made of workbenches */
// (Section 10, not 9: unit C's split-pane workbenches take section 9 on the shared branch.)
console.log("== 10. stages made of workbenches ==");
const stageWbs = S.STAGES.map((st) => [st.key, st.groups.map((g) => g.workbench)]);
t("request [wb-request] · evidence [wb-evidence, wb-risk] · review [wb-cam, wb-decision] · release [wb-release] · monitoring [wb-monitoring]",
  eq(stageWbs, [["request", ["wb-request"]], ["evidence", ["wb-evidence", "wb-risk"]], ["review", ["wb-cam", "wb-decision"]], ["release", ["wb-release"]], ["monitoring", ["wb-monitoring"]]]),
  JSON.stringify(stageWbs));
const dealStageWbs = W.WORKBENCHES.filter((w) => w.tier === "Deal Stages").map((w) => w.key);
t("every Deal Stages workbench is a group of exactly one stage, and every stage group is a Deal Stages workbench",
  dealStageWbs.every((k) => stageWbs.filter(([, ws]) => ws.includes(k)).length === 1)
  && stageWbs.every(([, ws]) => ws.every((k) => W.workbenchMeta(k)?.tier === "Deal Stages")));
const groupMismatch = S.STAGES.flatMap((st) => st.groups.filter((g) => !eq(keys(g.tabs.filter((x) => !x.embed)), keys(W.workbenchMeta(g.workbench)?.tabs ?? []))).map((g) => `${st.key}/${g.workbench}`));
t("a stage's tabs are exactly its workbenches' tabs, in the workbench's order, plus its embeds", groupMismatch.length === 0
  && S.STAGES.every((st) => eq(keys(st.tabs), st.groups.flatMap((g) => keys(g.tabs)))), groupMismatch.join(", "));
t("embeds close their group (no workbench tab after an embed)",
  S.STAGES.every((st) => st.groups.every((g) => { const i = g.tabs.findIndex((x) => x.embed); return i < 0 || g.tabs.slice(i).every((x) => x.embed); })));
const embeds = S.STAGES.flatMap((st) => st.tabs.filter((x) => x.embed).map((x) => ({ stage: st.key, key: x.key, label: x.label, home: W.workbenchOf(x.key)?.key })));
t("five embeds: Borrower, Collateral, Source feeds, Limits tree, Customer-360 — each at home in Counterparty & Group 360",
  eq(embeds.map((e) => `${e.stage}:${e.key}=${e.label}@${e.home}`), [
    "request:counterparties=Borrower@wb-counterparty", "request:collateraljourney=Collateral@wb-counterparty",
    "evidence:sourcefeeds=Source feeds@wb-counterparty", "release:limits=Limits tree@wb-counterparty", "monitoring:customer360=Customer-360@wb-counterparty",
  ]), JSON.stringify(embeds));
t("every embed names a registry key whose home workbench exists and is not one of the stage's own workbenches",
  embeds.every((e) => META[e.key]?.nav && e.home && !S.stageDef(e.stage).groups.some((g) => g.workbench === e.home)));
t("an embed never counts as a second home: each embed key is a tab of exactly one workbench and listed once by the palette",
  embeds.every((e) => homes.get(e.key)?.length === 1 && P.filter((x) => x.key === e.key && x.kind === "screen").length === 1));
t("only an embed carries a stage label; a workbench tab reads its workbench's label", S.STAGES.every((st) => st.tabs.every((x) => !!x.label === !!x.embed)));
t("a key is a tab of at most one stage", (() => { const m = new Map(); for (const st of S.STAGES) for (const x of st.tabs) m.set(x.key, (m.get(x.key) ?? 0) + 1); return [...m.values()].every((n) => n === 1); })());
t("the case-wide keys each have one home: Deal file and Workflow & SLA in Pipeline & RM Book, Notings in Decision & Committee",
  eq([...S.CASE_WIDE].map((k) => [k, W.workbenchOf(k)?.key]), [["workspace", "wb-pipeline"], ["workflowtracker", "wb-pipeline"], ["notings", "wb-decision"]]));
t("every landing is a non-conditional tab of its stage", S.STAGES.every((st) => st.tabs.some((x) => x.key === st.landing && !x.appliesTo)));
let stageWidens = [];
for (const [who, can] of [["rm", rm], ["portfolio", portfolio], ["compliance", compliance], ["treasury", treasury], ["demo", demo]]) {
  for (const st of S.STAGES) {
    const shown = S.stageGroups(st.key, S.UNKNOWN_TAB_FLAGS, can).flatMap((g) => keys(g.tabs));
    const want = keys(S.stageTabs(st.key).filter((x) => can(x.key)));
    if (!eq(shown, want)) stageWidens.push(`${who}:${st.key}`);
    if (S.stageGroups(st.key, S.UNKNOWN_TAB_FLAGS, can).some((g) => g.tabs.length === 0)) stageWidens.push(`${who}:${st.key} empty group`);
  }
}
t("five readers: a stage's groups show exactly its tabs the reader can open, no empty group", stageWidens.length === 0, stageWidens.join(", "));
t("RM on Evidence & appraisal: both groups, the source feeds embed closing Evidence & Financials",
  eq(S.stageGroups("evidence", S.UNKNOWN_TAB_FLAGS, rm).map((g) => [g.workbench, keys(g.tabs)]).slice(0, 1),
    [["wb-evidence", ["docintel", "thirdpartyreports", "bankingasr", "spreading", "assessment", "sourcefeeds"]]]),
  JSON.stringify(S.stageGroups("evidence", S.UNKNOWN_TAB_FLAGS, rm).map((g) => [g.workbench, keys(g.tabs)])));

const total = pass + fail;
console.log(`\nworkbench selftest: ${pass} passed, ${fail} failed (${total} cases; minimum ${MIN_CASES})`);
process.exit(fail === 0 && total >= MIN_CASES ? 0 : 1);
