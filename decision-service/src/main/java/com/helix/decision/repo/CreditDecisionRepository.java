package com.helix.decision.repo;

import com.helix.decision.entity.CreditDecision;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CreditDecisionRepository extends JpaRepository<CreditDecision, Long> {
    Optional<CreditDecision> findFirstByApplicationReferenceOrderByCreatedAtDesc(String applicationReference);

    List<CreditDecision> findByApplicationReferenceOrderByCreatedAtDesc(String applicationReference);

    /** Book-wide queue of decisions awaiting an approver / committee (the copilot's "pending approvals"). */
    List<CreditDecision> findByStatusOrderByCreatedAtDesc(String status);

    /**
     * Every decision of the given applications, newest first (ties by id) — ONE query for the obligor aggregate's
     * siblings, read when a route is formed and again when it is written; the first row per reference is that
     * application's latest decision.
     */
    List<CreditDecision> findByApplicationReferenceInOrderByCreatedAtDescIdDesc(
            java.util.Collection<String> applicationReferences);

    /**
     * BDB H.4: whether a person has taken over an automated decline of this application — some decision row of it names
     * the decline it supersedes (an override's or an appeal's route). A route of such a deal does not run a deciding
     * automated lane again.
     */
    boolean existsByApplicationReferenceAndSupersedesDecisionIdIsNotNull(String applicationReference);

    /**
     * BDB H.4: the first decision row of the application that supersedes {@code decisionId} (an override's or appeal's
     * route), if any. Narrowed by the application reference, which is indexed ({@code idx_decision_app}) — the
     * {@code supersedes_decision_id} column is not, and the notice gate reads this at every delivery attempt.
     */
    Optional<CreditDecision> findFirstByApplicationReferenceAndSupersedesDecisionIdOrderByIdAsc(
            String applicationReference, Long decisionId);

    /**
     * BDB week 3 (review b-correctness-1): the first decision row of the application written after {@code id} — any
     * later route or decision, whether or not it names {@code id} in {@code supersedesDecisionId} (a re-route of an
     * automated approval to people names nothing). Narrowed by the indexed application reference.
     */
    Optional<CreditDecision> findFirstByApplicationReferenceAndIdGreaterThanOrderByIdAsc(String applicationReference,
                                                                                       Long id);

    /**
     * BDB H.4: whether a routed decision row of the application was written for the override / appeal
     * {@code autoReversalId} (narrowed by the indexed application reference; {@code auto_reversal_id} is not indexed).
     */
    boolean existsByApplicationReferenceAndAutoReversalId(String applicationReference, Long autoReversalId);
}
