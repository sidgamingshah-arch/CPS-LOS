package com.helix.decision.repo;

import com.helix.decision.entity.ValueChainLead;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;

public interface ValueChainLeadRepository extends JpaRepository<ValueChainLead, Long> {
    List<ValueChainLead> findBySourceCounterpartyRefInOrderByIdDesc(Collection<String> refs);

    List<ValueChainLead> findByStatusOrderByIdAsc(String status);
}
