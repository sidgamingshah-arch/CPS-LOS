#!/usr/bin/env node
/**
 * U3a — the bank's own application page #/portal/apply, in the browser. STACK-FREE: a private Vite dev server on an
 * OS-assigned port (stackfree_common.mjs) serves the real app; every gateway request is answered by this suite's
 * Playwright route, so no Helix service is started or reached.
 *
 *   S. The external shell: no sidebar, no account menu, no sign-in; with a bearer seeded in sessionStorage, no portal
 *      request carries Authorization or X-Actor.
 *   O. The page closed: the refusal's sentence, no form, no code shown.
 *   F. The form's lists and caps; an oversize file and one file too many are refused on the page and never sent.
 *   E. An edit while the check question is read discards that question; the edited body goes under a new code.
 *   C. The check question appears; the answer goes in X-Captcha-Token; the body's keys are exactly the door's; the
 *      code is 43 base64url characters; a refusal is its sentence (no code); a retry resends the SAME code and body.
 *   M. (Tier 2) From an INFORMATION_REQUIRED status view, a missing document is sent with the code in the body.
 *   R. The receipt shows the code once; status sends the code in the BODY; the URL and hash never hold it; no storage
 *      holds it after the flow; INFORMATION_REQUIRED lists the document types; an unknown code is its sentence.
 *
 *   node e2e/portal_application_ui.mjs
 */
import { GATEWAY_ORIGIN, startVite, launchBrowser, reporter, fakeGateway } from "./stackfree_common.mjs";

const R = reporter("portal application page (stack-free)");
const vite = await startVite();
let browser;

const P = "/origination/api/portal/applications";
const FORM = {
  jurisdictions: ["IN-RBI"], facilityTypes: ["TERM_LOAN", "WORKING_CAPITAL"], facilityTypeEntry: "LIST",
  segments: ["SME", "MID_CORPORATE"], requiredDocuments: ["FINANCIAL_STATEMENT", "KYC_ID"], maxDocuments: 2,
  maxDocumentBytes: 2048, captcha: { required: true, provider: "builtin" },
};
const CLOSED = "PORTAL_APPLICATIONS_CLOSED: Applications through this page are not open";
const VIEW = (status, required = []) => ({
  applicationRef: "HLX-2026-PORTAL1", status, documentsRequired: required,
  documents: [{ declaredType: "FINANCIAL_STATEMENT", status: "RECEIVED" }], receivedAt: "2026-12-24T10:00:00.000Z",
});
const BODY_KEYS = ["application", "customer", "documents", "token"];
// The door's closed nested keys (PortalApplicationService CUSTOMER_KEYS / APPLICATION_KEYS / DOCUMENT_KEYS).
const CUSTOMER_KEYS = ["legalName", "legalForm", "registrationNo", "pan", "gstin", "lei", "cin", "jurisdiction",
  "segment", "sector", "country"];
const APPLICATION_KEYS = ["facilityType", "requestedAmount", "currency", "tenorMonths", "purpose", "collateralType",
  "collateralValue", "secured"];
const DOCUMENT_KEYS = ["fileName", "declaredType", "contentType", "contentBase64"];
/** The first nested key the real door would refuse (400 PORTAL_FIELD_UNKNOWN), or null. */
function unknownNested(b) {
  const out = [];
  for (const k of Object.keys(b?.customer ?? {})) if (!CUSTOMER_KEYS.includes(k)) out.push(`customer.${k}`);
  for (const k of Object.keys(b?.application ?? {})) if (!APPLICATION_KEYS.includes(k)) out.push(`application.${k}`);
  (b?.documents ?? []).forEach((d, i) => {
    for (const k of Object.keys(d ?? {})) if (!DOCUMENT_KEYS.includes(k)) out.push(`documents[${i}].${k}`);
  });
  return out[0] ?? null;
}
const B64URL43 = /^[A-Za-z0-9_-]{43}$/;

