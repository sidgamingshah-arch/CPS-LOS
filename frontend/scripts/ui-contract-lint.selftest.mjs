#!/usr/bin/env node
/**
 * ui-contract-lint selftest — every rule of scripts/ui-contract-lint.mjs pinned both ways (docs/UI-CONTRACT.md §15).
 *
 *   node scripts/ui-contract-lint.selftest.mjs        (npm run lint:selftest; plain node 22, no flags)
 *
 * For every rule (and the gate-consequence warning) there is a must-fire and a must-not-fire fixture under
 * scripts/lint-fixtures/: `<rule>.fire.ts(x)` reports that rule on exactly the lines marked `@fire` (or the lines
 * the case lists), `<rule>.pass.ts(x)` reports it on none. Many pass fixtures hold the text the old regex linter
 * misread — the construct in a comment, in a string or template, in JSX text — so a regression to text matching
 * fails here. The file-set rules (journey-place, workbench-place) run on a small synthetic registry
 * (lint-fixtures/place-model.mjs) with one defect planted per must-fire case, and on the real tree. The CLI is run
 * as a child process for the exit codes, --strict, --rule, --json and inline-style-count.
 *
 * Exit 0 when every case passes and every rule has both a firing and a passing case; 1 otherwise.
 */
import fs from "fs";
import path from "path";
import { spawnSync } from "child_process";
import { fileURLToPath } from "url";
import { lintSource, inlineStyleCount, RULES, WARN_RULES, registryFrom, journeyProblemsFrom, workbenchProblemsFrom, routedFrom, loadedPagesFrom } from "./ui-contract-lint.mjs";
import { SCREENS, model } from "./lint-fixtures/place-model.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.resolve(HERE, "..");
const FIX = path.join(HERE, "lint-fixtures");
const LINT = path.join(HERE, "ui-contract-lint.mjs");

let pass = 0, fail = 0;
const fired = new Set(), passed = new Set();
const ok = (cond, name, detail = "") => {
  if (cond) pass++;
  else { fail++; console.log(`FAIL  ${name}${detail ? `\n      ${detail}` : ""}`); }
  return cond;
};

/* ------------------------------------------------------------------ per-file fixtures */

const marked = (text) => text.split("\n").flatMap((ln, i) => (/@fire\b/.test(ln) ? [i + 1] : []));
/** The lines a fixture reports `rule` on (violations, or warnings for a warning rule). */
function linesFor(rule, fixture, opts = {}) {
  const raw = fs.readFileSync(path.join(FIX, fixture), "utf8");
  const r = lintSource(raw, { file: opts.file ?? `scripts/lint-fixtures/${fixture}`, isTsx: fixture.endsWith(".tsx"), routed: !!opts.routed });
  const list = WARN_RULES[rule] ? r.warnings : r.violations;
  return { raw, lines: [...new Set(list.filter((v) => v.rule === rule).map((v) => v.line))].sort((a, b) => a - b), all: list };
}
const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

/** [rule, fixture stem, options] — options.file lints under another path, options.lines overrides the @fire marks. */
const CASES = [
  ["no-native-dialog", "no-native-dialog"],
  ["no-ai-tint", "no-ai-tint"],
  ["ai-badge-needs-reason", "ai-badge-needs-reason"],
  ["govflow-lane", "govflow-lane"],
  ["govsplit-lane", "govsplit-lane"],
  ["no-badge-err", "no-badge-err"],
  ["no-inline-colour", "no-inline-colour"],
  ["no-undefined-class", "no-undefined-class"],
  ["no-raw-select", "no-raw-select"],
  ["no-native-date", "no-native-date"],
  ["no-raw-file-input", "no-raw-file-input"],
  ["no-raw-table", "no-raw-table"],
  ["no-html-injection", "no-html-injection"],
  ["no-swallowed-read", "no-swallowed-read"],
  ["no-fabricated-actor", "no-fabricated-actor"],
  ["no-canned-payload", "no-canned-payload"],
  ["no-filter-in-ref", "no-filter-in-ref"],
  ["no-local-toast", "no-local-toast"],
  ["no-local-ref-state", "no-local-ref-state"],
  ["one-page-header", "one-page-header", { routed: true }],
  ["no-gov-banner", "no-gov-banner"],
  ["button-kinds", "button-kinds"],
  ["header-actions", "header-actions"],
  ["allow-needs-reason", "allow-needs-reason", { lines: [5, 9, 10] }],
  ["no-raw-json", "no-raw-json"],
  ["nba-no-write", "nba-no-write", { file: "src/case-frame.tsx" }],
  ["gate-consequence", "gate-consequence"],
];
const ext = (stem, kind) => ["tsx", "ts"].map((e) => `${stem}.${kind}.${e}`).find((f) => fs.existsSync(path.join(FIX, f)));

