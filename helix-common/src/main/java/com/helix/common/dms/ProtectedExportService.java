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
 *
 * <h2>What one instance holds (e-security #5)</h2>
 * Every prepared copy waits in this instance's heap until it is downloaded or expires, so the store is bounded four
 * ways, each refused 409 with one plain sentence and nothing prepared:
 * <ul>
 *   <li>{@code helix.dms.protected-export.max-pending-per-person} (default {@value #DEFAULT_PER_PERSON}, 1–50): copies
 *       ONE person may have waiting ({@code PROTECTED_EXPORT_LIMIT}). Preparing the same document again REPLACES that
 *       person's earlier waiting copy of it (the earlier export id then answers 404) rather than adding one;</li>
 *   <li>{@code helix.dms.protected-export.max-pending} (default {@value #DEFAULT_MAX_PENDING}, 1–10000): copies waiting
 *       on the instance, whoever asked ({@code PROTECTED_EXPORT_BUSY});</li>
 *   <li>{@code helix.dms.protected-export.max-held-bytes} (default {@value #DEFAULT_MAX_HELD_BYTES} bytes = 128 MiB, at
 *       least 1 MiB): the encrypted bytes waiting on the instance, together ({@code PROTECTED_EXPORT_BUSY});</li>
 *   <li>{@code helix.dms.protected-export.max-document-bytes} (default {@value #DEFAULT_MAX_DOCUMENT_BYTES} bytes =
 *       25 MiB, at least 64 KiB and never above the held-bytes budget): the stored PDF, checked before any work, and
 *       the encrypted copy, checked again before it is held ({@code PROTECTED_EXPORT_TOO_LARGE}).</li>
 * </ul>
 * The checks, the replacement and the insert are one atomic step under this instance's lock (the store is this JVM's
 * memory, so an in-JVM lock is its whole scope), and the replaced copy is dropped only once every check has passed: a
 * refused request leaves the person's earlier waiting copy (whose password they already hold) exactly as it was. A
 * quick pre-check of the caps runs first — the byte budget against the STORED size, which the encrypted copy is
 * close to — so a request that would be refused does not watermark and encrypt up to the document limit first; the
 * authoritative check is the one made with the encrypted copy's own size.
 */
@Service
public class ProtectedExportService {

    private static final SecureRandom RANDOM = new SecureRandom();
    /** No look-alike characters (0/O, 1/l/I). */
    private static final char[] ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789".toCharArray();
    private static final int PASSWORD_LENGTH = 20;
    static final int DEFAULT_PER_PERSON = 3;
    static final int DEFAULT_MAX_PENDING = 200;
    static final long DEFAULT_MAX_HELD_BYTES = 134_217_728L;      // 128 MiB
    static final long DEFAULT_MAX_DOCUMENT_BYTES = 26_214_400L;   // 25 MiB
    private static final long MIB = 1_048_576L;

    private final DocumentStoreService documents;
    private final AuditService audit;
    private final ObjectProvider<ActorDirectory> directory;
    private final long ttlMillis;
    private final int maxPerPerson;
    private final int maxPending;
    private final long maxHeldBytes;
    private final long maxDocumentBytes;
    /** Guards every change to {@link #held} together with the caps it must respect (see the class comment). */
    private final Object lock = new Object();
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
                                  @Value("${helix.dms.protected-export.ttl-seconds:600}") long ttlSeconds,
                                  @Value("${helix.dms.protected-export.max-pending-per-person:" + DEFAULT_PER_PERSON + "}") int perPerson,
                                  @Value("${helix.dms.protected-export.max-pending:" + DEFAULT_MAX_PENDING + "}") int pending,
                                  @Value("${helix.dms.protected-export.max-held-bytes:" + DEFAULT_MAX_HELD_BYTES + "}") long heldBytes,
                                  @Value("${helix.dms.protected-export.max-document-bytes:" + DEFAULT_MAX_DOCUMENT_BYTES + "}") long documentBytes) {
        this.documents = documents;
        this.audit = audit;
        this.directory = directory;
        this.ttlMillis = Math.max(30, Math.min(ttlSeconds, 3600)) * 1000L;
        this.maxPerPerson = (int) clamp(perPerson, 1, 50);
        this.maxPending = (int) clamp(pending, 1, 10_000);
        this.maxHeldBytes = Math.max(MIB, heldBytes);
        this.maxDocumentBytes = clamp(documentBytes, 65_536, this.maxHeldBytes);
    }

    private static long clamp(long v, long lo, long hi) {
        return Math.max(lo, Math.min(v, hi));
    }

    @Transactional
    public Prepared prepare(Long id, String actor) {
        String person = requirePerson(actor, "take a password-protected export");
        StoredDocument original = documents.metadata(id);
        if (original.getSizeBytes() > maxDocumentBytes) {
            throw tooLarge(original.getFilename(), original.getSizeBytes(), "is");
        }
        // A quick look first, so a refused request does not watermark and encrypt a copy it could not hold (the byte
        // budget against the stored size); the authoritative check is repeated atomically with the insert below.
        synchronized (lock) {
            sweep();
            refuseOverCaps(person, original.getId(), Math.max(0L, original.getSizeBytes()), true);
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
        if (encrypted.length > maxDocumentBytes) {
            throw tooLarge(copy.document().getFilename(), encrypted.length, "would be, once watermarked and encrypted,");
        }
        String replaced;
        synchronized (lock) {
            sweep();
            // Every cap first (the copy being replaced is not counted against them), and only then the same person's
            // earlier waiting copy of the same document is replaced, never added to: a refusal here drops nothing.
            refuseOverCaps(person, copy.document().getId(), encrypted.length, false);
            replaced = null;
            for (Map.Entry<String, Held> e : held.entrySet()) {
                if (e.getValue().requester().equals(person) && e.getValue().documentId().equals(copy.document().getId())) {
                    replaced = e.getKey();
                }
            }
            if (replaced != null) held.remove(replaced);
            held.put(exportId, new Held(person, copy.document().getId(), name, encrypted, expires));
        }
        String copySha = DocumentStoreService.sha256Hex(encrypted);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("exportId", exportId);
        detail.put("filename", copy.document().getFilename());
        detail.put("originalSha256", String.valueOf(copy.document().getSha256()));
        detail.put("protectedCopySha256", copySha);
        detail.put("encryption", "AES-256");
        detail.put("expiresAt", expires.toString());
        detail.put("passwordDelivery", "RESPONSE_BODY_ONCE");
        if (replaced != null) detail.put("replacedExportId", replaced);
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
        synchronized (lock) {
            sweep();
        }
        Held h = exportId == null ? null : held.get(exportId);
        if (h == null) {
            throw ApiException.notFound("No protected export " + exportId + " is waiting: it was downloaded already, "
                    + "it expired, it was replaced by a newer copy of the same document, or it was prepared on another "
                    + "instance. Prepare a new one.");
        }
        if (!h.requester().equals(person)) {
            throw ApiException.forbiddenAutonomy("PROTECTED_EXPORT_NOT_YOURS: this protected export was prepared for "
                    + h.requester() + "; only that person can download it");
        }
        boolean removed;
        synchronized (lock) {
            removed = held.remove(exportId, h);
        }
        if (!removed) {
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

    /** Drops expired copies. Call it holding {@link #lock}. */
    private void sweep() {
        Instant now = Instant.now();
        held.entrySet().removeIf(e -> e.getValue().expiresAt().isBefore(now));
    }

    /**
     * 409 when holding one more copy of {@code documentId} for {@code person} ({@code addBytes} bytes: the encrypted
     * copy's, or the stored size as the pre-check's {@code estimate}) would pass a cap. A waiting copy of the same
     * document by the same person does not count: it would be replaced. Removes nothing. Call it holding {@link #lock}.
     */
    private void refuseOverCaps(String person, Long documentId, long addBytes, boolean estimate) {
        int mine = 0;
        int all = 0;
        long bytes = 0;
        for (Held h : held.values()) {
            boolean replacedByThis = h.requester().equals(person) && h.documentId().equals(documentId);
            if (replacedByThis) continue;
            all++;
            bytes += h.content().length;
            if (h.requester().equals(person)) mine++;
        }
        if (mine >= maxPerPerson) {
            throw ApiException.conflict("PROTECTED_EXPORT_LIMIT: you already have " + mine + " protected export"
                    + (mine == 1 ? "" : "s") + " waiting to be downloaded, the most one person may have at a time; "
                    + "download one or let it expire, then try again.");
        }
        if (all >= maxPending) {
            throw ApiException.conflict("PROTECTED_EXPORT_BUSY: " + all + " protected exports are waiting to be "
                    + "downloaded on this instance, the most it holds at a time; try again in a few minutes.");
        }
        if (addBytes > 0 && bytes + addBytes > maxHeldBytes) {
            throw ApiException.conflict("PROTECTED_EXPORT_BUSY: the protected exports waiting on this instance already "
                    + "hold " + mib(bytes) + " of the " + mib(maxHeldBytes) + " it may hold, and this copy needs "
                    + (estimate ? "about " : "") + mib(addBytes) + "; try again in a few minutes.");
        }
    }

    private ApiException tooLarge(String filename, long size, String verb) {
        return ApiException.conflict("PROTECTED_EXPORT_TOO_LARGE: '" + filename + "' " + verb + " " + mib(size)
                + ", above the " + mib(maxDocumentBytes) + " a protected export may hold; download the watermarked "
                + "copy instead, or ask an administrator to raise helix.dms.protected-export.max-document-bytes.");
    }

    private static String mib(long bytes) {
        return String.format(java.util.Locale.ROOT, "%.1f MB", bytes / (double) MIB);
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
