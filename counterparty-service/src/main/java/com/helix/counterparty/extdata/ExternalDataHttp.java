package com.helix.counterparty.extdata;

import com.helix.common.http.HelixRestClients;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;

/**
 * The hub's ONE outbound call to an external data provider (D3). It is reached only after the hub has established
 * that the provider is listed, approved, licensed, under quota and that its exact host is on the DATA egress
 * allow-list. It POSTs the exact bytes the hub hashed, bounded by the provider's own timeout, and never follows a
 * redirect (an approved host cannot bounce the call elsewhere). No credential is added here: a real provider's key is
 * the deployment's network secret, injected outside the application.
 */
@Component
public class ExternalDataHttp {

    private final HttpClient http = HelixRestClients.named("counterparty.external-data-provider")
            .jdk(b -> b.followRedirects(HttpClient.Redirect.NEVER).version(HttpClient.Version.HTTP_1_1))
            .connectDefault(Duration.ofSeconds(3))
            .readPerRequest("the EXTERNAL_DATA_PROVIDER record's timeoutMs, min 500 ms, whole exchange incl. body")
            .httpClient();

    /** The provider's answer: its status and its exact bytes. */
    public record Answer(int status, byte[] body) {
    }

    public Answer post(String url, byte[] body, int timeoutMs, String requestId) throws IOException, InterruptedException {
        HttpRequest req = HttpRequest.newBuilder(URI.create(url))
                .timeout(Duration.ofMillis(Math.max(500, timeoutMs)))
                .header("Content-Type", "application/json")
                .header("Accept", "application/json")
                .header("X-Request-Id", requestId)
                .POST(HttpRequest.BodyPublishers.ofByteArray(body))
                .build();
        HttpResponse<byte[]> r = HelixRestClients.send(http, req, HttpResponse.BodyHandlers.ofByteArray());
        return new Answer(r.statusCode(), r.body() == null ? new byte[0] : r.body());
    }
}
