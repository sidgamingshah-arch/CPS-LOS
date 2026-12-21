package com.helix.risk.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.List;

/**
 * Reads the deal's SPECIALISED STRUCTURE (origination-service) — the real, already-captured
 * multi-party data a support modifier is computed from: participant roles
 * (PRIMARY_OBLIGOR / CO_OBLIGOR / GUARANTOR / GROUP_MEMBER / …), each participant's liability type
 * (JOINT / SEVERAL / JOINT_AND_SEVERAL), share and obligation amount, plus the structure type and
 * group reference. Nothing is invented and origination-service is not modified — this is a
 * read-only projection of {@code GET /api/applications/{ref}/structure}.
 *
 * <p>Fail-fast, NOT fail-soft: an empty participant list from an unreachable origination-service is
 * indistinguishable from "this deal has no guarantor", and the difference decides whether a grade
 * moves. A transport failure therefore raises {@code 502 BAD_GATEWAY}; only a genuine
 * {@code 404 "no structure for this deal"} maps to an ABSENT structure, which the engine reports as
 * "no eligible support" rather than treating as an outage.</p>
 */
@Component
public class RatingModifierUpstreamClient {

    private static final Logger log = LoggerFactory.getLogger(RatingModifierUpstreamClient.class);

    private final RestClient origination;

    public RatingModifierUpstreamClient(@Value("${helix.origination-service.base-url}") String baseUrl) {
        this.origination = HelixRestClients.build("risk.origination", baseUrl);
    }

    /** One party to the deal, as captured by origination-service. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record Participant(String role, String name, String externalRef, double sharePct,
                              double obligationAmount, double committedAmount, String liabilityType) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record Structure(String structureType, String groupReference, boolean islamic,
                            String copiedFromReference) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private record StructureView(Structure structure, List<Participant> participants) {
    }

    /** The resolved structure view; {@code present=false} when the deal has no structure captured. */
    public record DealStructure(boolean present, String structureType, String groupReference,
                                List<Participant> participants) {

        public List<Participant> withRole(java.util.Collection<String> roles) {
            return participants.stream()
                    .filter(p -> p.role() != null && roles.stream().anyMatch(r -> r.equalsIgnoreCase(p.role())))
                    .toList();
        }
    }

    /** The absent structure — a deal on which no specialised structure was ever set. */
    private static final DealStructure ABSENT = new DealStructure(false, null, null, List.of());

    public DealStructure structure(String applicationReference) {
        try {
            StructureView v = origination.get()
                    .uri("/api/applications/{ref}/structure", applicationReference)
                    .retrieve()
                    .body(StructureView.class);
            if (v == null) {
                // A 200 with no body is not a truthful "no structure" — treat it as an upstream fault.
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "origination-service returned an empty structure body for " + applicationReference);
            }
            return new DealStructure(true,
                    v.structure() == null ? null : v.structure().structureType(),
                    v.structure() == null ? null : v.structure().groupReference(),
                    v.participants() == null ? List.of() : v.participants());
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return ABSENT;   // genuinely no structure captured for this deal
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            log.warn("origination-service structure read failed for {} ({})", applicationReference, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable for the deal structure (" + UpstreamErrors.reason("origination-service", e)
                            + ") — a support modifier must not be computed on a guessed participant list");
        }
    }
}
