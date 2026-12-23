#!/usr/bin/env node
/**
 * Theme T, week 4 — the Islamic depth screens, STACK-FREE: a private Vite dev server on an OS-assigned port
 * (stackfree_common.mjs); the real modules are rendered with react-dom/server from fake decision-service views, and the
 * code-value reads are answered by a fake fetch. Nothing reaches a Helix service.
 *
 *   M. CommodityMurabahaPanel in every step (no trade, ordered, send failed, accepted, owned, frozen, sold, cancelled,
 *      not applicable): the trade chip, the next step, every precondition with the read it came from, the steps with
 *      their evidence, Not stated where nothing is held, and the reason under each blocked GateButton BEFORE any click
 *      (treasury orders, never the RM of record; the sale waits for ownership, is recorded by operations, never the
 *      purchaser or the RM of record; a frozen trade is not sold).
 *   L. The decision-local rounds: LocalRoundView (the proposer, the convener, the RM of record, a voted scholar, a
 *      non-member each blocked with the reason; a closed or stale round takes no opinion), ShariaAmendmentStatusView
 *      (the chip, the convene reason before the click, the open round), and ShariaBoardView's standing round, policy
 *      and re-review action with its reason.
 *   K. CodeSelect scoped by jurisdiction: the BH-CBB read asks for `?jurisdiction=BH-CBB` and offers the scoped
 *      Islamic values; the unscoped read neither asks nor offers them; the two are cached apart.
 *   R. IslamicContractPanel: a confirmed Musharaka ratio stated with its source (never "Not stated", never raw).
 *   J. No raw JSON in any of the markup.
 *
 *   node e2e/stackfree_islamic_depth.mjs
 */
import { startVite, reporter } from "./stackfree_common.mjs";

const R = reporter("stack-free Islamic depth suite");
const vite = await startVite();

