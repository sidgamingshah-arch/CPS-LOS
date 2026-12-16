package com.helix.limit.repo;

import com.helix.limit.entity.FxDayAnchor;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface FxDayAnchorRepository extends JpaRepository<FxDayAnchor, Long> {
    Optional<FxDayAnchor> findByCurrency(String currency);
}
