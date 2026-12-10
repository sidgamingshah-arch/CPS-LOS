#!/usr/bin/env node
/**
 * case_header.mjs — the live half of e2e_frontend_labels section 4i (REVIEW-ASSESSMENT 4A.5 / 4A.6 / 4A.7 / 4C).
 *
 *   E2E_BASE_URL=<vite> [E2E_GATEWAY_URL=http://localhost:8080] node e2e/case_header.mjs [--widths=1460,390] [--nav=modules|case|case,modules]
 *
 * --nav (default modules — today's DealContextBar, unchanged): a `case` pass signs in with the case navigator on
 * and asserts the SAME facts on the case frame's three cards (contract §2.2a): exactly one `.deal-bar` in `.content`,
 * the frame's `.deal-bar.case-head[data-deal][data-locked]`, and one `.case-facts` inside it carrying the same
 * `[data-fact]` / data-* as the bar's; at a touch width the cards' disclosure is opened before the InfoDot is
 * measured; on the Deal Workspace the owner is the frame's `[data-fact=owner]` (the workspace's own case-header
 * card is not rendered inside a frame).
 *
 * READ-ONLY against a running stack + a Vite: it picks its deals from the gateway (GETs only), opens the deal
 * screens, and the one confirm it opens it CANCELS — and then asserts that no write left the browser.
 *
 * For each deal shape the book holds — a routed multi-facility deal, a routed deal whose deal currency is not the
 * DOA matrix's, an unrouted single-facility deal, an unrouted FX-converted deal, an FX_UNAVAILABLE deal, a deal
 * routed on its obligor aggregate, a legacy decision with no routing basis — on workspace / cockpit / spreading at
 * every width, the DealContextBar's case facts must equal what the services state:
 *   PROPOSED  = routingBasis.dealExposure in routingBasis.currency once routed, else the envelope's
 *               totalProposedAmount in the deal currency, NOT_STATED on FX_UNAVAILABLE;
 *   EXISTING  = routingBasis.obligorAggregate.otherLiveExposure in its currency, else NOT_STATED;
 *   GRADE     = the risk summary's grade of record; AT SANCTION present exactly when an approving decision's
 *               finalGrade differs from it; RATING validity = RatingValidity.dueDate;
 * with no horizontal overflow and a ≥ 40 px InfoDot at touch widths. On the Deal Workspace the owner card is the
 * workflow tracker's owner verdict while the tracker follows the deal's evidence (LIFECYCLE-PLAN §6.2: "tracked",
 * or "none" for a CLOSED / NONE verdict); otherwise it says "tracked" exactly when an open, non-engine WorkItem
 * whose act is not visibly done exists, else "Owner not tracked yet". Section 2b (both nav modes) HOLDS the case-view
 * and workflow-instance reads with page.route on a deal whose tracker follows evidence with a DECLARED stage SLA: while
 * held, the owner card and the stage SLA read LOADING (never NOT STATED, never the queue-item fallback — #23); released,
 * they state the tracker's verdict and due, and the due text carries its time HH:MM (#24, fmt.dateTime). Finally a
 * credit-consequential confirm (Confirm spread) states "This records … · Next: …".
 *
 * At 56dbffd none of .case-facts, [data-case-header] or [data-consequence] exists, so every check fails there.
 * Exit 1 on any failure.
 */
import { BASE, gotoView, gw, launch, login, registry } from "./e2e_common.mjs";

const argv = process.argv.slice(2);
const opt = (n) => { const a = argv.find((x) => x.startsWith(`--${n}=`)); return a ? a.slice(n.length + 3) : undefined; };
const WIDTHS = (opt("widths") || "1460,390").split(",").map(Number);
const VIEWS = (opt("views") || "workspace,cockpit,spreading").split(",");
const NAVS = (opt("nav") || "modules").split(",").filter((x) => x === "modules" || x === "case");
const LABEL = Object.fromEntries(registry().map((r) => [r.key, r.label]));

