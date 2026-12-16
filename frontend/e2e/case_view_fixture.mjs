/**
 * case_view_fixture.mjs — the server case view (GET /decision/api/case/{ref}) as a page.route FIXTURE, for
 * e2e/case_nav.mjs (docs/CASE-NAV-PLAN.md §5.2, §13). Imported only by case_nav.mjs.
 *
 * Why: a stack that runs decision- and origination-service jars older than the case view answers
 * /decision/api/case/{ref} with 404 (and has no /origination/…/locks), so the case state falls back to its
 * per-endpoint reads. case_nav.mjs tests BOTH paths: the fallback against the live reads, and the case-view
 * path against a CaseView built here from the SAME live reads (GETs only), shaped exactly as decision
 * CaseViewService answers it (CaseViewDtos.CaseView / CaseSection: state OK · NONE · NOT_STATED, sources,
 * reason, facts, notStated). When the stack DOES serve the case view, case_nav.mjs uses the live one instead.
 *
 *   liveReads(get, ref)            every read the case view (and the fan-out) is built from — once
 *   caseViewFrom(R, ref)           → CaseView (the lock verdict from /locks when the stack has it, else
 *                                    origination's own LockVerdict rule applied to the same reads, labelled)
 *   synth.<variant>(view, …)       a SYNTHETIC copy for a shape the book does not hold (labelled in `basis`)
 *
 * Read-only: GETs only; nothing here writes.
 */

const OK = (facts, sources, notStated = []) => ({ state: "OK", sources, reason: null, facts, notStated });
const NONE = (reason, sources) => ({ state: "NONE", sources, reason, facts: null, notStated: [] });
const NS = (reason, sources) => ({ state: "NOT_STATED", sources, reason, facts: null, notStated: [] });
const S = (p) => `GET ${p}`;
const up = (v) => String(v ?? "").trim().toUpperCase();
const list = (b) => (Array.isArray(b) ? b : []);
const countBy = (rows, f) => { const o = {}; for (const x of rows) { const k = x?.[f] ?? "NOT_STATED"; o[k] = (o[k] ?? 0) + 1; } return o; };
function quote(node, notStated, prefix, ...fields) {
  const o = {};
  for (const f of fields) {
    if (node && f in node) o[f] = node[f];
    else { o[f] = null; notStated.push(`${prefix}${f}: not returned by the source read`); }
  }
  return o;
}
const gap = (svc, src, read, what) =>
  NS(read.status === 404 ? `${svc} answered ${what} with ${read.reason}` : `${what} failed — ${svc}: ${read.reason}`, [src]);

/** The read paths (gateway), exactly the ones CaseViewService and the per-endpoint fallback read. */
export function readPaths(ref) {
  const r = encodeURIComponent(ref);
  return {
    app: `/origination/api/applications/${r}`, env: `/origination/api/applications/${r}/envelope`,
    spread: `/origination/api/applications/${r}/spread/versions`, docs: `/origination/api/applications/${r}/documents`,
    ana: `/origination/api/applications/${r}/analysis`, struct: `/origination/api/applications/${r}/structure`,
    locks: `/origination/api/applications/${r}/locks`, risk: `/risk/api/risk/${r}`, pex: `/risk/api/risk/${r}/pricing/exception`,
    sap: `/risk/api/risk/${r}/scoring-approval`, rrev: `/risk/api/rating-review?reference=${r}`,
    val: `/risk/api/rating-review/validity?reference=${r}`, lim: `/limits/api/limits/by-application/${r}/release-status`,
    tasks: `/workflow/api/tasks/subject?ref=${r}`, dec: `/decision/api/decisions/${r}`, hist: `/decision/api/decisions/${r}/history`,
    cad: `/decision/api/cad/cases`, dd: `/decision/api/disbursement/${r}`, cov: `/decision/api/decisions/${r}/covenants`,
    merS: `/decision/api/mer/summary?reference=${r}`, mer: `/decision/api/mer/${r}`,
    prop: `/decision/api/decisions/${r}/credit-proposal/versions`, comm: `/decision/api/commentary/applications/${r}`,
    sched: `/decision/api/covenants/tracking/${r}`, coll: `/decision/api/collections?reference=${r}`,
    perf: `/decision/api/perfection/cases?subjectRef=${r}`,
    // LIFECYCLE-PLAN §6.1: origination's lifecycle verdict and the workflow tracker (appended last by CaseViewService)
    life: `/origination/api/applications/${r}/lifecycle`, wfi: `/workflow/api/workflow/instances/${r}`,
  };
}

