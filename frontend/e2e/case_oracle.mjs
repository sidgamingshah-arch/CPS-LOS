/**
 * case_oracle.mjs — e2e/case_nav.mjs's OWN re-derivation of the case state (docs/CASE-NAV-PLAN.md §5.4 stage
 * rules, §5.5 pill, §8 readiness, §7.1 next action, §7.2 viewer stance). Imported only by case_nav.mjs.
 *
 * Deliberately INDEPENDENT of frontend/src: it imports nothing from case-rules.ts / case-state.ts /
 * case-view-facts.ts, and reads the records itself (the live gateway reads, or the case-view fixture built from
 * them). The suite asserts that the UI's data-status / data-state / data-pill / data-nba-step / data-nba-stance
 * equal what this file derives from the SAME records — so a rule drifting in either place fails the suite.
 *
 *   fromReads(R)          the per-endpoint reads (case_view_fixture.liveReads) → the oracle's input
 *   fromView(view)        a CaseView (GET /decision/api/case/{ref}, live or fixture) → the oracle's input
 *   expectCase(O)         → { stages{request…monitoring}, active, pill, readiness{request,evidence,sanction,release},
 *                            nba: {key, stage, screen, owner, alsoKeys[]} }
 *   stanceFor(step, v)    the viewer stance (YOU · YOU_SCOPE · WAITING · UNKNOWN · CLOSED · NONE)
 *   openTargetOf(exp, m)  where openCase lands for a reader (the active stage's next-action tab, else its landing),
 *                         given the caller's stage map (the stage hubs are retired, docs/WORKBENCH-IA-PLAN.md W2)
 */

const up = (v) => String(v ?? "").trim().toUpperCase();
const list = (b) => (Array.isArray(b) ? b : []);
const FAILED = "failed";
const isFailed = (x) => x === FAILED;

const SANCTIONED_STATUSES = new Set(["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"]);
const APPROVING = new Set(["APPROVE", "CONDITIONAL_APPROVE"]);
const CAD_OPEN = new Set(["CHECKLIST", "IN_PROGRESS", "DEVIATION"]);
const PENDING_L = new Set(["PENDING_L1", "PENDING_L2"]);

/* ================================================================== inputs */

/**
 * The sanction of record origination's lifecycle verdict STATES (GET /origination/api/applications/{ref}/lifecycle),
 * or null: derivation DERIVED, inSync true, a sanctioned derivedStatus, and the decision it derived it from. The
 * oracle reads the verdict's own fields; it never re-derives the status of record from the decision history.
 */
export function standingOf(life) {
  if (!life || isFailed(life)) return null;
  return up(life.derivation) === "DERIVED" && life.inSync === true && ["APPROVED", "CONDITIONALLY_APPROVED"].includes(up(life.derivedStatus))
    && typeof life.derivedBasisDecisionId === "number" ? life.derivedBasisDecisionId : null;
}

const countsOf = (rows) => { const o = {}; for (const r of rows) { const k = up(r.status) || "NOT_STATED"; o[k] = (o[k] ?? 0) + 1; } return o; };
const n = (by, set) => Object.entries(by ?? {}).reduce((a, [k, v]) => a + (set.has(up(k)) && typeof v === "number" ? v : 0), 0);

/** Release posture from a release-status read (limit-service): NO_TREE · NOT_REQUIRED · REQUIRED_AWAITING · REQUIRED_RELEASED. */
function posture(rs) {
  if (!rs) return "UNKNOWN";
  if (!rs.totalNodes) return "NO_TREE";
  if ((rs.releaseRequiredNodes ?? 0) > 0) return (rs.awaitingRelease ?? 0) > 0 ? "REQUIRED_AWAITING" : "REQUIRED_RELEASED";
  return "NOT_REQUIRED";
}

