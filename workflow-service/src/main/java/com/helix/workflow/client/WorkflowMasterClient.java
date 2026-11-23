package com.helix.workflow.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Supplier;

/**
 * Reads the case-management masters from config-service's generic Master-Data
 * engine ({@code /api/masters/{type}}). Two types drive assignment:
 * <ul>
 *   <li>{@code ASSIGNMENT_POOL} — keyed by {@code queueKey}, payload
 *       {@code {members, roles, supervisors, strategy, tatStartsOn, slaHours}}.</li>
 *   <li>{@code OOO_CALENDAR} — keyed by {@code actor}, payload
 *       {@code {from, to, delegateTo}}.</li>
 * </ul>
 * Degrades gracefully: a config-service outage yields an empty list (treat the
 * pool as empty / nobody OOO), exactly like the sibling {@code ConfigMasterClient}
 * pattern — assignment must never hard-fail on a masters outage.
 *
 * <p><b>Never an HTTP call inside a write transaction.</b> Every read is bounded (connect / read timeouts),
 * and a caller that is about to open a short write transaction on the single-connection SQLite pool first
 * takes a {@link #snapshot} OUTSIDE it and runs the transaction {@link #pinned} to that snapshot: inside
 * the pinned scope every read is answered from the snapshot and no request leaves the process (a type the
 * snapshot does not hold reads as empty, the same conservative answer as an outage).</p>
 */
@Component
public class WorkflowMasterClient {

    private static final Logger log = LoggerFactory.getLogger(WorkflowMasterClient.class);

    /** The types the assignment path reads (pool + out-of-office), prefetched before a write transaction. */
    public static final List<String> ASSIGNMENT_TYPES = List.of("ASSIGNMENT_POOL", "OOO_CALENDAR");

    private final RestClient config;

    /** The snapshot the current thread is pinned to (inside a write transaction), else null. */
    private final ThreadLocal<Map<String, List<MasterRecordDto>>> pinned = new ThreadLocal<>();

    public WorkflowMasterClient(@Value("${helix.config-service.base-url}") String baseUrl,
                                @Value("${helix.workflow.masters.connect-timeout-ms:2000}") long connectMs,
                                @Value("${helix.workflow.masters.read-timeout-ms:3000}") long readMs) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(Duration.ofMillis(connectMs));
        factory.setReadTimeout(Duration.ofMillis(readMs));
        this.config = RestClient.builder().baseUrl(baseUrl).requestFactory(factory).build();
    }

    /** Read {@code types} now (outside any transaction) for a later {@link #pinned} scope. */
    public Map<String, List<MasterRecordDto>> snapshot(List<String> types) {
        Map<String, List<MasterRecordDto>> snap = new LinkedHashMap<>();
        for (String t : types) snap.put(t, fetch(t));
        return snap;
    }

    /**
     * Run {@code work} with every master read answered from {@code snap} (no HTTP). A null snapshot runs
     * {@code work} unpinned. Nested scopes keep the outer snapshot.
     */
    public <T> T pinned(Map<String, List<MasterRecordDto>> snap, Supplier<T> work) {
        if (snap == null || pinned.get() != null) return work.get();
        pinned.set(snap);
        try {
            return work.get();
        } finally {
            pinned.remove();
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, String jurisdiction,
                                  java.util.Map<String, Object> payload, String status, int version) {
    }

    public List<MasterRecordDto> listActive(String type) {
        Map<String, List<MasterRecordDto>> snap = pinned.get();
        if (snap != null) {
            List<MasterRecordDto> held = snap.get(type);
            if (held == null) {
                log.warn("master {} was not prefetched for this write transaction — treating as empty"
                        + " (no HTTP call is made while the transaction is open)", type);
                return List.of();
            }
            return held;
        }
        return fetch(type);
    }

    private List<MasterRecordDto> fetch(String type) {
        try {
            MasterRecordDto[] arr = config.get().uri("/api/masters/{t}", type)
                    .retrieve().body(MasterRecordDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            log.warn("config-service master {} unavailable ({}) — treating as empty", type, e.getMessage());
            return List.of();
        }
    }

    /** The ASSIGNMENT_POOL record for a queue, if any is ACTIVE. */
    public Optional<MasterRecordDto> assignmentPool(String queueKey) {
        if (queueKey == null || queueKey.isBlank()) return Optional.empty();
        return listActive("ASSIGNMENT_POOL").stream()
                .filter(r -> queueKey.equalsIgnoreCase(r.recordKey()))
                .findFirst();
    }

    /** The OOO_CALENDAR record for an actor, if any is ACTIVE. */
    public Optional<MasterRecordDto> ooo(String actor) {
        if (actor == null || actor.isBlank()) return Optional.empty();
        return listActive("OOO_CALENDAR").stream()
                .filter(r -> actor.equalsIgnoreCase(r.recordKey()))
                .findFirst();
    }

    /**
     * The actorIds that report to {@code supervisor} per the {@code USER_HIERARCHY} master
     * (recordKey = actorId, payload {@code {supervisor, department, role}}). Best-effort and
     * DEFAULT-PERMISSIVE for the "view my team" inbox scope: an outage or an unmapped supervisor
     * yields an empty list, so team scope degrades to self-only (no regression).
     */
    public List<String> subordinatesOf(String supervisor) {
        if (supervisor == null || supervisor.isBlank()) return List.of();
        List<String> out = new ArrayList<>();
        for (MasterRecordDto r : listActive("USER_HIERARCHY")) {
            if (r.payload() == null) continue;
            Object sup = r.payload().get("supervisor");
            if (sup != null && supervisor.equalsIgnoreCase(String.valueOf(sup)) && r.recordKey() != null) {
                out.add(r.recordKey());
            }
        }
        return out;
    }
}
