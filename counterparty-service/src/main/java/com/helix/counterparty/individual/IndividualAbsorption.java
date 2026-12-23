package com.helix.counterparty.individual;

import com.helix.common.util.EncryptedStringConverter;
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

/**
 * Theme P (week 4, P1b): one decision on an absorption candidate, append-only. The latest row per (counterparty, source
 * kind, source key) is the candidate's state: OPEN (reopened), LINKED (the person and the role it linked) or DISMISSED.
 * The source key is a keyed fingerprint of the source entry's natural key, never a name; the reason is encrypted.
 */
@Entity
@Table(name = "individual_absorptions")
@Getter
@Setter
public class IndividualAbsorption {

    public static final String OPEN = "OPEN";
    public static final String LINKED = "LINKED";
    public static final String DISMISSED = "DISMISSED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "counterparty_id", nullable = false)
    private Long counterpartyId;

    @Column(name = "source_kind", nullable = false, length = 30)
    private String sourceKind;

    @Column(name = "source_key", nullable = false, length = 64)
    private String sourceKey;

    @Column(nullable = false, length = 12)
    private String outcome;

    @Column(name = "individual_id")
    private Long individualId;

    @Column(name = "role_id")
    private Long roleId;

    @Column(name = "application_ref", length = 60)
    private String applicationRef;

    @Convert(converter = EncryptedStringConverter.class)
    @Column(length = 4000)
    private String reason;

    @Column(name = "decided_by", nullable = false, length = 120)
    private String decidedBy;

    @Column(name = "decided_at", nullable = false)
    private Instant decidedAt;
}
