package com.helix.origination.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.taxonomy.CanonicalChart;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Resolves the active FINANCIAL_TEMPLATE for a deal (jurisdiction, segment) from
 * config-service and parses it into a typed view. The template AUGMENTS the
 * canonical chart with extra input lines, derived lines, and ratios (formulas).
 * Degrades to {@link FinancialTemplate#EMPTY} when none resolves / config is
 * unreachable — so spreading always works on the canonical chart alone.
 */
@Component
public class FinancialTemplateClient {

    private static final Logger log = LoggerFactory.getLogger(FinancialTemplateClient.class);

    private final RestClient config;

    public FinancialTemplateClient(@Value("${helix.config-service.base-url}") String baseUrl) {
        // Explicit timeouts matter here more than on most clients: this resolve now also happens
        // inside overrideCell's WRITE transaction (to recompute template-derived lines), and that
        // transaction holds the service's SINGLE SQLite connection. Without a timeout, an
        // unresponsive config-service would stall the connection for the JDK default (effectively
        // forever), blocking every other writer in the service rather than failing one request.
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory();
        factory.setReadTimeout(Duration.ofSeconds(5));
        this.config = RestClient.builder()
                .requestFactory(factory)
                .baseUrl(baseUrl)
                .build();
    }

    public record Line(String key, String label) { }

    public record Formula(String key, String label, String formula) { }

    public record FinancialTemplate(String templateKey, List<Line> extraInputs,
                                    List<Formula> extraDerived, List<Formula> extraRatios,
                                    /** Extraction-field-name (trimmed, lower-cased) → the spread line
                                     *  the extracted figure is written to. Drives the doc-intel →
                                     *  spread bridge so "extraction happens against the template
                                     *  master". Empty → the consumer's built-in default map applies
                                     *  (byte-identical to today). Every VALUE here is a cell a figure
                                     *  may be entered on — a dead or engine-computed target is
                                     *  refused at authoring and dropped on parse, so this map can
                                     *  never place a figure on a line nothing reads. */
                                    Map<String, String> extractionMap) {
        public static final FinancialTemplate EMPTY =
                new FinancialTemplate("(none)", List.of(), List.of(), List.of(), Map.of());

        public boolean hasExtras() {
            return !extraInputs.isEmpty() || !extraDerived.isEmpty() || !extraRatios.isEmpty();
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private record ResolveDto(String recordKey, Map<String, Object> payload) { }

    public FinancialTemplate resolve(String jurisdiction, String sector, String segment) {
        try {
            ResolveDto dto = config.get().uri(uri -> uri.path("/api/financial-templates/resolve")
                            .queryParam("jurisdiction", jurisdiction == null ? "" : jurisdiction)
                            .queryParam("sector", sector == null ? "" : sector)
                            .queryParam("segment", segment == null ? "" : segment)
                            .build())
                    .retrieve().body(ResolveDto.class);
            if (dto == null || dto.payload() == null) return FinancialTemplate.EMPTY;
            return parse(dto.payload());
        } catch (Exception e) {
            log.warn("FINANCIAL_TEMPLATE resolve unavailable for {}/{}/{} ({}) — canonical chart only",
                    jurisdiction, sector, segment, e.getMessage());
            return FinancialTemplate.EMPTY;
        }
    }

    @SuppressWarnings("unchecked")
    private FinancialTemplate parse(Map<String, Object> p) {
        String key = String.valueOf(p.getOrDefault("templateKey", "(none)"));
        List<Line> inputs = new ArrayList<>();
        if (p.get("extraInputLines") instanceof List<?> l) {
            for (Object o : l) if (o instanceof Map<?, ?> m) {
                inputs.add(new Line(str(m.get("key")), str(m.get("label"))));
            }
        }
        return new FinancialTemplate(key, inputs, formulas(p.get("extraDerivedLines")),
                formulas(p.get("extraRatios")), extractionMap(key, p.get("extractionMap"), inputs));
    }

    /**
     * Parses {@code payload.extractionMap} ({extraction field name → the spread line the extracted
     * figure is written to}); keys are trimmed and lower-cased to match the consumer's lookup.
     * Non-map / null → an empty map, i.e. the consumer's built-in default applies verbatim.
     *
     * <p>A mapping whose TARGET is not a cell a figure can be entered on is DROPPED here and logged,
     * not passed on. It used to be passed on unchecked, and the consumer writes
     * {@code lines.put(target, value)} without validating it: a target naming a line that does not
     * exist put the extracted figure on a cell nothing reads, left the line it was meant to fill
     * ABSENT, and an absent line is read downstream as {@code 0.0} — a missing figure
     * indistinguishable from a real zero, on the path into rating and pricing. config-service now
     * REFUSES such a template at maker-submit and checker-approve
     * ({@code TemplateFormulaValidator}); this is the runtime belt for a master that was seeded or
     * authored before that gate existed, so a dead key cannot reach the figure path from stored
     * data either. Dropping the entry falls back to the built-in default for that field — a live
     * canonical key — which is the conservative reading and never invents a figure.
     *
     * <p>Legal targets are exactly the cells a figure may be ENTERED on: the canonical INPUT lines
     * (read from the one shared {@link CanonicalChart}, so this cannot drift from the chart the
     * engine spreads) plus this template's own declared {@code extraInputLines}. A canonical
     * DERIVED or cash-flow line is not one: the engine computes those, and the spread builder
     * rejects a period that supplies one outright.
     */
    private Map<String, String> extractionMap(String templateKey, Object raw, List<Line> declaredInputs) {
        Map<String, String> out = new LinkedHashMap<>();
        if (!(raw instanceof Map<?, ?> m)) {
            return out;
        }
        // Keyed on the TRIMMED declared key but carrying the declared key VERBATIM: config-service's
        // authoring gate trims an authored line key before it resolves anything, while the spread
        // engine keys the cell on exactly what the payload says. Looking the target up trimmed and
        // emitting the declared spelling means the figure lands on the line that was declared, and
        // a padded declaration cannot pass authoring and then be dropped here.
        Map<String, String> declaredByTrimmedKey = new LinkedHashMap<>();
        for (Line line : declaredInputs) {
            if (line.key() != null) declaredByTrimmedKey.putIfAbsent(line.key().trim(), line.key());
        }
        for (Map.Entry<?, ?> en : m.entrySet()) {
            if (en.getKey() == null || en.getValue() == null) continue;
            String field = String.valueOf(en.getKey()).trim().toLowerCase(Locale.ROOT);
            String target = String.valueOf(en.getValue()).trim();
            if (field.isEmpty() || target.isEmpty()) continue;
            String declaredExtraInput = declaredByTrimmedKey.get(target);
            if (declaredExtraInput != null) {
                out.put(field, declaredExtraInput);
                continue;
            }
            if (!CanonicalChart.INPUT_LINES.contains(target)) {
                log.warn("FINANCIAL_TEMPLATE {} maps extraction field '{}' to '{}', which is not a "
                                + "spread line a figure can be entered on ({}) — dropping that entry so "
                                + "the figure is not written to a dead cell; the built-in default "
                                + "applies for this field",
                        templateKey, field, target,
                        CanonicalChart.isDerived(target) ? "the engine computes it"
                                : "it is neither a canonical input line nor one of this template's "
                                  + "extraInputLines");
                continue;
            }
            out.put(field, target);
        }
        return out;
    }

    @SuppressWarnings("unchecked")
    private List<Formula> formulas(Object raw) {
        List<Formula> out = new ArrayList<>();
        if (raw instanceof List<?> l) {
            for (Object o : l) if (o instanceof Map<?, ?> m) {
                out.add(new Formula(str(m.get("key")), str(m.get("label")), str(m.get("formula"))));
            }
        }
        return out;
    }

    private static String str(Object o) { return o == null ? null : String.valueOf(o); }
}
