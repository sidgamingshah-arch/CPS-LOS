package com.helix.counterparty.repo;

import com.helix.counterparty.entity.DealRerateFlag;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface DealRerateFlagRepository extends JpaRepository<DealRerateFlag, Long> {

    List<DealRerateFlag> findByCounterpartyIdOrderByIdDesc(Long counterpartyId);

    List<DealRerateFlag> findByCounterpartyIdAndStatus(Long counterpartyId, String status);

    List<DealRerateFlag> findByApplicationRefOrderByIdDesc(String applicationRef);

    List<DealRerateFlag> findByApplicationRefAndFlagTypeAndStatus(String applicationRef, String flagType,
                                                                 String status);

    /**
     * The CROSS-OBLIGOR register read, PAGED. Both this and the unfiltered form (via
     * {@code findAll(Pageable)} on {@link JpaRepository}) take a bound rather than materialising the
     * whole table on the service's single SQLite connection — the same discipline helix-common's
     * audit reads apply with {@code findTop200…} / {@code findTop1000…}. The flag register grows
     * with every reclassification over every obligor in the book, so "no predicate" must not mean
     * "no limit".
     */
    List<DealRerateFlag> findByStatus(String status, Pageable pageable);
}
