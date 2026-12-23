package com.helix.counterparty.individual;

import com.helix.common.dms.DocumentStoreService;
import com.helix.common.individual.IndividualIdentityPolicySchema;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.client.ConfigMasterClient;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.UboNode;
import com.helix.counterparty.repo.UboNodeRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import com.helix.counterparty.repo.ScreeningHitRepository;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme P (week 4, P1a): the KYC sign-off gate on people, ONE rule used by the sign-off ({@code
 * CounterpartyService.verifyKyc} through {@link #requireReady}) and by the readiness read ({@link #readiness}).
 *
 * <ul>
 *   <li><b>Governed, shipped OFF.</b> The rule lives in {@code INDIVIDUAL_IDENTITY_POLICY.kycSignOffGate} (maker-checker,
 *       the shared schema at submit, approval and on every read). The shipped record carries no gate.</li>
 *   <li><b>Read posture.</b> A counterparty with neither an active person role nor a PERSON UBO node never reads the
 *       policy (its sign-off is byte-identical, an outage included). Otherwise the policy is read strictly: an outage
 *       is 502 {@code KYC_PEOPLE_GATE_UNAVAILABLE} (fail closed), an invalid record the existing 409, no active record
 *       {@code NOT_CONFIGURED} (passes).</li>
 *   <li><b>The rule.</b> In force for the counterparty's jurisdiction (and, under {@code NEW_COUNTERPARTIES}, for a
 *       counterparty created on or after {@code effectiveFrom}), every person with an ACTIVE role in {@code roles} must
 *       read VERIFIED through the existing derived {@link IndividualService#idvState}; with {@code requireUboCoverage}
 *       every PERSON UBO node must be named by an active UBO role. No such person and no such node passes
 *       ({@code NO_PEOPLE}).</li>
 *   <li><b>Never writes.</b> It reads roles, checks, the UBO graph and the policy; it names references, roles and states,
 *       never a name, an ID or a date of birth.</li>
 * </ul>
 */
@Component
public class IndividualKycGate {

    public static final String OFF = "OFF";
    public static final String NOT_CONFIGURED = "NOT_CONFIGURED";
    public static final String NOT_APPLICABLE = "NOT_APPLICABLE";
    public static final String IN_FORCE = "IN_FORCE";

    private final IndividualRepository people;
    private final IndividualRoleRepository roles;
    private final IndividualIdvCheckRepository checks;
    private final UboNodeRepository uboNodes;
    private final ConfigMasterClient config;
    private final DocumentStoreService dms;
    private final IndividualService register;
    private final IndividualScreeningRepository screenings;
    private final ScreeningHitRepository hits;
    private final TransactionTemplate tx;

    public IndividualKycGate(IndividualRepository people, IndividualRoleRepository roles,
                             IndividualIdvCheckRepository checks, UboNodeRepository uboNodes, ConfigMasterClient config,
                             DocumentStoreService dms, IndividualService register,
                             IndividualScreeningRepository screenings, ScreeningHitRepository hits,
                             PlatformTransactionManager txm) {
        this.people = people;
        this.roles = roles;
        this.checks = checks;
        this.uboNodes = uboNodes;
        this.config = config;
        this.dms = dms;
        this.register = register;
        this.screenings = screenings;
        this.hits = hits;
        this.tx = new TransactionTemplate(txm);
    }

    /** One person the gate counts: the roles in scope, the derived ID&amp;V state, whether it passes and why not. */
    public record PersonVerdict(String individualRef, List<String> roles, String idv, String screening, boolean passes,
                                String reason) {
    }

    /** One PERSON UBO node: linked when an active UBO role names it. */
    public record NodeVerdict(String nodeKey, boolean linked, String individualRef) {
    }

    /** The gate's verdict. {@code entry} is set only when {@code gate} is IN_FORCE. */
    public record Verdict(String gate, String basis, String jurisdiction, IndividualIdentityPolicySchema.GateEntry entry,
                          Integer policyVersion, List<PersonVerdict> persons, List<NodeVerdict> uboNodes,
                          boolean blocked, List<String> reasons) {
    }

    /**
     * The rule. Runs inside the caller's transaction when there is one (the sign-off), else in its own read. Throws 502
     * {@code KYC_PEOPLE_GATE_UNAVAILABLE} when the counterparty has people and the policy cannot be read, and the
     * existing 409 when the active policy fails its schema.
     */
    public Verdict evaluate(Counterparty cp) {
        return evaluate(cp, null);
    }

    /** The strict policy read, or the refusal it met (so a caller can read it before its own transaction). */
    record PolicyRead(ConfigMasterClient.MasterRecordDto rec, ApiException failure) {
    }

    PolicyRead readPolicy() {
        try {
            return new PolicyRead(config.activeStrict(IndividualIdentityPolicySchema.TYPE,
                    IndividualIdentityPolicySchema.RECORD_KEY), null);
        } catch (ApiException e) {
            return new PolicyRead(null, e);
        }
    }

    private boolean hasPeople(Long counterpartyId) {
        for (IndividualRole r : roles.findByCounterpartyIdOrderByIdAsc(counterpartyId)) if (r.isActive()) return true;
        for (UboNode n : uboNodes.findByCounterpartyId(counterpartyId)) {
            if ("PERSON".equalsIgnoreCase(n.getNodeType()) && n.isUbo()) return true;
        }
        return false;
    }

    /** As {@link #evaluate(Counterparty)}, with the policy already read by the caller (null: read it here). */
    Verdict evaluate(Counterparty cp, PolicyRead pre) {
        List<IndividualRole> active = new ArrayList<>();
        for (IndividualRole r : roles.findByCounterpartyIdOrderByIdAsc(cp.getId())) if (r.isActive()) active.add(r);
        List<UboNode> personNodes = new ArrayList<>();
        for (UboNode n : uboNodes.findByCounterpartyId(cp.getId())) {
            if ("PERSON".equalsIgnoreCase(n.getNodeType()) && n.isUbo()) personNodes.add(n);
        }
        if (active.isEmpty() && personNodes.isEmpty()) {
            // no person to count: the policy is not read at all, so the sign-off is exactly as before (outage included)
            return new Verdict(NOT_APPLICABLE, "NO_PEOPLE", cp.getJurisdiction(), null, null, List.of(), List.of(), false,
                    List.of("the counterparty has no linked person and no PERSON UBO node, so the people gate was not read"));
        }
        PolicyRead read = pre != null ? pre : readPolicy();
        if (read.failure() != null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "KYC_PEOPLE_GATE_UNAVAILABLE: the individuals policy could not be "
                    + "read, so whether " + cp.getReference() + "'s people must be verified before sign-off is not known; "
                    + "the sign-off is refused until it can be read (" + read.failure().getMessage() + ")");
        }
        ConfigMasterClient.MasterRecordDto rec = read.rec();
        if (rec == null || rec.payload() == null) {
            return new Verdict(NOT_CONFIGURED, "NO_ACTIVE_POLICY", cp.getJurisdiction(), null, null, List.of(), List.of(),
                    false, List.of("no INDIVIDUAL_IDENTITY_POLICY record is active, so no people gate is configured"));
        }
        List<String> problems = IndividualIdentityPolicySchema.problems(rec.recordKey(), rec.payload());
        if (!problems.isEmpty()) {
            throw ApiException.conflict("INDIVIDUAL_IDENTITY_POLICY_INVALID: the active INDIVIDUAL_IDENTITY_POLICY v"
                    + rec.version() + " fails its schema (" + HumanText.list(problems) + "); nothing was written");
        }
        IndividualIdentityPolicySchema.Policy policy = IndividualIdentityPolicySchema.parse(rec.version(), rec.payload());
        if (policy.kycSignOffGate().isEmpty()) {
            return new Verdict(OFF, "NO_GATE", cp.getJurisdiction(), null, policy.version(), List.of(), List.of(), false,
                    List.of("the individuals policy carries no KYC sign-off gate"));
        }
        IndividualIdentityPolicySchema.GateEntry entry = policy.gateFor(cp.getJurisdiction());
        if (entry == null) {
            return new Verdict(NOT_APPLICABLE, "JURISDICTION_NOT_GATED", cp.getJurisdiction(), null, policy.version(),
                    List.of(), List.of(), false, List.of("no gate entry names jurisdiction " + cp.getJurisdiction()));
        }
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        if (today.isBefore(entry.effectiveFrom())) {
            return new Verdict(NOT_APPLICABLE, "NOT_YET_EFFECTIVE", cp.getJurisdiction(), null, policy.version(),
                    List.of(), List.of(), false, List.of("the gate for " + cp.getJurisdiction() + " is effective from "
                    + entry.effectiveFrom()));
        }
        if ("NEW_COUNTERPARTIES".equals(entry.appliesTo()) && cp.getCreatedAt() != null
                && cp.getCreatedAt().atZone(ZoneOffset.UTC).toLocalDate().isBefore(entry.effectiveFrom())) {
            // a counterparty with no recorded creation time is gated: the conservative reading of "new"
            return new Verdict(NOT_APPLICABLE, "CREATED_BEFORE_EFFECTIVE_FROM", cp.getJurisdiction(), null,
                    policy.version(), List.of(), List.of(), false, List.of(cp.getReference() + " was created before the "
                    + "gate's effective date " + entry.effectiveFrom() + " and the gate applies to new counterparties"));
        }
        // ---- in force
        Map<Long, List<String>> rolesByPerson = new LinkedHashMap<>();
        for (IndividualRole r : active) {
            if (!entry.roles().contains(r.getRole())) continue;
            List<String> rs = rolesByPerson.computeIfAbsent(r.getIndividualId(), k -> new ArrayList<>());
            if (!rs.contains(r.getRole())) rs.add(r.getRole());
        }
        List<PersonVerdict> persons = new ArrayList<>();
        List<String> reasons = new ArrayList<>();
        for (Map.Entry<Long, List<String>> e : rolesByPerson.entrySet()) {
            Individual p = people.findById(e.getKey()).orElse(null);
            if (p == null) continue;
            Map<String, Object> idv = IndividualService.idvState(p, checks.findByIndividualIdOrderByIdDesc(p.getId()),
                    dms::notServedBecause);
            String state = String.valueOf(idv.get("state"));
            List<String> why = new ArrayList<>();
            if (!"VERIFIED".equals(state)) why.add(stateWords(state));
            String screening = null;
            if (entry.requireScreening()) {
                // the schema refuses requireScreening without a screening block, so policy.screening() is set here
                List<IndividualScreening> rows = screenings.findByIndividualIdAndCounterpartyIdOrderByIdDesc(p.getId(), cp.getId());
                IndividualScreening latest = rows.isEmpty() ? null : rows.get(0);
                Map<String, Object> st = IndividualScreeningService.state(p, latest,
                        latest == null ? List.of() : hits.findByExternalRecordIdOrderByIdAsc(latest.getHubRecordId()),
                        policy.screening().validForDays(), Instant.now());
                screening = String.valueOf(st.get("state"));
                if (!Boolean.TRUE.equals(st.get("passes"))) why.add(screeningWords(screening));
            }
            boolean passes = why.isEmpty();
            String reason = passes ? null : p.getReference() + " (" + String.join(", ", e.getValue()) + ") "
                    + String.join(" and ", why);
            if (reason != null) reasons.add(reason);
            persons.add(new PersonVerdict(p.getReference(), List.copyOf(e.getValue()), state, screening, passes, reason));
        }
        List<NodeVerdict> nodes = new ArrayList<>();
        if (entry.requireUboCoverage()) {
            for (UboNode n : personNodes) {
                String linkedRef = null;
                for (IndividualRole r : active) {
                    if ("UBO".equals(r.getRole()) && n.getNodeKey().equals(r.getUboNodeKey())) {
                        linkedRef = r.getIndividualRef();
                        break;
                    }
                }
                if (linkedRef == null) reasons.add("UBO node " + n.getNodeKey() + " has no linked person");
                nodes.add(new NodeVerdict(n.getNodeKey(), linkedRef != null, linkedRef));
            }
        }
        boolean blocked = !reasons.isEmpty();
        String basis = persons.isEmpty() && nodes.isEmpty() ? "NO_PEOPLE" : "PEOPLE_EVALUATED";
        return new Verdict(IN_FORCE, basis, cp.getJurisdiction(), entry, policy.version(), persons, nodes, blocked,
                blocked ? reasons : List.of());
    }

    private static String stateWords(String state) {
        return switch (state) {
            case "PENDING" -> "is PENDING REVIEW";
            case "NONE" -> "has no ID&V check";
            case "REJECTED" -> "is REJECTED";
            case "NO_MATCH" -> "is NO MATCH at the registry";
            case "EXPIRED" -> "has an EXPIRED verification";
            case "STALE" -> "has a STALE check (the identity or its document moved)";
            default -> "is " + state;
        };
    }

    private static String screeningWords(String state) {
        return switch (state) {
            case "NONE" -> "has not been screened on this counterparty";
            case "MATCH_OPEN" -> "has an OPEN screening match";
            case "MATCH_EXIT" -> "has a screening match disposed EXIT";
            case "STALE" -> "has a STALE screening (the identity moved since)";
            case "EXPIRED" -> "has an EXPIRED screening";
            default -> "has screening state " + state;
        };
    }

    /**
     * Called by the sign-off between its completeness check and the status write. Null unless the gate is IN_FORCE and
     * passed (then the audit detail to add); 409 {@code KYC_PEOPLE_NOT_VERIFIED} when it blocks (rolled back with the
     * sign-off, so not audited — like the open-hit refusal).
     */
    public Map<String, Object> requireReady(Counterparty cp, String actor) {
        Verdict v = evaluate(cp);
        if (!IN_FORCE.equals(v.gate())) return null;
        if (v.blocked()) {
            throw ApiException.conflict("KYC_PEOPLE_NOT_VERIFIED: " + cp.getReference() + " cannot be signed off until its "
                    + "people are verified: " + HumanText.list(v.reasons()));
        }
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("jurisdiction", v.jurisdiction());
        d.put("appliesTo", v.entry().appliesTo());
        d.put("persons", v.persons().stream().map(PersonVerdict::individualRef).toList());
        d.put("uboNodes", v.uboNodes().stream().map(NodeVerdict::nodeKey).toList());
        d.put("policyVersion", v.policyVersion());
        return d;
    }

    /** {@code GET /api/individuals/kyc-readiness}: the gate's own verdict, for a person who maintains or verifies people. */
    public Map<String, Object> readiness(Long counterpartyId, String actor) {
        String who = register.requirePerson(actor, "reading a counterparty's KYC people readiness");
        register.requireIdentityDocumentReader(who, "reading a counterparty's KYC people readiness");
        // the policy is read BEFORE the read transaction (review D2): a slow config-service must not hold the
        // connection. Only when the counterparty has people, as the sign-off reads it; a person linked in between is
        // read inside (pre == null), the rare case
        Long cpId = register.counterparty(counterpartyId).getId();
        PolicyRead pre = Boolean.TRUE.equals(tx.execute(s -> hasPeople(cpId))) ? readPolicy() : null;
        return tx.execute(s -> {
            Counterparty cp = register.counterparty(counterpartyId);
            Verdict v = evaluate(cp, pre);
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("counterpartyId", cp.getId());
            out.put("counterpartyRef", cp.getReference());
            out.put("jurisdiction", v.jurisdiction());
            out.put("gate", v.gate());
            out.put("basis", v.basis());
            out.put("policyVersion", v.policyVersion());
            if (v.entry() != null) {
                Map<String, Object> e = new LinkedHashMap<>();
                e.put("appliesTo", v.entry().appliesTo());
                e.put("effectiveFrom", v.entry().effectiveFrom().toString());
                e.put("roles", v.entry().roles());
                e.put("requireUboCoverage", v.entry().requireUboCoverage());
                e.put("requireScreening", v.entry().requireScreening());
                out.put("entry", e);
            }
            List<Map<String, Object>> ps = new ArrayList<>();
            for (PersonVerdict p : v.persons()) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("individualRef", p.individualRef());
                m.put("roles", p.roles());
                m.put("idv", p.idv());
                if (p.screening() != null) m.put("screening", p.screening());
                m.put("passes", p.passes());
                m.put("reason", p.reason());
                ps.add(m);
            }
            out.put("persons", ps);
            List<Map<String, Object>> ns = new ArrayList<>();
            for (NodeVerdict n : v.uboNodes()) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("nodeKey", n.nodeKey());
                m.put("linked", n.linked());
                m.put("individualRef", n.individualRef());
                ns.add(m);
            }
            out.put("uboNodes", ns);
            out.put("blocked", v.blocked());
            out.put("reasons", v.reasons());
            out.put("blockedReason", v.blocked() ? "KYC_PEOPLE_NOT_VERIFIED: " + HumanText.list(v.reasons()) : null);
            out.put("deterministic", true);
            return out;
        });
    }
}
