#!/usr/bin/env node
/**
 * Theme O week 4 on screen: governed bilingual customer documents (docs/ARABIC-RTL.md, UI-CONTRACT §10A).
 *
 * Needs the live stack (:8080) and Vite (:5173). The fixture comes from the API suite
 * (`scripts/e2e_bilingual_documents.py --ui-fixture`): a decided deal whose counterparty prefers Arabic, with
 * DOCUMENT_LANGUAGE/ar switched ON, a bilingual sanction-letter DRAFT and its validity clause edited in English so its
 * Arabic text is marked to review. `--ui-restore` switches DOCUMENT_LANGUAGE/ar back OFF in the finally, whatever
 * happened: the fixture itself runs inside that try, and restores DOCUMENT_LANGUAGE/ar itself when a step fails after
 * switching it on.
 *
 * Document half:
 *   - Document Generation shows the languages line, the preview in two columns (lang=en ltr / lang=ar rtl), the
 *     clause's Arabic title, and the "Arabic text to review" chip on the stale clause only;
 *   - Word / Excel are disabled with the reason "Bilingual documents print to PDF only";
 *   - the confirm gate, for a person who is not the generator, is disabled and names the stale clause BEFORE the click;
 *   - the Arabic editor is lang=ar dir=rtl; saving it clears the chip and opens the confirm gate;
 *   - the print popup: the CSP is the first <head> child, the bundled Arabic face is loaded
 *     (document.fonts.check), and no request leaves the app's origin.
 *
 * Switch half (Masters › LANGUAGE): A (config.admin) requests making Arabic the default on screen; A's approve gate
 * is disabled with the SoD reason; B (compliance.officer, who holds the action but has no Master Data screen) rejects
 * it and requests it instead; A approves B's request on screen; a person with no preference of their own then signs in to <html lang="ar" dir="rtl">,
 * the shell's own labels in Arabic and its direction glyphs mirrored; the finally switches back to English through the act.
 */
import { execFileSync } from "child_process";
import path from "path";
import { fileURLToPath } from "url";
import { BASE, GW, gw, launch, login } from "./e2e_common.mjs";
import { reporter } from "./stackfree_common.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const SUITE = path.join(ROOT, "scripts", "e2e_bilingual_documents.py");
const R = reporter("arabic_docs_ui");
const VIEWER = "credit.officer";   // not the generator (cad.officer): the confirm gate's reason is the bilingual one

function py(flag) {
  const out = execFileSync("python3", [SUITE, flag], { cwd: ROOT, encoding: "utf8", timeout: 600000 });
  const line = out.split("\n").find((l) => l.startsWith("UI_FIXTURE "));
  return line ? JSON.parse(line.slice("UI_FIXTURE ".length)) : null;
}

