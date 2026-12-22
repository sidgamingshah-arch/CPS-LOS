package com.helix.common.audit;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Writes immutable audit events. Insert-only by design (PRD §9, §11 governance):
 * there is deliberately no update or delete path. Audit writes join the caller's
 * transaction (SQLite is single-writer), so they share its connection.
 */
@Service
public class AuditService {

    private final AuditEventRepository repository;
    private final String serviceName;

    public AuditService(AuditEventRepository repository,
                        @Value("${spring.application.name:helix-service}") String serviceName) {
        this.repository = repository;
        this.serviceName = serviceName;
    }

    /** Record an action performed by a named human actor. */
    @Transactional
    public AuditEvent human(String actor, String eventType, String subjectType, String subjectId,
                            String summary, Map<String, Object> detail) {
        return write(actor, "HUMAN", eventType, subjectType, subjectId, summary, detail);
    }

    /** Record an action performed by an AI capability (governed, never credit-binding). */
    @Transactional
    public AuditEvent ai(String capability, String eventType, String subjectType, String subjectId,
                         String summary, Map<String, Object> detail) {
        return write(capability, "AI", eventType, subjectType, subjectId, summary, detail);
    }

    /**
     * Record an ADVISORY action whose attribution depends on whether a model actually answered.
     *
     * <h2>Why this exists</h2>
     * <p>Every advisory path in the platform has two branches: a model drafts the output, or the
     * deterministic fallback does. Each one records which branch ran, as {@code llmDrafted} in its
     * own detail — and then stamped {@link #ai} either way. Since {@code config/llm.yml} ships
     * {@code provider: ${HELIX_LLM_PROVIDER:none}} and {@code NoneLlmClient} is what every
     * capability resolves to by default, that means the trail recorded {@code actorType = AI} for
     * runs in which nothing but deterministic Java executed — on the shipped configuration the
     * regression, the demo and any evaluation deployment run under.</p>
     *
     * <p>A false AI attribution is worse than no attribution. It manufactures evidence of a model
     * decision that never happened, on a platform whose stated promise is that the trail
     * distinguishes HUMAN / AI / SYSTEM, and an examiner reading it would see proof of exactly the
     * thing the product promises does not occur.</p>
     *
     * <h2>Why a shared primitive rather than a ternary at each site</h2>
     * <p>There are ~50 of these calls across six services. A ternary at each is ~50 chances to get
     * the detail keys wrong, and — more to the point — {@link #engine} stamps the actor as the
     * literal {@code "engine"}, so the naive rewrite silently DROPS the governed capability that
     * authorised the call. An auditor then cannot join a SYSTEM-stamped advisory event back to the
     * AI_GOVERNANCE master that permitted it. This method keeps {@code capability} on the detail of
     * BOTH branches, because "no model was called" and "this ran under the capability that may call
     * one" are both true and both needed.</p>
     *
     * @param modelCalled whether a model actually produced this output on THIS run — the caller's
     *                    own {@code llmDrafted}, never a guess about configuration
     * @param capability  the governed AI capability that authorised the call, recorded on both
     *                    branches and used as the actor when a model did answer
     */
    @Transactional
    public AuditEvent advisory(boolean modelCalled, String capability, String eventType,
                               String subjectType, String subjectId, String summary,
                               Map<String, Object> detail) {
        // Copied into a mutable map: callers build details with Map.of(...), which is immutable and
        // also rejects null values, so neither put() nor a null-tolerant merge works on the original.
        Map<String, Object> d = new java.util.LinkedHashMap<>();
        if (detail != null) d.putAll(detail);
        d.put("capability", capability);
        d.put("modelCall", modelCalled);
        return modelCalled
                ? write(capability, "AI", eventType, subjectType, subjectId, summary, d)
                : write("engine", "SYSTEM", eventType, subjectType, subjectId, summary, d);
    }

    /** Record a deterministic action performed by the engine (capital/ECL computation). */
    @Transactional
    public AuditEvent engine(String eventType, String subjectType, String subjectId,
                             String summary, Map<String, Object> detail) {
        return write("engine", "SYSTEM", eventType, subjectType, subjectId, summary, detail);
    }

    /**
     * Record an action originated by an EXTERNAL party (a customer / vendor acting through the
     * tokened self-service portal). The {@code actorType} is stamped {@code EXTERNAL} — never
     * {@code HUMAN} — because it is NOT a named-human action inside the bank: possession of the
     * one-time portal token is the only credential, so the trail must not dress it up as an
     * internal user. Mirrors the {@code EXTERNAL} authorType on the query message log.
     */
    /**
     * A SYSTEM act by a NAMED service principal (BDB H.3, e.g. {@code system.auto-decision}) — the
     * trail names which engine acted, not the generic {@code engine}. A blank principal is "engine".
     */
    @Transactional
    public AuditEvent system(String principal, String eventType, String subjectType, String subjectId,
                             String summary, Map<String, Object> detail) {
        return write(principal == null || principal.isBlank() ? "engine" : principal, "SYSTEM",
                eventType, subjectType, subjectId, summary, detail);
    }

    @Transactional
    public AuditEvent external(String actor, String eventType, String subjectType, String subjectId,
                               String summary, Map<String, Object> detail) {
        return write(actor == null || actor.isBlank() ? "external" : actor, "EXTERNAL",
                eventType, subjectType, subjectId, summary, detail);
    }

    private AuditEvent write(String actor, String actorType, String eventType, String subjectType,
                             String subjectId, String summary, Map<String, Object> detail) {
        AuditEvent event = new AuditEvent();
        event.setService(serviceName);
        event.setActor(actor);
        event.setActorType(actorType);
        event.setEventType(eventType);
        event.setSubjectType(subjectType);
        event.setSubjectId(subjectId);
        event.setSummary(summary);
        event.setDetail(detail == null ? Map.of() : detail);
        return repository.save(event);
    }

