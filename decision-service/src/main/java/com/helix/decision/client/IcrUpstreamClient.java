package com.helix.decision.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.util.List;
import java.util.Map;

/**
 * Reads for the country ICR review. Every figure the review quotes comes from a source of
 * record through this client — the FI-ICR structure tag from origination-service, the country
 * limit and each FI's line / utilisation / expiry from limit-service, each FI's rating from
 * risk-service. Nothing here computes a rating, a limit or an exposure.
 *
 * <p><b>Degradation is explicit, never a zero.</b> Reads that produce a FIGURE return a
 * {@link Read} carrying either the value or a named {@code degradationNote}; the caller renders
 * null + the note instead of a fabricated 0. The one read that throws is the POPULATION read
 * ({@link #fiIcrDeals()}): an empty FI list caused by an origination outage would look exactly
 * like "no FIs are tagged to this country", which is the single most dangerous silent answer a
 * country review could give — so it fails the request with a 502 instead.</p>
 */
@Component
public class IcrUpstreamClient {

    private static final Logger log = LoggerFactory.getLogger(IcrUpstreamClient.class);

    private final RestClient origination;
    private final RestClient risk;
    private final RestClient limits;

    public IcrUpstreamClient(@Value("${helix.origination-service.base-url}") String originationUrl,
                             @Value("${helix.risk-service.base-url}") String riskUrl,
                             @Value("${helix.limit-service.base-url}") String limitUrl) {
        this.origination = HelixRestClients.build("decision.origination", originationUrl);
        this.risk = HelixRestClients.build("decision.risk", riskUrl);
        this.limits = HelixRestClients.build("decision.limit", limitUrl);
    }

    /**
     * A read that either carries a value or explains why it does not. {@code absent} separates
     * "the source of record legitimately has nothing here" (no country limit set up, no rating
     * taken yet) from "the source of record could not be reached" ({@code degraded}) — the two
     * must never be conflated in a governed review.
     */
    public record Read<T>(T value, boolean degraded, String note) {

        static <T> Read<T> of(T value) {
            return new Read<>(value, false, null);
        }

        static <T> Read<T> absent(String note) {
            return new Read<>(null, false, note);
        }

        static <T> Read<T> degraded(String note) {
            return new Read<>(null, true, note);
        }

        public boolean present() {
            return value != null;
        }
    }

    // ------------------------------------------------------------------ population (FI_ICR tag)

    /** A deal carrying a specialised structure tag, as exposed by origination-service. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record TaggedDealDto(String applicationReference, String structureType, boolean islamic,
                                String counterpartyRef, String counterpartyName, String jurisdiction,
                                String segment, String sector, String status, String facilityType,
                                double requestedAmount, String currency, int tenorMonths,
                                String groupReference, String copiedFromReference, String notes) {
    }

    /**
     * Every {@code FI_ICR}-tagged deal. THROWS {@code 502} when origination-service is
     * unreachable: a country review must never report "0 FIs tagged" because an upstream
     * was down.
     */
    public List<TaggedDealDto> fiIcrDeals() {
        try {
            TaggedDealDto[] arr = origination.get().uri("/api/applications/by-structure/{t}", "FI_ICR")
                    .retrieve().body(TaggedDealDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable for the FI_ICR deal population — refusing to run a "
                    + "country ICR review that would silently report 0 tagged FIs: " + UpstreamErrors.reason(e));
        }
    }

    // ------------------------------------------------------------------ country limit (figures)

