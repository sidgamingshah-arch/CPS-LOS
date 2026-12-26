#!/usr/bin/env node
/**
 * Channel intake on screen (Theme I + H.7), against a running Vite (:5173) and stack (:8080).
 *
 * Fixture A (scripts/_channel_intake_fixture.py) has an ONLINE API client deliver one application for a new customer
 * and ask once for an instant decision (instant decision off, so the request is recorded and refused), then restores
 * the shipped policy and revokes the client. Fixture B (inline below, on the same helpers as
 * e2e_channel_instant_decision.py) turns instant decision on under a dual-signed DECLINE_ONLY AUTO_DECISION_POLICY: a
 * ready deal is AUTO_DECLINEd, its applicant notice released by a named person and the decision asked for again
 * (REPLAYED, the channel shown DECLINED with the governed customer text); a person's BRANCH application on the same
 * counterparty and a second ONLINE intake of the same customer make a cross-channel duplicate; a negative-list customer
 * is delivered. At exit the pack is OFF again, the ONLINE policy restored, the negative-list watch entry retired (no
 * NEGATIVE_LIST record carries its name afterwards, checked) and the client revoked.
 *
 *  1. Deal Pipeline: a Channel column (ONLINE's label for the delivered deal, "Not stated" for a deal with none) and the
 *     channel:ONLINE filter narrowing the list to it; a channel filter that matches nothing says so (not "No deals on
 *     the pipeline yet"); the New-deal form offers a Channel select pre-selected on the list's default (BRANCH).
 *  2. Counterparty before adoption: "Promote to obligor" is blocked for everyone with the adopt-first reason, and the
 *     KYC card's SoD rule is ADOPTER ≠ SIGNER (the API client is never the maker).
 *  3. Channel Intake register: one page header; the channel as a SOURCE badge, the times through fmt.dateTime, the
 *     negative check (CLEAR / HIT, coloured) and the warnings (CHANNEL_DUPLICATE naming the BRANCH application);
 *     AWAITING ADOPTION in the warn tone; the adopt dialog repeats a negative-list HIT; the "Adopt as maker" gate asks
 *     for a reason, the adoption lands (API agrees) and the row reads ADOPTED (waited for, never a fixed sleep).
 *  4. Counterparty after adoption: the adopter's own Promote and Sign off CDD gates are blocked naming them
 *     (ADOPTER ≠ PROMOTER / SIGNER); another person promotes it; the register then still reads ADOPTED, never
 *     "Existing obligor".
 *  5. Deal Workspace "Received via": the channel reference, the documents under the channel's SOURCE badge, the
 *     request with its latency against the budget and what the channel was shown (a refused request reads REFUSED,
 *     never IN_REVIEW); the Documents required line is the server's verdict (Complete only when it says complete) and
 *     each document offers Correct type (owner decision 2026-12-22), blocked with its reason on a NOT_ACCEPTED one
 *     (fixture B's negative-list intake carries an EICAR document beside its financial statement); for fixture B the automated decline's DETERMINISTIC · POLICY <code> v<n> provenance with no AI
 *     badge, the cross-channel duplicate notice, AUTO_DECLINE / REPLAYED in their tones, and the DECLINED view with the
 *     customer text the channel was shown.
 *  6. A credit officer (channel-intake-review, no originate) reads the register; the CRO (no channel-intake-review) gets
 *     one refusal notice, never an error box over a "No rows" table.
 *  No raw JSON on any screen.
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
/** An ISO instant shown as text (the retired string-replace "2026-12-22 04:10:00Z"), and fmt.dateTime's "22 Dec 2026, 09:40". */
const ISO_TEXT = /\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?(\.\d+)?Z/;
const FMT_DATETIME = /\d{1,2} [A-Z][a-z]{2,3} \d{4}, \d{2}:\d{2}/;
const SCRIPTS = path.join(FRONTEND, "..", "scripts");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
/** Wait on a condition in the page; false (never a throw) when it does not hold in time. */
const until = (page, fn, arg, timeout = 20000) => page.waitForFunction(fn, arg, { timeout }).then(() => true, () => false);
/** A fixture's answer: the last stdout line that is its JSON (a helper may print after it). */
const lastJson = (text) => {
  for (const line of String(text).trim().split("\n").reverse()) {
    if (!line.trim().startsWith("{")) continue;
    try { return JSON.parse(line); } catch { /* not the answer */ }
  }
  return null;
};

/**
 * A fixture's REVOKE line (review fix a-r4-5): its API client revoked in its finally — ok is true when the revocation
 * answered 200, or when the fixture never registered the client (nothing to revoke). Null when no line was printed.
 */
const revokeOf = (text) => {
  const line = String(text ?? "").split("\n").find((l) => l.startsWith("REVOKE "));
  try { return line ? JSON.parse(line.slice("REVOKE ".length)) : null; } catch { return null; }
};

const out = execFileSync("python3", [path.join(SCRIPTS, "_channel_intake_fixture.py")],
  { encoding: "utf8", timeout: 180000 });
const fx = lastJson(out);
console.log(`  INFO  fixture A: ${fx.applicationRef} (${fx.externalRef}) · ${fx.counterpartyRef}`);
check("fixture A's API client is revoked in its finally (the revocation answered 200)",
  revokeOf(out)?.ok === true && !revokeOf(out)?.error, JSON.stringify(revokeOf(out)));

