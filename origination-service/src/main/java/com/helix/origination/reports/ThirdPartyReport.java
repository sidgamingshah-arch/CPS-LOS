package com.helix.origination.reports;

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
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * One analysis of one stored third-party report (E2): a valuation report, a legal / title search report, a stock-audit
 * report, an inspection report, a LIE / project-monitoring report or another lender's sanction letter. ADVISORY: its
 * findings are anchored to a page and a verbatim quote and move nothing until a named person confirms one.
 */
@Entity
@Table(name = "third_party_reports", indexes = {
        @Index(name = "idx_tpr_application", columnList = "applicationRef"),
        @Index(name = "idx_tpr_stored_doc", columnList = "storedDocId")
})
@Getter
@Setter
public class ThirdPartyReport {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationRef;

    private Long applicationId;

    private Long collateralId;

    /** U4c: the report request this report answers (null when none was named). */
    private Long requestId;

    /** origination's Document row, when the report is a deal document (null for a collateral DMS document). */
    private Long documentId;

    @Column(nullable = false)
    private Long storedDocId;

    @Column(length = 260)
    private String fileName;

    @Column(length = 64)
    private String sha256;

    /** VALUATION · LEGAL_TITLE · STOCK_AUDIT · INSPECTION · LIE · OTHER_LENDER_SANCTION. */
    @Column(nullable = false, length = 30)
    private String reportKind;

    /** DECLARED (the person said what it is) or INFERRED (read from its text). */
    @Column(length = 20)
    private String kindBasis;

    @Column(length = 200)
    private String issuer;

    private LocalDate reportDate;

    /** EXTRACTED · NO_SOURCE_TEXT · SUPERSEDED. */
    @Column(nullable = false, length = 20)
    private String status;

    /** PARSER or PARSER_AND_MODEL. */
    @Column(length = 24)
    private String extractionMethod;

    private boolean modelDrafted;

    private Integer pageCount;

    @Column(length = 24)
    private String textMethod;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 4000)
    private List<String> signals = new ArrayList<>();

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 2000)
    private Map<String, Object> promptSafety = new LinkedHashMap<>();

    private int findingCount;

    @Column(length = 120)
    private String analysedBy;

    private Instant analysedAt;

    private boolean advisory = true;
}
