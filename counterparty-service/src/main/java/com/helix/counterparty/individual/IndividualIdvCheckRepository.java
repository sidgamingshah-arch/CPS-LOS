package com.helix.counterparty.individual;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface IndividualIdvCheckRepository extends JpaRepository<IndividualIdvCheck, Long> {

    List<IndividualIdvCheck> findByIndividualIdOrderByIdDesc(Long individualId);
}
