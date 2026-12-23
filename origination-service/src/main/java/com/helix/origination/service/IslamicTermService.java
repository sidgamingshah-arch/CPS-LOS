package com.helix.origination.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.facility.IslamicContract;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.origination.entity.FacilityIslamicTerm;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.entity.ProposedFacility;
import com.helix.origination.repo.FacilityIslamicTermRepository;
import com.helix.origination.repo.ProposedFacilityRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;

/**
 * Theme T6: a Musharaka facility's profit-sharing ratio as an entered and confirmed term.
 *
 * <p>Entry ({@link ProtectedAction#ISLAMIC_TERM_ENTER}) and confirmation ({@link ProtectedAction#ISLAMIC_TERM_CONFIRM})
 * are two named people, the confirmer never the enterer. The term is read from a served DMS document of the
 * application (E1: a quarantined or rejected document is refused), on a facility that classifies STRICTLY as a
 * MUSHARAKA (an unreadable vocabulary is 502, never a guess), under the structure lock's own rule (the guards'
 * {@link OriginationService#assertStructureLockOpen}). Shares are each in (0, 1), stated to at most four decimals, and
 * sum to exactly 1. A loss-sharing key is refused: losses follow the capital contributions, never a term.</p>
 *
 * <p>The term of record is the latest CONFIRMED row; confirming a newer entry marks the earlier confirmed row
 * SUPERSEDED (a confirmed row is never edited). Every write runs under {@code KeyedLock("islamic-term",
 * reference|facilityId)} as the first statement of its transaction. Nothing here writes a figure, a status or a
 * structure row: risk quotes the confirmed ratio beside the price, and decision pins it in the Sharia fingerprint.</p>
 */
@Service
public class IslamicTermService {

    static final String LOCK = KeyedLock.register("islamic-term");
    static final BigDecimal ONE = new BigDecimal("1.0000");

    private final OriginationService origination;
    private final ProposedFacilityRepository facilities;
    private final FacilityIslamicTermRepository terms;
    private final DocumentStoreService dms;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;

    @Autowired(required = false)
    private FacilityTypeResolver facilityTypes;

    public IslamicTermService(OriginationService origination, ProposedFacilityRepository facilities,
                              FacilityIslamicTermRepository terms, DocumentStoreService dms, ActorDirectory roles,
                              AuditService audit, KeyedLock keyedLock, PlatformTransactionManager txm) {
        this.origination = origination;
        this.facilities = facilities;
        this.terms = terms;
        this.dms = dms;
        this.roles = roles;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
    }

    // ================================================================ enter

