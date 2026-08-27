package com.helix.counterparty.repo;

import com.helix.counterparty.entity.SourcedProfileField;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface SourcedProfileFieldRepository extends JpaRepository<SourcedProfileField, Long> {

    List<SourcedProfileField> findByCounterpartyIdOrderByIdDesc(Long counterpartyId);

    List<SourcedProfileField> findByCounterpartyIdAndStatusOrderByIdDesc(Long counterpartyId, String status);

    List<SourcedProfileField> findByCounterpartyIdAndFieldKeyAndStatus(Long counterpartyId, String fieldKey,
                                                                      String status);
}
