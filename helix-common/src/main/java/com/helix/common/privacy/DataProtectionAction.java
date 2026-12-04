package com.helix.common.privacy;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;

import java.time.Instant;

/**
 * One retention or erasure act on one row (G3), append-only, in the service that holds the row: what was archived,
 * anonymised or deleted, under which sweep / request, by which service principal on whose approval — or why it was
 * refused at execution (a legal hold placed since the preview, the retention period no longer passed, an obligation).
 * The ARCHIVE register: an archived row stays in place and is listed here for the archive tier.
 */
@Entity
@Table(name = "dp_actions", indexes = {
        @Index(name = "idx_dp_actions_run", columnList = "runRef"),
        @Index(name = "idx_dp_actions_row", columnList = "tableName,rowId")
})
public class DataProtectionAction {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** The sweep or data-subject request this act belongs to (RSW-… / DSR-…). */
    @Column(name = "run_ref", nullable = false, length = 40)
    private String runRef;

    /** RETENTION (a sweep) or ERASURE (a data-subject request). */
    @Column(nullable = false, length = 20)
    private String mode;

    @Column(name = "data_category", nullable = false, length = 60)
    private String dataCategory;

    @Column(name = "table_name", nullable = false, length = 80)
    private String tableName;

    @Column(name = "row_id", nullable = false, length = 60)
    private String rowId;

    /** ARCHIVE | ANONYMISE | DELETE (what was asked). */
    @Column(nullable = false, length = 20)
    private String action;

    /** APPLIED | REFUSED. */
    @Column(nullable = false, length = 20)
    private String outcome;

    @Column(length = 600)
    private String reason;

    @Column(name = "executed_by", nullable = false, length = 120)
    private String executedBy;

    @Column(name = "on_behalf_of", nullable = false, length = 120)
    private String onBehalfOf;

    @Column(name = "executed_at", nullable = false)
    private Instant executedAt;

    public Long getId() { return id; }
    public String getRunRef() { return runRef; }
    public void setRunRef(String v) { this.runRef = v; }
    public String getMode() { return mode; }
    public void setMode(String v) { this.mode = v; }
    public String getDataCategory() { return dataCategory; }
    public void setDataCategory(String v) { this.dataCategory = v; }
    public String getTableName() { return tableName; }
    public void setTableName(String v) { this.tableName = v; }
    public String getRowId() { return rowId; }
    public void setRowId(String v) { this.rowId = v; }
    public String getAction() { return action; }
    public void setAction(String v) { this.action = v; }
    public String getOutcome() { return outcome; }
    public void setOutcome(String v) { this.outcome = v; }
    public String getReason() { return reason; }
    public void setReason(String v) { this.reason = v; }
    public String getExecutedBy() { return executedBy; }
    public void setExecutedBy(String v) { this.executedBy = v; }
    public String getOnBehalfOf() { return onBehalfOf; }
    public void setOnBehalfOf(String v) { this.onBehalfOf = v; }
    public Instant getExecutedAt() { return executedAt; }
    public void setExecutedAt(Instant v) { this.executedAt = v; }
}
