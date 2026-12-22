package com.helix.common.dms;

import com.helix.common.web.ApiException;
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
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.util.Base64;
import java.util.List;

/**
 * Document store endpoints, automatically present in every service that includes helix-common
 * (like {@code /api/audit}). Fills the "no document upload/store/DMS" gap with a real store:
 *
 * <ul>
 *   <li>{@code POST /api/documents} — base64-JSON upload (the simplest robust path: works through
 *       the gateway and the JSON e2e harness). Stores bytes + metadata; returns the metadata row.</li>
 *   <li>{@code POST /api/documents/multipart} — multipart file upload for browser/form clients.</li>
 *   <li>{@code GET /api/documents/{id}} — download the raw bytes (byte-identical to what was stored).</li>
 *   <li>{@code GET /api/documents/{id}/meta} — the metadata row.</li>
 *   <li>{@code GET /api/documents?subjectRef=&subjectType=} — list by subject.</li>
 * </ul>
 *
 * Every operation carries {@code X-Actor} into the append-only audit trail
 * ({@code DOCUMENT_STORED} / {@code DOCUMENT_RETRIEVED}).
 *
 * <p>A subject type a service guards ({@link DocumentReadGuard}; Theme P: {@code Individual} identity documents in
 * counterparty-service) is served — bytes, watermarked or protected copy, metadata, verification — only to a reader
 * the guard admits, and left out of a listing for anyone else.</p>
 */
@RestController
@RequestMapping("/api/documents")
public class DocumentController {

    private final DocumentStoreService documents;
    private final org.springframework.beans.factory.ObjectProvider<DocumentReadGuard> guards;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private ProtectedExportService protectedExports;

    public DocumentController(DocumentStoreService documents,
                              org.springframework.beans.factory.ObjectProvider<DocumentReadGuard> guards) {
        this.documents = documents;
        this.guards = guards;
    }

    /** Base64-JSON upload request. {@code contentBase64} is the raw file bytes, base64-encoded. */
    public record UploadRequest(String subjectType, String subjectRef, String filename,
                                String contentType, String contentBase64) {
    }

    @PostMapping
    public StoredDocument upload(@RequestBody UploadRequest req,
                                 @RequestHeader(value = "X-Actor", defaultValue = "system") String actor) {
        if (req == null || req.contentBase64() == null || req.contentBase64().isBlank()) {
            throw ApiException.badRequest("contentBase64 is required");
        }
        byte[] content;
        try {
            content = Base64.getDecoder().decode(req.contentBase64().trim());
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("contentBase64 is not valid base64");
        }
        return documents.store(req.subjectType(), req.subjectRef(), req.filename(), req.contentType(), content, actor);
    }

    @PostMapping(value = "/multipart", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public StoredDocument uploadMultipart(@RequestParam("file") MultipartFile file,
                                          @RequestParam(value = "subjectType", required = false) String subjectType,
                                          @RequestParam(value = "subjectRef", required = false) String subjectRef,
                                          @RequestHeader(value = "X-Actor", defaultValue = "system") String actor) {
        if (file == null || file.isEmpty()) {
            throw ApiException.badRequest("file part is required");
        }
        byte[] content;
        try {
            content = file.getBytes();
        } catch (IOException e) {
            throw ApiException.badRequest("could not read uploaded file: " + e.getMessage());
        }
        String filename = file.getOriginalFilename() == null ? "upload.bin" : file.getOriginalFilename();
        return documents.store(subjectType, subjectRef, filename, file.getContentType(), content, actor);
    }

    @GetMapping("/{id}")
    public ResponseEntity<Resource> download(@PathVariable Long id,
                                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        guard(id, actor, "downloading a stored document");
        DocumentStoreService.Download dl = documents.retrieve(id, actor == null || actor.isEmpty() ? "system" : actor);
        StoredDocument doc = dl.document();
        MediaType type;
        try {
            type = MediaType.parseMediaType(doc.getContentType());
        } catch (Exception e) {
            type = MediaType.APPLICATION_OCTET_STREAM;
        }
        ContentDisposition cd = ContentDisposition.attachment().filename(doc.getFilename()).build();
        return ResponseEntity.ok()
                .contentType(type)
                .header(HttpHeaders.CONTENT_DISPOSITION, cd.toString())
                .header("X-Document-Sha256", doc.getSha256())
                .contentLength(doc.getSizeBytes())
                .body(new ByteArrayResource(dl.content()));
    }

    /**
     * A watermarked COPY of a stored PDF (E1) — uploader, upload time, reference, document number, the person it was
     * issued to and the original's SHA-256 on every page. {@code X-Document-Sha256} is still the ORIGINAL's digest
     * (unchanged); {@code X-Copy-Sha256} is the copy's. 409 for a document that is not a PDF.
     */
    @GetMapping("/{id}/watermarked")
    public ResponseEntity<Resource> watermarked(@PathVariable Long id,
                                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: a watermarked copy names the person it was issued to");
        }
        guard(id, actor, "taking a watermarked copy of a stored document");
        DocumentStoreService.Download dl = documents.watermarkedCopy(id, actor.strip());
        StoredDocument doc = dl.document();
        String name = doc.getFilename().toLowerCase(java.util.Locale.ROOT).endsWith(".pdf")
                ? doc.getFilename().substring(0, doc.getFilename().length() - 4) + "-controlled-copy.pdf"
                : doc.getFilename() + "-controlled-copy.pdf";
        ContentDisposition cd = ContentDisposition.attachment().filename(name).build();
        return ResponseEntity.ok()
                .contentType(MediaType.APPLICATION_PDF)
                .header(HttpHeaders.CONTENT_DISPOSITION, cd.toString())
                .header("X-Document-Sha256", doc.getSha256())
                .header("X-Copy-Sha256", DocumentStoreService.sha256Hex(dl.content()))
                .header("X-Watermark", "APPLIED")
                .contentLength(dl.content().length)
                .body(new ByteArrayResource(dl.content()));
    }