/**
 * Every read, once (GETs only). `get(path)` → {ok, status, body, reason}. The CAD case view, the CP gates per
 * facility, the committee round and the counterparty are read after the reads they depend on.
 */
export async function liveReads(get, ref) {
  const P = readPaths(ref);
  const R = Object.fromEntries(await Promise.all(Object.entries(P).map(async ([k, p]) => [k, await get(p)])));
  R.P = P;
  // the deal's latest CAD case (book-wide list filtered by applicationRef — there is no CAD-by-application read)
  const cases = R.cad.ok ? list(R.cad.body).filter((c) => (c.applicationRef ?? c.applicationReference) === ref) : [];
  R.cadCases = cases;
  const latest = cases.length ? cases.reduce((a, c) => (c.id > a.id ? c : a)) : null;
  R.cadView = latest ? await get(`/decision/api/cad/cases/${latest.id}`) : null;
  // CP gates per main-line facility (the envelope's facility list)
  R.gates = [];
  if (R.env.ok) {
    for (const f of list(R.env.body?.facilities)) {
      const p = `/decision/api/cps/gate/${encodeURIComponent(ref)}/${encodeURIComponent(f.reference)}`;
      R.gates.push({ facilityRef: f.reference, path: p, read: await get(p) });
    }
  }
  // the committee round (approval gate) when the decision names one
  R.round = null;
  if (R.dec.ok && R.dec.body?.approvalGateStageKey) {
    const p = `/workflow/api/workflow/instances/${encodeURIComponent(ref)}/approval-gates/${encodeURIComponent(R.dec.body.approvalGateStageKey)}`;
    R.round = { path: p, read: await get(p) };
  }
  // the counterparty (by the application's counterpartyRef)
  R.cp = null;
  if (R.app.ok && R.app.body?.counterpartyRef) {
    const p = `/counterparty/api/counterparties/by-reference/${encodeURIComponent(R.app.body.counterpartyRef)}`;
    R.cp = { path: p, read: await get(p) };
  }
  return R;
}

/** The decision history row of record that locks the deal, by origination's own rule (OriginationService.lockingDecision). */
function lockingDecision(hist) {
  const rows = list(hist);
  for (let i = 0; i < rows.length; i++) {
    const d = rows[i];
    const status = d?.status == null ? null : String(d.status);
    if (status === "PENDING_APPROVAL") { if (i === 0) return d; continue; }   // orphaned beneath a re-route
    if (status !== "DECIDED") return d;                                         // unknown status: fail closed
    if (up(d.outcome) === "REFER") continue;                                    // a send-back does not lock
    return d;                                                                   // APPROVE / CONDITIONAL_APPROVE / DECLINE
  }
  return null;
}
/** origination's STRUCTURE_EDITABLE_STATUSES (OriginationService.java:139-142). */
const EDITABLE = new Set(["DRAFT", "INTAKE", "SPREADING", "RATING", "CAPITAL", "PRICING"]);

