package com.helix.decision.repo;

import com.helix.decision.entity.CompanyIntelNarrative;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface CompanyIntelNarrativeRepository extends JpaRepository<CompanyIntelNarrative, Long> {
    List<CompanyIntelNarrative> findByCounterpartyRefOrderByIdDesc(String counterpartyRef);
}
