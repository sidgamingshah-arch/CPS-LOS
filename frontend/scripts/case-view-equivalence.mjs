#!/usr/bin/env node
/**
 * case-view-equivalence — the ONE case-view read and the per-endpoint fan-out hand the case rules the SAME facts.
 *
 *   node frontend/scripts/case-view-equivalence.mjs                        offline: four fixture deals (plain node 22, no flags)
 *   node frontend/scripts/case-view-equivalence.mjs --live REF [REF…]      live: read-only GETs through HELIX_GATEWAY
 *                                                                          (default http://localhost:8080) — the server's own
 *                                                                          GET /decision/api/case/{ref} against the endpoints
 *   node frontend/scripts/case-view-equivalence.mjs --snapshot REF [REF…]  live rows (read-only GETs), the view built by the
 *                                                                          port below — for a stack whose decision-service
 *                                                                          does not answer the case view yet
 *
 * BOTH SIDES ARE THE SHIPPED CODE, not a copy:
 *  - the FAN-OUT is case-state.ts's own `useFanOut`, type-stripped with its imports injected: its React hooks are a
 *    synchronous reader over the deal's raw endpoint rows (useRead answers each key once its read has settled,
 *    useMemo runs its callback), its API calls answer those rows (absent = HTTP 404), and the page helpers it
 *    applies (releasePosture / releaseMeaning, SIMULATED_SOURCE, addedAfterSanction / changedAfterSanction,
 *    sanctionOf) are the page modules' own definitions, cut from their sources;
 *  - the CASE VIEW is `factsFromCaseView` (case-view-facts.ts) over the view decision CaseViewService builds from
 *    the SAME rows — offline, a port of its quoting (the field lists scripts/e2e_case_view.py pins against the live
 *    server); live, the server's own answer.
 *
 * EQUAL means: for every fact both paths hold `ok`, every field both carry is equal — except a field the case-view
 * fact itself declares not stated (a "field: why" entry of its notStated), and the rows the view intentionally lists
 * fewer of: open work items (payload reduced to the owner-role key the view quotes), pending concessions, open MER
 * items and the latest drawdown are compared row for row on what the view lists; covenant schedules, collections
 * cases, rating reviews (and every drawdown / MER item) are compared as counts. A fact gated off on one path
 * (skipped) is not compared; `ok` on one path and `none` / `failed` on the other is a mismatch. The raw rows the
 * hubs read — the risk summary (rating pins, capital, pricing), the latest decision row (conditions, deviations,
 * COI flag, the routing basis' obligor aggregate and FX snapshot), the release status, the round, the structure —
 * are compared the same way, and so are the stage statuses, the pill and the next-step keys the rules derive.
 *
 * CASE_VIEW_FACTS=<file in frontend/src> maps the view with another copy of the mapper (e.g. the previous
 * revision, to watch this check fail on it). Exit 0 when every comparison passes and at least MIN_CASES ran; 1 otherwise.
 */
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { stripTypeScriptTypes } from "node:module";

process.removeAllListeners("warning"); // node's ExperimentalWarning for type stripping is not a failure
const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(HERE, "..", "src");
const MIN_CASES = 60;
const read = (f) => fs.readFileSync(path.join(SRC, f), "utf8");

const R = await import(path.join(SRC, "case-rules.ts"));
const CVF = await import(path.join(SRC, process.env.CASE_VIEW_FACTS || "case-view-facts.ts"));

let pass = 0, fail = 0;
const t = (name, cond, detail = "") => {
  if (cond) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}${detail ? `  — ${String(detail).slice(0, 1500)}` : ""}`); }
};

/* ================================================================== cutting definitions out of the shipped sources */

/** Index just past the template literal that opens at `i` (nested `${…}` and templates inside it included). */
function skipTemplate(src, i) {
  for (let j = i + 1; j < src.length; j++) {
    if (src[j] === "\\") { j++; continue; }
    if (src[j] === "`") return j;
    if (src[j] === "$" && src[j + 1] === "{") j = skipCode(src, j + 2);
  }
  throw new Error("unterminated template literal");
}
/** Index of the `}` that closes code opened just before `i` (strings and templates skipped). */
function skipCode(src, i) {
  let depth = 1;
  for (let j = i; j < src.length; j++) {
    const c = src[j];
    if (c === '"' || c === "'") { j = skipString(src, j); continue; }
    if (c === "`") { j = skipTemplate(src, j); continue; }
    if (c === "{") depth++;
    else if (c === "}" && --depth === 0) return j;
  }
  throw new Error("unbalanced braces");
}
function skipString(src, i) {
  for (let j = i + 1; j < src.length; j++) { if (src[j] === "\\") { j++; continue; } if (src[j] === src[i]) return j; }
  throw new Error("unterminated string");
}
/** One top-level definition (`[export] function name` / `[export] const name`) of a source, without `export`. */
function cut(src, name, file) {
  const m = new RegExp(String.raw`^(?:export\s+)?(function|const)\s+${name}\b`, "m").exec(src);
  if (!m) throw new Error(`${file}: no top-level definition of ${name}`);
  const fn = m[1] === "function";
  let depth = 0, sawBody = false;
  for (let j = m.index; j < src.length; j++) {
    const c = src[j];
    if (c === '"' || c === "'") { j = skipString(src, j); continue; }
    if (c === "`") { j = skipTemplate(src, j); continue; }
    if (c === "/" && src[j + 1] === "/") { j = src.indexOf("\n", j); continue; }
    if (c === "/" && src[j + 1] === "*") { j = src.indexOf("*/", j + 2) + 1; continue; }
    if ("({[".includes(c)) { if (fn && c === "{" && depth === 0) sawBody = true; depth++; continue; }
    if (")}]".includes(c)) { depth--; if (fn && c === "}" && depth === 0 && sawBody) return src.slice(m.index, j + 1).replace(/^export\s+/, ""); continue; }
    if (!fn && c === ";" && depth === 0) return src.slice(m.index, j + 1).replace(/^export\s+/, "");
  }
  throw new Error(`${file}: the definition of ${name} does not end`);
}
const strip = (ts) => stripTypeScriptTypes(ts, { mode: "strip" });

/** The page helpers case-state.ts applies, cut from the page modules (React modules node cannot load whole). */
const H = (() => {
  const parts = [
    ["pages/LimitReleaseStatus.tsx", ["releasePosture", "nodes", "releaseMeaning"]],
    ["pages/spread-confirm.ts", ["SIMULATED_SOURCE"]],
    ["pages/covenant-sanction.tsx", ["t", "addedAfterSanction", "changedAfterSanction"]],
    ["pages/rating-grades.tsx", ["APPROVING_OUTCOMES", "isSanction", "sanctionOf", "modelResultLabel"]],
    ["case-header.ts", ["maybe", "caseKey"]],
  ];
  const ts = parts.map(([f, names]) => names.map((n) => cut(read(f), n, f)).join("\n")).join("\n");
  return new Function(`${strip(ts)}\nreturn { releasePosture, releaseMeaning, SIMULATED_SOURCE, addedAfterSanction, changedAfterSanction, sanctionOf, modelResultLabel, maybe, caseKey };`)();
})();

/* ================================================================== the fan-out: case-state.ts useFanOut, hooks replaced */

let SOURCE = null;            // the deal's raw reads: { get(name, ...args) → Promise<row> } (absent = rejected HTTP 404)
const READS = new Map();      // useRead key → its settled { data, error, loading:false }
const PENDING = new Map();    // useRead key → its read fn (this pass)
const get = (name, ...args) => SOURCE.get(name, ...args);
const API = {
  cad: { inbox: () => get("cadInbox"), view: (id) => get("cadView", id) },
  caseView: () => Promise.reject(new Error("the fan-out never reads the case view")),
  collections: { list: () => get("collections") },
  commentary: { list: () => get("commentary") },
  cps: { gate: (_r, fr) => get("gate", fr) },
  decision: { latest: () => get("decision"), proposalVersions: () => get("proposalVersions"), covenants: () => get("covenants") },
  disbursement: { history: () => get("drawdowns") },
  mer: { forApp: () => get("mer") },
  optimiser: { listExceptions: () => get("pricingExceptions") },
  origination: { get: () => get("application"), docs: () => get("documents"), analysis: () => get("analysis"), envelope: () => get("envelope"),
    lifecycle: () => get("lifecycle") },
  perfection: { list: () => get("perfection") },
  ratingReview: { validity: () => get("validity"), list: () => get("ratingReviews") },
  risk: { summary: () => get("summary"), scoringApproval: () => get("scoringApproval") },
  structure: { get: () => get("structure") },
  tasks: { subject: () => get("tasks") },
  tracking: { list: () => get("schedules") },
  workflow: { gate: (_r, key) => get("approvalGate", key) },
  limits: { releaseStatus: () => get("releaseStatus") },
};
let DEAL_ROWS = [], CP_ROWS = [];
const DEPS = {
  react: { useEffect: () => {}, useMemo: (f) => f(), useRef: (v) => ({ current: v }) },
  "./api": API,
  "./case-view-facts": await import(path.join(SRC, "case-view-facts.ts")),
  "./case-header": {
    caseKey: H.caseKey, maybe: H.maybe, invalidateCaseHeader: () => {}, shared: (_k, fn) => fn(), useBump: () => 0, useInboxEpoch: () => 0,
    useRead: (key, _subject, fn) => {
      if (!key) return { data: null, error: null, loading: false };
      if (READS.has(key)) return READS.get(key);
      PENDING.set(key, fn);
      return { data: null, error: null, loading: true };
    },
  },
  "./case-rules": R,
  "./ui": {
    useDeals: () => ({ deals: DEAL_ROWS, loading: false, error: null }),
    useCounterparties: () => ({ counterparties: CP_ROWS, loading: false, error: null }),
  },
  "./pages/LimitReleaseStatus": { releasePosture: H.releasePosture, releaseMeaning: H.releaseMeaning },
  "./pages/spread-confirm": { SIMULATED_SOURCE: H.SIMULATED_SOURCE },
  "./pages/covenant-sanction": { addedAfterSanction: H.addedAfterSanction, changedAfterSanction: H.changedAfterSanction },
  "./pages/rating-grades": { sanctionOf: H.sanctionOf },
};
const useFanOut = (() => {
  let js = strip(read("case-state.ts"));
  const prologue = [];
  js = js.replace(/^import\s*\{([\s\S]*?)\}\s*from\s*"([^"]+)";/gm, (_m, names, from) => {
    if (!(from in DEPS)) throw new Error(`case-state.ts imports ${from}, which this check does not inject`);
    const binds = names.split(",").map((x) => x.trim()).filter(Boolean).map((x) => x.replace(/\s+as\s+/, ": "));
    prologue.push(`const { ${binds.join(", ")} } = __deps[${JSON.stringify(from)}];`);
    return "";
  });
  if (/^import\b/m.test(js)) throw new Error("case-state.ts has an import this check cannot inject");
  js = js.replace(/^export\s+/gm, "");
  return new Function("__deps", `${prologue.join("\n")}\n${js}\nreturn useFanOut;`)(DEPS);
})();

