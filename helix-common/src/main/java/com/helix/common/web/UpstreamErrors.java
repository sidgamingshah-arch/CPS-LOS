package com.helix.common.web;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Human text for a failed call to another service or module — what a refusal toast or error banner
 * shows. An upstream's error BODY never goes into a message: a CPS service answers
 * {@code {"status":…,"error":…,"message":…}}, a built-in module {@code {"error":{"code":…,"message":…}}},
 * a FastAPI app {@code {"detail":…}}, a problem document {@code {"title":…,"detail":…}}; the upstream's own
 * message (and its code, when it states one) is lifted out of whichever shape arrived, and the raw body
 * is logged at WARN, truncated, for the operator.
 *
 * <p>{@code RestClientResponseException.getMessage()} is not a substitute: Spring builds it as
 * {@code 404 Not Found on GET request for "http://…": "{…the whole JSON body…}"}, which is exactly the
 * dump this class exists to keep off the screen.</p>
 */
public final class UpstreamErrors {

    private static final Logger log = LoggerFactory.getLogger(UpstreamErrors.class);
    private static final ObjectMapper JSON = new ObjectMapper();
    /** How much of a raw upstream body the WARN log keeps. */
    static final int LOG_BODY_LIMIT = 500;
    /** The longest plain-text body (never JSON / HTML) quoted as the upstream's message. */
    static final int TEXT_LIMIT = 240;

    private UpstreamErrors() {
    }

    /**
     * An upstream's refusal, parsed. {@code code} and {@code message} are null when the upstream stated none.
     */
    public record Refusal(int status, String reasonPhrase, String code, String message) {

        /**
         * {@code "(422 · memo_invalid): The memo has no sections"}, or {@code "(422 Unprocessable Entity)"}
         * when the upstream gave no readable message — to follow "X refused to do Y".
         */
        public String suffix() {
            StringBuilder sb = new StringBuilder("(").append(status);
            if (code != null) {
                sb.append(" · ").append(code);
            } else if (message == null && reasonPhrase != null) {
                sb.append(' ').append(reasonPhrase);
            }
            sb.append(')');
            if (message != null) sb.append(": ").append(message);
            return sb.toString();
        }

        /** {@code "422 Unprocessable Entity — The memo has no sections (code memo_invalid)"}. */
        public String text() {
            StringBuilder sb = new StringBuilder().append(status);
            if (reasonPhrase != null) sb.append(' ').append(reasonPhrase);
            if (message != null) sb.append(" — ").append(message);
            if (code != null) sb.append(" (code ").append(code).append(')');
            return sb.toString();
        }
    }

    /**
     * Parses an upstream's error response and logs its raw body at WARN (truncated). {@code upstream} names
     * the refusing service or module in the log line.
     */
    public static Refusal refusal(String upstream, RestClientResponseException e) {
        int status = e.getStatusCode().value();
        String body = safeBody(e);
        if (body != null && !body.isBlank()) {
            log.warn("{} answered {} with body: {}", upstream == null ? "upstream" : upstream, status,
                    truncate(body.strip(), LOG_BODY_LIMIT));
        }
        return refusal(status, e.getStatusText(), body);
    }

    /** Parses an error response from its parts (no logging). */
    public static Refusal refusal(int status, String statusText, String body) {
        HttpStatus known = HttpStatus.resolve(status);
        String phrase = known != null ? known.getReasonPhrase()
                : (statusText == null || statusText.isBlank() ? null : statusText.strip());
        String[] mc = messageAndCode(body);
        String message = mc[0];
        // A message that only restates the status ("Not Found") adds nothing to the status itself.
        if (message != null && phrase != null && message.equalsIgnoreCase(phrase)) message = null;
        return new Refusal(status, phrase, mc[1], message);
    }

    /**
     * Human reason for ANY failure of an upstream call, to follow "X unavailable: ". A response is
     * {@code "404 Not Found — Application HLX-1 not found"} (the upstream's own message, never its body); a
     * connection failure is {@code "not reachable (Connection refused)"}; an {@link ApiException} keeps its
     * own message; anything else is its message with any embedded JSON cut away.
     */
    public static String reason(Throwable e) {
        return reason(null, e);
    }

