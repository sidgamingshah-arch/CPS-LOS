package com.helix.counterparty.repo;

import com.helix.counterparty.entity.ProfileFieldSuggestion;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ProfileFieldSuggestionRepository extends JpaRepository<ProfileFieldSuggestion, Long> {

    List<ProfileFieldSuggestion> findByCounterpartyReferenceOrderByIdDesc(String counterpartyReference);

    List<ProfileFieldSuggestion> findByCounterpartyReferenceAndStatusOrderByIdDesc(String counterpartyReference,
                                                                                   String status);
}
