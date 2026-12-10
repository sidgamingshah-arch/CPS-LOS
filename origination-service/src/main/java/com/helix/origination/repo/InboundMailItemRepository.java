package com.helix.origination.repo;

import com.helix.origination.entity.InboundMailItem;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface InboundMailItemRepository extends JpaRepository<InboundMailItem, Long> {

    List<InboundMailItem> findByStatusOrderByIdDesc(String status);

    /** Mails a human filed against a deal — read by the deal's inbound-mail tab. */
    List<InboundMailItem> findByAcceptedReferenceOrderByIdDesc(String acceptedReference);

    /** Mails the matcher SUGGESTED for a deal, whatever a human later did with them. */
    List<InboundMailItem> findByMatchedSubjectRefOrderByIdDesc(String matchedSubjectRef);

    List<InboundMailItem> findTop200ByOrderByIdDesc();

    /** The replay anchor: a message already on file under this RFC 5322 Message-ID, whatever key it came with. */
    java.util.Optional<InboundMailItem> findFirstByMessageIdOrderByIdAsc(String messageId);
}
