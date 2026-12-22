#!/usr/bin/env node
/**
 * ui_chains — the cross-module CHAIN sweep (docs/UI-REDESIGN-PLAN.md critic correction 5; contract
 * docs/UI-CONTRACT.md §13.2, §13.3, §13.4, §2.5-§2.8).
 *
 *   node e2e/ui_chains.mjs [--only=<substr>[,<substr>…]] [--report=path.json] [--list] [--nav=modules|case|case,modules]
 *
 *   --nav            the navigation mode(s) the personas sign in with (default: modules — today's shell,
 *                    unchanged). A `case` pass re-runs every chain with the case navigator on (contract §12.1,
 *                    §15): the SAME real link is clicked (link finders never pick the case frame's own links —
 *                    its stage bar, tabs `[data-case-nav]`, next action or head), and the landing must also be
 *                    framed exactly when the framing rule says so — a stage screen of the active deal whose
 *                    counterparty matches — in `.case-frame[data-stage=stageOf(view)]` (a case-wide screen — the
 *                    Deal file, Workflow & SLA, Notings: any stage), with its focus selection kept; any other landing
 *                    must be unframed. (The stage hubs are retired: a case-mode Deals row lands on a stage's screen.)
 *
 *   E2E_BASE_URL     the UI under test            (default http://localhost:5173)
 *   E2E_GATEWAY_URL  the gateway, READ-ONLY here  (default http://localhost:8080)
 *   E2E_FIXTURES     contract_fixtures.mjs output (default <os tmp>/helix-contract-fixtures.json)
 *   E2E_SAMPLE_REF   the sanctioned sample deal   (default: fixtures' sampleRef, else the first
 *                                                  APPROVED / CONDITIONALLY_APPROVED / DISBURSED deal)
 *   E2E_SETTLE_MS    how long a landing may take to select its record (default 9000)
 *
 * (There is deliberately no npm script for it: frontend/package.json is foundation-owned.)
 *
 * Every chain is driven through the REAL link a user clicks — an <a class="navlink"> (NavLink /
 * SubjectLink), a clickable row or a KPI tile — never through a hand-built deep link to the
 * landing. A hash deep link is used only to open the SOURCE screen. For each chain it asserts:
 *
 *   link      the source renders the link (contract §13.1-§13.3: "must link")
 *   emitted   the navigation the click emitted (the first pushState/replaceState after the click):
 *             view, deal ref, filter, focus and cp — the owning unit's contract (critic 5)
 *   landing   .content[data-view] is the target, exactly one .page-header h1 equal to the registry
 *             label, the DealContextBar's data-deal / CounterpartyContextBar's data-cp
 *   selected  the landing honoured the focus / filter: the focused row is tr.is-selected, the tab
 *             is aria-selected, the section scrolled into view, the filter is applied, the modal
 *             is open — and no "Record … not found" notice
 *
 * Personas sign in through the real Login screen (persona select when security.mode === none).
 * demo.user is see-all; the inbox chains use the role-scoped persona whose My Workspace carries
 * the finding (role scope applies — the landing must be in that persona's scope).
 *
 * Subjects come from the contract fixtures file (reused, never re-created: this sweep writes
 * NOTHING through the gateway) and from READ-ONLY gateway lookups of existing data. A chain whose
 * subject does not exist on this stack is reported SKIP with the reason; a chain whose subject
 * exists but whose link is missing is a FAIL. Prints one PASS / FAIL / SKIP line per chain, then a
 * JSON summary; writes the full report (default <os tmp>/helix-ui-chains.json); exits 1 on any FAIL.
 */
import fs from "fs";
import os from "os";
import path from "path";
import { BASE, GW, registry, launch, login, stageMap } from "./e2e_common.mjs";

const argv = process.argv.slice(2);
const opt = (n) => { const a = argv.find((x) => x.startsWith(`--${n}=`)); return a ? a.slice(n.length + 3) : undefined; };
const ONLY = (opt("only") || "").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
const LIST = argv.includes("--list");
const REPORT = opt("report") || path.join(os.tmpdir(), "helix-ui-chains.json");
const FIXTURES = process.env.E2E_FIXTURES || path.join(os.tmpdir(), "helix-contract-fixtures.json");
const SETTLE = Number(process.env.E2E_SETTLE_MS || 9000);
const SANCTIONED = new Set(["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"]);
// the 86 screens (the stage hubs are retired: no case-mode landing is a hub any more)
const REG = new Map(registry().map((s) => [s.key, s]));
const label = (k) => REG.get(k)?.label ?? k;
/** The navigation modes to run (case navigator): each pass signs its personas in with that mode. */
const NAVS = (opt("nav") || "modules").split(",").map((s) => s.trim()).filter((x) => x === "modules" || x === "case");
if (!NAVS.length) { console.error("--nav must name modules and / or case"); process.exit(2); }
/** The stage map (case-stages.ts, dependency-free) for the case pass's framing assertion. */
const STM = await stageMap();
/** The mode of the pass running now (sessions and the landing assertion read it). */
let NAV = NAVS[0];

/* ============================================================ read-only gateway lookups */

async function get(p) {
  try {
    const r = await fetch(GW + p, { headers: { "X-Actor": "demo.user" } });
    if (!r.ok) return null;
    const t = await r.text();
    return t ? JSON.parse(t) : null;
  } catch { return null; }
}
const list = (d) => (Array.isArray(d) ? d : Array.isArray(d?.content) ? d.content : []);
/** Map with bounded concurrency, stopping early once `stop(result)` is true. */
async function scan(items, fn, { conc = 8, stop } = {}) {
  const out = [];
  let i = 0, done = false;
  await Promise.all(Array.from({ length: conc }, async () => {
    while (!done && i < items.length) {
      const idx = i++;
      const r = await fn(items[idx]);
      if (r != null) { out.push([idx, r]); if (stop && stop(r)) done = true; }
    }
  }));
  return out.sort((a, b) => a[0] - b[0]).map((x) => x[1]);
}

async function discover() {
  const fx = (() => { try { return JSON.parse(fs.readFileSync(FIXTURES, "utf8")); } catch { return null; } })();
  const deals = list(await get("/origination/api/applications"));
  const byRef = new Map(deals.map((d) => [d.reference, d]));
  const sanctioned = deals.filter((d) => SANCTIONED.has(String(d.status || "").toUpperCase()));
  const pick = (r) => (r && byRef.has(r) ? r : undefined);
  const sample = pick(process.env.E2E_SAMPLE_REF) || (byRef.get(fx?.sampleRef) && SANCTIONED.has(byRef.get(fx.sampleRef).status) ? fx.sampleRef : undefined)
    || sanctioned[0]?.reference;
  const synd = list(await get("/origination/api/syndication/deals")).map((s) => s.reference ?? s.applicationReference).filter(Boolean);
  const syndRef = synd.includes(sample) ? sample : synd[0];
  // A pending committee-mode decision (Cockpit shows the Committee Room only for one).
  const [comm] = await scan(deals.filter((d) => d.status !== "WITHDRAWN"), async (d) => {
    const x = await get(`/decision/api/decisions/${d.reference}`);
    return x && x.committeeMode && x.status !== "DECIDED" ? d.reference : null;
  }, { stop: () => true });
  // A deal with a CONFIRMED generated document (Doc Generation shows the Execution link on it),
  // preferring one that also has an execution package.
  const pkgs = list(await get("/decision/api/execution/packages"));
  const docCands = [...new Set([...pkgs.map((p) => p.subjectRef), sample, ...sanctioned.map((d) => d.reference)].filter(Boolean))];
  const [docs] = await scan(docCands, async (ref) => {
    const ds = list(await get(`/decision/api/docs/applications/${ref}`));
    const c = ds.find((d) => d.status === "CONFIRMED") ?? null;
    return c ? { ref, docId: c.id, pkg: pkgs.find((p) => p.subjectRef === ref)?.execRef ?? null } : null;
  }, { conc: 1, stop: () => true });
  // A sanctioned deal with a RELEASED drawdown (Disbursement shows its Limits link only then).
  const [disb] = await scan(sanctioned.map((d) => d.reference), async (ref) => {
    const h = list(await get(`/decision/api/disbursement/${ref}`));
    return h.some((x) => x.status === "RELEASED") ? ref : null;
  }, { stop: () => true });
  // A deal with no spread, no rating and no decision (the "not spread / not rated / not routed" findings).
  const [bare] = await scan(deals.filter((d) => d.status === "INTAKE").map((d) => d.reference), async (ref) => {
    const [an, rk, dc] = await Promise.all([get(`/origination/api/applications/${ref}/analysis`), get(`/risk/api/risk/${ref}`), get(`/decision/api/decisions/${ref}`)]);
    return (!an || !(an.periods || []).length) && !rk?.rating && !dc ? ref : null;
  }, { stop: () => true });
  const srm = list(await get("/decision/api/srm/reviews")).find((r) => r.notingRef) ?? null;
  const groupRows = list(await get("/counterparty/api/initiation/groups"));
  const groups = groupRows.map((g) => g.reference).filter(Boolean);
  const groupName = new Map(groupRows.map((g) => [g.reference, g.name ?? g.reference]));
  // A group member's deal whose Group-consolidated projection actually consolidates (not SOLO, not
  // refused for lack of financials) — the consolidated tab links back to Groups / Global Cash-flow
  // only then.
  const latestDeal = (cpRef) => deals.filter((d) => d.counterpartyRef === cpRef)
    .sort((a, b) => String(b.createdAt ?? "").localeCompare(String(a.createdAt ?? "")))[0]?.reference;
  const [consol] = await scan(groups, async (g) => {
    const ex = await get(`/counterparty/api/initiation/groups/by-reference/${g}/exposure`);
    for (const m of list(ex?.members)) {
      const ref = latestDeal(m.reference);
      if (!ref) continue;
      const c = await get(`/risk/api/risk/${ref}/projection/consolidated`);
      if (c && c.groupReference && String(c.status ?? "").toUpperCase() !== "SOLO") return { ref, group: c.groupReference };
    }
    return null;
  }, { conc: 1, stop: () => true });
  // A group with a Global Cash-flow run (the page links consolidated projections only under a run),
  // with one member's latest deal to make active.
  const [gcf] = await scan(groups, async (g) => {
    if (!list(await get(`/portfolio/api/portfolio/global-cashflow?groupReference=${encodeURIComponent(g)}`)).length) return null;
    const ex = await get(`/counterparty/api/initiation/groups/by-reference/${g}/exposure`);
    const ref = list(ex?.members).map((m) => latestDeal(m.reference)).find(Boolean);
    return ref ? { group: g, ref } : null;
  }, { conc: 1, stop: () => true });
  const cpOf = (r) => byRef.get(r)?.counterpartyRef ?? null;
  const sampleCp = cpOf(sample);
  // A DIFFERENT counterparty, set explicitly before the counterparty-module chains, so a link that
  // drops the deal's counterparty lands on the wrong one instead of passing by accident.
  const otherCp = [fx?.usd?.counterpartyRef, ...deals.map((d) => d.counterpartyRef)].find((c) => c && c !== sampleCp) ?? null;
  // An OPEN / IN_PROGRESS perfection case on a real deal: My Workspace lists every open case, but the
  // perfection suite creates its cases on placeholder refs (PERF-APP-* / PERF-GATE-*), and a fresh
  // regression database may hold no case on an HLX deal at all — that is a data condition, not a defect.
  const perfOnDeal = list(await get("/decision/api/perfection/cases"))
    .find((c) => ["OPEN", "IN_PROGRESS"].includes(String(c.status || "").toUpperCase()) && byRef.has(c.applicationRef)) ?? null;
  // An open collections case ASSIGNED to credit.officer on a real deal: My Workspace lists only the reader's own
  // cases, and no suite assigns one (assignment is a person's act on the Deal Workspace), so a fresh regression
  // database holds none — a data condition, not a defect. The Portfolio Dashboard chain covers the link itself.
  const collMine = list(await get("/decision/api/collections"))
    .find((c) => String(c.assignedTo || "").toLowerCase() === "credit.officer"
      && !["CURED", "WRITTEN_OFF", "CLOSED"].includes(String(c.status || "").toUpperCase()) && byRef.has(c.applicationReference)) ?? null;
  return { fx, deals, byRef, cpOf, sample, sampleCp, otherCp, syndRef, comm, docs, disb, bare, srm, groups, groupName, consol, gcf, perfOnDeal, collMine };
}

