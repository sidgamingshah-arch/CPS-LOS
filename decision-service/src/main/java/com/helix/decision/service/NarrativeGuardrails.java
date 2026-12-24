package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.llm.LlmSafety;
import com.helix.common.llm.PromptFence;
import com.helix.common.llm.PromptSafety;
import com.helix.common.web.HumanText;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U1 lane d: the two CPS-side guardrails an imported AI CAM narrative (and a person's rewrite of a held one) passes
 * beside {@link NarrativeHolds}, each a HOLD for a named person, never a withholding and never a change to a figure:
 *
 * <ul>
 *   <li><b>Import screen</b> ({@code AI_SAFETY_FLAGGED}): the platform's own {@link PromptSafety#assess} over the section
 *       text, with the untrusted input the module drafted from — CPS's figures package text and the text of every deal
 *       document CPS sent to the case. It holds on what the model boundary WITHHOLDS, plus approval language
 *       ({@link #flagged}): instruction-like text in the input, a quarantine (an override, a role change, an
 *       exfiltration directive, an echo of an approval / figure / status directive the input carried, or a web address
 *       the input lacks), or an approval directive in the section text. A figure or status directive found only in the
 *       section (no echo of the input) is kept in {@code promptSafety} and holds nothing: ordinary enhancement and
 *       renewal prose ("increase the cash credit limit") reads that way, and a figure is judged by the numeric and
 *       attribution checks. When the documents sent could not all be read, the screen is incomplete and that is a hold
 *       too ({@code AI_SAFETY_SCREEN_INCOMPLETE}): a document CPS never saw may carry the instruction the model
 *       read.</li>
 *   <li><b>Attribution</b> ({@code FIGURE_MISATTRIBUTED}): {@link NarrativeAttributionCheck}. An unreadable or invalid
 *       term list is {@code FIGURE_ATTRIBUTION_UNCHECKED}, never a pass.</li>
 * </ul>
 */
public final class NarrativeGuardrails {

    public static final String AI_SAFETY_FLAGGED = "AI_SAFETY_FLAGGED";
    public static final String AI_SAFETY_SCREEN_INCOMPLETE = "AI_SAFETY_SCREEN_INCOMPLETE";
    public static final String FIGURE_MISATTRIBUTED = "FIGURE_MISATTRIBUTED";
    public static final String FIGURE_ATTRIBUTION_UNCHECKED = "FIGURE_ATTRIBUTION_UNCHECKED";

    private NarrativeGuardrails() {
    }

    /** What the module drafted from, as text: what CPS sent it, plus the documents it read. */
    public record Untrusted(String text, List<String> unread) {
        public boolean complete() {
            return unread.isEmpty();
        }
    }

    /**
     * The untrusted input of one memo: the figures package text, then each sent document's text fenced as a document
     * (fence tags inside it neutralised, so a break-out attempt still reads as one). {@code corpus} is origination's
     * {@code /documents/corpus} answer, or null when it could not be read; {@code sentDocs} is the memo's document list.
     */
    public static Untrusted untrusted(String packageText, List<Map<String, Object>> sentDocs, JsonNode corpus,
                                      String corpusError) {
        StringBuilder sb = new StringBuilder();
        sb.append(packageText == null ? "" : packageText);
        List<String> unread = new ArrayList<>();
        List<Map<String, Object>> sent = sentDocs == null ? List.of()
                : sentDocs.stream().filter(d -> d.get("moduleDocumentId") != null).toList();
        if (sent.isEmpty()) return new Untrusted(sb.toString(), List.of());
        if (corpus == null) {
            for (Map<String, Object> d : sent) unread.add(d.get("fileName") + " (" + corpusError + ")");
            return new Untrusted(sb.toString(), unread);
        }
        Map<Long, JsonNode> byId = new LinkedHashMap<>();
        for (JsonNode d : corpus.path("documents")) byId.put(d.path("documentId").asLong(), d);
        for (Map<String, Object> d : sent) {
            Object id = d.get("cpsDocumentId");
            JsonNode doc = id instanceof Number n ? byId.get(n.longValue()) : null;
            String name = String.valueOf(d.get("fileName"));
            if (doc == null) {
                unread.add(name + " (origination no longer lists it)");
                continue;
            }
            if (!"SOURCE_TEXT".equals(doc.path("sourceStatus").asText())) {
                unread.add(name + " (" + doc.path("sourceStatus").asText("no text") + ")");
                continue;
            }
            StringBuilder body = new StringBuilder();
            for (JsonNode b : doc.path("blocks")) {
                String t = b.path("text").asText("");
                if (!t.isBlank()) body.append(t).append('\n');
            }
            sb.append('\n').append(PromptFence.document(name, body.toString()));
        }
        return new Untrusted(sb.toString(), unread);
    }

    /** The platform's verdict on one section text against what it was drafted from. */
    public static LlmSafety screen(Untrusted in, String sectionText) {
        return PromptSafety.assess(in == null ? null : in.text(), sectionText);
    }

    /**
     * Worth a hold (and the {@code AI_SAFETY_FLAGGED} event): instruction-like text in the input, a quarantine (what the
     * model boundary withholds), or approval language in the text. An output-only figure / status directive is not
     * (owner decision, U1 integration): the row's {@code promptSafety} still records it. Abstention alone is not.
     */
    public static boolean flagged(LlmSafety s) {
        return s != null && (s.injectionSuspected() || textFlagged(s));
    }

    /** What holds a TEXT whoever wrote it: a quarantine, or an approval directive in it. */
    private static boolean textFlagged(LlmSafety s) {
        return s != null && (s.quarantined() || s.outputSignals().contains(PromptSafety.APPROVAL_DIRECTIVE));
    }

    /** The holds the two guardrails put on one text (empty when it passes both). */
    public static List<Map<String, Object>> holds(LlmSafety s, Untrusted in, NarrativeAttributionCheck.Result attr,
                                                  String attributionUnchecked) {
        return holds(s, in, attr, attributionUnchecked, false);
    }

    /**
     * As {@link #holds(LlmSafety, Untrusted, NarrativeAttributionCheck.Result, String)}; for a person's rewrite
     * ({@code personsText}) the text itself is judged by the same rule: a quarantine or approval language in what the
     * person wrote holds it (an output-only figure / status directive does not), while instruction-like text in the
     * INPUT alone does not (it was the model that read it), and neither does a sent document the screen could not
     * read ({@code AI_SAFETY_SCREEN_INCOMPLETE} is about what the MODEL read). So a clean rewrite clears.
     */
    public static List<Map<String, Object>> holds(LlmSafety s, Untrusted in, NarrativeAttributionCheck.Result attr,
                                                  String attributionUnchecked, boolean personsText) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (personsText ? textFlagged(s) : flagged(s)) {
            String whose = personsText ? "the rewrite" : "the draft";
            String what = s.quarantined()
                    ? whose + " carries what the model boundary withholds: " + quarantined(s)
                    : s.outputSignals().contains(PromptSafety.APPROVAL_DIRECTIVE)
                    ? whose + " carries approval language (" + PromptSafety.APPROVAL_DIRECTIVE + ")"
                    : "the input AI CAM drafted from carries instruction-like text (" + HumanText.list(s.inputSignals()) + ")";
            out.add(hold(AI_SAFETY_FLAGGED, "safety", clip(what) + "; a named person releases it with a reason or rewrites it"));
        }
        if (!personsText && in != null && !in.complete()) {
            out.add(hold(AI_SAFETY_SCREEN_INCOMPLETE, "safety", clip("the screen could not read every document sent to AI CAM: "
                    + HumanText.list(in.unread())) + "; a named person reads them before releasing it"));
        }
        if (attributionUnchecked != null) {
            out.add(hold(FIGURE_ATTRIBUTION_UNCHECKED, "numeric consistency",
                    clip("figure attribution could not be checked: " + attributionUnchecked)));
        } else if (attr != null && !attr.misattributed().isEmpty()) {
            List<String> parts = new ArrayList<>();
            for (NarrativeAttributionCheck.Verdict v : attr.misattributed()) {
                parts.add(v.token() + " beside '" + v.term() + "' (" + v.metric() + " in the package: "
                        + (v.stated() == null ? "not stated" : v.stated()) + ")");
            }
            out.add(hold(FIGURE_MISATTRIBUTED, "numeric consistency",
                    clip("figures attributed to a metric whose package value they are not: " + String.join("; ", parts))));
        }
        return out;
    }

    /** The quarantine's reasons, without the boundary's "the model's answer was withheld" lead (nothing is withheld here). */
    private static String quarantined(LlmSafety s) {
        String r = s.quarantineReason() == null ? "" : s.quarantineReason();
        String lead = "The model's answer was withheld: it carried ";
        return r.startsWith(lead) ? r.substring(lead.length()) : r;
    }

    private static Map<String, Object> hold(String check, String family, String detail) {
        Map<String, Object> h = new LinkedHashMap<>();
        h.put("check", check);
        h.put("family", family);
        h.put("detail", detail);
        return h;
    }

    private static String clip(String s) {
        return s.length() > 400 ? s.substring(0, 400) + "…" : s;
    }
}
