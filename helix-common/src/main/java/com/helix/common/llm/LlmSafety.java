package com.helix.common.llm;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * What the one model boundary ({@link GovernedLlmClient}) observed about a single call (Theme C1–C3),
 * carried on the {@link LlmResult} so the capability that made the call can show it beside its advisory
 * output, and written to the usage ledger ({@link LlmUsage#getOutcome()} / {@code safetyFlags}).
 *
 * @param injectionSuspected  the untrusted case data carried instruction-like text ({@link PromptSafety#scan})
 * @param inputSignals        the signals found in the case data, in a fixed order
 * @param outputSignals       the signals found in the model's answer, in a fixed order
 * @param quarantined         the answer was WITHHELD: the caller saw a non-usable result and fell back
 * @param quarantineReason    why, for a person; null when not quarantined
 * @param abstention          the model answered with the abstention protocol; null otherwise
 * @param notProvidedMarkers  how many {@code [not provided]} / {@code [data gap: …]} markers the answer held
 * @param egressRefused       the endpoint's host is not on the governed egress allow-list; nothing was sent
 * @param egressHost          the refused host (never the full URL); null when not refused
 */
public record LlmSafety(boolean injectionSuspected, List<String> inputSignals, List<String> outputSignals,
                        boolean quarantined, String quarantineReason, Abstention abstention,
                        int notProvidedMarkers, boolean egressRefused, String egressHost) {

    public static final LlmSafety NONE = new LlmSafety(false, List.of(), List.of(), false, null, null, 0, false, null);

    public LlmSafety {
        inputSignals = inputSignals == null ? List.of() : List.copyOf(inputSignals);
        outputSignals = outputSignals == null ? List.of() : List.copyOf(outputSignals);
    }

    public static LlmSafety egressRefused(String host) {
        return new LlmSafety(false, List.of(), List.of(), false, null, null, 0, true, host);
    }

    /** True when there is anything to show a reviewer or to audit. */
    public boolean flagged() {
        return injectionSuspected || quarantined || egressRefused || abstention != null
                || outputSignals.stream().anyMatch(PromptSafety.DIRECTIVES::contains);
    }

    public LlmSafety withEgressRefused(String host) {
        return new LlmSafety(injectionSuspected, inputSignals, outputSignals, quarantined, quarantineReason,
                abstention, notProvidedMarkers, true, host);
    }

    /** A JSON-ready map in a fixed key order — the shape every advisory output and the UI read. */
    public Map<String, Object> toMap() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("injectionSuspected", injectionSuspected);
        m.put("inputSignals", inputSignals);
        m.put("outputSignals", outputSignals);
        m.put("quarantined", quarantined);
        m.put("quarantineReason", quarantineReason);
        m.put("abstained", abstention != null);
        m.put("abstention", abstention == null ? null : abstention.toMap());
        m.put("notProvidedMarkers", notProvidedMarkers);
        m.put("egressRefused", egressRefused);
        m.put("egressHost", egressHost);
        return m;
    }

    /**
     * The {@code promptSafety} block an advisory output persists and shows (Theme C1–C3): the boundary's
     * observation ({@code s}, null when no model call was made) and the platform's OWN abstentions for this
     * output (a missing fact, a conflicting source, a policy), the first of which is reported as
     * {@code abstention} unless the model's own came first. Null when there is nothing to report, so a clean
     * output is byte-identical to before.
     */
    public static Map<String, Object> block(LlmSafety s, List<Abstention> own) {
        List<Abstention> mine = own == null ? List.of() : own.stream().filter(java.util.Objects::nonNull).toList();
        boolean modelFlag = s != null && s.flagged();
        if (!modelFlag && mine.isEmpty()) {
            return null;
        }
        Map<String, Object> m = new LinkedHashMap<>(s == null ? NONE.toMap() : s.toMap());
        Abstention first = s != null && s.abstention() != null ? s.abstention() : (mine.isEmpty() ? null : mine.get(0));
        m.put("abstained", first != null);
        m.put("abstention", first == null ? null : first.toMap());
        if (!mine.isEmpty()) {
            m.put("platformAbstentions", mine.stream().map(Abstention::toMap).toList());
        }
        return m;
    }

    /** The ledger's {@code safety_flags} column: a compact, ordered, comma-joined list (at most 200 chars). */
    public String ledgerFlags() {
        List<String> f = new ArrayList<>();
        if (injectionSuspected) f.add("INJECTION_SUSPECTED");
        for (String s : inputSignals) f.add("in:" + s);
        for (String s : outputSignals) f.add("out:" + s);
        if (quarantined) f.add("QUARANTINED");
        if (abstention != null) f.add("ABSTAINED:" + abstention.kind());
        if (notProvidedMarkers > 0) f.add("NOT_PROVIDED:" + notProvidedMarkers);
        if (egressRefused) f.add("EGRESS_REFUSED");
        String joined = String.join(",", f);
        return joined.isEmpty() ? null : (joined.length() > 200 ? joined.substring(0, 200) : joined);
    }

    /**
     * Merges the observations of several calls made for one output (a capability that calls the model more
     * than once): any flag set on one is set on the merge; the first abstention and reason win.
     */
    public static LlmSafety merge(List<LlmSafety> all) {
        LlmSafety out = NONE;
        if (all == null) {
            return out;
        }
        for (LlmSafety s : all) {
            if (s == null) continue;
            List<String> in = union(out.inputSignals, s.inputSignals);
            List<String> o = union(out.outputSignals, s.outputSignals);
            out = new LlmSafety(out.injectionSuspected || s.injectionSuspected, in, o,
                    out.quarantined || s.quarantined,
                    out.quarantineReason != null ? out.quarantineReason : s.quarantineReason,
                    out.abstention != null ? out.abstention : s.abstention,
                    out.notProvidedMarkers + s.notProvidedMarkers,
                    out.egressRefused || s.egressRefused,
                    out.egressHost != null ? out.egressHost : s.egressHost);
        }
        return out;
    }

    private static List<String> union(List<String> a, List<String> b) {
        List<String> out = new ArrayList<>(a);
        for (String x : b) if (!out.contains(x)) out.add(x);
        return out;
    }
}
