package com.helix.common.export;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.List;

/**
 * Canonical OUTBOUND export contracts — the symmetric counterpart to {@code
 * com.helix.common.ingest}. A producing service builds an {@link Envelope} of typed
 * canonical records for a {@link DownstreamSystem}; the envelope carries an
 * idempotency key (so a re-run for the same as-of day is a no-op) and a payload
 * version. The typed records below are the agreed wire shapes for each consumer.
 */
public final class Export {

    private Export() {
    }

    /** A batch of canonical records bound for one downstream system. */
    public record Envelope<T>(DownstreamSystem destination, String feedType, String idempotencyKey,
                              String payloadVersion, Instant generatedAt, int recordCount, List<T> records) {
        public static <T> Envelope<T> of(DownstreamSystem destination, String feedType, String idempotencyKey,
                                         String payloadVersion, List<T> records) {
            return new Envelope<>(destination, feedType, idempotencyKey, payloadVersion,
                    Instant.now(), records == null ? 0 : records.size(), records);
        }
    }

    /** ERM feed — one risk record per live obligor/exposure. */
    public record ErmRiskRecord(String obligorRef, String name, String segment, String jurisdiction,
                                String sector, String grade, double pd, double lgd, double ead, double rwa,
                                double capitalRequired, String eclStage, double ecl, int daysPastDue,
                                String currency) {
    }

    /** Finance / GL feed — a provisioning accounting entry per exposure. */
    public record FinanceProvisionEntry(String obligorRef, String glAccount, String stage,
                                        double provisionAmount, String policy, String currency, String asOf) {
    }

    /** CPR feed — a portfolio composition / concentration line. */
    public record CprPortfolioLine(String dimension, String bucket, double ead, double sharePct) {
    }

    /** Syndication feed — one statement line per participating lender. */
    public record SyndicationParticipantLine(String applicationRef, String participantRef, String name,
                                             String role, double commitment, double sharePct,
                                             double fundedToDate, double undrawn, double totalFees,
                                             String currency) {
    }

    /**
     * CRILC feed — one line per large-credit borrower/group in SMA or NPA (RBI Central
     * Repository of Information on Large Credits). Aggregate exposure at/above the
     * reporting threshold with its supervisory classification + SMA bucket.
     */
    public record CrilcBorrowerLine(String borrowerRef, String name, String jurisdiction,
                                    double aggregateExposure, String assetClassification, String smaClass,
                                    int maxDaysPastDue, String currency, String asOf) {
    }

    /**
     * CRM write-back feed — one line per case/decision whose status is pushed back to the
     * originating CRM/source system (PRD "back-updation to CRM"). Carries the deterministic,
     * already-authoritative case status; the CRM connector never computes or alters a figure.
     */
    public record CrmCaseStatusRecord(String subjectType, String subjectRef, String caseRef, String stage,
                                      String status, String decision, String decisionBy, String decisionAt,
                                      String comments) {
    }

    // ================= ready APIs: rating · credit proposal · limits · RAROC =================
    //
    // The four records below differ from every record above in ONE way that governs their whole
    // design: the figures they carry are authoritative in ANOTHER service, so the producing feed
    // QUOTES its source of truth over RestClient and copies each value verbatim — never rounded,
    // never re-derived. A downstream consumer and a Helix screen can then never disagree, and the
    // e2e proves it by fetching the source again and comparing for exact equality.

    /**
     * Rating feed — the authoritative obligor rating of record (grade / PD / LGD / EAD) with the
     * capital figures computed from it, quoted from risk-service. Deterministic: no advisory
     * overlay (RAG band, macro impact) is ever exported here, because none of them moves the
     * authoritative grade.
     *
     * <p>{@code rwa} / {@code capitalRequired} are boxed deliberately: a deal whose capital has
     * not been projected yet exports {@code null}, never a fabricated {@code 0.0} a downstream
     * consumer would read as "no capital required".</p>
     */
    public record RatingRecord(String obligorRef, String name, String applicationRef, String jurisdiction,
                               String segment, String grade, String originationGrade, double pd, double lgd,
                               double ead, Double rwa, Double capitalRequired, String exposureClass,
                               String currency, String asOf) {
    }

