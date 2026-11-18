package com.helix.decision.dto;

import jakarta.validation.constraints.NotBlank;

import java.util.List;

public class CpDtos {

    public record AddCpRequest(@NotBlank String facilityRef, @NotBlank String code,
                               @NotBlank String title, String description, Boolean mandatory,
                               Integer targetDays) {
    }

    public record ClearRequest(String evidenceRef, String note) {
    }

    public record WaiveRequest(@NotBlank String reason, String note) {
    }

    public record RejectRequest(@NotBlank String reason) {
    }

    /**
     * Amendment of an {@code editable} condition. Every field is optional EXCEPT that at least one
     * must be present — and {@code mandatory} is deliberately absent: the mandatory axis is
     * configuration, and letting the desk amend it would be removing the control by renaming it.
     * Removal has its own gate ({@link WithdrawRequest}), which a mandatory condition cannot pass.
     */
    public record AmendCpRequest(String title, String description, Integer targetDays, String note) {
    }

    /** Removal of a non-mandatory, editable condition from the register. Reason is mandatory. */
    public record WithdrawRequest(@NotBlank String reason) {
    }

    public record CpBlocker(String code, String title, String description) { }

    public record CpGateResult(String facilityRef, boolean canDrawdown,
                               int mandatoryOpen, int mandatoryTotal,
                               List<CpBlocker> blockers) {
    }

    /** One condition as the CP_MASTER template declares it, with all four axes. */
    public record CpConfigItem(String screenKey, String sectionKey, List<String> counterpartyTypes,
                               String code, String title, String description, boolean mandatory,
                               boolean editable, String populateMode, Integer targetDays) {
    }

    /**
     * The resolved CP configuration for one facility, plus the trace that says how it was reached.
     *
     * @param resolution     {@code LITERAL} when the record was authored under the facility's own
     *                       type, {@code CANONICAL} when the alias fallback had to be followed,
     *                       {@code NONE} when no template declares a single condition for it
     * @param shape          {@code STRUCTURED} (screens/sections) or {@code FLAT} ({@code items})
     * @param declaredItems  conditions the template declares, before counterparty narrowing
     * @param applicableItems conditions that apply to THIS deal's counterparty type
     */
    public record CpConfigResolution(String facilityRef, String facilityType,
                                     String counterpartyType, String jurisdiction,
                                     String resolvedRecordKey, String resolvedJurisdiction,
                                     String resolution, String shape,
                                     int declaredItems, int applicableItems,
                                     List<CpConfigItem> items) {
    }
}
