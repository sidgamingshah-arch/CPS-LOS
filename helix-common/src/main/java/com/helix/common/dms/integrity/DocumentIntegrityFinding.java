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
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.util.Map;

/**
 * One integrity finding on one stored document (E1): an indicator with its evidence, ADVISORY. {@code status}:
 * OPEN (a WARN / HIGH finding awaiting a person) · NOTED (INFO: shown, needs no disposition) · ACCEPTED (a named
 * person, not the uploader, accepted it with a reason) · DOCUMENT_REJECTED (a named person rejected the document).
 */
@Entity
@Table(name = "document_integrity_finding", indexes = {
        @Index(name = "idx_integrity_finding_report", columnList = "reportId"),
        @Index(name = "idx_integrity_finding_doc", columnList = "storedDocumentId")
})
public class DocumentIntegrityFinding {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "report_id", nullable = false)
    private Long reportId;

    @Column(name = "stored_document_id", nullable = false)
    private Long storedDocumentId;

    @Column(nullable = false, length = 20)
    private String category;

    @Column(nullable = false, length = 60)
    private String code;

    @Column(nullable = false, length = 10)
    private String severity;

    @Column(nullable = false, length = 400)
    private String title;

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 4000)
    private Map<String, Object> evidence;

    @Column(nullable = false)
    private boolean blocking;

    @Column(nullable = false)
    private boolean advisory = true;

    @Column(nullable = false, length = 24)
    private String status;

    @Column(name = "dispositioned_by", length = 120)
    private String dispositionedBy;

    @Column(name = "disposition_reason", length = 500)
    private String dispositionReason;

    @Column(name = "dispositioned_at")
    private Instant dispositionedAt;

    @CreationTimestamp
    @Column(name = "created_at", updatable = false)
    private Instant createdAt;

    public Long getId() { return id; }
    public Long getReportId() { return reportId; }
    public void setReportId(Long v) { this.reportId = v; }
    public Long getStoredDocumentId() { return storedDocumentId; }
    public void setStoredDocumentId(Long v) { this.storedDocumentId = v; }
    public String getCategory() { return category; }
    public void setCategory(String v) { this.category = v; }
    public String getCode() { return code; }
    public void setCode(String v) { this.code = v; }
    public String getSeverity() { return severity; }
    public void setSeverity(String v) { this.severity = v; }
    public String getTitle() { return title; }
    public void setTitle(String v) { this.title = v; }
    public Map<String, Object> getEvidence() { return evidence; }
    public void setEvidence(Map<String, Object> v) { this.evidence = v; }
    public boolean isBlocking() { return blocking; }
    public void setBlocking(boolean v) { this.blocking = v; }
    public boolean isAdvisory() { return advisory; }
    public void setAdvisory(boolean v) { this.advisory = v; }
    public String getStatus() { return status; }
    public void setStatus(String v) { this.status = v; }
    public String getDispositionedBy() { return dispositionedBy; }
    public void setDispositionedBy(String v) { this.dispositionedBy = v; }
    public String getDispositionReason() { return dispositionReason; }
    public void setDispositionReason(String v) { this.dispositionReason = v; }
    public Instant getDispositionedAt() { return dispositionedAt; }
    public void setDispositionedAt(Instant v) { this.dispositionedAt = v; }
    public Instant getCreatedAt() { return createdAt; }
}
