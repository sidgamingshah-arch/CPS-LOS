package com.helix.counterparty.repo;

import com.helix.counterparty.entity.RetentionSweep;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface RetentionSweepRepository extends JpaRepository<RetentionSweep, Long> {

    List<RetentionSweep> findTop50ByOrderByIdDesc();

    Optional<RetentionSweep> findByReference(String reference);
}
