package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.MemoSourcesClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.entity.CadCase;
import com.helix.decision.entity.ConditionPrecedent;
import com.helix.decision.entity.Covenant;
import com.helix.decision.entity.CovenantSchedule;
import com.helix.decision.entity.Deviation;
import com.helix.decision.repo.CadCaseRepository;
import com.helix.decision.repo.ConditionPrecedentRepository;
import com.helix.decision.repo.CovenantRepository;
import com.helix.decision.repo.CovenantScheduleRepository;
import com.helix.decision.repo.DeviationRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The renewal pack's reads (U1 lane b), shared by the figures package ({@code cps.assessment},
 * {@code cps.prior_conditions}, {@code cps.projection_validation}) and the credit proposal (the RENEWAL_CAM sections
 * and the core-banking part of {@code account_conduct}). Every read quotes its owner verbatim; a read that holds
 * nothing, or cannot be read, is NOT_STATED with the reason — never a 0, never a failure of the whole document.
 * Nothing here writes, audits or moves a figure of record.
 */
@Component
public class RenewalPackReads {

    public static final String NOT_INSTALLED = "projection validation is not installed";
    public static final String NOT_A_RENEWAL = "not a renewal";
    /**
     * A copy-from source of ANOTHER counterparty (U1 integration B1). Origination copies a structure from any deal, so
     * a copy is a renewal's prior deal only when both applications name the same counterparty: the rule lane c's
     * {@code ProjectionValidationService} applies, in the same words.
     */
    public static final String NOT_THIS_COUNTERPARTY = "not a renewal of this counterparty";
    /** A copy-from source whose counterparty could not be compared (an application unreadable, or naming none). */
    public static final String NOT_STATABLE = "not a renewal that can be stated";
    public static final String ASSESSMENT_PATH = "/api/assessments/{r}/of-record";
    public static final String PROJECTION_VALIDATION_PATH = "/api/risk/{r}/projection-validation";

    /** One quoted read: {@code body} verbatim when stated, else the reason it is not. */
    public record Quoted(boolean stated, JsonNode body, String reason, String endpoint) {
    }

    /** The prior deal's conditions, covenants and CAD deviations / waivers, each row quoted with its status. */
    public record Prior(String priorReference, List<Map<String, Object>> rows, String reason) {
        public boolean stated() {
            return priorReference != null && reason == null;
        }
    }

    /** The obligor's core-banking account conduct (portfolio-service's per-obligor read) or the stated gap. */
    public record Conduct(String counterpartyRef, JsonNode body, String note) {
    }

    /**
     * Every renewal-pack read of one deal, taken together by the caller BEFORE a transaction opens (the credit
     * proposal's sections read it from here, so no upstream call runs while the proposal holds the single
     * connection).
     */
    public record Pack(Quoted assessment, Prior prior, Quoted projectionValidation, Conduct conduct) {
    }

    /**
     * All four reads for {@code ref}; HTTP, so never call it inside a transaction. The renewal check runs once and
     * gates both sections that read the prior deal (its conditions, and the validation of its projection).
     */
    public Pack pack(String ref) {
        Renewal r = renewal(ref);
        return new Pack(assessment(ref), priorConditions(r), projectionValidation(ref, r), accountConduct(ref));
    }

    private final UpstreamClient upstream;
    private final ConditionPrecedentRepository cps;
    private final CovenantRepository covenants;
    private final CovenantScheduleRepository schedules;
    private final CadCaseRepository cadCases;
    private final DeviationRepository deviations;
    private final ObjectMapper json;
    private final TransactionTemplate readTx;
    @Autowired(required = false)
    private MemoSourcesClient sources;

    public RenewalPackReads(UpstreamClient upstream, ConditionPrecedentRepository cps, CovenantRepository covenants,
                            CovenantScheduleRepository schedules, CadCaseRepository cadCases,
                            DeviationRepository deviations, ObjectMapper json, PlatformTransactionManager txm) {
        this.upstream = upstream;
        this.cps = cps;
        this.covenants = covenants;
        this.schedules = schedules;
        this.cadCases = cadCases;
        this.deviations = deviations;
        this.json = json;
        this.readTx = new TransactionTemplate(txm);
        this.readTx.setReadOnly(true);
    }

    // ---------------------------------------------------------------------------------------- assessment

