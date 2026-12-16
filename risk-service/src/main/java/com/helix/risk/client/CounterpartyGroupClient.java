package com.helix.risk.client;

import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.List;
import java.util.Map;

/**
 * Reads GROUP MEMBERSHIP from counterparty-service for the consolidated proforma.
 *
 * <h2>Why risk-service stores no parent field of its own</h2>
 * <p>Group membership already has exactly one home — {@code Counterparty.groupId} /
 * {@code CounterpartyGroup} — and two existing consumers read it through these same endpoints
 * ({@code decision-service}'s group decisioning and {@code portfolio-service}'s group roll-up). A
 * third notion of "the parent" stored here would drift from those two the first time a human
 * re-tagged an obligor, and the consolidated grid would then disagree with the group credit
 * proposal about who is even in the group. So this client reads; it never caches and never
 * mirrors.</p>
 *
 * <h2>Untagged is a fact; unreadable is not</h2>
 * <p>An obligor tagged to no group is {@code SOLO} — a true statement about the borrower. An
 * obligor whose group CANNOT BE READ is not solo, and reporting it as solo would silently drop
 * every sibling from a consolidation a human asked for. So a 404 (the counterparty or group is
 * genuinely gone) returns {@code null}, and every other failure THROWS {@code BAD_GATEWAY}.</p>
 *
 * <h2>Deployment note</h2>
 * <p>risk-service sits UPSTREAM of counterparty-service in the lifecycle and had no
 * {@code helix.counterparty-service.base-url} before this; relaxed binding would not map a bare
 * {@code COUNTERPARTY_SERVICE_URL} onto that key, so the resolution order is spelled out in the
 * placeholder itself (property → env var → localhost). The read happens per-request, never at
 * startup, so no {@code depends_on} edge is required.</p>
 */
@Component
public class CounterpartyGroupClient {

    private static final Logger log = LoggerFactory.getLogger(CounterpartyGroupClient.class);

    /**
     * Short, for the same reason {@code PortfolioReadClient}'s are: the consolidation runs inside a
     * {@code @Transactional} method holding the ONLY connection of a {@code maximum-pool-size: 1}
     * SQLite pool, so a black-holed upstream must fail fast into a 502 rather than parking that
     * connection and queueing every other risk-service request behind it.
     */
    private static final Duration CONNECT_TIMEOUT = Duration.ofSeconds(2);
    private static final Duration READ_TIMEOUT = Duration.ofSeconds(5);

    private final RestClient client;

    public CounterpartyGroupClient(
            @Value("${helix.counterparty-service.base-url:${COUNTERPARTY_SERVICE_URL:http://localhost:8082}}")
            String baseUrl) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(CONNECT_TIMEOUT);
        factory.setReadTimeout(READ_TIMEOUT);
        this.client = RestClient.builder().baseUrl(baseUrl).requestFactory(factory).build();
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CounterpartyDto(Long id, String reference, String legalName, String recordType,
                                 String segment, String sector, String jurisdiction, Long groupId) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record GroupDto(Long id, String reference, String name, String groupRmId, String country,
                           boolean multiCountry) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MemberDto(String reference, String name, String recordType, String segment, String rm) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record GroupExposureDto(GroupDto group, int memberCount, int obligorCount,
                                   List<MemberDto> members, Map<String, Object> riskFlags) {
    }

    /** The obligor record, or {@code null} when that id no longer exists. Throws on an outage. */
    public CounterpartyDto counterpartyOrNull(Long id) {
        if (id == null) return null;
        try {
            return client.get().uri("/api/counterparties/{id}", id).retrieve().body(CounterpartyDto.class);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return null;
        } catch (Exception e) {
            log.warn("counterparty-service lookup failed for id={} ({})", id, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "counterparty-service unavailable for counterparty " + id + ": " + UpstreamErrors.reason(e));
        }
    }

    /**
     * The group's membership, or {@code null} when the group id no longer exists. Throws on an
     * outage — see the class note: a consolidation must never silently become a solo.
     */
    public GroupExposureDto groupExposureOrNull(Long groupId) {
        if (groupId == null) return null;
        try {
            return client.get().uri("/api/initiation/groups/{id}/exposure", groupId)
                    .retrieve().body(GroupExposureDto.class);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return null;
        } catch (Exception e) {
            log.warn("counterparty-service group exposure failed for groupId={} ({})", groupId, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "counterparty-service unavailable for group " + groupId + ": " + UpstreamErrors.reason(e));
        }
    }
}
