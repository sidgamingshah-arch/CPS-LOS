/**
 * Formula Builder — the visual authoring surface for the analyst-authored formulas a
 * FINANCIAL_TEMPLATE carries (extra input lines, extra derived lines, extra ratios). Those
 * formulas land on the DETERMINISTIC figure path: a derived line becomes a real spread cell
 * and a ratio flows into credit-inputs → rating → pricing. The evaluator resolves an unknown
 * reference to 0, so a typo would compute 0 forever and nothing downstream would complain.
 * config-service rejects that at maker-submit; this screen goes one better and makes the typo
 * hard to type in the first place:
 *
 *  · every line reference is INSERTED FROM A PICKER over the resolved chart (canonical inputs +
 *    canonical derived lines + this template's own extra lines), so it cannot be misspelt;
 *  · every function is inserted from its signature, so the arity is right by construction;
 *  · each formula is checked as it is typed (structure · unknown identifier · key collision ·
 *    dependency cycle) by a mirror of the server's rules, and
 *  · a DRY RUN evaluates the whole template against a real deal's actual period values, in the
 *    same dependency order origination-service uses, so the author sees the deterministic
 *    figures the template would produce BEFORE anyone approves it.
 *
 * Governance is unchanged: this is a maker-checker submission like any other master edit
 * (rationale mandatory, approver ≠ maker, server-side validation authoritative). Nothing on
 * this screen writes a figure — the dry run is a preview and is never persisted.
 *
 * TWO DELIBERATE MIRRORS live in this file, both marked below. The grammar/validation rules
 * are duplicated from `helix-common`'s FormulaEvaluator and config-service's
 * TemplateFormulaValidator because there is no formula-validation endpoint to call, and a live
 * preview needs to evaluate in the browser. The SERVER IS ALWAYS AUTHORITATIVE: submit posts
 * the payload and surfaces the server's rejection verbatim, so a drift in the mirror can only
 * ever produce a cosmetic hint, never an accepted-but-wrong template. That is also why a
 * client-flagged issue never BLOCKS a submission — it only asks for a confirmation.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import {
  config, financialTemplates, origination,
  type FinancialTemplatePayload, type FinancialTemplateRecord,
  type TemplateFormulaLine, type TemplateInputLine,
} from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, type Col, DataTable, DegradedNotice, DeterministicBadge, EmptyState, EntityPicker,
  type EntityPickerItem, ErrorState, Field, Fold, GovFlow, HumanBadge, LoadingState, NavLink, Notice, PageHeader, Panel,
  PendingApprovals, Select, StatusChip, Tabs, useAction, useAsync, useDeal, useDeals,
} from "../ui";
import { ADVANCED_RAW_TAB, JsonDiff, PayloadView, RationaleBox } from "../config-forms";
import { SelectorChips, selectorPlain, TemplateLinesReadout } from "../config-readouts";
import { approveMaster, jurisdictionOptions as toJurisdictionOptions, rejectMaster, SelectorPick, withCurrent } from "./selector-pickers";

/* ==========================================================================
 * MIRROR 1 — the canonical chart of accounts.
 * Verbatim from the server's authoring-gate copy (config-service's TemplateFormulaValidator,
 * which mirrors origination-service's CanonicalTaxonomy; if that chart has since been promoted
 * into a shared module, read it from there — these three lists must equal whatever the SERVER
 * validates against, wherever it now lives). No endpoint publishes the chart, and the picker
 * needs it in the browser, hence the copy.
 * Drift direction is benign either way: a key added upstream but missing here simply does not
 * appear in the picker (it can still be typed, and the server accepts it); a key removed
 * upstream but left here would be offered and then rejected by the server at submit. Keep in
 * step when the canonical chart changes.
 * ========================================================================== */
const CANONICAL_INPUT_LINES = [
  "REVENUE", "COGS", "OPERATING_EXPENSES", "DEPRECIATION", "INTEREST_EXPENSE", "TAX",
  "TOTAL_ASSETS", "CURRENT_ASSETS", "CASH", "CURRENT_LIABILITIES",
  "SHORT_TERM_DEBT", "LONG_TERM_DEBT", "CURRENT_PORTION_LTD", "NET_WORTH", "CFO",
];
const CANONICAL_DERIVED_LINES = [
  "GROSS_PROFIT", "EBITDA", "EBIT", "PBT", "PAT", "TOTAL_DEBT", "WORKING_CAPITAL", "DEBT_SERVICE",
];
const STANDARD_RATIOS = [
  "EBITDA_MARGIN", "NET_MARGIN", "GROSS_LEVERAGE", "NET_LEVERAGE", "INTEREST_COVERAGE",
  "DSCR", "CURRENT_RATIO", "GEARING", "RETURN_ON_EQUITY",
];

/* ==========================================================================
 * MIRROR 2 — the formula grammar (helix-common FormulaEvaluator).
 * Same precedence, same closed function set, same conventions: division by ~0 is 0, an unknown
 * reference is 0, a non-finite result is 0, a comparison yields exactly 1 or 0, IF does not
 * short-circuit. Used ONLY for the inline hint and the dry-run preview.
 * ========================================================================== */
const EPS = 1e-9;
const MAX_ARGS = 8;
const MAX_ROUND_DP = 9;
const MAX_DEPTH = 64;
const ROUND_LIMIT = 9.0e15;

type FnSpec = { min: number; max: number; sig: string; help: string; snippet: string; caret: number };

/** The closed function set, alphabetical — mirrors FormulaEvaluator.FUNCTION_SIGNATURES. */
const FUNCTIONS: Record<string, FnSpec> = {
  ABS: { min: 1, max: 1, sig: "ABS(x)", help: "absolute value", snippet: "ABS()", caret: 4 },
  IF: {
    min: 3, max: 3, sig: "IF(cond, a, b)", help: "a when cond is true (non-zero), else b",
    snippet: "IF(, , )", caret: 3,
  },
  MAX: { min: 2, max: MAX_ARGS, sig: "MAX(a, b, …)", help: "largest of 2–8 values", snippet: "MAX(, )", caret: 4 },
  MIN: { min: 2, max: MAX_ARGS, sig: "MIN(a, b, …)", help: "smallest of 2–8 values", snippet: "MIN(, )", caret: 4 },
  ROUND: {
    min: 1, max: 2, sig: "ROUND(x[, dp])", help: "half-up to dp decimals (default 0)",
    snippet: "ROUND()", caret: 6,
  },
};
const FUNCTION_NAMES = Object.keys(FUNCTIONS);
const FUNCTION_SIGNATURES = FUNCTION_NAMES.map((n) => FUNCTIONS[n].sig);

/** Operator affordances — `^` and the comparisons are the newly-available half of the grammar. */
const OPERATORS: { token: string; insert: string; title: string }[] = [
  { token: "+", insert: " + ", title: "add" },
  { token: "−", insert: " - ", title: "subtract" },
  { token: "×", insert: " * ", title: "multiply" },
  { token: "÷", insert: " / ", title: "divide (by ~0 yields 0, never an error)" },
  { token: "^", insert: " ^ ", title: "power (right-associative, binds tighter than a sign)" },
  { token: "( )", insert: "()", title: "parentheses" },
  { token: ">", insert: " > ", title: "greater than (yields 1 or 0)" },
  { token: ">=", insert: " >= ", title: "greater than or equal" },
  { token: "<", insert: " < ", title: "less than" },
  { token: "<=", insert: " <= ", title: "less than or equal" },
  { token: "==", insert: " == ", title: "equal (within 1e-9)" },
  { token: "!=", insert: " != ", title: "not equal" },
];

function arityMessage(name: string, spec: FnSpec, got: number): string {
  const want = spec.min === spec.max
    ? `exactly ${spec.min} argument${spec.min === 1 ? "" : "s"}`
    : `${spec.min} to ${spec.max} arguments`;
  return `calls ${spec.sig} with ${got} argument${got === 1 ? "" : "s"} — ${name} takes ${want}`;
}

