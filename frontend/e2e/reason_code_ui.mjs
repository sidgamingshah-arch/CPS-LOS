/**
 * reason_code_ui.mjs — the Theme K reason-code pickers in a browser (U1e), against the running stack.
 *   0. Fixture (through the gateway, python _knowledge_harness): two probe RETURN_REASON codes, one active and one
 *      shipped `active: false`; deal A routed to a single signatory (PENDING_APPROVAL); deal B decided APPROVE, so its
 *      workflow is past INTAKE and can be sent back.
 *   1. Decision Cockpit (cro, deal A): Approve offers no reason code; Decline offers exactly the ACTIVE DECLINE_REASON
 *      codes; the chosen code reaches the server and the decision of record carries it.
 *   2. Workflow Tracker (cro, holding WORKFLOW_ADVANCE through CREDIT_COMMITTEE; deal B): the send-back picker offers exactly the usable RETURN_REASON codes — the
 *      active probe, never the inactive one. With no code chosen the body carries no reasonCode key (answered here,
 *      never sent). An unknown code (the body rewritten on its way) is refused by the server in words and nothing
 *      moves. The chosen active code is accepted and lands on the WORKFLOW_SENT_BACK trail.
 *   2b. Deal Structuring (rm.user, deal B): the amendment picker offers exactly the usable AMENDMENT_REASON codes; with
 *      none chosen the propose body has no reasonCode key, with one chosen it carries it (both answered here, never sent).
 *   3. The inactive probe sent directly is refused REASON_CODE_UNKNOWN — the server is the gate.
 * Finally the active probe is retired (a new version with active: false), so the lists are as before.
 * Usage: node e2e/reason_code_ui.mjs [screenshot dir]   (Vite on :5173, gateway on :8080)
 */
import { execFileSync } from "node:child_process";
import path from "node:path";
import { FRONTEND, chromePath, loadPlaywright, login } from "./e2e_common.mjs";
const { name: PW_NAME, pw } = loadPlaywright();
const GW = process.env.E2E_GATEWAY_URL || "http://localhost:8080";
const BASE = process.env.E2E_BASE_URL || "http://localhost:5173";
const OUT = process.argv[2] || "/tmp/reason-code-ui"; (await import("node:fs")).mkdirSync(OUT, { recursive: true });

