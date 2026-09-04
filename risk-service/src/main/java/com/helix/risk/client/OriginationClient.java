package com.helix.risk.client;

import com.helix.common.web.ApiException;
import com.helix.risk.dto.CreditInputsDto;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

/** Fetches the credit-inputs snapshot (terms + confirmed spread) from origination-service. */
@Component
public class OriginationClient {

    private final RestClient client;

    public OriginationClient(@Value("${helix.origination-service.base-url}") String baseUrl) {
        this.client = RestClient.builder().baseUrl(baseUrl).build();
    }

    public CreditInputsDto creditInputs(String applicationReference) {
        try {
            CreditInputsDto inputs = client.get()
                    .uri("/api/applications/{ref}/credit-inputs", applicationReference)
                    .retrieve()
                    .body(CreditInputsDto.class);
            if (inputs == null) {
                throw ApiException.notFound("No credit inputs for " + applicationReference);
            }
            return inputs;
        } catch (ApiException e) {
            throw e;
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            // A 404 from origination means THE DEAL DOES NOT EXIST — it is not an outage, and
            // reporting it as BAD_GATEWAY told the caller the opposite: that the reference was fine
            // and the upstream was down. A typo and a service failure then look identical, and the
            // caller retries a request that can never succeed. Distinguishing them is the same rule
            // `PortfolioReadClient` already follows (404 -> NOT_APPLICABLE, anything else ->
            // UNAVAILABLE).
            throw ApiException.notFound("No application " + applicationReference
                    + " in origination-service");
        } catch (Exception e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "origination-service unavailable: " + e.getMessage());
        }
    }
}
