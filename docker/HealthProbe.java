import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URI;
import java.nio.charset.StandardCharsets;

/**
 * Container health probe for the Helix Java services (review SEC-06). The Temurin JRE image has no
 * curl or wget, so the compose health checks and the image HEALTHCHECK run this instead.
 *
 * <pre>
 *   java -cp /opt/helix-probe HealthProbe [url]
 * </pre>
 *
 * The URL defaults to {@code http://127.0.0.1:$SERVER_PORT/actuator/health} ({@code SERVER_PORT}
 * defaulting to 8080). Exit 0 only when the answer is HTTP 200 AND the body's TOP-LEVEL
 * {@code status} is {@code "UP"} (a component's nested status does not count). Anything else is
 * exit 1: another HTTP status, another top-level status, a body that is not a JSON object, a refused
 * connection, or a timeout (connect 2 s, read 3 s). Never through a proxy, never following a
 * redirect. JDK only, no dependencies; compiled in the image build (docker/Dockerfile.service).
 */
public final class HealthProbe {

    static final int CONNECT_TIMEOUT_MS = 2_000;
    static final int READ_TIMEOUT_MS = 3_000;
    static final int MAX_BODY_BYTES = 1 << 20;

    private HealthProbe() {}

    public static void main(String[] args) {
        String url = args.length > 0 ? args[0] : defaultUrl();
        try {
            String verdict = probe(url);
            if (verdict == null) {
                System.exit(0);
            }
            System.err.println("health probe " + url + ": " + verdict);
        } catch (Exception e) {
            System.err.println("health probe " + url + ": " + e.getClass().getSimpleName() + ": " + e.getMessage());
        }
        System.exit(1);
    }

    static String defaultUrl() {
        String port = System.getenv("SERVER_PORT");
        if (port == null || !port.matches("[0-9]{1,5}")) port = "8080";
        return "http://127.0.0.1:" + port + "/actuator/health";
    }

    /** Null when healthy, else the reason it is not. */
    static String probe(String url) throws Exception {
        URI uri = URI.create(url);
        if (!"http".equals(uri.getScheme()) && !"https".equals(uri.getScheme())) {
            return "not an http(s) URL";
        }
        HttpURLConnection c = (HttpURLConnection) uri.toURL().openConnection(Proxy.NO_PROXY);
        c.setConnectTimeout(CONNECT_TIMEOUT_MS);
        c.setReadTimeout(READ_TIMEOUT_MS);
        c.setInstanceFollowRedirects(false);
        c.setUseCaches(false);
        c.setRequestMethod("GET");
        c.setRequestProperty("Accept", "application/json");
        try {
            int code = c.getResponseCode();
            if (code != 200) return "HTTP " + code;
            String body;
            try (InputStream in = c.getInputStream()) {
                body = readBounded(in);
            }
            String status = topLevelStatus(body);
            if (!"UP".equals(status)) return "status " + (status == null ? "absent" : status);
            return null;
        } finally {
            c.disconnect();
        }
    }

    static String readBounded(InputStream in) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) > 0) {
            out.write(buf, 0, n);
            if (out.size() > MAX_BODY_BYTES) throw new IllegalStateException("body over " + MAX_BODY_BYTES + " bytes");
        }
        return out.toString(StandardCharsets.UTF_8);
    }

    /**
     * The string value of the top-level "status" key of a JSON object, or null. A minimal scanner:
     * it tracks string literals (with escapes) and nesting depth, and reads only depth-1 keys.
     */
    static String topLevelStatus(String json) {
        int i = skipWs(json, 0);
        if (i >= json.length() || json.charAt(i) != '{') return null;
        int depth = 0;
        boolean expectKey = false;
        String found = null;
        for (; i < json.length(); i++) {
            char ch = json.charAt(i);
            if (ch == '{' || ch == '[') {
                depth++;
                expectKey = ch == '{' && depth == 1;
            } else if (ch == '}' || ch == ']') {
                depth--;
                if (depth == 0) return found;
            } else if (ch == ',') {
                if (depth == 1) expectKey = true;
            } else if (ch == '"') {
                int end = stringEnd(json, i);
                if (end < 0) return null;
                if (depth == 1 && expectKey) {
                    String key = json.substring(i + 1, end);
                    expectKey = false;
                    int j = skipWs(json, end + 1);
                    if (j >= json.length() || json.charAt(j) != ':') return null;
                    j = skipWs(json, j + 1);
                    if ("status".equals(key) && j < json.length() && json.charAt(j) == '"') {
                        int vEnd = stringEnd(json, j);
                        if (vEnd < 0) return null;
                        found = json.substring(j + 1, vEnd);
                        i = vEnd;
                        continue;
                    }
                    i = j - 1;
                    continue;
                }
                i = end;
            }
        }
        return null;
    }

    private static int stringEnd(String s, int open) {
        for (int k = open + 1; k < s.length(); k++) {
            char ch = s.charAt(k);
            if (ch == '\\') k++;
            else if (ch == '"') return k;
        }
        return -1;
    }

    private static int skipWs(String s, int i) {
        while (i < s.length() && Character.isWhitespace(s.charAt(i))) i++;
        return i;
    }
}
