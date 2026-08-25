package com.helix.common.formula;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Dependency ordering for a set of authored formulas — the companion to
 * {@link FormulaEvaluator#analyse(String)}.
 * <p>A configurable template declares derived lines as {@code {key, label, formula}} triples,
 * and a formula may reference another derived line of the same template. Evaluating in
 * DECLARATION order silently resolves a forward reference to 0 (the evaluator's
 * unknown-identifier convention), so {@code A = B + 1} declared above {@code B} yields a
 * wrong deterministic figure with no error anywhere. This class computes the dependency-first
 * order (Kahn, stable) so evaluation is order-insensitive, and names the keys that cannot be
 * ordered at all — a dependency cycle — so the authoring gate can reject them.
 * <p>Stability matters: the emitted order preserves the caller's declaration order wherever
 * dependencies permit, so a template that is already hand-ordered correctly produces the
 * IDENTICAL evaluation order (and therefore byte-identical figures) after this change.
 */
public final class FormulaGraph {

    private FormulaGraph() { }

    /**
     * @param ordered    the keys in dependency-first evaluation order
     * @param cyclic     keys that could not be ordered because they take part in (or depend on)
     *                   a dependency cycle — in declaration order
     */
    public record Order(List<String> ordered, List<String> cyclic) {

        public boolean acyclic() {
            return cyclic.isEmpty();
        }
    }

    /**
     * Kahn topological sort over {@code key -> referenced keys}. References to keys OUTSIDE the
     * map (canonical chart lines, drivers, …) are already-available inputs and are ignored;
     * only intra-set references constrain the order. Pass an insertion-ordered map (e.g.
     * {@code LinkedHashMap}) — its iteration order is the declaration order the result stays
     * faithful to.
     */
    public static Order order(Map<String, Set<String>> dependencies) {
        List<String> ordered = new ArrayList<>();
        Set<String> placed = new LinkedHashSet<>();
        boolean progress = true;
        while (progress && placed.size() < dependencies.size()) {
            progress = false;
            for (Map.Entry<String, Set<String>> e : dependencies.entrySet()) {
                if (placed.contains(e.getKey())) continue;
                boolean ready = true;
                for (String d : e.getValue()) {
                    // Only intra-set references constrain the order; a self-reference never
                    // becomes ready, so `A = A + 1` falls out as cyclic.
                    if (dependencies.containsKey(d) && !placed.contains(d)) {
                        ready = false;
                        break;
                    }
                }
                if (ready) {
                    ordered.add(e.getKey());
                    placed.add(e.getKey());
                    progress = true;
                }
            }
        }
        List<String> cyclic = new ArrayList<>();
        for (String k : dependencies.keySet()) {
            if (!placed.contains(k)) cyclic.add(k);
        }
        return new Order(ordered, cyclic);
    }
}