function gatewayFor(state) {
  return async (req) => {
    if (req.path === "/config/api/security/mode") return { json: { mode: "none", oidc: false, ldap: false, secured: false } };
    if (req.path === `${P}/form`) return state.closed ? { status: 409, json: { status: 409, message: CLOSED } } : { json: FORM };
    if (req.path === `${P}/captcha` && req.method === "POST") {
      if (state.slowCaptcha) await new Promise((r) => setTimeout(r, 800));
      state.challenges = (state.challenges ?? 0) + 1;
      return { json: { provider: "builtin", required: true, challengeId: `ch-${state.challenges}`, question: "What is 2 + 3?" } };
    }
    if (req.path === P && req.method === "POST") {
      state.submits = (state.submits ?? 0) + 1;
      // As the real door: an unknown nested key is refused before anything else.
      const extra = unknownNested(JSON.parse(req.body ?? "{}"));
      if (extra) return { status: 400, json: { status: 400, message: `PORTAL_FIELD_UNKNOWN: '${extra}' is not a field of the application` } };
      if (state.refuseFirst && state.submits === 1) {
        return { status: 400, json: { status: 400, message: "CAPTCHA_WRONG_ANSWER: Answer the new check question and send again" } };
      }
      return { json: VIEW(state.submitStatus ?? "RECEIVED", state.submitRequired ?? []) };
    }
    if (req.path === `${P}/more-documents` && req.method === "POST") {
      state.more = (state.more ?? 0) + 1;
      const v = VIEW("RECEIVED");
      v.documents.push({ declaredType: "KYC_ID", status: "RECEIVED" });
      return { json: v };
    }
    if (req.path === `${P}/status` && req.method === "POST") {
      const b = JSON.parse(req.body ?? "{}");
      if (state.knownCode && b.token === state.knownCode) return { json: VIEW("INFORMATION_REQUIRED", ["KYC_ID"]) };
      return { status: 404, json: { status: 404, message: "PORTAL_APPLICATION_NOT_FOUND: No application is held for that tracking code" } };
    }
    if (req.method === "GET") return { json: [] };
    return undefined;
  };
}

async function open(state, { seedBearer = true } = {}) {
  const context = await browser.newContext();
  const log = await fakeGateway(context, gatewayFor(state));
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
  if (seedBearer) {
    await page.addInitScript(() => {
      sessionStorage.setItem("helix.token", "seeded.internal.bearer");
      sessionStorage.setItem("helix.actor", "rm.user");
    });
  }
  await page.goto(`${vite.base}/#/portal/apply`);
  await page.waitForSelector("[data-portal-application]", { timeout: 30000 });
  return { context, page, log, errors };
}

const portalReqs = (log) => log.filter((r) => r.path.startsWith(P));
const headersClean = (log) => portalReqs(log).every((r) => r.auth === null && r.actor === null);

