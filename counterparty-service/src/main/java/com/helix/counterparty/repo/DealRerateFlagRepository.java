package com.helix.counterparty.repo;

import com.helix.counterparty.entity.DealRerateFlag;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface DealRerateFlagRepository extends JpaRepository<DealRerateFlag, Long> {

    List<DealRerateFlag> findByCounterpartyIdOrderByIdDesc(Long counterpartyId);

    List<DealRerateFlag> findByCounterpartyIdAndStatus(Long counterpartyId, String status);

    List<DealRerateFlag> findByApplicationRefOrderByIdDesc(String applicationRef);

    List<DealRerateFlag> findByApplicationRefAndFlagTypeAndStatus(String applicationRef, String flagType,
                                                                 String status);

    List<DealRerateFlag> findByStatusOrderByIdDesc(String status);

    /** Unfiltered, newest-first. `findAllBy…` (not `findBy…`) so the derived query is unambiguous. */
    List<DealRerateFlag> findAllByOrderByIdDesc();
}
