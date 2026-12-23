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
 * A person's role on a counterparty (Theme P): UBO (naming a PERSON node of the counterparty's UBO graph),
 * GUARANTOR (of one application, or of all the counterparty's deals) or KEY_PERSON (with a PERSON_TYPE designation).
 * Ending a role stamps who, when and why; a role is never deleted. One ACTIVE role per (person, counterparty, role,
 * application scope).
 */
@Entity
@Table(name = "individual_roles")
@Getter
@Setter
public class IndividualRole {

    /** The application scope of a role that covers every deal of the counterparty. */
    public static final String ALL = "ALL";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "individual_id", nullable = false)
    private Long individualId;

    @Column(name = "individual_ref", nullable = false, length = 40)
    private String individualRef;

    @Column(name = "counterparty_id", nullable = false)
    private Long counterpartyId;

    @Column(name = "counterparty_ref", nullable = false, length = 60)
    private String counterpartyRef;

    @Column(nullable = false, length = 20)
    private String role;

    @Column(length = 60)
    private String designation;

    @Column(name = "ubo_node_key", length = 60)
    private String uboNodeKey;

    @Column(name = "application_ref", length = 60)
    private String applicationRef;

    @Column(name = "application_scope", nullable = false, length = 60)
    private String applicationScope = ALL;

    @Column(name = "created_by", nullable = false, length = 120)
    private String createdBy;

    @Column(name = "created_at", nullable = false)
    private Instant createdAt;

    @Column(name = "ended_by", length = 120)
    private String endedBy;

    @Column(name = "ended_at")
    private Instant endedAt;

    @Convert(converter = EncryptedStringConverter.class)
    @Column(name = "end_reason", length = 4000)
    private String endReason;

    public boolean isActive() {
        return endedAt == null;
    }
}
