package com.helix.risk.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Resolves + parses the active PROJECTION_TEMPLATE for a deal from config-service.
 * The template is a driver model: each line formula references a driver, the
 * base-year actual ({@code base_<LINE>}), the prior projected year
 * ({@code prev_<LINE>}), or another current-year line ({@code <LINE>}).
 */
@Component
public class ProjectionTemplateClient {

    private static final Logger log = LoggerFactory.getLogger(ProjectionTemplateClient.class);

    private final RestClient config;

    public ProjectionTemplateClient(@Value("${helix.config-service.base-url}") String baseUrl) {
        this.config = HelixRestClients.build("risk.config", baseUrl);
    }

    /**
     * A driver assumption. {@code volatility} is the fractional standard deviation used by the
     * Monte-Carlo simulation (σ = |mean| × volatility), calibrated from industry / peer / historical
     * inputs; absent in the template → a conservative default. Inert for the deterministic proforma.
     */
    public record Driver(String key, String label, double defaultValue, double volatility) { }

    public record Line(String key, String label, String formula, String seedFrom) { }

    /**
     * One authored scenario: a code ({@code LIKELY} / {@code BEST} / {@code WORST}) and the
     * per-driver DELTAS it applies. Deltas are additive on the analyst's effective drivers.
     *
     * <p>Scenarios are CONFIG, never Java constants, and they resolve from two places — both of
     * them config. A bank that authors them on the template it already owns wins; otherwise the
     * governed {@code PROJECTION_SCENARIO_SET} master keyed by template key is used. With neither
     * present the consumer refuses rather than inventing a downside.</p>
     *
     * <p>{@code unparsedDeltas} names every delta key whose authored VALUE was present but not a
     * number (a quoted number, a null, a nested object). Those keys are deliberately not coerced
     * into {@link #deltas()} — see {@link #parseScenarios(Object)} — and carrying their NAMES out
     * of the parser is what lets the governance gate refuse them. Dropping them silently is what
     * turned {@code {"revenue_growth": "-0.05"}} into a WORST case with no deltas at all: a
     * downside column byte-identical to the base, published under a demand-shock label.</p>
     */
    public record Scenario(String code, String label, Map<String, Double> deltas,
                           List<String> unparsedDeltas) { }

    public record Template(String templateKey, int version, int horizonYears,
                           List<Driver> drivers, List<Line> lines,
                           /** The template's own scenarios block, or an EMPTY list when it
                            *  declares none — empty means "this source says nothing", which the
                            *  consumer answers by consulting the scenario-set master, not by
                            *  defaulting. */
                           List<Scenario> scenarios) { }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private record ResolveDto(String recordKey, int version, Map<String, Object> payload) { }

    public Template resolve(String jurisdiction, String sector, String segment) {
        try {
            ResolveDto dto = config.get().uri(uri -> uri.path("/api/projection-templates/resolve")
                            .queryParam("jurisdiction", jurisdiction == null ? "" : jurisdiction)
                            .queryParam("sector", sector == null ? "" : sector)
                            .queryParam("segment", segment == null ? "" : segment)
                            .build())
                    .retrieve().body(ResolveDto.class);
            if (dto == null || dto.payload() == null) {
                throw ApiException.conflict("No projection template configured for " + jurisdiction + "/" + segment);
            }
            return parse(dto.version(), dto.payload());
        } catch (ApiException e) {
            throw e;
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            // config-service answered, and no ACTIVE PROJECTION_TEMPLATE's selector matches this deal.
            String said = UpstreamErrors.refusal("config-service", nf).message();
            throw ApiException.conflict("No projection template is configured for jurisdiction "
                    + orAny(jurisdiction) + ", sector " + orAny(sector) + ", segment " + orAny(segment)
                    + " — author an ACTIVE PROJECTION_TEMPLATE whose selector matches"
                    + (said == null ? "" : " (config-service: " + said + ")"));
        } catch (Exception e) {
            log.warn("PROJECTION_TEMPLATE resolve failed for {}/{}/{} ({})", jurisdiction, sector, segment, e.getMessage());
            throw ApiException.conflict("No projection template available: " + UpstreamErrors.reason(e));
        }
    }