/** The per-endpoint reads → O (what the fallback path reads). */
export function fromReads(R) {
  const rd = (r, ok404 = true) => (r?.ok ? r.body : r?.status === 404 && ok404 ? null : FAILED);
  const dec = rd(R.dec);
  const d = dec && !isFailed(dec) ? dec : null;
  const dealStatus = R.app.ok ? R.app.body.status : null;
  const sanctioned = !!d && up(d.status) === "DECIDED" && APPROVING.has(up(d.outcome));
  const post = !isFailed(dec) && (sanctioned || SANCTIONED_STATUSES.has(up(dealStatus)));
  const ana = rd(R.ana);
  const sum = rd(R.risk);
  const env = rd(R.env);
  const cadCase = R.cadCases?.length ? R.cadCases.reduce((a, c) => (c.id > a.id ? c : a)) : null;
  const cv = R.cadView?.ok ? R.cadView.body : null;
  const mand = list(cv?.items).filter((i) => i.mandatory === true);
  const ddRows = R.dd.ok ? list(R.dd.body) : null;
  return {
    path: "FAN_OUT",
    dealStatus,
    dec: isFailed(dec) ? FAILED : d && {
      id: d.id, status: d.status, outcome: d.outcome, requiredAuthority: d.requiredAuthority, committeeMode: d.committeeMode === true,
      routedBy: d.routedBy ?? null, hasRoutingBasis: !!d.routingBasis,
    },
    // the envelope is read when unrouted / legacy, and post-sanction
    env: isFailed(env) ? FAILED : env ? { mainLine: list(env.facilities).length, basis: up(env.totalProposedBasis) } : null,
    docs: isFailed(rd(R.docs)) ? FAILED : list(R.docs.body).length,
    ana: isFailed(ana) ? FAILED : ana ? {
      periods: list(ana.periods).length,
      sim: list(ana.periods).reduce((a, p) => a + list(p.lines).filter((l) => l.sourceDocument === "SIMULATED").length, 0),
      conf: ana.spreadConfirmed === true,
    } : null,
    summary: isFailed(sum) ? FAILED : {
      rating: sum?.rating ? { confirmed: sum.rating.confirmed === true, approvalStatus: up(sum.rating.approvalStatus) } : null,
      capital: !!sum?.capital, pricing: !!sum?.pricing,
    },
    proposals: isFailed(rd(R.prop)) ? FAILED : list(R.prop.body).length,
    commentary: isFailed(rd(R.comm)) ? FAILED : list(R.comm.body).length,
    pex: isFailed(rd(R.pex)) ? FAILED : list(R.pex.body).filter((x) => PENDING_L.has(up(x.status)))
      .map((x) => ({ id: x.id, status: up(x.status), requiredAuthority: x.requiredAuthority ?? null, proposedBy: x.proposedBy ?? null, approverL1: x.approverL1 ?? null })),
    tasks: R.tasks.ok ? list(R.tasks.body).filter((t) => ["OPEN", "ASSIGNED"].includes(up(t.status))).map((t) => ({ taskType: up(t.taskType), payload: t.payload ?? null })) : [],
    scoringAuthority: R.sap?.ok ? R.sap.body?.requiredAuthority ?? null : null,
    post,
    cad: !post ? null : !R.cad.ok ? FAILED : !cadCase ? "none" : {
      id: cadCase.id, status: up(cv?.cadCase?.status ?? cadCase.status), createdBy: cv?.cadCase?.createdBy ?? cadCase.createdBy ?? null,
      mand: cv ? mand.length : null, res: cv ? mand.filter((i) => ["COMPLIED", "WAIVED"].includes(up(i.status))).length : null,
      devs: cv ? list(cv.deviations).filter((x) => PENDING_L.has(up(x.status))).map((x) => ({ id: x.id, status: up(x.status) })) : null, devCount: null,
    },
    release: !post ? null : !R.lim.ok ? (R.lim.status === 404 ? null : FAILED) : { posture: posture(R.lim.body), total: R.lim.body.totalNodes ?? 0, await: R.lim.body.awaitingRelease ?? 0 },
    dd: !post ? null : ddRows == null ? (R.dd.status === 404 ? null : FAILED)
      : { rows: ddRows.map((x) => ({ id: x.id, drawdownNo: x.drawdownNo ?? null, status: up(x.status), requestedBy: x.requestedBy ?? null, authorizedBy: x.authorizedBy ?? null, facilityRef: x.facilityRef ?? null })),
        byStatus: countsOf(ddRows), total: ddRows.length, counted: false },
    sched: !post ? null : listFact(R.sched),
    mer: !post ? null : listFact(R.mer),
    coll: !post ? null : listFact(R.coll),
    rrev: !post ? null : listFact(R.rrev),
    cov: !post ? null : R.cov.ok ? list(R.cov.body).length : R.cov.status === 404 ? 0 : FAILED,
    locks: null,
    // origination's lifecycle verdict, as the fan-out reads it (a 404 is "no verdict"; any other failure FAILED)
    life: R.life?.ok ? R.life.body : R.life && R.life.status !== 404 ? FAILED : null,
  };
}
function listFact(r) {
  if (!r.ok) return r.status === 404 ? { rows: [], byStatus: {}, total: 0, counted: false } : FAILED;
  const rows = list(r.body).map((x) => ({ id: x.id, status: up(x.status), owner: x.owner ?? x.assignedTo ?? null }));
  return { rows, byStatus: countsOf(rows), total: rows.length, counted: false };
}

