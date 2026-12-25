package com.helix.counterparty.individual;

import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.individual.IndividualIdentityPolicySchema;
import com.helix.common.privacy.ConfigMasters;
import com.helix.common.privacy.DataProtection;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.extdata.ExternalDataCall;
import com.helix.counterparty.extdata.ExternalDataCallRepository;
import com.helix.counterparty.extdata.ExternalDataHub;
import com.helix.counterparty.extdata.ExternalDataRecord;
import com.helix.counterparty.extdata.ExternalDataRecordRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * A consumer-bureau report on a person (U4 lane e): a person linked to a counterparty, asked through the governed
 * {@code personFacts} domain the individuals policy's {@code consumerBureau} block names for their ID type, under every
 * rule of the external-data hub, only with their recorded consent.
 *
 * <ul>
 *   <li><b>The act.</b> A named person holding {@code individual-maintain} (and the hub's {@code external-data-fetch})
 *       asks it for a person with an ACTIVE role on the counterparty and an ACTIVE CONSENT_RECORD whose subject is the
 *       person, for the block's purpose, GIVEN, given no later than now and naming this counterparty (read strictly: an
 *       outage is 502). The hub is called in-process OUTSIDE any transaction with the person's ID as the ONLY
 *       identifier: never the name, never the date of birth, never the counterparty's own identifiers.</li>
 *   <li><b>Attribution.</b> Only a record this call LANDED counts: the call-log row is this actor's, on this
 *       counterparty and domain, names the record and holds the masked ID; inside the transaction the record is the
 *       person's (subject kind INDIVIDUAL), of this call and of the asked domain. Anything else is 409
 *       {@code INDIVIDUAL_BUREAU_UNATTRIBUTABLE}, nothing written.</li>
 *   <li><b>Never writes</b> the counterparty master, a KYC status, a rating input or the person's row. The ID is never in
 *       an audit detail, a log line or a lock key; the facts are never in an audit detail.</li>
 * </ul>
 */
@Service
public class IndividualBureauService {

    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(IndividualBureauService.class);

    public static final String BUREAU = KeyedLock.register("individual-bureau");

    private static final String NOT_PERFORMED = "INDIVIDUAL_BUREAU_NOT_PERFORMED";

    private final IndividualService register;
    private final IndividualRepository people;
    private final IndividualRoleRepository roles;
    private final IndividualBureauCheckRepository checks;
    private final ExternalDataHub hub;
    private final ExternalDataCallRepository calls;
    private final ExternalDataRecordRepository records;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final ConfigMasters config;
    private final TransactionTemplate tx;

    public IndividualBureauService(IndividualService register, IndividualRepository people, IndividualRoleRepository roles,
                                   IndividualBureauCheckRepository checks, ExternalDataHub hub,
                                   ExternalDataCallRepository calls, ExternalDataRecordRepository records,
                                   ActorDirectory directory, AuditService audit, KeyedLock keyedLock,
                                   PlatformTransactionManager txm,
                                   @Value("${helix.config-service.base-url:}") String configUrl) {
        this.register = register;
        this.people = people;
        this.roles = roles;
        this.checks = checks;
        this.hub = hub;
        this.calls = calls;
        this.records = records;
        this.directory = directory;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.config = new ConfigMasters(configUrl);
        this.tx = new TransactionTemplate(txm);
    }

    public record BureauRequest(Long counterpartyId, String providerCode) {
    }

    private static IndividualIdentityPolicySchema.ConsumerBureau requireConfigured(IndividualIdentityPolicySchema.Policy p) {
        if (p.consumerBureau() == null) {
            throw ApiException.conflict("INDIVIDUAL_BUREAU_NOT_CONFIGURED: the individuals policy names no consumer bureau "
                    + "(its consumerBureau block is absent), so no person's bureau report can be asked; nothing was sent "
                    + "or written");
        }
        return p.consumerBureau();
    }

    // ============================================================================================ read

