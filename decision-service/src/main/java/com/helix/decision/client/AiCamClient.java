package com.helix.decision.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.net.http.HttpClient;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;

/**
 * Server-to-server client for the AI CAM module (CPS's credit-memo narrative drafter, gateway :8092).
 *
 * <p>decision-service calls the module directly, never through the browser, so the figures package
 * AI CAM drafts around is the package CPS assembled from its figures of record. Every call carries the
 * acting human's {@code X-Actor}; no role header is sent, so the module applies its default (analyst)
 * role. The module own-scopes analysts, so reads of a run or memo carry the requester's name.</p>
 *
 * <p>Failure is loud, never silent: an unreachable module is a 502 whose message names the built-in
 * drafter as the labelled offline fallback. Nothing here invents narrative when the module is down.</p>
 */
@Component
public class AiCamClient {

    private static final Logger log = LoggerFactory.getLogger(AiCamClient.class);
    public static final String FALLBACK_HINT = "Use the built-in drafter, the offline fallback: POST "
            + "/api/aicam/applications/{ref}/fallback-drafts composes each narrative slot deterministically "
            + "from CPS's figures (no model is called), labelled as the fallback.";

    private final RestClient http;
    private final RestClient probe;
    private final ObjectMapper json;
    private final String baseUrl;

