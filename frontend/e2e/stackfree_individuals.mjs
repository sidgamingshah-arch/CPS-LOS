#!/usr/bin/env node
/**
 * Theme P — the screens a natural person's data reaches, in the browser. STACK-FREE: a private Vite dev server on an
 * OS-assigned port (stackfree_common.mjs) serves e2e/stackfree/harness-individuals.html; every gateway request is
 * answered by this suite's Playwright route, so no Helix service is started or reached.
 *
 *   D. Data protection → Data-subject requests: the register dialog carries an "Individual reference" field, sent as the
 *      INDIVIDUAL_REF identifier (a guarantor's, UBO's or key person's register rows are matched by it, never by the
 *      counterparty reference). An ERASURE names the counterparty reference OR the individual reference (or both),
 *      the hub's own rule (DataProtectionHubService.ERASURE_SUBJECT_KINDS): with neither, Register stays disabled and the
 *      rule is stated; with only the individual reference, or only the counterparty reference, it is sent. An ACCESS
 *      sends every reference it is given and needs neither.
 *   P. People → the ID&V card: after a manual check is recorded the file picker is mounted afresh, so its native input
 *      holds nothing and choosing the SAME file again (a re-record after a rejection) is a change the browser reports.
 *      The suite chooses that file as Chromium does from its file dialog: a change event only when the selection
 *      differs from what the input already holds.
 *
 *   R. People → a PROMOTER holder absorbed as UBO names the UBO graph node before 'Link person' sends; the individuals
 *      policy unread is stated as not shown on the screening card, never as 'not configured'.
 *   S. People → the person's screening chip (the server's state, verbatim) and the connected-exposure card: a group in two
 *      currencies states its basis and Not stated (never a 0 or a sum), and the groups are shown apart.
 *
 *   node e2e/stackfree_individuals.mjs
 */
import { startVite, launchBrowser, fakeGateway, reporter, until } from "./stackfree_common.mjs";

const R = reporter("stack-free individuals suite");
const vite = await startVite();
let browser;

const IND = "IND-AB12CD34", CP = "CP-0000777";
const posts = (log, path) => log.filter((r) => r.method === "POST" && r.path === path);
const bodyOf = (r) => { try { return JSON.parse(r?.body ?? "null"); } catch { return null; } };

