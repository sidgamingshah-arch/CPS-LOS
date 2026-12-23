#!/usr/bin/env node
/**
 * rtl-css-check — Theme O (docs/UI-CONTRACT.md §10A): the Studio skin is written in LOGICAL properties, so a right-to-left
 * language mirrors it and a left-to-right one computes exactly as before.
 *
 *   node frontend/scripts/rtl-css-check.mjs            the check against every sheet under src
 *   node frontend/scripts/rtl-css-check.mjs --selftest the fixtures (one planted failure of each kind) + the check
 *   node frontend/scripts/rtl-css-check.mjs --list     print every physical declaration found (selector + property)
 *
 * A PHYSICAL declaration is one that names a side: margin-left / -right, padding-left / -right, border-left / -right
 * (and their -width / -color / -style), the left / right offsets, a physical corner radius
 * (border-top-left-radius …), text-align / float / clear with the value left or right, a box shorthand with four
 * values whose right (2nd) and left (4th) differ (margin / padding / inset / border-width / -color / -style /
 * scroll-margin / scroll-padding: `padding: 0 28px 6px 12px`; one, two or three values are symmetric), and a
 * horizontal linear-gradient (`to left` / `to right`) in a mask or background (a fade on one side).
 *
 *   - every *.css under src (found by walking the folder, so a new sheet is strict the day it lands): ANY physical
 *     declaration fails unless its line carries `/* rtl-ok: <reason> *\/` (a deliberate one: a figure, a chart, a
 *     scrollbar, an edge fade with its [dir="rtl"] mirror). No sheet is exempt: the baseline exempts nothing.
 *   - rtl-css-baseline.json is EMPTY as of week 4 and may never grow back: an entry for any sheet fails the check,
 *     naming the sheet.
 *
 * So a physical declaration another lane adds to any sheet fails after the merge, baseline entry or not.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.join(HERE, "..", "src");
const BASELINE = path.join(HERE, "rtl-css-baseline.json");

const PHYSICAL_PROP = /^(margin-(left|right)|padding-(left|right)|border-(left|right)(-(width|color|style))?|left|right|border-(top|bottom)-(left|right)-radius|scroll-margin-(left|right)|scroll-padding-(left|right))$/;
const SIDED_VALUE_PROP = /^(text-align|float|clear)$/;
const BOX_SHORTHAND = /^(margin|padding|inset|border-width|border-color|border-style|scroll-margin|scroll-padding)$/;
const GRADIENT_PROP = /^(-webkit-)?(mask|mask-image|background|background-image)$/;
const HORIZONTAL_GRADIENT = /linear-gradient\(\s*to\s+((top|bottom)\s+)?(left|right)\b/i;

/** A value's top-level space-separated parts (a parenthesised part kept whole, `!important` dropped). */
function topLevelValues(value) {
  const out = [];
  let depth = 0, cur = "";
  for (const ch of value.replace(/!\s*important\s*$/i, "").trim()) {
    if (ch === "(") depth++;
    if (ch === ")") depth--;
    if (/\s/.test(ch) && depth === 0) { if (cur) out.push(cur); cur = ""; continue; }
    cur += ch;
  }
  if (cur) out.push(cur);
  return out;
}
const sameLength = (a, b) => {
  const n = (t) => (/^[-+]?0(\.0+)?[a-z%]*$/i.test(t) ? "0" : t.toLowerCase());
  return n(a) === n(b);
};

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
  if (SIDED_VALUE_PROP.test(d.prop) && /^(left|right)\b/i.test(d.value)) return true;
  if (BOX_SHORTHAND.test(d.prop)) {
    const v = topLevelValues(d.value);
    return v.length === 4 && !sameLength(v[1], v[3]);
  }
  return GRADIENT_PROP.test(d.prop) && HORIZONTAL_GRADIENT.test(d.value);
}

export function physical(css) {
  return declarations(css).filter(isPhysical);
}

/** The baseline may never grow back: an entry (or a non-list) for any sheet is a failure naming the sheet. */
export function baselineFailures(baseline) {
  const out = [];
  for (const [name, list] of Object.entries(baseline ?? {})) {
    if (name === "_comment") continue;
    if (Array.isArray(list) && list.length === 0) continue;
    out.push(`rtl-css-baseline.json lists ${Array.isArray(list) ? `${list.length} entr${list.length === 1 ? "y" : "ies"}` : "a non-list"} for ${name} — every sheet is strict and the baseline may never grow back; use a logical property or mark the line /* rtl-ok: <reason> */`);
  }
  return out;
}

/** The findings of one run: every sheet is strict (an unmarked physical fails), and any baseline entry fails. */
export function check({ strict, baseline = {} }) {
  const failures = [];
  for (const [name, css] of Object.entries(strict)) {
    for (const d of physical(css)) {
      if (!/rtl-ok:\s*\S/.test(d.comment)) failures.push(`${name}:${d.line} ${d.selector} { ${d.prop}: ${d.value} } — physical; use a logical property or mark it /* rtl-ok: <reason> */`);
    }
  }
  failures.push(...baselineFailures(baseline));
  return { failures };
}

/** Every *.css under src, by relative path (week 4: every sheet is strict; a new sheet is strict the day it lands). */
function listSheets(dir = SRC, rel = "") {
  const out = [];
  for (const e of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
    const r = rel ? `${rel}/${e.name}` : e.name;
    if (e.isDirectory()) out.push(...listSheets(path.join(dir, e.name), r));
    else if (e.name.endsWith(".css")) out.push(r);
  }
  return out;
}

