package com.helix.common.privacy;

import com.helix.common.web.ApiException;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.Locale;
import java.util.Map;

/**
 * Deterministic, keyed TOKENISATION of identifiers for analytics and test-data exports (Theme R).
 *
 * <p>A token is {@code tok_<domain>_<hex>} where {@code hex} is the first 16 bytes of
 * HMAC-SHA256(key, domain || 0x00 || normalised value). So:</p>
 * <ul>
 *   <li><b>deterministic</b> — the same value in the same domain under the same key is always the same token, so an
 *       analyst can join two exports on it;</li>
 *   <li><b>domain-separated</b> — the same text in two domains (a PAN and a GSTIN that happen to share characters)
 *       gives unrelated tokens;</li>
 *   <li><b>not reversible</b> — HMAC is one-way; without the key a token cannot even be checked against a guessed
 *       value (a plain hash of a PAN could be, by enumerating every PAN). There is no de-tokenise path anywhere in
 *       Helix.</li>
 * </ul>
 *
 * <p>The key is {@code helix.tokenisation.key} ({@code HELIX_TOKENISATION_KEY}), at least 32 characters. There is
 * NO default: with no key every tokenised export is refused 409 {@code TOKENISATION_KEY_NOT_SET} — never a
 * built-in key that would make every deployment's tokens the same, and never the clear value. The key is never
 * logged or answered; {@link #keyId()} (a fingerprint) names which key made a set of tokens. Which field is
 * tokenised, kept or dropped is declared in CODE, per export ({@link Field}) — never by a request.</p>
 */
public final class Tokeniser {

    public static final int MIN_KEY_LENGTH = 32;

    /** What an export does with one source field. A field not declared is DROPPED. */
    public enum Treatment { TOKENISE, KEEP, DROP }

    /** How a value is normalised before tokenising, so cosmetic differences do not split a join. */
    public enum Normalise { EXACT, TRIM_UPPER }

    /** One declared field of an export: its treatment, the token domain and the normalisation. */
    public record Field(Treatment treatment, String domain, Normalise normalise) {
        public static Field tokenise(String domain) { return new Field(Treatment.TOKENISE, domain, Normalise.TRIM_UPPER); }
        public static Field tokeniseExact(String domain) { return new Field(Treatment.TOKENISE, domain, Normalise.EXACT); }
        public static Field keep() { return new Field(Treatment.KEEP, null, null); }
        public static Field drop() { return new Field(Treatment.DROP, null, null); }
    }

    private final byte[] key;

    private Tokeniser(byte[] key) {
        this.key = key;
    }

    /** A tokeniser over the configured key; 409 {@code TOKENISATION_KEY_NOT_SET} when it is absent or short. */
    public static Tokeniser of(String configuredKey) {
        if (configuredKey == null || configuredKey.isBlank()) {
            throw ApiException.conflict("TOKENISATION_KEY_NOT_SET: no tokenisation key is configured on this service "
                    + "(HELIX_TOKENISATION_KEY). A tokenised export is never produced without one, and never with the "
                    + "identifiers in clear.");
        }
        String k = configuredKey.strip();
        if (k.length() < MIN_KEY_LENGTH) {
            throw ApiException.conflict("TOKENISATION_KEY_TOO_SHORT: the tokenisation key must be at least "
                    + MIN_KEY_LENGTH + " characters; no export was produced");
        }
        return new Tokeniser(k.getBytes(StandardCharsets.UTF_8));
    }

    /** The token for {@code value} in {@code domain}; null stays null (an absent value is not a token). */
    public String token(String domain, String value, Normalise normalise) {
        if (value == null) return null;
        String v = normalise == Normalise.EXACT ? value : value.strip().toUpperCase(Locale.ROOT);
        if (v.isEmpty()) return null;
        String d = domainLabel(domain);
        byte[] mac = hmac(d + '\u0000' + v);
        return "tok_" + d.toLowerCase(Locale.ROOT) + "_" + HexFormat.of().formatHex(mac, 0, 16);
    }

    /** Apply one declared field to one value: the token, the value, or {@code null} for DROP. */
    public Object apply(Field f, Object value) {
        if (f == null || f.treatment() == Treatment.DROP) return null;
        if (f.treatment() == Treatment.KEEP) return value;
        return token(f.domain(), value == null ? null : String.valueOf(value), f.normalise());
    }

    /** A fingerprint of the key (not the key): which key made a set of tokens. */
    public String keyId() {
        return "key_" + HexFormat.of().formatHex(hmac("helix.tokenisation.key-id"), 0, 6);
    }

    /** The declared fields, rendered for an export's header (treatment and domain, never a value). */
    public static Map<String, String> describe(Map<String, Field> fields) {
        Map<String, String> out = new java.util.LinkedHashMap<>();
        fields.forEach((name, f) -> out.put(name, f.treatment() == Treatment.TOKENISE
                ? "TOKENISE(" + domainLabel(f.domain()) + ")" : f.treatment().name()));
        return out;
    }

    private static String domainLabel(String domain) {
        if (domain == null || !domain.matches("[A-Za-z][A-Za-z0-9]{0,31}")) {
            throw new IllegalArgumentException("A token domain is a short alphanumeric label: " + domain);
        }
        return domain.toUpperCase(Locale.ROOT);
    }

    private byte[] hmac(String input) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key, "HmacSHA256"));
            return mac.doFinal(input.getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) {
            throw new IllegalStateException("HmacSHA256 unavailable", e);
        }
    }

    /** Constant-time comparison helper for tests of determinism without exposing values. */
    static boolean same(String a, String b) {
        return a != null && b != null && MessageDigest.isEqual(a.getBytes(StandardCharsets.UTF_8),
                b.getBytes(StandardCharsets.UTF_8));
    }
}
