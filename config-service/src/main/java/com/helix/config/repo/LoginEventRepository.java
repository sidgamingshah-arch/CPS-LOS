package com.helix.config.repo;

import com.helix.config.entity.LoginEvent;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;

import java.util.List;

public interface LoginEventRepository extends JpaRepository<LoginEvent, Long> {
    List<LoginEvent> findAllByOrderByIdDesc(Pageable page);

    List<LoginEvent> findByUsernameOrderByIdDesc(String username, Pageable page);

    List<LoginEvent> findByActorKeyOrderByIdDesc(String actorKey, Pageable page);

    List<LoginEvent> findByClientIdOrderByIdDesc(String clientId, Pageable page);

    List<LoginEvent> findByEventTypeOrderByIdDesc(String eventType, Pageable page);

    /** The latest successful sign-in per actor: [actorKey, max(occurredAt)]. */
    @Query("select e.actorKey, max(e.occurredAt) from LoginEvent e where e.eventType = 'LOGIN_SUCCEEDED' "
            + "and e.actorKey is not null group by e.actorKey")
    List<Object[]> lastSuccessByActor();

    /** Failed sign-ins per actor since a time: [actorKey, count]. */
    @Query("select e.actorKey, count(e) from LoginEvent e where e.eventType = 'LOGIN_FAILED' "
            + "and e.actorKey is not null and e.occurredAt >= ?1 group by e.actorKey")
    List<Object[]> failuresByActorSince(java.time.Instant since);

    /** Failed sign-in / step-up attempts from one source address since a time that count toward its throttle. */
    @Query("select count(e) from LoginEvent e where e.sourceAddress = ?1 and e.occurredAt >= ?2 "
            + "and e.eventType in ('LOGIN_FAILED', 'STEP_UP_FAILED') and e.reason in ('BAD_PASSWORD', 'UNKNOWN_USER')")
    long failuresFromAddressSince(String sourceAddress, java.time.Instant since);
}
