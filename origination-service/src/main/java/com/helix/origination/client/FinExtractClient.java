package com.helix.origination.client;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.net.http.HttpClient;
import java.time.Duration;
import java.util.Map;

/**
 * Server-to-server client for the FinExtract module (CPS's financial-statement extractor, port 8091).
 *
 * <p>Origination calls the module directly, never through the browser, so the figures a human adopts
 * are the figures the module produced: a browser could post any number it liked, and the adoption
 * would then be a named human accepting a figure nobody extracted. Every call carries the acting
 * human's {@code X-Actor}; the module records that name on its own trail. No role header is sent,
 * so the module applies its default (analyst) role.</p>
 *
 * <p>Failure is loud, never silent: an unreachable module is a 502 whose message names the built-in
 * extraction as the labelled offline fallback. Nothing here invents a figure when the module is down.</p>
 */
@Component
public class FinExtractClient {

    private static final Logger log = LoggerFactory.getLogger(FinExtractClient.class);
    private static final String API = "/api/v1";
    static final String FALLBACK_HINT = "Use the built-in extraction on Doc Intelligence (the offline fallback) "
            + "and complete the draft spread by hand.";

    private final RestClient http;
    private final ObjectMapper json;
    private final String baseUrl;

    public FinExtractClient(@Value("${helix.finextract.base-url:http://localhost:8091}") String baseUrl,
                            ObjectMapper json) {
        // Explicit timeouts: an upload is read and integrity-checked synchronously by the module, so
        // the read timeout is generous; the connect timeout is short so a stopped module fails fast.
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory(
                HttpClient.newBuilder()
                        // HTTP/1.1, not the JDK default: the JDK client offers an h2c upgrade on a plain
                        // http POST, which the module's server (uvicorn) answers "Invalid HTTP request".
                        .version(HttpClient.Version.HTTP_1_1)
                        .connectTimeout(Duration.ofSeconds(3)).build());
        factory.setReadTimeout(Duration.ofSeconds(60));
        this.http = RestClient.builder().requestFactory(factory).baseUrl(baseUrl).build();
        this.json = json;
        this.baseUrl = baseUrl;
    }

    public record Upload(String documentId, Integer pageCount, String duplicateOf) { }

    /** True when the module answers its health check. Never throws. */
    public boolean available() {
        try {
            http.get().uri("/health").retrieve().toBodilessEntity();
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    public String baseUrl() {
        return baseUrl;
    }

    /** Uploads the statement bytes to the module as {@code actor}. */
    public Upload upload(byte[] bytes, String fileName, String actor) {
        // Each part carries its own Content-Disposition filename and type; the module's upload
        // reads the part named "file" as a file only when both are present.
        org.springframework.http.HttpHeaders partHeaders = new org.springframework.http.HttpHeaders();
        partHeaders.setContentDisposition(org.springframework.http.ContentDisposition.formData()
                .name("file").filename(fileName).build());
        partHeaders.setContentType(fileName.toLowerCase(java.util.Locale.ROOT).endsWith(".pdf")
                ? MediaType.APPLICATION_PDF : MediaType.APPLICATION_OCTET_STREAM);
        MultiValueMap<String, Object> form = new org.springframework.util.LinkedMultiValueMap<>();
        form.add("file", new org.springframework.http.HttpEntity<>(new ByteArrayResource(bytes), partHeaders));
        Map<String, Object> body = call("upload the statement", () -> http.post().uri(API + "/documents")
                .header("X-Actor", actor)
                .contentType(MediaType.MULTIPART_FORM_DATA)
                .body(form)
                .retrieve().body(String.class));
        Object id = body.get("id");
        if (id == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "FinExtract accepted the upload but returned no document id");
        }
        Object pages = body.get("page_count");
        Object dup = body.get("duplicate_of");
        return new Upload(String.valueOf(id), pages instanceof Number n ? n.intValue() : null,
                dup == null ? null : String.valueOf(dup));
    }

    /** Starts an extraction run on a module document and returns the run id. */
    public String startExtraction(String documentId, String actor) {
        Map<String, Object> body = call("start the extraction", () -> http.post()
                .uri(API + "/documents/{id}/extractions", documentId)
                .header("X-Actor", actor)
                .contentType(MediaType.APPLICATION_JSON)
                .body("{}")
                .retrieve().body(String.class));
        Object run = body.get("run_id");
        if (run == null) {
            log.warn("FinExtract started no run; its answer carried no run_id: {}", body);
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "FinExtract started no run: its answer carried no run id");
        }
        return String.valueOf(run);
    }

    /** The module's run record: {@code status}, and {@code result} once it has succeeded. */
    public Map<String, Object> run(String runId, String actor) {
        return call("read the run", () -> http.get().uri(API + "/extractions/{id}", runId)
                .header("X-Actor", actor)
                .retrieve().body(String.class));
    }

    /** The PNG of one source page, for the side-by-side view. */
    public byte[] pageImage(String documentId, int pageIndex, String actor) {
        try {
            return http.get().uri(API + "/documents/{id}/pages/{p}/image", documentId, pageIndex)
                    .header("X-Actor", actor)
                    .retrieve().body(byte[].class);
        } catch (RestClientResponseException e) {
            throw new ApiException(HttpStatus.valueOf(e.getStatusCode().value()),
                    "FinExtract could not render page " + (pageIndex + 1) + " "
                            + UpstreamErrors.refusal("FinExtract", e).suffix());
        } catch (Exception e) {
            throw unreachable("render the source page", e);
        }
    }

    private Map<String, Object> call(String what, java.util.function.Supplier<String> request) {
        String raw;
        try {
            raw = request.get();
        } catch (RestClientResponseException e) {
            // The module answered and refused. Its status is passed through (a 422 "choose a template"
            // or a 404 is the module's own verdict), with its message, so the analyst sees why.
            int code = e.getStatusCode().value();
            HttpStatus status = code >= 500 ? HttpStatus.BAD_GATEWAY : HttpStatus.valueOf(code);
            // The module's own message and code, never its raw body (logged at WARN by UpstreamErrors).
            throw new ApiException(status, "FinExtract refused to " + what + " "
                    + UpstreamErrors.refusal("FinExtract", e).suffix());
        } catch (Exception e) {
            throw unreachable(what, e);
        }
        try {
            return raw == null || raw.isBlank() ? Map.of()
                    : json.readValue(raw, new TypeReference<Map<String, Object>>() { });
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "FinExtract returned an unreadable answer to '"
                    + what + "': " + UpstreamErrors.reason("FinExtract", e));
        }
    }

    private ApiException unreachable(String what, Exception e) {
        log.warn("FinExtract module unreachable at {} (could not {}): {}", baseUrl, what, e.toString());
        return new ApiException(HttpStatus.BAD_GATEWAY,
                "FinExtract is not reachable (could not " + what + "). " + FALLBACK_HINT);
    }
}
