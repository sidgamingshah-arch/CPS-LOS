package com.helix.counterparty.extdata;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

/** Named-person quota overrides (D3). */
public interface ExternalDataQuotaOverrideRepository extends JpaRepository<ExternalDataQuotaOverride, Long> {

    List<ExternalDataQuotaOverride> findByProviderCodeAndPeriodKey(String providerCode, String periodKey);

    List<ExternalDataQuotaOverride> findTop200ByOrderByIdDesc();
}