/** ROUND's semantics, identical to the server's (Math.round: half-up, ties toward +∞). */
function roundTo(x: number, dpRaw: number): number {
  if (!Number.isFinite(x)) return 0;
  const asked = Number.isFinite(dpRaw) ? Math.round(dpRaw) : 0;
  const dp = Math.max(0, Math.min(MAX_ROUND_DP, asked));
  const scale = Math.pow(10, dp);
  const scaled = x * scale;
  if (!Number.isFinite(scaled) || Math.abs(scaled) >= ROUND_LIMIT) return x;
  return Math.round(scaled) / scale;
}

/**
 * Recursive-descent evaluation of one formula. Throws on any structural problem; `collect`
 * (when given) receives every VARIABLE reference — function names are not identifiers, and
 * because IF evaluates both branches eagerly, the references of both branches are collected.
 */
function evaluate(src: string, vars: Record<string, number>, collect?: Set<string>): number {
  let pos = 0;
  let depth = 0;

  function fail(message: string): never { throw new Error(message); }
  const peek = (): string => (pos < src.length ? src.charAt(pos) : "\0");
  const charAt = (i: number): string => (i < src.length ? src.charAt(i) : "\0");
  const skipWs = () => { while (pos < src.length && /\s/.test(src.charAt(pos))) pos++; };

  /** The relational operator at the cursor, WITHOUT consuming it, or null. */
  function relOp(): string | null {
    const c = peek();
    const n = charAt(pos + 1);
    if (c === "<") return n === "=" ? "<=" : n === ">" ? "<>" : "<";
    if (c === ">") return n === "=" ? ">=" : ">";
    if (c === "=") return n === "=" ? "==" : "=";
    if (c === "!") return n === "=" ? "!=" : null;
    return null;
  }

  function compare(a: number, op: string, b: number): boolean {
    const eq = Math.abs(a - b) <= EPS;
    switch (op) {
      case "<": return !eq && a < b;
      case "<=": return eq || a < b;
      case ">": return !eq && a > b;
      case ">=": return eq || a > b;
      case "=": case "==": return eq;
      default: return !eq;   // "!=" / "<>"
    }
  }

  function expr(): number { return comparison(); }

  /** comparison := additive (relop additive)? — non-associative, exactly as the server. */
  function comparison(): number {
    const left = additive();
    skipWs();
    const op = relOp();
    if (!op) return left;
    pos += op.length;
    const right = additive();
    skipWs();
    const chained = relOp();
    if (chained) {
      fail(`chains comparison operators ('${op}' then '${chained}') — parenthesise the first comparison if that is intended`);
    }
    return compare(left, op, right) ? 1 : 0;
  }

  function additive(): number {
    let v = multiplicative();
    for (;;) {
      skipWs();
      if (peek() === "+") { pos++; v += multiplicative(); }
      else if (peek() === "-") { pos++; v -= multiplicative(); }
      else break;
    }
    return v;
  }

  function multiplicative(): number {
    let v = unary();
    for (;;) {
      skipWs();
      const c = peek();
      if (c === "*") { pos++; v *= unary(); }
      else if (c === "/") { pos++; const d = unary(); v = Math.abs(d) < EPS ? 0 : v / d; }
      else break;
    }
    return v;
  }

  function unary(): number {
    if (++depth > MAX_DEPTH) { depth--; fail(`nests deeper than ${MAX_DEPTH} levels`); }
    try {
      skipWs();
      const c = peek();
      if (c === "-") { pos++; return -unary(); }
      if (c === "+") { pos++; return unary(); }
      return power();
    } finally { depth--; }
  }

  /** power := primary ('^' unary)? — right-associative, binds tighter than a unary sign. */
  function power(): number {
    const base = primary();
    skipWs();
    if (peek() !== "^") return base;
    pos++;
    const r = Math.pow(base, unary());
    return Number.isFinite(r) ? r : 0;
  }

  function primary(): number {
    skipWs();
    const c = peek();
    if (c === "(") {
      pos++;
      const v = expr();
      skipWs();
      if (peek() !== ")") fail("has an unbalanced parenthesis — a ')' is missing");
      pos++;
      return v;
    }
    if (/[0-9.]/.test(c)) return numberLiteral();
    if (/[\p{L}_]/u.test(c)) return nameRef();
    if (c === "\0") fail("ends before its last operand — something is missing after the final operator");
    fail(`contains an unexpected character '${c}'`);
  }

  function numberLiteral(): number {
    const start = pos;
    while (pos < src.length && /[0-9.]/.test(src.charAt(pos))) pos++;
    const raw = src.slice(start, pos);
    if (!/^(\d+\.?\d*|\.\d+)$/.test(raw)) fail(`contains a malformed number literal "${raw}"`);
    return Number(raw);
  }

  /** A name followed by '(' is a function call; otherwise it is a line/driver reference. */
  function nameRef(): number {
    const start = pos;
    while (pos < src.length && /[\p{L}\p{Nd}_]/u.test(src.charAt(pos))) pos++;
    const id = src.slice(start, pos);
    const afterName = pos;
    skipWs();
    if (peek() === "(") {
      const spec = FUNCTIONS[id.toUpperCase()];
      if (!spec) {
        fail(`calls unknown function '${id}' — the supported set is ${FUNCTION_SIGNATURES.join(", ")}`);
      }
      pos++;   // consume '('
      return apply(id.toUpperCase(), argumentList(id, spec));
    }
    pos = afterName;
    collect?.add(id);
    return vars[id] ?? 0;
  }

  function argumentList(name: string, spec: FnSpec): number[] {
    const out: number[] = [];
    skipWs();
    if (peek() === ")") {
      pos++;
    } else {
      for (;;) {
        out.push(expr());
        if (out.length > spec.max) fail(arityMessage(name, spec, out.length));
        skipWs();
        const c = peek();
        if (c === ",") { pos++; continue; }
        if (c === ")") { pos++; break; }
        fail(`expects ',' or ')' after argument ${out.length} of ${name}(…)`);
      }
    }
    if (out.length < spec.min || out.length > spec.max) fail(arityMessage(name, spec, out.length));
    return out;
  }

  function apply(name: string, a: number[]): number {
    switch (name) {
      case "ABS": return Math.abs(a[0]);
      case "IF": return Math.abs(a[0]) > EPS ? a[1] : a[2];
      case "MAX": return a.reduce((m, x) => Math.max(m, x), a[0]);
      case "MIN": return a.reduce((m, x) => Math.min(m, x), a[0]);
      case "ROUND": return roundTo(a[0], a.length > 1 ? a[1] : 0);
      default: return fail(`calls unknown function '${name}'`);
    }
  }

  const value = expr();
  skipWs();
  if (pos < src.length) fail(`has an unexpected '${src.charAt(pos)}' after a complete expression`);
  return value;
}

type FormulaAnalysis = { ok: boolean; error?: string; identifiers: string[] };

/** Parse-only pass: the mirror of FormulaEvaluator.analyse. */
function analyseFormula(src: string | undefined): FormulaAnalysis {
  if (!src || !src.trim()) return { ok: false, error: "is empty", identifiers: [] };
  const ids = new Set<string>();
  try {
    evaluate(src, {}, ids);
    return { ok: true, identifiers: [...ids] };
  } catch (e: any) {
    return { ok: false, error: e?.message || "cannot be parsed", identifiers: [...ids] };
  }
}

/** Evaluate for the preview. Returns null when the formula does not parse. */
function evalFormula(src: string | undefined, vars: Record<string, number>): number | null {
  if (!src || !src.trim()) return null;
  try { return evaluate(src, vars); } catch { return null; }
}

/* ---------------------------------------------------------------- dependency order
 * Kahn, stable — the mirror of helix-common's FormulaGraph, which is what
 * origination-service uses to evaluate a template's derived lines. Declaration order is
 * preserved wherever dependencies allow, so the preview's order IS the server's order. */
function orderFormulas(deps: Record<string, string[]>): { ordered: string[]; cyclic: string[] } {
  const keys = Object.keys(deps);
  const placed = new Set<string>();
  const ordered: string[] = [];
  let progress = true;
  while (progress && placed.size < keys.length) {
    progress = false;
    for (const k of keys) {
      if (placed.has(k)) continue;
      const ready = deps[k].every((d) => !(d in deps) || placed.has(d));
      if (ready) { ordered.push(k); placed.add(k); progress = true; }
    }
  }
  return { ordered, cyclic: keys.filter((k) => !placed.has(k)) };
}