let PASS = 0, FAIL = 0;
const failures = [];
function check(name, cond, detail = "") {
  if (cond) { PASS++; console.log(`  PASS  ${name}`); }
  else { FAIL++; failures.push(name); console.log(`  FAIL  ${name}  ${detail}`); }
}
const get = async (p) => { const r = await gw("GET", p, undefined, null); return r.status === 200 ? r.data : r.status === 404 ? null : { __error: r.status }; };
const up = (v) => String(v ?? "").toUpperCase();
const close = (a, b) => a != null && b != null && Math.abs(Number(a) - Number(b)) < 0.005;

/* ---------------------------------------------------------------- pick the deal shapes from the book */
console.log("== 1. pick one deal per shape from the gateway (GETs only) ==");
const apps = (await get("/origination/api/applications")) || [];
const shapes = {};
const want = ["routedMulti", "routedMixed", "unroutedSingle", "unroutedFx", "fxUnavailable", "aggregate", "legacy"];
for (let i = 0; i < apps.length && want.some((w) => !shapes[w]); i += 8) {
  const batch = await Promise.all(apps.slice(i, i + 8).map(async (a) => {
    const d = await get(`/decision/api/decisions/${a.reference}`);
    const env = d?.routingBasis ? null : await get(`/origination/api/applications/${a.reference}/envelope`);
    return { a, d: d?.__error ? undefined : d, env: env?.__error ? undefined : env };
  }));
  for (const x of batch) {
    const rb = x.d?.routingBasis;
    const facs = Array.isArray(x.env?.facilities) ? x.env.facilities.length : null;
    const put = (k) => { if (!shapes[k]) shapes[k] = x; };
    if (x.d === undefined) continue;
    if (rb && (rb.facilityCount ?? 0) >= 2 && up(rb.dealCurrency) === up(rb.currency)) put("routedMulti");
    if (rb && rb.dealCurrency && up(rb.dealCurrency) !== up(rb.currency)) put("routedMixed");
    if (rb && (rb.obligorAggregate?.otherLiveExposure ?? 0) > 0) put("aggregate");
    if (x.d && !rb && x.env) put("legacy");
    if (x.d === null && x.env) {
      if (facs === 1 && x.env.totalProposedBasis === "SINGLE_CURRENCY") put("unroutedSingle");
      if (x.env.totalProposedBasis === "FX_CONVERTED") put("unroutedFx");
      if (x.env.totalProposedBasis === "FX_UNAVAILABLE") put("fxUnavailable");
    }
  }
}
for (const w of want) console.log(`  ${w.padEnd(15)} ${shapes[w]?.a.reference ?? "— none in this book"}`);
check("the book holds a routed multi-facility deal and an unrouted single-facility deal to test against",
  !!shapes.routedMulti && !!shapes.unroutedSingle, JSON.stringify(Object.keys(shapes)));

