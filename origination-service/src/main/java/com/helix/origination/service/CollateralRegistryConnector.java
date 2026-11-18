package com.helix.origination.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.origination.dto.IngestDtos.RawRegistryCharge;
import com.helix.origination.dto.IngestDtos.RawRegistrySearch;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * Maps a raw COLLATERAL_REGISTRY charge-search response onto the canonical
 * {@link Canonical.CollateralChargeSearch} (PRD §8).
 *
 * <p>DETERMINISTIC — no model sits anywhere on this path. The connector normalises vendor field
 * names, parses dates, resolves which charges are the BANK's own against the configured
 * charge-holder aliases, and surfaces every data-quality concern as a warning rather than dropping
 * it.
 *
 * <p><b>What this connector decides and what it deliberately does not.</b> It resolves
 * {@code heldByUs} per charge — the difference between "our security" and somebody else's — because
 * that is a normalisation, the same kind of work as uppercasing an instrument key. It does NOT
 * decide what the bank should do about a prior charge, and it writes nothing: the prior-charge
 * FINDING is computed by {@link CollateralRegistryService} onto its own advisory row, and only a
 * named human re-ranks the bank's security.
 */
@Component
public class CollateralRegistryConnector implements Connector<RawRegistrySearch, Canonical.CollateralChargeSearch> {

    /** Charge statuses that mean the charge no longer binds the asset. */
    private static final Set<String> DISCHARGED = Set.of("SATISFIED", "RELEASED", "CLOSED", "DISCHARGED",
            "CANCELLED", "VACATED");

    /** Registry answers the connector understands; anything else is passed through and warned on. */
    private static final Set<String> KNOWN_STATUSES = Set.of("SEARCHED", "NO_RECORD", "ASSET_NOT_FOUND",
            "REGISTRY_UNAVAILABLE");

    /**
     * How this bank's own name appears as a charge holder in the registries it searches. Deployment
     * IDENTITY, not a regime rule, so it is a property rather than a rule pack — but it is still
     * config, never a literal in a comparison.
     */
    private final List<String> ourAliases;

    public CollateralRegistryConnector(
            @Value("${helix.collateral-registry.charge-holder-aliases:HELIX BANK,HELIX BANK LTD,HELIX}")
            String aliases) {
        this.ourAliases = Arrays.stream((aliases == null ? "" : aliases).split(","))
                .map(s -> s.trim().toUpperCase(Locale.ROOT))
                .filter(s -> !s.isEmpty())
                .toList();
    }

    /** The configured aliases, exposed so the service can record WHICH identity it matched on. */
    public List<String> ourChargeHolderAliases() {
        return ourAliases;
    }

    @Override
    public SourceSystem source() {
        return SourceSystem.COLLATERAL_REGISTRY;
    }

    @Override
    public List<String> validate(RawRegistrySearch raw) {
        List<String> warnings = new ArrayList<>();
        if (raw.assetId() == null || raw.assetId().isBlank()) {
            warnings.add("blank assetId — the search cannot be matched to a holding");
        }
        if (raw.registry() == null || raw.registry().isBlank()) {
            warnings.add("missing registry name — provenance will record it as UNSPECIFIED");
        }
        String status = normaliseStatus(raw);
        if (raw.status() == null || raw.status().isBlank()) {
            warnings.add("the registry returned no search status — derived as " + status
                    + " from whether any charge came back");
        } else if (!KNOWN_STATUSES.contains(status)) {
            warnings.add("unrecognised registry status '" + raw.status() + "' — carried through verbatim");
        }
        LocalDate asOf = parseDate(raw.searchDate());
        if (asOf == null && raw.searchDate() != null && !raw.searchDate().isBlank()) {
            warnings.add("unparseable searchDate '" + raw.searchDate() + "' — defaulted to today");
        } else if (asOf != null && asOf.isAfter(LocalDate.now())) {
            warnings.add("searchDate " + asOf + " is in the future");
        }
        if ("REGISTRY_UNAVAILABLE".equals(status)) {
            // The single most dangerous answer to treat as clean: no charges came back because
            // nobody could look, not because there are none.
            warnings.add("the registry was UNAVAILABLE — this asset counts as NOT searched, not as "
                    + "searched clean");
        }
        List<RawRegistryCharge> charges = raw.charges() == null ? List.of() : raw.charges();
        for (int i = 0; i < charges.size(); i++) {
            RawRegistryCharge c = charges.get(i);
            if (c == null) {
                warnings.add("charge #" + (i + 1) + " is null — skipped");
                continue;
            }
            if (c.holder() == null || c.holder().isBlank()) {
                warnings.add("charge #" + (i + 1) + " names no holder — it cannot be told apart from "
                        + "the bank's own charge, so it is treated as a THIRD-PARTY charge");
            }
            if (c.ranking() == null && (c.chargeDate() == null || parseDate(c.chargeDate()) == null)) {
                warnings.add("charge #" + (i + 1) + " carries neither a ranking nor a parseable "
                        + "registration date — priority cannot be computed from it");
            }
            if (c.ranking() != null && c.ranking() < 1) {
                warnings.add("charge #" + (i + 1) + " has a non-positive ranking " + c.ranking()
                        + " — ignored for priority");
            }
        }
        return warnings;
    }