try {
  const { renderToStaticMarkup } = await import("react-dom/server");
  const React = (await import("react")).default;
  const { QueryClientProvider } = await import("@tanstack/react-query");
  const { queryClient } = await vite.server.ssrLoadModule("/src/query.ts");
  const { AppContext } = await vite.server.ssrLoadModule("/src/app-context.tsx");
  const cm = await vite.server.ssrLoadModule("/src/pages/CommodityMurabahaCard.tsx");
  const lr = await vite.server.ssrLoadModule("/src/pages/ShariaLocalRounds.tsx");
  const am = await vite.server.ssrLoadModule("/src/pages/ShariaAmendmentStatus.tsx");
  const card = await vite.server.ssrLoadModule("/src/pages/ShariaBoardCard.tsx");
  const panel = await vite.server.ssrLoadModule("/src/pages/IslamicContractPanel.tsx");
  const codes = await vite.server.ssrLoadModule("/src/code-values.ts");
  const ui = await vite.server.ssrLoadModule("/src/ui.tsx");
  const api = await vite.server.ssrLoadModule("/src/api.ts");
  const h = React.createElement;
  const ctxFor = (actor, roles) => ({ actor, roles, notify() {}, nav() {}, aiEnabled: {}, view: "x", focusSeq: 0, setDeal() {},
    setCounterparty() {}, setFilter() {}, consumeFocus() {}, refreshAi: async () => {}, recentDeals: [], registerDealBar: () => () => {},
    dealBarMounted: false });
  const render = (el, actor = "treasury.ops", roles = ["TREASURY_OPS"]) =>
    renderToStaticMarkup(h(QueryClientProvider, { client: queryClient }, h(AppContext.Provider, { value: ctxFor(actor, roles) }, el)));
  const rawJson = (m) => /\{\s*&quot;|\{"[a-zA-Z]+":|\[object Object\]/.test(m);
  const noop = () => {};
  const all = [];

  /* ================================================================== M. the commodity card */
  R.section("M. CommodityMurabahaPanel in every step");
  {
    const pre = (met = true) => [
      { key: "MURABAHA_FACILITY", source: "GET /origination/api/applications/{ref}/envelope", met: true, reason: "MURABAHA (strict)" },
      { key: "SANCTIONED", source: "GET /decision/api/decisions/{ref}", met, reason: met ? "APPROVE #7" : "No approval of record" },
      { key: "SHARIA_APPROVED", source: "GET /decision/api/sharia/{ref}", met: null, reason: "risk-service unavailable" },
    ];
    const step = (id, s, extra = {}) => ({ stepId: id, step: s, actor: "treasury.ops", actorType: "HUMAN", recordedAt: `2026-12-23T0${id}:00:00Z`, ...extra });
    const trade = (status, steps, extra = {}) => ({ tradeId: 11, applicationReference: "APP-M1", facilityRef: "FAC-1", tradeNo: 1,
      brokerCode: "BRK-1", brokerOrderRef: "BO-77", clientOrderId: "COMMODITY/BRK-1/APP-M1/FAC-1/1", commodity: "COPPER",
      amount: "2000000.000", currency: "BHD", status, createdBy: "treasury.ops", createdAt: "2026-12-23T01:00:00Z", steps, ...extra });
    const fac = (trades, nextStep, met = true) => ({ facilityRef: "FAC-1", facilityType: "MURABAHA", contract: "MURABAHA", amount: 2000000,
      currency: "BHD", trades, preconditions: pre(met), nextStep });
    const viewOf = (f, extra = {}) => ({ applicationReference: "APP-M1", deterministic: true, status: "APPLICABLE", rmOfRecord: "rm.user",
      brokers: [{ code: "BRK-1", name: "Metals Desk", commodities: ["COPPER"], currencies: ["BHD"], jurisdictions: ["BH-CBB"], egressAllowed: true }],
      facilities: [f], ...extra });
    const show = (view, actor, roles) => {
      const m = render(h(cm.CommodityMurabahaPanel, { view, actor, roles, onPurchase: noop, onResend: noop, onFetch: noop, onSale: noop, onCancel: noop }), actor, roles);
      all.push(m);
      return m;
    };

    const none = viewOf(fac([], { step: "PURCHASE", reason: "Order the commodity purchase from an approved broker." }));
    const asTreasury = show(none, "treasury.ops", ["TREASURY_OPS"]);
    R.check("no trade: the chip reads No trade yet, the next step and every precondition with its read are shown",
      /No trade yet/.test(asTreasury) && /Order the commodity purchase from an approved broker/.test(asTreasury)
      && /GET \/decision\/api\/sharia\/\{ref\}/.test(asTreasury) && /Metals Desk \(BRK-1\)/.test(asTreasury), asTreasury.slice(0, 1500));
    R.check("...a precondition the server could not read is Not stated with its reason, never met",
      /Not stated/.test(asTreasury) && /risk-service unavailable/.test(asTreasury), asTreasury);
    R.check("...treasury sees no blocking reason on Order", !/do not hold TREASURY_OPS|RM of record of this deal/.test(asTreasury)
      && /Order the commodity purchase…/.test(asTreasury));
    const asRm = show(none, "rm.user", ["RM", "TREASURY_OPS"]);
    R.check("...the RM of record is blocked before the click, even holding TREASURY_OPS (SoD · RM ≠ TRADER)",
      /RM ≠ TRADER/.test(asRm), asRm);
    const asOps = show(none, "credit.ops", ["CREDIT_OPS"]);
    R.check("...a person without TREASURY_OPS is blocked with the reason", /do not hold TREASURY_OPS/.test(asOps), asOps);
    const noBroker = show(viewOf(fac([], { step: "PURCHASE", reason: "Order the purchase." }), { brokers: [], brokersReason: undefined }),
      "treasury.ops", ["TREASURY_OPS"]);
    R.check("...no approved broker: Order is blocked naming the COMMODITY_BROKER register; the brokers read None held",
      /No approved commodity broker is held in the COMMODITY_BROKER register/.test(noBroker) && /None held/.test(noBroker), noBroker);
    const unsanctioned = show(viewOf(fac([], { step: "WAIT", reason: "MURABAHA_NOT_SANCTIONED: no approval of record." }, false)),
      "treasury.ops", ["TREASURY_OPS"]);
    R.check("...a precondition not met: Order is blocked with the server's next-step reason, the row reads Not met",
      /MURABAHA_NOT_SANCTIONED: no approval of record/.test(unsanctioned) && /Not met/.test(unsanctioned), unsanctioned);

    const ordered = show(viewOf(fac([trade("SEND_FAILED", [step(1, "PURCHASE_ORDERED")], { brokerOrderRef: null })],
      { step: "RESEND", reason: "The order was not delivered; re-send it.", tradeId: 11 })), "treasury.ops", ["TREASURY_OPS"]);
    R.check("send failed: the chip, Re-send offered, the trade's Ordered by and the step listed",
      /Order not delivered/.test(ordered) && /Re-send the order/.test(ordered) && /Purchase ordered/.test(ordered)
      && /treasury\.ops/.test(ordered), ordered);
    R.check("...the sale is blocked before the click: the bank does not own the commodity yet (the Sharia rule)",
      /The bank does not own the commodity yet/.test(ordered), ordered);
    R.check("...an open trade not yet owned offers Cancel to treasury (the positive control for the absent-once-owned checks)",
      /Cancel the trade…/.test(ordered), ordered);
    R.check("...the facility amount of record goes through fmt.money in its currency, never the raw figure",
      ordered.includes(api.fmt.money(2000000, "BHD")) && !/>2000000 BHD</.test(ordered), ordered);
    R.check("...the trade's amount is the exact grouped figure with its currency (never rounded, never raw)",
      /2,000,000\.000 BHD/.test(ordered) && !/2000000\.000 BHD/.test(ordered), ordered);
    R.check("...the step's recorded time goes through fmt.dateTime, never the raw ISO timestamp",
      ordered.includes(api.fmt.dateTime("2026-12-23T01:00:00Z")) && !/2026-12-23T01:00:00Z/.test(ordered), ordered);

    const accepted = show(viewOf(fac([trade("ACCEPTED", [step(1, "PURCHASE_ORDERED"), step(2, "ORDER_ACCEPTED", { actor: "system.decision-service", actorType: "SYSTEM" })])],
      { step: "FETCH", reason: "Fetch the broker's confirmations.", tradeId: 11 })), "treasury.ops", ["TREASURY_OPS"]);
    R.check("accepted: the chip and Fetch offered, the broker's order reference shown",
      /Accepted by the broker/.test(accepted) && /Fetch the broker&#x27;s confirmations|Fetch the broker's confirmations/.test(accepted)
      && /order BO-77/.test(accepted), accepted);
    R.check("...an accepted trade, not yet owned, offers Cancel to treasury", /Cancel the trade…/.test(accepted), accepted);

    const ownedSteps = [step(1, "PURCHASE_ORDERED"), step(2, "ORDER_ACCEPTED"),
      step(3, "PURCHASE_CONFIRMED", { quantity: "250", unit: "MT", price: "2000000.000", currency: "BHD", evidenceDocumentId: 91, evidenceSha256: "ab".repeat(32) }),
      step(4, "OWNERSHIP_TRANSFERRED", { brokerStatedAt: "2026-12-23T03:30:00Z", evidenceDocumentId: 92 })];
    const owned = viewOf(fac([trade("OWNED", ownedSteps)], { step: "SALE", reason: "Record the sale to the customer.", tradeId: 11 }));
    const asCreditOps = show(owned, "credit.ops", ["CREDIT_OPS"]);
    R.check("owned: the chip, the confirmed figures (250 MT · 2,000,000.000 BHD), the evidence documents and the broker's time",
      /Owned by the bank/.test(asCreditOps) && /250 MT · 2,000,000\.000 BHD/.test(asCreditOps) && /Document #91/.test(asCreditOps)
      && /Document #92/.test(asCreditOps) && asCreditOps.includes(api.fmt.dateTime("2026-12-23T03:30:00Z"))
      && !/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(asCreditOps), asCreditOps);
    R.check("...credit operations may record the sale (no blocking reason), and Cancel is gone once owned",
      !/do not hold CREDIT_OPS|PURCHASER ≠ SELLER|RM ≠ SELLER|does not own/.test(asCreditOps)
      && /Record the sale to the customer…/.test(asCreditOps) && !/Cancel the trade…/.test(asCreditOps), asCreditOps);
    const asPurchaser = show(owned, "treasury.ops", ["TREASURY_OPS", "CREDIT_OPS"]);
    R.check("...the purchase's initiator is blocked from the sale (SoD · PURCHASER ≠ SELLER)", /PURCHASER ≠ SELLER/.test(asPurchaser), asPurchaser);
    const asRmSale = show(owned, "rm.user", ["RM", "CREDIT_OPS"]);
    R.check("...the RM of record is blocked from the sale (SoD · RM ≠ SELLER)", /RM ≠ SELLER/.test(asRmSale), asRmSale);
    const asTreasurySale = show(owned, "treasury.two", ["TREASURY_OPS"]);
    R.check("...a person without CREDIT_OPS / CAD_OPS is blocked from the sale", /do not hold CREDIT_OPS or CAD_OPS/.test(asTreasurySale), asTreasurySale);

    const frozen = show(viewOf(fac([trade("FROZEN", [...ownedSteps, step(5, "CONFIRMATION_DIFFERS", { detail: "price 2000001.000 differs from the order" })])],
      { step: "FROZEN", reason: "MURABAHA_CONFIRMATION_DIFFERS: a confirmation differed." })), "credit.ops", ["CREDIT_OPS"]);
    R.check("frozen: the chip, the differing step with its detail, and the sale blocked (a frozen trade is not sold)",
      /Frozen — a confirmation differed/.test(frozen) && /Confirmation differs/.test(frozen) && /price 2000001\.000 differs/.test(frozen)
      && /the trade is frozen and cannot be sold/.test(frozen), frozen);

    const frozenEarly = show(viewOf(fac([trade("FROZEN", [step(1, "PURCHASE_ORDERED"), step(2, "ORDER_ACCEPTED"),
      step(3, "CONFIRMATION_DIFFERS", { detail: "price 2000001.000 differs from the order" })])],
      { step: "FROZEN", reason: "MURABAHA_CONFIRMATION_DIFFERS: a confirmation differed." })), "treasury.ops", ["TREASURY_OPS"]);
    R.check("frozen before ownership passed: Cancel IS offered (the ownership condition, not a missing button)",
      /Frozen — a confirmation differed/.test(frozenEarly) && /Cancel the trade…/.test(frozenEarly), frozenEarly);

    const frozenOwned = show(viewOf(fac([trade("FROZEN", [...ownedSteps, step(5, "CONFIRMATION_DIFFERS", { detail: "a later re-delivery differs" })])],
      { step: "FROZEN", reason: "MURABAHA_CONFIRMATION_DIFFERS: a confirmation differed." })), "treasury.ops", ["TREASURY_OPS"]);
    R.check("frozen after ownership passed: Cancel is not offered (server: MURABAHA_CANCEL_AFTER_OWNERSHIP)",
      /Frozen — a confirmation differed/.test(frozenOwned) && !/Cancel the trade…/.test(frozenOwned), frozenOwned);

    const sold = show(viewOf(fac([trade("SOLD", [...ownedSteps, step(5, "SOLD_TO_CUSTOMER", { actor: "credit.ops", price: "2120000.000", currency: "BHD", evidenceDocumentId: 93 })])],
      { step: "DONE", reason: "Sold; the money gates allow the facility's release." })), "credit.ops", ["CREDIT_OPS"]);
    R.check("sold: the chip reads Sold to the customer, the sale step at the deferred sale price, no action is offered",
      /Sold to the customer/.test(sold) && /2,120,000\.000 BHD/.test(sold) && !/Record the sale to the customer…/.test(sold)
      && !/Re-send the order|Cancel the trade…/.test(sold), sold);

    const cancelled = show(viewOf(fac([trade("CANCELLED", [step(1, "PURCHASE_ORDERED"), step(2, "SEND_FAILED", { detail: "the broker was unreachable" }),
      step(3, "CANCELLED", { note: "Customer withdrew before ownership." }),
      step(4, "ORDER_ANSWER_NOT_APPLIED", { actor: "system.decision-service", actorType: "SYSTEM",
        detail: "Recorded, not applied: the broker answered after it became CANCELLED — ACCEPTED as BO-78", evidenceDocumentId: 94 })])],
      { step: "PURCHASE", reason: "Order the commodity purchase." })), "treasury.ops", ["TREASURY_OPS"]);
    R.check("cancelled: the chip, the cancellation's note, and a new order offered", /Cancelled/.test(cancelled)
      && /Customer withdrew before ownership/.test(cancelled) && /Order the commodity purchase…/.test(cancelled), cancelled);
    R.check("...a failed delivery and a late broker answer read as plain step labels with their evidence, never the raw codes",
      /Order not delivered/.test(cancelled) && /Broker answer not applied/.test(cancelled) && /ACCEPTED as BO-78/.test(cancelled)
      && /Document #94/.test(cancelled) && !/ORDER_ANSWER_NOT_APPLIED|>SEND_FAILED</.test(cancelled), cancelled);

    const unread = show(viewOf(fac([trade("ORDERED", [step(1, "PURCHASE_ORDERED")], { commodity: "", amount: null, createdBy: "" })],
      { step: "WAIT", reason: "Awaiting the broker." }), { rmOfRecord: null, rmOfRecordReason: "counterparty-service unavailable", brokers: null,
      brokersReason: "config-service unavailable" }), "treasury.ops", ["TREASURY_OPS"]);
    R.check("nothing held reads Not stated (commodity, amount, ordered by) and an unread read gives its reason",
      (unread.match(/Not stated/g) || []).length >= 3 && /counterparty-service unavailable/.test(unread)
      && /config-service unavailable/.test(unread), unread);
  }

  /* ================================================================== L. the local rounds */
  R.section("L. decision-local rounds, the amendment status and the standing round");
  {
    const round = { roundNo: 3, kind: "AMENDMENT", amendmentId: 5, amendmentStatus: "PROPOSED", facilityRef: "FAC-1",
      amendmentProposedBy: "rm.head", quorum: 2, convenedBy: "sharia.convener", convenedAt: "2026-12-23T05:00:00Z", pricingId: 41,
      opinions: [{ voter: "sharia.amina", outcome: "APPROVE", rationale: "The new tenor is permissible.", castAt: "2026-12-23T05:10:00Z" }],
      approvals: 1, dissents: 0, status: "IN_REVIEW", open: true };
    const lv = (r, actor, roles, rm = "rm.user") => {
      const m = render(h(lr.LocalRoundView, { round: r, actor, roles, rmOfRecord: rm, onOpinion: noop }), actor, roles);
      all.push(m);
      return m;
    };
    const free = lv(round, "sharia.bilal", ["SHARIA_BOARD"]);
    R.check("an amendment round: Round 3, the amendment, the chip, 1 of 2, the convener, the price pinned, the opinion",
      /Round 3/.test(free) && /Amendment #5/.test(free) && /In review/.test(free) && /1 of 2 approvals/.test(free)
      && /sharia\.convener/.test(free) && /#41/.test(free) && /The new tenor is permissible/.test(free), free);
    R.check("...a scholar who has not voted sees no blocking reason", !/SoD|already gave|do not hold SHARIA_BOARD/.test(free), free);
    R.check("...the amendment's proposer is blocked before the click (SoD · PROPOSER ≠ SHARIA VOTER)",
      /PROPOSER ≠ SHARIA VOTER/.test(lv(round, "rm.head", ["RM_HEAD", "SHARIA_BOARD"])));
    R.check("...the convener is blocked (SoD · CONVENER ≠ VOTER)", /CONVENER ≠ VOTER/.test(lv(round, "sharia.convener", ["SHARIA_BOARD"])));
    R.check("...the RM of record is blocked (SoD · RM ≠ SHARIA VOTER)", /RM ≠ SHARIA VOTER/.test(lv(round, "rm.user", ["RM", "SHARIA_BOARD"])));
    R.check("...a scholar who already voted is blocked", /already gave an opinion/.test(lv(round, "sharia.amina", ["SHARIA_BOARD"])));
    R.check("...a non-member is blocked", /do not hold SHARIA_BOARD/.test(lv(round, "credit.ops", ["CREDIT_OPS"])));
    const closed = lv({ ...round, status: "APPROVED", closedByVotes: true, approvals: 2 }, "sharia.chaudhry", ["SHARIA_BOARD"]);
    R.check("a round closed at quorum takes no opinion, with the reason", /Approved by the board/.test(closed) && /The round is closed/.test(closed), closed);
    const stale = lv({ ...round, status: "STALE", reason: "The accepted price of record moved from #41 to #52." }, "sharia.chaudhry", ["SHARIA_BOARD"]);
    R.check("a stale round names what moved and takes no opinion", /Stale — the pins moved/.test(stale)
      && (stale.match(/moved from #41 to #52/g) || []).length >= 1, stale);
    const rereview = lv({ ...round, kind: "REREVIEW", amendmentId: null, amendmentProposedBy: null }, "sharia.bilal", ["SHARIA_BOARD"]);
    R.check("a re-review round reads as one, with its Reject action", /Re-review after the decision/.test(rereview)
      && /Reject…/.test(rereview), rereview);
    const reCons = lr.localRejectConsequence({ kind: "REREVIEW" }), amCons = lr.localRejectConsequence({ kind: "AMENDMENT" });
    R.check("...a dissent on a re-review rejects the deal, and on an amendment round rejects the amendment (each lacks the other's text)",
      reCons === "one dissent on a re-review rejects the deal" && amCons === "one dissent rejects this amendment"
      && !/amendment/.test(reCons) && !/re-review|deal/.test(amCons), `${reCons} | ${amCons}`);
    R.check("localVoteBlock on a CLOSED amendment round gives the server's reason",
      lr.localVoteBlock({ ...round, status: "CLOSED", reason: "SHARIA_AMENDMENT_CLOSED: the amendment was rejected." }, "sharia.bilal", ["SHARIA_BOARD"])
      === "SHARIA_AMENDMENT_CLOSED: the amendment was rejected.");

    const amv = (v, actor, roles) => {
      const m = render(h(am.ShariaAmendmentStatusView, { verdict: v, actor, roles, onConvene: noop, onOpinion: noop }), actor, roles);
      all.push(m);
      return m;
    };
    const need = { applicationReference: "APP-M1", amendmentId: 5, facilityRef: "FAC-1", facilityType: "MURABAHA", amendmentStatus: "PROPOSED",
      proposedBy: "rm.head", contract: "MURABAHA", status: "NOT_CONVENED", refusal: "SHARIA_AMENDMENT_REVIEW_REQUIRED",
      reason: "SHARIA_AMENDMENT_REVIEW_REQUIRED: the amendment of an Islamic facility needs its own Sharia round.", rounds: [], rmOfRecord: "rm.user" };
    const a1 = amv(need, "credit.ops", ["CREDIT_OPS"]);
    R.check("ShariaAmendmentStatusView, a review required: the chip, the server's reason, Convene with no blocking reason",
      /data-sharia-amendment="5"/.test(a1) && /Sharia: Not convened/.test(a1) && /needs its own Sharia round/.test(a1)
      && /Convene the Sharia board…/.test(a1) && !/do not hold a role with WORKFLOW_ADVANCE/.test(a1), a1);
    const a2 = amv(need, "sharia.amina", ["SHARIA_BOARD"]);
    R.check("...a person without WORKFLOW_ADVANCE sees the reason before the click", /do not hold a role with WORKFLOW_ADVANCE/.test(a2), a2);
    const a3 = amv({ ...need, amendmentStatus: "REJECTED" }, "credit.ops", ["CREDIT_OPS"]);
    R.check("...an amendment no longer PROPOSED offers no convene", !/Convene the Sharia board…/.test(a3), a3);
    const a4 = amv({ ...need, status: "IN_REVIEW", reason: null, rounds: [round] }, "sharia.bilal", ["SHARIA_BOARD"]);
    R.check("...an open round is shown in place, with its vote actions, and no second convene",
      /data-sharia-local-round="3"/.test(a4) && /Approve…/.test(a4) && !/Convene the Sharia board…/.test(a4), a4);
    const a5 = amv({ ...need, status: "REJECTED", reason: "A scholar dissented on the amendment." }, "credit.ops", ["CREDIT_OPS"]);
    R.check("...a rejected amendment states the dissent and the convene reason", /dissented on the amendment/.test(a5)
      && /a dissent stands/.test(a5), a5);
    R.check("...a conventional facility renders nothing", amv({ ...need, status: "NOT_APPLICABLE" }, "credit.ops", ["CREDIT_OPS"]) === "");

    const base = { applicationReference: "APP-M1", stageKey: "SHARIA_REVIEW", contract: "MURABAHA", nature: "SALE", facilityTypes: ["MURABAHA"],
      currentPricingId: 52, currentAcceptedBy: "credit.officer", roundNo: 1, quorum: 2, convenedBy: "sharia.convener", pricingId: 41,
      pricingAcceptedBy: "credit.officer", structureFingerprint: "abc", approvals: 2, opinions: [] };
    const bv = (v, actor, roles) => {
      const m = render(h(card.ShariaBoardView, { verdict: v, actor, roles, onConvene: noop, onOpinion: noop, onRereview: noop, onLocalOpinion: noop }), actor, roles);
      all.push(m);
      return m;
    };
    const st = { ...base, status: "STALE", refusal: "SHARIA_REVIEW_STALE", reason: "The accepted price of record moved from #41 to #52.",
      standingRound: { roundNo: 1, kind: "LIFECYCLE" }, reviewPolicy: { rereviewScholarsMustDiffer: false, basis: "BUILT_IN_DEFAULT" },
      localRounds: [{ ...round, status: "REJECTED", dissents: 1, open: false, closedByVotes: true }] };
    const b1 = bv(st, "credit.ops", ["CREDIT_OPS"]);
    R.check("ShariaBoardView after the decision: the standing round, the policy (built-in default), the local rounds listed",
      /Standing round/.test(b1) && /Round 1 \(lifecycle\)/.test(b1) && /Scholars may give an opinion again/.test(b1)
      && /built-in default/.test(b1) && /data-sharia-local-round="3"/.test(b1), b1);
    R.check("...a STALE review offers the re-review with no blocking reason for a WORKFLOW_ADVANCE holder",
      card.rereviewBlock(st, "credit.ops", ["CREDIT_OPS"]) === null && /re-review/i.test(b1), b1);
    R.check("...the re-review is blocked with the reason while a round is open, over a dissent, and on a review that is not STALE",
      /one round is open per deal/.test(card.rereviewBlock({ ...st, localRounds: [round] }, "credit.ops", ["CREDIT_OPS"]))
      && /a dissent stands/.test(card.rereviewBlock({ ...st, status: "REJECTED" }, "credit.ops", ["CREDIT_OPS"]))
      && /for a STALE review/.test(card.rereviewBlock({ ...st, status: "APPROVED" }, "credit.ops", ["CREDIT_OPS"]))
      && /WORKFLOW_ADVANCE/.test(card.rereviewBlock(st, "sharia.amina", ["SHARIA_BOARD"])));
    const b2 = bv({ ...st, reviewPolicy: { rereviewScholarsMustDiffer: true, basis: "SHARIA_REVIEW_POLICY" } }, "credit.ops", ["CREDIT_OPS"]);
    R.check("...a governed policy saying scholars must differ is stated", /Scholars of the standing round must differ/.test(b2)
      && !/built-in default/.test(b2), b2);

    // Review fixes: the gates the server applies are shown before the click.
    const preDecision = { ...base, status: "STALE", refusal: "SHARIA_REVIEW_STALE", reason: "The accepted price of record moved from #41 to #52." };
    R.check("before the credit decision a STALE review offers no re-review, naming the send-back (server: SHARIA_REREVIEW_BEFORE_DECISION)",
      /credit decision is not taken yet/.test(card.rereviewBlock(preDecision, "credit.ops", ["CREDIT_OPS"], false) ?? "")
      && /send-back/.test(card.rereviewBlock(preDecision, "credit.ops", ["CREDIT_OPS"], false) ?? ""));
    R.check("...a decision that could not be read blocks the re-review (fail closed), a DECIDED one allows it",
      /could not be read/.test(card.rereviewBlock(preDecision, "credit.ops", ["CREDIT_OPS"], null) ?? "")
      && card.rereviewBlock(preDecision, "credit.ops", ["CREDIT_OPS"], true) === null);
    R.check("after the decision, with no local round yet, convene names the re-review rather than the send-back",
      /through the re-review or an amendment's review/.test(card.conveneBlock(preDecision, "credit.ops", true) ?? "")
      && /send-back/.test(card.conveneBlock(preDecision, "credit.ops", false) ?? ""));
    const rr = { ...round, kind: "REREVIEW", amendmentId: null, amendmentProposedBy: null, standingRoundBefore: 1,
      standingRoundScholars: ["sharia.amina", "sharia.bilal"], opinions: [] };
    R.check("a scholar of the standing round is blocked when the policy says scholars must differ (and when it is not stated)",
      /standing round/.test(lr.localVoteBlock(rr, "sharia.bilal", ["SHARIA_BOARD"], "rm.user", true) ?? "")
      && /SHARIA_REVIEW_POLICY/.test(lr.localVoteBlock(rr, "sharia.bilal", ["SHARIA_BOARD"], "rm.user", null) ?? ""));
    R.check("...but not when the policy allows it, and another scholar is never blocked by it",
      lr.localVoteBlock(rr, "sharia.bilal", ["SHARIA_BOARD"], "rm.user", false) === null
      && lr.localVoteBlock(rr, "sharia.chaudhry", ["SHARIA_BOARD"], "rm.user", true) === null);
    const a6 = amv({ ...need, dealStatus: "STALE", dealReason: "The accepted price of record moved." }, "credit.ops", ["CREDIT_OPS"]);
    R.check("an amendment's convene is blocked before the click on a deal review that is not APPROVED",
      /only on an approved deal/.test(a6) && /reads STALE/.test(a6), a6);
    const a7 = amv({ ...need, dealStatus: "APPROVED", liveMurabahaTrade: "commodity trade #11 (SOLD)" }, "credit.ops", ["CREDIT_OPS"]);
    R.check("...and on a Murabaha holding a live commodity trade", /commodity trade #11 \(SOLD\)/.test(a7), a7);
  }

  /* ================================================================== K. CodeSelect by jurisdiction */
  R.section("K. CodeSelect scoped by jurisdiction");
  {
    const seen = [];
    const realFetch = globalThis.fetch;
    const unscoped = [{ code: "TERM_LOAN", label: "Term loan" }, { code: "WORKING_CAPITAL", label: "Working capital" }];
    const scoped = [{ code: "MURABAHA", label: "Murabaha" }, { code: "IJARA", label: "Ijara" }, { code: "MUSHARAKA", label: "Musharaka" }];
    globalThis.fetch = async (url) => {
      const u = String(url);
      seen.push(u);
      const bh = /[?&]jurisdiction=BH-CBB/.test(u);
      const body = { domain: "FACILITY_TYPE", values: bh ? [...unscoped, ...scoped] : unscoped };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    };
    try {
      const bhVals = await codes.loadCodes("FACILITY_TYPE", "BH-CBB");
      const plainVals = await codes.loadCodes("FACILITY_TYPE");
      R.check("the BH-CBB read asks config-service with ?jurisdiction=BH-CBB; the unscoped read carries no parameter",
        seen.some((u) => /\/config\/api\/code-values\/FACILITY_TYPE\?jurisdiction=BH-CBB$/.test(u))
        && seen.some((u) => /\/config\/api\/code-values\/FACILITY_TYPE$/.test(u)), seen);
      R.check("...the two are cached apart (BH-CBB holds the Islamic values, the unscoped list does not)",
        bhVals.some((v) => v.code === "MURABAHA") && !plainVals.some((v) => v.code === "MURABAHA"), { bhVals, plainVals });
      const sel = (jurisdiction) => render(h(ui.CodeSelect, { domain: "FACILITY_TYPE", value: "", onChange: noop, autoSingle: false,
        applyMasterDefault: false, jurisdiction }), "rm.user", ["RM"]);
      const bh = sel("BH-CBB"), none = sel(undefined), inr = sel("IN-RBI");
      all.push(bh, none);
      R.check("CodeSelect with jurisdiction BH-CBB offers Murabaha, Ijara and Musharaka beside the unscoped types",
        /Murabaha/.test(bh) && /Ijara/.test(bh) && /Musharaka/.test(bh) && /Term loan/.test(bh), bh);
      R.check("...without a jurisdiction the shipped list is offered, with no Islamic type", /Term loan/.test(none)
        && !/Murabaha|Ijara|Musharaka/.test(none), none);
      R.check("...another jurisdiction (not yet read) offers no Islamic type", !/Murabaha|Ijara|Musharaka/.test(inr), inr);
      const before = seen.length;
      await codes.loadCodes("FACILITY_TYPE", "BH-CBB");
      R.check("...a second BH-CBB read is served from the cache (no new request)", seen.length === before, seen);
    } finally {
      globalThis.fetch = realFetch;
    }
  }

  /* ================================================================== R. the stated ratio */
  R.section("R. IslamicContractPanel: a confirmed Musharaka ratio");
  {
    const block = { contract: "MUSHARAKA", nature: "PARTNERSHIP", rateLabel: "PROFIT_RATE", packCode: "cbb_pricing_illustrative", packVersion: 2,
      profitRate: 0.065, deterministic: true, facilities: [{ reference: "FAC-9", facilityType: "MUSHARAKA", contract: "MUSHARAKA",
        method: "EXPECTED_PROFIT_RATE", currency: "BHD", status: "STATED", figures: { profitSharingRatio: { bank: 0.65, customer: 0.35 } },
        profitSharingRatioSource: { termId: 4, sourceDocumentId: 31, enteredBy: "credit.ops", confirmedBy: "credit.officer" } }] };
    const m = render(h(panel.IslamicContractPanel, { block }));
    all.push(m);
    R.check("the confirmed ratio reads Bank 65.00% · Customer 35.00% (never Not stated, never raw)",
      /Bank 65\.00% · Customer 35\.00%/.test(m) && !/>Not stated</.test(m), m);
    R.check("...its source is named: the document, the enterer and the confirmer",
      /document #31/.test(m) && /entered by credit\.ops/.test(m) && /confirmed by credit\.officer/.test(m), m);
    R.check("ratioText: a missing share or a non-object is Not stated", panel.ratioText(null) === "Not stated"
      && panel.ratioText({ bank: 0.6 }) === "Not stated" && panel.ratioText(0.6) === "Not stated");
  }

  /* ================================================================== J. no raw JSON */
  R.section("J. no raw JSON");
  R.check("no markup carries a raw JSON object or [object Object]", !all.some(rawJson), all.find(rawJson)?.slice(0, 400));
} catch (e) {
  R.check(`suite ran to the end (${e?.name})`, false, e?.stack || String(e));
} finally {
  await vite.close();
}
process.exit(R.done(66) ? 0 : 1);
