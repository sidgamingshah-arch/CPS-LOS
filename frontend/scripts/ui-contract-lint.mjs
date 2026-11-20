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
  ["gov-banner", "use PageHeader (variant='banner' only on risklab / pricinglab / cockpit)"],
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
  "no-ai-tint": "Badge kind=\"ai\" / var(--ai) on a non-AI thing — AI purple only through ProvenanceBadge",
  "ai-badge-needs-reason": "<AiBadge> needs `allow ai-badge — <reason>`; use ProvenanceBadge driven by the object's flag",
  "govflow-lane": "<GovFlow> must pass lane=\"ai|det|human|source\" or modelDrafted (\"deterministic\" is deprecated)",
  "govsplit-lane": "<GovSplit> must pass modelDrafted or advisoryLane",
  "no-badge-err": "Badge kind=\"err\" has no style — use StatusChip / kind=\"bad\"",
  "no-inline-colour": "colour in an inline style (hex / rgb / hsl / var(--…)) — use tokens and classes",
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
  "button-kinds": "Button kind must be default, ghost, subtle or danger",
  "header-actions": "at most two default-kind Buttons in the PageHeader actions slot (§1.6)",
  "allow-needs-reason": "an allow comment must state its reason after a dash",
  "inline-style-count": "inline-style count rose above scripts/inline-style-baseline.json",
};
const ALIASES = { "optional-read": "no-swallowed-read", "ai-badge": "ai-badge-needs-reason", "inline-color": "no-inline-colour" };
const canonRule = (r) => (RULES[r] ? r : RULES[`no-${r}`] ? `no-${r}` : ALIASES[r] ?? r);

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
  });
  const add = (idx, rule, extra = "") => {
    const line = lineOf(starts, idx);
    if (allows.get(line)?.has(rule)) return;
    found.push({ line, rule, msg: RULES[rule] + (extra ? ` (${extra})` : "") });
  };
  const each = (re, fn) => { re.lastIndex = 0; let m; while ((m = re.exec(code))) fn(m); };

  // ---- native dialogs
  const declaresConfirm = /\b(const|let|var)\s+confirm\b|\bconfirm\s*[,}]\s*[^=]*=\s*use/.test(code);
  each(/\bwindow\.(prompt|confirm|alert)\s*\(/g, (m) => add(m.index, "no-native-dialog", m[1]));
  each(/(^|[^.\w$])(prompt|alert)\(/g, (m) => add(m.index + m[1].length, "no-native-dialog", m[2]));
  if (!declaresConfirm) each(/(^|[^.\w$])confirm\(/g, (m) => add(m.index + m[1].length, "no-native-dialog", "confirm"));

  if (isTsx) {
    // ---- AI tint / AiBadge / err badge
    each(/<(Badge|GateButton)\b[^>]*\bkind=(["'])ai\2/g, (m) => add(m.index, "no-ai-tint", "Badge kind=\"ai\""));
    each(/<Badge\b[^>]*\bkind=\{\s*["']ai["']\s*\}/g, (m) => add(m.index, "no-ai-tint", "Badge kind=\"ai\""));
    each(/var\(--ai(-soft)?\)/g, (m) => add(m.index, "no-ai-tint", "var(--ai)"));
    each(/<AiBadge\b/g, (m) => add(m.index, "ai-badge-needs-reason"));
    each(/<Badge\b[^>]*\bkind=(["'])err\1/g, (m) => add(m.index, "no-badge-err"));
    each(/\bkind=\{[^}]*["']err["'][^}]*\}/g, (m) => add(m.index, "no-badge-err"));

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
      if (/#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|var\(--/.test(body)) add(m.index, "no-inline-colour");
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
      const k = /\bkind=(?:"([^"]*)"|\{\s*"([^"]*)"\s*\})/.exec(tag);
      const kind = k ? (k[1] ?? k[2]) : "";
      if (k && !["", "ghost", "subtle", "danger"].includes(kind)) add(m.index, "button-kinds", `kind="${kind}"`);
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
  each(/\buseState\b[^(]*\(\s*(\(\)\s*=>\s*)?(ctxRef|ctx\.ref|useApp\(\)\.ref)\b/g, (m) => add(m.index, "no-local-ref-state"));

  return { file, abs, violations: found.filter((v) => !ONLY.length || ONLY.includes(v.rule)).sort((a, b) => a.line - b.line) };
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
  if (JSON_OUT) console.log(JSON.stringify(rows, null, 2));
  else {
    for (const r of rows) console.log(`${String(r.count).padStart(4)}  (baseline ${String(r.baseline).padStart(4)})  ${r.count > r.baseline ? "ROSE " : r.count < r.baseline ? "down " : "     "}${r.file}`);
    console.log(`total ${rows.reduce((a, r) => a + r.count, 0)} (baseline ${rows.reduce((a, r) => a + r.baseline, 0)})`);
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
if (JSON_OUT) {
  console.log(JSON.stringify({ strict: STRICT, total, files: results.map(({ file, violations }) => ({ file, violations })) }, null, 2));
} else {
  for (const r of results) for (const v of r.violations) console.log(`${r.file}:${v.line}  ${v.rule}  ${v.msg}`);
  const byRule = {};
  for (const r of results) for (const v of r.violations) byRule[v.rule] = (byRule[v.rule] || 0) + 1;
  const dirty = results.filter((r) => r.violations.length).length;
  console.log(`\nui-contract-lint: ${total} violation(s) in ${dirty} of ${results.length} file(s)${STRICT ? " [strict]" : ""}`);
  for (const [k, v] of Object.entries(byRule).sort((a, b) => b[1] - a[1])) console.log(`  ${String(v).padStart(5)}  ${k}`);
}
process.exit(STRICT && total > 0 ? 1 : 0);
