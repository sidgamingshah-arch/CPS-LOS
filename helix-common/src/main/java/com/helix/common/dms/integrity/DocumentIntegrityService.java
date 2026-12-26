package com.helix.common.dms.integrity;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentText;
import com.helix.common.dms.StoredDocument;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.InProcessRoles;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.security.StepUpGuard;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.function.Predicate;
import java.util.stream.Collectors;

/**
 * Document integrity (E1), on every document the governed DMS stores — origination's deal and collateral
 * documents, counterparty documents, generated documents, portal uploads: the one store every service shares.
 *
 * <ol>
 *   <li><b>Malware scan</b> ({@link MalwareScanService}): the built-in signature check always, the configured
 *       scanner after it. INFECTED quarantines the document (never served); NOT_SCANNED is never "clean" and, under
 *       {@code helix.dms.scan.fail-closed} (default), quarantines it too until a person accepts the risk.</li>
 *   <li><b>Tamper indicators</b> ({@link PdfForensics}, PDFs; {@link ImageForensics}, JPEG / PNG): incremental updates, text added by an update or
 *       typed over a white-out, page images behind text layers, metadata mismatches, active content; for an image,
 *       editor software, capture / modification dates, data after the image end the file does not declare, PNG CRC
 *       and chunk-order anomalies and a declared type that names another format (chosen by the bytes' magic; an
 *       image whose bytes carry the PDF magic in their first 1024 bytes, or that is declared a PDF, is read by
 *       PdfForensics too, and where PDFBox reads at least one page of it or PdfForensics finds PDF structure is
 *       checked as a PDF as well, {@code IMG_EMBEDDED_PDF}).</li>
 *   <li><b>CA-certificate verification</b> ({@link CertificateCheck}): the UDIN, and the provider's answer — NOT
 *       VERIFIED when there is no provider.</li>
 *   <li><b>Validity / expiry</b> ({@link ValidityCheck}, the governed {@code DOCUMENT_VALIDITY_RULE} master).</li>
 * </ol>
 *
 * <p>Every result is an ADVISORY finding with evidence, stamped {@code audit.engine} (the checks are deterministic
 * code, not a person and not a model). Nothing here alters the stored bytes, a figure or a status; no finding but a
 * quarantine changes what the platform does with the document. A named person — never the uploader — dispositions a
 * finding: accept it with a reason, or reject the document (then never served again).</p>
 */
@Service
public class DocumentIntegrityService {

    private static final Logger log = LoggerFactory.getLogger(DocumentIntegrityService.class);

    /** How much of a document's text the checks read. */
    static final int TEXT_CAP = 200_000;

    private final DocumentIntegrityReportRepository reports;
    private final DocumentIntegrityFindingRepository findings;
    private final MalwareScanService scanner;
    private final CertificateCheck certificates;
    private final ValidityCheck validity;
    private final AuditService audit;
    private final ObjectProvider<ActorDirectory> directory;
    /** config-service's in-process roles + LOGIN_POLICY: its step-up read where there is no directory. */
    private final ObjectProvider<InProcessRoles> inProcess;
    private final TransactionTemplate tx;
    private final com.helix.common.dms.StoredDocumentRepository stored;

    public DocumentIntegrityService(DocumentIntegrityReportRepository reports, DocumentIntegrityFindingRepository findings,
                                    MalwareScanService scanner, CertificateCheck certificates, ValidityCheck validity,
                                    AuditService audit, ObjectProvider<ActorDirectory> directory,
                                    ObjectProvider<InProcessRoles> inProcess,
                                    PlatformTransactionManager txm, com.helix.common.dms.StoredDocumentRepository stored) {
        this.inProcess = inProcess;
        this.tx = new TransactionTemplate(txm);
        this.stored = stored;
        this.reports = reports;
        this.findings = findings;
        this.scanner = scanner;
        this.certificates = certificates;
        this.validity = validity;
        this.audit = audit;
        this.directory = directory;
    }

    // ------------------------------------------------------------------ the check (at store time)

