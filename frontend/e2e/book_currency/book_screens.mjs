#!/usr/bin/env node
/**
 * Book-currency screens — browser checks against fixtures in the NEW portfolio-service shape.
 *
 *   python3 frontend/e2e/book_currency/build_fixtures.py          # once, from the live book (read-only GETs)
 *   E2E_BASE_URL=http://127.0.0.1:5194 node frontend/e2e/book_currency/book_screens.mjs \
 *        [--sets=mixed,unavail,aed,legacy] [--widths=1460,390]
 *
 * Needs the stack (gateway) and a Vite serving the UI. Every /portfolio/api/** read the screens make is served
 * from $BOOK_FIXTURES/<set>.json (default <tmp>/helix-book-fixtures; built by build_fixtures.py from the live
 * regression book in the portfolio-service book-currency shape); everything else goes to the live gateway.
 * Screenshots go to $BOOK_SHOTS (default <tmp>/helix-book-screens). Exit 1 on any failed check. Per set and width, it opens Portfolio
 * Dashboard, Portfolio MIS, Rating Transitions, Customer-360 (an AED deal), Credit Proposal (its peers, AED) and
 * Risk Lab (an ad-hoc peer subject with no currency), asserts the rendered currency truth, and screenshots.
 */
import fs from "fs";
import os from "os";
import path from "path";
import { launch, login, gotoView, GW, openFolds } from "../e2e_common.mjs";

const FIX = process.env.BOOK_FIXTURES || path.join(os.tmpdir(), "helix-book-fixtures");
const SHOTS = process.env.BOOK_SHOTS || path.join(os.tmpdir(), "helix-book-screens");
fs.mkdirSync(SHOTS, { recursive: true });
const arg = (k, d) => (process.argv.find((a) => a.startsWith(`--${k}=`)) || "").split("=")[1] || d;
const SETS = arg("sets", "mixed,unavail,aed,legacy").split(",");
const WIDTHS = arg("widths", "1460,390").split(",").map(Number);

let pass = 0, fail = 0;
const failures = [];
function check(name, ok, detail = "") {
  if (ok) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; failures.push(`${name} ${detail}`); console.log(`  FAIL  ${name}  ${String(detail).slice(0, 1500).replace(/\n/g, " | ")}`); }
}

function routeFor(fx) {
  return async (route) => {
    const u = new URL(route.request().url());
    const p = u.pathname;
    let key = null;
    if (fx[p + u.search]) key = p + u.search;
    else if (p === "/portfolio/api/peers" && u.searchParams.get("segment")) key = "/portfolio/api/peers?adhoc";
    else if (fx[p]) key = p;
    if (key && route.request().method() === "GET") {
      return route.fulfill({ status: 200, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: JSON.stringify(fx[key]) });
    }
    return route.continue();
  };
}

