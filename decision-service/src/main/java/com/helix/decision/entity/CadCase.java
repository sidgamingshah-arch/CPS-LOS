package com.helix.decision.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;

/**
 * A Credit Administration (CAD) case — opened after CP approval to perfect
 * documentation against a checklist, handle waivers/deviations, and release limits
 * (PRD CAD module). One per approved/renewed/amended CP.
 */
@Entity
@Table(name = "cad_cases", indexes = {
        @Index(name = "idx_cad_app", columnList = "applicationRef"),
        @Index(name = "idx_cad_status", columnList = "status")
})
@Getter
@Setter
public class CadCase {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationRef;

    private String counterpartyName;

    @Column(nullable = false, length = 20)
    private String cpType;            // NEW | RENEWAL | AMENDMENT

    @Column(nullable = false, length = 30)
    private String status;            // CHECKLIST | IN_PROGRESS | DEVIATION | COMPLETED | LIMIT_RELEASED

    private String checklistKey;      // CHECKLIST_MASTER record used
    private String createdBy;

    /**
     * The credit decision this case was opened for (V99.7.48): the application's sanction of record when the
     * case opened — the newest DECIDED APPROVE / CONDITIONAL_APPROVE decision decided at or before that moment
     * ({@code CadService#approvedDecisionAt}). Set once at open and never moved by a later write. NULL when the
     * application had no such decision at open, and on a pre-V99.7.48 case the migration could not derive one
     * for — never invented. workflow-service binds the case's CAD acts to the approval cycle by this id.
     */
    @Column(name = "decision_id", updatable = false)
    private Long decisionId;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