/** The fan-out's CaseStateResult for a deal: useFanOut re-run until every read it asks for has settled. */
async function fanOut(ref, source, dealRow, cpRow) {
  SOURCE = source; READS.clear(); DEAL_ROWS = dealRow ? [dealRow] : []; CP_ROWS = cpRow ? [cpRow] : [];
  for (let passNo = 0; passNo < 16; passNo++) {
    PENDING.clear();
    const out = useFanOut(ref, true, "HTTP 404 — the equivalence check reads the per-endpoint path");
    if (!PENDING.size) return out;
    for (const [key, fn] of [...PENDING]) {
      try { READS.set(key, { data: await fn(), error: null, loading: false }); }
      catch (e) { READS.set(key, { data: null, error: String(e?.message ?? e), loading: false }); }
    }
  }
  throw new Error("the fan-out did not settle");
}

/* ================================================================== the case view, as decision CaseViewService quotes the same rows */

const TASK_OPEN = new Set(["OPEN", "ASSIGNED"]);
const PEX_PENDING = new Set(["PENDING_L1", "PENDING_L2"]);
const MER_OPEN = new Set(["OPEN", "SUBMITTED", "OVERDUE", "ESCALATED"]);
const APPROVING = new Set(["APPROVE", "CONDITIONAL_APPROVE"]);
const isObj = (v) => !!v && typeof v === "object" && !Array.isArray(v);
const quote = (node, ns, prefix, ...fields) => Object.fromEntries(fields.map((f) => {
  if (isObj(node) && f in node) return [f, node[f]];
  ns.push(`${prefix}${f}: not returned by the source read`);
  return [f, null];
}));
const countBy = (rows, f) => {
  const out = {};
  for (const r of rows) { const k = r?.[f] == null ? "NOT_STATED" : String(r[f]); out[k] = (out[k] ?? 0) + 1; }
  return out;
};
const sOK = (sources, facts, ns = []) => ({ state: "OK", sources, reason: null, facts, notStated: [...new Set(ns)] });
const sNONE = (sources, reason) => ({ state: "NONE", sources, reason, facts: null, notStated: [] });
const sNS = (sources, reason) => ({ state: "NOT_STATED", sources, reason, facts: null, notStated: [] });
const sanctionRow = (history) => history.filter((d) => d.status === "DECIDED" && APPROVING.has(String(d.outcome ?? "").toUpperCase()) && d.decidedAt)
  .sort((a, b) => Date.parse(b.decidedAt) - Date.parse(a.decidedAt))[0] ?? null;

