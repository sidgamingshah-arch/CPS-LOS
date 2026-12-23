package com.helix.counterparty.individual;

import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditEventRepository;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.individual.IndividualIdentityPolicySchema;
import com.helix.common.ingest.ExternalDataDomains;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.ScreeningHit;
import com.helix.counterparty.extdata.ExternalDataCall;
import com.helix.counterparty.extdata.ExternalDataCallRepository;
import com.helix.counterparty.extdata.ExternalDataHub;
import com.helix.counterparty.extdata.ExternalDataRecord;
import com.helix.counterparty.extdata.ExternalDataRecordRepository;
import com.helix.counterparty.extdata.ExternalDataRegistry;
import com.helix.counterparty.repo.ScreeningHitRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * Per-person screening (Theme P, week 4, P2a): a person linked to a counterparty is screened through the governed
 * SCREENING domain the individuals policy names, under every rule of the external-data hub.
 *
 * <ul>
 *   <li><b>The act.</b> A named person holding {@code individual-maintain} (and the hub's own
 *       {@code external-data-fetch}) asks it for a person with an ACTIVE role on the counterparty. The hub is called
 *       in-process OUTSIDE any transaction with the person's name (and nationality when the policy names a key for it)
 *       as REQUEST identifiers; the date of birth is never sent. The hits land through the existing screening connector
 *       on the counterparty, OPEN, tagged with the hub record they came from — so an open hit blocks the counterparty's
 *       KYC sign-off exactly as any other.</li>
 *   <li><b>Attribution.</b> A LANDED answer counts only when the call-log row is this actor's, on this counterparty and
 *       domain, names the record, and holds the composite masked subject of what was sent. A DUPLICATE counts only as
 *       {@code REPEATED_CURRENT}: its record is this person's own latest pinned record on the counterparty and the latest
 *       call row is this actor's — or as {@code ADOPTED_CURRENT}: its record is the CURRENT record of (counterparty,
 *       domain), no person's screening pins it, its own landing call row was made on this counterparty and domain on
 *       this person's composite masked subject, and THIS person's latest refused screening on (counterparty, domain)
 *       that left a record unpinned (STALE, or a save that failed — its {@code INDIVIDUAL_SCREENING_NOT_PERFORMED}
 *       detail names {@code hubRecordId} and {@code landingCallUid}) named that record and its landing call, with the
 *       latest call row this actor's. A masked subject is not a person (two names can share it), so another person's
 *       repeat of that record is never attributed to them. Anything else is 409
 *       {@code INDIVIDUAL_SCREENING_UNATTRIBUTABLE}, nothing written. The row pins the call this screening made and that
 *       call's response hash, never an earlier call's.</li>
 *   <li><b>Derived state</b> (never stored): NONE · CLEAR · MATCH_OPEN (a hit OPEN / ESCALATED) · MATCH_EXIT (a hit
 *       disposed EXIT) · DISPOSED (every hit FALSE_POSITIVE / TRUE_POSITIVE_CLEARED) · STALE (the identity moved since)
 *       · EXPIRED (older than {@code validForDays}). It reads the person's OWN pinned record, never the counterparty's
 *       current one, and counts only for the counterparty it was asked on.</li>
 *   <li><b>Never writes</b> a KYC status, the counterparty master, a hit's disposition or the person's row.</li>
 * </ul>
 */
@Service
public class IndividualScreeningService {

    public static final String SCREENING = KeyedLock.register("individual-screening");

    public static final String NONE = "NONE";
    public static final String CLEAR = "CLEAR";
    public static final String MATCH_OPEN = "MATCH_OPEN";
    public static final String MATCH_EXIT = "MATCH_EXIT";
    public static final String DISPOSED = "DISPOSED";
    public static final String STALE = "STALE";
    public static final String EXPIRED = "EXPIRED";

    private final IndividualService register;
    private final IndividualRepository people;
    private final IndividualRoleRepository roles;
    private final IndividualScreeningRepository screenings;
    private final ScreeningHitRepository hits;
    private final ExternalDataHub hub;
    private final ExternalDataRegistry registry;
    private final ExternalDataCallRepository calls;
    private final ExternalDataRecordRepository records;
    private final AuditEventRepository auditEvents;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;

