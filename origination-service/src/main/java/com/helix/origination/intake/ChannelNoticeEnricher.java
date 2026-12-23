package com.helix.origination.intake;

import com.helix.common.notify.LifecycleNotice;
import com.helix.common.notify.LifecycleNoticeEnricher;
import com.helix.common.notify.NoticeMasterReader;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme I: who an internal {@code CHANNEL_DUPLICATE} notice goes to, read at DELIVERY time. The RM of record of the
 * counterparty, read LIVE from counterparty-service (an outage throws: the notice stays PENDING and is retried, never
 * sent to fewer people). With no RM of record (a channel prospect is unowned until a CLAIM / REASSIGN is accepted), the
 * roles the route names in {@code NOTIFICATION_ROUTE/CHANNEL_DUPLICATE.payload.unownedRoles} (seeded RM_HEAD) — an
 * unreadable route throws too.
 */
@Component
public class ChannelNoticeEnricher implements LifecycleNoticeEnricher {

    private final ChannelCounterpartyClient counterparties;
    private final ObjectProvider<NoticeMasterReader> masters;

    public ChannelNoticeEnricher(ChannelCounterpartyClient counterparties, ObjectProvider<NoticeMasterReader> masters) {
        this.counterparties = counterparties;
        this.masters = masters;
    }

    @Override
    public boolean supports(LifecycleNotice notice) {
        return notice != null && ChannelSupport.DUPLICATE_EVENT.equals(notice.getEventType());
    }

    @Override
    public Enrichment enrich(LifecycleNotice notice) {
        String cpRef = notice.getCounterpartyRef();
        if (cpRef == null || cpRef.isBlank()) {
            return new Enrichment(null, List.of(), unowned(), Map.of("rmOfRecord", "the notice names no counterparty"));
        }
        Map<String, Object> cp = counterparties.counterparty(cpRef);   // throws on an outage: retried
        Object rm = cp == null ? null : cp.get("rmId");
        if (rm != null && !String.valueOf(rm).isBlank()) {
            Map<String, Object> v = new LinkedHashMap<>();
            v.put("rmOfRecord", String.valueOf(rm).strip());
            return new Enrichment(cpRef, List.of(String.valueOf(rm).strip()), v, Map.of());
        }
        Map<String, Object> v = unowned();
        return new Enrichment(cpRef, List.of(), v, Map.of("rmOfRecord", "counterparty " + cpRef + " has no RM of record"));
    }

    private Map<String, Object> unowned() {
        NoticeMasterReader m = masters.getIfAvailable();
        if (m == null) throw new IllegalStateException("config-service is not configured, so the notice's roles are unknown");
        List<Map<String, Object>> routes = m.records("NOTIFICATION_ROUTE");
        if (routes == null) {
            throw new IllegalStateException("NOTIFICATION_ROUTE could not be read, so who receives an unowned duplicate"
                    + " notice is unknown");
        }
        List<String> roles = new ArrayList<>();
        for (Map<String, Object> r : routes) {
            if (!ChannelSupport.DUPLICATE_EVENT.equals(String.valueOf(r.get("recordKey")))) continue;
            if (r.get("jurisdiction") != null && !String.valueOf(r.get("jurisdiction")).isBlank()) continue;
            if (r.get("payload") instanceof Map<?, ?> p && p.get("unownedRoles") instanceof List<?> l) {
                for (Object o : l) if (o != null && !String.valueOf(o).isBlank()) roles.add(String.valueOf(o).strip());
            }
        }
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("addressedRoles", roles);
        v.put("rmOfRecord", "none");
        return v;
    }
}
