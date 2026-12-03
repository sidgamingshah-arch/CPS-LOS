package com.helix.common.dms.integrity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;

import java.time.Instant;
import java.util.Map;

/**
 * The integrity report of ONE stored document (E1): the malware scan, the checks that ran and what they found.
 * ADVISORY: it never changes the stored bytes, a figure or a status. Only a quarantine (a matched malware
 * signature; an unscanned file under the fail-closed setting) changes anything — the document is not served
 * until a named person dispositions it — and a person's REJECT closes the document for good.
 *
 * <p>{@code status}: NO_FINDINGS · FINDINGS_OPEN (a WARN / HIGH finding awaits a person) · REVIEWED (every such
 * finding dispositioned) · QUARANTINED · REJECTED. A document stored before E1 has no report and reads NOT CHECKED,
 * never clean.</p>
 */
@Entity
@Table(name = "document_integrity_report", indexes = {
        @Index(name = "idx_integrity_report_doc", columnList = "storedDocumentId", unique = true),
        @Index(name = "idx_integrity_report_subject", columnList = "subjectRef")
})
public class DocumentIntegrityReport {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "stored_document_id", nullable = false)
    private Long storedDocumentId;

    @Column(length = 60)
    private String subjectType;

    @Column(length = 120)
    private String subjectRef;

    @Column(length = 260)
    private String filename;

    @Column(length = 64)
    private String sha256;

    @Column(length = 120)
    private String uploadedBy;

    @Column(name = "scan_status", nullable = false, length = 24)
    private String scanStatus;

    @Column(name = "scan_provider", length = 24)
    private String scanProvider;

    @Column(name = "scan_label", length = 300)
    private String scanLabel;

    @Column(name = "scan_signature", length = 160)
    private String scanSignature;

    @Column(name = "scan_detail", length = 400)
    private String scanDetail;

    @Column(nullable = false, length = 24)
    private String status;

    @Column(name = "finding_count", nullable = false)
    private int findingCount;

    @Column(name = "open_count", nullable = false)
    private int openCount;

    @Column(name = "document_kind", length = 40)
    private String documentKind;

    /** What the validity read found (kind, governing date, quoted line, rule) — the gap report re-evaluates it. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 2000)
    private Map<String, Object> validity;

    /** Which checks ran and how far (malware provider, tamper coverage, certificate provider, validity rule). */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 2000)
    private Map<String, Object> checks;

    @Column(name = "text_method", length = 24)
    private String textMethod;

    @Column(name = "text_note", length = 300)
    private String textNote;

    @Column(nullable = false)
    private boolean advisory = true;

    @Column(name = "checked_at")
    private Instant checkedAt;

    @Column(name = "rejected_by", length = 120)
    private String rejectedBy;

    @Column(name = "rejected_reason", length = 500)
    private String rejectedReason;

    @Column(name = "rejected_at")
    private Instant rejectedAt;

    @Column(name = "released_by", length = 120)
    private String releasedBy;

    @Column(name = "released_reason", length = 500)
    private String releasedReason;

    @Column(name = "released_at")
    private Instant releasedAt;

    public Long getId() { return id; }
    public Long getStoredDocumentId() { return storedDocumentId; }
    public void setStoredDocumentId(Long v) { this.storedDocumentId = v; }
    public String getSubjectType() { return subjectType; }
    public void setSubjectType(String v) { this.subjectType = v; }
    public String getSubjectRef() { return subjectRef; }
    public void setSubjectRef(String v) { this.subjectRef = v; }
    public String getFilename() { return filename; }
    public void setFilename(String v) { this.filename = v; }
    public String getSha256() { return sha256; }
    public void setSha256(String v) { this.sha256 = v; }
    public String getUploadedBy() { return uploadedBy; }
    public void setUploadedBy(String v) { this.uploadedBy = v; }
    public String getScanStatus() { return scanStatus; }
    public void setScanStatus(String v) { this.scanStatus = v; }
    public String getScanProvider() { return scanProvider; }
    public void setScanProvider(String v) { this.scanProvider = v; }
    public String getScanLabel() { return scanLabel; }
    public void setScanLabel(String v) { this.scanLabel = v; }
    public String getScanSignature() { return scanSignature; }
    public void setScanSignature(String v) { this.scanSignature = v; }
    public String getScanDetail() { return scanDetail; }
    public void setScanDetail(String v) { this.scanDetail = v; }
    public String getStatus() { return status; }
    public void setStatus(String v) { this.status = v; }
    public int getFindingCount() { return findingCount; }
    public void setFindingCount(int v) { this.findingCount = v; }
    public int getOpenCount() { return openCount; }
    public void setOpenCount(int v) { this.openCount = v; }
    public String getDocumentKind() { return documentKind; }
    public void setDocumentKind(String v) { this.documentKind = v; }
    public Map<String, Object> getValidity() { return validity; }
    public void setValidity(Map<String, Object> v) { this.validity = v; }
    public Map<String, Object> getChecks() { return checks; }
    public void setChecks(Map<String, Object> v) { this.checks = v; }
    public String getTextMethod() { return textMethod; }
    public void setTextMethod(String v) { this.textMethod = v; }
    public String getTextNote() { return textNote; }
    public void setTextNote(String v) { this.textNote = v; }
    public boolean isAdvisory() { return advisory; }
    public void setAdvisory(boolean v) { this.advisory = v; }
    public Instant getCheckedAt() { return checkedAt; }
    public void setCheckedAt(Instant v) { this.checkedAt = v; }
    public String getRejectedBy() { return rejectedBy; }
    public void setRejectedBy(String v) { this.rejectedBy = v; }
    public String getRejectedReason() { return rejectedReason; }
    public void setRejectedReason(String v) { this.rejectedReason = v; }
    public Instant getRejectedAt() { return rejectedAt; }
    public void setRejectedAt(Instant v) { this.rejectedAt = v; }
    public String getReleasedBy() { return releasedBy; }
    public void setReleasedBy(String v) { this.releasedBy = v; }
    public String getReleasedReason() { return releasedReason; }
    public void setReleasedReason(String v) { this.releasedReason = v; }
    public Instant getReleasedAt() { return releasedAt; }
    public void setReleasedAt(Instant v) { this.releasedAt = v; }
}