    /** risk-service's facility assessment of record (the latest CONFIRMED version); its 404 means none is confirmed. */
    public Quoted assessment(String ref) {
        String ep = "/risk" + ASSESSMENT_PATH.replace("{r}", ref);
        UpstreamClient.StatusRead r = upstream.riskRead(ASSESSMENT_PATH, ref);
        if (r.ok()) return new Quoted(true, r.body(), null, ep);
        if (r.status() == 404) {
            return new Quoted(false, null, "risk-service holds no confirmed facility assessment of record for " + ref
                    + " (" + r.reason() + ")", ep);
        }
        return new Quoted(false, null, "risk-service's assessment-of-record read could not be read: " + r.reason(), ep);
    }

    // ---------------------------------------------------------------------------------------- projection validation

    /** {@link #projectionValidation(String, Renewal)} with the renewal check read here. */
    public Quoted projectionValidation(String ref) {
        return projectionValidation(ref, renewal(ref));
    }

    /**
     * risk-service's projection validation (projected lines against the actuals of record), verbatim. Its 404 means
     * the read is not installed on this deployment; any other non-200 is NOT_STATED with the upstream's reason. A
     * copy-from source that is not a renewal of this counterparty ({@link Renewal#sourceRefused}) is NOT_STATED with
     * that reason and risk is not asked: the pack never presents another obligor's projection beside this deal.
     */
    public Quoted projectionValidation(String ref, Renewal renewal) {
        String ep = "/risk" + PROJECTION_VALIDATION_PATH.replace("{r}", ref);
        if (renewal != null && renewal.sourceRefused()) return new Quoted(false, null, renewal.reason(), ep);
        UpstreamClient.StatusRead r = upstream.riskRead(PROJECTION_VALIDATION_PATH, ref);
        if (r.ok()) return new Quoted(true, r.body(), null, ep);
        if (r.status() == 404) return new Quoted(false, null, NOT_INSTALLED, ep);
        return new Quoted(false, null, "risk-service's projection-validation read could not be read: " + r.reason(), ep);
    }

    // ---------------------------------------------------------------------------------------- prior conditions

    /**
     * The deal this one renews, or the reason none. {@code copiedFrom} is origination's
     * {@code structure.copiedFromReference} as read (null when the structure names none or could not be read);
     * {@code priorReference} is set only when that source is a deal of the SAME counterparty, and {@code reason} says
     * why not otherwise.
     */
    public record Renewal(String priorReference, String reason, String copiedFrom) {
        /** A copy-from source that is not a renewal of this counterparty, or whose counterparty could not be compared. */
        public boolean sourceRefused() {
            return copiedFrom != null && priorReference == null;
        }
    }

    /** Reads the structure's copy-from source, then {@link #renewalOf}. HTTP; never inside a transaction. */
    public Renewal renewal(String ref) {
        if (sources == null) return new Renewal(null, "the renewal source could not be read here", null);
        String copied;
        try {
            JsonNode st = sources.structure(ref);
            JsonNode c = st == null ? null : st.path("structure").get("copiedFromReference");
            copied = c == null || c.isNull() || c.asText().isBlank() ? null : c.asText();
        } catch (ApiException e) {
            return new Renewal(null, "the deal structure could not be read: " + e.getMessage(), null);
        }
        return copied == null ? new Renewal(null, NOT_A_RENEWAL, null) : renewalOf(ref, copied);
    }

    /**
     * Whether {@code copiedFrom} (the structure's copy-from source) is a renewal of THIS counterparty: both
     * applications are read through origination and their {@code counterpartyRef} compared (trimmed, case-insensitive,
     * as lane c's projection validation compares them). A different counterparty is {@link #NOT_THIS_COUNTERPARTY}
     * naming both deals and both counterparties; an application that cannot be read, is not held, or names no
     * counterparty is {@link #NOT_STATABLE} with the reason (never a 5xx, never a guess). HTTP; never inside a
     * transaction.
     */
    public Renewal renewalOf(String ref, String copiedFrom) {
        if (copiedFrom == null || copiedFrom.isBlank()) return new Renewal(null, NOT_A_RENEWAL, null);
        String prior = copiedFrom.strip();
        if (sources == null) {
            return new Renewal(null, NOT_STATABLE + ": the applications of " + ref + " and of its source " + prior
                    + " could not be read here", prior);
        }
        String ownCp;
        String priorCp;
        try {
            JsonNode own = sources.application(ref);
            if (own == null) {
                return new Renewal(null, NOT_STATABLE + ": origination-service holds no application " + ref, prior);
            }
            JsonNode src = sources.application(prior);
            if (src == null) {
                return new Renewal(null, NOT_STATABLE + ": " + ref + " is copied from " + prior
                        + ", which origination-service does not hold", prior);
            }
            ownCp = counterpartyRef(own);
            priorCp = counterpartyRef(src);
        } catch (ApiException e) {
            return new Renewal(null, NOT_STATABLE + ": " + e.getMessage(), prior);
        } catch (RuntimeException e) {
            return new Renewal(null, NOT_STATABLE + ": the applications of " + ref + " and " + prior
                    + " could not be read: " + UpstreamErrors.reason("origination-service", e), prior);
        }
        if (ownCp == null || priorCp == null) {
            return new Renewal(null, NOT_STATABLE + ": " + ref + " or its source " + prior + " names no counterparty",
                    prior);
        }
        if (!ownCp.equalsIgnoreCase(priorCp)) {
            return new Renewal(null, NOT_THIS_COUNTERPARTY + ": " + ref + " (" + ownCp + ") is copied from " + prior
                    + ", a deal of " + priorCp + "; another obligor's conditions, covenants and projections are never "
                    + "quoted as this deal's", prior);
        }
        return new Renewal(prior, null, prior);
    }

