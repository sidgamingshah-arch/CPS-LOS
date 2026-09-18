package com.helix.counterparty.repo;

import com.helix.counterparty.entity.CounterpartyLifecycleEvent;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface CounterpartyLifecycleEventRepository extends JpaRepository<CounterpartyLifecycleEvent, Long> {

    List<CounterpartyLifecycleEvent> findByCounterpartyIdOrderByOccurredAtDesc(Long counterpartyId);
}