/* ==========================================================================
 * Template-level validation — the mirror of TemplateFormulaValidator's FINANCIAL_TEMPLATE
 * branch (structure · unknown identifiers · key collisions · cycles).
 * ========================================================================== */
type TemplateIssue = { where: string; key: string; message: string };

function rows<T>(v: unknown): T[] {
  return Array.isArray(v) ? (v as T[]) : [];
}
const text = (v: unknown): string => (v == null ? "" : String(v).trim());

function validateTemplate(p: FinancialTemplatePayload): TemplateIssue[] {
  const issues: TemplateIssue[] = [];
  if (!text(p.templateKey)) {
    issues.push({
      where: "payload", key: "templateKey",
      message: "no templateKey — a template with no key resolves as \"(none)\" and cannot be told apart from an unresolved template",
    });
  }
  // A list that is present but not an array is silently skipped by the consumers, which is
  // how a hand-edited payload ends up declaring nothing. config-service reports it; so do we.
  for (const field of ["extraInputLines", "extraDerivedLines", "extraRatios"] as const) {
    const raw = p[field];
    if (raw != null && !Array.isArray(raw)) {
      issues.push({
        where: "payload", key: field,
        message: "must be a list of {key,label,formula} objects — as written it would be silently ignored",
      });
    }
  }
  const inputs = rows<TemplateInputLine>(p.extraInputLines);
  const derived = rows<TemplateFormulaLine>(p.extraDerivedLines);
  const ratios = rows<TemplateFormulaLine>(p.extraRatios);
  const canonical = new Set([...CANONICAL_INPUT_LINES, ...CANONICAL_DERIVED_LINES]);

  const inputKeys = new Set<string>();
  inputs.forEach((l, i) => {
    const k = text(l.key);
    if (!k) { issues.push({ where: "extraInputLines", key: `#${i + 1}`, message: "declares no key — it would be silently ignored" }); return; }
    if (canonical.has(k)) {
      issues.push({ where: "extraInputLines", key: k, message: `collides with the canonical chart line '${k}' — the same cell would be listed twice; rename it` });
    } else if (inputKeys.has(k)) {
      issues.push({ where: "extraInputLines", key: k, message: "is declared more than once" });
    } else { inputKeys.add(k); }
  });

  const derivedKeys = new Set<string>();
  derived.forEach((l, i) => {
    const k = text(l.key);
    if (!k) { issues.push({ where: "extraDerivedLines", key: `#${i + 1}`, message: "declares no key — it would be silently ignored" }); return; }
    if (canonical.has(k)) {
      issues.push({ where: "extraDerivedLines", key: k, message: `collides with the canonical chart line '${k}' — it would create a DUPLICATE spread cell (the engine already computes it); rename it` });
    } else if (inputKeys.has(k)) {
      issues.push({ where: "extraDerivedLines", key: k, message: "collides with an extra INPUT line — a key is either entered or computed, not both" });
    } else if (derivedKeys.has(k)) {
      issues.push({ where: "extraDerivedLines", key: k, message: "is declared more than once" });
    } else { derivedKeys.add(k); }
  });

  const ratioKeys = new Set<string>();
  ratios.forEach((r, i) => {
    const k = text(r.key);
    if (!k) { issues.push({ where: "extraRatios", key: `#${i + 1}`, message: "declares no key — it would be silently ignored" }); return; }
    if (STANDARD_RATIOS.includes(k)) {
      issues.push({ where: "extraRatios", key: k, message: `collides with the standard ratio '${k}' — the standard set always wins, so this formula would be SILENTLY DROPPED; rename it (e.g. '${k}_ADJ')` });
    } else if (ratioKeys.has(k)) {
      issues.push({ where: "extraRatios", key: k, message: "is declared more than once" });
    } else { ratioKeys.add(k); }
  });

  // ---- structure + identifier resolution. Ratios share the derived namespace: they are
  // evaluated over the period's VALUES map, so a ratio may not reference another ratio.
  const namespace = new Set([...canonical, ...inputKeys, ...derivedKeys]);
  const deps: Record<string, string[]> = {};
  const checkFormula = (where: string, key: string, formula: string | undefined): string[] => {
    if (!text(formula)) {
      issues.push({ where, key, message: "declares no formula — the line would be listed in the chart but never computed" });
      return [];
    }
    const a = analyseFormula(formula);
    if (!a.ok) { issues.push({ where, key, message: `formula ${a.error}` }); return []; }
    for (const id of a.identifiers) {
      if (namespace.has(id)) continue;
      const fn = FUNCTION_NAMES.find((n) => n.toLowerCase() === id.toLowerCase());
      issues.push(fn
        ? { where, key, message: `references '${id}' as a line, but '${id}' is a FUNCTION — call it as ${FUNCTIONS[fn].sig}` }
        : { where, key, message: `references unknown identifier '${id}' — it would silently evaluate to 0` });
    }
    return a.identifiers;
  };
  derived.forEach((l) => {
    const k = text(l.key);
    if (!k) return;
    const refs = checkFormula("extraDerivedLines", k, l.formula);
    if (!(k in deps)) deps[k] = refs.filter((r) => derivedKeys.has(r));
  });
  ratios.forEach((r) => {
    const k = text(r.key);
    if (k) checkFormula("extraRatios", k, r.formula);
  });

  const { cyclic } = orderFormulas(deps);
  if (cyclic.length > 0) {
    issues.push({
      where: "extraDerivedLines", key: cyclic.join(" + "),
      message: "form a circular dependency — no evaluation order exists, so every line in the cycle would resolve to 0",
    });
  }
  return issues;
}

/* ============================================================== small helpers */

const STARTER: FinancialTemplatePayload = {
  templateKey: "fin-my-chart",
  displayName: "My chart of accounts",
  selector: {},
  extraInputLines: [{ key: "INVENTORY", label: "Inventory" }],
  extraDerivedLines: [{ key: "INVENTORY_DAYS", label: "Inventory days", formula: "INVENTORY / COGS * 365" }],
  extraRatios: [{ key: "ASSET_TURNOVER", label: "Asset turnover (x)", formula: "REVENUE / TOTAL_ASSETS" }],
};

const clone = <T,>(o: T): T => JSON.parse(JSON.stringify(o ?? null));

function moveIn<T>(list: T[], i: number, d: -1 | 1): T[] {
  const j = i + d;
  if (j < 0 || j >= list.length) return list;
  const next = list.slice();
  const t = next[i]; next[i] = next[j]; next[j] = t;
  return next;
}

/**
 * Drop the empty keys the structured editor may leave behind; keep everything else verbatim.
 * A list that is NOT an array is passed through UNTOUCHED rather than coerced to `[]`: the Raw
 * JSON escape hatch is explicitly advertised for hand-editing, so `"extraRatios": "oops"` is
 * reachable through the intended workflow, and there are two wrong ways to handle it —
 * `.map`-ing it throws DURING RENDER (this runs inside a useMemo) and blanks the screen, while
 * silently replacing it with `[]` would discard the author's edit and submit a template that
 * quietly declares nothing. Passing it through lets config-service reject it and say why.
 */
function normalise(p: FinancialTemplatePayload): FinancialTemplatePayload {
  const out = clone(p);
  if (out.selector && typeof out.selector === "object") {
    for (const k of Object.keys(out.selector) as (keyof typeof out.selector)[]) {
      if (!text(out.selector[k])) delete out.selector[k];
    }
  }
  const trim = (list: unknown): unknown =>
    (Array.isArray(list)
      ? list.map((r) => (r && typeof r === "object"
        ? { ...r, key: text((r as TemplateInputLine).key), label: text((r as TemplateInputLine).label) }
        : r))
      : list);
  out.extraInputLines = trim(out.extraInputLines) as TemplateInputLine[];
  out.extraDerivedLines = trim(out.extraDerivedLines) as TemplateFormulaLine[];
  out.extraRatios = trim(out.extraRatios) as TemplateFormulaLine[];
  return out;
}