/** A CaseView → O (what the case-view path reads). Counted lists stay counted: no row is invented. */
export function fromView(v) {
  const sec = (k) => v[k] && typeof v[k] === "object" ? v[k] : { state: "NOT_STATED" };
  const st = (k) => sec(k).state;
  const F = (k) => sec(k).facts ?? {};
  const deal = sec("deal");
  const dealStatus = deal.state === "OK" ? F("deal").status ?? null : null;
  const l = st("decision") === "OK" ? F("decision").latest : null;
  const dec = st("decision") === "NOT_STATED" ? FAILED : l ? {
    id: l.id, status: l.status, outcome: l.outcome, requiredAuthority: l.requiredAuthority, committeeMode: l.committeeMode === true,
    routedBy: l.routedBy ?? null, hasRoutingBasis: !!l.routingBasis,
  } : null;
  const sanctioned = !!dec && !isFailed(dec) && up(dec.status) === "DECIDED" && APPROVING.has(up(dec.outcome));
  const post = !isFailed(dec) && (sanctioned || SANCTIONED_STATUSES.has(up(dealStatus)));
  const ratingS = sec("rating"), pricingS = sec("pricing");
  const tallied = (k) => {
    if (!post) return null;
    if (st(k) === "NOT_STATED") return FAILED;
    if (st(k) !== "OK") return { rows: [], byStatus: {}, total: 0, counted: true };
    return { rows: [], byStatus: F(k).byStatus ?? {}, total: F(k).total ?? 0, counted: true };
  };
  const merFact = !post ? null : st("mer") === "NOT_STATED" ? FAILED : (() => {
    const rows = list(F("mer").openItems).map((x) => ({ id: x.id, status: up(x.status), owner: x.owner ?? null }));
    const s = F("mer").summary;
    return s && typeof s.total === "number" ? { rows, byStatus: s.byStatus ?? {}, total: s.total, counted: true } : { rows, byStatus: countsOf(rows), total: rows.length, counted: false };
  })();
  const cadL = st("cad") === "OK" ? F("cad").latest : null;
  const lim = sec("limits");
  const dd = sec("disbursement");
  const lock = (k) => (deal.state === "OK" && typeof F("deal")[k] === "boolean" ? F("deal")[k] : null);
  return {
    path: "CASE_VIEW",
    dealStatus,
    dec,
    env: st("proposal") === "NOT_STATED" ? FAILED : st("proposal") === "OK" ? { mainLine: F("proposal").mainLineFacilityCount ?? 0, basis: up(F("proposal").totalProposedBasis) } : null,
    docs: st("documents") === "NOT_STATED" ? FAILED : F("documents").total ?? 0,
    ana: st("analysis") === "NOT_STATED" ? FAILED : st("analysis") === "OK" ? { periods: F("analysis").periodCount ?? 0, sim: F("analysis").simulatedLineCount ?? 0, conf: F("analysis").spreadConfirmed === true } : null,
    summary: ratingS.state === "NOT_STATED" || pricingS.state === "NOT_STATED" ? FAILED : {
      rating: ratingS.state === "OK" ? { confirmed: ratingS.facts.confirmed === true, approvalStatus: up(ratingS.facts.approvalStatus) } : null,
      // the case view's capital section (decision CaseViewService): OK = projected, NONE = not projected, NOT_STATED or a
      // view from an older decision-service with no section = null (NOT STATED, never "not projected").
      capital: st("capital") === "OK" ? true : st("capital") === "NONE" ? false : null,
      pricing: pricingS.state === "OK",
    },
    proposals: st("proposals") === "NOT_STATED" ? FAILED : F("proposals").versionCount ?? 0,
    commentary: st("commentary") === "NOT_STATED" ? FAILED : F("commentary").total ?? 0,
    pex: st("pricingExceptions") === "NOT_STATED" ? FAILED : list(F("pricingExceptions").pending)
      .map((x) => ({ id: x.id, status: up(x.status), requiredAuthority: x.requiredAuthority ?? null, proposedBy: x.proposedBy ?? null, approverL1: x.approverL1 ?? null })),
    tasks: st("workItems") === "OK" ? list(F("workItems").openItems).map((t) => ({ taskType: up(t.taskType),
      payload: t.ownerRoleKey === "payload.requiredAuthority" ? { requiredAuthority: t.ownerRole } : t.ownerRoleKey === "payload.authority" ? { authority: t.ownerRole } : null })) : [],
    scoringAuthority: st("scoringApproval") === "OK" ? F("scoringApproval").requiredAuthority ?? null : null,
    post,
    cad: !post ? null : st("cad") !== "OK" ? (st("cad") === "NOT_STATED" ? FAILED : "none") : !cadL ? "none" : {
      id: cadL.id, status: up(cadL.status), createdBy: cadL.createdBy ?? null, mand: cadL.mandatoryTotal ?? null, res: cadL.mandatoryResolved ?? null,
      devs: null, devCount: cadL.pendingDeviations ?? null,
    },
    release: !post ? null : lim.state === "NOT_STATED" ? FAILED : lim.state === "OK" ? { posture: posture(lim.facts), total: lim.facts.totalNodes ?? 0, await: lim.facts.awaitingRelease ?? 0 } : null,
    dd: !post ? null : dd.state === "NOT_STATED" ? FAILED : dd.state !== "OK" ? { rows: [], byStatus: {}, total: 0, counted: true } : {
      rows: dd.facts.latest ? [{ id: dd.facts.latest.id, drawdownNo: dd.facts.latest.drawdownNo ?? null, status: up(dd.facts.latest.status), requestedBy: dd.facts.latest.requestedBy ?? null,
        authorizedBy: null, authorizerUnknown: true, facilityRef: dd.facts.latest.facilityRef ?? null }] : [],
      byStatus: dd.facts.byStatus ?? {}, total: dd.facts.total ?? 0, counted: true,
    },
    sched: tallied("schedules"), mer: merFact, coll: tallied("collections"), rrev: tallied("ratingReviews"),
    cov: !post ? null : st("covenants") === "NOT_STATED" ? FAILED : F("covenants").total ?? 0,
    locks: { structure: lock("structureLock"), financials: lock("financialsLock") },
    // the view's `lifecycle` section (origination's verdict, quoted): NOT_STATED or absent → no verdict to quote
    life: st("lifecycle") === "OK" ? F("lifecycle") : st("lifecycle") === "NOT_STATED" ? FAILED : null,
  };
}

/* ================================================================== the derivation */

const SCHED_ATTN = new Set(["BREACHED", "OVERDUE"]);
const MER_ATTN = new Set(["OVERDUE", "ESCALATED"]);
const MER_OPEN_ONLY = new Set(["OPEN", "SUBMITTED"]);
const COLL_OPEN = new Set(["OPEN", "RESTRUCTURED", "LEGAL"]);
const RREV_ATTN = new Set(["OVERDUE", "ESCALATED"]);
const RREV_OPEN = new Set(["DUE", "OVERDUE", "ESCALATED"]);
const ok = (x) => x != null && !isFailed(x);
/** How many rows of a list fact are in `set` (its counts when the source counted them). */
const cnt = (x, set) => (!ok(x) ? 0 : x.counted ? n(x.byStatus, set) : x.rows.filter((r) => set.has(r.status)).length);
const listed = (x, set) => (!ok(x) ? [] : x.rows.filter((r) => set.has(r.status)));

