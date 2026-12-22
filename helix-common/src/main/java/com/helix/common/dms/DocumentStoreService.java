package com.helix.common.dms;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.security.MessageDigest;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * The governed DMS lane. {@link #store} computes the content SHA-256, hands the bytes to the
 * active {@link DocumentStore} backend under a fresh opaque key, persists the searchable
 * {@link StoredDocument} metadata, and stamps a {@code DOCUMENT_STORED} HUMAN audit event.
 * {@link #retrieve} reads the bytes back through the same backend and stamps
 * {@code DOCUMENT_RETRIEVED}. There is no figure computation here — a document store is
 * deterministic byte storage, additive to the credit lifecycle.
 *
 * <p>Audit writes join the caller's transaction (SQLite single-writer), so the store/retrieve
 * methods are read-write transactions rather than {@code readOnly}.</p>
 */
@Service
public class DocumentStoreService {

    private static final Logger log = LoggerFactory.getLogger(DocumentStoreService.class);

    private final StoredDocumentRepository repo;
    private final DocumentStore store;
    private final AuditService audit;
    private final org.springframework.beans.factory.ObjectProvider<com.helix.common.dms.integrity.DocumentIntegrityService> integrity;

    public DocumentStoreService(StoredDocumentRepository repo, DocumentStore store, AuditService audit,
                                org.springframework.beans.factory.ObjectProvider<com.helix.common.dms.integrity.DocumentIntegrityService> integrity) {
        this.repo = repo;
        this.store = store;
        this.audit = audit;
        this.integrity = integrity;
    }

    /** Bytes + resolved metadata returned from a download. */
    public record Download(StoredDocument document, byte[] content) {
    }

    @Transactional
    public StoredDocument store(String subjectType, String subjectRef, String filename, String contentType,
                                byte[] content, String actor) {
        return store(subjectType, subjectRef, filename, contentType, content, actor, false);
    }

    /**
     * Theme I: {@link #store} for a document a SERVICE principal delivers (a channel's application intake, acting as the
     * registered API client {@code principal}). Byte-identical storage, scan and checks; the only difference is the trail:
     * {@code DOCUMENT_STORED} is stamped SYSTEM under the principal's name, never HUMAN — no person in the bank uploaded it.
     */
    @Transactional
    public StoredDocument storeAsService(String subjectType, String subjectRef, String filename, String contentType,
                                         byte[] content, String principal) {
        if (principal == null || principal.isBlank()) {
            throw ApiException.badRequest("the delivering service principal is required");
        }
        return store(subjectType, subjectRef, filename, contentType, content, principal.strip(), true);
    }

    private StoredDocument store(String subjectType, String subjectRef, String filename, String contentType,
                                 byte[] content, String actor, boolean asService) {
        if (content == null || content.length == 0) {
            throw ApiException.badRequest("Document content is empty");
        }
        if (filename == null || filename.isBlank()) {
            throw ApiException.badRequest("filename is required");
        }
        String ct = contentType == null || contentType.isBlank() ? "application/octet-stream" : contentType;
        String sha = sha256Hex(content);
        String storageKey = UUID.randomUUID().toString().replace("-", "");

        DocumentStore.PutResult put = store.put(storageKey, content, ct);

        StoredDocument doc = new StoredDocument();
        doc.setSubjectType(subjectType);
        doc.setSubjectRef(subjectRef);
        doc.setFilename(filename);
        doc.setContentType(ct);
        doc.setSizeBytes(content.length);
        doc.setSha256(sha);
        doc.setStorageBackend(store.backend());
        doc.setStorageKey(storageKey);
        doc.setStorageLocation(put.location());
        doc.setProviderRef(put.providerRef());
        doc.setUploadedBy(actor);
        StoredDocument saved = repo.save(doc);

        String storedSummary = "Stored '%s' (%d bytes) for %s via %s".formatted(filename, content.length,
                subjectRef == null ? "(unlinked)" : subjectRef, store.backend());
        Map<String, Object> storedDetail = Map.of("filename", filename, "contentType", ct, "sizeBytes", content.length,
                "sha256", sha, "backend", store.backend(),
                "subjectType", String.valueOf(subjectType), "subjectRef", String.valueOf(subjectRef));
        if (asService) {
            audit.system(actor, "DOCUMENT_STORED", "StoredDocument", String.valueOf(saved.getId()), storedSummary,
                    storedDetail);
        } else {
            audit.human(actor == null ? "system" : actor, "DOCUMENT_STORED", "StoredDocument",
                    String.valueOf(saved.getId()), storedSummary, storedDetail);
        }

        // E1: every stored document is scanned and checked in the same transaction (advisory findings; a matched
        // malware signature — or an unscanned file under the fail-closed setting — quarantines it). The stored
        // bytes and their sha256 are never changed by it.
        com.helix.common.dms.integrity.DocumentIntegrityService checks = integrity == null ? null : integrity.getIfAvailable();
        if (checks != null) {
            checks.check(saved, content);
        }
        return saved;
    }

    /**
     * Why this stored document must not be served (E1: quarantined by the malware scan, or rejected on integrity
     * review), or null when it may be. A caller about to read the bytes for their content (text extraction,
     * classification, an upload to another system) asks this first.
     */
    @Transactional(readOnly = true)
    public String notServedBecause(Long id) {
        com.helix.common.dms.integrity.DocumentIntegrityService checks = integrity == null ? null : integrity.getIfAvailable();
        return checks == null ? null : checks.refusalFor(id);
    }

    private void assertServable(Long id) {
        String why = notServedBecause(id);
        if (why != null) {
            throw ApiException.conflict(why);
        }
    }

    @Transactional
    public Download retrieve(Long id, String actor) {
        StoredDocument doc = repo.findById(id)
                .orElseThrow(() -> ApiException.notFound("No document: " + id));
        assertServable(id);
        byte[] content = store.get(doc.getStorageKey());
        audit.human(actor == null ? "system" : actor, "DOCUMENT_RETRIEVED", "StoredDocument",
                String.valueOf(doc.getId()),
                "Retrieved '%s' (%d bytes) via %s".formatted(doc.getFilename(), doc.getSizeBytes(),
                        doc.getStorageBackend()),
                Map.of("filename", doc.getFilename(), "backend", doc.getStorageBackend(),
                        "sha256", doc.getSha256(), "subjectRef", String.valueOf(doc.getSubjectRef())));
        return new Download(doc, content);
    }

    /**
     * Reads the bytes back WITHOUT stamping a {@code DOCUMENT_RETRIEVED} audit event. For
     * in-process composition only — a caller that is already stamping its own governed event
     * (e.g. serving one immutable version out of a document version chain) would otherwise
     * double-audit the same read. Every externally-reachable download still goes through
     * {@link #retrieve(Long, String)}.
     */
    @Transactional(readOnly = true)
    public Download retrieveInternal(Long id) {
        StoredDocument doc = repo.findById(id)
                .orElseThrow(() -> ApiException.notFound("No document: " + id));
        assertServable(id);
        return new Download(doc, store.get(doc.getStorageKey()));
    }

    /**
     * A WATERMARKED COPY of a stored PDF (E1): every page carries who uploaded it and when, the reference it belongs
     * to, the document number, who this copy was issued to and when, and the original's SHA-256. The stored
     * original is not touched (its sha256 still verifies). Refused 409 for a document that is not a PDF, one the
     * integrity gate does not serve, or a PDF that cannot be watermarked — never the original in its place.
     */
    @Transactional
    public Download watermarkedCopy(Long id, String actor) {
        StoredDocument doc = repo.findById(id)
                .orElseThrow(() -> ApiException.notFound("No document: " + id));
        assertServable(id);
        byte[] original = store.get(doc.getStorageKey());
        if (!DocumentText.isPdf(doc.getFilename(), doc.getContentType(), original)) {
            throw ApiException.conflict("WATERMARK_NOT_APPLICABLE: '" + doc.getFilename() + "' is " + doc.getContentType()
                    + ", not a PDF; download the original instead");
        }
        java.time.Instant now = java.time.Instant.now();
        String sha = doc.getSha256();
        java.util.List<String> lines = java.util.List.of(
                "Uploaded by " + doc.getUploadedBy() + " on " + doc.getCreatedAt() + " | Ref "
                        + (doc.getSubjectRef() == null ? "(unlinked)" : doc.getSubjectRef()) + " | Document #" + doc.getId(),
                "Copy issued to " + (actor == null ? "unknown" : actor) + " at " + now + " | Original SHA-256 "
                        + (sha == null ? "?" : sha.substring(0, Math.min(16, sha.length()))) + "...");
        byte[] copy;
        try {
            copy = com.helix.common.dms.integrity.PdfWatermarker.watermark(original, lines);
        } catch (Exception e) {
            throw ApiException.conflict("WATERMARK_FAILED: '" + doc.getFilename() + "' could not be watermarked ("
                    + e.getMessage() + "); the original was not served in its place");
        }
        audit.human(actor == null ? "system" : actor, "DOCUMENT_WATERMARKED_COPY_ISSUED", "StoredDocument",
                String.valueOf(doc.getId()),
                "Issued a watermarked copy of '%s' (%d bytes; original unchanged)".formatted(doc.getFilename(), copy.length),
                Map.of("filename", doc.getFilename(), "originalSha256", String.valueOf(sha),
                        "copySha256", sha256Hex(copy), "uploadedBy", String.valueOf(doc.getUploadedBy()),
                        "subjectRef", String.valueOf(doc.getSubjectRef())));
        return new Download(doc, copy);
    }

    /**
     * Integrity check: re-reads the stored bytes and recomputes their SHA-256 against the digest
     * captured at store time. This is what makes an append-only artifact chain provable — an
     * immutable version can be shown to still hold exactly the bytes that were written. Read-only
     * and audit-free (a verification is an observation, not a retrieval).
     *
     * <p>Bytes that cannot be read back (deleted, never restored, backend unreachable) are an
     * OBSERVATION too: {@code intact=false}, {@code sha256Actual=null}, size 0 — never an exception.
     * A throw here used to reach a caller inside its own read-only transaction (document version
     * reads) and mark it rollback-only, turning "these bytes are gone" into a 500. Nothing is
     * written, so no exception from here needs to roll anything back ({@code noRollbackFor}).</p>
     */
    @Transactional(readOnly = true, noRollbackFor = RuntimeException.class)
    public Verification verify(Long id) {
        StoredDocument doc = repo.findById(id)
                .orElseThrow(() -> ApiException.notFound("No document: " + id));
        byte[] content;
        try {
            content = store.get(doc.getStorageKey());
        } catch (RuntimeException e) {
            log.warn("verify: stored bytes for document {} are unreadable ({})", id, e.getMessage());
            content = null;
        }
        String actual = content == null ? null : sha256Hex(content);
        long size = content == null ? 0L : content.length;
        boolean intact = doc.getSha256() != null && doc.getSha256().equals(actual) && size == doc.getSizeBytes();
        return new Verification(doc.getId(), doc.getFilename(), doc.getStorageBackend(),
                doc.getSha256(), actual, doc.getSizeBytes(), size, intact);
    }

    /** Outcome of an integrity verification: expected vs recomputed digest / size. */
    public record Verification(Long id, String filename, String backend,
                               String sha256Expected, String sha256Actual,
                               long sizeBytesExpected, long sizeBytesActual, boolean intact) {
    }

    @Transactional(readOnly = true)
    public StoredDocument metadata(Long id) {
        return repo.findById(id).orElseThrow(() -> ApiException.notFound("No document: " + id));
    }

    @Transactional(readOnly = true)
    public List<StoredDocument> list(String subjectType, String subjectRef) {
        if (subjectRef != null && !subjectRef.isBlank()) {
            return (subjectType != null && !subjectType.isBlank())
                    ? repo.findBySubjectTypeAndSubjectRefOrderByIdDesc(subjectType, subjectRef)
                    : repo.findBySubjectRefOrderByIdDesc(subjectRef);
        }
        return repo.findTop200ByOrderByIdDesc();
    }

    static String sha256Hex(byte[] content) {
        try {
            byte[] d = MessageDigest.getInstance("SHA-256").digest(content);
            StringBuilder sb = new StringBuilder(d.length * 2);
            for (byte b : d) sb.append(Character.forDigit((b >> 4) & 0xf, 16)).append(Character.forDigit(b & 0xf, 16));
            return sb.toString();
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }
}
