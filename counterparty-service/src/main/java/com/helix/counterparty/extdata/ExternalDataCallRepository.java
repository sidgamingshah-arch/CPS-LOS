package com.helix.counterparty.extdata;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;
import java.util.Optional;

/** The hub's call log (D3): metering and the call-log screen read it. */
public interface ExternalDataCallRepository extends JpaRepository<ExternalDataCall, Long> {

    @Query("select count(c) from ExternalDataCall c where c.providerCode = :provider and c.periodKey = :period"
            + " and c.metered = true")
    long meteredCalls(@Param("provider") String providerCode, @Param("period") String periodKey);

    /**
     * The quota's count: the metered calls of the period PLUS the calls reserved for it and still in flight (outcome
     * {@code IN_FLIGHT}). Read under the quota lock in the same transaction that inserts the next reservation, so N
     * concurrent calls at the limit cannot overshoot it. A reservation whose call ends un-metered stops counting.
     */
    @Query("select count(c) from ExternalDataCall c where c.providerCode = :provider and c.periodKey = :period"
            + " and (c.metered = true or c.outcome = 'IN_FLIGHT')")
    long reservedOrMeteredCalls(@Param("provider") String providerCode, @Param("period") String periodKey);

    List<ExternalDataCall> findByChainUidOrderByAttemptNoAsc(String chainUid);

    List<ExternalDataCall> findTop200ByOrderByIdDesc();

    List<ExternalDataCall> findTop200ByProviderCodeOrderByIdDesc(String providerCode);

    List<ExternalDataCall> findTop200ByCounterpartyRefOrderByIdDesc(String counterpartyRef);

    List<ExternalDataCall> findByPeriodKeyIn(List<String> periodKeys);

    Optional<ExternalDataCall> findFirstByCounterpartyRefAndDomainOrderByIdDesc(String counterpartyRef, String domain);

    Optional<ExternalDataCall> findFirstByCallUid(String callUid);
}
