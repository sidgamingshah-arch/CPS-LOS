#!/usr/bin/env node
/**
 * Channel intake on screen (Theme I + H.7), against a running Vite (:5173) and stack (:8080).
 *
 * The fixture (scripts/_channel_intake_fixture.py) has an ONLINE API client deliver one application for a new
 * customer and ask once for an instant decision, then restores the shipped policy and revokes the client.
 *
 *  1. Deal Pipeline: a Channel column (ONLINE's label for the delivered deal, "Not stated" for a deal with none) and the
 *     channel:ONLINE filter narrowing the list to it; the New-deal form offers a Channel select.
 *  2. Channel Intake register: one page header; the delivered application listed with its channel reference and
 *     AWAITING ADOPTION; the "Adopt as maker" gate asks for a reason, the adoption lands (API agrees) and the row reads
 *     ADOPTED. A credit officer (channel-intake-review, no originate) reads the register too.
 *  3. Deal Workspace: the "Received via" card shows the channel reference, the documents and the channel's decision
 *     request with its latency against the budget and what the channel was shown.
 *  4. No raw JSON on any of the three screens.
 */
import { execFileSync } from "node:child_process";
import path from "node:path";
import { BASE, FRONTEND, launch, login, gotoView, gw } from "./e2e_common.mjs";