    /**
     * Scan and check one just-stored document, in the store's own transaction. Never throws for a check that could
     * not run: it is recorded as such. Returns the persisted report.
     */
    @Transactional
    public DocumentIntegrityReport check(StoredDocument doc, byte[] content) {
        MalwareScanner.Result scan = scanner.scan(content, doc.getFilename());
        List<IntegrityFindingDraft> drafts = new ArrayList<>();
        Map<String, Object> checks = new LinkedHashMap<>();
        Map<String, Object> scanCheck = new LinkedHashMap<>();
        scanCheck.put("provider", scan.provider());
        scanCheck.put("label", scan.label());
        scanCheck.put("status", scan.status().name());
        scanCheck.put("failClosed", scanner.failClosed());
        checks.put("malware", scanCheck);

        boolean quarantine = false;
        switch (scan.status()) {
            case INFECTED -> {
                quarantine = true;
                Map<String, Object> ev = new LinkedHashMap<>();
                ev.put("signature", scan.signature());
                ev.put("scanner", scan.label());
                ev.put("detail", scan.detail());
                ev.put("sha256", doc.getSha256());
                drafts.add(new IntegrityFindingDraft("MALWARE", "MALWARE_SIGNATURE_MATCHED", "HIGH",
                        "Malware signature matched (" + scan.signature() + "): the document is quarantined and is not served",
                        ev, true));
            }
            case NOT_SCANNED -> {
                quarantine = scanner.failClosed();
                Map<String, Object> ev = new LinkedHashMap<>();
                ev.put("scanner", scan.label());
                ev.put("reason", scan.detail());
                ev.put("failClosed", scanner.failClosed());
                drafts.add(new IntegrityFindingDraft("MALWARE", "NOT_SCANNED", quarantine ? "HIGH" : "WARN",
                        "The document could not be scanned for malware (" + scan.detail() + ")"
                                + (quarantine ? " — quarantined until a person accepts the risk or rejects it" : " — it is NOT certified clean"),
                        ev, quarantine));
            }
            default -> {
                // CLEAN (a real engine) or NO_KNOWN_SIGNATURE (the built-in check only): no finding; the chip says which.
            }
        }

        String textMethod = null;
        String textNote = null;
        Map<String, Object> read = null;
        if (scan.status() == MalwareScanner.Status.INFECTED) {
            checks.put("tamper", "NOT_RUN — the document is quarantined");
            checks.put("certificate", "NOT_RUN — the document is quarantined");
            checks.put("validity", "NOT_RUN — the document is quarantined");
        } else {
            try {
                // read once, before the arms: the image arm asks whether PDFBox read these bytes as a PDF
                DocumentText.Pages pages = DocumentText.pages(doc.getFilename(), doc.getContentType(), content, TEXT_CAP);
                // U5 lane f: the bytes' magic decides first — a JPEG / PNG is read as an image whatever it is declared
                ImageForensics.Format img = ImageForensics.detect(content);
                if (img != null) {
                    // bytes the platform may read as a PDF (DocumentText.isPdf: %PDF- in the first 1024 bytes, or
                    // declared a PDF — PDFBox loads a declared PDF leniently, header or none) are checked by
                    // PdfForensics too; its findings count where PDFBox read the bytes as a PDF (a page of text, or
                    // a scanned page) or PdfForensics found PDF structure (pdfStructure) — decided before the image
                    // walk, whose budget measures the pdf key
                    Map<String, Object> extra = new LinkedHashMap<>();
                    PdfForensics.Report p = null;
                    if (DocumentText.isPdf(doc.getFilename(), doc.getContentType(), content)) {
                        PdfForensics.Report probe = PdfForensics.analyse(content);
                        if (pdfboxRead(pages) || pdfStructure(probe, content)) {
                            p = probe;
                            extra.put("pdf", Map.of("coverage", p.coverage()));
                        }
                    }
                    ImageForensics.Report f = ImageForensics.analyse(content, doc.getFilename(), doc.getContentType(), extra);
                    drafts.addAll(f.findings());
                    if (p != null) {
                        drafts.addAll(p.findings());
                        drafts.add(IntegrityFindingDraft.of("TAMPER", "IMG_EMBEDDED_PDF", "WARN",
                                "The image also carries a PDF the platform reads as one: it was checked as both",
                                new LinkedHashMap<>(Map.of("imageFormat", img.name(), "pdfCoverage", p.coverage()))));
                    }
                    Map<String, Object> t = new LinkedHashMap<>();
                    t.put("coverage", f.coverage());
                    t.put("summary", f.summary());
                    t.putAll(extra);
                    checks.put("tamper", t);
                } else if (DocumentText.isPdf(doc.getFilename(), doc.getContentType(), content)) {
                    PdfForensics.Report f = PdfForensics.analyse(content);
                    drafts.addAll(f.findings());
                    Map<String, Object> t = new LinkedHashMap<>();
                    t.put("coverage", f.coverage());
                    t.put("summary", f.summary());
                    checks.put("tamper", t);
                } else {
                    checks.put("tamper", "NOT_APPLICABLE — the tamper indicators read PDF, JPEG and PNG structure; this is "
                            + (doc.getContentType() == null ? "not a PDF or a JPEG / PNG image" : doc.getContentType()));
                }
                textMethod = pages.method();
                textNote = pages.note();
                String text = pages.hasText() ? pages.joined() : null;
                if (text == null) {
                    checks.put("certificate", "NOT_ASSESSABLE — no readable text (" + (pages.note() == null ? pages.method() : pages.note()) + ")");
                } else {
                    drafts.addAll(certificates.check(text));
                    checks.put("certificate", certificates.describe());
                }
                read = validity.read(doc.getFilename(), text);
                if (read.isEmpty()) {
                    checks.put("validity", "NOT_APPLICABLE — not a document kind the DOCUMENT_VALIDITY_RULE master governs");
                } else {
                    checks.put("validity", Map.of("kind", read.get("kind"), "rule", String.valueOf(read.get("ruleSource"))));
                    IntegrityFindingDraft gap = validity.evaluate(read, today());
                    if (gap != null) drafts.add(gap);
                }
            } catch (RuntimeException e) {
                log.warn("integrity checks incomplete for document {}: {}", doc.getId(), e.getMessage());
                drafts.add(IntegrityFindingDraft.of("CHECK", "INTEGRITY_CHECK_INCOMPLETE", "INFO",
                        "The integrity checks did not all run on this document", Map.of("reason", String.valueOf(e.getMessage()))));
            }
        }

        DocumentIntegrityReport r = new DocumentIntegrityReport();
        r.setStoredDocumentId(doc.getId());
        r.setSubjectType(doc.getSubjectType());
        r.setSubjectRef(doc.getSubjectRef());
        r.setFilename(doc.getFilename());
        r.setSha256(doc.getSha256());
        r.setUploadedBy(doc.getUploadedBy());
        r.setScanStatus(scan.status().name());
        r.setScanProvider(scan.provider());
        r.setScanLabel(cut(scan.label(), 300));
        r.setScanSignature(cut(scan.signature(), 160));
        r.setScanDetail(cut(scan.detail(), 400));
        r.setDocumentKind(read == null || read.get("kind") == null ? null : String.valueOf(read.get("kind")));
        r.setValidity(read == null || read.isEmpty() ? null : read);
        r.setChecks(checks);
        r.setTextMethod(textMethod);
        r.setTextNote(cut(textNote, 300));
        r.setAdvisory(true);
        r.setCheckedAt(Instant.now());
        r.setStatus("NO_FINDINGS");
        DocumentIntegrityReport saved = reports.save(r);

        List<DocumentIntegrityFinding> rows = new ArrayList<>();
        for (IntegrityFindingDraft d : drafts) {
            DocumentIntegrityFinding f = new DocumentIntegrityFinding();
            f.setReportId(saved.getId());
            f.setStoredDocumentId(doc.getId());
            f.setCategory(d.category());
            f.setCode(d.code());
            f.setSeverity(d.severity());
            f.setTitle(cut(d.title(), 400));
            f.setEvidence(d.evidence());
            f.setBlocking(d.blocking());
            f.setAdvisory(true);
            f.setStatus("INFO".equals(d.severity()) && !d.blocking() ? "NOTED" : "OPEN");
            rows.add(findings.save(f));
        }
        refresh(saved, rows);
        reports.save(saved);

        Map<String, Object> scanDetail = new LinkedHashMap<>();
        scanDetail.put("filename", doc.getFilename());
        scanDetail.put("sha256", doc.getSha256());
        scanDetail.put("scanStatus", scan.status().name());
        scanDetail.put("provider", scan.provider());
        scanDetail.put("label", scan.label());
        if (scan.signature() != null) scanDetail.put("signature", scan.signature());
        if (scan.detail() != null) scanDetail.put("detail", scan.detail());
        scanDetail.put("quarantined", quarantine);
        scanDetail.put("subjectRef", String.valueOf(doc.getSubjectRef()));
        audit.engine("DOCUMENT_SCANNED", "StoredDocument", String.valueOf(doc.getId()),
                "Malware scan of '%s': %s (%s)%s".formatted(doc.getFilename(), scan.status(), scan.provider(),
                        quarantine ? " — quarantined" : ""), scanDetail);
        Map<String, Object> checkDetail = new LinkedHashMap<>();
        checkDetail.put("advisory", true);
        checkDetail.put("status", saved.getStatus());
        checkDetail.put("findings", rows.stream().map(DocumentIntegrityFinding::getCode).toList());
        checkDetail.put("documentKind", saved.getDocumentKind());
        checkDetail.put("subjectRef", String.valueOf(doc.getSubjectRef()));
        audit.engine("DOCUMENT_INTEGRITY_CHECKED", "StoredDocument", String.valueOf(doc.getId()),
                "Integrity checks on '%s': %d finding(s), status %s".formatted(doc.getFilename(), rows.size(), saved.getStatus()),
                checkDetail);
        return saved;
    }

