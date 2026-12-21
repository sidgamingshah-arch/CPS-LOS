#!/usr/bin/env node
/**
 * record_video.mjs — plays the Kestrel Auto Forgings journey through the real UI and records it for the walkthrough
 * video, one scene at a time, paced against the narration (beats.json + the voice clips' durations.json).
 *
 *   node scripts/video/record_video.mjs --out=<dir> --durations=<vo/durations.json> --docs=<dir of PDFs>
 *        [--paste=docs/demo-case/paste] [--from=s0] [--to=s9] [--base=http://127.0.0.1:5173] [--gateway=http://localhost:8080]
 *
 * What it writes, per scene, under <out>/<scene>/:
 *   frames/NNNNNN.jpg + frames.jsonl  — Chrome's screencast frames with their capture time (seconds)
 *   scene.json                        — the scene's start / end, its beats' start times and the off-camera cuts
 *   review/<beat>.png                 — the screen at the end of each beat, for a person to check
 * assemble_video.py turns those into the film: off-camera time removed, voice placed at each beat, subtitles burned.
 *
 * A beat lasts at least as long as its voice clip (plus a short gap) of ON-CAMERA time; a wait for the system (an
 * upload, FinExtract, a sign-in as the next person) runs inside cut(), which the assembler removes. Read-write: it
 * creates the case, so it runs against a fresh stack prepared by prepare_stack.py.
 */
import { createRequire } from "module";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "../..");
const require = createRequire(path.join(ROOT, "frontend", "package.json"));
const { chromium } = require("playwright");

const argv = process.argv.slice(2);
const opt = (k, d) => { const a = argv.find((x) => x.startsWith(`--${k}=`)); return a ? a.slice(k.length + 3) : d; };
const BASE = opt("base", "http://127.0.0.1:5173");
const GW = opt("gateway", "http://localhost:8080");
const OUT = path.resolve(opt("out", "video-out"));
const DOCS = path.resolve(opt("docs", path.join(ROOT, "docs/demo-case/documents")));
const PASTE = path.resolve(opt("paste", path.join(ROOT, "docs/demo-case/paste")));
const DUR = JSON.parse(fs.readFileSync(path.resolve(opt("durations")), "utf8"));
const BEATS = JSON.parse(fs.readFileSync(path.join(HERE, "beats.json"), "utf8"));
const FROM = opt("from", "s0"), TO = opt("to", "s9");
const GAP = 0.7;                       // seconds of on-camera time after a beat's voice ends
const W = 1600, H = 900;
const STATE_FILE = path.join(OUT, "state.json");
const doc = (n) => path.join(DOCS, fs.readdirSync(DOCS).find((f) => f.startsWith(n)));
const paste = (f) => fs.readFileSync(path.join(PASTE, f), "utf8");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const clock = () => Date.now() / 1000;
fs.mkdirSync(OUT, { recursive: true });
let state = {};
try { state = JSON.parse(fs.readFileSync(STATE_FILE, "utf8")); } catch { state = {}; }
const save = () => fs.writeFileSync(STATE_FILE, JSON.stringify(state, null, 1));

/* What must never be on screen in the film. */
const FORBIDDEN = /\b(demo|stub|specimen|simulat\w*|fallback|scripted|mock|stand-in|fictional|placeholder|lorem)\b/i;

/* ------------------------------------------------------------------ the page, the cursor, the frames */
let browser, context, page, cdp;
const INIT = () => {
  const css = `
    .demo-banner, .demo-pill-box, .sim-chip { display: none !important; }
    #__vc { position: fixed; left: 0; top: 0; z-index: 2147483647; pointer-events: none; width: 26px; height: 26px;
            transform: translate(-100px, -100px); will-change: transform; filter: drop-shadow(0 2px 3px rgba(0,0,0,.35)); }
    .__vr { position: fixed; z-index: 2147483646; pointer-events: none; width: 34px; height: 34px; margin: -17px 0 0 -17px;
            border-radius: 50%; border: 3px solid rgba(37, 99, 235, .85); animation: __vr .5s ease-out forwards; }
    @keyframes __vr { from { transform: scale(.3); opacity: 1; } to { transform: scale(1.4); opacity: 0; } }
    #__vp { position: fixed; z-index: 2147483645; pointer-events: none; left: 272px; bottom: 132px; padding: 10px 16px 10px 14px;
            border-radius: 10px; background: rgba(15, 23, 42, .9); color: #fff; font: 600 15px/1.3 Inter, system-ui, sans-serif;
            box-shadow: 0 6px 24px rgba(0,0,0,.25); opacity: 0; transition: opacity .35s ease; display: flex; gap: 10px; align-items: center; }
    #__vp.on { opacity: 1; }
    #__vp i { display: inline-block; width: 9px; height: 9px; border-radius: 50%; background: #22c55e; }
    #__vp small { display: block; font-weight: 500; font-size: 12px; opacity: .75; }`;
  const add = () => {
    if (!document.documentElement || document.getElementById("__vs")) return;
    const s = document.createElement("style"); s.id = "__vs"; s.textContent = css; document.documentElement.appendChild(s);
    const c = document.createElement("div"); c.id = "__vc";
    c.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24"><path d="M4 2.5l15 8.6-6.6 1.6-3.3 6.3z" fill="#0f172a" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(c);
  };
  add();
  document.addEventListener("DOMContentLoaded", add);
  document.addEventListener("mousemove", (e) => {
    add();
    const c = document.getElementById("__vc");
    if (c) c.style.transform = `translate(${e.clientX - 3}px, ${e.clientY - 2}px)`;
  }, true);
  document.addEventListener("mousedown", (e) => {
    const r = document.createElement("div"); r.className = "__vr";
    r.style.left = `${e.clientX}px`; r.style.top = `${e.clientY}px`;
    document.documentElement.appendChild(r); setTimeout(() => r.remove(), 600);
  }, true);
};

let sceneRec = null;          // the scene being recorded
let inCut = false, cutStart = 0, cutTotal = 0, cutLatest = null;
let frameNo = 0, lastSaved = 0, pending = null, clockOff = null;
function writeFrame(buf, t) {
  if (!sceneRec) return;
  const n = String(++frameNo).padStart(6, "0");
  fs.writeFileSync(path.join(sceneRec.frames, `${n}.jpg`), buf);
  fs.appendFileSync(path.join(sceneRec.dir, "frames.jsonl"), JSON.stringify({ f: `${n}.jpg`, t }) + "\n");
  lastSaved = t;
}
function onFrame(buf, ts) {
  const now = clock();
  if (clockOff === null || Math.abs(now - (ts + clockOff)) > 1.5) clockOff = now - ts;
  const t = ts + clockOff;
  if (!sceneRec) return;
  if (inCut) { cutLatest = buf; return; }
  if (t - lastSaved >= 1 / 30) { writeFrame(buf, t); pending = null; } else pending = { buf, t };
}
setInterval(() => { if (pending && !inCut && clock() - pending.t > 0.04) { const p = pending; pending = null; writeFrame(p.buf, Math.max(p.t, lastSaved + 0.001)); } }, 40);

