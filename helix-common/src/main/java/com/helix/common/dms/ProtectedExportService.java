package com.helix.common.dms;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import org.apache.pdfbox.Loader;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.encryption.AccessPermission;
import org.apache.pdfbox.pdmodel.encryption.StandardProtectionPolicy;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.io.ByteArrayOutputStream;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * A PASSWORD-PROTECTED copy of a stored PDF (Theme R): the E1 watermarked copy (issued-to, issue time, the original's
 * SHA-256 on every page), then encrypted AES-256 with a fresh random password that opens it.
 *
 * <h2>How the password reaches the requester</h2>
 * <ol>
 *   <li>{@code POST /api/documents/{id}/protected-export} (X-Actor = a person) answers the password ONCE, in the
 *       response body only ({@code Cache-Control: no-store}), with an {@code exportId};</li>
 *   <li>{@code GET /api/documents/protected-exports/{exportId}} (the SAME person) answers the encrypted file once.</li>
 * </ol>
 * The password is never in a URL, a header, the audit trail, a log line or the database: the audit event names the
 * export, the original's and the copy's SHA-256 and who asked. The file and the password travel in two different
 * replies, so a file forwarded on its own does not open. The prepared file is held in memory for
 * {@code helix.dms.protected-export.ttl-seconds} (default 600) — per instance (an open question for a multi-instance
 * deployment) — and is gone after its one download or its expiry. The stored original never changes.
 */
@Service
public class ProtectedExportService {

    private static final SecureRandom RANDOM = new SecureRandom();
    /** No look-alike characters (0/O, 1/l/I). */
    private static final char[] ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789".toCharArray();
    private static final int PASSWORD_LENGTH = 20;
    private static final int MAX_HELD = 200;

    private final DocumentStoreService documents;
    private final AuditService audit;
    private final ObjectProvider<ActorDirectory> directory;
    private final long ttlMillis;
    private final Map<String, Held> held = new ConcurrentHashMap<>();

    private record Held(String requester, Long documentId, String filename, byte[] content, Instant expiresAt) {
    }

    /** What the POST answers: the password, once. */
    public record Prepared(String exportId, Long documentId, String filename, String password, Instant expiresAt,
                           String originalSha256, String copySha256, String encryption, String download,
                           String delivery) {
    }

    public record Fetched(String filename, byte[] content, String originalSha256) {
    }

    public ProtectedExportService(DocumentStoreService documents, AuditService audit,
                                  ObjectProvider<ActorDirectory> directory,
                                  @Value("${helix.dms.protected-export.ttl-seconds:600}") long ttlSeconds) {
        this.documents = documents;
        this.audit = audit;
        this.directory = directory;
        this.ttlMillis = Math.max(30, Math.min(ttlSeconds, 3600)) * 1000L;
    }

