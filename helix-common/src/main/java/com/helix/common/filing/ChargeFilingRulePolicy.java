package com.helix.common.filing;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

import static com.helix.common.filing.FilingRules.intOf;
import static com.helix.common.filing.FilingRules.text;

/**
 * U4 lane a: one statutory charge filing window, the {@code CHARGE_FILING_RULE/<KEY>} master (maker-checker). ONE
 * schema, run by config-service's master gate at submit, bulk and approval, and again by decision-service's rule reader
 * on every read. CLOSED: an unknown key is refused. ONE global record per key, scoped by {@code jurisdictions}.
 *
 * <ul>
 *   <li>the record key: {@code [A-Z0-9_-]{1,60}};</li>
 *   <li>{@code registryKind} (as {@link FilingEndpointPolicy}), {@code jurisdictions} (non-empty), {@code filingKind}
 *       ({@code CREATION} only);</li>
 *   <li>{@code daysFromCreation}: 1-365, the window in calendar days from the charge's creation date (no business-day
 *       or holiday adjustment);</li>
 *   <li>{@code chargorLegalForms}: a non-empty list of the counterparty {@code legalForm} values the rule applies to;
 *       {@code collateralTypes}: optional, absent = every collateral type;</li>
 *   <li>{@code source} (the provision the bank cites) and {@code owner}: non-blank text.</li>
 * </ul>
 * Nothing is seeded: with no record every filing's deadline is {@code DEADLINE_NOT_GOVERNED}.
 */
public record ChargeFilingRulePolicy(String key, String registryKind, List<String> jurisdictions, String filingKind,
                                     int daysFromCreation, List<String> chargorLegalForms,
                                     List<String> collateralTypes, String source, String owner) {

    public static final String TYPE = "CHARGE_FILING_RULE";

    public static final Set<String> KEYS = Set.of("registryKind", "jurisdictions", "filingKind", "daysFromCreation",
            "chargorLegalForms", "collateralTypes", "source", "owner");

    public static final Pattern KEY = Pattern.compile("[A-Z0-9_-]{1,60}");
    /** A counterparty legal form or a collateral type, as stored (free text such as {@code PRIVATE_LTD}). */
    public static final Pattern CODE = Pattern.compile("[A-Za-z0-9_ .&/-]{1,60}");

    /** Does the rule cover this filing? {@code legalForm} null never matches (the chargor's form is not stated). */
    public boolean covers(String kind, String jurisdiction, String filing, String legalForm, String collateralType) {
        if (!registryKind.equals(kind) || !filingKind.equals(filing)) return false;
        if (jurisdiction == null || !jurisdictions.contains(jurisdiction)) return false;
        if (legalForm == null || !chargorLegalForms.contains(legalForm)) return false;
        return collateralTypes == null || (collateralType != null && collateralTypes.contains(collateralType));
    }

    /** The statutory due date: the charge's creation date + {@code daysFromCreation} calendar days. */
    public LocalDate dueDate(LocalDate chargeCreatedOn) {
        return chargeCreatedOn.plusDays(daysFromCreation);
    }

    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) {
            throw com.helix.common.web.ApiException.badRequest(TYPE + " '" + recordKey + "': "
                    + String.join("; ", p) + ".");
        }
    }

    /** A filing rule is one global record scoped by its {@code jurisdictions}: a jurisdiction is refused 400. */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw com.helix.common.web.ApiException.badRequest(TYPE + " '" + recordKey + "': a charge filing rule is one "
                + "global record that names the jurisdictions it applies to, so a record for jurisdiction '"
                + jurisdiction.strip() + "' would open a second line beside the default one — submit it with no "
                + "jurisdiction.");
    }

    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (recordKey == null || !KEY.matcher(recordKey).matches()) {
            out.add("the record key must be 1 to 60 capital letters, digits, underscores or hyphens");
        }
        Set<String> unknown = new java.util.TreeSet<>(p.keySet());
        unknown.removeAll(KEYS);
        if (!unknown.isEmpty()) {
            out.add("unknown key" + (unknown.size() == 1 ? " " : "s ")
                    + com.helix.common.web.HumanText.list(new ArrayList<>(unknown))
                    + " (a CHARGE_FILING_RULE record holds only " + com.helix.common.web.HumanText.sorted(KEYS) + ")");
        }
        Object kind = p.get("registryKind");
        if (!(kind instanceof String k) || !FilingRules.REGISTRY_KINDS.contains(k)) {
            out.add("registryKind is required: one of " + com.helix.common.web.HumanText.list(FilingRules.REGISTRY_KINDS));
        }
        FilingRules.codes(out, "jurisdictions", p.get("jurisdictions"), FilingRules.JURISDICTION,
                "jurisdiction codes such as IN-RBI");
        if (p.get("filingKind") == null) {
            out.add("filingKind is required: CREATION");
        } else {
            FilingRules.kind(out, "filingKind", p.get("filingKind"));
        }
        FilingRules.range(out, p.get("daysFromCreation"), "daysFromCreation", 1, 365);
        FilingRules.codes(out, "chargorLegalForms", p.get("chargorLegalForms"), CODE,
                "counterparty legal forms as stored (such as PRIVATE_LTD)");
        if (p.containsKey("collateralTypes")) {
            FilingRules.codes(out, "collateralTypes", p.get("collateralTypes"), CODE,
                    "collateral types as stored (such as PROPERTY); leave the key out for every type");
        }
        if (text(p.get("source")) == null) out.add("source is required: the provision the bank cites for this window");
        if (text(p.get("owner")) == null) out.add("owner is required: who in the bank owns this rule");
        return out;
    }

    public static ChargeFilingRulePolicy of(String recordKey, Map<String, Object> payload) {
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) throw new IllegalArgumentException(String.join("; ", p));
        List<String> types = null;
        if (payload.get("collateralTypes") != null) {
            types = new ArrayList<>();
            for (Object x : (java.util.Collection<?>) payload.get("collateralTypes")) types.add(String.valueOf(x));
            types = List.copyOf(types);
        }
        return new ChargeFilingRulePolicy(recordKey, String.valueOf(payload.get("registryKind")),
                strings(payload.get("jurisdictions")), String.valueOf(payload.get("filingKind")),
                intOf(payload.get("daysFromCreation")), strings(payload.get("chargorLegalForms")), types,
                text(payload.get("source")), text(payload.get("owner")));
    }

    private static List<String> strings(Object o) {
        List<String> out = new ArrayList<>();
        for (Object x : (java.util.Collection<?>) o) out.add(String.valueOf(x));
        return List.copyOf(out);
    }
}
