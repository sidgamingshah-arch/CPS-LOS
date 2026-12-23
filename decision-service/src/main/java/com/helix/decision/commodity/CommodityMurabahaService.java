package com.helix.decision.commodity;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.facility.IslamicContract;
import com.helix.common.ingest.Ingestion;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.llm.LlmEgressPolicy;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.client.UpstreamClient.PricingDto;
import com.helix.decision.entity.CadCase;
import com.helix.decision.entity.CommodityTrade;
import com.helix.decision.entity.CommodityTradeStep;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.CadCaseRepository;
import com.helix.decision.repo.CommodityTradeRepository;
import com.helix.decision.repo.CommodityTradeStepRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import com.helix.decision.service.PersonGate;
import com.helix.decision.service.ShariaReviewService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;

/**
 * Theme T2: the commodity-broker adapter for a Murabaha. In a Murabaha the bank BUYS a commodity and SELLS it to the
 * customer at cost plus a disclosed profit, payable on deferred terms. The Sharia rule this enforces: the bank sells only
 * what it owns, so the sale to the customer can never precede the broker's confirmation that ownership passed to the
 * bank, and the money (limit release, disbursement: {@link ShariaMoneyGate}) waits for the sale.
 *
 * <h2>The sequence</h2>
 * <ol>
 *   <li><b>Purchase</b> ({@code COMMODITY_MURABAHA_TRADE}, a person, never the RM of record): only a MURABAHA facility
 *       (strict classification), under an APPROVE / CONDITIONAL_APPROVE decision of record, an APPROVED Sharia verdict
 *       and a COMPLETED CAD checklist, one open trade per facility. The amount is the facility amount of record. The
 *       order is recorded (PURCHASE_ORDERED) and committed, THEN sent to the broker outside any transaction, then the
 *       answer is stored in the DMS (E1; a quarantined answer is not read: SEND_FAILED) and recorded (ORDER_ACCEPTED /
 *       ORDER_REJECTED; SEND_FAILED when it could not be sent — re-send). An answer arriving after the trade moved (a
 *       cancel) is recorded as ORDER_ANSWER_NOT_APPLIED, never applied, and the caller is never told to re-send it.
 *       A re-send re-runs the Murabaha classification, the decision of record, the Sharia approval and the completed
 *       CAD checklist; it is refused, audited, and sends nothing when one no longer holds. A facility with a PROPOSED
 *       amendment is not bought on, and the purchase is refused when the amount of record moved since it was read
 *       (an amendment approval or reject takes the purchase's lock first). A re-send does not repeat those two: no
 *       amendment of the facility can be APPROVED while its trade is live (refused under this lock), so the amount
 *       the order names cannot move.</li>
 *   <li><b>Confirmations</b> (TRADE): the broker's answer is stored in the DMS first (E1 scans it; a quarantined answer
 *       lands nothing), then each confirmation lands once through the canonical connector + {@link IngestionGuard}
 *       ({@link SourceSystem#COMMODITY_BROKER}); an identical re-delivery is a replay, a differing one — or one whose
 *       commodity, price or currency is not the order's, or an ownership naming an owner other than the order's
 *       buyerId or a quantity other than the confirmed purchase's — is CONFIRMATION_DIFFERS, applies nothing and
 *       freezes the trade.</li>
 *   <li><b>Sale</b> ({@code COMMODITY_MURABAHA_SELL}, never the purchase's initiator or the RM of record): only after
 *       OWNERSHIP_TRANSFERRED (stated by the broker at or before now), never on a frozen trade, under an APPROVED
 *       verdict, at the accepted price of record's {@code deferredSalePrice} for this facility whose cost is the
 *       confirmed purchase price, on a served DMS acceptance of this application stored AFTER ownership was recorded.
 *       The time of record is the server's.</li>
 *   <li><b>Cancel</b> (TRADE, a reason): before ownership only.</li>
 * </ol>
 *
 * <h2>Two keys before a byte leaves</h2>
 * The broker is called only when its {@code COMMODITY_BROKER} record is approved, in scope (jurisdiction, commodity,
 * currency) and its exact host is on the {@code BROKER} egress channel. Each refusal is a 409 naming it and an audit
 * event; the registry is read strictly (502). Nothing here moves a figure of record.
 */
@Service
public class CommodityMurabahaService {

    private static final Logger log = LoggerFactory.getLogger(CommodityMurabahaService.class);

    /** Every act's lock: {@code <ref>|<facilityRef>} for a purchase, {@code trade:<id>} after it. */
    public static final String LOCK = KeyedLock.register("commodity-trade");

    static final String SUBJECT = "CommodityTrade";

    // trade states
    static final String ORDERED = "ORDERED";
    static final String SEND_FAILED = "SEND_FAILED";
    static final String ACCEPTED = "ACCEPTED";
    static final String REJECTED = "REJECTED";
    static final String PURCHASED = "PURCHASED";
    static final String OWNED = "OWNED";
    static final String FROZEN = "FROZEN";
    static final String SOLD = "SOLD";
    static final String CANCELLED = "CANCELLED";
    /** A trade in one of these states no longer holds the facility: a new purchase may be ordered. */
    public static final Set<String> CLOSED = Set.of(REJECTED, CANCELLED);

    // steps
    public static final String PURCHASE_ORDERED = "PURCHASE_ORDERED";
    public static final String ORDER_ACCEPTED = "ORDER_ACCEPTED";
    public static final String ORDER_REJECTED = "ORDER_REJECTED";
    public static final String STEP_SEND_FAILED = "SEND_FAILED";
    public static final String PURCHASE_CONFIRMED = "PURCHASE_CONFIRMED";
    public static final String OWNERSHIP_TRANSFERRED = "OWNERSHIP_TRANSFERRED";
    public static final String CONFIRMATION_DIFFERS = "CONFIRMATION_DIFFERS";
    /** Review e-governance-2: a broker's answer that arrived after the trade moved, recorded and never applied. */
    public static final String ORDER_ANSWER_NOT_APPLIED = "ORDER_ANSWER_NOT_APPLIED";
    public static final String SOLD_TO_CUSTOMER = "SOLD_TO_CUSTOMER";
    public static final String STEP_CANCELLED = "CANCELLED";

    private final UpstreamClient upstream;
    private final ShariaReviewService sharia;
    private final CommodityBrokerRegistry registry;
    private final CommodityBrokerHttp http;
    private final CommodityConfirmationConnector connector;
    private final CommodityTradeRepository trades;
    private final CommodityTradeStepRepository steps;
    private final CreditDecisionRepository decisions;
    private final CadCaseRepository cadCases;
    private final IngestionGuard guard;
    private final DocumentStoreService dms;
    private final LlmEgressPolicy egress;
    private final ActorDirectory roles;
    private final PersonGate persons;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;
    private final ObjectMapper json;

    /** Review e-correctness-2: a facility with a PROPOSED amendment is not bought on. */
    @org.springframework.beans.factory.annotation.Autowired
    private com.helix.decision.repo.FacilityAmendmentRepository amendments;