async function cardText(page, title) {
  return page.evaluate((title) => {
    const cards = Array.from(document.querySelectorAll(".content .card"));
    const c = cards.find((x) => x.querySelector(":scope > .flexbetween h3")?.textContent?.trim() === title);
    return c ? c.innerText : null;
  }, title);
}
async function waitCard(page, title, needle, timeout = 15000) {
  try {
    await page.waitForFunction(({ title, needle }) => {
      const cards = Array.from(document.querySelectorAll(".content .card"));
      const c = cards.find((x) => x.querySelector(":scope > .flexbetween h3")?.textContent?.trim() === title);
      return !!c && (!needle || c.innerText.includes(needle)) && !c.querySelector(".skeleton, .loading-state");
    }, { title, needle }, { timeout });
  } catch { /* the assertion reports it */ }
  return cardText(page, title);
}
const norm = (x) => String(x).replace(/ | /g, " ").toLowerCase();
const has = (t, s) => !!t && norm(t).includes(norm(s));
/** fmt.money (frontend/src/api.ts), replicated so the expected strings come from each fixture's own figures. */
const SYM = { INR: "₹", AED: "AED ", USD: "$", EUR: "€", GBP: "£" };
function money(v, ccy) {
  const sign = v < 0 ? "-" : "", a = Math.abs(v), sym = SYM[ccy] ?? (ccy ? ccy + " " : "");
  const sc = (n, dp, loc) => sign + sym + n.toLocaleString(loc, { minimumFractionDigits: 0, maximumFractionDigits: dp });
  if (ccy === "INR") return a >= 1e7 ? sc(a / 1e7, 2, "en-IN") + " Cr" : a >= 1e5 ? sc(a / 1e5, 2, "en-IN") + " L" : sc(a, 0, "en-IN");
  return a >= 1e9 ? sc(a / 1e9, 2, "en-US") + " Bn" : a >= 1e6 ? sc(a / 1e6, 2, "en-US") + " Mn" : a >= 1e3 ? sc(a / 1e3, 1, "en-US") + " K" : sc(a, 0, "en-US");
}
/** How many currency-BASIS chips (BookBasisChip labels) a card shows — one per card, never the corner chip twice. */
async function basisChips(page, title) {
  return page.evaluate((title) => {
    const cards = Array.from(document.querySelectorAll(".content .card"));
    const c = cards.find((x) => x.querySelector(":scope > .flexbetween h3")?.textContent?.trim() === title);
    if (!c) return -1;
    const re = /^(CONVERTED TO [A-Z]{3}|ALL [A-Z]{3}|TOTAL NOT STATED|CURRENCY BASIS NOT STATED|CURRENCY NOT CARRIED|[A-Z]{3} · (\d+ EXCLUDED|PARTIAL))$/;
    return Array.from(c.querySelectorAll(".status-chip")).filter((s) => re.test((s.textContent || "").trim())).length;
  }, title);
}
async function overflow(page) {
  return page.evaluate(() => document.body.scrollWidth - window.innerWidth);
}
async function shot(page, name) {
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: true });
}