for (const [rule, stem, opts = {}] of CASES) {
  const fireFile = ext(stem, "fire"), passFile = ext(stem, "pass");
  if (!ok(fireFile && passFile, `${rule}: fixtures ${stem}.fire / .pass exist`)) continue;
  const f = linesFor(rule, fireFile, opts);
  const want = opts.lines ?? marked(f.raw);
  if (ok(want.length > 0 && same(f.lines, want), `${rule}: ${fireFile} fires on exactly the marked lines`, `want ${want.join(",")} got ${f.lines.join(",") || "none"}`)) fired.add(rule);
  const p = linesFor(rule, passFile, opts);
  if (ok(p.lines.length === 0, `${rule}: ${passFile} does not fire`, `fired on ${p.lines.join(",")}`)) passed.add(rule);
}

/* ------------------------------------------------------------------ scope: the same text under another path / not routed */

ok(linesFor("nba-no-write", "nba-no-write.fire.tsx").lines.length === 0, "nba-no-write: outside the case-navigator files nothing fires");
ok(linesFor("no-fabricated-actor", "no-fabricated-actor.fire.ts", { file: "src/pages/Login.tsx" }).lines.length === 0, "no-fabricated-actor: Login.tsx is exempt");
ok(linesFor("no-fabricated-actor", "no-fabricated-actor.fire.ts", { file: "src/app-context.tsx" }).lines.length === 0, "no-fabricated-actor: app-context.tsx is exempt");
ok(linesFor("one-page-header", "one-page-header.fire.tsx").lines.length === 0, "one-page-header: an unrouted file may hold two");
{
  const r = lintSource("export const A = () => <div />;\n", { file: "src/pages/X.tsx", routed: true });
  ok(r.violations.some((v) => v.rule === "one-page-header" && v.line === 1 && /found 0/.test(v.msg)), "one-page-header: a routed file with none is reported at line 1 (found 0)");
}
{
  // .ts files: the JSX rules do not run (they never did), the ts + tsx rules do.
  const r = lintSource('const t = "<table>"; export const p = read().catch(() => null);\n', { file: "src/x.ts" });
  ok(same(r.violations.map((v) => v.rule), ["no-swallowed-read"]), "a .ts file runs the ts rules only", r.violations.map((v) => v.rule).join(","));
}

{
  // no-native-dialog: only a binding in scope at the call exempts a bare confirm(.
  const dlg = (src) => lintSource(src, { file: "src/x.tsx" }).violations.filter((v) => v.rule === "no-native-dialog").length;
  ok(dlg('const confirmIt = (confirm: boolean) => confirm;\nexport const A = () => <div onClick={() => confirm("really?")} />;\n') === 1, "no-native-dialog: another function's parameter does not exempt");
  ok(dlg('import { confirm } from "./dialogs";\nexport const A = () => <div onClick={() => confirm("really?")} />;\n') === 0, "no-native-dialog: a module-scope import { confirm } exempts (it is the binding called)");
  ok(dlg('export function A() { const { confirm } = useConfirm(); return () => confirm({ title: "x" }); }\n') === 0, "no-native-dialog: confirm destructured from a hook in an enclosing scope exempts");
  ok(dlg('export function A() { if (x) { const confirm = ask; } return confirm("x"); }\n') === 1, "no-native-dialog: a const in a sibling block does not exempt");
}

