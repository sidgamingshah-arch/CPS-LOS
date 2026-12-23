/**
 * auto_decision_ui.mjs — BDB H.4 / H.6 in a browser, against the running stack (API proof in
 * scripts/e2e_auto_decision_override.py and scripts/e2e_auto_decision_preview.py).
 *   1. Deal Workspace of an AUTOMATED decline, as credit.officer: the people's-review card shows Override… open,
 *      Appeal… blocked with the server's reason (only the RM of record); the Override dialog asks for the decision
 *      and a reason. The officer releases the held applicant notice through Release applicant notice… and the API
 *      confirms the release.
 *   2. The same deal as rm.user (the RM of record): Appeal… open, Override… blocked naming the RM rule.
 *   3. Jurisdictions & Rule Packs as model.risk.officer: a DECLINE_ONLY draft shows IMPACT PREVIEW NOT RECORDED and
 *      opens the automated-decision impact preview — DETERMINISTIC · POLICY, the agreement matrix, never an AI badge.
 *   4. BDB week 3: the Deal Workspace of an AUTOMATED approval (made by scripts/_auto_approve_fixture.py): the
 *      *Automated approval · people's review* card shows DETERMINISTIC · POLICY <code> v<n>, both signers, the
 *      conditions and the QA state, Override… (only DECLINE / approve with conditions — never a plain approve) and
 *      Release applicant notice…, no Appeal…, no AI badge; as rm.user (the RM of record) Override… is blocked.
 * The suite activates its own DECLINE_ONLY pack only for the route and restores OFF before it exits.
 * Usage: node e2e/auto_decision_ui.mjs [screenshot dir]   (Vite on :5173, gateway on :8080)
 */
