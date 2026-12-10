package com.helix.decision.dto;

import java.util.List;

/**
 * Read models for historical-rationale retrieval (precedent support for a deal being decided)
 * and for the advisory synthesis over a retrieved set.
 *
 * <h2>What this is NOT</h2>
 * <p>There is no semantic similarity anywhere in this feature, and nothing here may imply one.
 * The queryable columns of {@code audit_events} are exactly {@code id, service, actor, actorType,
 * eventType, subjectType, subjectId, summary, occurredAt}; {@code credit_decisions} and
 * {@code committee_votes} carry rationale as plain {@code clob} columns. The platform holds no
 * full-text index and no vector store, so recorded rationale cannot be ranked by meaning. It is
 * SELECTED by deterministic attribute comparison and QUOTED verbatim with a citation a reader can
 * follow back to the row — which is why {@link PrecedentSet#selectionMethod()} and
 * {@link PrecedentSet#selectionBasis()} say so in the response itself rather than in a doc.</p>
 */
public final class RationaleDtos {

    private RationaleDtos() {
    }

    /**
     * The published selection criteria, in evaluation order. EVERY criterion listed here is
     * reported in {@link PrecedentSet#selectionRule()} with the subject value it was compared
     * against and the number of candidates it excluded.
     *
     * <p>A candidate is evaluated against ALL of them — the evaluation deliberately does not
     * short-circuit on the first failure — so {@link CandidateVerdict#failedCriteria()} names
     * every reason a deal is absent, not merely the first. That is what makes a single-criterion
     * exclusion provable: a row excluded for exactly one reason is a negative control for that
     * one filter, and would be RETURNED if the filter were removed.</p>
     */
    public enum Criterion {
        /** The decision row records no outcome yet ({@code status != DECIDED}): not a precedent. */
        NOT_DECIDED,
        /** A later decision row exists for the same application: the superseded one is not precedent. */
        SUPERSEDED_DECISION,
        /** The candidate deal belongs to the subject's OWN obligor: own history is not independent precedent. */
        SAME_OBLIGOR,
        /**
         * A DECIDED record whose decision and committee votes recorded no quotable rationale: nothing
         * to cite. Not applicable to a record with no outcome — {@link #NOT_DECIDED} already excludes
         * that, and an undecided row has no rationale by construction, so failing both would state one
         * fact twice and leave neither criterion independently meaningful.
         */
        NO_RECORDED_RATIONALE,
        /** Different regulatory jurisdiction: the rule packs that bound the decision differ. */
        JURISDICTION_MISMATCH,
        /** Different customer segment. */
        SEGMENT_MISMATCH,
        /** Different industry sector. */
        SECTOR_MISMATCH,
        /**
         * Different facility type, compared on the canonical facility-type vocabulary
         * ({@code FACILITY_TYPE_REGISTRY}, rule {@code LITERAL_THEN_CANONICAL}) so a deal authored
         * with an alias meets its canonical form. See
         * {@link SubjectView#facilityTypeMatchBasis()} for which comparison actually ran.
         */
        FACILITY_TYPE_MISMATCH,
        /** Different currency: amounts are not comparable across currencies, so the size band is not either. */
        CURRENCY_MISMATCH,
        /** Different band on the master rating ladder, or a grade that is not on the ladder at all. */
        GRADE_BAND_MISMATCH,
        /** Decided amount outside the published size window around the subject's requested amount. */
        EXPOSURE_BAND_MISMATCH
    }

    /** How thin the retrieved set is — stated as a literal count, never padded. */
    public enum Sufficiency {
        NO_COMPARABLE_PRECEDENT, SINGLE_COMPARABLE, THIN, ADEQUATE
    }

    /**
     * One quotable rationale, reproduced VERBATIM from its row.
     *
     * @param citation     human-readable provenance (table, row id, application, author, timestamp)
     * @param citationPath a gateway GET path that returns the row this quote came from
     */
    public record RationaleQuote(String source, long rowId, String applicationReference,
                                 String author, String authorRole, String recordedAt,
                                 String outcome, String rationale,
                                 String citation, String citationPath) {
    }

    /**
     * One retrieved precedent: the comparable attributes, the criteria it satisfied, and its quotes.
     *
     * @param matchedCriteria the criteria this candidate's verdicts actually reported as PASSED —
     *                        derived from the evaluation, never an echo of {@link Criterion#values()}.
     *                        A constant here would read as coverage of the match direction while
     *                        being true only as a by-product of the row having been admitted at all,
     *                        so an assertion over it would pass identically on code whose criteria
     *                        were never evaluated.
     */
    public record Precedent(String applicationReference, long decisionId, String counterpartyName,
                            String outcome, String decidedBy, String deciderRole, String decidedAt,
                            String jurisdiction, String segment, String sector, String facilityType,
                            String currency, double amount, String finalGrade, String gradeBand,
                            List<String> deviations, List<String> conditions,
                            List<String> matchedCriteria, List<RationaleQuote> quotes) {
    }