async function api(method, p, body, actor = "rm.user") {
  const r = await fetch(GW + p, { method, headers: { "Content-Type": "application/json", "X-Actor": actor }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); let j = null; try { j = t ? JSON.parse(t) : null; } catch { j = t; }
  return { status: r.status, data: j };
}
const results = [];
const ok = (name, cond, detail = "") => { results.push([name, !!cond]); console.log(`  ${cond ? "PASS" : "FAIL"}  ${name}${cond ? "" : "  " + String(detail).slice(0, 500)}`); };
const stageOf = (v) => v?.instance?.currentStageKey ?? null;
const usable = (recs) => (Array.isArray(recs) ? recs : [])
  .filter((r) => (!r.status || r.status === "ACTIVE") && r?.payload?.active !== false)
  .map((r) => String(r.recordKey).toUpperCase()).sort();

// ---------------------------------------------------------------- 0. fixture
const SUF = Date.now().toString(36).toUpperCase();
const ON = `RR_U1E_ON_${SUF}`, OFF = `RR_U1E_OFF_${SUF}`;
async function governed(type, key, payload) {
  const s = await api("POST", `/config/api/masters/${type}`, { recordKey: key, jurisdiction: null, payload }, "config.admin");
  if (s.status !== 200) return s;
  return api("POST", `/config/api/masters/records/${s.data.id}/approve`, undefined, "config.checker");
}
const g1 = await governed("RETURN_REASON", ON, { label: `Probe return reason ${SUF}`, active: true, illustrative: true });
const g2 = await governed("RETURN_REASON", OFF, { label: `Inactive probe ${SUF}`, active: false, illustrative: true });
ok("fixture: an active and an inactive probe RETURN_REASON are approved", g1.status === 200 && g2.status === 200,
  JSON.stringify([g1.status, g1.data, g2.status, g2.data]).slice(0, 400));

const py = `
import sys, json
sys.path.insert(0, ${JSON.stringify(path.resolve(FRONTEND, "..", "scripts"))})
import _knowledge_harness as H
from _knowledge_harness import call, must
a = H.make_deal(H.make_cp("RcA", "rm.user"), amount=40_000_000)
d = must(*call("POST", f"/decision/api/decisions/{a}/route", actor="credit.ops"), "route A")
b = H.make_deal(H.make_cp("RcB", "rm.user"), amount=40_000_000)
H.route_and_decide(b, "APPROVE", "Within appetite")
print(json.dumps({"a": a, "aCommittee": bool(d.get("committeeMode")), "b": b}))
`;
let fx = null;
try {
  fx = JSON.parse(execFileSync("python3", ["-c", py], { encoding: "utf8", timeout: 300000 }).trim().split("\n").pop());
} catch (e) { ok("fixture: two probe deals are built", false, String(e?.stdout ?? e?.message ?? e)); }
if (fx) ok("fixture: deal A routed to a single signatory, deal B decided", !!fx.a && !!fx.b && !fx.aCommittee, JSON.stringify(fx));

const EXE = PW_NAME === "playwright-core" ? chromePath() : undefined;
const browser = await pw.chromium.launch(EXE ? { executablePath: EXE, headless: true, args: ["--no-sandbox"] } : {});
const shot = async (page, name, sel) => {
  try { const el = sel ? page.locator(sel).first() : page; await el.screenshot({ path: `${OUT}/${name}.png`, timeout: 10000 }); }
  catch (e) { console.log(`  NOTE  screenshot ${name} not taken (${String(e?.message ?? e).split("\n")[0]})`); }
};
const dialog = (page) => page.locator('[role="dialog"]').last();
const pickerOptions = async (page, label) => {
  const sel = dialog(page).locator(`label.field:has-text("${label}") select, .field:has-text("${label}") select`).first();
  if (!(await sel.count())) return null;
  return (await sel.locator("option").evaluateAll((os) => os.map((o) => o.value))).filter(Boolean).sort();
};
const open = async (who, hash, waitText) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 } });
  const page = await context.newPage();
  await login(page, who);
  await page.goto(`${BASE}/#/${hash}`);
  await page.locator(`.content button:has-text("${waitText}")`).first().waitFor({ state: "visible", timeout: 30000 });
  await page.waitForTimeout(1000);
  return { context, page };
};

