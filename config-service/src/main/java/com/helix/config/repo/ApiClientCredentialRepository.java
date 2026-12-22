package com.helix.config.repo;

import com.helix.config.entity.ApiClientCredential;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface ApiClientCredentialRepository extends JpaRepository<ApiClientCredential, Long> {
    Optional<ApiClientCredential> findByClientId(String clientId);
}