    @Override
    public Canonical.CollateralChargeSearch map(RawRegistrySearch raw, Provenance provenance) {
        LocalDate asOf = parseDate(raw.searchDate());
        List<Canonical.CollateralChargeSearch.ChargeEntry> entries = new ArrayList<>();
        for (RawRegistryCharge c : raw.charges() == null ? List.<RawRegistryCharge>of() : raw.charges()) {
            if (c == null) {
                continue;
            }
            entries.add(new Canonical.CollateralChargeSearch.ChargeEntry(
                    blankToNull(c.chargeId()), blankToNull(c.holder()), blankToNull(c.chargeType()),
                    c.amount(), c.currency() == null || c.currency().isBlank() ? null : c.currency().trim(),
                    parseDate(c.chargeDate()),
                    c.ranking() != null && c.ranking() >= 1 ? c.ranking() : null,
                    c.status() == null || c.status().isBlank() ? "ACTIVE"
                            : c.status().trim().toUpperCase(Locale.ROOT),
                    heldByUs(c.holder())));
        }
        // Priority order, so the consumer never has to re-sort: ranked charges first by ordinal,
        // then dated charges by registration date, then the rest in arrival order.
        entries.sort(Comparator
                .comparing((Canonical.CollateralChargeSearch.ChargeEntry e) -> e.ranking() == null)
                .thenComparing(e -> e.ranking() == null ? Integer.MAX_VALUE : e.ranking())
                .thenComparing(e -> e.chargeDate() == null)
                .thenComparing(e -> e.chargeDate() == null ? LocalDate.MAX : e.chargeDate()));
        return new Canonical.CollateralChargeSearch(
                raw.registry() == null || raw.registry().isBlank() ? "UNSPECIFIED" : raw.registry().trim(),
                blankToNull(raw.jurisdiction()),
                raw.assetClass() == null ? null : raw.assetClass().trim().toUpperCase(Locale.ROOT),
                normaliseAssetId(raw.assetId()), blankToNull(raw.owner()), normaliseStatus(raw),
                asOf == null ? LocalDate.now() : asOf, List.copyOf(entries), provenance);
    }

    /**
     * True when the charge holder is THIS bank, matched against the configured aliases.
     *
     * <p>A charge with NO holder is deliberately NOT ours: an unattributed charge that defaulted to
     * the bank would turn somebody else's security into our own on the strength of a missing field,
     * which is the exact direction of error this seam exists to prevent.
     */
    public boolean heldByUs(String holder) {
        if (holder == null || holder.isBlank()) {
            return false;
        }
        String h = holder.trim().toUpperCase(Locale.ROOT);
        for (String alias : ourAliases) {
            if (h.equals(alias) || h.contains(alias)) {
                return true;
            }
        }
        return false;
    }

    /** True when the charge still binds the asset (a satisfied charge ranks ahead of nothing). */
    public static boolean active(Canonical.CollateralChargeSearch.ChargeEntry e) {
        return e.status() == null || !DISCHARGED.contains(e.status().toUpperCase(Locale.ROOT));
    }

    /** Registry asset identifiers are matched case-insensitively; normalise once, here. */
    public static String normaliseAssetId(String assetId) {
        return assetId == null ? null : assetId.trim().toUpperCase(Locale.ROOT);
    }

    /**
     * The registry's own answer for this asset.
     *
     * <p>When the vendor supplies none it is DERIVED — {@code SEARCHED} if charges came back,
     * {@code NO_RECORD} if none did. Both are real answers from a registry that did look; neither is
     * ever {@code REGISTRY_UNAVAILABLE}, which only the registry itself can declare, because
     * inferring "we could not look" from "nothing came back" is precisely the confusion between a
     * clean search and an absent one.
     */
    private static String normaliseStatus(RawRegistrySearch raw) {
        if (raw.status() != null && !raw.status().isBlank()) {
            return raw.status().trim().toUpperCase(Locale.ROOT);
        }
        return raw.charges() == null || raw.charges().isEmpty() ? "NO_RECORD" : "SEARCHED";
    }

    private static LocalDate parseDate(String v) {
        if (v == null || v.isBlank()) {
            return null;
        }
        try {
            return LocalDate.parse(v.trim());
        } catch (DateTimeParseException e) {
            return null;
        }
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.trim();
    }
}
