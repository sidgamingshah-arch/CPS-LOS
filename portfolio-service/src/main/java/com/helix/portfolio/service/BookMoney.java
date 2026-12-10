package com.helix.portfolio.service;

import com.helix.portfolio.client.BookFxClient;
import com.helix.portfolio.client.BookFxClient.FxSnapshot;
import com.helix.portfolio.entity.ExposureRecord;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.function.Supplier;

/**
 * A money aggregate over booked exposures that never adds two currencies without a governed rate. This applies
 * the platform's existing rule to the book: deal-total routing converts every facility into the DoA matrix
 * currency at limit-service's FX, and the deal envelope's total carries a SINGLE_CURRENCY / FX_CONVERTED /
 * FX_UNAVAILABLE basis.
 *
 * <ul>
 *   <li>{@link #SINGLE_CURRENCY}: every exposure is in one currency. The total is that currency's own sum, in
 *       that currency, with no FX read.</li>
 *   <li>{@link #FX_CONVERTED}: the book holds several currencies, and each currency's sum is converted into
 *       the reporting currency at the governed rate. The rates and the snapshot used are recorded.</li>
 *   <li>{@link #FX_UNAVAILABLE}: at least one currency has no governed rate, an exposure states no currency,
 *       or the table could not be read. The converted total is null (not stated), never a silent mix and
 *       never 0. The per-currency breakdown is still the truth and is always returned.</li>
 * </ul>
 */
public final class BookMoney {

    public static final String SINGLE_CURRENCY = "SINGLE_CURRENCY";
    public static final String FX_CONVERTED = "FX_CONVERTED";
    public static final String FX_UNAVAILABLE = "FX_UNAVAILABLE";

    /** The bucket for an exposure that states no currency. It is never assumed to be the reporting currency. */
    public static final String UNSTATED = "UNSTATED";

    private BookMoney() {
    }

    /** The exposure's own currency, or {@link #UNSTATED}. */
    public static String ccyOf(ExposureRecord e) {
        String c = BookFxClient.norm(e.getCurrency());
        return c == null ? UNSTATED : c;
    }

    /**
     * A three-letter reporting currency from a request parameter, or {@code fallback}. A malformed code is
     * refused (400) rather than silently replaced.
     */
    public static String reportingCurrency(String requested, String fallback) {
        String r = BookFxClient.norm(requested);
        if (r == null) return BookFxClient.norm(fallback);
        if (!r.matches("[A-Z]{3}")) {
            throw com.helix.common.web.ApiException.badRequest(
                    "reportingCurrency must be a three-letter ISO currency code, got '" + requested + "'");
        }
        return r;
    }

    /**
     * How one aggregate's amounts are totalled. {@code totalsCurrency} is the currency every single-figure
     * total of the response is in: the book's own currency for SINGLE_CURRENCY, and the reporting currency
     * otherwise.
     */
    public record Basis(String basis, String reportingCurrency, String totalsCurrency, Map<String, Double> ratesUsed,
                        List<String> missing, FxSnapshot snapshot) {

        public boolean stated() {
            return !FX_UNAVAILABLE.equals(basis);
        }

        /** The single figure for a per-currency breakdown, or null when the basis is FX_UNAVAILABLE. */
        public Double total(Map<String, Double> byCurrency) {
            if (!stated()) return null;
            double sum = 0;
            for (Map.Entry<String, Double> en : byCurrency.entrySet()) {
                double v = en.getValue() == null ? 0 : en.getValue();
                if (SINGLE_CURRENCY.equals(basis)) {
                    sum += v;
                } else {
                    Double r = ratesUsed.get(en.getKey());
                    if (r == null) return null;
                    sum += v * r;
                }
            }
            return round2(sum);
        }

        /**
         * The evidence of the conversion: where the rates came from, the snapshot's as-of and version, and the
         * rate used for each currency. Null for a SINGLE_CURRENCY aggregate, which used no rate.
         */
        public Map<String, Object> evidence() {
            if (snapshot == null) return null;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("source", BookFxClient.FX_SOURCE);
            m.put("available", snapshot.available());
            m.put("base", snapshot.base());
            m.put("asOf", snapshot.asOf());
            m.put("snapshotVersion", snapshot.snapshotVersion());
            m.put("into", reportingCurrency);
            m.put("ratesUsed", ratesUsed);
            m.put("missingRates", missing);
            if (snapshot.unavailableReason() != null) m.put("unavailableReason", snapshot.unavailableReason());
            return m;
        }

        /** One sentence per currency that could not be converted, naming how many exposures it holds. */
        public List<String> warnings(Map<String, Long> countByCurrency, String what) {
            List<String> out = new ArrayList<>();
            if (stated()) return out;
            if (snapshot != null && !snapshot.available()) {
                out.add("limit-service's governed FX table could not be read (" + snapshot.unavailableReason()
                        + "), so " + what + " is not stated in " + reportingCurrency + ".");
            }
            for (String c : missing) {
                long n = countByCurrency.getOrDefault(c, 0L);
                String held = n + " exposure" + (n == 1 ? "" : "s");
                if (UNSTATED.equals(c)) {
                    out.add(held + " state no currency, so " + what + " is not stated in " + reportingCurrency
                            + " (no currency is assumed). Those amounts appear under " + UNSTATED + ".");
                } else if (snapshot != null && snapshot.available()) {
                    out.add("limit-service's governed FX table has no rate converting " + c + " into "
                            + reportingCurrency + " (" + held + "), so " + what + " is not stated in "
                            + reportingCurrency + ". It is not added at an assumed rate. The " + c
                            + " amounts are in the per-currency breakdown.");
                }
            }
            return out;
        }
    }

