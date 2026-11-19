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

    /**
     * Charge statuses that AFFIRM the charge binds the asset — an ALLOW-list, read only for the
     * BANK's OWN charge.
     *
     * <p>Asymmetric on purpose, and the asymmetry is the point. {@link #active} keeps the deny-list
     * reading for a THIRD-PARTY charge, where an unrecognised status is admitted as still-binding
     * and therefore SURFACES a finding. The bank's own charge is the mirror case: there, an
     * unrecognised status admitted as binding would make the bank look registered and HIDE the
     * finding, so it takes an affirmative answer from this list. A satisfied bank charge spelled
     * {@code PAID} or {@code FORECLOSED} — neither of which is in {@link #DISCHARGED} — must not
     * read as the bank's live security.
     */
    private static final Set<String> BINDING = Set.of("ACTIVE", "REGISTERED", "LIVE", "SUBSISTING",
            "PERFECTED", "CREATED", "OUTSTANDING", "CURRENT", "VALID", "OPEN", "CONTINUING",
            "EXISTING");

    /**
     * Registry answers that mean the registry ACTUALLY LOOKED at this asset — an ALLOW-list.
     *
     * <p>{@code SEARCHED} and {@code NO_RECORD} are both completed searches: one found charges, the
     * other looked and found none. Everything else — a declared outage, an unknown asset, or any
     * spelling this connector has never seen — is a record of an ATTEMPT.
     *
     * <p>An allow-list rather than a deny-list of the two failure spellings, deliberately: the
     * registry's status vocabulary is NOT ours to control, so a deny-list admits every new value as
     * a completed search. An unrecognised answer with no charges would then read as a clean,
     * searched asset — a false all-clear on the one credit-consequential field this seam reports,
     * and one that also inflates the deal's search coverage.
     */
    private static final Set<String> SEARCH_PERFORMED = Set.of("SEARCHED", "NO_RECORD");

    /**
     * The connector's own marker for a vendor answer that carries NO status and NO charge — see
     * {@link #normaliseStatus}. Not a registry vocabulary word, so it is named as ours.
     */
    public static final String NO_STATUS_REPORTED = "NO_STATUS_REPORTED";

    /**
     * SEARCHED with the {@code charges} FIELD absent (null, not an empty list). SEARCHED means the
     * registry found charges — NO_RECORD is its found-none answer — and Jackson ignores unknown
     * properties, so a vendor that renames the field arrives here. Read as an attempt: it
     * demonstrates no search result either way, so it can be neither a finding nor an all-clear.
     */
    public static final String SEARCHED_NO_CHARGE_LIST = "SEARCHED_WITHOUT_CHARGE_LIST";

    /** The attempt answers the connector recognises by name; see {@link #SEARCH_PERFORMED}. */
    private static final Set<String> SEARCH_ATTEMPTED = Set.of("ASSET_NOT_FOUND",
            "REGISTRY_UNAVAILABLE", NO_STATUS_REPORTED, SEARCHED_NO_CHARGE_LIST);

    /**
     * How this bank's own name appears as a charge holder in the registries it searches. Deployment
     * IDENTITY, not a regime rule, so it is a property rather than a rule pack — but it is still
     * config, never a literal in a comparison.
     *
     * <p>The shipped default no longer carries the bare brand token {@code HELIX}. A one-word alias
     * is not a charge-holder identity: matched against a registry's holder names it claims
     * {@code HELIX INDUSTRIES PVT LTD} — a borrower, or any third party sharing the token — as the
     * bank's own charge, which empties the third-party list and hides the finding. Deployments that
     * genuinely need a short form configure it explicitly, and {@link #heldByUs} still requires it
     * to match on a word boundary.
     */
    private final List<String> ourAliases;

    public CollateralRegistryConnector(
            @Value("${helix.collateral-registry.charge-holder-aliases:"
                    + "HELIX BANK,HELIX BANK LTD,HELIX BANK LIMITED}")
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
            warnings.add(NO_STATUS_REPORTED.equals(status)
                    ? "the registry returned no search status AND no charge — it is unknown whether "
                            + "it looked, so this asset counts as NOT searched, not as searched clean"
                    : "the registry returned no search status — derived as " + status
                            + " because charges came back, so it did look");
        } else if (!knownStatus(status)) {
            warnings.add("unrecognised registry status '" + raw.status() + "' — carried through "
                    + "verbatim and counted as an ATTEMPT, not as a completed search");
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
                        + " — kept as published; it cannot be ordered, so a third-party charge carrying it"
                        + " is not comparable and surfaces");
            }
            // Surfaced for the same reason as an unrecognised SEARCH status: the charge-status
            // vocabulary is the registry's, not ours. An unrecognised status still counts as
            // binding for a THIRD-PARTY charge (it surfaces), but it cannot establish that the
            // BANK's own charge binds (that would hide) — see BINDING.
            if (c.status() == null || c.status().isBlank()) {
                warnings.add("charge #" + (i + 1) + " carries no status — recorded as UNSPECIFIED; "
                        + "it still counts as a charge on the asset but cannot establish the bank's "
                        + "own security");
            } else if (!bindingStatusRecognised(c.status()) && !discharged(c.status())) {
                warnings.add("charge #" + (i + 1) + " carries the unrecognised status '" + c.status()
                        + "' — it still counts as a charge on the asset but cannot establish the "
                        + "bank's own security");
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
                    // Kept AS PUBLISHED, including a non-positive ordinal: discarding it here made the
                    // consumer's basis say "no registry ranking published" when one was. The consumer
                    // orders only ordinals >= 1 and treats any other as not comparable.
                    c.ranking(),
                    // NOT defaulted to ACTIVE: inventing the registry's own affirmation would let a
                    // statusless charge establish the bank's security. UNSPECIFIED still counts as
                    // an active charge on the asset (see active()); it just is not read as ours.
                    c.status() == null || c.status().isBlank() ? "UNSPECIFIED"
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
            if (h.equals(alias) || containsAtWordBoundary(h, alias)) {
                return true;
            }
        }
        return false;
    }

    /**
     * Whether {@code alias} occurs in {@code holder} as a WHOLE word sequence rather than as a bare
     * substring.
     *
     * <p>A plain {@code contains} is the same error direction as the null-holder case above, taken
     * from the other end: with an alias such as {@code HELIX BANK}, a holder named
     * {@code HELIX BANKING CORP} — somebody else entirely — is classified as the bank's own charge,
     * which empties the third-party list and answers "every active charge on this asset is held by
     * the bank". No finding, no PENDING row, no human sees it. So the match must end where a word
     * ends. {@code THE HELIX BANK, MUMBAI} still matches, because a boundary is punctuation or
     * space, not only the end of the string.
     */
    private static boolean containsAtWordBoundary(String holder, String alias) {
        int from = 0;
        while (true) {
            int idx = holder.indexOf(alias, from);
            if (idx < 0) {
                return false;
            }
            boolean leftOk = idx == 0 || !Character.isLetterOrDigit(holder.charAt(idx - 1));
            int end = idx + alias.length();
            boolean rightOk = end == holder.length() || !Character.isLetterOrDigit(holder.charAt(end));
            if (leftOk && rightOk) {
                return true;
            }
            from = idx + 1;
        }
    }

    /**
     * True when the charge still binds the asset (a satisfied charge ranks ahead of nothing).
     *
     * <p>Deny-list reading, and correct HERE: an unrecognised status keeps the charge in scope, so
     * an answer this connector does not understand costs a review rather than the security. The
     * mirror question — whether the BANK's own charge binds — is {@link #bindingStatusRecognised}.
     */
    public static boolean active(Canonical.CollateralChargeSearch.ChargeEntry e) {
        return e.status() == null || !DISCHARGED.contains(e.status().toUpperCase(Locale.ROOT));
    }

    /** True when the status is one the registry vocabulary AFFIRMS as binding ({@link #BINDING}). */
    public static boolean bindingStatusRecognised(String status) {
        return status != null && BINDING.contains(status.trim().toUpperCase(Locale.ROOT));
    }

    /** True when the status affirmatively says the charge no longer binds. */
    public static boolean discharged(String status) {
        return status != null && DISCHARGED.contains(status.trim().toUpperCase(Locale.ROOT));
    }

    /**
     * True when the registry ACTUALLY LOOKED at this asset — the allow-list test.
     *
     * <p>Null, blank and every unrecognised spelling answer FALSE: the consumer must count such a
     * row as an attempt. Both readers — the finding in {@code CollateralRegistryService#persist}
     * and the coverage count in {@code CollateralRegistryService#chargePosture} — go through here,
     * so neither can drift into admitting a status the other refuses.
     */
    public static boolean searchPerformed(String status) {
        return status != null && SEARCH_PERFORMED.contains(status.trim().toUpperCase(Locale.ROOT));
    }

    /** True when the status is an attempt answer this connector recognises BY NAME. */
    public static boolean knownAttempt(String status) {
        return status != null && SEARCH_ATTEMPTED.contains(status.trim().toUpperCase(Locale.ROOT));
    }

    /** True when the status is a registry answer this connector understands at all. */
    public static boolean knownStatus(String status) {
        return searchPerformed(status) || knownAttempt(status);
    }

    /** Registry asset identifiers are matched case-insensitively; normalise once, here. */
    public static String normaliseAssetId(String assetId) {
        return assetId == null ? null : assetId.trim().toUpperCase(Locale.ROOT);
    }

    /**
     * The registry's own answer for this asset.
     *
     * <p>When the vendor supplies none and charges DID come back, it is derived as {@code SEARCHED}:
     * a registry that returned charges demonstrably looked. When neither a status nor a charge came
     * back, nothing has been demonstrated, and the answer is {@link #NO_STATUS_REPORTED} — an
     * ATTEMPT.
     *
     * <p>That second case used to derive {@code NO_RECORD}, a completed CLEAN search, from two
     * ABSENT fields — the same false all-clear as admitting an unrecognised status, reached from the
     * other side: it cleared the asset and counted towards the deal's search coverage on the
     * strength of a payload that said nothing at all. Nothing here is ever derived as
     * {@code REGISTRY_UNAVAILABLE} either, which only the registry itself can declare.
     */
    private static String normaliseStatus(RawRegistrySearch raw) {
        if (raw.status() != null && !raw.status().isBlank()) {
            String st = raw.status().trim().toUpperCase(Locale.ROOT);
            return "SEARCHED".equals(st) && raw.charges() == null ? SEARCHED_NO_CHARGE_LIST : st;
        }
        // "Charges came back" means at least one NON-NULL charge — the same filter map() applies.
        // A list of nulls was derived as SEARCHED and then mapped to zero entries: a clean,
        // coverage-counting search that demonstrated nothing.
        return raw.charges() == null || raw.charges().stream().noneMatch(java.util.Objects::nonNull)
                ? NO_STATUS_REPORTED : "SEARCHED";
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
