package com.helix.counterparty.individual;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface IndividualBureauCheckRepository extends JpaRepository<IndividualBureauCheck, Long> {

    List<IndividualBureauCheck> findByIndividualIdAndCounterpartyIdOrderByIdDesc(Long individualId, Long counterpartyId);

    boolean existsByCallUid(String callUid);
}