    /**
     * Credit-proposal feed — one line per credit proposal of record (the CAM / committee memo) with
     * the named-human decision taken on it, quoted from decision-service. The decision fields stay
     * null while the deal is routed-but-undecided; they are never inferred, and {@code amount} /
     * {@code raroc} are boxed so an undecided proposal exports {@code null} rather than a
     * fabricated zero.
     */
    public record CreditProposalRecord(String applicationRef, String obligorRef, String counterpartyName,
                                       Long proposalId, int proposalVersion, String format, String generatedBy,
                                       String generatedAt, String requiredAuthority, String decisionStatus,
                                       String outcome, String decidedBy, String deciderRole, String decidedAt,
                                       Double amount, String currency, String grade, Double raroc,
                                       String asOf) {
    }

    /**
     * Limits feed — one line per node of the sanctioned limit tree (obligor root, facilities,
     * sub-limits), quoted from limit-service, so a product processor downstream enforces exactly
     * the Helix structure.
     *
     * <p>The money fields are {@link BigDecimal}, not {@code double}, because limit-service's own
     * ledger is {@code BigDecimal(22,2)}: quoting through a double would change the scale on the
     * wire ({@code 1000.00} → {@code 1000.0}) and lose precision on a very large sanction, which
     * would break the "verbatim" contract this feed exists to keep.</p>
     */
    public record LimitLineRecord(String lineRef, String obligorRef, String applicationRef, String facilityRef,
                                  int level, String parentRef, String code, String productType,
                                  String classification, boolean revolving, boolean fungible,
                                  String interchangeableGroup, BigDecimal sanctionedAmount,
                                  BigDecimal baseAmount, BigDecimal outstanding, BigDecimal cumulativeDrawn,
                                  BigDecimal reserved, String currency, String status, String expiryDate,
                                  String asOf) {
    }

    /**
     * RAROC feed — the risk-adjusted-return figures of record per deal, quoted from risk-service's
     * authoritative {@code PricingResult}. The advisory optimiser and the concession-approval
     * sub-workflow never move those numbers, so the feed carries the pricing OF RECORD only.
     */
    public record RarocRecord(String applicationRef, String obligorRef, String name, String segment,
                              double recommendedRate, double raroc, double hurdleRaroc, boolean belowHurdle,
                              double expectedLoss, double capitalCharge, double costOfFundsAmount,
                              double opexAmount, double ead, String currency, String asOf) {
    }

    /**
     * COLLATERAL feed (Theme Q) — one line per collateral of a booked deal, quoted from origination-service's own
     * reads, pushed to core banking so its collateral register holds exactly the Helix security. Every value is
     * origination's, in its own type, never rounded or converted: a collateral with no currency is {@code null} (never
     * the deal's), and {@code facilityBasis} states how {@code facilityRef} was read — {@code FACILITY} (the facility
     * id was found in the deal's facilities read), {@code DEAL_LEVEL} (no facility id: the collateral pools to the
     * deal) or {@code UNRESOLVED} (an id the facilities read does not hold; {@code facilityRef} null, never guessed).
     * Free text that may be personal (description, owner, location, insurer, counterparty name) is never carried.
     */
    public record CollateralLineRecord(Long collateralId, String applicationRef, String obligorRef, String facilityRef,
                                       String facilityBasis, String collateralType, String currency,
                                       double marketValue, String valuationDate, String valuationSource,
                                       double haircut, String perfectionStatus, String perfectionDate,
                                       Integer chargeRanking, String priorChargeStatus, String registryAssetId,
                                       String instrumentRef, Double instrumentQuantity, String insurancePolicyRef,
                                       String insuranceExpiry, String asOf) {
    }
}
