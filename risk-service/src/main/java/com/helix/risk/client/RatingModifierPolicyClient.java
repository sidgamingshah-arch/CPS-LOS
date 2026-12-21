package com.helix.risk.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * Resolves the {@code RATING_MODIFIER_POLICY} master (config-service) that bounds every rating
 * modifier: the maximum uplift per kind, whether an uplift may cross investment grade, the
 * guarantee/government coverage thresholds, the parent-support method and the credit-policy notch
 * catalogue. <b>Every figure the modifier engine uses comes from here</b> — nothing is hard-coded in
 * Java, so a regime is an overlay record rather than a code branch.
 *
 * <p><b>Resolution precedence</b> over the active records (most specific first):</p>
 * <ol>
 *   <li>{@code recordKey = <segment>} with a matching {@code jurisdiction}</li>
 *   <li>{@code recordKey = "default"} with a matching {@code jurisdiction}</li>
 *   <li>{@code recordKey = <segment>} with no jurisdiction (the default line)</li>
 *   <li>{@code recordKey = "default"} with no jurisdiction</li>
 * </ol>
 * <p>Jurisdiction is deliberately the STRONGER axis: a regulator's overlay must not be shadowed by
 * a segment record authored for the default line.</p>
 *
 * <p><b>Outage behaviour is deliberately NOT fail-soft.</b> Every other risk client degrades to a
 * conservative built-in default, because its job is to keep the deterministic figure path running.
 * This one bounds a movement OF the grade of record, so a built-in default would be exactly the
 * hard-coded figure the design forbids — and an empty answer from an unreachable config-service is
 * indistinguishable from "this bank grants no uplift". A transport failure with no cached snapshot
 * therefore raises {@code 502 BAD_GATEWAY}: no policy, no modifier. A previously fetched snapshot is
 * served stale on a refresh failure (the {@code ActorDirectory} pattern), so a blip does not stop
 * work in progress.</p>
 */
@Component
public class RatingModifierPolicyClient {

    private static final Logger log = LoggerFactory.getLogger(RatingModifierPolicyClient.class);

    /** The master type this client reads — also stamped on every modifier as its provenance. */
    public static final String MASTER_TYPE = "RATING_MODIFIER_POLICY";

    /** The catch-all record key, used when no segment-specific record exists. */
    public static final String DEFAULT_KEY = "default";

    private final RestClient client;
    private final long ttlSeconds;
    private final Object refreshLock = new Object();
    private volatile Snapshot snapshot;   // null until the first successful fetch

    public RatingModifierPolicyClient(@Value("${helix.config-service.base-url}") String baseUrl,
                                      @Value("${helix.rating-modifier.cache-ttl-seconds:5}") long ttlSeconds) {
        this.client = HelixRestClients.build("risk.config", baseUrl);
        this.ttlSeconds = ttlSeconds;
    }

    /** One resolved policy record, with the provenance every modifier row pins. */
    public record ResolvedPolicy(String masterType, String recordKey, String jurisdiction,
                                 int version, Map<String, Object> payload) {

        /** The nested policy section for a modifier kind (never null). */
        @SuppressWarnings("unchecked")
        public Map<String, Object> section(String key) {
            Object v = payload == null ? null : payload.get(key);
            return v instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        }
    }

    /**
     * The policy in force for a (jurisdiction, segment), or {@code null} when config-service
     * answered but holds no {@code RATING_MODIFIER_POLICY} record at all (the caller turns that into
     * a 409 naming the missing master).
     *
     * @throws ApiException 502 when config-service cannot be reached and nothing is cached.
     */
    public ResolvedPolicy resolve(String jurisdiction, String segment) {
        List<Map<String, Object>> recs = records();
        if (recs.isEmpty()) {
            return null;
        }
        Map<String, Object> chosen = choose(recs, jurisdiction, segment);
        if (chosen == null) {
            return null;
        }
        Object payload = chosen.get("payload");
        return new ResolvedPolicy(MASTER_TYPE,
                str(chosen.get("recordKey"), DEFAULT_KEY),
                blankToNull(str(chosen.get("jurisdiction"), "")),
                (int) num(chosen.get("version"), 0),
                payload instanceof Map<?, ?> ? castMap(payload) : Map.of());
    }

