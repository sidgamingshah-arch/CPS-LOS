package com.helix.decision.esign;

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
 * U4 lane b: the ONE outbound call to an e-sign / e-stamp provider. It is reached only after {@link EsignService} has
 * established that the provider's {@code ESIGN_PROVIDER} record is approved and its exact host is on the ESIGN egress
 * channel. It never follows a redirect, reads at most the caller's cap of an answer (one byte more makes it unusable,
 * never truncated into a reading) and adds no credential (open question B8). Paths are built by the caller from the
 * APPROVED base URL and a reference the contract accepts, never from a URL in an answer.
 */
@Component
public class EsignProviderHttp {

    /** The whole exchange, body included. */
    static final Duration EXCHANGE = Duration.ofSeconds(10);

    private final HttpClient http = HelixRestClients.named("decision.esign-provider")
            .jdk(b -> b.followRedirects(HttpClient.Redirect.NEVER).version(HttpClient.Version.HTTP_1_1))
            .connectDefault(Duration.ofSeconds(3))
            .readPerRequest("10 s per e-sign provider exchange, whole exchange incl. body (EsignProviderHttp.EXCHANGE)")
            .httpClient();

    /** The provider's answer: status, bytes (at most the cap), whether it was longer, and its content type. */
    public record Answer(int status, byte[] body, boolean overCap, String contentType) {
    }

    public Answer post(String url, byte[] json, String idempotencyKey, long cap) throws IOException, InterruptedException {
        HttpRequest req = HttpRequest.newBuilder(URI.create(url))
                .timeout(EXCHANGE)
                .header("Content-Type", "application/json")
                .header("Idempotency-Key", idempotencyKey)
                .POST(HttpRequest.BodyPublishers.ofByteArray(json))
                .build();
        return read(HelixRestClients.send(http, req, HttpResponse.BodyHandlers.ofInputStream()), cap);
    }

    public Answer get(String url, long cap) throws IOException, InterruptedException {
        HttpRequest req = HttpRequest.newBuilder(URI.create(url))
                .timeout(EXCHANGE)
                .GET()
                .build();
        return read(HelixRestClients.send(http, req, HttpResponse.BodyHandlers.ofInputStream()), cap);
    }

    private static Answer read(HttpResponse<InputStream> r, long cap) throws IOException {
        int limit = (int) Math.min(Integer.MAX_VALUE - 8, Math.max(0, cap));
        String ct = r.headers().firstValue("Content-Type").orElse(null);
        try (InputStream in = r.body()) {
            byte[] b = in == null ? new byte[0] : in.readNBytes(limit + 1);
            if (b.length > limit) return new Answer(r.statusCode(), new byte[0], true, ct);
            return new Answer(r.statusCode(), b, false, ct);
        }
    }
}
