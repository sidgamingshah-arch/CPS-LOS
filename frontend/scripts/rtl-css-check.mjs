#!/usr/bin/env node
/**
 * rtl-css-check — Theme O (docs/UI-CONTRACT.md §10A): the Studio skin is written in LOGICAL properties, so a right-to-left
 * language mirrors it and a left-to-right one computes exactly as before.
 *
 *   node frontend/scripts/rtl-css-check.mjs            the check against the three sheets (npm run rtl:selftest)
 *   node frontend/scripts/rtl-css-check.mjs --selftest the fixtures (one planted failure of each kind) + the check
 *   node frontend/scripts/rtl-css-check.mjs --list     print every physical declaration found (selector + property)
 *
 * A PHYSICAL declaration is one that names a side: margin-left / -right, padding-left / -right, border-left / -right
 * (and their -width / -color / -style), the left / right offsets, a physical corner radius
 * (border-top-left-radius …), and text-align / float / clear with the value left or right. Shorthands with four
 * values (margin: 0 8px 0 4px) are not inspected.
 *
 *   - studio.css and case-frame.css: ANY physical declaration fails unless its line carries
 *     `/* rtl-ok: <reason> *\/` (a deliberate one: a figure, a chart, a scrollbar).
 *   - styles.css: a physical declaration fails unless it is in the pinned baseline rtl-css-baseline.json
 *     (selector + property): the rules this sheet still holds for week 4. The baseline may only SHRINK — an entry no
 *     longer found is reported so it is deleted.
 *
 * So a physical declaration another lane adds to these three sheets fails after the merge.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.join(HERE, "..", "src");
const BASELINE = path.join(HERE, "rtl-css-baseline.json");

const PHYSICAL_PROP = /^(margin-(left|right)|padding-(left|right)|border-(left|right)(-(width|color|style))?|left|right|border-(top|bottom)-(left|right)-radius|scroll-margin-(left|right)|scroll-padding-(left|right))$/;
const SIDED_VALUE_PROP = /^(text-align|float|clear)$/;

/** Every declaration of a stylesheet with its selector, property, value and line (comments kept per line). */
export function declarations(css) {
  const out = [];
  const stack = [];
  let buf = "";
  let line = 1;
  let startLine = 1;
  let inComment = false;
  let commentText = "";
  const lineComments = new Map();
  for (let i = 0; i < css.length; i++) {
    const ch = css[i];
    if (inComment) {
      if (ch === "*" && css[i + 1] === "/") {
        inComment = false;
        i++;
        lineComments.set(line, (lineComments.get(line) ?? "") + commentText);
        commentText = "";
        continue;
      }
      if (ch === "\n") line++;
      commentText += ch;
      continue;
    }
    if (ch === "/" && css[i + 1] === "*") { inComment = true; i++; continue; }
    if (ch === "\n") line++;
    if (ch === "{") { stack.push(buf.trim().replace(/\s+/g, " ")); buf = ""; startLine = line; continue; }
    if (ch === "}") { flush(); stack.pop(); buf = ""; startLine = line; continue; }
    if (ch === ";") { flush(); buf = ""; startLine = line; continue; }
    if (!buf.trim()) startLine = line;
    buf += ch;
  }
  function flush() {
    const d = buf.trim();
    const m = /^([a-z-]+)\s*:\s*([\s\S]*)$/i.exec(d);
    if (m && stack.length) out.push({ selector: stack[stack.length - 1], prop: m[1].toLowerCase(), value: m[2].trim(), line: startLine });
  }
  return out.map((d) => ({ ...d, comment: lineComments.get(d.line) ?? "" }));
}

export function isPhysical(d) {
  if (PHYSICAL_PROP.test(d.prop)) return true;
  return SIDED_VALUE_PROP.test(d.prop) && /^(left|right)\b/i.test(d.value);
}

export function physical(css) {
  return declarations(css).filter(isPhysical);
}