    /**
     * The basis for an aggregate over {@code currencies}. One stated currency gives SINGLE_CURRENCY in that
     * currency, and the table is not read. Several give each converted into {@code reporting} at the governed
     * rate (FX_CONVERTED), or FX_UNAVAILABLE naming every currency with no rate. An empty book is
     * SINGLE_CURRENCY in the reporting currency, a genuine zero.
     */
    public static Basis basis(Set<String> currencies, String reporting, Supplier<FxSnapshot> fx) {
        if (currencies.isEmpty()) {
            return new Basis(SINGLE_CURRENCY, reporting, reporting, Map.of(), List.of(), null);
        }
        if (currencies.size() == 1 && !currencies.contains(UNSTATED)) {
            return new Basis(SINGLE_CURRENCY, reporting, currencies.iterator().next(), Map.of(), List.of(), null);
        }
        FxSnapshot snap = fx.get();
        Map<String, Double> used = new TreeMap<>();
        List<String> missing = new ArrayList<>();
        for (String c : currencies) {
            Double r = UNSTATED.equals(c) ? null : snap.rate(c, reporting);
            if (r == null) {
                missing.add(c);
            } else {
                used.put(c, r);
            }
        }
        return new Basis(missing.isEmpty() ? FX_CONVERTED : FX_UNAVAILABLE, reporting, reporting, used, missing, snap);
    }

    /** A copy with every amount rounded to 2 dp. */
    public static Map<String, Double> rounded(Map<String, Double> m) {
        Map<String, Double> out = new TreeMap<>();
        m.forEach((k, v) -> out.put(k, v == null ? null : round2(v)));
        return out;
    }

    /** A nested copy ({@code key → currency → amount}) with every amount rounded to 2 dp. */
    public static Map<String, Map<String, Double>> roundedNested(Map<String, Map<String, Double>> m) {
        Map<String, Map<String, Double>> out = new TreeMap<>();
        m.forEach((k, v) -> out.put(k, rounded(v)));
        return out;
    }

    /**
     * One money amount per bucket (segment, grade, jurisdiction, ...) kept per currency. {@link #raw()} is the
     * unconverted truth ({@code bucket → currency → amount}); {@link #stated(Basis)} is one figure per bucket
     * in the basis's totals currency, null for a bucket whose total cannot be stated.
     */
    public static final class Buckets {
        private final Map<String, Map<String, Double>> byBucket = new TreeMap<>();

        public void add(String bucket, String ccy, double amount) {
            byBucket.computeIfAbsent(bucket, k -> new TreeMap<>()).merge(ccy, amount, Double::sum);
        }

        public Map<String, Map<String, Double>> raw() {
            return roundedNested(byBucket);
        }

        /** Bucket to its stated total (a null value when the basis is FX_UNAVAILABLE). */
        public Map<String, Double> stated(Basis basis) {
            Map<String, Double> out = new TreeMap<>();
            byBucket.forEach((k, v) -> out.put(k, basis.total(v)));
            return out;
        }
    }

    public static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    /**
     * Compact money for human-facing text in a named currency. INR keeps the rupee's crore / lakh scale with
     * the ₹ symbol. Every other currency is written with its ISO code and an international scale
     * ({@code "AED 1.2 Bn"}, {@code "USD 450 Mn"}) — the same units the copilot writes, so a breach line it
     * quotes as written reads like the rest of its answer. A figure is never given a ₹ it is not in.
     */
    public static String money(String ccy, double v) {
        double abs = Math.abs(v);
        String sign = v < 0 ? "-" : "";
        if ("INR".equals(ccy)) {
            if (abs >= 1e7) return sign + "₹" + trimAmt(abs / 1e7) + " Cr";
            if (abs >= 1e5) return sign + "₹" + trimAmt(abs / 1e5) + " L";
            return sign + "₹" + String.format(Locale.UK, "%,.0f", abs);
        }
        String code = ccy == null ? "(currency not stated)" : ccy;
        if (abs >= 1e9) return sign + code + " " + trimAmt(abs / 1e9) + " Bn";
        if (abs >= 1e6) return sign + code + " " + trimAmt(abs / 1e6) + " Mn";
        return sign + code + " " + String.format(Locale.UK, "%,.0f", abs);
    }

    /** Group with up to two decimals, dropping trailing zeros ("1,029.10" becomes "1,029.1"). */
    static String trimAmt(double v) {
        String s = String.format(Locale.UK, "%,.2f", v);
        if (s.contains(".")) s = s.replaceAll("0+$", "").replaceAll("\\.$", "");
        return s;
    }
}
