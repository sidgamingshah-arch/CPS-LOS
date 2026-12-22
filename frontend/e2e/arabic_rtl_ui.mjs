#!/usr/bin/env node
/**
 * Theme O on screen (docs/ARABIC-RTL.md, UI-CONTRACT §10A).
 *
 * Stack-free part (always; a private Vite on an OS-assigned port, the gateway answered in the browser):
 *   A. The default language is the shipped markup byte for byte: the primitives with the i18n layer loaded in `en`
 *      render exactly what they render with it never loaded, and <html> carries no dir.
 *   B. Arabic: <html lang="ar" dir="rtl">; term() translates a whole held text and leaves an unheld one in English;
 *      text controls get dir=auto, numbers dir=ltr, a control's own dir is kept; Stat / KeyValue / ValueView figures
 *      sit in <bdi dir="ltr">; DataTable text cells dir=auto, right-aligned cells dir=ltr, headers translated; the
 *      direction-glyph class (crumb, GovFlow / GovSplit arrows, a → link) is mirrored and nothing else is; :lang(ar)
 *      clears letter-spacing; the crumb runs right to left; the Arabic face is the bundled one and no request leaves
 *      the page's own origin.
 * Stack part (--stack; Vite on :5173 and the stack on :8080): a person picks العربية in the account menu — the shell
 *   turns right to left in Arabic, survives a reload (their own preference, read at sign-in), and English restores the
 *   shipped shell. The person's preference is set back to English at the end whatever happened.
 */
import { fakeGateway, launchBrowser, reporter, startVite } from "./stackfree_common.mjs";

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
    R.check("with the i18n layer loaded in en, the markup equals the shipped one byte for byte",
      (await markup(none.page)) === (await markup(en.page)));
    const hn = await html(en.page);
    R.check("<html> keeps the page's lang and carries no dir", hn.lang === "en" && hn.dir === null, JSON.stringify(hn));
    R.check("no <bdi> and no added dir under the default language",
      await en.page.evaluate(() => !document.querySelector("#root bdi") && !document.querySelector("#f-text[dir], #f-num[dir], td[dir]")));
    R.check("the direction glyphs are not mirrored in ltr",
      (await transform(en.page, ".dir-glyph")).every((t) => t === "none"), JSON.stringify(await transform(en.page, ".dir-glyph")));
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

async function stack() {
  const { BASE, launch, login, gw, openUserMenu } = await import("./e2e_common.mjs");
  const ACTOR = "rm.user";
  R.section("C. the shell, a person's own choice (live stack)");
  const { browser, page } = await launch();
  try {
    await login(page, ACTOR);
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
    R.check("the shell's own words are Arabic (Logout)", (await page.locator('.user-menu-foot button:has-text("تسجيل الخروج")').count()) === 1);
    const me = await gw("GET", "/config/api/preferences/me", undefined, ACTOR);
    R.check("the choice is the person's saved preference", me.status === 200 && me.data?.language === "ar" && me.data?.source === "USER", JSON.stringify(me.data));
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector(".topbar", { timeout: 25000 });
    await page.waitForFunction(() => document.documentElement.getAttribute("dir") === "rtl", null, { timeout: 15000 });
    R.check("a reload keeps Arabic", true);
    R.check("the navigation is in Arabic (Quick access)", await page.evaluate(() => document.body.innerText.includes("وصول سريع")));
    await openUserMenu(page);
    await page.locator('.user-menu-lang button:has-text("English")').click();
    await page.waitForFunction(() => !document.documentElement.hasAttribute("dir"), null, { timeout: 15000 });
    R.check("English restores the shipped shell (no dir, lang en)", (await page.evaluate(() => document.documentElement.lang)) === "en");
  } finally {
    await gw("PUT", "/config/api/preferences/me", { language: "en" }, ACTOR);
    await browser.close();
  }
  void BASE;
}

await stackFree();
if (process.argv.includes("--stack")) await stack();
process.exit(R.done(process.argv.includes("--stack") ? 30 : 22) ? 0 : 1);