/** CaseViewService.view over a fixture's rows (`r`: name → row; absent = the read answered 404). */
function caseViewOf(ref, r) {
  const src = (p) => [`GET ${p}`];
  const app = r.application, env = r.envelope, sum = r.summary;
  const view = { applicationRef: ref, asOf: "2026-11-22T10:00:00Z", readOnly: true, basis: "a pure aggregation of existing reads" };

  { // deal (+ origination's lock verdict)
    const ns = [];
    const f = quote(app, ns, "", "reference", "status", "requestedAmount", "currency", "facilityType", "tenorMonths", "counterpartyRef",
      "counterpartyName", "jurisdiction", "segment", "spreadConfirmed", "createdAt", "updatedAt");
    const lk = r.locks;
    for (const [fact, field] of [["structureLock", "structureLocked"], ["financialsLock", "financialsLocked"], ["lockReasons", "reasons"], ["lockBasis", "basis"]]) {
      if (isObj(lk) && field in lk) f[fact] = lk[field];
      else { f[fact] = null; ns.push(`${fact}: not returned by the source read (${field})`); }
    }
    view.deal = sOK(src(`/origination/api/applications/${ref}`), f, ns);
  }
  { // proposal (the envelope)
    const ns = [];
    const f = quote(env, ns, "", "totalProposedAmount", "totalProposedBasis", "totalProposedReason", "currency", "proposedByCurrency", "tenorMonths");
    f.mainLineFacilityCount = env.facilities.length;
    f.mainLineFacilityCountBasis = "rows of the envelope's facilities list";
    f.facilities = env.facilities.map((x) => quote(x, ns, "facilities[].", "reference", "ordinal", "primary", "facilityType", "amount", "currency"));
    view.proposal = sOK(src(`/origination/api/applications/${ref}/envelope`), f, ns);
  }
  view.spread = sNONE(src(`/origination/api/applications/${ref}/spread/versions`), `No spread version recorded for ${ref}`);
  { // rating / pricing / capital (one risk summary read)
    const s = src(`/risk/api/risk/${ref}`);
    if (!sum.rating) view.rating = sNONE(s, "No rating computed (the risk summary's rating is null)");
    else {
      const ns = [];
      const f = quote(sum.rating, ns, "", "id", "finalGrade", "modelGrade", "pd", "lgd", "overridden", "escalated", "confirmed", "confirmedBy",
        "confirmedAt", "approvalRequired", "requiredAuthority", "approvalStatus", "createdAt");
      f.pins = quote(sum.rating, ns, "pins.", "pdPackId", "pdPackCode", "pdPackVersion", "lgdPackCode", "lgdPackVersion", "scorecardPackCode",
        "scorecardPackVersion", "modelKey", "modelVersion", "calibrationSource", "calibrationRef", "pinBasis");
      Object.assign(f, quote(sum.rating, ns, "", "overriddenBy"));
      f.scoreBreakdown = quote(sum.rating.scoreBreakdown, ns, "scoreBreakdown.", "gradeSource");
      view.rating = sOK(s, f, ns);
    }
    if (!sum.pricing) view.pricing = sNONE(s, "No pricing of record (the risk summary's pricing is null)");
    else { const ns = []; view.pricing = sOK(s, quote(sum.pricing, ns, "", "id", "recommendedRate", "raroc", "hurdleRaroc", "belowHurdle", "capitalCharge", "createdAt"), ns); }
    if (!sum.capital) view.capital = sNONE(s, "No capital projection (the risk summary's capital is null)");
    else {
      const ns = [];
      view.capital = sOK(s, quote(sum.capital, ns, "", "id", "exposureClass", "jurisdiction", "ead", "baseRiskWeight", "appliedRiskWeight", "rwa",
        "capitalRequired", "capitalRatio", "capitalPackCode", "capitalPackVersion", "ecraPackCode", "ecraPackVersion", "createdAt", "currency"), ns);
    }
  }
  const latest = r.decision ?? null;
  const history = r.history ?? (latest ? [latest] : []);
  const sanction = sanctionRow(history);
  { // decision
    const s = [`GET /decision/api/decisions/${ref}`, `GET /decision/api/decisions/${ref}/history`];
    if (!latest) view.decision = sNONE(s, `No credit decision for ${ref}`);
    else {
      const ns = [];
      const l = quote(latest, ns, "latest.", "id", "status", "outcome", "requiredAuthority", "decisionMode", "committeeMode", "quorumRequired",
        "committeeLabel", "approvalGateStageKey", "routedBy", "routedExposure", "amount", "currency", "finalGrade", "decidedBy", "deciderRole",
        "decidedAt", "doaPackCode", "doaPackVersion", "ruleApplied", "createdAt", "requireCoiAttestation", "deviations", "conditions");
      const rb = latest.routingBasis;
      if (!rb) { l.routingBasis = null; ns.push("latest.routingBasis: not recorded — routed before V99.1 (LEGACY_SINGLE_SIGNATORY)"); }
      else {
        l.routingBasis = Object.fromEntries(["basis", "routedOn", "currency", "matrixCurrency", "dealCurrency", "requestedAmount", "facilityCount",
          "fxSource", "dealExposure", "routedExposure", "matrixCurrencySource", "note", "dealExposureInDealCurrency", "obligorAggregate", "fxSnapshot"]
          .filter((k) => k in rb).map((k) => [k, rb[k]]));
      }
      view.decision = sOK(s, {
        latest: l, historyCount: history.length,
        approvingOfRecord: sanction ? quote(sanction, ns, "approvingOfRecord.", "id", "status", "outcome", "requiredAuthority", "decisionMode",
          "finalGrade", "routedExposure", "currency", "decidedBy", "decidedAt", "conditions") : null,
        approvingOfRecordBasis: "the most recently decided DECIDED APPROVE / CONDITIONAL_APPROVE row",
      }, ns);
    }
  }
  { // cad
    const cases = (r.cadInbox ?? []).filter((c) => c.applicationRef === ref).sort((a, b) => a.id - b.id);
    const ns = [];
    const f = { total: cases.length, cases: cases.map((c) => quote(c, ns, "cases[].", "id", "status", "cpType", "checklistKey", "createdBy", "createdAt", "updatedAt")) };
    if (!cases.length) f.latest = null;
    else {
      const id = cases[cases.length - 1].id;
      const v = r.cadView[id];
      const l = quote(v.cadCase, ns, "latest.", "id", "status", "checklistKey", "createdBy", "createdAt", "updatedAt");
      const st = v.cadCase.status;
      Object.assign(l, {
        completed: ["COMPLETED", "LIMIT_RELEASED"].includes(st), limitReleased: st === "LIMIT_RELEASED", completedBasis: "b",
        itemCount: v.items.length, mandatoryTotal: v.items.filter((i) => i.mandatory).length,
        mandatoryResolved: v.items.filter((i) => i.mandatory && ["COMPLIED", "WAIVED"].includes(i.status)).length,
        pendingDeviations: v.deviations.filter((d) => ["PENDING_L1", "PENDING_L2"].includes(d.status)).length, checklistBasis: "b",
      });
      f.latest = l;
    }
    view.cad = sOK(src(`/decision/api/cad/cases?applicationRef=${ref}`), f, ns);
  }
  { // limits
    const ns = [];
    view.limits = sOK(src(`/limits/api/limits/by-application/${ref}/release-status`), quote(r.releaseStatus, ns, "", "totalNodes", "releaseRequiredNodes",
      "awaitingRelease", "released", "byStatus", "releasedBy", "releasedAt"), ns);
  }
  { // disbursement (newest first, as historyFor answers)
    const list = r.drawdowns ?? [];
    const d = list[0];
    view.disbursement = sOK(src(`/decision/api/disbursement/${ref}`), {
      total: list.length, byStatus: countBy(list, "status"),
      latest: d ? { id: d.id, facilityRef: d.facilityRef, drawdownNo: d.drawdownNo, status: d.status, amount: d.amount, currency: d.currency,
        requestedBy: d.requestedBy, requestedAt: d.requestedAt, releasedAt: d.releasedAt, authorizedBy: d.authorizedBy,
        authorizedAt: d.authorizedAt, milestoneSequence: d.milestoneSequence } : null,
    });
  }
  { // covenants
    const list = r.covenants ?? [];
    const ns = [];
    const f = { total: list.length, active: list.filter((c) => c.active).length };
    if (!sanction) {
      f.addedAfterSanction = null; f.changedAfterSanction = null;
      ns.push("addedAfterSanction / changedAfterSanction: no approving decision of record — nothing was sanctioned for a covenant to be added or changed after");
    } else {
      const at = Date.parse(sanction.decidedAt);
      Object.assign(f, {
        sanctionDecisionId: sanction.id, sanctionDecidedAt: sanction.decidedAt,
        addedAfterSanction: list.filter((c) => Date.parse(c.createdAt) > at).map((c) => c.id),
        changedAfterSanction: list.filter((c) => !(Date.parse(c.createdAt) > at) && c.updatedAt && Date.parse(c.updatedAt) > at).map((c) => c.id),
      });
    }
    f.afterSanctionBasis = "b";
    view.covenants = sOK(src(`/decision/api/decisions/${ref}/covenants`), f, ns);
  }
  { // mer
    const ns = [];
    const open = (r.mer ?? []).filter((m) => MER_OPEN.has(m.status))
      .map((m) => quote(m, ns, "openItems[].", "id", "itemType", "category", "description", "criticality", "owner", "dueDate", "status"));
    view.mer = sOK([`GET /decision/api/mer/summary?reference=${ref}`, `GET /decision/api/mer/${ref}`],
      { summary: r.merSummary, openCount: open.length, openItems: open, openBasis: "b" }, ns);
  }
  { // workItems
    const ns = [];
    const rows = r.tasks ?? [];
    const open = rows.filter((x) => TASK_OPEN.has(x.status)).map((x) => {
      const row = quote(x, ns, "openItems[].", "taskRef", "subjectType", "taskType", "queueKey", "assignee", "status", "priority", "dueAt",
        "slaHours", "slaBreached", "reworkCycle", "createdBy", "createdAt");
      const p = x.payload ?? {};
      const key = p.requiredAuthority != null ? "requiredAuthority" : p.authority != null ? "authority" : null;
      row.ownerRole = key ? p[key] : null;
      row.ownerRoleKey = key ? `payload.${key}` : null;
      return row;
    });
    ns.push("openItems[].ownerRole: stated only where the item's payload names requiredAuthority or authority",
      "openItems[].businessDaySla / escalationOwner: no server field carries them");
    view.workItems = sOK(src(`/workflow/api/tasks/subject?ref=${ref}`), { total: rows.length, openCount: open.length, openItems: open, openBasis: "b" }, ns);
  }
  { // documents
    const rows = r.documents ?? [];
    view.documents = sOK(src(`/origination/api/applications/${ref}/documents`), {
      total: rows.length, verified: rows.filter((x) => x.verified === true).length, needsReview: rows.filter((x) => x.needsReview === true).length,
      byClassifiedType: countBy(rows, "classifiedType"),
    });
  }
  { // analysis
    const a = r.analysis;
    let lines = 0, simulated = 0;
    for (const p of a.periods) for (const l of p.lines) { lines++; if (typeof l.sourceDocument === "string" && l.sourceDocument.trim().toUpperCase() === "SIMULATED") simulated++; }
    const ns = [];
    view.analysis = sOK(src(`/origination/api/applications/${ref}/analysis`), {
      ...quote(a, ns, "", "spreadConfirmed"), periodCount: a.periods.length, lineCount: lines, simulatedLineCount: simulated, simulatedBasis: "b",
    }, ns);
  }
  { // proposals
    const list = r.proposalVersions ?? [];
    const l = [...list].sort((x, y) => y.version - x.version)[0];
    view.proposals = sOK(src(`/decision/api/decisions/${ref}/credit-proposal/versions`), {
      versionCount: list.length,
      latest: l ? { id: l.id, version: l.version, format: l.format, llmDrafted: l.llmDrafted, generatedBy: l.generatedBy, generatedAt: l.generatedAt } : null,
    });
  }
  view.commentary = sOK(src(`/decision/api/commentary/applications/${ref}`), { total: (r.commentary ?? []).length, byStatus: countBy(r.commentary ?? [], "status") });
  { // pricingExceptions
    const rows = r.pricingExceptions ?? [];
    const ns = [];
    const pending = rows.filter((p) => PEX_PENDING.has(p.status))
      .map((p) => quote(p, ns, "pending[].", "id", "status", "requiredAuthority", "requiredLevels", "proposedBy", "approverL1", "createdAt"));
    view.pricingExceptions = sOK(src(`/risk/api/risk/${ref}/pricing/exception`),
      { total: rows.length, byStatus: countBy(rows, "status"), pendingCount: pending.length, pending, pendingBasis: "b" }, ns);
  }
  view.schedules = sOK(src(`/decision/api/covenants/tracking/${ref}`), { total: (r.schedules ?? []).length, byStatus: countBy(r.schedules ?? [], "status") });
  view.collections = sOK(src(`/decision/api/collections?reference=${ref}`), {
    total: (r.collections ?? []).length, byStatus: countBy(r.collections ?? [], "status"),
    openCount: (r.collections ?? []).filter((c) => ["OPEN", "RESTRUCTURED", "LEGAL"].includes(c.status)).length, openBasis: "b",
  });
  view.ratingReviews = sOK(src(`/risk/api/rating-review?reference=${ref}`), { total: (r.ratingReviews ?? []).length, byStatus: countBy(r.ratingReviews ?? [], "status") });
  { // structure (404 = NONE: a standard deal)
    const s = src(`/origination/api/applications/${ref}/structure`);
    if (!r.structure) view.structure = sNONE(s, "origination-service answered the structure read with HTTP 404 — no specialised structure is set (a standard deal)");
    else {
      const ns = [];
      view.structure = sOK(s, {
        ...quote(r.structure.structure, ns, "structure.", "structureType", "islamic"), ...quote(r.structure, ns, "", "valid"),
        findingCount: r.structure.findings.length, participantCount: r.structure.participants.length,
      }, ns);
    }
  }
  { const ns = []; view.validity = sOK(src(`/risk/api/rating-review/validity?reference=${ref}`), quote(r.validity, ns, "", "configured", "ratingId", "confirmed", "grade",
    "dueDate", "daysToExpiry", "expired", "rung", "reviewItemId", "reviewStatus", "policyKey", "policyVersion", "note"), ns); }
  {
    const s = src(`/risk/api/risk/${ref}/scoring-approval`);
    if (!r.scoringApproval) view.scoringApproval = sNONE(s, `risk-service answered the scoring-approval read with HTTP 404 No rating for ${ref}`);
    else { const ns = []; view.scoringApproval = sOK(s, quote(r.scoringApproval, ns, "", "finalGrade", "approvalRequired", "requiredAuthority", "approvalStatus", "confirmed"), ns); }
  }
  view.perfection = sOK(src(`/decision/api/perfection/cases?subjectRef=${ref}`), { total: (r.perfection ?? []).length, byStatus: countBy(r.perfection ?? [], "status") });
  { // cpGates: every main-line facility of the envelope
    const ns = [];
    const gates = env.facilities.map((x) => {
      const g = r.gate[x.reference];
      return {
        facilityRef: g.facilityRef, canDrawdown: g.canDrawdown, mandatoryOpen: g.mandatoryOpen, mandatoryTotal: g.mandatoryTotal,
        blockerCount: (g.blockers ?? []).length, blockers: g.blockers.map((b) => quote(b, ns, "gates[].blockers[].", "code", "title", "description")),
      };
    });
    view.cpGates = sOK([`GET /origination/api/applications/${ref}/envelope`, ...env.facilities.map((x) => `GET /decision/api/cps/gate/${ref}/${x.reference}`)],
      { facilityCount: env.facilities.length, gates }, ns);
  }
  { // round: read at the gate the latest decision names
    const key = latest?.approvalGateStageKey;
    if (!latest) view.round = sNONE([`GET /decision/api/decisions/${ref}`], "No decision routed — there is no committee round to read");
    else if (!key) view.round = sNONE([`GET /decision/api/decisions/${ref}`], `Not read: decision #${latest.id} names no approval gate (not committee-class)`);
    else {
      const g = r.approvalGate[key];
      const ns = [];
      view.round = sOK([`GET /decision/api/decisions/${ref}`, `GET /workflow/api/workflow/instances/${ref}/approval-gates/${key}`], {
        ...quote(g, ns, "", "stageKey", "stageStatus", "armed", "quorum", "approvals", "dissents", "satisfied", "excludedActor", "slaDueAt", "slaBreached", "blockedReason"),
        decisionId: latest.id,
        recordedApprovals: g.recordedApprovals.map((v) => quote(v, ns, "recordedApprovals[].", "approver", "approverRole", "outcome", "approving", "castAt")),
      }, ns);
    }
  }
  { const ns = []; view.counterparty = sOK(src(`/counterparty/api/counterparties/by-reference/${app.counterpartyRef}`), quote(r.counterparty, ns, "", "reference", "legalName",
    "kycStatus", "cddTier", "customerRiskCategory", "groupId", "verifiedAt", "verifiedBy", "lifecycleStatus", "reKycDueDate"), ns); }
  { // lifecycle (origination's own verdict, quoted; an unknown ref is origination's 404 → NOT_STATED, CaseViewService.lifecycle)
    const s = src(`/origination/api/applications/${ref}/lifecycle`);
    if (!r.lifecycle) view.lifecycle = sNS(s, "origination-service answered the lifecycle read with HTTP 404");
    else {
      const ns = [];
      view.lifecycle = sOK(s, quote(r.lifecycle, ns, "", "status", "statusBasis", "statusDecisionId", "statusChangedAt", "statusAttributedTo",
        "derivedStatus", "derivedBasisDecisionId", "expectedEvent", "derivation", "derivationReason", "inSync", "rule"), ns);
    }
  }
  view.notStatedSections = Object.entries(view).filter(([, s]) => isObj(s) && s.state === "NOT_STATED").map(([k]) => k);
  return view;
}

/* ================================================================== the deal's rows, offline (fixtures) or live (the gateway) */

