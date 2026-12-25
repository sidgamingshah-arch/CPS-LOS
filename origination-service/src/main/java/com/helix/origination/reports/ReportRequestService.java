package com.helix.origination.reports;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.facility.AgencyPanelPolicy;
import com.helix.common.http.HelixRestClients;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.client.OriginationMasterClient.MasterRecordDto;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.CollateralRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import com.helix.origination.service.RmOfRecordRead;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;

/**
 * U4 lane c: third-party report REQUESTS assigned to an empanelled agency (origination {@code reports/}).
 *
 * <p>A request is a person's act holding {@link ProtectedAction#REPORT_REQUEST_ASSIGN} (the deal's RM does not hold it:
 * rotation keeps the valuer's choice away from the deal's owner). The kind decides the panel: VALUATION, STOCK_AUDIT
 * and INSPECTION go to {@code VALUATION_AGENCY}; LEGAL_TITLE and LIE have no panel master (409
 * {@code REPORT_KIND_HAS_NO_PANEL}); OTHER_LENDER_SANCTION is never assigned (400). The agency record is read STRICTLY
 * (an outage is 502, nothing written), the deal jurisdiction's record beating a global one; a record whose block fails
 * {@link AgencyPanelPolicy#problems} NOW is held (409 {@code AGENCY_RECORD_INVALID}). The request date is the
 * server's; {@link AgencyPanelPolicy#evaluate} judges it; then rotation (the record's own rule) counts the unbroken run
 * of this agency over the subject's most recent non-CANCELLED requests, under
 * {@code KeyedLock("report-request", counterpartyRef)} as the first statement of the transaction (a COUNTERPARTY
 * subject spans the counterparty's applications). One REQUESTED request per (deal, subject, kind); the partial unique
 * index is the backstop. Nothing here writes a collateral, report, finding or application.</p>
 */
@Service
public class ReportRequestService {

    static final String LOCK = KeyedLock.register("report-request");
    static final Set<String> PANEL_KINDS = AgencyPanelPolicy.VALUATION_KINDS;
    static final Set<String> NO_PANEL_KINDS = Set.of("LEGAL_TITLE", "LIE");
    static final String NEVER_ASSIGNED = "OTHER_LENDER_SANCTION";
    static final String NOT_STATED_ON_RECORD = "NOT_STATED_ON_RECORD";
    private static final Set<String> BODY_KEYS = Set.of("reportKind", "agencyKey", "collateralId", "note");
    private static final ObjectMapper JSON = new ObjectMapper();

    private final ThirdPartyReportRequestRepository requests;
    private final LoanApplicationRepository applications;
    private final CollateralRepository collaterals;
    private final OriginationMasterClient masters;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;
    private final RestClient counterpartyService;

    public ReportRequestService(ThirdPartyReportRequestRepository requests, LoanApplicationRepository applications,
                                CollateralRepository collaterals, OriginationMasterClient masters,
                                ActorDirectory directory, AuditService audit, KeyedLock keyedLock,
                                PlatformTransactionManager txm,
                                @Value("${helix.counterparty-service.base-url:http://localhost:8082}") String cpBase) {
        this.requests = requests;
        this.applications = applications;
        this.collaterals = collaterals;
        this.masters = masters;
        this.directory = directory;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
        // ENG-03: a named, bounded client for the RM-of-record read (3 s connect / 10 s read, overridable per client).
        this.counterpartyService = HelixRestClients.named("origination.report-request.counterparty")
                .defaults(java.time.Duration.ofSeconds(3), java.time.Duration.ofSeconds(10))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(cpBase);
    }

    // ============================================================================================ request

