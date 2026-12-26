package com.helix.origination.extdata;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalData.Domain;
import com.helix.common.ingest.FinancialDataConnectors;
import com.helix.common.ingest.Ingestion;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.IngestionRecord;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * GSTN returns and Account Aggregator statements beside the spread (roadmap D3).
 *
 * <p>Why here and not in portfolio-service: both are UNDERWRITING inputs read against the borrower's financials at
 * appraisal — GST turnover against the spread's revenue, the other bank's credits against the same revenue — and
 * origination-service owns the spread, its provenance and (E2) the triangulation that quotes both sides.
 * portfolio-service keeps the bank's OWN account conduct (core banking, D2); an Account Aggregator statement is the
 * borrower's account at ANOTHER bank, delivered under the customer's consent.</p>
 *
 * <p>The hub (counterparty-service) decides whether a provider may be called, calls it and meters it; this service
 * maps the answer with the shared connector and lands it through {@link IngestionGuard}, idempotent on the hub's key.
 * Nothing here writes a spread cell or any figure of record.</p>
 */
@Service
public class FinancialDataService {

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    public static final String CURRENT = "CURRENT";
    public static final String SUPERSEDED = "SUPERSEDED";

    private final FinancialDataRecordRepository records;
    private final ExternalDataHubClient hub;
    private final IngestionGuard guard;
    private final AuditService audit;
    private final ActorDirectory directory;
    private final TransactionTemplate tx;

    public FinancialDataService(FinancialDataRecordRepository records, ExternalDataHubClient hub, IngestionGuard guard,
                                AuditService audit, ActorDirectory directory, PlatformTransactionManager txm) {
        this.records = records;
        this.hub = hub;
        this.guard = guard;
        this.audit = audit;
        this.directory = directory;
        this.tx = new TransactionTemplate(txm);
    }

    public record FetchRequest(String providerCode, Boolean force, String applicationRef, String consentHandle,
                               String gstin, String consentRef, List<String> fiTypes, String dataFrom, String dataTo) {
    }

