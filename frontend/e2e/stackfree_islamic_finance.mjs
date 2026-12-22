#!/usr/bin/env node
/**
 * Theme T — the Sharia board card and the Islamic contract panel, STACK-FREE: a private Vite dev server on an
 * OS-assigned port (stackfree_common.mjs); the real modules are rendered with react-dom/server from fake verdicts and
 * fake price-of-record blocks. Nothing reaches a Helix service.
 *
 *   C. ShariaBoardView in every verdict state (NOT_CONVENED, IN_REVIEW, APPROVED, REJECTED, STALE, the mixed deal, a
 *      round the workflow voided): the status chip, the SoD / state reason printed under each blocked GateButton
 *      BEFORE any click (the convener does not vote, one opinion per scholar, a non-member does not vote, the RM of
 *      record does not vote, a closed / stale / voided round or the engine's completed round takes no vote, the board
 *      is convened only after the price is accepted, on a lifecycle carrying the stage, and never over a dissent; an
 *      unread price is stated, never read as "not accepted"; on a stage the workflow entered again only its last
 *      convener convenes; a stale review names the send-back), the opinions table. ShariaBoardCardBody (the card for a
 *      verdict already read): the HUMAN GATE badge, and nothing at all for a conventional deal (NOT_APPLICABLE).
 *   P. IslamicContractPanel: the DETERMINISTIC badge, the one rate under "Recommended profit rate" (never a second
 *      rate), the Murabaha schedule in BHD at 3 decimals, a Musharaka's ratio "Not stated" (never 0), nothing for a
 *      price with no islamic block.
 *   J. No raw JSON in any of the markup.
 *
 *   node e2e/stackfree_islamic_finance.mjs
 */
import { startVite, reporter } from "./stackfree_common.mjs";

const R = reporter("stack-free Islamic finance suite");
const vite = await startVite();

