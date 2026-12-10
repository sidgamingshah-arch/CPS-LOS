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
 * equivalent.
 *
 * In --strict mode an owned file also fails when its inline-style count rises above
 * scripts/inline-style-baseline.json (critic correction 30). The checks are regex-based over the
 * source with comments blanked out, so they are fast and dependency-free; they aim to catch the
 * contract's named defects, not to be a type checker.
 */
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.resolve(HERE, "..");
const SRC = path.join(FRONTEND, "src");
const BASELINE = path.join(HERE, "inline-style-baseline.json");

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

/* ------------------------------------------------------------------ file set */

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

/* ------------------------------------------------------------------ comment blanking */

/**
 * Returns the source with every comment's CONTENT replaced by spaces (newlines kept), so positions
 * and line numbers are unchanged. Tracks strings, template literals (with ${} nesting) and regex
 * literals so a `//` inside them is not mistaken for a comment.
 */
function blankComments(src) {
  const out = src.split("");
  const n = src.length;
  let i = 0;
  const tplStack = []; // brace depth at which each open template's ${ began
  let braceDepth = 0;
  let prevSig = ""; // previous significant char (for regex detection)
  const blank = (a, b) => { for (let k = a; k < b; k++) if (out[k] !== "\n") out[k] = " "; };
  const regexAllowedAfter = (ch) => ch === "" || "(,=:[!&|?{};+-%~^".includes(ch);
  while (i < n) {
    const c = src[i], d = src[i + 1];
    if (c === "/" && d === "/") { const e = src.indexOf("\n", i); const end = e < 0 ? n : e; blank(i, end); i = end; continue; }
    if (c === "/" && d === "*") { const e = src.indexOf("*/", i + 2); const end = e < 0 ? n : e + 2; blank(i, end); i = end; continue; }
    if (c === "'" || c === '"') {
      let j = i + 1;
      while (j < n && src[j] !== c && src[j] !== "\n") { if (src[j] === "\\") j++; j++; }
      i = j + 1; prevSig = c; continue;
    }
    if (c === "`") { i = scanTemplate(i + 1); prevSig = "`"; continue; }
    if (c === "/" && regexAllowedAfter(prevSig)) {
      let j = i + 1, inClass = false;
      while (j < n && src[j] !== "\n") {
        if (src[j] === "\\") { j += 2; continue; }
        if (src[j] === "[") inClass = true;
        else if (src[j] === "]") inClass = false;
        else if (src[j] === "/" && !inClass) break;
        j++;
      }
      if (j < n && src[j] === "/") { j++; while (/[a-z]/i.test(src[j] || "")) j++; i = j; prevSig = "/"; continue; }
    }
    if (c === "{") braceDepth++;
    if (c === "}") {
      if (tplStack.length && tplStack[tplStack.length - 1] === braceDepth) {
        tplStack.pop(); braceDepth--; i = scanTemplate(i + 1); prevSig = "`"; continue;
      }
      braceDepth--;
    }
    if (!/\s/.test(c)) prevSig = /[\w$)\].]/.test(c) ? "a" : c;
    i++;
  }
  function scanTemplate(j) {
    while (j < n) {
      if (src[j] === "\\") { j += 2; continue; }
      if (src[j] === "`") return j + 1;
      if (src[j] === "$" && src[j + 1] === "{") { braceDepth++; tplStack.push(braceDepth); return j + 2; }
      j++;
    }
    return j;
  }
  return out.join("");
}

/* ------------------------------------------------------------------ helpers */

function lineStarts(s) { const a = [0]; for (let i = 0; i < s.length; i++) if (s[i] === "\n") a.push(i + 1); return a; }
function lineOf(starts, idx) { let lo = 0, hi = starts.length - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (starts[m] <= idx) lo = m; else hi = m - 1; } return lo + 1; }

/** The JSX opening tag starting at idx (`<Name … >` / `/>`), braces and strings respected. */
function openingTag(code, idx) {
  let depth = 0, i = idx + 1, q = null;
  while (i < code.length) {
    const c = code[i];
    if (q) { if (c === "\\") { i += 2; continue; } if (c === q) q = null; i++; continue; }
    if (c === '"' || c === "'" || c === "`") { q = c; i++; continue; }
    if (c === "{") depth++;
    else if (c === "}") depth--;
    else if (c === ">" && depth === 0) return code.slice(idx, i + 1);
    i++;
  }
  return code.slice(idx, Math.min(code.length, idx + 400));
}
/** The value text of a JSX attribute `name={…}` inside a tag. */
function attrExpr(tag, name) {
  const m = new RegExp(`\\b${name}=\\{`).exec(tag);
  if (!m) return null;
  let depth = 1, i = m.index + m[0].length, start = i;
  while (i < tag.length && depth > 0) { if (tag[i] === "{") depth++; else if (tag[i] === "}") depth--; i++; }
  return tag.slice(start, i - 1);
}
const hasAttr = (tag, name) => new RegExp(`\\s${name}(=|\\s|/?>)`).test(tag);
/**
 * A JSX attribute's value inside a tag → {kind: "str", value, at} for name="x" / name={"x"} /
 * name={'x'}, {kind: "expr", value, at} for name={…}, {kind: "bool", at} for a bare name (shorthand
 * true), else null. `at` is the attribute's offset inside the tag (so a violation is reported on the
 * attribute's own line, where a multi-line tag's allow comment sits).
 */
