package com.helix.origination.service;

import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.http.HttpStatus;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.util.Map;

/**
 * The counterparty's RM of record, read LIVE and STRICTLY from counterparty-service ({@code GET
 * /api/counterparties/{id}}, its {@code rmId}): the one read behind the segregation checks that keep the deal's owner
 * off an act (the eligibility override, U4 lane c's agency assignment). A 404 is a 404; an outage, or an answer with no
 * body, is 502, so the check can never be skipped. Null when the counterparty names no RM (blank).
 */
public final class RmOfRecordRead {

    private RmOfRecordRead() {
    }

    /** @param refused what is refused when the RM of record cannot be read, e.g. "the override is refused" */
    public static String read(RestClient counterpartyService, Long counterpartyId, String refused) {
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> cp = counterpartyService.get().uri("/api/counterparties/{id}", counterpartyId)
                    .retrieve().body(Map.class);
            if (cp == null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, "counterparty-service answered counterparty #"
                        + counterpartyId + " with no body — the RM of record cannot be established, so " + refused);
            }
            Object rm = cp.get("rmId");
            return rm == null || String.valueOf(rm).isBlank() ? null : String.valueOf(rm).strip();
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) {
                throw ApiException.notFound("counterparty-service holds no counterparty #" + counterpartyId
                        + ", so the RM of record cannot be established — " + refused);
            }
            throw new ApiException(HttpStatus.BAD_GATEWAY, named(UpstreamErrors.reason("counterparty-service", e))
                    + " — the RM of record cannot be established, so " + refused);
        } catch (ApiException e) {
            throw e;
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, named(UpstreamErrors.reason("counterparty-service", e))
                    + " — the RM of record cannot be established, so " + refused);
        }
    }

    /** The reason, naming counterparty-service when it does not already (an outage reads "not reachable (...)"). */
    private static String named(String reason) {
        return reason != null && reason.contains("counterparty-service") ? reason : "counterparty-service " + reason;
    }
}