/* ---------------------------------------------------------------- the expected facts, from the services */
async function expected(x) {
  const ref = x.a.reference, d = x.d, rb = d?.routingBasis, env = x.env;
  const summary = await get(`/risk/api/risk/${ref}`);
  const validity = await get(`/risk/api/rating-review/validity?reference=${encodeURIComponent(ref)}`);
  let proposed;
  if (rb && rb.dealExposure != null && rb.currency) proposed = { state: "STATED", source: "ROUTING_BASIS", amount: rb.dealExposure, currency: up(rb.currency) };
  else if (env && Array.isArray(env.facilities) && env.facilities.length === 0) proposed = { state: "STATED", source: "REQUESTED_AMOUNT", amount: x.a.requestedAmount, currency: up(x.a.currency) };
  else if (env && ["SINGLE_CURRENCY", "FX_CONVERTED"].includes(env.totalProposedBasis) && env.totalProposedAmount != null) proposed = { state: "STATED", source: "ENVELOPE", amount: env.totalProposedAmount, currency: up(env.currency) };
  else proposed = { state: "NOT_STATED" };
  const agg = rb?.obligorAggregate;
  const existing = agg && agg.otherLiveExposure != null
    ? { state: "STATED", amount: agg.otherLiveExposure, currency: up(agg.currency ?? rb.currency) } : { state: "NOT_STATED" };
  const grade = summary?.rating?.finalGrade || "NONE";
  const sanctioned = up(d?.status) === "DECIDED" && ["APPROVE", "CONDITIONAL_APPROVE"].includes(up(d?.outcome));
  const sanctionShown = sanctioned && (!d.finalGrade || d.finalGrade !== summary?.rating?.finalGrade);
  const tasks = (await get(`/workflow/api/tasks/subject?ref=${encodeURIComponent(ref)}`)) || [];
  const owners = (Array.isArray(tasks) ? tasks : []).filter((t) => ["OPEN", "ASSIGNED"].includes(up(t.status)))
    .filter((t) => up(t.subjectType) !== "WORKFLOWINSTANCE")
    .filter((t) => !(up(t.taskType) === "CREDIT_DECISION_APPROVAL" && up(d?.status) === "DECIDED"))
    .filter((t) => !(up(t.taskType) === "RATING_APPROVAL" && summary?.rating?.confirmed));
  // LIFECYCLE-PLAN §6.2: while the workflow tracker follows the deal's evidence, its owner verdict (with its basis) is the
  // owner; a CLOSED / NONE verdict states that nobody holds the deal. Otherwise the open queue items decide, as before.
  const wfv = await get(`/workflow/api/workflow/instances/${encodeURIComponent(ref)}`);
  const tr = wfv && typeof wfv === "object" ? wfv.tracking : null;
  const verdict = tr && tr.followsEvidence === true && tr.owner && up(tr.owner.basis) && up(tr.owner.basis) !== "NOT_TRACKED" ? up(tr.owner.basis) : null;
  const owner = verdict ? (["CLOSED", "NONE"].includes(verdict) ? "none" : "tracked") : owners.length ? "tracked" : "not-tracked";
  return { proposed, existing, grade, sanctionShown, sanctionGrade: d?.finalGrade || "NOT_STATED",
    due: validity?.dueDate ?? "NONE", owner, ownerVerdict: verdict };
}

/* ---------------------------------------------------------------- the bar and the card, per shape × view × width */
async function readFacts(page, nav = "modules") {
  if (nav === "case") {
    // The frame's cards start closed at a touch width (a <details>, helix.case.cards): open them as a user would.
    await page.waitForSelector(".content > .case-frame details.case-cards", { timeout: 20000 }).catch(() => {});
    if (await page.evaluate(() => !document.querySelector(".content > .case-frame details.case-cards")?.open)) {
      await page.click(".content > .case-frame details.case-cards > summary").catch(() => {});
    }
  }
  await page.waitForFunction(() => {
    const el = document.querySelector(".case-facts");
    if (!el) return false;
    const p = el.querySelector('[data-fact="proposed"]'), e = el.querySelector('[data-fact="existing"]');
    const g = el.querySelector('[data-fact="grade"]'), v = el.querySelector('[data-fact="validity"]');
    return p && e && g && v && p.dataset.state !== "LOADING" && e.dataset.state !== "LOADING" && g.dataset.value && v.dataset.value;
  }, null, { timeout: 20000 }).catch(() => {});
  return page.evaluate(() => {
    const f = (k) => { const el = document.querySelector(`.case-facts [data-fact="${k}"]`); return el ? { ...el.dataset, text: el.textContent.trim() } : null; };
    document.documentElement.style.overflowX = "visible"; document.body.style.overflowX = "visible";
    const dot = document.querySelector(".case-facts .info-dot");
    return {
      proposed: f("proposed"), existing: f("existing"), grade: f("grade"), sanction: f("sanction-grade"), validity: f("validity"),
      scrollW: document.body.scrollWidth, innerW: window.innerWidth,
      dotH: dot ? dot.getBoundingClientRect().height : 0, dotW: dot ? dot.getBoundingClientRect().width : 0,
      requestedOnly: !!document.querySelector('.deal-bar [title="Requested amount (captured input)"]'),
      // the case navigator: where the facts live, and the one deal context
      bars: document.querySelectorAll(".content .deal-bar").length,
      head: (() => { const h = document.querySelector(".content > .case-frame .deal-bar.case-head"); return h ? { deal: h.getAttribute("data-deal"), locked: h.getAttribute("data-locked") } : null; })(),
      factsIn: document.querySelectorAll(".content .case-facts").length,
      factsInHead: !!document.querySelector(".content > .case-frame .case-head .case-facts[data-case-facts]"),
      owner: (() => { const el = document.querySelector('.case-facts [data-fact="owner"]'); return el ? { value: el.dataset.value ?? null, text: el.textContent.trim() } : null; })(),
    };
  });
}

