package com.helix.risk.service;

import com.helix.common.web.ApiException;
import com.helix.risk.client.RatingSystemClient;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Which rating is the rating OF RECORD in a jurisdiction (roadmap D1) — read from the governed
 * {@code RATING_SYSTEM_OF_RECORD} master, never from code:
 *
 * <ul>
 *   <li>{@code INTERNAL_OF_RECORD} — Helix's own rating (scorecard / model of record) is authoritative; an ingested
 *       grade from the bank's system is a reference view beside it. This is today's behaviour, byte-identical.</li>
 *   <li>{@code EXTERNAL_OF_RECORD} — the bank's system's ingested grade (or an authorised override / fallback of it)
 *       is authoritative for routing, capital and pricing; Helix's rating is the challenger.</li>
 * </ul>
 *
 * <p>The answer is cached for {@code helix.risk.internal-rating.mode-cache-ms} (default 3 s) so the summary every
 * service reads does not call config-service each time. {@code basis} says where the answer came from:
 * {@code MASTER} (the active record), {@code BUILT_IN_DEFAULT} (no record for the jurisdiction: INTERNAL),
 * {@code STALE_LAST_KNOWN} (config-service unreachable; the last answer read is kept, so an outage never flips the
 * lane of record) or {@code CONFIG_UNREACHABLE_DEFAULT} (unreachable and never read: INTERNAL, logged).</p>
 */
@Component
public class RatingSystemModes {

    public static final String INTERNAL = "INTERNAL_OF_RECORD";
    public static final String EXTERNAL = "EXTERNAL_OF_RECORD";
    public static final String TYPE = "RATING_SYSTEM_OF_RECORD";

    private static final Logger log = LoggerFactory.getLogger(RatingSystemModes.class);

    public record Mode(String jurisdiction, String mode, String systemCode, String basis, Long recordId,
                       Integer recordVersion, long readAtMillis) {
        public boolean external() {
            return EXTERNAL.equals(mode);
        }

        public Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("jurisdiction", jurisdiction);
            m.put("mode", mode);
            m.put("systemCode", systemCode);
            m.put("basis", basis);
            m.put("masterType", TYPE);
            m.put("recordId", recordId);
            m.put("recordVersion", recordVersion);
            return m;
        }
    }

    private final RatingSystemClient client;
    private final long ttlMs;
    private final Map<String, Mode> cache = new ConcurrentHashMap<>();

    public RatingSystemModes(RatingSystemClient client,
                             @Value("${helix.risk.internal-rating.mode-cache-ms:3000}") long ttlMs) {
        this.client = client;
        this.ttlMs = ttlMs;
    }

    public Mode modeFor(String jurisdiction) {
        String jur = jurisdiction == null || jurisdiction.isBlank() ? "" : jurisdiction.trim();
        long now = System.currentTimeMillis();
        Mode cached = cache.get(jur);
        if (cached != null && now - cached.readAtMillis() < ttlMs) {
            return cached;
        }
        Mode fresh;
        try {
            fresh = jur.isEmpty() ? null : client.master(TYPE, jur)
                    .map(r -> {
                        Object m = r.payload() == null ? null : r.payload().get("mode");
                        String mode = EXTERNAL.equals(String.valueOf(m)) ? EXTERNAL : INTERNAL;
                        Object sys = r.payload() == null ? null : r.payload().get("systemCode");
                        return new Mode(jur, mode, sys == null ? null : String.valueOf(sys), "MASTER", r.id(),
                                r.version(), now);
                    })
                    .orElse(null);
            if (fresh == null) {
                fresh = new Mode(jur, INTERNAL, null, "BUILT_IN_DEFAULT", null, null, now);
            }
        } catch (ApiException e) {
            if (cached != null) {
                // Keep serving the last answer read: an outage must never flip which lane is of record.
                fresh = new Mode(cached.jurisdiction(), cached.mode(), cached.systemCode(), "STALE_LAST_KNOWN",
                        cached.recordId(), cached.recordVersion(), cached.readAtMillis());
                log.warn("RATING_SYSTEM_OF_RECORD for {} unreadable ({}); serving the last known mode {}", jur,
                        e.getMessage(), cached.mode());
                cache.put(jur, new Mode(fresh.jurisdiction(), fresh.mode(), fresh.systemCode(), fresh.basis(),
                        fresh.recordId(), fresh.recordVersion(), now));
                return fresh;
            }
            log.warn("RATING_SYSTEM_OF_RECORD for {} unreadable and never read ({}); INTERNAL_OF_RECORD assumed",
                    jur, e.getMessage());
            return new Mode(jur, INTERNAL, null, "CONFIG_UNREACHABLE_DEFAULT", null, null, now);
        }
        cache.put(jur, fresh);
        return fresh;
    }
}
