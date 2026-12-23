package com.helix.portfolio.service;

import com.helix.common.provisioning.NpaStagingSchema;
import com.helix.common.web.ApiException;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import com.helix.portfolio.client.PortfolioUpstreamClient.RulePackDto;
import com.helix.portfolio.entity.EclResult;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.repo.ExposureRecordRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;

/**
 * Theme Q (Q5): the Staging Impact Preview of a candidate {@code NPA_STAGING} version — every booked exposure of the
 * pack's jurisdiction computed under the staging rules in force and under the candidate, with each moved stage / IRAC
 * class / SMA bucket / doubtful band and the ECL / IRAC / reported-provision deltas per currency (never added across
 * currencies). Read-only, deterministic, no model call, nothing saved; capped at {@code max-exposures} (500), stated
 * with {@code truncated}. The candidate is read strictly from config's lookup (502 on an outage).
 */
@Service
public class StagingPreviewService {

    private final PortfolioUpstreamClient upstream;
    private final PortfolioService portfolio;
    private final EclEngine engine;
    private final ExposureRecordRepository exposures;
    private final int cap;

    public StagingPreviewService(PortfolioUpstreamClient upstream, PortfolioService portfolio, EclEngine engine,
                                 ExposureRecordRepository exposures,
                                 @Value("${helix.portfolio.staging-preview.max-exposures:500}") int cap) {
        this.upstream = upstream;
        this.portfolio = portfolio;
        this.engine = engine;
        this.exposures = exposures;
        this.cap = Math.max(1, cap);
    }