    /** Theme R: audit events per actor in this service since {@code since} (counts, actor type, the latest). */
    @Transactional(readOnly = true)
    public java.util.Map<String, Object> actsByActor(java.time.Instant since) {
        java.util.List<java.util.Map<String, Object>> rows = new java.util.ArrayList<>();
        for (Object[] r : repository.actsByActorSince(since)) {
            java.util.Map<String, Object> m = new java.util.LinkedHashMap<>();
            m.put("actor", r[0]);
            m.put("actorType", r[1]);
            m.put("acts", ((Number) r[2]).longValue());
            m.put("lastActAt", r[3] == null ? null : r[3].toString());
            rows.add(m);
        }
        rows.sort(java.util.Comparator.comparing(m -> String.valueOf(m.get("actor"))));
        java.util.Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("service", serviceName);
        out.put("since", since.toString());
        out.put("actors", rows);
        return out;
    }

    @Transactional(readOnly = true)
    public List<AuditEvent> forSubject(String subjectType, String subjectId) {
        return repository.findBySubjectTypeAndSubjectIdOrderByOccurredAtDesc(subjectType, subjectId);
    }

    @Transactional(readOnly = true)
    public List<AuditEvent> recent() {
        return repository.findTop200ByOrderByOccurredAtDesc();
    }

    /**
     * Filtered audit search (examiner-ready). All arguments are optional; with none supplied this is
     * byte-identical to {@link #recent()}. {@code actor} is the USER-NAME filter (contains,
     * case-insensitive). {@code q} is a free-text COUNTERPARTY / text filter — it matches the event
     * summary (where counterparty names appear), the subject id and the actor — so a counterparty can
     * be found by name or reference. {@code subjectType}/{@code subjectId} scope precisely; {@code
     * eventType}/{@code actorType} narrow by kind; {@code from}/{@code to} bound the time window
     * (ISO-8601 instant or {@code yyyy-MM-dd}). Filtering is over a bounded recent window.
     */
    @Transactional(readOnly = true)
    /** Theme M: the latest (≤ 1000) events of one exact type, newest first. */
    public List<AuditEvent> latestOfType(String eventType) {
        return repository.findTop1000ByEventTypeOrderByOccurredAtDesc(eventType);
    }

    /** Theme M: how many events of one exact type this service holds. */
    public long countOfType(String eventType) {
        return repository.countByEventType(eventType);
    }

    public List<AuditEvent> search(String actor, String eventType, String actorType,
                                   String subjectType, String subjectId, String q,
                                   String from, String to, Integer limit) {
        if (blank(actor) && blank(eventType) && blank(actorType) && blank(subjectType)
                && blank(subjectId) && blank(q) && blank(from) && blank(to)) {
            return recent();
        }
        List<AuditEvent> base = (!blank(subjectType) && !blank(subjectId))
                ? repository.findBySubjectTypeAndSubjectIdOrderByOccurredAtDesc(subjectType.trim(), subjectId.trim())
                : repository.findTop1000ByOrderByOccurredAtDesc();
        String actorL = lower(actor), eventL = lower(eventType), typeL = lower(actorType);
        String subTypeL = lower(subjectType), subIdL = lower(subjectId), qL = lower(q);
        Instant fromI = parseInstant(from, false), toI = parseInstant(to, true);
        int cap = (limit == null || limit <= 0) ? 200 : Math.min(limit, 1000);
        List<AuditEvent> out = new ArrayList<>();
        for (AuditEvent e : base) {
            if (actorL != null && !containsCi(e.getActor(), actorL)) continue;
            if (eventL != null && !containsCi(e.getEventType(), eventL)) continue;
            if (typeL != null && !typeL.equals(lower(e.getActorType()))) continue;
            if (subTypeL != null && !containsCi(e.getSubjectType(), subTypeL)) continue;
            if (subIdL != null && !containsCi(e.getSubjectId(), subIdL)) continue;
            if (qL != null && !(containsCi(e.getSummary(), qL) || containsCi(e.getSubjectId(), qL)
                    || containsCi(e.getActor(), qL) || containsCi(e.getEventType(), qL))) continue;
            Instant at = e.getOccurredAt();
            if (fromI != null && (at == null || at.isBefore(fromI))) continue;
            if (toI != null && (at == null || at.isAfter(toI))) continue;
            out.add(e);
            if (out.size() >= cap) break;
        }
        return out;
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    private static String lower(String s) {
        return blank(s) ? null : s.trim().toLowerCase(Locale.ROOT);
    }

    private static boolean containsCi(String hay, String needleLower) {
        return hay != null && hay.toLowerCase(Locale.ROOT).contains(needleLower);
    }

    /** Lenient bound parse: ISO-8601 instant, else {@code yyyy-MM-dd} (start-of-day, or end-of-day when {@code endOfDay}). */
    private static Instant parseInstant(String s, boolean endOfDay) {
        if (blank(s)) return null;
        try {
            return Instant.parse(s.trim());
        } catch (Exception ignore) {
            try {
                LocalDate d = LocalDate.parse(s.trim());
                return endOfDay ? d.plusDays(1).atStartOfDay(ZoneOffset.UTC).toInstant().minusMillis(1)
                                : d.atStartOfDay(ZoneOffset.UTC).toInstant();
            } catch (Exception ignore2) {
                return null;   // unparseable bound is ignored, not an error
            }
        }
    }
}