    public Map<String, Object> enter(String reference, Long facilityId, Map<String, Object> body, String actor) {
        String who = person(actor, ProtectedAction.ISLAMIC_TERM_ENTER, "entering an Islamic contract term");
        Map<String, Object> req = body == null ? Map.of() : body;
        for (String k : req.keySet()) {
            if (k != null && k.toLowerCase(Locale.ROOT).contains("loss")) {
                throw ApiException.badRequest("'" + k + "' is refused: a Musharaka's losses follow the partners' capital "
                        + "contributions and are never an entered term. Enter the profit-sharing ratio only");
            }
        }
        Object tk = req.get("termKey");
        String termKey = tk == null ? FacilityIslamicTerm.PROFIT_SHARING_RATIO : String.valueOf(tk).strip();
        if (!FacilityIslamicTerm.PROFIT_SHARING_RATIO.equals(termKey)) {
            throw ApiException.badRequest("termKey '" + termKey + "' is not an Islamic contract term Helix holds; the "
                    + "one term is " + FacilityIslamicTerm.PROFIT_SHARING_RATIO);
        }
        BigDecimal bank = share(req.get("bankShare"), "bankShare");
        BigDecimal customer = share(req.get("customerShare"), "customerShare");
        if (bank.add(customer).compareTo(ONE) != 0) {
            throw ApiException.badRequest("bankShare " + bank.toPlainString() + " and customerShare "
                    + customer.toPlainString() + " sum to " + bank.add(customer).toPlainString()
                    + "; the two shares of the profit must sum to exactly 1");
        }
        Long sourceId = longOrNull(req.get("sourceDocumentId"));
        if (sourceId == null) {
            throw ApiException.badRequest("sourceDocumentId is required: the term is entered from a served document of "
                    + "the application (the partnership agreement)");
        }
        Object n = req.get("note");
        String note = n == null ? null : String.valueOf(n).strip();
        if (note != null && note.length() > 1000) note = note.substring(0, 1000);

        LoanApplication app = origination.get(reference);
        ProposedFacility f = facilityOf(app, facilityId);
        requireMusharaka(reference, f);
        StoredDocument source = servedSource(reference, sourceId);
        origination.assertStructureLockOpen(reference);   // the structure lock's own rule, outside the transaction

        final String finalNote = note;
        FacilityIslamicTerm saved = tx.execute(s -> {
            keyedLock.lock(LOCK, reference + "|" + facilityId);   // first statement of the transaction
            FacilityIslamicTerm t = new FacilityIslamicTerm();
            t.setApplicationReference(reference);
            t.setFacilityId(f.getId());
            t.setFacilityRef(f.getReference());
            t.setContract(IslamicContract.MUSHARAKA.name());
            t.setTermKey(termKey);
            t.setBankShare(bank);
            t.setCustomerShare(customer);
            t.setSourceDocumentId(source.getId());
            t.setSourceSha256(source.getSha256());
            t.setStatus(FacilityIslamicTerm.ENTERED);
            t.setEnteredBy(who);
            t.setEnteredAt(Instant.now());
            t.setNote(finalNote);
            FacilityIslamicTerm out = terms.save(t);
            Map<String, Object> d = detail(out);
            audit.human(who, "ISLAMIC_TERM_ENTERED", "Application", reference,
                    "Musharaka profit-sharing ratio entered for " + f.getReference() + " (bank " + bank.toPlainString()
                            + " / customer " + customer.toPlainString() + ") from document #" + source.getId()
                            + "; it counts only once a different person confirms it", d);
            return out;
        });
        return view(saved);
    }

    // ================================================================ confirm

    public Map<String, Object> confirm(String reference, Long facilityId, Long termId, String actor) {
        String who = person(actor, ProtectedAction.ISLAMIC_TERM_CONFIRM, "confirming an Islamic contract term");
        LoanApplication app = origination.get(reference);
        ProposedFacility f = facilityOf(app, facilityId);
        FacilityIslamicTerm pre = terms.findById(termId)
                .filter(t -> reference.equals(t.getApplicationReference()) && Objects.equals(facilityId, t.getFacilityId()))
                .orElseThrow(() -> ApiException.notFound("No Islamic term #" + termId + " on facility #" + facilityId
                        + " of " + reference));
        if (who.equalsIgnoreCase(pre.getEnteredBy())) {
            throw ApiException.forbiddenAutonomy("'" + who + "' entered Islamic term #" + termId + "; it is confirmed by "
                    + "a different person (maker-checker)");
        }
        requireMusharaka(reference, f);
        servedSource(reference, pre.getSourceDocumentId());
        origination.assertStructureLockOpen(reference);

        FacilityIslamicTerm confirmed = tx.execute(s -> {
            keyedLock.lock(LOCK, reference + "|" + facilityId);   // first statement of the transaction
            List<FacilityIslamicTerm> rows = terms.findByApplicationReferenceAndFacilityIdOrderByIdAsc(reference, facilityId);
            FacilityIslamicTerm t = rows.stream().filter(r -> Objects.equals(r.getId(), termId)).findFirst()
                    .orElseThrow(() -> ApiException.notFound("No Islamic term #" + termId + " on " + reference));
            if (!FacilityIslamicTerm.ENTERED.equals(t.getStatus())) {
                throw ApiException.conflict("ISLAMIC_TERM_NOT_ENTERED: Islamic term #" + termId + " is " + t.getStatus()
                        + "; only an ENTERED term is confirmed, and a confirmed term is never edited (enter a new one)");
            }
            FacilityIslamicTerm latestEntered = null;
            for (FacilityIslamicTerm r : rows) if (FacilityIslamicTerm.ENTERED.equals(r.getStatus())) latestEntered = r;
            if (latestEntered != null && !Objects.equals(latestEntered.getId(), termId)) {
                throw ApiException.conflict("ISLAMIC_TERM_NOT_LATEST: Islamic term #" + termId + " is not the latest "
                        + "entry for " + t.getFacilityRef() + " (#" + latestEntered.getId() + " was entered after it); "
                        + "only the latest entry is confirmed. Nothing was confirmed");
            }
            Instant now = Instant.now();
            for (FacilityIslamicTerm r : rows) {
                if (FacilityIslamicTerm.CONFIRMED.equals(r.getStatus())) {
                    r.setStatus(FacilityIslamicTerm.SUPERSEDED);
                    r.setSupersededBy(t.getId());
                    terms.save(r);
                }
            }
            t.setStatus(FacilityIslamicTerm.CONFIRMED);
            t.setConfirmedBy(who);
            t.setConfirmedAt(now);
            FacilityIslamicTerm out = terms.save(t);
            audit.human(who, "ISLAMIC_TERM_CONFIRMED", "Application", reference,
                    "Musharaka profit-sharing ratio of " + t.getFacilityRef() + " confirmed (bank "
                            + t.getBankShare().toPlainString() + " / customer " + t.getCustomerShare().toPlainString()
                            + "), entered by " + t.getEnteredBy(), detail(out));
            return out;
        });
        return view(confirmed);
    }

