package com.helix.config.repo;

import com.helix.config.entity.UserChange;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface UserChangeRepository extends JpaRepository<UserChange, Long> {

    Optional<UserChange> findByChangeRef(String changeRef);

    List<UserChange> findByStatusOrderByIdDesc(String status);

    List<UserChange> findAllByOrderByIdDesc();

    List<UserChange> findByActorKeyAndStatus(String actorKey, String status);

    List<UserChange> findByProposedByIgnoreCaseAndStatus(String proposedBy, String status);

    /** U4 lane d round 2: the applied joiners of these (lower-case) keys, for the credential-custody check. */
    List<UserChange> findByKindAndStatusAndActorKeyIn(String kind, String status, java.util.Collection<String> actorKeys);
}