    @GetMapping("/{id}/meta")
    public StoredDocument meta(@PathVariable Long id, @RequestHeader(value = "X-Actor", required = false) String actor) {
        guard(id, actor, "reading a stored document's metadata");
        return documents.metadata(id);
    }

    /**
     * Integrity verification — recomputes the SHA-256 of the stored bytes and compares it to the
     * digest captured at store time. Read-only observation (no audit event, nothing mutated); this
     * is what lets an examiner prove an immutable artifact still holds the bytes that were written.
     */
    @GetMapping("/{id}/verify")
    public DocumentStoreService.Verification verify(@PathVariable Long id,
                                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        guard(id, actor, "verifying a stored document");
        return documents.verify(id);
    }

    @GetMapping
    public List<StoredDocument> list(@RequestParam(required = false) String subjectRef,
                                     @RequestParam(required = false) String subjectType,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (subjectType != null && !subjectType.isBlank()) {
            for (DocumentReadGuard g : guardsFor(subjectType)) g.requireReader(subjectType, actor, "listing stored documents");
        }
        List<StoredDocument> all = documents.list(subjectType, subjectRef);
        if (guards.orderedStream().findAny().isEmpty()) return all;
        // a listing leaves out the guarded documents this reader may not read (never a 403 for the whole list)
        java.util.Map<String, Boolean> readable = new java.util.HashMap<>();
        return all.stream().filter(d -> readable.computeIfAbsent(String.valueOf(d.getSubjectType()),
                t -> guardsFor(t).stream().allMatch(g -> g.mayRead(t, actor)))).toList();
    }

    /**
     * Theme R: a password-protected (AES-256) watermarked copy of a stored PDF. The password is answered ONCE, in this
     * body only (no-store); the file is fetched by the same person from {@code download}. The password never appears
     * in a URL, a header, a log or the audit trail.
     */
    @PostMapping("/{id}/protected-export")
    public ResponseEntity<ProtectedExportService.Prepared> protectedExport(@PathVariable Long id,
            @RequestHeader(value = "X-Actor", required = false) String actor) {
        guard(id, actor, "taking a password-protected export of a stored document");
        ProtectedExportService.Prepared p = protectedExports().prepare(id, actor);
        return ResponseEntity.ok().header(HttpHeaders.CACHE_CONTROL, "no-store")
                .header("Pragma", "no-cache").body(p);
    }

    /** The prepared protected copy — once, to the person who prepared it. */
    @GetMapping("/protected-exports/{exportId}")
    public ResponseEntity<Resource> protectedExportFile(@PathVariable String exportId,
            @RequestHeader(value = "X-Actor", required = false) String actor) {
        ProtectedExportService.Fetched f = protectedExports().fetch(exportId, actor);
        ContentDisposition cd = ContentDisposition.attachment().filename(f.filename()).build();
        return ResponseEntity.ok()
                .contentType(MediaType.APPLICATION_PDF)
                .header(HttpHeaders.CONTENT_DISPOSITION, cd.toString())
                .header(HttpHeaders.CACHE_CONTROL, "no-store")
                .header("X-Document-Sha256", String.valueOf(f.originalSha256()))
                .header("X-Protection", "PASSWORD_AES_256")
                .contentLength(f.content().length)
                .body(new ByteArrayResource(f.content()));
    }

    /**
     * Every guard of the document's subject type admits the reader, or the refusal is thrown. A document that does not
     * exist passes here: the read that follows answers for it exactly as it did before (404, or its own earlier gate).
     */
    private void guard(Long id, String actor, String act) {
        if (guards.orderedStream().findAny().isEmpty()) return;
        StoredDocument doc;
        try {
            doc = documents.metadata(id);
        } catch (ApiException e) {
            return;
        }
        for (DocumentReadGuard g : guardsFor(doc.getSubjectType())) g.requireReader(doc.getSubjectType(), actor, act);
    }

    private List<DocumentReadGuard> guardsFor(String subjectType) {
        if (subjectType == null) return List.of();
        return guards.orderedStream().filter(g -> g.guards(subjectType)).toList();
    }

    private ProtectedExportService protectedExports() {
        if (protectedExports == null) throw ApiException.notFound("Protected exports are not available on this service");
        return protectedExports;
    }
}
