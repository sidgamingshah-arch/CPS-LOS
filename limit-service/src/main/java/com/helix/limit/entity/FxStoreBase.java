package com.helix.limit.entity;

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
 * The FX base currency this store was built in (limit {@code V2.410}, U2 lane b). One row, written once: by the
 * migration's backfill ({@code PRE_EXISTING}, a store that already held a rate or a base figure when the base was the
 * constant INR) or by {@code FxStoreBaseGuard} on a fresh store's first boot ({@code FIRST_BOOT}). Never rewritten.
 */
@Entity
@Table(name = "fx_store_base")
@Getter
@Setter
public class FxStoreBase {

    public static final String SOURCE_PRE_EXISTING = "PRE_EXISTING";
    public static final String SOURCE_FIRST_BOOT = "FIRST_BOOT";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 3)
    private String baseCurrency;

    @Column(nullable = false, length = 40)
    private String baseSource;

    /** When the guard recorded it; null for the migration's backfill, which cannot know when the store was built. */
    private Instant recordedAt;
}
