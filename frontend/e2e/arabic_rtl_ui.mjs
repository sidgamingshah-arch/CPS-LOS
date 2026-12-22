#!/usr/bin/env node
/**
 * Theme O on screen (docs/ARABIC-RTL.md, UI-CONTRACT §10A).
 *
 * Stack-free part (always; a private Vite on an OS-assigned port, the gateway answered in the browser):
 *   A. The default language is the shipped markup byte for byte: the primitives with the i18n layer loaded in `en`
 *      render exactly what they render with it never loaded, AND exactly what the primitives of 5d5377f (the commit
 *      before Theme O) rendered for the same scene (stackfree/harness-i18n.shipped.json); <html> carries no dir, and no
 *      direction-glyph class, <bdi> or dir is rendered.
 *   B. Arabic: <html lang="ar" dir="rtl">; term() translates a whole held text and leaves an unheld one in English;
 *      text controls get dir=auto, numbers dir=ltr, a control's own dir is kept; Stat / KeyValue / ValueView figures
 *      sit in <bdi dir="ltr">; DataTable text cells dir=auto, right-aligned cells dir=ltr, headers translated; the
 *      direction-glyph class (crumb, GovFlow / GovSplit arrows, a → link) is mirrored and nothing else is; :lang(ar)
 *      clears letter-spacing; the crumb runs right to left; the Arabic face is the bundled one and no request leaves
 *      the page's own origin.
 * Stack part (--stack; Vite on :5173 and the stack on :8080): a person picks العربية in the account menu — the shell
 *   turns right to left in Arabic with the sidebar on the inline-start (right) side; Counterparties' onboarding form
 *   shows its labels in Arabic with the English gone, and the Arabic legal name typed there computes direction: rtl;
 *   the counterparty onboarded through that form and a deal on it show in the Deal Pipeline — the typed name as
 *   typed, the money cell ltr and the same string as in English; the choice survives a reload and a NEW browser
 *   context (no stored copy: their own preference, read at sign-in); English restores the shell's text byte for byte
 *   with no <bdi> or [dir] the English shell did not render. The person's preference is set back to English at the
 *   end whatever happened.
 */
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { fakeGateway, launchBrowser, reporter, startVite } from "./stackfree_common.mjs";

/** The scene's markup as 5d5377f's primitives rendered it (see the file's _about): the default language's reference. */
const SHIPPED = JSON.parse(fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "stackfree",
  "harness-i18n.shipped.json"), "utf8")).markup;
/** Where two markups first differ, with a little context either side (a failure's detail). */
const firstDiff = (a, b) => {
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  return i === a.length && i === b.length ? "" : `at ${i}: now …${a.slice(Math.max(0, i - 60), i + 60)}… shipped …${b.slice(Math.max(0, i - 60), i + 60)}…`;
};

const R = reporter("arabic_rtl_ui");
const LANGUAGE = [
  { recordKey: "en", status: "ACTIVE", payload: { label: "English", nativeLabel: "English", direction: "ltr", script: "LATIN", default: true, active: true } },
  { recordKey: "ar", status: "ACTIVE", payload: { label: "Arabic", nativeLabel: "العربية", direction: "rtl", script: "ARABIC", default: false, active: true } },
];
const UI_TRANSLATION = [
  { recordKey: "ar:shell", status: "ACTIVE", payload: { language: "ar", namespace: "shell", illustrative: true, entries: { "Logout": "تسجيل الخروج", "Exposures": "التعرضات" } } },
  { recordKey: "ar:pipeline", status: "ACTIVE", payload: { language: "ar", namespace: "pipeline", illustrative: true, entries: { "Reference": "المرجع", "Counterparty": "الطرف المقابل", "Requested amount": "المبلغ المطلوب" } } },
  { recordKey: "ar:onboarding", status: "ACTIVE", payload: { language: "ar", namespace: "onboarding", illustrative: true, entries: { "Legal name": "الاسم القانوني" } } },
];

