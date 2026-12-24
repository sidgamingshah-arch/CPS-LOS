package com.helix.portfolio.service;

import com.helix.portfolio.client.BookFxClient;
import com.helix.portfolio.client.BookFxClient.FxSnapshot;
import com.helix.portfolio.client.PortfolioUpstreamClient.RulePackDto;
import com.helix.portfolio.entity.ExposureRecord;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.function.Supplier;

/**
 * Which currency a book aggregate states its single figures in, and the governed FX it converts with. One
 * place, so the summary, MIS, Portfolio-360, both concentration views and the stress views cannot disagree.
 *
 * <ul>
 *   <li>A book-wide view states its figures in {@code helix.portfolio.reporting-currency} (default INR), or a
 *       requested ISO code, and names it in the response.</li>
 *   <li>A jurisdiction's limit view states its figures in the currency that jurisdiction's limit pack is
 *       denominated in. The pack's own {@code currency} key wins. Next comes the configured default for the
 *       jurisdiction ({@code helix.portfolio.jurisdiction-currency}, the same defaults as decision-service's
 *       {@code helix.decision.doa.jurisdiction-currency}: IN-RBI=INR, AE-CBUAE=AED). Last comes limit-service's
 *       FX base. This is how decision-service resolves a DoA matrix's currency.</li>
 * </ul>
 */
@Component
public class BookCurrencyPolicy {

    public static final String SOURCE_PACK = "PACK";
    public static final String SOURCE_JURISDICTION = "JURISDICTION_DEFAULT";
    public static final String SOURCE_FX_BASE = "FX_BASE";
    public static final String SOURCE_UNRESOLVED = "UNRESOLVED";

    private final BookFxClient fx;
    private final String reportingCurrency;
    private final Map<String, String> jurisdictionCurrency;

    public BookCurrencyPolicy(BookFxClient fx,
                              @Value("${helix.portfolio.reporting-currency:INR}") String reportingCurrency,
                              @Value("${helix.portfolio.jurisdiction-currency:IN-RBI=INR,AE-CBUAE=AED}") String jurisdictionCurrency) {
        this.fx = fx;
        String r = BookFxClient.norm(reportingCurrency);
        this.reportingCurrency = r == null ? com.helix.common.deployment.DeploymentDefaults.baseCurrency() : r;
        this.jurisdictionCurrency = parse(jurisdictionCurrency);
    }

    /** The configured book reporting currency. */
    public String reportingCurrency() {
        return reportingCurrency;
    }

    /** The requested reporting currency (validated, 400 when malformed), else the configured one. */
    public String reporting(String requested) {
        return BookMoney.reportingCurrency(requested, reportingCurrency);
    }

    /** One governed FX read, made lazily and at most once for the life of one aggregate. */
    public Supplier<FxSnapshot> lazySnapshot() {
        FxSnapshot[] read = new FxSnapshot[1];
        return () -> {
            if (read[0] == null) read[0] = fx.snapshot();
            return read[0];
        };
    }

    /** A resolved currency and where it came from ({@code PACK} / {@code JURISDICTION_DEFAULT} / ...). */
    public record Resolved(String currency, String source) {
    }

    /** The currency {@code pack}'s amounts (capital_base, limits) are stated in; null currency when unresolvable. */
    public Resolved jurisdictionCurrency(RulePackDto pack, String jurisdiction, Supplier<FxSnapshot> snap) {
        Map<String, Object> p = pack == null || pack.payload() == null ? Map.of() : pack.payload();
        Object declared = p.get("currency") != null ? p.get("currency") : p.get("capital_base_currency");
        String d = declared == null ? null : BookFxClient.norm(String.valueOf(declared));
        if (d != null) return new Resolved(d, SOURCE_PACK);
        String j = jurisdiction == null ? null : jurisdiction.trim().toUpperCase(Locale.ROOT);
        String byJurisdiction = j == null ? null : jurisdictionCurrency.get(j);
        if (byJurisdiction != null) return new Resolved(byJurisdiction, SOURCE_JURISDICTION);
        FxSnapshot s = snap.get();
        if (s.available() && s.base() != null) return new Resolved(s.base(), SOURCE_FX_BASE);
        return new Resolved(null, SOURCE_UNRESOLVED);
    }

    /** Each exposure's EAD converted into {@code into} (see {@link BookConversion}). */
    public BookConversion convertEad(List<ExposureRecord> exposures, String into, Supplier<FxSnapshot> snap) {
        return BookConversion.of(exposures, into, snap);
    }

    private static Map<String, String> parse(String spec) {
        Map<String, String> out = new LinkedHashMap<>();
        if (spec == null) return out;
        for (String pair : spec.split(",")) {
            int at = pair.indexOf('=');
            if (at <= 0) continue;
            String j = pair.substring(0, at).trim().toUpperCase(Locale.ROOT);
            String c = BookFxClient.norm(pair.substring(at + 1));
            if (!j.isEmpty() && c != null) out.put(j, c);
        }
        return out;
    }
}