    /** TEST-ONLY, absent unless {@code helix.commodity.purchase-test-pause-enabled=true}: see {@link CommodityPurchaseTestPause}. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private CommodityPurchaseTestPause testPause;

    public CommodityMurabahaService(UpstreamClient upstream, ShariaReviewService sharia,
                                    CommodityBrokerRegistry registry, CommodityBrokerHttp http,
                                    CommodityConfirmationConnector connector, CommodityTradeRepository trades,
                                    CommodityTradeStepRepository steps, CreditDecisionRepository decisions,
                                    CadCaseRepository cadCases, IngestionGuard guard, DocumentStoreService dms,
                                    LlmEgressPolicy egress, ActorDirectory roles, PersonGate persons,
                                    AuditService audit, KeyedLock keyedLock, TransactionTemplate tx,
                                    ObjectMapper json) {
        this.upstream = upstream;
        this.sharia = sharia;
        this.registry = registry;
        this.http = http;
        this.connector = connector;
        this.trades = trades;
        this.steps = steps;
        this.decisions = decisions;
        this.cadCases = cadCases;
        this.guard = guard;
        this.dms = dms;
        this.egress = egress;
        this.roles = roles;
        this.persons = persons;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = tx;
        this.json = json;
    }

    // ================================================================ purchase

    public Map<String, Object> purchase(String reference, String facilityRef, String brokerCode, String commodity,
                                        String note, String actor) {
        String who = person(actor, ProtectedAction.COMMODITY_MURABAHA_TRADE, "ordering a Murabaha's commodity purchase");
        notRmOfRecord(reference, who, "order the commodity purchase");
        DealEnvelopeDto env = upstream.envelope(reference);
        FacilityViewDto f = facility(env, reference, facilityRef);
        requireMurabaha(reference, f);
        requireSanction(reference);
        requireShariaApproved(reference, "ordering the commodity purchase");
        requireCadCompleted(reference);
        CommodityTrade open = openTrade(reference, f.reference());
        if (open != null) throw tradeOpen(reference, f.reference(), open);
        if (commodity == null || commodity.isBlank()) {
            throw ApiException.badRequest("commodity is required: the commodity the bank buys from the broker");
        }
        String comm = commodity.strip().toUpperCase(Locale.ROOT);
        CommodityBrokerRegistry.Broker broker = callableBroker(reference, brokerCode, env.jurisdiction(), comm,
                f.currency(), who);
        BigDecimal amount = BigDecimal.valueOf(f.amount());
        // TEST-ONLY: absent unless helix.commodity.purchase-test-pause-enabled is true (no bean otherwise).
        if (testPause != null) testPause.holdIfArmed(reference);

        CommodityTrade trade = tx.execute(s -> {
            keyedLock.lock(LOCK, reference + "|" + f.reference());
            CommodityTrade again = openTrade(reference, f.reference());
            if (again != null) throw tradeOpen(reference, f.reference(), again);
            // Review e-correctness-2: an amendment approval of this facility takes this lock first too. Under it, a
            // pending amendment is decided before the commodity is bought, and the amount of record is read again: an
            // approval that committed since the read above moved it, and the order is refused rather than placed on it.
            List<com.helix.decision.entity.FacilityAmendment> pending = amendments
                    .findByApplicationReferenceAndFacilityRefAndStatus(reference, f.reference(), "PROPOSED");
            if (!pending.isEmpty()) {
                throw ApiException.conflict("MURABAHA_AMENDMENT_PENDING: " + f.reference() + " of " + reference
                        + " has amendment #" + pending.get(0).getId() + " PROPOSED. The commodity is bought at the "
                        + "facility amount of record, so the amendment is approved or rejected first; nothing was "
                        + "ordered and nothing was sent");
            }
            FacilityViewDto now = facility(upstream.envelope(reference), reference, f.reference());
            String ccyNow = now.currency() == null ? "" : now.currency().toUpperCase(Locale.ROOT);
            String ccyRead = f.currency() == null ? "" : f.currency().toUpperCase(Locale.ROOT);
            if (BigDecimal.valueOf(now.amount()).compareTo(amount) != 0 || !ccyNow.equals(ccyRead)) {
                throw ApiException.conflict("MURABAHA_AMOUNT_MOVED: the amount of record of " + f.reference() + " on "
                        + reference + " moved while the purchase was being ordered (" + plain(amount) + " " + ccyRead
                        + " -> " + plain(BigDecimal.valueOf(now.amount())) + " " + ccyNow + "). Order the purchase "
                        + "again on the facility as it stands; nothing was ordered and nothing was sent");
            }
            int n = trades.findFirstByApplicationReferenceAndFacilityRefOrderByTradeNoDesc(reference, f.reference())
                    .map(CommodityTrade::getTradeNo).orElse(0) + 1;
            CommodityTrade t = new CommodityTrade();
            t.setApplicationReference(reference);
            t.setFacilityRef(f.reference());
            t.setTradeNo(n);
            t.setBrokerCode(broker.code());
            t.setClientOrderId("COMMODITY/" + broker.code() + "/" + reference + "/" + f.reference() + "/" + n);
            t.setCommodity(comm);
            t.setAmount(amount);
            t.setCurrency(f.currency() == null ? "" : f.currency().toUpperCase(Locale.ROOT));
            t.setOrderedBuyerId(broker.buyerId());
            t.setStatus(ORDERED);
            t.setCreatedBy(who);
            t.setNote(cut(note, 1000));
            CommodityTrade saved = trades.saveAndFlush(t);
            CommodityTradeStep st = step(saved, PURCHASE_ORDERED, who, "HUMAN", true);
            st.setCommodity(comm);
            st.setPrice(amount);
            st.setCurrency(saved.getCurrency());
            st.setNote(cut(note, 1000));
            st.setDetail("Ordered " + comm + " for " + plain(amount) + " " + saved.getCurrency() + " from broker "
                    + broker.code() + " (client order " + saved.getClientOrderId() + ")");
            steps.save(st);
            audit.human(who, "COMMODITY_PURCHASE_ORDERED", SUBJECT, String.valueOf(saved.getId()), st.getDetail(),
                    detail(saved, "broker", broker.code()));
            return saved;
        });
        return send(trade, broker, who);
    }

    /** Re-send an order that was not answered (ORDERED / SEND_FAILED), with the same clientOrderId. */
    public Map<String, Object> resend(Long tradeId, String actor) {
        String who = person(actor, ProtectedAction.COMMODITY_MURABAHA_TRADE, "re-sending a commodity order");
        CommodityTrade t = trade(tradeId);
        notRmOfRecord(t.getApplicationReference(), who, "re-send the commodity order");
        if (!ORDERED.equals(t.getStatus()) && !SEND_FAILED.equals(t.getStatus())) {
            throw ApiException.conflict("COMMODITY_ORDER_NOT_RESENDABLE: trade #" + t.getId() + " is " + t.getStatus()
                    + "; only an order the broker has not answered is re-sent");
        }
        DealEnvelopeDto env = upstream.envelope(t.getApplicationReference());
        // Review e-governance-1: nothing was bought yet, so the re-send IS the purchase. It re-runs the Murabaha
        // classification, the decision of record, the Sharia approval and the completed CAD checklist against the deal
        // as it stands now; a refusal is audited, and nothing is sent (review e-r2-5). The amendment checks are not
        // repeated: while the trade is live no amendment of the facility can be approved (refused under the
        // commodity-trade key), so the amount the order names cannot move.
        String reference = t.getApplicationReference();
        try {
            requireMurabaha(reference, facility(env, reference, t.getFacilityRef()));
            requireSanction(reference);
            requireShariaApproved(reference, "re-sending the commodity purchase");
            requireCadCompleted(reference);
        } catch (ApiException e) {
            if (!e.getStatus().is4xxClientError()) throw e;
            String m = e.getMessage() + ". Trade #" + t.getId() + " was not re-sent and nothing was sent to the broker; "
                    + "cancel it (POST /decision/api/commodity-murabaha/trades/" + t.getId() + "/cancel) if the "
                    + "purchase is no longer wanted";
            refusal(reference, "COMMODITY_RESEND_REFUSED", m, who, t.getBrokerCode());
            throw new ApiException(e.getStatus(), m);
        }
        CommodityBrokerRegistry.Broker broker = callableBroker(t.getApplicationReference(), t.getBrokerCode(),
                env.jurisdiction(), t.getCommodity(), t.getCurrency(), who);
        return send(t, broker, who);
    }

    /**
     * Review e-r2-2: the buyerId the order named, recorded with it, so a re-send is the same order and the ownership is
     * the bank's under the buyer it was ordered for, whatever the broker record says since; a trade ordered before the
     * buyer was recorded reads the record as it stands.
     */
    private static String orderBuyer(CommodityTrade t, CommodityBrokerRegistry.Broker broker) {
        return t.getOrderedBuyerId() != null ? t.getOrderedBuyerId() : broker.buyerId();
    }

    /**
     * Review e-r2-4: the status a trade had moved to while its order was in flight, and the ORDER_ANSWER_NOT_APPLIED
     * detail recorded beside it (null when nothing was recorded: the answer was a duplicate, or there was none).
     */
    private record Moved(String status, String notApplied) { }