const fmtNum = (v: number): string =>
  Math.abs(v) >= 1e6 || (v !== 0 && Math.abs(v) < 1e-3)
    ? v.toExponential(4)
    : v.toLocaleString(undefined, { maximumFractionDigits: 4 });

/* ================================================================= row controls */

function RowCtrls({ i, len, onMove, onRemove, removeTitle }: {
  i: number; len: number; onMove: (i: number, d: -1 | 1) => void;
  onRemove: (i: number) => void; removeTitle: string;
}) {
  return (
    <div className="cfgform-row-ctrls">
      <button type="button" className="cfgform-move" title="Move up" aria-label="Move up"
        disabled={i === 0} onClick={() => onMove(i, -1)}>↑</button>
      <button type="button" className="cfgform-move" title="Move down" aria-label="Move down"
        disabled={i === len - 1} onClick={() => onMove(i, 1)}>↓</button>
      <button type="button" className="cfgform-del" title={removeTitle} aria-label={removeTitle}
        onClick={() => onRemove(i)}>✕</button>
    </div>
  );
}

/* =============================================================== formula input */

type IdGroup = { label: string; keys: string[] };

/**
 * One formula field: a monospace expression box, an identifier picker over the resolved chart
 * (so a reference is inserted, never typed), a function palette keyed by signature, an operator
 * palette, the inline validation verdict and — when a dry run is loaded — the value the formula
 * evaluates to for that deal's period.
 */