    public Map<String, Object> fetch(String counterpartyRef, String domainRaw, FetchRequest req, String actor) {
        String who = requirePerson(actor);
        directory.require(who, ProtectedAction.EXTERNAL_DATA_FETCH);
        Domain domain = Domain.parse(domainRaw);
        if (domain == null || domain.owner() != ExternalData.Owner.ORIGINATION) {
            throw ApiException.badRequest("origination-service keeps GSTN and AA external data; for "
                    + (domain == null ? "'" + domainRaw + "'" : domain.label())
                    + " use POST /counterparty/api/external-data/counterparties/{id}/{domain}/fetch");
        }
        FetchRequest r = req == null ? new FetchRequest(null, null, null, null, null, null, null, null, null) : req;
        // Week U3 (lane d): AA is never served from record — every AA request goes to the hub and its consent gate, so a
        // FRESH record is never served past a paused, revoked or expired consent. GSTN is unchanged.
        if (domain != Domain.AA && !Boolean.TRUE.equals(r.force()) && (r.providerCode() == null || r.providerCode().isBlank())) {
            FinancialDataRecord cur = current(counterpartyRef, domain);
            if (cur != null && "FRESH".equals(ExternalData.freshness(cur.getFetchedAt(), cur.getRefreshDays(), null).status())) {
                Map<String, Object> out = base(counterpartyRef, domain);
                out.put("outcome", "SERVED_FROM_RECORD");
                out.put("state", "STATED");
                out.put("reason", "the current record is within its refresh policy (" + cur.getRefreshDays()
                        + " days); no provider was called — ask with force to refresh it");
                out.put("record", view(cur, null));
                out.put("attempts", List.of());
                return out;
            }
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("counterpartyRef", counterpartyRef);
        body.put("domain", domain.name());
        body.put("providerCode", r.providerCode());
        body.put("applicationRef", r.applicationRef());
        body.put("consentHandle", r.consentHandle());
        body.put("gstin", r.gstin());
        if (domain == Domain.AA) {
            body.put("consentRef", r.consentRef());
            body.put("fiTypes", r.fiTypes());
            body.put("dataFrom", r.dataFrom());
            body.put("dataTo", r.dataTo());
        }
        Map<String, Object> answer = hub.retrieve(body, who);
        if (!"RETRIEVED".equals(answer.get("outcome"))) {
            return answer;   // NOT_STATED (source unavailable / rejected / quarantined) — passed on as the hub stated it
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> payload = answer.get("payload") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        @SuppressWarnings("unchecked")
        Map<String, Object> prov = answer.get("provenance") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        String providerCode = str(answer.get("providerCode"));
        String key = str(answer.get("idempotencyKey"));
        ExternalData.Landing landing;
        try {
            landing = FinancialDataConnectors.forDomain(domain).map(payload,
                    Ingestion.Provenance.of(domain.source(), providerCode, str(payload.get("providerReference")),
                            str(answer.get("contractVersion"))));
        } catch (ExternalData.InvalidResponse e) {
            throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY, "the hub handed over a "
                    + domain.label() + " answer the connector cannot use (" + e.getMessage() + "); nothing landed");
        }
        if (domain == Domain.AA) {
            // Week U3 (lane d): checked twice — the answer must be within the consent the hub admitted it under (an answer
            // with no aaConsent block did not come through the gate); the hub should already have stopped it
            Object d = payload.get("data");
            @SuppressWarnings("unchecked")
            Map<String, Object> data = d instanceof Map<?, ?> dm ? (Map<String, Object>) dm : null;
            String outside = com.helix.common.ingest.AaConsentTerms.outside(landing, data,
                    com.helix.common.ingest.AaConsentTerms.Terms.of(answer.get("aaConsent")));
            if (outside != null) {
                String consentRef = answer.get("aaConsent") instanceof Map<?, ?> am && am.get("reference") != null
                        ? String.valueOf(am.get("reference")) : null;
                tx.executeWithoutResult(s -> audit.human(who, "AA_ANSWER_OUTSIDE_CONSENT", "Counterparty", counterpartyRef,
                        "An Account Aggregator answer outside its consent was not landed: " + outside,
                        ExternalData.Fields.compact("consentRef", consentRef, "reason", outside, "providerCode", providerCode)));
                throw ApiException.conflict("AA_ANSWER_OUTSIDE_CONSENT: " + outside + "; nothing landed");
            }
        }
        Integer refresh = answer.get("refreshDays") instanceof Number n ? n.intValue() : null;
        return tx.execute(s -> land(counterpartyRef, r.applicationRef(), domain, answer, prov, providerCode, key, landing,
                refresh, who));
    }

    private Map<String, Object> land(String counterpartyRef, String applicationRef, Domain domain, Map<String, Object> answer,
                                     Map<String, Object> prov, String providerCode, String key, ExternalData.Landing landing,
                                     Integer refresh, String who) {
        Map<String, Object> out = base(counterpartyRef, domain);
        out.put("attempts", answer.get("attempts"));
        out.put("chainUid", answer.get("chainUid"));
        out.put("providerCode", providerCode);
        out.put("fallbackUsed", answer.get("fallbackUsed"));
        out.put("state", "STATED");
        // G1: one CURRENT record per (counterparty, domain), serialised on PostgreSQL (no-op on SQLite).
        keyedLock.lock("financial-data-current", counterpartyRef + "|" + domain.name());
        Optional<IngestionRecord> prior = guard.priorIngestion(domain.source(), key);
        if (prior.isPresent()) {
            FinancialDataRecord existing = records.findByIdempotencyKey(key).stream().findFirst().orElse(null);
            out.put("outcome", "DUPLICATE");
            out.put("ingestion", Ingestion.Result.duplicate(domain.source(), key, prior.get().getCanonicalRef()));
            out.put("record", existing == null ? null : view(existing, null));
            return out;
        }
        for (FinancialDataRecord cur : records.findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(counterpartyRef,
                domain.name(), CURRENT)) {
            cur.setRecordState(SUPERSEDED);
            records.save(cur);
        }
        FinancialDataRecord rec = new FinancialDataRecord();
        rec.setCounterpartyRef(counterpartyRef);
        rec.setApplicationRef(applicationRef == null || applicationRef.isBlank() ? null : applicationRef.trim());
        rec.setDomain(domain.name());
        rec.setProviderCode(providerCode);
        rec.setProviderName(str(answer.get("providerName")));
        rec.setLicenceReference(str(answer.get("licenceReference")));
        rec.setResultStatus(landing.status());
        rec.setRecordState(CURRENT);
        rec.setProviderReference(landing.providerReference());
        rec.setAsOf(landing.asOf());
        rec.setFetchedAt(prov.get("fetchedAt") == null ? Instant.now() : Instant.parse(String.valueOf(prov.get("fetchedAt"))));
        rec.setFetchedBy(who);
        rec.setEvidenceSha256(str(prov.get("evidenceSha256")));
        rec.setEvidenceStoredDocId(prov.get("evidenceStoredDocumentId") instanceof Number n ? n.longValue() : null);
        rec.setEvidenceService(str(prov.get("evidenceService")));
        rec.setCallUid(str(prov.get("callUid")));
        rec.setIdempotencyKey(key);
        rec.setRefreshDays(refresh);
        if (answer.get("aaConsent") instanceof Map<?, ?> am && am.get("reference") != null) {
            rec.setAaConsentRef(String.valueOf(am.get("reference")));
        }
        rec.setData(new LinkedHashMap<>(landing.data()));
        rec.setSummary(new LinkedHashMap<>(landing.summary()));
        rec.setWarnings(new ArrayList<>(landing.warnings()));
        FinancialDataRecord saved = records.save(rec);
        for (FinancialDataRecord prev : records.findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(counterpartyRef,
                domain.name(), SUPERSEDED)) {
            if (prev.getSupersededById() == null) {
                prev.setSupersededById(saved.getId());
                records.save(prev);
            }
        }
        guard.record(domain.source(), key, "FinancialDataRecord/" + saved.getId(),
                domain.label() + " for " + counterpartyRef + " from " + providerCode);
        audit.human(who, "EXTERNAL_DATA_LANDED", "Counterparty", counterpartyRef,
                domain.label() + " from " + providerCode + " landed beside the spread (" + landing.status() + ")",
                ExternalData.Fields.compact("domain", domain.name(), "providerCode", providerCode,
                        "licenceReference", rec.getLicenceReference(), "evidenceSha256", rec.getEvidenceSha256(),
                        "evidenceStoredDocumentId", rec.getEvidenceStoredDocId(), "evidenceService", rec.getEvidenceService(),
                        "recordId", saved.getId(), "idempotencyKey", key, "applicationRef", rec.getApplicationRef(),
                        "warnings", rec.getWarnings().size(), "advisory", true));
        out.put("outcome", "LANDED");
        out.put("ingestion", Ingestion.Result.accepted(domain.source(), key, "FinancialDataRecord/" + saved.getId(),
                domain.label() + " landed", rec.getWarnings()));
        out.put("record", view(saved, null));
        return out;
    }

    // ---------------------------------------------------------------- reads

    public FinancialDataRecord current(String counterpartyRef, Domain domain) {
        return records.findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(counterpartyRef, domain.name(), CURRENT)
                .stream().findFirst().orElse(null);
    }

    public Map<String, Object> forCounterparty(String counterpartyRef, LocalDate asOf) {
        List<Map<String, Object>> domains = new ArrayList<>();
        for (Domain d : Domain.values()) {
            if (d.owner() != ExternalData.Owner.ORIGINATION) continue;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("domain", d.name());
            m.put("label", d.label());
            FinancialDataRecord cur = current(counterpartyRef, d);
            if (cur == null) {
                m.put("state", "NOT_STATED");
                m.put("reason", "not fetched from any provider (or no usable answer has been received)");
            } else {
                m.put("state", "STATED");
                m.put("record", view(cur, asOf));
            }
            domains.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("counterpartyRef", counterpartyRef);
        out.put("domains", domains);
        return out;
    }

    public Map<String, Object> freshness(LocalDate asOf) {
        List<Map<String, Object>> rows = new ArrayList<>();
        for (FinancialDataRecord r : records.findByRecordStateOrderByIdDesc(CURRENT)) {
            ExternalData.Freshness f = ExternalData.freshness(r.getFetchedAt(), r.getRefreshDays(), asOf);
            rows.add(ExternalData.Fields.compact("recordId", r.getId(), "counterpartyRef", r.getCounterpartyRef(),
                    "domain", r.getDomain(), "providerCode", r.getProviderCode(),
                    "fetchedAt", r.getFetchedAt() == null ? null : r.getFetchedAt().toString(), "freshness", f.status(),
                    "refreshDays", f.refreshDays(), "ageDays", f.ageDays(), "dueBy", f.dueBy()));
        }
        return Map.of("records", rows, "asOf", (asOf == null ? LocalDate.now(ZoneOffset.UTC) : asOf).toString());
    }

    public Map<String, Object> record(Long id) {
        return view(records.findById(id).orElseThrow(() -> ApiException.notFound("No external data record " + id)), null);
    }

    public Map<String, Object> view(FinancialDataRecord r, LocalDate asOf) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", r.getId());
        m.put("counterpartyRef", r.getCounterpartyRef());
        m.put("applicationRef", r.getApplicationRef());
        m.put("domain", r.getDomain());
        Domain d = Domain.parse(r.getDomain());
        m.put("domainLabel", d == null ? r.getDomain() : d.label());
        m.put("providerCode", r.getProviderCode());
        m.put("providerName", r.getProviderName());
        m.put("licenceReference", r.getLicenceReference());
        m.put("resultStatus", r.getResultStatus());
        m.put("recordState", r.getRecordState());
        m.put("supersededById", r.getSupersededById());
        m.put("providerReference", r.getProviderReference());
        m.put("asOf", r.getAsOf() == null ? null : r.getAsOf().toString());
        m.put("fetchedAt", r.getFetchedAt() == null ? null : r.getFetchedAt().toString());
        m.put("fetchedBy", r.getFetchedBy());
        m.put("evidenceSha256", r.getEvidenceSha256());
        m.put("evidenceStoredDocumentId", r.getEvidenceStoredDocId());
        m.put("evidenceService", r.getEvidenceService());
        m.put("callUid", r.getCallUid());
        m.put("idempotencyKey", r.getIdempotencyKey());
        if (r.getAaConsentRef() != null) m.put("aaConsentRef", r.getAaConsentRef());
        ExternalData.Freshness f = ExternalData.freshness(r.getFetchedAt(), r.getRefreshDays(), asOf);
        m.put("freshness", ExternalData.Fields.compact("status", f.status(), "refreshDays", f.refreshDays(),
                "ageDays", f.ageDays(), "dueBy", f.dueBy()));
        m.put("summary", r.getSummary());
        m.put("warnings", r.getWarnings());
        m.put("data", r.getData());
        m.put("advisory", true);
        return m;
    }

    private static Map<String, Object> base(String counterpartyRef, Domain domain) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("domain", domain.name());
        out.put("domainLabel", domain.label());
        out.put("counterpartyRef", counterpartyRef);
        return out;
    }

    private String requirePerson(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: fetching external data is a named person's act, and no "
                    + "default name stands in for one");
        }
        String who = actor.strip();
        PrincipalKind byName = PrincipalKind.byName(who);
        PrincipalKind kind = byName != null ? byName : directory.principalKind(who);
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: fetching external data is a named "
                    + "person's act, whatever roles it holds").formatted(who, kind));
        }
        return who;
    }

    private static String str(Object o) {
        return o == null || String.valueOf(o).isBlank() ? null : String.valueOf(o);
    }
}
