package com.helix.decision.repo;

import com.helix.decision.entity.CreditProposal;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.time.Instant;
import java.util.List;
import java.util.Optional;

public interface CreditProposalRepository extends JpaRepository<CreditProposal, Long> {
    Optional<CreditProposal> findFirstByApplicationReferenceOrderByVersionDesc(String applicationReference);

    List<CreditProposal> findByApplicationReferenceOrderByVersionDesc(String applicationReference);

    Optional<CreditProposal> findByApplicationReferenceAndVersion(String applicationReference, int version);

    /**
     * Records a named person's sign-off of ONE proposal version (D-L2 (d)), writing ONLY {@code signed_off_by} /
     * {@code signed_off_at}: the html / markdown / citations are never rewritten, so the document stays
     * byte-identical. Guarded on {@code signedOffBy IS NULL}, so two sign-offs can never both land: the second
     * updates 0 rows. Returns the rows updated (1 or 0).
     */
    @Modifying(clearAutomatically = true, flushAutomatically = true)
    @Query("UPDATE CreditProposal p SET p.signedOffBy = :by, p.signedOffAt = :at WHERE p.id = :id AND p.signedOffBy IS NULL")
    int markSignedOff(@Param("id") Long id, @Param("by") String by, @Param("at") Instant at);
}
