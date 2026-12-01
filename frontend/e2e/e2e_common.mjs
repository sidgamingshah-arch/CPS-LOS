/**
 * Shared helpers for the browser e2e scripts (browser_smoke, ui_contract_sweep, contract_fixtures).
 *
 *  - registry(): the screen registry parsed straight out of src/screens.ts, so the smoke and the
 *    sweep assert the SAME labels the app renders (no second hand-maintained list to drift).
 *  - chromePath(): the pre-installed Chromium (PLAYWRIGHT_BROWSERS_PATH) or Playwright's own.
 *  - loadPlaywright(): playwright-core (the devDependency) or playwright, whichever resolves.
 *  - login(page): the Login screen → app shell (persona select when security.mode === none).
 *  - gotoView(page, key, label): hash navigation that waits until the SHELL shows that screen
 *    (critic correction 1 — never localStorage + reload, which a hash in the URL would override).
 */
import fs from "fs";
import path from "path";
import { createRequire } from "module";
import { fileURLToPath } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const FRONTEND = path.resolve(HERE, "..");

export const BASE = process.env.E2E_BASE_URL || "http://localhost:5173";
export const GW = process.env.E2E_GATEWAY_URL || "http://localhost:8080";
export const ACTOR = process.env.E2E_ACTOR || "demo.user";

/** The registry group of the five case-navigator stage hubs (screens.ts CASE_GROUP). */
export const CASE_GROUP = "Case";

/**
 * Parse S("key", "Label", "Group", <scope>, "context", …, { nav: false }) entries of screens.ts.
 * `hubs` (default false) also returns the five stage hubs (group "Case"); every pre-existing suite
 * (ui_chains' S.modules, case_header, the module-mode sweep) keeps today's 75 screens by default.
 */
export function registry({ hubs = false } = {}) {
  const src = fs.readFileSync(path.join(FRONTEND, "src", "screens.ts"), "utf8");
  const out = [];
  const re = /\bS\(\s*"([\w-]+)",\s*"([^"]+)",\s*"([^"]+)",\s*(\w+),\s*"([\w-]+)",[\s\S]*?\)(?=,\s*\n)/g;
  let m;
  while ((m = re.exec(src))) {
    const body = m[0];
    if (!hubs && m[3] === CASE_GROUP) continue;
    out.push({
      key: m[1], label: m[2], group: m[3], context: m[5],
      nav: !/nav:\s*false/.test(body),
      aiCapability: (/aiCapability:\s*"([\w-]+)"/.exec(body) || [])[1],
    });
  }
  if (out.length < 60) throw new Error(`registry(): parsed only ${out.length} screens from src/screens.ts`);
  return out;
}

/**
 * The stage map (case-stages.ts has no imports, so node loads it directly with type stripping):
 * { STAGES, JOURNEY, stageOf, isHubKey, ... }. Async — `const S = await stageMap()`.
 */
export async function stageMap() {
  process.removeAllListeners("warning");
  return import(path.join(FRONTEND, "src", "case-stages.ts"));
}

export function chromePath() {
  const root = process.env.PLAYWRIGHT_BROWSERS_PATH;
  if (root && fs.existsSync(root)) {
    for (const d of fs.readdirSync(root)) {
      if (!d.startsWith("chromium")) continue;
      for (const bin of [["chrome-linux", "chrome"], ["chrome-mac", "Chromium.app/Contents/MacOS/Chromium"], ["chrome-win", "chrome.exe"]]) {
        const p = path.join(root, d, ...bin);
        if (fs.existsSync(p)) return p;
      }
    }
  }
  return undefined;
}

/**
 * `playwright` (whose bundled browser registry matches the pre-installed browsers) first, then the
 * `playwright-core` devDependency (which needs an explicit Chromium, see chromePath()).
 */
export function loadPlaywright() {
  const require = createRequire(path.join(FRONTEND, "package.json"));
  for (const name of ["playwright", "playwright-core"]) {
    try { return { name, pw: require(name) }; } catch { /* try the next */ }
  }
  throw new Error("neither playwright nor playwright-core is resolvable from frontend/");
}

