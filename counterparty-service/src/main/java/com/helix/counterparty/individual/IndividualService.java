package com.helix.counterparty.individual;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.individual.IndividualIdentityPolicySchema;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.util.BlindIndex;
import com.helix.common.util.References;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.client.ConfigMasterClient;
import com.helix.counterparty.client.DealClient;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.UboNode;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.UboNodeRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Instant;
import java.time.LocalDate;
import java.time.Period;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Function;
import java.util.regex.Pattern;

/**
 * The individuals register (Theme P): business owners (UBOs), guarantors and key persons as ONE record per identity,
 * linked to counterparties by role, with per-person ID&amp;V ({@link IndividualIdvService}) and DERIVED eligibility
 * facts for origination's H.1 engine.
 *
 * <ul>
 *   <li><b>Every act and every read is a named person's</b> — X-Actor required (400), a SERVICE or AI principal 403 —
 *       except the facts door, which is SERVICE-only for the configured callers.</li>
 *   <li><b>The clear national ID never leaves</b>: it is stored encrypted, matched only through a keyed index
 *       ({@link BlindIndex}), masked on every read, never on the trail, never a lock key; it leaves only as the eKYC
 *       request's identifier ({@link IndividualIdvService}).</li>
 *   <li><b>One person per identity</b>: {@code KeyedLock(individual-identity, "<idType>|<country>|<index>")} first in the
 *       transaction plus a unique index; a second registration is 409 naming the existing reference.</li>
 *   <li><b>Governed</b>: the accepted ID types, their patterns and masks come from {@code INDIVIDUAL_IDENTITY_POLICY}
 *       (read strictly: an outage is 502 and nothing is written); the KEY_PERSON designations from the existing
 *       {@code CODE_VALUE/PERSON_TYPE} list (strict).</li>
 * </ul>
 */
@Service
public class IndividualService {

    /** G1 namespaces, declared at boot so {@code GET /api/schema/database} lists them. */
    public static final String IDENTITY = KeyedLock.register("individual-identity");
    public static final String ROLE = KeyedLock.register("individual-role");
    public static final String IDV = KeyedLock.register("individual-idv");

    public static final List<String> ROLES = List.of("UBO", "GUARANTOR", "KEY_PERSON");

    /** Keyed (HMAC under keys derived from HELIX_FIELD_KEY), one key per purpose. Never a plain hash. */
    static final BlindIndex MATCH = BlindIndex.forPurpose("individual.identity-match");
    static final BlindIndex FINGERPRINT = BlindIndex.forPurpose("individual.identity-fingerprint");

    private static final Pattern COUNTRY = Pattern.compile("^[A-Z]{2}$");

    private final IndividualRepository people;
    private final IndividualRoleRepository roles;
    private final IndividualIdvCheckRepository checks;
    private final CounterpartyRepository counterparties;
    private final UboNodeRepository uboNodes;
    private final ConfigMasterClient config;
    private final DealClient deals;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final DocumentStoreService dms;
    private final TransactionTemplate tx;
    private final Set<String> factsCallers;

    public IndividualService(IndividualRepository people, IndividualRoleRepository roles,
                             IndividualIdvCheckRepository checks, CounterpartyRepository counterparties,
                             UboNodeRepository uboNodes, ConfigMasterClient config, DealClient deals,
                             ActorDirectory directory, AuditService audit, KeyedLock keyedLock,
                             DocumentStoreService dms, PlatformTransactionManager txm,
                             @Value("${helix.counterparty.individuals.facts-callers:system.origination-service}")
                             String factsCallers) {
        this.people = people;
        this.roles = roles;
        this.checks = checks;
        this.counterparties = counterparties;
        this.uboNodes = uboNodes;
        this.config = config;
        this.deals = deals;
        this.directory = directory;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.dms = dms;
        this.tx = new TransactionTemplate(txm);
        Set<String> c = new LinkedHashSet<>();
        for (String s : (factsCallers == null ? "" : factsCallers).split(",")) if (!s.isBlank()) c.add(s.strip());
        this.factsCallers = Set.copyOf(c);
    }

    // U4 lane e: the derived bureauScore person fact reads the person's own bureau checks and their pinned consent
    private IndividualBureauCheckRepository bureauChecks;
    private com.helix.common.privacy.ConfigMasters consentReader;

    @org.springframework.beans.factory.annotation.Autowired
    void setBureauChecks(IndividualBureauCheckRepository bureauChecks,
                         @Value("${helix.config-service.base-url:}") String configUrl) {
        this.bureauChecks = bureauChecks;
        this.consentReader = new com.helix.common.privacy.ConfigMasters(configUrl);
    }

    /** What a person registers or corrects. Every field is optional on a correction (null = unchanged). */
    public record PersonRequest(String fullName, String idType, String issuingCountry, String nationalId,
                                String nationality, String dateOfBirth, String idExpiry, String reason) {
    }

    public record LinkRequest(String individualRef, String role, String designation, String uboNodeKey,
                              String applicationRef) {
    }

    public record ReasonRequest(String reason) {
    }

    // ============================================================================================ gates

