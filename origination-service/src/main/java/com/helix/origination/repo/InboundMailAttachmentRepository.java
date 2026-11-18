package com.helix.origination.repo;

import com.helix.origination.entity.InboundMailAttachment;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface InboundMailAttachmentRepository extends JpaRepository<InboundMailAttachment, Long> {

    List<InboundMailAttachment> findByMailItemIdOrderByOrdinalAsc(Long mailItemId);
}
