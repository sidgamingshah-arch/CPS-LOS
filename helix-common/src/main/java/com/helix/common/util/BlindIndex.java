package com.helix.common.util;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.util.HexFormat;

/**
 * A keyed, deterministic index over a value that is stored ENCRYPTED (Theme P): HMAC-SHA256 under a key derived from
 * {@code HELIX_FIELD_KEY} for one purpose ({@link EncryptedStringConverter#derivedKey}). Two equal inputs give the
 * same index, so a unique index and an equality lookup work while the value itself stays AES-GCM encrypted; without
 * the field key nobody can compute the index of a guessed value (unlike a plain hash, which a list of every 9-digit
 * CPR would reverse in seconds). It is never {@code Tokeniser}: that one needs its own key, which the dev stack does
 * not carry.
 *
 * <p>Callers normalise before indexing (the same identity in any spacing or case must index the same), and never log,
 * audit or return the index — it is a lookup key, not a display value.</p>
 */
public final class BlindIndex {

    private final SecretKeySpec key;

    private BlindIndex(String purpose) {
        this.key = new SecretKeySpec(EncryptedStringConverter.derivedKey(purpose), "HmacSHA256");
    }

    /** The index for one purpose (e.g. {@code "individual.identity"}); a different purpose is a different key. */
    public static BlindIndex forPurpose(String purpose) {
        return new BlindIndex(purpose);
    }

    /** The 64-hex-character index of a normalised value; null for null. */
    public String index(String normalised) {
        if (normalised == null) return null;
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(key);
            return HexFormat.of().formatHex(mac.doFinal(normalised.getBytes(StandardCharsets.UTF_8)));
        } catch (java.security.GeneralSecurityException e) {
            throw new IllegalStateException("Blind index failed", e);
        }
    }
}