function FormulaInput({ value, onChange, groups, error, preview, previewLabel }: {
  value: string;
  onChange: (v: string) => void;
  groups: IdGroup[];
  error?: string;
  preview?: number | null;
  previewLabel?: string;
}) {
  const ref = useRef<HTMLInputElement>(null);
  const [showPalette, setShowPalette] = useState(false);
  // Where the last real caret was. An input that has never been focused reports
  // selectionStart === 0 (NOT null), so trusting it blindly makes the first insertion into a
  // pre-populated formula PREPEND — e.g. picking REVENUE on a cloned template's
  // "INVENTORY / COGS * 365" yields "REVENUEINVENTORY / COGS * 365", which is exactly the
  // hand-repair this screen exists to avoid. Only a focused box has a meaningful caret;
  // otherwise we append.
  const caretRef = useRef<number | null>(null);

  const rememberCaret = () => {
    const el = ref.current;
    caretRef.current = el ? el.selectionStart : null;
  };

  /** Insert `snippet` at the caret (replacing any selection) and park the caret at `caretAt`. */
  function insert(snippet: string, caretAt = snippet.length) {
    const el = ref.current;
    const focused = !!el && typeof document !== "undefined" && document.activeElement === el;
    const remembered = caretRef.current;
    const start = focused
      ? (el.selectionStart ?? value.length)
      : (remembered == null ? value.length : Math.min(remembered, value.length));
    const end = focused ? (el.selectionEnd ?? start) : start;
    onChange(value.slice(0, start) + snippet + value.slice(end));
    const caret = start + caretAt;
    caretRef.current = caret;
    requestAnimationFrame(() => {
      if (!ref.current) return;
      ref.current.focus();
      ref.current.setSelectionRange(caret, caret);
    });
  }

  const analysis = analyseFormula(value);
  // The verdict is the row's own feedback: a parse error is shown here even when the row has no
  // key yet (the keyed `error` prop cannot be matched to a blank key), so a broken formula is
  // never silently unannotated.
  const verdict = analysis.ok
    ? (error
      ? null
      : <span className="muted small">parses · references {analysis.identifiers.join(", ") || "no lines"}</span>)
    : <span className="field-error small" role="alert">{analysis.error}</span>;

  return (
    <div className="mt-8">
      <Field label="Formula" required error={error}
        hint="Insert references from the picker — a typed key that is not on the chart is rejected at submit.">
        <input ref={ref} className="mono small" value={value} spellCheck={false}
          onChange={(e) => { onChange(e.target.value); rememberCaret(); }}
          onSelect={rememberCaret} onKeyUp={rememberCaret} onClick={rememberCaret}
          onBlur={rememberCaret} />
      </Field>
      <div className="cfgform-inline-row mt-4">
        {/* The picker inserts and resets: its value is always "", so each pick is one insertion. */}
        <Select className="cfgform-inline-sel" value="" ariaLabel="Insert a line reference"
          placeholder="+ insert line reference…" autoSingle={false}
          options={groups.flatMap((g) => g.keys.map((k) => ({ code: k, label: `${k} · ${g.label}` })))}
          onChange={(v) => { if (v) insert(v); }} />
        <button type="button" className="chip-toggle" onClick={() => setShowPalette((s) => !s)}
          aria-expanded={showPalette}>
          {showPalette ? "hide" : "ƒ + operators"}
        </button>
        {preview != null && (
          <span className="cfgform-inline-tag" title={previewLabel}>
            = {fmtNum(preview)}
          </span>
        )}
        {preview != null && <DeterministicBadge label="DRY RUN" />}
        {verdict}
      </div>
      {showPalette && (
        <div className="mt-4">
          <div className="chip-row">
            {FUNCTION_NAMES.map((n) => (
              <button key={n} type="button" className="chip-toggle"
                title={`${FUNCTIONS[n].sig} — ${FUNCTIONS[n].help}`}
                onClick={() => insert(FUNCTIONS[n].snippet, FUNCTIONS[n].caret)}>
                {FUNCTIONS[n].sig}
              </button>
            ))}
          </div>
          <div className="chip-row mt-4">
            {OPERATORS.map((o) => (
              <button key={o.token} type="button" className="chip-toggle" title={o.title}
                onClick={() => insert(o.insert, o.token === "( )" ? 1 : o.insert.length)}>
                {o.token}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/* ============================================================== list editors */

function InputLinesEditor({ value, onChange }: {
  value: TemplateInputLine[]; onChange: (v: TemplateInputLine[]) => void;
}) {
  const list = value || [];
  const patch = (i: number, p: Partial<TemplateInputLine>) =>
    onChange(list.map((r, idx) => (idx === i ? { ...r, ...p } : r)));
  return (
    <div className="cfgform-block">
      <div className="cfgform-block-head">
        <span className="cfgform-block-title">EXTRA INPUT LINES</span>
        <Badge>{list.length}</Badge>
      </div>
      <div className="cfgform-list-hint">
        Entered by the analyst on the spreading grid, never computed. They join the formula
        namespace, so a derived line or ratio can reference them.
      </div>
      {list.length === 0 && <div className="cfgform-list-empty">No extra input lines — the canonical 15 are always spread.</div>}
      {list.map((r, i) => (
        <div className="cfgform-row" key={i}>
          <div className="cfgform-row-idx">{i + 1}</div>
          <div className="cfgform-row-fields">
            <div className="cfgform-cell">
              <Field label="Key" required hint="UPPER_SNAKE_CASE taxonomy key">
                <input className="mono" value={r.key ?? ""} spellCheck={false}
                  onChange={(e) => patch(i, { key: e.target.value.toUpperCase() })} />
              </Field>
            </div>
            <div className="cfgform-cell">
              <Field label="Label" required>
                <input value={r.label ?? ""} onChange={(e) => patch(i, { label: e.target.value })} />
              </Field>
            </div>
          </div>
          <RowCtrls i={i} len={list.length} removeTitle="Remove input line"
            onMove={(idx, d) => onChange(moveIn(list, idx, d))}
            onRemove={(idx) => onChange(list.filter((_, j) => j !== idx))} />
        </div>
      ))}
      <Button kind="subtle" onClick={() => onChange([...list, { key: "", label: "" }])}>+ Input line</Button>
    </div>
  );
}

function FormulaLinesEditor({ title, hint, emptyHint, value, onChange, groups, issueFor, previewFor, previewLabel, addLabel }: {
  title: string;
  hint: string;
  emptyHint: string;
  value: TemplateFormulaLine[];
  onChange: (v: TemplateFormulaLine[]) => void;
  groups: IdGroup[];
  issueFor: (key: string) => string | undefined;
  previewFor: (key: string) => number | null | undefined;
  previewLabel: string;
  addLabel: string;
}) {
  const list = value || [];
  const patch = (i: number, p: Partial<TemplateFormulaLine>) =>
    onChange(list.map((r, idx) => (idx === i ? { ...r, ...p } : r)));
  return (
    <div className="cfgform-block">
      <div className="cfgform-block-head">
        <span className="cfgform-block-title">{title}</span>
        <Badge>{list.length}</Badge>
      </div>
      <div className="cfgform-list-hint">{hint}</div>
      {list.length === 0 && <div className="cfgform-list-empty">{emptyHint}</div>}
      {list.map((r, i) => (
        <div className="cfgform-row" key={i}>
          <div className="cfgform-row-idx">{i + 1}</div>
          <div className="grow">
            <div className="cfgform-row-fields">
              <div className="cfgform-cell">
                <Field label="Key" required hint="UPPER_SNAKE_CASE">
                  <input className="mono" value={r.key ?? ""} spellCheck={false}
                    onChange={(e) => patch(i, { key: e.target.value.toUpperCase() })} />
                </Field>
              </div>
              <div className="cfgform-cell">
                <Field label="Label" required>
                  <input value={r.label ?? ""} onChange={(e) => patch(i, { label: e.target.value })} />
                </Field>
              </div>
            </div>
            <FormulaInput value={r.formula ?? ""} groups={groups}
              onChange={(v) => patch(i, { formula: v })}
              error={issueFor(text(r.key))}
              preview={previewFor(text(r.key))}
              previewLabel={previewLabel} />
          </div>
          <RowCtrls i={i} len={list.length} removeTitle="Remove line"
            onMove={(idx, d) => onChange(moveIn(list, idx, d))}
            onRemove={(idx) => onChange(list.filter((_, j) => j !== idx))} />
        </div>
      ))}
      <Button kind="subtle" onClick={() => onChange([...list, { key: "", label: "", formula: "" }])}>{addLabel}</Button>
    </div>
  );
}

/* ==================================================================== screen */

const INFO = (
  <>
    Author a FINANCIAL_TEMPLATE's extra input lines, derived lines and ratios visually. References
    are inserted from the resolved chart, functions from their signatures, and the dry run evaluates
    the template against a real deal's period in the same dependency order the spreading engine
    uses. The in-browser check mirrors config-service's authoring gate; the server validates
    authoritatively at submit. Nothing here writes a figure: the template takes effect only once a
    different named checker approves it.
  </>
);

/** One row of the dry-run result table. */
type DryRow = { key: string; kind: "DERIVED LINE" | "RATIO"; value: number | null };

export default function FormulaBuilder() {
  const { actor, recentDeals } = useApp();
  const { run, busy } = useAction();
  const active = useAsync(() => financialTemplates.active(), []);
  const pending = useAsync(() => financialTemplates.pending(), []);
  const jurisdictions = useAsync(() => config.jurisdictions(), []);
  const jurisdictionOpts = toJurisdictionOptions(jurisdictions.data);

  const [recordKey, setRecordKey] = useState(STARTER.templateKey);
  const [jurisdiction, setJurisdiction] = useState("");
  const [tmpl, setTmpl] = useState<FinancialTemplatePayload>(() => clone(STARTER));
  const [mode, setMode] = useState<"form" | "raw">("form");
  const [rawText, setRawText] = useState(() => JSON.stringify(STARTER, null, 2));
  const [rawError, setRawError] = useState("");
  const [rationale, setRationale] = useState("");
  const [attempted, setAttempted] = useState(false);

  // ---- dry run: on the ACTIVE deal (contract §2.1) — picking another deal here moves ctx.ref ----
  const { ref: dryRef, deal: dryDeal, setRef: setDryRef } = useDeal();
  const { deals, loading: dealsLoading, error: dealsError } = useDeals();
  const [periodIdx, setPeriodIdx] = useState(0);
  const [manualInputs, setManualInputs] = useState<Record<string, string>>({});
  useEffect(() => { setPeriodIdx(0); }, [dryRef]);
  const analysis = useAsync(
    () => (dryRef ? origination.analysis(dryRef) : Promise.resolve(null)),
    [dryRef],
  );
  const dealItems: EntityPickerItem[] = useMemo(() => {
    const items = deals.map((d: any) => ({
      id: String(d.reference), label: String(d.reference), sublabel: d.counterpartyName ?? undefined, meta: d.status ?? undefined,
    }));
    if (dryDeal && !items.some((i) => i.id === dryDeal.reference)) {
      items.unshift({ id: dryDeal.reference, label: dryDeal.reference, sublabel: dryDeal.counterpartyName ?? undefined, meta: dryDeal.status ?? undefined });
    }
    return items;
  }, [deals, dryDeal]);

  const reload = () => { active.reload(); pending.reload(); };

  /** The payload that would be submitted: the parsed raw buffer, or the normalised form state. */
  const current = useMemo<{ value: FinancialTemplatePayload | null; ok: boolean }>(() => {
    if (mode === "raw") {
      try { return { value: JSON.parse(rawText) as FinancialTemplatePayload, ok: true }; }
      catch { return { value: null, ok: false }; }
    }
    return { value: normalise(tmpl), ok: true };
  }, [mode, rawText, tmpl]);

  const activeMatch = useMemo(
    () => (active.data || []).find((r) =>
      r.recordKey === recordKey.trim() && (r.jurisdiction || "") === jurisdiction.trim()) || null,
    [active.data, recordKey, jurisdiction],
  );
  const isEdit = !!activeMatch;

  // The STRUCTURED EDITORS bind to `tmpl` verbatim — untrimmed, so a label can be typed with
  // interior/trailing spaces without the field fighting the keystrokes.
  const formInputLines = rows<TemplateInputLine>(tmpl.extraInputLines);
  const formDerivedLines = rows<TemplateFormulaLine>(tmpl.extraDerivedLines);
  const formRatioLines = rows<TemplateFormulaLine>(tmpl.extraRatios);

  // Everything that REPORTS on the template — the picker, the validation table and the dry
  // run — reads the EFFECTIVE payload (`current.value`), i.e. the exact object that would be
  // submitted. In Raw JSON mode `tmpl` is frozen at whatever the last Form/Load set, so
  // reading it there would show figures for the previous formulas under a DETERMINISTIC badge.
  const effective = current.ok ? current.value : null;
  const inputLines = rows<TemplateInputLine>(effective?.extraInputLines);
  const derivedLines = rows<TemplateFormulaLine>(effective?.extraDerivedLines);
  const ratioLines = rows<TemplateFormulaLine>(effective?.extraRatios);

  /**
   * The picker's groups — exactly the legal identifier namespace, nothing more, which is what
   * makes a mistyped reference impossible rather than merely rejected. Rebuilt each render
   * (trivially cheap, and no memoised child depends on its identity).
   */
  const groups: IdGroup[] = [
    { label: "Canonical input lines (always spread)", keys: CANONICAL_INPUT_LINES },
    { label: "Canonical derived lines (engine-computed)", keys: CANONICAL_DERIVED_LINES },
    { label: "This template · extra input lines", keys: inputLines.map((l) => text(l.key)).filter(Boolean) },
    { label: "This template · extra derived lines", keys: derivedLines.map((l) => text(l.key)).filter(Boolean) },
  ];

  const issues = useMemo(
    () => (effective ? validateTemplate(effective) : []),
    [effective],
  );
  /**
   * EVERY issue recorded against one row, joined — a key collision must not hide a formula
   * problem on the same row, which reporting only the first match used to do.
   */
  const issueFor = (where: string) => (key: string): string | undefined => {
    if (!key) return undefined;
    const hits = issues.filter((i) => i.where === where && i.key === key);
    return hits.length === 0 ? undefined : hits.map((i) => i.message).join(" · ");
  };

  // ---- the dry run's base values ----
  const periods: any[] = analysis.data?.periods || [];
  const period = periods[Math.min(periodIdx, Math.max(0, periods.length - 1))] || null;

  const dealValues: Record<string, number> = useMemo(() => {
    const out: Record<string, number> = {};
    for (const c of (period?.lines || []) as any[]) {
      if (typeof c?.value === "number" && Number.isFinite(c.value)) out[c.taxonomyKey] = c.value;
    }
    return out;
  }, [period]);

  /**
   * The variable map origination-service would build for THIS template on THAT period: the
   * canonical chart from the deal's spread, plus this template's extra input lines (taken from
   * the deal's spread when the analyst happens to have that line, else typed in below). Keys
   * the deal's own template adds are deliberately excluded — they would not exist for a deal
   * that resolved this template.
   */
  const previewBase: Record<string, number> = useMemo(() => {
    const legal = new Set([...CANONICAL_INPUT_LINES, ...CANONICAL_DERIVED_LINES]);
    const out: Record<string, number> = {};
    for (const [k, v] of Object.entries(dealValues)) if (legal.has(k)) out[k] = v;
    for (const l of inputLines) {
      const k = text(l.key);
      if (!k) continue;
      const manual = manualInputs[k];
      if (manual != null && manual.trim() !== "" && Number.isFinite(Number(manual))) out[k] = Number(manual);
      else if (k in dealValues) out[k] = dealValues[k];
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dealValues, JSON.stringify(inputLines), manualInputs]);

  /**
   * Extra input lines this template declares that the CHOSEN DEAL'S SPREAD does not carry —
   * they resolve to 0 unless the author supplies a dry-run value. Deliberately derived from
   * `dealValues`, NOT from `previewBase`: `previewBase` includes the manual value, so keying
   * off it removed the line from this list on the first keystroke and unmounted the number box
   * mid-typing, leaving a single digit silently feeding every preview with no way to see or
   * change it.
   */
  const manualCandidates: string[] = useMemo(
    () => inputLines.map((l) => text(l.key)).filter((k) => k && !(k in dealValues)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [JSON.stringify(inputLines), dealValues],
  );

  const preview = useMemo(() => {
    if (!period) return null;
    const vals: Record<string, number> = { ...previewBase };
    const formulas: Record<string, string> = {};
    for (const d of derivedLines) {
      const k = text(d.key);
      if (k && text(d.formula) && !(k in vals)) formulas[k] = d.formula;
    }
    const deps: Record<string, string[]> = {};
    for (const [k, f] of Object.entries(formulas)) {
      const a = analyseFormula(f);
      deps[k] = a.ok ? a.identifiers.filter((r) => r in formulas) : [];
    }
    const { ordered, cyclic } = orderFormulas(deps);
    const derivedOut: Record<string, number | null> = {};
    for (const k of [...ordered, ...cyclic]) {
      const v = evalFormula(formulas[k], vals);
      derivedOut[k] = v;
      if (v != null) vals[k] = v;
    }
    const ratioOut: Record<string, number | null> = {};
    for (const r of ratioLines) {
      const k = text(r.key);
      if (!k) continue;
      const v = evalFormula(r.formula, vals);
      // origination-service applies the platform's 3-dp ratio convention (evalRounded).
      ratioOut[k] = v == null ? null : Math.round(v * 1000) / 1000;
    }
    return { derived: derivedOut, ratios: ratioOut, order: [...ordered, ...cyclic] };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [period, previewBase, JSON.stringify(derivedLines), JSON.stringify(ratioLines)]);

  const derivedPreview = (key: string) => (preview ? preview.derived[key] : undefined);
  const ratioPreview = (key: string) => (preview ? preview.ratios[key] : undefined);

  const dryRows: DryRow[] = preview
    ? [
      ...preview.order.map((k) => ({ key: k, kind: "DERIVED LINE" as const, value: preview.derived[k] ?? null })),
      ...Object.keys(preview.ratios).map((k) => ({ key: k, kind: "RATIO" as const, value: preview.ratios[k] ?? null })),
    ]
    : [];

  /* ------------------------------------------------------------- mutations */
  const setField = (k: keyof FinancialTemplatePayload, v: unknown) =>
    setTmpl((t) => ({ ...t, [k]: v }));
  const setSelector = (k: "jurisdiction" | "sector" | "segment", v: string) =>
    setTmpl((t) => ({ ...t, selector: { ...(t.selector || {}), [k]: v } }));

  function loadInto(rec: FinancialTemplateRecord) {
    setRecordKey(rec.recordKey);
    setJurisdiction(rec.jurisdiction || "");
    setTmpl(clone(rec.payload));
    setRawText(JSON.stringify(rec.payload, null, 2));
    setRawError("");
    setMode("form");
    setRationale("");
    setAttempted(false);
    setManualInputs({});
    document.getElementById("fb-author")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function resetStarter() {
    setRecordKey(STARTER.templateKey);
    setJurisdiction("");
    setTmpl(clone(STARTER));
    setRawText(JSON.stringify(STARTER, null, 2));
    setRawError("");
    setMode("form");
    setRationale("");
    setAttempted(false);
    setManualInputs({});
  }

  function toForm() {
    try {
      setTmpl(clone(JSON.parse(rawText)));
      setRawError("");
      setMode("form");
    } catch (e: any) {
      setRawError("Invalid JSON — fix it before switching to the form: " + e.message);
    }
  }
  function toRaw() {
    setRawText(JSON.stringify(normalise(tmpl), null, 2));
    setRawError("");
    setMode("raw");
  }

  // Field-level validation (contract §6.4): shown in the Field error slots once a submit was tried.
  // The rationale rule matches Model Builder: required when the submission supersedes an active
  // version, optional for a new template.
  const keyError = attempted && !recordKey.trim() ? "A record key is required." : undefined;
  const templateKeyError = attempted && mode === "form" && !text(tmpl.templateKey)
    ? "A template key is required." : undefined;

  function submit() {
    setAttempted(true);
    if (!recordKey.trim() || !current.ok || !current.value || (isEdit && !rationale.trim())) return;
    if (mode === "form" && !text(tmpl.templateKey)) return;
    const key = recordKey.trim();
    const body: {
      recordKey: string; payload: FinancialTemplatePayload; jurisdiction?: string; comment?: string;
    } = { recordKey: key, payload: current.value };
    if (jurisdiction.trim()) body.jurisdiction = jurisdiction.trim();
    if (rationale.trim()) body.comment = rationale.trim();
    // A client-flagged issue never BLOCKS (the mirror may have drifted; the server decides) — it
    // asks once, and Cancel sends nothing.
    run(() => financialTemplates.submit(body, actor), {
      success: (rec: any) => `Submitted ${key} for approval (id ${rec?.id}) — a different person must approve it`,
      reload,
      confirm: issues.length > 0 ? {
        title: `Submit with ${issues.length} flagged issue${issues.length === 1 ? "" : "s"}?`,
        body: "The in-browser check flagged the issues listed under Validation. config-service validates "
          + "authoritatively and rejects a bad formula naming the line key.",
        confirmLabel: "Submit anyway",
      } : undefined,
    });
  }

  /** The ACTIVE record a pending record would supersede — what a checker must diff against. */
  const activeRecordFor = (rec: FinancialTemplateRecord) => (active.data || []).find((r) =>
    r.recordKey === rec.recordKey && (r.jurisdiction || "") === (rec.jurisdiction || "")) || null;

  const activeCols: Col<FinancialTemplateRecord>[] = [
    {
      key: "template", header: "Template", value: (r) => r.payload?.templateKey || r.recordKey,
      render: (r) => (
        <div><b className="ref">{r.payload?.templateKey || r.recordKey}</b><div className="muted small">{r.payload?.displayName}</div></div>
      ),
    },
    {
      key: "selector", header: "Selector", value: (r) => selectorPlain(r.payload?.selector),
      render: (r) => <SelectorChips selector={r.payload?.selector} />,
    },
    {
      key: "lines", header: "Lines", nowrap: true, sortable: false,
      value: (r) => `${rows(r.payload?.extraInputLines).length}i ${rows(r.payload?.extraDerivedLines).length}d ${rows(r.payload?.extraRatios).length}r`,
      render: (r) => (
        <span className="small" title="extra input lines · derived lines · ratios">
          {rows(r.payload?.extraInputLines).length} in · {rows(r.payload?.extraDerivedLines).length} derived · {rows(r.payload?.extraRatios).length} ratios
        </span>
      ),
    },
    { key: "version", header: "Version", nowrap: true, value: (r) => r.version, render: (r) => <span className="ref">v{r.version}</span> },
    { key: "payload", header: "Payload", sortable: false, filterable: false, csv: false, render: (r) => <PayloadView payload={r.payload} /> },
    {
      key: "edit", header: "", sortable: false, filterable: false, csv: false,
      render: (r) => <Button kind="ghost" size="sm" onClick={() => loadInto(r)}>Clone / edit</Button>,
    },
  ];

  const dryCols: Col<DryRow>[] = [
    { key: "key", header: "Key", render: (r) => <span className="ref">{r.key}</span> },
    { key: "kind", header: "Kind", nowrap: true, render: (r) => <Badge kind="info">{r.kind === "RATIO" ? "RATIO · 3 DP" : "DERIVED LINE"}</Badge> },
    {
      key: "value", header: "Value", align: "right", value: (r) => (r.value == null ? "" : r.value),
      render: (r) => (r.value == null ? <span className="muted">— formula does not parse</span> : <span className="num">{fmtNum(r.value)}</span>),
    },
  ];

  const issueCols: Col<TemplateIssue>[] = [
    { key: "where", header: "Where", render: (i) => <span className="mono small">{i.where}</span> },
    { key: "key", header: "Key", render: (i) => <span className="ref">{i.key}</span> },
    { key: "message", header: "Problem" },
  ];

  /* --------------------------------------------------------------- render */
  return (
    <div className="stack">
      <PageHeader lanes={["human", "det"]} laneLabels={{ human: "MAKER-CHECKER", det: "FIGURES DETERMINISTIC" }}
        info={INFO}
        status={<GovFlow lane="human" ai="ANALYST AUTHORS FORMULA" human="CHECKER APPROVES" note="FIGURES DETERMINISTIC" />}
        actions={<>
          <NavLink to="masters" opts={{ focus: "type:FINANCIAL_TEMPLATE" }} kind="chip">Master Data · FINANCIAL_TEMPLATE</NavLink>
          <NavLink to="spreading" kind="chip">Financial Spreading</NavLink>
        </>} />

      <Card title="Pending approval"
        sub="Each pending template's payload diff against the active version and the maker's rationale — open the changes before approving.">
        <PendingApprovals
          title="Financial templates"
          items={pending.data ?? []}
          loading={pending.loading}
          error={pending.error}
          rowKey={(r) => String(r.id)}
          maker={(r) => r.maker}
          describe={(r) => {
            const was = activeRecordFor(r);
            return {
              title: <><span className="ref">{r.recordKey}</span> v{r.version}</>,
              subtitle: `${was ? `supersedes v${was.version}` : "new template"}${r.jurisdiction ? ` · override ${r.jurisdiction}` : ""}`,
              submittedAt: (r as any).makerAt ?? (r as any).createdAt,
              rationale: (r as any).comment ?? undefined,
            };
          }}
          renderDiff={(r) => {
            const was = activeRecordFor(r);
            const flagged = validateTemplate(r.payload);
            return (
              <div className="stack gap-6">
                {was
                  ? <JsonDiff before={was.payload} after={r.payload} />
                  : (
                    <>
                      <p className="muted small mb-0">A new template — there is no active version to diff against. What it adds:</p>
                      <TemplateLinesReadout payload={r.payload} />
                    </>
                  )}
                {flagged.length === 0
                  ? <span><StatusChip tone="ok" label="NO ISSUES · CHECKED IN BROWSER" /></span>
                  : (
                    <Notice kind="warn" title={`${flagged.length} issue(s) flagged by the in-browser check`}>
                      <ul className="mb-0">{flagged.map((i, idx) => <li key={idx} className="small"><span className="ref">{i.key}</span> — {i.message}</li>)}</ul>
                    </Notice>
                  )}
              </div>
            );
          }}
          onApprove={(r, note) => approveMaster(r.id, actor, note)}
          onReject={(r, reason) => rejectMaster(r.id, actor, reason)}
          reload={reload}
          empty="No financial template is waiting for a checker."
        />
      </Card>

      <Card title="Active templates" sub={active.data ? `${active.data.length} active · most-specific selector wins` : undefined}>
        <DataTable id="formulabuilder-active" columns={activeCols} rows={active.data ?? []}
          rowKey={(r) => String(r.id)} loading={active.loading} error={active.error} initialPageSize={10}
          empty={<EmptyState title="No templates" sub="Author one below." />} />
      </Card>

      {/* The dry run is a preview of the template being authored: one line until it is wanted, open on its own when
          a deal is already active (its values then also show inline in the editor below). */}
      <Fold label="Show the dry run against a deal's spread" defaultOpen={!!dryRef}>
        <Card title="Dry run" sub="Evaluate this template against a real deal's period — a preview, never persisted."
          right={<DeterministicBadge label="DRY RUN · COMPUTED IN BROWSER · NOT PERSISTED" />}>
          <div className="form-grid">
            <Field label="Deal" hint="the active deal; its confirmed or draft spread values feed the preview">
              <EntityPicker items={dealItems} value={dryRef ?? null} onChange={(id) => setDryRef(id)}
                loading={dealsLoading && deals.length === 0} recentIds={recentDeals} placeholder="Select a deal"
                ariaLabel="Dry-run deal" />
            </Field>
            <Field label="Period">
              <Select value={String(periodIdx)} onChange={(v) => setPeriodIdx(Number(v))}
                placeholder={periods.length === 0 ? "— no spread —" : undefined} autoSingle={false}
                disabled={periods.length === 0}
                options={periods.map((p: any, i: number) => ({ code: String(i), label: p.label || `P${i + 1}` }))} />
            </Field>
          </div>
          {dealsError && <DegradedNotice source="Deal list" error={dealsError}>the picker cannot list deals</DegradedNotice>}
          {dryRef && (
            <div className="row small mb-8">
              {analysis.data && (analysis.data.spreadConfirmed
                ? <StatusChip tone="ok" label="SPREAD CONFIRMED" />
                : <StatusChip tone="warn" label="SPREAD NOT CONFIRMED" />)}
              <NavLink to="spreading" kind="chip">Financial Spreading for <span className="ref">{dryRef}</span> →</NavLink>
              <NavLink to="workspace" kind="chip">Deal Workspace</NavLink>
            </div>
          )}
          {!dryRef
            ? <EmptyState title="No deal selected" sub="Pick a deal to evaluate this template against its spread." />
            : analysis.loading && !analysis.data
              ? <LoadingState label="Loading the deal's spread" rows={2} />
              : analysis.error
                ? <ErrorState what="the deal's spread" error={analysis.error} status={analysis.errorStatus} onRetry={analysis.reload} />
                : periods.length === 0
                  ? (
                    <EmptyState title="This deal has no spread yet"
                      sub="Spread it first, or pick another deal."
                      action={<NavLink to="spreading" kind="button">Open Financial Spreading</NavLink>} />
                  )
                  : !current.ok
                    ? (
                      <p className="muted small">
                        The raw JSON does not parse, so there is no template to evaluate — a stale figure
                        is never shown here.
                      </p>
                    )
                    : period && (
                      <>
                        <p className="small mt-8">
                          {Object.keys(previewBase).length} chart value(s) resolved from{" "}
                          <span className="ref">{dryRef}</span> · <b>{period.label}</b>
                          {analysis.data?.financialTemplate
                            ? <span className="muted"> · the deal itself resolves <span className="ref">{analysis.data.financialTemplate}</span></span>
                            : null}
                        </p>
                        {manualCandidates.length > 0 && (
                          <>
                            <div className="cfgform-list-hint mt-8">
                              These extra input lines are not on this deal's spread — each resolves to 0
                              for the dry run unless you supply a value here (preview only; nothing is
                              written to the deal):
                            </div>
                            <div className="cfgform-inline-row">
                              {manualCandidates.map((k) => (
                                <span key={k} className="cfgform-inline-row">
                                  <span className="cfgform-inline-tag">{k}</span>
                                  <input className="cfgform-inline-num mono" type="number" value={manualInputs[k] ?? ""}
                                    aria-label={`Dry-run value for ${k}`} placeholder="0"
                                    onChange={(e) => setManualInputs((m) => ({ ...m, [k]: e.target.value }))} />
                                </span>
                              ))}
                            </div>
                          </>
                        )}
                        {dryRows.length > 0 && (
                          <div className="mt-12">
                            <DataTable id="formulabuilder-dryrun" minimal={dryRows.length <= 12} columns={dryCols}
                              rows={dryRows} rowKey={(r) => `${r.kind}-${r.key}`} />
                          </div>
                        )}
                        <div className="cfgform-mb-note">
                          Derived lines are evaluated in DEPENDENCY order (the order the spreading engine
                          uses), then ratios over the resulting values — so a ratio may reference a
                          derived line but never another ratio.
                        </div>
                      </>
                    )}
        </Card>
      </Fold>

      <Card id="fb-author" title="Author / edit a FINANCIAL_TEMPLATE"
        sub="A structured editor over the template payload; anything the form does not model is on the Advanced · raw JSON tab."
        right={isEdit
          ? <StatusChip tone="warn" label={`EDIT · SUPERSEDES v${activeMatch.version}`} />
          : <HumanBadge label="MAKER-CHECKER" />}>
        <div className="form-grid">
          <Field label="Record key" required error={keyError} hint="by convention the same string as the template key">
            <input className="mono" value={recordKey} spellCheck={false}
              onChange={(e) => setRecordKey(e.target.value)} />
          </Field>
          <Field label="Jurisdiction (optional override)" hint="blank = the default record for every jurisdiction">
            <Select value={jurisdiction} onChange={setJurisdiction} placeholder="(default)" autoSingle={false}
              options={withCurrent(jurisdictionOpts, jurisdiction, "not a configured jurisdiction")} />
          </Field>
        </div>

        <Tabs tabs={[{ key: "form", label: "Form" }, { key: "raw", label: ADVANCED_RAW_TAB }]} active={mode}
          onChange={(k) => { if (k !== mode) (k === "form" ? toForm() : toRaw()); }} />
        {mode === "raw" && (
          <p className="muted small mt-4">Hand-edit the full payload (the extraction map and any key the form does not model live here).</p>
        )}

        {mode === "form" ? (
          <>
            <div className="cfgform-mb-grid">
              <Field label="Template key" required error={templateKeyError}>
                <input className="mono" value={String(tmpl.templateKey ?? "")} spellCheck={false}
                  onChange={(e) => setField("templateKey", e.target.value)} />
              </Field>
              <Field label="Display name">
                <input value={String(tmpl.displayName ?? "")}
                  onChange={(e) => setField("displayName", e.target.value)} />
              </Field>
              <Field label="Selector · jurisdiction" hint="blank = any">
                <Select value={tmpl.selector?.jurisdiction ?? ""} onChange={(v) => setSelector("jurisdiction", v)}
                  placeholder="(any)" autoSingle={false}
                  options={withCurrent(jurisdictionOpts, tmpl.selector?.jurisdiction, "not a configured jurisdiction")} />
              </Field>
              <Field label="Selector · sector" hint="blank = any">
                <SelectorPick domain="SECTOR" value={tmpl.selector?.sector ?? ""} ariaLabel="Selector sector"
                  onChange={(v) => setSelector("sector", v)} />
              </Field>
              <Field label="Selector · segment" hint="blank = any">
                <SelectorPick domain="SEGMENT" value={tmpl.selector?.segment ?? ""} ariaLabel="Selector segment"
                  onChange={(v) => setSelector("segment", v)} />
              </Field>
            </div>

            <InputLinesEditor value={formInputLines} onChange={(v) => setField("extraInputLines", v)} />

            <FormulaLinesEditor
              title="EXTRA DERIVED LINES"
              hint="Computed spread cells. May reference the canonical chart, this template's extra input lines, and each other (in any declaration order — the engine evaluates dependency-first)."
              emptyHint="No extra derived lines."
              value={formDerivedLines}
              onChange={(v) => setField("extraDerivedLines", v)}
              groups={groups}
              issueFor={issueFor("extraDerivedLines")}
              previewFor={derivedPreview}
              previewLabel="dry-run value for the selected deal / period"
              addLabel="+ Derived line" />

            <FormulaLinesEditor
              title="EXTRA RATIOS"
              hint="Credit ratios computed over the period's values and rounded to 3 dp. The standard ratio set always wins, so a colliding key would be silently dropped — it is rejected instead."
              emptyHint="No extra ratios."
              value={formRatioLines}
              onChange={(v) => setField("extraRatios", v)}
              groups={groups}
              issueFor={issueFor("extraRatios")}
              previewFor={ratioPreview}
              previewLabel="dry-run value for the selected deal / period"
              addLabel="+ Ratio" />

            <Fold label="Show the formula grammar" className="mb-8">
              <div className="cfgform-mb-note">
                Grammar: <span className="mono">+ − * / ^</span>, parentheses, a leading sign, decimal
                literals, comparisons (<span className="mono">&gt; &gt;= &lt; &lt;= == !=</span>, each
                yielding 1 or 0) and{" "}
                <span className="mono">{FUNCTION_SIGNATURES.join(" · ")}</span>. Division by ~0 is 0
                (never an error), an unresolved reference is 0 — which is exactly why an unknown
                identifier is rejected at authoring time. There are no cell/range references, no
                lookups and no error values: this is a governed formula language, not a spreadsheet.
              </div>
            </Fold>
          </>
        ) : (
          <div data-raw-json-editor="financial-template">
            <Field label="Template payload (JSON)" error={rawError || undefined}>
              <textarea rows={22} value={rawText} spellCheck={false} className="mono small"
                onChange={(e) => {
                  setRawText(e.target.value);
                  try { JSON.parse(e.target.value); setRawError(""); }
                  catch (err: any) { setRawError("Invalid JSON: " + err.message); }
                }} />
            </Field>
          </div>
        )}

        <Panel title="Validation"
          right={!current.ok ? undefined : issues.length === 0
            ? <StatusChip tone="ok" label="NO ISSUES · CHECKED IN BROWSER" />
            : <StatusChip tone="warn" label={`${issues.length} ISSUE${issues.length === 1 ? "" : "S"} · CHECKED IN BROWSER`} />}>
          <p className="muted small">
            A mirror of config-service's authoring gate, run as you type. config-service validates
            authoritatively at submit — it is the server's verdict that governs, so a flagged issue
            asks for confirmation but never blocks.
          </p>
          {!current.ok
            ? <p className="muted small mb-0">The raw JSON does not parse — nothing can be validated.</p>
            : issues.length === 0
              ? (
                <p className="small mb-0">
                  Every formula parses, every reference resolves inside the legal namespace, no key
                  collides with the canonical chart or the standard ratio set, and the derived lines
                  are acyclic.
                </p>
              )
              : (
                <DataTable id="formulabuilder-issues" minimal={issues.length <= 12} columns={issueCols}
                  rows={issues} rowKey={(i) => `${i.where}-${i.key}-${i.message}`} />
              )}
        </Panel>

        {isEdit && current.ok && (
          <Fold label="Show the diff vs the active version">
            <p className="muted small mb-0">What this submission changes on approval.</p>
            <JsonDiff before={activeMatch.payload} after={current.value} />
          </Fold>
        )}

        <RationaleBox value={rationale} onChange={setRationale} show={attempted} required={isEdit}
          label={isEdit ? "Change rationale (required to supersede)" : "Rationale (optional for a new template)"} />

        <div className="btnrow mt-8">
          <Button busy={busy} onClick={submit}>
            Submit for approval{issues.length > 0 ? ` (${issues.length} issue${issues.length === 1 ? "" : "s"})` : ""}
          </Button>
          <Button kind="subtle" onClick={resetStarter}>Reset to starter</Button>
        </div>
      </Card>
    </div>
  );
}