const reject404 = (what) => Promise.reject(Object.assign(new Error(`HTTP 404 — ${what} not found`), { status: 404 }));
const clone = (v) => JSON.parse(JSON.stringify(v));
/** A fixture's rows as the API answers them (one name per read; a keyed read takes its key). */
function fixtureSource(r) {
  const keyed = { cadView: "cadView", gate: "gate", approvalGate: "approvalGate" };
  return {
    get(name, key) {
      const v = keyed[name] ? r[keyed[name]]?.[key] : r[name];
      return v == null ? reject404(`${name}${key != null ? ` ${key}` : ""}`) : Promise.resolve(clone(v));
    },
  };
}
const GW = process.env.HELIX_GATEWAY || "http://localhost:8080";
const e = encodeURIComponent;
function liveSource(ref) {
  const urls = {
    application: () => `/origination/api/applications/${e(ref)}`, envelope: () => `/origination/api/applications/${e(ref)}/envelope`,
    documents: () => `/origination/api/applications/${e(ref)}/documents`, analysis: () => `/origination/api/applications/${e(ref)}/analysis`,
    structure: () => `/origination/api/applications/${e(ref)}/structure`, decision: () => `/decision/api/decisions/${e(ref)}`,
    summary: () => `/risk/api/risk/${e(ref)}`, validity: () => `/risk/api/rating-review/validity?reference=${e(ref)}`,
    tasks: () => `/workflow/api/tasks/subject?ref=${e(ref)}`, proposalVersions: () => `/decision/api/decisions/${e(ref)}/credit-proposal/versions`,
    commentary: () => `/decision/api/commentary/applications/${e(ref)}`, pricingExceptions: () => `/risk/api/risk/${e(ref)}/pricing/exception`,
    approvalGate: (k) => `/workflow/api/workflow/instances/${e(ref)}/approval-gates/${e(k)}`, scoringApproval: () => `/risk/api/risk/${e(ref)}/scoring-approval`,
    cadInbox: () => "/decision/api/cad/cases", cadView: (id) => `/decision/api/cad/cases/${e(id)}`,
    releaseStatus: () => `/limits/api/limits/by-application/${e(ref)}/release-status`, drawdowns: () => `/decision/api/disbursement/${e(ref)}`,
    perfection: () => `/decision/api/perfection/cases?subjectRef=${e(ref)}`, gate: (fr) => `/decision/api/cps/gate/${e(ref)}/${e(fr)}`,
    covenants: () => `/decision/api/decisions/${e(ref)}/covenants`, schedules: () => `/decision/api/covenants/tracking/${e(ref)}`,
    mer: () => `/decision/api/mer/${e(ref)}`, collections: () => `/decision/api/collections?reference=${e(ref)}`,
    ratingReviews: () => `/risk/api/rating-review?reference=${e(ref)}`, lifecycle: () => `/origination/api/applications/${e(ref)}/lifecycle`,
  };
  return {
    async get(name, key) {
      const res = await fetch(GW + urls[name](key));
      if (res.status === 404) return reject404(name);
      if (!res.ok) throw new Error(`HTTP ${res.status} — ${name}`);
      return res.json();
    },
  };
}
async function getJson(p) {
  const res = await fetch(GW + p);
  return { status: res.status, body: res.status === 200 ? await res.json() : await res.text() };
}
/** A live deal's rows, prefetched (read-only GETs), shaped like a fixture: a 404 leaves the row absent. */
async function snapshotRows(ref) {
  const L = liveSource(ref);
  const opt = (name, key) => L.get(name, key).catch((x) => { if (x?.status === 404) return undefined; throw x; });
  const r = {};
  for (const name of ["application", "envelope", "documents", "analysis", "structure", "decision", "summary", "validity", "tasks", "proposalVersions",
    "commentary", "pricingExceptions", "scoringApproval", "cadInbox", "releaseStatus", "drawdowns", "perfection", "covenants", "schedules", "mer",
    "collections", "ratingReviews", "lifecycle"]) r[name] = await opt(name);
  const more = async (p) => { const x = await getJson(p); return x.status === 200 ? x.body : undefined; };
  r.locks = await more(`/origination/api/applications/${e(ref)}/locks`);
  r.history = (await more(`/decision/api/decisions/${e(ref)}/history`)) ?? [];
  r.merSummary = await more(`/decision/api/mer/summary?reference=${e(ref)}`);
  r.counterparty = r.application?.counterpartyRef ? await more(`/counterparty/api/counterparties/by-reference/${e(r.application.counterpartyRef)}`) : undefined;
  r.cadView = {};
  for (const c of (r.cadInbox ?? []).filter((x) => x.applicationRef === ref)) r.cadView[c.id] = await opt("cadView", c.id);
  r.gate = {};
  for (const f of r.envelope?.facilities ?? []) if (f.reference) r.gate[f.reference] = await opt("gate", f.reference);
  r.approvalGate = {};
  const key = r.decision?.approvalGateStageKey;
  if (key) r.approvalGate[key] = await opt("approvalGate", key);
  return r;
}

/* ================================================================== the comparison */

const up = (v) => String(v ?? "").trim().toUpperCase();
const norm = (p) => p.replace(/\[\d+\]/g, "[]");
/** The field paths a notStated list names ("a.b: why", "x / y: why" names x and y). */
const gapPaths = (notStated) => (Array.isArray(notStated) ? notStated : []).flatMap((g) => String(g).split(":")[0].split(" / ").map((x) => x.trim()));
/** Every field both carry, recursively (a case-view object's own notStated excludes the fields it names). */
function common(a, b, p, excluded, out) {
  if (excluded.has(norm(p))) return;
  if (isObj(a) && isObj(b)) {
    const ex = new Set(excluded);
    for (const g of gapPaths(b.notStated)) ex.add(norm(p ? `${p}.${g}` : g));
    for (const k of Object.keys(a)) if (k !== "notStated" && k in b) common(a[k], b[k], p ? `${p}.${k}` : k, ex, out);
    return;
  }
  if (Array.isArray(a) && Array.isArray(b)) {
    if (a.length !== b.length) { out.push(`${p}: ${a.length} row(s) on the fan-out, ${b.length} in the case view`); return; }
    a.forEach((x, i) => common(x, b[i], `${p}[${i}]`, excluded, out));
    return;
  }
  if (JSON.stringify(a) !== JSON.stringify(b)) out.push(`${p || "(value)"}: fan-out ${JSON.stringify(a)} ≠ case view ${JSON.stringify(b)}`);
}
const nonZero = (m) => Object.fromEntries(Object.entries(m ?? {}).filter(([, n]) => n).map(([k, n]) => [up(k), n]));
const statusCounts = (rows) => { const m = {}; for (const x of rows) m[up(x.status)] = (m[up(x.status)] ?? 0) + 1; return m; };

/** The fan-out side of a list the view lists fewer of, reduced to what the view lists (documented in the header). */
const LISTED = {
  tasks: (rows) => rows.filter((x) => TASK_OPEN.has(up(x.status))).map((x) => {
    const p = x.payload ?? {};
    return { ...x, payload: p.requiredAuthority != null ? { requiredAuthority: p.requiredAuthority } : p.authority != null ? { authority: p.authority } : null };
  }),
  pricingExceptions: (rows) => rows.filter((x) => PEX_PENDING.has(up(x.status))),
  mer: (rows) => rows.filter((x) => MER_OPEN.has(up(x.status))),
};
const COUNTED = ["schedules", "collections", "ratingReviews", "drawdowns", "mer"];
/**
 * The fields of the raw rows the hubs and the next-action panel READ (hub-evidence, hub-release, DecisionBrief,
 * hub-request, hub-monitoring, case-header proposedExposure / existingExposure, gate-consequence, rating-grades).
 * A field the fan-out's row holds must be in the case view's row too: comparing only the fields both carry
 * cannot see one the view leaves out, and a hub then reads it as "not stated" (or worse, as a default).
 */
const HUB_READS = {
  summary: ["rating.id", "rating.finalGrade", "rating.modelGrade", "rating.confirmed", "rating.approvalStatus", "rating.requiredAuthority",
    "rating.overridden", "rating.overriddenBy", "rating.scoreBreakdown.gradeSource", "rating.pdPackCode", "rating.pdPackVersion", "rating.lgdPackCode",
    "rating.lgdPackVersion", "rating.scorecardPackCode", "rating.scorecardPackVersion", "rating.modelKey", "rating.modelVersion", "rating.calibrationSource",
    "capital.rwa", "capital.capitalRequired", "capital.capitalPackCode", "capital.capitalPackVersion",
    "pricing.raroc", "pricing.hurdleRaroc", "pricing.belowHurdle", "pricing.capitalCharge"],
  decisionRow: ["id", "status", "outcome", "requiredAuthority", "decisionMode", "committeeMode", "quorumRequired", "committeeLabel", "approvalGateStageKey",
    "routedBy", "routedExposure", "currency", "finalGrade", "decidedBy", "deciderRole", "decidedAt", "doaPackCode", "doaPackVersion", "ruleApplied",
    "createdAt", "requireCoiAttestation", "deviations", "conditions", "routingBasis.currency", "routingBasis.matrixCurrency", "routingBasis.dealCurrency",
    "routingBasis.facilityCount", "routingBasis.dealExposure", "routingBasis.dealExposureInDealCurrency", "routingBasis.note", "routingBasis.fxSnapshot",
    "routingBasis.obligorAggregate", "routingBasis.routedOn", "routingBasis.routedExposure"],
  release: ["totalNodes", "releaseRequiredNodes", "awaitingRelease", "released", "byStatus", "releasedBy", "releasedAt"],
  round: ["approvals", "quorum", "satisfied"],
  structure: ["structure.structureType", "valid"],
};
const holds = (row, p) => { let v = row; for (const k of p.split(".")) { if (!isObj(v) || !(k in v)) return false; v = v[k]; } return true; };
const FACT_KEYS = ["deal", "decision", "summary", "validity", "tasks", "envelope", "structure", "counterparty", "documents", "analysis", "proposals",
  "commentary", "pricingExceptions", "round", "scoringApproval", "cad", "release", "drawdowns", "perfection", "cpGates", "covenants", "schedules",
  "mer", "collections", "ratingReviews", "lifecycle"];

/** Compares one deal read both ways; returns the two results for the deal's own non-vacuity checks. */
function compareDeal(label, fan, cv) {
  const F = fan.facts, C = cv.facts;
  for (const k of FACT_KEYS) {
    const a = F[k] ?? { s: "skipped", why: "absent" }, b = C[k] ?? { s: "skipped", why: "absent" };
    if (a.s === "skipped" || b.s === "skipped") {
      t(`${label}: ${k} — gated off on ${a.s === "skipped" ? "the fan-out" : "the case view"} (${(a.s === "skipped" ? a : b).why}), not compared`,
        a.s !== "skipped" || b.s !== "skipped" || a.why === b.why, `${a.why} vs ${b.why}`);
      continue;
    }
    if (a.s !== b.s) { t(`${label}: ${k} — the same state on both paths`, false, `fan-out ${a.s} ${a.error ?? ""} · case view ${b.s} ${b.error ?? b.reason ?? ""}`); continue; }
    if (a.s !== "ok") { t(`${label}: ${k} — ${a.s} on both paths`, true); continue; }
    const out = [];
    let av = a.v, bv = b.v;
    if (k === "cad" && Array.isArray(av.pendingDeviations) && bv.pendingDeviations == null) {
      if (av.pendingDeviations.length !== bv.pendingDeviationCount) out.push(`pendingDeviations: ${av.pendingDeviations.length} listed vs ${bv.pendingDeviationCount} counted`);
      av = { ...av, pendingDeviations: undefined }; bv = { ...bv, pendingDeviations: undefined };
    }
    if (COUNTED.includes(k)) {
      const tally = C.counted?.[k];
      if (tally) {
        if (tally.total !== av.length) out.push(`counted total ${tally.total} vs ${av.length} row(s) on the fan-out`);
        if (k !== "drawdowns" && JSON.stringify(nonZero(tally.byStatus)) !== JSON.stringify(nonZero(statusCounts(av)))) out.push(`counted byStatus ${JSON.stringify(nonZero(tally.byStatus))} vs ${JSON.stringify(nonZero(statusCounts(av)))}`);
      }
      if (k === "drawdowns") av = av.filter((x) => bv.some((y) => y.id === x.id));
      else if (k === "mer") av = LISTED.mer(av);
      else av = []; // schedules / collections / rating reviews: counted only, no row listed
    } else if (LISTED[k]) av = LISTED[k](av);
    common(av, bv, "", new Set(gapPaths(b.notStated).map(norm)), out);
    t(`${label}: ${k} — every field both paths carry is equal`, out.length === 0, out.join("; "));
  }
  // The raw rows the hubs read.
  const raw = [["summary", fan.raw.summary, cv.raw.summary], ["decisionRow", fan.decisionRow, cv.decisionRow], ["release", fan.raw.release, cv.raw.release],
    ["structure", fan.raw.structure, cv.raw.structure], ["round", fan.raw.round, cv.raw.round]];
  for (const [k, a, b] of raw) {
    if (k === "round" && (a == null || b == null)) continue; // the fan-out reads the round only for a pending committee decision
    if (a == null || b == null) { t(`${k} row — present on both paths or neither (${label})`, a == null && b == null, `fan-out ${a == null ? "null" : "row"} · case view ${b == null ? "null" : "row"}`); continue; }
    const out = [];
    common(a, b, "", new Set(), out);
    t(`${label}: raw ${k} row — every field both paths carry is equal`, out.length === 0, out.join("; "));
    const missing = (HUB_READS[k] ?? []).filter((p) => holds(a, p) && !holds(b, p));
    t(`${label}: raw ${k} row — every field a hub reads that the fan-out's row holds, the case view's row holds too`, missing.length === 0, missing.join(", "));
  }
  // What the rules derive from them.
  const sf = fan.state, sc = R.deriveCase(C);
  t(`${label}: the rules derive the same stage statuses and pill on both paths`,
    JSON.stringify(sf.stages.map((x) => `${x.key}:${x.status}`)) === JSON.stringify(sc.stages.map((x) => `${x.key}:${x.status}`)) && sf.pill.state === sc.pill.state,
    `${sf.stages.map((x) => `${x.key}:${x.status}`)} ${sf.pill.state} vs ${sc.stages.map((x) => `${x.key}:${x.status}`)} ${sc.pill.state}`);
  // nextSteps answers the next action plus at most three more. Where the fan-out LISTS rows the view COUNTS (one step
  // per breached schedule / open collections case there, one counted step here), the three slots fill differently,
  // so the full set of kinds is compared only when neither path reached that cap; the next action always is.
  const nf = R.nextSteps(F, sf), nc = R.nextSteps(C, sc);
  const kf = [...new Set(nf.map((x) => x.key))].sort(), kc = [...new Set(nc.map((x) => x.key))].sort();
  if (process.env.EQ_DEBUG) console.log(`    [debug] steps fan-out ${JSON.stringify(nf.map((x) => [x.key, x.headline]))}\n    [debug] steps view ${JSON.stringify(nc.map((x) => [x.key, x.headline]))}`);
  t(`${label}: the rules propose the same next action on both paths (${nf[0]?.key})`, nf[0]?.key === nc[0]?.key, `${nf[0]?.key} vs ${nc[0]?.key}`);
  if (nf.length < 4 && nc.length < 4) t(`${label}: …and the same next-step kinds`, JSON.stringify(kf) === JSON.stringify(kc), `${kf} vs ${kc}`);
  return { F, C };
}

