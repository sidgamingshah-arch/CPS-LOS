package com.helix.common.notify;

import com.helix.common.http.HelixRestClients;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;

/**
 * Resolves an {@code EMAIL_TEMPLATE} (and optional {@code NOTIFICATION_ROUTE}) master from
 * config-service, mirroring {@link com.helix.common.governance.AiGovernanceClient}: a
 * TTL-cached full-list fetch per master type, served stale on outage, never throwing. A
 * most-specific {@code (recordKey, jurisdiction)} record wins over the default (null
 * jurisdiction). Absent config-service base-url ⇒ this bean is not created and the
 * {@link NotificationService} degrades to a raw fallback body.
 */
@Component
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class NotificationTemplateResolver {

    private static final Logger log = LoggerFactory.getLogger(NotificationTemplateResolver.class);

    private final RestClient client;
    private final long ttlSeconds;
    private final Object lock = new Object();
    private volatile Snapshot templates;
    private volatile Snapshot routes;

    public NotificationTemplateResolver(@Value("${helix.config-service.base-url}") String baseUrl,
                                        @Value("${helix.notify.cache-ttl-seconds:10}") long ttlSeconds) {
        this.client = HelixRestClients.build("common.notification-template-resolver", baseUrl);
        this.ttlSeconds = ttlSeconds;
    }

    /** The resolved template {subject, body} for a key (+ optional jurisdiction), or empty. */
    public Optional<Template> template(String templateKey, String jurisdiction) {
        Map<String, Object> rec = pick(records("EMAIL_TEMPLATE", () -> templates, s -> templates = s),
                templateKey, jurisdiction);
        if (rec == null) return Optional.empty();
        Object payload = rec.get("payload");
        if (!(payload instanceof Map<?, ?> p)) return Optional.empty();
        Object subject = p.get("subject");
        Object body = p.get("body");
        return Optional.of(new Template(subject == null ? "" : String.valueOf(subject),
                body == null ? "" : String.valueOf(body)));
    }

    /**
     * Per-STAGE template binding (R9-G). An {@code EMAIL_TEMPLATE} record binds itself to one or
     * more lifecycle stages purely as DATA — its payload carries {@code stage: "SANCTIONED"} or
     * {@code stages: ["SANCTIONED","DISBURSED"]}. There is no code branch per stage and no new
     * master type: an administrator binds a template to a stage through the ordinary
     * maker-checker master edit, and the binding takes effect at the next cache refresh.
     *
     * <p>Resolution is most-specific-wins, exactly like {@link #template}: a record whose
     * {@code jurisdiction} equals the caller's beats a jurisdiction-agnostic default. Among equally
     * specific candidates the lowest {@code recordKey} wins so the answer is deterministic rather
     * than an accident of master ordering. Empty when nothing is bound — the caller then falls back
     * to the ordinary {@link #template} lookup / raw fallback body and never throws.</p>
     */
    public Optional<StageBinding> templateForStage(String stage, String jurisdiction) {
        if (stage == null || stage.isBlank()) return Optional.empty();
        List<StageBinding> all = stageBindings();
        StageBinding override = null;
        StageBinding def = null;
        for (StageBinding b : all) {
            if (!stage.equalsIgnoreCase(b.stage())) continue;
            boolean jurMatch = jurisdiction != null && !jurisdiction.isBlank()
                    && jurisdiction.equals(b.jurisdiction());
            if (jurMatch) {
                if (override == null || b.templateKey().compareTo(override.templateKey()) < 0) override = b;
            } else if (b.jurisdiction() == null || b.jurisdiction().isBlank()) {
                if (def == null || b.templateKey().compareTo(def.templateKey()) < 0) def = b;
            }
        }
        return Optional.ofNullable(override != null ? override : def);
    }

    /**
     * Every declared stage↔template binding across the {@code EMAIL_TEMPLATE} master, in a stable
     * (stage, templateKey) order. Feeds the stage-binding administration screen. Never throws; an
     * unreachable config-service yields an empty list (served stale where a snapshot exists).
     */
    public List<StageBinding> stageBindings() {
        List<Map<String, Object>> recs = records("EMAIL_TEMPLATE", () -> templates, s -> templates = s);
        if (recs == null) return List.of();
        List<StageBinding> out = new ArrayList<>();
        for (Map<String, Object> r : recs) {
            Object payload = r.get("payload");
            if (!(payload instanceof Map<?, ?> p)) continue;
            Object key = r.get("recordKey");
            if (key == null) continue;
            Object jur = r.get("jurisdiction");
            String jurStr = jur == null ? null : String.valueOf(jur);
            Object subject = p.get("subject");
            Object body = p.get("body");
            for (String stage : declaredStages(p)) {
                out.add(new StageBinding(stage, String.valueOf(key), jurStr,
                        subject == null ? "" : String.valueOf(subject),
                        body == null ? "" : String.valueOf(body)));
            }
        }
        out.sort(Comparator.comparing(StageBinding::stage).thenComparing(StageBinding::templateKey));
        return List.copyOf(out);
    }

    /** The stage names a template payload declares via {@code stage} and/or {@code stages}. */
    private static List<String> declaredStages(Map<?, ?> payload) {
        List<String> stages = new ArrayList<>();
        Object single = payload.get("stage");
        if (single != null && !String.valueOf(single).isBlank()) {
            stages.add(String.valueOf(single).trim().toUpperCase(Locale.ROOT));
        }
        Object many = payload.get("stages");
        if (many instanceof List<?> l) {
            for (Object o : l) {
                if (o == null || String.valueOf(o).isBlank()) continue;
                String s = String.valueOf(o).trim().toUpperCase(Locale.ROOT);
                if (!stages.contains(s)) stages.add(s);
            }
        }
        return stages;
    }

    /** Recipient roles for an event from the NOTIFICATION_ROUTE master (recordKey = eventType), or empty. */
    @SuppressWarnings("unchecked")
    public List<String> recipientRoles(String eventType, String jurisdiction) {
        Map<String, Object> rec = pick(records("NOTIFICATION_ROUTE", () -> routes, s -> routes = s),
                eventType, jurisdiction);
        if (rec == null) return List.of();
        Object payload = rec.get("payload");
        if (!(payload instanceof Map<?, ?> p)) return List.of();
        Object roles = ((Map<String, Object>) p).get("roles");
        return roles instanceof List<?> l ? l.stream().map(String::valueOf).toList() : List.of();
    }

    /**
     * Optional auto-reminder policy for an event from the NOTIFICATION_ROUTE master payload
     * ({@code {reminderEveryHours, maxReminders}}); empty when the route carries neither/partial
     * config or the value is malformed. Never throws.
     */
    public Optional<ReminderPolicy> reminderPolicy(String eventType, String jurisdiction) {
        Map<String, Object> rec = pick(records("NOTIFICATION_ROUTE", () -> routes, s -> routes = s),
                eventType, jurisdiction);
        if (rec == null) return Optional.empty();
        Object payload = rec.get("payload");
        if (!(payload instanceof Map<?, ?> p)) return Optional.empty();
        Integer every = asInt(p.get("reminderEveryHours"));
        Integer max = asInt(p.get("maxReminders"));
        if (every == null || max == null || every < 0 || max <= 0) return Optional.empty();
        return Optional.of(new ReminderPolicy(every, max));
    }

    private static Integer asInt(Object v) {
        if (v instanceof Number n) return n.intValue();
        if (v instanceof String s && !s.isBlank()) {
            try {
                return Integer.valueOf(s.trim());
            } catch (NumberFormatException ignored) {
                return null;
            }
        }
        return null;
    }

    public void invalidate() {
        templates = null;
        routes = null;
    }

    /**
     * Make the next lookup re-fetch while KEEPING both snapshots: a re-fetch that fails serves them stale, exactly as
     * a lapsed TTL does. The cache bus's resync after a (re)LISTEN uses this, never {@link #invalidate}, so a
     * reconnect during a config-service outage never leaves a notice with no route roles or no applicant template.
     */
    public void expire() {
        Snapshot t = templates;
        if (t != null) templates = new Snapshot(t.records, Instant.EPOCH);
        Snapshot r = routes;
        if (r != null) routes = new Snapshot(r.records, Instant.EPOCH);
    }

    private Map<String, Object> pick(List<Map<String, Object>> recs, String key, String jurisdiction) {
        if (recs == null) return null;
        Map<String, Object> override = null, def = null;
        for (Map<String, Object> r : recs) {
            if (!key.equals(r.get("recordKey"))) continue;
            Object jur = r.get("jurisdiction");
            String jurStr = jur == null ? null : String.valueOf(jur);
            if (jurisdiction != null && !jurisdiction.isBlank() && jurisdiction.equals(jurStr)) {
                override = r;
            } else if (jurStr == null || jurStr.isBlank()) {
                def = r;
            }
        }
        return override != null ? override : def;
    }

    private List<Map<String, Object>> records(String masterType, java.util.function.Supplier<Snapshot> get,
                                              java.util.function.Consumer<Snapshot> set) {
        Snapshot s = get.get();
        if (s != null && s.until.isAfter(Instant.now())) return s.records;
        synchronized (lock) {
            s = get.get();
            if (s != null && s.until.isAfter(Instant.now())) return s.records;
            try {
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> recs = client.get().uri("/api/masters/{t}", masterType)
                        .retrieve().body(List.class);
                Snapshot fresh = new Snapshot(recs == null ? List.of() : recs,
                        Instant.now().plusSeconds(ttlSeconds));
                set.accept(fresh);
                return fresh.records;
            } catch (Exception e) {
                if (s != null) {
                    log.warn("{} refresh failed ({}); serving stale", masterType, e.getMessage());
                    return s.records;
                }
                log.warn("{} fetch failed and no snapshot ({})", masterType, e.getMessage());
                return null;
            }
        }
    }

    public record Template(String subject, String body) { }

    /**
     * One stage↔template binding declared by an {@code EMAIL_TEMPLATE} master record's payload
     * ({@code stage} / {@code stages}). {@code jurisdiction} is null for the shared default.
     */
    public record StageBinding(String stage, String templateKey, String jurisdiction,
                               String subject, String body) { }

    /** Auto-reminder cadence/cap for an event ({@code reminderEveryHours} 0 = every sweep). */
    public record ReminderPolicy(int reminderEveryHours, int maxReminders) { }

    private record Snapshot(List<Map<String, Object>> records, Instant until) { }
}
