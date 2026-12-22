package com.helix.origination.intake;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface ChannelIntakeRepository extends JpaRepository<ChannelIntake, Long> {
    Optional<ChannelIntake> findByChannelAndExternalRef(String channel, String externalRef);

    Optional<ChannelIntake> findFirstByApplicationRef(String applicationRef);

    List<ChannelIntake> findAllByOrderByIdDesc();
}