try {
  const { renderToStaticMarkup } = await import("react-dom/server");
  const React = (await import("react")).default;
  const { QueryClientProvider } = await import("@tanstack/react-query");
  const { queryClient } = await vite.server.ssrLoadModule("/src/query.ts");
  const { AppContext } = await vite.server.ssrLoadModule("/src/app-context.tsx");
  const card = await vite.server.ssrLoadModule("/src/pages/ShariaBoardCard.tsx");
  const panel = await vite.server.ssrLoadModule("/src/pages/IslamicContractPanel.tsx");
  const h = React.createElement;
  const ctxFor = (actor, roles) => ({ actor, roles, notify() {}, nav() {}, aiEnabled: {}, view: "x", focusSeq: 0, setDeal() {},
    setCounterparty() {}, setFilter() {}, consumeFocus() {}, refreshAi: async () => {}, recentDeals: [], registerDealBar: () => () => {},
    dealBarMounted: false });
  const render = (el, actor = "sharia.amina", roles = ["SHARIA_BOARD"]) =>
    renderToStaticMarkup(h(QueryClientProvider, { client: queryClient }, h(AppContext.Provider, { value: ctxFor(actor, roles) }, el)));
  const view = (verdict, actor, roles) => render(h(card.ShariaBoardView, { verdict, actor, roles, onConvene() {}, onOpinion() {} }), actor, roles);
  const rawJson = (m) => /\{\s*&quot;|\{"[a-zA-Z]+":|\[object Object\]/.test(m);
  const all = [];

  const base = { applicationReference: "APP-T1", stageKey: "SHARIA_REVIEW", contract: "MURABAHA", nature: "SALE",
    facilityTypes: ["MURABAHA"], currentPricingId: 41, currentAcceptedBy: "credit.officer" };
  const round = { ...base, roundNo: 1, quorum: 2, convenedBy: "sharia.convener", convenedAt: "2026-12-22T10:00:00Z",
    pricingId: 41, pricingAcceptedBy: "credit.officer", structureFingerprint: "abc" };
  const op = (voter, outcome, extra = {}) => ({ voter, outcome, rationale: `${voter} reasoned`, conditions: [], castAt: "2026-12-22T10:05:00Z", ...extra });

  /* ================================================================== C. the card */
  R.section("C. ShariaBoardView in every state");
  {
    const notAccepted = view({ ...base, status: "NOT_CONVENED", refusal: "SHARIA_APPROVAL_REQUIRED", reason: "The Sharia board has not been convened.",
      currentAcceptedBy: null }, "credit.ops", ["CREDIT_OPS"]);
    all.push(notAccepted);
    R.check("NOT_CONVENED: the chip reads Not convened, the reason is shown",
      /data-sharia-card="NOT_CONVENED"/.test(notAccepted) && /Not convened/.test(notAccepted) && /has not been convened/.test(notAccepted), notAccepted.slice(0, 600));
    R.check("...convene is blocked before the click until the price of record is accepted (the reason printed)",
      /price of record must be accepted by a named person/.test(notAccepted), notAccepted);
    R.check("...and a vote is blocked: the board has not been convened", /The board has not been convened/.test(notAccepted));
    const ready = view({ ...base, status: "NOT_CONVENED", refusal: "SHARIA_APPROVAL_REQUIRED" }, "credit.ops", ["CREDIT_OPS"]);
    all.push(ready);
    R.check("NOT_CONVENED with the price accepted: convene carries no blocking reason",
      !/price of record must be accepted/.test(ready) && /Convene the Sharia board/.test(ready), ready);

    const inReview = { ...round, status: "IN_REVIEW", approvals: 1, dissents: 0,
      opinions: [op("sharia.amina", "APPROVE", { conditions: ["Title passes to the bank before the sale"] })] };
    const asConvener = view(inReview, "sharia.convener", ["CREDIT_OPS", "SHARIA_BOARD"]);
    const asVoted = view(inReview, "sharia.amina", ["SHARIA_BOARD"]);
    const asRm = view(inReview, "rm.user", ["RM"]);
    const asScholar = view(inReview, "sharia.bilal", ["SHARIA_BOARD"]);
    all.push(asConvener, asVoted, asRm, asScholar);
    R.check("IN_REVIEW: the chip, the quorum (1 of 2), the convener and the pinned price are stated",
      /data-sharia-card="IN_REVIEW"/.test(asScholar) && /In review/.test(asScholar) && /1 of 2 approvals/.test(asScholar)
      && /sharia\.convener/.test(asScholar) && /#41/.test(asScholar), asScholar.slice(0, 900));
    R.check("...the convener's vote is blocked with the SoD reason (CONVENER ≠ VOTER)", /CONVENER ≠ VOTER/.test(asConvener), asConvener);
    R.check("...a scholar who already voted is blocked (one opinion per round)", /already gave an opinion/.test(asVoted), asVoted);
    R.check("...a person without SHARIA_BOARD is blocked (only a board member votes)", /do not hold SHARIA_BOARD/.test(asRm), asRm);
    R.check("...a scholar who has not voted sees no blocking reason on Approve / Reject",
      !/CONVENER ≠ VOTER|already gave an opinion|do not hold SHARIA_BOARD|round is closed/.test(asScholar));
    R.check("...the opinions table lists the vote with its rationale and condition",
      /sharia\.amina reasoned/.test(asScholar) && /Title passes to the bank/.test(asScholar), asScholar.slice(-1500));

    const rmView = view({ ...inReview, rmOfRecord: "sharia.rm" }, "sharia.rm", ["RM", "SHARIA_BOARD"]);
    all.push(rmView);
    R.check("...the RM of record is blocked before the click (SoD · RM ≠ SHARIA VOTER), even holding SHARIA_BOARD",
      /RM ≠ SHARIA VOTER/.test(rmView), rmView);
    const unc = view({ ...inReview, uncountedEngineVotes: [{ voter: "sharia.only", outcome: "APPROVE", castAt: null }] },
      "sharia.bilal", ["SHARIA_BOARD"]);
    all.push(unc);
    R.check("...a vote cast straight on the workflow gate is listed as not counted",
      /Votes not counted/.test(unc) && /sharia\.only \(approve\)/.test(unc) && /do not count towards the review/.test(unc), unc);

    const approved = view({ ...round, status: "APPROVED", approvals: 2, opinions: [op("sharia.amina", "APPROVE"), op("sharia.bilal", "APPROVE")] },
      "sharia.chaudhry", ["SHARIA_BOARD"]);
    const rejected = view({ ...round, status: "REJECTED", refusal: "SHARIA_REJECTED", reason: "A Sharia scholar dissented.",
      approvals: 1, dissents: 1, opinions: [op("sharia.amina", "APPROVE"), op("sharia.chaudhry", "REJECT")] }, "sharia.bilal", ["SHARIA_BOARD"]);
    const stale = view({ ...round, status: "STALE", refusal: "SHARIA_REVIEW_STALE", currentPricingId: 52,
      reason: "The price of record moved after the review.", approvals: 2, opinions: [op("sharia.amina", "APPROVE"), op("sharia.bilal", "APPROVE")] },
      "sharia.chaudhry", ["SHARIA_BOARD"]);
    all.push(approved, rejected, stale);
    R.check("APPROVED: the chip reads Approved by the board, 2 of 2, and the round takes no vote",
      /Approved by the board/.test(approved) && /2 of 2 approvals/.test(approved) && /The round is closed/.test(approved), approved);
    R.check("REJECTED: the chip, the dissent in the table, the round closed",
      /Rejected by the board/.test(rejected) && /Reject</.test(rejected) && /The round is closed/.test(rejected), rejected);
    R.check("STALE: the chip, both prices stated (#41 reviewed, #52 now), and no vote on a stale round",
      /Stale/.test(stale) && /#41/.test(stale) && /#52/.test(stale) && /review is stale/.test(stale), stale);
    R.check("...convening again is blocked while it stands, naming the send-back that voids it for the re-review",
      /review no longer covers the deal — a send-back of the workflow to or before the SHARIA_REVIEW stage voids this round/.test(stale)
      && !/one round per deal/.test(stale), stale);

    R.check("REJECTED: convening again is blocked because the dissent stands", /a dissent stands/.test(rejected), rejected);

    const voided = view({ ...base, status: "NOT_CONVENED", refusal: "SHARIA_APPROVAL_REQUIRED", roundVoided: true,
      reason: "Round 1 of the Sharia board was voided by the workflow: the SHARIA_REVIEW round it was convened on is no longer the stage's round.",
      voidedRound: { roundNo: 1, convenedBy: "sharia.convener", opinions: [op("sharia.amina", "APPROVE")] } }, "credit.ops", ["CREDIT_OPS"]);
    const voidedScholar = view({ ...base, status: "NOT_CONVENED", refusal: "SHARIA_APPROVAL_REQUIRED", roundVoided: true,
      voidedRound: { roundNo: 1, convenedBy: "sharia.convener", opinions: [] } }, "sharia.amina", ["SHARIA_BOARD"]);
    all.push(voided, voidedScholar);
    R.check("a round the workflow voided reads as voided (the chip and the server's reason), counts nothing",
      /round 1 voided/.test(voided) && /was voided by the workflow/.test(voided) && /Not convened/.test(voided)
      && !/sharia\.amina reasoned/.test(voided) && !/approvals/.test(voided), voided);
    R.check("...convening again carries no blocking reason (the way forward is the next round)",
      !/already been convened|price of record must be accepted|carries no SHARIA_REVIEW/.test(voided) && /Convene the Sharia board/.test(voided), voided);
    R.check("...and a vote is blocked before the click: the round was voided, the board is convened again first",
      /Round 1 was voided by the workflow — the board is convened again/.test(voidedScholar), voidedScholar);
    const reentered = { ...base, status: "NOT_CONVENED", refusal: "SHARIA_APPROVAL_REQUIRED", roundVoided: true,
      voidedRound: { roundNo: 1, convenedBy: "sharia.convener", liveStageStatus: "IN_PROGRESS", engineConvener: "sharia.convener",
        reconveneOnlyBy: "sharia.convener", opinions: [] } };
    const reOther = view(reentered, "credit.ops", ["CREDIT_OPS"]);
    const reSame = view(reentered, "sharia.convener", ["CREDIT_OPS", "SHARIA_BOARD"]);
    all.push(reOther, reSame);
    R.check("a round voided on a stage the workflow entered again: convene is blocked before the click for anyone but the workflow's last convener, named",
      /Only sharia\.convener may convene the next round on the re-entered SHARIA_REVIEW stage/.test(reOther)
      && /send-back to before the stage lets any holder of WORKFLOW_ADVANCE convene/.test(reOther), reOther);
    R.check("...and that convener sees no blocking reason on Convene",
      !/Only sharia\.convener may convene/.test(reSame) && /Convene the Sharia board/.test(reSame), reSame);
    const notInFlow = view({ ...base, status: "NOT_CONVENED", refusal: "SHARIA_APPROVAL_REQUIRED", stageInFlow: false }, "credit.ops", ["CREDIT_OPS"]);
    all.push(notInFlow);
    R.check("a lifecycle without the SHARIA_REVIEW stage: convene is blocked before the click with the reason",
      /carries no SHARIA_REVIEW stage/.test(notInFlow), notInFlow);
    const unread = view({ ...base, status: "NOT_CONVENED", refusal: "SHARIA_APPROVAL_REQUIRED", currentPricingId: null, currentAcceptedBy: null,
      currentPricing: "NOT_STATED", currentPricingReason: "risk-service unavailable: connection refused" }, "credit.ops", ["CREDIT_OPS"]);
    all.push(unread);
    R.check("an unread price of record is stated with its reason, never as \"not accepted\"",
      /risk-service unavailable: connection refused/.test(unread) && !/price of record must be accepted/.test(unread), unread);
    const engineDone = view({ ...inReview, engineStageStatus: "COMPLETE" }, "sharia.bilal", ["SHARIA_BOARD"]);
    all.push(engineDone);
    R.check("IN_REVIEW on an engine round that votes cast on the engine completed: a vote is blocked, the send-back named",
      /takes no further vote — a send-back voids it/.test(engineDone), engineDone);

    const body = (verdict, actor = "sharia.bilal", roles = ["SHARIA_BOARD"]) =>
      render(h(card.ShariaBoardCardBody, { reference: "APP-T1", verdict, onChanged() {} }), actor, roles);
    const bodyNa = body({ ...base, status: "NOT_APPLICABLE", reason: "The deal holds no Islamic facility." });
    const bodyIr = body(inReview);
    all.push(bodyIr);
    R.check("ShariaBoardCardBody renders nothing at all for a conventional deal (NOT_APPLICABLE)", bodyNa === "", bodyNa);
    R.check("...and for an Islamic deal the card with its HUMAN GATE badge around the verdict",
      /HUMAN GATE/.test(bodyIr) && /Sharia board review/.test(bodyIr) && /data-sharia-card="IN_REVIEW"/.test(bodyIr), bodyIr.slice(0, 900));

    const mixed = view({ ...base, status: "NOT_CONVENED", refusal: "ISLAMIC_DEAL_MIXED", facilityTypes: ["MURABAHA", "TERM_LOAN"],
      reason: "The deal mixes Islamic and conventional facilities (MURABAHA, TERM_LOAN)." }, "credit.ops", ["CREDIT_OPS"]);
    all.push(mixed);
    R.check("a mixed deal: convene is blocked with the server's reason", /mixes Islamic and conventional/.test(mixed), mixed);

    R.check("conveneBlock / voteBlock name no one when signed out", card.conveneBlock(round, "") === "Sign in as a named person first"
      && card.voteBlock(round, "", []) === "Sign in as a named person first");
    R.check("a conventional deal (NOT_APPLICABLE): the view states no vote is possible",
      card.voteBlock({ ...base, status: "NOT_APPLICABLE" }, "sharia.amina", ["SHARIA_BOARD"]) === "No Sharia review applies to this deal");
  }

  /* ================================================================== P. the panel */
  R.section("P. IslamicContractPanel");
  {
    const murabaha = { contract: "MURABAHA", nature: "SALE", rateLabel: "PROFIT_RATE", packCode: "cbb_pricing_illustrative", packVersion: 2,
      profitRate: 0.06781, deterministic: true, facilities: [{ reference: "FAC-1", facilityType: "MURABAHA", contract: "MURABAHA",
        method: "DEFERRED_SALE_ANNUITY", currency: "BHD", minorUnits: 3, status: "STATED",
        figures: { installment: 1036942.105, totalProfit: 443305.26, deferredSalePrice: 12443305.26 },
        workings: "installment = cost × r / (1 − (1 + r)^−n)" }] };
    const m = render(h(panel.IslamicContractPanel, { block: murabaha }));
    all.push(m);
    R.check("the DETERMINISTIC badge and the panel marker", /DETERMINISTIC/.test(m) && /data-islamic-panel/.test(m), m.slice(0, 600));
    R.check("the one rate, under \"Recommended profit rate\", is the rate of record (6.78%)",
      /Recommended profit rate/.test(m) && /6\.78%/.test(m) && (m.match(/%/g) || []).length === 1, m);
    R.check("the Murabaha schedule in BHD at 3 decimals (installment, total profit, deferred sale price)",
      /1,036,942\.105 BHD/.test(m) && /443,305\.260 BHD/.test(m) && /12,443,305\.260 BHD/.test(m) && /Deferred sale price/.test(m), m);
    R.check("the method and the pack of record are named", /Deferred sale, level installments/.test(m) && /cbb_pricing_illustrative v2/.test(m));

    const musharaka = { ...murabaha, contract: "MUSHARAKA", nature: "PARTNERSHIP", facilities: [{ reference: "FAC-2", facilityType: "MUSHARAKA",
      contract: "MUSHARAKA", method: "EXPECTED_PROFIT_RATE", currency: "BHD", status: "NOT_STATED", notStated: ["profitSharingRatio"],
      reason: "The profit-sharing ratio of a Musharaka is a term of the partnership agreement, so it is Not stated.",
      figures: { profitSharingRatio: null } }] };
    const u = render(h(panel.IslamicContractPanel, { block: musharaka }));
    all.push(u);
    R.check("a Musharaka's profit-sharing ratio reads Not stated with the reason, never 0",
      /Profit-sharing ratio/.test(u) && /Not stated/.test(u) && /term of the partnership agreement/.test(u) && !/>0(\.0+)?%?</.test(u), u);
    R.check("no islamic block renders nothing", render(h(panel.IslamicContractPanel, { block: null })) === "");
    R.check("statedAmount: null / non-numbers are Not stated, never 0",
      panel.statedAmount(null, "BHD", 3) === "Not stated" && panel.statedAmount("x", "BHD", 3) === "Not stated"
      && panel.statedAmount(1.5, "BHD", 3) === "1.500 BHD");
  }

  /* ================================================================== J. no raw JSON */
  R.section("J. no raw JSON");
  R.check("no markup carries a raw JSON object or [object Object]", !all.some(rawJson), all.find(rawJson)?.slice(0, 400));
} catch (e) {
  R.check(`suite ran to the end (${e?.name})`, false, e?.stack || String(e));
} finally {
  await vite.close();
}
process.exit(R.done(38) ? 0 : 1);
