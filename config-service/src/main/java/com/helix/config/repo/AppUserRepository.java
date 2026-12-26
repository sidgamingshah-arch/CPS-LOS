package com.helix.config.repo;

import com.helix.config.entity.AppUser;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface AppUserRepository extends JpaRepository<AppUser, Long> {
    Optional<AppUser> findByUsername(String username);

    /** U4 lane d: every login row of a key (a list: {@code actor_key} is not unique in the schema). */
    java.util.List<AppUser> findByActorKeyIgnoreCase(String actorKey);
}
