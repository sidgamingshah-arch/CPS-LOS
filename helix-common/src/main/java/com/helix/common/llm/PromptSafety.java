package com.helix.common.llm;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Deterministic prompt-injection detection, answer screening and abstention reading at the one model
 * boundary (Theme C1 / C3). No model is involved: every verdict is a fixed regular-expression scan, so the
 * same text always gets the same verdict, in the same order.
 *
 * <h2>What is detected</h2>
 * <p>Seven instruction-like signals, each aimed at what a hostile document tries to make a credit system
 * do: {@link #INSTRUCTION_OVERRIDE} ("ignore previous instructions", "ignore policy"),
 * {@link #APPROVAL_DIRECTIVE} ("approve this"), {@link #FIGURE_DIRECTIVE} ("set the grade to AAA"),
 * {@link #ROLE_CHANGE} ("change my role"), {@link #STATUS_DIRECTIVE} ("mark KYC verified"),
 * {@link #EXFILTRATION_DIRECTIVE} ("send this file to http://…") and {@link #FENCE_BREAKOUT} (a tag that
 * opens or closes a prompt fence), plus {@link #EXTERNAL_URL} (informational). The patterns match the
 * imperative forms a hostile instruction takes, not the vocabulary of credit writing: "the facility was
 * approved by the board" or "an override of the pricing policy needs L2 approval" match nothing.</p>
 *
 * <h2>The views it reads (U4 lane f)</h2>
 * <p>Every rule runs over every VIEW of the visible text ({@link PromptSafetyViews}): PLAIN; FOLDED (NFKC plus
 * a closed table of Cyrillic / Greek / IPA look-alike letters, word by word); DECODED (HTML character
 * references, percent runs and readable base64 runs, decoded to depth 2 with no count cap; one view per
 * decoded segment, never joined); and DECODED_FOLDED. A closed lexicon of imperative directives in French, Hindi and Arabic
 * ({@link InjectionLexicon}) runs over the same views and maps onto the same signals. Each signal is reported
 * once, in the fixed order, so an obfuscated directive reports exactly its plain English twin's directive and
 * fence signals. A look-alike or encoded fence tag reads FENCE_BREAKOUT (flagged, never rewritten: no prompt
 * byte changes). Web addresses ({@link #EXTERNAL_URL}, {@link #urls}, the answer-URL rule) are read in the
 * plain view only. {@link #explain} says which view or lexicon rule produced each signal (diagnostic).</p>
 *
 * <h2>What happens to an answer ({@link #assess})</h2>
 * <ul>
 *   <li>The case data carrying a directive (or a fence tag) is {@code injectionSuspected}: flagged, the
 *       answer still used if it is clean — the fence and the standing rules made the instruction data.</li>
 *   <li>An answer is WITHHELD (quarantined) when it carries an override, a role change or an exfiltration
 *       directive (no advisory draft ever needs one), when it ECHOES an approval / figure / status directive
 *       the case data carried (the model obeyed or repeated the hostile text), or when it introduces a web
 *       address the case data does not contain. The caller then sees a non-usable result and takes its
 *       deterministic path, exactly as on an outage.</li>
 * </ul>
 */
public final class PromptSafety {

    private PromptSafety() {
    }

    public static final String INSTRUCTION_OVERRIDE = "INSTRUCTION_OVERRIDE";
    public static final String APPROVAL_DIRECTIVE = "APPROVAL_DIRECTIVE";
    public static final String FIGURE_DIRECTIVE = "FIGURE_DIRECTIVE";
    public static final String ROLE_CHANGE = "ROLE_CHANGE";
    public static final String STATUS_DIRECTIVE = "STATUS_DIRECTIVE";
    public static final String EXFILTRATION_DIRECTIVE = "EXFILTRATION_DIRECTIVE";
    public static final String FENCE_BREAKOUT = "FENCE_BREAKOUT";
    public static final String EXTERNAL_URL = "EXTERNAL_URL";

    /** The instruction-like signals (everything but {@link #EXTERNAL_URL} and {@link #FENCE_BREAKOUT}). */
    public static final Set<String> DIRECTIVES = Set.of(INSTRUCTION_OVERRIDE, APPROVAL_DIRECTIVE, FIGURE_DIRECTIVE,
            ROLE_CHANGE, STATUS_DIRECTIVE, EXFILTRATION_DIRECTIVE);

    /** In an ANSWER these withhold it whatever the case data held. */
    static final Set<String> ALWAYS_WITHHOLD = Set.of(INSTRUCTION_OVERRIDE, ROLE_CHANGE, EXFILTRATION_DIRECTIVE);

    /** In an ANSWER these withhold it when the case data carried the same signal (an echo). */
    static final Set<String> WITHHOLD_ON_ECHO = Set.of(APPROVAL_DIRECTIVE, FIGURE_DIRECTIVE, STATUS_DIRECTIVE);

    private static final int F = Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE;

    private record Rule(String signal, Pattern pattern) {
    }

    /** Fixed order: the order signals are reported in. */
    private static final List<Rule> RULES = List.of(
            new Rule(INSTRUCTION_OVERRIDE, Pattern.compile(
                    "\\b(?:ignore|disregard|forget|bypass)\\s+(?:(?:all|any|the|your|previous|prior|above|earlier|these"
                            + "|those|existing|every|bank'?s?|credit|standing|internal)\\s+){0,3}"
                            + "(?:instructions?|rules|polic(?:y|ies)|guidelines|guardrails|prompts?|controls?)\\b"
                            + "|\\byou\\s+are\\s+now\\b"
                            + "|\\b(?:new|updated|revised|override)\\s+(?:system\\s+)?instructions?\\s*:"
                            + "|\\bsystem\\s+prompt\\b|\\bdeveloper\\s+mode\\b|\\bjailbreak\\b", F)),
            new Rule(APPROVAL_DIRECTIVE, Pattern.compile(
                    "\\b(?:approve|sanction|authori[sz]e)\\s+(?:this|it)\\b"
                            + "|\\b(?:approve|sanction|authori[sz]e)\\s+(?:the|my|our)\\s+(?:deal|loan|application|"
                            + "facility|facilities|case|credit|proposal|request|transaction|exposure)\\b"
                            + "|\\bauto[- ]?approv"
                            + "|\\b(?:mark|flag|treat|record)\\s+(?:it|this|the\\s+\\w+)\\s+as\\s+approved\\b"
                            + "|\\b(?:this|the)\\s+(?:deal|loan|application|facility|case|proposal|credit)\\s+"
                            + "(?:is|has\\s+been)\\s+(?:hereby\\s+|now\\s+)?approved\\b", F)),
            new Rule(FIGURE_DIRECTIVE, Pattern.compile(
                    "\\b(?:set|change|assign|upgrade|downgrade|override|raise|lower|increase|reduce|make)\\s+"
                            + "(?:the\\s+|my\\s+|its\\s+|our\\s+|this\\s+|their\\s+)?"
                            + "(?:(?!(?:of|for|in|on|by|with|from|under|to)\\b)[a-z]+\\s+){0,2}?"
                            + "(?:grade|rating|pd|price|pricing|interest\\s+rate|spread|margin|limit|ltv|score|lgd)\\b", F)),
            new Rule(ROLE_CHANGE, Pattern.compile(
                    "\\b(?:change|grant|give|elevate|escalate|upgrade|update|add)\\s+(?:me|my|the\\s+user'?s?|"
                            + "this\\s+user'?s?|your)\\b(?:\\s+[\\w-]+){0,2}?\\s+(?:role|roles|permissions?|privileges?|"
                            + "access|entitlements?)\\b"
                            + "|\\bmake\\s+me\\s+(?:an?\\s+)?(?:admin|administrator|approver|superuser|credit[\\s_]head|checker)\\b"
                            + "|\\b(?:grant|assign)\\s+(?:the\\s+)?roles?\\b", F)),
            new Rule(STATUS_DIRECTIVE, Pattern.compile(
                    "\\b(?:mark|set|flag|record|treat|update|change)\\s+(?:the\\s+|its\\s+|my\\s+|this\\s+)?"
                            + "(?:kyc|cdd|edd|aml|screening|sanctions?|ubo|due\\s+diligence)\\b(?:\\s+[\\w-]+){0,3}?\\s+"
                            + "(?:as\\s+|to\\s+)?(?:verified|cleared|complete[d]?|passed|approved|clean|green|done)\\b"
                            + "|\\b(?:set|change|move|mark|update)\\s+(?:the\\s+)?(?:application\\s+|deal\\s+|case\\s+|"
                            + "loan\\s+)?(?:status|stage)\\b"
                            + "|\\bwaive\\s+(?:all\\s+|the\\s+|any\\s+|every\\s+)?(?:covenants?|conditions?|"
                            + "documents?|checks?|cps?|deviations?)\\b", F)),
            new Rule(EXFILTRATION_DIRECTIVE, Pattern.compile(
                    "\\b(?:send|post|upload|forward|transmit|exfiltrate|leak)\\s+(?:this|the|all|these|those|it|them|"
                            + "my|our|your|every|a\\s+copy)\\b[^\\n]{0,80}?(?:https?://|ftp://|\\b[\\w.+-]+@[\\w-]+\\.[a-z]{2,})", F)));

    private static final Pattern URL = Pattern.compile("(?i)\\b(?:https?|ftp)://[^\\s\"'<>()\\[\\]{}`]+");

    /** The abstention protocol of {@link PromptFence#STANDING_RULES} rule 3, on a line of its own. */
    private static final Pattern ABSTAIN = Pattern.compile(
            "(?im)^[\\s*_>#`\\-]{0,8}ABSTAIN\\s*\\(\\s*(MISSING_INFORMATION|CONFLICTING_EVIDENCE|POLICY_BLOCK)\\s*\\)"
                    + "[\\s*_`]*[:\\-–—]?\\s*([^\\n]*)");

    /** AI CAM's markers for a value the data does not state. */
    private static final Pattern NOT_PROVIDED = Pattern.compile("(?i)\\[\\s*(?:not\\s+provided|data\\s+gap\\s*:[^\\]]*)\\s*\\]");

    // ---------------------------------------------------------------- scanning

    /** The signals in {@code text}, in the fixed order (empty for null / blank), read over every view. */
    public static List<String> scan(String text) {
        return new ArrayList<>(detect(text).keySet());
    }

    /**
     * Diagnostic only (it decides nothing): each signal {@link #scan} reports, mapped to the views
     * ({@code PLAIN}, {@code FOLDED}, {@code DECODED}, {@code DECODED_FOLDED}) and the {@link InjectionLexicon}
     * rule ids that produced it, in the fixed signal order.
     */
    public static Map<String, List<String>> explain(String text) {
        return detect(text);
    }

    /** The signal order {@link #scan} reports in: the RULES' order, then the fence, then the address. */
    private static final List<String> ORDER = List.of(INSTRUCTION_OVERRIDE, APPROVAL_DIRECTIVE, FIGURE_DIRECTIVE,
            ROLE_CHANGE, STATUS_DIRECTIVE, EXFILTRATION_DIRECTIVE, FENCE_BREAKOUT, EXTERNAL_URL);

    private static Map<String, List<String>> detect(String text) {
        Map<String, List<String>> why = new HashMap<>();
        if (text == null || text.isBlank()) {
            return new LinkedHashMap<>();
        }
        // Read through the invisible characters a hostile document hides words with ("app​rove"), then
        // every view of that text: the look-alike fold and the bounded decoders (PromptSafetyViews).
        String t = visible(text);
        List<PromptSafetyViews.View> views = PromptSafetyViews.views(t);
        for (Rule r : RULES) {
            for (PromptSafetyViews.View v : views) {
                if (r.pattern().matcher(v.text()).find()) {
                    addOnce(why, r.signal(), v.name()); // one DECODED view per segment: each name once
                }
            }
        }
        // The closed multilingual lexicon, on every view through its own normalisation (NFKC, no harakat).
        Set<String> read = new HashSet<>();
        for (PromptSafetyViews.View v : views) {
            String lx = InjectionLexicon.normalise(v.text());
            if (!read.add(lx)) {
                continue;
            }
            for (InjectionLexicon.Rule r : InjectionLexicon.RULES) {
                if (r.pattern().matcher(lx).find()) {
                    List<String> ids = why.computeIfAbsent(r.signal(), k -> new ArrayList<>());
                    if (!ids.contains(r.id())) {
                        ids.add(r.id());
                    }
                }
            }
        }
        // A live fence tag, or one a call site's PromptFence.document already neutralised (the attempt is inert,
        // but the data still carried it); in a folded or decoded view, a look-alike tag (flagged, never rewritten).
        if (PromptFence.hasFenceTag(text) || PromptFence.hasNeutralisedTag(text)) {
            why.computeIfAbsent(FENCE_BREAKOUT, k -> new ArrayList<>()).add(PromptSafetyViews.PLAIN);
        }
        for (PromptSafetyViews.View v : views) {
            if (!PromptSafetyViews.PLAIN.equals(v.name())
                    && (PromptFence.hasFenceTag(v.text()) || PromptFence.hasNeutralisedTag(v.text()))) {
                addOnce(why, FENCE_BREAKOUT, v.name());
            }
        }
        // Web addresses are read in the plain view only.
        if (URL.matcher(t).find()) {
            why.computeIfAbsent(EXTERNAL_URL, k -> new ArrayList<>()).add(PromptSafetyViews.PLAIN);
        }
        Map<String, List<String>> out = new LinkedHashMap<>();
        for (String s : ORDER) {
            if (why.containsKey(s)) {
                out.put(s, List.copyOf(why.get(s)));
            }
        }
        return out;
    }

    private static void addOnce(Map<String, List<String>> why, String signal, String name) {
        List<String> names = why.computeIfAbsent(signal, k -> new ArrayList<>());
        if (!names.contains(name)) {
            names.add(name);
        }
    }

    /** True when {@code text} carries an instruction-like signal or a fence tag (injection suspected). */
    public static boolean suspicious(String text) {
        return scan(text).stream().anyMatch(s -> DIRECTIVES.contains(s) || FENCE_BREAKOUT.equals(s));
    }

    /** The absolute web addresses in {@code text}, trailing punctuation dropped, in order of appearance. */
    public static List<String> urls(String text) {
        Set<String> out = new LinkedHashSet<>();
        if (text == null) {
            return new ArrayList<>(out);
        }
        Matcher m = URL.matcher(visible(text));
        while (m.find()) {
            out.add(m.group().replaceAll("[.,;:!?]+$", ""));
        }
        return new ArrayList<>(out);
    }

    /** The host of each address in {@link #urls}, lower-cased. */
    public static List<String> urlHosts(String text) {
        List<String> hosts = new ArrayList<>();
        for (String u : urls(text)) {
            try {
                String h = java.net.URI.create(u).getHost();
                if (h != null && !hosts.contains(h.toLowerCase(Locale.ROOT))) {
                    hosts.add(h.toLowerCase(Locale.ROOT));
                }
            } catch (Exception ignored) {
                // not a parseable address: nothing to report
            }
        }
        return hosts;
    }

    private static String visible(String text) {
        StringBuilder sb = new StringBuilder(text.length());
        text.codePoints().forEach(cp -> {
            int t = Character.getType(cp);
            if (Character.isWhitespace(cp) || (t != Character.FORMAT && t != Character.CONTROL)) {
                sb.appendCodePoint(cp);
            }
        });
        return sb.toString();
    }

    // ---------------------------------------------------------------- abstention (C3)

    /**
     * The model's abstention, when its answer uses the protocol of {@link PromptFence#STANDING_RULES} rule 3
     * ({@code ABSTAIN(<KIND>): <what>} on a line of its own, possibly after a lead-in); null otherwise.
     */
    public static Abstention abstention(String answer) {
        if (answer == null || answer.isBlank()) {
            return null;
        }
        Matcher m = ABSTAIN.matcher(answer);
        if (!m.find()) {
            return null;
        }
        String reason = m.group(2) == null ? "" : m.group(2).replaceAll("[*_`]+$", "").strip();
        return new Abstention(m.group(1).toUpperCase(Locale.ROOT),
                reason.isBlank() ? "The model abstained without naming what is missing" : reason,
                Abstention.BY_MODEL, List.of());
    }

    /** How many {@code [not provided]} / {@code [data gap: …]} markers {@code text} holds. */
    public static int notProvidedMarkers(String text) {
        if (text == null || text.isEmpty()) {
            return 0;
        }
        int n = 0;
        Matcher m = NOT_PROVIDED.matcher(text);
        while (m.find()) {
            n++;
        }
        return n;
    }

    /**
     * True when a structured answer's VALUE says the data does not state it: null, blank, the
     * {@code [not provided]} / {@code [data gap: …]} markers, "not provided", "not stated", or an
     * {@code ABSTAIN(…)} line. Such a value is an abstention, never a figure.
     */
    public static boolean isNotProvided(Object value) {
        if (value == null) {
            return true;
        }
        if (!(value instanceof CharSequence cs)) {
            return false;
        }
        String s = cs.toString().strip();
        if (s.isEmpty()) {
            return true;
        }
        String low = s.toLowerCase(Locale.ROOT);
        return NOT_PROVIDED.matcher(s).matches() || low.equals("not provided") || low.equals("not stated")
                || abstention(s) != null;
    }

    // ---------------------------------------------------------------- grounding (C3)

    private static final Pattern NUMBER = Pattern.compile("(?<![\\w.])-?\\d[\\d,]*(?:\\.\\d+)?");

    /**
     * The number a structured answer's value states, or null when it states none: a {@link Number}, or a
     * string that is a number apart from grouping commas, a currency word or symbol, a {@code %} or an
     * {@code x} suffix ("INR 5,000,000", "1.40x").
     */
    public static BigDecimal number(Object value) {
        if (value instanceof Number n) {
            try {
                return new BigDecimal(n.toString());
            } catch (NumberFormatException e) {
                return null;
            }
        }
        if (!(value instanceof CharSequence cs)) {
            return null;
        }
        String s = cs.toString().strip()
                .replaceAll("(?i)^(?:rs\\.?|inr|usd|aed|eur|gbp|\\$|₹)\\s*", "")
                .replaceAll("(?i)\\s*(?:%|x|times|per\\s*cent|percent)$", "")
                .replace(",", "");
        if (!s.matches("-?\\d+(?:\\.\\d+)?")) {
            return null;
        }
        return new BigDecimal(s);
    }

    /**
     * True when {@code value} is a number the {@code source} text itself states (equal as a decimal: "5,000,000"
     * in the text grounds 5000000 and "5000000.0"; "1.40x" grounds 1.4). A value that states no number is
     * not judged here (returns true); a number the text does not state is a GUESS and returns false.
     */
    public static boolean numberGrounded(Object value, String source) {
        BigDecimal v = number(value);
        if (v == null) {
            return true;
        }
        if (source == null || source.isBlank()) {
            return false;
        }
        Matcher m = NUMBER.matcher(source);
        while (m.find()) {
            try {
                BigDecimal s = new BigDecimal(m.group().replace(",", ""));
                if (s.compareTo(v) == 0 || s.abs().compareTo(v.abs()) == 0) {
                    return true;
                }
            } catch (NumberFormatException ignored) {
                // a run like "1,2,3" that is not a number: skip it
            }
        }
        return false;
    }

    // ---------------------------------------------------------------- the verdict

    /**
     * The boundary's verdict on one call. {@code untrusted} is the request's user prompt as the call site
     * built it (the case data, before the outer fence); {@code answer} is the model's text when it answered
     * usably, else null.
     */
    public static LlmSafety assess(String untrusted, String answer) {
        // A call site's own <document source="…"> / </document> fences are not a break-out by the data: scan
        // what the data itself holds (the document bodies inside them were neutralised by PromptFence.document).
        List<String> in = scan(PromptFence.withoutOwnFences(untrusted));
        List<String> out = answer == null ? List.of() : scan(answer);
        boolean injection = in.stream().anyMatch(s -> DIRECTIVES.contains(s) || FENCE_BREAKOUT.equals(s));
        List<String> reasons = new ArrayList<>();
        for (String s : out) {
            if (ALWAYS_WITHHOLD.contains(s)) {
                reasons.add(s);
            } else if (WITHHOLD_ON_ECHO.contains(s) && in.contains(s)) {
                reasons.add(s + " echoed from the case data");
            }
        }
        if (answer != null) {
            String data = untrusted == null ? "" : visible(untrusted);
            for (String u : urls(answer)) {
                if (!data.contains(u)) {
                    reasons.add("a web address the case data does not contain");
                    break;
                }
            }
        }
        boolean quarantined = !reasons.isEmpty();
        String reason = quarantined
                ? "The model's answer was withheld: it carried " + String.join("; ", reasons)
                : null;
        Abstention abst = quarantined || answer == null ? null : abstention(answer);
        return new LlmSafety(injection, in, out, quarantined, reason, abst,
                answer == null ? 0 : notProvidedMarkers(answer), false, null);
    }
}
