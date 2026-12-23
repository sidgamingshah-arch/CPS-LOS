package com.helix.decision.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.facility.ServicingPolicy;
import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;

/**
 * Theme Q: decision-service's STRICT reads and the one SERVICE write the servicing lane needs — the governed
 * {@code SERVICING_POLICY} record (config-service), the facility's limit node (limit-service) and the facility-closure
 * limit door. Every read fails closed: an outage is 502, never a default; a missing record is the 409 the act names.
 */
@Component
public class ServicingClient {

    private static final Logger log = LoggerFactory.getLogger(ServicingClient.class);

    /** The principal decision-service calls the SERVICE-only limit door as. */
    public static final String SERVICE_PRINCIPAL = "system.decision-service";

    private final RestClient config;
    private final RestClient limits;
    /**
     * The facility-closure door only: limit-service may hold the request up to its KeyedLock wait
     * ({@code helix.db.keyed-lock-timeout-ms}, 30 s) for the ledger partition, so the default 30 s read would give up
     * while it may still cancel (integration review a-r2-3).
     */
    private final RestClient limitDoor;
    private final RestClient origination;

    public ServicingClient(@Value("${helix.config-service.base-url}") String configUrl,
                           @Value("${helix.limit-service.base-url}") String limitUrl,
                           @Value("${helix.origination-service.base-url}") String originationUrl) {
        this.config = HelixRestClients.build("decision.servicing-config", configUrl);
        this.limits = HelixRestClients.build("decision.servicing-limit", limitUrl);
        this.limitDoor = HelixRestClients.named("decision.servicing-limit-door")
                .readDefault(java.time.Duration.ofSeconds(45))
                .why("limit-service's facility-closure door may wait up to its KeyedLock timeout (30 s) for the ledger"
                        + " partition before it cancels; a shorter read would leave a cancellation in flight unseen")
                .build(limitUrl);
        this.origination = HelixRestClients.build("decision.servicing-origination", originationUrl);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RestructureLinkDto(Long id, String applicationReference, String facilityRef,
                                     String closesApplicationReference, String closesFacilityRef, String status) {
    }

    /**
     * Theme Q A5: the ACTIVE restructure link taking out (applicationRef, facilityRef), read STRICTLY from origination:
     * none (404) is {@code null}; an outage or any other refusal is 502, never "no link".
     */
    public RestructureLinkDto restructureLinkClosing(String applicationRef, String facilityRef) {
        try {
            return origination.get().uri(u -> u.path("/api/restructure-links/closing")
                            .queryParam("applicationReference", applicationRef)
                            .queryParam("facilityRef", facilityRef).build())
                    .retrieve().body(RestructureLinkDto.class);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) return null;
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service could not answer the restructure link"
                    + " of " + facilityRef + ": " + UpstreamErrors.reason("origination-service", e));
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service unavailable for the restructure link of "
                    + facilityRef + ": " + UpstreamErrors.reason("origination-service", e));
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, String status, int version,
                                  Map<String, Object> payload) {
    }

    /** The policy of record: the record's id + version (pinned on every output) and its typed, validated payload. */
    public record PolicyOfRecord(Long recordId, int version, ServicingPolicy.Policy policy) {
        public String label() {
            return ServicingPolicy.TYPE + "/" + ServicingPolicy.RECORD_KEY + " v" + version;
        }
    }

    /**
     * The ACTIVE {@code SERVICING_POLICY/DEFAULT}, read strictly and re-validated: config-service unreachable is 502,
     * no ACTIVE record 409 {@code SERVICING_POLICY_NOT_STATED}, a stored record the schema refuses 409
     * {@code SERVICING_POLICY_INVALID} (never used).
     */
    public PolicyOfRecord policy() {
        MasterRecordDto r;
        try {
            r = config.get().uri("/api/masters/{t}/{k}", ServicingPolicy.TYPE, ServicingPolicy.RECORD_KEY)
                    .retrieve().body(MasterRecordDto.class);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) throw notStated();
            throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service could not answer the servicing policy: "
                    + UpstreamErrors.reason("config-service", e));
        } catch (Exception e) {
            log.warn("SERVICING_POLICY read failed ({})", e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service unavailable for the servicing policy: "
                    + UpstreamErrors.reason("config-service", e));
        }
        if (r == null || r.payload() == null || (r.status() != null && !"ACTIVE".equals(r.status()))) throw notStated();
        List<String> problems = ServicingPolicy.problems(r.recordKey(), r.payload());
        if (!problems.isEmpty()) {
            throw ApiException.conflict("SERVICING_POLICY_INVALID: the stored " + ServicingPolicy.TYPE + "/"
                    + ServicingPolicy.RECORD_KEY + " v" + r.version() + " is not usable (" + HumanText.list(problems)
                    + "), so nothing was computed; correct it through maker-checker");
        }
        return new PolicyOfRecord(r.id(), r.version(), ServicingPolicy.parse(r.payload()));
    }

    private static ApiException notStated() {
        return ApiException.conflict("SERVICING_POLICY_NOT_STATED: there is no ACTIVE " + ServicingPolicy.TYPE + "/"
                + ServicingPolicy.RECORD_KEY + ", so the servicing caps are not stated and nothing was computed");
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record LimitNodeDto(Long id, String reference, String cif, String applicationRef, String facilityRef,
                               String status, String currency, BigDecimal sanctionedAmount, BigDecimal outstanding,
                               BigDecimal reserved, String interchangeableGroup, String closureRef) {
    }

    /**
     * The facility's limit node, read STRICTLY (never the fail-soft {@code LimitClient.nodeForFacility}): 404 is 409
     * {@code LIMIT_NODE_NOT_FOUND}, an outage 502.
     */
    public LimitNodeDto limitNode(String applicationRef, String facilityRef) {
        try {
            return limits.get().uri(u -> u.path("/api/limits/by-facility")
                            .queryParam("applicationRef", applicationRef)
                            .queryParam("facilityRef", facilityRef).build())
                    .retrieve().body(LimitNodeDto.class);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) {
                throw ApiException.conflict("LIMIT_NODE_NOT_FOUND: limit-service holds no limit node for facility "
                        + facilityRef + " on " + applicationRef + ", so its utilisation is not stated");
            }
            throw new ApiException(HttpStatus.BAD_GATEWAY, "limit-service could not answer the limit node of "
                    + facilityRef + ": " + UpstreamErrors.reason("limit-service", e));
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "limit-service unavailable for the limit node of "
                    + facilityRef + ": " + UpstreamErrors.reason("limit-service", e));
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CancellationDto(Long id, String ref, String applicationRef, String facilityRef, String status,
                                  String source, String sourceRef, boolean alreadyClosed) {
    }

    /**
     * The deal's limit cancellations ({@code GET /api/limits/cancellations?applicationRef=}), read STRICTLY: an outage
     * is 502, never an empty list.
     */
    public List<CancellationDto> cancellations(String applicationRef) {
        try {
            CancellationDto[] r = limits.get().uri(u -> u.path("/api/limits/cancellations")
                    .queryParam("applicationRef", applicationRef).build()).retrieve().body(CancellationDto[].class);
            return r == null ? List.of() : List.of(r);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "limit-service could not answer the limit cancellations of "
                    + applicationRef + ": " + UpstreamErrors.reason("limit-service", e));
        }
    }

    /**
     * The SERVICE-only facility-closure door ({@code POST /api/limits/cancellations/facility-closure}) as
     * {@link #SERVICE_PRINCIPAL}, naming both persons. Idempotent on {@code closureRef}. A refusal keeps
     * limit-service's own words (409 / 403 as answered); an outage is 502 — and a 502 is IN DOUBT: limit-service may
     * have cancelled, or may still cancel, the limit (the caller marks the closure so).
     */
    public CancellationDto closeFacilityLimit(String applicationRef, String facilityRef, String closureRef,
                                              String requestedBy, String approvedBy, String reason) {
        Map<String, Object> body = new java.util.LinkedHashMap<>();
        body.put("applicationRef", applicationRef);
        body.put("facilityRef", facilityRef);
        body.put("closureRef", closureRef);
        body.put("requestedBy", requestedBy);
        body.put("approvedBy", approvedBy);
        body.put("reason", reason);
        try {
            return limitDoor.post().uri("/api/limits/cancellations/facility-closure")
                    .header("X-Actor", SERVICE_PRINCIPAL).body(body).retrieve().body(CancellationDto.class);
        } catch (RestClientResponseException e) {
            int s = e.getStatusCode().value();
            HttpStatus status = s == 409 || s == 403 || s == 404 || s == 400 ? HttpStatus.valueOf(s) : HttpStatus.BAD_GATEWAY;
            throw new ApiException(status, "limit-service refused the facility closure of " + facilityRef + ": "
                    + UpstreamErrors.reason("limit-service", e));
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "limit-service unavailable for the facility closure of "
                    + facilityRef + ": " + UpstreamErrors.reason("limit-service", e));
        }
    }
}
