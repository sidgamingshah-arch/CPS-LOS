package com.helix.decision.repo;

import com.helix.decision.entity.AutoDecisionQuote;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

/** BDB week 3, lane b (H.7): the append-only indicative quotes. */
public interface AutoDecisionQuoteRepository extends JpaRepository<AutoDecisionQuote, Long> {

    List<AutoDecisionQuote> findByQuotedByOrderByIdDesc(String quotedBy);
}
