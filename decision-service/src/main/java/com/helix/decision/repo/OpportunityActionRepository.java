package com.helix.decision.repo;

import com.helix.decision.entity.OpportunityAction;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;

public interface OpportunityActionRepository extends JpaRepository<OpportunityAction, Long> {
    List<OpportunityAction> findByCounterpartyRefInOrderByIdDesc(Collection<String> counterpartyRefs);

    List<OpportunityAction> findByCounterpartyRefOrderByIdDesc(String counterpartyRef);
}
