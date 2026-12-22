package com.helix.common.facility;

import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Set;

/**
 * Theme T: the CLOSED vocabulary of Islamic-finance contracts a facility type can be. It is vocabulary, never a code
 * branch: each contract names its nature (a sale, a lease, a partnership), and every consumer that treats an Islamic
 * deal differently asks {@link #of} rather than comparing names.
 *
 * <ul>
 *   <li>{@link #MURABAHA} — a SALE: the bank buys the asset and sells it on deferred payment at cost plus a stated
 *       profit;</li>
 *   <li>{@link #IJARA} — a LEASE: the bank owns the asset and leases it for a rental, with a residual value;</li>
 *   <li>{@link #MUSHARAKA} — a PARTNERSHIP: bank and customer share profit in an agreed ratio.</li>
 * </ul>
 *
 * <p>{@link #of(FacilityTypeResolver, String)} resolves through {@link FacilityTypeResolver}'s
 * {@code LITERAL_THEN_CANONICAL} rule: the literal name first, then (only when the published vocabulary declares the
 * value an alias) its canonical code. The resolver is the cached, fail-soft read the FTP, capital and CP paths already
 * use: on a cold outage it is literal-only, never a refusal. Week 3 ships no Islamic alias, so the three literal names
 * classify even with a cold resolver, and a conventional deal gains no strict read and no new failure mode.</p>
 */
public enum IslamicContract {

    MURABAHA("SALE"),
    IJARA("LEASE"),
    MUSHARAKA("PARTNERSHIP");

    private final String nature;

    IslamicContract(String nature) {
        this.nature = nature;
    }

    /** SALE · LEASE · PARTNERSHIP. */
    public String nature() {
        return nature;
    }

    /** The contract a literal name is, or null (exact name, case-insensitive; never an alias). */
    public static IslamicContract literal(String value) {
        if (value == null) return null;
        String v = value.trim().toUpperCase(Locale.ROOT);
        if (v.isEmpty()) return null;
        for (IslamicContract c : values()) {
            if (c.name().equals(v)) return c;
        }
        return null;
    }

    /**
     * The contract a facility type resolves to, or null when it is conventional (or unknown). With no resolver wired
     * the literal name alone decides.
     */
    public static IslamicContract of(FacilityTypeResolver resolver, String facilityType) {
        if (facilityType == null || facilityType.isBlank()) return null;
        if (resolver == null) return literal(facilityType);
        return resolver.resolve(facilityType, IslamicContract::literal);
    }

    /** The contracts a set of facility types resolve to (conventional types contribute nothing). */
    public static Set<IslamicContract> ofAll(FacilityTypeResolver resolver, Collection<String> facilityTypes) {
        Set<IslamicContract> out = new LinkedHashSet<>();
        if (facilityTypes == null) return out;
        for (String t : facilityTypes) {
            IslamicContract c = of(resolver, t);
            if (c != null) out.add(c);
        }
        return out;
    }

    /**
     * How a set of facility types classifies: NONE (no Islamic type — every path is byte-identical), ISLAMIC (every
     * type is Islamic) or MIXED (Islamic and conventional types together, refused by the Sharia gate and by
     * profit-rate pricing).
     */
    public enum Composition { NONE, ISLAMIC, MIXED }

    public static Composition composition(FacilityTypeResolver resolver, Collection<String> facilityTypes) {
        if (facilityTypes == null || facilityTypes.isEmpty()) return Composition.NONE;
        int islamic = 0;
        int conventional = 0;
        for (String t : facilityTypes) {
            if (t == null || t.isBlank()) continue;
            if (of(resolver, t) != null) islamic++; else conventional++;
        }
        if (islamic == 0) return Composition.NONE;
        return conventional == 0 ? Composition.ISLAMIC : Composition.MIXED;
    }
}
