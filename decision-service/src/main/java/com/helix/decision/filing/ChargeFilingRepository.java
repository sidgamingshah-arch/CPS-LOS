package com.helix.decision.filing;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

public interface ChargeFilingRepository extends JpaRepository<ChargeFiling, Long> {

    Optional<ChargeFiling> findByReference(String reference);

    Optional<ChargeFiling> findByLiveKey(String liveKey);

    List<ChargeFiling> findByApplicationRefOrderByIdAsc(String applicationRef);

    List<ChargeFiling> findAllByOrderByIdDesc();

    List<ChargeFiling> findByStatusInOrderByIdAsc(Collection<String> statuses);

    /** Every filing of one charge (deal, collateral, registry kind, filing kind), oldest first. */
    List<ChargeFiling> findByApplicationRefAndCollateralIdAndRegistryKindAndFilingKindOrderByIdAsc(
            String applicationRef, Long collateralId, String registryKind, String filingKind);

    /** Filings with a stated deadline whose due-date work item is still owed. */
    List<ChargeFiling> findByDueDateIsNotNullAndTaskMirroredAtIsNullOrderByIdAsc();

    /** Filings with a stated deadline whose overdue notice has not been recorded. */
    List<ChargeFiling> findByDueDateIsNotNullAndOverdueNoticedAtIsNullAndStatusNotOrderByIdAsc(String status);

    /**
     * The filing's lock key as a scalar projection of its OWN columns (never the nullable live_key): it loads no
     * entity, so the row read AFTER the lock is a fresh read.
     */
    @Query("select concat('live/', f.applicationRef, '/', cast(f.collateralId as string), '/', f.registryKind, '/', f.filingKind) "
            + "from ChargeFiling f where f.id = :id")
    Optional<String> lockKeyOf(@Param("id") Long id);

    @Query("select f.id from ChargeFiling f where f.reference = :reference")
    Optional<Long> idOf(@Param("reference") String reference);
}
