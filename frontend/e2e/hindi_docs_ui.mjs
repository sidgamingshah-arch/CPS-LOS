#!/usr/bin/env node
/**
 * U3 lane f on screen: a Hindi (left-to-right) bilingual customer document (docs/ARABIC-RTL.md §5a, UI-CONTRACT §10A).
 *
 * Needs the live stack (:8080) and Vite (:5173). The fixture comes from the API suite
 * (`scripts/e2e_hindi_documents.py --ui-fixture`): a decided deal whose counterparty prefers Hindi, with LANGUAGE/hi,
 * the eleven hi clause texts and DOCUMENT_LANGUAGE/hi switched ON and a bilingual sanction-letter DRAFT.
 * `--ui-restore` switches them back OFF in the finally, whatever happened (the fixture restores itself too when one of
 * its own steps fails after switching Hindi on).
 *
 * Checks:
 *   - the preview's Hindi columns are div[lang="hi"][dir="ltr"], one beside each English column, and none is rtl;
 *   - each clause's Hindi title on screen is lang=hi dir=ltr and asks for the bundled Devanagari face (DM Sans first);
 *   - inside the preview iframe the Hindi column asks for and loads that bundled face too (frameDoc copies it in);
 *   - the Hindi editor is lang=hi dir=ltr and computes left to right;
 *   - the screen shell stays <html dir="ltr"> with no direction glyph mirrored.
 */
import { execFileSync } from "child_process";
import path from "path";
import { fileURLToPath } from "url";
import { BASE, launch, login } from "./e2e_common.mjs";
import { reporter } from "./stackfree_common.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const SUITE = path.join(ROOT, "scripts", "e2e_hindi_documents.py");
const R = reporter("hindi_docs_ui");
const VIEWER = "credit.officer";

function py(...args) {
  const out = execFileSync("python3", [SUITE, ...args], { cwd: ROOT, encoding: "utf8", timeout: 600000 });
  const line = out.split("\n").find((l) => l.startsWith("UI_FIXTURE "));
  return line ? JSON.parse(line.slice("UI_FIXTURE ".length)) : null;
}

let browser = null, fx = null;
try {
  R.section("A. Document Generation on a Hindi bilingual draft");
  let why = "";
  try { fx = py("--ui-fixture"); } catch (e) { why = String(e?.message ?? e).slice(0, 300); }
  R.check("the API fixture built a Hindi deal with a bilingual draft", !!fx?.ref && !!fx?.docId, why || JSON.stringify(fx));
  if (fx) {
    const launched = await launch();
    browser = launched.browser;
    const { page } = launched;
    await login(page, VIEWER);
    await page.goto(`${BASE}/#/docgen/${fx.ref}?focus=doc:${fx.docId}`, { waitUntil: "domcontentloaded" });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForSelector("[data-doc-languages]", { timeout: 25000 });
    await page.waitForTimeout(600);

    const langs = await page.locator("[data-doc-languages]").innerText();
    R.check("the languages line names English and Hindi", /English/.test(langs) && /Hindi/.test(langs), langs);

    const frame = page.frameLocator("iframe").first();
    const hiCols = await frame.locator('div[lang="hi"][dir="ltr"]').count().catch(() => 0);
    const enCols = await frame.locator('div[lang="en"][dir="ltr"]').count().catch(() => 0);
    const rtl = await frame.locator('[dir="rtl"]').count().catch(() => -1);
    R.check("the preview is two columns: a Hindi column (lang=hi dir=ltr) beside each English one",
      hiCols > 3 && hiCols === enCols, `${hiCols}/${enCols}`);
    R.check("...and nothing in the preview is laid out right to left", rtl === 0, String(rtl));

    const titles = page.locator('#root [lang="hi"][dir="ltr"]');
    const n = await titles.count();
    R.check("each clause shows its Hindi title on screen, lang=hi dir=ltr", n >= 5, String(n));
    const font = await titles.first().evaluate((el) => getComputedStyle(el).fontFamily).catch(() => "");
    R.check("...asking for the bundled Devanagari face, DM Sans first",
      /^"?DM Sans"?,\s*"?IBM Plex Sans Devanagari"?/.test(font), font);
    // Never call FontFace.load() here: that fetches a face whether or not any element uses it. A face whose status is
    // "loaded" after fonts.ready was loaded BECAUSE text on the page asked for it.
    const faceLoaded = await page.waitForFunction(() => document.fonts.ready.then(() => [...document.fonts]
      .some((f) => /IBM Plex Sans Devanagari/.test(f.family) && f.status === "loaded")), null, { timeout: 15000 })
      .then(() => true, () => false);
    R.check("...and the bundled face is loaded because the titles use it (no load() call)", faceLoaded);

    // u3f-ui-1: the preview is a srcdoc iframe that inherits none of the app's @font-face rules; frameDoc copies the
    // bundled script faces in for a document marked lang="hi".
    // The frame is sandboxed with no scripts, so its own timers never fire: poll from here, read synchronously there.
    const snap = () => frame.locator('div[lang="hi"]').first().evaluate((el) => ({ family: getComputedStyle(el).fontFamily,
      loaded: [...el.ownerDocument.fonts].some((f) => /Devanagari/.test(f.family) && f.status === "loaded") }))
      .catch((e) => ({ family: String(e).slice(0, 120), loaded: false }));
    let inFrame = await snap();
    for (let i = 0; i < 40 && !inFrame.loaded; i++) { await page.waitForTimeout(250); inFrame = await snap(); }
    R.check("the preview's Hindi column asks for the bundled Devanagari face (DM Sans first)",
      /^"?DM Sans"?,\s*"?IBM Plex Sans Devanagari"?/.test(inFrame.family), inFrame.family);
    R.check("...and the face is loaded inside the preview frame (no load() call)", inFrame.loaded === true, JSON.stringify(inFrame));

    R.section("B. The Hindi editor");
    await page.locator('button:has-text("Edit Hindi")').first().click();
    const ta = page.locator('textarea[lang="hi"]');
    await ta.waitFor({ timeout: 10000 });
    const attrs = await ta.evaluate((el) => ({ dir: el.getAttribute("dir"), css: getComputedStyle(el).direction }));
    R.check("the Hindi editor is lang=hi dir=ltr and computes left to right", attrs.dir === "ltr" && attrs.css === "ltr",
      JSON.stringify(attrs));
    const input = await page.locator('input[type="text"][lang="hi"]').evaluate((el) => el.getAttribute("dir")).catch(() => null);
    R.check("...and so is the Hindi title field", input === "ltr", String(input));

    R.section("C. The shell");
    const shell = await page.evaluate(() => ({ dir: document.documentElement.getAttribute("dir") ?? "ltr",
      css: getComputedStyle(document.documentElement).direction, glyph: !!document.querySelector(".dir-glyph") }));
    R.check("the screen shell stays left to right, no direction glyph mirrored",
      shell.dir !== "rtl" && shell.css === "ltr" && !shell.glyph, JSON.stringify(shell));
  }
} catch (e) {
  R.check("the suite ran to the end", false, String(e?.message ?? e).slice(0, 300));
} finally {
  if (browser) await browser.close().catch(() => {});
  try {
    py("--ui-restore", ...(fx?.cpRef ? [`--cp=${fx.cpRef}`] : []));
    R.check("restore: Hindi switched back off", true);
  } catch (e) {
    R.check("restore: Hindi switched back off", false, String(e?.message ?? e).slice(0, 300));
  }
}
process.exit(R.done(13) ? 0 : 1);
