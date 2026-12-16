package com.helix.decision.api;

import com.helix.common.dms.DocumentStoreService;
import com.helix.common.web.ApiException;
import com.helix.decision.service.PolicyAnswerService;
import com.helix.decision.service.PolicyLibraryService;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.core.io.Resource;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RequestPart;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import java.util.Arrays;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * F1 — the policy and circular library with cited answers ({@code /decision/api/policy-library}).
 * <ul>
 *   <li>{@code POST /documents} (multipart: file + metadata) or {@code POST /documents/json} (base64) — upload a
 *       version for approval (policy-library-govern, a person; X-Actor required);</li>
 *   <li>{@code POST /documents/{id}/publish} / {@code /reject} — a DIFFERENT governor decides it (403 for the
 *       uploader);</li>
 *   <li>{@code GET /documents}, {@code /documents/{id}}, {@code /documents/{id}/passages}, {@code /documents/{id}/file}
 *       — the library, its versions and statuses, the passages a citation points at, the file itself;</li>
 *   <li>{@code POST /ask {question, asOf?}} — an advisory answer with citations (or the ranked passages, or a stated
 *       abstention); {@code GET /answers} — the questions asked;</li>
 *   <li>{@code GET /policy-items?country=} — which AI CAM testable policy item cites which document;</li>
 *   <li>{@code GET /status} — what the screen needs to know about the actor and the answering lane.</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/policy-library")
public class PolicyLibraryController {

    private final PolicyLibraryService library;
    private final PolicyAnswerService answers;
    private final com.helix.common.llm.LlmClient llm;

    public PolicyLibraryController(PolicyLibraryService library, PolicyAnswerService answers,
                                   com.helix.common.llm.LlmClient llm) {
        this.library = library;
        this.answers = answers;
        this.llm = llm;
    }

    public record JsonUpload(String libraryKey, String title, String docType, String issuer, String documentNumber,
                             String effectiveFrom, String effectiveTo, List<String> supersedes, List<String> tags,
                             List<String> policyItemCodes, String changeNote, String filename, String contentType,
                             String contentBase64) {
    }

    public record Decision(String note, String reason) {
    }

    public record Question(String question, String asOf) {
    }

    @GetMapping("/status")
    public Map<String, Object> status(@RequestHeader(value = "X-Actor", required = false) String actor) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("actor", actor);
        m.put("governs", library.governs(actor));
        boolean provider;
        try {
            provider = llm.enabled();
        } catch (Exception e) {
            provider = false;
        }
        m.put("providerConfigured", provider);
        m.put("capability", PolicyAnswerService.CAPABILITY);
        m.put("docTypes", PolicyLibraryService.DOC_TYPES);
        m.put("rule", "PUBLISHER ≠ UPLOADER");
        return m;
    }

    @GetMapping("/documents")
    public List<Map<String, Object>> list(@RequestParam(required = false) String asOf) {
        return library.list(PolicyLibraryService.date(asOf, "asOf"));
    }

    @PostMapping(value = "/documents", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public Map<String, Object> upload(@RequestPart("file") MultipartFile file,
                                      @RequestParam(required = false) String libraryKey,
                                      @RequestParam(required = false) String title,
                                      @RequestParam(required = false) String docType,
                                      @RequestParam(required = false) String issuer,
                                      @RequestParam(required = false) String documentNumber,
                                      @RequestParam(required = false) String effectiveFrom,
                                      @RequestParam(required = false) String effectiveTo,
                                      @RequestParam(required = false) String supersedes,
                                      @RequestParam(required = false) String tags,
                                      @RequestParam(required = false) String policyItemCodes,
                                      @RequestParam(required = false) String changeNote,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        byte[] bytes;
        try {
            bytes = file == null ? null : file.getBytes();
        } catch (java.io.IOException e) {
            throw ApiException.badRequest("could not read the uploaded file: " + e.getMessage());
        }
        return library.upload(new PolicyLibraryService.UploadMeta(libraryKey, title, docType, issuer, documentNumber,
                        effectiveFrom, effectiveTo, csv(supersedes), csv(tags), csv(policyItemCodes), changeNote),
                file == null ? null : file.getOriginalFilename(), file == null ? null : file.getContentType(), bytes, actor);
    }

    @PostMapping("/documents/json")
    public Map<String, Object> uploadJson(@RequestBody JsonUpload req,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (req == null || req.contentBase64() == null || req.contentBase64().isBlank()) {
            throw ApiException.badRequest("contentBase64 is required");
        }
        byte[] bytes;
        try {
            bytes = Base64.getDecoder().decode(req.contentBase64().trim());
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("contentBase64 is not valid base64");
        }
        return library.upload(new PolicyLibraryService.UploadMeta(req.libraryKey(), req.title(), req.docType(),
                        req.issuer(), req.documentNumber(), req.effectiveFrom(), req.effectiveTo(), req.supersedes(),
                        req.tags(), req.policyItemCodes(), req.changeNote()),
                req.filename(), req.contentType(), bytes, actor);
    }

    @GetMapping("/documents/{id}")
    public Map<String, Object> get(@PathVariable Long id) {
        return library.get(id);
    }

    @GetMapping("/documents/{id}/passages")
    public List<Map<String, Object>> passages(@PathVariable Long id) {
        return library.passagesOf(id);
    }

    @GetMapping("/documents/{id}/file")
    public ResponseEntity<Resource> file(@PathVariable Long id,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        DocumentStoreService.Download dl = library.file(id, actor);
        MediaType type;
        try {
            type = MediaType.parseMediaType(dl.document().getContentType());
        } catch (Exception e) {
            type = MediaType.APPLICATION_OCTET_STREAM;
        }
        return ResponseEntity.ok().contentType(type)
                .header(HttpHeaders.CONTENT_DISPOSITION, ContentDisposition.inline().filename(dl.document().getFilename()).build().toString())
                .header("X-Document-Sha256", dl.document().getSha256())
                .contentLength(dl.content().length)
                .body(new ByteArrayResource(dl.content()));
    }

    @PostMapping("/documents/{id}/publish")
    public Map<String, Object> publish(@PathVariable Long id, @RequestBody(required = false) Decision body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return library.publish(id, body == null ? null : body.note(), actor);
    }

    @PostMapping("/documents/{id}/reject")
    public Map<String, Object> reject(@PathVariable Long id, @RequestBody(required = false) Decision body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return library.reject(id, body == null ? null : body.reason(), actor);
    }

    @PostMapping("/ask")
    public Map<String, Object> ask(@RequestBody(required = false) Question body,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        return answers.ask(body == null ? null : body.question(), body == null ? null : body.asOf(), actor);
    }

    @GetMapping("/answers")
    public List<Map<String, Object>> answers(@RequestParam(required = false) String askedBy) {
        return answers.recent(askedBy);
    }

    @GetMapping("/policy-items")
    public Map<String, Object> policyItems(@RequestParam(required = false) String country,
                                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        return library.policyItemLinks(country, actor);
    }

    private static List<String> csv(String s) {
        return s == null || s.isBlank() ? List.of() : Arrays.stream(s.split(",")).map(String::strip)
                .filter(x -> !x.isEmpty()).toList();
    }
}
