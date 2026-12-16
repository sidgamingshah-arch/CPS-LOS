package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.notify.NotificationService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.client.UpstreamClient.MasterRecordDto;
import com.helix.decision.dto.CpDtos.CpBlocker;
import com.helix.decision.dto.CpDtos.CpConfigItem;
import com.helix.decision.dto.CpDtos.CpConfigResolution;
import com.helix.decision.dto.CpDtos.CpGateResult;
import com.helix.decision.entity.ConditionPrecedent;
import com.helix.decision.entity.Disbursement;
import com.helix.decision.repo.ConditionPrecedentRepository;
import com.helix.decision.repo.DisbursementRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Manages the per-facility CP register. The register is normally seeded at
 * sanction-time from {@code CP_MASTER} (templated items, jurisdiction-overridable);
 * custom items can be added on the deal. Items move through OPEN → CLEARED / WAIVED
 * / REJECTED / WITHDRAWN with named-human SoD on clear, waive, reject and withdraw.
 *
 * <p>The pre-disbursement gate (see {@link DisbursementService#authorize}) reads
 * this register: any mandatory item not CLEARED or WAIVED blocks the drawdown authorisation.</p>
 *
 * <h2>The template declares more than "mandatory", and this service now reads all of it</h2>
 * A {@code CP_MASTER} item declares four things about a condition, not one: whether it is
 * {@code mandatory}, whether the desk may amend it ({@code editable}), how evidence reaches it
 * ({@code populateMode} / the {@code prePopulate} toggle) and the authored target to clear it
 * ({@code targetDays}). Three of those used to be HARDCODED here — {@code editable = true},
 * {@code populateMode = NOT_APPLICABLE}, {@code targetDays = null} — while config-service's
 * authoring gate parsed and tallied the declared values off the very same items. One governed
 * record therefore carried two answers, and the control the configuration exists to impose
 * (<i>mandatory must not be removable, non-editable must not be amendable, enforced server-side</i>)
 * existed for no shipped record at all. {@link CpTemplateReader} reads the declared values;
 * {@link #amend} and {@link #withdraw} are where they become a server-side refusal rather than a
 * tally. See {@code scripts/e2e_cp_config.py} for the assertion that reconciles the two sides.
 */
@Service
public class ConditionPrecedentService {

    private static final Logger log = LoggerFactory.getLogger(ConditionPrecedentService.class);

    private final ConditionPrecedentRepository repo;
    private final DisbursementRepository disbursements;
    private final UpstreamClient upstream;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final NotificationService notifications;
    private final FacilityTypeResolver facilityTypes;

    public ConditionPrecedentService(ConditionPrecedentRepository repo, DisbursementRepository disbursements,
                                     UpstreamClient upstream, ActorDirectory roles, AuditService audit,
                                     NotificationService notifications,
                                     FacilityTypeResolver facilityTypes) {
        this.repo = repo;
        this.disbursements = disbursements;
        this.upstream = upstream;
        this.roles = roles;
        this.audit = audit;
        this.notifications = notifications;
        this.facilityTypes = facilityTypes;
    }

    /**
     * Nudges the desk about still-open mandatory CPs on every facility of a deal — one
     * notification per facility with open blockers. A pure read + enqueue (no CP mutation);
     * idempotent per (facility, open-count) so repeated sweeps don't spam.
     */
    @Transactional
    public int nudgeOpen(String applicationReference, String actor) {
        List<String> facilities = repo.findByApplicationReferenceOrderByIdAsc(applicationReference).stream()
                .map(ConditionPrecedent::getFacilityRef).distinct().toList();
        int nudged = 0;
        for (String facilityRef : facilities) {
            CpGateResult gate = gate(applicationReference, facilityRef);
            if (gate.blockers() == null || gate.blockers().isEmpty()) continue;
            String codes = gate.blockers().stream().map(CpBlocker::code).collect(java.util.stream.Collectors.joining(", "));
            try {
                notifications.enqueue(new NotificationService.Enqueue("CP_NUDGE", "CP_NUDGE",
                        "Application", applicationReference,
                        "cp:" + facilityRef + ":open:" + gate.mandatoryOpen(), null,
                        Map.of("borrower", applicationReference, "facilityRef", facilityRef,
                                "openCount", gate.mandatoryOpen(), "codes", codes), null), actor);
                nudged++;
            } catch (Exception e) {
                // notification failures never break the nudge sweep
            }
        }
        audit.engine("CP_NUDGE_SWEEP", "Application", applicationReference,
                "Nudged %d facility(ies) with open CPs".formatted(nudged), Map.of("nudged", nudged));
        return nudged;
    }

    // ============================================================ register seeding

    /**
     * Builds the CP register for every facility on the deal from {@code CP_MASTER}.
     * If the register already has rows for a facility, those are left alone (this
     * is idempotent — re-seeding after sanction won't duplicate).
     *
     * <p>Every axis the template declares is persisted as declared — see {@link CpTemplateReader}
     * for the grammar and the defaults, and for why nothing here invents a value. Conditions scoped
     * to counterparty types the deal's counterparty is not are not seeded: that is the
     * (facility type × counterparty type) keying the configuration exists to express, with facility
     * type resolving the record and the deal's own segment narrowing the screens inside it.</p>
     */
    @Transactional
    public List<ConditionPrecedent> seedFromMaster(String applicationReference, String actor) {
        DealEnvelopeDto env = upstream.envelope(applicationReference);
        if (env == null) {
            throw ApiException.notFound("No deal envelope for " + applicationReference);
        }
        String jurisdiction = env.jurisdiction();
        String counterpartyType = counterpartyType(env);
        // FAIL CLOSED on an unreadable configuration, BEFORE anything is written. The fail-soft
        // masters() answered [] on any config-service failure, and the loop below then stamped
        // CP_NO_TEMPLATE ("No CP_MASTER template declares a condition") for every facility of the
        // deal — a finding about the configuration recorded during an outage of the service that
        // holds it. An outage is now a 502 naming config-service: nothing seeded, nothing stamped,
        // and the seed can simply be re-run once the configuration is readable.
        List<MasterRecordDto> cpMasters = upstream.mastersStrict("CP_MASTER");
        List<ConditionPrecedent> seeded = new ArrayList<>();
        for (FacilityViewDto f : env.facilities() == null ? List.<FacilityViewDto>of() : env.facilities()) {
            List<ConditionPrecedent> existing = repo.findByApplicationReferenceAndFacilityRefOrderByIdAsc(
                    applicationReference, f.reference());
            if (!existing.isEmpty()) continue;
            MasterRecordDto pack = pickPack(cpMasters, f.facilityType(), jurisdiction);
            if (pack == null) {
                // Recorded, not skipped in silence. This facility now cannot be drawn (the gate
                // fails closed on an empty register) and NOTHING anywhere said why: the seed walked
                // past it without an event, so the trail showed a seeded deal with a facility that
                // was never considered. The gate's own blocker names the same cause.
                audit.engine("CP_NO_TEMPLATE", "Application", applicationReference,
                        "No CP_MASTER template declares a condition for facility %s (type %s) — "
                        .formatted(f.reference(), f.facilityType())
                        + "zero conditions precedent seeded, so drawdown stays blocked",
                        Map.of("facilityRef", f.reference(),
                                "facilityType", f.facilityType() == null ? "" : f.facilityType(),
                                "items", 0));
                continue;
            }
            List<CpTemplateReader.Item> declared = CpTemplateReader.read(pack.payload());
            int skippedForCounterparty = 0;
            int seededHere = 0;
            for (CpTemplateReader.Item item : declared) {
                if (!item.appliesTo(counterpartyType)) {
                    skippedForCounterparty++;
                    continue;
                }
                ConditionPrecedent cp = new ConditionPrecedent();
                cp.setApplicationReference(applicationReference);
                cp.setFacilityRef(f.reference());
                cp.setCode(item.code());
                cp.setTitle(item.title());
                cp.setDescription(item.description());
                cp.setMandatory(item.mandatory());
                // The three axes that used to be hardcoded here. Read, never assumed.
                cp.setEditable(item.editable());
                cp.setPopulateMode(item.populateMode());
                cp.setTargetDays(item.targetDays());
                cp.setScreenKey(item.screenKey());
                cp.setSectionKey(item.sectionKey());
                cp.setSource("TEMPLATE");
                seeded.add(repo.save(cp));
                seededHere++;
            }
            // THIS facility's count, not the running total. The summary used to quote seeded.size()
            // — the accumulator across every facility processed so far — so a two-facility deal
            // audited "seeded 12 CP(s) for facility F2" when it had seeded 5. A count in an
            // append-only trail is a claim; an inflated one is a false claim.
            audit.engine("CP_SEEDED", "Application", applicationReference,
                    "Seeded %d CP(s) for facility %s from CP_MASTER %s%s".formatted(
                            seededHere, f.reference(), pack.recordKey(),
                            skippedForCounterparty == 0 ? ""
                                    : " (%d not applicable to counterparty type %s)".formatted(
                                            skippedForCounterparty,
                                            counterpartyType == null ? "(unstated)" : counterpartyType)),
                    Map.of("facilityRef", f.reference(), "items", seededHere,
                            "masterKey", pack.recordKey(),
                            "declaredItems", declared.size(),
                            "notApplicableToCounterpartyType", skippedForCounterparty,
                            "counterpartyType", counterpartyType == null ? "" : counterpartyType));
        }
        return seeded;
    }

    /**
     * The counterparty-type axis of the CP configuration, taken from the deal envelope's
     * {@code segment}.
     *
     * <p>The platform's counterparty classification for configuration purposes IS
     * {@code CODE_VALUE/SEGMENT} (MID_CORPORATE / LARGE_CORPORATE / SME / PROJECT_FINANCE /
     * TRADE_FINANCE / FINANCIAL_INSTITUTION, plus whatever the CAM-format packs append): it already
     * selects the scoring model, the financial template and the borrower-profile policy. Reading it
     * off the envelope the seeding already fetches keeps this a zero-extra-hop resolution and, more
     * importantly, keeps the axis the SAME value the rest of the platform configures by.
     * {@code Counterparty.recordType} (PROSPECT/OBLIGOR) and {@code borrowerType} (NTB/ETB) are
     * lifecycle facts, not counterparty classifications, and are deliberately not used here.</p>
     *
     * <p>Null when the envelope states no segment. An unscoped screen still applies — that is what
     * every flat template is — while a SCOPED screen does not, because "this screen is for SMEs" and
     * "we do not know what this counterparty is" cannot combine into a match without guessing.</p>
     */
    private static String counterpartyType(DealEnvelopeDto env) {
        String segment = env == null ? null : env.segment();
        return (segment == null || segment.isBlank()) ? null : segment.trim().toUpperCase(Locale.ROOT);
    }

    /**
     * Picks the most-specific CP_MASTER record for the facility. Master rows are
     * keyed by {@code recordKey=<facilityType>} plus an optional {@code jurisdiction}
     * column; a row with a matching jurisdiction wins over the default (null
     * jurisdiction) row.
     */
    private MasterRecordDto pickPack(List<MasterRecordDto> masters, String facilityType, String jurisdiction) {
        if (facilityType == null || masters == null) return null;
        // LITERAL_THEN_CANONICAL (FacilityTypeResolver) over the recordKey. Template resolution used
        // to be an exact match only, so a facility typed LC found no CP_MASTER row keyed
        // LETTER_OF_CREDIT and seeded ZERO conditions precedent — and the pre-disbursement gate
        // fails closed on an empty register, so the miss surfaced as an unsatisfiable gate rather
        // than as an error. The jurisdiction override still resolves WITHIN a key, so an authored
        // literal row (even the jurisdiction-agnostic default) still beats the canonical fallback.
        // A CAM format keeps its own template and never falls through to a product's.
        return facilityTypes.resolve(facilityType, key -> pickForKey(masters, key, jurisdiction));
    }

    /**
     * Most-specific CP_MASTER row for ONE exact recordKey: jurisdiction override over default.
     *
     * <p>A row that declares NO usable condition is not a hit. That is the content test
     * {@code LITERAL_THEN_CANONICAL} requires and "a record exists" is not: an EMPTY template keyed
     * by an alias used to shadow a POPULATED template keyed by its canonical type, seeding zero
     * conditions precedent on a gate that fails closed — an unsatisfiable drawdown presented as a
     * satisfied lookup. An alias never shadows an authored literal, and an empty payload is not an
     * authored literal. The test is on CONTENT, not on this deal's counterparty: a template that
     * declares conditions none of which apply to this counterparty type is still a hit, and its
     * register is legitimately empty — falling through to another product's template there would be
     * the shadowing bug wearing the fix's clothes.</p>
     */
    private static MasterRecordDto pickForKey(List<MasterRecordDto> masters, String key,
                                              String jurisdiction) {
        MasterRecordDto override = null;
        MasterRecordDto def = null;
        for (MasterRecordDto m : masters) {
            if (!key.equals(m.recordKey())) continue;
            if (!CpTemplateReader.declaresAnyCondition(m.payload())) continue;
            String j = m.jurisdiction();
            if (jurisdiction != null && jurisdiction.equals(j)) override = m;
            else if (j == null || j.isBlank()) def = m;
        }
        return override != null ? override : def;
    }

    // ============================================================ resolved configuration

    /**
     * The CP configuration a facility's register was (or would be) seeded from, with the resolution
     * trace: which {@code CP_MASTER} record won, whether it won as the authored LITERAL or through
     * the canonical fallback, which jurisdiction row, and which counterparty type narrowed it.
     *
     * <p>This is the read that lets a reviewer see WHY a register holds what it holds. A register
     * that silently differs from the template a screen displays is the two-answers defect again,
     * one layer up, so the trace is part of the answer rather than a log line.</p>
     *
     * <p>An unreadable {@code CP_MASTER} is a {@code 502} naming config-service, never resolution
     * {@code NONE}: "no template declares a condition for this facility type" is a statement about
     * the configuration, and during an outage nobody has read the configuration.</p>
     */
    @Transactional(readOnly = true)
    public CpConfigResolution configFor(String applicationReference, String facilityRef) {
        DealEnvelopeDto env = upstream.envelope(applicationReference);
        if (env == null) {
            throw ApiException.notFound("No deal envelope for " + applicationReference);
        }
        return resolve(applicationReference, env, facilityRef, upstream.mastersStrict("CP_MASTER"));
    }

    /** The resolution itself, over an envelope and a CP_MASTER list the caller has already read. */
    private CpConfigResolution resolve(String applicationReference, DealEnvelopeDto env,
                                       String facilityRef, List<MasterRecordDto> cpMasters) {
        FacilityViewDto facility = null;
        for (FacilityViewDto f : env.facilities() == null ? List.<FacilityViewDto>of() : env.facilities()) {
            if (f.reference() != null && f.reference().equals(facilityRef)) facility = f;
        }
        if (facility == null) {
            throw ApiException.notFound("No facility " + facilityRef + " on " + applicationReference);
        }
        String counterpartyType = counterpartyType(env);
        MasterRecordDto pack = pickPack(cpMasters, facility.facilityType(), env.jurisdiction());
        if (pack == null) {
            return new CpConfigResolution(facilityRef, facility.facilityType(), counterpartyType,
                    env.jurisdiction(), null, null, "NONE", "EMPTY", 0, 0, List.of());
        }
        List<CpTemplateReader.Item> declared = CpTemplateReader.read(pack.payload());
        List<CpConfigItem> applicable = new ArrayList<>();
        for (CpTemplateReader.Item it : declared) {
            if (!it.appliesTo(counterpartyType)) continue;
            applicable.add(new CpConfigItem(it.screenKey(), it.sectionKey(), it.counterpartyTypes(),
                    it.code(), it.title(), it.description(), it.mandatory(), it.editable(),
                    it.populateMode(), it.targetDays()));
        }
        // How the record was reached. The resolver returns the record, not the key it matched on,
        // so the branch is recovered by comparing the winning recordKey with the facility's own
        // type — which is exactly the question ("did an alias have to be followed?").
        String how = pack.recordKey() != null && pack.recordKey().equalsIgnoreCase(facility.facilityType())
                ? "LITERAL" : "CANONICAL";
        String shape = pack.payload() != null && pack.payload().get("screens") != null
                ? "STRUCTURED" : "FLAT";
        return new CpConfigResolution(facilityRef, facility.facilityType(), counterpartyType,
                env.jurisdiction(), pack.recordKey(), pack.jurisdiction(), how, shape,
                declared.size(), applicable.size(), List.copyOf(applicable));
    }

    // ============================================================ conditions of sanction

    /**
     * Materialises the structured conditions of sanction captured on an APPROVE /
     * CONDITIONAL_APPROVE decision into the CP register (source {@code SANCTION}) so the
     * existing pre-disbursement gate enforces them. Each spec pins to its {@code facilityRef};
     * a blank facilityRef fans the condition out across every facility on the deal.
     *
     * <p>Idempotent per (facilityRef, code, source=SANCTION) so a re-decide / retry never
     * duplicates. Resilient: if the deal envelope is unreachable AND a spec carries no
     * explicit facilityRef, the condition is NOT dropped silently — it is recorded on a
     * {@code SANCTION_CP_MATERIALIZATION_DEFERRED} audit event (with its code/title in the
     * payload) for manual re-add, and the decision itself is never failed.</p>
     */
    @Transactional
    public List<ConditionPrecedent> materializeFromDecision(String applicationReference,
                                                            List<com.helix.decision.dto.Dtos.ConditionSpec> specs,
                                                            String actor) {
        if (specs == null || specs.isEmpty()) return List.of();
        DealEnvelopeDto env = upstream.envelopeOrNull(applicationReference);
        List<String> dealFacilities = new ArrayList<>();
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) dealFacilities.add(f.reference());
        }
        List<ConditionPrecedent> created = new ArrayList<>();
        List<Map<String, Object>> deferred = new ArrayList<>();
        int n = 0;
        for (com.helix.decision.dto.Dtos.ConditionSpec spec : specs) {
            n++;
            String code = spec.code() == null || spec.code().isBlank() ? "COS-" + n : spec.code();
            String title = spec.title() == null || spec.title().isBlank() ? "Condition of sanction" : spec.title();
            boolean mandatory = spec.mandatory() == null || spec.mandatory();
            List<String> targets;
            if (spec.facilityRef() != null && !spec.facilityRef().isBlank()) {
                targets = List.of(spec.facilityRef());
            } else if (!dealFacilities.isEmpty()) {
                targets = dealFacilities;   // fan out to every facility
            } else {
                deferred.add(Map.of("code", code, "title", title, "mandatory", mandatory));
                continue;
            }
            for (String facRef : targets) {
                boolean exists = repo.findByApplicationReferenceAndFacilityRefOrderByIdAsc(applicationReference, facRef)
                        .stream().anyMatch(cp -> "SANCTION".equals(cp.getSource()) && code.equalsIgnoreCase(cp.getCode()));
                if (exists) continue;   // idempotent
                ConditionPrecedent cp = new ConditionPrecedent();
                cp.setApplicationReference(applicationReference);
                cp.setFacilityRef(facRef);
                cp.setCode(code);
                cp.setTitle(title);
                cp.setDescription(spec.description());
                cp.setMandatory(mandatory);
                cp.setSource("SANCTION");
                created.add(repo.save(cp));
            }
        }
        if (!created.isEmpty()) {
            audit.engine("SANCTION_CP_MATERIALIZED", "Application", applicationReference,
                    "Materialised %d condition(s) of sanction into the CP register".formatted(created.size()),
                    Map.of("count", created.size(),
                            "codes", created.stream().map(ConditionPrecedent::getCode).distinct().toList()));
        }
        if (!deferred.isEmpty()) {
            audit.engine("SANCTION_CP_MATERIALIZATION_DEFERRED", "Application", applicationReference,
                    "Deferred %d condition(s): deal envelope unavailable and no explicit facilityRef — re-add via /cps"
                            .formatted(deferred.size()),
                    Map.of("deferred", deferred));
        }
        return created;
    }

    // ============================================================ register operations

    /**
     * Adds a condition on the deal itself. A custom condition is {@code editable} by construction —
     * a named human authored it on this deal, so the same desk may reword it — and records WHO
     * added it, which is what gives {@link #withdraw} a maker to hold its checker against.
     */
    @Transactional
    public ConditionPrecedent addCustom(String applicationReference, String facilityRef, String code,
                                        String title, String description, boolean mandatory,
                                        Integer targetDays, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named human actor (X-Actor header) is required to add a condition precedent");
        }
        if (targetDays != null && targetDays < 0) {
            throw ApiException.badRequest("targetDays must not be negative (got " + targetDays + ")");
        }
        // A MANDATORY condition blocks drawdown, and once on the register it cannot be withdrawn —
        // only cleared with evidence (CP_CLEAR) or waived with a reason (CP_WAIVE). So imposing one
        // was the single unprivileged act on a register whose every exit is privileged: any actor
        // string could add a drawdown blocker that then needed CAD evidence or a credit-committee
        // waiver to lift. The rule is now symmetric — the authority that may LIFT a mandatory
        // blocker is the authority that may IMPOSE one.
        //
        // Deliberately scoped to mandatory. An advisory custom condition blocks nothing (the
        // drawdown gate skips !isMandatory()), so gating it would refuse a harmless act for no
        // governance — over-correcting into the mirror of the defect.
        if (mandatory) {
            roles.require(actor, ProtectedAction.CP_WAIVE);
        }
        ConditionPrecedent cp = new ConditionPrecedent();
        cp.setApplicationReference(applicationReference);
        cp.setFacilityRef(facilityRef);
        cp.setCode(code == null || code.isBlank() ? "CUSTOM-" + System.currentTimeMillis() : code);
        cp.setTitle(title);
        cp.setDescription(description);
        cp.setMandatory(mandatory);
        cp.setEditable(true);
        cp.setPopulateMode(CpTemplateReader.DEFAULT_POPULATE_MODE);
        cp.setTargetDays(targetDays);
        cp.setSource("CUSTOM");
        cp.setAddedBy(actor);
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_ADDED", "ConditionPrecedent", String.valueOf(saved.getId()),
                "Added CP " + cp.getCode() + " on " + facilityRef,
                Map.of("facilityRef", facilityRef, "mandatory", mandatory,
                        "targetDays", targetDays == null ? "" : targetDays));
        return saved;
    }

    /**
     * Amends an OPEN condition's wording or target. <b>Refused 403 when the template declared
     * {@code editable=false}</b> — this is the server-side half of "non-editable must not be
     * amendable", the control the configuration existed to add and which did not exist while the
     * seeding path hardcoded every templated condition to editable.
     *
     * <p>{@code mandatory} is not amendable through this path at all (there is no field for it):
     * the mandatory axis is configuration, and a desk that could flip it would be removing the
     * drawdown control by renaming it rather than by passing {@link #withdraw}'s gate.</p>
     */
    @Transactional
    public ConditionPrecedent amend(Long id, String title, String description, Integer targetDays,
                                    String note, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named human actor (X-Actor header) is required to amend a condition precedent");
        }
        roles.require(actor, ProtectedAction.CP_CLEAR);
        ConditionPrecedent cp = get(id);
        if (!"OPEN".equals(cp.getStatus())) {
            throw ApiException.conflict("CP is " + cp.getStatus()
                    + " — amending a condition that has already been decided would rewrite the "
                    + "evidence the decision was taken on");
        }
        if (!cp.isEditable()) {
            throw ApiException.forbiddenAutonomy(
                    "CP " + cp.getCode() + " is declared non-editable by its CP_MASTER template "
                    + "(editable=false), so its wording and target are the control and may not be "
                    + "amended on the deal. Amend the template through maker-checker instead.");
        }
        if (title != null && title.isBlank()) {
            throw ApiException.badRequest("A condition's title cannot be amended to blank");
        }
        if (targetDays != null && targetDays < 0) {
            throw ApiException.badRequest("targetDays must not be negative (got " + targetDays + ")");
        }
        if (title == null && description == null && targetDays == null) {
            throw ApiException.badRequest(
                    "Nothing to amend: supply at least one of title, description or targetDays");
        }
        Map<String, Object> changed = new LinkedHashMap<>();
        if (title != null) {
            changed.put("title", title);
            cp.setTitle(title);
        }
        if (description != null) {
            changed.put("description", description);
            cp.setDescription(description);
        }
        if (targetDays != null) {
            changed.put("targetDays", targetDays);
            cp.setTargetDays(targetDays);
        }
        cp.setAmendedBy(actor);
        cp.setAmendedNote(note);
        cp.setAmendedAt(Instant.now());
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_AMENDED", "ConditionPrecedent", String.valueOf(id),
                "Amended CP " + cp.getCode() + " (" + String.join(", ", changed.keySet()) + ")"
                        + (note == null ? "" : " — " + note),
                Map.of("facilityRef", cp.getFacilityRef(), "fields", List.copyOf(changed.keySet()),
                        "changed", changed, "editable", true));
        return saved;
    }

    /**
     * Removes a condition from the register. The other server-side half of the configuration
     * control, and the stricter one:
     * <ul>
     *   <li><b>A mandatory condition is never withdrawable</b> (403). A register whose mandatory
     *       conditions can be deleted is not a pre-disbursement gate. The ways past a mandatory
     *       condition are clearing it with evidence or waiving it with a named committee reason —
     *       both of which leave a row behind that says what happened.</li>
     *   <li><b>A non-editable condition is never withdrawable</b> (403) even when it is advisory:
     *       removal is strictly more than amendment, so a template that forbids the lesser act
     *       forbids the greater one.</li>
     *   <li><b>Maker ≠ checker, on two independent grounds</b> — the withdrawer may not be the human
     *       who added the condition, and may not be the requester of an in-flight drawdown on the
     *       facility (the same reasoning {@link #waive} applies: the person asking for the money
     *       cannot dissolve their own evidence gate, and deletion dissolves it more completely than
     *       a waiver does).</li>
     * </ul>
     */
    @Transactional
    public ConditionPrecedent withdraw(Long id, String reason, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named human actor (X-Actor header) is required to withdraw a condition precedent");
        }
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("A written reason is required to withdraw a condition precedent");
        }
        roles.require(actor, ProtectedAction.CP_WAIVE);
        ConditionPrecedent cp = get(id);
        if (!"OPEN".equals(cp.getStatus())) {
            throw ApiException.conflict("CP is " + cp.getStatus());
        }
        if (cp.isMandatory()) {
            throw ApiException.forbiddenAutonomy(
                    "CP " + cp.getCode() + " is mandatory and must not be removable from the "
                    + "register — clear it with evidence or waive it with a reason, both of which "
                    + "leave a decided row behind. Withdrawal is for advisory conditions only.");
        }
        if (!cp.isEditable()) {
            throw ApiException.forbiddenAutonomy(
                    "CP " + cp.getCode() + " is declared non-editable by its CP_MASTER template, so "
                    + "it may not be removed on the deal — removal is more than amendment.");
        }
        if (cp.getAddedBy() != null && actor.equals(cp.getAddedBy())) {
            throw ApiException.forbiddenAutonomy(
                    "CP withdrawal must differ from the human who added CP " + cp.getCode()
                    + " (" + cp.getAddedBy() + ") — maker and checker must differ");
        }
        for (Disbursement d : disbursements.findByApplicationReferenceAndFacilityRefOrderByDrawdownNoAsc(
                cp.getApplicationReference(), cp.getFacilityRef())) {
            boolean inFlight = "DRAFT".equals(d.getStatus()) || "AUTHORIZED".equals(d.getStatus());
            if (inFlight && actor.equals(d.getRequestedBy())) {
                throw ApiException.forbiddenAutonomy(
                        "CP withdrawal must differ from the requester of in-flight drawdown #"
                        + d.getDrawdownNo() + " on " + cp.getFacilityRef()
                        + " — a drawdown requester cannot delete their own conditions precedent");
            }
        }
        cp.setStatus("WITHDRAWN");
        cp.setWithdrawnBy(actor);
        cp.setWithdrawnReason(reason);
        cp.setWithdrawnAt(Instant.now());
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_WITHDRAWN", "ConditionPrecedent", String.valueOf(id),
                "Withdrew advisory CP " + cp.getCode() + " — " + reason,
                Map.of("facilityRef", cp.getFacilityRef(), "reason", reason,
                        "mandatory", false, "editable", true));
        return saved;
    }

    @Transactional
    public ConditionPrecedent clear(Long id, String evidenceRef, String note, String actor) {
        // Named-human requirement stated explicitly, as on every other transition of this register.
        // A blank actor was already refused — rolesFor("") is the empty set, so the role gate denies
        // it — but with the role message, which says the actor lacks a role rather than that there
        // is no actor. Five transitions answering one question four different ways is how a control
        // comes to exist on some of them.
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named human actor (X-Actor header) is required to clear a condition precedent");
        }
        roles.require(actor, ProtectedAction.CP_CLEAR);
        ConditionPrecedent cp = get(id);
        if (!"OPEN".equals(cp.getStatus())) {
            throw ApiException.conflict("CP is " + cp.getStatus());
        }
        cp.setStatus("CLEARED");
        cp.setClearedBy(actor);
        cp.setClearedAt(Instant.now());
        cp.setEvidenceRef(evidenceRef);
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_CLEARED", "ConditionPrecedent", String.valueOf(id),
                "Cleared CP " + cp.getCode() + (note == null ? "" : " — " + note),
                Map.of("facilityRef", cp.getFacilityRef(), "evidenceRef", evidenceRef == null ? "" : evidenceRef));
        return saved;
    }

    /**
     * Waives a mandatory-or-optional CP. SoD: the waiver must not be the requester
     * of any in-flight (DRAFT / AUTHORIZED) drawdown on this facility — otherwise
     * the person asking for the money could dissolve their own evidence gate.
     */
    @Transactional
    public ConditionPrecedent waive(Long id, String reason, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor (X-Actor header) is required to waive a CP");
        }
        roles.require(actor, ProtectedAction.CP_WAIVE);
        ConditionPrecedent cp = get(id);
        if (!"OPEN".equals(cp.getStatus())) {
            throw ApiException.conflict("CP is " + cp.getStatus());
        }
        for (Disbursement d : disbursements.findByApplicationReferenceAndFacilityRefOrderByDrawdownNoAsc(
                cp.getApplicationReference(), cp.getFacilityRef())) {
            boolean inFlight = "DRAFT".equals(d.getStatus()) || "AUTHORIZED".equals(d.getStatus());
            if (inFlight && actor.equals(d.getRequestedBy())) {
                throw ApiException.forbiddenAutonomy(
                        "CP waiver must differ from the requester of in-flight drawdown #"
                        + d.getDrawdownNo() + " on " + cp.getFacilityRef()
                        + " — a drawdown requester cannot waive their own conditions precedent");
            }
        }
        cp.setStatus("WAIVED");
        cp.setWaivedBy(actor);
        cp.setWaivedReason(reason);
        cp.setWaivedAt(Instant.now());
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_WAIVED", "ConditionPrecedent", String.valueOf(id),
                "Waived CP " + cp.getCode() + " — " + reason,
                Map.of("facilityRef", cp.getFacilityRef(), "reason", reason));
        return saved;
    }

    /**
     * Records that a condition FAILED. A hard stop on the facility's drawdown, so it is the
     * conservative direction — but it was also the one transition on this register with no named
     * actor requirement and no role gate at all, while {@link #clear} required {@code CP_CLEAR} and
     * {@link #waive} required {@code CP_WAIVE} plus SoD. A control that exists on three of four
     * transitions is the same defect class as a configuration axis honoured on one of two sides:
     * partial, and therefore absent where it matters. The gate is {@code CP_CLEAR} — the desk that
     * assesses CP evidence is the desk that records evidence failing to arrive — and the actor is
     * required, so the audit row names a human rather than an empty string.
     */
    @Transactional
    public ConditionPrecedent reject(Long id, String reason, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named human actor (X-Actor header) is required to reject a condition precedent");
        }
        roles.require(actor, ProtectedAction.CP_CLEAR);
        ConditionPrecedent cp = get(id);
        if (!"OPEN".equals(cp.getStatus())) {
            throw ApiException.conflict("CP is " + cp.getStatus());
        }
        cp.setStatus("REJECTED");
        cp.setRejectedBy(actor);
        cp.setRejectedReason(reason);
        cp.setRejectedAt(Instant.now());
        ConditionPrecedent saved = repo.save(cp);
        audit.human(actor, "CP_REJECTED", "ConditionPrecedent", String.valueOf(id),
                "Rejected CP " + cp.getCode() + " — " + reason,
                Map.of("facilityRef", cp.getFacilityRef(), "reason", reason));
        return saved;
    }

    @Transactional(readOnly = true)
    public ConditionPrecedent get(Long id) {
        return repo.findById(id).orElseThrow(() -> ApiException.notFound("No CP: " + id));
    }

    @Transactional(readOnly = true)
    public List<ConditionPrecedent> register(String applicationReference) {
        return repo.findByApplicationReferenceOrderByIdAsc(applicationReference);
    }

    @Transactional(readOnly = true)
    public List<ConditionPrecedent> registerForFacility(String applicationReference, String facilityRef) {
        return repo.findByApplicationReferenceAndFacilityRefOrderByIdAsc(applicationReference, facilityRef);
    }

    // ============================================================ pre-disbursement gate

    /**
     * Computes whether the facility can draw down: counts mandatory CPs and surfaces
     * the OPEN ones as a {@code blockers} list. Used by both the disbursement gate
     * and the UI to render a clear "X of N CPs cleared" status before the user even
     * tries to authorize.
     */
    @Transactional(readOnly = true)
    public CpGateResult gate(String applicationReference, String facilityRef) {
        List<ConditionPrecedent> all = repo.findByApplicationReferenceAndFacilityRefOrderByIdAsc(
                applicationReference, facilityRef);
        int mandatoryTotal = 0, mandatoryOpen = 0;
        List<CpBlocker> blockers = new ArrayList<>();
        for (ConditionPrecedent cp : all) {
            if (!cp.isMandatory()) continue;
            mandatoryTotal++;
            // Stated as the SATISFIED set rather than as the blocking set, deliberately. The
            // previous formulation enumerated the blocking statuses (OPEN, then REJECTED), so every
            // status added later defaulted to "does not block" — a bypass that arrives by omission.
            // CLEARED and WAIVED are the only two ways a mandatory condition is satisfied; anything
            // else, including a status this build has never heard of, blocks. Behaviour on the four
            // statuses that existed before is byte-identical.
            String status = cp.getStatus();
            if ("CLEARED".equals(status) || "WAIVED".equals(status)) continue;
            mandatoryOpen++;
            if ("OPEN".equals(status)) {
                blockers.add(new CpBlocker(cp.getCode(), cp.getTitle(), cp.getDescription()));
            } else if ("REJECTED".equals(status)) {
                // REJECTED still blocks (the condition failed), but it is not a "blocker that can be
                // cleared by collecting evidence" — it is a hard stop on this facility's drawdown.
                blockers.add(new CpBlocker(cp.getCode(),
                        "REJECTED: " + cp.getTitle(),
                        cp.getRejectedReason() == null ? cp.getDescription() : cp.getRejectedReason()));
            } else {
                blockers.add(new CpBlocker(cp.getCode(), status + ": " + cp.getTitle(),
                        "A mandatory condition in state " + status + " is neither cleared nor "
                        + "waived, so the pre-disbursement gate cannot be evidenced."));
            }
        }
        // FAIL CLOSED on an UNSEEDED register. `mandatoryOpen == 0` is also trivially true when no
        // CP rows exist at all, which turned a missing CP_MASTER template into drawdown
        // authorisation: CP_MASTER is keyed LC / BG / OVERDRAFT / PROJECT_FINANCE / TERM_LOAN /
        // WORKING_CAPITAL, while the FACILITY_TYPE code list offers LETTER_OF_CREDIT /
        // BANK_GUARANTEE / CASH_CREDIT / REVOLVING_CREDIT / PROJECT_LOAN / GUARANTEE / TRADE_LINE.
        // Only 2 of the 9 offered types resolved a template, so the other 7 seeded ZERO conditions
        // and then passed this gate — a control bypass, not a cosmetic gap. An empty register now
        // blocks and says why; a register that WAS seeded and legitimately carries no mandatory
        // condition still authorises (mandatoryTotal == 0 with rows present is a real answer,
        // an empty register is the absence of one).
        boolean seeded = !all.isEmpty();
        boolean canDrawdown = seeded && mandatoryOpen == 0;
        if (!seeded) {
            blockers.add(emptyRegisterBlocker(applicationReference, facilityRef));
        }
        return new CpGateResult(facilityRef, canDrawdown, mandatoryOpen, mandatoryTotal, blockers);
    }

    /**
     * Why this facility's register is empty, said truthfully.
     *
     * <p>An empty register blocks drawdown either way — that is deliberate, and it is not what this
     * method decides. What it decides is the REASON, and there are three different ones:
     * <ul>
     *   <li><b>Never seeded.</b> A template resolves and declares conditions that apply to this
     *       deal's counterparty type, and the register is empty because nobody ran the seed. "Seed
     *       the register" is the remedy, and it works.</li>
     *   <li><b>Seeded, and legitimately empty.</b> The template declares conditions, none of which
     *       apply to this counterparty type — the (facility type × counterparty type) keying working
     *       exactly as authored. Re-seeding produces zero again, forever, so telling the desk to
     *       seed is a remedy that cannot be followed; the fix is an authoring one.</li>
     *   <li><b>No template at all.</b> Nothing to seed from. The remedy is to author a CP_MASTER
     *       record for the facility type, which is a different act by a different person.</li>
     * </ul>
     * The seed already knew the difference and recorded it (CP_SEEDED quotes declaredItems and
     * notApplicableToCounterpartyType, CP_NO_TEMPLATE says there was nothing to read); the gate was
     * the one reader that collapsed all three into "seed the register from the CP_MASTER template",
     * which for two of the three is factually false about the shape in front of it.
     *
     * <p>Resolution needs the deal envelope and the master list, so it is attempted ONLY on the
     * empty-register path and never on the normal one, and a failure to reach either never turns a
     * gate READ into an upstream error. The two failures are NOT treated alike, though. An
     * unreadable {@code CP_MASTER} is its own fourth reason, {@code CONFIG_UNAVAILABLE}: classifying
     * "which kind of empty" IS reading the configuration, so during a config-service outage every
     * one of the three answers above would be a guess — and "no template" is the guess that sends a
     * desk to author a template that already exists. A failure to read the deal envelope (or to
     * resolve the facility on it) keeps the generic unseeded reason, as before.</p>
     */
    private CpBlocker emptyRegisterBlocker(String applicationReference, String facilityRef) {
        DealEnvelopeDto env;
        try {
            env = upstream.envelope(applicationReference);
        } catch (RuntimeException e) {
            log.warn("CP gate could not read the deal envelope for {}/{} ({}); reporting the generic "
                    + "unseeded reason", applicationReference, facilityRef, e.toString());
            return notSeededBlocker();
        }
        if (env == null) {
            return notSeededBlocker();
        }
        List<MasterRecordDto> cpMasters;
        try {
            cpMasters = upstream.mastersStrict("CP_MASTER");
        } catch (RuntimeException e) {
            log.warn("CP gate could not read CP_MASTER for {}/{} ({}); reporting CONFIG_UNAVAILABLE",
                    applicationReference, facilityRef, e.toString());
            return configUnavailableBlocker();
        }
        CpConfigResolution r;
        try {
            r = resolve(applicationReference, env, facilityRef, cpMasters);
        } catch (RuntimeException e) {
            log.warn("CP gate could not resolve the template for {}/{} ({}); reporting the generic "
                    + "unseeded reason", applicationReference, facilityRef, e.toString());
            return notSeededBlocker();
        }
        if ("NONE".equals(r.resolution())) {
            return new CpBlocker("CP_NO_TEMPLATE_FOR_FACILITY_TYPE",
                    "No CP_MASTER template for facility type " + r.facilityType(),
                    "No CP_MASTER record declares a single condition for facility type "
                    + r.facilityType() + ", so there is nothing to seed and the pre-disbursement "
                    + "gate cannot be evidenced. Author a CP_MASTER record keyed " + r.facilityType()
                    + " (or its canonical type) through maker-checker, then seed the register — "
                    + "re-running the seed against the templates that exist today would seed zero "
                    + "again.");
        }
        if (r.declaredItems() > 0 && r.applicableItems() == 0) {
            return new CpBlocker("CP_TEMPLATE_DECLARES_NOTHING_FOR_COUNTERPARTY_TYPE",
                    "CP_MASTER " + r.resolvedRecordKey() + " declares no condition for counterparty "
                    + "type " + (r.counterpartyType() == null ? "(unstated)" : r.counterpartyType()),
                    "CP_MASTER " + r.resolvedRecordKey() + " declares " + r.declaredItems()
                    + " condition(s), none of which applies to counterparty type "
                    + (r.counterpartyType() == null
                            ? "(unstated on this deal — a SCOPED screen cannot apply to a deal whose "
                              + "segment is unknown)"
                            : r.counterpartyType())
                    + ", so this register is empty as authored and re-seeding would seed zero again. "
                    + "Amend the template through maker-checker — declare the condition unscoped, or "
                    + "add a screen scoped to this counterparty type — or record the deal's segment, "
                    + "and then seed.");
        }
        return notSeededBlocker();
    }

    /**
     * The configuration that would say which kind of empty this is could not be read. Drawdown stays
     * blocked (the register is empty either way); the remedy is to restore config-service and look
     * again, not to author or seed anything on the strength of an answer nobody read.
     */
    private static CpBlocker configUnavailableBlocker() {
        return new CpBlocker("CONFIG_UNAVAILABLE",
                "CP configuration unavailable (config-service unreachable)",
                "This facility's condition-precedent register is empty, and the CP_MASTER "
                + "configuration that would say why could not be read from config-service, so the "
                + "pre-disbursement gate cannot be evidenced and the cause cannot be stated. This is "
                + "not a finding that no template exists: restore config-service, then re-check the "
                + "gate or seed the register.");
    }

    /** The register really has not been seeded, and seeding it really is the remedy. */
    private static CpBlocker notSeededBlocker() {
        return new CpBlocker("CP_REGISTER_NOT_SEEDED",
                "Condition-precedent register not seeded",
                "No conditions precedent exist for this facility, so the pre-disbursement gate "
                + "cannot be evidenced. Seed the register from the CP_MASTER template for this "
                + "facility type before authorising drawdown.");
    }
}
