package com.helix.config.repo;

import com.helix.config.entity.LanguageDefaultSwitch;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface LanguageDefaultSwitchRepository extends JpaRepository<LanguageDefaultSwitch, Long> {
    List<LanguageDefaultSwitch> findByStatus(String status);

    List<LanguageDefaultSwitch> findAllByOrderByIdDesc();
}