export function expectCase(O) {
  const d = ok(O.dec) ? O.dec : null;
  const decFailed = isFailed(O.dec);
  const routed = !!d && !!d.status;
  const status = up(d?.status), outcome = up(d?.outcome);
  const sanctionedLatest = routed && status === "DECIDED" && APPROVING.has(outcome);
  const declined = routed && status === "DECIDED" && outcome === "DECLINE";
  const refer = routed && status === "DECIDED" && outcome === "REFER";
  const dealStatus = up(O.dealStatus);
  // CR-01's question (a sanctioned stored status over a non-sanction latest row), answered by origination's lifecycle
  // verdict: a sanction of record it states stands (a later round on top); anything else is the contradiction.
  const contested = !decFailed && SANCTIONED_STATUSES.has(dealStatus) && !sanctionedLatest;
  const standing = contested ? standingOf(O.life) : null;
  const contradiction = contested && standing == null;
  const sanctioned = sanctionedLatest || standing != null;
  const ana = ok(O.ana) ? O.ana : null;
  const sum = ok(O.summary) ? O.summary : null;
  const rating = sum?.rating ?? null;
  const docs = ok(O.docs) ? O.docs : 0;
  const periods = ana?.periods ?? 0;
  const sLock = O.locks ? O.locks.structure : undefined;   // undefined: the path reads no lock verdict
  const fLock = O.locks ? O.locks.financials : undefined;

  // ---- 1 Request & structure
  let s1;
  if (decFailed) s1 = "NOT_STATED";
  else if (routed) s1 = "DONE";
  else {
    if (isFailed(O.env)) s1 = "NOT_STATED";
    else if (!O.env) s1 = "LOADING";
    else if (O.env.mainLine === 0) s1 = "IN_PROGRESS";
    else if (O.env.basis === "FX_UNAVAILABLE") s1 = "BLOCKED";
    else if (O.env.basis === "SINGLE_CURRENCY" || O.env.basis === "FX_CONVERTED") s1 = "DONE";
    else s1 = "NOT_STATED";
    if (sLock === true && s1 === "IN_PROGRESS") s1 = "BLOCKED";   // a structure write is refused now (status past PRICING)
  }

  // ---- 2 Evidence & appraisal
  let s2;
  if (decFailed || isFailed(O.ana) || isFailed(O.summary)) s2 = "NOT_STATED";
  else if (routed && fLock !== false) s2 = "DONE";                 // locked with routing (a REFER the verdict opens reads the work)
  else if (ana && ana.sim > 0 && !ana.conf) s2 = "BLOCKED";
  else if (ana?.conf && rating?.confirmed && sum?.pricing) s2 = "DONE";
  else if (docs === 0 && periods === 0 && !rating) s2 = "NOT_STARTED";
  else s2 = "IN_PROGRESS";

  // ---- 3 Review & sanction
  let s3;
  if (decFailed) s3 = "NOT_STATED";
  else if (contradiction) s3 = "NOT_STATED";
  else if (standing != null) s3 = "DONE";                          // the sanction of record stands; a later round on top
  else if (!routed) {
    const shown = (ok(O.proposals) ? O.proposals : 0) + (ok(O.commentary) ? O.commentary : 0);
    s3 = shown === 0 && (isFailed(O.proposals) || isFailed(O.commentary)) ? "NOT_STATED" : shown === 0 ? "NOT_STARTED" : "IN_PROGRESS";
  } else if (status === "PENDING_APPROVAL") s3 = "IN_PROGRESS";
  else if (refer) s3 = "BLOCKED";
  else if (declined) s3 = "CLOSED";
  else if (sanctioned) s3 = "DONE";
  else s3 = "NOT_STATED";

  // ---- 4 Documentation & release
  const cad = ok(O.cad) && O.cad !== "none" ? O.cad : null;
  const rel = ok(O.release) ? O.release : null;
  let s4;
  if (decFailed) s4 = "NOT_STATED";
  else if (declined) s4 = "NOT_APPLICABLE";
  else if (contradiction) s4 = "NOT_STATED";
  else if (!sanctioned) s4 = "NOT_STARTED";
  else if (isFailed(O.cad)) s4 = "NOT_STATED";
  else if (!cad) s4 = "NOT_STARTED";
  else if (CAD_OPEN.has(cad.status) || cad.status === "COMPLETED") s4 = "IN_PROGRESS";
  else if (cad.status === "LIMIT_RELEASED") {
    if (isFailed(O.release) || !rel || rel.posture === "UNKNOWN") s4 = "NOT_STATED";
    else if (rel.posture === "NO_TREE") s4 = "IN_PROGRESS";
    else if (rel.posture === "REQUIRED_AWAITING") s4 = "BLOCKED";
    else s4 = "DONE";
  } else s4 = "NOT_STATED";

  // ---- 5 Monitoring
  let s5;
  if (decFailed) s5 = "NOT_STATED";
  else if (declined) s5 = "NOT_APPLICABLE";
  else if (contradiction) s5 = "NOT_STATED";
  else if (!sanctioned) s5 = "NOT_STARTED";
  else if ([O.sched, O.mer, O.coll].some(isFailed)) s5 = "NOT_STATED";
  else {
    const attn = cnt(O.sched, SCHED_ATTN) + cnt(O.mer, MER_ATTN) + cnt(O.coll, COLL_OPEN) + cnt(O.rrev, RREV_ATTN);
    const obligations = (ok(O.sched) ? O.sched.total : 0) + (ok(O.mer) ? O.mer.total : 0) + (ok(O.coll) ? O.coll.total : 0) + (ok(O.cov) ? O.cov : 0);
    s5 = attn > 0 ? "BLOCKED" : s4 === "DONE" || obligations > 0 ? "IN_PROGRESS" : "NOT_STARTED";
  }

  let stages = { request: s1, evidence: s2, review: s3, release: s4, monitoring: s5 };
  const withdrawn = dealStatus === "WITHDRAWN";
  if (withdrawn) for (const k of Object.keys(stages)) if (stages[k] !== "DONE") stages[k] = "CLOSED";
  const ORDER = ["request", "evidence", "review", "release", "monitoring"];
  const active = withdrawn ? (ORDER.find((k) => stages[k] === "CLOSED") ?? "monitoring")
    : declined ? "review" : ORDER.find((k) => !["DONE", "CLOSED", "NOT_APPLICABLE"].includes(stages[k])) ?? "monitoring";

  // ---- the pill (§5.5; first match wins)
  const releasedDd = ok(O.dd) ? (O.dd.counted ? n(O.dd.byStatus, new Set(["RELEASED"])) : O.dd.rows.filter((r) => r.status === "RELEASED").length) : 0;
  let pill;
  if (decFailed || contradiction) pill = "NOT_STATED";
  else if (withdrawn) pill = "WITHDRAWN";
  else if (declined) pill = "DECLINED";
  else if (refer) pill = "REFERRED_BACK";
  else if (standing != null && status === "PENDING_APPROVAL") pill = "AWAITING_DECISION";
  else if (sanctioned) {
    if ([O.cad, O.release, O.dd].some(isFailed)) pill = "NOT_STATED";
    else if (releasedDd > 0) pill = "DRAWN";
    else if (stages.release === "DONE") pill = "RELEASED_NOT_DRAWN";
    else if (cad?.status === "LIMIT_RELEASED" && rel?.posture === "REQUIRED_AWAITING") pill = "RELEASE_AWAITING";
    else if (cad?.status === "LIMIT_RELEASED" && rel?.posture === "NO_TREE") pill = "RELEASE_NO_TREE";
    else if (cad?.status === "LIMIT_RELEASED") pill = "NOT_STATED";
    else if (cad?.status === "COMPLETED") pill = "DOCS_COMPLETE";
    else pill = "SANCTIONED_DOCS_PENDING";
  } else if (status === "PENDING_APPROVAL") pill = "AWAITING_DECISION";
  else if (stages.review === "IN_PROGRESS") pill = "REVIEW";
  else if (stages.evidence !== "DONE" && stages.request === "DONE") pill = "APPRAISAL";
  else if (stages.request !== "DONE") pill = "PREPARATION";
  else if (stages.evidence !== "DONE") pill = "APPRAISAL";
  else pill = "READY_FOR_REVIEW";

  // ---- readiness (§8)
  const rq = ["LOADING", "NOT_STATED", "BLOCKED"].includes(stages.request) ? stages.request : stages.request === "DONE" ? "MET" : "NOT_MET";
  let ev;
  if (stages.evidence === "LOADING" || stages.evidence === "NOT_STATED") ev = stages.evidence;
  else if ((routed && fLock !== false) || (ana?.conf && rating?.confirmed)) ev = "MET";
  else if (ana && ana.sim > 0 && !ana.conf) ev = "BLOCKED";
  else ev = "NOT_MET";
  let sa;
  if (contradiction || stages.review === "NOT_STATED") sa = "NOT_STATED";
  else if (sanctioned) sa = "MET";
  else if (!routed) sa = "NOT_MET";
  else if (status === "PENDING_APPROVAL") sa = "NOT_MET";
  else if (refer) sa = "BLOCKED";
  else if (declined) sa = "NOT_MET";
  else sa = "NOT_STATED";
  let rl;
  if (declined || (!contradiction && !sanctioned)) rl = "NOT_APPLICABLE";
  else if (contradiction) rl = "NOT_STATED";
  else if (stages.release === "NOT_STATED") rl = "NOT_STATED";
  else if (stages.release === "DONE") rl = "MET";
  else if (stages.release === "BLOCKED") rl = "BLOCKED";
  else rl = "NOT_MET";
  // a declined deal is NOT_APPLICABLE; an undecided, non-contradicting deal too ("opens after sanction")
  if (declined) rl = "NOT_APPLICABLE";

  // The next action keys on the LATEST row (limit release needs it approving; a later round is decided / re-routed).
  const nba = nextAction(O, { d, routed, status, outcome, sanctioned: sanctionedLatest, refer, contradiction, decFailed, ana, sum, rating, docs, periods, cad, rel, active, withdrawn });
  return { stages, active, pill, readiness: { request: rq, evidence: ev, sanction: sa, release: rl }, nba, standing };
}

