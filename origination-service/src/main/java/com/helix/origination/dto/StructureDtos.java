package com.helix.origination.dto;

import com.helix.origination.entity.DealParticipant;
import com.helix.origination.entity.DealStructure;

import java.util.List;

public final class StructureDtos {

    private StructureDtos() {
    }

    public record SetStructureRequest(String structureType, Boolean islamic, String groupReference,
                                      String leadArranger, Double totalDealAmount, Double ourShareAmount,
                                      String notes) {
    }

    public record AddParticipantRequest(String role, String name, String externalRef, Double sharePct,
                                        Double obligationAmount, Double committedAmount, String liabilityType) {
    }

    public record ValidationFinding(String level, String message) {
    }

    /** The structure, its participants, and the validation findings for the chosen variant. */
    public record StructureView(DealStructure structure, List<DealParticipant> participants,
                                boolean valid, List<ValidationFinding> findings,
                                double obligorShareSumPct, double lenderCommittedSum) {
    }

    /**
     * One deal carrying a given specialised structure tag, joined to its application header.
     * This is the read model behind {@code GET /api/applications/by-structure/{structureType}}:
     * the tag-driven population for a downstream review (e.g. decision-service's country ICR
     * review, which gathers every {@code FI_ICR}-tagged deal and then filters on the FI
     * counterparty's country). Every field is quoted from the application / structure records
     * of origin — nothing is recomputed here.
     */
    public record TaggedDealRow(String applicationReference, String structureType, boolean islamic,
                                String counterpartyRef, String counterpartyName, String jurisdiction,
                                String segment, String sector, String status, String facilityType,
                                double requestedAmount, String currency, int tenorMonths,
                                String groupReference, String copiedFromReference, String notes) {
    }
}
