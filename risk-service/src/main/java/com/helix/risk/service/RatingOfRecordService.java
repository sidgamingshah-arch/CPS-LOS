package com.helix.risk.service;

import com.helix.risk.client.OriginationClient;
import com.helix.risk.entity.ExternalRating;
import com.helix.risk.entity.ExternalRatingAuthorisation;
import com.helix.risk.entity.Rating;
import com.helix.risk.repo.ExternalRatingAuthorisationRepository;
import com.helix.risk.repo.ExternalRatingRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * THE RATING OF RECORD of a deal (roadmap D1): which lane is authoritative, and its figures.
 *
 * <p>The jurisdiction's governed mode ({@link RatingSystemModes}) decides the lane at READ time, so the explicit
 * mode switch is the only thing that moves the lane, and switching back restores the other lane exactly as it was:</p>
 * <ul>
 *   <li><b>INTERNAL</b> (INTERNAL_OF_RECORD, today) — the current Helix rating row, untouched: the same object
 *       {@code RiskService.latestRating} returns, so every existing path is byte-identical. The latest ingested
 *       external grade, if any, is the reference view beside it.</li>
 *   <li><b>EXTERNAL</b> (EXTERNAL_OF_RECORD) — an AUTHORISED override / fallback when one is on record (flag
 *       EXTERNAL_OVERRIDE / FALLBACK_INTERNAL), else the CURRENT mapped external grade (flag EXTERNAL), else none.
 *       Helix's own row is the challenger. The figures are the ones snapshotted on the external row / the
 *       authorisation, never recomputed here.</li>
 * </ul>
 * <p>Read-only; it writes nothing and never saves the transient rating it builds for the external lane.</p>
 */
@Service
public class RatingOfRecordService {

    public static final String LANE_INTERNAL = "INTERNAL";
    public static final String LANE_EXTERNAL = "EXTERNAL";
    public static final String FLAG_INTERNAL = "INTERNAL";
    public static final String FLAG_EXTERNAL = "EXTERNAL";
    public static final String FLAG_OVERRIDE = "EXTERNAL_OVERRIDE";
    public static final String FLAG_FALLBACK = "FALLBACK_INTERNAL";

    private final RatingRepository ratings;
    private final ExternalRatingRepository externals;
    private final ExternalRatingAuthorisationRepository authorisations;
    private final RatingSystemModes modes;
    private final OriginationClient origination;

    public RatingOfRecordService(RatingRepository ratings, ExternalRatingRepository externals,
                                 ExternalRatingAuthorisationRepository authorisations, RatingSystemModes modes,
                                 OriginationClient origination) {
        this.ratings = ratings;
        this.externals = externals;
        this.authorisations = authorisations;
        this.modes = modes;
        this.origination = origination;
    }

    /**
     * The resolution. {@code internal} is Helix's current row (null when unrated), {@code external} the CURRENT
     * mapped external grade (null when none), {@code authorisation} the AUTHORISED override / fallback on record
     * (null when none). {@code figures} is what capital / pricing use: the Helix row itself in the INTERNAL lane,
     * a transient (never persisted) rating in the EXTERNAL lane, null when the lane has no rating of record.
     */
    public record OfRecord(String reference, RatingSystemModes.Mode mode, String lane, String flag, Rating internal,
                           ExternalRating external, ExternalRatingAuthorisation authorisation, Rating figures,
                           String noneReason) {
        public boolean externalLane() {
            return LANE_EXTERNAL.equals(lane);
        }
    }