    public Map<String, Object> preview(String packCode, Integer version, String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required to read the preview");
        if (packCode == null || packCode.isBlank() || version == null) {
            throw ApiException.badRequest("packCode and version are required");
        }
        PortfolioUpstreamClient.PackVersionDto cand = upstream.lookupPackStrict(packCode.strip(), version);
        if (!NpaStagingSchema.isNpaStaging(cand.type())) {
            throw ApiException.badRequest("Pack " + cand.code() + " v" + cand.version() + " is a " + cand.type()
                    + ", not an NPA_STAGING pack");
        }
        NpaStagingSchema.Rules rules;
        try {
            rules = NpaStagingSchema.parse(cand.payload());
        } catch (IllegalArgumentException bad) {
            throw ApiException.conflict("NPA_STAGING_INVALID: " + cand.code() + " v" + cand.version()
                    + " does not pass the NPA staging schema — " + bad.getMessage());
        }
        String jur = cand.jurisdiction();
        StagingRules inForce = portfolio.stagingRules(jur);
        if (StagingRules.UNREADABLE.equals(inForce.basis())) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "The staging rules in force for " + jur
                    + " could not be read, so nothing is compared: " + inForce.reason());
        }
        StagingRules candidate = new StagingRules(StagingRules.NPA_STAGING, cand.code(), cand.version(), rules, null);
        RulePackDto prov = portfolio.provisioningPack(jur);

        List<ExposureRecord> book = new ArrayList<>(exposures.findAll().stream()
                .filter(e -> Objects.equals(jur, e.getJurisdiction()))
                .sorted(Comparator.comparing(ExposureRecord::getApplicationReference)).toList());
        int inScope = book.size();
        boolean truncated = inScope > cap;
        if (truncated) book = book.subList(0, cap);

        List<Map<String, Object>> moved = new ArrayList<>();
        Map<String, Map<String, Double>> sums = new TreeMap<>();
        int unchanged = 0;
        // the restructure context is read STRICTLY: an exposure whose context could not be read is still computed
        // (as not restructured, as the saved run would read it), but the preview says so and is INCOMPLETE, so its
        // ack is refused (PREVIEW_INCOMPLETE) rather than standing as evidence of a complete comparison
        List<Map<String, Object>> outages = new ArrayList<>();
        for (ExposureRecord e : book) {
            PortfolioUpstreamClient.RestructureContextDto rc;
            try {
                rc = upstream.restructureContextStrict(e.getApplicationReference());
            } catch (PortfolioUpstreamClient.UpstreamUnavailable down) {
                rc = new PortfolioUpstreamClient.RestructureContextDto(false, null);
                if (outages.size() < 20) {
                    Map<String, Object> o = new LinkedHashMap<>();
                    o.put("applicationReference", e.getApplicationReference());
                    o.put("read", "restructure context (decision-service collections)");
                    o.put("reason", down.getMessage());
                    outages.add(o);
                }
            }
            EclEngine.RestructureContext ctx = new EclEngine.RestructureContext(rc.restructured(), rc.restructuredAt());
            EclResult now = engine.compute(e, prov, ctx, inForce);
            EclResult then = engine.compute(e, prov, ctx, candidate);
            String ccy = BookMoney.ccyOf(e);
            Map<String, Double> t = sums.computeIfAbsent(ccy, k -> new LinkedHashMap<>());
            t.merge("eclInForce", now.getEcl(), Double::sum);
            t.merge("eclCandidate", then.getEcl(), Double::sum);
            t.merge("iracProvisionInForce", now.getIracProvision(), Double::sum);
            t.merge("iracProvisionCandidate", then.getIracProvision(), Double::sum);
            t.merge("reportedProvisionInForce", now.getReportedProvision(), Double::sum);
            t.merge("reportedProvisionCandidate", then.getReportedProvision(), Double::sum);
            Map<String, Object> changes = new LinkedHashMap<>();
            diff(changes, "stage", now.getStage(), then.getStage());
            diff(changes, "iracClass", now.getIracClass(), then.getIracClass());
            diff(changes, "smaClass", now.getSmaClass(), then.getSmaClass());
            diff(changes, "doubtfulAgeBand", now.getDoubtfulAgeBand(), then.getDoubtfulAgeBand());
            boolean figures = now.getEcl() != then.getEcl() || now.getIracProvision() != then.getIracProvision()
                    || now.getReportedProvision() != then.getReportedProvision();
            if (changes.isEmpty() && !figures) {
                unchanged++;
                continue;
            }
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("applicationReference", e.getApplicationReference());
            m.put("daysPastDue", e.getDaysPastDue());
            m.put("grade", e.getFinalGrade());
            m.put("currency", e.getCurrency());
            m.put("changes", changes);
            m.put("ecl", pair(now.getEcl(), then.getEcl()));
            m.put("iracProvision", pair(now.getIracProvision(), then.getIracProvision()));
            m.put("reportedProvision", pair(now.getReportedProvision(), then.getReportedProvision()));
            moved.add(m);
        }
        Map<String, Object> byCcy = new TreeMap<>();
        sums.forEach((ccy, t) -> {
            Map<String, Object> o = new LinkedHashMap<>();
            for (String f : List.of("ecl", "iracProvision", "reportedProvision")) {
                double a = BookMoney.round2(t.getOrDefault(f + "InForce", 0.0));
                double b = BookMoney.round2(t.getOrDefault(f + "Candidate", 0.0));
                o.put(f, pair(a, b));
            }
            byCcy.put(ccy, o);
        });
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("packCode", cand.code());
        out.put("version", cand.version());
        out.put("type", NpaStagingSchema.TYPE);
        out.put("jurisdiction", jur);
        out.put("candidateActive", cand.active());
        Map<String, Object> f = new LinkedHashMap<>();
        f.put("basis", inForce.basis());
        f.put("packCode", inForce.packCode());
        f.put("version", inForce.packVersion());
        out.put("inForce", f);
        out.put("provisioningPack", prov.code() + " v" + prov.version());
        out.put("exposuresInScope", inScope);
        out.put("exposuresEvaluated", book.size());
        out.put("maxExposures", cap);
        out.put("truncated", truncated);
        out.put("incomplete", !outages.isEmpty());
        out.put("upstreamOutages", outages);
        out.put("movedCount", moved.size());
        out.put("unchangedCount", unchanged);
        out.put("moved", moved);
        out.put("deltasByCurrency", byCcy);
        out.put("currencyBasis", "PER_CURRENCY (never added across currencies)");
        out.put("modelCall", false);
        out.put("note", "Read-only and deterministic: nothing is saved, no figure of record moves.");
        return out;
    }

    private static void diff(Map<String, Object> changes, String k, String a, String b) {
        if (!Objects.equals(a, b)) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("inForce", a);
            m.put("candidate", b);
            changes.put(k, m);
        }
    }

    private static Map<String, Object> pair(double a, double b) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("inForce", a);
        m.put("candidate", b);
        m.put("delta", BookMoney.round2(b - a));
        return m;
    }
}
