package com.helix.decision.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * BDB H.7: one channel's request for an instant decision (decision V99.8.210). APPEND-ONLY. Refs and codes only — never a
 * name, an identifier or a free-text customer field — so it holds no personal data and needs no PersonalDataCatalog
 * entry. {@code internalOutcome} is the bank's (AUTO_DECLINE / AUTO_APPROVE / REFER / REPLAYED / OFF / BUSY / ERROR);
 * the channel is shown only {@code channelView}.
 */
@Entity
@Table(name = "channel_decisions")
@Getter
@Setter
public class ChannelDecision {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "request_id", nullable = false, length = 60)
    private String requestId;

    @Column(name = "application_reference", nullable = false, length = 60)
    private String applicationReference;

    @Column(name = "channel", nullable = false, length = 40)
    private String channel;

    @Column(name = "external_ref", length = 120)
    private String externalRef;

    /** The API client that asked ({@code apiclient.<clientId>}). */
    @Column(name = "principal", nullable = false, length = 120)
    private String principal;

    @Column(name = "internal_outcome", nullable = false, length = 30)
    private String internalOutcome;

    @Column(name = "replayed", nullable = false)
    private boolean replayed;

    @Column(name = "decision_id")
    private Long decisionId;

    @Column(name = "auto_decision_id")
    private Long autoDecisionId;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(name = "missing_items", length = 4000)
    private List<String> missingItems = new ArrayList<>();

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(name = "refer_reasons", length = 4000)
    private List<String> referReasons = new ArrayList<>();

    /** A route refusal or an upstream failure, stated for bank users (never shown to the channel). */
    @Column(name = "refusal", length = 2000)
    private String refusal;

    @Column(name = "channel_status", nullable = false, length = 30)
    private String channelStatus;

    /** Exactly what the channel was shown. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(name = "channel_view", length = 4000)
    private Map<String, Object> channelView;

    @Column(name = "latency_ms", nullable = false)
    private long latencyMs;

    @Column(name = "budget_ms", nullable = false)
    private long budgetMs;

    @Column(name = "within_budget", nullable = false)
    private boolean withinBudget;

    @Column(name = "received_at")
    private Instant receivedAt;

    @Column(name = "answered_at")
    private Instant answeredAt;

    /**
     * V99.8.260: on a request that ran the automated lane (or reached the route and was refused) and was answered
     * REFER, the SHA-256 of the facts it was formed on; a repeat on the same facts within the window is answered from
     * it without the lane. Null on every other row (a repeat itself included, so the window never extends).
     */
    @Column(name = "facts_key", length = 64)
    private String factsKey;
}