try {
  if (fx && !fx.aCommittee) {
    // ---------------------------------------------------------------- 1. decide
    const declines = usable((await api("GET", "/config/api/masters/DECLINE_REASON")).data);
    const { context, page } = await open("cro", `cockpit/${fx.a}`, "Decline");
    await page.locator('.content button:has-text("Approve")').first().click();
    await dialog(page).waitFor({ timeout: 10000 });
    ok("Approve offers no reason code", (await pickerOptions(page, "reason code")) === null);
    await dialog(page).locator('button:has-text("Cancel")').click();
    await page.waitForTimeout(400);
    await page.locator('.content button:has-text("Decline")').first().click();
    await dialog(page).waitFor({ timeout: 10000 });
    const offered = await pickerOptions(page, "Decline reason code");
    ok("Decline offers exactly the ACTIVE DECLINE_REASON codes", JSON.stringify(offered) === JSON.stringify(declines),
      `${JSON.stringify(offered)} vs ${JSON.stringify(declines)}`);
    const chosen = declines[0];
    let sent = null;
    page.on("request", (r) => { if (r.method() === "POST" && /\/decisions\/[^/]+\/decide$/.test(r.url())) sent = r.postDataJSON(); });
    await dialog(page).locator("textarea").first().fill("Leverage above appetite (browser probe)");
    await dialog(page).locator('.field:has-text("Decline reason code") select').first().selectOption(chosen);
    await shot(page, "01-decline-picker", '[role="dialog"]');
    await dialog(page).locator('button:has-text("Record: Decline")').click();
    await page.waitForTimeout(2500);
    ok("the chosen code is in the decide body", sent?.reasonCode === chosen && sent?.outcome === "DECLINE", JSON.stringify(sent));
    const latest = (await api("GET", `/decision/api/decisions/${fx.a}`)).data;
    ok("the decision of record carries it", Array.isArray(latest?.reasonCodes) && latest.reasonCodes.includes(chosen),
      JSON.stringify(latest).slice(0, 400));
    await context.close();
  }

  if (fx) {
    // ---------------------------------------------------------------- 2. send-back
    const returns = usable((await api("GET", "/config/api/masters/RETURN_REASON")).data);
    ok("fixture: the API offers the active probe and not the inactive one", returns.includes(ON) && !returns.includes(OFF), JSON.stringify(returns));
    const { context, page } = await open("cro", `workflowtracker/${fx.b}`, "Send back to");
    const openSendBack = async () => {
      await page.locator('.content button:has-text("Send back to")').first().click();
      await dialog(page).waitFor({ timeout: 10000 });
      await dialog(page).locator('.field:has-text("Send back to") select').first().selectOption("INTAKE");
      await dialog(page).locator("textarea").first().fill("Documents to complete (browser probe)");
    };
    await openSendBack();
    const offered = await pickerOptions(page, "Send-back reason code");
    ok("the send-back picker offers exactly the usable RETURN_REASON codes (the inactive probe absent)",
      JSON.stringify(offered) === JSON.stringify(returns) && !offered.includes(OFF), `${JSON.stringify(offered)} vs ${JSON.stringify(returns)}`);
    await shot(page, "02-send-back-picker", '[role="dialog"]');

    // (a) no code chosen: answered here, never sent; the body has no reasonCode key.
    let body = null;
    const sendBackUrl = `**/workflow/api/workflow/instances/${fx.b}/send-back`;
    await page.route(sendBackUrl, async (route) => {
      body = route.request().postDataJSON();
      await route.fulfill({ status: 409, contentType: "application/json", body: JSON.stringify({ message: "held by the browser probe" }) });
    });
    await dialog(page).locator('button:has-text("Send back")').last().click();
    await page.waitForTimeout(1500);
    ok("with no code chosen the body carries no reasonCode key", body && !("reasonCode" in body) && body.toStageKey === "INTAKE",
      JSON.stringify(body));
    await page.unroute(sendBackUrl);

    // (b) an unknown code (rewritten on its way) is refused by the server in words; nothing moves.
    const before = (await api("GET", `/workflow/api/workflow/instances/${fx.b}`)).data;
    await page.route(sendBackUrl, async (route) => {
      const b = route.request().postDataJSON();
      await route.continue({ postData: JSON.stringify({ ...b, reasonCode: `RR_U1E_UNKNOWN_${SUF}` }) });
    });
    let refusedWith = null;
    const onResp = async (r) => { if (r.url().endsWith(`/instances/${fx.b}/send-back`)) refusedWith = { status: r.status(), text: await r.text().catch(() => "") }; };
    page.on("response", onResp);
    await openSendBack();
    await dialog(page).locator('.field:has-text("Send-back reason code") select').first().selectOption(ON);
    await dialog(page).locator('button:has-text("Send back")').last().click();
    await page.waitForTimeout(2500);
    page.off("response", onResp);
    ok("an unknown code is refused by the server 400 REASON_CODE_UNKNOWN", refusedWith?.status === 400
      && /REASON_CODE_UNKNOWN/.test(refusedWith?.text ?? ""), JSON.stringify(refusedWith).slice(0, 400));
    const txt = await page.locator("body").innerText();
    ok("...and the screen states it in words", /is not an active RETURN_REASON code/.test(txt), txt.slice(-800));
    const after = (await api("GET", `/workflow/api/workflow/instances/${fx.b}`)).data;
    ok("...and nothing moved", stageOf(before) && stageOf(before) === stageOf(after) && stageOf(after) !== "INTAKE",
      `${stageOf(before)} → ${stageOf(after)}`);
    await page.unroute(sendBackUrl);

    // (c) the chosen active code reaches the server and is recorded.
    let sent = null;
    page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith(`/instances/${fx.b}/send-back`)) sent = r.postDataJSON(); });
    await openSendBack();
    await dialog(page).locator('.field:has-text("Send-back reason code") select').first().selectOption(ON);
    await dialog(page).locator('button:has-text("Send back")').last().click();
    await page.waitForTimeout(2500);
    ok("the chosen code is in the send-back body", sent?.reasonCode === ON, JSON.stringify(sent));
    const moved = (await api("GET", `/workflow/api/workflow/instances/${fx.b}`)).data;
    ok("the send-back is accepted (the case is back at INTAKE)", stageOf(moved) === "INTAKE", stageOf(moved));
    const trail = (await api("GET", `/workflow/api/audit?subjectType=WorkflowInstance&subjectId=${fx.b}&eventType=WORKFLOW_SENT_BACK`)).data;
    const ev = (Array.isArray(trail) ? trail : []).filter((e) => e.eventType === "WORKFLOW_SENT_BACK");
    ok("WORKFLOW_SENT_BACK carries the code", ev.some((e) => (e.detail || {}).reasonCode === ON), JSON.stringify(ev).slice(0, 400));
    await context.close();
  }

  if (fx) {
    // ---------------------------------------------------------------- 2b. amendment (answered here, never sent)
    const amends = usable((await api("GET", "/config/api/masters/AMENDMENT_REASON")).data);
    const { context, page } = await open("rm.user", `structuring/${fx.b}`, "Propose amendment");
    const card = page.locator('[data-reason-code-picker="AMENDMENT_REASON"]').first();
    const offered = (await card.locator("option").evaluateAll((os) => os.map((o) => o.value))).filter(Boolean).sort();
    ok("the amendment picker offers exactly the usable AMENDMENT_REASON codes", JSON.stringify(offered) === JSON.stringify(amends),
      `${JSON.stringify(offered)} vs ${JSON.stringify(amends)}`);
    const bodies = [];
    await page.route(`**/decision/api/amendments/${fx.b}/propose`, async (route) => {
      bodies.push(route.request().postDataJSON());
      await route.fulfill({ status: 409, contentType: "application/json", body: JSON.stringify({ message: "held by the browser probe" }) });
    });
    const facSel = page.locator('.field:has-text("Facility") select').first();
    const fac = (await facSel.locator("option").evaluateAll((os) => os.map((o) => o.value))).filter(Boolean)[0];
    await facSel.selectOption(fac);
    await page.locator('.field:has-text("New amount") input').first().fill("45000000");
    await page.locator('.field:has-text("Reason") input').first().fill("growth (browser probe)");
    await page.locator('.content button:has-text("Propose amendment")').first().click();
    await page.waitForTimeout(1200);
    await card.locator("select").selectOption(amends[0]);
    await page.locator('.content button:has-text("Propose amendment")').first().click();
    await page.waitForTimeout(1200);
    ok("an amendment with no code carries no reasonCode key; with one chosen it carries it",
      bodies.length === 2 && !("reasonCode" in bodies[0]) && bodies[1].reasonCode === amends[0], JSON.stringify(bodies));
    await shot(page, "03-amendment-picker", '[data-reason-code-picker="AMENDMENT_REASON"]');
    await context.close();
  }

  // ---------------------------------------------------------------- 3. the server is the gate
  const off = await api("POST", `/workflow/api/workflow/instances/${fx?.b ?? "NONE"}/send-back`,
    { toStageKey: "INTAKE", note: "probe", reasonCode: OFF }, "credit.ops");
  ok("the inactive probe sent directly is refused REASON_CODE_UNKNOWN", off.status === 400 && /REASON_CODE_UNKNOWN/.test(JSON.stringify(off.data)),
    JSON.stringify(off).slice(0, 300));
} catch (e) {
  ok("the suite ran to its end", false, String(e?.message ?? e).split("\n").slice(0, 4).join(" | "));
} finally {
  await browser.close();
  // Retire the active probe so the lists offered are as before this run.
  const r = await governed("RETURN_REASON", ON, { label: `Probe return reason ${SUF}`, active: false, illustrative: true });
  ok("cleanup: the active probe is retired (active: false)", r.status === 200, JSON.stringify(r).slice(0, 300));
}
const failed = results.filter(([, c]) => !c).length;
console.log(`\n== reason_code_ui: ${results.length - failed} passed, ${failed} failed ==`);
process.exit(failed ? 1 : 0);
