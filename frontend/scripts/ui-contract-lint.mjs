#!/usr/bin/env node
/**
 * ui-contract-lint — static checks for docs/UI-CONTRACT.md §15 (foundation-owned).
 *
 *   node scripts/ui-contract-lint.mjs                      report over every file in src/ (exit 0)
 *   node scripts/ui-contract-lint.mjs --strict <files…>    fail (exit 1) on any violation in <files>
 *   node scripts/ui-contract-lint.mjs --inline-styles      per-file inline-style counts vs the baseline
 *   node scripts/ui-contract-lint.mjs --inline-styles --write-baseline   (foundation only) rewrite it
 *   add --json for machine-readable output, --rule=<id>[,<id>] to narrow the report.
 *
 * Files may be given relative to the cwd or to frontend/ (e.g. src/pages/Deals.tsx).
 *
 * Exceptions are written ON the line, or on the line above, as
 *     // ui-contract: allow <rule> — <reason>
 *     {/* ui-contract: allow <rule> — <reason> *\/}
 * <rule> is the rule id, the id without its "no-" prefix, or a listed alias (optional-read →
 * no-swallowed-read). A reason is mandatory: an allow comment without one is itself a violation.
 * The colon form `// ui-contract-allow <rule>: <reason>` (as §8A writes it for no-raw-json) is
 * equivalent. Only a real comment is an allow: the same text inside a string or JSX text is not.
 *
 * In --strict mode an owned file also fails when its inline-style count rises above
 * scripts/inline-style-baseline.json (critic correction 30).
 *
 * The checks run on the TypeScript compiler's syntax tree (ts.createSourceFile per file: no Program,
 * no type checker, so the whole tree lints in a few seconds). A rule about JSX matches JSX elements,
 * attributes, call expressions, literals and property assignments — never text — so a `<table>` in a
 * comment, a string or a print page's HTML template is not a raw table. The few rules that are
 * genuinely textual (a colour inside a style value, the canned-payload phrases, the request-body
 * context of a JSON.stringify call, the prose-name test of a <pre> child) run their pattern over the
 * text of the AST node they concern, with comments blanked. `npm run lint:selftest`
 * (scripts/ui-contract-lint.selftest.mjs over scripts/lint-fixtures/) pins every rule both ways;
 * docs/UI-LINT-EQUIVALENCE.md records how this port compares with the earlier regex version.
 *
 * UI_CONTRACT_LINT_IGNORE_ALLOWS=1 reports every finding even where an allow comment covers it (the
 * allow-needs-reason check still runs): it only ever reports MORE, and exists for that comparison.
 */
import fs from "fs";
import path from "path";
import { createRequire } from "module";
import { fileURLToPath, pathToFileURL } from "url";

// typescript is CommonJS: require() it directly (an ESM import would first run node's CJS export lexer
// over the whole compiler, a third of a second for nothing).
const ts = createRequire(import.meta.url)("typescript");

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.resolve(HERE, "..");
const SRC = path.join(FRONTEND, "src");
const BASELINE = path.join(HERE, "inline-style-baseline.json");
const IGNORE_ALLOWS = !!process.env.UI_CONTRACT_LINT_IGNORE_ALLOWS;

/* ------------------------------------------------------------------ rules */

export const RULES = {
  "no-native-dialog": "window.prompt / confirm / alert — use useConfirm() (Cancel sends no request)",
  "no-ai-tint": "Badge kind=\"ai\" (literal or inside a kind={…} expression) / var(--ai) on a non-AI thing — AI purple only through ProvenanceBadge",
  "ai-badge-needs-reason": "an AI mark (<AiBadge>, lane=\"ai\", advisoryLane=\"ai\", a conditional AI lane, modelDrafted={true}) needs `allow ai-badge — <reason>`; pass the object's own flag as modelDrafted={flag}",
  "govflow-lane": "<GovFlow> must pass lane=\"ai|det|human|source\" or modelDrafted (\"deterministic\" is deprecated)",
  "govsplit-lane": "<GovSplit> must pass modelDrafted or advisoryLane",
  "no-badge-err": "Badge kind=\"err\" has no style — use StatusChip / kind=\"bad\"",
  "no-inline-colour": "colour in an inline style (hex / rgb / hsl / var(--…)), incl. a style object passed by name or spread — use tokens and classes",
  "no-undefined-class": "undefined or page-local class (§10.3)",
  "no-raw-select": "raw <select> — use Select / CodeSelect",
  "no-native-date": "native date input — use DatePicker",
  "no-raw-file-input": "raw file input — use MultiFileInput",
  "no-raw-table": "raw <table> — use DataTable / DataTable minimal (raw only for a matrix / tree inside TableScroll)",
  "no-html-injection": "dangerouslySetInnerHTML / srcDoc outside DocumentFrame",
  "no-swallowed-read": "swallowed read .catch(() => null|[]|{}) — use AsyncState, or DegradedNotice with `allow optional-read`",
  "no-fabricated-actor": "literal actor string — every write passes ctx.actor",
  "no-canned-payload": "canned payload text / attestation / prefilled amount (§7.3)",
  "no-filter-in-ref": "filter passed as the deal ref — use nav(view, undefined, { filter })",
  "no-local-toast": "page-mounted <Toast> — use ctx.notify",
  "no-local-ref-state": "local state seeded from ctx.ref — use useDeal() / RequireDeal / ctx.setDeal",
  "one-page-header": "a routed screen renders exactly one <PageHeader>",
  "no-gov-banner": "gov-banner outside PageHeader",
  "button-kinds": "Button kind must be default, ghost, subtle or danger (also every string inside kind={…})",
  "header-actions": "at most two default-kind Buttons in the PageHeader actions slot (§1.6)",
  "allow-needs-reason": "an allow comment must state its reason after a dash",
  "inline-style-count": "inline-style count rose above scripts/inline-style-baseline.json",
  "no-raw-json": "JSON.stringify / a <pre> dump in a read view (§8A) — render with ValueView / plainText / formatScalar; JSON text only in a raw-JSON editor tab or a labelled download",
  "journey-place": "every registry key (screens.ts S()) has exactly one JOURNEY place in case-stages.ts and vice versa; every stage tab's place is its stage and a key is a tab of at most one stage (an embed is never a second home); every stage-placed key is a tab of its stage or case-wide; the landing is a stage tab; no retired hub is a registry key (§12.1, §17)",
  "workbench-place": "every nav screen (screens.ts S()) but Credit Intel is a tab of exactly one workbench in workbenches.ts (a stage's embed never counts as a home); every tab is a nav registry key; no workbench is empty; a stage's tabs are exactly its workbenches' tabs plus its embeds, each embed's home workbench existing elsewhere; a split-pane workbench's two sides name only its own tabs, each on one side (docs/WORKBENCH-IA-PLAN.md §3, §4, §5, W4)",
  "nba-no-write": "the case navigator never writes (§7.2a, §17 d): no useAction( / useConfirm( / <GateButton / a POST|PUT|PATCH|DELETE literal / the acting identity passed as a call argument in the case files",
};
/**
 * WARNINGS — reported, never counted in the violation total and never failing --strict. A nudge toward a
 * contract rule whose detection is too loose to fail a build on.
 */
export const WARN_RULES = {
  "gate-consequence": "a GateButton on a credit-consequential action states no consequence= / nextOwner= (§7.2a) — a ui.tsx default may cover its dialog today; state it at the call site",
};
const ALIASES = { "optional-read": "no-swallowed-read", "ai-badge": "ai-badge-needs-reason", "inline-color": "no-inline-colour" };
const canonRule = (r) => (RULES[r] || WARN_RULES[r] ? r : RULES[`no-${r}`] ? `no-${r}` : ALIASES[r] ?? r);

/** Textual: a colour inside a style value's string / template text (or an rgb()/hsl() call). */
const COLOUR = /#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|var\(--/;
const COLOUR_CALL = /^(rgba?|hsla?)$/;

const ACTORS = [
  "demo.user", "rm.user", "analyst.user", "credit.officer", "credit.committee", "compliance.officer",
  "credit.ops", "treasury.ops", "loan.ops", "loan.checker", "cad.maker", "lie.engineer", "portfolio.manager",
  "cro", "policy.officer", "model.risk.officer", "cad.officer", "config.admin", "config.checker", "risk.analyst",
];
const DOTTED_ACTORS = new Set(ACTORS.filter((a) => a.includes(".")));

const BANNED_CLASSES = new Map([
  ["table", "use DataTable (or TableScroll for an allowed raw table)"],
  ["tbl", "use DataTable minimal"],
  ["grid2", "use grid cols-2"],
  ["clickable", "use DataTable onRowClick"],
  ["doc-preview", "use DocumentFrame"],
  ["helix-doc-preview", "use DocumentFrame"],
  ["statgrid", "use <StatGrid>"],
  ["gov-banner", "use PageHeader (the dark banner header is retired: no slogans at the top of a screen)"],
  ["gate", "use <Notice kind=\"gate\">"],
  ...["ipnote-note", "scf-note", "asr-note", "ih-note", "srm-note", "escrow-note", "noting-note",
      "mon-artifact-note", "perf-gate", "exec-gate"].map((c) => [c, "use <Notice>"]),
]);

const CANNED = [
  "DMS-1", "DMS-PERF", "all set", "approved via UI", "via UI", "ui authorise", "released from UI",
  "acknowledged from UI", "closed from UI", "confirmed from UI",
];
/** Textual over one literal's text: the canned phrase as a whole word run. */
const CANNED_RE = CANNED.map((c) => [c, new RegExp(`\\b${c.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`)]);
const CANNED_KEYS = new Set(["note", "reason", "comment", "rationale", "docRef", "evidenceRef", "evidence", "narrative", "purpose", "justification"]);
const CANNED_VALUES = new Set(["ok", "manual", "extension", "rejected", "drawdown", "approved", "done"]);
const ATTEST_KEYS = new Set(["processingFeeAmortised", "lienMarked", "cashMarginCaptured"]);