/** The CaseView, shaped as decision CaseViewService answers it, from the reads in `R`. */
export function caseViewFrom(R, ref) {
  const P = R.P;
  const histRows = R.hist.ok ? list(R.hist.body) : null;
  const sanctionOf = (h) => list(h).filter((c) => c.status === "DECIDED" && ["APPROVE", "CONDITIONAL_APPROVE"].includes(up(c.outcome)) && c.decidedAt)
    .sort((a, b) => String(b.decidedAt).localeCompare(String(a.decidedAt)))[0] ?? null;

  // ---- deal (+ origination's lock verdict)
  let deal;
  if (!R.app.ok) deal = gap("origination-service", S(P.app), R.app, "the application read");
  else {
    const ns = [];
    const facts = quote(R.app.body, ns, "", "reference", "status", "requestedAmount", "currency", "facilityType", "tenorMonths",
      "counterpartyRef", "counterpartyName", "jurisdiction", "segment", "spreadConfirmed", "createdAt", "updatedAt");
    const sources = [S(P.app)];
    if (R.locks.ok) {
      sources.push(S(P.locks));
      facts.structureLock = R.locks.body.structureLocked; facts.financialsLock = R.locks.body.financialsLocked;
      facts.lockReasons = R.locks.body.reasons; facts.lockBasis = R.locks.body.basis;
    } else if (histRows) {
      // The stack predates /locks: origination's OWN rule (LockVerdict) applied to the same application and
      // decision history, worded as its guards word it. FIXTURE ONLY — a merged origination answers it itself.
      const st = R.app.body.status;
      const d = lockingDecision(histRows);
      const reasons = [];
      if (!EDITABLE.has(st)) {
        reasons.push(`Deal ${ref} is ${st} — the facility / collateral / sublimit structure is frozen after the structuring phase; a post-sanction change must go through the approved amendment path (applyAmendment), not a direct edit`);
        reasons.push(`FINANCIALS_LOCKED: deal ${ref} is ${st} — financials are locked past PRICING. The spread of record that rating, capital and pricing were computed from cannot be replaced, overridden or re-drafted once the deal is submitted for approval or decided.`);
      }
      if (d) {
        const label = `${d.status}${d.outcome ? ` ${d.outcome}` : ""}`;
        reasons.push(`STRUCTURE_LOCKED: deal ${ref} has credit decision #${d.id} (${label}, routed exposure ${d.routedExposure == null ? "not recorded" : Math.round(d.routedExposure)}) — the facility / collateral / sublimit structure is locked once a deal is routed for approval.`);
        reasons.push(`FINANCIALS_LOCKED: deal ${ref} has credit decision #${d.id} (${label}) — financials are locked once a deal is routed for approval.`);
      }
      facts.structureLock = !EDITABLE.has(st) || !!d;
      facts.financialsLock = !EDITABLE.has(st) || !!d;
      facts.lockReasons = reasons;
      facts.lockBasis = !EDITABLE.has(st) && d ? "STATUS_AND_DECISION" : !EDITABLE.has(st) ? "STATUS" : d ? "DECISION" : "OPEN";
      sources.push(`${S(P.locks)} (fixture: the stack predates it; origination's lock rule applied to ${S(P.app)} and ${S(P.hist)})`);
    } else {
      const why = `origination-service answered the lock read with ${R.locks.reason} (${S(P.locks)})`;
      for (const f of ["structureLock", "financialsLock", "lockReasons", "lockBasis"]) { facts[f] = null; ns.push(`${f}: ${why}`); }
    }
    deal = OK(facts, sources, ns);
  }

  // ---- proposal (envelope) / cpGates
  let proposal, cpGates;
  if (!R.env.ok) {
    proposal = gap("origination-service", S(P.env), R.env, "the deal envelope read");
    cpGates = NS(`the facility list could not be read — ${proposal.reason}`, [S(P.env)]);
  } else {
    const ns = [];
    const facts = quote(R.env.body, ns, "", "totalProposedAmount", "totalProposedBasis", "totalProposedReason", "currency", "proposedByCurrency", "tenorMonths");
    const fac = R.env.body.facilities;
    facts.mainLineFacilityCount = Array.isArray(fac) ? fac.length : null;
    facts.mainLineFacilityCountBasis = "rows of the envelope's facilities list";
    facts.facilities = list(fac).map((f) => quote(f, ns, "facilities[].", "reference", "ordinal", "primary", "facilityType", "amount", "currency"));
    proposal = OK(facts, [S(P.env)], [...new Set(ns)]);
    const gates = [], sources = [S(P.env)];
    for (const g of R.gates) {
      sources.push(S(g.path));
      if (g.read.ok) gates.push({ facilityRef: g.read.body.facilityRef, canDrawdown: g.read.body.canDrawdown, mandatoryOpen: g.read.body.mandatoryOpen,
        mandatoryTotal: g.read.body.mandatoryTotal, blockerCount: list(g.read.body.blockers).length });
    }
    cpGates = OK({ facilityCount: list(fac).length, gates }, sources, []);
  }

  // ---- spread
  const spread = !R.spread.ok ? gap("origination-service", S(P.spread), R.spread, "the spread version read")
    : !list(R.spread.body).length ? NONE(`No spread version recorded for ${ref}`, [S(P.spread)])
    : (() => {
      const ns = [];
      const l = list(R.spread.body).reduce((a, v) => (!a || (v.versionNo ?? -1) >= (a.versionNo ?? -1) ? v : a), null);
      const f = quote(l, ns, "", "versionNo", "createdBy", "createdAt", "source", "confirmed", "confirmedBy", "confirmedAt", "note");
      f.versionCount = list(R.spread.body).length;
      return OK(f, [S(P.spread)], ns);
    })();

  // ---- rating / pricing (one risk summary read)
  const rating = !R.risk.ok ? gap("risk-service", S(P.risk), R.risk, "the risk summary read")
    : !R.risk.body?.rating ? NONE("No rating computed (the risk summary's rating is null)", [S(P.risk)])
    : (() => {
      const ns = [];
      const f = quote(R.risk.body.rating, ns, "", "id", "finalGrade", "modelGrade", "pd", "lgd", "overridden", "escalated", "confirmed", "confirmedBy",
        "confirmedAt", "approvalRequired", "requiredAuthority", "approvalStatus", "createdAt");
      f.pins = {};
      return OK(f, [S(P.risk)], ns);
    })();
  const pricing = !R.risk.ok ? gap("risk-service", S(P.risk), R.risk, "the risk summary read")
    : !R.risk.body?.pricing ? NONE("No pricing of record (the risk summary's pricing is null)", [S(P.risk)])
    : (() => { const ns = []; return OK(quote(R.risk.body.pricing, ns, "", "id", "recommendedRate", "raroc", "hurdleRaroc", "belowHurdle", "createdAt"), [S(P.risk)], ns); })();

  // ---- decision + committee round
  let decision, round;
  if (!R.dec.ok && R.dec.status === 404) {
    decision = NONE(R.dec.body?.message ?? `No credit decision for ${ref}`, [S(P.dec), S(P.hist)]);
    round = NONE("No decision routed — there is no committee round to read", [S(P.dec)]);
  } else if (!R.dec.ok) {
    decision = NS(`decision read failed: ${R.dec.reason}`, [S(P.dec), S(P.hist)]);
    round = NS("the decision read failed", [S(P.dec)]);
  } else {
    const ns = [];
    const d = R.dec.body;
    const l = quote(d, ns, "latest.", "id", "status", "outcome", "requiredAuthority", "decisionMode", "committeeMode", "quorumRequired", "committeeLabel",
      "approvalGateStageKey", "routedBy", "routedExposure", "amount", "currency", "finalGrade", "decidedBy", "deciderRole", "decidedAt", "doaPackCode",
      "doaPackVersion", "ruleApplied", "createdAt");
    const rb = d.routingBasis;
    l.routingBasis = rb ? Object.fromEntries(["basis", "routedOn", "currency", "matrixCurrency", "dealCurrency", "requestedAmount", "facilityCount", "fxSource",
      "dealExposure", "routedExposure"].filter((k) => k in rb).map((k) => [k, rb[k]])) : null;
    if (!rb) ns.push("latest.routingBasis: not recorded — routed before V99.1 (LEGACY_SINGLE_SIGNATORY)");
    const s = sanctionOf(histRows);
    decision = OK({
      latest: l, historyCount: list(histRows).length,
      approvingOfRecord: s ? quote(s, ns, "approvingOfRecord.", "id", "status", "outcome", "requiredAuthority", "decisionMode", "finalGrade", "routedExposure",
        "currency", "decidedBy", "decidedAt") : null,
      approvingOfRecordBasis: "the most recently decided DECIDED APPROVE / CONDITIONAL_APPROVE row",
    }, [S(P.dec), S(P.hist)], [...new Set(ns)]);
    if (!d.approvalGateStageKey) round = NONE(`Not read: decision #${d.id} names no approval gate (not committee-class)`, [S(P.dec)]);
    else if (!R.round?.read.ok) round = gap("workflow-service", S(R.round?.path ?? "approval-gates"), R.round?.read ?? { status: 0, reason: "not read" }, "the approval-gate read");
    else {
      const ns2 = [];
      const g = R.round.read.body;
      const f = quote(g, ns2, "", "stageKey", "stageStatus", "armed", "quorum", "approvals", "dissents", "satisfied", "excludedActor", "slaDueAt", "slaBreached", "blockedReason");
      f.decisionId = d.id;
      f.recordedApprovals = list(g.recordedApprovals).map((v) => quote(v, ns2, "recordedApprovals[].", "approver", "approverRole", "outcome", "approving", "castAt"));
      round = OK(f, [S(P.dec), S(R.round.path)], [...new Set(ns2)]);
    }
  }

  // ---- CAD
  let cad;
  if (!R.cad.ok) cad = NS(`cad read failed: ${R.cad.reason}`, []);
  else {
    const cases = R.cadCases;
    const ns = [];
    const facts = { total: cases.length, cases: cases.map((c) => quote(c, ns, "cases[].", "id", "status", "cpType", "checklistKey", "createdBy", "createdAt", "updatedAt")) };
    const srcs = [`GET /decision/api/cad/cases?applicationRef=${encodeURIComponent(ref)}`];
    if (!cases.length) { facts.latest = null; cad = OK(facts, srcs, ns); }
    else {
      const latest = cases.reduce((a, c) => (c.id > a.id ? c : a));
      srcs.push(`GET /decision/api/cad/cases/${latest.id}`);
      const v = R.cadView?.ok ? R.cadView.body : null;
      const c = v?.cadCase ?? latest;
      const l = quote(c, ns, "latest.", "id", "status", "checklistKey", "createdBy", "createdAt", "updatedAt");
      l.completed = ["COMPLETED", "LIMIT_RELEASED"].includes(c.status);
      l.limitReleased = c.status === "LIMIT_RELEASED";
      l.completedBasis = "status COMPLETED or LIMIT_RELEASED";
      const items = list(v?.items), mand = items.filter((i) => i.mandatory);
      l.itemCount = items.length;
      l.mandatoryTotal = mand.length;
      l.mandatoryResolved = mand.filter((i) => ["COMPLIED", "WAIVED"].includes(i.status)).length;
      l.pendingDeviations = list(v?.deviations).filter((x) => ["PENDING_L1", "PENDING_L2"].includes(x.status)).length;
      l.checklistBasis = "mandatory items COMPLIED or WAIVED";
      facts.latest = l;
      cad = OK(facts, srcs, [...new Set(ns)]);
    }
  }

  const limits = !R.lim.ok ? gap("limit-service", S(P.lim), R.lim, "the limit release-status read")
    : (() => { const ns = []; return OK(quote(R.lim.body, ns, "", "totalNodes", "releaseRequiredNodes", "awaitingRelease", "released", "byStatus", "releasedBy", "releasedAt"), [S(P.lim)], ns); })();
  const disbursement = !R.dd.ok ? NS(`disbursement read failed: ${R.dd.reason}`, []) : (() => {
    const rows = [...list(R.dd.body)].sort((a, b) => b.id - a.id);
    const d = rows[0];
    return OK({ total: rows.length, byStatus: countBy(rows, "status"), latest: d ? { id: d.id, facilityRef: d.facilityRef, drawdownNo: d.drawdownNo, status: d.status,
      amount: d.amount, currency: d.currency, requestedBy: d.requestedBy, requestedAt: d.requestedAt, releasedAt: d.releasedAt } : null }, [S(P.dd)], []);
  })();
  const covenants = !R.cov.ok ? NS(`covenants read failed: ${R.cov.reason}`, []) : (() => {
    const s = sanctionOf(histRows);
    const rows = list(R.cov.body);
    const f = { total: rows.length, active: rows.filter((c) => c.active).length };
    if (!s) {
      f.addedAfterSanction = null; f.changedAfterSanction = null;
      return OK(f, [S(P.cov)], ["addedAfterSanction / changedAfterSanction: no approving decision of record"]);
    }
    const t = Date.parse(s.decidedAt), added = [], changed = [];
    for (const c of rows) {
      if (!c.createdAt) continue;
      if (Date.parse(c.createdAt) > t) added.push(c.id);
      else if (c.updatedAt && Date.parse(c.updatedAt) > t) changed.push(c.id);
    }
    Object.assign(f, { sanctionDecisionId: s.id, sanctionDecidedAt: s.decidedAt, addedAfterSanction: added, changedAfterSanction: changed,
      afterSanctionBasis: "createdAt / updatedAt against the approving decision's decidedAt" });
    return OK(f, [S(P.cov), S(P.hist)], []);
  })();
  const mer = !R.mer.ok || !R.merS.ok ? NS(`mer read failed: ${R.mer.reason ?? R.merS.reason}`, []) : (() => {
    const ns = [];
    const open = list(R.mer.body).filter((m) => ["OPEN", "SUBMITTED", "OVERDUE", "ESCALATED"].includes(m.status))
      .map((m) => quote(m, ns, "openItems[].", "id", "itemType", "category", "description", "criticality", "owner", "dueDate", "status"));
    return OK({ summary: R.merS.body, openCount: open.length, openItems: open, openBasis: "OPEN, SUBMITTED, OVERDUE or ESCALATED" }, [S(P.merS), S(P.mer)], [...new Set(ns)]);
  })();
  const workItems = !R.tasks.ok ? gap("workflow-service", S(P.tasks), R.tasks, "the work-item subject read") : (() => {
    const ns = [];
    const open = list(R.tasks.body).filter((t) => ["OPEN", "ASSIGNED"].includes(t.status)).map((t) => {
      const row = quote(t, ns, "openItems[].", "taskRef", "subjectType", "taskType", "queueKey", "assignee", "status", "priority", "dueAt", "slaHours",
        "slaBreached", "reworkCycle", "createdBy", "createdAt");
      const p = t.payload ?? {};
      const k = p.requiredAuthority != null ? "requiredAuthority" : p.authority != null ? "authority" : null;
      row.ownerRole = k ? p[k] : null;
      row.ownerRoleKey = k ? `payload.${k}` : null;
      return row;
    });
    ns.push("openItems[].ownerRole: stated only where the payload names requiredAuthority or authority",
      "openItems[].businessDaySla / escalationOwner: no server field carries them");
    return OK({ total: list(R.tasks.body).length, openCount: open.length, openItems: open, openBasis: "OPEN or ASSIGNED" }, [S(P.tasks)], [...new Set(ns)]);
  })();
  const documents = !R.docs.ok ? gap("origination-service", S(P.docs), R.docs, "the document list read")
    : OK({ total: list(R.docs.body).length, verified: list(R.docs.body).filter((d) => d.verified).length,
      needsReview: list(R.docs.body).filter((d) => d.needsReview).length, byClassifiedType: countBy(list(R.docs.body), "classifiedType") }, [S(P.docs)], []);
  const analysis = !R.ana.ok ? gap("origination-service", S(P.ana), R.ana, "the spread analysis read") : (() => {
    const periods = list(R.ana.body?.periods);
    let lines = 0, sim = 0;
    for (const p of periods) for (const l of list(p.lines)) { lines++; if (up(l.sourceDocument) === "SIMULATED") sim++; }
    const ns = [];
    const f = quote(R.ana.body, ns, "", "spreadConfirmed");
    Object.assign(f, { periodCount: periods.length, lineCount: lines, simulatedLineCount: sim, simulatedBasis: "lines whose sourceDocument is SIMULATED" });
    return OK(f, [S(P.ana)], ns);
  })();
  const proposals = !R.prop.ok ? NS(`proposals read failed: ${R.prop.reason}`, []) : (() => {
    const l = list(R.prop.body).reduce((a, p) => (!a || p.version > a.version ? p : a), null);
    return OK({ versionCount: list(R.prop.body).length, latest: l ? { id: l.id, version: l.version, format: l.format, generatedBy: l.generatedBy, generatedAt: l.generatedAt } : null }, [S(P.prop)], []);
  })();
  const commentary = !R.comm.ok ? NS(`commentary read failed: ${R.comm.reason}`, []) : OK({ total: list(R.comm.body).length, byStatus: countBy(list(R.comm.body), "status") }, [S(P.comm)], []);
  const pricingExceptions = !R.pex.ok ? gap("risk-service", S(P.pex), R.pex, "the pricing-exception read") : (() => {
    const ns = [];
    const pending = list(R.pex.body).filter((p) => ["PENDING_L1", "PENDING_L2"].includes(p.status))
      .map((p) => quote(p, ns, "pending[].", "id", "status", "requiredAuthority", "requiredLevels", "proposedBy", "approverL1", "createdAt"));
    return OK({ total: list(R.pex.body).length, byStatus: countBy(list(R.pex.body), "status"), pendingCount: pending.length, pending, pendingBasis: "PENDING_L1 or PENDING_L2" }, [S(P.pex)], [...new Set(ns)]);
  })();
  const schedules = !R.sched.ok ? NS(`schedules read failed: ${R.sched.reason}`, []) : OK({ total: list(R.sched.body).length, byStatus: countBy(list(R.sched.body), "status") }, [S(P.sched)], []);
  const collections = !R.coll.ok ? NS(`collections read failed: ${R.coll.reason}`, [])
    : OK({ total: list(R.coll.body).length, byStatus: countBy(list(R.coll.body), "status"),
      openCount: list(R.coll.body).filter((c) => ["OPEN", "RESTRUCTURED", "LEGAL"].includes(c.status)).length, openBasis: "OPEN, RESTRUCTURED or LEGAL" }, [S(P.coll)], []);
  const ratingReviews = !R.rrev.ok ? gap("risk-service", S(P.rrev), R.rrev, "the rating-review read") : OK({ total: list(R.rrev.body).length, byStatus: countBy(list(R.rrev.body), "status") }, [S(P.rrev)], []);
  const structure = R.struct.status === 404
    ? NONE(`origination-service answered the structure read with ${R.struct.reason} — no specialised structure is set (a standard deal)`, [S(P.struct)])
    : !R.struct.ok ? gap("origination-service", S(P.struct), R.struct, "the structure read")
    : (() => {
      const ns = [];
      const f = quote(R.struct.body.structure ?? {}, ns, "structure.", "structureType", "islamic");
      Object.assign(f, quote(R.struct.body, ns, "", "valid"));
      f.findingCount = Array.isArray(R.struct.body.findings) ? R.struct.body.findings.length : null;
      f.participantCount = Array.isArray(R.struct.body.participants) ? R.struct.body.participants.length : null;
      return OK(f, [S(P.struct)], ns);
    })();
  const validity = !R.val.ok ? gap("risk-service", S(P.val), R.val, "the rating-validity read") : (() => {
    const ns = [];
    return OK(quote(R.val.body, ns, "", "configured", "ratingId", "confirmed", "grade", "dueDate", "daysToExpiry", "expired", "rung", "reviewItemId", "reviewStatus",
      "policyKey", "policyVersion", "note"), [S(P.val)], ns);
  })();
  const scoringApproval = R.sap.status === 404 ? NONE(`risk-service answered the scoring-approval read with ${R.sap.reason}`, [S(P.sap)])
    : !R.sap.ok ? gap("risk-service", S(P.sap), R.sap, "the scoring-approval read")
    : (() => { const ns = []; return OK(quote(R.sap.body, ns, "", "finalGrade", "approvalRequired", "requiredAuthority", "approvalStatus", "confirmed"), [S(P.sap)], ns); })();
  const perfection = !R.perf.ok ? NS(`perfection read failed: ${R.perf.reason}`, []) : OK({ total: list(R.perf.body).length, byStatus: countBy(list(R.perf.body), "status") }, [S(P.perf)], []);
  let counterparty;
  if (!R.app.ok) counterparty = NS("the application could not be read, so its counterparty is unknown", [S(P.app)]);
  else if (!R.cp) counterparty = NONE("the application names no counterparty", [S(P.app)]);
  else {
    counterparty = !R.cp.read.ok ? gap("counterparty-service", S(R.cp.path), R.cp.read, "the counterparty read")
      : (() => {
        const ns = [];
        return OK(quote(R.cp.read.body, ns, "", "reference", "legalName", "kycStatus", "cddTier", "customerRiskCategory", "groupId", "verifiedAt", "verifiedBy",
          "lifecycleStatus", "reKycDueDate"), [S(P.app), S(R.cp.path)], ns);
      })();
  }

  // ---- lifecycle (origination's own verdict, quoted) and tracker (workflow's instance view: 404 → NONE)
  const lifecycle = !R.life?.ok ? gap("origination-service", S(P.life), R.life ?? { status: 0, reason: "not read" }, "the lifecycle read") : (() => {
    const ns = [];
    return OK(quote(R.life.body, ns, "", "status", "statusBasis", "statusDecisionId", "statusChangedAt", "statusAttributedTo", "derivedStatus",
      "derivedBasisDecisionId", "expectedEvent", "derivation", "derivationReason", "inSync", "rule"), [S(P.life)], ns);
  })();
  const tracker = R.wfi?.status === 404 ? NONE(`No workflow instance for ${ref}`, [S(P.wfi)])
    : !R.wfi?.ok ? gap("workflow-service", S(P.wfi), R.wfi ?? { status: 0, reason: "not read" }, "the workflow instance read")
    : (() => {
      const ns = [];
      const b = R.wfi.body ?? {};
      const f = { instance: quote(b.instance ?? {}, ns, "instance.", "status", "currentStageKey", "definitionCode", "definitionVersion", "lastEvidenceAct", "lastEvidenceAt") };
      if (b.tracking && typeof b.tracking === "object") {
        f.tracking = quote(b.tracking, ns, "tracking.", "followsEvidence", "gapStageKey", "gapReason", "lastEvidenceAct", "lastEvidenceAt", "catchUpMode", "stageSla", "owner");
      } else { f.tracking = null; ns.push("tracking: the instance read returned no tracking verdict"); }
      f.stages = Array.isArray(b.stages) ? b.stages.map((st) => quote(st, ns, "stages[].", "stageKey", "lifecycleRole", "status", "completionBasis", "completedBy",
        "completedByType", "attributedTo", "attributedToKind", "evidenceKind", "evidenceRef", "enteredAt", "slaDueAt", "slaBreached", "slaBasis")) : null;
      return OK(f, [S(P.wfi)], [...new Set(ns)]);
    })();

  const sections = { deal, proposal, spread, rating, pricing, decision, cad, limits, disbursement, covenants, mer, workItems, documents, analysis, proposals,
    commentary, pricingExceptions, schedules, collections, ratingReviews, structure, validity, scoringApproval, perfection, cpGates, round, counterparty,
    lifecycle, tracker };
  return {
    applicationRef: ref, asOf: new Date().toISOString(), readOnly: true,
    basis: "FIXTURE built from the live stack's existing reads (GETs only), shaped as decision CaseViewService answers GET /api/case/{ref}",
    ...sections,
    notStatedSections: Object.entries(sections).filter(([, s]) => s.state === "NOT_STATED").map(([k]) => k),
  };
}