/* ------------------------------------------------------------------ scenes, beats, cuts */
async function cut(fn) {
  if (inCut) return fn();
  inCut = true; cutStart = clock(); pending = null; cutLatest = null;
  try { return await fn(); } finally {
    await settle(500);
    const end = clock();
    sceneRec.cuts.push([cutStart, end]);
    cutTotal += end - cutStart;
    inCut = false;
    if (cutLatest) writeFrame(cutLatest, end + 0.001);
    await page.mouse.move(mx + 1, my).catch(() => {}); mx += 1;   // a repaint, so a fresh frame follows the cut
  }
}
async function beat(id, fn) {
  if (!(id in DUR)) throw new Error(`no voice clip for beat ${id}`);
  const t0 = clock(), c0 = cutTotal;
  sceneRec.beats.push({ id, t0 });
  console.log(`   ${id}  (${DUR[id].toFixed(1)}s voice)`);
  await fn();
  const onCamera = () => clock() - t0 - (cutTotal - c0);
  while (onCamera() < DUR[id] + GAP) await sleep(40);
  await review(id);
}
async function review(id) {
  fs.mkdirSync(path.join(sceneRec.dir, "review"), { recursive: true });
  await page.screenshot({ path: path.join(sceneRec.dir, "review", `${id}.png`) }).catch(() => {});
  // Only text a viewer can see: inside the viewport, rendered, and not a closed <select>'s options.
  const txt = await page.evaluate(() => {
    const out = [];
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const t = n.textContent.trim();
      const el = n.parentElement;
      if (!t || !el || el.closest("option, select, script, style, [hidden]")) continue;
      const cs = getComputedStyle(el);
      if (cs.visibility === "hidden" || cs.display === "none" || Number(cs.opacity) === 0) continue;
      const r = document.createRange(); r.selectNodeContents(n);
      const b = r.getBoundingClientRect();
      if (b.width < 1 || b.bottom < 0 || b.top > innerHeight || b.right < 0 || b.left > innerWidth) continue;
      if (el.closest(".sim-chip, .demo-banner")) continue;
      out.push(t);
    }
    return out.join("\n");
  }).catch(() => "");
  const hits = [];
  for (const line of txt.split("\n")) if (FORBIDDEN.test(line)) hits.push(line.trim().slice(0, 140));
  if (hits.length) { sceneRec.warnings.push({ beat: id, hits }); console.log(`   !! ${id} on screen: ${hits.slice(0, 3).join(" | ")}`); }
}

