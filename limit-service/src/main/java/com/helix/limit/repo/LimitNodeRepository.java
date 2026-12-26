package com.helix.limit.repo;

import com.helix.limit.entity.LimitNode;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;
import java.util.Optional;

public interface LimitNodeRepository extends JpaRepository<LimitNode, Long> {
    Optional<LimitNode> findByReference(String reference);

    List<LimitNode> findByCifOrderByLevelAscOrdinalAsc(String cif);

    List<LimitNode> findByRootIdOrderByLevelAscOrdinalAsc(Long rootId);

    List<LimitNode> findByParentId(Long parentId);

    List<LimitNode> findByParentIdAndInterchangeableGroup(Long parentId, String interchangeableGroup);

    List<LimitNode> findByLevel(int level);

    List<LimitNode> findByApplicationRefOrderByLevelAscOrdinalAsc(String applicationRef);

    Optional<LimitNode> findByApplicationRefAndFacilityRef(String applicationRef, String facilityRef);

    // ---- ENG-04 identifying projections: scalars, never entities (nothing enters the persistence context), read
    // before the partition lock to derive its keys. A root id / CIF / country never changes once a node exists.

    @Query("select coalesce(n.rootId, n.id) from LimitNode n where n.id = :id")
    Optional<Long> rootIdOfNode(@Param("id") Long id);

    @Query("select coalesce(n.rootId, n.id) from LimitNode n where n.reference = :reference")
    Optional<Long> rootIdOfReference(@Param("reference") String reference);

    @Query("select distinct coalesce(n.rootId, n.id) from LimitNode n where n.applicationRef = :applicationRef")
    List<Long> rootIdsOfApplication(@Param("applicationRef") String applicationRef);

    @Query("select coalesce(n.rootId, n.id) from LimitNode n "
            + "where n.applicationRef = :applicationRef and n.facilityRef = :facilityRef")
    Optional<Long> rootIdOfFacility(@Param("applicationRef") String applicationRef,
                                    @Param("facilityRef") String facilityRef);

    @Query("select distinct coalesce(n.rootId, n.id) from LimitNode n")
    List<Long> allRootIds();

    @Query("select n.cif from LimitNode n where n.id = :id")
    Optional<String> cifOfNode(@Param("id") Long id);

    @Query("select n.country from LimitNode n where n.id = :id")
    Optional<String> countryOfNode(@Param("id") Long id);

    /** Theme Q A2: the facility node's id as a scalar, so a cancellation derives its subtree's keys before the lock. */
    @Query("select n.id from LimitNode n where n.applicationRef = :applicationRef and n.facilityRef = :facilityRef")
    Optional<Long> idOfFacility(@Param("applicationRef") String applicationRef,
                                @Param("facilityRef") String facilityRef);

    /** Theme Q A2: every node of a tree as (id, parentId, reference) scalars, to find a facility's subtree before the lock. */
    @Query("select n.id, n.parentId, n.reference from LimitNode n where coalesce(n.rootId, n.id) = :rootId")
    List<Object[]> shapeOfTree(@Param("rootId") Long rootId);
}