async function docsHalf() {
  R.section("A. Document Generation on a bilingual draft");
  // The fixture switches DOCUMENT_LANGUAGE/ar ON before any of its own steps can fail, so it runs INSIDE the try whose
  // finally runs --ui-restore: a fixture that fails half-way still leaves the shared stack as it found it.
  let browser = null;
  try {
    let fx = null, why = "";
    try { fx = py("--ui-fixture"); } catch (e) { why = String(e?.message ?? e).slice(0, 300); }
    R.check("the API fixture built an opted-in deal with a bilingual draft", !!fx?.ref && !!fx?.docId, why || JSON.stringify(fx));
    if (!fx) return;
    const launched = await launch();
    browser = launched.browser;
    const { context, page } = launched;
    const offOrigin = [];
    await context.addInitScript(() => { window.print = () => { window.__printed = (window.__printed ?? 0) + 1; }; });
    await login(page, VIEWER);
    await page.goto(`${BASE}/#/docgen/${fx.ref}?focus=doc:${fx.docId}`, { waitUntil: "domcontentloaded" });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("[data-doc-languages]", { timeout: 25000 });
    await page.waitForTimeout(600);

    const langs = await page.locator("[data-doc-languages]").innerText();
    R.check("the languages line names English and Arabic by their governed labels",
      /English/.test(langs) && /Arabic/.test(langs), langs);

    const frame = page.frameLocator("iframe").first();
    const cols = await frame.locator('div[lang="ar"][dir="rtl"]').count().catch(() => 0);
    const enCols = await frame.locator('div[lang="en"][dir="ltr"]').count().catch(() => 0);
    R.check("the preview is two columns: an Arabic column beside each English one", cols > 3 && cols === enCols, `${cols}/${enCols}`);

    const chips = page.locator('.status-chip[data-status="TEXT_TO_REVIEW"]');
    R.check("exactly one clause carries the 'Arabic text to review' chip (the edited one)", (await chips.count()) === 1,
      String(await chips.count()));
    R.check("...worded 'Arabic text to review'", (await chips.first().innerText().catch(() => "")).includes("Arabic text to review"));
    const arTitles = await page.locator('#root [lang="ar"][dir="rtl"]').count();
    R.check("each clause shows its Arabic title, lang=ar dir=rtl", arTitles >= 5, String(arTitles));

    const word = page.locator('button:has-text("Word (.rtf)")');
    const excel = page.locator('button:has-text("Excel")');
    R.check("Word and Excel are disabled", (await word.isDisabled()) && (await excel.isDisabled()));
    R.check("...with the reason 'Bilingual documents print to PDF only'",
      (await word.getAttribute("title")) === "Bilingual documents print to PDF only"
      && (await page.locator('.gate-reason:has-text("Bilingual documents print to PDF only")').count()) === 1);

    const confirmBtn = page.locator('button:has-text("Confirm…")');
    const gate = page.locator('.gate-reason[data-action="Confirm…"]');
    const reason = await gate.innerText().catch(() => "");
    R.check("the confirm gate is disabled before the click", await confirmBtn.isDisabled());
    R.check("...and names the clause whose Arabic text is to review", /Arabic text of .*Validity.* missing or marked to review/i.test(reason),
      reason);

    R.section("B. The Arabic editor");
    const row = page.locator('tr:has(.status-chip[data-status="TEXT_TO_REVIEW"])');
    await row.locator('button:has-text("Edit Arabic")').click();
    const ta = page.locator('textarea[lang="ar"]');
    await ta.waitFor({ timeout: 10000 });
    const attrs = await ta.evaluate((el) => ({ dir: el.getAttribute("dir"), css: getComputedStyle(el).direction }));
    R.check("the Arabic editor is lang=ar dir=rtl and computes right to left", attrs.dir === "rtl" && attrs.css === "rtl",
      JSON.stringify(attrs));
    const before = await ta.inputValue();
    R.check("...prefilled with the stored Arabic text as plain text (no markup)", before.length > 0 && !/[<>]/.test(before), before);
    await ta.fill("هذه الموافقة سارية لمدة 45 يوماً من تاريخ هذا الخطاب.");
    await page.locator('button:has-text("Save Arabic text")').click();
    const cleared = await page.waitForFunction(() => !document.querySelector('.status-chip[data-status="TEXT_TO_REVIEW"]'),
      null, { timeout: 15000 }).then(() => true, () => false);
    R.check("saving the Arabic text clears the chip", cleared);
    const open = await page.waitForFunction(() => {
      const b = [...document.querySelectorAll("button")].find((x) => x.textContent?.trim() === "Confirm…");
      return b && !b.disabled;
    }, null, { timeout: 15000 }).then(() => true, () => false);
    R.check("...and opens the confirm gate", open);
    const doc = await fetch(`${GW}/decision/api/docs/${fx.docId}`, { headers: { "X-Actor": VIEWER } }).then((r) => r.json());
    const t = doc?.clauses?.validity?.texts?.ar;
    R.check("the server holds the Arabic edit, not stale, edited by the viewer", t && t.stale === false && t.editedBy === VIEWER,
      JSON.stringify(t));

    // Review fix (week 4): a person's own text is shown in the editor exactly as stored and never parsed as HTML in
    // the app's origin, so markup-like text survives and an event handler in it never runs.
    const planted = "نص الصلاحية <img src=x onerror=\"window.__xss=1\"> هامش < 2% فقط";
    const pe = await fetch(`${GW}/decision/api/docs/${fx.docId}/clauses/validity/edit`, { method: "POST",
      headers: { "Content-Type": "application/json", "X-Actor": VIEWER }, body: JSON.stringify({ text: planted, language: "ar" }) });
    if (pe.status === 200) {
      // The ?focus= is consumed once: open the document the way section A did (home first, then the focus URL).
      await page.goto(`${BASE}/#/home`, { waitUntil: "domcontentloaded" });
      await page.goto(`${BASE}/#/docgen/${fx.ref}?focus=doc:${fx.docId}`, { waitUntil: "domcontentloaded" });
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.locator('button:has-text("Edit Arabic")').first().waitFor({ timeout: 20000 });
      const row2 = page.locator('tr', { has: page.locator('button:has-text("Edit Arabic")') }).filter({ hasText: "Validity" });
      await row2.first().locator('button:has-text("Edit Arabic")').click();
      await ta.waitFor({ timeout: 10000 });
      await page.waitForTimeout(800);
      const shown = await ta.inputValue();
      const ran = await page.evaluate(() => (window).__xss === 1);
      R.check("a stored text holding markup-like text is shown in the editor exactly as stored", shown === planted, shown);
      R.check("...and nothing in it ran in the app (no handler executed)", !ran);
      await ta.fill("هذه الموافقة سارية لمدة 45 يوماً من تاريخ هذا الخطاب.");
      await page.locator('button:has-text("Save Arabic text")').click();
      await page.waitForTimeout(1500);
    } else {
      R.check("a markup-like Arabic text is refused by the server (so the editor never receives it)", pe.status === 400,
        `status ${pe.status}`);
    }

    R.section("C. The print popup");
    const appOrigin = new URL(BASE).origin;
    context.on("request", (r) => {
      const u = r.url();
      if (u.startsWith("blob:") || u.startsWith("data:")) return;
      const o = new URL(u).origin;
      if (o !== appOrigin && o !== new URL(GW).origin) offOrigin.push(u);
    });
    const [tab] = await Promise.all([context.waitForEvent("page"), page.click('button:has-text("Download PDF")')]);
    await tab.waitForLoadState("domcontentloaded");
    const pr = await tab.evaluate(async () => {
      const first = document.head.firstElementChild;
      await document.fonts.ready;
      return {
        firstTag: first?.tagName, firstEquiv: first?.getAttribute("http-equiv"), csp: first?.getAttribute("content") ?? "",
        // fonts.check() is also true when NO face matches, so the face itself must be declared and loaded.
        face: document.fonts.check('16px "IBM Plex Sans Arabic"', "م")
          && (await Promise.all([...document.fonts].filter((f) => /IBM Plex Sans Arabic/.test(f.family))
            .map((f) => f.load().then(() => f.status, () => "error")))).filter((st) => st === "loaded").length >= 1,
        arCols: document.querySelectorAll('div[lang="ar"][dir="rtl"]').length,
      };
    });
    await tab.close();
    R.check("the print page's first <head> child is the Content-Security-Policy",
      pr.firstTag === "META" && /content-security-policy/i.test(pr.firstEquiv ?? ""), JSON.stringify(pr).slice(0, 200));
    R.check("...allowing fonts only from data: URLs", /font-src data:/.test(pr.csp), pr.csp);
    R.check("the bundled Arabic face is loaded in the print page", pr.face === true);
    R.check("the print page is two columns too", pr.arCols > 3, String(pr.arCols));
    R.check("no request left the app's origin", offOrigin.length === 0, offOrigin.slice(0, 3).join(" "));
  } finally {
    if (browser) await browser.close().catch(() => {});
    try { py("--ui-restore"); R.check("restore: DOCUMENT_LANGUAGE/ar switched back off", true); } catch (e) {
      R.check("restore: DOCUMENT_LANGUAGE/ar switched back off", false, String(e?.message ?? e).slice(0, 300));
    }
  }
}