    /** {@link #reason(Throwable)}, naming {@code upstream} in the WARN log of a response body. */
    public static String reason(String upstream, Throwable e) {
        if (e == null) return "unknown error";
        if (e instanceof RestClientResponseException r) return refusal(upstream, r).text();
        if (e instanceof ApiException a) return scrub(a.getMessage());
        if (e instanceof ResourceAccessException) {
            Throwable root = e;
            while (root.getCause() != null && root.getCause() != root) root = root.getCause();
            String why = root == e ? null : root.getMessage();
            if (why == null || why.isBlank()) why = root == e ? null : root.getClass().getSimpleName();
            return "not reachable" + (why == null ? "" : " (" + scrub(why) + ")");
        }
        if (e instanceof JsonProcessingException j) {
            return "not readable JSON (" + scrub(j.getOriginalMessage()) + ")";
        }
        if (e instanceof RestClientException && e.getCause() != null
                && String.valueOf(e.getMessage()).startsWith("Error while extracting response")) {
            log.warn("{}: {}", upstream == null ? "upstream response unreadable" : upstream + " response unreadable",
                    truncate(String.valueOf(e.getCause().getMessage()), LOG_BODY_LIMIT));
            return "answered with a response that could not be read";
        }
        String m = e.getMessage();
        return m == null || m.isBlank() ? e.getClass().getSimpleName() : scrub(m);
    }

    /**
     * The upstream's own message from an error body (with {@code " (code X)"} when it states a code), or
     * null when the body carries no readable message. Never returns JSON.
     */
    public static String messageOf(String body) {
        String[] mc = messageAndCode(body);
        if (mc[0] == null) return null;
        return mc[1] == null ? mc[0] : mc[0] + " (code " + mc[1] + ")";
    }

    // ------------------------------------------------------------------------------------------------

    /** [message, code]; either may be null. */
    private static String[] messageAndCode(String body) {
        if (body == null) return new String[] {null, null};
        String b = body.strip();
        if (b.isEmpty()) return new String[] {null, null};
        if (b.startsWith("{") || b.startsWith("[")) {
            try {
                JsonNode n = JSON.readTree(b);
                return fromJson(n);
            } catch (Exception ignored) {
                return new String[] {null, null};
            }
        }
        if (b.startsWith("<")) return new String[] {null, null};
        String oneLine = b.replaceAll("\\s+", " ");
        return new String[] {oneLine.length() > TEXT_LIMIT ? truncate(oneLine, TEXT_LIMIT) : oneLine, null};
    }

    private static String[] fromJson(JsonNode n) {
        if (n == null || !n.isObject()) return new String[] {null, null};
        String message = null;
        String code = null;
        JsonNode err = n.get("error");
        String moduleDetails = null;
        if (err != null && err.isObject()) {
            message = firstText(err, "message", "detail", "description", "title");
            code = scalar(err.get("code"));
            // A module's envelope may carry details beside its message: the readable (scalar) ones are kept.
            moduleDetails = fieldDetails(err.get("details"));
        }
        if (message == null) message = firstText(n, "message", "detail", "title", "error_description");
        if (message == null) message = detailList(n.get("detail"));
        if (message == null && err != null && err.isTextual() && !err.asText().isBlank()) message = err.asText().strip();
        if (code == null) code = scalar(n.get("code"));
        if (code == null && n.get("error_code") != null) code = scalar(n.get("error_code"));
        // A CPS validation refusal ("Validation failed") carries its per-field reasons in details: keep them.
        if (message == null || message.toLowerCase(java.util.Locale.ROOT).startsWith("validation")) {
            String fields = fieldDetails(n.get("details"));
            if (fields != null) message = message == null ? fields : message + " (" + fields + ")";
        }
        if (moduleDetails != null) message = message == null ? moduleDetails : message + " (" + moduleDetails + ")";
        if (message != null) message = scrub(message);
        return new String[] {message, code};
    }

