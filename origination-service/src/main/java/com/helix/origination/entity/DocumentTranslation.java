package com.helix.origination.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * One machine translation of one deal document (E3), ADVISORY: every block of every page with its original, the
 * translation (or why there is none), the glossary terms applied before and after, the figures checked, a
 * deterministic confidence and the "machine translation — verify" label. The original document stays the document of
 * record; nothing here is read into a figure. A named person other than the requester verifies or rejects it.
 */
@Entity
@Table(name = "document_translations", indexes = {
        @Index(name = "idx_doc_translation_doc", columnList = "documentId"),
        @Index(name = "idx_doc_translation_app", columnList = "applicationRef")
})
@Getter
@Setter
public class DocumentTranslation {

    public static final String TRANSLATED = "TRANSLATED";
    public static final String PARTIAL = "PARTIAL";
    public static final String NOT_TRANSLATED = "NOT_TRANSLATED";
    public static final String SAME_LANGUAGE = "SAME_LANGUAGE";

    public static final String UNVERIFIED = "UNVERIFIED";
    public static final String VERIFIED = "VERIFIED";
    public static final String REJECTED = "REJECTED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "document_id", nullable = false)
    private Long documentId;

    @Column(name = "application_ref", length = 40)
    private String applicationRef;

    @Column(name = "file_name", length = 260)
    private String fileName;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(name = "source_languages", length = 400)
    private List<String> sourceLanguages = new ArrayList<>();

    @Column(name = "target_language", nullable = false, length = 10)
    private String targetLanguage;

    /** TRANSLATED | PARTIAL | NOT_TRANSLATED | SAME_LANGUAGE. */
    @Column(nullable = false, length = 20)
    private String status;

    /** UNVERIFIED | VERIFIED | REJECTED (the human gate). */
    @Column(name = "review_status", nullable = false, length = 20)
    private String reviewStatus = UNVERIFIED;

    @Column(name = "model_drafted", nullable = false)
    private boolean modelDrafted;

    @Column(nullable = false)
    private boolean advisory = true;

    @Column(length = 400)
    private String label;

    /** The lowest block confidence of the translated blocks; null when nothing was translated. */
    private Double confidence;

    @Column(name = "blocks_translated", nullable = false)
    private int blocksTranslated;

    @Column(name = "blocks_total", nullable = false)
    private int blocksTotal;

    /** MASTER (TRANSLATION_GLOSSARY) | BUILT_IN_DEFAULT | NONE (no pair for these languages). */
    @Column(name = "glossary_source", length = 30)
    private String glossarySource;

    /** {@code {blocks: [...], structure: {...}}} — the side-by-side content. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 400000)
    private Map<String, Object> content = new LinkedHashMap<>();

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(name = "prompt_safety", length = 4000)
    private Map<String, Object> promptSafety;

    @Column(name = "requested_by", nullable = false, length = 120)
    private String requestedBy;

    @Column(name = "requested_at", nullable = false)
    private Instant requestedAt;

    @Column(name = "reviewed_by", length = 120)
    private String reviewedBy;

    @Column(name = "reviewed_at")
    private Instant reviewedAt;

    @Column(name = "review_note", length = 1000)
    private String reviewNote;
}
