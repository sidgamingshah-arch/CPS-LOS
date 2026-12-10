package com.helix.risk.client;

import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.risk.model.AutoscoringAnswers.QuestionMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Reads the governed {@code AUTOSCORING_MAP} master (config-service) for a scoring-model definition:
 * which standalone questions the Auto-scoring module answers, as which module parameter, and how its
 * option codes map onto the question's own labels. Maker-checker-authored; validated by config's
 * {@code AutoscoringMapValidator}.
 *
 * <p>Three outcomes, kept apart because they mean different things to the caller: no map at all
 * ({@link Lookup#absent}, the legacy path), a map ({@link Lookup#present}), or config could not say
 * ({@link Lookup#unavailable} — the questions then fall back to the built-in heuristic, labelled with
 * that reason, rather than being treated as unmapped).</p>
 */
@Component
public class AutoscoringMapClient {

    private static final Logger log = LoggerFactory.getLogger(AutoscoringMapClient.class);
    public static final String MASTER_TYPE = "AUTOSCORING_MAP";

    private final RestClient config;

    public AutoscoringMapClient(@Value("${helix.config-service.base-url}") String baseUrl) {
        SimpleClientHttpRequestFactory f = new SimpleClientHttpRequestFactory();
        f.setConnectTimeout(Duration.ofSeconds(2));
        f.setReadTimeout(Duration.ofSeconds(5));
        this.config = RestClient.builder().baseUrl(baseUrl).requestFactory(f).build();
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record MasterRecordDto(Long id, String recordKey, String jurisdiction, Map<String, Object> payload,
                           String status, int version) { }

    /** A parsed map. {@code questions}: CPS question key -> module parameter + option map. */
    public record AutoscoringMap(String recordKey, int version, String jurisdiction, String moduleModel,
                                 boolean enabled, Map<String, String> docTypeMap,
                                 Map<String, QuestionMap> questions) { }

    public record Lookup(boolean present, boolean unavailable, String message, AutoscoringMap map) {
        static Lookup absent() { return new Lookup(false, false, null, null); }
        static Lookup unavailable(String message) { return new Lookup(false, true, message, null); }
        static Lookup of(AutoscoringMap map) { return new Lookup(true, false, null, map); }
    }

    /** The ACTIVE map for {@code modelKey}: the jurisdiction's override, else the default. */
    public Lookup resolve(String modelKey, String jurisdiction) {
        if (modelKey == null || modelKey.isBlank()) return Lookup.absent();
        try {
            MasterRecordDto r = config.get().uri(uri -> {
                        var b = uri.path("/api/masters/{type}/{key}");
                        if (jurisdiction != null && !jurisdiction.isBlank()) b.queryParam("jurisdiction", jurisdiction);
                        return b.build(MASTER_TYPE, modelKey);
                    })
                    .retrieve().body(MasterRecordDto.class);
            if (r == null || r.payload() == null) return Lookup.absent();
            if (r.status() != null && !"ACTIVE".equalsIgnoreCase(r.status())) return Lookup.absent();
            return Lookup.of(parse(r));
        } catch (HttpClientErrorException.NotFound nf) {
            return Lookup.absent();
        } catch (Exception e) {
            log.warn("config-service AUTOSCORING_MAP/{} unavailable ({}); mapped questions fall back to the "
                    + "built-in heuristic", modelKey, e.getMessage());
            return Lookup.unavailable("config-service did not answer for AUTOSCORING_MAP/" + modelKey
                    + ": " + UpstreamErrors.reason(e));
        }
    }

    private static AutoscoringMap parse(MasterRecordDto r) {
        Map<String, Object> p = r.payload();
        Map<String, String> docTypes = new LinkedHashMap<>();
        if (p.get("docTypeMap") instanceof Map<?, ?> m) {
            m.forEach((k, v) -> { if (k != null && v != null) docTypes.put(String.valueOf(k), String.valueOf(v)); });
        }
        Map<String, QuestionMap> questions = new LinkedHashMap<>();
        if (p.get("questions") instanceof Map<?, ?> qs) {
            qs.forEach((k, v) -> {
                if (!(v instanceof Map<?, ?> q) || q.get("parameter") == null) return;
                Map<String, String> options = new LinkedHashMap<>();
                if (q.get("options") instanceof Map<?, ?> o) {
                    o.forEach((c, l) -> { if (c != null && l != null) options.put(String.valueOf(c), String.valueOf(l)); });
                }
                questions.put(String.valueOf(k), new QuestionMap(String.valueOf(q.get("parameter")), options));
            });
        }
        Object model = p.get("autoscoringModel");
        boolean enabled = !Boolean.FALSE.equals(p.get("enabled"));
        return new AutoscoringMap(r.recordKey(), r.version(), r.jurisdiction(),
                model == null ? null : String.valueOf(model), enabled, docTypes, questions);
    }
}
