package com.helix.config.repo;

import com.helix.config.entity.UserPreference;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface UserPreferenceRepository extends JpaRepository<UserPreference, Long> {
    Optional<UserPreference> findByActor(String actor);

    List<UserPreference> findAllByActor(String actor);
}