    private static String firstText(JsonNode n, String... keys) {
        for (String k : keys) {
            JsonNode v = n.get(k);
            if (v != null && v.isTextual() && !v.asText().isBlank()) return v.asText().strip();
        }
        return null;
    }

    private static String scalar(JsonNode v) {
        if (v == null || v.isNull() || v.isContainerNode()) return null;
        String s = v.asText();
        return s == null || s.isBlank() ? null : s.strip();
    }

    /** FastAPI's validation shape: {@code [{"loc":["body","x"],"msg":"field required"}, …]}. */
    private static String detailList(JsonNode d) {
        if (d == null || !d.isArray() || d.isEmpty()) return null;
        List<String> parts = new ArrayList<>();
        for (JsonNode item : d) {
            String msg = item.isTextual() ? item.asText() : firstText(item, "msg", "message");
            if (msg == null) continue;
            JsonNode loc = item.get("loc");
            if (loc != null && loc.isArray() && !loc.isEmpty()) {
                List<String> path = new ArrayList<>();
                for (JsonNode p : loc) if (!"body".equals(p.asText())) path.add(p.asText());
                if (!path.isEmpty()) msg = String.join(".", path) + ": " + msg;
            }
            parts.add(msg);
            if (parts.size() == 5) break;
        }
        return parts.isEmpty() ? null : String.join("; ", parts);
    }

    /**
     * {@code {"requestedAmount":"must be positive","missing":["a","b"]}} → {@code Requested amount: must be
     * positive; Missing: a, b}. Scalars and lists of scalars only (at most six entries); a nested object is
     * left to the WARN log. A list of scalars on its own is joined.
     */
    static String fieldDetails(JsonNode d) {
        if (d == null || d.isNull() || d.isEmpty()) return null;
        if (d.isArray()) return scalarList(d);
        if (!d.isObject()) return null;
        List<String> parts = new ArrayList<>();
        for (Map.Entry<String, JsonNode> f : d.properties()) {
            if (parts.size() == 6) break;
            JsonNode v = f.getValue();
            String text = v.isArray() ? scalarList(v) : scalar(v);
            if (text != null) parts.add(humanKey(f.getKey()) + ": " + text);
        }
        return parts.isEmpty() ? null : String.join("; ", parts);
    }

    private static String scalarList(JsonNode a) {
        List<String> items = new ArrayList<>();
        for (JsonNode v : a) {
            String t = scalar(v);
            if (t == null) return null;
            items.add(t);
        }
        return items.isEmpty() ? null : String.join(", ", items);
    }

    /** {@code requestedAmount} / {@code missing_fields} → {@code Requested amount} / {@code Missing fields}. */
    static String humanKey(String key) {
        if (key == null || key.isBlank()) return "Detail";
        String spaced = key.replaceAll("([a-z0-9])([A-Z])", "$1 $2").replace('_', ' ').replace('-', ' ')
                .replaceAll(" +", " ").strip().toLowerCase(java.util.Locale.ROOT);
        return spaced.isEmpty() ? "Detail" : Character.toUpperCase(spaced.charAt(0)) + spaced.substring(1);
    }

    /**
     * Cuts an embedded JSON / Spring response dump out of a message: everything from the first
     * {@code {"} / {@code [{} / {@code ": "{}, with a dangling separator trimmed.
     */
    static String scrub(String m) {
        if (m == null) return null;
        String s = m;
        int cut = -1;
        for (String marker : new String[] {": \"{", ": \"[", "{\"", "[{", "{ \""}) {
            int i = s.indexOf(marker);
            if (i >= 0 && (cut < 0 || i < cut)) cut = i;
        }
        if (cut >= 0) s = s.substring(0, cut);
        s = s.replaceAll("[\\s:;,\\-—]+$", "").strip();
        if (s.isEmpty()) return "upstream error";
        return s;
    }

    private static String safeBody(RestClientResponseException e) {
        try {
            return e.getResponseBodyAsString();
        } catch (Exception ignored) {
            return null;
        }
    }

    static String truncate(String s, int max) {
        if (s == null || s.length() <= max) return s;
        return s.substring(0, max) + "…";
    }
}
