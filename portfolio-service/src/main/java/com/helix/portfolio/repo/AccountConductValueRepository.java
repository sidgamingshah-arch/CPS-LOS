package com.helix.portfolio.repo;

import com.helix.portfolio.entity.AccountConductValue;
import org.springframework.data.jpa.repository.JpaRepository;

import java.time.LocalDate;
import java.util.List;

public interface AccountConductValueRepository extends JpaRepository<AccountConductValue, Long> {
    List<AccountConductValue> findByCounterpartyRefOrderByAccountRefAscPeriodEndAscIdAsc(String counterpartyRef);

    List<AccountConductValue> findByAccountRefAndPeriodStartAndPeriodEndAndMetricCodeAndStatus(
            String accountRef, LocalDate periodStart, LocalDate periodEnd, String metricCode, String status);
}