    public OfRecord resolve(String reference) {
        Rating internal = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        java.util.List<ExternalRating> ingested = externals.findByApplicationReferenceOrderByIdDesc(reference);
        ExternalRating latestAny = ingested.isEmpty() ? null : ingested.get(0);
        ExternalRating current = ingested.stream()
                .filter(e -> "CURRENT".equals(e.getStatus()) && e.getMappedGrade() != null)
                .findFirst().orElse(null);
        String jurisdiction = internal != null && internal.getJurisdiction() != null ? internal.getJurisdiction()
                : latestAny != null && latestAny.getJurisdiction() != null ? latestAny.getJurisdiction() : null;
        if (jurisdiction == null && (internal != null || latestAny != null)) {
            try {
                jurisdiction = origination.creditInputs(reference).jurisdiction();
            } catch (RuntimeException e) {
                jurisdiction = null;   // unreadable: the built-in default (INTERNAL) applies, stated by the basis
            }
        }
        RatingSystemModes.Mode mode = modes.modeFor(jurisdiction);
        if (!mode.external()) {
            return new OfRecord(reference, mode, LANE_INTERNAL, FLAG_INTERNAL, internal, current, null, internal,
                    internal == null ? "No rating for " + reference + " — rate the deal first" : null);
        }
        ExternalRatingAuthorisation auth = authorisations.findByApplicationReferenceOrderByIdDesc(reference).stream()
                .filter(a -> "AUTHORISED".equals(a.getStatus())).findFirst().orElse(null);
        if (auth != null) {
            String flag = "FALLBACK".equals(auth.getKind()) ? FLAG_FALLBACK : FLAG_OVERRIDE;
            return new OfRecord(reference, mode, LANE_EXTERNAL, flag, internal, current, auth,
                    transientOf(reference, auth, current, internal), null);
        }
        if (current != null) {
            return new OfRecord(reference, mode, LANE_EXTERNAL, FLAG_EXTERNAL, internal, current, null,
                    transientOf(current, internal), null);
        }
        return new OfRecord(reference, mode, LANE_EXTERNAL, FLAG_EXTERNAL, internal, null, null, null,
                "No external rating of record for " + reference + ": " + jurisdiction + " is EXTERNAL_OF_RECORD"
                        + " (system " + (mode.systemCode() == null ? "not named" : mode.systemCode()) + ") and no"
                        + " mapped grade from it is on record — request one, or authorise a fallback to Helix's"
                        + " confirmed rating when the system has insufficient data or is unavailable");
    }

    // ----------------------------------------------------------------------------------------------- figures

    private static Rating transientOf(ExternalRating e, Rating internal) {
        Rating r = base(e.getApplicationReference(), e.getCounterpartyRef(), e.getSegment(), e.getJurisdiction(),
                internal);
        r.setModelGrade(e.getMappedGrade());
        r.setFinalGrade(e.getMappedGrade());
        r.setPd(e.getPd() == null ? 0d : e.getPd());
        r.setLgd(e.getLgd() == null ? 0d : e.getLgd());
        r.setEad(e.getEad() == null ? 0d : e.getEad());
        r.setConfirmed("APPROVED".equals(e.getApprovalStatus()));
        r.setPdPackCode(e.getPdPackCode());
        r.setPdPackVersion(e.getPdPackVersion());
        r.setCreatedAt(e.getReceivedAt());
        return r;
    }

    private static Rating transientOf(String reference, ExternalRatingAuthorisation a, ExternalRating e,
                                      Rating internal) {
        Rating r = base(reference, a.getCounterpartyRef(), e != null ? e.getSegment()
                : internal != null ? internal.getSegment() : null, a.getJurisdiction(), internal);
        r.setFinalGrade(a.getGrade());
        r.setModelGrade("FALLBACK".equals(a.getKind()) && internal != null ? internal.getModelGrade()
                : e != null ? e.getMappedGrade() : a.getGrade());
        r.setPd(a.getPd());
        r.setLgd(a.getLgd());
        r.setEad(a.getEad());
        r.setOverridden("OVERRIDE".equals(a.getKind()));
        r.setConfirmed(true);
        r.setCreatedAt(createdAtOf(a, e, internal));
        return r;
    }

