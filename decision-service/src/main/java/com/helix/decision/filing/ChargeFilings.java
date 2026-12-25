package com.helix.decision.filing;

import com.helix.common.db.KeyedLock;

import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.List;
import java.util.Set;

/**
 * U4 lane a: the charge filing outbox's vocabulary — statuses, contracts, the lock namespace — shared by the service
 * (people's acts and reads) and the outbox (the sweep's posts). Copied from Theme Q's CBS outbox, never shared with it.
 */
public final class ChargeFilings {

    private ChargeFilings() {
    }

    public static final String PRINCIPAL = "system.charge-filing";
    public static final String CONTRACT = "helix.charge-filing/1";
    public static final String ACK_CONTRACT = "helix.charge-filing.ack/1";
    public static final String SUBJECT = "ChargeFiling";
    public static final String TASK_TYPE = "CHARGE_FILING_DUE";
    public static final String TASK_QUEUE = "cad.queue";
    public static final String FAILED_NOTICE = "CHARGE_FILING_FAILED";
    public static final String OVERDUE_NOTICE = "CHARGE_FILING_OVERDUE";
    /** One namespace: the key is {@code live/<application>/<collateral>/<registry kind>/<filing kind>}. */
    public static final String LOCK = KeyedLock.register("charge-filing");

    // a person's states
    public static final String PREPARED = "PREPARED";
    public static final String REJECTED = "REJECTED";
    public static final String WITHDRAWN = "WITHDRAWN";
    // the outbox's states
    public static final String QUEUED = "QUEUED";
    public static final String PENDING = "PENDING";
    public static final String HELD = "HELD";
    public static final String REGISTERED = "REGISTERED";
    public static final String REJECTED_BY_REGISTRY = "REJECTED_BY_REGISTRY";
    public static final String REFUSED = "REFUSED";
    public static final String FAILED = "FAILED";
    public static final String ANSWER_QUARANTINED = "ANSWER_QUARANTINED";
    public static final String PAYLOAD_CHANGED = "PAYLOAD_CHANGED";

    /** An attempt row's outcome while its post is under way (written at the claim, before any byte is sent). */
    public static final String IN_FLIGHT = "IN_FLIGHT";
    /** An attempt row's outcome when its post's answer was never recorded (the lease expired first). */
    public static final String OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN";
    /** The reason prefix of an OUTCOME_UNKNOWN row whose answer still came after its lease (kept, never applied). */
    public static final String LATE_ANSWER = "LATE_ANSWER";
    /** Late answers in which the registry stated what it did with the filing: audited CHARGE_FILING_LATE_ANSWER. */
    public static final Set<String> DECISIVE_ANSWERS = Set.of(REGISTERED, REJECTED_BY_REGISTRY);

    /** The states the outbox claims. */
    public static final List<String> CLAIMABLE = List.of(QUEUED, PENDING, HELD);
    /** The states a person may requeue from. */
    public static final List<String> REQUEUEABLE = List.of(REFUSED, FAILED, ANSWER_QUARANTINED);
    /** The states in which the live key is released (the charge may be filed again by a NEW filing). */
    public static final Set<String> RELEASES_LIVE_KEY = Set.of(REJECTED, WITHDRAWN, REJECTED_BY_REGISTRY,
            PAYLOAD_CHANGED);
    /** The states the CHARGE_FILING_FAILED notice is recorded for. */
    public static final Set<String> NOTICE_STATES = Set.of(FAILED, REFUSED, REJECTED_BY_REGISTRY, ANSWER_QUARANTINED,
            PAYLOAD_CHANGED);
    /** Outbox states no post changes any more (until a requeue, where allowed). */
    public static final Set<String> TERMINAL = Set.of(REGISTERED, REJECTED_BY_REGISTRY, REFUSED, FAILED,
            ANSWER_QUARANTINED, PAYLOAD_CHANGED);

    /**
     * The longest a post's lease can last: {@code FilingEndpointPolicy.MAX_TIMEOUT_MS} + the lease's 60 s. An IN_FLIGHT
     * row of a filing already decided is closed only after this.
     */
    public static final long LONGEST_LEASE_MS = com.helix.common.filing.FilingEndpointPolicy.MAX_TIMEOUT_MS + 60_000L;

    public static String liveKey(String applicationRef, Long collateralId, String registryKind, String filingKind) {
        return "live/" + applicationRef + "/" + collateralId + "/" + registryKind + "/" + filingKind;
    }

    public static String taskDedupe(String reference) {
        return "charge-filing:" + reference;
    }

    public static String sha256(byte[] b) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    public static String cut(String s, int n) {
        return s == null || s.length() <= n ? s : s.substring(0, n - 1) + "…";
    }

    /** The verdict of a late answer kept on an OUTCOME_UNKNOWN row ({@link #LATE_ANSWER}), else null. */
    public static String lateAnswerOf(ChargeFilingAttempt a) {
        String r = a.getReason();
        if (!OUTCOME_UNKNOWN.equals(a.getOutcome()) || r == null || !r.startsWith(LATE_ANSWER + " ")) return null;
        int end = r.indexOf(':', LATE_ANSWER.length() + 1);
        return end < 0 ? null : r.substring(LATE_ANSWER.length() + 1, end);
    }
}
