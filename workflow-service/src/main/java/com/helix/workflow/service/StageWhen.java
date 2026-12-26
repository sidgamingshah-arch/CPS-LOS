package com.helix.workflow.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.policy.DealSelector;
import com.helix.workflow.dto.WorkflowDefinitionDto;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;

/**
 * Theme K: a WORKFLOW_DEFINITION stage may carry a {@code when} predicate — a {@link DealSelector} over the deal's
 * product (facility type), amount band, segment, scheme, sector and jurisdiction — evaluated ONCE, when the flow is
 * created. A stage whose predicate does not hold is not part of that deal's flow (a site-visit stage only for loans
 * above a band, say). Conservative by construction:
 * <ul>
 *   <li>no stage declares {@code when}: the definition is returned untouched and the application is not read — the
 *       materialisation is byte-identical to before;</li>
 *   <li>the application cannot be read: every stage is kept (a stage is never dropped on doubt);</li>
 *   <li>the APPROVAL stage (the credit decision's stage) is always kept, whatever its {@code when} says.</li>
 * </ul>
 */
final class StageWhen {

    private static final Logger log = LoggerFactory.getLogger(StageWhen.class);

    private StageWhen() {
    }

    /** The outcome: the definition the flow is created from, and the stages left out with the reason. */
    record Filtered(WorkflowDefinitionDto def, List<Map<String, Object>> excluded) {
    }

    static boolean declaresWhen(WorkflowDefinitionDto def) {
        return def != null && def.stages().stream().anyMatch(s -> s.get("when") instanceof Map<?, ?>);
    }

    static Filtered filter(WorkflowDefinitionDto def, Supplier<JsonNode> application) {
        return filter(def, application, null);
    }

    /**
     * {@link #filter} with the facility-type vocabulary (Theme T, T1b). Only a stage whose {@code approval.action} is
     * {@code SHARIA_BOARD_VOTE} reads it: there the application's facility type matches {@code when.facilityTypes} by
     * its literal OR its canonical form (the cached resolver), so a bank alias of MURABAHA materialises the Sharia
     * stage. A vocabulary that was never loaded keeps that stage (never dropped on doubt). Every other stage is
     * byte-identical.
     */
    @SuppressWarnings("unchecked")
    static Filtered filter(WorkflowDefinitionDto def, Supplier<JsonNode> application,
                           com.helix.common.facility.FacilityTypeResolver resolver) {
        if (!declaresWhen(def)) return new Filtered(def, List.of());
        JsonNode app;
        try {
            app = application.get();
        } catch (RuntimeException e) {
            log.warn("workflow `when` predicates: the application could not be read ({}) — every stage is kept",
                    e.getMessage());
            return new Filtered(def, List.of());
        }
        if (app == null || app.isNull() || app.isMissingNode()) return new Filtered(def, List.of());
        DealSelector.Facts facts = DealSelector.Facts.of(text(app, "jurisdiction"), text(app, "segment"),
                text(app, "facilityType") == null ? List.of() : List.of(text(app, "facilityType")),
                text(app, "scheme"), text(app, "sector"),
                app.path("requestedAmount").isNumber() ? app.path("requestedAmount").asDouble() : null,
                text(app, "currency"));
        List<Map<String, Object>> kept = new ArrayList<>();
        List<Map<String, Object>> excluded = new ArrayList<>();
        for (Map<String, Object> st : def.stages()) {
            Object when = st.get("when");
            boolean approval = "APPROVAL".equals(String.valueOf(st.get("key")))
                    || "APPROVAL".equals(String.valueOf(st.get("lifecycleRole")));
            if (when instanceof Map<?, ?> w && !approval) {
                String why = DealSelector.mismatch((Map<String, Object>) w, facts);
                if (why != null && shariaStage(st)) {
                    String literal = text(app, "facilityType");
                    boolean loaded = resolver != null
                            && Boolean.TRUE.equals(resolver.vocabularyStatus().get("loaded"));
                    if (!loaded) {
                        why = null;   // the vocabulary was never read: the Sharia stage is kept, never dropped on doubt
                    } else if (literal != null) {
                        String canonical = resolver.canonicalFor(literal);
                        if (canonical != null) {
                            DealSelector.Facts asCanonical = DealSelector.Facts.of(facts.jurisdiction(),
                                    facts.segment(), List.of(canonical), facts.scheme(), facts.sector(),
                                    facts.amount(), facts.currency());
                            if (DealSelector.mismatch((Map<String, Object>) w, asCanonical) == null) why = null;
                        }
                    }
                }
                if (why != null) {
                    excluded.add(Map.of("stageKey", String.valueOf(st.get("key")), "reason", why));
                    continue;
                }
            }
            kept.add(st);
        }
        if (kept.isEmpty()) return new Filtered(def, List.of());   // never an empty flow
        return new Filtered(new WorkflowDefinitionDto(def.code(), def.version(), def.segment(), kept, excluded), excluded);
    }

    /** A stage declaring {@code approval.action: SHARIA_BOARD_VOTE} (Theme T). */
    private static boolean shariaStage(Map<String, Object> st) {
        return st.get("approval") instanceof Map<?, ?> a
                && "SHARIA_BOARD_VOTE".equals(String.valueOf(a.get("action")).trim());
    }

    private static String text(JsonNode n, String field) {
        JsonNode v = n.path(field);
        if (v.isMissingNode() || v.isNull()) return null;
        String s = v.asText();
        return s == null || s.isBlank() ? null : s.trim();
    }
}
