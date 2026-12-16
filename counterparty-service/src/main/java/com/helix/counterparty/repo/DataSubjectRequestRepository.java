package com.helix.counterparty.repo;

import com.helix.counterparty.entity.DataSubjectRequest;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface DataSubjectRequestRepository extends JpaRepository<DataSubjectRequest, Long> {

    List<DataSubjectRequest> findTop200ByOrderByIdDesc();

    Optional<DataSubjectRequest> findByReference(String reference);
}
