package com.helix.counterparty.aaconsent;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

/** Week U3 (lane d): the AA consent register. */
public interface AaConsentRepository extends JpaRepository<AaConsent, Long> {

    Optional<AaConsent> findByReference(String reference);

    Optional<AaConsent> findByAaProviderCodeAndConsentHandle(String aaProviderCode, String consentHandle);

    List<AaConsent> findByConsentHandle(String consentHandle);

    List<AaConsent> findByCounterpartyRefOrderByIdDesc(String counterpartyRef);

    List<AaConsent> findByStatusInOrderByIdAsc(List<String> statuses);
}
