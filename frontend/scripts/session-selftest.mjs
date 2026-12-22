#!/usr/bin/env node
/**
 * Session storage selftest (SEC-05, docs/REVIEW-RESPONSE-2026-12-13.md) — stack-free, plain node.
 *
 * It loads src/session.ts directly (dependency-free; node strips its types) TWICE, as two module instances, to stand
 * for two browser tabs of one origin: each has its own sessionStorage and its own in-memory token, and both share one
 * localStorage. The logout is driven against a tiny HTTP gateway stub on an OS-assigned port (never 8080-8093).
 *
 * It proves:
 *   1. the token is held in memory + sessionStorage, never in localStorage;
 *   2. a token (and identity / position) an older build left in localStorage is removed on the first read, not adopted;
 *   3. logout POSTs /auth/logout with this tab's bearer, then clears only this tab's session — whatever the gateway
 *      answers (204, 401, 409, 502, unreachable), with a quiet note only when the sign-out was not recorded;
 *   4. another tab's token, identity and working set, and every localStorage value (preferences, the per-actor maps),
 *      are untouched by that logout;
 *   5. recent deals are per actor in localStorage (survive the logout, never read by another actor);
 *   6. the sources hold no token in localStorage and no cross-tab `storage` listener;
 *   7. step-up (Theme R): POST /config/api/auth/step-up with this tab's bearer and the password in the body only; on 200
 *      the answered token REPLACES this tab's (memory + sessionStorage, never localStorage, identity unchanged) — but
 *      not when the answer names another person or the tab signed in again meanwhile; a refusal is the server's
 *      sentence and leaves the token; the password is never stored; the refusal is recognised and worded for people;
 *      api.ts retries a refused request once through the step-up handler, and the shell mounts the dialog.
 *
 *   node scripts/session-selftest.mjs        (npm run session:selftest)
 */
import fs from "fs";
import http from "http";
import path from "path";
import { fileURLToPath, pathToFileURL } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(HERE, "..", "src");
const MIN_CASES = 50;
process.removeAllListeners("warning");

let pass = 0, fail = 0;
const t = (name, cond, detail = "") => {
  if (cond) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}${detail ? `  — ${detail}` : ""}`); }
};

/* ---- the browser: one shared localStorage, one sessionStorage per tab ---- */
class MemStore {
  constructor() { this.m = new Map(); }
  getItem(k) { return this.m.has(k) ? this.m.get(k) : null; }
  setItem(k, v) { this.m.set(k, String(v)); }
  removeItem(k) { this.m.delete(k); }
  keys() { return [...this.m.keys()].sort(); }
  snapshot() { return JSON.stringify([...this.m.entries()].sort()); }
}
const local = new MemStore();
Object.defineProperty(globalThis, "localStorage", { configurable: true, get: () => local });
let currentSession = null;
Object.defineProperty(globalThis, "sessionStorage", { configurable: true, get: () => currentSession });

const sessionUrl = pathToFileURL(path.join(SRC, "session.ts")).href;
async function openTab(name) {
  const tab = { name, ss: new MemStore(), mod: null };
  currentSession = tab.ss;
  tab.mod = await import(`${sessionUrl}?tab=${name}`);
  return tab;
}
/** Run fn as `tab` (its sessionStorage is the one the browser exposes while it runs). */
async function as(tab, fn) { const prev = currentSession; currentSession = tab.ss; try { return await fn(tab.mod); } finally { currentSession = prev; } }

/* ---- the gateway stub: POST /auth/logout and POST /config/api/auth/step-up answer what the case asks for, and record
        what they were sent ---- */
let answer = 204;
let stepAnswer = { status: 200, body: { token: "token-stepped-up", actor: "rm.user" } };
let beforeStepAnswer = null;   // a hook run while the step-up request is in flight (a sign-in in between)
const seen = [];
const server = http.createServer((req, res) => {
  let body = "";
  req.on("data", (c) => { body += c; });
  req.on("end", async () => {
    seen.push({ method: req.method, url: req.url, auth: req.headers.authorization ?? null, cookie: req.headers.cookie ?? null,
      body, contentType: req.headers["content-type"] ?? null });
    if (req.method === "POST" && req.url === "/auth/logout") { res.writeHead(answer); res.end(); return; }
    if (req.method === "POST" && req.url === "/config/api/auth/step-up") {
      if (beforeStepAnswer) await beforeStepAnswer();
      res.writeHead(stepAnswer.status, { "content-type": "application/json" });
      res.end(JSON.stringify(stepAnswer.body));
      return;
    }
    res.writeHead(404); res.end();
  });
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const GW = `http://127.0.0.1:${server.address().port}`;
{
  const p = server.address().port;
  t(`the gateway stub listens on an OS-assigned port outside 8080-8093 / 8101-8110 (${p})`, !(p >= 8080 && p <= 8093) && !(p >= 8101 && p <= 8110));
}

