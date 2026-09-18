package com.helix.origination.repo;

import com.helix.origination.entity.CollateralCashMargin;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CollateralCashMarginRepository extends JpaRepository<CollateralCashMargin, Long> {

    Optional<CollateralCashMargin> findByCollateralId(Long collateralId);

    List<CollateralCashMargin> findByDerivativeRefOrderByIdAsc(String derivativeRef);
}