let pass = 0, fail = 0;
const check = (name, ok, detail = "") => {
  if (ok) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}  ${String(detail).slice(0, 400)}`); }
};
const RAW_JSON = /[{[]\s*"[a-zA-Z]+"\s*:/;

const out = execFileSync("python3", [path.join(FRONTEND, "..", "scripts", "_channel_intake_fixture.py")],
  { encoding: "utf8", timeout: 180000 });
const fx = JSON.parse(out.trim().split("\n").pop());
console.log(`  INFO  fixture: ${fx.applicationRef} (${fx.externalRef}) · ${fx.counterpartyRef}`);

const { browser, page } = await launch();
try {
  console.log("== 1. Deal Pipeline ==");
  await login(page, "rm.user");
  await gotoView(page, "deals", "Deal Pipeline");
  await page.waitForSelector(".content table tbody tr", { timeout: 30000 });
  const search = page.locator(".content .dt-search-input").first();
  if (await search.count()) { await search.fill(fx.applicationRef); await page.waitForTimeout(400); }
  const row = page.locator(`.content tr:has-text("${fx.applicationRef}")`).first();
  await row.waitFor({ timeout: 20000 });
  const head = await page.locator(".content table thead").first().innerText();
  check("the pipeline has a Channel column", /Channel/i.test(head), head);
  check("the delivered deal reads its channel's label (Online)", /Online/i.test(await row.innerText()), await row.innerText());
  if (await search.count()) { await search.fill(fx.legacyRef); await page.waitForTimeout(400); }
  const legacy = await page.locator(`.content tr:has-text("${fx.legacyRef}")`).first().innerText().catch(() => "");
  check("a deal with no channel reads Not stated", /Not stated/.test(legacy), legacy.slice(0, 300));
  await page.goto(`${BASE}/#/deals?filter=${encodeURIComponent("channel:ONLINE")}`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1500);
  const search2 = page.locator(".content .dt-search-input").first();
  if (await search2.count()) { await search2.fill(""); await page.waitForTimeout(400); }
  const filtered = await page.locator(".content").innerText();
  const chRows = await page.locator(".content table tbody tr").allInnerTexts();
  check("every row the channel:ONLINE filter shows reads Online", chRows.length >= 1 && chRows.every((r) => /Online/.test(r)),
    JSON.stringify(chRows.slice(0, 5)));
  check("the channel:ONLINE filter narrows the list (notice + no legacy rows)",
    /Showing deals received via/i.test(filtered) && filtered.includes(fx.applicationRef) && !/Not stated/.test(
      await page.locator(".content table tbody").first().innerText().catch(() => "")), filtered.slice(0, 400));
  await gotoView(page, "deals", "Deal Pipeline");
  await page.click('button:has-text("+ New deal")');
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
  const dlg = await page.locator('[role="dialog"]').innerText();
  check("the New-deal form offers a Channel select", /Channel/.test(dlg), dlg.slice(0, 300));
  await page.keyboard.press("Escape");
  check("no raw JSON on the pipeline", !RAW_JSON.test(await page.locator(".content").innerText()));

  console.log("== 2. Channel Intake register ==");
  let v = await gotoView(page, "channelintake", "Channel Intake");
  // The screen is lazily loaded: the route settles before its PageHeader renders, so wait for the header first.
  await page.waitForSelector(".content .page-header h1", { timeout: 15000 }).catch(() => {});
  v.h1 = await page.locator(".content .page-header h1").allInnerTexts().then((a) => a.map((t) => t.trim()));
  check("one page header titled Channel Intake", v.h1.length === 1 && v.h1[0] === "Channel Intake", JSON.stringify(v.h1));
  const reg = page.locator(`[data-channel-intake] tr:has-text("${fx.externalRef}")`).first();
  await reg.waitFor({ timeout: 20000 });
  let txt = await reg.innerText();
  check("the delivered application is listed with its channel reference, awaiting adoption",
    txt.includes(fx.applicationRef) && /AWAITING/i.test(txt), txt);
  await reg.locator('button:has-text("Adopt as maker")').click();
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
  const conf = await page.locator('[role="dialog"]').innerText();
  check("the gate's dialog asks for a reason and names who approves next",
    /Reason/.test(conf) && /different person approves/i.test(conf), conf.slice(0, 400));
  await page.fill('[role="dialog"] textarea', "ui suite: KYC pack reviewed against the channel's documents");
  await page.click('[role="dialog"] button:has-text("Adopt as maker")');
  let adopted = null;
  for (let i = 0; i < 40 && !adopted; i++) {
    const r = await gw("GET", `/counterparty/api/initiation/intake/${fx.counterpartyId}/adoption`, undefined, "rm.user");
    if (r.data?.intakeAdoptedBy || r.data?.adoptedBy) adopted = r.data; else await page.waitForTimeout(250);
  }
  check("the adoption landed (API) as rm.user", adopted && (adopted.intakeAdoptedBy ?? adopted.adoptedBy) === "rm.user", JSON.stringify(adopted));
  await page.waitForTimeout(800);
  txt = await page.locator(`[data-channel-intake] tr:has-text("${fx.externalRef}")`).first().innerText();
  check("the row reads ADOPTED by rm.user", /ADOPTED/i.test(txt) && txt.includes("rm.user"), txt);
  check("no raw JSON on the register", !RAW_JSON.test(await page.locator("[data-channel-intake]").innerText()));

  console.log("== 3. Deal Workspace: Received via ==");
  await gotoView(page, "workspace", "Deal Workspace", fx.applicationRef).catch(() => {});
  await page.waitForFunction(() => /Received via[\s\S]*Channel reference[\s\S]*channel was shown/.test(document.querySelector(".content")?.textContent ?? ""), undefined, { timeout: 30000 }).catch(() => {});
  const card = page.locator(".card", { hasText: "Received via" }).first();
  const ct = await card.innerText().catch(() => "");
  check("the Received via card names the channel and its reference", /Received via Online/i.test(ct) && ct.includes(fx.externalRef), ct.slice(0, 400));
  const docRows = await card.locator("table").first().locator("tbody tr").allInnerTexts().catch(() => []);
  check("it lists the documents with their acceptance (a #id row, its declared type, RECEIVED)",
    docRows.length >= 1 && docRows.every((r) => /#\d+/.test(r) && /Financial statement/i.test(r) && /RECEIVED/i.test(r)),
    JSON.stringify(docRows));
  check("it lists the channel's decision request with latency against budget and what the channel was shown",
    / ms of 5000 ms/.test(ct) && /channel was shown/i.test(ct), ct.slice(0, 600));
  check("no raw JSON on the card", !RAW_JSON.test(ct));
  // Owner decision 2026-12-22: a person may correct a channel document's type, with a reason.
  await card.locator('button:has-text("Correct type")').first().click().catch(() => {});
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 }).catch(() => {});
  const cdlg = await page.locator('[role="dialog"]').innerText().catch(() => "");
  check("each document offers Correct type: a dialog asking for the type and a reason, keeping the declared type on record",
    /Correct the type of document #\d+/.test(cdlg) && /Document type/i.test(cdlg) && /Reason/i.test(cdlg)
      && /declared it as Financial statement/i.test(cdlg), cdlg.slice(0, 400));
  await page.keyboard.press("Escape");

  console.log("== 4. a person without originate ==");
  const second = await launch();
  try {
    await login(second.page, "credit.officer");
    await gotoView(second.page, "channelintake", "Channel Intake");
    await second.page.waitForSelector("[data-channel-intake] table tbody tr", { timeout: 20000 });
    check("credit.officer reads the register", (await second.page.locator(`[data-channel-intake] tr:has-text("${fx.externalRef}")`).count()) > 0);
  } finally {
    await second.browser.close();
  }
} finally {
  await browser.close();
}
console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