const consoleErrors = [];
for (const set of SETS) {
  const fx = JSON.parse(fs.readFileSync(path.join(FIX, `${set}.json`), "utf8"));
  const meta = fx._meta;
  const S = fx["/portfolio/api/portfolio/summary"];
  const CIN = fx["/portfolio/api/portfolio/concentration?jurisdiction=IN-RBI"];
  const eadBy = S.eadByCurrency || {};
  const aedEad = eadBy.AED != null ? money(eadBy.AED, "AED") : null;
  const usdEad = eadBy.USD != null ? money(eadBy.USD, "USD") : null;
  const nExcl = CIN.excludedExposureCount ?? 0;
  const firstExcl = (CIN.excludedExposures || [])[0]?.split(" ")[0] ?? "";
  for (const w of WIDTHS) {
    console.log(`\n== ${set} @ ${w}px ==`);
    const { browser, context, page } = await launch({ width: w, height: 900 });
    page.on("pageerror", (e) => consoleErrors.push(`${set}@${w} pageerror ${e.message}`));
    page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource|404|403/.test(m.text())) consoleErrors.push(`${set}@${w} ${m.text()}`); });
    await context.route(`${GW}/portfolio/api/**`, routeFor(fx));
    await login(page);
    const tag = `${set}-${w}`;

    // ---------------- Portfolio Dashboard
    await gotoView(page, "dashboard", "Portfolio Dashboard");
    const book = await waitCard(page, "Book of record", "Total EAD");
    const staging = await waitCard(page, "IFRS 9 / Ind AS 109 staging", "Stage");
    const p360 = await waitCard(page, "Portfolio-360", "Total EAD");
    const conc = await waitCard(page, "Concentration vs limits", "Single-name");
    const stress = await waitCard(page, "Stress testing", "BASELINE");
    const seg = await waitCard(page, "Composition by segment", "EAD");
    await page.waitForTimeout(400);
    await shot(page, `dashboard-${tag}`);
    check(`${tag} dashboard: no horizontal overflow`, (await overflow(page)) <= 1, `${await overflow(page)}px`);
    if (set === "mixed") {
      check(`${tag} book of record: converted to INR at governed FX, as of`, has(book, "Converted to INR at governed FX, as of") && has(book, "CONVERTED TO INR"), book);
      check(`${tag} book of record: total EAD in INR`, has(book, money(S.totalEad, "INR")), book);
      check(`${tag} book of record: per-currency breakdown lists AED and USD unconverted`, has(book, "By currency") && has(book, aedEad) && has(book, usdEad), book);
      check(`${tag} staging: provision column in INR`, has(staging, "Provision (INR)"), staging);
      check(`${tag} portfolio-360: converted + by currency`, has(p360, "CONVERTED TO INR") && has(p360, aedEad), p360);
      check(`${tag} stress: ECL (INR) and the per-currency scenarios`, has(stress, "ECL (INR)") && has(stress, "By currency"), stress);
      check(`${tag} composition: EAD (INR) + By currency column`, has(seg, "EAD (INR)") && has(seg, "By currency"), seg);
      check(`${tag} concentration: exposure header in the view's currency`, has(conc, "Exposure (INR)") && has(conc, "Converted to INR"), conc);
    }
    if (set === "unavail") {
      check(`${tag} book of record: total not stated, reason names USD`, has(book, "Not stated") && has(book, "TOTAL NOT STATED") && has(book, "no governed rate for USD"), book);
      check(`${tag} book of record: per-currency breakdown shown instead`, has(book, "By currency") && has(book, aedEad) && has(book, usdEad), book);
      check(`${tag} book of record: warning Notice from the service`, has(book, "Currency notes from portfolio-service") && has(book, "has no rate converting USD into INR"), book);
      check(`${tag} book of record: never a 0 for the null total`, !/total ead\s*\n?\s*(₹)?0\b/i.test(book || ""), book);
      check(`${tag} staging: not-stated cells show the per-currency amounts`, has(staging, "Not stated ·"), staging);
      check(`${tag} stress: null outcomes read Not stated`, has(stress, "Not stated") && !has(stress, "—\n"), stress);
      check(`${tag} concentration: ${nExcl} exposures excluded and listed`, nExcl > 0 && has(conc, `${nExcl} exposure${nExcl === 1 ? "" : "s"} excluded`) && has(conc, firstExcl) && has(conc, `INR · ${nExcl} EXCLUDED`), conc);
      check(`${tag} composition: not stated, per-currency shown`, has(seg, "Not stated ·"), seg);
    }
    if (set === "aed") {
      check(`${tag} book of record: All AED, no ₹`, has(book, "ALL AED") && has(book, "All AED") && !has(book, "₹"), book);
      check(`${tag} book of record: total EAD in AED`, has(book, money(S.totalEad, "AED")), book);
      check(`${tag} staging / P360 / stress / composition carry no ₹`, ![staging, p360, stress, seg].some((t) => has(t, "₹")), [staging, p360, stress, seg].map((t) => (t || "").slice(0, 200)).join(" | "));
      check(`${tag} staging: provision in AED`, has(staging, "Provision (AED)") && has(staging, "AED "), staging);
      check(`${tag} no per-currency table on a single-currency book`, !has(book, "By currency"), book);
    }
    if (set === "legacy") {
      check(`${tag} book of record: legacy reads 'Currency basis not stated by the service'`, has(book, "Currency basis not stated by the service") && has(book, "CURRENCY BASIS NOT STATED"), book);
      check(`${tag} book of record: legacy figures have no currency symbol`, !has(book, "₹") && new RegExp(`total ead\\s*\\n\\s*${money(S.totalEad, "").replace(/[.$]/g, "\\$&").replace(/ /g, "\\s")}`, "i").test(norm(book)), book);
      check(`${tag} concentration: legacy still renders`, has(conc, "Single-name") && has(conc, "CURRENCY BASIS NOT STATED"), conc);
    }
    check(`${tag} dashboard: REPORTING CURRENCY NOT STATED chip is gone`, !has(await page.evaluate(() => document.querySelector(".content")?.innerText ?? ""), "REPORTING CURRENCY NOT STATED"));
    {
      const titles = ["Book of record", "Portfolio-360", "Concentration vs limits", "Multi-dimensional concentration", "Stress testing"];
      const n = {};
      for (const t of titles) n[t] = await basisChips(page, t);
      check(`${tag} dashboard: one basis chip per card (the corner's, not repeated on the basis line)`, titles.every((t) => n[t] === 1), JSON.stringify(n));
    }

    // ---------------- Portfolio MIS
    await gotoView(page, "mis", "Portfolio MIS");
    const mseg = await waitCard(page, "Composition by segment", "EAD");
    const mecl = await waitCard(page, "ECL by stage × jurisdiction", "Stage 1");
    const mconc = await waitCard(page, "Multi-dimensional concentration", "Dimension");
    await page.waitForTimeout(400);
    await shot(page, `mis-${tag}`);
    check(`${tag} mis: no horizontal overflow`, (await overflow(page)) <= 1, `${await overflow(page)}px`);
    const mtop = await page.evaluate(() => document.querySelector(".content")?.innerText ?? "");
    {
      const n = { ecl: await basisChips(page, "ECL by stage × jurisdiction"), conc: await basisChips(page, "Multi-dimensional concentration") };
      check(`${tag} mis: one basis chip per card (ECL, multi-dimensional concentration)`, n.ecl === 1 && n.conc === 1, JSON.stringify(n));
    }
    if (set === "mixed") {
      check(`${tag} mis: composition converted, ECL cells in INR with per-currency lines`, has(mseg, "EAD (INR)") && has(mecl, "Stage 1 (INR)") && has(mecl, "AED "), `${mseg}\n${mecl}`);
      check(`${tag} mis: header chip states the conversion`, has(mtop, "CONVERTED TO INR"), mtop.slice(0, 400));
    }
    if (set === "unavail") {
      check(`${tag} mis: ECL cells not stated, per-currency shown`, has(mecl, "Not stated ·") && has(mecl, "AED "), mecl);
      check(`${tag} mis: multi-dimensional concentration lists the excluded USD exposures`, has(mconc, "excluded") && has(mconc, "USD"), mconc);
    }
    if (set === "aed") check(`${tag} mis: ECL and composition in AED, no ₹`, has(mecl, "Stage 1 (AED)") && !has(mecl, "₹") && !has(mseg, "₹"), `${mseg}\n${mecl}`);
    if (set === "legacy") check(`${tag} mis: legacy composition and ECL render`, has(mseg, "EAD") && has(mecl, "Stage 1") && has(mtop, "CURRENCY BASIS NOT STATED"), mtop.slice(0, 300));

    // ---------------- Rating Transitions
    await gotoView(page, "ratingtransitions", "Rating Transitions");
    const pop = await waitCard(page, "Population & excluded rows", "Population");
    const notable = await waitCard(page, "Largest migrations", "Movement");
    await page.waitForTimeout(300);
    const rtAll = await page.evaluate(() => document.querySelector(".content")?.innerText ?? "");
    await shot(page, `ratingtransitions-${tag}`);
    check(`${tag} rating transitions: no horizontal overflow`, (await overflow(page)) <= 1, `${await overflow(page)}px`);
    if (set === "mixed") check(`${tag} rating transitions: EAD (INR), converted`, has(pop, "EAD (INR)") && has(rtAll, "Converted to INR at governed FX") && !has(rtAll, "EAD (currency not stated)"), pop);
    if (set === "unavail") {
      check(`${tag} rating transitions: the NO_GOVERNED_FX_RATE bucket is listed with its count`, has(pop, "No governed FX rate into INR") && new RegExp(`No governed FX rate into INR[\\s\\S]{0,12}?\\b${nExcl}\\s+Not stated`, "i").test(pop || ""), pop);
      check(`${tag} rating transitions: in-scope exposure reads Not stated (never 0)`, has(pop, "Not stated"), pop);
      const rtFx = (fx["/portfolio/api/rating-transitions"].excluded || []).find((b) => b.reason === "NO_GOVERNED_FX_RATE")?.count ?? 0;
      check(`${tag} rating transitions: the basis chip counts the excluded exposures`, rtFx > 0 && has(rtAll, `INR · ${rtFx} EXCLUDED`) && has(rtAll, `${rtFx} exposure${rtFx === 1 ? "" : "s"} excluded`), rtAll.slice(0, 600));
    }
    if (set === "aed") check(`${tag} rating transitions: matrix currency still INR (the reporting currency), all AED converted`, has(pop, "EAD (INR)"), pop);
    if (set === "legacy") check(`${tag} rating transitions: legacy keeps 'currency not stated'`, has(pop, "EAD (currency not stated)") && has(rtAll, "Currency basis not stated by the service"), pop);

    // ---------------- Customer-360 (AED deal)
    await gotoView(page, "customer360", "Customer-360", meta.aedRef);
    const prof = await page.waitForFunction(() => {
      const t = document.querySelector(".content")?.innerText ?? "";
      return /grade of record/i.test(t) ? t : null;
    }, null, { timeout: 15000 }).then((h) => h.jsonValue()).catch(() => null);
    await shot(page, `customer360-${tag}`);
    check(`${tag} customer-360: the AED deal's figures carry no ₹`, !!prof && !/EAD\s*\n\s*₹/.test(prof) && /EAD\s*\n\s*AED\s/.test(prof), (prof || "").slice(0, 600));
    if (set !== "legacy") check(`${tag} customer-360: currency is the exposure's own`, has(prof, "AED (exposure currency)"), (prof || "").slice(0, 600));

    // ---------------- Credit Proposal peers (booked AED subject)
    await gotoView(page, "creditproposal", "Credit Proposal", meta.aedRef).catch(() => null);
    // The peer view sits in a fold ("Show where this deal sits among comparable booked exposures"): open it as a reader would.
    await page.waitForSelector(".content .peer", { state: "attached", timeout: 20000 }).catch(() => null);
    await openFolds(page, ".content", ".peer");
    const peerTxt = await page.waitForFunction(() => {
      const el = document.querySelector(".content .peer");
      return el && el.innerText.includes("EAD") ? el.innerText : null;
    }, null, { timeout: 20000 }).then((h) => h.jsonValue()).catch(() => null);
    if (peerTxt) {
      await page.evaluate(() => document.querySelector(".content .peer")?.scrollIntoView());
      await shot(page, `creditproposal-peers-${tag}`);
      if (set === "legacy") check(`${tag} peers (legacy): EAD shows no ₹ (no currency stated)`, !/EAD[^\n]*\n[^\n]*₹/.test(peerTxt) && has(peerTxt, "Currency basis not stated by the service"), peerTxt.slice(0, 600));
      else check(`${tag} peers: EAD metric in AED, no ₹`, has(peerTxt, "EAD (AED)") && !has(peerTxt, "₹") && has(peerTxt, "AED "), peerTxt.slice(0, 600));
    } else {
      check(`${tag} peers: the Credit Proposal peer view rendered`, false, "no .peer block with EAD within 20s");
    }

    // ---------------- Risk Lab peers (ad-hoc subject, no currency → not positioned)
    if (set === "mixed") {
      await gotoView(page, "risklab", "Risk Lab", meta.inrRef).catch(() => null);
      await page.waitForSelector("#tab-peers", { timeout: 15000 }).then(() => page.click("#tab-peers")).catch(() => null);
      const rl = await page.waitForFunction(() => {
        const el = Array.from(document.querySelectorAll(".content .peer")).find((p) => p.innerText.includes("EAD"));
        return el ? el.innerText : null;
      }, null, { timeout: 20000 }).then((h) => h.jsonValue()).catch(() => null);
      if (rl) {
        await page.evaluate(() => Array.from(document.querySelectorAll(".content .peer")).find((p) => p.innerText.includes("EAD"))?.scrollIntoView());
        await shot(page, `risklab-peers-${tag}`);
        check(`${tag} risk lab peers: ad-hoc subject with no currency reads NOT POSITIONED with the service's reason`,
          has(rl, "NOT POSITIONED") && has(rl, "Pass currency= to position it"), rl.slice(0, 800));
      } else {
        check(`${tag} risk lab peers rendered`, false, "no Risk Lab peer block with EAD");
      }
    }
    await browser.close();
  }
}
check("no page errors / console errors on the book screens", consoleErrors.length === 0, consoleErrors.slice(0, 8).join("\n"));
console.log(`\n${"=".repeat(70)}\n  book currency screens: ${pass} passed, ${fail} failed\n${"=".repeat(70)}`);
if (fail) console.log(failures.map((f) => " - " + f.slice(0, 200)).join("\n"));
process.exit(fail ? 1 : 0);
