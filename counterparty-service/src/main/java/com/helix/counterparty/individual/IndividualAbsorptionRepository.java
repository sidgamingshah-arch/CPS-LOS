package com.helix.counterparty.individual;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface IndividualAbsorptionRepository extends JpaRepository<IndividualAbsorption, Long> {

    List<IndividualAbsorption> findByCounterpartyIdOrderByIdDesc(Long counterpartyId);

    List<IndividualAbsorption> findByCounterpartyIdAndSourceKindAndSourceKeyOrderByIdDesc(Long counterpartyId,
                                                                                         String sourceKind, String sourceKey);
}
