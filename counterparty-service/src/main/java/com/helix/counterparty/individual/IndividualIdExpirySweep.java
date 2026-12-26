package com.helix.counterparty.individual;

import com.helix.common.individual.IndividualIdentityPolicySchema;
import com.helix.common.notify.LifecycleNotice;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import com.helix.common.util.BlindIndex;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.client.ConfigMasterClient;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.repo.CounterpartyRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Theme P (week 4, P2b): a daily sweep that tells the people who look after a counterparty when a linked person's
 * identity document is about to expire or has expired. It only notifies: no status, role, check or person row moves.
 *
 * <ul>
 *   <li><b>Governed, OFF as shipped.</b> Only when the active {@code INDIVIDUAL_IDENTITY_POLICY} carries
 *       {@code idExpiryReminders {daysBefore}} (1–365). Otherwise every run records nothing and says NOT_CONFIGURED.
 *       The policy is read strictly: an outage or an invalid record throws, so the run is FAILED (stamped by the
 *       runner) and nothing is sent.</li>
 *   <li><b>One notice per state.</b> {@code INDIVIDUAL_ID_EXPIRING} (expiry within {@code daysBefore} days) or
 *       {@code INDIVIDUAL_ID_EXPIRED}, once per person, counterparty, expiry and state: dedupe
 *       {@code id-expiry:<individualRef>:<counterpartyRef>:<fp16>:<state>}, where fp16 is a keyed index of the expiry
 *       (never the date). A corrected expiry is a new notice; a re-run finds the existing row.</li>
 *   <li><b>Who.</b> Each counterparty the person holds an active role on that is not CLOSED / DROPPED / DISCARDED: its
 *       RM of record by name, plus the route's roles ({@code NOTIFICATION_ROUTE}). The vars are the reference, roles,
 *       ID type, masked ID, state, daysBefore and the counterparty's reference and name — never the clear ID, the
 *       expiry date or the date of birth.</li>
 * </ul>
 * Runs through {@link ScheduledSweepRunner} as {@code system.counterparty-service}; {@code POST
 * /api/sweeps/individual-id-expiry-sweep/run-now} is a named person's act.
 */
@Component
@EnableScheduling
public class IndividualIdExpirySweep implements ScheduledSweep {

    public static final String NAME = "individual-id-expiry-sweep";
    public static final String PRINCIPAL = "system.counterparty-service";
    public static final String EXPIRING = "INDIVIDUAL_ID_EXPIRING";
    public static final String EXPIRED = "INDIVIDUAL_ID_EXPIRED";
    static final BlindIndex NOTICE_KEY = BlindIndex.forPurpose("individual.id-expiry-notice");
    private static final Set<String> NOT_LIVE = Set.of("CLOSED", "DROPPED", "DISCARDED");

    private final IndividualRepository people;
    private final IndividualRoleRepository roles;
    private final CounterpartyRepository counterparties;
    private final ConfigMasterClient config;
    private final ObjectProvider<LifecycleNoticeService> notices;
    private final ScheduledSweepRunner runner;
    private final TransactionTemplate tx;

    public IndividualIdExpirySweep(IndividualRepository people, IndividualRoleRepository roles,
                                   CounterpartyRepository counterparties, ConfigMasterClient config,
                                   ObjectProvider<LifecycleNoticeService> notices, ScheduledSweepRunner runner,
                                   PlatformTransactionManager txm) {
        this.people = people;
        this.roles = roles;
        this.counterparties = counterparties;
        this.config = config;
        this.notices = notices;
        this.runner = runner;
        this.tx = new TransactionTemplate(txm);
    }

    @Override
    public String name() {
        return NAME;
    }

    @Scheduled(cron = "${helix.counterparty.individuals.id-expiry-sweep.cron:0 23 4 * * *}")
    public void tick() {
        runner.run(NAME, "SCHEDULE", 0, () -> runOnce(PRINCIPAL));
    }

