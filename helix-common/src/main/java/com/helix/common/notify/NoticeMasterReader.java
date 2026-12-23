package com.helix.common.notify;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import com.helix.common.http.HelixRestClients;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;

/**
 * The governed masters a lifecycle notice is routed by (Theme J), read from config-service: the applicant's channel
 * preference ({@code APPLICANT_CHANNEL_PREFERENCE}, record key = the counterparty reference), the customer-facing text
 * of a decline reason ({@code DECLINE_REASON}, record key = the reason code) and the route's applicant flag
 * ({@code NOTIFICATION_ROUTE.payload.applicant}).
 *
 * <p>Unlike the template resolver this reader DISTINGUISHES an outage from an absence: {@link #records} returns
 * {@code null} when the master could not be read and no snapshot exists (the caller retries the notice later), and an
 * empty list when it was read and holds nothing (the caller states the absence). TTL-cached, served stale on an
 * outage, never called inside a transaction (no HTTP call while the one SQLite connection is held).</p>
 */
@Component
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class NoticeMasterReader {

    private static final Logger log = LoggerFactory.getLogger(NoticeMasterReader.class);

    public static final String APPLICANT_CHANNEL_PREFERENCE = "APPLICANT_CHANNEL_PREFERENCE";
    public static final String DECLINE_REASON = "DECLINE_REASON";
    public static final List<String> CHANNELS = List.of("EMAIL", "SMS");

    private final RestClient client;
    private final long ttlSeconds;
    private final Map<String, Snapshot> cache = new ConcurrentHashMap<>();

    public NoticeMasterReader(@Value("${helix.config-service.base-url}") String baseUrl,
                              @Value("${helix.notify.cache-ttl-seconds:10}") long ttlSeconds) {
        // ENG-03: a named, bounded client (2 s connect / 5 s read, overridable per client), on the transport it
        // always used (HttpURLConnection: an idle read bound; it followed redirects and honoured the JVM proxy).
        this.client = HelixRestClients.named("notify.config-masters").urlConnection()
                .defaults(java.time.Duration.ofSeconds(2), java.time.Duration.ofSeconds(5)).build(baseUrl);
        this.ttlSeconds = ttlSeconds;
    }

    /** An applicant's governed channel preference: the channels, in order, and the address for each. */
    public record ChannelPreference(String counterpartyRef, List<String> channels, String email, String phone,
                                    int version, String language) {
        /** Theme O: the preference as before, naming no language (the default language). */
        public ChannelPreference(String counterpartyRef, List<String> channels, String email, String phone, int version) {
            this(counterpartyRef, channels, email, phone, version, null);
        }
    }

    /** The answer for one counterparty: READ (pref present), ABSENT (read, no record) or UNREADABLE (outage). */
    public record PreferenceRead(String state, ChannelPreference preference, String reason) {
    }

    public PreferenceRead applicantPreference(String counterpartyRef) {
        if (counterpartyRef == null || counterpartyRef.isBlank()) {
            return new PreferenceRead("ABSENT", null, "the notice names no applicant counterparty");
        }
        List<Map<String, Object>> recs = records(APPLICANT_CHANNEL_PREFERENCE);
        if (recs == null) {
            return new PreferenceRead("UNREADABLE", null, "config-service " + APPLICANT_CHANNEL_PREFERENCE
                    + " could not be read");
        }
        for (Map<String, Object> r : recs) {
            if (!counterpartyRef.equalsIgnoreCase(String.valueOf(r.get("recordKey")))) continue;
            if (!(r.get("payload") instanceof Map<?, ?> p)) continue;
            if (Boolean.FALSE.equals(p.get("active"))) {
                return new PreferenceRead("ABSENT", null, "the applicant's channel preference is inactive");
            }
            List<String> channels = new ArrayList<>();
            if (p.get("channels") instanceof List<?> l) {
                for (Object o : l) {
                    String c = o == null ? "" : String.valueOf(o).trim().toUpperCase(Locale.ROOT);
                    if (CHANNELS.contains(c) && !channels.contains(c)) channels.add(c);
                }
            }
            int version = r.get("version") instanceof Number n ? n.intValue() : 0;
            String language = str(p.get("language"));
            return new PreferenceRead("READ", new ChannelPreference(counterpartyRef, List.copyOf(channels),
                    str(p.get("email")), str(p.get("phone")), version,
                    language == null ? null : language.toLowerCase(Locale.ROOT)), null);
        }
        return new PreferenceRead("ABSENT", null, "no " + APPLICANT_CHANNEL_PREFERENCE + " record for "
                + counterpartyRef);
    }

    /** The customer-facing text of a reason code, if the governed list states one (empty when absent / unreadable). */
    public Optional<String> customerReasonText(String code) {
        if (code == null || code.isBlank()) return Optional.empty();
        List<Map<String, Object>> recs = records(DECLINE_REASON);
        if (recs == null) return Optional.empty();
        for (Map<String, Object> r : recs) {
            if (!code.equalsIgnoreCase(String.valueOf(r.get("recordKey")))) continue;
            if (!(r.get("payload") instanceof Map<?, ?> p)) continue;
            for (String k : List.of("customerText", "customerFacingText", "text")) {
                String v = str(p.get(k));
                if (v != null) return Optional.of(v);
            }
        }
        return Optional.empty();
    }

    /** Theme O: the LANGUAGE master ({@code recordKey} = a lower-case ISO 639-1 code). */
    public static final String LANGUAGE = "LANGUAGE";

    /** Theme O: one governed language: its direction, script and whether it is the platform default. */
    public record Language(String code, String direction, String script, boolean isDefault, boolean active) {
    }

    /**
     * Theme O: the ACTIVE language {@code code} — present when the master holds it active, empty when it does not, and
     * null when the master could not be read (the caller retries, never guesses).
     */
    public Optional<Language> language(String code) {
        List<Map<String, Object>> recs = records(LANGUAGE);
        if (recs == null) return null;
        if (code == null || code.isBlank()) return Optional.empty();
        for (Map<String, Object> r : recs) {
            if (!code.strip().equalsIgnoreCase(String.valueOf(r.get("recordKey")))) continue;
            if (!(r.get("payload") instanceof Map<?, ?> p)) continue;
            if (Boolean.FALSE.equals(p.get("active"))) return Optional.empty();
            return Optional.of(new Language(String.valueOf(r.get("recordKey")).toLowerCase(Locale.ROOT),
                    str(p.get("direction")), str(p.get("script")), Boolean.TRUE.equals(p.get("default")), true));
        }
        return Optional.empty();
    }

    /**
     * Theme O week 4: the governed DEFAULT language's code — what a counterparty whose preference names no language is
     * written to. The shipped language when no active record says it is the default (a deployment before LANGUAGE was
     * seeded). Throws when the master cannot be read: the notice is retried, never sent in a guessed language.
     */
    public String defaultLanguageCode() {
        List<Map<String, Object>> recs = records(LANGUAGE);
        if (recs == null) throw new IllegalStateException("config-service LANGUAGE could not be read");
        for (Map<String, Object> r : recs) {
            if (!(r.get("payload") instanceof Map<?, ?> p)) continue;
            if (Boolean.TRUE.equals(p.get("default")) && !Boolean.FALSE.equals(p.get("active"))) {
                return String.valueOf(r.get("recordKey")).strip().toLowerCase(Locale.ROOT);
            }
        }
        return com.helix.common.lang.ShippedLanguage.CODE;
    }

    /**
     * Theme O: the customer-facing text of a reason code in {@code language} ({@code customerTexts.<lang>}), empty when
     * the governed list states none (or cannot be read — the caller then falls back to the default language).
     */
    public Optional<String> customerReasonText(String code, String language) {
        if (code == null || code.isBlank() || language == null || language.isBlank()) return Optional.empty();
        List<Map<String, Object>> recs = records(DECLINE_REASON);
        if (recs == null) return Optional.empty();
        for (Map<String, Object> r : recs) {
            if (!code.equalsIgnoreCase(String.valueOf(r.get("recordKey")))) continue;
            if (!(r.get("payload") instanceof Map<?, ?> p)) continue;
            return Optional.ofNullable(com.helix.common.policy.ReasonCodes.customerText(p, language));
        }
        return Optional.empty();
    }

    /**
     * BDB H.4: a boolean flag of the event's NOTIFICATION_ROUTE payload (the jurisdiction's record, else the default
     * one): TRUE / FALSE when the record states it, {@code whenAbsent} when no record or no such key, and null when the
     * master cannot be read (the caller retries).
     */
    public Boolean routeFlag(String eventType, String jurisdiction, String key, boolean whenAbsent) {
        List<Map<String, Object>> recs = records("NOTIFICATION_ROUTE");
        if (recs == null) return null;
        Map<String, Object> rec = routeRecord(recs, eventType, jurisdiction);
        if (rec == null || !(rec.get("payload") instanceof Map<?, ?> p) || p.get(key) == null) return whenAbsent;
        Object v = p.get(key);
        if (v instanceof Boolean b) return b;
        String t = String.valueOf(v).trim();
        if ("true".equalsIgnoreCase(t)) return Boolean.TRUE;
        if ("false".equalsIgnoreCase(t)) return Boolean.FALSE;
        return whenAbsent;
    }

    private static Map<String, Object> routeRecord(List<Map<String, Object>> recs, String eventType, String jurisdiction) {
        Map<String, Object> def = null;
        Map<String, Object> over = null;
        for (Map<String, Object> r : recs) {
            if (!String.valueOf(eventType).equals(String.valueOf(r.get("recordKey")))) continue;
            String jur = r.get("jurisdiction") == null ? null : String.valueOf(r.get("jurisdiction"));
            if (jurisdiction != null && !jurisdiction.isBlank() && jurisdiction.equals(jur)) over = r;
            else if (jur == null || jur.isBlank()) def = r;
        }
        return over != null ? over : def;
    }

    /** Whether the NOTIFICATION_ROUTE for an event addresses the applicant ({@code payload.applicant == true}). */
    public Boolean routeAddressesApplicant(String eventType, String jurisdiction) {
        List<Map<String, Object>> recs = records("NOTIFICATION_ROUTE");
        if (recs == null) return null;   // unreadable: the caller retries
        Map<String, Object> def = null;
        Map<String, Object> over = null;
        for (Map<String, Object> r : recs) {
            if (!String.valueOf(eventType).equals(String.valueOf(r.get("recordKey")))) continue;
            String jur = r.get("jurisdiction") == null ? null : String.valueOf(r.get("jurisdiction"));
            if (jurisdiction != null && !jurisdiction.isBlank() && jurisdiction.equals(jur)) over = r;
            else if (jur == null || jur.isBlank()) def = r;
        }
        Map<String, Object> rec = over != null ? over : def;
        if (rec == null || !(rec.get("payload") instanceof Map<?, ?> p)) return false;
        return Boolean.TRUE.equals(p.get("applicant")) || "true".equalsIgnoreCase(String.valueOf(p.get("applicant")));
    }

    public void invalidate() {
        cache.clear();
    }

    /** The ACTIVE records of a master; null when unreadable with no snapshot, empty when read and empty. */
    @SuppressWarnings("unchecked")
    public List<Map<String, Object>> records(String type) {
        Snapshot s = cache.get(type);
        if (s != null && s.until().isAfter(Instant.now())) return s.records();
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            log.warn("{} read inside an open transaction — no HTTP call is made while the connection is held", type);
            return s == null ? null : s.records();
        }
        try {
            List<Map<String, Object>> recs = client.get().uri("/api/masters/{t}", type).retrieve().body(List.class);
            Snapshot fresh = new Snapshot(recs == null ? List.of() : recs, Instant.now().plusSeconds(ttlSeconds));
            cache.put(type, fresh);
            return fresh.records();
        } catch (Exception e) {
            if (s != null) {
                log.warn("{} refresh failed ({}); serving stale", type, e.getMessage());
                return s.records();
            }
            log.warn("{} could not be read and no snapshot is held ({})", type, e.getMessage());
            return null;
        }
    }

    private static String str(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }

    private record Snapshot(List<Map<String, Object>> records, Instant until) {
    }
}
