package com.helix.counterparty.aaconsent;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * Week U3 (lane d): one transition of an Account Aggregator consent — append-only (nothing ever updates or deletes a
 * row), gap-free {@code seq} per consent, saying who (a person, or {@code system.counterparty-service} for a derived
 * expiry or a withdrawn CONSENT_RECORD) and why. A trail like {@code audit_events}: never in any retention scope.
 */
@Entity
@Table(name = "aa_consent_events")
@Getter
@Setter
public class AaConsentEvent {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "consent_id", nullable = false)
    private Long consentId;

    @Column(name = "consent_ref", nullable = false, length = 40)
    private String consentRef;

    @Column(nullable = false)
    private Integer seq;

    @Column(name = "from_status", length = 20)
    private String fromStatus;

    @Column(name = "to_status", nullable = false, length = 20)
    private String toStatus;

    @Column(nullable = false, length = 120)
    private String actor;

    @Column(name = "actor_type", nullable = false, length = 10)
    private String actorType;

    @Column(nullable = false, length = 40)
    private String source;

    @Column(length = 4000)
    private String reason;

    @Column(name = "occurred_at", nullable = false)
    private Instant occurredAt;
}
