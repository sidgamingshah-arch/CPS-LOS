package com.helix.counterparty.individual;

import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.counterparty.client.PortfolioClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Theme P (week 4, P2c): what a person is CONNECTED to in the book of record — {@code GET
 * /api/individuals/{ref}/exposure?reportingCurrency=}. A named person holding {@code individual-exposure-read}
 * (credit officer / head, RM head, CRO, compliance); audited {@code INDIVIDUAL_EXPOSURE_READ}.
 *
 * <ul>
 *   <li><b>GUARANTOR</b>: each active guarantor role — one scoped to an application gives that application; one on the
 *       whole relationship ({@code ALL}) gives the counterparty's book.</li>
 *   <li><b>CONNECTED</b>: each active UBO or key-person role gives its counterparty's book.</li>
 * </ul>
 * The figures are portfolio-service's (the SERVICE-only connected-exposure door): EAD of ACTIVE exposures of record,
 * each application once per group, per currency then one figure with its basis. The groups are never added together,
 * and the figure is never the guarantee's own amount. Portfolio unreadable is 502 {@code INDIVIDUAL_EXPOSURE_UNAVAILABLE}.
 * Read-only: nothing here writes an exposure, a limit or a person.
 */
@Service
public class IndividualExposureService {

    public static final String LABEL = "EAD of active exposures of record — what the person is connected to, not the "
            + "guarantee's own amount";

    private final IndividualService register;
    private final IndividualRoleRepository roles;
    private final PortfolioClient portfolio;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final TransactionTemplate tx;

    public IndividualExposureService(IndividualService register, IndividualRoleRepository roles, PortfolioClient portfolio,
                                     ActorDirectory directory, AuditService audit, PlatformTransactionManager txm) {
        this.register = register;
        this.roles = roles;
        this.portfolio = portfolio;
        this.directory = directory;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> exposure(String ref, String reportingCurrency, String actor) {
        String who = register.requirePerson(actor, "reading a person's connected exposure");
        directory.require(who, ProtectedAction.INDIVIDUAL_EXPOSURE_READ);
        Object[] read = tx.execute(s -> {
            Individual p = register.person(ref);
            return new Object[]{p.getReference(), roles.findByIndividualIdOrderByIdAsc(p.getId())};
        });
        String personRef = (String) read[0];
        List<IndividualRole> all = (List<IndividualRole>) read[1];
        Set<String> gCps = new LinkedHashSet<>(), gApps = new LinkedHashSet<>(), cCps = new LinkedHashSet<>();
        List<Map<String, Object>> basis = new ArrayList<>();
        for (IndividualRole r : all) {
            if (!r.isActive()) continue;
            Map<String, Object> b = new LinkedHashMap<>();
            b.put("role", r.getRole());
            b.put("counterpartyRef", r.getCounterpartyRef());
            if ("GUARANTOR".equals(r.getRole())) {
                if (r.getApplicationRef() != null && !r.getApplicationRef().isBlank()) {
                    gApps.add(r.getApplicationRef());
                    b.put("applicationRef", r.getApplicationRef());
                    b.put("group", "GUARANTOR");
                    b.put("reads", "the guaranteed application");
                } else {
                    gCps.add(r.getCounterpartyRef());
                    b.put("group", "GUARANTOR");
                    b.put("reads", "the counterparty's book (a guarantee of the whole relationship)");
                }
            } else {
                cCps.add(r.getCounterpartyRef());
                b.put("group", "CONNECTED");
                b.put("reads", "the counterparty's book");
            }
            basis.add(b);
        }
        List<Map<String, Object>> groups = new ArrayList<>();
        if (!gCps.isEmpty() || !gApps.isEmpty()) groups.add(group("GUARANTOR", gCps, gApps));
        if (!cCps.isEmpty()) groups.add(group("CONNECTED", cCps, Set.of()));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("individualRef", personRef);
        out.put("label", LABEL);
        out.put("roles", basis);
        if (groups.isEmpty()) {
            out.put("reportingCurrency", reportingCurrency);
            out.put("groups", List.of());
            out.put("note", "the person holds no active role, so they are connected to no exposure of record");
        } else {
            Map<String, Object> answer = portfolio.connected(groups, reportingCurrency);
            out.put("reportingCurrency", answer.get("reportingCurrency"));
            out.put("groups", answer.get("groups"));
            out.put("source", "/portfolio/api/portfolio/exposures/connected");
        }
        out.put("groupsAreNotAdded", true);
        out.put("deterministic", true);
        List<Map<String, Object>> gs = out.get("groups") instanceof List<?> l ? (List<Map<String, Object>>) l : List.of();
        audit.human(who, "INDIVIDUAL_EXPOSURE_READ", "Individual", personRef,
                "Connected exposure of " + personRef + " read (" + gs.size() + " group(s))",
                IndividualService.detail("groups", gs.stream().map(g -> String.valueOf(g.get("key"))).toList(),
                        "reportingCurrency", out.get("reportingCurrency")));
        return out;
    }

    private static Map<String, Object> group(String key, Set<String> cps, Set<String> apps) {
        Map<String, Object> g = new LinkedHashMap<>();
        g.put("key", key);
        g.put("counterpartyRefs", new ArrayList<>(cps));
        g.put("applicationRefs", new ArrayList<>(apps));
        return g;
    }
}
