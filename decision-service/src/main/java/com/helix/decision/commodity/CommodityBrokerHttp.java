package com.helix.decision.commodity;

import com.helix.common.http.HelixRestClients;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;

/**
 * Theme T2: the ONE outbound call to a commodity broker. It is reached only after {@link CommodityMurabahaService} has
 * established that the broker's governed {@code COMMODITY_BROKER} record is approved and in scope and that its exact
 * host is on the BROKER egress channel. It never follows a redirect (an approved host cannot bounce the call
 * elsewhere), reads at most {@link #MAX_BODY_BYTES} of an answer (a longer one is unusable, never truncated into a
 * reading), and adds no credential: broker authentication is an open question for the owner, and a real broker's key
 * would be the deployment's network secret, injected outside the application.
 */
@Component
public class CommodityBrokerHttp {

    /** The largest broker answer read; one byte more makes the answer unusable. */
    public static final int MAX_BODY_BYTES = 256 * 1024;

    /** The whole exchange, body included. */
    static final Duration EXCHANGE = Duration.ofSeconds(10);

    private final HttpClient http = HelixRestClients.named("decision.commodity-broker")
            .jdk(b -> b.followRedirects(HttpClient.Redirect.NEVER).version(HttpClient.Version.HTTP_1_1))
            .connectDefault(Duration.ofSeconds(3))
            .readPerRequest("10 s per broker exchange, whole exchange incl. body (CommodityBrokerHttp.EXCHANGE)")
            .httpClient();

    /** The broker's answer: its status, its bytes (at most the cap) and whether it was longer than the cap. */
    public record Answer(int status, byte[] body, boolean overCap) {
    }

    public Answer post(String url, byte[] json, String requestId) throws IOException, InterruptedException {
        HttpRequest req = HttpRequest.newBuilder(URI.create(url))
                .timeout(EXCHANGE)
                .header("Content-Type", "application/json")
                .header("Accept", "application/json")
                .header("X-Request-Id", requestId)
                .POST(HttpRequest.BodyPublishers.ofByteArray(json))
                .build();
        return read(HelixRestClients.send(http, req, HttpResponse.BodyHandlers.ofInputStream()));
    }

    public Answer get(String url, String requestId) throws IOException, InterruptedException {
        HttpRequest req = HttpRequest.newBuilder(URI.create(url))
                .timeout(EXCHANGE)
                .header("Accept", "application/json")
                .header("X-Request-Id", requestId)
                .GET()
                .build();
        return read(HelixRestClients.send(http, req, HttpResponse.BodyHandlers.ofInputStream()));
    }

    private static Answer read(HttpResponse<InputStream> r) throws IOException {
        try (InputStream in = r.body()) {
            byte[] b = in == null ? new byte[0] : in.readNBytes(MAX_BODY_BYTES + 1);
            if (b.length > MAX_BODY_BYTES) {
                return new Answer(r.statusCode(), new byte[0], true);
            }
            return new Answer(r.statusCode(), b, false);
        }
    }
}
