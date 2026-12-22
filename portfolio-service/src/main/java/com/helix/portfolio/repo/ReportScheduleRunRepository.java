package com.helix.portfolio.repo;

import com.helix.portfolio.entity.ReportScheduleRun;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface ReportScheduleRunRepository extends JpaRepository<ReportScheduleRun, Long> {
    Optional<ReportScheduleRun> findByScheduleKeyAndPeriod(String scheduleKey, String period);

    List<ReportScheduleRun> findAllByOrderByIdDesc();

    List<ReportScheduleRun> findByScheduleKeyOrderByIdDesc(String scheduleKey);
}
