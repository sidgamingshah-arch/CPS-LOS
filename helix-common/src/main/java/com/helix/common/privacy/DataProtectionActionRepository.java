package com.helix.common.privacy;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface DataProtectionActionRepository extends JpaRepository<DataProtectionAction, Long> {

    List<DataProtectionAction> findByRunRefOrderByIdAsc(String runRef);

    List<DataProtectionAction> findTop200ByOrderByIdDesc();
}