// Fixture B: an automated decline asked for twice, a cross-channel duplicate and a negative-list intake. It reuses the
// API suites' helpers (scripts/ on sys.path); channel_policy (a policy listing its schemes) is used where it exists.
const FIXTURE_B = String.raw`
import json, sys
sys.path.insert(0, sys.argv[1])
import _knowledge_harness as H
import e2e_channel_intake as CI
import e2e_channel_instant_decision as ID

RUN = CI.RUN
REVIEWER = "credit.officer"
TOK = [None]


def must(st, b, label):
    if st != 200:
        raise SystemExit(f"fixture B: {label}: HTTP {st} {str(b)[:400]}")
    return b


def deliver(ext, cust, docs=None):
    env = CI.envelope("ONLINE", ext, cust, docs=docs, scheme=ID.SCHEME_D)
    return must(*CI.deliver(env, token=TOK[0]), f"deliver {ext}")["channelView"]["applicationRef"]


def channel_view(ref):
    st, v = CI.call("GET", f"/decision/api/channel-decisions/{CI.q(ref)}", None, token=TOK[0])
    return v if st == 200 and isinstance(v, dict) and v.get("status") == "DECLINED" else None


def main():
    H.seed_actor(ID.AUTHOR, "W3 lane a policy author", ["CREDIT_POLICY_AUTHOR"])
    H.seed_actor(ID.POLICY_SIGNER, "W3 lane a policy signer", ["POLICY_APPROVER"])
    H.invalidate_rbac()
    seeded = (CI.active("CHANNEL_INTAKE_POLICY", "ONLINE") or {}).get("payload")
    activated = False
    neg_key, neg_name, neg_put = f"ui-chi-{RUN}", f"Ui Watched Fabrics {RUN}", False
    try:
        TOK[0] = CI.client(CI.ONLINE_ID)
        pol = (ID.channel_policy([CI.ONLINE_P], True) if hasattr(ID, "channel_policy")
               else CI.policy([CI.ONLINE_P], instant=True))
        CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", pol, "ui fixture B")
        pack = ID.activate(ID.auto_policy(), "ui fixture B DECLINE_ONLY")
        activated = True
        st, reason = CI.call("GET", "/config/api/masters/DECLINE_REASON/DR_PD_ABOVE_APPETITE", None, actor="rm.user")
        customer_text = ((reason or {}).get("payload") or {}).get("customerText") if st == 200 else None
        # A PAN from all eight digits of the run (review a-r2-14): two fixed letters, three from the run's digits, its
        # last four digits and a final letter from its first, so an earlier run's obligor is never an IDENTIFIER match.
        letters = "".join(chr(65 + int(d)) for d in RUN[-7:-4])
        name, pan = f"Ui Declined Weaves {RUN} Pvt Ltd", f"UJ{letters}{RUN[-4:]}{chr(65 + int(RUN[-8]))}"
        ref = deliver(f"UIA-{RUN}", CI.customer(name, pan=pan))
        cp_ref = CI.app_of(ref)["counterpartyRef"]
        ID.make_ready(ref, cp_ref)
        must(*CI.call("POST", f"/decision/api/channel-decisions/{CI.q(ref)}", None, token=TOK[0]), "ask")
        rec = must(*CI.call("GET", f"/decision/api/channel-decisions/{CI.q(ref)}/record", None, actor=REVIEWER), "record")
        first = (rec.get("requests") or [{}])[-1]
        if first.get("internalOutcome") != "AUTO_DECLINE":
            raise SystemExit(f"fixture B: expected AUTO_DECLINE, recorded {first}")
        must(*CI.call("POST", f"/decision/api/decisions/{CI.q(ref)}/auto/release-notice",
                      {"reason": "ui suite: the automated decline and its customer text were reviewed"},
                      actor=REVIEWER), "release the applicant notice")
        if not ID.wait(lambda: channel_view(ref), 40):
            raise SystemExit("fixture B: the channel never saw DECLINED after the release")
        again = must(*CI.call("POST", f"/decision/api/channel-decisions/{CI.q(ref)}", None, token=TOK[0]), "ask again")
        if again.get("replayed") is not True:
            raise SystemExit(f"fixture B: the repeat request was not replayed: {again}")
        cp = CI.cp_by_ref(cp_ref)
        branch = must(*CI.call("POST", "/origination/api/applications", {
            "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": CI.JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": 10_000_000,
            "currency": "INR", "tenorMonths": 24, "purpose": "WC", "collateralType": "PROPERTY",
            "collateralValue": 9_000_000, "secured": True, "sourceChannel": "BRANCH"}, actor="rm.user"),
            "a person's BRANCH application")
        dup = deliver(f"UIB-{RUN}", CI.customer(name, pan=pan))
        neg_put = True  # set before the submit: a submit that lands and then fails is still retired below
        CI.put_master("NEGATIVE_LIST", neg_key, {"type": "ENTITY", "value": neg_name,
                                                 "reason": "ui suite watch entry"}, "ui fixture B")
        # The negative-list intake also carries a document the integrity scan refuses (the EICAR test file), so the
        # Received via card shows one NOT_ACCEPTED document beside an accepted one (review fix a-r3-9).
        neg = deliver(f"UIN-{RUN}", CI.customer(neg_name + " Pvt Ltd"), docs=[
            {"fileName": "financial_statements_fy2025.txt", "declaredType": "FINANCIAL_STATEMENT",
             "contentType": "text/plain", "contentBase64": CI.b64(CI.FIN)},
            {"fileName": "kyc_scan.pdf", "declaredType": "KYC_ID", "contentType": "application/pdf",
             "contentBase64": CI.b64(CI.EICAR)}])
        print(json.dumps({"applicationRef": ref, "externalRef": f"UIA-{RUN}", "counterpartyRef": cp_ref,
                          "packCode": pack.get("code"), "packVersion": pack.get("version"),
                          "customerText": customer_text, "branchRef": branch["reference"],
                          "dupRef": dup, "dupExternalRef": f"UIB-{RUN}", "negRef": neg, "negExternalRef": f"UIN-{RUN}"}))
    finally:
        if activated:
            try:
                ID.activate(ID.auto_policy("OFF"), "ui fixture B: restore OFF")
            except BaseException as e:
                print(f"fixture B: restoring the OFF pack failed: {e}", file=sys.stderr)
        if seeded is not None:
            try:
                CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", seeded, "ui fixture B: restore")
            except BaseException as e:
                print(f"fixture B: restoring the ONLINE policy failed: {e}", file=sys.stderr)
        if neg_put:
            retire_watch_entry(neg_key, neg_name)
        # Review fix a-r4-5: the revocation is checked and reported on one REVOKE line the suite checks.
        ok, error = False, None
        try:
            ok = CI.revoke(CI.ONLINE_ID)
        except BaseException as e:
            error = repr(e)
        print("REVOKE " + json.dumps({"clientId": CI.ONLINE_ID, "ok": ok, "error": error}), flush=True)


def retire_watch_entry(key, value):
    """Review fix a-r3-8: the fixture's watch entry is not left in force. As CI.retire_watch_entries does, the
    retirement is a new approved version whose value no customer's name can match (the negative check reads every
    ACTIVE record whatever its payload's active flag says). Then every NEGATIVE_LIST record is read and none may carry
    the name. The result is one NEG_RETIRE line (not starting with "{", so it is never taken for the fixture's answer)
    that the suite checks, whether or not the rest of the fixture succeeded."""
    retired, error, live = False, None, None
    try:
        CI.put_master("NEGATIVE_LIST", key, {"type": "ENTITY", "value": f"zz-retired-e2e-{key}-qx", "active": False,
                                             "reason": "ui suite: the watch entry is retired"},
                      "ui fixture B: retire the watch entry")
        retired = True
    except BaseException as e:
        error = f"the retirement failed: {e!r}"
    try:
        st, recs = CI.call("GET", "/config/api/masters/NEGATIVE_LIST", None, actor="rm.user")
        if st == 200 and isinstance(recs, list):
            live = [r.get("recordKey") for r in recs
                    if str(((r.get("payload") or {}).get("value"))).lower() == value.lower()]
        else:
            error = (error or "") + f" the NEGATIVE_LIST read answered HTTP {st}"
    except BaseException as e:
        error = (error or "") + f" the NEGATIVE_LIST read failed: {e!r}"
    print("NEG_RETIRE " + json.dumps({"key": key, "retired": retired, "live": live, "error": error}), flush=True)


main()
`;
let fb = null;
/** Fixture B's NEG_RETIRE line: its watch entry retired in its finally, and no NEGATIVE_LIST record carrying the name. */
const negRetireOf = (text) => {
  const line = String(text ?? "").split("\n").find((l) => l.startsWith("NEG_RETIRE "));
  try { return line ? JSON.parse(line.slice("NEG_RETIRE ".length)) : null; } catch { return null; }
};
let negRetire = null;
let revokeB = null;
try {
  const outB = execFileSync("python3", ["-c", FIXTURE_B, SCRIPTS], { encoding: "utf8", timeout: 420000 });
  negRetire = negRetireOf(outB);
  revokeB = revokeOf(outB);
  fb = lastJson(outB);
  if (!fb) throw Object.assign(new Error("it printed no JSON answer"), { stdout: outB });
  console.log(`  INFO  fixture B: ${fb.applicationRef} (${fb.externalRef}) · BRANCH ${fb.branchRef} · duplicate ${fb.dupRef} · negative ${fb.negRef}`);
} catch (e) {
  negRetire = negRetire ?? negRetireOf(e?.stdout);
  revokeB = revokeB ?? revokeOf(e?.stdout);
  console.log(`  INFO  fixture B failed: ${String(e?.stdout ?? "").slice(-600)} ${String(e?.stderr ?? e?.message ?? e).slice(-600)}`);
}
check("fixture B (automated decline, cross-channel duplicate, negative-list intake) was set up",
  !!(fb && fb.applicationRef && fb.packCode && fb.packVersion != null && fb.customerText), JSON.stringify(fb));