    private static Rating base(String reference, String counterpartyRef, String segment, String jurisdiction,
                               Rating internal) {
        Rating r = new Rating();
        r.setApplicationReference(reference);
        r.setCounterpartyRef(counterpartyRef != null ? counterpartyRef
                : internal == null ? null : internal.getCounterpartyRef());
        r.setSegment(segment != null ? segment : internal == null ? null : internal.getSegment());
        r.setJurisdiction(jurisdiction);
        return r;
    }

    /**
     * When the figures of an authorisation were formed: an override's external grade was computed on the spread
     * at ITS receipt, a fallback's Helix row on the spread at ITS computation — so routing's staleness check reads
     * the figure's own time, never the later authorisation's.
     */
    private static Instant createdAtOf(ExternalRatingAuthorisation a, ExternalRating e, Rating internal) {
        if ("FALLBACK".equals(a.getKind())) {
            return internal != null && internal.getId() != null && internal.getId().equals(a.getInternalRatingId())
                    ? internal.getCreatedAt() : a.getProposedAt();
        }
        return e != null && e.getId().equals(a.getExternalRatingId()) ? e.getReceivedAt() : a.getProposedAt();
    }

    // --------------------------------------------------------------------------------------------- views

    /**
     * The {@code rating} the summary carries in the EXTERNAL lane: the same field names as a Helix rating row, a
     * figure nobody stated left out (never shown as 0), plus the lane, the flag and where each figure came from.
     */
    public Map<String, Object> externalRatingView(OfRecord o) {
        if (o.figures() == null) return null;
        Rating f = o.figures();
        ExternalRating e = o.external();
        ExternalRatingAuthorisation a = o.authorisation();
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("applicationReference", o.reference());
        m.put("counterpartyRef", f.getCounterpartyRef());
        m.put("segment", f.getSegment());
        m.put("jurisdiction", f.getJurisdiction());
        m.put("lane", o.lane());
        m.put("ratingOfRecordFlag", o.flag());
        m.put("finalGrade", f.getFinalGrade());
        m.put("modelGrade", f.getModelGrade());
        m.put("pd", f.getPd());
        m.put("lgd", f.getLgd());
        m.put("ead", f.getEad());
        boolean fallback = a != null && "FALLBACK".equals(a.getKind());
        Rating helix = o.internal();
        if (fallback && helix != null) m.put("modelScore", helix.getModelScore());
        m.put("overridden", f.isOverridden());
        m.put("escalated", false);
        m.put("confirmed", f.isConfirmed());
        Map<String, Object> sb = new LinkedHashMap<>();
        if (a != null) {
            m.put("reasonCode", a.getReasonCode());
            m.put("overrideNote", a.getReason());
            m.put("overriddenBy", "OVERRIDE".equals(a.getKind()) ? a.getProposedBy() : null);
            m.put("confirmedBy", a.getDecidedBy());
            m.put("confirmedAt", a.getDecidedAt());
            sb.put("gradeSource", fallback ? FLAG_FALLBACK : FLAG_OVERRIDE);
            sb.put("pdSource", a.getPdSource());
            sb.put("lgdSource", fallback ? "HELIX_INTERNAL" : e == null ? null : e.getLgdSource());
            sb.put("authorisation", authorisationView(a));
        } else {
            m.put("confirmedBy", e.getApprovedBy() == null ? null : e.getSystemCode() + ":" + e.getApprovedBy());
            m.put("confirmedAt", e.getRatedAt());
            sb.put("gradeSource", "EXTERNAL_OF_RECORD");
            sb.put("pdSource", pdSourceLabel(e));
            sb.put("lgdSource", lgdSourceLabel(e));
        }
        if (e != null) {
            sb.put("systemCode", e.getSystemCode());
            sb.put("systemGrade", e.getSystemGrade());
            sb.put("externalRef", e.getExternalRef());
            sb.put("externalRatingId", e.getId());
            sb.put("systemApprovalStatus", e.getApprovalStatus());
        }
        m.put("pdPackCode", fallback && helix != null ? helix.getPdPackCode() : e == null ? null : e.getPdPackCode());
        m.put("pdPackVersion", fallback && helix != null ? helix.getPdPackVersion()
                : e == null ? null : e.getPdPackVersion());
        m.put("calibrationSource", fallback && helix != null ? helix.getCalibrationSource()
                : e != null && "EXTERNAL_SYSTEM".equals(e.getPdSource()) ? "EXTERNAL_SYSTEM" : "RULE_PACK");
        m.put("scoreBreakdown", sb);
        m.put("createdAt", f.getCreatedAt());
        return m;
    }

