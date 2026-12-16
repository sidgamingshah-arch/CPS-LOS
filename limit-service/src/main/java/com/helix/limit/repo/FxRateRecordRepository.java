package com.helix.limit.repo;

import com.helix.limit.entity.FxRateRecord;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface FxRateRecordRepository extends JpaRepository<FxRateRecord, Long> {
    Optional<FxRateRecord> findByCurrency(String currency);
}