/* ------------------------------------------------------------------ UI helpers */
let mx = W / 2, my = H / 2;
const ease = (k) => (k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2);
async function glide(x, y, ms = 520) {
  const steps = Math.max(10, Math.round(ms / 22)), x0 = mx, y0 = my;
  for (let i = 1; i <= steps; i++) {
    const k = ease(i / steps);
    await page.mouse.move(x0 + (x - x0) * k, y0 + (y - y0) * k);
    await sleep(ms / steps * 0.6);
  }
  mx = x; my = y;
}
async function settle(ms = 500) {
  await page.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {});
  await sleep(ms);
}
/** Bring an element into view smoothly (only when it is not already well inside the viewport). */
async function show(loc, block = "center") {
  await loc.waitFor({ state: "visible", timeout: 30000 });
  const b = await loc.boundingBox();
  if (b && b.y > 72 && b.y + Math.min(b.height, 300) < H - 40) return;
  await loc.evaluate((el, block) => el.scrollIntoView({ behavior: "smooth", block }), block);
  await sleep(850);
}
/** Glide to an element and hover it. */
async function point(loc, dx = 0.5, dy = 0.5) {
  await show(loc);
  const b = await loc.boundingBox();
  if (!b) return;
  await glide(b.x + b.width * dx, b.y + b.height * dy);
}
/** Glide to an element and click it, as a person would. */
async function tap(loc) {
  await point(loc);
  // the page may still be smooth-scrolling: follow the target until it holds still under the cursor
  for (let i = 0; i < 5; i++) {
    await sleep(160);
    const b = await loc.boundingBox();
    if (!b) break;
    const cx = b.x + b.width / 2, cy = b.y + b.height / 2;
    if (Math.abs(cx - mx) < 3 && Math.abs(cy - my) < 3) break;
    await glide(cx, cy, 260);
  }
  const hit = await loc.evaluate((el, [x, y]) => { const t = document.elementFromPoint(x, y); return !!t && (el === t || el.contains(t)); }, [mx, my]).catch(() => false);
  if (!hit) { await loc.click(); await sleep(250); return; }   // the cursor is not over it: click the element itself
  await page.mouse.down(); await sleep(70); await page.mouse.up();
  await sleep(250);
}
async function typeInto(loc, text, delay = 32) {
  await tap(loc);
  await page.keyboard.press("Control+A");
  await page.keyboard.type(String(text), { delay });
}
const btn = (name, scope = page) => scope.getByRole("button", { name }).first();
/** The first VISIBLE match (a hidden duplicate, e.g. inside a closed fold or a select, would never become visible). */
const vis = (sel, scope = page) => scope.locator(sel).filter({ visible: true }).first();
const dialog = () => page.locator('[role="dialog"]').last();
function field(label, scope = page) {
  return scope.locator("label.field").filter({ has: page.locator("span.lbl", { hasText: new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`) }) })
    .locator("input, select, textarea").first();
}
async function choose(label, value, scope = page, { glideTo = true } = {}) {
  const s = field(label, scope);
  await s.waitFor({ timeout: 15000 });
  await page.waitForFunction(([el, v]) => [...el.options].some((o) => o.value === v || o.textContent.trim().toLowerCase().includes(v.toLowerCase())),
    [await s.elementHandle(), value], { timeout: 15000 }).catch(() => {});
  const opts = await s.evaluate((el) => [...el.options].map((o) => ({ v: o.value, t: o.textContent.trim() })));
  const hit = opts.find((o) => o.v === value) ?? opts.find((o) => o.t === value) ?? opts.find((o) => o.t.toLowerCase().includes(value.toLowerCase()));
  if (!hit) throw new Error(`no option "${value}" under "${label}"`);
  if (glideTo) { await point(s); await sleep(120); }
  await s.selectOption(hit.v);
  await sleep(220);
}
async function toast(re = /./, timeout = 45000) {
  const src = re.source, flags = re.flags;
  const seen = (ms) => page.waitForFunction(([src, flags]) => [...document.querySelectorAll(".toast")]
    .some((t) => new RegExp(src, flags).test(t.textContent || "") || t.classList.contains("err")), [src, flags], { timeout: ms }).then(() => true).catch(() => false);
  // A result that takes more than a few seconds is waited for off camera, so the film has no dead air.
  if (!(await seen(Math.min(5000, timeout)))) {
    const ok = await cut(() => seen(timeout));
    if (!ok && sceneRec) { sceneRec.warnings.push({ beat: "toast", hits: [`no toast ${re}`] }); console.log(`   !! no toast ${re}`); }
  }
  const t = await page.evaluate(() => [...document.querySelectorAll(".toast")].map((x) => x.textContent.trim()).join(" | ")).catch(() => "");
  if (/error|refus|cannot|failed/i.test(t) && !re.test(t)) console.log(`   ?? toast: ${t.slice(0, 200)}`);
  return t;
}
async function open(view, ref, query = "") {
  const hash = `#/${view}${ref ? `/${ref}` : ""}${query}`;
  const landed = (ms) => page.waitForFunction((v) => document.querySelector(".content")?.getAttribute("data-view") === v, view, { timeout: ms })
    .then(() => true).catch(() => false);
  // The shell can still be resolving its boot route (a sign-in lands on the reader's landing): set the route again
  // when the first one did not take.
  for (let i = 0; i < 4; i++) {
    await page.evaluate((h) => { location.hash = h; }, hash);
    if (!(await landed(i < 3 ? 8000 : 20000))) continue;
    // a late redirect (the reader's landing resolving after sign-in) can still move it: stay only if it holds
    await sleep(1200);
    if (await page.evaluate((v) => document.querySelector(".content")?.getAttribute("data-view") === v, view)) break;
  }
  await settle(900);
  // a focus= route scrolls itself to its section; any other route starts at the top
  if (!/focus=/.test(query)) await page.evaluate(() => { const c = document.querySelector(".content"); if (c) c.scrollTop = 0; window.scrollTo(0, 0); });
  else await sleep(900);
}
const card = (title) => page.locator(".card, .panel").filter({ has: page.locator(":scope > div h3, :scope > .panel-head .panel-title", { hasText: title }) }).last();
async function scrollBy(dy, ms = 900) {
  await page.evaluate(([dy]) => {
    const c = document.querySelector(".content");
    const target = c && c.scrollHeight > c.clientHeight + 4 ? c : document.scrollingElement;
    target.scrollBy({ top: dy, behavior: "smooth" });
  }, [dy]);
  await sleep(ms);
}

/* ------------------------------------------------------------------ who is signed in */
const PERSONA = {
  "rm.user": "Relationship manager", "compliance.officer": "Compliance officer", "analyst.user": "Credit analyst",
  "credit.officer": "Credit officer", "credit.ops": "Credit operations", "cro": "Chief risk officer",
  "board.member": "Board committee member", "cad.maker": "Credit administration", "cad.checker": "Credit administration checker",
  "treasury.ops": "Treasury operations", "portfolio.manager": "Portfolio manager",
};
let who = null;
async function signIn(actor) {
  const r = await page.evaluate(async ([gw, u]) => {
    const x = await fetch(`${gw}/config/api/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: u, password: "Helix@2026" }) });
    return x.json();
  }, [GW, actor]);
  if (!r?.token) throw new Error(`sign-in as ${actor} failed: ${JSON.stringify(r).slice(0, 200)}`);
  await page.evaluate(([t, a, roles]) => {
    sessionStorage.setItem("helix.token", t); sessionStorage.setItem("helix.actor", a); sessionStorage.setItem("helix.roles", JSON.stringify(roles || [])); // this tab's session (SEC-05)
  }, [r.token, r.actor, r.roles]);
  await page.goto(`${BASE}/#/home`, { waitUntil: "domcontentloaded" });
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForSelector(".topbar", { timeout: 30000 });
  await page.waitForFunction(() => !!document.querySelector(".content")?.getAttribute("data-view"), null, { timeout: 20000 }).catch(() => {});
  await settle(1500);
  // wait until the shell stops redirecting (the same route twice, a second apart)
  for (let i = 0; i < 10; i++) {
    const a = await page.evaluate(() => location.hash + "|" + document.querySelector(".content")?.getAttribute("data-view"));
    await sleep(1000);
    const b = await page.evaluate(() => location.hash + "|" + document.querySelector(".content")?.getAttribute("data-view"));
    if (a === b) break;
  }
  who = actor;
}
/** Switch person off camera, then say who is working now. */
async function as(actor, then) {
  if (who !== actor) await cut(async () => { await signIn(actor); if (then) await then(); });
  else if (then) await cut(then);
  await page.evaluate(([label, a]) => {
    let p = document.getElementById("__vp");
    if (!p) { p = document.createElement("div"); p.id = "__vp"; document.documentElement.appendChild(p); }
    p.innerHTML = `<i></i><span>${label}<small>signed in as ${a}</small></span>`;
    p.classList.add("on");
    clearTimeout(window.__vpT); window.__vpT = setTimeout(() => p.classList.remove("on"), 3600);
  }, [PERSONA[actor] || actor, actor]);
}

/* ------------------------------------------------------------------ the scenes */
const SCENES = {};

SCENES.s0 = async () => {
  await as("rm.user", () => open("home"));
  await beat("s0.1", async () => {
    await sleep(600);
    const main = page.locator(".content").first();
    const b = await main.boundingBox();
    if (b) { await glide(b.x + b.width * 0.35, b.y + 220); await sleep(700); await glide(b.x + b.width * 0.65, b.y + 420); }
    await scrollBy(320, 1200);
    await scrollBy(-320, 900);
  });
  await beat("s0.2", async () => {
    // the step sidebar: My Workspace, then the held roles' workbenches
    const items = page.locator(".rail .rail-item");
    const n = await items.count();
    for (let i = 1; i < Math.min(n, 4); i++) { await point(items.nth(i), 0.35, 0.5); await sleep(450); }
    const search = page.locator('.topbar input, .topbar button:has-text("Search")').first();
    await tap(search);
    await sleep(500);
    await page.keyboard.type("risk", { delay: 90 });
    await sleep(1800);
    await page.keyboard.press("Escape");
  });
};

SCENES.s1 = async () => {
  await as("rm.user", () => open("counterparties"));
  await beat("s1.1", async () => {
    await tap(btn("+ New counterparty"));
    const modal = dialog();
    await modal.waitFor();
    await sleep(500);
    const drop = modal.locator('input[type="file"]').first();
    const zone = modal.locator("label:has(input[type=file]), .dropzone").first();
    if (await zone.count()) await point(zone);
    await drop.setInputFiles(doc("02_"));
  });
  await beat("s1.2", async () => {
    const modal = dialog();
    // the document's prefill: any of the dialog's inputs (the first one is the file picker) reads the legal name
    const filled = () => page.waitForFunction(() => [...document.querySelectorAll('[role="dialog"] input')].some((i) => /Kestrel/i.test(i.value || "")),
      null, { timeout: 30000 }).catch(() => {});
    if (!(await page.evaluate(() => [...document.querySelectorAll('[role="dialog"] input')].some((i) => /Kestrel/i.test(i.value || ""))))) await cut(filled);
    await point(field("Legal name", modal)); await sleep(600);
    await point(field("CIN", modal)); await sleep(500);
    await choose("Jurisdiction", "IN-RBI", modal);
    await choose("Segment", "MID_CORPORATE", modal);
    await choose("Sector", "MANUFACTURING", modal);
    await choose("Country", "IN", modal).catch(() => {});
    await choose("Relationship Manager", "rm.user", modal).catch(() => {});
    await tap(btn("Onboard", modal));
    await toast(/Onboarded/i);
    await settle(1000);
    state.cpRef = await page.evaluate(() => { const m = /cp=([^&]+)/.exec(location.hash) || []; return m[1] ? decodeURIComponent(m[1]) : null; })
      || ((await page.locator(".cp-bar .ref").first().textContent().catch(() => "")) || "").trim();
    save();
    console.log(`   counterparty ${state.cpRef}`);
  });
  // The borrower profile's mandatory tabs (off camera: the narration moves straight to due diligence).
  await cut(async () => {
    await open("counterparties", null, `?cp=${state.cpRef}`);
    await page.getByRole("tab", { name: /^Borrower profile/ }).click();
    await settle();
    await page.locator('input[type="file"][aria-label="Autofill profile documents"], label:has-text("Choose documents") input[type="file"]').first().setInputFiles(doc("02_"));
    await toast(/pre-?filled|recognised/i);
    await page.getByRole("tab", { name: /^Constitution/ }).click();
    await settle(400);
    await choose("Ownership type", "PRIVATE", page, { glideTo: false });
    await page.getByRole("tab", { name: /^Compliance/ }).click();
    await settle(400);
    await choose("Customer risk category", "MEDIUM", page, { glideTo: false });
    await btn("Save Compliance").click();
    await toast(/Borrower profile saved/i);
  });
  await as("compliance.officer", () => open("counterparties", null, `?cp=${state.cpRef}`));
  await beat("s1.3", async () => {
    await tap(btn("Run screening"));
    await toast(/Screening run/i);
    await settle(800);
    const tab = page.getByRole("tab", { name: /Screening/ }).first();
    if (await tab.count()) { await tap(tab); await settle(700); }
    const why = vis("text=/AI RATIONALE/i");
    if (await why.count()) { await point(why); await sleep(1200); }
    const fp = btn("False positive…");
    if (await fp.count()) {
      await tap(fp);
      const d = dialog();
      await d.waitFor();
      await typeInto(d.locator("textarea").first(), "Different entity: a partial name match only, with no secondary identifier in common.", 16);
      await tap(d.getByRole("button", { name: "Clear as false positive" }));
      await toast(/false positive/i);
      await settle(600);
    }
  });
  await beat("s1.4", async () => {
    await tap(page.getByRole("tab", { name: "KYC & CDD" }));
    await settle(600);
    await tap(btn("Sign off CDD / Verify KYC"));
    await dialog().waitFor();
    await sleep(700);
    await tap(btn("Sign off", dialog()));
    await toast(/KYC verified/i);
    await settle(700);
    const v = vis("text=VERIFIED");
    if (await v.count()) await point(v);
  });
};

SCENES.s2 = async () => {
  await as("rm.user", () => open("home"));
  await beat("s2.1", async () => {
    await tap(btn("New deal", page.locator(".sidebar, .rail, nav").first()));
    const m = dialog();
    await m.waitFor();
    await choose("Counterparty", "Kestrel Auto Forgings", m);
    await choose("Facility type", "TERM_LOAN", m);
    await typeInto(field("Facility amount", m), "1500000000", 45);
    await choose("Currency", "INR", m, { glideTo: false });
    await typeInto(field("Tenor (months)", m), "84", 80);
    await choose("Collateral type", "PROPERTY", m);
    await typeInto(field("Collateral value", m), "2250000000", 40);
    await choose("Purpose", "TERM_LOAN_CAPEX", m);
    await tap(btn("Create & open", m));
    await page.waitForFunction(() => /^#\/[a-z0-9]+\/HLX-/.test(location.hash) && !!document.querySelector(".case-frame[data-stage]"), null, { timeout: 30000 });
    state.dealRef = await page.evaluate(() => /HLX-[0-9]{4}-[A-Z0-9]+/.exec(location.hash)?.[0] ?? null);
    save();
    console.log(`   deal ${state.dealRef}`);
    await settle(800);
  });
  await beat("s2.2", async () => {
    const stepper = page.locator(".case-frame .stepper, .case-band, .case-head").first();
    if (await stepper.count()) { await point(stepper, 0.3, 0.5); await sleep(600); await point(stepper, 0.7, 0.5); }
    const nba = page.locator("[data-nba-step]").first();
    if (await nba.count()) await point(nba, 0.3, 0.5);
  });
};

SCENES.s3 = async () => {
  const R = state.dealRef;
  await as("analyst.user", () => open("docintel", R));
  await beat("s3.1", async () => {
    const input = page.locator('input[type="file"][aria-label="Choose one or more documents to upload"]');
    const zone = page.locator("label:has(input[aria-label='Choose one or more documents to upload'])").first();
    if (await zone.count()) await point(zone);
    await input.setInputFiles([doc("03_"), doc("04_"), doc("05_"), doc("06_")]);
    await sleep(500);
    await tap(btn("Upload & extract text"));
    await cut(async () => { await toast(/Uploaded \d+ of \d+/i, 90000); await settle(1000); });
    const rows = page.locator("table tbody tr");
    if (await rows.count()) await point(rows.first(), 0.3, 0.5);
  });
  await beat("s3.2", async () => {
    const row = page.locator("table tbody tr", { hasText: "06_" }).first();
    await tap(row);
    await settle(500);
    await tap(btn("Extract fields"));
    await cut(async () => { await toast(/Extracted|extraction|fields/i, 60000); await settle(800); });
    const fields = page.locator("table").filter({ has: page.locator("th", { hasText: /^Source$/ }) }).last();
    if (await fields.count()) {
      await fields.evaluate((el) => el.scrollIntoView({ behavior: "smooth", block: "center" }));
      await sleep(900);
      const cell = fields.locator("tbody tr").first();
      await point(cell, 0.55, 0.5); await sleep(700);
      await point(cell, 0.92, 0.5);
    }
  });
  // The other three documents' fields (off camera).
  await cut(async () => {
    for (const n of ["03_", "04_", "05_"]) {
      await page.evaluate(() => { const c = document.querySelector(".content"); if (c) c.scrollTop = 0; window.scrollTo(0, 0); });
      await page.locator("table tbody tr", { hasText: n }).first().click();
      await settle(400);
      await btn("Extract fields").click();
      await toast(/Extracted|extraction|fields/i, 60000);
      await settle(400);
    }
  });
  await as("analyst.user", () => open("spreading", R));
  await beat("s3.3", async () => {
    const zone = page.locator("label:has(input[aria-label='Audited financial statements'])").first();
    if (await zone.count()) await point(zone);
    await page.locator('input[type="file"][aria-label="Audited financial statements"]').setInputFiles(doc("01_"));
    await sleep(400);
    await tap(btn("Send to FinExtract"));
    await cut(async () => { await page.getByRole("button", { name: /Adopt as one batch of \d+ figures/ }).waitFor({ timeout: 240000 }); await settle(800); });
    const res = page.getByRole("button", { name: /Adopt as one batch/ });
    await res.evaluate((el) => el.scrollIntoView({ behavior: "smooth", block: "end" }));
    await sleep(900);
    await scrollBy(60, 500);
    // glide to it where it sits (point() would re-centre it and bring the empty spread's hint into frame)
    const rb = await res.boundingBox();
    if (rb) await glide(rb.x + rb.width / 2, rb.y + rb.height / 2);
  });
  await beat("s3.4", async () => {
    const sbs = btn(/Side by side/);
    if (await sbs.count()) { await tap(sbs); await settle(1200); await glide(W * 0.75, H * 0.45); await sleep(800); await glide(W * 0.35, H * 0.5); }
    const adopt = page.getByRole("button", { name: /Adopt as one batch/ }).first();
    await tap(adopt);
    const d = dialog();
    await d.waitFor();
    await d.locator("select").first().selectOption("STANDALONE");
    await typeInto(d.locator("textarea").first(), "Checked to the signed audited accounts", 18);
    await tap(d.getByRole("button", { name: /^Adopt \d+ figures/ }));
    await toast(/Adopted as one batch/i, 60000);
    await settle(1000);
  });
  await as("credit.officer", async () => {
    await open("spreading", R);
    const sbs = btn(/Single pane|Side by side/);
    void sbs;
  });
  await beat("s3.5", async () => {
    await tap(btn("Confirm spread"));
    const d = page.locator('[role="dialog"]');
    if (await d.count()) await tap(d.getByRole("button", { name: /Confirm/ }).last());
    await toast(/confirmed/i, 60000);
    await settle(1200);
    const dscr = vis("text=/4\\.57/");
    if (await dscr.count()) await point(dscr);
  });
};

SCENES.s4 = async () => {
  const R = state.dealRef;
  await as("analyst.user", () => open("workspace", R, "?focus=section:rating"));
  await beat("s4.1", async () => {
    await tap(btn("Rate"));
    const d = page.locator('[role="dialog"]');
    await d.waitFor({ timeout: 4000 }).catch(() => {});
    if (await d.count()) await tap(d.getByRole("button", { name: "Rate" }).last());
    await toast(/Rating produced/i, 60000);
    await settle(1000);
    const g = vis("text=/0\\.05\\s?%/");
    if (await g.count()) await point(g);
  });
  await cut(() => open("risklab", R, "?focus=tab:rag"));
  await beat("s4.2", async () => {
    await tap(btn("Assess RAG"));
    await toast(/RAG|assess/i, 30000);
    await settle(900);
    const n = vis("text=/drives|driven|because|factor/i");
    if (await n.count()) await point(n, 0.2, 0.5);
  });
  await cut(() => open("risklab", R, "?focus=tab:macro"));
  await beat("s4.3", async () => {
    const preset = btn(/Stagflation/);
    if (await preset.count()) await tap(preset);
    await sleep(500);
    await tap(btn("Run macro impact"));
    await toast(/macro|impact/i, 30000);
    await settle(900);
    const u = vis("text=/UNCHANGED/");
    if (await u.count()) await point(u);
  });
  await as("credit.officer", () => open("workspace", R, "?focus=section:rating"));
  // Each step runs when its control is enabled (on a fresh case it always is; a re-run skips what is done).
  const ready = async (l) => {
    const ok = (await l.count()) > 0 && (await l.isEnabled().catch(() => false));
    if (!ok) { sceneRec.warnings.push({ beat: "s4.4", hits: [`skipped a step: ${l}`] }); console.log(`   !! skipped a step: ${l}`); }
    return ok;
  };
  const confirmIn = async (name) => {
    const d = page.locator('[role="dialog"]');
    await d.waitFor({ timeout: 4000 }).catch(() => {});
    if (await d.count()) await tap(d.getByRole("button", { name }).last());
  };
  await beat("s4.4", async () => {
    const cr = btn("Confirm rating");
    if (await ready(cr)) { await tap(cr); await confirmIn("Confirm rating"); await toast(/Rating confirmed/i, 60000); }
    await cut(async () => {
      await open("workspace", R, "?focus=section:capital");
      const cc = btn("Compute capital");
      if (await ready(cc)) {
        await cc.click();
        const d2 = page.locator('[role="dialog"]');
        await d2.waitFor({ timeout: 4000 }).catch(() => {});
        if (await d2.count()) await d2.getByRole("button", { name: "Compute capital" }).last().click();
        await toast(/Capital computed/i, 60000);
      }
      await open("workspace", R, "?focus=section:pricing");
    });
    const cp = btn("Compute price");
    if (await ready(cp)) { await tap(cp); await confirmIn("Compute price"); await toast(/Pricing computed/i, 60000); await settle(800); }
    await cut(() => open("pricinglab", R));
    const opt = btn("Optimise");
    if (await ready(opt)) { await tap(opt); await settle(900); await scrollBy(260); }
    const acc = btn("Accept price of record");
    if (await ready(acc)) {
      await tap(acc);
      await confirmIn(/Accept/);
      await toast(/accept/i, 30000);
      await settle(600);
    }
  });
};

SCENES.s5 = async () => {
  const R = state.dealRef;
  await as("credit.officer", () => open("covenants", R));
  await beat("s5.1", async () => {
    const ta = field("Covenant clauses (free text from the CP)");
    await point(ta);
    await ta.fill(paste("covenants.txt"));
    await sleep(500);
    await tap(btn("Extract covenants"));
    const ex = card("Extraction from CP text");
    await ex.getByRole("button", { name: "Confirm…" }).first().waitFor({ timeout: 60000 });
    await show(ex.getByRole("button", { name: "Confirm…" }).first(), "center");
    await tap(ex.getByRole("button", { name: "Confirm…" }).first());
    await dialog().waitFor();
    await sleep(500);
    await tap(dialog().getByRole("button", { name: "Confirm covenant" }));
    await toast(/Covenant of record created/i, 30000);
    await cut(async () => {
      for (let g = 0; g < 10; g++) {
        await settle(700);
        const b = card("Extraction from CP text").getByRole("button", { name: "Confirm…" });
        if (!(await b.count())) break;
        await b.first().click();
        await dialog().waitFor();
        await dialog().getByRole("button", { name: "Confirm covenant" }).click();
        await toast(/Covenant of record created/i, 30000);
        await dialog().waitFor({ state: "detached", timeout: 10000 }).catch(() => {});
      }
    });
  });
  await as("analyst.user", () => open("commentary", R));
  await beat("s5.2", async () => {
    const draftPanel = page.locator(".panel, .card").filter({ has: page.locator("text=Draft a section") }).last();
    await draftPanel.evaluate((el) => { const top = el.getBoundingClientRect().top; const c = document.querySelector(".content");
      const t = (c && c.scrollHeight > c.clientHeight + 4) ? c : document.scrollingElement; t.scrollBy({ top: top - 96, behavior: "smooth" }); });
    await sleep(900);
    await choose("Section", "financial_commentary", draftPanel);
    await tap(btn("Draft commentary"));
    await toast(/drafted/i, 30000);
    await settle(900);
    await scrollBy(300);
    const n = vis("text=/debt service cover stands at/i");
    if (await n.count()) await point(n, 0.2, 0.5);
    await cut(async () => {
      for (const s of ["structure_commentary", "risk_commentary"]) {
        await choose("Section", s, page.locator(".panel, .card").filter({ has: page.locator("text=Draft a section") }).last(), { glideTo: false });
        await btn("Draft commentary").click();
        await toast(/drafted/i, 30000);
        await settle(500);
      }
    });
  });
  await as("credit.officer", () => open("commentary", R));
  await beat("s5.3", async () => {
    const entry = page.getByRole("button", { name: "Confirm" }).first();
    await show(entry);
    await scrollBy(-160);
    const n = vis("text=/debt service cover stands at/i");
    if (await n.count()) await point(n, 0.3, 0.5);
    await sleep(500);
    await tap(page.getByRole("button", { name: "Confirm" }).first());
    await dialog().waitFor();
    await sleep(500);
    await tap(dialog().getByRole("button", { name: "Confirm" }).last());
    await toast(/Commentary confirmed/i, 30000);
    await cut(async () => {
      for (let g = 0; g < 6; g++) {
        await settle(600);
        const b = page.getByRole("button", { name: "Confirm" });
        if (!(await b.count())) break;
        await b.first().click();
        await dialog().waitFor();
        await dialog().getByRole("button", { name: "Confirm" }).last().click();
        await toast(/Commentary confirmed/i, 30000);
        await dialog().waitFor({ state: "detached", timeout: 10000 }).catch(() => {});
      }
    });
  });
  await as("analyst.user", () => open("creditproposal", R));
  await beat("s5.4", async () => {
    await tap(btn("Generate proposal"));
    await toast(/generated|proposal/i, 60000);
    await settle(1200);
    await scrollBy(380);
    await cut(async () => { await signIn("credit.officer"); await open("creditproposal", R); });
    const so = btn("Sign off proposal");
    await show(so);
    await tap(so);
    await dialog().waitFor();
    await sleep(500);
    await tap(dialog().getByRole("button", { name: "Sign off" }).last());
    await toast(/sign/i, 30000);
    await settle(600);
    // end on the signed-off proposal itself
    const doc = vis("text=/^Credit proposal · HLX-/");
    if (await doc.count()) { await doc.evaluate((el) => el.scrollIntoView({ behavior: "smooth", block: "start" })); await sleep(900); await scrollBy(-90, 500); }
  });
};

SCENES.s6 = async () => {
  const R = state.dealRef;
  await as("credit.ops", () => open("workspace", R, "?focus=section:approval"));
  await beat("s6.1", async () => {
    await tap(btn("Route for approval"));
    const d = page.locator('[role="dialog"]');
    await d.waitFor({ timeout: 4000 }).catch(() => {});
    if (await d.count()) await tap(d.getByRole("button", { name: "Route for approval" }).last());
    await toast(/Routed for approval/i, 60000);
    await settle(1200);
    const bc = vis("text=/Board committee/i");
    if (await bc.count()) await point(bc);
    const q = vis("text=/quorum/i");
    if (await q.count()) { await sleep(500); await point(q); }
  });
  const vote = async (onCamera) => {
    await (onCamera ? tap : (l) => l.click())(btn("Approve with conditions"));
    const d = dialog();
    await d.waitFor();
    const rat = field("Rationale (audited)", d), cond = field("Conditions (one per line)", d);
    if (onCamera) {
      await typeInto(rat, "Strong coverage (DSCR 4.57x) and low leverage; secured on the Chakan plant.", 14);
      await typeInto(cond, "First pari passu charge on the Chakan plant\nDSCR to be maintained at or above 1.30x", 12);
      await tap(d.getByRole("button", { name: /^Cast vote/ }));
    } else {
      await rat.fill("Coverage and security are strong; agree with the conditions proposed.");
      await cond.fill("First pari passu charge on the Chakan plant\nDSCR to be maintained at or above 1.30x");
      await d.getByRole("button", { name: /^Cast vote/ }).click();
    }
    return toast(/Vote recorded/i, 60000);
  };
  await as("cro", () => open("committee", R));
  await beat("s6.2", async () => {
    await vote(true);
    await cut(async () => { await signIn("board.member"); await open("committee", R); await vote(false); await settle(1500); });
    const dec = vis("text=/Approve with conditions|Conditionally approved/i");
    if (await dec.count()) await point(dec);
    await scrollBy(320);
  });
};

SCENES.s7 = async () => {
  const R = state.dealRef;
  await as("credit.officer", () => open("docgen", R));
  await beat("s7.1", async () => {
    await choose("Template", "SANCTION_LETTER");
    await tap(btn("Generate draft"));
    await toast(/generated/i, 60000);
    await settle(1000);
    await scrollBy(300);
    await cut(async () => {
      await signIn("cad.maker"); await open("docgen", R);
      await page.locator("table tbody tr", { hasText: /Sanction/i }).first().click().catch(() => {});
      await settle(700);
    });
    await tap(btn("Confirm…"));
    const d = page.locator('[role="dialog"]');
    await d.waitFor({ timeout: 4000 }).catch(() => {});
    if (await d.count()) await tap(d.getByRole("button", { name: "Confirm and lock" }).last());
    await toast(/confirm|lock/i, 60000);
    await settle(600);
  });
  await as("cad.maker", () => open("cad", R));
  await beat("s7.2", async () => {
    await tap(btn("+ Open case"));
    const d = dialog();
    await d.waitFor();
    await choose("Case type", "NEW", d);
    await tap(d.getByRole("button", { name: "Open case" }));
    await toast(/opened|case/i, 60000);
    await settle(1200);
    const comply = () => page.getByRole("button", { name: "Comply…" });
    await show(comply().first());
    await tap(comply().first());
    await dialog().waitFor();
    await typeInto(field("Evidence reference (DMS)", dialog()), "DMS/KESTREL/2026/001", 22);
    await tap(dialog().getByRole("button", { name: "Mark complied" }));
    await toast(/Item marked complied/i, 30000);
    await cut(async () => {
      for (let g = 2; g < 40; g++) {
        await settle(500);
        if (!(await comply().count())) break;
        await comply().first().click();
        await dialog().waitFor();
        await field("Evidence reference (DMS)", dialog()).fill(`DMS/KESTREL/2026/${String(g).padStart(3, "0")}`);
        await dialog().getByRole("button", { name: "Mark complied" }).click();
        await toast(/Item marked complied/i, 30000);
        await dialog().waitFor({ state: "detached", timeout: 10000 }).catch(() => {});
      }
      await signIn("cad.checker"); await open("cad", R);
    });
    const done = btn("Complete checklist");
    await show(done);
    await tap(done);
    const d2 = page.locator('[role="dialog"]');
    await d2.waitFor({ timeout: 4000 }).catch(() => {});
    if (await d2.count()) await tap(d2.getByRole("button", { name: "Complete checklist" }).last());
    await toast(/completed|Checklist complete/i, 60000);
    await settle(700);
  });
  await cut(() => open("limits", R));
  await beat("s7.3", async () => {
    await tap(btn("Build tree"));
    const d = page.locator('[role="dialog"]');
    await d.waitFor({ timeout: 4000 }).catch(() => {});
    if (await d.count()) await tap(d.getByRole("button", { name: "Build tree" }).last());
    await toast(/tree|built/i, 60000);
    await settle(1000);
    await scrollBy(260);
    await cut(() => open("cad", R));
    await tap(btn("Trigger limit release…"));
    const r = dialog();
    await r.waitFor();
    for (const lbl of ["Processing fee amortised", "Lien marked", "Cash margin captured"]) {
      const cb = r.locator("label", { hasText: lbl }).locator('input[type="checkbox"]');
      if (await cb.count()) { await point(cb); await cb.check(); await sleep(200); }
    }
    await typeInto(field("Comment", r), "Security perfected; sanction letter accepted.", 14);
    await tap(r.getByRole("button", { name: "Trigger limit release" }));
    await toast(/Limit release/i, 60000);
    await cut(async () => { await btn("Build monitoring register").click(); await toast(/monitoring item/i, 60000); });
  });
  await as("credit.ops", () => open("disbursement", R));
  await beat("s7.4", async () => {
    await tap(btn("Seed from CP_MASTER"));
    await toast(/seed|condition/i, 60000);
    await settle(1000);
    const clear = () => page.getByRole("button", { name: "Clear…" });
    const clearOne = async (n, onCamera) => {
      await (onCamera ? tap : (l) => l.click())(clear().first());
      const d = dialog();
      await d.waitFor();
      const sel = field("Evidence document", d);
      if (await sel.count() && await sel.evaluate((el) => el.tagName === "SELECT" && el.options.length > 1)) await sel.selectOption({ index: 1 });
      else await d.locator("label.field").filter({ hasText: /evidence reference/i }).locator("input").first().fill(`DMS/KESTREL/CP/${String(n).padStart(2, "0")}`);
      if (onCamera) await sleep(500);
      await (onCamera ? tap : (l) => l.click())(d.getByRole("button", { name: "Clear condition" }));
      await toast(/cleared/i, 30000);
      await d.waitFor({ state: "detached", timeout: 10000 }).catch(() => {});
    };
    await show(clear().first());
    await clearOne(1, true);
    await cut(async () => { for (let n = 2; n < 30; n++) { await settle(500); if (!(await clear().count())) break; await clearOne(n, false); } await settle(600); });
    const gate = vis("text=/GATE OPEN/i");
    if (await gate.count()) await point(gate);
    await tap(btn("Request drawdown…"));
    const d = dialog();
    await d.waitFor();
    await typeInto(d.locator("label.field").filter({ hasText: /Drawdown amount/ }).locator("input"), "500000000", 40);
    await typeInto(field("Purpose", d), "First tranche: forging line equipment", 14);
    await tap(d.getByRole("button", { name: "Request drawdown" }));
    await toast(/Drawdown requested/i, 60000);
    await cut(async () => {
      await signIn("credit.officer"); await open("disbursement", R);
      await btn("Authorize…").click();
      const a = page.locator('[role="dialog"]'); await a.waitFor({ timeout: 4000 }).catch(() => {});
      if (await a.count()) await a.getByRole("button", { name: "Authorize" }).last().click();
      await toast(/authorized/i, 60000);
      await signIn("treasury.ops"); await open("disbursement", R);
    });
    await tap(btn("Release…"));
    const rl = page.locator('[role="dialog"]');
    await rl.waitFor({ timeout: 4000 }).catch(() => {});
    if (await rl.count()) await tap(rl.getByRole("button", { name: "Release" }).last());
    await toast(/released/i, 60000);
    await cut(() => open("limits", R));
    const util = vis("text=/utili[sz]/i");
    if (await util.count()) await point(util);
  });
};

SCENES.s8 = async () => {
  const R = state.dealRef;
  await as("credit.officer", () => open("covenants", R));
  await beat("s8.1", async () => {
    const ta = field("Compliance certificate (borrower-submitted)");
    await show(ta);
    await point(ta);
    await ta.fill(paste("compliance_certificate.txt"));
    await sleep(400);
    await tap(btn("Assess certificate"));
    await toast(/assess/i, 60000);
    await settle(1200);
    const c = card("Compliance certificate assessment");
    await show(c, "start");
  });
  await beat("s8.2", async () => {
    const r = vis("text=/recompute/i");
    if (await r.count()) await point(r);
    await scrollBy(240);
    const b = card("Compliance certificate assessment").getByRole("button", { name: "Confirm…" }).first();
    if (await b.count()) {
      await tap(b);
      await dialog().waitFor();
      await sleep(400);
      await tap(dialog().getByRole("button", { name: /^Confirm$/ }).last());
      await toast(/confirm|assessment/i, 30000);
    }
    await cut(async () => {
      for (let g = 0; g < 8; g++) {
        await settle(600);
        const x = card("Compliance certificate assessment").getByRole("button", { name: "Confirm…" });
        if (!(await x.count())) break;
        await x.first().click();
        await dialog().waitFor();
        await dialog().getByRole("button", { name: /^Confirm$/ }).last().click();
        await toast(/confirm|assessment/i, 30000);
        await dialog().waitFor({ state: "detached", timeout: 10000 }).catch(() => {});
      }
    });
  });
  // The sanctioned, drawn deal is booked to the portfolio off camera (the 360 view aggregates booked exposure).
  await as("credit.officer", async () => {
    await open("workspace", R, "?focus=section:booking");
    const bk = btn("Book exposure");
    if ((await bk.count()) && (await bk.isEnabled().catch(() => false))) {
      await bk.click();
      const d = dialog();
      await d.waitFor({ timeout: 6000 }).catch(() => {});
      if (await d.count()) {
        const dpd = d.locator("input").first();
        if (await dpd.count()) await dpd.fill("0");
        await d.getByRole("button", { name: "Book exposure" }).last().click();
      }
      await toast(/Exposure booked/i, 30000);
    } else { sceneRec.warnings.push({ beat: "s8.3", hits: ["Book exposure not available"] }); console.log("   !! Book exposure not available"); }
  });
  await as("portfolio.manager", () => open("monitoring", R));
  await beat("s8.3", async () => {
    await glide(W * 0.45, H * 0.4);
    await scrollBy(300, 1100);
    await cut(() => open("customer360", R));
    await glide(W * 0.55, H * 0.45);
    await scrollBy(320, 1100);
  });
  await beat("s8.4", async () => {
    await tap(page.locator('.topbar button:has-text("Credit Intel")').first());
    await sleep(700);
    const box = page.locator(`input[placeholder^="Ask about"], textarea[placeholder^="Ask about"]`).first();
    await box.waitFor({ timeout: 10000 });
    await typeInto(box, "Summarise this deal", 45);
    await page.keyboard.press("Enter");
    await settle(1500);
    const ans = vis("text=/From the case's own records/");
    if (await ans.count()) await point(ans, 0.3, 0.5);
  });
};

SCENES.s9 = async () => {
  const R = state.dealRef;
  await as("compliance.officer", () => open("audit"));
  await beat("s9.1", async () => {
    await typeInto(field("Counterparty / text"), R, 30);
    await tap(btn("Apply filters"));
    await settle(1500);
    const h = vis("text=/\\bHUMAN\\b/");
    if (await h.count()) await point(h);
    await scrollBy(320, 1200);
  });
  await cut(() => open("workspace", R));
  await beat("s9.2", async () => {
    await glide(W * 0.5, H * 0.4, 900);
    await scrollBy(260, 1400);
    await sleep(800);
  });
};

/* ------------------------------------------------------------------ run */
browser = await chromium.launch();
context = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
await context.addInitScript(INIT);
page = await context.newPage();
page.on("pageerror", (e) => console.log(`   page error: ${String(e?.message || e).slice(0, 160)}`));
await page.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
cdp = await context.newCDPSession(page);
cdp.on("Page.screencastFrame", ({ data, metadata, sessionId }) => {
  cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
  onFrame(Buffer.from(data, "base64"), metadata?.timestamp ?? clock());
});
await cdp.send("Page.startScreencast", { format: "jpeg", quality: 88, maxWidth: W, maxHeight: H, everyNthFrame: 1 });

const order = BEATS.scenes.map((s) => s.id);
let failed = null;
for (const id of order) {
  if (id < FROM || id > TO) continue;
  const meta = BEATS.scenes.find((s) => s.id === id);
  const dir = path.join(OUT, id);
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(path.join(dir, "frames"), { recursive: true });
  sceneRec = { id, title: meta.title, dir, frames: path.join(dir, "frames"), start: clock(), beats: [], cuts: [], warnings: [] };
  cutTotal = 0; frameNo = 0; lastSaved = 0; pending = null;
  console.log(`\n== ${id} ${meta.title}`);
  try {
    await SCENES[id]();
  } catch (e) {
    failed = `${id}: ${String(e?.message || e).split("\n")[0]}`;
    console.log(`   FAILED ${failed}`);
    await page.screenshot({ path: path.join(dir, "failed.png") }).catch(() => {});
  }
  await sleep(500);
  if (inCut) inCut = false;
  sceneRec.end = clock();
  fs.writeFileSync(path.join(dir, "scene.json"), JSON.stringify({ id, title: meta.title, start: sceneRec.start, end: sceneRec.end,
    beats: sceneRec.beats, cuts: sceneRec.cuts, warnings: sceneRec.warnings, failed: failed && failed.startsWith(id) ? failed : null }, null, 1));
  const onCam = sceneRec.end - sceneRec.start - sceneRec.cuts.reduce((a, [x, y]) => a + (y - x), 0);
  console.log(`   ${id}: ${onCam.toFixed(1)}s on camera, ${sceneRec.cuts.length} cut(s), ${frameNo} frames, ${sceneRec.warnings.length} warning(s)`);
  sceneRec = null;
  save();
  if (failed) break;
}
await cdp.send("Page.stopScreencast").catch(() => {});
await browser.close();
console.log(failed ? `\nstopped: ${failed}` : "\nall scenes recorded");
process.exit(failed ? 1 : 0);