    /** The {@code ratingOfRecord} block of the summary: lane, flag, mode and the other lane's grade. */
    public Map<String, Object> block(OfRecord o) {
        Map<String, Object> b = new LinkedHashMap<>();
        b.put("mode", o.mode().mode());
        b.put("modeBasis", o.mode().basis());
        b.put("jurisdiction", o.mode().jurisdiction());
        b.put("systemCode", o.mode().systemCode());
        b.put("lane", o.lane());
        b.put("flag", o.flag());
        b.put("finalGrade", o.figures() == null ? null : o.figures().getFinalGrade());
        b.put("externalRatingId", o.external() == null ? null : o.external().getId());
        b.put("authorisationId", o.authorisation() == null ? null : o.authorisation().getId());
        b.put("noneReason", o.noneReason());
        Map<String, Object> ch = new LinkedHashMap<>();
        if (o.externalLane()) {
            ch.put("lane", LANE_INTERNAL);
            ch.put("role", "CHALLENGER");
            Rating h = o.internal();
            ch.put("ratingId", h == null ? null : h.getId());
            ch.put("finalGrade", h == null ? null : h.getFinalGrade());
            ch.put("modelGrade", h == null ? null : h.getModelGrade());
            ch.put("pd", h == null ? null : h.getPd());
            ch.put("confirmed", h == null ? null : h.isConfirmed());
        } else {
            ch.put("lane", LANE_EXTERNAL);
            ch.put("role", "REFERENCE");
            ExternalRating e = o.external();
            ch.put("externalRatingId", e == null ? null : e.getId());
            ch.put("systemCode", e == null ? null : e.getSystemCode());
            ch.put("systemGrade", e == null ? null : e.getSystemGrade());
            ch.put("finalGrade", e == null ? null : e.getMappedGrade());
            ch.put("pd", e == null ? null : e.getPd());
        }
        b.put("other", ch);
        return b;
    }

    public static Map<String, Object> authorisationView(ExternalRatingAuthorisation a) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", a.getId());
        m.put("kind", a.getKind());
        m.put("status", a.getStatus());
        m.put("grade", a.getGrade());
        m.put("pd", a.getPd());
        m.put("pdSource", a.getPdSource());
        m.put("reasonCode", a.getReasonCode());
        m.put("reason", a.getReason());
        m.put("proposedBy", a.getProposedBy());
        m.put("proposedAt", a.getProposedAt());
        m.put("decidedBy", a.getDecidedBy());
        m.put("decidedAt", a.getDecidedAt());
        m.put("externalRatingId", a.getExternalRatingId());
        m.put("internalRatingId", a.getInternalRatingId());
        return m;
    }

    static String pdSourceLabel(ExternalRating e) {
        if ("EXTERNAL_SYSTEM".equals(e.getPdSource())) return "EXTERNAL_SYSTEM:" + e.getSystemCode();
        return e.getPdPackCode() == null ? e.getPdSource() : e.getPdPackCode() + " v" + e.getPdPackVersion();
    }

    static String lgdSourceLabel(ExternalRating e) {
        if ("EXTERNAL_SYSTEM".equals(e.getLgdSource())) return "EXTERNAL_SYSTEM:" + e.getSystemCode();
        return e.getLgdPackCode() == null ? e.getLgdSource() : e.getLgdPackCode() + " v" + e.getLgdPackVersion();
    }
}
