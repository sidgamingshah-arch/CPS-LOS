package com.helix.risk.repo;

import com.helix.risk.entity.ProjectionVersion;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface ProjectionVersionRepository extends JpaRepository<ProjectionVersion, Long> {

    /** The whole chain, oldest first. */
    List<ProjectionVersion> findByApplicationReferenceOrderByVersionNoAsc(String applicationReference);

    /**
     * The CURRENT version — the highest-numbered one nothing has superseded yet. Pass
     * {@code SUPERSEDED} as the excluded status; an empty result means the deal has no version
     * chain at all, which is a different fact from "its current version is a draft".
     */
    Optional<ProjectionVersion> findFirstByApplicationReferenceAndStatusNotOrderByVersionNoDesc(
            String applicationReference, String status);

    /** Highest version number ever issued for the deal — the source of the next ordinal. */
    Optional<ProjectionVersion> findFirstByApplicationReferenceOrderByVersionNoDesc(String applicationReference);
}