/** The files the Next action / case state live in: they never write (§7.3). */
const NBA_FILES = /^src\/(case-frame\.tsx|case-next-action\.tsx|case-state\.ts|case-rules\.ts|pages\/hub-[\w-]+\.tsx|pages\/DecisionBrief\.tsx)$/;
const NO_ACTOR_CHECK = /src\/(pages\/Login\.tsx|app-context\.tsx)$/;

/* ------------------------------------------------------------------ syntax-tree helpers */

const K = ts.SyntaxKind;
export function parse(text, fileName, isTsx) {
  return ts.createSourceFile(fileName, text, ts.ScriptTarget.Latest, true, isTsx ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
}
/** Every node in the tree (expressions, declarations, JSX) in source order, tokens excluded. */
function allNodes(sf) {
  const out = [];
  const visit = (n) => { out.push(n); ts.forEachChild(n, visit); };
  ts.forEachChild(sf, visit);
  return out;
}
const OPAQUE = new Set([K.StringLiteral, K.NoSubstitutionTemplateLiteral, K.TemplateHead, K.TemplateMiddle, K.TemplateTail,
  K.RegularExpressionLiteral, K.JsxText]);
/**
 * Every comment as {pos, end}, and the source with each comment's characters replaced by spaces (newlines
 * kept, so positions and line numbers are unchanged). The parser says where the literal tokens are —
 * strings, template parts, regular expressions and JSX text (`// x` between JSX tags is text on screen);
 * outside them a `//` or `/*` can only start a comment, so one linear scan of the gaps finds them all.
 */
function comments(sf, nodes) {
  const text = sf.text;
  const opaque = [];
  // JSX text has no trivia (its pos IS its start); every other literal token starts after its leading trivia.
  for (const n of nodes) if (OPAQUE.has(n.kind)) opaque.push([n.kind === K.JsxText ? n.pos : n.getStart(sf), n.end]);
  opaque.sort((x, y) => x[0] - y[0]);
  const ranges = [];
  let i = 0, o = 0;
  const n = text.length;
  while (i < n) {
    while (o < opaque.length && opaque[o][1] <= i) o++;
    if (o < opaque.length && opaque[o][0] <= i) { i = opaque[o][1]; continue; }
    const c = text.charCodeAt(i);
    if (c === 47 /* / */) {
      const d = text.charCodeAt(i + 1);
      if (d === 47) { const e = text.indexOf("\n", i); const end = e < 0 ? n : e; ranges.push({ pos: i, end }); i = end; continue; }
      if (d === 42) { const e = text.indexOf("*/", i + 2); const end = e < 0 ? n : e + 2; ranges.push({ pos: i, end }); i = end; continue; }
    }
    i++;
  }
  let code = text;
  if (ranges.length) {
    const parts = [];
    let at = 0;
    for (const r of ranges) { parts.push(text.slice(at, r.pos), text.slice(r.pos, r.end).replace(/[^\n]/g, " ")); at = r.end; }
    parts.push(text.slice(at));
    code = parts.join("");
  }
  return { ranges, code };
}
const isOpening = (n) => n.kind === K.JsxOpeningElement || n.kind === K.JsxSelfClosingElement;
const isStringLike = (n) => n.kind === K.StringLiteral || n.kind === K.NoSubstitutionTemplateLiteral;
function attrName(a) { return a.name.kind === K.Identifier ? a.name.text : a.name.getText(); }
/** The JSX attributes of an opening / self-closing element by name (spread attributes are not names). */
function attrsOf(el) { return el.attributes.properties.filter((p) => p.kind === K.JsxAttribute); }
function getAttr(el, name) { return attrsOf(el).find((a) => attrName(a) === name) ?? null; }
/**
 * A JSX attribute's value → {kind: "str", value, at} for name="x" / name={"x"} / name={`x`},
 * {kind: "expr", node, at} for name={…}, {kind: "bool", at} for a bare name (shorthand true).
 * `at` is the attribute's own start, so a violation is reported on the attribute's line, where a
 * multi-line tag's allow comment sits.
 */
function attrValue(el, name, sf) {
  const a = getAttr(el, name);
  if (!a) return null;
  const at = a.getStart(sf);
  const init = a.initializer;
  if (!init) return { kind: "bool", at };
  if (init.kind === K.StringLiteral) return { kind: "str", value: init.text, at };
  if (init.kind === K.JsxExpression) {
    const e = init.expression;
    if (!e) return null;
    if (isStringLike(e)) return { kind: "str", value: e.text, at };
    return { kind: "expr", node: e, at };
  }
  return null;
}
const EQUALITY = new Set([K.EqualsEqualsEqualsToken, K.ExclamationEqualsEqualsToken, K.EqualsEqualsToken, K.ExclamationEqualsToken]);
/**
 * The string literals an expression can RESOLVE to (`c ? "primary" : "ghost"` → ["primary", "ghost"]).
 * A literal that is a comparison operand (`x.status === "NOTED" ? …`) is not a result, so it is skipped.
 */
function stringsIn(expr) {
  const out = [];
  const visit = (n) => {
    if (isStringLike(n)) {
      const p = n.parent;
      if (!(p && p.kind === K.BinaryExpression && EQUALITY.has(p.operatorToken.kind))) out.push(n.text);
      return;
    }
    ts.forEachChild(n, visit);
  };
  visit(expr);
  return out;
}
/**
 * Every value an expression can RESOLVE to when each branch is a string literal (`c ? "ghost" : "subtle"` →
 * ["ghost", "subtle"]), else null (a branch that is undefined, null, an identifier, a call, `a || "x"`, …).
 */
function resultLiterals(expr) {
  const e = unwrap(expr);
  if (!e) return null;
  if (isStringLike(e)) return [e.text];
  if (e.kind === K.ConditionalExpression) {
    const a = resultLiterals(e.whenTrue), b = resultLiterals(e.whenFalse);
    return a && b ? [...a, ...b] : null;
  }
  return null;
}
const unwrap = (e) => {
  while (e && (e.kind === K.ParenthesizedExpression || e.kind === K.AsExpression || e.kind === K.SatisfiesExpression
    || e.kind === K.TypeAssertionExpression || e.kind === K.NonNullExpression)) e = e.expression;
  return e;
};
/** The name a property assignment / shorthand / signature declares, if it is a plain one. */
function propName(p) {
  const n = p.name;
  if (!n) return null;
  if (n.kind === K.Identifier || n.kind === K.StringLiteral || n.kind === K.NumericLiteral) return n.text;
  return null;
}
/** The callee's dotted text (`api.decision.route`), comments and whitespace removed. */
const calleeText = (call, code) => code.slice(call.expression.getStart(), call.expression.end).replace(/\s+/g, "");

/* ------------------------------------------------------------------ routed files (one-page-header) */

/**
 * The page files App.tsx routes: a default import `import X from "./pages/Y"` or a lazy page
 * `const X = lazy(() => import("./pages/Y"))` / `React.lazy(…)` (App.tsx, plan wave W0), rendered as a
 * JSX element inside the ROUTES map, plus DealWorkspace wherever App.tsx renders it — and, when App.tsx builds
 * its lazy pages from screen-loaders.ts's SCREEN_LOADERS (ENG-09), every page that table loads.
 */
export function routedFrom(appText, loadersText = null) {
  const sf = parse(appText, "App.tsx", true);
  const imports = new Map();
  const nodes = allNodes(sf);
  const PAGE = /^\.\/pages\/(\w+)$/;
  for (const n of nodes) {
    if (n.kind === K.ImportDeclaration && n.importClause?.name && isStringLike(n.moduleSpecifier)) {
      const m = PAGE.exec(n.moduleSpecifier.text);
      if (m) imports.set(n.importClause.name.text, `src/pages/${m[1]}.tsx`);
    }
    if (n.kind === K.VariableDeclaration && n.name.kind === K.Identifier && n.initializer?.kind === K.CallExpression) {
      const call = n.initializer;
      const callee = call.expression.getText(sf);
      const fn = call.arguments[0];
      if ((callee === "lazy" || callee === "React.lazy") && fn && fn.kind === K.ArrowFunction) {
        const body = unwrap(fn.body);
        if (body?.kind === K.CallExpression && body.expression.kind === K.ImportKeyword && isStringLike(body.arguments[0])) {
          const m = PAGE.exec(body.arguments[0].text);
          if (m) imports.set(n.name.text, `src/pages/${m[1]}.tsx`);
        }
      }
    }
  }
  const out = new Set();
  const tagsUnder = (root, fn) => { const v = (n) => { if (isOpening(n)) fn(n.tagName.getText(sf)); ts.forEachChild(n, v); }; v(root); };
  for (const n of nodes) {
    if (n.kind === K.VariableDeclaration && n.name.kind === K.Identifier && n.name.text === "ROUTES" && n.initializer) {
      tagsUnder(n.initializer, (t) => { if (imports.has(t)) out.add(imports.get(t)); });
    }
  }
  tagsUnder(sf, (t) => { if (t === "DealWorkspace" && imports.has(t)) out.add(imports.get(t)); });
  const usesLoaders = nodes.some((n) => n.kind === K.Identifier && n.text === "SCREEN_LOADERS");
  if (usesLoaders && loadersText != null) for (const f of loadedPagesFrom(loadersText)) out.add(f);
  out.delete("src/pages/Portal.tsx"); // the external portal renders its own shell, not a PageHeader
  return out;
}

/** The page files screen-loaders.ts's SCREEN_LOADERS loads: each `key: () => import("./pages/Y")`. */
export function loadedPagesFrom(loadersText) {
  const sf = parse(loadersText, "screen-loaders.ts", false);
  const PAGE = /^\.\/pages\/(\w+)$/;
  const out = new Set();
  for (const n of allNodes(sf)) {
    if (n.kind !== K.VariableDeclaration || n.name.kind !== K.Identifier || n.name.text !== "SCREEN_LOADERS") continue;
    const obj = unwrap(n.initializer);
    if (!obj || obj.kind !== K.ObjectLiteralExpression) continue;
    for (const prop of obj.properties) {
      const fn = prop.kind === K.PropertyAssignment ? unwrap(prop.initializer) : null;
      if (!fn || fn.kind !== K.ArrowFunction) continue;
      const body = unwrap(fn.body);
      if (body?.kind === K.CallExpression && body.expression.kind === K.ImportKeyword && isStringLike(body.arguments[0])) {
        const m = PAGE.exec(body.arguments[0].text);
        if (m) out.add(`src/pages/${m[1]}.tsx`);
      }
    }
  }
  return out;
}

/* ------------------------------------------------------------------ case navigator (journey-place, workbench-place) */

/**
 * The registry of screens.ts: every `S("key", "label", "group", SCOPE_GROUP, "context", …)` call, with
 * nav false when its options carry `nav: false`.
 */
export function registryFrom(screensText) {
  const sf = parse(screensText, "screens.ts", false);
  const out = [];
  for (const n of allNodes(sf)) {
    if (n.kind !== K.CallExpression || n.expression.kind !== K.Identifier || n.expression.text !== "S") continue;
    const a = n.arguments;
    if (a.length < 6 || !isStringLike(a[0]) || !isStringLike(a[1]) || !isStringLike(a[2]) || a[3].kind !== K.Identifier || !isStringLike(a[4])) continue;
    let nav = true;
    const v = (x) => {
      if (x.kind === K.PropertyAssignment && propName(x) === "nav" && x.initializer.kind === K.FalseKeyword) nav = false;
      ts.forEachChild(x, v);
    };
    for (const arg of a.slice(5)) v(arg);
    out.push({ key: a[0].text, group: a[2].text, nav });
  }
  return out;
}

/**
 * journey-place: the registry keys of screens.ts against case-stages.ts (loaded directly: it has no
 * imports, so node strips its types). Returns the problems as sentences, reported on case-stages.ts
 * (or screens.ts when only it is linted).
 */
export function journeyProblemsFrom(reg, S) {
  const out = [];
  const keys = new Set(reg.map((r) => r.key));
  const seen = new Set();
  for (const r of reg) {
    if (seen.has(r.key)) out.push(`registry key ${r.key} is declared twice`);
    seen.add(r.key);
    if (!S.JOURNEY[r.key]) out.push(`registry key ${r.key} has no JOURNEY place`);
  }
  for (const k of Object.keys(S.JOURNEY)) if (!keys.has(k)) out.push(`JOURNEY names ${k}, which is not a registry key`);
  // The stage hubs are retired (docs/WORKBENCH-IA-PLAN.md, owner decision): a hub key only ever redirects.
  for (const k of Object.keys(S.RETIRED_HUBS ?? {})) {
    if (keys.has(k)) out.push(`retired stage hub ${k} is still a registry key (it must only redirect to its stage's landing)`);
    if (k in S.JOURNEY) out.push(`retired stage hub ${k} still has a JOURNEY place`);
  }
  const stagesOf = new Map();   // key → the stages that show it as a tab (an embed included)
  for (const st of S.STAGES) {
    const landing = st.tabs.find((t) => t.key === st.landing);
    if (!landing) out.push(`stage ${st.key} lands on ${st.landing}, which is not one of its tabs`);
    else if (landing.appliesTo) out.push(`stage ${st.key} lands on ${st.landing}, a conditional tab (${landing.appliesTo})`);
    const inStage = new Set();
    for (const t of st.tabs) {
      if (inStage.has(t.key)) out.push(`stage ${st.key} shows ${t.key} twice`);
      inStage.add(t.key);
      stagesOf.set(t.key, [...(stagesOf.get(t.key) ?? []), st.key]);
      if (!keys.has(t.key)) out.push(`stage ${st.key} tab ${t.key} is not a registry key`);
      else if (S.JOURNEY[t.key] !== st.key) out.push(`stage ${st.key} tab ${t.key} has place ${S.JOURNEY[t.key]}`);
      if (t.embed && !t.label) out.push(`stage ${st.key} embed ${t.key} names no label`);
      if (!t.embed && t.label) out.push(`stage ${st.key} tab ${t.key} carries a label but is not an embed (a workbench tab's label is the workbench's)`);
      if (t.embed && S.CASE_WIDE.has(t.key)) out.push(`stage ${st.key} embeds ${t.key}, a case-wide key (case-wide keys are band links, never embeds)`);
    }
  }
  // An embed is never a second home: a key is a tab of at most ONE stage.
  for (const [k, sts] of stagesOf) if (sts.length > 1) out.push(`${k} is a tab of ${sts.length} stages (${sts.join(", ")})`);
  // Every stage-mapped key is a tab of its own stage or case-wide (no key is framed without a way to reach it).
  for (const k of Object.keys(S.JOURNEY)) {
    const p = S.JOURNEY[k];
    if (!S.isStageKey(p) || S.CASE_WIDE.has(k)) continue;
    if (!S.stageDef(p).tabs.some((t) => t.key === k)) out.push(`${k} is placed in ${p} but is neither one of its tabs nor case-wide`);
  }
  for (const k of S.CASE_WIDE) {
    if (!keys.has(k)) out.push(`case-wide key ${k} is not a registry key`);
    else if (!S.isStageKey(S.JOURNEY[k])) out.push(`case-wide key ${k} has place ${S.JOURNEY[k]}, not a stage (it would never be framed)`);
  }
  return out;
}

/**
 * workbench-place: the registry keys of screens.ts against workbenches.ts and case-stages.ts (loaded
 * directly: neither has imports). Every nav screen except the keys workbenches.ts names
 * OUTSIDE_WORKBENCHES (Credit Intel; the shell routes are not nav) is a tab of exactly one workbench; every
 * tab is a nav registry key and never a retired hub; every workbench has a tab, a unique `wb-` key and a
 * declared tier. The EMBED notion: a stage's embed never counts as a home; every embed names a key whose
 * home workbench exists (and is not one of the stage's own); a stage's tabs are exactly its workbenches'
 * tabs plus its embeds.
 */
export function workbenchProblemsFrom(regList, W, S) {
  const out = [];
  const reg = new Map(regList.map((r) => [r.key, r]));
  const homes = new Map();
  const seenWb = new Set();
  for (const w of W.WORKBENCHES) {
    if (seenWb.has(w.key)) out.push(`workbench ${w.key} is declared twice`);
    seenWb.add(w.key);
    if (!String(w.key).startsWith(W.WORKBENCH_PREFIX)) out.push(`workbench ${w.key} does not start with "${W.WORKBENCH_PREFIX}"`);
    if (reg.has(w.key)) out.push(`workbench ${w.key} collides with a registry key`);
    if (!W.WORKBENCH_TIERS.includes(w.tier)) out.push(`workbench ${w.key} has tier "${w.tier}", not one of WORKBENCH_TIERS`);
    if (!w.tabs.length) out.push(`workbench ${w.key} has no tab`);
    for (const t of w.tabs) {
      const r = reg.get(t.key);
      if (!r) out.push(`workbench ${w.key} tab ${t.key} is not a registry key`);
      else if (!r.nav) out.push(`workbench ${w.key} tab ${t.key} is not a nav screen`);
      else if (S.isHubKey(t.key)) out.push(`workbench ${w.key} tab ${t.key} is a retired stage hub`);
      homes.set(t.key, [...(homes.get(t.key) ?? []), w.key]);
    }
    // a split-pane workbench (wave W4): each side non-empty, only its own tabs, no tab on both sides
    if (w.split) {
      const own = new Set(w.tabs.map((t) => t.key));
      const left = Array.isArray(w.split.left) ? w.split.left : [];
      const right = Array.isArray(w.split.right) ? w.split.right : [];
      if (!left.length || !right.length) out.push(`workbench ${w.key} split needs a non-empty left and right`);
      for (const k of [...left, ...right]) if (!own.has(k)) out.push(`workbench ${w.key} split names ${k}, which is not one of its tabs`);
      for (const k of left) if (right.includes(k)) out.push(`workbench ${w.key} split puts ${k} on both sides`);
    }
  }
  // Homes come from workbenches.ts alone: a stage's embed (case-stages.ts) is never a second home.
  for (const r of reg.values()) {
    if (!r.nav || W.OUTSIDE_WORKBENCHES.has(r.key)) continue;
    const h = homes.get(r.key) ?? [];
    if (h.length !== 1) out.push(`nav screen ${r.key} is a tab of ${h.length} workbenches${h.length ? ` (${h.join(", ")})` : ""}`);
  }
  // Stages are made of workbenches: a stage's tabs are exactly its workbenches' tabs (in the workbench's order)
  // plus its embeds, at the end of their group; every embed names a key whose home workbench exists and is not one
  // of the stage's own; every "Deal Stages" workbench is a group of exactly one stage.
  const stageOfWb = new Map();
  for (const st of S.STAGES) {
    const own = new Set((st.groups ?? []).map((g) => g.workbench));
    for (const g of st.groups ?? []) {
      stageOfWb.set(g.workbench, [...(stageOfWb.get(g.workbench) ?? []), st.key]);
      const wb = W.WORKBENCHES.find((w) => w.key === g.workbench);
      if (!wb) { out.push(`stage ${st.key} names workbench ${g.workbench}, which is not in workbenches.ts`); continue; }
      if (wb.tier !== "Deal Stages") out.push(`stage ${st.key} is made of ${wb.key}, a "${wb.tier}" workbench (stages are made of Deal Stages workbenches)`);
      const tabs = g.tabs.filter((t) => !t.embed).map((t) => t.key);
      const want = wb.tabs.map((t) => t.key);
      if (tabs.join(",") !== want.join(",")) out.push(`stage ${st.key} group ${wb.key} shows ${tabs.join(", ") || "nothing"}, not the workbench's tabs ${want.join(", ")}`);
      const firstEmbed = g.tabs.findIndex((t) => t.embed);
      if (firstEmbed >= 0 && g.tabs.slice(firstEmbed).some((t) => !t.embed)) out.push(`stage ${st.key} group ${wb.key}: an embed sits before a workbench tab (embeds close their group)`);
      for (const t of g.tabs.filter((x) => x.embed)) {
        const h = homes.get(t.key) ?? [];
        if (h.length !== 1) out.push(`stage ${st.key} embed ${t.key} has ${h.length} home workbenches (an embed names a key whose home workbench exists)`);
        else if (own.has(h[0])) out.push(`stage ${st.key} embed ${t.key} is at home in ${h[0]}, one of the stage's own workbenches (an embed comes from elsewhere)`);
      }
    }
    const flat = (st.groups ?? []).flatMap((g) => g.tabs.map((t) => t.key));
    if (flat.join(",") !== st.tabs.map((t) => t.key).join(",")) out.push(`stage ${st.key}: its tabs are not its groups' tabs in order`);
  }
  for (const w of W.WORKBENCHES) {
    if (w.tier !== "Deal Stages") continue;
    const sts = stageOfWb.get(w.key) ?? [];
    if (sts.length !== 1) out.push(`Deal Stages workbench ${w.key} is a group of ${sts.length} stages${sts.length ? ` (${sts.join(", ")})` : ""}`);
  }
  for (const k of S.CASE_WIDE) if ((homes.get(k) ?? []).length !== 1) out.push(`case-wide key ${k} has no single home workbench`);
  return out;
}

async function loadTs(file) {
  process.removeAllListeners("warning");
  return import(pathToFileURL(path.join(SRC, file)).href);
}
async function journeyProblems() {
  try {
    return journeyProblemsFrom(registryFrom(fs.readFileSync(path.join(SRC, "screens.ts"), "utf8")), await loadTs("case-stages.ts"));
  } catch (e) {
    return [`case-stages.ts could not be loaded (${String(e?.message ?? e).slice(0, 160)})`];
  }
}
async function workbenchProblems() {
  try {
    const reg = registryFrom(fs.readFileSync(path.join(SRC, "screens.ts"), "utf8"));
    return workbenchProblemsFrom(reg, await loadTs("workbenches.ts"), await loadTs("case-stages.ts"));
  } catch (e) {
    return [`workbenches.ts could not be loaded (${String(e?.message ?? e).slice(0, 160)})`];
  }
}

/* ------------------------------------------------------------------ allow comments */

const ALLOW_DASH = /ui-contract:\s*allow\s+([\w-]+(?:\s*,\s*[\w-]+)*)\s*(?:(—|--|-|–)\s*(.*?))?\s*(\*\/\}?|$)/g;
const ALLOW_COLON = /ui-contract-allow\s+([\w-]+)\s*(?::\s*(.*?))?\s*(\*\/\}?|$)/g;
/**
 * The allow comments of a file: line → Set(rules), each applying to its own line and the line after it,
 * plus an allow-needs-reason finding for every allow with no reason. Read from real comments only, one
 * comment line at a time.
 */