    /** {@code GET /api/individuals/{ref}/bureau?counterpartyId=}: every report on that counterparty, newest first. */
    public Map<String, Object> read(String ref, Long counterpartyId, String actor) {
        String who = register.requirePerson(actor, "reading a person's bureau reports");
        register.requireIdentityDocumentReader(who, "reading a person's bureau reports");
        if (counterpartyId == null) throw ApiException.badRequest("counterpartyId is required");
        // the policy decides only `expired`: a policy that cannot be read leaves it Not stated, never a guess
        IndividualIdentityPolicySchema.ConsumerBureau read;
        String policyNote = null;
        try {
            read = register.policy().consumerBureau();
        } catch (ApiException e) {
            read = null;
            policyNote = "the individuals policy could not be read (" + e.getMessage() + "), so `expired` is not stated";
        }
        IndividualIdentityPolicySchema.ConsumerBureau cb = read;
        String note = policyNote;
        return tx.execute(s -> {
            Individual p = register.person(ref);
            Counterparty cp = register.counterparty(counterpartyId);
            String fp = IndividualService.currentFingerprint(p);
            Instant now = Instant.now();
            List<Map<String, Object>> rows = new ArrayList<>();
            for (IndividualBureauCheck c : checks.findByIndividualIdAndCounterpartyIdOrderByIdDesc(p.getId(), cp.getId())) {
                rows.add(view(c, fp, cb == null ? null : cb.validForDays(), now));
            }
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("individualRef", p.getReference());
            out.put("counterpartyId", cp.getId());
            out.put("counterpartyRef", cp.getReference());
            if (note != null) out.put("policyNote", note);
            else out.put("configured", cb != null);
            if (cb != null) out.put("validForDays", cb.validForDays());
            out.put("checks", rows);
            out.put("note", "a bureau report counts only for the counterparty it was asked on; it is a person's report, "
                    + "never a fact of the counterparty");
            return out;
        });
    }