    private static String orAny(String v) {
        return v == null || v.isBlank() ? "(any)" : v;
    }

    @SuppressWarnings("unchecked")
    private Template parse(int version, Map<String, Object> p) {
        String key = String.valueOf(p.getOrDefault("templateKey", "(none)"));
        int horizon = p.get("horizonYears") instanceof Number n ? n.intValue() : 5;
        List<Driver> drivers = new ArrayList<>();
        if (p.get("drivers") instanceof List<?> l) {
            for (Object o : l) if (o instanceof Map<?, ?> m) {
                Object dv = m.get("defaultValue");
                Object vol = m.get("volatility");
                drivers.add(new Driver(str(m.get("key")), str(m.get("label")),
                        dv instanceof Number n ? n.doubleValue() : 0.0,
                        vol instanceof Number vn ? vn.doubleValue() : 0.15));
            }
        }
        List<Line> lines = new ArrayList<>();
        if (p.get("lines") instanceof List<?> l) {
            for (Object o : l) if (o instanceof Map<?, ?> m) {
                lines.add(new Line(str(m.get("key")), str(m.get("label")),
                        str(m.get("formula")), m.get("seedFrom") == null ? null : str(m.get("seedFrom"))));
            }
        }
        return new Template(key, version, horizon, drivers, lines, parseScenarios(p.get("scenarios")));
    }

    /**
     * Parses an authored {@code scenarios} block. A row with no {@code code} is skipped (it could
     * not be referred to); a delta that is not a number is NOT coerced to 0.0 — the difference
     * between "this scenario does not flex that driver" and "this scenario flexes it by nothing"
     * is exactly what the LIKELY check is about.
     *
     * <p>But not coercing is only half the job. This parser used to claim that "a mis-typed delta
     * surfaces as an unknown/absent driver flex at the governance gate", and it did not: the key
     * was dropped from the map entirely, {@code validateScenarios} iterates only what survived
     * parsing, and a WORST authored as {@code {"revenue_growth": "-0.05"}} therefore passed every
     * gate with an EMPTY deltas map and returned a stress column identical to the base. The key is
     * now carried out in {@link Scenario#unparsedDeltas()} so the gate can refuse it by name —
     * which is what makes the claim above true rather than merely written down.</p>
     */
    static List<Scenario> parseScenarios(Object raw) {
        List<Scenario> out = new ArrayList<>();
        if (!(raw instanceof List<?> rows)) return out;
        for (Object o : rows) {
            if (!(o instanceof Map<?, ?> m)) continue;
            String code = str(m.get("code"));
            if (code == null || code.isBlank()) continue;
            Map<String, Double> deltas = new LinkedHashMap<>();
            List<String> unparsed = new ArrayList<>();
            if (m.get("deltas") instanceof Map<?, ?> dm) {
                for (var e : dm.entrySet()) {
                    if (e.getKey() == null) continue;
                    String key = String.valueOf(e.getKey());
                    if (e.getValue() instanceof Number n) deltas.put(key, n.doubleValue());
                    else unparsed.add(key);
                }
            } else if (m.get("deltas") != null) {
                // The CONTAINER mis-typed (an array of {driver, delta} rows, a string): the same
                // silent-empty outcome as a mis-typed value, one level up, so it is carried out the
                // same way for the gate to refuse by name.
                unparsed.add("(deltas: authored as " + m.get("deltas").getClass().getSimpleName()
                        + ", not an object)");
            } else if (m.containsKey("delta")) {
                unparsed.add("(delta: no 'deltas' object — misspelled key)");
            }
            String label = str(m.get("label"));
            out.add(new Scenario(code.trim().toUpperCase(), label == null ? code : label, deltas,
                    List.copyOf(unparsed)));
        }
        return out;
    }

    /** The template defaults as a plain map (driver key -> value). */
    public static Map<String, Double> defaults(Template t) {
        Map<String, Double> m = new LinkedHashMap<>();
        for (Driver d : t.drivers()) m.put(d.key(), d.defaultValue());
        return m;
    }

    private static String str(Object o) { return o == null ? null : String.valueOf(o); }
}