const DEPS_RELEASE = { releasePosture: (rs) => H.releasePosture(rs), releaseMeaning: (rs) => H.releaseMeaning(rs) };
async function both(ref, source, view, dealRow, cpRow) {
  const fan = await fanOut(ref, source, dealRow, cpRow);
  const problem = CVF.caseViewProblem(view, ref);
  if (problem) throw new Error(`the case view of ${ref} is not usable: ${problem}`);
  return { fan, cv: CVF.factsFromCaseView(ref, view, DEPS_RELEASE) };
}

/* ================================================================== fixtures: three deals' raw endpoint rows */

const T0 = "2026-11-01T09:00:00Z", T_DEC = "2026-11-05T12:00:00Z", T_BEFORE = "2026-11-03T09:00:00Z", T_AFTER = "2026-11-08T09:00:00Z";
const app = (ref, status, o = {}) => ({ id: 1, reference: ref, counterpartyId: 1, counterpartyRef: `CP-${ref}`, counterpartyName: `${ref} Ltd`, jurisdiction: "IN-RBI",
  segment: "MID_CORPORATE", sector: "MANUFACTURING", facilityType: "TERM_LOAN", requestedAmount: 8e8, currency: "INR", tenorMonths: 60, purpose: "Capex",
  status, spreadConfirmed: true, createdAt: T0, updatedAt: T0, ...o });
const cparty = (ref) => ({ id: 1, reference: `CP-${ref}`, legalName: `${ref} Ltd`, kycStatus: "VERIFIED", cddTier: "STANDARD", customerRiskCategory: "LOW",
  groupId: 12, verifiedAt: T0, verifiedBy: "kyc.officer", lifecycleStatus: "ACTIVE", reKycDueDate: "2027-11-01" });
const fac = (ref, i, type, amount, currency) => ({ id: 100 + i, reference: `FAC-${ref}-${i}`, ordinal: i, primary: i === 0, facilityType: type, amount, currency,
  tenorMonths: 60, sublimits: [], interchangeabilityGroups: [] });
const ratingRow = (o = {}) => ({ id: 31, applicationReference: "x", finalGrade: "A", modelGrade: "A", pd: 0.012, lgd: 0.4, overridden: false, overriddenBy: null,
  escalated: false, confirmed: true, confirmedBy: "credit.officer", confirmedAt: T0, approvalRequired: false, requiredAuthority: null, approvalStatus: null,
  createdAt: T0, pdPackId: 7, pdPackCode: "rbi_pd_map", pdPackVersion: 2, lgdPackCode: "rbi_lgd", lgdPackVersion: 1, scorecardPackCode: "rbi_scorecard",
  scorecardPackVersion: 3, modelKey: "corporate", modelVersion: 1, calibrationSource: "HAND_AUTHORED", calibrationRef: null, pinBasis: "pinned at rating",
  scoreBreakdown: { factors: [{ key: "DSCR", score: 7 }], totalScore: 71, gradeSource: "MODEL_OF_RECORD", pdSource: "PACK" }, ...o });
const capitalRow = (o = {}) => ({ id: 41, applicationReference: "x", jurisdiction: "IN-RBI", exposureClass: "CORPORATE", ead: 9.5e8, baseRiskWeight: 1.0,
  appliedRiskWeight: 1.0, dueDiligenceUpliftApplied: false, collateralHaircut: 0.4, securedPortion: 3.6e8, unsecuredPortion: 5.9e8, rwa: 6.2e8,
  capitalRequired: 5.58e7, capitalRatio: 0.09, capitalPackCode: "rbi_sa_directions_2026", capitalPackVersion: 1, ecraPackCode: "rbi_ecra_2026",
  ecraPackVersion: 1, trace: { step: "rw" }, createdAt: T0, ...o });
const pricingRow = (o = {}) => ({ id: 51, applicationReference: "x", ead: 9.5e8, expectedLoss: 4.5e6, capitalCharge: 6.7e6, costOfFundsAmount: 5e7,
  opexAmount: 1e7, recommendedRate: 0.105, raroc: 0.19, hurdleRaroc: 0.15, belowHurdle: false, breakdown: { a: 1 }, detail: { b: 2 }, createdAt: T0, ...o });
const validityRow = (o = {}) => ({ configured: true, ratingId: 31, confirmed: true, grade: "A", dueDate: "2027-11-01", daysToExpiry: 340, expired: false,
  rung: null, reviewItemId: null, reviewStatus: null, policyKey: "RATING_VALIDITY_POLICY", policyVersion: 1, note: null, ...o });
const lines = (src, n = 4) => Array.from({ length: n }, (_, i) => ({ id: i, taxonomyKey: `K${i}`, value: 1000 + i, sourceDocument: src, sourcePage: "P1" }));
const obligorAggregate = (ref, other) => ({ counterpartyRef: `CP-${ref}`, currency: "INR", rule: "other live decisions of the obligor",
  members: other ? [{ applicationRef: "HLX-SIBLING", status: "DECIDED", outcome: "APPROVE", exposure: other }] : [], notCounted: [], notCountedTotal: 0, otherLiveExposure: other });
const decisionRow = (ref, o = {}) => ({ id: 7, applicationReference: ref, counterpartyName: `${ref} Ltd`, amount: 8e8, currency: "INR", segment: "MID_CORPORATE",
  finalGrade: "A", raroc: 0.19, belowHurdle: false, ratingEscalated: false, requiredAuthority: "CREDIT_OFFICER", deviations: [], status: "DECIDED",
  committeeMode: false, quorumRequired: 1, routedBy: "credit.ops", approvalGateStageKey: null, decidingEntryStamp: null, committeeLabel: null,
  committeeComposition: null, requireCoiAttestation: false, routedExposure: 9.5e8, doaPackCode: "rbi_doa_matrix", doaPackVersion: 1,
  ruleApplied: "amount <= 1000000000 -> CREDIT_OFFICER", decisionMode: "SINGLE_SIGNATORY", outcome: "APPROVE", decidedBy: "credit.officer",
  deciderRole: "CREDIT_OFFICER", decidedAt: T_DEC, rationale: "fixture", conditions: [], dissent: null, createdAt: T0, ...o });

