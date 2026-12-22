package com.helix.config.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * The credential of a registered API client (Theme R client credentials). Its registration — name, owner, scopes,
 * rate tier, expiry — is the maker-checker {@code API_CLIENT} master; this row holds only what must never be in a
 * master payload: the PBKDF2 hash of the secret (shown once to the owner, never stored or logged in clear) and the
 * revocation. A revoked client is revoked for good.
 */
@Entity
@Table(name = "api_client_credentials", indexes = {
        @Index(name = "idx_api_client_credentials_client", columnList = "client_id", unique = true)
})
@Getter
@Setter
public class ApiClientCredential {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "client_id", nullable = false, length = 64)
    private String clientId;

    /** PBKDF2 stored form (iterations:salt:hash). Null until the owner issues the first secret. */
    @Column(name = "secret_hash", length = 200)
    private String secretHash;

    @Column(name = "secret_issued_at")
    private Instant secretIssuedAt;

    @Column(name = "secret_issued_by", length = 120)
    private String secretIssuedBy;

    @Column(name = "revoked_at")
    private Instant revokedAt;

    @Column(name = "revoked_by", length = 120)
    private String revokedBy;

    @Column(name = "revoke_reason", length = 500)
    private String revokeReason;

    @Column(name = "last_token_at")
    private Instant lastTokenAt;
}
