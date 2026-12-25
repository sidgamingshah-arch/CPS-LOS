package com.helix.decision.filing;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.filing.FilingEndpointPolicy;
import com.helix.common.llm.LlmEgressPolicy;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.web.UpstreamErrors;
import com.helix.common.workflow.TaskClient;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.net.ConnectException;
import java.net.URI;
import java.net.http.HttpTimeoutException;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

import static com.helix.decision.filing.ChargeFilings.*;

/**
 * U4 lane a: the charge filing outbox — Theme Q's CBS delivery mechanics (portfolio {@code cbs/}), copied for one
 * filing per row. A pass reads the {@code FILING_ENDPOINT} records strictly, closes stray IN_FLIGHT rows, claims every
 * due QUEUED / PENDING / HELD filing (lock first, row re-read, endpoint resolved and PINNED at the first post, egress
 * checked on the FILING channel, payload re-hashed, the attempt row written IN_FLIGHT with a lease), posts the pinned
 * bytes with no transaction open, stores every answer in the DMS and checks it for quarantine BEFORE parsing it, and
 * marks the outcome without ever overwriting a status set meanwhile or an OUTCOME_UNKNOWN row (a late answer is kept
 * and surfaced, never applied). Then the deadline pass: owed work items are mirrored and a charge past its stated due
 * date without a registration records ONE overdue notice. Nothing here writes a collateral, a perfection step, a
 * decision, a limit or a figure of record.
 */
@Service
public class ChargeFilingOutbox {

    private static final Logger log = LoggerFactory.getLogger(ChargeFilingOutbox.class);

    /** The phrase the closer's OUTCOME_UNKNOWN reason carries, so a late answer on that row names the right cause. */
    static final String CLOSER_MARK = "filing was decided meanwhile";
    static final Pattern ERROR_CODE = Pattern.compile("[A-Z0-9_]{1,60}");
    static final Pattern REGISTRY_REFERENCE = Pattern.compile("[A-Za-z0-9._/:-]{1,200}");
    private static final java.util.regex.Pattern STATUS_WORD = java.util.regex.Pattern.compile("[A-Z_]{1,30}");

    private final ChargeFilingRepository filings;
    private final ChargeFilingAttemptRepository attempts;
    private final FilingEndpointRegistry registry;
    private final ChargeFilingHttp http;
    private final LlmEgressPolicy egress;
    private final DocumentStoreService dms;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final ObjectMapper mapper;
    private final ObjectProvider<LifecycleNoticeService> notices;
    private final ObjectProvider<TaskClient> tasks;
    private final TransactionTemplate tx;
    private final int maxPerPass;
    private final int maxAnswerBytes;

    public ChargeFilingOutbox(ChargeFilingRepository filings, ChargeFilingAttemptRepository attempts,
                              FilingEndpointRegistry registry, ChargeFilingHttp http, LlmEgressPolicy egress,
                              DocumentStoreService dms, AuditService audit, KeyedLock keyedLock, ObjectMapper mapper,
                              ObjectProvider<LifecycleNoticeService> notices, ObjectProvider<TaskClient> tasks,
                              PlatformTransactionManager txm,
                              @Value("${helix.decision.charge-filing.max-per-pass:20}") int maxPerPass,
                              @Value("${helix.decision.charge-filing.max-answer-bytes:262144}") int maxAnswerBytes) {
        this.filings = filings;
        this.attempts = attempts;
        this.registry = registry;
        this.http = http;
        this.egress = egress;
        this.dms = dms;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.mapper = mapper;
        this.notices = notices;
        this.tasks = tasks;
        this.tx = new TransactionTemplate(txm);
        this.maxPerPass = Math.max(1, maxPerPass);
        this.maxAnswerBytes = Math.max(1024, maxAnswerBytes);
    }

    // ================================================================== the sweep's gate

    /**
     * True while any filing is claimable, any attempt is IN_FLIGHT, any work item is owed, or any charge's latest
     * unregistered filing is past its due date with no overdue notice yet. A deployment that files nothing is silent.
     */
    public boolean hasWork() {
        try {
            if (!filings.findByStatusInOrderByIdAsc(CLAIMABLE).isEmpty()) return true;
            if (attempts.existsByOutcome(IN_FLIGHT)) return true;
            if (!filings.findByDueDateIsNotNullAndTaskMirroredAtIsNullOrderByIdAsc().isEmpty()) return true;
            LocalDate today = LocalDate.now();
            for (ChargeFiling f : filings.findByDueDateIsNotNullAndOverdueNoticedAtIsNullAndStatusNotOrderByIdAsc(
                    REGISTERED)) {
                if (overdueOwed(f, today)) return true;
            }
            return false;
        } catch (RuntimeException e) {
            return true;   // the pass itself reports what it could not read
        }
    }

    // ================================================================== one pass