try {
  browser = await launchBrowser();

  R.section("S/O. the external shell, closed");
  {
    const st = { closed: true };
    const { context, page, log, errors } = await open(st);
    await page.waitForSelector(".refusal, [role=alert], .refusal-notice", { timeout: 15000 }).catch(() => {});
    await page.waitForTimeout(400);
    const text = await page.locator("[data-portal-application]").innerText();
    R.check("the external shell renders: no sidebar, no account menu, no sign-in",
      (await page.locator("[data-portal-application-shell]").count()) === 1
      && (await page.locator(".sidebar, .step-sidebar, nav.sidebar, .topbar").count()) === 0
      && (await page.locator('button:has-text("Sign in")').count()) === 0
      && (await page.locator('[aria-label*="ccount"]').count()) === 0, text.slice(0, 300));
    R.check("the closed page shows the refusal's sentence (no code), and no form",
      text.includes("Applications through this page are not open") && !text.includes("PORTAL_APPLICATIONS_CLOSED")
      && (await page.locator('input[aria-label="Documents"]').count()) === 0, text.slice(0, 300));
    R.check("with a bearer in sessionStorage, no portal request carries Authorization or X-Actor",
      portalReqs(log).length >= 1 && headersClean(log), JSON.stringify(portalReqs(log)));
    R.check("no page error", errors.length === 0, errors.join(" | "));
    await context.close();
  }

  R.section("F/C/R. apply, a refused send, a retry, the receipt, status");
  {
    const st = { refuseFirst: true, submitStatus: "INFORMATION_REQUIRED", submitRequired: ["KYC_ID"] };
    const { context, page, log, errors } = await open(st);
    await page.waitForSelector('input[aria-label="Documents"]', { timeout: 15000 });
    const text = await page.locator("[data-portal-application]").innerText();
    R.check("the form states the required documents and the cap",
      text.toLowerCase().includes("required: financial statement, kyc id") && text.includes("At most 2 files"),
      text.slice(0, 600));
    const opts = async (label) => page.locator(`select[aria-label="${label}"] option`).allInnerTexts();
    R.check("the form's lists are what the selects offer (jurisdiction, segment, facility type)",
      JSON.stringify(await opts("Jurisdiction")) === JSON.stringify(["IN-RBI"])
      && JSON.stringify(await opts("Segment")) === JSON.stringify(["Choose…", "SME", "Mid corporate"])
      && (await opts("Facility type")).length === 3, JSON.stringify([await opts("Jurisdiction"), await opts("Segment"), await opts("Facility type")]));
    // caps
    const big = { name: "big.pdf", mimeType: "application/pdf", buffer: Buffer.alloc(4096, 65) };
    await page.setInputFiles('input[aria-label="Documents"]', [big]);
    await page.waitForTimeout(200);
    const t2 = await page.locator("[data-portal-application]").innerText();
    R.check("an oversize file is refused on the page", t2.includes("big.pdf is larger than"), t2.slice(0, 800));
    const f = (n) => ({ name: n, mimeType: "text/plain", buffer: Buffer.from(`content of ${n}`) });
    await page.setInputFiles('input[aria-label="Documents"]', [f("a.txt"), f("b.txt"), f("c.txt")]);
    await page.waitForTimeout(200);
    R.check("one file too many is refused on the page",
      (await page.locator("[data-portal-application]").innerText()).includes("At most 2 documents"));
    await page.setInputFiles('input[aria-label="Documents"]', [f("fs.txt")]);
    await page.waitForTimeout(200);
    const typeSel = page.locator('select[aria-label="Document type of fs.txt"]');
    if (await typeSel.count()) await typeSel.selectOption("FINANCIAL_STATEMENT");
    await page.getByLabel("Legal name").fill("Applicant Looms Pvt Ltd");
    await page.getByLabel("Requested amount").fill("1500000");
    await page.getByRole("button", { name: "Continue" }).click();
    await page.waitForSelector('input[aria-label="Check answer"]', { timeout: 10000 });
    R.check("the check question appears", (await page.locator("[data-portal-application]").innerText()).includes("What is 2 + 3?"));
    R.check("nothing was sent before the check question (no oversize file, no submit)",
      portalReqs(log).filter((r) => r.path === P).length === 0);
    await page.fill('input[aria-label="Check answer"]', "5");
    await page.getByRole("button", { name: "Send application" }).click();
    await page.waitForFunction(() => document.body.innerText.includes("Answer the new check question"), null, { timeout: 10000 });
    const t3 = await page.locator("[data-portal-application]").innerText();
    R.check("a refusal renders as its sentence (no code)",
      t3.includes("Answer the new check question and send again") && !t3.includes("CAPTCHA_WRONG_ANSWER"), t3.slice(-400));
    const sub1 = portalReqs(log).filter((r) => r.path === P)[0];
    const b1 = JSON.parse(sub1.body);
    R.check("the submit body's keys are exactly the door's", JSON.stringify(Object.keys(b1).sort()) === JSON.stringify(BODY_KEYS),
      Object.keys(b1).join(","));
    R.check("the nested keys are the door's own (no key the door refuses), with legalName and requestedAmount",
      unknownNested(b1) === null && "legalName" in (b1.customer ?? {}) && "requestedAmount" in (b1.application ?? {}),
      unknownNested(b1) ?? "");
    R.check("the tracking code is 43 base64url characters", B64URL43.test(b1.token), b1.token);
    R.check("the oversize file was never sent", !sub1.body.includes("big.pdf") && b1.documents.length === 1);
    // retry: a new question, the same code and body
    await page.getByRole("button", { name: "Continue" }).click();
    await page.waitForSelector('input[aria-label="Check answer"]', { timeout: 10000 });
    await page.fill('input[aria-label="Check answer"]', "5");
    await page.getByRole("button", { name: "Send application" }).click();
    await page.waitForSelector("[data-tracking-code]", { timeout: 10000 });
    const subs = portalReqs(log).filter((r) => r.path === P);
    R.check("the retry resends the SAME code and body", subs.length === 2 && subs[0].body === subs[1].body);
    const code = await page.locator("[data-tracking-code]").inputValue();
    R.check("the receipt shows the code once", code === b1.token && (await page.locator("[data-tracking-code]").count()) === 1);
    const t4 = await page.locator("[data-portal-application]").innerText();
    R.check("INFORMATION_REQUIRED lists the document types", t4.includes("Still needed") && t4.includes("KYC ID"), t4.slice(0, 600));
    R.check("the URL and hash never hold the code", !page.url().includes(code) && page.url().endsWith("#/portal/apply"), page.url());
    await page.getByRole("tab", { name: "Check an application" }).click();
    await page.getByRole("tab", { name: "Apply" }).click();
    R.check("switching tabs and back keeps the receipt and its code (shown until the applicant says it is kept)",
      (await page.locator("[data-tracking-code]").inputValue()) === code);
    await page.getByRole("button", { name: "I have kept it" }).click();
    R.check("after 'I have kept it' the code is no longer on the page",
      !(await page.content()).includes(code));
    // status
    st.knownCode = code;
    await page.getByRole("tab", { name: "Check an application" }).click();
    await page.getByLabel("Tracking code", { exact: true }).fill(code);
    await page.getByRole("button", { name: "Check" }).click();
    await page.waitForSelector("[data-check-mode] [data-applicant-view]", { timeout: 10000 });
    const sreq = portalReqs(log).filter((r) => r.path === `${P}/status`).pop();
    R.check("status sends the code in the BODY, never the URL",
      JSON.parse(sreq.body).token === code && !sreq.path.includes(code) && !(sreq.query ?? "").includes(code));
    R.check("…and shows INFORMATION_REQUIRED with the type still needed",
      (await page.locator("[data-check-mode] [data-applicant-view]").innerText()).includes("KYC ID"));
    // Tier 2: the missing document, sent later from the status view
    await page.waitForSelector("[data-more-documents]", { timeout: 10000 });
    await page.setInputFiles('input[aria-label="Missing documents"]', [f("kyc.txt")]);
    await page.waitForTimeout(200);
    await page.locator('select[aria-label="Document type of kyc.txt"]').selectOption("KYC_ID");
    await page.locator("[data-more-documents]").getByRole("button", { name: "Continue" }).click();
    await page.waitForSelector('input[aria-label="Check answer (documents)"]', { timeout: 10000 });
    await page.fill('input[aria-label="Check answer (documents)"]', "5");
    await page.getByRole("button", { name: "Send documents" }).click();
    await page.waitForFunction(() => !document.querySelector("[data-more-documents]"), null, { timeout: 10000 });
    const mreq = portalReqs(log).filter((r) => r.path === `${P}/more-documents`).pop();
    const mb = mreq ? JSON.parse(mreq.body) : {};
    R.check("a missing document is sent with the code in the BODY (keys token, documents), never the URL",
      mreq && mb.token === code && JSON.stringify(Object.keys(mb).sort()) === '["documents","token"]'
      && mb.documents.length === 1 && mb.documents[0].declaredType === "KYC_ID" && !mreq.path.includes(code), mreq?.body?.slice(0, 200));
    R.check("…and the view is the server's answer (RECEIVED, the panel gone)",
      (await page.locator('[data-check-mode] [data-applicant-view] > .row').first().innerText()).includes("Received")
      && !(await page.locator('[data-check-mode] [data-applicant-view]').last().innerText()).includes("Still needed")
      && (await page.locator('[data-check-mode] [data-applicant-view] li').count()) === 2
      && (await page.locator("[data-more-documents]").count()) === 0);
    await page.getByLabel("Tracking code", { exact: true }).fill("not-a-known-code");
    await page.getByRole("button", { name: "Check" }).click();
    await page.waitForFunction(() => document.body.innerText.includes("No application is held for that tracking code"), null, { timeout: 10000 });
    R.check("an unknown code is its sentence, no code prefix",
      !(await page.locator("[data-portal-application]").innerText()).includes("PORTAL_APPLICATION_NOT_FOUND"));
    const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }));
    R.check("no storage holds the code after the flow", !stored.includes(code), stored.slice(0, 300));
    R.check("the URL never held the code", !page.url().includes(code));
    R.check("no portal request carried Authorization or X-Actor", headersClean(log));
    R.check("no page error", errors.length === 0, errors.join(" | "));
    await context.close();
  }

  R.section("E. an edit while a send is in flight is never sent stale");
  {
    const st = { slowCaptcha: true };
    const { context, page, log, errors } = await open(st, { seedBearer: false });
    await page.waitForSelector('input[aria-label="Documents"]', { timeout: 15000 });
    await page.getByLabel("Legal name").fill("Before Edit Ltd");
    await page.getByRole("button", { name: "Continue" }).click();
    await page.waitForTimeout(150);
    await page.getByLabel("Legal name").fill("After Edit Ltd");      // while the check question is being read
    await page.waitForTimeout(1500);
    R.check("the question read for the old code is discarded (no answer field)",
      (await page.locator('input[aria-label="Check answer"]').count()) === 0);
    st.slowCaptcha = false;
    await page.getByRole("button", { name: "Continue" }).click();
    await page.waitForSelector('input[aria-label="Check answer"]', { timeout: 10000 });
    await page.fill('input[aria-label="Check answer"]', "5");
    await page.getByRole("button", { name: "Send application" }).click();
    await page.waitForSelector("[data-tracking-code]", { timeout: 10000 });
    const caps = portalReqs(log).filter((r) => r.path === `${P}/captcha`).map((r) => JSON.parse(r.body).token);
    const sub = JSON.parse(portalReqs(log).filter((r) => r.path === P).pop().body);
    R.check("the edited body is the one sent, under a NEW code (the question for it, not the old one)",
      sub.customer.legalName === "After Edit Ltd" && caps.length === 2 && caps[0] !== caps[1] && sub.token === caps[1],
      JSON.stringify({ caps, name: sub.customer.legalName }));
    R.check("no page error", errors.length === 0, errors.join(" | "));
    await context.close();
  }

  R.section("C2. the check-question header");
  {
    const st = {};
    const { context, page, errors } = await open(st, { seedBearer: false });
    const captured = [];
    page.on("request", (r) => { if (r.url().startsWith(GATEWAY_ORIGIN + P) && r.method() === "POST") captured.push(r); });
    await page.waitForSelector('input[aria-label="Documents"]', { timeout: 15000 });
    R.check("with no session at all, the page still opens without a sign-in", (await page.locator('button:has-text("Sign in")').count()) === 0
      && (await page.locator("[data-portal-application-shell]").count()) === 1);
    await page.getByLabel("Legal name").fill("Header Check Ltd");
    await page.getByRole("button", { name: "Continue" }).click();
    await page.waitForSelector('input[aria-label="Check answer"]', { timeout: 10000 });
    await page.fill('input[aria-label="Check answer"]', "5");
    await page.getByRole("button", { name: "Send application" }).click();
    await page.waitForSelector("[data-tracking-code]", { timeout: 10000 });
    const sub = captured.find((r) => new URL(r.url()).pathname === P);
    const h = sub ? await sub.allHeaders() : {};
    R.check("the answer goes in X-Captcha-Token as <challengeId>:<answer>", h["x-captcha-token"] === "ch-1:5", JSON.stringify(h));
    R.check("…and the code is never in a header or the URL",
      sub && !Object.values(h).some((v) => B64URL43.test(String(v))) && !sub.url().includes(JSON.parse(sub.postData()).token));
    R.check("no page error", errors.length === 0, errors.join(" | "));
    await context.close();
  }
} catch (e) {
  R.check("the suite ran to completion", false, String(e?.stack ?? e));
} finally {
  await browser?.close().catch(() => {});
  await vite.close().catch(() => {});
}
process.exit(R.done(25) ? 0 : 1);
