# UI contract lint: syntax-tree port, equivalence report

`frontend/scripts/ui-contract-lint.mjs` used to match regular expressions over each file's source with the comments
blanked out. It now walks the TypeScript compiler's syntax tree (`ts.createSourceFile` per file, no Program, no type
checker). This report compares the two over the whole default file set (every `.ts` / `.tsx` under `frontend/src/`,
180 files) at commit `78d92ad`, the commit the port started from. Review item ENG-08, unit F4.

## What did not change

- **Rules.** The same 27 rules plus one warning, with the same ids, severities and message text (`RULES` and
  `WARN_RULES` are copied verbatim): `no-native-dialog`, `no-ai-tint`, `ai-badge-needs-reason`, `govflow-lane`,
  `govsplit-lane`, `no-badge-err`, `no-inline-colour`, `no-undefined-class`, `no-raw-select`, `no-native-date`,
  `no-raw-file-input`, `no-raw-table`, `no-html-injection`, `no-swallowed-read`, `no-fabricated-actor`,
  `no-canned-payload`, `no-filter-in-ref`, `no-local-toast`, `no-local-ref-state`, `one-page-header`, `no-gov-banner`,
  `button-kinds`, `header-actions`, `allow-needs-reason`, `inline-style-count` (`--strict` only), `no-raw-json`,
  `journey-place`, `workbench-place`, `nba-no-write`, and the warning `gate-consequence` (never counted, never fails).
- **Allow comments.** `// ui-contract: allow <rule>[, <rule>] — <reason>` (dash `—`, `–`, `--` or `-`), the JSX form
  `{/* … */}`, the colon form `// ui-contract-allow <rule>: <reason>`, the `no-` prefix optional, the aliases
  `optional-read`, `ai-badge`, `inline-color`. An allow covers its own line and the next one; for a multi-line tag an
  allow on the tag's first line also covers the attribute rules that report on the attribute's line. An allow without
  a reason is an `allow-needs-reason` violation.
- **CLI.** No arguments lints `src/`; file arguments resolve against the cwd, `frontend/` and `frontend/src/`; `--strict`,
  `--inline-styles`, `--write-baseline`, `--json`, `--rule=<id>[,<id>]`. Exit 0 in report mode, 1 under `--strict` with
  a violation (or an inline-style count above the baseline), 2 for a file that does not exist. The text output
  (`file:line  rule  message`, the summary, the per-rule counts) and the JSON shape are unchanged.
- **Inputs read from other files.** The routed files (App.tsx's `ROUTES` map, `lazy(() => import("./pages/…"))`,
  DealWorkspace; Portal excluded) and the `screens.ts` registry are now read from the syntax tree. Both are identical to
  the regex reading at `78d92ad`: 82 routed files, 84 registry keys with the same groups and `nav: false` flags, in order.