const sameFigure = (got, exp) => got && got.state === exp.state
  && (exp.state !== "STATED" || (close(got.amount, exp.amount) && got.currency === exp.currency && (!exp.source || got.source === exp.source)));

console.log("\n== 2. the case facts equal what the services state, on every deal screen, at every width ==");
const exp = {};
for (const [k, x] of Object.entries(shapes)) exp[k] = await expected(x);
for (const nav of NAVS) for (const w of WIDTHS) {
  const { browser, page } = await launch({ width: w, height: w < 600 ? 844 : 900 });
  await login(page, undefined, { nav });
  for (const [k, x] of Object.entries(shapes)) {
    const ref = x.a.reference, e = exp[k];
    for (const v of VIEWS) {
      await gotoView(page, v, LABEL[v], ref);
      const r = await readFacts(page, nav);
      const tag = `${NAVS.length > 1 || nav !== "modules" ? `[${nav}] ` : ""}${w}px ${v} ${k} ${ref}`;
      if (nav === "case") {
        check(`${tag}: the facts are the case frame's cards — one .deal-bar (the case head, data-deal ${ref}, locked) holding the one .case-facts`,
          r.bars === 1 && r.head?.deal === ref && r.head?.locked === "true" && r.factsIn === 1 && r.factsInHead,
          JSON.stringify({ bars: r.bars, head: r.head, factsIn: r.factsIn, factsInHead: r.factsInHead }));
      }
      check(`${tag}: PROPOSED ${e.proposed.state === "STATED" ? `${e.proposed.amount} ${e.proposed.currency} (${e.proposed.source})` : "NOT_STATED"}`,
        sameFigure(r.proposed, e.proposed), JSON.stringify(r.proposed));
      check(`${tag}: EXISTING ${e.existing.state === "STATED" ? `${e.existing.amount} ${e.existing.currency}` : "NOT_STATED"}`,
        sameFigure(r.existing, e.existing), JSON.stringify(r.existing));
      check(`${tag}: GRADE ${e.grade}; AT SANCTION ${e.sanctionShown ? e.sanctionGrade : "not shown"}; validity ${e.due}`,
        r.grade?.value === e.grade && (e.sanctionShown ? r.sanction?.value === e.sanctionGrade : !r.sanction) && r.validity?.value === e.due,
        JSON.stringify({ grade: r.grade?.value, sanction: r.sanction?.value ?? null, due: r.validity?.value }));
      check(`${tag}: no horizontal overflow, no bare requested-amount chip${w < 980 ? ", InfoDot ≥ 40 px" : ""}`,
        r.scrollW <= r.innerW + 1 && !r.requestedOnly && (w >= 980 || (r.dotH >= 40 && r.dotW >= 40)),
        JSON.stringify({ scrollW: r.scrollW, innerW: r.innerW, dot: [r.dotW, r.dotH], requestedOnly: r.requestedOnly }));
      if (v === "workspace" && nav === "case") {
        // Inside the frame the workspace's own case-header card is not rendered (U3): the owner is the frame card's.
        await page.waitForFunction(() => { const el = document.querySelector('.case-facts [data-fact="owner"]'); return !!el && !!el.dataset.value; }, null, { timeout: 20000 }).catch(() => {});
        const o = (await readFacts(page, nav)).owner;
        const cardGone = await page.evaluate(() => !document.querySelector("[data-case-header]"));
        const tracked = !!o?.value && !["ROLE", "NOT_TRACKED", "CLOSED", "NONE"].includes(o.value);
        check(`${tag}: frame owner card ${e.owner}${e.ownerVerdict ? ` (the tracker's verdict, basis ${e.ownerVerdict})` : ""}${e.owner === "not-tracked" ? " — no queue item names a person (a role from the next action, or 'Owner not tracked yet')" : ""}; no second case-header card`,
          cardGone && (e.owner === "tracked" ? tracked
            : e.owner === "none" ? ["CLOSED", "NONE"].includes(o?.value ?? "")
            : !tracked && (/no queue item names a person/.test(o?.text ?? "") || /Owner not tracked yet/.test(o?.text ?? ""))),
          JSON.stringify({ o, cardGone }));
      } else if (v === "workspace") {
        await page.waitForSelector("[data-case-header] [data-owner]:not([data-owner=loading])", { timeout: 20000 }).catch(() => {});
        const o = await page.evaluate(() => {
          const el = document.querySelector("[data-case-header] [data-owner]");
          return el ? { owner: el.getAttribute("data-owner"), text: el.textContent.trim() } : null;
        });
        check(`${tag}: owner card ${e.owner}${e.ownerVerdict ? ` (the tracker's verdict, basis ${e.ownerVerdict})` : ""}${e.owner === "not-tracked" ? " — 'Owner not tracked yet'" : ""}`,
          o?.owner === e.owner && (e.owner !== "not-tracked" || o.text.includes("Owner not tracked yet")), JSON.stringify(o));
      }
    }
  }
  await browser.close();
}

/* ---------------------------------------------------------------- #23 / #24: owner and stage SLA while their reads are held */
// KNOWN-DEFECTS (lifecycle review, UI): the owner card and the stage SLA stay LOADING until the read that decides them
// answers (the workflow tracker: the case view's `tracker` section in the case frame, the workflow instance read on the
// Deal Workspace) — "NOT STATED" or the queue-item fallback before it answers would be a guess (#23); and the stage SLA
// due shows its TIME, not only the date (#24, fmt.dateTime). Both are asserted in both headers by HOLDING those reads.
console.log("\n== 2b. the owner and the stage SLA read loading while the tracker reads are held, then the verdict; the SLA due shows its time ==");
let slaDeal = null;
for (const a of [...apps].reverse().slice(0, 200)) {
  const v = await get(`/workflow/api/workflow/instances/${encodeURIComponent(a.reference)}`);
  const tr = v && !v.__error ? v.tracking : null;
  const s = tr?.stageSla;
  if (tr?.followsEvidence === true && up(s?.slaBasis) === "DECLARED" && s?.slaDueAt && !["DECLINED", "WITHDRAWN", "COMPLETED"].includes(up(v.instance?.status))
      && up(tr.owner?.basis) && up(tr.owner?.basis) !== "NOT_TRACKED") {
    slaDeal = { ref: a.reference, due: String(s.slaDueAt), ownerBasis: up(tr.owner.basis) };
    break;
  }
}
const HELD = /\/(decision\/api\/case\/|workflow\/api\/workflow\/instances\/)/;
const HHMM = /\b\d{2}:\d{2}\b/;
if (!slaDeal) {
  check("the book holds a deal whose tracker follows evidence with a DECLARED stage SLA due (for #23 / #24)", false, "none among the newest 200 deals");
} else {
  // fmt.dateTime's time part ("HH:MM", en-GB 24 h), in the same host time zone the browser renders in.
  const dueTime = new Date(slaDeal.due).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  const wantOwner = ["CLOSED", "NONE"].includes(slaDeal.ownerBasis) ? "none" : "tracked";
  console.log(`  deal ${slaDeal.ref}: stage SLA due ${slaDeal.due} (${dueTime}), owner verdict ${slaDeal.ownerBasis}`);
  for (const nav of NAVS) {
    const { browser, page } = await launch({ width: 1460, height: 900 });
    await login(page, undefined, { nav });
    let holding = true;
    const held = [];
    await page.route(HELD, (route) => { if (holding) held.push(route); else route.continue().catch(() => {}); });
    const sel = nav === "case"
      ? { owner: '.content > .case-frame .case-facts [data-fact="owner"]', sla: '.content > .case-frame .case-facts [data-fact="stage-sla"]', ownerKey: "Owner" }
      : { owner: '[data-case-header] [data-owner]', sla: '[data-case-header] [data-fact="stage-sla"]', ownerKey: "" };
    const tag = `[${nav}] 1460px workspace ${slaDeal.ref}`;
    await gotoView(page, "workspace", LABEL.workspace, slaDeal.ref);
    if (nav === "case") {
      await page.waitForSelector(".content > .case-frame details.case-cards", { timeout: 20000 }).catch(() => {});
      if (await page.evaluate(() => !document.querySelector(".content > .case-frame details.case-cards")?.open)) {
        await page.click(".content > .case-frame details.case-cards > summary").catch(() => {});
      }
    }
    await page.waitForSelector(sel.owner, { timeout: 20000 }).catch(() => {});
    await page.waitForSelector(sel.sla, { timeout: 20000 }).catch(() => {});
    await page.waitForTimeout(1500); // every other read settles; the held ones stay in flight
    const snap = () => page.evaluate((sel) => {
      const o = document.querySelector(sel.owner), s = document.querySelector(sel.sla);
      const strip = (t, k) => String(t ?? "").trim().replace(new RegExp(`^${k}`), "").trim();
      return {
        owner: o ? { dataOwner: o.getAttribute("data-owner"), value: o.hasAttribute("data-value") ? o.getAttribute("data-value") : null,
          text: strip(o.textContent, sel.ownerKey), tasks: o.querySelectorAll("[data-task]").length } : null,
        sla: s ? { value: s.hasAttribute("data-value") ? s.getAttribute("data-value") : null, text: strip(s.textContent, "Stage SLA") } : null,
      };
    }, sel);
    const h = await snap();
    check(`${tag}: the tracker reads are held (${held.length} held) — the check is not vacuous`, held.length > 0, String(held.length));
    const ownerLoading = nav === "case"
      ? !!h.owner && h.owner.value === null && h.owner.text === "…"
      : !!h.owner && h.owner.dataOwner === "loading" && h.owner.tasks === 0 && !/Owner not tracked yet/.test(h.owner.text);
    check(`${tag}: while held, the owner card reads LOADING (${nav === "case" ? "no data-value, '…'" : "data-owner=loading"}) — not 'not tracked', not the queue-item fallback (#23)`,
      ownerLoading, JSON.stringify(h.owner));
    check(`${tag}: while held, the stage SLA reads LOADING (no data-value, '…') — never NOT STATED (#23)`,
      !!h.sla && h.sla.value === null && h.sla.text === "…" && !/NOT STATED/i.test(h.sla.text), JSON.stringify(h.sla));
    holding = false;
    for (const r of held.splice(0)) await r.continue().catch(() => {});
    await page.waitForFunction((sel) => {
      const o = document.querySelector(sel.owner), s = document.querySelector(sel.sla);
      const ownerDone = sel.ownerKey ? !!o?.hasAttribute("data-value") : !!o && o.getAttribute("data-owner") !== "loading";
      return ownerDone && !!s?.hasAttribute("data-value");
    }, sel, { timeout: 25000 }).catch(() => {});
    const a = await snap();
    const ownerOk = nav === "case"
      ? (wantOwner === "none" ? ["CLOSED", "NONE"].includes(a.owner?.value ?? "") : !!a.owner?.value && !["ROLE", "NOT_TRACKED", "CLOSED", "NONE"].includes(a.owner.value))
      : a.owner?.dataOwner === wantOwner;
    check(`${tag}: released, the owner card states the tracker's verdict (${wantOwner}, basis ${slaDeal.ownerBasis})`, ownerOk, JSON.stringify(a.owner));
    check(`${tag}: released, the stage SLA states the tracker's due (data-value ${slaDeal.due})`, a.sla?.value === slaDeal.due, JSON.stringify(a.sla));
    check(`${tag}: the stage SLA due text includes its time (HH:MM, ${dueTime}) — not only the date (#24)`,
      !!a.sla && HHMM.test(a.sla.text) && a.sla.text.includes(dueTime), JSON.stringify(a.sla));
    await browser.close();
  }
}

/* ---------------------------------------------------------------- #301: a later round on top of the sanction of record */
// A deal whose stored status reads sanctioned while its latest decision row is a later round (re-route pending, or a REFER)
// and origination's lifecycle verdict states the earlier sanction of record (DERIVED, inSync). The Deal Workspace's case
// header reads only the latest row, so its "Approved at sanction" row must not claim "Not sanctioned".
console.log("\n== 2c. a later round on top of the sanction of record: the workspace header never says 'Not sanctioned' (#301) ==");
let laterRef = null;
for (const a of apps) {
  if (!["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"].includes(up(a.status))) continue;
  const d = await get(`/decision/api/decisions/${encodeURIComponent(a.reference)}`);
  if (!d || d.__error || (up(d.status) === "DECIDED" && ["APPROVE", "CONDITIONAL_APPROVE"].includes(up(d.outcome)))) continue;
  const lf = await get(`/origination/api/applications/${encodeURIComponent(a.reference)}/lifecycle`);
  if (lf && !lf.__error && up(lf.derivation) === "DERIVED" && lf.inSync === true && ["APPROVED", "CONDITIONALLY_APPROVED"].includes(up(lf.derivedStatus))) {
    laterRef = { ref: a.reference, sanction: lf.derivedBasisDecisionId, latest: d.id };
    break;
  }
}
if (!laterRef) console.log("  SKIP  no deal in this book has a later round on top of a sanction of record the lifecycle verdict states");
else if (NAVS.includes("modules")) {
  const { browser, page } = await launch({ width: 1460, height: 900 });
  await login(page, undefined, { nav: "modules" });
  await gotoView(page, "workspace", LABEL.workspace, laterRef.ref);
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-case-header] [data-case-fig="sanction-grade"]');
    return !!el && !/Loading/.test(el.textContent ?? "");
  }, null, { timeout: 20000 }).catch(() => {});
  const txt = await page.evaluate(() => document.querySelector('[data-case-header] [data-case-fig="sanction-grade"]')?.textContent?.trim() ?? null);
  check(`[modules] 1460px workspace ${laterRef.ref} (sanction of record #${laterRef.sanction}, later round #${laterRef.latest}): 'Approved at sanction' does not claim 'Not sanctioned' — it names the later round`,
    !!txt && !/Not sanctioned/.test(txt) && txt.includes(`#${laterRef.latest}`) && /later round|lifecycle verdict/.test(txt), String(txt));
  await browser.close();
}
// #101 (verifier): the release stage summary's Sanction-to-draw "Sanctioned" line reads the standing sanction — MET quoting
// the sanction of record — never the later round's REFER (BLOCKED) / pending row (NOT_MET) under a frame that says it
// stands. The stage hubs are retired (docs/WORKBENCH-IA-PLAN.md W2): the summary is the case frame's stage summary strip,
// so it exists in case navigation only — opened by the retired hub URL, which redirects to the stage's landing, with the
// strip expanded (its record holds the Sanction-to-draw lines).
if (laterRef && NAVS.includes("modules")) console.log("  NOTE  [modules] no stage summary in module navigation (the release hub is retired; its Sanction-to-draw lines are the case frame's strip)");
if (laterRef) for (const nav of NAVS.filter((n) => n === "case")) {
  const { browser, page } = await launch({ width: 1460, height: 900 });
  await login(page, undefined, { nav });
  await page.goto(`${BASE}/#/stage-release/${laterRef.ref}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".content > .case-frame [data-stage-strip] .stage-strip-toggle", { timeout: 25000 }).catch(() => {});
  if (await page.evaluate(() => document.querySelector(".content > .case-frame [data-stage-strip]")?.getAttribute("data-expanded") === "false")) {
    await page.click(".content > .case-frame .stage-strip-toggle").catch(() => {});
  }
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-s2d="sanctioned"]');
    return !!el && el.getAttribute("data-state") !== "LOADING";
  }, null, { timeout: 25000 }).catch(() => {});
  await page.waitForTimeout(1500); // the case state settles (the lifecycle verdict is read after the decision)
  const s2d = await page.evaluate(() => {
    const el = document.querySelector('[data-s2d="sanctioned"]');
    return el ? { state: el.getAttribute("data-state"), text: el.querySelector(".s2d-text")?.textContent?.trim() ?? "" } : null;
  });
  check(`[${nav}] 1460px #/stage-release/${laterRef.ref} (retired: the release landing, its strip expanded): the Sanctioned line reads MET quoting the sanction of record #${laterRef.sanction} and the later round #${laterRef.latest} (#101)`,
    !!s2d && s2d.state === "MET" && s2d.text.includes(`#${laterRef.sanction}`) && s2d.text.includes(`#${laterRef.latest}`) && /NO_APPROVED_DECISION/.test(s2d.text),
    JSON.stringify(s2d));
  await browser.close();
}