function readAllows(sf, comments, found) {
  const allows = new Map();
  const grant = (line, r) => { for (const L of [line, line + 1]) { if (!allows.has(L)) allows.set(L, new Set()); allows.get(L).add(r); } };
  for (const c of comments) {
    const text = sf.text.slice(c.pos, c.end);
    let off = 0;
    for (const ln of text.split("\n")) {
      const line = sf.getLineAndCharacterOfPosition(c.pos + off).line + 1;
      off += ln.length + 1;
      for (const m of ln.matchAll(ALLOW_DASH)) {
        const reason = (m[3] || "").replace(/\*\/\}?\s*$/, "").trim();
        if (!reason) found.push({ line, rule: "allow-needs-reason", msg: RULES["allow-needs-reason"] });
        for (const r of m[1].split(",").map((x) => canonRule(x.trim()))) grant(line, r);
      }
      // The colon form, as the §8A contract writes it: `// ui-contract-allow no-raw-json: <reason>`.
      for (const m of ln.matchAll(ALLOW_COLON)) {
        const reason = (m[2] || "").replace(/\*\/\}?\s*$/, "").trim();
        if (!reason) found.push({ line, rule: "allow-needs-reason", msg: RULES["allow-needs-reason"] });
        grant(line, canonRule(m[1].trim()));
      }
    }
  }
  return allows;
}