    public Map<String, Object> request(String ref, Map<String, Object> body, String actor) {
        String who = person(actor, "assigning a third-party report request");
        Map<String, Object> req = body == null ? Map.of() : body;
        for (String k : new java.util.TreeSet<>(req.keySet())) {
            if (k != null && k.toLowerCase(Locale.ROOT).contains("date")) {
                throw ApiException.badRequest("'" + k + "' is refused: the request date is the server's (today), never"
                        + " stated by the caller");
            }
            if (!BODY_KEYS.contains(k)) {
                throw ApiException.badRequest("'" + k + "' is not a report request field (allowed: "
                        + String.join(", ", new java.util.TreeSet<>(BODY_KEYS)) + ")");
            }
        }
        String kind = text(req.get("reportKind"));
        if (kind == null) throw ApiException.badRequest("reportKind is required");
        kind = kind.toUpperCase(Locale.ROOT);
        if (NEVER_ASSIGNED.equals(kind)) {
            throw ApiException.badRequest("reportKind " + NEVER_ASSIGNED + " is never assigned: another lender's sanction"
                    + " letter is the borrower's document, not an agency's report");
        }
        if (!ReportTextParser.KINDS.contains(kind)) {
            throw ApiException.badRequest("reportKind must be one of " + ReportTextParser.KINDS);
        }
        String agencyKey = text(req.get("agencyKey"));
        if (agencyKey == null) throw ApiException.badRequest("agencyKey is required: the agency record to assign");
        Long collateralId = longOrNull(req.get("collateralId"), "collateralId");
        String note = text(req.get("note"));
        if (note != null && note.length() > 1000) note = note.substring(0, 1000);

        LoanApplication app = applications.findByReference(ref)
                .orElseThrow(() -> ApiException.notFound("No application: " + ref));
        if (collateralId != null) {
            Collateral c = collaterals.findById(collateralId).orElse(null);
            if (c == null || !belongs(c, app)) {
                throw ApiException.badRequest("collateral " + collateralId + " is not on application " + ref
                        + " or held by its counterparty");
            }
        }
        if (NO_PANEL_KINDS.contains(kind)) {
            throw ApiException.conflict("REPORT_KIND_HAS_NO_PANEL: a " + kind + " report has no agency panel master in "
                    + "this release (only " + HumanText.sorted(PANEL_KINDS) + " are assigned, from "
                    + AgencyPanelPolicy.VALUATION_AGENCY + "); nothing was recorded");
        }
        String type = AgencyPanelPolicy.VALUATION_AGENCY;
        List<MasterRecordDto> all = masters.listActiveStrict(type);   // strict, before the transaction
        MasterRecordDto rec = resolve(all, agencyKey, app.getJurisdiction(), true);
        List<String> problems = AgencyPanelPolicy.problems(type, rec.payload());
        if (!problems.isEmpty()) {
            throw ApiException.conflict("AGENCY_RECORD_INVALID: " + type + " '" + agencyKey + "' v" + rec.version()
                    + " does not pass its empanelment schema now (" + HumanText.list(problems) + "), so it is held and"
                    + " not assigned; nothing was recorded");
        }
        LocalDate today = LocalDate.now();
        AgencyPanelPolicy.Verdict verdict = AgencyPanelPolicy.evaluate(type, rec.payload(), kind, today);
        if (!verdict.empanelled()) {
            throw ApiException.conflict(verdict.code() + ": " + type + " '" + agencyKey + "' cannot be assigned a "
                    + kind + " report on " + today + " — " + verdict.reason() + "; nothing was recorded");
        }
        AgencyPanelPolicy.Rotation rotation = AgencyPanelPolicy.rotation(rec.payload());
        if (rotation != null && "COLLATERAL".equals(rotation.subject()) && collateralId == null) {
            throw ApiException.conflict("ROTATION_SUBJECT_NOT_STATED: " + type + " '" + agencyKey + "' rotates per "
                    + "collateral, and the request names no collateralId (nothing is counted against the deal instead);"
                    + " nothing was recorded");
        }
        // Decision 20 / u4c-backend-2: the deal's RM of record never chooses the agency, whatever other role they hold.
        // Read live and strictly (an outage is 502, nothing written); a counterparty naming no RM is not refused here.
        String rmId = RmOfRecordRead.read(counterpartyService, app.getCounterpartyId(),
                "the report request is refused; nothing was recorded");
        if (rmId != null && ActorIdentity.same(who, rmId)) {
            throw ApiException.forbiddenAutonomy("'" + who + "' is the RM of record of counterparty "
                    + app.getCounterpartyRef() + " (#" + app.getCounterpartyId() + "): the deal's owner never chooses "
                    + "the agency for a third-party report (rotation keeps valuer choice away from the owner, Decision"
                    + " 20), whatever other role they hold; nothing was recorded");
        }

        String counterpartyRef = app.getCounterpartyRef();
        String lockKey = counterpartyRef == null || counterpartyRef.isBlank() ? "application|" + ref : counterpartyRef;
        String subjectKey = collateralId == null ? ThirdPartyReportRequest.DEAL : String.valueOf(collateralId);
        final String fKind = kind;
        final String fNote = note;
        ThirdPartyReportRequest saved;
        try {
            saved = tx.execute(s -> {
                keyedLock.lock(LOCK, lockKey);   // first statement of the transaction
                for (ThirdPartyReportRequest o : requests.findByApplicationReferenceOrderByIdAsc(ref)) {
                    if (ThirdPartyReportRequest.REQUESTED.equals(o.getStatus()) && subjectKey.equals(o.getSubjectKey())
                            && fKind.equals(o.getReportKind())) {
                        throw open(ref, fKind, subjectKey, o.getId());
                    }
                }
                List<ThirdPartyReportRequest> history = history(counterpartyRef, ref);
                Map<String, Object> rotationBasis = rotationBasis(rotation, history, ref, subjectKey, agencyKey);
                if (rotation != null) {
                    int run = ((Number) rotationBasis.get("consecutive")).intValue();
                    if (run >= rotation.maxConsecutive()) {
                        // The agencies this same request would accept now (u4c-backend-3): each one's panel verdict
                        // AND its own rotation rule on its own subject, over the history just read.
                        List<String> alternatives = new ArrayList<>();
                        for (MasterRecordDto r : inScope(all, app.getJurisdiction()).values()) {
                            if (r.recordKey().equals(agencyKey)) continue;
                            if (check(type, r, fKind, today, history, ref, subjectKey, collateralId).eligible()) {
                                alternatives.add(r.recordKey());
                            }
                        }
                        throw ApiException.conflict("AGENCY_ROTATION_REQUIRED: " + type + " '" + agencyKey + "' has the "
                                + "last " + run + " consecutive request(s) for this " + rotation.subject().toLowerCase(Locale.ROOT)
                                + " (" + run + " / " + rotation.maxConsecutive() + " allowed); assign another agency"
                                + (alternatives.isEmpty() ? " (no other agency would be accepted for this " + fKind
                                + " request today)" : " — accepted for this request today: "
                                + String.join(", ", alternatives)) + ". Nothing was recorded");
                    }
                }
                ThirdPartyReportRequest r = new ThirdPartyReportRequest();
                r.setApplicationReference(ref);
                r.setApplicationId(app.getId());
                r.setCounterpartyRef(counterpartyRef);
                r.setCollateralId(collateralId);
                r.setSubjectKey(subjectKey);
                r.setReportKind(fKind);
                r.setAgencyType(type);
                r.setAgencyKey(agencyKey);
                r.setAgencyVersion(rec.version());
                r.setAgencyJurisdiction(blankToNull(rec.jurisdiction()));
                r.setAgencyName(cut(text(rec.payload() == null ? null : rec.payload().get("name")), 200));
                r.setRequestDate(today);
                r.setPanelBasis(write(verdict.basis()));
                r.setRotationBasis(write(rotationBasis));
                r.setStatus(ThirdPartyReportRequest.REQUESTED);
                r.setRequestedBy(who);
                r.setRequestedAt(Instant.now());
                r.setNote(fNote);
                ThirdPartyReportRequest out = requests.save(r);
                audit.human(who, "REPORT_REQUEST_ASSIGNED", "Application", ref,
                        "A " + fKind + " report was requested from " + type + " '" + agencyKey + "' v" + rec.version()
                                + " (empanelled on " + today + ")" + (collateralId == null ? ""
                                : " for collateral " + collateralId), detail(out));
                return out;
            });
        } catch (DataIntegrityViolationException e) {
            throw ApiException.conflict("REPORT_REQUEST_OPEN: a " + kind + " request for " + subjectKey + " of " + ref
                    + " is already open; nothing was recorded");
        }
        return view(saved, null);
    }