async function harness(browser, vite, lang) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const offOrigin = [];
  context.on("request", (r) => {
    const u = new URL(r.url());
    if (u.origin !== vite.base && u.origin !== "http://localhost:8080") offOrigin.push(r.url());
  });
  await fakeGateway(context, (req) => {
    if (req.path === "/config/api/masters/LANGUAGE") return { json: LANGUAGE };
    if (req.path === "/config/api/masters/UI_TRANSLATION") return { json: UI_TRANSLATION };
    if (req.path === "/config/api/preferences/me") return { json: { actor: "a.user", language: lang === "none" ? "en" : lang, source: "USER" } };
    return { json: [] };
  });
  const page = await context.newPage();
  await page.goto(`${vite.base}/e2e/stackfree/harness-i18n.html?lang=${lang}`);
  await page.waitForFunction(() => window.__ready === true && document.querySelector(".dt-table tbody tr"));
  await page.waitForTimeout(300);
  return { context, page, offOrigin };
}
const html = (page) => page.evaluate(() => ({ lang: document.documentElement.getAttribute("lang"), dir: document.documentElement.getAttribute("dir") }));
const markup = (page) => page.evaluate(() => document.getElementById("root").innerHTML.replace(/:r[0-9a-z]+:/g, ":id:"));
const transform = (page, sel) => page.evaluate((s) => [...document.querySelectorAll(s)].map((e) => getComputedStyle(e).transform), sel);