/* ================================================================== next action (§7.1) */

const conv = (lanes, label) => ({ kind: "CONVENTION", lanes, label });
const ROLES = {
  DISBURSEMENT_REQUEST: ["CREDIT_OPS"], DISBURSEMENT_AUTHORIZE: ["CREDIT_OFFICER"], DISBURSEMENT_RELEASE: ["TREASURY_OPS"],
  COLLECTIONS_UPDATE: ["COLLECTIONS_OPS", "CREDIT_OPS"],
  COMMITTEE_VOTE: ["RM_HEAD", "CREDIT_OFFICER", "CREDIT_HEAD", "CREDIT_COMMITTEE", "CRO", "BOARD_COMMITTEE"],
  CAD_ITEM_UPDATE: ["CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN", "CREDIT_OPS"], CAD_CHECKER: ["CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN"],
};
const STEP_STAGE = {
  addFacility: "request", fxUnknown: "request", attachDocuments: "evidence", spread: "evidence", simulatedSpread: "evidence", confirmSpread: "evidence",
  rate: "evidence", approveOverride: "evidence", confirmRating: "evidence", capital: "evidence", price: "evidence", pricingException: "evidence",
  proposal: "review", route: "review", decide: "review", committeeVote: "review", declined: "review", openCad: "release", deviationApproval: "release",
  workChecklist: "release", completeCad: "release", buildLimitTree: "release", limitRelease: "release", requestDrawdown: "release",
  authorizeDrawdown: "release", releaseDrawdown: "release", covenantBreach: "monitoring", merItem: "monitoring", collectionsCase: "monitoring", ratingReview: "monitoring",
};
const TERMINAL = new Set(["withdrawn", "declined", "none", "notStated"]);

