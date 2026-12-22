package com.helix.counterparty.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.ingest.Canonical.ApplicationIntake.Customer;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.IngestionRecord;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.dto.InitiationDtos.CreateProspectRequest;
import com.helix.counterparty.dto.InitiationDtos.DedupMatch;
import com.helix.counterparty.dto.InitiationDtos.DedupResult;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.repo.CounterpartyRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * Theme I (W3 lane a): the counterparty half of a channel's application intake.
 *
 * <p><b>Resolve</b> ({@code POST /api/initiation/intake/resolve}, SERVICE-only: {@code helix.counterparty.intake.writers},
 * shipped {@code system.origination-service}). The customer record's FIELD_POLICY {@code COUNTERPARTY_ONBOARDING} runs on
 * EVERY call, outside the transaction and before anything is read or written, so the answer never says whether the
 * customer is known. Then, in ONE transaction whose first statement is {@code KeyedLock("channel-intake-cp",
 * <CHANNEL>/<customer ref, else intake ref>)}, idempotent on its own guard key:
 * <ol>
 *   <li>an existing counterparty with the same (channel, customer external ref);</li>
 *   <li>else exactly ONE identifier match ({@code IDENTIFIER} / {@code NAME_AND_IDENTIFIER}) that is not DROPPED or
 *       DISCARDED — two or more are 409 {@code INTAKE_COUNTERPARTY_AMBIGUOUS}, nothing created;</li>
 *   <li>else a NEW PROSPECT ({@link InitiationService#createProspectFromIntake}): no RM of record, created by the channel's
 *       API client. A NAME-only match never links; it is listed as a possible duplicate for bank users.</li>
 * </ol>
 * The negative check runs and is recorded for bank users only. The door never approves an obligor and never writes an
 * existing counterparty.</p>
 *
 * <p><b>Adopt</b> ({@code POST /api/initiation/intake/{id}/adopt}): a named person holding {@code originate} becomes the
 * channel prospect's maker — the obligor approval then needs a DIFFERENT person.</p>
 */
@Service
public class ChannelIntakeService {

    public static final String CP_LOCK = KeyedLock.register("channel-intake-cp");
    public static final String ADOPT_LOCK = KeyedLock.register("channel-intake-adopt");

    public static final String MATCH_CHANNEL_REF = "CHANNEL_CUSTOMER_REF";
    public static final String MATCH_IDENTIFIER = "IDENTIFIER";
    public static final String MATCH_NEW = "NEW_PROSPECT";

    private final CounterpartyRepository repository;
    private final InitiationService initiation;
    private final IngestionGuard guard;
    private final KeyedLock keyedLock;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final ObjectProvider<com.helix.common.fieldpolicy.FieldPolicyService> fieldPolicy;
    private final TransactionTemplate tx;
    private final Set<String> writers;

    public ChannelIntakeService(CounterpartyRepository repository, InitiationService initiation, IngestionGuard guard,
                                KeyedLock keyedLock, ActorDirectory roles, AuditService audit,
                                ObjectProvider<com.helix.common.fieldpolicy.FieldPolicyService> fieldPolicy,
                                PlatformTransactionManager txm,
                                @Value("${helix.counterparty.intake.writers:system.origination-service}") String writers) {
        this.repository = repository;
        this.initiation = initiation;
        this.guard = guard;
        this.keyedLock = keyedLock;
        this.roles = roles;
        this.audit = audit;
        this.fieldPolicy = fieldPolicy;
        this.tx = new TransactionTemplate(txm);
        this.writers = Arrays.stream(writers.split(",")).map(String::strip).filter(x -> !x.isEmpty())
                .map(x -> x.toLowerCase(Locale.ROOT)).collect(Collectors.toUnmodifiableSet());
    }

    /** What origination sends: the channel, the intake's reference, the channel's principal and the customer. */
    public record ResolveRequest(String channel, String intakeRef, String channelPrincipal, Customer customer) {
    }

    /**
     * The resolution. Refs and codes only beyond the name / jurisdiction / segment the application row itself carries
     * (it is the bank's application). {@code possibleDuplicates} are counterparty refs a NAME alone matched.
     */
    public record Resolution(Long counterpartyId, String counterpartyRef, String counterpartyName, String jurisdiction,
                             String segment, String matchKind, List<String> possibleDuplicates,
                             boolean negativeCheckHit, boolean created, boolean replayed) {
    }

    // ================================================================ resolve

    public Resolution resolve(ResolveRequest req, String actor) {
        requireWriter(actor);
        if (req == null || req.customer() == null) throw ApiException.badRequest("customer is required");
        String channel = code(req.channel(), "channel");
        String intakeRef = text(req.intakeRef(), "intakeRef", 120);
        String principal = text(req.channelPrincipal(), "channelPrincipal", 120);
        if (PrincipalKind.byName(principal) != PrincipalKind.SERVICE || !principal.toLowerCase(Locale.ROOT).startsWith("apiclient.")) {
            throw ApiException.badRequest("channelPrincipal must be the channel's API client (apiclient.<clientId>)");
        }
        Customer c = req.customer();
        // FIELD_POLICY on EVERY intake, matched or not, before anything is read: the answer never says who is known.
        com.helix.common.fieldpolicy.FieldPolicyService fp = fieldPolicy.getIfAvailable();
        if (fp != null) fp.enforceRecord("COUNTERPARTY_ONBOARDING", c);
        if (blank(c.legalName())) throw ApiException.badRequest("customer.legalName is required");
        if (blank(c.jurisdiction())) throw ApiException.badRequest("customer.jurisdiction is required");
        if (blank(c.segment())) throw ApiException.badRequest("customer.segment is required");
        String customerRef = blank(c.customerExternalRef()) ? null : text(c.customerExternalRef(), "customerExternalRef", 120);
        String lockKey = channel + "/" + (customerRef != null ? "cust:" + customerRef : "intake:" + intakeRef);
        // The guard is per INTAKE (review fix): a later intake for the same customer resolves afresh (its negative check
        // runs again and its match kind is its own), never replaying the first intake's answer.
        String guardKey = "CP/" + channel + "/intake:" + intakeRef;
        // Every identifier the dedup matches on is locked too, in one sorted lockAll (review fix, G1): two intakes for
        // the same company under different refs or channels serialise, and the second sees the first's prospect.
        java.util.TreeSet<String> lockKeys = new java.util.TreeSet<>();
        lockKeys.add("ref:" + lockKey);
        for (String[] id : new String[][]{{"pan", c.pan()}, {"reg", c.registrationNo()}, {"gstin", c.gstin()},
                {"lei", c.lei()}, {"cin", c.cin()}}) {
            if (!blank(id[1])) lockKeys.add("id:" + id[0] + ":" + id[1].strip().toUpperCase(Locale.ROOT));
        }
        CreateProspectRequest prospect = new CreateProspectRequest(c.legalName().strip(), c.legalForm(), c.registrationNo(),
                c.pan(), c.gstin(), c.lei(), c.cin(), c.jurisdiction().strip(), c.segment().strip(), c.sector(), null, null,
                null, null, c.country(), null, false, false, false, false);
        return tx.execute(s -> {
            keyedLock.lockAll(CP_LOCK, lockKeys);                 // first statement of the transaction
            IngestionRecord prior = guard.priorIngestion(SourceSystem.APPLICATION_INTAKE, guardKey).orElse(null);
            if (prior != null) {
                Counterparty cp = repository.findByReference(prior.getCanonicalRef()).orElse(null);
                if (cp != null) {
                    return new Resolution(cp.getId(), cp.getReference(), cp.getLegalName(), cp.getJurisdiction(),
                            cp.getSegment(), summaryValue(prior.getSummary(), "match"), duplicatesOf(prior.getSummary()),
                            "true".equals(summaryValue(prior.getSummary(), "negative")), false, true);
                }
            }
            Counterparty matched = null;
            String kind;
            List<String> possible = new ArrayList<>();
            if (customerRef != null) {
                matched = repository.findBySourceChannelAndSourceExternalRef(channel, customerRef).orElse(null);
            }
            boolean negative = initiation.negativeCheck(c.legalName(), c.country()).hit();
            Map<String, Object> reopened = null;
            if (matched != null && ("DROPPED".equals(matched.getLifecycleStatus())
                    || "DISCARDED".equals(matched.getLifecycleStatus()))) {
                // Owner decision 2026-12-22: the channel's customer ref naming a dropped / discarded prospect REOPENS it
                // as a fresh draft — the customer checks start again (KYC back to NOT_STARTED, verifier cleared) and a
                // named person must adopt it again before anyone approves it. A customer on the negative list now stays
                // refused, with the same neutral words (never a tipping-off reason); so does a record that is no longer a
                // prospect (only a prospect is reopened here).
                if (negative || !"PROSPECT".equals(matched.getRecordType())) {
                    throw ApiException.conflict("INTAKE_COUNTERPARTY_CLOSED: the customer reference names a record the"
                            + " bank has closed; nothing was created — a bank user resolves it");
                }
                reopened = reopen(matched, channel, intakeRef, actor);
            }
            if (matched != null) {
                kind = MATCH_CHANNEL_REF;
            } else {
                Counterparty candidate = candidate(prospect);
                DedupResult dedup = initiation.dedupCandidate(candidate);
                List<DedupMatch> idMatches = new ArrayList<>();
                for (DedupMatch m : dedup.matches()) {
                    if ("DROPPED".equals(m.lifecycleStatus()) || "DISCARDED".equals(m.lifecycleStatus())) continue;
                    if ("IDENTIFIER".equals(m.matchType()) || "NAME_AND_IDENTIFIER".equals(m.matchType())) idMatches.add(m);
                    else possible.add(m.reference());
                }
                if (idMatches.size() > 1) {
                    throw ApiException.conflict("INTAKE_COUNTERPARTY_AMBIGUOUS: the customer's identifiers match "
                            + idMatches.size() + " counterparties; nothing was created — a bank user resolves it");
                }
                if (idMatches.size() == 1) {
                    matched = repository.findById(idMatches.get(0).id()).orElseThrow();
                    kind = MATCH_IDENTIFIER;
                    possible.clear();
                } else {
                    kind = MATCH_NEW;
                }
            }
            boolean created = matched == null;
            Counterparty cp = created
                    ? initiation.createProspectFromIntake(prospect, channel, customerRef, principal)
                    : matched;
            String summary = "match=" + kind + ";negative=" + negative + ";duplicates=" + String.join(",", possible)
                    + (reopened == null ? "" : ";reopened=true");
            guard.record(SourceSystem.APPLICATION_INTAKE, guardKey, cp.getReference(), summary);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("channel", channel);
            d.put("intakeRef", intakeRef);
            d.put("matchKind", kind);
            d.put("possibleDuplicates", possible);
            d.put("negativeCheckHit", negative);
            d.put("created", created);
            d.put("reopened", reopened != null);
            audit.system(actor, "INTAKE_COUNTERPARTY_RESOLVED", "Counterparty", cp.getReference(),
                    "Channel %s intake %s resolved to %s (%s)".formatted(channel, intakeRef, cp.getReference(), kind), d);
            return new Resolution(cp.getId(), cp.getReference(), cp.getLegalName(), cp.getJurisdiction(), cp.getSegment(),
                    kind, List.copyOf(possible), negative, created, false);
        });
    }

    /**
     * Reopens a dropped / discarded channel prospect for a new application under the same customer ref: back to DRAFT,
     * the drop reason, the adoption and the KYC verification cleared (each prior value kept on the trail), so the
     * customer checks run again and a named person adopts it again. Called inside {@link #resolve}'s locked transaction.
     */
    private Map<String, Object> reopen(Counterparty cp, String channel, String intakeRef, String actor) {
        Map<String, Object> prior = new LinkedHashMap<>();
        prior.put("priorLifecycleStatus", cp.getLifecycleStatus());
        prior.put("priorDroppedReason", cp.getDroppedReason());
        prior.put("priorAdoptedBy", cp.getIntakeAdoptedBy());
        prior.put("priorKycStatus", cp.getKycStatus());
        prior.put("priorVerifiedBy", cp.getVerifiedBy());
        prior.put("channel", channel);
        prior.put("intakeRef", intakeRef);
        prior.put("nextStep", "the customer checks run again; a named person adopts it again before anyone approves it");
        cp.setLifecycleStatus("DRAFT");
        cp.setDroppedReason(null);
        cp.setIntakeAdoptedBy(null);
        cp.setIntakeAdoptedAt(null);
        cp.setKycStatus("NOT_STARTED");
        cp.setVerifiedBy(null);
        cp.setVerifiedAt(null);
        cp.setLastActivityAt(Instant.now());
        repository.save(cp);
        audit.system(actor, "INTAKE_PROSPECT_REOPENED", "Counterparty", cp.getReference(),
                "Channel %s intake %s reopened %s prospect %s (customer checks and adoption start again)"
                        .formatted(channel, intakeRef, String.valueOf(prior.get("priorLifecycleStatus")).toLowerCase(Locale.ROOT),
                                cp.getReference()), prior);
        return prior;
    }

    /** 400 with no X-Actor; 403 unless the caller is a SERVICE principal on the writers list. */
    private void requireWriter(String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required");
        String a = actor.strip();
        if (PrincipalKind.byName(a) != PrincipalKind.SERVICE || !writers.contains(a.toLowerCase(Locale.ROOT))) {
            throw ApiException.forbiddenAutonomy("The channel intake's counterparty resolution is called only by "
                    + HumanText.sorted(writers) + "; '" + a + "' may not");
        }
    }

    // ================================================================ adopt

    public Counterparty adopt(Long counterpartyId, String reason, String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required");
        String person = actor.strip();
        PrincipalKind kind = roles.principalKind(person);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("Adopting a channel prospect is a named person's act; '" + person + "' is "
                    + (kind == null ? "a principal whose kind cannot be read" : "a " + kind + " principal"));
        }
        roles.require(person, ProtectedAction.ORIGINATE);
        if (blank(reason)) throw ApiException.badRequest("reason is required: say why you adopt this prospect as its maker");
        String why = reason.strip();
        if (why.length() > 1000) throw ApiException.badRequest("reason must be at most 1000 characters");
        return tx.execute(s -> {
            keyedLock.lock(ADOPT_LOCK, counterpartyId);               // first statement of the transaction
            Counterparty cp = repository.findById(counterpartyId)
                    .orElseThrow(() -> ApiException.notFound("No counterparty: " + counterpartyId));
            if (blank(cp.getSourceChannel())) {
                throw ApiException.conflict("NOT_A_CHANNEL_PROSPECT: " + cp.getReference()
                        + " did not come through a channel's intake; its maker is its creator");
            }
            if (!"PROSPECT".equals(cp.getRecordType())) {
                throw ApiException.conflict("NOT_A_PROSPECT: " + cp.getReference() + " is " + cp.getRecordType()
                        + "; only a prospect is adopted");
            }
            if (!blank(cp.getIntakeAdoptedBy())) {
                throw ApiException.conflict("ALREADY_ADOPTED: " + cp.getReference() + " was adopted by "
                        + cp.getIntakeAdoptedBy() + " at " + cp.getIntakeAdoptedAt());
            }
            cp.setIntakeAdoptedBy(person);
            cp.setIntakeAdoptedAt(Instant.now());
            cp.setLastActivityAt(Instant.now());
            Counterparty saved = repository.save(cp);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("reason", why);
            d.put("sourceChannel", saved.getSourceChannel());
            d.put("nextStep", "a different named person approves the obligor");
            audit.human(person, "INTAKE_PROSPECT_ADOPTED", "Counterparty", saved.getReference(),
                    "%s adopted channel prospect %s as its maker".formatted(person, saved.getReference()), d);
            return saved;
        });
    }

    /** A channel prospect's adoption state, for the register (read-only; refs, codes and the adopter's name). */
    public Map<String, Object> adoption(Long counterpartyId) {
        Counterparty cp = tx.execute(s -> repository.findById(counterpartyId).orElse(null));
        if (cp == null) throw ApiException.notFound("No counterparty: " + counterpartyId);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("counterpartyId", cp.getId());
        out.put("counterpartyRef", cp.getReference());
        out.put("sourceChannel", cp.getSourceChannel());
        out.put("recordType", cp.getRecordType());
        out.put("lifecycleStatus", cp.getLifecycleStatus());
        out.put("rmOfRecord", cp.getRmId());
        out.put("adoptedBy", cp.getIntakeAdoptedBy());
        out.put("adoptedAt", cp.getIntakeAdoptedAt() == null ? null : cp.getIntakeAdoptedAt().toString());
        boolean channelProspect = !blank(cp.getSourceChannel()) && "PROSPECT".equals(cp.getRecordType());
        out.put("adoptable", channelProspect && blank(cp.getIntakeAdoptedBy()));
        return out;
    }

    // ================================================================ helpers

    private Counterparty candidate(CreateProspectRequest p) {
        Counterparty c = new Counterparty();
        c.setLegalName(p.legalName());
        c.setRegistrationNo(p.registrationNo());
        c.setPan(CounterpartyService.normalizeIdentifier(p.pan()));
        c.setGstin(CounterpartyService.normalizeIdentifier(p.gstin()));
        c.setLei(CounterpartyService.normalizeIdentifier(p.lei()));
        c.setCin(CounterpartyService.normalizeIdentifier(p.cin()));
        return c;
    }

    static String summaryValue(String summary, String key) {
        if (summary == null) return null;
        for (String part : summary.split(";")) {
            int i = part.indexOf('=');
            if (i > 0 && part.substring(0, i).equals(key)) return part.substring(i + 1);
        }
        return null;
    }

    private static List<String> duplicatesOf(String summary) {
        String v = summaryValue(summary, "duplicates");
        if (v == null || v.isBlank()) return List.of();
        return Arrays.stream(v.split(",")).filter(x -> !x.isBlank()).toList();
    }

    private static String code(String v, String field) {
        if (blank(v) || !v.strip().matches("[A-Z0-9_]{2,40}")) {
            throw ApiException.badRequest(field + " must be a channel code (2-40 capital letters, digits or '_')");
        }
        return v.strip();
    }

    private static String text(String v, String field, int max) {
        if (blank(v)) throw ApiException.badRequest(field + " is required");
        String s = v.strip();
        if (s.length() > max) throw ApiException.badRequest(field + " must be at most " + max + " characters");
        return s;
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }
}