    public IndividualScreeningService(IndividualService register, IndividualRepository people,
                                      IndividualRoleRepository roles, IndividualScreeningRepository screenings,
                                      ScreeningHitRepository hits, ExternalDataHub hub, ExternalDataRegistry registry,
                                      ExternalDataCallRepository calls, ExternalDataRecordRepository records,
                                      AuditEventRepository auditEvents, ActorDirectory directory, AuditService audit,
                                      KeyedLock keyedLock, PlatformTransactionManager txm) {
        this.register = register;
        this.people = people;
        this.roles = roles;
        this.screenings = screenings;
        this.hits = hits;
        this.hub = hub;
        this.registry = registry;
        this.calls = calls;
        this.records = records;
        this.auditEvents = auditEvents;
        this.directory = directory;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
    }

    public record ScreenRequest(Long counterpartyId, String providerCode) {
    }

    // ============================================================================================ derived state

    /**
     * The person's screening state on one counterparty from its latest row (null = NONE) and the hits that landed from
     * that row's record. Pure; shared by the read and the KYC gate.
     */
    public static Map<String, Object> state(Individual p, IndividualScreening latest, List<ScreeningHit> recordHits,
                                            int validForDays, Instant now) {
        Map<String, Object> m = new LinkedHashMap<>();
        if (latest == null) {
            m.put("state", NONE);
            m.put("reason", "no screening has been recorded for this person on this counterparty");
            return m;
        }
        int open = 0, exit = 0, disposed = 0;
        for (ScreeningHit h : recordHits) {
            String d = h.getDisposition();
            if ("OPEN".equals(d) || "ESCALATED".equals(d)) open++;
            else if ("EXIT".equals(d)) exit++;
            else disposed++;
        }
        String fp = IndividualService.currentFingerprint(p);
        Instant validUntil = latest.getRecordedAt().plus(Duration.ofDays(validForDays));
        String state;
        if (open > 0) state = MATCH_OPEN;
        else if (exit > 0) state = MATCH_EXIT;
        else if (fp == null || !Objects.equals(fp, latest.getIdentityFingerprint())) state = STALE;
        else if (now.isAfter(validUntil)) state = EXPIRED;
        else if (disposed > 0) state = DISPOSED;
        else state = CLEAR;
        m.put("state", state);
        m.put("screeningId", latest.getId());
        m.put("recordedAt", latest.getRecordedAt().toString());
        m.put("validUntil", validUntil.toString());
        m.put("result", latest.getResult());
        m.put("hits", recordHits.size());
        m.put("openHits", open);
        m.put("exitHits", exit);
        m.put("disposedHits", disposed);
        m.put("passes", CLEAR.equals(state) || DISPOSED.equals(state));
        return m;
    }

    /** The state, read inside the caller's transaction (the gate) or a read. */
    Map<String, Object> stateOn(Individual p, Long counterpartyId, int validForDays) {
        List<IndividualScreening> rows = screenings.findByIndividualIdAndCounterpartyIdOrderByIdDesc(p.getId(), counterpartyId);
        IndividualScreening latest = rows.isEmpty() ? null : rows.get(0);
        List<ScreeningHit> recordHits = latest == null ? List.of() : hits.findByExternalRecordIdOrderByIdAsc(latest.getHubRecordId());
        return state(p, latest, recordHits, validForDays, Instant.now());
    }

    // ============================================================================================ read