    // ============================================================================================ cancel

    public Map<String, Object> cancel(Long id, Map<String, Object> body, String actor) {
        String who = person(actor, "cancelling a third-party report request");
        String reason = text(body == null ? null : body.get("reason"));
        if (reason == null || reason.length() < 5) {
            throw ApiException.badRequest("reason is required (at least 5 characters): a cancelled request says why");
        }
        String why = cut(reason, 1000);
        ThirdPartyReportRequest pre = requests.findById(id)
                .orElseThrow(() -> ApiException.notFound("No report request #" + id));
        String lockKey = lockKeyOf(pre);   // the scalar key, read before the transaction
        ThirdPartyReportRequest out = tx.execute(s -> {
            keyedLock.lock(LOCK, lockKey);   // first statement of the transaction
            ThirdPartyReportRequest r = requests.findById(id)
                    .orElseThrow(() -> ApiException.notFound("No report request #" + id));
            if (!ThirdPartyReportRequest.REQUESTED.equals(r.getStatus())) {
                throw ApiException.conflict("REPORT_REQUEST_NOT_OPEN: report request #" + id + " is " + r.getStatus()
                        + "; only a REQUESTED request is cancelled");
            }
            r.setStatus(ThirdPartyReportRequest.CANCELLED);
            r.setCancelledBy(who);
            r.setCancelledAt(Instant.now());
            r.setCancelReason(why);
            ThirdPartyReportRequest saved = requests.save(r);
            Map<String, Object> d = detail(saved);
            d.put("reason", why);
            audit.human(who, "REPORT_REQUEST_CANCELLED", "Application", r.getApplicationReference(),
                    "Report request #" + id + " (" + r.getReportKind() + " from '" + r.getAgencyKey() + "') cancelled: "
                            + why, d);
            return saved;
        });
        return view(out, null);
    }

