package com.helix.common.notify;

import com.helix.common.audit.AuditService;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Lifecycle notices (Theme J): the notifications a domain act owes — routed, returned, decided (approve / decline /
 * conditional, a person's or an automated decision), withdrawn, disbursed, closed, written off — delivered through
 * the ordinary {@link NotificationService} outbox, routed by {@code NOTIFICATION_ROUTE} and worded by
 * {@code EMAIL_TEMPLATE}.
 *
 * <ol>
 *   <li><b>Record</b> ({@link #record}) — IN THE ACT'S OWN TRANSACTION, beside its lifecycle-outbox rows: one
 *       {@link LifecycleNotice} row, idempotent per {@code (eventType, subjectRef, dedupeKey)}. No HTTP call, no
 *       template render, no transport — so a slow or absent config-service never holds the act, and a notice is owed
 *       exactly when the act committed.</li>
 *   <li><b>Deliver</b> ({@link #deliver}) — after the commit, off the request thread, never inside the act: the
 *       owning service's {@link LifecycleNoticeEnricher}s state the applicant's counterparty and further named people;
 *       the route says whether the applicant is addressed and the applicant's governed
 *       {@code APPLICANT_CHANNEL_PREFERENCE} names the channels; then, in one short transaction, the internal notice
 *       and one notice per applicant channel are enqueued and the row is marked ENQUEUED with their ids.</li>
 *   <li><b>Retry</b> — a failed delivery (an enricher's owner down, a master unreadable, an enqueue that threw) is
 *       RECORDED on the row (attempts, last error, next attempt with bounded backoff) and stamped
 *       {@code LIFECYCLE_NOTICE_FAILED} on its first failure; the scheduled sweep ({@link #sweep}, one instance per
 *       tick through {@code ClusterLock.runIfFree}) retries it; after {@code max-attempts} it is FAILED (stamped
 *       again). Never swallowed, never blocking or rolling back the act.</li>
 * </ol>
 *
 * <p>Nothing here reads into or writes a figure, a status or a decision of record; the e2e
 * {@code e2e_lifecycle_notifications} asserts the act's rows byte-identical around every notice.</p>
 */
@Service
public class LifecycleNoticeService {

    private static final Logger log = LoggerFactory.getLogger(LifecycleNoticeService.class);

    public static final String PENDING = "PENDING";
    public static final String ENQUEUED = "ENQUEUED";
    public static final String FAILED = "FAILED";
    public static final String NOTICE_FAILED = "LIFECYCLE_NOTICE_FAILED";
    public static final String NOTICE_DELIVERED_LATE = "LIFECYCLE_NOTICE_DELIVERED_LATE";
    public static final String NOTICE_NO_INTERNAL = "LIFECYCLE_NOTICE_NO_INTERNAL";
    /** Theme O: the applicant leg was sent in the shipped language although the leg was decided against another. */
    public static final String NOTICE_LANGUAGE_FALLBACK = "LIFECYCLE_NOTICE_LANGUAGE_FALLBACK";
    /** {{customerReasonText}} as the renderer reads it: whitespace inside the braces allowed. */
    private static final java.util.regex.Pattern REASON_PLACEHOLDER = java.util.regex.Pattern.compile("\\{\\{\\s*customerReasonText\\s*\\}\\}");
    public static final String SENDER = "system.notifications";
    /** Placeholder rendered when the act carries reason codes but no customer-facing text is governed for them. */
    public static final String REASON_TEXT_NOT_STATED = "[reason text not stated]";

    private final LifecycleNoticeRepository rows;
    private final NotificationService notifications;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final ObjectProvider<NoticeMasterReader> masters;
    private final ObjectProvider<LifecycleNoticeEnricher> enrichers;
    private final ObjectProvider<NotificationTemplateResolver> resolver;
    /** BDB H.4: the optional applicant-leg holds (none declared = nothing is ever held, byte-identical). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private java.util.List<ApplicantNoticeGate> applicantGates = List.of();
    /** The applicant outcome prefix of a notice whose applicant legs are held for a person's release. */
    public static final String APPLICANT_HELD = "HELD: ";
    private final boolean enabled;
    private final boolean immediate;
    private final int maxAttempts;
    private final long backoffBaseMs;
    private final long backoffMaxMs;
    private final long leaseMs;
    private final long firstAttemptGuardMs;
    private com.helix.common.db.ClusterLock clusterLock;
    private com.helix.common.db.KeyedLock keyedLock;
    private String sweepLockName = "lifecycle-notice-sweep";
    /** TEST-ONLY: subjectRef → remaining enqueue failures to simulate (armable only with test-enqueue-enabled). */
    private final Map<String, AtomicInteger> armedFailures = new ConcurrentHashMap<>();

    public LifecycleNoticeService(LifecycleNoticeRepository rows, NotificationService notifications,
                                  AuditService audit, PlatformTransactionManager txm,
                                  ObjectProvider<NoticeMasterReader> masters,
                                  ObjectProvider<LifecycleNoticeEnricher> enrichers,
                                  ObjectProvider<NotificationTemplateResolver> resolver,
                                  @Value("${helix.notify.lifecycle.enabled:true}") boolean enabled,
                                  @Value("${helix.notify.lifecycle.immediate:true}") boolean immediate,
                                  @Value("${helix.notify.lifecycle.max-attempts:12}") int maxAttempts,
                                  @Value("${helix.notify.lifecycle.backoff-base-ms:5000}") long backoffBaseMs,
                                  @Value("${helix.notify.lifecycle.backoff-max-ms:600000}") long backoffMaxMs,
                                  @Value("${helix.notify.lifecycle.lease-ms:120000}") long leaseMs,
                                  @Value("${helix.notify.lifecycle.first-attempt-guard-ms:30000}") long firstAttemptGuardMs) {
        this.rows = rows;
        this.notifications = notifications;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.masters = masters;
        this.enrichers = enrichers;
        this.resolver = resolver;
        this.enabled = enabled;
        this.immediate = immediate;
        this.maxAttempts = Math.max(1, maxAttempts);
        this.backoffBaseMs = Math.max(1, backoffBaseMs);
        this.backoffMaxMs = Math.max(this.backoffBaseMs, backoffMaxMs);
        this.leaseMs = Math.max(1000, leaseMs);
        this.firstAttemptGuardMs = Math.max(0, firstAttemptGuardMs);
    }

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    void setConcurrencyGuards(com.helix.common.db.ClusterLock clusterLock, com.helix.common.db.KeyedLock keyedLock,
                              @Value("${spring.application.name:service}") String app) {
        this.clusterLock = clusterLock;
        this.keyedLock = keyedLock;
        this.sweepLockName = app + ".lifecycle-notice-sweep";
    }

    /**
     * What an act owes. {@code vars} are the act's own facts, quoted verbatim; {@code recipients} are named people
     * (actor names / addresses) the act itself addresses beside the route's roles.
     */
    public record Notice(String eventType, String subjectType, String subjectRef, String dedupeKey,
                         String jurisdiction, String counterpartyRef, List<String> recipients,
                         Map<String, Object> vars, String recordedBy) {
    }

    public boolean enabled() {
        return enabled;
    }

    // ================================================================== record (inside the act's transaction)

    /**
     * Records the notice IN THE CALLER'S TRANSACTION (it commits with the act or not at all) and, after the commit,
     * starts its first delivery off the request thread. Called with no transaction open (an act that has none), it
     * writes the row in its own short transaction and delivers at once. Returns the row (the existing one on a
     * re-run); null when switched off or the notice is malformed. Makes no HTTP call.
     */
    public LifecycleNotice record(Notice n) {
        if (!enabled || n == null || blank(n.eventType()) || blank(n.subjectRef())) return null;
        if (!TransactionSynchronizationManager.isActualTransactionActive()) {
            LifecycleNotice saved = tx.execute(s -> write(n));
            if (saved != null && immediate) deliverAsync(saved.getId());
            return saved;
        }
        LifecycleNotice saved = write(n);
        if (saved != null && immediate && PENDING.equals(saved.getStatus()) && saved.getLastAttemptAt() == null
                && TransactionSynchronizationManager.isSynchronizationActive()) {
            Long id = saved.getId();
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    deliverAsync(id);
                }
            });
        }
        return saved;
    }

    private LifecycleNotice write(Notice n) {
        // The key is built from the STORED (trimmed) parts, so the lookup and the unique index see one string.
        String dedupe = trim(blank(n.dedupeKey()) ? "" : n.dedupeKey().strip(), 200);
        String idem = trim(trim(n.eventType(), 80) + "|" + trim(n.subjectRef(), 120) + "|" + dedupe, 400);
        if (keyedLock != null) keyedLock.lock("lifecycle-notice", idem);
        LifecycleNotice existing = rows.findByIdempotencyKey(idem).orElse(null);
        if (existing != null) return existing;   // once per act
        Instant now = Instant.now();
        LifecycleNotice r = new LifecycleNotice();
        r.setEventType(trim(n.eventType(), 80));
        r.setSubjectType(blank(n.subjectType()) ? "Application" : trim(n.subjectType(), 60));
        r.setSubjectRef(trim(n.subjectRef(), 120));
        r.setDedupeKey(trim(dedupe, 200));
        r.setIdempotencyKey(trim(idem, 400));
        r.setJurisdiction(blank(n.jurisdiction()) ? null : trim(n.jurisdiction(), 20));
        r.setCounterpartyRef(blank(n.counterpartyRef()) ? null : trim(n.counterpartyRef(), 120));
        r.setRecipients(cleanList(n.recipients()));
        r.setVars(n.vars() == null ? new LinkedHashMap<>() : new LinkedHashMap<>(n.vars()));
        r.setStatus(PENDING);
        r.setAttempts(0);
        r.setCreatedAt(now);
        // The immediate delivery follows the commit; the sweep is held off past it so the two do not race.
        r.setNextAttemptAt(immediate ? now.plusMillis(firstAttemptGuardMs) : now);
        r.setRecordedBy(blank(n.recordedBy()) ? SENDER : trim(n.recordedBy(), 120));
        return rows.save(r);
    }

    private void deliverAsync(Long id) {
        try {
            Thread.ofVirtual().name("lifecycle-notice-" + id).start(() -> {
                try {
                    deliver(id);
                } catch (RuntimeException e) {
                    log.warn("lifecycle notice #{} first delivery failed ({}) — the sweep retries it", id, e.getMessage());
                }
            });
        } catch (RuntimeException e) {
            log.warn("lifecycle notice #{} could not start its first delivery ({}) — the sweep delivers it", id,
                    e.getMessage());
        }
    }

    // ================================================================== deliver (never inside a transaction)

    /** One delivery attempt of one notice: claim, resolve (outside every transaction), enqueue, mark. Never throws. */
    public Map<String, Object> deliver(Long id) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", id);
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            out.put("outcome", "DEFERRED");
            out.put("reason", "called inside a transaction: left for the sweep");
            return out;
        }
        Instant now = Instant.now();
        LifecycleNotice claimed;
        try {
            claimed = tx.execute(s -> claim(id, now));
        } catch (RuntimeException e) {
            out.put("outcome", "NOT_CLAIMED");
            out.put("reason", e.getMessage());
            return out;
        }
        if (claimed == null) {
            out.put("outcome", "NOT_DUE");
            return out;
        }
        Plan plan;
        try {
            plan = resolve(claimed);
        } catch (RuntimeException e) {
            return fail(claimed, "the notice's facts could not be read: " + UpstreamErrors.reason(e), out);
        }
        try {
            LifecycleNotice done = tx.execute(s -> enqueue(id, plan));
            out.put("outcome", done == null ? "GONE" : done.getStatus());
            if (done != null) {
                out.put("notificationIds", done.getNotificationIds());
                out.put("applicantOutcome", done.getApplicantOutcome());
            }
            return out;
        } catch (RuntimeException e) {
            return fail(claimed, "the notification could not be enqueued: " + UpstreamErrors.reason(e), out);
        }
    }

    private LifecycleNotice claim(Long id, Instant now) {
        if (keyedLock != null) keyedLock.lock("lifecycle-notice.row", id);
        LifecycleNotice cur = rows.findById(id).orElse(null);
        if (cur == null || !PENDING.equals(cur.getStatus())) return null;
        // The first attempt claims a fresh row at once; any later one only once it is due (another attempt holds it).
        if (cur.getLastAttemptAt() != null && cur.getNextAttemptAt() != null && cur.getNextAttemptAt().isAfter(now)) {
            return null;
        }
        cur.setLastAttemptAt(now);
        cur.setNextAttemptAt(now.plusMillis(leaseMs));
        return rows.save(cur);
    }

    /** What one delivery will enqueue: the internal notice, then one per applicant channel. */
    private record Plan(Map<String, Object> vars, List<String> roles, List<String> recipients, String counterpartyRef,
                        List<String[]> applicantLegs, String applicantOutcome, boolean applicantHeld,
                        LegLanguage legLanguage) {
        Plan withApplicantOutcome(String outcome) {
            return new Plan(vars, roles, recipients, counterpartyRef, applicantLegs, outcome, applicantHeld, legLanguage);
        }
    }

    /**
     * Theme O: the language the applicant legs are sent in, decided in {@link #resolve} (outside every transaction).
     * {@code templateKey} null = the shipped language's unsuffixed template, exactly as before; then {@code fallback}
     * states why the language the leg was decided against (the preference's, else the governed default) was not used
     * (null when that language is the shipped one). Otherwise
     * {@code templateKey} is the language's {@code <EVENT>_APPLICANT_<LANG>} template (read and found active) and
     * {@code customerReasonText} the reason text in that language (null when the notice carries no reason code).
     */
    private record LegLanguage(String language, String templateKey, String customerReasonText, String fallback) {
        static final LegLanguage DEFAULT = new LegLanguage(null, null, null, null);

        static LegLanguage fallback(String why) {
            return new LegLanguage(null, null, null, why);
        }
    }

    /** The only vars a customer-facing (applicant) notice may carry — never the rationale, decider, roles or conditions. */
    public static final List<String> APPLICANT_VARS = List.of("reference", "subjectRef", "counterpartyRef", "customerReasonText",
            "amount", "currency", "facilityRef", "settlementText");

    /** True when the customer-facing template is held and active; the engine's every-var fallback is never sent to one. */
    private boolean applicantTemplateHeld(String templateKey, String jurisdiction) {
        NotificationTemplateResolver t = resolver.getIfAvailable();
        if (t == null) return false;
        try {
            return t.template(templateKey, jurisdiction).isPresent();
        } catch (RuntimeException e) {
            log.warn("applicant template {} could not be read: {}", templateKey, e.getMessage());
            return false;
        }
    }

    private Plan resolve(LifecycleNotice n) {
        return resolve(n, false);
    }

    private Plan resolve(LifecycleNotice n, boolean releasing) {
        Map<String, Object> vars = new LinkedHashMap<>(n.getVars() == null ? Map.of() : n.getVars());
        LinkedHashSet<String> recipients = new LinkedHashSet<>(n.getRecipients() == null ? List.of() : n.getRecipients());
        String cpRef = n.getCounterpartyRef();
        Map<String, String> notStated = new LinkedHashMap<>();
        for (LifecycleNoticeEnricher e : enrichers) {
            if (!e.supports(n)) continue;
            LifecycleNoticeEnricher.Enrichment en = e.enrich(n);   // throws on an owner outage: retried
            if (en == null) continue;
            if (cpRef == null && !blank(en.counterpartyRef())) cpRef = en.counterpartyRef().strip();
            if (en.recipients() != null) en.recipients().stream().filter(x -> !blank(x)).map(String::strip)
                    .forEach(recipients::add);
            if (en.vars() != null) en.vars().forEach(vars::putIfAbsent);
            if (en.notStated() != null) notStated.putAll(en.notStated());
        }
        if (!notStated.isEmpty()) vars.put("notStated", notStated);
        vars.putIfAbsent("eventType", n.getEventType());
        vars.putIfAbsent("subjectRef", n.getSubjectRef());

        // Customer-facing reason text: only from the governed DECLINE_REASON list, never composed here.
        List<String> codes = reasonCodes(vars.get("reasonCodes"));
        NoticeMasterReader m = masters.getIfAvailable();
        if (!codes.isEmpty()) {
            List<String> texts = new ArrayList<>();
            List<String> missing = new ArrayList<>();
            for (String c : codes) {
                String t = m == null ? null : m.customerReasonText(c).orElse(null);
                if (t == null) missing.add(c);
                else texts.add(t);
            }
            vars.put("customerReasonText", texts.isEmpty() ? REASON_TEXT_NOT_STATED : String.join("; ", texts));
            if (!missing.isEmpty()) vars.put("reasonCodesWithoutCustomerText", missing);
        } else {
            vars.putIfAbsent("customerReasonText", REASON_TEXT_NOT_STATED);
        }

        // The applicant leg: the route decides WHETHER, the governed preference decides HOW.
        List<String[]> legs = new ArrayList<>();
        String applicantOutcome;
        String preferredLanguage = null;
        if (m == null) {
            applicantOutcome = "NOT_STATED: config-service is not configured for this service";
        } else {
            Boolean addressed = m.routeAddressesApplicant(n.getEventType(), n.getJurisdiction());
            if (addressed == null) {
                throw new IllegalStateException("NOTIFICATION_ROUTE could not be read from config-service");
            }
            if (!addressed) {
                applicantOutcome = "NOT_ROUTED";
            } else {
                NoticeMasterReader.PreferenceRead pref = m.applicantPreference(cpRef);
                if ("UNREADABLE".equals(pref.state())) throw new IllegalStateException(pref.reason());
                if (!"READ".equals(pref.state())) {
                    applicantOutcome = "NOT_STATED: " + pref.reason();
                } else {
                    List<String> sent = new ArrayList<>();
                    List<String> unaddressable = new ArrayList<>();
                    for (String ch : pref.preference().channels()) {
                        String addr = "SMS".equals(ch) ? pref.preference().phone() : pref.preference().email();
                        if (blank(addr)) unaddressable.add(ch);
                        else {
                            legs.add(new String[]{ch, addr});
                            sent.add(ch);
                        }
                    }
                    preferredLanguage = pref.preference().language();
                    vars.put("applicantChannels", pref.preference().channels());
                    vars.put("applicantPreferenceVersion", pref.preference().version());
                    applicantOutcome = sent.isEmpty()
                            ? "NOT_STATED: the preference names no usable channel" + (unaddressable.isEmpty() ? ""
                            : " (no address for " + String.join(", ", unaddressable) + ")")
                            : String.join(",", sent) + (unaddressable.isEmpty() ? ""
                            : " (no address for " + String.join(", ", unaddressable) + ")");
                }
            }
        }
        if (cpRef != null) vars.putIfAbsent("counterpartyRef", cpRef);
        // Roles: the route's (NOTIFICATION_ROUTE) plus any role the act itself addresses (e.g. the routed authority).
        LinkedHashSet<String> roles = new LinkedHashSet<>();
        NotificationTemplateResolver r = resolver.getIfAvailable();
        if (r != null) roles.addAll(r.recipientRoles(n.getEventType(), n.getJurisdiction()));
        if (vars.get("addressedRoles") instanceof List<?> extra) {
            for (Object o : extra) if (o != null && !String.valueOf(o).isBlank()) roles.add(String.valueOf(o).strip());
        }
        // BDB H.4: a declared gate may HOLD the applicant legs (never the internal notice) until a person releases
        // them. Consulted only when there is a leg to send; a gate that cannot decide throws (retried, never sent).
        boolean held = false;
        if (!releasing && !legs.isEmpty() && applicantGates != null) {
            for (ApplicantNoticeGate g : applicantGates) {
                String why = g.holdReason(n, vars);
                if (why != null && !why.isBlank()) {
                    held = true;
                    applicantOutcome = APPLICANT_HELD + why.strip() + " (would send: " + applicantOutcome + ")";
                    break;
                }
            }
        }
        // Theme O: the legs' language, decided here (masters are HTTP reads) and only when a leg names another one.
        LegLanguage legLanguage = legs.isEmpty() ? LegLanguage.DEFAULT
                : legLanguage(m, n, preferredLanguage != null ? preferredLanguage : m.defaultLanguageCode(), codes);
        return new Plan(vars, List.copyOf(roles), List.copyOf(recipients), cpRef, legs, applicantOutcome, held,
                legLanguage);
    }

    /**
     * Theme O: the language the applicant is told in. {@code code} (the preference's language, else the governed
     * default) is used only when it is an ACTIVE {@code LANGUAGE} other than the shipped one, its
     * {@code <EVENT>_APPLICANT_<LANG>} template resolves, and every reason code on the notice states
     * {@code customerTexts.<lang>}; otherwise the legs go in the shipped language exactly as before, with the reason
     * stated. A notice never mixes languages. An unreadable LANGUAGE master throws (retried).
     */
    private LegLanguage legLanguage(NoticeMasterReader m, LifecycleNotice n, String code, List<String> codes) {
        // The shipped language is the code's own text: decided before any LANGUAGE lookup, so a deployment holding no
        // `en` record (or no default) still sends the shipped wording with no fallback note, as before week 4.
        if (com.helix.common.lang.ShippedLanguage.is(code)) return LegLanguage.DEFAULT;
        Optional<NoticeMasterReader.Language> read = m.language(code);
        if (read == null) throw new IllegalStateException("config-service LANGUAGE could not be read");
        if (read.isEmpty()) return LegLanguage.fallback("'" + code + "' is not an active Language");
        NoticeMasterReader.Language lang = read.get();
        if (com.helix.common.lang.ShippedLanguage.is(lang.code())) return LegLanguage.DEFAULT;
        List<String> missing = new ArrayList<>();
        String templateKey = n.getEventType() + "_APPLICANT_" + lang.code().toUpperCase(java.util.Locale.ROOT);
        NotificationTemplateResolver t = resolver.getIfAvailable();
        NotificationTemplateResolver.Template tpl = null;
        try {
            tpl = t == null ? null : t.template(templateKey, n.getJurisdiction()).orElse(null);
        } catch (RuntimeException e) {
            log.warn("applicant template {} could not be read: {}", templateKey, e.getMessage());
        }
        if (tpl == null) missing.add("no active " + templateKey + " template");
        String reasonText = null;
        if (!codes.isEmpty()) {
            List<String> texts = new ArrayList<>();
            List<String> without = new ArrayList<>();
            for (String c : codes) {
                String x = m.customerReasonText(c, lang.code()).orElse(null);
                if (x == null) without.add(c);
                else texts.add(x);
            }
            if (!without.isEmpty()) {
                missing.add("no customerTexts." + lang.code() + " on " + String.join(", ", without));
            } else {
                reasonText = String.join("ARABIC".equalsIgnoreCase(lang.script()) ? "\u061B " : "; ", texts);
            }
        } else if (tpl != null && REASON_PLACEHOLDER.matcher(tpl.subject() + tpl.body()).find()) {
            missing.add(templateKey + " quotes a reason but the notice names no reason code");
        }
        if (!missing.isEmpty()) return LegLanguage.fallback(String.join("; ", missing));
        return new LegLanguage(lang.code(), templateKey, reasonText, null);
    }

    private LifecycleNotice enqueue(Long id, Plan plan) {
        if (keyedLock != null) keyedLock.lock("lifecycle-notice.row", id);
        LifecycleNotice cur = rows.findById(id).orElse(null);
        if (cur == null || !PENDING.equals(cur.getStatus())) return cur;   // another attempt settled it
        AtomicInteger arm = armedFailures.get(cur.getSubjectRef());
        if (arm != null && arm.getAndDecrement() > 0) {
            if (arm.get() <= 0) armedFailures.remove(cur.getSubjectRef(), arm);
            throw new IllegalStateException("simulated enqueue failure (test-only fault injection)");
        }
        List<String> ids = new ArrayList<>();
        Notification internal = notifications.enqueue(new NotificationService.Enqueue(cur.getEventType(),
                cur.getEventType(), cur.getSubjectType(), cur.getSubjectRef(), cur.getDedupeKey(),
                cur.getJurisdiction(), plan.vars(), plan.roles().isEmpty() ? null : plan.roles(),
                plan.recipients().isEmpty() ? null : plan.recipients()), SENDER);
        if (internal != null && internal.getId() != null) ids.add(String.valueOf(internal.getId()));
        else stamp(cur, NOTICE_NO_INTERNAL, ("%s notice for %s produced NO internal notification (no route role, "
                + "no named recipient, or the engine suppressed it) — recorded, not silently counted as delivered")
                .formatted(cur.getEventType(), cur.getSubjectRef()));
        if (!plan.applicantHeld()) plan = sendApplicantLegs(cur, plan, ids);
        int attempts = cur.getAttempts() + 1;
        cur.setAttempts(attempts);
        cur.setStatus(ENQUEUED);
        cur.setEnqueuedAt(Instant.now());
        cur.setNextAttemptAt(null);
        cur.setLastError(null);
        cur.setNotificationIds(ids);
        cur.setApplicantOutcome(trim(plan.applicantOutcome(), 400));
        if (cur.getCounterpartyRef() == null && plan.counterpartyRef() != null) {
            cur.setCounterpartyRef(trim(plan.counterpartyRef(), 120));
        }
        LifecycleNotice saved = rows.save(cur);
        if (attempts > 1) {
            stamp(saved, NOTICE_DELIVERED_LATE, "%s notice for %s enqueued after %d attempt(s)"
                    .formatted(saved.getEventType(), saved.getSubjectRef(), attempts));
        }
        return saved;
    }

    /** The applicant legs of a plan, through the customer-facing template only; returns the plan with its outcome. */
    private Plan sendApplicantLegs(LifecycleNotice cur, Plan plan, List<String> ids) {
        // Theme O: a leg in another language uses the template resolve() already read (no master read in here).
        LegLanguage lang = plan.legLanguage() == null ? LegLanguage.DEFAULT : plan.legLanguage();
        boolean inLanguage = lang.templateKey() != null;
        String applicantTemplate = inLanguage ? lang.templateKey() : cur.getEventType() + "_APPLICANT";
        boolean applicantTemplateResolves = !plan.applicantLegs().isEmpty()
                && (inLanguage || applicantTemplateHeld(applicantTemplate, cur.getJurisdiction()));
        if (!plan.applicantLegs().isEmpty() && !applicantTemplateResolves) {
            // Never fall back to the engine's "every var" body for a customer: that body would carry the internal
            // rationale and officer names. No template = no applicant leg, stated on the row.
            plan = plan.withApplicantOutcome("NOT_STATED: no active " + applicantTemplate
                    + " template could be read — the applicant was not told");
        }
        for (String[] leg : applicantTemplateResolves ? plan.applicantLegs() : List.<String[]>of()) {
            // Customer-facing fields only (allow-list): never the rationale, decider, roles, conditions or notStated.
            Map<String, Object> v = new LinkedHashMap<>();
            for (String k : APPLICANT_VARS) if (plan.vars().get(k) != null) v.put(k, plan.vars().get(k));
            if (inLanguage && lang.customerReasonText() != null) v.put("customerReasonText", lang.customerReasonText());
            v.put("channel", leg[0]);
            Notification a = notifications.enqueueOnChannel(new NotificationService.Enqueue(cur.getEventType(),
                    applicantTemplate, cur.getSubjectType(), cur.getSubjectRef(),
                    cur.getDedupeKey() + "|applicant:" + leg[0], cur.getJurisdiction(), v, List.of("APPLICANT"),
                    List.of(leg[1])), SENDER, leg[0]);
            if (a != null && a.getId() != null) ids.add(String.valueOf(a.getId()));
        }
        if (applicantTemplateResolves && inLanguage) {
            plan = plan.withApplicantOutcome(plan.applicantOutcome() + "; language: " + lang.language());
        } else if (applicantTemplateResolves && lang.fallback() != null) {
            // A fallback leg is the unsuffixed <EVENT>_APPLICANT template: the SHIPPED language's text, whatever the
            // governed default is (after a default-language switch the two differ), so the record names the shipped one.
            plan = plan.withApplicantOutcome(plan.applicantOutcome() + "; language fallback: " + lang.fallback()
                    + "; language: " + com.helix.common.lang.ShippedLanguage.CODE);
            stamp(cur, NOTICE_LANGUAGE_FALLBACK, ("%s notice for %s: the applicant was told in the shipped language (%s) — %s")
                    .formatted(cur.getEventType(), cur.getSubjectRef(), com.helix.common.lang.ShippedLanguage.CODE,
                            lang.fallback()));
        }
        return plan;
    }

    /** The notice rows of one subject (newest first), for an owning service's release step and the read screens. */
    public List<LifecycleNotice> forSubject(String subjectRef) {
        if (subjectRef == null) return List.of();
        List<LifecycleNotice> found = tx.execute(s -> rows.findBySubjectRefOrderByIdAsc(subjectRef));
        List<LifecycleNotice> out = new ArrayList<>(found == null ? List.of() : found);
        java.util.Collections.reverse(out);
        return out;
    }

    /**
     * BDB H.4: sends the HELD applicant legs of one ENQUEUED notice, once a named person released them (the owning
     * service checks who may and records the release BEFORE calling this). Never inside a transaction: the facts are
     * re-resolved (the gate is not consulted), then one short transaction re-checks the row is still HELD, enqueues the
     * legs (idempotent per channel) and states {@code RELEASED by <who>: <channels>}. A notice not yet delivered is left
     * to its delivery (the gate no longer holds it); a notice that is not held answers what it is.
     */
    public Map<String, Object> releaseApplicant(Long id, String releasedBy) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("noticeId", id);
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("an applicant release is never sent inside a transaction");
        }
        LifecycleNotice row = tx.execute(s -> rows.findById(id).orElse(null));
        if (row == null) {
            out.put("outcome", "GONE");
            return out;
        }
        if (PENDING.equals(row.getStatus())) {
            out.put("outcome", "PENDING");
            out.put("reason", "the notice has not been delivered yet; its delivery sends the applicant legs now");
            return out;
        }
        String ao = row.getApplicantOutcome();
        if (!ENQUEUED.equals(row.getStatus()) || ao == null || !ao.startsWith(APPLICANT_HELD)) {
            out.put("outcome", "NOT_HELD");
            out.put("applicantOutcome", ao);
            return out;
        }
        Plan plan = resolve(row, true);
        // Nothing to send now (no applicant channel resolves, or the customer-facing template cannot be read): the
        // legs stay HELD and the caller is told NOT_SENT, so the release can be retried — never recorded as sent.
        String applicantTemplate = plan.legLanguage() != null && plan.legLanguage().templateKey() != null
                ? plan.legLanguage().templateKey() : row.getEventType() + "_APPLICANT";
        if (plan.applicantLegs().isEmpty() || !applicantTemplateHeld(applicantTemplate, row.getJurisdiction())) {
            out.put("outcome", "NOT_SENT");
            out.put("reason", plan.applicantLegs().isEmpty()
                    ? "no applicant channel resolves now (" + plan.applicantOutcome() + ")"
                    : "no active " + applicantTemplate + " template could be read");
            return out;
        }
        LifecycleNotice done = tx.execute(s -> {
            if (keyedLock != null) keyedLock.lock("lifecycle-notice.row", id);
            LifecycleNotice cur = rows.findById(id).orElse(null);
            if (cur == null || cur.getApplicantOutcome() == null || !cur.getApplicantOutcome().startsWith(APPLICANT_HELD)) {
                return cur;
            }
            List<String> ids = new ArrayList<>(cur.getNotificationIds() == null ? List.of() : cur.getNotificationIds());
            Plan sent = sendApplicantLegs(cur, plan, ids);
            cur.setNotificationIds(ids);
            cur.setApplicantOutcome(trim("RELEASED by " + releasedBy + ": " + sent.applicantOutcome(), 400));
            return rows.save(cur);
        });
        out.put("outcome", done == null ? "GONE" : "RELEASED");
        if (done != null) {
            out.put("applicantOutcome", done.getApplicantOutcome());
            out.put("notificationIds", done.getNotificationIds());
        }
        return out;
    }

    private Map<String, Object> fail(LifecycleNotice claimed, String why, Map<String, Object> out) {
        Long id = claimed.getId();
        try {
            LifecycleNotice after = tx.execute(s -> {
                if (keyedLock != null) keyedLock.lock("lifecycle-notice.row", id);
                LifecycleNotice cur = rows.findById(id).orElse(null);
                if (cur == null || !PENDING.equals(cur.getStatus())) return cur;
                boolean first = cur.getAttempts() == 0;
                cur.setAttempts(cur.getAttempts() + 1);
                cur.setLastError(trim(why, 1000));
                if (cur.getAttempts() >= maxAttempts) {
                    cur.setStatus(FAILED);
                    cur.setNextAttemptAt(null);
                    LifecycleNotice saved = rows.save(cur);
                    stamp(saved, NOTICE_FAILED, "%s notice for %s FAILED after %d attempt(s): %s"
                            .formatted(saved.getEventType(), saved.getSubjectRef(), saved.getAttempts(), why));
                    return saved;
                }
                cur.setNextAttemptAt(Instant.now().plusMillis(backoff(cur.getAttempts())));
                LifecycleNotice saved = rows.save(cur);
                if (first) {
                    stamp(saved, NOTICE_FAILED, "%s notice for %s could not be delivered (queued for retry): %s"
                            .formatted(saved.getEventType(), saved.getSubjectRef(), why));
                }
                return saved;
            });
            out.put("outcome", after == null ? "GONE" : after.getStatus());
            out.put("reason", why);
            if (after != null) out.put("attempts", after.getAttempts());
        } catch (RuntimeException e) {
            log.warn("lifecycle notice #{} failure could not be recorded ({}) — it stays PENDING for the sweep: {}", id,
                    e.getMessage(), why);
            out.put("outcome", PENDING);
            out.put("reason", why);
        }
        log.warn("lifecycle notice #{} ({} {}) not delivered: {} — the act stands", id, claimed.getEventType(),
                claimed.getSubjectRef(), why);
        return out;
    }

    long backoff(int attempts) {
        long d = backoffBaseMs;
        for (int i = 1; i < attempts && d < backoffMaxMs; i++) d = d * 2;
        return Math.min(d, backoffMaxMs);
    }

    /** SYSTEM stamp on the notice's subject trail; joins the caller's short transaction. */
    private void stamp(LifecycleNotice n, String event, String summary) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("noticeId", n.getId());
        d.put("eventType", n.getEventType());
        d.put("dedupeKey", n.getDedupeKey());
        d.put("status", n.getStatus());
        d.put("attempts", n.getAttempts());
        if (n.getLastError() != null) d.put("lastError", n.getLastError());
        if (n.getNotificationIds() != null) d.put("notificationIds", n.getNotificationIds());
        audit.engine(event, n.getSubjectType(), n.getSubjectRef(), summary, d);
    }

    // ================================================================== the sweep

    @Scheduled(fixedDelayString = "${helix.notify.lifecycle.sweep-interval-ms:20000}",
            initialDelayString = "${helix.notify.lifecycle.sweep-initial-delay-ms:20000}")
    public void scheduledSweep() {
        if (!enabled) return;
        try {
            if (clusterLock == null) sweep();
            else clusterLock.runIfFree(sweepLockName, this::sweep);
        } catch (RuntimeException e) {
            log.warn("lifecycle notice sweep failed ({})", e.getMessage());
        }
    }

    /** Retries every due PENDING notice once. Never inside a transaction; safe to re-run. */
    public Map<String, Object> sweep() {
        Map<String, Object> out = new LinkedHashMap<>();
        if (!enabled) {
            out.put("attempted", 0);
            out.put("note", "lifecycle notices are switched off (helix.notify.lifecycle.enabled=false)");
            return out;
        }
        Instant now = Instant.now();
        List<Long> due = tx.execute(s -> rows.findByStatusAndNextAttemptAtLessThanEqualOrderByIdAsc(PENDING, now)
                .stream().map(LifecycleNotice::getId).toList());
        Map<String, Integer> by = new LinkedHashMap<>();
        List<Long> attempted = new ArrayList<>();
        for (Long id : due == null ? List.<Long>of() : due) {
            Map<String, Object> r = deliver(id);
            String o = String.valueOf(r.get("outcome"));
            if ("NOT_DUE".equals(o)) continue;
            attempted.add(id);
            by.merge(o, 1, Integer::sum);
        }
        out.put("attempted", attempted.size());
        out.put("ids", attempted);
        out.put("outcomes", by);
        out.put("sweptAt", now.toString());
        return out;
    }

    /** The sweep through the cluster lock (the scheduled path): {@code ran=false} when another holder had it. */
    public Map<String, Object> sweepIfFree() {
        @SuppressWarnings("unchecked")
        Map<String, Object>[] holder = new Map[1];
        boolean ran = clusterLock == null ? (holder[0] = sweep()) != null
                : clusterLock.runIfFree(sweepLockName, () -> holder[0] = sweep());
        Map<String, Object> out = new LinkedHashMap<>(holder[0] == null ? Map.of() : holder[0]);
        out.put("ran", ran);
        return out;
    }

    // ================================================================== reads

    public List<Map<String, Object>> list(String subjectRef, String status, String eventType) {
        List<LifecycleNotice> all = tx.execute(s -> blank(subjectRef) ? rows.findTop200ByOrderByIdDesc()
                : rows.findBySubjectRefOrderByIdAsc(subjectRef.strip()));
        List<Map<String, Object>> out = new ArrayList<>();
        for (LifecycleNotice r : all == null ? List.<LifecycleNotice>of() : all) {
            if (!blank(status) && !status.strip().equalsIgnoreCase(r.getStatus())) continue;
            if (!blank(eventType) && !eventType.strip().equalsIgnoreCase(r.getEventType())) continue;
            out.add(view(r));
        }
        return out;
    }

    public static Map<String, Object> view(LifecycleNotice r) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", r.getId());
        m.put("eventType", r.getEventType());
        m.put("subjectType", r.getSubjectType());
        m.put("subjectRef", r.getSubjectRef());
        m.put("dedupeKey", r.getDedupeKey());
        m.put("jurisdiction", r.getJurisdiction());
        m.put("counterpartyRef", r.getCounterpartyRef());
        m.put("recipients", r.getRecipients());
        m.put("vars", r.getVars());
        m.put("status", r.getStatus());
        m.put("attempts", r.getAttempts());
        m.put("nextAttemptAt", r.getNextAttemptAt());
        m.put("lastAttemptAt", r.getLastAttemptAt());
        m.put("lastError", r.getLastError());
        m.put("notificationIds", r.getNotificationIds());
        m.put("applicantOutcome", r.getApplicantOutcome());
        m.put("recordedBy", r.getRecordedBy());
        m.put("createdAt", r.getCreatedAt());
        m.put("enqueuedAt", r.getEnqueuedAt());
        return m;
    }

    // ================================================================== test-only fault injection

    /** Arms {@code times} simulated enqueue failures for notices of {@code subjectRef} (test-only controller). */
    void armEnqueueFailure(String subjectRef, int times) {
        if (blank(subjectRef)) throw com.helix.common.web.ApiException.badRequest("subjectRef is required: an arm is subject-scoped");
        if (times <= 0) armedFailures.remove(subjectRef.strip());
        else armedFailures.put(subjectRef.strip(), new AtomicInteger(times));
    }

    Map<String, Object> armedState() {
        Map<String, Object> out = new LinkedHashMap<>();
        armedFailures.forEach((k, v) -> out.put(k, v.get()));
        return out;
    }

    // ================================================================== helpers

    static List<String> reasonCodes(Object v) {
        List<String> out = new ArrayList<>();
        if (v instanceof List<?> l) {
            for (Object o : l) {
                String s = o == null ? "" : String.valueOf(o).strip();
                if (o instanceof Map<?, ?> mm && mm.get("code") != null) s = String.valueOf(mm.get("code")).strip();
                if (!s.isEmpty() && !out.contains(s)) out.add(s);
            }
        } else if (v instanceof String s && !s.isBlank()) {
            for (String part : s.split(",")) if (!part.isBlank()) out.add(part.strip());
        }
        return out;
    }

    private static List<String> cleanList(List<String> in) {
        List<String> out = new ArrayList<>();
        if (in == null) return out;
        for (String s : in) {
            if (blank(s)) continue;
            String t = s.strip();
            if (out.stream().noneMatch(x -> x.equalsIgnoreCase(t))) out.add(t);
        }
        return out;
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    private static String trim(String s, int max) {
        if (s == null) return null;
        return s.length() > max ? s.substring(0, max) : s;
    }

    /** Turns the sweep's {@code @Scheduled} method on in services that don't already enable scheduling. */
    @Configuration(proxyBeanMethods = false)
    @EnableScheduling
    @ConditionalOnProperty(name = "helix.notify.lifecycle.enabled", havingValue = "true", matchIfMissing = true)
    static class SchedulingEnabler {
    }
}
