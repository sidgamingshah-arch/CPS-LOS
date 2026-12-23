#!/usr/bin/env node
/**
 * Theme O week 4 on screen: governed bilingual customer documents (docs/ARABIC-RTL.md, UI-CONTRACT §10A).
 *
 * Needs the live stack (:8080) and Vite (:5173). The fixture comes from the API suite
 * (`scripts/e2e_bilingual_documents.py --ui-fixture`): a decided deal whose counterparty prefers Arabic, with
 * DOCUMENT_LANGUAGE/ar switched ON, a bilingual sanction-letter DRAFT and its validity clause edited in English so its
 * Arabic text is marked to review. `--ui-restore` switches DOCUMENT_LANGUAGE/ar back OFF in the finally, whatever
 * happened.
 *
 * Document half:
 *   - Document Generation shows the languages line, the preview in two columns (lang=en ltr / lang=ar rtl), the
 *     clause's Arabic title, and the "Arabic text to review" chip on the stale clause only;
 *   - Word / Excel are disabled with the reason "Bilingual documents print to PDF only";
 *   - the confirm gate, for a person who is not the generator, is disabled and names the stale clause BEFORE the click;
 *   - the Arabic editor is lang=ar dir=rtl; saving it clears the chip and opens the confirm gate;
 *   - the print popup: the CSP is the first <head> child, the bundled Arabic face is loaded
 *     (document.fonts.check), and no request leaves the app's origin.
 */
import { execFileSync } from "child_process";
import path from "path";
import { fileURLToPath } from "url";
import { BASE, GW, launch, login } from "./e2e_common.mjs";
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
  const fx = py("--ui-fixture");
  R.check("the API fixture built an opted-in deal with a bilingual draft", !!fx?.ref && !!fx?.docId, JSON.stringify(fx));
  if (!fx) return;
  const { browser, context, page } = await launch();
  const offOrigin = [];
  try {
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
    await browser.close();
    try { py("--ui-restore"); R.check("restore: DOCUMENT_LANGUAGE/ar switched back off", true); } catch (e) {
      R.check("restore: DOCUMENT_LANGUAGE/ar switched back off", false, String(e?.message ?? e).slice(0, 300));
    }
  }
}

await docsHalf();
process.exit(R.done(21) ? 0 : 1);