/* ------------------------------------------------------------------ allow-comment mechanics */

const lint = (text, file = "src/pages/Fixture.tsx", extra = {}) => lintSource(text, { file, ...extra }).violations;
const T = (allow, below = "<table />") => `export const A = () => (\n  <div>\n    ${allow}\n    ${below}\n  </div>\n);\n`;
ok(lint(T("{/* ui-contract: allow raw-table — matrix */}")).length === 0, "allow: the line above, id without no-");
ok(lint(T("{/* ui-contract: allow no-raw-table — matrix */}")).length === 0, "allow: the full rule id");
ok(lint(T("{/* ui-contract: allow raw-select, raw-table — two rules */}")).length === 0, "allow: a comma list");
ok(lint(T("", "<table /> {/* ui-contract: allow raw-table -- matrix */}")).length === 0, "allow: on the same line, -- dash");
ok(lint(T("{/* ui-contract-allow no-raw-table: matrix */}")).length === 0, "allow: the colon form");
ok(lint(T("{/* ui-contract: allow raw-select — wrong rule */}")).some((v) => v.rule === "no-raw-table"), "allow: another rule's allow does not cover");
ok(lint(T("{/* ui-contract: allow raw-table — matrix */}", "<br />\n    <table />")).some((v) => v.rule === "no-raw-table"), "allow: covers its own line and the next, not two below");
ok(lint('export const A = () => (\n  <p>\n    ui-contract: allow raw-table — JSX text is not a comment\n    <table />\n  </p>\n);\n').some((v) => v.rule === "no-raw-table"), "allow: text in JSX is not an allow");
ok(lint('const s = "// ui-contract: allow raw-table — a string";\nexport const A = () => <table />;\n').some((v) => v.rule === "no-raw-table"), "allow: text in a string is not an allow");
ok(lint("// ui-contract: allow optional-read — DegradedNotice renders it\nexport const p = read().catch(() => null);\n", "src/x.ts").length === 0, "allow: alias optional-read → no-swallowed-read");
ok(lint('export const A = () => (\n  /* ui-contract: allow inline-color — data-driven */\n  <div style={{ color: "#fff" }} />\n);\n').length === 0, "allow: alias inline-color → no-inline-colour");
{
  const v = lint("export const A = () => (\n  /* ui-contract: allow raw-table\n     continued — a block comment's own line is read, line by line */\n  <table />\n);\n");
  ok(v.some((x) => x.rule === "allow-needs-reason" && x.line === 2), "allow: a multi-line block comment's first line with no reason is reported");
}
{
  process.env.UI_CONTRACT_LINT_IGNORE_ALLOWS = "1";
  const { lintSource: again } = await import(`./ui-contract-lint.mjs?ignore=${Date.now()}`);
  delete process.env.UI_CONTRACT_LINT_IGNORE_ALLOWS;
  const v = again(T("{/* ui-contract: allow raw-table — matrix */}"), { file: "src/pages/Fixture.tsx" }).violations;
  ok(v.some((x) => x.rule === "no-raw-table"), "UI_CONTRACT_LINT_IGNORE_ALLOWS=1 reports an allowed finding");
}

/* ------------------------------------------------------------------ small unit checks */

