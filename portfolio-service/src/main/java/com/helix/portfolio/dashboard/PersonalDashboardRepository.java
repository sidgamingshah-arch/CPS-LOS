package com.helix.portfolio.dashboard;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface PersonalDashboardRepository extends JpaRepository<PersonalDashboard, Long> {

    Optional<PersonalDashboard> findByOwnerKeyAndDashboardKey(String ownerKey, String dashboardKey);

    List<PersonalDashboard> findByOwnerKeyOrderByDashboardKeyAsc(String ownerKey);

    long countByOwnerKey(String ownerKey);
}