    // ------------------------------------------------------------------ record selection

    private Map<String, Object> choose(List<Map<String, Object>> recs, String jurisdiction, String segment) {
        Map<String, Object> segJur = null, defJur = null, segDefault = null, defDefault = null;
        for (Map<String, Object> rec : recs) {
            if (!"ACTIVE".equalsIgnoreCase(str(rec.get("status"), "ACTIVE"))) {
                continue;   // /api/masters/{type} serves ACTIVE only; belt-and-braces if that changes
            }
            String key = str(rec.get("recordKey"), "");
            String jur = str(rec.get("jurisdiction"), "").trim();
            // Case-INSENSITIVE on both axes, matching the sibling RatingValidityPolicyClient. A
            // case-sensitive jurisdiction test would silently drop an "in-rbi"-cased regime overlay
            // onto the LOOSER default line — a stricter regime quietly not applying is the worst
            // possible failure mode for a record that bounds a movement of the grade of record.
            boolean jurMatch = jurisdiction != null && !jurisdiction.isBlank()
                    && jurisdiction.trim().equalsIgnoreCase(jur);
            boolean segMatch = segment != null && !segment.isBlank() && segment.equalsIgnoreCase(key);
            boolean defKey = DEFAULT_KEY.equalsIgnoreCase(key);
            if (segMatch && jurMatch && segJur == null) segJur = rec;
            else if (defKey && jurMatch && defJur == null) defJur = rec;
            else if (segMatch && jur.isEmpty() && segDefault == null) segDefault = rec;
            else if (defKey && jur.isEmpty() && defDefault == null) defDefault = rec;
        }
        if (segJur != null) return segJur;
        if (defJur != null) return defJur;
        if (segDefault != null) return segDefault;
        return defDefault;
    }

    // ------------------------------------------------------------------ TTL-cached snapshot

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> records() {
        Snapshot s = snapshot;
        if (s != null && s.until().isAfter(Instant.now())) {
            return s.records();
        }
        synchronized (refreshLock) {
            s = snapshot;
            if (s != null && s.until().isAfter(Instant.now())) {
                return s.records();
            }
            try {
                List<Map<String, Object>> recs = client.get()
                        .uri("/api/masters/{t}", MASTER_TYPE)
                        .retrieve()
                        .body(List.class);
                Snapshot fresh = new Snapshot(recs == null ? List.of() : recs,
                        Instant.now().plusSeconds(ttlSeconds));
                snapshot = fresh;
                return fresh.records();
            } catch (Exception e) {
                if (s != null) {
                    log.warn("{} refresh failed ({}); serving the cached snapshot", MASTER_TYPE, e.getMessage());
                    return s.records();
                }
                // No snapshot ever fetched: an empty list here would be indistinguishable from
                // "this bank grants no uplift", and inventing a default would hard-code the very
                // figures the policy owns. Refuse loudly instead.
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "config-service unavailable for the " + MASTER_TYPE + " master ("
                                + UpstreamErrors.reason("config-service", e) + ") — a rating modifier cannot be computed without "
                                + "its policy, and no figure is defaulted in code");
            }
        }
    }

    private record Snapshot(List<Map<String, Object>> records, Instant until) {
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> castMap(Object o) {
        return (Map<String, Object>) o;
    }

    private static String str(Object o, String fallback) {
        return o == null ? fallback : String.valueOf(o);
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s;
    }

    private static double num(Object o, double fallback) {
        if (o instanceof Number n) return n.doubleValue();
        try {
            return Double.parseDouble(String.valueOf(o).trim());
        } catch (RuntimeException e) {
            return fallback;
        }
    }
}
