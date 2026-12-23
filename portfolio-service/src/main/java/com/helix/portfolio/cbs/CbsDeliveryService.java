package com.helix.portfolio.cbs;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.export.CbsEndpointPolicy;
import com.helix.common.llm.LlmEgressPolicy;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.net.ConnectException;
import java.net.URI;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme Q: the CBS delivery OUTBOX — every export batch a governed core banking endpoint subscribes to is delivered,
 * attempt by attempt, with each answer kept as evidence, and never dropped silently.
 *
 * <h2>Two keys before any byte leaves</h2>
 * An APPROVED, valid and {@code enabled} {@code CBS_ENDPOINT} record (maker-checker; re-validated here on every read)
 * AND its exact host on the {@code CBS} egress channel ({@link LlmEgressPolicy.Channel#CBS}: boot
 * {@code HELIX_CBS_EGRESS_ALLOWED_HOSTS}, loopback by default, or an ACTIVE {@code LLM_EGRESS_ALLOWLIST} record naming
 * CBS). A row whose record is missing, invalid or disabled, or whose host is off the channel, is HELD with the reason
 * (audited {@code CBS_EGRESS_REFUSED} on a change of state only) and resumes by itself once allowed.
 *
 * <h2>The row's life</h2>
 * <ol>
 *   <li><b>Enqueue</b>: one row per (endpoint, batch idempotency key) for every batch of a subscribed feed with
 *       {@code asOf >= deliverFromAsOf}, under {@code KeyedLock("cbs-delivery", <endpoint>|<key>)} (plus the unique
 *       index on both migration lines), pinned to the sha256 of the stored {@code export_batches.envelope} text
 *       verbatim — the ONE definition of the payload's bytes, used at the pin, at the send and by the suite.</li>
 *   <li><b>Claim</b> in a short transaction (lock first, re-read, PENDING / HELD and due) that writes the attempt row
 *       IN_FLIGHT, <b>post</b> with NO transaction open, <b>mark</b> in a second short transaction that writes the
 *       attempt's outcome. A post whose mark never came (the lease expired) is recorded OUTCOME_UNKNOWN by the next
 *       claim before anything is posted again; an ASYNC acknowledgement may decide a delivery that is still PENDING
 *       (posted, its answer not yet marked), and the mark then leaves the status the acknowledgement set.</li>
 *   <li><b>Answer evidence</b>: every answer body is stored in the DMS ({@code storeAsService}, subject
 *       {@code CbsDelivery/<id>}) BEFORE it is parsed; a quarantined answer is ANSWER_QUARANTINED, nothing read.</li>
 * </ol>
 * Statuses: ACKED, PARTIAL, DISCREPANT, NACKED (terminal); AWAITING_ACK (ASYNC); PENDING (with backoff, FAILED after
 * {@code maxAttempts}); REFUSED (a 3xx / 4xx, until a person requeues); HELD; ANSWER_QUARANTINED; BATCH_CHANGED.
 * Nothing on this path writes an exposure, ECL row, limit, collateral, export batch or status of record.
 */
@Service
public class CbsDeliveryService {

    private static final Logger log = LoggerFactory.getLogger(CbsDeliveryService.class);

    public static final String PRINCIPAL = "system.cbs-delivery";
    public static final String CONTRACT = "helix.cbs.delivery/1";
    public static final String ACK_CONTRACT = "helix.cbs.ack/1";
    public static final String NOTICE_EVENT = "CBS_DELIVERY_FAILED";
    static final String LOCK = KeyedLock.register("cbs-delivery");

    public static final String PENDING = "PENDING";
    public static final String HELD = "HELD";
    public static final String AWAITING_ACK = "AWAITING_ACK";
    public static final String ACKED = "ACKED";
    public static final String PARTIAL = "PARTIAL";
    public static final String DISCREPANT = "DISCREPANT";
    public static final String NACKED = "NACKED";
    public static final String REFUSED = "REFUSED";
    public static final String FAILED = "FAILED";
    public static final String ANSWER_QUARANTINED = "ANSWER_QUARANTINED";
    public static final String BATCH_CHANGED = "BATCH_CHANGED";

    /** An attempt row's outcome while its post is under way (written at the claim, before any byte is sent). */
    public static final String IN_FLIGHT = "IN_FLIGHT";
    /** An attempt row's outcome when its post's answer was never recorded (the lease expired first). */
    public static final String OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN";

    /** The states a person may requeue from (and an AWAITING_ACK delivery past its acknowledgement deadline). */
    public static final Set<String> REQUEUEABLE = Set.of(REFUSED, FAILED, ANSWER_QUARANTINED);
    /** The states the CBS_DELIVERY_FAILED notice is recorded for. */
    public static final Set<String> NOTICE_STATES = Set.of(FAILED, REFUSED, NACKED, PARTIAL, DISCREPANT,
            ANSWER_QUARANTINED);
    /** States no post or acknowledgement changes any more (until a requeue, where allowed). */
    public static final Set<String> TERMINAL = Set.of(ACKED, PARTIAL, DISCREPANT, NACKED, REFUSED, FAILED,
            ANSWER_QUARANTINED, BATCH_CHANGED);

    private final CbsDeliveryRepository deliveries;
    private final CbsDeliveryAttemptRepository attempts;
    private final CbsEndpointRegistry registry;
    private final CbsHttp http;
    private final LlmEgressPolicy egress;
    private final DocumentStoreService dms;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final JdbcTemplate jdbc;
    private final ObjectMapper mapper;
    private final ObjectProvider<ActorDirectory> directory;
    private final ObjectProvider<LifecycleNoticeService> notices;
    private final TransactionTemplate tx;
    private final int maxPerPass;
    private final int maxAnswerBytes;
    private final int maxAckBytes;
    private final com.helix.common.ingest.IngestionGuard guard;
    private final CbsAckConnector ackConnector;

    public CbsDeliveryService(CbsDeliveryRepository deliveries, CbsDeliveryAttemptRepository attempts,
                              CbsEndpointRegistry registry, CbsHttp http, LlmEgressPolicy egress,
                              DocumentStoreService dms, AuditService audit, KeyedLock keyedLock, JdbcTemplate jdbc,
                              ObjectMapper mapper, ObjectProvider<ActorDirectory> directory,
                              ObjectProvider<LifecycleNoticeService> notices, PlatformTransactionManager txm,
                              @Value("${helix.portfolio.cbs-delivery.max-per-pass:20}") int maxPerPass,
                              @Value("${helix.portfolio.cbs-delivery.max-answer-bytes:262144}") int maxAnswerBytes,
                              @Value("${helix.portfolio.cbs-delivery.max-ack-bytes:262144}") int maxAckBytes,
                              com.helix.common.ingest.IngestionGuard guard, CbsAckConnector ackConnector) {
        this.deliveries = deliveries;
        this.attempts = attempts;
        this.registry = registry;
        this.http = http;
        this.egress = egress;
        this.dms = dms;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.jdbc = jdbc;
        this.mapper = mapper;
        this.directory = directory;
        this.notices = notices;
        this.tx = new TransactionTemplate(txm);
        this.maxPerPass = Math.max(1, maxPerPass);
        this.maxAnswerBytes = Math.max(1024, maxAnswerBytes);
        this.maxAckBytes = Math.max(1024, maxAckBytes);
        this.guard = guard;
        this.ackConnector = ackConnector;
    }

    // ================================================================== the pass

    /** True when a pass could have anything to do: a record exists, or a row is still open. Never throws. */
    public boolean hasWork() {
        try {
            if (!deliveries.findByStatusInOrderByIdAsc(List.of(PENDING, HELD)).isEmpty()) return true;
            return !registry.readStrict().isEmpty();
        } catch (RuntimeException e) {
            return true;   // an unreadable registry is reported by the pass itself
        }
    }

    /** One full pass: read the registry strictly, enqueue, then attempt every due row (bounded). Never throws. */
    public Map<String, Object> runOnce(String actor) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("triggeredBy", actor);
        Map<String, CbsEndpointRegistry.Entry> reg;
        try {
            reg = registry.readStrict();
        } catch (RuntimeException e) {
            String why = e instanceof PortfolioUpstreamClient.UpstreamUnavailable u ? u.reason()
                    : UpstreamErrors.reason("config-service", e);
            log.warn("CBS_ENDPOINT records unreadable ({}); nothing sent this pass", why);
            audit.system(PRINCIPAL, "CBS_REGISTRY_UNAVAILABLE", "CbsDelivery", "registry",
                    "The CBS_ENDPOINT records could not be read (" + why + "). Nothing was enqueued or sent this pass.",
                    Map.of("reason", why, "triggeredBy", String.valueOf(actor)));
            out.put("registryRead", false);
            out.put("reason", "CBS_ENDPOINT could not be read: " + why + ". Nothing was sent.");
            return out;
        }
        out.put("registryRead", true);
        out.put("endpoints", new ArrayList<>(reg.keySet()));
        List<Long> enqueued = enqueue(reg);
        out.put("enqueued", enqueued);

        List<Map<String, Object>> results = new ArrayList<>();
        int posted = 0;
        Instant now = Instant.now();
        for (CbsDelivery d : deliveries.findByStatusInOrderByIdAsc(List.of(PENDING, HELD))) {
            if (d.getNextAttemptAt() != null && d.getNextAttemptAt().isAfter(now)) continue;
            if (posted >= maxPerPass) {
                out.put("capped", true);
                break;
            }
            try {
                Map<String, Object> r = attempt(d.getId(), reg.get(d.getEndpointCode()));
                if (Boolean.TRUE.equals(r.get("posted"))) posted++;
                results.add(r);
            } catch (RuntimeException e) {
                log.warn("CBS delivery {} attempt failed unexpectedly ({})", d.getId(), e.toString());
                results.add(Map.of("deliveryId", d.getId(), "error", String.valueOf(e.getMessage())));
            }
        }
        out.put("posted", posted);
        out.put("maxPerPass", maxPerPass);
        out.put("results", results);
        return out;
    }

    // ================================================================== enqueue

    private List<Long> enqueue(Map<String, CbsEndpointRegistry.Entry> reg) {
        List<Long> out = new ArrayList<>();
        for (CbsEndpointRegistry.Entry e : reg.values()) {
            CbsEndpointPolicy p = e.policy();
            if (p == null || !p.enabled()) continue;
            for (String feed : p.feeds()) {
                String[] df = feed.split(":", 2);
                List<Map<String, Object>> batches = jdbc.queryForList(
                        "select id, idempotency_key, as_of from export_batches where destination = ? and feed_type = ?"
                                + " and as_of >= ? order by as_of, id",
                        df[0], df[1], p.deliverFromAsOf().toString());
                for (Map<String, Object> b : batches) {
                    String key = String.valueOf(b.get("idempotency_key"));
                    if (deliveries.findByEndpointCodeAndIdempotencyKey(p.code(), key).isPresent()) continue;
                    long batchId = ((Number) b.get("id")).longValue();
                    String asOf = String.valueOf(b.get("as_of"));
                    Long id = tx.execute(st -> {
                        keyedLock.lock(LOCK, p.code() + "|" + key);   // first statement
                        if (deliveries.findByEndpointCodeAndIdempotencyKey(p.code(), key).isPresent()) return null;
                        String sha = sha256(envelopeBytes(batchId));
                        CbsDelivery d = new CbsDelivery();
                        d.setEndpointCode(p.code());
                        d.setIdempotencyKey(key);
                        d.setExportBatchId(batchId);
                        d.setFeed(feed);
                        d.setAsOf(asOf);
                        d.setPayloadSha256(sha);
                        d.setStatus(PENDING);
                        d.setAttempts(0);
                        d.setNextAttemptAt(null);
                        d.setCreatedAt(Instant.now());
                        d.setUpdatedAt(Instant.now());
                        CbsDelivery saved = deliveries.save(d);
                        audit.system(PRINCIPAL, "CBS_DELIVERY_ENQUEUED", "CbsDelivery", String.valueOf(saved.getId()),
                                "Export batch " + key + " queued for delivery to CBS endpoint " + p.code(),
                                Map.of("endpoint", p.code(), "idempotencyKey", key, "exportBatchId", batchId,
                                        "feed", feed, "asOf", asOf, "payloadSha256", sha));
                        return saved.getId();
                    });
                    if (id != null) out.add(id);
                }
            }
        }
        return out;
    }

    /**
     * The payload's bytes: the stored {@code export_batches.envelope} text VERBATIM, as UTF-8. Never a fresh
     * re-serialisation of the mapped envelope, so the pin, the post and the suite read one definition.
     */
    public byte[] envelopeBytes(long batchId) {
        String text = jdbc.queryForObject("select envelope from export_batches where id = ?", String.class, batchId);
        return (text == null ? "" : text).getBytes(StandardCharsets.UTF_8);
    }

    // ================================================================== one attempt

    private record Claim(long deliveryId, int attemptNo, long attemptId, String url, String host, int timeoutMs,
                         byte[] body, Map<String, String> headers, int recordCount, CbsEndpointPolicy policy,
                         Instant startedAt) {
    }

    /** Claim → post (no transaction) → mark. Returns what happened, for the pass's result. */
    Map<String, Object> attempt(long deliveryId, CbsEndpointRegistry.Entry entry) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("deliveryId", deliveryId);
        Object claimed = tx.execute(st -> claim(deliveryId, entry));
        if (!(claimed instanceof Claim c)) {
            out.put("posted", false);
            out.put("status", claimed);
            return out;
        }
        int status = -1;
        byte[] body = new byte[0];
        boolean truncated = false;
        String transportFailure = null;
        try {
            CbsHttp.Answer a = http.post(c.url(), c.body(), c.timeoutMs(), c.headers(), maxAnswerBytes);
            status = a.status();
            body = a.body();
            truncated = a.truncated();
        } catch (HttpTimeoutException e) {
            transportFailure = "TIMEOUT: the CBS did not answer within " + c.timeoutMs() + " ms";
        } catch (ConnectException e) {
            transportFailure = "CONNECTION_FAILED: the CBS could not be reached (" + UpstreamErrors.reason(e) + ")";
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            transportFailure = "INTERRUPTED: the post was interrupted";
        } catch (Exception e) {
            transportFailure = "TRANSPORT_FAILED: " + UpstreamErrors.reason("the CBS", e);
        }
        Long evidenceId = null;
        String quarantined = null;
        String responseSha = body.length == 0 ? null : sha256(body);
        if (body.length > 0) {
            try {
                StoredDocument ev = dms.storeAsService("CbsDelivery", String.valueOf(c.deliveryId()),
                        "cbs-answer-" + c.deliveryId() + "-" + c.attemptNo() + (truncated ? "-truncated" : "") + ".json",
                        "application/json", body, PRINCIPAL);
                evidenceId = ev.getId();
                quarantined = dms.notServedBecause(ev.getId());
            } catch (RuntimeException e) {
                transportFailure = "EVIDENCE_NOT_STORED: the answer could not be stored as evidence ("
                        + e.getMessage() + "); nothing of it was read";
                status = -1;
            }
        }
        final int fStatus = status;
        final byte[] fBody = body;
        final boolean fTruncated = truncated;
        final String fFailure = transportFailure;
        final Long fEvidence = evidenceId;
        final String fQuarantined = quarantined;
        String result = tx.execute(st -> mark(c, fStatus, fBody, fTruncated, fFailure, fEvidence, fQuarantined,
                responseSha));
        out.put("posted", true);
        out.put("httpStatus", status < 0 ? null : status);
        out.put("status", result);
        return out;
    }

    /** In a short transaction: lock first, re-read, decide HELD / BATCH_CHANGED, or lease the row and build the post. */
    private Object claim(long deliveryId, CbsEndpointRegistry.Entry entry) {
        String lockKey = deliveries.lockKeyOf(deliveryId).orElse(null);
        if (lockKey == null) return "GONE";
        keyedLock.lock(LOCK, lockKey);
        CbsDelivery d = deliveries.findById(deliveryId).orElse(null);
        if (d == null) return "GONE";
        if (!PENDING.equals(d.getStatus()) && !HELD.equals(d.getStatus())) return d.getStatus();
        Instant now = Instant.now();
        if (d.getNextAttemptAt() != null && d.getNextAttemptAt().isAfter(now)) return "NOT_DUE";

        // A post recorded IN_FLIGHT whose lease has expired was sent but never marked (the instance stopped, or its
        // mark failed): the CBS may hold it, so it is recorded OUTCOME_UNKNOWN before anything is posted again.
        CbsDeliveryAttempt lost = null;
        for (CbsDeliveryAttempt a : attempts.findByDeliveryIdAndOutcomeOrderByIdAsc(d.getId(), IN_FLIGHT)) {
            a.setFinishedAt(now);
            a.setOutcome(OUTCOME_UNKNOWN);
            a.setReason("OUTCOME_UNKNOWN: attempt " + a.getAttemptNo() + " was posted but its answer was never "
                    + "recorded (its lease expired first: the instance stopped, or its mark failed); the CBS may have "
                    + "received it");
            attempts.save(a);
            lost = a;
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("endpoint", d.getEndpointCode());
            detail.put("idempotencyKey", d.getIdempotencyKey());
            detail.put("attemptNo", a.getAttemptNo());
            detail.put("httpStatus", "none");
            detail.put("outcome", OUTCOME_UNKNOWN);
            detail.put("status", d.getStatus());
            audit.system(PRINCIPAL, "CBS_DELIVERY_ATTEMPTED", "CbsDelivery", String.valueOf(d.getId()),
                    "Delivery " + d.getId() + " attempt " + a.getAttemptNo() + " to " + d.getEndpointCode() + ": "
                            + OUTCOME_UNKNOWN + " (" + a.getReason() + ")", detail);
        }

        String held = null;
        CbsEndpointPolicy p = entry == null ? null : entry.policy();
        if (entry == null) {
            held = "NO_RECORD: no approved CBS_ENDPOINT record '" + d.getEndpointCode() + "' is in force";
        } else if (p == null && entry.problems() != null
                && entry.problems().startsWith(CbsEndpointRegistry.RECORD_AMBIGUOUS)) {
            held = entry.problems();
        } else if (p == null) {
            held = "RECORD_INVALID: the CBS_ENDPOINT record '" + d.getEndpointCode() + "' fails its schema ("
                    + entry.problems() + ")";
        } else if (!p.enabled()) {
            held = "ENDPOINT_DISABLED: the CBS_ENDPOINT record '" + p.code() + "' is not enabled";
        } else if (!p.subscribes(d.getFeed())) {
            held = "FEED_NOT_SUBSCRIBED: the CBS_ENDPOINT record '" + p.code() + "' no longer subscribes to "
                    + d.getFeed();
        } else if (d.getAsOf() != null && d.getAsOf().compareTo(p.deliverFromAsOf().toString()) < 0) {
            // the governed cut-off is re-read on every claim (as at enqueue: ISO dates compare as text), so moving it
            // later holds a batch already queued; moving it back releases it
            held = "BEFORE_DELIVER_FROM: the CBS_ENDPOINT record '" + p.code() + "' delivers batches from "
                    + p.deliverFromAsOf() + "; this batch is of " + d.getAsOf();
        } else {
            String endpointHost = LlmEgressPolicy.normalise(URI.create(p.endpoint()).getHost());
            if (!p.host().equals(endpointHost)) {
                held = "HOST_MISMATCH: the endpoint's host '" + endpointHost + "' is not the record's host '"
                        + p.host() + "'";
            } else {
                LlmEgressPolicy.Decision dec = egress.check(LlmEgressPolicy.Channel.CBS, p.endpoint());
                if (!dec.allowed()) held = "EGRESS_REFUSED: " + dec.reason();
            }
        }
        if (held != null) {
            boolean changed = !HELD.equals(d.getStatus()) || !held.equals(d.getLastReason());
            d.setStatus(HELD);
            d.setLastReason(cut(held, 2000));
            d.setNextAttemptAt(null);
            d.setUpdatedAt(now);
            deliveries.save(d);
            if (changed) {
                audit.system(PRINCIPAL, "CBS_EGRESS_REFUSED", "CbsDelivery", String.valueOf(d.getId()),
                        "Delivery " + d.getId() + " of " + d.getIdempotencyKey() + " to " + d.getEndpointCode()
                                + " is held; nothing was sent: " + held,
                        Map.of("endpoint", d.getEndpointCode(), "idempotencyKey", d.getIdempotencyKey(),
                                "reason", held));
            }
            return HELD;
        }

        byte[] body = envelopeBytes(d.getExportBatchId());
        String sha = sha256(body);
        if (!sha.equals(d.getPayloadSha256())) {
            String why = "BATCH_CHANGED: the stored envelope no longer matches the pinned sha256 " + d.getPayloadSha256()
                    + " (now " + sha + "); nothing was sent";
            d.setStatus(BATCH_CHANGED);
            d.setLastReason(why);
            d.setNextAttemptAt(null);
            d.setUpdatedAt(now);
            deliveries.save(d);
            terminalAudit(d, why);
            return BATCH_CHANGED;
        }
        if (d.getAttempts() >= p.maxAttempts() && lastOutcomeUnknown(d.getId())) {
            // the attempt whose answer was lost was the last one allowed: FAILED, as a timeout of it would have been,
            // never a post beyond maxAttempts
            int lostNo = lost != null ? lost.getAttemptNo() : attempts.maxAttemptNo(d.getId());
            Verdict v = Verdict.retry("OUTCOME_UNKNOWN: the answer to attempt " + lostNo + " was never recorded");
            applyVerdict(d, p, v, now, lostNo);
            terminalAudit(d, v.reason());
            return d.getStatus();
        }
        Integer rc = jdbc.queryForObject("select record_count from export_batches where id = ?", Integer.class,
                d.getExportBatchId());
        // the running number: the attempt rows are written here, in the claim, so none is ever lost or reused
        int attemptNo = attempts.maxAttemptNo(d.getId()) + 1;
        d.setStatus(PENDING);
        d.setAttempts(d.getAttempts() + 1);
        // The lease: a second instance's pass skips the row until the post's bounded worst case has passed.
        d.setNextAttemptAt(now.plusMillis(p.timeoutMs() + 60_000L));
        d.setUpdatedAt(now);
        deliveries.save(d);
        CbsDeliveryAttempt inFlight = new CbsDeliveryAttempt();
        inFlight.setDeliveryId(d.getId());
        inFlight.setAttemptNo(attemptNo);
        inFlight.setStartedAt(now);
        inFlight.setEndpointHost(p.host());
        inFlight.setOutcome(IN_FLIGHT);
        inFlight.setReason("IN_FLIGHT: posted; the outcome is written when the CBS's answer is recorded");
        inFlight = attempts.save(inFlight);
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put("Idempotency-Key", d.getIdempotencyKey());
        headers.put("X-Helix-Contract", CONTRACT);
        headers.put("X-Helix-Payload-Sha256", sha);
        headers.put("X-Helix-Endpoint", p.code());
        headers.put("X-Helix-Delivery-Id", String.valueOf(d.getId()));
        return new Claim(d.getId(), attemptNo, inFlight.getId(), p.endpoint(), p.host(), p.timeoutMs(), body, headers,
                rc == null ? 0 : rc, p, now);
    }

    /** True when the delivery's latest attempt row is an OUTCOME_UNKNOWN (a post whose answer was lost). */
    private boolean lastOutcomeUnknown(long deliveryId) {
        List<CbsDeliveryAttempt> rows = attempts.findByDeliveryIdOrderByIdAsc(deliveryId);
        return !rows.isEmpty() && OUTCOME_UNKNOWN.equals(rows.get(rows.size() - 1).getOutcome());
    }

    /**
     * In a short transaction: classify the answer, apply the status table, write the outcome on the attempt's
     * IN_FLIGHT row, audit. The row is re-read under the lock, and a status set meanwhile is never overwritten: an ASYNC
     * acknowledgement that overtook this answer (the claim left the row PENDING) has decided the delivery, and a later
     * claim that found this attempt's lease expired has recorded it OUTCOME_UNKNOWN and owns the delivery now. Either
     * way only this attempt's own row learns its answer.
     */
    private String mark(Claim c, int httpStatus, byte[] body, boolean truncated, String transportFailure,
                        Long evidenceId, String quarantined, String responseSha) {
        keyedLock.lock(LOCK, deliveries.lockKeyOf(c.deliveryId()).orElseThrow());
        CbsDelivery d = deliveries.findById(c.deliveryId()).orElseThrow();
        CbsDeliveryAttempt a = attempts.findById(c.attemptId()).orElseThrow();
        boolean late = !IN_FLIGHT.equals(a.getOutcome());
        boolean decided = !late && !PENDING.equals(d.getStatus());
        Instant now = Instant.now();
        Verdict v;
        if (transportFailure != null) {
            v = Verdict.retry(transportFailure);
        } else if (quarantined != null) {
            v = new Verdict(ANSWER_QUARANTINED, ANSWER_QUARANTINED, "ANSWER_QUARANTINED: the CBS's answer was stored "
                    + "as evidence and quarantined by the document integrity check (" + quarantined
                    + "); nothing of it was read", null);
        } else if (httpStatus >= 300 && httpStatus < 400) {
            v = new Verdict(REFUSED, REFUSED, "CBS_REDIRECT_NOT_FOLLOWED: the CBS answered " + httpStatus
                    + " (a redirect); redirects are never followed, nothing was re-sent", null);
        } else if (httpStatus >= 400 && httpStatus < 500) {
            v = new Verdict(REFUSED, REFUSED, "HTTP_" + httpStatus + ": the CBS refused the batch (" + httpStatus
                    + "); it is not re-sent until a person requeues it", null);
        } else if (httpStatus >= 500 || httpStatus < 200) {
            v = Verdict.retry("HTTP_" + httpStatus + ": the CBS answered " + httpStatus);
        } else if (truncated) {
            v = Verdict.retry("ANSWER_TOO_LARGE: the CBS's answer is larger than " + maxAnswerBytes
                    + " bytes; only its first bytes were kept as evidence and nothing of it was read");
        } else {
            v = classify(d, c.policy(), c.recordCount(), body);
        }
        String rowReason = v.reason();
        if (late) {
            rowReason = "LATE: this answer came after the attempt's lease expired and it had been recorded "
                    + a.getOutcome() + "; a later attempt owns the delivery, which this answer did not change: "
                    + v.reason();
        } else if (decided) {
            rowReason = "the CBS's acknowledgement had already decided the delivery (" + d.getStatus()
                    + "); this answer did not change it: " + v.reason();
        } else {
            applyVerdict(d, c.policy(), v, now, c.attemptNo());
        }
        a.setFinishedAt(now);
        a.setEndpointHost(c.host());
        a.setHttpStatus(httpStatus < 0 ? null : httpStatus);
        a.setOutcome(v.outcome());
        a.setReason(cut(rowReason, 2000));
        a.setResponseSha256(responseSha);
        a.setEvidenceDocId(evidenceId);
        attempts.save(a);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("endpoint", d.getEndpointCode());
        detail.put("idempotencyKey", d.getIdempotencyKey());
        detail.put("attemptNo", c.attemptNo());
        detail.put("httpStatus", httpStatus < 0 ? "none" : httpStatus);
        detail.put("outcome", v.outcome());
        detail.put("status", d.getStatus());
        if (evidenceId != null) detail.put("evidenceDocumentId", evidenceId);
        if (late || decided) detail.put("statusUnchanged", true);
        audit.system(PRINCIPAL, "CBS_DELIVERY_ATTEMPTED", "CbsDelivery", String.valueOf(d.getId()),
                "Delivery " + d.getId() + " attempt " + c.attemptNo() + " to " + d.getEndpointCode() + ": "
                        + d.getStatus() + " (" + rowReason + ")", detail);
        if (!late && !decided && (TERMINAL.contains(d.getStatus()) || AWAITING_ACK.equals(d.getStatus()))) {
            terminalAudit(d, v.reason());
        }
        return d.getStatus();
    }

    /** What one answer means. {@code status} null = retryable (PENDING with backoff, FAILED after maxAttempts). */
    record Verdict(String status, String outcome, String reason, Parsed parsed) {
        static Verdict retry(String reason) {
            return new Verdict(null, "RETRY", reason, null);
        }
    }

    /** A readable {@code helix.cbs.ack/1} answer. */
    record Parsed(String status, String cbsReference, String idempotencyKey, Integer recordsAccepted,
                  Integer recordsRejected, String errorsJson) {
    }

    /** Reads a 2xx body as {@code helix.cbs.ack/1}; null when it is not one. */
    Parsed parse(byte[] body) {
        try {
            JsonNode n = mapper.readTree(body);
            if (n == null || !n.isObject() || !n.path("status").isTextual()) return null;
            JsonNode errs = n.get("errors");
            return new Parsed(n.path("status").asText().toUpperCase(Locale.ROOT),
                    n.path("cbsReference").isTextual() ? n.path("cbsReference").asText() : null,
                    n.path("idempotencyKey").isTextual() ? n.path("idempotencyKey").asText() : null,
                    n.path("recordsAccepted").canConvertToExactIntegral() ? n.path("recordsAccepted").asInt() : null,
                    n.path("recordsRejected").canConvertToExactIntegral() ? n.path("recordsRejected").asInt() : null,
                    errs == null || errs.isNull() ? null : cut(mapper.writeValueAsString(errs), 20000));
        } catch (Exception e) {
            return null;
        }
    }

    private Verdict classify(CbsDelivery d, CbsEndpointPolicy p, int recordCount, byte[] body) {
        Parsed a = parse(body);
        if (a == null) return Verdict.retry("UNREADABLE_ANSWER: the CBS answered 2xx with a body that is not a "
                + ACK_CONTRACT + " answer");
        return classifyParsed(d, p == null || p.async(), recordCount, a, false);
    }

    /**
     * The status table for a readable answer. {@code async}: the endpoint acknowledges asynchronously (a RECEIVED
     * answer waits). {@code inbound}: the answer arrived on the acknowledgement path (Q4), where a key mismatch is a
     * refusal of the message, decided by the caller before this is reached.
     */
    Verdict classifyParsed(CbsDelivery d, boolean async, int recordCount, Parsed a, boolean inbound) {
        if (a.idempotencyKey() == null || !a.idempotencyKey().equals(d.getIdempotencyKey())) {
            return Verdict.retry("CBS_ACK_KEY_MISMATCH: the answer echoes idempotency key '" + a.idempotencyKey()
                    + "', not '" + d.getIdempotencyKey() + "'");
        }
        switch (a.status()) {
            case "ACK" -> {
                Integer acc = a.recordsAccepted();
                Integer rej = a.recordsRejected();
                if (acc != null && rej != null && acc == recordCount && rej == 0) {
                    return new Verdict(ACKED, ACKED, "ACK: the CBS accepted all " + recordCount + " record(s)", a);
                }
                if (acc != null && rej != null && rej > 0 && acc >= 0 && acc + rej == recordCount) {
                    return new Verdict(PARTIAL, PARTIAL, "ACK with rejections: the CBS accepted " + acc + " and "
                            + "rejected " + rej + " of " + recordCount + " record(s)", a);
                }
                return new Verdict(DISCREPANT, DISCREPANT, "CBS_ACK_COUNT_MISMATCH: the CBS acknowledged "
                        + (acc == null ? "an unstated number of" : String.valueOf(acc)) + " accepted and "
                        + (rej == null ? "an unstated number of" : String.valueOf(rej)) + " rejected record(s); the "
                        + "batch holds " + recordCount, a);
            }
            case "NACK" -> {
                return new Verdict(NACKED, NACKED, "NACK: the CBS rejected the batch", a);
            }
            case "RECEIVED" -> {
                if (async && !inbound) {
                    return new Verdict(AWAITING_ACK, AWAITING_ACK, "RECEIVED: the CBS received the batch and "
                            + "acknowledges it later", a);
                }
                if (inbound) {
                    return new Verdict(AWAITING_ACK, AWAITING_ACK, "RECEIVED: the CBS confirmed receipt again", a);
                }
                return Verdict.retry("RECEIVED_UNDER_SYNC: a SYNC endpoint answered RECEIVED; the batch is posted "
                        + "again until it is acknowledged");
            }
            default -> {
                return Verdict.retry("UNREADABLE_ANSWER: the answer's status '" + a.status() + "' is not ACK, NACK "
                        + "or RECEIVED");
            }
        }
    }

    /** Writes a verdict onto the row (backoff and FAILED for a retry); records the notice for a failure state. */
    void applyVerdict(CbsDelivery d, CbsEndpointPolicy p, Verdict v, Instant now, int attemptNo) {
        String prior = d.getStatus();
        if (v.status() == null) {
            int max = p == null ? 1 : p.maxAttempts();
            if (p == null || d.getAttempts() >= max) {
                d.setStatus(FAILED);
                d.setNextAttemptAt(null);
                d.setLastReason(cut(v.reason() + " — FAILED after " + d.getAttempts() + " attempt(s) (maxAttempts "
                        + max + ")", 2000));
            } else {
                d.setStatus(PENDING);
                d.setNextAttemptAt(now.plusSeconds(p.backoffSeconds(d.getAttempts())));
                d.setLastReason(cut(v.reason(), 2000));
            }
        } else {
            d.setStatus(v.status());
            d.setNextAttemptAt(null);
            d.setLastReason(cut(v.reason(), 2000));
            if (v.parsed() != null) {
                if (v.parsed().cbsReference() != null) d.setCbsReference(cut(v.parsed().cbsReference(), 200));
                d.setRecordsAccepted(v.parsed().recordsAccepted());
                d.setRecordsRejected(v.parsed().recordsRejected());
                d.setErrors(v.parsed().errorsJson());
            }
            if (AWAITING_ACK.equals(v.status()) && p != null && p.ackTimeoutHours() != null
                    && d.getAckOverdueAt() == null) {
                d.setAckOverdueAt(now.plusSeconds(p.ackTimeoutHours() * 3600L));
            }
        }
        d.setUpdatedAt(now);
        deliveries.save(d);
        if (NOTICE_STATES.contains(d.getStatus()) && !d.getStatus().equals(prior)) recordNotice(d, attemptNo);
    }

    // ================================================================== Q4: the asynchronous acknowledgement

    /** The guard-key namespace of an acknowledgement: {@code CBS_ACK/<endpointCode>/<envelope idempotencyKey>}. */
    public static final String ACK_KEY_PREFIX = "CBS_ACK/";

    /**
     * Q4: the CBS's asynchronous acknowledgement through the canonical ingest. The caller must be the endpoint's own
     * {@code ackPrincipal} API client; the raw body is stored as evidence BEFORE anything of it is applied; a replay
     * of the envelope key returns the prior result. Lock order: {@code ingest} (the guard) then {@code cbs-delivery}.
     */
    @SuppressWarnings("unchecked")
    public com.helix.common.ingest.Ingestion.Result ingestAck(byte[] rawBody, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor (the core banking system's API client) is required");
        }
        String who = actor.strip();
        // only an API client delivers an acknowledgement (a person, system.* or AI is refused before anything is kept)
        if (!com.helix.common.actor.PrincipalKind.isApiClient(who)) {
            throw ApiException.forbiddenAutonomy("A CBS acknowledgement is delivered only by the core banking "
                    + "system's API client; '" + who + "' is not an API client");
        }
        if (rawBody == null || rawBody.length == 0) throw ApiException.badRequest("an acknowledgement envelope is required");
        if (rawBody.length > maxAckBytes) {
            throw new ApiException(org.springframework.http.HttpStatus.PAYLOAD_TOO_LARGE, "PAYLOAD_TOO_LARGE: a CBS "
                    + "acknowledgement is at most " + maxAckBytes + " bytes; nothing of this one was kept or applied");
        }
        // the caller must be the acknowledging client of SOME ASYNC endpoint before anything is kept (the record it
        // names is checked again once the envelope is read); an outage keeps and applies nothing
        Map<String, CbsEndpointRegistry.Entry> reg;
        try {
            reg = registry.readStrict();
        } catch (RuntimeException e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY, "The CBS_ENDPOINT records could "
                    + "not be read, so the acknowledgement was not applied: " + UpstreamErrors.reason(e));
        }
        boolean acker = reg.values().stream().anyMatch(en -> en.policy() != null && en.policy().async()
                && who.equals(en.policy().ackPrincipal()));
        if (!acker) {
            throw ApiException.forbiddenAutonomy("'" + who + "' is not the acknowledging client of any ASYNC CBS "
                    + "endpoint; nothing of the acknowledgement was kept or applied");
        }
        // evidence first: the bytes as sent, before anything of them is read; nothing of a quarantined one is applied
        StoredDocument ev = dms.storeAsService("CbsAcknowledgement", who,
                "cbs-ack-" + sha256(rawBody).substring(0, 16) + ".json", "application/json", rawBody, PRINCIPAL);
        String quarantined = dms.notServedBecause(ev.getId());
        if (quarantined != null) {
            audit.system(PRINCIPAL, "CBS_ACK_QUARANTINED", "CbsAcknowledgement", String.valueOf(ev.getId()),
                    "A CBS acknowledgement from " + who + " was quarantined (" + quarantined + "); nothing of it was "
                            + "read or applied", Map.of("deliveredBy", who, "evidenceDocumentId", ev.getId()));
            throw ApiException.conflict("CBS_ACK_QUARANTINED: the acknowledgement was stored as evidence (document "
                    + ev.getId() + ") and quarantined by the document integrity check (" + quarantined
                    + "); nothing of it was read or applied");
        }
        Map<String, Object> env;
        try {
            env = mapper.readValue(rawBody, Map.class);
        } catch (Exception e) {
            throw ApiException.badRequest("the acknowledgement is not a JSON envelope (kept as evidence, document "
                    + ev.getId() + ")");
        }
        if (env == null) throw ApiException.badRequest("an acknowledgement envelope is required");
        Object src = env.get("source");
        if (src != null && !"CORE_BANKING".equals(String.valueOf(src))) {
            throw ApiException.badRequest("a CBS acknowledgement is source CORE_BANKING, not " + src);
        }
        if (!com.helix.common.ingest.Canonical.CbsAcknowledgement.PAYLOAD_VERSION.equals(env.get("payloadVersion"))) {
            throw ApiException.badRequest("payloadVersion must be "
                    + com.helix.common.ingest.Canonical.CbsAcknowledgement.PAYLOAD_VERSION);
        }
        Object envKey = env.get("idempotencyKey");
        if (!(envKey instanceof String ek) || ek.isBlank()) {
            throw ApiException.badRequest("idempotencyKey (the acknowledgement's own key) is required");
        }
        if (!(env.get("payload") instanceof Map<?, ?> rawPayload)) {
            throw ApiException.badRequest("payload is required (a " + ACK_CONTRACT + " object)");
        }
        var prov = com.helix.common.ingest.Ingestion.Provenance.of(com.helix.common.ingest.SourceSystem.CORE_BANKING,
                env.get("vendor") == null ? null : String.valueOf(env.get("vendor")), ek.strip(),
                String.valueOf(env.get("payloadVersion")));
        com.helix.common.ingest.Canonical.CbsAcknowledgement ack =
                ackConnector.map((Map<String, Object>) rawPayload, prov);
        String guardKey = ACK_KEY_PREFIX + ack.endpointCode() + "/" + ek.strip();
        if (guardKey.length() > 200) {
            throw ApiException.badRequest("the acknowledgement key CBS_ACK/<endpointCode>/<idempotencyKey> is "
                    + guardKey.length() + " characters; at most 200 are accepted");
        }
        // the caller: the named endpoint's own acknowledging client, and nobody else (the records read above)
        CbsEndpointRegistry.Entry entry = reg.get(ack.endpointCode());
        CbsEndpointPolicy policy = entry == null ? null : entry.policy();
        if (policy == null || !policy.async() || !who.equals(policy.ackPrincipal())) {
            throw ApiException.forbiddenAutonomy("'" + who + "' is not the acknowledging client of an ASYNC CBS "
                    + "endpoint '" + ack.endpointCode() + "'");
        }
        final Long evidenceId = ev.getId();
        String status = tx.execute(st -> {
            var again = guard.priorIngestion(com.helix.common.ingest.SourceSystem.CORE_BANKING, guardKey);
            if (again.isPresent()) return null;
            String lockKey = deliveries.lockKeyOf(ack.deliveryId()).orElse(null);
            if (lockKey == null || !lockKey.startsWith(ack.endpointCode() + "|")) {
                throw ApiException.notFound("CBS_ACK_UNKNOWN_DELIVERY: no delivery " + ack.deliveryId()
                        + " to CBS endpoint " + ack.endpointCode() + " (the acknowledgement is kept as evidence, "
                        + "document " + evidenceId + "; nothing was applied)");
            }
            keyedLock.lock(LOCK, lockKey);
            CbsDelivery d = deliveries.findById(ack.deliveryId()).orElseThrow();
            if (TERMINAL.contains(d.getStatus())) {
                throw ApiException.conflict("CBS_ACK_ALREADY_TERMINAL: delivery " + d.getId() + " is already "
                        + d.getStatus() + "; the acknowledgement was kept as evidence (document " + evidenceId
                        + ") and not applied");
            }
            // AWAITING_ACK, or still open (PENDING / HELD) after at least one post: an acknowledgement may overtake
            // the mark of its RECEIVED answer, or follow a post that timed out here but reached the CBS. It is applied
            // now, under this lock; the mark that follows leaves the status it set.
            boolean posted = attempts.countByDeliveryId(d.getId()) > 0;
            if (!AWAITING_ACK.equals(d.getStatus())
                    && !((PENDING.equals(d.getStatus()) || HELD.equals(d.getStatus())) && posted)) {
                throw ApiException.conflict("CBS_ACK_NOT_AWAITING: delivery " + d.getId() + " is " + d.getStatus()
                        + " and has never been posted to the CBS; the acknowledgement was kept as evidence (document "
                        + evidenceId + ") and not applied");
            }
            if (!d.getIdempotencyKey().equals(ack.idempotencyKey())) {
                throw ApiException.conflict("CBS_ACK_KEY_MISMATCH: the acknowledgement echoes batch key '"
                        + ack.idempotencyKey() + "', but delivery " + d.getId() + " carried '" + d.getIdempotencyKey()
                        + "'; nothing was applied");
            }
            Integer rc = jdbc.queryForObject("select record_count from export_batches where id = ?", Integer.class,
                    d.getExportBatchId());
            String errorsJson;
            try {
                errorsJson = ack.errors() == null ? null : cut(mapper.writeValueAsString(ack.errors()), 20000);
            } catch (Exception e) {
                errorsJson = null;
            }
            Parsed parsed = new Parsed(ack.status(), ack.cbsReference(), ack.idempotencyKey(), ack.recordsAccepted(),
                    ack.recordsRejected(), errorsJson);
            Instant now = Instant.now();
            String priorStatus = d.getStatus();
            Verdict v = classifyParsed(d, true, rc == null ? 0 : rc, parsed, true);
            // the acknowledgement is the delivery's next row, with its evidence, so the delivery's own read names the
            // answer that decided it (the bytes stay where they were kept, before anything of them was read)
            int ackNo = attempts.maxAttemptNo(d.getId()) + 1;
            applyVerdict(d, policy, v, now, ackNo);
            CbsDeliveryAttempt ar = new CbsDeliveryAttempt();
            ar.setDeliveryId(d.getId());
            ar.setAttemptNo(ackNo);
            ar.setStartedAt(now);
            ar.setFinishedAt(now);
            ar.setEndpointHost(policy.host());
            ar.setHttpStatus(null);
            ar.setOutcome(v.outcome());
            ar.setReason(cut("ACKNOWLEDGEMENT " + guardKey + " from " + who + " (delivery " + priorStatus + "): "
                    + v.reason(), 2000));
            ar.setResponseSha256(sha256(rawBody));
            ar.setEvidenceDocId(evidenceId);
            attempts.save(ar);
            guard.record(com.helix.common.ingest.SourceSystem.CORE_BANKING, guardKey, "CbsDelivery:" + d.getId(),
                    "CBS acknowledgement " + ack.status() + " of delivery " + d.getId() + " -> " + d.getStatus());
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("endpoint", d.getEndpointCode());
            detail.put("idempotencyKey", d.getIdempotencyKey());
            detail.put("ackKey", guardKey);
            detail.put("ackStatus", ack.status());
            detail.put("status", d.getStatus());
            detail.put("deliveredBy", who);
            detail.put("evidenceDocumentId", evidenceId);
            detail.put("priorStatus", priorStatus);
            detail.put("attemptNo", ackNo);
            audit.system(PRINCIPAL, "CBS_ACK_INGESTED", "CbsDelivery", String.valueOf(d.getId()),
                    "CBS acknowledgement " + ack.status() + " of delivery " + d.getId() + " from " + who + ": "
                            + d.getStatus() + " (" + v.reason() + ")", detail);
            if (TERMINAL.contains(d.getStatus())) terminalAudit(d, v.reason());
            return d.getStatus();
        });
        if (status == null) {
            var p2 = guard.priorIngestion(com.helix.common.ingest.SourceSystem.CORE_BANKING, guardKey);
            return com.helix.common.ingest.Ingestion.Result.duplicate(com.helix.common.ingest.SourceSystem.CORE_BANKING,
                    guardKey, p2.map(com.helix.common.ingest.IngestionRecord::getCanonicalRef).orElse(null));
        }
        return com.helix.common.ingest.Ingestion.Result.accepted(com.helix.common.ingest.SourceSystem.CORE_BANKING,
                guardKey, "CbsDelivery:" + ack.deliveryId(), "delivery " + ack.deliveryId() + " is " + status,
                List.of());
    }

    private void terminalAudit(CbsDelivery d, String reason) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("endpoint", d.getEndpointCode());
        detail.put("idempotencyKey", d.getIdempotencyKey());
        detail.put("attempts", d.getAttempts());
        detail.put("status", d.getStatus());
        if (d.getCbsReference() != null) detail.put("cbsReference", d.getCbsReference());
        audit.system(PRINCIPAL, "CBS_DELIVERY_" + d.getStatus(), "CbsDelivery", String.valueOf(d.getId()),
                "Delivery " + d.getId() + " of " + d.getIdempotencyKey() + " to " + d.getEndpointCode() + ": "
                        + d.getStatus() + " — " + reason, detail);
    }

    /**
     * Q6: one CBS_DELIVERY_FAILED notice per failure state reached, dedupe {@code cbs:<id>:<status>:<attemptNo>} — the
     * delivery's RUNNING attempt number, so a requeued delivery that fails again is noticed again.
     */
    private void recordNotice(CbsDelivery d, int attemptNo) {
        LifecycleNoticeService ns = notices.getIfAvailable();
        if (ns == null) return;
        Map<String, Object> vars = new LinkedHashMap<>();
        vars.put("deliveryId", d.getId());
        vars.put("endpoint", d.getEndpointCode());
        vars.put("feed", d.getFeed());
        vars.put("asOf", d.getAsOf());
        vars.put("status", d.getStatus());
        vars.put("attempts", d.getAttempts());
        vars.put("reason", d.getLastReason() == null ? "" : d.getLastReason());
        ns.record(new LifecycleNoticeService.Notice(NOTICE_EVENT, "CbsDelivery", String.valueOf(d.getId()),
                "cbs:" + d.getId() + ":" + d.getStatus() + ":" + attemptNo, null, null, List.of(), vars,
                PRINCIPAL));
    }

    // ================================================================== a person's requeue

    public Map<String, Object> requeue(long id, String actor, String reason) {
        String who = requirePerson(actor, "requeue a CBS delivery");
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("A reason is required to requeue a CBS delivery");
        }
        requireOperate(who);
        String why = cut(reason.strip(), 2000);
        tx.executeWithoutResult(st -> {
            keyedLock.lock(LOCK, deliveries.lockKeyOf(id)
                    .orElseThrow(() -> ApiException.notFound("No CBS delivery " + id)));
            CbsDelivery d = deliveries.findById(id).orElseThrow();
            Instant at = Instant.now();
            // an AWAITING_ACK delivery the CBS has not acknowledged by its deadline is re-posted (same bytes, same
            // Idempotency-Key) on a person's word, never by itself
            boolean overdue = AWAITING_ACK.equals(d.getStatus()) && d.getAckOverdueAt() != null
                    && at.isAfter(d.getAckOverdueAt());
            if (!REQUEUEABLE.contains(d.getStatus()) && !overdue) {
                throw ApiException.conflict("CBS_DELIVERY_NOT_REQUEUEABLE: delivery " + id + " is " + d.getStatus()
                        + (AWAITING_ACK.equals(d.getStatus()) ? " and not yet past its acknowledgement deadline ("
                        + d.getAckOverdueAt() + ")" : "") + "; only a REFUSED, FAILED or ANSWER_QUARANTINED delivery, "
                        + "or an AWAITING_ACK one past its acknowledgement deadline, can be requeued");
            }
            String prior = d.getStatus();
            int priorAttempts = d.getAttempts();
            Instant priorOverdueAt = d.getAckOverdueAt();
            d.setStatus(PENDING);
            d.setAttempts(0);
            d.setNextAttemptAt(null);
            if (overdue) d.setAckOverdueAt(null);   // a fresh RECEIVED answer sets a fresh deadline
            d.setRequeuedBy(who);
            d.setRequeueReason(why);
            d.setLastReason("requeued by " + who + " from " + prior + ": " + why);
            d.setUpdatedAt(at);
            deliveries.save(d);
            Map<String, Object> detail = new LinkedHashMap<>(Map.of("endpoint", d.getEndpointCode(),
                    "idempotencyKey", d.getIdempotencyKey(), "priorStatus", prior, "priorAttempts", priorAttempts,
                    "reason", why));
            if (overdue) detail.put("ackOverdueAt", String.valueOf(priorOverdueAt));
            audit.human(who, "CBS_DELIVERY_REQUEUED", "CbsDelivery", String.valueOf(d.getId()),
                    "Delivery " + d.getId() + " of " + d.getIdempotencyKey() + " to " + d.getEndpointCode()
                            + " requeued from " + prior + ": " + why, detail);
        });
        return view(deliveries.findById(id).orElseThrow(), true);
    }

    // ================================================================== reads

    public List<Map<String, Object>> list(String actor, String status, String endpoint) {
        requireOperate(requireActor(actor));
        List<Map<String, Object>> out = new ArrayList<>();
        for (CbsDelivery d : deliveries.findAllByOrderByIdDesc()) {
            if (status != null && !status.isBlank() && !status.equalsIgnoreCase(d.getStatus())) continue;
            if (endpoint != null && !endpoint.isBlank() && !endpoint.equalsIgnoreCase(d.getEndpointCode())) continue;
            out.add(view(d, false));
        }
        return out;
    }

    public Map<String, Object> get(long id, String actor) {
        requireOperate(requireActor(actor));
        return view(deliveries.findById(id).orElseThrow(() -> ApiException.notFound("No CBS delivery " + id)), true);
    }

    Map<String, Object> view(CbsDelivery d, boolean withAttempts) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", d.getId());
        m.put("endpointCode", d.getEndpointCode());
        m.put("idempotencyKey", d.getIdempotencyKey());
        m.put("exportBatchId", d.getExportBatchId());
        m.put("feed", d.getFeed());
        m.put("asOf", d.getAsOf());
        m.put("payloadSha256", d.getPayloadSha256());
        m.put("status", d.getStatus());
        m.put("attempts", d.getAttempts());
        m.put("nextAttemptAt", d.getNextAttemptAt() == null ? null : d.getNextAttemptAt().toString());
        m.put("lastReason", d.getLastReason());
        m.put("cbsReference", d.getCbsReference());
        m.put("recordsAccepted", d.getRecordsAccepted());
        m.put("recordsRejected", d.getRecordsRejected());
        m.put("errors", d.getErrors());
        m.put("ackOverdueAt", d.getAckOverdueAt() == null ? null : d.getAckOverdueAt().toString());
        m.put("ackOverdue", AWAITING_ACK.equals(d.getStatus()) && d.getAckOverdueAt() != null
                && Instant.now().isAfter(d.getAckOverdueAt()));
        m.put("requeuedBy", d.getRequeuedBy());
        m.put("requeueReason", d.getRequeueReason());
        m.put("createdAt", d.getCreatedAt() == null ? null : d.getCreatedAt().toString());
        m.put("updatedAt", d.getUpdatedAt() == null ? null : d.getUpdatedAt().toString());
        if (withAttempts) {
            List<Map<String, Object>> as = new ArrayList<>();
            List<Long> evidence = new ArrayList<>();
            for (CbsDeliveryAttempt a : attempts.findByDeliveryIdOrderByIdAsc(d.getId())) {
                Map<String, Object> x = new LinkedHashMap<>();
                x.put("attemptNo", a.getAttemptNo());
                x.put("startedAt", a.getStartedAt() == null ? null : a.getStartedAt().toString());
                x.put("finishedAt", a.getFinishedAt() == null ? null : a.getFinishedAt().toString());
                x.put("endpointHost", a.getEndpointHost());
                x.put("httpStatus", a.getHttpStatus());
                x.put("outcome", a.getOutcome());
                x.put("reason", a.getReason());
                x.put("responseSha256", a.getResponseSha256());
                x.put("evidenceDocId", a.getEvidenceDocId());
                if (a.getEvidenceDocId() != null) evidence.add(a.getEvidenceDocId());
                as.add(x);
            }
            m.put("attemptHistory", as);
            m.put("evidenceDocumentIds", evidence);
        }
        return m;
    }

    /**
     * Never a silent drop: every endpoint × subscribed feed for one as-of day with one state — NOT_CONFIGURED,
     * ENDPOINT_INVALID, ENDPOINT_DISABLED, BEFORE_DELIVER_FROM, NOT_GENERATED (no batch that day; the outbox never
     * generates one), NOT_YET_ENQUEUED, or the delivery row's status (an open row of a day before a cut-off that was
     * moved later reads BEFORE_DELIVER_FROM: it is held, never sent). The registry is read strictly (502).
     */
    public Map<String, Object> coverage(String actor, String asOfParam) {
        requireOperate(requireActor(actor));
        LocalDate asOf;
        try {
            asOf = asOfParam == null || asOfParam.isBlank() ? LocalDate.now() : LocalDate.parse(asOfParam.strip());
        } catch (Exception e) {
            throw ApiException.badRequest("asOf must be a date (YYYY-MM-DD)");
        }
        Map<String, CbsEndpointRegistry.Entry> reg;
        try {
            reg = registry.readStrict();
        } catch (PortfolioUpstreamClient.UpstreamUnavailable e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "CBS_REGISTRY_UNAVAILABLE: the CBS_ENDPOINT records could not be read (" + e.reason()
                            + "); coverage is not stated");
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("asOf", asOf.toString());
        List<Map<String, Object>> lines = new ArrayList<>();
        if (reg.isEmpty()) {
            out.put("state", "NOT_CONFIGURED");
            for (String f : CbsEndpointPolicy.FEEDS) lines.add(line(null, f, "NOT_CONFIGURED",
                    "no approved CBS_ENDPOINT record is in force; nothing is delivered", null));
            out.put("lines", lines);
            return out;
        }
        out.put("state", "CONFIGURED");
        for (CbsEndpointRegistry.Entry e : reg.values()) {
            CbsEndpointPolicy p = e.policy();
            if (p == null) {
                lines.add(line(e.code(), null, "ENDPOINT_INVALID", e.problems() != null
                        && e.problems().startsWith(CbsEndpointRegistry.RECORD_AMBIGUOUS) ? e.problems()
                        : "the record fails its schema: " + e.problems(), null));
                continue;
            }
            for (String feed : p.feeds()) {
                String key = feed + ":" + asOf;
                CbsDelivery d = deliveries.findByEndpointCodeAndIdempotencyKey(p.code(), key).orElse(null);
                if (d != null && (PENDING.equals(d.getStatus()) || HELD.equals(d.getStatus()))
                        && asOf.isBefore(p.deliverFromAsOf())) {
                    // a row queued before the cut-off moved later: the claim holds it (BEFORE_DELIVER_FROM), never sends it
                    lines.add(line(p.code(), feed, "BEFORE_DELIVER_FROM", "the endpoint receives batches from "
                            + p.deliverFromAsOf() + "; delivery " + d.getId() + " of this day is " + d.getStatus()
                            + " and is not sent", view(d, false)));
                } else if (d != null) {
                    lines.add(line(p.code(), feed, d.getStatus(), d.getLastReason(), view(d, false)));
                } else if (!p.enabled()) {
                    lines.add(line(p.code(), feed, "ENDPOINT_DISABLED", "the record is not enabled", null));
                } else if (asOf.isBefore(p.deliverFromAsOf())) {
                    lines.add(line(p.code(), feed, "BEFORE_DELIVER_FROM", "the endpoint receives batches from "
                            + p.deliverFromAsOf(), null));
                } else {
                    Integer n = jdbc.queryForObject("select count(*) from export_batches where idempotency_key = ?",
                            Integer.class, key);
                    lines.add(n == null || n == 0
                            ? line(p.code(), feed, "NOT_GENERATED", "no " + feed + " batch exists for " + asOf
                                    + "; the outbox never generates one", null)
                            : line(p.code(), feed, "NOT_YET_ENQUEUED", "the batch exists and is queued on the next "
                                    + "pass", null));
                }
            }
        }
        out.put("lines", lines);
        return out;
    }

    private static Map<String, Object> line(String endpoint, String feed, String state, String reason,
                                            Map<String, Object> delivery) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("endpoint", endpoint);
        m.put("feed", feed);
        m.put("state", state);
        m.put("reason", reason);
        if (delivery != null) {
            m.put("deliveryId", delivery.get("id"));
            m.put("ackOverdue", delivery.get("ackOverdue"));
        }
        return m;
    }

    // ================================================================== gates + helpers

    private static String requireActor(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to read CBS deliveries");
        }
        return actor.strip();
    }

    private void requireOperate(String actor) {
        ActorDirectory d = directory.getIfAvailable();
        if (d != null) d.require(actor, ProtectedAction.CBS_DELIVERY_OPERATE);
    }

    private String requirePerson(String actor, String what) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to " + what);
        }
        String a = actor.strip();
        ActorDirectory d = directory.getIfAvailable();
        PrincipalKind kind = d == null ? PrincipalKind.byName(a) : d.principalKind(a);
        if (d == null && kind == null) kind = PrincipalKind.HUMAN;
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("Only a named person may " + what + "; '" + a + "' is "
                    + (kind == null ? "an identity the directory could not resolve" : "a " + kind + " principal"));
        }
        return a;
    }

    public static String sha256(byte[] b) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    static String cut(String s, int n) {
        return s == null || s.length() <= n ? s : s.substring(0, n - 1) + "…";
    }
}