function readSheets() {
  const r = (f) => fs.readFileSync(path.join(SRC, f), "utf8");
  const baseline = JSON.parse(fs.readFileSync(BASELINE, "utf8"));
  // Every sheet is strict, whatever the baseline says: an entry there exempts nothing, it fails (baselineFailures).
  const strict = {};
  for (const f of listSheets()) strict[f] = r(f);
  return { strict, baseline };
}

function selftest() {
  let pass = 0, fail = 0;
  const ok = (name, cond, extra = "") => { if (cond) pass++; else { fail++; console.log(`  FAIL  ${name} ${extra}`); } };
  const fx = (f) => fs.readFileSync(path.join(HERE, "lint-fixtures", "rtl", f), "utf8");
  const strictBad = check({ strict: { "fixture.css": fx("strict-physical.css") } });
  ok("a strict sheet's unmarked physical declaration fails", strictBad.failures.length === 1, JSON.stringify(strictBad.failures));
  const strictOk = check({ strict: { "fixture.css": fx("strict-marked.css") } });
  ok("a strict sheet's physical declaration marked rtl-ok passes, logical ones pass", strictOk.failures.length === 0, JSON.stringify(strictOk.failures));
  const base = { _comment: "fixture", "fixture.css": [{ selector: ".old", prop: "margin-left" }] };
  const listed = check({ strict: { "fixture.css": fx("baselined-new.css") }, baseline: base });
  const sheetFails = listed.failures.filter((f) => f.startsWith("fixture.css:"));
  ok("a sheet the baseline names is still strict: its listed .old and its new .new physical declarations both fail",
    sheetFails.length === 2 && sheetFails.some((f) => /\.old/.test(f)) && sheetFails.some((f) => /\.new/.test(f)),
    JSON.stringify(listed.failures));
  ok("...and the baseline entry itself fails, naming the sheet",
    listed.failures.filter((f) => /^rtl-css-baseline\.json lists 1 entry for fixture\.css /.test(f)).length === 1,
    JSON.stringify(listed.failures));
  const nonList = check({ strict: {}, baseline: { "fixture.css": "margin-left" } });
  ok("a baseline value that is not a list fails, naming the sheet",
    nonList.failures.length === 1 && /a non-list for fixture\.css/.test(nonList.failures[0]), JSON.stringify(nonList.failures));
  const empty = check({ strict: {}, baseline: { _comment: "fixture", "styles.css": [] } });
  ok("an empty baseline (its comment, a sheet with no entries) passes", empty.failures.length === 0, JSON.stringify(empty.failures));
  ok("text-align: left is physical, text-align: start is not",
    isPhysical({ prop: "text-align", value: "left" }) && !isPhysical({ prop: "text-align", value: "start" }));
  ok("inset-inline-start is logical", !isPhysical({ prop: "inset-inline-start", value: "0" }));
  const four = check({ strict: { "fixture.css": fx("strict-four-value.css") } });
  ok("a strict sheet's four-value shorthand with different sides fails (one, two, three or equal sides pass)",
    four.failures.length === 1 && /\.fixture-sided/.test(four.failures[0]), JSON.stringify(four.failures));
  const grad = check({ strict: { "fixture.css": fx("strict-gradient.css") } });
  ok("a strict sheet's horizontal gradient fails (vertical, an angle and one marked rtl-ok pass)",
    grad.failures.length === 1 && /\.fixture-fade/.test(grad.failures[0]), JSON.stringify(grad.failures));
  ok("padding: 0 6px 0 8px is physical, padding: 0 6px 0 6px and margin: 0 0 0 0px are not",
    isPhysical({ prop: "padding", value: "0 6px 0 8px" }) && !isPhysical({ prop: "padding", value: "0 6px 0 6px" })
      && !isPhysical({ prop: "margin", value: "0 0 0 0px" }));
  ok("a parenthesised value is one part, !important is dropped",
    !isPhysical({ prop: "margin", value: "calc(1px + 2px) 4px 0 4px !important" })
      && isPhysical({ prop: "inset", value: "0 auto auto 0 !important" }));
  ok("-webkit-mask-image to top right is physical, to bottom is not",
    isPhysical({ prop: "-webkit-mask-image", value: "linear-gradient(to top right, #000, transparent)" })
      && !isPhysical({ prop: "mask-image", value: "linear-gradient(to bottom, #000, transparent)" }));
  console.log(`rtl-css selftest (fixtures): ${pass} passed, ${fail} failed`);
  return fail === 0;
}

const args = process.argv.slice(2);
if (args.includes("--list")) {
  const s = readSheets();
  for (const [n, css] of Object.entries(s.strict)) {
    for (const d of physical(css)) console.log(`${n}:${d.line}\t${d.selector}\t${d.prop}: ${d.value}${d.comment ? `\t/*${d.comment.trim()}*/` : ""}`);
  }
  process.exit(0);
}
let good = true;
if (args.includes("--selftest")) good = selftest() && good;
const { failures } = check(readSheets());
for (const f of failures) console.log(`  FAIL  ${f}`);
console.log(`rtl-css check: ${failures.length} failure(s)`);
process.exit(good && failures.length === 0 ? 0 : 1);
