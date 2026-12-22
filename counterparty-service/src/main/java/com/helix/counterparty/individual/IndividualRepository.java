package com.helix.counterparty.individual;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface IndividualRepository extends JpaRepository<Individual, Long> {

    Optional<Individual> findByReference(String reference);

    Optional<Individual> findByIdTypeAndIssuingCountryAndIdIndex(String idType, String issuingCountry, String idIndex);
}
