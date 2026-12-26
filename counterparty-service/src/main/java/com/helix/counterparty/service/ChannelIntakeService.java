package com.helix.counterparty.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.ingest.Canonical.ApplicationIntake.Customer;
import com.helix.common.ingest.ChannelIntakePolicy;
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
 * A match in steps 1-2 is linked only when it is held in a jurisdiction the channel's policy admits (origination sends
 * them); an identifier match outside them counts as no match: it neither links, nor makes the intake ambiguous, nor stops
 * the one in-scope match being linked (review fix a-r2-1). Such a match is not linked and not refused, and it is named for
 * bank users only ({@code notLinked}); what the channel is answered is what it would be had the bank never held it. A
 * prior resolution of the same intake ref whose record can no longer be linked (closed, out of scope or not held) is
 * resolved afresh under the same locks and its guard re-pointed ({@link IngestionGuard#rebind}), never answered "deliver
 * it again" for ever (review fix a-r2-2). Owner decision 2026-12-22: a DROPPED /
 * DISCARDED prospect named by the (channel, customer ref) is REOPENED as a fresh draft (KYC back to NOT_STARTED; the
 * verifier, drop reason and adoption cleared, each prior value on {@code INTAKE_PROSPECT_REOPENED}) and the new
 * application attaches to it; a customer the negative list hits now, or a closed record that is no longer a prospect,
 * stays refused with the neutral 409 {@code INTAKE_COUNTERPARTY_CLOSED}, nothing written, the real reason only on the
 * bank's trail ({@code INTAKE_COUNTERPARTY_REFUSED}). A closed identifier match is skipped. The guard keeps a digest of the
 * customer record: a redelivery of the same intake ref with a different customer is 409 {@code INTAKE_PAYLOAD_DIFFERS},
 * nothing applied. The negative check runs and is recorded for bank users only. The door never approves an obligor and
 * never writes an existing counterparty.</p>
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

    /**
     * What origination sends: the channel, the intake's reference, the channel's principal, the customer and the
     * jurisdictions the channel's policy admits (review fix a-channelsecurity-3: the resolution is bound to them).
     */
    public record ResolveRequest(String channel, String intakeRef, String channelPrincipal, Customer customer,
                                 List<String> jurisdictions) {
    }

    /**
     * The resolution. Refs and codes only beyond the name / jurisdiction / segment the application row itself carries
     * (it is the bank's application); {@code jurisdiction} is the policy's own spelling. {@code possibleDuplicates} are
     * counterparty refs a NAME alone matched, plus every match the door would not link; {@code notLinked} names each of
     * those with its reason ({@code MATCH_OUT_OF_SCOPE}, or for the record an earlier resolution of the same intake ref
     * named, {@code RECORD_CLOSED} / {@code RECORD_NOT_HELD}), for bank users only. {@code relationshipClosed} is true
     * when the record the intake attaches to is a relationship the bank CLOSED (lifecycle {@code CLOSED},
     * {@link CounterpartyService#close}): it is linked exactly as before (owner decision 15 rules only on dropped /
     * discarded prospects; what a channel delivery for a closed relationship should do is an open owner question), and
     * the flag exists for bank users only — origination puts it on the intake register, never on the channel's answer
     * (review fix a-r3-5).
     */
    public record Resolution(Long counterpartyId, String counterpartyRef, String counterpartyName, String jurisdiction,
                             String segment, String matchKind, List<String> possibleDuplicates,
                             boolean negativeCheckHit, boolean created, boolean replayed, List<String> notLinked,
                             boolean relationshipClosed) {
    }

    /** The lifecycle state {@link CounterpartyService#close} gives a relationship the bank exited. */
    public static final String RELATIONSHIP_CLOSED = "CLOSED";

    /**
     * Why a prior resolution is not replayed: the record it named was closed (DROPPED / DISCARDED) since. The intake ref
     * is resolved afresh instead (review fix a-r2-2), which reopens a closed prospect named by the customer ref (owner
     * decision 2026-12-22); the earlier record is named with this reason when the fresh resolution does not attach to it.
     */
    public static final String NOT_LINKED_CLOSED = "RECORD_CLOSED";
    /** Why a prior resolution is not replayed: counterparty-service no longer holds the record it named. */
    public static final String NOT_LINKED_NOT_HELD = "RECORD_NOT_HELD";
    /** Why a matched counterparty is not linked: it is held in a jurisdiction the channel's policy does not admit. */
    public static final String NOT_LINKED_OUT_OF_SCOPE = "MATCH_OUT_OF_SCOPE";
    /** U3a: why an identifier match is not linked: the applicant typed it on the bank's own (anonymous) page. */
    public static final String NOT_LINKED_SELF_ASSERTED = "SELF_ASSERTED_IDENTIFIER";
    /** U3a: why an identifier match is not linked: it is a portal prospect no bank person has adopted yet. */
    public static final String NOT_LINKED_UNADOPTED = "SELF_ASSERTED_UNADOPTED";
    /** Why a dropped / discarded record named by the customer ref is not reopened: the negative list hits it now. */
    public static final String REFUSED_NEGATIVE_LIST = "NEGATIVE_LIST_HIT";
    /** Why a dropped / discarded record named by the customer ref is not reopened: it is no longer a prospect. */
    public static final String REFUSED_NOT_A_PROSPECT = "NOT_A_PROSPECT";

    /** A customer ref naming a closed record that is not reopened (owner decision 2026-12-22); rolls the resolve back. */
    private static final class ClosedRefusal extends RuntimeException {
        final String counterpartyRef;
        final String reason;

        ClosedRefusal(String counterpartyRef, String reason) {
            super(reason, null, false, false);
            this.counterpartyRef = counterpartyRef;
            this.reason = reason;
        }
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
        // Review fix (a-channelsecurity-3 / a-correctness-7): the resolution is bound to the jurisdictions the channel's
        // policy admits, and what it writes carries the policy's own spelling.
        List<String> scope = jurisdictionsOf(req.jurisdictions());
        String jurisdiction = canonical(c.jurisdiction(), scope);
        if (jurisdiction == null) {
            throw ApiException.conflict("OUT_OF_SCOPE: the customer's jurisdiction is not one the channel's policy"
                    + " admits; nothing was resolved");
        }
        // Review fix (a-correctness-1): the customer record this intake resolved is kept on its guard, so a redelivery of
        // the same intake ref with a DIFFERENT customer is refused instead of replaying the first resolution.
        String customerSha = customerSha256(c, jurisdiction);
        // Review fix (a-correctness-3): the negative list is read STRICTLY, before the transaction — an outage is 502 and
        // nothing is resolved or recorded, so the recorded result is always a check that ran, never an unread list.
        boolean negative = initiation.negativeCheckStrict(c.legalName(), c.country()).hit();
        String customerRef = blank(c.customerExternalRef()) ? null : text(c.customerExternalRef(), "customerExternalRef", 120);
        // U3a: the bank's own application page is anonymous; it never names a customer reference (origination never
        // sends one), so nothing it sends can resolve by one.
        if (customerRef != null && ChannelIntakePolicy.isFirstParty(channel)) {
            throw ApiException.badRequest("the bank's application page never names a customer reference");
        }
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
                c.pan(), c.gstin(), c.lei(), c.cin(), jurisdiction, c.segment().strip(), c.sector(), null, null,
                null, null, c.country(), null, false, false, false, false);
        try {
            return resolveLocked(channel, intakeRef, principal, scope, customerSha, negative, customerRef, lockKeys,
                    guardKey, prospect, actor);
        } catch (ClosedRefusal r) {
            // Nothing was resolved or written (the transaction rolled back). The bank's own trail keeps the real reason;
            // the answer names no list, no reason and no counterparty.
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("channel", channel);
            d.put("intakeRef", intakeRef);
            d.put("reason", r.reason);
            d.put("appliedNothing", true);
            tx.executeWithoutResult(st -> audit.system(actor, "INTAKE_COUNTERPARTY_REFUSED", "Counterparty", r.counterpartyRef,
                    "Channel %s intake %s names %s by its customer ref; it was not reopened (%s)"
                            .formatted(channel, intakeRef, r.counterpartyRef, r.reason), d));
            throw ApiException.conflict("INTAKE_COUNTERPARTY_CLOSED: the customer reference names a record the bank"
                    + " has closed; nothing was created — a bank user resolves it");
        }
    }

    private Resolution resolveLocked(String channel, String intakeRef, String principal, List<String> scope,
                                     String customerSha, boolean negative, String customerRef,
                                     java.util.TreeSet<String> lockKeys, String guardKey, CreateProspectRequest prospect,
                                     String actor) {
        return tx.execute(s -> {
            keyedLock.lockAll(CP_LOCK, lockKeys);                 // first statement of the transaction
            IngestionRecord prior = guard.priorIngestion(SourceSystem.APPLICATION_INTAKE, guardKey).orElse(null);
            String priorRef = null;
            String priorWhy = null;
            if (prior != null) {
                if (!customerSha.equals(summaryValue(prior.getSummary(), "customer"))) {
                    // A guard with no customer digest (recorded before this fix) cannot be shown to be the same customer.
                    throw ApiException.conflict("INTAKE_PAYLOAD_DIFFERS: intake " + intakeRef + " was resolved before for"
                            + " a different customer record; nothing was applied");
                }
                Counterparty cp = repository.findByReference(prior.getCanonicalRef()).orElse(null);
                String why = cp == null ? NOT_LINKED_NOT_HELD : notLinkable(cp, scope);
                if (why == null) {
                    return new Resolution(cp.getId(), cp.getReference(), cp.getLegalName(),
                            canonical(cp.getJurisdiction(), scope), cp.getSegment(), summaryValue(prior.getSummary(), "match"),
                            listOf(prior.getSummary(), "duplicates"),
                            "true".equals(summaryValue(prior.getSummary(), "negative")), false, true,
                            listOf(prior.getSummary(), "unlinked").stream().map(x -> x.replace(':', ' ')).toList(),
                            RELATIONSHIP_CLOSED.equals(cp.getLifecycleStatus()));
                }
                // Review fix a-r2-2: the record this intake ref resolved to can no longer be linked (closed, out of scope
                // or not held), and the application was never written (origination calls the door only then). Refusing
                // would tell the channel to deliver again for ever; instead the ref is resolved afresh below, under the
                // same locks, exactly as a first delivery now would be (owner decision 2026-12-22: a closed prospect named
                // by the customer ref is reopened, or the neutral refusal), and its guard record is re-pointed.
                priorRef = prior.getCanonicalRef();
                priorWhy = why;
            }
            Counterparty matched = null;
            String kind;
            List<String> possible = new ArrayList<>();
            // Review fix (a-channelsecurity-3): a match held outside the channel's jurisdictions is never linked and never
            // refused: the intake goes on as a new prospect, exactly as for an unknown customer, so the channel learns
            // nothing about the bank's records there. The match is named here for bank users only (possible duplicates,
            // the register's warnings). A closed record named by the customer ref follows the owner decision below.
            Map<String, String> notLinked = new LinkedHashMap<>();
            String newProspectRef = customerRef;
            Map<String, Object> reopened = null;
            if (customerRef != null) {
                Counterparty byRef = repository.findBySourceChannelAndSourceExternalRef(channel, customerRef).orElse(null);
                if (byRef != null && canonical(byRef.getJurisdiction(), scope) == null) {
                    // Review fix a-channelsecurity-3, unchanged by the owner decision: a record held outside the policy's
                    // jurisdictions is never linked, and so never reopened either.
                    notLinked.put(byRef.getReference(), NOT_LINKED_OUT_OF_SCOPE);
                    newProspectRef = null;   // the unlinked record keeps the (channel, customer ref) pair (unique index)
                } else if (byRef != null && closed(byRef)) {
                    // Owner decision 2026-12-22 (replaces review fix a-governance-4): the channel's customer ref naming a
                    // dropped / discarded PROSPECT reopens it as a fresh draft — the customer checks start again (KYC back
                    // to NOT_STARTED, verifier cleared) and a named person must adopt it again before anyone approves it;
                    // the new application attaches to the same counterparty. Two cases stay refused with the neutral 409
                    // INTAKE_COUNTERPARTY_CLOSED: a customer the negative list hits NOW (read strictly above, at this
                    // delivery; a drop's free-text reason is never parsed), and a record that is no longer a prospect.
                    // The real reason goes on the bank's own trail only (INTAKE_COUNTERPARTY_REFUSED, below).
                    if (negative) throw new ClosedRefusal(byRef.getReference(), REFUSED_NEGATIVE_LIST);
                    if (!"PROSPECT".equals(byRef.getRecordType())) {
                        throw new ClosedRefusal(byRef.getReference(), REFUSED_NOT_A_PROSPECT);
                    }
                    reopened = reopen(byRef, channel, intakeRef, actor);
                    matched = byRef;
                } else {
                    matched = byRef;
                }
            }
            if (matched != null) {
                kind = MATCH_CHANNEL_REF;
            } else {
                Counterparty candidate = candidate(prospect);
                DedupResult dedup = initiation.dedupCandidate(candidate);
                List<Counterparty> inScope = new ArrayList<>();
                List<Counterparty> outOfScope = new ArrayList<>();
                for (DedupMatch m : dedup.matches()) {
                    if ("DROPPED".equals(m.lifecycleStatus()) || "DISCARDED".equals(m.lifecycleStatus())) continue;
                    if ("IDENTIFIER".equals(m.matchType()) || "NAME_AND_IDENTIFIER".equals(m.matchType())) {
                        Counterparty idMatch = repository.findById(m.id()).orElseThrow();
                        // U3a: an identifier the applicant typed on the bank's own page is self-asserted and never
                        // links (always a new prospect, never AMBIGUOUS); and an UNADOPTED portal prospect never takes
                        // another channel's link. Both only here, never in notLinkable: a replay of the same intake
                        // still resolves to its own prospect. Named for bank users only.
                        if (ChannelIntakePolicy.isFirstParty(channel)) {
                            notLinked.put(idMatch.getReference(), NOT_LINKED_SELF_ASSERTED);
                            continue;
                        }
                        if (ChannelIntakePolicy.isFirstParty(idMatch.getSourceChannel())
                                && blank(idMatch.getIntakeAdoptedBy())) {
                            notLinked.put(idMatch.getReference(), NOT_LINKED_UNADOPTED);
                            continue;
                        }
                        (notLinkable(idMatch, scope) == null ? inScope : outOfScope).add(idMatch);
                    } else {
                        possible.add(m.reference());
                    }
                }
                // An identifier match outside the policy's jurisdictions counts as no match for the channel: it neither
                // links, nor makes the intake ambiguous, nor stops the one in-scope match being linked (review fix
                // a-r2-1). Any of those would tell the channel the bank holds the customer there: when it stopped the
                // link, the door's own prospect of a first delivery was duplicated on the second and the third was
                // AMBIGUOUS — answers an unknown customer never gets. It is named for bank users only.
                if (inScope.size() > 1) {
                    throw ApiException.conflict("INTAKE_COUNTERPARTY_AMBIGUOUS: the customer's identifiers match "
                            + inScope.size() + " counterparties; nothing was created — a bank user resolves it");
                }
                for (Counterparty o : outOfScope) notLinked.put(o.getReference(), NOT_LINKED_OUT_OF_SCOPE);
                if (inScope.size() == 1) {
                    matched = inScope.get(0);
                    kind = MATCH_IDENTIFIER;
                    possible.clear();
                } else {
                    kind = MATCH_NEW;
                }
            }
            if (priorRef != null && (matched == null || !priorRef.equals(matched.getReference()))) {
                notLinked.putIfAbsent(priorRef, priorWhy);   // the record the earlier resolution named, for bank users
            }
            for (String ref : notLinked.keySet()) if (!possible.contains(ref)) possible.add(ref);
            List<String> unlinked = notLinked.entrySet().stream().map(e -> e.getKey() + " " + e.getValue()).toList();
            boolean created = matched == null;
            Counterparty cp = created
                    ? initiation.createProspectFromIntake(prospect, channel, newProspectRef, principal)
                    : matched;
            String summary = "match=" + kind + ";negative=" + negative + ";customer=" + customerSha
                    + ";duplicates=" + String.join(",", possible)
                    + ";unlinked=" + notLinked.entrySet().stream().map(e -> e.getKey() + ":" + e.getValue())
                            .collect(Collectors.joining(","))
                    + (reopened == null ? "" : ";reopened=true");
            if (prior == null) {
                guard.record(SourceSystem.APPLICATION_INTAKE, guardKey, cp.getReference(), summary);
            } else {
                // One delivery, one guard record, re-pointed at where the intake now resolves (under the guard key's lock:
                // a concurrent delivery of this ref waits, then replays this resolution).
                guard.rebind(SourceSystem.APPLICATION_INTAKE, guardKey, cp.getReference(), summary);
            }
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("channel", channel);
            d.put("intakeRef", intakeRef);
            if (priorRef != null) {
                d.put("reResolvedFrom", priorRef);
                d.put("priorNotLinkable", priorWhy);
            }
            d.put("matchKind", kind);
            d.put("possibleDuplicates", possible);
            d.put("notLinked", unlinked);
            d.put("negativeCheckHit", negative);
            d.put("created", created);
            d.put("reopened", reopened != null);
            // Review fix a-r3-5 (pre-existing): a CLOSED relationship is linked as before, and said so on the bank's own
            // trail (the key is present only then, so every other resolution's event is unchanged).
            boolean relationshipClosed = !created && RELATIONSHIP_CLOSED.equals(cp.getLifecycleStatus());
            if (relationshipClosed) d.put("relationshipClosed", true);
            audit.system(actor, "INTAKE_COUNTERPARTY_RESOLVED", "Counterparty", cp.getReference(),
                    "Channel %s intake %s resolved to %s (%s%s)".formatted(channel, intakeRef, cp.getReference(), kind,
                            relationshipClosed ? "; the relationship is CLOSED" : ""), d);
            return new Resolution(cp.getId(), cp.getReference(), cp.getLegalName(), canonical(cp.getJurisdiction(), scope),
                    cp.getSegment(), kind, List.copyOf(possible), negative, created, false, unlinked, relationshipClosed);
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

    private static boolean closed(Counterparty cp) {
        return "DROPPED".equals(cp.getLifecycleStatus()) || "DISCARDED".equals(cp.getLifecycleStatus());
    }

    /** Why this matched counterparty is not linked to a channel's intake, or null when it may be. */
    private static String notLinkable(Counterparty cp, List<String> scope) {
        if ("DROPPED".equals(cp.getLifecycleStatus()) || "DISCARDED".equals(cp.getLifecycleStatus())) {
            return NOT_LINKED_CLOSED;
        }
        return canonical(cp.getJurisdiction(), scope) == null ? NOT_LINKED_OUT_OF_SCOPE : null;
    }

    /** The policy's own spelling of a jurisdiction (case-insensitive), or null when the policy does not admit it. */
    private static String canonical(String jurisdiction, List<String> scope) {
        if (blank(jurisdiction)) return null;
        String j = jurisdiction.strip();
        return scope.stream().filter(x -> x.equalsIgnoreCase(j)).findFirst().orElse(null);
    }

    /** The channel policy's jurisdictions origination sends: required, each one text. */
    private static List<String> jurisdictionsOf(List<String> js) {
        if (js == null || js.isEmpty()) {
            throw ApiException.badRequest("jurisdictions is required: the jurisdictions the channel's policy admits");
        }
        List<String> out = new ArrayList<>();
        for (String j : js) {
            if (blank(j)) throw ApiException.badRequest("jurisdictions may not hold a blank value");
            out.add(j.strip());
        }
        return out;
    }

    /** A stable digest of the customer record as resolved (the policy's jurisdiction spelling; blank reads as absent). */
    static String customerSha256(Customer c, String jurisdiction) {
        String[] fields = {c.legalName(), c.legalForm(), c.registrationNo(), c.pan(), c.gstin(), c.lei(), c.cin(),
                jurisdiction, c.segment(), c.sector(), c.country(), c.customerExternalRef()};
        StringBuilder b = new StringBuilder("helix.intake.customer/1");
        for (String f : fields) b.append('\u0000').append(blank(f) ? "\u0001" : f.strip());
        try {
            return java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256")
                    .digest(b.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8)));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    static String summaryValue(String summary, String key) {
        if (summary == null) return null;
        for (String part : summary.split(";")) {
            int i = part.indexOf('=');
            if (i > 0 && part.substring(0, i).equals(key)) return part.substring(i + 1);
        }
        return null;
    }

    private static List<String> listOf(String summary, String key) {
        String v = summaryValue(summary, key);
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
