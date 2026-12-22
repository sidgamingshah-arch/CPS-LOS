package com.helix.limit.repo;

import com.helix.limit.entity.FiTransaction;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;
import java.util.Optional;

public interface FiTransactionRepository extends JpaRepository<FiTransaction, Long> {
    Optional<FiTransaction> findByFid(String fid);

    List<FiTransaction> findByStatusOrderBySubmittedAtAsc(String status);

    /** ENG-04: (lineId, country, fid) of one FI transaction, a scalar projection read before its decision's locks. */
    @Query("select t.lineId, t.country, t.fid from FiTransaction t where t.id = :id")
    List<Object[]> identityOf(@Param("id") Long id);
}