    /** {@code GET /api/individuals/{ref}/screening?counterpartyId=}: the derived state and every row on that counterparty. */
    public Map<String, Object> read(String ref, Long counterpartyId, String actor) {
        String who = register.requirePerson(actor, "reading a person's screening");
        register.requireIdentityDocumentReader(who, "reading a person's screening");
        if (counterpartyId == null) throw ApiException.badRequest("counterpartyId is required");
        IndividualIdentityPolicySchema.Policy policy = register.policy();
        IndividualIdentityPolicySchema.Screening sc = requireConfigured(policy);
        return tx.execute(s -> {
            Individual p = register.person(ref);
            Counterparty cp = register.counterparty(counterpartyId);
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("individualRef", p.getReference());
            out.put("counterpartyId", cp.getId());
            out.put("counterpartyRef", cp.getReference());
            out.put("domain", sc.domain());
            out.put("validForDays", sc.validForDays());
            out.put("screening", stateOn(p, cp.getId(), sc.validForDays()));
            List<Map<String, Object>> rows = new ArrayList<>();
            String fp = IndividualService.currentFingerprint(p);
            for (IndividualScreening r : screenings.findByIndividualIdAndCounterpartyIdOrderByIdDesc(p.getId(), cp.getId())) {
                rows.add(view(r, fp));
            }
            out.put("screenings", rows);
            out.put("note", "a screening counts only for the counterparty it was asked on; hits are disposed on the "
                    + "counterparty's screening screen");
            return out;
        });
    }

