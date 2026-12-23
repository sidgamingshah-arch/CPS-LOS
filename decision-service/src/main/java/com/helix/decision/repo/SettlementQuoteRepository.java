package com.helix.decision.repo;

import com.helix.decision.entity.SettlementQuote;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface SettlementQuoteRepository extends JpaRepository<SettlementQuote, Long> {

    List<SettlementQuote> findByApplicationReferenceAndFacilityRefOrderByIdDesc(String applicationReference,
                                                                               String facilityRef);
}
