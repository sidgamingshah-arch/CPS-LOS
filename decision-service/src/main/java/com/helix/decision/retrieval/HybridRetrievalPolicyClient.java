package com.helix.decision.retrieval;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.http.HelixRestClients;
import com.helix.common.retrieval.HybridRetrievalPolicy;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.util.List;
import java.util.Map;

/**
 * Week U5 (lane d): the FAIL-SOFT read of {@code HYBRID_RETRIEVAL/DEFAULT}, the one global record. It gates nothing a
 * person relies on: BM25 is what is in force, so any answer but {@link Read} means "BM25 only, labelled", and the
 * question is answered as before. An invalid or unreadable record also logs a WARN naming the reason (never the
 * payload). It is read on every hybrid-eligible question, with no cache, and never when the boot embedding provider is
 * {@code none} or the coverage gate is closed.
 */
@Component
public class HybridRetrievalPolicyClient {

    private static final Logger log = LoggerFactory.getLogger(HybridRetrievalPolicyClient.class);

    private final RestClient config;

    public HybridRetrievalPolicyClient(@Value("${helix.config-service.base-url}") String configUrl) {
        this.config = HelixRestClients.build("decision.hybrid-retrieval.config", configUrl);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, String jurisdiction, String status,
                                  int version, Map<String, Object> payload) {
    }

    /** One of the five answers; {@link #label()} is the {@code HYBRID_POLICY_*} code for every answer but Read. */
    public sealed interface Result permits Read, NotStated, NotGlobal, Invalid, Unreadable {
        default String label() {
            return switch (this) {
                case Read r -> null;
                case NotStated n -> "HYBRID_POLICY_NOT_STATED";
                case NotGlobal n -> "HYBRID_POLICY_NOT_GLOBAL";
                case Invalid n -> "HYBRID_POLICY_INVALID";
                case Unreadable n -> "HYBRID_POLICY_UNREADABLE";
            };
        }

        default String reason() {
            return switch (this) {
                case Read r -> null;
                case NotStated n -> n.why();
                case NotGlobal n -> n.why();
                case Invalid n -> n.why();
                case Unreadable n -> n.why();
            };
        }
    }

    public record Read(Long recordId, int version, HybridRetrievalPolicy.Policy policy) implements Result {
    }

    public record NotStated(String why) implements Result {
    }

    public record NotGlobal(String why) implements Result {
    }

    public record Invalid(String why) implements Result {
    }

    public record Unreadable(String why) implements Result {
    }

    public Result read() {
        MasterRecordDto r;
        try {
            r = config.get().uri("/api/masters/{t}/{k}", HybridRetrievalPolicy.TYPE, HybridRetrievalPolicy.RECORD_KEY)
                    .retrieve().body(MasterRecordDto.class);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) return notStated();
            String why = "config-service could not answer the hybrid retrieval policy: "
                    + UpstreamErrors.reason("config-service", e);
            log.warn("HYBRID_POLICY_UNREADABLE: {}", why);
            return new Unreadable(why);
        } catch (Exception e) {
            String why = "config-service is unavailable for the hybrid retrieval policy: "
                    + UpstreamErrors.reason("config-service", e);
            log.warn("HYBRID_POLICY_UNREADABLE: {}", why);
            return new Unreadable(why);
        }
        if (r == null || r.payload() == null || (r.status() != null && !"ACTIVE".equals(r.status()))) return notStated();
        if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) {
            return new NotGlobal("the ACTIVE " + label(r) + " is scoped to " + r.jurisdiction().strip()
                    + ", but hybrid retrieval is one global record; BM25 only");
        }
        List<String> problems = HybridRetrievalPolicy.problems(r.recordKey(), r.payload());
        if (!problems.isEmpty()) {
            String why = "the stored " + label(r) + " is not usable (" + HumanText.list(problems) + "); BM25 only";
            log.warn("HYBRID_POLICY_INVALID: {}", why);
            return new Invalid(why);
        }
        return new Read(r.id(), r.version(), HybridRetrievalPolicy.parse(r.payload()));
    }

    private static String label(MasterRecordDto r) {
        return HybridRetrievalPolicy.TYPE + "/" + HybridRetrievalPolicy.RECORD_KEY + " v" + r.version();
    }

    private static NotStated notStated() {
        return new NotStated("there is no ACTIVE " + HybridRetrievalPolicy.TYPE + "/" + HybridRetrievalPolicy.RECORD_KEY
                + " record; BM25 only");
    }
}
