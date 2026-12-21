#!/usr/bin/env node
/**
 * screen-loaders selftest (ENG-09) — the screenKey → page-chunk registry stays aligned with the screen registry, the
 * workbenches and App.tsx, and its prefetch queue orders sibling tabs first and never asks twice.
 *
 * It imports the dependency-free sources directly (node strips their types): screen-loaders.ts and workbenches.ts.
 * screens.ts and App.tsx are read as text (they import modules node cannot load). No loader is ever CALLED with a
 * real scheduler: the idle hook is replaced, so nothing outside this process is touched.
 *
 *   node scripts/screen-loaders-selftest.mjs        (npm run screens:selftest)
 */
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.join(HERE, "..", "src");
const L = await import(path.join(SRC, "screen-loaders.ts"));
const W = await import(path.join(SRC, "workbenches.ts"));
const loaderSrc = fs.readFileSync(path.join(SRC, "screen-loaders.ts"), "utf8");
const screensSrc = fs.readFileSync(path.join(SRC, "screens.ts"), "utf8");
const appSrc = fs.readFileSync(path.join(SRC, "App.tsx"), "utf8");

let pass = 0, fail = 0;
const t = (name, cond, detail = "") => {
  if (cond) { pass++; console.log(`  PASS  ${name}`); } else { fail++; console.log(`  FAIL  ${name}${detail ? `  — ${detail}` : ""}`); }
};
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);

console.log("== 1. alignment ==");
const screenKeys = [...screensSrc.matchAll(/^ {2}S\("([a-z0-9]+)"/gm)].map((m) => m[1]);
const loaderKeys = Object.keys(L.SCREEN_LOADERS);
const shell = new Set(L.SHELL_SCREENS);
t("screens.ts declares screens (parsed)", screenKeys.length >= 60, screenKeys.length);
const routedNoLoader = screenKeys.filter((k) => k !== "notfound" && !shell.has(k) && !L.SCREEN_LOADERS[k]);
t("every routed screen has a loader or is part of the shell", routedNoLoader.length === 0, routedNoLoader.join(", "));
const strayLoaders = loaderKeys.filter((k) => !screenKeys.includes(k));
t("every loader is keyed by a screen of screens.ts", strayLoaders.length === 0, strayLoaders.join(", "));
t("a shell screen has no loader (it is in the entry chunk)", L.SHELL_SCREENS.every((k) => !L.SCREEN_LOADERS[k]));
const tabKeys = [...new Set(W.WORKBENCHES.flatMap((w) => w.tabs.map((x) => x.key)))];
const tabNoLoader = tabKeys.filter((k) => !shell.has(k) && !L.SCREEN_LOADERS[k]);
t("every workbench tab has a loader or is part of the shell", tabNoLoader.length === 0, tabNoLoader.join(", "));
const files = [...loaderSrc.matchAll(/import\("\.\/pages\/(\w+)"\)/g)].map((m) => m[1]);
t("one loader per page file, each file present", files.length === loaderKeys.length && files.every((f) => fs.existsSync(path.join(SRC, "pages", `${f}.tsx`))),
  files.filter((f) => !fs.existsSync(path.join(SRC, "pages", `${f}.tsx`))).join(", "));
t("no page module is loaded by two keys", new Set(files).size === files.length);
t("screen-loaders.ts has no runtime import (dependency-free)", !/^\s*import\s(?!type\b)/m.test(loaderSrc) && !/\brequire\(/.test(loaderSrc));
t("App.tsx builds its lazy pages from the registry: no own page import(), no import.meta.glob of pages",
  !/lazy\(\(\) => import\("\.\/pages\//.test(appSrc) && !/import\.meta\.glob\("\.\/pages/.test(appSrc) && /SCREEN_LOADERS/.test(appSrc));
t("App.tsx prefetches a workbench's siblings and warms the rest through the registry",
  /prefetchSiblings\(view, workbenchTabs\(/.test(appSrc) && /warmAllScreens\(\)/.test(appSrc));

console.log("== 2. the prefetch queue ==");
const ticks = [];
L.__setIdleForTest((cb) => ticks.push(cb));
const pipeline = W.workbenchTabs("wb-pipeline", () => true).map((x) => x.key);
t("nothing is queued before anything asks", L.__queueForTest().length === 0);
const queued = L.prefetchSiblings("deals", pipeline);
t("a tab opened: its siblings are queued, the open tab is not", !queued.includes("deals") && queued.length === pipeline.length - 1 && eq(L.__queueForTest(), queued),
  JSON.stringify(queued));
t("one idle callback is scheduled (requestIdleCallback-shaped), no loader called yet", ticks.length === 1 && !L.screenRequested("opportunities"));
L.warmAllScreens();
const q1 = L.__queueForTest();
t("the warm-up queues every screen not yet asked for AFTER the siblings, none twice (in the app the open tab is already rendering)",
  eq(q1.slice(0, queued.length), queued) && q1.length === loaderKeys.length && new Set(q1).size === q1.length
    && q1.indexOf("deals") >= queued.length, q1.length);
L.warmAllScreens();
t("the warm-up runs once per page load", eq(L.__queueForTest(), q1));
const risk = W.workbenchTabs("wb-risk", () => true).map((x) => x.key);
const front = L.prefetchSiblings(risk[0], risk);
const q2 = L.__queueForTest();
t("another workbench opened: its siblings jump to the FRONT of the queue (moved, not duplicated)",
  front.length === risk.length - 1 && eq(q2.slice(0, front.length), front) && q2.length === q1.length && new Set(q2).size === q2.length,
  JSON.stringify(q2.slice(0, 6)));
t("unknown and shell keys are never queued", eq(L.prefetchScreens(["home", "portal", "nope"]), []));
t("no loader key outside the registry ever enters the queue", L.__queueForTest().every((k) => !!L.SCREEN_LOADERS[k]));

console.log(`\nscreen-loaders selftest: ${pass} passed, ${fail} failed (${pass + fail} cases; minimum 15)`);
process.exit(fail === 0 && pass + fail >= 15 ? 0 : 1);
