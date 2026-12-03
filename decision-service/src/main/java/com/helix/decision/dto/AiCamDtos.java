package com.helix.decision.dto;

import com.fasterxml.jackson.databind.JsonNode;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/** DTOs for module step 4: AI CAM writes the memo narrative around CPS's figures of record. */
public final class AiCamDtos {

    private AiCamDtos() {
    }

    public record StatusView(String module, boolean available, String primaryPath, String templateKey,
                             String baseUrl, String message) {
    }

    /**
     * A memo request. {@code templateKey}: a named format (else AI CAM selects by request type). {@code requestType}:
     * a named person's statement of the request type (an AI CAM review_type code); unset, CPS derives it from
     * origination data or sends it empty and says so. {@code proceedWithGaps}: a named person's choice to draft
     * with disclosed gaps after the module listed missing documents (needs {@code gapsReason}; refused when the
     * governed policy does not allow it). {@code sendDocuments} (default true) / {@code documentIds}: which of the
     * deal's origination documents go to the AI CAM case.
     */
    public record MemoRequest(String templateKey, String requestType, Boolean proceedWithGaps, String gapsReason,
                              Boolean sendDocuments, List<Long> documentIds) {
        public MemoRequest(String templateKey) {
            this(templateKey, null, null, null, null, null);
        }
    }

    /** Theme A4: release a HELD narrative (its failed checks are overridden by a named person, with a reason). */
    public record ReleaseRequest(String reason) {
    }

    /** Theme A3: one version of a narrative, the AI draft first. */
    public record NarrativeVersionView(Integer versionNo, String source, String author, String authorKind,
                                       String reason, Boolean modelCalled, Integer moduleVersionNo,
                                       Integer flaggedCount, String contentSha256, Instant createdAt, String content) {
    }

    /** Theme A3: the inline word-level redline of the AI draft against the current text. */
    public record RedlineView(Long narrativeId, String section, String sectionName, String status,
                              int versions, String aiAuthor, List<com.helix.decision.service.WordRedline.Segment> segments,
                              int wordsKeptFromDraft, int wordsAddedByPeople, int wordsRemovedFromDraft,
                              List<String> humanAuthors, String disclaimer) {
    }

    /** One row of a CPS figure section: a figure of record quoted verbatim with its source. */
    public record FigureRow(String figureKey, String label, String display, JsonNode value, String unit,
                            String endpoint, String pointer, String asOf) {
    }

    /** A section CPS renders deterministically from the package; no model writes any of it. */
    public record FigureSection(String key, String title, String replacesModuleSection, int order, String part,
                                List<FigureRow> rows, List<Map<String, Object>> table, String markdown) {
    }

    public record FiguresPackageView(String applicationReference, String packageSha256, String figuresSha256,
                                     JsonNode pkg, String text, String textSha256,
                                     List<FigureSection> figureSections) {
    }

    public record MemoSection(String sectionCode, String name, String part, Integer order, String treatment,
                              String sourceChip, String moduleStatus, String moduleSkipReason, Long narrativeId,
                              String narrativeStatus, Boolean modelCalled, Integer flaggedCount,
                              FigureSection figureSection, String notImportedReason,
                              /* Theme A4: held (failed a check), the checks, and the facts written [not provided]. */
                              Boolean held, List<Map<String, Object>> holdReasons, List<String> notProvided,
                              /* Theme A3: how many versions the narrative has, and who edited it last. */
                              Integer versionCount, String editedBy) {
    }

    public record MemoView(Long id, String applicationReference, String status, String requestedBy,
                           Instant requestedAt, Instant readyAt, String templateKey, String moduleCaseId,
                           String moduleRunId, String moduleCamId, String moduleRunStatus,
                           String moduleModelIdentity, boolean modelCalled, boolean advisory,
                           String packageSha256, String figuresSha256, String packageTextSha256,
                           Integer importedCount, Integer renderedByCpsCount, Integer notImportedCount,
                           Integer flaggedTotal, String moduleGaps, List<String> warnings, String error,
                           String closedBy, Instant closedAt, List<MemoSection> sections, String statement,
                           Boolean packageCurrent, String currencyError, String pollError,
                           /* Theme A1: what was sent and how CPS knew it. */
                           String requestType, String requestTypeBasis, String relationship, String industryCode,
                           Map<String, Object> derivation, Integer templateVersion, String templateBasis,
                           /* Theme A2: the deal's documents sent to the module case. */
                           List<Map<String, Object>> documents,
                           /* Theme A4: gaps and missing information. */
                           Boolean proceedWithGaps, String gapsAcknowledgedBy, String gapsReason,
                           Map<String, Object> missingInformation, Integer heldCount) {
    }

    /** Theme A3: an edit needs a reason (400 without one). */
    public record EditRequest(String narrative, String reason) {
    }

    public record ReviewRequest(Boolean approve, String note) {
    }

    public record FallbackRequest(List<String> sections, String hint) {
    }

    public record FigureCheckRequest(String applicationReference, String text) {
    }
}
