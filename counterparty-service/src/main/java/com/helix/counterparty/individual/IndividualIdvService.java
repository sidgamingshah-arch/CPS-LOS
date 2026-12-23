package com.helix.counterparty.individual;

import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.individual.IndividualIdentityPolicySchema;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.extdata.ExternalDataCall;
import com.helix.counterparty.extdata.ExternalDataCallRepository;
import com.helix.counterparty.extdata.ExternalDataHub;
import org.springframework.http.HttpStatus;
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
import java.util.Objects;

/**
 * Per-person ID&amp;V (Theme P): append-only checks, each pinning the keyed identity fingerprint it was taken on.
 *
 * <ul>
 *   <li><b>Manual</b>: a document in THIS service's DMS, stored for subject {@code Individual} / the person's reference,
 *       servable (a QUARANTINED / REJECTED document is 409 and nothing is recorded) → PENDING_REVIEW.</li>
 *   <li><b>Online</b>: the person's ID type must have an online mapping in the policy and the person an active role on
 *       the counterparty; the hub is called in-process OUTSIDE any transaction with the clear number as the request's
 *       identifier, under every hub rule. The answer counts only when it is attributable to THIS call (a LANDED record,
 *       the call-log row this actor made on this counterparty and domain naming that record, the masked subject
 *       consistent) and the person's identity did not move during the call. A refusal or outage is passed through and
 *       audited {@code INDIVIDUAL_IDV_NOT_PERFORMED}, with no row and no change of state.</li>
 *   <li><b>Verify / reject</b>: a named person holding {@code individual-idv-verify}, never the recorder or the
 *       requester, on the latest PENDING_REVIEW check while the fingerprint is unchanged.</li>
 * </ul>
 */
@Service
public class IndividualIdvService {

    private final IndividualService register;
    private final IndividualRepository people;
    private final IndividualRoleRepository roles;
    private final IndividualIdvCheckRepository checks;
    private final DocumentStoreService dms;
    private final ExternalDataHub hub;
    private final ExternalDataCallRepository calls;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;

    public IndividualIdvService(IndividualService register, IndividualRepository people, IndividualRoleRepository roles,
                                IndividualIdvCheckRepository checks, DocumentStoreService dms, ExternalDataHub hub,
                                ExternalDataCallRepository calls, ActorDirectory directory, AuditService audit,
                                KeyedLock keyedLock, PlatformTransactionManager txm) {
        this.register = register;
        this.people = people;
        this.roles = roles;
        this.checks = checks;
        this.dms = dms;
        this.hub = hub;
        this.calls = calls;
        this.directory = directory;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
    }

    public record ManualRequest(Long documentId, String documentKind) {
    }

    public record OnlineRequest(Long counterpartyId, String providerCode) {
    }

    // ============================================================================================ reads

    public Map<String, Object> history(String ref, String actor) {
        register.requirePerson(actor, "reading a person's ID&V checks");
        return tx.execute(s -> {
            Individual p = register.person(ref);
            List<IndividualIdvCheck> all = checks.findByIndividualIdOrderByIdDesc(p.getId());
            List<Map<String, Object>> rows = new ArrayList<>();
            String fp = IndividualService.currentFingerprint(p);
            for (IndividualIdvCheck c : all) rows.add(view(c, fp));
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("individualRef", p.getReference());
            out.put("idv", IndividualService.idvState(p, all, dms::notServedBecause));
            out.put("checks", rows);
            return out;
        });
    }

