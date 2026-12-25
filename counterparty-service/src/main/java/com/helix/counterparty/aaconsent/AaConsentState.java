package com.helix.counterparty.aaconsent;

import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.Set;

/**
 * Week U3 (lane d): the ONE rule for an AA consent's effective state, used by every read, the hub's gate and the sweep.
 * REVOKED and EXPIRED are terminal. A consent past its expiry (UTC, the expiry day inclusive) reads EXPIRED whatever its
 * stored status; one whose start has not come reads ACTIVE with {@code notBefore}. A read never writes: the first WRITE
 * path that meets a derived EXPIRED records it ({@link AaConsentService#recordSystem}).
 */
public final class AaConsentState {

    public static final String ACTIVE = "ACTIVE";
    public static final String PAUSED = "PAUSED";
    public static final String REVOKED = "REVOKED";
    public static final String EXPIRED = "EXPIRED";
    public static final Set<String> TERMINAL = Set.of(REVOKED, EXPIRED);

    private AaConsentState() {
    }

    /** The effective state: {@code status}, and {@code notBefore} when the consent is not yet in force. */
    public record Effective(String status, LocalDate notBefore) {
        public boolean live() {
            return ACTIVE.equals(status) && notBefore == null;
        }

        /** True when the stored status is not terminal but the effective one is EXPIRED (to be recorded). */
        public boolean derivedExpiry(AaConsent c) {
            return EXPIRED.equals(status) && !TERMINAL.contains(c.getStatus());
        }
    }

    public static LocalDate today() {
        return LocalDate.now(ZoneOffset.UTC);
    }

    public static Effective effective(AaConsent c, LocalDate today) {
        if (TERMINAL.contains(c.getStatus())) return new Effective(c.getStatus(), null);
        if (c.getConsentExpiry() != null && today.isAfter(c.getConsentExpiry())) return new Effective(EXPIRED, null);
        if (c.getConsentStart() != null && today.isBefore(c.getConsentStart())) {
            return new Effective(c.getStatus(), c.getConsentStart());
        }
        return new Effective(c.getStatus(), null);
    }
}
