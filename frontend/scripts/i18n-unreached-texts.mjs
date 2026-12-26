#!/usr/bin/env node
/**
 * Theme O (week 4, brief O8): the visible English texts a screen writes that reach NO term() label point, so they stay
 * English under any other language even when a UI_TRANSLATION namespace holds them. Read from the syntax tree of each
 * screen file; prints the markdown list kept in docs/handoff/w4-lane-c.md §11 (week 4) and docs/handoff/u2-lane-f.md
 * §13 (ar:committee). A report, never a gate.
 *
 *   node scripts/i18n-unreached-texts.mjs [file.tsx ...]     (default: the screens of the week-4 and later namespaces)
 *
 * Label points (ui.tsx / nomenclature.ts): Stat `label`, Field `label` / `hint`, PolicyField (through Field),
 * EntityPicker `label`, Fold `label`, PageHeader `title`, a Tabs entry's `label`, a KeyValue item's key, a DataTable
 * column's `header`, an ask / confirm field's `label`, and any literal passed straight to term() / termNode(). Those
 * are not listed. Listed: JSX text; the literal (or each branch of a ?: / && / ||) of a visible prop of any other
 * element or component; a literal / template in a JSX expression child; a KeyValue item's value. A literal built
 * outside JSX (a helper's return value, a constant) is not traced. Bucketed apart: badges, chips and provenance lanes
 * (untranslated by design, owner question 3) and accessible names (aria-label).
 */
import fs from "fs";
import path from "path";
import { createRequire } from "module";
import { fileURLToPath } from "url";

const ts = createRequire(import.meta.url)("typescript");
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

const SCREENS = [
  ["workspace", "My Workspace", "src/pages/RoleDashboard.tsx"],
  ["workspace", "Deal Workspace", "src/pages/DealWorkspace.tsx"],
  ["case", "the case frame", "src/case-frame.tsx"],
  ["docgen", "Document Generation", "src/pages/DocGen.tsx"],
  ["committee", "Committee Meetings", "src/pages/CommitteeMeetings.tsx"],
  [null, "Master Data › LANGUAGE (the default-language switch panel)", "src/pages/language-default-switch.tsx"],
];

const LABEL_PROPS = {
  Stat: ["label"], Field: ["label", "hint"], PolicyField: ["label", "hint"], EntityPicker: ["label"], Fold: ["label"],
  PageHeader: ["title"],
};
const HIDDEN_PROPS = new Set(["className", "key", "id", "kind", "tone", "size", "type", "to", "href", "role", "lane",
  "name", "value", "defaultValue", "status", "glyph", "target", "rel", "htmlFor", "testId", "align", "width", "mode",
  "variant", "screen", "view", "icon", "dir", "lang", "inputMode", "autoComplete", "pattern", "step", "min", "max",
  "rows", "cols", "accept", "method", "form", "tab", "stage", "workbench", "subject", "entity", "focus", "nav",
  "chip", "fmt", "format", "unit", "currency", "field", "sortKey", "column", "keyPrefix", "capability", "action",
  "gate", "anchor", "hash", "route", "persona", "scope", "src", "alt", "current", "fact", "context", "fill", "stroke",
  "strokeLinecap", "strokeLinejoin", "strokeWidth", "viewBox", "d", "xmlns", "focusable", "points", "cx", "cy", "r",
  "x", "y", "x1", "x2", "y1", "y2", "transform", "opacity", "tabIndex", "colSpan", "rowSpan", "wrap", "loading",
  "decoding", "sandbox", "referrerPolicy", "lanes", "fig", "domain", "svc", "subjectType"]);
const BY_DESIGN = /(Badge|Chip)$|^(GovFlow|GovSplit|Unchanged|SimChip|StatusChip|SourceBadge)$/;
const ACCESSIBLE = /^aria-label$|^ariaLabel$/;

const visibleProp = (n) => !n.startsWith("data-") && !n.startsWith("on") && !HIDDEN_PROPS.has(n)
  && (!n.startsWith("aria-") || ACCESSIBLE.test(n));
const tagName = (el) => (el.tagName ? el.tagName.getText() : "");

function enclosing(node) {
  for (let n = node.parent; n; n = n.parent) {
    if (ts.isFunctionDeclaration(n) && n.name) return n.name.getText();
    if ((ts.isArrowFunction(n) || ts.isFunctionExpression(n)) && n.parent && ts.isVariableDeclaration(n.parent)) {
      return n.parent.name.getText();
    }
    if (ts.isMethodDeclaration(n) && n.name) return n.name.getText();
  }
  return "(module)";
}

function literalText(e) {
  if (ts.isStringLiteral(e) || ts.isNoSubstitutionTemplateLiteral(e)) return e.text;
  if (ts.isTemplateExpression(e)) {
    let s = e.head.text;
    for (const sp of e.templateSpans) s += "${…}" + sp.literal.text;
    return s;
  }
  return null;
}

/** The literals an expression can evaluate to, through ?:, &&, ||, ?? and +. */
function literals(e) {
  if (!e) return [];
  if (ts.isParenthesizedExpression(e)) return literals(e.expression);
  const t = literalText(e);
  if (t != null) return [t];
  if (ts.isConditionalExpression(e)) return [...literals(e.whenTrue), ...literals(e.whenFalse)];
  if (ts.isBinaryExpression(e)) {
    const k = e.operatorToken.kind;
    if (k === ts.SyntaxKind.AmpersandAmpersandToken) return literals(e.right);
    if (k === ts.SyntaxKind.BarBarToken || k === ts.SyntaxKind.QuestionQuestionToken) {
      return [...literals(e.left), ...literals(e.right)];
    }
    if (k === ts.SyntaxKind.PlusToken) {
      const l = literals(e.left), r = literals(e.right);
      return l.length || r.length ? [(l.length ? l.join("|") : "…") + (r.length ? r.join("|") : "…")] : [];
    }
  }
  return [];
}

