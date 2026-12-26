package com.helix.decision.filing;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.List;
import java.util.Map;

/**
 * U4 lane a: the charge filing's own reads of the deal, its collaterals, the chargor and the two governed masters —
 * every one STRICT (an outage is 502 naming the service, never a fallback), through one named client with its own
 * records, because decision's shared DTOs drop fields the filing quotes (a collateral's location, registry asset id and
 * charge ranking; a counterparty's legal form and registration number) and the master reads keep no version.
 * Nothing here writes.
 */
@Component
public class ChargeFilingReads {

    /** Thrown when a read could not be made; the reason names the service and what was asked for. */
    public static class Unavailable extends RuntimeException {
        private final String reason;

        public Unavailable(String reason) {
            super(reason);
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record ApplicationDto(String reference, String status, String jurisdiction, String counterpartyRef) {
    }

    /** One collateral exactly as origination states it: a field origination does not state stays null. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CollateralDto(Long id, Long applicationId, String collateralType, String description,
                                String location, String registryAssetId, Integer chargeRanking, String currency,
                                String perfectionStatus) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record ChargorDto(String reference, String legalName, String legalForm, String registrationNo, String cin) {
        /** The chargor's registration identifier as the counterparty master states it: the registration number, else
         *  the corporate identification number; null when neither is stated. */
        public String registrationIdentifier() {
            if (registrationNo != null && !registrationNo.isBlank()) return registrationNo.strip();
            if (cin != null && !cin.isBlank()) return cin.strip();
            return null;
        }
    }

    /** One master record with its version (the pin) and its jurisdiction column. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRow(Long id, String recordKey, String jurisdiction, Integer version, String status,
                            Map<String, Object> payload) {
    }

    private final RestClient origination;
    private final RestClient counterparty;
    private final RestClient config;

    public ChargeFilingReads(@Value("${helix.origination-service.base-url}") String originationUrl,
                             @Value("${helix.counterparty-service.base-url}") String counterpartyUrl,
                             @Value("${helix.config-service.base-url}") String configUrl) {
        HelixRestClients.Spec spec = HelixRestClients.named("decision.charge-filing-reads")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(15));
        this.origination = spec.build(originationUrl);
        this.counterparty = spec.build(counterpartyUrl);
        this.config = spec.build(configUrl);
    }

    /** The application; 404 when origination holds none. */
    public ApplicationDto application(String reference) {
        ApplicationDto a;
        try {
            a = origination.get().uri("/api/applications/{ref}", reference).retrieve().body(ApplicationDto.class);
        } catch (HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No application " + reference);
        } catch (Exception e) {
            throw new Unavailable("origination-service could not be read for application " + reference + " ("
                    + UpstreamErrors.reason(e) + ")");
        }
        if (a == null || a.status() == null) {
            throw new Unavailable("origination-service answered application " + reference + " with no status");
        }
        return a;
    }

    public List<CollateralDto> collaterals(String reference) {
        CollateralDto[] arr;
        try {
            arr = origination.get().uri("/api/applications/{ref}/collaterals", reference).retrieve()
                    .body(CollateralDto[].class);
        } catch (HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No application " + reference);
        } catch (Exception e) {
            throw new Unavailable("origination-service could not be read for the collaterals of " + reference + " ("
                    + UpstreamErrors.reason(e) + ")");
        }
        return arr == null ? List.of() : List.of(arr);
    }

    public ChargorDto chargor(String counterpartyRef) {
        ChargorDto c;
        try {
            c = counterparty.get().uri("/api/counterparties/by-reference/{r}", counterpartyRef).retrieve()
                    .body(ChargorDto.class);
        } catch (HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No counterparty " + counterpartyRef);
        } catch (Exception e) {
            throw new Unavailable("counterparty-service could not be read for counterparty " + counterpartyRef + " ("
                    + UpstreamErrors.reason(e) + ")");
        }
        if (c == null) throw new Unavailable("counterparty-service answered counterparty " + counterpartyRef
                + " with nothing");
        return c;
    }

    /** Every ACTIVE record of one master type, with its version and jurisdiction column. */
    public List<MasterRow> masters(String type) {
        MasterRow[] arr;
        try {
            arr = config.get().uri("/api/masters/{t}", type).retrieve().body(MasterRow[].class);
        } catch (Exception e) {
            throw new Unavailable("config-service could not be read for the " + type + " records ("
                    + UpstreamErrors.reason(e) + ")");
        }
        return arr == null ? List.of() : List.of(arr);
    }

    /** The {@link Unavailable} as the 502 a person's request is answered with. */
    public static ApiException badGateway(Unavailable u, String what) {
        return new ApiException(HttpStatus.BAD_GATEWAY, what + ": " + u.reason() + "; nothing was written");
    }
}