const S_REF = "HLX-EQ-SANC";
const SANC = {
  application: app(S_REF, "APPROVED"),
  locks: { applicationRef: S_REF, structureLocked: true, financialsLocked: true, basis: "STATUS_AND_DECISION",
    reasons: [`Deal ${S_REF} is APPROVED — the facility / collateral / sublimit structure is frozen after the structuring phase`,
      `FINANCIALS_LOCKED: deal ${S_REF} is APPROVED — financials are locked past PRICING.`,
      `STRUCTURE_LOCKED: deal ${S_REF} has credit decision #7 (DECIDED APPROVE) — the structure is locked once a deal is routed for approval.`,
      `FINANCIALS_LOCKED: deal ${S_REF} has credit decision #7 (DECIDED APPROVE) — financials are locked once a deal is routed for approval.`] },
  counterparty: cparty(S_REF),
  envelope: { applicationReference: S_REF, totalProposedAmount: 9.5e8, totalProposedBasis: "FX_CONVERTED", totalProposedReason: null, currency: "INR",
    proposedByCurrency: { INR: 8e8, USD: 1.8e6 }, totalProposedFxRates: { USD: 83.3 }, tenorMonths: 60,
    facilities: [fac(S_REF, 0, "TERM_LOAN", 8e8, "INR"), fac(S_REF, 1, "WORKING_CAPITAL", 1.8e6, "USD")] },
  summary: { applicationReference: S_REF, rating: ratingRow(), capital: capitalRow(), pricing: pricingRow() },
  validity: validityRow(),
  scoringApproval: { finalGrade: "A", approvalRequired: false, requiredAuthority: null, approvalStatus: null, confirmed: true },
  decision: decisionRow(S_REF, {
    deviations: ["Tenor beyond policy (60m > 48m)"], requireCoiAttestation: true,
    conditions: ["Maintain DSCR >= 1.25x", "Charge over plant & machinery", "Quarterly stock statements"],
    routingBasis: { currency: "INR", matrixCurrency: "INR", matrixCurrencySource: "JURISDICTION_DEFAULT", dealCurrency: "INR", requestedAmount: 8e8,
      facilityCount: 2, basis: "SUM_OF_MAIN_LINE_FACILITIES", fxSource: "limit-service EOD FX",
      fxSnapshot: { source: "limit-service EOD FX", snapshotVersion: 4, base: "USD", asOf: T0, legs: { USD: { rate: 1.0, method: "SEED", version: 1 }, INR: { rate: 83.3, method: "SEED", version: 1 } } },
      note: "Sum of the main-line proposed facilities at their current amounts, converted into INR (the DoA matrix's currency).",
      facilities: [{ reference: `FAC-${S_REF}-0`, amount: 8e8, currency: "INR", fxRate: 1.0, convertedAmount: 8e8, counted: true },
        { reference: `FAC-${S_REF}-1`, amount: 1.8e6, currency: "USD", fxRate: 83.3, convertedAmount: 1.4994e8, counted: true }],
      dealExposure: 9.4994e8, dealExposureInDealCurrency: 9.4994e8, obligorAggregate: obligorAggregate(S_REF, 2.5e8),
      routedOn: "OBLIGOR_AGGREGATE", routedExposure: 1.19994e9 },
  }),
  tasks: [
    { taskRef: "T-S-2", subjectType: "MerItem", subjectRef: S_REF, taskType: "MER_FOLLOW_UP", queueKey: "mer.queue", assignee: "rm.user", status: "ASSIGNED",
      priority: 2, dueAt: "2026-11-30T00:00:00Z", slaHours: 48, slaBreached: false, reworkCycle: 0, createdBy: "system", createdAt: T_AFTER, payload: { authority: "RM" } },
    { taskRef: "T-S-1", subjectType: "CreditDecision", subjectRef: S_REF, taskType: "CREDIT_DECISION_APPROVAL", queueKey: "approval.queue", assignee: null,
      status: "COMPLETED", priority: 1, dueAt: null, slaHours: 24, slaBreached: false, reworkCycle: 0, createdBy: "credit.ops", createdAt: T0, payload: { requiredAuthority: "CREDIT_OFFICER" } },
  ],
  documents: [{ id: 1, verified: true, needsReview: false, classifiedType: "FINANCIAL_STATEMENT" }, { id: 2, verified: false, needsReview: true, classifiedType: "KYC" }],
  analysis: { applicationReference: S_REF, spreadConfirmed: true, periods: [{ label: "FY2024", lines: lines("fs_2024.pdf") }, { label: "FY2023", lines: lines("fs_2023.pdf") }] },
  proposalVersions: [{ id: 1, version: 1, format: "CAM", llmDrafted: false, generatedBy: "rm.user", generatedAt: T0 }, { id: 2, version: 2, format: "CAM", llmDrafted: true, generatedBy: "rm.user", generatedAt: T_BEFORE }],
  commentary: [{ id: 1, status: "CONFIRMED" }, { id: 2, status: "DRAFT" }],
  pricingExceptions: [{ id: 61, status: "APPROVED", requiredAuthority: "CREDIT_OFFICER", requiredLevels: 1, proposedBy: "rm.user", approverL1: "credit.officer", createdAt: T0 },
    { id: 62, status: "PENDING_L2", requiredAuthority: "CRO", requiredLevels: 2, proposedBy: "rm.user", approverL1: "credit.officer", createdAt: T_AFTER }],
  cadInbox: [{ id: 69, applicationRef: "HLX-OTHER", status: "CHECKLIST", cpType: "NEW", checklistKey: "k", createdBy: "cad.maker", createdAt: T0, updatedAt: T0 },
    { id: 70, applicationRef: S_REF, status: "LIMIT_RELEASED", cpType: "NEW", checklistKey: "TERM_LOAN|PROPERTY", createdBy: "cad.maker", createdAt: T_AFTER, updatedAt: T_AFTER }],
  cadView: { 70: { cadCase: { id: 70, applicationRef: S_REF, status: "LIMIT_RELEASED", checklistKey: "TERM_LOAN|PROPERTY", createdBy: "cad.maker", createdAt: T_AFTER, updatedAt: T_AFTER },
    items: [{ id: 1, mandatory: true, status: "COMPLIED" }, { id: 2, mandatory: true, status: "WAIVED" }, { id: 3, mandatory: false, status: "PENDING" }],
    deviations: [{ id: 5, status: "APPROVED" }, { id: 6, status: "PENDING_L1" }] } },
  releaseStatus: { applicationRef: S_REF, totalNodes: 3, releaseRequiredNodes: 3, awaitingRelease: 0, released: true, byStatus: { ACTIVE: 3 }, releasedBy: ["cad.checker"], releasedAt: T_AFTER },
  drawdowns: [
    { id: 82, facilityRef: `FAC-${S_REF}-0`, drawdownNo: 2, status: "DRAFT", amount: 1e8, currency: "INR", requestedBy: "credit.ops", requestedAt: T_AFTER, releasedAt: null, authorizedBy: null, milestoneSequence: null },
    { id: 81, facilityRef: `FAC-${S_REF}-0`, drawdownNo: 1, status: "RELEASED", amount: 2e8, currency: "INR", requestedBy: "credit.ops", requestedAt: T_AFTER, releasedAt: T_AFTER, authorizedBy: "credit.officer", milestoneSequence: null },
  ],
  perfection: [{ id: 1, status: "OPEN" }, { id: 2, status: "PERFECTED" }],
  gate: {
    [`FAC-${S_REF}-0`]: { facilityRef: `FAC-${S_REF}-0`, canDrawdown: false, mandatoryOpen: 3, mandatoryTotal: 5, blockers: [
      { code: "CP_OPEN", title: "Board resolution", description: "Mandatory condition precedent not yet satisfied." },
      { code: "CP_OPEN", title: "Insurance assignment", description: "Mandatory condition precedent not yet satisfied." },
      { code: "CP_OVERDUE", title: "Valuation report", description: "Past its due date." },
      { code: "CP_OPEN", title: "Fourth blocker", description: "Listed by the gate; the navigator shows the first three." }] },
    [`FAC-${S_REF}-1`]: { facilityRef: `FAC-${S_REF}-1`, canDrawdown: true, mandatoryOpen: 0, mandatoryTotal: 2, blockers: [] },
  },
  covenants: [{ id: 91, active: true, createdAt: T_BEFORE, updatedAt: null }, { id: 92, active: true, createdAt: T_AFTER, updatedAt: null },
    { id: 93, active: false, createdAt: T_BEFORE, updatedAt: T_AFTER }],
  schedules: [{ id: 1, status: "COMPLIANT", currentDueDate: "2026-12-31" }, { id: 2, status: "BREACHED", currentDueDate: "2026-09-30" }],
  mer: [{ id: 11, itemType: "DEFERRED_DOC", category: "SECURITY", description: "Title deed", criticality: "HIGH", owner: "rm.user", dueDate: "2026-12-15", status: "OPEN" },
    { id: 12, itemType: "DEFERRED_DOC", category: "LEGAL", description: "Board resolution", criticality: "LOW", owner: "rm.user", dueDate: "2026-11-15", status: "CLEARED" }],
  merSummary: { total: 2, byStatus: { OPEN: 1, CLEARED: 1, OVERDUE: 0 }, overdue: 0, dueSoon: 1 },
  collections: [{ id: 1, status: "OPEN", assignedTo: "collections.ops" }],
  ratingReviews: [{ id: 1, status: "DUE", dueDate: "2027-10-01" }],
};

const P_REF = "HLX-EQ-PEND";
const PEND = {
  application: app(P_REF, "PENDING_APPROVAL"),
  locks: { applicationRef: P_REF, structureLocked: true, financialsLocked: true, basis: "STATUS_AND_DECISION",
    reasons: [`Deal ${P_REF} is PENDING_APPROVAL — the facility / collateral / sublimit structure is frozen after the structuring phase`,
      `FINANCIALS_LOCKED: deal ${P_REF} is PENDING_APPROVAL — financials are locked past PRICING.`,
      `STRUCTURE_LOCKED: deal ${P_REF} has credit decision #8 (PENDING_APPROVAL) — the structure is locked once a deal is routed for approval.`,
      `FINANCIALS_LOCKED: deal ${P_REF} has credit decision #8 (PENDING_APPROVAL) — financials are locked once a deal is routed for approval.`] },
  counterparty: cparty(P_REF),
  envelope: { applicationReference: P_REF, totalProposedAmount: 8e8, totalProposedBasis: "SINGLE_CURRENCY", totalProposedReason: null, currency: "INR",
    proposedByCurrency: { INR: 8e8 }, tenorMonths: 60, facilities: [fac(P_REF, 0, "TERM_LOAN", 8e8, "INR")] },
  summary: { applicationReference: P_REF, rating: ratingRow({ id: 32, finalGrade: "BBB", confirmed: false, overridden: true, overriddenBy: "credit.officer",
    approvalRequired: true, approvalStatus: "PENDING_APPROVAL", requiredAuthority: "CRO", confirmedBy: null, confirmedAt: null }), capital: null, pricing: null },
  validity: validityRow({ ratingId: 32, confirmed: false, configured: true, dueDate: null }),
  scoringApproval: { finalGrade: "BBB", approvalRequired: true, requiredAuthority: "CRO", approvalStatus: "PENDING_APPROVAL", confirmed: false },
  decision: decisionRow(P_REF, { id: 8, status: "PENDING_APPROVAL", outcome: null, decidedBy: null, deciderRole: null, decidedAt: null, conditions: null,
    requiredAuthority: "CREDIT_COMMITTEE", committeeMode: true, quorumRequired: 2, approvalGateStageKey: "APPROVAL", decisionMode: "COMMITTEE",
    committeeLabel: "Head-Office Credit Approval Committee", requireCoiAttestation: false, deviations: [],
    routingBasis: { currency: "INR", matrixCurrency: "INR", matrixCurrencySource: "JURISDICTION_DEFAULT", dealCurrency: "INR", requestedAmount: 8e8, facilityCount: 1,
      basis: "SUM_OF_MAIN_LINE_FACILITIES", fxSource: null, note: "Sum of the main-line proposed facilities at their current amounts, converted into INR.",
      facilities: [{ reference: `FAC-${P_REF}-0`, amount: 8e8, currency: "INR", fxRate: 1.0, convertedAmount: 8e8, counted: true }],
      dealExposure: 8e8, dealExposureInDealCurrency: 8e8, obligorAggregate: obligorAggregate(P_REF, 0), routedOn: "DEAL_TOTAL", routedExposure: 8e8 } }),
  approvalGate: { APPROVAL: { stageKey: "APPROVAL", stageStatus: "ACTIVE", armed: true, quorum: 2, approvals: 1, dissents: 0, satisfied: false, excludedActor: "credit.ops",
    slaDueAt: "2026-11-25T00:00:00Z", slaBreached: false, blockedReason: null,
    recordedApprovals: [{ approver: "cro", approverRole: "CRO", outcome: "APPROVE", approving: true, castAt: T_AFTER, conditions: [], rationale: "ok" }] } },
  tasks: [
    { taskRef: "T-P-1", subjectType: "Rating", subjectRef: P_REF, taskType: "RATING_APPROVAL", queueKey: "rating.queue", assignee: null, status: "OPEN", priority: 1,
      dueAt: null, slaHours: 24, slaBreached: false, reworkCycle: 0, createdBy: "analyst.user", createdAt: T0, payload: {} },
    { taskRef: "T-P-2", subjectType: "CreditDecision", subjectRef: P_REF, taskType: "CREDIT_DECISION_APPROVAL", queueKey: "approval.queue", assignee: null, status: "OPEN",
      priority: 1, dueAt: "2026-11-25T00:00:00Z", slaHours: 24, slaBreached: false, reworkCycle: 0, createdBy: "credit.ops", createdAt: T0, payload: { requiredAuthority: "CREDIT_COMMITTEE" } },
  ],
  structure: { structure: { structureType: "SYNDICATION", islamic: false, leadArranger: "Bank" }, valid: true, findings: [], participants: [{ name: "A" }, { name: "B" }] },
  documents: [{ id: 1, verified: true, needsReview: false, classifiedType: "FINANCIAL_STATEMENT" }],
  analysis: { applicationReference: P_REF, spreadConfirmed: true, periods: [{ label: "FY2024", lines: lines("fs.pdf") }] },
  proposalVersions: [{ id: 3, version: 1, format: "CAM", llmDrafted: false, generatedBy: "rm.user", generatedAt: T0 }],
  commentary: [],
  pricingExceptions: [{ id: 63, status: "PENDING_L1", requiredAuthority: "CREDIT_OFFICER", requiredLevels: 1, proposedBy: "rm.user", approverL1: null, createdAt: T0 }],
  cadInbox: [], releaseStatus: { applicationRef: P_REF, totalNodes: 0, releaseRequiredNodes: 0, awaitingRelease: 0, released: false, byStatus: {}, releasedBy: [], releasedAt: null },
  drawdowns: [], perfection: [], covenants: [], schedules: [], mer: [], merSummary: { total: 0, byStatus: {}, overdue: 0, dueSoon: 0 }, collections: [], ratingReviews: [],
  gate: { [`FAC-${P_REF}-0`]: { facilityRef: `FAC-${P_REF}-0`, canDrawdown: false, mandatoryOpen: 0, mandatoryTotal: 0,
    blockers: [{ code: "CP_REGISTER_NOT_SEEDED", title: "Condition-precedent register not seeded", description: "No conditions precedent exist for this facility." }] } },
};