function insideTermCall(node) {
  for (let n = node.parent; n; n = n.parent) {
    if (ts.isCallExpression(n)) return ["term", "termNode"].includes(n.expression.getText());
    if (ts.isJsxElement(n) || ts.isJsxSelfClosingElement(n) || ts.isJsxAttribute(n)) return false;
  }
  return false;
}

function parentTag(node) {
  for (let n = node.parent; n; n = n.parent) {
    if (ts.isJsxElement(n)) return tagName(n.openingElement);
    if (ts.isJsxSelfClosingElement(n)) return tagName(n);
  }
  return "";
}

const unescape = (s) => s.replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, "\"")
  .replace(/&#39;|&apos;/g, "'").replace(/&nbsp;/g, " ");

export function unreached(file) {
  const src = fs.readFileSync(file, "utf8");
  const sf = ts.createSourceFile(file, src, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const rows = [];
  const add = (node, tag, prop, text) => {
    const t = unescape(text.replace(/\s+/g, " ").trim());
    if (!/[A-Za-z]{2,}/.test(t.replace(/\$\{…\}/g, "")) || insideTermCall(node)) return;
    const bucket = BY_DESIGN.test(tag) ? "by-design" : ACCESSIBLE.test(prop) ? "accessible" : "visible";
    rows.push({ component: enclosing(node), bucket, text: t });
  };
  const visit = (node) => {
    if (ts.isJsxText(node)) add(node, parentTag(node), "", node.getText());
    if (ts.isJsxAttribute(node) && node.initializer) {
      const prop = node.name.getText();
      const tag = tagName(node.parent.parent);
      const init = node.initializer;
      if (!(LABEL_PROPS[tag] || []).includes(prop) && visibleProp(prop)) {
        const lits = ts.isStringLiteral(init) ? [init.text] : ts.isJsxExpression(init) ? literals(init.expression) : [];
        for (const l of lits) add(node, tag, prop, l);
      }
      // A KeyValue item is [key, value]: the key is a label point (termNode), the value is not.
      if (tag === "KeyValue" && prop === "items" && ts.isJsxExpression(init) && init.expression
          && ts.isArrayLiteralExpression(init.expression)) {
        for (const pair of init.expression.elements) {
          if (ts.isArrayLiteralExpression(pair) && pair.elements.length > 1) {
            for (const l of literals(pair.elements[1])) add(pair.elements[1], tag, "value", l);
          }
        }
      }
    }
    if (ts.isJsxExpression(node) && node.parent && (ts.isJsxElement(node.parent) || ts.isJsxFragment(node.parent))) {
      for (const l of literals(node.expression)) add(node, parentTag(node), "", l);
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  const imported = [];
  for (const st of sf.statements) {
    if (!ts.isImportDeclaration(st) || !st.importClause) continue;
    const from = st.moduleSpecifier.text;
    if (!from.startsWith(".") || /(^|\/)ui$/.test(from)) continue;
    const names = st.importClause.name ? [st.importClause.name.getText()] : [];
    const nb = st.importClause.namedBindings;
    if (nb && ts.isNamedImports(nb)) for (const e of nb.elements) if (!e.isTypeOnly) names.push(e.name.getText());
    for (const n of names) if (/^[A-Z]/.test(n) && src.includes("<" + n)) imported.push(n);
  }
  return { rows, imported };
}

function markdown(screens) {
  const out = [];
  const code = (t) => "`" + t.replace(/`/g, "'") + "`";
  for (const [ns, screen, rel] of screens) {
    const { rows, imported } = unreached(path.resolve(ROOT, rel));
    out.push(`**${ns ? `\`ar:${ns}\`` : "no namespace"} — ${screen}** (\`frontend/${rel}\`)`, "");
    const group = (bucket) => {
      const by = new Map();
      for (const r of rows.filter((x) => x.bucket === bucket)) {
        if (!by.has(r.component)) by.set(r.component, []);
        if (!by.get(r.component).includes(r.text)) by.get(r.component).push(r.text);
      }
      return by;
    };
    for (const [c, ts_] of group("visible")) out.push(`- ${code(c)}: ` + ts_.map(code).join(" · "));
    for (const [bucket, title] of [["by-design", "badges, chips and provenance lanes (untranslated by design, owner question 3)"],
                                   ["accessible", "accessible names (aria-label), not shown on screen"]]) {
      const g = group(bucket);
      if (g.size) out.push(`- *${title}*: ` + [...g].map(([c, t]) => `${code(c)} ` + t.map(code).join(" · ")).join("; "));
    }
    if (imported.length) {
      out.push("- *components it renders from other files* (their own texts are outside this list and stay English unless"
        + " they reach a label point): " + imported.map(code).join(", "));
    }
    out.push("");
  }
  return out.join("\n");
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const screens = args.length ? args.map((f) => [null, path.basename(f), path.relative(ROOT, path.resolve(f))]) : SCREENS;
  process.stdout.write(markdown(screens));
}