    private static String counterpartyRef(JsonNode application) {
        JsonNode c = application.get("counterpartyRef");
        String s = c == null || c.isNull() ? null : c.asText().strip();
        return s == null || s.isEmpty() ? null : s;
    }

    public Prior priorConditions(String ref) {
        return priorConditions(renewal(ref));
    }

    /** The prior deal's conditions when {@code r} names one (a renewal of this counterparty), else NOT_STATED. */
    public Prior priorConditions(Renewal r) {
        return priorConditions(r.priorReference(), r.reason());
    }

    /**
     * The prior deal's sanction conditions precedent, covenants (with their tracking schedule's state) and CAD
     * deviations / waivers, from decision-service's own registers. Each row quotes the register's own state
     * ({@code registerStatus}) beside the pack's reading of it ({@code status}: MET / BREACHED / WAIVED / OPEN /
     * NOT_STATED). With no prior deal the whole section is NOT_STATED with {@code noPriorReason}.
     */
    public Prior priorConditions(String priorRef, String noPriorReason) {
        if (priorRef == null) return new Prior(null, List.of(), noPriorReason == null ? NOT_A_RENEWAL : noPriorReason);
        List<Map<String, Object>> rows = readTx.execute(st -> {
            List<Map<String, Object>> out = new ArrayList<>();
            List<ConditionPrecedent> cpList = cps.findByApplicationReferenceOrderByIdAsc(priorRef);
            String cpEp = "/decision/api/cps/" + priorRef;
            for (int i = 0; i < cpList.size(); i++) {
                ConditionPrecedent c = cpList.get(i);
                out.add(row("CONDITION_PRECEDENT", c.getCode(), c.getFacilityRef(), c.getTitle(), c.getStatus(),
                        cpStatus(c.getStatus()), cpEp, "/" + i));
            }
            List<Covenant> covList = covenants.findByApplicationReference(priorRef);
            List<CovenantSchedule> schedList = schedules.findByApplicationReferenceOrderByCurrentDueDateAsc(priorRef);
            String covEp = "/decision/api/decisions/" + priorRef + "/covenants";
            String trEp = "/decision/api/covenants/tracking/" + priorRef;
            for (int i = 0; i < covList.size(); i++) {
                Covenant c = covList.get(i);
                // The covenant's tracking state is its latest schedule (the highest id), as the tracking register
                // holds it; a covenant with no schedule has no tracking state (NOT_STATED).
                Integer at = null;
                CovenantSchedule latest = null;
                for (int j = 0; j < schedList.size(); j++) {
                    CovenantSchedule s = schedList.get(j);
                    if (c.getId().equals(s.getCovenantId()) && (latest == null || s.getId() > latest.getId())) {
                        latest = s;
                        at = j;
                    }
                }
                String text = c.getMetric() + " " + c.getOperator() + " " + plain(c.getThreshold())
                        + (c.getTestFrequency() == null ? "" : ", tested " + c.getTestFrequency());
                Map<String, Object> rw = row("COVENANT", String.valueOf(c.getId()), null, text,
                        latest == null ? null : latest.getStatus(), covenantStatus(latest == null ? null : latest.getStatus()),
                        latest == null ? covEp : trEp, latest == null ? "/" + i : "/" + at);
                out.add(rw);
            }
            List<CadCase> cases = cadCases.findByApplicationRefOrderByIdAsc(priorRef);
            for (CadCase cc : cases) {
                List<Deviation> devs = deviations.findByCadCaseIdOrderByCreatedAtDesc(cc.getId());
                String devEp = "/decision/api/cad/cases/" + cc.getId();
                for (int i = 0; i < devs.size(); i++) {
                    Deviation d = devs.get(i);
                    out.add(row("CAD_" + (d.getType() == null ? "DEVIATION" : d.getType()), String.valueOf(d.getId()),
                            null, d.getReason(), d.getStatus(), deviationStatus(d.getStatus()), devEp,
                            "/deviations/" + i));
                }
            }
            return out;
        });
        return new Prior(priorRef, rows, null);
    }

