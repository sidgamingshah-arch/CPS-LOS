#!/usr/bin/env node
/**
 * BRANDING on screen (Theme N), against a running Vite (:5173) and stack (:8080).
 *
 *  1. No active branding: the sign-in page shows the shipped brand ("Helix", no data-branded), <html> carries no
 *     inline style, the tab reads "Sign in · Helix".
 *  2. A branding approved by maker-checker (master.maker → master.checker) reaches a FRESH browser before sign-in (the
 *     open pre-login read): the sign-in brand shows the product name and the stored logo (a data: URI, never a link),
 *     the tab reads "Sign in · <product>", and the Studio tokens on <html> compute to the record's colours — while the
 *     provenance lanes (--ai / --human / --det) keep their shipped values.
 *  3. After sign-in: the brand mark shows the logo and product name, the browser tab "<screen> · <product>".
 *  4. Retired (active: false): on reload the shell is the shipped look again — no inline style, "Helix", the shipped
 *     title — even in the browser that cached the branding.
 * The branding is retired at the end whatever happened.
 */
import { BASE, launch, login, gw } from "./e2e_common.mjs";

const MAKER = "master.maker", CHECKER = "master.checker";
const LOGO = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAALUlEQVR4nGOskrdloCVgoqnpoxaMWjBqwagFoxaMWjBqwagFoxaMWjBqARUBALIWARZQeMmhAAAAAElFTkSuQmCC";
const PRODUCT = "Gulf Credit Studio";
const BRAND = {
  productName: PRODUCT, tagline: "Governed wholesale credit",
  palette: { "ocean-8": "#7a1f3d", "ocean-7": "#5c1730", "brand-deep": "#3b0f20", "accent-ink": "#6b1b36", "accent-quiet": "#f7e9ee" },
  logo: { dataUri: LOGO, alt: `${PRODUCT} logo` },
};
const LANES = { "--ai": "#6b3a8f", "--human": "#2e7d4f", "--det": "#2f5f8a" };
let pass = 0, fail = 0;
const check = (name, ok, detail = "") => {
  if (ok) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}  ${String(detail).slice(0, 400)}`); }
};

async function approve(payload, comment) {
  const sub = await gw("POST", "/config/api/masters/BRANDING", { recordKey: "DEFAULT", payload, comment }, MAKER);
  if (sub.status !== 200) throw new Error(`submit BRANDING: ${sub.status} ${JSON.stringify(sub.data)}`);
  const ap = await gw("POST", `/config/api/masters/records/${sub.data.id}/approve`, undefined, CHECKER);
  if (ap.status !== 200) throw new Error(`approve BRANDING: ${ap.status} ${JSON.stringify(ap.data)}`);
}
async function retire() {
  const cur = await gw("GET", "/config/api/masters/BRANDING/DEFAULT");
  if (cur.status === 200 && cur.data?.payload?.active !== false) await approve({ ...cur.data.payload, active: false }, "branding_ui: retire");
}
const vars = (page, names) => page.evaluate((ns) => {
  const cs = getComputedStyle(document.documentElement);
  return Object.fromEntries(ns.map((n) => [n, cs.getPropertyValue(n).trim().toLowerCase()]));
}, names);
async function signInPage(page) {
  await page.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector('button:has-text("Sign in")', { timeout: 20000 });
}
async function waitFor(fn, timeout = 10000) {
  const t0 = Date.now();
  let v;
  while (Date.now() - t0 < timeout) { v = await fn(); if (v) return v; await new Promise((r) => setTimeout(r, 250)); }
  return v;
}

const { browser } = await launch();
try {
  await retire();
  console.log("== 1. no active branding: the shipped look ==");
  const ctx0 = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const p0 = await ctx0.newPage();
  await signInPage(p0);
  await p0.waitForTimeout(800);
  check("sign-in brand is the shipped one", (await p0.textContent(".portal-brand"))?.trim() === "Helix"
    && (await p0.$(".portal-brand[data-branded]")) === null);
  check("<html> carries no inline style", (await p0.evaluate(() => document.documentElement.getAttribute("style"))) === null);
  check("the tab reads 'Sign in · Helix'", (await p0.title()) === "Sign in · Helix", await p0.title());
  await ctx0.close();

  console.log("== 2. an approved branding, before sign-in, in a fresh browser ==");
  await approve(BRAND, "branding_ui");
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  await signInPage(page);
  const branded = await waitFor(async () => (await page.$(".portal-brand[data-branded]")) !== null);
  check("the sign-in brand is the bank's", branded && (await page.textContent(".portal-brand"))?.includes(PRODUCT));
  const img = await page.getAttribute(".portal-brand img", "src").catch(() => null);
  check("the sign-in logo is the stored data: URI (never a link)", img === LOGO, img?.slice(0, 60));
  check("the tab reads 'Sign in · <product>'", (await waitFor(async () => (await page.title()) === `Sign in · ${PRODUCT}`)) === true,
    await page.title());
  const v = await vars(page, ["--ocean-8", "--ocean", "--ocean-7", "--brand-deep", "--surface-dark", "--accent-ink", "--accent-quiet", ...Object.keys(LANES)]);
  check("the Studio tokens compute to the record's colours",
    v["--ocean-8"] === "#7a1f3d" && v["--ocean-7"] === "#5c1730" && v["--brand-deep"] === "#3b0f20"
    && v["--surface-dark"] === "#3b0f20" && v["--accent-ink"] === "#6b1b36" && v["--accent-quiet"] === "#f7e9ee", JSON.stringify(v));
  check("--ocean (the accent everything reads) follows --ocean-8", v["--ocean"].includes("7a1f3d") || v["--ocean"].includes("var(--ocean-8)"), v["--ocean"]);
  check("the provenance lanes keep their shipped colours", Object.entries(LANES).every(([k, c]) => v[k] === c), JSON.stringify(v));
  const bg = () => page.evaluate(() => {
    const b = [...document.querySelectorAll("button")].find((x) => /Sign in/.test(x.textContent || ""));
    return b ? getComputedStyle(b).backgroundColor : null;
  });
  // the skin animates colour changes: wait for the transition to land
  const btnBg = (await waitFor(async () => ((await bg()) === "rgb(122, 31, 61)" ? "rgb(122, 31, 61)" : null), 5000)) ?? await bg();
  check("the primary button paints in the brand accent", btnBg === "rgb(122, 31, 61)", btnBg);

  console.log("== 3. after sign-in: brand mark and title ==");
  await page.selectOption("select", "demo.user").catch(() => {});
  await page.click('button:has-text("Sign in")');
  await page.waitForSelector(".topbar", { timeout: 25000 });
  const mark = await waitFor(async () => (await page.$(".rail-logo[data-branded]")) !== null);
  check("the brand mark is the bank's", mark && (await page.textContent(".rail-logo .brand-name b"))?.trim() === PRODUCT);
  check("the brand mark shows the stored logo", (await page.getAttribute(".rail-logo img.logo", "src").catch(() => null)) === LOGO);
  check("the tagline sits under the name", (await page.textContent(".rail-logo .brand-name small"))?.trim() === BRAND.tagline);
  const t = await waitFor(async () => { const x = await page.title(); return x.endsWith(` · ${PRODUCT}`) ? x : null; });
  check("the browser tab names the screen and the product", !!t, await page.title());

  console.log("== 4. retired: the shipped look comes back, even with a cached branding ==");
  await retire();
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForSelector(".topbar", { timeout: 25000 });
  const back = await waitFor(async () => (await page.$(".rail-logo[data-branded]")) === null
    && (await page.evaluate(() => document.documentElement.getAttribute("style"))) === null);
  check("the brand mark and <html> are the shipped ones again", back === true);
  check("the shipped name is back", (await page.textContent(".rail-logo .brand-name b"))?.trim() === "Helix");
  check("the tab ends ' · Helix' again", (await waitFor(async () => (await page.title()).endsWith(" · Helix"))) === true, await page.title());
  const after = await vars(page, ["--ocean-8"]);
  check("--ocean-8 is the shipped teal", after["--ocean-8"] === "#256c5e", after["--ocean-8"]);
  await ctx.close();
} catch (e) {
  fail++;
  console.log(`  FAIL  ${e.message}`);
} finally {
  try { await retire(); } catch (e) { console.log(`  WARN could not retire: ${e.message}`); }
  await browser.close();
}
console.log(`\nbranding UI: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