    /** Recompute the report's counts and status from its findings. */
    private static void refresh(DocumentIntegrityReport r, List<DocumentIntegrityFinding> rows) {
        r.setFindingCount(rows.size());
        int open = (int) rows.stream().filter(f -> "OPEN".equals(f.getStatus())).count();
        r.setOpenCount(open);
        if (r.getRejectedBy() != null) {
            r.setStatus("REJECTED");
        } else if (rows.stream().anyMatch(f -> f.isBlocking() && "OPEN".equals(f.getStatus()))) {
            r.setStatus("QUARANTINED");
        } else if (open > 0) {
            r.setStatus("FINDINGS_OPEN");
        } else if (rows.stream().anyMatch(f -> "ACCEPTED".equals(f.getStatus()))) {
            r.setStatus("REVIEWED");
        } else if (!rows.isEmpty()) {
            r.setStatus("NOTES_ONLY");
        } else {
            r.setStatus("NO_FINDINGS");
        }
    }

    private static LocalDate today() {
        return LocalDate.now(ZoneOffset.UTC);
    }

    // ------------------------------------------------------------------ reads

    /** The report of one stored document with its findings; a document stored before E1 reads NOT_CHECKED. */
    @Transactional(readOnly = true)
    public Map<String, Object> view(Long storedDocumentId) {
        DocumentIntegrityReport r = reports.findByStoredDocumentId(storedDocumentId).orElse(null);
        if (r == null) {
            if (!stored.existsById(storedDocumentId)) {
                throw ApiException.notFound("No document: " + storedDocumentId);
            }
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("storedDocumentId", storedDocumentId);
            m.put("status", "NOT_CHECKED");
            m.put("servable", true);
            m.put("note", "Stored before the integrity checks existed (or outside the DMS): not scanned, not checked — never read as clean");
            m.put("findings", List.of());
            return m;
        }
        return view(r, findings.findByReportIdOrderByIdAsc(r.getId()));
    }

