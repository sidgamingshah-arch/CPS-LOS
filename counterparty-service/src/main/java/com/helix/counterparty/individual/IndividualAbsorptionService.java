package com.helix.counterparty.individual;

import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.util.BlindIndex;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.client.DealClient;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.UboNode;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.UboNodeRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Theme P (week 4, P1b): people already named elsewhere, absorbed into the register only by a named person.
 *
 * <ul>
 *   <li><b>Candidates</b> are read from their sources, never copied: the profile's {@code keyPersons}
 *       ({@code PROFILE_KEY_PERSON}) and PROMOTER {@code shareholding} entries ({@code PROFILE_SHAREHOLDER}, which may
 *       be an entity), the UBO graph's PERSON nodes no active UBO role names ({@code UBO_NODE}), and origination's deal
 *       GUARANTOR participants whose external reference is not a counterparty ({@code DEAL_GUARANTOR}). Each is keyed by
 *       a keyed fingerprint of its natural key, so an edited source entry is a new candidate. The listing is fail-soft
 *       per source: origination unreadable makes DEAL_GUARANTOR NOT_STATED with the reason, never an empty list.</li>
 *   <li><b>No person is created here and no source is edited.</b> The person exists first through the ordinary register
 *       door (FIELD_POLICY applies) and there is no name matching: absorbing LINKS that person with the week-3 link
 *       rules. Dismiss and reopen carry an encrypted reason; the trail says only that one was given.</li>
 *   <li><b>One decision per candidate</b>: {@code KeyedLock("individual-absorption", "<cpId>|<kind>|<key>")} (with the
 *       role lock) as the first statement of the transaction, the sources re-read under it.</li>
 * </ul>
 */
@Service
public class IndividualAbsorptionService {

    public static final String ABSORPTION = KeyedLock.register("individual-absorption");

    public static final String PROFILE_KEY_PERSON = "PROFILE_KEY_PERSON";
    public static final String PROFILE_SHAREHOLDER = "PROFILE_SHAREHOLDER";
    public static final String UBO_NODE = "UBO_NODE";
    public static final String DEAL_GUARANTOR = "DEAL_GUARANTOR";
    public static final List<String> KINDS = List.of(PROFILE_KEY_PERSON, PROFILE_SHAREHOLDER, UBO_NODE, DEAL_GUARANTOR);

    /** Keyed (HMAC under a key derived from HELIX_FIELD_KEY): the candidate's source key, never a plain hash of a name. */
    static final BlindIndex SOURCE = BlindIndex.forPurpose("individual.absorption-source");

    private final IndividualService register;
    private final IndividualAbsorptionRepository absorptions;
    private final IndividualRepository people;
    private final IndividualRoleRepository roles;
    private final CounterpartyRepository counterparties;
    private final UboNodeRepository uboNodes;
    private final DealClient deals;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;