check("fixture B's API client is revoked in its finally (the revocation answered 200, or it was never registered)",
  revokeB?.ok === true && !revokeB?.error, JSON.stringify(revokeB));
// Review fix a-r3-8. A fixture that never reached its watch entry prints no NEG_RETIRE line; one that did must show it
// retired and NOT in force (a read that failed is a FAIL, never a pass on nothing measured).
if (fb || negRetire) {
  check("fixture B's watch entry is retired in its finally (a new approved version no name can match)",
    negRetire?.retired === true && !negRetire?.error, JSON.stringify(negRetire));
  check("no NEGATIVE_LIST record carries fixture B's watch-entry name after the fixture",
    Array.isArray(negRetire?.live) && negRetire.live.length === 0, JSON.stringify(negRetire));
}

const { browser, page } = await launch();
/** A second person in their own context, signed in. */
const asPerson = async (who, fn) => {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const p = await ctx.newPage();
  try { await login(p, who); return await fn(p); } finally { await ctx.close(); }
};
/**
 * The counterparty profile, read fresh (a reload: the counterparty changed since this tab last read it), waited for
 * until the named gate renders.
 */
const openCounterparty = async (p, ref, gateText) => {
  await p.goto(`${BASE}/#/counterparties?cp=${encodeURIComponent(ref)}`, { waitUntil: "domcontentloaded" });
  await p.reload({ waitUntil: "domcontentloaded" });
  await p.locator(`.gate-btn:has(button:has-text("${gateText}"))`).first().waitFor({ timeout: 30000 });
};
/** Wait until the named gate is blocked with a reason matching `pattern` (or, with pattern null, until it is open). */
const gateSettles = (p, text, pattern) => until(p, ({ text, pattern }) => {
  const g = [...document.querySelectorAll(".gate-btn")].find((x) => (x.querySelector("button")?.textContent || "").includes(text));
  if (!g) return false;
  return pattern == null ? !g.classList.contains("blocked")
    : new RegExp(pattern).test(g.querySelector(".gate-reason")?.textContent ?? "");
}, { text, pattern }, 20000);
/** The text of the card titled exactly `title` (a tab may carry the same words, so the card is found by its h3). */
const cardText = (p, title) => p.evaluate((title) => {
  const h = [...document.querySelectorAll(".content .card h3")].find((x) => (x.textContent || "").trim() === title);
  return (h ? h.closest(".card")?.innerText : "") ?? "";
}, title);
/** A GateButton's state: is its button disabled, and the SoD / blocked reason it prints before the click. */
const gateState = async (p, text) => {
  const gate = p.locator(`.gate-btn:has(button:has-text("${text}"))`).first();
  await gate.waitFor({ timeout: 20000 });
  const disabled = await gate.locator("button").first().isDisabled();
  const reason = (await gate.locator(".gate-reason").count()) ? await gate.locator(".gate-reason").first().innerText() : "";
  return { disabled, reason };
};
/** A status chip's tone (StatusChip's class: "badge status-chip <tone>"). */
const toneOf = async (loc) => {
  if (!(await loc.count())) return null;
  const cls = (await loc.first().getAttribute("class")) ?? "";
  return ["ok", "warn", "bad", "info", "neutral"].find((t) => cls.split(/\s+/).includes(t)) ?? null;
};
/** One register row, found through the table's search (the register grows every run). */
const regRow = async (p, ext) => {
  const s = p.locator("[data-channel-intake] .dt-search-input").first();
  if (await s.count()) await s.fill(ext);
  const row = p.locator(`[data-channel-intake] tbody tr:has-text("${ext}")`).first();
  await row.waitFor({ timeout: 20000 });
  return row;
};
/** The "Received via" card, read in one pass: its text, provenance badges, chips and what the channel was shown. */
const snapCard = (p) => p.evaluate(() => {
  const h = [...document.querySelectorAll(".content .card h3")].find((x) => /^Received via/.test((x.textContent || "").trim()));
  const c = h ? h.closest(".card") : null;
  if (!c) return null;
  const tone = (el) => ["ok", "warn", "bad", "info", "neutral"].find((t) => el.classList.contains(t)) || null;
  return {
    text: c.innerText,
    det: [...c.querySelectorAll('[data-lane="det"]')].map((x) => (x.textContent || "").trim()),
    ai: c.querySelectorAll('[data-lane="ai"]').length,
    chips: [...c.querySelectorAll(".status-chip")].map((x) => ({ status: x.getAttribute("data-status"), tone: tone(x) })),
    shown: [...c.querySelectorAll("[data-channel-shown]")].map((x) => ({
      text: x.innerText, statuses: [...x.querySelectorAll(".status-chip")].map((s) => s.getAttribute("data-status")) })),
    declared: [...c.querySelectorAll('[data-channel-declared] [data-lane="source"]')].map((x) => (x.textContent || "").trim()),
  };
});