    /** The reports of a subject's documents (newest first), each with its findings. */
    @Transactional(readOnly = true)
    public List<Map<String, Object>> views(String subjectType, String subjectRef) {
        return withFindings(reportsOf(subjectType, subjectRef));
    }

    /** The reports of the given stored documents (any order), each with its findings. */
    @Transactional(readOnly = true)
    public List<Map<String, Object>> viewsFor(Collection<Long> storedDocumentIds) {
        if (storedDocumentIds == null || storedDocumentIds.isEmpty()) return List.of();
        return withFindings(reports.findByStoredDocumentIdIn(storedDocumentIds));
    }

    /**
     * The stored document an integrity finding belongs to, or null when there is no such finding (a disposition then
     * answers 404 for it). For the read guard a disposition passes before it acts (review d-r2-1).
     */
    @Transactional(readOnly = true)
    public Long storedDocumentOfFinding(Long findingId) {
        return findingId == null ? null : findings.findById(findingId).map(DocumentIntegrityFinding::getStoredDocumentId)
                .orElse(null);
    }

    /** The distinct subject types of a subject's reports (so a read guard can decide them before the gap report runs). */
    @Transactional(readOnly = true)
    public List<String> subjectTypes(String subjectType, String subjectRef) {
        return reportsOf(subjectType, subjectRef).stream().map(DocumentIntegrityReport::getSubjectType).distinct().toList();
    }