const U_REF = "HLX-EQ-UNROUTED";
const UNROUTED = {
  application: app(U_REF, "PRICING"),
  locks: { applicationRef: U_REF, structureLocked: false, financialsLocked: false, basis: "OPEN", reasons: [] },
  counterparty: cparty(U_REF),
  envelope: { applicationReference: U_REF, totalProposedAmount: 6e8, totalProposedBasis: "SINGLE_CURRENCY", totalProposedReason: null, currency: "INR",
    proposedByCurrency: { INR: 6e8 }, tenorMonths: 36, facilities: [fac(U_REF, 0, "TERM_LOAN", 6e8, "INR")] },
  // Rated and confirmed, capital PROJECTED, not priced yet: the next action is "price" — the case view must state the capital it projects.
  summary: { applicationReference: U_REF, rating: ratingRow({ id: 33 }), capital: capitalRow({ id: 43, rwa: 4.1e8, capitalRequired: 3.69e7 }), pricing: null },
  validity: validityRow({ ratingId: 33 }),
  scoringApproval: { finalGrade: "A", approvalRequired: false, requiredAuthority: null, approvalStatus: null, confirmed: true },
  tasks: [], documents: [{ id: 1, verified: true, needsReview: false, classifiedType: "FINANCIAL_STATEMENT" }],
  analysis: { applicationReference: U_REF, spreadConfirmed: true, periods: [{ label: "FY2024", lines: lines("fs_2024.pdf", 3) }, { label: "FY2023", lines: lines("fs_2023.pdf", 2) }] },
  proposalVersions: [], commentary: [], pricingExceptions: [], cadInbox: [],
  releaseStatus: { applicationRef: U_REF, totalNodes: 0, releaseRequiredNodes: 0, awaitingRelease: 0, released: false, byStatus: {}, releasedBy: [], releasedAt: null },
  drawdowns: [], perfection: [], covenants: [], schedules: [], mer: [], merSummary: { total: 0, byStatus: {}, overdue: 0, dueSoon: 0 }, collections: [], ratingReviews: [],
  gate: { [`FAC-${U_REF}-0`]: { facilityRef: `FAC-${U_REF}-0`, canDrawdown: false, mandatoryOpen: 0, mandatoryTotal: 0,
    blockers: [{ code: "CP_REGISTER_NOT_SEEDED", title: "Condition-precedent register not seeded", description: "No conditions precedent exist for this facility." }] } },
};

const I_REF = "HLX-EQ-INTAKE";
/** Intake: an unconfirmed spread holding SIMULATED lines, never rated — every risk read answers nulls. */
const INTAKE = {
  ...UNROUTED,
  application: app(I_REF, "SPREADING", { spreadConfirmed: false }),
  locks: { applicationRef: I_REF, structureLocked: false, financialsLocked: false, basis: "OPEN", reasons: [] },
  counterparty: cparty(I_REF),
  envelope: { ...UNROUTED.envelope, applicationReference: I_REF, facilities: [fac(I_REF, 0, "TERM_LOAN", 6e8, "INR")] },
  summary: { applicationReference: I_REF, rating: null, capital: null, pricing: null },
  validity: validityRow({ ratingId: null, confirmed: false, configured: false, grade: null, dueDate: null, daysToExpiry: null }),
  scoringApproval: undefined,
  documents: [],
  analysis: { applicationReference: I_REF, spreadConfirmed: false, periods: [{ label: "FY2024", lines: lines("SIMULATED", 3) }, { label: "FY2023", lines: lines("fs.pdf", 2) }] },
  gate: { [`FAC-${I_REF}-0`]: UNROUTED.gate[`FAC-${U_REF}-0`] },
};

/** The sanctioned deal one step on: its latest drawdown AUTHORISED (a PF tranche) — the release step excludes the authoriser. */
const AUTHD = {
  ...SANC,
  drawdowns: [
    { id: 83, facilityRef: `FAC-${S_REF}-1`, drawdownNo: 3, status: "AUTHORIZED", amount: 5e5, currency: "USD", requestedBy: "credit.ops", requestedAt: T_AFTER,
      releasedAt: null, authorizedBy: "credit.officer", authorizedAt: T_AFTER, milestoneSequence: 2 },
    ...SANC.drawdowns.slice(1),
  ],
};

/**
 * #301 (CR-01 vs the decision of record): route → APPROVE (#7) → re-route → REFER (#9). The latest row is the REFER, the
 * stored status APPROVED, and origination's lifecycle verdict states the APPROVE of record (DERIVED, inSync). Both paths
 * read the verdict (gated on CR-01's question) and the rules quote the sanction of record. Covenants are left empty: the
 * per-endpoint path compares "added after sanction" against the LATEST row only, which this check does not cover.
 */
const LIFE = (o = {}) => ({ applicationRef: S_REF, status: "APPROVED", statusBasis: "LIFECYCLE", statusDecisionId: 7, statusChangedAt: T_DEC,
  statusAttributedTo: "credit.officer", derivedStatus: "APPROVED", derivedBasisDecisionId: 7, expectedEvent: "DECIDED", derivation: "DERIVED",
  derivationReason: null, inSync: true, rule: "The application status of record is derived from decision-service's whole decision history", ...o });
const REFER_ON_TOP = decisionRow(S_REF, { id: 9, outcome: "REFER", decidedAt: T_AFTER, createdAt: T_BEFORE, routingBasis: SANC.decision.routingBasis });
const LATER = { ...SANC, decision: REFER_ON_TOP, history: [REFER_ON_TOP, SANC.decision], lifecycle: LIFE(), covenants: [] };
/** The same history, but origination reads the stored status out of sync: CR-01 stays on both paths. */
const LATER_DRIFT = { ...LATER, lifecycle: LIFE({ inSync: false }) };

/* ================================================================== the run */