    /** The lock key a request's acts share: its counterparty, else its application (read as a scalar). */
    // ================================================================ the analyse link (Tier 2 item 9)

    /**
     * What an analysis links to: a REQUESTED request named by {@code requestId}, or (carried) the request a re-analysed
     * report was linked to. {@code lockKey} is the request's own scalar key, read before the transaction.
     */
    public record Link(Long requestId, String lockKey, String kind, String agencyKey, String agencyName, boolean carried,
                       Long previousReportId, Long collateralId) {
    }

    /**
     * The checks an analysis naming {@code requestId} passes BEFORE any read of the file: the request exists (404),
     * is on this application, of this kind and for this collateral (409 REPORT_REQUEST_MISMATCH naming the field), and
     * is REQUESTED (409 REPORT_REQUEST_NOT_OPEN). {@code requestId} with {@code reanalyse} is 400.
     */
    public Link precheck(String ref, Long requestId, String statedKind, Long collateralId, Boolean reanalyse) {
        if (Boolean.TRUE.equals(reanalyse)) {
            throw ApiException.badRequest("requestId and reanalyse are not stated together: a re-analysis carries the "
                    + "link of the report it supersedes");
        }
        ThirdPartyReportRequest r = requests.findById(requestId)
                .orElseThrow(() -> ApiException.notFound("No report request #" + requestId));
        if (!ref.equals(r.getApplicationReference())) {
            throw mismatch(requestId, "applicationReference", r.getApplicationReference(), ref);
        }
        if (statedKind != null && !statedKind.equals(r.getReportKind())) {
            throw mismatch(requestId, "reportKind", r.getReportKind(), statedKind);
        }
        if (!Objects.equals(r.getCollateralId(), collateralId)) {
            throw mismatch(requestId, "collateralId", r.getCollateralId() == null ? "none (the deal)"
                    : String.valueOf(r.getCollateralId()), collateralId == null ? "none (the deal)"
                    : String.valueOf(collateralId));
        }
        if (!ThirdPartyReportRequest.REQUESTED.equals(r.getStatus())) {
            throw notOpen(r);
        }
        return new Link(r.getId(), lockKeyOf(r), r.getReportKind(), r.getAgencyKey(), r.getAgencyName(), false, null,
                r.getCollateralId());
    }

    /** The link a re-analysis carries: the request the superseded report was linked to, or null. */
    public Link carried(List<Long> earlierRequestIds, List<Long> earlierReportIds) {
        for (int i = 0; i < earlierRequestIds.size(); i++) {
            Long rid = earlierRequestIds.get(i);
            if (rid == null) continue;
            ThirdPartyReportRequest r = requests.findById(rid).orElse(null);
            if (r == null) continue;
            return new Link(r.getId(), lockKeyOf(r), r.getReportKind(), r.getAgencyKey(), r.getAgencyName(), true,
                    earlierReportIds.get(i), r.getCollateralId());
        }
        return null;
    }

    /**
     * u4c-backend-4: a carried link is checked like a named one, BEFORE any read of the file: a stated kind other than
     * the request's, or a collateral other than the request's (null = the deal), is 409 REPORT_REQUEST_MISMATCH naming
     * the field, so a re-analysis never moves a request onto a report of another kind or subject.
     */
    public void checkCarried(Link link, String statedKind, Long collateralId) {
        if (statedKind != null && !statedKind.equals(link.kind())) {
            throw mismatch(link.requestId(), "reportKind", link.kind(), statedKind);
        }
        if (!Objects.equals(link.collateralId(), collateralId)) {
            throw mismatch(link.requestId(), "collateralId", link.collateralId() == null ? "none (the deal)"
                    : String.valueOf(link.collateralId()), collateralId == null ? "none (the deal)"
                    : String.valueOf(collateralId));
        }
    }