import { chromePath, loadPlaywright, login } from "./e2e_common.mjs";
const { name: PW_NAME, pw } = loadPlaywright();
const GW = "http://localhost:8080", BASE = "http://localhost:5173";
const OUT = process.argv[2] || "/tmp/auto-decision-ui"; (await import("node:fs")).mkdirSync(OUT, { recursive: true });
const SUF = String(Date.now()).slice(-7);
const SCHEME = `UI${SUF}`, CODE = `w2a_ui_${SUF}`, CAND = `w2a_ui_cand_${SUF}`, AUTHOR = "policy.author.w2a";
async function api(method, path, body, actor = "rm.user") {
  const r = await fetch(GW + path, { method, headers: { "Content-Type": "application/json", "X-Actor": actor }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); let j = null; try { j = t ? JSON.parse(t) : null; } catch { j = t; }
  if (!r.ok) throw new Error(`${method} ${path} ${r.status} ${t.slice(0, 300)}`);
  return j;
}
const results = [];
const ok = (name, cond, detail = "") => { results.push([name, !!cond]); console.log(`  ${cond ? "PASS" : "FAIL"}  ${name}${cond ? "" : "  " + String(detail).slice(0, 400)}`); };
const policy = (mode) => ({ mode, qaSampleRate: 0.1, appealWindowDays: 15, illustrative: true, schemes: [{
  code: SCHEME, label: "W2 UI scheme", scope: { segments: ["SME"] }, currency: "INR", maxAmount: 100000000,
  requiredEvidence: ["spreadConfirmed", "ratingConfirmed"],
  declineWhen: [{ id: "PD_ABOVE", label: "PD above appetite", fact: "rating.pd", op: "GT", value: 0, reasonCode: "DR_PD_ABOVE_APPETITE" }],
  approveWhen: [] }] });
const draft = (code, mode) => api("POST", "/config/api/rulepacks", { jurisdiction: "IN-RBI", type: "AUTO_DECISION_POLICY", code, payload: policy(mode), effectiveFrom: "2026-01-01", rationale: "w2 lane A UI" }, AUTHOR);
async function activate(mode) {
  const d = await draft(CODE, mode);
  await api("POST", `/config/api/rulepacks/${d.id}/signoff?control=policy`, undefined, "policy.betty");
  if (mode !== "OFF" && mode !== "SHADOW") await api("POST", `/config/api/rulepacks/${d.id}/preview-ack`, undefined, "modelrisk.carol");
  return api("POST", `/config/api/rulepacks/${d.id}/signoff?control=model-risk`, undefined, "modelrisk.carol");
}

// ---- fixtures through the API
const rec = await api("POST", "/config/api/masters/ACTOR_ROLE", { recordKey: AUTHOR, jurisdiction: null, payload: { displayName: "W2 author", roles: ["CREDIT_POLICY_AUTHOR"] } }, "config.admin").catch(() => null);
if (rec?.id) await api("POST", `/config/api/masters/records/${rec.id}/approve`, undefined, "config.checker").catch(() => {});
for (const s of ["config", "decision", "counterparty", "origination"]) await fetch(`${GW}/${s}/api/governance/rbac/cache/invalidate`, { method: "POST", headers: { "X-Actor": "config.admin" } }).catch(() => {});
const cand = await draft(CAND, "DECLINE_ONLY");
await activate("DECLINE_ONLY");
let ref;
try {
  const cp = await api("POST", "/counterparty/api/counterparties", { legalName: `AutoDecision UI ${SUF} Ltd`, legalForm: "PRIVATE_LTD", registrationNo: `ADU${SUF}`, jurisdiction: "IN-RBI", segment: "SME", sector: "STEEL", country: "IN", listedEntity: false, regulatedFi: false, pep: false, adverseMedia: false, highRiskJurisdiction: false, complexOwnership: false, rmId: "rm.user" });
  await api("PUT", `/counterparty/api/counterparties/${cp.id}/profile`, { incorporationDate: "2012-04-01", ownershipType: "PRIVATE", customerRiskCategory: "MEDIUM" });
  await api("POST", `/counterparty/api/counterparties/${cp.id}/kyc/verify`, undefined, "compliance.officer").catch(() => {});
  const app = await api("POST", "/origination/api/applications", { counterpartyId: cp.id, counterpartyRef: cp.reference, counterpartyName: cp.legalName, jurisdiction: "IN-RBI", segment: "SME", facilityType: "TERM_LOAN", requestedAmount: 50000000, currency: "INR", tenorMonths: 36, purpose: "Capex", collateralType: "PROPERTY", collateralValue: 40000000, secured: true, scheme: SCHEME });
  ref = app.reference;
  const line = (v) => ({ value: v, sourceDocument: "manually_keyed_by_analyst", sourcePage: "n/a", coordinates: "n/a", confidence: 1.0 });
  const P = (label, a) => { const keys = ["REVENUE", "COGS", "OPERATING_EXPENSES", "DEPRECIATION", "INTEREST_EXPENSE", "TAX", "TOTAL_ASSETS", "CURRENT_ASSETS", "CASH", "CURRENT_LIABILITIES", "SHORT_TERM_DEBT", "LONG_TERM_DEBT", "CURRENT_PORTION_LTD", "NET_WORTH", "CFO"];
    return { label, gaap: "IND_AS", currency: "INR", lines: Object.fromEntries(keys.map((k, i) => [k, line(a[i])])) }; };
  const period = (label) => label === "FY2024"
    ? P(label, [5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 0.2e9, 2.8e9, 0.7e9])
    : P(label, [4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 0.2e9, 2.5e9, 0.6e9]);
  await api("POST", `/origination/api/applications/${ref}/spread`, { periods: [period("FY2024"), period("FY2023")] }, "analyst.user");
  await api("POST", `/origination/api/applications/${ref}/spread/confirm`, undefined, "credit.officer");
  await api("POST", `/risk/api/risk/${ref}/rate`, undefined, "analyst.user");
  await api("POST", `/risk/api/risk/${ref}/rating/confirm`, undefined, "credit.officer");
  await api("POST", `/risk/api/risk/${ref}/capital`, undefined, "credit.ops");
  await api("POST", `/risk/api/risk/${ref}/pricing`, undefined, "rm.user");
  const d = await api("POST", `/decision/api/decisions/${ref}/route`, undefined, "credit.ops");
  ok("fixture: the deal is auto-declined", d.decisionMode === "AUTOMATED" && d.outcome === "DECLINE", JSON.stringify(d).slice(0, 200));
} finally {
  await activate("OFF").catch((e) => console.log(`  NOTE  restore OFF failed: ${e.message}`));
}

const EXE = PW_NAME === "playwright-core" ? chromePath() : undefined;
const browser = await pw.chromium.launch(EXE ? { executablePath: EXE, headless: true, args: ["--no-sandbox"] } : {});
const shot = async (page, name, sel) => {
  try { const el = sel ? page.locator(sel).first() : page; await el.screenshot({ path: `${OUT}/${name}.png`, timeout: 10000 }); }
  catch (e) { console.log(`  NOTE  screenshot ${name} not taken (${String(e?.message ?? e).split("\n")[0]})`); }
};
const CARD = ".card:has-text('Automated decline · people')";
const openCard = async (who) => {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  await login(page, who);
  await page.goto(`${BASE}/#/workspace/${encodeURIComponent(ref)}`);
  await page.waitForSelector(CARD, { timeout: 30000 });
  await page.waitForTimeout(1200);
  return page;
};
const disabled = (page, label) => page.locator(`${CARD} button:has-text("${label}")`).first().isDisabled();

// 1. credit.officer
{
  const page = await openCard("credit.officer");
  const txt = await page.locator(CARD).innerText();
  ok("credit.officer: Override… is open", !(await disabled(page, "Override")), txt);
  ok("credit.officer: Appeal… is blocked with the RM-of-record reason", (await disabled(page, "Appeal")) && /Appeal…\s*(—\s*)?[^\n]*RM of record/i.test(txt), txt);
  ok("the card carries no AI badge", !/AI · |AI-DRAFTED|AI ADVISORY/.test(txt), txt);
  await shot(page, "01-officer-card", CARD);
  await page.click(`${CARD} button:has-text("Override")`);
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
  const dlg = await page.locator('[role="dialog"]').innerText();
  ok("the Override dialog asks for the decision and a reason", /Your decision/.test(dlg) && /reason/i.test(dlg), dlg);
  await shot(page, "02-override-dialog", '[role="dialog"]');
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);
  await page.click(`${CARD} button:has-text("Release applicant notice")`);
  await page.waitForSelector('[role="dialog"] textarea', { timeout: 10000 });
  await page.fill('[role="dialog"] textarea', "Reviewed the automated decline; the customer text is accurate.");
  await page.click('[role="dialog"] button:has-text("Release")');
  let released = [];
  for (let i = 0; i < 30 && released.length === 0; i++) {
    await page.waitForTimeout(500);
    released = (await api("GET", `/decision/api/decisions/${ref}/auto/reversals`)).noticeReleases || [];
  }
  ok("Release applicant notice… records the release by credit.officer", released.length === 1 && released[0].releasedBy === "credit.officer", JSON.stringify(released));
  await page.waitForTimeout(800);
  ok("after the release, the gate says it is already released", await disabled(page, "Release applicant notice"));
  await shot(page, "03-after-release", CARD);
  await page.close();
}
// 2. rm.user (RM of record)
{
  const page = await openCard("rm.user");
  const txt = await page.locator(CARD).innerText();
  ok("rm.user: Appeal… is open", !(await disabled(page, "Appeal")), txt);
  ok("rm.user: Override… is blocked naming the RM rule", (await disabled(page, "Override")) && /Override…\s*(—\s*)?[^\n]*RM of record/i.test(txt), txt);
  await shot(page, "04-rm-card", CARD);
  await page.close();
}
// 3. model.risk.officer on the candidate draft
{
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
  await login(page, "model.risk.officer");
  await page.goto(`${BASE}/#/rulepacks`);
  await page.waitForSelector(`text=${CAND}`, { timeout: 30000 });
  await page.click(`text=${CAND}`);
  await page.waitForSelector("text=IMPACT PREVIEW NOT RECORDED", { timeout: 20000 });
  ok("the AUTO_DECISION_POLICY draft shows IMPACT PREVIEW NOT RECORDED", true);
  await page.click('button:has-text("Open the automated-decision impact preview")');
  await page.waitForSelector('[role="dialog"]:has-text("DETERMINISTIC · POLICY")', { timeout: 60000 });
  await page.waitForTimeout(800);
  const dlg = await page.locator('[role="dialog"]').innerText();
  ok("the preview reads DETERMINISTIC · POLICY with the agreement and the matrix", /DETERMINISTIC · POLICY/.test(dlg) && /Agreement with people/i.test(dlg) && /Candidate would/i.test(dlg), dlg.slice(0, 500));
  ok("the preview carries no AI badge", !/AI · |AI-DRAFTED|AI ADVISORY/.test(dlg), dlg.slice(0, 300));
  ok("the preview offers Record that I reviewed it", /Record that I reviewed it/.test(dlg));
  ok("the prospective model-risk signer may record it (not blocked by the sign-off's own 'not recorded' reason)",
    !(await page.locator('[role="dialog"] button:has-text("Record that I reviewed it")').first().isDisabled()));
  await shot(page, "05-preview", '[role="dialog"]');
  await page.close();
}
// 4. an automated approval (BDB week 3)
{
  const { execFileSync } = await import("node:child_process");
  const { fileURLToPath } = await import("node:url");
  const fixture = fileURLToPath(new URL("../../scripts/_auto_approve_fixture.py", import.meta.url));
  let fx = {};
  try {
    const out = execFileSync("python3", [fixture], { encoding: "utf8", timeout: 600000 }).trim().split("\n");
    fx = JSON.parse(out[out.length - 1]);
  } catch (e) { fx = { error: String(e?.stdout ?? e?.message ?? e).slice(-400) }; }
  ok("fixture: an AUTOMATED approval", fx.decisionMode === "AUTOMATED" && /APPROVE/.test(fx.outcome ?? ""), JSON.stringify(fx));
  if (fx.reference) {
    const ACARD = ".card:has-text('Automated approval · people')";
    const openA = async (who) => {
      const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
      await login(page, who);
      await page.goto(`${BASE}/#/workspace/${encodeURIComponent(fx.reference)}`);
      await page.waitForSelector(ACARD, { timeout: 30000 });
      await page.waitForTimeout(1500);
      return page;
    };
    const page = await openA("cro");
    const txt = await page.locator(ACARD).innerText();
    ok("the approval card reads DETERMINISTIC · POLICY <code> v<n> with both signers",
      txt.toLowerCase().includes(`deterministic · policy ${fx.packCode} v`.toLowerCase()) && /policy\.betty/.test(txt) && /modelrisk\.carol/.test(txt), txt);
    ok("...its conditions and its QA state", /Insurance of the financed assets/.test(txt) && /QA sample/.test(txt), txt);
    ok("...Override… and Release applicant notice…, and no Appeal…",
      /Override…/.test(txt) && /Release applicant notice…/.test(txt) && !/Appeal…/.test(txt), txt);
    ok("...and no AI badge", !/AI · |AI-DRAFTED|AI ADVISORY/.test(txt), txt);
    await shot(page, "06-approval-card", ACARD);
    if (!(await page.locator(`${ACARD} button:has-text("Override")`).first().isDisabled())) {
      await page.click(`${ACARD} button:has-text("Override")`);
      await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
      const dlg = await page.locator('[role="dialog"]').innerText();
      const opts = await page.locator('[role="dialog"] select option, [role="dialog"] [role="option"]').allInnerTexts().catch(() => []);
      ok("the approval Override dialog offers a decline or an approval with conditions, never a plain approve",
        /Override the automated approval/.test(dlg) && !opts.some((o) => /^Approve$/.test(o.trim())), `${dlg.slice(0, 300)} | ${opts.join(" / ")}`);
      await shot(page, "07-approval-override-dialog", '[role="dialog"]');
      await page.keyboard.press("Escape");
    } else {
      ok("cro may override the automated approval (Override… open)", false, txt);
    }
    await page.close();
    const rm = await openA("rm.user");
    const rtxt = await rm.locator(ACARD).innerText();
    ok("rm.user (the RM of record): Override… is blocked naming the RM rule",
      (await rm.locator(`${ACARD} button:has-text("Override")`).first().isDisabled()) && /RM of record/i.test(rtxt), rtxt);
    await rm.close();
  }
}
await browser.close();
const failed = results.filter(([, c]) => !c).length;
console.log(`\n== auto_decision_ui: ${results.length - failed} passed, ${failed} failed ==`);
process.exit(failed ? 1 : 0);
