#!/usr/bin/env node
/**
 * Theme O selftest (pure, no browser, no stack): the UI-language rules in src/i18n-rules.ts, the right-to-left print /
 * PDF page of src/table-export.ts (figures isolated left to right, text cells dir=auto), that no source file but
 * src/ui.tsx writes the direction-glyph class (UI-CONTRACT §10A.3), and the coverage of the
 * shipped Arabic catalogue (config-service/src/main/resources/i18n/ui-translation-ar.json) over the PINNED labels
 * (scripts/i18n-pinned-labels.json). A pinned label with no Arabic FAILS; a navigation label in the registry that is
 * not pinned (added after week 3) is REPORTED, not failed.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  catalogueFor, compileCatalogue, controlDir, defaultCode, htmlAttributes, isRtlLanguage, isShipped, languagesFrom,
  pickLanguage, SHIPPED_LANGUAGE, translate,
} from "../src/i18n-rules.ts";
import { printHtml, printHtmlSections } from "../src/table-export.ts";

const here = path.dirname(fileURLToPath(import.meta.url));
let pass = 0, fail = 0;
const eq = (name, got, want) => {
  const g = JSON.stringify(got), w = JSON.stringify(want);
  if (g === w) pass++; else { fail++; console.log(`  FAIL  ${name}: got ${g}, want ${w}`); }
};

// ── rules ──
const LANGS = [
  { recordKey: "ar", payload: { label: "Arabic", nativeLabel: "العربية", direction: "rtl", script: "ARABIC", default: false, active: true } },
  { recordKey: "en", payload: { label: "English", nativeLabel: "English", direction: "ltr", script: "LATIN", default: true, active: true } },
  { recordKey: "fr", payload: { label: "French", direction: "ltr", script: "LATIN", default: false, active: false } },
  { recordKey: "EN", payload: { label: "dup", direction: "ltr", default: false, active: true } },
  { recordKey: "xyz", payload: { label: "bad", active: true } },
];
const langs = languagesFrom(LANGS);
eq("languagesFrom: active, valid, deduplicated, default first", langs.map((l) => l.code), ["en", "ar"]);
eq("direction read from the record", langs.find((l) => l.code === "ar").direction, "rtl");
eq("defaultCode", defaultCode(langs), "en");
eq("defaultCode none", defaultCode([]), null);
eq("pickLanguage: the preference", pickLanguage(langs, ["ar"])?.code, "ar");
eq("pickLanguage: an inactive preference → the next candidate", pickLanguage(langs, ["fr", "ar"])?.code, "ar");
eq("pickLanguage: nothing usable → the default", pickLanguage(langs, ["fr", null, ""])?.code, "en");
eq("pickLanguage: no languages → null", pickLanguage([], ["ar"]), null);
eq("htmlAttributes: rtl", htmlAttributes(langs[1], "en"), { lang: "ar", dir: "rtl" });
eq("htmlAttributes: default keeps the page's lang and no dir", htmlAttributes(langs[0], "en"), { lang: "en", dir: null });
eq("htmlAttributes: none", htmlAttributes(null, "en"), { lang: "en", dir: null });
// Theme O week 4: shipped and default are two things. Under a switched default (ar), a person with no preference gets
// Arabic right to left, and English — no longer the default — is still the shipped text: no lookup, no dir.
const SWITCHED = languagesFrom(LANGS.map((r) => (r.recordKey === "ar" ? { ...r, payload: { ...r.payload, default: true } }
  : r.recordKey === "en" ? { ...r, payload: { ...r.payload, default: false } } : r)));
eq("shipped: the code's own language", SHIPPED_LANGUAGE, "en");
eq("switched default: ar is the default", defaultCode(SWITCHED), "ar");
eq("switched default: no preference picks ar", pickLanguage(SWITCHED, [null])?.code, "ar");
eq("switched default: ar is rtl", htmlAttributes(pickLanguage(SWITCHED, [null]), "en"), { lang: "ar", dir: "rtl" });
eq("switched default: en (shipped, not default) keeps the page's lang and no dir",
  htmlAttributes(pickLanguage(SWITCHED, ["en"]), "en"), { lang: "en", dir: null });
eq("isShipped: en", isShipped(SWITCHED.find((l) => l.code === "en")), true);
eq("isShipped: ar, even as the default", isShipped(SWITCHED.find((l) => l.code === "ar")), false);

const CAT = [
  { payload: { language: "ar", namespace: "shell", entries: { "Logout": "تسجيل الخروج", "Customer": "العميل" }, illustrative: true } },
  { payload: { language: "ar", namespace: "x", entries: { "Logout": "ignored: first record wins" }, active: true } },
  { payload: { language: "ar", namespace: "off", entries: { "Status": "الحالة" }, active: false } },
  { payload: { language: "fr", entries: { "Logout": "Déconnexion" } } },
];
const cat = compileCatalogue(CAT, "ar");
eq("compileCatalogue: active records of the language only", [...cat.entries.keys()].sort(), ["Customer", "Logout"]);
eq("compileCatalogue: illustrative", cat.illustrative, true);
eq("compileCatalogue: no language", compileCatalogue(CAT, null), null);
eq("compileCatalogue: nothing held", compileCatalogue(CAT, "de"), null);
eq("translate: shipped text", translate(cat, "Logout", "Logout"), "تسجيل الخروج");
eq("translate: the renamed text first", translate(cat, "Customer", "Counterparty"), "العميل");
eq("translate: renamed missing → shipped", translate(cat, "Sign out", "Logout"), "تسجيل الخروج");
eq("translate: missing → the renamed English", translate(cat, "Status", "Status"), "Status");
eq("translate: exact whole text, never a word inside a sentence", translate(cat, "Logout now", "Logout now"), "Logout now");
eq("translate: no catalogue (default language) → unchanged", translate(null, "Logout", "Logout"), "Logout");
// Theme O week 4 (review): what i18n.ts show() / isRtl() decide, by SHIPPED, never by isDefault. Under a switched
// default a person with no preference gets the Arabic catalogue and the bidi wrappers; English, no longer the default,
// still gets neither. Under the shipped default nothing changes.
const shownSwitched = pickLanguage(SWITCHED, [null]);
eq("catalogueFor: the switched default ar is translated through its catalogue",
  catalogueFor(CAT, shownSwitched)?.entries.get("Logout") ?? null, "تسجيل الخروج");
eq("isRtlLanguage: the switched default ar lays out right to left", isRtlLanguage(shownSwitched), true);
eq("catalogueFor: en under the switched default (shipped, not the default) has none",
  catalogueFor(CAT, pickLanguage(SWITCHED, ["en"])), null);
eq("isRtlLanguage: en under the switched default is left to right", isRtlLanguage(pickLanguage(SWITCHED, ["en"])), false);
eq("catalogueFor: the shipped default en has none", catalogueFor(CAT, pickLanguage(langs, [null])), null);
eq("isRtlLanguage: the shipped default en is left to right", isRtlLanguage(pickLanguage(langs, [null])), false);
eq("catalogueFor / isRtlLanguage: a chosen non-default ar", [catalogueFor(CAT, pickLanguage(langs, ["ar"]))?.entries.size ?? 0,
  isRtlLanguage(pickLanguage(langs, ["ar"]))], [2, true]);
eq("catalogueFor / isRtlLanguage: no language known", [catalogueFor(CAT, null), isRtlLanguage(null)], [null, false]);
eq("controlDir: text", controlDir("input", "text"), "auto");
eq("controlDir: default type", controlDir("input", undefined), "auto");
eq("controlDir: number", controlDir("input", "number"), "ltr");
eq("controlDir: date", controlDir("input", "date"), "ltr");
eq("controlDir: email", controlDir("input", "email"), "ltr");
eq("controlDir: tel", controlDir("input", "tel"), "ltr");
eq("controlDir: textarea", controlDir("textarea", undefined), "auto");
eq("controlDir: checkbox untouched", controlDir("input", "checkbox"), null);
eq("controlDir: select untouched", controlDir("select", undefined), null);

// ── the print / PDF page under rtl: a figure is isolated left to right, a text cell takes its own direction ──
// (the default-language page is export:selftest's; here only that it carries none of the rtl markup)
const PT = { title: "Movements", headers: ["Delta", "Note"], rows: [[-1234.5, "-12.5%"], [40000000, "تعديل"]] };
const rtlPage = printHtml({ ...PT, rtl: { lang: "ar" } }, "2026-12-22T00:00:00Z", "n0");
const ltrPage = printHtml(PT, "2026-12-22T00:00:00Z", "n0");
eq("print rtl: the page is <html lang dir>", rtlPage.includes('<html lang="ar" dir="rtl">'), true);
eq("print rtl: a negative figure is isolated ltr", rtlPage.includes('<td class="num"><bdi dir="ltr">-1234.5</bdi></td>'), true);
eq("print rtl: every figure is isolated ltr", rtlPage.includes('<td class="num"><bdi dir="ltr">40000000</bdi></td>'), true);
eq("print rtl: no figure cell left unisolated", /<td class="num">(?!<bdi dir="ltr">)/.test(rtlPage), false);
eq("print rtl: a text cell holding a figure takes its own direction", rtlPage.includes('<td dir="auto">-12.5%</td>'), true);
eq("print rtl: an Arabic text cell takes its own direction", rtlPage.includes('<td dir="auto">تعديل</td>'), true);
eq("print rtl: the figure is the same string as in the default page",
  [...rtlPage.matchAll(/<bdi dir="ltr">([^<]*)<\/bdi>/g)].map((x) => x[1]),
  [...ltrPage.matchAll(/<td class="num">([^<]*)<\/td>/g)].map((x) => x[1]));
eq("print default: no rtl markup", [ltrPage.includes("<bdi"), ltrPage.includes('dir="auto"'), ltrPage.includes('dir="rtl"')], [false, false, false]);
const mixed = printHtmlSections("Book", [PT, { ...PT, title: "Arabic", rtl: { lang: "ar" } }], "2026-12-22T00:00:00Z", "n0");
eq("print rtl: on an rtl page every section's figures are isolated", (mixed.match(/<bdi dir="ltr">-1234\.5<\/bdi>/g) || []).length, 2);

// ── the direction-glyph class reaches the DOM only through ui.tsx's dirGlyph() / <Fwd />, which add it under rtl only
// (UI-CONTRACT §10A.3): a screen writing it literally would change the default language's markup ──
const srcRoot = path.join(here, "../src");
const literal = [];
const walk = (dir) => {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p);
    else if (/\.(ts|tsx)$/.test(e.name) && path.relative(srcRoot, p) !== "ui.tsx"
      && fs.readFileSync(p, "utf8").includes("dir-glyph")) literal.push(path.relative(srcRoot, p));
  }
};
walk(srcRoot);
eq("no source file outside ui.tsx writes the dir-glyph class literally (dirGlyph() / <Fwd /> add it, under rtl only)",
  literal, []);

// ── coverage ──
const shipped = JSON.parse(fs.readFileSync(path.join(here, "../../config-service/src/main/resources/i18n/ui-translation-ar.json"), "utf8"));
const held = new Map();
for (const [ns, entries] of Object.entries(shipped.namespaces)) for (const [k, v] of Object.entries(entries)) {
  if (held.has(k)) { fail++; console.log(`  FAIL  "${k}" is in two namespaces (${held.get(k).ns}, ${ns})`); }
  held.set(k, { ns, v });
}
const pinned = JSON.parse(fs.readFileSync(path.join(here, "i18n-pinned-labels.json"), "utf8"));
const pinnedAll = new Set();
// The groups are the file's own keys (week 4): a group pinned later is checked without editing this test.
const groups = Object.keys(pinned).filter((k) => k !== "_about");
eq("the pinned groups include the week-3 and week-4 ones", ["navigation", "shell", "onboarding", "pipeline", "workspace", "case", "docgen"].every((g) => groups.includes(g)), true);
for (const group of groups) for (const l of pinned[group]) {
  pinnedAll.add(l);
  eq(`pinned ${group} label has Arabic: ${l}`, held.has(l), true);
}
// The live registry: every navigation label; one not pinned is reported only.
const src = fs.readFileSync(path.join(here, "../src/screens.ts"), "utf8");
const live = new Set(); let m; const re = /\bS\(\s*"([a-z0-9-]+)",\s*"([^"]+)"/g;
while ((m = re.exec(src))) live.add(m[2]);
const wb = await import("../src/workbenches.ts");
for (const w of wb.WORKBENCHES) { live.add(w.label); live.add(w.rail); for (const t of w.tabs) if (t.label) live.add(t.label); }
for (const t of wb.WORKBENCH_TIERS) live.add(t);
const cs = await import("../src/case-stages.ts");
for (const s of cs.STAGES) { live.add(s.label); for (const g of s.groups || []) { if (g.label) live.add(g.label); for (const t of g.tabs) if (t.label) live.add(t.label); } }
for (const c of cs.CASE_WIDE) live.add(c.label);
const unpinned = [...live].filter((l) => l && !pinnedAll.has(l));
if (unpinned.length) console.log(`  REPORTED (not failed): ${unpinned.length} navigation label(s) added after week 3 with no pinned Arabic: ${unpinned.map((l) => `"${l}"`).join(", ")}`);
const untranslated = unpinned.filter((l) => !held.has(l));
console.log(`i18n selftest: ${pass} passed, ${fail} failed; catalogue ${held.size} entries; ${live.size} live navigation labels, ${untranslated.length} without Arabic`);
process.exit(fail ? 1 : 0);
