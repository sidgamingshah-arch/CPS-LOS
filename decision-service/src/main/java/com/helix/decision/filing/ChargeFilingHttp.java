package com.helix.decision.filing;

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
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.Flow;

/**
 * U4 lane a: the charge filing outbox's ONE outbound call to a charge registry (or the bank's filing relay). Reached only
 * after the outbox has established that the filing's {@code FILING_ENDPOINT} record is approved, valid and enabled and
 * that its exact host is on the FILING egress channel. It POSTs the exact bytes the filing is pinned to, bounded by the
 * record's own timeout, never follows a redirect (an approved host cannot bounce the filing elsewhere), and reads at
 * most {@code maxAnswerBytes} of the answer. No credential is added here: the relay holds the bank's signing
 * credentials and authenticates Helix at the deployment's network layer.
 */
@Component
public class ChargeFilingHttp {

    private final HttpClient http = HelixRestClients.named("decision.charge-filing")
            .jdk(b -> b.followRedirects(HttpClient.Redirect.NEVER).version(HttpClient.Version.HTTP_1_1))
            .connectDefault(Duration.ofSeconds(3))
            .readPerRequest("the FILING_ENDPOINT record's timeoutMs (500-30000 ms), whole exchange incl. body")
            .httpClient();

    /** The registry's answer: its status, at most {@code maxAnswerBytes} of its body, and whether more was cut off. */
    public record Answer(int status, byte[] body, boolean truncated) {
    }

    public Answer post(String url, byte[] body, int timeoutMs, Map<String, String> headers, int maxAnswerBytes)
            throws IOException, InterruptedException {
        HttpRequest.Builder b = HttpRequest.newBuilder(URI.create(url))
                .timeout(Duration.ofMillis(Math.max(500, timeoutMs)))
                .header("Content-Type", "application/json")
                .header("Accept", "application/json")
                .POST(HttpRequest.BodyPublishers.ofByteArray(body));
        headers.forEach(b::header);
        HttpResponse<byte[]> r = HelixRestClients.send(http, b.build(), info -> new Bounded(maxAnswerBytes));
        byte[] read = r.body() == null ? new byte[0] : r.body();
        boolean truncated = read.length > maxAnswerBytes;
        return new Answer(r.statusCode(), truncated ? Arrays.copyOf(read, maxAnswerBytes) : read, truncated);
    }

    /**
     * Collects at most {@code max + 1} bytes and then cancels the stream, so an oversized answer is never read into
     * memory whole; {@link HelixRestClients#send} bounds the whole exchange, body included, by the request's timeout.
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