export async function launch(viewport = { width: 1440, height: 900 }) {
  const { name, pw } = loadPlaywright();
  const exe = name === "playwright-core" ? chromePath() : undefined;
  const browser = await pw.chromium.launch(exe ? { executablePath: exe, headless: true, args: ["--no-sandbox"] } : {});
  const context = await browser.newContext({ viewport });
  const page = await context.newPage();
  return { browser, context, page };
}

/**
 * Sign in. `nav` (default "modules") boots with the `?nav=` override, so the actor signs in with that
 * navigation mode stored as their choice: every pre-existing suite keeps today's module shell, and a
 * case-mode pass passes { nav: "case" }. The app strips ?nav= from the URL on load.
 */
export async function login(page, actor = ACTOR, { nav = "modules" } = {}) {
  await page.goto(`${BASE}/?nav=${encodeURIComponent(nav)}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector('button:has-text("Sign in")', { timeout: 20000 });
  try { await page.selectOption("select", actor); } catch { /* SSO / single persona */ }
  await page.click('button:has-text("Sign in")');
  await page.waitForSelector(".topbar", { timeout: 25000 });
}

/** The screen the shell says is open: the browser tab's name (`<label> · Helix`, App.tsx) — the shell has no breadcrumb. */
export const SHELL_SCREEN_JS = `(document.title || "").replace(/ · Helix$/, "").trim() || null`;
export const shellScreen = (page) => page.evaluate(SHELL_SCREEN_JS);

/**
 * Open every Fold (`details.fold`, ui.tsx) inside `scope`, as a person reading that section would: a suite that reads
 * a section's innerText must open its folds first (innerText skips a closed fold's content; the content stays in the
 * DOM). With `within`, only the folds that contain an element matching it.
 */
export async function openFolds(page, scope = ".content", within = null) {
  await page.evaluate(({ scope, within }) => {
    for (const root of document.querySelectorAll(scope)) {
      for (const d of root.querySelectorAll("details.fold")) if (!within || d.querySelector(within)) d.open = true;
    }
  }, { scope, within });
}

/** Open the account menu (avatar) when it is closed: identity, By case / By module, Reset and Logout live there. */
export async function openUserMenu(page) {
  if (await page.locator(".user-menu-pop:not([hidden])").count()) return;
  await page.click(".user-menu-btn");
  await page.waitForSelector(".user-menu-pop:not([hidden])", { timeout: 5000 });
}

/** Open the All-screens panel beside the rail when it is closed (a pinned panel is always open). */
export async function openScreensPanel(page) {
  if (await page.locator("#nav-panel:not([hidden])").count()) return;
  await page.click(".nav-all-modules");
  await page.waitForSelector("#nav-panel:not([hidden])", { timeout: 5000 });
}

/**
 * Hash-navigate and wait until the shell renders that screen: the browser tab names it (the shell's
 * screen name), and — once a page unit has migrated the screen — its .page-header h1 equals the registry
 * label too.
 */
export async function gotoView(page, key, label, ref) {
  const hash = `#/${key}${ref ? `/${ref}` : ""}`;
  await page.goto(`${BASE}/${hash}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(
    ({ key, label }) => {
      const crumb = (document.title || "").replace(/ · Helix$/, "").trim();
      const view = document.querySelector(".content")?.getAttribute("data-view");
      return crumb === label && view === key;
    },
    { key, label }, { timeout: 15000 },
  );
  return page.evaluate(() => ({
    crumb: (document.title || "").replace(/ · Helix$/, "").trim() || null,
    h1: Array.from(document.querySelectorAll(".content .page-header h1")).map((h) => h.textContent?.trim() ?? ""),
    hash: location.hash,
  }));
}

/** Plain gateway JSON call (X-Actor only, as the python e2e suites do). */
export async function gw(method, p, body, actor = "rm.user") {
  const res = await fetch(GW + p, {
    method,
    headers: { "Content-Type": "application/json", ...(actor ? { "X-Actor": actor } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  return { status: res.status, data };
}