const SW = "/config/api/languages/default-switch";
const A = "config.admin", B = "compliance.officer";
const defaultNow = async () => {
  const l = await gw("GET", SW, undefined, A);
  return l.data?.current?.language ?? null;
};
/** Back to en as the default THROUGH THE ACT (pending switches rejected first). */
async function restoreEn() {
  const l = await gw("GET", SW, undefined, A);
  for (const s of l.data?.switches ?? []) {
    if (s.status === "PENDING") await gw("POST", `${SW}/${s.id}/reject`, { comment: "Cleared by arabic_docs_ui." }, s.requestedBy === B ? A : B);
  }
  if ((await defaultNow()) === "en") return true;
  const r = await gw("POST", SW, { to: "en", reason: "Restore the shipped default after arabic_docs_ui." }, A);
  if (r.status !== 200) return false;
  const ok = await gw("POST", `${SW}/${r.data.id}/approve`, {}, B);
  return ok.status === 200 && (await defaultNow()) === "en";
}

/** Master Data on the LANGUAGE type (the focus is consumed once, so each visit goes through a fresh load). */
async function openLanguage(page) {
  await page.goto(`${BASE}/#/home`, { waitUntil: "domcontentloaded" });
  await page.goto(`${BASE}/#/masters?focus=type:LANGUAGE`, { waitUntil: "domcontentloaded" });
  await page.reload({ waitUntil: "domcontentloaded" });
}