    private Map<String, Object> row(String kind, String reference, String facilityRef, String text,
                                    String registerStatus, String status, String endpoint, String pointer) {
        Map<String, Object> cells = new LinkedHashMap<>();
        cells.put("kind", json.getNodeFactory().textNode(kind));
        cells.put("reference", reference == null ? json.getNodeFactory().nullNode() : json.getNodeFactory().textNode(reference));
        cells.put("facilityRef", facilityRef == null ? json.getNodeFactory().nullNode() : json.getNodeFactory().textNode(facilityRef));
        cells.put("text", text == null ? json.getNodeFactory().nullNode() : json.getNodeFactory().textNode(text));
        cells.put("registerStatus", registerStatus == null ? json.getNodeFactory().nullNode()
                : json.getNodeFactory().textNode(registerStatus));
        cells.put("status", json.getNodeFactory().textNode(status));
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("pointer", pointer);
        r.put("endpoint", endpoint);
        r.put("cells", cells);
        return r;
    }

    /** OPEN · CLEARED · WAIVED · REJECTED · WITHDRAWN (ConditionPrecedent): only the three plain states are read. */
    static String cpStatus(String s) {
        if (s == null) return "NOT_STATED";
        return switch (s) {
            case "CLEARED" -> "MET";
            case "WAIVED" -> "WAIVED";
            case "OPEN" -> "OPEN";
            default -> "NOT_STATED";
        };
    }

    /** SCHEDULED · COMPLIANT · BREACHED · OVERDUE · WAIVED · EXTENDED (CovenantSchedule). */
    static String covenantStatus(String s) {
        if (s == null) return "NOT_STATED";
        return switch (s) {
            case "COMPLIANT" -> "MET";
            case "BREACHED" -> "BREACHED";
            case "WAIVED" -> "WAIVED";
            // not yet tested (an overdue test is not a breach of the threshold; the register's OVERDUE is quoted)
            case "SCHEDULED", "EXTENDED", "OVERDUE" -> "OPEN";
            default -> "NOT_STATED";
        };
    }

    /** PENDING_L1 · PENDING_L2 · APPROVED · REJECTED (CAD Deviation): an approved waiver / deviation is WAIVED. */
    static String deviationStatus(String s) {
        if (s == null) return "NOT_STATED";
        return switch (s) {
            case "APPROVED" -> "WAIVED";
            case "PENDING_L1", "PENDING_L2" -> "OPEN";
            default -> "NOT_STATED";
        };
    }

    private static String plain(double d) {
        return new java.math.BigDecimal(Double.toString(d)).stripTrailingZeros().toPlainString();
    }

    // ---------------------------------------------------------------------------------------- account conduct

    /**
     * The obligor's account conduct from portfolio-service's core-banking read, verbatim ({@code stated:true}), or
     * the stated gap: no counterparty named, nothing delivered (portfolio's own sentence), or the read failed.
     */
    public Conduct accountConduct(String ref) {
        if (sources == null) return new Conduct(null, null,
                "portfolio-service's account-conduct read could not be read here");
        String cpRef = null;
        try {
            JsonNode app = sources.application(ref);
            JsonNode c = app == null ? null : app.get("counterpartyRef");
            cpRef = c == null || c.isNull() || c.asText().isBlank() ? null : c.asText();
        } catch (ApiException e) {
            return new Conduct(null, null, "the application could not be read to name its counterparty: " + e.getMessage());
        }
        if (cpRef == null) return new Conduct(null, null, "the deal names no counterparty, so no account conduct can be read for it");
        try {
            JsonNode conduct = sources.accountConduct(cpRef);
            if (conduct == null || !conduct.path("stated").asBoolean(false)) {
                String note = conduct != null && conduct.hasNonNull("notStated") ? conduct.get("notStated").asText()
                        : "portfolio-service holds no account conduct for " + cpRef;
                return new Conduct(cpRef, null, note);
            }
            return new Conduct(cpRef, conduct, null);
        } catch (ApiException e) {
            return new Conduct(cpRef, null, "portfolio-service's account conduct could not be read: " + e.getMessage());
        }
    }
}