function nextAction(O, c) {
  const step = (n, key, screen, owner, extra = {}) => ({ n, key, stage: STEP_STAGE[key] ?? c.active, screen, owner, ...extra });
  const term = (key) => ({ n: -1, key, stage: c.active, screen: null, owner: { kind: "NONE" }, terminal: true, alsoKeys: [] });
  const out = (first, also = []) => ({ ...first, alsoKeys: also.map((x) => x.key) });
  if (up(O.dealStatus) === "WITHDRAWN") return term("withdrawn");
  if (c.decFailed) return term("notStated");
  if (c.contradiction) return term("notStated");
  const preRouting = !c.routed || c.refer;
  if (preRouting && [!c.routed ? O.env : null, O.docs, O.ana, O.summary].some(isFailed)) return term("notStated");
  if (c.sanctioned && [O.cad, O.release, O.dd].some(isFailed)) return term("notStated");

  const primary = [], also = [];
  const ratingTask = O.tasks.find((t) => t.taskType === "RATING_APPROVAL" && typeof t.payload?.requiredAuthority === "string");
  if (preRouting) {
    const env = ok(O.env) ? O.env : null;
    if (!c.routed && env && env.mainLine === 0) primary.push(step(1, "addFacility", "workspace", conv(["RELATIONSHIP", "RISK"])));
    if (!c.routed && env && env.basis === "FX_UNAVAILABLE") primary.push(step(2, "fxUnknown", "limits", conv(["CAD", "PORTFOLIO"])));
    if (c.docs === 0 && c.periods === 0) primary.push(step(3, "attachDocuments", "docintel", conv(["RELATIONSHIP", "RISK"])));
    if (c.periods === 0) primary.push(step(4, "spread", "spreading", conv(["RISK"])));
    if (c.ana && c.ana.sim > 0 && !c.ana.conf) primary.push(step(5, "simulatedSpread", "spreading", conv(["RISK"])));
    if (c.ana && c.periods > 0 && !c.ana.conf) primary.push(step(6, "confirmSpread", "spreading", conv(["CREDIT"])));
    if (c.ana?.conf && !c.rating) primary.push(step(7, "rate", "workspace", conv(["RISK"])));
    if (c.rating && c.rating.approvalStatus === "PENDING_APPROVAL") {
      primary.push(step(8, "approveOverride", "risklab", { kind: "DOA_AUTHORITY", authority: ratingTask?.payload?.requiredAuthority ?? O.scoringAuthority ?? null }));
    }
    if (c.rating && !c.rating.confirmed && c.rating.approvalStatus !== "PENDING_APPROVAL") {
      primary.push(step(9, "confirmRating", "risklab", { kind: "MIN_RANK", minRole: "CREDIT_OFFICER" }));
    }
    // capital: on the case-view path capital is NOT STATED (null); pricing of record implies a projection there.
    if (c.rating?.confirmed && !c.sum?.capital && !(c.sum?.capital === null && c.sum?.pricing)) {
      primary.push(step(10, "capital", "workspace", conv(["RISK"])));
    }
    if (c.sum?.capital && !c.sum?.pricing) primary.push(step(11, "price", "pricinglab", conv(["RISK"])));
  }
  for (const x of ok(O.pex) ? O.pex : []) {
    also.push(step(12, "pricingException", "pricinglab", { kind: "DOA_AUTHORITY", authority: x.requiredAuthority,
      excludes: [x.proposedBy, ...(x.status === "PENDING_L2" ? [x.approverL1] : [])] }, { focus: `exception:${x.id}` }));
  }
  if (preRouting) {
    if (!c.routed && ok(O.proposals) && O.proposals === 0) primary.push(step(13, "proposal", "creditproposal", conv(["RISK", "CREDIT"])));
    if (c.ana?.conf && c.rating?.confirmed) primary.push(step(14, "route", "workspace", conv(["RISK", "CREDIT"])));
  }
  if (c.status === "PENDING_APPROVAL") {
    if (c.d.committeeMode) primary.push(step(16, "committeeVote", "committee", { kind: "DOA_AUTHORITY", authority: c.d.requiredAuthority, alsoRoles: ROLES.COMMITTEE_VOTE, excludes: [c.d.routedBy] }));
    else primary.push(step(15, "decide", "cockpit", { kind: "DOA_AUTHORITY", authority: c.d.requiredAuthority, excludes: [c.d.routedBy] }));
  }
  if (c.status === "DECIDED" && c.outcome === "DECLINE") return term("declined");
  if (c.sanctioned) {
    const cad = c.cad, rel = c.rel;
    if (O.cad === "none") primary.push(step(18, "openCad", "cad", conv(["CAD"])));
    if (cad) {
      for (const x of cad.devs ?? []) also.push(step(19, "deviationApproval", "cad", conv(["CREDIT", "CAD"]), { focus: `case:${cad.id}`, dev: x.id }));
      if (!cad.devs && cad.devCount) also.push(step(19, "deviationApproval", "cad", conv(["CREDIT", "CAD"]), { focus: `case:${cad.id}` }));
      const pendingDevs = cad.devs ? cad.devs.length : cad.devCount ?? 0;
      if (CAD_OPEN.has(cad.status)) {
        const unresolved = cad.mand != null ? cad.mand - (cad.res ?? 0) : null;
        if (unresolved == null || unresolved > 0) primary.push(step(20, "workChecklist", "cad", { kind: "ROLES", roles: ROLES.CAD_ITEM_UPDATE }));
        else if (!pendingDevs) primary.push(step(21, "completeCad", "cad", { kind: "ROLES", roles: ROLES.CAD_CHECKER, excludes: [cad.createdBy] }));
      }
      if ((cad.status === "COMPLETED" || cad.status === "LIMIT_RELEASED") && rel?.posture === "NO_TREE") primary.push(step(22, "buildLimitTree", "limits", conv(["CAD"])));
      if (cad.status === "COMPLETED") primary.push(step(23, "limitRelease", "cad", { kind: "ROLES", roles: ROLES.CAD_CHECKER, excludes: [cad.createdBy] }));
      if (cad.status === "LIMIT_RELEASED" && ok(O.dd) && O.dd.total === 0) primary.push(step(24, "requestDrawdown", "disbursement", { kind: "ROLES", roles: ROLES.DISBURSEMENT_REQUEST }));
    }
    const dds = ok(O.dd) ? O.dd.rows : [];
    for (const x of dds.filter((y) => y.status === "DRAFT")) primary.push(step(25, "authorizeDrawdown", "disbursement", { kind: "ROLES", roles: ROLES.DISBURSEMENT_AUTHORIZE, excludes: [x.requestedBy] }));
    for (const x of dds.filter((y) => y.status === "AUTHORIZED")) primary.push(step(26, "releaseDrawdown", "disbursement", { kind: "ROLES", roles: ROLES.DISBURSEMENT_RELEASE, excludes: [x.requestedBy, x.authorizedBy] }));
    if (ok(O.dd) && O.dd.counted) {
      if (n(O.dd.byStatus, new Set(["DRAFT"])) > dds.filter((y) => y.status === "DRAFT").length) primary.push(step(25, "authorizeDrawdown", "disbursement", { kind: "ROLES", roles: ROLES.DISBURSEMENT_AUTHORIZE }));
      if (n(O.dd.byStatus, new Set(["AUTHORIZED"])) > dds.filter((y) => y.status === "AUTHORIZED").length) primary.push(step(26, "releaseDrawdown", "disbursement", { kind: "ROLES", roles: ROLES.DISBURSEMENT_RELEASE }));
    }
  }
  // ---- monitoring (#27–#30): listed rows one step each; counted rows one step per source (no invented id)
  const post = [];
  for (const x of listed(O.sched, SCHED_ATTN)) post.push(step(27, "covenantBreach", "covenants", conv(["RELATIONSHIP", "CREDIT"]), { focus: `schedule:${x.id}` }));
  for (const x of listed(O.mer, MER_ATTN)) post.push(step(28, "merItem", "monitoring", { kind: "NAMED", named: x.owner }, { focus: `item:${x.id}` }));
  for (const x of listed(O.coll, COLL_OPEN)) post.push(step(29, "collectionsCase", "workspace", x.owner ? { kind: "NAMED", named: x.owner } : { kind: "ROLES", roles: ROLES.COLLECTIONS_UPDATE }, { focus: `section:collections:${x.id}` }));
  for (const x of listed(O.rrev, RREV_OPEN)) post.push(step(30, "ratingReview", "risklab", conv(["RISK", "CREDIT"]), { focus: "tab:rating" }));
  const counted = (x) => ok(x) && x.counted;
  if (counted(O.sched) && n(O.sched.byStatus, SCHED_ATTN) > listed(O.sched, SCHED_ATTN).length) post.push(step(27, "covenantBreach", "covenants", conv(["RELATIONSHIP", "CREDIT"])));
  if (counted(O.coll) && n(O.coll.byStatus, COLL_OPEN) > listed(O.coll, COLL_OPEN).length) post.push(step(29, "collectionsCase", "workspace", { kind: "ROLES", roles: ROLES.COLLECTIONS_UPDATE }, { focus: "section:collections" }));
  if (counted(O.rrev) && n(O.rrev.byStatus, RREV_OPEN) > listed(O.rrev, RREV_OPEN).length) post.push(step(30, "ratingReview", "risklab", conv(["RISK", "CREDIT"]), { focus: "tab:rating" }));
  const merOpen = listed(O.mer, MER_OPEN_ONLY).map((x) => step(28, "merItem", "monitoring", { kind: "NAMED", named: x.owner }, { focus: `item:${x.id}` }));

  primary.sort((a, b) => a.n - b.n);
  const pool = [...post, ...also, ...merOpen];
  const first = primary[0] ?? pool[0] ?? { ...term("none") };
  const seen = new Set();
  const alsoList = [...also, ...post, ...merOpen].filter((x) => x !== first)
    .filter((x) => { const k = `${x.key}|${x.focus ?? ""}`; if (seen.has(k)) return false; seen.add(k); return true; })
    .slice(0, 3);
  return out(first, alsoList);
}