/* ------------------------------------------------------------------ no-raw-json context (textual by design) */

/**
 * A JSON.stringify( call is not a read view when its line, or the line above, is plainly a request body /
 * header, browser storage, a Blob / download, a hook dependency or a cache key (an identifier ending in
 * Key, or inside a [deps] array), a deep clone JSON.parse(JSON.stringify(…)), a deep-equality comparison,
 * or a raw-JSON editor's own state (a set*Raw*( setter / a [raw…, setRaw…] = useState initialiser). This
 * is a statement about the surrounding source LINE, so it stays a pattern list over the comment-blanked
 * lines around the call node.
 */
const JSON_OK = [
  /\bbody\s*[:=]/, /\bheaders\s*[:=]/, /\bsetRequestHeader\b/, /\bfetch\s*\(/, /\bcall\s*[<(]/, /["'`]Content-Type["'`]/i, /\.send\s*\(/, /\bpostMessage\s*\(/,
  /\b(localStorage|sessionStorage)\b/, /\.setItem\s*\(/, /\bls[A-Z]\w*\s*\(/,
  /\bnew\s+Blob\b/, /\bdownload\w*/i, /application\/json/, /\bcreateObjectURL\b/,
  /\b\w*Key\s*[:=]\s*JSON\.stringify/, /\b(key|deps)\s*[:=]\s*JSON\.stringify/,
  /\[[^\]]*JSON\.stringify\([^\]]*\]\s*\)/, /^\s*\[[^\]]*JSON\.stringify\([^\]]*\]\s*,?\s*\)?;?\s*$/,
  /\buse(Effect|LayoutEffect|Memo|Callback|Async)\s*\(/,
  /JSON\.parse\s*\(\s*JSON\.stringify/,
  /JSON\.stringify\(.*[!=]==|[!=]==\s*JSON\.stringify/,
  /\bset\w*Raw\w*\s*\(/, /\[\s*\w*[rR]aw\w*\s*,\s*set\w+\s*\]\s*=\s*useState/,
];
/** A <pre> child that is a plain string variable known to hold prose (draft, body, … / x.preview.join("\n")). */
const PROSE = /^(text|draft|body|content|commentary|narrative|summary|message|note|notes|prose|markdown|md|excerpt|rewritten|translated|translation|letter|memo|comment|rationale|description|log|logs|output|transcript|preview|snippet|quote|paragraph|template)$|(Text|Draft|Body|Content|Commentary|Narrative|Summary|Message|Note|Notes|Excerpt|Letter|Memo|Comment|Rationale|Description|Log|Transcript|Preview|Snippet|Quote|Markdown)$/;
const PROSE_EXPR = /^([A-Za-z_$][\w$]*(?:\??\.[A-Za-z_$][\w$]*)*)(?:\.join\(\s*(?:"[^"]*"|'[^']*')\s*\))?(?:\s*(?:\?\?|\|\|)\s*(?:"[^"]*"|'[^']*'|``))?$/;

/* ------------------------------------------------------------------ gate-consequence (warning) */

const CREDIT_CALLEE = /(^|\.)(decision\.(route|decide)|origination\.confirmSpread|risk\.confirmRating|cad\.(complete|limitRelease)|disbursement\.(authorize|release))$/;
const CREDIT_LABEL = /^(?:Confirm spread|Confirm rating|Approve score|Route for approval|Re-route|Complete checklist|Trigger limit release)\s*…?$/;
// A generic label ("Authorize…", "Release…", "Complete…") counts only in a file that posts that write.
const LABEL_BY_CALL = [
  [/(^|\.)disbursement\.authorize$/, /^Authorize/], [/(^|\.)disbursement\.release$/, /^Release/],
  [/(^|\.)cad\.complete$/, /^Complete/], [/(^|\.)cad\.limitRelease$/, /release/i],
];

/* ------------------------------------------------------------------ one file */

/**
 * Lints one file's text. `file` is its path relative to frontend/ (it decides the path-scoped rules:
 * nba-no-write, no-fabricated-actor's exemptions), `routed` whether App.tsx routes it (one-page-header),
 * `only` the --rule filter. Returns {violations, warnings}, each {line, rule, msg}.
 */
export function lintSource(raw, { file, isTsx = file.endsWith(".tsx"), routed = false, only = [] }) {
  const sf = parse(raw, file, isTsx);
  const nodes = allNodes(sf);
  const { ranges: commentList, code } = comments(sf, nodes);
  const codeLines = code.split("\n");
  const lineOf = (pos) => sf.getLineAndCharacterOfPosition(pos).line + 1;
  const found = [];
  const allows = readAllows(sf, commentList, found);
  const allowed = (line, rule) => !IGNORE_ALLOWS && !!allows.get(line)?.has(rule);
  const add = (pos, rule, extra = "") => {
    const line = lineOf(pos);
    if (allowed(line, rule)) return;
    found.push({ line, rule, msg: RULES[rule] + (extra ? ` (${extra})` : "") });
  };
  /** Report at `pos`, unless an allow for the rule sits on the line (or the line above) of ANY of `alsoAt`. */
  const addAny = (pos, alsoAt, rule, extra = "") => {
    for (const j of alsoAt) if (allowed(lineOf(j), rule)) return;
    add(pos, rule, extra);
  };
  const start = (n) => n.getStart(sf);
  const text = (n) => code.slice(n.getStart(sf), n.end);

  /**
   * The literal text runs of the file — each string / no-substitution template as a whole, and each static
   * part of a template with substitutions (head, middles, tail) — as source ranges, so a textual pattern
   * meant for literal text never reads code, comments or JSX text, and never reads the same run twice.
   */
  const literalParts = [];
  for (const n of nodes) {
    if (isStringLike(n)) literalParts.push({ pos: start(n), end: n.end });
    else if (n.kind === K.TemplateExpression) {
      literalParts.push({ pos: start(n.head), end: n.head.end });
      for (const sp of n.templateSpans) literalParts.push({ pos: start(sp.literal), end: sp.literal.end });
    }
  }
  const calls = nodes.filter((n) => n.kind === K.CallExpression);
  const openings = isTsx ? nodes.filter(isOpening) : [];
  const tag = (el) => el.tagName.getText(sf);
  const elementsNamed = (name) => openings.filter((el) => tag(el) === name);

  // A bare confirm( calls a local one when `confirm` is bound in a scope ENCLOSING the call: a parameter or the
  // name of an enclosing function, a const / let / var / function / class declared directly in an enclosing block
  // (or a for / catch head), or a module-scope import. A binding elsewhere in the file (another function's
  // parameter) does not exempt the call.
  const bindsName = (b, name) => {
    if (!b) return false;
    if (b.kind === K.Identifier) return b.text === name;
    if (b.kind === K.ObjectBindingPattern || b.kind === K.ArrayBindingPattern) return b.elements.some((e) => e.kind === K.BindingElement && bindsName(e.name, name));
    return false;
  };
  const declListBinds = (list, name) => !!list && list.kind === K.VariableDeclarationList && list.declarations.some((d) => bindsName(d.name, name));
  const statementBinds = (st, name) => {
    if (st.kind === K.VariableStatement) return declListBinds(st.declarationList, name);
    if ((st.kind === K.FunctionDeclaration || st.kind === K.ClassDeclaration) && st.name) return st.name.text === name;
    if (st.kind === K.ImportDeclaration) {
      const ic = st.importClause;
      if (!ic) return false;
      if (ic.name?.text === name) return true;
      const nb = ic.namedBindings;
      if (nb?.kind === K.NamespaceImport) return nb.name.text === name;
      return !!nb && nb.elements.some((e) => e.name.text === name);
    }
    return false;
  };
  const inScope = (node, name) => {
    for (let p = node.parent; p; p = p.parent) {
      if (ts.isFunctionLike(p)) {
        if (p.parameters?.some((prm) => bindsName(prm.name, name))) return true;
        if ((p.kind === K.FunctionExpression || p.kind === K.FunctionDeclaration) && p.name?.text === name) return true;
      }
      if ((p.kind === K.Block || p.kind === K.SourceFile || p.kind === K.ModuleBlock || p.kind === K.CaseClause || p.kind === K.DefaultClause)
        && p.statements.some((st) => statementBinds(st, name))) return true;
      if ((p.kind === K.ForStatement || p.kind === K.ForOfStatement || p.kind === K.ForInStatement) && declListBinds(p.initializer, name)) return true;
      if (p.kind === K.CatchClause && p.variableDeclaration && bindsName(p.variableDeclaration.name, name)) return true;
    }
    return false;
  };

  // ---- native dialogs: window.prompt / confirm / alert (…), and a bare prompt( / alert( / confirm( call.
  for (const c of calls) {
    const e = c.expression;
    if (e.kind === K.PropertyAccessExpression && e.expression.kind === K.Identifier && e.expression.text === "window"
      && ["prompt", "confirm", "alert"].includes(e.name.text)) add(start(e), "no-native-dialog", e.name.text);
    else if (e.kind === K.Identifier && (e.text === "prompt" || e.text === "alert")) add(start(e), "no-native-dialog", e.text);
    else if (e.kind === K.Identifier && e.text === "confirm" && !inScope(c, "confirm")) add(start(e), "no-native-dialog", "confirm");
  }

  if (isTsx) {
    // ---- AI tint / AiBadge / err badge
    // kind="ai" AND any "ai" string inside a kind={…} expression (`kind={x ? "ok" : "ai"}` — the
    // conditional DRAFT-purple defects the contract names), on Badge / GateButton / Button.
    for (const el of openings) {
      const name = tag(el);
      if (name !== "Badge" && name !== "GateButton" && name !== "Button") continue;
      const k = attrValue(el, "kind", sf);
      if (!k) continue;
      if ((k.kind === "str" && k.value === "ai") || (k.kind === "expr" && stringsIn(k.node).includes("ai"))) {
        addAny(k.at, [start(el)], "no-ai-tint", k.kind === "str" ? `${name} kind="ai"` : `${name} kind={${text(k.node).trim().slice(0, 50)}} can resolve to "ai"`);
      }
    }
    // var(--ai) / var(--ai-soft): textual inside any string or template literal (style values, class maps, CSS text).
    for (const part of literalParts) {
      const s = code.slice(part.pos, part.end);
      for (const m of s.matchAll(/var\(--ai(-soft)?\)/g)) add(part.pos + m.index, "no-ai-tint", "var(--ai)");
    }
    for (const el of elementsNamed("AiBadge")) add(start(el), "ai-badge-needs-reason");
    for (const el of openings) {
      const k = attrValue(el, "kind", sf);
      if (!k) continue;
      const braced = getAttr(el, "kind").initializer?.kind === K.JsxExpression;
      // <Badge kind="err"> at the tag; kind={"err"} / kind={c ? "ok" : "err"} on any element at the attribute
      if (k.kind === "str" && k.value === "err" && !braced && tag(el) === "Badge") add(start(el), "no-badge-err");
      else if (k.kind === "str" && k.value === "err" && braced) add(k.at, "no-badge-err");
      else if (k.kind === "expr" && stringsIn(k.node).includes("err")) add(k.at, "no-badge-err");
    }

    // ---- AI lane declarations render an AiBadge exactly like <AiBadge> does, so they need the same
    // stated reason: lane="ai" / advisoryLane="ai" (laneLabel then names the chip), a CONDITIONAL
    // lane that can resolve to "ai" (it re-derives a flag the object already carries — pass it as
    // modelDrafted), and a literal modelDrafted={true} / bare modelDrafted on any component.
    for (const el of openings) {
      const name = tag(el);
      if (!/^[A-Z]/.test(name)) continue;
      for (const an of ["lane", "advisoryLane"]) {
        const v = attrValue(el, an, sf);
        if (!v) continue;
        if (v.kind === "str" && v.value === "ai") addAny(v.at, [start(el)], "ai-badge-needs-reason", `<${name} ${an}="ai">${getAttr(el, "laneLabel") ? " with laneLabel" : ""}`);
        else if (v.kind === "expr" && stringsIn(v.node).includes("ai")) addAny(v.at, [start(el)], "ai-badge-needs-reason", `<${name} ${an}={${text(v.node).trim().slice(0, 50)}}> — a conditional AI lane; pass the object's flag as modelDrafted`);
      }
      const md = attrValue(el, "modelDrafted", sf);
      if (md && (md.kind === "bool" || (md.kind === "expr" && md.node.kind === K.TrueKeyword))) {
        addAny(md.at, [start(el)], "ai-badge-needs-reason", `<${name} modelDrafted={true}> — a literal, not the object's flag`);
      }
    }

    // ---- lanes
    for (const el of elementsNamed("GovFlow")) {
      const lane = attrValue(el, "lane", sf);
      if (lane?.kind === "str" && lane.value === "deterministic") add(start(el), "govflow-lane", "lane=\"deterministic\" is deprecated — use lane=\"det\"");
      else if (!getAttr(el, "lane") && !getAttr(el, "modelDrafted")) add(start(el), "govflow-lane");
    }
    for (const el of elementsNamed("GovSplit")) {
      const adv = attrValue(el, "advisoryLane", sf);
      if (!getAttr(el, "modelDrafted") && !getAttr(el, "advisoryLane")) add(start(el), "govsplit-lane");
      else if (adv?.kind === "str" && adv.value === "deterministic") add(start(el), "govsplit-lane", "advisoryLane=\"deterministic\" is deprecated — use \"det\"");
    }

    // ---- inline colour. The colour test is textual over the literals of a style value (a hex, rgb(…),
    // hsl(…) or var(--…) can only appear in a string / template), plus an rgb()/hsl() helper call.
    const hasColour = (root) => {
      let hit = false;
      const v = (n) => {
        if (hit) return;
        if (isStringLike(n) || n.kind === K.TemplateExpression) { if (COLOUR.test(text(n))) hit = true; return; }
        if (n.kind === K.CallExpression && n.expression.kind === K.Identifier && COLOUR_CALL.test(n.expression.text)) { hit = true; return; }
        ts.forEachChild(n, v);
      };
      v(root);
      return hit;
    };
    // The object literal bound to `name` in the file (const|let|var name[: T] = {…}), or null.
    const objects = new Map();
    for (const n of nodes) {
      if (n.kind !== K.VariableDeclaration || n.name.kind !== K.Identifier || objects.has(n.name.text)) continue;
      const init = unwrap(n.initializer);
      if (init?.kind === K.ObjectLiteralExpression) objects.set(n.name.text, init);
    }
    // A one-level member `S.box` → the `box: {…}` sub-object (searched outward-in), else the whole body.
    const memberObject = (obj, member) => {
      if (!obj || !member) return obj;
      const queue = [obj];
      while (queue.length) {
        const o = queue.shift();
        for (const p of o.properties) {
          if (p.kind !== K.PropertyAssignment) continue;
          const init = unwrap(p.initializer);
          if (init?.kind !== K.ObjectLiteralExpression) continue;
          if (propName(p) === member) return init;
          queue.push(init);
        }
      }
      return obj;
    };
    /** `S` → [S, null]; `S.box` / `S.box.x` → [S, "box"]. */
    const rootMember = (e) => {
      const chain = [];
      while (e.kind === K.PropertyAccessExpression) { chain.unshift(e.name.text); e = e.expression; }
      return e.kind === K.Identifier ? [e.text, chain[0] ?? null] : [null, null];
    };
    const namedHasColour = (e) => {
      const [root, member] = rootMember(e);
      const o = root ? memberObject(objects.get(root), member) : null;
      return o ? hasColour(o) : false;
    };
    for (const el of openings) {
      const st = attrValue(el, "style", sf);
      if (!st || st.kind !== "expr") continue;
      const e = unwrap(st.node);
      if (e.kind === K.ObjectLiteralExpression) {
        if (hasColour(e)) { add(st.at, "no-inline-colour"); continue; }
        // a spread style object: style={{ ...S, … }} / style={{ ...S.box }}
        for (const p of e.properties) {
          if (p.kind === K.SpreadAssignment && namedHasColour(unwrap(p.expression))) { add(st.at, "no-inline-colour", `spread style object ${text(p.expression).trim()}`); break; }
        }
        continue;
      }
      // a style object passed by name: style={S} / style={S.box} / style={c ? A : B}; an object literal
      // inside such an expression (style={c ? { color: "#fff" } : undefined}) is an inline style too.
      let reported = false;
      const v = (n) => {
        if (reported) return;
        if (n.kind === K.ObjectLiteralExpression) { if (hasColour(n)) { add(st.at, "no-inline-colour"); reported = true; } return; }
        if (n.kind === K.PropertyAccessExpression || n.kind === K.Identifier) {
          if (n.kind === K.Identifier && n.text === "undefined") return;
          if (namedHasColour(n)) { add(st.at, "no-inline-colour", `style object ${text(n).trim()}`); reported = true; return; }
          // `S.plain` names the `plain` member only (never the whole of S); a chain rooted in a call or an
          // element access (`f(x).box`) is walked for the names inside it.
          if (n.kind === K.PropertyAccessExpression && !rootMember(n)[0]) ts.forEachChild(n, v);
          return;
        }
        ts.forEachChild(n, v);
      };
      v(e);
    }

    // ---- classes: className="…" / className={"…"} / className={`… ${x} …`} (a substitution is a gap).
    for (const el of openings) {
      const a = getAttr(el, "className");
      if (!a || !a.initializer) continue;
      let cls = null;
      const init = a.initializer;
      if (init.kind === K.StringLiteral) cls = init.text;
      else if (init.kind === K.JsxExpression && init.expression) {
        const e = init.expression;
        if (isStringLike(e)) cls = e.text;
        else if (e.kind === K.TemplateExpression) cls = [e.head.text, ...e.templateSpans.map((s) => s.literal.text)].join(" ");
      }
      if (cls == null) continue;
      const at = start(a);
      const toks = cls.split(/\s+/).filter(Boolean);
      for (const t of toks) {
        if (BANNED_CLASSES.has(t)) {
          if (t === "gov-banner") add(at, "no-gov-banner");
          else add(at, "no-undefined-class", `.${t} — ${BANNED_CLASSES.get(t)}`);
        }
      }
      if (toks.includes("err") && !toks.some((t) => ["alert", "toast", "badge", "notice"].includes(t))) add(at, "no-undefined-class", ".err — use ErrorState / Notice kind=\"err\"");
      if (toks.includes("rowlink") && toks.some((t) => t === "active" || t === "selected")) add(at, "no-undefined-class", ".rowlink.active/.selected — use rowClassName → is-selected");
      if (toks.length === 1 && toks[0] === "label") add(at, "no-undefined-class", ".label outside a Stat — use KeyValue");
    }
    for (const el of openings) {
      const name = tag(el);
      if (name !== "p" && name !== "td" && name !== "div") continue;
      const a = getAttr(el, "className");
      if (a?.initializer?.kind === K.StringLiteral && a.initializer.text === "prov") add(start(el), "no-undefined-class", `${name}.prov — use Notice / SourceBadge`);
    }

    // ---- raw form controls / tables / html
    for (const el of elementsNamed("select")) add(start(el), "no-raw-select");
    for (const el of openings) {
      const t = attrValue(el, "type", sf);
      if (t?.kind !== "str") continue;
      if (["date", "datetime-local", "month"].includes(t.value)) add(t.at, "no-native-date");
      else if (t.value === "file") add(t.at, "no-raw-file-input");
    }
    for (const el of elementsNamed("table")) add(start(el), "no-raw-table");
    for (const n of nodes) if (n.kind === K.Identifier && n.text === "dangerouslySetInnerHTML") add(start(n), "no-html-injection", "dangerouslySetInnerHTML");
    for (const el of openings) { const a = getAttr(el, "srcDoc"); if (a) add(start(a), "no-html-injection", "srcDoc outside DocumentFrame"); }

    // ---- toasts, headers, banners, buttons
    for (const el of elementsNamed("Toast")) add(start(el), "no-local-toast");
    for (const el of openings) {
      const name = tag(el);
      if (name !== "Button" && name !== "GateButton") continue;
      const k = attrValue(el, "kind", sf);
      if (!k || k.kind === "bool") continue;
      const kinds = k.kind === "str" ? [k.value] : stringsIn(k.node);
      const bad = kinds.filter((x) => !["", "ghost", "subtle", "danger"].includes(x));
      if (bad.length) addAny(k.at, [start(el)], "button-kinds", k.kind === "str" ? `kind="${bad[0]}"` : `kind={…} can be "${bad.join('", "')}"`);
    }
    const headers = elementsNamed("PageHeader");
    if (routed && headers.length !== 1) add(headers[1] ? start(headers[1]) : 0, "one-page-header", `found ${headers.length}`);
    for (const h of headers) {
      const actions = attrValue(h, "actions", sf);
      if (!actions || actions.kind !== "expr") continue;
      // A primary is a Button / GateButton with no kind, kind="", or a kind={…} that can resolve to "" or to
      // anything but a string literal (an unknown branch — undefined, null, an identifier, a call — counts as
      // primary, the conservative reading). Only an expression every branch of which is a non-empty kind
      // string is not primary.
      let primaries = 0;
      const v = (n) => {
        if (isOpening(n) && (tag(n) === "Button" || tag(n) === "GateButton")) {
          const k = attrValue(n, "kind", sf);
          if (!k || k.kind === "bool" || (k.kind === "str" && k.value === "")) primaries++;
          else if (k.kind === "expr") { const s = resultLiterals(k.node); if (!s || s.includes("")) primaries++; }
        }
        ts.forEachChild(n, v);
      };
      v(actions.node);
      if (primaries > 2) add(start(h), "header-actions", `${primaries} default-kind buttons`);
    }
  }

  // ---- no raw JSON on screen (§8A; ts + tsx). A JSON.stringify(…) call is a violation unless its line, or
  // the line above, is plainly NOT a read view (JSON_OK above). Anything else needs
  // `// ui-contract-allow no-raw-json: <reason>` (or the usual `ui-contract: allow raw-json — <reason>`).
  const isStringify = (c) => c.expression.kind === K.PropertyAccessExpression && c.expression.name.text === "stringify"
    && c.expression.expression.kind === K.Identifier && c.expression.expression.text === "JSON";
  for (const c of calls) {
    if (!isStringify(c)) continue;
    const L = lineOf(start(c));
    if ([codeLines[L - 1] || "", codeLines[L - 2] || ""].some((ln) => JSON_OK.some((re) => re.test(ln)))) continue;
    add(start(c), "no-raw-json", "JSON.stringify(");
  }
  if (isTsx) {
    // A <pre> whose child expressions are anything but literal text or a plain string variable known to hold
    // prose (draft, body, commentary, excerpt, narrative, preview … / x.preview.join("\n")) is a dump.
    for (const n of nodes) {
      if (n.kind !== K.JsxElement || tag(n.openingElement) !== "pre") continue;
      const kids = [];
      const v = (x) => {
        if (x.kind === K.JsxExpression && x.parent?.kind !== K.JsxAttribute) { kids.push(x); return; }
        if (x.kind === K.JsxAttributes) return;
        ts.forEachChild(x, v);
      };
      for (const ch of n.children) v(ch);
      for (const k of kids) {
        if (!k.expression) continue;                                // {/* comment */} or {}
        if (isStringLike(k.expression)) continue;                   // {"literal text"}
        let stringified = false;
        const s = (x) => { if (x.kind === K.CallExpression && isStringify(x)) stringified = true; ts.forEachChild(x, s); };
        s(k.expression);
        if (stringified) continue;                                  // already reported above
        const expr = text(k.expression).trim();
        const pm = PROSE_EXPR.exec(expr);
        const last = pm ? pm[1].split(/\??\./).pop() : null;
        if (!last || !PROSE.test(last)) { add(start(n), "no-raw-json", `<pre> child {${expr.slice(0, 50)}} is not a prose string`); break; }
      }
    }
  }

  // ---- case navigator: nba-no-write (journey-place / workbench-place are file-set checks, see run below)
  if (NBA_FILES.test(file)) {
    const calleeName = (c) => (c.expression.kind === K.Identifier ? c.expression.text : c.expression.kind === K.PropertyAccessExpression ? c.expression.name.text : null);
    for (const c of calls) {
      const nm = calleeName(c);
      if (nm === "useAction") add(start(c.expression.kind === K.Identifier ? c.expression : c.expression.name), "nba-no-write", "useAction(");
      if (nm === "useConfirm") add(start(c.expression.kind === K.Identifier ? c.expression : c.expression.name), "nba-no-write", "useConfirm(");
    }
    for (const el of elementsNamed("GateButton")) add(start(el), "nba-no-write", "<GateButton");
    for (const n of nodes) if (isStringLike(n) && ["POST", "PUT", "PATCH", "DELETE"].includes(n.text)) add(start(n), "nba-no-write", `"${n.text}" literal`);
    // the acting identity as a call argument: ctx.actor / useApp().actor, or an actor destructured from useApp()
    const actorNames = new Set();
    for (const n of nodes) {
      if (n.kind !== K.VariableDeclaration || n.name.kind !== K.ObjectBindingPattern) continue;
      const init = unwrap(n.initializer);
      if (init?.kind !== K.CallExpression || init.expression.getText(sf) !== "useApp" || init.arguments.length) continue;
      for (const b of n.name.elements) if ((b.propertyName ?? b.name).getText(sf) === "actor" && b.name.kind === K.Identifier) actorNames.add(b.name.text);
    }
    for (const n of nodes) {
      if (n.kind !== K.CallExpression && n.kind !== K.NewExpression) continue;
      for (const arg of n.arguments ?? []) {
        const t = text(arg).replace(/\s+/g, "");
        if (t === "ctx.actor" || t === "useApp().actor") add(start(arg), "nba-no-write", `${t} as a call argument`);
        else if (arg.kind === K.Identifier && actorNames.has(arg.text)) add(start(arg), "nba-no-write", "the acting identity (actor from useApp()) as a call argument");
      }
    }
  }

  // ---- reads: .catch(() => null | undefined | [] | ({}) | "" | 0 | false | [] as T) / .catch(() => {})
  for (const c of calls) {
    const e = c.expression;
    if (e.kind !== K.PropertyAccessExpression || e.name.text !== "catch" || c.arguments.length !== 1) continue;
    const fn = c.arguments[0];
    if (fn.kind !== K.ArrowFunction || fn.parameters.length > 1) continue;
    const dot = code.lastIndexOf(".", start(e.name));
    if (fn.body.kind === K.Block) { if (!fn.body.statements.length) add(dot, "no-swallowed-read", ".catch(() => {})"); continue; }
    const b = fn.body;
    const inner = unwrap(b);
    const empty = (x) => (x.kind === K.ArrayLiteralExpression && !x.elements.length) || (x.kind === K.ObjectLiteralExpression && !x.properties.length);
    const swallow = b.kind === K.NullKeyword || b.kind === K.FalseKeyword
      || (b.kind === K.Identifier && b.text === "undefined")
      || (isStringLike(b) && b.text === "") || (b.kind === K.NumericLiteral && b.text === "0")
      || (b.kind === K.ArrayLiteralExpression && !b.elements.length)
      || (b.kind === K.ParenthesizedExpression && inner.kind === K.ObjectLiteralExpression && !inner.properties.length)
      || ((b.kind === K.AsExpression || (b.kind === K.ParenthesizedExpression && b.expression.kind === K.AsExpression)) && empty(inner));
    if (swallow) add(dot, "no-swallowed-read", `.catch(() => ${text(b).trim()})`);
  }

  // ---- actors, payloads, refs (ts + tsx)
  if (!NO_ACTOR_CHECK.test(file)) {
    for (const n of nodes) {
      if (isStringLike(n) && DOTTED_ACTORS.has(n.text)) add(start(n), "no-fabricated-actor", n.text);
      else if (n.kind === K.Identifier && n.text === "ACTORS") add(start(n), "no-fabricated-actor", "ACTORS");
    }
  }
  for (const n of nodes) {
    // canned phrases: textual over each string / template literal's own text
    if (isStringLike(n) || n.kind === K.TemplateExpression) {
      // a template with substitutions reads as its static parts, each ${…} a gap
      const s = n.kind === K.TemplateExpression ? [n.head.text, ...n.templateSpans.map((sp) => sp.literal.text)].join(" ") : n.text;
      for (const [c, re] of CANNED_RE) if (re.test(s)) add(start(n), "no-canned-payload", c);
      continue;
    }
    if (n.kind === K.PropertyAssignment) {
      const k = propName(n);
      const v = unwrap(n.initializer);
      if (CANNED_KEYS.has(k) && isStringLike(v) && CANNED_VALUES.has(v.text)) add(start(n), "no-canned-payload", `${k}: "${v.text}"`);
      if (ATTEST_KEYS.has(k) && v.kind === K.TrueKeyword) add(start(n), "no-canned-payload", `${k}: true (attestations are ticked by the human)`);
    }
    // a prefilled amount in a useConfirm field: { name: "…amount…", …, initial: … }
    if (n.kind === K.ObjectLiteralExpression) {
      const nameProp = n.properties.find((p) => p.kind === K.PropertyAssignment && propName(p)?.toLowerCase() === "name"
        && isStringLike(unwrap(p.initializer)) && /^\w*amount\w*$/i.test(unwrap(p.initializer).text));
      // `initial` anywhere inside the field object (`{ name: "amount", opts: { initial: 5 } }` too)
      let initial = false;
      const vi = (x) => {
        if (initial) return;
        if ((x.kind === K.PropertyAssignment || x.kind === K.ShorthandPropertyAssignment) && propName(x)?.toLowerCase() === "initial") { initial = true; return; }
        ts.forEachChild(x, vi);
      };
      for (const p of n.properties) vi(p);
      if (nameProp && initial) add(start(nameProp), "no-canned-payload", "prefilled amount in a useConfirm field");
    }
  }
  for (const c of calls) {
    const e = c.expression;
    const id = e.kind === K.Identifier ? e : e.kind === K.PropertyAccessExpression ? e.name : null;
    if (!id || id.text.toLowerCase() !== "nav" || c.arguments.length < 2) continue;
    const [a0, a1] = c.arguments;
    // Textual over the START of the second argument: a string, a template's head, or the leftmost string of a `+` chain.
    const lead = (x) => {
      x = unwrap(x);
      if (!x) return null;
      if (isStringLike(x)) return x.text;
      if (x.kind === K.TemplateExpression) return x.head.text;
      if (x.kind === K.BinaryExpression && x.operatorToken.kind === K.PlusToken) return lead(x.left);
      return null;
    };
    const s1 = lead(a1);
    if (isStringLike(a0) && /^[\w-]+$/.test(a0.text) && s1 != null && /^(all|[a-z_]+:)/i.test(s1)) add(start(id), "no-filter-in-ref");
  }
  // The active deal under any name it is read by: ctx.ref / useApp().ref, the conventional ctxRef,
  // a destructured `const { ref } = useApp()` / `{ ref: alias }`, and `<x>.ref` for `const x = useApp()`.
  const refNames = new Set(["ctxRef", "ctx\\.ref", "useApp\\(\\)\\.ref"]);
  for (const n of nodes) {
    if (n.kind !== K.VariableDeclaration) continue;
    const init = unwrap(n.initializer);
    if (init?.kind !== K.CallExpression || init.expression.getText(sf) !== "useApp" || init.arguments.length) continue;
    if (n.name.kind === K.Identifier) refNames.add(`${n.name.text}\\.ref`);
    else if (n.name.kind === K.ObjectBindingPattern) {
      for (const b of n.name.elements) if ((b.propertyName ?? b.name).getText(sf) === "ref" && b.name.kind === K.Identifier) refNames.add(b.name.text);
    }
  }
  // Textual over the seed argument's own text: does it start with the active deal under one of its names?
  const REF_SEED = new RegExp(`^(${[...refNames].join("|")})\\b(?!\\s*:)`);
  for (const c of calls) {
    const e = c.expression;
    const id = e.kind === K.Identifier ? e : e.kind === K.PropertyAccessExpression ? e.name : null;
    if (!id || id.text !== "useState" || !c.arguments.length) continue;
    let seed = c.arguments[0];
    if (seed.kind === K.ArrowFunction && !seed.parameters.length && seed.body.kind !== K.Block) seed = seed.body;
    const m = REF_SEED.exec(text(seed).trim());
    if (m) add(start(id), "no-local-ref-state", m[1]);
  }

  // ---- gate-consequence (WARNING only, tsx): a GateButton whose click posts a credit-consequential write,
  // or whose label names one, should say what it records and who acts next (§7.2a).
  const warnings = [];
  if (isTsx && (!only.length || only.includes("gate-consequence"))) {
    const fileCallees = calls.map((c) => calleeText(c, code));
    const labelByCall = LABEL_BY_CALL.filter(([call]) => fileCallees.some((t) => call.test(t))).map(([, lbl]) => lbl);
    for (const n of nodes) {
      if (n.kind !== K.JsxElement || tag(n.openingElement) !== "GateButton") continue;   // a self-closing one is not read
      const el = n.openingElement;
      if (getAttr(el, "consequence") || getAttr(el, "nextOwner")) continue;
      let creditCall = false;
      const v = (x) => { if (x.kind === K.CallExpression && CREDIT_CALLEE.test(calleeText(x, code))) creditCall = true; ts.forEachChild(x, v); };
      v(el.attributes);
      const label = n.children.every((ch) => ch.kind === K.JsxText) ? n.children.map((ch) => ch.text).join("").trim() : "";   // a computed label is not read
      if (creditCall || CREDIT_LABEL.test(label) || (label && labelByCall.some((re) => re.test(label)))) {
        const line = lineOf(start(el));
        if (!allowed(line, "gate-consequence")) {
          warnings.push({ line, rule: "gate-consequence", msg: WARN_RULES["gate-consequence"] + (label ? ` ("${label}")` : "") });
        }
      }
    }
  }

  return { warnings, violations: found.filter((v) => !only.length || only.includes(v.rule)).sort((a, b) => a.line - b.line) };
}

/* ------------------------------------------------------------------ inline styles */

/** The number of style={…} attributes in a file. */
export function inlineStyleCount(raw, isTsx = true) {
  const sf = parse(raw, isTsx ? "x.tsx" : "x.ts", isTsx);
  let n = 0;
  const v = (x) => { if (x.kind === K.JsxAttribute && attrName(x) === "style" && x.initializer?.kind === K.JsxExpression) n++; ts.forEachChild(x, v); };
  v(sf);
  return n;
}

/* ------------------------------------------------------------------ CLI */

async function main() {
  const argv = process.argv.slice(2);
  const flag = (n) => argv.includes(n);
  const opt = (n) => { const a = argv.find((x) => x.startsWith(`${n}=`)); return a ? a.slice(n.length + 1) : undefined; };
  const STRICT = flag("--strict");
  const INLINE = flag("--inline-styles");
  const WRITE_BASELINE = flag("--write-baseline");
  const JSON_OUT = flag("--json");
  const ONLY = (opt("--rule") || "").split(",").filter(Boolean);
  const fileArgs = argv.filter((a) => !a.startsWith("--"));
  /**
   * Synchronous stdout. console.log to a PIPE is asynchronous, and process.exit() then drops what is
   * still queued — `--json | node …` used to receive ~128 KB of a 190 KB report, i.e. invalid JSON.
   */
  const out = (text) => { const b = Buffer.from(text + "\n"); let o = 0; while (o < b.length) { try { o += fs.writeSync(1, b, o); } catch (e) { if (e.code !== "EAGAIN") throw e; } } };

  function walk(dir) {
    const out = [];
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) out.push(...walk(p));
      else if (/\.(tsx|ts)$/.test(e.name) && !/\.d\.ts$/.test(e.name)) out.push(p);
    }
    return out;
  }
  function resolveFile(f) {
    for (const base of [process.cwd(), FRONTEND, SRC]) {
      const p = path.resolve(base, f);
      if (fs.existsSync(p) && fs.statSync(p).isFile()) return p;
    }
    return null;
  }
  const rel = (p) => path.relative(FRONTEND, p).split(path.sep).join("/");
  const inlineCount = (abs) => inlineStyleCount(fs.readFileSync(abs, "utf8"), abs.endsWith(".tsx"));

  let files;
  if (fileArgs.length) {
    files = [];
    for (const f of fileArgs) {
      const p = resolveFile(f);
      if (!p) { console.error(`ui-contract-lint: no such file ${f}`); process.exit(2); }
      files.push(p);
    }
  } else {
    files = walk(SRC).sort();
  }

  const readBaseline = () => { try { return JSON.parse(fs.readFileSync(BASELINE, "utf8")); } catch { return null; } };

  if (INLINE) {
    const all = walk(SRC).sort();
    const counts = Object.fromEntries(all.filter((f) => f.endsWith(".tsx")).map((f) => [rel(f), inlineCount(f)]));
    if (WRITE_BASELINE) {
      const doc = { _comment: "Per-file inline style={…} counts at foundation time (critic correction 30). --strict fails an owned file whose count rises above its entry. Lower an entry when a unit removes styles; never raise one.", total: Object.values(counts).reduce((a, b) => a + b, 0), files: counts };
      fs.writeFileSync(BASELINE, JSON.stringify(doc, null, 2) + "\n");
      console.log(`wrote ${rel(BASELINE)} — ${doc.total} inline styles across ${Object.keys(counts).length} files`);
      process.exit(0);
    }
    const base = readBaseline()?.files ?? {};
    const shown = fileArgs.length ? files.map(rel) : Object.keys(counts);
    const rows = shown.map((f) => ({ file: f, count: counts[f] ?? inlineCount(path.join(FRONTEND, f)), baseline: base[f] ?? 0 }));
    if (JSON_OUT) out(JSON.stringify(rows, null, 2));
    else {
      out(rows.map((r) => `${String(r.count).padStart(4)}  (baseline ${String(r.baseline).padStart(4)})  ${r.count > r.baseline ? "ROSE " : r.count < r.baseline ? "down " : "     "}${r.file}`).join("\n"));
      out(`total ${rows.reduce((a, r) => a + r.count, 0)} (baseline ${rows.reduce((a, r) => a + r.baseline, 0)})`);
    }
    const rose = rows.filter((r) => r.count > r.baseline);
    process.exit(STRICT && rose.length ? 1 : 0);
  }

  // journey-place (reported on case-stages.ts, else on screens.ts) and workbench-place (on workbenches.ts,
  // else on screens.ts): computed once for the file set when it includes their hosts.
  const JOURNEY_PROBLEMS = (fileArgs.length === 0 || fileArgs.some((f) => /(^|\/)(case-stages|screens)\.ts$/.test(f))) ? await journeyProblems() : [];
  const WORKBENCH_PROBLEMS = (fileArgs.length === 0 || fileArgs.some((f) => /(^|\/)(workbenches|screens)\.ts$/.test(f))) ? await workbenchProblems() : [];
  const journeyHost = files.some((f) => rel(f) === "src/case-stages.ts") ? "src/case-stages.ts" : "src/screens.ts";
  const workbenchHost = files.some((f) => rel(f) === "src/workbenches.ts") ? "src/workbenches.ts" : "src/screens.ts";
  const appPath = path.join(SRC, "App.tsx");
  const loadersPath = path.join(SRC, "screen-loaders.ts");
  const ROUTED = fs.existsSync(appPath)
    ? routedFrom(fs.readFileSync(appPath, "utf8"), fs.existsSync(loadersPath) ? fs.readFileSync(loadersPath, "utf8") : null)
    : new Set();

  const results = files.map((abs) => {
    const file = rel(abs);
    const r = lintSource(fs.readFileSync(abs, "utf8"), { file, isTsx: abs.endsWith(".tsx"), routed: ROUTED.has(file), only: ONLY });
    const extra = [];
    if (file === journeyHost) for (const p of JOURNEY_PROBLEMS) extra.push({ line: 1, rule: "journey-place", msg: `${RULES["journey-place"]} — ${p}` });
    if (file === workbenchHost) for (const p of WORKBENCH_PROBLEMS) extra.push({ line: 1, rule: "workbench-place", msg: `${RULES["workbench-place"]} — ${p}` });
    const violations = [...r.violations, ...extra.filter((v) => !ONLY.length || ONLY.includes(v.rule))].sort((a, b) => a.line - b.line);
    return { file, abs, warnings: r.warnings, violations };
  });
  if (STRICT) {
    const base = readBaseline()?.files ?? {};
    for (const r of results) {
      if (!r.file.endsWith(".tsx")) continue;
      const c = inlineCount(r.abs), b = base[r.file] ?? 0;
      if (c > b) r.violations.push({ line: 1, rule: "inline-style-count", msg: `${RULES["inline-style-count"]} (${c} > ${b})` });
    }
  }
  const total = results.reduce((a, r) => a + r.violations.length, 0);
  const warnTotal = results.reduce((a, r) => a + (r.warnings?.length ?? 0), 0);
  if (JSON_OUT) {
    out(JSON.stringify({ strict: STRICT, total, warnings: warnTotal, files: results.map(({ file, violations, warnings }) => ({ file, violations, warnings })) }, null, 2));
  } else {
    const lines = [];
    for (const r of results) for (const v of r.violations) lines.push(`${r.file}:${v.line}  ${v.rule}  ${v.msg}`);
    for (const r of results) for (const v of r.warnings ?? []) lines.push(`${r.file}:${v.line}  ${v.rule}  (warning) ${v.msg}`);
    const byRule = {};
    for (const r of results) for (const v of r.violations) byRule[v.rule] = (byRule[v.rule] || 0) + 1;
    const dirty = results.filter((r) => r.violations.length).length;
    lines.push(`\nui-contract-lint: ${total} violation(s) in ${dirty} of ${results.length} file(s)${STRICT ? " [strict]" : ""}`
      + (warnTotal ? ` · ${warnTotal} warning(s), not counted` : ""));
    for (const [k, v] of Object.entries(byRule).sort((a, b) => b[1] - a[1])) lines.push(`  ${String(v).padStart(5)}  ${k}`);
    out(lines.join("\n"));
  }
  process.exit(STRICT && total > 0 ? 1 : 0);
}

// Run as a script (not when the selftest imports it). Node resolves the main module through realpath, so
// compare real paths: a symlinked checkout must still run main() rather than exit 0 having linted nothing.
const realOr = (p) => { try { return fs.realpathSync(p); } catch { return path.resolve(p); } };
if (process.argv[1] && realOr(process.argv[1]) === realOr(fileURLToPath(import.meta.url))) await main();