ok(inlineStyleCount(fs.readFileSync(path.join(FIX, "inline-style-count.fire.tsx"), "utf8")) === 2, "inlineStyleCount: two style={…} attributes");
ok(inlineStyleCount(fs.readFileSync(path.join(FIX, "inline-style-count.pass.tsx"), "utf8")) === 0, "inlineStyleCount: a comment and a string are not styles");
{
  const reg = registryFrom(SCREENS);
  ok(same(reg.map((r) => `${r.key}:${r.nav}`), ["home:true", "intake:true", "spread:true", "limits:true", "notfound:false"]), "registryFrom: keys and nav:false", reg.map((r) => `${r.key}:${r.nav}`).join(","));
}

/* ------------------------------------------------------------------ journey-place / workbench-place */

const reg = registryFrom(SCREENS);
const placeCase = (rule, name, mutate, expectRe) => {
  const { S, W } = model();
  mutate?.(S, W);
  const problems = rule === "journey-place" ? journeyProblemsFrom(reg, S) : workbenchProblemsFrom(reg, W, S);
  if (!expectRe) {
    if (ok(problems.length === 0, `${rule}: ${name}`, problems.join(" | "))) passed.add(rule);
  } else if (ok(problems.some((p) => expectRe.test(p)), `${rule}: ${name}`, problems.join(" | ") || "no problem reported")) fired.add(rule);
};
placeCase("journey-place", "the consistent model has no problem");
placeCase("journey-place", "a registry key with no JOURNEY place", (S) => { delete S.JOURNEY.spread; }, /registry key spread has no JOURNEY place/);
placeCase("journey-place", "JOURNEY names a key the registry lacks", (S) => { S.JOURNEY.ghost = "mywork"; }, /JOURNEY names ghost/);
placeCase("journey-place", "a landing that is not a stage tab", (S) => { S.STAGES[0].landing = "home"; }, /lands on home/);
placeCase("journey-place", "a retired hub still in JOURNEY", (S) => { S.JOURNEY["stage-origination"] = "origination"; }, /retired stage hub stage-origination still has a JOURNEY place/);
placeCase("workbench-place", "the consistent model has no problem");
placeCase("workbench-place", "a nav screen in no workbench", (S, W) => { W.WORKBENCHES[1].tabs = []; }, /nav screen limits is a tab of 0 workbenches/);
placeCase("workbench-place", "a tab that is not a nav screen", (S, W) => { W.WORKBENCHES[1].tabs.push({ key: "notfound" }); }, /tab notfound is not a nav screen/);
placeCase("workbench-place", "a split naming a foreign tab", (S, W) => { W.WORKBENCHES[0].split.right = ["limits"]; }, /split names limits/);
placeCase("workbench-place", "a stage group that differs from its workbench", (S, W) => { W.WORKBENCHES[0].tabs.reverse(); }, /group wb-deal shows intake, spread, not the workbench's tabs spread, intake/);
{
  const real = (f) => fs.readFileSync(path.join(FRONTEND, "src", f), "utf8");
  const S = await import(path.join(FRONTEND, "src", "case-stages.ts"));
  const W = await import(path.join(FRONTEND, "src", "workbenches.ts"));
  const r = registryFrom(real("screens.ts"));
  ok(r.length > 50 && journeyProblemsFrom(r, S).length === 0, "journey-place: the real tree is clean", journeyProblemsFrom(r, S).join(" | "));
  ok(workbenchProblemsFrom(r, W, S).length === 0, "workbench-place: the real tree is clean", workbenchProblemsFrom(r, W, S).join(" | "));
}

/* ------------------------------------------------------------------ the CLI */

const cli = (...args) => spawnSync(process.execPath, [LINT, ...args], { cwd: FRONTEND, encoding: "utf8" });
const rel = (f) => `scripts/lint-fixtures/${f}`;
{
  const r = cli(rel("inline-style-count.fire.tsx"));
  ok(r.status === 0 && !/inline-style-count/.test(r.stdout), "CLI: report mode exits 0 and has no inline-style-count", `exit ${r.status}`);
  const s = cli("--strict", rel("inline-style-count.fire.tsx"));
  if (ok(s.status === 1 && /inline-style-count .*\(2 > 0\)/.test(s.stdout) && /:1  inline-style-count/.test(s.stdout), "CLI: --strict fails a file above its inline-style baseline (line 1, 2 > 0)", `exit ${s.status}\n${s.stdout}`)) fired.add("inline-style-count");
  const p = cli("--strict", rel("inline-style-count.pass.tsx"));
  if (ok(p.status === 0, "CLI: --strict passes a clean fixture at its baseline", `exit ${p.status}\n${p.stdout}`)) passed.add("inline-style-count");
}
{
  const r = cli("--strict", rel("no-raw-table.fire.tsx"));
  ok(r.status === 1 && /scripts\/lint-fixtures\/no-raw-table\.fire\.tsx:4  no-raw-table  raw <table>/.test(r.stdout), "CLI: --strict exits 1, file:line  rule  message", r.stdout);
  ok(/ui-contract-lint: \d+ violation\(s\) in 1 of 1 file\(s\) \[strict\]/.test(r.stdout), "CLI: the summary line");
  const n = cli("--strict", "--rule=no-raw-select", rel("no-raw-table.fire.tsx"));
  ok(n.status === 0, "CLI: --rule narrows the violations", `exit ${n.status}`);
  const j = cli("--json", rel("no-raw-table.fire.tsx"));
  let doc = null; try { doc = JSON.parse(j.stdout); } catch { /* reported below */ }
  ok(doc && doc.strict === false && doc.files[0].violations.some((v) => v.rule === "no-raw-table" && v.line === 4), "CLI: --json is valid and carries the finding");
  const w = cli("--strict", rel("gate-consequence.fire.tsx"));
  ok(/gate-consequence  \(warning\)/.test(w.stdout) && /warning\(s\), not counted/.test(w.stdout), "CLI: a warning is printed and not counted");
  const m = cli("--strict", "no/such/file.tsx");
  ok(m.status === 2 && /no such file/.test(m.stderr), "CLI: a missing file exits 2", `exit ${m.status}`);
}
{
  const t0 = Date.now();
  const r = cli("--strict");
  const ms = Date.now() - t0;
  ok(r.status === 0, "CLI: the whole default tree is clean under --strict", r.stdout.split("\n").slice(-6).join("\n"));
  ok(ms < 15000, `CLI: the whole tree lints in a few seconds (${ms} ms)`);
}

/* ------------------------------------------------------------------ routed files (one-page-header reach) */

{
  // App.tsx builds its lazy pages from screen-loaders.ts (ENG-09): the routed set must follow that table, or
  // one-page-header silently checks only the shell's pages.
  const app = fs.readFileSync(path.join(FRONTEND, "src/App.tsx"), "utf8");
  const loaders = fs.readFileSync(path.join(FRONTEND, "src/screen-loaders.ts"), "utf8");
  const loaded = loadedPagesFrom(loaders);
  const routed = routedFrom(app, loaders);
  ok(loaded.size > 50, `routed: screen-loaders.ts loads the routed pages (${loaded.size})`);
  ok([...loaded].filter((f) => f !== "src/pages/Portal.tsx").every((f) => routed.has(f)), "routed: every page SCREEN_LOADERS loads is a routed file");
  ok(routed.has("src/pages/RiskLab.tsx") && routed.has("src/pages/DealWorkspace.tsx"), "routed: RiskLab and DealWorkspace are routed");
  ok(routedFrom(app).size < routed.size, "routed: without screen-loaders.ts the set is smaller (the table is read, not assumed)");
}

/* ------------------------------------------------------------------ coverage */

for (const rule of [...Object.keys(RULES), ...Object.keys(WARN_RULES)]) {
  ok(fired.has(rule), `coverage: ${rule} has a must-fire case`);
  ok(passed.has(rule), `coverage: ${rule} has a must-not-fire case`);
}

console.log(`\nui-contract-lint selftest: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