function attrValue(tag, name) {
  const re = new RegExp(`(\\s)${name}(?=[\\s=/>])`, "g");
  let m;
  while ((m = re.exec(tag))) {
    const at = m.index + 1;
    let i = at + name.length;
    while (/\s/.test(tag[i] || "")) i++;
    if (tag[i] !== "=") return { kind: "bool", at };
    i++;
    while (/\s/.test(tag[i] || "")) i++;
    const q = tag[i];
    if (q === '"' || q === "'") { const e = tag.indexOf(q, i + 1); return { kind: "str", value: tag.slice(i + 1, e < 0 ? undefined : e), at }; }
    if (q === "{") {
      let depth = 1, j = i + 1;
      while (j < tag.length && depth > 0) { if (tag[j] === "{") depth++; else if (tag[j] === "}") depth--; j++; }
      const expr = tag.slice(i + 1, j - 1).trim();
      const lit = /^(["'`])([^"'`]*)\1$/.exec(expr);
      return lit ? { kind: "str", value: lit[2], at } : { kind: "expr", value: expr, at };
    }
    return null;
  }
  return null;
}
/**
 * The string literals an expression can RESOLVE to (`c ? "primary" : "ghost"` → ["primary", "ghost"]).
 * A literal that is a comparison operand (`x.status === "NOTED" ? …`) is not a result, so it is skipped.
 */
const stringsIn = (expr) => {
  const e = String(expr);
  return [...e.matchAll(/(["'`])([^"'`$\n]*)\1/g)]
    .filter((x) => !/[=!]==?\s*$/.test(e.slice(0, x.index)) && !/^\s*[=!]==?/.test(e.slice(x.index + x[0].length)))
    .map((x) => x[2]);
};
/** The `{…}` object-literal body bound to `name` in the file (const|let|var name[: T] = {…}), or null. */
function objectBody(code, name) {
  const re = new RegExp(`\\b(?:const|let|var)\\s+${name}\\b[^=;\\n]*=\\s*(?:\\(\\s*)?\\{`, "g");
  const m = re.exec(code);
  if (!m) return null;
  let depth = 1, i = m.index + m[0].length;
  const start = i - 1;
  while (i < code.length && depth > 0) { if (code[i] === "{") depth++; else if (code[i] === "}") depth--; i++; }
  return code.slice(start, i);
}
/** A one-level member `S.box` inside an object body → the `box: {…}` sub-object (else the whole body). */
function memberBody(body, member) {
  if (!body || !member) return body;
  const m = new RegExp(`\\b${member}\\s*:\\s*\\{`).exec(body);
  if (!m) return body;
  let depth = 1, i = m.index + m[0].length;
  const start = i - 1;
  while (i < body.length && depth > 0) { if (body[i] === "{") depth++; else if (body[i] === "}") depth--; i++; }
  return body.slice(start, i);
}
const COLOUR = /#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|var\(--/;

const ACTORS = [
  "demo.user", "rm.user", "analyst.user", "credit.officer", "credit.committee", "compliance.officer",
  "credit.ops", "treasury.ops", "loan.ops", "loan.checker", "cad.maker", "lie.engineer", "portfolio.manager",
  "cro", "policy.officer", "model.risk.officer", "cad.officer", "config.admin", "config.checker", "risk.analyst",
];
const ACTOR_RE = new RegExp(`["'\`](${ACTORS.filter((a) => a.includes(".")).map((a) => a.replace(/\./g, "\\.")).join("|")})["'\`]`, "g");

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
const CANNED_KEYED = /\b(note|reason|comment|rationale|docRef|evidenceRef|evidence|narrative|purpose|justification)\s*:\s*["'`](ok|manual|extension|rejected|drawdown|approved|done)["'`]/g;
const ATTEST_TRUE = /\b(processingFeeAmortised|lienMarked|cashMarginCaptured)\s*:\s*true\b/g;

/* ------------------------------------------------------------------ routed files (one-page-header) */

function routedFiles() {
  const app = path.join(SRC, "App.tsx");
  if (!fs.existsSync(app)) return new Set();
  const s = fs.readFileSync(app, "utf8");
  const imports = new Map();
  for (const m of s.matchAll(/import\s+(\w+)\s+from\s+"\.\/pages\/(\w+)"/g)) imports.set(m[1], `src/pages/${m[2]}.tsx`);
  // A page loaded on first use: `const X = lazy(() => import("./pages/Y"))` (App.tsx, plan wave W0).
  for (const m of s.matchAll(/const\s+(\w+)\s*=\s*(?:React\.)?lazy\(\s*\(\)\s*=>\s*import\(\s*"\.\/pages\/(\w+)"\s*\)\s*\)/g)) imports.set(m[1], `src/pages/${m[2]}.tsx`);
  const out = new Set();
  const block = /const ROUTES\b[\s\S]*?=\s*\{\s*\n([\s\S]*?)\n\};/.exec(s);
  if (block) for (const m of block[1].matchAll(/<(\w+)\b/g)) if (imports.has(m[1])) out.add(imports.get(m[1]));
  for (const m of s.matchAll(/<(DealWorkspace)\b/g)) if (imports.has(m[1])) out.add(imports.get(m[1]));
  out.delete("src/pages/Portal.tsx"); // the external portal renders its own shell, not a PageHeader
  return out;
}
const ROUTED = routedFiles();

/* ------------------------------------------------------------------ rules */

const RULES = {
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

/* ------------------------------------------------------------------ case navigator (journey-place, nba-no-write) */

/** The files the Next action / case state live in: they never write (§7.3). */
const NBA_FILES = /^src\/(case-frame\.tsx|case-next-action\.tsx|case-state\.ts|case-rules\.ts|pages\/hub-[\w-]+\.tsx|pages\/DecisionBrief\.tsx)$/;

/**
 * journey-place: the registry keys of screens.ts (parsed, like e2e_common) against case-stages.ts (loaded
 * directly: it has no imports, so node strips its types). Returns violations as {line, msg} for the file
 * being linted (case-stages.ts or screens.ts); [] for any other file.
 */
let journeyCache = null;
async function journeyProblems() {
  if (journeyCache) return journeyCache;
  const out = [];
  try {
    const src = fs.readFileSync(path.join(SRC, "screens.ts"), "utf8");
    const reg = [];
    const re = /\bS\(\s*"([\w-]+)",\s*"([^"]+)",\s*"([^"]+)",\s*(\w+),\s*"([\w-]+)",[\s\S]*?\)(?=,\s*\n)/g;
    for (let m; (m = re.exec(src));) reg.push({ key: m[1], group: m[3] });
    process.removeAllListeners("warning");
    const S = await import(path.join(SRC, "case-stages.ts"));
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
  } catch (e) {
    out.push(`case-stages.ts could not be loaded (${String(e?.message ?? e).slice(0, 160)})`);
  }
  journeyCache = out;
  return out;
}
const JOURNEY_PROBLEMS = (fileArgs.length === 0 || fileArgs.some((f) => /(^|\/)(case-stages|screens)\.ts$/.test(f))) ? await journeyProblems() : [];

/**
 * workbench-place: the registry keys of screens.ts (parsed, like journey-place) against workbenches.ts and
 * case-stages.ts (loaded directly: neither has imports). Every nav screen except the keys workbenches.ts names
 * OUTSIDE_WORKBENCHES (Credit Intel; the shell routes are not nav) is a tab of exactly one workbench; every tab is a
 * nav registry key and never a retired hub; every workbench has a tab, a unique `wb-` key and a declared tier. The
 * EMBED notion: a stage's embed never counts as a home; every embed names a key whose home workbench exists (and is
 * not one of the stage's own); a stage's tabs are exactly its workbenches' tabs plus its embeds.
 */
async function workbenchProblems() {
  const out = [];
  try {
    const src = fs.readFileSync(path.join(SRC, "screens.ts"), "utf8");
    const reg = new Map();
    const re = /\bS\(\s*"([\w-]+)",\s*"([^"]+)",\s*"([^"]+)",\s*(\w+),\s*"([\w-]+)",[\s\S]*?\)(?=,\s*\n)/g;
    for (let m; (m = re.exec(src));) reg.set(m[1], { key: m[1], group: m[3], nav: !/nav:\s*false/.test(m[0]) });
    process.removeAllListeners("warning");
    const W = await import(path.join(SRC, "workbenches.ts"));
    const S = await import(path.join(SRC, "case-stages.ts"));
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
  } catch (e) {
    out.push(`workbenches.ts could not be loaded (${String(e?.message ?? e).slice(0, 160)})`);
  }
  return out;
}
const WORKBENCH_PROBLEMS = (fileArgs.length === 0 || fileArgs.some((f) => /(^|\/)(workbenches|screens)\.ts$/.test(f))) ? await workbenchProblems() : [];
/**
 * WARNINGS — reported, never counted in the violation total and never failing --strict. A nudge toward a
 * contract rule whose detection is too loose to fail a build on.
 */
const WARN_RULES = {
  "gate-consequence": "a GateButton on a credit-consequential action states no consequence= / nextOwner= (§7.2a) — a ui.tsx default may cover its dialog today; state it at the call site",
};
const ALIASES = { "optional-read": "no-swallowed-read", "ai-badge": "ai-badge-needs-reason", "inline-color": "no-inline-colour" };
const canonRule = (r) => (RULES[r] || WARN_RULES[r] ? r : RULES[`no-${r}`] ? `no-${r}` : ALIASES[r] ?? r);

function lintFile(abs) {
  const raw = fs.readFileSync(abs, "utf8");
  const code = blankComments(raw);
  const starts = lineStarts(raw);
  const lines = raw.split("\n");
  const file = rel(abs);
  const isTsx = abs.endsWith(".tsx");
  const found = [];

  // allow comments: line → Set(rules). A comment applies to its own line and the line after it.
  const allows = new Map();
  lines.forEach((ln, i) => {
    for (const m of ln.matchAll(/ui-contract:\s*allow\s+([\w-]+(?:\s*,\s*[\w-]+)*)\s*(?:(—|--|-|–)\s*(.*?))?\s*(\*\/\}?|$)/g)) {
      const reason = (m[3] || "").replace(/\*\/\}?\s*$/, "").trim();
      if (!reason) found.push({ line: i + 1, rule: "allow-needs-reason", msg: RULES["allow-needs-reason"] });
      for (const r of m[1].split(",").map((x) => canonRule(x.trim()))) {
        for (const L of [i + 1, i + 2]) { if (!allows.has(L)) allows.set(L, new Set()); allows.get(L).add(r); }
      }
    }
    // The colon form, as the §8A contract writes it: `// ui-contract-allow no-raw-json: <reason>`.
    for (const m of ln.matchAll(/ui-contract-allow\s+([\w-]+)\s*(?::\s*(.*?))?\s*(\*\/\}?|$)/g)) {
      const reason = (m[2] || "").replace(/\*\/\}?\s*$/, "").trim();
      if (!reason) found.push({ line: i + 1, rule: "allow-needs-reason", msg: RULES["allow-needs-reason"] });
      const r = canonRule(m[1].trim());
      for (const L of [i + 1, i + 2]) { if (!allows.has(L)) allows.set(L, new Set()); allows.get(L).add(r); }
    }
  });
  const add = (idx, rule, extra = "") => {
    const line = lineOf(starts, idx);
    if (allows.get(line)?.has(rule)) return;
    found.push({ line, rule, msg: RULES[rule] + (extra ? ` (${extra})` : "") });
  };
  const each = (re, fn) => { re.lastIndex = 0; let m; while ((m = re.exec(code))) fn(m); };
  /** Report at `idx`, unless an allow for the rule sits on the line (or the line above) of ANY of `alsoAt`. */
  const addAny = (idx, alsoAt, rule, extra = "") => {
    for (const j of alsoAt) if (allows.get(lineOf(starts, j))?.has(rule)) return;
    add(idx, rule, extra);
  };

  // ---- native dialogs
  const declaresConfirm = /\b(const|let|var)\s+confirm\b|\bconfirm\s*[,}]\s*[^=]*=\s*use/.test(code);
  each(/\bwindow\.(prompt|confirm|alert)\s*\(/g, (m) => add(m.index, "no-native-dialog", m[1]));
  each(/(^|[^.\w$])(prompt|alert)\(/g, (m) => add(m.index + m[1].length, "no-native-dialog", m[2]));
  if (!declaresConfirm) each(/(^|[^.\w$])confirm\(/g, (m) => add(m.index + m[1].length, "no-native-dialog", "confirm"));

  if (isTsx) {
    // ---- AI tint / AiBadge / err badge
    // kind="ai" AND any "ai" string inside a kind={…} expression (`kind={x ? "ok" : "ai"}` — the
    // conditional DRAFT-purple defects the contract names), on Badge / GateButton / Button.
    each(/<(Badge|GateButton|Button)\b/g, (m) => {
      const tag = openingTag(code, m.index);
      const k = attrValue(tag, "kind");
      if (!k) return;
      if ((k.kind === "str" && k.value === "ai") || (k.kind === "expr" && stringsIn(k.value).includes("ai"))) {
        addAny(m.index + k.at, [m.index], "no-ai-tint", k.kind === "str" ? `${m[1]} kind="ai"` : `${m[1]} kind={${k.value.slice(0, 50)}} can resolve to "ai"`);
      }
    });
    each(/var\(--ai(-soft)?\)/g, (m) => add(m.index, "no-ai-tint", "var(--ai)"));
    each(/<AiBadge\b/g, (m) => add(m.index, "ai-badge-needs-reason"));
    each(/<Badge\b[^>]*\bkind=(["'])err\1/g, (m) => add(m.index, "no-badge-err"));
    each(/\bkind=\{[^}]*["']err["'][^}]*\}/g, (m) => add(m.index, "no-badge-err"));

    // ---- AI lane declarations render an AiBadge exactly like <AiBadge> does, so they need the same
    // stated reason: lane="ai" / advisoryLane="ai" (laneLabel then names the chip), a CONDITIONAL
    // lane that can resolve to "ai" (it re-derives a flag the object already carries — pass it as
    // modelDrafted), and a literal modelDrafted={true} / bare modelDrafted on any component.
    each(/<([A-Z][\w.]*)\b/g, (m) => {
      const tag = openingTag(code, m.index);
      for (const name of ["lane", "advisoryLane"]) {
        const v = attrValue(tag, name);
        if (!v) continue;
        if (v.kind === "str" && v.value === "ai") addAny(m.index + v.at, [m.index], "ai-badge-needs-reason", `<${m[1]} ${name}="ai">${hasAttr(tag, "laneLabel") ? " with laneLabel" : ""}`);
        else if (v.kind === "expr" && stringsIn(v.value).includes("ai")) addAny(m.index + v.at, [m.index], "ai-badge-needs-reason", `<${m[1]} ${name}={${v.value.slice(0, 50)}}> — a conditional AI lane; pass the object's flag as modelDrafted`);
      }
      const md = attrValue(tag, "modelDrafted");
      if (md && (md.kind === "bool" || (md.kind === "expr" && md.value === "true"))) {
        addAny(m.index + md.at, [m.index], "ai-badge-needs-reason", `<${m[1]} modelDrafted={true}> — a literal, not the object's flag`);
      }
    });

    // ---- lanes
    each(/<GovFlow\b/g, (m) => {
      const tag = openingTag(code, m.index);
      if (/\blane=\{?\s*["']deterministic["']/.test(tag)) add(m.index, "govflow-lane", "lane=\"deterministic\" is deprecated — use lane=\"det\"");
      else if (!hasAttr(tag, "lane") && !hasAttr(tag, "modelDrafted")) add(m.index, "govflow-lane");
    });
    each(/<GovSplit\b/g, (m) => {
      const tag = openingTag(code, m.index);
      if (!hasAttr(tag, "modelDrafted") && !hasAttr(tag, "advisoryLane")) add(m.index, "govsplit-lane");
      else if (/\badvisoryLane=\{?\s*["']deterministic["']/.test(tag)) add(m.index, "govsplit-lane", "advisoryLane=\"deterministic\" is deprecated — use \"det\"");
    });

    // ---- inline colour
    each(/style=\{\{/g, (m) => {
      let depth = 2, i = m.index + m[0].length;
      while (i < code.length && depth > 0) { if (code[i] === "{") depth++; else if (code[i] === "}") depth--; i++; }
      const body = code.slice(m.index, i);
      if (COLOUR.test(body)) { add(m.index, "no-inline-colour"); return; }
      // a spread style object: style={{ ...S, … }} / style={{ ...S.box }}
      for (const sp of body.matchAll(/\.\.\.\s*([A-Za-z_$][\w$]*)(?:\.([A-Za-z_$][\w$]*))?/g)) {
        if (COLOUR.test(memberBody(objectBody(code, sp[1]), sp[2]) ?? "")) { add(m.index, "no-inline-colour", `spread style object ${sp[0].slice(3)}`); return; }
      }
    });
    // a style object passed by name: style={S} / style={S.box} / style={c ? A : B}
    each(/\bstyle=\{(?!\{)/g, (m) => {
      let depth = 1, i = m.index + m[0].length;
      while (i < code.length && depth > 0) { if (code[i] === "{") depth++; else if (code[i] === "}") depth--; i++; }
      const expr = code.slice(m.index + m[0].length, i - 1);
      for (const id of expr.matchAll(/(?<![\w$.])([A-Za-z_$][\w$]*)(?:\.([A-Za-z_$][\w$]*))?/g)) {
        if (["undefined", "null", "true", "false"].includes(id[1])) continue;
        if (COLOUR.test(memberBody(objectBody(code, id[1]), id[2]) ?? "")) { add(m.index, "no-inline-colour", `style object ${id[0]}`); return; }
      }
    });

    // ---- classes
    each(/className=(?:"([^"]*)"|\{`([^`]*)`\}|\{"([^"]*)"\})/g, (m) => {
      const cls = (m[1] ?? m[2] ?? m[3] ?? "").replace(/\$\{[^}]*\}/g, " ");
      const toks = cls.split(/\s+/).filter(Boolean);
      for (const t of toks) {
        if (BANNED_CLASSES.has(t)) {
          if (t === "gov-banner") add(m.index, "no-gov-banner");
          else add(m.index, "no-undefined-class", `.${t} — ${BANNED_CLASSES.get(t)}`);
        }
      }
      if (toks.includes("err") && !toks.some((t) => ["alert", "toast", "badge", "notice"].includes(t))) add(m.index, "no-undefined-class", ".err — use ErrorState / Notice kind=\"err\"");
      if (toks.includes("rowlink") && toks.some((t) => t === "active" || t === "selected")) add(m.index, "no-undefined-class", ".rowlink.active/.selected — use rowClassName → is-selected");
      if (toks.length === 1 && toks[0] === "label") add(m.index, "no-undefined-class", ".label outside a Stat — use KeyValue");
    });
    each(/<(p|td|div)\b[^>]*className="prov"/g, (m) => add(m.index, "no-undefined-class", `${m[1]}.prov — use Notice / SourceBadge`));

    // ---- raw form controls / tables / html
    each(/<select\b/g, (m) => add(m.index, "no-raw-select"));
    each(/\btype=["'](date|datetime-local|month)["']/g, (m) => add(m.index, "no-native-date"));
    each(/\btype=["']file["']/g, (m) => add(m.index, "no-raw-file-input"));
    each(/<table\b/g, (m) => add(m.index, "no-raw-table"));
    each(/dangerouslySetInnerHTML/g, (m) => add(m.index, "no-html-injection", "dangerouslySetInnerHTML"));
    each(/\bsrcDoc=/g, (m) => add(m.index, "no-html-injection", "srcDoc outside DocumentFrame"));

    // ---- toasts, headers, banners, buttons
    each(/<Toast\b/g, (m) => add(m.index, "no-local-toast"));
    each(/<(Button|GateButton)\b/g, (m) => {
      const tag = openingTag(code, m.index);
      const k = attrValue(tag, "kind");
      if (!k || k.kind === "bool") return;
      const kinds = k.kind === "str" ? [k.value] : stringsIn(k.value);
      const bad = kinds.filter((x) => !["", "ghost", "subtle", "danger"].includes(x));
      if (bad.length) addAny(m.index + k.at, [m.index], "button-kinds", k.kind === "str" ? `kind="${bad[0]}"` : `kind={…} can be "${bad.join('", "')}"`);
    });
    const headers = [...code.matchAll(/<PageHeader\b/g)];
    if (ROUTED.has(file) && headers.length !== 1) add(headers[1]?.index ?? 0, "one-page-header", `found ${headers.length}`);
    for (const h of headers) {
      const tag = openingTag(code, h.index);
      const actions = attrExpr(tag, "actions");
      if (actions) {
        let primaries = 0;
        for (const b of actions.matchAll(/<(Button|GateButton)\b/g)) {
          const bt = openingTag(actions, b.index);
          const k = /\bkind=(?:"([^"]*)"|\{\s*"([^"]*)"\s*\})/.exec(bt);
          if (!k || (k[1] ?? k[2]) === "") primaries++;
        }
        if (primaries > 2) add(h.index, "header-actions", `${primaries} default-kind buttons`);
      }
    }
  }

  // ---- no raw JSON on screen (§8A; ts + tsx). JSON.stringify( is a violation unless its line, or the
  // line above, is plainly NOT a read view: a request body / header, browser storage, a Blob / download,
  // a hook dependency or a cache key (an identifier ending in Key, or inside a [deps] array), a deep
  // clone JSON.parse(JSON.stringify(…)), a deep-equality comparison, or a raw-JSON editor's own state
  // (a set*Raw*( setter / a [raw…, setRaw…] = useState initialiser). Anything else needs
  // `// ui-contract-allow no-raw-json: <reason>` (or the usual `ui-contract: allow raw-json — <reason>`).
  const codeLines = code.split("\n");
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
  each(/\bJSON\.stringify\s*\(/g, (m) => {
    const L = lineOf(starts, m.index);
    if ([codeLines[L - 1] || "", codeLines[L - 2] || ""].some((ln) => JSON_OK.some((re) => re.test(ln)))) return;
    add(m.index, "no-raw-json", "JSON.stringify(");
  });
  if (isTsx) {
    // A <pre> whose children are anything but literal text or a plain string variable known to hold
    // prose (draft, body, commentary, excerpt, narrative, preview … / x.preview.join("\n")) is a dump.
    const PROSE = /^(text|draft|body|content|commentary|narrative|summary|message|note|notes|prose|markdown|md|excerpt|rewritten|translated|translation|letter|memo|comment|rationale|description|log|logs|output|transcript|preview|snippet|quote|paragraph|template)$|(Text|Draft|Body|Content|Commentary|Narrative|Summary|Message|Note|Notes|Excerpt|Letter|Memo|Comment|Rationale|Description|Log|Transcript|Preview|Snippet|Quote|Markdown)$/;
    const PROSE_EXPR = /^([A-Za-z_$][\w$]*(?:\??\.[A-Za-z_$][\w$]*)*)(?:\.join\(\s*(?:"[^"]*"|'[^']*')\s*\))?(?:\s*(?:\?\?|\|\|)\s*(?:"[^"]*"|'[^']*'|``))?$/;
    each(/<pre\b/g, (m) => {
      const tag = openingTag(code, m.index);
      if (tag.endsWith("/>")) return;
      const from = m.index + tag.length;
      const close = code.indexOf("</pre>", from);
      const kids = code.slice(from, close < 0 ? from : close);
      for (let i = 0; i < kids.length; i++) {
        if (kids[i] !== "{") continue;
        let depth = 1, j = i + 1;
        while (j < kids.length && depth > 0) { if (kids[j] === "{") depth++; else if (kids[j] === "}") depth--; j++; }
        const expr = kids.slice(i + 1, j - 1).trim();
        i = j - 1;
        if (!expr || /JSON\.stringify/.test(expr)) continue;   // empty / comment, or already reported above
        const pm = PROSE_EXPR.exec(expr);
        const last = pm ? pm[1].split(/\??\./).pop() : null;
        if (!last || !PROSE.test(last)) { add(m.index, "no-raw-json", `<pre> child {${expr.slice(0, 50)}} is not a prose string`); return; }
      }
    });
  }

  // ---- case navigator: journey-place (reported on case-stages.ts, else on screens.ts) and nba-no-write
  const journeyHost = files.some((f) => rel(f) === "src/case-stages.ts") ? "src/case-stages.ts" : "src/screens.ts";
  if (file === journeyHost) for (const p of JOURNEY_PROBLEMS) found.push({ line: 1, rule: "journey-place", msg: `${RULES["journey-place"]} — ${p}` });
  // ---- workbenches: workbench-place (reported on workbenches.ts, else on screens.ts)
  const workbenchHost = files.some((f) => rel(f) === "src/workbenches.ts") ? "src/workbenches.ts" : "src/screens.ts";
  if (file === workbenchHost) for (const p of WORKBENCH_PROBLEMS) found.push({ line: 1, rule: "workbench-place", msg: `${RULES["workbench-place"]} — ${p}` });
  if (NBA_FILES.test(file)) {
    each(/\buseAction\s*\(/g, (m) => add(m.index, "nba-no-write", "useAction("));
    each(/\buseConfirm\s*\(/g, (m) => add(m.index, "nba-no-write", "useConfirm("));
    each(/<GateButton\b/g, (m) => add(m.index, "nba-no-write", "<GateButton"));
    each(/["'`](POST|PUT|PATCH|DELETE)["'`]/g, (m) => add(m.index, "nba-no-write", `"${m[1]}" literal`));
    each(/[(,]\s*(ctx\.actor|useApp\(\)\.actor)\s*[,)]/g, (m) => add(m.index, "nba-no-write", `${m[1]} as a call argument`));
    // an actor destructured from useApp() passed as a call argument
    if (/\b(?:const|let|var)\s*\{[^}]*\bactor\b[^}]*\}\s*=\s*useApp\(\s*\)/.test(code)) {
      each(/[(,]\s*actor\s*[,)]/g, (m) => add(m.index, "nba-no-write", "the acting identity (actor from useApp()) as a call argument"));
    }
  }

  // ---- reads, actors, payloads, refs (ts + tsx)
  each(/\.catch\(\s*\(\s*\w*\s*\)\s*=>\s*(null|undefined|\[\]|\(\{\}\)|""|''|0|false|\(\s*\[\]\s*as[^)]*\)|\[\]\s*as\s+[\w[\]<>]+)\s*\)/g,
    (m) => add(m.index, "no-swallowed-read", `.catch(() => ${m[1]})`));
  each(/\.catch\(\s*\(\s*\w*\s*\)\s*=>\s*\{\s*\}\s*\)/g, (m) => add(m.index, "no-swallowed-read", ".catch(() => {})"));
  if (!/src\/(pages\/Login\.tsx|app-context\.tsx)$/.test(file)) {
    each(ACTOR_RE, (m) => add(m.index, "no-fabricated-actor", m[1]));
    each(/\bACTORS\b/g, (m) => add(m.index, "no-fabricated-actor", "ACTORS"));
  }
  for (const c of CANNED) {
    const re = new RegExp(`["'\`][^"'\`\\n]*\\b${c.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b[^"'\`\\n]*["'\`]`, "g");
    each(re, (m) => add(m.index, "no-canned-payload", c));
  }
  each(CANNED_KEYED, (m) => add(m.index, "no-canned-payload", `${m[1]}: "${m[2]}"`));
  each(ATTEST_TRUE, (m) => add(m.index, "no-canned-payload", `${m[1]}: true (attestations are ticked by the human)`));
  each(/name:\s*["'`]\w*amount\w*["'`][^}]*\binitial\s*:/gi, (m) => add(m.index, "no-canned-payload", "prefilled amount in a useConfirm field"));
  each(/\bnav\(\s*["'`][\w-]+["'`]\s*,\s*["'`](all|[a-z_]+:)/gi, (m) => add(m.index, "no-filter-in-ref"));
  // The active deal under any name it is read by: ctx.ref / useApp().ref, the conventional ctxRef,
  // a destructured `const { ref } = useApp()` / `{ ref: alias }`, and `<x>.ref` for `const x = useApp()`.
  const refNames = new Set(["ctxRef", "ctx\\.ref", "useApp\\(\\)\\.ref"]);
  for (const d of code.matchAll(/\b(?:const|let|var)\s*\{([^}]*)\}\s*=\s*useApp\(\s*\)/g)) {
    for (const part of d[1].split(",")) {
      const pm = /^\s*ref\s*(?::\s*([A-Za-z_$][\w$]*))?\s*(?:=[^,]*)?$/.exec(part);
      if (pm) refNames.add(pm[1] ?? "ref");
    }
  }
  for (const d of code.matchAll(/\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*useApp\(\s*\)/g)) refNames.add(`${d[1]}\\.ref`);
  const refAlt = [...refNames].join("|");
  each(new RegExp(`\\buseState\\b[^(]*\\(\\s*(\\(\\)\\s*=>\\s*)?(${refAlt})\\b(?!\\s*:)`, "g"), (m) => add(m.index, "no-local-ref-state", m[2].replace(/\\/g, "")));

  // ---- gate-consequence (WARNING only, tsx): a GateButton whose click posts a credit-consequential write,
  // or whose label names one, should say what it records and who acts next (§7.2a).
  const warnings = [];
  if (isTsx && (!ONLY.length || ONLY.includes("gate-consequence"))) {
    const CREDIT_CALL = /\b(?:decision\.(?:route|decide)|origination\.confirmSpread|risk\.confirmRating|cad\.(?:complete|limitRelease)|disbursement\.(?:authorize|release))\s*\(/;
    const CREDIT_LABEL = /^(?:Confirm spread|Confirm rating|Approve score|Route for approval|Re-route|Complete checklist|Trigger limit release)\s*…?$/;
    // A generic label ("Authorize…", "Release…", "Complete…") counts only in a file that posts that write.
    const LABEL_BY_CALL = [
      [/\bdisbursement\.authorize\s*\(/, /^Authorize/], [/\bdisbursement\.release\s*\(/, /^Release/],
      [/\bcad\.complete\s*\(/, /^Complete/], [/\bcad\.limitRelease\s*\(/, /release/i],
    ].filter(([call]) => call.test(code)).map(([, lbl]) => lbl);
    for (const m of code.matchAll(/<GateButton\b/g)) {
      // the opening tag ends at the first ">" outside braces / strings that is not part of "=>"
      let i = m.index + m[0].length, depth = 0, q = null;
      for (; i < code.length; i++) {
        const ch = code[i];
        if (q) { if (ch === "\\") i++; else if (ch === q) q = null; continue; }
        if (ch === '"' || ch === "'" || ch === "`") q = ch;
        else if (ch === "{") depth++;
        else if (ch === "}") depth--;
        else if (ch === ">" && depth === 0 && code[i - 1] !== "=") break;
      }
      const tag = code.slice(m.index, i);
      if (/\b(?:consequence|nextOwner)=/.test(tag) || tag.endsWith("/")) continue;
      const close = code.indexOf("</GateButton>", i);
      const inner = close > i ? code.slice(i + 1, close).trim() : "";
      const label = /[{}<`]/.test(inner) ? "" : inner;   // a computed label is not read
      if (CREDIT_CALL.test(tag) || CREDIT_LABEL.test(label) || (label && LABEL_BY_CALL.some((re) => re.test(label)))) {
        const line = lineOf(starts, m.index);
        if (!allows.get(line)?.has("gate-consequence")) {
          warnings.push({ line, rule: "gate-consequence", msg: WARN_RULES["gate-consequence"] + (label ? ` ("${label}")` : "") });
        }
      }
    }
  }

  return { file, abs, warnings, violations: found.filter((v) => !ONLY.length || ONLY.includes(v.rule)).sort((a, b) => a.line - b.line) };
}

/* ------------------------------------------------------------------ inline styles */

function inlineCount(abs) {
  const code = blankComments(fs.readFileSync(abs, "utf8"));
  return (code.match(/\bstyle=\{/g) || []).length;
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

/* ------------------------------------------------------------------ run */

const results = files.map(lintFile);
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
