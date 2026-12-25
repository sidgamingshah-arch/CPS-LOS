package com.helix.counterparty.aaconsent;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;

/** Week U3 (lane d): the append-only transitions of AA consents. */
public interface AaConsentEventRepository extends JpaRepository<AaConsentEvent, Long> {

    List<AaConsentEvent> findByConsentIdOrderBySeqAsc(Long consentId);

    @Query("select coalesce(max(e.seq), 0) from AaConsentEvent e where e.consentId = :id")
    int maxSeq(@Param("id") Long consentId);
}