    static Map<String, Object> view(IndividualBureauCheck c, String currentFingerprint, Integer validForDays, Instant now) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", c.getId());
        m.put("individualRef", c.getIndividualRef());
        m.put("counterpartyRef", c.getCounterpartyRef());
        m.put("idType", c.getIdType());
        m.put("domain", c.getDomain());
        m.put("providerCode", c.getProviderCode());
        m.put("hubRecordId", c.getHubRecordId());
        m.put("callUid", c.getCallUid());
        m.put("evidenceSha256", c.getEvidenceSha256());
        m.put("evidenceStoredDocumentId", c.getEvidenceStoredDocId());
        m.put("asOf", c.getAsOf() == null ? null : c.getAsOf().toString());
        m.put("subjectMasked", c.getSubjectMasked());
        m.put("consentKey", c.getConsentKey());
        m.put("consentVersion", c.getConsentVersion());
        m.put("resultStatus", c.getResultStatus());
        m.put("facts", c.getFacts());
        m.put("stale", currentFingerprint == null || !Objects.equals(currentFingerprint, c.getIdentityFingerprint()));
        // the date rule the derived bureauScore uses: valid through the recorded day + validForDays (UTC)
        m.put("expired", validForDays == null || c.getRecordedAt() == null ? null
                : now.atZone(java.time.ZoneOffset.UTC).toLocalDate()
                        .isAfter(c.getRecordedAt().atZone(java.time.ZoneOffset.UTC).toLocalDate().plusDays(validForDays)));
        m.put("requestedBy", c.getRequestedBy());
        m.put("recordedAt", c.getRecordedAt() == null ? null : c.getRecordedAt().toString());
        return m;
    }

    // ============================================================================================ the act

    public Map<String, Object> ask(String ref, BureauRequest req, String actor) {
        String who = register.requirePerson(actor, "asking a person's bureau report");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        if (req == null || req.counterpartyId() == null) throw ApiException.badRequest("counterpartyId is required");
        IndividualIdentityPolicySchema.Policy policy = register.policy();
        IndividualIdentityPolicySchema.ConsumerBureau cb = requireConfigured(policy);
        Individual before = register.person(ref);
        IndividualIdentityPolicySchema.BureauCheck map = cb.checkFor(before.getIdType());
        if (map == null) {
            throw ApiException.conflict("INDIVIDUAL_BUREAU_NO_CHECK_FOR_ID_TYPE: the policy's consumer bureau asks on no "
                    + "check for " + before.getIdType() + "; nothing was sent or written");
        }
        if (before.getIdIndex() == null) throw ApiException.conflict("INDIVIDUAL_ANONYMISED: " + ref + " has been anonymised");
        Counterparty cp = register.counterparty(req.counterpartyId());
        boolean linked = Boolean.TRUE.equals(tx.execute(s -> roles.findByCounterpartyIdOrderByIdAsc(cp.getId()).stream()
                .anyMatch(r -> r.isActive() && r.getIndividualId().equals(before.getId()))));
        if (!linked) {
            throw ApiException.conflict("INDIVIDUAL_BUREAU_NO_ROLE: " + before.getReference() + " holds no active role on "
                    + cp.getReference() + "; a person's bureau report is asked through a counterparty they are linked to");
        }
        ConfigMasters.Rec consent = consentOf(before.getReference(), cp.getReference(), cb.consentPurpose());
        String indexBefore = before.getIdIndex();
        String fpBefore = IndividualService.currentFingerprint(before);
        String clear = before.getNationalId();
        String expectedMask = ExternalDataHub.mask(clear);
        Map<String, Object> answer;
        try {
            // In-process, outside any transaction: every hub rule stands. The clear ID leaves only here, as the
            // request's one identifier; the name and the date of birth are never sent.
            answer = hub.fetchOfPerson(cp.getId(), map.domain(), IndividualService.blankToNull(req.providerCode()),
                    Map.of(map.identifierKey(), clear), who);
        } catch (ApiException e) {
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), "HUB_REFUSED", e.getMessage());
            throw e;
        } catch (RuntimeException e) {
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), "HUB_FAILED", "the hub call failed");
            throw new ApiException(HttpStatus.BAD_GATEWAY, NOT_PERFORMED + ": the bureau report could not be obtained; "
                    + "nothing was recorded");
        }
        String outcome = String.valueOf(answer.get("outcome"));
        if (!"STATED".equals(String.valueOf(answer.get("state")))) {
            // U4 lane e: never the hub's reason text here — on a provider 4xx it quotes the provider's own words, which
            // may echo the identifier. Only the hub's outcome code and the call uid reach the trail and the answer.
            String lastUid = lastCallUid(answer);
            String why = "the hub answered " + outcome + (lastUid == null ? "" : " (call " + lastUid + ")");
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), outcome, why);
            throw new ApiException(HttpStatus.BAD_GATEWAY, NOT_PERFORMED + ": the bureau gave no usable answer (" + why
                    + "; the call log holds the attempt); nothing was recorded");
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> record = answer.get("record") instanceof Map<?, ?> r ? (Map<String, Object>) r : null;
        Long recordId = record == null || !(record.get("id") instanceof Number n) ? null : n.longValue();
        String callUid = record == null || record.get("callUid") == null ? null : String.valueOf(record.get("callUid"));
        String unattributable = null;
        ExternalDataCall call = null;
        if (!"LANDED".equals(outcome)) {
            unattributable = "the hub answered " + outcome + ", not a record landed by this call"
                    + ("DUPLICATE".equals(outcome) ? " (the provider repeated the report already on record, same reference"
                    + " and bytes; a check is recorded only from a report this call landed, so ask again once the provider"
                    + " issues a new report)" : "");
        } else if (recordId == null || callUid == null) {
            unattributable = "the hub's answer names no record and call";
        } else {
            call = calls.findFirstByCallUid(callUid).orElse(null);
            if (call == null) unattributable = "the call log holds no call for this answer";
            else if (!who.equals(call.getRequestedBy())) unattributable = "the call was not made by " + who;
            else if (!cp.getId().equals(call.getCounterpartyId())) unattributable = "the call was made on another counterparty";
            else if (!map.domain().equals(call.getDomain())) unattributable = "the call was made on another domain";
            else if (!recordId.equals(call.getRecordId())) unattributable = "the call names another record";
            else if (!expectedMask.equals(call.getSubjectMasked())) unattributable = "the call was asked on another subject";
        }
        if (unattributable != null) {
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), "UNATTRIBUTABLE", unattributable);
            throw ApiException.conflict("INDIVIDUAL_BUREAU_UNATTRIBUTABLE: " + unattributable + "; nothing was recorded");
        }
        String pinnedEvidence = call.getResponseSha256();
        String[] problem = new String[1];
        IndividualBureauCheck saved = tx.execute(s -> {
            keyedLock.lock(BUREAU, before.getReference());
            Individual now = people.findById(before.getId()).orElseThrow();
            if (!Objects.equals(now.getIdIndex(), indexBefore)
                    || !Objects.equals(IndividualService.currentFingerprint(now), fpBefore)) {
                problem[0] = "STALE";
                return null;
            }
            ExternalDataRecord rec = records.findById(recordId).orElse(null);
            if (rec == null || !"INDIVIDUAL".equals(rec.getSubjectKind()) || !callUid.equals(rec.getCallUid())
                    || !map.domain().equals(rec.getDomain()) || !cp.getId().equals(rec.getCounterpartyId())) {
                problem[0] = "the landed record is not this call's person report";
                return null;
            }
            if (checks.existsByCallUid(callUid)) {
                problem[0] = "the call is already recorded";
                return null;
            }
            IndividualBureauCheck c = new IndividualBureauCheck();
            c.setIndividualId(now.getId());
            c.setIndividualRef(now.getReference());
            c.setCounterpartyId(cp.getId());
            c.setCounterpartyRef(cp.getReference());
            c.setPolicyVersion(policy.version());
            c.setIdType(now.getIdType());
            c.setDomain(map.domain());
            c.setProviderCode(rec.getProviderCode());
            c.setHubRecordId(rec.getId());
            c.setCallUid(callUid);
            c.setEvidenceSha256(pinnedEvidence);
            c.setEvidenceStoredDocId(rec.getEvidenceStoredDocId());
            c.setAsOf(rec.getAsOf());
            c.setSubjectMasked(expectedMask);
            c.setIdentityFingerprint(fpBefore);
            c.setConsentKey(consent.recordKey());
            c.setConsentVersion(consent.version());
            c.setResultStatus(rec.getResultStatus());
            c.setFacts(rec.getData() == null ? new LinkedHashMap<>() : new LinkedHashMap<>(rec.getData()));
            c.setRequestedBy(who);
            c.setRecordedAt(Instant.now());
            IndividualBureauCheck out = checks.save(c);
            audit.human(who, "INDIVIDUAL_BUREAU_RECORDED", "Individual", now.getReference(),
                    "Bureau report " + out.getId() + " through " + map.domain() + " on " + cp.getReference() + ": "
                            + out.getResultStatus(),
                    IndividualService.detail("checkId", out.getId(), "counterpartyRef", cp.getReference(),
                            "domain", map.domain(), "providerCode", rec.getProviderCode(), "hubRecordId", rec.getId(),
                            "callUid", callUid,
                            "evidenceSha256", pinnedEvidence, "consentKey", consent.recordKey(),
                            "consentVersion", consent.version(), "resultStatus", out.getResultStatus()));
            return out;
        });
        if (saved == null) {
            if ("STALE".equals(problem[0])) {
                notPerformed(who, before.getReference(), cp.getReference(), map.domain(), "STALE",
                        "the person's identity was corrected during the call");
                throw ApiException.conflict("INDIVIDUAL_BUREAU_STALE: the person's identity was corrected while the report "
                        + "was asked; nothing was recorded — ask again");
            }
            notPerformed(who, before.getReference(), cp.getReference(), map.domain(), "UNATTRIBUTABLE", problem[0]);
            throw ApiException.conflict("INDIVIDUAL_BUREAU_UNATTRIBUTABLE: " + problem[0] + "; nothing was recorded");
        }
        return tx.execute(s -> {
            Individual p = people.findById(saved.getIndividualId()).orElseThrow();
            return view(saved, IndividualService.currentFingerprint(p), cb.validForDays(), Instant.now());
        });
    }

    /**
     * The ACTIVE CONSENT_RECORD this report may be asked under: the LATEST record (highest id) whose subject is the
     * person, for the block's purpose, naming this counterparty and given no later than now — whatever its status. Consent
     * stands only when that latest record is GIVEN: a withdrawal recorded under any key (a new version of the same key, or
     * a later key) means no consent, whatever earlier records say; a GIVEN record later than a withdrawn one restores it.
     * Read strictly (an outage is 502).
     */
    private ConfigMasters.Rec consentOf(String personRef, String cpRef, String purpose) {
        ConfigMasters.Read r = config.listActive(DataProtection.CONSENT);
        if (!r.ok()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "INDIVIDUAL_BUREAU_CONSENT_UNREADABLE: " + DataProtection.CONSENT
                    + " could not be read (" + r.reason() + "); nothing was sent or written");
        }
        ConfigMasters.Rec latest = latestConsent(r.records(), personRef, purpose, cpRef, Instant.now());
        if (latest == null || !"GIVEN".equals(DataProtection.consentStatus(latest.payload()))) {
            throw ApiException.conflict("INDIVIDUAL_BUREAU_NO_CONSENT: no active consent of " + personRef + " for "
                    + purpose + " naming " + cpRef + " is recorded" + (latest == null ? "" : " (the latest record, "
                    + latest.recordKey() + ", is withdrawn)") + "; nothing was sent or written");
        }
        return latest;
    }

    /**
     * U4 lane e: the latest ACTIVE consent record (highest id) for this person, purpose and counterparty, given no later
     * than {@code now}, GIVEN or WITHDRAWN; null when there is none. One rule for the door and the derived bureauScore.
     */
    static ConfigMasters.Rec latestConsent(List<ConfigMasters.Rec> records, String personRef, String purpose, String cpRef,
                                           Instant now) {
        ConfigMasters.Rec best = null;
        for (ConfigMasters.Rec rec : records == null ? List.<ConfigMasters.Rec>of() : records) {
            Map<String, Object> p = rec.payload();
            if (p == null) continue;
            if (!personRef.equals(str(p.get("subjectRef")))) continue;
            if (!purpose.equals(str(p.get("purpose")))) continue;
            if (!cpRef.equals(str(p.get("counterpartyRef")))) continue;
            Instant given = DataProtection.instant(p.get("givenAt"));
            if (given == null || given.isAfter(now)) continue;
            if (best == null || (rec.id() != null && (best.id() == null || rec.id() > best.id()))) best = rec;
        }
        return best;
    }

    /** The call uid of the answer's last attempt, or null (the hub's attempts carry {@code callUid}). */
    private static String lastCallUid(Map<String, Object> answer) {
        if (!(answer.get("attempts") instanceof List<?> l) || l.isEmpty()) return null;
        Object last = l.get(l.size() - 1);
        return last instanceof Map<?, ?> m && m.get("callUid") != null ? String.valueOf(m.get("callUid")) : null;
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o).strip();
    }

    private void notPerformed(String who, String ref, String cpRef, String domain, String code, String why) {
        try {
            tx.executeWithoutResult(s -> audit.human(who, NOT_PERFORMED, "Individual", ref,
                    "Bureau report through " + domain + " on " + cpRef + " not performed (" + code + ")",
                    IndividualService.detail("domain", domain, "counterpartyRef", cpRef, "code", code,
                            "reason", why == null ? null : why.length() > 500 ? why.substring(0, 500) : why)));
        } catch (RuntimeException e) {
            // the refusal itself stands; a trail write that fails never turns it into a success, and is never silent
            LOG.warn("INDIVIDUAL_BUREAU_NOT_PERFORMED for {} on {} ({}) could not be written to the trail: {}",
                    ref, cpRef, code, e.getMessage());
        }
    }
}
