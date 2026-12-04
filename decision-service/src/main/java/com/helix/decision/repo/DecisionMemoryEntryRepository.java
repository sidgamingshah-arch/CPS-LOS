package com.helix.decision.repo;

import com.helix.decision.entity.DecisionMemoryEntry;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

public interface DecisionMemoryEntryRepository extends JpaRepository<DecisionMemoryEntry, Long> {
    Optional<DecisionMemoryEntry> findByEntryKey(String entryKey);

    List<DecisionMemoryEntry> findByApplicationReference(String applicationReference);

    List<DecisionMemoryEntry> findByCounterpartyRef(String counterpartyRef);

    List<DecisionMemoryEntry> findByEntryKeyIn(Collection<String> keys);
}
