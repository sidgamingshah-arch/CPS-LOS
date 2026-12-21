import com.helix.common.http.HelixRestClients;

import java.net.URI;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;

/**
 * ENG-03 body-stall probe, run by scripts/e2e_http_timeouts.py against the helix-common embedded in a built
 * service jar. The stub at args[0] answers 200 with its headers and 10 of 100 body bytes, then stalls. Each
 * transport, built through HelixRestClients with a 2 s read timeout, must give up; the line printed per case is
 * "<case> <seconds> <outcome>".
 */
public class BodyStall {
    interface Call {
        void run() throws Exception;
    }

    static void time(String name, Call c) {
        long t0 = System.nanoTime();
        String out;
        try {
            c.run();
            out = "COMPLETED";
        } catch (Exception e) {
            out = "THREW " + e.getClass().getSimpleName();
        }
        System.out.printf("%s %.2f %s%n", name, (System.nanoTime() - t0) / 1e9, out);
    }

    public static void main(String[] args) {
        String base = "http://127.0.0.1:" + args[0];
        var url = HelixRestClients.named("probe.url-connection").urlConnection().noRedirects().noProxy()
                .defaults(Duration.ofSeconds(1), Duration.ofSeconds(2)).build(base);
        time("URL_CONNECTION", () -> url.get().uri("/x").retrieve().body(byte[].class));
        var jdk = HelixRestClients.named("probe.jdk").defaults(Duration.ofSeconds(1), Duration.ofSeconds(2)).build(base);
        time("JDK", () -> jdk.get().uri("/x").retrieve().body(byte[].class));
        var spec = HelixRestClients.named("probe.bare").connectDefault(Duration.ofSeconds(1));
        var http = spec.httpClient();
        HttpRequest req = HttpRequest.newBuilder(URI.create(base + "/x")).timeout(Duration.ofSeconds(2)).GET().build();
        time("JDK_HTTP_CLIENT_SEND", () -> HelixRestClients.send(http, req, HttpResponse.BodyHandlers.ofByteArray()));
        System.exit(0);
    }
}