async function stackFree() {
  const vite = await startVite();
  const browser = await launchBrowser();
  try {
    R.section("A. the default language is the shipped markup");
    const none = await harness(browser, vite, "none");
    const en = await harness(browser, vite, "en");
    const mNone = await markup(none.page), mEn = await markup(en.page);
    R.check("with the i18n layer loaded in en, the markup equals the one with it never loaded", mNone === mEn, firstDiff(mEn, mNone));
    R.check("...and both equal the markup the primitives shipped before Theme O (5d5377f), byte for byte",
      mEn === SHIPPED && mNone === SHIPPED, firstDiff(mEn, SHIPPED) || firstDiff(mNone, SHIPPED));
    const hn = await html(en.page);
    R.check("<html> keeps the page's lang and carries no dir", hn.lang === "en" && hn.dir === null, JSON.stringify(hn));
    R.check("no <bdi> and no added dir under the default language",
      await en.page.evaluate(() => !document.querySelector("#root bdi") && !document.querySelector("#root [dir]:not(#f-own)")));
    R.check("no direction-glyph class is rendered in the default language (it is added only under rtl)",
      await en.page.evaluate(() => !document.querySelector("#root .dir-glyph")));
    await none.context.close(); await en.context.close();

    R.section("B. Arabic, right to left");
    const ar = await harness(browser, vite, "ar");
    const p = ar.page;
    const ha = await html(p);
    R.check('<html lang="ar" dir="rtl">', ha.lang === "ar" && ha.dir === "rtl", JSON.stringify(ha));
    R.check("term() translates a held text whole", (await p.textContent("#t-logout")) === "تسجيل الخروج");
    R.check("...and leaves an unheld text in English", (await p.textContent("#t-missing")) === "A text no catalogue holds");
    R.check("a Field label is translated", await p.evaluate(() => [...document.querySelectorAll("label")].some((l) => l.textContent?.includes("الاسم القانوني"))));
    R.check("a text control gets dir=auto", (await p.getAttribute("#f-text", "dir")) === "auto");
    R.check("a number control gets dir=ltr", (await p.getAttribute("#f-num", "dir")) === "ltr");
    R.check("a control's own dir is kept", (await p.getAttribute("#f-own", "dir")) === "ltr");
    R.check("a Stat value sits in <bdi dir=ltr>", await p.evaluate(() => document.querySelector("#stat bdi")?.getAttribute("dir") === "ltr"
      && document.querySelector("#stat bdi")?.textContent === "INR 1,25,00,000"));
    R.check("a KeyValue value sits in <bdi dir=ltr>", await p.evaluate(() => document.querySelector("#kv bdi")?.getAttribute("dir") === "ltr"));
    R.check("a ValueView number sits in <bdi dir=ltr>", await p.evaluate(() => document.querySelector("#vv bdi")?.getAttribute("dir") === "ltr"));
    R.check("a Stat label is translated", await p.evaluate(() => document.querySelector("#stat")?.textContent?.includes("التعرضات")));
    const cells = await p.evaluate(() => [...document.querySelectorAll(".dt-table tbody tr:first-child td")].map((td) => td.getAttribute("dir")));
    R.check("DataTable: text cells dir=auto, the right-aligned amount dir=ltr", cells[0] === "auto" && cells[1] === "auto" && cells[2] === "ltr", JSON.stringify(cells));
    R.check("a figure column's header and its values sit on the same (page end) edge", await p.evaluate(() => {
      const th = [...document.querySelectorAll(".dt-table th")][2], td = document.querySelector(".dt-table tbody tr td:nth-child(3)");
      return getComputedStyle(td).textAlign === "left" && ["left", "end"].includes(getComputedStyle(th).textAlign) && getComputedStyle(th).direction === "rtl";
    }));
    R.check("a Stat holding text (not a figure) is not forced left to right", await p.evaluate(() => !document.querySelector("#stat-text bdi")));
    R.check("DataTable headers in Arabic", await p.evaluate(() => {
      const t = [...document.querySelectorAll(".dt-table th")].map((th) => th.textContent ?? "").join("|");
      return t.includes("المرجع") && t.includes("الطرف المقابل") && t.includes("المبلغ المطلوب");
    }));
    const glyphs = await transform(p, ".dir-glyph");
    R.check("the direction-glyph class is mirrored: crumb, GovFlow, GovSplit, the → link (4 glyphs)",
      glyphs.length === 4 && glyphs.every((t) => t === "matrix(-1, 0, 0, 1, 0, 0)"), JSON.stringify(glyphs));
    R.check("nothing else is mirrored (badges, figures)", await p.evaluate(() =>
      [...document.querySelectorAll("#root .badge, #root bdi, #root .gov-pane-head *")].every((e) => !e.classList.contains("dir-glyph") && getComputedStyle(e).transform === "none")));
    R.check(":lang(ar) clears letter-spacing and text-transform, even set inline", await p.evaluate(() => {
      const probe = document.createElement("span"); probe.style.letterSpacing = "0.2em"; probe.style.textTransform = "uppercase"; probe.textContent = "x";
      document.getElementById("scene").appendChild(probe);
      const cs = getComputedStyle(probe); const out = [cs.letterSpacing, cs.textTransform]; probe.remove();
      return (out[0] === "normal" || out[0] === "0px") && out[1] === "none";
    }));
    R.check("...but an element marked lang=en inside keeps its tracking", await p.evaluate(() => {
      const probe = document.createElement("span"); probe.lang = "en"; probe.style.letterSpacing = "2px"; probe.textContent = "x";
      document.getElementById("scene").appendChild(probe);
      const ls = getComputedStyle(probe).letterSpacing; probe.remove(); return ls === "2px";
    }));
    R.check("the crumb runs right to left (its first item is right of its last)", await p.evaluate(() => {
      const kids = [...document.querySelectorAll(".crumb > *")];
      return kids[0].getBoundingClientRect().left > kids[kids.length - 1].getBoundingClientRect().left;
    }));
    const face = await p.evaluate(async () => {
      const loaded = await document.fonts.load('16px "IBM Plex Sans Arabic"', "ع");
      return { n: loaded.length, src: [...document.fonts].filter((f) => f.family.replace(/"/g, "") === "IBM Plex Sans Arabic").length };
    });
    R.check("the bundled IBM Plex Sans Arabic face loads for Arabic text", face.n >= 1 && face.src === 4, JSON.stringify(face));
    R.check("the Arabic page made no request outside its own origin (no font CDN)", ar.offOrigin.length === 0, ar.offOrigin.join(", "));
    await ar.context.close();
  } finally {
    await browser.close();
    await vite.close();
  }
}

/** Wait (bounded) until the texts under `sel` satisfy `pred`; the last read either way. */
async function settle(page, sel, pred, timeout = 10000) {
  const t0 = Date.now();
  let got = [];
  while (Date.now() - t0 < timeout) {
    got = await page.$$eval(sel, (els) => els.map((e) => (e.textContent || "").replace(/\s*\*$/, "").trim())).catch(() => []);
    if (pred(got)) return got;
    await page.waitForTimeout(250);
  }
  return got;
}

/** The shell's own text (textContent, so a closed menu counts too), where the sidebar sits, and every bidi mark. */
const shellCapture = (page) => page.evaluate(() => {
  const t = (s) => document.querySelector(s)?.textContent ?? null;
  const r = document.querySelector(".sidebar")?.getBoundingClientRect();
  return {
    text: { sidebar: t(".sidebar"), crumb: t(".crumb"), search: t(".topsearch"), menu: t(".user-menu"), mode: t(".mode-bar-text") },
    side: r ? { left: Math.round(r.left), right: Math.round(r.right), vw: window.innerWidth } : null,
    bdi: document.querySelectorAll("#root bdi").length,
    dirs: [...document.querySelectorAll("#root [dir]")].map((e) => `${e.tagName}|${e.getAttribute("dir")}|${e.className}`),
  };
});

/** The Deal Pipeline row of `ref` (filtered through the table's search): the named columns' text, dir and computed direction. */
async function pipelineRow(page, BASE, ref, headers) {
  const read = () => page.evaluate(({ ref, headers }) => {
    const ths = [...document.querySelectorAll(".dt-table thead th")].map((th) => (th.textContent || "").trim());
    const row = [...document.querySelectorAll(".dt-table tbody tr")].find((tr) => tr.querySelector(".ref")?.textContent === ref);
    if (!row) return null;
    const tds = [...row.querySelectorAll("td")];
    return headers.map((h) => {
      const td = tds[ths.indexOf(h)];
      return td ? { text: td.textContent, dir: td.getAttribute("dir"), css: getComputedStyle(td).direction } : null;
    });
  }, { ref, headers });
  for (let attempt = 0; attempt < 2; attempt++) {
    await page.goto(`${BASE}/#/deals`, { waitUntil: "domcontentloaded" });
    if (attempt) await page.reload({ waitUntil: "domcontentloaded" });   // a list cached before the deal existed
    await page.waitForSelector(".dt-search-input", { timeout: 20000 });
    await page.fill(".dt-search-input", ref);
    for (let i = 0; i < 24; i++) {
      const got = await read();
      if (got) return got;
      await page.waitForTimeout(250);
    }
  }
  return null;
}

async function stack() {
  const { BASE, launch, login, gw, openUserMenu } = await import("./e2e_common.mjs");
  const ACTOR = "rm.user";
  const SUF = String(Date.now()).slice(-6);
  const AR_NAME = `شركة الخليج للتجارة ${SUF}`;
  R.section("C. the shell, a person's own choice (live stack)");
  // The live Arabic catalogue, read as the UI reads it (first record wins), so the expected words are the governed ones.
  const tr = await gw("GET", "/config/api/masters/UI_TRANSLATION", undefined, ACTOR);
  const AR = {};
  for (const r of Array.isArray(tr.data) ? tr.data : []) {
    const p = r?.payload;
    if (!p || p.active === false || String(p.language ?? "").toLowerCase() !== "ar") continue;
    for (const [k, v] of Object.entries(p.entries ?? {})) if (typeof v === "string" && v && !(k in AR)) AR[k] = v;
  }
  const ar = (en) => AR[en] ?? en;
  await gw("PUT", "/config/api/preferences/me", { language: "en" }, ACTOR);   // start in English, whatever an earlier run left
  const { browser, page } = await launch();
  let ctx2 = null;
  try {
    await login(page, ACTOR);
    await page.click(".rail-logo");
    await page.waitForFunction(() => document.querySelector(".content")?.getAttribute("data-view") === "home", null, { timeout: 15000 });
    await page.waitForSelector(".user-menu-lang button", { state: "attached", timeout: 15000 }).catch(() => {});
    const english = await shellCapture(page);
    R.check("in English the sidebar sits on the left (the control for the rtl check below)", english.side && english.side.left <= 1,
      JSON.stringify(english.side));
    await openUserMenu(page);
    const btn = page.locator('.user-menu-lang button:has-text("العربية")');
    await btn.waitFor({ timeout: 15000 }).catch(() => {});   // the languages are read just after sign-in
    R.check("the account menu offers the governed languages by their own names", (await btn.count()) === 1
      && (await page.locator('.user-menu-lang button:has-text("English")').count()) === 1);
    await btn.click();
    await page.waitForFunction(() => document.documentElement.getAttribute("dir") === "rtl", null, { timeout: 15000 });
    R.check("choosing Arabic turns the shell right to left", (await page.evaluate(() => document.documentElement.lang)) === "ar");
    await openUserMenu(page);
    R.check("the account menu says the translation is illustrative", (await page.locator(".user-menu-lang-note").count()) === 1);
    R.check("the menu marks Arabic as chosen", (await page.locator('.user-menu-lang button[aria-pressed="true"]:has-text("العربية")').count()) === 1);
    R.check("the shell's own words are Arabic (Logout)", (await page.locator(`.user-menu-foot button:has-text("${ar("Logout")}")`).count()) === 1
      && ar("Logout") !== "Logout");
    const side = (await shellCapture(page)).side;
    R.check("the sidebar sits on the inline-start side: the right edge under rtl",
      !!side && side.left > side.vw / 2 && side.vw - side.right <= 20, JSON.stringify(side));
    const me = await gw("GET", "/config/api/preferences/me", undefined, ACTOR);
    R.check("the choice is the person's saved preference", me.status === 200 && me.data?.language === "ar" && me.data?.source === "USER", JSON.stringify(me.data));

    // Counterparties' onboarding form, in Arabic.
    await page.goto(`${BASE}/#/counterparties`, { waitUntil: "domcontentloaded" });
    await page.click('button:has-text("+ New counterparty")', { timeout: 20000 });
    await page.waitForSelector('[role="dialog"] .lbl', { timeout: 15000 });
    const shown = ["Legal name", "Legal form", "Jurisdiction", "Segment", "Relationship Manager (RM)"].filter((en) => ar(en) !== en);
    const labels = await settle(page, '[role="dialog"] .lbl', (t) => shown.every((en) => t.includes(ar(en))));
    R.check("the onboarding form's labels are Arabic (legal name, legal form, jurisdiction, segment, RM)",
      shown.length === 5 && shown.every((en) => labels.includes(ar(en))), JSON.stringify(labels));
    R.check("...with their English gone", !labels.some((l) => ["Legal name", "Legal form", "Jurisdiction", "Segment", "Sector", "Country",
      "Relationship Manager (RM)", "Registration / trade-licence no", "Borrower group (optional)"].includes(l)), JSON.stringify(labels));
    const dlg = page.locator('[role="dialog"]');
    const nameInput = dlg.locator('input[placeholder="e.g. Meridian Steel Ltd"]');
    await nameInput.fill(AR_NAME);
    const ctl = await nameInput.evaluate((el) => ({ dir: el.getAttribute("dir"), css: getComputedStyle(el).direction }));
    R.check("the Arabic legal name typed there computes direction: rtl (the control is dir=auto)", ctl.dir === "auto" && ctl.css === "rtl",
      JSON.stringify(ctl));
    let cp = null;
    try {
      await dlg.locator('select:has(option[value="IN-RBI"])').first().selectOption("IN-RBI");
      await dlg.locator('select:has(option[value="MID_CORPORATE"])').first().selectOption("MID_CORPORATE");
      const rm = dlg.locator('select[aria-label="Relationship Manager"]');
      if (await rm.count()) {
        const vals = await rm.evaluate((sel) => [...sel.options].map((o) => o.value).filter(Boolean));
        if (vals.length) await rm.selectOption(vals.includes(ACTOR) ? ACTOR : vals[0]);
      }
      await dlg.getByRole("button", { name: "Onboard", exact: true }).click({ timeout: 10000 });
      for (let i = 0; i < 40 && !cp; i++) {
        const l = await gw("GET", "/counterparty/api/counterparties", undefined, ACTOR);
        cp = (Array.isArray(l.data) ? l.data : []).find((c) => c?.legalName === AR_NAME) ?? null;
        if (!cp) await page.waitForTimeout(500);
      }
    } catch (e) { console.log(`  (onboarding through the form: ${String(e?.message ?? e).slice(0, 200)})`); }
    R.check("onboarding through the Arabic form stored the counterparty under the name as typed", !!cp, AR_NAME);
    const app = cp ? await gw("POST", "/origination/api/applications", {
      counterpartyId: cp.id, counterpartyRef: cp.reference, counterpartyName: cp.legalName, jurisdiction: "IN-RBI",
      segment: cp.segment ?? "MID_CORPORATE", facilityType: "TERM_LOAN", requestedAmount: 125000000, currency: "INR",
      tenorMonths: 60, purpose: "Capex", collateralType: "PROPERTY", collateralValue: 100000000, secured: true,
    }, ACTOR) : null;
    const ref = app?.status === 200 ? app.data?.reference : null;
    R.check("a deal on that counterparty (origination API)", !!ref, JSON.stringify(app?.data ?? null).slice(0, 200));

    // The Deal Pipeline, in Arabic.
    const arRow = ref ? await pipelineRow(page, BASE, ref, [ar("Counterparty"), ar("Requested amount")]) : null;
    R.check("the Deal Pipeline's headers are Arabic and the deal is listed", !!arRow && arRow.every(Boolean), JSON.stringify(arRow));
    R.check("the Arabic legal name shows in the pipeline as typed, its cell dir=auto and right to left",
      !!arRow?.[0] && arRow[0].text === AR_NAME && arRow[0].dir === "auto" && arRow[0].css === "rtl", JSON.stringify(arRow?.[0]));
    R.check("the money cell is ltr", !!arRow?.[1] && arRow[1].dir === "ltr" && arRow[1].css === "ltr", JSON.stringify(arRow?.[1]));

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector(".topbar", { timeout: 25000 });
    const kept = await page.waitForFunction(() => document.documentElement.getAttribute("dir") === "rtl", null, { timeout: 15000 })
      .then(() => true, () => false);
    R.check("a reload keeps Arabic", kept);
    R.check("the navigation is in Arabic (Quick access)", await page.evaluate((q) => document.body.innerText.includes(q), ar("Quick access"))
      && ar("Quick access") !== "Quick access");

    // A NEW browser context: no stored copy of anything, so Arabic can only come from the person's saved preference.
    ctx2 = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page2 = await ctx2.newPage();
    await page2.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
    await page2.waitForSelector('button:has-text("Sign in")', { timeout: 20000 });
    const before = await page2.evaluate(() => ({
      stored: [localStorage.getItem("helix.i18n.lang"), localStorage.getItem("helix.i18n.catalogue")],
      lang: document.documentElement.lang, dir: document.documentElement.getAttribute("dir"),
    }));
    R.check("a new browser context starts with no stored language or catalogue, its sign-in page in the default language",
      before.stored.every((v) => v === null) && before.lang === "en" && before.dir === null, JSON.stringify(before));
    await login(page2, ACTOR);
    const fresh = await page2.waitForFunction(() => document.documentElement.getAttribute("dir") === "rtl"
      && document.documentElement.lang === "ar", null, { timeout: 15000 }).then(() => true, () => false);
    R.check("...and once signed in it shows Arabic, right to left: the preference follows the person", fresh);
    await ctx2.close(); ctx2 = null;

    // Back to English: the shell's text byte for byte, and no bidi mark the English shell did not render.
    await openUserMenu(page);
    await page.locator('.user-menu-lang button:has-text("English")').click();
    await page.waitForFunction(() => !document.documentElement.hasAttribute("dir"), null, { timeout: 15000 });
    R.check("English restores <html> (no dir, lang en)", (await page.evaluate(() => document.documentElement.lang)) === "en");
    const enRow = ref ? await pipelineRow(page, BASE, ref, ["Counterparty", "Requested amount"]) : null;
    R.check("the money cell's text is the same string in both languages", !!enRow?.[1] && !!arRow?.[1] && enRow[1].text === arRow[1].text,
      `${enRow?.[1]?.text} / ${arRow?.[1]?.text}`);
    R.check("...and in English no cell carries a dir and no <bdi> is left", !!enRow && enRow.every((c) => c && c.dir === null)
      && (await page.evaluate(() => !document.querySelector("#root bdi, #root td[dir]"))), JSON.stringify(enRow));
    await page.click(".rail-logo");
    await page.waitForFunction(() => document.querySelector(".content")?.getAttribute("data-view") === "home", null, { timeout: 15000 });
    await page.waitForFunction((c) => document.querySelector(".crumb")?.textContent === c, english.text.crumb, { timeout: 15000 }).catch(() => {});
    const back = await shellCapture(page);
    const moved = Object.keys(english.text).filter((k) => back.text[k] !== english.text[k]);
    R.check("the shell's text is restored byte for byte (sidebar, crumb, search, account menu, mode bar)", moved.length === 0,
      moved.map((k) => `${k}: ${String(back.text[k]).slice(0, 120)} / ${String(english.text[k]).slice(0, 120)}`).join(" | "));
    R.check("...with no <bdi> and no [dir] the English shell did not render", back.bdi === english.bdi
      && back.dirs.every((d) => english.dirs.includes(d)), JSON.stringify({ back: back.dirs, english: english.dirs, bdi: back.bdi }));
    R.check("...and the sidebar back on the left", !!back.side && back.side.left <= 1, JSON.stringify(back.side));
  } finally {
    if (ctx2) await ctx2.close().catch(() => {});
    await gw("PUT", "/config/api/preferences/me", { language: "en" }, ACTOR);
    await browser.close();
  }
}

await stackFree();
if (process.argv.includes("--stack")) await stack();
process.exit(R.done(process.argv.includes("--stack") ? 53 : 27) ? 0 : 1);