- **Inline-style counts.** `--inline-styles` prints the same count for every one of the 180 files (28 in all, against
  the baseline's 105).

Added, not changed: the script exports its pure parts (`lintSource`, `inlineStyleCount`, `routedFrom`, `registryFrom`,
`journeyProblemsFrom`, `workbenchProblemsFrom`, `RULES`, `WARN_RULES`) for the selftest and runs its CLI only when it
is the main module (compared by real path, so a symlinked checkout still runs it). `UI_CONTRACT_LINT_IGNORE_ALLOWS=1`
reports every finding even where an allow covers it; it only ever reports more and exists for this comparison.

## Method

```bash
cd frontend
git show 78d92ad:frontend/scripts/ui-contract-lint.mjs > scripts/.old-lint.mjs   # temporary, never committed
node scripts/.old-lint.mjs [--strict] --json > old.json
node scripts/ui-contract-lint.mjs [--strict] --json > new.json
```

The old script must sit in `frontend/scripts/` (it finds `src/` and the baseline relative to itself); both copies were
deleted after the run. To compare every finding and not only the unallowed ones, the old script was also run from a
second temporary copy with its three allow checks bypassed (the `add`, `addAny` and `gate-consequence` guards), beside
the new script under `UI_CONTRACT_LINT_IGNORE_ALLOWS=1`. The comparison is per rule and per `rule · file:line`, as a
multiset.

## Totals over the tree at 78d92ad

| Run | Old (regex) | New (syntax tree) |
|---|---|---|
| report mode, allows honoured | 0 violations, 0 warnings | 0 violations, 0 warnings |
| `--strict`, allows honoured | 0 violations, 0 warnings (exit 0) | 0 violations, 0 warnings (exit 0) |
| report mode, allows ignored | 52 | 50 |
| `--strict`, allows ignored | 52 | 50 |

Per rule, allows ignored (`--strict` and report mode give the same numbers: no file is above its inline-style baseline):

| Rule | Old | New |
|---|---|---|
| `ai-badge-needs-reason` | 8 | 8 |
| `govflow-lane` | 1 | 1 |
| `no-fabricated-actor` | 2 | 2 |
| `no-html-injection` | 1 | 1 |
| `no-local-toast` | 2 | 2 |
| `no-raw-file-input` | 1 | 1 |
| `no-raw-json` | 1 | 1 |
| `no-raw-select` | 3 | 3 |
| `no-raw-table` | 22 | 20 |
| `no-swallowed-read` | 8 | 8 |
| `no-undefined-class` | 3 | 3 |
| every other rule | 0 | 0 |
| `gate-consequence` (warning) | 0 | 0 |

## Every difference on the tree

| Rule | Location | Old | New | Explanation |
|---|---|---|---|---|
| `no-raw-table` | `src/pages/CompanyRating.tsx:176` (×2) | reported, suppressed by an allow | not reported | The line builds the print window's HTML as strings: `` cls ? `<table class="${cls}">` : "<table>" ``. The regex matched `<table` inside the template literal and inside the string; the syntax tree sees no JSX `<table>` element there. A false positive of the old linter. |

There is no other difference: every one of the other 50 findings is reported by both, on the same file and line.

**Source change.** The allow comment on `CompanyRating.tsx:176` (`allow raw-table — static HTML string composed for the
print window, not React markup`) existed only to silence that false positive and now covers nothing, so it was removed.
No other source file changed. After the removal the new linter is clean under `--strict` (0 violations); the old one
would now report the two false positives, which is the difference above.

No new true finding appeared on the tree, so no other source fix was needed.

## Behaviour differences on constructs the tree does not contain

The selftest's fixtures (`frontend/scripts/lint-fixtures/`) were linted by both versions. Where they differ, the old
linter was wrong in the way the port set out to fix — it matched text in the comment-blanked source, so strings, templates and
JSX text counted as code, and its tag scanning could stop early or read into nested elements:

| Fixture · line | Old | New | Why |
|---|---|---|---|
| `no-raw-table.pass.tsx:4` | fired | silent | `<table>` inside a template literal and a string (the CompanyRating case) |
| `no-raw-select.pass.tsx:4`, `no-raw-file-input.pass.tsx:3`, `no-native-date.pass.tsx:4`, `no-undefined-class.pass.tsx:3`, `no-html-injection.pass.tsx:3`, `ai-badge-needs-reason.pass.tsx:3`, `govflow-lane.pass.tsx:11`, `no-filter-in-ref.pass.ts:7`, `no-raw-json.pass.tsx:20` | fired | silent | the construct appears only inside a string literal |
| `no-native-dialog.pass.tsx:5,7` | fired | silent | `window.alert(x)` inside a string; `prompt(${s})` inside a template — not calls |
| `no-ai-tint.pass.tsx:8` | fired | silent | `var(--ai)` in JSX text (words on screen), not in a style or class value |
| `no-canned-payload.pass.ts:4` | fired | silent | `{ note: "ok" \| "no" }` is a type literal, not a payload |
| `no-badge-err.pass.tsx:6` | fired | silent | `kind={s === "err" ? "bad" : "ok"}`: `"err"` is a comparison operand, never the kind (the rule now reads the kind's possible values the way `button-kinds` and `no-ai-tint` always did) |
| `header-actions.pass.tsx:4` | fired | silent | `kind={c ? "ghost" : "subtle"}` can never be the default kind; the old regex counted every non-literal kind as primary. Any branch that is not a string literal (`kind={k}`, `kind={c ? "ghost" : undefined}`) still counts as primary (`header-actions.fire.tsx`) |
| `no-raw-json.pass.tsx:15` | fired | silent | `<pre><code className={cls}>{text}</code></pre>`: the old scan read the nested element's attribute `{cls}` as a `<pre>` child |
| `govflow-lane.fire.tsx:7` | silent | fires | `<GovFlow ai={<Chip lane="det" />} …>`: the old text test found the nested element's `lane` and passed a GovFlow that states none |
| `no-badge-err.fire.tsx:8` | silent | fires | `<Badge onClick={() => open()} kind="err">`: the old `[^>]*` stopped at the `>` of `=>` |
| `no-inline-colour.fire.tsx:11` | silent | fires | `style={c ? { borderColor: "hsl(…)" } : undefined}`: an object literal inside a conditional style is an inline style too |
| `no-native-date.fire.tsx:6` | silent | fires | `type={"month"}`, the braced string form of the attribute |
| `no-swallowed-read.fire.ts:10` | silent | fires | `.catch(e => null)`: an arrow parameter without parentheses |

Smaller widenings of the same kind, kept deliberately: `className={'x'}` (single-quoted braced string) is read like
`className="x"`; `.catch(() => ({} as T))` and a backtick empty string count as swallowed reads; a prefilled-amount
field is found whatever the order of `name` and `initial`, with a shorthand `initial` and with `initial` nested at
any depth inside the field object, while a key that merely ends
in `name` (`fileName: "amount"`) is no longer taken for the field's `name`; a bare `confirm(` is exempt only where `confirm` is
bound in a scope enclosing the call (see "Review fixes" below); `nba-no-write` reads the acting identity only as a call
argument (the old pattern also fired inside an array such as a hook's `[a, ctx.actor, b]` dependency list) and
follows a renamed destructuring (`const { actor: me } = useApp()` → `me`); `ACTORS` and `dangerouslySetInnerHTML` are
identifiers, not words in a string. An allow comment is read only from a real comment, never from a string or JSX text.

## Review fixes (after 758ed20)

An independent review of the first port found four constructs the old linter caught and the port missed. None occurs in
the tree (the totals above are unchanged); each now has a must-fire line in its fixture, and the old linter fires on
every one of them too:

| Rule | Construct | First port | Now |
|---|---|---|---|
| `no-native-dialog` | `const confirmIt = (confirm: boolean) => confirm;` elsewhere in the file, then a bare `confirm("really?")` (`no-native-dialog.fire.tsx:11`) | silent: ANY binding named `confirm` in the file exempted every bare call | fires: only a binding in a scope enclosing the call exempts — a parameter or the name of an enclosing function, a const / let / var / function / class declared directly in an enclosing block, a for / catch head, or a module-scope import |
| `no-filter-in-ref` | ``nav("deals", `all:${x}`)``, ``nav("deals", `status:${x}`)``, `nav("deals", "status:" + x)` (`no-filter-in-ref.fire.ts:6-8`) | silent: the second argument had to be a whole string literal | fires: the START is tested, as the old pattern did — a string, a template's head, or the leftmost string of a `+` chain (parentheses / `as` unwrapped, so `("all") as string` also fires, which the old pattern did not see) |
| `header-actions` | Buttons with `kind={c ? "ghost" : undefined}`, `kind={c ? "subtle" : null}`, `kind={c ? "ghost" : k}` (`header-actions.fire.tsx:7`) | silent: an expression with any non-primary literal counted as non-primary | fires: a `kind={…}` is non-primary only when every branch is a non-empty string literal; any other branch counts as the default kind |
| `no-canned-payload` | `{ name: "amount", label: "Amount", opts: { initial: 5 } }` (`no-canned-payload.fire.ts:9`) | silent: only a direct `initial` property was read | fires: `initial` anywhere inside the field object |

**`import { confirm }` exempts.** An imported `confirm` is the binding a bare `confirm(` then calls (the app's own
dialog helper, not `window.confirm`), so it is in scope at module level and the call is not reported. The old pattern
did not exempt an import (it knew only `const|let|var confirm` and `confirm` destructured from a `use…` result); no file
in the tree imports a `confirm`, so this changes no finding. A `const confirm` in a sibling block does not exempt a call
outside that block (selftest).

## Verification

```bash
cd frontend
node scripts/ui-contract-lint.mjs --strict     # 0 violation(s) in 0 of 180 file(s) [strict], about 3.5 s
npm run lint:selftest                          # every rule: must-fire and must-not-fire fixtures, allows, CLI
npx tsc --noEmit -p .
```

While writing the selftest one defect of the port itself was found and fixed before this report: a style object
passed by member (`style={S.plain}`) was also tested as the whole of `S`, so a colour in a sibling member
(`S.box`) reported a clean `S.plain`. The old linter read only the named member, and so does the port now
(`no-inline-colour.pass.tsx:8`).