/* ================================================================== viewer stance (§7.2) */

/** risk-service AUTHORITY_RANK; see-all roles meet any authority (authz.ts mirrors both). */
const RANK = { ANALYST: 1, CREDIT_OFFICER: 2, CREDIT_COMMITTEE: 3, CRO: 3, BOARD_COMMITTEE: 4 };
const SEE_ALL_ROLES = new Set(["CRO", "BOARD_COMMITTEE", "ADMIN", "SUPER"]);
/** role → lane (the persona lanes, role-scope.ts ROLE_LANES as the plan §2.1 / §7.2 uses them). */
const LANES = {
  RM: ["RELATIONSHIP"], RM_HEAD: ["RELATIONSHIP"], CREDIT_OFFICER: ["CREDIT"], CREDIT_HEAD: ["CREDIT"], CREDIT_COMMITTEE: ["CREDIT"], BOARD_COMMITTEE: ["CREDIT"],
  CRO: ["CREDIT", "PORTFOLIO"], CREDIT_OPS: ["CREDIT"], LEGAL: ["CREDIT"], ANALYST: ["RISK"], CAD_OPS: ["CAD"], LOAN_OPS: ["CAD"],
  TREASURY_OPS: ["CAD"], LIE: ["CAD"], PORTFOLIO: ["PORTFOLIO"], COLLECTIONS_HEAD: ["PORTFOLIO"], COLLECTIONS_OPS: ["PORTFOLIO"],
  COMPLIANCE: ["PORTFOLIO"], ADMIN: ["ADMIN"], SUPER: ["ADMIN"],
};
const same = (a, b) => !!a && !!b && String(a).trim().toLowerCase() === String(b).trim().toLowerCase();