    /** One notice the pass owes: computed inside the read, recorded after it. */
    private record Due(LifecycleNoticeService.Notice notice, String state) {
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("triggeredBy", actor);
        Integer daysBefore = daysBefore();   // throws on an outage or an invalid record: the run is FAILED
        if (daysBefore == null) {
            out.put("state", "NOT_CONFIGURED");
            out.put("reason", "the individuals policy carries no idExpiryReminders block, so no reminder is sent");
            out.put("noticesRecorded", 0);
            return out;
        }
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        LocalDate horizon = today.plusDays(daysBefore);
        Instant started = Instant.now();
        List<Due> due = tx.execute(s -> {
            Map<Long, Map<Long, List<String>>> byPerson = new LinkedHashMap<>();
            for (IndividualRole r : roles.findByEndedAtIsNullOrderByIdAsc()) {
                List<String> rs = byPerson.computeIfAbsent(r.getIndividualId(), k -> new LinkedHashMap<>())
                        .computeIfAbsent(r.getCounterpartyId(), k -> new ArrayList<>());
                if (!rs.contains(r.getRole())) rs.add(r.getRole());
            }
            List<Due> list = new ArrayList<>();
            Map<Long, Counterparty> cps = new LinkedHashMap<>();
            for (Map.Entry<Long, Map<Long, List<String>>> e : byPerson.entrySet()) {
                Individual p = people.findById(e.getKey()).orElse(null);
                if (p == null || p.getIdIndex() == null) continue;   // anonymised: nothing to remind about
                LocalDate exp = IndividualService.parseStored(p.getIdExpiry());
                if (exp == null) continue;                            // no expiry stated: nothing to remind about
                String state = exp.isBefore(today) ? EXPIRED : !exp.isAfter(horizon) ? EXPIRING : null;
                if (state == null) continue;
                String fp16 = NOTICE_KEY.index(exp.toString()).substring(0, 16);
                for (Map.Entry<Long, List<String>> c : e.getValue().entrySet()) {
                    Counterparty cp = cps.computeIfAbsent(c.getKey(), id -> counterparties.findById(id).orElse(null));
                    if (cp == null || (cp.getLifecycleStatus() != null && NOT_LIVE.contains(cp.getLifecycleStatus()))) continue;
                    Map<String, Object> vars = new LinkedHashMap<>();
                    vars.put("individualRef", p.getReference());
                    vars.put("roleText", HumanText.list(c.getValue().stream().map(x -> x.replace('_', ' ').toLowerCase()).toList()));
                    vars.put("idType", p.getIdType());
                    vars.put("nationalIdMasked", p.getNationalIdMasked());
                    vars.put("state", EXPIRED.equals(state) ? "EXPIRED" : "EXPIRING");
                    vars.put("daysBefore", daysBefore);
                    vars.put("counterpartyRef", cp.getReference());
                    vars.put("counterpartyName", cp.getLegalName());
                    List<String> to = cp.getRmId() == null || cp.getRmId().isBlank() ? List.of() : List.of(cp.getRmId().strip());
                    String dedupe = "id-expiry:" + p.getReference() + ":" + cp.getReference() + ":" + fp16 + ":"
                            + (EXPIRED.equals(state) ? "EXPIRED" : "EXPIRING");
                    list.add(new Due(new LifecycleNoticeService.Notice(state, "Individual", p.getReference(), dedupe,
                            cp.getJurisdiction(), cp.getReference(), to, vars, PRINCIPAL), state));
                }
            }
            return list;
        });
        LifecycleNoticeService svc = notices.getIfAvailable();
        int recorded = 0, existing = 0, expiring = 0, expired = 0, notRecorded = 0;
        for (Due d : due == null ? List.<Due>of() : due) {
            if (EXPIRED.equals(d.state())) expired++;
            else expiring++;
            LifecycleNotice row = svc == null ? null : svc.record(d.notice());
            if (row == null) notRecorded++;
            else if (row.getCreatedAt() != null && !row.getCreatedAt().isBefore(started)) recorded++;
            else existing++;
        }
        out.put("state", "CONFIGURED");
        out.put("daysBefore", daysBefore);
        out.put("asOf", today.toString());
        out.put("expiring", expiring);
        out.put("expired", expired);
        out.put("noticesRecorded", recorded);
        out.put("noticesAlreadyHeld", existing);
        out.put("noticesNotRecorded", notRecorded);
        return out;
    }

    /** The policy's daysBefore, or null (no policy active, or no reminder block). Throws on an outage / invalid record. */
    private Integer daysBefore() {
        ConfigMasterClient.MasterRecordDto rec;
        try {
            rec = config.activeStrict(IndividualIdentityPolicySchema.TYPE, IndividualIdentityPolicySchema.RECORD_KEY);
        } catch (ApiException e) {
            throw new IllegalStateException("the individuals policy could not be read (" + e.getMessage()
                    + "); no ID-expiry reminder was sent");
        }
        if (rec == null || rec.payload() == null) return null;
        List<String> problems = IndividualIdentityPolicySchema.problems(rec.recordKey(), rec.payload());
        if (!problems.isEmpty()) {
            throw new IllegalStateException("the active individuals policy v" + rec.version() + " fails its schema ("
                    + HumanText.list(problems) + "); no ID-expiry reminder was sent");
        }
        return IndividualIdentityPolicySchema.parse(rec.version(), rec.payload()).idExpiryDaysBefore();
    }
}