/* ============================================================ browser plumbing */

const sessions = new Map();
let browser;
/** Every non-GET API request the BROWSER sent (sign-in excepted), so the report proves the sweep wrote nothing. */
const browserWrites = [];
async function session(actor) {
  const sk = `${actor}|${NAV}`;   // one signed-in browser context per persona AND navigation mode
  if (sessions.has(sk)) return sessions.get(sk);
  let page;
  if (!browser) { const l = await launch(); browser = l.browser; page = l.page; await l.context.close().catch(() => {}); }
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await context.addInitScript(() => {
    // Record every URL the shell writes, so the EMITTED navigation can be asserted even after the
    // landing consumes its focus and canonicalises the hash (focus is one-shot, contract §2.6).
    window.__navlog = [];
    for (const k of ["pushState", "replaceState"]) {
      const orig = history[k].bind(history);
      history[k] = (s, t, u) => { try { window.__navlog.push({ k, u: String(u ?? "") }); } catch { /* ignore */ } return orig(s, t, u); };
    }
    window.addEventListener("hashchange", () => window.__navlog.push({ k: "hashchange", u: location.hash }));
  });
  // The notification bell marks an item READ when it is opened; answer that write locally so the
  // sweep never changes the shared stack (it asserts navigation only).
  await context.route(/\/api\/notifications\/\d+\/read(\?|$)/, (route) =>
    (route.request().method() === "GET" ? route.continue() : route.fulfill({ status: 200, contentType: "application/json", body: "{}" })));
  page = await context.newPage();
  page.on("request", (r) => {
    const m = r.method();
    if (m === "GET" || m === "HEAD" || m === "OPTIONS" || !/\/api\//.test(r.url()) || /\/auth\/(login|token)/.test(r.url())) return;
    browserWrites.push({ actor, nav: NAV, method: m, url: r.url().replace(/^https?:\/\/[^/]+/, ""), stubbed: /\/api\/notifications\/\d+\/read/.test(r.url()) });
  });
  await login(page, actor, { nav: NAV });
  const s = { actor, page, nav: NAV };
  sessions.set(sk, s);
  return s;
}

function parseRoute(u) {
  const i = String(u ?? "").indexOf("#");
  const h = i < 0 ? "" : String(u).slice(i + 1);
  if (!h.startsWith("/")) return null;
  const [p, q = ""] = h.slice(1).split("?");
  const segs = p.split("/").filter(Boolean).map((s) => { try { return decodeURIComponent(s); } catch { return s; } });
  const sp = new URLSearchParams(q);
  return { view: segs[0], ref: segs[1] ?? null, filter: sp.get("filter"), focus: sp.get("focus"), cp: sp.get("cp") };
}
const fmtRoute = (r) => (r ? `#/${r.view}${r.ref ? "/" + r.ref : ""}${["filter", "focus", "cp"].filter((k) => r[k]).map((k, i) => `${i ? "&" : "?"}${k}=${r[k]}`).join("")}` : "∅");

/** Wait for the landing: `view` is a key, or a RegExp over keys (a case-mode jump to the case's active stage hub). */
async function waitView(page, view, timeout = 20000) {
  const src = view instanceof RegExp ? view.source : null;
  await page.waitForFunction(({ v, src }) => {
    const got = document.querySelector(".content")?.getAttribute("data-view") ?? "";
    return (src ? new RegExp(src).test(got) : got === v) && !!document.querySelector(".content .page-header h1");
  }, { v: src ? null : view, src }, { timeout });
}

/** Close any dialog a previous chain left open (it would intercept the next click). */
async function closeDialogs(page) {
  for (let i = 0; i < 3; i++) {
    if (!(await page.locator('[role="dialog"]:visible').count())) return;
    await page.keyboard.press("Escape");
    await page.waitForTimeout(250);
  }
  const b = page.locator('[role="dialog"]:visible button').filter({ hasText: /^(Cancel|Close|×)$/ }).first();
  if (await b.count()) await b.click().catch(() => {});
}

/** Open a SOURCE screen by deep link (forcing a hashchange even when the hash is already there). */
async function open(page, hash) {
  await closeDialogs(page);
  const r = parseRoute(hash);
  const cur = await page.evaluate(() => location.hash);
  if (cur === hash) { await page.goto(`${BASE}/#/home`, { waitUntil: "domcontentloaded" }); await waitView(page, "home").catch(() => {}); }
  await page.goto(`${BASE}/${hash}`, { waitUntil: "domcontentloaded" });
  await waitView(page, r.view);
}

/**
 * Find (and tag) the link a user would click: an <a href="#/…"> inside `scope` whose DECODED href
 * matches `href` and whose text matches `text`. Polls until it renders (data loads) or times out.
 */
async function findLink(page, { href, text, scope = ".content", nth = 0, timeout = 12000, frame = false }) {
  try {
    lastPick = null;
    const h = await page.waitForFunction(({ hs, hf, ts, tf, scope, nth, frame }) => {
      document.querySelectorAll("[data-chain-pick]").forEach((e) => e.removeAttribute("data-chain-pick"));
      const hre = new RegExp(hs, hf); const tre = ts ? new RegExp(ts, tf) : null;
      const dec = (s) => { try { return decodeURIComponent(s); } catch { return s; } };
      // Never the case frame's own links (its stage bar, stage tabs [data-case-nav], next action, head) nor the
      // module-mode workbench tab strip's (.content > .wb-tabs, workbench-tabs.tsx): a chain tests the PAGE's link,
      // and the shell's navigation above the page would otherwise answer the same href first. A chain's
      // `caseLink` may name a link the frame itself carries in case mode (`frame: true`, e.g. the head's Customer-360).
      const pageLink = (a) => frame || !a.closest("[data-case-nav], .content > .case-frame, .content > .wb-tabs");
      const all = Array.from(document.querySelectorAll(`${scope} a[href^="#/"]`)).filter((a) => {
        const r = a.getBoundingClientRect();
        return pageLink(a) && (r.width > 0 || r.height > 0) && hre.test(dec(a.getAttribute("href") || "")) && (!tre || tre.test((a.textContent || "").trim()));
      });
      const a = all[nth];
      if (!a) return null;
      a.setAttribute("data-chain-pick", "1");
      const raw = a.getAttribute("href") || "";
      const same = Array.from(document.querySelectorAll(`${scope} a`)).filter((x) => pageLink(x) && x.getAttribute("href") === raw);
      return { href: dec(raw), raw, scope, frame, idx: Math.max(0, same.indexOf(a)), text: (a.textContent || "").trim().slice(0, 60) };
    }, { hs: href.source, hf: href.flags, ts: text?.source, tf: text?.flags, scope, nth, frame }, { timeout });
    lastPick = await h.jsonValue();
    return lastPick;
  } catch { return null; }
}

async function navMark(page) { return page.evaluate(() => window.__navlog.length); }

/**
 * Click the tagged link as a user would. If something covers it (Playwright's actionability check
 * times out), dispatch the click on the link itself so the chain is still asserted, and record the
 * reason — the chain then FAILS with it as a usability finding.
 */
let clickNote = null;
let lastPick = null;
async function clickPick(page, sel = '[data-chain-pick="1"]') {
  // A tagged node can be replaced by a re-render; fall back to the same href (re-resolved).
  const loc = async () => ((await page.locator(sel).count()) || !lastPick
    ? page.locator(sel).first()
    : page.locator(`${lastPick.scope} a[href="${lastPick.raw.replace(/"/g, '\\"')}"]${lastPick.frame ? "" : ":not([data-case-nav] a):not(.content > .case-frame a)"}`).nth(lastPick.idx));
  try { await (await loc()).click({ timeout: 6000 }); return null; }
  catch (e) {
    const msg = String(e?.message ?? e);
    const why = (msg.match(/(<[^>]+> (?:from <[^>]+> subtree )?intercepts pointer events|element is not visible|element is outside of the viewport|element is not stable|element was detached from the DOM)/) || [])[1] ?? "not clickable";
    if (/detached/.test(why)) { await (await loc()).click({ timeout: 6000 }); return null; }
    await (await loc()).dispatchEvent("click", { button: 0 }, { timeout: 6000 });
    clickNote = `link not clickable (${why.slice(0, 140)}) — clicked by dispatch`;
    return clickNote;
  }
}

async function landingState(page, mark) {
  return page.evaluate((mark) => {
    const c = document.querySelector(".content");
    return {
      view: c?.getAttribute("data-view") ?? null,
      h1: Array.from(document.querySelectorAll(".content .page-header h1")).map((h) => (h.textContent || "").trim()),
      hash: location.hash,
      deal: document.querySelector(".content .deal-bar")?.getAttribute("data-deal") ?? null,
      cp: document.querySelector(".content .cp-bar")?.getAttribute("data-cp") ?? null,
      chip: document.querySelector(".deal-chip")?.getAttribute("href") ?? null,
      log: window.__navlog.slice(mark).filter((e) => e.k !== "hashchange").map((e) => e.u),
      notFound: Array.from(document.querySelectorAll(".content .notice, .content [class*=notice]"))
        .map((n) => (n.textContent || "").trim()).find((t) => /Record .{1,80} not found/.test(t)) ?? null,
      // the case navigator: the frame (if any), the active deal and the explicit counterparty the shell holds
      frame: (() => { const f = document.querySelector(".content > .case-frame"); return f ? { stage: f.getAttribute("data-stage"), ref: f.getAttribute("data-ref") } : null; })(),
      navMode: document.querySelector(".nav")?.getAttribute("data-nav-mode") ?? null,
      activeRef: (() => { try { return sessionStorage.getItem("helix.ref") || null; } catch { return null; } })(),
      activeCp: (() => { try { return sessionStorage.getItem("helix.cp") || null; } catch { return null; } })(),
    };
  }, mark);
}

/**
 * The framing rule (contract §2.3 / §12.1), re-stated here: in case mode a stage screen (a stage tab, an embed or a
 * case-wide screen) is framed when a deal is active and — on a counterparty-scoped screen — the explicit counterparty
 * is unset or is the active deal's; nothing else is framed, and nothing at all in module mode (the stage hubs that once
 * framed a module-mode route are retired). → null (as expected) or the error.
 */
function framingError(st, cpOf) {
  const view = st.view;
  const place = STM.journeyOf(view);
  const counterpartyScoped = REG.get(view)?.context === "counterparty";
  const cpMatches = !counterpartyScoped || !st.activeCp || st.activeCp === cpOf(st.activeRef);
  const want = !!st.activeRef && view !== "notfound" && view !== "portal"
    && st.navMode === "case" && STM.isStageKey(place) && cpMatches;
  if (!want) return st.frame ? `landing should be unframed (${place ?? "no journey place"}${counterpartyScoped && !cpMatches ? ", another counterparty" : ""}), got frame ${st.frame.stage}` : null;
  if (!st.frame) return `landing should be framed in ${STM.CASE_WIDE.has(view) ? "a stage" : STM.stageOf(view)} (deal ${st.activeRef}), got no frame`;
  if (st.frame.ref !== st.activeRef) return `frame data-ref ${st.frame.ref} is not the active deal ${st.activeRef}`;
  if (!STM.CASE_WIDE.has(view) && st.frame.stage !== STM.stageOf(view)) return `frame data-stage ${st.frame.stage}, expected ${STM.stageOf(view)}`;
  return null;
}

/* ---- selection checks: run in the page, polled until true or SETTLE ms ---------------------- */

const SEL = {
  /** a tr.is-selected inside `within` (default .content) whose text includes token (if given) */
  row: (token, within) => ({ kind: "row", token: token == null ? null : String(token), within: within ?? ".content" }),
  /** the aria-selected tab is `name` */
  tab: (name) => ({ kind: "tab", name }),
  /** element #id scrolled into the viewport */
  inView: (id) => ({ kind: "inview", id }),
  /** .content text includes token */
  text: (token) => ({ kind: "text", token: String(token) }),
  /** an open dialog whose text matches */
  dialog: (re) => ({ kind: "dialog", s: re.source, f: re.flags }),
  /** the labelled EntityPicker (label matches) shows token as its selected value */
  picker: (labelRe, token) => ({ kind: "picker", ls: labelRe.source, lf: labelRe.flags, token: String(token) }),
  /** an <input>/<select> in .content shows value token, or the text includes it */
  value: (token) => ({ kind: "value", token: String(token) }),
  all: (...xs) => ({ kind: "all", xs }),
};

async function checkSelected(page, sel) {
  if (!sel) return { ok: true };
  const fn = (s) => {
    const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const one = (s) => {
      const content = document.querySelector(".content");
      if (s.kind === "row") {
        const rows = Array.from(document.querySelectorAll(`${s.within} tr.is-selected`)).filter(vis);
        return rows.some((tr) => !s.token || (tr.textContent || "").includes(s.token));
      }
      if (s.kind === "tab") {
        const t = document.querySelector('.content [role="tab"][aria-selected="true"]');
        return !!t && (t.id === `tab-${s.name}` || (t.textContent || "").toLowerCase().replace(/[^a-z]/g, "").includes(s.name.toLowerCase().replace(/[^a-z]/g, "")));
      }
      if (s.kind === "inview") {
        const el = document.getElementById(s.id);
        if (!el) return false;
        const r = el.getBoundingClientRect();
        return r.top < innerHeight * 0.6 && r.bottom > 60;
      }
      if (s.kind === "text") return (content?.innerText || "").includes(s.token);
      if (s.kind === "dialog") {
        const d = Array.from(document.querySelectorAll('[role="dialog"]')).find(vis);
        return !!d && new RegExp(s.s, s.f).test(d.innerText || "");
      }
      if (s.kind === "value") {
        const ins = Array.from(document.querySelectorAll(".content input, .content select, [role=dialog] select, [role=dialog] input"));
        if (ins.some((i) => (i.value || "").includes(s.token) || (i.tagName === "SELECT" && (i.selectedOptions?.[0]?.textContent || "").includes(s.token)))) return true;
        return false;
      }
      if (s.kind === "picker") {
        return Array.from(document.querySelectorAll(".content .entity-picker")).some((p) =>
          new RegExp(s.ls, s.lf).test(p.querySelector(".entity-picker-label")?.textContent || "")
          && (p.querySelector(".entity-picker-value-label")?.textContent || "").includes(s.token));
      }
      if (s.kind === "all") return s.xs.every(one);
      return false;
    };
    return one(s);
  };
  // True at some instant is not enough: a list that pre-filters once its context loads can show the
  // focused row for a moment and then drop it. Require it to still hold once the page is quiet.
  try { await page.waitForFunction(fn, sel, { timeout: SETTLE }); }
  catch { return { ok: false }; }
  await page.waitForLoadState("networkidle", { timeout: 4000 }).catch(() => {});
  await page.waitForTimeout(1500);
  return { ok: await page.evaluate(fn, sel), transient: true };
}
const selDesc = (s) => !s ? "" : s.kind === "all" ? s.xs.map(selDesc).join(" + ")
  : s.kind === "row" ? `tr.is-selected${s.token ? ` containing "${s.token}"` : ""}${s.within !== ".content" ? ` in ${s.within}` : ""}`
  : s.kind === "tab" ? `tab "${s.name}" aria-selected` : s.kind === "inview" ? `#${s.id} scrolled into view`
  : s.kind === "picker" ? `picker /${s.ls}/ shows "${s.token}"` : s.kind === "text" ? `text "${s.token}"` : s.kind === "dialog" ? `dialog /${s.s}/` : s.kind === "value" ? `field shows "${s.token}"` : s.kind;

/* ============================================================ the chain runner */

const results = [];
function record(c, status, detail, extra = {}) {
  results.push({ id: c.id, group: c.group, nav: NAV, status, detail, ...extra });
  const line = `${status.padEnd(4)}  ${NAVS.length > 1 || NAV !== "modules" ? `[${NAV}] ` : ""}${c.id}${detail ? `  — ${detail}` : ""}`;
  console.log(line);
}

/**
 * c = {
 *   id, group, actor = "demo.user",
 *   setup?: async (page) => {},          // e.g. make a deal / counterparty active first
 *   from: "#/…",                         // the SOURCE screen (deep link)
 *   link?: {href: RegExp, text?: RegExp, scope?, nth?}   // the NavLink / SubjectLink to click
 *   act?: async (page) => meta|null      // OR a custom click (row, KPI tile, tab then link)
 *   skipIf?: "reason"                    // no subject on this stack → SKIP
 *   expect: (hrefRoute, meta) => ({ view, ref?, filter?, focus?, cp?, deal?, cpBar?, chipDeal?, select? })
 *     ref/filter/focus/cp: string → must equal; RegExp → must match; null → must be absent
 *     deal / cpBar: the landing's .deal-bar[data-deal] / .cp-bar[data-cp]; chipDeal: topbar chip's deal
 *   hint?: "file(s) owning the link / landing"
 * }
 */
async function runChain(c) {
  if (c.skipIf) { record(c, "SKIP", c.skipIf); return; }
  let page;
  clickNote = null;
  try {
    ({ page } = await session(c.actor ?? "demo.user"));
    if (c.setup) await c.setup(page);
    const from = typeof c.from === "function" ? c.from() : c.from;
    if (!from) { record(c, "SKIP", "no source subject"); return; }
    c.from = from;
    await open(page, from);
    let meta = null;
    let mark;
    if (c.act) {
      mark = await navMark(page);
      meta = await c.act(page);
      if (!meta) { record(c, c.absentIsSkip ? "SKIP" : "FAIL", c.absentIsSkip ? c.absentIsSkip : `no ${c.actDesc ?? "control"} on ${c.from}`, { hint: c.hint }); return; }
    } else {
      // case pass: a chain whose link moves to the case frame in case mode names it as `caseLink` (frame: true)
      const spec = NAV === "case" && c.caseLink ? c.caseLink : c.link;
      meta = await findLink(page, spec);
      if (!meta) {
        const why = `no link ${spec.text ? `“${spec.text.source}” ` : ""}matching ${spec.href.source} on ${c.from}${spec.frame ? " (case frame)" : ""}`;
        record(c, c.absentIsSkip ? "SKIP" : "FAIL", c.absentIsSkip ? `${c.absentIsSkip} (${why})` : why, { hint: c.hint });
        return;
      }
      mark = await navMark(page);
      await clickPick(page);
    }
    const hrefRoute = meta.href ? parseRoute(meta.href) : null;
    const exp = c.expect(hrefRoute, meta);
    const errs = [];
    try { await waitView(page, exp.view, 15000); } catch { /* reported below */ }
    const sel = await checkSelected(page, exp.select);
    const st = await landingState(page, mark);
    const viewIs = (v) => (exp.view instanceof RegExp ? exp.view.test(v ?? "") : v === exp.view);
    const emitted = parseRoute(st.log.find((u) => viewIs(parseRoute(u)?.view)) ?? st.log[0] ?? st.hash);
    const cmp = (what, want, got) => {
      if (want === undefined) return;
      if (want === null) { if (got) errs.push(`${what} should be absent, got "${got}"`); return; }
      if (want instanceof RegExp ? !want.test(got ?? "") : want !== got) errs.push(`${what} expected ${want instanceof RegExp ? want : `"${want}"`}, got "${got ?? ""}"`);
    };
    cmp("landing view", exp.view, st.view);
    if (viewIs(st.view)) {
      if (st.h1.length !== 1 || st.h1[0] !== label(st.view)) errs.push(`h1 expected ["${label(st.view)}"], got ${JSON.stringify(st.h1)}`);
    }
    cmp("emitted view", exp.view, emitted?.view);
    cmp("emitted deal ref", exp.ref, emitted?.ref ?? null);
    cmp("emitted filter", exp.filter, emitted?.filter ?? null);
    cmp("emitted focus", exp.focus, emitted?.focus ?? null);
    cmp("emitted cp", exp.cp, emitted?.cp ?? null);
    cmp("data-deal", exp.deal, st.deal);
    cmp("data-cp", exp.cpBar, st.cp);
    if (exp.chipDeal !== undefined) cmp("topbar deal chip", exp.chipDeal, parseRoute(st.chip)?.ref ?? null);
    if (exp.select && !sel.ok) errs.push(`not selected${sel.transient ? " (shown, then dropped once the page settled)" : ""}: ${selDesc(exp.select)}`);
    if (st.notFound) errs.push(`landing says "${st.notFound.slice(0, 80)}"`);
    // case pass: the landing is framed exactly when the framing rule says so, in stageOf(view)
    if (NAV === "case") { const fe = framingError(st, S.cpOf); if (fe) errs.push(fe); }
    if (clickNote) errs.push(clickNote);
    const extra = { link: meta.href ?? null, linkText: meta.text ?? null, emitted: fmtRoute(emitted), landed: st.hash, hint: c.hint, frame: st.frame?.stage ?? null };
    if (errs.length) record(c, "FAIL", `${errs.join("; ")} [link ${meta.href ?? meta.text}]`, extra);
    else record(c, "PASS", `${meta.href ?? meta.text} → ${st.hash}${exp.select ? ` (${selDesc(exp.select)})` : ""}`, extra);
  } catch (e) {
    record(c, "FAIL", `error: ${String(e?.message ?? e).split("\n")[0].slice(0, 200)}`, { hint: c.hint });
  }
}

/* ---- custom acts ------------------------------------------------------------------------------ */

/** Click the first clickable row (tr.rowlink) of a table whose header row matches `head`; returns
 *  {text: row text, refs: HLX refs in the row}. */
async function clickRow(page, { head, rowText, within = ".content", avoidLinks = true }) {
  try {
    await page.waitForFunction(({ hs, rs, within }) => {
      document.querySelectorAll("[data-chain-pick]").forEach((e) => e.removeAttribute("data-chain-pick"));
      const tables = Array.from(document.querySelectorAll(`${within} table`)).filter((t) => !hs || new RegExp(hs, "i").test(t.querySelector("thead")?.textContent || ""));
      for (const t of tables) {
        const tr = Array.from(t.querySelectorAll("tbody tr.rowlink")).find((r) => !rs || new RegExp(rs).test(r.textContent || ""));
        if (tr) { tr.setAttribute("data-chain-pick", "1"); return true; }
      }
      return false;
    }, { hs: head?.source, rs: rowText?.source, within }, { timeout: 15000 });
  } catch { return null; }
  const meta = await page.evaluate(() => {
    const tr = document.querySelector('[data-chain-pick="1"]');
    const t = tr?.textContent || "";
    return { text: t.trim().slice(0, 80), refs: t.match(/HLX-\d{4}-[A-Z0-9]{6}/g) || [], cps: t.match(/CP-[A-Z0-9]{8}/g) || [] };
  });
  // Click a cell that is not itself a link, so the ROW's handler is what navigates.
  const cell = await page.evaluateHandle((avoid) => {
    const tr = document.querySelector('[data-chain-pick="1"]');
    const tds = Array.from(tr.querySelectorAll("td"));
    return (avoid ? tds.find((td) => !td.querySelector("a, button, input, select")) : null) ?? tds[0] ?? tr;
  }, avoidLinks);
  await cell.asElement().click();
  return meta;
}

/** Click a KPI tile (.stat-click) whose label matches. */
async function clickStat(page, re) {
  const loc = page.locator(".content .stat-click").filter({ hasText: re }).first();
  try { await loc.waitFor({ state: "visible", timeout: 15000 }); } catch { return null; }
  const text = ((await loc.textContent()) || "").trim().slice(0, 60);
  await loc.click();
  return { text };
}

/* ============================================================ the chains */

function chains(S) {
  const { sample: SAMPLE, sampleCp: CPS, otherCp: OTHER, syndRef: SYN, comm: COMM, docs: DOCS, disb: DISB, bare: BARE, srm: SRM, cpOf } = S;
  const out = [];
  const add = (c) => out.push(c);
  const R = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const need = (cond, why) => (cond ? undefined : why);
  /** Make `ref` the active deal (and, optionally, an unrelated counterparty explicit). */
  const activate = (ref, cp) => async (page) => {
    if (ref) await open(page, `#/workspace/${ref}`);
    if (cp) await open(page, `#/counterparties?cp=${cp}`);
  };
  const dealOf = (r) => r?.ref ?? undefined;

  /* ---------------- KPI / drill → filtered list (contract §2.5, §2.9) ---------------- */
  add({ id: "drill · Portfolio Dashboard KPI 'Booked exposures' → Exposures filter=all", group: "drill",
    setup: activate(SAMPLE), from: "#/dashboard", actDesc: "KPI tile 'Booked exposures'",
    act: (p) => clickStat(p, /Booked exposures/), hint: "pages/Dashboard.tsx drill() · pages/Exposures.tsx useFilter",
    expect: () => ({ view: "exposures", ref: null, filter: "all", focus: null, chipDeal: SAMPLE }) });
  add({ id: "drill · Portfolio Dashboard staging row → Exposures filter=stage:<S>", group: "drill",
    setup: activate(SAMPLE), from: "#/dashboard", actDesc: "IRAC staging row",
    act: (p) => clickRow(p, { within: "#dash-staging" }), hint: "pages/Dashboard.tsx StagingTable · pages/Exposures.tsx",
    expect: () => ({ view: "exposures", ref: null, filter: /^stage:STAGE_?\d$/, chipDeal: SAMPLE, select: SEL.all(SEL.text("ECL stage: "), SEL.text(" exposures")) }) });
  add({ id: "drill · Book MIS segment row → Exposures filter=segment:<S>", group: "drill",
    setup: activate(SAMPLE), from: "#/mis", actDesc: "segment distribution row",
    act: (p) => clickRow(p, { head: /segment/i }), hint: "pages/Mis.tsx drill() · pages/BookShared.tsx DistTable",
    expect: (_r, m) => { const seg = (m.text.match(/^[A-Z_]+/) || [""])[0]; return { view: "exposures", ref: null, filter: seg ? `segment:${seg}` : /^segment:/, chipDeal: SAMPLE, select: SEL.text(" exposures") }; } });
  add({ id: "drill · Customer-360 → Exposures filter=counterparty:<cp>", group: "drill",
    skipIf: need(SAMPLE && CPS, "no sanctioned deal with a counterparty"),
    from: `#/customer360/${SAMPLE}`, link: { href: new RegExp(`^#/exposures\\?filter=counterparty:${R(CPS ?? "")}$`) },
    hint: "pages/Customer360.tsx", expect: () => ({ view: "exposures", ref: null, filter: `counterparty:${CPS}`, select: SEL.text(CPS) }) });
  add({ id: "row · Exposures row → Customer-360 of that deal", group: "drill",
    from: "#/exposures", actDesc: "exposure row", act: (p) => clickRow(p, { rowText: /HLX-\d{4}-/ }),
    hint: "pages/Exposures.tsx onRowClick", expect: (_r, m) => ({ view: "customer360", ref: m.refs[0], deal: m.refs[0] }) });

  /* ---------------- §13.3 Counterparty ↔ Deals ↔ Customer-360 ↔ Limits ---------------- */
  const cpGuard = need(CPS, "no sanctioned deal with a counterparty");
  add({ id: "§13.3 Counterparty → Deals (counterparty: filter)", group: "13.3 counterparty", skipIf: cpGuard,
    from: `#/counterparties?cp=${CPS}`, link: { href: new RegExp(`^#/deals\\?filter=counterparty:${R(CPS ?? "")}$`) }, hint: "pages/Counterparties.tsx · pages/Deals.tsx",
    expect: () => ({ view: "deals", ref: null, filter: `counterparty:${CPS}`, focus: null, select: SEL.all(SEL.text("Showing deals for"), SEL.text(CPS)) }) });
  add({ id: "§13.3 Counterparty → '+ New deal for this counterparty' (Deals modal, prefilled)", group: "13.3 counterparty", skipIf: cpGuard,
    from: `#/counterparties?cp=${CPS}`, link: { href: /^#\/deals\?filter=counterparty:[^&]+&focus=create$/, text: /New deal for this counterparty/ }, hint: "pages/Counterparties.tsx · pages/Deals.tsx useFocus('create')",
    expect: () => ({ view: "deals", filter: `counterparty:${CPS}`, focus: "create",
      select: SEL.all(SEL.dialog(/New deal/), SEL.value(S.byRef.get(SAMPLE)?.counterpartyName ?? CPS)) }) });
  add({ id: "§13.3 Deals (counterparty filter) → Counterparty", group: "13.3 counterparty", skipIf: cpGuard,
    from: `#/deals?filter=counterparty:${CPS}`, link: { href: new RegExp(`^#/counterparties\\?cp=${R(CPS ?? "")}`) },
    hint: "pages/Deals.tsx (the 'Showing deals for' notice renders the counterparty as plain text)",
    expect: () => ({ view: "counterparties", cp: CPS, cpBar: CPS }) });
  // docs/NAV-REDESIGN.md §2.3: module mode opens the Deal Workspace; case mode opens the CASE at its active stage —
  // on that stage's landing, or the tab its next action targets there (which stage and tab is case_nav's oracle check;
  // the stage hubs are retired) — here, a screen of a stage of the same deal, framed (the case head names the deal; a
  // counterparty-scoped landing such as the Limits tree keeps the deal out of its URL, so only the frame is asserted).
  add({ id: "§13.3 Deals row → the deal (Deal Workspace · case mode: its active stage's landing)", group: "13.3 counterparty", skipIf: cpGuard,
    from: `#/deals?filter=counterparty:${CPS}`, actDesc: "deal row", act: (p) => clickRow(p, { rowText: new RegExp(R(SAMPLE ?? "")) }),
    hint: "pages/Deals.tsx onRowClick → ctx.openCase",
    expect: () => (NAV === "case" ? { view: new RegExp(`^(${STM.stageMappedKeys().join("|")})$`), deal: SAMPLE }
      : { view: "workspace", ref: SAMPLE, deal: SAMPLE }) });
  add({ id: "§13.3 Deals → Customer-360", group: "13.3 counterparty", skipIf: cpGuard,
    from: `#/deals?filter=counterparty:${CPS}`, link: { href: /^#\/customer360/ },
    hint: "pages/Deals.tsx (no Customer-360 link; reachable only via the Deal Workspace)", expect: (r) => ({ view: "customer360", deal: r.ref }) });
  // The page's Customer-360 link names the ACTIVE deal: set it here, so the chain never inherits whichever deal the
  // previous chain left active (it used to fail whenever "Deals → Customer-360" opened another deal of this counterparty).
  add({ id: "§13.3 Counterparty → Customer-360", group: "13.3 counterparty", skipIf: cpGuard, setup: activate(SAMPLE),
    from: `#/counterparties?cp=${CPS}`, link: { href: /^#\/customer360\/HLX-/, text: /Customer-360/ }, hint: "pages/Counterparties.tsx",
    expect: (r) => ({ view: "customer360", ref: /^HLX-/, deal: r.ref, select: SEL.text(cpOf(r.ref) === CPS ? CPS : `__${CPS}__ (deal ${r.ref} is not this counterparty's)`) }) });
  add({ id: "§13.3 Customer-360 → Counterparty profile", group: "13.3 counterparty", skipIf: cpGuard,
    from: `#/customer360/${SAMPLE}`, link: { href: new RegExp(`^#/counterparties\\?cp=${R(CPS ?? "")}$`) }, hint: "pages/Customer360.tsx",
    expect: () => ({ view: "counterparties", cp: CPS, cpBar: CPS }) });
  add({ id: "§13.3 Customer-360 → Deals", group: "13.3 counterparty", skipIf: cpGuard,
    from: `#/customer360/${SAMPLE}`, link: { href: /^#\/deals/ },
    hint: "pages/Customer360.tsx (links Exposures/Limits/Counterparty but not the counterparty's Deals)",
    expect: () => ({ view: "deals", filter: `counterparty:${CPS}` }) });
  add({ id: "§13.3 Customer-360 → Limits", group: "13.3 counterparty", skipIf: cpGuard, setup: activate(null, OTHER),
    from: `#/customer360/${SAMPLE}`, link: { href: new RegExp(`^#/limits\\?cp=${R(CPS ?? "")}$`) }, hint: "pages/Customer360.tsx",
    expect: () => ({ view: "limits", cp: CPS, cpBar: CPS }) });
  add({ id: "§13.3 Limits → Customer-360", group: "13.3 counterparty", skipIf: cpGuard, setup: activate(SAMPLE),
    from: `#/limits?cp=${CPS}`, link: { href: /^#\/customer360/ }, hint: "ui.tsx CounterpartyContextBar (Customer-360 link)",
    // In case mode Limits is framed (the counterparty is the deal's): the bar is read-only and Customer-360 sits on
    // the case head instead (contract §2.2 — the head keeps Customer-360 beside the case-wide links: Deal file, Workflow
    // & SLA, Notings).
    caseLink: { href: /^#\/customer360/, text: /^Customer-360$/, scope: ".content > .case-frame .case-head", frame: true },
    expect: () => ({ view: "customer360", deal: SAMPLE }) });
  add({ id: "§13.3 Counterparty → Limits", group: "13.3 counterparty", skipIf: cpGuard,
    from: `#/counterparties?cp=${CPS}`, link: { href: new RegExp(`^#/limits\\?cp=${R(CPS ?? "")}$`) }, hint: "pages/Counterparties.tsx",
    expect: () => ({ view: "limits", cp: CPS, cpBar: CPS }) });
  add({ id: "§13.3 Limits → Counterparty", group: "13.3 counterparty", skipIf: cpGuard,
    from: `#/limits?cp=${CPS}`, link: { href: new RegExp(`^#/counterparties\\?cp=${R(CPS ?? "")}$`), text: /Counterparty profile/ }, hint: "ui.tsx CounterpartyContextBar",
    expect: () => ({ view: "counterparties", cp: CPS, cpBar: CPS }) });
  add({ id: "task · Limits → Deal (the active deal's workspace, or the counterparty's deals)", group: "task-named", skipIf: cpGuard,
    setup: activate(SAMPLE), from: `#/limits?cp=${CPS}`,
    link: { href: new RegExp(`^#/(workspace/${R(SAMPLE ?? "")}|deals\\?filter=counterparty:${R(CPS ?? "")})`) },
    hint: "pages/Limits.tsx (limit nodes carry no deal ref; the page links neither the active deal nor the counterparty's Deals)",
    expect: (r) => (r.view === "workspace" ? { view: "workspace", ref: SAMPLE, deal: SAMPLE } : { view: "deals", filter: `counterparty:${CPS}` }) });

  /* ---------------- §13.3 Groups ↔ Global Cash-flow ↔ Projections tab:consolidated ---------------- */
  // The group comes from the sample counterparty's own "Group …" chip (the first chain); the
  // gateway's first group is the fallback when that chain cannot find one.
  let GRP = S.groups[0] ?? null;
  const G = () => (GRP ? `#/groups?focus=group:${GRP}` : null);
  /** Open `src`, follow its `hop` link by deep link, then click the `target` link found there. */
  const via = (hop, target) => async (p) => {
    const m = await findLink(p, { href: hop });
    if (!m) return null;
    await open(p, m.href);
    let b = null;
    for (const t of [].concat(target)) { b = await findLink(p, { href: t, timeout: b === null ? 12000 : 3000 }); if (b) break; b = undefined; }
    if (!b) return null;
    await clickPick(p);
    return b;
  };
  add({ id: "§13.3 Counterparty → Borrower Groups (group focus)", group: "13.3 groups", skipIf: cpGuard,
    from: `#/counterparties?cp=${CPS}`, link: { href: /^#\/groups(\/[^?]+)?\?focus=group:[\w-]+$/ }, absentIsSkip: "the sample counterparty belongs to no group",
    hint: "pages/Counterparties.tsx · pages/Groups.tsx useFocus('group')",
    expect: (r) => { GRP = r.focus.slice(6); return { view: "groups", focus: r.focus, select: SEL.text(GRP) }; } });
  add({ id: "§13.3 Borrower Groups → Global Cash-flow (group focus)", group: "13.3 groups", skipIf: need(GRP, "no borrower group"),
    from: G, link: { href: /^#\/globalcashflow(\/[^?]+)?\?focus=group:[\w-]+$/ }, hint: "pages/Groups.tsx · pages/GlobalCashflow.tsx useFocus('group')",
    expect: (r) => { const g = r.focus.slice(6); return { view: "globalcashflow", focus: `group:${g}`, select: SEL.picker(/Borrower group/, S.groupName.get(g) ?? g) }; } });
  add({ id: "§13.3 Global Cash-flow → Borrower Groups (group focus)", group: "13.3 groups", skipIf: need(GRP, "no borrower group"),
    from: G, act: via(/^#\/globalcashflow(\/[^?]+)?\?focus=group:[\w-]+$/, /^#\/groups(\/[^?]+)?\?focus=group:[\w-]+$/),
    actDesc: "Borrower Groups link on Global Cash-flow", hint: "pages/GlobalCashflow.tsx · pages/Groups.tsx useFocus('group')",
    expect: (r) => { const g = r.focus.slice(6); return { view: "groups", focus: `group:${g}`, select: SEL.text(g) }; } });
  add({ id: "§13.3 Borrower Groups → Projections tab:consolidated", group: "13.3 groups", skipIf: need(GRP, "no borrower group"),
    from: G, link: { href: /^#\/projections\/HLX-[^?]+\?focus=tab:consolidated$/ }, hint: "pages/Groups.tsx · pages/Projections.tsx useFocus('tab')",
    expect: (r) => ({ view: "projections", ref: r.ref, focus: "tab:consolidated", deal: r.ref, select: SEL.tab("consolidated") }) });
  const CON = S.consol;
  const conGuard = need(CON, "no group member deal whose consolidated projection consolidates (all SOLO / NO_FINANCIALS)");
  add({ id: "§13.3 Projections tab:consolidated → Borrower Groups", group: "13.3 groups", skipIf: conGuard,
    from: `#/projections/${CON?.ref}?focus=tab:consolidated`, link: { href: /^#\/groups(\/[^?]+)?(\?|$)/, text: /Borrower Groups/ },
    hint: "pages/ProjectionDepth.tsx", expect: () => ({ view: "groups", focus: `group:${CON?.group}`, select: SEL.text(CON?.group ?? "") }) });
  add({ id: "§13.3 Projections tab:consolidated → Global Cash-flow (keeps the group)", group: "13.3 groups", skipIf: conGuard,
    from: `#/projections/${CON?.ref}?focus=tab:consolidated`, link: { href: /^#\/globalcashflow/ },
    hint: "pages/ProjectionDepth.tsx (Global Cash-flow chip carries no group focus) · contract §13.4",
    expect: () => ({ view: "globalcashflow", focus: `group:${CON?.group}`, select: SEL.picker(/Borrower group/, S.groupName.get(CON?.group) ?? CON?.group ?? "") }) });
  add({ id: "§13.3 Global Cash-flow → Projections tab:consolidated", group: "13.3 groups",
    skipIf: need(S.gcf, "no borrower group with a Global Cash-flow run"),
    setup: activate(S.gcf?.ref), from: `#/groups?focus=group:${S.gcf?.group}`,
    act: via(/^#\/globalcashflow(\/[^?]+)?\?focus=group:[\w-]+$/, /^#\/projections.*focus=tab:consolidated/),
    actDesc: "consolidated projections link on Global Cash-flow", hint: "pages/GlobalCashflow.tsx (link only under a run, for the ACTIVE deal)",
    expect: () => ({ view: "projections", ref: S.gcf?.ref, deal: S.gcf?.ref, focus: "tab:consolidated", select: SEL.tab("consolidated") }) });

  /* ---------------- §13.3 Spreading → Risk Lab → Pricing Lab → Credit Proposal → Cockpit ↔ Committee ↔ COI ---------------- */
  const D = (v) => `#/${v}/${SAMPLE}`;
  const sameDeal = (view, extra = {}) => () => ({ view, ref: SAMPLE, deal: SAMPLE, ...extra });
  add({ id: "§13.3 Financial Spreading → Risk Lab", group: "13.3 spine", from: D("spreading"),
    link: { href: new RegExp(`^#/risklab/${R(SAMPLE)}`) }, hint: "pages/Spreading.tsx", expect: sameDeal("risklab") });
  add({ id: "§13.3 Risk Lab → Pricing Lab", group: "13.3 spine", from: D("risklab"),
    link: { href: new RegExp(`^#/pricinglab/${R(SAMPLE)}`) }, hint: "pages/RiskLab.tsx (no Pricing Lab link on any tab)", expect: sameDeal("pricinglab") });
  add({ id: "§13.3 Pricing Lab → Credit Proposal", group: "13.3 spine", from: D("pricinglab"),
    link: { href: new RegExp(`^#/creditproposal/${R(SAMPLE)}`) }, hint: "pages/PricingLab.tsx (links Cockpit/Committee/RAROC Cases only)", expect: sameDeal("creditproposal") });
  add({ id: "§13.3 Credit Proposal → Decision Cockpit", group: "13.3 spine", from: D("creditproposal"),
    link: { href: new RegExp(`^#/cockpit/${R(SAMPLE)}`) }, hint: "pages/CreditProposal.tsx", expect: sameDeal("cockpit") });
  add({ id: "§13.3 Decision Cockpit → Committee Room (pending committee decision)", group: "13.3 spine",
    skipIf: need(COMM, "no pending committee-mode decision on this stack"), from: `#/cockpit/${COMM}`,
    link: { href: new RegExp(`^#/committee/${R(COMM ?? "")}`) }, hint: "pages/DecisionCockpit.tsx action bar",
    expect: () => ({ view: "committee", ref: COMM, deal: COMM }) });
  add({ id: "§13.3 Decision Cockpit → Committee Room (decided deal)", group: "13.3 spine", from: D("cockpit"),
    link: { href: new RegExp(`^#/committee/${R(SAMPLE)}`) }, hint: "pages/DecisionCockpit.tsx (Committee Room is linked only from the pending-decision action bar)",
    expect: sameDeal("committee") });
  add({ id: "§13.3 Committee Room → Decision Cockpit", group: "13.3 spine", from: D("committee"),
    link: { href: new RegExp(`^#/cockpit/${R(SAMPLE)}`) }, hint: "pages/Committee.tsx", expect: sameDeal("cockpit") });
  add({ id: "§13.3 Committee Room → Conflict of Interest", group: "13.3 spine", from: D("committee"),
    link: { href: new RegExp(`^#/coi/${R(SAMPLE)}`) }, hint: "pages/Committee.tsx", expect: sameDeal("coi") });
  add({ id: "§13.3 Conflict of Interest → Committee Room", group: "13.3 spine", from: D("coi"),
    link: { href: new RegExp(`^#/committee/${R(SAMPLE)}`) }, hint: "pages/Coi.tsx", expect: sameDeal("committee") });
  add({ id: "§13.3 Conflict of Interest → Decision Cockpit", group: "13.3 spine", from: D("coi"),
    link: { href: new RegExp(`^#/cockpit/${R(SAMPLE)}`) }, hint: "pages/Coi.tsx", expect: sameDeal("cockpit") });

  /* ---------------- task-named: Credit Proposal ↔ Proposal Commentary ↔ Committee Room ---------------- */
  add({ id: "task · Credit Proposal → Proposal Commentary", group: "task-named", from: D("creditproposal"),
    link: { href: new RegExp(`^#/commentary/${R(SAMPLE)}`) }, hint: "pages/CreditProposal.tsx", expect: sameDeal("commentary") });
  add({ id: "task · Proposal Commentary → Credit Proposal", group: "task-named", from: D("commentary"),
    link: { href: new RegExp(`^#/creditproposal/${R(SAMPLE)}`) }, hint: "pages/Commentary.tsx", expect: sameDeal("creditproposal") });
  add({ id: "task · Proposal Commentary → Committee Room", group: "task-named", from: D("commentary"),
    link: { href: new RegExp(`^#/committee/${R(SAMPLE)}`) }, hint: "pages/Commentary.tsx", expect: sameDeal("committee") });
  add({ id: "task · Committee Room → Proposal Commentary", group: "task-named", from: D("committee"),
    link: { href: new RegExp(`^#/commentary/${R(SAMPLE)}`) }, hint: "pages/Committee.tsx", expect: sameDeal("commentary") });
  add({ id: "task · Decision Cockpit → Proposal Commentary", group: "task-named", from: D("cockpit"),
    link: { href: new RegExp(`^#/commentary/${R(SAMPLE)}`) }, hint: "pages/DecisionCockpit.tsx", expect: sameDeal("commentary") });

  /* ---------------- §13.3 Structuring ↔ Syndication ↔ Syndication IM ---------------- */
  const synGuard = need(SYN, "no syndicated deal on this stack");
  const Y = (v) => `#/${v}/${SYN}`;
  const sameSyn = (view) => () => ({ view, ref: SYN, deal: SYN });
  for (const [a, b] of [["structuring", "syndication"], ["structuring", "syndicationim"], ["syndication", "structuring"],
    ["syndication", "syndicationim"], ["syndicationim", "structuring"], ["syndicationim", "syndication"]]) {
    add({ id: `§13.3 ${label(a)} → ${label(b)}`, group: "13.3 syndication", skipIf: synGuard, from: Y(a),
      link: { href: new RegExp(`^#/${b}/${R(SYN ?? "")}$`) }, hint: `pages/${{ structuring: "Structuring", syndication: "Syndication", syndicationim: "SyndicationIm" }[a]}.tsx`,
      expect: sameSyn(b) });
  }

  /* ---------------- §13.3 Doc Generation → Document Execution → Doc Versions → Document Compare ---------------- */
  const docGuard = need(DOCS, "no deal with a CONFIRMED generated document");
  const DD = DOCS?.ref;
  add({ id: "§13.3 Doc Generation (confirmed doc) → Document Execution", group: "13.3 documents", skipIf: docGuard,
    from: `#/docgen/${DD}?focus=doc:${DOCS?.docId}`, link: { href: new RegExp(`^#/execution/${R(DD ?? "")}`), text: /Document Execution/ },
    hint: "pages/DocGen.tsx", expect: () => ({ view: "execution", ref: DD, deal: DD }) });
  add({ id: "§13.3 Document Execution → Doc Versions", group: "13.3 documents", skipIf: docGuard,
    from: `#/execution/${DD}${DOCS?.pkg ? `?focus=package:${DOCS.pkg}` : ""}`, link: { href: new RegExp(`^#/docversions/${R(DD ?? "")}`) },
    hint: "pages/Execution.tsx (links Doc Generation / CAD / Disbursement, not Doc Versions)", expect: () => ({ view: "docversions", ref: DD, deal: DD }) });
  add({ id: "§13.3 Doc Versions → Document Compare", group: "13.3 documents", skipIf: docGuard,
    from: `#/docversions/${DD}`, link: { href: new RegExp(`^#/doccompare/${R(DD ?? "")}`) },
    hint: "pages/DocVersions.tsx (links Doc Generation / Notifications only)", expect: () => ({ view: "doccompare", ref: DD, deal: DD }) });
  add({ id: "§13.3 Document Execution package doc → Doc Generation doc:<id>", group: "13.3 documents",
    skipIf: need(DOCS?.pkg, "no execution package on a deal with generated documents"),
    from: `#/execution/${DD}?focus=package:${DOCS?.pkg}`, link: { href: new RegExp(`^#/docgen/${R(DD ?? "")}\\?focus=doc:`) },
    hint: "pages/Execution.tsx · pages/DocGen.tsx useFocus('doc')",
    expect: (r) => ({ view: "docgen", ref: DD, deal: DD, focus: /^doc:/, select: SEL.row() }) });
  add({ id: "§13.3 Doc Generation → Document Compare", group: "13.3 documents", skipIf: docGuard,
    from: `#/docgen/${DD}?focus=doc:${DOCS?.docId}`, link: { href: new RegExp(`^#/doccompare/${R(DD ?? "")}`) },
    hint: "pages/DocGen.tsx", expect: () => ({ view: "doccompare", ref: DD, deal: DD }) });

  /* ---------------- §13.3 CAD → Disbursement → Limits ---------------- */
  add({ id: "§13.3 CAD → Disbursement · CPs", group: "13.3 cad", from: D("cad"),
    link: { href: new RegExp(`^#/disbursement/${R(SAMPLE)}`) }, hint: "pages/Cad.tsx", expect: sameDeal("disbursement") });
  add({ id: "§13.3 CAD → Limits (the deal's counterparty)", group: "13.3 cad", skipIf: cpGuard,
    setup: activate(null, OTHER), from: D("cad"), link: { href: /^#\/limits/, text: /Open Limits/ },
    hint: "pages/Cad.tsx (NavLink to=\"limits\" without opts.cp)", expect: () => ({ view: "limits", cp: CPS, cpBar: CPS }) });
  add({ id: "§13.3 Disbursement → Limits (released drawdown, the deal's counterparty)", group: "13.3 cad",
    skipIf: need(DISB, "no sanctioned deal with a RELEASED drawdown"),
    setup: async (p) => { const o = [S.otherCp, S.fx?.usd?.counterpartyRef].find((c) => c && c !== cpOf(DISB)); if (o) await open(p, `#/counterparties?cp=${o}`); },
    from: `#/disbursement/${DISB}`, link: { href: /^#\/limits/ },
    hint: "pages/Disbursement.tsx (NavLink to=\"limits\" without opts.cp)", expect: () => ({ view: "limits", cp: cpOf(DISB), cpBar: cpOf(DISB) }) });

  /* ---------------- §13.3 Monitoring ↔ SRM ↔ Notings ---------------- */
  add({ id: "§13.3 Monitoring · MER → SRM · Renewals", group: "13.3 monitoring", from: D("monitoring"),
    link: { href: /^#\/srm/ }, hint: "pages/Monitoring.tsx", expect: () => ({ view: "srm" }) });
  const srmGuard = need(SRM, "no SRM review with a noting");
  add({ id: "§13.3 SRM · Renewals → Monitoring · MER (review's deal)", group: "13.3 monitoring", skipIf: srmGuard,
    from: `#/srm?focus=review:${SRM?.id}`, link: { href: /^#\/monitoring/ }, hint: "pages/Srm.tsx",
    expect: () => ({ view: "monitoring", ref: SRM?.applicationRef ?? undefined, deal: SRM?.applicationRef ?? undefined }) });
  add({ id: "§13.3 SRM · Renewals → Notings (noting focus)", group: "13.3 monitoring", skipIf: srmGuard,
    setup: activate(SAMPLE), from: `#/srm?focus=review:${SRM?.id}`, link: { href: new RegExp(`^#/notings(/[^?]+)?\\?focus=noting:${R(SRM?.notingRef ?? "")}$`) },
    hint: "pages/Srm.tsx · pages/Notings.tsx useFocus('noting')",
    expect: () => ({ view: "notings", focus: `noting:${SRM?.notingRef}`, select: SEL.row(SRM?.notingRef) }) });
  add({ id: "§13.3 Notings → SRM · Renewals", group: "13.3 monitoring", skipIf: srmGuard,
    from: `#/notings?focus=noting:${SRM?.notingRef}`, link: { href: /^#\/srm/ }, hint: "pages/Notings.tsx", expect: () => ({ view: "srm" }) });
  add({ id: "§13.3 Notings → Monitoring · MER", group: "13.3 monitoring", skipIf: srmGuard,
    from: `#/notings?focus=noting:${SRM?.notingRef}`, link: { href: /^#\/monitoring/ }, hint: "pages/Notings.tsx", expect: () => ({ view: "monitoring" }) });

  /* ---------------- §13.3 Risk Lab Model tab ↔ Rating Questionnaire ---------------- */
  add({ id: "§13.3 Risk Lab tab:model → Rating Questionnaire", group: "13.3 risk", from: `#/risklab/${SAMPLE}?focus=tab:model`,
    link: { href: new RegExp(`^#/ratingquestionnaire/${R(SAMPLE)}`) }, hint: "pages/RiskLab.tsx", expect: sameDeal("ratingquestionnaire") });
  add({ id: "§13.3 Rating Questionnaire → Risk Lab tab:model", group: "13.3 risk", from: D("ratingquestionnaire"),
    link: { href: new RegExp(`^#/risklab/${R(SAMPLE)}\\?focus=tab:model$`) }, hint: "pages/RatingQuestionnaire.tsx · pages/RiskLab.tsx useFocus('tab')",
    expect: sameDeal("risklab", { focus: "tab:model", select: SEL.tab("model") }) });

  /* ---------------- §13.3 Rule Packs ↔ Calibration Impact Preview ---------------- */
  add({ id: "§13.3 Jurisdictions & Rule Packs (RATING_PD_MAP) → Calibration Impact Preview", group: "13.3 config",
    from: "#/rulepacks", actDesc: "RATING_PD_MAP tab + Calibration Impact Preview link", hint: "pages/RulePacks.tsx",
    act: async (p) => {
      const t = p.locator(".content #tab-RATING_PD_MAP");
      try { await t.waitFor({ state: "visible", timeout: 15000 }); } catch { return null; }
      await t.click();
      const m = await findLink(p, { href: /^#\/calibrationpreview/ });
      if (!m) return null;
      await clickPick(p);
      return m;
    }, expect: () => ({ view: "calibrationpreview" }) });
  add({ id: "§13.3 Calibration Impact Preview → Jurisdictions & Rule Packs", group: "13.3 config", from: "#/calibrationpreview",
    link: { href: /^#\/rulepacks/ }, hint: "pages/CalibrationPreview.tsx", expect: () => ({ view: "rulepacks" }) });

  /* ---------------- §13.2 Finding → resolver ---------------- */
  add({ id: "§13.2 EWS signal (Portfolio Dashboard) → Deal Workspace section:monitor", group: "13.2 findings",
    from: "#/dashboard", link: { href: /^#\/workspace\/HLX-[^?]+\?focus=section:monitor(:\d+)?$/ },
    hint: "pages/Dashboard.tsx SubjectLink EWS_SIGNAL · pages/DealWorkspace.tsx useFocus('section')",
    expect: (r) => ({ view: "workspace", ref: r.ref, deal: r.ref, focus: /^section:monitor/, select: SEL.inView("ws-booking") }) });
  add({ id: "§13.2 EWS signal (My Workspace · portfolio.manager) → Deal Workspace section:monitor", group: "13.2 findings", actor: "portfolio.manager",
    from: "#/home", link: { href: /^#\/workspace\/HLX-[^?]+\?focus=section:monitor(:\d+)?$/ },
    hint: "pages/RoleDashboard.tsx · pages/DealWorkspace.tsx", expect: (r) => ({ view: "workspace", ref: r.ref, deal: r.ref, focus: /^section:monitor/, select: SEL.inView("ws-booking") }) });
  add({ id: "§13.2 EWS signal (Customer-360) → Deal Workspace section:monitor", group: "13.2 findings",
    from: D("customer360"), link: { href: /^#\/workspace\/HLX-[^?]+\?focus=section:monitor(:\d+)?$/ }, absentIsSkip: "no EWS signal on the sample deal",
    hint: "pages/Customer360.tsx · pages/DealWorkspace.tsx", expect: (r) => ({ view: "workspace", ref: r.ref, deal: r.ref, focus: /^section:monitor/, select: SEL.inView("ws-booking") }) });
  add({ id: "§13.2 Collections case (Portfolio Dashboard) → Deal Workspace section:collections", group: "13.2 findings",
    from: "#/dashboard", link: { href: /^#\/workspace\/HLX-[^?]+\?focus=section:collections(:\d+)?$/ },
    hint: "pages/Dashboard.tsx SubjectLink CollectionsCase · pages/DealWorkspace.tsx", expect: (r) => ({ view: "workspace", ref: r.ref, deal: r.ref, focus: /^section:collections/, select: SEL.inView("ws-collections") }) });
  add({ id: "§13.2 Collections case (My Workspace · credit.officer) → Deal Workspace section:collections", group: "13.2 findings", actor: "credit.officer",
    skipIf: need(S.collMine, "no open collections case assigned to credit.officer on a real (HLX) deal in this database"),
    from: "#/home", link: { href: /^#\/workspace\/HLX-[^?]+\?focus=section:collections(:\d+)?$/ },
    hint: "pages/RoleDashboard.tsx · pages/DealWorkspace.tsx", expect: (r) => ({ view: "workspace", ref: r.ref, deal: r.ref, focus: /^section:collections/, select: SEL.inView("ws-collections") }) });
  add({ id: "§13.2 Collections case (Decision Cockpit) → Deal Workspace section:collections", group: "13.2 findings",
    from: D("cockpit"), link: { href: new RegExp(`^#/workspace/${R(SAMPLE)}\\?focus=section:collections`) }, absentIsSkip: "no collections case on the sample deal",
    hint: "pages/DecisionCockpit.tsx · pages/DealWorkspace.tsx", expect: sameDeal("workspace", { focus: /^section:collections/, select: SEL.inView("ws-collections") }) });
  add({ id: "§13.2 Covenant certificate assessment (Deal Workspace) → Covenants assessment:<id>", group: "13.2 findings",
    from: D("workspace"), link: { href: new RegExp(`^#/covenants/${R(SAMPLE)}\\?focus=assessment:\\d+$`) }, absentIsSkip: "no covenant assessment on the sample deal",
    hint: "pages/DealWorkspace.tsx · pages/Covenants.tsx useFocus('assessment')", expect: (r) => ({ view: "covenants", ref: SAMPLE, deal: SAMPLE, focus: r.focus, select: SEL.row() }) });
  add({ id: "§13.2 Covenant schedule (Deal Workspace) → Covenants schedule:<id>", group: "13.2 findings",
    from: D("workspace"), link: { href: new RegExp(`^#/covenants/${R(SAMPLE)}\\?focus=schedule:\\d+$`) }, absentIsSkip: "no covenant schedule on the sample deal",
    hint: "pages/DealWorkspace.tsx · pages/Covenants.tsx useFocus('schedule')", expect: (r) => ({ view: "covenants", ref: SAMPLE, deal: SAMPLE, focus: r.focus, select: SEL.row() }) });
  add({ id: "§13.2 CAD case (My Workspace · credit.officer) → CAD case:<id>", group: "13.2 findings", actor: "credit.officer",
    from: "#/home", link: { href: /^#\/cad\/HLX-[^?]+\?focus=case:\d+$/ },
    hint: "pages/RoleDashboard.tsx SubjectLink CadCase · pages/Cad.tsx useFocus('case')",
    expect: (r) => ({ view: "cad", ref: r.ref, deal: r.ref, focus: r.focus, select: SEL.text(`Case #${r.focus.slice(5)} ·`) }) });
  add({ id: "§13.2 MOE perfection case (My Workspace · cad.maker) → MOE Perfection case:<ref>", group: "13.2 findings", actor: "cad.maker",
    skipIf: need(S.perfOnDeal, "no open perfection case on a real (HLX) deal in this database"),
    from: "#/home", link: { href: /^#\/perfection\/HLX-[^?]+\?focus=case:PRF-[\w-]+$/ },
    hint: "pages/RoleDashboard.tsx SubjectLink PerfectionCase · pages/Perfection.tsx useFocus('case')",
    expect: (r) => ({ view: "perfection", ref: r.ref, deal: r.ref, focus: r.focus, select: SEL.text(`Perfection steps · ${r.focus.slice(5)}`) }) });
  add({ id: "§13.2 Rating review (My Workspace) → Risk Lab tab:rating", group: "13.2 findings", actor: "credit.officer",
    from: "#/home", link: { href: /^#\/risklab\/HLX-[^?]+\?focus=tab:rating(:\d+)?$/ },
    hint: "pages/RoleDashboard.tsx SubjectLink RatingReview · pages/RiskLab.tsx useFocus('tab')",
    expect: (r) => ({ view: "risklab", ref: r.ref, deal: r.ref, focus: /^tab:rating/, select: SEL.tab("rating") }) });
  add({ id: "§13.2 Not routed (Decision Cockpit) → Deal Workspace section:approval", group: "13.2 findings",
    skipIf: need(BARE, "no un-routed INTAKE deal"), from: `#/cockpit/${BARE}`, link: { href: /^#\/workspace(\/HLX-[^?]+)?\?focus=section:approval$/ },
    hint: "pages/DecisionCockpit.tsx · pages/DealWorkspace.tsx", expect: () => ({ view: "workspace", ref: BARE, deal: BARE, focus: "section:approval", select: SEL.inView("ws-approval") }) });
  add({ id: "§13.2 No spread (Projections) → Financial Spreading", group: "13.2 findings",
    skipIf: need(BARE, "no deal without a spread"), from: `#/projections/${BARE}`, link: { href: /^#\/spreading/ },
    hint: "pages/Projections.tsx", expect: () => ({ view: "spreading", ref: BARE, deal: BARE }) });
  add({ id: "§13.2 Not rated (Rating Modifiers) → Risk Lab", group: "13.2 findings",
    skipIf: need(BARE, "no unrated deal"), from: `#/ratingmodifiers/${BARE}`, link: { href: /^#\/risklab/ },
    hint: "pages/RatingModifiers.tsx", expect: () => ({ view: "risklab", ref: BARE, deal: BARE }) });
  add({ id: "§13.2 Not rated (Covenants) → Risk Lab", group: "13.2 findings",
    skipIf: need(BARE, "no unrated deal"), from: `#/covenants/${BARE}`, link: { href: /^#\/risklab/ },
    hint: "pages/Covenants.tsx", expect: () => ({ view: "risklab", ref: BARE, deal: BARE }) });
  add({ id: "§13.2 Inbound mail (My Workspace · cad.maker) → Deal Workspace section:documents", group: "13.2 findings", actor: "cad.maker",
    from: "#/home", link: { href: /^#\/workspace\/HLX-[^?]+\?focus=section:documents(:\d+)?$/ },
    hint: "pages/RoleDashboard.tsx SubjectLink InboundMail · pages/DealWorkspace.tsx",
    expect: (r) => ({ view: "workspace", ref: r.ref, deal: r.ref, focus: /^section:documents/, select: SEL.inView("ws-documents") }) });
  add({ id: "§13.2 Workspace document → Document Intelligence doc:<id>", group: "13.2 findings",
    from: D("workspace"), link: { href: new RegExp(`^#/docintel/${R(SAMPLE)}\\?focus=doc:\\d+$`) }, absentIsSkip: "no document on the sample deal",
    hint: "pages/DealWorkspace.tsx · pages/DocIntel.tsx useFocus('doc')", expect: (r) => ({ view: "docintel", ref: SAMPLE, deal: SAMPLE, focus: r.focus, select: SEL.row() }) });
  add({ id: "§13.2 Collateral holding (Deal Workspace) → Collateral Journey holding:<id>", group: "13.2 findings", skipIf: cpGuard,
    setup: activate(null, OTHER), from: D("workspace"), actDesc: "collateral row + Collateral Journey chip",
    act: async (p) => {
      const reg = p.locator("#ws-collateral button").filter({ hasText: /^Registry$/ }).first();
      try { await reg.waitFor({ state: "visible", timeout: 15000 }); } catch { return null; }
      await reg.click();
      const m = await findLink(p, { href: /^#\/collateraljourney\?.*focus=holding:\d+/ });
      if (!m) return null;
      await clickPick(p);
      return m;
    }, absentIsSkip: "no collateral with a Registry control on the sample deal",
    hint: "pages/DealWorkspace.tsx · pages/CollateralJourney.tsx useFocus('holding')",
    expect: (r) => ({ view: "collateraljourney", focus: r.focus, cp: CPS, cpBar: CPS, select: SEL.row() }) });
  add({ id: "§13.2 Pending master approval (My Workspace) → Master Data type:<T>", group: "13.2 findings",
    from: "#/home", link: { href: /^#\/masters\?focus=type:[A-Z_]+$/, text: /Review/ }, hint: "pages/RoleDashboard.tsx MasterLink · pages/Masters.tsx useFocus('type')",
    expect: (r) => ({ view: "masters", focus: r.focus, select: SEL.text(`${r.focus.slice(5)} records`) }) });
  add({ id: "§13.2 Pending AI_GOVERNANCE master (My Workspace) → AI Governance capability:<key>", group: "13.2 findings",
    from: "#/home", link: { href: /^#\/governance\?focus=capability:[\w-]+$/ }, absentIsSkip: "no pending AI_GOVERNANCE record",
    hint: "pages/RoleDashboard.tsx · pages/Governance.tsx useFocus('capability')",
    expect: (r) => ({ view: "governance", focus: r.focus, select: SEL.row(r.focus.slice(11)) }) });
  add({ id: "§13.2 Pending pricing exception (My Workspace · credit.officer) → Pricing Lab exception:<id>", group: "13.2 findings", actor: "credit.officer",
    from: "#/home", link: { href: /^#\/pricinglab(\/HLX-[^?]+)?\?focus=exception:\d+$/ }, absentIsSkip: "no pending pricing exception",
    hint: "pages/RoleDashboard.tsx SubjectLink PricingException · pages/PricingLab.tsx useFocus('exception')",
    expect: (r) => ({ view: "pricinglab", ref: r.ref ?? undefined, deal: r.ref ?? undefined, focus: r.focus, select: SEL.row() }) });
  add({ id: "§13.2 SLA / stage task (My Workspace · cad.maker) → Workflow Tracker stage:<key>", group: "13.2 findings", actor: "cad.maker",
    from: "#/home", link: { href: /^#\/workflowtracker\/HLX-[^?]+\?focus=stage:[A-Z_]+$/ },
    hint: "pages/RoleDashboard.tsx SubjectLink WorkflowStage · pages/WorkflowTracker.tsx useFocus('stage')",
    expect: (r) => ({ view: "workflowtracker", ref: r.ref, deal: r.ref, focus: r.focus, select: SEL.inView(`wf-stage-${r.focus.slice(6)}`) }) });
  add({ id: "§13.2 Workflow stage (Deal Workspace lifecycle) → Workflow Tracker stage:<key>", group: "13.2 findings",
    from: D("workspace"), link: { href: new RegExp(`^#/workflowtracker/${R(SAMPLE)}\\?focus=stage:[A-Z_]+$`) },
    hint: "pages/DealWorkspace.tsx LifecycleCard · pages/WorkflowTracker.tsx",
    expect: (r) => ({ view: "workflowtracker", ref: SAMPLE, deal: SAMPLE, focus: r.focus, select: SEL.inView(`wf-stage-${r.focus.slice(6)}`) }) });
  add({ id: "§13.2 Casework task (My Workspace · cad.maker) → Casework task:<ref>", group: "13.2 findings", actor: "cad.maker",
    setup: activate(SAMPLE), from: "#/home", link: { href: /^#\/casework(\/[^?]+)?\?focus=task:TSK-[\w-]+$/ }, hint: "pages/RoleDashboard.tsx SubjectLink Task · pages/Casework.tsx useFocus('task')",
    expect: (r) => ({ view: "casework", focus: r.focus, select: SEL.row(r.focus.slice(5)) }) });
  add({ id: "§13.2 IP note (My Workspace · rm.user) → IP Notes note:<ref>", group: "13.2 findings", actor: "rm.user",
    setup: activate(SAMPLE), from: "#/home", link: { href: /^#\/ipnotes(\/[^?]+)?\?focus=note:IPN-[\w-]+$/ }, absentIsSkip: "no IP note in the RM inbox",
    hint: "pages/RoleDashboard.tsx SubjectLink IpNote · pages/IpNotes.tsx useFocus('note')",
    expect: (r) => ({ view: "ipnotes", focus: r.focus, select: SEL.row(r.focus.slice(5)) }) });
  add({ id: "§13.2 Counterparty (My Workspace · rm.user) → Counterparties header", group: "13.2 findings", actor: "rm.user",
    from: "#/home", link: { href: /^#\/counterparties\?cp=CP-[\w-]+$/ }, hint: "pages/RoleDashboard.tsx SubjectLink Counterparty",
    expect: (r) => ({ view: "counterparties", cp: r.cp, cpBar: r.cp }) });
  add({ id: "§13.2 Sanction letter draft (Committee Room) → Doc Generation doc:<id>", group: "13.2 findings",
    from: D("committee"), link: { href: /^#\/docgen(\/HLX-[^?]+)?\?focus=doc:\d+$/ }, absentIsSkip: "no sanction-letter draft on the sample deal",
    hint: "pages/Committee.tsx · pages/DocGen.tsx", expect: (r) => ({ view: "docgen", focus: r.focus, select: SEL.row() }) });

  /* ---------------- audit / notification subject → the record's own screen ---------------- */
  add({ id: "audit · Counterparty → Audit Trail (subject:Counterparty:<ref>)", group: "audit/notifications", skipIf: cpGuard,
    from: `#/counterparties?cp=${CPS}`, link: { href: new RegExp(`^#/audit\\?focus=subject:Counterparty:${R(CPS ?? "")}$`) },
    hint: "pages/Counterparties.tsx · pages/AuditLog.tsx useFocus('subject')",
    expect: () => ({ view: "audit", focus: `subject:Counterparty:${CPS}`, select: SEL.value(CPS) }) });
  add({ id: "audit · Audit Trail subject row (Counterparty) → Counterparties", group: "audit/notifications", skipIf: cpGuard,
    from: `#/audit?focus=subject:Counterparty:${CPS}`, link: { href: new RegExp(`^#/counterparties\\?cp=${R(CPS ?? "")}$`) },
    hint: "pages/AuditLog.tsx SubjectLink", expect: () => ({ view: "counterparties", cp: CPS, cpBar: CPS }) });
  add({ id: "audit · Audit Trail subject row (Application) → Deal Workspace", group: "audit/notifications",
    from: `#/audit?focus=subject:Application:${SAMPLE}`, link: { href: new RegExp(`^#/workspace/${R(SAMPLE)}$`) },
    hint: "pages/AuditLog.tsx SubjectLink", expect: sameDeal("workspace") });
  add({ id: "notifications · Notifications subject (Application) → its screen for that deal", group: "audit/notifications",
    from: "#/notifications", link: { href: /^#\/[a-z0-9]+\/HLX-\d{4}-[A-Z0-9]{6}/ }, absentIsSkip: "no Application notification",
    hint: "pages/Notifications.tsx SubjectLink", expect: (r) => ({ view: r.view, ref: r.ref, deal: REG.get(r.view)?.context?.startsWith("record") || REG.get(r.view)?.context === "deal" ? r.ref : undefined }) });
  add({ id: "notifications · Notifications subject (QueryThread) → My Workspace query:<id>", group: "audit/notifications",
    from: "#/notifications", link: { href: /^#\/home\?focus=query:/ }, absentIsSkip: "no QueryThread notification with a subject ref",
    hint: "pages/Notifications.tsx · pages/RoleDashboard.tsx useFocus('query')", expect: (r) => ({ view: "home", focus: r.focus, select: SEL.dialog(/./) }) });
  add({ id: "notifications · bell item (rm.user) → its resolver (or Notifications message:<id>)", group: "audit/notifications",
    actor: "rm.user", from: D("workspace"), actDesc: "notification-centre item", hint: "notification-center.tsx routeForItem",
    act: async (p) => {
      const bell = p.locator(".topbar .notif-bell-btn").first();
      try { await bell.waitFor({ state: "visible", timeout: 8000 }); } catch { return null; }
      await bell.click();
      const any = p.locator(".notif-panel .notif-item").first();
      try { await any.waitFor({ state: "visible", timeout: 8000 }); } catch { return null; }
      // Prefer an item the bell ROUTES (its screen is openable for rm.user). An item whose resolver
      // and the Notifications outbox are both outside the persona's scope is read IN PLACE: it must
      // expand, keep the panel open and write no navigation (it used to bounce to the landing).
      const routed = p.locator('.notif-panel .notif-item[data-inplace="0"]').first();
      const item = (await routed.count()) ? routed : any;
      const text = ((await item.textContent()) || "").trim().slice(0, 60);
      const before = await navMark(p);
      if ((await item.getAttribute("data-inplace")) === "1") {
        const hash = await p.evaluate(() => location.hash);
        await item.click();
        await p.waitForTimeout(600);
        const st = await p.evaluate((n) => ({
          expanded: document.querySelector('.notif-panel .notif-item[aria-expanded="true"] .notif-item-detail') != null,
          panel: !!document.querySelector(".notif-panel"), hash: location.hash,
          navs: window.__navlog.slice(n).filter((e) => e.k !== "hashchange").length,
        }), before);
        if (!st.expanded || !st.panel || st.navs > 0 || st.hash !== hash) {
          throw new Error(`in-place bell item misbehaved: ${JSON.stringify(st)}`);
        }
        await p.keyboard.press("Escape");
        return { href: decodeURIComponent(hash), text: `in place (no openable screen): ${text}` };
      }
      await item.click();
      // The item is a button: its emitted route IS the navigation it wrote.
      const u = await p.waitForFunction((n) => window.__navlog.slice(n).find((e) => e.k !== "hashchange")?.u ?? null, before, { timeout: 8000 })
        .then((h) => h.jsonValue()).catch(() => null);
      return u ? { href: decodeURIComponent(u.slice(u.indexOf("#"))), text } : null;
    }, absentIsSkip: "no notification in the bell for rm.user",
    expect: (r) => ({ view: r.view, ref: r.ref ?? undefined, focus: r.focus ? r.focus : undefined,
      deal: r.ref && ["deal", "record-deal"].includes(REG.get(r.view)?.context) ? r.ref : undefined }) });

  /* ---------------- §13.3 Deal Workspace "Modules for this deal" → each module on the same deal ---------------- */
  for (const s of S.modules) {
    const ctx = s.context;
    add({ id: `§13.3 Deal Workspace module → ${s.label}`, group: "13.3 workspace modules",
      // The module list is folded ("Show modules for this deal"); its own deep link opens it, as a person's click would.
      setup: activate(null, OTHER), from: `${D("workspace")}?focus=section:modules`,
      link: { href: new RegExp(`^#/${s.key}(/|\\?|$)`), text: new RegExp(`^${R(s.label)}$`), scope: ".content .ws-links" },
      hint: "pages/DealWorkspace.tsx LifecycleCard (NavLink per dealScreens()) · screens.ts dealModuleRoute",
      expect: () => {
        if (ctx === "deal" || ctx === "record-deal") return { view: s.key, ref: SAMPLE, deal: SAMPLE };
        if (ctx === "counterparty") return { view: s.key, cp: CPS, cpBar: CPS };
        return { view: s.key, chipDeal: SAMPLE };
      } });
  }
  return out;
}

/* ============================================================ main */

const S = await discover();
S.modules = (() => {
  // dealScreens(): every deal- / record-deal-scoped nav screen + the dealModule flagged ones.
  const src = fs.readFileSync(path.resolve(path.dirname(new URL(import.meta.url).pathname), "..", "src", "screens.ts"), "utf8");
  const flagged = new Set([...src.matchAll(/S\(\s*"([\w-]+)"[\s\S]*?\)(?=,\s*\n)/g)].filter((m) => /dealModule:\s*true/.test(m[0])).map((m) => m[1]));
  // Never a stage hub: the hubs are retired (no registry entry), and isDealModule (screens.ts) lists none either.
  return registry().filter((s) => s.nav && !STM.isHubKey(s.key) && (s.context === "deal" || s.context === "record-deal" || flagged.has(s.key)) && s.key !== "workspace");
})();
console.log(`== UI cross-module chains — UI ${BASE}, gateway ${GW} (read-only)`);
console.log(`   sample deal ${S.sample} (cp ${S.sampleCp}), other cp ${S.otherCp}, syndicated ${S.syndRef}, committee ${S.comm ?? "—"}, ` +
  `docs ${S.docs ? `${S.docs.ref}#${S.docs.docId}${S.docs.pkg ? ` pkg ${S.docs.pkg}` : ""}` : "—"}, released drawdown ${S.disb ?? "—"}, bare ${S.bare ?? "—"}, ` +
  `srm ${S.srm ? `#${S.srm.id} ${S.srm.notingRef}` : "—"}, consolidating ${S.consol ? `${S.consol.ref} (${S.consol.group})` : "—"}, gcf run ${S.gcf ? `${S.gcf.group} via ${S.gcf.ref}` : "—"}${S.fx ? `, fixtures ${FIXTURES}` : ", no fixtures file"}`);
if (!S.sample) { console.log("FAIL  no sanctioned sample deal on this stack — nothing to drive"); process.exit(1); }

const pick = () => {
  let all = chains(S);
  if (ONLY.length) all = all.filter((c) => ONLY.some((o) => c.id.toLowerCase().includes(o) || c.group.toLowerCase().includes(o)));
  return all;
};
if (LIST) { for (const c of pick()) console.log(`${c.group.padEnd(24)} ${c.id}`); process.exit(0); }
for (const nav of NAVS) {
  NAV = nav;
  console.log(`\n== navigation mode: ${nav}${nav === "case" ? " (the same chains; the landing's framing is asserted too)" : ""}`);
  for (const c of pick()) await runChain(c);
}
await browser?.close().catch(() => {});

const count = (s) => results.filter((r) => r.status === s).length;
const byNav = Object.fromEntries(NAVS.map((n) => [n, { pass: results.filter((r) => r.nav === n && r.status === "PASS").length,
  fail: results.filter((r) => r.nav === n && r.status === "FAIL").length, skip: results.filter((r) => r.nav === n && r.status === "SKIP").length }]));
const summary = {
  base: BASE, gateway: GW, at: new Date().toISOString(), navs: NAVS, byNav,
  subjects: { sample: S.sample, sampleCp: S.sampleCp, otherCp: S.otherCp, syndicated: S.syndRef, committee: S.comm, docs: S.docs, releasedDrawdown: S.disb, bare: S.bare, srm: S.srm ? { id: S.srm.id, notingRef: S.srm.notingRef } : null, consolidating: S.consol ?? null },
  total: results.length, pass: count("PASS"), fail: count("FAIL"), skip: count("SKIP"),
  failed: results.filter((r) => r.status === "FAIL").map((r) => (NAVS.length > 1 ? `[${r.nav}] ${r.id}` : r.id)),
  browserWrites,
  skipped: results.filter((r) => r.status === "SKIP").map((r) => (NAVS.length > 1 ? `[${r.nav}] ${r.id}` : r.id)),
};
fs.writeFileSync(REPORT, JSON.stringify({ summary, results }, null, 2) + "\n");
console.log("\n" + JSON.stringify(summary, null, 2));
console.log(`report: ${REPORT}`);
process.exit(summary.fail ? 1 : 0);