    public AiCamClient(@Value("${helix.aicam.base-url:http://localhost:8092}") String baseUrl,
                       @Value("${helix.aicam.read-timeout-seconds:60}") int readTimeoutSeconds,
                       ObjectMapper json) {
        // ENG-03: HttpURLConnection (HTTP/1.1 only: never the h2c upgrade the module's uvicorn refuses), so the read timeout bounds the memo export's body as well;
        // no redirect and no proxy, as on the JDK client it replaces.
        this.http = HelixRestClients.named("decision.aicam")
                .urlConnection().noRedirects().noProxy()
                .connectDefault(Duration.ofSeconds(3))
                .legacyRead("helix.aicam.read-timeout-seconds", Duration.ofSeconds(readTimeoutSeconds))
                .why("AI CAM drafts / exports the memo narrative with model calls; a run can take a minute")
                .build(baseUrl);
        // The probe stays on the JDK client, pinned to HTTP/1.1 (no h2c upgrade offer).
        this.probe = HelixRestClients.named("decision.aicam-probe")
                .jdk(b -> b.version(HttpClient.Version.HTTP_1_1))
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(5))
                .build(baseUrl);
        this.json = json;
        this.baseUrl = baseUrl;
    }

    public String baseUrl() {
        return baseUrl;
    }

    /** True when the module's gateway answers its health check with status ok. Never throws. */
    public boolean available() {
        try {
            String raw = probe.get().uri("/health").retrieve().body(String.class);
            Map<String, Object> body = raw == null ? Map.of()
                    : json.readValue(raw, new TypeReference<Map<String, Object>>() { });
            return "ok".equals(String.valueOf(body.get("status")));
        } catch (Exception e) {
            return false;
        }
    }

    public Map<String, Object> resolveTemplate(String key, String actor) {
        return call("resolve template " + key, () -> http.get()
                .uri("/api/masters/resolve/template/{k}", key)
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    public Map<String, Object> createCase(Map<String, Object> body, String actor) {
        return call("create the memo case", () -> http.post().uri("/api/cases")
                .header("X-Actor", actor).contentType(MediaType.APPLICATION_JSON)
                .body(body).retrieve().body(String.class));
    }

    public Map<String, Object> startRun(Map<String, Object> body, String actor) {
        return call("start the memo run", () -> http.post().uri("/api/runs")
                .header("X-Actor", actor).contentType(MediaType.APPLICATION_JSON)
                .body(body).retrieve().body(String.class));
    }

    public Map<String, Object> run(String id, String actor) {
        return call("read run " + id, () -> http.get().uri("/api/runs/{id}", id)
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    public Map<String, Object> cam(String id, String actor) {
        return call("read memo " + id, () -> http.get().uri("/api/cams/{id}", id)
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    // ------------------------------------------------------------------ Theme A (memo studio and beyond)

    /** The embedded-mode role header the module maps CPS roles through (modules/ai-cam common/embedded.py). */
    public static final String ROLES_HEADER = "X-CPS-Roles";
    /**
     * The module role a CPS person is given for a memo-format change: AI CAM's masters maker-checker. Sent ONLY
     * after decision-service's own gate (MEMO_TEMPLATE_GOVERN, a HUMAN principal) has admitted the actor; the
     * module's own approver != author rule applies on top.
     */
    public static final String ROLE_FORMAT_ADMIN = "BUSINESS_ADMIN";
    /**
     * The module role for a person acting on a memo CPS asked for (edit, evidence, export): the module own-scopes
     * analysts to the cases they created, so a reviewer of the requester's memo is a reviewer there too. Sent
     * only after decision-service's own gate admitted the act.
     */
    public static final String ROLE_MEMO_REVIEWER = "REVIEWER";

    /** The refusal of a run for missing required documents, with the module's list of them (Theme A4). */
    public static final class MissingDocuments extends RuntimeException {
        private final List<String> missing;
        private final List<String> unreadable;

        public MissingDocuments(String message, List<String> missing, List<String> unreadable) {
            super(message);
            this.missing = missing;
            this.unreadable = unreadable;
        }

        public List<String> missing() {
            return missing;
        }

        public List<String> unreadable() {
            return unreadable;
        }
    }

    /**
     * Start a run, telling a refusal for missing required documents apart from every other refusal: that one
     * becomes {@link MissingDocuments} carrying the module's own list, so CPS can ask for each document rather
     * than guess (and never proceeds on its own).
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> startRunOrMissing(Map<String, Object> body, String actor) {
        try {
            String raw = http.post().uri("/api/runs").header("X-Actor", actor)
                    .contentType(MediaType.APPLICATION_JSON).body(body).retrieve().body(String.class);
            return raw == null || raw.isBlank() ? Map.of()
                    : json.readValue(raw, new TypeReference<Map<String, Object>>() { });
        } catch (RestClientResponseException e) {
            MissingDocuments missing = e.getStatusCode().value() == 409 ? missingDocuments(e) : null;
            if (missing != null) throw missing;
            return call("start the memo run", () -> { throw e; });
        } catch (Exception e) {
            throw unreachable("start the memo run", e);
        }
    }

    @SuppressWarnings("unchecked")
    private MissingDocuments missingDocuments(RestClientResponseException e) {
        try {
            Map<String, Object> env = json.readValue(e.getResponseBodyAsString(),
                    new TypeReference<Map<String, Object>>() { });
            Map<String, Object> err = env.get("error") instanceof Map<?, ?> m ? (Map<String, Object>) m : env;
            Map<String, Object> details = err.get("details") instanceof Map<?, ?> d ? (Map<String, Object>) d : Map.of();
            String message = String.valueOf(err.getOrDefault("message", ""));
            return message.contains("required documents are missing")
                    ? new MissingDocuments(message, strings(details.get("missing")), strings(details.get("unreadable")))
                    : null;
        } catch (Exception ignored) {
            return null;   // not the module's envelope: the ordinary refusal applies
        }
    }

    private static List<String> strings(Object o) {
        List<String> out = new ArrayList<>();
        if (o instanceof List<?> l) for (Object x : l) if (x != null) out.add(String.valueOf(x));
        return out;
    }

    /** Which published template drafts a memo of this request type (the module's own selection, with its basis). */
    public Map<String, Object> selectTemplate(String reviewType, String segment, String product, String defaultKey,
                                              String actor) {
        return call("select the memo template", () -> http.get()
                .uri(u -> u.path("/api/masters/resolve/template-select")
                        .queryParam("review_type", reviewType == null ? "" : reviewType)
                        .queryParam("segment", segment == null ? "" : segment)
                        .queryParam("product", product == null ? "" : product)
                        .queryParam("default", defaultKey == null ? "" : defaultKey).build())
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    /**
     * AI CAM's testable policy items (F1 link): the bank-wide policy plus each named country's, published versions
     * only ({policy_items:[{code, requirement, guidance, category, severity, policy_name, source_key}], ...}).
     */
    public Map<String, Object> resolveChecklist(String countriesCsv, String actor) {
        return call("read the published policy items", () -> http.get()
                .uri(u -> u.path("/api/masters/resolve/checklist")
                        .queryParam("country", countriesCsv == null ? "" : countriesCsv).build())
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    /** A published code list's active entries ({key, entries:[{code,label}]}). */
    public Map<String, Object> publishedCodelist(String key, String actor) {
        return call("read code list " + key, () -> http.get().uri("/api/masters/published/codelist/{k}", key)
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    /**
     * F3: AI CAM's published industries ({@code [{sector_code, sector_name, industry_code, industry_name}]}), read as
     * the named person in the module's default (analyst) role, which holds {@code masters:read}. 502 when unreachable.
     */
    public List<Object> publishedIndustries(String actor) {
        Object o = callAny("read the published industries", () -> http.get().uri("/api/masters/published/industries")
                .header("X-Actor", actor).retrieve().body(String.class));
        return o instanceof List<?> l ? new ArrayList<>(l) : List.of();
    }

    /**
     * F3: one sector-knowledge guide of AI CAM's knowledge base ({@code GET /api/knowledge/guides/{id}}: content
     * {overview, sections{code: text}}, sections_meta, version_no — 0 when nothing has been accepted into it). Read
     * as the named person in the default (analyst) role, which holds {@code knowledge:read}. 502 when unreachable.
     */
    public Map<String, Object> knowledgeGuide(String guideId, String actor) {
        return call("read knowledge guide " + guideId, () -> http.get().uri("/api/knowledge/guides/{id}", guideId)
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    /** The published document types ([{code, name, ...}]). */
    public List<Object> publishedDoctypes(String actor) {
        Object o = callAny("read the document types", () -> http.get().uri("/api/masters/published/doctypes")
                .header("X-Actor", actor).retrieve().body(String.class));
        return o instanceof List<?> l ? new ArrayList<>(l) : List.of();
    }

    /**
     * A masters read for the memo studio. {@code governs}: the actor passed MEMO_TEMPLATE_GOVERN, so the module is
     * told they administer formats (a maker or checker sees drafts in review); otherwise the module's default
     * (analyst) role applies and only published versions are visible.
     */
    public Object studioRead(String path, Map<String, String> query, String actor, boolean governs) {
        return callAny("read " + path, () -> {
            var req = http.get().uri(u -> {
                var b = u.path(path);
                if (query != null) query.forEach((k, v) -> { if (v != null) b.queryParam(k, v); });
                return b.build();
            }).header("X-Actor", actor);
            if (governs) req = req.header(ROLES_HEADER, ROLE_FORMAT_ADMIN);
            return req.retrieve().body(String.class);
        });
    }

    /**
     * Theme C4: AI CAM's own run analytics over the last {@code days} days ({@code GET /api/analytics/runs}) —
     * segment x industry AGGREGATES only (runs, drafted blocks, untraceable figures, tokens), never a borrower or a
     * line of memo text. Read in the format-admin role, which AI CAM grants {@code analytics:read} un-scoped, so the
     * figures are the bank's, not one analyst's. 502 when the module is unreachable or refuses.
     */
    public Map<String, Object> analyticsRuns(int days, String actor) {
        int d = Math.max(1, Math.min(days, 3650));
        return call("read its run analytics", () -> http.get().uri("/api/analytics/runs?days={d}", d)
                .header("X-Actor", actor).header(ROLES_HEADER, ROLE_FORMAT_ADMIN)
                .retrieve().body(String.class));
    }

    /** A masters write for the memo studio, as the named person in the format-admin role (after CPS's gate). */
    public Object studioWrite(String path, Object body, String actor) {
        return callAny("change " + path, () -> http.post().uri(path).header("X-Actor", actor)
                .header(ROLES_HEADER, ROLE_FORMAT_ADMIN).contentType(MediaType.APPLICATION_JSON)
                .body(body == null ? Map.of() : body).retrieve().body(String.class));
    }

    /** Upload one of the deal's documents to the module case (origin "repository": CPS's own file). */
    public Map<String, Object> uploadDocument(String caseId, String filename, String contentType, byte[] content,
                                              String actor) {
        org.springframework.util.LinkedMultiValueMap<String, Object> parts = new org.springframework.util.LinkedMultiValueMap<>();
        org.springframework.http.HttpHeaders fileHeaders = new org.springframework.http.HttpHeaders();
        fileHeaders.setContentDisposition(org.springframework.http.ContentDisposition.formData()
                .name("file").filename(filename).build());
        MediaType type;
        try {
            type = contentType == null || contentType.isBlank() ? MediaType.APPLICATION_OCTET_STREAM
                    : MediaType.parseMediaType(contentType);
        } catch (Exception e) {
            type = MediaType.APPLICATION_OCTET_STREAM;
        }
        fileHeaders.setContentType(type);
        parts.add("file", new org.springframework.http.HttpEntity<>(content, fileHeaders));
        parts.add("origin", "repository");
        return call("upload document " + filename, () -> http.post().uri("/api/cases/{id}/documents", caseId)
                .header("X-Actor", actor).contentType(MediaType.MULTIPART_FORM_DATA)
                .body(parts).retrieve().body(String.class));
    }

    /** Tag a module document with the document type its sections read. */
    public Map<String, Object> tagDocument(String documentId, String doctype, String actor) {
        return call("tag document " + documentId, () -> http.post().uri("/api/documents/{id}/tags", documentId)
                .header("X-Actor", actor).contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("doctype_code", doctype)).retrieve().body(String.class));
    }

    /** The evidence behind one drafted section: citations with their page / paragraph anchors. */
    public Map<String, Object> evidence(String runId, String sectionCode, String actor) {
        return call("read the evidence of " + sectionCode, () -> http.get()
                .uri("/api/runs/{id}/sections/{code}/evidence", runId, sectionCode)
                .header("X-Actor", actor).header(ROLES_HEADER, ROLE_MEMO_REVIEWER).retrieve().body(String.class));
    }

    /** The memo as the module holds it, read as a reviewer of it (after CPS's own gate). */
    public Map<String, Object> camAsReviewer(String camId, String actor) {
        return call("read memo " + camId, () -> http.get().uri("/api/cams/{id}", camId)
                .header("X-Actor", actor).header(ROLES_HEADER, ROLE_MEMO_REVIEWER).retrieve().body(String.class));
    }

    /**
     * Write a person's edit to the module as a MANUAL section version with its reason (Theme A3). The module
     * appends a version (a reasoned edit never joins an editing session), so its own history keeps the AI draft.
     */
    public Map<String, Object> editSection(String camId, String sectionId, String content, int baseVersionNo,
                                           String versionName, String reason, String actor) {
        Map<String, Object> body = new java.util.LinkedHashMap<>();
        body.put("content", content);
        body.put("base_version_no", baseVersionNo);
        body.put("version_name", versionName);
        body.put("reason", reason);
        body.put("client_id", "cps-decision-service");
        return call("write the edit of section " + sectionId, () -> http.put()
                .uri("/api/cams/{cam}/sections/{sid}", camId, sectionId)
                .header("X-Actor", actor).header(ROLES_HEADER, ROLE_MEMO_REVIEWER)
                .contentType(MediaType.APPLICATION_JSON).body(body).retrieve().body(String.class));
    }

    /** The module's Word or PDF export of the memo (its draft banner and provenance line included), as bytes. */
    public byte[] export(String camId, String format, String actor) {
        try {
            byte[] b = http.get().uri("/api/cams/{id}/export." + ("pdf".equals(format) ? "pdf" : "docx"), camId)
                    .header("X-Actor", actor).header(ROLES_HEADER, ROLE_MEMO_REVIEWER)
                    .retrieve().body(byte[].class);
            return b == null ? new byte[0] : b;
        } catch (RestClientResponseException e) {
            int code = e.getStatusCode().value();
            HttpStatus status = code >= 500 || code == 401 || code == 403 ? HttpStatus.BAD_GATEWAY : HttpStatus.valueOf(code);
            throw new ApiException(status, "AI CAM refused to export memo " + camId + " "
                    + UpstreamErrors.refusal("AI CAM", e).suffix());
        } catch (Exception e) {
            throw unreachable("export memo " + camId, e);
        }
    }

    private Object callAny(String what, Supplier<String> request) {
        String raw;
        try {
            raw = request.get();
        } catch (RestClientResponseException e) {
            int code = e.getStatusCode().value();
            HttpStatus status = code >= 500 || code == 401 || code == 403
                    ? HttpStatus.BAD_GATEWAY : HttpStatus.valueOf(code);
            String prefix = code == 401 || code == 403 ? "AI CAM refused CPS's identity to " : "AI CAM refused to ";
            throw new ApiException(status, prefix + what + " " + UpstreamErrors.refusal("AI CAM", e).suffix());
        } catch (Exception e) {
            throw unreachable(what, e);
        }
        try {
            return raw == null || raw.isBlank() ? Map.of() : json.readValue(raw, Object.class);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "AI CAM returned an unreadable answer to '"
                    + what + "': " + UpstreamErrors.reason("AI CAM", e));
        }
    }

    /** Best-effort cancel; returns whether the module accepted it. Never throws. */
    public boolean cancelRun(String id, String actor) {
        try {
            http.post().uri("/api/runs/{id}/cancel", id).header("X-Actor", actor)
                    .retrieve().toBodilessEntity();
            return true;
        } catch (Exception e) {
            log.warn("AI CAM cancel of run {} as {} not accepted: {}", id, actor, e.toString());
            return false;
        }
    }

    private Map<String, Object> call(String what, Supplier<String> request) {
        String raw;
        try {
            raw = request.get();
        } catch (RestClientResponseException e) {
            int code = e.getStatusCode().value();
            // A 401/403 from the module is a refusal of CPS's identity, not a CPS gate: mapped to 502 so
            // it can never be mistaken for CPS's own SoD / governance 403s.
            HttpStatus status = code >= 500 || code == 401 || code == 403
                    ? HttpStatus.BAD_GATEWAY : HttpStatus.valueOf(code);
            String prefix = code == 401 || code == 403 ? "AI CAM refused CPS's identity to " : "AI CAM refused to ";
            // The module's own message and code, never its raw body (logged at WARN by UpstreamErrors).
            throw new ApiException(status, prefix + what + " " + UpstreamErrors.refusal("AI CAM", e).suffix());
        } catch (Exception e) {
            throw unreachable(what, e);
        }
        try {
            return raw == null || raw.isBlank() ? Map.of()
                    : json.readValue(raw, new TypeReference<Map<String, Object>>() { });
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "AI CAM returned an unreadable answer to '"
                    + what + "': " + UpstreamErrors.reason("AI CAM", e));
        }
    }

    private ApiException unreachable(String what, Exception e) {
        log.warn("AI CAM module unreachable at {} (could not {}): {}", baseUrl, what, e.toString());
        return new ApiException(HttpStatus.BAD_GATEWAY,
                "AI CAM is not reachable (could not " + what + "). " + FALLBACK_HINT);
    }
}