    /** X-Actor required (400); a SERVICE or AI principal is 403 whatever roles it holds. Returns the stripped name. */
    String requirePerson(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act, and no default name "
                    + "stands in for one");
        }
        String who = actor.strip();
        PrincipalKind byName = PrincipalKind.byName(who);
        // Under the fail-closed posture a directory outage throws the posture's own refusal here (principalKind).
        PrincipalKind kind = byName != null ? byName : directory.principalKind(who);
        if (kind == null) {
            // only a directory outage under the fail-open posture leaves the kind unread: say so, never a role verdict
            throw directoryUnavailable(who, act);
        }
        if (!kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: %s is a named person's act, whatever "
                    + "roles it holds").formatted(who, kind, act));
        }
        return who;
    }

    private static ApiException directoryUnavailable(String who, String act) {
        return new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "RBAC_DIRECTORY_UNAVAILABLE: the ACTOR_ROLE directory "
                + "could not be read, so who '" + who + "' is and which roles they hold is not known; " + act
                + " is refused until it can be read");
    }

    /**
     * The identity-document reader rule (Theme P, {@link IndividualDocumentGuard}): the person holds individual-maintain
     * or individual-idv-verify, read STRICTLY (review d-r2-2). {@link #mayReadDateOfBirth} only decides whether a read
     * SHOWS the date of birth and reads an outage as "no"; here an outage is never a role verdict: under the fail-closed
     * posture the directory's own refusal is thrown ({@code forbiddenPosture}), with no roles readable (the fail-open
     * posture) it is 503 naming the directory. 403 only when the directory answered and the person holds neither role.
     */
    void requireIdentityDocumentReader(String who, String act) {
        Set<String> held = directory.rolesFor(who);
        if (held == null) throw directoryUnavailable(who, act);
        Set<String> allowed = new HashSet<>(directory.allowedRolesFor(ProtectedAction.INDIVIDUAL_MAINTAIN));
        allowed.addAll(directory.allowedRolesFor(ProtectedAction.INDIVIDUAL_IDV_VERIFY));
        if (held.stream().noneMatch(allowed::contains)) {
            throw ApiException.forbiddenAutonomy("'" + who + "' holds neither individual-maintain nor individual-idv-verify: "
                    + act + " is for the people who maintain or verify the individuals register");
        }
    }

    /** True when the reader holds individual-maintain or individual-idv-verify (they see the date of birth). */
    boolean mayReadDateOfBirth(String who) {
        try {
            Set<String> held = directory.rolesFor(who);
            if (held == null) return false;
            Set<String> allowed = new HashSet<>(directory.allowedRolesFor(ProtectedAction.INDIVIDUAL_MAINTAIN));
            allowed.addAll(directory.allowedRolesFor(ProtectedAction.INDIVIDUAL_IDV_VERIFY));
            return held.stream().anyMatch(allowed::contains);
        } catch (RuntimeException e) {
            return false;
        }
    }

    /** The governed policy, read strictly: 502 on an outage, 409 when none is active or it fails its schema. */
    IndividualIdentityPolicySchema.Policy policy() {
        ConfigMasterClient.MasterRecordDto rec = config.activeStrict(IndividualIdentityPolicySchema.TYPE,
                IndividualIdentityPolicySchema.RECORD_KEY);
        if (rec == null || rec.payload() == null) {
            throw ApiException.conflict("INDIVIDUAL_IDENTITY_POLICY_NOT_ACTIVE: no INDIVIDUAL_IDENTITY_POLICY/DEFAULT record "
                    + "is active, so no identity can be registered or checked; nothing was written");
        }
        List<String> problems = IndividualIdentityPolicySchema.problems(rec.recordKey(), rec.payload());
        if (!problems.isEmpty()) {
            throw ApiException.conflict("INDIVIDUAL_IDENTITY_POLICY_INVALID: the active INDIVIDUAL_IDENTITY_POLICY v"
                    + rec.version() + " fails its schema (" + HumanText.list(problems) + "); nothing was written");
        }
        return IndividualIdentityPolicySchema.parse(rec.version(), rec.payload());
    }

    // ============================================================================================ register / correct

    /** Normalised, validated identity fields; the clear number stays in this record only. */
    record Identity(String fullName, IndividualIdentityPolicySchema.IdType type, String country, String nationalId,
                    String nationality, LocalDate dateOfBirth, LocalDate idExpiry) {

        String lockKey(String index) {
            return type.code() + "|" + country + "|" + index;
        }

        String matchIndex() {
            return MATCH.index(type.code() + "|" + country + "|" + nationalId);
        }

        String fingerprint() {
            return fingerprintOf(type.code(), country, nationalId, dateOfBirth == null ? null : dateOfBirth.toString(), fullName,
                    nationality, idExpiry == null ? null : idExpiry.toString());
        }
    }

    /**
     * The keyed fingerprint a check pins: the identity it was taken on (ID type, country, number, date of birth, name)
     * AND every other stored field a person fact is derived from (nationality; the ID expiry behind {@code idExpired} /
     * {@code idValidAtMaturity}). Correcting any of them makes the check STALE, so one maintainer cannot move a fact a
     * VERIFIED check stands behind without a second person verifying again (review d-governance-1).
     */
    static String fingerprintOf(String idType, String country, String nationalId, String dob, String name,
                                String nationality, String idExpiry) {
        String n = name == null ? "" : name.strip().replaceAll("\\s+", " ").toLowerCase(Locale.ROOT);
        return FINGERPRINT.index(idType + "|" + country + "|" + nationalId + "|" + (dob == null ? "" : dob) + "|" + n
                + "|" + (nationality == null ? "" : nationality) + "|" + (idExpiry == null ? "" : idExpiry));
    }

    /** The fingerprint of the person's identity fields as stored now (null once anonymised). */
    static String currentFingerprint(Individual p) {
        if (p.getIdIndex() == null) return null;
        return fingerprintOf(p.getIdType(), p.getIssuingCountry(), p.getNationalId(), p.getDateOfBirth(), p.getFullName(),
                p.getNationality(), p.getIdExpiry());
    }

    private Identity identity(PersonRequest r, IndividualIdentityPolicySchema.Policy policy, Individual base) {
        String name = r.fullName() != null ? r.fullName().strip() : base == null ? null : base.getFullName();
        if (name == null || name.isEmpty()) throw ApiException.badRequest("fullName is required");
        if (name.length() > 200) throw ApiException.badRequest("fullName is at most 200 characters");
        String typeCode = r.idType() != null ? r.idType().strip().toUpperCase(Locale.ROOT) : base == null ? null : base.getIdType();
        if (typeCode == null || typeCode.isEmpty()) throw ApiException.badRequest("idType is required");
        IndividualIdentityPolicySchema.IdType type = policy.idTypes().get(typeCode);
        if (type == null) {
            throw ApiException.badRequest("idType '" + typeCode + "' is not an accepted identity document (the policy "
                    + "accepts " + HumanText.list(new ArrayList<>(policy.idTypes().keySet())) + ")");
        }
        String country = r.issuingCountry() != null ? r.issuingCountry().strip().toUpperCase(Locale.ROOT)
                : base == null ? null : base.getIssuingCountry();
        if (country == null || !COUNTRY.matcher(country).matches()) {
            throw ApiException.badRequest("issuingCountry is an ISO 3166 alpha-2 code (two letters)");
        }
        if (type.issuingCountry() != null && !type.issuingCountry().equals(country)) {
            throw ApiException.badRequest("a " + type.label() + " is issued by " + type.issuingCountry() + ", not " + country);
        }
        String nid;
        if (r.nationalId() != null) {
            nid = type.normalise(r.nationalId());
            // the value is never echoed: the message names the type's shape only
            if (!type.wellFormed(nid)) {
                throw ApiException.badRequest("nationalId does not have the shape the policy sets for " + type.label()
                        + " (" + type.code() + "); the value is not repeated here");
            }
        } else if (base != null) {
            nid = base.getNationalId();
            if (!typeCode.equals(base.getIdType()) && !type.wellFormed(nid)) {
                throw ApiException.badRequest("nationalId must be given again when the idType changes to " + type.code());
            }
        } else {
            throw ApiException.badRequest("nationalId is required");
        }
        String nat = r.nationality() != null ? r.nationality().strip().toUpperCase(Locale.ROOT)
                : base == null ? null : base.getNationality();
        if (nat != null && nat.isEmpty()) nat = null;
        if (nat != null && !COUNTRY.matcher(nat).matches()) {
            throw ApiException.badRequest("nationality is an ISO 3166 alpha-2 code (two letters)");
        }
        LocalDate dob = r.dateOfBirth() != null ? date(r.dateOfBirth(), "dateOfBirth")
                : base == null ? null : parseStored(base.getDateOfBirth());
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        if (dob != null && (dob.isAfter(today) || dob.isBefore(LocalDate.of(1900, 1, 1)))) {
            throw ApiException.badRequest("dateOfBirth must be between 1900-01-01 and today");
        }
        LocalDate exp = r.idExpiry() != null ? date(r.idExpiry(), "idExpiry")
                : base == null ? null : parseStored(base.getIdExpiry());
        return new Identity(name, type, country, nid, nat, dob, exp);
    }

    private static LocalDate date(String raw, String field) {
        if (raw.isBlank()) return null;
        try {
            return LocalDate.parse(raw.strip());
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest(field + " must be an ISO date (YYYY-MM-DD)");
        }
    }

    static LocalDate parseStored(String s) {
        if (s == null || s.isBlank() || s.startsWith("[")) return null;
        try {
            return LocalDate.parse(s);
        } catch (DateTimeParseException e) {
            return null;
        }
    }

    /** The register door's caller rule, stated before the form's FIELD_POLICY is read (X-Actor 400, a person, the role). */
    void requireRegistrant(String actor) {
        String who = requirePerson(actor, "registering a person");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
    }

    public Map<String, Object> register(PersonRequest req, String actor) {
        String who = requirePerson(actor, "registering a person");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        if (req == null) throw ApiException.badRequest("a body is required");
        IndividualIdentityPolicySchema.Policy policy = policy();
        Identity id = identity(req, policy, null);
        String index = id.matchIndex();
        Individual saved = tx.execute(s -> {
            keyedLock.lock(IDENTITY, id.lockKey(index));
            people.findByIdTypeAndIssuingCountryAndIdIndex(id.type().code(), id.country(), index).ifPresent(existing -> {
                throw ApiException.conflict("INDIVIDUAL_ALREADY_REGISTERED: this " + id.type().label() + " is already "
                        + "registered as " + existing.getReference() + " — link that person instead of registering again");
            });
            Individual p = new Individual();
            p.setReference(References.forIndividual());
            apply(p, id, index);
            p.setCreatedBy(who);
            p.setCreatedAt(Instant.now());
            Individual out = people.save(p);
            audit.human(who, "INDIVIDUAL_REGISTERED", "Individual", out.getReference(),
                    "Person " + out.getReference() + " registered (" + id.type().code() + " " + out.getNationalIdMasked()
                            + ", issued by " + id.country() + ")",
                    detail("idType", id.type().code(), "issuingCountry", id.country(),
                            "nationalIdMasked", out.getNationalIdMasked(), "policyVersion", policy.version()));
            return out;
        });
        return personView(saved, who);
    }

    private static void apply(Individual p, Identity id, String index) {
        p.setFullName(id.fullName());
        p.setIdType(id.type().code());
        p.setIssuingCountry(id.country());
        p.setNationalId(id.nationalId());
        p.setNationalIdMasked(id.type().mask(id.nationalId()));
        p.setIdIndex(index);
        p.setNationality(id.nationality());
        p.setDateOfBirth(id.dateOfBirth() == null ? null : id.dateOfBirth().toString());
        p.setIdExpiry(id.idExpiry() == null ? null : id.idExpiry().toString());
        p.setIdentityFingerprint(id.fingerprint());
    }

    public Map<String, Object> correct(String ref, PersonRequest req, String actor) {
        String who = requirePerson(actor, "correcting a person");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        if (req == null) throw ApiException.badRequest("a body is required");
        if (req.reason() == null || req.reason().isBlank()) throw ApiException.badRequest("a reason is required for a correction");
        IndividualIdentityPolicySchema.Policy policy = policy();
        Individual base = person(ref);
        if (base.getIdIndex() == null) {
            throw ApiException.conflict("INDIVIDUAL_ANONYMISED: " + ref + " has been anonymised and cannot be corrected");
        }
        Identity locked = identity(req, policy, base);
        String lockedIndex = locked.matchIndex();
        Individual saved = tx.execute(s -> {
            List<KeyedLock.Key> keys = new ArrayList<>();
            keys.add(new KeyedLock.Key(IDENTITY, locked.lockKey(lockedIndex)));
            keys.add(new KeyedLock.Key(IDV, base.getReference()));
            keyedLock.lockAll(keys);
            Individual p = people.findById(base.getId()).orElseThrow(() -> ApiException.notFound("No person " + ref));
            // The fields the request omits are taken from the row re-read UNDER the lock, never from the copy read before
            // it: a concurrent correction of another field is kept, not reverted (review F3). When that concurrent
            // correction moved the identity itself, the identity lock taken above no longer names it: refuse, retry.
            if (p.getIdIndex() == null) {
                throw ApiException.conflict("INDIVIDUAL_ANONYMISED: " + ref + " has been anonymised and cannot be corrected");
            }
            Identity id = identity(req, policy, p);
            String index = id.matchIndex();
            if (!id.lockKey(index).equals(locked.lockKey(lockedIndex))) {
                throw ApiException.conflict("INDIVIDUAL_CHANGED: " + ref + " was corrected by someone else while this "
                        + "correction was prepared; read it again and retry. Nothing was changed");
            }
            people.findByIdTypeAndIssuingCountryAndIdIndex(id.type().code(), id.country(), index)
                    .filter(other -> !other.getId().equals(p.getId())).ifPresent(other -> {
                        throw ApiException.conflict("INDIVIDUAL_ALREADY_REGISTERED: this " + id.type().label()
                                + " is already registered as " + other.getReference() + "; nothing was changed");
                    });
            List<String> changed = new ArrayList<>();
            if (!Objects.equals(p.getFullName(), id.fullName())) changed.add("fullName");
            if (!Objects.equals(p.getIdType(), id.type().code())) changed.add("idType");
            if (!Objects.equals(p.getIssuingCountry(), id.country())) changed.add("issuingCountry");
            if (!Objects.equals(p.getNationalId(), id.nationalId())) changed.add("nationalId");
            if (!Objects.equals(p.getNationality(), id.nationality())) changed.add("nationality");
            String dob = id.dateOfBirth() == null ? null : id.dateOfBirth().toString();
            if (!Objects.equals(p.getDateOfBirth(), dob)) changed.add("dateOfBirth");
            String exp = id.idExpiry() == null ? null : id.idExpiry().toString();
            if (!Objects.equals(p.getIdExpiry(), exp)) changed.add("idExpiry");
            if (changed.isEmpty()) {
                throw ApiException.badRequest("the correction changes nothing");
            }
            // both sides under the CURRENT formula: a stored fingerprint written by an earlier formula would read as moved
            // on every correction (review d-r2-5)
            boolean identityMoved = !Objects.equals(currentFingerprint(p), id.fingerprint());
            apply(p, id, index);
            p.setUpdatedBy(who);
            p.setUpdatedAt(Instant.now());
            p.setCorrections(p.getCorrections() + 1);
            Individual out = people.save(p);
            audit.human(who, "INDIVIDUAL_CORRECTED", "Individual", out.getReference(),
                    "Person " + out.getReference() + " corrected: " + HumanText.list(changed),
                    detail("fields", changed, "reason", req.reason().strip(), "identityFingerprintMoved", identityMoved,
                            "policyVersion", policy.version()));
            return out;
        });
        return personView(saved, who);
    }

    // ============================================================================================ reads

    Individual person(String ref) {
        if (ref == null || ref.isBlank()) throw ApiException.badRequest("a person reference is required");
        return people.findByReference(ref.strip()).orElseThrow(() -> ApiException.notFound("No person " + ref.strip()));
    }

    public Map<String, Object> read(String ref, String actor) {
        String who = requirePerson(actor, "reading a person");
        return tx.execute(s -> personView(person(ref), who));
    }

    /** The single read: the date of birth only for a holder of individual-maintain or individual-idv-verify. */
    Map<String, Object> personView(Individual p, String reader) {
        Map<String, Object> m = summary(p);
        if (mayReadDateOfBirth(reader)) m.put("dateOfBirth", parseStored(p.getDateOfBirth()) == null ? null : p.getDateOfBirth());
        m.put("createdBy", p.getCreatedBy());
        m.put("createdAt", p.getCreatedAt() == null ? null : p.getCreatedAt().toString());
        m.put("updatedBy", p.getUpdatedBy());
        m.put("updatedAt", p.getUpdatedAt() == null ? null : p.getUpdatedAt().toString());
        m.put("corrections", p.getCorrections());
        List<Map<String, Object>> rs = new ArrayList<>();
        for (IndividualRole r : roles.findByIndividualIdOrderByIdAsc(p.getId())) rs.add(roleView(r, null));
        m.put("roles", rs);
        return m;
    }

    /** What every read of a person shows: never the clear number, the index or the fingerprint; never the DOB. */
    Map<String, Object> summary(Individual p) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("reference", p.getReference());
        m.put("fullName", p.getFullName());
        m.put("idType", p.getIdType());
        m.put("issuingCountry", p.getIssuingCountry());
        m.put("nationalIdMasked", p.getNationalIdMasked());
        m.put("nationality", p.getNationality());
        m.put("idExpiry", parseStored(p.getIdExpiry()) == null ? null : p.getIdExpiry());
        m.put("dateOfBirthStated", parseStored(p.getDateOfBirth()) != null);
        m.put("anonymised", p.getIdIndex() == null);
        m.put("idv", idvState(p, checks.findByIndividualIdOrderByIdDesc(p.getId()), dms::notServedBecause));
        return m;
    }

    /**
     * The person's derived ID&amp;V state: VERIFIED · PENDING · REJECTED · NO_MATCH · EXPIRED · STALE · NONE. STALE: what
     * the check stands on moved since it was taken — the identity was corrected, the person was anonymised, or (a
     * manual check, pending or verified) its document is no longer served (QUARANTINED / REJECTED on integrity
     * review); {@code stateReason} says which. A NOT_PERFORMED attempt never moves it. {@code documentRefusal} is the
     * DMS's {@code notServedBecause}.
     */
    static Map<String, Object> idvState(Individual p, List<IndividualIdvCheck> newestFirst,
                                        Function<Long, String> documentRefusal) {
        Map<String, Object> m = new LinkedHashMap<>();
        IndividualIdvCheck latest = null;
        for (IndividualIdvCheck c : newestFirst) {
            if (!IndividualIdvCheck.NOT_PERFORMED.equals(c.getStatus())) {
                latest = c;
                break;
            }
        }
        String state;
        String reason = null;
        String current = currentFingerprint(p);
        String refused;
        if (latest == null) state = "NONE";
        else if (current == null) {
            // anonymised: no identity stands any more, so no check of it does (never null == null "unchanged")
            state = "STALE";
            reason = "the person has been anonymised; the identity check " + latest.getId() + " was taken on no longer stands";
        } else if (!Objects.equals(latest.getIdentityFingerprint(), current)) {
            state = "STALE";
            reason = "the identity was corrected after check " + latest.getId() + " was taken";
        } else if ((refused = refusedDocument(latest, documentRefusal)) != null) {
            state = "STALE";
            reason = "the document check " + latest.getId() + " was taken on is no longer served ("
                    + refused.split(":", 2)[0] + "); record a new check on another document";
        } else state = switch (latest.getStatus()) {
            case IndividualIdvCheck.PENDING_REVIEW -> "PENDING";
            case IndividualIdvCheck.VERIFIED -> latest.getValidUntil() != null
                    && latest.getValidUntil().isBefore(LocalDate.now(ZoneOffset.UTC)) ? "EXPIRED" : "VERIFIED";
            case IndividualIdvCheck.REJECTED -> "REJECTED";
            case IndividualIdvCheck.NO_MATCH -> "NO_MATCH";
            default -> "NONE";
        };
        m.put("state", state);
        if (reason != null) m.put("stateReason", reason);
        m.put("checkId", latest == null ? null : latest.getId());
        m.put("method", latest == null ? null : latest.getMethod());
        m.put("validUntil", latest == null || latest.getValidUntil() == null ? null : latest.getValidUntil().toString());
        m.put("basis", "DETERMINISTIC");
        return m;
    }

    /**
     * Why the document a PENDING / VERIFIED manual check was taken on is no longer served (QUARANTINED / REJECTED), or
     * null: a verification never stands on a document the platform has since refused (review d-governance-2).
     */
    static String refusedDocument(IndividualIdvCheck c, Function<Long, String> documentRefusal) {
        if (documentRefusal == null || !IndividualIdvCheck.MANUAL.equals(c.getMethod()) || c.getDocumentId() == null) return null;
        if (!IndividualIdvCheck.PENDING_REVIEW.equals(c.getStatus()) && !IndividualIdvCheck.VERIFIED.equals(c.getStatus())) {
            return null;
        }
        return documentRefusal.apply(c.getDocumentId());
    }

    /** A role, with the UBO share read LIVE from the counterparty's current graph (Not stated when the node is gone). */
    Map<String, Object> roleView(IndividualRole r, Map<String, UboNode> graph) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("roleId", r.getId());
        m.put("individualRef", r.getIndividualRef());
        m.put("counterpartyId", r.getCounterpartyId());
        m.put("counterpartyRef", r.getCounterpartyRef());
        m.put("role", r.getRole());
        m.put("designation", r.getDesignation());
        m.put("uboNodeKey", r.getUboNodeKey());
        m.put("applicationRef", r.getApplicationRef());
        m.put("active", r.isActive());
        if ("UBO".equals(r.getRole())) {
            Map<String, UboNode> g = graph != null ? graph : graphOf(r.getCounterpartyId());
            UboNode n = r.getUboNodeKey() == null ? null : g.get(r.getUboNodeKey());
            m.put("uboEffectiveOwnership", n == null ? null : n.getEffectiveOwnership());
            m.put("uboShareStated", n != null);
            m.put("uboShareBasis", n == null ? "NOT_STATED: node " + r.getUboNodeKey()
                    + " is not in the counterparty's current UBO graph" : "UBO_GRAPH");
        }
        m.put("createdBy", r.getCreatedBy());
        m.put("createdAt", r.getCreatedAt() == null ? null : r.getCreatedAt().toString());
        m.put("endedBy", r.getEndedBy());
        m.put("endedAt", r.getEndedAt() == null ? null : r.getEndedAt().toString());
        // a reason exists only for a role that ended: an erasure anonymises the column on every row of the person, and an
        // active role's '[ANONYMISED]' would read as a reason recorded and erased (review d-r2-4)
        m.put("endReason", r.getEndedAt() == null ? null : r.getEndReason());
        return m;
    }

    /** The counterparty's current PERSON nodes by key. */
    Map<String, UboNode> graphOf(Long counterpartyId) {
        Map<String, UboNode> out = new LinkedHashMap<>();
        for (UboNode n : uboNodes.findByCounterpartyId(counterpartyId)) {
            if ("PERSON".equalsIgnoreCase(n.getNodeType())) out.put(n.getNodeKey(), n);
        }
        return out;
    }

    /** The counterparty's people (every role, active and ended): no date of birth on a list. */
    public List<Map<String, Object>> forCounterparty(Long counterpartyId, String actor) {
        String who = requirePerson(actor, "reading a counterparty's people");
        return tx.execute(s -> {
            counterparty(counterpartyId);
            Map<String, UboNode> graph = graphOf(counterpartyId);
            Map<Long, Map<String, Object>> summaries = new LinkedHashMap<>();
            List<Map<String, Object>> out = new ArrayList<>();
            for (IndividualRole r : roles.findByCounterpartyIdOrderByIdAsc(counterpartyId)) {
                Map<String, Object> sum = summaries.computeIfAbsent(r.getIndividualId(),
                        id -> people.findById(id).map(this::summary).orElse(null));
                if (sum == null) continue;
                Map<String, Object> row = new LinkedHashMap<>(sum);
                row.putAll(roleView(r, graph));
                out.add(row);
            }
            return out;
        });
    }

    Counterparty counterparty(Long id) {
        if (id == null) throw ApiException.badRequest("counterpartyId is required");
        return counterparties.findById(id).orElseThrow(() -> ApiException.notFound("No counterparty " + id));
    }

    // ============================================================================================ roles

    public Map<String, Object> link(Long counterpartyId, LinkRequest req, String actor) {
        String who = requirePerson(actor, "linking a person to a counterparty");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        if (req == null) throw ApiException.badRequest("a body is required");
        String role = req.role() == null ? "" : req.role().strip().toUpperCase(Locale.ROOT);
        if (!ROLES.contains(role)) throw ApiException.badRequest("role must be one of " + HumanText.list(ROLES));
        Counterparty cp = counterparty(counterpartyId);
        Individual p = person(req.individualRef());
        LinkPlan plan = planLink(cp, p, req);
        IndividualRole saved = tx.execute(s -> {
            keyedLock.lock(ROLE, plan.roleLockKey(p, cp));
            return saveLink(who, p, cp, plan);
        });
        return tx.execute(s -> roleView(saved, null));
    }

    /** A link's validated, normalised shape (Theme P week 4: shared by the register's link and absorption). */
    record LinkPlan(String role, String designation, String uboNodeKey, String applicationRef, String scope) {

        String roleLockKey(Individual p, Counterparty cp) {
            return p.getId() + "|" + cp.getId() + "|" + role + "|" + scope;
        }
    }

    /** The week-3 link rules (role, designation, UBO node in the graph, the deal in the counterparty's book). */
    LinkPlan planLink(Counterparty cp, Individual p, LinkRequest req) {
        String role = req.role() == null ? "" : req.role().strip().toUpperCase(Locale.ROOT);
        if (!ROLES.contains(role)) throw ApiException.badRequest("role must be one of " + HumanText.list(ROLES));
        Long counterpartyId = cp.getId();
        if (p.getIdIndex() == null) {
            throw ApiException.conflict("INDIVIDUAL_ANONYMISED: " + p.getReference() + " has been anonymised and cannot be linked");
        }
        String designation = blankToNull(req.designation());
        String nodeKey = blankToNull(req.uboNodeKey());
        String app = blankToNull(req.applicationRef());
        if (!"KEY_PERSON".equals(role) && designation != null) {
            throw ApiException.badRequest("a designation is given only for a KEY_PERSON");
        }
        if (!"UBO".equals(role) && nodeKey != null) throw ApiException.badRequest("uboNodeKey is given only for a UBO");
        if (!"GUARANTOR".equals(role) && app != null) {
            throw ApiException.badRequest("an applicationRef is given only for a GUARANTOR (the application guaranteed)");
        }
        switch (role) {
            case "UBO" -> {
                if (nodeKey == null) throw ApiException.badRequest("a UBO names a PERSON node of the UBO graph (uboNodeKey)");
                if (!tx.execute(s -> graphOf(counterpartyId).containsKey(nodeKey))) {
                    throw ApiException.conflict("INDIVIDUAL_UBO_NODE_NOT_IN_GRAPH: " + nodeKey + " is not a PERSON node of "
                            + cp.getReference() + "'s current UBO graph; resolve the structure first, nothing was linked");
                }
            }
            case "KEY_PERSON" -> {
                if (designation == null) throw ApiException.badRequest("a KEY_PERSON needs a designation (a PERSON_TYPE code)");
                designation = designation.toUpperCase(Locale.ROOT);
                if ("BENEFICIAL_OWNER".equals(designation)) {
                    throw ApiException.badRequest("BENEFICIAL_OWNER is not a KEY_PERSON designation: beneficial ownership "
                            + "is the UBO role, read from the UBO graph");
                }
                Set<String> codes = new LinkedHashSet<>();
                for (ConfigMasterClient.CodeValue v : config.codeValuesStrict("PERSON_TYPE")) {
                    if (v.code() != null) codes.add(v.code().strip().toUpperCase(Locale.ROOT));
                }
                if (!codes.contains(designation)) {
                    throw ApiException.badRequest("designation '" + designation + "' is not an active PERSON_TYPE code ("
                            + HumanText.list(new ArrayList<>(codes)) + ")");
                }
            }
            case "GUARANTOR" -> {
                if (app != null) {
                    DealClient.Book book = deals.forCounterparty(cp.getReference());
                    if (!book.available()) {
                        throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service could not be read, so "
                                + "application " + app + " cannot be shown to be a deal of " + cp.getReference()
                                + "; nothing was linked");
                    }
                    String a = app;
                    // the book's own spelling of the reference is what is stored, locked and indexed: a second link
                    // typed in another letter case is the SAME application (review F4)
                    app = book.deals().stream().map(DealClient.DealView::reference).filter(a::equalsIgnoreCase).findFirst()
                            .orElseThrow(() -> ApiException.conflict("INDIVIDUAL_APPLICATION_NOT_OF_COUNTERPARTY: " + a
                                    + " is not a deal of " + cp.getReference() + "; nothing was linked"));
                }
            }
            default -> {
            }
        }
        return new LinkPlan(role, designation, nodeKey, app, app == null ? IndividualRole.ALL : app);
    }

    /** Inside the caller's transaction, AFTER it holds the role lock: one active role per scope, then the role row. */
    IndividualRole saveLink(String who, Individual p, Counterparty cp, LinkPlan plan) {
        String role = plan.role();
        String d = plan.designation();
        String nodeKey = plan.uboNodeKey();
        String appRef = plan.applicationRef();
        if (!roles.findByIndividualIdAndCounterpartyIdAndRoleAndApplicationScopeAndEndedAtIsNull(p.getId(), cp.getId(),
                role, plan.scope()).isEmpty()) {
            throw ApiException.conflict("INDIVIDUAL_ROLE_ALREADY_ACTIVE: " + p.getReference() + " already holds an active "
                    + role + " role on " + cp.getReference() + (appRef == null ? "" : " for " + appRef)
                    + "; end it first, nothing was linked");
        }
        IndividualRole r = new IndividualRole();
        r.setIndividualId(p.getId());
        r.setIndividualRef(p.getReference());
        r.setCounterpartyId(cp.getId());
        r.setCounterpartyRef(cp.getReference());
        r.setRole(role);
        r.setDesignation(d);
        r.setUboNodeKey(nodeKey);
        r.setApplicationRef(appRef);
        r.setApplicationScope(plan.scope());
        r.setCreatedBy(who);
        r.setCreatedAt(Instant.now());
        IndividualRole out = roles.save(r);
        audit.human(who, "INDIVIDUAL_ROLE_LINKED", "Individual", p.getReference(),
                p.getReference() + " linked to " + cp.getReference() + " as " + role
                        + (d == null ? "" : " (" + d + ")") + (appRef == null ? "" : " for " + appRef),
                detail("roleId", out.getId(), "counterpartyRef", cp.getReference(), "role", role,
                        "designation", d, "uboNodeKey", nodeKey, "applicationRef", appRef));
        return out;
    }

    public Map<String, Object> endRole(Long counterpartyId, Long roleId, ReasonRequest req, String actor) {
        String who = requirePerson(actor, "ending a person's role");
        directory.require(who, ProtectedAction.INDIVIDUAL_MAINTAIN);
        String reason = req == null || req.reason() == null ? "" : req.reason().strip();
        if (reason.isEmpty()) throw ApiException.badRequest("a reason is required to end a role");
        IndividualRole first = roles.findById(roleId).filter(r -> r.getCounterpartyId().equals(counterpartyId))
                .orElseThrow(() -> ApiException.notFound("No role " + roleId + " on counterparty " + counterpartyId));
        IndividualRole saved = tx.execute(s -> {
            keyedLock.lock(ROLE, first.getIndividualId() + "|" + first.getCounterpartyId() + "|" + first.getRole() + "|"
                    + first.getApplicationScope());
            IndividualRole r = roles.findById(roleId).orElseThrow(() -> ApiException.notFound("No role " + roleId));
            if (!r.isActive()) {
                throw ApiException.conflict("INDIVIDUAL_ROLE_ENDED: role " + roleId + " was already ended by "
                        + r.getEndedBy() + " at " + r.getEndedAt());
            }
            r.setEndedBy(who);
            r.setEndedAt(Instant.now());
            r.setEndReason(reason);
            IndividualRole out = roles.save(r);
            audit.human(who, "INDIVIDUAL_ROLE_ENDED", "Individual", r.getIndividualRef(),
                    r.getIndividualRef() + "'s " + r.getRole() + " role on " + r.getCounterpartyRef() + " ended",
                    // the reason is kept on the role (encrypted at rest, read by a person, anonymised by G3); the
                    // trail — readable more widely and never erased — records only that one was given (d-privacy-6)
                    detail("roleId", r.getId(), "counterpartyRef", r.getCounterpartyRef(), "role", r.getRole(),
                            "reasonGiven", true));
            return out;
        });
        return tx.execute(s -> roleView(saved, null));
    }

    // ============================================================================================ the facts door

    /**
     * The DERIVED eligibility facts of a counterparty's linked people (SERVICE-only): per active role the reference,
     * role and designation, ages in whole years, the two ID booleans, nationality, the verified ID&amp;V state and the
     * UBO share — never a name, number or date of birth. An unstated fact is ABSENT, never 0 or false.
     */
    public Map<String, Object> eligibilityFacts(Long counterpartyId, String applicationRef, String asOfRaw,
                                                Integer tenorMonths, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: the eligibility-facts door names its caller");
        }
        String who = actor.strip();
        if (!factsCallers.contains(who)) {
            throw ApiException.forbiddenAutonomy(("'%s' may not read people's eligibility facts: the door is a SERVICE "
                    + "read reserved to %s").formatted(who, HumanText.sorted(factsCallers)));
        }
        PrincipalKind kind;
        try {
            kind = directory.principalKind(who);
        } catch (RuntimeException e) {
            kind = null;
        }
        if (kind != PrincipalKind.SERVICE) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal, not a SERVICE: the eligibility-facts "
                    + "door is a SERVICE read reserved to %s").formatted(who, kind == null ? "unresolved" : kind,
                    HumanText.sorted(factsCallers)));
        }
        LocalDate asOf = asOfRaw == null || asOfRaw.isBlank() ? LocalDate.now(ZoneOffset.UTC) : date(asOfRaw, "asOf");
        String app = blankToNull(applicationRef);
        BureauScoreReads bureau = bureauScoreReads(counterpartyId);
        return tx.execute(s -> {
            Counterparty cp = counterparty(counterpartyId);
            Map<String, UboNode> graph = graphOf(counterpartyId);
            List<Map<String, Object>> persons = new ArrayList<>();
            Map<Long, Individual> cache = new LinkedHashMap<>();
            Map<Long, Map<String, Object>> idv = new LinkedHashMap<>();
            for (IndividualRole r : roles.findByCounterpartyIdOrderByIdAsc(counterpartyId)) {
                if (!r.isActive()) continue;
                if (r.getApplicationRef() != null && (app == null || !r.getApplicationRef().equalsIgnoreCase(app))) continue;
                Individual p = cache.computeIfAbsent(r.getIndividualId(), id -> people.findById(id).orElse(null));
                if (p == null || p.getIdIndex() == null) continue;
                Map<String, Object> state = idv.computeIfAbsent(p.getId(),
                        id -> idvState(p, checks.findByIndividualIdOrderByIdDesc(id), dms::notServedBecause));
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("individualRef", p.getReference());
                row.put("role", r.getRole());
                row.put("designation", r.getDesignation());
                row.put("applicationRef", r.getApplicationRef());
                Map<String, Object> personFacts = facts(p, r, graph, state, asOf, tenorMonths);
                Object score = bureauScore(p, counterpartyId, bureau, asOf);
                if (score != null) personFacts.put("bureauScore", score);
                row.put("facts", personFacts);
                persons.add(row);
            }
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("counterpartyId", cp.getId());
            out.put("counterpartyRef", cp.getReference());
            out.put("applicationRef", app);
            out.put("asOf", asOf.toString());
            out.put("tenorMonths", tenorMonths);
            out.put("persons", persons);
            out.put("basis", "DERIVED");
            return out;
        });
    }

    /**
     * U4 lane e: what the derived {@code bureauScore} needs, read BEFORE the transaction and only when some person on the
     * counterparty has a bureau check: the policy's validity window and the ACTIVE consent records. Any read that fails
     * leaves the fact absent for everyone (null here), never a 0 and never a decline.
     */
    record BureauScoreReads(Integer validForDays, String purpose, List<com.helix.common.privacy.ConfigMasters.Rec> consents) {
    }

    private BureauScoreReads bureauScoreReads(Long counterpartyId) {
        if (bureauChecks == null) return null;
        Boolean any = tx.execute(s -> roles.findByCounterpartyIdOrderByIdAsc(counterpartyId).stream()
                .filter(IndividualRole::isActive)
                .anyMatch(r -> !bureauChecks.findByIndividualIdAndCounterpartyIdOrderByIdDesc(r.getIndividualId(),
                        counterpartyId).isEmpty()));
        if (!Boolean.TRUE.equals(any)) return null;
        IndividualIdentityPolicySchema.ConsumerBureau cb;
        try {
            cb = policy().consumerBureau();
        } catch (RuntimeException e) {
            return null;
        }
        if (cb == null) return null;
        com.helix.common.privacy.ConfigMasters.Read r = consentReader.listActive(com.helix.common.privacy.DataProtection.CONSENT);
        if (!r.ok()) return null;
        return new BureauScoreReads(cb.validForDays(), cb.consentPurpose(), r.records());
    }

    /**
     * The person's {@code bureauScore} on this counterparty, or null: their LATEST check there is FOUND with a SCORED
     * file stating a score, taken on the identity as it stands, within the policy's {@code validForDays} at {@code asOf},
     * and its pinned consent is still the ACTIVE, GIVEN record for the same person, purpose and counterparty.
     */
    private Object bureauScore(Individual p, Long counterpartyId, BureauScoreReads reads, LocalDate asOf) {
        if (reads == null) return null;
        List<IndividualBureauCheck> mine = bureauChecks.findByIndividualIdAndCounterpartyIdOrderByIdDesc(p.getId(), counterpartyId);
        if (mine.isEmpty()) return null;
        IndividualBureauCheck c = mine.get(0);
        if (!com.helix.common.ingest.ExternalData.FOUND.equals(c.getResultStatus()) || c.getFacts() == null) return null;
        if (!"SCORED".equals(String.valueOf(c.getFacts().get("fileStatus")))) return null;
        if (!(c.getFacts().get("score") instanceof Number score)) return null;
        String fp = currentFingerprint(p);
        if (fp == null || !fp.equals(c.getIdentityFingerprint())) return null;
        LocalDate taken = c.getRecordedAt().atZone(ZoneOffset.UTC).toLocalDate();
        if (asOf.isBefore(taken) || asOf.isAfter(taken.plusDays(reads.validForDays()))) return null;
        com.helix.common.privacy.ConfigMasters.Rec consent = reads.consents().stream()
                .filter(x -> c.getConsentKey() != null && c.getConsentKey().equals(x.recordKey())).findFirst().orElse(null);
        if (consent == null || consent.payload() == null) return null;
        Map<String, Object> cp = consent.payload();
        if (!"GIVEN".equals(com.helix.common.privacy.DataProtection.consentStatus(cp))) return null;
        if (!p.getReference().equals(String.valueOf(cp.get("subjectRef")).strip())) return null;
        if (!reads.purpose().equals(String.valueOf(cp.get("purpose")).strip())) return null;
        if (!c.getCounterpartyRef().equals(String.valueOf(cp.get("counterpartyRef")).strip())) return null;
        // U4 lane e: the LATEST consent record for the person, purpose and counterparty must be GIVEN too (a withdrawal
        // recorded under another key is not overlooked); the pinned-key test above stays (Decision 22).
        com.helix.common.privacy.ConfigMasters.Rec latest = IndividualBureauService.latestConsent(reads.consents(),
                p.getReference(), reads.purpose(), c.getCounterpartyRef(), java.time.Instant.now());
        if (latest == null || !"GIVEN".equals(com.helix.common.privacy.DataProtection.consentStatus(latest.payload()))) {
            return null;
        }
        return score;
    }

    static Map<String, Object> facts(Individual p, IndividualRole r, Map<String, UboNode> graph, Map<String, Object> idv,
                                     LocalDate asOf, Integer tenorMonths) {
        Map<String, Object> f = new LinkedHashMap<>();
        LocalDate dob = parseStored(p.getDateOfBirth());
        LocalDate exp = parseStored(p.getIdExpiry());
        LocalDate maturity = tenorMonths != null && tenorMonths > 0 ? asOf.plusMonths(tenorMonths) : null;
        if (dob != null && !dob.isAfter(asOf)) f.put("ageYears", Period.between(dob, asOf).getYears());
        if (dob != null && maturity != null && !dob.isAfter(maturity)) {
            f.put("ageAtMaturityYears", Period.between(dob, maturity).getYears());
        }
        if (exp != null) f.put("idExpired", asOf.isAfter(exp));
        if (exp != null && maturity != null) f.put("idValidAtMaturity", !maturity.isAfter(exp));
        if (p.getNationality() != null && COUNTRY.matcher(p.getNationality()).matches()) f.put("nationality", p.getNationality());
        String state = String.valueOf(idv.get("state"));
        if ("VERIFIED".equals(state)) f.put("idvVerified", true);
        else if ("REJECTED".equals(state) || "NO_MATCH".equals(state)) f.put("idvVerified", false);
        if ("UBO".equals(r.getRole()) && r.getUboNodeKey() != null && graph.get(r.getUboNodeKey()) != null) {
            f.put("sharePct", BigDecimal.valueOf(graph.get(r.getUboNodeKey()).getEffectiveOwnership()).movePointRight(2)
                    .setScale(6, RoundingMode.HALF_UP).stripTrailingZeros().doubleValue());
        }
        if ("KEY_PERSON".equals(r.getRole()) && r.getDesignation() != null) f.put("designation", r.getDesignation());
        return f;
    }

    // ============================================================================================ helpers

    static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.strip();
    }

    static Map<String, Object> detail(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) if (kv[i + 1] != null) m.put((String) kv[i], kv[i + 1]);
        return m;
    }
}