/* ------------------------------------------------------------------ synthetic shapes (the book does not hold them) */

const clone = (v) => JSON.parse(JSON.stringify(v));
const label = (v, what) => { v.basis = `FIXTURE (SYNTHETIC: ${what}) — derived from the live case view of ${v.applicationRef}; never a record`; return v; };
const restate = (v) => { v.notStatedSections = Object.keys(v).filter((k) => v[k] && typeof v[k] === "object" && v[k].state === "NOT_STATED"); return v; };

export const synth = {
  /** No proposed facility (the envelope lists none): Request & structure IN PROGRESS, next action addFacility. */
  noFacility(view) {
    const v = clone(view);
    if (v.proposal?.state === "OK") { v.proposal.facts.facilities = []; v.proposal.facts.mainLineFacilityCount = 0; v.proposal.facts.totalProposedAmount = 0; }
    if (v.cpGates?.state === "OK") { v.cpGates.facts.facilityCount = 0; v.cpGates.facts.gates = []; }
    return label(v, "the envelope lists no facility");
  },
  /** SIMULATED cells in an unconfirmed spread: Evidence BLOCKED SIMULATED_SPREAD. */
  simulated(view, n = 2) {
    const v = clone(view);
    if (v.analysis?.state === "OK") { v.analysis.facts.simulatedLineCount = n; v.analysis.facts.spreadConfirmed = false; }
    return label(v, `${n} SIMULATED spread lines`);
  },
  /** An open CAD case (status, mandatory resolved / total, pending deviations, maker). */
  cad(view, { id = 990001, status = "IN_PROGRESS", resolved = 3, total = 8, deviations = 0, createdBy = "cad.maker" } = {}) {
    const v = clone(view);
    const latest = { id, status, checklistKey: "FIXTURE", createdBy, createdAt: v.asOf, updatedAt: v.asOf, completed: ["COMPLETED", "LIMIT_RELEASED"].includes(status),
      limitReleased: status === "LIMIT_RELEASED", completedBasis: "status COMPLETED or LIMIT_RELEASED", itemCount: total, mandatoryTotal: total,
      mandatoryResolved: resolved, pendingDeviations: deviations, checklistBasis: "mandatory items COMPLIED or WAIVED" };
    v.cad = OK({ total: 1, cases: [{ id, status, cpType: null, checklistKey: "FIXTURE", createdBy, createdAt: v.asOf, updatedAt: v.asOf }], latest },
      [`GET /decision/api/cad/cases?applicationRef=${v.applicationRef}`, `GET /decision/api/cad/cases/${id}`], []);
    return label(v, `CAD case #${id} ${status} · ${resolved} of ${total} mandatory resolved · ${deviations} deviation(s) pending · maker ${createdBy}`);
  },
  /** The limit tree's release posture (release-status read). */
  release(view, { totalNodes = 3, releaseRequiredNodes = 3, awaitingRelease = 3, byStatus = { SANCTIONED: 3 }, released = false, releasedBy = [] } = {}) {
    const v = clone(view);
    v.limits = OK({ totalNodes, releaseRequiredNodes, awaitingRelease, released, byStatus, releasedBy, releasedAt: null },
      [`GET /limits/api/limits/by-application/${v.applicationRef}/release-status`], []);
    return label(v, `limit tree ${totalNodes} node(s) · ${releaseRequiredNodes} release-required · ${awaitingRelease} awaiting release`);
  },
  /** One drawdown as the latest (status, requester). */
  drawdown(view, { id = 990002, status = "DRAFT", requestedBy = "credit.ops", amount = 1000000, currency = "INR" } = {}) {
    const v = clone(view);
    const fac = v.proposal?.facts?.facilities?.[0]?.reference ?? "FAC-FIXTURE";
    v.disbursement = OK({ total: 1, byStatus: { [status]: 1 }, latest: { id, facilityRef: fac, drawdownNo: 1, status, amount, currency, requestedBy,
      requestedAt: v.asOf, releasedAt: null } }, [`GET /decision/api/disbursement/${v.applicationRef}`], []);
    return label(v, `drawdown #${id} ${status} requested by ${requestedBy}`);
  },
  /** One section NOT_STATED (a failed upstream read). */
  notStated(view, name, reason) {
    const v = clone(view);
    v[name] = NS(reason ?? `${name} read failed — fixture: the upstream is down`, v[name]?.sources ?? []);
    return restate(label(v, `the ${name} section NOT_STATED`));
  },
};
