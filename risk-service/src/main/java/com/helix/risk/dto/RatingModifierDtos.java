package com.helix.risk.dto;

import com.helix.risk.entity.RatingModifier;
import jakarta.validation.constraints.NotBlank;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;

/** Request / view records for the deterministic, human-confirmed rating-modifier path. */
public final class RatingModifierDtos {

    private RatingModifierDtos() {
    }

    /**
     * Propose a modifier. The caller supplies only the KIND, the parent it anchors on (for
     * PARENT_SUPPORT) and — for CREDIT_POLICY — which catalogued reason applies. Every notch figure
     * comes from the RATING_MODIFIER_POLICY master and the deal's own data; a caller can never dial
     * in a movement of their own choosing.
     */
    public record ProposeRequest(@NotBlank String kind,
                                 String reasonCode,
                                 String parentApplicationReference,
                                 String note) {
    }

    /** Confirm / reject a proposed modifier. */
    public record DecisionRequest(String note) {
    }

    /** The authoritative rating snapshot a modifier attaches to (read verbatim, never recomputed). */
    public record RatingSnapshot(Long ratingId, String segment, double modelScore, String modelGrade,
                                 String finalGrade, double pd, double lgd, double ead,
                                 boolean overridden, int overrideNotches, boolean confirmed,
                                 Integer modifierNotches) {
    }

    /** Which policy record (and version) is in force for this deal — the provenance the screen shows. */
    public record PolicyView(String masterType, String recordKey, String jurisdiction, int version,
                             Map<String, Object> payload) {
    }

    /**
     * The CONFIRMED, maker-checker'd modifier uplift that a movement setting the grade of record
     * ABSOLUTELY (a re-score or an override) withdraws — read two ways, from the same code:
     *
     * <ul>
     *   <li><b>Before</b> — {@code ModifierBoard.withdrawalAtRisk} is what a re-score or override
     *       issued right now WOULD withdraw, so an analyst is warned before they lose signed-off
     *       uplift rather than after.</li>
     *   <li><b>After</b> — the same shape is stamped on the {@code RATING_MODIFIER_SUPERSEDED} audit
     *       event and onto the fresh rating row's score-breakdown provenance, so the withdrawal is
     *       findable in the trail a human actually reads instead of only by querying
     *       {@code rating_modifiers} for SUPERSEDED rows.</li>
     * </ul>
     *
     * <p><b>CONFIRMED rows only</b>, and that is the whole scope of the claim: a PROPOSED modifier
     * has moved no figure, so a movement withdraws nothing from it — it is refused on confirm
     * instead ({@code 409}, "re-propose against the current rating"), which is a different signal on
     * a different surface (the confirm queue). {@code count == 0} therefore means "no CONFIRMED
     * uplift is at stake", never "no modifier exists".</p>
     *
     * <p>{@code notches} and {@code upliftNotches} are both in the CANONICAL convention
     * (positive = DOWNGRADE), so a withdrawn uplift reads NEGATIVE. They are kept apart on purpose:
     * a supersede can withdraw a credit-policy DOWNGRADE too, and reporting that as "uplift
     * withdrawn" would overstate the loss. {@code parties} are the credit-enhancement participants
     * the withdrawn rows had banked (the guarantors whose support stops counting — and which become
     * re-bankable), {@code confirmedBy} the named humans whose sign-off is being set aside.</p>
     */
    public record ModifierWithdrawal(int count, int notches, int upliftNotches,
                                     List<Long> modifierIds, List<String> kinds,
                                     List<String> parties, List<String> confirmedBy) {

        /** Nothing to withdraw — an explicit zero, never a null the caller has to interpret. */
        public static final ModifierWithdrawal NONE =
                new ModifierWithdrawal(0, 0, 0, List.of(), List.of(), List.of(), List.of());

        /** Summarises the rows a supersede is about to mark (or has just marked) SUPERSEDED. */
        public static ModifierWithdrawal of(List<RatingModifier> confirmed) {
            if (confirmed == null || confirmed.isEmpty()) {
                return NONE;
            }
            int notches = 0;
            int uplift = 0;
            List<Long> ids = new ArrayList<>();
            LinkedHashSet<String> kinds = new LinkedHashSet<>();
            LinkedHashSet<String> parties = new LinkedHashSet<>();
            LinkedHashSet<String> confirmers = new LinkedHashSet<>();
            for (RatingModifier m : confirmed) {
                notches += m.getNotchAdjustment();
                uplift += Math.min(0, m.getNotchAdjustment());
                ids.add(m.getId());
                if (m.getKind() != null) {
                    kinds.add(m.getKind());
                }
                if (m.getCreditedParties() != null) {
                    parties.addAll(m.getCreditedParties());
                }
                if (m.getConfirmedBy() != null) {
                    confirmers.add(m.getConfirmedBy());
                }
            }
            return new ModifierWithdrawal(confirmed.size(), notches, uplift, List.copyOf(ids),
                    List.copyOf(kinds), List.copyOf(parties), List.copyOf(confirmers));
        }

        /** True when confirmed uplift/notches are actually at stake. */
        public boolean any() {
            return count > 0;
        }

        /** One sentence a human can read in the audit trail or on the screen. */
        public String sentence() {
            if (!any()) {
                return "No CONFIRMED rating modifier is applied — nothing to withdraw";
            }
            return ("%d CONFIRMED rating modifier(s) withdrawn (%+d notch, of which %+d uplift): "
                    + "%s — sign-off by %s set aside%s").formatted(
                    count, notches, upliftNotches, String.join(", ", kinds),
                    confirmedBy.isEmpty() ? "an unrecorded approver" : String.join(", ", confirmedBy),
                    parties.isEmpty() ? "" : "; credit enhancement from " + String.join(", ", parties)
                            + " stops counting");
        }

        /**
         * The audit / provenance detail block. One shape, whether it is read before the withdrawal
         * (board) or after it (audit event, rating provenance), so the two can never disagree.
         */
        public Map<String, Object> detail() {
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("count", count);
            d.put("notches", notches);
            d.put("upliftNotches", upliftNotches);
            d.put("modifierIds", modifierIds);
            d.put("kinds", kinds);
            d.put("parties", parties);
            d.put("confirmedBy", confirmedBy);
            return d;
        }
    }

    /**
     * One deal's modifier board: the grade of record, the policy in force, every modifier row, and
     * the CONFIRMED uplift a re-score / override would withdraw ({@code withdrawalAtRisk} — always
     * present, {@code count} 0 when nothing is at stake).
     */
    public record ModifierBoard(String applicationReference, String jurisdiction, String segment,
                                RatingSnapshot rating, PolicyView policy,
                                List<RatingModifier> modifiers,
                                ModifierWithdrawal withdrawalAtRisk) {
    }
}
