package com.helix.decision.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.util.ArrayList;
import java.util.List;

/**
 * One retrievable passage of a policy-library document version (F1): a run of text on ONE page, under the section
 * heading it falls in. A citation names the document, its version, this page and section, and quotes this text.
 * Passages are written once, when the version is uploaded, and never change.
 */
@Entity
@Table(name = "policy_library_passages", indexes = {
        @Index(name = "idx_policy_passage_doc", columnList = "documentId")
})
@Getter
@Setter
public class PolicyPassage {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long documentId;

    @Column(nullable = false)
    private Integer ordinal;

    @Column(nullable = false)
    private Integer page;

    @Column(length = 300)
    private String section;

    @Lob
    @Column(nullable = false, length = 4000)
    private String text;

    private boolean injectionSuspected;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 300)
    private List<String> safetySignals = new ArrayList<>();
}
