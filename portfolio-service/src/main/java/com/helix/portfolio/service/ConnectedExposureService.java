package com.helix.portfolio.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.repo.ExposureRecordRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * Theme P (week 4, P2c): the exposures of record a person is CONNECTED to, for counterparty-service's person-exposure
 * read. SERVICE-only ({@code helix.portfolio.connected-exposure.callers}, default {@code system.counterparty-service}),
 * on {@code ApiClientScopes.INTERNAL_ONLY}; read-only and not transactional.
 *
 * <p>Each group is a set of counterparty references and application references the caller resolved; the group's
 * exposures are the ACTIVE exposure records of those counterparties or applications, each application counted ONCE
 * per group. Amounts are kept per currency, then stated as ONE figure with a {@link BookMoney} basis
 * (SINGLE_CURRENCY / FX_CONVERTED / FX_UNAVAILABLE, never added across currencies at an assumed rate). Groups are
 * never added together: a guarantee and an ownership are different connections.</p>
 */
@Service
public class ConnectedExposureService {

    public record Group(String key, List<String> counterpartyRefs, List<String> applicationRefs) {
    }

    public record Request(List<Group> groups, String reportingCurrency) {
    }

    private final ExposureRecordRepository exposures;
    private final BookCurrencyPolicy currencies;
    private final ActorDirectory directory;
    private final Set<String> callers;

    public ConnectedExposureService(ExposureRecordRepository exposures, BookCurrencyPolicy currencies,
                                    ActorDirectory directory,
                                    @Value("${helix.portfolio.connected-exposure.callers:system.counterparty-service}")
                                    String callers) {
        this.exposures = exposures;
        this.currencies = currencies;
        this.directory = directory;
        Set<String> c = new LinkedHashSet<>();
        for (String s : (callers == null ? "" : callers).split(",")) if (!s.isBlank()) c.add(s.strip());
        this.callers = Set.copyOf(c);
    }

    public Map<String, Object> connected(Request req, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: the connected-exposure door names its caller");
        }
        String who = actor.strip();
        if (!callers.contains(who)) {
            throw ApiException.forbiddenAutonomy(("'%s' may not read connected exposures: the door is a SERVICE read "
                    + "reserved to %s").formatted(who, HumanText.sorted(callers)));
        }
        PrincipalKind kind;
        try {
            kind = directory.principalKind(who);
        } catch (RuntimeException e) {
            kind = null;
        }
        if (kind != PrincipalKind.SERVICE) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal, not a SERVICE: the connected-exposure "
                    + "door is a SERVICE read").formatted(who, kind == null ? "unresolved" : kind));
        }
        if (req == null || req.groups() == null) throw ApiException.badRequest("groups is required");
        if (req.groups().size() > 50) throw ApiException.badRequest("at most 50 groups are read at once");
        String reporting = currencies.reporting(req.reportingCurrency());
        var snap = currencies.lazySnapshot();
        List<Map<String, Object>> out = new ArrayList<>();
        Set<String> keys = new LinkedHashSet<>();
        for (Group g : req.groups()) {
            if (g == null || g.key() == null || g.key().isBlank()) throw ApiException.badRequest("every group needs a key");
            if (!keys.add(g.key().strip())) throw ApiException.badRequest("group key '" + g.key() + "' is given twice");
            List<String> cps = clean(g.counterpartyRefs());
            List<String> apps = clean(g.applicationRefs());
            if (cps.size() + apps.size() > 500) throw ApiException.badRequest("a group names at most 500 references");
            Map<String, ExposureRecord> byApp = new TreeMap<>();
            if (!cps.isEmpty()) for (ExposureRecord e : exposures.findByCounterpartyRefIn(cps)) keep(byApp, e);
            if (!apps.isEmpty()) for (ExposureRecord e : exposures.findByApplicationReferenceIn(apps)) keep(byApp, e);
            Map<String, Double> eadByCcy = new TreeMap<>();
            Map<String, Long> countByCcy = new TreeMap<>();
            List<Map<String, Object>> rows = new ArrayList<>();
            for (ExposureRecord e : byApp.values()) {
                String ccy = BookMoney.ccyOf(e);
                eadByCcy.merge(ccy, e.getEad(), Double::sum);
                countByCcy.merge(ccy, 1L, Long::sum);
                Map<String, Object> r = new LinkedHashMap<>();
                r.put("applicationReference", e.getApplicationReference());
                r.put("counterpartyRef", e.getCounterpartyRef());
                r.put("facilityType", e.getFacilityType());
                r.put("currency", ccy);
                r.put("ead", BookMoney.round2(e.getEad()));
                rows.add(r);
            }
            BookMoney.Basis basis = BookMoney.basis(countByCcy.keySet(), reporting, snap);
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("key", g.key().strip());
            m.put("counterpartyRefs", cps);
            m.put("applicationRefs", apps);
            m.put("exposureCount", byApp.size());
            m.put("eadByCurrency", BookMoney.rounded(eadByCcy));
            m.put("exposureCountByCurrency", countByCcy);
            m.put("totalEad", byApp.isEmpty() ? 0.0 : basis.total(eadByCcy));
            m.put("totalsCurrency", basis.totalsCurrency());
            m.put("basis", basis.basis());
            m.put("fxSnapshot", basis.evidence());
            m.put("warnings", basis.warnings(countByCcy, "the group's total EAD"));
            m.put("exposures", rows);
            out.add(m);
        }
        Map<String, Object> res = new LinkedHashMap<>();
        res.put("reportingCurrency", reporting);
        res.put("groups", out);
        res.put("measure", "EAD of ACTIVE exposures of record, each application once per group; groups are not added");
        res.put("deterministic", true);
        return res;
    }

    private static void keep(Map<String, ExposureRecord> byApp, ExposureRecord e) {
        if (e == null || !"ACTIVE".equals(e.getStatus()) || e.getApplicationReference() == null) return;
        byApp.putIfAbsent(e.getApplicationReference(), e);
    }

    private static List<String> clean(List<String> in) {
        Set<String> s = new LinkedHashSet<>();
        if (in != null) for (String v : in) if (v != null && !v.isBlank()) s.add(v.strip());
        return new ArrayList<>(s);
    }
}
