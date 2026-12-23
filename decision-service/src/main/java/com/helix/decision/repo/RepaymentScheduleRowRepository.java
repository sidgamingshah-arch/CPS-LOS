package com.helix.decision.repo;

import com.helix.decision.entity.RepaymentScheduleRow;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface RepaymentScheduleRowRepository extends JpaRepository<RepaymentScheduleRow, Long> {
    List<RepaymentScheduleRow> findByScheduleIdOrderByNAsc(Long scheduleId);
}
