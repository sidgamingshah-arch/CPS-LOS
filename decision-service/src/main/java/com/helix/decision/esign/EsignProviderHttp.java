package com.helix.decision.esign;

import com.helix.common.http.HelixRestClients;
import org.springframework.stereotype.Component;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.Flow;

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
        return exchange(req, cap);
    }

    public Answer get(String url, long cap) throws IOException, InterruptedException {
        HttpRequest req = HttpRequest.newBuilder(URI.create(url))
                .timeout(EXCHANGE)
                .GET()
                .build();
        return exchange(req, cap);
    }

    /**
     * The body is collected INSIDE the exchange by {@link Bounded}, so {@link HelixRestClients#send}'s deadline covers
     * it: a provider that sends its headers and then stalls the body times out at {@link #EXCHANGE}, never blocks.
     */
    private Answer exchange(HttpRequest req, long cap) throws IOException, InterruptedException {
        int limit = (int) Math.min(Integer.MAX_VALUE - 8, Math.max(0, cap));
        HttpResponse<byte[]> r = HelixRestClients.send(http, req, info -> new Bounded(limit));
        String ct = r.headers().firstValue("Content-Type").orElse(null);
        byte[] b = r.body() == null ? new byte[0] : r.body();
        if (b.length > limit) return new Answer(r.statusCode(), new byte[0], true, ct);
        return new Answer(r.statusCode(), b, false, ct);
    }

    /**
     * Collects at most {@code max + 1} bytes and then cancels the stream, so an oversized answer is never read into
     * memory whole (portfolio's {@code CbsHttp.Bounded}, copied: one owner per module).
     */
    static final class Bounded implements HttpResponse.BodySubscriber<byte[]> {
        private final int max;
        private final ByteArrayOutputStream buf = new ByteArrayOutputStream();
        private final CompletableFuture<byte[]> result = new CompletableFuture<>();
        private Flow.Subscription subscription;

        Bounded(int max) {
            this.max = max;
        }

        @Override
        public CompletionStage<byte[]> getBody() {
            return result;
        }

        @Override
        public void onSubscribe(Flow.Subscription s) {
            this.subscription = s;
            s.request(Long.MAX_VALUE);
        }

        @Override
        public void onNext(List<ByteBuffer> items) {
            if (result.isDone()) return;
            for (ByteBuffer bb : items) {
                int room = max + 1 - buf.size();
                int n = Math.min(room, bb.remaining());
                byte[] chunk = new byte[n];
                bb.get(chunk);
                buf.write(chunk, 0, n);
                if (buf.size() > max) {
                    subscription.cancel();
                    result.complete(buf.toByteArray());
                    return;
                }
            }
        }

        @Override
        public void onError(Throwable t) {
            result.completeExceptionally(t);
        }

        @Override
        public void onComplete() {
            result.complete(buf.toByteArray());
        }
    }
}