    /** The FIRST statement of the analyse transaction when it links: the request lock, then the request re-read. */
    public void lockAndRecheck(Link link) {
        keyedLock.lock(LOCK, link.lockKey());
        ThirdPartyReportRequest r = requests.findById(link.requestId())
                .orElseThrow(() -> ApiException.notFound("No report request #" + link.requestId()));
        if (!link.carried() && !ThirdPartyReportRequest.REQUESTED.equals(r.getStatus())) throw notOpen(r);
        if (link.carried() && !(ThirdPartyReportRequest.RECEIVED.equals(r.getStatus())
                && Objects.equals(r.getReportId(), link.previousReportId()))) {
            throw ApiException.conflict("REPORT_REQUEST_MOVED: report request #" + r.getId() + " no longer names report #"
                    + link.previousReportId() + "; nothing was persisted");
        }
    }

    /** In the analyse transaction, after the report is saved: the request is RECEIVED and names it. */
    public void received(Link link, Long reportId, String who) {
        ThirdPartyReportRequest r = requests.findById(link.requestId()).orElseThrow();
        r.setStatus(ThirdPartyReportRequest.RECEIVED);
        r.setReportId(reportId);
        ThirdPartyReportRequest saved = requests.save(r);
        Map<String, Object> d = detail(saved);
        d.put("reportId", reportId);
        if (link.carried()) d.put("previousReportId", link.previousReportId());
        audit.human(who, "REPORT_REQUEST_RECEIVED", "Application", r.getApplicationReference(),
                (link.carried() ? "Report request #" + r.getId() + " now names the re-analysed report #"
                        : "Report request #" + r.getId() + " was received as report #") + reportId, d);
    }

    private static ApiException mismatch(Long id, String field, String request, String analyse) {
        return ApiException.conflict("REPORT_REQUEST_MISMATCH: report request #" + id + " is for " + field + " "
                + request + ", the analysis states " + analyse + "; nothing was read or persisted");
    }

    private static ApiException notOpen(ThirdPartyReportRequest r) {
        return ApiException.conflict("REPORT_REQUEST_NOT_OPEN: report request #" + r.getId() + " is " + r.getStatus()
                + "; only a REQUESTED request receives a report");
    }

    static String lockKeyOf(ThirdPartyReportRequest r) {
        return r.getCounterpartyRef() == null || r.getCounterpartyRef().isBlank()
                ? "application|" + r.getApplicationReference() : r.getCounterpartyRef();
    }

    // ============================================================================================ reads

    public Map<String, Object> list(String ref) {
        LoanApplication app = applications.findByReference(ref)
                .orElseThrow(() -> ApiException.notFound("No application: " + ref));
        NowRead now = nowRead();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", ref);
        out.put("requests", requests.findByApplicationReferenceOrderByIdAsc(app.getReference()).stream()
                .map(r -> view(r, now)).toList());
        if (now.error() != null) out.put("agencyNowNotStated", now.error());
        return out;
    }

    public Map<String, Object> get(Long id) {
        ThirdPartyReportRequest r = requests.findById(id)
                .orElseThrow(() -> ApiException.notFound("No report request #" + id));
        return view(r, nowRead());
    }

