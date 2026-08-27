package com.helix.risk.repo;

import com.helix.risk.entity.QuestionnaireSuggestion;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface QuestionnaireSuggestionRepository extends JpaRepository<QuestionnaireSuggestion, Long> {

    List<QuestionnaireSuggestion> findByInstanceIdOrderByIdAsc(Long instanceId);

    List<QuestionnaireSuggestion> findByInstanceIdAndStatusOrderByIdAsc(Long instanceId, String status);

    List<QuestionnaireSuggestion> findByApplicationReferenceOrderByIdAsc(String applicationReference);
}