/** The findings of one run: strict sheets fail every unmarked physical; the baselined sheet fails what is new. */
export function check({ strict, baselined, baseline }) {
  const failures = [];
  const stale = [];
  for (const [name, css] of Object.entries(strict)) {
    for (const d of physical(css)) {
      if (!/rtl-ok:\s*\S/.test(d.comment)) failures.push(`${name}:${d.line} ${d.selector} { ${d.prop}: ${d.value} } — physical; use a logical property or mark it /* rtl-ok: <reason> */`);
    }
  }
  for (const [name, css] of Object.entries(baselined)) {
    const allowed = new Set((baseline[name] ?? []).map((e) => `${e.selector}|${e.prop}`));
    const found = new Set();
    for (const d of physical(css)) {
      const k = `${d.selector}|${d.prop}`;
      found.add(k);
      if (!allowed.has(k)) failures.push(`${name}:${d.line} ${d.selector} { ${d.prop}: ${d.value} } — a NEW physical declaration; use a logical property (the baseline may only shrink)`);
    }
    for (const k of allowed) if (!found.has(k)) stale.push(`${name}: ${k.replace("|", " { ")} } is no longer physical — delete it from rtl-css-baseline.json`);
  }
  return { failures, stale };
}

function readSheets() {
  const r = (f) => fs.readFileSync(path.join(SRC, f), "utf8");
  return {
    strict: { "studio.css": r("studio.css"), "case-frame.css": r("case-frame.css") },
    baselined: { "styles.css": r("styles.css") },
    baseline: JSON.parse(fs.readFileSync(BASELINE, "utf8")),
  };
}

function selftest() {
  let pass = 0, fail = 0;
  const ok = (name, cond, extra = "") => { if (cond) pass++; else { fail++; console.log(`  FAIL  ${name} ${extra}`); } };
  const fx = (f) => fs.readFileSync(path.join(HERE, "lint-fixtures", "rtl", f), "utf8");
  const strictBad = check({ strict: { "fixture.css": fx("strict-physical.css") }, baselined: {}, baseline: {} });
  ok("a strict sheet's unmarked physical declaration fails", strictBad.failures.length === 1, JSON.stringify(strictBad.failures));
  const strictOk = check({ strict: { "fixture.css": fx("strict-marked.css") }, baselined: {}, baseline: {} });
  ok("a strict sheet's physical declaration marked rtl-ok passes, logical ones pass", strictOk.failures.length === 0, JSON.stringify(strictOk.failures));
  const base = { "fixture.css": [{ selector: ".old", prop: "margin-left" }] };
  const newOne = check({ strict: {}, baselined: { "fixture.css": fx("baselined-new.css") }, baseline: base });
  ok("a baselined sheet's NEW physical declaration fails", newOne.failures.length === 1 && /\.new/.test(newOne.failures[0]), JSON.stringify(newOne.failures));
  ok("the baselined one passes", !newOne.failures.some((f) => /\.old/.test(f)));
  const shrunk = check({ strict: {}, baselined: { "fixture.css": ".old { margin-inline-start: 4px; }" }, baseline: base });
  ok("a baseline entry no longer found is reported stale", shrunk.stale.length === 1 && shrunk.failures.length === 0);
  ok("text-align: left is physical, text-align: start is not",
    isPhysical({ prop: "text-align", value: "left" }) && !isPhysical({ prop: "text-align", value: "start" }));
  ok("inset-inline-start is logical", !isPhysical({ prop: "inset-inline-start", value: "0" }));
  console.log(`rtl-css selftest (fixtures): ${pass} passed, ${fail} failed`);
  return fail === 0;
}

const args = process.argv.slice(2);
if (args.includes("--list")) {
  const s = readSheets();
  for (const [n, css] of Object.entries({ ...s.strict, ...s.baselined })) {
    for (const d of physical(css)) console.log(`${n}:${d.line}\t${d.selector}\t${d.prop}: ${d.value}${d.comment ? `\t/*${d.comment.trim()}*/` : ""}`);
  }
  process.exit(0);
}
let good = true;
if (args.includes("--selftest")) good = selftest() && good;
const { failures, stale } = check(readSheets());
for (const f of failures) console.log(`  FAIL  ${f}`);
for (const s of stale) console.log(`  STALE ${s}`);
console.log(`rtl-css check: ${failures.length} failure(s), ${stale.length} stale baseline entr${stale.length === 1 ? "y" : "ies"}`);
process.exit(good && failures.length === 0 && stale.length === 0 ? 0 : 1);