    /**
     * The next-agency proposal (Tier 2): a deterministic, read-only advisory. Every in-scope record of the panel with
     * its panel and rotation verdict for today; the proposal is the EMPANELLED one within rotation that was least
     * recently assigned for the subject (never assigned first), ties by record key. Writes nothing; a person still
     * requests.
     */
    public Map<String, Object> nextAgency(String ref, String reportKind, Long collateralId) {
        LoanApplication app = applications.findByReference(ref)
                .orElseThrow(() -> ApiException.notFound("No application: " + ref));
        String kind = reportKind == null ? null : reportKind.strip().toUpperCase(Locale.ROOT);
        if (kind == null || !PANEL_KINDS.contains(kind)) {
            throw ApiException.badRequest("reportKind must be one of " + HumanText.sorted(PANEL_KINDS)
                    + " (the kinds with an agency panel)");
        }
        if (collateralId != null) {
            Collateral c = collaterals.findById(collateralId).orElse(null);
            if (c == null || !belongs(c, app)) {
                throw ApiException.badRequest("collateral " + collateralId + " is not on application " + ref);
            }
        }
        String type = AgencyPanelPolicy.VALUATION_AGENCY;
        LocalDate today = LocalDate.now();
        String subjectKey = collateralId == null ? ThirdPartyReportRequest.DEAL : String.valueOf(collateralId);
        List<ThirdPartyReportRequest> history = app.getCounterpartyRef() == null ? List.of()
                : requests.findByCounterpartyRefOrderByIdDesc(app.getCounterpartyRef());
        List<Map<String, Object>> rows = new ArrayList<>();
        Map<String, Object> best = null;
        long bestLast = Long.MAX_VALUE;
        for (MasterRecordDto r : inScope(masters.listActiveStrict(type), app.getJurisdiction()).values()) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("agencyKey", r.recordKey());
            row.put("agencyVersion", r.version());
            row.put("agencyName", text(r.payload() == null ? null : r.payload().get("name")));
            Check ck = check(type, r, kind, today, history, ref, subjectKey, collateralId);
            row.put("panel", ck.panel());
            row.put("reason", ck.reason());
            if (ck.rotation() != null) row.put("rotation", ck.rotation());
            if (ck.consecutive() != null) {
                row.put("consecutive", ck.consecutive());
                row.put("maxConsecutive", ck.maxConsecutive());
            }
            boolean eligible = ck.eligible();
            long last = -1;   // the id of the latest non-cancelled request of this agency for the subject (-1 = never)
            for (ThirdPartyReportRequest h : subjectRequests(history, collateralId == null ? "COUNTERPARTY"
                    : "COLLATERAL", ref, subjectKey)) {
                if (h.getAgencyKey().equals(r.recordKey())) {
                    last = h.getId();
                    break;
                }
            }
            row.put("lastAssignedRequestId", last < 0 ? null : last);
            row.put("eligible", eligible);
            rows.add(row);
            if (eligible && (best == null || last < bestLast)) {
                best = row;
                bestLast = last;
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", ref);
        out.put("reportKind", kind);
        out.put("subjectKey", subjectKey);
        out.put("evaluatedOn", today.toString());
        out.put("basis", "DETERMINISTIC");
        out.put("advisory", true);
        out.put("proposal", best == null ? null : best.get("agencyKey"));
        if (best == null) out.put("reason", "No agency is empanelled for " + kind + " today within its rotation");
        out.put("agencies", rows);
        out.put("note", "A proposal only: nothing is assigned until a person requests a report.");
        return out;
    }

    // ============================================================================================ helpers

    private record NowRead(List<MasterRecordDto> records, String error) {
    }

    private NowRead nowRead() {
        try {
            return new NowRead(masters.listActiveStrict(AgencyPanelPolicy.VALUATION_AGENCY), null);
        } catch (ApiException e) {
            return new NowRead(null, e.getMessage());
        }
    }

    /** One agency's eligibility for a request now: its schema, its panel verdict, then its own rotation rule. */
    record Check(String panel, String reason, String rotation, Integer consecutive, Integer maxConsecutive,
                 boolean eligible) {
    }

    /**
     * The ONE per-agency eligibility rule, used by the proposal ({@link #nextAgency}) and by a rotation refusal's list
     * of alternatives: no schema problem, empanelled for the kind today, its rotation subject stated, and its run on
     * its own subject below {@code maxConsecutive}.
     */
    static Check check(String type, MasterRecordDto r, String kind, LocalDate today,
                       List<ThirdPartyReportRequest> history, String ref, String subjectKey, Long collateralId) {
        List<String> problems = AgencyPanelPolicy.problems(type, r.payload());
        if (!problems.isEmpty()) {
            return new Check("AGENCY_RECORD_INVALID", HumanText.list(problems), null, null, null, false);
        }
        AgencyPanelPolicy.Verdict v = AgencyPanelPolicy.evaluate(type, r.payload(), kind, today);
        boolean eligible = v.empanelled();
        AgencyPanelPolicy.Rotation rot = AgencyPanelPolicy.rotation(r.payload());
        if (rot == null) return new Check(v.code(), v.reason(), NOT_STATED_ON_RECORD, null, null, eligible);
        if ("COLLATERAL".equals(rot.subject()) && collateralId == null) {
            return new Check(v.code(), v.reason(), "ROTATION_SUBJECT_NOT_STATED", null, null, false);
        }
        int run = run(subjectRequests(history, rot.subject(), ref, subjectKey), r.recordKey());
        boolean over = run >= rot.maxConsecutive();
        return new Check(v.code(), v.reason(), over ? "AGENCY_ROTATION_REQUIRED" : "WITHIN_ROTATION", run,
                rot.maxConsecutive(), eligible && !over);
    }

    /** The rotation history: the counterparty's requests, else (no counterparty reference) the application's. */
    private List<ThirdPartyReportRequest> history(String counterpartyRef, String ref) {
        return counterpartyRef == null || counterpartyRef.isBlank()
                ? requests.findByApplicationReferenceOrderByIdDesc(ref)
                : requests.findByCounterpartyRefOrderByIdDesc(counterpartyRef);
    }

    /** The rotation basis: the rule and the run of this agency over the subject's latest non-cancelled requests. */
    private Map<String, Object> rotationBasis(AgencyPanelPolicy.Rotation rotation,
                                              List<ThirdPartyReportRequest> history, String ref,
                                              String subjectKey, String agencyKey) {
        Map<String, Object> m = new LinkedHashMap<>();
        if (rotation == null) {
            m.put("rule", NOT_STATED_ON_RECORD);
            m.put("consecutive", 0);
            return m;
        }
        List<ThirdPartyReportRequest> subject = subjectRequests(history, rotation.subject(), ref, subjectKey);
        int run = run(subject, agencyKey);
        m.put("rule", Map.of("subject", rotation.subject(), "maxConsecutive", rotation.maxConsecutive()));
        m.put("subjectKey", "COLLATERAL".equals(rotation.subject()) ? subjectKey : "COUNTERPARTY");
        m.put("consecutive", run);
        m.put("countedRequestIds", subject.stream().limit(run).map(ThirdPartyReportRequest::getId).toList());
        return m;
    }

    /** The subject's non-CANCELLED requests, newest first (the history is newest first). */
    private static List<ThirdPartyReportRequest> subjectRequests(List<ThirdPartyReportRequest> history, String subject,
                                                                 String ref, String subjectKey) {
        List<ThirdPartyReportRequest> out = new ArrayList<>();
        for (ThirdPartyReportRequest h : history) {
            if (ThirdPartyReportRequest.CANCELLED.equals(h.getStatus())) continue;
            if ("COLLATERAL".equals(subject) && !subjectKey.equals(h.getSubjectKey())) continue;
            out.add(h);
        }
        out.sort(Comparator.comparing(ThirdPartyReportRequest::getId).reversed());
        return out;
    }

    /** The unbroken run of {@code agencyKey} at the head of the (newest-first) list. */
    private static int run(List<ThirdPartyReportRequest> newestFirst, String agencyKey) {
        int n = 0;
        for (ThirdPartyReportRequest h : newestFirst) {
            if (!agencyKey.equals(h.getAgencyKey())) break;
            n++;
        }
        return n;
    }

    /** The in-scope record per key: the deal jurisdiction's beats a global one; another jurisdiction's is out. */
    private static Map<String, MasterRecordDto> inScope(List<MasterRecordDto> all, String jurisdiction) {
        Map<String, MasterRecordDto> out = new TreeMap<>();
        for (MasterRecordDto r : all) {
            if (r.recordKey() == null) continue;
            String j = blankToNull(r.jurisdiction());
            if (j == null) out.putIfAbsent(r.recordKey(), r);
        }
        for (MasterRecordDto r : all) {
            if (r.recordKey() == null) continue;
            String j = blankToNull(r.jurisdiction());
            if (j != null && j.equalsIgnoreCase(jurisdiction)) out.put(r.recordKey(), r);
        }
        return out;
    }

    private static MasterRecordDto resolve(List<MasterRecordDto> all, String key, String jurisdiction, boolean strict) {
        MasterRecordDto own = null, global = null;
        List<String> others = new ArrayList<>();
        for (MasterRecordDto r : all) {
            if (!key.equals(r.recordKey())) continue;
            String j = blankToNull(r.jurisdiction());
            if (j == null) global = r;
            else if (j.equalsIgnoreCase(jurisdiction)) own = r;
            else others.add(j);
        }
        MasterRecordDto chosen = own != null ? own : global;
        if (chosen != null) return chosen;
        if (!others.isEmpty()) {
            throw ApiException.conflict("AGENCY_OUT_OF_SCOPE: agency '" + key + "' is held only for "
                    + HumanText.sorted(others) + ", not for " + jurisdiction + " (the deal's jurisdiction); nothing was "
                    + "recorded");
        }
        throw ApiException.notFound("No " + AgencyPanelPolicy.VALUATION_AGENCY + " '" + key + "' is held");
    }

    private static ApiException open(String ref, String kind, String subjectKey, Long openId) {
        return ApiException.conflict("REPORT_REQUEST_OPEN: report request #" + openId + " (" + kind + " for "
                + subjectKey + " of " + ref + ") is already open; cancel it or wait for its report. Nothing was recorded");
    }

    private String person(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        }
        String who = actor.strip();
        PrincipalKind kind = directory.principalKind(who);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy(act + " is a person's act; '" + who + "' is "
                    + (kind == null ? "of unknown kind (the directory cannot answer)" : "a " + kind.name()));
        }
        directory.require(who, ProtectedAction.REPORT_REQUEST_ASSIGN);
        return who;
    }

    static boolean belongs(Collateral c, LoanApplication app) {
        if (app.getId().equals(c.getApplicationId())) return true;
        return c.getApplicationId() == null && app.getCounterpartyRef() != null
                && app.getCounterpartyRef().equals(c.getCounterpartyRef());
    }

    private static String text(Object v) {
        if (v == null) return null;
        String s = String.valueOf(v).strip();
        return s.isEmpty() ? null : s;
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s;
    }

    private static String cut(String s, int n) {
        return s == null || s.length() <= n ? s : s.substring(0, n);
    }

    private static Long longOrNull(Object v, String name) {
        if (v == null) return null;
        if (v instanceof Number n) return n.longValue();
        try {
            return Long.parseLong(String.valueOf(v).strip());
        } catch (NumberFormatException e) {
            throw ApiException.badRequest(name + " '" + v + "' is not an id");
        }
    }

    private static String write(Map<String, Object> m) {
        try {
            return JSON.writeValueAsString(m);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException(e);
        }
    }

    @SuppressWarnings("unchecked")
    private static Object parse(String text) {
        if (text == null) return null;
        try {
            return JSON.readValue(text, Map.class);
        } catch (JsonProcessingException e) {
            return null;
        }
    }

    private static Map<String, Object> detail(ThirdPartyReportRequest r) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("requestId", r.getId());
        d.put("reportKind", r.getReportKind());
        d.put("subjectKey", r.getSubjectKey());
        d.put("agencyType", r.getAgencyType());
        d.put("agencyKey", r.getAgencyKey());
        d.put("agencyVersion", r.getAgencyVersion());
        d.put("requestDate", r.getRequestDate().toString());
        d.put("status", r.getStatus());
        return d;
    }

    private static Map<String, Object> view(ThirdPartyReportRequest r, NowRead now) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("id", r.getId());
        v.put("applicationReference", r.getApplicationReference());
        v.put("counterpartyRef", r.getCounterpartyRef());
        v.put("collateralId", r.getCollateralId());
        v.put("subjectKey", r.getSubjectKey());
        v.put("reportKind", r.getReportKind());
        v.put("agencyType", r.getAgencyType());
        v.put("agencyKey", r.getAgencyKey());
        v.put("agencyVersion", r.getAgencyVersion());
        v.put("agencyJurisdiction", r.getAgencyJurisdiction());
        v.put("agencyName", r.getAgencyName());
        v.put("requestDate", r.getRequestDate().toString());
        v.put("panelBasis", parse(r.getPanelBasis()));
        v.put("rotationBasis", parse(r.getRotationBasis()));
        v.put("status", r.getStatus());
        v.put("requestedBy", r.getRequestedBy());
        v.put("requestedAt", r.getRequestedAt() == null ? null : r.getRequestedAt().toString());
        v.put("cancelledBy", r.getCancelledBy());
        v.put("cancelledAt", r.getCancelledAt() == null ? null : r.getCancelledAt().toString());
        v.put("cancelReason", r.getCancelReason());
        v.put("reportId", r.getReportId());
        v.put("note", r.getNote());
        v.put("agencyAtRequest", AgencyPanelPolicy.EMPANELLED);
        if (now != null) v.put("agencyNow", agencyNow(r, now));
        return v;
    }

    /** The panel verdict NOW for the request's agency and kind (a later suspension flags, never cancels). */
    private static String agencyNow(ThirdPartyReportRequest r, NowRead now) {
        if (now.records() == null) return "NOT_STATED";
        MasterRecordDto rec = null;
        for (MasterRecordDto m : now.records()) {
            if (!r.getAgencyKey().equals(m.recordKey())) continue;
            if (Objects.equals(blankToNull(m.jurisdiction()), r.getAgencyJurisdiction())) rec = m;
        }
        if (rec == null) return "AGENCY_NOT_HELD";
        if (!AgencyPanelPolicy.problems(r.getAgencyType(), rec.payload()).isEmpty()) return "AGENCY_RECORD_INVALID";
        return AgencyPanelPolicy.evaluate(r.getAgencyType(), rec.payload(), r.getReportKind(), LocalDate.now()).code();
    }
}
