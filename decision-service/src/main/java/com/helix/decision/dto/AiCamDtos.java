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

    public record MemoRequest(String templateKey) {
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
                              FigureSection figureSection, String notImportedReason) {
    }

    public record MemoView(Long id, String applicationReference, String status, String requestedBy,
                           Instant requestedAt, Instant readyAt, String templateKey, String moduleCaseId,
                           String moduleRunId, String moduleCamId, String moduleRunStatus,
                           String moduleModelIdentity, boolean modelCalled, boolean advisory,
                           String packageSha256, String figuresSha256, String packageTextSha256,
                           Integer importedCount, Integer renderedByCpsCount, Integer notImportedCount,
                           Integer flaggedTotal, String moduleGaps, List<String> warnings, String error,
                           String closedBy, Instant closedAt, List<MemoSection> sections, String statement,
                           Boolean packageCurrent, String currencyError, String pollError) {
    }

    public record EditRequest(String narrative) {
    }

    public record ReviewRequest(Boolean approve, String note) {
    }

    public record FallbackRequest(List<String> sections, String hint) {
    }

    public record FigureCheckRequest(String applicationReference, String text) {
    }
}