try {
  console.log("== 1. Deal Pipeline ==");
  await login(page, "rm.user");
  await gotoView(page, "deals", "Deal Pipeline");
  await page.waitForSelector(".content table tbody tr", { timeout: 30000 });
  const search = page.locator(".content .dt-search-input").first();
  const onlyRowsWith = (ref) => until(page, (ref) => {
    const rows = [...document.querySelectorAll(".content table tbody tr")];
    return rows.length > 0 && rows.every((r) => (r.textContent || "").includes(ref));
  }, ref);
  if (await search.count()) { await search.fill(fx.applicationRef); await onlyRowsWith(fx.applicationRef); }
  const row = page.locator(`.content tr:has-text("${fx.applicationRef}")`).first();
  await row.waitFor({ timeout: 20000 });
  const head = await page.locator(".content table thead").first().innerText();
  check("the pipeline has a Channel column", /Channel/i.test(head), head);
  check("the delivered deal reads its channel's label (Online)", /Online/i.test(await row.innerText()), await row.innerText());
  if (await search.count()) { await search.fill(fx.legacyRef); await onlyRowsWith(fx.legacyRef); }
  const legacy = await page.locator(`.content tr:has-text("${fx.legacyRef}")`).first().innerText().catch(() => "");
  check("a deal with no channel reads Not stated", /Not stated/.test(legacy), legacy.slice(0, 300));
  await page.goto(`${BASE}/#/deals?filter=${encodeURIComponent("channel:ONLINE")}`, { waitUntil: "domcontentloaded" });
  await until(page, () => /Showing deals received via/i.test(document.querySelector(".content")?.textContent ?? ""));
  const search2 = page.locator(".content .dt-search-input").first();
  if (await search2.count()) await search2.fill("");
  await until(page, (ref) => [...document.querySelectorAll(".content table tbody tr")]
    .some((r) => (r.textContent || "").includes(ref)), fx.applicationRef, 30000);
  const filtered = await page.locator(".content").innerText();
  const chRows = await page.locator(".content table tbody tr").allInnerTexts();
  check("every row the channel:ONLINE filter shows reads Online", chRows.length >= 1 && chRows.every((r) => /Online/.test(r)),
    JSON.stringify(chRows.slice(0, 5)));
  check("the channel:ONLINE filter narrows the list (notice + no legacy rows)",
    /Showing deals received via/i.test(filtered) && filtered.includes(fx.applicationRef) && !/Not stated/.test(
      await page.locator(".content table tbody").first().innerText().catch(() => "")), filtered.slice(0, 400));
  // a-conformance-8: a channel filter that matches nothing says so, never "the pipeline is empty".
  const nope = `NOPE${Date.now() % 100000}`;
  await page.goto(`${BASE}/#/deals?filter=${encodeURIComponent(`channel:${nope}`)}`, { waitUntil: "domcontentloaded" });
  await until(page, () => /No deals/.test(document.querySelector(".content .dt-empty")?.textContent ?? ""), undefined, 20000);
  const emptyText = await page.locator(".content .dt-empty").first().innerText().catch(() => "");
  check("a channel filter that matches nothing reads 'No deals received via …' with Show all deals",
    /No deals received via/.test(emptyText) && (await page.locator('.content .dt-empty button:has-text("Show all deals")').count()) === 1
    && !/No deals on the pipeline yet/.test(emptyText) && !/New deal/.test(emptyText), emptyText.slice(0, 300));
  await gotoView(page, "deals", "Deal Pipeline");
  await page.click('button:has-text("+ New deal")');
  await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
  const dlg = await page.locator('[role="dialog"]').innerText();
  // Review fix a-testhonesty-9: the select itself, pre-selected on the CODE_VALUE list's default (BRANCH, labelled
  // Branch) — the word "Channel" in the dialog would pass with no select at all, or with one that opens empty.
  const channelSel = '[role="dialog"] select[aria-label="Channel"]';
  const preselected = await until(page, (sel) => {
    const s = document.querySelector(sel);
    return !!s && s.value === "BRANCH";
  }, channelSel, 15000);
  const chosen = await page.evaluate((sel) => {
    const s = document.querySelector(sel);
    return s ? { value: s.value, label: s.selectedOptions?.[0]?.textContent ?? null,
      options: [...s.options].map((o) => o.value) } : null;
  }, channelSel);
  check("the New-deal form offers a Channel select, pre-selected on the list's default: BRANCH, shown as Branch",
    preselected && chosen?.value === "BRANCH" && chosen?.label === "Branch"
      && ["ONLINE", "PARTNER", "API"].every((c) => chosen.options.includes(c)),
    JSON.stringify(chosen) + " " + dlg.slice(0, 200));
  // U3a integration review docs-8: the governed CHANNEL list holds PORTAL (the bank's own application page), and New
  // deal never offers it — a person cannot key a deal in as a self-service application.
  const chCodes = await gw("GET", "/config/api/code-values/CHANNEL", undefined, "rm.user");
  const chList = (chCodes.data?.values ?? []).map((x) => x.code);
  check("the CHANNEL code list holds PORTAL (so the filter below is exercised)",
    chCodes.status === 200 && chList.includes("PORTAL"), `${chCodes.status} ${JSON.stringify(chList)}`);
  check("New deal offers ONLINE, PARTNER and API but never PORTAL",
    !!chosen && ["ONLINE", "PARTNER", "API"].every((c) => chosen.options.includes(c)) && !chosen.options.includes("PORTAL"),
    JSON.stringify(chosen?.options));
  await page.keyboard.press("Escape");
  await until(page, () => !document.querySelector('[role="dialog"]'), undefined, 10000);
  check("no raw JSON on the pipeline", !RAW_JSON.test(await page.locator(".content").innerText()));

  console.log("== 2. Counterparty before adoption ==");
  await openCounterparty(page, fx.counterpartyRef, "Promote to obligor");
  await gateSettles(page, "Promote to obligor", "adopt it first");
  let g = await gateState(page, "Promote to obligor");
  check("before adoption Promote to obligor is blocked with the adopt-first reason (the API client is never the maker)",
    g.disabled && /adopt it first on Channel Intake/.test(g.reason), JSON.stringify(g));
  const kyc = await cardText(page, "KYC & CDD");
  check("the KYC card's SoD rule is ADOPTER ≠ SIGNER (not CREATOR ≠ SIGNER)",
    kyc.includes("ADOPTER ≠ SIGNER") && !kyc.includes("CREATOR ≠ SIGNER"), kyc.slice(0, 400));
  const prospectNote = await page.locator(".notice", { hasText: "governed PROSPECT" }).first().innerText().catch(() => "");
  check("the prospect notice names no API client as the maker", /not adopted yet/.test(prospectNote) && !/apiclient\./.test(prospectNote),
    prospectNote.slice(0, 400));

  console.log("== 3. Channel Intake register ==");
  let v = await gotoView(page, "channelintake", "Channel Intake");
  // The screen is lazily loaded: the route settles before its PageHeader renders, so wait for the header first.
  await page.waitForSelector(".content .page-header h1", { timeout: 15000 }).catch(() => {});
  v.h1 = await page.locator(".content .page-header h1").allInnerTexts().then((a) => a.map((t) => t.trim()));
  check("one page header titled Channel Intake", v.h1.length === 1 && v.h1[0] === "Channel Intake", JSON.stringify(v.h1));
  const head2 = await page.locator("[data-channel-intake] table thead").first().innerText();
  // Review fix a-r4-7: case-insensitive, as the pipeline's /Channel/i — styles.css uppercases th text, so the header's
  // innerText reads "NEGATIVE CHECK" / "WARNINGS" on a correct screen.
  check("the register has Negative check and Warnings columns", /Negative check/i.test(head2) && /Warnings/i.test(head2), head2);
  let reg = await regRow(page, fx.externalRef);
  let txt = await reg.innerText();
  check("the delivered application is listed with its channel reference, awaiting adoption",
    txt.includes(fx.applicationRef) && /AWAITING/i.test(txt), txt);
  check("AWAITING ADOPTION is a warn-toned chip",
    (await toneOf(reg.locator('.status-chip[data-status="AWAITING_ADOPTION"]'))) === "warn", txt);
  check("a clean negative check reads CLEAR in the ok tone",
    (await toneOf(reg.locator('.status-chip[data-status="CLEAR"]'))) === "ok", txt);
  check("Received is shown through fmt.dateTime, never as ISO text", FMT_DATETIME.test(txt) && !ISO_TEXT.test(txt), txt);
  const src = await reg.locator('[data-lane="source"]').first().innerText().catch(() => "");
  check("the channel is a SOURCE badge (the row's reference and declared documents are the channel's)",
    /SOURCE/.test(src) && /ONLINE/i.test(src), src);
  if (fb) {
    const nRow = await regRow(page, fb.negExternalRef);
    check("a negative-list intake reads HIT in the bad tone",
      (await toneOf(nRow.locator('.status-chip[data-status="HIT"]'))) === "bad", await nRow.innerText());
    await nRow.locator('button:has-text("Adopt as maker")').click();
    await page.waitForSelector('[role="dialog"]', { timeout: 10000 });
    const nd = await page.locator('[role="dialog"]').innerText();
    check("the adopt dialog repeats the negative-list HIT before anyone becomes its maker",
      /negative-list check is a HIT/.test(nd), nd.slice(0, 500));
    await page.keyboard.press("Escape");
    await until(page, () => !document.querySelector('[role="dialog"]'), undefined, 10000);
    const bRow = await regRow(page, fb.dupExternalRef);
    const warn = await bRow.locator("[data-intake-warnings]").first().innerText().catch(() => "");
    const titles = await bRow.locator("[data-intake-warnings] [title]").evaluateAll((els) => els.map((e) => e.getAttribute("title") ?? ""));
    check("the duplicate intake's warnings read Channel duplicate, naming the BRANCH application",
      /Channel duplicate/i.test(warn) && titles.some((t) => t.includes(fb.branchRef)), `${warn} ${JSON.stringify(titles)}`);
    const bTxt = await bRow.innerText();
    check("an intake matched to an obligor the bank held reads Existing obligor", /Existing obligor/.test(bTxt), bTxt);
    const aRow = await regRow(page, fb.externalRef);
    const aTxt = await aRow.innerText();
    check("an adopted channel prospect promoted to an obligor reads ADOPTED, never Existing obligor",
      (await aRow.locator('.status-chip[data-status="ADOPTED"]').count()) === 1 && !/Existing obligor/.test(aTxt), aTxt);
    reg = await regRow(page, fx.externalRef);
  }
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
    if (r.data?.intakeAdoptedBy || r.data?.adoptedBy) adopted = r.data; else await sleep(250);
  }
  check("the adoption landed (API) as rm.user", adopted && (adopted.intakeAdoptedBy ?? adopted.adoptedBy) === "rm.user", JSON.stringify(adopted));
  // a-testhonesty-11: the register reload reads every intake row, so wait for the row to say so, never a fixed sleep.
  const rowAdopted = (ext) => until(page, (ext) => {
    const tr = [...document.querySelectorAll("[data-channel-intake] tbody tr")].find((t) => (t.textContent || "").includes(ext));
    const t = tr?.textContent ?? "";
    return /ADOPTED/.test(t) && !/AWAITING/.test(t) && t.includes("rm.user");
  }, ext, 30000);
  await rowAdopted(fx.externalRef);
  txt = await page.locator(`[data-channel-intake] tr:has-text("${fx.externalRef}")`).first().innerText();
  check("the row reads ADOPTED by rm.user", /ADOPTED/i.test(txt) && !/AWAITING/i.test(txt) && txt.includes("rm.user"), txt);
  check("no raw JSON on the register", !RAW_JSON.test(await page.locator("[data-channel-intake]").innerText()));

  // U3a integration review docs-8: a PORTAL row says "Self-asserted identity" in Resolved as; another channel's never.
  // The register read is answered with one extra PORTAL row (a copy of the delivered row), so no portal fixture is needed.
  const portalExt = `PA-UI-${Date.now() % 1000000}`;
  await page.route("**/origination/api/intake", async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const res = await route.fetch();
    const rows = await res.json().catch(() => null);
    if (!Array.isArray(rows) || !rows.length) return route.fulfill({ response: res });
    const base = rows.find((r) => r.externalRef === fx.externalRef) ?? rows[0];
    return route.fulfill({ response: res, json: [{ ...base, id: -1, channel: "PORTAL", externalRef: portalExt }, ...rows] });
  });
  await page.reload({ waitUntil: "domcontentloaded" });
  const resolvedOf = async (ext) => {
    const r = await regRow(page, ext);
    const idx = await page.evaluate(() => [...document.querySelectorAll("[data-channel-intake] table thead th")]
      .findIndex((th) => /Resolved as/i.test(th.textContent || "")));
    return idx < 0 ? null : await r.locator("td").nth(idx).innerText();
  };
  const portalCell = await resolvedOf(portalExt);
  check("a PORTAL row's Resolved as reads Self-asserted identity", /Self-asserted identity/.test(portalCell ?? ""), String(portalCell));
  const onlineCell = await resolvedOf(fx.externalRef);
  check("a non-PORTAL row's Resolved as never reads Self-asserted identity",
    onlineCell != null && !/Self-asserted identity/.test(onlineCell), String(onlineCell));
  await page.unroute("**/origination/api/intake");
  await page.reload({ waitUntil: "domcontentloaded" });

  console.log("== 4. Counterparty after adoption ==");
  await openCounterparty(page, fx.counterpartyRef, "Promote to obligor");
  await gateSettles(page, "Promote to obligor", "ADOPTER ≠ PROMOTER");
  g = await gateState(page, "Promote to obligor");
  check("the adopter's own Promote to obligor is blocked: ADOPTER ≠ PROMOTER, naming them",
    g.disabled && g.reason.includes("ADOPTER ≠ PROMOTER") && g.reason.includes("rm.user"), JSON.stringify(g));
  const note2 = await page.locator(".notice", { hasText: "governed PROSPECT" }).first().innerText().catch(() => "");
  check("the prospect notice names the adopter as the maker, not the API client",
    /adopted it as its maker \(rm\.user\)/.test(note2) && !/apiclient\./.test(note2), note2.slice(0, 400));
  await asPerson("analyst.user", async (p) => {
    await openCounterparty(p, fx.counterpartyRef, "Promote to obligor");
    await gateSettles(p, "Promote to obligor", null);
    const a = await gateState(p, "Promote to obligor");
    check("another person's Promote to obligor is open", !a.disabled && !a.reason, JSON.stringify(a));
    await p.locator('.gate-btn button:has-text("Promote to obligor")').first().click();
    await p.waitForSelector('[role="dialog"]', { timeout: 10000 });
    await p.click('[role="dialog"] button:has-text("Promote")');
    let ob = null;
    for (let i = 0; i < 40 && !ob; i++) {
      const r = await gw("GET", `/counterparty/api/counterparties/${fx.counterpartyId}`, undefined, "rm.user");
      if (r.data?.recordType === "OBLIGOR") ob = r.data; else await sleep(250);
    }
    check("the promotion landed (API): an obligor", !!ob, "");
  });
  await openCounterparty(page, fx.counterpartyRef, "Sign off CDD");
  await gateSettles(page, "Sign off CDD", "ADOPTER ≠ SIGNER");
  g = await gateState(page, "Sign off CDD");
  check("the adopter's own Sign off CDD is blocked: ADOPTER ≠ SIGNER, naming them",
    g.disabled && g.reason.includes("ADOPTER ≠ SIGNER") && g.reason.includes("rm.user"), JSON.stringify(g));
  await asPerson("analyst.user", async (p) => {
    await openCounterparty(p, fx.counterpartyRef, "Sign off CDD");
    const a = await gateState(p, "Sign off CDD");
    check("another person's Sign off CDD carries no SoD block", !/ADOPTER ≠ SIGNER|CREATOR ≠ SIGNER/.test(a.reason), JSON.stringify(a));
  });
  // A fresh read of the register (a reload): before the promotion the row read ADOPTED too.
  await gotoView(page, "channelintake", "Channel Intake");
  await page.reload({ waitUntil: "domcontentloaded" });
  reg = await regRow(page, fx.externalRef);
  await rowAdopted(fx.externalRef);
  txt = await reg.innerText();
  check("once promoted the register still reads ADOPTED, never Existing obligor",
    (await reg.locator('.status-chip[data-status="ADOPTED"]').count()) === 1 && !/Existing obligor/.test(txt), txt);

  console.log("== 5. Deal Workspace: Received via ==");
  await gotoView(page, "workspace", "Deal Workspace", fx.applicationRef).catch(() => {});
  await until(page, () => /Received via[\s\S]*Channel reference[\s\S]*channel was shown/.test(document.querySelector(".content")?.textContent ?? ""), undefined, 30000);
  const card = page.locator(".card", { hasText: "Received via" }).first();
  const ct = await card.innerText().catch(() => "");
  check("the Received via card names the channel and its reference", /Received via Online/i.test(ct) && ct.includes(fx.externalRef), ct.slice(0, 400));
  const docRows = await card.locator("table").first().locator("tbody tr").allInnerTexts().catch(() => []);
  check("it lists the documents with their acceptance (a #id row, its declared type, RECEIVED)",
    docRows.length >= 1 && docRows.every((r) => /#\d+/.test(r) && /Financial statement/i.test(r) && /RECEIVED/i.test(r)),
    JSON.stringify(docRows));
  check("it lists the channel's decision request with latency against budget and what the channel was shown",
    / ms of 5000 ms/.test(ct) && /channel was shown/i.test(ct), ct.slice(0, 600));
  const sa = await snapCard(page);
  check("the documents' declared types sit under the channel's SOURCE badge",
    !!sa && sa.declared.some((t) => /SOURCE/.test(t) && /ONLINE/i.test(t)), JSON.stringify(sa?.declared));
  check("Received and Asked are shown through fmt.dateTime, never as ISO text",
    !!sa && FMT_DATETIME.test(sa.text) && !ISO_TEXT.test(sa.text), sa?.text.slice(0, 600));
  check("a refused request reads REFUSED in what the channel was shown, never the internal IN_REVIEW",
    !!sa && sa.shown.some((s) => s.statuses.includes("REFUSED")) && !sa.chips.some((c) => c.status === "IN_REVIEW"),
    JSON.stringify(sa?.shown));
  check("no raw JSON on the card", !RAW_JSON.test(ct));
  // Owner decision 2026-12-22 (item 14): a channel document counts without a person, so the card's documents line is
  // the server's own verdict — "Complete" only when the server says complete, never inferred from an empty list.
  const vr = await gw("GET", `/origination/api/applications/${encodeURIComponent(fx.applicationRef)}/intake`, undefined, "rm.user");
  const dv = await card.locator("[data-documents-verdict]").first().evaluate((e) => ({
    attr: e.getAttribute("data-documents-verdict"), text: (e.textContent || "").trim() })).catch(() => null);
  check("the card's Documents required line renders the server's verdict (Complete exactly when it says complete)",
    vr.status === 200 && !!dv && (vr.data?.complete === true
      ? dv.attr === "complete" && dv.text === "Complete"
      : dv.attr === "not-complete" && dv.text !== "Complete"), `${vr.status} ${JSON.stringify(vr.data?.complete)} ${JSON.stringify(dv)}`);
  // Owner decision 2026-12-22 (item 14): a person may correct a channel document's type, with a reason.
  await card.locator('button:has-text("Correct type")').first().click().catch(() => {});
  await until(page, () => !!document.querySelector('[role="dialog"]'), undefined, 10000);
  const cdlg = await page.locator('[role="dialog"]').innerText().catch(() => "");
  check("each document offers Correct type: a dialog asking for the type and a reason, keeping the declared type on record",
    /Correct the type of document #\d+/.test(cdlg) && /Document type/i.test(cdlg) && /Reason/i.test(cdlg)
      && /declared it as Financial statement/i.test(cdlg), cdlg.slice(0, 400));
  await page.keyboard.press("Escape");
  await until(page, () => !document.querySelector('[role="dialog"]'), undefined, 10000);
  if (fb) {
    await gotoView(page, "workspace", "Deal Workspace", fb.applicationRef).catch(() => {});
    const prov = `DETERMINISTIC · POLICY ${fb.packCode} v${fb.packVersion}`;
    await until(page, (prov) => {
      const t = document.querySelector(".content")?.textContent ?? "";
      return t.includes(prov) && t.includes("The same customer came in") && /channel was shown/.test(t);
    }, prov, 30000);
    const sb = await snapCard(page);
    check(`the automated decline reads ${prov} (deterministic provenance)`, !!sb && sb.det.some((t) => t === prov),
      JSON.stringify(sb?.det));
    check("no AI badge on the Received via card", !!sb && sb.ai === 0, String(sb?.ai));
    check("the cross-channel duplicate notice names the BRANCH application",
      !!sb && /The same customer came in through another channel/.test(sb.text) && sb.text.includes(fb.branchRef), sb?.text.slice(0, 600));
    const tone = (s) => sb?.chips.find((c) => c.status === s)?.tone ?? null;
    check("AUTO_DECLINE is a bad-toned chip and REPLAYED an info-toned one", tone("AUTO_DECLINE") === "bad" && tone("REPLAYED") === "info",
      JSON.stringify(sb?.chips));
    const declined = (sb?.shown ?? []).find((s) => s.statuses.includes("DECLINED"));
    check("what the channel was shown includes DECLINED with the governed customer text",
      !!declined && declined.text.replace(/\s+/g, " ").includes(String(fb.customerText).replace(/\s+/g, " ").slice(0, 40)),
      JSON.stringify(sb?.shown));
    check("no raw JSON on the automated card", !!sb && !RAW_JSON.test(sb.text));
  }
  if (fb) {
    // Review fix a-r3-9: on fixture B's negative-list intake the EICAR document is NOT_ACCEPTED (the integrity scan
    // refused it); its Correct type is blocked with the reason printed before the click, while the accepted financial
    // statement's stays open. A card that never shows both documents is a FAIL, never a pass on nothing measured.
    await gotoView(page, "workspace", "Deal Workspace", fb.negRef).catch(() => {});
    const both = await until(page, () => {
      const h = [...document.querySelectorAll(".content .card h3")].find((x) => /^Received via/.test((x.textContent || "").trim()));
      const c = h ? h.closest(".card") : null;
      return !!c && !!c.querySelector('table .status-chip[data-status="NOT_ACCEPTED"]')
        && !!c.querySelector('table .status-chip[data-status="RECEIVED"]');
    }, undefined, 30000);
    const docGates = await page.evaluate(() => {
      const h = [...document.querySelectorAll(".content .card h3")].find((x) => /^Received via/.test((x.textContent || "").trim()));
      const t = h ? h.closest(".card")?.querySelector("table") : null;
      return [...(t ? t.querySelectorAll("tbody tr") : [])].map((tr) => {
        const g = [...tr.querySelectorAll(".gate-btn")]
          .find((x) => (x.querySelector("button")?.textContent || "").includes("Correct type"));
        return { status: tr.querySelector(".status-chip")?.getAttribute("data-status") ?? null, present: !!g,
          disabled: !!g?.querySelector("button")?.disabled, reason: (g?.querySelector(".gate-reason")?.textContent || "").trim() };
      });
    });
    const refusedDocs = docGates.filter((g) => g.status === "NOT_ACCEPTED");
    const acceptedDocs = docGates.filter((g) => g.status === "RECEIVED");
    check("a document the integrity check refused (NOT_ACCEPTED): Correct type is blocked, its reason shown before the click",
      both && refusedDocs.length === 1 && refusedDocs.every((g) => g.present && g.disabled
        && g.reason === "A document the integrity check refused never meets a required type; ask the channel to send it again."),
      JSON.stringify(docGates));
    check("…while the accepted document's Correct type stays open",
      both && acceptedDocs.length === 1 && acceptedDocs.every((g) => g.present && !g.disabled && g.reason === ""),
      JSON.stringify(docGates));
  }

  console.log("== 6. readers without originate, and without channel-intake-review ==");
  await asPerson("credit.officer", async (p) => {
    await gotoView(p, "channelintake", "Channel Intake");
    await p.waitForSelector("[data-channel-intake] table tbody tr", { timeout: 20000 });
    check("credit.officer reads the register", (await p.locator(`[data-channel-intake] tr:has-text("${fx.externalRef}")`).count()) > 0);
  });
  await asPerson("cro", async (p) => {
    let opened = true;
    await gotoView(p, "channelintake", "Channel Intake").catch(() => { opened = false; });
    await until(p, () => !!document.querySelector("[data-channel-intake] [data-refusal], [data-channel-intake] table, [data-channel-intake] .dt-empty, [data-channel-intake] .error-state"),
      undefined, 20000);
    const refusals = await p.locator("[data-channel-intake] [data-refusal]").count();
    const scope = await p.locator("[data-channel-intake]").innerText().catch(() => "");
    check("the CRO (no channel-intake-review) gets one refusal notice, no 'No rows' table",
      opened && refusals === 1 && (await p.locator("[data-channel-intake] table").count()) === 0
      && (await p.locator("[data-channel-intake] .dt-empty").count()) === 0, `${opened} ${refusals} ${scope.slice(0, 300)}`);
  });
} finally {
  await browser.close();
}
console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
