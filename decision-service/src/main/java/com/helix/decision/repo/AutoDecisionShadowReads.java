package com.helix.decision.repo;

import com.helix.decision.entity.AutoDecisionShadow;
import org.springframework.data.repository.Repository;

import java.util.List;

/** BDB H.5 — read-only queries over the SHADOW records, for monitoring. */
public interface AutoDecisionShadowReads extends Repository<AutoDecisionShadow, Long> {

    List<AutoDecisionShadow> findAllByOrderByIdAsc();
}