    // ================================================================ reads

    /** One facility's term of record (the latest CONFIRMED row, or null) and its whole history, oldest first. */
    public Map<String, Object> forFacility(String reference, Long facilityId) {
        LoanApplication app = origination.get(reference);
        ProposedFacility f = facilityOf(app, facilityId);
        List<FacilityIslamicTerm> rows = terms.findByApplicationReferenceAndFacilityIdOrderByIdAsc(reference, facilityId);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("facilityId", f.getId());
        out.put("facilityRef", f.getReference());
        out.put("facilityType", f.getFacilityType());
        FacilityIslamicTerm record = ofRecord(rows);
        out.put("termOfRecord", record == null ? null : view(record));
        out.put("status", record == null ? "NOT_STATED" : "STATED");
        if (record == null) {
            out.put("reason", "No profit-sharing ratio is confirmed for " + f.getReference()
                    + ": it is Not stated until one person enters it from the partnership agreement and another confirms it.");
        }
        out.put("history", rows.stream().map(IslamicTermService::view).toList());
        return out;
    }

    /** The deal's terms of record, one per facility that holds a confirmed term (the read risk and decision quote). */
    public Map<String, Object> forDeal(String reference) {
        origination.get(reference);
        List<FacilityIslamicTerm> rows = terms.findByApplicationReferenceOrderByIdAsc(reference);
        Map<Long, List<FacilityIslamicTerm>> byFacility = new LinkedHashMap<>();
        for (FacilityIslamicTerm r : rows) byFacility.computeIfAbsent(r.getFacilityId(), k -> new ArrayList<>()).add(r);
        List<Map<String, Object>> ofRecord = new ArrayList<>();
        for (List<FacilityIslamicTerm> fr : byFacility.values()) {
            FacilityIslamicTerm rec = ofRecord(fr);
            if (rec != null) ofRecord.add(view(rec));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("termsOfRecord", ofRecord);
        return out;
    }

    // ================================================================ helpers

    private static FacilityIslamicTerm ofRecord(List<FacilityIslamicTerm> rows) {
        FacilityIslamicTerm rec = null;
        for (FacilityIslamicTerm r : rows) if (FacilityIslamicTerm.CONFIRMED.equals(r.getStatus())) rec = r;
        return rec;
    }

    private String person(String actor, ProtectedAction action, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        }
        String who = actor.strip();
        PrincipalKind kind = roles.principalKind(who);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy(act + " is a person's act; '" + who + "' is "
                    + (kind == null ? "of unknown kind (the directory cannot answer)" : "a " + kind.name()));
        }
        roles.require(who, action);
        return who;
    }

    private ProposedFacility facilityOf(LoanApplication app, Long facilityId) {
        ProposedFacility f = facilityId == null ? null : facilities.findById(facilityId).orElse(null);
        if (f == null || !Objects.equals(f.getApplicationId(), app.getId())) {
            throw ApiException.notFound("No facility #" + facilityId + " on " + app.getReference());
        }
        return f;
    }

    private void requireMusharaka(String reference, ProposedFacility f) {
        IslamicContract c = IslamicContract.ofStrict(facilityTypes, f.getFacilityType());
        if (c != IslamicContract.MUSHARAKA) {
            throw ApiException.conflict("MUSHARAKA_FACILITY_REQUIRED: facility " + f.getReference() + " of " + reference
                    + " is " + f.getFacilityType() + (c == null ? " (a conventional facility)" : " (a " + c.name() + ")")
                    + "; a profit-sharing ratio is a term of a MUSHARAKA only. Nothing was recorded");
        }
    }

    private StoredDocument servedSource(String reference, Long id) {
        StoredDocument d;
        try {
            d = dms.metadata(id);
        } catch (ApiException e) {
            throw notServed(id, reference, "no such document is held");
        }
        if (!"Application".equals(d.getSubjectType()) || !reference.equals(d.getSubjectRef())) {
            throw notServed(id, reference, "it belongs to "
                    + (d.getSubjectRef() == null ? "no subject" : d.getSubjectType() + " " + d.getSubjectRef()));
        }
        String why = dms.notServedBecause(id);
        if (why != null) throw notServed(id, reference, why);
        return d;
    }

    private static ApiException notServed(Long id, String reference, String why) {
        return ApiException.conflict("ISLAMIC_TERM_SOURCE_NOT_SERVED: document " + id + " is not a served document of "
                + reference + " (" + why + "). The term is read from the deal's own stored partnership agreement; "
                + "nothing was recorded");
    }

    private static BigDecimal share(Object v, String name) {
        if (v == null) throw ApiException.badRequest(name + " is required: a share of the profit in (0, 1)");
        BigDecimal b;
        try {
            b = new BigDecimal(String.valueOf(v).strip());
        } catch (NumberFormatException e) {
            throw ApiException.badRequest(name + " '" + v + "' is not a number");
        }
        if (b.signum() <= 0 || b.compareTo(BigDecimal.ONE) >= 0) {
            throw ApiException.badRequest(name + " " + b.toPlainString() + " is outside (0, 1): each partner's share "
                    + "of the profit is more than 0 and less than 1");
        }
        if (b.stripTrailingZeros().scale() > 4) {
            throw ApiException.badRequest(name + " " + b.toPlainString() + " is stated to more than four decimals");
        }
        return b.setScale(4, RoundingMode.UNNECESSARY);
    }

    private static Long longOrNull(Object v) {
        if (v == null) return null;
        if (v instanceof Number n) return n.longValue();
        try {
            return Long.parseLong(String.valueOf(v).strip());
        } catch (NumberFormatException e) {
            throw ApiException.badRequest("sourceDocumentId '" + v + "' is not a document id");
        }
    }

    private static Map<String, Object> detail(FacilityIslamicTerm t) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("termId", t.getId());
        d.put("facilityRef", t.getFacilityRef());
        d.put("termKey", t.getTermKey());
        d.put("bankShare", t.getBankShare().toPlainString());
        d.put("customerShare", t.getCustomerShare().toPlainString());
        d.put("sourceDocumentId", t.getSourceDocumentId());
        d.put("sourceSha256", t.getSourceSha256());
        d.put("enteredBy", t.getEnteredBy());
        if (t.getConfirmedBy() != null) d.put("confirmedBy", t.getConfirmedBy());
        return d;
    }

    static Map<String, Object> view(FacilityIslamicTerm t) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("id", t.getId());
        v.put("applicationReference", t.getApplicationReference());
        v.put("facilityId", t.getFacilityId());
        v.put("facilityRef", t.getFacilityRef());
        v.put("contract", t.getContract());
        v.put("termKey", t.getTermKey());
        v.put("bankShare", t.getBankShare());
        v.put("customerShare", t.getCustomerShare());
        v.put("sourceDocumentId", t.getSourceDocumentId());
        v.put("sourceSha256", t.getSourceSha256());
        v.put("status", t.getStatus());
        v.put("enteredBy", t.getEnteredBy());
        v.put("enteredAt", t.getEnteredAt() == null ? null : t.getEnteredAt().toString());
        v.put("confirmedBy", t.getConfirmedBy());
        v.put("confirmedAt", t.getConfirmedAt() == null ? null : t.getConfirmedAt().toString());
        v.put("supersededBy", t.getSupersededBy());
        v.put("note", t.getNote());
        return v;
    }
}