const live = Math.max(process.argv.indexOf("--live"), process.argv.indexOf("--snapshot"));
const snapshot = process.argv.includes("--snapshot");
if (snapshot) {
  // A live deal's rows (read-only GETs), mapped both ways with the view built by the port above — for a stack whose
  // decision-service does not answer the case view yet; --live compares against the server's own view.
  const refs = process.argv.slice(live + 1).filter((x) => !x.startsWith("--"));
  if (!refs.length) { console.log("usage: --snapshot REF [REF…]"); process.exit(1); }
  for (const ref of refs) {
    console.log(`\n== snapshot ${ref} (${GW}; the case view built by the port from the same rows) ==`);
    const rows = await snapshotRows(ref);
    if (!rows.application) { t(`${ref}: the application is readable`, false, "origination answered 404"); continue; }
    const { fan, cv } = await both(ref, fixtureSource(rows), caseViewOf(ref, rows), rows.application, rows.counterparty);
    compareDeal(ref, fan, cv);
  }
} else if (live >= 0) {
  const refs = process.argv.slice(live + 1).filter((x) => !x.startsWith("--"));
  if (!refs.length) { console.log("usage: --live REF [REF…]"); process.exit(1); }
  for (const ref of refs) {
    console.log(`\n== live ${ref} (${GW}) ==`);
    const v = await getJson(`/decision/api/case/${e(ref)}`);
    if (v.status !== 200) { t(`${ref}: GET /decision/api/case/{ref} answers 200 (a decision-service with the case view)`, false, `${v.status} ${String(v.body).slice(0, 300)}`); continue; }
    const appRow = await getJson(`/origination/api/applications/${e(ref)}`);
    const cpRow = appRow.status === 200 && appRow.body?.counterpartyRef ? await getJson(`/counterparty/api/counterparties/by-reference/${e(appRow.body.counterpartyRef)}`) : null;
    const { fan, cv } = await both(ref, liveSource(ref), v.body, appRow.status === 200 ? appRow.body : null, cpRow?.status === 200 ? cpRow.body : null);
    compareDeal(ref, fan, cv);
  }
} else {
  const deals = [["SANC", S_REF, SANC, "sanctioned, released, drawn (single signatory; conditions, deviations, COI; FX; capital; CP blockers)"],
    ["AUTHD", S_REF, AUTHD, "the same deal, its latest drawdown authorised (a PF tranche)"],
    ["PEND", P_REF, PEND, "routed to a committee, pending (rating pending approval; no capital; syndicated)"],
    ["UNROUTED", U_REF, UNROUTED, "not routed (rating confirmed, capital projected, not priced)"],
    ["LATER", S_REF, LATER, "#301: a REFER on top of the APPROVE of record (route → APPROVE → re-route → REFER); the lifecycle verdict states #7"],
    ["LATER_DRIFT", S_REF, LATER_DRIFT, "#301: the same history, the lifecycle verdict inSync false (CR-01 stays)"],
    ["INTAKE", I_REF, INTAKE, "intake (a SIMULATED spread, unconfirmed; never rated)"]];
  const results = {};
  for (const [key, ref, rows, what] of deals) {
    console.log(`\n== ${key} ${ref}: ${what} ==`);
    const { fan, cv } = await both(ref, fixtureSource(rows), caseViewOf(ref, rows), rows.application, rows.counterparty);
    results[key] = { ...compareDeal(key === "AUTHD" ? `${ref} (authorised)` : key.startsWith("LATER") ? `${ref} (${key})` : ref, fan, cv), fan, cv };
  }

  console.log("\n== #301: the sanction of record from origination's lifecycle verdict, the same on both paths (non-vacuity) ==");
  {
    const L = results.LATER, D = results.LATER_DRIFT;
    const sF = L.fan.state, sC = R.deriveCase(L.C);
    t("#301 LATER: both paths READ the lifecycle verdict (ok, derivedBasisDecisionId 7, inSync true) — the fan-out's GET /lifecycle and the view's section",
      L.F.lifecycle?.s === "ok" && L.C.lifecycle?.s === "ok" && L.F.lifecycle.v.derivedBasisDecisionId === 7 && L.C.lifecycle.v.inSync === true,
      JSON.stringify({ fan: L.F.lifecycle, cv: L.C.lifecycle }));
    t("#301 LATER: no CR-01 on either path; review DONE quoting decision #7 and the later round #9; pill REFERRED_BACK naming sanction #7",
      !sF.contradiction && !sC.contradiction && sF.stages.find((x) => x.key === "review").status === "DONE"
      && /credit decision #7/.test(sC.stages.find((x) => x.key === "review").detail) && /decision #9/.test(sF.stages.find((x) => x.key === "review").detail)
      && sF.pill.label === sC.pill.label && /sanction #7 stands/.test(sC.pill.label),
      JSON.stringify({ fan: [sF.contradiction, sF.pill], cv: [sC.contradiction, sC.pill] }));
    // #101 (verifier): the release hub's "Sanctioned" line reads the standing sanction on both paths — MET quoting #7 and
    // the later round #9 — never the later round's REFER as BLOCKED under a frame that says the sanction stands.
    const ssl = typeof R.standingSanctionLine === "function" ? R.standingSanctionLine : () => null;
    const lF = ssl(sF.standing, L.F.decision?.s === "ok" ? L.F.decision.v : null), lC = ssl(sC.standing, L.C.decision?.s === "ok" ? L.C.decision.v : null);
    t("#101 LATER: the Sanctioned line is MET on BOTH paths, the same text, quoting sanction #7, the later round #9 and NO_APPROVED_DECISION",
      lF?.state === "MET" && lC?.state === "MET" && lF.text === lC.text && lF.chipLabel === lC.chipLabel && /#7/.test(lC.chipLabel)
      && /credit decision #7/.test(lC.text) && /decision #9/.test(lC.text) && /NO_APPROVED_DECISION/.test(lC.text),
      JSON.stringify({ fan: lF, cv: lC }));
    const sDF = D.fan.state, sDC = R.deriveCase(D.C);
    t("#301 LATER_DRIFT: inSync false → CR-01 on BOTH paths, review NOT_STATED, the same reason",
      !!sDF.contradiction && sDF.contradiction === sDC.contradiction && /out of sync/.test(sDC.contradiction)
      && sDF.stages.find((x) => x.key === "review").status === "NOT_STATED", JSON.stringify([sDF.contradiction, sDC.contradiction]));
    t("#301 SANC (an APPROVE latest row): neither path reads the verdict — skipped NOT_CONTESTED on both",
      results.SANC.F.lifecycle?.s === "skipped" && results.SANC.C.lifecycle?.s === "skipped" && results.SANC.C.lifecycle.why === "NOT_CONTESTED",
      JSON.stringify({ fan: results.SANC.F.lifecycle, cv: results.SANC.C.lifecycle }));
  }

  console.log("\n== the facts the case view used to read NOT STATED: stated now, and equal on both paths (non-vacuity) ==");
  const s = results.SANC, p = results.PEND, u = results.UNROUTED, a = results.AUTHD;
  const capF = s.F.summary.v?.capital, capC = s.C.summary.v?.capital;
  t("capital: the risk summary's capital row reaches summary.capital on BOTH paths (RWA 6.2e8, capital required 5.58e7) — no capitalNotStated",
    capF?.rwa === 6.2e8 && capC?.rwa === 6.2e8 && capC?.capitalRequired === 5.58e7 && capF?.capitalRequired === 5.58e7 && !s.C.summary.v?.capitalNotStated,
    JSON.stringify({ capF, capC, ns: s.C.summary.v?.capitalNotStated }));
  t("capital: the Evidence hub's raw rows agree — capital pack, capital ratio, exposure class; the pricing row's capital charge; the rating's PD-map pin at the rating's top level",
    s.cv.raw.summary?.capital?.capitalPackCode === "rbi_sa_directions_2026" && s.fan.raw.summary?.capital?.capitalPackCode === "rbi_sa_directions_2026"
    && s.cv.raw.summary.capital.capitalRatio === 0.09 && s.cv.raw.summary.capital.exposureClass === "CORPORATE"
    && s.cv.raw.summary.pricing?.capitalCharge === 6.7e6 && s.cv.raw.summary.rating?.pdPackCode === "rbi_pd_map" && s.fan.raw.summary.rating?.pdPackCode === "rbi_pd_map",
    JSON.stringify(s.cv.raw.summary));
  t("rating row: the Evidence hub's grade label reads 'model of record' on both paths (the score breakdown's gradeSource), not a defaulted 'scorecard'",
    H.modelResultLabel(s.cv.raw.summary?.rating) === "Model result (model of record)" && H.modelResultLabel(s.fan.raw.summary?.rating) === "Model result (model of record)",
    JSON.stringify({ cv: s.cv.raw.summary?.rating?.scoreBreakdown, fan: s.fan.raw.summary?.rating?.scoreBreakdown?.gradeSource }));
  t("rating row: an overridden rating names who overrode it on both paths (credit.officer)",
    p.cv.raw.summary?.rating?.overriddenBy === "credit.officer" && p.fan.raw.summary?.rating?.overriddenBy === "credit.officer",
    JSON.stringify({ cv: p.cv.raw.summary?.rating?.overriddenBy, fan: p.fan.raw.summary?.rating?.overriddenBy }));
  t("capital: a deal never projected reads 'not projected' on both paths (capital null, no capitalNotStated) — never NOT STATED, never a 0 RWA",
    p.F.summary.v?.capital === null && p.C.summary.v?.capital === null && !p.C.summary.v?.capitalNotStated, JSON.stringify(p.C.summary));
  const stepsU = (x) => R.nextSteps(x, R.deriveCase(x)).map((y) => y.key);
  t("'Project capital': a confirmed deal with capital projected and no pricing proposes PRICE on both paths, not a capital step that says the projection is not stated",
    stepsU(u.F).includes("price") && stepsU(u.C).includes("price") && !stepsU(u.C).includes("capital") && !stepsU(u.F).includes("capital"),
    `${stepsU(u.F)} vs ${stepsU(u.C)}`);
  t("decision: conditions (3), deviations (1) and the COI flag (true) are the decision row's on both paths — no NOT_CARRIED gap",
    s.F.decision.v.conditions === 3 && s.C.decision.v.conditions === 3 && s.F.decision.v.deviations === 1 && s.C.decision.v.deviations === 1
    && s.F.decision.v.requireCoiAttestation === true && s.C.decision.v.requireCoiAttestation === true
    && !R.gapOf(s.C.decision, "conditions") && !R.gapOf(s.C.decision, "requireCoiAttestation") && !R.gapOf(s.C.decision, "deviations"),
    JSON.stringify({ fan: s.F.decision.v, cv: s.C.decision }));
  const condRow = (x) => (R.deriveCase(x).readiness ?? []).flatMap((rr) => rr.facts ?? []).find((f) => f.k === "Conditions");
  t("decision: the Review brief's 'Conditions' readiness reads the count (3) on both paths — not NOT STATED",
    condRow(s.F)?.v === "3" && condRow(s.C)?.v === "3", JSON.stringify({ fan: condRow(s.F), cv: condRow(s.C) }));
  t("decision: a pending committee decision without conditions reads conditions null (none recorded) on both paths, COI flag false on both",
    p.F.decision.v.conditions === null && p.C.decision.v.conditions === null && p.F.decision.v.requireCoiAttestation === false && p.C.decision.v.requireCoiAttestation === false);
  const rbS = s.cv.decisionRow?.routingBasis ?? {};
  t("decision row: the routing basis' obligor aggregate (EXISTING 2.5e8) and FX snapshot (v4) are quoted, equal to the decision read's",
    rbS.obligorAggregate?.otherLiveExposure === 2.5e8 && JSON.stringify(rbS.obligorAggregate) === JSON.stringify(SANC.decision.routingBasis.obligorAggregate)
    && rbS.fxSnapshot?.snapshotVersion === 4 && JSON.stringify(rbS.fxSnapshot) === JSON.stringify(SANC.decision.routingBasis.fxSnapshot)
    && rbS.note === SANC.decision.routingBasis.note && rbS.dealExposureInDealCurrency === SANC.decision.routingBasis.dealExposureInDealCurrency,
    JSON.stringify(rbS));
  const g0 = (x) => x.cpGates.v?.gates?.find((g) => g.facilityRef === `FAC-${S_REF}-0`);
  t("CP gate: the shut gate's blockers are LISTED on both paths — the first three codes and titles, equal; the case view keeps the full count (4)",
    JSON.stringify(g0(s.F)?.blockers) === JSON.stringify(g0(s.C)?.blockers) && g0(s.C)?.blockers.length === 3 && g0(s.C).blockers[2].code === "CP_OVERDUE"
    && g0(s.C).blockerCount === 4 && !R.gapOf(s.C.cpGates, "gates[].blockers"),
    JSON.stringify({ fan: g0(s.F), cv: g0(s.C) }));
  const authCv = R.nextSteps(s.C, R.deriveCase(s.C)).find((x) => x.key === "authorizeDrawdown");
  const authFan = R.nextSteps(s.F, R.deriveCase(s.F)).find((x) => x.key === "authorizeDrawdown");
  t("CP gate: the authorise-drawdown step names the blocker CODE on both paths (CP_GATE … ; CP_OPEN), never 'codes not listed by the case view'",
    !!authCv?.blockedBy && authCv.blockedBy.text === authFan?.blockedBy?.text && /; CP_OPEN\)$/.test(authCv.blockedBy.text) && !/codes not listed/.test(authCv.blockedBy.text),
    JSON.stringify({ cv: authCv?.blockedBy, fan: authFan?.blockedBy }));
  const ddC = a.C.drawdowns.v?.[0], ddF = a.F.drawdowns.v?.find((x) => x.id === 83);
  t("drawdown: the latest drawdown's authoriser and PF milestone are the row's on both paths (credit.officer, tranche 2) — no 'not stated' gap",
    ddC?.authorizedBy === "credit.officer" && ddF?.authorizedBy === "credit.officer" && ddC?.milestoneSequence === 2 && ddF?.milestoneSequence === 2 && !ddC?.notStated,
    JSON.stringify({ ddC, ddF }));
  const relOf = (x) => R.nextSteps(x, R.deriveCase(x)).find((y) => y.key === "releaseDrawdown");
  t("drawdown: the release step's owner is the same on both paths and excludes the authoriser by name — never 'the case view does not name the authoriser'",
    !!relOf(a.C) && JSON.stringify(relOf(a.C).owner) === JSON.stringify(relOf(a.F)?.owner)
    && JSON.stringify(relOf(a.C).owner).includes("credit.officer") && !/does not name the authoriser/.test(relOf(a.C).owner.label ?? ""),
    JSON.stringify({ cv: relOf(a.C)?.owner, fan: relOf(a.F)?.owner }));
}

const total = pass + fail;
console.log(`\ncase-view equivalence: ${pass} passed, ${fail} failed (${total} cases${live >= 0 ? "" : `; minimum ${MIN_CASES}`})`);
process.exit(fail === 0 && (live >= 0 || total >= MIN_CASES) ? 0 : 1);
