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

    List<ExternalDataCall> findByChainUidOrderByAttemptNoAsc(String chainUid);

    List<ExternalDataCall> findTop200ByOrderByIdDesc();

    List<ExternalDataCall> findTop200ByProviderCodeOrderByIdDesc(String providerCode);

    List<ExternalDataCall> findTop200ByCounterpartyRefOrderByIdDesc(String counterpartyRef);

    List<ExternalDataCall> findByPeriodKeyIn(List<String> periodKeys);

    Optional<ExternalDataCall> findFirstByCounterpartyRefAndDomainOrderByIdDesc(String counterpartyRef, String domain);

    Optional<ExternalDataCall> findFirstByCallUid(String callUid);
}
