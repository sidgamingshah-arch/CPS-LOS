package com.helix.config.repo;

import com.helix.config.entity.RulePack;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface RulePackRepository extends JpaRepository<RulePack, Long> {

    List<RulePack> findByJurisdictionAndTypeOrderByVersionDesc(String jurisdiction, String type);

    Optional<RulePack> findFirstByJurisdictionAndTypeAndActiveTrueOrderByVersionDesc(String jurisdiction, String type);

    boolean existsByCodeAndVersion(String code, int version);

    // ---- G6: authoring + effectiveFrom evaluation ----

    /** All ACTIVE versions for a (jurisdiction,type), newest first; the effective-date filter is applied in the service. */
    List<RulePack> findByJurisdictionAndTypeAndActiveTrueOrderByVersionDesc(String jurisdiction, String type);

    /** Checker queue: inactive drafts (the fully-signed filter is applied in the service). */
    List<RulePack> findByActiveFalseOrderByJurisdictionAscTypeAscVersionDesc();

    /**
     * A version by pack code + version (risk-service's impact preview reads a draft this way).
     * A list, not an Optional: (code, version) uniqueness is enforced by the authoring path, not by
     * the schema, and a legacy duplicate must be reported rather than throw.
     */
    List<RulePack> findByCodeAndVersion(String code, int version);
}
