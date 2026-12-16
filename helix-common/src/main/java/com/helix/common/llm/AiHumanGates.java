package com.helix.common.llm;

import com.helix.common.audit.AuditEvent;

import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Theme C4 — the HUMAN outcome of AI output, read from the human gates' own audit events. Nothing here is
 * derived beyond what a gate recorded: an output's decision (confirmed / rejected) is its gate event, an edit is an
 * edit event on the same output before the decision (or the confirm event's own {@code edited} flag when the gate
 * takes the edits in the confirm itself), and whether a MODEL drafted the output is the gate event's
 * {@code modelDrafted} detail — the output's own flag, stamped by the gate. A gate event that does not state it
 * (written before the key existed) counts under {@code provenanceNotStated}, never as model-drafted.
 *
 * <p>Rates are over model-drafted outputs (the AI's output a person changed / refused). A rate whose denominator is
 * zero is {@code null} — "Not stated", never 0.</p>
 *
 * <p>Each gate names the ledger capability whose output it decides. A gate a service does not host simply finds no
 * events there; each service reports the gates over its own audit trail.</p>
 */
public final class AiHumanGates {

    private AiHumanGates() {
    }

    /**
     * One human gate over one capability's output.
     *
     * @param capability    the ledger capability ({@link LlmUsage#getCapability()}) whose output this gate decides
     * @param subjectType   the gate events' subject type
     * @param idKey         the detail key naming the output when the subject is the deal (null: the subject id is it)
     * @param confirmEvents gate events that accept the output
     * @param rejectEvents  gate events that refuse it
     * @param editEvents    events that change the output before its decision (same subject); empty when none exist
     * @param editedFlagKey the confirm event's detail key stating that the person changed values in the confirm
     *                      itself (null when the gate has no such flag)
     * @param what          one line for a person: what the gate is
     */
    public record Gate(String capability, String subjectType, String idKey, Set<String> confirmEvents,
                       Set<String> rejectEvents, Set<String> editEvents, String editedFlagKey, String what) {

        public Set<String> decisionEvents() {
            Set<String> s = new LinkedHashSet<>(confirmEvents);
            s.addAll(rejectEvents);
            return s;
        }

        public boolean hasEditGate() {
            return !editEvents.isEmpty() || editedFlagKey != null;
        }
    }

    /** The governed AI outputs that pass a named human gate today. */
    public static final List<Gate> GATES = List.of(
            new Gate("commentary", "ProposalCommentary", null,
                    Set.of("COMMENTARY_CONFIRMED"), Set.of("COMMENTARY_REJECTED"), Set.of("COMMENTARY_EDITED"), null,
                    "Proposal commentary: a reviewer may edit a draft, then confirms or rejects it"),
            new Gate("doc-extract", "Application", "extractionId",
                    Set.of("DOC_EXTRACTION_CONFIRMED"), Set.of("DOC_EXTRACTION_REJECTED"), Set.of(), null,
                    "Document-intelligence extraction: confirmed or rejected as a whole (no edit gate)"),
            new Gate("covenant-extract", "Application", "extractionId",
                    Set.of("COVENANT_EXTRACTION_CONFIRMED"), Set.of("COVENANT_EXTRACTION_REJECTED"), Set.of(), "edited",
                    "Covenant extraction: confirmed (with or without edited terms) into a covenant, or rejected"),
            new Gate("collateral-extract", "Application", "extractionId",
                    Set.of("COLLATERAL_EXTRACTION_CONFIRMED"), Set.of("COLLATERAL_EXTRACTION_REJECTED"), Set.of(), "edited",
                    "Collateral extraction: confirmed (with or without edited values) into a collateral, or rejected"),
            new Gate("covenant-certificate", "Application", "assessmentId",
                    Set.of("CERTIFICATE_ASSESSMENT_CONFIRMED"), Set.of("CERTIFICATE_ASSESSMENT_REJECTED"), Set.of(), null,
                    "Compliance-certificate assessment: confirmed or rejected (no edit gate)"),
            new Gate("report-extract", "Application", "findingId",
                    Set.of("THIRD_PARTY_FINDING_CONFIRMED"), Set.of("THIRD_PARTY_FINDING_REJECTED"), Set.of(), null,
                    "Third-party report findings (E2): each confirmed or rejected by a person other than the analyst "
                            + "(no edit gate)"),
            new Gate("doc-translation", "DocumentTranslation", null,
                    Set.of("TRANSLATION_VERIFIED"), Set.of("TRANSLATION_REJECTED"), Set.of(), null,
                    "Document translation (E3): a person other than the requester verifies it against the original "
                            + "side by side, or rejects it (no edit gate)"));

    public static Gate forCapability(String capability) {
        for (Gate g : GATES) {
            if (g.capability().equals(capability)) {
                return g;
            }
        }
        return null;
    }

    /** Every event type any gate reads (decisions and edits). */
    public static Set<String> decisionEventTypes() {
        Set<String> s = new LinkedHashSet<>();
        for (Gate g : GATES) {
            s.addAll(g.decisionEvents());
        }
        return s;
    }

    /** The output a gate event decides or edits: the detail key when the gate names one, else the subject id. */
    static String outputId(Gate g, AuditEvent e) {
        if (g.idKey() == null) {
            return e.getSubjectId();
        }
        Object v = e.getDetail() == null ? null : e.getDetail().get(g.idKey());
        if (v == null) {
            return null;
        }
        String s = String.valueOf(v);
        // A JSON number read back as a double ("12.0") names the same output as "12".
        return s.endsWith(".0") ? s.substring(0, s.length() - 2) : s;
    }

    /** {@code modelDrafted} as the gate recorded it: TRUE / FALSE, or null when the event does not state it. */
    static Boolean modelDrafted(AuditEvent e) {
        Object v = e.getDetail() == null ? null : e.getDetail().get("modelDrafted");
        if (v instanceof Boolean b) return b;
        if (v instanceof String s && !s.isBlank()) return Boolean.parseBoolean(s.trim());
        return null;
    }

    /**
     * The gate's outcomes for the decisions of one period.
     *
     * @param decisions the gate's decision events in the period (any order)
     * @param edits     the gate's edit events for those outputs (any time; only those before the decision count)
     */
    public static Map<String, Object> evaluate(Gate g, List<AuditEvent> decisions, List<AuditEvent> edits) {
        // The LAST decision of an output in the period is its decision (a gate decides once; a re-decision would be
        // the later event).
        Map<String, AuditEvent> decisionOf = new LinkedHashMap<>();
        int unidentified = 0;
        for (AuditEvent e : decisions) {
            if (!g.decisionEvents().contains(e.getEventType()) || !g.subjectType().equals(e.getSubjectType())) {
                continue;
            }
            String id = outputId(g, e);
            if (id == null) {
                unidentified++;
                continue;
            }
            AuditEvent prev = decisionOf.get(id);
            if (prev == null || !prev.getOccurredAt().isAfter(e.getOccurredAt())) {
                decisionOf.put(id, e);
            }
        }
        Map<String, Instant> firstEdit = new HashMap<>();
        for (AuditEvent e : edits == null ? List.<AuditEvent>of() : edits) {
            if (!g.editEvents().contains(e.getEventType())) continue;
            String id = outputId(g, e);
            if (id == null || e.getOccurredAt() == null) continue;
            firstEdit.merge(id, e.getOccurredAt(), (a, b) -> a.isBefore(b) ? a : b);
        }
        Tally model = new Tally(), engine = new Tally(), unstated = new Tally();
        List<Map<String, Object>> sample = new ArrayList<>();
        for (Map.Entry<String, AuditEvent> en : decisionOf.entrySet()) {
            AuditEvent e = en.getValue();
            boolean confirmed = g.confirmEvents().contains(e.getEventType());
            boolean edited = false;
            if (confirmed) {
                Instant fe = firstEdit.get(en.getKey());
                edited = fe != null && e.getOccurredAt() != null && !fe.isAfter(e.getOccurredAt());
                if (!edited && g.editedFlagKey() != null && e.getDetail() != null
                        && Boolean.TRUE.equals(e.getDetail().get(g.editedFlagKey()))) {
                    edited = true;
                }
            }
            Boolean md = modelDrafted(e);
            Tally t = md == null ? unstated : (md ? model : engine);
            t.add(confirmed, edited);
            if (sample.size() < 50) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("output", en.getKey());
                m.put("decision", confirmed ? "CONFIRMED" : "REJECTED");
                m.put("editedBeforeConfirm", confirmed ? edited : null);
                m.put("modelDrafted", md);
                m.put("decidedBy", e.getActor());
                m.put("decidedAt", e.getOccurredAt() == null ? null : e.getOccurredAt().toString());
                sample.add(m);
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("capability", g.capability());
        out.put("gate", g.what());
        out.put("editGate", g.hasEditGate());
        out.put("confirmEvents", List.copyOf(g.confirmEvents()));
        out.put("rejectEvents", List.copyOf(g.rejectEvents()));
        out.put("editEvents", g.editedFlagKey() == null ? List.copyOf(g.editEvents())
                : List.of(String.join("|", g.confirmEvents()) + "." + g.editedFlagKey()));
        out.put("modelDrafted", model.toMap(g.hasEditGate()));
        out.put("deterministic", engine.toMap(g.hasEditGate()));
        out.put("provenanceNotStated", unstated.decided);
        out.put("unidentifiedDecisions", unidentified);
        // The headline rates are the AI's: over model-drafted outputs only.
        out.put("editRate", g.hasEditGate() ? rate(model.editedBeforeConfirm, model.confirmed) : null);
        out.put("editRateBasis", g.hasEditGate()
                ? "model-drafted outputs a person changed before confirming / model-drafted outputs confirmed"
                : "this gate has no edit step, so an edit rate is not stated");
        out.put("rejectionRate", rate(model.rejected, model.decided));
        out.put("rejectionRateBasis", "model-drafted outputs rejected / model-drafted outputs decided");
        out.put("decisions", sample);
        return out;
    }

    static Double rate(long num, long den) {
        return den <= 0 ? null : Math.round((double) num / den * 10_000d) / 10_000d;
    }

    private static final class Tally {
        long decided, confirmed, rejected, editedBeforeConfirm;

        void add(boolean confirm, boolean edited) {
            decided++;
            if (confirm) {
                confirmed++;
                if (edited) editedBeforeConfirm++;
            } else {
                rejected++;
            }
        }

        Map<String, Object> toMap(boolean editGate) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("decided", decided);
            m.put("confirmed", confirmed);
            m.put("rejected", rejected);
            m.put("editedBeforeConfirm", editGate ? editedBeforeConfirm : null);
            return m;
        }
    }
}
