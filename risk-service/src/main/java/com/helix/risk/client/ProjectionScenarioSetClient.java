package com.helix.risk.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import com.helix.risk.client.ProjectionTemplateClient.Scenario;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.List;
import java.util.Map;

/**
 * Reads the governed {@code PROJECTION_SCENARIO_SET} master — the SECOND of the two config sources
 * a deal's three-scenario proforma may resolve from, keyed by the resolved template's own
 * {@code templateKey}, jurisdiction-aware (regime override → platform default).
 *
 * <h2>Absent and unreachable are different answers</h2>
 * <p>This client deliberately does NOT follow the house "log a warning and return a conservative
 * fallback" shape, because for scenarios there is no conservative fallback: a defaulted downside is
 * a fabricated one, and a fabricated downside next to an authoritative base case is a second figure
 * competing with the figure of record. So:</p>
 * <ul>
 *   <li><b>404</b> → {@link Lookup#absent()} — the record genuinely does not exist. The caller
 *       falls through to its refusal (409), naming both sources it tried.</li>
 *   <li><b>anything else</b> (transport failure, 5xx, other 4xx) → {@link ApiException} with
 *       {@code BAD_GATEWAY}. An outage must not read as "no scenarios are configured", which would
 *       make a momentarily-unreachable config-service look like a bank that never authored any.</li>
 * </ul>
 */
@Component
public class ProjectionScenarioSetClient {

    private static final Logger log = LoggerFactory.getLogger(ProjectionScenarioSetClient.class);

    /** The master type this client reads. */
    public static final String TYPE = "PROJECTION_SCENARIO_SET";

    private final RestClient config;

    public ProjectionScenarioSetClient(@Value("${helix.config-service.base-url}") String baseUrl) {
        this.config = HelixRestClients.build("risk.config", baseUrl);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private record MasterRecordDto(String recordKey, String jurisdiction, int version,
                                   Map<String, Object> payload) {
    }

    /**
     * The outcome of one lookup. {@code found == false} means the record is ABSENT, which is a
     * fact the caller acts on; an outage never reaches here (it throws).
     */
    public record Lookup(boolean found, int version, List<Scenario> scenarios) {

        public static Lookup absent() {
            return new Lookup(false, 0, List.of());
        }
    }

    /**
     * Resolves the scenario set for {@code templateKey}. An ACTIVE record whose payload carries no
     * parseable {@code scenarios} row is reported as {@code found} with an EMPTY list — the record
     * exists and says nothing, which the caller refuses by naming it, rather than silently
     * pretending the record was never there.
     */
    public Lookup forTemplate(String templateKey, String jurisdiction) {
        try {
            MasterRecordDto dto = config.get()
                    .uri(uri -> uri.path("/api/masters/{t}/{k}")
                            .queryParam("jurisdiction", jurisdiction == null ? "" : jurisdiction)
                            .build(TYPE, templateKey))
                    .retrieve()
                    .body(MasterRecordDto.class);
            if (dto == null || dto.payload() == null) {
                return Lookup.absent();
            }
            return new Lookup(true, dto.version(),
                    ProjectionTemplateClient.parseScenarios(dto.payload().get("scenarios")));
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return Lookup.absent();
        } catch (Exception e) {
            log.warn("{} lookup for templateKey={} jurisdiction={} failed ({})", TYPE, templateKey,
                    jurisdiction, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "config-service could not be read for " + TYPE + "/" + templateKey
                            + " — scenarios are refused rather than defaulted: " + UpstreamErrors.reason(e));
        }
    }
}