    /** One full pass: registry, closer, claims (bounded), then the deadline pass. Never throws. */
    public Map<String, Object> runOnce(String actor) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("triggeredBy", actor);
        Map<String, FilingEndpointRegistry.Entry> reg = null;
        try {
            reg = registry.readStrict();
        } catch (RuntimeException e) {
            String why = e instanceof ChargeFilingReads.Unavailable u ? u.reason()
                    : UpstreamErrors.reason("config-service", e);
            log.warn("FILING_ENDPOINT records unreadable ({}); nothing sent this pass", why);
            audit.system(PRINCIPAL, "CHARGE_FILING_REGISTRY_UNAVAILABLE", SUBJECT, "registry",
                    "The FILING_ENDPOINT records could not be read (" + why + "). Nothing was sent and no filing "
                            + "changed this pass.", Map.of("reason", why, "triggeredBy", String.valueOf(actor)));
            out.put("registryRead", false);
            out.put("reason", "FILING_ENDPOINT could not be read: " + why + ". Nothing was sent.");
        }
        if (reg != null) {
            out.put("registryRead", true);
            out.put("endpoints", new ArrayList<>(reg.keySet()));
            List<String> closed = closeDecidedInFlight();
            if (!closed.isEmpty()) out.put("inFlightClosed", closed);
            List<Map<String, Object>> results = new ArrayList<>();
            int posted = 0;
            Instant now = Instant.now();
            for (ChargeFiling f : filings.findByStatusInOrderByIdAsc(CLAIMABLE)) {
                if (f.getNextAttemptAt() != null && f.getNextAttemptAt().isAfter(now)) continue;
                if (posted >= maxPerPass) {
                    out.put("capped", true);
                    break;
                }
                try {
                    Map<String, Object> r = attempt(f.getId(), reg);
                    if (Boolean.TRUE.equals(r.get("posted"))) posted++;
                    results.add(r);
                } catch (RuntimeException e) {
                    log.warn("charge filing {} attempt failed unexpectedly ({})", f.getReference(), e.toString());
                    results.add(Map.of("reference", f.getReference(), "error", String.valueOf(e.getMessage())));
                }
            }
            out.put("posted", posted);
            out.put("maxPerPass", maxPerPass);
            out.put("results", results);
        }
        out.put("deadlines", deadlinePass());
        return out;
    }

    // ================================================================== the IN_FLIGHT closer

    /**
     * An IN_FLIGHT post of a filing that is no longer claimable (decided meanwhile) whose mark never came: no claim
     * will see it again, so the pass records it OUTCOME_UNKNOWN once the longest possible lease has passed since its
     * claim. The filing's status is never touched.
     */
    private List<String> closeDecidedInFlight() {
        List<String> out = new ArrayList<>();
        for (ChargeFilingAttempt open : attempts.findByOutcomeOrderByIdAsc(IN_FLIGHT)) {
            try {
                String closed = tx.execute(st -> closeDecidedInFlight(open.getId(), open.getFilingId()));
                if (closed != null) out.add(closed);
            } catch (RuntimeException e) {
                log.warn("charge filing {} attempt {}: its IN_FLIGHT row could not be closed ({})", open.getFilingId(),
                        open.getAttemptNo(), e.toString());
            }
        }
        return out;
    }

    private String closeDecidedInFlight(long attemptId, long filingId) {
        String lockKey = filings.lockKeyOf(filingId).orElse(null);
        if (lockKey == null) return null;
        keyedLock.lock(LOCK, lockKey);
        ChargeFiling f = filings.findById(filingId).orElse(null);
        if (f == null || CLAIMABLE.contains(f.getStatus())) return null;   // the claim's to close, after the lease
        ChargeFilingAttempt a = attempts.findById(attemptId).orElse(null);
        if (a == null || !IN_FLIGHT.equals(a.getOutcome())) return null;
        Instant now = Instant.now();
        if (a.getStartedAt() != null && a.getStartedAt().plusMillis(LONGEST_LEASE_MS).isAfter(now)) return null;
        a.setFinishedAt(now);
        a.setOutcome(OUTCOME_UNKNOWN);
        a.setReason(cut("OUTCOME_UNKNOWN: attempt " + a.getAttemptNo() + " was posted but its answer was never "
                + "recorded, and the " + CLOSER_MARK + " (" + f.getStatus() + "); recorded once the longest possible "
                + "lease had passed. The filing's status stands; the registry may have received this post"
                + storedAnswerNote(a), 2000));
        attempts.save(a);
        attemptAudit(f, a, f.getStatus(), true);
        return f.getReference();
    }

    // ================================================================== one attempt

    private record Claim(long filingId, String reference, int attemptNo, long attemptId, String url, String host,
                         int timeoutMs, byte[] body, Map<String, String> headers, FilingEndpointPolicy policy) {
    }

    /** Claim → post (no transaction) → mark. */
    Map<String, Object> attempt(long filingId, Map<String, FilingEndpointRegistry.Entry> reg) {
        Map<String, Object> out = new LinkedHashMap<>();
        Object claimed = tx.execute(st -> claim(filingId, reg));
        if (!(claimed instanceof Claim c)) {
            out.put("filingId", filingId);
            out.put("posted", false);
            out.put("status", claimed);
            return out;
        }
        out.put("reference", c.reference());
        int status = -1;
        byte[] body = new byte[0];
        boolean truncated = false;
        String transportFailure = null;
        try {
            ChargeFilingHttp.Answer a = http.post(c.url(), c.body(), c.timeoutMs(), c.headers(), maxAnswerBytes);
            status = a.status();
            body = a.body();
            truncated = a.truncated();
        } catch (HttpTimeoutException e) {
            transportFailure = "TIMEOUT: the registry did not answer within " + c.timeoutMs() + " ms";
        } catch (ConnectException e) {
            transportFailure = "CONNECTION_FAILED: the registry could not be reached (" + UpstreamErrors.reason(e) + ")";
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            transportFailure = "INTERRUPTED: the post was interrupted";
        } catch (Exception e) {
            transportFailure = "CONNECTION_FAILED: " + UpstreamErrors.reason("the registry", e);
        }
        Long evidenceId = null;
        String quarantined = null;
        String responseSha = body.length == 0 ? null : sha256(body);
        if (body.length > 0) {
            // E1: the answer is evidence BEFORE anything of it is read
            try {
                StoredDocument ev = dms.storeAsService(SUBJECT, c.reference(), "charge-filing-answer-" + c.reference()
                        + "-" + c.attemptNo() + (truncated ? "-truncated" : "") + ".json", "application/json", body,
                        PRINCIPAL);
                evidenceId = ev.getId();
                quarantined = dms.notServedBecause(ev.getId());
            } catch (RuntimeException e) {
                transportFailure = "EVIDENCE_NOT_STORED: the answer could not be stored as evidence ("
                        + UpstreamErrors.reason(e) + "); nothing of it was read";
                status = -1;
            }
        }
        final int fStatus = status;
        final byte[] fBody = body;
        final boolean fTruncated = truncated;
        final String fFailure = transportFailure;
        final Long fEvidence = evidenceId;
        final String fQuarantined = quarantined;
        String result;
        try {
            result = tx.execute(st -> mark(c, fStatus, fBody, fTruncated, fFailure, fEvidence, fQuarantined,
                    responseSha));
        } catch (RuntimeException e) {
            if (fEvidence != null) linkStoredAnswer(c, fStatus, fEvidence, responseSha);
            throw e;
        }
        out.put("posted", true);
        out.put("httpStatus", status < 0 ? null : status);
        out.put("status", result);
        return out;
    }

    /** Best effort after a failed mark: the stored answer is named on the attempt row, never applied. */
    private void linkStoredAnswer(Claim c, int httpStatus, Long evidenceId, String responseSha) {
        try {
            tx.executeWithoutResult(st -> {
                keyedLock.lock(LOCK, filings.lockKeyOf(c.filingId()).orElseThrow());
                ChargeFilingAttempt a = attempts.findById(c.attemptId()).orElseThrow();
                if (a.getEvidenceDocId() != null) return;
                if (!IN_FLIGHT.equals(a.getOutcome())) {
                    a.setReason(cut(a.getReason() + "; stored answer (document " + evidenceId + "), never applied",
                            2000));
                } else {
                    a.setEvidenceDocId(evidenceId);
                    a.setResponseSha256(responseSha);
                    a.setHttpStatus(httpStatus < 0 ? null : httpStatus);
                }
                attempts.save(a);
            });
        } catch (RuntimeException e) {
            log.warn("charge filing {} attempt {}: the mark failed and the stored answer (document {}) could not be "
                    + "linked to the attempt row ({})", c.reference(), c.attemptNo(), evidenceId, e.toString());
        }
    }

    /** Why a filing cannot be sent to an endpoint now, or null; and the endpoint it goes to. */
    private record Resolution(FilingEndpointPolicy policy, String held, boolean egressRefused) {
    }

    /**
     * The endpoint of one filing (Decision D16): the PINNED code once it has been posted, else the one valid record
     * covering (registry kind, jurisdiction). A record that fails its schema or is ambiguous and still says it covers
     * the filing holds it (never routed around); two valid records covering it hold it ENDPOINT_AMBIGUOUS.
     */
    private Resolution resolve(ChargeFiling f, Map<String, FilingEndpointRegistry.Entry> reg) {
        FilingEndpointRegistry.Entry e;
        if (f.getEndpointCode() != null) {
            e = reg.get(f.getEndpointCode());
            if (e == null) {
                return new Resolution(null, "NO_ENDPOINT: the FILING_ENDPOINT record '" + f.getEndpointCode()
                        + "' this filing was first posted to is no longer in force; it is sent to no other endpoint",
                        false);
            }
        } else {
            List<FilingEndpointRegistry.Entry> hits = new ArrayList<>();
            for (FilingEndpointRegistry.Entry x : reg.values()) {
                if (x.mayCover(f.getRegistryKind(), f.getJurisdiction())) hits.add(x);
            }
            if (hits.isEmpty()) {
                return new Resolution(null, "NO_ENDPOINT: no approved FILING_ENDPOINT record covers the "
                        + f.getRegistryKind() + " in " + f.getJurisdiction(), false);
            }
            List<String> broken = new ArrayList<>();
            for (FilingEndpointRegistry.Entry x : hits) if (!x.valid()) broken.add(x.code());
            if (hits.size() > 1 && broken.isEmpty()) {
                List<String> codes = new ArrayList<>();
                for (FilingEndpointRegistry.Entry x : hits) codes.add(x.code());
                return new Resolution(null, "ENDPOINT_AMBIGUOUS: " + hits.size() + " FILING_ENDPOINT records cover the "
                        + f.getRegistryKind() + " in " + f.getJurisdiction() + " ("
                        + com.helix.common.web.HumanText.list(codes) + "); none of them is chosen", false);
            }
            e = broken.isEmpty() ? hits.get(0) : reg.get(broken.get(0));
        }
        if (e.ambiguous()) return new Resolution(null, e.problems(), false);
        if (!e.valid()) {
            return new Resolution(null, "RECORD_INVALID: the FILING_ENDPOINT record '" + e.code()
                    + "' fails its schema (" + e.problems() + ")", false);
        }
        FilingEndpointPolicy p = e.policy();
        if (!p.enabled()) {
            return new Resolution(null, "ENDPOINT_DISABLED: the FILING_ENDPOINT record '" + p.code()
                    + "' is not enabled", false);
        }
        if (!p.covers(f.getRegistryKind(), f.getJurisdiction(), f.getFilingKind())) {
            return new Resolution(null, "FILING_KIND_NOT_SUBSCRIBED: the FILING_ENDPOINT record '" + p.code()
                    + "' does not carry " + f.getFilingKind() + " filings with the " + f.getRegistryKind() + " in "
                    + f.getJurisdiction(), false);
        }
        String endpointHost = LlmEgressPolicy.normalise(URI.create(p.endpoint()).getHost());
        if (!p.host().equals(endpointHost)) {
            return new Resolution(null, "HOST_MISMATCH: the endpoint's host '" + endpointHost
                    + "' is not the record's host '" + p.host() + "'", false);
        }
        LlmEgressPolicy.Decision dec = egress.check(LlmEgressPolicy.Channel.FILING, p.endpoint());
        if (!dec.allowed()) return new Resolution(null, "FILING_EGRESS_REFUSED: " + dec.reason(), true);
        return new Resolution(p, null, false);
    }

    /** In a short transaction: lock first, re-read, decide HELD / PAYLOAD_CHANGED / FAILED, or lease and build. */
    private Object claim(long filingId, Map<String, FilingEndpointRegistry.Entry> reg) {
        String lockKey = filings.lockKeyOf(filingId).orElse(null);
        if (lockKey == null) return "GONE";
        keyedLock.lock(LOCK, lockKey);
        ChargeFiling f = filings.findById(filingId).orElse(null);
        if (f == null) return "GONE";
        if (!CLAIMABLE.contains(f.getStatus())) return f.getStatus();
        Instant now = Instant.now();
        if (f.getNextAttemptAt() != null && f.getNextAttemptAt().isAfter(now)) return "NOT_DUE";

        // a post recorded IN_FLIGHT whose lease has expired was sent but never marked: OUTCOME_UNKNOWN first
        for (ChargeFilingAttempt a : attempts.findByFilingIdAndOutcomeOrderByIdAsc(f.getId(), IN_FLIGHT)) {
            a.setFinishedAt(now);
            a.setOutcome(OUTCOME_UNKNOWN);
            a.setReason(cut("OUTCOME_UNKNOWN: attempt " + a.getAttemptNo() + " was posted but its answer was never "
                    + "recorded (its lease expired first: the instance stopped, or its mark failed); the registry may "
                    + "have received it" + storedAnswerNote(a), 2000));
            attempts.save(a);
            attemptAudit(f, a, f.getStatus(), false);
        }

        Resolution r = resolve(f, reg);
        if (r.held() == null) {
            // the payload must still be served and still hash to its pin before any byte leaves
            String notServed = dms.notServedBecause(f.getPayloadDocId());
            byte[] body = null;
            if (notServed == null) {
                try {
                    body = dms.retrieveInternal(f.getPayloadDocId()).content();
                } catch (RuntimeException e) {
                    notServed = "the payload document could not be read (" + UpstreamErrors.reason(e) + ")";
                }
            }
            if (notServed != null) {
                r = new Resolution(null, "PAYLOAD_NOT_SERVED: the filing's payload document "
                        + f.getPayloadDocId() + " is not served (" + notServed + "); nothing was sent", false);
            } else {
                String sha = sha256(body);
                if (!sha.equals(f.getPayloadSha256())) {
                    String why = "PAYLOAD_CHANGED: the payload document no longer matches the pinned sha256 "
                            + f.getPayloadSha256() + " (now " + sha + "); nothing was sent, and a corrected filing is a "
                            + "new one";
                    f.setStatus(PAYLOAD_CHANGED);
                    f.setLiveKey(null);
                    f.setLastReason(why);
                    f.setNextAttemptAt(null);
                    f.setUpdatedAt(now);
                    filings.save(f);
                    terminalAudit(f, why);
                    recordFailedNotice(f);
                    return PAYLOAD_CHANGED;
                }
                return lease(f, r.policy(), body, sha, now);
            }
        }
        boolean changed = !HELD.equals(f.getStatus()) || !r.held().equals(f.getLastReason());
        f.setStatus(HELD);
        f.setLastReason(cut(r.held(), 2000));
        f.setNextAttemptAt(null);
        f.setUpdatedAt(now);
        filings.save(f);
        if (changed) {
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("reference", f.getReference());
            detail.put("registryKind", f.getRegistryKind());
            detail.put("endpoint", f.getEndpointCode() == null ? "not pinned" : f.getEndpointCode());
            detail.put("reason", r.held());
            audit.system(PRINCIPAL, r.egressRefused() ? "CHARGE_FILING_EGRESS_REFUSED" : "CHARGE_FILING_HELD", SUBJECT,
                    f.getReference(), "Charge filing " + f.getReference() + " is held; nothing was sent: " + r.held(),
                    detail);
        }
        return HELD;
    }

    private Object lease(ChargeFiling f, FilingEndpointPolicy p, byte[] body, String sha, Instant now) {
        ChargeFilingAttempt unknown = f.getAttempts() >= p.maxAttempts() ? lastOutcomeUnknown(f.getId()) : null;
        if (f.getAttempts() >= p.maxAttempts()) {
            // the last allowed attempt is spent (its answer lost, or already failed): FAILED, never a post beyond it
            String lateAnswer = unknown == null ? null : lateAnswerOf(unknown);
            String why = (unknown == null ? "MAX_ATTEMPTS: " + f.getAttempts() + " attempt(s) were made"
                    : "OUTCOME_UNKNOWN: the answer to attempt " + unknown.getAttemptNo() + " was never recorded"
                    + (lateAnswer == null ? "" : " before its lease expired (its late answer, " + lateAnswer
                    + ", is kept on the attempt row and was not applied; a person may requeue the filing)"))
                    + " — FAILED after " + f.getAttempts() + " attempt(s) (maxAttempts " + p.maxAttempts() + ")";
            f.setStatus(FAILED);
            f.setNextAttemptAt(null);
            f.setLastReason(cut(why, 2000));
            f.setUpdatedAt(now);
            filings.save(f);
            terminalAudit(f, why);
            recordFailedNotice(f);
            return FAILED;
        }
        if (f.getEndpointCode() == null) f.setEndpointCode(p.code());   // pinned at the first post (D16)
        int attemptNo = attempts.maxAttemptNo(f.getId()) + 1;
        f.setStatus(PENDING);
        f.setAttempts(f.getAttempts() + 1);
        f.setNextAttemptAt(now.plusMillis(p.timeoutMs() + 60_000L));   // the lease
        f.setUpdatedAt(now);
        filings.save(f);
        ChargeFilingAttempt inFlight = new ChargeFilingAttempt();
        inFlight.setFilingId(f.getId());
        inFlight.setAttemptNo(attemptNo);
        inFlight.setStartedAt(now);
        inFlight.setEndpointHost(p.host());
        inFlight.setOutcome(IN_FLIGHT);
        inFlight.setReason("IN_FLIGHT: posted; the outcome is written when the registry's answer is recorded");
        inFlight = attempts.save(inFlight);
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put("Idempotency-Key", f.getReference());   // the SAME on every attempt and requeue (D10)
        headers.put("X-Helix-Contract", CONTRACT);
        headers.put("X-Helix-Payload-Sha256", sha);
        headers.put("X-Helix-Endpoint", p.code());
        headers.put("X-Helix-Filing-Reference", f.getReference());
        return new Claim(f.getId(), f.getReference(), attemptNo, inFlight.getId(), p.endpoint(), p.host(),
                p.timeoutMs(), body, headers, p);
    }

    private ChargeFilingAttempt lastOutcomeUnknown(long filingId) {
        List<ChargeFilingAttempt> rows = attempts.findByFilingIdOrderByIdAsc(filingId);
        ChargeFilingAttempt last = rows.isEmpty() ? null : rows.get(rows.size() - 1);
        return last != null && OUTCOME_UNKNOWN.equals(last.getOutcome()) ? last : null;
    }

    private static String storedAnswerNote(ChargeFilingAttempt a) {
        if (a.getEvidenceDocId() == null) return "";
        return "; an answer" + (a.getHttpStatus() == null ? "" : " (HTTP " + a.getHttpStatus() + ")") + " was stored as "
                + "evidence (document " + a.getEvidenceDocId() + ") but never applied, since the mark that records it "
                + "failed";
    }

    /**
     * In a short transaction: classify the answer, apply the status table, write the outcome on the attempt's row.
     * The row is re-read under the lock: a status set meanwhile is never overwritten, nor an OUTCOME_UNKNOWN outcome
     * (the late answer goes on the row as {@link ChargeFilings#LATE_ANSWER}, and a decisive one is audited).
     */
    private String mark(Claim c, int httpStatus, byte[] body, boolean truncated, String transportFailure,
                        Long evidenceId, String quarantined, String responseSha) {
        keyedLock.lock(LOCK, filings.lockKeyOf(c.filingId()).orElseThrow());
        ChargeFiling f = filings.findById(c.filingId()).orElseThrow();
        ChargeFilingAttempt a = attempts.findById(c.attemptId()).orElseThrow();
        boolean late = !IN_FLIGHT.equals(a.getOutcome());
        boolean decided = !late && !PENDING.equals(f.getStatus());
        Instant now = Instant.now();
        Verdict v;
        if (transportFailure != null) {
            v = Verdict.retry(transportFailure);
        } else if (quarantined != null) {
            v = new Verdict(ANSWER_QUARANTINED, "ANSWER_QUARANTINED: the registry's answer was stored as evidence and "
                    + "quarantined by the document integrity check (" + quarantined + "); nothing of it was read",
                    null);
        } else if (httpStatus >= 300 && httpStatus < 400) {
            v = new Verdict(REFUSED, "FILING_REDIRECT_NOT_FOLLOWED: the registry answered " + httpStatus
                    + " (a redirect); redirects are never followed, nothing was re-sent", null);
        } else if (httpStatus >= 400 && httpStatus < 500) {
            v = new Verdict(REFUSED, "HTTP_" + httpStatus + ": the registry refused the filing (" + httpStatus
                    + "); it is not re-sent until a person requeues it", null);
        } else if (httpStatus >= 500 || httpStatus < 200) {
            v = Verdict.retry("HTTP_" + httpStatus + ": the registry answered " + httpStatus);
        } else if (truncated) {
            v = Verdict.retry("ANSWER_TOO_LARGE: the registry's answer is larger than " + maxAnswerBytes
                    + " bytes; only its first bytes were kept as evidence and nothing of it was read");
        } else {
            v = classify(f, body);
        }
        String outcome = v.status() == null ? "RETRY" : v.status();
        String rowReason = v.reason();
        String rowOutcome = outcome;
        if (late) {
            rowOutcome = a.getOutcome();
            boolean byCloser = a.getReason() != null && a.getReason().contains(CLOSER_MARK);
            rowReason = LATE_ANSWER + " " + outcome + ": attempt " + c.attemptNo() + "'s post returned "
                    + (byCloser ? "after the longest possible lease, when it had already been recorded "
                    + a.getOutcome() : "after its lease expired, when a later claim had already recorded it "
                    + a.getOutcome()) + "; that outcome stands and the filing (" + f.getStatus() + ") was not "
                    + "changed: " + lateRemedy(f) + ". What came back: " + v.reason();
        } else if (decided) {
            rowReason = "the filing had already been decided (" + f.getStatus() + "); this answer did not change it: "
                    + v.reason();
        } else {
            applyVerdict(f, c.policy(), v, now);
        }
        a.setFinishedAt(now);
        a.setEndpointHost(c.host());
        a.setHttpStatus(httpStatus < 0 ? null : httpStatus);
        a.setOutcome(rowOutcome);
        a.setReason(cut(rowReason, 2000));
        a.setResponseSha256(responseSha);
        a.setEvidenceDocId(evidenceId);
        attempts.save(a);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("reference", f.getReference());
        detail.put("endpoint", f.getEndpointCode());
        detail.put("attemptNo", c.attemptNo());
        detail.put("httpStatus", httpStatus < 0 ? "none" : httpStatus);
        detail.put("outcome", rowOutcome);
        if (late) detail.put("lateAnswer", outcome);
        detail.put("status", f.getStatus());
        if (evidenceId != null) detail.put("evidenceDocumentId", evidenceId);
        if (late || decided) detail.put("statusUnchanged", true);
        audit.system(PRINCIPAL, "CHARGE_FILING_ATTEMPTED", SUBJECT, f.getReference(), "Charge filing "
                + f.getReference() + " attempt " + c.attemptNo() + " to " + f.getEndpointCode() + ": " + f.getStatus()
                + " (" + rowReason + ")", detail);
        if (late && DECISIVE_ANSWERS.contains(outcome)) {
            Map<String, Object> ld = new LinkedHashMap<>();
            ld.put("reference", f.getReference());
            ld.put("endpoint", f.getEndpointCode());
            ld.put("attemptNo", c.attemptNo());
            ld.put("answer", outcome);
            ld.put("status", f.getStatus());
            if (evidenceId != null) ld.put("evidenceDocumentId", evidenceId);
            ld.put("statusUnchanged", true);
            audit.system(PRINCIPAL, "CHARGE_FILING_LATE_ANSWER", SUBJECT, f.getReference(), "Charge filing "
                    + f.getReference() + " attempt " + c.attemptNo() + ": the registry answered " + outcome
                    + " after the attempt was recorded " + rowOutcome + "; the answer is kept on the attempt row and "
                    + "was not applied (the filing stays " + f.getStatus() + "): " + lateRemedy(f), ld);
        }
        return f.getStatus();
    }

    private static String lateRemedy(ChargeFiling f) {
        if (REQUEUEABLE.contains(f.getStatus())) {
            return "a person reviews the answer and may requeue the filing (the same key and bytes; the registry "
                    + "de-duplicates on its Idempotency-Key)";
        }
        if (CLAIMABLE.contains(f.getStatus())) {
            return "the next claim posts again with the same Idempotency-Key, or records the filing FAILED if this was "
                    + "its last allowed attempt";
        }
        return "its status stands";
    }

    /** What one answer means. {@code status} null = retryable (PENDING with backoff, FAILED after maxAttempts). */
    record Verdict(String status, String reason, Parsed parsed) {
        static Verdict retry(String reason) {
            return new Verdict(null, reason, null);
        }
    }

    /** A readable {@code helix.charge-filing.ack/1} answer: codes and references only, never message text. */
    record Parsed(String contract, String filingKey, String status, String registryReference, String registeredOn,
                  List<String> errorCodes, int uncodedErrors) {
    }

    Parsed parse(byte[] body) {
        try {
            JsonNode n = mapper.readTree(body);
            if (n == null || !n.isObject() || !n.path("status").isTextual()) return null;
            List<String> codes = new ArrayList<>();
            int uncoded = 0;
            JsonNode errs = n.get("errors");
            if (errs != null && errs.isArray()) {
                for (JsonNode e : errs) {
                    String code = e.path("code").isTextual() ? e.path("code").asText().strip() : null;
                    if (code != null && ERROR_CODE.matcher(code).matches()) {
                        if (!codes.contains(code)) codes.add(code);
                    } else {
                        uncoded++;
                    }
                }
            }
            return new Parsed(n.path("contract").isTextual() ? n.path("contract").asText() : null,
                    n.path("filingKey").isTextual() ? n.path("filingKey").asText() : null,
                    n.path("status").asText().toUpperCase(Locale.ROOT),
                    n.path("registryReference").isTextual() ? n.path("registryReference").asText().strip() : null,
                    n.path("registeredOn").isTextual() ? n.path("registeredOn").asText().strip() : null,
                    codes, uncoded);
        } catch (Exception e) {
            return null;
        }
    }

    private Verdict classify(ChargeFiling f, byte[] body) {
        Parsed a = parse(body);
        if (a == null || !ACK_CONTRACT.equals(a.contract())) {
            return Verdict.retry("UNREADABLE_ANSWER: the registry answered 2xx with a body that is not a "
                    + ACK_CONTRACT + " answer");
        }
        if (a.filingKey() == null || !a.filingKey().equals(f.getReference())) {
            // the registry's own text is never echoed into decision's rows, audit or notices (D8)
            return Verdict.retry("CHARGE_FILING_ACK_KEY_MISMATCH: the answer echoes another filing key, not '"
                    + f.getReference() + "' (see the evidence document)");
        }
        switch (a.status()) {
            case "REGISTERED" -> {
                if (a.registryReference() == null || !REGISTRY_REFERENCE.matcher(a.registryReference()).matches()) {
                    return Verdict.retry("UNREADABLE_ANSWER: a REGISTERED answer must state a registry reference "
                            + "(1-200 letters, digits or . _ / : -)");
                }
                LocalDate on;
                try {
                    on = LocalDate.parse(a.registeredOn() == null ? "" : a.registeredOn());
                } catch (Exception e) {
                    return Verdict.retry("UNREADABLE_ANSWER: a REGISTERED answer must state registeredOn as a date");
                }
                LocalDate created = LocalDate.parse(f.getChargeCreatedOn());
                // one day of slack: a registry a zone ahead of this server states its own today
                if (on.isBefore(created) || on.isAfter(LocalDate.now().plusDays(1))) {
                    return Verdict.retry("UNREADABLE_ANSWER: the stated registration date " + on + " is before the "
                            + "charge's creation date " + created + " or in the future");
                }
                return new Verdict(REGISTERED, "REGISTERED: the registry registered the charge on " + on
                        + " under " + a.registryReference(), a);
            }
            case "REJECTED" -> {
                return new Verdict(REJECTED_BY_REGISTRY, "REJECTED: the registry rejected the filing"
                        + (a.errorCodes().isEmpty() ? "" : " (" + String.join(", ", a.errorCodes()) + ")")
                        + (a.uncodedErrors() > 0 ? "; " + a.uncodedErrors() + " error(s) carried no code in the "
                        + "code shape (see the evidence document)" : "")
                        + "; a corrected filing is a new one", a);
            }
            case "RECEIVED" -> {
                return Verdict.retry("RECEIVED_UNDER_SYNC: a SYNC endpoint answered RECEIVED; the filing is posted "
                        + "again until the registry states REGISTERED or REJECTED");
            }
            default -> {
                return Verdict.retry("UNREADABLE_ANSWER: the answer's status "
                        + (STATUS_WORD.matcher(a.status()).matches() ? "'" + a.status() + "' " : "")
                        + "is not REGISTERED, REJECTED or RECEIVED (see the evidence document)");
            }
        }
    }

    void applyVerdict(ChargeFiling f, FilingEndpointPolicy p, Verdict v, Instant now) {
        String prior = f.getStatus();
        if (v.status() == null) {
            int max = p == null ? 1 : p.maxAttempts();
            if (p == null || f.getAttempts() >= max) {
                f.setStatus(FAILED);
                f.setNextAttemptAt(null);
                f.setLastReason(cut(v.reason() + " — FAILED after " + f.getAttempts() + " attempt(s) (maxAttempts "
                        + max + ")", 2000));
            } else {
                f.setStatus(PENDING);
                f.setNextAttemptAt(now.plusSeconds(p.backoffSeconds(f.getAttempts())));
                f.setLastReason(cut(v.reason(), 2000));
            }
        } else {
            f.setStatus(v.status());
            f.setNextAttemptAt(null);
            f.setLastReason(cut(v.reason(), 2000));
            if (v.parsed() != null && REGISTERED.equals(v.status())) {
                f.setRegistryReference(v.parsed().registryReference());
                f.setRegisteredOn(v.parsed().registeredOn());
            }
            if (v.parsed() != null && REJECTED_BY_REGISTRY.equals(v.status())) {
                f.setErrorCodes(v.parsed().errorCodes().isEmpty() ? null
                        : cut(String.join(",", v.parsed().errorCodes()), 2000));
            }
            if (RELEASES_LIVE_KEY.contains(v.status())) f.setLiveKey(null);
        }
        f.setUpdatedAt(now);
        filings.save(f);
        if (TERMINAL.contains(f.getStatus()) && !f.getStatus().equals(prior)) {
            terminalAudit(f, v.reason());
            if (NOTICE_STATES.contains(f.getStatus())) recordFailedNotice(f);
        }
        if (REGISTERED.equals(f.getStatus()) && f.getDueDate() != null) {
            // the charge is filed: its due-date item closes, on behalf of the person who approved the filing (D15)
            TaskClient tc = tasks.getIfAvailable();
            if (f.getTaskMirroredAt() != null && tc != null && f.getDecidedBy() != null) {
                tc.closeMirrorAfterCommit(TaskClient.MirrorClose.of(SUBJECT, f.getReference(), TASK_TYPE,
                        taskDedupe(f.getReference()), f.getDecidedBy(), "CHARGE_FILING_REGISTERED",
                        "Charge registered under " + f.getRegistryReference()));
            }
            if (f.getTaskMirroredAt() == null) {
                f.setTaskMirroredAt(now);   // no item is owed any more: the charge is registered
                filings.save(f);
            }
        }
    }

    private void attemptAudit(ChargeFiling f, ChargeFilingAttempt a, String status, boolean statusUnchanged) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("reference", f.getReference());
        detail.put("endpoint", f.getEndpointCode());
        detail.put("attemptNo", a.getAttemptNo());
        detail.put("httpStatus", a.getHttpStatus() == null ? "none" : a.getHttpStatus());
        detail.put("outcome", OUTCOME_UNKNOWN);
        detail.put("status", status);
        if (a.getEvidenceDocId() != null) detail.put("evidenceDocumentId", a.getEvidenceDocId());
        if (statusUnchanged) detail.put("statusUnchanged", true);
        audit.system(PRINCIPAL, "CHARGE_FILING_ATTEMPTED", SUBJECT, f.getReference(), "Charge filing "
                + f.getReference() + " attempt " + a.getAttemptNo() + ": " + OUTCOME_UNKNOWN + " (" + a.getReason()
                + ")", detail);
    }

    private void terminalAudit(ChargeFiling f, String reason) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("reference", f.getReference());
        detail.put("endpoint", f.getEndpointCode() == null ? "not pinned" : f.getEndpointCode());
        detail.put("attempts", f.getAttempts());
        detail.put("status", f.getStatus());
        if (f.getRegistryReference() != null) detail.put("registryReference", f.getRegistryReference());
        if (f.getErrorCodes() != null) detail.put("errorCodes", f.getErrorCodes());
        audit.system(PRINCIPAL, "CHARGE_FILING_" + f.getStatus(), SUBJECT, f.getReference(), "Charge filing "
                + f.getReference() + " with the " + f.getRegistryKind() + ": " + f.getStatus() + " — " + reason, detail);
    }

    /** One CHARGE_FILING_FAILED notice per failure state reached: dedupe {@code charge-filing:<ref>:<status>:<n>}. */
    private void recordFailedNotice(ChargeFiling f) {
        LifecycleNoticeService ns = notices.getIfAvailable();
        if (ns == null) return;
        Map<String, Object> vars = new LinkedHashMap<>();
        vars.put("reference", f.getReference());
        vars.put("registryKind", f.getRegistryKind());
        vars.put("status", f.getStatus());
        vars.put("attempts", f.getAttempts());
        vars.put("reason", f.getLastReason() == null ? "" : f.getLastReason());
        // keyed by the deciding attempt row, so a requeued filing that fails again is noticed again (never the clock)
        List<ChargeFilingAttempt> rows = attempts.findByFilingIdOrderByIdAsc(f.getId());
        String attemptRow = rows.isEmpty() ? "none" : String.valueOf(rows.get(rows.size() - 1).getId());
        ns.record(new LifecycleNoticeService.Notice(FAILED_NOTICE, SUBJECT, f.getReference(),
                "charge-filing:" + f.getReference() + ":" + f.getStatus() + ":" + f.getAttempts() + ":" + attemptRow,
                null, null,
                List.of(), vars, PRINCIPAL));
    }

    // ================================================================== the deadline pass

    /** The latest filing of the charge this filing is for (application, collateral, registry kind, filing kind). */
    private boolean latestOfKey(ChargeFiling f) {
        List<ChargeFiling> all = filings.findByApplicationRefAndCollateralIdAndRegistryKindAndFilingKindOrderByIdAsc(
                f.getApplicationRef(), f.getCollateralId(), f.getRegistryKind(), f.getFilingKind());
        return !all.isEmpty() && all.get(all.size() - 1).getId().equals(f.getId());
    }

    private boolean overdueOwed(ChargeFiling f, LocalDate today) {
        if (f.getDueDate() == null || f.getOverdueNoticedAt() != null || REGISTERED.equals(f.getStatus())) {
            return false;
        }
        return today.isAfter(LocalDate.parse(f.getDueDate())) && latestOfKey(f);
    }

    /** Owed work items are mirrored; each charge past its due date unregistered records ONE overdue notice. */
    private Map<String, Object> deadlinePass() {
        Map<String, Object> out = new LinkedHashMap<>();
        List<String> mirrored = new ArrayList<>();
        List<String> overdue = new ArrayList<>();
        try {
            for (ChargeFiling f : filings.findByDueDateIsNotNullAndTaskMirroredAtIsNullOrderByIdAsc()) {
                String r = mirrorTask(f.getId());
                if (r != null) mirrored.add(f.getReference() + " " + r);
            }
            LocalDate today = LocalDate.now();
            for (ChargeFiling f : filings.findByDueDateIsNotNullAndOverdueNoticedAtIsNullAndStatusNotOrderByIdAsc(
                    REGISTERED)) {
                if (!overdueOwed(f, today)) continue;
                Boolean done = tx.execute(st -> recordOverdue(f.getId(), today));
                if (Boolean.TRUE.equals(done)) overdue.add(f.getReference());
            }
        } catch (RuntimeException e) {
            log.warn("charge filing deadline pass failed ({})", e.toString());
            out.put("error", UpstreamErrors.reason(e));
        }
        out.put("tasks", mirrored);
        out.put("overdueNoticed", overdue);
        return out;
    }

    private Boolean recordOverdue(long filingId, LocalDate today) {
        keyedLock.lock(LOCK, filings.lockKeyOf(filingId).orElseThrow());
        ChargeFiling f = filings.findById(filingId).orElseThrow();
        if (!overdueOwed(f, today)) return false;
        LifecycleNoticeService ns = notices.getIfAvailable();
        if (ns != null) {
            Map<String, Object> vars = new LinkedHashMap<>();
            vars.put("reference", f.getReference());
            vars.put("applicationReference", f.getApplicationRef());
            vars.put("registryKind", f.getRegistryKind());
            vars.put("dueDate", f.getDueDate());
            vars.put("ruleKey", f.getRuleKey());
            vars.put("status", f.getStatus());
            ns.record(new LifecycleNoticeService.Notice(OVERDUE_NOTICE, SUBJECT, f.getReference(),
                    "charge-filing:" + f.getReference() + ":overdue", null, null, List.of(), vars, PRINCIPAL));
        }
        f.setOverdueNoticedAt(Instant.now());
        filings.save(f);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("reference", f.getReference());
        detail.put("applicationRef", f.getApplicationRef());
        detail.put("dueDate", f.getDueDate());
        detail.put("ruleKey", f.getRuleKey());
        detail.put("ruleVersion", f.getRuleVersion());
        detail.put("status", f.getStatus());
        audit.system(PRINCIPAL, "CHARGE_FILING_OVERDUE", SUBJECT, f.getReference(), "The charge of filing "
                + f.getReference() + " (" + f.getRegistryKind() + ") is past its due date " + f.getDueDate()
                + " and not registered (filing " + f.getStatus() + ")", detail);
        return true;
    }

    /**
     * Mirrors one filing's due-date work item (idempotent on its dedupe key), outside any transaction; a refusal is
     * stamped CHARGE_FILING_TASK_FAILED and retried by the next pass. A filing whose charge is registered, or which a
     * successor superseded, owes no item: the column is set without a mirror. Returns what happened, or null.
     */
    String mirrorTask(long filingId) {
        ChargeFiling f = filings.findById(filingId).orElse(null);
        if (f == null || f.getDueDate() == null || f.getTaskMirroredAt() != null) return null;
        if (REGISTERED.equals(f.getStatus()) || !latestOfKey(f)) {
            tx.executeWithoutResult(st -> {
                keyedLock.lock(LOCK, filings.lockKeyOf(filingId).orElseThrow());
                ChargeFiling g = filings.findById(filingId).orElseThrow();
                if (g.getTaskMirroredAt() == null) {
                    g.setTaskMirroredAt(Instant.now());
                    filings.save(g);
                }
            });
            return "NOT_OWED";
        }
        TaskClient tc = tasks.getIfAvailable();
        String failure = tc == null ? "the workflow client is not available"
                : tc.tryCreateTask(SUBJECT, f.getReference(), TASK_TYPE, TASK_QUEUE, null, taskDedupe(f.getReference()),
                        slaHours(LocalDate.parse(f.getDueDate()), Instant.now()), PRINCIPAL, taskPayload(f));
        if (failure != null) {
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("reference", f.getReference());
            detail.put("dueDate", f.getDueDate());
            detail.put("reason", cut(failure, 500));
            audit.system(PRINCIPAL, "CHARGE_FILING_TASK_FAILED", SUBJECT, f.getReference(), "The due-date work item "
                    + "of charge filing " + f.getReference() + " could not be opened (" + cut(failure, 500)
                    + "); the sweep retries it", detail);
            return "FAILED";
        }
        tx.executeWithoutResult(st -> {
            keyedLock.lock(LOCK, filings.lockKeyOf(filingId).orElseThrow());
            ChargeFiling g = filings.findById(filingId).orElseThrow();
            if (REGISTERED.equals(g.getStatus()) && g.getDecidedBy() != null) {
                // registered between the check above and the create: the item just opened is closed again, never
                // left open for a filed charge (the mark saw no item to close)
                tc.closeMirrorAfterCommit(TaskClient.MirrorClose.of(SUBJECT, g.getReference(), TASK_TYPE,
                        taskDedupe(g.getReference()), g.getDecidedBy(), "CHARGE_FILING_REGISTERED",
                        "Charge registered under " + g.getRegistryReference()));
            }
            if (g.getTaskMirroredAt() == null) {
                g.setTaskMirroredAt(Instant.now());
                filings.save(g);
            }
        });
        return "MIRRORED";
    }

    /** The work item's payload: references, codes and the date only, never a name. */
    static Map<String, Object> taskPayload(ChargeFiling f) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("reference", f.getReference());
        p.put("applicationReference", f.getApplicationRef());
        p.put("collateralId", f.getCollateralId());
        p.put("registryKind", f.getRegistryKind());
        p.put("dueDate", f.getDueDate());
        p.put("ruleKey", f.getRuleKey());
        return p;
    }

    /** The whole hours from now to the end of the due date (the start of the next day, server zone), at least 1. */
    static int slaHours(LocalDate dueDate, Instant now) {
        Instant end = dueDate.plusDays(1).atStartOfDay(ZoneId.systemDefault()).toInstant();
        long h = Duration.between(now, end).toHours();
        return (int) Math.max(1, Math.min(h, Integer.MAX_VALUE));
    }
}