    /** One published criterion: its rule, the subject value compared against, and what it excluded. */
    public record CriterionView(String criterion, String rule, String subjectValue, int excludedCount) {
    }

    /** A candidate that did not make the set, with EVERY criterion it failed. */
    public record ExcludedCandidate(String applicationReference, long decisionId,
                                    List<String> failedCriteria) {
    }

    /**
     * The subject deal's comparable attributes — what every criterion was compared against.
     *
     * @param facilityType          the AUTHORED facility type, verbatim from the deal
     * @param facilityTypeCanonical the canonical code the published vocabulary resolves
     *                              {@code facilityType} to, or {@code null} when the authored value
     *                              is already canonical, is declared NOT a facility type, or is
     *                              unknown to the vocabulary. Resolution is one-directional
     *                              (alias → canonical, never the reverse).
     * @param facilityTypeMatchBasis which comparison {@code FACILITY_TYPE_MISMATCH} actually ran:
     *                              {@code CANONICAL_VOCABULARY} when the published vocabulary was
     *                              genuinely read, {@code LITERAL_ONLY_VOCABULARY_UNAVAILABLE} when
     *                              config-service could not be reached and the comparison degraded
     *                              to the authored literal. Published because the rule text names
     *                              canonical matching: a reader must be able to tell which of the
     *                              two happened rather than be told an alias was resolved when the
     *                              vocabulary was never read.
     */
    public record SubjectView(String applicationReference, String counterpartyReference,
                              String counterpartyName, String jurisdiction, String segment,
                              String sector, String facilityType, String facilityTypeCanonical,
                              String facilityTypeMatchBasis, String currency,
                              double requestedAmount, String finalGrade, String gradeBand,
                              boolean gradeConfirmed, double exposureFloor, double exposureCeiling,
                              int ownApplicationCount, List<String> ownApplicationReferences) {
    }

    /**
     * The retrieved precedent set.
     *
     * @param selectionMethod     always {@code DETERMINISTIC_ATTRIBUTE_MATCH}
     * @param selectionBasis      the one-line statement of what selection is and is not
     * @param ordering            the deterministic sort of {@link #precedents()} — NOT a relevance rank
     * @param selectionRule       every published criterion, its rule, the subject value, its exclusions
     * @param excluded            excluded candidates (capped; {@code excludedTotal} is the true count)
     * @param sufficiencyNote     the literal count, and the statement that no criterion was relaxed
     * @param criteriaRelaxed     always {@code false}, and declarative rather than computed: there is
     *                            no code path that drops a criterion to enlarge a set. What makes it
     *                            TRUE is the refusal — when a criterion cannot be evaluated at all
     *                            (an unrated subject has no grade band) retrieval returns 409 rather
     *                            than selecting on a quietly narrower set. The 409 is the assertable
     *                            half of this field; reading the flag alone proves nothing.
     */
    public record PrecedentSet(String applicationReference, SubjectView subject,
                               String selectionMethod, String selectionBasis, String ordering,
                               boolean decisionSupportOnly, String governanceNote,
                               List<CriterionView> selectionRule,
                               int candidatesConsidered, int matched,
                               String sufficiency, String sufficiencyNote,
                               boolean criteriaRelaxed,
                               List<Precedent> precedents,
                               int excludedTotal, int excludedShown,
                               List<ExcludedCandidate> excluded) {
    }

    /** One criterion's verdict for one candidate decision row, with both sides of the comparison. */
    public record CriterionVerdict(String criterion, boolean passed, String rule,
                                   String subjectValue, String candidateValue) {
    }

    /**
     * The full criterion-by-criterion verdict for ONE named candidate application. Answers
     * "why is deal X not in the set?" without paging the whole exclusion list, and is the
     * surface on which a single-filter negative control is asserted.
     */
    public record CandidateVerdict(String applicationReference, long decisionId, boolean included,
                                   List<String> failedCriteria, List<CriterionVerdict> verdicts) {
    }

    /** Every decision row of a named candidate application, each with its own verdict. */
    public record CandidateVerdicts(String subjectReference, String candidateReference,
                                    int decisionRows, List<CandidateVerdict> verdicts) {
    }

    // ---- advisory synthesis ----

    /** Optional body for the synthesis draft; {@code hint} is a reviewer steer, never a fact source. */
    public record SynthesisRequest(String hint) {
    }

    /** Human gate on an advisory synthesis. */
    public record SynthesisReviewRequest(boolean approve, String note) {
    }

}