/* ---------------------------------------------------------------- the confirm names its consequence; Cancel writes nothing */
console.log("\n== 3. a credit-consequential confirm says what it records and who acts next; Cancel sends no write ==");
let spreadRef = null;
for (const a of apps) {
  if (up(a.status) !== "SPREADING" || a.spreadConfirmed) continue;
  const an = await get(`/origination/api/applications/${a.reference}/analysis`);
  if (an?.periods?.length) { spreadRef = a.reference; break; }
}
if (!spreadRef) {
  console.log("  SKIP  no unconfirmed spread with periods in this book — the confirm check needs one");
} else {
  for (const nav of NAVS) for (const w of WIDTHS) {
    const { browser, page } = await launch({ width: w, height: w < 600 ? 844 : 900 });
    await login(page, undefined, { nav });
    const writes = [];
    page.on("request", (r) => { if (r.method() !== "GET" && !/\/auth\/login\b/.test(r.url())) writes.push(`${r.method()} ${r.url()}`); });
    await gotoView(page, "spreading", LABEL.spreading, spreadRef);
    const btn = page.locator('.content button:has-text("Confirm spread")').first();
    await btn.waitFor({ timeout: 20000 }).catch(() => {});
    let text = null;
    if (await btn.isEnabled().catch(() => false)) {
      await btn.click();
      await page.waitForSelector("[data-consequence]", { timeout: 5000 }).catch(() => {});
      text = await page.evaluate(() => document.querySelector("[data-consequence]")?.textContent?.trim() ?? null);
      await page.locator('.modal button:has-text("Cancel")').first().click().catch(() => {});
      await page.waitForTimeout(600);
    }
    const nt = NAVS.length > 1 || nav !== "modules" ? `[${nav}] ` : "";
    check(`${nt}${w}px Spreading ${spreadRef}: the Confirm spread dialog reads 'This records … · Next: …'`,
      !!text && text.startsWith("This records the spread as the financials of record") && text.includes("Next:"), String(text));
    check(`${nt}${w}px Spreading ${spreadRef}: Cancel sent no write`, writes.length === 0, writes.join(", "));
    await browser.close();
  }
}

console.log(`\n${"=".repeat(70)}\n  case header: ${PASS} passed, ${FAIL} failed\n${"=".repeat(70)}`);
process.exit(FAIL ? 1 : 0);
