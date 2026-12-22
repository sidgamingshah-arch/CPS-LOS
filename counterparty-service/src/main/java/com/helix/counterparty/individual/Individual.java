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
 * A person in the individuals register (Theme P): a business owner, guarantor or key person, ONE row per identity.
 * The name, national ID, nationality, date of birth and ID expiry are encrypted at rest and never queried; a person is
 * found by reference, or by the keyed match index of their identity ({@code idIndex}, HMAC under a key derived from
 * {@code HELIX_FIELD_KEY}). {@code identityFingerprint} is a keyed fingerprint of the identity fields an ID&amp;V check
 * pins (a correction moves it, so a check taken before reads STALE).
 */
@Entity
@Table(name = "individuals")
@Getter
@Setter
public class Individual {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 40)
    private String reference;

    @Convert(converter = EncryptedStringConverter.class)
    @Column(name = "full_name", length = 2000)
    private String fullName;

    @Column(name = "id_type", nullable = false, length = 40)
    private String idType;

    @Column(name = "issuing_country", nullable = false, length = 2)
    private String issuingCountry;

    /** The NORMALISED national ID, encrypted. Never returned by an API, written to the trail or logged. */
    @Convert(converter = EncryptedStringConverter.class)
    @Column(name = "national_id", length = 2000)
    private String nationalId;

    @Column(name = "national_id_masked", length = 80)
    private String nationalIdMasked;

    /** The keyed match index of (ID type, issuing country, national ID); NULL once anonymised. */
    @Column(name = "id_index", length = 64)
    private String idIndex;

    @Convert(converter = EncryptedStringConverter.class)
    @Column(length = 2000)
    private String nationality;

    /** ISO date, encrypted. */
    @Convert(converter = EncryptedStringConverter.class)
    @Column(name = "date_of_birth", length = 2000)
    private String dateOfBirth;

    /** ISO date, encrypted. */
    @Convert(converter = EncryptedStringConverter.class)
    @Column(name = "id_expiry", length = 2000)
    private String idExpiry;

    @Column(name = "identity_fingerprint", length = 64)
    private String identityFingerprint;

    @Column(name = "created_by", nullable = false, length = 120)
    private String createdBy;

    @Column(name = "created_at", nullable = false)
    private Instant createdAt;

    @Column(name = "updated_by", length = 120)
    private String updatedBy;

    @Column(name = "updated_at")
    private Instant updatedAt;

    @Column(nullable = false)
    private int corrections;
}