try {
  browser = await launchBrowser();

  /* ================================================================== D. data-subject requests */
  R.section("D. Data protection: register a data-subject request");
  {
    const context = await browser.newContext({ viewport: { width: 1400, height: 950 } });
    const registered = [];
    const log = await fakeGateway(context, (req) => {
      if (req.path === "/counterparty/api/privacy/overview") return { json: { masters: {}, services: [], statement: "harness" } };
      if (req.path === "/counterparty/api/privacy/requests" && req.method === "GET") return { json: registered };
      if (req.path === "/counterparty/api/privacy/requests" && req.method === "POST") {
        const b = bodyOf(req) ?? {};
        const row = { id: registered.length + 1, reference: `DSR-H${registered.length + 1}`, requestType: b.requestType,
          subjectName: b.subjectName, identifiers: b.identifiers ?? {}, receivedOn: "2026-12-22", dueOn: "2027-01-21",
          status: "OPEN", handler: req.actor, registeredBy: req.actor, exportCount: 0 };
        registered.push(row);
        return { json: row };
      }
      return undefined;
    });
    const page = await context.newPage();
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    await page.goto(`${vite.base}/e2e/stackfree/harness-individuals.html?s=dsr&actor=dpo.user&roles=DATA_PROTECTION_OFFICER`);
    await page.locator('[role="tab"]:has-text("Data-subject requests"), .tabs button:has-text("Data-subject requests")').first().click();
    await page.waitForSelector('button:has-text("Register request")');
    const card = page.locator(".card", { has: page.locator('button:has-text("Register request")') }).first();
    const dialog = page.locator(".qc-modal");
    const registerBtn = () => dialog.locator('.qc-foot button:has-text("Register")');
    // a Field is a <label class="field"> whose .lbl is the label (plus " *" when required) around its control
    const field = (label) => dialog.locator("label.field")
      .filter({ has: page.locator(".lbl", { hasText: new RegExp(`^${label}( \\*)?$`) }) }).locator("input, textarea");
    const open = async (type) => {
      await card.locator("select").first().selectOption(type);
      await card.locator('button:has-text("Register request")').click();
      await dialog.waitFor({ timeout: 10000 });
    };
    const submit = async (path = "/counterparty/api/privacy/requests") => {
      const before = posts(log, path).length;
      await registerBtn().click();
      await until(page, () => !document.querySelector(".qc-modal"), undefined, 10000).catch(() => null);
      await page.waitForTimeout(150);
      const sent = posts(log, path);
      return { count: sent.length - before, body: bodyOf(sent[sent.length - 1]) };
    };

    // an ERASURE named by the individual reference alone
    await open("ERASURE");
    const hasInd = (await field("Individual reference").count()) === 1;
    R.check("the register dialog carries an 'Individual reference' field beside 'Counterparty reference'",
      hasInd && (await field("Counterparty reference").count()) === 1, await dialog.innerText().catch(() => ""));
    const text0 = await dialog.innerText();
    R.check("...for an ERASURE both fields say, before any click, that one or the other (or both) is named",
      text0.includes("An erasure names this, the individual reference, or both")
      && text0.includes("An erasure names this, the counterparty reference, or both"), text0);
    await field("Data principal").fill("Noor Ahmed");
    R.check("...with neither reference, Register is disabled", await registerBtn().isDisabled(), "");
    await field("Counterparty reference").fill("x");
    await field("Counterparty reference").fill("");
    const err = (await dialog.locator(".field-error").allTextContents()).join(" | ");
    R.check("...and the rule is stated: an erasure names the counterparty reference or the individual reference",
      err.includes("An erasure names the counterparty reference or the individual reference (or both)"), err);
    if (hasInd) await field("Individual reference").fill(IND);
    R.check("...with only the individual reference, Register is enabled (the hub accepts an INDIVIDUAL_REF erasure)",
      hasInd && await registerBtn().isEnabled() && (await dialog.locator(".field-error").count()) === 0, "");
    const e1 = hasInd ? await submit() : { count: 0, body: null };
    R.check("...ONE request sent: an ERASURE whose identifiers are exactly { INDIVIDUAL_REF } (no counterparty reference)",
      e1.count === 1 && e1.body?.requestType === "ERASURE" && e1.body?.subjectName === "Noor Ahmed"
      && JSON.stringify(e1.body?.identifiers) === JSON.stringify({ INDIVIDUAL_REF: IND }), JSON.stringify(e1));
    if (!hasInd && (await dialog.count())) await dialog.locator('.qc-foot button:has-text("Cancel")').click();

    // an ERASURE named by the counterparty reference alone (unchanged)
    await open("ERASURE");
    await field("Data principal").fill("Acme Steel W.L.L.");
    await field("Counterparty reference").fill(CP);
    const e2 = await registerBtn().isEnabled() ? await submit() : { count: 0, body: null };
    R.check("an ERASURE with only the counterparty reference is sent as { COUNTERPARTY_REF }",
      e2.count === 1 && JSON.stringify(e2.body?.identifiers) === JSON.stringify({ COUNTERPARTY_REF: CP }), JSON.stringify(e2));

    // an ACCESS: every reference it is given, and neither is needed
    await open("ACCESS");
    const text1 = await dialog.innerText();
    R.check("an ACCESS dialog does not ask for a reference (no erasure hint)", !text1.includes("An erasure names"), text1);
    await field("Data principal").fill("Ravi Kumar");
    await field("Counterparty reference").fill(CP);
    if (hasInd) await field("Individual reference").fill(IND);
    await field("PAN").fill("ABCPK1234F");
    const a1 = await registerBtn().isEnabled() ? await submit() : { count: 0, body: null };
    R.check("...an ACCESS sends the counterparty reference, the individual reference and the PAN as identifiers",
      a1.count === 1 && a1.body?.requestType === "ACCESS" && a1.body?.identifiers?.COUNTERPARTY_REF === CP
      && a1.body?.identifiers?.INDIVIDUAL_REF === IND && a1.body?.identifiers?.PAN === "ABCPK1234F", JSON.stringify(a1));
    await open("ACCESS");
    await field("Data principal").fill("Ravi Kumar");
    await field("Email").fill("ravi@example.test");
    R.check("...an ACCESS named only by an email is not held back for a reference", await registerBtn().isEnabled(), "");
    await dialog.locator('.qc-foot button:has-text("Cancel")').click();
    R.check("no page error on the Data protection screen", errors.length === 0, errors.join(" | "));
    await context.close();
  }

  /* ================================================================== P. the ID&V card's file picker */
  R.section("P. People: the ID&V card's file picker after a recorded check");
  {
    const context = await browser.newContext({ viewport: { width: 1400, height: 950 } });
    const checks = [];
    let docSeq = 50;
    const log = await fakeGateway(context, (req) => {
      if (req.path === "/counterparty/api/counterparties/7/individuals" && req.method === "GET") {
        return { json: [{ roleId: 1, individualRef: IND, fullName: "Noor Ahmed", role: "GUARANTOR", active: true, nationality: "BH",
          idType: "CPR", nationalIdMasked: "******123", idExpiry: "2031-01-31", idv: { state: checks.length ? "PENDING" : "NOT_VERIFIED" } }] };
      }
      if (req.path === "/config/api/masters/INDIVIDUAL_IDENTITY_POLICY/DEFAULT") {
        return { json: { recordKey: "DEFAULT", payload: { documentKinds: [{ code: "NATIONAL_ID_CARD", label: "National ID card" }], onlineChecks: [] } } };
      }
      if (req.path === `/counterparty/api/individuals/${IND}/idv` && req.method === "GET") {
        return { json: { idv: { state: checks.length ? "PENDING" : "NOT_VERIFIED", validUntil: null }, checks: [...checks].reverse() } };
      }
      if (req.path === "/counterparty/api/documents/multipart" && req.method === "POST") {
        docSeq += 1;
        return { json: { id: docSeq, filename: "id_card.txt", subjectType: "Individual", subjectRef: IND } };
      }
      if (/^\/counterparty\/api\/documents\/\d+\/integrity$/.test(req.path)) return { json: { status: "NO_FINDINGS" } };
      if (req.path === `/counterparty/api/individuals/${IND}/idv/manual` && req.method === "POST") {
        const b = bodyOf(req) ?? {};
        const c = { id: checks.length + 1, method: "MANUAL", status: "PENDING_REVIEW", documentId: b.documentId, documentKind: b.documentKind,
          recordedBy: req.actor, recordedAt: "2026-12-22T10:00:00Z" };
        checks.push(c);
        return { json: c };
      }
      return undefined;
    });
    const page = await context.newPage();
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    await page.goto(`${vite.base}/e2e/stackfree/harness-individuals.html?s=people&cp=7&actor=co.user&roles=COMPLIANCE`);
    await page.waitForSelector(`tr:has-text("${IND}")`, { timeout: 15000 });
    await page.locator(`tr:has-text("${IND}") button:has-text("ID&V")`).first().click();
    await page.waitForSelector(`text=ID&V · ${IND}`, { timeout: 10000 });
    const card = page.locator(`h3:text-is("ID&V · ${IND}")`)
      .locator("xpath=ancestor::div[contains(concat(' ', normalize-space(@class), ' '), ' card ')][1]");
    const fileCount = async () => ((await card.locator(".multifile-count").first().textContent()) ?? "").trim();
    const recordBtn = () => card.locator('button:has-text("Record manual check")');
    const picker = () => card.locator('input[type="file"]');
    // As Chromium's file dialog: the chosen file replaces the input's selection, and change / input fire only when the
    // selection differs from what the input already holds (the same file chosen again into a full input is no change).
    const chooseLikeChrome = (name, text) => picker().evaluate((el, { name, text }) => {
      const input = el;
      const held = [...(input.files ?? [])].map((f) => `${f.name}|${f.size}`).join(",");
      const file = new File([text], name, { type: "text/plain" });
      if (held === `${file.name}|${file.size}`) return false;
      const dt = new DataTransfer();
      dt.items.add(file);
      input.files = dt.files;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    }, { name, text });

    await card.locator('summary:has-text("Record a manual check")').click();
    const FILE = { name: "id_card.txt", text: "Identity card scan placeholder" };
    await chooseLikeChrome(FILE.name, FILE.text);
    await card.locator("details.fold select").first().selectOption("NATIONAL_ID_CARD");
    R.check("a document and a kind chosen: '1 file selected', 'Record manual check' enabled",
      (await fileCount()) === "1 file selected" && await recordBtn().isEnabled(), await fileCount());
    await recordBtn().click();
    await until(page, () => (window.__toasts ?? []).some((t) => /Manual check recorded/.test(t.t)), undefined, 10000).catch(() => null);
    await page.waitForTimeout(200);
    R.check("...recorded: ONE manual check posted with the stored document and its kind",
      posts(log, `/counterparty/api/individuals/${IND}/idv/manual`).length === 1
      && bodyOf(posts(log, `/counterparty/api/individuals/${IND}/idv/manual`)[0])?.documentKind === "NATIONAL_ID_CARD", JSON.stringify(checks));
    R.check("...the recorded file is cleared: 'No files selected', 'Record manual check' disabled",
      (await fileCount()) === "No files selected" && await recordBtn().isDisabled(), await fileCount());
    const held = await picker().evaluate((el) => ({ files: el.files?.length ?? -1, value: el.value }));
    R.check("...and the picker's native input holds no file (a fresh input), so the same file chosen again is a change",
      held.files === 0 && held.value === "", JSON.stringify(held));
    const changed = await chooseLikeChrome(FILE.name, FILE.text);
    await card.locator("details.fold select").first().selectOption("NATIONAL_ID_CARD");
    R.check("choosing the SAME file again (a re-record after a rejection) selects it: '1 file selected', 'Record manual check' enabled",
      changed && (await fileCount()) === "1 file selected" && await recordBtn().isEnabled(), `changed=${changed} ${await fileCount()}`);
    R.check("no page error on the People tab", errors.length === 0, errors.join(" | "));
    await context.close();
  }

  /* ================================================================== L. the lifecycle cards when a read fails */
  R.section("L. People: the KYC readiness and candidate cards when a read fails");
  {
    const context = await browser.newContext({ viewport: { width: 1400, height: 950 } });
    const log = await fakeGateway(context, (req) => {
      if (req.path === "/counterparty/api/counterparties/8/individuals" && req.method === "GET") {
        return { json: [{ roleId: 2, individualRef: IND, fullName: "Noor Ahmed", role: "UBO", active: true, nationality: "BH",
          idType: "CPR", nationalIdMasked: "******123", idv: { state: "NONE" } }] };
      }
      if (req.path === "/config/api/masters/INDIVIDUAL_IDENTITY_POLICY/DEFAULT") return { json: { recordKey: "DEFAULT", payload: {} } };
      if (req.path === "/counterparty/api/individuals/kyc-readiness") {
        return { status: 502, json: { status: 502, message: "KYC_PEOPLE_GATE_UNAVAILABLE: the individuals policy could not be read (harness)" } };
      }
      if (req.path === "/counterparty/api/individuals/candidates") {
        return { json: { counterpartyId: 8, sources: [
          { sourceKind: "PROFILE_KEY_PERSON", state: "READ", reason: null },
          { sourceKind: "DEAL_GUARANTOR", state: "NOT_STATED", reason: "origination-service could not be read, so CP-0000888's deal guarantors are not stated" }],
          candidates: [] } };
      }
      return undefined;
    });
    const page = await context.newPage();
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    await page.goto(`${vite.base}/e2e/stackfree/harness-individuals.html?s=people&cp=8&actor=co.user&roles=COMPLIANCE`);
    await page.waitForSelector(`tr:has-text("${IND}")`, { timeout: 15000 });
    await page.waitForSelector("text=KYC people readiness", { timeout: 10000 }).catch(() => null);
    const text = await page.locator("body").innerText();
    R.check("the readiness read failing (502) is stated as unread, never as 'not gated' or 'ready'",
      text.includes("KYC people readiness") && /not shown/.test(text) && !/The people gate does not apply/.test(text), text.slice(0, 400));
    R.check("a candidate source that could not be read is stated as not stated with the reason, not as 'no candidates'",
      /Deal structure · guarantor/.test(text) && text.includes("origination-service could not be read")
      && /its candidates are not stated/.test(text), text.slice(0, 600));
    R.check("no write was sent", log.filter((r) => r.method !== "GET" && r.method !== "OPTIONS").length === 0,
      JSON.stringify(log.filter((r) => r.method !== "GET").map((r) => r.path)));
    R.check("no page error", errors.length === 0, errors.join(" | "));
    await context.close();
  }

  /* ================================================================== R. review fixes: holder → UBO node; policy unread */
  R.section("R. People: a PROMOTER holder absorbed as UBO names its node; an unread policy is never 'not configured'");
  {
    const context = await browser.newContext({ viewport: { width: 1400, height: 950 } });
    const log = await fakeGateway(context, (req) => {
      if (req.path === "/counterparty/api/counterparties/10/individuals" && req.method === "GET") {
        return { json: [{ roleId: 4, individualRef: IND, fullName: "Noor Ahmed", role: "KEY_PERSON", active: true, nationality: "BH",
          idType: "CPR", nationalIdMasked: "******123", idv: { state: "VERIFIED" } }] };
      }
      if (req.path === "/config/api/masters/INDIVIDUAL_IDENTITY_POLICY/DEFAULT") {
        return { status: 502, json: { status: 502, message: "config-service could not be read (harness)" } };
      }
      if (req.path === "/counterparty/api/individuals/kyc-readiness") return { json: { gate: "OFF", persons: [], uboNodes: [], blocked: false, reasons: [] } };
      if (req.path === "/counterparty/api/individuals/candidates") {
        return { json: { counterpartyId: 10, sources: [{ sourceKind: "PROFILE_SHAREHOLDER", state: "READ" }],
          candidates: [{ sourceKind: "PROFILE_SHAREHOLDER", sourceKey: "a".repeat(64), name: "Faisal Holder", state: "OPEN",
            detail: "PROMOTER shareholder (may be an entity)", suggestedRole: "UBO", allowedRoles: ["UBO", "KEY_PERSON"],
            uboNodeKey: null, mayBeEntity: true }] } };
      }
      if (req.path === "/counterparty/api/individuals/candidates/absorb" && req.method === "POST") {
        return { json: { sourceKind: "PROFILE_SHAREHOLDER", sourceKey: "a".repeat(64), name: "Faisal Holder", state: "LINKED",
          individualRef: IND, role: "UBO" } };
      }
      return undefined;
    });
    const page = await context.newPage();
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    await page.goto(`${vite.base}/e2e/stackfree/harness-individuals.html?s=people&cp=10&actor=co.user&roles=COMPLIANCE`);
    await page.waitForSelector('tr:has-text("Faisal Holder")', { timeout: 15000 });
    await page.locator('tr:has-text("Faisal Holder") button:has-text("Link a person")').click();
    const form = page.locator(".individual-absorb");
    await form.waitFor({ timeout: 10000 });
    await form.locator("input").first().fill(IND);
    const linkBtn = form.locator('button:has-text("Link person")');
    R.check("absorbing a PROMOTER holder as UBO asks for the UBO graph node, and 'Link person' waits for it",
      (await form.locator('text=UBO graph node').count()) === 1 && await linkBtn.isDisabled(), await form.innerText());
    await form.locator("input").nth(1).fill("P7");
    await linkBtn.click();
    await page.waitForTimeout(400);
    const sent = bodyOf(posts(log, "/counterparty/api/individuals/candidates/absorb")[0]);
    R.check("...given, ONE absorb is sent naming role UBO and that node", posts(log, "/counterparty/api/individuals/candidates/absorb").length === 1
      && sent?.role === "UBO" && sent?.uboNodeKey === "P7", JSON.stringify(sent));
    await page.locator(`tr:has-text("${IND}") button:has-text("ID&V")`).first().click();
    await page.waitForTimeout(800);
    const text = await page.locator("body").innerText();
    R.check("the individuals policy unread: the screening card says it is not shown, never 'not configured'",
      !/Per-person screening is not configured/.test(text) && /whether per-person screening is configured is not shown/.test(text), text.slice(0, 500));
    R.check("no page error", errors.length === 0, errors.join(" | "));
    await context.close();
  }

  /* ================================================================== S. the screening chip and the exposure basis */
  R.section("S. People: the person's screening chip and the connected-exposure basis");
  {
    const context = await browser.newContext({ viewport: { width: 1400, height: 950 } });
    const log = await fakeGateway(context, (req) => {
      if (req.path === "/counterparty/api/counterparties/9/individuals" && req.method === "GET") {
        return { json: [{ roleId: 3, individualRef: IND, fullName: "Noor Ahmed", role: "KEY_PERSON", active: true, nationality: "BH",
          idType: "CPR", nationalIdMasked: "******123", idv: { state: "VERIFIED" } }] };
      }
      if (req.path === "/config/api/masters/INDIVIDUAL_IDENTITY_POLICY/DEFAULT") {
        return { json: { recordKey: "DEFAULT", payload: { screening: { domain: "SCREENING_RT_PERSON" } } } };
      }
      if (req.path === `/counterparty/api/individuals/${IND}/screening` && req.method === "GET") {
        return { json: { screening: { state: "MATCH_OPEN", validUntil: "2027-06-30", openHits: 1 },
          screenings: [{ id: 41, result: "POTENTIAL_MATCH", matchCount: 1, outcome: "LANDED", providerCode: "STUB",
            subjectMasked: "N***d, **", recordedAt: "2026-12-22T09:00:00Z", requestedBy: "co.user", identityUnchanged: true }] } };
      }
      if (req.path === `/counterparty/api/individuals/${IND}/exposure`) {
        return { json: { individualRef: IND, label: "EAD of active exposures of record (harness)", groupsAreNotAdded: true,
          groups: [
            { key: "GUARANTOR", exposureCount: 2, totalEad: null, totalsCurrency: null, basis: "FX_UNAVAILABLE",
              warnings: ["two currencies and no governed rate, so no single figure is stated"],
              exposures: [{ applicationReference: "APP-H1", counterpartyRef: CP, ead: 1000000, currency: "BHD" },
                { applicationReference: "APP-H2", counterpartyRef: CP, ead: 2500000, currency: "USD" }] },
            { key: "CONNECTED", exposureCount: 1, totalEad: 750000, totalsCurrency: "BHD", basis: "SINGLE_CURRENCY", warnings: [],
              exposures: [{ applicationReference: "APP-H3", counterpartyRef: "CP-0000999", ead: 750000, currency: "BHD" }] }] } };
      }
      return undefined;
    });
    const page = await context.newPage();
    const errors = []; page.on("pageerror", (e) => errors.push(String(e?.message ?? e)));
    await page.goto(`${vite.base}/e2e/stackfree/harness-individuals.html?s=people&cp=9&actor=co.user&roles=COMPLIANCE`);
    await page.waitForSelector(`tr:has-text("${IND}")`, { timeout: 15000 });
    await page.locator(`tr:has-text("${IND}") button:has-text("ID&V")`).first().click();
    await page.waitForSelector(`text=Screening · ${IND}`, { timeout: 10000 }).catch(() => null);
    await page.waitForSelector(`text=Connected exposure · ${IND}`, { timeout: 10000 }).catch(() => null);
    const scr = page.locator(".individual-screening").first();
    R.check("the screening chip states the server's state (MATCH_OPEN, 'Match open') and the open match holds sign-off back",
      (await scr.locator('[data-status="MATCH_OPEN"]').count()) === 1 && /Match open/.test(await scr.innerText())
      && /holds this counterparty's KYC sign-off back/.test(await scr.innerText()), (await scr.innerText().catch(() => "")).slice(0, 300));
    const exp = page.locator(".card", { has: page.locator(`h3:text-is("Connected exposure · ${IND}")`) }).first();
    const et = await exp.innerText().catch(() => "");
    R.check("the guarantor group in two currencies states its basis (fx unavailable) and Not stated, never a 0 or a sum",
      /As guarantor/.test(et) && /fx unavailable/.test(et) && /Not stated/.test(et) && !/3,500,000|3500000/.test(et), et.slice(0, 500));
    R.check("the connected group states its single-currency basis and its own figure", /As owner or key person/.test(et)
      && /single currency/.test(et.slice(et.indexOf("As owner"))) && /BHD\s750/.test(et.slice(et.indexOf("As owner"))),
      et.slice(et.indexOf("As owner"), et.indexOf("As owner") + 300));
    R.check("the two groups are shown apart and never added", /never added/.test(et) && !/4,250,000|1,750,000|BHD\s1\.75/.test(et), et.slice(0, 500));
    R.check("no write was sent", log.filter((r) => r.method !== "GET" && r.method !== "OPTIONS").length === 0,
      JSON.stringify(log.filter((r) => r.method !== "GET").map((r) => r.path)));
    R.check("no page error", errors.length === 0, errors.join(" | "));
    await context.close();
  }
} catch (e) {
  R.check(`suite ran to the end (${e?.name})`, false, e?.stack || String(e));
} finally {
  await browser?.close().catch(() => {});
  await vite.close();
}
process.exit(R.done(24) ? 0 : 1);