    static Map<String, Object> view(IndividualScreening r, String currentFingerprint) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", r.getId());
        m.put("individualRef", r.getIndividualRef());
        m.put("counterpartyRef", r.getCounterpartyRef());
        m.put("domain", r.getDomain());
        m.put("providerCode", r.getProviderCode());
        m.put("hubRecordId", r.getHubRecordId());
        m.put("callUid", r.getCallUid());
        m.put("evidenceSha256", r.getEvidenceSha256());
        m.put("subjectMasked", r.getSubjectMasked());
        m.put("result", r.getResult());
        m.put("matchCount", r.getMatchCount());
        m.put("outcome", r.getOutcome());
        m.put("identityUnchanged", currentFingerprint != null && Objects.equals(currentFingerprint, r.getIdentityFingerprint()));
        m.put("requestedBy", r.getRequestedBy());
        m.put("recordedAt", r.getRecordedAt() == null ? null : r.getRecordedAt().toString());
        return m;
    }

    private static IndividualIdentityPolicySchema.Screening requireConfigured(IndividualIdentityPolicySchema.Policy policy) {
        if (policy.screening() == null) {
            throw ApiException.conflict("INDIVIDUAL_SCREENING_NOT_CONFIGURED: the individuals policy names no screening "
                    + "domain, so a person cannot be screened; nothing was sent or written");
        }
        return policy.screening();
    }

    // ============================================================================================ the act

    public Map<String, Object> screen(String ref, ScreenRequest req, String actor) {
        String who = register.requirePerson(actor, "screening a person");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        if (req == null || req.counterpartyId() == null) throw ApiException.badRequest("counterpartyId is required");
        IndividualIdentityPolicySchema.Policy policy = register.policy();
        IndividualIdentityPolicySchema.Screening sc = requireConfigured(policy);
        Individual before = register.person(ref);
        if (before.getIdIndex() == null) throw ApiException.conflict("INDIVIDUAL_ANONYMISED: " + ref + " has been anonymised");
        Counterparty cp = register.counterparty(req.counterpartyId());
        boolean linked = Boolean.TRUE.equals(tx.execute(s -> roles.findByCounterpartyIdOrderByIdAsc(cp.getId()).stream()
                .anyMatch(r -> r.isActive() && r.getIndividualId().equals(before.getId()))));
        if (!linked) {
            throw ApiException.conflict("INDIVIDUAL_SCREENING_NO_ROLE: " + before.getReference() + " holds no active role on "
                    + cp.getReference() + "; a person is screened through a counterparty they are linked to");
        }
        ExternalDataDomains.Spec domain = registry.domainsByCode().get(sc.domain());
        if (domain == null) {
            throw ApiException.conflict("INDIVIDUAL_SCREENING_NOT_CONFIGURED: the policy's screening domain " + sc.domain()
                    + " is not an active governed domain; nothing was sent or written");
        }
        if (!domain.personScreening()) {
            // review d-privacy-2: a domain the hub's generic counterparty doors could also reach is not a person door
            throw ApiException.conflict("INDIVIDUAL_SCREENING_NOT_CONFIGURED: the policy's screening domain " + sc.domain()
                    + " is not marked personScreening, so the counterparty's external-data doors could ask it too; a "
                    + "person is screened only through a domain they cannot. Nothing was sent or written");
        }
        String fpBefore = IndividualService.currentFingerprint(before);
        String indexBefore = before.getIdIndex();
        Map<String, String> sent = new LinkedHashMap<>();
        String name = before.getFullName() == null ? null : before.getFullName().strip();
        if (name == null || name.isEmpty()) throw ApiException.conflict("INDIVIDUAL_SCREENING_NO_NAME: " + ref + " holds no name");
        sent.put(sc.nameKey(), name);
        if (sc.nationalityKey() != null && before.getNationality() != null && !before.getNationality().isBlank()) {
            sent.put(sc.nationalityKey(), before.getNationality().strip());
        }
        String expectedMask = compositeMask(domain, sent);
        Map<String, Object> answer;
        try {
            answer = hub.realtimeScreeningOfPerson(cp.getId(), sc.domain(), IndividualService.blankToNull(req.providerCode()),
                    sent, who);
        } catch (ApiException e) {
            notPerformed(who, before.getReference(), cp.getReference(), sc.domain(), "HUB_REFUSED", e.getMessage());
            throw e;
        } catch (RuntimeException e) {
            notPerformed(who, before.getReference(), cp.getReference(), sc.domain(), "HUB_FAILED", "the hub call failed");
            throw new ApiException(HttpStatus.BAD_GATEWAY, "INDIVIDUAL_SCREENING_NOT_PERFORMED: the screening could not be "
                    + "completed; nothing was recorded and the person's screening state is unchanged");
        }
        Object scr = answer.get("screening");
        if (!(scr instanceof Map<?, ?> scm) || !"SCREENED".equals(scm.get("state"))) {
            String why = scr instanceof Map<?, ?> scm2 ? String.valueOf(scm2.get("reason")) : "no screening answer";
            notPerformed(who, before.getReference(), cp.getReference(), sc.domain(), String.valueOf(answer.get("outcome")), why);
            throw new ApiException(HttpStatus.BAD_GATEWAY, "INDIVIDUAL_SCREENING_NOT_PERFORMED: the screening provider gave "
                    + "no usable answer (" + why + "); nothing was recorded and this is not a clean result");
        }
        String outcome = String.valueOf(answer.get("outcome"));
        @SuppressWarnings("unchecked")
        Map<String, Object> record = answer.get("record") instanceof Map<?, ?> r ? (Map<String, Object>) r : null;
        Long recordId = record == null || !(record.get("id") instanceof Number n) ? null : n.longValue();
        String callUid = record == null || record.get("callUid") == null ? null : String.valueOf(record.get("callUid"));
        String kind;
        String unattributable = null;
        ExternalDataCall verified = null;   // the call THIS screening made, as the call log holds it (review d-correctness-1)
        if ("LANDED".equals(outcome)) {
            kind = IndividualScreening.LANDED;
            if (recordId == null || callUid == null) {
                unattributable = "the hub's answer names no record and call";
            } else {
                verified = calls.findFirstByCallUid(callUid).orElse(null);
                unattributable = callProblem(verified, who, cp.getId(), sc.domain(), recordId, expectedMask);
            }
        } else if ("DUPLICATE".equals(outcome)) {
            kind = IndividualScreening.REPEATED_CURRENT;
            List<IndividualScreening> mine = tx.execute(s ->
                    screenings.findByIndividualIdAndCounterpartyIdOrderByIdDesc(before.getId(), cp.getId()));
            IndividualScreening latest = mine == null || mine.isEmpty() ? null : mine.get(0);
            if (recordId == null) {
                unattributable = "the hub's repeated answer names no record";
            } else {
                if (latest == null || !recordId.equals(latest.getHubRecordId())) {
                    // Review d-correctness-3: a record landed for this person's subject whose screening was then refused
                    // (STALE, or a save that failed) stays CURRENT with nobody pinning it, and every identical answer
                    // replays it. It is adopted only when it is provably that landing: CURRENT, pinned by no person's
                    // screening, landed on this counterparty and domain on this composite masked subject, and named by
                    // THIS person's latest refused screening there (round 2: a masked subject is not a person).
                    kind = IndividualScreening.ADOPTED_CURRENT;
                    String orphan = tx.execute(s -> orphanProblem(recordId, cp.getId(), cp.getReference(), sc.domain(),
                            expectedMask, before.getReference()));
                    if (orphan != null) {
                        unattributable = "the provider repeated a record that is not this person's own latest screening on "
                                + cp.getReference() + " (" + orphan + ")";
                    }
                }
                if (unattributable == null) {
                    verified = calls.findFirstByCounterpartyRefAndDomainOrderByIdDesc(cp.getReference(), sc.domain())
                            .orElse(null);
                    unattributable = callProblem(verified, who, cp.getId(), sc.domain(), recordId, expectedMask);
                }
            }
        } else {
            kind = null;
            unattributable = "the hub answered " + outcome + ", not a record landed or repeated by this call";
        }
        if (unattributable != null) {
            notPerformed(who, before.getReference(), cp.getReference(), sc.domain(), "UNATTRIBUTABLE", unattributable);
            throw ApiException.conflict("INDIVIDUAL_SCREENING_UNATTRIBUTABLE: " + unattributable + "; nothing was recorded "
                    + "and the person's screening state is unchanged");
        }
        Object summary = record.get("summary");
        Object res = summary instanceof Map<?, ?> sm ? sm.get("result") : null;
        Object matches = summary instanceof Map<?, ?> sm ? sm.get("matches") : null;
        int matchCount = matches instanceof Number mn ? mn.intValue() : matches instanceof List<?> l ? l.size() : 0;
        String result = "NO_MATCH".equals(String.valueOf(res)) && matchCount == 0 ? "CLEAR" : "MATCH";
        String finalKind = kind;
        String pinnedCall = verified.getCallUid();
        String pinnedEvidence = verified.getResponseSha256();
        boolean adopting = IndividualScreening.ADOPTED_CURRENT.equals(kind);
        // A refusal from here on leaves a LANDED (or adoptable) record CURRENT and unpinned: it names that record and its
        // landing call (the record view's callUid), so only THIS person's next screening may adopt it (round 2).
        boolean leavesOrphan = adopting || IndividualScreening.LANDED.equals(kind);
        Long orphanRecord = leavesOrphan ? recordId : null;
        String orphanLandingCall = leavesOrphan ? callUid : null;
        String[] lateProblem = new String[1];
        IndividualScreening saved;
        try {
            saved = tx.execute(s -> {
                if (leavesOrphan) {
                    // a landing and an adoption of one record are serialised on the record, as two adoptions are
                    keyedLock.lockAll(SCREENING, List.of(before.getReference(), "hub-record:" + recordId));
                } else {
                    keyedLock.lock(SCREENING, before.getReference());
                }
                if (adopting) {
                    lateProblem[0] = orphanProblem(recordId, cp.getId(), cp.getReference(), sc.domain(), expectedMask,
                            before.getReference());
                    if (lateProblem[0] != null) return null;
                }
                Individual now = people.findById(before.getId()).orElseThrow();
                if (!Objects.equals(now.getIdIndex(), indexBefore)
                        || !Objects.equals(IndividualService.currentFingerprint(now), fpBefore)) {
                    return null;
                }
                IndividualScreening row = new IndividualScreening();
                row.setIndividualId(now.getId());
                row.setIndividualRef(now.getReference());
                row.setCounterpartyId(cp.getId());
                row.setCounterpartyRef(cp.getReference());
                row.setDomain(sc.domain());
                row.setProviderCode(record.get("providerCode") == null ? null : String.valueOf(record.get("providerCode")));
                row.setHubRecordId(recordId);
                row.setCallUid(pinnedCall);
                row.setEvidenceSha256(pinnedEvidence);
                row.setSubjectMasked(expectedMask);
                row.setIdentityFingerprint(fpBefore);
                row.setResult(result);
                row.setMatchCount(matchCount);
                row.setOutcome(finalKind);
                row.setRequestedBy(who);
                row.setRecordedAt(Instant.now());
                IndividualScreening out = screenings.save(row);
                audit.human(who, "INDIVIDUAL_SCREENED", "Individual", now.getReference(),
                        "Screened through " + sc.domain() + " on " + cp.getReference() + ": " + result
                                + (matchCount > 0 ? " (" + matchCount + " hit(s) landed OPEN on the counterparty)" : "")
                                + (IndividualScreening.REPEATED_CURRENT.equals(finalKind) ? " — the provider repeated the current record" : "")
                                + (adopting ? " — the provider repeated the current record an earlier, refused screening of this "
                                + "subject landed; it is attributed to this screening" : ""),
                        IndividualService.detail("screeningId", out.getId(), "counterpartyRef", cp.getReference(),
                                "domain", sc.domain(), "hubRecordId", recordId, "callUid", pinnedCall,
                                "evidenceSha256", out.getEvidenceSha256(), "subjectMasked", expectedMask,
                                "result", result, "matchCount", matchCount, "outcome", finalKind));
                return out;
            });
        } catch (RuntimeException e) {
            // the save failed: nothing is recorded, and a record this call landed stays CURRENT and unpinned — the refusal
            // names it so this person's next screening can adopt it; the failure itself is answered as it was raised
            notPerformed(who, before.getReference(), cp.getReference(), sc.domain(), "SAVE_FAILED",
                    "the screening could not be recorded", orphanRecord, orphanLandingCall);
            throw e;
        }
        if (saved == null && lateProblem[0] != null) {
            String why = "the provider repeated a record that is not this person's own latest screening on "
                    + cp.getReference() + " (" + lateProblem[0] + ")";
            notPerformed(who, before.getReference(), cp.getReference(), sc.domain(), "UNATTRIBUTABLE", why);
            throw ApiException.conflict("INDIVIDUAL_SCREENING_UNATTRIBUTABLE: " + why + "; nothing was recorded "
                    + "and the person's screening state is unchanged");
        }
        if (saved == null) {
            notPerformed(who, before.getReference(), cp.getReference(), sc.domain(), "STALE",
                    "the person's identity was corrected during the call", orphanRecord, orphanLandingCall);
            throw ApiException.conflict("INDIVIDUAL_SCREENING_STALE: the person's identity was corrected while the "
                    + "screening ran; nothing was recorded — screen the person again (a repeat of the answer that "
                    + "already landed on the counterparty is attributed to that screening)");
        }
        return tx.execute(s -> {
            Individual p = people.findById(saved.getIndividualId()).orElseThrow();
            Map<String, Object> out = view(saved, IndividualService.currentFingerprint(p));
            out.put("screening", stateOn(p, cp.getId(), sc.validForDays()));
            return out;
        });
    }

    /** The masked subject the hub's call log holds for what was sent: each REQUEST identifier in declared order. */
    static String compositeMask(ExternalDataDomains.Spec domain, Map<String, String> sent) {
        List<String> parts = new ArrayList<>();
        for (ExternalDataDomains.IdentifierType t : domain.identifierTypes()) {
            if (!"REQUEST".equals(t.source())) continue;
            String v = sent.get(t.key());
            if (v != null) parts.add(ExternalDataHub.mask(v));
        }
        String s = String.join(", ", parts);
        return s.length() > 120 ? s.substring(0, 120) : s;
    }

    private static String callProblem(ExternalDataCall call, String who, Long cpId, String domain, Long recordId,
                                      String expectedMask) {
        if (call == null) return "the call log holds no call for this answer";
        if (!who.equals(call.getRequestedBy())) return "the call was not made by " + who;
        if (!cpId.equals(call.getCounterpartyId())) return "the call was made on another counterparty";
        if (!domain.equals(call.getDomain())) return "the call was made on another domain";
        if (!recordId.equals(call.getRecordId())) return "the call names another record";
        if (!Objects.equals(expectedMask, call.getSubjectMasked())) return "the call was asked on another subject";
        return null;
    }

    /**
     * Why a repeated record is NOT an orphan of this person's screening this screening may adopt (null when it is): it
     * must be the CURRENT record of (counterparty, domain), pinned by no person's screening, its own landing call row must
     * have landed it on this counterparty and domain on this composite masked subject, and THIS person's latest refused
     * screening on (counterparty, domain) that left a record unpinned must name it and that landing call. Read inside a
     * transaction.
     */
    private String orphanProblem(Long recordId, Long cpId, String cpRef, String domain, String expectedMask,
                                 String personRef) {
        ExternalDataRecord rec = records.findById(recordId).orElse(null);
        if (rec == null) return "the hub holds no such record";
        if (!cpId.equals(rec.getCounterpartyId()) || !domain.equals(rec.getDomain())) {
            return "the record is another counterparty's or domain's";
        }
        if (!ExternalDataHub.CURRENT.equals(rec.getRecordState())) return "the record is no longer current";
        if (screenings.existsByHubRecordId(recordId)) return "another screening already holds that record";
        ExternalDataCall landing = rec.getCallUid() == null ? null : calls.findFirstByCallUid(rec.getCallUid()).orElse(null);
        if (landing == null) return "the call log holds no call that landed the record";
        if (!cpId.equals(landing.getCounterpartyId()) || !domain.equals(landing.getDomain())
                || !recordId.equals(landing.getRecordId()) || landing.isDuplicate()) {
            return "the record was not landed by a call on this counterparty and domain";
        }
        if (!Objects.equals(expectedMask, landing.getSubjectMasked())) return "the record was landed on another subject";
        if (!leftByThisPerson(personRef, cpRef, domain, recordId, rec.getCallUid())) {
            return "the record was not left by this person's latest refused screening on this counterparty";
        }
        return null;
    }

    /**
     * Whether THIS person's latest refused screening on (counterparty, domain) that left a record unpinned (its
     * {@code INDIVIDUAL_SCREENING_NOT_PERFORMED} detail names {@code landingCallUid}) named this record and the call
     * that landed it. The trail is written only by this service, append-only.
     */
    private boolean leftByThisPerson(String personRef, String cpRef, String domain, Long recordId, String landingCall) {
        if (landingCall == null) return false;
        AuditEvent latest = null;
        for (AuditEvent e : auditEvents.findByEventTypeInAndSubjectTypeAndSubjectIdIn(List.of(NOT_PERFORMED),
                "Individual", List.of(personRef))) {
            Map<String, Object> d = e.getDetail();
            if (d == null || d.get(LANDING_CALL) == null) continue;
            if (!cpRef.equals(d.get("counterpartyRef")) || !domain.equals(d.get("domain"))) continue;
            if (latest == null || e.getId() > latest.getId()) latest = e;
        }
        if (latest == null) return false;
        Map<String, Object> d = latest.getDetail();
        return landingCall.equals(String.valueOf(d.get(LANDING_CALL)))
                && d.get("hubRecordId") instanceof Number n && n.longValue() == recordId;
    }

    private static final String NOT_PERFORMED = "INDIVIDUAL_SCREENING_NOT_PERFORMED";
    private static final String LANDING_CALL = "landingCallUid";

    private void notPerformed(String who, String ref, String cpRef, String domain, String code, String why) {
        notPerformed(who, ref, cpRef, domain, code, why, null, null);
    }

    /** As above; {@code orphanRecord} / {@code landingCall} name the record a refused screening left CURRENT, unpinned. */
    private void notPerformed(String who, String ref, String cpRef, String domain, String code, String why,
                              Long orphanRecord, String landingCall) {
        try {
            tx.executeWithoutResult(s -> audit.human(who, NOT_PERFORMED, "Individual", ref,
                    "Screening through " + domain + " on " + cpRef + " not performed (" + code + ")",
                    IndividualService.detail("domain", domain, "counterpartyRef", cpRef, "code", code,
                            "reason", why == null ? null : why.length() > 500 ? why.substring(0, 500) : why,
                            "hubRecordId", orphanRecord, LANDING_CALL, landingCall)));
        } catch (RuntimeException e) {
            // the refusal itself stands; a trail write that fails never turns it into a success
        }
    }
}