/** A viewer: { actor, roles[], canOpen(key) } — canOpen is the viewer's MODULE sidebar (captured live). */
export function viewerOf(actor, roles, sidebarKeys) {
  const R = (roles ?? []).map(up);
  const set = new Set(sidebarKeys);
  return {
    actor, roles: R, lanes: [...new Set(R.flatMap((r) => LANES[r] ?? []))],
    canOpen: (k) => set.has(k),
    meets: (a) => {
      if (R.some((r) => SEE_ALL_ROLES.has(r))) return true;
      const need = a ? RANK[up(a)] : undefined;
      if (need == null) return false;
      return Math.max(0, ...R.map((r) => RANK[r] ?? 0)) >= need;
    },
    atLeast: (min) => {
      if (!R.length || R.some((r) => SEE_ALL_ROLES.has(r))) return true;
      const need = RANK[up(min)] ?? 0;
      if (!need || R.every((r) => !(r in RANK))) return true;
      return Math.max(...R.map((r) => RANK[r] ?? 0)) >= need;
    },
  };
}

export function stanceFor(step, v) {
  if (step.terminal || TERMINAL.has(step.key)) return step.key === "none" || step.key === "notStated" ? "NONE" : "CLOSED";
  if (!v.roles.length) return "UNKNOWN";
  const o = step.owner;
  const holds = o.kind === "ROLES" ? v.roles.some((r) => o.roles.includes(r))
    : o.kind === "DOA_AUTHORITY" ? v.meets(o.authority) && (!o.alsoRoles || v.roles.some((r) => o.alsoRoles.includes(r)))
    : o.kind === "MIN_RANK" ? v.roles.length > 0 && v.atLeast(o.minRole)
    : o.kind === "NAMED" ? same(o.named, v.actor)
    : o.kind === "CONVENTION" ? o.lanes.some((l) => v.lanes.includes(l))
    : false;
  if (holds && (o.excludes ?? []).some((x) => same(x, v.actor))) return "WAITING";
  if (holds && step.screen && !v.canOpen(step.screen)) return "YOU_SCOPE";
  if (holds) return "YOU";
  return "WAITING";
}

/** The stage each next-action key belongs to (for the scope / withheld check). */
export const stepStage = (key, active) => STEP_STAGE[key] ?? active;

/**
 * Where openCase lands (docs/WORKBENCH-IA-PLAN.md §5; the stage hubs are retired), re-stated independently of the
 * shell's caseOpenTarget: the ACTIVE stage's tab the next action targets when it is one of that stage's tabs the reader
 * can open (a terminal step targets nothing), else the stage's landing when they can open it, else the stage's first
 * tab they can open, else the case-wide Deal file. The stage map comes from the CALLER (`tabsOf(stage)` — the stage's
 * tab keys in order, conditional tabs already filtered — and `landingOf(stage)`), so this file still imports nothing
 * from src/.
 */
export function openTargetOf(exp, { tabsOf, landingOf, canOpen }) {
  const tabs = tabsOf(exp.active).filter((k) => canOpen(k));
  const step = exp.nba;
  if (step && !step.terminal && !TERMINAL.has(step.key) && step.screen && tabs.includes(step.screen)) return step.screen;
  const landing = landingOf(exp.active);
  if (tabs.includes(landing)) return landing;
  return tabs[0] ?? "workspace";
}
