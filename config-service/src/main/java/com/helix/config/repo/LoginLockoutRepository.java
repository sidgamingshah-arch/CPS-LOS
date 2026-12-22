package com.helix.config.repo;

import com.helix.config.entity.LoginLockout;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface LoginLockoutRepository extends JpaRepository<LoginLockout, Long> {
    Optional<LoginLockout> findByUsername(String username);

    List<LoginLockout> findByLockedAtIsNotNullOrderByUsernameAsc();
}
