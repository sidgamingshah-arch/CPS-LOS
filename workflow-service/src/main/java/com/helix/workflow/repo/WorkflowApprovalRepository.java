package com.helix.workflow.repo;

import com.helix.workflow.entity.WorkflowApproval;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface WorkflowApprovalRepository extends JpaRepository<WorkflowApproval, Long> {

    /** The approvals of ONE entry of the gate — the only set quorum is ever evaluated over. */
    List<WorkflowApproval> findByInstanceIdAndStageKeyAndEntryStampOrderByIdAsc(
            Long instanceId, String stageKey, long entryStamp);

    /** Every round ever recorded on this gate (append-only history, superseded rounds included). */
    List<WorkflowApproval> findByInstanceIdAndStageKeyOrderByIdAsc(Long instanceId, String stageKey);
}
