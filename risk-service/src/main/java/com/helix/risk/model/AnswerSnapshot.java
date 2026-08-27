package com.helix.risk.model;

import com.helix.risk.entity.ModelAnswer;
import com.helix.risk.repo.ModelAnswerRepository;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * The ONE reader that turns persisted {@link ModelAnswer} rows into the flat shapes the
 * deterministic evaluators consume: a scalar {@code questionKey -> value} map for
 * {@link Scorer} / {@link VisibilityEvaluator}, and per-ITERATIVE-question row counts +
 * item lists for {@link ConstraintValidator}.
 *
 * <p>Extracted deliberately: the scoring-model engine and the guided questionnaire both
 * need "what are the answers right now?", and two independent implementations of that
 * mapping would be free to drift — which for a credit-consequential score is a real
 * hazard (the questionnaire's completeness/visibility view would stop agreeing with the
 * engine's own scoring). Read-only: it never writes and never audits.</p>
 */
@Component
public class AnswerSnapshot {

    private final ModelAnswerRepository answers;

    public AnswerSnapshot(ModelAnswerRepository answers) {
        this.answers = answers;
    }

    /**
     * @param scalar     answered non-iterative questions, {@code questionKey -> value}
     * @param source     where each scalar answer came from (HUMAN | AI | SYSTEM)
     * @param rationale  per-answer rationale for AI / module-sourced values
     * @param iterCounts per-ITERATIVE-question row count
     * @param iterItems  per-ITERATIVE-question rows, each a field map plus {@code _index}
     */
    public record State(Map<String, String> scalar, Map<String, String> source,
                        Map<String, String> rationale, Map<String, Integer> iterCounts,
                        Map<String, List<Map<String, Object>>> iterItems) {
    }

    public State of(Long instanceId) {
        Map<String, String> scalar = new LinkedHashMap<>();
        Map<String, String> source = new LinkedHashMap<>();
        Map<String, String> rationale = new LinkedHashMap<>();
        Map<String, Integer> iterCounts = new LinkedHashMap<>();
        Map<String, List<Map<String, Object>>> iterItems = new LinkedHashMap<>();

        // group iterative item fields by (questionKey, itemIndex)
        Map<String, TreeMap<Integer, Map<String, Object>>> iter = new LinkedHashMap<>();
        for (ModelAnswer a : answers.findByInstanceIdOrderByIdAsc(instanceId)) {
            if (a.getItemIndex() == null) {
                scalar.put(a.getQuestionKey(), a.getValueText());
                if (a.getSource() != null) source.put(a.getQuestionKey(), a.getSource());
                if (a.getRationale() != null) rationale.put(a.getQuestionKey(), a.getRationale());
            } else {
                iter.computeIfAbsent(a.getQuestionKey(), k -> new TreeMap<>())
                        .computeIfAbsent(a.getItemIndex(), k -> new LinkedHashMap<>())
                        .put(a.getItemFieldKey() == null ? "value" : a.getItemFieldKey(), a.getValueText());
            }
        }
        for (var e : iter.entrySet()) {
            iterCounts.put(e.getKey(), e.getValue().size());
            List<Map<String, Object>> items = new ArrayList<>();
            for (var row : e.getValue().entrySet()) {
                Map<String, Object> item = new LinkedHashMap<>(row.getValue());
                item.put("_index", row.getKey());
                items.add(item);
            }
            iterItems.put(e.getKey(), items);
        }
        return new State(scalar, source, rationale, iterCounts, iterItems);
    }
}