async function switchHalf() {
  R.section("D. The default-language switch (Masters › LANGUAGE)");
  R.check("before: en is the default", (await defaultNow()) === "en");
  const a = await launch();
  let c = null;
  try {
    await login(a.page, A);
    await openLanguage(a.page);
    await a.page.waitForSelector('[data-language-default="en"]', { timeout: 25000 });
    const panel = a.page.locator('[data-language-default]');
    await panel.locator("select").first().selectOption("ar");
    await panel.locator('textarea[aria-label="Reason for the switch"]').fill("Arabic is the working language of the region.");
    await panel.locator('button:has-text("Request the switch")').click();
    await a.page.waitForSelector("[data-switch-pending]", { timeout: 15000 });
    const appr = a.page.locator('[data-switch-pending] button:has-text("Approve…")');
    R.check("A requested the switch; A's own approve gate is disabled", await appr.isDisabled());
    const why = await a.page.locator('[data-switch-pending] .gate-reason').first().innerText().catch(() => "");
    R.check("...with the SoD reason shown before the click", /requester.*different person.*SoD/i.test(why), why);

    const names = await a.page.evaluate(() => [...document.querySelectorAll("select option")].map((o) => o.value));
    // config.admin is the only sign-in persona holding ACCESS_ADMIN with Master Data on screen; COMPLIANCE holds the
    // action but cannot open the screen. So A's request is rejected by B (API), B requests (API) and A approves on screen.
    const mine = (await gw("GET", SW, undefined, A)).data?.switches?.find((x) => x.status === "PENDING");
    const rj = await gw("POST", `${SW}/${mine?.id}/reject`, { comment: "Rejected to let the other person request it." }, B);
    R.check("B rejects A's request (a different person)", rj.status === 200 && rj.data?.status === "REJECTED", JSON.stringify(rj.data));
    const rq = await gw("POST", SW, { to: "ar", reason: "Arabic is the working language of the region." }, B);
    R.check("B requests the switch", rq.status === 200 && rq.data?.status === "PENDING", JSON.stringify(rq.data));
    await openLanguage(a.page);
    await a.page.waitForSelector("[data-switch-pending]", { timeout: 25000 });
    const appr2 = a.page.locator('[data-switch-pending] button:has-text("Approve…")');
    R.check("...and A's approve gate on B's request is open", !(await appr2.isDisabled()));
    await appr2.click();
    await a.page.locator('[role="dialog"] button:has-text("Approve and switch")').click();
    const applied = await a.page.waitForSelector('[data-language-default="ar"]', { timeout: 20000 }).then(() => true, () => false);
    R.check("A, a different person holding the action, approves on screen: Arabic is the default", applied && (await defaultNow()) === "ar");

    c = await launch();
    await c.page.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
    await c.page.waitForSelector('button:has-text("Sign in")', { timeout: 20000 });
    const personas = await c.page.evaluate(() => [...document.querySelectorAll("select option")].map((o) => o.value).filter(Boolean));
    let nobody = null;
    for (const p of personas.concat(names)) {
      if ([A, B].includes(p)) continue;
      const me = await gw("GET", "/config/api/preferences/me", undefined, p);
      if (me.status === 200 && me.data?.source === "DEFAULT") { nobody = p; break; }
    }
    R.check("a persona with no language preference of their own exists", !!nobody, personas.join(","));
    if (nobody) {
      await login(c.page, nobody);
      const rtl = await c.page.waitForFunction(() => document.documentElement.getAttribute("dir") === "rtl"
        && document.documentElement.lang === "ar", null, { timeout: 20000 }).then(() => true, () => false);
      R.check(`a person with no preference (${nobody}) gets <html lang="ar" dir="rtl">`, rtl);
      // Review (week 4): <html> alone does not prove the switch. i18n.ts picks the catalogue and decides isRtl() by the
      // SHIPPED language, never by isDefault; were either decided by isDefault, the default ar would keep English labels
      // and no bidi. So: the shell's own label is the live ar catalogue's, and a direction glyph takes dir-glyph.
      const tr = await gw("GET", "/config/api/masters/UI_TRANSLATION", undefined, A);
      let mine = null;
      for (const r of Array.isArray(tr.data) ? tr.data : []) {
        const p = r?.payload;
        if (!p || p.active === false || String(p.language ?? "").toLowerCase() !== "ar") continue;
        if (typeof p.entries?.["My Workspace"] === "string") { mine = p.entries["My Workspace"]; break; }
      }
      const translated = !!mine && mine !== "My Workspace" && await c.page.waitForFunction((t) => document.body.innerText.includes(t),
        mine, { timeout: 15000 }).then(() => true, () => false);
      R.check("...and the shell is in Arabic: 'My Workspace' shows as the ar catalogue's text", translated, mine ?? "no ar text held");
      const glyph = await c.page.waitForFunction(() => !!document.querySelector(".crumb-sep.dir-glyph"), null, { timeout: 15000 })
        .then(() => true, () => false);
      R.check("...and is laid out right to left: the crumb's direction glyph takes dir-glyph (isRtl() is true)", glyph);
    }
  } catch (e) {
    R.check("the switch half ran to the end", false, String(e?.message ?? e).slice(0, 300));
  } finally {
    for (const x of [a, c]) if (x) await x.browser.close().catch(() => {});
    R.check("the switch back through the act: en is the default again", await restoreEn());
  }
}

// A failure in the document half is a failed check, never a reason to skip the switch half (or its restore).
try { await docsHalf(); } catch (e) {
  R.check("the document half ran to the end", false, String(e?.message ?? e).slice(0, 300));
}
await switchHalf();
process.exit(R.done(31) ? 0 : 1);