    /** Send the order outside any transaction, then record the broker's answer. */
    private Map<String, Object> send(CommodityTrade t, CommodityBrokerRegistry.Broker broker, String who) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("contract", CommodityBrokerRegistry.CONTRACT);
        body.put("clientOrderId", t.getClientOrderId());
        body.put("commodity", t.getCommodity());
        body.put("amount", t.getAmount().stripTrailingZeros().toPlainString());
        body.put("currency", t.getCurrency());
        body.put("buyerId", orderBuyer(t, broker));
        CommodityBrokerHttp.Answer answer = null;
        String failure = null;
        Map<String, Object> parsed = null;
        try {
            answer = http.post(trimSlash(broker.baseUrl()) + "/orders", json.writeValueAsBytes(body),
                    UUID.randomUUID().toString());
            if (answer.overCap()) {
                failure = "the broker's answer is longer than " + CommodityBrokerHttp.MAX_BODY_BYTES + " bytes";
            } else if (answer.status() < 200 || answer.status() >= 300) {
                failure = "the broker answered HTTP " + answer.status()
                        + (answer.status() >= 300 && answer.status() < 400 ? " (a redirect is never followed)" : "");
            } else if (answer.body().length == 0) {
                failure = "the broker answered an empty body";
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            failure = "interrupted while waiting for the broker";
        } catch (Exception e) {
            failure = "the broker could not be reached or answered no readable JSON: " + UpstreamErrors.reason(e);
        }
        // E1 (review e-governance-3): the order answer's exact bytes are evidence, stored (and scanned) BEFORE anything
        // of them is read, as the confirmations are. A quarantined answer is not read: nothing of it lands.
        StoredDocument ev = null;
        String quarantined = null;
        if (failure == null) {
            try {
                ev = dms.store(SUBJECT, String.valueOf(t.getId()),
                        "commodity-order-answer-" + t.getId() + "-" + Instant.now().toEpochMilli() + ".json",
                        "application/json", answer.body(), who);
                quarantined = dms.notServedBecause(ev.getId());
            } catch (Exception e) {
                failure = "the broker's answer could not be stored as evidence: " + UpstreamErrors.reason(e);
            }
        }
        if (failure == null && quarantined == null) {
            try {
                parsed = json.readValue(answer.body(), new TypeReference<Map<String, Object>>() { });
            } catch (Exception e) {
                failure = "the broker answered a body that is not readable JSON (kept as document " + ev.getId() + ")";
            }
        }
        String status = parsed == null ? null : str(parsed.get("status"));
        String ref = parsed == null ? null : str(parsed.get("brokerOrderRef"));
        if (failure == null && quarantined == null && !"ACCEPTED".equals(status) && !"REJECTED".equals(status)) {
            failure = "the broker's answer states no status ACCEPTED or REJECTED";
        }
        if (failure == null && quarantined == null && "ACCEPTED".equals(status)
                && (ref == null || ref.isBlank() || ref.length() > 120)) {
            failure = "the broker accepted the order without a usable brokerOrderRef";
        }
        final String why = failure;
        final Map<String, Object> ans = parsed;
        final StoredDocument evidence = ev;
        final String quarantine = quarantined == null ? null
                : "COMMODITY_EVIDENCE_QUARANTINED: broker " + t.getBrokerCode() + "'s answer to the order of trade #"
                        + t.getId() + " was stored as evidence (document " + ev.getId() + ") and quarantined by the "
                        + "document integrity check (" + quarantined + "); nothing of it was read and nothing lands";
        Moved moved = tx.execute(s -> {
            keyedLock.lock(LOCK, "trade:" + t.getId());
            CommodityTrade live = trades.findById(t.getId()).orElseThrow();
            if (!ORDERED.equals(live.getStatus()) && !SEND_FAILED.equals(live.getStatus())) {
                // Review e-governance-2: the trade moved while the order was in flight (a cancel, another re-send).
                // Only a true duplicate — the answer already recorded — is a no-op; any other answer is recorded beside
                // the trade, append-only, and its status is left as it is.
                boolean duplicate = ans != null && quarantine == null && why == null
                        && (("ACCEPTED".equals(status) && Objects.equals(ref, live.getBrokerOrderRef())
                                && !CANCELLED.equals(live.getStatus()))
                            || ("REJECTED".equals(status) && REJECTED.equals(live.getStatus())));
                // No answer at all (unreachable, a timeout, a non-2xx) states no outcome of the order: nothing to record.
                if (duplicate || (why != null && evidence == null)) return new Moved(live.getStatus(), null);
                CommodityTradeStep st = step(live, ORDER_ANSWER_NOT_APPLIED, "broker:" + live.getBrokerCode(),
                        "EXTERNAL", false);
                st.setDetail(cut("Recorded, not applied: broker " + live.getBrokerCode() + " answered the order of "
                        + "trade #" + live.getId() + " after it became " + live.getStatus() + " — "
                        + (quarantine != null ? "an answer quarantined by the document integrity check"
                                : why != null ? "an answer Helix could not use (" + why + ")"
                                : status + (ref == null ? "" : " as " + ref)
                                        + (str(ans.get("reason")) == null ? "" : " (" + str(ans.get("reason")) + ")"))
                        + ". The trade stays " + live.getStatus() + "; treasury takes it up with the broker "
                        + "(clientOrderId " + live.getClientOrderId() + ").", 4000));
                st.setNote("sent by " + who);
                if (evidence != null) {
                    st.setEvidenceDocumentId(evidence.getId());
                    st.setEvidenceSha256(evidence.getSha256());
                }
                steps.save(st);
                audit.external("broker:" + live.getBrokerCode(), "COMMODITY_ORDER_ANSWER_NOT_APPLIED", SUBJECT,
                        String.valueOf(live.getId()), cut(st.getDetail(), 1000), detail(live, "answerStatus", status,
                                "answerBrokerOrderRef", ref, "evidenceDocumentId", evidence == null ? null : evidence.getId()));
                return new Moved(live.getStatus(), st.getDetail());
            }
            if (quarantine != null) {
                CommodityTradeStep st = step(live, STEP_SEND_FAILED, who, "HUMAN", false);
                st.setDetail(cut(quarantine + ". Whether the broker accepted the order is not read from it; re-send it "
                        + "(the same clientOrderId, so the broker treats it as the same order) or cancel the trade.", 4000));
                st.setEvidenceDocumentId(evidence.getId());
                st.setEvidenceSha256(evidence.getSha256());
                steps.save(st);
                live.setStatus(SEND_FAILED);
                trades.save(live);
                audit.engine("COMMODITY_EVIDENCE_QUARANTINED", SUBJECT, String.valueOf(live.getId()), cut(quarantine, 1000),
                        detail(live, "evidenceDocumentId", evidence.getId()));
                return null;
            }
            if (why != null) {
                CommodityTradeStep st = step(live, STEP_SEND_FAILED, who, "HUMAN", false);
                st.setDetail(cut("The order was not answered: " + why + ". Nothing was bought; re-send it (the same "
                        + "clientOrderId, so the broker treats it as the same order).", 4000));
                if (evidence != null) {
                    st.setEvidenceDocumentId(evidence.getId());
                    st.setEvidenceSha256(evidence.getSha256());
                }
                steps.save(st);
                live.setStatus(SEND_FAILED);
                trades.save(live);
                audit.human(who, "COMMODITY_ORDER_SEND_FAILED", SUBJECT, String.valueOf(live.getId()), st.getDetail(),
                        detail(live));
                return null;
            }
            if ("ACCEPTED".equals(str(ans.get("status")))) {
                CommodityTradeStep st = step(live, ORDER_ACCEPTED, "broker:" + live.getBrokerCode(), "EXTERNAL", true);
                st.setDetail("Broker " + live.getBrokerCode() + " accepted the order as " + str(ans.get("brokerOrderRef")));
                st.setNote("sent by " + who);
                st.setEvidenceDocumentId(evidence.getId());
                st.setEvidenceSha256(evidence.getSha256());
                steps.save(st);
                live.setBrokerOrderRef(str(ans.get("brokerOrderRef")));
                live.setStatus(ACCEPTED);
                trades.save(live);
                audit.external("broker:" + live.getBrokerCode(), "COMMODITY_ORDER_ACCEPTED", SUBJECT,
                        String.valueOf(live.getId()), st.getDetail(), detail(live, "brokerOrderRef", live.getBrokerOrderRef(),
                                "evidenceDocumentId", evidence.getId()));
            } else {
                CommodityTradeStep st = step(live, ORDER_REJECTED, "broker:" + live.getBrokerCode(), "EXTERNAL", true);
                st.setDetail(cut("Broker " + live.getBrokerCode() + " rejected the order"
                        + (str(ans.get("reason")) == null ? "" : ": " + str(ans.get("reason"))), 4000));
                st.setNote("sent by " + who);
                st.setEvidenceDocumentId(evidence.getId());
                st.setEvidenceSha256(evidence.getSha256());
                steps.save(st);
                live.setStatus(REJECTED);
                trades.save(live);
                audit.external("broker:" + live.getBrokerCode(), "COMMODITY_ORDER_REJECTED", SUBJECT,
                        String.valueOf(live.getId()), st.getDetail(), detail(live, "evidenceDocumentId", evidence.getId()));
            }
            return null;
        });
        // Review e-r2-4: a trade that moved while its order was in flight (a cancel) is never offered a re-send, which
        // it no longer takes. An answer recorded beside it is named as such with the status the trade keeps; no answer
        // at all is still the broker's outage. A usable answer recorded so is the trade view, as before.
        if (moved != null && (quarantine != null || why != null)) {
            if (moved.notApplied() != null) {
                throw ApiException.conflict("COMMODITY_ORDER_ANSWER_NOT_APPLIED: " + moved.notApplied()
                        + (evidence == null ? "" : " The answer is kept as document " + evidence.getId() + "."));
            }
            throw new ApiException(HttpStatus.BAD_GATEWAY, "COMMODITY_BROKER_UNAVAILABLE: the order of trade #"
                    + t.getId() + " was sent, but " + why + ". The trade became " + moved.status() + " while the "
                    + "order was in flight, so nothing of this send was recorded and the trade is not re-sent");
        }
        if (quarantine != null) throw ApiException.conflict(quarantine);
        if (why != null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "COMMODITY_BROKER_UNAVAILABLE: trade #" + t.getId()
                    + " was recorded as ordered, but " + why + ". Nothing was bought; re-send it with "
                    + "POST /decision/api/commodity-murabaha/trades/" + t.getId() + "/resend");
        }
        return tradeView(trades.findById(t.getId()).orElseThrow());
    }

    // ================================================================ confirmations

    public Map<String, Object> fetchConfirmations(Long tradeId, String actor) {
        String who = person(actor, ProtectedAction.COMMODITY_MURABAHA_TRADE, "fetching a commodity trade's confirmations");
        CommodityTrade t = trade(tradeId);
        notRmOfRecord(t.getApplicationReference(), who, "fetch the commodity trade's confirmations");
        if (t.getBrokerOrderRef() == null || CLOSED.contains(t.getStatus())
                || ORDERED.equals(t.getStatus()) || SEND_FAILED.equals(t.getStatus())) {
            throw ApiException.conflict("COMMODITY_ORDER_NOT_ACCEPTED: trade #" + t.getId() + " is " + t.getStatus()
                    + "; confirmations are fetched only for an order the broker accepted");
        }
        DealEnvelopeDto env = upstream.envelope(t.getApplicationReference());
        CommodityBrokerRegistry.Broker broker = callableBroker(t.getApplicationReference(), t.getBrokerCode(),
                env.jurisdiction(), t.getCommodity(), t.getCurrency(), who);
        CommodityBrokerHttp.Answer answer;
        try {
            answer = http.get(trimSlash(broker.baseUrl()) + "/orders/"
                    + java.net.URLEncoder.encode(t.getBrokerOrderRef(), StandardCharsets.UTF_8), UUID.randomUUID().toString());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw unavailable(t, who, "interrupted while waiting for the broker");
        } catch (Exception e) {
            throw unavailable(t, who, "the broker could not be reached: " + UpstreamErrors.reason(e));
        }
        if (answer.overCap()) {
            throw unavailable(t, who, "the broker's answer is longer than " + CommodityBrokerHttp.MAX_BODY_BYTES + " bytes");
        }
        if (answer.status() < 200 || answer.status() >= 300) {
            throw unavailable(t, who, "the broker answered HTTP " + answer.status()
                    + (answer.status() >= 300 && answer.status() < 400 ? " (a redirect is never followed)" : ""));
        }
        if (answer.body().length == 0) throw unavailable(t, who, "the broker answered an empty body");
        // E1: the answer's exact bytes are evidence, stored (and scanned) BEFORE anything of them is read.
        StoredDocument ev = dms.store(SUBJECT, String.valueOf(t.getId()),
                "commodity-confirmations-" + t.getId() + "-" + Instant.now().toEpochMilli() + ".json",
                "application/json", answer.body(), who);
        String quarantined = dms.notServedBecause(ev.getId());
        if (quarantined != null) {
            String msg = "COMMODITY_EVIDENCE_QUARANTINED: broker " + t.getBrokerCode() + "'s answer for trade #"
                    + t.getId() + " was stored as evidence (document " + ev.getId() + ") and quarantined by the document "
                    + "integrity check (" + quarantined + "); nothing of it was read and nothing lands";
            audit.engine("COMMODITY_EVIDENCE_QUARANTINED", SUBJECT, String.valueOf(t.getId()), cut(msg, 1000),
                    detail(t, "evidenceDocumentId", ev.getId()));
            throw ApiException.conflict(msg);
        }
        Map<String, Object> raw;
        try {
            raw = json.readValue(answer.body(), new TypeReference<Map<String, Object>>() { });
        } catch (Exception e) {
            throw unavailable(t, who, "the broker answered a body that is not readable JSON (kept as document "
                    + ev.getId() + ")");
        }
        if (!Objects.equals(t.getBrokerOrderRef(), str(raw.get("brokerOrderRef")))
                || !Objects.equals(t.getClientOrderId(), str(raw.get("clientOrderId")))) {
            throw unavailable(t, who, "the broker answered for another order (brokerOrderRef "
                    + str(raw.get("brokerOrderRef")) + ", clientOrderId " + str(raw.get("clientOrderId"))
                    + "; kept as document " + ev.getId() + ")");
        }
        List<Map<String, Object>> confs = new ArrayList<>();
        if (raw.get("confirmations") instanceof List<?> l) {
            for (Object o : l) if (o instanceof Map<?, ?> m) confs.add(copy(m));
        }
        // A purchase is confirmed before ownership can pass: land them in that order whatever order they were listed.
        confs.sort(Comparator.comparingInt(m -> PURCHASE_CONFIRMED.equals(str(m.get("type"))) ? 0 : 1));
        List<Map<String, Object>> results = tx.execute(s -> land(t.getId(), confs, ev, who, orderBuyer(t, broker)));
        Map<String, Object> out = tradeView(trades.findById(t.getId()).orElseThrow());
        out.put("landed", results);
        out.put("evidenceDocumentId", ev.getId());
        return out;
    }

    private List<Map<String, Object>> land(Long tradeId, List<Map<String, Object>> confs, StoredDocument ev, String who,
                                           String buyerId) {
        keyedLock.lock(LOCK, "trade:" + tradeId);
        CommodityTrade t = trades.findById(tradeId).orElseThrow();
        List<Map<String, Object>> results = new ArrayList<>();
        String brokerActor = "broker:" + t.getBrokerCode();
        for (Map<String, Object> m : confs) {
            String type = str(m.get("type"));
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("type", type);
            results.add(r);
            if (!PURCHASE_CONFIRMED.equals(type) && !OWNERSHIP_TRANSFERRED.equals(type)) {
                r.put("outcome", "IGNORED");
                r.put("reason", "Not a confirmation type of the contract (PURCHASE_CONFIRMED, OWNERSHIP_TRANSFERRED).");
                continue;
            }
            String key = "COMMODITY/" + t.getBrokerCode() + "/" + t.getBrokerOrderRef() + "/" + type;
            List<String> warnings = connector.validate(m);
            if (!warnings.isEmpty()) {
                r.put("outcome", "NOT_LANDED");
                r.put("reason", "The confirmation is incomplete: " + String.join("; ", warnings) + ".");
                continue;
            }
            Ingestion.Provenance prov = Ingestion.Provenance.of(SourceSystem.COMMODITY_BROKER, t.getBrokerCode(), key,
                    CommodityBrokerRegistry.CONTRACT);
            CommodityConfirmationConnector.Confirmation c = connector.map(m, prov);
            String fp = c.fingerprint();
            var prior = guard.priorIngestion(SourceSystem.COMMODITY_BROKER, key);
            if (prior.isPresent()) {
                CommodityTradeStep landed = steps.findById(Long.valueOf(prior.get().getCanonicalRef())).orElse(null);
                String landedFp = landed == null ? null
                        : CommodityConfirmationConnector.fingerprintOf(landed);
                if (Objects.equals(landedFp, fp)) {
                    r.put("outcome", "REPLAY");
                    r.put("reason", "Already landed as step #" + prior.get().getCanonicalRef() + "; an identical "
                            + "re-delivery changes nothing.");
                    continue;
                }
                differs(t, type, c, fp, ev, brokerActor, who, "a re-delivery of " + type + " differs from the one "
                        + "landed as step #" + prior.get().getCanonicalRef() + " (" + differences(landed, c) + ")", r);
                continue;
            }
            if (FROZEN.equals(t.getStatus())) {
                r.put("outcome", "NOT_LANDED");
                r.put("reason", "The trade is frozen by a differing confirmation; nothing more is applied to it.");
                continue;
            }
            if (SOLD.equals(t.getStatus()) || CLOSED.contains(t.getStatus())) {
                r.put("outcome", "NOT_LANDED");
                r.put("reason", "The trade is " + t.getStatus() + "; a new confirmation is not applied to it.");
                continue;
            }
            List<String> mismatch = new ArrayList<>();
            if (!t.getCommodity().equalsIgnoreCase(c.commodity())) {
                mismatch.add("commodity " + c.commodity() + " is not the order's " + t.getCommodity());
            }
            if (c.price().compareTo(t.getAmount()) != 0) {
                mismatch.add("price " + plain(c.price()) + " is not the order's amount " + plain(t.getAmount()));
            }
            if (!t.getCurrency().equalsIgnoreCase(c.currency())) {
                mismatch.add("currency " + c.currency() + " is not the order's " + t.getCurrency());
            }
            if (OWNERSHIP_TRANSFERRED.equals(type)) {
                // Review e-correctness-3: ownership passes to the bank — the order's buyerId — of the whole quantity
                // whose purchase was confirmed; another owner or a part of it is not the bank's ownership.
                String owner = c.owner() == null ? null : c.owner().trim();
                if (buyerId == null || buyerId.isBlank() || !buyerId.trim().equals(owner)) {
                    mismatch.add("owner " + c.owner() + " is not the bank's buyer " + buyerId + " named in the order");
                }
                CommodityTradeStep bought = steps.findFirstByTradeIdAndStepOrderByIdDesc(t.getId(), PURCHASE_CONFIRMED)
                        .orElse(null);
                if (bought != null && (!eq(bought.getQuantity(), c.quantity())
                        || !Objects.equals(bought.getUnit(), c.unit()))) {
                    mismatch.add("quantity " + plain(c.quantity()) + " " + c.unit() + " is not the confirmed purchase's "
                            + plain(bought.getQuantity()) + " " + bought.getUnit());
                }
            }
            if (!mismatch.isEmpty()) {
                differs(t, type, c, fp, ev, brokerActor, who, "the " + type + " confirmation is not the order's: "
                        + String.join("; ", mismatch), r);
                continue;
            }
            if (OWNERSHIP_TRANSFERRED.equals(type) && !steps.existsByTradeIdAndStep(t.getId(), PURCHASE_CONFIRMED)) {
                r.put("outcome", "NOT_LANDED");
                r.put("reason", "Ownership is landed only after the purchase is confirmed; it lands on a later fetch.");
                continue;
            }
            CommodityTradeStep st = step(t, type, brokerActor, "EXTERNAL", true);
            st.setBrokerStatedAt(c.at());
            st.setCommodity(c.commodity());
            st.setQuantity(c.quantity());
            st.setUnit(c.unit());
            st.setPrice(c.price());
            st.setCurrency(c.currency());
            st.setCertificateRef(c.certificateRef());
            st.setOwner(c.owner());
            st.setEvidenceDocumentId(ev.getId());
            st.setEvidenceSha256(ev.getSha256());
            st.setIngestionKey(key);
            st.setNote("fetched by " + who);
            st.setDetail(cut("Broker " + t.getBrokerCode() + " states " + type + " at " + c.at() + ": "
                    + plain(c.quantity()) + " " + c.unit() + " of " + c.commodity() + " for " + plain(c.price()) + " "
                    + c.currency() + (c.certificateRef() == null ? "" : ", certificate " + c.certificateRef())
                    + (c.owner() == null ? "" : ", owner " + c.owner()), 4000));
            CommodityTradeStep saved = steps.save(st);
            guard.record(SourceSystem.COMMODITY_BROKER, key, String.valueOf(saved.getId()), cut(saved.getDetail(), 500));
            t.setStatus(PURCHASE_CONFIRMED.equals(type) ? PURCHASED : OWNED);
            trades.save(t);
            audit.external(brokerActor, "COMMODITY_" + type, SUBJECT, String.valueOf(t.getId()), saved.getDetail(),
                    detail(t, "stepId", saved.getId(), "evidenceDocumentId", ev.getId(), "ingestionKey", key));
            r.put("outcome", "LANDED");
            r.put("stepId", saved.getId());
        }
        return results;
    }

    private void differs(CommodityTrade t, String type, CommodityConfirmationConnector.Confirmation c, String fp,
                         StoredDocument ev, String brokerActor, String who, String why, Map<String, Object> r) {
        String once = t.getId() + ":" + CONFIRMATION_DIFFERS + ":" + fp.substring(0, 16);
        if (steps.existsByOnceKey(once)) {
            r.put("outcome", "DIFFERS");
            r.put("reason", "Already recorded: " + why + ". The trade stays " + t.getStatus() + ".");
            return;
        }
        // A trade already SOLD (or closed) keeps its status: the difference is recorded beside it, never a relabel.
        boolean terminal = SOLD.equals(t.getStatus()) || CLOSED.contains(t.getStatus());
        CommodityTradeStep st = step(t, CONFIRMATION_DIFFERS, brokerActor, "EXTERNAL", false);
        st.setOnceKey(once);
        st.setBrokerStatedAt(c.at());
        st.setCommodity(c.commodity());
        st.setQuantity(c.quantity());
        st.setUnit(c.unit());
        st.setPrice(c.price());
        st.setCurrency(c.currency());
        st.setCertificateRef(c.certificateRef());
        st.setOwner(c.owner());
        st.setEvidenceDocumentId(ev.getId());
        st.setEvidenceSha256(ev.getSha256());
        st.setNote("fetched by " + who);
        st.setDetail(cut("Recorded, not applied: " + why + (terminal
                ? ". The trade is " + t.getStatus() + " and stays so; the difference is for treasury and the Sharia "
                        + "board to review."
                : ". The trade is frozen; nothing further is applied to it and it cannot be sold."), 4000));
        steps.save(st);
        if (!terminal) {
            t.setStatus(FROZEN);
            trades.save(t);
        }
        audit.external(brokerActor, "COMMODITY_CONFIRMATION_DIFFERS", SUBJECT, String.valueOf(t.getId()), st.getDetail(),
                detail(t, "type", type, "evidenceDocumentId", ev.getId()));
        r.put("outcome", "DIFFERS");
        r.put("reason", st.getDetail());
    }

    private static String differences(CommodityTradeStep landed, CommodityConfirmationConnector.Confirmation c) {
        if (landed == null) return "the landed step cannot be read";
        List<String> d = new ArrayList<>();
        if (!Objects.equals(landed.getBrokerStatedAt(), c.at())) d.add("time " + landed.getBrokerStatedAt() + " → " + c.at());
        if (!eq(landed.getQuantity(), c.quantity())) d.add("quantity " + plain(landed.getQuantity()) + " → " + plain(c.quantity()));
        if (!eq(landed.getPrice(), c.price())) d.add("price " + plain(landed.getPrice()) + " → " + plain(c.price()));
        if (!Objects.equals(landed.getCurrency(), c.currency())) d.add("currency " + landed.getCurrency() + " → " + c.currency());
        if (!Objects.equals(landed.getCommodity(), c.commodity())) d.add("commodity " + landed.getCommodity() + " → " + c.commodity());
        if (!Objects.equals(landed.getUnit(), c.unit())) d.add("unit " + landed.getUnit() + " → " + c.unit());
        if (!Objects.equals(landed.getCertificateRef(), c.certificateRef())) d.add("certificate " + landed.getCertificateRef() + " → " + c.certificateRef());
        if (!Objects.equals(landed.getOwner(), c.owner())) d.add("owner " + landed.getOwner() + " → " + c.owner());
        return d.isEmpty() ? "the stated content differs" : String.join("; ", d);
    }

    // ================================================================ sale

    public Map<String, Object> sale(Long tradeId, Long acceptanceDocumentId, String note, String actor) {
        String who = person(actor, ProtectedAction.COMMODITY_MURABAHA_SELL, "recording a Murabaha's sale to the customer");
        CommodityTrade t = trade(tradeId);
        String reference = t.getApplicationReference();
        if (who.equalsIgnoreCase(t.getCreatedBy())) {
            throw ApiException.forbiddenAutonomy("'" + who + "' ordered the commodity purchase of trade #" + t.getId()
                    + "; the sale to the customer is recorded by a different person");
        }
        notRmOfRecord(reference, who, "record the sale to the customer");
        if (acceptanceDocumentId == null) {
            throw ApiException.badRequest("acceptanceDocumentId is required: the customer's acceptance of the Murabaha "
                    + "sale, stored in the DMS after the bank's ownership was confirmed");
        }
        Instant now = Instant.now();
        CommodityTradeStep owned = ownershipOrRefuse(t, now);
        requireShariaApproved(reference, "the sale to the customer");
        // The sale price is the accepted price of record's deferred sale price for THIS facility, read strictly.
        Map<String, Object> priced = pricedFacility(reference, t.getFacilityRef());
        Object figs = priced.get("figures");
        Object dsp = figs instanceof Map<?, ?> fm ? fm.get("deferredSalePrice") : null;
        BigDecimal salePrice = number(dsp);
        if (salePrice == null) {
            throw ApiException.conflict("MURABAHA_SALE_PRICE_NOT_STATED: the accepted price of record #"
                    + priced.get("_pricingId") + " of " + reference + " states no deferredSalePrice for "
                    + t.getFacilityRef() + (priced.get("reason") == null ? "" : " (" + priced.get("reason") + ")")
                    + "; nothing was sold");
        }
        Object inputs = priced.get("inputs");
        BigDecimal cost = number(inputs instanceof Map<?, ?> im ? im.get("costPrice") : null);
        CommodityTradeStep purchase = steps.findFirstByTradeIdAndStepOrderByIdDesc(t.getId(), PURCHASE_CONFIRMED).orElse(null);
        Integer minor = priced.get("minorUnits") instanceof Number n ? n.intValue() : null;
        if (cost == null || purchase == null || purchase.getPrice() == null
                || scaled(cost, minor).compareTo(scaled(purchase.getPrice(), minor)) != 0) {
            throw ApiException.conflict("MURABAHA_COST_MISMATCH: the price of record prices " + t.getFacilityRef()
                    + " on a cost of " + (cost == null ? "(not stated)" : plain(cost)) + ", but the confirmed purchase "
                    + "price is " + (purchase == null || purchase.getPrice() == null ? "(not stated)"
                    : plain(purchase.getPrice())) + " " + t.getCurrency() + ". Re-price the deal on the purchase, accept "
                    + "it and record the sale again; nothing was sold");
        }
        StoredDocument acceptance;
        try {
            acceptance = dms.metadata(acceptanceDocumentId);
        } catch (ApiException e) {
            throw acceptanceNotServed(acceptanceDocumentId, reference, "no such document is held");
        }
        if (!reference.equals(acceptance.getSubjectRef())) {
            throw acceptanceNotServed(acceptanceDocumentId, reference, "it belongs to "
                    + (acceptance.getSubjectRef() == null ? "no subject" : acceptance.getSubjectRef()));
        }
        String notServed = dms.notServedBecause(acceptanceDocumentId);
        if (notServed != null) throw acceptanceNotServed(acceptanceDocumentId, reference, notServed);
        if (acceptance.getCreatedAt() == null || !acceptance.getCreatedAt().isAfter(owned.getRecordedAt())) {
            throw ApiException.conflict("MURABAHA_ACCEPTANCE_PRECEDES_OWNERSHIP: acceptance document "
                    + acceptanceDocumentId + " was stored at " + acceptance.getCreatedAt() + ", before the bank's "
                    + "ownership was recorded at " + owned.getRecordedAt() + ". The customer accepts the sale of a "
                    + "commodity the bank already owns: store the acceptance again and record the sale; nothing was sold");
        }
        Object pricingId = priced.get("_pricingId");
        return tx.execute(s -> {
            keyedLock.lock(LOCK, "trade:" + t.getId());
            CommodityTrade live = trades.findById(t.getId()).orElseThrow();
            ownershipOrRefuse(live, Instant.now());
            CommodityTradeStep st = step(live, SOLD_TO_CUSTOMER, who, "HUMAN", true);
            st.setRecordedAt(Instant.now());
            st.setCommodity(live.getCommodity());
            st.setQuantity(owned.getQuantity());
            st.setUnit(owned.getUnit());
            st.setPrice(salePrice);
            st.setCurrency(live.getCurrency());
            st.setEvidenceDocumentId(acceptance.getId());
            st.setEvidenceSha256(acceptance.getSha256());
            st.setNote(cut(note, 1000));
            st.setDetail("Sold to the customer at the deferred sale price " + plain(salePrice) + " " + live.getCurrency()
                    + " of the accepted price of record #" + pricingId + " (cost " + plain(cost) + "), on acceptance "
                    + "document " + acceptance.getId());
            CommodityTradeStep saved = steps.save(st);
            live.setStatus(SOLD);
            trades.save(live);
            audit.human(who, "COMMODITY_SOLD_TO_CUSTOMER", SUBJECT, String.valueOf(live.getId()), saved.getDetail(),
                    detail(live, "pricingId", pricingId, "salePrice", plain(salePrice),
                            "acceptanceDocumentId", acceptance.getId()));
            return tradeView(live);
        });
    }

    /** The landed ownership step, or the 409 naming why the trade cannot be sold now. */
    private CommodityTradeStep ownershipOrRefuse(CommodityTrade t, Instant now) {
        if (SOLD.equals(t.getStatus())) {
            throw ApiException.conflict("MURABAHA_ALREADY_SOLD: trade #" + t.getId() + " was already sold to the customer");
        }
        if (CLOSED.contains(t.getStatus())) {
            throw ApiException.conflict("MURABAHA_TRADE_CLOSED: trade #" + t.getId() + " is " + t.getStatus()
                    + "; nothing can be sold on it");
        }
        if (FROZEN.equals(t.getStatus())) {
            throw ApiException.conflict("MURABAHA_CONFIRMATION_DIFFERS: trade #" + t.getId() + " is frozen by a "
                    + "confirmation that differs from the order or from one already landed; it cannot be sold");
        }
        CommodityTradeStep owned = steps.findFirstByTradeIdAndStepOrderByIdDesc(t.getId(), OWNERSHIP_TRANSFERRED).orElse(null);
        if (owned == null) {
            throw ApiException.conflict("MURABAHA_OWNERSHIP_NOT_CONFIRMED: the broker has not confirmed that ownership "
                    + "of trade #" + t.getId() + "'s commodity passed to the bank. The bank sells only what it owns: "
                    + "fetch the confirmations first; nothing was sold");
        }
        if (owned.getBrokerStatedAt() == null || owned.getBrokerStatedAt().isAfter(now)) {
            throw ApiException.conflict("MURABAHA_OWNERSHIP_NOT_CONFIRMED: the broker states ownership of trade #"
                    + t.getId() + " passes at " + owned.getBrokerStatedAt() + ", later than now (" + now + "). The bank "
                    + "sells only what it owns; nothing was sold");
        }
        return owned;
    }

    private static ApiException acceptanceNotServed(Long id, String reference, String why) {
        return ApiException.conflict("MURABAHA_ACCEPTANCE_NOT_SERVED: acceptance document " + id + " is not a served "
                + "document of " + reference + " (" + why + "); nothing was sold");
    }

    /** The accepted price of record's Islamic workings for one facility, read strictly (502 on a risk outage). */
    private Map<String, Object> pricedFacility(String reference, String facilityRef) {
        PricingDto pricing;
        try {
            UpstreamClient.RiskSummaryDto risk = upstream.riskSummary(reference);
            pricing = risk == null ? null : risk.pricing();
        } catch (ApiException e) {
            if (e.getStatus() == HttpStatus.NOT_FOUND) pricing = null;
            else throw e;
        }
        if (pricing == null || pricing.id() == null || pricing.acceptedBy() == null || pricing.acceptedBy().isBlank()) {
            throw ApiException.conflict("MURABAHA_SALE_PRICE_NOT_STATED: " + reference + " has no accepted price of "
                    + "record, so the sale price is not stated; nothing was sold");
        }
        Object isl = pricing.detail() == null ? null : pricing.detail().get("islamic");
        if (isl instanceof Map<?, ?> im && im.get("facilities") instanceof List<?> fs) {
            for (Object o : fs) {
                if (o instanceof Map<?, ?> f && facilityRef.equals(str(f.get("reference")))) {
                    Map<String, Object> out = copy(f);
                    out.put("_pricingId", pricing.id());
                    return out;
                }
            }
        }
        Map<String, Object> none = new LinkedHashMap<>();
        none.put("_pricingId", pricing.id());
        none.put("reason", "the price of record carries no Islamic workings for this facility");
        return none;
    }

    // ================================================================ cancel

    public Map<String, Object> cancel(Long tradeId, String reason, String actor) {
        String who = person(actor, ProtectedAction.COMMODITY_MURABAHA_TRADE, "cancelling a commodity trade");
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("reason is required: why the commodity trade is cancelled");
        }
        CommodityTrade t0 = trade(tradeId);
        notRmOfRecord(t0.getApplicationReference(), who, "cancel the commodity trade");
        return tx.execute(s -> {
            keyedLock.lock(LOCK, "trade:" + tradeId);
            CommodityTrade t = trades.findById(tradeId).orElseThrow();
            if (steps.existsByTradeIdAndStep(t.getId(), OWNERSHIP_TRANSFERRED) || SOLD.equals(t.getStatus())) {
                throw ApiException.conflict("MURABAHA_CANCEL_AFTER_OWNERSHIP: the bank already owns trade #" + t.getId()
                        + "'s commodity; a trade is cancelled only before ownership passes. Unwinding a purchase the bank "
                        + "owns is a question for the bank's Sharia board and treasury, not a cancellation");
            }
            if (CLOSED.contains(t.getStatus())) {
                throw ApiException.conflict("MURABAHA_TRADE_CLOSED: trade #" + t.getId() + " is already " + t.getStatus());
            }
            CommodityTradeStep st = step(t, STEP_CANCELLED, who, "HUMAN", true);
            st.setNote(cut(reason, 1000));
            st.setDetail(cut("Cancelled before ownership passed: " + reason.strip() + ". Helix does not tell the broker "
                    + "(the contract has no cancel call); treasury tells the broker under its own procedure.", 4000));
            steps.save(st);
            t.setStatus(CANCELLED);
            trades.save(t);
            audit.human(who, "COMMODITY_TRADE_CANCELLED", SUBJECT, String.valueOf(t.getId()), st.getDetail(), detail(t));
            return tradeView(t);
        });
    }

    // ================================================================ reads

    /** One deal's Murabaha facilities, their trades and steps, the next step and every precondition with its source. */
    public Map<String, Object> view(String reference) {
        DealEnvelopeDto env = upstream.envelope(reference);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("deterministic", true);
        List<Map<String, Object>> facilities = new ArrayList<>();
        List<FacilityViewDto> murabaha = new ArrayList<>();
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) {
                if (sharia.contractOf(f.facilityType()) == IslamicContract.MURABAHA) murabaha.add(f);
            }
        }
        if (murabaha.isEmpty()) {
            out.put("status", "NOT_APPLICABLE");
            out.put("reason", "The deal holds no Murabaha facility, so no commodity trade applies.");
            out.put("facilities", facilities);
            return out;
        }
        out.put("status", "APPLICABLE");
        // shared preconditions, each fail-soft with its reason (the acts re-read them strictly)
        Map<String, Object> sanction = precondition("SANCTION", "decision-service credit decision of record",
                () -> { requireSanction(reference); return "An APPROVE / CONDITIONAL_APPROVE decision of record is held."; });
        Map<String, Object> shariaOk = precondition("SHARIA_APPROVED", "GET /decision/api/sharia/" + reference,
                () -> { requireShariaApproved(reference, "the commodity trade"); return "The Sharia board approved the deal."; });
        Map<String, Object> cad = precondition("CAD_COMPLETED", "decision-service CAD case",
                () -> { requireCadCompleted(reference); return "The CAD checklist is completed."; });
        String rm = null;
        try {
            rm = rmOfRecord(reference);
        } catch (RuntimeException e) {
            out.put("rmOfRecordReason", "The RM of record could not be read: " + e.getMessage());
        }
        out.put("rmOfRecord", rm);
        try {
            List<Map<String, Object>> brokers = new ArrayList<>();
            for (CommodityBrokerRegistry.Broker b : registry.all()) {
                if (!b.approved()) continue;
                Map<String, Object> bm = new LinkedHashMap<>();
                bm.put("code", b.code());
                bm.put("name", b.name());
                bm.put("commodities", b.commodities());
                bm.put("currencies", b.currencies());
                bm.put("jurisdictions", b.jurisdictions());
                bm.put("egressAllowed", egress.check(LlmEgressPolicy.Channel.BROKER, b.baseUrl()).allowed());
                brokers.add(bm);
            }
            out.put("brokers", brokers);
        } catch (RuntimeException e) {
            out.put("brokers", null);
            out.put("brokersReason", "The COMMODITY_BROKER registry could not be read: " + e.getMessage());
        }
        for (FacilityViewDto f : murabaha) {
            Map<String, Object> fm = new LinkedHashMap<>();
            fm.put("facilityRef", f.reference());
            fm.put("facilityType", f.facilityType());
            fm.put("contract", IslamicContract.MURABAHA.name());
            fm.put("amount", f.amount());
            fm.put("currency", f.currency());
            List<Map<String, Object>> tv = new ArrayList<>();
            CommodityTrade latest = null;
            for (CommodityTrade t : trades.findByApplicationReferenceAndFacilityRefOrderByTradeNoAsc(reference, f.reference())) {
                tv.add(tradeView(t));
                latest = t;
            }
            fm.put("trades", tv);
            List<Map<String, Object>> pre = new ArrayList<>(List.of(sanction, shariaOk, cad));
            fm.put("preconditions", pre);
            fm.put("nextStep", nextStep(latest, pre));
            facilities.add(fm);
        }
        out.put("facilities", facilities);
        return out;
    }

    public Map<String, Object> tradeRead(Long tradeId) {
        return tradeView(trade(tradeId));
    }

    private Map<String, Object> nextStep(CommodityTrade latest, List<Map<String, Object>> pre) {
        Map<String, Object> n = new LinkedHashMap<>();
        if (latest == null || CLOSED.contains(latest.getStatus())) {
            Map<String, Object> unmet = pre.stream().filter(p -> !Boolean.TRUE.equals(p.get("met"))).findFirst().orElse(null);
            n.put("step", unmet == null ? "PURCHASE" : "WAITING");
            n.put("reason", unmet == null ? "Order the commodity purchase from an approved broker."
                    : "The purchase waits: " + unmet.get("reason"));
            return n;
        }
        n.put("tradeId", latest.getId());
        switch (latest.getStatus()) {
            case ORDERED, SEND_FAILED -> { n.put("step", "RESEND"); n.put("reason", "The broker has not answered the order; re-send it."); }
            case ACCEPTED, PURCHASED -> { n.put("step", "FETCH_CONFIRMATIONS"); n.put("reason", "Fetch the broker's purchase and ownership confirmations."); }
            case OWNED -> { n.put("step", "SELL"); n.put("reason", "The bank owns the commodity: record the sale to the customer on a served acceptance stored after ownership."); }
            case FROZEN -> { n.put("step", "FROZEN"); n.put("reason", "A confirmation differed; the trade is frozen and cannot be sold. Treasury resolves it with the broker."); }
            case SOLD -> { n.put("step", "DONE"); n.put("reason", "Sold to the customer; the money may be released once every other gate allows it."); }
            default -> { n.put("step", "NONE"); n.put("reason", "Trade #" + latest.getId() + " is " + latest.getStatus() + "."); }
        }
        return n;
    }

    private Map<String, Object> precondition(String key, String source, java.util.function.Supplier<String> check) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("key", key);
        p.put("source", source);
        try {
            p.put("reason", check.get());
            p.put("met", true);
        } catch (ApiException e) {
            boolean outage = e.getStatus().is5xxServerError();
            p.put("met", outage ? null : false);
            p.put("status", outage ? "NOT_STATED" : "NOT_MET");
            p.put("reason", e.getMessage());
        }
        return p;
    }

    Map<String, Object> tradeView(CommodityTrade t) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("tradeId", t.getId());
        v.put("applicationReference", t.getApplicationReference());
        v.put("facilityRef", t.getFacilityRef());
        v.put("tradeNo", t.getTradeNo());
        v.put("brokerCode", t.getBrokerCode());
        v.put("brokerOrderRef", t.getBrokerOrderRef());
        v.put("clientOrderId", t.getClientOrderId());
        v.put("commodity", t.getCommodity());
        v.put("amount", t.getAmount() == null ? null : t.getAmount().stripTrailingZeros().toPlainString());
        v.put("currency", t.getCurrency());
        v.put("status", t.getStatus());
        v.put("createdBy", t.getCreatedBy());
        v.put("createdAt", t.getCreatedAt() == null ? null : t.getCreatedAt().toString());
        List<Map<String, Object>> sv = new ArrayList<>();
        for (CommodityTradeStep s : steps.findByTradeIdOrderByIdAsc(t.getId())) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("stepId", s.getId());
            m.put("step", s.getStep());
            m.put("actor", s.getActor());
            m.put("actorType", s.getActorType());
            m.put("recordedAt", s.getRecordedAt() == null ? null : s.getRecordedAt().toString());
            m.put("brokerStatedAt", s.getBrokerStatedAt() == null ? null : s.getBrokerStatedAt().toString());
            m.put("commodity", s.getCommodity());
            m.put("quantity", s.getQuantity() == null ? null : plain(s.getQuantity()));
            m.put("unit", s.getUnit());
            m.put("price", s.getPrice() == null ? null : plain(s.getPrice()));
            m.put("currency", s.getCurrency());
            m.put("certificateRef", s.getCertificateRef());
            m.put("owner", s.getOwner());
            m.put("evidenceDocumentId", s.getEvidenceDocumentId());
            m.put("evidenceSha256", s.getEvidenceSha256());
            m.put("ingestionKey", s.getIngestionKey());
            m.put("detail", s.getDetail());
            m.put("note", s.getNote());
            sv.add(m);
        }
        v.put("steps", sv);
        return v;
    }

    // ================================================================ gates

    private String person(String actor, ProtectedAction action, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        }
        String who = actor.strip();
        persons.requirePerson(who, act);
        roles.require(who, action);
        return who;
    }

    /** The RM of record, read strictly (502 when it cannot be read). */
    private String rmOfRecord(String reference) {
        String cpRef = upstream.creditInputs(reference).counterpartyRef();
        if (cpRef == null || cpRef.isBlank()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "the RM of record of " + reference + " cannot be read: the "
                    + "application names no counterparty");
        }
        return upstream.counterpartyByReference(cpRef).rmId();
    }

    private void notRmOfRecord(String reference, String who, String act) {
        String rm = rmOfRecord(reference);
        if (rm != null && rm.equalsIgnoreCase(who)) {
            throw ApiException.forbiddenAutonomy("'" + who + "' is the RM of record of " + reference + " and may not "
                    + act + ": the commodity trade is the bank's operations' act, kept apart from the relationship");
        }
    }

    private static FacilityViewDto facility(DealEnvelopeDto env, String reference, String facilityRef) {
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) {
                if (f.reference() != null && f.reference().equals(facilityRef)) return f;
            }
        }
        throw ApiException.notFound("No facility " + facilityRef + " on " + reference);
    }

    private void requireMurabaha(String reference, FacilityViewDto f) {
        IslamicContract c = sharia.contractOf(f.facilityType());
        if (c != IslamicContract.MURABAHA) {
            throw ApiException.conflict("MURABAHA_FACILITY_REQUIRED: " + f.reference() + " of " + reference + " is a "
                    + f.facilityType() + " facility (" + (c == null ? "conventional" : c.name()) + "); a commodity "
                    + "purchase is made only for a Murabaha");
        }
    }

    private void requireSanction(String reference) {
        CreditDecision d = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference).orElse(null);
        boolean ok = d != null && "DECIDED".equals(d.getStatus()) && d.getOutcome() != null
                && Set.of("APPROVE", "CONDITIONAL_APPROVE").contains(d.getOutcome());
        if (!ok) {
            throw ApiException.conflict("MURABAHA_NOT_SANCTIONED: " + reference + " has "
                    + (d == null ? "no credit decision" : "credit decision #" + d.getId() + " " + d.getStatus()
                    + (d.getOutcome() == null ? "" : " " + d.getOutcome()))
                    + "; the commodity is bought only under an APPROVE / CONDITIONAL_APPROVE decision of record");
        }
    }

    private void requireShariaApproved(String reference, String act) {
        Map<String, Object> v = sharia.verdict(reference);
        String code = ShariaMoneyGate.refusalCode(v);
        if (code != null) {
            throw ApiException.conflict(code + ": " + act + " of " + reference + " waits for the Sharia board's "
                    + "approval — " + v.get("reason"));
        }
    }

    private void requireCadCompleted(String reference) {
        CadCase c = cadCases.findFirstByApplicationRefOrderByIdDesc(reference).orElse(null);
        if (c == null || !("COMPLETED".equals(c.getStatus()) || "LIMIT_RELEASED".equals(c.getStatus()))) {
            throw ApiException.conflict("MURABAHA_CAD_NOT_COMPLETE: " + reference + " has "
                    + (c == null ? "no CAD case" : "CAD case #" + c.getId() + " " + c.getStatus())
                    + "; the commodity is bought only once the CAD documentation checklist is completed");
        }
    }

    private CommodityTrade openTrade(String reference, String facilityRef) {
        for (CommodityTrade t : trades.findByApplicationReferenceAndFacilityRefOrderByTradeNoAsc(reference, facilityRef)) {
            if (!CLOSED.contains(t.getStatus())) return t;
        }
        return null;
    }

    private static ApiException tradeOpen(String reference, String facilityRef, CommodityTrade open) {
        return ApiException.conflict("MURABAHA_TRADE_OPEN: " + facilityRef + " of " + reference + " already has trade #"
                + open.getId() + " (" + open.getStatus() + "); one commodity trade per facility at a time");
    }

    /**
     * The broker, or the 409 naming why it may not be called — each refusal audited, all before a byte leaves. The
     * registry is read strictly (502).
     */
    private CommodityBrokerRegistry.Broker callableBroker(String reference, String code, String jurisdiction,
                                                          String commodity, String currency, String who) {
        CommodityBrokerRegistry.Broker b = registry.find(code);
        if (b == null || !b.approved()) {
            String msg = "COMMODITY_BROKER_NOT_APPROVED: " + (code == null || code.isBlank() ? "no broker was named"
                    : "broker '" + code + "' " + (b == null ? "has no active COMMODITY_BROKER record"
                    : "is not approved for the " + CommodityBrokerRegistry.CONTRACT + " contract"))
                    + "; nothing was sent";
            refusal(reference, "COMMODITY_BROKER_REFUSED", msg, who, code);
            throw ApiException.conflict(msg);
        }
        String scope = b.outOfScope(jurisdiction, commodity, currency);
        if (scope != null) {
            String msg = "COMMODITY_BROKER_OUT_OF_SCOPE: broker " + b.code() + " is approved for other business — "
                    + scope + "; nothing was sent";
            refusal(reference, "COMMODITY_BROKER_REFUSED", msg, who, b.code());
            throw ApiException.conflict(msg);
        }
        LlmEgressPolicy.Decision d = egress.check(LlmEgressPolicy.Channel.BROKER, b.baseUrl());
        if (!d.allowed() || b.baseUrl() == null || b.baseUrl().isBlank()) {
            String msg = "COMMODITY_BROKER_EGRESS_REFUSED: broker " + b.code() + " — "
                    + (d.reason() == null ? "no base URL is configured" : d.reason());
            refusal(reference, "BROKER_EGRESS_REFUSED", msg, who, b.code());
            throw ApiException.conflict(msg);
        }
        return b;
    }

    private void refusal(String reference, String event, String msg, String who, String code) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("applicationReference", reference);
        d.put("brokerCode", code == null ? "" : code);
        d.put("requestedBy", who);
        audit.engine(event, "LoanApplication", reference, cut(msg, 1000), d);
    }

    private ApiException unavailable(CommodityTrade t, String who, String why) {
        String msg = "COMMODITY_BROKER_UNAVAILABLE: the confirmations of trade #" + t.getId() + " were not read — "
                + why + "; nothing landed";
        audit.human(who, "COMMODITY_CONFIRMATIONS_UNREAD", SUBJECT, String.valueOf(t.getId()), cut(msg, 1000), detail(t));
        return new ApiException(HttpStatus.BAD_GATEWAY, msg);
    }

    private CommodityTrade trade(Long id) {
        if (id == null) throw ApiException.badRequest("a trade id is required");
        return trades.findById(id).orElseThrow(() -> ApiException.notFound("No commodity trade #" + id));
    }

    // ================================================================ helpers

    private static CommodityTradeStep step(CommodityTrade t, String step, String actor, String actorType, boolean once) {
        CommodityTradeStep s = new CommodityTradeStep();
        s.setTradeId(t.getId());
        s.setApplicationReference(t.getApplicationReference());
        s.setStep(step);
        s.setActor(actor);
        s.setActorType(actorType);
        s.setRecordedAt(Instant.now());
        if (once) s.setOnceKey(t.getId() + ":" + step);
        return s;
    }

    private static Map<String, Object> detail(CommodityTrade t, Object... kv) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("applicationReference", t.getApplicationReference());
        d.put("facilityRef", t.getFacilityRef());
        d.put("tradeId", t.getId());
        d.put("tradeNo", t.getTradeNo());
        for (int i = 0; i + 1 < kv.length; i += 2) d.put(String.valueOf(kv[i]), kv[i + 1] == null ? "" : kv[i + 1]);
        return d;
    }

    private static Map<String, Object> copy(Map<?, ?> m) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (Map.Entry<?, ?> e : m.entrySet()) out.put(String.valueOf(e.getKey()), e.getValue());
        return out;
    }

    static String str(Object o) {
        return o == null ? null : String.valueOf(o).strip();
    }

    static BigDecimal number(Object o) {
        if (o == null) return null;
        try {
            return new BigDecimal(String.valueOf(o).strip());
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static BigDecimal scaled(BigDecimal v, Integer minor) {
        return minor == null ? v.stripTrailingZeros() : v.setScale(minor, RoundingMode.HALF_UP);
    }

    private static boolean eq(BigDecimal a, BigDecimal b) {
        return a == null ? b == null : b != null && a.compareTo(b) == 0;
    }

    static String plain(BigDecimal v) {
        return v == null ? "(not stated)" : v.stripTrailingZeros().toPlainString();
    }

    private static String trimSlash(String s) {
        String t = s.strip();
        while (t.endsWith("/")) t = t.substring(0, t.length() - 1);
        return t;
    }

    private static String cut(String s, int n) {
        if (s == null) return null;
        String t = s.strip();
        return t.length() <= n ? t : t.substring(0, n);
    }

    static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    static Instant instant(Object o) {
        String s = str(o);
        if (s == null || s.isBlank()) return null;
        try {
            return OffsetDateTime.parse(s).toInstant();
        } catch (Exception e) {
            try {
                return Instant.parse(s);
            } catch (Exception e2) {
                return null;
            }
        }
    }
}