    /** limit-service's country limit view — the country-level assessment, quoted verbatim. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CountryLimitDto(String country, Double overallLimit, String currency, String externalRating,
                                  Double outstanding, String status, Double departmentsAllocated,
                                  Double departmentsGrossOsuc, Double available) {
    }

    public Read<CountryLimitDto> countryLimit(String country) {
        try {
            CountryLimitDto v = limits.get().uri("/api/limits/country/{c}", country)
                    .retrieve().body(CountryLimitDto.class);
            return v == null
                    ? Read.absent("limit-service returned no country limit body for " + country)
                    : Read.of(v);
        } catch (HttpClientErrorException.NotFound nf) {
            return Read.absent("No country limit is set up in limit-service for " + country);
        } catch (Exception e) {
            log.warn("limit-service country view unavailable for {} ({})", country, e.getMessage());
            return Read.degraded("limit-service unavailable for the " + country + " country limit: " + UpstreamErrors.reason(e));
        }
    }

    // ------------------------------------------------------------------ FI line (figures)

    /** A limit-tree node, as exposed by {@code GET /api/limits/by-application}. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record LimitNodeDto(Long id, String reference, String cif, String applicationRef, String facilityRef,
                               Integer level, String code, String currency, Double sanctionedAmount,
                               Double outstanding, String expiryDate, String status) {
    }

    public Read<List<LimitNodeDto>> nodesForApplication(String applicationRef) {
        try {
            LimitNodeDto[] arr = limits.get()
                    .uri(u -> u.path("/api/limits/by-application").queryParam("applicationRef", applicationRef).build())
                    .retrieve().body(LimitNodeDto[].class);
            List<LimitNodeDto> nodes = arr == null ? List.of() : List.of(arr);
            return nodes.isEmpty()
                    ? Read.absent("No limit tree has been built for " + applicationRef + " — no line of record to quote")
                    : Read.of(nodes);
        } catch (HttpClientErrorException.NotFound nf) {
            return Read.absent("No limit tree has been built for " + applicationRef);
        } catch (Exception e) {
            log.warn("limit-service by-application unavailable for {} ({})", applicationRef, e.getMessage());
            return Read.degraded("limit-service unavailable for the line of " + applicationRef + ": " + UpstreamErrors.reason(e));
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record DealHeaderDto(String reference, String counterpartyRef, String status) {
    }

    /**
     * The tagged deal's CURRENT status. Read again at decision time, not trusted from the review's
     * snapshot: a review may be days old and the deal may have been withdrawn or declined since,
     * and renewing a dead deal's line would resurrect a closed exposure.
     */
    public Read<String> dealStatus(String applicationRef) {
        try {
            DealHeaderDto v = origination.get().uri("/api/applications/{ref}", applicationRef)
                    .retrieve().body(DealHeaderDto.class);
            return v == null || v.status() == null
                    ? Read.absent("origination returned no status for " + applicationRef)
                    : Read.of(v.status());
        } catch (HttpClientErrorException.NotFound nf) {
            return Read.absent("Deal " + applicationRef + " no longer exists in origination");
        } catch (Exception e) {
            log.warn("origination deal header unavailable for {} ({})", applicationRef, e.getMessage());
            return Read.degraded("origination-service unavailable for the status of "
                    + applicationRef + ": " + UpstreamErrors.reason(e));
        }
    }

    // ------------------------------------------------------------------ FI rating (figures)

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RatingDto(String finalGrade, String modelGrade, Double pd, boolean overridden,
                            boolean escalated, boolean confirmed) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RiskSummaryDto(String applicationReference, RatingDto rating) {
    }

    /**
     * The FI's rating OF RECORD. An unrated deal is {@code absent} (a real answer: nothing has
     * been rated yet); a risk-service outage is {@code degraded}.
     */
    public Read<RatingDto> rating(String applicationRef) {
        try {
            RiskSummaryDto v = risk.get().uri("/api/risk/{ref}", applicationRef)
                    .retrieve().body(RiskSummaryDto.class);
            if (v == null || v.rating() == null) {
                return Read.absent("No rating of record exists for " + applicationRef);
            }
            return Read.of(v.rating());
        } catch (HttpClientErrorException.NotFound nf) {
            return Read.absent("No rating of record exists for " + applicationRef);
        } catch (Exception e) {
            log.warn("risk-service summary unavailable for {} ({})", applicationRef, e.getMessage());
            return Read.degraded("risk-service unavailable for the rating of " + applicationRef + ": " + UpstreamErrors.reason(e));
        }
    }

    // ------------------------------------------------------------------ renewal apply (write)

    /**
     * Extends a limit node's expiry — what "renewed" means on the line of record. THROWS on
     * failure so the caller records that ONE FI as BLOCKED and carries on with the others
     * (never a silent half-apply). The write is idempotent: extending to the same date twice
     * lands the same expiry.
     */
    public void extendLine(Long nodeId, String expiryDate, String actor) {
        try {
            limits.post().uri("/api/limits/{id}/extend", nodeId)
                    .header("X-Actor", actor == null ? "credit.ops" : actor)
                    .body(Map.of("expiryDate", expiryDate))
                    .retrieve().toBodilessEntity();
        } catch (Exception e) {
            throw ApiException.conflict("limit-service could not extend line node " + nodeId
                    + " to " + expiryDate + ": " + UpstreamErrors.reason(e));
        }
    }
}
