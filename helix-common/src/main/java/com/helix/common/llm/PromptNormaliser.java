package com.helix.common.llm;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Normalises a prompt so a cassette recorded on one run can answer the same call on another
 * (KNOWN-DEFECTS D5, {@code docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md} §5.4).
 *
 * <p>Prompts are not reproducible byte for byte: references are generated from {@code Year.now()} and
 * random blocks ({@code References}, about thirty {@code "<PFX>-" +} generators), and dates and instants
 * follow the clock. So, in this order:</p>
 * <ol>
 *   <li>in one pass, UUIDs become {@code <UUID#n>} and every generated reference whose prefix is in
 *       {@link #PREFIXES} becomes {@code <PFX#n>} (a composite such as {@code GRP-CP-…} is one token);</li>
 *   <li>then ISO instants become {@code <INSTANT>} and ISO dates {@code <DATE>}.</li>
 * </ol>
 * <p>{@code n} is the first-appearance index across the system prompt then the user prompt, so the same
 * reference gets the same token in both. Numbers are left intact: the EXACT key changes when a figure in
 * the prompt changes. The SHAPE key ({@link #maskNumbers}) masks them, so a drift in a deterministic
 * figure can be absorbed when a lane opts in ({@code helix.llm.cassette.match=shape}); the system prompt
 * is never masked, so a governance-instruction change always misses.</p>
 *
 * <p>The token map also rebinds a recorded ANSWER to the current run: a reference the model echoed from
 * its prompt is stored as its token ({@link Tokens#unbind}) and replayed as the current run's reference
 * ({@link Tokens#bind}). A reference the model wrote that was not in its prompt is stored verbatim.</p>
 *
 * <p>{@link #PREFIXES} is the one governed list. {@code scripts/e2e_llm_cassette.py} greps every
 * {@code "<PFX>-" +} generator in the services and fails when one is missing here.</p>
 */
public final class PromptNormaliser {

    /** Bumped whenever the rules change: a change re-keys every cassette, so a header records the version. */
    public static final String VERSION = "pn-3";

    /** Every {@code "<PFX>-" +} reference generator in the services (checked by e2e_llm_cassette). */
    public static final List<String> PREFIXES = List.of(
            "ACCOUNT", "ADQ", "AMD", "ASR", "CHD", "CHG", "CMP", "COI", "COS", "CP", "CRM", "CRMREG", "CUSTOM", "DISB",
            "DSR", "DVC", "ESN", "EXE", "FAC", "FCL", "FID", "FXP", "GRP", "HLX", "ICR", "IM", "IND", "IPN", "IRQ", "JG", "LCN", "LMT",
            "NTG", "OWB", "RC", "REV", "RN", "RPMT", "RSW", "SQ", "SRM", "SUBJECT", "SYND", "TSK");

    private static final String UUID_RX =
            "(?<![0-9A-Za-z])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9A-Za-z])";
    private static final Pattern INSTANT = Pattern.compile(
            "(?<![0-9])\\d{4}-\\d{2}-\\d{2}[T ]\\d{2}:\\d{2}(?::\\d{2}(?:[.,]\\d{1,9})?)?(?:Z|[+-]\\d{2}:?\\d{2})?(?![0-9])");
    private static final Pattern DATE = Pattern.compile("(?<![0-9])\\d{4}-\\d{2}-\\d{2}(?![0-9])");
    /** UUIDs and references in ONE pass, so a token's number is its first position in the text. */
    private static final Pattern TOKEN;
    static {
        List<String> longestFirst = new ArrayList<>(PREFIXES);
        longestFirst.sort(Comparator.comparingInt(String::length).reversed());
        TOKEN = Pattern.compile("(?<uuid>" + UUID_RX + ")|(?<ref>(?<![A-Za-z0-9_])(?:" + String.join("|", longestFirst)
                + ")-[A-Z0-9_]+(?:-[A-Z0-9_]+)*(?![A-Za-z0-9_]))");
    }
    /** A number for the SHAPE key: digits not inside a word (FY2025 stays) and not a token index. */
    private static final Pattern NUMBER = Pattern.compile("(?<![A-Za-z_#<0-9.,])\\d+(?:[.,]\\d+)*");

    private PromptNormaliser() {
    }

    /** One normalised call: both prompts, their keys and the token map that binds answers to this run. */
    public record Prompt(String capability, String system, String user, String exactKey, String shapeKey,
                         Tokens tokens) {
        public String exactKey12() {
            return exactKey.substring(0, 12);
        }
    }

    /** Normalise a request's prompts and compute its EXACT and SHAPE keys (§5.4). */
    public static Prompt prompt(String capability, String systemPrompt, String userPrompt) {
        String cap = capability == null ? "" : capability;
        Tokens tokens = new Tokens();
        String sys = normalise(systemPrompt, tokens);
        String usr = normalise(userPrompt, tokens);
        String exact = sha256(cap + "\u0000" + sys + "\u0000" + usr);
        String shape = sha256("shape\u0000" + cap + "\u0000" + sys + "\u0000" + maskNumbers(usr));
        return new Prompt(cap, sys, usr, exact, shape, tokens);
    }

    /** Normalise one text, adding the references it introduces to {@code tokens}. */
    public static String normalise(String text, Tokens tokens) {
        if (text == null) {
            return "";
        }
        Matcher m = TOKEN.matcher(text);
        StringBuilder out = new StringBuilder();
        while (m.find()) {
            String hit = m.group();
            String t = m.group("uuid") != null ? tokens.token("UUID", hit) : tokens.token(prefixOf(hit), hit);
            m.appendReplacement(out, Matcher.quoteReplacement(t));
        }
        m.appendTail(out);
        String s = INSTANT.matcher(out.toString()).replaceAll("<INSTANT>");
        return DATE.matcher(s).replaceAll("<DATE>");
    }

    /** The SHAPE form of a normalised text: every free-standing number becomes {@code <N>}. */
    public static String maskNumbers(String normalised) {
        return normalised == null ? "" : NUMBER.matcher(normalised).replaceAll("<N>");
    }

    public static String sha256(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(md.digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    private static String prefixOf(String ref) {
        return ref.substring(0, ref.indexOf('-'));
    }

    /**
     * First-appearance numbered tokens for one call. Numbering is global across kinds
     * ({@code <HLX#1>}, {@code <CP#2>}, …), so a token names a position in the prompt, not a value.
     */
    public static final class Tokens {
        private final Map<String, String> byOriginal = new LinkedHashMap<>();
        private final Map<String, String> byToken = new LinkedHashMap<>();

        String token(String kind, String original) {
            String t = byOriginal.get(original);
            if (t == null) {
                t = "<" + kind + "#" + (byOriginal.size() + 1) + ">";
                byOriginal.put(original, t);
                byToken.put(t, original);
            }
            return t;
        }

        /** Recorded answer → stored form: each reference from THIS prompt becomes its token. */
        public String unbind(String answer) {
            if (answer == null || byOriginal.isEmpty()) {
                return answer;
            }
            List<String> originals = new ArrayList<>(byOriginal.keySet());
            originals.sort(Comparator.comparingInt(String::length).reversed());
            String s = answer;
            for (String o : originals) {
                s = s.replace(o, byOriginal.get(o));
            }
            return s;
        }

        /** Stored form → replayed answer: each token becomes the CURRENT run's reference at that position. */
        public String bind(String stored) {
            if (stored == null || byToken.isEmpty()) {
                return stored;
            }
            String s = stored;
            for (Map.Entry<String, String> e : byToken.entrySet()) {
                s = s.replace(e.getKey(), e.getValue());
            }
            return s;
        }

        public int size() {
            return byOriginal.size();
        }
    }
}
