package com.helix.decision.repo;

import com.helix.decision.entity.DocumentVersion;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface DocumentVersionRepository extends JpaRepository<DocumentVersion, Long> {

    /** The whole chain in commit order (version 1 first) — the append-only history. */
    List<DocumentVersion> findByChainRefOrderByVersionAsc(String chainRef);

    /** The "current" pointer: exactly one row per chain carries current = true. */
    Optional<DocumentVersion> findByChainRefAndCurrentTrue(String chainRef);

    Optional<DocumentVersion> findByChainRefAndVersion(String chainRef, int version);

    /** Every version across a deal, newest first (drives the deal's document-history screen). */
    List<DocumentVersion> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    long countByChainRef(String chainRef);
}
