package com.helix.counterparty.individual;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface IndividualRoleRepository extends JpaRepository<IndividualRole, Long> {

    List<IndividualRole> findByCounterpartyIdOrderByIdAsc(Long counterpartyId);

    List<IndividualRole> findByIndividualIdOrderByIdAsc(Long individualId);

    /** Every role still in force (the ID-expiry sweep). */
    List<IndividualRole> findByEndedAtIsNullOrderByIdAsc();

    List<IndividualRole> findByIndividualIdAndCounterpartyIdAndRoleAndApplicationScopeAndEndedAtIsNull(
            Long individualId, Long counterpartyId, String role, String applicationScope);
}