try {
  /* ================================================================== 2. the legacy migration */
  console.log("== legacy localStorage from an older build ==");
  local.setItem("helix.token", "legacy-token-from-an-older-build");
  local.setItem("helix.actor", "legacy.user");
  local.setItem("helix.roles", "[\"RM\"]");
  local.setItem("helix.ref", "HLX-LEGACY");
  local.setItem("helix.cp", "CP-LEGACY");
  local.setItem("helix.view", "pricinglab");
  local.setItem("helix.wb.lastTab", "{\"wb-risk\":\"pricinglab\"}");
  local.setItem("helix.recentDeals", "[\"HLX-LEGACY\"]");
  local.setItem("helix.nav.mode", "{\"legacy.user\":\"modules\"}");   // a per-actor preference: kept
  local.setItem("helix.dt.deals.cols", "[\"ref\"]");                  // an identity-free table preference: kept
  const A = await openTab("a");
  const tokA0 = await as(A, (S) => S.sessionToken());
  t("a token found in localStorage is NOT adopted (the new tab has no session)", tokA0 === null, String(tokA0));
  t("...and it is removed from localStorage, with the identity and the old position",
    ["helix.token", "helix.actor", "helix.roles", "helix.ref", "helix.cp", "helix.view", "helix.wb.lastTab", "helix.recentDeals"].every((k) => local.getItem(k) === null),
    local.keys().join(","));
  t("...while preferences stay (helix.nav.mode per actor, helix.dt.* table views)",
    local.getItem("helix.nav.mode") !== null && local.getItem("helix.dt.deals.cols") !== null, local.keys().join(","));
  t("nothing was copied into the tab's sessionStorage", A.ss.keys().length === 0, A.ss.keys().join(","));

  /* ================================================================== 1. sign in: memory + sessionStorage */
  console.log("== sign in ==");
  await as(A, (S) => { S.setSessionToken("token-of-tab-a"); S.setSessionIdentity("rm.user", ["RM"]); S.sessionSet(S.REF_KEY, "HLX-A"); });
  t("the token is in this tab's sessionStorage (helix.token)", A.ss.getItem("helix.token") === "token-of-tab-a");
  t("the token is NOT in localStorage", local.getItem("helix.token") === null && !local.snapshot().includes("token-of-tab-a"), local.snapshot());
  t("the identity is the tab's too (helix.actor / helix.roles in sessionStorage, not localStorage)",
    A.ss.getItem("helix.actor") === "rm.user" && A.ss.getItem("helix.roles") === "[\"RM\"]" && local.getItem("helix.actor") === null);
  A.ss.removeItem("helix.token");
  t("the token is held in memory as well (the same tab reads it after its store entry is gone)", await as(A, (S) => S.sessionToken()) === "token-of-tab-a");
  A.ss.setItem("helix.token", "token-of-tab-a");
  // A reload of the same tab: a fresh module instance, the same sessionStorage.
  const A2 = { name: "a-reloaded", ss: A.ss, mod: await (async () => { currentSession = A.ss; return import(`${sessionUrl}?tab=a-reloaded`); })() };
  t("a reload of the same tab restores its session from sessionStorage",
    await as(A2, (S) => S.sessionToken()) === "token-of-tab-a" && (await as(A2, (S) => S.sessionIdentity())).actor === "rm.user");

  const B = await openTab("b");
  t("a NEW tab has no session (it signs in by itself)", await as(B, (S) => S.sessionToken()) === null);
  await as(B, (S) => { S.setSessionToken("token-of-tab-b"); S.setSessionIdentity("credit.officer", ["CREDIT_OFFICER"]); S.sessionSet(S.REF_KEY, "HLX-B"); S.sessionSet(S.LAST_TAB_KEY, "{\"wb-risk\":\"risklab\"}"); });
  t("tab B's session is its own (A still holds A's token and identity)",
    await as(A, (S) => S.sessionToken()) === "token-of-tab-a" && (await as(A, (S) => S.sessionIdentity())).actor === "rm.user"
    && await as(B, (S) => S.sessionToken()) === "token-of-tab-b");

  /* ================================================================== 5. recent deals per actor */
  console.log("== recent deals, per actor ==");
  await as(A, (S) => S.writeRecentDeals("rm.user", ["HLX-A", "HLX-1"]));
  await as(B, (S) => S.writeRecentDeals("credit.officer", ["HLX-B"]));
  t("recent deals are per actor in localStorage (each reads its own)",
    JSON.stringify(await as(A, (S) => S.recentDealsOf("rm.user"))) === "[\"HLX-A\",\"HLX-1\"]"
    && JSON.stringify(await as(A, (S) => S.recentDealsOf("credit.officer"))) === "[\"HLX-B\"]");
  t("no actor, no recent deals", (await as(A, (S) => S.recentDealsOf(""))).length === 0);

  /* ================================================================== 3 + 4. logout */
  console.log("== logout ==");
  local.setItem("helix.copilot.dock", "open");
  local.setItem("helix.search.recent", "[\"acme\"]");
  const localBefore = local.snapshot();
  const bBefore = B.ss.snapshot();
  answer = 204; seen.length = 0;
  const out = await as(A, (S) => S.logout(GW));
  t("logout POSTs /auth/logout with this tab's bearer (no cookie)",
    seen.length === 1 && seen[0].method === "POST" && seen[0].url === "/auth/logout" && seen[0].auth === "Bearer token-of-tab-a" && seen[0].cookie === null,
    JSON.stringify(seen));
  t("204: the sign-out is recorded, no note", out.status === 204 && out.note === null, JSON.stringify(out));
  t("this tab's session is gone (memory and sessionStorage: token, identity, position)",
    await as(A, (S) => S.sessionToken()) === null && A.ss.getItem("helix.actor") === null && A.ss.getItem("helix.ref") === null, A.ss.keys().join(","));
  t("another tab's token, identity and working set are untouched", B.ss.snapshot() === bBefore && await as(B, (S) => S.sessionToken()) === "token-of-tab-b");
  t("localStorage is untouched by the logout (preferences, nav modes, both actors' recent deals)", local.snapshot() === localBefore,
    `${localBefore}\n  vs ${local.snapshot()}`);
  t("the logged-out actor's recent deals survive for their next sign-in", JSON.stringify(await as(A, (S) => S.recentDealsOf("rm.user"))) === "[\"HLX-A\",\"HLX-1\"]");

  for (const [code, wantNote] of [[401, false], [409, false], [502, true]]) {
    await as(A, (S) => { S.setSessionToken(`token-${code}`); S.setSessionIdentity("rm.user", ["RM"]); });
    answer = code; seen.length = 0;
    const o = await as(A, (S) => S.logout(GW));
    const note = await as(A, (S) => S.takeLogoutNote());
    t(`${code}: the tab still forgets its token${wantNote ? ", with a quiet note naming the HTTP status (read once)" : ", no note"}`,
      o.status === code && await as(A, (S) => S.sessionToken()) === null && A.ss.getItem("helix.token") === null
      && (wantNote ? !!note && note.includes(`HTTP ${code}`) && !/error|fail/i.test(note) : note === null)
      && await as(A, (S) => S.takeLogoutNote()) === null,
      JSON.stringify({ o, note }));
  }
  // An unreachable gateway: the port of a closed server.
  const dead = http.createServer(); await new Promise((r) => dead.listen(0, "127.0.0.1", r));
  const deadGw = `http://127.0.0.1:${dead.address().port}`; await new Promise((r) => dead.close(r));
  await as(A, (S) => S.setSessionToken("token-unreachable"));
  const o0 = await as(A, (S) => S.logout(deadGw));
  t("unreachable gateway: the tab still forgets its token, with a quiet note", o0.status === 0 && !!o0.note && await as(A, (S) => S.sessionToken()) === null, JSON.stringify(o0));
  await as(A, (S) => S.takeLogoutNote());
  seen.length = 0;
  const o1 = await as(A, (S) => S.logout(GW));
  t("logout with no session sends nothing and leaves no note", seen.length === 0 && o1.note === null, JSON.stringify(seen));
  t("tab B is still signed in after all of A's logouts", await as(B, (S) => S.sessionToken()) === "token-of-tab-b" && B.ss.snapshot() === bBefore);
  await as(B, (S) => S.clearSession());
  t("B's own clear leaves A's (empty) session and localStorage alone", local.snapshot() === localBefore && B.ss.keys().length === 0);

  /* ================================================================== 7. step-up: the token swap */
  console.log("== step-up: the token swap ==");
  const C = await openTab("c");
  const PW = "Pass-Word-of-c-7Q";
  const SERVER_REFUSAL = "STEP_UP_REQUIRED: login-unlock is a sensitive act that needs a re-authentication within the last 300 seconds "
    + "(MASTER LOGIN_POLICY/DEFAULT v2). Re-enter your password (POST /config/api/auth/step-up) or re-authenticate at the identity "
    + "provider, then retry.";
  await as(C, (S) => { S.setSessionToken("token-of-tab-c"); S.setSessionIdentity("rm.user", ["RM", "ACCESS_ADMIN"]); S.sessionSet(S.REF_KEY, "HLX-C"); });
  t("swapSessionToken refuses when the tab holds another token (a sign-in in between wins)",
    await as(C, (S) => S.swapSessionToken("token-someone-else", "token-x")) === false && await as(C, (S) => S.sessionToken()) === "token-of-tab-c");
  t("swapSessionToken refuses an empty replacement", await as(C, (S) => S.swapSessionToken("token-of-tab-c", "")) === false
    && await as(C, (S) => S.sessionToken()) === "token-of-tab-c");
  const localBeforeStep = local.snapshot();
  t("swapSessionToken replaces the token it was given: memory + this tab's sessionStorage, not localStorage",
    await as(C, (S) => S.swapSessionToken("token-of-tab-c", "token-c-swapped")) === true
    && C.ss.getItem("helix.token") === "token-c-swapped" && await as(C, (S) => S.sessionToken()) === "token-c-swapped"
    && local.snapshot() === localBeforeStep && !local.snapshot().includes("token-c-swapped"));
  t("...and leaves the identity and position as they were (the same person)",
    (await as(C, (S) => S.sessionIdentity())).actor === "rm.user" && C.ss.getItem("helix.ref") === "HLX-C");
  await as(C, (S) => S.setSessionToken("token-of-tab-c"));

  console.log("== step-up: the re-authentication request ==");
  const S0 = C.mod;
  t("a STEP_UP_REQUIRED refusal is recognised; other refusals are not",
    S0.isStepUpRequired(SERVER_REFUSAL) && S0.isStepUpRequired("  STEP_UP_REQUIRED: x") && !S0.isStepUpRequired("Segregation of duties: STEP_UP_REQUIRED")
    && !S0.isStepUpRequired(undefined) && !S0.isStepUpRequired("Forbidden"));
  const reason = S0.stepUpReason(SERVER_REFUSAL);
  t("the reason a person reads is the server's sentence without its code or the endpoint hint",
    reason === "login-unlock is a sensitive act that needs a re-authentication within the last 300 seconds (MASTER LOGIN_POLICY/DEFAULT v2)."
    && !/STEP_UP_REQUIRED|POST|\/config\/api/.test(reason), reason);
  t("a bare code still reads as a sentence", S0.stepUpReason("STEP_UP_REQUIRED") === "This act needs you to confirm your sign-in again.");

  stepAnswer = { status: 200, body: { token: "token-c-stepped-up", actor: "rm.user", displayName: "RM User", expiresInSeconds: 600, roles: ["RM"] } };
  seen.length = 0;
  const bTokBefore = await as(B, (S) => S.sessionToken());
  const ok1 = await as(C, (S) => S.stepUp(GW, PW));
  t("step-up POSTs /config/api/auth/step-up with this tab's bearer, JSON, no cookie",
    seen.length === 1 && seen[0].method === "POST" && seen[0].url === "/config/api/auth/step-up" && seen[0].auth === "Bearer token-of-tab-c"
    && seen[0].cookie === null && /application\/json/.test(seen[0].contentType ?? ""), JSON.stringify(seen));
  t("...with the password in the request body only", JSON.parse(seen[0]?.body || "{}").password === PW && !String(seen[0]?.url).includes(PW));
  t("200: the outcome is ok", ok1.ok === true && ok1.status === 200, JSON.stringify(ok1));
  t("200: the re-authenticated token replaced this tab's (memory and sessionStorage)",
    await as(C, (S) => S.sessionToken()) === "token-c-stepped-up" && C.ss.getItem("helix.token") === "token-c-stepped-up");
  t("200: localStorage holds neither token nor the password", !local.snapshot().includes("token-c-stepped-up") && !local.snapshot().includes(PW)
    && local.getItem("helix.token") === null, local.snapshot());
  t("200: the password is nowhere in this tab's sessionStorage", !C.ss.snapshot().includes(PW), C.ss.snapshot());
  t("200: the identity is unchanged (the same person, the same roles)",
    JSON.stringify(await as(C, (S) => S.sessionIdentity())) === JSON.stringify({ actor: "rm.user", roles: ["RM", "ACCESS_ADMIN"] }));
  t("200: another tab's session is untouched", await as(B, (S) => S.sessionToken()) === bTokBefore);

  stepAnswer = { status: 401, body: { status: 401, error: "Unauthorized", message: "Sign-in refused: check the username and password." } };
  seen.length = 0;
  const bad = await as(C, (S) => S.stepUp(GW, "wrong-" + PW));
  t("401 (a wrong password): not ok, the server's own sentence, the token unchanged",
    bad.ok === false && bad.status === 401 && bad.message === "Sign-in refused: check the username and password."
    && await as(C, (S) => S.sessionToken()) === "token-c-stepped-up", JSON.stringify(bad));
  const custom = await as(C, (S) => S.stepUp(GW, "wrong-" + PW, fetch, (st) => `reader says ${st}`));
  t("a refusal is worded by the caller's reader when one is given (api.ts passes errorMessageFrom)",
    custom.ok === false && custom.message === "reader says 401", JSON.stringify(custom));

  stepAnswer = { status: 200, body: { token: "token-of-someone-else", actor: "credit.officer" } };
  const other = await as(C, (S) => S.stepUp(GW, PW));
  t("200 naming another person: refused, this tab's token left as it was",
    other.ok === false && await as(C, (S) => S.sessionToken()) === "token-c-stepped-up", JSON.stringify(other));

  stepAnswer = { status: 200, body: { actor: "rm.user" } };
  const noTok = await as(C, (S) => S.stepUp(GW, PW));
  t("200 with no token: not ok, the token unchanged", noTok.ok === false && await as(C, (S) => S.sessionToken()) === "token-c-stepped-up", JSON.stringify(noTok));

  stepAnswer = { status: 200, body: { token: "token-c-late", actor: "rm.user" } };
  beforeStepAnswer = async () => { await as(C, (S) => S.setSessionToken("token-c-signed-in-again")); };
  const raced = await as(C, (S) => S.stepUp(GW, PW));
  beforeStepAnswer = null;
  t("a sign-in in between wins: the late step-up answer is not swapped in",
    raced.ok === false && await as(C, (S) => S.sessionToken()) === "token-c-signed-in-again", JSON.stringify(raced));

  await as(C, (S) => S.clearSession());
  seen.length = 0;
  const none = await as(C, (S) => S.stepUp(GW, PW));
  t("no session: nothing is sent, not ok", none.ok === false && seen.length === 0, JSON.stringify({ none, seen }));
  await as(C, (S) => S.setSessionToken("token-c-unreachable"));
  const unreach = await as(C, (S) => S.stepUp(deadGw, PW));
  t("an unreachable gateway: not ok (status 0), the token unchanged",
    unreach.ok === false && unreach.status === 0 && await as(C, (S) => S.sessionToken()) === "token-c-unreachable", JSON.stringify(unreach));
  await as(C, (S) => S.clearSession());

  /* ================================================================== 6. the sources */
  console.log("== the sources ==");
  const read = (f) => fs.readFileSync(path.join(SRC, f), "utf8");
  const files = [];
  (function walk(d) { for (const e of fs.readdirSync(d, { withFileTypes: true })) { const p = path.join(d, e.name); if (e.isDirectory()) walk(p); else if (/\.tsx?$/.test(e.name)) files.push(p); } })(SRC);
  const all = files.map((f) => [path.relative(SRC, f), fs.readFileSync(f, "utf8")]);
  const tokenInLocal = all.filter(([, s]) => /localStorage[^;\n]*helix\.token|localStorage[^;\n]*TOKEN_KEY/.test(s));
  t("no source reads or writes a token through localStorage", tokenInLocal.length === 0, tokenInLocal.map(([f]) => f).join(","));
  const tokenLiteral = all.filter(([f, s]) => f !== "session.ts" && /["']helix\.token["']/.test(s));
  t("the token key is named in session.ts only", tokenLiteral.length === 0, tokenLiteral.map(([f]) => f).join(","));
  const storageListeners = all.filter(([, s]) => /addEventListener\(\s*["']storage["']|\bonstorage\b/.test(s));
  t("no source listens to the cross-tab storage event", storageListeners.length === 0, storageListeners.map(([f]) => f).join(","));
  const api = read("api.ts");
  t("api.ts holds no token of its own and no localStorage access (the session module is the one store)",
    !/localStorage/.test(api) && !/let authToken/.test(api) && /from "\.\/session"/.test(api));
  t("auth.logout() in api.ts goes through session.logout with the gateway", /logout: \(\) => sessionLogout\(GATEWAY\)/.test(api));
  const app = read("App.tsx");
  t("App.tsx's Logout calls auth.logout() before it reloads",
    /const onLogout = useCallback\(async \(\) => \{[\s\S]*?await auth\.logout\(\);[\s\S]*?window\.location\.reload\(\);/.test(app));
  t("App.tsx keeps the identity and position in the session module (no helix.actor / helix.ref in localStorage)",
    !/lsSet\("helix\.(actor|roles|token|ref|cp|view)"/.test(app) && !/lsGet\("helix\.(actor|roles|token|ref|cp|view)"/.test(app));
  const S = A.mod;
  t("the session keys are the token, identity, position and last tabs; recent deals are not among them",
    ["helix.token", "helix.actor", "helix.roles", "helix.view", "helix.ref", "helix.cp", "helix.wb.lastTab"].every((k) => S.SESSION_KEYS.includes(k))
    && !S.SESSION_KEYS.some((k) => /recent/i.test(k)));
  t("session.ts has no import statement (dependency-free)", !/^\s*import\s/m.test(read("session.ts")));
  t("api.ts: the step-up POST is exempt from the sign-in-again interceptor (a wrong password is a 401 too)",
    /AUTH_EXEMPT_PATHS = \[[\s\S]*?STEP_UP_PATH,?[\s\S]*?\];/.test(api));
  t("api.ts: call() and postForm() send a step-up-refused request again ONCE, with the re-authenticated token",
    /async function call<T>[\s\S]*?if \(!\(await steppedUp\(path, e, sent\)\)\) throw e;\s*\/\/[^\n]*\n\s*return callOnce<T>\(path, method, body, actor, currentToken\(\)\);/.test(api)
    && /async function postForm<T>[\s\S]*?if \(!\(await steppedUp\(path, e, sent\)\)\) throw e;\s*return postFormOnce<T>\(path, form, actor, currentToken\(\)\);/.test(api));
  t("api.ts: auth.stepUp goes through session.stepUp with the gateway and the human error reader",
    /stepUp: \(password: string\)[^\n]*\n\s*sessionStepUp\(GATEWAY, password, fetch, \(status, statusText, text\) => errorMessageFrom\(status, statusText, text\)\)/.test(api));
  const anon = api.slice(api.indexOf("async function callAnon<T>"), api.indexOf("// ---- authentication ----"));
  t("api.ts: the anonymous portal calls take no part in step-up (callAnon / postFormAnon never call steppedUp)",
    anon.includes("async function postFormAnon<T>") && !/steppedUp/.test(anon), anon.slice(0, 120));
  const dlg = read("StepUpDialog.tsx");
  const dlgCode = dlg.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
  t("StepUpDialog.tsx keeps nothing in browser storage and logs nothing (code, comments aside)",
    !/localStorage|sessionStorage|console\./.test(dlgCode));
  t("StepUpDialog.tsx empties the password field the moment it is sent", /const pw = password;\s*setPassword\(""\);/.test(dlg));
  t("StepUpDialog.tsx is a Modal (DialogShell, Radix) with a password field only under the built-in sign-in",
    /<Modal\b/.test(dlg) && /kind === "builtin" && \(\s*<form/.test(dlg) && /type="password"/.test(dlg) && /kind === "idp"/.test(dlg));
  t("App.tsx mounts the step-up host once, in the internal shell", (app.match(/<StepUpHost \/>/g) ?? []).length === 1);
} finally {
  server.close();
}

const total = pass + fail;
console.log(`\nsession selftest: ${pass} passed, ${fail} failed (${total} cases; minimum ${MIN_CASES})`);
if (fail || total < MIN_CASES) process.exit(1);
