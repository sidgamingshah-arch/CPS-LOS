package com.helix.decision.entity;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.AttributeConverter;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Converter;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * A credit decision routed via the delegated-authority matrix (PRD §8). The
 * outcome is always a named human action — AI never approves. Conditions become
 * tracked CP/CS items; deviations and the routing rule applied are recorded.
 */
@Entity
@Table(name = "credit_decisions", indexes = {
        @Index(name = "idx_decision_app", columnList = "applicationReference")
})
@Getter
@Setter
public class CreditDecision {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    @Column(nullable = false)
    private String counterpartyName;

    // ---- routing inputs (system-of-record, fetched from upstream) ----
    private double amount;
    private String currency;
    private String segment;
    private String finalGrade;
    private double raroc;
    private boolean belowHurdle;
    private boolean ratingEscalated;

    @Column(nullable = false, length = 30)
    private String requiredAuthority;       // RM_HEAD | CREDIT_OFFICER | CREDIT_COMMITTEE | BOARD_COMMITTEE

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 1000)
    private List<String> deviations;

    @Column(nullable = false, length = 30)
    private String status;                  // PENDING_APPROVAL | DECIDED

    // ---- committee / quorum routing (PRD §8) — additive, default single-approver ----
    /** True when the routed authority tier is a COMMITTEE (flagged in the DOA_MATRIX pack). */
    private boolean committeeMode = false;
    /** Approving votes needed to finalise a committee decision (1 for single-authority tiers). */
    private int quorumRequired = 1;
    /** The actor who routed the deal — a committee voter must differ from the router (SoD). */
    @Column(length = 80)
    private String routedBy;

    /**
     * The WORKFLOW stage that hosts this decision's multi-actor approval gate, set at routing time
     * for a committee tier. NULL for every single-approver tier and for every decision routed before
     * the committee's state moved into {@code WorkflowEngine} — and that null is load-bearing: it is
     * what tells {@code votes(..)} to read the pre-engine local ledger instead of the engine. A
     * committee decision with a null key that already holds local votes is never moved onto a fresh
     * engine gate (that would drop those votes off its record and let their members vote again);
     * only one with no recorded vote is armed on its first vote.
     */
    @Column(name = "approval_gate_stage_key", length = 40)
    private String approvalGateStageKey;

    /**
     * The engine round that DECIDED this committee decision: the gate stage's entry stamp
     * ({@code enteredAt} as epoch millis, which every {@code WorkflowApproval} of that round carries
     * as {@code entryStamp}), captured at finalisation.
     *
     * <p>Needed because the engine scopes a round to the stage's ENTRY, not to a decision: a
     * send-back to or past the approval stage after the decision re-enters it with a fresh stamp and
     * an empty round, and the decision's votes are then only in the engine's append-only history.
     * {@code votes(..)} reads that history filtered to this stamp. NULL for every single-approver
     * decision, every pre-engine committee decision, and every committee decision finalised before
     * this column existed — the last of which keeps the old behaviour (the gate's current round).</p>
     */
    @Column(name = "deciding_entry_stamp")
    private Long decidingEntryStamp;

    /** Named Stage-4 committee tier this deal routed to (from the DOA_MATRIX committee ladder). */
    @Column(length = 120)
    private String committeeLabel;
    /** Composition of the routed committee tier (chair + members), for the decision + sanction record. */
    @Column(length = 200)
    private String committeeComposition;

    /**
     * COI gate flag captured at routing time from the DOA_MATRIX pack key
     * {@code require_coi_attestation}. Default {@code false} — when the key is absent
     * (every existing pack) the decision path is byte-identical to today. When true,
     * the acting approver/voter must hold an ATTESTED, non-CONFLICTED COI attestation
     * for this application before a decision/vote is accepted (see {@code DecisionService}).
     */
    private boolean requireCoiAttestation = false;

    // ---- routing evidence (V99.1, P0-3d / 5.5-3(a)) — NULL on every row routed before it ----
    /**
     * The exposure the DoA matrix was actually evaluated on, in {@link #currency}. For a deal with two
     * or more proposed facilities it is the sum of the main-line facilities converted at the cited FX
     * rate; for a deal with at most one it is the requested amount. {@link #amount} keeps its meaning
     * (the application's requested amount), so the two differ exactly on a multi-facility deal.
     */
    @Column(name = "routed_exposure")
    private Double routedExposure;

    /**
     * How {@link #routedExposure} was formed: {@code basis} (SUM_OF_MAIN_LINE_FACILITIES |
     * REQUESTED_AMOUNT_SINGLE_FACILITY), the deal {@code currency}, the {@code fxSource}, and one entry
     * per facility (reference, ordinal, primary, facilityType, amount, currency, fxRate, convertedAmount).
     *
     * <p>NULL-preserving on purpose ({@link NullableJsonMapConverter}, not helix-common's MapConverter,
     * which reads NULL as {@code {}} and writes {@code {}} for null): a decision routed before V99.1 has NO
     * recorded basis, and the shared converter would both serve it as an empty basis and rewrite the column
     * to {@code {}} on that row's next save (a vote, a decision), so "never recorded" would silently become
     * "recorded as empty".</p>
     */
    @Lob
    @Convert(converter = NullableJsonMapConverter.class)
    @Column(name = "routing_basis", length = 8000)
    private Map<String, Object> routingBasis;

    /** The DOA_MATRIX pack (code + version) the routing was resolved under. */
    @Column(name = "doa_pack_code", length = 80)
    private String doaPackCode;
    @Column(name = "doa_pack_version")
    private Integer doaPackVersion;

    /** The matched tier's rule text, as the router produced it (also on the APPROVAL_ROUTED audit). */
    @Column(name = "rule_applied", length = 500)
    private String ruleApplied;

    /** {@code COMMITTEE} | {@code SINGLE_SIGNATORY} — how this decision is taken. NULL = routed before V99.1. */
    @Column(name = "decision_mode", length = 40)
    private String decisionMode;

    /**
     * Theme K: the governed {@code DECLINE_REASON} codes the decision records (a person's decline may name one; an
     * automated decline names those of the rule that fired). NULL on every decision that names none.
     */
    @Convert(converter = NullableStringListConverter.class)
    @Column(name = "reason_codes", length = 2000)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private List<String> reasonCodes;

    /** H.3: the AUTO_DECISION_POLICY pack code an AUTOMATED decision was taken under (NULL on a person's decision). */
    @Column(name = "decided_by_policy", length = 200)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private String decidedByPolicy;

    /** H.3: that pack's version. */
    @Column(name = "policy_pack_version")
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private Integer policyPackVersion;

    /** H.3: the pack's two signers (policy approver, model-risk signer), comma-separated. */
    @Column(name = "authorised_by", length = 500)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private String authorisedBy;

    /** H.3: every input of an AUTOMATED decision by id + version (rating, price, spread, eligibility, FX…). */
    @Lob
    @Convert(converter = NullableJsonMapConverter.class)
    @Column(name = "pins", length = 16000)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private Map<String, Object> pins;

    /**
     * BDB H.4: the AUTOMATED decline this human route supersedes (an override or an appeal of it). The automated row is
     * never edited: both rows are kept, this one names it. NULL on every other row.
     */
    @Column(name = "supersedes_decision_id")
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private Long supersedesDecisionId;

    /** BDB H.4: the override / appeal ({@code auto_decision_reversals.id}) that routed this row. NULL otherwise. */
    @Column(name = "auto_reversal_id")
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private Long autoReversalId;

    // ---- the decision itself ----
    private String outcome;                 // Enums.DecisionOutcome name
    private String decidedBy;
    private String deciderRole;
    private Instant decidedAt;

    @Lob
    @Column(length = 4000)
    private String rationale;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 4000)
    private List<String> conditions;

    @Lob
    @Column(length = 2000)
    private String dissent;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    /**
     * Map &lt;-&gt; JSON text that keeps an absent value absent: NULL reads as {@code null} and {@code null}
     * writes NULL. Used for the routing evidence, where NULL is the truthful value on every legacy row.
     */
    @Converter
    public static class NullableJsonMapConverter implements AttributeConverter<Map<String, Object>, String> {
        private static final ObjectMapper MAPPER = new ObjectMapper();

        @Override
        public String convertToDatabaseColumn(Map<String, Object> attribute) {
            try {
                return attribute == null ? null : MAPPER.writeValueAsString(attribute);
            } catch (Exception e) {
                throw new IllegalStateException("Cannot serialize the routing basis to JSON", e);
            }
        }

        @Override
        public Map<String, Object> convertToEntityAttribute(String dbData) {
            try {
                if (dbData == null || dbData.isBlank()) {
                    return null;
                }
                return MAPPER.readValue(dbData, new TypeReference<>() {
                });
            } catch (Exception e) {
                throw new IllegalStateException("Cannot deserialize the routing basis JSON", e);
            }
        }
    }

    /** A List &lt;-&gt; JSON text that keeps an absent value absent (NULL reads as null, null writes NULL). */
    @Converter
    public static class NullableStringListConverter implements AttributeConverter<List<String>, String> {
        private static final ObjectMapper MAPPER = new ObjectMapper();

        @Override
        public String convertToDatabaseColumn(List<String> attribute) {
            try {
                return attribute == null ? null : MAPPER.writeValueAsString(attribute);
            } catch (Exception e) {
                throw new IllegalStateException("Cannot serialize the list to JSON", e);
            }
        }

        @Override
        public List<String> convertToEntityAttribute(String dbData) {
            try {
                if (dbData == null || dbData.isBlank()) return null;
                return MAPPER.readValue(dbData, new TypeReference<>() {
                });
            } catch (Exception e) {
                throw new IllegalStateException("Cannot deserialize the list JSON", e);
            }
        }
    }
}
