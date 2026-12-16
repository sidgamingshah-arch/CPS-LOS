package com.helix.portfolio.service;

import com.helix.portfolio.client.BookFxClient;
import com.helix.portfolio.client.BookFxClient.FxSnapshot;
import com.helix.portfolio.entity.ExposureRecord;

import java.util.ArrayList;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.function.Supplier;

/**
 * Every exposure of a limit view converted into ONE currency (the jurisdiction's) at limit-service's governed
 * FX before anything is aggregated, so shares, utilisations, HHI and breaches are computed in one unit.
 *
 * <p>An exposure whose currency has no governed rate (or that states no currency) is EXCLUDED: it is listed in
 * {@link #excluded()} and explained in {@link #warnings(String)}, and the basis is FX_UNAVAILABLE. It is never
 * added as if it were already in the target currency, which is what the old sums did (a USD 5 M deal counted
 * as 5 M rupees). The table is read only when some exposure is in another currency.</p>
 */
public final class BookConversion {

    private final String into;
    private final Supplier<FxSnapshot> snap;
    private final List<ExposureRecord> covered = new ArrayList<>();
    private final Map<ExposureRecord, Double> rateOf = new IdentityHashMap<>();
    private final Map<String, Double> rawByCcy = new TreeMap<>();
    private final Map<String, Long> countByCcy = new TreeMap<>();
    private final Map<String, Double> ratesUsed = new TreeMap<>();
    private final Set<String> missing = new TreeSet<>();
    private final List<String> excluded = new ArrayList<>();
    private boolean fxRead;
    private boolean allNative = true;

    private BookConversion(String into, Supplier<FxSnapshot> snap) {
        this.into = into;
        this.snap = snap;
    }

    public static BookConversion of(List<ExposureRecord> exposures, String into, Supplier<FxSnapshot> snap) {
        BookConversion c = new BookConversion(into, snap);
        for (ExposureRecord e : exposures) c.add(e);
        return c;
    }

    private void add(ExposureRecord e) {
        String c = BookMoney.ccyOf(e);
        rawByCcy.merge(c, e.getEad(), Double::sum);
        countByCcy.merge(c, 1L, Long::sum);
        Double rate;
        if (into == null || BookMoney.UNSTATED.equals(c)) {
            rate = null;
        } else if (c.equals(into)) {
            rate = 1.0;
        } else {
            fxRead = true;
            rate = snap.get().rate(c, into);
        }
        if (rate == null) {
            missing.add(c);
            excluded.add(e.getApplicationReference() + " (" + e.getCounterpartyName() + ", " + c + " "
                    + BookMoney.round2(e.getEad()) + ")");
            return;
        }
        if (!c.equals(into)) {
            allNative = false;
            ratesUsed.put(c, rate);
        }
        covered.add(e);
        rateOf.put(e, rate);
    }

    /** The currency every converted amount is in (null when it could not be resolved). */
    public String into() {
        return into;
    }

    /** The exposures that were converted, in their original order. */
    public List<ExposureRecord> covered() {
        return covered;
    }

    /** {@code amount} (in the exposure's own currency) converted into {@link #into()}; the exposure must be covered. */
    public double convert(ExposureRecord e, double amount) {
        return amount * rateOf.get(e);
    }

    /** The exposure's EAD in {@link #into()}. */
    public double ead(ExposureRecord e) {
        return convert(e, e.getEad());
    }

    /** SINGLE_CURRENCY (no conversion needed), FX_CONVERTED, or FX_UNAVAILABLE (some exposure excluded). */
    public String basis() {
        if (!missing.isEmpty()) return BookMoney.FX_UNAVAILABLE;
        return allNative ? BookMoney.SINGLE_CURRENCY : BookMoney.FX_CONVERTED;
    }

    /** The raw, unconverted EAD per currency of every exposure considered (covered or not). */
    public Map<String, Double> rawEadByCurrency() {
        return BookMoney.rounded(rawByCcy);
    }

    public int coveredCount() {
        return covered.size();
    }

    public List<String> excluded() {
        return excluded;
    }

    /** Why each excluded currency was excluded, one sentence each; {@code what} names the view. */
    public List<String> warnings(String what) {
        List<String> out = new ArrayList<>();
        if (into == null) {
            out.add("The currency the " + what + " is stated in cannot be established (the limit pack names none,"
                    + " no default is configured for the jurisdiction, and limit-service's FX base could not be"
                    + " read), so no exposure is converted and none is assessed.");
            return out;
        }
        for (String c : missing) {
            long n = countByCcy.getOrDefault(c, 0L);
            String held = n + " exposure" + (n == 1 ? "" : "s");
            if (BookMoney.UNSTATED.equals(c)) {
                out.add(held + " state no currency and are excluded from the " + into + " " + what
                        + " (no currency is assumed).");
            } else if (!snap.get().available()) {
                out.add(held + " in " + c + " are excluded: limit-service's governed FX table could not be read ("
                        + snap.get().unavailableReason() + "), so they cannot be converted into " + into + ".");
            } else {
                out.add(held + " in " + c + " are excluded: limit-service's governed FX table has no rate"
                        + " converting " + c + " into " + into + ". They are not added at an assumed rate.");
            }
        }
        return out;
    }

    /** The FX evidence (source, snapshot, rates used, missing), or null when no rate was needed. */
    public Map<String, Object> evidence() {
        if (!fxRead) return null;
        FxSnapshot s = snap.get();
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("source", BookFxClient.FX_SOURCE);
        m.put("available", s.available());
        m.put("base", s.base());
        m.put("asOf", s.asOf());
        m.put("snapshotVersion", s.snapshotVersion());
        m.put("into", into);
        m.put("ratesUsed", ratesUsed);
        m.put("missingRates", new ArrayList<>(missing));
        if (s.unavailableReason() != null) m.put("unavailableReason", s.unavailableReason());
        return m;
    }
}
