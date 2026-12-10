package com.helix.decision.repo;

import com.helix.decision.entity.DecisionMemoryPassage;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.Collection;
import java.util.List;

public interface DecisionMemoryPassageRepository extends JpaRepository<DecisionMemoryPassage, Long> {
    List<DecisionMemoryPassage> findByEntryIdOrderByOrdinalAsc(Long entryId);

    List<DecisionMemoryPassage> findByEntryIdIn(Collection<Long> entryIds);

    @Modifying(clearAutomatically = true, flushAutomatically = true)
    @Query("DELETE FROM DecisionMemoryPassage p WHERE p.entryId = :entryId")
    int deleteByEntry(@Param("entryId") Long entryId);
}
