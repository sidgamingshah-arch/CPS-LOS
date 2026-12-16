package com.helix.decision.dto;

import java.util.List;
import java.util.Map;

/** Read models for the group-decisioning views (advisory, grounded). */
public final class GroupDtos {

    private GroupDtos() {
    }

    public record GroupMemberInsight(
            String counterpartyRef,
            String counterpartyName,
            String segment,
            String recordType,
            String rm,
            String latestApplicationReference,
            String applicationStatus,
            // figures (deterministic, copied verbatim from upstream — never mutated)
            String finalGrade,
            String modelGrade,
            Double pd,
            boolean ratingOverridden,
            boolean ratingConfirmed,
            Double exposure,
            String currency,
            int facilityCount,
            int covenantCount,
            // pricing snapshot (advisory)
            Double recommendedRate,
            Double raroc,
            Double hurdleRaroc,
            boolean belowHurdle) {
    }

    public record GroupInsights(
            String groupReference,
            String groupName,
            String groupRm,
            boolean multiCountry,
            String country,
            int memberCount,
            int obligorCount,
            int membersWithApplication,
            int membersBelowHurdle,
            int membersOverridden,
            // weighted aggregates
            Map<String, Double> totalExposureByCurrency,
            Double weightedAveragePd,
            Double weightedAverageRaroc,
            String lowestGrade,
            String highestGrade,
            // explainability
            List<String> concentrations,    // e.g. "70% in AED", "60% in real-estate"
            List<String> riskCallouts,      // e.g. "1/3 members below hurdle"
            // D10 — derived GROUP grade on the AAA..D master ladder (deterministic, advisory).
            String groupGrade,
            String groupGradeMethod,        // EXPOSURE_WEIGHTED_NOTCH | WORST_OF | PARENT_ANCHORED
            String groupGradeBasis,
            List<GroupGradeContribution> groupGradeContributions,
            List<GroupMemberInsight> members,
            String narrative,
            // Whether a MODEL drafted `narrative` on the run that produced these insights, and which
            // one. GroupInsightsService observes it (groupDraft.usable()) and its
            // GROUP_INSIGHTS_GENERATED stamp follows it; it is carried out of the service because
            // the combined group PROPOSAL embeds `narrative` verbatim into a persisted artefact and
            // stamps its own event, and had no way to tell whether the prose it was embedding came
            // from a model. false / null on the shipped provider=none default.
            boolean narrativeLlmDrafted,
            String narrativeLlmModel,
            boolean advisory) {
    }

    /** One member's contribution to the derived group grade (ladder position + exposure weight). */
    public record GroupGradeContribution(
            String counterpartyRef,
            String finalGrade,
            int notchIndex,
            double weight,
            double weightPct) {
    }
}
