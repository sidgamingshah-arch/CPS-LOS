package com.helix.counterparty.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.List;

/**
 * READ-ONLY view of a counterparty's deal book, from origination-service
 * ({@code GET /api/applications/by-counterparty/{ref}}).
 *
 * <p>A segment reclassification has to know which deals it would invalidate before it is allowed to
 * happen, and origination-service owns the deals. This client only READS: the flags it leads to are
 * persisted in counterparty-service and published as a read for risk/origination to consult, so no
 * service ever has its rows mutated from outside.</p>
 *
 * <p><b>Fail-CLOSED, deliberately.</b> {@link Book#available()} is false when origination-service
 * cannot be reached. A reclassification APPROVAL is then refused rather than proceeding: we cannot
 * flag deals we cannot see, and an unflagged deal silently carrying a superseded segment is exactly
 * the failure this unit exists to prevent. (Every other cross-service client in the platform
 * degrades to a conservative fallback; here the conservative answer is "refuse".)</p>
 */
@Component
public class DealClient {

    private static final Logger log = LoggerFactory.getLogger(DealClient.class);

    /**
     * Deliberately short, and load-bearing for the fail-closed design above.
     *
     * <p>A plain {@code RestClient.builder()} bypasses Boot's configured builder, so the JDK client
     * underneath has NO read timeout at all — and a black-holed origination-service (SYN dropped
     * rather than refused) is not the same failure as a refused connection. Without these, the
     * refusal this class exists to raise never arrives: {@code propose} / {@code approve} park a
     * request thread indefinitely instead of converging on the {@code BAD_GATEWAY} that tells the
     * approver to retry when the deal book is readable. Same reasoning, same numbers, as
     * risk-service's {@code PortfolioReadClient} and portfolio-service's {@code RarocSourceClient}.
     * </p>
     */
    private static final Duration CONNECT_TIMEOUT = Duration.ofSeconds(2);
    private static final Duration READ_TIMEOUT = Duration.ofSeconds(5);

    private final RestClient client;

    public DealClient(@Value("${helix.origination-service.base-url}") String baseUrl) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(CONNECT_TIMEOUT);
        factory.setReadTimeout(READ_TIMEOUT);
        this.client = RestClient.builder().baseUrl(baseUrl).requestFactory(factory).build();
    }

    /** The subset of origination's LoanApplication this unit reasons about. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record DealView(String reference, String counterpartyRef, String segment, String status,
                           String facilityType, double requestedAmount, String currency) {
    }

    /**
     * @param available false when origination-service could not be read (NOT "the obligor has no
     *                  deals" — that is {@code available=true} with an empty list)
     */
    public record Book(boolean available, List<DealView> deals) {
    }

    public Book forCounterparty(String counterpartyRef) {
        if (counterpartyRef == null || counterpartyRef.isBlank()) {
            return new Book(true, List.of());
        }
        try {
            DealView[] arr = client.get()
                    .uri("/api/applications/by-counterparty/{ref}", counterpartyRef)
                    .retrieve().body(DealView[].class);
            return new Book(true, arr == null ? List.of() : List.of(arr));
        } catch (Exception e) {
            log.warn("origination-service deal book unavailable for {} ({}) — segment reclassification "
                    + "approval will be refused rather than leaving deals unflagged",
                    counterpartyRef, e.getMessage());
            return new Book(false, List.of());
        }
    }
}
