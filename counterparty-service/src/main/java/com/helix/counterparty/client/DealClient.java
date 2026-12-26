package com.helix.counterparty.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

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

    private final RestClient client;

    public DealClient(@Value("${helix.origination-service.base-url}") String baseUrl) {
        this.client = HelixRestClients.build("counterparty.origination", baseUrl);
    }

    /** The subset of origination's LoanApplication this unit reasons about. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record DealView(String reference, String counterpartyRef, String segment, String status,
                           String facilityType, double requestedAmount, String currency) {
    }

    /**
     * @param available false when origination-service could not be read (NOT "the obligor has no
     *                  deals" — that is {@code available=true} with an empty list)
     * @param reason    when not available, the upstream's own reason ({@code UpstreamErrors.reason}); else null
     */
    public record Book(boolean available, List<DealView> deals, String reason) {
        public Book(boolean available, List<DealView> deals) {
            this(available, deals, null);
        }
    }

    /** Theme P (week 4): one participant of a deal's specialised structure (origination's {@code DealParticipant}). */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record Participant(Long id, String applicationReference, String role, String name, String externalRef) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record StructureBody(List<Participant> participants) {
    }

    /**
     * A deal's structure participants. {@code available} false (with the upstream's reason) when origination-service
     * could not be read — never "no participants"; a deal with no structure set (origination's 404) is available with
     * an empty list.
     */
    public record Structure(boolean available, List<Participant> participants, String reason) {
    }

    /** Theme P (week 4): {@code GET /api/applications/{ref}/structure}, read-only. */
    public Structure structure(String applicationRef) {
        try {
            StructureBody b = client.get().uri("/api/applications/{ref}/structure", applicationRef)
                    .retrieve().body(StructureBody.class);
            return new Structure(true, b == null || b.participants() == null ? List.of() : List.copyOf(b.participants()), null);
        } catch (org.springframework.web.client.RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) return new Structure(true, List.of(), null);
            log.warn("origination-service structure of {} unreadable ({})", applicationRef, e.getMessage());
            return new Structure(false, List.of(), com.helix.common.web.UpstreamErrors.reason("origination-service", e));
        } catch (RuntimeException e) {
            log.warn("origination-service structure of {} unreadable ({})", applicationRef, e.getMessage());
            return new Structure(false, List.of(), com.helix.common.web.UpstreamErrors.reason("origination-service", e));
        }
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
            return new Book(false, List.of(), com.helix.common.web.UpstreamErrors.reason("origination-service", e));
        }
    }
}