    static Map<String, Object> view(IndividualIdvCheck c, String currentFingerprint) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", c.getId());
        m.put("individualRef", c.getIndividualRef());
        m.put("method", c.getMethod());
        m.put("status", c.getStatus());
        // an anonymised person has no current fingerprint: their checks never read as taken on an unchanged identity
        m.put("identityUnchanged", currentFingerprint != null && Objects.equals(c.getIdentityFingerprint(), currentFingerprint));
        m.put("documentId", c.getDocumentId());
        m.put("documentKind", c.getDocumentKind());
        m.put("documentSha256", c.getDocumentSha256());
        m.put("counterpartyRef", c.getCounterpartyRef());
        m.put("domain", c.getDomain());
        m.put("providerCode", c.getProviderCode());
        m.put("hubRecordId", c.getHubRecordId());
        m.put("callUid", c.getCallUid());
        m.put("evidenceSha256", c.getEvidenceSha256());
        m.put("subjectMasked", c.getSubjectMasked());
        m.put("matchResult", c.getMatchResult());
        m.put("expiryMismatch", c.getExpiryMismatch());
        m.put("facts", c.getFacts());
        m.put("requestedBy", c.getRequestedBy());
        m.put("recordedBy", c.getRecordedBy());
        m.put("recordedAt", c.getRecordedAt() == null ? null : c.getRecordedAt().toString());
        m.put("decidedBy", c.getDecidedBy());
        m.put("decidedAt", c.getDecidedAt() == null ? null : c.getDecidedAt().toString());
        m.put("decisionReason", c.getDecisionReason());
        m.put("validUntil", c.getValidUntil() == null ? null : c.getValidUntil().toString());
        m.put("deterministic", true);
        return m;
    }

    // ============================================================================================ manual

    public Map<String, Object> manual(String ref, ManualRequest req, String actor) {
        String who = register.requirePerson(actor, "recording a manual ID&V check");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        if (req == null || req.documentId() == null) throw ApiException.badRequest("documentId is required");
        IndividualIdentityPolicySchema.Policy policy = register.policy();
        String kind = req.documentKind() == null ? "" : req.documentKind().strip().toUpperCase(java.util.Locale.ROOT);
        if (!policy.documentKinds().containsKey(kind)) {
            throw ApiException.badRequest("documentKind must be one of " + HumanText.list(new ArrayList<>(policy.documentKinds().keySet())));
        }
        Individual first = register.person(ref);
        if (first.getIdIndex() == null) throw ApiException.conflict("INDIVIDUAL_ANONYMISED: " + ref + " has been anonymised");
        StoredDocument doc;
        try {
            doc = dms.metadata(req.documentId());
        } catch (ApiException e) {
            throw ApiException.conflict("INDIVIDUAL_IDV_DOCUMENT_NOT_HELD: document " + req.documentId() + " is not in "
                    + "counterparty-service's document store; nothing was recorded");
        }
        if (!"Individual".equals(doc.getSubjectType()) || !first.getReference().equals(doc.getSubjectRef())) {
            throw ApiException.conflict("INDIVIDUAL_IDV_DOCUMENT_OTHER_SUBJECT: document " + doc.getId() + " is stored for "
                    + doc.getSubjectType() + " " + doc.getSubjectRef() + ", not for Individual " + first.getReference()
                    + "; nothing was recorded");
        }
        String refusal = dms.notServedBecause(doc.getId());
        if (refusal != null) {
            throw ApiException.conflict("INDIVIDUAL_IDV_DOCUMENT_NOT_SERVED: " + refusal + "; nothing was recorded");
        }
        IndividualIdvCheck saved = tx.execute(s -> {
            keyedLock.lock(IndividualService.IDV, first.getReference());
            Individual p = people.findById(first.getId()).orElseThrow();
            IndividualIdvCheck c = new IndividualIdvCheck();
            c.setIndividualId(p.getId());
            c.setIndividualRef(p.getReference());
            c.setMethod(IndividualIdvCheck.MANUAL);
            c.setStatus(IndividualIdvCheck.PENDING_REVIEW);
            c.setIdentityFingerprint(IndividualService.currentFingerprint(p));
            c.setDocumentId(doc.getId());
            c.setDocumentKind(kind);
            c.setDocumentSha256(doc.getSha256());
            c.setRequestedBy(who);
            c.setRecordedBy(who);
            c.setRecordedAt(Instant.now());
            IndividualIdvCheck out = checks.save(c);
            audit.human(who, "INDIVIDUAL_IDV_RECORDED", "Individual", p.getReference(),
                    "Manual ID&V check " + out.getId() + " recorded on document " + doc.getId() + " (" + kind
                            + "), pending a second person's review",
                    IndividualService.detail("checkId", out.getId(), "method", IndividualIdvCheck.MANUAL,
                            "documentId", doc.getId(), "documentKind", kind, "documentSha256", doc.getSha256(),
                            "status", out.getStatus()));
            return out;
        });
        return tx.execute(s -> view(saved, saved.getIdentityFingerprint()));
    }

    // ============================================================================================ online

    public Map<String, Object> online(String ref, OnlineRequest req, String actor) {
        String who = register.requirePerson(actor, "running an online ID&V check");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        if (req == null || req.counterpartyId() == null) throw ApiException.badRequest("counterpartyId is required");
        IndividualIdentityPolicySchema.Policy policy = register.policy();
        Individual before = register.person(ref);
        if (before.getIdIndex() == null) throw ApiException.conflict("INDIVIDUAL_ANONYMISED: " + ref + " has been anonymised");
        IndividualIdentityPolicySchema.OnlineCheck map = policy.onlineCheckFor(before.getIdType());
        if (map == null) {
            throw ApiException.conflict("INDIVIDUAL_IDV_NO_ONLINE_CHECK: the policy maps no online check for "
                    + before.getIdType() + "; record a manual check on a document instead");
        }
        var cp = register.counterparty(req.counterpartyId());
        boolean linked = tx.execute(s -> roles.findByCounterpartyIdOrderByIdAsc(cp.getId()).stream()
                .anyMatch(r -> r.isActive() && r.getIndividualId().equals(before.getId())));
        if (!linked) {
            throw ApiException.conflict("INDIVIDUAL_IDV_NO_ROLE: " + before.getReference() + " holds no active role on "
                    + cp.getReference() + "; an online check is asked through a counterparty the person is linked to");
        }
        String indexBefore = before.getIdIndex();
        String fpBefore = IndividualService.currentFingerprint(before);
        String clear = before.getNationalId();
        String expectedMask = ExternalDataHub.mask(clear);
        Map<String, Object> answer;
        try {
            // In-process, outside any transaction: every hub rule stands (external-data-fetch, approved provider and
            // host, quota, evidence first, the domain's jurisdictions, the masked subject). The clear number leaves only
            // here, as the request's identifier; a REQUEST identifier is never served from a stored record.
            answer = hub.fetch(cp.getId(), map.domain(), new ExternalDataHub.FetchRequest(
                    IndividualService.blankToNull(req.providerCode()), null, null, null, null,
                    Map.of(map.identifierKey(), clear)), who);
        } catch (ApiException e) {
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), "HUB_REFUSED", e.getMessage());
            throw e;
        } catch (RuntimeException e) {
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), "HUB_FAILED", "the hub call failed");
            throw new ApiException(HttpStatus.BAD_GATEWAY, "INDIVIDUAL_IDV_NOT_PERFORMED: the online check could not be "
                    + "completed; nothing was recorded and the person's ID&V state is unchanged");
        }
        String outcome = String.valueOf(answer.get("outcome"));
        if ("SOURCE_UNAVAILABLE".equals(outcome) || "NOT_STATED".equals(String.valueOf(answer.get("state")))) {
            String why = String.valueOf(answer.get("reason"));
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), outcome, why);
            throw new ApiException(HttpStatus.BAD_GATEWAY, "INDIVIDUAL_IDV_NOT_PERFORMED: the registry gave no usable "
                    + "answer (" + why + "); nothing was recorded and the person's ID&V state is unchanged");
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> record = answer.get("record") instanceof Map<?, ?> r ? (Map<String, Object>) r : null;
        String unattributable = null;
        Long recordId = record == null || !(record.get("id") instanceof Number n) ? null : n.longValue();
        String callUid = record == null || record.get("callUid") == null ? null : String.valueOf(record.get("callUid"));
        if (!"LANDED".equals(outcome)) {
            unattributable = "the hub answered " + outcome + ", not a record landed by this call";
        } else if (recordId == null || callUid == null) {
            unattributable = "the hub's answer names no record and call";
        } else {
            ExternalDataCall call = calls.findFirstByCallUid(callUid).orElse(null);
            if (call == null) unattributable = "the call log holds no call " + callUid;
            else if (!who.equals(call.getRequestedBy())) unattributable = "the call was not made by " + who;
            else if (!cp.getId().equals(call.getCounterpartyId())) unattributable = "the call was made on another counterparty";
            else if (!map.domain().equals(call.getDomain())) unattributable = "the call was made on another domain";
            else if (!recordId.equals(call.getRecordId())) unattributable = "the call names another record";
            else if (!expectedMask.equals(call.getSubjectMasked())) unattributable = "the call was asked on another subject";
        }
        if (unattributable != null) {
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), "UNATTRIBUTABLE", unattributable);
            throw ApiException.conflict("INDIVIDUAL_IDV_UNATTRIBUTABLE: " + unattributable + "; nothing was recorded and "
                    + "the person's ID&V state is unchanged");
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> data = record.get("data") instanceof Map<?, ?> d ? new LinkedHashMap<>((Map<String, Object>) d)
                : new LinkedHashMap<>();
        String resultStatus = String.valueOf(record.get("resultStatus"));
        Object matchValue = data.get(map.matchFact());
        String status;
        if ("NO_RECORD".equals(resultStatus)) status = IndividualIdvCheck.NO_MATCH;
        else if (matchValue == null || String.valueOf(matchValue).isBlank()) status = IndividualIdvCheck.NOT_PERFORMED;
        else if (map.matchValues().contains(String.valueOf(matchValue).strip())) status = IndividualIdvCheck.PENDING_REVIEW;
        else status = IndividualIdvCheck.NO_MATCH;
        Boolean expiryMismatch = null;
        if (map.expiryFact() != null && data.get(map.expiryFact()) != null) {
            LocalDate stated = IndividualService.parseStored(String.valueOf(data.get(map.expiryFact())));
            LocalDate captured = IndividualService.parseStored(before.getIdExpiry());
            expiryMismatch = stated != null && captured != null ? !stated.equals(captured)
                    : stated != null ? Boolean.TRUE : null;
        }
        String finalStatus = status;
        Boolean mismatch = expiryMismatch;
        Object[] result = tx.execute(s -> {
            keyedLock.lock(IndividualService.IDV, before.getReference());
            Individual now = people.findById(before.getId()).orElseThrow();
            if (!Objects.equals(now.getIdIndex(), indexBefore)
                    || !Objects.equals(IndividualService.currentFingerprint(now), fpBefore)) {
                return new Object[]{null};
            }
            IndividualIdvCheck c = new IndividualIdvCheck();
            c.setIndividualId(now.getId());
            c.setIndividualRef(now.getReference());
            c.setMethod(IndividualIdvCheck.ONLINE);
            c.setStatus(finalStatus);
            c.setIdentityFingerprint(fpBefore);
            c.setCounterpartyId(cp.getId());
            c.setCounterpartyRef(cp.getReference());
            c.setDomain(map.domain());
            c.setProviderCode(record.get("providerCode") == null ? null : String.valueOf(record.get("providerCode")));
            c.setHubRecordId(recordId);
            c.setCallUid(callUid);
            c.setEvidenceSha256(record.get("evidenceSha256") == null ? null : String.valueOf(record.get("evidenceSha256")));
            c.setSubjectMasked(expectedMask);
            c.setMatchResult(matchValue == null ? null : String.valueOf(matchValue));
            c.setExpiryMismatch(mismatch);
            c.setFacts(data);
            c.setRequestedBy(who);
            c.setRecordedBy(who);
            c.setRecordedAt(Instant.now());
            IndividualIdvCheck out = checks.save(c);
            audit.human(who, "INDIVIDUAL_IDV_RECORDED", "Individual", now.getReference(),
                    "Online ID&V check " + out.getId() + " through " + map.domain() + " on " + cp.getReference() + ": "
                            + finalStatus + (Boolean.TRUE.equals(mismatch) ? " (the registry states a different ID expiry; not applied)" : ""),
                    IndividualService.detail("checkId", out.getId(), "method", IndividualIdvCheck.ONLINE,
                            "domain", map.domain(), "hubRecordId", recordId, "callUid", callUid,
                            "evidenceSha256", out.getEvidenceSha256(), "subjectMasked", expectedMask,
                            "matchResult", out.getMatchResult(), "status", finalStatus, "expiryMismatch", mismatch));
            return new Object[]{out};
        });
        if (result == null || result[0] == null) {
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), "STALE",
                    "the person's identity was corrected during the call");
            throw ApiException.conflict("INDIVIDUAL_IDV_STALE: the person's identity was corrected while the check ran; "
                    + "nothing was recorded — run the check again");
        }
        IndividualIdvCheck saved = (IndividualIdvCheck) result[0];
        return tx.execute(s -> view(saved, saved.getIdentityFingerprint()));
    }

    private void notPerformed(String who, String ref, String cpRef, String domain, String code, String why) {
        try {
            audit.human(who, "INDIVIDUAL_IDV_NOT_PERFORMED", "Individual", ref,
                    "Online ID&V check through " + domain + " on " + cpRef + " not performed (" + code + ")",
                    IndividualService.detail("domain", domain, "counterpartyRef", cpRef, "code", code,
                            "reason", why == null ? null : why.length() > 500 ? why.substring(0, 500) : why));
        } catch (RuntimeException e) {
            // the refusal itself stands; a trail write that fails never turns it into a success
        }
    }

    // ============================================================================================ verify / reject

    public Map<String, Object> decide(String ref, Long checkId, boolean verify, IndividualService.ReasonRequest req,
                                      String actor) {
        String act = verify ? "verifying an ID&V check" : "rejecting an ID&V check";
        String who = register.requirePerson(actor, act);
        directory.require(who, ProtectedAction.INDIVIDUAL_IDV_VERIFY);
        String reason = req == null || req.reason() == null ? "" : req.reason().strip();
        if (reason.isEmpty()) throw ApiException.badRequest("a reason is required");
        IndividualIdentityPolicySchema.Policy policy = verify ? register.policy() : null;
        Individual first = register.person(ref);
        IndividualIdvCheck saved = tx.execute(s -> {
            keyedLock.lock(IndividualService.IDV, first.getReference());
            Individual p = people.findById(first.getId()).orElseThrow();
            if (p.getIdIndex() == null) {
                // anonymised: both fingerprints are NULL, so the STALE comparison below would read null == null as
                // "unchanged" — an erased identity is never verified or rejected (review d-correctness-2)
                throw ApiException.conflict("INDIVIDUAL_ANONYMISED: " + p.getReference() + " has been anonymised; its "
                        + "checks can no longer be decided");
            }
            List<IndividualIdvCheck> all = checks.findByIndividualIdOrderByIdDesc(p.getId());
            IndividualIdvCheck c = all.stream().filter(x -> x.getId().equals(checkId)).findFirst()
                    .orElseThrow(() -> ApiException.notFound("No ID&V check " + checkId + " of " + p.getReference()));
            IndividualIdvCheck latest = all.stream().filter(x -> !IndividualIdvCheck.NOT_PERFORMED.equals(x.getStatus()))
                    .findFirst().orElse(null);
            if (!IndividualIdvCheck.PENDING_REVIEW.equals(c.getStatus()) || latest == null || !latest.getId().equals(c.getId())) {
                throw ApiException.conflict("INDIVIDUAL_IDV_NOT_DECIDABLE: check " + checkId + " is " + c.getStatus()
                        + (latest != null && !latest.getId().equals(c.getId()) ? " and not the person's latest check (" + latest.getId() + ")" : "")
                        + "; only the latest PENDING_REVIEW check is decided");
            }
            if (who.equalsIgnoreCase(c.getRecordedBy()) || who.equalsIgnoreCase(c.getRequestedBy())) {
                throw ApiException.forbiddenAutonomy("'" + who + "' recorded or requested check " + checkId
                        + "; a different person verifies or rejects it (maker ≠ checker)");
            }
            if (!Objects.equals(c.getIdentityFingerprint(), IndividualService.currentFingerprint(p))) {
                throw ApiException.conflict("INDIVIDUAL_IDV_STALE: " + p.getReference() + "'s identity was corrected after "
                        + "check " + checkId + " was taken; it can no longer be decided — record a new check");
            }
            if (verify && IndividualIdvCheck.MANUAL.equals(c.getMethod())) {
                // the document's integrity is read again at the decision, not only when the check was recorded: a
                // document QUARANTINED or REJECTED since then never verifies an identity (review d-governance-2). A
                // reject stays open — refusing a check is never the unsafe direction.
                String refusal = dms.notServedBecause(c.getDocumentId());
                if (refusal != null) {
                    throw ApiException.conflict("INDIVIDUAL_IDV_DOCUMENT_NOT_SERVED: " + refusal + "; check " + checkId
                            + " cannot be verified — reject it, or record a new check on another document");
                }
            }
            Instant now = Instant.now();
            c.setStatus(verify ? IndividualIdvCheck.VERIFIED : IndividualIdvCheck.REJECTED);
            c.setDecidedBy(who);
            c.setDecidedAt(now);
            c.setDecisionReason(reason);
            if (verify) {
                LocalDate until = now.atZone(ZoneOffset.UTC).toLocalDate().plusDays(policy.validForDays());
                LocalDate exp = IndividualService.parseStored(p.getIdExpiry());
                if (exp != null && exp.isBefore(until)) until = exp;
                c.setValidUntil(until);
            }
            IndividualIdvCheck out = checks.save(c);
            audit.human(who, verify ? "INDIVIDUAL_IDV_VERIFIED" : "INDIVIDUAL_IDV_REJECTED", "Individual", p.getReference(),
                    "ID&V check " + out.getId() + " " + (verify ? "verified, valid until " + out.getValidUntil() : "rejected"),
                    // the reason is kept on the check (encrypted at rest, read by a person, anonymised by G3); the
                    // trail — readable more widely and never erased — records only that one was given (d-privacy-6)
                    IndividualService.detail("checkId", out.getId(), "method", out.getMethod(), "reasonGiven", true,
                            "validUntil", out.getValidUntil() == null ? null : out.getValidUntil().toString(),
                            "recordedBy", out.getRecordedBy(), "policyVersion", policy == null ? null : policy.version()));
            return out;
        });
        return tx.execute(s -> view(saved, saved.getIdentityFingerprint()));
    }
}