    public IndividualAbsorptionService(IndividualService register, IndividualAbsorptionRepository absorptions,
                                       IndividualRepository people, IndividualRoleRepository roles,
                                       CounterpartyRepository counterparties, UboNodeRepository uboNodes,
                                       DealClient deals, ActorDirectory directory, AuditService audit,
                                       KeyedLock keyedLock, PlatformTransactionManager txm) {
        this.register = register;
        this.absorptions = absorptions;
        this.people = people;
        this.roles = roles;
        this.counterparties = counterparties;
        this.uboNodes = uboNodes;
        this.deals = deals;
        this.directory = directory;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txm);
    }

    public record AbsorbRequest(Long counterpartyId, String sourceKind, String sourceKey, String individualRef,
                                String role, String designation, String uboNodeKey, String applicationRef) {
    }

    public record DecisionRequest(Long counterpartyId, String sourceKind, String sourceKey, String reason) {
    }

    /** One candidate as its source states it now. */
    record Source(String kind, String key, String name, String detail, String suggestedRole, List<String> allowedRoles,
                  String suggestedDesignation, String uboNodeKey, String applicationRef, boolean mayBeEntity) {
    }

    /** One source kind's candidates, or NOT_STATED with the reason. */
    record SourceRead(String kind, boolean stated, String reason, List<Source> candidates) {
    }

    static List<String> allowedRoles(String kind) {
        return switch (kind) {
            case PROFILE_KEY_PERSON -> List.of("KEY_PERSON");
            case PROFILE_SHAREHOLDER -> List.of("UBO", "KEY_PERSON");
            case UBO_NODE -> List.of("UBO");
            case DEAL_GUARANTOR -> List.of("GUARANTOR");
            default -> List.of();
        };
    }

    private static String norm(Object o) {
        return o == null ? "" : String.valueOf(o).strip().replaceAll("\\s+", " ").toLowerCase(Locale.ROOT);
    }

    static String sourceKey(Long counterpartyId, String kind, String natural) {
        return SOURCE.index(kind + "|" + counterpartyId + "|" + natural);
    }

    private static String text(Object o) {
        return o == null || String.valueOf(o).isBlank() ? null : String.valueOf(o).strip();
    }

    // ============================================================================================ sources

    /** The local sources (profile, UBO graph), read inside the caller's transaction. */
    List<SourceRead> localSources(Counterparty cp) {
        List<SourceRead> out = new ArrayList<>();
        List<Source> keyPersons = new ArrayList<>();
        if (cp.getKeyPersons() != null) {
            for (Map<String, Object> kp : cp.getKeyPersons()) {
                String name = text(kp.get("name"));
                if (name == null) continue;
                String designation = text(kp.get("designation")) != null ? text(kp.get("designation")) : text(kp.get("personType"));
                String natural = norm(name) + "|" + norm(designation);
                keyPersons.add(new Source(PROFILE_KEY_PERSON, sourceKey(cp.getId(), PROFILE_KEY_PERSON, natural), name,
                        designation, "KEY_PERSON", allowedRoles(PROFILE_KEY_PERSON),
                        suggestedDesignation(text(kp.get("personType"))), null, null, false));
            }
        }
        out.add(new SourceRead(PROFILE_KEY_PERSON, true, null, keyPersons));
        List<Source> holders = new ArrayList<>();
        if (cp.getShareholding() != null) {
            for (Map<String, Object> h : cp.getShareholding()) {
                String category = text(h.get("holderCategory"));
                String name = text(h.get("holderName"));
                // only PROMOTER holders are people the register may need (owner question 9); a public or institutional
                // holder is not offered
                if (name == null || category == null || !"PROMOTER".equals(category.toUpperCase(Locale.ROOT))) continue;
                String natural = norm(name) + "|" + norm(category);
                holders.add(new Source(PROFILE_SHAREHOLDER, sourceKey(cp.getId(), PROFILE_SHAREHOLDER, natural), name,
                        "PROMOTER shareholder (may be an entity)", "UBO", allowedRoles(PROFILE_SHAREHOLDER), null, null,
                        null, true));
            }
        }
        out.add(new SourceRead(PROFILE_SHAREHOLDER, true, null, holders));
        List<IndividualRole> active = roles.findByCounterpartyIdOrderByIdAsc(cp.getId()).stream()
                .filter(IndividualRole::isActive).toList();
        List<IndividualAbsorption> decided = absorptions.findByCounterpartyIdOrderByIdDesc(cp.getId());
        List<Source> nodes = new ArrayList<>();
        for (UboNode n : uboNodes.findByCounterpartyId(cp.getId())) {
            if (!"PERSON".equalsIgnoreCase(n.getNodeType())) continue;
            String key = sourceKey(cp.getId(), UBO_NODE, n.getNodeKey());
            boolean named = active.stream().anyMatch(r -> "UBO".equals(r.getRole()) && n.getNodeKey().equals(r.getUboNodeKey()));
            IndividualAbsorption last = latest(decided, UBO_NODE, key);
            // a node an active UBO role already names is in the register and is not offered, whatever was dismissed or
            // reopened before; only one whose LATEST decision here linked it stays listed, as LINKED (review d-correctness-2)
            if (named && (last == null || !IndividualAbsorption.LINKED.equals(last.getOutcome()))) continue;
            nodes.add(new Source(UBO_NODE, key, n.getName(), "UBO node " + n.getNodeKey() + (n.isUbo() ? " (beneficial owner)" : ""),
                    "UBO", allowedRoles(UBO_NODE), null, n.getNodeKey(), null, false));
        }
        out.add(new SourceRead(UBO_NODE, true, null, nodes));
        return out;
    }

    private static String suggestedDesignation(String personType) {
        if (personType == null) return null;
        return switch (personType.toUpperCase(Locale.ROOT)) {
            case "DIRECTOR" -> "DIRECTOR";
            case "PROMOTER" -> "PROMOTER";
            case "KMP" -> "KEY_MANAGEMENT";
            default -> null;
        };
    }

    /** Origination's deal guarantors that are not counterparties (a remote read; NOT_STATED when it fails). */
    SourceRead dealGuarantors(Counterparty cp) {
        DealClient.Book book = deals.forCounterparty(cp.getReference());
        if (!book.available()) {
            // the upstream's own reason (review d-conformance-2), as the structure read below quotes it
            return new SourceRead(DEAL_GUARANTOR, false, "the deal book of " + cp.getReference() + " could not be read ("
                    + (book.reason() == null ? "origination-service did not answer" : book.reason()) + "), so "
                    + cp.getReference() + "'s deal guarantors are not stated", List.of());
        }
        List<Source> out = new ArrayList<>();
        for (DealClient.DealView d : book.deals()) {
            DealClient.Structure st = deals.structure(d.reference());
            if (!st.available()) {
                return new SourceRead(DEAL_GUARANTOR, false, "the structure of " + d.reference() + " could not be read ("
                        + st.reason() + "), so " + cp.getReference() + "'s deal guarantors are not stated", List.of());
            }
            for (DealClient.Participant p : st.participants()) {
                if (p.id() == null || !"GUARANTOR".equalsIgnoreCase(String.valueOf(p.role()))) continue;
                String ext = text(p.externalRef());
                if (ext != null && counterparties.findByReference(ext).isPresent()) continue;   // a counterparty, not a person
                String natural = d.reference() + "#" + p.id();
                out.add(new Source(DEAL_GUARANTOR, sourceKey(cp.getId(), DEAL_GUARANTOR, natural), text(p.name()),
                        "guarantor on " + d.reference(), "GUARANTOR", allowedRoles(DEAL_GUARANTOR), null, null,
                        d.reference(), false));
            }
        }
        return new SourceRead(DEAL_GUARANTOR, true, null, out);
    }

    // ============================================================================================ the list

    public Map<String, Object> candidates(Long counterpartyId, String actor) {
        String who = register.requirePerson(actor, "reading a counterparty's people candidates");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        Counterparty cp = register.counterparty(counterpartyId);
        // the remote read first, outside any transaction (fail-soft)
        SourceRead guarantors = dealGuarantors(cp);
        return tx.execute(s -> {
            Counterparty fresh = register.counterparty(counterpartyId);
            List<SourceRead> reads = new ArrayList<>(localSources(fresh));
            reads.add(guarantors);
            List<IndividualAbsorption> decided = absorptions.findByCounterpartyIdOrderByIdDesc(fresh.getId());
            List<Map<String, Object>> sources = new ArrayList<>();
            List<Map<String, Object>> rows = new ArrayList<>();
            for (SourceRead r : reads) {
                Map<String, Object> sm = new LinkedHashMap<>();
                sm.put("sourceKind", r.kind());
                sm.put("state", r.stated() ? "READ" : "NOT_STATED");
                if (!r.stated()) sm.put("reason", r.reason());
                sm.put("candidates", r.candidates().size());
                sources.add(sm);
                for (Source c : r.candidates()) rows.add(candidateView(c, latest(decided, c.kind(), c.key())));
            }
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("counterpartyId", fresh.getId());
            out.put("counterpartyRef", fresh.getReference());
            out.put("sources", sources);
            out.put("candidates", rows);
            out.put("note", "Absorbing links a person already in the register; it never creates a person or edits the "
                    + "source. Register the person first (the register answers a held identity with its reference).");
            return out;
        });
    }

    private static IndividualAbsorption latest(List<IndividualAbsorption> newestFirst, String kind, String key) {
        for (IndividualAbsorption a : newestFirst) {
            if (kind.equals(a.getSourceKind()) && key.equals(a.getSourceKey())) return a;
        }
        return null;
    }

    private Map<String, Object> candidateView(Source c, IndividualAbsorption last) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("sourceKind", c.kind());
        m.put("sourceKey", c.key());
        m.put("name", c.name());
        m.put("detail", c.detail());
        m.put("suggestedRole", c.suggestedRole());
        m.put("allowedRoles", c.allowedRoles());
        m.put("suggestedDesignation", c.suggestedDesignation());
        m.put("uboNodeKey", c.uboNodeKey());
        m.put("applicationRef", c.applicationRef());
        m.put("mayBeEntity", c.mayBeEntity());
        m.put("state", last == null ? IndividualAbsorption.OPEN : last.getOutcome());
        if (last != null) {
            if (IndividualAbsorption.LINKED.equals(last.getOutcome())) {
                Individual linked = last.getIndividualId() == null ? null : people.findById(last.getIndividualId()).orElse(null);
                if (linked != null && linked.getIdIndex() == null) {
                    // review d-privacy-1: the person was anonymised (G3). The source still names someone, so the row
                    // never ties that name back to the erased register entry: reference, role and role id are withheld.
                    m.put("individualRef", null);
                    m.put("roleId", null);
                    m.put("role", null);
                    m.put("roleActive", null);
                    m.put("personAnonymised", true);
                    m.put("note", "linked to a person who has since been anonymised; the reference and role are withheld");
                } else {
                    m.put("individualRef", linked == null ? null : linked.getReference());
                    IndividualRole role = last.getRoleId() == null ? null : roles.findById(last.getRoleId()).orElse(null);
                    m.put("roleId", last.getRoleId());
                    m.put("role", role == null ? null : role.getRole());
                    m.put("roleActive", role != null && role.isActive());
                }
            }
            if (IndividualAbsorption.DISMISSED.equals(last.getOutcome())) m.put("reason", last.getReason());
            m.put("decidedBy", last.getDecidedBy());
            m.put("decidedAt", last.getDecidedAt() == null ? null : last.getDecidedAt().toString());
        }
        return m;
    }

    // ============================================================================================ acts

    private static String kindOf(String raw) {
        String k = raw == null ? "" : raw.strip().toUpperCase(Locale.ROOT);
        if (!KINDS.contains(k)) throw ApiException.badRequest("sourceKind must be one of " + HumanText.list(KINDS));
        return k;
    }

    private static String keyOf(String raw) {
        String k = raw == null ? "" : raw.strip().toLowerCase(Locale.ROOT);
        if (!k.matches("[0-9a-f]{64}")) throw ApiException.badRequest("sourceKey is the candidate's 64-character key");
        return k;
    }

    /** The candidate under the lock, from a fresh read of its own source (a deal guarantor strictly: 502). */
    /** {@code guarantors}: origination's guarantors read by the caller BEFORE its transaction (null: read here). */
    private Source requireCandidate(Counterparty cp, String kind, String key, SourceRead guarantors) {
        SourceRead read;
        if (DEAL_GUARANTOR.equals(kind)) {
            read = guarantors != null ? guarantors : dealGuarantors(cp);
            if (!read.stated()) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, "INDIVIDUAL_CANDIDATES_UNAVAILABLE: " + read.reason()
                        + "; nothing was recorded");
            }
        } else {
            read = localSources(cp).stream().filter(r -> r.kind().equals(kind)).findFirst().orElseThrow();
        }
        return read.candidates().stream().filter(c -> c.key().equals(key)).findFirst()
                .orElseThrow(() -> ApiException.conflict("INDIVIDUAL_CANDIDATE_UNKNOWN: no " + kind + " candidate of "
                        + cp.getReference() + " has that key now (its source entry may have been edited or removed); "
                        + "read the candidates again. Nothing was recorded"));
    }

    private static ApiException decided(IndividualAbsorption last, String cpRef) {
        return ApiException.conflict("INDIVIDUAL_CANDIDATE_DECIDED: this candidate of " + cpRef + " was already "
                + last.getOutcome() + " by " + last.getDecidedBy() + " at " + last.getDecidedAt() + "; nothing was recorded");
    }

    public Map<String, Object> absorb(AbsorbRequest req, String actor) {
        String who = register.requirePerson(actor, "absorbing a candidate into the individuals register");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        if (req == null) throw ApiException.badRequest("a body is required");
        String kind = kindOf(req.sourceKind());
        String key = keyOf(req.sourceKey());
        if (IndividualService.blankToNull(req.individualRef()) == null) {
            throw ApiException.badRequest("individualRef is required: register the person first (the register answers a "
                    + "held identity with its reference), then absorb into that reference");
        }
        String role = req.role() == null ? "" : req.role().strip().toUpperCase(Locale.ROOT);
        if (!allowedRoles(kind).contains(role)) {
            throw ApiException.badRequest("a " + kind + " candidate is absorbed as " + HumanText.list(allowedRoles(kind))
                    + ", not '" + role + "'");
        }
        String app = IndividualService.blankToNull(req.applicationRef());
        if (DEAL_GUARANTOR.equals(kind) && app == null) {
            throw ApiException.badRequest("applicationRef is required: a deal guarantor guarantees the candidate's application");
        }
        Counterparty cp = register.counterparty(req.counterpartyId());
        Individual p = register.person(req.individualRef());
        String scope = "GUARANTOR".equals(role) && app != null ? app : IndividualRole.ALL;
        // Every remote read happens BEFORE the locked write transaction (review D1), as the register's own link door
        // does: origination's guarantors (strict, 502) and the link plan's PERSON_TYPE / deal-book checks. Inside the
        // transaction only local reads remain: the candidate re-read from the profile / UBO graph (a guarantor against
        // the strict read just made), the decision history, and a UBO link's graph check.
        SourceRead guarantors = null;
        if (DEAL_GUARANTOR.equals(kind)) {
            guarantors = dealGuarantors(cp);
            if (!guarantors.stated()) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, "INDIVIDUAL_CANDIDATES_UNAVAILABLE: " + guarantors.reason()
                        + "; nothing was recorded");
            }
        }
        IndividualService.LinkPlan prePlan = "UBO".equals(role) ? null : register.planLink(cp, p,
                new IndividualService.LinkRequest(p.getReference(), role, req.designation(), null,
                        "GUARANTOR".equals(role) ? app : null));
        SourceRead guarantorRead = guarantors;
        Object[] result = tx.execute(s -> {
            keyedLock.lockAll(List.of(new KeyedLock.Key(ABSORPTION, cp.getId() + "|" + kind + "|" + key),
                    new KeyedLock.Key(IndividualService.ROLE, p.getId() + "|" + cp.getId() + "|" + role + "|" + scope)));
            Counterparty fresh = register.counterparty(cp.getId());
            Source c = requireCandidate(fresh, kind, key, guarantorRead);
            IndividualAbsorption last = latest(absorptions.findByCounterpartyIdAndSourceKindAndSourceKeyOrderByIdDesc(
                    fresh.getId(), kind, key), kind, key);
            if (last != null && !IndividualAbsorption.OPEN.equals(last.getOutcome())) throw decided(last, fresh.getReference());
            String nodeKey = IndividualService.blankToNull(req.uboNodeKey());
            if (UBO_NODE.equals(kind)) {
                if (nodeKey != null && !nodeKey.equals(c.uboNodeKey())) {
                    throw ApiException.badRequest("a UBO node candidate is absorbed into its own node (" + c.uboNodeKey() + ")");
                }
                nodeKey = c.uboNodeKey();
            }
            if (DEAL_GUARANTOR.equals(kind) && !c.applicationRef().equals(app)) {
                throw ApiException.badRequest("applicationRef must be the candidate's application (" + c.applicationRef() + ")");
            }
            Individual person = people.findById(p.getId()).orElseThrow(() -> ApiException.notFound("No person " + p.getReference()));
            if (person.getIdIndex() == null) {
                throw ApiException.conflict("INDIVIDUAL_ANONYMISED: " + person.getReference()
                        + " has been anonymised and cannot be linked");
            }
            if (!"UBO".equals(role) && nodeKey != null) throw ApiException.badRequest("uboNodeKey is given only for a UBO");
            // a UBO link's checks are local (the graph); the others were planned before the transaction
            IndividualService.LinkPlan plan = prePlan != null ? prePlan : register.planLink(fresh, person,
                    new IndividualService.LinkRequest(person.getReference(), role, req.designation(), nodeKey, null));
            if (!plan.scope().equals(scope)) {
                throw ApiException.conflict("INDIVIDUAL_CANDIDATE_CHANGED: the application's reference reads differently "
                        + "now; read the candidates again. Nothing was recorded");
            }
            IndividualRole linked = register.saveLink(who, person, fresh, plan);
            IndividualAbsorption a = new IndividualAbsorption();
            a.setCounterpartyId(fresh.getId());
            a.setSourceKind(kind);
            a.setSourceKey(key);
            a.setOutcome(IndividualAbsorption.LINKED);
            a.setIndividualId(person.getId());
            a.setRoleId(linked.getId());
            a.setApplicationRef(plan.applicationRef());
            a.setDecidedBy(who);
            a.setDecidedAt(Instant.now());
            IndividualAbsorption saved = absorptions.save(a);
            audit.human(who, "INDIVIDUAL_CANDIDATE_LINKED", "Individual", person.getReference(),
                    "A " + kind + " candidate of " + fresh.getReference() + " absorbed: " + person.getReference()
                            + " linked as " + plan.role(),
                    // no sourceKey on the PERSON's trail (review d-privacy-1): the trail is never in G3 scope, and a keyed
                    // fingerprint of the source's name kept beside Individual/<ref> would re-tie an anonymised person to
                    // it for good; absorptionId names the row
                    IndividualService.detail("counterpartyRef", fresh.getReference(), "sourceKind", kind,
                            "absorptionId", saved.getId(), "roleId", linked.getId(), "role", plan.role(),
                            "applicationRef", plan.applicationRef(), "uboNodeKey", plan.uboNodeKey()));
            return new Object[]{c, saved};
        });
        return tx.execute(s -> candidateView((Source) result[0], (IndividualAbsorption) result[1]));
    }

    public Map<String, Object> dismiss(DecisionRequest req, String actor) {
        return decide(req, actor, true);
    }

    public Map<String, Object> reopen(DecisionRequest req, String actor) {
        return decide(req, actor, false);
    }

    private Map<String, Object> decide(DecisionRequest req, String actor, boolean dismiss) {
        String act = dismiss ? "dismissing a people candidate" : "reopening a people candidate";
        String who = register.requirePerson(actor, act);
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        if (req == null) throw ApiException.badRequest("a body is required");
        String kind = kindOf(req.sourceKind());
        String key = keyOf(req.sourceKey());
        String reason = req.reason() == null ? "" : req.reason().strip();
        if (reason.isEmpty()) throw ApiException.badRequest("a reason is required");
        Counterparty cp = register.counterparty(req.counterpartyId());
        // origination is read before the locked transaction (review D1); 502 when it cannot be
        SourceRead guarantors = DEAL_GUARANTOR.equals(kind) ? dealGuarantors(cp) : null;
        Object[] result = tx.execute(s -> {
            keyedLock.lock(ABSORPTION, cp.getId() + "|" + kind + "|" + key);
            Counterparty fresh = register.counterparty(cp.getId());
            Source c = requireCandidate(fresh, kind, key, guarantors);
            IndividualAbsorption last = latest(absorptions.findByCounterpartyIdAndSourceKindAndSourceKeyOrderByIdDesc(
                    fresh.getId(), kind, key), kind, key);
            String state = last == null ? IndividualAbsorption.OPEN : last.getOutcome();
            if (dismiss && !IndividualAbsorption.OPEN.equals(state)) throw decided(last, fresh.getReference());
            if (!dismiss && !IndividualAbsorption.DISMISSED.equals(state)) {
                throw ApiException.conflict(IndividualAbsorption.LINKED.equals(state)
                        ? "INDIVIDUAL_CANDIDATE_DECIDED: this candidate was LINKED by " + last.getDecidedBy()
                          + "; end the role instead. Nothing was recorded"
                        : "INDIVIDUAL_CANDIDATE_OPEN: this candidate is already open; nothing was recorded");
            }
            IndividualAbsorption a = new IndividualAbsorption();
            a.setCounterpartyId(fresh.getId());
            a.setSourceKind(kind);
            a.setSourceKey(key);
            a.setOutcome(dismiss ? IndividualAbsorption.DISMISSED : IndividualAbsorption.OPEN);
            a.setApplicationRef(c.applicationRef());
            a.setReason(reason);
            a.setDecidedBy(who);
            a.setDecidedAt(Instant.now());
            IndividualAbsorption saved = absorptions.save(a);
            audit.human(who, dismiss ? "INDIVIDUAL_CANDIDATE_DISMISSED" : "INDIVIDUAL_CANDIDATE_REOPENED", "Counterparty",
                    fresh.getReference(), "A " + kind + " people candidate of " + fresh.getReference()
                            + (dismiss ? " dismissed" : " reopened"),
                    // the reason stays on the encrypted row; the trail records only that one was given
                    IndividualService.detail("sourceKind", kind, "sourceKey", key, "absorptionId", saved.getId(),
                            "reasonGiven", true));
            return new Object[]{c, saved};
        });
        return tx.execute(s -> candidateView((Source) result[0], (IndividualAbsorption) result[1]));
    }
}