    @Transactional
    public Prepared prepare(Long id, String actor) {
        String person = requirePerson(actor, "take a password-protected export");
        sweep();
        if (held.size() >= MAX_HELD) {
            throw ApiException.conflict("PROTECTED_EXPORT_BUSY: " + MAX_HELD + " protected exports are waiting to be "
                    + "downloaded on this instance; try again in a few minutes");
        }
        DocumentStoreService.Download copy = documents.watermarkedCopy(id, person);
        String password = password();
        byte[] encrypted;
        try (PDDocument pdf = Loader.loadPDF(copy.content())) {
            AccessPermission perms = new AccessPermission();
            perms.setCanModify(false);
            perms.setCanAssembleDocument(false);
            perms.setCanExtractForAccessibility(true);
            // The owner password is random and never shown: nobody can lift the restrictions with a known value.
            StandardProtectionPolicy policy = new StandardProtectionPolicy(password() + password(), password, perms);
            policy.setEncryptionKeyLength(256);
            pdf.protect(policy);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            pdf.save(out);
            encrypted = out.toByteArray();
        } catch (Exception e) {
            throw ApiException.conflict("PROTECTED_EXPORT_FAILED: '" + copy.document().getFilename()
                    + "' could not be encrypted (" + e.getClass().getSimpleName() + "); nothing was issued");
        }
        String exportId = "pex_" + token(24);
        Instant expires = Instant.now().plusMillis(ttlMillis);
        String base = copy.document().getFilename();
        String name = (base.toLowerCase(java.util.Locale.ROOT).endsWith(".pdf") ? base.substring(0, base.length() - 4)
                : base) + "-protected.pdf";
        held.put(exportId, new Held(person, copy.document().getId(), name, encrypted, expires));
        String copySha = DocumentStoreService.sha256Hex(encrypted);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("exportId", exportId);
        detail.put("filename", copy.document().getFilename());
        detail.put("originalSha256", String.valueOf(copy.document().getSha256()));
        detail.put("protectedCopySha256", copySha);
        detail.put("encryption", "AES-256");
        detail.put("expiresAt", expires.toString());
        detail.put("passwordDelivery", "RESPONSE_BODY_ONCE");
        audit.human(person, "DOCUMENT_PROTECTED_EXPORT_PREPARED", "StoredDocument", String.valueOf(id),
                "Prepared a password-protected copy of '%s' for %s (the password is not recorded)"
                        .formatted(copy.document().getFilename(), person), detail);
        return new Prepared(exportId, copy.document().getId(), name, password, expires,
                copy.document().getSha256(), copySha, "AES-256",
                "GET /api/documents/protected-exports/" + exportId,
                "The password is shown once, here. It is not stored, logged or sent with the file; keep it apart from "
                        + "the file. The file can be downloaded once, by you, before " + expires + ".");
    }

    @Transactional
    public Fetched fetch(String exportId, String actor) {
        String person = requirePerson(actor, "download a password-protected export");
        sweep();
        Held h = exportId == null ? null : held.get(exportId);
        if (h == null) {
            throw ApiException.notFound("No protected export " + exportId + " is waiting: it was downloaded already, "
                    + "it expired, or it was prepared on another instance. Prepare a new one.");
        }
        if (!h.requester().equals(person)) {
            throw ApiException.forbiddenAutonomy("PROTECTED_EXPORT_NOT_YOURS: this protected export was prepared for "
                    + h.requester() + "; only that person can download it");
        }
        if (!held.remove(exportId, h)) {
            throw ApiException.notFound("Protected export " + exportId + " was downloaded already");
        }
        StoredDocument doc = documents.metadata(h.documentId());
        audit.human(person, "DOCUMENT_PROTECTED_EXPORT_DOWNLOADED", "StoredDocument", String.valueOf(h.documentId()),
                "Downloaded the password-protected copy %s of '%s'".formatted(exportId, doc.getFilename()),
                Map.of("exportId", exportId, "protectedCopySha256", DocumentStoreService.sha256Hex(h.content())));
        return new Fetched(h.filename(), h.content(), doc.getSha256());
    }

    private String requirePerson(String actor, String act) {
        if (ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor is required: a protected export is issued to a named person");
        }
        String a = actor.strip();
        PrincipalKind kind = PrincipalKind.byName(a);
        if (kind == null) {
            ActorDirectory dir = directory.getIfAvailable();
            if (dir != null) kind = dir.principalKind(a);
        }
        if (kind == null) {
            // no directory, or a fail-open outage: the kind is unknown, which is never read as a person
            throw ApiException.forbiddenAutonomy("Only a person may " + act + "; whether " + a + " is a person "
                    + "cannot be established right now (the role directory could not be read)");
        }
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("Only a person may " + act + "; " + a + " is a " + kind
                    + " principal");
        }
        return a;
    }

    private void sweep() {
        Instant now = Instant.now();
        held.entrySet().removeIf(e -> e.getValue().expiresAt().isBefore(now));
    }

    private static String password() {
        StringBuilder sb = new StringBuilder(PASSWORD_LENGTH);
        for (int i = 0; i < PASSWORD_LENGTH; i++) sb.append(ALPHABET[RANDOM.nextInt(ALPHABET.length)]);
        return sb.toString();
    }

    private static String token(int bytes) {
        byte[] b = new byte[bytes];
        RANDOM.nextBytes(b);
        return java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(b);
    }
}
