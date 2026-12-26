package com.helix.common.dms.esign;

import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * U4 lane b: the {@code helix.esign/1} contract between Helix and an e-sign / e-stamp provider, and its pure checks.
 *
 * <ul>
 *   <li>{@link #METHODS} names how a signer authenticates to the provider, never an identifier or a national scheme;
 *       which scheme a licensed provider runs behind a method is its licence's matter, recorded on the provider record's
 *       {@code licenceReference}.</li>
 *   <li>{@link #identifierRun(byte[])} is the no-national-identifier screen: an answer, a reference or a signatory name
 *       holding a run of 12 or more digits (at most one space or hyphen between digits) is refused. It answers yes or
 *       no, never the digits or where they are.</li>
 *   <li>Every digest in an answer is base64 (RFC 4648, padded, 44 characters) of the 32-byte sha256, never hex: a
 *       64-character hex digest holds a run of 12 digits about one time in five, which the screen would refuse.</li>
 * </ul>
 * Nothing here calls anything; the adapter is decision-service's {@code esign/}.
 */
public final class EsignContract {

    private EsignContract() {
    }

    public static final String CONTRACT = "helix.esign/1";

    /** How a signer authenticates to the provider. Closed. */
    public static final List<String> METHODS = List.of("REMOTE_ONE_TIME_CODE", "CERTIFICATE_TOKEN");

    /** What a provider record may offer. Closed. */
    public static final List<String> CAPABILITIES = List.of("ESIGN", "ESTAMP");

    /** The signer sides an execution package names. */
    public static final List<String> SIDES = List.of("INTERNAL", "CUSTOMER");

    /** An envelope, stamp or signer reference as the provider states it. */
    public static final Pattern REFERENCE = Pattern.compile("[A-Za-z][A-Za-z0-9._-]{0,63}");

    /**
     * A run of 12 or more digits, with at most one space or hyphen between two digits. A digit is any script's decimal
     * digit (UNICODE_CHARACTER_CLASS), not ASCII only.
     */
    static final Pattern IDENTIFIER_RUN = Pattern.compile("(?<!\\d)(?:\\d[ -]?){11,}\\d(?!\\d)",
            Pattern.UNICODE_CHARACTER_CLASS);

    /** A JSON unicode escape, read as the character it stands for before the screen runs. */
    private static final Pattern JSON_ESCAPE = Pattern.compile("\\\\u([0-9A-Fa-f]{4})");

    /** The send answer's closed key set. */
    public static final Set<String> SEND_ANSWER_KEYS = Set.of("contract", "requestRef", "envelopeRef", "status", "reason");

    /** The cancel answer's closed key set, all required; its status is CANCELLED. */
    public static final Set<String> CANCEL_ANSWER_KEYS = Set.of("contract", "requestRef", "envelopeRef", "status");

    /** The status answer's closed key set. */
    public static final Set<String> STATUS_ANSWER_KEYS = Set.of("contract", "requestRef", "envelopeRef", "status",
            "documentSha256", "artefactSha256", "completedAt", "signers");

    /** The keys the status answer must carry. */
    public static final Set<String> STATUS_ANSWER_REQUIRED = Set.of("contract", "requestRef", "envelopeRef", "status",
            "documentSha256", "signers");

    /** One signer of a status answer: a closed key set, all required. */
    public static final Set<String> SIGNER_KEYS = Set.of("seq", "name", "side", "method", "signedAt", "providerSignerRef");

    /** The statuses of a status answer. */
    public static final List<String> STATUS_VALUES = List.of("PENDING", "COMPLETED", "DECLINED", "EXPIRED");

    /** The hard ceiling of a signed artefact, whatever the policy says. */
    public static final long ARTEFACT_CEILING_BYTES = 20L * 1024 * 1024;

    /** True when the text holds an identifier-shaped run of digits. Answers yes or no only. */
    public static boolean identifierRun(byte[] utf8) {
        if (utf8 == null || utf8.length == 0) return false;
        String raw = new String(utf8, StandardCharsets.UTF_8);
        if (IDENTIFIER_RUN.matcher(raw).find()) return true;
        // a run written as JSON unicode escapes is the same run once a JSON reader decodes it
        String decoded = JSON_ESCAPE.matcher(raw).replaceAll(m ->
                java.util.regex.Matcher.quoteReplacement(String.valueOf((char) Integer.parseInt(m.group(1), 16))));
        return !decoded.equals(raw) && IDENTIFIER_RUN.matcher(decoded).find();
    }

    public static boolean identifierRun(String text) {
        return text != null && IDENTIFIER_RUN.matcher(text).find();
    }

    /** A reference the contract accepts: the pattern, and no identifier-shaped run. */
    public static boolean reference(String ref) {
        return ref != null && REFERENCE.matcher(ref).matches() && !identifierRun(ref);
    }

    /** The 32 bytes of a base64 sha256 digest, or null when it is not one (44 characters, padded, decodes to 32). */
    public static byte[] digest(Object value) {
        if (!(value instanceof String s) || s.length() != 44 || !s.endsWith("=")) return null;
        try {
            byte[] b = Base64.getDecoder().decode(s);
            return b.length == 32 ? b : null;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    /** The base64 form of a 32-byte digest. */
    public static String base64(byte[] digest) {
        return Base64.getEncoder().encodeToString(digest);
    }

    /** A signer name compared as the contract compares it: trimmed and case-folded. */
    public static String foldName(String name) {
        return name == null ? "" : name.strip().toLowerCase(Locale.ROOT);
    }
}