    private List<DocumentIntegrityReport> reportsOf(String subjectType, String subjectRef) {
        return subjectType == null || subjectType.isBlank()
                ? reports.findBySubjectRefOrderByIdDesc(subjectRef)
                : reports.findBySubjectTypeAndSubjectRefOrderByIdDesc(subjectType, subjectRef);
    }

    private List<Map<String, Object>> withFindings(List<DocumentIntegrityReport> rs) {
        if (rs.isEmpty()) return List.of();
        Map<Long, List<DocumentIntegrityFinding>> by = findings.findByReportIdInOrderByIdAsc(
                        rs.stream().map(DocumentIntegrityReport::getId).toList())
                .stream().collect(Collectors.groupingBy(DocumentIntegrityFinding::getReportId, LinkedHashMap::new, Collectors.toList()));
        List<Map<String, Object>> out = new ArrayList<>();
        for (DocumentIntegrityReport r : rs) out.add(view(r, by.getOrDefault(r.getId(), List.of())));
        return out;
    }

    private Map<String, Object> view(DocumentIntegrityReport r, List<DocumentIntegrityFinding> rows) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", r.getId());
        m.put("storedDocumentId", r.getStoredDocumentId());
        m.put("subjectType", r.getSubjectType());
        m.put("subjectRef", r.getSubjectRef());
        m.put("filename", r.getFilename());
        m.put("sha256", r.getSha256());
        m.put("uploadedBy", r.getUploadedBy());
        m.put("status", r.getStatus());
        m.put("scanStatus", r.getScanStatus());
        m.put("scanProvider", r.getScanProvider());
        m.put("scanLabel", r.getScanLabel());
        m.put("scanSignature", r.getScanSignature());
        m.put("scanDetail", r.getScanDetail());
        m.put("findingCount", r.getFindingCount());
        m.put("openCount", r.getOpenCount());
        m.put("documentKind", r.getDocumentKind());
        m.put("validity", r.getValidity());
        m.put("checks", r.getChecks());
        m.put("textMethod", r.getTextMethod());
        m.put("textNote", r.getTextNote());
        m.put("advisory", r.isAdvisory());
        m.put("checkedAt", r.getCheckedAt());
        m.put("rejectedBy", r.getRejectedBy());
        m.put("rejectedReason", r.getRejectedReason());
        m.put("rejectedAt", r.getRejectedAt());
        m.put("releasedBy", r.getReleasedBy());
        m.put("releasedReason", r.getReleasedReason());
        m.put("releasedAt", r.getReleasedAt());
        String refusal = refusal(r);
        m.put("servable", refusal == null);
        m.put("notServedBecause", refusal);
        m.put("findings", rows.stream().map(DocumentIntegrityService::findingView).toList());
        return m;
    }

    private static Map<String, Object> findingView(DocumentIntegrityFinding f) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", f.getId());
        m.put("storedDocumentId", f.getStoredDocumentId());
        m.put("category", f.getCategory());
        m.put("code", f.getCode());
        m.put("severity", f.getSeverity());
        m.put("title", f.getTitle());
        m.put("evidence", f.getEvidence());
        m.put("blocking", f.isBlocking());
        m.put("advisory", f.isAdvisory());
        m.put("status", f.getStatus());
        m.put("dispositionedBy", f.getDispositionedBy());
        m.put("dispositionReason", f.getDispositionReason());
        m.put("dispositionedAt", f.getDispositionedAt());
        m.put("createdAt", f.getCreatedAt());
        return m;
    }

    // ------------------------------------------------------------------ the serve gate

    /** Why this report's document is not served, or null when it may be. */
    private static String refusal(DocumentIntegrityReport r) {
        if (r == null) return null;
        if ("REJECTED".equals(r.getStatus())) {
            return "DOCUMENT_REJECTED: document " + r.getStoredDocumentId() + " was rejected by " + r.getRejectedBy()
                    + " on integrity review (" + r.getRejectedReason() + ") and is not served";
        }
        if ("QUARANTINED".equals(r.getStatus())) {
            return "DOCUMENT_QUARANTINED: document " + r.getStoredDocumentId() + " is quarantined ("
                    + ("INFECTED".equals(r.getScanStatus())
                    ? "malware signature " + r.getScanSignature() + " matched"
                    : "it could not be scanned for malware") + ") and is not served until a person dispositions it";
        }
        return null;
    }

    /** 409 when the stored document must not be served (quarantined or rejected). */
    @Transactional(readOnly = true)
    public void assertServable(Long storedDocumentId) {
        DocumentIntegrityReport r = reports.findByStoredDocumentId(storedDocumentId).orElse(null);
        String why = refusal(r);
        if (why != null) throw ApiException.conflict(why);
    }

    /** True when the stored document may be served or read for its text (no quarantine, not rejected). */
    @Transactional(readOnly = true)
    public boolean usable(Long storedDocumentId) {
        if (storedDocumentId == null) return true;
        return refusal(reports.findByStoredDocumentId(storedDocumentId).orElse(null)) == null;
    }

    /** The same verdict as {@link #assertServable}, read without a transaction (for callers that hold one). */
    public String refusalFor(Long storedDocumentId) {
        if (storedDocumentId == null) return null;
        return refusal(reports.findByStoredDocumentId(storedDocumentId).orElse(null));
    }

    // ------------------------------------------------------------------ the human gate

    /**
     * A named person dispositions one finding: {@code ACCEPT} it with a reason (an OPEN finding; accepting the
     * NOT_SCANNED quarantine finding releases the document), or {@code REJECT_DOCUMENT} (the document is never
     * served again; every open finding closes with it). The uploader never dispositions their own upload; a
     * non-person principal never does; a matched malware signature can only be rejected.
     */
    public Map<String, Object> disposition(Long findingId, String decision, String reason, String actor) {
        // The person / role gate reads the directory (it can reach config-service), so it runs BEFORE the write
        // transaction opens — never while holding the service's single SQLite connection.
        if (!ActorIdentity.isAbsent(actor)) requirePerson(actor);
        return tx.execute(st -> dispositionTx(findingId, decision, reason, actor));
    }

    private Map<String, Object> dispositionTx(Long findingId, String decision, String reason, String actor) {
        if (ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor is required: a named person dispositions an integrity finding");
        }
        String d = decision == null ? "" : decision.trim().toUpperCase(Locale.ROOT);
        if (!d.equals("ACCEPT") && !d.equals("REJECT_DOCUMENT")) {
            throw ApiException.badRequest("decision must be ACCEPT or REJECT_DOCUMENT");
        }
        if (reason == null || reason.strip().length() < 5) {
            throw ApiException.badRequest("A reason is required (at least a few words) to disposition an integrity finding");
        }
        DocumentIntegrityFinding f = findings.findById(findingId)
                .orElseThrow(() -> ApiException.notFound("No integrity finding: " + findingId));
        DocumentIntegrityReport r = reports.findById(f.getReportId())
                .orElseThrow(() -> ApiException.notFound("No integrity report for finding " + findingId));
        if (ActorIdentity.same(actor, r.getUploadedBy())) {
            throw ApiException.forbiddenAutonomy("SoD: " + actor + " uploaded '" + r.getFilename()
                    + "'; a different person dispositions its integrity findings (disposer ≠ uploader)");
        }
        if ("REJECTED".equals(r.getStatus())) {
            throw ApiException.conflict("DOCUMENT_REJECTED: '" + r.getFilename() + "' was already rejected by "
                    + r.getRejectedBy() + "; nothing further to disposition");
        }
        Instant now = Instant.now();
        String why = reason.strip();
        if (why.length() > 500) why = why.substring(0, 500);
        List<DocumentIntegrityFinding> rows = findings.findByReportIdOrderByIdAsc(r.getId());
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("findingId", f.getId());
        detail.put("code", f.getCode());
        detail.put("decision", d);
        detail.put("reason", why);
        detail.put("uploadedBy", r.getUploadedBy());
        detail.put("filename", r.getFilename());
        detail.put("subjectRef", String.valueOf(r.getSubjectRef()));
        if (d.equals("ACCEPT")) {
            if ("MALWARE_SIGNATURE_MATCHED".equals(f.getCode())) {
                throw ApiException.conflict("MALWARE_NOT_ACCEPTABLE: a matched malware signature cannot be accepted; "
                        + "reject the document (a false positive is re-uploaded after the security team clears it)");
            }
            if (!"OPEN".equals(f.getStatus())) {
                throw ApiException.conflict("FINDING_NOT_OPEN: finding " + f.getId() + " is " + f.getStatus()
                        + ("NOTED".equals(f.getStatus()) ? " (informational — it needs no acceptance)" : ""));
            }
            f.setStatus("ACCEPTED");
            f.setDispositionedBy(actor);
            f.setDispositionReason(why);
            f.setDispositionedAt(now);
            findings.save(f);
            if (f.isBlocking()) {
                r.setReleasedBy(actor);
                r.setReleasedReason(why);
                r.setReleasedAt(now);
                detail.put("quarantineReleased", true);
            }
            refresh(r, rows.stream().map(x -> x.getId().equals(f.getId()) ? f : x).toList());
            reports.save(r);
            audit.human(actor, "INTEGRITY_FINDING_ACCEPTED", "StoredDocument", String.valueOf(r.getStoredDocumentId()),
                    "Accepted integrity finding %s on '%s': %s".formatted(f.getCode(), r.getFilename(), why), detail);
        } else {
            for (DocumentIntegrityFinding x : rows) {
                if ("OPEN".equals(x.getStatus()) || "NOTED".equals(x.getStatus()) || x.getId().equals(f.getId())) {
                    x.setStatus("DOCUMENT_REJECTED");
                    x.setDispositionedBy(actor);
                    x.setDispositionReason(why);
                    x.setDispositionedAt(now);
                    findings.save(x);
                }
            }
            r.setRejectedBy(actor);
            r.setRejectedReason(why);
            r.setRejectedAt(now);
            refresh(r, rows);
            reports.save(r);
            audit.human(actor, "DOCUMENT_REJECTED_ON_INTEGRITY", "StoredDocument", String.valueOf(r.getStoredDocumentId()),
                    "Rejected '%s' on integrity finding %s: %s".formatted(r.getFilename(), f.getCode(), why), detail);
        }
        return view(r, findings.findByReportIdOrderByIdAsc(r.getId()));
    }

    private void requirePerson(String actor) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        if (byName != null && !byName.isHuman()) {
            throw ApiException.forbiddenAutonomy("A " + byName + " principal ('" + actor
                    + "') cannot disposition an integrity finding: a named person does");
        }
        ActorDirectory dir = directory == null ? null : directory.getIfAvailable();
        if (dir == null) {
            // config-service carries no directory: the name rule above is its person gate, and the governed
            // LOGIN_POLICY is read in process, so a listed disposition needs the same recent re-authentication there
            // as on every other service (Theme R; the name rule already turned a service principal away).
            InProcessRoles roles = inProcess == null ? null : inProcess.getIfAvailable();
            if (roles != null) StepUpGuard.enforce(roles.stepUpPolicy(), ProtectedAction.DOCUMENT_INTEGRITY_DISPOSITION);
            return;
        }
        PrincipalKind k = dir.principalKind(actor);
        if (k != null && !k.isHuman()) {
            throw ApiException.forbiddenAutonomy("A " + k + " principal ('" + actor
                    + "') cannot disposition an integrity finding: a named person does");
        }
        dir.requireRecognised(actor, ProtectedAction.DOCUMENT_INTEGRITY_DISPOSITION);
    }

    // ------------------------------------------------------------------ the gap report

    /**
     * The validity / expiry gap report for a subject's documents as of a date: each document of a governed kind,
     * its governing date and the gap (stale, expired, lapsed, not assessable) under the rule in force today. A
     * rejected document is listed as rejected and asserts no gap.
     */
    @Transactional(readOnly = true)
    public Map<String, Object> gaps(String subjectType, String subjectRef, LocalDate asOf) {
        return gaps(subjectType, subjectRef, asOf, t -> true);
    }

    /**
     * {@link #gaps(String, String, LocalDate)} for a reader who may not read every subject type (a guarded subject's
     * documents, review d-r2-1): a document whose subject type {@code readable} refuses is left out, and the answer
     * states how many were (only when any was, so an unguarded answer is unchanged). {@code readable} must not read
     * the RBAC directory (decide it before: {@code DocumentReadGuards.readableAmong}).
     */
    @Transactional(readOnly = true)
    public Map<String, Object> gaps(String subjectType, String subjectRef, LocalDate asOf, Predicate<String> readable) {
        LocalDate on = asOf == null ? today() : asOf;
        List<DocumentIntegrityReport> rs = reportsOf(subjectType, subjectRef);
        List<Map<String, Object>> rowsOut = new ArrayList<>();
        int gapsCount = 0;
        int withheld = 0;
        for (DocumentIntegrityReport r : rs) {
            if (r.getValidity() == null || r.getValidity().get("kind") == null) continue;
            if (!readable.test(r.getSubjectType())) {
                withheld++;
                continue;
            }
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("storedDocumentId", r.getStoredDocumentId());
            row.put("filename", r.getFilename());
            row.put("kind", r.getValidity().get("kind"));
            row.put("label", r.getValidity().get("label"));
            row.put("governingDate", r.getValidity().get("governingDate"));
            row.put("quote", r.getValidity().get("quote"));
            row.put("documentStatus", r.getStatus());
            if ("REJECTED".equals(r.getStatus())) {
                row.put("gap", "DOCUMENT_REJECTED");
                row.put("title", "Rejected on integrity review; not relied on");
            } else {
                IntegrityFindingDraft g = validity.evaluate(r.getValidity(), on);
                if (g == null) {
                    row.put("gap", "NONE");
                    row.put("title", "Within its governed validity as of " + on);
                } else {
                    row.put("gap", g.code());
                    row.put("severity", g.severity());
                    row.put("title", g.title());
                    row.put("evidence", g.evidence());
                    if (!"INFO".equals(g.severity()) || "VALIDITY_DATE_NOT_STATED".equals(g.code())) gapsCount++;
                }
            }
            rowsOut.add(row);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("subjectType", subjectType);
        out.put("subjectRef", subjectRef);
        out.put("asOf", on.toString());
        out.put("advisory", true);
        out.put("rules", validity == null ? List.of() : rulesView());
        out.put("documents", rowsOut);
        out.put("gaps", gapsCount);
        if (withheld > 0) {
            out.put("withheldDocuments", withheld);
            out.put("withheldNote", withheld + " document(s) of a guarded subject type (a person's identity documents) "
                    + "are not shown to this reader; their gaps are not counted here");
        }
        return out;
    }

    private List<Map<String, Object>> rulesView() {
        List<Map<String, Object>> out = new ArrayList<>();
        for (ValidityRules.Rule rule : validityRules().rules()) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("kind", rule.kind());
            m.put("label", rule.label());
            m.put("basis", rule.basis());
            m.put("maxAgeDays", rule.intOf("maxAgeDays"));
            m.put("validityDays", rule.intOf("validityDays"));
            m.put("warnWithinDays", rule.intOf("warnWithinDays"));
            m.put("source", rule.source());
            out.add(m);
        }
        return out;
    }

    private ValidityRules validityRules() {
        return validity.rules();
    }

    /** The effective scanner and certificate provider, for a read-only view. */
    public Map<String, Object> providers() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("malwareScan", scanner.describe());
        m.put("certificateVerification", certificates.describe());
        m.put("validityRules", rulesView());
        return m;
    }

    private static String cut(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }

    /**
     * U5 lane f: whether PDFBox read the bytes as a PDF with at least one page — text, or a scanned page. A load with
     * no page, or a parse failure (also method PDFBOX), reads false.
     */
    static boolean pdfboxRead(DocumentText.Pages pages) {
        // both PDF branches of DocumentText.pages say PDFBOX, a parse failure included: a loaded page is the test
        return "PDFBOX".equals(pages.method()) && (pages.hasText() || pages.scanned());
    }

    /**
     * U5 lane f: whether PdfForensics found PDF structure in an image's bytes — at least one {@code N G obj} object, or
     * a {@code %PDF-} / {@code %FDF-} header anywhere. A plain image merely declared a PDF has neither and adds nothing.
     */
    static boolean pdfStructure(PdfForensics.Report p, byte[] b) {
        Object n = p.summary() == null ? null : p.summary().get("objects");
        if (n instanceof Number num && num.intValue() > 0) return true;
        return contains(b, "%PDF-") || contains(b, "%FDF-");
    }

    private static boolean contains(byte[] b, String ascii) {
        if (b == null) return false;
        byte[] m = ascii.getBytes(java.nio.charset.StandardCharsets.US_ASCII);
        outer:
        for (int i = 0; i + m.length <= b.length; i++) {
            for (int j = 0; j < m.length; j++) if (b[i + j] != m[j]) continue outer;
            return true;
        }
        return false;
    }
}
