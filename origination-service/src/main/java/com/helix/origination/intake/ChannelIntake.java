package com.helix.origination.intake;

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
 * Theme I: one accepted channel intake (origination V106.210). Refs, codes, hashes and verdicts ONLY — never a customer
 * name, an identifier or the raw payload — so it holds no personal data and needs no PersonalDataCatalog entry.
 * One row per (channel, external ref): a unique index.
 */
@Entity
@Table(name = "channel_intakes")
@Getter
@Setter
public class ChannelIntake {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "channel", nullable = false, length = 40)
    private String channel;

    @Column(name = "external_ref", nullable = false, length = 120)
    private String externalRef;

    /** The API client that delivered it ({@code apiclient.<clientId>}). */
    @Column(name = "principal", nullable = false, length = 120)
    private String principal;

    @Column(name = "payload_sha256", nullable = false, length = 64)
    private String payloadSha256;

    @Column(name = "application_ref", nullable = false, length = 60)
    private String applicationRef;

    @Column(name = "counterparty_ref", nullable = false, length = 60)
    private String counterpartyRef;

    @Column(name = "counterparty_id")
    private Long counterpartyId;

    /** CHANNEL_CUSTOMER_REF | IDENTIFIER | NEW_PROSPECT. */
    @Column(name = "match_kind", nullable = false, length = 40)
    private String matchKind;

    /** Counterparty refs a NAME alone matched (a new prospect was created; bank users check them). */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(name = "possible_duplicates", length = 4000)
    private List<String> possibleDuplicates = new ArrayList<>();

    /** The negative check's result — recorded for bank users only, never told to the channel. */
    @Column(name = "negative_check_hit", nullable = false)
    private boolean negativeCheckHit;

    /** Each document: {@code documentId}, {@code storedDocId}, {@code declaredType}, {@code verdict} (RECEIVED / NOT_ACCEPTED). */
    @Convert(converter = JsonAttributeConverters.ObjectListConverter.class)
    @Column(name = "documents", length = 8000)
    private List<Map<String, Object>> documents = new ArrayList<>();

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(name = "warnings", length = 8000)
    private List<String> warnings = new ArrayList<>();

    @Column(name = "received_at")
    private Instant receivedAt;
}
